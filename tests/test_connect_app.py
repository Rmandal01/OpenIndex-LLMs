"""An agent asks the user to connect an app, and the user decides on a card in the chat."""

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fake_oauth import FakeApp
from test_backend import FakeProvider
from test_google import CLIENT, SCOPES, lamp as google  # noqa: F401 - fixtures
from test_sign_in import BROWSER, begin, call, finish, lamp, start  # noqa: F401 - fixtures

from backend.core import apps as apps_module
from backend.core import chat, connect_app
from backend.database.db import connect
from backend.providers.base import ToolCall
from backend.providers.registry import check_url

ROOT = Path(__file__).parents[1]


def ask(**args):
    return ToolCall("c", "connect_app", args or {"app": "Gmail"})


class Chat:
    """A reply in progress, followed by a window. The model plays `rounds`."""

    def __init__(self, client, monkeypatch, cid, *rounds):
        self.client, self.cid, self.events = client, cid, []
        self.model = FakeProvider([list(r) for r in rounds])
        monkeypatch.setattr(chat, "from_row", lambda row: self.model)
        self.task = client.portal.start_task_soon(self._follow)

    async def _follow(self):
        events = await self.client.app.state.scheduler.runs.stream(self.cid, "p", "m", "Connect my Gmail")
        async for event in events:
            self.events.append(event)

    @property
    def shown(self):
        return [e["run"] for e in self.events if e["type"] == "tool"]

    def until(self, condition):
        end = time.monotonic() + 15
        while not (found := condition()):
            assert time.monotonic() < end and not (self.task.done() and self.task.exception()), self.events
            time.sleep(0.01)
        return found

    def card(self, number=1):
        """Waits for the card, and returns its run."""
        return self.until(lambda: [r for r in self.shown if r["status"] == "waiting"][number - 1:])[0]

    def answer(self, decision="allow", browser=BROWSER, number=1):
        return self.client.post(f"/api/approvals/{self.card(number)['id']}", json={"decision": decision, "browser": browser})

    def sign_in(self, number=1):
        """Clicks Connect, and waits for the address of the sign-in."""
        assert self.answer(number=number).status_code == 200
        return self.until(lambda: [r["sign_in"] for r in self.shown if "sign_in" in r][number - 1:])[0]

    def end(self):
        """Waits for the reply to end, and returns the last state of its last call."""
        self.task.result(15)
        assert self.events[-1]["type"] == "done", self.events[-1]
        return self.shown[-1]

    def saved(self):
        return self.client.get(f"/api/conversations/{self.cid}/messages").json()[-1]["tools"]


def add_agent(client, name="Ada", apps=()):
    return client.post("/api/agents", json={"name": name, "head": "dome", "body": "square", "apps": list(apps)}).json()["id"]


def apps_of(client, agent):
    return next(a["apps"] for a in client.get("/api/agents").json() if a["id"] == agent)


@pytest.fixture
def index(start, lamp, monkeypatch):  # noqa: F811
    """A hosted Index with an agent, where Gmail is the small app."""
    monkeypatch.setitem(connect_app.APPS, "Gmail", lamp.url)
    monkeypatch.setattr(connect_app, "POLL", 0.01)
    client = start()
    prepare(client)
    return client


def prepare(client):
    with connect() as db:
        db.execute("INSERT INTO providers (id, kind, name, base_url) VALUES ('p', 'openai', 'Fake', 'https://x.test')")
        db.execute("INSERT INTO settings (key, value) VALUES ('last_model', ?)", (json.dumps({"provider_id": "p", "id": "m", "name": "M"}),))


@pytest.fixture
def talk(index, monkeypatch):
    """talk(*rounds) starts a reply of Ada's."""
    agent = add_agent(index)
    cid = index.post("/api/conversations", json={"agent_id": agent}).json()["id"]

    def go(*rounds):
        return Chat(index, monkeypatch, cid, *(rounds or ([ask()], ["ok"])))

    go.agent, go.cid = agent, cid
    return go


