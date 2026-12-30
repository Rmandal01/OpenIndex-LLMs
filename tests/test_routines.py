"""Routines, on a fake clock and with fake runs."""

import asyncio
import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.core import chat, routines
from backend.core.apps import GOOGLE_URLS
from backend.core.context import Context, Job
from backend.core.routines import Scheduler, next_run, stamp
from backend.database.db import connect


def at(text):
    return datetime.fromisoformat(text + "+00:00")


class Clock:
    def __init__(self):
        self.time = at("2026-03-02T12:00")  # a Monday

    def __call__(self):
        return self.time


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(routines, "now", clock)
    return clock


class FakeRuns:
    """Records what was started. Each turn ends with the next outcome: None, an error text, an exception or 'wait'."""

    def __init__(self, *outcomes):
        self.outcomes, self.started, self.turns = list(outcomes), [], []

    def exhausted(self, conversation_id):
        return None

    def agent_conversation(self, agent_id):
        return f"chat of {agent_id}"

    def start(self, conversation_id, content, source, source_name, hops=0, job=None):
        self.started.append((conversation_id, content, source, source_name))
        outcome = self.outcomes.pop(0) if self.outcomes else None

        async def turn():
            if outcome == "wait":
                await asyncio.Event().wait()
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        self.turns.append(asyncio.create_task(turn()))
        return self.turns[-1]


@pytest.fixture
def agents(client):
    return [client.post("/api/agents", json={"name": n, "head": "dome", "body": "square"}).json()["id"] for n in ("Ada", "Bob")]


@pytest.fixture
def add(client, clock, agents):
    def go(**change):
        body = {"agent_id": agents[0], "name": "News", "task": "Read the news", "schedule": {"every_minutes": 60},
                "timezone": "Europe/Oslo", **change}
        res = client.post("/api/routines", json=body)
        assert res.status_code == 200, res.text
        return res.json()

    return go


async def settle(scheduler):
    """Lets turns that can end do so."""
    for _ in range(10):
        await asyncio.sleep(0)


def get(client, rid):
    return next(r for r in client.get("/api/routines").json() if r["id"] == rid)


def outcomes(client, rid):
    return [(r["status"], r["error"]) for r in get(client, rid)["runs"]]


# When it runs next

DAILY = {"time": "02:30", "days": [0, 1, 2, 3, 4, 5, 6]}


@pytest.mark.parametrize("schedule, zone, after, expected", [
    ({"time": "09:00", "days": [0]}, "Europe/Oslo", "2026-03-02T07:59", "2026-03-02T08:00"),
    ({"time": "09:00", "days": [0]}, "Europe/Oslo", "2026-03-02T08:00", "2026-03-09T08:00"),  # strictly later
    ({"time": "09:00", "days": [0]}, "Europe/Oslo", "2026-03-23T08:00", "2026-03-30T07:00"),  # still 09:00 in summer time
    ({"time": "09:00", "days": [4]}, "Europe/Oslo", "2026-10-23T07:00", "2026-10-30T08:00"),  # and in winter time
    ({"time": "08:00", "days": [1]}, "Asia/Tokyo", "2026-03-02T12:00", "2026-03-02T23:00"),  # already Tuesday there
    ({"time": "20:00", "days": [0]}, "America/Los_Angeles", "2026-03-03T02:00", "2026-03-03T04:00"),  # still Monday there
    (DAILY, "Europe/Oslo", "2026-03-28T12:00", "2026-03-29T01:30"),  # 02:30 is skipped, so 03:30
    (DAILY, "Europe/Oslo", "2026-03-29T01:30", "2026-03-30T00:30"),
    (DAILY, "Europe/Oslo", "2026-10-24T12:00", "2026-10-25T00:30"),  # 02:30 comes twice; the first
    (DAILY, "Europe/Oslo", "2026-10-25T00:30", "2026-10-26T01:30"),  # and not the second
])
def test_times_of_day_follow_the_local_clock(schedule, zone, after, expected):
    assert next_run(schedule, zone, at(after)) == at(expected)


