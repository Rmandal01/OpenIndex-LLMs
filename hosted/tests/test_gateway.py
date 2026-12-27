import logging
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import httpx
import httpx2
import pytest
from conftest import ENV, HOST, ORIGIN, PASSWORD, serve
from fastapi import FastAPI
from fastapi.responses import JSONResponse

import auth
import gateway as gateway_module
import lifecycle


def iso(seconds):
    return datetime.fromtimestamp(time.time() + seconds, UTC).isoformat().replace("+00:00", "Z")


# Setup and sign-in


@pytest.mark.parametrize("change", [
    *({name: ""} for name in ENV), {"CRON_SECRET": "short"}, {"INDEX_TOKEN_KEY": ENV["INDEX_COOKIE_KEY"]},
    {"INDEX_ORIGIN": f"http://{HOST}"}, {"INDEX_ORIGIN": f"https://{HOST}/"}, {"INDEX_PASSWORD_HASH": "secret"},
    {"INDEX_PASSWORD_HASH": "scrypt::"},
])
def test_without_every_secret_it_refuses_everything(gateway, cloud, change):
    client = gateway({**ENV, **change})
    for method, path in (("GET", "/"), ("GET", "/login"), ("POST", "/login"), ("GET", "/cron"), ("GET", "/api/health"), ("PUT", "/x")):
        res = client.request(method, path, headers={"Authorization": "Bearer", **ORIGIN})
        assert res.status_code == 503 and res.json() == {"detail": "This Index isn't set up yet"}
    assert not cloud.calls


def test_everything_but_signing_in_needs_a_session(gateway, cloud):
    client = gateway()
    assert client.get("/").headers["location"] == "/login"
    for path in ("/api/health", "/assets/app.js", "/x", "/api/x/../y"):
        assert client.get(path, headers={"X-Index-Wake": "1", "X-Index-Token": "t"}).status_code == 401
    assert client.post("/api/echo", headers=ORIGIN).status_code == 401
    assert client.get("/login").status_code == 200
    assert not cloud.calls and not cloud.starts
    client.get("/cron", headers={"Authorization": "Bearer x"})
    assert not cloud.used  # nothing a stranger sends is taken for Vercel's credentials


def test_the_session_cookie(gateway):
    client = gateway()
    res = client.post("/login", data={"password": PASSWORD}, headers=ORIGIN)
    cookie = res.headers["set-cookie"]
    assert cookie.startswith("__Host-index=")
    assert {p.strip().lower() for p in cookie.split(";")[1:]} >= {"httponly", "secure", "samesite=strict", "path=/"}
    assert "domain" not in cookie.lower()
    value = cookie.split(";")[0]
    ends, signature = value.removeprefix("__Host-index=").split(".")
    for bad in (f"{int(ends) + 1}.{signature}", f"{ends}.", ends, f".{signature}", f"{ends}.é", "x.y"):
        assert client.get("/login", headers={"Cookie": f"__Host-index={bad}".encode()}).status_code == 200
    assert client.get("/login", headers={"Cookie": value}).status_code == 303
    out = client.post("/logout", headers={"Cookie": value, **ORIGIN})
    assert out.headers["location"] == "/login" and 'index=""' in out.headers["set-cookie"] and "Max-Age=0" in out.headers["set-cookie"]


def test_a_session_ends_in_time_and_with_a_new_password(monkeypatch):
    config = auth.Config.read(ENV)
    cookie = auth.session(config)
    assert auth.signed_in(config, cookie)
    assert not auth.signed_in(auth.Config.read({**ENV, "INDEX_PASSWORD_HASH": auth.hashed(PASSWORD)}), cookie)
    later = time.time() + auth.SESSION + 1
    monkeypatch.setattr(auth.time, "time", lambda: later)
    assert not auth.signed_in(config, cookie)


