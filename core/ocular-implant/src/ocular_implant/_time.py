"""Times as people read them: US Eastern, to the minute."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T")


def et_time(value: Any) -> str:
    """A timestamp as `2026-11-28 08:56` in ET: a datetime with a zone, an ISO string with an
    offset (`2026-11-28T13:56:41+00:00`) or an HTTP date (`Wed, 11 Nov 2026 04:28:57 GMT`). A
    datetime without a zone is taken as UTC (the stores keep UTC). A date, other text or a
    missing value comes back as it is, or "-"."""
    if value is None or value == "":
        return "-"
    t = value if isinstance(value, datetime) else _parse(str(value))
    if t is None:
        return value.isoformat() if isinstance(value, date) else str(value)
    if t.tzinfo is None:
        t = t.replace(tzinfo=UTC)
    return t.astimezone(ET).strftime("%Y-%m-%d %H:%M")


def _parse(s: str) -> datetime | None:
    if _ISO.match(s):
        try:
            t = datetime.fromisoformat(s)
        except ValueError:
            return None
        return t if t.tzinfo is not None else None   # a naive ISO string: leave it as written
    if s.endswith(("GMT", "UTC", "+0000")) and "," in s:
        try:
            return parsedate_to_datetime(s)
        except (TypeError, ValueError):
            return None
    return None
