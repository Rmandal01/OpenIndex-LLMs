"""Apps: MCP servers that agents can call tools on.

Each connected app is held open by its own background task, because the SDK's client must be entered and exited in
the same task. Calls from request handlers go through that open client.
"""

import asyncio
import hashlib
import json
import re
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx2
import keyring
from keyring.errors import KeyringError
from mcp import Client, ConnectionClosedError, MCPError, RequestTimeoutError
from mcp.client.oauth import (
    AuthContext,
    AuthorizationFailedError,
    AuthorizationRequiredError,
    AuthorizationServerMetadata,
    BearerAuth,
    BrowserAuth,
    Challenge,
    Discovery,
    FileOAuthStore,
    GrantContext,
    OAuthApp,
    OAuthError,
    OAuthSteps,
    PreRegistrationRequiredError,
    RegisteredClient,
    ServerSettings,
    StepContext,
    Tokens,
    UserAuth,
    issuer_hash,
)
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import MCP_DEFAULT_SSE_READ_TIMEOUT, MCP_DEFAULT_TIMEOUT
from mcp_types import INTERNAL_ERROR, MISSING_REQUIRED_CLIENT_CAPABILITY, PARSE_ERROR

from .. import limits
from ..database.db import connect, data_dir
from ..providers import shared
from ..providers.base import Tool

SERVICE = "Index"
CONNECT_TIMEOUT = 330  # long enough to sign in through the browser (the SDK waits up to 300 s)
REPLY_WAIT = 20  # how long a reply waits for its apps to open
CALL_TIMEOUT = 300
SIGN_IN_TIMEOUT = 600  # for the user, at the app's own sign-in page
SIGN_IN_KEPT = 300  # how long the page can still ask how a sign-in ended
USER = "local"  # the SDK keeps sign-ins per user, and Index has one
UNCONFIRMED = "This action requires user confirmation, which this client does not support."  # Google's own words
NOT_CONFIRMED = (
    "Nothing was done. {} wants the user to confirm this step to Google itself, and Index can't show them that question yet. There is no "
    "card or question waiting for them. Don't try this another way. Tell the user that it wasn't done, and why."
)
NO_GOOGLE_CLIENT = "Enter your Google client ID and secret first."
MAX_RESULT = 20_000  # characters of a tool result kept for the model and the transcript
CUT_OFF = "\n[Index cut this result off here. There is more that you haven't seen. If that matters, read the rest or say that it's missing.]"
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
GOOGLE_URLS = {re.match(r"https://([a-z]+)mcp\.", url)[1]: url for url in GOOGLE_SCOPES}
NOTHING_GRANTED = "Google gave Index no permission for any app. Sign in again, and tick what Index may use."
NO_CONSENT = "Read and accept the text about Google first. You find it under Connect models > Apps."
CONSENT = 1  # the version of the text about Google that the page shows. A higher number asks everyone again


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
    """The `client_id` and `client_secret` that the user made at Google, or nothing. The owner's come first."""
    if limits.current.google_client:
        return limits.current.google_client
    raw = keyring.get_password(SERVICE, "google-client")
    return json.loads(raw) if raw else {}


def save_google_client(client_id: str, client_secret: str) -> None:
    keyring.set_password(SERVICE, "google-client", json.dumps({"client_id": client_id, "client_secret": client_secret}))


def is_offered(url: str) -> bool:
    """Whether the app may be used at all. Without limits, every app may."""
    if not limits.current.limited:
        return True
    if limits.current.guest:
        return False
    if url in {GOOGLE_URLS[name] for name in limits.current.google_apps}:
        return True
    host = limits.host_of(url)
    return url not in GOOGLE_SCOPES and host != "googleapis.com" and not host.endswith(".googleapis.com")


