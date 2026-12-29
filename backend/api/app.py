"""HTTP API for the interface. Bound to localhost, and every call needs the per-launch token."""

import getpass
import json
import secrets
from base64 import b64encode
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from sqlite3 import Connection
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zoneinfo import available_timezones

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from keyring.errors import KeyringError
from pydantic import BaseModel, Field, StringConstraints, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import limits
from ..core import alone, computer, connect_app, files
from ..core.apps import (
    CONSENT, GOOGLE_SCOPES, GOOGLE_URLS, AppError, Apps, SignIn, delete_secret, google_client, has_consent, included_ai, offered_google, save_consent, save_secret,
)
from ..core.chat import TurnError
from ..core.routines import Scheduler
from ..core.runs import Runs
from ..database.db import connect, data_dir, migrate
from ..limits import Limits
from ..providers import registry, shared
from ..providers.base import ProviderError
from . import hosted as hosting
from . import library, memory, review, routines, skills

DIST = Path(__file__).parents[2] / "apps" / "frontend" / "dist"
CSP = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
NO_STORE = {"Cache-Control": "no-store"}  # chats must not end up in the browser's cache on disk

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Head = Literal["small", "capsule", "big", "block", "pebble", "drop", "dome", "loaf"]
Body = Literal["mountain", "column", "square", "longneck", "slight", "shrug", "taper"]
Mood = Literal[
    "neutral", "calm", "warm", "curious", "unsure", "delighted", "startled", "angry", "deflated", "docile", "disdainful"
]


class ProviderIn(BaseModel):
    name: Name
    kind: Literal["openai", "anthropic"]
    base_url: str
    key: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


class AgentIn(BaseModel):
    name: Name
    instructions: Annotated[str, StringConstraints(max_length=50_000)] = ""
    head: Head
    body: Body
    hue: int = 0
    mood: Mood = "neutral"
    pinned: bool = False
    group_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] = ""
    apps: Annotated[list[str], Field(max_length=20)] = []
    apps_off: Annotated[list[str], Field(max_length=20)] | None = None  # of Google's. Without it, those taken out of `apps`
    provider_id: str | None = None
    model: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""


Arg = Annotated[str, StringConstraints(max_length=2000)]
Browser = Annotated[str, StringConstraints(max_length=100)]  # ties a hosted app's sign-in to the browser it began in


class AppIn(BaseModel):
    name: Name
    transport: Literal["stdio", "http"]
    command: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    args: Annotated[list[Arg], Field(max_length=50)] = []
    env: Annotated[dict[Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")], Arg], Field(max_length=50)] = {}
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    auth: Literal["none", "token", "oauth"] = "none"
    token: Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)] = ""
    browser: Browser = ""


class ConnectIn(BaseModel):
    browser: Browser = ""


class GoogleClientIn(BaseModel):
    client_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    client_secret: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""


class ConsentIn(BaseModel):
    version: int
    apps: list[str]  # the names of those on offer, as the page got them, like `ai`
    ai: str | None = None


class BrowserIn(BaseModel):
    browser: Browser = ""


class SignInCallback(BaseModel):
    browser: Browser
    path: Annotated[str, StringConstraints(max_length=200, pattern=r"^/oauth/[0-9a-f]{32}/callback$")]
    query: Annotated[str, StringConstraints(max_length=20_000)]


class AppPatch(BaseModel):
    always_allow: Annotated[list[Arg], Field(max_length=500)]


class Decision(BaseModel):
    decision: Literal["allow", "always", "deny"]
    browser: Browser = ""  # when the call connects an app
    shown: Literal["mail", "batch", "routine"] | None = None  # what the page showed whole. A tab from before an update says nothing


class ConversationIn(BaseModel):
    agent_id: str | None = None
    agent_ids: list[str] | None = None  # makes it a group chat, lead first
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""


class BranchIn(BaseModel):
    message_id: str  # the last one to copy, a reply


class MembersIn(BaseModel):
    agent_ids: list[str]


class AgentPatch(BaseModel):
    pinned: bool | None = None
    hidden: bool | None = None
    group_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] | None = None


class ConversationPatch(BaseModel):
    title: Name | None = None
    pinned: bool | None = None
    hidden: bool | None = None


class SearchIn(BaseModel):
    q: Annotated[str, StringConstraints(max_length=1000)]


class FileIn(BaseModel):
    id: Annotated[str, StringConstraints(max_length=100)]
    name: Annotated[str, StringConstraints(max_length=1000)]


Files = Annotated[list[FileIn], Field(max_length=100)]  # how many it can really be is up to core.files


class ChatIn(BaseModel):
    provider_id: str
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    content: Annotated[str, StringConstraints(max_length=2_000_000, pattern=r"\S")] | None = None
    from_id: str | None = None
    seen: int = 0  # how many messages from routines and agents the window shows after from_id
    reply_to_id: str | None = None  # the earlier message that a new one replies to
    files: Files | None = None  # of the content; editing without it leaves them as they are


class MessageIn(BaseModel):
    id: UUID  # made by the window, which knows its own message by it
    content: Annotated[str, StringConstraints(max_length=2_000_000, pattern=r"\S")] | None = None  # only with files
    reply_to_id: str | None = None
    files: Files = []


