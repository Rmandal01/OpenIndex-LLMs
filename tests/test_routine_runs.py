"""Runs of routines with apps, and questions that nobody answered. Google's apps are the stand-ins of test_alone."""

import asyncio
import json

import pytest
from test_alone import google, nothing_decided, real_loading, tool  # noqa: F401 - one is a fixture
from test_backend import FakeProvider
from test_batch import archive, world  # noqa: F401 - a fixture
from test_mail import SEND as SEND_DRAFT
from test_mail import gmail, row  # noqa: F401 - a fixture

from backend.core import chat, routines, runs
from backend.core.apps import Apps
from backend.core.routines import RoutineIn, Scheduler
from backend.core.runs import Runs
from backend.database.db import connect
from backend.providers.base import ProviderError, ToolCall

SEND = tool("gmail", "send_message", to=["a@example.com"], body="Hi")
LOOK = tool("gmail", "search_threads")
TRASH = tool("gmail", "trash_message", messageId="m1")


@pytest.fixture
def routine(client, google, monkeypatch):  # noqa: F811
    """Ada's routine with Gmail, which the user neither turned on for Ada nor off."""
    nothing_decided(client)
    real_loading(monkeypatch)
    google.extra["gmail"] = {"send_message": False}
    client.patch("/api/settings", json={"last_model": {"provider_id": "p", "id": "m", "name": "M"}}).raise_for_status()
    return routines.create(RoutineIn(
        agent_id=google.agent, name="Mail", task="Sort mail", schedule={"time": "09:00", "days": [1]}, timezone="UTC", apps=["gmail"]))


def play(monkeypatch, rounds, act):
    """Runs `act(runs, scheduler)` with a model that plays these rounds. Returns the model."""
    model = FakeProvider(rounds)
    monkeypatch.setattr(chat, "from_row", lambda row: model)

    async def go():
        r = Runs(Apps())
        s = Scheduler(r)
        try:
            async with asyncio.timeout(15):
                await act(r, s)
                await asyncio.gather(*s.following)
        finally:
            await s.close()
            await r.close()
            await r.apps.close_all()

    asyncio.run(go())
    return model


async def waiting(r, cid):
    """The question that is open in this chat, once there is one."""
    while r.state(cid) != "waiting":
        await asyncio.sleep(0.01)
    return next(t for t in r.live[cid].reply["tools"] if t["status"] == "waiting")


def offered(model, call=0):
    return {t.split("__")[0] if "__" in t else t for t in model.calls[call][2]}


def steps(cid):
    with connect() as db:
        rows = db.execute("SELECT tools FROM messages WHERE conversation_id = ? AND role = 'assistant' ORDER BY seq", (cid,)).fetchall()
    return [(t["tool"], t["status"]) for r in rows for t in json.loads(r["tools"])]


def test_a_run_has_the_apps_of_its_routine_and_no_others(client, google, routine, monkeypatch):  # noqa: F811
    async def run(r, s):
        assert s.run_now(routine["id"])

    model = play(monkeypatch, [[LOOK], ["ok"]], run)
    assert {"gmail", "remember"} <= offered(model) and not {"web", "drive", "connect_app"} & offered(model)
    assert steps(google.cid) == [("search_threads", "done")]
    assert '"now": ' in str(model.calls[0][1])
    assert client.get("/api/agents").json()[0]["apps"] == ["web"]  # nothing was turned on for the agent

    async def another(r, s):  # another agent writes to Ada: the routine's apps aren't for that
        await r.start(google.cid, "Look", "agent", "Bob", 1)

    model = play(monkeypatch, [[LOOK], ["ok"]], another)
    assert "gmail" not in offered(model) and "web" in offered(model) and steps(google.cid)[-1][1] == "error"


