import sqlite3
from uuid import uuid4

from fastapi import APIRouter, HTTPException

from ..core.skills import SkillIn, library
from ..database.db import connect

router = APIRouter()


def write(sql: str, sid: str, s: SkillIn) -> dict:
    try:
        with connect() as db:
            if not db.execute(sql, (s.name, s.description, s.instructions, sid)).rowcount:
                raise HTTPException(404, "Not found")
            return dict(db.execute("SELECT * FROM skills WHERE id = ?", (sid,)).fetchone())
    except sqlite3.IntegrityError as e:
        raise HTTPException(400, f"There is already a skill called {s.name}") from e


@router.get("/skills")
def list_skills() -> list[dict]:
    return library()


@router.post("/skills")
def add_skill(s: SkillIn) -> dict:
    return write("INSERT INTO skills (name, description, instructions, id) VALUES (?, ?, ?, ?)", str(uuid4()), s)


@router.put("/skills/{sid}")
def update_skill(sid: str, s: SkillIn) -> dict:
    return write(
        "UPDATE skills SET name = ?, description = ?, instructions = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
        "WHERE id = ?", sid, s,
    )


@router.delete("/skills/{sid}")
def delete_skill(sid: str) -> None:
    with connect() as db:
        if not db.execute("DELETE FROM skills WHERE id = ?", (sid,)).rowcount:
            raise HTTPException(404, "Not found")
