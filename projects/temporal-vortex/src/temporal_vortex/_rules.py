"""The trend rules and the book: per signal date, each eligible ETF's volatility, its three trend
signals, and the weights of a rule (inverse-volatility slices, held or in cash)."""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

import polars as pl

RULES = ("T1", "T2", "T3")
ALWAYS_ON = "ON"


def _excess_cols(days: list[int]) -> list[pl.Expr]:
    return [(pl.col(f"r{n}") > pl.col(f"cash_r{n}")).cast(pl.Float64).alias(f"beat{n}") for n in days]


def signal_table(panel: pl.DataFrame, dates: list[date], protocol: dict[str, Any]) -> pl.DataFrame:
    """One row per signal date and eligible ETF: date, ticker, security_id, vol, T1, T2, T3, ON.

    panel: ticker, security_id, date, ret (daily total return), for the basket and the cash
    ETF, from well before the first date. Everything is computed from returns on or before
    each signal date. An ETF is eligible on a date when its first bar is at least
    `min_history_days` old, it has a bar that day, and its volatility and longest lookback
    are known."""
    u, s, r = protocol["universe"], protocol["sizing"], protocol["rules"]
    cash = u["cash"]
    lookbacks = sorted({r["t1_days"], *r["t3_days"]})
    p = panel.sort("ticker", "date").with_columns(
        (1 + pl.col("ret").fill_null(0)).cum_prod().over("ticker").alias("tri"),
        pl.col("date").min().over("ticker").alias("first_date"))
    p = p.with_columns(
        *[(pl.col("tri") / pl.col("tri").shift(n).over("ticker") - 1).alias(f"r{n}") for n in lookbacks],
        (pl.col("ret").rolling_std(s["vol_days"]).over("ticker") * math.sqrt(252)).alias("vol"))
    # T2 on month-end prices: the last month-end against the mean of the last N (it included).
    me = set(month_ends_in(p["date"].unique().sort().to_list()))
    m = (p.filter(pl.col("date").is_in(list(me))).sort("ticker", "date")
         .with_columns(pl.col("tri").rolling_mean(r["t2_months"]).over("ticker").alias("sma"))
         .select("ticker", "date", (pl.col("tri") > pl.col("sma")).cast(pl.Float64).alias("T2")))
    c = p.filter(pl.col("ticker") == cash).select("date", *[pl.col(f"r{n}").alias(f"cash_r{n}") for n in lookbacks])
    out = (p.filter(pl.col("date").is_in(dates) & (pl.col("ticker") != cash))
           .join(c, on="date", how="left").join(m, on=["ticker", "date"], how="left"))
    min_age = timedelta(days=u["min_history_days"])
    out = out.filter((pl.col("date") - pl.col("first_date") >= min_age) & pl.col("vol").is_not_null()
                     & (pl.col("vol") > 0) & pl.col(f"r{max(lookbacks)}").is_not_null()
                     & pl.col(f"cash_r{max(lookbacks)}").is_not_null())
    out = out.with_columns(_excess_cols(lookbacks)).with_columns(
        pl.col(f"beat{r['t1_days']}").alias("T1"),
        pl.mean_horizontal([pl.col(f"beat{n}") for n in r["t3_days"]]).alias("T3"),
        pl.col("T2").fill_null(0.0), pl.lit(1.0).alias(ALWAYS_ON))
    return out.select("date", "ticker", "security_id", "vol", *RULES, ALWAYS_ON).sort("date", "ticker")


def month_ends_in(days: list[date]) -> list[date]:
    """Month ends of a list of trading days, the last month included only if the list goes
    past it (the panel's own calendar)."""
    from ._protocol import month_ends

    return month_ends(days)


def book(signals: pl.DataFrame, rule: str, protocol: dict[str, Any], cash_id: str) -> pl.DataFrame:
    """A rule's target weights per signal date: date, ticker, security_id, weight, plus one
    row for the cash ETF holding what is left. Slices are 1 / vol, summing to 1 over the
    eligible ETFs, each cut to max_weight; a slice is held in the share the rule gives (0 to
    1)."""
    if rule not in (*RULES, ALWAYS_ON):
        raise ValueError(f"rule must be one of {(*RULES, ALWAYS_ON)}")
    cap = protocol["sizing"]["max_weight"]
    w = signals.with_columns((1 / pl.col("vol")).alias("iv")).with_columns(
        (pl.col("iv") / pl.col("iv").sum().over("date")).clip(upper_bound=cap).alias("slice"))
    w = w.with_columns((pl.col("slice") * pl.col(rule)).alias("weight")).filter(pl.col("weight") > 0)
    cash = (signals.select("date").unique().join(w.group_by("date").agg(pl.col("weight").sum().alias("held")),
                                                 on="date", how="left")
            .select("date", pl.lit(protocol["universe"]["cash"]).alias("ticker"), pl.lit(cash_id).alias("security_id"),
                    (1 - pl.col("held").fill_null(0.0)).alias("weight")))
    return pl.concat([w.select("date", "ticker", "security_id", "weight"), cash]).filter(
        pl.col("weight") > 1e-9).sort("date", "ticker")
