"""Messages that the user sends while an agent is working."""

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_runs import LOOK, SAVE_SKILL, Model, agents, collect, go, saved, until  # noqa: F401 - a fixture

from backend.core import chat, connect_app, runs, skills
from backend.database.db import connect
from backend.providers.base import ProviderError, ToolCall

NOTE = ToolCall("n", "remember", {"content": "Likes tea"})


def kinds(events):
    return [e["type"] for e in events if e["type"] not in ("delta", "tool")]


def said(cid):
    return [m[:3] for m in saved(cid)]


def tools(client, cid):
    return [t for m in client.get(f"/api/conversations/{cid}/messages").json() for t in m["tools"]]


async def write(r, cid, text="Make it blue"):
    mid = str(uuid4())
    assert await r.add(cid, mid, text)
    return mid


def last_said(model):
    return model.calls[-1]["messages"][-1].content


def test_it_is_read_before_the_next_step(client, agents, monkeypatch):  # noqa: F811
    cid = agents[1]

    async def test(r):
        gate = asyncio.Event()
        model = Model(monkeypatch, ["Working", NOTE, gate], ["Blue now"])
        events, seen = await r.stream(cid, "p", "m", "Paint it"), []
        task = asyncio.create_task(collect(events, seen))
        await model.reached.wait()
        mid = await write(r, cid)
        assert said(cid) == [("user", "Paint it", "complete")]
        snapshot = await anext(r.watch(cid))
        assert [(m["id"], m["content"], m["role"]) for m in snapshot["pending"]] == [(mid, "Make it blue", "user")]
        gate.set()
        await task
        assert kinds(seen) == ["start", "queued", "done", "user", "start", "done"] and [e["more"] for e in seen if e["type"] == "done"] == [True, False]
        assert {e["message"]["id"] for e in seen if e["type"] in ("queued", "user")} == {mid} and seen[-3]["user_id"] is None
        assert last_said(model) == "Make it blue"
        _, own, result, _ = model.calls[1]["messages"]  # its own reply, not another agent's
        assert (own.role, own.content, own.calls[0].name) == ("assistant", "Working", "remember")
        assert (result.role, result.call_id, json.loads(result.content)["status"]) == ("tool", own.calls[0].id, "stopped")

    go(test)
    assert said(cid) == [("user", "Paint it", "complete"), ("assistant", "Working", "complete"), ("user", "Make it blue", "complete"), ("assistant", "Blue now", "complete")]
    run, = tools(client, cid)
    assert (run["status"], run["skipped"]) == ("stopped", True) and client.get("/api/memories").json() == []


def test_the_last_step_is_followed_by_an_answer(agents, monkeypatch):  # noqa: F811
    cid = agents[1]

    async def test(r):
        gate = asyncio.Event()
        model = Model(monkeypatch, ["Done", gate], ["Sure"])
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a")))
        await model.reached.wait()
        await write(r, cid, "b")
        await write(r, cid, "c")
        gate.set()
        await task
        assert [m.content for m in model.calls[1]["messages"]][-2:] == ["b", "c"]

    go(test)
    assert [m[1] for m in saved(cid)] == ["a", "Done", "b", "c", "Sure"]


def test_before_anything_is_written_the_same_reply_goes_on(agents, monkeypatch):  # noqa: F811
    cid = agents[1]

    async def test(r):
        model, opening = Model(monkeypatch, ["ok"]), asyncio.Event()

        async def slow(_):
            opening.set()
            await asyncio.sleep(0.05)
            return [], {}, []

        monkeypatch.setattr(r.apps, "tools_for", slow)
        seen = []
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a"), seen))
        await opening.wait()
        await write(r, cid, "b")
        await task
        assert kinds(seen) == ["start", "queued", "user", "done"] and len(model.calls) == 1 and last_said(model) == "b"

    go(test)
    assert [m[1] for m in saved(cid)] == ["a", "b", "ok"]


@pytest.mark.parametrize("ends", ["stop", "error"])
def test_after_stop_or_an_error_it_stays_without_an_answer(agents, monkeypatch, ends):  # noqa: F811
    cid = agents[1]

    async def test(r):
        gate = asyncio.Event()
        model = Model(monkeypatch, ["par", gate, ProviderError("down")])
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a")))
        await model.reached.wait()
        mid = await write(r, cid, "b")
        await r.stop(cid) if ends == "stop" else gate.set()
        await task
        assert await r.add(cid, mid, "b") and not await r.add(cid, str(uuid4()), "c")  # the same one again is no new one

    go(test)
    assert said(cid) == [("user", "a", "complete"), ("assistant", "par", "stopped" if ends == "stop" else "error"), ("user", "b", "complete")]