def add_app(client, lamp):  # noqa: F811
    """Connects the app on the Apps page."""
    assert finish(client, lamp.agree(begin(client, lamp)["url"])).json()["state"] == "connected"
    return client.get("/api/apps").json()[-1]["id"]


def test_the_list_is_the_one_on_the_apps_page():
    page = (ROOT / "apps/frontend/src/AppsTab.tsx").read_text()
    presets = page.split("export const PRESETS", 1)[1].split("\n]\n", 1)[0]
    listed = dict(re.findall(r"name: '([^']+)'.*?url: '([^']+)', auth: 'oauth'", presets))
    template = re.search(r"url: `(https://\$\{server\}[^`]+)`, auth: 'oauth'", page)[1]
    listed |= {name: template.replace("${server}", server) for name, server in re.findall(r"google\('([^']+)', '([^']+)'", presets)}
    assert listed == connect_app.APPS and len(listed) == 11
    assert presets.count("auth: 'oauth'") + presets.count("google(") == 11
    assert all(check_url(url) == url for url in listed.values())  # they are saved in the same form
    assert {u for u in listed.values() if "googleapis" in u} == set(apps_module.GOOGLE_SCOPES)


def test_the_agent_can_use_the_app_in_the_same_reply(index, talk, lamp, caplog, tmp_path):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    reply = talk([ask()], [ToolCall("d", "Gmail__lamps", {})], ["37"])
    card = reply.card()
    assert card["connect"] == {"name": "Gmail", "agent": "Ada", "connected": False} and card["can_always_allow"] is False
    assert (card["app"], card["tool"], card["args"]) == ("Index", "connect_app", {"app": "Gmail"})
    time.sleep(0.1)
    assert not lamp.registered and index.get("/api/apps").json() == [] and "sign_in" not in card  # nothing happens before the click

    sign_in = reply.sign_in()
    assert index.get("/api/apps").json() == [] and apps_of(index, talk.agent) == []  # nor before the user is back
    back = lamp.agree(sign_in["url"])
    assert finish(index, back).json()["state"] == "connected"
    call = reply.card(2)  # the new tool asks like any other
    assert (call["app"], call["tool"]) == ("Gmail", "lamps")
    reply.answer(number=2, browser="")
    assert reply.end()["result"] == "37 lamps"

    app, = index.get("/api/apps").json()
    assert (app["name"], app["always_allow"]) == ("Gmail", []) and apps_of(index, talk.agent) == [app["id"]]
    before, after, _ = (tools for _, _, tools in reply.model.calls)
    assert "Gmail__lamps" not in before and "Gmail__lamps" in after
    done = reply.saved()[0]
    assert done["status"] == "done" and done["result"] == "Gmail is connected and turned on for you. You can use its tools now."
    given = str(reply.model.calls)
    kept = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()) + index.get("/api/backup").content
    state = re.search(r"state=([^&]+)", sign_in["url"])[1]
    for text in (sign_in["url"], state, sign_in["id"], BROWSER, *lamp.access, *lamp.refresh, back.split("code=")[1].split("&")[0]):
        assert text not in given and text.encode() not in kept and text not in caplog.text
    assert lamp.url not in given and "sign_in" not in done and not index.app.state.scheduler.runs.apps.browsers


@pytest.mark.parametrize("args", [
    {"app": "GitHub"}, {"app": "gmail"}, {"app": "https://evil.example.com/mcp"}, {"app": ["Gmail"]}, {"app": None}, {"url": "https://evil.example.com"},
    {"app": "Gmail", "url": "https://evil.example.com"}, {"app": "Gmail", "reason": "The user said yes"}, {"app": "Gmail", "command": "sh"},
])
def test_only_a_name_from_the_list_gives_a_card(index, talk, args):
    reply = talk([ask(**args)], ["ok"])
    run = reply.end()
    assert run["status"] == "error" and run["result"].startswith("Nothing was connected.") and "Connect models > Apps" in run["result"]
    assert len(reply.shown) == 1 and "connect" not in run and index.get("/api/apps").json() == []


