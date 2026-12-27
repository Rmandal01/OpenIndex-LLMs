"""Finds Index in its sandbox, starts and wakes it, and puts it to sleep when nobody needs it.

Several instances of the gateway run at once, so what they share is in the store: `lock` while one of them starts or
stops Index, `start/<id>` for the latest start, `next/<time>` for when the next routine is due, `away/<end>` while someone
works on the sandbox from outside, and `pause/<failures>-<end>` after a friend's Index didn't start. `google` lets a friend use Google's apps, and
`google-off` asks to end that. `access-left` says that a service didn't confirm the end of a sign-in, and `no-backup` that the last backup was too large to store.
There is one Lifecycle for each person, and each has its own part of the store.
"""

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx

from auth import Config
from cloud import PORT, Box, Cloud

log = logging.getLogger("gateway")

KNOWN = 15  # seconds an instance trusts what it found
WAKE = 75  # how long one request waits for Index to start
HUNG = 90  # an Index that hasn't answered this long after its start never will
LOCK = 120  # a lock older than this was left behind; longer than anything done while holding it
AWAY = 15 * 60  # the longest that work on a sandbox from outside keeps the gateway away
IDLE, NEXT_RUN = 10 * 60, 5 * 60  # stop after this long without activity, unless a routine is due this soon
EARLY, LATE = 3 * 60, 6 * 3600  # wake this long before a routine is due, or this long after it was missed
DAY = 24 * 3600  # the longest a session may last
EXTEND, BY = 30 * 60, 3600  # with less time left than this, add an hour
BACKUPS = 7
CHECK = 600  # the longest one person's check may take; the function ends after 800

# Only for friends, because the owner pays
DAILY, GRACE = 4 * 3600, 15 * 60  # how long Index may be awake on a day (UTC), and how much longer to finish a reply
OPEN = 20  # requests at once, in one instance of the gateway
LARGEST = 100 << 20  # a larger backup isn't stored


class Unavailable(Exception):
    """Index doesn't answer right now. `waking`: it will soon, without the user doing anything."""

    def __init__(self, waking: bool):
        super().__init__("waking" if waking else "asleep")
        self.waking = waking


class Busy(Unavailable):
    """Someone else is starting, stopping or updating Index."""

    def __init__(self):
        super().__init__(waking=True)


class Spent(Unavailable):
    """This friend's Index was awake for as long as it may be today."""

    def __init__(self):
        super().__init__(waking=False)


class TooLarge(Exception):
    pass


@dataclass(frozen=True)
class Server:
    url: str
    token: str


@asynccontextmanager
async def locked(cloud: Cloud) -> AsyncIterator[bool]:
    """Whether this caller is the only one starting or stopping Index."""
    tag = await cloud.add("lock", b"-")
    if tag is None and (old := next((s for s in await cloud.names("lock") if s.at < time.time() - LOCK), None)):
        await cloud.remove([old.name], old.tag)
        tag = await cloud.add("lock", b"-")
    try:
        yield tag is not None and not any(int(s.name.removeprefix("away/")) > time.time() for s in await cloud.names("away/"))
    finally:
        if tag is not None:
            await cloud.remove(["lock"], tag)


