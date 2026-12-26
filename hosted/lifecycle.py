"""Finds Index in its sandbox, starts and wakes it, and puts it to sleep when nobody needs it.

Several instances of the gateway run at once, so what they share is in the store: `lock` while one of them starts or
stops Index, `start/<id>` for the latest start, `next/<time>` for when the next routine is due.
"""

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from auth import Config
from cloud import PORT, Box, Cloud

log = logging.getLogger("gateway")

KNOWN = 15  # seconds an instance trusts what it found
WAKE = 75  # how long one request waits for Index to start
HUNG = 90  # an Index that hasn't answered this long after its start never will
LOCK = 120  # a lock older than this was left behind; longer than anything done while holding it
IDLE, NEXT_RUN = 10 * 60, 5 * 60  # stop after this long without activity, unless a routine is due this soon
EARLY, LATE = 3 * 60, 6 * 3600  # wake this long before a routine is due, or this long after it was missed
DAY = 24 * 3600  # the longest a session may last
EXTEND, BY = 30 * 60, 3600  # with less time left than this, add an hour
BACKUPS = 7


class Unavailable(Exception):
    """Index doesn't answer right now. `waking`: it will soon, without the user doing anything."""

    def __init__(self, waking: bool):
        super().__init__("waking" if waking else "asleep")
        self.waking = waking


@dataclass(frozen=True)
class Server:
    url: str
    token: str


class Lifecycle:
    def __init__(self, config: Config, cloud: Cloud, http: httpx.AsyncClient):
        self.config, self.cloud, self.http = config, cloud, http
        self._known: tuple[float, Server] | None = None
        self._looking = asyncio.Lock()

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
        return await self.wake()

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

    @asynccontextmanager
    async def _lock(self) -> AsyncIterator[bool]:
        """Whether this caller is the only one starting or stopping Index."""
        tag = await self.cloud.add("lock", b"-")
        if tag is None and (old := next((s for s in await self.cloud.names("lock") if s.at < time.time() - LOCK), None)):
            await self.cloud.remove([old.name], old.tag)
            tag = await self.cloud.add("lock", b"-")
        try:
            yield tag is not None
        finally:
            if tag is not None:
                await self.cloud.remove(["lock"], tag)

    async def wake(self) -> Server:
        async with self._lock() as mine:
            if not mine:
                raise Unavailable(waking=True)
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
        # The only place secrets are given to the sandbox. Not when creating it, and not in tags: those are readable later.
        await self.cloud.start({
            "INDEX_TOKEN": self._token(start.removeprefix("start/")), "INDEX_SECRET_KEY": self.config.secret_key,
            "INDEX_HOST": ",".join(hosts), "PORT": str(PORT),
        })

    # Every minute

    async def tick(self) -> str:
        box, now = await self.cloud.box(), time.time()
        if box.status == "changing":
            return "changing"
        if box.status == "stopped":
            due = min((float(s.name.removeprefix("next/")) for s in await self.cloud.names("next/")), default=None)
            if due is None or not -LATE < due - now < EARLY:
                return "asleep"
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

    async def _sleep(self, server: Server, idle_seconds: int) -> str:
        try:
            await self._backup(server)
        except Exception as e:  # noqa: BLE001 - the sandbox keeps its files anyway, so this can't cost data
            log.error("The backup failed: %s", type(e).__name__)
            if idle_seconds < 6 * IDLE:  # try again for a while, but don't run forever because of it
                return "backup failed"
        async with self._lock() as mine:
            if not mine:
                return "changing"
            again = await self._idle(server)  # the backup took a while
            if again["busy"] or again["idle_seconds"] < idle_seconds:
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
            await self.cloud.upload(f"backup/{datetime.now(UTC):%Y%m%dT%H%M%SZ}.sqlite", res.aiter_bytes())
        await self.cloud.remove(sorted(s.name for s in await self.cloud.names("backup/"))[:-BACKUPS])