def test_intervals_keep_their_rhythm():
    hourly = {"every_minutes": 60}
    assert next_run(hourly, "UTC", at("2026-03-02T12:00")) == at("2026-03-02T13:00")
    start = at("2026-03-02T12:00")
    assert next_run(hourly, "UTC", at("2026-03-02T12:01"), start) == at("2026-03-02T13:00")
    assert next_run(hourly, "UTC", at("2026-03-02T15:20"), start) == at("2026-03-02T16:00")
    assert next_run(hourly, "UTC", at("2026-03-02T13:00"), start) == at("2026-03-02T14:00")


# The scheduler


def test_a_routine_waits_for_its_time_then_runs(client, clock, agents, add):
    routine = add()
    runs = FakeRuns(None, "Choose a model first", ValueError("broken"))

    async def go():
        scheduler = Scheduler(runs)
        for minutes, started in ((0, 0), (59, 0), (1, 1), (1, 1), (59, 2), (60, 3)):
            clock.time += timedelta(minutes=minutes)
            scheduler.tick()
            await settle(scheduler)
            assert len(runs.started) == started

    asyncio.run(go())
    assert runs.started[0] == (f"chat of {agents[0]}", "Read the news", "routine", "News")
    assert outcomes(client, routine["id"]) == [("failed", "broken"), ("failed", "Choose a model first"), ("succeeded", None)]
    last = get(client, routine["id"])
    assert last["runs"][0]["finished_at"] and last["next_run_at"] == stamp(at("2026-03-02T16:00"))


def test_missed_times_make_one_late_run_at_start(client, clock, add):
    interval, daily = add(), add(schedule={"time": "09:00", "days": [0, 1, 2, 3, 4, 5, 6]})
    clock.time += timedelta(days=5, minutes=10)
    runs = FakeRuns()

    async def go():
        scheduler = Scheduler(runs)
        scheduler.start()
        await settle(scheduler)
        await scheduler.close()

    asyncio.run(go())
    assert len(runs.started) == 2
    assert get(client, interval["id"])["next_run_at"] == stamp(at("2026-03-07T13:00"))
    assert get(client, daily["id"])["next_run_at"] == stamp(at("2026-03-08T08:00"))


def test_a_run_does_not_stay_running_after_index_closes(client, clock, add):
    killed, closed = add(), add()
    with connect() as db:
        db.execute("INSERT INTO routine_runs (id, routine_id, status) VALUES ('x', ?, 'running')", (killed["id"],))

    async def go():
        scheduler = Scheduler(FakeRuns("wait"))
        scheduler.start()  # ends what a killed Index left behind
        assert outcomes(client, killed["id"]) == [("failed", "Index was closed during this run")]
        assert scheduler.run_now(closed["id"])
        await settle(scheduler)
        assert outcomes(client, closed["id"]) == [("running", None)]
        await scheduler.close()

    asyncio.run(go())
    assert outcomes(client, closed["id"]) == [("failed", "Index was closed during this run")]


def test_a_routine_does_not_overlap_itself(client, clock, add):
    routine = add()
    runs = FakeRuns("wait")

    async def go():
        scheduler = Scheduler(runs)
        for _ in range(3):
            clock.time += timedelta(hours=1)
            scheduler.tick()
            await settle(scheduler)
        assert len(runs.started) == 1
        runs.turns[0].cancel()  # the user stopped it
        await settle(scheduler)
        assert outcomes(client, routine["id"]) == [("failed", "Stopped")]
        clock.time += timedelta(hours=1)
        scheduler.tick()
        await settle(scheduler)
        assert len(runs.started) == 2

    asyncio.run(go())


def test_paused_routines_do_not_run_or_catch_up(client, clock, add):
    routine = add()
    url = f"/api/routines/{routine['id']}"
    assert client.patch(url, json={"paused": True}).json()["paused"] is True
    clock.time += timedelta(hours=5, minutes=30)
    runs = FakeRuns()

    async def tick():
        scheduler = Scheduler(runs)
        scheduler.tick()
        await settle(scheduler)

    asyncio.run(tick())
    resumed = client.patch(url, json={"paused": False}).json()
    assert (resumed["paused"], resumed["next_run_at"]) == (False, stamp(at("2026-03-02T18:30")))
    asyncio.run(tick())
    assert runs.started == []


