"""A small book in whole shares, and IBKR per-share commission on a backtest's trades."""

from __future__ import annotations

import polars as pl


def round_to_shares(weights: pl.DataFrame, prices: pl.DataFrame, capital: pl.DataFrame | float,
                    max_weight: float, min_position: float, min_shares_at_max: int,
                    long_only: bool = False) -> pl.DataFrame:
    """Targets as whole shares. weights: date, security_id, weight (+ other columns, kept).
    prices: security_id, date, raw_close (the signal date's close is used, or the last before
    it, at most 10 days old). capital: dollars, or a frame of date, capital (the book's value on
    each date). A name priced above `max_weight` x capital / `min_shares_at_max` is left out; a
    rounded position under `min_position` dollars is dropped. Long-only books over 1 are scaled to
    1 first; where rounding still takes one over 1, one share less is bought of the names rounded
    up the most, until it fits. Adds shares and price; weight is always shares x price / capital.
    A date whose names are all dropped keeps one row with 0 shares: cash, not the book before."""
    w = weights.sort("date")
    px = prices.select("security_id", "date", pl.col("raw_close").alias("price")).drop_nulls().sort("date")
    w = w.join_asof(px, on="date", by="security_id", strategy="backward", tolerance="10d", check_sortedness=False)
    if isinstance(capital, pl.DataFrame):
        w = w.join(capital.select("date", "capital"), on="date", how="left")
    else:
        w = w.with_columns(pl.lit(float(capital)).alias("capital"))
    w = w.filter(pl.col("price").is_not_null() & (pl.col("price") > 0)
                 & (pl.col("price") <= max_weight * pl.col("capital") / min_shares_at_max))
    if long_only:
        total = pl.col("weight").sum().over("date")
        w = w.with_columns(pl.when(total > 1).then(pl.col("weight") / total).otherwise(pl.col("weight")).alias("weight"))
    ideal = pl.col("weight") * pl.col("capital") / pl.col("price")
    w = w.with_columns(ideal.round(0).alias("shares"), (ideal.round(0) - ideal).alias("__up"))
    w = w.with_columns((pl.col("shares") * pl.col("price") / pl.col("capital")).alias("weight"))
    w = w.filter((pl.col("shares") != 0) & ((pl.col("weight") * pl.col("capital")).abs() >= min_position))
    if long_only:
        one = pl.col("price") / pl.col("capital")                 # what a share less frees
        over = pl.col("weight").sum().over("date") - 1
        freed = one.cum_sum().over("date") - one                  # by the names before this one
        w = (w.sort("date", "__up", "security_id", descending=[False, True, False])
             .with_columns(((over > 1e-12) & (freed < over - 1e-12) & (pl.col("__up") > 0)).alias("__cut"))
             .with_columns(pl.col("shares") - pl.col("__cut").cast(pl.Float64))
             .with_columns((pl.col("shares") * one).alias("weight"))
             .filter((pl.col("shares") > 0) & (pl.col("weight") * pl.col("capital") >= min_position)))
        w = w.sort("date", "security_id")
    out = w.drop("capital", "__up", *(["__cut"] if long_only else []))
    flat = (weights.filter(~pl.col("date").is_in(out["date"].unique().to_list())).unique("date", keep="first")
            .with_columns(pl.lit(0.0).alias("weight")))
    return pl.concat([out, flat], how="diagonal").with_columns(pl.col("shares").fill_null(0.0)) if flat.height else out


def ib_commission(trades: pl.DataFrame, daily: pl.DataFrame, prices: pl.DataFrame, capital: float,
                  per_share: float = 0.0035, minimum: float = 0.35, max_pct: float = 0.01) -> pl.DataFrame:
    """IBKR Pro tiered commission per order on a Backtest's trades (date, security_id, before,
    after): shares = |after - before| x book value / price, rounded (0 shares sends no order);
    commission = min(max(per_share x shares, minimum), max_pct x value). daily: the backtest's
    daily frame (date, nav); capital: the starting dollars. Returns date, commission (dollars),
    commission_frac (of the book that day), orders."""
    nav = daily.select("date", (pl.col("nav") * capital).alias("book"))
    px = prices.select("security_id", "date", pl.col("raw_close").alias("price")).drop_nulls()
    t = (trades.join(nav, on="date", how="left").join(px, on=["security_id", "date"], how="left")
         .filter(pl.col("price").is_not_null() & (pl.col("price") > 0)))
    t = t.with_columns(((pl.col("after") - pl.col("before")).abs() * pl.col("book") / pl.col("price")).round(0)
                       .alias("shares"))
    t = t.filter(pl.col("shares") > 0).with_columns((pl.col("shares") * pl.col("price")).alias("value"))
    t = t.with_columns(pl.min_horizontal(pl.max_horizontal(pl.col("shares") * per_share, pl.lit(minimum)),
                                         pl.col("value") * max_pct).alias("commission"))
    out = t.group_by("date").agg(pl.col("commission").sum(), pl.len().alias("orders"), pl.col("book").first())
    return out.select("date", "commission", (pl.col("commission") / pl.col("book")).alias("commission_frac"),
                      "orders").sort("date")


def with_commission(daily: pl.DataFrame, commission: pl.DataFrame) -> pl.DataFrame:
    """The backtest's daily frame with the commission taken from net: adds commission_frac
    (0 on days without orders); net is after it, and nav compounds that net."""
    d = daily.join(commission.select("date", "commission_frac"), on="date", how="left").with_columns(
        pl.col("commission_frac").fill_null(0.0))
    d = d.sort("date").with_columns((pl.col("net") - pl.col("commission_frac")).alias("net"))
    return d.with_columns((1 + pl.col("net")).cum_prod().alias("nav")) if "nav" in d.columns else d
