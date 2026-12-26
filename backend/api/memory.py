from fastapi import APIRouter, HTTPException

from ..core import memory
from ..database.db import connect

router = APIRouter()


@router.get("/memories")
def list_memories(agent_id: str | None = None) -> list[dict]:
    return memory.known_to(agent_id)


@router.delete("/memories/{mid}")
def delete_memory(mid: str) -> None:
    with connect() as db:
        if not db.execute("DELETE FROM memories WHERE id = ?", (mid,)).rowcount:
            raise HTTPException(404, "Not found")
