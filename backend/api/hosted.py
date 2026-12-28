"""What the gateway of a hosted Index needs: whether it may stop this process, and a copy of the data."""

import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime

from fastapi import APIRouter, Request
from fastapi.responses import Response

from ..database.db import connect

router = APIRouter()


def seen(request: Request) -> None:
    """A dependency of every route: notes when the user last did something.

    Reading doesn't count, because an open page asks for news every few seconds, even in a forgotten tab.
    """
    if request.method != "GET":
        request.app.state.active_at = time.monotonic()


@router.get("/idle")
async def idle(request: Request) -> dict:
    state = request.app.state
    runs = state.scheduler.runs
    # Waiting for an approval is a turn too. A sign-in to an app would be lost if Index stopped, and waits 10 minutes at most.
    busy = bool(runs.live or runs.background or runs.apps.any_signing_in())
    if busy or not hasattr(state, "active_at"):
        state.active_at = time.monotonic()
    with connect() as db:
        following = db.execute("SELECT min(next_run_at) FROM routine_plans WHERE NOT paused").fetchone()[0]
    return {"busy": busy, "idle_seconds": int(time.monotonic() - state.active_at), "next_run_at": following}


@router.get("/backup")
def backup() -> Response:
    """The database as it is at this moment. Keys, sign-ins and workspace files are not in it."""
    # ponytail: copied in memory, so no file with every chat can be left behind; use a file once databases outgrow that
    with connect() as db, closing(sqlite3.connect(":memory:")) as copy:
        db.backup(copy)
        copy.execute("PRAGMA temp_store = MEMORY")
        copy.execute("VACUUM")  # without the room that deleted files leave, or backups would never get smaller again
        data = copy.serialize()
    return Response(data, media_type="application/vnd.sqlite3", headers={
        "Content-Disposition": f'attachment; filename="index-{datetime.now(UTC):%Y-%m-%d}.sqlite"', "Cache-Control": "no-store",
    })
