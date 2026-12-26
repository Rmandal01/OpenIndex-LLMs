"""The public side of a hosted Index: signs the user in, serves the page, and passes /api on to Index in its sandbox."""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from urllib.parse import parse_qs

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.datastructures import Headers, MutableHeaders

from auth import COOKIE, SESSION, WINDOW, Config, ConfigError, Tries, matches, session, signed_in
from cloud import Cloud
from lifecycle import Lifecycle, Server, Unavailable

log = logging.getLogger("gateway")

LONGEST = 770  # seconds; Vercel cuts a request off after 800, and the page picks a reply up again by itself
MAX_BODY = 4_500_000  # Vercel's own limit
# Exactly what Index's routes look like. Without dots, percent signs and double slashes there is nothing to normalise.
PATH = re.compile(rb"/api(/[A-Za-z0-9_-]+)+")
QUERY = re.compile(rb"[!\"$-~]*")  # printable, and no #
CALLBACK = "/api/apps/sign-in/callback"
PRIVATE = ("backup", "idle", "quit")  # for the gateway itself
TYPES = ("application/json", "application/x-ndjson")
METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"]

PAGE_CSP = (  # the same as in backend/api/app.py
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
LOGIN_CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
LOGIN = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in to Index</title>
<style>
  :root { color-scheme: light dark; font: 16px/1.5 system-ui, sans-serif }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: light-dark(#fff, #161616); color: light-dark(#1b1b1b, #ececec) }
  form { width: min(20rem, calc(100vw - 3rem)); display: grid; gap: .75rem }
  h1 { font-size: 1.25rem; font-weight: 600; margin: 0 0 .5rem }
  label { font-size: .875rem }
  input, button { font: inherit; padding: .625rem .75rem; border-radius: .5rem; border: 1px solid light-dark(#8a8a8a, #6f6f6f); background: transparent; color: inherit }
  button { background: light-dark(#1b1b1b, #ececec); color: light-dark(#fff, #161616); border-color: transparent; cursor: pointer }
  :focus-visible { outline: 2px solid light-dark(#1b1b1b, #ececec); outline-offset: 2px }
  p { margin: 0; font-size: .875rem; color: light-dark(#b3261e, #ff9d94) }
</style>
<form method="post" action="/login">
  <h1>Sign in to Index</h1>
  <label for="password">Password</label>
  <input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
  <!--error-->
  <button>Sign in</button>
</form>
</html>
"""


# Where an app's sign-in page sends the user back to, with a code in the address. This request comes from another site,
# so it carries no session. The page does nothing with the code but hand it to Index from here, where it has one.
SIGNED_IN_SCRIPT = """
const say = (text) => { document.querySelector('p').textContent = text }
const { pathname: path, search } = location
history.replaceState(null, '', path)
const browser = localStorage.getItem('app-sign-in') ?? ''
localStorage.removeItem('app-sign-in')
const send = async (until) => {
  const res = await fetch('CALLBACK', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ browser, path, query: search.slice(1) }),
  })
  const { state, detail } = await res.json()
  if (res.status === 503 && detail !== 'Index is asleep' && Date.now() < until) {
    await new Promise((done) => setTimeout(done, 1000 * (Number(res.headers.get('Retry-After')) || 2)))
    return send(until)
  }
  if (res.status === 401) return say('Sign in to Index, then connect the app again.')
  say({
    connected: 'The app is connected. You can close this tab.',
    cancelled: "The app wasn't connected. You can close this tab.",
  }[state] ?? "Signing in didn't work. Go back to Index and try again.")
}
send(Date.now() + 60000).catch(() => say("Index can't be reached. Go back to Index and try again."))
""".replace("CALLBACK", CALLBACK)
SIGNED_IN_STYLE = """
  :root { color-scheme: light dark; font: 16px/1.5 system-ui, sans-serif }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: light-dark(#fff, #161616); color: light-dark(#1b1b1b, #ececec) }
  p { margin: 1.5rem }
"""
SIGNED_IN = f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Index</title>
<link rel="icon" href="data:,">
<style>{SIGNED_IN_STYLE}</style>
<p role="status">Connecting the app</p>
<noscript>Turn on JavaScript for this page, then connect the app again.</noscript>
<script>{SIGNED_IN_SCRIPT}</script>
</html>
"""


def _hash(text: str) -> str:
    return f"'sha256-{base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()}'"


SIGNED_IN_HEADERS = {
    "Content-Security-Policy": (
        f"default-src 'none'; script-src {_hash(SIGNED_IN_SCRIPT)}; style-src {_hash(SIGNED_IN_STYLE)}; connect-src 'self'; "
        "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "Referrer-Policy": "no-referrer",  # the address holds the code
}


class TooLarge(Exception):
    pass


def refuse(status: int, detail: str, retry: int | None = None) -> JSONResponse:
    return JSONResponse({"detail": detail}, status, headers={"Retry-After": str(retry)} if retry else None)


def login_page(error: str = "", status: int = 200) -> HTMLResponse:
    text = f'<p role="alert">{error}</p>' if error else ""
    return HTMLResponse(LOGIN.replace("<!--error-->", text), status, {"Content-Security-Policy": LOGIN_CSP})


class Guard:
    """Comes before every route: refuses requests for another address, and changes that another site asks for."""

    def __init__(self, app, config: Config | None):
        self.app, self.config = app, config

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def answer(message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Strict-Transport-Security"] = "max-age=31536000"
                headers["X-Content-Type-Options"] = "nosniff"
                headers.setdefault("Referrer-Policy", "same-origin")  # with no-referrer, the login form would send "Origin: null"
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        headers = Headers(scope=scope)
        if not self.config:
            app = refuse(503, "This Index isn't set up yet")
        elif scope["path"] != "/cron" and headers.get("host") != self.config.host:  # Vercel calls /cron by another name
            app = refuse(421, "This address isn't the one Index is set up for")
        elif scope["method"] not in ("GET", "HEAD") and headers.getlist("origin") != [self.config.origin]:
            app = refuse(403, "This request came from another site")
        else:
            app = self.app
        await app(scope, receive, answer)


def load_page(dist: Path) -> tuple[str, dict[str, Path]]:
    html = (dist / "index.html").read_text(encoding="utf-8")
    if html.count("<head>") != 1:
        raise ConfigError("The page has no head to mark it as hosted in")
    assets = {f"/{p.relative_to(dist).as_posix()}": p for p in (dist / "assets").rglob("*") if p.is_file()}
    return html.replace("<head>", '<head><meta name="index-hosted" content="true">'), assets


def create_app(env: Mapping[str, str], cloud: Cloud, dist: Path) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its info lines hold the sandbox's address
    try:
        config = Config.read(env)
        page, assets = load_page(dist)
    except (ConfigError, OSError) as e:
        log.error("Refusing every request: %s", e if isinstance(e, ConfigError) else "the page isn't built")
        app.add_middleware(Guard, config=None)
        return app
    app.add_middleware(Guard, config=config)
    http = httpx.AsyncClient(
        trust_env=False, follow_redirects=False, timeout=httpx.Timeout(10, read=None),
        limits=httpx.Limits(max_connections=None), headers={"User-Agent": "index-gateway", "Accept-Encoding": "identity"},
    )
    index, tries = Lifecycle(config, cloud, http), Tries(config, cloud)

    def known(request: Request) -> bool:
        return signed_in(config, request.cookies.get(COOKIE))

    async def body(request: Request, limit: int) -> AsyncIterator[bytes]:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise TooLarge
            yield chunk

    # Sign-in

    @app.get("/login")
    def show_login(request: Request) -> Response:
        return RedirectResponse("/", 303) if known(request) else login_page()

    @app.post("/login")
    async def login(request: Request) -> Response:
        try:
            form = parse_qs(b"".join([part async for part in body(request, 4000)]).decode("utf-8", "replace"))
        except TooLarge:
            return login_page("That password is too long.", 413)
        # Set by Vercel, which drops one that the client sends.
        address = request.headers.get("x-vercel-forwarded-for", "").split(",")[0].strip() or "unknown"
        try:
            if not await tries.allowed(address):
                full = login_page(f"Too many wrong passwords. Try again in {WINDOW // 60} minutes.", 429)
                full.headers["Retry-After"] = str(WINDOW)
                return full
            if not await asyncio.to_thread(matches, form.get("password", [""])[0], config.password_hash):
                return login_page("That password isn't right.", 401)
            await tries.clear(address)
        except Exception as e:  # noqa: BLE001 - without the count, no password may be tried
            log.error("Signing in failed: %s", type(e).__name__)
            return login_page("Signing in doesn't work right now. Try again in a minute.", 503)
        response = RedirectResponse("/", 303)
        response.set_cookie(COOKIE, session(config), max_age=SESSION, path="/", secure=True, httponly=True, samesite="strict")
        return response

    @app.post("/logout")
    def logout() -> Response:
        response = RedirectResponse("/login", 303)
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return response

    @app.get("/cron")
    async def cron(request: Request) -> Response:
        sent = request.headers.get("authorization", "")
        if not hmac.compare_digest(sent.encode("utf-8", "replace"), f"Bearer {config.cron_secret}".encode()):
            return refuse(401, "Not authorized")
        try:
            cloud.use(request.headers)
            await tries.tidy()
            return JSONResponse({"did": await index.tick()})
        except Unavailable:
            return JSONResponse({"did": "waiting"})
        except Exception as e:  # noqa: BLE001 - the next minute tries again; the message may hold the sandbox's address
            log.error("The minute's check failed: %s", type(e).__name__)
            return refuse(500, "The check failed")

    @app.get("/oauth/{issuer}/callback")
    def after_sign_in(issuer: str) -> Response:
        if not re.fullmatch(r"[0-9a-f]{32}", issuer):
            return refuse(404, "Not found")
        return HTMLResponse(SIGNED_IN, headers=SIGNED_IN_HEADERS)

    # Everything else needs a session

    @app.api_route("/{path:path}", methods=METHODS)
    async def rest(request: Request) -> Response:
        path = request.scope["path"]
        if not known(request):
            return RedirectResponse("/login", 303) if path == "/" else refuse(401, "Not authorized")
        if path == "/api" or path.startswith("/api/"):
            return await proxy(request)
        if request.method in ("GET", "HEAD"):
            if path == "/":
                return HTMLResponse(page, headers={"Content-Security-Policy": PAGE_CSP})
            if path in assets:
                return FileResponse(assets[path], headers={"Cache-Control": "private, max-age=3600"})
        return refuse(404, "Not found")

    async def proxy(request: Request) -> Response:
        ends = asyncio.get_running_loop().time() + LONGEST
        path = request.scope.get("raw_path") or request.scope["path"].encode()
        query = request.scope.get("query_string", b"")
        if not PATH.fullmatch(path) or not QUERY.fullmatch(query) or path.split(b"/")[2].decode() in PRIVATE:
            return refuse(404, "Not found")
        if request.method == "HEAD":
            return refuse(405, "Method not allowed")
        reading = request.method == "GET"
        try:
            cloud.use(request.headers)  # only now that the user is known: the SDK keeps what it is given for later requests
            # An open page asks for news every few seconds. That alone must not wake Index, or it would never sleep.
            # Nor may the end of an app's sign-in: any site can open that page, and Index forgets sign-ins when it sleeps.
            wake = request.headers.get("x-index-wake") == "1" if reading else path != CALLBACK.encode()
            server = await index.ready(wake=wake)
        except Unavailable as e:
            return refuse(503, "Index is waking up" if e.waking else "Index is asleep", 2)
        except Exception as e:  # noqa: BLE001 - the message may hold the sandbox's address
            log.error("Index can't be reached: %s", type(e).__name__)
            return refuse(503, "Index can't be reached right now", 10)
        try:
            return await forward(request, server, path, query, ends)
        except TooLarge:
            return refuse(413, "That is too long to send")
        except (httpx.ConnectError, httpx.ConnectTimeout):  # so it hasn't seen the request
            index.forget()
            return refuse(503, "Index is waking up", 2)
        except httpx.HTTPError:
            return lost(reading)

    def lost(reading: bool) -> Response:
        index.forget()
        if reading:
            return refuse(503, "Index is waking up", 2)
        return refuse(502, "Index stopped before it answered. Check whether it worked before you try again.")

    async def forward(request: Request, server: Server, path: bytes, query: bytes, ends: float) -> Response:
        url = httpx.URL(server.url).copy_with(raw_path=path + (b"?" + query if query else b""))
        sent = {name: request.headers[name] for name in ("accept", "content-type") if name in request.headers}
        upstream = await http.send(
            http.build_request(
                request.method, url, headers={**sent, "X-Index-Token": server.token},
                content=None if request.method == "GET" else body(request, MAX_BODY),
            ), stream=True,
        )
        kind = upstream.headers.get("content-type", "").split(";")[0].strip().lower()
        if upstream.status_code != 200 or kind not in TYPES:
            try:
                return await problem(request, upstream)
            finally:
                await upstream.aclose()

        async def answer() -> AsyncIterator[bytes]:
            parts = upstream.aiter_bytes()
            loop = asyncio.get_running_loop()
            try:
                while (left := ends - loop.time()) > 0:
                    try:
                        yield await asyncio.wait_for(anext(parts), left)
                    except StopAsyncIteration:
                        return
                    except (TimeoutError, httpx.HTTPError):
                        break
                if kind != "application/x-ndjson":  # an event stream may end anywhere, but half a JSON answer is an error
                    raise ConnectionError("The answer was cut off")
            finally:
                await upstream.aclose()

        return StreamingResponse(answer(), media_type=kind)

    async def problem(request: Request, upstream: httpx.Response) -> Response:
        """Index's own error, which is JSON with a `detail`. Any other is from Vercel, because Index doesn't run."""
        text = b""
        async for part in upstream.aiter_bytes():
            text += part
            if len(text) > 100_000:
                break
        try:
            detail = json.loads(text)["detail"]
        except (ValueError, KeyError, TypeError):
            detail = None
        if upstream.status_code in (401, 410):  # the token is from an earlier start, or the sandbox is stopped
            index.forget()
            return refuse(503, "Index is waking up", 2)
        if 400 <= upstream.status_code < 600 and detail is not None:
            return refuse(upstream.status_code, detail)
        if upstream.status_code == 500:
            return refuse(500, "Something went wrong in Index")
        return lost(request.method == "GET")

    app.state.index = index
    return app
