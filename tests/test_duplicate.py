"""Duplicating an agent: what the copy has, and what it doesn't."""

import json

from test_alone import google  # noqa: F401 - a fixture

from backend.core.apps import GOOGLE_URLS
from backend.database.db import connect


def duplicate(client, aid):
    return client.post(f"/api/agents/{aid}/duplicate")


def test_a_copy_has_the_look_the_job_and_the_model_and_nothing_else(client):
    look = {"name": "Ada", "instructions": "Be brief.", "head": "dome", "body": "slight", "hue": 90, "mood": "calm", "group_name": "Work",
            "label": "Mail", "provider_id": "p", "model": "m"}
    ada = client.post("/api/agents", json={**look, "pinned": True}).json()["id"]
    client.patch(f"/api/agents/{ada}", json={"hidden": True})
    client.post("/api/conversations", json={"agent_id": ada})
    client.patch("/api/settings", json={"primary_agent_id": ada, "timezone": "Europe/Berlin"})
    client.post("/api/routines", json={"agent_id": ada, "name": "Tea", "task": "x", "schedule": {"every_minutes": 60}, "timezone": "Europe/Berlin"}).raise_for_status()
    with connect() as db:
        db.execute("INSERT INTO memories (id, agent_id, content) VALUES ('m', ?, 'Likes tea')", (ada,))
        db.execute("UPDATE agents SET saw_private = 1, saw_outside = 1")
    before = client.get("/api/agents").json()
    new = duplicate(client, ada).json()
    assert {k: new[k] for k in look} == {**look, "name": "Ada copy"} and not new["pinned"] and not new["hidden"]
    listed = {a["id"]: a for a in client.get("/api/agents").json()}
    assert listed.pop(new["id"])["conversation_id"] is None and [*listed.values()] == before
    with connect() as db:
        for table in ("conversations", "memories", "routines"):
            assert not db.execute(f"SELECT 1 FROM {table} WHERE agent_id = ?", (new["id"],)).fetchone()
        assert db.execute("SELECT saw_private + saw_outside FROM agents WHERE id = ?", (new["id"],)).fetchone()[0] == 0
    assert client.get("/api/settings").json()["primary_agent_id"] == ada


def test_mail_and_calendar_are_never_on_for_a_copy(client, google):  # noqa: F811
    def copy(on, off):
        with connect() as db:
            db.execute("UPDATE agents SET apps = ?, apps_off = ? WHERE id = ?", (json.dumps(on), json.dumps([GOOGLE_URLS[a] for a in off]), google.agent))
        new = duplicate(client, google.agent).json()
        return new["apps"], new["apps_off"]

    assert copy(["web", "gmail", "drive", "calendar"], ["docs"]) == (["web", "drive"], ["docs"])
    assert sorted(copy([], ["gmail", "calendar"])[1]) == ["calendar", "gmail"]  # off stays off
    assert copy(["web"], []) == (["web"], [])


def test_each_copy_has_a_name_of_its_own(client):
    def add(name):
        return client.post("/api/agents", json={"name": name, "head": "dome", "body": "slight"}).json()["id"]

    ada, long = add("Ada"), add("x" * 80)
    add("ada COPY 2")
    assert [duplicate(client, ada).json()["name"] for _ in range(3)] == ["Ada copy", "Ada copy 3", "Ada copy 4"]
    assert [duplicate(client, long).json()["name"] for _ in range(2)] == ["x" * 75 + " copy", "x" * 73 + " copy 2"]
    assert duplicate(client, "gone").status_code == 404