class LastModel(BaseModel):
    provider_id: str
    id: str
    name: str


class Settings(BaseModel):
    theme: Literal["dark", "light"] | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] | None = None
    last_model: LastModel | None = None
    auto_review: bool | None = None
    act_alone: bool | None = None  # whether agents may do harmless things in Google's apps without asking
    execution: Literal["ask", "always", "never"] | None = None  # commands on this computer
    timezone: str | None = None
    notifications: bool | None = None
    files_notice: bool | None = None  # whether the user has read where files go
    primary_agent_id: str | None = None

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str | None) -> str | None:
        if value is not None and value not in available_timezones():
            raise ValueError("unknown timezone")
        return value


UNREAD = (
    "EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = c.id AND m.role = 'assistant' "
    "AND m.created_at > c.read_at)"
)
NEEDS_YOU = (  # the newest run of a routine here that asked for the user's OK and got no answer
    "(SELECT json_object('run', x.id, 'name', r.name) FROM routine_runs x JOIN routines r ON r.id = x.routine_id "
    "WHERE x.needs_you = c.id ORDER BY x.started_at DESC LIMIT 1) AS needs_you"
)
AGENT_IDS = (
    "(SELECT json_group_array(agent_id) FROM (SELECT agent_id FROM conversation_agents "
    "WHERE conversation_id = c.id ORDER BY position)) AS agent_ids"
)
NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


def rows(sql: str, *args) -> list[dict]:
    with connect() as db:
        return [dict(r) for r in db.execute(sql, args)]


def one(sql: str, *args) -> dict:
    if found := rows(sql, *args):
        return found[0]
    raise HTTPException(404, "Not found")


def run(sql: str, *args) -> None:
    with connect() as db:
        if db.execute(sql, args).rowcount == 0:
            raise HTTPException(404, "Not found")


def stream(events: AsyncIterator[dict]) -> StreamingResponse:
    async def lines():
        async with aclosing(events):  # closed right away when the window goes, so approvals know nobody is following
            async for event in events:
                yield json.dumps(event) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson", headers=NO_STORE)


@dataclass(frozen=True)
class Hosted:
    """For an Index on a server of the user's, reached only through a gateway that signs the user in."""

    hosts: list[str]  # the names this server is reached by
    secret_key: str = field(repr=False)  # opens the file with the API keys; at least 32 characters
    limits: Limits = Limits(limited=True, guest=True)  # what isn't allowed on purpose, isn't


class RequireToken:
    """Refuses every request without the token, whatever it asks for, before reading its body."""

    def __init__(self, app, token: str):
        self.app, self.token = app, token.encode()

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "lifespan":
            sent = Headers(scope=scope).get("x-index-token", "")
            if not secrets.compare_digest(sent.encode("latin-1"), self.token):
                return await JSONResponse({"detail": "Not authorized"}, 401)(scope, receive, send)
        await self.app(scope, receive, send)


