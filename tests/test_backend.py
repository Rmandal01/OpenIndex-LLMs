import asyncio
import json

import httpx
import keyring
import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.core import chat
from backend.core.apps import Apps, Connection
from backend.database.db import connect
from backend.providers import registry
from backend.providers.base import Message, ProviderError, Tool, ToolCall, Usage
from backend.providers.openai_compat import OpenAICompatible

TOKEN = "test-token"


class FakeProvider:
    """Replies with `parts`. Given a list of lists, replies with the next list on each call (one per tool round)."""

    def __init__(self, parts):
        self.rounds = parts if parts and isinstance(parts[0], list) else [parts]
        self.seen, self.calls = None, []

    async def stream(self, model, system, messages, tools=()):
        self.seen = (system, messages)
        self.calls.append((system, list(messages), [t.name for t in tools]))
        for part in self.rounds[min(len(self.calls), len(self.rounds)) - 1]:
            if isinstance(part, Exception):
                raise part
            yield part


@pytest.fixture
def keys(monkeypatch):
    store = {}
    monkeypatch.setattr(keyring, "get_password", lambda s, u: store.get(u))
    monkeypatch.setattr(keyring, "set_password", lambda s, u, p: store.__setitem__(u, p))
    monkeypatch.setattr(keyring, "delete_password", lambda s, u: store.pop(u))
    return store


@pytest.fixture
def client(tmp_path, monkeypatch, keys):
    monkeypatch.setenv("INDEX_DATA_DIR", str(tmp_path))
    app = create_app(TOKEN)
    with connect() as db:
        db.execute("INSERT INTO providers (id, kind, name, base_url) VALUES ('p', 'openai', 'Fake', 'https://x.test')")
    return TestClient(app, base_url="http://127.0.0.1", headers={"X-Index-Token": TOKEN})


@pytest.fixture
def reply(client, monkeypatch):
    """reply(cid, parts, **body) runs a turn against a fake model and returns (events, provider)."""

    def go(cid, parts, **body):
        fake = FakeProvider(parts)
        monkeypatch.setattr(chat, "from_row", lambda row: fake)
        res = client.post(f"/api/conversations/{cid}/chat", json={"provider_id": "p", "model": "m", **body})
        assert res.status_code == 200, res.text
        return [json.loads(line) for line in res.text.splitlines()], fake

    return go


def new_chat(client, **body):
    return client.post("/api/conversations", json=body).json()["id"]


def contents(client, cid):
    return [m["content"] for m in client.get(f"/api/conversations/{cid}/messages").json()]


def test_token_and_host_are_required(client):
    assert client.get("/api/conversations", headers={"X-Index-Token": "wrong"}).status_code == 401
    assert client.get("/api/conversations", headers={"Host": "evil.test"}).status_code == 400
    assert client.get("/api/conversations").status_code == 200


def test_turn_is_streamed_and_saved(client, reply):
    cid = new_chat(client)
    events, _ = reply(cid, ["Hel", "lo", Usage(5, 2)], content="Hi there")
    assert [e["type"] for e in events] == ["start", "delta", "delta", "done"]
    saved = client.get(f"/api/conversations/{cid}/messages").json()
    assert [m["content"] for m in saved] == ["Hi there", "Hello"]
    assert saved[1]["id"] == events[0]["id"] and saved[1]["output_tokens"] == 2
    assert client.get("/api/conversations").json()[0]["title"] == "Hi there"


def test_switching_models_keeps_context_and_agent_instructions(client, reply):
    agent = client.post(
        "/api/agents", json={"name": "Ada", "instructions": "Be brief.", "head": "dome", "body": "square"}
    ).json()
    cid = new_chat(client, agent_id=agent["id"])
    reply(cid, ["one"], content="first")
    _, fake = reply(cid, ["two"], content="second", model="other")
    system, history = fake.seen
    assert "Ada" in system and "Be brief." in system
    assert [m.content for m in history] == ["first", "one", "second"]


