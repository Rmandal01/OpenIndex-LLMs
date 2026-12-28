"""The tests may not touch what the Index that is installed here has saved."""

import sqlite3
from contextlib import suppress
from pathlib import Path

import conftest
import keyring
import pytest



@pytest.mark.parametrize("use", [
    lambda f: sqlite3.connect(f), lambda f: sqlite3.connect(f"file:{f}?mode=rwc", uri=True), lambda f: sqlite3.connect(f"file://{f}", uri=True),
    lambda f: sqlite3.connect(f"file://localhost{str(f).replace('d', '%64')}?mode=rwc", uri=True), lambda f: f.write_text("x"),
    lambda f: f.with_name("old").unlink(), lambda f: f.with_name("old").rename(f), lambda f: (f.parent / "new").mkdir(),
])
def test_the_real_folder_cannot_be_used(tmp_path, monkeypatch, use):
    real = tmp_path / "index"
    real.mkdir()
    (real / "old").touch()
    monkeypatch.setattr(conftest, "REAL", [str(real).lower()])
    with suppress(RuntimeError):
        use(real / "index.sqlite")
    seen = conftest.touched[:]
    conftest.touched.clear()  # else this test fails, as it should
    monkeypatch.setattr(conftest, "REAL", [])
    assert seen and [f.name for f in real.iterdir()] == ["old"]


@pytest.mark.parametrize("round", [1, 2])
def test_the_real_places_are_known_and_keys_are_made_up(round):
    assert str(Path.home() / ".local" / "share" / "index").lower() in conftest.REAL
    assert isinstance(keyring.get_keyring(), conftest.Made) and keyring.get_password("index", "x") is None
    keyring.set_password("index", "x", "y")
    assert keyring.get_password("index", "x") == "y"