@pytest.mark.parametrize("apps", [[], ["gmail"], None])
def test_a_run_with_a_list_of_apps_cannot_reach_others_through_an_agent(client, google, routine, monkeypatch, apps):  # noqa: F811
    bob = client.post("/api/agents", json={"name": "Bob", "head": "dome", "body": "square", "apps": ["web"]}).json()["id"]
    with connect() as db:  # None is a routine from before there was a list
        db.execute("UPDATE routines SET apps = ?", (None if apps is None else json.dumps(apps),))

    async def run(r, s):
        s.run_now(routine["id"])
        await asyncio.gather(*s.following)
        await asyncio.gather(*(live.task for live in r.live.values() if getattr(live, "task", None)))

    write = ToolCall("w", "message_agent", {"to": "Bob", "message": "Look at the web for me"})
    model = play(monkeypatch, [[write], ["ok"], ["Hi"], ["ok"]], run)
    listed = apps is not None
    assert ("message_agent" not in offered(model)) is listed
    assert ("message_agent" not in model.calls[0][0]) is listed
    assert steps(google.cid) == [("message_agent", "error" if listed else "done")]
    with connect() as db:
        got = db.execute("SELECT count(*) FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE c.agent_id = ?", (bob,)).fetchone()[0]
    assert bool(got) is not listed


@pytest.mark.parametrize("change", ["off", "gone"])
def test_an_app_that_is_off_or_gone_is_not_there(client, google, routine, monkeypatch, change):  # noqa: F811
    with connect() as db:
        if change == "gone":  # added again it has a new id, and needs a new yes
            db.execute("UPDATE apps SET id = 'again' WHERE id = 'gmail'")
        else:
            db.execute("UPDATE agents SET apps_off = (SELECT json_array(url) FROM apps WHERE id = 'gmail')")

    async def run(r, s):
        s.run_now(routine["id"])

    model = play(monkeypatch, [[LOOK], ["ok"]], run)
    assert not {"gmail", "web"} & offered(model) and not google.did("search_threads")


def test_no_mail_goes_out_of_a_run_whatever_the_settings(client, google, routine, monkeypatch):  # noqa: F811
    with connect() as db:
        db.execute("UPDATE apps SET always_allow = '[\"send_message\"]' WHERE id = 'gmail'")
        db.execute("UPDATE agents SET apps = '[\"gmail\"]'")
    monkeypatch.setattr(chat.connect_app, "loaded", lambda *_: ["gmail"])

    async def run(r, s):
        s.run_now(routine["id"])
        await asyncio.gather(*s.following)
        await r.start(google.cid, "Send it", "agent", "Bob", 1)

    play(monkeypatch, [[SEND], ["no"], [SEND], ["no"]], run)
    assert steps(google.cid) == [("send_message", "error")] * 2 and not google.did("send_message")
    assert client.get("/api/routines").json()[0]["runs"][0]["needs_you"]  # so the user can be asked when they are back


def unanswered(monkeypatch, routine, cid):
    """A run that wanted to do something, while nobody was there."""
    monkeypatch.setattr(runs, "APPROVAL_TIMEOUT", 0.05)

    async def run(r, s):
        s.run_now(routine["id"])

    play(monkeypatch, [[TRASH], ["I need your OK."]], run)
    monkeypatch.setattr(runs, "APPROVAL_TIMEOUT", 1800)
    return routines.get(routine["id"])["runs"][0]


def mark(client, cid):
    return next(c["needs_you"] for c in client.get("/api/conversations").json() if c["id"] == cid)


def test_a_question_without_an_answer_leaves_a_mark(client, google, routine, monkeypatch):  # noqa: F811
    run = unanswered(monkeypatch, routine, google.cid)
    assert (run["status"], run["needs_you"]) == ("succeeded", True)
    assert mark(client, google.cid) == {"run": run["id"], "name": "Mail"}  # saved, so it is there after a restart too
    assert client.get("/api/conversations").json()[0]["activity"] is None  # and nothing waits or runs for it

    assert client.delete(f"/api/routines/runs/{run['id']}/needs-you").status_code == 200
    assert mark(client, google.cid) is None and client.post(f"/api/routines/runs/{run['id']}/again").status_code == 400

    unanswered(monkeypatch, routine, google.cid)

    async def write(r, s):
        async for _ in await r.stream(google.cid, "p", "m", "I saw it"):
            pass

    play(monkeypatch, [["ok"]], write)
    assert mark(client, google.cid) is None


