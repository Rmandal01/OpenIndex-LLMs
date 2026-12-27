"""The owner's hosted Index goes on working with the data it already has.

hosted_099fd55.txt is the data folder of a hosted Index that commit 568102c made (099fd55 before the history was rewritten): a
provider, a client at Google, an app with its sign-in, an agent with a routine, a chat and settings. Everything in it is made up. Don't make it again with
newer code: that would test nothing.
"""

import base64
import io
import tarfile
from pathlib import Path

import keyring
import pytest
from fastapi.testclient import TestClient
from test_owner import FakeProvider, talk
from test_sign_in import HOST, TOKEN

from backend.api.app import Hosted, create_app
from backend.core import apps as apps_module
from backend.core import computer
from backend.core import keys as keys_module
from backend.limits import Limits
from backend.providers import registry

DATA = Path(__file__).with_name("hosted_099fd55.txt")


@pytest.fixture
def owner(tmp_path, monkeypatch):
    """Starts the owner's Index with the old data and the real key file. Called again, it was restarted."""
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(DATA.read_text()))) as files:
        files.extractall(tmp_path, filter="data")
    monkeypatch.setenv("INDEX_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(keys_module, "hide_memory", lambda: None)
    before, running = keyring.get_keyring(), []

    def start():
        while running:
            running.pop().__exit__(None, None, None)
        client = TestClient(create_app(TOKEN, hosted=Hosted([HOST], "s" * 32, Limits())), base_url="http://127.0.0.1", headers={"X-Index-Token": TOKEN})
        running.append(client.__enter__())
        return client

    yield start
    while running:
        running.pop().__exit__(None, None, None)
    keyring.set_keyring(before)


def test_the_owners_old_data_works_as_before(owner, monkeypatch):
    used = []
    model = FakeProvider(["ok"] * 9)
    monkeypatch.setattr(registry, "build", lambda *args: used.append(args) or model)
    for _ in range(2):
        client = owner()
        settings = client.get("/api/settings").json()
        assert (settings["execution"], settings["theme"], settings["last_model"]["provider_id"]) == ("ask", "dark", "mine")
        assert not {"execution_locked", "providers_locked", "google_used"} & set(settings)
        assert client.get("/api/providers").json() == [
            {"id": "mine", "kind": "openai", "name": "Mine", "base_url": "https://api.example.com/v1", "local": False}]
        google = client.get("/api/google-client").json()
        assert google["client_id"] == "123-abc.apps.googleusercontent.com" and not {"managed", "apps", "consent"} & set(google)
        assert apps_module.google_client()["client_secret"] == "made-up-secret"
        assert computer.execution() == "ask" and "run_command" in [t.name for t in computer.tools(None)]

        app, = client.get("/api/apps").json()
        apps = client.app.state.scheduler.runs.apps
        tokens = client.portal.call(apps._auth(app["url"]).get_tokens)
        assert app["name"] == "Lamps" and tokens and tokens.access_token and tokens.refresh_token
        agent = next(a for a in client.get("/api/agents").json() if a["name"] == "Ada")
        assert agent["apps"] == [app["id"]] and agent["provider_id"] == "mine"
        routine, = client.get("/api/routines").json()
        assert routine["name"] == "Tidy" and routine["paused"]

        assert talk(client, agent["id"], "m", provider_id="mine")["type"] == "done"
        assert used[-1] == ("openai", "Mine", "https://api.example.com/v1", "made-up-key")
    chats = [client.get(f"/api/conversations/{c['id']}/messages").json() for c in client.get("/api/conversations").json()]
    assert "Hello from before" in [m["content"] for c in chats for m in c]


def test_the_owners_old_commands_still_ask(owner):
    client = owner()
    assert client.patch("/api/settings", json={"execution": "never"}).status_code == 200
    assert client.patch("/api/settings", json={"execution": "ask"}).status_code == 200 and computer.execution() == "ask"