def test_the_last_20_runs_are_kept(client, clock, add):
    routine = add()

    async def go():
        scheduler = Scheduler(FakeRuns(*[str(i) for i in range(23)]))
        for _ in range(23):
            clock.time += timedelta(hours=1)
            scheduler.tick()
            await settle(scheduler)

    asyncio.run(go())
    assert [error for _, error in outcomes(client, routine["id"])] == [str(i) for i in range(22, 2, -1)]


def test_the_loop_survives_an_error(client, clock, add, monkeypatch):
    add()
    clock.time += timedelta(hours=1)
    monkeypatch.setattr(routines, "POLL", 0)
    tick, runs, failures = Scheduler.tick, FakeRuns(), [OSError("disk")]

    def flaky(self):
        if failures:
            raise failures.pop()
        tick(self)

    monkeypatch.setattr(Scheduler, "tick", flaky)

    async def go():
        scheduler = Scheduler(runs)
        scheduler.start()
        await settle(scheduler)
        await scheduler.close()

    asyncio.run(go())
    assert len(runs.started) == 1


# The routes


def test_routines_are_checked(client, add, agents):
    good = {"agent_id": agents[0], "name": "N", "task": "T", "schedule": {"every_minutes": 5}, "timezone": "UTC"}
    assert client.post("/api/routines", json=good).status_code == 200
    for schedule in (
        {"every_minutes": 4}, {}, {"time": "9:00", "days": [0]}, {"time": "24:00", "days": [0]}, {"time": "09:00", "days": []},
        {"time": "09:00", "days": [7]}, {"time": "09:00"}, {"every_minutes": 5, "time": "09:00", "days": [0]},
    ):
        assert client.post("/api/routines", json={**good, "schedule": schedule}).status_code == 422, schedule
    for change in ({"timezone": "Mars/Base"}, {"timezone": "../etc/passwd"}, {"timezone": ""}, {"name": " "}, {"task": ""}):
        assert client.post("/api/routines", json={**good, **change}).status_code == 422, change
    res = client.post("/api/routines", json={**good, "agent_id": "nobody"})
    assert (res.status_code, res.json()["detail"]) == (400, "This agent no longer exists")


def test_an_agent_has_at_most_50_routines(client, add, agents):
    first = [add() for _ in range(50)][0]
    body = {k: first[k] for k in ("agent_id", "name", "task", "schedule", "timezone")}
    assert client.post("/api/routines", json=body).status_code == 400
    assert client.put(f"/api/routines/{first['id']}", json={**body, "name": "Renamed"}).status_code == 200
    other = add(agent_id=agents[1])
    assert client.put(f"/api/routines/{other['id']}", json=body).status_code == 400


def test_editing_keeps_the_next_time_unless_the_schedule_changes(client, clock, add):
    routine = add()
    url, body = f"/api/routines/{routine['id']}", {k: routine[k] for k in ("agent_id", "name", "task", "schedule", "timezone")}
    clock.time += timedelta(minutes=30)
    renamed = client.put(url, json={**body, "name": "Renamed"}).json()
    assert (renamed["name"], renamed["next_run_at"]) == ("Renamed", routine["next_run_at"])
    moved = client.put(url, json={**body, "schedule": {"every_minutes": 5}}).json()
    assert moved["next_run_at"] == stamp(at("2026-03-02T12:35"))
    assert client.delete(url).status_code == 200
    for res in (client.delete(url), client.put(url, json=body), client.patch(url, json={"paused": True}),
                client.post(f"{url}/test", json={})):
        assert res.status_code == 404


def test_a_test_run_leaves_the_schedule_alone(client, add):
    routine = add()
    runs = FakeRuns("wait")
    url = f"/api/routines/{routine['id']}/test"
    with client:  # one event loop for all requests
        client.app.state.scheduler = Scheduler(runs)
        tested = client.post(url, json={}).json()
        assert [r["status"] for r in tested["runs"]] == ["running"]
        assert tested["next_run_at"] == routine["next_run_at"]
        res = client.post(url, json={})
        assert (res.status_code, res.json()["detail"]) == (400, "This routine is already running")


