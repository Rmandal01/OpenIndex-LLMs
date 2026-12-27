"""Starts Index: a local server on a private port, shown in its own window or in a tab of the user's browser."""

import argparse
import json
import logging
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Annotated

import httpx
import uvicorn
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from . import quiet_log
from .api.app import DIST, Hosted, create_app
from .core.apps import GOOGLE_URLS
from .database.db import data_dir
from .limits import Limits
from .providers.shared import SharedProvider

PORT = 28765  # below the ranges systems pick random ports from


def find_browser() -> str | None:
    """A Chromium browser that can show a page as a plain app window."""
    if sys.platform == "win32":
        roots = [os.environ.get(v, "") for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        tails = ["Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"]
        paths = [Path(r) / t for t in tails for r in roots if r]
    elif sys.platform == "darwin":
        apps = ("Google Chrome", "Microsoft Edge", "Chromium")
        paths = [Path(f"/Applications/{a}.app/Contents/MacOS/{a}") for a in apps]
    else:
        names = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")
        return next((p for n in names if (p := shutil.which(n))), None)
    return next((str(p) for p in paths if p.exists()), None)


def launcher(url: str) -> str:
    """A page in the private data folder that forwards to the tokenised address.

    Opening it keeps the access token out of the browser's command line, which other programs can read.
    """
    page = data_dir() / "open.html"
    page.unlink(missing_ok=True)
    fd = os.open(page, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f'<!doctype html><meta charset="utf-8"><title>Index</title><script>location.replace({json.dumps(url)})</script>')
    return page.as_uri()


def show(url: str, browser: str | None) -> subprocess.Popen | None:
    """Opens Index in a window of its own, or without `browser` in a tab of the default one."""
    url = launcher(url)
    if browser:
        return subprocess.Popen([
            browser, f"--app={url}", f"--user-data-dir={data_dir() / 'window'}", "--window-size=1280,860",
            "--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-background-mode",
        ])
    webbrowser.open(url)
    return None


def running_url(lock: Path) -> str | None:
    """The address of an Index that is already open, if there is one."""
    try:
        info = json.loads(lock.read_text())
        base = f"http://127.0.0.1:{info['port']}"
        if httpx.get(f"{base}/api/health", headers={"X-Index-Token": info["token"]}, timeout=2,
                     trust_env=False).status_code == 200:  # never through a proxy, which would see the token
            return f"{base}/#{info['token']}"
    except (OSError, ValueError, KeyError, httpx.HTTPError):
        pass
    return None


def bind(lock: Path) -> socket.socket | str:
    """The same port each time if it's free: browsers remember notification permission per address, port included.

    If an Index started a moment ago holds it, as after a double click, returns that one's address instead.
    """
    sock = socket.socket()
    if sys.platform != "win32":  # on Windows this option would let another program share the port
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # reopening right after closing
    try:
        sock.bind(("127.0.0.1", PORT))
        sock.listen()  # only from here on is the port refused to others
    except OSError:
        for _ in range(12):
            if url := running_url(lock):
                sock.close()
                return url
            time.sleep(0.25)
        sock.close()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
    return sock


def _read(name: str, text: str, model: type[BaseModel]) -> BaseModel:
    """The JSON in this variable. What is wrong with it is said without showing any of it, because it holds a secret."""
    try:
        return model.model_validate_json(text)
    except ValidationError as e:
        known = [(next((n for n in x["loc"] if n in model.model_fields), "all of it"), x["type"]) for x in e.errors(include_input=False)]
        problems = ", ".join(f"{field}: {kind}" for field, kind in known)
        sys.exit(f"{name} isn't right ({problems})")


class GoogleClient(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    client_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    client_secret: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def read_limits() -> Limits:
    """What the owner allows, from the environment, which it leaves. Whatever isn't said is not allowed."""
    owner, friend, google_apps, google_client, provider, user_name = (
        os.environ.pop(name, "").strip()
        for name in ("INDEX_OWNER", "INDEX_FRIEND", "INDEX_GOOGLE_APPS", "INDEX_GOOGLE_CLIENT", "INDEX_SHARED_PROVIDER", "INDEX_NAME")
    )
    for name, value in (("INDEX_OWNER", owner), ("INDEX_FRIEND", friend)):
        if value not in ("", "1"):
            sys.exit(f"{name} can only be 1, or left out")
    if owner and friend:
        sys.exit("INDEX_OWNER and INDEX_FRIEND can't both be set")
    if owner and provider:  # a command could change the count, which is in the database
        sys.exit("INDEX_SHARED_PROVIDER is only for an Index without INDEX_OWNER, because commands could get around its limits")
    names = [name.strip().lower() for name in google_apps.split(",") if name.strip()]
    if unknown := [name for name in names if name not in GOOGLE_URLS]:
        logging.getLogger(__name__).warning("INDEX_GOOGLE_APPS: ignored %s", ", ".join(map(repr, unknown)))
    guest = not owner and not friend
    shared = _read("INDEX_SHARED_PROVIDER", provider, SharedProvider) if provider else None
    return Limits(
        limited=not owner, guest=guest, google_apps=tuple(name for name in names if name in GOOGLE_URLS),
        google_client=_read("INDEX_GOOGLE_CLIENT", google_client, GoogleClient).model_dump() if google_client else None,
        provider=shared.for_guest() if shared and guest else shared,
        user_name="" if owner else " ".join("".join(c if c.isprintable() else " " for c in user_name).split())[:60].strip(),
    )


def serve_hosted() -> None:
    """Serves the gateway in hosted/, which signs the user in and adds the token to every request.

    The secrets leave the environment before anything else starts, so commands that agents run don't inherit them.
    """
    token, host, key = (os.environ.pop(name, "") for name in ("INDEX_TOKEN", "INDEX_HOST", "INDEX_SECRET_KEY"))
    quiet_log.install()
    limits = read_limits()
    if len(token) < 32 or not host or len(key) < 32:
        sys.exit("Set INDEX_HOST, and INDEX_TOKEN and INDEX_SECRET_KEY with 32 characters or more")
    if limits.limited:  # a proxy would connect for Index, and its own rules don't reach there
        for name in [n for n in os.environ if n.lower().endswith("_proxy")]:
            del os.environ[name]
    app = create_app(token, hosted=Hosted(host.split(","), key, limits))
    uvicorn.run(  # another loop, such as uvloop, would connect without Python, and so without the check in limits.py
        app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), loop="asyncio", log_level="warning", log_config=None,
        timeout_graceful_shutdown=3,
    )


def main() -> None:
    args = argparse.ArgumentParser(prog="index", description="Index: a private workspace for any AI model")
    args.add_argument("--dev", action="store_true", help="serve the API on port 8765 for the Vite dev server")
    args.add_argument("--browser", action="store_true", help="open in a tab of your browser and run until you quit it")
    args.add_argument("--hosted", action="store_true", help="serve the sign-in gateway in hosted/, not a browser")
    options = args.parse_args()
    dev = options.dev

    if dev:
        token = secrets.token_urlsafe(32)
        print(f"Open http://localhost:5173/#{token}", flush=True)
        uvicorn.run(create_app(token), host="127.0.0.1", port=8765, log_level="warning")
        return

    if options.hosted:
        serve_hosted()
        return

    if not DIST.exists():
        sys.exit("The interface isn't built yet. In apps/frontend, run: npm install, then npm run build")

    browser = None if options.browser else find_browser()
    lock = data_dir() / "running.json"
    if url := running_url(lock):
        show(url, browser)
        return

    token = secrets.token_urlsafe(32)
    sock = bind(lock)
    if isinstance(sock, str):
        show(sock, browser)
        return
    port = sock.getsockname()[1]
    stop = threading.Event()  # set by Quit Index; a window of its own is simply closed
    server = uvicorn.Server(uvicorn.Config(create_app(token, None if browser else stop.set), log_level="warning", timeout_graceful_shutdown=3))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    while not server.started and thread.is_alive():
        time.sleep(0.05)
    if not server.started:
        sys.exit("Index couldn't start its local server")

    lock.touch(mode=0o600)
    lock.write_text(json.dumps({"port": port, "token": token}))
    window = None
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # end the same way as with Ctrl+C
    try:
        window = show(f"http://127.0.0.1:{port}/#{token}", browser)
        if window:
            window.wait()
        else:
            print("Index is open in your browser. It runs until you choose Quit Index there or press Ctrl+C here.", flush=True)
            while not stop.wait(1):  # not one long wait, which Ctrl+C can't interrupt on Windows
                pass
    except KeyboardInterrupt:
        pass
    finally:
        if window:  # left open after Ctrl+C, it would take over the next launch, which would then quit at once
            window.terminate()
        lock.unlink(missing_ok=True)
        (data_dir() / "open.html").unlink(missing_ok=True)
        server.should_exit = True
        thread.join(5)


if __name__ == "__main__":
    main()
