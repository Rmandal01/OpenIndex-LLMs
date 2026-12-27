"""Routines: work an agent does on a schedule, while Index is open."""

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING, Annotated
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .. import limits
from ..database.db import connect
from ..providers.base import Tool
from .args import problem
from .context import Context

if TYPE_CHECKING:
    from .runs import Runs  # it imports the turn code, which imports this module

POLL = 15  # seconds between looks at the clock; short sleeps also notice when the computer was asleep
MAX_ROUTINES = 50  # per agent
MAX_RECORDS = 20  # runs kept per routine


def _timezone(name: str) -> str:
    try:
        ZoneInfo(name)
    except (KeyError, ValueError, OSError) as e:
        raise ValueError("this timezone isn't known") from e
    return name


class Every(BaseModel):
    model_config = ConfigDict(extra="forbid")
    every_minutes: Annotated[int, Field(ge=5, le=525_600)]


class At(BaseModel):
    model_config = ConfigDict(extra="forbid")
    time: Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
    days: Annotated[list[Annotated[int, Field(ge=0, le=6)]], Field(min_length=1), AfterValidator(lambda d: sorted(set(d)))]


class RoutineIn(BaseModel):
    agent_id: str
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    task: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)]
    schedule: Every | At
    timezone: Annotated[str, AfterValidator(_timezone)]


def now() -> datetime:
    return datetime.now(UTC)


