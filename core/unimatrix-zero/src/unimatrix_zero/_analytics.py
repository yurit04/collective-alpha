"""Performance statistics from a daily return series (no plotting)."""

from __future__ import annotations

import math

import polars as pl

DAYS = 252


def _ann(r: pl.Series) -> float | None:
    r = r.drop_nulls()
    if r.len() == 0:
        return None
    growth = float((1 + r).product())
    return growth ** (DAYS / r.len()) - 1 if growth > 0 else -1.0


def _peak(nav: pl.Series) -> pl.Series:
    """The running peak, the starting value 1 included: a first-day loss is a drawdown."""
    return nav.cum_max().clip(lower_bound=1.0)


def _underwater_spells(nav: pl.Series) -> list[int]:
    """Lengths (in rows) of each run of rows below the running peak; one still open at the end
    counts with its length so far."""
    under = (nav < _peak(nav)).to_list()
    spells, run = [], 0
    for u in under:
        if u:
            run += 1
        elif run:
            spells.append(run)
            run = 0
    if run:
        spells.append(run)
    return spells


def stats(r: pl.Series) -> dict:
    """Annualized return (geometric), volatility, Sharpe, Sortino (downside deviation below 0),
    t-stat, max drawdown, Calmar (annualized return / |max drawdown|), and the longest and
    average drawdown durations. Drawdowns are from the running peak of a book that starts at 1
    (a loss from the first day on counts). Durations: rows from the first below the peak to the last before it is
    regained (trading days for a daily series)."""
    r = r.drop_nulls()
    n = r.len()
    if n < 2:
        return {"ann_return": None, "ann_vol": None, "sharpe": None, "sortino": None, "t_stat": None,
                "max_drawdown": None, "calmar": None, "max_dd_days": None, "avg_dd_days": None}
    mean, sd = float(r.mean()), float(r.std())
    down = math.sqrt(float((r.clip(upper_bound=0) ** 2).mean()))
    nav = (1 + r).cum_prod()
    dd = float((nav / _peak(nav) - 1).min())
    ann = _ann(r)
    spells = _underwater_spells(nav)
    return {"ann_return": ann, "ann_vol": sd * math.sqrt(DAYS),
            "sharpe": mean / sd * math.sqrt(DAYS) if sd > 0 else None,
            "sortino": mean / down * math.sqrt(DAYS) if down > 0 else None,
            "t_stat": mean / sd * math.sqrt(n) if sd > 0 else None, "max_drawdown": dd,
            "calmar": ann / -dd if dd < 0 and ann is not None else None,
            "max_dd_days": max(spells, default=0), "avg_dd_days": sum(spells) / len(spells) if spells else 0.0}


def summary(daily: pl.DataFrame, market: pl.DataFrame | None = None, rebalances: int | None = None) -> pl.DataFrame:
    """One row per series (net, gross, long leg, short leg) with the statistics, turnover and
    cost drag; beta and alpha against `market` (date, ret) for the net series."""
    years = daily.height / DAYS
    rows = []
    for name, col in [("net", "net"), ("gross", "gross"), ("long leg", "long"), ("short leg", "short")]:
        if col in daily.columns:
            rows.append({"series": name, **stats(daily[col])})
    out = pl.DataFrame(rows)
    turnover = float(daily["turnover"].sum())
    extra = {
        "start": daily["date"].min(), "end": daily["date"].max(), "years": round(years, 2),
        "turnover_per_rebalance": turnover / rebalances if rebalances else None,
        "turnover_per_year": turnover / years if years else None,
        "cost_drag": (_ann(daily["gross"]) or 0) - (_ann(daily["net"]) or 0),
        "avg_gross_exposure": float(daily["gross_exposure"].mean()),
        "avg_net_exposure": float(daily["net_exposure"].mean()),
    }
    if market is not None and market.height:
        j = daily.select("date", "net").join(market.select("date", pl.col("ret").alias("mkt")), on="date").drop_nulls()
        if j.height > 20 and float(j["mkt"].var()) > 0:
            beta = float(j.select(pl.cov("net", "mkt")).item()) / float(j["mkt"].var())
            alpha = (float(j["net"].mean()) - beta * float(j["mkt"].mean())) * DAYS
            extra |= {"beta": beta, "alpha": alpha}
    # Portfolio-level figures go on the net row only.
    return out.with_columns([pl.when(pl.col("series") == "net").then(pl.lit(v)).alias(k) for k, v in extra.items()])


