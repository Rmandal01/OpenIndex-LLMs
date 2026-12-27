"""The public side of a hosted Index: signs the user in, serves the page, and passes /api on to Index in its sandbox."""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Coroutine, Mapping
from html import escape
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path
from urllib.parse import parse_qs

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.datastructures import Headers, MutableHeaders

from auth import COOKIE, SESSION, WINDOW, Config, ConfigError, Tries, matches, session, signed_in
from cloud import Cloud
from lifecycle import CHECK, DAILY, DAY, OPEN, Lifecycle, Server, Spent, Unavailable
from people import NOBODY, People, key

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
PRIVACY = Path(__file__).parent / "privacy.html"  # a whole page, without scripts
LOGIN = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in to Index</title>
<style>
  :root { color-scheme: light dark; font-family: 'Geist Variable', Geist, system-ui, sans-serif }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; font-size: .875rem; line-height: 1.5; background: light-dark(#f5f5f5, #101010); color: light-dark(#101010, #f5f5f5) }
  form { width: min(20rem, calc(100vw - 3rem)); display: grid; grid-template-columns: minmax(0, 1fr); gap: .5rem }
  h1 { font-size: 1.5rem; line-height: 1.3; font-weight: 600; letter-spacing: -.025em; margin: 0 0 1rem }
  label { font-weight: 500 }
  input, button { box-sizing: border-box; height: 2.75rem; font: inherit; color: inherit }
  input { font-size: max(1rem, 16px); padding: 0 .75rem; border-radius: 8px; border: 1px solid light-dark(#878787, #666); background: transparent; margin-bottom: .5rem }
  button { border: 0; border-radius: 999px; background: light-dark(#101010, #f5f5f5); color: light-dark(#f5f5f5, #101010); margin-top: .5rem; cursor: pointer }
  :focus-visible { outline: 2px solid light-dark(#5e5e5e, #a3a3a3); outline-offset: 2px }
  p { margin: 0; color: light-dark(#b3261e, #ff9d94) }
  small { font-size: .75rem; margin-top: -.375rem; color: light-dark(#5e5e5e, #a3a3a3) }
  a { color: inherit }
</style>
<form method="post" action="/login">
  <h1>Sign in to Index</h1>
  <label for="name">Name from your invitation</label>
  <small id="hint">Leave this empty if this Index is your own</small>
  <input id="name" name="name" aria-describedby="hint" autocomplete="username" autocapitalize="none" spellcheck="false" autofocus>
  <label for="password">Password</label>
  <input id="password" name="password" type="password" autocomplete="current-password" required>
  <!--error-->
  <button>Sign in</button>
  <!--privacy-->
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


SPENT = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Index</title>
<link rel="icon" href="data:,">
<style>STYLE</style>
<p>TEXT</p>
</html>
""".replace("STYLE", SIGNED_IN_STYLE)


def spent() -> str:
    hours = int((DAY - time.time() % DAY) // 3600) + 1
    return (
        f"You've used Index for {DAILY // 3600} hours today, which is the limit for invited people. "
        f"You can use it again in {hours} hour{'s' * (hours > 1)}, and your routines wait until then."
    )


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


def privacy_page() -> str | None:
    text = PRIVACY.read_text(encoding="utf-8") if PRIVACY.exists() else "[["
    return None if "[[" in text else text  # which marks what is still open in a draft


def login_page(error: str = "", status: int = 200, name: str = "") -> HTMLResponse:
    text = f'<p role="alert">{error}</p>' if error else ""
    page = LOGIN.replace("<!--error-->", text).replace('name="name"', f'name="name" value="{escape(name)}"')
    if name:  # so only the password is left to type
        page = page.replace(" autofocus>", ">").replace('id="password"', 'id="password" autofocus')
    if privacy_page():
        page = page.replace("<!--privacy-->", '<a href="/privacy">What happens with your data</a>')
    return HTMLResponse(page, status, {"Content-Security-Policy": LOGIN_CSP})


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
        scope["afterwards"] = []
        try:
            await app(scope, receive, answer)
        finally:
            for do in scope["afterwards"]:
                do()


def load_page(dist: Path) -> tuple[str, dict[str, Path]]:
    html = (dist / "index.html").read_text(encoding="utf-8")
    if html.count("<head>") != 1:
        raise ConfigError("The page has no head to mark it as hosted in")
    assets = {f"/{p.relative_to(dist).as_posix()}": p for p in (dist / "assets").rglob("*") if p.is_file()}
    return html.replace("<head>", '<head><meta name="index-hosted" content="true">'), assets


def create_app(env: Mapping[str, str], cloud: Cloud, dist: Path) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    for name in ("httpx", "httpx2"):  # the second is the vercel package's
        logging.getLogger(name).setLevel(logging.WARNING)  # the info lines hold sandboxes' addresses, friends' ids and names of stored files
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
        # One sandbox could set a cookie for the domain it shares with the others, and it would be sent to them.
        cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
    )
    tries, people = Tries(config, cloud), People(cloud)
    indexes = {"": Lifecycle(config, cloud, http)}  # by the person's id; the owner has none

    def index_of(whose: Config) -> Lifecycle:
        if whose.id not in indexes:
            indexes[whose.id] = Lifecycle(whose, cloud.person(whose.id), http)
        return indexes[whose.id]

    async def known(request: Request) -> Config | None:
        """Whose session this is. Raises if a friend's record can't be read; the owner's sign-in needs none."""
        cookie = request.cookies.get(COOKIE) or ""
        mine = config
        if cookie.count(".") == 2:
            if not (person := await people.get(cookie.partition(".")[0])):
                return None
            mine = config.of(person.id, person.password_hash, person.name)
        return mine if signed_in(mine, cookie) else None

    async def still_known(request: Request) -> bool:
        try:
            return await known(request) is not None
        except Exception as e:  # noqa: BLE001 - a friend who may have been removed
            log.error("The people can't be read: %s", type(e).__name__)
            return False

    async def body(request: Request, limit: int) -> AsyncIterator[bytes]:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise TooLarge
            yield chunk

    # Sign-in

    @app.get("/login")
    async def show_login(request: Request) -> Response:
        return RedirectResponse("/", 303) if await still_known(request) else login_page()

    @app.post("/login")
    async def login(request: Request) -> Response:
        try:
            form = parse_qs(b"".join([part async for part in body(request, 4000)]).decode("utf-8", "replace"))
        except TooLarge:
            return login_page("That password is too long.", 413)
        name = form.get("name", [""])[0]
        # Set by Vercel, which drops one that the client sends.
        address = request.headers.get("x-vercel-forwarded-for", "").split(",")[0].strip() or "unknown"
        try:
            account = key(name)  # empty for the owner
            if not await tries.allowed(address, account):
                full = login_page(f"Too many wrong passwords. Try again in {WINDOW // 60} minutes.", 429, name)
                full.headers["Retry-After"] = str(WINDOW)
                return full
            mine = config
            if account:
                person = await people.named(account) or NOBODY  # as slow for a name nobody has
                mine = config.of(person.id, person.password_hash)
            if not await asyncio.to_thread(matches, form.get("password", [""])[0], mine.password_hash):
                return login_page("That name or password isn't right. If you were invited, use the name from your invitation.", 401, name)
            await tries.clear(address, account)
        except Exception as e:  # noqa: BLE001 - without the count, no password may be tried
            log.error("Signing in failed: %s", type(e).__name__)
            return login_page("Signing in doesn't work right now. Try again in a minute.", 503, name)
        response = RedirectResponse("/", 303)
        response.set_cookie(COOKIE, session(mine), max_age=SESSION, path="/", secure=True, httponly=True, samesite="strict")
        return response

    @app.get("/privacy")
    def privacy() -> Response:
        if not (text := privacy_page()):
            return refuse(404, "Not found")
        return HTMLResponse(text, headers={"Content-Security-Policy": LOGIN_CSP})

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
        except ValueError:
            return refuse(500, "The check failed")
        # All at once, so nobody waits for another's Index. There are never more than people.MOST friends.
        owner, _, others = await asyncio.gather(
            checked("the owner", index_of(config).tick()), checked("old tries", tries.tidy()), checked("the friends", check_friends()),
        )
        if owner == "failed":
            return refuse(500, "The check failed")
        return JSONResponse({"did": owner, "others": others}, 500 if "failed" in (others, *others) else 200)

    async def checked[T](whose: str, check: Coroutine[None, None, T]) -> T | str:
        try:
            async with asyncio.timeout(CHECK + 60):
                return await check
        except Unavailable:
            return "waiting"
        except Exception as e:  # noqa: BLE001 - the next minute tries again; the message may hold the sandbox's address
            log.error("The minute's check of %s failed: %s", whose, type(e).__name__)
            return "failed"

    async def check_friends() -> list[str]:
        there = await people.look()
        if not there.people and not there.leaving:
            return []
        stored: dict[str, list[str]] = {}
        for s in await cloud.names("person/"):
            _, id, name = s.name.split("/", 2)
            stored.setdefault(id, []).append(name)
        return await asyncio.gather(
            *(checked(id, index_of(config.of(id, name=person.name)).check(stored.get(id, []))) for id, person in there.people.items() if person),
            *(checked(id, disconnect(id)) for id in there.leaving),
        )

    async def disconnect(id: str) -> str:
        await index_of(config.of(id)).disconnect()
        await people.note_disconnected(id)
        return "disconnected"

    @app.get("/oauth/{issuer}/callback")
    def after_sign_in(issuer: str) -> Response:
        if not re.fullmatch(r"[0-9a-f]{32}", issuer):
            return refuse(404, "Not found")
        return HTMLResponse(SIGNED_IN, headers=SIGNED_IN_HEADERS)

    # Everything else needs a session

    @app.api_route("/{path:path}", methods=METHODS)
    async def rest(request: Request) -> Response:
        path = request.scope["path"]
        try:
            mine = await known(request)
        except Exception as e:  # noqa: BLE001 - whether this friend may still sign in isn't known
            log.error("The people can't be read: %s", type(e).__name__)
            return refuse(503, "Index can't be reached right now", 10)
        if not mine:
            return RedirectResponse("/login", 303) if path == "/" else refuse(401, "Not authorized")
        index = index_of(mine)
        if path == "/api" or path.startswith("/api/"):
            if mine.id:
                if index.open >= OPEN:
                    return refuse(429, "Index is doing too much at once. Close some of its tabs or try again in a moment.")
                index.open += 1
                request.scope["afterwards"].append(lambda: setattr(index, "open", index.open - 1))
            return await proxy(request, index)
        if request.method in ("GET", "HEAD"):
            if path == "/":
                if mine.id and await used_up(request, index):
                    return HTMLResponse(SPENT.replace("TEXT", spent()), 429, {"Content-Security-Policy": LOGIN_CSP})
                return HTMLResponse(page, headers={"Content-Security-Policy": PAGE_CSP})
            if path in assets:
                return FileResponse(assets[path], headers={"Cache-Control": "private, max-age=3600"})
        return refuse(404, "Not found")

    async def used_up(request: Request, index: Lifecycle) -> bool:
        try:
            cloud.use(request.headers)
            return await index.over() >= 0
        except Exception as e:  # noqa: BLE001 - the page itself says what doesn't work
            log.error("The time a friend used can't be read: %s", type(e).__name__)
            return False

    async def proxy(request: Request, index: Lifecycle) -> Response:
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
        except Spent:
            return refuse(429, spent())
        except Unavailable as e:
            return refuse(503, "Index is waking up" if e.waking else "Index is asleep", 2)
        except Exception as e:  # noqa: BLE001 - the message may hold the sandbox's address
            log.error("Index can't be reached: %s", type(e).__name__)
            return refuse(503, "Index can't be reached right now", 10)
        try:
            return await forward(request, index, server, path, query, ends)
        except TooLarge:
            return refuse(413, "That is too long to send")
        except (httpx.ConnectError, httpx.ConnectTimeout):  # so it hasn't seen the request
            index.forget()
            return refuse(503, "Index is waking up", 2)
        except httpx.HTTPError:
            return lost(index, reading)

    def lost(index: Lifecycle, reading: bool) -> Response:
        index.forget()
        if reading:
            return refuse(503, "Index is waking up", 2)
        return refuse(502, "Index stopped before it answered. Check whether it worked before you try again.")

    async def forward(request: Request, index: Lifecycle, server: Server, path: bytes, query: bytes, ends: float) -> Response:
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
                return await problem(request, index, upstream)
            finally:
                await upstream.aclose()

        async def answer() -> AsyncIterator[bytes]:
            parts = upstream.aiter_bytes()
            loop = asyncio.get_running_loop()
            try:
                while (left := ends - loop.time()) > 0:
                    try:
                        part = await asyncio.wait_for(anext(parts), left)
                    except StopAsyncIteration:
                        return
                    except (TimeoutError, httpx.HTTPError):
                        break
                    if index.config.id and not await still_known(request):  # removed, or with a new password
                        break
                    yield part
                if kind != "application/x-ndjson":  # an event stream may end anywhere, but half a JSON answer is an error
                    raise ConnectionError("The answer was cut off")
            finally:
                await upstream.aclose()

        return StreamingResponse(answer(), media_type=kind)

    async def problem(request: Request, index: Lifecycle, upstream: httpx.Response) -> Response:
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
        return lost(index, request.method == "GET")

    return app
