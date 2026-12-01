"""Numbers as people read them: separators, units, sizes, yes/no. A missing value is "-"."""

from __future__ import annotations

import math
from typing import Any

_UNITS = ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K"))


def _missing(x: Any) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def count(n: Any) -> str:
    """49679476 -> 49,679,476 (a float is rounded to a whole number)."""
    if _missing(n):
        return "-"
    return f"{round(n):,}" if math.isfinite(n) else str(n)


def compact(x: Any, money: bool = False) -> str:
    """Three significant digits and a unit: 14532000000 -> 14.5B, 391040000000 -> 391B,
    3.91e12 -> 3.91T; with `money`, a dollar sign ($14.5B, -$1.20M). Below a thousand the
    number itself, to three significant digits (950, 12.3, 0.0457)."""
    if _missing(x):
        return "-"
    if not math.isfinite(x):
        return str(x)       # inf, -inf
    sign, a = ("-" if x < 0 else ""), abs(float(x))
    dollar = "$" if money else ""
    for size, unit in _UNITS:
        if a >= size * 0.9995:   # what rounds to 1000 of a unit reads as 1.00 of the next
            return f"{sign}{dollar}{_sig3(a / size)}{unit}"
    return f"{sign}{dollar}{_sig3(a)}"


def _sig3(a: float) -> str:
    if a == 0:
        return "0"
    r = float(f"{a:.3g}")                      # round first: 0.9996 -> 1.00, not 1.000
    digits = max(0, 2 - math.floor(math.log10(r)))
    return f"{r:.{digits}f}"


def size(n: Any) -> str:
    """Bytes in 1024-based units, as `subspace status` shows them: 103543722 -> 98.7 MB."""
    if _missing(n):
        return "-"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{int(n)} B" if unit == "B" else f"{n:,.1f} {unit}"
        n /= 1024
    return f"{n:,.1f} TB"


def yes_no(x: Any) -> str:
    """True -> yes, False -> no, None -> -."""
    return "-" if x is None else ("yes" if x else "no")