def test_a_real_run_posts_in_the_agents_chat(client, add, monkeypatch):
    class Model:
        async def stream(self, model, system, messages, tools=()):
            yield "All quiet."

    monkeypatch.setattr(chat, "from_row", lambda row: Model())
    routine = add()
    with client:

        def outcome():
            client.post(f"/api/routines/{routine['id']}/test", json={})
            for _ in range(200):
                run = get(client, routine["id"])["runs"][0]
                if run["status"] != "running":
                    return run["status"], run["error"]
                time.sleep(0.01)

        assert outcome() == ("failed", "Choose a model first")
        client.patch("/api/settings", json={"last_model": {"provider_id": "p", "id": "m", "name": "M"}})
        assert outcome() == ("succeeded", None)
        [conversation] = client.get("/api/conversations").json()
        messages = client.get(f"/api/conversations/{conversation['id']}/messages").json()
    assert conversation["agent_id"] == routine["agent_id"]
    assert [(m["role"], m["content"], m["source"], m["source_name"]) for m in messages] == [
        ("user", "Read the news", "routine", "News"), ("assistant", "All quiet.", "user", None),
    ]


def test_routines_go_with_their_agent(client, add, agents):
    add()
    client.delete(f"/api/agents/{agents[0]}")
    assert client.get("/api/routines").json() == []


# Once and monthly


def test_once_and_monthly(clock):
    once = {"date": "2026-03-29", "time": "02:30"}  # skipped when clocks go forward, so an hour later
    assert next_run(once, "Europe/Berlin", at("2026-03-02T12:00")) == at("2026-03-29T01:30")
    assert next_run(once, "Europe/Berlin", at("2026-03-29T01:30")) is None

    def times(day, after, n=4):
        found, t = [], at(after)
        for _ in range(n):
            t = next_run({"time": "09:00", "month_day": day}, "UTC", t)
            found.append(f"{t:%m-%d}")
        return found

    assert times(31, "2027-01-15T00:00") == ["01-31", "02-28", "03-31", "04-30"]
    assert times(-1, "2028-01-31T09:00") == ["02-29", "03-31", "04-30", "05-31"]
    assert times(1, "2026-12-01T09:00", 2) == ["01-01", "02-01"]


@pytest.mark.parametrize("schedule", [
    {"date": "2026-02-30", "time": "09:00"}, {"date": "9999-12-31", "time": "09:00"}, {"date": "2026-03-01"}, {"time": "09:00", "month_day": 0},
    {"time": "09:00", "month_day": 32}, {"time": "09:00", "month_day": 1, "days": [1]}, {"in_minutes": 5},
])
def test_wrong_times_are_refused(client, clock, agents, schedule):
    body = {"agent_id": agents[0], "name": "N", "task": "T", "schedule": schedule, "timezone": "UTC"}
    assert client.post("/api/routines", json=body).status_code == 422
    passed = {**body, "schedule": {"date": "2026-03-02", "time": "12:00"}}
    assert client.post("/api/routines", json=passed).status_code == 400


def ticks(runs, *moves, clock):
    """Lets time pass, and looks at the clock after each move."""
    async def go():
        scheduler = Scheduler(runs)
        for move in moves:
            clock.time += move
            scheduler.tick()
            await settle(scheduler)

    asyncio.run(go())


def test_once_runs_once_even_late_and_stays_as_done(client, clock, add):
    once = add(schedule={"date": "2026-03-02", "time": "14:00"})  # in Oslo, so in an hour
    assert once["next_run_at"] == stamp(at("2026-03-02T13:00"))
    runs = FakeRuns()
    ticks(runs, timedelta(minutes=59), timedelta(days=3), timedelta(days=400), clock=clock)
    assert len(runs.started) == 1
    done = get(client, once["id"])
    assert (done["next_run_at"], done["paused"], len(done["runs"])) == (None, False, 1)
    assert done["schedule"] == {"date": "2026-03-02", "time": "14:00"}


def test_a_paused_one_whose_time_has_passed_cannot_be_resumed(client, clock, add):
    once = add(schedule={"date": "2026-03-02", "time": "14:00"})
    url = f"/api/routines/{once['id']}"
    assert client.patch(url, json={"paused": True}).json()["paused"]
    clock.time += timedelta(days=1)
    res = client.patch(url, json={"paused": False})
    assert res.status_code == 400 and "passed" in res.json()["detail"] and get(client, once["id"])["paused"]


# An older Index with the same data


def older_tick(now):
    """What an older version does with the table, as in its tick()."""
    with connect() as db:
        return [r["id"] for r in db.execute("SELECT * FROM routines WHERE NOT paused AND next_run_at <= ?", (stamp(now),))]


