"""Google's apps, against a small server that behaves like Google's: it opens without a sign-in, and can't register Index."""

import asyncio
import json
import logging
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fake_oauth import FakeApp, GoogleClient
from mcp import Client
from mcp.server import MCPServer
from mcp_types import ToolAnnotations
from test_backend import FakeProvider, drive, new_chat
from test_sign_in import BROWSER, HOST, call, finish, start  # noqa: F401 - a fixture

from backend.core import apps as apps_module
from backend.core import review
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
    sign_in = add(client, app or lamp, name).json()["sign_in"]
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
    assert res.json() == client.get("/api/google-client").json() == {"client_id": MINE.id, "redirect_uri": redirect}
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
    hidden = [MINE.secret, *lamp.access, *lamp.refresh, *(f["code"] for f in lamp.token_forms)]
    answers = [client.get(f"/api/{p}").content for p in ("apps", "google-client", "backup")]
    kept = [p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()]
    assert {"index.sqlite", "oauth.sqlite3"} <= {p.name for p in tmp_path.rglob("*")} and len(answers[2]) > 1000
    for text in hidden:
        assert text not in caplog.text and not any(text.encode() in x for x in [*answers, *kept])


def test_no_other_address_gets_the_client(start, lamp):  # noqa: F811
    client = ready(start)
    del apps_module.GOOGLE_SCOPES[lamp.url]
    apps_module.GOOGLE_SCOPES[lamp.url + "/"] = apps_module.GOOGLE_SCOPES[lamp.url + "/v1"] = SCOPES
    other = FakeApp()
    try:
        url = add(client, other).json()["sign_in"]["url"]
        assert "client_id=client-1" in url and "access_type" not in url and "scope=" not in url
        assert finish(client, other.agree(url)).json()["state"] == "connected"
        assert not any("client_secret" in form for form in other.token_forms)
    finally:
        other.stop()
    settings = client.portal.call(apps_module._server_settings, apps_module.AuthContext(server_url=lamp.url, user_id="local"))
    assert settings is None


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
    assert call(client, app["id"]) == ("Sign in to Lamps again, under Apps.", True)
    assert client.get("/api/apps").json()[0]["state"] == "error"
    assert finish(client, lamp.agree(again(client, app)["url"])).json()["state"] == "connected"
    assert call(client, app["id"]) == ("37 lamps", False)


NEW = GoogleClient("456-def.apps.googleusercontent.com", "another-secret")


def test_another_client_ends_the_sign_ins_of_the_old_one(start, lamp, desk):  # noqa: F811
    client = ready(start)
    first, second = connected(client, lamp), connected(client, lamp, desk, "Desk")
    third = add(client, desk, "Third").json()
    assert third["state"] == "connected"  # it uses the sign-in that Desk has
    client.delete(f"/api/apps/{second['id']}")
    assert not lamp.revoked and call(client, third["id"]) == ("37 lamps", False)  # so that sign-in stays

    saved = []
    apps = client.app.state.scheduler.runs.apps
    lamp.on_revoke = lambda: saved.append(apps_module.google_client()["client_id"])
    assert client.put("/api/google-client", json={"client_id": NEW.id, "client_secret": NEW.secret}).json()["client_id"] == NEW.id
    assert saved == [MINE.id] and len(lamp.revoked) == 1 and not apps.live
    lamp.google = NEW
    assert call(client, first["id"]) == ("Sign in to Lamps again, under Apps.", True)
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
    assert lamp.token_forms[-1]["client_secret"] == "another-secret" and len(lamp.token_forms) == 2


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
    client.portal.call(apps.close, app["id"])
    client.portal.call(apps._auth(lamp.url).delete_tokens)
    tools, _, missing = client.portal.call(apps.tools_for, [app["id"]])
    assert not tools and missing == [("Lamps", "Sign in to Lamps again, under Apps.")]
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
    sign_in = add(client, lamp).json()["sign_in"]  # its own sign-in is gone
    client.delete(f"/api/apps/sign-in/{sign_in['id']}")
    client.delete(f"/api/apps/{second['id']}")
    assert len(lamp.revoked) == 1


def test_a_waiting_sign_in_keeps_the_others_from_being_revoked(start, lamp, desk):  # noqa: F811
    client = ready(start)
    first = connected(client, lamp)
    sign_in = add(client, desk, "Desk").json()["sign_in"]
    client.delete(f"/api/apps/{first['id']}")
    assert not lamp.revoked
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "connected"


def test_an_app_that_was_not_saved_keeps_the_others_too(start, lamp, desk, monkeypatch):  # noqa: F811
    client = ready(start)
    first = connected(client, lamp)
    sign_in = add(client, desk, "Desk").json()["sign_in"]

    async def fails(_):
        raise apps_module.AppError("It can't be opened")

    monkeypatch.setattr(client.app.state.scheduler.runs.apps, "add", fails)
    assert finish(client, lamp.agree(sign_in["url"])).json()["state"] == "failed"
    assert not lamp.revoked and call(client, first["id"]) == ("37 lamps", False)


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
    assert parse_qs(urlsplit(again(client, app)["url"]).query)["scope"][0].split() == SCOPES


@pytest.mark.parametrize("status", [200, 400])
def test_a_call_that_needs_googles_own_approval_is_an_ordinary_failure(start, lamp, status):  # noqa: F811
    client = ready(start)
    app = connected(client, lamp)
    error = {"code": -32021, "message": "This call needs form elicitation", "data": {"requiredCapabilities": {"elicitation": {"form": {}}}}}
    lamp.refuses_call = status, {"error": error}
    assert call(client, app["id"]) == ("The tool failed: This call needs form elicitation", True)
    assert client.get("/api/apps").json()[0]["state"] == "connected"
    lamp.refuses_call = None
    assert call(client, app["id"]) == ("37 lamps", False)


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
        assert call(client, app["id"]) == ("37 lamps", False) and len(opened) == 2
        other = add(client, desk, "Desk").json()
        client.delete(f"/api/apps/{app['id']}")
        assert len(opened) == 3 and not lamp.revoked and call(client, other["id"]) == ("37 lamps", False)
        asked = [parse_qs(r.history[1].url.query.decode())["scope"][0].split() for r in opened]
        assert asked == [SCOPES, SCOPES, SCOPES[:1]]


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
