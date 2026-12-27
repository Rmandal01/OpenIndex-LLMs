"""Routines, on a fake clock and with fake runs."""

import asyncio
import json
import time
from datetime import datetime, timedelta

import pytest

from backend.core import chat, routines
from backend.core.context import Context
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

    def start(self, conversation_id, content, source, source_name, hops=0):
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


# The tools


def call(agent_id, tool, /, **args):
    ctx = Context(conversation_id="c", agent_id=agent_id, agent_name="A", provider=None, model="m", runs=None, hops=0)
    return asyncio.run(routines.call(tool, args, ctx))


def test_an_agent_manages_only_its_own_routines(client, clock, agents, add):
    ada, bob = agents
    assert [routines.needs_approval(n, {}) for n in ("create_routine", "delete_routine", "list_routines")] == [True, True, False]
    morning = {"name": "Mail", "task": "Read mail", "schedule": {"time": "09:00", "days": [1]}}
    result, failed = call(ada, "create_routine", **morning)
    assert failed and "timezone" in result  # guessing would run it at the wrong hour
    with connect() as db:
        db.execute("INSERT INTO settings (key, value) VALUES ('timezone', '\"Europe/Oslo\"')")
    result, failed = call(ada, "create_routine", **morning, agent_id=bob)  # it can't choose whose routine it is
    assert not failed and "Tuesday 2026-03-03 at 09:00 (Europe/Oslo)" in result

    [mine] = json.loads(call(ada, "list_routines")[0])
    assert (mine["name"], mine["timezone"]) == ("Mail", "Europe/Oslo") and mine["id"] in result
    assert json.loads(call(bob, "list_routines")[0]) == []
    assert call(bob, "delete_routine", id=mine["id"], name="Mail")[1] is True
    assert len(client.get("/api/routines").json()) == 1
    assert call(ada, "delete_routine", id=mine["id"], name="Mail")[1] is False
    assert client.get("/api/routines").json() == []


def test_deleting_a_routine_takes_its_id_and_its_name(client, agents, add):
    mail, news = add(name="Mail"), add(name="News")
    [tool] = [t for t in routines.tools(None) if t.name == "delete_routine"]
    assert tool.schema["required"] == ["id", "name"]
    for args in ({"id": mail["id"]}, {"name": "Mail"}, {"id": mail["id"], "name": "News"}, {"id": mail["id"], "name": ""}):
        assert call(agents[0], "delete_routine", **args)[1] is True, args  # the card would show the wrong name, or none
    assert len(client.get("/api/routines").json()) == 2
    assert call(agents[0], "delete_routine", id=mail["id"], name="Mail")[1] is False
    assert [r["id"] for r in client.get("/api/routines").json()] == [news["id"]]


@pytest.mark.parametrize("args", [{}, {"schedule": "daily"}, {"name": "N", "task": "T", "schedule": {"every_minutes": 1}}])
def test_bad_routines_are_tool_errors(client, agents, args):
    result, failed = call(agents[0], "create_routine", **args)
    assert failed and "schedule" in result
    assert client.get("/api/routines").json() == []
