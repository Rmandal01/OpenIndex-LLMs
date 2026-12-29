"""What an agent may do in Google's apps without asking the user, if they let agents work on their own.

Free is only what stays visible to the user alone and sends nothing out of Google. Tools, arguments and kinds of requests
are all lists of what is known to be free, so anything new asks. What an agent created counts only by Index's own record of
the app's answer, never by what a model says.
"""

import asyncio
import json
import re
import unicodedata
from dataclasses import dataclass, field

from .. import limits
from ..database.db import connect
from .apps import GOOGLE_URLS, Apps

LOOK_TIMEOUT = 20
NAMES = {url: name for name, url in GOOGLE_URLS.items()}
READS = {
    "calendar": {"list_events", "get_event", "list_calendars", "suggest_time", "search_events"},
    "docs": {"read_doc"},
    "sheets": {"get_values", "get_spreadsheet"},
    "slides": {"read_presentation", "read_slide_page", "read_slide_page_thumbnail"},
    "drive": {"download_file_content", "get_file_metadata", "get_file_permissions", "get_shared_drive_metadata",
              "list_file_revisions", "list_recent_files", "read_file_content", "search_files"},
    "gmail": {"list_drafts", "get_draft", "get_thread", "get_message", "search_threads", "list_labels", "list_filters"},
}
NATIVE = {f"application/vnd.google-apps.{kind}": kind for kind in ("document", "spreadsheet", "presentation", "folder")}
FILE = {"title", "contentMimeType", "textContent", "disableConversionToGoogleType", "parentId"}
MY_DRIVE = "root"  # Drive's name for the folder where a new file goes anyway
CONTENT = {"base64Content", "content", "mimeType"}  # other ways to say what is in a new file
EVENT = {"summary", "description", "location", "startTime", "endTime", "allDay", "timeZone", "availability", "colorId", "calendarId",
         "visibility", "overrideReminders", "useDefaultReminders", "notificationLevel", "addGoogleMeetUrl"}
DRAFT = {"to", "cc", "subject", "body"}  # no HTML, which can load an address when the user opens the draft
LABELS = {"label_message": {"messageId", "labelIds"}, "unlabel_message": {"messageId", "labelIds"},
          "label_thread": {"threadId", "labelIds"}, "unlabel_thread": {"threadId", "labelIds"},
          "update_message_labels": {"messageId", "addLabelIds", "removeLabelIds"}}
SENDS = {("gmail", t) for t in ("send_message", "send_draft", "reply", "forward")}  # mail, only while the user is there
CREATES = {("drive", "create_file"), ("calendar", "create_event"), ("gmail", "create_draft")}

