"""One question for several steps of the same kind, like archiving fifteen mails.

It covers exactly the calls that it lists, once. Each is listed by what Index looked up itself; one that Index can't look up, or
where more would have to be said, gets a question of its own.
"""

import asyncio
from collections.abc import Callable

from .alone import Alone, _plain
from .cards import MOVED_ON, _dated, _file, _shared, conversation, grown, unlabels

MOST = 20  # in one question; what is left gets the next one
LOOK_TIMEOUT = 15  # for all of it, because the user waits
AT_ONCE = 5


def _kind(google: str, tool: str, args: dict) -> tuple[str, str, str | None] | None:
    """What a call does, to what, and the folder that it moves it to. Only if its arguments hold nothing else."""
    if google == "gmail":
        gone = unlabels(tool, args)
        return gone and (gone[0], gone[2], None)
    if (google, tool) == ("drive", "update_file") and _plain(args.get("fileId")):
        title = args.get("title")
        if set(args) == {"fileId", "title"} and isinstance(title, str) and title.strip() and title.isprintable():
            return "rename", args["fileId"], None
        if set(args) == {"fileId", "parentId"} and _plain(args["parentId"]):
            return "move", args["fileId"], args["parentId"]
    return None


class Batch:
    def __init__(self, do: str, items: dict[int, dict], folder: str | None, newest: dict[int, tuple]) -> None:
        self.items = items  # by the place of the call in its round, as the page shows them
        self.newest = newest  # of each conversation: its newest mail and how many there are
        self.shown = {"do": do, "items": [*items.values()], **({"folder": folder} if folder else {})}
        self.head: dict = {}  # the step that asks
        self.decision = ""

    def ended(self, place: int, run: dict) -> None:
        self.items[place]["outcome"] = "done" if run["status"] == "done" else "failed" if run["status"] == "error" else "not_done"


def stopped(runs: list[dict]) -> None:
    """The reply was stopped part-way. What was running then has no outcome, because nobody knows it."""
    began = {r["id"] for r in runs if r["status"] == "running"}
    for item in (i for r in runs if "batch" in r for i in r["batch"]["items"]):
        if item["id"] not in began:
            item.setdefault("outcome", "not_done")


async def gather(alone: Alone, app_id: str, google: str, tool: str, calls: list[tuple[str | None, str, dict]], first: int, new_id: Callable[[], str]) -> Batch | None:
    """The batch that begins with the call at `first`, if there is one. `calls` are those of the round: app, tool and arguments."""
    kind = _kind(google, tool, calls[first][2])
    if not kind or alone.apps.can_always_allow(app_id, tool):
        return None
    do, _, folder_id = kind
    found: dict[int, str] = {}
    for place, (app, name, args) in enumerate(calls[first:], first):  # until something else comes, which may depend on them
        other = _kind(google, tool, args) if (app, name) == (app_id, tool) else None
        if not other or (other[0], other[2]) != (do, folder_id) or other[1] in found.values() or len(found) == MOST:
            break
        verdict = await alone.judge(app_id, tool, args)
        if verdict.free or verdict.must_ask or verdict.hint or verdict.card:
            break
        found[place] = other[1]
    if len(found) < 2:
        return None

    items: dict[int, dict] = {}
    newest: dict[int, tuple] = {}
    gate = asyncio.Semaphore(AT_ONCE)

    async def look(place: int, id: str) -> None:
        async with gate:
            if tool == "unlabel_thread":
                _, item, newest[place] = await conversation(alone, app_id, id)
            else:
                item = await (_message(alone, app_id, id) if google == "gmail" else _files(alone, do, id, calls[place][2]))
            if item:
                items[place] = {"id": new_id(), **item}

    folder = None
    try:
        async with asyncio.timeout(LOOK_TIMEOUT):
            if folder_id and not (folder := await _folder(alone, folder_id)):
                return None
            await asyncio.gather(*(look(p, id) for p, id in found.items()))
    except TimeoutError:
        pass  # those that were found in time
    if first not in items or len(items) < 2:
        return None
    return Batch(do, dict(sorted(items.items())), folder, newest)


async def _files(alone: Alone, do: str, id: str, args: dict) -> dict | None:
    """Only the user has rights to it, so nobody else sees the new title, and moving it takes nobody's access."""
    file = await _file(alone, id)
    if not file or _shared(file) or do == "move" and file["folder"]:
        return None
    return {"file": file["title"], **({"title": args["title"]} if do == "rename" else {})}


async def _folder(alone: Alone, id: str) -> str | None:
    folder = await _file(alone, id)
    return folder["title"] if folder and folder["folder"] and not _shared(folder) else None


async def still_private(alone: Alone, args: dict) -> bool:
    """Whether moving a file still changes nobody's access."""
    try:
        async with asyncio.timeout(LOOK_TIMEOUT):
            return bool(await _files(alone, "move", args["fileId"], args) and await _folder(alone, args["parentId"]))
    except TimeoutError:
        return False


async def _message(alone: Alone, app_id: str, id: str) -> dict | None:
    found = await alone.look(app_id, "get_message", {"messageId": id, "messageFormat": "MINIMAL"})
    return _dated(found) if found.get("id") == id else None


async def agreed(alone: Alone, app_id: str, batch: Batch, place: int, run: dict) -> None:
    """Marks a call of a batch that the user agreed to as running, unless it would do more by now. Then `run["not_done"]` is a key
    that the page has a sentence for."""
    run["status"] = "running"
    if batch.shown["do"] == "move" and not await still_private(alone, run["args"]):
        run.update(status="error", result=MOVED_ON, not_done="moved_on")
    if place in batch.newest:
        run.update(await grown(alone, app_id, run["args"]["threadId"], batch.newest[place]))
