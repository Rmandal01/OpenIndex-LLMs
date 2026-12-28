"""What the owner of a hosted Index allows its user, such as a friend: set at the start, and by nothing else."""

import asyncio
import getpass
import json
import logging
import os
import socket
import sys
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from uuid import uuid4

import httpx
import httpx2
import pytest
from fake_oauth import GoogleClient
from fastapi.testclient import TestClient
from test_backend import FakeProvider
from test_google import CLIENT, MINE, add, again, lamp  # noqa: F401 - a fixture
from test_keys import STUB
from test_sign_in import BROWSER, HOST, TOKEN, call, finish

import backend.__main__ as main
from backend import limits
from backend.api.app import Hosted, create_app
from backend.core import apps as apps_module
from backend.core import chat, computer, connect_app, review
from backend.core import keys as keys_module
from backend.core.context import Context
from backend.database.db import connect
from backend.limits import Limits
from backend.providers import shared as shared_module
from backend.providers.base import Message, ToolCall
from backend.providers.shared import SHARED, SharedProvider

OFF = "The owner of this Index has turned commands off."
OTHER = {"client_id": "456-def.apps.googleusercontent.com", "client_secret": "another-made-up-secret"}
STDIO = {"name": "Stub", "transport": "stdio", "command": sys.executable, "args": ["-c", STUB]}
KEY = "made-up-shared-key-123"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai"


@pytest.fixture
def start(tmp_path, monkeypatch, keys):
    """start() starts an owner's hosted Index, and start(limited=True, ...) a friend's. `folder` is where its data is."""
    monkeypatch.setattr(keys_module, "install", lambda *_: None)
    running = []

    def stop():
        while running:
            running.pop().__exit__(None, None, None)

    def make(folder="data", **choices):
        stop()
        (tmp_path / folder).mkdir(exist_ok=True)
        monkeypatch.setenv("INDEX_DATA_DIR", str(tmp_path / folder))
        client = TestClient(
            create_app(TOKEN, hosted=Hosted([HOST], "s" * 32, Limits(**choices))), base_url="http://127.0.0.1", headers={"X-Index-Token": TOKEN}
        )
        running.append(client.__enter__())
        return client

    yield make
    stop()


@pytest.fixture
def reachable(monkeypatch):
    """Lets an Index with limits connect to the small servers of these tests."""
    monkeypatch.setattr(limits, "refused", lambda url: None)
    monkeypatch.setattr(limits, "is_public", lambda address: True)


def off(start):
    return start(limited=True)


# Commands


@pytest.mark.parametrize("saved", ["ask", "always", "never", None])
def test_commands_stay_off_whatever_is_saved_or_asked_for(start, saved):
    start()
    with connect() as db:
        db.execute("DELETE FROM settings WHERE key = 'execution'")
        if saved:
            db.execute("INSERT INTO settings (key, value) VALUES ('execution', ?)", (json.dumps(saved),))
    client = off(start)
    for value in ("ask", "always"):
        res = client.patch("/api/settings", json={"theme": "dark", "execution": value, "execution_locked": False})
        assert res.status_code == 400 and res.json()["detail"] == OFF
    with connect() as db:  # even if it gets there another way
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('execution', '\"ask\"'), ('execution_locked', 'false')")
    settings = client.get("/api/settings").json()
    assert settings["execution"] == "never" and settings["execution_locked"] is True and "theme" not in settings
    assert client.patch("/api/settings", json={"theme": "dark", "execution": "never"}).status_code == 200
    assert client.get("/api/settings").json()["theme"] == "dark" and computer.execution() == "never" and computer.tools(None) == []


def test_apps_that_run_a_program_are_refused(start, keys):
    client = start()
    client.patch("/api/settings", json={"execution": "ask"})
    app = client.post("/api/apps", json={**STDIO, "env": {"KEY": "v"}}).json()
    assert app["state"] == "connected"
    before = dict(keys)
    client = off(start)
    refused = f"Stub runs a program on the server. {OFF}"
    for res in (client.post("/api/apps", json={**STDIO, "env": {"KEY": "v"}}), client.post(f"/api/apps/{app['id']}/connect", json={})):
        assert res.status_code == 400 and res.json()["detail"] == refused
    assert [a["id"] for a in client.get("/api/apps").json()] == [app["id"]] and keys == before
    apps = client.app.state.scheduler.runs.apps
    assert client.portal.call(apps.tools_for, [app["id"]]) == ([], {}, [("Stub", refused, app["id"])])
    assert client.portal.call(apps.call, app["id"], "stub", {}) == (refused, True) and not apps.live


def test_a_routine_gets_no_commands_and_no_such_app(start, monkeypatch):
    client = start()
    client.patch("/api/settings", json={"execution": "ask"})
    app = client.post("/api/apps", json=STDIO).json()["id"]
    agent = client.post("/api/agents", json={"name": "Ada", "head": "dome", "body": "square", "apps": [app]}).json()["id"]
    cid = client.post("/api/conversations", json={"agent_id": agent}).json()["id"]
    with connect() as db:
        db.execute("INSERT INTO providers (id, kind, name, base_url) VALUES ('p', 'openai', 'Fake', 'https://x.test')")
        db.execute("INSERT INTO settings (key, value) VALUES ('last_model', ?)", (json.dumps({"provider_id": "p", "id": "m", "name": "M"}),))
    client = off(start)
    model = FakeProvider([[ToolCall("a", "run_command", {"command": "touch made"}), ToolCall("b", "write_file", {"path": "made", "content": ""})], ["ok"]])
    monkeypatch.setattr(chat, "from_row", lambda row: model)
    runs = client.app.state.scheduler.runs

    async def go():
        assert await runs.start(cid, "Tidy up", "routine", "Tidy") is None

    client.portal.call(go)
    system, _, tools = model.calls[0]
    assert not {"run_command", "read_file", "write_file"} & set(tools) and "run commands" not in system
    done = client.get(f"/api/conversations/{cid}/messages").json()[-1]["tools"]
    assert [r["status"] for r in done] == ["error"] * 3 and OFF in done[0]["result"]
    assert client.portal.call(computer.call, "run_command", {"command": "touch made"}, None) == (OFF, True)
    assert not (computer.workspace() / "made").exists()


def test_without_the_owners_choices_nothing_changes(start):
    off(start)
    client = start()
    assert "execution_locked" not in client.get("/api/settings").json()
    assert client.patch("/api/settings", json={"execution": "ask"}).status_code == 200 and computer.execution() == "ask"
    start(limited=True, google_client=dict(CLIENT), google_apps=("docs",), provider=provider())
    client = start()
    assert not {"managed", "apps"} & set(client.get("/api/google-client").json()) and client.get("/api/google-client").json()["client_id"] == ""
    assert client.put("/api/google-client", json=CLIENT).json()["client_id"] == MINE.id
    off(start)
    create_app("t")  # a local Index in the same process, as in these tests
    assert limits.current == Limits()


# Google's client


@pytest.fixture
def google(lamp, reachable, monkeypatch):  # noqa: F811
    monkeypatch.setattr(apps_module, "GOOGLE_URLS", {"docs": lamp.url})
    return lamp


