# species-designation

Does it pay to hold cheap stocks against expensive ones, profitable against unprofitable,
winners against losers? Twelve well-known single factors, each in its own notebook, through the
same grid: three rebalance frequencies, three size universes, and each run without costs and
with the costs of a $1M book.

**Question per factor.** Does sorting on the factor separate winners from losers? Three views:

- **Long-short:** long the fifth of the universe that the literature expects to win, short the
  fifth it expects to lose. For the earnings yield (the inverse of P/E), that is long the lowest
  P/E against short the highest.
- **Beta-neutral long-short:** the same two fifths, with the legs resized so that the book
  carries no market beta.
- **Long-only:** the winning fifth alone, fully invested, against SPY.
- **Quintiles:** all five fifths, each held alone, to see whether returns rise from Q1 to Q5.

## Method

- **Universes:** top 1,000, 500 and 100 by issuer market cap, ranked again on every signal date
  (vinculum ranks, survivorship free).
- **Signals:** `neural-processor`, point in time, computed for every trading day (a ratio to
  market cap moves with the price every day). A name without the signal is left out of that
  day's sort.
- **Rebalancing:** daily, weekly (the last trading day of each week) or biweekly (that day in
  every second week). The signal is taken at a close and traded at the next close (lag 1).
- **Books:** equal weights. Every book drifts between rebalances and trades back to target at
  each one.
  - *long-short:* +1 long and −1 short (gross 2, dollar neutral);
  - *beta-neutral:* the same names and gross, with the long leg at 2·β_short / (β_long + β_short)
    and the short leg at 2·β_long / (β_long + β_short). A leg's beta is the mean 252-day beta to
    SPY of its names on the signal date (neural-processor's `beta_12m`, one panel shared by all
    factors). The realized beta of every book is in its table;
  - *long-only:* the top fifth, weights summing to 1, no borrow;
  - *quintiles:* each fifth alone. They are rebalanced biweekly only, the frequency with the best
    net return in most cells; all three frequencies would mean 45 more backtests per factor.
    Q5 is the long-only biweekly book, and Q1 holds the long-short book's short leg (the tests
    check both).
- **Costs ($1M book):** `unimatrix-zero`'s `CostModel(aum=1_000_000)`:
  - the effective half-spread fitted from trades and quotes (decision 0017), year by year;
  - 1 bp commission;
  - square-root market impact for $1M;
  - borrow on the shorts: 25 bp a year, or 300 bp when short interest exceeds 20% of float.
- **Zero costs:** the same run's gross return, with no trading costs and no borrow. Both cases
  hold the same positions, so the difference between them is the costs alone. (A separate
  `NO_COSTS` run gives the same daily returns to within 0.0002%: borrow slightly shrinks the
  NAV that the gross P&L is divided by.)
