"""`exports` command line: one command per one-off pull, each writing files for use outside the repo."""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path
from typing import Annotated

import polars as pl
import typer
from ocular_implant import (
    count,
    day_option,
    duration,
    fail,
    setup_logging,
    size,
    table,
    terminal_width,
)

DEFAULT_OUT = Path.home() / "Downloads" / "credit_signal_minute_bars"

app = typer.Typer(help="data-exports: one-off pulls from the stores into CSV files.",
                  no_args_is_help=True, pretty_exceptions_show_locals=False)


@app.callback()
def main(verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False) -> None:
    setup_logging("data_exports", verbose)


def _last_minute_day(store) -> date:
    cov = store.coverage().filter(pl.col("dataset") == "bars_minute")
    if cov.is_empty() or cov["last"][0] is None:
        fail("no minute bars stored; run: uv run subspace backfill history --dataset bars_minute "
             "--start YYYY-MM-DD")
    return date.fromisoformat(cov["last"][0])


@app.command("credit-signals")
def credit_signals(
    start: Annotated[str | None, typer.Option(callback=day_option,
                     help="First day (default: --years before --end).")] = None,
    end: Annotated[str | None, typer.Option(callback=day_option,
                   help="Last day (default: the last day with minute bars stored).")] = None,
    years: Annotated[int, typer.Option(min=1, help="Years back from --end when --start is not given.")] = 3,
    out: Annotated[Path, typer.Option(help="Folder to write into (created if missing).")] = DEFAULT_OUT,
) -> None:
    """Minute bars of equity, vol, credit, treasury, CDX-proxy and MOVE-proxy ETFs (one CSV per
    ticker), tickers.csv, and daily realized treasury vol as a MOVE stand-in."""
    from massive_subspace_stream import Store

    from .credit_signals import export_credit_signals, window

    store = Store()
    last = _last_minute_day(store)
    s, e = window(last, date.fromisoformat(start[:10]) if start else None,
                  date.fromisoformat(end[:10]) if end else None, years)
    if e > last:
        fail(f"minute bars end on {last}; pass --end {last} or run: uv run subspace sync")
    if s > e:
        fail(f"--start {s} is after --end {e}")
    began = time.monotonic()
    summary = export_credit_signals(store, s, e, out)
    found = summary.filter(pl.col("rows").is_not_null())
    missing = summary.filter(pl.col("rows").is_null())["ticker"].to_list()
    written = sum(f.stat().st_size for f in out.glob("*.csv"))
    rows = [
        ["folder", str(out)],
        ["window", f"{s} to {e}"],
        ["tickers", f"{count(found.height)} of {count(summary.height)} (list and descriptions: tickers.csv)"],
        ["rows", count(int(found["rows"].sum()))],
        ["days", count(int(found["days"].max()))],
        ["size", size(written)],
        ["time", duration(time.monotonic() - began)],
    ]
    if missing:
        rows.append(["no bars", ", ".join(missing)])
    for line in table(rows, terminal_width()):
        typer.echo(line)
