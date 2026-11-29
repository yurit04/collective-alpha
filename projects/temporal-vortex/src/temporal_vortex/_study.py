"""Study: the protocol run end to end. Basket returns -> signal table -> a rule's book ->
whole shares at the book's value -> unimatrix-zero backtest -> IBKR commission -> figures."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

import polars as pl

from ._protocol import basket, load, month_ends
from ._rules import ALWAYS_ON, RULES, book, signal_table

DAYS = 252


def _d(x: Any) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


@dataclass
class Result:
    rule: str
    weights: pl.DataFrame          # whole-share targets by signal date (ticker, weight, shares, price)
    daily: pl.DataFrame            # the engine's daily frame, net after commission; cash_ret, excess
    market: pl.DataFrame           # SPY daily total return (date, ret)
    commission: pl.DataFrame
    settings: dict = field(default_factory=dict)

    def figures(self) -> dict:
        return figures(self.daily, self.market, self.weights) | {"rule": self.rule, **self.settings}


def sharpe(r) -> float:
    s = r.drop_nulls() if isinstance(r, pl.Series) else pl.Series(r).drop_nulls()
    sd = s.std()
    return float(s.mean() / sd * math.sqrt(DAYS)) if s.len() > 1 and sd and sd > 0 else float("nan")


def figures(daily: pl.DataFrame, market: pl.DataFrame | None = None, weights: pl.DataFrame | None = None) -> dict:
    """The protocol's figures on a daily frame (date, net, excess, gross, cost, turnover, ...)."""
    from unimatrix_zero import stats

    d = daily.sort("date")
    s = stats(d["net"])
    out = {"start": d["date"].min(), "end": d["date"].max(), "years": round(d.height / DAYS, 2),
           "ann_return": s["ann_return"], "ann_vol": s["ann_vol"], "sharpe": sharpe(d["excess"]),
           "max_drawdown": s["max_drawdown"], "max_dd_days": s["max_dd_days"],
           "cash_return": stats(d["cash_ret"])["ann_return"]}
    if "turnover" in d.columns:
        out["turnover_per_year"] = float(d["turnover"].sum()) / (d.height / DAYS)
    if "gross" in d.columns:
        out["cost_drag"] = stats(d["gross"])["ann_return"] - s["ann_return"]
    if market is not None:
        j = d.select("date", "net").join(market.select("date", "ret"), on="date").drop_nulls()
        mo = (j.group_by(pl.col("date").dt.strftime("%Y-%m").alias("m"))
              .agg(((1 + pl.col("net")).product() - 1).alias("net"), ((1 + pl.col("ret")).product() - 1).alias("spy")))
        out |= {"spy_return": stats(j["ret"])["ann_return"], "corr_spy_daily": float(j.select(pl.corr("net", "ret")).item()),
                "corr_spy_monthly": float(mo.select(pl.corr("net", "spy")).item())}
    if weights is not None and "ticker" in weights.columns:
        cash = load()["universe"]["cash"]  # the same in every protocol version
        inv = weights.filter(pl.col("ticker") != cash).group_by("date").agg(pl.col("weight").sum())
        out["avg_invested"] = float(inv["weight"].mean()) if inv.height else 0.0
    return out


def doubled_costs(daily: pl.DataFrame) -> pl.DataFrame:
    """The daily frame with every cost charged twice: trading cost, borrow and commission."""
    extra = pl.col("cost").fill_null(0) + pl.col("borrow").fill_null(0) + pl.col("commission_frac").fill_null(0)
    return daily.with_columns((pl.col("net") - extra).alias("net"), (pl.col("excess") - extra).alias("excess"))


