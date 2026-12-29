"""What the card for one of Google's tools can say in a plain sentence.

The page holds a sentence for each key. A key is only given if its sentence covers every argument, and Index could look up
all the names in it itself. Anything else gets the general card, which shows the call as it is.
"""

import asyncio
import html
import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ..database.db import connect
from .alone import NATIVE, Alone, _plain

LOOK_TIMEOUT = 6  # for all of it, because the user waits
MAX_GUESTS = 10
INVITE = {"summary", "startTime", "endTime", "allDay", "timeZone", "location", "description", "attendees", "notificationLevel", "addGoogleMeetUrl"}
CHANGE = INVITE - {"attendees"} | {"addedAttendees"}
LEVELS = {"NOTIFICATION_LEVEL_UNSPECIFIED", "NONE", "EXTERNAL_ONLY", "ALL"}
ADDRESS = re.compile(r"[!-;=?A-~]+@[A-Za-z0-9.-]+")  # printable ASCII without spaces and <, >, @
LABELS = {"INBOX": "archive", "UNREAD": "mark_read"}
NEW_MAIL = "Nothing was done with this conversation, because a new mail came after the user was asked. Make the same call again, and they will be asked again."
NOT_CHECKED = "Nothing was done with this conversation, because Index couldn't check whether a new mail came after the user was asked."
EVENT_CHANGED = "Nothing was done with this event, because it was changed after the user was asked. Make the same call again, and they will be asked again."
EVENT_NOT_CHECKED = "Nothing was done with this event, because Index couldn't check whether it was changed after the user was asked."
NO_NAME = {"trash_file": "no_file_name", "update_file": "no_file_name",
           **dict.fromkeys(("trash_message", "trash_thread", "unlabel_message", "unlabel_thread", "update_message_labels"), "no_mail_name")}
MOVED_ON = "Nothing was moved: who can open the file or the folder may have changed after the user was asked. Make the same call again, and they will be asked again."


async def named(alone: Alone, app_id: str, name: str | None, tool: str, args: dict, card: dict) -> dict:
    """`ask`, `names` and `effects` for the card of a call that is about to be shown, or nothing. `card` is what it has so far."""
    if document := card.get("document"):
        return _card("change_document", {"file": document["title"]}, others_can_see=document["others"]) if document["title"] else {}
    look = {("drive", "trash_file"): _trash, ("drive", "update_file"): _update, ("gmail", "trash_message"): _message,
            ("gmail", "trash_thread"): _thread, ("calendar", "create_event"): _invite, ("calendar", "update_event"): _event}.get((name, tool))
    do = "trash"
    if name == "gmail" and (gone := unlabels(tool, args)):
        do, key, id = gone
        look, args = _thread if key == "threadId" else _message, {key: id}
    if not look:
        return {}
    try:
        async with asyncio.timeout(LOOK_TIMEOUT):
            found = await look(alone, app_id, args) or {}
            return {**found, "ask": found["ask"].replace("trash", do)} if found else {}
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
    ask = {("title",): "rename_file", ("parentId",): "move_file", ("parentId", "title"): "rename_and_move_file"}.get(tuple(sorted(set(args) - {"fileId"})))
    title = args.get("title", "x")
    if not ask or not isinstance(title, str) or not title.strip() or not title.isprintable() or not (file := await _file(alone, args.get("fileId"))):
        return None
    names, effects = {"file": file["title"]}, {"folder": file["folder"]}
    if "title" in args:
        names["title"], effects["others_can_see"] = title, _shared(file)
    if "parentId" in args:
        target = await _file(alone, args["parentId"])
        if not target or not target["folder"] or any(f["drive"] or f["rights"] is None for f in (file, target)):
            return None
        alone.rights = {args["fileId"]: file["rights"], args["parentId"]: target["rights"]}
        names["folder"], effects["access_may_change"] = target["title"], _shared(file) or _shared(target)
    return _card(ask, names, **effects)


async def wider(alone: Alone, args: dict, card: dict) -> bool:
    """Whether more people have rights to a file that is to be moved, or to its new folder, than when the user was asked."""
    if card.get("ask") not in ("move_file", "rename_and_move_file"):
        return False
    try:
        async with asyncio.timeout(LOOK_TIMEOUT):
            now = [await _file(alone, args[k]) for k in ("fileId", "parentId")]
    except TimeoutError:
        return True
    return not all(f and f["rights"] and f["rights"] <= alone.rights[id] for f, id in zip(now, (args["fileId"], args["parentId"]), strict=True))


# Gmail