@pytest.mark.parametrize("schedule", [{"date": "2026-03-03", "time": "09:00"}, {"time": "09:00", "month_day": 3}])
def test_going_back_and_forward_again(client, clock, add, schedule):
    new, daily = add(schedule=schedule), add(schedule={"time": "09:00", "days": [1]})
    with connect() as db:
        old = {r["id"]: dict(r) for r in db.execute("SELECT * FROM routines")}
    assert older_tick(at("2026-06-01T00:00")) == [daily["id"]]
    assert old[daily["id"]]["plan"] is None and old[new["id"]]["paused"] == 1
    kept = json.loads(old[new["id"]]["schedule"])
    assert routines.Every.model_validate(kept) and next_run(kept, "UTC", clock.time) - clock.time == timedelta(days=365)

    with connect() as db:  # there somebody resumes and renames it. pause() works out the next run from then on
        db.execute("UPDATE routines SET paused = 0, next_run_at = ?, name = 'Renamed', task = 'Other' WHERE id = ?",
                   (stamp(next_run(kept, "UTC", clock.time)), new["id"]))
    assert older_tick(at("2026-12-31T00:00")) == [daily["id"]]
    runs = FakeRuns()
    ticks(runs, timedelta(0), clock=clock)
    assert not runs.started  # nothing starts by itself, back in this version
    now_ = get(client, new["id"])
    assert (now_["name"], now_["task"], now_["schedule"], now_["paused"]) == ("Renamed", "Other", schedule, False)
    assert now_["next_run_at"] == new["next_run_at"]
    clock.time = at("2026-03-03T08:00")
    ticks(runs, timedelta(0), timedelta(minutes=1), clock=clock)
    assert sorted(s[3] for s in runs.started) == ["News", "Renamed"]


def test_a_hosted_index_wakes_up_for_the_real_time(client, clock, add):
    add(schedule={"date": "2026-03-03", "time": "09:00"})
    paused = add(schedule={"date": "2026-03-02", "time": "15:00"})
    client.patch(f"/api/routines/{paused['id']}", json={"paused": True})
    with connect() as db:
        assert db.execute("SELECT min(next_run_at) FROM routine_plans WHERE NOT paused").fetchone()[0] == stamp(at("2026-03-03T08:00"))


@pytest.mark.parametrize("schedule", ['{"every": "day"}', "{}", "[]", "?"])
def test_a_damaged_schedule_stops_only_its_own_routine(client, clock, add, schedule):
    bad, good = add(), add()
    with connect() as db:
        db.execute("UPDATE routines SET schedule = ? WHERE id = ?", (schedule, bad["id"]))
    runs = FakeRuns()
    ticks(runs, timedelta(hours=1), timedelta(0), timedelta(0), clock=clock)
    assert len(runs.started) == 1
    with connect() as db:
        rows = db.execute("SELECT routine_id, status, error FROM routine_runs ORDER BY status").fetchall()
    assert [tuple(row) for row in rows] == [(bad["id"], "failed", routines.UNREAD), (good["id"], "succeeded", None)]


# The tools, and the question


class There:
    """The runs that a tool sees: whether the user began this turn, and what was started."""

    def __init__(self, began=True, hosted=False):
        self.began, self.started = began, []
        self.apps = SimpleNamespace(challenges={}, hosted=hosted, expect=lambda id, kind=None: None)
        self.scheduler = SimpleNamespace(run_now=lambda id: self.started.append(id) or True)

    def user_began(self, conversation_id):
        return self.began


def context(agent_id, there=None):
    return Context(conversation_id="c", agent_id=agent_id, agent_name="A", provider=None, model="m", runs=there or There(), hops=0)


def call(agent_id, tool, /, **args):
    return asyncio.run(routines.call(tool, args, context(agent_id)))


def wish(agent_id, tool, /, *, answer="allow", ctx=None, meanwhile=None, wrote=False, **args):
    """The call as the page gets it, with the question in `routine` if there was one."""
    run = {"id": "r", "tool": tool, "args": args, "status": "running", "result": ""}

    async def ask(_):
        if meanwhile:
            meanwhile()
        return answer

    async def go():
        async for _ in routines.carry_out(run, ctx or context(agent_id), ask, lambda: wrote):
            assert run["status"] == "waiting" and not run["can_always_allow"]

    asyncio.run(go())
    return run