class Study:
    def __init__(self, protocol: dict | None = None, store=None, engine=None):
        self.p = protocol or load()
        if store is None or engine is None:
            from massive_subspace_stream import Store
            from unimatrix_zero import Engine

            store = store or Store()
            engine = engine or Engine(store=store)
        self.store, self.engine = store, engine
        self.capital = float(self.p["capital"])
        self._panel: pl.DataFrame | None = None
        self._signals: pl.DataFrame | None = None

    # ------------------------------------------------------------------ data
    def ids(self) -> dict[str, str]:
        """ticker -> security_id for the basket and the cash ETF (as of their latest bars)."""
        tickers = [*basket(self.p), self.p["universe"]["cash"]]
        end = self.last_session()
        b = self.store.bars(tickers, end - timedelta(days=10), end)
        ids = dict(b.sort("date").group_by("ticker").agg(pl.col("security_id").last()).iter_rows())
        missing = set(tickers) - set(ids)
        if missing:
            raise ValueError(f"no recent bars for {sorted(missing)}")
        return ids

    def last_session(self) -> date:
        return self.engine.market(date.today() - timedelta(days=30))["date"].max()

    def calendar(self, end: date | None = None) -> list[date]:
        end = end or self.last_session()
        cal = self.engine.calendar(_d(self.p["periods"]["signals_from"]) - timedelta(days=400), end + timedelta(days=40))
        return [d if isinstance(d, date) else d.date() for d in cal]

    def panel(self) -> pl.DataFrame:
        """ticker, security_id, date, ret (total), raw_close for the basket and cash, from a year
        before the first signal to the last session."""
        if self._panel is None:
            ids = self.ids()
            r = self.engine.returns(list(ids.values()), _d(self.p["periods"]["signals_from"]) - timedelta(days=500),
                                    self.last_session())
            tick = pl.DataFrame({"security_id": list(ids.values()), "ticker": list(ids)})
            self._panel = r.join(tick, on="security_id").select("ticker", "security_id", "date", "ret", "raw_close")
        return self._panel

    def signal_dates(self, start: Any = None, end: Any = None) -> list[date]:
        last = self.last_session()
        return month_ends(self.calendar(last), _d(start or self.p["periods"]["signals_from"]), _d(end) if end else last)

    def signals(self) -> pl.DataFrame:
        """The signal table on every month end from signals_from to the last session."""
        if self._signals is None:
            self._signals = signal_table(self.panel(), self.signal_dates(), self.p)
        return self._signals

    # ------------------------------------------------------------------ books and backtests
    def book(self, rule: str, start: Any, end: Any) -> pl.DataFrame:
        """A rule's unrounded weights on the month ends from the last one before `start` (so the
        book is invested from the first session) to `end`."""
        s, e = _d(start), _d(end)
        dates = self.signal_dates(end=e)
        before = [d for d in dates if d < s]
        keep = ([before[-1]] if before else []) + [d for d in dates if d >= s]
        sig = self.signals().filter(pl.col("date").is_in(keep))
        return book(sig, rule, self.p, self.ids()[self.p["universe"]["cash"]])

    def costs(self, **kw):
        from unimatrix_zero import CostModel

        return CostModel(**{"commission_bps": 0.0, "aum": self.capital, **kw})

    def backtest(self, rule: str, start: Any, end: Any, lag: int | None = None, cost_kw: dict | None = None,
                 rounded: bool = True) -> Result:
        """The rule through the engine: whole shares at the book's value on each signal date
        (from a first unrounded pass), the protocol's costs (or CostModel overrides), IBKR
        commission. daily gains cash_ret (SHY's return) and excess (net minus it)."""
        from unimatrix_zero import ib_commission, round_to_shares, with_commission

        s, e = _d(start), _d(end)
        lag = self.p["rebalance"]["lag"] if lag is None else lag
        costs = self.costs(**(cost_kw or {}))
        w = self.book(rule, s, e)
        px = self.panel().select("security_id", "date", "raw_close")
        run_from = w["date"].min()              # the month end before `start`: invested from the first session
        if rounded:
            first = self.engine.run(w.drop("ticker"), run_from, e, lag=lag, costs=costs, market="SPY")
            nav = first.daily.select("date", "nav").sort("date")
            cap = (pl.DataFrame({"date": w["date"].unique().sort()}).join_asof(nav, on="date", strategy="backward")
                   .select("date", (pl.col("nav").fill_null(1.0) * self.capital).alias("capital")))
            sh = self.p["shares"]
            w = round_to_shares(w, px, cap, 1.0, sh["min_position"], sh["min_shares_at_max"], long_only=True)
        bt = self.engine.run(w.drop("ticker"), run_from, e, lag=lag, costs=costs, market="SPY")
        c = self.p["costs"]
        comm = ib_commission(bt.trades, bt.daily, px, self.capital, c["commission_per_share"], c["commission_min"],
                             c["commission_max_pct"])
        daily = with_commission(bt.daily, comm).filter(pl.col("date") >= s)
        cash = self.panel().filter(pl.col("ticker") == self.p["universe"]["cash"]).select("date", pl.col("ret").alias("cash_ret"))
        daily = daily.join(cash, on="date", how="left").with_columns(pl.col("cash_ret").fill_null(0.0)).with_columns(
            (pl.col("net") - pl.col("cash_ret")).alias("excess"))
        return Result(rule, w, daily, bt.market.filter(pl.col("date") >= s), comm.filter(pl.col("date") >= s),
                      {"lag": lag, "costs": cost_kw or "protocol", "rounded": rounded})


def development(study: Study, rules=(*RULES, ALWAYS_ON)) -> dict[str, Result]:
    """Every rule (and the always-on book) over the development years."""
    s, e = study.p["periods"]["start"], study.p["periods"]["dev_end"]
    return {r: study.backtest(r, s, e) for r in rules}


def choose(results: dict[str, Result]) -> dict:
    """The rule with the best development Sharpe ratio (always-on excluded), its Sharpe ratio, the
    deflated Sharpe ratio against the three trials, and every trial's Sharpe ratio."""
    from unimatrix_zero import deflated_sharpe

    trials = {r: res for r, res in results.items() if r in RULES}
    srs = {r: sharpe(res.daily["excess"]) for r, res in trials.items()}
    best = max(srs, key=lambda r: srs[r])
    per_day = [v / math.sqrt(DAYS) for v in srs.values()]
    return {"rule": best, "sharpe": srs[best], "trials": srs,
            "deflated_sharpe": deflated_sharpe(trials[best].daily["excess"], per_day)}


def with_doubled_costs(result: Result) -> Result:
    return replace(result, daily=doubled_costs(result.daily), settings=result.settings | {"costs": "x2"})
