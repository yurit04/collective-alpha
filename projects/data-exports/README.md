# data-exports

One-off pulls from the stores into files for use outside the repo. Each export is a module in
`src/data_exports/` and a command of the `exports` CLI; it reads only through the core packages'
public APIs and ends with a short report of what it wrote.

```bash
uv run exports --help
uv run exports credit-signals                        # last 3 years up to the last stored day
uv run exports credit-signals --end 2026-12-11 --years 3 --out ~/Downloads/credit_signal_minute_bars
```

To add an export: a module with the pull (a function taking the `Store` and the dates, returning
what it wrote), a command in `cli.py`, a test on synthetic data in `tests/`, and a section below.

## credit-signals

ETFs that may carry signals for corporate bond pricing models, as minute bars (all sessions,
4:00-20:00 ET). One CSV per ticker, `<TICKER>_1min_<start>_<end>.csv`, with columns
`ticker, date, timestamp_utc, timestamp_et, session, open, high, low, close, volume, transactions, adj_close`,
plus `tickers.csv` (descriptions, rows, days) and `MOVE_proxy_treasury_realized_vol_daily.csv`.

| Group | Tickers |
|---|---|
| Equity | SPY, QQQ, IWM, XLF, KRE, XLE |
| Volatility | VIXY, VXX, UVXY |
| Investment grade | LQD, VCSH, IGSB, VCIT, IGIB, SPIB, VCLT |
| High yield, loans, CLOs, EM | HYG, JNK, USHY, ANGL, BKLN, JAAA, EMB |
| Treasuries | SHY, IEF, TLT |
| CDX proxies (rate-hedged credit) | IGHG, LQDH (IG); HYGH, HYHG (HY) |
| MOVE proxies (rate options) | IVOL, PFIX |

- Prices are raw; `adj_close` is split- and dividend-adjusted (bond ETFs drop monthly on ex-dates).
  `session` is `regular` or `extended`. Minutes without trades have no row. VXX and UVXY had
  reverse splits in recent years: their raw prices jump, `adj_close` does not.
- MOVE (ICE) is not in Massive and the plan has no index data; CDX trades over the counter. Both
  come through the ETF proxies above. The rate-hedged ETFs are thin (20-70 regular minutes a day).
- The realized vol file: per day, SHY/IEF/TLT price vol from 5-minute regular-session returns,
  annualized in %, and the number of returns. Divide by duration (about 7 for IEF) for yield
  terms; it leaves out overnight moves and runs below the implied MOVE.
- Size: about 1 GB for 3 years.
