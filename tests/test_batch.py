"""One question for several steps of the same kind: what it covers, and what it doesn't."""

import json
from collections import Counter

import pytest
from test_alone import FOLDER, OTHER, OWNER, SHEET, google  # noqa: F401 - a fixture
from test_backend import FakeProvider, drive

from backend.core import batch, cards, chat
from backend.core.apps import Apps
from backend.database.db import connect
from backend.providers.base import ToolCall

TARGET = "target-folder-1"
WORD = "Zanzibarwort"


@pytest.fixture
def world(google, monkeypatch):  # noqa: F811
    """Mails m-id-0.., conversations t-id-0.. and files f-id-0.. that Google's stand-in knows."""
    google.files = {f"f-id-{i}": {"title": f"File {i} {WORD}", "mimeType": SHEET} for i in range(30)} | {TARGET: {"title": "Invoices", "mimeType": FOLDER}}
    google.rights = {f: [OWNER] for f in google.files}
    google.gone, google.fails_for, google.more, google.count = set(), set(), {}, 5
    before = google.answer

    def mail(id, day=1):
        return {"id": id, "subject": f"Subject {id} {WORD}", "sender": f"{id}@example.com", "date": f"2026-12-{day:02}T09:00:00Z"}

    def answer(name, args):
        id = next(iter(args.get(k) for k in ("fileId", "messageId", "threadId") if k in args), None)
        if id in google.gone:
            return {}
        if name == "get_file_metadata":
            return {"id": id, **google.files.get(id, {})}
        if name == "get_file_permissions":
            return {"permissions": google.rights.get(id)}
        if name == "get_message":
            return mail(id)
        if name == "get_thread":
            return {"id": id, "messages": [mail(f"{id}-new", 9), mail(f"{id}-old", 2), *google.more.get(id, [])], "messageCount": google.count}
        return before(name, args)

    call = Apps.call

    async def failing(self, app_id, tool, args, kept=None):
        if set(map(str, args.values())) & google.fails_for and not tool.startswith("get_"):
            google.calls.append((tool, args))
            return "The tool failed: no", True
        return await call(self, app_id, tool, args, kept)

    monkeypatch.setattr(google, "answer", answer)
    monkeypatch.setattr(Apps, "call", failing)
    return google


def archive(i, label="INBOX"):
    return "gmail", "unlabel_message", {"messageId": f"m-id-{i}", "labelIds": [label]}


def thread(i, label="INBOX"):
    return "gmail", "unlabel_thread", {"threadId": f"t-id-{i}", "labelIds": [label]}


def rename(i, title="New"):
    return "drive", "update_file", {"fileId": f"f-id-{i}", "title": f"{title} {i}"}


def move(i, folder=TARGET):
    return "drive", "update_file", {"fileId": f"f-id-{i}", "parentId": folder}


@pytest.fixture
def play(world, monkeypatch):
    """Plays a reply whose rounds are lists of calls. Returns the questions as they were asked, and the steps as they ended."""
    def go(*rounds, decision="allow", cid=None):
        n, made = iter(range(1000)), []
        for calls in rounds:
            made.append([ToolCall(f"c{next(n)}", f"{app}__{tool}", args) for app, tool, args in calls])
        world.model = FakeProvider([*made, ["ok"]])
        events = drive(cid or world.cid, "go", world.model, monkeypatch, decision)
        assert events[-1]["type"] == "done", events[-1]
        runs, asked = {}, []
        for e in events:
            if e["type"] == "tool":
                runs[e["run"]["id"]] = e["run"]
                if e["run"]["status"] == "waiting":
                    asked.append(json.loads(json.dumps(e["run"])))
        return asked, [*runs.values()]

    return go


def changes(world):
    return [args for name, args in world.calls if not name.startswith("get_")]


