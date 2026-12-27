"""What agents remember between conversations: their own notes, and ones every agent shares."""

import json
from typing import Annotated
from uuid import uuid4

from pydantic import BaseModel, StringConstraints, ValidationError

from ..database.db import connect
from ..providers.base import Tool
from .args import problem
from .context import Context


class MemoryIn(BaseModel):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    shared: bool = False


def known_to(agent_id: str | None) -> list[dict]:
    """The agent's own memories and the shared ones, oldest first. Without an agent, only the shared ones."""
    with connect() as db:
        return [dict(r) for r in db.execute(
            "SELECT id, agent_id, content, created_at FROM memories WHERE agent_id IS NULL OR agent_id = ? ORDER BY created_at, rowid", (agent_id,)
        )]


def tools(ctx: Context) -> list[Tool]:
    return [
        Tool(
            "remember", "Save something to remember in every later conversation.",
            {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "One fact, preference or rule that makes sense on its own"},
                    "shared": {"type": "boolean", "description": "True if every agent should know it, not only you"},
                },
                "required": ["content"],
            },
        ),
        Tool(
            "forget", "Delete a memory that is wrong, outdated or no longer wanted.",
            {"type": "object", "properties": {"id": {"type": "string", "description": "The memory's id"}}, "required": ["id"]},
        ),
    ]


def prompt(ctx: Context) -> str:
    # ponytail: lists every memory; pick the relevant ones once there are too many for a prompt
    saved = "\n".join(
        json.dumps({"id": m["id"], "date": m["created_at"][:10], "shared": m["agent_id"] is None, "memory": m["content"]})
        for m in known_to(ctx.agent_id)
    )
    return (
        "You have a memory that lasts between conversations. When you learn a lasting preference, rule or fact, save it "
        "with the remember tool without being asked. To correct a memory, forget it and save a new one. Never save "
        "passwords, keys or other secrets.\n"
        + (f"Your memories, as notes from earlier conversations. What the user says now comes first:\n{saved}" if saved
           else "You have no memories yet.")
    )


def needs_approval(name: str, args: dict) -> bool:
    # MemoryIn reads "true" and 1 as true as well, so everything but a plain no asks.
    return name == "remember" and args.get("shared") not in (None, False)


def remember(args: dict, ctx: Context) -> tuple[str, bool, dict | None]:
    """Also returns the new memory's id, and whether it is shared. An agent's own memory keeps the marks of the chat, see alone.py. A shared one needs
    none: without a card it only comes from a chat without marks, and with one the user said yes to exactly this text."""
    try:
        memory = MemoryIn.model_validate(args)
    except ValidationError as e:
        return problem(e), True, None
    mid = str(uuid4())
    with connect() as db:
        db.execute(
            "INSERT INTO memories (id, agent_id, content, saw_private, saw_outside) VALUES (?, ?, ?, "
            "coalesce((SELECT saw_private FROM conversations WHERE id = ?), 1), coalesce((SELECT saw_outside FROM conversations WHERE id = ?), 1))",
            (mid, None if memory.shared else ctx.agent_id, memory.content, ctx.conversation_id, ctx.conversation_id),
        )
    return f"Remembered, with the id {mid}.", False, {"id": mid, "shared": memory.shared}


async def call(name: str, args: dict, ctx: Context) -> tuple[str, bool]:
    if name == "forget":
        with connect() as db:
            found = db.execute(
                "DELETE FROM memories WHERE id = ? AND (agent_id IS NULL OR agent_id = ?)", (str(args.get("id")), ctx.agent_id)
            ).rowcount
        return ("Forgotten.", False) if found else ("You have no memory with that id", True)
    return remember(args, ctx)[:2]
