"""How tickers and security ids typed by a caller are read: one rule for every store."""

from __future__ import annotations

from collections.abc import Iterable


def ticker_list(tickers: str | Iterable[str] | None) -> list[str] | None:
    """A ticker, a comma-separated string or an iterable -> a list; None (everything) stays None
    and an empty one stays empty (nothing).

    Only an all-lowercase name is upper-cased ("aapl"). Mixed case is Massive's own: TpC is a
    preferred of AT&T and TPC another company, ABXw a when-issued line. Security ids
    (BBG000BB07P9:ABXw, CIK:..., SYM:...) always hold capitals, so they pass through unchanged.
    finra-sensor-array, which depends on no market data package, has a copy of this rule
    (tests/test_shared_helpers.py checks they agree).
    """
    if tickers is None:
        return None
    names = tickers.split(",") if isinstance(tickers, str) else tickers
    stripped = (n.strip() for n in names)
    return [n.upper() if n == n.lower() else n for n in stripped if n]