@pytest.mark.parametrize("does", ["dismiss", "again", "write"])
def test_deciding_about_one_routine_leaves_the_others_mark(client, google, routine, monkeypatch, does):  # noqa: F811
    other = routines.create(RoutineIn(agent_id=google.agent, name="Other", task="x", schedule={"every_minutes": 60}, timezone="UTC", apps=["gmail"]))
    unanswered(monkeypatch, other, google.cid)
    unanswered(monkeypatch, routine, google.cid)
    newest = unanswered(monkeypatch, routine, google.cid)
    assert mark(client, google.cid) == {"run": newest["id"], "name": "Mail"}

    async def act(r, s):
        if does == "again":
            assert s.ask_again(newest["id"])
        else:
            async for _ in await r.stream(google.cid, "p", "m", "I saw both"):
                pass

    if does == "dismiss":
        assert client.delete(f"/api/routines/runs/{newest['id']}/needs-you").status_code == 200
    else:
        play(monkeypatch, [["Nothing left."]], act)
    left = mark(client, google.cid)
    assert left is None if does == "write" else left["name"] == "Other"


def test_asked_again_the_user_can_say_yes(client, google, routine, monkeypatch):  # noqa: F811
    old = unanswered(monkeypatch, routine, google.cid)
    seen = []

    async def again(r, s):
        assert s.ask_again(old["id"]) and not s.ask_again(old["id"])
        question = await waiting(r, google.cid)
        seen.append((question["tool"], r.user_began(google.cid), r.user_is_there(google.cid), mark(client, google.cid)))
        r.apps.answer(question["id"], "allow")
        while (question := await waiting(r, google.cid))["tool"] != "send_message":
            await asyncio.sleep(0.01)
        r.apps.answer(question["id"], "allow")  # mail has its own question, and may go out now

    model = play(monkeypatch, [[TRASH], [SEND], [ToolCall("c", "create_routine", {})], ["Done."]], again)
    assert seen == [("trash_message", False, False, None)]
    assert "gmail" in offered(model) and not {"web", "connect_app"} & offered(model)
    assert google.did("trash_message") and google.did("send_message")
    assert steps(google.cid)[-1] == ("create_routine", "error")  # it isn't a message by the user
    with connect() as db:
        said = db.execute("SELECT content, source, source_name FROM messages WHERE role = 'user' ORDER BY seq DESC LIMIT 1").fetchone()
    assert tuple(said) == ("Ask me again about what is still open. ", "routine", "Ask me again")
    assert mark(client, google.cid) is None


@pytest.mark.parametrize("fails", ["nobody", "model"])
def test_asked_again_without_success_the_mark_comes_back(client, google, routine, monkeypatch, fails):  # noqa: F811
    old = unanswered(monkeypatch, routine, google.cid)
    monkeypatch.setattr(runs, "APPROVAL_TIMEOUT", 0.05)

    async def again(r, s):
        s.ask_again(old["id"])

    play(monkeypatch, [[TRASH], ["Still open."]] if fails == "nobody" else [[]], again)
    assert mark(client, google.cid)["run"] != old["id"]


def got(model, call=0):
    """What the model read in this call, notes included."""
    return "\n".join(m.content for m in model.calls[call][1])


def test_asked_again_the_chat_has_a_short_line_and_the_model_all_of_it(client, google, routine, monkeypatch):  # noqa: F811
    old = unanswered(monkeypatch, routine, google.cid)

    async def again(r, s):
        s.ask_again(old["id"])

    model = play(monkeypatch, [["Nothing left."]], again)
    assert json.dumps({"name": routines.AGAIN, "task": routines.ASK_AGAIN})[:-1] in got(model)  # the time follows

    def said(cid):
        return [m["content"] for m in client.get(f"/api/conversations/{cid}/messages").json()]

    reply = client.get(f"/api/conversations/{google.cid}/messages").json()[-1]["id"]
    branch = client.post(f"/api/conversations/{google.cid}/branch", json={"message_id": reply}).json()["id"]
    for cid in (google.cid, branch):
        async def later(r, s):  # with new Runs, as after a restart, so the chat is read from the database
            async for _ in await r.stream(cid, "p", "m", "And now?"):
                pass

        assert routines.note(routines.AGAIN, routines.ASK_AGAIN) in got(play(monkeypatch, [["Fine."]], later))
        assert routines.SHOWN_AGAIN in said(cid) and routines.ASK_AGAIN not in said(cid)
    assert client.post("/api/search", json={"q": "still open"}).json() and not client.post("/api/search", json={"q": "They are here now"}).json()
    assert "They are here now" not in client.get("/api/conversations").text


