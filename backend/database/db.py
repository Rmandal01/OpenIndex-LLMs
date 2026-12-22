"""SQLite access: one short-lived connection per unit of work, versioned migrations."""

import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS = Path(__file__).parent / "migrations"


def data_dir() -> Path:
    if override := os.environ.get("INDEX_DATA_DIR"):
        path = Path(override)
    elif sys.platform == "win32":
        path = Path(os.environ["LOCALAPPDATA"]) / "Index"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "Index"
    else:
        path = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "index"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Yield a connection inside a transaction: commits on success, rolls back on error."""
    db = sqlite3.connect(data_dir() / "index.sqlite", timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA secure_delete = ON")  # deleted conversations are overwritten, not just unlinked
    try:
        with db:
            yield db
    finally:
        db.close()


def migrate() -> None:
    with connect() as db:
        db.execute("PRAGMA journal_mode = WAL")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        for file in sorted(MIGRATIONS.glob("*.sql")):
            number = int(file.name.split("_")[0])
            if number > version:
                sql = file.read_text(encoding="utf-8")
                try:
                    db.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
                except sqlite3.Error:
                    if db.in_transaction:
                        db.rollback()
                    raise
