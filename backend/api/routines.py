from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import limits
from ..core import routines
from ..core.routines import RoutineIn
from ..database.db import connect

router = APIRouter()


@Depends
def NotForGuests() -> None:
    if limits.current.guest:
        raise HTTPException(400, f"Routines {limits.NOT_FOR_GUESTS}")


class RoutinePatch(BaseModel):
    paused: bool


def found(routine: dict | None) -> dict:
    if not routine:
        raise HTTPException(404, "Not found")
    return routine


@router.get("/routines")
def list_routines() -> list[dict]:
    return routines.every()


@router.post("/routines", dependencies=[NotForGuests])
def add_routine(r: RoutineIn) -> dict:
    try:
        return routines.create(r)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.put("/routines/{rid}", dependencies=[NotForGuests])
def update_routine(rid: str, r: RoutineIn) -> dict:
    old = found(routines.get(rid))
    try:
        return found(routines.update(old, r))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.patch("/routines/{rid}", dependencies=[NotForGuests])
def pause_routine(rid: str, p: RoutinePatch) -> dict:
    old = found(routines.get(rid))
    try:
        return found(routines.pause(old, p.paused))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/routines/{rid}")
def delete_routine(rid: str) -> None:
    with connect() as db:
        if not db.execute("DELETE FROM routines WHERE id = ?", (rid,)).rowcount:
            raise HTTPException(404, "Not found")


@router.post("/routines/{rid}/test", dependencies=[NotForGuests])
async def test_routine(rid: str, request: Request) -> dict:
    """Runs it once now, without changing when it runs next."""
    found(routines.get(rid))
    if not request.app.state.scheduler.run_now(rid):
        raise HTTPException(400, "This routine is already running")
    return found(routines.get(rid))


@router.post("/routines/runs/{run_id}/again", dependencies=[NotForGuests])
async def ask_again(run_id: str, request: Request) -> None:
    """The user is there now, for a run whose question nobody answered."""
    if not request.app.state.scheduler.ask_again(run_id):
        raise HTTPException(400, "This isn't open any more, or the routine is running at the moment")


@router.delete("/routines/runs/{run_id}/needs-you")
def dismiss(run_id: str) -> None:
    """Takes away the mark, and those of the routine's earlier runs in the same chat."""
    with connect() as db:
        if run := db.execute("SELECT needs_you, routine_id FROM routine_runs WHERE id = ?", (run_id,)).fetchone():
            routines.seen_to(db, run["needs_you"], run["routine_id"])
