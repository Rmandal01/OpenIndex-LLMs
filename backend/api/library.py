"""What an agent made or linked, for its page. Only from its saved replies; the page finds the links in them, with the parser that shows them."""

import json

from fastapi import APIRouter

from ..core.alone import OWN_REPLY
from ..database.db import connect

router = APIRouter()
REPLIES = 50  # for each request
SHORT = 300  # characters. An id or a title has fewer, and the text of a document isn't needed


def _step(run: dict) -> dict:
    return {
        **{k: run[k] for k in ("app", "status", "made", "document") if k in run},
        "args": {k: v for k, v in run["args"].items() if isinstance(v, str) and len(v) <= SHORT},
    }


@router.get("/agents/{aid}/library")
def library(aid: str, before: int | None = None) -> dict:
    """The agent's newest replies that may hold a link or a document. `more`: there are older ones, from before the last one's `seq`."""
    with connect() as db:
        found = db.execute(
            f"""
            SELECT m.seq, m.id, m.conversation_id, m.created_at, m.content, m.tools FROM messages m
            WHERE m.conversation_id IN (SELECT id FROM conversations WHERE agent_id = ? UNION SELECT conversation_id FROM conversation_agents)
            AND m.role = 'assistant' AND {OWN_REPLY} AND m.seq < ?
            AND (instr(m.content, '://') OR instr(m.content, 'www.') OR instr(m.tools, '"made":') OR instr(m.tools, '"document":'))
            ORDER BY m.seq DESC LIMIT ?
            """,
            (aid, aid, 2**62 if before is None else before, REPLIES + 1),
        ).fetchall()
    return {
        "replies": [{**r, "tools": [_step(t) for t in json.loads(r["tools"]) if "made" in t or "document" in t]} for r in map(dict, found[:REPLIES])],
        "more": len(found) > REPLIES,
    }
