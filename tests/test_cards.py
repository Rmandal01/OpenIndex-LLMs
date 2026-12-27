"""What Index says on the card for one of Google's tools, and when it says nothing."""

import asyncio
import json

import pytest
from test_alone import DOC, FOLDER, FOREIGN, OTHER, OWNER, SHEET, agent, do, google, reply, text, tool  # noqa: F401 - fixtures
from test_backend import FakeProvider, drive
from test_owner import start  # noqa: F401 - a fixture

from backend.core import cards, chat
from backend.database.db import connect
from backend.providers.base import ToolCall

TARGET = "target-folder-1"
WORD = "Zanzibarwort"


@pytest.fixture
def world(google, monkeypatch):  # noqa: F811
    """Files, mails and rights that Google's stand-in knows."""
    google.files = {FOREIGN: {"title": "Budget\n2027", "mimeType": SHEET}, TARGET: {"title": "Archive", "mimeType": FOLDER}}
    google.rights = {FOREIGN: [OWNER], TARGET: [OWNER]}
    google.mail = {"id": "message-1", "subject": f"Lunch\n{WORD}", "sender": "Ines <ines@example.com>", "snippet": "Secret snippet"}
    before = google.answer

    def answer(name, args):
        if name == "get_file_metadata":
            return {"id": args["fileId"], **google.files.get(args["fileId"], {})}
        if name == "get_file_permissions":
            return {"permissions": google.rights.get(args["fileId"])}
        if name == "get_message":
            return google.mail
        if name == "get_thread":
            return {"id": "thread-1", "messages": [google.mail, {}], "messageCount": 3}
        return before(name, args)

    monkeypatch.setattr(google, "answer", answer)
    return google


def shown(do, *call):  # noqa: F811
    """`ask`, `names` and `effects` of the card that this call got."""
    run = do(call)[-1]
    assert run["asked"] and run["google"] == call[0]
    return tuple(run["card"].get(k) for k in ("ask", "names", "effects"))


NOTHING = (None, None, None)
EVENT = {"summary": "Lunch", "startTime": "2027-01-04T12:00:00", "endTime": "2027-01-04T13:00:00", "attendees": [{"email": "ines@example.com"}]}


@pytest.mark.parametrize("act_alone", [True, False])
def test_files(client, world, do, act_alone):  # noqa: F811
    client.patch("/api/settings", json={"act_alone": act_alone}).raise_for_status()
    trash = ("drive", "trash_file", {"fileId": FOREIGN})
    rename = ("drive", "update_file", {"fileId": FOREIGN, "title": "Budget 2028"})
    move = ("drive", "update_file", {"fileId": FOREIGN, "parentId": TARGET})
    assert shown(do, *trash) == ("trash_file", {"file": "Budget 2027"}, [])
    assert world.did("get_file_metadata") == [{"fileId": FOREIGN, "excludeContentSnippets": True}]  # not what is in it
    assert shown(do, *rename) == ("rename_file", {"file": "Budget 2027", "title": "Budget 2028"}, [])
    assert shown(do, *move) == ("move_file", {"file": "Budget 2027", "folder": "Archive"}, [])
    world.rights[TARGET] = [OWNER, OTHER]
    assert shown(do, *move)[2] == ["access_may_change"]
    world.rights = {FOREIGN: [OWNER, OTHER], TARGET: [OWNER]}
    assert [shown(do, *c)[2] for c in (trash, rename, move)] == [["shared"], ["others_can_see"], ["access_may_change"]]
    world.files[FOREIGN]["mimeType"] = FOLDER
    assert [shown(do, *c)[2][0] for c in (trash, rename, move)] == ["folder"] * 3
    world.rights[FOREIGN] = None  # it can't be read
    assert [shown(do, *c) for c in (trash, rename, move)][0][2] == ["folder", "shared"] and shown(do, *move) == NOTHING
    world.rights[FOREIGN], world.files[FOREIGN]["sharedDriveId"] = [OWNER], "d"
    assert shown(do, *move) == NOTHING and shown(do, *trash)[2] == ["folder", "shared"]


