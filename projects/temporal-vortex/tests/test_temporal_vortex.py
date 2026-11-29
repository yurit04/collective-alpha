"""Offline tests: protocol and deviations, month ends, the trend rules (no look-ahead), the book."""

import math
from datetime import date, timedelta

import polars as pl
import pytest
from temporal_vortex import (
    ALWAYS_ON,
    RULES,
    basket,
    book,
    doubled_costs,
    group_of,
    load,
    month_ends,
    signal_table,
)

P = load()


def weekdays(a: date, b: date) -> list[date]:
    return [a + timedelta(days=i) for i in range((b - a).days + 1) if (a + timedelta(days=i)).weekday() < 5]


def test_protocol_and_deviation():
    assert len(basket(P)) == len(set(basket(P))) == 20 and P["universe"]["cash"] not in basket(P)
    assert set(group_of(P).values()) == {"us_stocks", "intl_stocks", "treasuries", "credit", "real_assets", "currencies"}
    assert load(deviations=False)["periods"]["start"] == "2005-01-01"
    assert P["periods"]["start"] == "2008-08-01" and P["periods"]["dev_end"] == "2015-12-31"
    assert P["selection"]["trials"] == len(RULES) and P["capital"] == 100_000


def test_month_ends():
    cal = weekdays(date(2024, 1, 1), date(2024, 4, 3))
    assert month_ends(cal) == [date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 29)]
    assert month_ends(cal, start=date(2024, 2, 1), end=date(2024, 2, 29)) == [date(2024, 2, 29)]


def _panel(days, drift: dict[str, float], vol: dict[str, float], start: date) -> pl.DataFrame:
    rows = []
    for t, mu in drift.items():
        for i, d in enumerate(days):
            if d < start and t != "SHY":
                continue
            rows.append({"ticker": t, "security_id": f"ID-{t}", "date": d,
                         "ret": mu + vol[t] * (1 if i % 2 else -1)})
    return pl.DataFrame(rows)


@pytest.fixture(scope="module")
def table():
    days = weekdays(date(2010, 1, 1), date(2013, 2, 5))
    drift = {"UP": 0.0008, "DOWN": -0.0006, "SHY": 0.0001, "NEW": 0.0008}
    vol = {"UP": 0.01, "DOWN": 0.02, "SHY": 0.0005, "NEW": 0.01}
    p = pl.concat([_panel(days, {k: v}, vol, date(2010, 1, 1) if k != "NEW" else date(2012, 6, 1))
                   for k, v in drift.items()])
    dates = month_ends(days, start=date(2011, 1, 1))
    return p, dates, signal_table(p, dates, P)


def test_signals_follow_the_trend_and_eligibility(table):
    p, dates, sig = table
    last = sig.filter(pl.col("date") == dates[-1])
    got = {r["ticker"]: r for r in last.iter_rows(named=True)}
    assert got["UP"]["T1"] == got["UP"]["T2"] == got["UP"]["T3"] == 1.0
    assert got["DOWN"]["T1"] == got["DOWN"]["T2"] == got["DOWN"]["T3"] == 0.0
    assert "NEW" not in got and "SHY" not in got            # NEW is under a year old; SHY is the cash
    assert math.isclose(got["DOWN"]["vol"] / got["UP"]["vol"], 2.0, rel_tol=0.01)
    assert sig["ON"].min() == 1.0


def test_signals_never_look_ahead(table):
    p, dates, sig = table
    d = dates[len(dates) // 2]
    later = p.with_columns(pl.when(pl.col("date") > d).then(pl.lit(-0.05)).otherwise(pl.col("ret")).alias("ret"))
    a = sig.filter(pl.col("date") <= d)
    b = signal_table(later, dates, P).filter(pl.col("date") <= d)
    assert a.equals(b)


def test_book_sizes_by_inverse_vol_and_parks_the_rest_in_cash(table):
    _, dates, sig = table
    d = dates[-1]
    on = book(sig.filter(pl.col("date") == d), ALWAYS_ON, P, "ID-SHY")
    w = dict(zip(on["ticker"], on["weight"]))
    # Slices 2/3 and 1/3 before the 25% cap; both are cut to it and the rest is cash.
    assert w["UP"] == pytest.approx(0.25) and w["DOWN"] == pytest.approx(0.25) and w["SHY"] == pytest.approx(0.5)
    assert sum(w.values()) == pytest.approx(1.0)
    t1 = dict(book(sig.filter(pl.col("date") == d), "T1", P, "ID-SHY").select("ticker", "weight").iter_rows())
    assert "DOWN" not in t1 and t1["SHY"] == pytest.approx(1 - t1["UP"])
    with pytest.raises(ValueError):
        book(sig, "T9", P, "ID-SHY")


def test_doubled_costs():
    d = pl.DataFrame({"date": [date(2020, 1, 2)], "net": [0.01], "excess": [0.009], "cost": [0.001], "borrow": [0.0],
                      "commission_frac": [0.0002]})
    out = doubled_costs(d)
    assert out["net"][0] == pytest.approx(0.0088) and out["excess"][0] == pytest.approx(0.0078)