def test_it_never_falls_between_two_turns(agents, monkeypatch):  # noqa: F811
    """At whatever moment it comes, it is either read or refused."""
    cid = agents[1]

    async def test(r):
        for steps in range(25):
            model = Model(monkeypatch, ["one"], ["two"])
            events = await r.stream(cid, "p", "m", "q")
            for _ in range(steps):
                await asyncio.sleep(0)
            taken = await r.add(cid, str(uuid4()), f"late {steps}")
            await collect(events)
            assert len(model.calls) == (2 if taken and not any(m.content == f"late {steps}" for m in model.calls[0]["messages"]) else 1)
            assert (f"late {steps}" in [m[1] for m in saved(cid)]) is taken
            assert not taken or saved(cid)[-1][0] == "assistant"

    go(test)


def waits(r, cid):
    return lambda: r.state(cid) == "waiting"


def test_a_card_is_closed_and_a_late_allow_comes_to_nothing(client, agents, monkeypatch):  # noqa: F811
    cid = agents[1]

    async def test(r):
        model = Model(monkeypatch, [SAVE_SKILL, NOTE], ["ok"])
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a")))
        await until(waits(r, cid))
        card = next(iter(r.apps.approvals))
        await write(r, cid)
        assert not r.apps.answer(card, "allow")
        await task
        assert "wrote a new message" in str(model.calls[1]["messages"])

    go(test)
    assert skills.library() == [] and [(t["status"], t["skipped"]) for t in tools(client, cid)] == [("stopped", True)] * 2


def test_an_allow_that_came_first_counts(client, agents, monkeypatch):  # noqa: F811
    cid = agents[1]

    async def test(r):
        Model(monkeypatch, [SAVE_SKILL, NOTE], ["ok"])
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a")))
        await until(waits(r, cid))
        assert r.apps.answer(next(iter(r.apps.approvals)), "allow")
        await write(r, cid)
        await task

    go(test)
    assert len(skills.library()) == 1 and [(t["status"], "skipped" in t) for t in tools(client, cid)] == [("done", False), ("stopped", True)]


def test_a_call_in_progress_ends_and_is_made_once(client, agents, monkeypatch):  # noqa: F811
    cid, made, forget = agents[1], [], ToolCall("f", "forget", {"id": "x"})

    async def test(r):
        started, gate = asyncio.Event(), asyncio.Event()

        async def slow(name, args, ctx):
            made.append(name)
            started.set()
            await gate.wait()
            return "Forgotten.", False

        monkeypatch.setattr(chat.memory, "call", slow)
        Model(monkeypatch, [forget, forget], ["ok"])
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a")))
        await started.wait()
        await write(r, cid)
        gate.set()
        await task

    go(test)
    assert made == ["forget"] and [t["status"] for t in tools(client, cid)] == ["done", "stopped"]


@pytest.mark.parametrize("signing_in", [False, True])
def test_a_connect_card_is_closed_with_its_sign_in(client, agents, monkeypatch, signing_in):  # noqa: F811
    cid = agents[1]
    sign_in = SimpleNamespace(id="s", state="waiting", error=None, task=None, row={"id": "x"})

    def end(state):
        sign_in.state = state

    sign_in.end = end
    monkeypatch.setattr(connect_app, "POLL", 0.01)

    async def test(r):
        async def opened(*_):
            r.apps.sign_ins["state"] = sign_in
            return {"id": "s", "url": "https://example.com"}

        async def nothing(*_):
            return []

        monkeypatch.setattr(r.apps, "open", opened)
        monkeypatch.setattr(r.apps, "google_covers", nothing)
        monkeypatch.setattr(r.apps, "signing_in", lambda _: sign_in)
        ask = ToolCall("c", "connect_app", {"app": "Notion"})
        model = Model(monkeypatch, [ask], [ask], ["ok"])
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a")))
        await until(waits(r, cid))
        if signing_in:
            r.apps.answer(next(iter(r.apps.approvals)), "allow", "browser")
            await until(lambda: any("sign_in" in t for t in r.live[cid].reply["tools"]))
        await write(r, cid)
        await until(lambda: len(model.calls) == 2 and r.state(cid) == "waiting")  # it was no refusal, so the agent may ask again
        assert sign_in.state == ("cancelled" if signing_in else "waiting") and len(model.calls) == 2
        r.apps.answer(next(iter(r.apps.approvals)), "deny")
        await task

    go(test)
    first, second = tools(client, cid)
    assert (first["status"], first["skipped"], "sign_in" in first) == ("stopped", True, False) and second["status"] == "denied" and "skipped" not in second