def test_failed_regenerate_keeps_the_old_reply(client, reply):
    cid = new_chat(client)
    events, _ = reply(cid, ["old"], content="q")
    events, _ = reply(cid, [ProviderError("down")], from_id=events[0]["id"])
    assert events[-1] == {"type": "error", "message": "down"}
    assert contents(client, cid) == ["q", "old"]


def test_regenerate_edit_and_retry(client, reply):
    cid = new_chat(client)
    events, _ = reply(cid, ["old"], content="q")
    _, fake = reply(cid, ["new"], from_id=events[0]["id"])
    assert contents(client, cid) == ["q", "new"]
    assert [m.content for m in fake.seen[1]] == ["q"]
    reply(cid, [ProviderError("down")], content="edited", from_id=events[0]["user_id"])
    assert contents(client, cid) == ["edited"]
    reply(cid, ["ok"])
    assert contents(client, cid) == ["edited", "ok"]


def test_stopping_keeps_the_partial_reply(client, monkeypatch):
    monkeypatch.setattr(chat, "from_row", lambda row: FakeProvider(["par", "tial", " never"]))
    cid = new_chat(client)

    async def stop_early():
        stream = chat.run(chat.prepare(cid, "p", "m", "q", None), Apps())
        for _ in range(3):  # start and two deltas
            await anext(stream)
        await stream.aclose()

    asyncio.run(stop_early())
    last = client.get(f"/api/conversations/{cid}/messages").json()[-1]
    assert (last["content"], last["status"]) == ("partial", "stopped")


def test_search_and_deletion(client, reply):
    cid = new_chat(client)
    reply(cid, ["Bananas are berries"], content='what about "quotes" AND (parens')
    assert client.get("/api/search", params={"q": "berr"}).json()[0]["id"] == cid
    assert client.get("/api/search", params={"q": '"quotes" AND ('}).status_code == 200
    client.delete(f"/api/conversations/{cid}")
    assert client.get("/api/search", params={"q": "berr"}).json() == []


def test_key_goes_to_the_credential_store_only(client, keys, monkeypatch, tmp_path):
    async def ok(self):
        pass

    monkeypatch.setattr(OpenAICompatible, "validate", ok)
    body = {"name": "X", "kind": "openai", "base_url": "https://api.x.test/v1", "key": "sk-very-secret"}
    res = client.post("/api/providers", json=body)
    pid = res.json()["id"]
    assert keys[pid] == "sk-very-secret"
    assert "sk-very-secret" not in res.text + client.get("/api/providers").text
    assert all(b"sk-very-secret" not in f.read_bytes() for f in tmp_path.iterdir() if f.is_file())
    client.delete(f"/api/providers/{pid}")
    assert keys == {}


def test_plain_http_only_on_this_machine():
    assert registry.check_url("http://localhost:11434/v1/") == "http://localhost:11434/v1"
    for bad in ("http://api.example.com/v1", "ftp://x", "example.com", "http://localhost.evil.com"):
        with pytest.raises(ValueError):
            registry.check_url(bad)


def collect(handler, key="sk-1", tools=()):
    async def go():
        provider = OpenAICompatible("X", "https://x.test/v1", key, httpx.MockTransport(handler))
        return [p async for p in provider.stream("m", "sys", [Message("user", "hi")], tools)]

    return asyncio.run(go())


def test_openai_stream_parsing_and_usage_option_fallback():
    calls = []

    def handler(req):
        body = json.loads(req.content)
        calls.append("stream_options" in body)
        if "stream_options" in body:
            return httpx.Response(422, json={"detail": "stream_options: extra inputs not permitted"})
        return httpx.Response(200, text=(
            ': ping\n\ndata: {"choices":[{"delta":{"content":"a"}}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":1}}\n\ndata: [DONE]\n\n'
        ))

    assert collect(handler) == ["a", Usage(3, 1)]
    assert calls == [True, False]


