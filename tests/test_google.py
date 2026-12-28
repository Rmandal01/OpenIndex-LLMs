"""Google's apps, against a small server that behaves like Google's: it opens without a sign-in, and can't register Index."""

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fake_oauth import FakeApp, GoogleClient
from mcp import Client, MCPError
from mcp.server import MCPServer
from mcp_types import MISSING_REQUIRED_CLIENT_CAPABILITY, CallToolResult, TextContent, ToolAnnotations
from test_backend import FakeProvider, drive, new_chat
from test_sign_in import BROWSER, HOST, call, finish, start  # noqa: F401 - a fixture

from backend.core import apps as apps_module
from backend.core import connect_app, review
from backend.core.apps import Apps, Connection
from backend.database.db import connect
from backend.providers.base import ToolCall

MINE = GoogleClient()
REFUSED = "Google refused the client ID or secret. Under Apps, choose “Replace the client ID and secret”."
CLIENT = {"client_id": MINE.id, "client_secret": MINE.secret}
SCOPES = ["https://www.googleapis.com/auth/lamps.readonly", "https://www.googleapis.com/auth/lamps.events"]


@pytest.fixture
def lamp(monkeypatch):
    app = FakeApp(google=GoogleClient())
    app.closed = True
    monkeypatch.setattr(apps_module, "GOOGLE", app.origin)
    scopes = {app.url: SCOPES}
    monkeypatch.setattr(apps_module, "GOOGLE_SCOPES", scopes)
    monkeypatch.setattr("backend.api.app.GOOGLE_SCOPES", scopes)
    yield app
    app.stop()


@pytest.fixture
def desk(lamp):
    """Another of Google's apps, with the same sign-in server."""
    app = FakeApp(google=lamp.google, shares=lamp)
    apps_module.GOOGLE_SCOPES[app.url] = SCOPES[:1]
    yield app
    app.stop()


def add(client, app, name="Lamps"):
    return client.post("/api/apps", json={"name": name, "transport": "http", "url": app.url, "auth": "oauth", "browser": BROWSER})


def connected(client, lamp, app=None, name="Lamps"):
    """Adds the app, and signs in if there is no sign-in yet."""
    if sign_in := add(client, app or lamp, name).json().get("sign_in"):
        assert finish(client, lamp.agree(sign_in["url"])).json() == {"state": "connected", "error": None}
    return client.get("/api/apps").json()[-1]


def again(client, app):
    return client.post(f"/api/apps/{app['id']}/connect", json={"browser": BROWSER}).json()["sign_in"]


def ready(start):  # noqa: F811
    client = start()
    assert client.put("/api/google-client", json=CLIENT).status_code == 200
    return client


def test_the_real_addresses():
    assert set(apps_module.GOOGLE_SCOPES) == {
        f"https://{app}mcp.googleapis.com/mcp/v1self" for app in ("calendar", "docs", "sheets", "drive", "gmail", "slides")
    }
    for scopes in apps_module.GOOGLE_SCOPES.values():
        assert scopes and all(s.startswith("https://www.googleapis.com/auth/") for s in scopes)
    # An address that users have entered at Google must never change
    assert apps_module.Apps(HOST).google_redirect_uri() == f"https://{HOST}/oauth/89a8000a68d759c68bfaeab5056d6734/callback"


def test_the_client_is_saved_and_its_secret_never_shown(start, keys, tmp_path):  # noqa: F811
    client = start()
    redirect = client.get("/api/google-client").json()["redirect_uri"]
    assert client.get("/api/google-client").json() == {"client_id": "", "redirect_uri": redirect} and redirect.startswith(f"https://{HOST}/oauth/")
    for wrong in ({}, {**CLIENT, "client_secret": "  "}, {**CLIENT, "client_id": ""}, {**CLIENT, "client_id": "123"}, {"client_secret": MINE.secret}):
        res = client.put("/api/google-client", json=wrong)
        assert res.status_code == 400 and isinstance(res.json()["detail"], str) and MINE.secret not in res.text
    res = client.put("/api/google-client", json={**CLIENT, "client_secret": MINE.secret * 100})
    assert res.status_code == 422 and MINE.secret not in res.text
    assert client.get("/api/google-client").json()["client_id"] == ""
    res = client.put("/api/google-client", json={"client_id": f" {MINE.id}\n", "client_secret": f" {MINE.secret} "})
    assert res.json() == client.get("/api/google-client").json() == {
        "client_id": MINE.id, "redirect_uri": redirect, "google": {"signed_in": False, "missing": []}}
    assert apps_module.google_client() == CLIENT and "google-client" in keys
    assert MINE.secret.encode() not in b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


def test_a_local_index_has_no_address_to_enter(client):
    assert client.get("/api/google-client").json() == {"client_id": "", "redirect_uri": None}


def test_without_a_client_nothing_is_added(start, lamp):  # noqa: F811
    client = start()
    res = add(client, lamp)
    assert res.status_code == 400 and res.json()["detail"] == "Enter your Google client ID and secret first."
    assert client.get("/api/apps").json() == []


