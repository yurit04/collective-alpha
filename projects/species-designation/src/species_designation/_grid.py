"""The grid: rebalance dates per frequency, the books per universe (long-short quintiles, the
top quintile long-only, and each quintile alone), one engine run per cell (cached under _cache/,
git-ignored), and the tables the notebooks show."""

from __future__ import annotations

import hashlib
import json
import math
import os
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
BOOKS = ("long-short", "beta-neutral", "long-only")
MIN_LEG_BETA = 0.1      # a leg beta floor, so a near-zero estimate cannot blow up the other leg
QUINTILES = (1, 2, 3, 4, 5)
QUINTILE_FREQUENCY = "biweekly"   # quintile books run at one frequency: the best after costs in most cells
EPOCH = date(2000, 1, 3)   # a Monday: biweekly weeks count from here, so they do not move with the start
DAILY = ["date", "gross", "net", "long", "short", "borrow", "cost", "turnover"]
CASES = (("zero", "gross"), ("$1M", "net"))   # cost case -> the engine's daily column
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


def _sortable(panel: pl.DataFrame, signal: str, universe: int, frequency: str) -> pl.DataFrame:
    keep = rebalance_dates(panel["date"].unique().to_list(), frequency)
    return panel.filter(pl.col("rank") <= universe, pl.col(signal).is_not_null(), pl.col("date").is_in(keep))


def portfolio(panel: pl.DataFrame, signal: str, universe: int, frequency: str, q: float,
              book: str = "long-short", betas: pl.DataFrame | None = None) -> pl.DataFrame:
    """Weights (date = signal date) for the top `universe` names by rank on each rebalance date,
    among those that have the signal: long the top `q` and short the bottom `q`; the same with
    the legs resized to a zero beta (beta-neutral, needs `betas`); or the top `q` alone, fully
    invested (long-only)."""
    if book not in BOOKS:
        raise ValueError(f"book must be one of {BOOKS}, not {book!r}")
    w = quantile_weights(_sortable(panel, signal, universe, frequency), signal, q=q,
                         long_short=book != "long-only")
    if book == "beta-neutral":
        if betas is None:
            raise ValueError("a beta-neutral book needs betas (date, security_id, beta)")
        w = beta_neutral(w, betas)
    return w


def beta_neutral(weights: pl.DataFrame, betas: pl.DataFrame, gross: float = 2.0) -> pl.DataFrame:
    """Resize a long-short book's legs so its beta is zero at the same gross exposure: long
    gross * b_short / (b_long + b_short), short gross * b_long / (b_long + b_short). A leg's beta
    is its weighted mean beta on the signal date (betas: date, security_id, beta; names without
    one count at the leg's mean), floored at MIN_LEG_BETA. A date without a beta for a leg keeps
    equal legs."""
    w = weights.join(betas.select("date", "security_id", "beta"), on=["date", "security_id"], how="left")
    w = w.with_columns(pl.when(pl.col("weight") > 0).then(1).otherwise(-1).alias("__leg"))
    has = pl.col("beta").is_not_null()
    legs = (w.group_by("date", "__leg").agg(
        pl.col("weight").abs().sum().alias("__size"),
        ((pl.col("weight").abs() * pl.col("beta")).sum() / pl.col("weight").abs().filter(has).sum()).alias("__b"))
        .with_columns(pl.col("__b").fill_nan(None).clip(lower_bound=MIN_LEG_BETA)))   # no betas: 0/0
    b = legs.pivot(on="__leg", index="date", values="__b").rename({"1": "__bl", "-1": "__bs"})
    b = b.with_columns(pl.when(pl.col("__bl").is_null() | pl.col("__bs").is_null())
                       .then(pl.lit(1.0)).otherwise(pl.col("__bs") / (pl.col("__bl") + pl.col("__bs")) * 2)
                       .alias("__long"))
    target = (b.select("date", (pl.col("__long") * gross / 2).alias("__l"), ((2 - pl.col("__long")) * gross / 2)
                       .alias("__s")))
    out = (w.join(legs.select("date", "__leg", "__size"), on=["date", "__leg"]).join(target, on="date")
           .with_columns((pl.col("weight") / pl.col("__size")
                          * pl.when(pl.col("__leg") > 0).then(pl.col("__l")).otherwise(pl.col("__s"))).alias("weight")))
    return out.select(weights.columns).sort("date", "security_id")


