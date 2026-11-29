"""Errors on the command line: a short message and an exit code, never a traceback for a
mistake in what was typed."""

from __future__ import annotations

from datetime import date
from typing import NoReturn

import typer


def fail(message: str, code: int = 1) -> NoReturn:
    """Print `message` in red on stderr and exit with `code` (1: nothing to show or a refusal;
    2: busy or refused, as the commands document)."""
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(code)


def day_option(value: str | list[str] | None) -> str | list[str] | None:
    """A Typer callback for date options and arguments: accepts what the stores accept (an ISO
    date, `2026-11-27`, optionally followed by a time) and returns it unchanged; anything else
    is a usage error that names the option (`Invalid value for '--start': 'notadate' is not a
    date: use YYYY-MM-DD`). A list (a repeatable option) is checked item by item."""
    for v in value if isinstance(value, list) else [value]:
        if v is None:
            continue
        try:
            date.fromisoformat(str(v)[:10])
        except ValueError:
            raise typer.BadParameter(f"{v!r} is not a date: use YYYY-MM-DD") from None
    return value
