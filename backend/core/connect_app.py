"""Connecting an app from a chat: the agent asks, and the user decides on a card."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Literal
from uuid import uuid4

from keyring.errors import KeyringError
from pydantic import BaseModel, ConfigDict, ValidationError

from .. import limits
from ..database.db import connect
from ..providers.base import Tool
from . import alone
from .apps import AppError, is_offered
from .args import problem
from .context import SKIPPED, Context

CONNECT_APP = "connect_app"
# The apps whose sign-in needs nothing but the browser, as in PRESETS in AppsTab.tsx (a test compares them)
APPS = {
    "Google Calendar": "https://calendarmcp.googleapis.com/mcp/v1self",
    "Gmail": "https://gmailmcp.googleapis.com/mcp/v1self",
    "Google Drive": "https://drivemcp.googleapis.com/mcp/v1self",
    "Google Docs": "https://docsmcp.googleapis.com/mcp/v1self",
    "Google Sheets": "https://sheetsmcp.googleapis.com/mcp/v1self",
    "Google Slides": "https://slidesmcp.googleapis.com/mcp/v1self",
    "Notion": "https://mcp.notion.com/mcp",
    "Linear": "https://mcp.linear.app/mcp",
    "Atlassian": "https://mcp.atlassian.com/v1/mcp",
    "Sentry": "https://mcp.sentry.dev/mcp",
    "Vercel": "https://mcp.vercel.com",
}
NOT_HOSTED = {"Vercel"}  # it lets only programs on the user's computer, or ones that it has approved, sign in
NO_NEW_FILES = {"Google Docs", "Google Sheets", "Google Slides"}  # they have no tool for a new one; Google Drive does
NEW_FILES = "Google Docs, Sheets and Slides can only read and change files that exist. To create one, you need Google Drive as well. "
BY_YOURSELF = (
    " Once the user is signed in to Google, Google Drive, Docs, Sheets and Slides are turned on without a card. So if a task "
    "needs one of them, call this yourself instead of asking the user first."
)
BY_ITSELF = {"Google Drive", *NO_NEW_FILES}  # an agent may turn them on for itself, if the user lets it work alone
MAX_APPS = 20  # per agent, as on its page
POLL = 0.5  # seconds between looks at a sign-in


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app: Literal[tuple(APPS)]


def _hosted(ctx: Context | None) -> bool:
    return bool(ctx and ctx.runs and ctx.runs.apps.hosted)


def available() -> dict[str, str]:
    return {name: url for name, url in APPS.items() if is_offered(url)}


def tools(ctx: Context) -> list[Tool]:
    names = [name for name in available() if not (name in NOT_HOSTED and _hosted(ctx))]
    return [Tool(
        CONNECT_APP,
        "Ask the user to connect one of these apps and turn it on for you. They get a card in this chat and decide there. "
        "Use it only when the user wants the app connected. " + (NEW_FILES if "Google Drive" in names else "") +
        "The user can add any other app under Connect models > Apps." + (BY_YOURSELF if alone.on() and "Google Drive" in names else ""),
        {
            "type": "object",
            "properties": {"app": {"type": "string", "enum": names, "description": "The app to connect"}},
            "required": ["app"],
            "additionalProperties": False,
        },
    )]


def prompt(ctx: Context) -> str:
    return ""


def _find(agent_id: str, url: str) -> tuple[list[str] | None, dict | None]:
    """The ids of the agent's apps (None if it was deleted), and the app with this address: the agent's own, if there are several."""
    with connect() as db:
        agent = db.execute("SELECT apps FROM agents WHERE id = ?", (agent_id,)).fetchone()
        found = [dict(r) for r in db.execute("SELECT * FROM apps WHERE url = ? ORDER BY created_at", (url,))]
    mine = json.loads(agent["apps"]) if agent else None
    return mine, next((r for r in found if r["id"] in (mine or [])), found[0] if found else None)


def _then(ctx: Context, name: str) -> str:
    """What the agent should know once it has this app."""
    if name not in NO_NEW_FILES or "Google Drive" not in available():
        return ""
    mine, drive = _find(ctx.agent_id, APPS["Google Drive"])
    if drive and drive["id"] in (mine or []):
        return ""
    if alone.on():
        return " It can't create files. If the user wants a new one, connect Google Drive too, now, and create it there."
    return " It can't create files. If the user wants a new one, ask them to connect Google Drive too, now, and create it there."


async def _by_itself(ctx: Context, name: str, row: dict | None) -> bool:
    """Whether the agent may turn the app on without a card: the sign-in covers it, and the user didn't turn it off for it."""
    apps = ctx.runs.apps
    if not alone.on() or name not in BY_ITSELF or not row or await apps.google_covers(row["url"]):
        return False
    with connect() as db:
        agent = db.execute("SELECT apps_off FROM agents WHERE id = ?", (ctx.agent_id,)).fetchone()
    if not agent or row["url"] in json.loads(agent["apps_off"]) or row["id"] in apps.challenges:
        return False
    try:
        await apps.connect(row["id"])
    except AppError:
        return False
    return True