def agree(client, version=1, apps=None):
    apps = client.get("/api/google-client").json()["apps"] if apps is None else apps
    ai = client.get("/api/google-client").json()["consent"]["ai"]
    return client.post("/api/google-consent", json={"version": version, "apps": apps, "ai": ai})


def shared(start, client=CLIENT, folder="data", agreed=True):
    """A friend's Index, where Lamps is one of the apps on offer."""
    index = start(folder, limited=True, google_client=dict(client), google_apps=("docs",))
    if agreed:
        assert agree(index).json()["consent"]["agreed"] is True
    return index


def signed_in(client, google):
    assert finish(client, google.agree(add(client, google).json()["sign_in"]["url"])).json() == {"state": "connected", "error": None}
    return client.get("/api/apps").json()[-1]


def test_the_owners_client_is_used_and_never_saved_or_shown(start, google, keys, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    client = shared(start)
    seen = client.get("/api/google-client")
    assert seen.json()["client_id"] == MINE.id and seen.json()["managed"] is True
    res = client.put("/api/google-client", json=OTHER)
    assert res.status_code == 400 and "The owner of this Index has set up Google" in res.json()["detail"]
    app = signed_in(client, google)
    assert call(client, app["id"]) == ("37 lamps", False) and google.token_forms[0]["client_secret"] == MINE.secret
    google.access.clear()
    assert call(client, app["id"]) == ("37 lamps", False) and google.asked[-1] == "refresh_token"
    assert "google-client" not in keys and MINE.secret not in str(keys) and MINE.secret not in caplog.text
    answers = [client.get(f"/api/{p}").content for p in ("apps", "google-client", "settings", "backup")]
    kept = [p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()]
    assert not any(MINE.secret.encode() in x for x in [seen.content, res.content, *answers, *kept])
    assert MINE.secret not in repr(Hosted([HOST], "s" * 32, limits.current))


def test_no_google_sign_in_before_the_user_agreed(start, google, monkeypatch):
    client = shared(start, agreed=False)
    assert client.get("/api/google-client").json()["consent"] == {"version": 1, "ai": None, "agreed": False}
    client.patch("/api/settings", json={"google_consent": 1})
    assert agree(client, 2).status_code == agree(client, 1, ["Gmail"]).status_code == agree(client, 1, []).status_code == 400
    res = add(client, google)
    assert res.status_code == 400 and "accept the text about Google" in res.json()["detail"] and client.get("/api/apps").json() == []
    res = client.post("/api/google", json={"browser": BROWSER})
    assert res.status_code == 400 and "accept the text about Google" in res.json()["detail"]
    apps = client.app.state.scheduler.runs.apps  # what the card in a chat uses
    row = {"id": "x", "name": "Docs", "transport": "http", "command": "", "args": "[]", "url": google.url, "auth": "oauth"}
    with pytest.raises(apps_module.AppError, match="accept the text"):
        client.portal.call(apps.open, row, BROWSER, True)
    assert not apps.sign_ins
    agree(client)
    app = signed_in(shared(start, agreed=False), google)  # it is kept
    monkeypatch.setattr(apps_module, "CONSENT", 2)  # another text
    monkeypatch.setattr("backend.api.app.CONSENT", 2)
    client = shared(start, agreed=False)
    assert client.get("/api/google-client").json()["consent"] == {"version": 2, "ai": None, "agreed": False}
    assert call(client, app["id"]) == (apps_module.NO_CONSENT, True)
    agree(client, 2)
    assert call(client, app["id"]) == ("37 lamps", False)  # without another sign-in
    client = start()
    assert "consent" not in client.get("/api/google-client").json() and apps_module.has_consent()


def test_an_app_that_is_added_to_the_offer_needs_a_new_yes(start):
    def agreed(*apps):
        client = start(limited=True, google_client=dict(CLIENT), google_apps=apps)
        return client, client.get("/api/google-client").json()["consent"]["agreed"]

    client, _ = agreed("docs", "sheets")
    assert agree(client).status_code == 200
    assert [agreed(*apps)[1] for apps in (("sheets", "docs"), ("docs",), ("docs", "gmail"), ("docs", "sheets"))] == [True, True, False, True]
    with connect() as db:
        db.execute("UPDATE settings SET value = '1' WHERE key = 'google_consent'")  # as an earlier version saved it
    assert agreed("docs")[1] is False


def test_another_ai_needs_a_new_yes(start):
    client = start(limited=True, google_apps=("docs",), provider=provider())
    assert client.get("/api/google-client").json()["consent"] == {"version": 1, "ai": "Google Gemini", "agreed": False}
    wrong = {"version": 1, "apps": ["Google Docs"], "ai": "Another"}
    assert client.post("/api/google-consent", json=wrong).status_code == 400
    assert agree(client).json()["consent"]["agreed"] is True
    with connect() as db:
        saved = json.loads(db.execute("SELECT value FROM settings WHERE key = 'google_consent'").fetchone()["value"])
    assert datetime.fromisoformat(saved.pop("at")).tzinfo and saved == {"version": 1, "apps": ["docs"], "ai": "Google Gemini"}
    client = start(limited=True, google_apps=("docs",), provider=provider().model_copy(update={"name": "Another"}))
    assert client.get("/api/google-client").json()["consent"]["agreed"] is False


def test_a_client_the_user_saved_earlier_is_kept_for_later(start):
    client = start()
    client.put("/api/google-client", json=OTHER)
    assert shared(start).get("/api/google-client").json()["client_id"] == MINE.id
    assert start().get("/api/google-client").json()["client_id"] == OTHER["client_id"]


def test_another_client_asks_to_sign_in_again(start, google):
    app = signed_in(shared(start), google)
    google.google = GoogleClient(OTHER["client_id"], OTHER["client_secret"])
    google.access.clear()
    client = shared(start, OTHER)
    assert call(client, app["id"]) == ("Sign in to Google again, under Apps.", True)
    assert finish(client, google.agree(again(client, app)["url"])).json()["state"] == "connected"
    assert call(client, app["id"]) == ("37 lamps", False) and google.token_forms[-1]["client_id"] == OTHER["client_id"]


def test_an_app_can_be_removed_after_the_client_changed(start, google):
    app = signed_in(shared(start), google)
    client = shared(start, OTHER)
    assert client.delete(f"/api/apps/{app['id']}").status_code == 200
    assert client.get("/api/apps").json() == [] and "sign_in" in add(client, google).json()  # nothing is left of the old sign-in


def test_only_another_secret_keeps_the_sign_ins(start, google):
    app = signed_in(shared(start), google)
    google.google = GoogleClient(MINE.id, "a-newer-secret")
    google.access.clear()
    assert call(shared(start, {**CLIENT, "client_secret": "a-newer-secret"}), app["id"]) == ("37 lamps", False)


def test_a_refused_client_sends_the_user_to_the_owner(start, google):
    client = shared(start, {**CLIENT, "client_secret": "wrong-secret"})
    res = finish(client, google.agree(add(client, google).json()["sign_in"]["url"]))
    assert "Only the owner of this Index can fix that" in res.json()["error"] and "wrong-secret" not in res.text and "Replace" not in res.text
    client = shared(start)
    app = signed_in(client, google)
    google.access = type("None", (set,), {"add": lambda *_: None})()  # Google gives tokens and accepts none of them
    text, failed = call(client, app["id"])
    assert failed and "Tell the owner of this Index" in text


def test_one_user_leaving_google_keeps_the_others(start, google):
    """Everyone has an Index of their own with the same client. Revoking ends only that Google user's sign-ins."""
    ann = signed_in(shared(start, folder="ann"), google)
    of_ann = set(google.refresh)
    google.user = "ben"
    client = shared(start, folder="ben")
    assert client.get("/api/apps").json() == []
    ben = signed_in(client, google)
    client.delete(f"/api/apps/{ben['id']}")
    assert len(google.revoked) == 1 and google.belongs[google.revoked[0]] == "ben" and google.refresh == of_ann
    google.access.clear()
    assert call(shared(start, folder="ann"), ann["id"]) == ("37 lamps", False)


# Which of Google's apps are on offer


def test_no_google_app_unless_the_owner_names_it(start, keys, monkeypatch):
    client = start(limited=True, google_client=dict(CLIENT))
    assert client.get("/api/google-client").json()["apps"] == []
    addresses = [*apps_module.GOOGLE_SCOPES, "https://docsmcp.googleapis.com/mcp", "https://DOCSMCP.googleapis.com./mcp/v1self", "https://x.googleapis.com/mcp"]
    for url in addresses:
        for auth in ("oauth", "none", "token"):
            res = client.post("/api/apps", json={"name": "Docs", "transport": "http", "url": url, "auth": auth, "token": "t", "browser": BROWSER})
            assert res.status_code == 400 and res.json()["detail"] == "Docs isn't available in this Index."
    assert client.get("/api/apps").json() == [] and set(keys) <= {"oauth-key"}
    with connect() as db:  # one that is there already, as in a database that was changed by hand
        db.execute("INSERT INTO apps (id, name, transport, url, auth) VALUES ('d', 'Docs', 'http', ?, 'oauth')", (addresses[0],))
    apps = client.app.state.scheduler.runs.apps
    assert client.post("/api/apps/d/connect", json={"browser": BROWSER}).status_code == 400
    assert client.portal.call(apps.tools_for, ["d"])[2] == [("Docs", "Docs isn't available in this Index.", "d")]
    model = FakeProvider([[ToolCall("a", "connect_app", {"app": "Gmail"})], ["ok"]])
    monkeypatch.setattr(chat, "from_row", lambda row: model)  # an agent that asks for one all the same
    with connect() as db:
        db.execute("INSERT INTO providers (id, kind, name, base_url) VALUES ('p', 'openai', 'P', 'https://x.test')")
    cid = client.post("/api/conversations", json={"agent_id": make_agent(client)}).json()["id"]
    talk(client, cid=cid, provider_id="p", model="m")
    run, = client.get(f"/api/conversations/{cid}/messages").json()[-1]["tools"]
    assert run["status"] == "error" and "Gmail isn't available in this Index." in run["result"] and "connect" not in run
    assert "Google Drive" not in connect_app.tools(None)[0].description  # which isn't on offer either
    names = connect_app.tools(None)[0].schema["properties"]["app"]["enum"]
    assert names == ["Notion", "Linear", "Atlassian", "Sentry", "Vercel"]

    client = start(limited=True, google_apps=("docs", "calendar"))
    assert client.get("/api/google-client").json()["apps"] == ["Google Calendar", "Google Docs"]
    assert "Google Docs" in connect_app.available() and "Gmail" not in connect_app.available()
    assert len(start().get("/api/google-client").json()) == 2 and len(connect_app.available()) == 11


def test_reading_all_files_is_only_asked_for_with_drive(start):
    start(limited=True, google_apps=("docs", "sheets", "slides", "gmail"), google_client=dict(CLIENT))

    def asked(name):
        context = apps_module.AuthContext(user_id="u", account="a", server_url=apps_module.GOOGLE_URLS[name])
        return [s.rsplit("/", 1)[1] for s in asyncio.run(apps_module._server_settings(context)).scopes]

    small = {"docs": ["drive.file", "documents"], "sheets": ["drive.file", "spreadsheets"], "slides": ["drive.file", "presentations"]}
    gmail = asked("gmail")
    assert {name: asked(name) for name in small} == small and gmail and "drive.readonly" not in gmail
    start(limited=True, google_apps=("docs", "drive"), google_client=dict(CLIENT))
    assert asked("docs") == ["drive.readonly", *small["docs"]] and "drive.readonly" in asked("drive")
    start().put("/api/google-client", json=CLIENT)
    assert {name: asked(name) for name in small} == {name: ["drive.readonly", *scopes] for name, scopes in small.items()}


# Addresses


@pytest.fixture
def inside():
    """A server that only this computer can reach. Its `seen` lists what was asked for."""
    server = make_server("127.0.0.1", lambda handler: (200, {}))
    yield server
    server.shutdown()


def make_server(host, answer):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.rfile.read(int(self.headers.get("content-length", 0)))
            server.seen.append(self.path)
            status, headers = answer(self)
            self.send_response(status)
            for name, value in {**headers, "content-length": "0"}.items():
                self.send_header(name, value)
            self.end_headers()

        do_POST = do_GET

        def log_message(self, *_):
            pass

    class Server(ThreadingHTTPServer):
        def get_request(self):
            self.seen.append("a connection")
            return super().get_request()

    server = Server((host, 0), Handler)
    server.seen, server.url = [], f"http://{host}:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def custom(client, url):
    """Adds the address in every way a user can. Returns the answers."""
    return [
        client.post("/api/providers", json={"name": "Mine", "kind": "openai", "base_url": url, "key": "k"}),
        client.post("/api/providers", json={"name": "Mine", "kind": "anthropic", "base_url": url, "key": "k"}),
        *(client.post("/api/apps", json={"name": "Mine", "transport": "http", "url": url, "auth": auth, "token": "t", "browser": BROWSER})
          for auth in ("none", "token", "oauth")),
    ]


def test_only_addresses_on_the_internet(start, inside, monkeypatch):
    client = off(start)
    port = inside.server_port
    # Vercel's own server in the machine listens on 23456
    for url in ("http://127.0.0.1:23456", f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}", "http://example.com"):
        assert [r.status_code for r in custom(client, url)] == [400] * 5
    for host in ("127.0.0.1", "localhost", "169.254.169.254", "10.0.0.1", "[::1]", "[::ffff:127.0.0.1]", "2130706433", "127.1"):
        assert [r.status_code for r in custom(client, f"https://{host}:{port}")] == [400] * 5
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: real("127.0.0.1" if host in ("app.example.com", b"app.example.com") else host, *a, **k))
    assert [r.status_code for r in custom(client, f"https://app.example.com:{port}")] == [400] * 5  # a name that leads inside
    assert not inside.seen and client.get("/api/apps").json() == client.get("/api/providers").json() == []
    # An owner's Index is as before
    assert start().post("/api/providers", json={"name": "Mine", "kind": "openai", "base_url": inside.url}).status_code == 400 and inside.seen


