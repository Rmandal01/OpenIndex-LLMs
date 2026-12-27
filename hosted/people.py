"""The people the owner has invited. Each has an Index of their own: a sandbox, keys and backups that nobody else's uses.

Run it on your own computer:

    python people.py add NAME       makes an Index for them and shows their password, once
    python people.py list
    python people.py reset NAME     a new password; their sessions end, their data stays
    python people.py google NAME on, or off: whether they can connect Google's apps, which they can't at first
    python people.py remove NAME    deletes their Index with everything in it

Vercel's command line gives it access for a few hours, without a key in a file or in the shell's history. In hosted/, linked
to the project with `vercel link`:

    vercel env run -- uv run python people.py ...

Once, before the first time: `vercel storage connect NAME_OF_THE_STORE --environment development`. It adds only the store's
id, which isn't secret, to the project's development settings. Never copy BLOB_READ_WRITE_TOKEN from production for this.

In the store, `people/<id>/<time>-<random>` holds a name, a password hash and a kind. The latest counts, and none is ever changed,
because Vercel may answer with the old content for a minute. `people/<id>/removed` ends their sessions, and stays until
everything else is gone, so `remove` can be run again if it was interrupted.
"""

import asyncio
import base64
import json
import logging
import re
import secrets
import sys
import time
import unicodedata
from dataclasses import dataclass, field

from cloud import Cloud, Stored, owners_computer

log = logging.getLogger("gateway")

MOST = 10
FRESH = 30  # seconds an instance of the gateway trusts what it read; a removed person's sessions end within them
LEAVING = 10 * 60  # how long the gateway tries to disconnect a removed person's apps
KIND = "friend"  # the only one so far. Anyone of another or no kind can't sign in, because nothing says what they may do
CONNECTIONS = "https://myaccount.google.com/connections"
HASH = re.compile(r"scrypt:[A-Za-z0-9+/]{22}==:[A-Za-z0-9+/]{86}==")


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    password_hash: str = field(repr=False)


def _random(size: int) -> str:
    return base64.b64encode(secrets.token_bytes(size)).decode()


NOBODY = Person("nobody", "", f"scrypt:{_random(16)}:{_random(64)}")  # no password matches it