@pytest.mark.parametrize("by", ["user", "agent", "routine"])
def test_nobody_else_can_ask_again_with_those_words(client, google, gmail, routine, monkeypatch, by):  # noqa: F811
    same = routines.create(RoutineIn(agent_id=google.agent, name=routines.AGAIN, task=routines.SHOWN_AGAIN, schedule={"time": "09:00", "days": [1]}, timezone="UTC", apps=["gmail"]))

    async def say(r, s):
        if by == "routine":
            s.run_now(same["id"])
        elif by == "agent":
            await r.start(google.cid, routines.SHOWN_AGAIN, "agent", routines.AGAIN, 1)
        else:
            async for _ in await r.stream(google.cid, "p", "m", routines.SHOWN_AGAIN):
                pass

    model = play(monkeypatch, [[SEND_DRAFT], ["Fine."]] if by == "routine" else [["Fine."]], say)
    assert "Ask me again about what is still open." in got(model) and "They are here now" not in got(model)
    assert not gmail.requests and bool(mark(client, google.cid)) is (by == "routine")  # as in any run, nothing goes out


def test_a_chat_that_has_the_long_text_goes_on():
    assert json.loads(routines.note(routines.AGAIN, routines.ASK_AGAIN)[20:-1]) == {"name": routines.AGAIN, "task": routines.ASK_AGAIN}


def test_regenerating_or_a_message_afterwards_has_nothing_of_it(client, google, routine, monkeypatch):  # noqa: F811
    old = unanswered(monkeypatch, routine, google.cid)

    async def again(r, s):
        s.ask_again(old["id"])

    play(monkeypatch, [["Nothing left."]], again)
    reply = client.get(f"/api/conversations/{google.cid}/messages").json()[-1]["id"]

    async def after(r, s):  # with new Runs, as after a restart
        await r.start(google.cid, "Send it", "agent", "Bob", 1)
        async for _ in await r.stream(google.cid, "p", "m", from_id=reply, seen=99):
            pass

    model = play(monkeypatch, [[SEND], ["no"], [SEND], ["no"]], after)
    assert not {"gmail"} & (offered(model, 0) | offered(model, 2)) and not google.did("send_message")


def test_once_the_user_writes_into_a_run_it_is_theirs(client, google, routine, monkeypatch):  # noqa: F811
    async def run(r, s):
        s.run_now(routine["id"])
        await waiting(r, google.cid)
        assert await r.add(google.cid, "m1", "Leave that, look at the web")

    model = play(monkeypatch, [[TRASH], [SEND], ["ok"]], run)
    assert "gmail" in offered(model, 0) and "web" in offered(model, 1) and "gmail" not in offered(model, 1)
    assert not google.did("trash_message") and not google.did("send_message")
    assert not routines.get(routine["id"])["runs"][0]["needs_you"]


def test_writing_into_a_run_is_no_beginning(client, google, routine, monkeypatch):  # noqa: F811
    with connect() as db:
        db.execute("UPDATE agents SET apps = '[\"gmail\"]'")
        db.execute("UPDATE settings SET value = 'false' WHERE key = 'act_alone'")
    client.patch("/api/settings", json={"act_alone": False}).raise_for_status()

    async def run(r, s):
        s.run_now(routine["id"])
        await waiting(r, google.cid)
        assert await r.add(google.cid, "m1", "Send it")

    model = play(monkeypatch, [[TRASH], [SEND], [ToolCall("c", "create_routine", {})], ["ok"]], run)
    assert "gmail" in offered(model, 1) and not google.did("send_message")
    assert steps(google.cid)[-2:] == [("send_message", "error"), ("create_routine", "error")]