def test_wrong_passwords_are_limited_across_instances(gateway, cloud):
    clients = [gateway(), gateway()]

    def attempt(i, password="wrong", address="1.2.3.4"):
        return clients[i % 2].post("/login", data={"password": password}, headers={**ORIGIN, "X-Vercel-Forwarded-For": address}).status_code

    with ThreadPoolExecutor(12) as pool:
        codes = list(pool.map(attempt, range(12)))
    assert codes.count(401) <= auth.TRIES and codes.count(429) >= 12 - auth.TRIES
    assert attempt(0, PASSWORD) == 429 and attempt(1, PASSWORD) == 429
    assert attempt(0, PASSWORD, "5.6.7.8") == 303
    assert not any("1.2.3.4" in n for n in cloud.stored)
    for name in cloud.having("failed/"):
        cloud.put(name, age=auth.WINDOW + 1)
    assert attempt(0, PASSWORD) == 303


def test_no_password_is_tried_when_tries_cannot_be_counted(gateway, cloud, monkeypatch):
    async def fail(*_):
        raise RuntimeError
    monkeypatch.setattr(cloud, "names", fail)
    assert gateway().post("/login", data={"password": PASSWORD}, headers=ORIGIN).status_code == 503


@pytest.mark.parametrize("origin", [None, "null", "https://evil.test", f"http://{HOST}", f"https://{HOST}.evil.test", f"https://{HOST}:444"])
def test_changes_need_the_exact_origin(signed_in, cloud, origin):
    client = signed_in()
    del client.headers["Origin"]
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        for path in ("/api/echo", "/login", "/logout"):
            assert client.request(method, path, headers={"Origin": origin} if origin else {}).status_code == 403
    assert not cloud.starts


def test_the_name_stays_after_a_wrong_password(gateway, cloud, monkeypatch):
    client, name = gateway(), 'Ann "><script>x</script><!--privacy-->'
    focused = '<input id="password" autofocus name="password"'
    kept = 'value="Ann &quot;&gt;&lt;script&gt;x&lt;/script&gt;&lt;!--privacy--&gt;"'

    def say(password="s3cret"):
        res = client.post("/login", data={"name": name, "password": password}, headers=ORIGIN)
        assert res.text.count("autofocus") == 1 and focused in res.text
        assert kept in res.text and "<script" not in res.text and "s3cret" not in res.text
        return res.status_code
    assert [say() for _ in range(6)] == [401] * 5 + [429]
    monkeypatch.setattr(cloud, "names", None)
    assert say() == 503
    name, kept, focused = "", 'name="name" value=""', 'spellcheck="false" autofocus>'
    assert say() == 503 and kept in client.get("/login").text


def test_other_addresses_are_refused(gateway):
    client = gateway()
    assert client.get("/login", headers={"Host": "old-deployment.vercel.app"}).status_code == 421
    assert client.get("/cron", headers={"Host": "old-deployment.vercel.app"}).status_code == 401


# The page


def test_the_page_comes_from_the_gateway(signed_in, cloud):
    client = signed_in()
    res = client.get("/")
    assert '<meta name="index-hosted"' in res.text and "default-src 'self'" in res.headers["content-security-policy"]
    assert res.headers["x-content-type-options"] == "nosniff" and res.headers["cache-control"] == "no-store"
    assert client.get("/assets/app.js").text == "1"
    for path in ("/secret.txt", "/assets/../secret.txt", "/assets/%2e%2e/secret.txt", "/assets/", "/index.html"):
        assert client.get(path).status_code == 404
    assert not cloud.starts


# The proxy


def raw(client, request: str) -> int:
    """Sends a path exactly as written; httpx would clean it up."""
    host, port = client.base_url.host, client.base_url.port
    with socket.create_connection((host, port)) as s:
        s.sendall(request.encode())
        return int(s.recv(100).split()[1])