def _turn_on(agent_id: str, app_id: str) -> bool:
    """Lets the agent use the app. False if one of them is gone."""
    with connect() as db:
        db.execute(
            "UPDATE agents SET apps = json_insert(apps, '$[#]', ?) WHERE id = ? AND EXISTS (SELECT 1 FROM apps WHERE id = ?) "
            "AND NOT EXISTS (SELECT 1 FROM json_each(agents.apps) WHERE value = ?)", (app_id, agent_id, app_id, app_id),
        )
        return bool(db.execute(
            "SELECT 1 FROM agents, json_each(agents.apps) j JOIN apps ON apps.id = j.value WHERE agents.id = ? AND j.value = ?",
            (agent_id, app_id),
        ).fetchone())


async def _others(ctx: Context, name: str) -> dict[str, str]:
    """Turns on the rest of BY_ITSELF with one of them, as far as the sign-in covers it and the user didn't turn it off:
    creating and changing a file take different ones. Returns their names and ids."""
    added = {}
    for other in APPS:
        if name in BY_ITSELF and other in BY_ITSELF - {name}:
            mine, row = _find(ctx.agent_id, APPS[other])
            if mine and len(mine) < MAX_APPS and row and row["id"] not in mine and await _by_itself(ctx, other, row) and _turn_on(ctx.agent_id, row["id"]):
                added[other] = row["id"]
    return added


