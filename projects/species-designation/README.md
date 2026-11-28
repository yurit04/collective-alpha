# species-designation

Does it pay to hold cheap stocks against expensive ones, profitable against unprofitable,
winners against losers? Twelve well-known single factors, each in its own notebook, through the
same grid: three rebalance frequencies, three size universes, and each run without costs and
with the costs of a $1M book.

**Question per factor.** The return of a long-short quintile book: long the fifth of the
universe the literature expects to win, short the fifth it expects to lose. For the
earnings yield (the inverse of P/E), that is long the lowest P/E against short the highest.

## Method

- **Universes:** top 1,000, 500 and 100 by issuer market cap, ranked again on every signal date
  (vinculum ranks, survivorship free).
- **Signals:** `neural-processor`, point in time, computed for every trading day (a ratio to
  market cap moves with the price every day). A name without the signal is left out of that
  day's sort.
- **Rebalancing:** daily, weekly (the last trading day of each week) or biweekly (that day in
  every second week). The signal is taken at a close and traded at the next close (lag 1).
- **Book:** equal weights, +1 long and -1 short (gross 2). It drifts between rebalances and
  trades back to target at each one.
- **Costs ($1M book):** `unimatrix-zero`'s `CostModel(aum=1_000_000)`:
  - the effective half-spread fitted from trades and quotes (decision 0017), year by year;
  - 1 bp commission;
  - square-root market impact for $1M;
  - borrow on the shorts: 25 bp a year, or 300 bp when short interest exceeds 20% of float.
- **Zero costs:** the same run's gross return, with no trading costs and no borrow. Both cases
  hold the same positions, so the difference between them is the costs alone. (A separate
  `NO_COSTS` run gives the same daily returns to within 0.0002%: borrow slightly shrinks the
  NAV that the gross P&L is divided by.)
- **Period:** 2012-01 to the last stored session. Short interest starts 2018-01, when FINRA's
  data begins.

| # | Notebook | Signal | Long | Short |
|---|---|---|---|---|
| 01 | `01_earnings_yield` | net income / market cap | low P/E | high P/E |
| 02 | `02_book_to_market` | equity / market cap | low P/B | high P/B |
| 03 | `03_fcf_yield` | free cash flow / market cap | high FCF yield | low |
| 04 | `04_ebit_to_ev` | operating income / EV | low EV/EBIT | high |
| 05 | `05_roe` | net income / equity | high ROE | low |
| 06 | `06_accruals` | (net income − operating cash flow) / assets | low accruals | high |
| 07 | `07_asset_growth` | asset growth over a year | slow growers | fast |
| 08 | `08_share_issuance` | share count growth over a year | buyers back | issuers |
| 09 | `09_momentum_12_1` | return from 12 months to 1 month ago | winners | losers |
| 10 | `10_reversal_1m` | last month's return | last month's losers | winners |
| 11 | `11_volatility_3m` | 63-day volatility | low volatility | high |
| 12 | `12_si_pct_float` | short interest / float | lightly shorted | heavily shorted |
| 99 | `99_summary` | all twelve side by side | | |

## Run

```bash
uv run pytest projects/species-designation
cd projects/species-designation/notebooks
uv run jupyter nbconvert --to notebook --execute --inplace 01_earnings_yield.ipynb   # ~8 minutes
```

The grid is in `configs/grid.toml`, and the code in `src/species_designation/`
(`FactorStudy`, `FactorResult`, `rebalance_dates`, `portfolio`). Each panel and each run is cached
under `_cache/` (git-ignored), keyed by the grid and the last stored session. A re-run after new
data recomputes; a re-run on the same data reads the cache. `99_summary` reads the twelve
factors' caches, so run it after the factor notebooks.

## Results (2012-01 to 2026-11-27, run 2026-11-28)

Long-short return in percent a year, **rebalanced biweekly**, shown as *zero costs / $1M
costs*. Biweekly had the best net return in 25 of the 36 factor-universe pairs. The last column
shows what daily rebalancing does to the top 1,000 after costs. Every cell, at every
frequency, is in the notebooks.

| Factor | Top 1,000 | Top 500 | Top 100 | Top 1,000 daily, $1M |
|---|---|---|---|---|
| `earnings_yield` (low P/E) | −0.2 / −1.2 | −0.8 / −1.5 | −7.2 / −7.8 | −1.9 |
| `book_to_market` (low P/B) | −3.3 / −4.0 | −4.1 / −4.7 | −6.3 / −6.9 | −5.3 |
| `fcf_yield` | **+4.8 / +3.8** | **+6.4 / +5.5** | +1.1 / +0.3 | +3.0 |
| `ebit_to_ev` | −2.4 / −3.3 | −3.2 / −3.9 | −9.8 / −10.5 | −4.4 |
| `roe` | +2.6 / +1.8 | +1.8 / +1.1 | +1.1 / +0.4 | +1.1 |
| `accruals` | +1.0 / +0.1 | +1.9 / +1.2 | **+4.7 / +3.9** | −0.3 |
| `asset_growth` | +0.6 / −0.3 | −1.5 / −2.2 | −4.2 / −4.9 | −1.3 |
| `share_issuance` | +3.7 / +2.9 | +1.6 / +0.9 | −2.3 / −3.0 | +1.7 |
| `momentum_12_1` | +3.6 / +1.9 | +3.6 / +2.2 | +2.9 / +1.6 | +0.1 |
| `reversal_1m` | +2.5 / −1.3 | +1.0 / −2.1 | −1.3 / −4.0 | −7.0 |
| `volatility_3m` (low vol) | −3.4 / −4.7 | −5.5 / −6.5 | −9.2 / −10.1 | −5.7 |
| `si_pct_float` (from 2018) | +0.1 / −1.1 | −0.2 / −1.2 | −4.6 / −5.5 | −2.2 |

- **Low P/E against high P/E did not pay.** It was about zero in the top 1,000 and 500, and −7%
  a year in the top 100. The cheap fifth returned about 12% a year, but the expensive fifth rose
  as much or more. It lost 31-37% in 2020 and made 26-45% in 2022. P/B and EV/EBIT did worse.
- **What paid:**
  - free-cash-flow yield, the best of the twelve: +5.5% a year net in the top 500, Sharpe
    ratio 0.49;
  - accruals in the top 100;
  - share issuance in the top 1,000;
  - momentum;
  - ROE.
- **Low volatility lost**, but the book is dollar neutral, not beta neutral. Being long
  low-beta names and short high-beta ones makes it short the market, so this tests the market
  more than the anomaly.
- **Nothing is significant after 108 tries.** The largest t-stat is 2.2 (FCF yield, top 500,
  zero costs), and 1.9 after costs. A single period (2012-2026), in which large-cap growth won,
  decides most of the signs.
- **Rebalancing frequency:**
  - before costs, daily is usually best (25 of 36 pairs), but by little;
  - after costs, biweekly wins: daily triples turnover (median 29x capital a year, against
    11x), and the median cost drag is 1.7% a year daily against 0.8% biweekly;
  - short-term reversal shows it most: +2.5% before costs and −7.0% after when rebalanced
    daily (168x turnover).
- **What $1M pays per dollar traded:** about 6.2 bp in the top 1,000, 4.8 bp in the top 500
  and 4.0 bp in the top 100 (half-spread, 1 bp commission, impact). Borrow adds 0.25-0.4% a
  year. Impact is small at this size; spreads and turnover decide the cost.
