"""VercelCloud against a stand-in for `vercel.blob` that fails the way the real store does."""

import asyncio
import base64
import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from cloud import LAUNCH, VercelCloud


class BlobError(Exception):
    pass


@pytest.fixture
def store(monkeypatch):
    store = {}

    async def delete_blob(names, if_match=None):
        for name in names:
            if if_match and store.get(name) != if_match:
                raise BlobError("The specified key does not exist." if name not in store else "precondition failed")
            if name == "stuck":
                raise BlobError("unavailable")
            store.pop(name, None)

    async def put_blob(name, data, **_):
        if name in store or name == "stuck":
            raise BlobError("This blob already exists")
        store[name] = f"tag-{name}"
        return SimpleNamespace(etag=store[name])

    async def query_blobs(prefix):
        for name, tag in store.items():
            if name.startswith(prefix):
                yield SimpleNamespace(pathname=name, etag=tag, uploaded_at=datetime.now(UTC))

    blob = SimpleNamespace(BlobError=BlobError, delete_blob=delete_blob, put_blob=put_blob, query_blobs=query_blobs)
    monkeypatch.setitem(sys.modules, "vercel", SimpleNamespace(blob=blob))
    return store


def test_removing_with_a_tag(store):
    cloud = VercelCloud("x")

    async def go():
        tag = await cloud.add("lock", b"-")
        assert await cloud.add("lock", b"-") is None
        await cloud.remove(["lock"], "another")
        assert "lock" in store
        await cloud.remove(["lock"], tag)
        assert not store
        await cloud.remove(["lock"], tag)  # already gone: another instance cleared it
        await cloud.remove(["lock"])
        await cloud.remove([])

    asyncio.run(go())


def test_real_failures_are_not_hidden(store):
    cloud = VercelCloud("x")
    with pytest.raises(BlobError):
        asyncio.run(cloud.add("stuck", b"-"))
    store["stuck"] = "t"
    for tag in ("t", None):
        with pytest.raises(BlobError):
            asyncio.run(cloud.remove(["stuck"], tag))


def test_a_friends_part_of_the_store_is_apart(store, monkeypatch):
    owner = VercelCloud("index")
    ann, bob = owner.person("a" * 16), owner.person("b" * 16)
    assert (ann.name, ann.prefix) == (f"index-{'a' * 16}", f"person/{'a' * 16}/")

    async def get_blob(name, access):
        assert access == "private" and name in store
        return SimpleNamespace(body=name.encode())

    class Upload:
        def __init__(self, name, **_):
            self.name = name

        async def __aenter__(self):
            return self

        async def upload_part(self, _):
            pass

        async def __aexit__(self, *_):
            store[self.name] = "t"

    blob = sys.modules["vercel"].blob
    blob.get_blob, blob.multipart_upload_blob = get_blob, Upload

    async def chunks():
        yield b"x"

    async def go():
        for cloud in (owner, ann, bob):
            assert await cloud.add("lock", b"-") and await cloud.add("lock", b"-") is None
            await cloud.upload("backup/1", chunks())
            assert [s.name for s in await cloud.names("backup/")] == ["backup/1"]
            assert await cloud.read("lock") == cloud.prefix.encode() + b"lock"
        assert [s.name for s in await ann.names("")] == ["lock", "backup/1"]
        await ann.remove(["lock", "backup/1"])
        assert not await ann.names("") and len(store) == 4
        await bob.remove(["lock"], (await bob.names("lock"))[0].tag)
        assert set(store) == {"lock", "backup/1", f"{bob.prefix}backup/1"}
        with pytest.raises(ValueError):
            await owner.destroy()

    asyncio.run(go())


def test_how_long_a_sandbox_was_awake(monkeypatch):
    now = 1_000_000.0
    monkeypatch.setattr("cloud.time.time", lambda: now)

    def session(began, ended, status="stopped"):
        return SimpleNamespace(started_at=began and began * 1000, stopped_at=ended and ended * 1000, status=status)

    asked = []

    async def query_sessions(**options):
        asked.append(options)
        for s in (
            session(now - 100, None, "running"), session(None, None, "failed"), session(now - 300, None, "failed"),
            session(now - 1000, now - 800), session(now - 5000, now - 1900), session(now - 9000, now - 6000),
        ):
            yield s

    monkeypatch.setitem(sys.modules, "vercel", SimpleNamespace(sandbox=SimpleNamespace(query_sessions=query_sessions)))
    assert asyncio.run(VercelCloud("x").awake(now - 2000)) == 100 + 200 + 100
    assert asyncio.run(VercelCloud("x").awake(now - 1000)) == 100 + 200
    assert asked[0] == {"name": "x", "sort_order": "desc"}


def token(**claims):
    return "e30." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".x"


def test_only_this_projects_credentials_are_used(monkeypatch):
    used = []
    monkeypatch.setitem(sys.modules, "vercel", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "vercel.headers", SimpleNamespace(set_headers=used.append))
    cloud, mine = VercelCloud("x"), token(project_id="mine")
    monkeypatch.delenv("VERCEL_PROJECT_ID", raising=False)
    with pytest.raises(ValueError):
        cloud.use({"x-vercel-oidc-token": mine})
    monkeypatch.setenv("VERCEL_PROJECT_ID", "mine")
    for bad in (token(project_id="other"), token(), token(project_id=None), "x", "a.b.c", "..", "e30.W10.x"):
        with pytest.raises(ValueError):
            cloud.use({"x-vercel-oidc-token": bad})
    assert not used
    cloud.use({"x-vercel-oidc-token": mine, "x-other": "1"})
    cloud.use({})
    assert used == [{"x-vercel-oidc-token": mine}, None]