def create_app(token: str, quit: Callable[[], None] | None = None, hosted: Hosted | None = None) -> FastAPI:
    """`quit` ends the program. Pass it when closing the window doesn't, and the interface offers it."""
    if hosted:
        from ..core import keys  # a local Index uses the OS credential store

        keys.install(data_dir() / "keys.bin", hosted.secret_key)
    migrate()
    with connect() as db:
        files.clean_up(db)
    limits.start(hosted.limits if hosted else Limits())
    shared.set_up(limits.current.provider)
    if hosted:  # commands are off until the user allows them, also if the data comes from a local Index
        with connect() as db:
            db.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('execution', '\"never\"')")
            db.execute("UPDATE settings SET value = '\"never\"' WHERE key = 'execution' AND value = '\"always\"'")

    def authorize(response: Response, x_index_token: Annotated[str, Header()] = "") -> None:
        if not secrets.compare_digest(x_index_token.encode(), token.encode()):
            raise HTTPException(401, "Not authorized")
        response.headers.update(NO_STORE)

    apps = Apps(hosted.hosts[0] if hosted else None)
    runs = Runs(apps)
    scheduler = Scheduler(runs)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        scheduler.start()
        yield
        await scheduler.close()
        await runs.close()
        await apps.close_all()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.scheduler = scheduler
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", *(hosted.hosts if hosted else [])])  # blocks DNS rebinding
    if hosted:
        app.add_middleware(RequireToken, token=token)

    @app.exception_handler(RequestValidationError)
    def invalid(_, e: RequestValidationError) -> Response:
        """FastAPI's own answer, without the rejected input: it may be a key, or text that can't be encoded."""
        detail = [{k: x[k] for k in ("type", "loc", "msg")} for x in e.errors()]
        return Response(json.dumps({"detail": detail}), 422, media_type="application/json")

    api = APIRouter(prefix="/api", dependencies=[Depends(authorize), Depends(hosting.seen)])

    @api.get("/health")
    def health() -> dict:
        return {"ok": True, "can_quit": quit is not None, "hosted": bool(hosted)}

    @api.post("/quit")
    def quit_index(after: BackgroundTasks) -> dict:
        if not quit:
            raise HTTPException(404, "Not found")
        after.add_task(quit)  # once the answer is sent
        return {"ok": True}

    # Providers

    def provider_out(row: dict) -> dict:
        if row["id"] == shared.SHARED and (p := limits.current.provider):
            return {**row, "base_url": p.base_url, "local": False, "managed": True, "default_model": p.first_model, "usage": shared.usage()}
        return {**row, "local": registry.is_local(row["base_url"])}

    @api.get("/presets")
    def presets() -> list[dict]:
        return registry.PRESETS

    @api.get("/providers")
    def list_providers() -> list[dict]:
        return [provider_out(r) for r in rows("SELECT id, kind, name, base_url FROM providers ORDER BY created_at")]

    @api.post("/providers")
    async def add_provider(p: ProviderIn) -> dict:
        if shared.only_shared():
            raise HTTPException(400, shared.why_only_shared())
        try:
            url = registry.check_url(p.base_url.strip())
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if not p.key and not registry.is_local(url):
            raise HTTPException(400, "Enter an API key")
        if not p.key.isascii():  # it goes in a header, which can't hold it; often a masked key, like sk-••••
            raise HTTPException(400, "That isn't a full API key. Copy it again from the provider.")
        try:
            await registry.build(p.kind, p.name, url, p.key).validate()
        except ProviderError as e:
            known = any(x["base_url"] == url for x in registry.PRESETS)
            if known or e.status not in (404, 405):  # a custom server may not offer a model list
                raise HTTPException(400, str(e)) from e
        pid = str(uuid4())
        if p.key:
            try:
                registry.save_key(pid, p.key)
            except KeyringError as e:
                raise HTTPException(500, "Your system's credential store refused the key, so nothing was saved") from e
        run("INSERT INTO providers (id, kind, name, base_url) VALUES (?, ?, ?, ?)", pid, p.kind, p.name, url)
        return provider_out({"id": pid, "kind": p.kind, "name": p.name, "base_url": url})

    @api.delete("/providers/{pid}")
    def delete_provider(pid: str) -> None:
        one("SELECT id FROM providers WHERE id = ?", pid)
        if pid == shared.SHARED:
            raise HTTPException(400, "The owner of this Index provides this one, so it can't be removed.")
        registry.delete_key(pid)
        run("DELETE FROM providers WHERE id = ?", pid)

    @api.get("/providers/{pid}/models")
    async def list_models(pid: str) -> list[dict]:
        with connect() as db:
            row = db.execute("SELECT * FROM providers WHERE id = ?", (pid,)).fetchone()
        if not row:
            raise HTTPException(404, "Not found")
        try:
            return [{"id": m.id, "name": m.name} for m in await registry.from_row(row).models()]
        except ProviderError as e:
            raise HTTPException(502, str(e)) from e

    # Agents

    def agent_out(row: dict) -> dict:
        for name in ("saw_private", "saw_outside"):
            row.pop(name)
        off = json.loads(row["apps_off"])
        return {
            **row, "apps_off": [r["id"] for r in rows("SELECT id, url FROM apps") if r["url"] in off], "pinned": bool(row["pinned"]), "hidden": bool(row["hidden"]), "apps": json.loads(row["apps"]),
            **({"unread": bool(row["unread"])} if "unread" in row else {}),
        }

    @api.get("/agents")
    def list_agents() -> list[dict]:
        """Each agent with its latest conversation, most recently active first."""
        return [agent_out(r) for r in rows(
            f"""
            SELECT a.*, c.id AS conversation_id, coalesce(c.updated_at, a.created_at) AS active_at,
              (SELECT substr(content, 1, 200) FROM messages m WHERE m.conversation_id = c.id ORDER BY seq DESC LIMIT 1)
                AS preview,
              coalesce({UNREAD}, 0) AS unread
            FROM agents a
            LEFT JOIN conversations c ON c.id =
              (SELECT id FROM conversations WHERE agent_id = a.id ORDER BY updated_at DESC LIMIT 1)
            ORDER BY active_at DESC
            """
        )]

    def agent_model(a: AgentIn) -> tuple[str | None, str]:
        if not a.provider_id:
            return None, ""
        if not rows("SELECT id FROM providers WHERE id = ?", a.provider_id):
            raise HTTPException(400, "That model provider no longer exists")
        return a.provider_id, a.model

    @api.post("/agents")
    def add_agent(a: AgentIn) -> dict:
        aid = str(uuid4())
        off = sorted({r["url"] for r in rows("SELECT id, url FROM apps") if r["url"] in GOOGLE_SCOPES and r["id"] in {*(a.apps_off or [])} - {*a.apps}})
        run(
            "INSERT INTO agents (id, name, instructions, head, body, hue, mood, pinned, group_name, apps, provider_id, model, label, apps_off) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            aid, a.name, a.instructions, a.head, a.body, a.hue % 360, a.mood, a.pinned, a.group_name, json.dumps(a.apps),
            *agent_model(a), a.label, json.dumps(off),
        )
        return agent_out(one("SELECT * FROM agents WHERE id = ?", aid))

    @api.post("/agents/{aid}/duplicate")
    def duplicate_agent(aid: str) -> dict:
        """A new agent with the same look, instructions, model and apps. It has no chats, memories or routines."""
        copied = ("instructions", "label", "head", "body", "hue", "mood", "group_name", "provider_id", "model", "apps", "apps_off")
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")  # so two copies at once don't get the same name
            a = db.execute("SELECT * FROM agents WHERE id = ?", (aid,)).fetchone()
            if not a:
                raise HTTPException(404, "Not found")
            taken = {r["name"].casefold() for r in db.execute("SELECT name FROM agents")}
            names = (f"{a['name'][:80 - len(end)].rstrip()}{end}" for n in range(1, len(taken) + 2) for end in [" copy" if n == 1 else f" copy {n}"])
            # Mail and calendar are only on for an agent that the user turned them on for. The copy opens them when a task needs them
            personal = {r["id"] for r in db.execute("SELECT id, url FROM apps") if r["url"] in (GOOGLE_URLS["gmail"], GOOGLE_URLS["calendar"])}
            new = {**{k: a[k] for k in copied}, "id": str(uuid4()), "name": next(n for n in names if n.casefold() not in taken),
                   "apps": json.dumps([i for i in json.loads(a["apps"]) if i not in personal])}
            db.execute(f"INSERT INTO agents ({', '.join(new)}) VALUES ({', '.join('?' * len(new))})", [*new.values()])
        return agent_out(one("SELECT * FROM agents WHERE id = ?", new["id"]))

    @api.put("/agents/{aid}")
    def update_agent(aid: str, a: AgentIn) -> dict:
        others = rows(
            "SELECT DISTINCT a.name FROM conversation_agents mine JOIN conversation_agents o USING (conversation_id) "
            "JOIN agents a ON a.id = o.agent_id WHERE mine.agent_id = ? AND o.agent_id != ?", aid, aid,
        )
        if a.name.casefold() in {o["name"].casefold() for o in others}:
            raise HTTPException(400, f"This agent is in a group with another agent called {a.name}. Choose a different name.")
        old = one("SELECT apps, apps_off FROM agents WHERE id = ?", aid)
        google = {r["id"]: r["url"] for r in rows("SELECT id, url FROM apps") if r["url"] in GOOGLE_SCOPES}
        before, now = ({google[i] for i in ids if i in google} for ids in (json.loads(old["apps"]), a.apps))
        off = {*json.loads(old["apps_off"]), *before}
        if a.apps_off is not None:  # what is off for an app that isn't connected now stays off
            off = off - {*google.values()} | {google[i] for i in a.apps_off if i in google}
        off = sorted(off - now)
        run(
            "UPDATE agents SET name = ?, instructions = ?, head = ?, body = ?, hue = ?, mood = ?, pinned = ?, "
            "group_name = ?, apps = ?, apps_off = ?, provider_id = ?, model = ?, label = ? WHERE id = ?",
            a.name, a.instructions, a.head, a.body, a.hue % 360, a.mood, a.pinned, a.group_name, json.dumps(a.apps), json.dumps(off),
            *agent_model(a), a.label, aid,
        )
        return agent_out(one("SELECT * FROM agents WHERE id = ?", aid))

    @api.patch("/agents/{aid}")
    def patch_agent(aid: str, a: AgentPatch) -> dict:
        run(
            "UPDATE agents SET pinned = COALESCE(?, pinned), hidden = COALESCE(?, hidden), "
            "group_name = COALESCE(?, group_name) WHERE id = ?",
            a.pinned, a.hidden, a.group_name, aid,
        )
        return agent_out(one("SELECT * FROM agents WHERE id = ?", aid))

    @api.delete("/agents/{aid}")
    async def delete_agent(aid: str) -> None:
        chats = rows("SELECT id FROM conversations WHERE agent_id = ?", aid)
        run("DELETE FROM agents WHERE id = ?", aid)
        for c in chats:
            await runs.stop(c["id"])

    # Conversations

    def conversation_out(row: dict) -> dict:
        needs_you = row["needs_you"] and json.loads(row["needs_you"])
        return {**row, "agent_ids": json.loads(row["agent_ids"]), "activity": runs.state(row["id"]), "needs_you": needs_you}

    def conversation(cid: str) -> dict:
        return conversation_out(one(f"SELECT c.*, {AGENT_IDS}, {NEEDS_YOU} FROM conversations c WHERE id = ?", cid))

    def set_members(db: Connection, cid: str, agent_ids: list[str]) -> None:
        if not 2 <= len(agent_ids) <= 6 or len(set(agent_ids)) < len(agent_ids):
            raise HTTPException(400, "Choose 2 to 6 different agents")
        names = set()
        for aid in agent_ids:
            agent = db.execute("SELECT name FROM agents WHERE id = ?", (aid,)).fetchone()
            if not agent:
                raise HTTPException(400, "One of these agents no longer exists")
            if agent["name"].casefold() in names:
                raise HTTPException(400, f"Two of these agents are called {agent['name']}. Rename one first.")
            names.add(agent["name"].casefold())
        db.execute("DELETE FROM conversation_agents WHERE conversation_id = ?", (cid,))
        db.executemany(
            "INSERT INTO conversation_agents (conversation_id, agent_id, position) VALUES (?, ?, ?)",
            [(cid, aid, i) for i, aid in enumerate(agent_ids)],
        )

    @api.get("/conversations")
    def list_conversations() -> list[dict]:
        return [conversation_out(r) for r in rows(
            f"SELECT c.*, {UNREAD} AS unread, {AGENT_IDS}, {NEEDS_YOU} FROM conversations c ORDER BY pinned DESC, updated_at DESC"
        )]

    @api.post("/conversations")
    def add_conversation(c: ConversationIn) -> dict:
        cid = str(uuid4())
        if c.agent_ids is not None:
            with connect() as db:
                db.execute("INSERT INTO conversations (id, title) VALUES (?, ?)", (cid, c.title))
                set_members(db, cid, c.agent_ids)
            return conversation(cid)
        if c.agent_id:
            one("SELECT id FROM agents WHERE id = ?", c.agent_id)
        run("INSERT INTO conversations (id, agent_id) VALUES (?, ?)", cid, c.agent_id)
        return conversation(cid)

    @api.post("/conversations/{cid}/branch")
    def branch(cid: str, b: BranchIn) -> dict:
        """A new chat with the messages up to this reply. Nothing starts in it by itself."""
        new = str(uuid4())
        with connect() as db:
            # First, because writing locks the database: so the marks and the messages are of the same moment. The marks count
            # for the whole chat, whatever is copied. Without them it would look as if it had read nothing from outside
            made = db.execute(
                f"INSERT INTO conversations (id, title, agent_id, saw_private, saw_outside, read_at) "
                f"SELECT ?, CASE title WHEN '' THEN '' ELSE substr('Branch of ' || title, 1, 80) END, agent_id, saw_private, saw_outside, {NOW} "
                "FROM conversations WHERE id = ?", (new, cid),
            ).rowcount
            last = db.execute("SELECT seq FROM messages WHERE id = ? AND conversation_id = ? AND role = 'assistant'", (b.message_id, cid)).fetchone()
            if not made or not last:  # raising undoes it
                raise HTTPException(404, "That reply isn't saved yet, or it no longer exists")
            db.execute(
                "INSERT INTO conversation_agents (conversation_id, agent_id, position) "
                "SELECT ?, agent_id, position FROM conversation_agents WHERE conversation_id = ?", (new, cid),
            )
            ids: dict[str, str] = {}
            file_ids: dict[str, str] = {}
            for m in db.execute("SELECT * FROM messages WHERE conversation_id = ? AND seq <= ? ORDER BY seq", (cid, last["seq"])).fetchall():
                ids[m["id"]] = str(uuid4())
                steps = json.loads(m["tools"])
                for step in steps:
                    step.pop("sign_in", None)
                    if step["status"] in ("waiting", "running"):  # no question can be answered in two chats
                        step["status"] = "stopped"
                copy = {**m, "id": ids[m["id"]], "conversation_id": new, "tools": json.dumps(steps), "reply_to_id": ids.get(m["reply_to_id"])}
                if m["left_out"]:  # or the model gets files again that it didn't take
                    copy["left_out"] = json.dumps([{**f, "id": file_ids.get(f["id"], f["id"])} for f in json.loads(m["left_out"])])
                del copy["seq"]
                db.execute(f"INSERT INTO messages ({', '.join(copy)}) VALUES ({', '.join('?' * len(copy))})", [*copy.values()])
                try:
                    file_ids |= files.copy(db, m["id"], copy["id"], bool(hosted))
                except files.FileError as e:  # raising undoes it all
                    raise refused(e) from e
        return conversation(new)

    @api.put("/conversations/{cid}/agents")
    def update_members(cid: str, m: MembersIn) -> dict:
        if not conversation(cid)["agent_ids"]:
            raise HTTPException(400, "This chat isn't a group")
        with connect() as db:
            set_members(db, cid, m.agent_ids)
        return conversation(cid)

    @api.patch("/conversations/{cid}")
    def update_conversation(cid: str, c: ConversationPatch) -> dict:
        run(
            "UPDATE conversations SET title = COALESCE(?, title), pinned = COALESCE(?, pinned), "
            "hidden = COALESCE(?, hidden) WHERE id = ?",
            c.title, c.pinned, c.hidden, cid,
        )
        return conversation(cid)

    @api.post("/conversations/{cid}/read")
    def mark_read(cid: str) -> None:
        run(f"UPDATE conversations SET read_at = {NOW} WHERE id = ?", cid)

    @api.delete("/conversations/{cid}")
    async def delete_conversation(cid: str) -> None:
        run("DELETE FROM conversations WHERE id = ?", cid)
        await runs.stop(cid)  # after deleting, so a turn waiting for this one can't start
        runs.failed.pop(cid, None)

    @api.delete("/conversations")
    async def delete_all_conversations() -> None:
        with connect() as db:
            db.execute("DELETE FROM conversations")
        for cid in list(runs.live):
            await runs.stop(cid)
        runs.failed.clear()

    @api.get("/conversations/{cid}/messages")
    def list_messages(cid: str) -> list[dict]:
        one("SELECT id FROM conversations WHERE id = ?", cid)
        with connect() as db:
            attached = files.of(db, cid)
            return [files.message_out(m, attached) for m in db.execute("SELECT * FROM messages WHERE conversation_id = ? ORDER BY seq", (cid,))]

    @api.post("/search")  # what the user types stays out of addresses, which servers on the way may log
    def search(s: SearchIn) -> list[dict]:
        q = s.q
        if "\0" in q:  # it would end the query early
            raise HTTPException(400, "The search has a character that can't be searched for")
        terms = q.split()[:20]
        if not terms:
            return []
        match = " ".join('"' + t.replace('"', '""') + '"*' for t in terms)
        # One result per conversation: a title match first, then its best-ranked message.
        found = rows(
            """
            WITH hits AS (
              SELECT m.conversation_id AS id, m.seq, rank AS score
              FROM messages_fts JOIN messages m ON m.seq = messages_fts.rowid
              WHERE messages_fts MATCH ? ORDER BY rank LIMIT 200
            ), titles AS (
              SELECT id, NULL AS seq, -1000.0 AS score FROM conversations WHERE instr(lower(title), lower(?)) > 0
            ), all_hits AS (SELECT * FROM hits UNION ALL SELECT * FROM titles)
            SELECT c.id, c.title, h.seq, min(h.score) AS score
            FROM all_hits h JOIN conversations c ON c.id = h.id GROUP BY c.id ORDER BY score LIMIT 30
            """,
            match, q.strip(),
        )
        # Only for what is shown: in a long message, finding the best place takes far longer than finding the message.
        # The + keeps SQLite from looking the words up again for each of them.
        places = {r["seq"]: r["snippet"] for r in rows(
            "SELECT rowid AS seq, snippet(messages_fts, 0, '', '', '…', 12) AS snippet FROM messages_fts "
            "WHERE messages_fts MATCH ? AND +rowid IN (SELECT value FROM json_each(?))",
            match, json.dumps([f["seq"] for f in found if f["seq"]]),
        )}
        return [{"id": f["id"], "title": f["title"], "snippet": places.get(f["seq"], ""), "score": f["score"]} for f in found]

    # Files of messages. They are uploaded first, one by one, and get their name when the message is sent

    def refused(e: files.FileError) -> HTTPException:
        return HTTPException(e.status, {"message": str(e), "gone": e.gone} if e.gone else str(e))

    @api.post("/files")
    async def add_file(request: Request) -> dict:
        """The body is the file, and nothing else about it is asked for."""
        if not rows("SELECT 1 FROM settings WHERE key = 'files_notice' AND value = 'true'"):
            raise HTTPException(400, "Read where your files go first.")
        allowed, data = files.most(bool(hosted)), bytearray()
        async for part in request.stream():
            data += part
            if len(data) > allowed.file:
                raise refused(files.too_large(allowed))
        try:
            return await run_in_threadpool(files.add, bytes(data), bool(hosted))
        except files.FileError as e:
            raise refused(e) from e

    @api.get("/files/{fid}")
    def get_file(fid: str, response: Response) -> dict:
        """As JSON, so that no address ever opens a file itself."""
        response.headers["X-Content-Type-Options"] = "nosniff"
        row = one("SELECT name, kind, type, size, data FROM files WHERE id = ?", fid)
        return {**row, "data": b64encode(row["data"]).decode()}

    @api.delete("/files/{fid}")
    def delete_file(fid: str) -> None:
        """Only one that isn't sent yet."""
        if runs.holds(fid):
            raise HTTPException(404, "Not found")
        run("DELETE FROM files WHERE id = ? AND message_id IS NULL", fid)

    @api.post("/conversations/{cid}/chat")
    async def send(cid: str, body: ChatIn) -> StreamingResponse:
        given = None if body.files is None else [f.model_dump() for f in body.files]
        content = body.content or (files.without_words(len(given)) if given else None)
        try:
            return stream(await runs.stream(cid, body.provider_id, body.model, content, body.from_id, body.seen, body.reply_to_id, given))
        except files.FileError as e:
            raise refused(e) from e
        except TurnError as e:
            raise HTTPException(400, str(e)) from e

    @api.post("/conversations/{cid}/messages")
    async def add_message(cid: str, m: MessageIn) -> dict:
        """For the turn in progress. 409 if there is none any more; then the window starts one with this message."""
        one("SELECT id FROM conversations WHERE id = ?", cid)
        if rows("SELECT 1 FROM messages WHERE id = ? AND conversation_id != ?", str(m.id), cid):
            raise HTTPException(400, "This message id is already in use")
        if not m.content and not m.files:
            raise HTTPException(400, "Write a message, or attach a file")
        try:
            added = await runs.add(cid, str(m.id), m.content or files.without_words(len(m.files)), m.reply_to_id, [f.model_dump() for f in m.files])
        except files.FileError as e:
            raise refused(e) from e
        except TurnError as e:
            raise HTTPException(400, str(e)) from e
        if not added:
            raise HTTPException(409, "This chat has no reply in progress")
        return {}

    @api.get("/conversations/{cid}/watch")
    async def watch(cid: str) -> StreamingResponse:
        if not runs.state(cid) and cid not in runs.failed:
            raise HTTPException(404, "This chat has no reply in progress")
        return stream(runs.watch(cid))

    @api.post("/conversations/{cid}/stop")
    async def stop(cid: str) -> None:
        one("SELECT id FROM conversations WHERE id = ?", cid)
        await runs.stop(cid)

    # Apps: MCP servers that agents can use

    def app_out(row: dict) -> dict:
        return {**row, "args": json.loads(row["args"]), "always_allow": json.loads(row["always_allow"]), **apps.status(row["id"])}

    @api.get("/apps")
    def list_apps() -> list[dict]:
        return [app_out(r) for r in rows("SELECT * FROM apps ORDER BY created_at")]

    @api.post("/apps")
    async def add_app(a: AppIn) -> dict:
        if limits.current.guest:
            raise HTTPException(400, f"Apps {limits.NOT_FOR_GUESTS}")
        url = ""
        if a.transport == "stdio" and not a.command:
            raise HTTPException(400, "Enter the command that starts the server")
        if a.transport == "http":
            try:
                url = registry.check_url(a.url)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            if url in GOOGLE_SCOPES:  # they open without a sign-in, but then no tool works
                a.auth = "oauth"
            if a.auth == "token" and not a.token:
                raise HTTPException(400, "Enter the token")
        aid = str(uuid4())
        keys = {"env": a.env} if a.transport == "stdio" and a.env else {"token": a.token} if a.auth == "token" else {}
        try:
            save_secret(aid, keys)
        except KeyringError as e:
            raise HTTPException(500, "Your system's credential store refused the secret, so nothing was saved") from e
        row = {
            "id": aid, "name": a.name, "transport": a.transport, "command": a.command if a.transport == "stdio" else "",
            "args": json.dumps(a.args if a.transport == "stdio" else []), "url": url,
            "auth": a.auth if a.transport == "http" else "none",
        }
        try:
            if sign_in := await apps.open(row, a.browser, new=True):
                return {"sign_in": sign_in}
        except AppError as e:
            delete_secret(aid)
            raise HTTPException(400, str(e)) from e
        return app_out(one("SELECT * FROM apps WHERE id = ?", aid))

    # Signing in to an app when hosted: the page opens the address it gets from `sign_in`, and then asks how it went

    def sign_in_out(s: SignIn | None) -> dict:
        if not s:
            raise HTTPException(404, "The sign-in was interrupted. Try again.")
        return {"state": s.state, "error": s.error}

    @api.post("/apps/sign-in/callback")
    async def finish_sign_in(b: SignInCallback) -> dict:
        """From the gateway's page that the app sent the user back to."""
        return sign_in_out(await apps.finish_sign_in(b.browser, b.path, b.query))

    @api.get("/apps/sign-in/{sid}")
    def get_sign_in(sid: str) -> dict:
        return sign_in_out(apps.signing_in(sid))

    @api.delete("/apps/sign-in/{sid}")
    async def cancel_sign_in(sid: str) -> None:
        if s := apps.signing_in(sid):
            apps.cancel_sign_ins(lambda x: x is s)

    # The client that the user made at Google, for Google's apps. The secret is never sent back

    @api.get("/google-client")
    async def get_google_client() -> dict:
        names = {url: name for name, url in connect_app.APPS.items()}
        try:
            client = {"client_id": google_client().get("client_id", ""), "redirect_uri": apps.google_redirect_uri()}
        except KeyringError as e:
            raise HTTPException(500, "Your system's credential store can't be read") from e
        if limits.current.google_client:
            client["managed"] = True
        if limits.current.limited:  # the ones on offer, by name
            client["apps"] = [names.get(url, url) for url in offered_google()]
            client["consent"] = {"version": CONSENT, "ai": included_ai(), "agreed": has_consent()}
        if client["client_id"]:
            google = await apps.google_status()
            client["google"] = {**google, "missing": [names.get(url, url) for url in google["missing"]]}
        return client

    @api.post("/google-consent")
    async def agree_to_google(c: ConsentIn) -> dict:
        """The user agreed to the page's text about Google, in this version, with these apps and this AI."""
        now = await get_google_client()
        if c.version != CONSENT or c.ai != included_ai() or set(c.apps) != set(now.get("apps", [])):
            raise HTTPException(400, "This text has changed. Reload the page and read it again.")
        save_consent()
        return await get_google_client()

    @api.post("/google")
    async def connect_google(b: BrowserIn) -> dict:
        """One sign-in for all of Google's apps on offer. Hosted, the page goes on as with any app's sign-in."""
        try:
            sign_in = await apps.connect_google(b.browser)
        except AppError as e:
            raise HTTPException(400, str(e)) from e
        except KeyringError as e:
            raise HTTPException(500, "Your system's credential store can't be read") from e
        return {"sign_in": sign_in} if sign_in else {}

    @api.delete("/google")
    async def disconnect_google() -> dict:
        """Removes all of Google's apps and the sign-in."""
        for row in rows("SELECT id, url FROM apps"):
            if row["url"] in GOOGLE_SCOPES:
                remove_app(row["id"])
        try:
            return {"access_left": await apps.disconnect_google()}
        except Exception:  # noqa: BLE001 - as in delete_app
            return {"access_left": True}

    @api.put("/google-client")
    async def put_google_client(c: GoogleClientIn) -> dict:
        if limits.current.google_client:
            raise HTTPException(400, "The owner of this Index has set up Google for you, so there is nothing to enter here.")
        if not c.client_id or not c.client_secret:
            raise HTTPException(400, "Enter both the client ID and the client secret.")
        if not c.client_id.endswith(".apps.googleusercontent.com"):
            raise HTTPException(400, "That isn't a Google client ID. It ends in .apps.googleusercontent.com.")
        try:
            await apps.set_google_client(c.client_id, c.client_secret)
        except KeyringError as e:
            raise HTTPException(500, "Your system's credential store refused the client, so it wasn't saved") from e
        return await get_google_client()

    @api.post("/apps/{aid}/connect")
    async def reconnect_app(aid: str, b: ConnectIn | None = None) -> dict:
        row = one("SELECT * FROM apps WHERE id = ?", aid)
        await apps.close(aid)
        try:
            if sign_in := await apps.open(row, b.browser if b else ""):
                return {"sign_in": sign_in}
        except AppError as e:
            raise HTTPException(400, str(e)) from e
        return app_out(one("SELECT * FROM apps WHERE id = ?", aid))

    @api.patch("/apps/{aid}")
    def patch_app(aid: str, p: AppPatch) -> dict:
        saved = json.loads(one("SELECT always_allow FROM apps WHERE id = ?", aid)["always_allow"])
        opened = apps.status(aid)["state"] == "connected"  # if not, nothing is known about its tools, so none are added
        names = json.dumps(sorted({n for n in p.always_allow if apps.can_always_allow(aid, n) or (n in saved and not opened)}))
        run("UPDATE apps SET always_allow = ? WHERE id = ?", names, aid)
        if c := apps.live.get(aid):
            c.row["always_allow"] = names
        return app_out(one("SELECT * FROM apps WHERE id = ?", aid))

    def remove_app(aid: str) -> None:
        delete_secret(aid)
        with connect() as db:
            for agent in db.execute("SELECT id, apps FROM agents WHERE apps LIKE ?", (f'%"{aid}"%',)).fetchall():
                kept = [x for x in json.loads(agent["apps"]) if x != aid]
                db.execute("UPDATE agents SET apps = ? WHERE id = ?", (json.dumps(kept), agent["id"]))
            db.execute("DELETE FROM apps WHERE id = ?", (aid,))

    @api.delete("/apps/{aid}")
    async def delete_app(aid: str) -> dict:
        """`access_left` says that the sign-in is gone here, but the app's side may still have it."""
        row = one("SELECT * FROM apps WHERE id = ?", aid)
        apps.cancel_sign_ins(lambda s: s.row["id"] == aid)
        apps.challenges.pop(aid, None)
        await apps.close(aid)
        remove_app(aid)  # before the sign-in: of two apps that are removed at once, the second one ends it
        left = False
        if row["auth"] == "oauth":
            try:
                left = await apps.sign_out(row)
            except Exception:  # noqa: BLE001 - the server may be unreachable; the local tokens are still removed
                left = True
        return {"access_left": left}

    @api.post("/approvals/{call_id}")
    def approve(call_id: str, d: Decision) -> None:
        if d.decision != "deny" and not apps.shows(call_id, d.shown):
            raise HTTPException(409, "This page is older than your Index. Reload it to see the whole question.")
        if not apps.answer(call_id, d.decision, d.browser):
            raise HTTPException(404, "This request is no longer waiting")

    # Settings

    @api.get("/settings")
    def get_settings() -> dict:
        saved = {r["key"]: json.loads(r["value"]) for r in rows("SELECT key, value FROM settings")}
        locked = {"execution": "never", "execution_locked": True} if limits.current.limited else {}
        if shared.only_shared():
            locked["providers_locked"] = True
        if limits.current.limited:
            locked["act_alone_locked"] = True
        if limits.current.guest:
            locked["guest"] = True
        most = files.most(bool(hosted))
        locked["files"] = {"file_bytes": most.file, "message_files": most.number, "message_bytes": most.message, "pdf": most.pdf}
        return {"name": limits.current.user_name or ("Guest" if limits.current.guest else getpass.getuser()), **saved, "act_alone": alone.on(), **locked}

    @api.patch("/settings")
    def set_settings(s: Settings) -> None:
        if limits.current.limited and s.execution in ("ask", "always"):
            raise HTTPException(400, computer.LOCKED)
        if limits.current.limited and s.act_alone:
            raise HTTPException(400, f"Letting agents work on their own {limits.NOT_HERE}")
        if hosted and s.execution == "always":
            raise HTTPException(400, "A hosted Index always asks before it runs a command")
        with connect() as db:
            for key, value in s.model_dump(exclude_unset=True).items():
                if value is None and key != "primary_agent_id":  # the only setting that can be cleared
                    continue
                db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, json.dumps(value)))

    for module in (hosting, library, memory, review, routines, skills):
        api.include_router(module.router)
    app.include_router(api)

    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"))

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(
                DIST / "index.html", headers={"Content-Security-Policy": CSP, **NO_STORE}
            )

    return app