def stamp(t: datetime) -> str:
    """The form SQLite's strftime writes elsewhere, so times compare as text."""
    return t.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def next_run(schedule: dict, timezone: str, after: datetime, previous: datetime | None = None) -> datetime:
    """The first time the schedule names after `after`. Intervals count from `previous`, so late runs don't shift them."""
    if "every_minutes" in schedule:
        step = timedelta(minutes=schedule["every_minutes"])
        start = previous or after
        return start + ((after - start) // step + 1) * step
    zone, at = ZoneInfo(timezone), time.fromisoformat(schedule["time"])
    today = after.astimezone(zone).date()
    # A time skipped when clocks go forward runs that much later; one that comes twice runs the first time only.
    times = (datetime.combine(today + timedelta(d), at, zone).astimezone(UTC) for d in range(9)
             if (today + timedelta(d)).weekday() in schedule["days"])
    return next(t for t in times if t > after)


def _out(db, row) -> dict:
    runs = db.execute(
        "SELECT id, status, error, started_at, finished_at FROM routine_runs WHERE routine_id = ? "
        "ORDER BY started_at DESC, rowid DESC", (row["id"],)
    )
    return {**dict(row), "schedule": json.loads(row["schedule"]), "paused": bool(row["paused"]), "runs": [dict(r) for r in runs]}


def every(agent_id: str | None = None) -> list[dict]:
    with connect() as db:
        rows = db.execute(
            "SELECT * FROM routines WHERE ? IS NULL OR agent_id = ? ORDER BY created_at, rowid", (agent_id, agent_id)
        ).fetchall()
        return [_out(db, r) for r in rows]


def get(routine_id: str) -> dict | None:
    with connect() as db:
        row = db.execute("SELECT * FROM routines WHERE id = ?", (routine_id,)).fetchone()
        return _out(db, row) if row else None


def _check_agent(db, agent_id: str, routine_id: str = "") -> None:
    if not db.execute("SELECT 1 FROM agents WHERE id = ?", (agent_id,)).fetchone():
        raise ValueError("This agent no longer exists")
    others = db.execute("SELECT count(*) FROM routines WHERE agent_id = ? AND id != ?", (agent_id, routine_id)).fetchone()[0]
    if others >= MAX_ROUTINES:
        raise ValueError(f"An agent can have at most {MAX_ROUTINES} routines")


def create(r: RoutineIn) -> dict:
    """Raises ValueError with a message for the user."""
    rid, schedule = str(uuid4()), r.schedule.model_dump()
    with connect() as db:
        _check_agent(db, r.agent_id)
        db.execute(
            "INSERT INTO routines (id, agent_id, name, task, schedule, timezone, next_run_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (rid, r.agent_id, r.name, r.task, json.dumps(schedule), r.timezone, stamp(next_run(schedule, r.timezone, now()))),
        )
    return get(rid)


def update(old: dict, r: RoutineIn) -> dict | None:
    """Raises ValueError with a message for the user."""
    schedule = r.schedule.model_dump()
    same = (schedule, r.timezone) == (old["schedule"], old["timezone"])
    with connect() as db:
        _check_agent(db, r.agent_id, old["id"])
        db.execute(
            "UPDATE routines SET agent_id = ?, name = ?, task = ?, schedule = ?, timezone = ?, next_run_at = ? WHERE id = ?",
            (r.agent_id, r.name, r.task, json.dumps(schedule), r.timezone,
             old["next_run_at"] if same else stamp(next_run(schedule, r.timezone, now())), old["id"]),
        )
    return get(old["id"])


def pause(routine: dict, paused: bool) -> dict | None:
    with connect() as db:
        db.execute("UPDATE routines SET paused = ? WHERE id = ?", (paused, routine["id"]))
        if routine["paused"] and not paused:  # times that passed while it was paused don't count as missed
            db.execute(
                "UPDATE routines SET next_run_at = ? WHERE id = ?",
                (stamp(next_run(routine["schedule"], routine["timezone"], now())), routine["id"]),
            )
    return get(routine["id"])


class Scheduler:
    """Runs routines when they are due, in one background task."""

    def __init__(self, runs: "Runs") -> None:
        self.runs = runs
        self.task: asyncio.Task | None = None
        self.following: set[asyncio.Task] = set()

    def start(self) -> None:
        self._end_unfinished()  # left over if Index was killed
        self.task = asyncio.create_task(self._loop())

    async def close(self) -> None:
        """Call it before closing the runs."""
        tasks = [t for t in (self.task, *self.following) if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._end_unfinished()

    def _end_unfinished(self) -> None:
        with connect() as db:
            db.execute(
                "UPDATE routine_runs SET status = 'failed', error = 'Index was closed during this run', finished_at = ? "
                "WHERE status = 'running'", (stamp(now()),),
            )

    async def _loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - one bad look at the clock must not end every routine
                logging.exception("Couldn't check the routines")
            await asyncio.sleep(POLL)

    def tick(self) -> None:
        """Starts what is due. However many times were missed, each routine runs once."""
        if limits.current.guest:  # there may be some from before
            return
        at = now()
        with connect() as db:
            due = db.execute("SELECT * FROM routines WHERE NOT paused AND next_run_at <= ?", (stamp(at),)).fetchall()
            for r in due:
                following = next_run(json.loads(r["schedule"]), r["timezone"], at, datetime.fromisoformat(r["next_run_at"]))
                db.execute("UPDATE routines SET next_run_at = ? WHERE id = ?", (stamp(following), r["id"]))
        for r in due:
            self.run_now(r["id"])

    def run_now(self, routine_id: str) -> bool:
        """Starts one run. False if the last one is still going, or the routine is gone."""
        with connect() as db:
            r = db.execute(
                "SELECT * FROM routines r WHERE id = ? AND NOT EXISTS "
                "(SELECT 1 FROM routine_runs WHERE routine_id = r.id AND status = 'running')", (routine_id,)
            ).fetchone()
            if not r:
                return False
            run_id = str(uuid4())
            db.execute("INSERT INTO routine_runs (id, routine_id, status, started_at) VALUES (?, ?, 'running', ?)",
                       (run_id, routine_id, stamp(now())))
            db.execute(
                "DELETE FROM routine_runs WHERE routine_id = ? AND id NOT IN (SELECT id FROM routine_runs "
                "WHERE routine_id = ? ORDER BY started_at DESC, rowid DESC LIMIT ?)", (routine_id, routine_id, MAX_RECORDS),
            )
        task = asyncio.create_task(self._follow(run_id, dict(r)))
        self.following.add(task)
        task.add_done_callback(self.following.discard)
        return True

    async def _follow(self, run_id: str, r: dict) -> None:
        try:
            conversation_id = self.runs.agent_conversation(r["agent_id"])
            error = self.runs.exhausted(conversation_id)  # then the chat doesn't fill with tasks that nobody does
            if not error:
                turn = self.runs.start(conversation_id, r["task"], "routine", r["name"])
                await asyncio.wait([turn])  # unlike awaiting it, this tells a stopped turn from this task being cancelled
                error = "Stopped" if turn.cancelled() else turn.result()
        except Exception as e:  # noqa: BLE001 - every failure becomes the run's error
            error = str(e) or type(e).__name__
        with connect() as db:
            db.execute(
                "UPDATE routine_runs SET status = ?, error = ?, finished_at = ? WHERE id = ?",
                ("failed" if error else "succeeded", error, stamp(now()), run_id),
            )


# The tools


def _user_timezone() -> str | None:
    with connect() as db:
        row = db.execute("SELECT value FROM settings WHERE key = 'timezone'").fetchone()
    return json.loads(row["value"]) if row else None


def tools(ctx: Context) -> list[Tool]:
    return [
        Tool(
            "create_routine", "Schedule work that you will do again and again, on your own.",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "A short name"},
                    "task": {"type": "string", "description": "What to do each time, complete enough to follow later"},
                    "schedule": {
                        "description": "Either an interval or a time of day, in the user's timezone",
                        "anyOf": [
                            {
                                "type": "object",
                                "properties": {"every_minutes": {"type": "integer", "description": "At least 5"}},
                                "required": ["every_minutes"],
                            },
                            {
                                "type": "object",
                                "properties": {
                                    "time": {"type": "string", "description": "24-hour HH:MM"},
                                    "days": {"type": "array", "items": {"type": "integer"}, "description": "0 is Monday, 6 is Sunday"},
                                },
                                "required": ["time", "days"],
                            },
                        ],
                    },
                },
                "required": ["name", "task", "schedule"],
            },
        ),
        Tool("list_routines", "List your routines, with their ids and latest runs.", {"type": "object", "properties": {}}),
        Tool(
            "delete_routine", "Delete one of your routines.",
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "The routine's id"},
                    "name": {"type": "string", "description": "The routine's exact name, which the user sees when asked to approve"},
                },
                "required": ["id", "name"],
            },
        ),
    ]


