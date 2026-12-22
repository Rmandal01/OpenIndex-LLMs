"""Entry point for the packaged Index.exe."""

import sys

from backend.database.db import data_dir

if sys.stderr is None:  # a windowed app has no console: keep the server's messages in a log file
    data_dir().mkdir(parents=True, exist_ok=True)
    sys.stdout = sys.stderr = open(data_dir() / "index.log", "a", encoding="utf-8", buffering=1)

from backend.__main__ import main  # noqa: E402

main()