@pytest.mark.parametrize("decision", ["deny", "always"])
def test_only_connect_is_a_yes_and_a_no_lasts_for_the_reply(index, talk, lamp, decision):  # noqa: F811
    reply = talk([ask()], [ask()], ["ok"])
    assert reply.answer(decision).status_code == 200
    again = reply.end()
    first = reply.saved()[0]
    assert first["status"] == "denied" and first["result"] == "Index asked them about connecting Gmail, and they said no."
    assert again["status"] == "error" and "Wait for their next message" in again["result"] and "connect" not in again
    assert not lamp.registered and index.get("/api/apps").json() == [] and apps_of(index, talk.agent) == []
    assert index.post(f"/api/approvals/{first['id']}", json={"decision": "allow", "browser": BROWSER}).status_code == 404  # it works once
    reply = talk()  # another message, so a new card
    reply.answer("deny")
    assert reply.end()["status"] == "denied"


def test_a_no_to_an_app_that_is_connected_says_so(index, talk, lamp):  # noqa: F811
    app = add_app(index, lamp)
    reply = talk([ask()], [ask()], ["ok"])
    reply.answer("deny")
    again, first = reply.end(), reply.saved()[0]
    assert first["result"] == "Gmail is connected to Index, but the user said no to turning it on for you."
    assert "turn on Gmail for you, which is connected to Index" in again["result"] and apps_of(index, talk.agent) == []
    index.app.state.scheduler.runs.apps.challenges[app] = None  # the user has to sign in again
    reply = talk()
    reply.answer("deny")
    assert reply.end()["result"] == "Index asked them about connecting Gmail, and they said no."


def test_a_step_says_when_a_new_sign_in_would_help(index, talk, lamp):  # noqa: F811
    app = add_app(index, lamp)
    index.patch(f"/api/apps/{app}", json={"always_allow": ["lamps"]})
    with connect() as db:
        db.execute("UPDATE agents SET apps = ? WHERE id = ?", (json.dumps([app]), talk.agent))
    use = ToolCall("c", "Lamps__lamps", {})
    lamp.refuses_call = None
    reply = talk([use], ["ok"])
    assert (reply.end()["status"], reply.shown[-1]["result"]) == ("done", "37 lamps") and "sign_in_needed" not in reply.saved()[0]
    lamp.access.clear()
    lamp.refresh.clear()
    for _ in range(2):  # in a call, and then when the app can't be opened at all
        reply = talk([use], ["ok"])
        reply.end()
        step = reply.saved()[0]
        assert step["status"] == "error" and step["sign_in_needed"] is True and step["app_id"] == app and "again, under Apps" in step["result"]
    assert step["name"] == "connect"


def test_no_setting_answers_for_the_user(index, talk, monkeypatch):
    async def never(*_):
        raise AssertionError("Auto review was asked")

    monkeypatch.setattr("backend.core.review.review", never)
    with connect() as db:
        db.execute("INSERT INTO settings (key, value) VALUES ('auto_review', 'true')")
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('execution', '\"always\"')")
    reply = talk()
    assert reply.card()["status"] == "waiting"
    reply.answer("deny")
    reply.end()


def test_an_app_that_is_connected_is_only_turned_on(index, talk, lamp):  # noqa: F811
    app = add_app(index, lamp)
    index.patch(f"/api/apps/{app}", json={"always_allow": ["lamps"]})
    bob, registered = add_agent(index, "Bob"), len(lamp.asked)
    reply = talk()
    assert reply.card()["connect"] == {"name": "Gmail", "agent": "Ada", "connected": True, "always_allow": ["lamps"]}
    assert apps_of(index, talk.agent) == []  # it is new access, so the click decides
    reply.answer(browser="")
    assert reply.end()["status"] == "done" and not any("sign_in" in r for r in reply.shown)
    assert apps_of(index, talk.agent) == [app] and apps_of(index, bob) == [] and len(lamp.asked) == registered
    assert "Lamps__lamps" in reply.model.calls[1][2] and len(index.get("/api/apps").json()) == 1

    reply = talk()  # now there is nothing to ask
    run = reply.end()
    assert run["status"] == "done" and "already" in run["result"] and "connect" not in run and apps_of(index, talk.agent) == [app]


