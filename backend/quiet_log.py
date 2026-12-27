"""The log of a hosted Index, which its host keeps. It says what went wrong and where, never with which data.

An error's text can hold part of a chat, and so can what a library logs. So only the text of Index's own lines is kept.
"""

import logging
import sys
import threading
import traceback
from pathlib import Path

HERE = Path(__file__).parent


def _place(e: BaseException) -> str:
    """The type of an error, and the last line of Index that led to it."""
    while isinstance(e, BaseExceptionGroup):
        e = e.exceptions[0]
    frames = [(f.f_code.co_filename, line) for f, line in traceback.walk_tb(e.__traceback__)]
    file, line = next(((f, n) for f, n in reversed(frames) if Path(f).is_relative_to(HERE)), frames[-1] if frames else ("?", 0))
    return f"{type(e).__name__} at {Path(file).name}:{line}"


class Quiet(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        own = Path(record.pathname).is_relative_to(HERE)
        parts = [record.levelname, record.name, record.getMessage() if own else f"{Path(record.pathname).name}:{record.lineno}"]
        if record.exc_info and record.exc_info[1]:
            parts.append(_place(record.exc_info[1]))
        return " | ".join(parts)


def install() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(Quiet())
    logging.getLogger().handlers = [handler]
    logging.raiseExceptions = False  # a line that can't be written would be shown with its values

    def ignored(e) -> None:  # what Python prints by itself, with the text
        logging.getLogger(__name__).error("Outside of any task", exc_info=(e.exc_type, e.exc_value, e.exc_traceback))

    sys.unraisablehook = threading.excepthook = ignored
    sys.excepthook = lambda *e: logging.getLogger(__name__).error("Index stopped", exc_info=e)
    logging.captureWarnings(True)