@pytest.mark.parametrize("call, do, name", [
    (archive, "archive", "Subject m-id-{}"), (lambda i: archive(i, "UNREAD"), "mark_read", "Subject m-id-{}"),
    (lambda i: ("gmail", "update_message_labels", {"messageId": f"m-id-{i}", "removeLabelIds": ["INBOX"]}), "archive", "Subject m-id-{}"),
])
def test_mails(world, play, call, do, name):
    (asked,), runs = play([call(i) for i in range(5)])
    assert asked["can_always_allow"] is False and asked["batch"]["do"] == do and "folder" not in asked["batch"]
    assert [(i["subject"], i["from"], i["date"]) for i in asked["batch"]["items"]] == [
        (f"{name.format(i)} {WORD}", f"m-id-{i}@example.com", "2026-12-01T09:00:00+00:00") for i in range(5)]
    assert [i["id"] for i in asked["batch"]["items"]] == [r["id"] for r in runs] and asked["id"] == runs[0]["id"]
    assert [r["status"] for r in runs] == ["done"] * 5 and changes(world) == [call(i)[2] for i in range(5)]
    assert [i["outcome"] for i in runs[0]["batch"]["items"]] == ["done"] * 5 and not any("batch" in r for r in runs[1:])


def test_a_conversation_shows_its_newest_mail_and_how_many_there_are(play):
    (asked,), _ = play([thread(1), thread(2)])
    assert [(i["from"], i["date"][:10], i["count"]) for i in asked["batch"]["items"]] == [(f"t-id-{i}-new@example.com", "2026-12-09", 5) for i in (1, 2)]


MORE = {"id": "another-mail", "subject": "New", "sender": "x@example.com", "date": "2026-12-10T09:00:00Z"}


@pytest.mark.parametrize("label", ["INBOX", "UNREAD"])
@pytest.mark.parametrize("change, said", [
    (lambda w: None, None), (lambda w: w.more.update({"t-id-2": [MORE]}), cards.NEW_MAIL),
    (lambda w: w.more.update({"t-id-2": [{**MORE, "date": "2026-12-09T09:00:00.5Z"}]}), cards.NEW_MAIL),
    (lambda w: w.gone.add("t-id-2"), cards.NOT_CHECKED),
])
def test_a_conversation_with_a_new_mail_since_the_question_is_left_alone(world, play, monkeypatch, label, change, said):
    before = batch.agreed

    async def meanwhile(*a):
        change(world)
        await before(*a)

    monkeypatch.setattr(batch, "agreed", meanwhile)
    _, runs = play([thread(i, label) for i in (1, 2, 3)])
    assert [i["outcome"] for i in runs[0]["batch"]["items"]] == ["done", "failed" if said else "done", "done"]
    assert [a["threadId"] for a in changes(world)] == ["t-id-1", *([] if said else ["t-id-2"]), "t-id-3"] and (not said or runs[1]["result"] == said)
    assert [r.get("not_done") for r in runs] == [None, {None: None, cards.NEW_MAIL: "new_mail", cards.NOT_CHECKED: "not_checked"}[said], None]
    assert all(set(i) == {"id", "subject", "from", "date", "count", "outcome"} for i in runs[0]["batch"]["items"])


def test_only_the_number_changed(world, play, monkeypatch):
    before = batch.agreed

    async def meanwhile(*a):
        world.count = 6
        await before(*a)

    monkeypatch.setattr(batch, "agreed", meanwhile)
    _, runs = play([thread(1), thread(2)])
    assert [r["result"] for r in runs] == [cards.NEW_MAIL] * 2 and not changes(world)


def test_files(play):
    (first, second), runs = play([rename(1), rename(2)], [move(1), move(2)])
    assert first["batch"]["do"] == "rename" and [(i["file"], i["title"]) for i in first["batch"]["items"]] == [(f"File {i} {WORD}", f"New {i}") for i in (1, 2)]
    assert second["batch"]["do"] == "move" and second["batch"]["folder"] == "Invoices" and [r["status"] for r in runs] == ["done"] * 4


def test_a_no_counts_for_all_of_them_and_for_what_did_not_fit(world, play):
    (asked,), runs = play([archive(i) for i in range(23)], [archive(30), archive(31)], decision="deny")
    assert len(asked["batch"]["items"]) == 20 and {r["status"] for r in runs} == {"denied"} and len(runs) == 25 and not changes(world)
    assert {i["outcome"] for i in runs[0]["batch"]["items"]} == {"not_done"}


@pytest.mark.parametrize("decision", ["always", "expired"])
def test_only_a_plain_yes_counts(world, play, decision):
    (asked,), runs = play([archive(1), archive(2)], decision=decision)
    assert not changes(world) and [r["status"] for r in runs] == ["denied"] * 2
    with connect() as db:
        assert db.execute("SELECT always_allow FROM apps WHERE id = 'gmail'").fetchone()[0] == "[]"


