"""What an agent made or linked, for its page."""

import json
from uuid import uuid4

import pytest

from backend.database.db import connect

FIGURE = {"head": "dome", "body": "square"}


@pytest.fixture
def agents(client):
    return [client.post("/api/agents", json={"name": n, **FIGURE}).json()["id"] for n in ("Ada", "Bob")]


def chat(client, **who):
    return client.post("/api/conversations", json=who).json()["id"]


def say(cid, *texts, role="assistant", agent=None, tools=()):
    with connect() as db:
        db.executemany(
            "INSERT INTO messages (id, conversation_id, role, content, agent_id, tools) VALUES (?, ?, ?, ?, ?, ?)",
            [(str(uuid4()), cid, role, t, agent, json.dumps(tools)) for t in texts],
        )


def library(client, aid, **params):
    answer = client.get(f"/api/agents/{aid}/library", params=params)
    assert answer.status_code == 200
    return answer.json()


def texts(client, aid):
    return [r["content"] for r in library(client, aid)["replies"]]


def test_only_the_agents_own_replies_newest_first(client, agents):
    ada, bob = agents
    own, group = chat(client, agent_id=ada), chat(client, agent_ids=[bob, ada])
    say(own, "https://1.test", "nothing", "www.2.test")
    say(own, "https://user.test", role="user")
    say(group, "https://3.test", agent=ada)
    say(group, "https://bob.test", agent=bob)
    say(group, "https://deleted-agent.test")
    say(chat(client, agent_id=bob), "https://bob-2.test")
    say(chat(client), "https://no-agent.test")
    assert texts(client, ada) == ["https://3.test", "www.2.test", "https://1.test"]
    client.patch(f"/api/conversations/{own}", json={"hidden": True})  # search finds it too
    assert len(texts(client, ada)) == 3
    client.delete(f"/api/conversations/{own}")
    assert texts(client, ada) == ["https://3.test"]
    assert library(client, "unknown") == {"replies": [], "more": False}


def test_steps_carry_only_what_names_the_document(client, agents):
    made = {"app": "Google Docs", "tool": "create_file", "status": "done", "args": {"title": "Plan", "textContent": "x" * 5000, "n": 1},
            "result": "secret", "made": {"id": "A", "kind": "document"}}
    read = {"app": "Gmail", "tool": "get_thread", "status": "done", "args": {}, "result": "private mail"}
    say(chat(client, agent_id=agents[0]), "Done", tools=[read, made])
    [reply] = library(client, agents[0])["replies"]
    assert reply["tools"] == [{"app": "Google Docs", "status": "done", "args": {"title": "Plan"}, "made": made["made"]}]


def test_older_replies_come_in_parts(client, agents):
    say(chat(client, agent_id=agents[0]), *(f"https://x.test/{i}" for i in range(120)))
    seen, before, parts = [], {}, 0
    while True:
        part = library(client, agents[0], **before)
        seen += [r["content"] for r in part["replies"]]
        parts += 1
        if not part["more"]:
            break
        before = {"before": part["replies"][-1]["seq"]}
    assert parts == 3
    assert seen == [f"https://x.test/{i}" for i in reversed(range(120))]


def test_a_reply_to_a_routine_counts(client, agents):
    cid = chat(client, agent_id=agents[0])
    with connect() as db:
        db.execute("INSERT INTO messages (id, conversation_id, role, content, source, source_name) VALUES ('r', ?, 'user', 'https://task.test', 'routine', 'News')", (cid,))
    say(cid, "https://news.test")
    assert texts(client, agents[0]) == ["https://news.test"]