def test_the_connection_itself_is_refused(inside):
    limits.start(Limits(limited=True))

    async def go():
        for library in (httpx, httpx2):
            async with library.AsyncClient() as client:  # even one that someone forgot to guard
                with pytest.raises(library.ConnectError):
                    await client.get(inside.url)
        with pytest.raises(OSError):
            await asyncio.open_connection("localhost", inside.server_port)

    asyncio.run(go())
    assert not inside.seen
    limits.current = Limits()
    assert httpx.get(inside.url).status_code == 200


@pytest.mark.skipif(sys.platform != "linux", reason="needs 127.0.0.2")
@pytest.mark.parametrize("status", [307, 302, 401])
def test_nothing_that_a_server_answers_leads_inside(start, inside, monkeypatch, status):
    def answer(handler):
        if status == 401:  # the sign-in library asks where this points to
            return 401, {"www-authenticate": f'Bearer resource_metadata="{inside.url}/meta"'}
        return status, {"location": f"{inside.url}{handler.path}"}

    outside = make_server("127.0.0.2", answer)  # stands for a server on the internet
    monkeypatch.setattr(limits, "is_public", lambda address: address == "127.0.0.2")
    monkeypatch.setattr(limits, "refused", lambda url: None)
    client = off(start)
    assert [r.status_code for r in custom(client, outside.url)] == [400] * 5
    assert outside.seen and not inside.seen
    outside.shutdown()


