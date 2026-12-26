import asyncio
import random
import secrets
import socket
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from auth import hashed
from cloud import Box, Stored
from people import _save
from gateway import create_app

HOST = "index.example.com"
PASSWORD = "correct horse battery"
ENV = {
    "INDEX_ORIGIN": f"https://{HOST}", "INDEX_PASSWORD_HASH": hashed(PASSWORD), "INDEX_COOKIE_KEY": "c" * 32,
    "INDEX_TOKEN_KEY": "t" * 32, "INDEX_SECRET_KEY": "s" * 32, "CRON_SECRET": "r" * 32,
}


def serve(app, port=0) -> SimpleNamespace:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive()
        time.sleep(0.01)

    def stop() -> None:
        server.should_exit = True
        thread.join(5)

    return SimpleNamespace(url=f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}", stop=stop)


def free_port() -> int:
    """One below those the system gives to connections, so none of the tests' own can take it before it is used."""
    while True:
        try:
            with socket.create_server(("127.0.0.1", port := random.randrange(20000, 30000))):
                return port
        except OSError:
            pass


def fake_index(cloud: "FakeCloud", token: str) -> FastAPI:
    """Stands in for `python -m backend --hosted`."""
    app = FastAPI()

    @app.middleware("http")
    async def authorize(request: Request, call_next):
        cloud.requests.append(SimpleNamespace(
            method=request.method, path=request.scope["raw_path"], query=request.scope["query_string"], headers=dict(request.headers),
        ))
        if request.headers.get("x-index-token") != token:
            return JSONResponse({"detail": "Not authorized"}, 401)
        return await call_next(request)

    @app.get("/api/health")
    def health():
        return {"ok": not cloud.sick}

    @app.get("/api/idle")
    def idle():
        return cloud.idle

    @app.get("/api/backup")
    def backup():
        if cloud.backup is None:
            return JSONResponse({"detail": "disk full"}, 500)
        return Response(cloud.backup, media_type="application/vnd.sqlite3")

    @app.get("/api/whoami")
    def whoami():
        return {"id": cloud.id}

    @app.get("/api/apps")
    def apps():
        return [{"id": a, "url": None if a == "local" else f"https://{a}.{'example.com' if a == 'notion' else 'googleapis.com'}/mcp"} for a in cloud.apps]

    @app.delete("/api/apps/{app}")
    def disconnect(app: str):
        cloud.apps.remove(app)
        return {"access_left": cloud.access_left}

    @app.get("/api/stream")
    async def stream():
        async def lines():
            try:
                for i in range(1000):
                    yield f'{{"n": {i}}}\n'
                    await asyncio.sleep(0.05)
            finally:
                cloud.closed.set()

        return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Set-Cookie": "evil=1"})

    @app.get("/api/html")
    def html():
        return Response(f"<script>{cloud.url}</script>", media_type="text/html")

    @app.get("/api/away")
    def away():
        return Response(status_code=307, headers={"Location": f"{cloud.url}/secret"})

    @app.get("/api/headers")
    def headers():
        return JSONResponse([1], headers={"Set-Cookie": "evil=1", "X-Sandbox": cloud.url, "Clear-Site-Data": "*"})

    @app.get("/api/crash")
    def crash():
        return Response(f"Traceback {cloud.url}", 500, media_type="text/plain")

    @app.post("/api/echo")
    async def echo(request: Request):
        return {"size": len(await request.body())}

    return app


