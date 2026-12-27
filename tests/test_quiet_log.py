"""What a hosted Index logs: the type of an error and where it happened, never a text that can hold the user's data."""

import logging
import subprocess
import sys

from backend import quiet_log

START = '''
import asyncio, gc, logging, threading
from types import SimpleNamespace
import httpx, uvicorn
from fastapi import FastAPI
from backend import quiet_log
from backend.core import chat, runs
from backend.core.apps import Apps
from backend.core.runs import Runs

quiet_log.install()

def fail(*_, **__):
    try:
        raise ValueError("MARKER in the cause")
    except ValueError as e:
        raise LookupError("MARKER in the text") from e
'''
WAYS = {
    "turn": '''
async def go():
    chat.prepare = lambda *a, **k: SimpleNamespace()
    chat.run = fail
    runs = Runs(Apps("http://127.0.0.1:1"))
    await runs._in_background("c", "MARKER", "routine", "MARKER", 0, chat.Chain())
runs._model = lambda _: ("p", "m")
asyncio.run(go())
''',
    "request": '''
app = FastAPI()
app.get("/MARKER")(lambda: fail())
async def go():
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="warning", log_config=None))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    async with httpx.AsyncClient() as client:
        assert (await client.get(f"http://127.0.0.1:{port}/MARKER")).status_code == 500
    server.should_exit = True
    await task
asyncio.run(go())
''',
    "forgotten task": '''
async def go():
    async def work():
        fail()
    asyncio.create_task(work())
    await asyncio.sleep(0.01)
    gc.collect()
asyncio.run(go())
''',
    "thread": '''
thread = threading.Thread(target=fail)
thread.start()
thread.join()
''',
    "group": '''
async def go():
    async with asyncio.TaskGroup() as group:
        group.create_task(asyncio.to_thread(fail))
try:
    asyncio.run(go())
except Exception:
    logging.getLogger("library").exception("MARKER in a library's line")
''',
    "warning": '''
import warnings
warnings.warn("MARKER in a warning")
''',
    "place": '''
from backend import limits
limits.current = None
try:
    limits.refused("https://x.test")
except AttributeError:
    logging.getLogger("library").exception("MARKER")
''',
    "end": "fail()",
}


def test_errors_are_logged_without_their_text(tmp_path):
    code = START + "".join(WAYS.values())  # in one process, because it starts slowly
    env = {"INDEX_DATA_DIR": str(tmp_path), "PATH": ""}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, env=env)
    lines = [line for line in done.stderr.splitlines() if line]
    assert done.returncode == 1 and not done.stdout and "MARKER" not in done.stderr, done.stderr
    shown = dict(zip(WAYS, lines, strict=True))
    warning, place = shown.pop("warning"), shown.pop("place")
    assert all("LookupError at " in line for line in shown.values()) and "py.warnings" in warning, lines
    assert "AttributeError at limits.py:" in place  # the last line of Index, not the one that caught it


def test_the_lines_of_index_keep_their_text():
    line = logging.LogRecord("backend.x", logging.ERROR, str(quiet_log.HERE / "core" / "runs.py"), 1, "A turn failed", (), None)
    other = logging.LogRecord("mcp", logging.WARNING, "/x/mcp/client.py", 7, "Got %s", ("MARKER",), None)
    assert quiet_log.Quiet().format(line) == "ERROR | backend.x | A turn failed" and quiet_log.Quiet().format(other) == "WARNING | mcp | client.py:7"
