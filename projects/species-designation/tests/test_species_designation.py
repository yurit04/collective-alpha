"""Offline tests: rebalance dates, the portfolio per universe and frequency, the result tables."""

from datetime import date, timedelta

import polars as pl
import pytest
from species_designation import FREQUENCIES, FactorResult, load, percent, portfolio, rebalance_dates


def weekdays(a: date, b: date) -> list[date]:
    return [a + timedelta(days=i) for i in range((b - a).days + 1) if (a + timedelta(days=i)).weekday() < 5]


def test_config_is_complete():
    c = load()
    assert c["universes"] == [1000, 500, 100]
    assert tuple(c["frequencies"]) == FREQUENCIES
    assert c["aum"] == 1_000_000 and c["lag"] == 1
    assert len(c["factors"]) == len(set(c["factors"]))


def test_rebalance_dates():
    days = [d for d in weekdays(date(2024, 1, 1), date(2024, 3, 31)) if d != date(2024, 1, 12)]   # a Friday holiday
    assert rebalance_dates(days, "daily") == days
    weekly = rebalance_dates(days, "weekly")
    assert date(2024, 1, 11) in weekly and date(2024, 1, 12) not in weekly   # the Thursday before the holiday
    assert all(d.weekday() == 4 for d in weekly if d != date(2024, 1, 11))
    assert len(weekly) == 13
    biweekly = rebalance_dates(days, "biweekly")
    assert set(biweekly) <= set(weekly)
    assert all(13 <= (b - a).days <= 15 for a, b in zip(biweekly, biweekly[1:], strict=False))
    # The weeks are counted from a fixed Monday: a later start keeps the same dates.
    assert rebalance_dates([d for d in days if d >= date(2024, 1, 15)], "biweekly") == [
        d for d in biweekly if d >= date(2024, 1, 15)]
    with pytest.raises(ValueError):
        rebalance_dates(days, "monthly")


def panel(days: list[date], n: int = 20) -> pl.DataFrame:
    rows = [{"date": d, "security_id": f"S{i:02d}", "ticker": f"T{i}", "sector": "x", "issuer_market_cap": 1e9 * (n - i),
             "rank": i + 1, "earnings_yield": None if i == 3 else float(i)} for d in days for i in range(n)]
    return pl.DataFrame(rows)


def test_portfolio_universe_frequency_and_legs():
    days = weekdays(date(2024, 1, 1), date(2024, 1, 31))
    w = portfolio(panel(days), "earnings_yield", 10, "weekly", 0.2)
    assert sorted(w["date"].unique().to_list()) == rebalance_dates(days, "weekly")
    one = w.filter(pl.col("date") == w["date"].min())
    ids = set(one["security_id"])
    assert ids <= {f"S{i:02d}" for i in range(10)} and "S03" not in ids   # top 10 only, missing signal out
    # 9 names with the signal: the top fifth long (highest earnings yield), the bottom fifth short.
    longs = one.filter(pl.col("weight") > 0)
    shorts = one.filter(pl.col("weight") < 0)
    assert set(longs["security_id"]) == {"S08", "S09"} and set(shorts["security_id"]) == {"S00", "S01"}
    assert longs["weight"].sum() == pytest.approx(1) and shorts["weight"].sum() == pytest.approx(-1)


def result() -> FactorResult:
    days = weekdays(date(2023, 1, 2), date(2024, 12, 31))
    parts = []
    for u in (1000, 100):
        for f in FREQUENCIES:
            g = 0.0004 if u == 1000 else 0.0002
            parts.append(pl.DataFrame({
                "universe": u, "frequency": f, "date": days,
                "gross": [g + (0.01 if i % 2 else -0.01) for i in range(len(days))],
                "long": 0.0005, "short": -0.0001, "borrow": 0.00001, "cost": 0.0001,
                "turnover": {"daily": 0.2, "weekly": 0.1, "biweekly": 0.05}[f]}).with_columns(
                (pl.col("gross") - pl.col("borrow") - pl.col("cost")).alias("net")))
    daily = pl.concat(parts).select("universe", "frequency", "date", "gross", "net", "long", "short", "borrow",
                                    "cost", "turnover")
    return FactorResult("earnings_yield", daily, pl.DataFrame({"universe": [1000, 100]}))


def test_tables():
    r = result()
    t = r.table()
    assert t.height == 2 * 3 * 2
    assert t.select("universe", "frequency", "costs").head(3).rows() == [
        (1000, "daily", "zero"), (1000, "daily", "$1M"), (1000, "weekly", "zero")]
    zero = t.filter(pl.col("costs") == "zero")
    cost = t.filter(pl.col("costs") == "$1M")
    assert (zero["ann_return"] > cost["ann_return"]).all()
    assert zero["turnover_per_year"].is_null().all()
    daily = cost.filter((pl.col("universe") == 1000) & (pl.col("frequency") == "daily"))
    assert daily["turnover_per_year"].item() == pytest.approx(0.2 * 252)
    assert daily["cost_bps_per_unit"].item() == pytest.approx(0.0001 / 0.2 * 1e4)
    o = r.overview()
    assert o.height == 6 and o["return_zero"].to_list() == zero["ann_return"].to_list()
    legs = r.legs()
    assert legs["long_leg"][0] > 0 > legs["short_leg"][0]
    y = r.years("$1M")
    assert y["year"].to_list() == [2023, 2024] and "top 100 biweekly" in y.columns
    g = r.growth()
    assert g.filter(pl.col("date") == g["date"].max())["zero"].min() > 0


def test_percent():
    p = percent(result().overview())
    assert p["return_zero"][0] == pytest.approx(round(result().overview()["return_zero"][0] * 100, 2))
    assert p["turnover_per_year"][0] == pytest.approx(round(0.2 * 252, 2))
    assert p["sharpe_zero"][0] == pytest.approx(round(result().overview()["sharpe_zero"][0], 2))
    # Names that contain "t_" inside (short_leg, trading_cost_per_year) are percentages too.
    assert p["trading_cost_per_year"][0] == pytest.approx(round(0.0001 * 252 * 100, 2))
    assert percent(result().legs())["short_leg"][0] == pytest.approx(round(result().legs()["short_leg"][0] * 100, 2))