def test_a_target_that_is_no_folder_or_has_no_title(world, do):  # noqa: F811
    move = ("drive", "update_file", {"fileId": FOREIGN, "parentId": TARGET})
    world.files[TARGET]["mimeType"] = DOC
    assert shown(do, *move) == NOTHING
    world.files[TARGET] = {"title": " ", "mimeType": FOLDER}
    assert shown(do, *move) == NOTHING


@pytest.mark.parametrize("call", [
    ("trash_file", {"fileId": FOREIGN, "forever": True}), ("trash_file", {"fileId": FOREIGN, "forever": None}), ("trash_file", {}), ("trash_file", {"fileId": [FOREIGN]}),
    ("trash_file", {"fileId": "unknown-file"}), ("trash_file", {"fileId": "../x"}), ("update_file", {"fileId": FOREIGN}),
    ("update_file", {"fileId": FOREIGN, "title": "x", "parentId": TARGET}), ("update_file", {"fileId": FOREIGN, "title": "x", "starred": None}),
    ("update_file", {"fileId": FOREIGN, "title": "a\nb"}), ("update_file", {"fileId": FOREIGN, "title": " "}), ("update_file", {"fileId": FOREIGN, "title": 7}),
    ("update_file", {"fileId": FOREIGN, "writersCanShare": True}), ("update_file", {"fileId": FOREIGN, "parentId": "root"}), ("copy_file", {"fileId": FOREIGN}),
])
def test_files_without_a_sentence(world, do, call):  # noqa: F811
    assert shown(do, "drive", *call) == NOTHING


def test_mail(world, do):  # noqa: F811
    message, thread = ("gmail", "trash_message", {"messageId": "message-1"}), ("gmail", "trash_thread", {"threadId": "thread-1"})
    mail = {"subject": f"Lunch {WORD}", "from": "ines@example.com"}
    assert shown(do, *message) == ("trash_message", mail, []) and shown(do, *thread) == ("trash_thread", {**mail, "count": 3}, [])
    assert {a["messageFormat"] for t in ("get_message", "get_thread") for a in world.did(t)} == {"MINIMAL"}
    for sender, address in (("ines@example.com", "ines@example.com"), ("boss@example.com <x@evil.example>", "x@evil.example"), ("Ines", None), (None, None),
                            ("a@b.example, c@d.example", None), ("<a@b.example> <c@d.example>", None)):
        world.mail["sender"] = sender
        assert (shown(do, *message)[1] or {}).get("from") == address
    world.mail.update(sender="ines@example.com", subject=None)
    assert shown(do, *message)[1]["subject"] == ""
    assert shown(do, "gmail", "trash_message", {"messageId": "message-2"}) == NOTHING  # it got another mail
    assert shown(do, "gmail", "trash_thread", {"threadId": "thread-1", "x": 1}) == NOTHING


def test_an_invitation(world, do):  # noqa: F811
    ask, names, effects = shown(do, "calendar", "create_event", EVENT)
    assert ask == "invite" and effects == ["guests_see_it", "sends_mail"]
    assert names == {"title": "Lunch", "start": EVENT["startTime"], "end": EVENT["endTime"], "all_day": False, "guests": ["ines@example.com"], "text": {}}
    more = {"location": "Café", "description": "Bring\ntea & R&D", "timeZone": "Europe/Berlin", "notificationLevel": "NONE", "addGoogleMeetUrl": True,
            "attendees": [{"email": "ines@example.com"}, {"email": "sam@example.com"}], "calendarId": "primary", "eventType": "DEFAULT"}
    _, names, effects = shown(do, "calendar", "create_event", {**EVENT, **more})
    assert names["text"] == {"location": "Café", "description": "Bring\ntea & R&D"} and names["timezone"] == "Europe/Berlin"
    assert effects == ["guests_see_it", "guests_see_each_other", "meet_link"]
    _, names, _ = shown(do, "calendar", "create_event", {**EVENT, "allDay": True, "startTime": "2027-01-04", "endTime": "2027-01-06"})
    assert (names["start"], names["end"], names["all_day"]) == ("2027-01-04", "2027-01-05", True)
    assert shown(do, "calendar", "create_event", {**EVENT, "startTime": "2027-01-04T12:00:00+02:00"})[1]["start"].endswith("+02:00")