def has_consent() -> bool:
    """Whether the user agreed to the text about Google, which only an Index with limits asks for. It names the apps on
    offer and the AI, so another AI or an app that was added since then needs a new yes."""
    if not limits.current.limited:
        return True
    with connect() as db:
        row = db.execute("SELECT value FROM settings WHERE key = 'google_consent'").fetchone()
    agreed = json.loads(row["value"]) if row else None
    if not isinstance(agreed, dict) or agreed["version"] != CONSENT or agreed["ai"] != included_ai():
        return False
    return set(limits.current.google_apps) <= set(agreed["apps"])


def included_ai() -> str | None:
    """The name of the AI that the owner pays for, which gets all that agents read in Google's apps."""
    return limits.current.provider.name if limits.current.provider else None


def save_consent() -> None:
    with connect() as db:
        at = datetime.now(UTC).isoformat(timespec="seconds")
        value = json.dumps({"version": CONSENT, "apps": limits.current.google_apps, "ai": included_ai(), "at": at})
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('google_consent', ?)", (value,))


def _scopes(url: str) -> list[str]:
    """What the user is asked to allow. Reading all of Drive only where the owner offers Drive itself."""
    all_files = "https://www.googleapis.com/auth/drive.readonly"
    without = limits.current.limited and "drive" not in limits.current.google_apps
    return [s for s in GOOGLE_SCOPES[url] if not (without and s == all_files)]


# The user signs in to Google once, for all of its apps on offer. That sign-in is stored under Google's own address, and
# is the only place with a refresh token. Each app's server gets access tokens that are good for its own scopes only: the
# SDK asks for them with the refresh token, and keeps them under an `account` that belongs to this one sign-in. So a token
# of an earlier sign-in, which may have been to another Google account, is never used again.


def _google() -> str:
    return f"{GOOGLE}/"


def _is_google(url: str) -> bool:
    return url in GOOGLE_SCOPES or url == _google()


def prefix(name: str) -> str:
    """What the names of an app's tools begin with."""
    start = re.sub(r"[^a-zA-Z0-9]+", "_", name).strip("_")[:20] or "app"
    return f"app_{start}" if start[0].isdigit() else start  # Gemini refuses names that start with a digit


def offered_google() -> list[str]:
    return [url for url in GOOGLE_SCOPES if is_offered(url)]


async def google_sign_in() -> Tokens | None:
    """The user's sign-in, which may have ended at Google."""
    if not google_client():
        return None
    tokens = await OAuthApp("Index", store=_oauth_store(), server_settings=_server_settings).auth(_google(), user_id=USER).get_tokens()
    mine = tokens and tokens.client and tokens.client.client_id == google_client()["client_id"]
    return tokens if mine and tokens.refresh_token else None


def _account(tokens: Tokens) -> str:
    return hashlib.sha256(tokens.refresh_token.encode()).hexdigest()


def is_granted(url: str, tokens: Tokens | None) -> bool:
    """Whether the user allowed all that this app needs. They can leave out single permissions at Google."""
    return bool(tokens) and set(_scopes(url)) <= set(tokens.scopes)


async def _google_grant(ctx: GrantContext) -> dict[str, str]:
    tokens = await google_sign_in()
    if not tokens or _account(tokens) != ctx.account:
        raise AuthorizationRequiredError("The sign-in at Google has ended", reason="no_tokens")
    return {"grant_type": "refresh_token", "refresh_token": tokens.refresh_token}


async def _server_settings(context: AuthContext) -> ServerSettings | None:
    url = context.server_url
    if not _is_google(url):
        return None
    if not (client := google_client()):
        raise OAuthError(NO_GOOGLE_CLIENT, reason="invalid_settings")
    settings = ServerSettings(
        client=RegisteredClient(issuer=GOOGLE, **client),
        # Given here, because the metadata that Google's servers point to when they refuse a call is missing or wrong.
        issuer=GOOGLE,
        token_params={"resource": None},  # Google doesn't know it
    )
    if url == _google():
        return replace(
            settings, scopes=list(dict.fromkeys(s for u in offered_google() for s in _scopes(u))),
            # Without these, Google gives no refresh token, and the user has to sign in every hour.
            authorization_params={"access_type": "offline", "prompt": "consent", "resource": None},
        )
    if context.account:
        return replace(settings, scopes=_scopes(url), grant=_google_grant)
    return settings  # only to end a sign-in from the time when each app had its own


