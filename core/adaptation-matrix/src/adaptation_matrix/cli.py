"""`adapt` command line: measure transaction costs from Massive trades and quotes, inspect them."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import polars as pl
import typer
from massive_subspace_stream import ConfigError as MassiveConfigError
from ocular_implant import (
    add_log_file,
    compact,
    count,
    day_option,
    duration,
    fail,
    frame_text,
    json_text,
    one_writer,
    setup_logging,
    short_errors,
    table,
    terminal_width,
)

from ._config import ConfigError, Settings, load_settings
from ._layout import Layout, NothingMeasured

app = typer.Typer(help="adaptation-matrix: transaction costs measured from trades and quotes.",
                  no_args_is_help=True, pretty_exceptions_show_locals=False)
_state: dict = {}


def _settings() -> Settings:
    if "settings" not in _state:
        try:
            overrides = {"data_root": _state["data_root"]} if _state.get("data_root") else {}
            _state["settings"] = load_settings(**overrides)
        except ConfigError as exc:
            fail(str(exc))
    return _state["settings"]


def _matrix():
    from ._store import AdaptationMatrix

    return AdaptationMatrix(settings=_settings())


@app.callback()
def main(
    data_root: Annotated[Path | None, typer.Option(help="Override the data root (default ~/market_data/adaptation_matrix).")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    _state.clear()   # one process can run several commands (tests): settings are per command
    _state["data_root"] = data_root
    setup_logging("adaptation_matrix", verbose)


def _file_log() -> None:
    """The long jobs (run, measure-stored) also log in full to _logs/adapt.log."""
    add_log_file("adaptation_matrix", Layout(_settings().data_root).logs_dir / "adapt.log")


@app.command()
@short_errors(MassiveConfigError)
def plan(
    end: Annotated[str | None, typer.Option(callback=day_option, help="Last day (default yesterday).")] = None,
    recent_months: Annotated[int | None, typer.Option(help="Every-day window (default: the setting, 6).")] = None,
    mb_per_s: Annotated[float, typer.Option(help="Download speed for the time estimate.")] = 15.0,
    days: Annotated[bool, typer.Option("--days", help="List every day.")] = False,
) -> None:
    """The days a full run measures, and what downloading them takes (lists files only)."""
    m = _matrix()
    sched = m.schedule(end, recent_months)
    typer.echo(f"{sched.height} days: " + ", ".join(f"{s} {n}" for s, n in sched.group_by("set").len().sort("set").iter_rows())
               + f"; {sched['done'].sum()} done")
    why = m.closed()
    if why:
        last = m.status().get("last")
        pending = int((~sched["done"]).sum())
        typer.secho(f"{why}: the archive is closed" + (f" (last day measured {last})" if last else "")
                    + (f"; {pending} scheduled day(s) will not be measured" if pending else ""),
                    fg=typer.colors.YELLOW)
        if days:
            typer.echo(frame_text(sched, rows=None))
        return
    est = m.estimate(sched, mb_per_s)
    by_set = est.group_by("set").agg(pl.col("days").sum(), pl.col("gb").sum(), pl.col("hours").sum()).sort("set")
    typer.echo(frame_text(by_set, rows=None, decimals={"gb": 0, "hours": 1}))
    typer.echo(f"total: {est['gb'].sum():,.0f} GB to download, about {est['hours'].sum():,.0f} h at {mb_per_s:.0f} MB/s")
    if days:
        typer.echo(frame_text(sched, rows=None))


@app.command()
@one_writer
@short_errors(MassiveConfigError)
def run(
    end: Annotated[str | None, typer.Option(callback=day_option, help="Last day of the schedule (default yesterday).")] = None,
    sets: Annotated[str | None, typer.Option(help="Comma-separated sets: recent, sample, event.")] = None,
    limit: Annotated[int | None, typer.Option(help="Measure at most this many new days.")] = None,
    day: Annotated[list[str] | None, typer.Option("--day", callback=day_option, help="Measure exactly these days (repeatable).")] = None,
) -> None:
    """Download, measure and keep scheduled days (long: ~15 minutes per recent day). Resumable."""
    _file_log()
    m = _matrix()
    res = m.run(end=end, sets=sets.split(",") if sets else None, limit=limit, days=day)
    typer.echo(res.line())
    for d, err in res.failed.items():
        typer.secho(f"  {d}: {err}", fg=typer.colors.YELLOW)
    if res.failed:
        raise typer.Exit(1)


@app.command("measure-stored")
@one_writer
@short_errors(MassiveConfigError, FileNotFoundError, FileExistsError, NothingMeasured)
def measure_stored(day: Annotated[str, typer.Argument(callback=day_option, help="Trading date YYYY-MM-DD.")]) -> None:
    """Measure a day whose full trades and quotes are already in the Massive store (no download)."""
    _file_log()
    rec = _matrix().measure_stored(day)
    made = ", ".join(f"{count(n)} {name} rows" for name, n in rec["rows"].items())
    typer.echo(f"{day}: {made}; measured in {duration(rec['measure_s'])}")


@app.command()
def calibrate(test_start: Annotated[str | None, typer.Option(callback=day_option, help="hold out days from here (default: the last 6 months)")] = None,
              refresh: Annotated[bool, typer.Option(help="rebuild the inputs (Engine.returns per measured day)")] = False
              ) -> None:
    """Fit the cost models on the measured days and print them (decision 0017): the spread formula
    and its out-of-sample check, the close, impact by size and the time-of-day profile."""
    try:
        cal = _matrix().calibrate(test_start=test_start, refresh=refresh)
    except NothingMeasured as exc:
        fail(str(exc))
    typer.echo(_calibration_text(cal, terminal_width()))


def _calibration_text(cal, width: int | None) -> str:
    """The fits as labelled lines and plain tables, and whether unimatrix-zero's SPREAD_FIT
    (a copy of this fit) still matches."""
    s = cal.spread
    knots = ", ".join(f"{compact(k, money=True)}\xa0ADV\xa0{c:+.4f}" for k, c in s.knots)   # \xa0: kept together
    levels = ", ".join(f"{y}\xa0{v:.2f}" for y, v in s.levels.items())
    head = [("spread fit", f"{s.rows:,} stock-days: ADV slope {s.adv_slope:.4f}, volatility slope "
                           f"{s.vol_slope:.4f}; knots {knots}"),
            ("levels", f"bps at $100M ADV and 2% volatility: {levels}")]
    bps = {c: 2 for frame in (cal.validation, cal.close, cal.impact) for c in frame.columns
           if c.endswith(("_bps", "_ratio", "_coef"))}
    tod = ", ".join(f"{m}\xa0{x:.2f}" for m, x in cal.tod_pairs())
    tail = [("time of day", f"multiplier by minute of the session (tactical-cube's tod): {tod}")]
    try:
        from unimatrix_zero import SPREAD_FIT
        same = (abs(SPREAD_FIT.adv_slope - s.adv_slope) < 1e-3 and abs(SPREAD_FIT.vol_slope - s.vol_slope) < 1e-3
                and all(abs(dict(SPREAD_FIT.levels).get(y, 0) - v) < 1e-2 for y, v in s.levels.items()))
        tail.append(("SPREAD_FIT", "unimatrix_zero.SPREAD_FIT " + (
            "matches this fit" if same else "differs from this fit: update it (decision 0017)")))
    except ImportError:
        pass
    return "\n".join([
        "\n".join(table(head, width)),
        "",
        f"held out from {cal.test_start} (fit on earlier days), by ADV:",
        frame_text(cal.validation, rows=None, width=width, decimals=bps),
        "",
        "close against the pre-close mid:",
        frame_text(cal.close, rows=None, width=width, decimals=bps),
        "",
        "impact (square-root coefficient):",
        frame_text(cal.impact, rows=None, width=width, decimals=bps),
        "",
        "\n".join(table(tail, width)),
    ])


@app.command()
def status(as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False) -> None:
    """Days measured, store size, failures, and whether new days can still be measured."""
    m = _matrix()
    info = m.status()
    if as_json:
        typer.echo(json_text(info))
        return
    by_set = ", ".join(f"{k} {v:,}" for k, v in sorted(info["by_set"].items(), key=lambda kv: -kv[1]))
    failed = info["failed"]
    closed = m.closed()
    rows = [
        ("root", info["root"]),
        ("days measured", f"{count(info['days_done'])}" + (f" ({by_set})" if by_set else "")),
        ("range", f"{info['first'] or '-'} to {info['last'] or '-'}"),
        ("store", f"{info['store_gb']:,.1f} GB of {info['max_store_gb']:,.0f} GB allowed"),
        ("failed", ", ".join(str(d) for d in failed) if failed else "none"),
        ("new days", f"closed: {closed}" if closed else "open (`adapt plan` shows what is left)"),
    ]
    typer.echo("\n".join(table(rows, terminal_width())))


@app.command()
def show(ticker: str, start: Annotated[str | None, typer.Option(callback=day_option)] = None,
         end: Annotated[str | None, typer.Option(callback=day_option)] = None) -> None:
    """Daily cost measures of one ticker."""
    cols = ["date", "ticker", "qhs_bps", "eff_bps", "rs_5m_bps", "pi_5m_bps", "eff_lit_bps", "eff_trf_bps",
            "close_vs_mid_bps", "qhs_preclose_bps", "dollar_volume", "outside_share"]
    df = _matrix().daily(ticker, start, end)
    if df.is_empty():
        span = f" from {start or 'the first'} to {end or 'the last'} day" if start or end else ""
        fail(f"no measured days for {ticker}{span} (`adapt status` shows the range measured)")
    shown = df.select([c for c in cols if c in df.columns]).sort("date")
    typer.echo(frame_text(shown, rows=None, width=terminal_width(), money={"dollar_volume"},
                          decimals={c: 2 for c in cols if c.endswith("_bps")}))