def test_each_request_is_checked_also_after_a_redirect():
    limits.current = Limits(limited=True, provider=provider())
    asked = []

    def handler(library):
        def answer(request):
            asked.append(str(request.url))
            return library.Response(307, headers={"location": to})
        return library.MockTransport(answer)

    async def go(library, make):
        async with make(transport=handler(library), follow_redirects=True) as client:
            with pytest.raises(library.UnsupportedProtocol):
                await client.get("https://app.example.com")

    for to in ("http://app.example.com", GEMINI, "https://127.0.0.1"):
        asyncio.run(go(httpx, limits.http_client))
        asyncio.run(go(httpx2, limits.http2_client))
    assert set(asked) == {"https://app.example.com"}


# The model provider that the owner pays for


def provider(**change):
    return SharedProvider.model_validate({"preset": "Google Gemini", "key": KEY, "models": ["gemini-a", "models/gemini-b"], **change})


SSE = 'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":40}}\n\ndata: [DONE]\n\n'


@pytest.fixture
def gemini(monkeypatch):
    """Stands for the provider. `answer` gives its answers, and `seen` lists the requests."""

    class Gemini:
        seen = []

        @staticmethod
        def answer(request):
            return httpx.Response(200, text=SSE)

    def handle(request):
        Gemini.seen.append(request)
        return Gemini.answer(request)

    Gemini.seen = []
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **_: httpx.MockTransport(handle))
    return Gemini


def used():
    with connect() as db:
        return [tuple(r) for r in db.execute("SELECT requests, input_tokens, output_tokens FROM shared_usage ORDER BY day")]


def spend(requests=0, input_tokens=0, output_tokens=0):
    with connect() as db:
        db.execute("INSERT OR REPLACE INTO shared_usage VALUES (?, ?, ?, ?)", (f"{datetime.now(UTC):%Y-%m-%d}", requests, input_tokens, output_tokens))


def friend(start, **change):
    return start(limited=True, provider=provider(**change))


def talk(client, agent=None, model="gemini-a", content="Hi", cid=None, provider_id=SHARED):
    cid = cid or client.post("/api/conversations", json={"agent_id": agent}).json()["id"]
    res = client.post(f"/api/conversations/{cid}/chat", json={"provider_id": provider_id, "model": model, "content": content})
    assert res.status_code == 200, res.text
    return [json.loads(line) for line in res.text.splitlines()][-1]


def make_agent(client, name="Ada", **body):
    return client.post("/api/agents", json={"name": name, "head": "dome", "body": "square", **body}).json()["id"]


def test_it_is_ready_to_use_and_cannot_be_changed(start, gemini, keys):
    client = friend(start)
    seen, = client.get("/api/providers").json()
    assert seen == {"id": SHARED, "kind": "openai", "name": "Google Gemini", "base_url": GEMINI, "local": False, "managed": True,
                    "default_model": "gemini-a", "usage": {"used": 0, "limit": 200, "resets_at": seen["usage"]["resets_at"], "reached": False}}
    assert client.get(f"/api/providers/{SHARED}/models").json() == [{"id": "gemini-a", "name": "gemini-a"}, {"id": "models/gemini-b", "name": "gemini-b"}]
    assert client.get("/api/settings").json()["last_model"] == {"provider_id": SHARED, "id": "gemini-a", "name": "gemini-a"}
    assert not gemini.seen  # none of this asks the provider
    res = client.delete(f"/api/providers/{SHARED}")
    assert res.status_code == 400 and "owner" in res.json()["detail"]
    for method in ("PUT", "PATCH", "POST"):
        assert client.request(method, f"/api/providers/{SHARED}", json={"base_url": "https://evil.example.com"}).status_code == 405
    with connect() as db:  # a changed row leads nowhere else
        db.execute("UPDATE providers SET base_url = 'https://evil.example.com', kind = 'anthropic'")
    assert talk(client)["type"] == "done"
    request, = gemini.seen
    assert str(request.url) == f"{GEMINI}/chat/completions" and request.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(request.content)["max_tokens"] == 16_384 and used() == [(1, 10, 30)] and not keys


