"""The user's rules for Auto review."""

from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints

from ..database.db import connect

MAX_RULES = 20  # of each kind

router = APIRouter()


class RuleIn(BaseModel):
    effect: Literal["allow", "ask"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


@router.get("/rules")
def list_rules() -> list[dict]:
    with connect() as db:
        return [dict(r) for r in db.execute("SELECT id, effect, content FROM approval_rules ORDER BY created_at")]


@router.post("/rules")
def add_rule(r: RuleIn) -> dict:
    rule = {"id": str(uuid4()), "effect": r.effect, "content": r.content}
    with connect() as db:
        added = db.execute(
            "INSERT INTO approval_rules (id, effect, content) SELECT :id, :effect, :content "
            "WHERE (SELECT count(*) FROM approval_rules WHERE effect = :effect) < :most",
            {**rule, "most": MAX_RULES},
        ).rowcount
    if not added:
        raise HTTPException(400, f"You can have up to {MAX_RULES} rules of each kind")
    return rule


@router.delete("/rules/{rid}")
def delete_rule(rid: str) -> None:
    with connect() as db:
        if db.execute("DELETE FROM approval_rules WHERE id = ?", (rid,)).rowcount == 0:
            raise HTTPException(404, "Not found")