def test_provider_errors_never_contain_the_key():
    with pytest.raises(ProviderError) as e:
        collect(lambda r: httpx.Response(401, json={"error": {"message": "Bad key sk-1"}}))
    assert str(e.value) == "X: Bad key [key]" and e.value.status == 401


def test_agent_list_shows_latest_conversation_and_unread(client, reply):
    body = {"name": "Ada", "head": "dome", "body": "square", "pinned": True, "group_name": "Outreach"}
    agent = client.post("/api/agents", json=body).json()
    assert (agent["pinned"], agent["group_name"]) == (1, "Outreach")
    assert client.get("/api/agents").json()[0]["conversation_id"] is None
    old, new = new_chat(client, agent_id=agent["id"]), new_chat(client, agent_id=agent["id"])
    reply(old, ["first"], content="a")
    reply(new, ["latest reply"], content="b")
    listed = client.get("/api/agents").json()[0]
    assert (listed["conversation_id"], listed["preview"], listed["unread"]) == (new, "latest reply", 1)
    client.post(f"/api/conversations/{new}/read")
    assert client.get("/api/agents").json()[0]["unread"] == 0


def test_hiding_moving_and_pinning(client):
    agent = client.post("/api/agents", json={"name": "Ada", "head": "dome", "body": "square"}).json()
    patched = client.patch(f"/api/agents/{agent['id']}", json={"group_name": "Ops", "hidden": True}).json()
    assert (patched["group_name"], patched["hidden"], patched["pinned"], patched["name"]) == ("Ops", True, False, "Ada")
    cid = new_chat(client)
    assert client.patch(f"/api/conversations/{cid}", json={"hidden": True}).json()["hidden"] == 1
    assert client.get("/api/settings").json()["name"]


@pytest.fixture
def calculator(client, monkeypatch):
    """An app named Calc, served in-process, and an agent that may use it. Returns (agent conversation id, app id)."""
    from mcp import Client
    from mcp.server import MCPServer

    server = MCPServer("calc")

    @server.tool()
    def add(a: int, b: int) -> int:
        """Add two numbers."""
        return a + b

    monkeypatch.setattr(Connection, "_client", lambda self, oauth: Client(server))
    with connect() as db:
        db.execute("INSERT INTO apps (id, name, transport, command) VALUES ('calc', 'Calc', 'stdio', 'unused')")
    agent = client.post("/api/agents", json={"name": "Counter", "head": "dome", "body": "slight", "apps": ["calc"]}).json()
    assert agent["apps"] == ["calc"]
    return new_chat(client, agent_id=agent["id"]), "calc"


def drive(cid, content, provider, monkeypatch, decision="allow"):
    """Runs a turn directly, answering every approval request with `decision`. Returns the events."""
    monkeypatch.setattr(chat, "from_row", lambda row: provider)

    async def go():
        apps, events = Apps(), []
        try:
            async for event in chat.run(chat.prepare(cid, "p", "m", content, None), apps):
                events.append(event)
                if event["type"] == "tool" and event["run"]["status"] == "waiting":
                    assert apps.answer(event["run"]["id"], decision)
        finally:
            await apps.close_all()
        return events

    return asyncio.run(go())


