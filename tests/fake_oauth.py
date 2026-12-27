"""An app that needs a sign-in: an MCP server and its authorization server in one, on a loopback port."""

import asyncio
import base64
import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from mcp.server import MCPServer


@dataclass
class GoogleClient:
    id: str = "123-abc.apps.googleusercontent.com"
    secret: str = "made-up-secret"


class FakeApp:
    def __init__(self, pages: str = "https://sign-in.example.com", google: "GoogleClient | None" = None, shares: "FakeApp | None" = None):
        self.user = "ann"  # who agrees at the sign-in page
        self.belongs: dict[str, str] = {}  # each token's user
        self.rights: dict[str, list[str]] = {}  # each token's scopes, at Google
        self.leaves_out: set[str] = set()  # the permissions that the user doesn't tick
        self.silent = False  # whether a renewal doesn't name the rights
        self.moved_to: str | None = None  # where the server sends every request to
        self.headers_seen: list[str] = []  # the `Authorization` of each request to the server
        self.used: list[str] = []  # the tokens of the calls, at Google
        self.google = google  # acts like one of Google's servers, for a client that was made by hand
        self.signs_in = shares or self  # the app whose sign-in server this one uses too
        self.metadata_for_call: dict | None = None  # what the odd address in Google's 401 leads to, if anything
        self.loses_answer: str | None = None  # how a call ends that was carried out: "500", "cut", "nonsense" or "slow"
        self.carried_out = 0
        self.refuses_call: tuple[int, dict] | None = None  # its answer to a call with a good token
        self.token_forms: list[dict] = []
        self.on_revoke = lambda: None
        self.pages = pages  # where the sign-in page is; only a browser goes there
        self.codes: dict[str, dict] = {}
        self.access: set[str] = set()
        self.refresh: set[str] = set()
        self.registered: list[dict] = []
        self.asked: list[str] = []  # the grant type of each token request
        self.lifetime = 3600
        self.issuer_in_answer = True
        self.authorize_url = f"{pages}/authorize"
        self.revoked: list[str] = []
        self.wants_more = False  # rights, for the tool
        self.closed = False  # whether programs can't register at all
        self.refusal: tuple[int, dict] | None = None  # its answer to a program that registers
        self.server = uvicorn.Server(uvicorn.Config(self.app(), host="127.0.0.1", port=0, log_level="error", timeout_graceful_shutdown=1))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        while not self.server.started:
            assert self.thread.is_alive()
            time.sleep(0.01)
        self.origin = f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}"
        self.url = f"{self.origin}/mcp"

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(5)

    def app(self):
        mcp = MCPServer("lamps")

        @mcp.tool()
        def lamps() -> str:
            """How many lamps there are."""
            self.carried_out += 1
            return "37 lamps"

        inner = mcp.streamable_http_app()
        app = FastAPI(lifespan=lambda _: inner.router.lifespan_context(inner))

        async def google(request: Request, call_next):
            """Anyone may open the server and list its tools. Only a call or a wrong token gets a 401."""
            body = await request.body()
            calls, token = b'"tools/call"' in body, request.headers.get("authorization")
            if calls or token:
                if not token or token.removeprefix("Bearer ") not in self.signs_in.access:
                    where = f'Bearer resource_metadata="{self.origin}/.well-known/oauth-protected-resource/lamps"'
                    return JSONResponse({"jsonrpc": "2.0", "id": 1, "result": {"content": [], "isError": True}}, 401, {"WWW-Authenticate": where})
            if calls:
                self.used.append(token.removeprefix("Bearer "))
            if calls and self.refuses_call:
                status, answer = self.refuses_call
                return JSONResponse({"jsonrpc": "2.0", "id": json.loads(body)["id"], **answer}, status)
            if calls and self.wants_more:  # it names every scope that would do
                more = 'Bearer error="insufficient_scope", scope="everything lamps:read"'
                return JSONResponse({"error": "insufficient_scope"}, 403, {"WWW-Authenticate": more})
            return await call_next(request)

        @app.get("/.well-known/oauth-protected-resource/lamps")
        def odd():
            return self.metadata_for_call or JSONResponse({}, 404)

        @app.middleware("http")
        async def check(request: Request, call_next):
            if request.url.path == "/mcp" and (sent := request.headers.get("authorization")):
                self.headers_seen.append(sent)
            if request.url.path == "/mcp" and self.moved_to:
                return RedirectResponse(self.moved_to, 307)
            if self.loses_answer and request.url.path == "/mcp" and b'"tools/call"' in await request.body():
                await anext((await call_next(request)).body_iterator, None)
                if self.loses_answer == "slow":
                    await asyncio.sleep(2)
                if self.loses_answer == "cut":
                    return Response("{", 200, {"Content-Length": "100", "Content-Type": "application/json"})
                return Response("Oops", 200 if self.loses_answer == "nonsense" else 500, media_type="application/json")
            if self.google and request.url.path == "/mcp":
                return await google(request, call_next)
            where = f'Bearer resource_metadata="{self.origin}/.well-known/oauth-protected-resource/mcp"'
            if request.url.path == "/mcp" and request.headers.get("authorization", "").removeprefix("Bearer ") not in self.access:
                return JSONResponse({"error": "invalid_token"}, 401, {"WWW-Authenticate": where})
            if self.wants_more and b"tools/call" in await request.body():
                return JSONResponse({"error": "insufficient_scope"}, 403, {"WWW-Authenticate": f'{where}, error="insufficient_scope", scope="lamps:read"'})
            return await call_next(request)

        @app.get("/.well-known/oauth-protected-resource/mcp")
        def resource():
            return {"resource": self.url, "authorization_servers": [self.signs_in.origin + "/" * bool(self.google)]}

        @app.get("/.well-known/oauth-authorization-server")
        def metadata():
            return {
                "issuer": self.origin, "authorization_endpoint": self.authorize_url, "token_endpoint": f"{self.origin}/token",
                "revocation_endpoint": f"{self.origin}/revoke",
                **({} if self.closed else {"registration_endpoint": f"{self.origin}/register"}),
                "response_types_supported": ["code"], "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic"] if self.google else ["none"],
                "authorization_response_iss_parameter_supported": self.issuer_in_answer,
            }

        @app.post("/register")
        async def register(request: Request):
            if self.refusal:
                return JSONResponse(self.refusal[1], self.refusal[0])
            self.registered.append(await request.json())
            return JSONResponse({**self.registered[-1], "client_id": f"client-{len(self.registered)}"}, 201)

        @app.get("/authorize")
        def authorize(request: Request):
            """The user agrees at once."""
            return RedirectResponse(self.agree(str(request.url)), 302)

        @app.post("/token")
        async def token(request: Request):
            form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
            self.asked.append(form["grant_type"])
            self.token_forms.append(form)
            if self.google and (form.get("client_id"), form.get("client_secret")) != (self.google.id, self.google.secret):
                return JSONResponse({"error": "invalid_client", "error_description": "The provided client secret is invalid."}, 401)
            if form["grant_type"] == "refresh_token":
                ok = form["refresh_token"] in self.refresh
                if not self.google:
                    self.refresh.discard(form.get("refresh_token"))
            else:
                asked = self.codes.pop(form["code"], None)
                digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
                ok = asked and digest == asked["code_challenge"] and form["redirect_uri"] == asked["redirect_uri"]
            if not ok:
                return JSONResponse({"error": "invalid_grant"}, 400)
            if self.google and form["grant_type"] == "refresh_token":  # which stays the same
                self.access.add(access := f"access-{secrets.token_hex(8)}")
                self.belongs[access] = self.belongs[form["refresh_token"]]
                all_rights = self.rights[form["refresh_token"]]
                self.rights[access] = [s for s in form.get("scope", " ".join(all_rights)).split() if s in all_rights]
                named = {} if self.silent else {"scope": " ".join(self.rights[access])}
                return {"access_token": access, "token_type": "Bearer", "expires_in": self.lifetime, **named}
            access, refresh = f"access-{secrets.token_hex(8)}", f"refresh-{secrets.token_hex(8)}"
            self.belongs |= dict.fromkeys((access, refresh), asked["user"] if form["grant_type"] == "authorization_code" else self.user)
            self.access.add(access)
            self.refresh.add(refresh)
            answer = {"access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": self.lifetime}
            if self.google:
                self.rights[access] = self.rights[refresh] = [s for s in asked["scope"].split() if s not in self.leaves_out]
                answer["scope"] = " ".join(self.rights[access])
            return answer

        @app.post("/revoke")
        async def revoke(request: Request):
            self.revoked.append(parse_qs((await request.body()).decode())["token"][0])
            self.on_revoke()
            if self.google:  # it ends every sign-in of this user with this client
                user = self.belongs[self.revoked[-1]]
                for tokens in (self.access, self.refresh):
                    tokens -= {t for t in tokens if self.belongs[t] == user}
            return {}

        app.mount("/", inner)
        return app

    def agree(self, url: str, **change) -> str:
        """Where the browser is sent once the user agrees at the sign-in page `url`. None removes a value."""
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        code = f"code-{secrets.token_hex(8)}"
        self.codes[code] = {**asked, "user": self.user}
        answer = {"code": code, "state": asked["state"], "iss": self.origin, **change}
        return f"{asked['redirect_uri']}?{urlencode({k: v for k, v in answer.items() if v is not None})}"
