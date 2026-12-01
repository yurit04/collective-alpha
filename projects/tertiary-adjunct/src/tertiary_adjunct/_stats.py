"""Statistics on daily returns: Sharpe, information ratio, drawdowns. The probabilistic and
deflated Sharpe ratios come from unimatrix-zero (re-exported here)."""

from __future__ import annotations

import math

import numpy as np
import polars as pl
from unimatrix_zero import deflated_sharpe, expected_max_sharpe, psr

DAYS = 252
__all__ = ["DAYS", "ann_return", "deflated_sharpe", "expected_max_sharpe", "figures", "max_drawdown", "psr",
           "relative_drawdown", "sharpe"]


def _arr(r) -> np.ndarray:
    a = np.asarray(r.to_numpy() if isinstance(r, pl.Series) else r, dtype=float)
    return a[np.isfinite(a)]


def sharpe(r, annualize: bool = True) -> float:
    a = _arr(r)
    if len(a) < 2 or a.std(ddof=1) == 0:
        return float("nan")
    s = a.mean() / a.std(ddof=1)
    return float(s * math.sqrt(DAYS)) if annualize else float(s)


def ann_return(r) -> float:
    a = _arr(r)
    return float(np.prod(1 + a) ** (DAYS / len(a)) - 1) if len(a) else float("nan")


def _worst_fall(v: np.ndarray) -> float:
    """Worst fall of a value path from its running peak, the starting 1 included."""
    v = np.concatenate([[1.0], v])
    return float((v / np.maximum.accumulate(v) - 1).min()) if len(v) > 1 else float("nan")


def max_drawdown(r) -> float:
    """Worst fall of the compounded value from its running peak (negative), from the capital on."""
    return _worst_fall(np.cumprod(1 + _arr(r)))


def relative_drawdown(r, bench) -> float:
    """Worst fall of (1 + r) compounded over (1 + bench) compounded, from its peak."""
    return _worst_fall(np.cumprod(1 + _arr(r)) / np.cumprod(1 + _arr(bench)))


def figures(daily: pl.DataFrame, market: pl.DataFrame | None = None, col: str = "net") -> dict:
    """The protocol's figures on a daily frame (date, net, ...): return, volatility, Sharpe,
    max drawdown; against `market` (date, ret) also active return, tracking error, information
    ratio and relative drawdown; turnover and costs when the frame has them."""
    d = daily.sort("date")
    out = {"start": d["date"].min(), "end": d["date"].max(), "years": round(d.height / DAYS, 2),
           "ann_return": ann_return(d[col]), "ann_vol": float(_arr(d[col]).std(ddof=1) * math.sqrt(DAYS)),
           "sharpe": sharpe(d[col]), "max_drawdown": max_drawdown(d[col])}
    if "turnover" in d.columns:
        out["turnover_per_year"] = float(d["turnover"].sum()) / (d.height / DAYS)
    if "gross" in d.columns:
        out["cost_drag"] = ann_return(d["gross"]) - out["ann_return"]
    if market is not None:
        j = d.select("date", col).join(market.select("date", "ret"), on="date").drop_nulls().sort("date")
        act = j[col] - j["ret"]
        out |= {"market_return": ann_return(j["ret"]), "active_return": ann_return(j[col]) - ann_return(j["ret"]),
                "tracking_error": float(_arr(act).std(ddof=1) * math.sqrt(DAYS)), "ir": sharpe(act),
                "relative_drawdown": relative_drawdown(j[col], j["ret"])}
    return out