@pytest.fixture
def oslo(client):
    client.patch("/api/settings", json={"timezone": "Europe/Oslo"}).raise_for_status()


@pytest.fixture
def apps(client, agents):
    """Gmail (nothing decided), Drive (off), a web app that is on, and one that isn't."""
    with connect() as db:
        for id, url in (("gmail", GOOGLE_URLS["gmail"]), ("drive", GOOGLE_URLS["drive"]), ("web", "https://web.test"), ("other", "https://other.test")):
            db.execute("INSERT INTO apps (id, name, transport, url, always_allow) VALUES (?, ?, 'http', ?, ?)",
                       (id, id.title(), url, '["fetch"]' if id == "web" else '["send_message", "trash_message"]' if id == "gmail" else "[]"))
        db.execute("UPDATE agents SET apps = '[\"web\"]', apps_off = ? WHERE id = ?", (json.dumps([GOOGLE_URLS["drive"]]), agents[0]))


MAIL = {"name": "Mail", "task": "Read mail", "schedule": {"time": "09:00", "days": [1]}, "apps": []}


@pytest.mark.parametrize("time, days, said", [
    ("2026-03-02T01:35", [0, 1, 2, 3, 4], "today, Monday 2026-03-02 09:00"),
    ("2026-03-02T12:00", [0, 1, 2, 3, 4], "tomorrow, Tuesday 2026-03-03 09:00"),
    ("2026-03-02T12:00", [2], "on Wednesday 2026-03-04 09:00"),
    ("2026-03-02T23:30", [1], "today, Tuesday 2026-03-03 09:00"),  # already Tuesday in Oslo
])
def test_the_result_says_today_or_tomorrow(client, clock, agents, oslo, time, days, said):
    clock.time = at(time)
    run = wish(agents[0], "create_routine", **MAIL | {"schedule": {"time": "09:00", "days": days}})
    assert f"It runs next {said} (Europe/Oslo)." in run["result"]


def test_a_routine_is_only_created_after_the_yes(client, clock, agents, oslo):
    ada, bob = agents
    run = wish(ada, "create_routine", **MAIL)
    assert run["status"] == "done" and "It runs next tomorrow, Tuesday 2026-03-03 09:00 (Europe/Oslo)." in run["result"]
    card = run["routine"]
    assert (card["agent"], card["before"], card["awake"], card["review"]) == ("A", None, False, False)
    assert card["after"] == {"name": "Mail", "task": "Read mail", "schedule": MAIL["schedule"], "timezone": "Europe/Oslo", "paused": False,
                             "next_run_at": stamp(at("2026-03-03T08:00")), "apps": []}
    [mine] = json.loads(call(ada, "list_routines")[0])
    assert (mine["name"], mine["timezone"], mine["done"]) == ("Mail", "Europe/Oslo", False) and mine["id"] in run["result"]
    assert json.loads(call(bob, "list_routines")[0]) == []
    for answer, status in (("deny", "denied"), ("expired", "denied"), ("skipped", "stopped"), ("always", "denied")):
        assert wish(ada, "create_routine", **MAIL, answer=answer)["status"] == status
    assert wish(ada, "create_routine", **MAIL, wrote=True)["status"] == "stopped"
    assert len(client.get("/api/routines").json()) == 1


@pytest.mark.parametrize("change", [
    {"schedule": "daily"}, {"schedule": {"every_minutes": 1}}, {"schedule": {"date": "2026-03-02", "time": "09:00"}}, {"schedule": {"in_minutes": 0}},
    {"schedule": {"in_minutes": True}}, {"name": " "}, {"task": None}, {"apps": "Gmail"}, {"apps": ["Nothing"]}, {"apps": ["Drive"]}, {"apps": ["Other"]},
    {"agent_id": "x"}, {"timezone": "UTC"}, {"paused": True},
])
def test_what_is_wrong_goes_back_to_the_model_without_a_question(client, clock, agents, oslo, apps, change):
    run = wish(agents[0], "create_routine", **{**MAIL, **change})
    assert run["status"] == "error" and "wasn't asked" in run["result"] and "routine" not in run
    assert client.get("/api/routines").json() == []