class _Steps(OAuthSteps):
    google: AuthorizationServerMetadata | None = None

    async def discover(self, ctx: StepContext, /) -> Discovery:
        if not _is_google(ctx.server_url):
            return await super().discover(ctx)
        # An agent's call must not lead to Google asking the user for more rights, so their lists stay as they are.
        if ctx.challenge and ctx.challenge.insufficient_scope:
            raise AuthorizationRequiredError("Google wants more rights", reason="insufficient_scope")
        if not self.google:  # the same for all
            url = next(iter(GOOGLE_SCOPES))
            ctx = replace(ctx, server_url=url, challenge=None, settings=replace(ctx.settings, resource=url))
            self.google = (await super().discover(ctx)).authorization_server
        return Discovery(authorization_server=self.google, resource=ctx.server_url)

    async def request_tokens(self, ctx: StepContext, *args: Any, **params: str | None) -> Tokens:
        try:
            return await super().request_tokens(ctx, *args, **params)
        except OAuthError as e:
            if _is_google(ctx.server_url) and e.error_code == "invalid_grant":
                raise AuthorizationRequiredError("The sign-in at Google has ended", reason="ended") from None
            raise


@asynccontextmanager
async def _limited_transport(url: str, auth: UserAuth | BearerAuth | None) -> AsyncIterator[Any]:
    """What `Client` does with an address, but with our own HTTP client."""
    timeout = httpx2.Timeout(MCP_DEFAULT_TIMEOUT, read=MCP_DEFAULT_SSE_READ_TIMEOUT)
    async with limits.http2_client(auth=auth, timeout=timeout) as http, streamable_http_client(url, http_client=http) as streams:
        yield streams


def _oauth() -> BrowserAuth:
    """Sign-in through this computer's browser."""
    return BrowserAuth("Index", store=_oauth_store(), server_settings=_server_settings, steps=_Steps())


def _for_server(auth: BrowserAuth | UserAuth, url: str) -> UserAuth:
    return auth.for_server(url) if isinstance(auth, BrowserAuth) else auth


def _not_granted(name: str) -> str:
    return f"Google didn't give Index all permissions for {name}. Connect Google again under Apps, and tick everything for {name}."


def _innermost(e: BaseException) -> BaseException:
    """The SDK often wraps exceptions in groups."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


def _reason(e: BaseException) -> str:
    e = _innermost(e)
    if isinstance(e, FileNotFoundError):
        return "the command wasn't found. Check that it is installed."
    if isinstance(e, httpx2.TimeoutException):
        return "it didn't answer in time"
    if isinstance(e, httpx2.ConnectError) and "certificate" not in str(e).lower():
        return "it can't be reached. It may be down, or there is no internet connection"
    if isinstance(e, ConnectionClosedError):
        return "the connection to it was lost"
    return str(e) or type(e).__name__


def _explain(row: dict, e: BaseException) -> str:
    e = _innermost(e)
    if _is_google(row["url"]) and isinstance(e, OAuthError) and e.error_code in ("invalid_client", "deleted_client"):
        if limits.current.google_client:
            return "Google refused this Index's own client. Only the owner of this Index can fix that."
        return "Google refused the client ID or secret. Under Apps, choose “Replace the client ID and secret”."
    if row["url"] in GOOGLE_SCOPES and isinstance(e, AuthorizationRequiredError) and e.reason == "not_granted":
        return _not_granted(row["name"])
    return _reason(e)


def _unconfirmed(e: BaseException) -> bool:
    """Whether Google refused a call, before doing anything, because its question to the user can't be shown."""
    if not isinstance(e, MCPError):
        return False
    needs = e.data.get("requiredCapabilities") if e.code == MISSING_REQUIRED_CLIENT_CAPABILITY and isinstance(e.data, dict) else None
    return isinstance(needs, dict) and "elicitation" in needs or UNCONFIRMED in str(e)


def cut(text: str) -> str:
    return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + CUT_OFF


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


