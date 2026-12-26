"""Prepares the sandbox Index runs in, or updates the code in an existing one. Run it on your own computer:

    python provision.py            the owner's
    python provision.py --all      the owner's, then everyone's in people.py
    python provision.py --hold     for work on the owner's sandbox by hand: for 15 minutes, no gateway starts or stops it
    python provision.py --release  ends that early

Vercel's command line gives it access for a few hours, without a key in a file or in the shell's history. In hosted/, linked
to the project with `vercel link`:

    vercel env run -- uv run python provision.py ...

Once, before the first time: `vercel storage connect NAME_OF_THE_STORE --environment development`. It adds only the store's
id, which isn't secret, to the project's development settings. Never copy BLOB_READ_WRITE_TOKEN from production for this.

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
from vercel.sandbox import NetworkPolicy, NetworkPolicySubnets, SandboxApiError, SandboxResources, SnapshotRetention

from cloud import FOLDER, PORT, USER, VercelCloud, owners_computer
from lifecycle import AWAY, keep_away, kept_away, let_back
from people import People

ROOT = Path(__file__).parent.parent
CODE = ("backend", "pyproject.toml", "uv.lock")

# Friends' sandboxes can't reach private networks. Index checks addresses itself; this is in case that fails.
POLICY = NetworkPolicy.custom(allow={"*": ()}, subnets=NetworkPolicySubnets(deny=(
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
)))

# The code belongs to root, so neither Index nor a command it runs can change it. Index's user can't use sudo.
INSTALL = f"""
archive=$1
set -euo pipefail
id {USER} >/dev/null 2>&1 || useradd --create-home --shell /bin/bash {USER}
chmod 700 /home/{USER}
if sudo -u {USER} sudo -n true 2>/dev/null; then echo "{USER} can use sudo" >&2; exit 1; fi
rm -rf {FOLDER}.new && mkdir -p {FOLDER}.new && tar -xzf "$archive" -C {FOLDER}.new --no-same-owner
cd {FOLDER}.new && UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never uv sync --quiet --locked --no-dev --no-install-project
chown -R root:root {FOLDER}.new && chmod -R go-w,a+rX {FOLDER}.new
rm -r "$(dirname "$archive")"
cd /
if [ -d {FOLDER} ]; then rm -rf {FOLDER}.old && mv {FOLDER} {FOLDER}.old; fi
mv {FOLDER}.new {FOLDER}
if ! (cd {FOLDER} && sudo -u {USER} .venv/bin/python -c 'import backend.__main__'); then
  if [ -d {FOLDER}.old ]; then rm -rf {FOLDER} && mv {FOLDER}.old {FOLDER}; fi
  exit 1
fi
rm -rf {FOLDER}.old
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


async def prepare(cloud: VercelCloud, create: bool = True) -> None:
    """Installs the code in this person's sandbox, which is made first if there is none. It can always be run again."""
    async with kept_away(cloud), asyncio.timeout(AWAY - 60):
        await _install(cloud.name, NetworkPolicy.allow_all() if not cloud.prefix else POLICY, create)


async def _install(name: str, policy: NetworkPolicy, create: bool) -> None:
    try:
        box = await sandbox.get_sandbox(name=name)
        if box.status == sandbox.SandboxStatus.RUNNING:
            await box.stop()  # ends Index too; the gateway starts the new version at the next request
        if policy.mode != "allow-all":
            await box.update(network_policy=policy)
        box = await sandbox.resume_sandbox(name=name)
    except SandboxApiError as e:
        if e.status_code != 404 or not create:
            raise
        box = await sandbox.create_sandbox(
            name=name, ports=[PORT], resources=SandboxResources(vcpus=1), execution_time_limit=timedelta(hours=1),
            # Never expire: these snapshots hold the only live copy of the user's chats.
            snapshot_expiration=0, snapshot_retention=SnapshotRetention(count=3, expiration=0), network_policy=policy,
        )
    if policy.mode == "custom":
        found = (await sandbox.get_sandbox(name=name)).network_policy  # as Vercel has it, not as it was sent
        denied = set(found.subnets.deny or ()) if found and found.subnets else set()
        if not found or found.mode != "custom" or not denied >= set(policy.subnets.deny):
            raise RuntimeError("Vercel didn't take over the network policy, so this sandbox could reach private networks")
    # A new folder only the default user can open: Index's user can write to /tmp, and what it leaves there is kept.
    folder = (await box.run_command("mktemp", ["-d"], capture_output=True)).stdout.decode().strip()
    await box.fs.write_bytes(f"{folder}/index.tar.gz", bundle())
    result = await box.run_command("sudo", ["-n", "bash", "-c", INSTALL, "install", f"{folder}/index.tar.gz"], capture_output=True)
    if result.returncode:
        raise RuntimeError(
            f"the installation ended with code {result.returncode}. If it says nothing below, the sandbox was stopped meanwhile.\n"
            f"{result.stdout.decode()}\n{result.stderr.decode()}"
        )
    await box.stop()
    print(f"{name} is ready")


async def main(all: bool) -> None:
    owner = owners_computer()
    clouds = [owner, *(owner.person(id) for id in (await People(owner).look()).people)] if all else [owner]
    failed = []
    for cloud in clouds:
        try:
            await prepare(cloud, create=cloud is owner)  # a friend's that is missing isn't replaced by an empty one
        except Exception as e:  # noqa: BLE001 - the others are still updated
            print(f"{cloud.name} failed: {type(e).__name__}: {e}", file=sys.stderr)
            failed.append(cloud.name)
    if failed:
        sys.exit(f"\nNot updated, so maybe older than the page: {', '.join(failed)}. Run this again.")


if __name__ == "__main__":
    match sys.argv[1:]:
        case [] | ["--all"]:
            asyncio.run(main("--all" in sys.argv))
        case ["--hold"]:
            asyncio.run(keep_away(owners_computer()))
            print(f"No gateway starts or stops the sandbox for {AWAY // 60} minutes, or until: python provision.py --release")
        case ["--release"]:
            asyncio.run(let_back(owners_computer()))
            print("The gateway takes over again.")
        case _:
            sys.exit("Use: python provision.py, with --all, --hold, --release or nothing")
