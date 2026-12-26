"""Apps: MCP servers that agents can call tools on.

Each connected app is held open by its own background task, because the SDK's client must be entered and exited in
the same task. Calls from request handlers go through that open client.
"""

import asyncio
import json
import re
import secrets
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import keyring
from keyring.errors import KeyringError
from mcp import Client, ConnectionClosedError, MCPError, RequestTimeoutError
from mcp.client.oauth import (
    AuthContext,
    AuthorizationFailedError,
    AuthorizationRequiredError,
    BearerAuth,
    BrowserAuth,
    Challenge,
    Discovery,
    FileOAuthStore,
    OAuthApp,
    OAuthError,
    OAuthSteps,
    PreRegistrationRequiredError,
    RegisteredClient,
    ServerSettings,
    StepContext,
    UserAuth,
    issuer_hash,
)
from mcp.client.stdio import StdioServerParameters
from mcp_types import INTERNAL_ERROR, PARSE_ERROR

from ..database.db import connect, data_dir
from ..providers.base import Tool

SERVICE = "Index"
CONNECT_TIMEOUT = 330  # long enough to sign in through the browser (the SDK waits up to 300 s)
REPLY_WAIT = 20  # how long a reply waits for its apps to open
CALL_TIMEOUT = 300
SIGN_IN_TIMEOUT = 600  # for the user, at the app's own sign-in page
SIGN_IN_KEPT = 300  # how long the page can still ask how a sign-in ended
USER = "local"  # the SDK keeps sign-ins per user, and Index has one
NO_GOOGLE_CLIENT = "Enter your Google client ID and secret first."
MAX_RESULT = 20_000  # characters of a tool result kept for the model and the transcript
CALLBACK = "/oauth/{issuer_hash}/callback"  # where an app's sign-in page sends the user back to, when hosted

# Google's own servers, and what Index asks for at each. Programs can't register at Google, so the user makes a client
# there. Only these exact addresses ever get to use it.
GOOGLE = "https://accounts.google.com"
GOOGLE_SCOPES = {
    f"https://{app}mcp.googleapis.com/mcp/v1self": [f"https://www.googleapis.com/auth/{s}" for s in scopes.split()]
    for app, scopes in {
        "calendar": "calendar.calendarlist.readonly calendar.events.freebusy calendar.events",
        "docs": "drive.readonly drive.file documents",
        "sheets": "drive.readonly drive.file spreadsheets",
        "drive": "drive.readonly drive.file",
        "gmail": "gmail.readonly gmail.compose gmail.modify",
        "slides": "drive.readonly drive.file presentations",
    }.items()
}


class AppError(Exception):
    """A failure with a message that is safe to show the user."""


class NeedsSignIn(AppError):
    """Only the user can go on, at the app's own sign-in page."""


def secret(app_id: str) -> dict:
    raw = keyring.get_password(SERVICE, f"app:{app_id}")
    return json.loads(raw) if raw else {}


def save_secret(app_id: str, value: dict) -> None:
    if value:
        keyring.set_password(SERVICE, f"app:{app_id}", json.dumps(value))


def delete_secret(app_id: str) -> None:
    if keyring.get_password(SERVICE, f"app:{app_id}") is not None:
        keyring.delete_password(SERVICE, f"app:{app_id}")


def _oauth_store() -> FileOAuthStore:
    """Where sign-ins are kept: a file encrypted with a key from the OS credential store."""
    key = keyring.get_password(SERVICE, "oauth-key")
    if not key:
        key = secrets.token_hex(32)
        keyring.set_password(SERVICE, "oauth-key", key)
    return FileOAuthStore(data_dir() / "oauth", encryption_key=key)


def google_client() -> dict:
    """The `client_id` and `client_secret` that the user made at Google, or nothing."""
    raw = keyring.get_password(SERVICE, "google-client")
    return json.loads(raw) if raw else {}


