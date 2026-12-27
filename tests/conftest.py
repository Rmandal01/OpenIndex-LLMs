import keyring
import pytest
from fastapi.testclient import TestClient

from backend import limits
from backend.api.app import create_app
from backend.database.db import connect

TOKEN = "test-token"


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
