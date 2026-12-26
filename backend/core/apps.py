"""Apps: MCP servers that agents can call tools on.

Each connected app is held open by its own background task, because the SDK's client must be entered and exited in
the same task. Calls from request handlers go through that open client.
"""

import asyncio
import json
import re
import secrets
from dataclasses import dataclass, field
from typing import Any

import keyring
from keyring.errors import KeyringError
from mcp import Client, ConnectionClosedError
from mcp.client.oauth import BearerAuth, BrowserAuth, FileOAuthStore
from mcp.client.stdio import StdioServerParameters

from ..database.db import connect, data_dir
from ..providers.base import Tool

SERVICE = "Index"
CONNECT_TIMEOUT = 330  # long enough to sign in through the browser (the SDK waits up to 300 s)
REPLY_WAIT = 20  # how long a reply waits for its apps to open
CALL_TIMEOUT = 300
MAX_RESULT = 20_000  # characters of a tool result kept for the model and the transcript


class AppError(Exception):
    """A failure with a message that is safe to show the user."""


def secret(app_id: str) -> dict:
    raw = keyring.get_password(SERVICE, f"app:{app_id}")
    return json.loads(raw) if raw else {}


def save_secret(app_id: str, value: dict) -> None:
    if value:
        keyring.set_password(SERVICE, f"app:{app_id}", json.dumps(value))


def delete_secret(app_id: str) -> None:
    if keyring.get_password(SERVICE, f"app:{app_id}") is not None:
        keyring.delete_password(SERVICE, f"app:{app_id}")


def _oauth() -> BrowserAuth:
    """Browser sign-in. Tokens are kept in a file encrypted with a key from the OS credential store."""
    key = keyring.get_password(SERVICE, "oauth-key")
    if not key:
        key = secrets.token_hex(32)
        keyring.set_password(SERVICE, "oauth-key", key)
    return BrowserAuth("Index", store=FileOAuthStore(data_dir() / "oauth", encryption_key=key))