@pytest.mark.parametrize("path", [
    "//evil.test/api/health", "/api//evil.test", "/api/@evil.test", "/api/%2e%2e/x", "/api/../secret", "/api/a%2fb", "/api/a/./b",
    "/api", "/api/", "/api/health/", "/API/health", "/api/health%00", "/api\\health", "http://evil.test/api/health", "/api/backup",
    "/api/idle", "/api/quit", "/api/%62ackup", "/api/backup?x=1", "/api/;x",
])
def test_odd_paths_never_reach_index(signed_in, cloud, path):
    client = signed_in()
    cloud.requests.clear()
    status = raw(client, f"GET {path} HTTP/1.1\r\nHost: {HOST}\r\nCookie: {client.headers['cookie']}\r\nX-Index-Wake: 1\r\nConnection: close\r\n\r\n")
    assert status in (400, 404)
    assert not cloud.requests and not cloud.starts


def test_only_known_headers_pass_in_either_direction(signed_in, cloud):
    client = signed_in()
    res = client.get("/api/headers?q=a%20b", headers={
        "X-Index-Token": "stolen", "X-Vercel-Oidc-Token": "oidc", "Authorization": "x", "X-Forwarded-Host": "evil.test",
    })
    assert res.json() == [1] and res.headers["content-type"] == "application/json"
    assert not {"set-cookie", "x-sandbox", "clear-site-data", "location"} & set(res.headers)
    got = cloud.requests[-1]
    assert got.query == b"q=a%20b" and got.headers["x-index-token"] == cloud.starts[0]["INDEX_TOKEN"]
    assert set(got.headers) <= {"host", "accept", "accept-encoding", "connection", "user-agent", "x-index-token"}


@pytest.mark.parametrize("path, status", [("html", 503), ("away", 503), ("crash", 500), ("missing", 404)])
def test_the_sandbox_address_and_token_stay_inside(signed_in, cloud, path, status, caplog, capfd):
    client = signed_in()
    res = client.get(f"/api/{path}")
    assert res.status_code == status and "detail" in res.json()
    seen = res.text + str(res.headers) + caplog.text + "".join(capfd.readouterr())
    assert cloud.url not in seen and cloud.starts[0]["INDEX_TOKEN"] not in seen


@pytest.mark.parametrize("client", [httpx, httpx2])
@pytest.mark.parametrize("env", [ENV, {}])
def test_requests_to_vercel_are_not_logged(client, env, cloud, tmp_path, caplog):
    (tmp_path / "index.html").write_text("<head></head>")
    logger = logging.getLogger(client.__name__)
    logger.setLevel(logging.NOTSET)  # an earlier test's gateway has set it
    caplog.set_level(logging.INFO)

    def ask():
        caplog.clear()
        with client.Client(transport=client.MockTransport(lambda _: client.Response(200))) as c:
            c.get("https://vercel.com/person/0123456789abcdef/backup/1")
        return caplog.text
    assert "0123456789abcdef" in ask()
    gateway_module.create_app(env, cloud, tmp_path)
    assert not ask()


def test_a_failing_cloud_says_nothing_about_the_sandbox(signed_in, cloud, caplog):
    client = signed_in()
    cloud.broken, cloud.url = True, "https://sb-1.vercel.run"
    res = client.get("/api/headers")
    assert res.status_code == 503 and res.headers["retry-after"]
    assert "sb-1" not in res.text + caplog.text


def test_answers_stream_and_end_when_the_reader_goes(signed_in, cloud):
    client = signed_in()
    client.get("/api/headers")
    began = time.monotonic()
    with client.stream("GET", "/api/stream") as res:
        lines = res.iter_lines()
        assert next(lines) == '{"n": 0}' and next(lines) == '{"n": 1}'
        assert time.monotonic() - began < 1 and "set-cookie" not in res.headers
    assert cloud.closed.wait(3)