class FakeCloud:
    """A sandbox, and a part of the store. Friends' have the same store below a prefix of their own."""

    def __init__(self, id="", owner=None):
        self.id, self.owner, self.prefix = id, owner or self, f"person/{id}/" if id else ""
        self.friends: dict[str, FakeCloud] = {}
        self.apps, self.access_left, self.slept, self.destroyed = [], False, 0.0, False
        self.port = free_port()  # like a real sandbox, it keeps its address
        self.status, self.url, self.process = "stopped", f"http://127.0.0.1:{self.port}", None
        self.began, self.limit, self.started = time.time(), 3600, None
        self.stored: dict[str, Stored] = owner.stored if owner else {}
        self.data: dict[str, bytes] = owner.data if owner else {}
        self.calls: list = []
        self.starts: list[dict] = []
        self.requests: list = []
        self.idle = {"busy": False, "idle_seconds": 0, "next_run_at": None}
        self.backup: bytes | None = b"SQLite format 3\0" + b"x" * 100
        self.used = 0
        self.sick, self.slow, self.broken = False, 0.0, False
        self.closed = threading.Event()

    def person(self, id):
        assert not self.id
        return self.friends.setdefault(id, FakeCloud(id, self))

    async def awake(self, since):
        return self.slept + (time.time() - max(self.began, since) if self.status == "running" else 0)

    async def destroy(self):
        assert self.id
        self.crash()
        self.status, self.destroyed = "stopped", True

    async def read(self, name):
        return self.data[self.prefix + name]

    def use(self, headers):
        self.used += 1

    async def box(self):
        if self.broken:
            raise RuntimeError(f"no answer from {self.url}")
        if self.status != "running":
            return Box(self.status)
        return Box("running", self.url, self.began, self.began + self.limit)

    async def resume(self):
        assert not self.destroyed
        self.calls.append("resume")
        await asyncio.sleep(self.slow)
        self.status, self.began = "running", time.time()
        return await self.box()

    async def server(self):
        return self.started

    async def start(self, env):
        self.starts.append(dict(env))
        self.started = time.time()
        await asyncio.sleep(self.slow)
        self.process = await asyncio.to_thread(serve, fake_index(self, env["INDEX_TOKEN"]), self.port)

    async def stop(self):
        self.calls.append("stop")
        self.crash()
        self.status = "stopped"

    async def extend(self, seconds):
        self.calls.append(("extend", seconds))
        self.limit += seconds

    async def names(self, prefix):
        return [
            replace(s, name=n.removeprefix(self.prefix))
            for n, s in sorted(self.stored.copy().items()) if n.startswith(self.prefix + prefix)
        ]

    async def add(self, name, data):
        await asyncio.sleep(0)
        name = self.prefix + name
        new = Stored(name, time.time(), secrets.token_hex(4))
        if self.stored.setdefault(name, new) is not new:  # in one step, because every gateway has its own thread
            return None
        self.data[name] = data
        return new.tag

    async def upload(self, name, chunks):
        await self.add(name, b"".join([c async for c in chunks]))

    async def remove(self, names, tag=None):
        for name in [self.prefix + name for name in names]:
            if name in self.stored and tag in (None, self.stored[name].tag):
                del self.stored[name]

    # For the tests

    def crash(self):
        if self.process:
            self.process.stop()
        self.process = self.started = None

    def put(self, name, age=0.0):
        name = self.prefix + name
        self.stored[name] = Stored(name, time.time() - age, secrets.token_hex(4))

    def having(self, prefix):
        return [n.removeprefix(self.prefix) for n in sorted(self.stored) if n.startswith(self.prefix + prefix)]


@pytest.fixture
def cloud():
    cloud = FakeCloud()
    yield cloud
    for x in (cloud, *cloud.friends.values()):
        x.crash()


@pytest.fixture
def dist(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><html><head><title>Index</title></head></html>")
    (tmp_path / "assets" / "app.js").write_text("1")
    (tmp_path / "secret.txt").write_text("secret")
    return tmp_path


@pytest.fixture
def gateway(cloud, dist):
    """Makes a gateway instance; several share one cloud, as on Vercel."""
    running, clients = [], []

    def make(env=ENV):
        running.append(serve(create_app(env, cloud, dist)))
        clients.append(httpx.Client(base_url=running[-1].url, headers={"Host": HOST}, timeout=30, trust_env=False))
        return clients[-1]

    yield make
    for x in clients:
        x.close()
    for x in running:
        x.stop()


ORIGIN = {"Origin": f"https://{HOST}"}


@pytest.fixture
def signed_in(gateway):
    def make(name="", password=PASSWORD, client=None):
        client = client or gateway()
        res = client.post("/login", data={"name": name, "password": password}, headers=ORIGIN)
        assert res.status_code == 303 and res.headers["location"] == "/"
        # The jar keeps Secure cookies from plain HTTP, which these tests use.
        client.headers["Cookie"] = res.headers["set-cookie"].split(";")[0]
        client.headers.update({**ORIGIN, "X-Index-Wake": "1"})
        return client

    return make


@pytest.fixture
def invite(cloud):
    """Makes a friend as people.py does, but without a real sandbox. Their password is their name and "!"."""
    def make(name):
        id = secrets.token_hex(8)
        asyncio.run(_save(cloud, id, name, hashed(name + "!")))
        return cloud.person(id)

    return make


@pytest.fixture
def tick(gateway):
    client = gateway()

    def run():
        res = client.get("/cron", headers={"Authorization": f"Bearer {ENV['CRON_SECRET']}", "Host": "other.vercel.app"})
        return res.json().get("did", res.status_code)

    return run