def test_index_starts_below_a_root_shell_with_no_secret_in_its_arguments(monkeypatch):
    calls = []

    async def create_command(*args, **options):
        calls.append((args, options))

    async def running(self):
        return SimpleNamespace(create_command=create_command), []

    monkeypatch.setattr(VercelCloud, "_running", running)
    asyncio.run(VercelCloud("x").start({"INDEX_TOKEN": "secret-1", "INDEX_SECRET_KEY": "secret-2"}))
    ((command, args), options), = calls
    # Not `sudo -u`: see LAUNCH.
    assert command == "sudo" and "-u" not in args and args[args.index("--") + 1:][:3] == ["sh", "-c", LAUNCH]
    assert "--hosted" in args and "--preserve-env=INDEX_TOKEN,INDEX_SECRET_KEY" in args
    assert "secret-" not in " ".join(args) and options["env"]["INDEX_TOKEN"] == "secret-1"


def launch(tmp_path, script):
    """Runs LAUNCH without root, so `setpriv` only drops its options."""
    fake = tmp_path / "setpriv"
    fake.write_text('#!/bin/sh\nwhile [ "${1#--}" != "$1" ]; do shift; done\nexec "$@"\n')
    fake.chmod(0o755)
    process = subprocess.Popen(
        ["sh", "-c", LAUNCH, "index", sys.executable, "-u", "-c", script, "--hosted"], stdout=subprocess.PIPE, text=True,
        env={"PATH": f"{tmp_path}:{os.environ['PATH']}"},
    )
    return process, int(process.stdout.readline())


def test_the_shell_passes_on_a_request_to_end_and_waits_for_the_saving(tmp_path):
    process, _ = launch(tmp_path, """
import os, signal, sys, time
def end(*_):
    time.sleep(0.5); print("saved"); sys.exit()
signal.signal(signal.SIGTERM, end); print(os.getpid()); time.sleep(30)""")
    process.terminate()
    assert process.communicate(timeout=10)[0] == "saved\n"


def test_the_shell_ends_with_an_index_that_was_frozen_and_killed(tmp_path):
    process, pid = launch(tmp_path, "import os, time; print(os.getpid()); time.sleep(30)")
    os.kill(pid, signal.SIGSTOP)
    time.sleep(0.3)
    assert process.poll() is None
    os.kill(pid, signal.SIGKILL)
    process.communicate(timeout=10)


# Finding out whether Index runs


class ApiError(Exception):
    def __init__(self, status_code, code=None):
        self.status_code, self.code = status_code, code


GONE = ApiError(404, "command_not_found_or_exited")


class Command:
    """Like Vercel's: it is listed without a return code until someone waits for it, also long after it ended."""

    returncode = None

    def __init__(self, started_at=5000, args=("sh", "--hosted"), error=None, dies_after_check=False):
        self.started_at, self.args, self.error, self.dies_after_check = started_at, args, error, dies_after_check
        self.got = []

    async def send_signal(self, signal):
        if self.error:
            raise self.error
        self.got.append(signal)
        if self.dies_after_check:
            self.error = GONE

    async def terminate(self):
        await self.send_signal("SIGTERM")

    async def wait(self):
        if self.error:
            raise self.error


@pytest.fixture
def running(monkeypatch):
    """A running sandbox with these commands; returns the cloud and what was done to the session."""
    def make(*commands):
        done = []

        async def query_commands():
            return list(commands)

        async def stop():
            done.append("stop")

        async def create_command(*_, **__):
            done.append("start")

        async def handle(self):
            return SimpleNamespace(current_session=SimpleNamespace(
                status="running", query_commands=query_commands, stop=stop, create_command=create_command,
            ))

        monkeypatch.setitem(sys.modules, "vercel.sandbox", SimpleNamespace(SandboxApiError=ApiError))
        monkeypatch.setattr(VercelCloud, "_handle", handle)
        return VercelCloud("x"), done

    return make


def test_an_index_that_runs(running):
    index, other = Command(), Command(args=("npm",), error=ApiError(500))
    cloud, done = running(other, index)
    assert asyncio.run(cloud.server()) == 5 and index.got == ["SIGCONT"]
    asyncio.run(cloud.start({}))
    assert not done
    asyncio.run(cloud.stop())
    assert done == ["stop"] and index.got[-1] == "SIGTERM"


def test_an_index_that_ended_is_not_running_whatever_the_list_says(running):
    cloud, done = running(Command(error=GONE))
    assert asyncio.run(cloud.server()) is None
    asyncio.run(cloud.stop())
    assert done == ["stop"]
    asyncio.run(cloud.start({}))
    assert done == ["stop", "start"]
    cloud, _ = running(Command(error=GONE), Command(started_at=9000))
    assert asyncio.run(cloud.server()) == 9


def test_the_sandbox_is_stopped_also_if_index_ends_at_that_moment(running):
    cloud, done = running(Command(dies_after_check=True))
    asyncio.run(cloud.stop())
    assert done == ["stop"]


@pytest.mark.parametrize("error", [ApiError(401), ApiError(404), ApiError(404, "not_found"), ApiError(429), ApiError(500), TimeoutError()])
def test_any_other_failure_says_nothing_about_index(running, error):
    cloud, done = running(Command(error=error))
    for call in (cloud.server, lambda: cloud.start({}), cloud.stop):
        with pytest.raises(type(error)):
            asyncio.run(call())
    assert not done
