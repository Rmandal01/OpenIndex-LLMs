import asyncio
import json
import os
import sys
from datetime import UTC, datetime

import httpx
import httpx2  # the anthropic SDK's own version of httpx
import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.core import chat
from backend.core.apps import Apps, Connection
from backend.database.db import connect
from backend.providers import registry
from backend.providers.base import Message, Model, ProviderError, Tool, ToolCall, Usage
from backend.providers.claude import Claude
from backend.providers.openai_compat import OpenAICompatible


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


def test_every_agent_gets_the_general_instructions_before_its_own(client, reply):
    def system(**agent):
        body = {"agent_id": client.post("/api/agents", json={"name": "Ada", "head": "dome", "body": "square", **agent}).json()["id"]} if agent else {}
        return reply(new_chat(client, **body), ["ok"], content="hi")[1].seen[0]

    given = system(instructions="Be brief.")
    assert given.startswith(f"Your name is Ada.\n\n{chat.GENERAL}\n{chat.OWN_FIRST}\n\nBe brief.\n\n")
    assert chat.UNTRUSTED in given  # what tools bring stays only information
    without = system(instructions=" \n")
    assert chat.GENERAL in without and chat.OWN_FIRST not in without
    assert chat.GENERAL not in system()  # a chat without an agent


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


def test_search_shows_the_place_in_the_best_message_of_each_chat(client, reply):
    """And the words around it are those that SQLite finds for this message."""
    long = "word " * 300
    first, second, titled = new_chat(client), new_chat(client), new_chat(client)
    reply(first, ["Nothing here"], content=f"{long}a pear and {long}")
    reply(first, [f"{long}One pear, then another pear in the bowl. {long}"], content="And now?")
    reply(second, ["pear"], content="Fruit?")
    reply(titled, ["pear"], content="Hello")  # not shown: the title counts
    client.patch(f"/api/conversations/{titled}", json={"title": "Pear tree"})
    found = {r["id"]: r for r in client.post("/api/search", json={"q": "pea"}).json()}
    assert [*found][0] == titled and len(found) == 3
    assert (found[titled]["title"], found[titled]["snippet"], found[second]["snippet"]) == ("Pear tree", "", "pear")
    with connect() as db:
        best = db.execute(
            "SELECT snippet(messages_fts, 0, '', '', '…', 12) FROM messages_fts JOIN messages m ON m.seq = messages_fts.rowid "
            "WHERE messages_fts MATCH '\"pea\"*' AND conversation_id = ? ORDER BY rank LIMIT 1", (first,),
        ).fetchone()[0]
    assert found[first]["snippet"] == best and "then another pear" in best and best.startswith("…") and best.endswith("…")


def test_search_and_deletion(client, reply):
    cid = new_chat(client)
    reply(cid, ["Bananas are berries"], content='what about "quotes" AND (parens')
    assert client.post("/api/search", json={"q": "berr"}).json()[0]["id"] == cid
    assert client.post("/api/search", json={"q": '"quotes" AND ('}).status_code == 200
    client.delete(f"/api/conversations/{cid}")
    assert client.post("/api/search", json={"q": "berr"}).json() == []
    assert client.get("/api/search", params={"q": "berr"}).status_code in (404, 405)  # never in an address
    assert client.post("/api/search", params={"q": "berr"}).status_code == client.post("/api/search", json={"q": "x" * 1001}).status_code == 422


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


def test_a_masked_key_is_refused(client, keys):
    body = {"name": "X", "kind": "openai", "base_url": "https://x.test", "key": "sk-••••"}
    res = client.post("/api/providers", json=body)
    assert (res.status_code, keys) == (400, {})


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
            ': ping\n\ndata: {"choices":[{"delta":{"content":"a"},"finish_reason":"stop"}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":1}}\n\ndata: [DONE]\n\n'
        ))

    assert collect(handler) == ["a", Usage(3, 1)]
    assert calls == [True, False]