# Changes in a document. No images, videos, rich links or linked charts: Google fetches those, and an address can carry data
# out. No people or comments, which can tell others. In a sheet, only the layout, sorting, filters and charts, see _sheet: cells have tools of
# their own.
REQUESTS = {
    "update_doc": set(
        "replaceAllText insertText updateTextStyle createParagraphBullets deleteParagraphBullets updateParagraphStyle "
        "deleteContentRange insertTable insertTableRow insertTableColumn deleteTableRow deleteTableColumn insertPageBreak "
        "insertSectionBreak updateTableColumnProperties updateTableCellStyle updateTableRowStyle pinTableHeaderRows "
        "mergeTableCells unmergeTableCells updateDocumentStyle createHeader createFooter createFootnote insertDate".split()
    ),
    "update_presentation": set(
        "createSlide createShape createTable createLine insertText deleteText replaceAllText insertTableRows insertTableColumns "
        "deleteTableRow deleteTableColumn deleteObject duplicateObject updateSlidesPosition updatePageElementTransform "
        "updateTextStyle updateParagraphStyle createParagraphBullets deleteParagraphBullets updateShapeProperties "
        "updateLineProperties updateTableCellProperties updateTableBorderProperties updateTableColumnProperties "
        "updateTableRowProperties mergeTableCells unmergeTableCells".split()
    ),
    "update_spreadsheet": set(
        "addSheet updateSheetProperties repeatCell mergeCells unmergeCells updateBorders autoResizeDimensions "
        "updateDimensionProperties insertDimension appendDimension addBanding "
        "sortRange setBasicFilter clearBasicFilter addChart".split()
    ),
}
# All that a chart drawn from cells of the same document consists of, at any depth. No links, no data from elsewhere
CHART = set(
    "spec position title altText subtitle titleTextFormat subtitleTextFormat titleTextPosition subtitleTextPosition horizontalAlignment "
    "fontName fontFamily fontSize bold italic strikethrough underline maximized hiddenDimensionStrategy backgroundColorStyle "
    "foregroundColorStyle colorStyle rgbColor themeColor red green blue alpha basicChart pieChart histogramChart chartType "
    "legendPosition axis format viewWindowOptions viewWindowMin viewWindowMax viewWindowMode domains domain series reversed "
    "targetAxis type lineStyle width dataLabel placement textFormat headerCount threeDimensional interpolateNulls stackedType "
    "lineSmoothing compareMode totalDataLabel pieHole data sourceRange sources sheetId startRowIndex endRowIndex startColumnIndex "
    "endColumnIndex aggregateType showItemDividers bucketSize outlierPercentile overlayPosition anchorCell rowIndex columnIndex "
    "offsetXPixels offsetYPixels widthPixels heightPixels newSheet".split()
)
RANGE = {"sheetId", "startRowIndex", "endRowIndex", "startColumnIndex", "endColumnIndex"}
CHANGES = {  # the tools that change a document: where its id is, and the other arguments
    ("docs", "update_doc"): ("documentId", {"requests", "writeControl"}),
    ("slides", "update_presentation"): ("presentationId", {"requests", "writeControl"}),
    ("sheets", "update_spreadsheet"): ("spreadsheetId", {"requests", "writeControl"}),
    ("sheets", "update_values"): ("spreadsheetId", {"range", "values"}),
    ("sheets", "append_values"): ("spreadsheetId", {"range", "values"}),
    ("sheets", "update_formulas"): ("spreadsheetId", {"range", "formulas"}),
    ("sheets", "insert_dimension"): ("spreadsheetId", {"sheetId", "dimension", "startIndex", "endIndex", "inheritFromBefore"}),
    ("sheets", "batch_clear_values"): ("spreadsheetId", {"ranges"}),
}
# In a chat with one agent, no reply names it. In a group, a reply without a name is by an agent that was deleted
OWN_REPLY = ("(m.agent_id = ? OR m.agent_id IS NULL "
             "AND NOT EXISTS (SELECT 1 FROM conversation_agents c WHERE c.conversation_id = m.conversation_id))")
# Their answers hold only what the agent sent, ids, links and counts, so nothing that others may have written. Updates of events and
# drafts aren't here: they answer with all of it, as it is by now
OWN_WORDS = CREATES | CHANGES.keys() | {("gmail", "create_label")}
FUNCTIONS = set(
    "SUM AVERAGE MIN MAX COUNT COUNTA COUNTIF COUNTIFS SUMIF SUMIFS AVERAGEIF AVERAGEIFS IF IFS IFERROR AND OR NOT ROUND "
    "ROUNDUP ROUNDDOWN ABS MOD PRODUCT SUMPRODUCT MEDIAN TODAY DATE YEAR MONTH DAY DAYS CONCATENATE VLOOKUP XLOOKUP INDEX MATCH".split()
)
CREATE_EMPTY = (
    "Nothing was created yet. To do it without asking the user, create the file empty, with only a title and the contentMimeType "
    "application/vnd.google-apps.document, application/vnd.google-apps.spreadsheet or application/vnd.google-apps.presentation. "
    "Then write and format its content with the tools of Google Docs, Sheets or Slides. If you don't have them, load them "
    "with connect_app first. If the file must be made the way you tried, make the same call again, and the user will be asked."
)
EDIT_WITH = {"document": "Google Docs", "spreadsheet": "Google Sheets", "presentation": "Google Slides"}
CREATED = "To change this file later, use the tools of {0}, and don't create it again. If you don't have them, load {0} with connect_app.\n\n"
MAY_HAVE_MAILED = "Google may have emailed them; it isn't known.\n\n"
HAS_READ = "{} is on “Always allow”, but this chat has read from your Google account{}, so it asks once per reply."


