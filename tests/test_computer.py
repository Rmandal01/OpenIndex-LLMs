"""The computer tools: what asks for approval, the walls of the workspace, and how commands end."""

import asyncio
import os
import sys
import time

import pytest

from backend.core import computer
from backend.core.apps import CUT_OFF
from backend.database.db import data_dir

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX commands")


@pytest.fixture
def execution(client):
    return lambda value: client.patch("/api/settings", json={"execution": value})


def call(name, **args):
    return asyncio.run(computer.call(name, args, None))


def gone(pid):
    """Whether the process has ended (a zombie nobody has collected counts as ended)."""
    for _ in range(50):
        try:
            with open(f"/proc/{pid}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return True
        except (FileNotFoundError, ProcessLookupError):
            return True
        time.sleep(0.05)
    return False


# Approval


def test_commands_and_writes_ask_unless_the_user_changes_the_setting(client, execution):
    def asks():
        return [computer.needs_approval(t.name, {}) for t in computer.tools(None)]

    assert asks() == [True, False, True]  # run_command, read_file, write_file
    execution("always")
    assert asks() == [False, False, False]
    execution("ask")
    assert asks() == [True, False, True]


def test_only_the_three_settings_are_accepted(client, execution):
    assert execution("yes").status_code == 422
    assert computer.execution() == "ask"


def test_never_removes_the_tools_and_refuses_calls_already_made(client, execution):
    execution("never")
    assert computer.tools(None) == [] and computer.prompt(None) == ""
    result, failed = call("run_command", command="touch made")
    assert failed and "turned off" in result
    assert not (data_dir() / "workspace" / "made").exists()


# Files


def test_files_are_written_and_read_in_the_workspace(client):
    assert call("write_file", path="notes/a.txt", content="héllo\n") == ("Saved", False)
    assert (data_dir() / "workspace" / "notes" / "a.txt").read_bytes() == "héllo\n".encode()
    assert call("read_file", path="notes/a.txt") == ("héllo\n", False)
    assert call("write_file", path="notes/a.txt", content="") == ("Saved", False)
    assert call("read_file", path="missing.txt")[1]


@pytest.fixture
def outside(client, tmp_path):
    """A secret next to the workspace, with symlinks to it, to its folder and to a file that doesn't exist yet."""
    (tmp_path / "secret.txt").write_text("secret")
    (tmp_path / "workspace-other").mkdir()
    (tmp_path / "workspace-other" / "secret.txt").write_text("secret")
    root = computer.workspace()
    (root / "file").symlink_to(tmp_path / "secret.txt")
    (root / "folder").symlink_to(tmp_path)
    (root / "chain").symlink_to(root / "file")
    (root / "new").symlink_to(tmp_path / "new.txt")
    return tmp_path


@pytest.mark.parametrize("path", [
    "../secret.txt", "a/../../secret.txt", "../workspace-other/secret.txt", "{outside}/secret.txt",
    "file", "chain", "folder/secret.txt", "new", "folder/new.txt",
])
def test_file_tools_cannot_leave_the_workspace(outside, path):
    path = path.format(outside=outside)
    for result, failed in (call("read_file", path=path), call("write_file", path=path, content="x")):
        assert failed and "outside the workspace" in result
    assert (outside / "secret.txt").read_text() == "secret" and not (outside / "new.txt").exists()


def test_a_symlink_inside_the_workspace_works(client):
    call("write_file", path="real.txt", content="ok")
    (computer.workspace() / "link").symlink_to("real.txt")
    assert call("read_file", path="link") == ("ok", False)


@pytest.mark.parametrize("args", [{}, {"path": 5}, {"path": " "}, {"path": "a\0b"}, {"path": "."}, {"path": "pipe"}, {"path": "loop"}])
def test_bad_paths_are_tool_errors(client, args):
    os.mkfifo(computer.workspace() / "pipe")  # reading one would wait for ever
    (computer.workspace() / "loop").symlink_to("loop")
    assert call("read_file", **args)[1]
    assert call("write_file", content="x", **args)[1]


# Commands


def test_a_command_starts_in_the_workspace_and_reports_its_exit_code(client):
    assert call("run_command", command="pwd") == (f"{computer.workspace()}\n", False)
    result, failed = call("run_command", command="echo oops >&2; exit 3")
    assert failed and "oops" in result and "[exit code 3]" in result
    assert call("run_command", command="cat") == ("", False)  # there is no input to wait for
    for bad in ({}, {"command": 5}, {"command": " "}, {"command": "a\0b"}):
        assert call("run_command", **bad)[1]


def test_output_is_cut(client):
    result, failed = call("run_command", command="head -c 5000000 /dev/zero | tr '\\0' x")
    assert not failed and result.endswith(CUT_OFF) and len(result) == computer.MAX_RESULT + len(CUT_OFF)


def test_a_slow_command_is_stopped_and_keeps_its_output(client, monkeypatch):
    monkeypatch.setattr(computer, "TIMEOUT", 0.5)
    result, failed = call("run_command", command="echo $$; sleep 60")
    assert failed and "stopped after" in result
    assert gone(int(result.split()[0]))


def test_stopping_kills_everything_the_command_started(client):
    pids = computer.workspace() / "pids"

    async def go():
        task = asyncio.create_task(computer.call("run_command", {"command": "sleep 60 & echo $! $$ > pids; wait"}, None))
        while not (pids.exists() and pids.read_text().strip()):
            await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(go(), 10))
    assert all(gone(int(pid)) for pid in pids.read_text().split())


def test_nothing_is_left_running_after_a_command(client):
    result, failed = call("run_command", command="sleep 60 >/dev/null 2>&1 & echo $!")
    assert not failed and gone(int(result))