def test_a_stream_ends_cleanly_before_vercels_limit(signed_in, cloud, monkeypatch):
    client = signed_in()
    client.get("/api/headers")
    monkeypatch.setattr(gateway_module, "LONGEST", 2)
    with client.stream("GET", "/api/stream") as res:
        lines = list(res.iter_lines())  # would raise if the connection just broke
    assert 1 < len(lines) < 1000 and lines[-1].endswith("}")  # few on a busy computer, but never all
    assert cloud.closed.wait(20)


def test_bodies_pass_through_up_to_the_limit(signed_in, monkeypatch):
    client = signed_in()
    monkeypatch.setattr(gateway_module, "MAX_BODY", 1_000_000)
    assert client.post("/api/echo", content=b"x" * 1_000_000).json() == {"size": 1_000_000}
    assert client.post("/api/echo", content=b"x" * 1_000_001).status_code == 413


# Waking


def test_many_requests_at_once_start_one_index(signed_in, cloud):
    clients = [signed_in(), signed_in(), signed_in()]
    cloud.slow = 0.3
    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(lambda i: clients[i % 3].get("/api/headers"), range(12)))
    assert {r.status_code for r in results} == {200, 503}
    assert all(r.headers["retry-after"] == "2" for r in results if r.status_code == 503)
    assert cloud.calls == ["resume"] and len(cloud.starts) == 1 and not cloud.having("lock")
    assert all(c.get("/api/headers").status_code == 200 for c in clients)
    env = cloud.starts[0]
    assert set(env) == {"INDEX_TOKEN", "INDEX_SECRET_KEY", "INDEX_HOST", "PORT", "INDEX_OWNER"} and env["INDEX_OWNER"] == "1" and len(env["INDEX_TOKEN"]) >= 32
    assert not any(env["INDEX_TOKEN"] in n for n in cloud.stored)


def test_a_poll_never_wakes_index(signed_in, cloud):
    client = signed_in()
    del client.headers["X-Index-Wake"]
    res = client.get("/api/headers")
    assert res.status_code == 503 and res.json() == {"detail": "Index is asleep"} and not cloud.calls
    assert client.post("/api/echo", content=b"x").status_code == 200


def test_a_new_start_has_a_new_token_that_other_instances_find(signed_in, cloud):
    first, second = signed_in(), signed_in()
    assert first.get("/api/headers").status_code == second.get("/api/headers").status_code == 200
    cloud.crash()
    assert first.get("/api/headers").status_code == 503  # finds out it is gone
    assert first.get("/api/headers").status_code == 503 and cloud.calls == ["resume", "stop"]
    assert first.get("/api/headers").status_code == 200 and cloud.calls == ["resume", "stop", "resume"]
    assert len(cloud.starts) == 2 and cloud.starts[0]["INDEX_TOKEN"] != cloud.starts[1]["INDEX_TOKEN"]
    assert cloud.starts[0]["INDEX_SECRET_KEY"] == cloud.starts[1]["INDEX_SECRET_KEY"]
    assert len(cloud.having("start/")) == 1
    assert [second.get("/api/headers").status_code for _ in range(2)] == [503, 200]
    assert len(cloud.starts) == 2


def test_a_lock_left_behind_does_not_keep_index_asleep(signed_in, cloud):
    client = signed_in()
    cloud.put("lock")
    assert client.get("/api/headers").status_code == 503 and not cloud.calls
    cloud.put("lock", age=lifecycle.LOCK + 1)
    assert client.get("/api/headers").status_code == 200


def test_an_index_that_hangs_is_replaced_but_a_slow_one_is_not(signed_in, cloud, monkeypatch):
    client = signed_in()
    monkeypatch.setattr(lifecycle, "WAKE", 1)
    cloud.sick = True
    assert client.get("/api/headers").status_code == 503
    assert client.get("/api/headers").status_code == 503
    assert len(cloud.starts) == 1 and cloud.calls == ["resume"]
    cloud.started -= lifecycle.HUNG + 1
    assert client.get("/api/headers").status_code == 503 and cloud.calls == ["resume", "stop"]
    cloud.sick = False
    assert client.get("/api/headers").status_code == 200 and len(cloud.starts) == 2