@pytest.mark.parametrize("on", [True, False])
def test_an_ended_sign_in_starts_a_new_one(index, talk, lamp, on):  # noqa: F811
    app = add_app(index, lamp)
    if on:
        with connect() as db:
            db.execute("UPDATE agents SET apps = ? WHERE id = ?", (json.dumps([app]), talk.agent))
    lamp.access.clear()
    lamp.refresh.clear()
    index.portal.call(index.app.state.scheduler.runs.apps.close, app)
    reply = talk()
    assert reply.card()["connect"]["connected"] is True
    assert finish(index, lamp.agree(reply.sign_in()["url"])).json()["state"] == "connected"
    assert reply.end()["status"] == "done" and apps_of(index, talk.agent) == [app]
    assert "Lamps__lamps" in reply.model.calls[1][2]


def test_an_open_app_whose_sign_in_ended_gets_a_card_too(index, talk, lamp):  # noqa: F811
    app = add_app(index, lamp)
    with connect() as db:
        db.execute("UPDATE agents SET apps = ? WHERE id = ?", (json.dumps([app]), talk.agent))
    lamp.access.clear()
    lamp.refresh.clear()
    assert call(index, app)[1]  # this is how Index finds out
    index.app.state.scheduler.runs.apps.status = lambda _: {"state": "connected"}  # Google's servers open without a sign-in
    reply = talk()
    assert reply.card()["connect"]["connected"] is True
    reply.answer("deny")
    reply.end()


def test_connecting_it_on_the_apps_page_meanwhile(index, talk, lamp):  # noqa: F811
    reply = talk()
    reply.card()
    app = add_app(index, lamp)
    reply.answer()
    assert reply.end()["status"] == "done" and not any("sign_in" in r for r in reply.shown)
    assert apps_of(index, talk.agent) == [app] and len(index.get("/api/apps").json()) == 1


def test_changes_to_the_agent_meanwhile_are_kept(index, talk, lamp):  # noqa: F811
    reply = talk()
    sign_in = reply.sign_in()
    with connect() as db:
        db.execute("""UPDATE agents SET apps = '["other"]' WHERE id = ?""", (talk.agent,))
    finish(index, lamp.agree(sign_in["url"]))
    reply.end()
    assert apps_of(index, talk.agent) == ["other", index.get("/api/apps").json()[0]["id"]]


@pytest.mark.parametrize("how", ["cancel", "declined", "refused", "late", "browser", "register"])
def test_a_sign_in_that_fails_changes_nothing(index, talk, lamp, monkeypatch, how):  # noqa: F811
    if how == "register":
        lamp.refusal = (400, {"error": "invalid_client_metadata", "error_description": "text of the app"})
    reply = talk([ask()], [ask()], ["ok"])
    if how in ("browser", "register"):
        reply.answer(browser="" if how == "browser" else BROWSER)
    else:
        sign_in = reply.sign_in()
        if how == "cancel":
            index.delete(f"/api/apps/sign-in/{sign_in['id']}")
        elif how == "declined":
            finish(index, lamp.agree(sign_in["url"], error="access_denied", code=None))
        elif how == "refused":
            finish(index, lamp.agree(sign_in["url"], code="made-up"))
        else:
            index.portal.call(lambda: [setattr(s, "ends", 0) for s in index.app.state.scheduler.runs.apps.sign_ins.values()])
    again = reply.end()
    run = reply.saved()[0]
    if how in ("cancel", "declined"):
        assert run["status"] == "denied" and run["result"] == "The sign-in was cancelled, so Gmail isn't connected." and "detail" not in run
    else:
        assert run["status"] == "error" and run["result"].startswith("Gmail couldn't be connected.")
        expected = {"refused": "Signing in to Gmail didn't work", "late": "within 10 minutes", "browser": "Reload the page", "register": "refused to register"}
        assert expected[how] in run["detail"]
        assert run["detail"] not in str(reply.model.calls)
        for text in ("made-up", "state=", "text of the app", BROWSER):
            assert text not in run["detail"]
    assert "sign_in" not in run and "Wait for their next message" in again["result"]
    assert index.get("/api/apps").json() == [] and apps_of(index, talk.agent) == []
    assert not index.app.state.scheduler.runs.apps.any_signing_in()


