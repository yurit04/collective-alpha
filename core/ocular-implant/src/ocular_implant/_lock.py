"""One writing job per data store, and what the second one prints."""

from __future__ import annotations

import fcntl
import functools
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ._cli import fail


class BusyError(RuntimeError):
    """Another job is writing to this data root; nothing was done."""


class WriterLock:
    """A data root's writer lock (a flock on `<root>/_run/writer.lock`, so a killed job frees it): one writing job at
    a time, so a manual build during the nightly run cannot lose either one's updates. Reentrant
    within the object (a job that calls other jobs holds it once)."""

    def __init__(self, root: Path | str, name: str = "writer.lock"):
        self.root = Path(root)
        self.path = self.root / "_run" / name
        self._depth = 0

    @contextmanager
    def __call__(self, job: str = "job") -> Iterator[None]:
        """Hold the lock; BusyError at once, naming the job, when another holder has it."""
        if self._depth:
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a+") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                fh.seek(0)
                holder = fh.read().strip() or "unknown job"
                raise BusyError(f"another job is writing to {self.root} ({holder}); "
                                "try again when it has finished") from None
            try:
                fh.truncate(0)
                fh.write(f"{job}, pid {os.getpid()}, since {datetime.now(UTC):%Y-%m-%d %H:%M} UTC\n")
                fh.flush()
                self._depth = 1
                yield
            finally:
                self._depth = 0
                fh.truncate(0)
                fcntl.flock(fh, fcntl.LOCK_UN)


def exclusive(job: Callable) -> Callable:
    """Run a method holding `self.writer` (a WriterLock), named after the method."""
    @functools.wraps(job)
    def run(self: Any, *args, **kwargs):
        with self.writer(job.__name__):
            return job(self, *args, **kwargs)
    return run


def one_writer(command: Callable) -> Callable:
    """A CLI command that writes a store: exit 2 with the message when another job holds its lock
    (2 is what `collective run` waits for and retries)."""
    @functools.wraps(command)
    def run(*args, **kwargs):
        try:
            return command(*args, **kwargs)
        except BusyError as exc:
            fail(str(exc), 2)
    return run