def save_google_client(client_id: str, client_secret: str) -> None:
    keyring.set_password(SERVICE, "google-client", json.dumps({"client_id": client_id, "client_secret": client_secret}))


async def _server_settings(context: AuthContext) -> ServerSettings | None:
    url = context.server_url
    if url not in GOOGLE_SCOPES:
        return None
    if not (client := google_client()):
        raise OAuthError(NO_GOOGLE_CLIENT, reason="invalid_settings")
    return ServerSettings(
        client=RegisteredClient(issuer=GOOGLE, **client),
        # Given here, because the metadata that Google's servers point to when they refuse a call is missing or wrong.
        issuer=GOOGLE, resource=url,
        scopes=GOOGLE_SCOPES[url],
        # Without these, Google gives no refresh token, and the user has to sign in every hour.
        authorization_params={"access_type": "offline", "prompt": "consent"},
    )


class _Steps(OAuthSteps):
    async def discover(self, ctx: StepContext, /) -> Discovery:
        """An agent's call must not lead to Google asking the user for more rights, so their lists stay as they are."""
        if ctx.server_url in GOOGLE_SCOPES and ctx.challenge and ctx.challenge.insufficient_scope:
            raise AuthorizationRequiredError("Google wants more rights", reason="insufficient_scope")
        return await super().discover(ctx)


def _oauth() -> BrowserAuth:
    """Sign-in through this computer's browser."""
    return BrowserAuth("Index", store=_oauth_store(), server_settings=_server_settings, steps=_Steps())


def _for_server(auth: BrowserAuth | UserAuth, url: str) -> UserAuth:
    return auth.for_server(url) if isinstance(auth, BrowserAuth) else auth


async def _sign_in_first(auth: BrowserAuth | UserAuth, url: str) -> None:
    """Google's servers open, and list their tools, without a sign-in. Only calls need one."""
    user = _for_server(auth, url)
    try:
        await user.get_access_token()
    except AuthorizationRequiredError:
        if isinstance(auth, UserAuth):  # hosted, where only `Apps.sign_in` starts one
            raise
        await user.authorize()


def _innermost(e: BaseException) -> BaseException:
    """The SDK often wraps exceptions in groups."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


def _reason(e: BaseException) -> str:
    e = _innermost(e)
    if isinstance(e, FileNotFoundError):
        return "the command wasn't found. Check that it is installed."
    return str(e) or type(e).__name__


def _explain(row: dict, e: BaseException) -> str:
    e = _innermost(e)
    if row["url"] in GOOGLE_SCOPES and isinstance(e, OAuthError) and e.error_code in ("invalid_client", "deleted_client"):
        return "Google refused the client ID or secret. Under Apps, choose “Replace the client ID and secret”."
    return _reason(e)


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
    failure: BaseException | None = None
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None

    def _client(self, oauth: BrowserAuth | UserAuth | None) -> Client:
        row, keys = self.row, secret(self.row["id"])
        if row["transport"] == "stdio":
            params = StdioServerParameters(command=row["command"], args=json.loads(row["args"]), env=keys.get("env"))
            return Client(params)
        auth = BearerAuth(keys.get("token", "")) if row["auth"] == "token" else oauth if row["auth"] == "oauth" else None
        return Client(row["url"], auth=auth)

    async def run(self, oauth: BrowserAuth | UserAuth | None) -> None:
        try:
            if oauth and self.row["url"] in GOOGLE_SCOPES:
                await _sign_in_first(oauth, self.row["url"])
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
            self.error, self.failure = _explain(self.row, e), _innermost(e)
        finally:
            self.client = None
            self.ready.set()


@dataclass
class SignIn:
    """The user signing in to an app of a hosted Index. The app's own page sends them back to the gateway."""

    row: dict  # the app, which is saved only once it is connected if it is `new`
    new: bool
    browser: str = field(repr=False)  # a random value that only the browser it was started in has
    id: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    ends: float = field(default_factory=lambda: time.monotonic() + SIGN_IN_TIMEOUT)
    state: str = "waiting"  # then "connected", "failed" or "cancelled"
    error: str | None = None
    task: asyncio.Task | None = None  # set once the user is back

    def end(self, state: str, error: str | None = None) -> None:
        if self.state == "waiting":
            self.state, self.error = state, error

    def unfinished(self) -> bool:
        return self.state == "waiting" and (self.task is not None or time.monotonic() < self.ends)