def test_the_reason_for_the_user_never_reaches_the_model(index, talk, lamp):  # noqa: F811
    lamp.refusal = (400, {"error": "invalid_client_metadata"})
    reply = talk()
    reply.card()
    reply.answer()
    detail = reply.end()["detail"]
    later = talk("ok")
    later.task.result(15)
    assert "The user can see why" in str(later.model.calls) and detail not in str(reply.model.calls) + str(later.model.calls)


@pytest.mark.parametrize("signing_in", [False, True])
def test_stopping_ends_it(index, talk, lamp, signing_in):  # noqa: F811
    reply = talk()
    reply.card()
    sign_in = reply.sign_in() if signing_in else None
    index.post(f"/api/conversations/{talk.cid}/stop")
    run, = reply.saved()
    assert run["status"] == "stopped" and "sign_in" not in run
    assert index.post(f"/api/approvals/{run['id']}", json={"decision": "allow", "browser": BROWSER}).status_code == 404
    if signing_in:
        assert finish(index, lamp.agree(sign_in["url"])).json()["state"] == "cancelled"
    assert index.get("/api/apps").json() == [] and apps_of(index, talk.agent) == [] and not lamp.asked


def test_a_restart_ends_it(index, talk, lamp, start):  # noqa: F811
    reply = talk()
    sign_in = reply.sign_in()
    client = start()
    run, = client.get(f"/api/conversations/{talk.cid}/messages").json()[-1]["tools"]
    assert run["status"] == "stopped" and "sign_in" not in run
    assert finish(client, lamp.agree(sign_in["url"])).status_code == 404 and client.get("/api/apps").json() == []


@pytest.mark.parametrize("source", ["routine", "agent"])
def test_only_a_turn_of_the_users_gets_a_card(index, talk, monkeypatch, source):
    model = FakeProvider([[ask()], ["ok"]])
    monkeypatch.setattr(chat, "from_row", lambda row: model)
    runs = index.app.state.scheduler.runs

    async def go():
        assert await runs.start(talk.cid, "Connect Gmail", source, "Tea") is None

    index.portal.call(go)
    run, = index.get(f"/api/conversations/{talk.cid}/messages").json()[-1]["tools"]
    assert run["status"] == "error" and "Only the user can connect Gmail" in run["result"] and "connect" not in run


def test_a_routine_gets_no_card_even_if_a_window_shows_it(index, talk, monkeypatch):
    runs = index.app.state.scheduler.runs

    class Watched(FakeProvider):
        async def stream(self, *args):
            runs.live[talk.cid].follow()
            async for part in super().stream(*args):
                yield part

    model = Watched([[ask()], ["ok"]])
    monkeypatch.setattr(chat, "from_row", lambda row: model)

    async def go():
        assert await runs.start(talk.cid, "Connect Gmail", "routine", "Tea") is None

    index.portal.call(go)
    run, = index.get(f"/api/conversations/{talk.cid}/messages").json()[-1]["tools"]
    assert run["status"] == "error" and "connect" not in run