@pytest.mark.parametrize("finish, message", [(None, "cut off"), ("length", "length limit"), ("content_filter", "content filter")])
def test_an_incomplete_openai_reply_is_an_error_and_runs_no_tools(finish, message):
    call = {"index": 0, "id": "c", "function": {"name": "f", "arguments": '{"x": 1'}}
    chunk = {"choices": [{"delta": {"content": "a", "tool_calls": [call]}, "finish_reason": finish}]}
    provider = OpenAICompatible(
        "X", "https://x.test/v1", "k",
        httpx.MockTransport(lambda r: httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")),
    )
    parts = []

    async def go():
        async for part in provider.stream("m", "", [Message("user", "hi")]):
            parts.append(part)

    with pytest.raises(ProviderError, match=message):
        asyncio.run(go())
    assert parts == ["a"]


def too_many(seconds="27", quota="GenerateRequestsPerMinutePerProjectPerModel-FreeTier"):
    """Gemini's answer to too many requests."""
    message = "You exceeded your current quota, please check your plan and billing details. For more information ... https://x.test"
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota}]},
               {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": f"{seconds}s"}]
    return httpx.Response(429, json=[{"error": {"code": 429, "message": message, "status": "RESOURCE_EXHAUSTED", "details": details}}])


@pytest.fixture
def waits(monkeypatch):
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr("backend.providers.openai_compat.asyncio.sleep", sleep)
    return waited


FINE = httpx.Response(200, text='data: {"choices": [{"delta": {"content": "Hi"}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')
LIMITING = "X is limiting how often you can ask. Wait a minute and try again."


@pytest.mark.parametrize("answers, waited", [
    ([too_many()], [28]),
    ([too_many("3.5"), too_many("0")], [4.5, 1]),
    ([httpx.Response(429, headers={"Retry-After": "5"}, json={"error": {"message": "Slow down"}})], [6]),
    ([httpx.Response(429, json={"error": {"message": "Quota exceeded. Please retry in 12.25s."}})], [13.25]),
])
def test_too_many_requests_are_sent_again_after_the_wait_that_was_asked_for(waits, answers, waited, caplog):
    left = [*answers, FINE]
    assert collect(lambda _: left.pop(0)) == ["Hi"] and waits == waited
    assert [r.getMessage() for r in caplog.records if "backend" in r.name] == [f"Too many requests for m: waiting {int(s)} seconds" for s in waited]


@pytest.mark.parametrize("answer, asked, message", [
    (too_many(), 3, LIMITING),  # it gives up in the end
    (too_many("61"), 1, LIMITING),
    (httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}), 1, LIMITING),
    (httpx.Response(429, json={"error": {"message": "Slow down"}}), 1, LIMITING),
    (too_many(quota="GenerateRequestsPerDayPerProjectPerModel-FreeTier"), 1, "X: You exceeded your current quota"),
    (httpx.Response(429, json={"error": {"message": "No credit", "code": "insufficient_quota"}}, headers={"Retry-After": "1"}), 1, "X: No credit"),
    (httpx.Response(503, headers={"Retry-After": "1"}, json={"error": {"message": "Busy"}}), 1, "X: Busy"),
])
def test_other_limits_are_reported_at_once(waits, answer, asked, message):
    seen = []
    with pytest.raises(ProviderError) as e:
        collect(lambda _: seen.append(1) or answer)
    assert str(e.value).startswith(message) and len(seen) == asked and len(waits) == asked - 1