def by_year(daily: pl.DataFrame) -> pl.DataFrame:
    """Calendar-year compounded returns of each series, turnover and costs."""
    cols = [c for c in ("gross", "net", "long", "short") if c in daily.columns]
    return (daily.group_by(pl.col("date").dt.year().alias("year"))
            .agg(*[((1 + pl.col(c)).product() - 1).alias(c) for c in cols],
                 pl.col("turnover").sum(), pl.col("cost").sum(), pl.col("borrow").sum())
            .sort("year"))


def exposures(weights: pl.DataFrame) -> pl.DataFrame:
    """Per rebalance: names long and short, gross and net weight, the long-minus-short tilt in
    log market cap, and the net weight of each sector."""
    w = weights
    base = w.group_by("date").agg(
        (pl.col("weight") > 0).sum().alias("long_names"), (pl.col("weight") < 0).sum().alias("short_names"),
        pl.col("weight").abs().sum().alias("gross"), pl.col("weight").sum().alias("net"),
        *([(pl.col("weight") * pl.col("issuer_market_cap").log()).sum().alias("size_tilt")]
          if "issuer_market_cap" in w.columns else []))
    if "sector" in w.columns:
        sec = (w.with_columns(pl.col("sector").fill_null("(none)"))
               .group_by("date", "sector").agg(pl.col("weight").sum())
               .pivot(on="sector", index="date", values="weight").fill_null(0))
        base = base.join(sec, on="date", how="left")
    return base.sort("date")


# ------------------------------------------------------------------ multiple testing
def _clean(r) -> list[float]:
    vals = r.to_list() if isinstance(r, pl.Series) else list(r)
    return [float(x) for x in vals if x is not None and math.isfinite(float(x))]


def psr(r, benchmark_sr: float = 0.0) -> float:
    """Probabilistic Sharpe ratio (Bailey and Lopez de Prado 2012): the probability that the true
    per-period Sharpe ratio exceeds `benchmark_sr`, given the sample's length, skewness and
    kurtosis. Both Sharpe ratios are per period (daily for a daily series), not annualized."""
    from statistics import NormalDist

    a = _clean(r)
    n = len(a)
    if n < 3:
        return float("nan")
    mean = sum(a) / n
    m2 = sum((x - mean) ** 2 for x in a) / n
    if m2 == 0:
        return float("nan")
    sd = math.sqrt(m2 * n / (n - 1))
    sr = mean / sd
    g3 = sum((x - mean) ** 3 for x in a) / n / m2 ** 1.5
    g4 = sum((x - mean) ** 4 for x in a) / n / m2 ** 2
    den = 1 - g3 * sr + (g4 - 1) / 4 * sr ** 2
    return NormalDist().cdf((sr - benchmark_sr) * math.sqrt(n - 1) / math.sqrt(max(den, 1e-12)))


def expected_max_sharpe(trial_srs: list[float]) -> float:
    """Expected maximum of N per-period Sharpe ratios under the null of no skill, from their
    variance: sqrt(V) x ((1 - g) Z(1 - 1/N) + g Z(1 - 1/(N e))), g = Euler's constant."""
    from statistics import NormalDist, variance

    n = len(trial_srs)
    if n < 2:
        return 0.0
    euler, z = 0.5772156649015329, NormalDist().inv_cdf
    return math.sqrt(variance(trial_srs)) * ((1 - euler) * z(1 - 1 / n) + euler * z(1 - 1 / (n * math.e)))


def deflated_sharpe(r, trial_srs: list[float]) -> float:
    """Deflated Sharpe ratio (Bailey and Lopez de Prado 2014): the PSR of `r` against the Sharpe
    ratio the best of the trials would show by luck. trial_srs: the per-period Sharpe ratios of
    every trial tried, this one included."""
    return psr(r, expected_max_sharpe(trial_srs))
