"""Aligned tables, durations, the terminal's width and the `--json` layout."""

from __future__ import annotations

import json
import re
import shutil
import sys
import textwrap
from collections.abc import Sequence
from typing import Any

_DATE_TIME = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})")


def terminal_width() -> int | None:
    """The terminal's width; None when the output is piped (rows then stay on one line)."""
    return shutil.get_terminal_size().columns if sys.stdout.isatty() else None


def table(rows: Sequence[Sequence[str]], width: int | None = None,
          right: Sequence[int] = ()) -> list[str]:
    """Rows (the first is the header) as aligned lines, two spaces between columns; the columns
    whose positions are in `right` (numbers) are right-aligned. The last column is free text:
    with a `width` (the terminal's) it wraps inside its column, at spaces and never between a
    date and its time; without one, every row stays on one line. A right-aligned last column
    never wraps."""
    n = len(rows[0])
    widths = [max(len(r[i]) for r in rows) for i in range(n)]

    def cell(v: str, i: int) -> str:
        return v.rjust(widths[i]) if i in right else v.ljust(widths[i])

    indent = sum(widths[:-1]) + 2 * (n - 1)
    room = (width - indent) if width and (n - 1) not in right else 0
    lines = []
    for r in rows:
        head = "".join(cell(v, i) + "  " for i, v in enumerate(r[:-1]))
        last = [cell(r[-1], n - 1) if (n - 1) in right else r[-1]]
        if room >= 30:
            glued = _DATE_TIME.sub("\\1\0\\2", r[-1])
            last = [t.replace("\0", " ") for t in textwrap.wrap(glued, room, break_on_hyphens=False)] or [""]
        lines.append((head + last[0]).rstrip())
        lines += [" " * indent + more for more in last[1:]]
    return lines


def duration(seconds: float | None) -> str:
    """45s, 12m, 1h05m."""
    if seconds is None:
        return "-"
    if seconds < 60:
        return f"{seconds:.0f}s"
    minutes = round(seconds / 60)
    return f"{minutes}m" if minutes < 60 else f"{minutes // 60}h{minutes % 60:02d}m"


def json_text(value: Any, line: int = 100, _indent: int = 0) -> str:
    """JSON indented by 2, with each list of plain values (a command, the weekdays) on one line
    when it fits in `line` characters. The same data `json.dumps` writes; only the layout differs.
    Dates and other values JSON lacks are written as text."""
    pad, inner = " " * _indent, " " * (_indent + 2)
    if isinstance(value, dict) and value:
        items = [f"{inner}{json.dumps(str(k))}: {json_text(v, line, _indent + 2)}" for k, v in value.items()]
        return "{\n" + ",\n".join(items) + "\n" + pad + "}"
    if isinstance(value, (list, tuple)) and value:
        flat = json.dumps(value, default=str)
        if not any(isinstance(v, (dict, list, tuple)) for v in value) and _indent + len(flat) <= line:
            return flat
        return "[\n" + ",\n".join(inner + json_text(v, line, _indent + 2) for v in value) + "\n" + pad + "]"
    return json.dumps(value, default=str)