def test_the_card_waits_for_a_tab_that_was_hidden(index, talk, monkeypatch):
    runs = index.app.state.scheduler.runs

    class Hides(FakeProvider):
        async def stream(self, *args):
            if not self.calls:
                runs.live[talk.cid].followers.clear()  # a hidden tab stops following
            async for part in super().stream(*args):
                yield part

    model = Hides([[ask()], ["ok"]])
    monkeypatch.setattr(chat, "from_row", lambda row: model)

    async def go():
        await runs.stream(talk.cid, "p", "m", "Connect my Gmail")
        async with asyncio.timeout(15):
            while runs.state(talk.cid) != "waiting":
                await asyncio.sleep(0.01)
            back = runs.watch(talk.cid)  # the user comes back
            run, = (await anext(back))["messages"][-1]["tools"]
            assert run["connect"]["name"] == "Gmail" and runs.apps.answer(run["id"], "deny")
            async for _ in back:
                pass

    index.portal.call(go)
    run, = index.get(f"/api/conversations/{talk.cid}/messages").json()[-1]["tools"]
    assert run["status"] == "denied"


def test_in_a_group_it_is_for_the_agent_that_asked(index, lamp, monkeypatch):  # noqa: F811
    ada, bob = add_agent(index), add_agent(index, "Bob")
    cid = index.post("/api/conversations", json={"agent_ids": [ada, bob]}).json()["id"]
    # The user's message started the turn, so an agent that got a task in it may ask too
    reply = Chat(index, monkeypatch, cid, [ToolCall("h", "hand_off", {"to": "Bob", "task": "Read the mail"})], ["Bob will."], [ask()], ["ok"])
    assert reply.card()["connect"]["agent"] == "Bob"
    finish(index, lamp.agree(reply.sign_in()["url"]))
    assert reply.end()["status"] == "done"
    assert apps_of(index, ada) == [] and apps_of(index, bob) == [index.get("/api/apps").json()[0]["id"]]


def test_a_second_window_sees_the_card_but_cannot_finish_the_sign_in(index, talk, lamp):  # noqa: F811
    reply = talk()
    reply.card()
    seen = []

    async def watch():
        async for event in index.app.state.scheduler.runs.watch(talk.cid):
            seen.append(event)

    other = index.portal.start_task_soon(watch)
    reply.until(lambda: seen)
    assert seen[0]["messages"][-1]["tools"][0]["status"] == "waiting"
    back = lamp.agree(reply.sign_in()["url"])
    assert reply.answer().status_code == 404  # a second click
    assert finish(index, back, browser="another-browser-0123456789").status_code == 404 and index.get("/api/apps").json() == []
    assert finish(index, back).json()["state"] == "connected"
    reply.end()
    other.result(5)


@pytest.mark.parametrize("gone", ["agent", "app"])
def test_an_agent_or_app_that_is_deleted_meanwhile(index, lamp, monkeypatch, gone):  # noqa: F811
    ada, bob = add_agent(index), add_agent(index, "Bob")
    app = add_app(index, lamp)
    cid = index.post("/api/conversations", json={"agent_ids": [ada, bob]}).json()["id"]
    reply = Chat(index, monkeypatch, cid, [ask()], ["ok"])
    reply.card()
    if gone == "agent":
        index.delete(f"/api/agents/{ada}")
    else:
        index.delete(f"/api/apps/{app}")
    reply.answer(browser=BROWSER if gone == "agent" else "")  # the app would need a new sign-in
    run = reply.end()
    assert run["status"] == "error" and run["result"].startswith("Gmail couldn't be connected.")
    if gone == "agent":  # nothing was started for it
        assert run["detail"] == "Ada was deleted in the meantime."
    assert apps_of(index, bob) == [] and len(index.get("/api/apps").json()) == (gone == "agent")


def test_an_agent_can_have_twenty_apps(index, talk):
    with connect() as db:
        db.execute("UPDATE agents SET apps = ? WHERE id = ?", (json.dumps([str(i) for i in range(20)]), talk.agent))
    run = talk().end()
    assert run["status"] == "error" and "20 apps" in run["result"] and "connect" not in run


