"""A Polars frame as a plain table: no shape or type rows, numbers with units, times in ET."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from datetime import date, datetime
from typing import Any

import polars as pl

from ._numbers import compact, count, yes_no
from ._text import table
from ._time import et_time

BIG = 1e6   # floats from here up read as 14.5B rather than 14532000000.00


def frame_text(df: pl.DataFrame, rows: int | None = 20, width: int | None = None, *,
               last: bool = True, money: Collection[str] = (),
               decimals: Mapping[str, int] | None = None) -> str:
    """`df` as aligned lines with a header. Whole numbers get separators (49,679,476); floats of
    a million or more three digits and a unit (14.5B; `$` for the `money` columns), smaller
    ones 2 decimals (4 when the column stays under 1; `decimals` sets a column's); booleans
    yes/no; datetimes with a zone ET to the minute; nulls "-". Numbers are right-aligned.
    More than `rows` rows: the last (`last`) or first `rows`, and a note saying so. With a
    `width`, the columns that do not fit are left out, named in a note."""
    if df.width == 0 or df.height == 0:
        return "no rows"
    shown = df
    note = []
    if rows is not None and df.height > rows:
        shown = df.tail(rows) if last else df.head(rows)
        note.append(f"{df.height:,} rows; showing the {'last' if last else 'first'} {rows}")
    cols = [_column(shown[c], c in money, (decimals or {}).get(c)) for c in shown.columns]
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


def _column(s: pl.Series, money: bool, places: int | None) -> list[str]:
    values = s.to_list()
    if s.dtype == pl.Boolean:
        return [yes_no(v) for v in values]
    if s.dtype.is_integer():
        return [count(v) for v in values]
    if s.dtype.is_float():
        finite = [abs(v) for v in values if v is not None and not math.isnan(v)]
        top = max(finite, default=0.0)
        if money or top >= BIG:
            return [compact(v, money=money) for v in values]
        p = places if places is not None else (4 if top < 1 else 2)
        return ["-" if v is None or math.isnan(v) else f"{v:,.{p}f}" for v in values]
    return [_cell(v) for v in values]


def _cell(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, datetime):
        return et_time(v) if v.tzinfo is not None else v.strftime("%Y-%m-%d %H:%M")
    if isinstance(v, date):
        return v.isoformat()
    return str(v)
