"""A hosted Index: who gets in, and the encrypted file that keeps its keys."""

import subprocess
import sys

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.errors import KeyringError

from backend.api.app import DIST, Hosted, create_app
from backend.core import keys
from backend.database.db import connect

HOST = "sb-x.vercel.run"
SECRET = "s" * 32


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("INDEX_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(keys, "hide_memory", lambda: None)  # it would last for the whole test run
    before = keyring.get_keyring()
    yield tmp_path
    keyring.set_keyring(before)


def hosted(secret=SECRET, host=HOST):
    app = create_app("t", hosted=Hosted([HOST], secret))
    return TestClient(app, base_url=f"https://{host}", headers={"X-Index-Token": "t"})


def test_nothing_is_served_without_the_token(folder):
    client = hosted()
    paths = ["/", "/api/health", "/assets/x", "/nope"]
    if DIST.exists():
        paths.append(f"/assets/{next((DIST / 'assets').iterdir()).name}")
        assert client.get("/").status_code == client.get(paths[-1]).status_code == 200
    assert client.get("/api/health").status_code == 200
    for path in paths:
        for token in ("", "wrong", "é".encode()):
            res = client.get(path, headers={"X-Index-Token": token})
            assert (res.status_code, res.json()) == (401, {"detail": "Not authorized"}), path


def test_only_the_named_hosts_are_answered(folder):
    assert hosted(host="evil.test").get("/api/health").status_code == 400
    local = TestClient(create_app("t"), base_url=f"https://{HOST}", headers={"X-Index-Token": "t"})
    assert local.get("/api/health").status_code == 400


def test_keys_are_kept_encrypted_and_survive_a_restart(folder):
    hosted()
    keyring.set_password("Index", "p", "sk-secret")
    keyring.set_password("Index", "q", "other")
    file = folder / "keys.bin"
    assert b"sk-secret" not in file.read_bytes() and not list(folder.glob("keys.bin?*"))
    if sys.platform != "win32":
        assert file.stat().st_mode & 0o777 == 0o600
    hosted()
    assert keyring.get_password("Index", "p") == "sk-secret"
    keyring.delete_password("Index", "p")
    assert (keyring.get_password("Index", "p"), keyring.get_password("Index", "q")) == (None, "other")
    with pytest.raises(KeyringError):
        keyring.delete_password("Index", "p")


@pytest.mark.parametrize("change", ["key", "file"])
def test_it_does_not_start_over_keys_it_cannot_read(folder, change):
    hosted()
    keyring.set_password("Index", "p", "sk-secret")
    file = folder / "keys.bin"
    if change == "file":
        file.write_bytes(file.read_bytes()[:-1] + b"x")
    before = file.read_bytes()
    with pytest.raises(KeyringError):
        hosted("z" * 32 if change == "key" else SECRET)
    assert file.read_bytes() == before


def test_a_short_secret_is_refused(folder):
    with pytest.raises(ValueError):
        hosted("short")


def test_browser_sign_in_is_refused_when_hosted(folder):
    client = hosted()
    body = {"name": "Notes", "transport": "http", "url": "https://x.test/mcp", "auth": "oauth"}
    res = client.post("/api/apps", json=body)
    assert res.status_code == 400 and "sign in" in res.json()["detail"]
    assert client.get("/api/apps").json() == []
    with connect() as db:  # as from a backup of a local Index
        db.execute("INSERT INTO apps (id, name, transport, url, auth) VALUES ('a', 'Notes', 'http', 'https://x.test', 'oauth')")
    res = client.post("/api/apps/a/connect")
    assert res.status_code == 400 and "sign in" in res.json()["detail"]
    assert client.delete("/api/apps/a").status_code == 200


@pytest.mark.skipif(sys.platform != "linux", reason="uses /proc")
def test_commands_cannot_read_the_environment_index_started_with():
    script = (
        "import os, subprocess; from backend.core.keys import hide_memory\n"
        "os.environ.pop('S'); hide_memory()\n"
        "print(subprocess.run(f'cat /proc/{os.getpid()}/environ', shell=True, capture_output=True).returncode)"
    )
    env = {"S": "secret", "PATH": "/usr/bin:/bin"}
    assert subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True).stdout.strip() != "0"


STUB = "from mcp.server import MCPServer; MCPServer('stub').run()"


def test_commands_start_switched_off_and_never_run_unasked_when_hosted(folder):
    client = hosted()
    assert client.get("/api/health").json() == {"ok": True, "can_quit": False, "hosted": True}
    setting = lambda: client.get("/api/settings").json()["execution"]  # noqa: E731
    assert setting() == "never"
    local = {"name": "Stub", "transport": "stdio", "command": sys.executable, "args": ["-c", STUB]}
    with client:
        res = client.post("/api/apps", json=local)
        assert res.status_code == 400 and "Settings" in res.json()["detail"] and client.get("/api/apps").json() == []
        assert client.patch("/api/settings", json={"theme": "dark", "execution": "always"}).status_code == 400
        assert setting() == "never" and "theme" not in client.get("/api/settings").json()
        assert client.patch("/api/settings", json={"execution": "ask"}).status_code == 200
        added = client.post("/api/apps", json=local)
        assert added.status_code == 200 and added.json()["state"] == "connected"
        client.patch("/api/settings", json={"execution": "never"})
        assert client.post(f"/api/apps/{added.json()['id']}/connect").status_code == 400
    client.patch("/api/settings", json={"execution": "ask"})
    hosted()
    assert setting() == "ask"  # the user's choice is kept


def test_a_restored_local_database_cannot_bring_always_along(folder):
    local = TestClient(create_app("t"), base_url="http://127.0.0.1", headers={"X-Index-Token": "t"})
    assert "execution" not in local.get("/api/settings").json() and local.get("/api/health").json()["hosted"] is False
    assert local.patch("/api/settings", json={"execution": "always"}).status_code == 200
    assert hosted().get("/api/settings").json()["execution"] == "never"