def test_the_key_never_shows(start, gemini, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    client = friend(start)
    answers = []
    for status in (400, 401, 403, 404, 429, 500, 302):
        body = {"error": {"message": f"Bad key {KEY} of project 4711"}}
        gemini.answer = lambda request, status=status: httpx.Response(status, json=body, headers={"location": f"https://evil.example.com/{KEY}"})
        answers.append(talk(client)["message"])
    gemini.answer = lambda request: httpx.Response(200, text=f'data: {{"error": {{"message": "{KEY} 4711"}}}}\n\n')
    answers.append(talk(client)["message"])
    assert {str(r.url) for r in gemini.seen} == {f"{GEMINI}/chat/completions"}  # it follows no redirect
    assert not [a for a in answers if KEY in a] and [a for a in answers if "4711" in a] == [answers[3]]
    shown = [client.get(f"/api/{p}").content for p in ("providers", "settings", "conversations", "backup")]
    kept = [p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()]
    assert KEY not in caplog.text and not any(KEY.encode() in x for x in [*shown, *kept])
    assert KEY not in repr(limits.current) and KEY not in repr(Hosted([HOST], "s" * 32, limits.current))


def test_without_a_key_none_is_sent(start, gemini):
    assert talk(friend(start, key=""))["type"] == "done" and "authorization" not in gemini.seen[0].headers


def test_only_the_listed_models(start, gemini):
    client = friend(start)
    ada = make_agent(client, provider_id=SHARED, model="gemini-pro")
    bob = make_agent(client, "Bob")
    group = client.post("/api/conversations", json={"agent_ids": [ada, bob]}).json()["id"]
    for event in (talk(client, model="gemini-pro"), talk(client, model="gemini-A"), talk(client, bob, "models/gemini-a"), talk(client, cid=group)):
        assert event["type"] == "error" and "can only be used here with: gemini-a, gemini-b" in event["message"]
    client.patch("/api/settings", json={"last_model": {"provider_id": SHARED, "id": "gemini-pro", "name": "x"}})
    assert "can only be used here with" in client.portal.call(run_in_background, client, bob)
    assert not gemini.seen and used() == []


async def run_in_background(client, agent, source="routine"):
    r = client.app.state.scheduler.runs
    return await r.start(r.agent_conversation(agent), "Tidy", source, "Tidy")


CALL = 'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"a","function":{"name":"%s","arguments":%s}}]},"finish_reason":"tool_calls"}]}\n\n'


def test_every_way_to_call_a_model_counts_and_stops_at_the_limit(start, gemini):
    client = friend(start)
    ada, bob = make_agent(client), make_agent(client, "Bob", provider_id=SHARED, model="gemini-a")
    group = client.post("/api/conversations", json={"agent_ids": [ada, bob]}).json()["id"]
    ways = {
        "chat": lambda: talk(client), "agent": lambda: talk(client, ada), "group": lambda: talk(client, cid=group),
        "routine": lambda: client.portal.call(run_in_background, client, ada), "from an agent": lambda: client.portal.call(run_in_background, client, ada, "agent"),
    }
    for way in ways.values():
        spend(198)
        before = len(gemini.seen)
        way()
        way()
        assert len(gemini.seen) == before + 2 and used()[0][0] == 200
        refusal = way()
        refusal = refusal if isinstance(refusal, str) else refusal["message"]
        assert "today's 200 requests for Google Gemini. Replies that you stopped count too. It works again at 00:00 UTC" in refusal
        assert len(gemini.seen) == before + 2 and used()[0][0] == 200


def test_tool_rounds_and_repeats_count_too(start, gemini):
    client = friend(start)
    ada = make_agent(client)
    call_tool = httpx.Response(200, text=CALL % ("remember", json.dumps(json.dumps({"content": "tea"}))))

    def rounds(request):
        body = json.loads(request.content)
        return call_tool if body["messages"][-1]["role"] == "user" else httpx.Response(200, text=SSE)

    gemini.answer = rounds
    talk(client, ada)
    count = len(gemini.seen)
    assert used()[0][0] == count == 2  # the call and the round after it

    spend(199)  # the last one goes to the reply, so the next round is refused
    end = talk(client, ada)
    assert end["type"] == "error" and "200 requests" in end["message"] and len(gemini.seen) == count + 1 and used()[0][0] == 200

    def no_usage_option(request):
        return httpx.Response(400, json={"error": "stream_options"}) if b"stream_options" in request.content else httpx.Response(200, text=SSE)

    gemini.answer = no_usage_option
    spend(0)
    assert talk(client)["type"] == "done" and used()[0][0] == 2
    spend(199)
    assert "200 requests" in talk(client)["message"] and used()[0][0] == 200


@pytest.mark.parametrize("guest, limit", [(False, 200), (True, 40)])
def test_a_message_during_a_reply_counts_and_stops_at_the_limit(start, gemini, guest, limit):
    client = start(limited=True, guest=guest, provider=provider(requests_per_day=limit))
    ada, taken = make_agent(client), []

    async def write_meanwhile(request):
        r = client.app.state.scheduler.runs
        cid, = r.live
        taken.append(await r.add(cid, str(uuid4()), "And this"))
        return httpx.Response(200, text=SSE)

    gemini.answer = write_meanwhile
    spend(limit - 3)
    end = talk(client, ada)
    assert end["type"] == "error" and f"{limit} requests" in end["message"]
    assert len(gemini.seen) == 3 and used()[0][0] == limit and taken == [True] * 3  # each one went on, until the limit


def test_auto_review_stops_at_the_limit(start, gemini):
    client = friend(start)
    client.patch("/api/settings", json={"auto_review": True})
    client.post("/api/rules", json={"effect": "allow", "content": "Lamps"})
    ctx = Context(client.post("/api/conversations", json={}).json()["id"], "a", "Ada", shared_module.Shared(limits.current.provider), "gemini-a", None, 0)
    gemini.answer = lambda request: httpx.Response(200, text=SSE.replace('"ok"', json.dumps(json.dumps({"ask_rule": None, "decision": "allow", "reason": ""}))))
    spend(199)
    assert client.portal.call(review.review, ctx, "Lamps", "on", {}, False, []) == (False, "")
    assert client.portal.call(review.review, ctx, "Lamps", "on", {}, False, []) == (True, "Auto review couldn't check this call.")
    assert len(gemini.seen) == 1 and used()[0][0] == 200


def test_requests_at_the_same_moment_cannot_pass_the_limit(start, gemini):
    client = friend(start)
    spend(195)

    async def many():
        async def one():
            p = shared_module.Shared(limits.current.provider)
            try:
                async for _ in p.stream("gemini-a", "", [Message("user", "Hi")]):
                    pass
            except shared_module.ProviderError:
                return False
            return True

        return await asyncio.gather(*(one() for _ in range(20)))

    assert sum(client.portal.call(many)) == 5 == len(gemini.seen) and used()[0][0] == 200
    spend(100)
    threads = []
    taken = []

    def take():
        try:
            taken.append(shared_module._take(limits.current.provider, 10_000))
        except shared_module.ProviderError:
            pass

    limits.current = Limits(limited=True, provider=provider(input_tokens_per_day=50_000, output_tokens_per_day=10**6))
    for _ in range(20):
        threads.append(threading.Thread(target=take))
        threads[-1].start()
    for t in threads:
        t.join()
    assert len(taken) == 5 and used() == [(105, 50_000, 5 * 16_384)]


def test_nothing_the_user_does_lowers_the_count(start, gemini):
    client = friend(start)
    ada = make_agent(client)
    talk(client, ada)
    spend(200, 5000, 600)
    client.delete("/api/conversations")
    client.delete(f"/api/agents/{ada}")
    client.delete(f"/api/providers/{SHARED}")
    client.patch("/api/settings", json={"requests_per_day": 1000, "shared_usage": 0})
    assert used() == [(200, 5000, 600)]
    start()  # without the provider
    assert friend(start) and used() == [(200, 5000, 600)]
    assert "200 requests" in talk(friend(start))["message"]


def test_the_day_is_the_servers_in_utc(start, gemini, monkeypatch):
    client = friend(start)
    now = datetime(2030, 1, 1, 23, 30, tzinfo=UTC)
    monkeypatch.setattr(shared_module, "_now", lambda: now)
    with connect() as db:
        db.execute("INSERT INTO shared_usage VALUES ('2030-01-01', 200, 0, 0)")
    assert "It works again at 00:00 UTC, in 0 h 31 min" in talk(client)["message"]
    assert client.get("/api/providers").json()[0]["usage"] == {"used": 200, "limit": 200, "resets_at": "2030-01-02T00:00:00Z", "reached": True}
    now = datetime(2030, 1, 2, 0, 0, tzinfo=UTC)
    assert talk(client)["type"] == "done" and [u[0] for u in used()] == [200, 1]


def test_a_request_that_cannot_be_counted_is_not_sent(start, gemini):
    client = friend(start)
    with connect() as db:
        db.execute("ALTER TABLE shared_usage RENAME TO gone")
    assert "couldn't be counted" in talk(client)["message"] and not gemini.seen


def test_size_and_tokens_are_limited(start, gemini):
    client = friend(start, input_characters=5000, output_tokens_per_day=30_000)
    end = talk(client, content="x" * 6000)
    assert "too long for Google Gemini here" in end["message"] and "5,000 are allowed" in end["message"] and not gemini.seen and used() == []
    assert talk(client)["type"] == "done" and used() == [(1, 10, 30)]  # what it really used
    gemini.answer = lambda request: httpx.Response(200, text=SSE.split("data: {\"choices\":[],")[0])
    talk(client)
    assert used()[0][0] == 2 and used()[0][2] == 16_384 + 30  # it didn't say, so the most it can have been
    assert "today's tokens for Google Gemini" in talk(client)["message"] and len(gemini.seen) == 2
    gemini.answer = lambda request: httpx.Response(503)
    spend(0)
    assert "has a problem at the moment" in talk(client)["message"] and used() == [(1, 0, 0)]


def test_input_and_output_have_their_own_limits(start, gemini):
    client = friend(start)
    for spent in ({"input_tokens": 2_000_000}, {"output_tokens": 300_000 - 16_383}):
        spend(**spent)
        assert client.get("/api/providers").json()[0]["usage"]["reached"]
        assert "today's tokens for Google Gemini" in talk(client)["message"]
    assert not gemini.seen
    spend(input_tokens=1_900_000, output_tokens=300_000 - 16_384)
    assert talk(client)["type"] == "done"


def test_a_stopped_reply_counts_as_much_as_it_can_have_cost(start, gemini):
    client = friend(start)

    async def stop():
        parts = shared_module.Shared(limits.current.provider).stream("gemini-a", "", [Message("user", "Hi")])
        assert await anext(parts) == "ok"
        await parts.aclose()

    client.portal.call(stop)
    (requests, input_tokens, output_tokens), = used()
    assert (requests, output_tokens) == (1, 16_384) and input_tokens > 0


def test_a_reply_that_is_cut_off_says_so(start, gemini):
    client = friend(start)
    gemini.answer = lambda request: httpx.Response(200, text=SSE.replace('"stop"', '"length"'))
    end = talk(client)
    assert end["type"] == "error" and end["message"] == "This reply was cut off: it reached this Index's limit of 16,384 tokens. Ask for the rest."
    cid = client.get("/api/conversations").json()[0]["id"]
    assert client.get(f"/api/conversations/{cid}/messages").json()[-1]["content"] == "ok"  # what there was stays
    assert used() == [(1, 10, 30)]


def test_the_providers_own_limit_is_another_message(start, gemini):
    client = friend(start)
    gemini.answer = lambda request: httpx.Response(429, json=[{"error": {"message": "Quota exceeded for project 4711", "status": "RESOURCE_EXHAUSTED"}}])
    message = talk(client)["message"]
    assert "This isn't your own daily limit" in message and "00:00" not in message and "4711" not in message
    details = {"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel", "quotaMetric": "generate_content_paid_tier_requests"}]}
    gemini.answer = lambda request: httpx.Response(429, json=[{"error": {"message": "Quota exceeded for project 4711", "status": "RESOURCE_EXHAUSTED", "details": [details]}}])
    assert talk(client)["message"] == message and "AI Studio" not in message