@pytest.mark.parametrize("during", ["google_covers", "_loads", "open"])
def test_a_message_while_a_connect_card_or_sign_in_opens(client, agents, monkeypatch, during):  # noqa: F811
    cid, ended, shown = agents[1], [], []
    sign_in = SimpleNamespace(id="s", state="waiting", error=None, task=None, row={"id": "x"}, end=ended.append)

    async def test(r):
        opening, gate = asyncio.Event(), asyncio.Event()

        def slowly(name, result):
            async def go_on(*_):
                if name == during:
                    opening.set()
                    await gate.wait()
                if name == "open":
                    r.apps.sign_ins["state"] = sign_in
                return result
            return go_on

        monkeypatch.setattr(r.apps, "google_covers", slowly("google_covers", []))
        monkeypatch.setattr(r.apps, "open", slowly("open", {"id": "s", "url": "https://example.com"}))
        monkeypatch.setattr(connect_app, "_loads", slowly("_loads", during == "_loads"))
        monkeypatch.setattr(r.apps, "signing_in", lambda _: sign_in)
        Model(monkeypatch, [ToolCall("c", "connect_app", {"app": "Notion"})], ["ok"])

        async def follow():
            async for e in await r.stream(cid, "p", "m", "a"):
                if e["type"] == "tool":
                    shown.append(e["run"])
                    if e["run"]["status"] == "waiting":
                        asyncio.get_running_loop().call_soon(r.apps.answer, e["run"]["id"], "allow")

        task = asyncio.create_task(follow())
        await opening.wait()
        await write(r, cid)
        gate.set()
        await task

    go(test)
    assert [m[1] for m in saved(cid)] == ["a", "", "Make it blue", "ok"]
    run, = tools(client, cid)
    assert (run["status"], run["skipped"]) == ("stopped", True) and not any("sign_in" in s for s in [*shown, run])
    assert ended == (["cancelled"] if during == "open" else []) and any(s["status"] == "waiting" for s in shown) is (during == "open")
    assert client.get("/api/apps").json() == []


def test_a_mention_before_anything_is_written_is_heard_too(client, agents, monkeypatch):  # noqa: F811
    cid = client.post("/api/conversations", json={"agent_ids": list(agents[0].values())}).json()["id"]

    async def test(r):
        opening, gate, seen = asyncio.Event(), asyncio.Event(), []

        async def slow(_):
            opening.set()
            await gate.wait()
            return [], {}, []

        monkeypatch.setattr(r.apps, "tools_for", slow)
        Model(monkeypatch, ["one"], ["two"])
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a"), seen))
        await opening.wait()
        await write(r, cid, "@Bob, you do it")
        gate.set()
        await task
        assert [e["agent_name"] for e in seen if e["type"] == "start"] == ["Ada", "Bob"]

    go(test)


def test_in_a_group_the_mentioned_agent_answers(client, agents, monkeypatch):  # noqa: F811
    ids = agents[0]
    cid = client.post("/api/conversations", json={"agent_ids": [ids["Ada"], ids["Bob"]]}).json()["id"]

    async def test(r):
        for text, who in (("@Bob, you do it", "Bob"), ("Shorter", "Ada")):
            gate = asyncio.Event()
            model = Model(monkeypatch, ["Hm", gate], ["ok"])
            seen = []
            task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a"), seen))
            await model.reached.wait()
            await write(r, cid, text)
            gate.set()
            await task
            assert [e["agent_name"] for e in seen if e["type"] == "start"] == ["Ada", who]

    go(test)


def test_a_mentioned_agent_that_is_next_answers_once(client, agents, monkeypatch):  # noqa: F811
    cid = client.post("/api/conversations", json={"agent_ids": list(agents[0].values())}).json()["id"]

    async def test(r):
        gate, seen = asyncio.Event(), []
        model = Model(monkeypatch, [ToolCall("h", "hand_off", {"to": "Bob", "task": "Count them"})], ["Hm", gate], ["ok"])
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a"), seen))
        await model.reached.wait()
        await write(r, cid, "@Bob, in French")
        gate.set()
        await task
        assert [e["agent_name"] for e in seen if e["type"] == "start"] == ["Ada", "Bob"] and "Count them" in str(model.calls[-1]["messages"])

    go(test)


