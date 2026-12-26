"""An app that needs a sign-in: an MCP server and its authorization server in one, on a loopback port."""

import base64
import hashlib
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from mcp.server import MCPServer


class FakeApp:
    def __init__(self, pages: str = "https://sign-in.example.com"):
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
            return "37 lamps"

        inner = mcp.streamable_http_app()
        app = FastAPI(lifespan=lambda _: inner.router.lifespan_context(inner))

        @app.middleware("http")
        async def check(request: Request, call_next):
            where = f'Bearer resource_metadata="{self.origin}/.well-known/oauth-protected-resource/mcp"'
            if request.url.path == "/mcp" and request.headers.get("authorization", "").removeprefix("Bearer ") not in self.access:
                return JSONResponse({"error": "invalid_token"}, 401, {"WWW-Authenticate": where})
            if self.wants_more and b"tools/call" in await request.body():
                return JSONResponse({"error": "insufficient_scope"}, 403, {"WWW-Authenticate": f'{where}, error="insufficient_scope", scope="lamps:read"'})
            return await call_next(request)

        @app.get("/.well-known/oauth-protected-resource/mcp")
        def resource():
            return {"resource": self.url, "authorization_servers": [self.origin]}

        @app.get("/.well-known/oauth-authorization-server")
        def metadata():
            return {
                "issuer": self.origin, "authorization_endpoint": self.authorize_url, "token_endpoint": f"{self.origin}/token",
                "revocation_endpoint": f"{self.origin}/revoke",
                **({} if self.closed else {"registration_endpoint": f"{self.origin}/register"}),
                "response_types_supported": ["code"], "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["none"],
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
            if form["grant_type"] == "refresh_token":
                ok = form["refresh_token"] in self.refresh
                self.refresh.discard(form.get("refresh_token"))
            else:
                asked = self.codes.pop(form["code"], None)
                digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).decode().rstrip("=")
                ok = asked and digest == asked["code_challenge"] and form["redirect_uri"] == asked["redirect_uri"]
            if not ok:
                return JSONResponse({"error": "invalid_grant"}, 400)
            access, refresh = f"access-{secrets.token_hex(8)}", f"refresh-{secrets.token_hex(8)}"
            self.access.add(access)
            self.refresh.add(refresh)
            return {"access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": self.lifetime}

        @app.post("/revoke")
        async def revoke(request: Request):
            self.revoked.append(parse_qs((await request.body()).decode())["token"][0])
            return {}

        app.mount("/", inner)
        return app

    def agree(self, url: str, **change) -> str:
        """Where the browser is sent once the user agrees at the sign-in page `url`. None removes a value."""
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        code = f"code-{secrets.token_hex(8)}"
        self.codes[code] = asked
        answer = {"code": code, "state": asked["state"], "iss": self.origin, **change}
        return f"{asked['redirect_uri']}?{urlencode({k: v for k, v in answer.items() if v is not None})}"