def unlabels(tool: str, args: dict) -> tuple[str, str, str] | None:
    """What taking one of these labels away does, the argument that says from what, and its id. Only if the call holds nothing else."""
    key, labels = {"unlabel_thread": ("threadId", "labelIds"), "unlabel_message": ("messageId", "labelIds"),
                   "update_message_labels": ("messageId", "removeLabelIds")}.get(tool, ("", ""))
    gone = args.get(labels)
    if key and set(args) == {key, labels} and _plain(args[key]) and isinstance(gone, list) and len(gone) == 1 and gone[0] in ("INBOX", "UNREAD"):
        return LABELS[gone[0]], key, args[key]
    return None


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
    first, _, newest = await conversation(alone, app_id, args["threadId"])
    if not first:
        return None
    alone.newest = newest
    return _card("trash_thread", {**first, "count": newest[2]})


async def conversation(alone: Alone, app_id: str, id: str) -> tuple[dict | None, dict | None, tuple]:
    """Its first and its newest mail and how many there are: for the page, and to compare later."""
    found = await alone.look(app_id, "get_thread", {"threadId": id, "messageFormat": "MINIMAL"})
    messages = found.get("messages")
    if found.get("id") != id or not isinstance(messages, list) or not messages:
        return None, None, ()
    mails = [(_dated(m), m.get("id") if isinstance(m, dict) else None) for m in messages]
    if not all(mail and _plain(i) for mail, i in mails):
        return None, None, ()
    mail, newest = max(mails, key=lambda m: datetime.fromisoformat(m[0]["date"]))
    count = found.get("messageCount")
    count = max(len(mails), count if isinstance(count, int) else 0)
    return _mail(messages[0]), {**mail, **({"count": count} if count > 1 else {})}, (newest, mail["date"], count)


def _dated(found: object) -> dict | None:
    mail = _mail(found)
    try:
        date = datetime.fromisoformat(found["date"]) if mail else None
    except (KeyError, TypeError, ValueError):
        return None
    return {**mail, "date": date.isoformat()} if date and date.tzinfo else None


async def grown(alone: Alone, app_id: str, id: str, before: tuple) -> dict:
    """What stops a step with a conversation that the user agreed to, if it isn't as it was when they were asked, or nothing."""
    *_, now = await conversation(alone, app_id, id)
    if now == before:
        return {}
    return {"status": "error", **({"result": NEW_MAIL, "not_done": "new_mail"} if now else {"result": NOT_CHECKED, "not_done": "not_checked"})}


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


def _details(args: dict, who: str) -> dict | None:
    """The parts of an event as a call gives them. `who` is the argument with its guests. None if the user can't see all of it as guests would."""
    texts = {k: args[k] for k in ("summary", "location", "description") if k in args}
    # Guests would see marked-up text differently than the user sees it here
    if not all(isinstance(t, str) and "<" not in t and html.unescape(t) == t for t in texts.values()) or not texts.get("summary", "x").strip():
        return None
    guests = args.get(who, [])
    if not isinstance(guests, list) or len(guests) > MAX_GUESTS or not all(
        isinstance(g, dict) and set(g) == {"email"} and isinstance(g["email"], str) and ADDRESS.fullmatch(g["email"]) for g in guests
    ):
        return None
    all_day, meet, level, zone = args.get("allDay", False), args.get("addGoogleMeetUrl", False), args.get("notificationLevel", "ALL"), args.get("timeZone")
    if not isinstance(all_day, bool) or not isinstance(meet, bool) or level not in LEVELS:
        return None
    if "timeZone" in args and not (isinstance(zone, str) and re.fullmatch(r"[A-Za-z0-9_+/-]{1,60}", zone)):
        return None
    times = {name: _time(args[k], all_day) for name, k in (("start", "startTime"), ("end", "endTime")) if k in args}
    if not all(times.values()):
        return None
    if all_day and "end" in times:  # it ends before the day that is given
        times["end"] = str(date.fromisoformat(times["end"]) - timedelta(days=1))
        if times["end"] < times.get("start", ""):
            return None
    title = {"title": texts.pop("summary")} if "summary" in texts else {}
    return {"names": {**title, **times, "text": texts, **({"timezone": zone} if zone else {})}, "all_day": all_day,
            "guests": [g["email"] for g in guests], "mails": level != "NONE", "meet": meet}


async def _invite(alone: Alone, app_id: str, args: dict) -> dict | None:
    args = {**args}
    if args.pop("calendarId", "primary") != "primary" or args.pop("eventType", "DEFAULT") != "DEFAULT" or not set(args) <= INVITE:
        return None
    if not (d := _details(args, "attendees")) or not {"title", "start", "end"} <= set(d["names"]) or not (guests := d["guests"]):
        return None
    return _card("invite", {**d["names"], "all_day": d["all_day"], "guests": guests}, guests_see_it=True, guests_see_each_other=len(guests) > 1,
                 sends_mail=d["mails"], meet_link=d["meet"])


def _users_zone() -> str:
    with connect() as db:
        row = db.execute("SELECT value FROM settings WHERE key = 'timezone'").fetchone()
    zone = json.loads(row["value"]) if row else ""
    return zone if isinstance(zone, str) else ""