def quintile_portfolio(panel: pl.DataFrame, signal: str, universe: int, frequency: str, k: int) -> pl.DataFrame:
    """Equal weights in quintile k (5 = the side the signal's direction expects to win), long
    only. The cut is quantile_weights' own: quintile 5 holds the names of the long-only book and
    quintile 1 those of the long-short book's short leg."""
    from neural_processor import SIGNALS
    if k not in QUINTILES:
        raise ValueError(f"k must be one of {QUINTILES}")
    p = _sortable(panel, signal, universe, frequency)
    x = (pl.col(signal) * SIGNALS[signal].direction)
    pct = (x.rank("ordinal").over("date") - 0.5) / pl.len().over("date")
    p = p.filter(x.is_finite()).with_columns((pct * 5).ceil().clip(1, 5).cast(pl.Int8).alias("quintile"))
    return (p.filter(pl.col("quintile") == k)
            .with_columns((1.0 / pl.len().over("date")).alias("weight"))
            .select("date", "security_id", "weight", "ticker", "sector", "issuer_market_cap")
            .sort("date", "security_id"))


def _beta(r: pl.DataFrame, col: str, market: pl.DataFrame) -> float | None:
    j = r.select("date", col).join(market.select("date", pl.col("ret").alias("__m")), on="date").drop_nulls()
    var = float(j["__m"].var()) if j.height > 20 else 0.0
    return float(j.select(pl.cov(col, "__m")).item()) / var if var > 0 else None


def _row(d: pl.DataFrame, col: str, market: pl.DataFrame | None) -> dict:
    return {**stats(d[col]), "beta": _beta(d, col, market) if market is not None else None}


@dataclass
class FactorResult:
    """daily: book, universe, frequency, then the engine's daily columns (gross: no trading costs
    and no borrow; net: after the $1M book's costs and borrow). quintiles: universe, quintile and
    the same daily columns, rebalanced QUINTILE_FREQUENCY. market: SPY's daily total return.
    coverage: universe, average names with the signal per date, first signal date."""

    signal: str
    daily: pl.DataFrame
    quintiles: pl.DataFrame
    market: pl.DataFrame
    coverage: pl.DataFrame

    def _cells(self, book: str):
        """(universe, frequency, daily frame) from the largest universe down, daily first."""
        cells = self.daily.filter(pl.col("book") == book).sort("date").partition_by(
            ["universe", "frequency"], as_dict=True)
        for (u, f) in sorted(cells, key=lambda k: (-k[0], FREQUENCIES.index(k[1]))):
            yield u, f, cells[(u, f)]

    def table(self, book: str = "long-short") -> pl.DataFrame:
        """One row per universe, frequency and cost case: return statistics, drawdowns (depth and
        durations in trading days) and beta to SPY; turnover and costs a year on the $1M rows."""
        rows = []
        for u, f, d in self._cells(book):
            years = d.height / YEAR
            for case, col in CASES:
                row = {"universe": u, "frequency": f, "costs": case, **_row(d, col, self.market)}
                if case == "$1M":
                    traded = float(d["turnover"].sum())
                    row |= {"turnover_per_year": traded / years,
                            "trading_cost_per_year": float(d["cost"].sum()) / years,
                            "borrow_per_year": float(d["borrow"].sum()) / years,
                            "cost_bps_per_unit": float(d["cost"].sum()) / traded * 1e4 if traded else None}
                rows.append(row)
        return _ordered(pl.DataFrame(rows))

    def legs(self, book: str = "long-short") -> pl.DataFrame:
        """A long-short book's legs without costs (the short leg's return is the P&L of being
        short: negative when the shorted names rose)."""
        rows = [{"universe": u, "frequency": f, "long_leg": stats(d["long"])["ann_return"],
                 "short_leg": stats(d["short"])["ann_return"], "long_short": stats(d["gross"])["ann_return"]}
                for u, f, d in self._cells(book)]
        return _ordered(pl.DataFrame(rows))

    def years(self, costs: str = "zero", book: str = "long-short") -> pl.DataFrame:
        """Calendar-year returns: one row per year, one column per universe and frequency."""
        col = dict(CASES)[costs]
        parts = [by_year(d).select("year", pl.col(col).alias(f"top {u} {f}")) for u, f, d in self._cells(book)]
        out = parts[0]
        for p in parts[1:]:
            out = out.join(p, on="year", how="full", coalesce=True)
        return out.sort("year")

    def growth(self, book: str = "long-short") -> pl.DataFrame:
        """date, universe, frequency, zero, $1M: growth of $1 in each cell."""
        return (self.daily.filter(pl.col("book") == book).sort("date").with_columns(
            (1 + pl.col("gross")).cum_prod().over(["universe", "frequency"]).alias("zero"),
            (1 + pl.col("net")).cum_prod().over(["universe", "frequency"]).alias("$1M"))
            .select("date", "universe", "frequency", "zero", "$1M"))

    def spy(self) -> pl.DataFrame:
        """SPY over the same days, with the same statistics (beta 1 by construction)."""
        days = self.daily.select("date").unique()
        m = self.market.join(days, on="date").sort("date")
        return pl.DataFrame([{"series": "SPY", **_row(m, "ret", self.market)}])

    def quintile_table(self) -> pl.DataFrame:
        """One row per universe, quintile and cost case, with the table's statistics, plus each
        quintile's return a year (arithmetic: mean daily x 252) minus the average of the five
        (`vs_average`): what sorting on the signal adds."""
        rows = []
        for (u, k), d in self.quintiles.sort("date").partition_by(["universe", "quintile"], as_dict=True).items():
            years = d.height / YEAR
            for case, col in CASES:
                rows.append({"universe": u, "quintile": k, "costs": case, "mean_return": float(d[col].mean()) * YEAR,
                             **_row(d, col, self.market),
                             "turnover_per_year": float(d["turnover"].sum()) / years if case == "$1M" else None})
        t = pl.DataFrame(rows)
        t = t.with_columns((pl.col("mean_return") - pl.col("mean_return").mean().over("universe", "costs"))
                           .alias("vs_average"))
        return t.sort(pl.col("universe"), "costs", "quintile", descending=[True, True, False]).select(
            "universe", "quintile", "costs", "vs_average", *[c for c in t.columns if c not in
                                                              ("universe", "quintile", "costs", "vs_average")])

    def quintile_growth(self) -> pl.DataFrame:
        """date, universe, quintile, zero: growth of $1 in each quintile without costs."""
        return (self.quintiles.sort("date").with_columns(
            (1 + pl.col("gross")).cum_prod().over(["universe", "quintile"]).alias("zero"))
            .select("date", "universe", "quintile", "zero"))


