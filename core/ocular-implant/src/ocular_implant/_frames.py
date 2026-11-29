"""A Polars frame as a plain table: no shape or type rows, numbers with units, times in ET."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from datetime import date, datetime
from typing import Any

import polars as pl

from ._numbers import compact, count, yes_no
from ._text import table
from ._time import ET

BIG = 1e6   # floats from here up read as 14.5B rather than 14532000000.00


def frame_text(df: pl.DataFrame, rows: int | None = 20, width: int | None = None, *,
               last: bool = True, money: Collection[str] = (),
               decimals: Mapping[str, int] | None = None) -> str:
    """`df` as aligned lines with a header. Whole numbers get separators (49,679,476); floats of
    a million or more three digits and a unit (14.5B; `$` for the `money` columns); a float
    column of whole values as whole numbers; other floats 2 decimals (4 when the column stays
    within 1; `decimals` sets a column's); booleans yes/no; datetimes with a zone in ET, to the
    minute unless a value has seconds; nulls "-"; integer `id`/`*_id` columns without separators.
    Numbers are right-aligned. More than `rows` rows: the last (`last`) or first `rows`, and a
    note saying so. With a `width`, the columns that do not fit are left out, named in a note."""
    if df.width == 0 or df.height == 0:
        return "no rows"
    shown = df
    note = []
    if rows is not None and df.height > rows:
        shown = df.tail(rows) if last else df.head(rows)
        note.append(f"{df.height:,} rows; showing the {'last' if last else 'first'} {rows}")
    cols = [_column(shown[c], c in money, (decimals or {}).get(c), _is_id(c)) for c in shown.columns]
    numeric = [i for i, c in enumerate(shown.columns) if shown[c].dtype.is_numeric()]
    keep = len(cols)
    if width:
        while keep > 1 and _line_width(shown.columns[:keep], cols[:keep]) > width:
            keep -= 1
        if keep < len(cols):
            note.append(f"not shown (too wide): {', '.join(shown.columns[keep:])}")
    body = [list(shown.columns[:keep])] + [list(r) for r in zip(*cols[:keep], strict=True)]
    lines = table(body, right=[i for i in numeric if i < keep])
    return "\n".join(lines + ([""] + note if note else []))


def _line_width(names: list[str], cols: list[list[str]]) -> int:
    return sum(max(len(n), *(len(v) for v in c)) for n, c in zip(names, cols, strict=True)) + 2 * (len(names) - 1)


def _is_id(name: str) -> bool:
    """`id`, `order_id`, `con_id`: identifiers, printed without separators."""
    return name == "id" or name.endswith("_id")


def _column(s: pl.Series, money: bool, places: int | None, ident: bool = False) -> list[str]:
    values = s.to_list()
    if s.dtype == pl.Boolean:
        return [yes_no(v) for v in values]
    if s.dtype.is_integer():
        return ["-" if v is None else str(v) for v in values] if ident else [count(v) for v in values]
    if s.dtype.is_float():
        finite = [abs(v) for v in values if v is not None and not math.isnan(v)]
        top = max(finite, default=0.0)
        if money or top >= BIG:
            return [compact(v, money=money) for v in values]
        if places is None and finite and all(v.is_integer() for v in finite):   # shares kept as floats
            return [count(v) if v is not None and not math.isnan(v) else "-" for v in values]
        p = places if places is not None else (4 if top <= 1 else 2)   # fractions and returns: 4
        return ["-" if v is None or math.isnan(v) else _fixed(v, p) for v in values]
    if isinstance(s.dtype, pl.Datetime):
        return _times(values)
    return [_cell(v) for v in values]


def _fixed(v: float, places: int) -> str:
    """`v` with `places` decimals and separators; what rounds to zero has no minus sign."""
    text = f"{v:,.{places}f}"
    return text[1:] if text.startswith("-") and not text.strip("-0.,") else text


def _times(values: list[datetime | None]) -> list[str]:
    """A datetime column to the minute, or to the second (microsecond) when a value has them,
    so trades and quotes keep their order on screen. Aware times in ET, naive ones as stored."""
    shown = [None if v is None else (v.astimezone(ET) if v.tzinfo is not None else v) for v in values]
    fmt = "%Y-%m-%d %H:%M"
    if any(v is not None and v.microsecond for v in shown):
        fmt += ":%S.%f"
    elif any(v is not None and v.second for v in shown):
        fmt += ":%S"
    return ["-" if v is None else v.strftime(fmt) for v in shown]


def _cell(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, date):
        return v.isoformat()
    return str(v)