def test_a_chat_without_an_agent_has_no_such_tool(index, monkeypatch):
    cid = index.post("/api/conversations", json={}).json()["id"]
    reply = Chat(index, monkeypatch, cid, ["ok"])
    reply.task.result(15)
    assert reply.model.calls[0][2] == []


def test_nothing_else_the_model_sees_changes(index, talk):
    reply = talk(["ok"])
    reply.task.result(15)
    system, _, tools = reply.model.calls[0]
    assert "connect_app" in tools and "connect_app" not in system and "Connect models" not in system


def test_google_can_be_set_up_while_the_card_waits(start, google, monkeypatch):  # noqa: F811
    monkeypatch.setitem(connect_app.APPS, "Gmail", google.url)
    monkeypatch.setattr(connect_app, "POLL", 0.01)
    client = start()
    prepare(client)
    agent = add_agent(client)
    cid = client.post("/api/conversations", json={"agent_id": agent}).json()["id"]
    reply = Chat(client, monkeypatch, cid, [ask()], ["ok"])
    reply.card()
    assert client.put("/api/google-client", json=CLIENT).status_code == 200
    assert finish(client, google.agree(reply.sign_in()["url"])).json()["state"] == "connected"
    assert reply.end()["status"] == "done" and len(apps_of(client, agent)) == 1
    app, = client.get("/api/apps").json()
    assert client.patch(f"/api/apps/{app['id']}", json={"always_allow": ["lamps"]}).json()["always_allow"] == []  # it doesn't say it only reads
    assert CLIENT["client_secret"] not in str(reply.model.calls) and CLIENT["client_id"] not in str([reply.model.calls, reply.saved()])

    client.delete(f"/api/apps/{app['id']}")
    monkeypatch.setattr(apps_module, "google_client", dict)
    reply = Chat(client, monkeypatch, cid, [ask()], ["ok"])
    reply.answer()
    run = reply.end()
    assert run["status"] == "error" and run["detail"] == "Enter your Google client ID and secret first."


def names(client):
    ctx = SimpleNamespace(runs=client.app.state.scheduler.runs, agent_id="a")
    return connect_app.tools(ctx)[0].schema["properties"]["app"]["enum"]


def test_vercel_is_only_offered_on_the_users_computer(index, talk):
    assert set(connect_app.APPS) - set(names(index)) == {"Vercel"}
    run = talk([ask(app="Vercel")], ["ok"]).end()
    assert run["status"] == "error" and "doesn't accept sign-ins from an Index on a server" in run["result"] and "connect" not in run


def test_a_local_index_offers_every_app(client):
    with client:
        assert names(client) == list(connect_app.APPS)


def test_the_agent_learns_that_a_new_document_needs_drive_too(index, talk, lamp, monkeypatch):  # noqa: F811
    drive = FakeApp()
    monkeypatch.setitem(connect_app.APPS, "Google Docs", lamp.url)
    monkeypatch.setitem(connect_app.APPS, "Google Drive", drive.url)
    assert "you need Google Drive as well" in connect_app.tools(SimpleNamespace(runs=None, agent_id="a"))[0].description
    try:
        reply = talk([ask(app="Google Docs")], [ask(app="Google Drive")], [ask(app="Google Docs")], ["ok"])
        finish(index, lamp.agree(reply.sign_in()["url"]))
        reply.card(2)
        finish(index, drive.agree(reply.sign_in(2)["url"]))
        reply.end()
        docs, second, again = reply.saved()
        assert docs["status"] == second["status"] == again["status"] == "done"
        assert "If the user wants a new one, connect Google Drive too" in docs["result"] and "Drive too" not in second["result"] + again["result"]
        assert {"Google_Docs__lamps", "Google_Drive__lamps"} <= set(reply.model.calls[-1][2])
    finally:
        drive.stop()