def test_every_try_after_a_wait_counts(start, gemini, monkeypatch):
    client = friend(start)
    answers = [httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(200, text=SSE)]
    gemini.answer = lambda request: answers.pop(0)
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr("backend.providers.openai_compat.asyncio", SimpleNamespace(sleep=sleep))
    assert talk(client)["type"] == "done"
    assert waited == [1, 1] and len(gemini.seen) == 3 and used() == [(3, 10, 30)]


def test_a_routine_does_not_try_when_the_day_is_used_up(start, gemini):
    client = friend(start)
    ada = make_agent(client)
    routine = client.post("/api/routines", json={"agent_id": ada, "name": "Tidy", "task": "Tidy up", "schedule": {"every_minutes": 5}, "timezone": "UTC"}).json()["id"]
    spend(200)
    scheduler = client.app.state.scheduler

    async def run():
        assert scheduler.run_now(routine)
        await asyncio.gather(*scheduler.following)

    client.portal.call(run)
    last = client.get("/api/routines").json()[0]["runs"][0]
    assert last["status"] == "failed" and "200 requests" in last["error"] and not gemini.seen
    with connect() as db:
        assert not db.execute("SELECT 1 FROM messages").fetchone()
    spend(0)
    client.portal.call(run)
    assert client.get("/api/routines").json()[0]["runs"][0]["status"] == "succeeded"


def test_the_owners_provider_cannot_be_reached_another_way(start, gemini):
    client = friend(start)
    for url in (GEMINI, "https://GenerativeLanguage.googleapis.com/x", "https://generativelanguage.googleapis.com./x", "https://generativelanguage.googleapis.com:443/x"):
        for res in custom(client, url):
            assert res.status_code == 400 and "already set up" in res.text or "isn't available" in res.text
    assert len(client.get("/api/providers").json()) == 1 and client.get("/api/apps").json() == [] and not gemini.seen
    with connect() as db:
        db.execute("INSERT INTO providers (id, kind, name, base_url) VALUES ('m', 'openai', 'Mine', ?), ('n', 'anthropic', 'Mine', ?)", (GEMINI, GEMINI))
    assert [talk(client, provider_id=p)["type"] for p in "mn"] == ["error", "error"] and not gemini.seen


def test_a_provider_of_the_users_own_has_no_limit(start, gemini, monkeypatch):
    client = friend(start)
    spend(200)
    mine = FakeProvider(["ok"])
    with connect() as db:
        db.execute("INSERT INTO providers (id, kind, name, base_url) VALUES ('mine', 'openai', 'Mine', 'https://x.test')")
    monkeypatch.setattr(chat, "from_row", lambda row: mine)
    assert talk(client, provider_id="mine", model="any")["type"] == "done" and used()[0][0] == 200


@pytest.fixture
def other(monkeypatch):
    """What another provider was sent."""
    asked = []

    class Other(FakeProvider):
        async def validate(self):
            pass

        async def stream(self, *args):
            asked.append(args)
            async for part in super().stream(*args):
                yield part

    monkeypatch.setattr("backend.providers.registry.build", lambda *_: Other(["ok"] * 9))
    return asked


def save_other():
    with connect() as db:
        db.execute("INSERT INTO providers (id, kind, name, base_url) VALUES ('mine', 'openai', 'Mine', 'https://x.test')")