def percent(df: pl.DataFrame) -> pl.DataFrame:
    """For display: returns, drawdowns and costs a year in percent; ratios, t-stats, beta,
    turnover (a multiple of capital), bp and days as they are; every float to 2 decimals."""
    def ratio(c: str) -> bool:
        return (c.startswith(("sharpe", "sortino", "calmar", "t_", "beta"))
                or any(k in c for k in ("turnover", "bps", "names", "days")))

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
        status = self.engine.vinculum.status()
        self.through = date.fromisoformat(str(status["through"])[:10])
        # When the stores were last built: a rebuild (corrected splits, dividends, share counts)
        # makes new cache files even when it reaches the same day.
        built = self.engine.store.coverage().filter(pl.col("dataset").is_in(["identity", "bars_day"]))
        self.data_version = {**dict(built.select("dataset", "updated_at").sort("dataset").iter_rows()),
                             "vinculum": status.get("built_at")}

    def _cached(self, name: str, make, folder: str | None = None) -> pl.DataFrame:
        grid = {k: v for k, v in self.config.items() if k != "factors"}   # the factor list changes no run
        key = json.dumps({"config": grid, "through": self.through, "data": self.data_version}, sort_keys=True, default=str)
        path = self.cache / (folder or self.signal) / f"{name}_{hashlib.sha256(key.encode()).hexdigest()[:10]}.parquet"
        if path.exists():
            return pl.read_parquet(path)
        df = make()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")   # studies running in parallel share the beta panel
        df.write_parquet(tmp)
        os.replace(tmp, path)
        return df

    def betas(self) -> pl.DataFrame:
        """date, security_id, beta: each name's 252-day beta to SPY on every trading day (the
        neural-processor signal beta_12m, known at that day's close), for the largest universe.
        One panel for all factors (_cache/beta_12m/)."""
        return self._cached("panel", lambda: self.processor.panel(
            ["beta_12m"], start=self.config["start"], end=self.through, top=max(self.config["universes"]),
            freq="1d", rebalance="daily").select("date", "security_id", pl.col("beta_12m").alias("beta")),
            folder="beta_12m")

    def leg_sizes(self) -> pl.DataFrame:
        """The beta-neutral book's average leg sizes per universe and frequency (each leg is 1 in
        the dollar-neutral book): long, short, and the net dollar exposure they leave."""
        panel, betas, q = self.panel(), self.betas(), self.config["quantile"]
        rows = []
        for u in self.config["universes"]:
            for f in self.config["frequencies"]:
                w = portfolio(panel, self.signal, u, f, q, "beta-neutral", betas)
                s = w.group_by("date").agg(pl.col("weight").filter(pl.col("weight") > 0).sum().alias("long"),
                                           -pl.col("weight").filter(pl.col("weight") < 0).sum().alias("short"))
                rows.append({"universe": u, "frequency": f, "long": s["long"].mean(), "short": s["short"].mean(),
                             "net": (s["long"] - s["short"]).mean()})
        return _ordered(pl.DataFrame(rows))

    def panel(self) -> pl.DataFrame:
        """The signal on every trading day for the largest universe (rank included)."""
        return self._cached("panel", lambda: self.processor.panel(
            [self.signal], start=self.config["start"], end=self.through, top=max(self.config["universes"]),
            freq="1d", rebalance="daily").select("date", "security_id", "ticker", "sector", "issuer_market_cap",
                                                   "rank", self.signal))

    def _run(self, weights: pl.DataFrame, label: str) -> pl.DataFrame:
        t0 = time.time()
        bt = self.engine.run(weights, lag=self.config["lag"], costs=CostModel(aum=self.config["aum"]))
        print(f"{label}: {weights['date'].n_unique():,} rebalances, {time.time() - t0:.0f} s", flush=True)
        return bt.daily.select(DAILY)

    def _book(self, panel: pl.DataFrame, book: str, u: int, f: str) -> pl.DataFrame:
        name = {"long-short": "", "beta-neutral": "bn_", "long-only": "long_"}[book] + f"top{u}_{f}"
        q = self.config["quantile"]
        betas = self.betas() if book == "beta-neutral" else None
        return self._cached(name, lambda: self._run(portfolio(panel, self.signal, u, f, q, book, betas),
                                                    f"{book} top {u} {f}"))

    def run(self) -> FactorResult:
        panel = self.panel()
        parts, quint, cover = [], [], []
        for book in BOOKS:
            for u in self.config["universes"]:
                for f in self.config["frequencies"]:
                    parts.append(self._book(panel, book, u, f).with_columns(
                        pl.lit(book).alias("book"), pl.lit(u).alias("universe"), pl.lit(f).alias("frequency")))
        if not math.isclose(self.config["quantile"], 0.2):
            raise ValueError("quintile books reuse the long-only book as quintile 5: quantile must be 0.2")
        for u in self.config["universes"]:
            for k in QUINTILES:
                if k == 5:
                    d = self._book(panel, "long-only", u, QUINTILE_FREQUENCY)
                else:
                    d = self._cached(f"q{k}_top{u}_{QUINTILE_FREQUENCY}", lambda u=u, k=k: self._run(
                        quintile_portfolio(panel, self.signal, u, QUINTILE_FREQUENCY, k),
                        f"quintile {k} top {u} {QUINTILE_FREQUENCY}"))
                quint.append(d.with_columns(pl.lit(u).alias("universe"), pl.lit(k, pl.Int8).alias("quintile")))
            has = panel.filter(pl.col("rank") <= u, pl.col(self.signal).is_not_null())
            cover.append({"universe": u, "names_per_date": has.group_by("date").len()["len"].mean(),
                          "first_date": has["date"].min()})
        market = self._cached("spy", lambda: self.engine.market(self.config["start"], self.through)
                              .select("date", "ret"))
        return FactorResult(self.signal, pl.concat(parts).select("book", "universe", "frequency", *DAILY),
                            pl.concat(quint).select("universe", "quintile", *DAILY), market, pl.DataFrame(cover))
