# temporal-vortex

Trend following across 20 ETFs: US and non-US stocks, Treasuries, credit, gold and silver,
commodities, real estate and currencies. Each ETF is held while it is in an uptrend and moved to
cash (SHY) when it is not, with slices sized by risk. $100,000, whole shares, rebalanced monthly.

**Goal.** A return source that does not come from picking stocks. The stock-factor studies
(`tertiary-adjunct`, `species-designation`) found nothing that survives costs and multiple
testing. Trend following is about the opposite bet: it owns whatever is rising across asset
classes and steps aside in long sell-offs.

## Protocol (fixed 2026-11-28, before any backtest of this project)

Every number is in [`configs/protocol.toml`](configs/protocol.toml). It was committed before
the first run, and the git history shows that. Anything changed later goes under "Deviations".

**What was already known.** The broad history of trend following is public:
- it did well in 2008 and 2022;
- it went through a long drought in 2011-2019.

I knew this when writing the protocol, so the holdout (2016 on) cannot be fully unseen. The
protocol limits what can be fitted to it:
- the ETFs are chosen by asset class and data history;
- the three rules are the textbook ones;
- their parameters are the published defaults.

The rules:

1. **Basket.** Twenty ETFs, in six groups:

   | Group | ETFs |
   |---|---|
   | US stocks | SPY, QQQ, IWM |
   | Non-US stocks | EFA, EEM, EWJ, VGK |
   | Treasuries | TLT, IEF, TIP |
   | Credit | LQD, HYG |
   | Real assets | GLD, SLV, DBC, USO, VNQ |
   | Currencies | UUP, FXE, FXY |

   An ETF joins once its first bar is a year old. Sector funds are left out because they would
   double the weight on US stocks. SHY (1-3 year Treasuries) is the cash.
2. **Sizes.** Each eligible ETF gets a slice proportional to 1 / its volatility over the last
   63 sessions. The slices sum to 1, and none may exceed 25% (the excess goes to SHY). No
   leverage, no shorts.
3. **Three trend rules, no others.** All use dividend-adjusted prices.
   - **T1** (Moskowitz, Ooi and Pedersen 2012): hold the slice if the ETF's total return over
     the last 252 sessions beats SHY's.
   - **T2** (Faber 2007): hold it if the last month-end price is above the average of the last
     10 month-end prices.
   - **T3:** hold the share of the slice equal to the share of four lookbacks (21, 63, 126 and
     252 sessions) over which the ETF beat SHY.

   An unheld slice sits in SHY.
4. **Trading.** Signals are taken at each month's last close, and trades happen at the next
   session's close with market-on-close orders.
   - Targets are rounded to whole shares at $100,000. Positions under $250 are dropped.
   - Costs: the fitted half-spread, square-root impact at $100k, and IBKR Pro tiered
     commission ($0.0035 a share, $0.35 minimum).
5. **Periods.** Development runs 2005-2015 (2008-08 to 2015 after Deviation 1), and the rule is
   chosen there. The holdout runs from
   2016 to the last stored session, once, after the choice.
6. **Choosing.** The rule with the best development Sharpe ratio is chosen. All Sharpe ratios
   are on daily net returns in excess of SHY's. The deflated Sharpe ratio accounts for the
   three trials.
7. **Go.** All must hold:
   - development deflated Sharpe ≥ 0.90;
   - development Sharpe still positive with trades a day later (lag 2) and with every cost
     doubled;
   - holdout net Sharpe ≥ 0.40 and max drawdown no worse than -20%;
   - holdout Sharpe above the **always-on** book: the same slices, never stepping aside. If
     the trend rule does not beat simply holding the basket, it adds nothing.

   Reported, not judged:
   - correlation with SPY;
   - returns in SPY's worst tenth of months;
   - 2008, the 2020 crash, and 2022.

   If the chosen rule passes, it goes to paper trading under a protocol of its own. If not,
   nothing is traded.

## Deviations

Changes to the protocol live in [`configs/deviations.toml`](configs/deviations.toml), which
`load()` applies on top of `protocol.toml`, so the committed protocol stays as it was.

1. **Development starts in August 2008, not January 2005** (2026-11-28, before any development
   result).
   - Massive's dividend records for most of the basket begin in 2007: April for the bond ETFs,
     December for the non-US stock ETFs. Before that, the "total" returns of bond ETFs are price
     only, about 3-4% a year too low.
   - A 2005 start would have sized and timed bond ETFs on returns that miss their coupons, and
     compared them with a SHY that also misses its coupons.
   - Every 252-session lookback is complete from the 2008-07-31 signal on, so development runs
     2008-08 to 2015 (7.4 years, starting in the 2008 crash). The holdout is unchanged.
   - What had been seen: one smoke test of T1 over 2005-2006, inside the dropped years.
   - Left as is: QQQ's dividends start in 2011, so its returns before then miss a yield under
     1% a year.