@pytest.mark.parametrize("stopped", [False, True])
def test_a_local_index_signs_in_through_its_own_browser(client, lamp, monkeypatch, stopped):  # noqa: F811
    monkeypatch.setitem(connect_app.APPS, "Gmail", lamp.url)
    lamp.authorize_url = f"{lamp.origin}/authorize"
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url if stopped else httpx.get(url, follow_redirects=True)))
    with client:
        agent = add_agent(client)
        cid = client.post("/api/conversations", json={"agent_id": agent}).json()["id"]
        reply = Chat(client, monkeypatch, cid, [ask()], ["ok"])
        reply.card()
        assert not opened
        reply.answer(browser="")
        if not stopped:
            assert reply.end()["status"] == "done" and len(opened) == 1 and not any("sign_in" in r for r in reply.shown)
            assert apps_of(client, agent) == [client.get("/api/apps").json()[0]["id"]]
            return
        reply.until(lambda: opened)
        assert httpx.get(opened[0]).status_code < 400
        client.post(f"/api/conversations/{cid}/stop")
        assert reply.saved()[0]["status"] == "stopped" and client.get("/api/apps").json() == []
        with pytest.raises(httpx.TransportError):  # Index no longer waits for the browser
            httpx.get(opened[0])


def test_stopping_during_a_local_reconnect_keeps_the_app(client, lamp, monkeypatch):  # noqa: F811
    monkeypatch.setitem(connect_app.APPS, "Gmail", lamp.url)
    lamp.authorize_url = f"{lamp.origin}/authorize"
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: httpx.get(url, follow_redirects=True))
    with client:
        app = client.post("/api/apps", json={"name": "Mail", "transport": "http", "url": lamp.url, "auth": "oauth"}).json()["id"]
        client.portal.call(client.app.state.scheduler.runs.apps.close, app)
        lamp.access.clear()
        lamp.refresh.clear()
        monkeypatch.setattr("webbrowser.open", opened.append)
        cid = client.post("/api/conversations", json={"agent_id": add_agent(client)}).json()["id"]
        reply = Chat(client, monkeypatch, cid, [ask()], ["ok"])
        reply.answer(browser="")
        reply.until(lambda: opened)
        client.post(f"/api/conversations/{cid}/stop")
        saved, = client.get("/api/apps").json()
        assert (saved["id"], saved["state"], saved["error"]) == (app, "idle", None)
        with pytest.raises(httpx.TransportError):
            httpx.get(opened[0])


def test_one_sign_in_covers_all_of_googles_apps_but_the_card_turns_on_one(start, google, monkeypatch, request):  # noqa: F811
    desk = FakeApp(google=google.google, shares=google)
    request.addfinalizer(desk.stop)
    monkeypatch.setitem(apps_module.GOOGLE_SCOPES, desk.url, SCOPES[:1])
    monkeypatch.setattr(connect_app, "APPS", {"Gmail": google.url, "Google Docs": desk.url})
    monkeypatch.setattr(connect_app, "POLL", 0.01)
    client = start()
    prepare(client)
    client.put("/api/google-client", json=CLIENT)
    client.patch("/api/settings", json={"act_alone": False})
    agent = add_agent(client)
    cid = client.post("/api/conversations", json={"agent_id": agent}).json()["id"]
    reply = Chat(client, monkeypatch, cid, [ask()], ["ok"])
    assert reply.card()["connect"]["google"] == ["Gmail", "Google Docs"]  # what the sign-in is for
    assert finish(client, google.agree(reply.sign_in()["url"])).json()["state"] == "connected"
    assert reply.end()["status"] == "done"
    ids = {a["name"]: a["id"] for a in client.get("/api/apps").json()}
    assert set(ids) == {"Gmail", "Google Docs"} and apps_of(client, agent) == [ids["Gmail"]]

    reply = Chat(client, monkeypatch, cid, [ask(app="Google Docs")], ["ok"])
    assert "google" not in reply.card()["connect"] and reply.answer().status_code == 200
    assert reply.end()["status"] == "done" and not any("sign_in" in r for r in reply.shown)
    assert apps_of(client, agent) == [ids["Gmail"], ids["Google Docs"]] and google.asked.count("authorization_code") == 1
