"""The grid: rebalance dates per frequency, the quintile portfolio per universe, one engine run
per cell (cached under _cache/, git-ignored), and the tables the notebooks show."""

from __future__ import annotations

import hashlib
import json
import time
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import polars as pl
import polars.selectors as cs
from unimatrix_zero import CostModel, by_year, quantile_weights, stats

PROJECT = Path(__file__).resolve().parents[2]
CONFIG = PROJECT / "configs" / "grid.toml"
FREQUENCIES = ("daily", "weekly", "biweekly")
EPOCH = date(2000, 1, 3)   # a Monday: biweekly weeks count from here, so they do not move with the start
DAILY = ["date", "gross", "net", "long", "short", "borrow", "cost", "turnover"]
YEAR = 252


def load(path: Path | str = CONFIG) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def rebalance_dates(dates: Iterable[date], frequency: str) -> list[date]:
    """Signal dates among trading days: every day, the last trading day of each week (Monday to
    Sunday), or that day in every second week counted from EPOCH."""
    days = sorted(set(dates))
    if frequency == "daily":
        return days
    last: dict[int, date] = {}
    for d in days:                       # sorted, so each week keeps its last day
        last[(d - EPOCH).days // 7] = d
    if frequency == "weekly":
        return sorted(last.values())
    if frequency == "biweekly":
        return sorted(d for week, d in last.items() if week % 2 == 0)
    raise ValueError(f"frequency must be one of {FREQUENCIES}, not {frequency!r}")


def portfolio(panel: pl.DataFrame, signal: str, universe: int, frequency: str, q: float) -> pl.DataFrame:
    """Quintile long-short weights (date = signal date) for the top `universe` names by rank on
    each rebalance date, among those that have the signal."""
    keep = rebalance_dates(panel["date"].unique().to_list(), frequency)
    p = panel.filter(pl.col("rank") <= universe, pl.col(signal).is_not_null(), pl.col("date").is_in(keep))
    return quantile_weights(p, signal, q=q)


@dataclass
class FactorResult:
    """daily: universe, frequency, then the engine's daily columns (gross: no trading costs and
    no borrow; net: after the $1M book's costs and borrow). coverage: universe, average names
    with the signal per date, first signal date."""

    signal: str
    daily: pl.DataFrame
    coverage: pl.DataFrame

    def _cells(self):
        """(universe, frequency, daily frame) from the largest universe down, daily first."""
        cells = self.daily.sort("date").partition_by(["universe", "frequency"], as_dict=True)
        for (u, f) in sorted(cells, key=lambda k: (-k[0], FREQUENCIES.index(k[1]))):
            yield u, f, cells[(u, f)]

    def table(self) -> pl.DataFrame:
        """One row per universe, frequency and cost case with return statistics; turnover and
        costs on the $1M rows."""
        rows = []
        for u, f, d in self._cells():
            years = d.height / YEAR
            for case, col in (("zero", "gross"), ("$1M", "net")):
                row = {"universe": u, "frequency": f, "costs": case, **stats(d[col])}
                if case == "$1M":
                    traded = float(d["turnover"].sum())
                    row |= {"turnover_per_year": traded / years,
                            "trading_cost_per_year": float(d["cost"].sum()) / years,
                            "borrow_per_year": float(d["borrow"].sum()) / years,
                            "cost_bps_per_unit": float(d["cost"].sum()) / traded * 1e4 if traded else None}
                rows.append(row)
        return _ordered(pl.DataFrame(rows))

    def overview(self) -> pl.DataFrame:
        """The table, one row per universe and frequency: zero-cost and $1M columns side by side."""
        t = self.table()
        z = t.filter(pl.col("costs") == "zero").select(
            "universe", "frequency", pl.col("ann_return").alias("return_zero"), pl.col("sharpe").alias("sharpe_zero"),
            pl.col("t_stat").alias("t_zero"))
        c = t.filter(pl.col("costs") == "$1M").select(
            "universe", "frequency", pl.col("ann_return").alias("return_1m"), pl.col("sharpe").alias("sharpe_1m"),
            pl.col("t_stat").alias("t_1m"), pl.col("max_drawdown").alias("max_dd_1m"), "turnover_per_year",
            "trading_cost_per_year", "borrow_per_year", "cost_bps_per_unit")
        return _ordered(z.join(c, on=["universe", "frequency"]))

    def legs(self) -> pl.DataFrame:
        """Annualized return of each leg without costs (the short leg's is the P&L of being short:
        negative when the shorted names rose)."""
        rows = [{"universe": u, "frequency": f, "long_leg": stats(d["long"])["ann_return"],
                 "short_leg": stats(d["short"])["ann_return"], "long_short": stats(d["gross"])["ann_return"]}
                for u, f, d in self._cells()]
        return _ordered(pl.DataFrame(rows))

    def years(self, costs: str = "zero") -> pl.DataFrame:
        """Calendar-year long-short returns: one row per year, one column per universe and frequency."""
        col = {"zero": "gross", "$1M": "net"}[costs]
        parts = [by_year(d).select("year", pl.col(col).alias(f"top {u} {f}")) for u, f, d in self._cells()]
        out = parts[0]
        for p in parts[1:]:
            out = out.join(p, on="year", how="full", coalesce=True)
        return out.sort("year")

    def growth(self) -> pl.DataFrame:
        """date, universe, frequency, zero, $1M: growth of $1 in each cell."""
        return (self.daily.sort("date").with_columns(
            (1 + pl.col("gross")).cum_prod().over(["universe", "frequency"]).alias("zero"),
            (1 + pl.col("net")).cum_prod().over(["universe", "frequency"]).alias("$1M"))
            .select("date", "universe", "frequency", "zero", "$1M"))


def percent(df: pl.DataFrame) -> pl.DataFrame:
    """For display: returns, drawdowns and costs a year in percent; ratios, t-stats, turnover
    (a multiple of capital) and bp as they are; every float to 2 decimals."""
    def ratio(c: str) -> bool:
        return c.startswith(("sharpe", "t_")) or any(k in c for k in ("turnover", "bps", "names"))

    cols = [c for c, t in df.schema.items() if t.is_float() and not ratio(c)]
    return df.with_columns(*[pl.col(c) * 100 for c in cols]).with_columns(cs.float().round(2))


def _ordered(df: pl.DataFrame) -> pl.DataFrame:
    order = {f: i for i, f in enumerate(FREQUENCIES)}
    return (df.with_columns(pl.col("frequency").replace_strict(order, return_dtype=pl.Int8).alias("__f"))
            .sort(pl.col("universe"), "__f", descending=[True, False]).drop("__f"))


class FactorStudy:
    """One signal through the grid in configs/grid.toml. Pass processor and engine to share
    their caches across studies."""

    def __init__(self, signal: str, config: dict | None = None, processor=None, engine=None,
                 cache: Path | str | None = None):
        from neural_processor import SIGNALS
        if signal not in SIGNALS:
            raise KeyError(f"unknown signal {signal!r}")
        self.signal = signal
        self.config = config or load()
        if processor is None or engine is None:
            from massive_subspace_stream import Store
            from neural_processor import Processor
            from unimatrix_zero import Engine
            from vinculum import Vinculum
            v, store = Vinculum(), Store()
            processor = processor or Processor(vinculum=v, store=store)
            engine = engine or Engine(vinculum=v, store=store)
        self.processor, self.engine = processor, engine
        self.cache = Path(cache) if cache else PROJECT / "_cache"
        self.through = date.fromisoformat(str(self.engine.vinculum.status()["through"])[:10])

    def _cached(self, name: str, make) -> pl.DataFrame:
        grid = {k: v for k, v in self.config.items() if k != "factors"}   # the factor list changes no run
        key = json.dumps({"config": grid, "through": self.through}, sort_keys=True, default=str)
        path = self.cache / self.signal / f"{name}_{hashlib.sha256(key.encode()).hexdigest()[:10]}.parquet"
        if path.exists():
            return pl.read_parquet(path)
        df = make()
        path.parent.mkdir(parents=True, exist_ok=True)
        df.write_parquet(path)
        return df

    def panel(self) -> pl.DataFrame:
        """The signal on every trading day for the largest universe (rank included)."""
        return self._cached("panel", lambda: self.processor.panel(
            [self.signal], start=self.config["start"], end=self.through, top=max(self.config["universes"]),
            freq="1d", rebalance="daily").select("date", "security_id", "ticker", "sector", "issuer_market_cap",
                                                   "rank", self.signal))

    def _run(self, panel: pl.DataFrame, universe: int, frequency: str) -> pl.DataFrame:
        t0 = time.time()
        w = portfolio(panel, self.signal, universe, frequency, self.config["quantile"])
        bt = self.engine.run(w, lag=self.config["lag"], costs=CostModel(aum=self.config["aum"]))
        print(f"top {universe} {frequency}: {w['date'].n_unique():,} rebalances, {time.time() - t0:.0f} s", flush=True)
        return bt.daily.select(DAILY)

    def run(self) -> FactorResult:
        panel = self.panel()
        parts, cover = [], []
        for u in self.config["universes"]:
            for f in self.config["frequencies"]:
                d = self._cached(f"top{u}_{f}", lambda u=u, f=f: self._run(panel, u, f))
                parts.append(d.with_columns(pl.lit(u).alias("universe"), pl.lit(f).alias("frequency")))
            has = panel.filter(pl.col("rank") <= u, pl.col(self.signal).is_not_null())
            cover.append({"universe": u, "names_per_date": has.group_by("date").len()["len"].mean(),
                          "first_date": has["date"].min()})
        return FactorResult(self.signal, pl.concat(parts).select("universe", "frequency", *DAILY), pl.DataFrame(cover))