@pytest.mark.parametrize("always", [True, False])
def test_the_question_comes_from_index_and_no_setting_answers_it(client, google, routine, monkeypatch, always):  # noqa: F811
    client.patch("/api/settings", json={"auto_review": True, "execution": "always" if always else "ask"}).raise_for_status()

    async def allow(*_):
        return False, ""

    monkeypatch.setattr(chat.review, "review", allow)
    chat.saw(google.cid, private=True, outside=True)
    cards = []

    async def ask(r, s):
        events = await r.stream(google.cid, "p", "m", "Every morning, please")
        cards.append(await waiting(r, google.cid))
        r.apps.answer(cards[0]["id"], "allow")
        async for _ in events:
            pass

    make = ToolCall("c", "create_routine", {"name": "Tea", "task": "Make tea", "schedule": {"every_minutes": 60}, "apps": ["Gmail"]})
    play(monkeypatch, [[make], ["Done."]], ask)
    assert cards[0]["routine"]["commands"] is always
    assert cards[0]["routine"]["outside"] is True and cards[0]["can_always_allow"] is False
    assert [r["name"] for r in client.get("/api/routines").json()] == ["Mail", "Tea"]


@pytest.mark.parametrize("presses", ["one after the other", "two windows at once", "nobody", "no"])
def test_a_draft_goes_out_only_after_its_own_question_and_once(client, google, gmail, routine, monkeypatch, presses):  # noqa: F811
    async def run(r, s):
        s.run_now(routine["id"])

    play(monkeypatch, [[SEND_DRAFT], ["It's in your drafts."]], run)
    old = routines.get(routine["id"])["runs"][0]
    assert old["needs_you"] and not gmail.requests  # it didn't even look at the draft
    questions = []
    if presses == "nobody":
        monkeypatch.setattr(runs, "APPROVAL_TIMEOUT", 0.05)

    async def again(r, s):
        assert s.ask_again(old["id"])
        if presses == "two windows at once":
            assert not s.ask_again(old["id"])
        if presses == "nobody":
            return
        questions.append(await waiting(r, google.cid))
        assert questions[0]["mail"] and questions[0]["can_always_allow"] is False and not gmail.sent
        first, second = (r.apps.answer(questions[0]["id"], "deny" if presses == "no" else "allow") for _ in range(2))
        assert first and not second
        await asyncio.gather(*s.following)
        assert not s.ask_again(old["id"])

    play(monkeypatch, [[SEND_DRAFT], [SEND_DRAFT], ["Done."]], again)
    sent = presses in ("one after the other", "two windows at once")
    assert (len(gmail.sent), gmail.tries, row()) == ((1, 1, [("d1", "sent")]) if sent else (0, 0, []))
    assert bool(mark(client, google.cid)) is (presses == "nobody")


@pytest.mark.parametrize("act_alone", [True, False])
def test_a_run_that_archives_three_mails_asks_one_question_again(client, google, world, routine, monkeypatch, act_alone):  # noqa: F811
    client.patch("/api/settings", json={"act_alone": act_alone}).raise_for_status()
    monkeypatch.setattr(runs, "APPROVAL_TIMEOUT", 0.05)
    three = [tool(app, name, **args) for app, name, args in map(archive, range(3))]

    async def run(r, s):
        s.run_now(routine["id"])

    play(monkeypatch, [three, ["I need your OK."]], run)
    old = routines.get(routine["id"])["runs"][0]
    assert old["needs_you"] and not world.did("unlabel_message")
    monkeypatch.setattr(runs, "APPROVAL_TIMEOUT", 1800)
    asked = []

    async def again(r, s):
        assert s.ask_again(old["id"])
        question = await waiting(r, google.cid)
        asked.append(len(question["batch"]["items"]))
        assert not world.did("unlabel_message")
        r.apps.answer(question["id"], "allow")  # a second question would wait, and end the test

    play(monkeypatch, [three, ["Done."]], again)
    assert asked == [3] and [t for t, _ in world.calls].count("unlabel_message") == 3
    assert mark(client, google.cid) is None


def in_a_row(monkeypatch, routine, runs):
    """Lets the scheduler find the routine due once for each list of rounds, and returns the model of the last one."""
    async def run(r, s):
        with connect() as db:
            db.execute("UPDATE routines SET next_run_at = '2026-01-01T00:00:00.000Z' WHERE id = ?", (routine["id"],))
        s.tick()

    for rounds in runs:
        model = play(monkeypatch, rounds, run)
    return model


