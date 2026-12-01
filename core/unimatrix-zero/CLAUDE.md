# unimatrix-zero (core, depends on neural-processor, vinculum, massive-subspace-stream)

Point-in-time backtests. User docs: README.md in this folder. Design:
docs/decisions/0008-unimatrix-zero.md.

## Public API (`from unimatrix_zero import ...`)

| Name | Use |
|---|---|
| `Engine(vinculum=None, store=None)` | `.run(weights, start, end, lag=1, costs, delisting, min_price, min_dollar_volume, market="SPY")` -> `Backtest`; `.returns(ids, start, end, delisting)`, `.market(start, end)`, `.forward_returns(panel, lag)`, `.ic(panel, cols, lag)`, `.quantile_returns(panel, col, n, lag)`, `.links()`, `.calendar(start, end)`, `.execution_dates(signal_dates, cal, lag)` (static; the one rule for signal date -> execution date, used by borg-queen too) |
| `Backtest` | `.daily`, `.trades` (with spread_bps, impact_bps, adv, vol), `.weights`, `.market`, `.settings`, `.cost_warnings`, `.data_warnings` (held through a day vinculum's `suspect_splits` flags); `.summary()`, `.by_year()`, `.exposures()` |
| `CostModel`, `NO_COSTS` | commission, spread ("fitted" default / "volume" / "estimate" / bps), `auction` (MOC fills: no spread), impact (with `aum`), borrow (GC / hard to borrow), `warn_bps` (cost warnings, default 100); `spread_cost(at)` / `unit_cost(trade, nav, at)` take the trade date (a date, year or date expression; None: the latest year) |
| `SpreadFit`, `SPREAD_FIT` | the fitted effective half-spread (adaptation-matrix `adapt calibrate`, decision 0017): `bps(at, adv, vol)` expression, `level(at)`; years outside the fit take the nearest level |
| `quantile_weights`, `rank_weights`, `top_n_weights`, `cap_weights` | signal panel -> weights (date, security_id, weight, sector, issuer_market_cap) |
| `daily_returns(bars, links, calendar, delisting)` | the return panel builder |
| `summary`, `by_year`, `exposures`, `stats` | analytics on a daily frame / weights; `stats(r)`: ann_return, ann_vol, sharpe, sortino, t_stat, max_drawdown, calmar, max_dd_days, avg_dd_days |
| `psr(r, benchmark_sr)`, `expected_max_sharpe(trial_srs)`, `deflated_sharpe(r, trial_srs)` | probabilistic and deflated Sharpe ratios (Bailey and Lopez de Prado); per-period Sharpe ratios, stdlib only |
| `round_to_shares(weights, prices, capital, max_weight, min_position, min_shares_at_max, long_only)` | a small book in whole shares at the signal-date close |
| `ib_commission(trades, daily, prices, capital, per_share, minimum, max_pct)`, `with_commission(daily, commission)` | IBKR Pro per-share commission on a Backtest's trades, taken from net |

## Internals (private)

```
_returns.py    daily returns: successor splice, delisting rows, ADV, vol, Abdi-Ranaldo spread
_weights.py    portfolio builders, orientation by SIGNALS direction, sector neutrality, caps
_costs.py      CostModel, SpreadFit and SPREAD_FIT (numbers from `adapt calibrate`)
_engine.py     Engine (period loop: rebalance from drifted weights, hold, borrow), screens, cache
_analytics.py  statistics, by year, exposures, PSR / deflated Sharpe
_shares.py     whole shares, IBKR per-share commission
```

Invariants:
- Weights are dated by signal date; execution is `lag` trading days later at the close (a signal
  dated on a non-trading day counts from the last trading day on or before it). Never
  let a return on or before the execution date accrue to new weights.
- Weights are fractions of NAV; long-short legs +1 / -1. Positions drift between rebalances,
  and turnover is measured against the drifted weights (two-sided, initial build included).
- The end of the data is the market's last bar, never the portfolio's (a delisted security's
  last day must not look like the end of the data).
- Delisted positions are cash after their delisting row; closing them costs nothing.
- A daily return above +300% is a data break (return 0, `break` set), never P&L.
- A target with no bar on its execution date is dropped (leg rescaled), never "bought".
- Every signal date is a rebalance: zero weights, or a date whose names are all dropped, is cash
  until the next date (decision 0020). Null weights are dropped. Two dates with one execution
  date: the later one. `settings["rebalances"]` counts them.
- Drawdowns start from 1 (the capital), not from the first day's value.
- `round_to_shares`: whole shares; weight == shares x price / capital; a date with nothing left
  keeps one 0 row. `with_commission` recompounds `nav`.
- `min_price` / `min_dollar_volume` are tradability rules (mandates, capacity), off by default.
  Never use them to hide data errors: those surface in `cost_warnings` / `data_warnings` and
  belong to vinculum.
- Large one-day falls are P&L, never zeroed (most are real: failed trials, frauds). A fall that
  looks like a missing split is listed in `data_warnings` and warned once; the fix belongs in
  the data (Massive's identity overrides), not here.
- Successors: relabel weights and returns with neural_processor.relabel; returns across a link
  come from raw closes.
- Sort before any shift or rolling window: polars joins do not keep row order.
- `SPREAD_FIT` holds numbers fitted by adaptation-matrix (`adapt calibrate` says whether they
  still match the archive). Change them only by refitting, and record why in decision 0017.
  Pass the trade date to `spread_cost` wherever one exists, so history pays its own year's level.