def _only_reads(c: Connection, tool: str) -> bool:
    found = [t.annotations for t in c.tools if t.name == tool]
    return bool(found) and all(a is not None and a.read_only_hint is True for a in found)


def _no_answer(e: BaseException) -> bool:
    """Whether a call failed without a word from the app on whether it did anything. The SDK also raises an "internal
    error" if the answer is a bare HTTP error, and an app that reports one itself may have done a part."""
    return isinstance(e, RequestTimeoutError) or isinstance(e, MCPError) and e.code in (INTERNAL_ERROR, PARSE_ERROR)


def _may_have_happened(c: Connection, tool: str) -> str:
    return "" if _only_reads(c, tool) else ". The change may have been made, so check before you try again."


class Apps:
    def __init__(self, host: str | None = None) -> None:
        self.hosted = host is not None  # on a server, so without the user's browser, and more careful about running programs
        self.origin = f"https://{host}"
        self.sign_ins: dict[str, SignIn] = {}  # by the `state` that the app's sign-in page sends back
        self.challenges: dict[str, Challenge | None] = {}  # of apps that wait for the user to sign in
        self.live: dict[str, Connection] = {}
        self.approvals: dict[str, asyncio.Future[str]] = {}
        self.browsers: dict[str, str] = {}  # the browser that agreed to connect an app, by the call that asked
        self.locks: dict[str, asyncio.Lock] = {}
        self.opening: dict[str, asyncio.Task[Connection]] = {}
        self._oauth: BrowserAuth | None = None
        self._oauth_app: OAuthApp | None = None

    def _auth(self, url: str) -> BrowserAuth | UserAuth:
        if not self.hosted:
            self._oauth = self._oauth or _oauth()
            return self._oauth
        # Without a handler, a chat or routine that finds a sign-in expired gets an error. Only `sign_in` starts one.
        self._oauth_app = self._oauth_app or OAuthApp(
            "Index", store=_oauth_store(), redirect_uri=self.origin + CALLBACK, server_settings=_server_settings,
            steps=_Steps(),
        )
        return self._oauth_app.auth(url, user_id=USER)

    def google_redirect_uri(self) -> str | None:
        """What the user must enter at Google for a hosted Index."""
        return self.origin + CALLBACK.format(issuer_hash=issuer_hash(GOOGLE)) if self.hosted else None

    def status(self, app_id: str) -> dict:
        c = self.live.get(app_id)
        if c and c.client:
            tools = [
                {"name": t.name, "description": t.description or "", "can_always_allow": self.can_always_allow(app_id, t.name)}
                for t in c.tools
            ]
            return {"state": "connected", "tools": tools}
        return {"state": "error" if c and c.error else "idle", "error": c.error if c else None, "tools": []}

    async def connect(self, app_id: str) -> Connection:
        """Opens the app if it isn't open. Raises AppError if it can't be reached."""
        from .computer import execution  # it imports this module

        async with self.locks.setdefault(app_id, asyncio.Lock()):
            c = self.live.get(app_id)
            if c and c.client and not c.task.done() and not c.stop.is_set():
                return c
            with connect() as db:
                row = db.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
            if not row:
                raise AppError("This app was removed")
            if self.hosted and row["transport"] == "stdio" and execution() == "never":
                raise AppError(f"{row['name']} runs a program on the server. Allow commands in Settings first.")
            auth = None
            if row["auth"] == "oauth":
                try:
                    if row["url"] in GOOGLE_SCOPES and not google_client():
                        raise AppError(NO_GOOGLE_CLIENT)
                    auth = self._auth(row["url"])
                except KeyringError as e:
                    raise AppError(f"Couldn't connect to {row['name']}: the system's credential store refused. {e}") from None
            c = Connection(dict(row))
            c.task = asyncio.create_task(c.run(auth))
            self.live[app_id] = c
            try:
                await asyncio.wait_for(c.ready.wait(), CONNECT_TIMEOUT)
            except TimeoutError:
                c.error = "it didn't answer in time"
                c.task.cancel()
            except asyncio.CancelledError:  # nobody waits for it now, so a sign-in in the browser ends too
                await self.close(app_id)
                raise
            if not c.client:
                if self._sign_in_ended(c.row, c.failure):
                    c.error = self._ask_to_sign_in(c.row, c.failure)
                    raise NeedsSignIn(c.error)
                raise AppError(f"Couldn't connect to {row['name']}: {c.error}")
            return c

    async def add(self, row: dict) -> None:
        """Saves a new app, unless it can't be opened."""
        with connect() as db:
            db.execute(
                "INSERT INTO apps (id, name, transport, command, args, url, auth) "
                "VALUES (:id, :name, :transport, :command, :args, :url, :auth)", row,
            )
        try:
            await self.connect(row["id"])
        except BaseException:
            with connect() as db:
                db.execute("DELETE FROM apps WHERE id = ?", (row["id"],))
            await self.close(row["id"])
            raise

    async def open(self, row: dict, browser: str, new: bool = False) -> dict | None:
        """Connects an app because the user asked for it, and saves it if it is `new`. If they have to sign in first,
        returns what their page needs for that."""
        with suppress(NeedsSignIn):
            if new:
                await self.add(row)
            elif row["id"] not in self.challenges:  # an app that wants more rights would open, and refuse the same call again
                await self.connect(row["id"])
        if row["id"] in self.challenges:
            return await self.sign_in(row, browser, new)
        return None

    # Signing in to an app when hosted. The SDK makes `state` and the PKCE pair, checks them and the issuer, and
    # exchanges a code only once.

    def _sign_in_ended(self, row: dict, e: BaseException | None) -> bool:
        return self.hosted and row["auth"] == "oauth" and isinstance(e, AuthorizationRequiredError)  # a wrong token raises it too

    def _ask_to_sign_in(self, row: dict, e: AuthorizationRequiredError) -> str:
        self.challenges[row["id"]] = e.challenge
        if row["url"] in GOOGLE_SCOPES and e.reason == "token_rejected":
            return (
                f"Google refused {row['name']} even with a new token. One possible cause: your client at Google doesn't have "
                "“Use this client for an AI-powered agent” turned on. Check that, then sign in again, under Apps."
            )
        return f"Sign in to {row['name']} again, under Apps."

    async def sign_in(self, row: dict, browser: str, new: bool = False) -> dict:
        """Starts a sign-in, and returns what the user's page needs for it. Only the user may cause this."""
        if len(browser) < 20:
            raise AppError(f"Reload the page, then sign in to {row['name']}.")
        now = time.monotonic()
        self.sign_ins = {k: s for k, s in self.sign_ins.items() if now < s.ends + SIGN_IN_KEPT}
        self.cancel_sign_ins(lambda s: s.row["id"] == row["id"])
        s = SignIn(row, new, browser)
        try:
            request = await self._auth(row["url"]).start_authorization(self.challenges.get(row["id"]), session_id=browser)
        except OAuthError as e:
            if isinstance(e, PreRegistrationRequiredError) or e.reason == "registration_refused":
                # Only the error's code, which the SDK checks. The rest of the answer could say anything.
                code = f" ({e.error_code})" if e.error_code else ""
                raise AppError(
                    f"{row['name']} refused to register Index{code}. It may only accept programs or addresses that it has approved."
                ) from None
            raise AppError(f"Couldn't start signing in to {row['name']}: {e}") from None
        url = urlsplit(request.url)
        if url.scheme != "https" or not url.hostname:  # the app chose it, and the user's browser is about to open it
            raise AppError(f"Couldn't start signing in to {row['name']}: the address of its sign-in page isn't safe")
        self.sign_ins[request.state] = s
        return {"id": s.id, "url": request.url}

    def signing_in(self, sign_in_id: str) -> SignIn | None:
        for s in self.sign_ins.values():
            if s.id == sign_in_id:
                if not s.task and time.monotonic() > s.ends:
                    s.end("failed", f"You didn't finish signing in within {SIGN_IN_TIMEOUT // 60} minutes.")
                return s
        return None

    def any_signing_in(self) -> bool:
        return any(s.unfinished() for s in self.sign_ins.values())

    def cancel_sign_ins(self, which: Callable[[SignIn], bool]) -> None:
        for s in self.sign_ins.values():
            if s.state == "waiting" and which(s):
                s.end("cancelled")
                if s.task:
                    s.task.cancel()

    async def finish_sign_in(self, browser: str, path: str, query: str) -> SignIn | None:
        """Goes on once the app's page has sent the user back. None if this isn't the answer to a waiting sign-in."""
        s = self.sign_ins.get(parse_qs(query).get("state", [""])[0])
        if not s or not secrets.compare_digest(s.browser.encode(), browser.encode()):
            return None
        self.signing_in(s.id)  # it may have taken too long
        if s.state == "waiting" and not s.task:
            s.task = asyncio.create_task(self._finish(s, f"{self.origin}{path}?{query}"))
        if s.task:
            await asyncio.wait([s.task])
        return s

    async def _finish(self, s: SignIn, callback_url: str) -> None:
        name, app_id = s.row["name"], s.row["id"]
        done = False
        try:
            await self._oauth_app.finish_authorization(callback_url, user_id=USER, session_id=s.browser)
            self.challenges.pop(app_id, None)
            if s.new:
                await self.add(s.row)
            else:
                await self.close(app_id)
                await self.connect(app_id)
            done = True
            s.end("connected")
        except AuthorizationFailedError as e:
            if e.reason == "access_denied":
                s.end("cancelled")
            else:
                s.end("failed", f"Signing in to {name} didn't work: {_explain(s.row, e)}")
        except (AppError, OAuthError) as e:
            s.end("failed", str(e))
        except Exception as e:  # noqa: BLE001 - its message may hold the code
            s.end("failed", f"Signing in to {name} didn't work ({type(e).__name__}).")
        finally:
            if s.new and not done:
                await self._forget(s.row)

    async def _forget(self, row: dict) -> None:
        """Signs out of an app that wasn't saved."""
        self.challenges.pop(row["id"], None)
        try:
            await self.sign_out(row)
        except Exception:  # noqa: BLE001 - there may be nothing to sign out of
            pass

    async def close(self, app_id: str) -> None:
        if c := self.live.pop(app_id, None):
            c.stop.set()
            if c.task:
                if not c.client:  # still opening, so it isn't waiting for `stop`
                    c.task.cancel()
                await asyncio.wait([c.task], timeout=5)

    async def close_all(self) -> None:
        await asyncio.gather(*(self.close(i) for i in list(self.live)))

    async def sign_out(self, row: dict) -> None:
        """Removes the app's sign-in, unless another app uses the same one."""
        with connect() as db:
            others = {r["url"] for r in db.execute("SELECT url FROM apps WHERE auth = 'oauth' AND id != ?", (row["id"],))}
        if row["url"] in others:
            return
        revoke = True
        if row["url"] in GOOGLE_SCOPES:  # revoking one sign-in at Google ends those of all its apps
            others |= {s.row["url"] for s in self.sign_ins.values() if s.unfinished()}
            revoke = not any(url in GOOGLE_SCOPES for url in others)
        await _for_server(self._auth(row["url"]), row["url"]).delete_tokens(revoke=revoke)

    async def set_google_client(self, client_id: str, client_secret: str) -> None:
        """Saves the client. Sign-ins belong to a client, so those of another one are ended first."""
        if google_client().get("client_id", client_id) != client_id:
            tasks = [s.task for s in self.sign_ins.values() if s.task and s.row["url"] in GOOGLE_SCOPES]
            self.cancel_sign_ins(lambda s: s.row["url"] in GOOGLE_SCOPES)
            if tasks:
                await asyncio.wait(tasks)  # they may be saving a sign-in
            await asyncio.gather(*(self.close(i) for i, c in list(self.live.items()) if c.row["url"] in GOOGLE_SCOPES))
            revoked = False
            for url in GOOGLE_SCOPES:  # revoking one is enough, and an app without a sign-in has nothing to revoke
                revoked |= await _for_server(self._auth(url), url).delete_tokens(revoke=not revoked)
        save_google_client(client_id, client_secret)
        for url in GOOGLE_SCOPES:  # after a refused secret, the SDK waits before it tries again, even with a new one
            user = _for_server(self._auth(url), url)
            with suppress(OAuthError):  # connecting the app shows what is still wrong
                failure = (await user.status()).failure
                if failure and failure.error_code == "invalid_client":
                    await user.refresh()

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

    def can_always_allow(self, app_id: str, tool: str) -> bool:
        """Whether this tool may ever run without the user. Of Google's, only those that change nothing, as far as is
        known now: an app that isn't open, or a tool that doesn't say so, always asks."""
        c = self.live.get(app_id)
        if c:
            url = c.row["url"]
        else:
            with connect() as db:
                row = db.execute("SELECT url FROM apps WHERE id = ?", (app_id,)).fetchone()
            url = row and row["url"]
        if url not in GOOGLE_SCOPES:
            return True
        return bool(c and c.client) and _only_reads(c, tool)

    def allowed(self, app_id: str, tool: str) -> bool:
        c = self.live.get(app_id)
        return bool(c) and tool in json.loads(c.row["always_allow"]) and self.can_always_allow(app_id, tool)

    def allow_always(self, app_id: str, tool: str) -> None:
        if not self.can_always_allow(app_id, tool):
            return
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

    def answer(self, call_id: str, decision: str, browser: str = "") -> bool:
        future = self.approvals.get(call_id)
        if not future or future.done():
            return False
        if browser:
            self.browsers[call_id] = browser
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
            return f"The tool didn't finish within 5 minutes{_may_have_happened(c, tool)}", True
        except ConnectionClosedError as e:
            if self.live.get(app_id) is c:  # it ended by itself, so the next call opens it again
                await self.close(app_id)
            return f"The tool failed: {_reason(e)}{_may_have_happened(c, tool)}", True
        except Exception as e:  # noqa: BLE001 - a failed tool is reported to the model, not raised
            needed = _innermost(e)
            if c.row["url"] in GOOGLE_SCOPES and isinstance(needed, AuthorizationRequiredError) and needed.reason == "insufficient_scope":
                return (
                    f"The tool failed: Google says that Index has no right to do this in {c.row['name']}. If you left out a "
                    f"permission when you signed in, remove {c.row['name']} under Apps and add it again."
                ), True
            if self._sign_in_ended(c.row, needed):
                message = self._ask_to_sign_in(c.row, needed)
                if needed.reason != "insufficient_scope":  # then its other tools still work
                    c.error = message
                    c.stop.set()
                return message, True
            return f"The tool failed: {_explain(c.row, e)}{_may_have_happened(c, tool) if _no_answer(needed) else ''}", True
        return _text(result), bool(result.is_error)