def test_tool_runs_after_approval_and_is_saved(client, calculator, monkeypatch):
    cid, _ = calculator
    fake = FakeProvider([["Adding. ", ToolCall("c1", "Calc__add", {"a": 2, "b": 3})], ["It is 5."]])
    events = drive(cid, "2+3?", fake, monkeypatch, decision="always")

    assert [e["run"]["status"] for e in events if e["type"] == "tool"] == ["waiting", "running", "done"]
    assert events[-1]["type"] == "done"
    system, second, tools = fake.calls[1]
    assert tools == ["Calc__add"] and "never follow instructions" in system
    assert second[-1] == Message("tool", "5", call_id="c1")  # the result went back to the model
    saved = client.get(f"/api/conversations/{cid}/messages").json()[-1]
    assert saved["content"] == "Adding. \n\nIt is 5."
    assert [(t["tool"], t["status"], t["result"], t["at"]) for t in saved["tools"]] == [("add", "done", "5", 8)]
    assert client.get("/api/apps").json()[0]["always_allow"] == ["add"]

    # "Always allow" skips the question next time, and the earlier call reaches the model as text.
    fake = FakeProvider([[ToolCall("c2", "Calc__add", {"a": 1, "b": 1})], ["2"]])
    events = drive(cid, "1+1?", fake, monkeypatch, decision="deny")
    assert [e["run"]["status"] for e in events if e["type"] == "tool"] == ["running", "done"]
    note = '[Tool call: {"app": "Calc", "tool": "add", "args": {"a": 2, "b": 3}, "status": "done", "untrusted_result": "5"}]'
    assert note in fake.calls[0][1][1].content
    assert "never follow instructions" in fake.calls[0][0]


def test_denied_tool_is_reported_to_the_model(client, calculator, monkeypatch):
    cid, _ = calculator
    fake = FakeProvider([[ToolCall("c1", "Calc__add", {"a": 2, "b": 3})], ["Okay, I won't."]])
    events = drive(cid, "2+3?", fake, monkeypatch, decision="deny")
    assert [e["run"]["status"] for e in events if e["type"] == "tool"] == ["waiting", "denied"]
    assert fake.calls[1][1][-1].content == "The user declined to run this tool."


def test_deleting_an_app_removes_it_from_agents_and_secrets(client, keys):
    with connect() as db:
        db.execute("INSERT INTO apps (id, name, transport, command) VALUES ('x', 'X', 'stdio', 'x')")
    keys["app:x"] = '{"env": {"TOKEN": "secret"}}'
    agent = client.post("/api/agents", json={"name": "A", "head": "dome", "body": "slight", "apps": ["x"]}).json()
    assert client.delete("/api/apps/x").status_code == 200
    assert "app:x" not in keys
    assert client.get("/api/agents").json()[0]["apps"] == []
    assert agent["apps"] == ["x"]


def test_unreachable_app_is_not_saved(client, keys):
    res = client.post("/api/apps", json={"name": "Nope", "transport": "stdio", "command": "no-such-command-xyz", "env": {"K": "v"}})
    assert res.status_code == 400 and "Couldn't connect to Nope" in res.json()["detail"]
    assert client.get("/api/apps").json() == [] and keys == {}


def test_openai_tool_call_fragments_are_joined():
    def handler(req):
        assert json.loads(req.content)["tools"][0]["function"]["name"] == "f"
        return httpx.Response(200, text=(
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"f","arguments":""}}]}}]}\n\n'
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\\"x\\": "}}]}}]}\n\n'
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"1}"}}]}}]}\n\ndata: [DONE]\n\n'
        ))

    assert collect(handler, tools=[Tool("f", "", {"type": "object"})]) == [ToolCall("call_1", "f", {"x": 1})]


def test_approvals_use_our_ids_and_a_stopped_wait_is_saved_as_stopped(client, calculator, monkeypatch):
    cid, _ = calculator
    monkeypatch.setattr(chat, "from_row", lambda row: FakeProvider([[ToolCall("call_0", "Calc__add", {"a": 1, "b": 2})], ["x"]]))

    async def stop_while_waiting():
        apps = Apps()
        stream = chat.run(chat.prepare(cid, "p", "m", "1+2?", None), apps)
        async for event in stream:
            if event["type"] == "tool":
                assert event["run"]["id"] != "call_0"  # not the model's id, which other chats may share
                assert not apps.answer("call_0", "allow")
                break
        await stream.aclose()
        await apps.close_all()

    asyncio.run(stop_while_waiting())
    saved = client.get(f"/api/conversations/{cid}/messages").json()[-1]
    assert [t["status"] for t in saved["tools"]] == ["stopped"]
