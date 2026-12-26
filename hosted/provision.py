"""Prepares the sandbox Index runs in, or updates the code in an existing one. Run it on your own computer:

    python provision.py [sandbox name]

It needs the `vercel` package and VERCEL_OIDC_TOKEN in the environment (`vercel env pull` in the linked folder writes it).
Chats, keys and settings belong to the user `index` and are left alone. Index itself is started by the gateway.
"""

import asyncio
import io
import subprocess
import sys
import tarfile
from datetime import timedelta
from pathlib import Path

from vercel import sandbox
from vercel.sandbox import SandboxApiError, SandboxResources, SnapshotRetention

from cloud import FOLDER, PORT, USER

ROOT = Path(__file__).parent.parent
CODE = ("backend", "pyproject.toml", "uv.lock")

# The code belongs to root, so neither Index nor a command it runs can change it. Index's user can't use sudo.
INSTALL = f"""
archive=$1
set -euo pipefail
id {USER} >/dev/null 2>&1 || useradd --create-home --shell /bin/bash {USER}
chmod 700 /home/{USER}
if sudo -u {USER} sudo -n true 2>/dev/null; then echo "{USER} can use sudo" >&2; exit 1; fi
rm -rf {FOLDER}.new && mkdir -p {FOLDER}.new && tar -xzf "$archive" -C {FOLDER}.new --no-same-owner
cd {FOLDER}.new && UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never uv sync --quiet --locked --no-dev --no-install-project
rm -rf {FOLDER} && mv {FOLDER}.new {FOLDER} && chown -R root:root {FOLDER} && chmod -R go-w,a+rX {FOLDER}
rm -r "$(dirname "$archive")"
cd {FOLDER} && sudo -u {USER} .venv/bin/python -c 'import backend.__main__'
"""


def bundle() -> bytes:
    files = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *CODE], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.splitlines()
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name in files:
            if (ROOT / name).exists():
                tar.add(ROOT / name, name)
    return out.getvalue()


async def main(name: str) -> None:
    try:
        box = await sandbox.get_sandbox(name=name)
        if box.status == sandbox.SandboxStatus.RUNNING:
            await box.stop()  # ends Index too; the gateway starts the new version at the next request
        box = await sandbox.resume_sandbox(name=name)
    except SandboxApiError as e:
        if e.status_code != 404:
            raise
        box = await sandbox.create_sandbox(
            name=name, ports=[PORT], resources=SandboxResources(vcpus=1), execution_time_limit=timedelta(hours=1),
            # Never expire: these snapshots hold the only live copy of the user's chats.
            snapshot_expiration=0, snapshot_retention=SnapshotRetention(count=3, expiration=0),
        )
    # A new folder only the default user can open: Index's user can write to /tmp, and what it leaves there is kept.
    folder = (await box.run_command("mktemp", ["-d"], capture_output=True)).stdout.decode().strip()
    await box.fs.write_bytes(f"{folder}/index.tar.gz", bundle())
    result = await box.run_command("sudo", ["-n", "bash", "-c", INSTALL, "install", f"{folder}/index.tar.gz"], capture_output=True)
    if result.returncode:
        sys.exit(f"Installing Index failed:\n{result.stderr.decode()}")
    await box.stop()
    print(f"{name} is ready")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "index"))