def test_an_agents_message_waits_for_the_turn_to_end(agents, monkeypatch):  # noqa: F811
    cid = agents[1]

    async def test(r):
        gate = asyncio.Event()
        model = Model(monkeypatch, ["one", gate], ["two"])
        first = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a")))
        await model.reached.wait()
        second = r.start(cid, "from Bob", "agent", "Bob")
        await asyncio.sleep(0.05)
        assert not r.live[cid].turn.pending
        gate.set()
        await first
        await second

    go(test)
    assert [m[1] for m in saved(cid)] == ["a", "one", "from Bob", "two"]


# After a refusal


def test_a_refused_tool_is_not_asked_about_again_until_the_user_writes(client, agents, monkeypatch):  # noqa: F811
    cid, cards = agents[1], []
    other = ToolCall("o", "save_skill", {"name": "Coffee", "description": "x", "instructions": "y"})

    async def test(r):
        async def turn(*rounds):
            Model(monkeypatch, *rounds)
            async for e in await r.stream(cid, "p", "m", "a"):
                if e["type"] == "tool" and e["run"]["status"] == "waiting":
                    cards.append(e["run"]["args"]["name"])
                    asyncio.get_running_loop().call_soon(r.apps.answer, e["run"]["id"], "deny")

        await turn([SAVE_SKILL, other], [SAVE_SKILL], [other], ["ok"])
        assert cards == ["Tea", "Coffee"]  # those of the same step still ask, later ones don't
        Model(monkeypatch, [SAVE_SKILL], ["ok"], [SAVE_SKILL], ["ok"])
        for source in ("routine", "agent"):  # they don't write for the user
            await r.start(cid, "Go on", source, "x")
        assert cards == ["Tea", "Coffee"] and r.state(cid) is None
        await turn([SAVE_SKILL], ["ok"])
        assert cards == ["Tea", "Coffee", "Tea"]

    go(test)
    calls = tools(client, cid)
    assert [t["status"] for t in calls] == ["denied"] * 7 and [t["result"] == chat.ALREADY_DECLINED for t in calls] == [False, False, True, True, True, True, False]
    assert skills.library() == []


def test_auto_review_cannot_overrule_a_refusal(client, agents, monkeypatch):  # noqa: F811
    cid, asked = agents[1], []

    async def review(ctx, app, tool, args, allowed, said):
        asked.append(tool)
        return len(asked) == 1, ""

    monkeypatch.setattr(chat.review, "review", review)

    async def test(r):
        Model(monkeypatch, [SAVE_SKILL], [SAVE_SKILL], [NOTE], ["ok"])
        task = asyncio.create_task(collect(await r.stream(cid, "p", "m", "a")))
        await until(waits(r, cid))
        r.apps.answer(next(iter(r.apps.approvals)), "deny")
        await task

    go(test)
    assert asked == ["save_skill", "remember"] and [t["status"] for t in tools(client, cid)] == ["denied", "denied", "done"]  # what needs no card still runs


def test_an_empty_room_is_asked_once(client, agents, monkeypatch):  # noqa: F811
    cid = agents[1]
    monkeypatch.setattr(runs, "APPROVAL_TIMEOUT", 0.05)

    async def test(r):
        for _ in range(2):  # the next run of a routine is a new task, and may ask again
            Model(monkeypatch, [SAVE_SKILL], [SAVE_SKILL], ["ok"])
            await r.start(cid, "Go on", "routine", "x")

    go(test)
    first, second = [t["result"] for t in tools(client, cid)][:2]
    assert first.startswith("Index asked about this, but nobody answered in time") and second == chat.NOBODY_THERE
    assert [t["result"] for t in tools(client, cid)] == [first, second] * 2


# The route


def test_the_route(client, agents):  # noqa: F811
    cid, mid = agents[1], str(uuid4())
    post = lambda c=cid, **body: client.post(f"/api/conversations/{c}/messages", json={"id": mid, "content": "x", **body}).status_code  # noqa: E731
    assert post() == 409 and post(c="gone") == 404 and post(id="1") == post(content=" ") == 422
    with connect() as db:
        db.execute("INSERT INTO messages (id, conversation_id, role, content) VALUES (?, ?, 'user', 'x')", (mid, cid))
    assert post() == 200  # it was taken before
    other = client.post("/api/conversations", json={"agent_id": agents[0]["Bob"]}).json()["id"]
    assert post(c=other) == 400
