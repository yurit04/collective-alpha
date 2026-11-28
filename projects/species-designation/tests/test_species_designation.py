"""Offline tests: rebalance dates, the books per universe and frequency (long-short, long-only,
quintiles), the result tables."""

import random
from datetime import date, timedelta

import polars as pl
import pytest
from species_designation import (
    BOOKS,
    FREQUENCIES,
    QUINTILES,
    FactorResult,
    beta_neutral,
    load,
    percent,
    portfolio,
    quintile_portfolio,
    rebalance_dates,
)


def weekdays(a: date, b: date) -> list[date]:
    return [a + timedelta(days=i) for i in range((b - a).days + 1) if (a + timedelta(days=i)).weekday() < 5]


def test_config_is_complete():
    c = load()
    assert c["universes"] == [1000, 500, 100]
    assert tuple(c["frequencies"]) == FREQUENCIES
    assert c["aum"] == 1_000_000 and c["lag"] == 1 and c["quantile"] == 0.2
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


def panel(days: list[date], n: int = 20, signal: str = "earnings_yield", seed: int | None = None) -> pl.DataFrame:
    rng = random.Random(seed)
    rows = [{"date": d, "security_id": f"S{i:02d}", "ticker": f"T{i}", "sector": "x", "issuer_market_cap": 1e9 * (n - i),
             "rank": i + 1, signal: None if i == 3 else (rng.gauss(0, 1) if seed is not None else float(i))}
            for d in days for i in range(n)]
    return pl.DataFrame(rows)


def test_portfolio_universe_frequency_and_books():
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
    lo = portfolio(panel(days), "earnings_yield", 10, "weekly", 0.2, book="long-only")
    first = lo.filter(pl.col("date") == lo["date"].min())
    assert set(first["security_id"]) == {"S08", "S09"} and first["weight"].sum() == pytest.approx(1)
    with pytest.raises(ValueError):
        portfolio(panel(days), "earnings_yield", 10, "weekly", 0.2, book="short-only")


@pytest.mark.parametrize("signal", ["earnings_yield", "accruals"])   # direction +1 and -1
def test_quintiles_partition_and_match_the_books(signal):
    days = weekdays(date(2024, 1, 1), date(2024, 2, 29))
    for n in (17, 23, 100):
        p = panel(days, n=n, signal=signal, seed=n)
        q = {k: quintile_portfolio(p, signal, n, "weekly", k) for k in QUINTILES}
        for d in rebalance_dates(days, "weekly"):
            sets = [set(q[k].filter(pl.col("date") == d)["security_id"]) for k in QUINTILES]
            assert sum(len(s) for s in sets) == n - 1 and len(set().union(*sets)) == n - 1   # every name once
            assert all(abs(len(a) - len(b)) <= 1 for a, b in zip(sets, sets[1:], strict=False))
            ls = portfolio(p, signal, n, "weekly", 0.2).filter(pl.col("date") == d)
            assert sets[4] == set(ls.filter(pl.col("weight") > 0)["security_id"])   # Q5 = the long leg
            assert sets[0] == set(ls.filter(pl.col("weight") < 0)["security_id"])   # Q1 = the short leg
        assert q[3].group_by("date").agg(pl.col("weight").sum())["weight"].to_list() == pytest.approx(
            [1.0] * len(rebalance_dates(days, "weekly")))
    # The quintile the signal's direction expects to win holds the right end.
    p = panel(days, signal=signal)
    top = set(quintile_portfolio(p, signal, 20, "weekly", 5).filter(pl.col("date") == days[4])["security_id"])
    assert top == ({"S16", "S17", "S18", "S19"} if signal == "earnings_yield" else {"S00", "S01", "S02", "S04"})


def frame(days: list[date], g: float, turnover: float) -> pl.DataFrame:
    return pl.DataFrame({
        "date": days, "gross": [g + (0.01 if i % 2 else -0.01) for i in range(len(days))],
        "long": 0.0005, "short": -0.0001, "borrow": 0.00001, "cost": 0.0001, "turnover": turnover}).with_columns(
        (pl.col("gross") - pl.col("borrow") - pl.col("cost")).alias("net"))


def result() -> FactorResult:
    days = weekdays(date(2023, 1, 2), date(2024, 12, 31))
    parts, quint = [], []
    for book in BOOKS:
        for u in (1000, 100):
            for f in FREQUENCIES:
                g = (0.0004 if u == 1000 else 0.0002) + (0.0003 if book == "long-only" else 0.0)
                t = {"daily": 0.2, "weekly": 0.1, "biweekly": 0.05}[f]
                parts.append(frame(days, g, t).with_columns(pl.lit(book).alias("book"), pl.lit(u).alias("universe"),
                                                            pl.lit(f).alias("frequency")))
    for u in (1000, 100):
        for k in QUINTILES:
            quint.append(frame(days, 0.0001 * k, 0.05).with_columns(pl.lit(u).alias("universe"),
                                                                     pl.lit(k, pl.Int8).alias("quintile")))
    cols = ["date", "gross", "net", "long", "short", "borrow", "cost", "turnover"]
    market = pl.DataFrame({"date": days, "ret": [0.0005 + (0.008 if i % 2 else -0.008) for i in range(len(days))]})
    return FactorResult("earnings_yield", pl.concat(parts).select("book", "universe", "frequency", *cols),
                        pl.concat(quint).select("universe", "quintile", *cols), market,
                        pl.DataFrame({"universe": [1000, 100]}))


