import json
import signal
import socket
import threading

import httpx
import pytest

from backend import __main__ as main


@pytest.fixture
def port(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        number = s.getsockname()[1]
    monkeypatch.setattr(main, "PORT", number)
    monkeypatch.setattr(main.time, "sleep", lambda _: None)
    return number


def test_a_second_launch_during_the_first_opens_the_first(port, monkeypatch, tmp_path):
    first = main.bind(tmp_path / "running.json")
    try:
        assert first.getsockname()[1] == port
        answers = iter([None, None, "http://the-first"])  # it hasn't written its address yet
        monkeypatch.setattr(main, "running_url", lambda lock: next(answers))
        assert main.bind(tmp_path / "running.json") == "http://the-first"
    finally:
        first.close()


def test_another_program_on_the_port_means_a_random_one(port, tmp_path):
    with main.bind(tmp_path / "running.json"), main.bind(tmp_path / "running.json") as other:
        assert other.getsockname()[1] not in (0, port)


def test_browser_mode_runs_until_quit_index(monkeypatch, tmp_path, keys):
    """The whole start: a tab is opened, the server answers, and Quit Index ends it and cleans up."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        monkeypatch.setattr(main, "PORT", s.getsockname()[1])
    monkeypatch.setenv("INDEX_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main.sys, "argv", ["index", "--browser"])
    monkeypatch.setattr(main.subprocess, "Popen", lambda *a, **k: pytest.fail("opened a window of its own"))
    monkeypatch.setattr(main, "DIST", tmp_path)
    opened, answers = [], []

    def use():
        info = json.loads((tmp_path / "running.json").read_text())
        with httpx.Client(base_url=f"http://127.0.0.1:{info['port']}/api", headers={"X-Index-Token": info["token"]}, trust_env=False) as c:
            answers.extend([c.get("/health").json(), c.post("/quit").status_code])

    def tab(url):
        opened.append(url)
        threading.Thread(target=use).start()

    monkeypatch.setattr(main.webbrowser, "open", tab)
    before = signal.getsignal(signal.SIGTERM)
    try:
        main.main()
    finally:
        signal.signal(signal.SIGTERM, before)
    assert opened == [(tmp_path / "open.html").as_uri()]  # the token isn't on a command line
    assert answers == [{"ok": True, "can_quit": True, "hosted": False}, 200]
    assert not (tmp_path / "running.json").exists() and not (tmp_path / "open.html").exists()


def test_hosted_mode_takes_its_secrets_out_of_the_environment(monkeypatch):
    seen = {}
    monkeypatch.setattr(main.sys, "argv", ["index", "--hosted"])
    monkeypatch.setattr(main, "create_app", lambda token, hosted: seen.update(token=token, hosted=hosted))
    monkeypatch.setattr(main.uvicorn, "run", lambda app, **options: seen.update(options, left=[k for k in main.os.environ if k.startswith("INDEX_")]))
    monkeypatch.delenv("INDEX_DATA_DIR", raising=False)
    for name, value in {"INDEX_TOKEN": "t" * 32, "INDEX_HOST": "a.test,box.test", "INDEX_SECRET_KEY": "k" * 32, "PORT": "9000"}.items():
        monkeypatch.setenv(name, value)
    main.main()
    assert seen["token"] == "t" * 32 and seen["hosted"].hosts == ["a.test", "box.test"] and seen["port"] == 9000 and seen["left"] == []

    with pytest.raises(SystemExit):  # they are gone now, and it doesn't start without them
        main.main()
