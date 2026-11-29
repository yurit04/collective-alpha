"""The protocol (configs/protocol.toml), the basket and the month-end signal dates."""

from __future__ import annotations

import tomllib
from datetime import date
from pathlib import Path
from typing import Any

PROJECT = Path(__file__).resolve().parents[2]
CONFIG = PROJECT / "configs" / "protocol.toml"
DEVIATIONS = PROJECT / "configs" / "deviations.toml"
GROUPS = ("us_stocks", "intl_stocks", "treasuries", "credit", "real_assets", "currencies")


def load(path: Path | str | None = None, deviations: bool = True) -> dict[str, Any]:
    """The protocol as a dict, with configs/deviations.toml applied on top (key by key within
    each table) unless deviations=False or a path is given."""
    p = tomllib.loads(Path(path or CONFIG).read_text())
    if deviations and path is None and DEVIATIONS.exists():
        for table, values in tomllib.loads(DEVIATIONS.read_text()).items():
            p[table] = {**p.get(table, {}), **values} if isinstance(values, dict) else values
    return p


def basket(protocol: dict[str, Any]) -> list[str]:
    """The twenty ETFs, in protocol order (cash not included)."""
    return [t for g in GROUPS for t in protocol["universe"][g]]


def group_of(protocol: dict[str, Any]) -> dict[str, str]:
    """ETF -> its group."""
    return {t: g for g in GROUPS for t in protocol["universe"][g]}


def month_ends(days: list[date], start: date | None = None, end: date | None = None) -> list[date]:
    """The last trading day of each month in a trading calendar, between start and end. The
    calendar must run past `end`, so a month's last trading day is known."""
    days = sorted(days)
    out = [d for i, d in enumerate(days) if i + 1 < len(days) and days[i + 1].month != d.month]
    return [d for d in out if (start is None or d >= start) and (end is None or d <= end)]
