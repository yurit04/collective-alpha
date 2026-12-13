# Projects

Each project is an independent research or trading effort (create one with the
`new-project` skill). A project:

- has its own `pyproject.toml`, `src/`, `notebooks/`, `configs/`, `tests/`;
- depends only on core packages (declared with `{ workspace = true }` sources);
- never imports from another project. Shared code moves into a core package.

## Current projects

Each project's README has the method, the full tables and the caveats; notebooks with committed
outputs hold every number. Results below are as of the 2026-11-30 runs on the rebuilt data.

| Project | What it is | Result in one line |
|---|---|---|
| [`subspace-probe`](subspace-probe/README.md) | Demo notebooks, one folder per core package, each using only that package and its dependencies | Reference, not research |
| [`species-designation`](species-designation/README.md) | Twelve classic single factors (P/E, P/B, FCF yield, ROE, accruals, momentum, low vol, short interest, ...) across three universes, three rebalance frequencies, with and without $1M costs, 2012-2026 | Nothing significant after 216 long-short backtests; FCF yield is the best (beta-neutral, top 500: +6.2%/yr net, Sharpe 0.57) |
| [`tertiary-adjunct`](tertiary-adjunct/README.md) | Multi-factor strategy at $100k through the risk model and optimizer, long-short and long-only, under a protocol fixed before any run | No-go for both forms: neither passes the development gate |
| [`temporal-vortex`](temporal-vortex/README.md) | Trend following across 20 ETFs (stocks, bonds, credit, commodities, currencies), risk-sized, whole shares at $100k, under a fixed protocol | No-go, narrowly (deflated Sharpe 0.886 vs 0.90); passes every holdout test as a low-risk book with a crash brake |
| [`assimilation-trials`](assimilation-trials/README.md) | Four published intraday effects (SPY momentum, overnight vs intraday, opening range breakout, top-500 reversal) on 5-minute bars through tactical-cube | At $1M none pays for its trading; only SPY overnight is positive net (+3.4%/yr, t 1.7) |
| [`data-exports`](data-exports/README.md) | One-off pulls from the stores into files, as the `exports` CLI | `credit-signals`: minute bars of 25 equity, credit, rates and volatility ETFs |

What the research says so far:

- **Stock factors (`species-designation`).** Free-cash-flow yield, ROE, share issuance and
  momentum paid modestly; value (low P/E, P/B, EV/EBIT) lost over 2012-2026, while large-cap
  growth led. Hedging the market beta flips low volatility from -4.6% to +4.3% a year. Biweekly
  rebalancing beats daily after costs; at $1M, spreads and turnover decide the cost, not impact.
- **Multi-factor strategy (`tertiary-adjunct`).** Long-short made a 0.40 development Sharpe,
  too little over seven years after three trials, then lost 29% in 2020. Long-only trailed SPY in
  development (-1.2%/yr) and beat it in the holdout (+5.1%/yr), a reversal the protocol does not
  reward. Nothing is paper traded.
- **Trend following (`temporal-vortex`).** The trend filter halves drawdowns against holding the
  basket (-8% vs -17% in the holdout; -4.5% in the 2020 crash against SPY's -34%) and earns about
  2% a year over short Treasuries. Development and holdout agree (Sharpe 0.46 and 0.56).
- **Intraday (`assimilation-trials`).** Momentum's edge was in 2005-2014 and has been flat since;
  the breakout has none even before costs; the top-500 reversal pays 3.7 bp per unit traded and
  earns 0.4. For SPY the verdict turns on modelled impact, which paper fills will test.