@pytest.mark.parametrize("host, quota, metric, plain", [
    ("generativelanguage.googleapis.com", "GenerateRequestsPerDayPerProjectPerModel", "generate_content_paid_tier_requests", True),
    ("generativelanguage.googleapis.com", "GenerateRequestsPerDayPerProjectPerModel", "", True),
    ("generativelanguage.googleapis.com", "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "generate_content_free_tier_requests", False),
    ("generativelanguage.googleapis.com", "GenerateRequestsPerDayPerProjectPerModel, limit: 0", "generate_content_paid_tier_requests", False),
    ("x.test", "GenerateRequestsPerDayPerProjectPerModel", "", False),
])
def test_a_paid_gemini_key_that_is_used_up_for_today_is_said_plainly(host, quota, metric, plain):
    body = json.dumps([{"error": {"message": "You exceeded your current quota. See https://ai.google.dev", "quota": quota, "metric": metric}}]).encode()
    e = OpenAICompatible("Google Gemini", f"https://{host}/v1beta/openai", "k")._error(429, body)
    assert (str(e) == "Google Gemini doesn't take more requests with this key today. Google AI Studio shows your limits.") is plain
    assert e.status == 429 and e.refusal == ("gone" if "limit: 0" in quota else "day") and e.free is ("free_tier" in metric)


def test_a_reply_that_has_begun_is_never_asked_for_again(waits):
    begun = 'data: {"choices": [{"delta": {"content": "Hi"}}]}\n\ndata: ' + json.dumps(too_many().json()[0]) + "\n\n"
    seen = []
    with pytest.raises(ProviderError, match="limiting how often"):
        collect(lambda _: seen.append(1) or httpx.Response(200, text=begun))
    assert len(seen) == 1 and not waits


def test_a_wait_for_the_provider_can_be_stopped():
    async def go():
        provider = OpenAICompatible("X", "https://x.test/v1", "k", httpx.MockTransport(lambda _: seen.append(1) or too_many()))
        task = asyncio.create_task(anext(provider.stream("m", "", [Message("user", "hi")])))
        while not seen:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.wait([task], timeout=2)
        return task.cancelled()

    seen = []
    assert asyncio.run(go()) and len(seen) == 1


def test_the_log_says_how_an_unfinished_stream_ended_but_not_with_what(caplog):
    end = 'data: {"choices": [{"delta": {"content": "secret"}}], "usage": {"prompt_tokens": 1}}\n\ndata: [DONE]\n\n'
    with pytest.raises(ProviderError, match="cut off"):
        collect(lambda _: httpx.Response(200, text=end))
    assert "done True, usage True, 6 characters, 0 tool calls" in caplog.text and "secret" not in caplog.text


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
    assert [t for t in tools if "__" in t] == ["Calc__add"] and "never follow instructions" in system
    assert second[-1] == Message("tool", "5", call_id="c1")  # the result went back to the model
    saved = client.get(f"/api/conversations/{cid}/messages").json()[-1]
    assert saved["content"] == "Adding. \n\nIt is 5."
    assert [(t["tool"], t["status"], t["result"], t["at"]) for t in saved["tools"]] == [("add", "done", "5", 8)]
    assert client.get("/api/apps").json()[0]["always_allow"] == ["add"]

    # "Always allow" skips the question next time, and the earlier call reaches the model as a call.
    fake = FakeProvider([[ToolCall("c2", "Calc__add", {"a": 1, "b": 1})], ["2"]])
    events = drive(cid, "1+1?", fake, monkeypatch, decision="deny")
    assert [e["run"]["status"] for e in events if e["type"] == "tool"] == ["running", "done"]
    _, asked, answered, said, _ = fake.calls[0][1]
    assert asked.content == "Adding. " and [(c.name, c.args) for c in asked.calls] == [("Calc__add", {"a": 2, "b": 3})]
    assert (answered.role, answered.call_id) == ("tool", asked.calls[0].id) and json.loads(answered.content) == {"status": "done", "untrusted_result": "5"}
    assert said == Message("assistant", "\n\nIt is 5.") and "[Tool call:" not in str(fake.calls)
    assert "never follow instructions" in fake.calls[0][0]


def test_denied_tool_is_reported_to_the_model(client, calculator, monkeypatch):
    cid, _ = calculator
    fake = FakeProvider([[ToolCall("c1", "Calc__add", {"a": 2, "b": 3})], ["Okay, I won't."]])
    events = drive(cid, "2+3?", fake, monkeypatch, decision="deny")
    assert [e["run"]["status"] for e in events if e["type"] == "tool"] == ["waiting", "denied"]
    assert fake.calls[1][1][-1].content == "Index asked them about this and they said no, so it wasn't run. Don't try this another way. Say what you didn't do."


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
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"1}"}}]},"finish_reason":"tool_calls"}]}\n\ndata: [DONE]\n\n'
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