def test_signing_in_comes_first_and_asks_for_what_index_needs(start, lamp, tmp_path, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    client = ready(start)
    res = add(client, lamp)
    assert client.get("/api/apps").json() == [] and MINE.secret not in res.text  # though its tools could be listed already
    asked = {k: v[0] for k, v in parse_qs(urlsplit(res.json()["sign_in"]["url"]).query).items()}
    assert asked["client_id"] == MINE.id and asked["scope"].split() == SCOPES and asked["code_challenge_method"] == "S256"
    assert (asked["access_type"], asked["prompt"]) == ("offline", "consent")
    assert asked["redirect_uri"] == client.get("/api/google-client").json()["redirect_uri"]
    assert finish(client, lamp.agree(res.json()["sign_in"]["url"])).json()["state"] == "connected"
    app, = client.get("/api/apps").json()
    assert call(client, app["id"]) == ("37 lamps", False) and not lamp.registered
    hidden = [MINE.secret, *lamp.access, *lamp.refresh, *(f["code"] for f in lamp.token_forms if "code" in f)]
    answers = [client.get(f"/api/{p}").content for p in ("apps", "google-client", "backup")]
    kept = [p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()]
    assert {"index.sqlite", "oauth.sqlite3"} <= {p.name for p in tmp_path.rglob("*")} and len(answers[2]) > 1000
    for text in hidden:
        assert text not in caplog.text and not any(text.encode() in x for x in [*answers, *kept])


def test_no_other_address_gets_the_client(start, lamp):  # noqa: F811
    client = ready(start)
    del apps_module.GOOGLE_SCOPES[lamp.url]  # nearly the same isn't enough
    apps_module.GOOGLE_SCOPES[lamp.url + "/"] = apps_module.GOOGLE_SCOPES[lamp.url + "/v1"] = SCOPES
    other = FakeApp()
    try:
        url = add(client, other).json()["sign_in"]["url"]
        assert "client_id=client-1" in url and "access_type" not in url and "scope=" not in url
        assert finish(client, other.agree(url)).json()["state"] == "connected"
        assert not any("client_secret" in form for form in other.token_forms)
    finally:
        other.stop()
    for url in (lamp.url, lamp.origin, lamp.origin + "/mcp/", "https://accounts.google.com/x"):
        for account in (None, "a"):
            context = apps_module.AuthContext(server_url=url, user_id="local", account=account)
            assert (client.portal.call(apps_module._server_settings, context) is None) == (url != lamp.origin + "/mcp/")


def test_it_is_renewed_after_a_restart_without_the_user(start, lamp):  # noqa: F811
    lamp.lifetime = 1
    app = connected(ready(start), lamp)
    client = start()
    lamp.access.clear()
    assert call(client, app["id"]) == ("37 lamps", False) and lamp.asked.count("authorization_code") == 1
    assert lamp.token_forms[-1]["client_secret"] == MINE.secret


@pytest.mark.parametrize("leads_to", [None, {"resource": "elsewhere", "authorization_servers": ["https://evil.example.com"]}])
@pytest.mark.parametrize("restart", [False, True])
def test_signing_in_again_after_it_ended(start, lamp, leads_to, restart):  # noqa: F811
    lamp.metadata_for_call = leads_to
    client = ready(start)
    app = connected(client, lamp)
    lamp.access.clear()
    lamp.refresh.clear()
    if restart:
        client = start()
    assert call(client, app["id"]) == ("Sign in to Google again, under Apps.", True)
    assert client.get("/api/apps").json()[0]["state"] == "error"
    assert finish(client, lamp.agree(again(client, app)["url"])).json()["state"] == "connected"
    assert call(client, app["id"]) == ("37 lamps", False)


NEW = GoogleClient("456-def.apps.googleusercontent.com", "another-secret")


def test_another_client_ends_the_sign_ins_of_the_old_one(start, lamp, desk):  # noqa: F811
    client = ready(start)
    first, second = connected(client, lamp), connected(client, lamp, desk, "Desk")
    third = add(client, desk, "Third").json()
    assert third["state"] == "connected"
    client.delete(f"/api/apps/{second['id']}")
    assert not lamp.revoked and call(client, third["id"]) == ("37 lamps", False)  # so that sign-in stays

    saved = []
    apps = client.app.state.scheduler.runs.apps
    lamp.on_revoke = lambda: saved.append(apps_module.google_client()["client_id"])
    assert client.put("/api/google-client", json={"client_id": NEW.id, "client_secret": NEW.secret}).json()["client_id"] == NEW.id
    assert saved == [MINE.id] and len(lamp.revoked) == 1 and not apps.live
    lamp.google = NEW
    assert call(client, first["id"]) == ("Sign in to Google again, under Apps.", True)
    sign_in = again(client, first)
    assert "client_id=456-def" in sign_in["url"]
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "connected"


def test_another_client_cancels_waiting_sign_ins(start, lamp):  # noqa: F811
    client = ready(start)
    sign_in = add(client, lamp).json()["sign_in"]
    client.put("/api/google-client", json={"client_id": NEW.id, "client_secret": NEW.secret})
    assert client.get(f"/api/apps/sign-in/{sign_in['id']}").json()["state"] == "cancelled"
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "cancelled" and not lamp.asked


def test_only_another_secret_keeps_the_sign_ins(start, lamp):  # noqa: F811
    client = ready(start)
    app = connected(client, lamp)
    lamp.google = GoogleClient(MINE.id, "another-secret")
    client.put("/api/google-client", json={"client_id": MINE.id, "client_secret": "another-secret"})
    lamp.access.clear()
    assert call(client, app["id"]) == ("37 lamps", False) and not lamp.revoked
    assert lamp.token_forms[-1]["client_secret"] == "another-secret" and lamp.asked.count("authorization_code") == 1


def test_a_secret_that_stops_working_can_be_replaced_at_once(start, lamp):  # noqa: F811
    client = ready(start)
    app = connected(client, lamp)
    lamp.google = GoogleClient(MINE.id, "another-secret")
    lamp.access.clear()
    text, failed = call(client, app["id"])
    assert failed and REFUSED in text and MINE.secret not in text
    res = client.post(f"/api/apps/{app['id']}/connect", json={"browser": BROWSER})
    assert res.status_code in (200, 400) and MINE.secret not in res.text
    client.put("/api/google-client", json={"client_id": MINE.id, "client_secret": "another-secret"})
    assert client.post(f"/api/apps/{app['id']}/connect", json={"browser": BROWSER}).json()["state"] == "connected"
    assert call(client, app["id"]) == ("37 lamps", False) and lamp.asked.count("authorization_code") == 1


def test_a_credential_store_that_fails_is_never_taken_for_no_client(start, lamp, monkeypatch):  # noqa: F811
    client = ready(start)
    app = connected(client, lamp)

    def locked(*_):
        raise apps_module.KeyringError("locked")

    monkeypatch.setattr(apps_module, "google_client", locked)
    text, failed = call(client, app["id"])
    assert failed and "KeyringError" in text and not lamp.registered
    res = client.put("/api/google-client", json={"client_id": NEW.id, "client_secret": NEW.secret})
    assert res.status_code == 500 and NEW.secret not in res.text and not lamp.revoked


@pytest.mark.parametrize("auth", ["none", "token"])
def test_the_sign_in_cannot_be_left_out(start, lamp, auth):  # noqa: F811
    client = ready(start)
    res = client.post("/api/apps", json={"name": "Lamps", "transport": "http", "url": lamp.url, "auth": auth, "browser": BROWSER})
    assert "sign_in" in res.json()
    assert finish(client, lamp.agree(res.json()["sign_in"]["url"])).json()["state"] == "connected"
    assert client.get("/api/apps").json()[0]["auth"] == "oauth"


def test_an_app_without_a_sign_in_never_opens(start, lamp):  # noqa: F811
    client = ready(start)
    app = connected(client, lamp)
    apps = client.app.state.scheduler.runs.apps
    client.portal.call(apps.disconnect_google)
    tools, _, missing = client.portal.call(apps.tools_for, [app["id"]])
    assert not tools and missing == [("Lamps", "Sign in to Google again, under Apps.", app["id"])] and apps.sign_in_helps(app["id"], missing[0][1])
    assert "url" in again(client, app)


def test_a_wrong_secret_is_reported_without_showing_it(start, lamp):  # noqa: F811
    client = start()
    client.put("/api/google-client", json={**CLIENT, "client_secret": "wrong-secret"})
    res = finish(client, lamp.agree(add(client, lamp).json()["sign_in"]["url"]))
    assert res.json()["state"] == "failed" and REFUSED in res.json()["error"] and "wrong-secret" not in res.text
    assert client.get("/api/apps").json() == []
    client.put("/api/google-client", json=CLIENT)
    connected(client, lamp)


def test_removing_one_app_keeps_the_others(start, lamp, desk):  # noqa: F811
    client = ready(start)
    first, second = connected(client, lamp), connected(client, lamp, desk, "Desk")
    client.delete(f"/api/apps/{first['id']}")
    assert not lamp.revoked and call(client, second["id"]) == ("37 lamps", False)
    first = add(client, lamp).json()
    assert first["state"] == "connected"  # the sign-in is still there
    client.delete(f"/api/apps/{first['id']}")
    assert client.delete(f"/api/apps/{second['id']}").json() == {"access_left": False} and len(lamp.revoked) == 1
    assert "sign_in" in add(client, lamp).json()


def test_removing_the_last_two_at_once_ends_the_sign_in(start, lamp, desk):  # noqa: F811
    client = ready(start)
    apps = [connected(client, lamp), connected(client, lamp, desk, "Desk")]

    with ThreadPoolExecutor() as pool:
        answers = list(pool.map(lambda a: client.delete(f"/api/apps/{a['id']}").json(), apps))
    assert answers == [{"access_left": False}] * 2
    assert len(lamp.revoked) == 1 and not lamp.refresh and not google(client)["signed_in"]


def test_removing_the_last_app_during_a_new_sign_in(start, lamp, desk):  # noqa: F811
    client = ready(start)
    first = connected(client, lamp)
    sign_in = client.post("/api/google", json={"browser": BROWSER}).json()["sign_in"]
    client.delete(f"/api/apps/{first['id']}")
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "failed"  # none of the real apps is in this test
    assert finish(client, lamp.agree(add(client, desk, "Desk").json()["sign_in"]["url"])).json()["state"] == "connected"


def test_an_app_that_was_not_saved_keeps_the_others_too(start, lamp, desk, monkeypatch):  # noqa: F811
    client = ready(start)
    first = connected(client, lamp)

    async def fails(_):
        raise apps_module.AppError("It can't be opened")

    with monkeypatch.context() as m:
        m.setattr(client.app.state.scheduler.runs.apps, "add", fails)
        assert add(client, desk, "Desk").status_code == 400
    assert not lamp.revoked and call(client, first["id"]) == ("37 lamps", False)


# One sign-in for all of them


@pytest.fixture
def both(lamp, desk, monkeypatch):
    """Lamps and Desk are the apps of the list."""
    monkeypatch.setattr(connect_app, "APPS", {"Lamps": lamp.url, "Desk": desk.url})
    apps_module.GOOGLE_SCOPES[desk.url] = ["https://www.googleapis.com/auth/desk"]
    return lamp


ALL = [*SCOPES, "https://www.googleapis.com/auth/desk"]


def google(client):
    return client.get("/api/google-client").json()["google"]


def begin_google(client):
    res = client.post("/api/google", json={"browser": BROWSER})
    assert res.status_code == 200, res.text
    return res.json()["sign_in"]


def named(client):
    return {a["name"]: a["id"] for a in client.get("/api/apps").json()}


def test_one_sign_in_connects_all_and_each_server_gets_only_its_own_rights(start, both, desk):  # noqa: F811
    client = ready(start)
    sign_in = begin_google(client)
    asked = {k: v[0] for k, v in parse_qs(urlsplit(sign_in["url"]).query).items()}
    assert asked["scope"].split() == ALL and "resource" not in asked and (asked["access_type"], asked["prompt"]) == ("offline", "consent")
    assert finish(client, both.agree(sign_in["url"])).json() == {"state": "connected", "error": None}
    apps = named(client)
    assert set(apps) == {"Lamps", "Desk"} and google(client) == {"signed_in": True, "missing": []}
    assert call(client, apps["Lamps"]) == call(client, apps["Desk"]) == ("37 lamps", False)
    assert [both.rights[t] for t in both.used] == [SCOPES] and [both.rights[t] for t in desk.used] == [ALL[2:]]
    assert both.asked == ["authorization_code", "refresh_token", "refresh_token"] and not any("resource" in f for f in both.token_forms)
    client.post("/api/agents", json={"name": "Ada", "head": "dome", "body": "slight"})
    assert client.get("/api/agents").json()[0]["apps"] == []  # which agent may use them is another question


def test_calls_at_the_same_moment_renew_once(start, both):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    app = named(client)["Lamps"]
    call(client, app)
    both.access.clear()
    before = len(both.asked)

    async def many():
        apps = client.app.state.scheduler.runs.apps
        return await asyncio.gather(*(apps.call(app, "lamps", {}) for _ in range(8)))

    assert client.portal.call(many) == [("37 lamps", False)] * 8 and len(both.asked) == before + 1


def test_a_permission_that_was_left_out(start, both):  # noqa: F811
    client = ready(start)
    both.leaves_out = {ALL[2]}
    finish(client, both.agree(begin_google(client)["url"]))
    assert set(named(client)) == {"Lamps"} and google(client) == {"signed_in": True, "missing": ["Desk"]}
    assert call(client, named(client)["Lamps"]) == ("37 lamps", False)
    both.leaves_out = set()
    assert finish(client, both.agree(begin_google(client)["url"])).json()["state"] == "connected"
    assert set(named(client)) == {"Lamps", "Desk"} and google(client) == {"signed_in": True, "missing": []}
    both.leaves_out = {ALL[0], ALL[2]}  # so no app has all it needs
    client.delete("/api/google")
    res = finish(client, both.agree(begin_google(client)["url"])).json()
    assert res["state"] == "failed" and "no permission for any app" in res["error"] and named(client) == {}
    assert not both.refresh and google(client)["signed_in"] is False  # a sign-in that no app uses isn't kept


def test_an_app_that_the_user_asked_for_but_did_not_allow(start, both, desk):  # noqa: F811
    client = ready(start)
    both.leaves_out = {ALL[2]}
    res = finish(client, both.agree(add(client, desk, "Desk").json()["sign_in"]["url"])).json()
    assert res["state"] == "failed" and "didn't give Index all permissions for Desk" in res["error"]
    assert set(named(client)) == {"Lamps"} and call(client, named(client)["Lamps"]) == ("37 lamps", False) and not both.revoked


def test_a_renewal_that_names_no_rights_changes_nothing(start, both):  # noqa: F811
    client = ready(start)
    both.leaves_out = {ALL[2]}
    finish(client, both.agree(begin_google(client)["url"]))
    both.silent = True
    both.access.clear()
    assert call(client, named(client)["Lamps"]) == ("37 lamps", False) and google(client)["missing"] == ["Desk"]


@pytest.mark.parametrize("restart", [False, True])
def test_when_it_ended_one_sign_in_brings_all_back(start, both, restart):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    apps = named(client)
    client.patch(f"/api/apps/{apps['Desk']}", json={"always_allow": []})
    both.access.clear()
    both.refresh.clear()
    if restart:
        client = start()
    ended = ("Sign in to Google again, under Apps.", True)
    assert call(client, apps["Lamps"]) == call(client, apps["Desk"]) == ended and google(client)["signed_in"] is False
    assert finish(client, both.agree(again(client, {"id": apps["Desk"]})["url"])).json()["state"] == "connected"
    assert named(client) == apps and google(client)["signed_in"] is True
    assert call(client, apps["Lamps"]) == call(client, apps["Desk"]) == ("37 lamps", False)


def test_an_app_that_was_removed_does_not_come_back(start, both):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    client.delete(f"/api/apps/{named(client)['Desk']}")
    both.access.clear()
    both.refresh.clear()
    app = {"id": named(client)["Lamps"]}
    call(client, app["id"])
    finish(client, both.agree(again(client, app)["url"]))
    assert set(named(client)) == {"Lamps"}


def test_another_account_replaces_the_first_one(start, both):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    call(client, named(client)["Lamps"])
    both.user = "bob"
    sign_in = begin_google(client)
    assert not both.refresh and google(client)["signed_in"] is False  # the first one is ended before it could be forgotten
    assert finish(client, both.agree(sign_in["url"])).json()["state"] == "connected"
    for app in named(client).values():
        assert call(client, app) == ("37 lamps", False)
    assert both.belongs[both.used[-1]] == "bob" and {both.belongs[t] for t in both.refresh} == {"bob"}


def test_nothing_of_an_earlier_sign_in_is_used_after_a_new_one(start, both):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    app = named(client)["Lamps"]
    apps = client.app.state.scheduler.runs.apps
    call(client, app)
    first = client.portal.call(apps._google_auth, {"name": "Lamps", "url": both.url})
    # Only the sign-in is lost, not the app's token, which is still good: as if Index was stopped halfway
    client.portal.call(lambda: apps._auth(apps_module._google()).delete_tokens(revoke=False))
    both.user = "bob"
    finish(client, both.agree(begin_google(client)["url"]))
    assert call(client, app) == ("37 lamps", False) and both.belongs[both.used[-1]] == "bob"
    with pytest.raises(apps_module.AuthorizationRequiredError):
        client.portal.call(first.refresh)


def test_a_late_renewal_of_the_first_sign_in_is_not_used_later(start, both, monkeypatch):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    app = named(client)["Lamps"]
    apps = client.app.state.scheduler.runs.apps

    async def go():
        user = await apps._google_auth({"name": "Lamps", "url": both.url})
        both.access.clear()
        real, waiting, let_go = apps_module._google_grant, asyncio.Event(), asyncio.Event()

        async def slow(ctx):
            form = await real(ctx)
            waiting.set()
            await let_go.wait()
            return form

        monkeypatch.setattr(apps_module, "_google_grant", slow)
        late = asyncio.create_task(user.refresh())
        await waiting.wait()
        monkeypatch.setattr(apps_module, "_google_grant", real)
        await apps.disconnect_google()
        let_go.set()
        await asyncio.wait([late])
        assert late.exception()
        return await user.get_tokens()

    assert client.portal.call(go) is None and not both.access
    both.user = "bob"
    finish(client, both.agree(begin_google(client)["url"]))
    assert call(client, app) == ("37 lamps", False) and both.belongs[both.used[-1]] == "bob"


def test_disconnecting_removes_all_and_says_if_google_did_not_confirm(start, both, desk):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    client.post("/api/agents", json={"name": "Ada", "head": "dome", "body": "slight", "apps": list(named(client).values())})
    assert client.delete("/api/google").json() == {"access_left": False} and named(client) == {} and len(both.revoked) == 1
    assert client.get("/api/agents").json()[0]["apps"] == [] and google(client) == {"signed_in": False, "missing": []}
    assert client.delete("/api/google").json() == {"access_left": False}  # nothing was left
    finish(client, both.agree(begin_google(client)["url"]))
    both.stop()
    assert client.delete("/api/google").json() == {"access_left": True} and google(client)["signed_in"] is False


def test_separate_sign_ins_of_an_earlier_version_are_ended(start, both, desk, monkeypatch):  # noqa: F811
    client = ready(start)
    apps = client.app.state.scheduler.runs.apps
    now = apps_module._server_settings

    async def before(ctx):  # as it was until 099fd55
        s = await now(ctx)
        return apps_module.replace(s, resource=ctx.server_url, token_params={}, scopes=apps_module.GOOGLE_SCOPES[ctx.server_url])

    with monkeypatch.context() as m:
        m.setattr(apps_module, "_server_settings", before)
        apps._oauth_app = None
        for i, (app, user) in enumerate(((both, "ann"), (desk, "bob"))):  # even of two accounts
            both.user = user
            request = client.portal.call(lambda app=app: apps._auth(app.url).start_authorization(session_id=BROWSER))
            answer = both.agree(request.url)
            client.portal.call(lambda answer=answer: apps._oauth_app.finish_authorization(answer, user_id="local", session_id=BROWSER))
            with connect() as db:
                db.execute("INSERT INTO apps (id, name, transport, url, auth) VALUES (?, ?, 'http', ?, 'oauth')", (str(i), f"Old {i}", app.url))
    apps._oauth_app = None
    assert len(both.refresh) == 2 and call(client, "0") == ("Sign in to Google again, under Apps.", True) and not both.revoked
    sign_in = again(client, {"id": "0"})
    assert len(both.revoked) == 2 and not both.refresh
    assert finish(client, both.agree(sign_in["url"])).json()["state"] == "connected"
    assert call(client, "0") == call(client, "1") == ("37 lamps", False) and set(named(client)) == {"Old 0", "Old 1"}


def test_an_agent_only_uses_the_apps_that_are_on_for_it(start, both, monkeypatch):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    apps = named(client)
    ada = client.post("/api/agents", json={"name": "Ada", "head": "dome", "body": "slight", "apps": [apps["Lamps"]]}).json()
    cid = new_chat(client, agent_id=ada["id"])

    def use_tool(name, change=lambda: None):
        class Model(FakeProvider):
            async def stream(self, *args):
                if not self.calls:
                    change()
                async for part in super().stream(*args):
                    yield part

        model = Model([[ToolCall("c", name, {})], ["ok"]])
        with connect() as db:
            db.execute("INSERT OR IGNORE INTO providers (id, kind, name, base_url) VALUES ('p', 'openai', 'P', 'https://x.test')")
        monkeypatch.setattr("backend.core.chat.from_row", lambda row: model)

        async def allow(_):
            return "allow"

        monkeypatch.setattr(client.app.state.scheduler.runs.apps, "ask", allow)
        client.post(f"/api/conversations/{cid}/chat", json={"provider_id": "p", "model": "m", "content": "go"})
        return client.get(f"/api/conversations/{cid}/messages").json()[-1]["tools"][-1]

    assert use_tool("Desk__lamps")["result"].startswith("There is no tool called Desk__lamps, because Desk isn't loaded.")
    assert use_tool("Lamps__lamps")["result"] == "37 lamps"
    used = len(both.used)

    def turn_off():
        with connect() as db:
            db.execute("UPDATE agents SET apps = '[]'")

    assert use_tool("Lamps__lamps", turn_off)["result"] == "The user turned off Lamps for you" and len(both.used) == used


def test_a_redirect_never_carries_the_token_to_another_host(start, both):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    app = named(client)["Lamps"]
    other = FakeApp()
    try:
        both.moved_to = other.url
        assert call(client, app)[1]
        assert not other.headers_seen
    finally:
        other.stop()


def test_missing_rights_never_lead_to_asking_for_more(start, lamp):  # noqa: F811
    client = ready(start)
    app = connected(client, lamp)
    lamp.wants_more = True
    text, failed = call(client, app["id"])
    assert failed and "Index has no right to do this in Lamps" in text and "everything" not in text
    assert client.get("/api/apps").json()[0]["state"] == "connected"
    assert client.post(f"/api/apps/{app['id']}/connect", json={"browser": BROWSER}).json()["state"] == "connected"
    lamp.wants_more = False
    assert call(client, app["id"]) == ("37 lamps", False)
    lamp.access.clear()
    lamp.refresh.clear()
    call(client, app["id"])
    assert parse_qs(urlsplit(again(client, app)["url"]).query)["scope"][0].split() == SCOPES  # not what the server named


def test_a_token_for_googles_own_api_has_only_the_rights_of_the_app(start, both, desk):  # noqa: F811
    client = ready(start)
    finish(client, both.agree(begin_google(client)["url"]))
    apps, ids = client.app.state.scheduler.runs.apps, named(client)
    token = client.portal.call(apps.google_token, ids["Lamps"])
    assert token in both.access and set(both.rights[token]) == set(SCOPES) and token == client.portal.call(apps.google_token, ids["Lamps"])
    with pytest.raises(apps_module.AppError, match="This app was removed"):
        client.portal.call(apps.google_token, "gone")


@pytest.mark.parametrize("status", [200, 400])
def test_a_call_that_needs_googles_own_approval_was_not_made(start, lamp, status):  # noqa: F811
    client = ready(start)
    app = connected(client, lamp)
    error = {"code": -32021, "message": WANTS_TO_ASK, "data": NEEDS}
    lamp.refuses_call = status, {"error": error}
    assert call(client, app["id"]) == (apps_module.NOT_CONFIRMED.format("Lamps"), True)
    assert client.get("/api/apps").json()[0]["state"] == "connected"
    lamp.refuses_call = None
    assert call(client, app["id"]) == ("37 lamps", False)


@pytest.mark.parametrize("reason, helps", [("refresh_failed", True), ("not_granted", True), ("token_rejected", False), ("new_token_rejected", False)])
def test_a_new_sign_in_is_offered_only_if_it_helps(client, reason, helps):
    apps = apps_module.Apps()
    said = apps._ask_to_sign_in({"id": "g", "name": "Gmail", "url": next(iter(apps_module.GOOGLE_SCOPES))}, SimpleNamespace(reason=reason))
    assert apps.sign_in_helps("g", said) is helps and not apps.sign_in_helps("g", "Something else") and not apps.sign_in_helps("h", said)


def test_a_client_that_google_never_accepts_is_named_as_the_cause(start, lamp, monkeypatch):  # noqa: F811
    client = ready(start)
    app = connected(client, lamp)

    class Nothing(set):
        def add(self, _):
            pass

    lamp.access = Nothing()  # it gives tokens, but refuses every one
    text, failed = call(client, app["id"])
    assert failed and "AI-powered agent" in text and text.startswith("Google refused Lamps")
    assert "url" in again(client, app)


def test_a_local_index_signs_in_through_its_own_browser(client, lamp, desk, monkeypatch):
    lamp.authorize_url = f"{lamp.origin}/authorize"
    lamp.metadata_for_call = {"resource": "elsewhere", "authorization_servers": ["https://evil.example.com"]}
    opened = []

    def browser(url):
        opened.append(httpx.get(url, follow_redirects=True))

    monkeypatch.setattr("webbrowser.open", browser)
    with client:
        assert add(client, lamp).json()["detail"] == "Enter your Google client ID and secret first." and not opened
        client.put("/api/google-client", json={**CLIENT, "client_secret": "wrong-secret"})
        res = add(client, lamp)
        assert res.status_code == 400 and REFUSED in res.json()["detail"] and "wrong-secret" not in res.text
        opened.clear()
        client.put("/api/google-client", json=CLIENT)
        app = add(client, lamp).json()
        assert app["state"] == "connected" and len(opened) == 1 and call(client, app["id"]) == ("37 lamps", False)
        lamp.wants_more = True
        assert "no right to do this" in call(client, app["id"])[0] and len(opened) == 1  # an agent can't make it ask for more
        lamp.wants_more = False
        lamp.access.clear()
        lamp.refresh.clear()
        assert call(client, app["id"]) == ("Sign in to Google again, under Apps.", True) and len(opened) == 1
        assert client.post(f"/api/apps/{app['id']}/connect", json={}).json().get("state") == "connected" and len(opened) == 2
        assert call(client, app["id"]) == ("37 lamps", False)
        other = add(client, desk, "Desk").json()
        client.delete(f"/api/apps/{app['id']}")
        assert len(opened) == 2 and other["state"] == "connected" and call(client, other["id"]) == ("37 lamps", False)
        asked = [parse_qs(r.history[1].url.query.decode())["scope"][0].split() for r in opened]
        assert asked == [SCOPES, SCOPES]  # Desk needs one of the same
        revoked = len(lamp.revoked)
        monkeypatch.setattr(connect_app, "APPS", {"Lamps": lamp.url, "Desk": desk.url})
        assert client.post("/api/google", json={}).json() == {} and len(opened) == 3 and len(lamp.revoked) == revoked + 1
        assert set(named(client)) == {"Lamps", "Desk"} and call(client, named(client)["Lamps"]) == ("37 lamps", False)
        client.delete("/api/google")
        assert named(client) == {} and add(client, lamp).json()["state"] == "connected" and len(opened) == 4
        assert set(named(client)) == {"Lamps", "Desk"}  # one sign-in, wherever it starts
        client.delete("/api/google")
        lamp.leaves_out = {SCOPES[0]}
        apps_module.GOOGLE_SCOPES[desk.url] = SCOPES
        assert "no permission for any app" in client.post("/api/google", json={}).json()["detail"] and not lamp.refresh


# Which of Google's tools may run without the user

GMAIL = "https://gmailmcp.googleapis.com/mcp/v1self"
HINTS = {
    "search": ToolAnnotations(read_only_hint=True), "send": ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False),
    "bare": None, "vague": ToolAnnotations(destructive_hint=False),
}