def test_without_a_timezone_only_intervals_and_soon_work(client, clock, agents):
    assert "timezone" in wish(agents[0], "create_routine", **MAIL)["result"]  # guessing would run it at the wrong hour
    clock.time += timedelta(seconds=20)
    soon = wish(agents[0], "create_routine", **{**MAIL, "schedule": {"in_minutes": 20}})["routine"]["after"]
    assert (soon["schedule"], soon["next_run_at"]) == ({"date": "2026-03-02", "time": "12:21"}, stamp(at("2026-03-02T12:21")))


def test_only_in_a_turn_that_the_user_began(client, clock, agents, oslo, add):
    mine = add()
    for tool, args in (("create_routine", MAIL), ("change_routine", {"id": mine["id"], "paused": True}), ("delete_routine", {"id": mine["id"], "name": "News"})):
        run = wish(agents[0], tool, ctx=context(agents[0], There(began=False)), **args)
        assert (run["status"], run["result"]) == ("error", routines.NOT_BEGUN) and "routine" not in run
    there = There(began=False)
    assert asyncio.run(routines.call("run_routine", {"id": mine["id"]}, context(agents[0], there))) == (routines.NOT_BEGUN, True) and not there.started
    assert get(client, mine["id"]) == mine


def test_after_a_no_the_same_isnt_asked_again_in_this_turn(client, clock, agents, oslo):
    ctx = context(agents[0])
    assert "routine" in wish(agents[0], "create_routine", ctx=ctx, answer="deny", **MAIL)
    again = wish(agents[0], "create_routine", ctx=ctx, **{**MAIL, "name": "Post"})
    assert again["status"] == "denied" and "routine" not in again


def test_changing_shows_before_and_after(client, clock, agents, oslo, add, apps):
    mine, others = add(), add(agent_id=agents[1])
    run = wish(agents[0], "change_routine", id=mine["id"], schedule={"time": "08:00", "month_day": -1}, apps=["gmail"])
    card = run["routine"]
    assert (card["before"]["schedule"], card["before"]["apps"]) == ({"every_minutes": 60}, None)
    assert (card["after"]["name"], card["after"]["next_run_at"]) == ("News", stamp(at("2026-03-31T06:00")))
    saved = get(client, mine["id"])
    assert (saved["schedule"], saved["apps"], saved["task"]) == ({"time": "08:00", "month_day": -1}, ["gmail"], "Read the news")
    assert wish(agents[0], "change_routine", id=mine["id"], paused=True)["routine"]["after"]["paused"] and get(client, mine["id"])["paused"]
    clock.time += timedelta(days=40)
    back = wish(agents[0], "change_routine", id=mine["id"], paused=False)
    assert back["routine"]["after"]["next_run_at"] == get(client, mine["id"])["next_run_at"] == stamp(at("2026-04-30T06:00"))
    for args in ({"id": others["id"], "name": "Mine"}, {"id": "x", "name": "Y"}, {"id": mine["id"]}, {"id": mine["id"], "name": "News"}, {"id": mine["id"], "paused": "no"}):
        assert "routine" not in wish(agents[0], "change_routine", **args), args


def test_deleting_takes_its_id_and_its_name(client, clock, agents, add):
    mail, news = add(name="Mail"), add(name="News")
    for args in ({"id": mail["id"]}, {"name": "Mail"}, {"id": mail["id"], "name": "News"}, {"id": mail["id"], "name": ""}):
        assert "routine" not in wish(agents[0], "delete_routine", **args), args
    assert "routine" not in wish(agents[1], "delete_routine", id=mail["id"], name="Mail")
    run = wish(agents[0], "delete_routine", id=mail["id"], name="Mail")
    assert run["result"] == "Deleted." and run["routine"]["before"]["name"] == "Mail" and run["routine"]["after"] is None
    assert [r["id"] for r in client.get("/api/routines").json()] == [news["id"]]


def test_a_yes_does_nothing_if_the_routine_changed_meanwhile(client, clock, agents, oslo, add):
    for change in ({"task": "Other"}, {"agent_id": agents[1]}, None):
        for tool, args in (("change_routine", {"name": "New"}), ("delete_routine", {"name": "News"})):
            mine = add()
            url = f"/api/routines/{mine['id']}"
            run = wish(agents[0], tool, id=mine["id"], **args, meanwhile=lambda: client.put(url, json={**mine, **change}) if change else client.delete(url))
            assert (run["status"], run["result"]) == ("error", routines.CHANGED)
            if change:
                assert get(client, mine["id"])["name"] == "News"