def test_gemini_signature_is_sent_back_with_the_tool_call():
    extra = {"google": {"thought_signature": "sig"}}
    piece = {"index": 0, "id": "c1", "function": {"name": "f", "arguments": "{}"}, "extra_content": extra}
    sent = []

    def handler(req):
        sent.append(json.loads(req.content)["messages"])
        return httpx.Response(200, text=f'data: {json.dumps({"choices": [{"delta": {"tool_calls": [piece]}, "finish_reason": "tool_calls"}]})}\n\ndata: [DONE]\n\n')

    async def go():
        provider = OpenAICompatible("X", "https://x.test/v1", "k", httpx.MockTransport(handler))
        [call] = [p async for p in provider.stream("m", "", [Message("user", "hi")])]
        history = [Message("user", "hi"), Message("assistant", "", (call,)), Message("tool", "ok", call_id="c1")]
        [_ async for _ in provider.stream("m", "", history)]

    asyncio.run(go())
    assert sent[1][1]["tool_calls"][0]["extra_content"] == extra


@pytest.mark.parametrize("host, kept", [("api.deepseek.com", True), ("x.test", False)])
def test_deepseek_reasoning_is_sent_back_with_the_tool_calls(host, kept):
    sent = []
    chunks = [
        {"delta": {"reasoning_content": "Let me "}}, {"delta": {"reasoning_content": "add."}},
        {"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "add", "arguments": "{}"}}]}, "finish_reason": "tool_calls"},
    ]
    body = "".join(f"data: {json.dumps({'choices': [c]})}\n\n" for c in chunks)

    def handler(request):
        sent.append(json.loads(request.content)["messages"])
        return httpx.Response(200, text=body)

    async def go():
        provider = OpenAICompatible("X", f"https://{host}", "k", httpx.MockTransport(handler))
        (call,) = [p async for p in provider.stream("m", "", [Message("user", "hi")])]
        history = [Message("user", "hi"), Message("assistant", "", (call,)), Message("tool", "ok", call_id="c1")]
        [_ async for _ in provider.stream("m", "", history)]

    asyncio.run(go())
    assert sent[1][1].get("reasoning_content") == ("Let me add." if kept else None)
    assert "extra_content" not in sent[1][1]["tool_calls"][0]


def test_tool_names_never_start_with_a_digit(client, calculator):
    with connect() as db:
        db.execute("UPDATE apps SET name = '1Calc'")

    async def go():
        apps = Apps()
        try:
            return (await apps.tools_for(["calc"]))[0]
        finally:
            await apps.close_all()

    assert [t.name for t in asyncio.run(go())] == ["app_1Calc__add"]


@pytest.mark.parametrize("info, limit", [
    (httpx2.Response(404, json={"error": "no such route"}), 8192),
    (httpx2.Response(405), 8192),
    (httpx2.Response(200, json={"id": "m", "type": "model", "display_name": "M", "max_tokens": 4096}), 4096),
])
def test_a_claude_server_without_model_details_can_still_chat(info, limit):
    asked = []

    def handler(request):
        if request.method == "GET":
            return info
        asked.append(json.loads(request.content)["max_tokens"])
        events = [
            {"type": "message_start", "message": {
                "id": "x", "type": "message", "role": "assistant", "model": "m", "content": [], "stop_reason": None,
                "stop_sequence": None, "usage": {"input_tokens": 3, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hi"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 2}},
            {"type": "message_stop"},
        ]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})

    async def go():
        provider = claude_server(handler)
        return [p async for p in provider.stream("m", "", [Message("user", "hello")])]

    assert asyncio.run(go()) == ["hi", Usage(3, 2)]
    assert asked == [limit]


def test_gemini_models_that_cannot_chat_are_left_out():
    chat = ["gemini-3.1-pro-preview", "gemini-3.8-flash", "gemini-helium", "gemini-robotics-er-2-preview", "gemma-4-31b-it"]
    other = ["antigravity-preview-09-2026", "deep-research-preview-04-2026", "gemini-3.8-live", "gemini-4-live", "gemini-decision-2",
             "gemini-live-duplex-1", "gemini-nano-banana-3", "gemini-omni-1.2-flash", "gemini-robotics-er-2-streaming-preview", "genie-4", "lyria-4"]
    ids = [f"models/{i}" for i in sorted(chat + other)]
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"data": [{"id": i} for i in ids]}))
    listed = lambda url: [m.id for m in asyncio.run(OpenAICompatible("Test", url, None, transport).models())]
    assert listed("https://generativelanguage.googleapis.com/v1beta/openai") == [f"models/{i}" for i in chat]
    assert listed("https://openrouter.ai/api/v1") == ids  # other providers' lists stay as they are