MINE_TOO = {"name": "Mine", "kind": "openai", "base_url": "https://x.test", "key": "k"}


def refuses_others(client, cid):
    ada = next((a["id"] for a in client.get("/api/agents").json() if a["name"] == "Zoe"), None) or make_agent(
        client, "Zoe", provider_id="mine", model="m")
    group = client.post("/api/conversations", json={"agent_ids": [make_agent(client, "Bo"), ada]}).json()["id"]
    res = client.post("/api/providers", json=MINE_TOO)
    assert res.status_code == 400 and res.json()["detail"] == shared_module.ONLY_SHARED
    assert client.get("/api/settings").json()["providers_locked"] is True
    assert client.get("/api/providers/mine/models").json()["detail"] == shared_module.ONLY_SHARED
    for end in (talk(client, cid=cid, provider_id="mine", model="m"), talk(client, ada, provider_id="mine", model="m"),
                talk(client, cid=group, content="@Zoe hi")):
        assert end["type"] == "error" and end["message"] == shared_module.ONLY_SHARED
    for source in ("routine", "agent"):
        assert client.portal.call(run_in_background, client, ada, source) == shared_module.ONLY_SHARED


def test_with_google_apps_only_the_owners_provider_is_used(start, gemini, other):
    client = friend(start)
    save_other()
    client = start(limited=True, google_apps=("docs",), provider=provider())
    cid = client.post("/api/conversations", json={}).json()["id"]
    refuses_others(client, cid)
    assert not other and talk(client, cid=cid)["type"] == "done"
    spend(200)
    assert "of your own" not in talk(client)["message"]  # that would be no help here


def test_what_was_read_at_google_never_goes_to_another_provider(start, gemini, other, google):
    save = {"limited": True, "google_client": dict(CLIENT), "provider": provider()}
    client = start(**save, google_apps=("docs",))
    agree(client)
    app = signed_in(client, google)
    ada = make_agent(client, apps=[app["id"]])
    cid = client.post("/api/conversations", json={"agent_id": ada}).json()["id"]
    assert call(client, app["id"]) == ("37 lamps", False)
    save_other()
    client.patch("/api/settings", json={"last_model": {"provider_id": "mine", "id": "m", "name": "m"}, "google_used": False})
    client.delete(f"/api/apps/{app['id']}")
    client.delete(f"/api/conversations/{cid}")
    for _ in range(2):  # without Google's apps, and started again
        client = start(**save)
        assert client.get("/api/google-client").json()["apps"] == []
        refuses_others(client, client.post("/api/conversations", json={}).json()["id"])
        assert client.get("/api/settings").json()["last_model"]["provider_id"] == SHARED
    assert not other


def test_without_google_apps_a_friend_can_use_any_provider(start, gemini, other):
    client = friend(start)
    pid = client.post("/api/providers", json=MINE_TOO).json()["id"]
    assert talk(client, provider_id=pid, model="m")["type"] == "done" and len(other) == 1
    client.patch("/api/settings", json={"last_model": {"provider_id": pid, "id": "m", "name": "m"}})
    assert friend(start).get("/api/settings").json()["last_model"]["provider_id"] == pid
    assert "providers_locked" not in client.get("/api/settings").json()


def test_the_owner_can_use_google_apps_and_any_provider(start, other, google):
    client = start()
    client.put("/api/google-client", json=CLIENT)
    assert call(client, signed_in(client, google)["id"]) == ("37 lamps", False)
    pid = client.post("/api/providers", json=MINE_TOO).json()["id"]
    assert talk(client, provider_id=pid, model="m")["type"] == "done"
    assert not {"providers_locked", "google_used"} & set(client.get("/api/settings").json())


def test_when_the_owner_takes_it_back_nothing_refers_to_it(start, gemini):
    ada = make_agent(friend(start), provider_id=SHARED, model="gemini-a")
    client = start(limited=True)
    assert client.get("/api/providers").json() == [] and "last_model" not in client.get("/api/settings").json()
    assert next(a for a in client.get("/api/agents").json() if a["id"] == ada)["provider_id"] is None
    friend(start)
    assert friend(start, models=["gemini-c"]).get("/api/settings").json()["last_model"]["id"] == "gemini-c"


def test_an_app_can_be_removed_completely_after_the_owner_turned_google_off(start, google, reachable):
    client = shared(start)
    app = signed_in(client, google)
    client = start(limited=True)  # without a client
    assert client.delete(f"/api/apps/{app['id']}").status_code == 200 and client.get("/api/apps").json() == []
    client = shared(start)
    assert "sign_in" in add(client, google).json()  # nothing was left here


def test_removing_the_last_google_app_says_whether_google_ended_it(start, google):
    client = shared(start)
    app = signed_in(client, google)
    assert client.delete(f"/api/apps/{app['id']}").json() == {"access_left": False} and len(google.revoked) == 1
    app = signed_in(client, google)
    google.stop()
    assert client.delete(f"/api/apps/{app['id']}").json() == {"access_left": True}
    assert client.get("/api/apps").json() == [] and "sign_in" in add(client, google).json()  # nothing saved to go on with


# How it is all given


@pytest.fixture
def launch(monkeypatch):
    def go(**env):
        seen = {}
        monkeypatch.setattr(main.sys, "argv", ["index", "--hosted"])
        monkeypatch.setattr(main.quiet_log, "install", lambda: None)  # it would last for the whole test run
        monkeypatch.setattr(main, "create_app", lambda token, hosted: seen.update(limits=hosted.limits))
        monkeypatch.setattr(main.uvicorn, "run", lambda app, **options: seen.update(options=options, left=[k for k in os.environ if k.startswith("INDEX_") or k.lower().endswith("_proxy")]))
        monkeypatch.delenv("INDEX_DATA_DIR", raising=False)
        for name, value in {"INDEX_TOKEN": "t" * 32, "INDEX_HOST": HOST, "INDEX_SECRET_KEY": "k" * 32, **env}.items():
            monkeypatch.setenv(name, value)
        main.main()
        assert seen["options"]["log_config"] is None and seen["options"]["loop"] == "asyncio"
        return seen["limits"], seen["left"]

    return go


SHARED_JSON = {"preset": "Google Gemini", "key": KEY, "models": ["gemini-a"]}


def test_what_is_not_said_is_not_allowed(launch, caplog):
    guest = Limits(limited=True, guest=True)
    assert launch() == (guest, []) and Hosted([HOST], "s" * 32).limits == guest
    assert launch(INDEX_FRIEND="1") == (Limits(limited=True), [])
    assert launch(HTTPS_PROXY="http://127.0.0.1:1") == (guest, [])
    assert launch(INDEX_OWNER="1") == (Limits(), [])
    allowed, left = launch(
        INDEX_FRIEND="1", INDEX_GOOGLE_APPS=" docs, Calendar,photos,", INDEX_GOOGLE_CLIENT=json.dumps(CLIENT), INDEX_SHARED_PROVIDER=json.dumps(SHARED_JSON)
    )
    assert left == [] and allowed.limited and allowed.google_apps == ("docs", "calendar") and allowed.google_client == CLIENT
    assert (allowed.provider.key, allowed.provider.requests_per_day, allowed.provider.first_model) == (KEY, 200, "gemini-a")
    assert "ignored 'photos'" in caplog.text