def _clock(edge: dict) -> tuple[str, str] | None:
    """A time from Google as the clocks show it where the event is, and that time zone. Google may give it as it is elsewhere."""
    if not (text := _time(edge.get("dateTime"), False)):
        return None
    at, zone = datetime.fromisoformat(text), edge.get("timeZone")
    if isinstance(zone, str) and zone:
        try:
            return (at.astimezone(ZoneInfo(zone)) if at.tzinfo else at).replace(tzinfo=None).isoformat(), zone
        except (KeyError, ValueError, OSError):  # this computer doesn't know it
            pass
    return (at.replace(tzinfo=None).isoformat(), f"UTC{at.isoformat()[-6:]}") if at.tzinfo else None


async def happening(alone: Alone, app_id: str, id: str) -> dict | None:
    """An event as it is now, for the page and to compare later. None if Google doesn't say all of it, such as who the guests are."""
    now = await alone.look(app_id, "get_event", {"eventId": id})
    if now.get("id") != id or now.get("recurrence") or now.get("eventType", "DEFAULT") != "DEFAULT":  # a change of a series changes all of it
        return None
    edges, people, host, rules = [now.get(k) for k in ("start", "end")], now.get("attendees") or [], now.get("organizer"), now.get("guestPermissions") or {}
    if not all(isinstance(e, dict) for e in (*edges, host, rules)) or not isinstance(people, list) or not all(isinstance(p, dict) and isinstance(p.get("email"), str) for p in people):
        return None
    guests = [_line(p["email"]) for p in people if not p.get("self")]
    if host.get("self") is not True:  # someone else's event: they get to know of a change too, and may have hidden the other guests
        if rules.get("guestsCanSeeGuests") is False or not any(p.get("self") for p in people) or not isinstance(host.get("email"), str):
            return None
        guests += [] if _line(host["email"]) in guests else [_line(host["email"])]
    if now.get("attendeesOmitted"):  # the ordinary Calendar API has this. Google's description of get_event doesn't mention it
        return None
    if "date" in edges[0]:
        start, end = (_time(e.get("date"), True) for e in edges)
        if not start or not end:
            return None
        start, end, zone = start, max(start, str(date.fromisoformat(end) - timedelta(days=1))), ""
    else:
        first, last = (_clock(e) for e in ({**edges[0]}, {"timeZone": edges[0].get("timeZone"), **edges[1]}))
        if not first or not last or first[1] != last[1]:
            return None
        start, end, zone = first[0], last[0], first[1]
    return {"title": _line(now.get("summary")), "start": start, "end": end, "zone": zone, "guests": guests}


async def _event(alone: Alone, app_id: str, args: dict) -> dict | None:
    """A change of an event: what it is now, as Google says, and what the call makes of it."""
    args = {**args}
    if args.pop("calendarId", "primary") != "primary" or not _plain(id := args.pop("eventId", None)) or not args or not set(args) <= CHANGE:
        return None
    if not (d := _details(args, "addedAttendees")) or "allDay" in args and "start" not in d["names"]:
        return None
    if not (now := await happening(alone, app_id, id)):
        return None
    alone.event = now
    new, mine = d["names"], _users_zone()
    times = [new[k] for k in ("start", "end") if "T" in new.get(k, "")]
    offsets = {datetime.fromisoformat(t).tzinfo is not None for t in times}
    if len(offsets) > 1:  # one would stand there without its zone
        return None
    own = True in offsets  # they say so themselves
    names = {k: now[k] for k in ("title", "start", "end", "guests")} | {"added": d["guests"], "new": new}
    if not mine or own or "timezone" in new or now["zone"] not in ("", mine):  # else all of it is in the user's own time zone
        names |= {"zone": now["zone"]} if now["zone"] else {}
        names |= {"new_zone": new.get("timezone", mine)} if times and not own else {}
        # Google's description of update_event, about timeZone: "Otherwise leave it unset: the server resolves the user's time zone automatically."
    everyone = {*now["guests"], *d["guests"]}
    return _card("change_event", names,
                 replaces=bool(set(args) - {"addedAttendees", "notificationLevel", "addGoogleMeetUrl"}), guests_see_it=bool(everyone), calendar_may_be_shared=not everyone,
                 guests_see_each_other=bool(d["guests"]) and len(everyone) > 1, sends_mail=bool(everyone) and d["mails"], meet_link=d["meet"])


async def changed(alone: Alone, app_id: str, id: str, before: dict) -> dict:
    """What stops a change of an event that the user agreed to, if it isn't as it was when they were asked, or nothing."""
    now = await happening(alone, app_id, id)
    if now == before:
        return {}
    return {"status": "error", **({"result": EVENT_CHANGED, "not_done": "event_changed"} if now else {"result": EVENT_NOT_CHECKED, "not_done": "event_not_checked"})}
