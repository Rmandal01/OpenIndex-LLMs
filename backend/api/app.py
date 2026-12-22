"""HTTP API for the interface. Bound to localhost, and every call needs the per-launch token."""

import getpass
import json
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from keyring.errors import KeyringError
from pydantic import BaseModel, Field, StringConstraints
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..core import chat
from ..core.apps import AppError, Apps, delete_secret, save_secret
from ..database.db import connect, migrate
from ..providers import registry
from ..providers.base import ProviderError

DIST = Path(__file__).parents[2] / "apps" / "frontend" / "dist"
CSP = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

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


Arg = Annotated[str, StringConstraints(max_length=2000)]


class AppIn(BaseModel):
    name: Name
    transport: Literal["stdio", "http"]
    command: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    args: Annotated[list[Arg], Field(max_length=50)] = []
    env: Annotated[dict[Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")], Arg], Field(max_length=50)] = {}
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    auth: Literal["none", "token", "oauth"] = "none"
    token: Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)] = ""


class AppPatch(BaseModel):
    always_allow: Annotated[list[Arg], Field(max_length=500)]


class Decision(BaseModel):
    decision: Literal["allow", "always", "deny"]


class ConversationIn(BaseModel):
    agent_id: str | None = None


class AgentPatch(BaseModel):
    pinned: bool | None = None
    hidden: bool | None = None
    group_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] | None = None


class ConversationPatch(BaseModel):
    title: Name | None = None
    pinned: bool | None = None
    hidden: bool | None = None


class ChatIn(BaseModel):
    provider_id: str
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    content: Annotated[str, StringConstraints(max_length=2_000_000, pattern=r"\S")] | None = None
    from_id: str | None = None


class LastModel(BaseModel):
    provider_id: str
    id: str
    name: str


class Settings(BaseModel):
    theme: Literal["dark", "light"] | None = None
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] | None = None
    last_model: LastModel | None = None


