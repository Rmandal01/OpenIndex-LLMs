"""Direct messages: an agent in a one-to-one chat writes to another agent, which answers in its own chat."""

import json

from ..database.db import connect
from ..providers.base import Tool
from .alone import marks, saw
from .context import Context

MESSAGE_AGENT = "message_agent"
MAX_HOPS = 8  # messages in one chain, so agents can't write back and forth forever
MAX_MESSAGES = 20  # in total after one message by the user or a routine, however many agents it spreads to


def _others(ctx: Context) -> list[dict]:
    """The agents this one can write to. None in a group chat, which has hand_off."""
    with connect() as db:
        return [dict(r) for r in db.execute(
            "SELECT id, name, label FROM agents WHERE id != ? AND NOT hidden "
            "AND EXISTS (SELECT 1 FROM conversations WHERE id = ? AND agent_id = ?) ORDER BY name",
            (ctx.agent_id, ctx.conversation_id, ctx.agent_id),
        )]


def tools(ctx: Context) -> list[Tool]:
    others = _others(ctx)
    if not others:
        return []
    return [Tool(
        MESSAGE_AGENT,
        "Send a message to another agent. They work on it in their own chat, after you, and can write back.",
        {
            "type": "object",
            "properties": {
                "to": {"type": "string", "enum": list(dict.fromkeys(a["name"] for a in others)), "description": "The agent to write to"},
                "message": {"type": "string", "description": "What you need, with all the context: they can't see this chat"},
            },
            "required": ["to", "message"],
        },
    )]


def prompt(ctx: Context) -> str:
    others = _others(ctx)
    if not others:
        return ""
    return (
        f"Other agents you can write to with {MESSAGE_AGENT}: "
        f"{json.dumps([{'name': a['name'], 'label': a['label']} for a in others])}. Write to one only when their help is "
        "needed. They don't see this chat, and you don't see theirs. An answer arrives here later as a new message. "
        f"To answer an agent that wrote to you, use {MESSAGE_AGENT}: your reply here is shown only to the user."
    )


def needs_approval(name: str, args: dict) -> bool:
    return False


async def call(name: str, args: dict, ctx: Context) -> tuple[str, bool]:
    to, message = args.get("to"), args.get("message")
    named = [a for a in _others(ctx) if isinstance(to, str) and a["name"].lower() == to.strip().lower()]
    if not named:
        return f"There is no agent called {to} you can write to", True
    if len(named) > 1:
        return f"More than one agent is called {named[0]['name']}. Ask the user to rename one.", True
    if not isinstance(message, str) or not message.strip():
        return "Write a message", True
    if ctx.hops >= MAX_HOPS:
        return f"Not sent: agents have already written {MAX_HOPS} messages in a row. Tell the user where things stand.", True
    if ctx.chain.messages >= MAX_MESSAGES:
        return f"Not sent: agents have already written {MAX_MESSAGES} messages about this. Tell the user where things stand.", True
    ctx.chain.messages += 1
    conversation_id = ctx.runs.agent_conversation(named[0]["id"])
    saw(conversation_id, *marks(ctx.conversation_id))  # the message may hold some of it
    ctx.runs.start(conversation_id, message, "agent", ctx.agent_name, ctx.hops + 1, ctx.chain)
    return f"Sent to {named[0]['name']}. If they answer, it arrives as a new message.", False