def test_a_yes_after_the_time_has_passed_creates_nothing(client, clock, agents, oslo):
    def later():
        clock.time += timedelta(minutes=10)

    run = wish(agents[0], "create_routine", **{**MAIL, "schedule": {"in_minutes": 5}}, meanwhile=later)
    assert run["status"] == "error" and "passed" in run["result"] and client.get("/api/routines").json() == []


def test_the_question_says_what_the_apps_may_do(client, clock, agents, oslo, apps):
    def card(hosted=False, **change):
        return wish(agents[0], "create_routine", ctx=context(agents[0], There(hosted=hosted)), answer="deny", **{**MAIL, **change})["routine"]

    both = card(apps=["Web", "gmail"])["after"]["apps"]
    assert both == [{"name": "Web", "kind": None, "free": False, "always": ["fetch"]},
                    {"name": "Gmail", "kind": "gmail", "free": True, "always": ["trash_message"]}]  # no mail is sent in a run
    assert [card(hosted, schedule={"every_minutes": m})["awake"] for hosted, m in ((True, 59), (True, 60), (False, 5))] == [True, False, False]
    client.patch("/api/settings", json={"act_alone": False, "auto_review": True}).raise_for_status()
    strict = card(apps=["Gmail"])
    assert strict["after"]["apps"][0]["free"] is False and strict["review"] is True


def test_apps_are_chosen_again_for_another_agent(client, clock, agents, add, apps):
    mine = add(apps=["web", "gmail"])
    url, body = f"/api/routines/{mine['id']}", {k: mine[k] for k in ("agent_id", "name", "task", "schedule", "timezone")}
    assert client.put(url, json={**body, "name": "Same"}).json()["apps"] == ["web", "gmail"]
    client.put(f"/api/agents/{agents[0]}", json={"name": "Ada", "head": "dome", "body": "square", "apps": []}).raise_for_status()
    assert client.put(url, json={**body, "apps": ["web", "gmail"]}).status_code == 200  # had both, and gets none that is off
    assert client.put(url, json={**body, "agent_id": agents[1], "apps": ["web", "gmail"]}).status_code == 400
    assert client.put(url, json={**body, "agent_id": agents[1]}).json()["apps"] == []
    assert client.post("/api/routines", json={**body, "apps": ["other"]}).status_code == 400


def test_trying_a_routine(client, clock, agents, add):
    mine, paused, done = add(), add(), add(schedule={"date": "2026-03-02", "time": "14:00"})
    client.patch(f"/api/routines/{paused['id']}", json={"paused": True})
    ticks(FakeRuns(), timedelta(hours=1), clock=clock)
    there = There()

    def attempt(ctx, id, agent=0):
        return asyncio.run(routines.call("run_routine", {"id": id}, ctx))[1]

    for id in (paused["id"], done["id"], "x", None):
        assert attempt(context(agents[0], there), id)
    assert attempt(context(agents[1], there), mine["id"]) and there.started == []
    ctx = context(agents[0], there)
    assert [attempt(ctx, mine["id"]) for _ in range(2)] == [False, True] and there.started == [mine["id"]]


def test_a_run_knows_the_time_and_when_it_was_late(clock):
    job = Job(timezone="Europe/Oslo", planned=clock.time - timedelta(minutes=4))
    assert json.loads(routines.note("N", "T", job)[20:-1]) == {"name": "N", "task": "T", "now": "Monday 2026-03-02 13:00 (Europe/Oslo)"}
    job.planned -= timedelta(hours=5)
    assert json.loads(routines.note("N", "T", job)[20:-1])["planned_for"] == "Monday 2026-03-02 07:56 (Europe/Oslo)"
    job.last = clock.time - timedelta(hours=1)
    assert json.loads(routines.note("N", "T", job)[20:-1])["last_run"] == "Monday 2026-03-02 12:00 (Europe/Oslo)"
    assert routines.note("N", "T") == '[Scheduled routine: {"name": "N", "task": "T"}]'