def prompt(ctx: Context) -> str:
    return (
        "You can do work on a schedule. When the user wants something done regularly, use create_routine. Each run is a "
        "message in your own chat with the user, and happens only while Index is open."
    )


def needs_approval(name: str, args: dict) -> bool:
    return name != "list_routines"


async def call(name: str, args: dict, ctx: Context) -> tuple[str, bool]:
    if name == "list_routines":
        keys = ("id", "name", "task", "schedule", "timezone", "paused", "next_run_at")
        return json.dumps([{**{k: r[k] for k in keys}, "latest_runs": r["runs"][:3]} for r in every(ctx.agent_id)]), False
    if name == "delete_routine":
        with connect() as db:
            found = db.execute(
                # The approval card shows the name, so it has to be the name of what is deleted.
                "DELETE FROM routines WHERE id = ? AND name = ? AND agent_id = ?",
                (str(args.get("id")), str(args.get("name")), ctx.agent_id),
            ).rowcount
        return ("Deleted.", False) if found else ("You have no routine with that id and name", True)
    timezone = _user_timezone()
    schedule = args.get("schedule")
    if not timezone and isinstance(schedule, dict) and "time" in schedule:
        return "The user's timezone isn't set. Ask them to choose it in Settings, then try again.", True
    try:
        r = create(RoutineIn.model_validate({**args, "agent_id": ctx.agent_id, "timezone": timezone or "UTC"}))
    except ValidationError as e:
        return problem(e), True
    except ValueError as e:
        return str(e), True
    first = datetime.fromisoformat(r["next_run_at"]).astimezone(ZoneInfo(r["timezone"]))
    return f"Created, with the id {r['id']}. It first runs on {first:%A %Y-%m-%d at %H:%M} ({r['timezone']}).", False