def test_a_change_that_may_have_happened_is_not_called_safe_to_repeat(signed_in, cloud, monkeypatch):
    client = signed_in()
    client.get("/api/headers")
    listener = socket.create_server(("127.0.0.1", 0))

    def hang_up():
        s, _ = listener.accept()
        s.recv(1000)
        s.close()

    threading.Thread(target=hang_up, daemon=True).start()
    known = lifecycle.Server(f"http://127.0.0.1:{listener.getsockname()[1]}", "t")
    monkeypatch.setattr(lifecycle.Lifecycle, "_recent", lambda self: known)
    assert client.post("/api/echo", content=b"x").status_code == 502
    listener.close()
    assert client.post("/api/echo", content=b"x").status_code == 503  # never arrived


def test_a_program_in_the_place_of_index_gets_nothing(signed_in, cloud, tick):
    client = signed_in()
    client.get("/api/headers")
    cloud.crash()
    seen = []
    impostor = FastAPI()

    @impostor.middleware("http")
    async def answer(request, _):
        seen.append((dict(request.headers), await request.body()))
        return JSONResponse({"ok": True, "busy": False, "idle_seconds": 0, "next_run_at": None})

    process = serve(impostor, cloud.port)
    try:
        other = signed_in()  # an instance that hasn't found Index before
        del other.headers["X-Index-Wake"]
        assert other.get("/api/headers").json() == {"detail": "Index is asleep"}
        assert other.post("/api/echo", content=b"secret").status_code == 503
        assert cloud.calls == ["resume", "stop"] and len(cloud.starts) == 1 and not seen
        cloud.status = "running"
        assert tick() == "waiting" and not seen
    finally:
        process.stop()


# Where an app's sign-in page sends the user back to

CALLBACK = f"/oauth/{'a1' * 16}/callback"


def test_the_page_after_an_apps_sign_in_is_always_the_same_and_does_nothing_itself(gateway, signed_in, cloud):
    evil = "?code=c0de&state=<script>alert(1)</script>&error=<script>&error_description=<b>x"
    pages = [client.get(CALLBACK + query) for client in (gateway(), signed_in()) for query in ("", evil)]
    assert {p.status_code for p in pages} == {200} and len({p.text for p in pages}) == 1
    page = pages[1]
    assert "set-cookie" not in page.headers and page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer" and page.headers["x-content-type-options"] == "nosniff"
    csp = page.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp and "unsafe" not in csp
    assert not cloud.calls and not cloud.starts and not cloud.requests and not cloud.used
    for path in ("/oauth/x/callback", f"/oauth/{'A1' * 16}/callback", CALLBACK + "/", CALLBACK + "/x", "/oauth/callback"):
        assert gateway().get(path).status_code in (307, 401, 404)
    assert gateway().get(CALLBACK, headers={"Host": "evil.example.com"}).status_code == 421


def test_only_the_signed_in_page_can_hand_over_the_code_and_it_never_wakes_index(gateway, signed_in, cloud):
    path = gateway_module.CALLBACK
    assert gateway().post(path, json={}, headers=ORIGIN).status_code == 401
    client = signed_in()
    for origin in ("https://evil.example.com", "null"):
        assert client.post(path, json={}, headers={"Origin": origin}).status_code == 403
    assert client.post(path, json={}).json() == {"detail": "Index is asleep"} and not cloud.calls
    client.get("/api/headers")
    cloud.requests.clear()
    client.post(path, json={})
    assert [(r.method, r.path) for r in cloud.requests][-1] == ("POST", path.encode())


# Every minute