def test_claude_models_without_a_display_name_use_their_id():
    provider = claude_server(lambda _: httpx2.Response(200, json={"object": "list", "data": [{"id": "m", "object": "model"}]}))
    assert asyncio.run(provider.models()) == [Model("m", "m")]


def claude_server(handler):
    provider = Claude("Custom", "https://x.test", "sk-1")
    provider.client = provider.client.copy(http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))
    return provider


def test_claude_errors_never_contain_the_key():
    provider = claude_server(lambda _: httpx2.Response(400, json={"error": {"message": "Bad key sk-1"}}))
    with pytest.raises(ProviderError) as e:
        asyncio.run(provider.validate())
    assert str(e.value) == "Custom: Bad key [key]"


def test_a_web_page_is_not_a_claude_server():
    provider = claude_server(lambda _: httpx2.Response(200, text="<html>", headers={"content-type": "text/html"}))
    with pytest.raises(ProviderError, match="Check the base URL"):
        asyncio.run(provider.validate())


STUB_APP = """
import os, sys, time
if os.path.exists("hang"):
    open("pid", "w").write(str(os.getpid()))
    time.sleep(60)
from mcp.server import MCPServer
s = MCPServer("stub")
@s.tool()
def pid() -> int:
    return os.getpid()
@s.tool()
def crash() -> str:
    os._exit(1)
s.run()
"""


@pytest.fixture
def stub_app(client, tmp_path, monkeypatch):
    """A real stdio app with a `crash` tool. It never answers while a file called hang exists. Returns its folder."""
    monkeypatch.chdir(tmp_path)
    with connect() as db:
        db.execute(
            "INSERT INTO apps (id, name, transport, command, args) VALUES ('stub', 'Stub', 'stdio', ?, ?)",
            (sys.executable, json.dumps(["-c", STUB_APP])),
        )
    return tmp_path


def test_an_app_that_crashed_is_opened_again(stub_app):
    async def go():
        apps = Apps()
        try:
            first = await apps.call("stub", "pid", {})
            crashed = await apps.call("stub", "crash", {})
            return first, crashed, apps.status("stub")["state"], await apps.call("stub", "pid", {})
        finally:
            await apps.close_all()

    first, crashed, state, again = asyncio.run(go())
    assert (first[1], crashed[1], state, again[1]) == (False, True, "idle", False)
    assert first[0] != again[0]


@pytest.mark.skipif(sys.platform == "win32", reason="looks the process up the POSIX way")
def test_closing_an_app_that_never_answered_ends_its_process(stub_app):
    (stub_app / "hang").touch()
    pid = stub_app / "pid"

    async def go():
        apps = Apps()
        opening = asyncio.create_task(apps.connect("stub"))
        async with asyncio.timeout(20):
            while not (pid.exists() and pid.read_text()):
                await asyncio.sleep(0.05)
            opening.cancel()  # as when the reply is stopped
            await apps.close("stub")
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid.read_text()), 0)

    asyncio.run(go())


def test_an_agent_replies_without_an_app_that_cannot_connect(client, calculator, monkeypatch):
    cid, _ = calculator
    working = Connection._client

    def client_for(self, oauth):
        if self.row["id"] == "bad":
            raise OSError("it is broken")
        return working(self, oauth)

    monkeypatch.setattr(Connection, "_client", client_for)
    with connect() as db:
        db.execute("INSERT INTO apps (id, name, transport, command) VALUES ('bad', 'Flaky', 'stdio', 'unused')")
        db.execute("""UPDATE agents SET apps = '["bad", "calc"]'""")

    drive(cid, "hi", FakeProvider([[]]), monkeypatch)  # nothing but the failed app is not a reply
    assert [m["role"] for m in client.get(f"/api/conversations/{cid}/messages").json()] == ["user"]

    fake = FakeProvider([["Hello"]])
    events = drive(cid, "hello?", fake, monkeypatch)
    assert events[-1]["type"] == "done" and "Calc__add" in fake.calls[0][2]
    saved = client.get(f"/api/conversations/{cid}/messages").json()[-1]
    assert saved["content"] == "Hello" and saved["status"] == "complete"
    assert [(t["app"], t["status"], t["result"]) for t in saved["tools"]] == [
        ("Flaky", "error", "Couldn't connect to Flaky: it is broken")
    ]


