"""Starts Index: a local server on a private port, shown in its own window."""

import argparse
import json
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

import httpx
import uvicorn

from .api.app import DIST, create_app
from .database.db import data_dir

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


def show(url: str) -> subprocess.Popen | None:
    url = launcher(url)
    if browser := find_browser():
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


def bind() -> socket.socket:
    """The same port each time if it's free: browsers remember notification permission per address, port included."""
    sock = socket.socket()
    if sys.platform != "win32":  # on Windows this option would let another program share the port
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # reopening right after closing
    try:
        sock.bind(("127.0.0.1", PORT))
    except OSError:
        sock.bind(("127.0.0.1", 0))
    return sock


def main() -> None:
    args = argparse.ArgumentParser(prog="index", description="Index: a private workspace for any AI model")
    args.add_argument("--dev", action="store_true", help="serve the API on port 8765 for the Vite dev server")
    dev = args.parse_args().dev

    if dev:
        token = secrets.token_urlsafe(32)
        print(f"Open http://localhost:5173/#{token}", flush=True)
        uvicorn.run(create_app(token), host="127.0.0.1", port=8765, log_level="warning")
        return

    if not DIST.exists():
        sys.exit("The interface isn't built yet. In apps/frontend, run: npm install, then npm run build")

    lock = data_dir() / "running.json"
    if url := running_url(lock):
        show(url)
        return

    token = secrets.token_urlsafe(32)
    sock = bind()
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(token), log_level="warning", timeout_graceful_shutdown=3))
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
        window = show(f"http://127.0.0.1:{port}/#{token}")
        if window:
            window.wait()
        else:
            print("Index is open in your browser. Press Ctrl+C here to quit.", flush=True)
            while True:
                time.sleep(3600)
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
