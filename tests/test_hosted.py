"""The routes a hosted Index has for its gateway."""

import sqlite3
from types import SimpleNamespace

import pytest

from backend.api import hosted
from backend.database.db import connect

LOOK = {"head": "dome", "body": "square"}


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(hosted, "time", SimpleNamespace(monotonic=lambda: clock.now))
    return clock


def idle(client):
    res = client.get("/api/idle")
    assert res.status_code == 200
    return res.json()


def test_only_the_users_actions_and_turns_count_as_activity(client, clock):
    assert idle(client) == {"busy": False, "idle_seconds": 0, "next_run_at": None}
    clock.now += 700
    client.get("/api/conversations")  # what an open page does every few seconds
    assert idle(client)["idle_seconds"] == 700
    assert client.post("/api/agents", json={"name": "Ada", **LOOK}).status_code == 200
    assert idle(client)["idle_seconds"] == 0

    runs = client.app.state.scheduler.runs
    for running, start in ((runs.live, lambda: runs.live.update(c=None)), (runs.background, lambda: runs.background.add("c"))):
        clock.now += 700
        start()  # a turn, then one waiting for its chat to be free
        assert idle(client)["busy"] and idle(client)["idle_seconds"] == 0
        running.clear()
        clock.now += 5
        assert not idle(client)["busy"] and idle(client)["idle_seconds"] == 5


def test_the_next_run_is_the_earliest_that_is_not_paused(client):
    agent = client.post("/api/agents", json={"name": "Ada", **LOOK}).json()["id"]
    first, second = sorted((client.post("/api/routines", json={
        "agent_id": agent, "name": "r", "task": "t", "schedule": {"every_minutes": n}, "timezone": "UTC",
    }).json() for n in (60, 5)), key=lambda r: r["next_run_at"])
    assert idle(client)["next_run_at"] == first["next_run_at"]
    client.patch(f"/api/routines/{first['id']}", json={"paused": True})
    assert idle(client)["next_run_at"] == second["next_run_at"]


def test_a_backup_is_the_whole_database_and_never_a_file(client, tmp_path):
    client.post("/api/agents", json={"name": "Ada", **LOOK})
    before = sorted(p.name for p in tmp_path.iterdir())
    with connect() as db:  # not committed yet, so it isn't part of the backup
        db.execute("INSERT INTO settings VALUES ('later', '1')")
        res = client.get("/api/backup")
    assert [n for n in sorted(p.name for p in tmp_path.iterdir()) if n not in before and not n.startswith("index.sqlite-")] == []
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert int(res.headers["content-length"]) == len(res.content)
    copy = tmp_path / "copy.sqlite"
    copy.write_bytes(res.content)
    db = sqlite3.connect(copy)
    assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert db.execute("SELECT name FROM agents").fetchall() == [("Ada",)]
    assert db.execute("SELECT * FROM settings").fetchall() == []
    db.close()


@pytest.mark.parametrize("path", ["idle", "backup"])
def test_they_need_the_token(client, path):
    assert client.get(f"/api/{path}", headers={"X-Index-Token": "wrong"}).status_code == 401