def test_a_slow_app_does_not_hold_up_replies_and_is_used_once_open(client, calculator, monkeypatch):
    working, attempts = Connection.run, []

    async def go():
        gate = asyncio.Event()

        async def slow(self, oauth):
            attempts.append(1)
            await gate.wait()
            await working(self, oauth)

        monkeypatch.setattr(Connection, "run", slow)
        monkeypatch.setattr("backend.core.apps.REPLY_WAIT", 0.05)
        apps = Apps()
        try:
            for _ in range(2):
                tools, _, missing = await apps.tools_for(["calc"])
                assert tools == [] and missing[0][0] == "Calc" and missing[0][1] == "It didn't answer within 0.05 seconds. Send another message to try again."
            gate.set()
            await apps.opening["calc"]
            tools, _, missing = await apps.tools_for(["calc"])
            assert [t.name for t in tools] == ["Calc__add"] and missing == [] and len(attempts) == 1
        finally:
            await apps.close_all()

    asyncio.run(go())


def test_a_locked_credential_store_is_an_app_failure_and_closing_gives_a_readable_reason(stub_app, monkeypatch):
    from keyring.errors import KeyringLocked

    with connect() as db:
        db.execute("INSERT INTO apps (id, name, transport, url, auth) VALUES ('web', 'Web', 'http', 'https://x.test', 'oauth')")
    (stub_app / "hang").touch()

    def locked():
        raise KeyringLocked("locked")

    async def go():
        apps = Apps()
        opening = asyncio.create_task(apps.tools_for(["stub"]))
        while "stub" not in apps.live or not apps.live["stub"].task:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        await apps.close("stub")
        monkeypatch.setattr("backend.core.apps._oauth", locked)
        return (await opening)[2], (await apps.tools_for(["web"]))[2]

    closed, refused = asyncio.run(go())
    assert closed == [("Stub", "Couldn't connect to Stub: it was closed while starting", "stub")]
    assert refused[0][0] == "Web" and "credential store refused" in refused[0][1]


@pytest.mark.parametrize("auth, url, hosted, sign_in", [
    ("none", "https://x.test", False, False), ("oauth", "https://x.test", False, True), ("oauth", "https://x.test", True, False),
    ("oauth", "https://drivemcp.googleapis.com/mcp/v1self", False, False),
])
def test_a_slow_app_only_mentions_the_sign_in_if_one_may_be_open(client, monkeypatch, auth, url, hosted, sign_in):
    with connect() as db:
        db.execute("INSERT INTO apps (id, name, transport, url, auth) VALUES ('slow', 'Slow', 'http', ?, ?)", (url, auth))
    monkeypatch.setattr("backend.core.apps.REPLY_WAIT", 0.01)

    async def go():
        apps = Apps()
        apps.hosted = hosted
        monkeypatch.setattr(apps, "connect", lambda _: asyncio.sleep(1))
        found = (await apps.tools_for(["slow"]))[2][0][1]
        apps.opening["slow"].cancel()
        return found

    said = asyncio.run(go())
    assert said.startswith("It didn't answer within 0.01 seconds. ") and ("sign in" in said) is sign_in