def on() -> bool:
    if limits.current.limited:
        return False
    with connect() as db:
        row = db.execute("SELECT value FROM settings WHERE key = 'act_alone'").fetchone()
    return json.loads(row["value"]) is True if row else True


def saw(conversation_id: str, private: bool, outside: bool) -> None:
    """Marks a chat for good, because what an agent has seen stays in what it writes."""
    with connect() as db:
        db.execute(
            "UPDATE conversations SET saw_private = max(saw_private, ?), saw_outside = max(saw_outside, ?) WHERE id = ?",
            (private, outside, conversation_id),
        )


def marks(conversation_id: str) -> tuple[bool, bool]:
    """Whether the chat has seen the user's data in Google's apps, and anything that others may have written."""
    with connect() as db:
        row = db.execute("SELECT saw_private, saw_outside FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return (bool(row[0]), bool(row[1])) if row else (True, True)


def remembers(agent_id: str, conversation_id: str) -> None:
    """The agent saved something in this chat. Only for older versions of Index: this one reads the marks of the memories."""
    with connect() as db:
        db.execute(
            "UPDATE agents SET saw_private = max(agents.saw_private, c.saw_private), saw_outside = max(agents.saw_outside, c.saw_outside) "
            "FROM conversations c WHERE agents.id = ? AND c.id = ?", (agent_id, conversation_id),
        )


def _plain(id: object) -> bool:
    return isinstance(id, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{5,200}", id))


def _simple_formula(text: str) -> bool:
    """Whether it only calls functions on the list. Others can fetch an address."""
    text = re.sub(r'"(?:[^"]|"")*"|\'(?:[^\']|\'\')*\'', "0", text)
    if not text.isascii() or not text.startswith("="):
        return False
    for bracket in re.finditer(r"\(", text):
        before = text[: bracket.start()].rstrip()
        name = re.search(r"[A-Za-z0-9_.]+$", before)
        if name[0].upper() not in FUNCTIONS if name else before[-1] not in "=+-*/^&<>,;(":
            return False
    return True


def _just_a_value(cell: object) -> bool:
    if not isinstance(cell, str):
        return cell is None or isinstance(cell, (int, float))
    # Characters that nobody sees, or that only look like a "=", could still make it a formula
    text = "".join(c for c in unicodedata.normalize("NFKC", cell) if unicodedata.category(c) != "Cf").strip()
    return not text.startswith(("=", "+")) and not (text.startswith("-") and "(" in text)


def _rows(rows: object, good) -> bool:
    return isinstance(rows, list) and all(isinstance(r, list) and all(good(c) for c in r) for r in rows)


def _with(part: object, *keys: str) -> bool:
    return isinstance(part, dict) and set(part) <= set(keys)


def _known(part: object, depth: int = 20) -> bool:
    if isinstance(part, (dict, list)):
        inner = part.values() if isinstance(part, dict) else part
        return depth > 0 and (isinstance(part, list) or set(part) <= CHART) and all(_known(p, depth - 1) for p in inner)
    return part is None or isinstance(part, (str, int, float))


def _sheet(kind: str, what: object) -> bool:
    """Whether sorting, a filter or a chart uses only cells of this document. What isn't known here is asked about."""
    def cells(range: object) -> bool:
        return _with(range, *RANGE) and all(isinstance(v, int) for v in range.values())

    def sorts(specs: object) -> bool:
        return isinstance(specs, list) and all(
            _with(s, "dimensionIndex", "sortOrder") and isinstance(s.get("dimensionIndex"), int) and s.get("sortOrder", "ASCENDING") in ("ASCENDING", "DESCENDING")
            for s in specs)

    def hides(criteria: object) -> bool:  # no conditions: one can hold a formula
        return _with(criteria, "hiddenValues") and isinstance(v := criteria.get("hiddenValues", []), list) and all(isinstance(t, str) for t in v)

    if kind == "sortRange":
        return _with(what, "range", "sortSpecs") and cells(what.get("range")) and sorts(what.get("sortSpecs"))
    if kind == "clearBasicFilter":
        return _with(what, "sheetId") and isinstance(what.get("sheetId"), int)
    if kind == "addChart":
        return _with(what, "chart") and _with(what.get("chart"), "spec", "position") and _known(what["chart"])
    if kind != "setBasicFilter":
        return True
    if not _with(what, "filter") or not _with(f := what.get("filter"), "range", "sortSpecs", "criteria", "filterSpecs"):
        return False
    old, new = f.get("criteria", {}), f.get("filterSpecs", [])
    return (
        cells(f.get("range")) and sorts(f.get("sortSpecs", []))
        and isinstance(old, dict) and all(str(k).isdecimal() and hides(c) for k, c in old.items())
        and isinstance(new, list) and all(_with(s, "columnIndex", "filterCriteria") and isinstance(s.get("columnIndex"), int) and hides(s.get("filterCriteria")) for s in new)
    )


def _ordinary(tool: str, args: dict) -> bool:
    """Whether a change stays in the document. Its arguments are known by name."""
    if tool in REQUESTS:
        asked = args.get("requests")
        if not isinstance(asked, list) or not all(isinstance(r, dict) and len(r) == 1 and set(r) <= REQUESTS[tool] for r in asked):
            return False
        cells = [r["repeatCell"] for r in asked if "repeatCell" in r]
        if tool == "update_spreadsheet" and not all(_sheet(kind, what) for r in asked for kind, what in r.items()):
            return False
        return all(isinstance(c, dict) and isinstance(c.get("cell"), dict) and set(c["cell"]) <= {"userEnteredFormat"} for c in cells)
    if tool == "update_formulas":
        return _rows(args.get("formulas"), lambda c: c is None or isinstance(c, str) and _simple_formula(c.strip()))
    return tool not in ("update_values", "append_values") or _rows(args.get("values"), _just_a_value)


@dataclass
class Verdict:
    free: bool = False
    must_ask: bool = False  # whatever is on "Always allow", and without Auto review
    card: dict = field(default_factory=dict)  # more for the page to show
    covers: str = ""  # what a yes counts for until the reply ends: a document, or another app
    hint: str = ""  # for the model, instead of asking


class Alone:
    """What one reply may do without asking."""

    def __init__(self, conversation_id: str, agent_id: str | None, apps: Apps, runs: list[dict]) -> None:
        self.conversation_id, self.agent_id, self.apps, self.runs = conversation_id, agent_id, apps, runs
        self.agreed: set[str] = set()  # by the user, for this reply
        self.checked: dict[str, bool] = {}  # whether only the user can see a file
        self.hinted = False
        self.rights: dict[str, set] = {}  # what the last card for moving a file was based on
        self.newest: tuple = ()  # and the last card for a conversation
        self.event: dict = {}  # and for an event
        with connect() as db:
            row = db.execute("SELECT max(saw_private), max(saw_outside) FROM memories WHERE agent_id = ?", (agent_id,)).fetchone()
        if any(row):  # what it remembers is part of every chat it is in
            saw(conversation_id, *row)

    async def judge(self, app_id: str, tool: str, args: dict) -> Verdict:
        if not on():
            return Verdict()
        name = NAMES.get(self.apps.url(app_id))
        if not name:
            if not marks(self.conversation_id)[0]:
                return Verdict()
            if not self.apps.allowed(app_id, tool):
                return Verdict(must_ask=True)
            if app_id in self.agreed:
                return Verdict()
            with connect() as db:  # files can only be attached after this
                files = db.execute("SELECT 1 FROM settings WHERE key = 'files_notice' AND value = 'true'").fetchone()
            return Verdict(must_ask=True, card={"why": HAS_READ.format(tool, " or a file you attached" if files else "")}, covers=app_id)
        if tool in READS[name]:
            return Verdict(self.apps.only_reads(app_id, tool))
        args = {k: v for k, v in args.items() if v is not None and v != "" and v != []}
        if (name, tool) in CHANGES:
            return await self._change(name, tool, args)
        if tool == "create_file" and name == "drive":
            return await self._new_file(args)
        if name == "calendar":
            return Verdict(await self._event(app_id, tool, args))
        if name == "gmail":
            return Verdict(self._mail(tool, args))
        return Verdict()

    def only_the_user(self) -> bool:
        """Whether Auto review may not decide what Index's own tools ask for: memories, routines and messages take what this
        chat has seen into others."""
        return on() and any(marks(self.conversation_id))

    def may_share(self, args: dict, by_user: bool) -> bool:
        """Whether it may save a memory for every agent without asking. `by_user` is whether they began the turn."""
        return args.get("shared") is True and by_user and on() and not any(marks(self.conversation_id))

    def agree(self, verdict: Verdict) -> None:
        if verdict.covers:
            self.agreed.add(verdict.covers)

    def done(self, run: dict, app_id: str, data: dict | None, failed: bool = False) -> str:
        """Marks the chat, and keeps what a call created if it worked. `run` is saved with the reply. Returns what the agent
        should know about it, for the start of the result: later replies only get that part."""
        name, tool = NAMES.get(self.apps.url(app_id)), run["tool"]
        args = run["args"]
        own = (run.get("alone") and (name, tool) in OWN_WORDS and not args.get("replyToMessageId")  # a reply holds the other's words
               and args.get(CHANGES.get((name, tool), [""])[0]) not in self.agreed)
        saw(self.conversation_id, private=bool(name), outside=not own)
        if (name, tool) in CREATES and data and _plain(data.get("id")):
            kind = NATIVE.get(data.get("mimeType"), "file") if name == "drive" else {"calendar": "event", "gmail": "draft"}[name]
            run["made"] = {"id": data["id"], "kind": kind}
            if kind in EDIT_WITH and on():
                return CREATED.format(EDIT_WITH[kind])
        if (name, tool) == ("drive", "share_file") and args.get("emailAddress") and not failed:
            return MAY_HAVE_MAILED
        return ""

    # What was created in this chat

    def _made(self, id: object) -> str | None:
        """'now' if this reply created it, on its own and so for the user alone, 'before' if this chat did, or None."""
        if not _plain(id):
            return None
        now = [r for r in self.runs if r.get("made", {}).get("id") == id]
        if now:
            return "now" if now[0].get("alone") else "before"
        with connect() as db:
            saved = db.execute(
                f"SELECT tools FROM messages m WHERE conversation_id = ? AND {OWN_REPLY} AND instr(tools, ?)",
                (self.conversation_id, self.agent_id, id),
            ).fetchall()
        return "before" if any(r.get("made", {}).get("id") == id for m in saved for r in json.loads(m["tools"])) else None

    async def look(self, app_id: str, tool: str, args: dict) -> dict:
        """Index's own look at something. Empty if it didn't work."""
        kept: list[dict] = []
        try:
            async with asyncio.timeout(LOOK_TIMEOUT):
                await self.apps.call(app_id, tool, args, kept)
        except TimeoutError:
            pass
        return kept[0] if kept else {}

    async def drive(self, tool: str, file_id: str, **more: bool) -> dict:
        """Asks Drive. It has to be connected, but not turned on for this agent."""
        with connect() as db:
            row = db.execute("SELECT id FROM apps WHERE url = ? ORDER BY created_at", (GOOGLE_URLS["drive"],)).fetchone()
        if not row or row["id"] in self.apps.challenges or await self.apps.google_covers(GOOGLE_URLS["drive"]):
            return {}
        return await self.look(row["id"], tool, {"fileId": file_id, **more})

    async def _private(self, file_id: str) -> bool:
        if file_id not in self.checked:
            found = (await self.drive("get_file_permissions", file_id)).get("permissions")
            self.checked[file_id] = isinstance(found, list) and [(p.get("type"), p.get("role")) for p in found] == [("user", "owner")]
        return self.checked[file_id]

    async def _own(self, file_id: object) -> bool:
        made = self._made(file_id)
        return made == "now" or made == "before" and await self._private(file_id)

    # The tools

    async def _change(self, name: str, tool: str, args: dict) -> Verdict:
        key, others = CHANGES[name, tool]
        id = args.get(key)
        if not _plain(id) or not set(args) <= {key, *others} or not _ordinary(tool, args):
            return Verdict()
        if id in self.agreed or await self._own(id):
            return Verdict(True)
        title = (await self.drive("get_file_metadata", id)).get("title")
        title = " ".join(title.split())[:200] if isinstance(title, str) else ""
        return Verdict(card={"for_reply": True, "document": {"title": title, "others": not await self._private(id)}}, covers=id)

    async def _new_file(self, args: dict) -> Verdict:
        if not set(args) <= FILE | CONTENT or args.get("parentId", MY_DRIVE) != MY_DRIVE and not await self._own(args["parentId"]):
            return Verdict()
        kind = args.get("contentMimeType")
        if set(args) <= {"title", "mimeType", "contentMimeType", "parentId"} and args.get("mimeType") in NATIVE and kind in (None, args["mimeType"]):
            return Verdict(True)
        if set(args) <= FILE and (kind == "text/plain" or kind in NATIVE and "textContent" not in args):
            return Verdict(True)
        if self.hinted:
            return Verdict()
        self.hinted = True
        return Verdict(hint=CREATE_EMPTY)

    async def _event(self, app_id: str, tool: str, args: dict) -> bool:
        if args.get("calendarId", "primary") != "primary" or args.get("visibility", "default") not in ("default", "private"):
            return False
        if tool == "create_event":
            return set(args) <= EVENT | {"recurrenceData"}
        if tool != "update_event" or not set(args) <= EVENT | {"eventId"}:
            return False
        made = self._made(args.get("eventId"))
        if made != "before":
            return made == "now"
        event = await self.look(app_id, "get_event", {"eventId": args["eventId"]})  # the user may have invited someone since
        return event.get("id") == args["eventId"] and not event.get("attendees")

    def _mail(self, tool: str, args: dict) -> bool:
        if tool == "create_draft":
            return set(args) <= DRAFT | {"replyToMessageId", "includeSignature"}
        if tool == "update_draft":
            return set(args) <= DRAFT | {"draftId"} and bool(self._made(args.get("draftId")))
        if tool == "create_label":
            return set(args) <= {"displayName", "colorPreset", "autoCreateParentLabels", "labelListVisibility", "messageListVisibility"}
        if tool in LABELS and set(args) <= LABELS[tool]:  # not Gmail's own, which can hide a message, except two
            labels = [args[k] for k in args if k.endswith("abelIds")]
            return all(isinstance(ids, list) and all(
                isinstance(i, str) and re.fullmatch(r"Label_[A-Za-z0-9_-]+|STARRED|IMPORTANT", i) for i in ids) for ids in labels)
        return False