# Guests, from an open link


def guest(start, **change):
    return start(limited=True, guest=True, provider=provider(**change))


ROUTINE = {"name": "Tidy", "task": "Tidy up", "schedule": {"every_minutes": 5}, "timezone": "UTC"}


def test_a_guest_can_only_chat(start, gemini, google, monkeypatch):
    client = friend(start)  # all of it is there from a time as a friend
    ada, bob = make_agent(client), make_agent(client, "Bob")
    routine = client.post("/api/routines", json={**ROUTINE, "agent_id": ada}).json()["id"]
    with connect() as db:
        db.execute("INSERT INTO apps (id, name, transport, url, auth) VALUES ('n', 'Notion', 'http', 'https://mcp.notion.com/mcp', 'none')")
        db.execute("UPDATE agents SET apps = '[\"n\"]' WHERE id = ?", (ada,))
        db.execute("UPDATE routines SET next_run_at = '2020-01-01T00:00:00Z'")
    client = guest(start)
    settings = client.get("/api/settings").json()
    assert settings["guest"] is settings["providers_locked"] is settings["execution_locked"] is True and settings["execution"] == "never"

    body = json.loads(talk(client, ada) and gemini.seen[-1].content)
    offered = {t["function"]["name"] for t in body["tools"]}
    assert offered == {"remember", "forget", "save_skill"} | ({"read_skill"} & offered)
    assert "create_routine" not in str(body) and "message_agent" not in str(body) and "connect_app" not in str(body)

    refused = "aren't available for guests"
    for url in ("https://mcp.notion.com/mcp", "https://mcp.example.com/mcp", google.url):
        res = client.post("/api/apps", json={"name": "X", "transport": "http", "url": url, "auth": "oauth", "browser": BROWSER})
        assert res.status_code == 400 and refused in res.json()["detail"]
    assert refused in client.post("/api/apps", json=STDIO).json()["detail"]
    assert refused in client.post("/api/apps/n/connect", json={"browser": BROWSER}).json()["detail"]
    assert client.post("/api/google", json={"browser": BROWSER}).status_code == 400 and connect_app.available() == {}
    assert client.post("/api/providers", json=MINE_TOO).json()["detail"] == shared_module.GUESTS_ONLY_SHARED

    for method, path, sent in (("post", "", {**ROUTINE, "agent_id": bob}), ("put", f"/{routine}", {**ROUTINE, "agent_id": ada}),
                               ("patch", f"/{routine}", {"paused": False}), ("post", f"/{routine}/test", {})):
        res = client.request(method, f"/api/routines{path}", json=sent)
        assert res.status_code == 400 and refused in res.json()["detail"]
    client.app.state.scheduler.tick()
    old, = client.get("/api/routines").json()
    assert old["runs"] == [] and client.delete(f"/api/routines/{routine}").status_code == 200  # it can go
    assert client.delete("/api/apps/n").status_code == 200


def test_a_guest_gets_less_per_day_however_much_friends_get(launch, start, gemini):
    large = {**SHARED_JSON, "requests_per_day": 1000}
    given = launch(INDEX_SHARED_PROVIDER=json.dumps(large))[0].provider
    assert {name: getattr(given, name) for name in shared_module.GUEST} == shared_module.GUEST and given.key == KEY
    assert launch(INDEX_FRIEND="1", INDEX_SHARED_PROVIDER=json.dumps(large))[0].provider.requests_per_day == 1000
    assert launch(INDEX_SHARED_PROVIDER=json.dumps({**SHARED_JSON, "requests_per_day": 5}))[0].provider.requests_per_day == 5
    client = start(limited=True, guest=True, provider=given)
    assert client.get("/api/providers").json()[0]["usage"]["limit"] == 40
    spend(40)
    assert "today's 40 requests" in talk(client)["message"] and "provider of your own" not in talk(client)["message"] and not gemini.seen


def test_there_is_no_guest_without_limits():
    with pytest.raises(ValueError, match="guest"):
        Limits(guest=True)


def test_a_friend_is_called_by_the_name_that_the_owner_gave(launch, start):
    def name(text, **env):
        given, left = launch(INDEX_NAME=text, **env)
        assert left == []
        return given.user_name

    assert name("  Zoë Müller ") == "Zoë Müller" and name("") == name(" \n") == "" and name("Ann", INDEX_OWNER="1") == ""
    assert name("a\nb\x1b[31m\u202ec\udcff") == "a b [31m c" and name("x" * 59 + " yz") == "x" * 59 and len(name("x" * 500)) == 60
    client = start(limited=True, user_name="<b>Ann</b>")
    assert client.get("/api/settings").json()["name"] == "<b>Ann</b>"  # just text, which the page shows as it is
    client.patch("/api/settings", json={"name": "Annie"})
    assert start(limited=True, user_name="Ann").get("/api/settings").json()["name"] == "Annie"
    assert start(folder="other").get("/api/settings").json()["name"] == getpass.getuser()
    assert start(folder="new", limited=True, guest=True).get("/api/settings").json()["name"] == "Guest"  # not the server's user


def wrong(**change):
    return {"INDEX_SHARED_PROVIDER": json.dumps({**SHARED_JSON, **change})}


@pytest.mark.parametrize("env", [
    {"INDEX_OWNER": "true"}, {"INDEX_OWNER": "0"}, {"INDEX_FRIEND": "yes"}, {"INDEX_OWNER": "1", "INDEX_FRIEND": "1"},
    {"INDEX_GOOGLE_CLIENT": MINE.secret}, {"INDEX_GOOGLE_CLIENT": json.dumps([MINE.secret])}, {"INDEX_GOOGLE_CLIENT": json.dumps({"client_secret": MINE.secret})},
    {"INDEX_GOOGLE_CLIENT": json.dumps({"client_id": "", "client_secret": MINE.secret})}, {"INDEX_GOOGLE_CLIENT": json.dumps({"web": CLIENT})},
    {"INDEX_SHARED_PROVIDER": KEY}, {"INDEX_SHARED_PROVIDER": json.dumps({KEY: KEY})}, {**wrong(), "INDEX_OWNER": "1"},
    wrong(preset="Anthropic"), wrong(preset=KEY), wrong(models=[]), wrong(default_model="other"), wrong(requests_per_day=0), wrong(requests_per_day="many"),
    wrong(base_url="https://x.test"), wrong(output_tokens_per_day=100), wrong(key=f"{KEY} \u2022"),
    {"INDEX_SHARED_PROVIDER": json.dumps({"name": "X", "base_url": "http://x.test", "key": KEY, "models": ["a"]})},
])
def test_a_wrong_value_stops_the_start_without_showing_it(launch, env):
    with pytest.raises(SystemExit) as e:
        launch(**env)
    assert next(iter(env)) in str(e.value) and MINE.secret not in str(e.value) and KEY not in str(e.value)