def test_an_app_that_is_down_is_reported_in_plain_words(client):
    import httpx2
    from mcp import ConnectionClosedError

    from backend.core.apps import _reason

    down = "it can't be reached. It may be down, or there is no internet connection"

    async def go():  # nothing listens on the first port, and the name can't exist
        with connect() as db:
            for id, url in (("down1", "http://127.0.0.1:9/mcp"), ("down2", "https://nothing.invalid/mcp")):
                db.execute("INSERT INTO apps (id, name, transport, url) VALUES (?, 'Notion', 'http', ?)", (id, url))
        apps = Apps()
        try:
            reasons = [reason for _, reason, _ in (await apps.tools_for(["down1", "down2"]))[2]]
            assert apps.status("down1") == {"state": "error", "error": down, "tools": []}  # signing in wouldn't help
            return reasons
        finally:
            await apps.close_all()

    assert asyncio.run(go()) == [f"Couldn't connect to Notion: {down}"] * 2
    group = ExceptionGroup("x", [ConnectionClosedError(-32000, "Connection closed")])
    assert (_reason(group), _reason(httpx2.ReadTimeout(""))) == ("the connection to it was lost", "it didn't answer in time")
    assert _reason(httpx2.ConnectError("certificate verify failed")) == "certificate verify failed"  # that is a cause of its own


def test_half_characters_from_a_model_do_not_break_the_chat(client, monkeypatch):
    cid = new_chat(client)
    fake = FakeProvider([["Hi \ud83d", ToolCall("c", "nope", {"a\ud800": ["\ud800", 1]})], ["ok \U0001f600"]])
    events = drive(cid, "hi", fake, monkeypatch)
    assert events[-1]["type"] == "done"
    saved = client.get(f"/api/conversations/{cid}/messages").json()[-1]
    assert saved["content"] == "Hi ?\n\nok \U0001f600" and saved["tools"][0]["args"] == {"a?": ["?", 1]}


def test_quit_is_offered_only_when_there_is_something_to_quit(client):
    assert client.get("/api/health").json() == {"ok": True, "can_quit": False, "hosted": False}
    assert client.post("/api/quit").status_code == 404

    stopped = []
    app = TestClient(create_app("t2", lambda: stopped.append(1)), base_url="http://127.0.0.1")
    assert app.post("/api/quit").status_code == 401 and not stopped
    app.headers["X-Index-Token"] = "t2"
    assert app.get("/api/health").json() == {"ok": True, "can_quit": True, "hosted": False} and not stopped
    res = app.post("/api/quit")
    assert (res.status_code, res.json(), stopped) == (200, {"ok": True}, [1])


def test_text_that_cannot_be_encoded_is_refused(client):
    for body in (b'{"name": "\\ud800", "head": "dome", "body": "square"}',
                 b'{"name": "x", "transport": "stdio", "env": {"\\ud800": "x"}}'):
        path = "/api/apps" if b"env" in body else "/api/agents"
        res = client.post(path, content=body, headers={"Content-Type": "application/json"})
        assert res.status_code == 422 and res.json()["detail"][0]["msg"]
    assert client.post("/api/search", json={"q": "a\0b"}).status_code == 400


def test_browsers_are_told_not_to_keep_answers(client, reply):
    cid = new_chat(client)
    chatting = client.post(f"/api/conversations/{cid}/chat", json={"provider_id": "p", "model": "m", "content": "hi"})
    for res in (chatting, client.get(f"/api/conversations/{cid}/messages")):
        assert (res.status_code, res.headers.get("cache-control")) == (200, "no-store")


def test_agents_know_the_date_in_the_users_timezone(client, reply, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 31, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(chat, "datetime", Clock)
    ada = client.post("/api/agents", json={"name": "Ada", "head": "dome", "body": "square"}).json()["id"]
    for zone, day in (("Europe/Berlin", "Friday, 2027-01-01"), ("America/New_York", "Thursday, 2026-12-31")):
        client.patch("/api/settings", json={"timezone": zone})
        assert reply(new_chat(client, agent_id=ada), ["ok"], content="hi")[1].seen[0].endswith(f"\n\nToday is {day} ({zone}).")
        assert reply(new_chat(client), ["ok"], content="hi")[1].seen[0] == ""  # some models take no system text
    for change in ("UPDATE settings SET value = '\"Mars/Base\"' WHERE key = 'timezone'", "DELETE FROM settings WHERE key = 'timezone'"):
        with connect() as db:  # the data may come from another computer
            db.execute(change)
        given = reply(new_chat(client, agent_id=ada), ["ok"], content="hi")[1].seen[0]
        assert "\n\nToday is " in given and "Mars" not in given
