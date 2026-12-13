"""Offline tests: the default window, realized vol on synthetic bars, the CLI's date checks."""

import math
from datetime import UTC, date, datetime, timedelta

import polars as pl
from data_exports import UNIVERSE, realized_vol, window
from data_exports.cli import app
from typer.testing import CliRunner


def test_window_defaults_and_overrides():
    last = date(2026, 12, 11)
    assert window(last) == (date(2023, 12, 11), last)
    assert window(last, years=1) == (date(2025, 12, 11), last)
    assert window(last, start=date(2025, 1, 2), end=date(2025, 6, 30)) == (date(2025, 1, 2), date(2025, 6, 30))
    assert window(date(2028, 2, 29)) == (date(2025, 2, 28), date(2028, 2, 29))


def _bars(ticker: str, day: date, closes: list[float], session: str = "regular") -> pl.DataFrame:
    t0 = datetime(day.year, day.month, day.day, 14, 30, tzinfo=UTC)
    return pl.DataFrame({
        "ticker": ticker,
        "date": day,
        "timestamp_utc": [(t0 + timedelta(minutes=5 * i)).strftime("%Y-%m-%dT%H:%M:%SZ")
                          for i in range(len(closes))],
        "session": session,
        "close": closes,
    })


def test_realized_vol_from_five_minute_returns():
    day = date(2026, 12, 11)
    closes = [100.0, 101.0, 100.0, 101.0]
    bars = pl.concat([
        _bars("IEF", day, closes),
        _bars("IEF", day, [500.0], session="extended"),   # ignored: not the regular session
        _bars("SPY", day, [1.0, 2.0]),                     # ignored: not asked for
    ])
    rv = realized_vol(bars, ["IEF"])
    r = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    assert rv.columns == ["date", "IEF_rv_ann_pct", "IEF_n_5min_returns"]
    assert rv["IEF_n_5min_returns"].to_list() == [3]
    assert math.isclose(rv["IEF_rv_ann_pct"][0], 100 * math.sqrt(252 * sum(x * x for x in r)))


def test_realized_vol_does_not_span_days():
    a, b = date(2026, 12, 10), date(2026, 12, 11)
    rv = realized_vol(pl.concat([_bars("TLT", a, [100.0, 100.0]), _bars("TLT", b, [50.0, 50.0])]), ["TLT"])
    assert rv["TLT_rv_ann_pct"].to_list() == [0.0, 0.0]   # the overnight halving is not a return


def test_universe_covers_the_groups():
    assert {"LQD", "HYG", "IEF", "TLT", "IGHG", "HYGH", "IVOL", "PFIX"} <= set(UNIVERSE)


def test_bad_date_is_a_usage_error():
    result = CliRunner().invoke(app, ["credit-signals", "--end", "2026-13-40x"])
    assert result.exit_code == 2