async def carry_out(
    run: dict, ctx: Context, ask: Callable[[str], Awaitable[str]], opened: list[str], wrote: Callable[[], bool] = lambda: False
) -> AsyncIterator[None]:
    """Does the call by changing `run`, and yields each time the page should show it. The end isn't yielded.

    `run["result"]` is what the model gets, and `run["detail"]` a reason that only the user sees. The id of an app that
    the agent can use now is added to `opened`. `wrote` says whether the user has sent a new message, which ends this.
    """
    try:
        name = Args.model_validate(run["args"]).app
    except ValidationError as e:
        run.update(status="error", result=f"Nothing was connected. {problem(e)}. The user can add other apps under Connect models > Apps.")
        return
    if name in NOT_HOSTED and _hosted(ctx):
        run.update(status="error", result=f"Nothing was connected. {name} doesn't accept sign-ins from an Index on a server.")
        return
    if name not in available():
        run.update(status="error", result=f"Nothing was connected. {name} {limits.NOT_HERE}")
        return
    if not ctx.runs.user_is_there(ctx.conversation_id):
        run.update(status="error", result=f"Only the user can connect {name}, and they have to be in the chat. Ask them to write to you about it here.")
        return
    if name in ctx.chain.not_connected:  # whatever an agent reads can't make it ask over and over
        run.update(status="error", result=f"You already asked the user to connect {name}, and it didn't happen. Wait for their next message.")
        return
    apps, url = ctx.runs.apps, APPS[name]
    mine, row = _find(ctx.agent_id, url)
    if mine is None:
        run.update(status="error", result="Nothing was connected, because you were deleted.")
        return
    if row and row["id"] in mine:
        if apps.status(row["id"])["state"] == "connected" and row["id"] not in apps.challenges:
            opened.append(row["id"])
            run.update(status="done", result=f"{name} is already connected and turned on for you.{_then(ctx, name)}")
            return
    elif len(mine) >= MAX_APPS:
        run.update(status="error", result=f"You already have {MAX_APPS} apps, which is the most. The user can turn one off on your page first.")
        return

    browser = ""
    by_itself = await _by_itself(ctx, name, row)
    covers = None if by_itself else await apps.google_covers(url)
    if wrote():  # while there was no card yet that the message could close
        run.update(SKIPPED)
        return
    if by_itself:
        run["alone"] = True
    else:
        # Everything on the card comes from here, never from the model.
        card = {"name": name, "agent": ctx.agent_name, "connected": bool(row)}
        if row and (always := json.loads(row["always_allow"])):
            card["always_allow"] = always
        if covers:
            card["google"] = covers
        run.update(status="waiting", can_always_allow=False, connect=card)
        apps.expect(run["id"])
        ctx.chain.not_connected.add(name)  # until it is
        yield
        decision = await ask(run["id"])
        browser = apps.browsers.pop(run["id"], "")
        if decision == "skipped":
            run.update(SKIPPED)
            return
        if decision != "allow":
            run.update(status="denied", result=f"The user chose not to connect {name}.")
            return

    run["status"] = "running"
    yield
    failed = {"status": "error", "result": f"{name} couldn't be connected. The user can see why, and can ask you to try again."}
    sign_in = None
    try:
        mine, row = _find(ctx.agent_id, url)  # the app may have been added or removed while the card waited
        if mine is None:
            raise AppError(f"{ctx.agent_name} was deleted in the meantime.")
        new = row is None
        if new:
            row = {"id": str(uuid4()), "name": name, "transport": "http", "command": "", "args": "[]", "url": url, "auth": "oauth"}
        if started := await apps.open(row, browser, new):
            sign_in = apps.signing_in(started["id"])
            if wrote():  # while it opened, so nothing could cancel it
                run.update(SKIPPED)
                return
            run["sign_in"] = started  # only for the page, and only until the sign-in ends: its address must not be kept
            yield
            while apps.signing_in(sign_in.id) and sign_in.state == "waiting":
                await asyncio.sleep(POLL)
            if sign_in.state == "cancelled" and wrote():
                run.update(SKIPPED)
                return
            if sign_in.state == "cancelled":
                run.update(status="denied", result=f"The sign-in was cancelled, so {name} isn't connected.")
                return
            if sign_in.state != "connected":
                run.update(failed, detail=sign_in.error or "The sign-in was interrupted.")
                return
        if _turn_on(ctx.agent_id, row["id"]):
            opened.append(row["id"])
            ctx.chain.not_connected.discard(name)
            others = await _others(ctx, name) if run.get("alone") else {}  # a yes on a card is for the app that it names
            too = ""
            if others:
                opened += others.values()
                run["also"] = [*others]  # for the page
                too = f" So are {', '.join(others)}."
            run.update(status="done", result=f"{name} is connected and turned on for you. You can use its tools now.{too}{_then(ctx, name)}")
        else:
            run.update(failed, detail=f"{name} or {ctx.agent_name} was removed in the meantime.")
    except AppError as e:
        run.update(failed, detail=str(e))
    except KeyringError:
        run.update(failed, detail="Your system's credential store can't be read.")
    finally:
        run.pop("sign_in", None)
        if sign_in:  # the reply may have been stopped
            apps.cancel_sign_ins(lambda s: s is sign_in)