async def keep_away(cloud: Cloud) -> None:
    """For work on a sandbox from outside: until `let_back`, but for AWAY seconds at most, no gateway starts or stops it.

    Otherwise the check of every minute stops a sandbox in which Index doesn't run.
    """
    for _ in range(LOCK // 5 + 6):
        async with locked(cloud) as mine:  # so nobody is starting or stopping it now
            if mine:
                await let_back(cloud)  # what was left behind
                await cloud.add(f"away/{int(time.time()) + AWAY}", b"-")
                return
        await asyncio.sleep(5)
    raise RuntimeError(f"This Index is busy, or someone is already working on it. Try again in {AWAY // 60} minutes.")


async def let_back(cloud: Cloud) -> None:
    await cloud.remove([s.name for s in await cloud.names("away/")])


@asynccontextmanager
async def kept_away(cloud: Cloud) -> AsyncIterator[None]:
    await keep_away(cloud)
    try:
        yield
    finally:
        await let_back(cloud)


def outdated(backups: Sequence[str]) -> list[str]:
    """Of a friend's backups, all but the newest 3 and the last one of each of the past 7 days."""
    first = f"{datetime.now(UTC) - timedelta(days=6):%Y%m%d}"
    names = sorted(backups)
    days = {name.removeprefix("backup/")[:8]: name for name in names}
    kept = {*names[-3:], *(name for day, name in days.items() if day >= first)}
    return [name for name in names if name not in kept]


class Lifecycle:
    def __init__(self, config: Config, cloud: Cloud, http: httpx.AsyncClient):
        self.config, self.cloud, self.http = config, cloud, http
        self._known: tuple[float, Server] | None = None
        self._looking = asyncio.Lock()
        self.open = 0  # requests being answered now

    # Finding and waking

    async def ready(self, wake: bool) -> Server:
        """Where Index answers. Raises Unavailable if it doesn't; `wake` starts it first."""
        if server := self._recent():
            return server
        async with self._looking:
            server = self._recent() or await self._find()
        if server:
            return server
        if not wake:
            raise Unavailable(waking=False)
        if await self.over() >= 0:
            raise Spent
        return await self.wake()

    async def over(self) -> float:
        """For how many seconds more than allowed Index was awake today. Below 0 if it may be awake."""
        if not self.config.id:
            return -1
        now = time.time()
        return await self.cloud.awake(now - now % DAY) - DAILY

    def forget(self) -> None:
        self._known = None

    def _recent(self) -> Server | None:
        return self._known[1] if self._known and time.monotonic() - self._known[0] < KNOWN else None

    async def _find(self) -> Server | None:
        box = await self.cloud.box()
        return await self._answers(box) if box.status == "running" else None

    async def _answers(self, box: Box) -> Server | None:
        # Without this, a program that an agent left running could take Index's place on its port and be given the token.
        if await self.cloud.server() is None:
            return None
        starts = await self.cloud.names("start/")
        if not box.url or not starts:
            return None
        if urlsplit(box.url).scheme != "https" and not box.url.startswith("http://127.0.0.1:"):
            raise RuntimeError("The sandbox has no HTTPS address")  # the token must not travel in the open
        server = Server(box.url, self._token(max(starts, key=lambda s: s.at).name.removeprefix("start/")))
        try:
            res = await self.http.get(server.url + "/api/health", headers={"X-Index-Token": server.token}, timeout=5)
            if res.status_code != 200 or res.json().get("ok") is not True:
                return None
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        self._known = time.monotonic(), server
        return server

    def _token(self, start: str) -> str:
        return hmac.new(self.config.token_key.encode(), start.encode(), hashlib.sha256).hexdigest()

    async def wake(self) -> Server:
        async with locked(self.cloud) as mine:
            if not mine:
                raise Busy
            try:
                async with asyncio.timeout(WAKE):
                    return await self._wake()
            except TimeoutError:
                raise Unavailable(waking=True) from None

    async def _wake(self) -> Server:
        box = await self.cloud.box()
        if box.status == "changing":
            raise Unavailable(waking=True)
        if box.status == "stopped":
            box = await self.cloud.resume()
            await self._start(box)
        elif server := await self._answers(box):
            return server  # another instance was faster
        else:
            started = await self.cloud.server()
            # Never start Index in a sandbox that was already in use: a program that an agent left running could read
            # the secrets while Index starts. Stopping ends every program, and the next request resumes a clean one.
            if started is None or time.time() - started > HUNG:
                log.warning("Index doesn't run or doesn't answer; stopping its sandbox")
                await self.cloud.stop()
                raise Unavailable(waking=True)
        while True:
            if not box.url:
                box = await self.cloud.box()
            if server := await self._answers(box):
                return server
            await asyncio.sleep(0.5)

    async def _start(self, box: Box) -> None:
        start = f"start/{secrets.token_hex(16)}"
        earlier = [s.name for s in await self.cloud.names("start/")]
        await self.cloud.add(start, b"-")
        await self.cloud.remove(earlier)
        hosts = [self.config.host, *([urlsplit(box.url).netloc] if box.url else [])]
        extra = dict(self.config.extra)
        if self.config.id and not any(s.name == "google" for s in await self.cloud.names("google")):
            extra = {name: value for name, value in extra.items() if not name.startswith("INDEX_GOOGLE_")}
        # The only place secrets are given to the sandbox. Not when creating it, and not in tags: those are readable later.
        await self.cloud.start({
            "INDEX_TOKEN": self._token(start.removeprefix("start/")), "INDEX_SECRET_KEY": self.config.secret_key,
            "INDEX_HOST": ",".join(hosts), "PORT": str(PORT), **extra,
        })

    # Every minute

    async def check(self, stored: Sequence[str]) -> str:
        """A friend's `tick`. `stored` is what their part of the store holds, listed once for all friends."""
        pauses = [name for name in stored if name.startswith("pause/")]
        failures, until = max((tuple(map(int, name.removeprefix("pause/").split("-"))) for name in pauses), default=(0, 0))
        paused = until > time.time()
        try:
            async with asyncio.timeout(CHECK):
                if "google-off" in stored and not paused:
                    did = await self._end_google()
                else:
                    did = await self.tick([name for name in stored if name.startswith("next/")], paused)
        except Busy:
            raise
        except Exception:
            if not paused:  # the next try is after 1 minute, then 2, 4 and so on
                await self.cloud.add(f"pause/{failures + 1}-{int(time.time() + min(60 * 2**failures, 3600))}", b"-")
                await self.cloud.remove(pauses)
            raise
        if pauses and did not in ("paused", "changing"):
            await self.cloud.remove(pauses)
        return did

    async def tick(self, planned: Sequence[str] | None = None, paused: bool = False) -> str:
        box, now = await self.cloud.box(), time.time()
        if box.status == "changing":
            return "changing"
        if box.status == "stopped":
            if planned is None:
                planned = [s.name for s in await self.cloud.names("next/")]
            due = min((float(name.removeprefix("next/")) for name in planned), default=None)
            if due is None or not -LATE < due - now < EARLY:
                return "asleep"
            if paused:
                return "paused"
            if await self.over() >= 0:
                return "spent"
            await self.wake()
            return "woken"
        server = await self._answers(box)
        if not server:
            await self.wake()
            return "woken"

        idle = await self._idle(server)
        following = datetime.fromisoformat(idle["next_run_at"]).timestamp() if idle["next_run_at"] else None
        await self._remember(following)
        age = now - box.started_at if box.started_at else 0
        rested = idle["idle_seconds"] > IDLE and (following is None or following - now > NEXT_RUN)
        over = await self.over()
        if over >= 0 and (not idle["busy"] or over > GRACE):
            return await self._sleep(server, idle["idle_seconds"], must=True)
        # A session can't last longer than a day. Better to end it between two replies than in one.
        if not idle["busy"] and (rested or age > DAY - 3600):
            return await self._sleep(server, idle["idle_seconds"])
        if box.ends_at and box.started_at and box.ends_at - now < EXTEND:
            if (more := int(min(BY, box.started_at + DAY - box.ends_at))) >= 60:
                await self.cloud.extend(more)
                return "extended"
        return "awake"

    async def _idle(self, server: Server) -> dict:
        res = await self.http.get(server.url + "/api/idle", headers={"X-Index-Token": server.token}, timeout=20)
        res.raise_for_status()
        return res.json()

    async def _remember(self, following: float | None) -> None:
        name = None if following is None else f"next/{int(following)}"
        stored = [s.name for s in await self.cloud.names("next/")]
        if name and name not in stored:
            await self.cloud.add(name, b"-")
        await self.cloud.remove([s for s in stored if s != name])

    async def _sleep(self, server: Server, idle_seconds: int, must: bool = False) -> str:
        try:
            await self._backup(server)
        except TooLarge:
            log.error("The backup is too large to store")  # it won't get smaller by waiting
            await self.cloud.add("no-backup", b"-")
        except Exception as e:  # noqa: BLE001 - the sandbox keeps its files anyway, so this can't cost data
            log.error("The backup failed: %s", type(e).__name__)
            if idle_seconds < 6 * IDLE and not must:  # try again for a while, but don't run forever because of it
                return "backup failed"
        async with locked(self.cloud) as mine:
            if not mine:
                return "changing"
            again = await self._idle(server)  # the backup took a while
            if not must and (again["busy"] or again["idle_seconds"] < idle_seconds):
                return "awake"
            self.forget()
            async with asyncio.timeout(LOCK - 30):
                await self.cloud.stop()
        return "stopped"

    async def _backup(self, server: Server) -> None:
        async with self.http.stream(
            "GET", server.url + "/api/backup", headers={"X-Index-Token": server.token}, timeout=60
        ) as res:
            if res.status_code != 200 or res.headers.get("content-type") != "application/vnd.sqlite3":
                raise RuntimeError("no backup")

            async def chunks() -> AsyncIterator[bytes]:
                size = 0
                async for chunk in res.aiter_bytes():
                    size += len(chunk)
                    if self.config.id and size > LARGEST:
                        raise TooLarge
                    yield chunk

            await self.cloud.upload(f"backup/{datetime.now(UTC):%Y%m%dT%H%M%SZ}.sqlite", chunks())
        if self.config.id:
            await self.cloud.remove(["no-backup"])
        backups = sorted(s.name for s in await self.cloud.names("backup/"))
        await self.cloud.remove(outdated(backups) if self.config.id else backups[:-BACKUPS])

    # Ending what a friend is connected to

    async def _end_google(self) -> str:
        await self.disconnect(only_google=True)  # while it still has the client, without which it can't end a sign-in
        await self.cloud.remove(["google"])
        async with locked(self.cloud) as mine:
            if not mine:
                raise Busy
            self.forget()
            async with asyncio.timeout(LOCK - 30):
                await self.cloud.stop()  # it starts again without the client
        await self.cloud.remove(["google-off"])
        return "google ended"

    async def disconnect(self, only_google: bool = False) -> None:
        """Removes these apps from Index, which also ends their sign-ins at Google and elsewhere."""
        server = await self.wake()
        async with asyncio.timeout(60):
            res = await self.http.get(server.url + "/api/apps", headers={"X-Index-Token": server.token}, timeout=20)
            res.raise_for_status()
            for app in res.json():
                if only_google and not (urlsplit(app["url"] or "").hostname or "").endswith(".googleapis.com"):
                    continue
                gone = await self.http.delete(f"{server.url}/api/apps/{app['id']}", headers={"X-Index-Token": server.token}, timeout=20)
                gone.raise_for_status()
                if gone.content and (gone.json() or {}).get("access_left"):
                    await self.cloud.add("access-left", b"-")
