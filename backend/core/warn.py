"""What a question warns about: that a step can't be undone, or that others get to see something.

The page holds a sentence for each key. They follow from the app's address, the tool's name and its arguments, never from
what the model says about it. Where Index can't tell, a key says so: only steps that just read have none. What the app
says about a tool that Index doesn't know is only repeated, as the app's words.
"""

from sqlite3 import Error

from ..database.db import connect
from . import computer
from .alone import READS

UNKNOWN = "unknown"
MAIL = {"to", "cc", "bcc", "body", "htmlBody", "attachments"}
CHANGED = {"summary", "description", "location", "startTime", "endTime", "allDay", "timeZone"}
# The arguments that each rule knows. Any other one adds that Index can't tell
GOOGLE = {
    ("gmail", "send_message"): MAIL | {"subject", "draftId", "includeSignature", "replyThreadId", "replyToMessageId"},
    ("gmail", "reply"): MAIL | {"messageId", "replyAll", "includeSignature"},
    ("gmail", "forward"): MAIL - {"body"} | {"messageId", "forwardText", "includeSignature"},
    ("gmail", "delete_draft"): {"draftId"},
    ("gmail", "delete_label"): {"labelId"},
    ("gmail", "update_draft"): MAIL | {"draftId", "subject"},
    ("drive", "share_file"): {"fileId", "role", "emailAddress", "chatSpaceId", "permissionId", "expirationTime"},
    ("calendar", "create_event"): CHANGED | {"attendees", "attendeeEmails", "calendarId", "notificationLevel", "addGoogleMeetUrl"},
    ("calendar", "update_event"): CHANGED | {"eventId", "addedAttendees", "addedAttendeeEmails", "calendarId", "notificationLevel", "addGoogleMeetUrl"},
    ("calendar", "respond_to_event"): {"eventId", "responseStatus", "responseComment", "calendarId", "notificationLevel"},
}
ROLES = {"organizer", "fileOrganizer", "writer", "commenter", "reader"}
OWN = {
    "write_file": {"path", "content"},
    "save_skill": {"name", "description", "instructions"},
    "remember": {"content", "shared"},
    "forget": {"id"},
    "create_routine": {"name", "task", "schedule"},
    "delete_routine": {"id", "name"},
}
OWN_READS = {"read_file", "read_skill", "list_routines"}


def of_app(name: str | None, tool: str, args: dict, claim: str | None = None) -> list[str]:
    """For a tool of an app. `name` is which of Google's it is, by its address, or None for any other app. `claim` is what the app
    itself says, see Apps.claims."""
    if name and tool in READS[name]:
        return []
    if (name, tool) not in GOOGLE:
        return [claim, UNKNOWN] if claim == "says_deletes" else [claim or UNKNOWN]
    args = {k: v for k, v in args.items() if v is not None and v != "" and v != []}
    known = set(args) <= GOOGLE[name, tool] and args.get("calendarId", "primary") == "primary"
    keys = []
    if tool in ("send_message", "reply", "forward"):
        keys = ["sends"]
    elif tool in ("delete_draft", "delete_label"):  # Gmail's documentation: "Immediately and permanently deletes"
        keys = ["for_good"]
    elif tool == "update_draft":
        keys = ["replaces"]
    elif tool == "share_file":
        link, role = args.get("permissionId") == "anyoneWithLink", args.get("role")
        keys = ["access"] if not link else ["link"] if role == "reader" else ["link_change"]
        known = known and isinstance(role, str) and role in ROLES and (link or "permissionId" not in args)
    elif tool == "respond_to_event":
        keys = ["answer"]
    else:
        guests = any(args.get(k) for k in ("attendees", "attendeeEmails", "addedAttendees", "addedAttendeeEmails"))
        if tool == "update_event" and CHANGED & set(args):
            keys.append("replaces")
        if guests:
            keys.append("guests")
        known = known and guests  # without any in the call, the event or the calendar may still be seen by others
    return keys if known else [*keys, UNKNOWN]


def own(tool: str, args: dict) -> list[str]:
    """For one of Index's own tools."""
    if tool in OWN_READS or tool == computer.RUN_COMMAND:  # that question has a text of its own
        return []
    keys, known = [], set(args) <= OWN.get(tool, set())
    if tool in ("forget", "delete_routine"):
        keys = ["for_good"]
    elif tool == "create_routine":
        keys = ["by_itself"]
    elif tool == "remember":
        if args.get("shared") is True:
            keys = ["all_know"]
        else:
            known = False
    elif tool in ("write_file", "save_skill"):
        there = _there(tool, args)
        keys = ["all_follow"] if tool == "save_skill" else ["new_file"] if there is False else []
        keys += ["replaces"] if there else []
        known = known and there is not None
    else:
        known = False
    return keys if known else [*keys, UNKNOWN]


def _there(tool: str, args: dict) -> bool | None:
    """Whether what the tool would write exists already. None if that can't be told."""
    try:
        if tool == "write_file":
            file = computer._inside(args["path"])  # as the tool does it
            return file.exists() if file else None
        with connect() as db:
            return bool(db.execute("SELECT 1 FROM skills WHERE name = ?", (args["name"].strip(),)).fetchone())
    except (Error, OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
        return None