def key(name: str) -> str:
    """What makes two names the same: not their case, and not their spaces."""
    return "".join(unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", name).casefold()).split())


@dataclass(frozen=True)
class There:
    people: dict[str, Person | None]  # by id; None if the record can't be read
    leaving: list[str]  # removed a moment ago, with apps that are still connected


class People:
    def __init__(self, cloud: Cloud):
        self.cloud = cloud
        self._records: dict[str, Person] = {}  # by the name in the store
        self._there: tuple[float, There] | None = None
        self._looking = asyncio.Lock()

    async def look(self) -> There:
        """Reads who there is now."""
        began = time.monotonic()
        stored: dict[str, dict[str, Stored]] = {}
        for s in await self.cloud.names("people/"):
            if found := re.fullmatch(r"people/([0-9a-f]{16})/(.+)", s.name):
                stored.setdefault(found[1], {})[found[2]] = s
        here = {id: max(names) for id, names in stored.items() if "removed" not in names}
        if len(here) > MOST:  # `add` doesn't let it come to this
            log.error("There are %d people, so only %d are let in", len(here), MOST)
            here = dict(sorted(here.items())[:MOST])
        people = dict(zip(here, await asyncio.gather(*(self._record(id, name) for id, name in here.items())), strict=True))
        there = There(people, [
            id for id, names in stored.items()
            if "removed" in names and "disconnected" not in names and names["removed"].at > time.time() - LEAVING
        ])
        self._there = began, there
        return there

    async def _record(self, id: str, name: str) -> Person | None:
        path = f"people/{id}/{name}"
        if path not in self._records:
            try:
                record = json.loads(await self.cloud.read(path))
                if record["kind"] != KIND or not isinstance(record["name"], str) or not HASH.fullmatch(record["password_hash"]):
                    raise ValueError
                self._records[path] = Person(id, record["name"], record["password_hash"])
            except Exception as e:  # noqa: BLE001 - one bad record must not lock the others out. An older one never counts
                log.error("The record of %s can't be read: %s", id, type(e).__name__)
                return None
        return self._records[path]

    async def get(self, id: str) -> Person | None:
        """Whoever has this id. Raises if that can't be read."""
        async with self._looking:
            known = self._there and time.monotonic() - self._there[0] < FRESH
            there = self._there[1] if known else await self.look()
        if id in there.people and there.people[id] is None:
            raise RuntimeError("the record can't be read")
        return there.people.get(id)

    async def named(self, account: str) -> Person | None:
        """Whoever has this name, as `key` gives it. Always reads again, so a new password works right away."""
        return next((p for p in (await self.look()).people.values() if p and key(p.name) == account), None)

    async def note_disconnected(self, id: str) -> None:
        await self.cloud.add(f"people/{id}/disconnected", b"-")


# The owner's script


def _new_password() -> tuple[str, str]:
    from auth import hashed

    password = secrets.token_urlsafe(18)  # always made here: the limits on guessing count on it
    return password, hashed(password)


async def _save(cloud: Cloud, id: str, name: str, password_hash: str, after: str = "") -> str:
    at = max(int(time.time() * 1000), int(after.partition("-")[0] or 0) + 1)  # also if this computer's clock is behind
    path = f"people/{id}/{at:015d}-{secrets.token_hex(4)}"
    if not await cloud.add(path, json.dumps({"kind": KIND, "name": name, "password_hash": password_hash}).encode()):
        sys.exit("Saving failed. Try again.")
    return path


async def everyone(cloud: Cloud) -> dict[str, tuple[str, bool]]:
    """Name and whether they are being removed, by id."""
    found: dict[str, tuple[str, bool]] = {}
    for id in sorted({s.name.split("/")[1] for s in await cloud.names("people/")}):
        names = [s.name.rpartition("/")[2] for s in await cloud.names(f"people/{id}/")]
        records = [n for n in names if n[0].isdigit()]
        person = await People(cloud)._record(id, max(records)) if records else None
        found[id] = person.name if person else "", "removed" in names
    return found


async def _find(cloud: Cloud, name: str) -> tuple[str, str, bool]:
    for id, (known, leaving) in (await everyone(cloud)).items():
        if name == id or key(name) and key(known) == key(name):
            return id, known or id, leaving
    sys.exit(f"There is nobody called {name}. `python people.py list` shows everyone.")


async def add(cloud: Cloud, name: str) -> None:
    from provision import prepare

    name = " ".join(name.split())
    if not key(name) or not name.isprintable() or len(name) > 40:
        sys.exit("Use a name of 1 to 40 letters, digits or signs.")
    known = await everyone(cloud)
    if any(key(other) == key(name) for other, _ in known.values()):
        sys.exit(f"There is already someone called {name}. Case and spaces make no difference.")
    if len(known) >= MOST:
        sys.exit(f"There are already {MOST} people, which is the most there can be.")
    id = secrets.token_hex(8)
    theirs = cloud.person(id)
    try:
        await prepare(theirs)
        password, password_hash = _new_password()
        await _save(cloud, id, name, password_hash)
    except BaseException:
        print("It didn't work. Deleting what was made.", file=sys.stderr)
        await theirs.destroy()
        raise
    print(f"{name} can sign in now.\n\n  Name:     {name}\n  Password: {password}\n\nThe password isn't shown again.")


async def show(cloud: Cloud) -> None:
    known = await everyone(cloud)
    for id, (name, leaving) in known.items():
        theirs = {s.name for s in await cloud.person(id).names("")}
        notes = [note for note, true in (
            ("not completely removed: run remove again", leaving),
            ("Google", "google" in theirs and "google-off" not in theirs), ("Google is being turned off", "google-off" in theirs),
            ("NO BACKUP: their data is too large to store one", "no-backup" in theirs),
        ) if true]
        print("  ".join([name or "(the record can not be read)", id, *notes]))
    print(f"{len(known)} of at most {MOST} people")


async def reset(cloud: Cloud, name: str) -> None:
    id, name, leaving = await _find(cloud, name)
    if leaving:
        sys.exit(f"{name} is being removed.")
    earlier = [s.name for s in await cloud.names(f"people/{id}/")]
    if name == id:
        sys.exit("Their record can't be read, so their name isn't known. Try again, or remove them.")
    password, password_hash = _new_password()
    await _save(cloud, id, name, password_hash, after=max(earlier).rpartition("/")[2])
    await cloud.remove(earlier)
    print(f"The new password of {name}, which isn't shown again: {password}\nIt works everywhere within {FRESH} seconds, and then "
          "every device they were signed in on is signed out.")


async def google(cloud: Cloud, name: str, wanted: str) -> None:
    id, name, leaving = await _find(cloud, name)
    if leaving:
        sys.exit(f"{name} is being removed.")
    theirs = cloud.person(id)
    if wanted == "on":
        if any(s.name == "google-off" for s in await theirs.names("google")):
            sys.exit("It is still being turned off. Try again in a few minutes.")
        await theirs.add("google", b"-")
        print(f"{name} can connect Google's apps from the next start of their Index, which is after 10 minutes without use.")
        return
    await theirs.remove(["access-left"])
    await theirs.add("google-off", b"-")
    print("Ending their sign-in at Google, which can take a few minutes")
    for _ in range(30):  # the gateway does it at its next check, because only it has the keys to their Index
        await asyncio.sleep(10)
        if not await theirs.names("google"):
            print(f"{name} can't use Google's apps any more.")
            if await theirs.names("access-left"):
                print("Google didn't confirm the end of the sign-in.")
            print(f"To be sure, {name} should also remove Index at {CONNECTIONS}")  # they may have signed in again just before
            return
    sys.exit("It isn't done yet. The gateway keeps trying: look at `python people.py list` later.")


async def remove(cloud: Cloud, name: str) -> None:
    from lifecycle import kept_away, let_back

    id, name, _ = await _find(cloud, name)
    if input(f"This deletes the Index of {name} with all chats, files, keys and backups, for good. Type {name} to go on: ") != name:
        sys.exit("Nothing was deleted.")
    theirs, folder = cloud.person(id), f"people/{id}/"
    await cloud.add(folder + "removed", b"-")
    print("Ending their sessions and disconnecting their apps, which can take a few minutes")
    await asyncio.sleep(FRESH + 5)
    for _ in range(20):  # the gateway does it at its next check, because only it has the keys to their Index
        if disconnected := bool(await cloud.names(folder + "disconnected")):
            break
        await asyncio.sleep(10)
    await let_back(theirs)  # an update or a removal that was cut off must not hold this up
    async with kept_away(theirs):
        await theirs.destroy()
    left = bool(await theirs.names("access-left"))
    print("Deleting their backups")
    for pause in (60, 0):  # a backup that was being stored may still appear
        await theirs.remove([s.name for s in await theirs.names("")])
        await asyncio.sleep(pause)
    if await theirs.names(""):
        sys.exit("Something of theirs is still there. Run this again.")
    await cloud.remove([s.name for s in await cloud.names(folder) if s.name != folder + "removed"])
    await cloud.remove([folder + "removed"])  # last: without it, a record that is left would let them in again
    print(f"{name} is removed. Vercel deletes the snapshots of their sandbox in the next minutes.")
    if not disconnected or left:
        print("Their apps couldn't all be disconnected. The saved sign-ins are deleted, but if they connected Google, they should "
              f"also remove Index at {CONNECTIONS}, and in the same way at other services.")


def main(args: list[str]) -> None:
    does = {"add": add, "reset": reset, "remove": remove}
    if args == ["list"]:
        asyncio.run(show(owners_computer()))
    elif len(args) == 2 and args[0] in does:
        asyncio.run(does[args[0]](owners_computer(), args[1]))
    elif len(args) == 3 and args[0] == "google" and args[2] in ("on", "off"):
        asyncio.run(google(owners_computer(), *args[1:]))
    else:
        sys.exit("Use: python people.py add NAME, list, reset NAME, google NAME on, google NAME off or remove NAME")


if __name__ == "__main__":
    main(sys.argv[1:])
