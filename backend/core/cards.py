"""What the card for one of Google's tools can say in a plain sentence.

The page holds a sentence for each key. A key is only given if its sentence covers every argument, and Index could look up
all the names in it itself. Anything else gets the general card, which shows the call as it is.
"""

import asyncio
import html
import re
from datetime import date, datetime, timedelta

from .alone import NATIVE, Alone, _plain

LOOK_TIMEOUT = 6  # for all of it, because the user waits
MAX_GUESTS = 10
INVITE = {"summary", "startTime", "endTime", "allDay", "timeZone", "location", "description", "attendees", "notificationLevel", "addGoogleMeetUrl"}
LEVELS = {"NOTIFICATION_LEVEL_UNSPECIFIED", "NONE", "EXTERNAL_ONLY", "ALL"}
ADDRESS = re.compile(r"[!-;=?A-~]+@[A-Za-z0-9.-]+")  # printable ASCII without spaces and <, >, @
MOVED_ON = "Nothing was moved: who can open the file or the folder may have changed after the user was asked. Make the same call again, and they will be asked again."


async def named(alone: Alone, app_id: str, name: str | None, tool: str, args: dict, card: dict) -> dict:
    """`ask`, `names` and `effects` for the card of a call that is about to be shown, or nothing. `card` is what it has so far."""
    if document := card.get("document"):
        return _card("change_document", {"file": document["title"]}, others_can_see=document["others"]) if document["title"] else {}
    look = {("drive", "trash_file"): _trash, ("drive", "update_file"): _update, ("gmail", "trash_message"): _message,
            ("gmail", "trash_thread"): _thread, ("calendar", "create_event"): _invite}.get((name, tool))
    if not look:
        return {}
    try:
        async with asyncio.timeout(LOOK_TIMEOUT):
            return await look(alone, app_id, args) or {}
    except TimeoutError:
        return {}


def _card(ask: str, names: dict, **effects: bool) -> dict:
    return {"ask": ask, "names": names, "effects": [e for e, there in effects.items() if there]}


def _line(text: object) -> str:
    return " ".join(text.split()) if isinstance(text, str) else ""


# Drive


async def _file(alone: Alone, id: object) -> dict | None:
    """A file with its title, whether it is a folder, and who has rights to it: None if that can't be read."""
    if not _plain(id):
        return None
    found = await alone.drive("get_file_metadata", id, excludeContentSnippets=True)
    if found.get("id") != id or not _line(found.get("title")):
        return None
    rights = (await alone.drive("get_file_permissions", id)).get("permissions")
    if not isinstance(rights, list) or not rights or not all(isinstance(r, dict) and r.get("type") and r.get("role") for r in rights):
        rights = None
    return {"title": _line(found["title"]), "folder": NATIVE.get(found.get("mimeType")) == "folder", "drive": bool(found.get("sharedDriveId")),
            "rights": rights and {(r["type"], r["role"], str(r.get("id")), str(r.get("emailAddress"))) for r in rights}}


def _shared(file: dict) -> bool:
    """Whether anyone else has rights, or may have."""
    return file["rights"] is None or file["drive"] or [r[:2] for r in file["rights"]] != [("user", "owner")]


async def _trash(alone: Alone, app_id: str, args: dict) -> dict | None:
    if set(args) != {"fileId"} or not (file := await _file(alone, args["fileId"])):
        return None
    return _card("trash_file", {"file": file["title"]}, folder=file["folder"], shared=_shared(file))


async def _update(alone: Alone, app_id: str, args: dict) -> dict | None:
    if set(args) == {"fileId", "title"}:
        title = args["title"]
        if not isinstance(title, str) or not title.strip() or not title.isprintable() or not (file := await _file(alone, args["fileId"])):
            return None
        return _card("rename_file", {"file": file["title"], "title": title}, folder=file["folder"], others_can_see=_shared(file))
    if set(args) == {"fileId", "parentId"}:
        file, target = await _file(alone, args["fileId"]), await _file(alone, args["parentId"])
        if not file or not target or not target["folder"] or any(f["drive"] or f["rights"] is None for f in (file, target)):
            return None
        alone.rights = {args["fileId"]: file["rights"], args["parentId"]: target["rights"]}
        return _card("move_file", {"file": file["title"], "folder": target["title"]}, folder=file["folder"], access_may_change=_shared(file) or _shared(target))
    return None


