# 0020: a flat date is a target, an idle day is a return

Date: 2026-11-30. Status: accepted.

## Problem
Two silent choices in the backtesters changed results without saying so:

- **Flat dates (unimatrix-zero).** `Engine.run` grouped the weights left after its filters. A
  signal date whose weights were all zero, or all dropped (`min_price`, `min_dollar_volume`, no
  bar on the execution date), disappeared, and the engine held the previous book through it.
  Market-timing rules that go to cash were never in cash.
- **Idle days (tactical-cube).** A session on which the strategy returned no targets produced no
  row in `daily`. Means, volatilities and Sharpe ratios were taken over the traded days only and
  annualized as if those were all of them.

## Decision
- **Every signal date is a rebalance.** Weights of 0 are a target, and a date on which nothing is
  left is cash from its execution date on (zero-return rows, until the next date). Null weights
  are "no opinion" and dropped. Two signal dates with one execution date: the later one holds.
  `settings["rebalances"]` counts them, flat ones included, and `summary()` uses it.
- **Builders emit flat dates.** `round_to_shares` and borg-queen's `Portfolio.build` keep one
  0 row for a date on which nothing is bought.
- **Every session of the period is a day.** tactical-cube writes a zero row for a session without
  targets, positions or pending orders. Days without data (before the first or after the last
  day of bars) are not sessions.
- Smaller rules settled with these two:
  - the drawdown starts from 1, so a loss on the first day counts;
  - `round_to_shares` buys whole shares (no scaling after rounding, which gave fractions) and its
    weights are what those shares are worth;
  - `with_commission` recompounds `nav`;
  - an order carried overnight for a name not yet held is restated across a split, and a fill's
    `decision_price` is in the fill day's shares (slippage across a split was wrong).

## Consequences
Committed study results (notebooks, reports under `projects/`) were computed before this. The
ones affected are those with idle or flat days: assimilation-trials' momentum runs lack 20 to 28
of about 5,744 days (its reversal runs lack none), so their annualized figures move by well under
1%. They are left as committed: re-running a study is the study's decision, and a holdout is not
evaluated twice. A strategy that wants to hold through a date gives no weights for it at all.