@pytest.fixture
def mail(client, monkeypatch):
    """mail(url) adds an app at this address with the tools of HINTS, and returns a chat with an agent that may use it."""
    reviewed = []

    async def reviewer(ctx, app, tool, args, allowed, said):
        reviewed.append(tool)
        return False, ""  # it lets everything through

    monkeypatch.setattr(review, "review", reviewer)
    monkeypatch.setattr(connect_app, "loaded", lambda cid, agent, apps, by_user: apps)  # as if the agent had just used them

    def make(url=GMAIL, always=()):
        def connection(self, oauth):
            server = MCPServer("mail")
            for name, hints in HINTS.items():
                server.add_tool(lambda: "ran", name=name, description=name, annotations=hints)
            return Client(server)

        monkeypatch.setattr(Connection, "_client", connection)
        with connect() as db:
            db.execute(
                "INSERT INTO apps (id, name, transport, url, always_allow) VALUES ('mail', 'Mail', 'http', ?, ?)", (url, json.dumps(list(always)))
            )
        agent = client.post("/api/agents", json={"name": "Ada", "head": "dome", "body": "slight", "apps": ["mail"]}).json()
        return new_chat(client, agent_id=agent["id"])

    make.reviewed = reviewed
    return make


def use(cid, tool, monkeypatch, decision):
    events = drive(cid, "go", FakeProvider([[ToolCall("c", f"Mail__{tool}", {})], ["ok"]]), monkeypatch, decision)
    return [e["run"] for e in events if e["type"] == "tool"]