**Data fix, after the first development run.** The security master split two of the
basket's ETFs in two:
- QQQ at its 2011 ticker change from QQQQ;
- USO at its 2020 reverse split, which came with a new FIGI.

So the first run left out QQQ before March 2011 and USO before April 2020. Two documented link
overrides in `massive-subspace-stream` (`_identity/overrides.csv`, with identity checks) now join
each into one security.

This is a fix to the data, not to the protocol: the basket was always these twenty. It changed
the result for the worse. The first run chose T2 with a deflated Sharpe of 0.914 (a pass); the
corrected basket gives 0.886 (a fail). Both numbers are recorded here.

## Run

```bash
uv run pytest projects/temporal-vortex
```

Notebooks in `notebooks/` (results committed). Reusable code in `src/temporal_vortex/`.

## Results

### Development, 2008-08 to 2015 (notebooks 00 and 01)

**No-go: the development gate fails, narrowly.** The protocol's decision is no-go, whatever the
holdout shows (it was then run anyway; see below).

| | T1 | **T2** (chosen) | T3 | Always on |
|---|---|---|---|---|
| Net Sharpe ratio (vs SHY) | 0.43 | **0.46** | 0.45 | 0.27 |
| Annual return, net | 3.2% | 3.4% | 3.1% | 3.1% |
| Volatility | 4.8% | 4.8% | 4.2% | 7.2% |
| Max drawdown | -6.2% | -5.1% | -5.3% | -17.2% |
| Monthly correlation with SPY | 0.47 | 0.39 | 0.45 | 0.79 |

- **Deflated Sharpe ratio of T2: 0.886, under the 0.90 required.**
  - The other development checks pass: lag 2 gives 0.47, doubled costs 0.44.
  - The shortfall is mostly the short period. Deviation 1 left 7.4 years, and that is too short
    for a 0.46 Sharpe ratio.
- **The trend filter does what it is for.** Against holding the basket all the time, it:
  - raised the Sharpe ratio from 0.27 to 0.46;
  - cut the worst drawdown from -17% to -5%;
  - lost 0.6% in SPY's worst tenth of months, which averaged -9.1% (always-on: -3.6%);
  - made +4.2% in Aug-Dec 2008, while SPY fell 27.5%.
- **It earns little in absolute terms:** 3.4% a year at 4.8% volatility, against 1.3% for SHY.
  Unlevered inverse-volatility sizing makes it a bond-heavy, low-risk book.
- **Costs at $100,000 are negligible:** about 14 orders a month and $67 a year in commission.

### Holdout, 2016 to 2026-11-27 (notebook 02)

Run once, after the development verdict, at the user's request (and again unchanged on 2026-11-30 on the
rebuilt data, decisions as before). **Still no-go:** T2 passes every
holdout test, but not the development gate.

| | T2 | Always on | SPY | SHY |
|---|---|---|---|---|
| Net Sharpe ratio (vs SHY) | **0.56** (needs 0.40) | 0.56 | | |
| Annual return | 3.9% | 5.0% | 14.4% | 1.7% |
| Max drawdown | **-8%** (limit -20%) | -17% | | |
| 20 Feb-23 Mar 2020 | -4.5% | -12.5% | -33.7% | |
| 2022 | -5.1% | -11.2% | -18.2% | -3.9% |

| Criterion | Value | Pass |
|---|---|---|
| Development deflated Sharpe ≥ 0.90 | 0.886 | no |
| Development Sharpe with lag 2 / doubled costs > 0 | 0.47 / 0.44 | yes |
| Holdout Sharpe ≥ 0.40 | 0.56 | yes |
| Holdout max drawdown ≥ -20% | -8% | yes |
| Holdout Sharpe above always-on | 0.562 vs 0.560 | yes, by a hair |

- **Development and holdout agree** (Sharpe 0.46 and 0.56), unlike tertiary-adjunct's long-only
  book, which flipped from losing to winning.
- **In the holdout the trend filter bought safety, not a better ratio.** Against holding the
  basket, it gave up about 1% a year and halved the drawdown.
- **It earns about 2% a year over short Treasuries.** It is a cautious multi-asset book with a
  crash brake, not a source of high returns.
- **A paper test would need a protocol of its own,** written first. That protocol should say
  what the trend rule is for: smaller crash losses, since higher returns are not on offer.