@pytest.mark.parametrize("change", [
    {"summary": "<b>x</b>"}, {"description": "&#60;"}, {"location": "a &lt b"}, {"description": None}, {"summary": None}, {"summary": ""}, {"summary": " \n"},
    {"attendees": [{"email": "a@b.example", "optionalAttendee": True}]}, {"attendees": [{"email": f"a{i}@b.example"} for i in range(11)]},
    {"attendees": [{"email": "a b@c.example"}]}, {"attendees": [{"email": "a@b@c.example"}]}, {"attendees": [{"email": "a@b.example\n"}]}, {"attendees": ["a@b.example"]},
    {"attendees": [{"email": "аnn@b.example"}]}, {"attendeeEmails": ["x@y.example"]}, {"calendarId": "other"}, {"eventType": "FOCUS_TIME"}, {"visibility": "default"},
    {"colorId": "1"}, {"googleMeetUrl": "https://x.example"}, {"recurrenceData": ["RRULE:FREQ=DAILY"]}, {"guestPermissions": {}}, {"notificationLevel": "SOME"},
    {"addGoogleMeetUrl": "yes"}, {"allDay": "yes"}, {"timeZone": "a b"}, {"timeZone": None}, {"startTime": "tomorrow"}, {"startTime": "2027-01-04"},
    {"startTime": "2027-13-04T12:00:00"}, {"endTime": None}, {"allDay": True}, {"attachments": []}, {"useDefaultReminders": True},
])
def test_invitations_without_a_sentence(world, do, change):  # noqa: F811
    assert shown(do, "calendar", "create_event", {**EVENT, **change}) == NOTHING


def test_changing_a_document(world, do):  # noqa: F811
    run, = do(text(FOREIGN))
    assert (run["card"]["ask"], run["card"]["names"], run["card"]["effects"]) == ("change_document", {"file": "Budget 2027"}, [])
    assert run["card"]["for_reply"] and run["card"]["document"]["title"] == "Budget 2027"  # as before
    world.rights[FOREIGN] = [OWNER, OTHER]
    assert do(text(FOREIGN))[0]["card"]["effects"] == ["others_can_see"]
    world.files = {}
    assert "ask" not in do(text(FOREIGN))[0]["card"]


def test_an_app_that_only_has_the_name(world, do):  # noqa: F811
    world.extra = {"web": {"trash_file": False}}
    with connect() as db:
        db.execute("UPDATE apps SET name = 'Google Drive' WHERE id = 'web'")
    run, = do(("Google_Drive", "trash_file", {"fileId": FOREIGN, "ask": "trash_file", "google": "drive"}))
    assert run["asked"] and not {"ask", "names", "effects", "google"} & set(run["card"])


def test_index_looks_only_for_a_card_that_comes(world, do):  # noqa: F811
    looks = lambda: sum(name.startswith("get_") for name, _ in world.calls)  # noqa: E731
    trash = ("drive", "trash_file", {"fileId": FOREIGN})
    runs = do(trash, trash, decision="deny")
    assert [r["asked"] for r in runs] == [True, False] and looks() == 2  # the second was refused without a card
    with connect() as db:
        db.execute("UPDATE agents SET apps = '[]', apps_off = ?", (json.dumps([]),))
    runs = do(("drive", "copy_file", {"fileId": FOREIGN}))
    assert looks() == 2 and "app_id" not in runs[0]