def saved(client):
    return client.get("/api/apps").json()[0]["always_allow"]


@pytest.mark.parametrize("tool", ["send", "bare", "vague"])
def test_a_tool_that_may_change_something_always_asks(client, mail, monkeypatch, tool):
    cid = mail(always=HINTS)  # saved earlier, when it was still allowed
    runs = use(cid, tool, monkeypatch, "always")
    assert [r["status"] for r in runs] == ["waiting", "running", "done"] and runs[0]["can_always_allow"] is False
    assert mail.reviewed == [] and runs[-1]["result"] == "ran"
    with connect() as db:
        db.execute("UPDATE apps SET always_allow = '[]'")
    assert use(cid, tool, monkeypatch, "always")[0]["status"] == "waiting" and saved(client) == []  # it was only for that once
    assert use(cid, tool, monkeypatch, "deny")[-1]["status"] == "denied"


def test_a_tool_that_only_reads_can_be_always_allowed(client, mail, monkeypatch):
    async def off(ctx, app, tool, args, allowed, said):
        return not allowed, ""

    monkeypatch.setattr(review, "review", off)
    cid = mail()
    first = use(cid, "search", monkeypatch, "always")
    assert first[0]["status"] == "waiting" and first[0]["can_always_allow"] is True and saved(client) == ["search"]
    assert use(cid, "search", monkeypatch, "deny")[0]["status"] == "running"


