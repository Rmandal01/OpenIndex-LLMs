"""What a question warns about, and that it says so when Index can't tell."""

import pytest
from mcp_types import ToolAnnotations
from test_alone import FOREIGN, do, google  # noqa: F401 - fixtures
from test_backend import FakeProvider, drive
from test_runs import SAVE_SKILL

from backend.core import computer, memory, routines, skills, warn
from backend.core.alone import READS
from backend.providers.base import ToolCall

SHARE = {"fileId": "f", "role": "reader"}
EVENT = {"summary": "Lunch", "startTime": "2027-01-04T12:00:00", "endTime": "2027-01-04T13:00:00"}
INES = [{"email": "ines@example.com"}]


def test_only_reading_has_no_warning():
    for name, tools in READS.items():
        assert all(warn.of_app(name, tool, {}) == [] and warn.of_app(None, tool, {}) == ["unknown"] for tool in tools)
    for name, tool in warn.GOOGLE:
        for args in ({}, dict.fromkeys(warn.GOOGLE[name, tool], "x"), {"new": 1}):
            assert warn.of_app(name, tool, args)
    assert warn.of_app("drive", "a_new_tool", {}) == ["unknown"]


def test_every_tool_of_indexs_own_is_decided(client):
    names = {t.name for module in (memory, skills, routines, computer) for t in module.tools(None)} - routines.CHANGES  # their question is of its own
    assert names == warn.OWN.keys() | warn.OWN_READS | {"run_command", "run_routine"}
    assert [n for n in names if not warn.own(n, {})] == [n for n in names if n in {*warn.OWN_READS, "run_command"}]
    assert warn.own("message_agent", {}) == ["unknown"]


@pytest.mark.parametrize(("name", "tool", "args", "keys"), [
    ("gmail", "send_message", {"to": ["a@example.com"], "body": "Hi"}, ["sends"]),
    ("gmail", "reply", {"messageId": "m", "body": "Hi"}, ["sends"]),
    ("gmail", "forward", {"messageId": "m", "to": ["a@example.com"]}, ["sends"]),
    ("gmail", "forward", {"messageId": "m", "later": True}, ["sends", "unknown"]),
    ("gmail", "delete_draft", {"draftId": "d"}, ["for_good"]),
    ("gmail", "delete_label", {"labelId": "l"}, ["for_good"]),
    ("gmail", "update_draft", {"draftId": "d", "body": "Hi"}, ["replaces"]),
    ("drive", "share_file", {**SHARE, "emailAddress": "a@example.com"}, ["access", "may_mail"]),
    ("drive", "share_file", {**SHARE, "chatSpaceId": "spaces/a"}, ["access"]),
    ("drive", "share_file", {**SHARE, "permissionId": "anyoneWithLink"}, ["link"]),
    ("drive", "share_file", {**SHARE, "permissionId": "anyoneWithLink", "role": "writer"}, ["link_change"]),
    ("drive", "share_file", {**SHARE, "permissionId": "anyoneWithLink", "role": "commenter"}, ["link_change"]),
    ("drive", "share_file", {"fileId": "f", "permissionId": "anyoneWithLink"}, ["link_change", "unknown"]),
    ("drive", "share_file", {"fileId": "f", "permissionId": "anyoneWithLink", "role": ["reader"]}, ["link_change", "unknown"]),
    ("drive", "share_file", {"fileId": "f", "role": {"reader": 1}, "emailAddress": "a@example.com"}, ["access", "may_mail", "unknown"]),
    ("drive", "share_file", {**SHARE, "permissionId": "someone"}, ["access", "unknown"]),
    ("drive", "share_file", {**SHARE, "role": "king", "emailAddress": "a@example.com"}, ["access", "may_mail", "unknown"]),
    ("calendar", "create_event", {**EVENT, "attendees": INES}, ["guests"]),
    ("calendar", "create_event", {**EVENT, "attendees": []}, ["unknown"]),
    ("calendar", "create_event", {**EVENT, "attendees": INES, "calendarId": "team"}, ["guests", "unknown"]),
    ("calendar", "create_event", {**EVENT, "attendees": INES, "visibility": "public"}, ["guests", "unknown"]),
    ("calendar", "update_event", {"eventId": "e", "addedAttendees": INES}, ["guests"]),
    ("calendar", "update_event", {"eventId": "e", "addedAttendees": INES, "summary": "Tea"}, ["replaces", "guests"]),
    ("calendar", "update_event", {"eventId": "e", "summary": "Tea"}, ["replaces", "unknown"]),
    ("calendar", "update_event", {"eventId": "e", "removedAttendeeEmails": ["a@example.com"]}, ["unknown"]),
    ("calendar", "respond_to_event", {"eventId": "e", "responseStatus": "accepted"}, ["answer"]),
    ("calendar", "delete_event", {"eventId": "e"}, ["unknown"]),
    (None, "send_message", {"to": ["a@example.com"]}, ["unknown"]),
])
def test_googles_tools(name, tool, args, keys):
    assert warn.of_app(name, tool, args) == keys


