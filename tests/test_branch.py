"""Branching: a new chat with the messages up to one, that is just as careful as the old one."""

import asyncio
import json

import pytest
from test_alone import agent, google, new_chat  # noqa: F401 - a fixture
from test_past import run
from test_reply_to import group, save, saved  # noqa: F401 - a fixture
from test_runs import Model, agents, collect, go  # noqa: F401 - a fixture

from backend.core import alone
from backend.core.apps import Apps
from backend.database.db import connect


def branch(client, cid, mid):
    return client.post(f"/api/conversations/{cid}/branch", json={"message_id": mid})


def chats(client):
    return {c["id"]: c for c in client.get("/api/conversations").json()}


def test_it_copies_up_to_the_message_and_leaves_the_old_chat_alone(client, agents):  # noqa: F811
    cid = agents[1]
    client.patch(f"/api/conversations/{cid}", json={"title": "Trip", "pinned": True})
    save(cid, "q", "Ideas?", "user")
    save(cid, "r", "Every day", "user", source="routine", source_name="Tea")
    save(cid, "a", "Three.", tools=[run()])
    save(cid, "b", "More?", "user")
    save(cid, "c", "Four.")
    with connect() as db:
        db.execute("UPDATE messages SET reply_to_id = 'q', created_at = '2026-01-01T00:00:00.000Z' WHERE id = 'a'")
    before = saved(client, cid)
    new = branch(client, cid, "a").json()
    assert (new["title"], new["agent_id"], new["pinned"], new["activity"]) == ("Branch of Trip", chats(client)[cid]["agent_id"], 0, None)
    assert not chats(client)[new["id"]]["unread"]
    copied = saved(client, new["id"])
    same = lambda m: {k: v for k, v in m.items() if k not in ("id", "seq", "conversation_id", "reply_to_id")}  # noqa: E731
    assert [same(m) for m in copied] == [same(m) for m in before[:3]]
    assert copied[2]["reply_to_id"] == copied[0]["id"] and not {m["id"] for m in copied} & {m["id"] for m in before}
    client.delete(f"/api/conversations/{new['id']}")
    assert saved(client, cid) == before
    client.patch(f"/api/conversations/{cid}", json={"title": "x" * 80})
    assert branch(client, cid, "a").json()["title"] == f"Branch of {'x' * 70}"


@pytest.mark.parametrize("marks", [(0, 0), (0, 1), (1, 0), (1, 1)])
def test_it_takes_over_what_the_chat_has_read_also_after_that_message(client, agents, marks):  # noqa: F811
    cid = agents[1]
    save(cid, "a", "Before it read anything")
    save(cid, "b", "After", tools=[run()])
    alone.saw(cid, *marks)
    assert alone.marks(branch(client, cid, "a").json()["id"]) == tuple(map(bool, marks))


def test_open_steps_are_stopped_for_good(client, agents):  # noqa: F811
    cid = agents[1]
    steps = [{**run(), "id": s, "status": s, "sign_in": {"id": "s", "url": "https://x.test"}} for s in ("waiting", "running", "done", "denied")]
    save(cid, "a", "Hm", tools=steps)
    new = branch(client, cid, "a").json()["id"]
    copied = saved(client, new)[0]["tools"]
    assert [s["status"] for s in copied] == ["stopped", "stopped", "done", "denied"] and "sign_in" not in json.dumps(copied)
    assert client.post("/api/approvals/waiting", json={"decision": "allow"}).status_code == 404


def test_what_is_not_there_makes_no_chat(client, agents):  # noqa: F811
    cid, other = agents[1], client.post("/api/conversations", json={}).json()["id"]
    save(cid, "q", "Hello", "user")
    save(cid, "a", "Hi")
    before = chats(client).keys()
    for c, m in ((other, "a"), (cid, "q"), (cid, "gone"), ("gone", "a")):
        assert branch(client, c, m).status_code == 404
    assert chats(client).keys() == before


def test_during_a_reply(client, agents, monkeypatch):  # noqa: F811
    """Only what is saved is copied, nothing runs in the branch, and the reply goes on."""
    cid = agents[1]
    save(cid, "a", "Hi")

    async def test(r):
        gate = asyncio.Event()
        Model(monkeypatch, [gate, "ok"])
        events = await r.stream(cid, "p", "m", "And now?")
        first = await anext(events)
        assert branch(client, cid, first["id"]).status_code == 404
        new = branch(client, cid, "a").json()["id"]
        assert not r.state(new) and len(saved(client, new)) == 1
        gate.set()
        await collect(events)
        assert [m["content"] for m in saved(client, cid)] == ["Hi", "And now?", "ok"] and len(saved(client, new)) == 1

    go(test)


def test_in_a_group_only_the_agent_that_made_a_document_has_it(client, google):  # noqa: F811
    bob = agent(client, "Bob")
    cid = client.post("/api/conversations", json={"agent_ids": [bob, google.agent]}).json()["id"]
    save(cid, "a", "Made it.", tools=[{**run(), "made": {"id": "document-1", "kind": "document"}, "alone": True}], agent=google.agent, name="Ada")
    new = branch(client, cid, "a").json()
    assert new["agent_ids"] == [bob, google.agent]
    made = lambda who: alone.Alone(new["id"], who, Apps(), [])._made("document-1")  # noqa: E731
    assert (made(google.agent), made(bob)) == ("before", None)
