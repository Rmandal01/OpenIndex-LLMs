"""Lets agents run commands and work with files on this computer.

The file tools can't leave the workspace folder. Commands only start there: they can do whatever the user can, so by
default every one waits for the user's approval, and Auto review never gives it.
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from .. import limits
from ..database.db import connect, data_dir
from ..providers.base import Tool
from .apps import MAX_RESULT, cut
from .context import Context

RUN_COMMAND = "run_command"
TIMEOUT = 120
LOCKED = "The owner of this Index has turned commands off."
MAX_BYTES = MAX_RESULT * 4  # enough for MAX_RESULT characters of UTF-8


def _schema(**properties: str) -> dict:
    return {
        "type": "object", "required": list(properties),
        "properties": {name: {"type": "string", "description": about} for name, about in properties.items()},
    }


TOOLS = [
    Tool(
        RUN_COMMAND, "Run a shell command on the user's computer. It starts in the workspace folder and is stopped after 2 minutes.",
        _schema(command="The command to run"),
    ),
    Tool("read_file", "Read a text file in the workspace folder.", _schema(path="The file's path in the workspace")),
    Tool(
        "write_file", "Create or replace a text file in the workspace folder.",
        _schema(path="The file's path in the workspace", content="The whole new content of the file"),
    ),
]


def execution() -> str:
    """The user's setting: 'ask', 'always' or 'never'. Anything else counts as 'ask'."""
    if limits.current.limited:
        return "never"
    with connect() as db:
        row = db.execute("SELECT value FROM settings WHERE key = 'execution'").fetchone()
    value = json.loads(row["value"]) if row else "ask"
    return value if value in ("always", "never") else "ask"


def workspace() -> Path:
    path = data_dir() / "workspace"
    path.mkdir(exist_ok=True, mode=0o700)
    return path.resolve()


def tools(ctx: Context) -> list[Tool]:
    return [] if execution() == "never" else TOOLS


def prompt(ctx: Context) -> str:
    if execution() == "never":
        return ""
    return (
        f"You can run commands on the user's computer ({sys.platform}) and read and write files in the workspace folder, "
        f"{json.dumps(str(workspace()))}. Only do what the user's request needs."
    )


def needs_approval(name: str, args: dict) -> bool:
    # Writing asks too: a later command could run the file, and its approval card wouldn't show what is inside.
    return name != "read_file" and execution() != "always"


async def call(name: str, args: dict, ctx: Context) -> tuple[str, bool]:
    if execution() == "never":  # it may have been turned off while the agent was replying
        return LOCKED if limits.current.limited else "The user has turned off access to this computer", True
    tool = next(t for t in TOOLS if t.name == name)
    for field in tool.schema["required"]:
        if not isinstance(args.get(field), str) or (field != "content" and not args[field].strip()):
            return f"Give the {field} as text", True
    try:
        if name == RUN_COMMAND:
            return await _run(args["command"])
        if name == "read_file":
            return await asyncio.to_thread(_read, args["path"])
        return await asyncio.to_thread(_write, args["path"], args["content"])
    except (OSError, ValueError, RuntimeError) as e:
        return f"That didn't work: {e}", True


# Files


def _inside(path: str) -> Path | None:
    """The real location of a workspace path with symlinks followed, or None if that is outside the workspace."""
    root = workspace()
    real = (root / path).resolve()
    return real if real.is_relative_to(root) else None


def _read(path: str) -> tuple[str, bool]:
    file = _inside(path)
    if not file:
        return "That path is outside the workspace folder", True
    if not file.is_file():
        return "There is no such file in the workspace folder", True
    with file.open("rb") as f:
        return cut(f.read(MAX_BYTES + 1).decode("utf-8", "replace")), False


def _write(path: str, content: str) -> tuple[str, bool]:
    file = _inside(path)
    if not file:
        return "That path is outside the workspace folder", True
    if file.exists() and not file.is_file():
        return "That path isn't a file", True
    data = content.encode()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(data)
    return "Saved", False


# Commands


def _kill(process: asyncio.subprocess.Process) -> None:
    """Ends the command and everything it started."""
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False)
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


async def _run(command: str) -> tuple[str, bool]:
    process = await asyncio.create_subprocess_shell(
        command, cwd=workspace(), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, start_new_session=True,
    )
    output, note = bytearray(), ""
    try:
        async with asyncio.timeout(TIMEOUT):
            while chunk := await process.stdout.read(65536):
                output += chunk[:MAX_BYTES + 1 - len(output)]  # the rest is read and dropped, so memory stays bounded
            if code := await process.wait():
                note = f"[exit code {code}]"
    except TimeoutError:
        note = f"[stopped after {TIMEOUT} seconds]"
    finally:
        _kill(process)
    text = cut(output.decode("utf-8", "replace"))
    return "\n".join(filter(None, [text, note])), bool(note)
