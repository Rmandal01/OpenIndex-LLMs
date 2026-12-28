import os
import sys
from pathlib import Path
from urllib.parse import unquote

import keyring
import pytest
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from backend import limits
from backend.api.app import create_app
from backend.database.db import connect

TOKEN = "test-token"
# Where an installed Index keeps the user's data, see data_dir()
REAL = [str(p / "index").lower() for p in (
    Path.home() / ".local" / "share", Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"),
    Path.home() / "Library" / "Application Support", Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"),
)]
touched = []


def _watch(event: str, args: tuple) -> None:
    if event not in ("open", "sqlite3.connect") and not event.startswith(("os.", "shutil.")):
        return
    for a in args:
        if isinstance(a, (str, bytes, os.PathLike)):
            path = os.fsdecode(a)
            if path.startswith("file:"):  # SQLite takes addresses too
                path = unquote(path[5:].split("?")[0].split("#")[0])
                if path.startswith("/"):
                    path = "/" + path.removeprefix("//localhost").lstrip("/")
            path = os.path.abspath(path).lower()
            if any(path == r or path.startswith(r + os.sep) for r in REAL):
                touched.append(f"{event} {path}")
                raise RuntimeError(f"A test tried to use the real data of Index: {event} {path}")


sys.addaudithook(_watch)


@pytest.fixture(autouse=True)
def own_data(tmp_path, monkeypatch):
    """Every test has data of its own. One that still reaches the user's is stopped, and fails even if it catches the error.

    That sees only the test's own process. A program that it starts isn't watched and only gets INDEX_DATA_DIR, so set that to an
    empty folder before every run too.
    """
    monkeypatch.setenv("INDEX_DATA_DIR", str(tmp_path))
    touched.clear()
    yield
    assert not touched, touched


class Made(KeyringBackend):
    priority = 0  # never chosen by itself

    def __init__(self) -> None:
        super().__init__()
        self.kept = {}

    def get_password(self, service, username):
        return self.kept.get((service, username))

    def set_password(self, service, username, password):
        self.kept[service, username] = password

    def delete_password(self, service, username):
        if self.kept.pop((service, username), None) is None:
            raise PasswordDeleteError


@pytest.fixture(autouse=True)
def own_keys():
    """Every test has an empty credential store of its own: the real one holds the user's keys."""
    keyring.set_keyring(Made())
    yield
    keyring.set_keyring(Made())


@pytest.fixture(autouse=True)
def no_limits(monkeypatch):
    """An Index with limits sets them for the whole process, so they must not last longer than its test."""
    monkeypatch.setattr(limits, "current", limits.Limits())


@pytest.fixture
def keys(monkeypatch):
    store = {}
    monkeypatch.setattr(keyring, "get_password", lambda s, u: store.get(u))
    monkeypatch.setattr(keyring, "set_password", lambda s, u, p: store.__setitem__(u, p))
    monkeypatch.setattr(keyring, "delete_password", lambda s, u: store.pop(u))
    return store


@pytest.fixture
def client(tmp_path, monkeypatch, keys):
    monkeypatch.setenv("INDEX_DATA_DIR", str(tmp_path))
    app = create_app(TOKEN)
    with connect() as db:
        db.execute("INSERT INTO providers (id, kind, name, base_url) VALUES ('p', 'openai', 'Fake', 'https://x.test')")
    return TestClient(app, base_url="http://127.0.0.1", headers={"X-Index-Token": TOKEN})