def test_at_most_twenty_and_then_the_next_question(world, play):
    asked, runs = play([archive(i) for i in range(23)])
    assert [len(a["batch"]["items"]) for a in asked] == [20, 3] and len(changes(world)) == 23


def test_a_yes_counts_once_and_only_for_those_calls(world, play):
    asked, _ = play([archive(1), archive(2)], [archive(1), archive(2)], [archive(3)])
    assert [len(a["batch"]["items"]) if "batch" in a else 1 for a in asked] == [2, 2, 1] and len(changes(world)) == 5


def test_one_that_cannot_be_looked_up_gets_its_own_question(world, play):
    world.gone = {"m-id-2"}
    asked, runs = play([archive(1), archive(2), archive(3)])
    assert [len(a["batch"]["items"]) if "batch" in a else a["args"]["messageId"] for a in asked] == [2, "m-id-2"]
    assert [a["messageId"] for a in changes(world)] == ["m-id-1", "m-id-2", "m-id-3"]


@pytest.mark.parametrize("calls", [
    [archive(1), archive(1)],  # the same one
    [archive(1), archive(2, "UNREAD")], [archive(1), thread(1)], [rename(1), move(2)], [move(1), move(2, "f-id-3")],  # not the same step
    [archive(1), ("gmail", "unlabel_message", {"messageId": "m-id-2", "labelIds": ["INBOX", "UNREAD"]})],
    [archive(1), ("gmail", "unlabel_message", {"messageId": "m-id-2", "labelIds": ["INBOX"], "other": 1})],
    [("gmail", "trash_message", {"messageId": f"m-id-{i}"}) for i in (1, 2)], [("drive", "trash_file", {"fileId": f"f-id-{i}"}) for i in (1, 2)],
    [("drive", "update_file", {"fileId": f"f-id-{i}", "title": "x", "parentId": TARGET}) for i in (1, 2)],
    [("gmail", "unlabel_message", {"messageId": f"m-id-{i}", "labelIds": ["SPAM"]}) for i in (1, 2)],
    [("drive", "update_file", {"fileId": f"f-id-{i}", "title": "a‮b"}) for i in (1, 2)],
    [("web", "post", {"messageId": f"m-id-{i}", "labelIds": ["INBOX"]}) for i in (1, 2)],
])
def test_other_steps_are_asked_about_one_by_one(play, calls):
    asked, runs = play(calls)
    assert not any("batch" in a for a in asked) and len(runs) == 2 and (len(asked) == 2 or calls[0][0] == "web")


@pytest.mark.parametrize("google, tool", [("drive", "share_file"), ("drive", "trash_file"), ("gmail", "trash_thread"), ("gmail", "send_message"),
                                          ("gmail", "delete_draft"), ("calendar", "delete_event"), ("docs", "update_doc")])
@pytest.mark.parametrize("args", [{"fileId": "f-id-1", "title": "x"}, {"messageId": "m-id-1", "labelIds": ["INBOX"]}, {"threadId": "t-id-1", "labelIds": ["INBOX"]}])
def test_nothing_that_deletes_shares_or_sends_is_ever_in_one(google, tool, args):  # noqa: F811
    assert batch._kind(google, tool, args) is None


def test_something_else_in_between_ends_the_batch(play):
    asked, _ = play([archive(1), archive(2), ("gmail", "trash_message", {"messageId": "m-id-3"}), archive(3), archive(4)])
    assert [len(a["batch"]["items"]) if "batch" in a else a["tool"] for a in asked] == [2, "trash_message", 2]


@pytest.mark.parametrize("call", [rename, move])
@pytest.mark.parametrize("change", [
    lambda w: w.rights.update({"f-id-1": [OWNER, OTHER]}), lambda w: w.rights.update({"f-id-1": None}), lambda w: w.files["f-id-1"].update(sharedDriveId="d"),
])
def test_a_file_that_others_can_see_is_not_in_it(world, play, call, change):
    change(world)
    asked, _ = play([call(0), call(1), call(2)])
    assert [len(a["batch"]["items"]) if "batch" in a else a["args"]["fileId"] for a in asked] == [2, "f-id-1"]


