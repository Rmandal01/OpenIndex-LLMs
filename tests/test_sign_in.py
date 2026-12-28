"""Signing in to an app when hosted, against a small app that needs it. The browser's part is done by hand."""

import logging
from urllib.parse import urlsplit

import httpx
import pytest
from fake_oauth import FakeApp
from fastapi.testclient import TestClient
from mcp_types import ToolAnnotations

from backend.api.app import Hosted, create_app
from backend.core import apps as apps_module
from backend.core import keys as keys_module
from backend.database.db import connect
from backend.limits import Limits

TOKEN = "t" * 32
BROWSER = "browser-0123456789-0123456789"
HOST = "index.example.com"


@pytest.fixture
def lamp():
    app = FakeApp()
    yield app
    app.stop()


@pytest.fixture
def start(tmp_path, monkeypatch, keys):
    """Starts a hosted Index. Called again, it is one that was restarted with the same data."""
    monkeypatch.setenv("INDEX_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(keys_module, "install", lambda *_: None)
    running = []

    def make():
        while running:
            running.pop().__exit__(None, None, None)
        client = TestClient(
            create_app(TOKEN, hosted=Hosted([HOST, "sandbox.example.com"], "s" * 32, Limits())), base_url="http://127.0.0.1",
            headers={"X-Index-Token": TOKEN},
        )
        running.append(client.__enter__())
        return client

    yield make
    while running:
        running.pop().__exit__(None, None, None)


def begin(client, lamp, browser=BROWSER):
    res = client.post("/api/apps", json={"name": "Lamps", "transport": "http", "url": lamp.url, "auth": "oauth", "browser": browser})
    assert res.status_code == 200, res.text
    return res.json()["sign_in"]


def finish(client, address, browser=BROWSER, path=None):
    parts = urlsplit(address)
    return client.post("/api/apps/sign-in/callback", json={"browser": browser, "path": path or parts.path, "query": parts.query})


def state(client, sign_in):
    return client.get(f"/api/apps/sign-in/{sign_in['id']}").json()


def connected(client, lamp):
    sign_in = begin(client, lamp)
    assert finish(client, lamp.agree(sign_in["url"])).json() == {"state": "connected", "error": None}
    return client.get("/api/apps").json()[0]


def call(client, app_id):
    return client.portal.call(client.app.state.scheduler.runs.apps.call, app_id, "lamps", {})


def test_signing_in_connects_the_app_and_only_then_saves_it(start, lamp, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    client = start()
    sign_in = begin(client, lamp)
    assert set(sign_in) == {"id", "url"} and sign_in["url"].startswith("https://sign-in.example.com/authorize?")
    assert lamp.registered[0]["redirect_uris"][0].startswith(f"https://{HOST}/oauth/")
    assert client.get("/api/apps").json() == [] and state(client, sign_in) == {"state": "waiting", "error": None}

    back = lamp.agree(sign_in["url"])
    assert finish(client, back).json() == {"state": "connected", "error": None} == state(client, sign_in)
    app, = client.get("/api/apps").json()
    assert (app["name"], app["state"], [t["name"] for t in app["tools"]]) == ("Lamps", "connected", ["lamps"])
    assert call(client, app["id"]) == ("37 lamps", False)

    assert finish(client, back).json()["state"] == "connected" and lamp.asked == ["authorization_code"]  # not exchanged again
    secret = [*lamp.access, *lamp.refresh, urlsplit(back).query.split("&")[0].removeprefix("code="), sign_in["url"].split("state=")[1]]
    kept = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    for text in secret:
        assert text not in caplog.text and text.encode() not in kept


def test_a_sign_in_survives_a_restart_and_is_renewed_without_the_user(start, lamp):
    lamp.lifetime = 1  # so it has always run out
    app = connected(start(), lamp)
    client = start()
    lamp.access.clear()
    assert call(client, app["id"]) == ("37 lamps", False)
    assert "refresh_token" in lamp.asked and lamp.asked.count("authorization_code") == 1 and len(lamp.registered) == 1


@pytest.mark.parametrize("restart", [False, True])
def test_an_ended_sign_in_only_gives_an_error_until_the_user_starts_a_new_one(start, lamp, restart):
    client = start()
    app = connected(client, lamp)
    if restart:
        client = start()
    lamp.access.clear()
    lamp.refresh.clear()
    assert call(client, app["id"]) == ("Sign in to Lamps again, under Apps.", True)
    runs = client.app.state.scheduler.runs
    _, _, missing = client.portal.call(runs.apps.tools_for, [app["id"]])
    assert missing == [("Lamps", "Sign in to Lamps again, under Apps.", app["id"])] and runs.apps.sign_in_helps(app["id"], missing[0][1]) and not [s for s in runs.apps.sign_ins.values() if s.state == "waiting"]
    shown = client.get("/api/apps").json()[0]
    assert shown["error"] == "Sign in to Lamps again, under Apps." and shown["sign_in_needed"] is True

    sign_in = client.post(f"/api/apps/{app['id']}/connect", json={"browser": BROWSER}).json()["sign_in"]
    assert finish(client, lamp.agree(sign_in["url"], error="access_denied", code=None)).json()["state"] == "cancelled"
    assert len(client.get("/api/apps").json()) == 1  # a declined sign-in doesn't remove it
    sign_in = client.post(f"/api/apps/{app['id']}/connect", json={"browser": BROWSER}).json()["sign_in"]
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "connected"
    assert call(client, app["id"]) == ("37 lamps", False)
    assert client.post(f"/api/apps/{app['id']}/connect", json={}).json()["state"] == "connected"  # nothing to sign in to


def test_an_answer_to_no_waiting_sign_in_changes_nothing(start, lamp):
    client = start()
    sign_in = begin(client, lamp)
    interrupted = {"detail": "The sign-in was interrupted. Try again."}
    back = lamp.agree(sign_in["url"])
    for address, browser in (
        (lamp.agree(sign_in["url"], state="unknown"), BROWSER), (lamp.agree(sign_in["url"], state=None), BROWSER),
        (back, "another-browser-0123456789"), (back, ""),
    ):
        res = finish(client, address, browser)
        assert res.status_code == 404 and res.json() == interrupted
    for path in ("/oauth/x/callback", "/api/apps", f"/oauth/{'a' * 32}/callback/../x"):
        assert finish(client, back, path=path).status_code == 422
    assert client.get("/api/apps/sign-in/unknown").json() == interrupted
    assert state(client, sign_in)["state"] == "waiting" and not lamp.asked
    assert finish(client, back).json()["state"] == "connected"


@pytest.mark.parametrize("change", [{"iss": "https://evil.example.com"}, {"iss": None}, {"code": None}, {"code": "made-up"}])
def test_a_wrong_answer_ends_the_sign_in(start, lamp, change):
    client = start()
    sign_in = begin(client, lamp)
    res = finish(client, lamp.agree(sign_in["url"], **change)).json()
    assert res["state"] == "failed" and res["error"] and "<" not in res["error"]
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "failed"  # a state is used only once
    assert client.get("/api/apps").json() == []


def test_the_path_of_another_sign_in_server_is_refused(start, lamp):
    client = start()
    sign_in = begin(client, lamp)
    assert finish(client, lamp.agree(sign_in["url"]), path=f"/oauth/{'a' * 32}/callback").json()["state"] == "failed"
    assert not lamp.asked


def test_declining_shows_nothing_of_what_the_app_wrote(start, lamp):
    client = start()
    sign_in = begin(client, lamp)
    evil = "<script>alert(1)</script>"
    res = finish(client, lamp.agree(sign_in["url"], code=None, error="access_denied", error_description=evil))
    assert res.json() == {"state": "cancelled", "error": None}
    sign_in = begin(client, lamp)
    res = finish(client, lamp.agree(sign_in["url"], code=None, error=evil, error_description=evil))
    assert res.json()["state"] == "failed" and "script" not in res.text
    assert client.get("/api/apps").json() == []


def test_cancelling_and_taking_too_long(start, lamp, monkeypatch):
    client = start()
    sign_in = begin(client, lamp)
    assert client.delete(f"/api/apps/sign-in/{sign_in['id']}").status_code == 200
    assert finish(client, lamp.agree(sign_in["url"])).json() == {"state": "cancelled", "error": None}
    assert client.delete("/api/apps/sign-in/unknown").status_code == 200

    sign_in = begin(client, lamp)
    now = apps_module.time.monotonic()
    monkeypatch.setattr(apps_module.time, "monotonic", lambda: now + 601)
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "failed"
    assert "10 minutes" in state(client, sign_in)["error"] and not lamp.asked and client.get("/api/apps").json() == []
    assert set(begin(client, lamp)) == {"id", "url"}  # so it kept no tokens
    monkeypatch.setattr(apps_module.time, "monotonic", lambda: now + 1000)
    begin(client, lamp)
    assert client.get(f"/api/apps/sign-in/{sign_in['id']}").status_code == 404


def test_index_is_busy_while_a_sign_in_waits(start, lamp, monkeypatch):
    client = start()
    busy = lambda: client.get("/api/idle").json()["busy"]  # noqa: E731
    assert not busy()
    sign_in = begin(client, lamp)
    assert busy()
    client.delete(f"/api/apps/sign-in/{sign_in['id']}")
    assert not busy()
    sign_in = begin(client, lamp)
    now = apps_module.time.monotonic()
    monkeypatch.setattr(apps_module.time, "monotonic", lambda: now + 595)
    assert busy()
    monkeypatch.setattr(apps_module.time, "monotonic", lambda: now + 601)  # nobody came back, or asked how it went
    assert not busy()
    begin(client, lamp)
    assert busy()
    assert finish(client, lamp.agree(begin(client, lamp)["url"])).json()["state"] == "connected"


def test_coming_back_just_in_time_connects(start, lamp, monkeypatch):
    client = start()
    sign_in = begin(client, lamp)
    now = apps_module.time.monotonic()
    monkeypatch.setattr(apps_module.time, "monotonic", lambda: now + 595)
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "connected"
    monkeypatch.setattr(apps_module.time, "monotonic", lambda: now + 700)
    assert state(client, sign_in)["state"] == "connected"


def test_a_tool_that_needs_more_rights_asks_for_them_at_the_next_sign_in(start, lamp):
    client = start()
    app = connected(client, lamp)
    lamp.wants_more = True
    assert call(client, app["id"]) == ("Sign in to Lamps again, under Apps.", True)
    lamp.wants_more = False
    assert call(client, app["id"]) == ("37 lamps", False)  # the app stayed open for its other tools
    sign_in = client.post(f"/api/apps/{app['id']}/connect", json={"browser": BROWSER}).json()["sign_in"]
    assert "lamps%3Aread" in sign_in["url"]
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "connected"


def test_after_a_restart_a_waiting_sign_in_is_interrupted(start, lamp):
    sign_in = begin(start(), lamp)
    client = start()
    assert finish(client, lamp.agree(sign_in["url"])).status_code == 404 and not lamp.asked


@pytest.mark.parametrize("url", ["javascript:alert(1)//", "http://sign-in.example.com/authorize", "http://127.0.0.1:1/authorize", "data:text/html,x"])
def test_an_unsafe_sign_in_page_is_never_given_to_the_browser(start, lamp, url):
    lamp.authorize_url = url
    client = start()
    res = client.post("/api/apps", json={"name": "Lamps", "transport": "http", "url": lamp.url, "auth": "oauth", "browser": BROWSER})
    assert res.status_code == 400 and "sign_in" not in res.json() and client.get("/api/apps").json() == []


@pytest.mark.parametrize("refusal, code", [
    (None, ""),
    ((400, {"error": "invalid_redirect_uri", "error_description": "<b>Sign in at evil.example.com</b>"}), " (invalid_redirect_uri)"),
    ((403, {"error": "access_denied", "error_description": "<b>no</b>"}), " (access_denied)"),
    ((400, {"error": "<script>alert(1)</script>"}), ""),
    ((403, {}), ""),
])
def test_an_app_that_refuses_to_register_index_is_named(start, lamp, refusal, code):
    lamp.closed, lamp.refusal = refusal is None, refusal
    client = start()
    res = client.post("/api/apps", json={"name": "Lamps", "transport": "http", "url": lamp.url, "auth": "oauth", "browser": BROWSER})
    assert res.status_code == 400 and client.get("/api/apps").json() == []
    assert res.json()["detail"] == f"Lamps refused to register Index{code}. It may only accept programs or addresses that it has approved."


@pytest.mark.parametrize("browser", [{}, {"browser": BROWSER}])
def test_a_wrong_token_is_not_an_ended_sign_in(start, lamp, browser):
    client = start()
    body = {"name": "Lamps", "transport": "http", "url": lamp.url, "auth": "token", **browser}
    res = client.post("/api/apps", json={**body, "token": "wrong"})
    assert res.status_code == 400 and res.json()["detail"] == "Couldn't connect to Lamps: The MCP server rejected the access token"
    lamp.access.add("good")
    app = client.post("/api/apps", json={**body, "token": "good"}).json()
    assert app["state"] == "connected" and call(client, app["id"]) == ("37 lamps", False)
    lamp.access.clear()
    assert call(client, app["id"]) == ("The tool failed: The MCP server rejected the access token", True)
    res = client.post(f"/api/apps/{app['id']}/connect", json=browser)
    assert res.status_code == 400 and "rejected the access token" in res.json()["detail"]
    assert not lamp.registered and not client.app.state.scheduler.runs.apps.sign_ins


def test_a_browser_value_is_needed(start, lamp):
    res = start().post("/api/apps", json={"name": "Lamps", "transport": "http", "url": lamp.url, "auth": "oauth"})
    assert res.status_code == 400 and "Reload the page" in res.json()["detail"]


def test_removing_an_app_removes_its_sign_in(start, lamp):
    client = start()
    app = connected(client, lamp)
    refresh, = lamp.refresh
    client.delete(f"/api/apps/{app['id']}")
    assert refresh in lamp.revoked
    assert set(begin(client, lamp)) == {"id", "url"}  # the old tokens are still good, but Index has none
    with connect() as db:
        assert not db.execute("SELECT 1 FROM apps").fetchone()


def test_a_local_index_still_signs_in_through_its_own_browser(client, lamp, monkeypatch):
    lamp.authorize_url = f"{lamp.origin}/authorize"  # its sign-in page agrees at once
    opened = []

    def browser(url):
        opened.append(httpx.get(url, follow_redirects=True).text)

    monkeypatch.setattr("webbrowser.open", browser)
    with client:
        res = client.post("/api/apps", json={"name": "Lamps", "transport": "http", "url": lamp.url, "auth": "oauth"})
        assert res.status_code == 200 and res.json()["state"] == "connected" and len(opened) == 1
        assert lamp.registered[0]["redirect_uris"][0].startswith("http://127.0.0.1:")
        assert client.post(f"/api/apps/{res.json()['id']}/connect", json={}).json()["state"] == "connected" and len(opened) == 1
        client.delete(f"/api/apps/{res.json()['id']}")
        assert lamp.revoked


CHECK = ". The change may have been made, so check before you try again."


@pytest.mark.parametrize("lost", ["500", "cut", "nonsense", "slow"])
def test_a_change_whose_answer_is_lost_may_have_been_made(start, lamp, monkeypatch, lost):
    client = start()
    app = connected(client, lamp)["id"]
    apps = client.app.state.scheduler.runs.apps
    monkeypatch.setattr(apps_module, "CALL_TIMEOUT", 1 if lost == "slow" else 60)
    lamp.loses_answer = lost
    text, failed = call(client, app)
    assert failed and text.endswith(CHECK) and lamp.carried_out == 1  # and it isn't sent again
    lamp.loses_answer = None
    assert call(client, app) == ("37 lamps", False)
    apps.live[app].tools[0].annotations = ToolAnnotations(read_only_hint=True)
    lamp.loses_answer = lost
    text, failed = call(client, app)
    assert failed and "may have been made" not in text


def test_an_error_that_the_app_reports_stays_as_it_is(start, lamp):
    client = start()
    app = connected(client, lamp)["id"]
    apps = client.app.state.scheduler.runs.apps
    assert client.portal.call(apps.call, app, "gone", {}) == ("Unknown tool: gone", True)