def test_tables():
    r = result()
    t = r.table()
    assert t.height == 2 * 3 * 2
    assert t.select("universe", "frequency", "costs").head(3).rows() == [
        (1000, "daily", "zero"), (1000, "daily", "$1M"), (1000, "weekly", "zero")]
    for col in ("sortino", "calmar", "max_drawdown", "max_dd_days", "avg_dd_days", "beta"):
        assert t[col].is_not_null().all(), col
    zero = t.filter(pl.col("costs") == "zero")
    cost = t.filter(pl.col("costs") == "$1M")
    assert (zero["ann_return"] > cost["ann_return"]).all()
    assert zero["turnover_per_year"].is_null().all()
    daily = cost.filter((pl.col("universe") == 1000) & (pl.col("frequency") == "daily"))
    assert daily["turnover_per_year"].item() == pytest.approx(0.2 * 252)
    assert daily["cost_bps_per_unit"].item() == pytest.approx(0.0001 / 0.2 * 1e4)
    lo = r.table("long-only")
    assert (lo["ann_return"] > t["ann_return"]).all()      # the fixture's long-only books earn more
    assert r.legs()["long_leg"][0] > 0 > r.legs()["short_leg"][0]
    y = r.years("$1M", "long-only")
    assert y["year"].to_list() == [2023, 2024] and "top 100 biweekly" in y.columns
    g = r.growth("long-only")
    assert g.filter(pl.col("date") == g["date"].max())["zero"].min() > 0
    assert r.spy()["beta"].item() == pytest.approx(1.0)


def test_quintile_table():
    q = result().quintile_table()
    assert q.height == 2 * 5 * 2
    z = q.filter((pl.col("universe") == 1000) & (pl.col("costs") == "zero")).sort("quintile")
    assert z["vs_average"].sum() == pytest.approx(0, abs=1e-12)              # around the five's average
    assert z["vs_average"].to_list() == sorted(z["vs_average"].to_list())   # the fixture rises with k
    assert z["vs_average"][-1] == pytest.approx(0.0002 * 252)               # Q5 - mean(Q1..Q5) = 2 steps
    assert q.filter(pl.col("costs") == "zero")["turnover_per_year"].is_null().all()


def test_percent():
    t = result().table()
    p = percent(t)
    assert p["ann_return"][0] == pytest.approx(round(t["ann_return"][0] * 100, 2))
    assert p["max_drawdown"][0] == pytest.approx(round(t["max_drawdown"][0] * 100, 2))
    for col in ("sharpe", "sortino", "calmar", "t_stat", "beta", "avg_dd_days"):
        assert p[col][0] == pytest.approx(round(t[col][0], 2)), col
    assert p["max_dd_days"][0] == t["max_dd_days"][0]
    cost = p.filter(pl.col("costs") == "$1M")
    assert cost["turnover_per_year"][0] == pytest.approx(round(0.2 * 252, 2))
    # Names that contain "t_" inside (trading_cost_per_year, short_leg) are percentages.
    assert cost["trading_cost_per_year"][0] == pytest.approx(round(0.0001 * 252 * 100, 2))
    legs = result().legs()
    assert percent(legs)["short_leg"][0] == pytest.approx(round(legs["short_leg"][0] * 100, 2))


def test_beta_neutral_legs():
    d1, d2 = date(2024, 1, 5), date(2024, 1, 12)
    w = pl.DataFrame({"date": [d1] * 4 + [d2] * 2, "security_id": ["A", "B", "C", "D", "A", "C"],
                      "weight": [0.5, 0.5, -0.5, -0.5, 1.0, -1.0]})
    betas = pl.DataFrame({"date": [d1] * 4, "security_id": ["A", "B", "C", "D"], "beta": [0.4, None, 1.4, 1.6]})
    out = beta_neutral(w, betas)
    one = out.filter(pl.col("date") == d1).join(betas, on=["date", "security_id"])
    # Long leg beta 0.4 (B counts at the leg's mean), short leg 1.5: long 2 * 1.5 / 1.9, short 2 * 0.4 / 1.9.
    longs, shorts = one.filter(pl.col("weight") > 0), one.filter(pl.col("weight") < 0)
    assert longs["weight"].sum() == pytest.approx(2 * 1.5 / 1.9)
    assert shorts["weight"].sum() == pytest.approx(-2 * 0.4 / 1.9)
    assert one["weight"].abs().sum() == pytest.approx(2)                       # gross unchanged
    ex_ante = (longs["weight"].sum() * 0.4) + (shorts["weight"] * shorts["beta"]).sum()
    assert ex_ante == pytest.approx(0, abs=1e-12)
    assert longs["weight"].n_unique() == 1                                     # equal weights within a leg
    # A date without betas keeps the dollar-neutral legs.
    assert out.filter(pl.col("date") == d2)["weight"].to_list() == [1.0, -1.0]
    assert out.columns == w.columns


def test_beta_neutral_book_needs_betas():
    days = weekdays(date(2024, 1, 1), date(2024, 1, 31))
    p = panel(days)
    with pytest.raises(ValueError):
        portfolio(p, "earnings_yield", 10, "weekly", 0.2, book="beta-neutral")
    betas = p.select("date", "security_id", (0.5 + pl.col("rank") / 10).alias("beta"))   # big names: higher beta
    bn = portfolio(p, "earnings_yield", 10, "weekly", 0.2, book="beta-neutral", betas=betas)
    ls = portfolio(p, "earnings_yield", 10, "weekly", 0.2)
    assert set(bn["security_id"]) == set(ls["security_id"])                    # same names, other sizes
    one = bn.filter(pl.col("date") == bn["date"].min()).join(betas, on=["date", "security_id"])
    assert (one["weight"] * one["beta"]).sum() == pytest.approx(0, abs=1e-12)
