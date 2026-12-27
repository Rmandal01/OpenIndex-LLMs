"""Everything the gateway needs from Vercel: the sandbox Index runs in, and a small private store.

The tests use a fake with the same methods.
"""

import asyncio
import base64
import json
import os
import shlex
import sys
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal, Protocol

PORT = 8080
# How the sandbox was prepared when deploying: the code belongs to another user, and Index's own user can't use sudo.
FOLDER = "/opt/index"
PYTHON = f"{FOLDER}/.venv/bin/python"
USER = "index"
# Index's parent must end when Index does: `server` relies on it to tell Index from a program that took its place.
# With `sudo -u` alone it might not. A program of the same user can stop Index, which makes sudo stop itself, and then
# kill it: sudo stays, and nobody but root can wake it. A root shell isn't affected. The second `wait` is for after the
# trap, while Index saves its work.
LAUNCH = f"""trap 'kill -TERM $pid' TERM
setpriv --reuid={USER} --regid={USER} --init-groups --inh-caps=-all \\
  env HOME=/home/{USER} USER={USER} LOGNAME={USER} "$@" & pid=$!
wait $pid; wait $pid"""
OIDC = "x-vercel-oidc-token"
PART = 8 << 20  # an upload's parts must have at least 5 MiB


@dataclass(frozen=True)
class Box:
    status: Literal["running", "stopped", "changing"]
    url: str | None = None
    started_at: float | None = None
    ends_at: float | None = None


@dataclass(frozen=True)
class Stored:
    name: str
    at: float  # when it was stored
    tag: str  # changes with every write


class Cloud(Protocol):
    """One person's sandbox and their part of the store. The owner's part is the whole store."""

    def person(self, id: str) -> "Cloud":
        """The same for a friend. Its names are all below `person/<id>/`, and nothing it is asked for reaches further."""

    def use(self, headers: Mapping[str, str]) -> None:
        """Takes the credentials that Vercel sends along with a request. Raises ValueError if they aren't this project's."""

    async def box(self) -> Box:
        """The sandbox as it is. Never wakes it."""

    async def resume(self) -> Box: ...

    async def server(self) -> float | None:
        """When the running Index was started, or None if none runs."""

    async def start(self, env: Mapping[str, str]) -> None: ...

    async def stop(self) -> None:
        """Ends Index, then the sandbox, which saves its files."""

    async def extend(self, seconds: int) -> None: ...

    async def awake(self, since: float) -> float:
        """For how many seconds the sandbox ran since then."""

    async def destroy(self) -> None:
        """Deletes a friend's sandbox with everything in it. Refuses to delete the owner's."""

    async def names(self, prefix: str) -> list[Stored]: ...

    async def read(self, name: str) -> bytes:
        """What is stored. Vercel may answer with an older version for a minute, so a name must never get new content."""

    async def add(self, name: str, data: bytes) -> str | None:
        """Stores something new and returns its tag, or None if the name is taken. Only one of two callers succeeds."""

    async def upload(self, name: str, chunks: AsyncIterator[bytes]) -> None:
        """Stores a large file. It appears only once it is complete."""

    async def remove(self, names: Sequence[str], tag: str | None = None) -> None:
        """With a tag, only if the one stored still has it."""


def owners_computer() -> "VercelCloud":
    """The owner's sandbox and store, for the scripts. Ends with what to do if Vercel's access isn't there."""
    if missing := [name for name in ("VERCEL_OIDC_TOKEN", "BLOB_STORE_ID") if not os.environ.get(name)]:
        sys.exit(
            f"{' and '.join(missing)} missing, so nothing was done. Run this in hosted/, through Vercel's command line:\n\n"
            f"    vercel env run -- uv run python {shlex.join([os.path.basename(sys.argv[0]), *sys.argv[1:]])}\n\n"
            "If BLOB_STORE_ID is still missing then, let this project's development use the store, which is needed once"
            " (it must not add BLOB_READ_WRITE_TOKEN):\n\n"
            "    vercel storage connect NAME_OF_THE_STORE --environment development"
        )
    return VercelCloud("index")


@asynccontextmanager
async def ended_is_fine() -> AsyncIterator[None]:
    """For calls about a command that may have ended. Any other failure says nothing about it, so it is raised."""
    from vercel.sandbox import SandboxApiError

    try:
        yield
    except SandboxApiError as e:
        if e.status_code != 404 or e.code != "command_not_found_or_exited":
            raise


