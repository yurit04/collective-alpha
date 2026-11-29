"""Plain-text tables for the CLI (`collective status`, `runs`, `roots`)."""

from __future__ import annotations

import re
import textwrap
from collections.abc import Sequence

_DATE_TIME = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})")


def table(rows: Sequence[Sequence[str]], width: int | None = None) -> list[str]:
    """Rows (the first is the header) as aligned lines, two spaces between columns. The last
    column is free text: with a `width` (the terminal's) it wraps inside its column, at spaces
    and never between a date and its time; without one, every row stays on one line."""
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]) - 1)]
    indent = sum(widths) + 2 * len(widths)
    room = (width - indent) if width else 0
    lines = []
    for r in rows:
        head = "".join(v.ljust(w) + "  " for v, w in zip(r[:-1], widths))
        last = [r[-1]]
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
