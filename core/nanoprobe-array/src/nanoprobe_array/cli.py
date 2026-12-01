"""`nanoprobe` command line: build the daily intraday summaries and look at intraday bars."""

from __future__ import annotations

from typing import Annotated

import typer
from ocular_implant import (
    count,
    day_option,
    et_time,
    fail,
    frame_text,
    json_text,
    one_writer,
    setup_logging,
    short_errors,
    table,
    terminal_width,
    years_option,
)

app = typer.Typer(help="nanoprobe-array: intraday bars, features and daily intraday summaries.",
                  no_args_is_help=True, pretty_exceptions_show_locals=False)


@app.callback()
def main(verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False) -> None:
    setup_logging("nanoprobe_array", verbose)


@app.command()
@one_writer
@short_errors(FileNotFoundError)
def build(years: Annotated[str | None, typer.Option(callback=years_option, help="Comma-separated years (default: missing or behind).")] = None,
          workers: Annotated[int, typer.Option(help="Processes, one year each.")] = 4,
          full: Annotated[bool, typer.Option(help="Rebuild every year.")] = False) -> None:
    """Build the daily intraday summaries from the stored minute bars (reads only Massive data)."""
    from ._probe import Nanoprobe

    ys = [int(y) for y in years.split(",")] if years else None
    info = Nanoprobe().build(ys, workers=workers, full=full)
    typer.echo(f"  {len(info['years'])} year(s), {info['days']:,} days, {info['rows']:,} rows, {info['seconds']}s")


@app.command()
def status(as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """What the summaries store holds and whether it is behind the minute bars."""
    from ._probe import Nanoprobe

    s = Nanoprobe().status()
    if as_json:
        typer.echo(json_text(s))
        return
    rows = [("root", s["root"])]
    if not s["years"]:
        rows.append(("summaries", "none yet (`nanoprobe build`)"))
    else:
        rows += [("built", et_time(s["built_at"])),
                 ("summaries", f"{s['first_date']} to {s['last_date']}: {s['years']} years, {count(s['rows'])} rows")]
    rows.append(("minute bars", f"through {s['minute_bars_last']}" if s["minute_bars_last"] else "none stored"))
    if s["behind"] is not None:
        rows.append(("behind", "yes: `nanoprobe build` catches up" if s["behind"] else "no"))
    typer.echo("\n".join(table(rows, terminal_width())))


def _freq_option(value: str) -> str:
    """A Typer check for --freq: a usage error for a bar size `parse_freq` does not take."""
    from ._clock import parse_freq

    try:
        parse_freq(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None
    return value


@app.command()
def show(ticker: str, day: Annotated[str, typer.Argument(callback=day_option, help="Trading date YYYY-MM-DD.")],
         freq: Annotated[str, typer.Option(callback=_freq_option, help="Bar size, e.g. 5min, 30min.")] = "30min"
         ) -> None:
    """One ticker's bars and features for a day."""
    import polars as pl

    from ._probe import Nanoprobe

    try:
        b = Nanoprobe().bars(ticker, day, freq=freq, fill="grid", prev_close=True,
                             features=["ret_open", "vwap_dev", "rvol", "or_break"])
    except FileNotFoundError as exc:
        fail(str(exc))
    if b.is_empty():
        fail(f"no bars for {ticker} on {day}: not a trading day, or no minute bars stored for that ticker")
    shown = b.select(pl.col("bar_end").dt.convert_time_zone("America/New_York").dt.strftime("%H:%M").alias("end"),
                     "open", "high", "low", "close", "volume", "stale", "ret_open", "vwap_dev", "rvol", "or_break")
    typer.echo(frame_text(shown, rows=None, width=terminal_width()))