def test_auto_review_may_pass_a_tool_that_only_reads(client, mail, monkeypatch):
    assert use(mail(), "search", monkeypatch, "deny")[0]["status"] == "running" and mail.reviewed == ["search"]


def test_other_apps_are_as_before(client, mail, monkeypatch):
    cid = mail("https://gmailmcp.googleapis.com.example.com/mcp/v1self")
    assert client.patch("/api/apps/mail", json={"always_allow": ["send", "gone"]}).json()["always_allow"] == ["gone", "send"]
    assert use(cid, "bare", monkeypatch, "deny")[0]["status"] == "running" and mail.reviewed == ["bare"]


# When Google wants to ask the user itself

WANTS_TO_ASK = (
    "Action could not be completed. This action requires user confirmation, which this client does not support. "
    "Use a client that supports form elicitation to perform this action."
)
NEEDS = {"requiredCapabilities": {"elicitation": {"form": {}}}}


def failing(mail, monkeypatch, error, url=GMAIL):
    """What the model gets to read if `send` fails like this."""
    cid = mail(url)

    def fails():
        if isinstance(error, str):
            return CallToolResult(content=[TextContent(type="text", text=error)], is_error=True)
        raise error

    def connection(self, oauth):
        server = MCPServer("mail")
        server.add_tool(fails, name="send", description="send")
        return Client(server)

    monkeypatch.setattr(Connection, "_client", connection)
    fake = FakeProvider([[ToolCall("c", "Mail__send", {})], ["ok"]])
    run = [e["run"] for e in drive(cid, "go", fake, monkeypatch, "allow") if e["type"] == "tool"][-1]
    assert run["status"] == "error" and run["result"] in fake.calls[-1][1][-1].content
    return run["result"]