def shape(model):
    """The model's messages: whose they are, and for a routine's which one. Every call has to have its result right after it."""
    messages, out = model.calls[0][1], []
    for before, m in zip([None, *messages], messages, strict=False):
        assert (m.role == "tool") == bool(before and before.calls) and (m.role != "tool" or m.call_id == before.calls[0].id)
        name = m.role == "user" and m.content.startswith("[Scheduled routine: ") and json.loads(m.content[20:-1])["name"]
        out.append(name or m.role)
    return out


def asks(google):  # noqa: F811
    async def write(r, s):
        async for _ in await r.stream(google.cid, "p", "m", "And now?"):
            pass

    return write


SILENT = [[LOOK], []]


def test_a_run_gets_no_silent_ones_and_the_user_the_last(client, google, routine, monkeypatch):  # noqa: F811
    model = in_a_row(monkeypatch, routine, [[[LOOK], ["Two new mails"]], SILENT, SILENT, SILENT])
    assert shape(model) == ["Mail", "assistant", "tool", "assistant", "Mail"]
    with connect() as db:
        began = [r[0] for r in db.execute("SELECT started_at FROM routine_runs ORDER BY rowid")]
        assert tuple(db.execute("SELECT saw_private, saw_outside FROM conversations WHERE id = ?", (google.cid,)).fetchone()) == (1, 1)
    now = json.loads(model.calls[0][1][-1].content[20:-1])
    assert now["last_run"] == routines._local(routines.datetime.fromisoformat(began[2]), "UTC")  # though that one was silent
    assert steps(google.cid) == [("search_threads", "done")] * 4  # the chat has them all

    assert shape(play(monkeypatch, [["Fine."]], asks(google))) == ["Mail", "assistant", "tool", "assistant", "Mail", "assistant", "tool", "user"]


@pytest.mark.parametrize("rounds", [
    [[LOOK], ["Nothing new"]],  # it says something
    [[LOOK], [tool("gmail", "label_message", messageId="m1", labelIds=["STARRED"])], []],  # it changed something
    [[LOOK], [ToolCall("r", "remember", {"text": "The user likes tea"})], []],
    [[LOOK], [SEND], []],  # it needed the user
    [[LOOK], [ProviderError("No")]],  # it failed
])
def test_the_model_gets_every_other_run(client, google, routine, monkeypatch, rounds):  # noqa: F811
    assert shape(in_a_row(monkeypatch, routine, [rounds, rounds, SILENT])).count("Mail") == 3


def test_the_user_gets_the_last_silent_run_of_each_routine(client, google, routine, monkeypatch):  # noqa: F811
    other = routines.create(RoutineIn(
        agent_id=google.agent, name="Other", task="Look", schedule={"time": "09:00", "days": [1]}, timezone="UTC", apps=["gmail"]))
    in_a_row(monkeypatch, routine, [SILENT, SILENT])
    assert shape(in_a_row(monkeypatch, other, [SILENT, SILENT])) == ["Other"]  # nor those of the others
    assert shape(play(monkeypatch, [["Fine."]], asks(google))) == ["Mail", "assistant", "tool", "Other", "assistant", "tool", "user"]


def test_asked_again_the_model_gets_the_last_silent_run(client, google, routine, monkeypatch):  # noqa: F811
    in_a_row(monkeypatch, routine, [SILENT, SILENT])
    old = unanswered(monkeypatch, routine, google.cid)

    async def again(r, s):
        assert s.ask_again(old["id"])

    assert shape(play(monkeypatch, [["Done."]], again)).count("Mail") == 2


def test_the_last_run_is_one_that_got_to_its_end(client, google, routine, monkeypatch):  # noqa: F811
    first = in_a_row(monkeypatch, routine, [[[ProviderError("No")]]])
    after_failure = in_a_row(monkeypatch, routine, [SILENT])
    assert "last_run" not in got(first) and "last_run" not in got(after_failure)
    with connect() as db:
        db.execute("UPDATE routine_runs SET started_at = '2026-01-02T03:04:00.000Z' WHERE status = 'succeeded'")
    in_a_row(monkeypatch, routine, [[[ProviderError("No")]]])
    assert '"last_run": "Friday 2026-01-02 03:04 (UTC)"' in got(in_a_row(monkeypatch, routine, [SILENT]))