- **Statistics** for every backtest, without costs and with them:
  - annual return, volatility, Sharpe, Sortino (downside deviation of losing days) and t-stat;
  - max drawdown and Calmar (annual return / max drawdown);
  - the longest and the average drawdown duration in trading days (a run below a previous peak;
    one still open at the end counts so far);
  - beta to SPY;
  - turnover and costs a year.

  The ratios and durations come from `unimatrix_zero.stats`.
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
uv run jupyter nbconvert --to notebook --execute --inplace 01_earnings_yield.ipynb   # ~30 minutes
```

The grid is in `configs/grid.toml`, and the code in `src/species_designation/`
(`FactorStudy`, `FactorResult`, `rebalance_dates`, `portfolio`, `beta_neutral`, `quintile_portfolio`). Each panel and each run is cached
under `_cache/` (git-ignored), keyed by the grid, the last stored session and when the stores were
last built. A re-run after new or rebuilt data recomputes; a re-run on the same data reads the cache. `99_summary` reads the twelve
factors' caches, so run it after the factor notebooks.

## Results (2012-01 to 2026-11-27, run 2026-11-30)

### Long-short

Long-short return in percent a year, **rebalanced biweekly**, shown as *zero costs / $1M
costs*. Biweekly had the best net return in 26 of the 36 factor-universe pairs. The last column
shows what daily rebalancing does to the top 1,000 after costs. Every cell, at every
frequency, is in the notebooks.

| Factor | Top 1,000 | Top 500 | Top 100 | Top 1,000 daily, $1M |
|---|---|---|---|---|
| `earnings_yield` (low P/E) | −0.1 / −1.0 | −0.9 / −1.6 | −7.5 / −8.1 | −1.9 |
| `book_to_market` (low P/B) | −3.2 / −3.9 | −4.1 / −4.7 | −6.2 / −6.8 | −5.3 |
| `fcf_yield` | **+5.0 / +4.0** | **+6.2 / +5.4** | +1.2 / +0.4 | +3.1 |
| `ebit_to_ev` | −2.3 / −3.2 | −3.2 / −3.9 | −9.8 / −10.4 | −4.4 |
| `roe` | +2.7 / +1.9 | +1.7 / +1.0 | +1.2 / +0.5 | +1.2 |
| `accruals` | +1.0 / +0.1 | +1.9 / +1.2 | **+4.7 / +4.0** | −0.4 |
| `asset_growth` | +0.6 / −0.3 | −1.5 / −2.3 | −4.3 / −5.0 | −1.4 |
| `share_issuance` | +3.8 / +3.0 | +1.6 / +0.9 | −2.3 / −3.0 | +1.6 |
| `momentum_12_1` | +3.6 / +1.9 | +3.6 / +2.2 | +2.9 / +1.6 | +0.1 |
| `reversal_1m` | +2.4 / −1.4 | +1.0 / −2.2 | −1.3 / −4.0 | −7.0 |
| `volatility_3m` (low vol) | −3.3 / −4.6 | −5.5 / −6.6 | −9.2 / −10.1 | −5.6 |
| `si_pct_float` (from 2018) | −0.0 / −1.2 | −0.2 / −1.2 | −4.6 / −5.5 | −2.2 |

- **Low P/E against high P/E did not pay.** It was about zero in the top 1,000 and 500, and −7.5%
  a year in the top 100. The cheap fifth returned about 12% a year, but the expensive fifth rose
  as much or more. It lost 31-38% in 2020 and made 26-44% in 2022. P/B and EV/EBIT did worse.
- **What paid:**
  - free-cash-flow yield, the best of the twelve: +5.4% a year net in the top 500, Sharpe
    ratio 0.47;
  - accruals in the top 100;
  - share issuance in the top 1,000;
  - momentum;
  - ROE.
- **Low volatility lost**, but the book is dollar neutral, not beta neutral. Being long
  low-beta names and short high-beta ones makes it short the market, so this tests the market
  more than the anomaly.
- **Nothing is significant after 108 tries.** The largest t-stat is 2.2 (FCF yield, top 500,
  zero costs), and 1.8 after costs. A single period (2012-2026), in which large-cap growth won,
  decides most of the signs.
- **Rebalancing frequency:**
  - before costs, daily is usually best (23 of 36 pairs), but by little;
  - after costs, biweekly wins: daily triples turnover (median 29x capital a year, against
    11x), and the median cost drag is 1.7% a year daily against 0.8% biweekly;
  - short-term reversal shows it most: +2.8% before costs and −7.0% after when rebalanced
    daily (168x turnover).
- **What $1M pays per dollar traded:** about 6.2 bp in the top 1,000, 4.8 bp in the top 500
  and 4.0 bp in the top 100 (half-spread, 1 bp commission, impact). Borrow adds 0.25-0.4% a
  year. Impact is small at this size; spreads and turnover decide the cost.

### Beta-neutral long-short

The same names as the long-short books, with the legs resized to a zero beta at the same gross
of 2. The table shows the net return in % a year, rebalanced biweekly with $1M costs, as
*dollar-neutral / beta-neutral*:

| Factor | Top 1,000 | Top 500 | Top 100 |
|---|---|---|---|
| `earnings_yield` (low P/E) | −1.0 / +0.4 | −1.6 / −0.5 | −8.1 / −5.8 |
| `book_to_market` (low P/B) | −3.9 / −4.7 | −4.7 / −5.2 | −6.8 / −7.8 |
| `fcf_yield` | +4.0 / +4.5 | +5.4 / +6.2 | +0.4 / +3.9 |
| `ebit_to_ev` | −3.2 / −1.2 | −3.9 / −1.9 | −10.4 / −4.5 |
| `roe` | +1.9 / +4.0 | +1.0 / +2.7 | +0.5 / +2.8 |
| `accruals` | +0.1 / −0.3 | +1.2 / +1.0 | +4.0 / +4.5 |
| `asset_growth` | −0.3 / −0.1 | −2.3 / −1.6 | −5.0 / −2.9 |
| `share_issuance` | +3.0 / +4.7 | +0.9 / +2.7 | −3.0 / −0.9 |
| `momentum_12_1` | +1.9 / +2.3 | +2.2 / +1.9 | +1.6 / −0.7 |
| `reversal_1m` | −1.4 / −1.1 | −2.2 / −1.3 | −4.0 / −1.4 |
| `volatility_3m` (low vol) | −4.6 / +4.3 | −6.6 / +3.4 | −10.1 / +0.2 |
| `si_pct_float` (from 2018) | −1.2 / +1.4 | −1.2 / +1.4 | −5.5 / +1.4 |

- **The hedge works:** realized betas are within ±0.10 in every cell, against −0.81 to +0.32
  for the dollar-neutral books.
- **Beta-neutral beat dollar-neutral in 29 of the 36 factor-universe pairs**, by the most where
  the dollar-neutral book was short the market:
  - low volatility turns from −4.6% to +4.3% a year in the top 1,000. The calm-against-volatile
    anomaly is real once the market is hedged; the dollar-neutral loss was the market's rise.
  - FCF yield, ROE, share issuance and short interest also improve.
- **Value stays negative.** Book to market loses 4.7-7.8% a year, and P/E 5.8% in the top 100:
  its loss was not a market bet.
- **The best book in the grid:** FCF yield, top 500, beta-neutral. It returns +6.2% a year
  after costs, with a Sharpe ratio of 0.57 and a t-stat of 2.2. It is the only book with a net
  t-stat above 2 at every frequency (ROE in the top 1,000 touches 2.0 biweekly). After 216 long-short backtests that is still within what
  luck produces.

### Long-only: the top fifth alone

Rebalanced biweekly, with $1M costs. Each cell is *return % a year / Sharpe ratio / max
drawdown %*. SPY over the same years: **14.4 / 0.89 / −34**.

| Factor | Top 1,000 | Top 500 | Top 100 |
|---|---|---|---|
| `earnings_yield` (low P/E) | 11.5 / 0.64 / −50 | 11.7 / 0.68 / −46 | 9.1 / 0.56 / −38 |
| `book_to_market` (low P/B) | 10.8 / 0.60 / −50 | 11.5 / 0.66 / −46 | 9.9 / 0.59 / −45 |
| `fcf_yield` | 13.4 / 0.74 / −46 | 14.6 / 0.85 / −40 | 12.2 / 0.79 / −32 |
| `ebit_to_ev` | 10.6 / 0.62 / −48 | 11.1 / 0.68 / −41 | 8.9 / 0.60 / −31 |
| `roe` | 13.6 / 0.82 / −37 | 13.4 / 0.83 / −35 | 14.0 / 0.84 / −33 |
| `accruals` | 12.2 / 0.66 / −38 | 13.7 / 0.77 / −34 | **16.5 / 0.93 / −32** |
| `asset_growth` | 11.5 / 0.70 / −41 | 11.2 / 0.72 / −37 | 12.8 / 0.84 / −31 |
| `share_issuance` | 14.5 / 0.83 / −45 | 14.8 / 0.88 / −40 | 13.9 / 0.82 / −37 |
| `momentum_12_1` | 13.2 / 0.68 / −37 | 13.7 / 0.72 / −34 | 15.0 / 0.72 / −42 |
| `reversal_1m` | 9.8 / 0.52 / −47 | 11.2 / 0.60 / −44 | 11.1 / 0.60 / −36 |
| `volatility_3m` (low vol) | 10.1 / 0.81 / −37 | 10.4 / 0.84 / −34 | 8.9 / 0.73 / −31 |
| `si_pct_float` (from 2018; SPY 13.3 / 0.75 / −34) | 10.2 / 0.62 / −39 | 11.8 / 0.72 / −37 | 14.2 / 0.84 / −33 |

- **Low P/E long-only made 9-12% a year against SPY's 14.4%.** The value books trailed SPY by
  2.7-5.5 points a year.
- **Higher Sharpe ratio than SPY:** only accruals in the top 100 (0.93), and, from 2018, the
  least shorted top-100 names (0.84 against SPY's 0.75 over those years).
- **Close to SPY:** FCF yield, ROE and share issuance in the top 500 earn its return, with a
  little less Sharpe ratio.
- **Low volatility** came close to SPY's Sharpe ratio at a beta of 0.62-0.65.
- **Drawdowns:** equal-weighted books fell further than SPY in 2020 (−31% to −50%).

### Quintiles, drawdown durations, Sortino and Calmar

- **Quintile staircases.** Each quintile alone (biweekly, zero costs) rises at every step from
  Q1 to Q5 in the top 1,000 for FCF yield, ROE, share issuance and short-term reversal.
- **Inverted:** P/E in the top 100, and low volatility in the top 500 and 100 (in raw
  returns).
- **Elsewhere one end does the work,** typically a bad Q1 (FCF yield, top 100) or a good Q5
  (accruals, momentum).
- **Drawdown durations ($1M costs):**
  - the value long-short books and low volatility spent 2,250-3,740 trading days (9-15 years)
    below an early peak; most never recovered;
  - FCF yield's longest drawdown is about 1,000 days, and SPY's 488;
  - long-only books' longest drawdowns run 320-820 days.
- **Calmar:** the best long-short book (FCF yield, top 500) reaches 0.19, against SPY's 0.43.
  Sortino ranks the books as the Sharpe ratio does.