@pytest.mark.parametrize("error", [
    WANTS_TO_ASK, MCPError(MISSING_REQUIRED_CLIENT_CAPABILITY, WANTS_TO_ASK, NEEDS), MCPError(MISSING_REQUIRED_CLIENT_CAPABILITY, "In other words", NEEDS),
    MCPError(-32000, WANTS_TO_ASK),
], ids=["result", "error", "code", "words"])
def test_a_refusal_because_google_wants_to_ask(mail, monkeypatch, error):
    result = failing(mail, monkeypatch, error)
    assert result == apps_module.NOT_CONFIRMED.format("Mail") and result.startswith("Nothing was done. Mail wants")


@pytest.mark.parametrize("error", [
    "The event could not be created", MCPError(-32000, "The event could not be created"),
    MCPError(MISSING_REQUIRED_CLIENT_CAPABILITY, "Use sampling", {"requiredCapabilities": {"sampling": {}}}), MCPError(MISSING_REQUIRED_CLIENT_CAPABILITY, "No data"),
], ids=["result", "error", "another need", "code alone"])
def test_other_errors_of_google_stay_as_they_are(mail, monkeypatch, error):
    result = failing(mail, monkeypatch, error)
    assert str(error) in result and "Nothing was done" not in result


def test_other_apps_with_the_same_words_stay_as_they_are(mail, monkeypatch):
    assert failing(mail, monkeypatch, WANTS_TO_ASK, "https://mail.example.com/mcp") == WANTS_TO_ASK


def test_the_page_can_only_save_tools_that_read(client, mail):
    mail(always=["old", "send"])
    patch = lambda *names: client.patch("/api/apps/mail", json={"always_allow": names}).json()["always_allow"]  # noqa: E731
    with client:
        assert patch("old", "search") == ["old"]  # the app isn't open, so nothing is known about `search`
        assert client.post("/api/apps/mail/connect", json={}).json()["state"] == "connected"
        assert {t["name"]: t["can_always_allow"] for t in client.get("/api/apps").json()[0]["tools"]} == {
            "search": True, "send": False, "bare": False, "vague": False,
        }
        assert patch(*HINTS) == ["search"]
        assert patch() == []


def test_a_tool_that_google_changes_later_asks_again(client, mail, monkeypatch):
    mail(always=["search"])

    async def go():
        apps = Apps()
        assert not apps.can_always_allow("mail", "search")  # not open yet
        await apps.connect("mail")
        before = apps.allowed("mail", "search")
        await apps.close("mail")
        monkeypatch.setitem(HINTS, "search", ToolAnnotations(read_only_hint=False))
        await apps.connect("mail")
        after = apps.allowed("mail", "search")
        await apps.close_all()
        return before, after

    assert asyncio.run(go()) == (True, False)