UNREAD = (
    "EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = c.id AND m.role = 'assistant' "
    "AND m.created_at > c.read_at)"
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


def create_app(token: str) -> FastAPI:
    migrate()

    def authorize(x_index_token: Annotated[str, Header()] = "") -> None:
        if not secrets.compare_digest(x_index_token.encode(), token.encode()):
            raise HTTPException(401, "Not authorized")

    apps = Apps()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await apps.close_all()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])  # blocks DNS rebinding
    api = APIRouter(prefix="/api", dependencies=[Depends(authorize)])

    @api.get("/health")
    def health() -> dict:
        return {"ok": True}

    # Providers

    def provider_out(row: dict) -> dict:
        return {**row, "local": registry.is_local(row["base_url"])}

    @api.get("/presets")
    def presets() -> list[dict]:
        return registry.PRESETS

    @api.get("/providers")
    def list_providers() -> list[dict]:
        return [provider_out(r) for r in rows("SELECT id, kind, name, base_url FROM providers ORDER BY created_at")]

    @api.post("/providers")
    async def add_provider(p: ProviderIn) -> dict:
        try:
            url = registry.check_url(p.base_url.strip())
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if not p.key and not registry.is_local(url):
            raise HTTPException(400, "Enter an API key")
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
        return {
            **row, "pinned": bool(row["pinned"]), "hidden": bool(row["hidden"]), "apps": json.loads(row["apps"]),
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

    @api.post("/agents")
    def add_agent(a: AgentIn) -> dict:
        aid = str(uuid4())
        run(
            "INSERT INTO agents (id, name, instructions, head, body, hue, mood, pinned, group_name, apps) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            aid, a.name, a.instructions, a.head, a.body, a.hue % 360, a.mood, a.pinned, a.group_name, json.dumps(a.apps),
        )
        return agent_out(one("SELECT * FROM agents WHERE id = ?", aid))

    @api.put("/agents/{aid}")
    def update_agent(aid: str, a: AgentIn) -> dict:
        run(
            "UPDATE agents SET name = ?, instructions = ?, head = ?, body = ?, hue = ?, mood = ?, pinned = ?, "
            "group_name = ?, apps = ? WHERE id = ?",
            a.name, a.instructions, a.head, a.body, a.hue % 360, a.mood, a.pinned, a.group_name, json.dumps(a.apps), aid,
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
    def delete_agent(aid: str) -> None:
        run("DELETE FROM agents WHERE id = ?", aid)

    # Conversations

    @api.get("/conversations")
    def list_conversations() -> list[dict]:
        return rows(f"SELECT c.*, {UNREAD} AS unread FROM conversations c ORDER BY pinned DESC, updated_at DESC")

    @api.post("/conversations")
    def add_conversation(c: ConversationIn) -> dict:
        if c.agent_id:
            one("SELECT id FROM agents WHERE id = ?", c.agent_id)
        cid = str(uuid4())
        run("INSERT INTO conversations (id, agent_id) VALUES (?, ?)", cid, c.agent_id)
        return one("SELECT * FROM conversations WHERE id = ?", cid)

    @api.patch("/conversations/{cid}")
    def update_conversation(cid: str, c: ConversationPatch) -> dict:
        run(
            "UPDATE conversations SET title = COALESCE(?, title), pinned = COALESCE(?, pinned), "
            "hidden = COALESCE(?, hidden) WHERE id = ?",
            c.title, c.pinned, c.hidden, cid,
        )
        return one("SELECT * FROM conversations WHERE id = ?", cid)

    @api.post("/conversations/{cid}/read")
    def mark_read(cid: str) -> None:
        run(f"UPDATE conversations SET read_at = {NOW} WHERE id = ?", cid)

    @api.delete("/conversations/{cid}")
    def delete_conversation(cid: str) -> None:
        run("DELETE FROM conversations WHERE id = ?", cid)

    @api.delete("/conversations")
    def delete_all_conversations() -> None:
        with connect() as db:
            db.execute("DELETE FROM conversations")

    @api.get("/conversations/{cid}/messages")
    def list_messages(cid: str) -> list[dict]:
        one("SELECT id FROM conversations WHERE id = ?", cid)
        return [{**m, "tools": json.loads(m["tools"])} for m in rows("SELECT * FROM messages WHERE conversation_id = ? ORDER BY seq", cid)]

    @api.get("/search")
    def search(q: str) -> list[dict]:
        terms = q.split()[:20]
        if not terms:
            return []
        match = " ".join('"' + t.replace('"', '""') + '"*' for t in terms)
        # One result per conversation: a title match first, then its best-ranked message.
        return rows(
            """
            WITH hits AS (
              SELECT m.conversation_id AS id, snippet(messages_fts, 0, '', '', '…', 12) AS snippet, rank AS score
              FROM messages_fts JOIN messages m ON m.seq = messages_fts.rowid
              WHERE messages_fts MATCH ? ORDER BY rank LIMIT 200
            ), titles AS (
              SELECT id, '' AS snippet, -1000.0 AS score FROM conversations WHERE instr(lower(title), lower(?)) > 0
            ), all_hits AS (SELECT * FROM hits UNION ALL SELECT * FROM titles)
            SELECT c.id, c.title, h.snippet, min(h.score) AS score
            FROM all_hits h JOIN conversations c ON c.id = h.id GROUP BY c.id ORDER BY score LIMIT 30
            """,
            match, q.strip(),
        )

    @api.post("/conversations/{cid}/chat")
    def send(cid: str, body: ChatIn) -> StreamingResponse:
        try:
            turn = chat.prepare(cid, body.provider_id, body.model, body.content, body.from_id)
        except chat.TurnError as e:
            raise HTTPException(400, str(e)) from e

        async def lines():
            async for event in chat.run(turn, apps):
                yield json.dumps(event) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    # Apps: MCP servers that agents can use

    def app_out(row: dict) -> dict:
        return {**row, "args": json.loads(row["args"]), "always_allow": json.loads(row["always_allow"]), **apps.status(row["id"])}

    @api.get("/apps")
    def list_apps() -> list[dict]:
        return [app_out(r) for r in rows("SELECT * FROM apps ORDER BY created_at")]

    @api.post("/apps")
    async def add_app(a: AppIn) -> dict:
        url = ""
        if a.transport == "stdio" and not a.command:
            raise HTTPException(400, "Enter the command that starts the server")
        if a.transport == "http":
            try:
                url = registry.check_url(a.url)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            if a.auth == "token" and not a.token:
                raise HTTPException(400, "Enter the token")
        aid = str(uuid4())
        keys = {"env": a.env} if a.transport == "stdio" and a.env else {"token": a.token} if a.auth == "token" else {}
        try:
            save_secret(aid, keys)
        except KeyringError as e:
            raise HTTPException(500, "Your system's credential store refused the secret, so nothing was saved") from e
        run(
            "INSERT INTO apps (id, name, transport, command, args, url, auth) VALUES (?, ?, ?, ?, ?, ?, ?)",
            aid, a.name, a.transport, a.command if a.transport == "stdio" else "", json.dumps(a.args if a.transport == "stdio" else []),
            url, a.auth if a.transport == "http" else "none",
        )
        try:
            await apps.connect(aid)
        except AppError as e:
            run("DELETE FROM apps WHERE id = ?", aid)
            delete_secret(aid)
            raise HTTPException(400, str(e)) from e
        return app_out(one("SELECT * FROM apps WHERE id = ?", aid))

    @api.post("/apps/{aid}/connect")
    async def reconnect_app(aid: str) -> dict:
        one("SELECT id FROM apps WHERE id = ?", aid)
        await apps.close(aid)
        try:
            await apps.connect(aid)
        except AppError as e:
            raise HTTPException(400, str(e)) from e
        return app_out(one("SELECT * FROM apps WHERE id = ?", aid))

    @api.patch("/apps/{aid}")
    def patch_app(aid: str, p: AppPatch) -> dict:
        run("UPDATE apps SET always_allow = ? WHERE id = ?", json.dumps(sorted(set(p.always_allow))), aid)
        if c := apps.live.get(aid):
            c.row["always_allow"] = json.dumps(sorted(set(p.always_allow)))
        return app_out(one("SELECT * FROM apps WHERE id = ?", aid))

    @api.delete("/apps/{aid}")
    async def delete_app(aid: str) -> None:
        row = one("SELECT * FROM apps WHERE id = ?", aid)
        await apps.close(aid)
        if row["auth"] == "oauth":
            try:
                await apps.sign_out(row["url"])
            except Exception:  # noqa: BLE001 - the server may be unreachable; the local tokens are still removed
                pass
        delete_secret(aid)
        with connect() as db:
            for agent in db.execute("SELECT id, apps FROM agents WHERE apps LIKE ?", (f'%"{aid}"%',)).fetchall():
                kept = [x for x in json.loads(agent["apps"]) if x != aid]
                db.execute("UPDATE agents SET apps = ? WHERE id = ?", (json.dumps(kept), agent["id"]))
            db.execute("DELETE FROM apps WHERE id = ?", (aid,))

    @api.post("/approvals/{call_id}")
    def approve(call_id: str, d: Decision) -> None:
        if not apps.answer(call_id, d.decision):
            raise HTTPException(404, "This request is no longer waiting")

    # Settings

    @api.get("/settings")
    def get_settings() -> dict:
        saved = {r["key"]: json.loads(r["value"]) for r in rows("SELECT key, value FROM settings")}
        return {"name": getpass.getuser(), **saved}

    @api.patch("/settings")
    def set_settings(s: Settings) -> None:
        with connect() as db:
            for key, value in s.model_dump(exclude_none=True).items():
                db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, json.dumps(value)))

    app.include_router(api)

    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"))

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(
                DIST / "index.html", headers={"Content-Security-Policy": CSP, "Cache-Control": "no-store"}
            )

    return app