def test_nothing_of_it_reaches_a_model(client, world, monkeypatch):  # noqa: F811
    bob = agent(client, "Bob")
    group = client.post("/api/conversations", json={"agent_ids": [world.agent, bob]}).json()["id"]
    trash = ToolCall("t", "gmail__trash_message", {"messageId": "message-1"})
    seen = []
    for cid in (world.cid, group):
        for content, rounds in (("go", [[trash], ["ok"]]), ("@Ada again", [[trash], ["ok"]]), ("@Bob and you", [["ok"]])):
            fake = FakeProvider(rounds)
            drive(cid, content, fake, monkeypatch)
            seen += fake.calls
    monkeypatch.setattr(chat, "only_records", {("P", "m"), ("Fake", "m")})
    for cid in (world.cid, group):
        fake = FakeProvider(["ok"])
        drive(cid, "@Bob now", fake, monkeypatch)
        seen += fake.calls
    assert "trash_message" in str(seen) and WORD not in str(seen) and "ines@example.com" not in str(seen)
    assert WORD in client.get(f"/api/conversations/{world.cid}/messages").text


def test_rights_that_grew_after_the_card(world, monkeypatch, do):  # noqa: F811
    move = ("drive", "update_file", {"fileId": FOREIGN, "parentId": TARGET})
    asked = cards.named

    def then(rights):
        async def named(*args):
            world.rights = {FOREIGN: [OWNER, OTHER], TARGET: [OWNER, OTHER]}
            card = await asked(*args)
            world.rights = {FOREIGN: [OWNER, OTHER], TARGET: rights}
            return card

        monkeypatch.setattr(cards, "named", named)
        return do(move)[0]

    for rights in ([OWNER, OTHER, {**OTHER, "emailAddress": "new@example.com"}], [OWNER, {**OTHER, "role": "writer"}], None):
        run = then(rights)
        assert run["status"] == "error" and run["result"] == cards.MOVED_ON
    assert not world.did("update_file")
    assert then([OWNER])["status"] == "done" and len(world.did("update_file")) == 1  # fewer are fine


def slow(world, monkeypatch, gate):
    from backend.core.apps import Apps
    call = Apps.call

    async def waits(self, app_id, name, *args):
        if name == "get_file_metadata":
            gate.set()
            await asyncio.sleep(60)
        return await call(self, app_id, name, *args)

    monkeypatch.setattr(Apps, "call", waits)


def test_a_look_that_takes_too_long(world, monkeypatch, do):  # noqa: F811
    monkeypatch.setattr(cards, "LOOK_TIMEOUT", 0.05)
    slow(world, monkeypatch, asyncio.Event())
    assert shown(do, "drive", "trash_file", {"fileId": FOREIGN}) == NOTHING


@pytest.mark.parametrize("how", ["stop", "write"])
def test_the_user_does_not_wait_for_a_look(client, world, monkeypatch, how):  # noqa: F811
    from test_runs import collect, go, until

    gate = asyncio.Event()
    slow(world, monkeypatch, gate)
    monkeypatch.setattr(cards, "LOOK_TIMEOUT", 0.5 if how == "write" else 30)
    fake = FakeProvider([[tool("drive", "trash_file", fileId=FOREIGN)], ["ok"]])
    monkeypatch.setattr(chat, "from_row", lambda row: fake)

    async def test(r):
        seen = []
        following = asyncio.create_task(collect(await r.stream(world.cid, "p", "m", "go"), seen))
        await until(gate.is_set)
        if how == "stop":
            async with asyncio.timeout(3):
                await r.stop(world.cid)
        else:
            assert await r.add(world.cid, "5d0c4c0e-0000-4000-8000-000000000001", "Wait")
        await following
        assert not any(e["type"] == "tool" and e["run"]["status"] == "waiting" for e in seen)
        await r.apps.close_all()

    go(test)
    step = next(t for m in client.get(f"/api/conversations/{world.cid}/messages").json() for t in m["tools"])
    assert step["status"] == "stopped" and not world.did("trash_file") and step.get("skipped", False) is (how == "write")
