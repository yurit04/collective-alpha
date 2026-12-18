"""Minute bars of equity, volatility, credit, treasury, CDX-proxy and MOVE-proxy ETFs that may carry
signals for corporate bond pricing, one CSV per ticker, plus a daily realized treasury vol file.

MOVE (ICE) is not in Massive and the plan has no index data, and CDX trades over the counter, so
both come through ETF proxies; the realized vol file is a further MOVE stand-in.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl
from massive_subspace_stream import Store

UNIVERSE = {
    # equity / vol
    "SPY": "equity: S&P 500, broad equity risk (Merton: equity value drives credit spreads)",
    "QQQ": "equity: Nasdaq 100, growth/tech risk appetite",
    "IWM": "equity: Russell 2000, small caps, closest equity proxy to HY issuers",
    "XLF": "equity: financials, largest IG issuer sector",
    "KRE": "equity: regional banks, funding/credit stress",
    "XLE": "equity: energy, large share of the HY index",
    "VIXY": "volatility: short-term VIX futures, implied vol drives spreads",
    "VXX": "volatility: short-term VIX futures ETN (reverse splits: use adj_close)",
    "UVXY": "volatility: 1.5x short-term VIX futures (reverse splits: use adj_close)",
    # credit
    "LQD": "credit IG: iBoxx USD investment grade, long-ish duration",
    "VCSH": "credit IG: short-term corporates (1-5y)",
    "IGSB": "credit IG: iShares short-term corporates (1-5y)",
    "VCIT": "credit IG: intermediate corporates (5-10y)",
    "IGIB": "credit IG: iShares intermediate corporates (5-10y)",
    "SPIB": "credit IG: SPDR intermediate corporates (1-10y)",
    "VCLT": "credit IG: long-term corporates (10y+)",
    "HYG": "credit HY: iBoxx USD high yield",
    "JNK": "credit HY: Bloomberg high yield",
    "USHY": "credit HY: iShares broad USD high yield",
    "ANGL": "credit HY: fallen angels (IG to HY downgrades)",
    "BKLN": "credit loans: senior leveraged loans, floating rate",
    "JAAA": "credit CLO: AAA CLO tranches, floating rate",
    "EMB": "credit EM: USD emerging market sovereign",
    # rates (spread = corporate yield minus treasury)
    "SHY": "rates: 1-3y treasuries",
    "IEF": "rates: 7-10y treasuries",
    "TLT": "rates: 20y+ treasuries",
    # CDX proxies: credit with the treasury duration hedged out, so the price moves with the spread
    "IGHG": "CDX IG proxy: ProShares IG corporates, interest-rate hedged (thin)",
    "LQDH": "CDX IG proxy: iShares LQD, interest-rate hedged (thin)",
    "HYGH": "CDX HY proxy: iShares HYG, interest-rate hedged (thin)",
    "HYHG": "CDX HY proxy: ProShares high yield, interest-rate hedged (thin)",
    # MOVE proxies: funds holding OTC rate options, so they rise with rate volatility
    "IVOL": "MOVE proxy: long rate options (curve steepeners) plus TIPS",
    "PFIX": "MOVE proxy: long 20y payer swaptions (rate vol and rising rates)",
}
TREASURIES = ["SHY", "IEF", "TLT"]
COLUMNS = ["ticker", "date", "timestamp_utc", "timestamp_et", "session", "open", "high", "low",
           "close", "volume", "transactions", "adj_close"]
VOL_FILE = "MOVE_proxy_treasury_realized_vol_daily.csv"


def window(last: date, start: date | None = None, end: date | None = None,
           years: int = 3) -> tuple[date, date]:
    """(start, end): end defaults to `last` (the last stored day), start to `years` before end."""
    end = end or last
    if start is None:
        try:
            start = end.replace(year=end.year - years)
        except ValueError:   # Feb 29
            start = end.replace(year=end.year - years, day=28)
    return start, end


def minute_frame(store: Store, tickers: list[str], start: date, end: date) -> pl.DataFrame:
    """Raw minute bars with the session (regular/extended), ET and UTC times and a total-return close."""
    raw = store.bars(tickers, start=start, end=end, freq="1min")
    adj = store.bars(tickers, start=start, end=end, freq="1min", adjust="all",
                     columns=["ticker", "timestamp", "close"]).rename({"close": "adj_close"})
    reg = store.bars(tickers, start=start, end=end, freq="1min", session="regular",
                     columns=["ticker", "timestamp"]).with_columns(pl.lit("regular").alias("session"))
    return (
        raw.join(adj.select("ticker", "timestamp", "adj_close"), on=["ticker", "timestamp"], how="left")
        .join(reg.select("ticker", "timestamp", "session"), on=["ticker", "timestamp"], how="left")
        .with_columns(
            pl.col("session").fill_null("extended"),
            pl.col("timestamp").dt.convert_time_zone("America/New_York")
              .dt.strftime("%Y-%m-%d %H:%M").alias("timestamp_et"),
            pl.col("timestamp").dt.strftime("%Y-%m-%dT%H:%M:%SZ").alias("timestamp_utc"),
        )
        .sort("ticker", "timestamp")
        .select(COLUMNS)
    )


def realized_vol(bars: pl.DataFrame, tickers: list[str] = TREASURIES) -> pl.DataFrame:
    """Daily realized price vol (annualized %) from 5-minute regular-session log returns within each
    day, and the number of returns behind it: one row per date, `<T>_rv_ann_pct`, `<T>_n_5min_returns`."""
    five = (
        bars.filter(pl.col("ticker").is_in(tickers) & (pl.col("session") == "regular"))
        .with_columns(pl.col("timestamp_utc").str.to_datetime("%Y-%m-%dT%H:%M:%SZ"))
        .sort("ticker", "timestamp_utc")
        .group_by_dynamic("timestamp_utc", every="5m", group_by=["ticker", "date"])
        .agg(pl.col("close").last())
        .with_columns(pl.col("close").log().diff().over("ticker", "date").alias("r"))
    )
    rv = (
        five.group_by("ticker", "date")
        .agg((pl.col("r").pow(2).sum() * 252).sqrt().mul(100).alias("rv"),
             pl.col("r").count().alias("n"))
        .pivot(on="ticker", index="date", values=["rv", "n"])
        .sort("date")
    )
    present = [t for t in tickers if f"rv_{t}" in rv.columns]
    return rv.select(
        "date",
        *[pl.col(f"{p}_{t}").alias(f"{t}_{name}") for t in present
          for p, name in (("rv", "rv_ann_pct"), ("n", "n_5min_returns"))],
    )


def export_credit_signals(store: Store, start: date, end: date, out: Path) -> pl.DataFrame:
    """Write `<T>_1min_<start>_<end>.csv` per ticker, `tickers.csv` and the realized vol file into
    `out`; returns the per-ticker summary (rows, first, last, days, regular_rows, description)."""
    out.mkdir(parents=True, exist_ok=True)
    tickers = list(UNIVERSE)
    bars = minute_frame(store, tickers, start, end)
    for t, part in bars.partition_by("ticker", as_dict=True).items():
        part.write_csv(out / f"{t[0]}_1min_{start}_{end}.csv")
    summary = (
        pl.DataFrame({"ticker": tickers, "description": list(UNIVERSE.values())})
        .join(bars.group_by("ticker").agg(
            pl.len().alias("rows"), pl.col("date").min().alias("first"),
            pl.col("date").max().alias("last"), pl.col("date").n_unique().alias("days"),
            (pl.col("session") == "regular").sum().alias("regular_rows"),
        ), on="ticker", how="left", maintain_order="left")
        .select("ticker", "rows", "first", "last", "days", "regular_rows", "description")
    )
    summary.write_csv(out / "tickers.csv")
    realized_vol(bars).write_csv(out / VOL_FILE)
    return summary