class VercelCloud:
    def __init__(self, name: str, prefix: str = ""):
        self.name, self.prefix = name, prefix

    def person(self, id: str) -> "VercelCloud":
        return VercelCloud(f"index-{id}", f"person/{id}/")

    def use(self, headers: Mapping[str, str]) -> None:
        from vercel.headers import set_headers

        token = headers.get(OIDC)
        if token:
            # Vercel checks the signature when the token is used. This is so one of another project never is: the SDK
            # would work in that project, and its sandbox would be given the secrets.
            try:
                part = token.split(".")[1]
                project = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["project_id"]
            except (IndexError, KeyError, TypeError, ValueError):
                project = None
            if not project or project != os.environ.get("VERCEL_PROJECT_ID"):
                raise ValueError("credentials of another project")
        set_headers({OIDC: token} if token else None)

    async def _handle(self):
        from vercel import sandbox

        return await sandbox.get_sandbox(name=self.name)

    @staticmethod
    def _box(handle) -> Box:
        from vercel.sandbox import SandboxStatus as S

        session = handle.current_session
        status = (session and session.status) or handle.status
        if status in (S.PENDING, S.STOPPING, S.SNAPSHOTTING):
            return Box("changing")
        if status != S.RUNNING:
            return Box("stopped")
        began = session.started_at / 1000 if session and session.started_at else None
        limit = session.execution_time_limit if session else None
        return Box(
            "running", next((r.url for r in handle.routes if r.port == PORT and not r.system), None), began,
            began + limit.total_seconds() if began and limit else None,
        )

    async def box(self) -> Box:
        return self._box(await self._handle())

    async def resume(self) -> Box:
        from vercel import sandbox

        return self._box(await sandbox.resume_sandbox(name=self.name))

    async def _running(self):
        """The session, or None if the sandbox is stopped, and Index's processes. Calls on a session never wake the sandbox."""
        session = (await self._handle()).current_session
        if not session or self._status(session) != "running":
            return None, []
        alive = []
        for command in await session.query_commands():
            if "--hosted" in command.args and command.returncode is None:
                # Vercel lists a command as running until someone waits for it, however long ago it ended. A signal
                # that changes nothing finds out.
                async with ended_is_fine():
                    await command.send_signal("SIGCONT")
                    alive.append(command)
        return session, alive

    @staticmethod
    def _status(session) -> str:
        return str(session.status)

    async def server(self) -> float | None:
        _, commands = await self._running()
        return min((c.started_at / 1000 for c in commands), default=None)

    async def start(self, env: Mapping[str, str]) -> None:
        session, commands = await self._running()
        if not session or commands:
            return
        # Not session.as_user(USER): it puts env in the arguments of its helper processes, which every user can read.
        # Here those hold only the names. The environment of sudo and of the shell can be read only by root.
        await session.create_command(
            "sudo", ["-n", f"--preserve-env={','.join(env)}", "--", "sh", "-c", LAUNCH, "index", PYTHON, "-m", "backend", "--hosted"],
            cwd=FOLDER, env=env,
        )

    async def stop(self) -> None:
        session, commands = await self._running()
        for command in commands:
            try:
                async with asyncio.timeout(10), ended_is_fine():  # Index saves the replies it is writing
                    await command.terminate()
                    await command.wait()
            except TimeoutError:
                pass
        if session:
            await session.stop()

    async def extend(self, seconds: int) -> None:
        session, _ = await self._running()
        if session:
            await session.extend_execution_time_limit(seconds)

    async def awake(self, since: float) -> float:
        from vercel import sandbox

        total = 0.0
        async for session in sandbox.query_sessions(name=self.name, sort_order="desc"):
            if not session.started_at:
                continue
            began = session.started_at / 1000
            ended = session.stopped_at / 1000 if session.stopped_at else None
            if ended is None:  # one that failed may never get an end
                ended = time.time() if self._status(session) in ("running", "stopping", "snapshotting") else began
            if began <= since:
                return total + max(0.0, ended - since)
            total += ended - began
        return total

    async def destroy(self) -> None:
        if not self.prefix:
            raise ValueError("this is the owner's sandbox")
        from vercel import sandbox
        from vercel.sandbox import SandboxApiError

        try:
            await (await sandbox.get_sandbox(name=self.name)).destroy(delete_orphan_snapshots=True)
        except SandboxApiError as e:
            if e.status_code != 404:
                raise

    async def names(self, prefix: str) -> list[Stored]:
        from vercel import blob

        return [
            Stored(b.pathname.removeprefix(self.prefix), b.uploaded_at.timestamp(), b.etag)
            async for b in blob.query_blobs(prefix=self.prefix + prefix)
        ]

    async def read(self, name: str) -> bytes:
        from vercel import blob

        return (await blob.get_blob(self.prefix + name, access="private")).body

    async def add(self, name: str, data: bytes) -> str | None:
        from vercel import blob

        try:
            return (await blob.put_blob(self.prefix + name, data, access="private", content_type="application/octet-stream")).etag
        except blob.BlobError:  # Vercel has no error of its own for a name that is taken
            if any(s.name == name for s in await self.names(name)):
                return None
            raise

    async def upload(self, name: str, chunks: AsyncIterator[bytes]) -> None:
        from vercel import blob

        async with blob.multipart_upload_blob(self.prefix + name, access="private", content_type="application/octet-stream") as upload:
            part = bytearray()
            async for chunk in chunks:
                part += chunk
                if len(part) >= PART:
                    await upload.upload_part(bytes(part))
                    part.clear()
            if part:
                await upload.upload_part(bytes(part))

    async def remove(self, names: Sequence[str], tag: str | None = None) -> None:
        from vercel import blob

        for i in range(0, len(names), 1000):
            some = list(names[i:i + 1000])
            try:
                await blob.delete_blob([self.prefix + name for name in some], if_match=tag)
            except blob.BlobError:  # with a tag, Vercel also refuses a name that is already gone
                if tag is None or any(s.name in some and s.tag == tag for s in await self.names(some[0])):
                    raise