def test_cron_needs_its_secret(gateway, cloud):
    client = gateway()
    for sent in ({}, {"Authorization": "Bearer"}, {"Authorization": f"Bearer {ENV['CRON_SECRET']}x"}, {"Authorization": ENV["CRON_SECRET"]}):
        assert client.get("/cron", headers=sent).status_code == 401
    assert not cloud.calls


def test_it_sleeps_when_idle_and_keeps_a_backup(signed_in, cloud, tick):
    signed_in().get("/api/headers")
    assert tick() == "awake"
    for i in range(8):
        cloud.put(f"backup/2020010{i}T000000Z.sqlite")
    for idle in ({"busy": True, "idle_seconds": 700}, {"idle_seconds": 600}, {"idle_seconds": 700, "next_run_at": iso(290)}):
        cloud.idle = {"busy": False, "next_run_at": None, **idle}
        assert tick() == "awake"
    cloud.idle = {"busy": False, "idle_seconds": 700, "next_run_at": iso(3000)}
    assert tick() == "stopped" and cloud.calls == ["resume", "stop"]
    backups = cloud.having("backup/")
    assert len(backups) == 7 and cloud.data[backups[-1]] == cloud.backup
    assert tick() == "asleep" and len(cloud.starts) == 1


def test_it_wakes_in_time_for_a_routine(signed_in, cloud, tick, monkeypatch):
    signed_in().get("/api/headers")
    cloud.idle = {"busy": False, "idle_seconds": 700, "next_run_at": iso(3000)}
    assert tick() == "stopped" and tick() == "asleep"
    due = float(cloud.having("next/")[0].removeprefix("next/"))
    real = time.time
    monkeypatch.setattr(lifecycle.time, "time", lambda: real() + (due - 170 - real()))
    assert tick() == "woken" and len(cloud.starts) == 2
    cloud.idle["next_run_at"] = None  # the routine was paused
    tick()
    assert not cloud.having("next/")


def test_a_routine_missed_long_ago_does_not_wake_it_forever(cloud, tick):
    cloud.put(f"next/{int(time.time() - lifecycle.LATE - 60)}")
    assert tick() == "asleep"


def test_a_failed_backup_delays_sleep_but_not_forever(signed_in, cloud, tick):
    signed_in().get("/api/headers")
    cloud.backup = None
    cloud.idle["idle_seconds"] = 700
    assert tick() == "backup failed" and "stop" not in cloud.calls and not cloud.having("backup/")
    cloud.idle["idle_seconds"] = 3700
    assert tick() == "stopped"


def test_a_message_during_the_backup_keeps_it_awake(signed_in, cloud, tick, monkeypatch):
    signed_in().get("/api/headers")
    cloud.idle["idle_seconds"] = 700

    async def upload(name, chunks):
        async for _ in chunks:
            cloud.idle["idle_seconds"] = 0
    monkeypatch.setattr(cloud, "upload", upload)
    assert tick() == "awake" and "stop" not in cloud.calls


def test_a_session_is_extended_up_to_a_day_and_ended_between_replies(signed_in, cloud, tick):
    signed_in().get("/api/headers")
    cloud.limit = 1000
    assert tick() == "extended" and cloud.calls[-1] == ("extend", 3600)
    assert tick() == "awake"
    day = lifecycle.DAY
    cloud.idle["busy"] = True
    cloud.began, cloud.limit = time.time() - day + 1500, day - 600
    assert tick() == "extended" and cloud.calls[-1] == ("extend", 600)
    assert tick() == "awake"
    cloud.idle = {"busy": False, "idle_seconds": 1, "next_run_at": None}
    assert tick() == "stopped"


def test_cron_restarts_an_index_that_crashed_and_reports_failure(signed_in, cloud, tick):
    signed_in().get("/api/headers")
    cloud.crash()
    assert tick() == "waiting" and cloud.calls == ["resume", "stop"]  # its routines still wake it
    assert tick() == "asleep"
    cloud.broken = True
    assert tick() == 500