def _data(result: Any) -> dict | None:
    """What a tool answered, for Index itself."""
    found = result.structured_content
    with suppress(ValueError):
        found = found or json.loads(_text(result))
    return found if isinstance(found, dict) else None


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
        if limits.current.limited:
            return Client(_limited_transport(row["url"], auth))
        return Client(row["url"], auth=auth)

    async def run(self, oauth: BrowserAuth | UserAuth | Callable[[dict], Awaitable[UserAuth]] | None) -> None:
        try:
            if oauth and self.row["url"] in GOOGLE_SCOPES:
                oauth = await oauth(self.row)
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
        self.to_sign_in: dict[str, str] = {}  # what was said about an app when a new sign-in would help
        self.live: dict[str, Connection] = {}
        self.approvals: dict[str, asyncio.Future[str]] = {}
        self.kinds: dict[str, str] = {}  # of the questions in `approvals` that an older page shows only a part of
        self.browsers: dict[str, str] = {}  # the browser that agreed to connect an app, by the call that asked
        self.locks: dict[str, asyncio.Lock] = {}
        self.opening: dict[str, asyncio.Task[Connection]] = {}
        self._oauth: BrowserAuth | None = None
        self._oauth_app: OAuthApp | None = None
        self.google_lock = asyncio.Lock()  # for whatever starts or ends the sign-in at Google
        self.google_ended = False  # whether Google said so. The sign-in itself stays, so that the user can still remove it

    def _auth(self, url: str, account: str | None = None) -> BrowserAuth | UserAuth:
        if not self.hosted and not account:
            self._oauth = self._oauth or _oauth()
            return self._oauth
        # Without a handler, a chat or routine that finds a sign-in expired gets an error. Only `sign_in` starts one.
        self._oauth_app = self._oauth_app or OAuthApp(
            "Index", store=_oauth_store(), redirect_uri=self.origin + CALLBACK, server_settings=_server_settings,
            steps=_Steps(), http_client_factory=limits.http2_client if limits.current.limited else None,
        )
        return self._oauth_app.auth(url, user_id=USER, account=account)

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
        error = c.error if c else None
        return {"state": "error" if error else "idle", "error": error, "tools": [],
                **({"sign_in_needed": True} if error and self.sign_in_helps(app_id, error) else {})}

    async def connect(self, app_id: str) -> Connection:
        """Opens the app if it isn't open. Raises AppError if it can't be reached."""
        from . import computer  # it imports this module

        async with self.locks.setdefault(app_id, asyncio.Lock()):
            c = self.live.get(app_id)
            if c and c.client and not c.task.done() and not c.stop.is_set():
                return c
            with connect() as db:
                row = db.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
            if not row:
                raise AppError("This app was removed")
            if limits.current.guest:
                raise AppError(f"Apps {limits.NOT_FOR_GUESTS}")
            if self.hosted and row["transport"] == "stdio" and computer.execution() == "never":
                if limits.current.limited:
                    raise AppError(f"{row['name']} runs a program on the server. {computer.LOCKED}")
                raise AppError(f"{row['name']} runs a program on the server. Allow commands in Settings first.")
            if row["transport"] == "http" and not is_offered(row["url"]):
                raise AppError(f"{row['name']} {limits.NOT_HERE}")
            if row["url"] in GOOGLE_SCOPES and not has_consent():  # the text may have changed since the sign-in
                raise AppError(NO_CONSENT)
            if row["url"] in GOOGLE_SCOPES and limits.current.limited:  # before anything is read, so it can't be missed
                shared.mark_google_used()
            if row["transport"] == "http" and (reason := limits.refused(row["url"])):
                raise AppError(f"Couldn't connect to {row['name']}. {reason}")
            auth = None
            if row["auth"] == "oauth":
                try:
                    if row["url"] in GOOGLE_SCOPES and not google_client():
                        raise AppError(NO_GOOGLE_CLIENT)
                    auth = self._google_auth if row["url"] in GOOGLE_SCOPES else self._auth(row["url"])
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
                    raise (NeedsSignIn if self.hosted else AppError)(c.error)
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
        if row["auth"] != "oauth" or not self.hosted and not _is_google(row["url"]):
            return False
        refused = _is_google(row["url"]) and isinstance(e, OAuthError) and e.reason == "new_token_rejected"
        return refused or isinstance(e, AuthorizationRequiredError)  # a wrong token raises it too

    def sign_in_helps(self, app_id: str, result: str) -> bool:
        """Whether a call or an app failed with this because the user has to sign in again."""
        return self.to_sign_in.get(app_id) == result

    def _ask_to_sign_in(self, row: dict, e: OAuthError) -> str:
        message = self._how_to_sign_in(row, e)
        self.to_sign_in.pop(row["id"], None)
        if row["url"] not in GOOGLE_SCOPES or e.reason not in ("token_rejected", "new_token_rejected"):  # those have another cause
            self.to_sign_in[row["id"]] = message
        return message

    def _how_to_sign_in(self, row: dict, e: OAuthError) -> str:
        if self.hosted:  # else opening the app again starts the sign-in
            self.challenges[row["id"]] = getattr(e, "challenge", None)
        if row["url"] in GOOGLE_SCOPES and e.reason == "not_granted":
            return _not_granted(row["name"])
        if row["url"] in GOOGLE_SCOPES and e.reason not in ("token_rejected", "new_token_rejected"):
            self.google_ended = True
            return "Sign in to Google again, under Apps."
        if row["url"] in GOOGLE_SCOPES:
            if limits.current.google_client:
                return f"Google refused {row['name']} even with a new token. Tell the owner of this Index, who set up its client at Google."
            return (
                f"Google refused {row['name']} even with a new token. One possible cause: your client at Google doesn't have "
                "“Use this client for an AI-powered agent” turned on. Check that, then sign in again, under Apps."
            )
        return f"Sign in to {row['name']} again, under Apps."

    async def sign_in(self, row: dict, browser: str, new: bool = False) -> dict:
        """Starts a sign-in, and returns what the user's page needs for it. Only the user may cause this."""
        if len(browser) < 20:
            raise AppError(f"Reload the page, then sign in to {row['name']}.")
        google = _is_google(row["url"])
        if google and not has_consent():
            raise AppError(NO_CONSENT)
        now = time.monotonic()
        self.sign_ins = {k: s for k, s in self.sign_ins.items() if now < s.ends + SIGN_IN_KEPT}
        self.cancel_sign_ins(lambda s: s.row["id"] == row["id"] or google and _is_google(s.row["url"]))
        s = SignIn(row, new, browser)
        try:
            if google:  # the user may choose another account now, and then nothing could end the earlier sign-in
                await self._close_google()
                async with self.google_lock:
                    await self._end_google()
                request = await self._auth(_google()).start_authorization(session_id=browser)
            else:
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
            if _is_google(s.row["url"]):
                async with self.google_lock:
                    await self._oauth_app.finish_authorization(callback_url, user_id=USER, session_id=s.browser)
                    self.google_ended = False
                    if app_id == "google" or s.new and not self._google_rows():
                        await self._add_google(but=s.row["url"])
                await self._close_google()  # what was opened meanwhile has no sign-in
            else:
                await self._oauth_app.finish_authorization(callback_url, user_id=USER, session_id=s.browser)
            self.challenges.pop(app_id, None)
            if app_id == "google":
                if not self._google_rows():
                    raise AppError(NOTHING_GRANTED)
            elif s.new:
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

    async def sign_out(self, row: dict) -> bool:
        """Removes the sign-in of an app that was removed, unless another app uses the same one. Returns whether it should
        have ended at the app's side too, but didn't."""
        if _is_google(row["url"]):
            async with self.google_lock:
                return not self._google_rows(row["id"]) and await self._end_google()
        with connect() as db:
            others = {r["url"] for r in db.execute("SELECT url FROM apps WHERE auth = 'oauth' AND id != ?", (row["id"],))}
        if row["url"] in others:
            return False
        user = _for_server(self._auth(row["url"]), row["url"])
        signed_in = await user.get_tokens() is not None
        return not await user.delete_tokens() and signed_in

    # Google

    def _google_rows(self, but: str = "") -> list[dict]:
        with connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM apps WHERE id != ?", (but,)) if r["url"] in GOOGLE_SCOPES]

    async def _google_auth(self, row: dict) -> UserAuth:
        """What signs the requests to one of Google's servers. They open, and list their tools, without a sign-in, so this
        makes sure that there is one."""
        for last in (False, True):
            tokens = await google_sign_in()
            try:
                if not tokens or self.google_ended and not self.hosted:
                    raise AuthorizationRequiredError(reason="no_tokens")
                if not is_granted(row["url"], tokens):
                    raise AuthorizationRequiredError(reason="not_granted")
                user = self._auth(row["url"], _account(tokens))
                await user.get_access_token()
                return user
            except AuthorizationRequiredError as e:
                if self.hosted or last or e.reason == "not_granted":  # hosted, only `sign_in` starts one
                    raise
            async with self.google_lock:
                now = await google_sign_in()
                if (now and _account(now)) == (tokens and _account(tokens)):  # else it was done for another app meanwhile
                    await self._authorize_google(add_all=not tokens and not self._google_rows(row["id"]))
        raise AssertionError

    async def google_token(self, app_id: str) -> str:
        """An access token for one of Google's own APIs, with what the user allowed for this app."""
        with connect() as db:
            row = db.execute("SELECT * FROM apps WHERE id = ?", (app_id,)).fetchone()
        if not row or row["url"] not in GOOGLE_SCOPES:
            raise AppError("This app was removed.")
        try:
            return await (await self._google_auth(dict(row))).get_access_token()
        except Exception as e:  # noqa: BLE001 - as when an app is opened
            needed = _innermost(e)
            raise AppError(self._ask_to_sign_in(dict(row), needed) if self._sign_in_ended(dict(row), needed) else _explain(dict(row), e)) from None

    async def _authorize_google(self, add_all: bool) -> None:
        """Signs in through this computer's browser."""
        await self._end_google()
        await _for_server(self._auth(_google()), _google()).authorize()
        self.google_ended = False
        if add_all:
            await self._add_google()

    async def _add_google(self, but: str = "") -> None:
        """Puts the apps that the user allowed in Index. No agent may use them until the user turns them on for it."""
        from .connect_app import APPS  # it imports this module

        tokens, there = await google_sign_in(), {r["url"] for r in self._google_rows()} | {but}
        with connect() as db:
            db.executemany(
                "INSERT INTO apps (id, name, transport, url, auth) VALUES (?, ?, 'http', ?, 'oauth')",
                [(str(uuid4()), name, url) for name, url in APPS.items() if url in offered_google() and url not in there and is_granted(url, tokens)],
            )

    async def _end_google(self) -> bool:
        """Ends the sign-in, here and at Google. Returns whether Google may still have it."""
        user = _for_server(self._auth(_google()), _google())
        try:
            tokens = await user.get_tokens()
        except OAuthError:  # the client is gone, but whatever is here can still be deleted
            ended = [await _for_server(self._auth(url), url).delete_tokens() for url in (_google(), *GOOGLE_SCOPES)]
            return not any(ended)
        if tokens:
            for url in GOOGLE_SCOPES:
                await self._auth(url, _account(tokens)).delete_tokens(revoke=False)
        ended = [await user.delete_tokens()] if tokens else []
        for url in GOOGLE_SCOPES:  # from the time when each app had its own
            old = _for_server(self._auth(url), url)
            if await old.get_tokens():
                ended.append(await old.delete_tokens())
        return bool(ended) and not any(ended)  # ending one ends all that the user has with this client

    async def connect_google(self, browser: str) -> dict | None:
        """The user signs in, for all apps on offer. Returns what their page needs for that, when hosted."""
        if not google_client():
            raise AppError(NO_GOOGLE_CLIENT)
        if not offered_google():
            raise AppError(f"Google {limits.NOT_HERE}")
        if self.hosted:
            return await self.sign_in({"id": "google", "name": "Google", "url": _google(), "auth": "oauth"}, browser, new=True)
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT), self.google_lock:
                await self._close_google()
                await self._authorize_google(add_all=True)
                if not self._google_rows():
                    await self._end_google()
                    raise AppError(NOTHING_GRANTED)
        except TimeoutError:
            raise AppError("You didn't finish signing in to Google in time.") from None
        except OAuthError as e:
            raise AppError(f"Couldn't sign in to Google: {_explain({'url': _google()}, e)}") from None
        return None

    async def google_covers(self, url: str) -> list[str]:
        """The names of the apps that the user signs in for, if connecting this one leads to Google's page."""
        from .connect_app import APPS  # it imports this module

        if url not in GOOGLE_SCOPES or is_granted(url, await google_sign_in()) and not self.google_ended:
            return []
        return [name for name, u in APPS.items() if u in offered_google()]

    async def google_status(self) -> dict:
        tokens = await google_sign_in()
        return {"signed_in": bool(tokens) and not self.google_ended, "missing": [u for u in offered_google() if tokens and not is_granted(u, tokens)]}

    async def _close_google(self) -> None:
        for row in self._google_rows():
            self.challenges.pop(row["id"], None)
            await self.close(row["id"])

    async def disconnect_google(self) -> bool:
        """Ends the sign-in, also if no app is left that uses it."""
        self.cancel_sign_ins(lambda s: _is_google(s.row["url"]))
        await self._close_google()
        async with self.google_lock:
            return await self._end_google()

    async def set_google_client(self, client_id: str, client_secret: str) -> None:
        """Saves the client. A sign-in belongs to a client, so that of another one is ended first."""
        tokens = None
        if google_client().get("client_id", client_id) != client_id:
            tasks = [s.task for s in self.sign_ins.values() if s.task and _is_google(s.row["url"])]
            self.cancel_sign_ins(lambda s: _is_google(s.row["url"]))
            if tasks:
                await asyncio.wait(tasks)  # they may be saving a sign-in
            await self.disconnect_google()
        else:
            tokens = await google_sign_in() if google_client() else None
        save_google_client(client_id, client_secret)
        for url in GOOGLE_SCOPES if tokens else ():  # after a refused secret, the SDK waits before it tries again, even with a new one
            await self._auth(url, _account(tokens)).delete_tokens(revoke=False)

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
                with connect() as db:
                    row = db.execute("SELECT auth, url FROM apps WHERE id = ?", (app_id,)).fetchone()
                may_ask = row and row["auth"] == "oauth" and row["url"] not in GOOGLE_SCOPES and not self.hosted
                opened[app_id] = (f"It didn't answer within {REPLY_WAIT} seconds. "
                                  + ("If a page to sign in opened in your browser, finish that first. " if may_ask else "")
                                  + "Send another message to try again.")
            elif isinstance(e := task.exception(), AppError):
                opened[app_id] = str(e)
            else:
                opened[app_id] = task.result()
        return opened

    async def tools_for(
        self, app_ids: list[str]
    ) -> tuple[list[Tool], dict[str, tuple[str, str, str]], list[tuple[str, str, str]]]:
        """The tools of these apps, named so the model can tell them apart, a map back to (app id, app name, tool),
        and the (name, reason, app id) of each app that couldn't be opened."""
        if not app_ids:
            return [], {}, []
        tools, route, missing = [], {}, []
        with connect() as db:
            names = dict(db.execute("SELECT id, name FROM apps").fetchall())
        for app_id, c in (await self._open(app_ids)).items():
            if isinstance(c, str):
                missing.append((names.get(app_id, "App"), c, app_id))
                continue
            for t in c.tools:
                name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{prefix(c.row['name'])}__{t.name}")[:64]
                while name in route:
                    name = name[:60] + secrets.token_hex(2)
                route[name] = (app_id, c.row["name"], t.name)
                tools.append(Tool(name, t.description or "", t.input_schema or {"type": "object", "properties": {}}))
        return tools, route, missing

    def url(self, app_id: str) -> str | None:
        if c := self.live.get(app_id):
            return c.row["url"]
        with connect() as db:
            row = db.execute("SELECT url FROM apps WHERE id = ?", (app_id,)).fetchone()
        return row and row["url"]

    def only_reads(self, app_id: str, tool: str) -> bool:
        c = self.live.get(app_id)
        return bool(c and c.client) and _only_reads(c, tool)

    def destroys(self, app_id: str, tool: str) -> bool:
        """Whether the app itself says that this tool may delete or overwrite something."""
        c = self.live.get(app_id)
        return bool(c) and any(t.name == tool and t.annotations and t.annotations.destructive_hint is True for t in c.tools)

    def claims(self, app_id: str, tool: str) -> str | None:
        """What the app itself says about a tool, for the question to repeat as its words. It changes nothing else."""
        return "says_deletes" if self.destroys(app_id, tool) else "says_reads" if self.only_reads(app_id, tool) else None

    def can_always_allow(self, app_id: str, tool: str) -> bool:
        """Whether the user may allow this tool for good. Of Google's, only those that change nothing, as far as is
        known now: an app that isn't open, or a tool that doesn't say so, can't be."""
        return self.url(app_id) not in GOOGLE_SCOPES or self.only_reads(app_id, tool)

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

    def expect(self, call_id: str, kind: str | None = None) -> asyncio.Future[str]:
        """Gets ready for the answer to an approval request. Call it before asking, so no answer can be missed.
        With a `kind`, only a page that knows this kind of question can allow it, see `shows`."""
        if call_id in self.approvals:
            raise ValueError("an approval with this id is already waiting")
        future = self.approvals[call_id] = asyncio.get_running_loop().create_future()
        if kind:
            self.kinds[call_id] = kind
        return future

    async def ask(self, call_id: str) -> str:
        """Waits for the user's answer to an approval request: 'allow', 'always' or 'deny'."""
        try:
            return await self.approvals[call_id]
        finally:
            self.approvals.pop(call_id, None)
            self.kinds.pop(call_id, None)

    def shows(self, call_id: str, shown: str | None) -> bool:
        """Whether a page that says it showed `shown` had all of this question. True if it isn't waiting any more."""
        future = self.approvals.get(call_id)
        return not future or future.done() or self.kinds.get(call_id) in (None, shown)

    def answer(self, call_id: str, decision: str, browser: str = "") -> bool:
        future = self.approvals.get(call_id)
        if not future or future.done():
            return False
        if browser:
            self.browsers[call_id] = browser
        future.set_result(decision)
        return True

    async def call(self, app_id: str, tool: str, args: dict, kept: list[dict] | None = None) -> tuple[str, bool]:
        """Runs a tool. Returns (result text, whether it failed). If it worked, `kept` gets the answer as data."""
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
            if c.row["url"] in GOOGLE_SCOPES and isinstance(needed, OAuthError) and needed.reason in ("insufficient_scope", "scope_not_granted"):
                return f"The tool failed: Google says that Index has no right to do this in {c.row['name']}.", True
            if c.row["url"] in GOOGLE_SCOPES and _unconfirmed(needed):
                return NOT_CONFIRMED.format(c.row["name"]), True
            if self._sign_in_ended(c.row, needed):
                message = self._ask_to_sign_in(c.row, needed)
                if needed.reason != "insufficient_scope":  # then its other tools still work
                    c.error = message
                    c.stop.set()
                return message, True
            return f"The tool failed: {_explain(c.row, e)}{_may_have_happened(c, tool) if _no_answer(needed) else ''}", True
        if kept is not None and not result.is_error and (data := _data(result)):
            kept.append(data)
        text = _text(result)
        if result.is_error and c.row["url"] in GOOGLE_SCOPES and UNCONFIRMED in text:
            return NOT_CONFIRMED.format(c.row["name"]), True
        return text, bool(result.is_error)