async def wider(alone: Alone, args: dict, card: dict) -> bool:
    """Whether more people have rights to a file that is to be moved, or to its new folder, than when the user was asked."""
    if card.get("ask") != "move_file":
        return False
    try:
        async with asyncio.timeout(LOOK_TIMEOUT):
            now = [await _file(alone, args[k]) for k in ("fileId", "parentId")]
    except TimeoutError:
        return True
    return not all(f and f["rights"] and f["rights"] <= alone.rights[id] for f, id in zip(now, (args["fileId"], args["parentId"]), strict=True))


# Gmail


def _mail(found: object) -> dict | None:
    """The subject and the sender's address. Anyone can choose the name that a mail shows for them."""
    sender = found.get("sender") if isinstance(found, dict) else None
    if not isinstance(sender, str):
        return None
    address = m[1] if (m := re.fullmatch(r"[^<>]*<([^<>]+)>", sender.strip())) else sender.strip()
    return {"subject": _line(found.get("subject")), "from": address} if ADDRESS.fullmatch(address) else None


async def _message(alone: Alone, app_id: str, args: dict) -> dict | None:
    if set(args) != {"messageId"} or not _plain(args["messageId"]):
        return None
    found = await alone.look(app_id, "get_message", {**args, "messageFormat": "MINIMAL"})
    mail = _mail(found) if found.get("id") == args["messageId"] else None
    return mail and _card("trash_message", mail)


async def _thread(alone: Alone, app_id: str, args: dict) -> dict | None:
    if set(args) != {"threadId"} or not _plain(args["threadId"]):
        return None
    found = await alone.look(app_id, "get_thread", {**args, "messageFormat": "MINIMAL"})
    messages = found.get("messages")
    if found.get("id") != args["threadId"] or not isinstance(messages, list) or not messages or not (mail := _mail(messages[0])):
        return None
    count = found.get("messageCount")
    return _card("trash_thread", {**mail, "count": max(len(messages), count if isinstance(count, int) else 0)})


# Calendar


def _time(text: object, all_day: bool) -> str | None:
    """A date or a time as the call gives it, if it can only be read in one way."""
    if not isinstance(text, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d(T\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)?)?", text):
        return None
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return None
    return text[:10] if all_day else text if "T" in text else None


async def _invite(alone: Alone, app_id: str, args: dict) -> dict | None:
    args = {**args}
    if args.pop("calendarId", "primary") != "primary" or args.pop("eventType", "DEFAULT") != "DEFAULT" or not set(args) <= INVITE:
        return None
    texts = {k: args[k] for k in ("summary", "location", "description") if k in args}
    # Guests would see marked-up text differently than the user sees it here
    if "summary" not in texts or not all(isinstance(t, str) and "<" not in t and html.unescape(t) == t for t in texts.values()):
        return None
    if not texts["summary"].strip():
        return None
    guests = args.get("attendees")
    if not isinstance(guests, list) or not 0 < len(guests) <= MAX_GUESTS or not all(
        isinstance(g, dict) and set(g) == {"email"} and isinstance(g["email"], str) and ADDRESS.fullmatch(g["email"]) for g in guests
    ):
        return None
    all_day, meet, level, zone = args.get("allDay", False), args.get("addGoogleMeetUrl", False), args.get("notificationLevel", "ALL"), args.get("timeZone")
    if not isinstance(all_day, bool) or not isinstance(meet, bool) or level not in LEVELS:
        return None
    if "timeZone" in args and not (isinstance(zone, str) and re.fullmatch(r"[A-Za-z0-9_+/-]{1,60}", zone)):
        return None
    start, end = (_time(args.get(k), all_day) for k in ("startTime", "endTime"))
    if not start or not end:
        return None
    if all_day:  # it ends before the day that is given
        end = str(date.fromisoformat(end) - timedelta(days=1))
        if end < start:
            return None
    names = {"title": texts.pop("summary"), "start": start, "end": end, "all_day": all_day, "guests": [g["email"] for g in guests], "text": texts}
    if zone:
        names["timezone"] = zone
    return _card("invite", names, guests_see_it=True, guests_see_each_other=len(guests) > 1, sends_mail=level != "NONE", meet_link=meet)
