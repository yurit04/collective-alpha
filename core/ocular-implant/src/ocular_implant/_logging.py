"""One logging setup for every CLI: short lines on the terminal, full ones in the log file."""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from pathlib import Path


class _Console(logging.Formatter):
    """`08:41:55 bars_day: 1 day(s) to fetch`; the level only when it is not INFO
    (`08:41:55 WARNING news: ...`)."""

    def __init__(self) -> None:
        super().__init__(datefmt="%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        level = "" if record.levelno == logging.INFO else f"{record.levelname} "
        text = f"{self.formatTime(record, self.datefmt)} {level}{record.getMessage()}"
        if record.exc_info:
            text += "\n" + self.formatException(record.exc_info)
        return text


FILE_FORMAT = "%(asctime)s %(levelname)-7s %(name)s %(message)s"


def setup_logging(name: str, verbose: bool = False,
                  log_file: Path | str | Callable[[], Path | str | None] | None = None) -> logging.Logger:
    """Log `name` (a package's top logger) to stderr, at DEBUG with `verbose`, else INFO; and to
    `log_file` in full (date, level, logger) when given. `log_file` may be a function, called
    only when the handlers are set up (finding the path may read settings). A file that cannot
    be opened is skipped. Called again (a second CLI callback in one process) it only sets the
    level."""
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    if logger.handlers:
        return logger
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(_Console())
    logger.addHandler(console)
    path = log_file() if callable(log_file) else log_file
    if path is not None:
        add_log_file(logger, path)
    return logger


def add_log_file(logger: logging.Logger | str, path: Path | str) -> bool:
    """Also write `logger` to `path` in full; False when the file cannot be opened."""
    logger = logging.getLogger(logger) if isinstance(logger, str) else logger
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(path)
    except (OSError, ValueError):   # ValueError: a path no file system takes (a NUL byte)
        return False
    handler.setFormatter(logging.Formatter(FILE_FORMAT))
    logger.addHandler(handler)
    return True