def test_what_the_app_says_is_only_repeated():
    for name in (None, "drive"):
        assert warn.of_app(name, "new", {}, "says_reads") == ["says_reads"]
        assert warn.of_app(name, "new", {}, "says_deletes") == ["says_deletes", "unknown"]
    for claim in ("says_reads", "says_deletes", None):  # Index knows these itself
        assert warn.of_app("gmail", "delete_draft", {"draftId": "d"}, claim) == ["for_good"]
        assert warn.of_app("gmail", "get_message", {}, claim) == []


def test_only_an_exact_claim_counts(client, google, do):  # noqa: F811
    hints = {"a": (True, None), "b": (True, False), "c": (True, True), "d": (False, True), "e": (None, None), "f": (False, False)}
    google.extra = {"web": {n: ToolAnnotations(read_only_hint=r, destructive_hint=d) for n, (r, d) in hints.items()}}
    runs = do(*[("web", n, {}) for n in hints])
    assert all(r["asked"] and r["card"]["can_always_allow"] for r in runs)  # it asks as before
    reads, deletes, unknown = ["says_reads"], ["says_deletes", "unknown"], ["unknown"]
    assert [r["card"]["warn"] for r in runs] == [reads, reads, deletes, deletes, unknown, unknown]


def test_indexs_own_tools(client):
    write = {"path": "notes/a.txt", "content": "x"}
    assert warn.own("write_file", write) == ["new_file"]
    computer._write(**write)
    assert warn.own("write_file", {**write, "path": "other/../notes/a.txt"}) == ["replaces"]  # the path that is written to
    assert warn.own("write_file", {**write, "path": "../out.txt"}) == warn.own("write_file", {"path": 5}) == ["unknown"]
    skill = SAVE_SKILL.args
    assert warn.own("save_skill", skill) == ["all_follow"]
    client.post("/api/skills", json=skill).raise_for_status()
    assert warn.own("save_skill", {**skill, "name": " tea "}) == ["all_follow", "replaces"]
    assert warn.own("save_skill", {**skill, "name": 5}) == ["all_follow", "unknown"]
    assert warn.own("remember", {"content": "x", "shared": True}) == ["all_know"]
    assert warn.own("remember", {"content": "x", "shared": "maybe"}) == ["unknown"]
    assert warn.own("forget", {"id": "m"}) == ["for_good"]


def test_the_question_carries_it_and_the_model_never_gets_it(client, google, do, monkeypatch):  # noqa: F811
    google.extra = {"drive": {"share_file": False}}
    share = do(("drive", "share_file", {"fileId": FOREIGN, "role": "reader", "emailAddress": "a@example.com"}))[0]
    assert share["card"]["warn"] == ["access", "may_mail"] and share["result"].startswith("Google may have emailed them; it isn't known.")
    link = do(("drive", "share_file", {"fileId": FOREIGN, "role": "reader", "permissionId": "anyoneWithLink"}))[0]
    assert link["card"]["warn"] == ["link"] and "emailed" not in link["result"]
    google.fails = {"share_file"}
    assert "emailed" not in do(("drive", "share_file", {"fileId": FOREIGN, "role": "reader", "emailAddress": "a@example.com"}))[0]["result"]
    google.fails = set()
    odd = do(("drive", "share_file", {"fileId": FOREIGN, "role": ["reader"], "emailAddress": "a@example.com"}))[0]
    assert odd["card"]["warn"] == ["access", "may_mail", "unknown"]  # odd arguments never break the question
    client.patch("/api/apps/web", json={"always_allow": []}).raise_for_status()
    assert do(("web", "post", {}))[0]["card"]["warn"] == ["unknown"]
    fake = FakeProvider([[ToolCall("s", "save_skill", SAVE_SKILL.args)], ["ok"], ["ok"]])
    events = drive(google.cid, "go", fake, monkeypatch)
    drive(google.cid, "and?", fake, monkeypatch)
    assert next(e["run"]["warn"] for e in events if e["type"] == "tool") == ["all_follow"]
    assert "all_follow" not in str(fake.calls) and "'access'" not in str(fake.calls)