def _reason(e: BaseException) -> str:
    """The innermost useful message from an exception, which the SDK often wraps in groups."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    if isinstance(e, FileNotFoundError):
        return "the command wasn't found. Check that it is installed."
    return str(e) or type(e).__name__


def cut(text: str) -> str:
    return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + "\n[result cut off]"


def _text(result: Any) -> str:
    parts = []
    for c in result.content or []:
        if getattr(c, "type", None) == "text":
            parts.append(c.text)
        elif text := getattr(getattr(c, "resource", None), "text", None):
            parts.append(text)
        else:
            parts.append(f"[{getattr(c, 'type', 'content')} not shown]")
    if not parts and result.structured_content is not None:
        parts.append(json.dumps(result.structured_content))
    return cut("\n".join(parts))


@dataclass
class Connection:
    row: dict
    tools: list[Any] = field(default_factory=list)
    client: Client | None = None
    error: str | None = None
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None

    def _client(self, oauth: BrowserAuth | None) -> Client:
        row, keys = self.row, secret(self.row["id"])
        if row["transport"] == "stdio":
            params = StdioServerParameters(command=row["command"], args=json.loads(row["args"]), env=keys.get("env"))
            return Client(params)
        auth = BearerAuth(keys.get("token", "")) if row["auth"] == "token" else oauth if row["auth"] == "oauth" else None
        return Client(row["url"], auth=auth)

    async def run(self, oauth: BrowserAuth | None) -> None:
        try:
            async with self._client(oauth) as client:
                tools, cursor = [], None
                while True:
                    page = await client.list_tools(cursor=cursor)
                    tools += page.tools
                    if not (cursor := page.next_cursor):
                        break
                self.client, self.tools = client, tools
                self.ready.set()
                await self.stop.wait()
        except BaseException as e:  # noqa: BLE001 - every failure becomes a message for the user
            if isinstance(e, asyncio.CancelledError):
                self.error = self.error or "it was closed while starting"
                raise
            self.error = _reason(e)
        finally:
            self.client = None
            self.ready.set()


class Apps:
    def __init__(self, hosted: bool = False) -> None:
        self.hosted = hosted  # on a server, so without the user's browser, and more careful about running programs
        self.live: dict[str, Connection] = {}
        self.approvals: dict[str, asyncio.Future[str]] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.opening: dict[str, asyncio.Task[Connection]] = {}
        self._oauth: BrowserAuth | None = None

    def status(self, app_id: str) -> dict:
        c = self.live.get(app_id)
        if c and c.client:
            return {"state": "connected", "tools": [{"name": t.name, "description": t.description or ""} for t in c.tools]}
        return {"state": "error" if c and c.error else "idle", "error": c.error if c else None, "tools": []}

    async def connect(self, app_id: str) -> Connection:
        """Opens the app if it isn't open. Raises AppError if it can't be reached."""
        from .computer import execution  # it imports this module

        async with self.locks.setdefault(app_id, asyncio.Lock()):
            c = self.live.get(app_id)
            if c and c.client and not c.task.done():
                return c
            with connect() as db:
                row = db.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
            if not row:
                raise AppError("This app was removed")
            if self.hosted and row["transport"] == "stdio" and execution() == "never":
                raise AppError(f"{row['name']} runs a program on the server. Allow commands in Settings first.")
            if row["auth"] == "oauth":
                if self.hosted:
                    raise AppError(f"{row['name']} needs you to sign in with a browser, which a hosted Index can't do yet.")
                try:
                    self._oauth = self._oauth or _oauth()
                except KeyringError as e:
                    raise AppError(f"Couldn't connect to {row['name']}: the system's credential store refused. {e}") from None
            c = Connection(dict(row))
            c.task = asyncio.create_task(c.run(self._oauth))
            self.live[app_id] = c
            try:
                await asyncio.wait_for(c.ready.wait(), CONNECT_TIMEOUT)
            except TimeoutError:
                c.error = "it didn't answer in time"
                c.task.cancel()
            if not c.client:
                raise AppError(f"Couldn't connect to {row['name']}: {c.error}")
            return c

    async def close(self, app_id: str) -> None:
        if c := self.live.pop(app_id, None):
            c.stop.set()
            if c.task:
                if not c.client:  # still opening, so it isn't waiting for `stop`
                    c.task.cancel()
                await asyncio.wait([c.task], timeout=5)

    async def close_all(self) -> None:
        await asyncio.gather(*(self.close(i) for i in list(self.live)))

    async def sign_out(self, url: str) -> None:
        self._oauth = self._oauth or _oauth()
        await self._oauth.for_server(url).delete_tokens()

    async def _open(self, app_ids: list[str]) -> dict[str, Connection | str]:
        """Opens these apps together, for a reply. One that can't be used gives the reason instead.

        A slow app keeps opening after the wait, so a later reply can use it.
        """
        for app_id in app_ids:
            if app_id not in self.opening or self.opening[app_id].done():
                self.opening[app_id] = asyncio.create_task(self.connect(app_id))
        tasks = {app_id: self.opening[app_id] for app_id in app_ids}
        await asyncio.wait(tasks.values(), timeout=REPLY_WAIT)
        opened: dict[str, Connection | str] = {}
        for app_id, task in tasks.items():
            if not task.done():
                opened[app_id] = "It is still starting, or waiting for you to sign in. Send another message to try again."
            elif isinstance(e := task.exception(), AppError):
                opened[app_id] = str(e)
            else:
                opened[app_id] = task.result()
        return opened

    async def tools_for(
        self, app_ids: list[str]
    ) -> tuple[list[Tool], dict[str, tuple[str, str, str]], list[tuple[str, str]]]:
        """The tools of these apps, named so the model can tell them apart, a map back to (app id, app name, tool),
        and the (name, reason) of each app that couldn't be opened."""
        if not app_ids:
            return [], {}, []
        tools, route, missing = [], {}, []
        with connect() as db:
            names = dict(db.execute("SELECT id, name FROM apps").fetchall())
        for app_id, c in (await self._open(app_ids)).items():
            if isinstance(c, str):
                missing.append((names.get(app_id, "App"), c))
                continue
            prefix = re.sub(r"[^a-zA-Z0-9]+", "_", c.row["name"]).strip("_")[:20] or "app"
            if prefix[0].isdigit():  # Gemini refuses names that start with a digit
                prefix = f"app_{prefix}"
            for t in c.tools:
                name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{prefix}__{t.name}")[:64]
                while name in route:
                    name = name[:60] + secrets.token_hex(2)
                route[name] = (app_id, c.row["name"], t.name)
                tools.append(Tool(name, t.description or "", t.input_schema or {"type": "object", "properties": {}}))
        return tools, route, missing

    def allowed(self, app_id: str, tool: str) -> bool:
        c = self.live.get(app_id)
        return bool(c) and tool in json.loads(c.row["always_allow"])

    def allow_always(self, app_id: str, tool: str) -> None:
        with connect() as db:
            row = db.execute("SELECT always_allow FROM apps WHERE id = ?", (app_id,)).fetchone()
            if not row:
                return
            names = sorted({*json.loads(row["always_allow"]), tool})
            db.execute("UPDATE apps SET always_allow = ? WHERE id = ?", (json.dumps(names), app_id))
        if c := self.live.get(app_id):
            c.row["always_allow"] = json.dumps(names)

    def expect(self, call_id: str) -> asyncio.Future[str]:
        """Gets ready for the answer to an approval request. Call it before asking, so no answer can be missed."""
        if call_id in self.approvals:
            raise ValueError("an approval with this id is already waiting")
        future = self.approvals[call_id] = asyncio.get_running_loop().create_future()
        return future

    async def ask(self, call_id: str) -> str:
        """Waits for the user's answer to an approval request: 'allow', 'always' or 'deny'."""
        try:
            return await self.approvals[call_id]
        finally:
            self.approvals.pop(call_id, None)

    def answer(self, call_id: str, decision: str) -> bool:
        future = self.approvals.get(call_id)
        if not future or future.done():
            return False
        future.set_result(decision)
        return True

    async def call(self, app_id: str, tool: str, args: dict) -> tuple[str, bool]:
        """Runs a tool. Returns (result text, whether it failed)."""
        try:
            c = await self.connect(app_id)
            result = await asyncio.wait_for(c.client.call_tool(tool, args), CALL_TIMEOUT)
        except AppError as e:
            return str(e), True
        except TimeoutError:
            return "The tool didn't finish within 5 minutes", True
        except ConnectionClosedError as e:
            if self.live.get(app_id) is c:  # it ended by itself, so the next call opens it again
                await self.close(app_id)
            return f"The tool failed: {_reason(e)}", True
        except Exception as e:  # noqa: BLE001 - a failed tool is reported to the model, not raised
            return f"The tool failed: {_reason(e)}", True
        return _text(result), bool(result.is_error)