@pytest.mark.parametrize("change", [
    lambda w: w.rights.update({TARGET: [OWNER, OTHER]}), lambda w: w.files[TARGET].update(mimeType=SHEET), lambda w: w.gone.add(TARGET),
])
def test_only_into_a_folder_that_nobody_else_sees(world, play, change):
    change(world)
    asked, _ = play([move(1), move(2)])
    assert len(asked) == 2 and not any("batch" in a for a in asked)


def test_a_file_shared_after_the_question_is_not_moved(world, play, monkeypatch):
    before = batch.agreed

    async def meanwhile(*a):
        world.rights["f-id-2"] = [OWNER, OTHER]
        await before(*a)

    monkeypatch.setattr(batch, "agreed", meanwhile)
    _, runs = play([move(1), move(2), move(3)])
    assert [i["outcome"] for i in runs[0]["batch"]["items"]] == ["done", "failed", "done"] and "Nothing was moved" in runs[1]["result"]
    assert [r.get("not_done") for r in runs] == [None, "moved_on", None]
    assert [a["fileId"] for a in changes(world)] == ["f-id-1", "f-id-3"]


def test_it_says_which_one_did_not_work(world, play, client):
    world.fails_for = {"m-id-2"}
    _, runs = play([archive(1), archive(2), archive(3)])
    assert [r["status"] for r in runs] == ["done", "error", "done"] and not any("not_done" in r for r in runs)
    saved = client.get(f"/api/conversations/{world.cid}/messages").json()[-1]["tools"]
    assert [i["outcome"] for i in saved[0]["batch"]["items"]] == ["done", "failed", "done"] and [t["id"] for t in saved] == [r["id"] for r in runs]


def test_gmail_turned_off_after_the_yes(world, play, monkeypatch):
    seen = Counter()

    def still_on(*_):
        seen["asked"] += 1
        return seen["asked"] < 3  # before the question and for the first of them

    monkeypatch.setattr(chat, "_still_on", still_on)
    _, runs = play([archive(1), archive(2), archive(3)])
    assert [i["outcome"] for i in runs[0]["batch"]["items"]] == ["done", "failed", "failed"] and len(changes(world)) == 1


def test_a_message_instead_of_an_answer_ends_all_of_them(world, play):
    (asked,), runs = play([archive(1), archive(2)], decision="skipped")
    assert [r["status"] for r in runs] == ["stopped"] * 2 and all(r["skipped"] for r in runs) and not changes(world)


def test_a_message_written_after_the_yes_ends_the_rest(world, play, monkeypatch):
    turns, prepare, call = [], chat.prepare, Apps.call

    def kept(*a):
        turns.append(prepare(*a))
        return turns[-1]

    async def then(self, app_id, tool, args, answers=None):
        result = await call(self, app_id, tool, args, answers)
        if tool == "unlabel_message":
            monkeypatch.setattr(turns[0], "pending", ["a message"], raising=False)
        return result

    monkeypatch.setattr(chat, "prepare", kept)
    monkeypatch.setattr(Apps, "call", then)
    monkeypatch.setattr(chat, "_read", lambda turn, _: turn.pending.clear() or [])
    _, runs = play([archive(1), archive(2), archive(3)])
    assert [i["outcome"] for i in runs[0]["batch"]["items"]] == ["done", "not_done", "not_done"] and len(changes(world)) == 1


def test_what_index_looked_up_never_reaches_a_model(world, play):
    play([archive(1), archive(2)], [rename(1), rename(2)])
    play([archive(3)])
    assert WORD not in repr(world.model.calls)


def test_what_was_stopped_part_way(world):
    several = {"items": [{"id": "a", "outcome": "done"}, {"id": "b"}, {"id": "c"}]}
    batch.stopped([{"id": "a", "status": "done", "batch": several}, {"id": "b", "status": "running"}])
    assert [i.get("outcome") for i in several["items"]] == ["done", None, "not_done"]


def test_a_slow_look_leaves_the_rest_for_later(world, play, monkeypatch):
    monkeypatch.setattr(batch, "LOOK_TIMEOUT", 0)
    asked, _ = play([archive(1), archive(2)])
    assert len(asked) == 2 and not any("batch" in a for a in asked)
