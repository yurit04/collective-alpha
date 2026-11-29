"""`vinculum` command line: build the Massive-EDGAR join, check it, look at companies and universes."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Annotated

import typer
from ocular_implant import (
    count,
    duration,
    et_time,
    frame_text,
    job_rows,
    json_text,
    size,
    table,
    terminal_width,
)

from ._config import ConfigError, Settings, load_settings
from ._layout import Layout

app = typer.Typer(help="vinculum: market cap, size universes and point-in-time fundamentals per security.",
                  no_args_is_help=True, pretty_exceptions_show_locals=False)
service_app = typer.Typer(help="Nightly build service (macOS launchd).", no_args_is_help=True)
app.add_typer(service_app, name="service")
_state: dict = {}


def _settings() -> Settings:
    if "settings" not in _state:
        try:
            overrides = {"data_root": _state["data_root"]} if _state.get("data_root") else {}
            _state["settings"] = load_settings(**overrides)
        except ConfigError as exc:
            _fail(str(exc))
    return _state["settings"]


def _fail(message: str) -> None:
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


def _vinculum():
    from ._store import Vinculum
    return Vinculum(settings=_settings())


@app.callback()
def main(
    data_root: Annotated[Path | None, typer.Option(help="Override the data root (default ~/market_data/vinculum).")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    _state["data_root"] = data_root
    root = logging.getLogger("vinculum")
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    if not root.handlers:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
        root.addHandler(h)
        try:
            layout = Layout(_settings().data_root)
            layout.logs_dir.mkdir(parents=True, exist_ok=True)
            fh = logging.FileHandler(layout.logs_dir / "vinculum.log")
            fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s %(message)s"))
            root.addHandler(fh)
        except OSError:
            pass


@app.command()
def build(
    years: Annotated[str | None, typer.Option(help="Only rewrite these market-cap years, e.g. 2024,2025.")] = None,
) -> None:
    """Rebuild the CIK map, share counts, basis ratios and the daily market-cap table."""
    v = _vinculum()
    try:
        info = v.build([int(y) for y in years.split(",")] if years else None)
    except FileNotFoundError as exc:
        _fail(str(exc))
    typer.echo(f"  built {info['rows']:,} rows ({info['years'][0]}-{info['years'][1]}) in {info['seconds']}s")
    typer.echo(f"  CIKs: {info['cik_status']}")
    typer.echo(f"  basis: {info['basis']}")
    typer.echo(f"  penny ADRs withheld: {info['penny_adr_days']:,} security-days")


@app.command()
def check() -> None:
    """Known market caps, class handling, top companies, agreement with Massive, coverage."""
    results = _vinculum().check()
    for name, ok, detail in results:
        typer.secho(f"  {'pass' if ok else 'FAIL'}    {name}  ({detail})",
                    fg=None if ok else typer.colors.RED)
    if not all(ok for _, ok, _ in results):
        raise typer.Exit(1)


@app.command()
def status(as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False) -> None:
    """When it was built, from what, and what it found."""
    info = _vinculum().status()
    if as_json:
        info["market_cap_size"] = f"{info.pop('market_cap_bytes', 0) / 1e9:.2f} GB"
        typer.echo(json_text(info))
        return
    typer.echo("\n".join(table(_status_rows(info), terminal_width())))


def _counts(d: dict | None) -> str:
    """{"verified": 23665, "filled": 2041} -> "verified 23,665, filled 2,041" (largest first)."""
    items = sorted((d or {}).items(), key=lambda kv: -kv[1])
    return ", ".join(f"{k.replace('_', ' ')} {v:,}" for k, v in items) or "-"


def _status_rows(info: dict) -> list[tuple[str, str]]:
    """`vinculum status` in words."""
    rows = [("root", f"{info['root']} ({size(info.get('market_cap_bytes'))} of market-cap panels)")]
    if not info.get("built_at"):
        return rows + [("built", "not yet (`vinculum build`)")]
    years, redone = info.get("years") or ["-", "-"], info.get("rewritten") or ["-", "-"]
    rows += [
        ("built", f"{et_time(info['built_at'])}, took {duration(info.get('seconds'))} "
                  f"(rewrote {redone[0]}-{redone[1]})"),
        ("market cap", f"{years[0]}-{years[1]}, through {info.get('through', '-')}, {count(info.get('rows'))} rows"),
        ("CIKs", _counts(info.get("cik_status"))),
        ("basis", _counts(info.get("basis"))),
        ("share counts", f"{count(info.get('share_counts'))} ({count(info.get('share_jumps'))} jumps, "
                         f"{count(info.get('unit_fixed'))} fixed by a power of 1000, "
                         f"{count(info.get('inherited_counts'))} inherited from predecessors)"),
        ("withheld", f"{count(info.get('implausible_counts'))} implausible share counts; "
                     f"{count(info.get('penny_adr_days'))} penny-ADR security-days"),
        ("splits", f"{count(info.get('splits_not_applied'))} not applied (the SEC counts disagree); "
                   f"{count(info.get('price_only_events'))} price-only events (spin-offs)"),
        ("public float", _counts(info.get("public_float"))),
        ("successors", _counts(info.get("successors"))),
    ]
    return rows


@app.command()
def show(
    ticker: Annotated[str, typer.Argument(help="A ticker (as of today) or a security id.")],
    rows: Annotated[int, typer.Option(help="Month ends to show.")] = 12,
) -> None:
    """A company's CIK history, basis ratio and recent month-end market caps."""
    import polars as pl

    v = _vinculum()
    try:
        mc = v.market_cap(ticker, by="security")
    except FileNotFoundError as exc:
        _fail(str(exc))
    if mc.is_empty():
        _fail(f"no rows for {ticker}")
    sid = mc["security_id"][0]
    width = terminal_width()
    month = (mc.with_columns(pl.col("date").dt.strftime("%Y-%m").alias("m")).group_by("m").agg(pl.all().last())
             .sort("date").select("date", "ticker", "close", "shares", "market_cap", "issuer_market_cap",
                                  "is_primary", "shares_end", "float_fraction", "float_date"))
    typer.echo("\n\n".join([
        f"{ticker} = {sid}",
        "CIKs:\n" + frame_text(v.cik_map(sid).select("valid_from", "valid_to", "cik", "status", "massive_name",
                                                     "edgar_name"), rows=None, width=width),
        "share basis:\n" + frame_text(v.basis(sid).select("type", "basis_ratio", "basis", "massive_shares",
                                                          "sec_shares"), rows=None, width=width),
        "month ends:\n" + frame_text(month, rows=rows, width=width, money={"market_cap", "issuer_market_cap"}),
    ]))


@app.command()
def universe(
    on: Annotated[str, typer.Argument(help="Date (YYYY-MM-DD).")],
    top: Annotated[int | None, typer.Option(help="The N largest companies.")] = None,
    size: Annotated[str | None, typer.Option(help="large, mid, small or micro (comma-separated).")] = None,
    by: Annotated[str, typer.Option(help="market_cap or float_market_cap.")] = "market_cap",
    rows: Annotated[int, typer.Option()] = 20,
) -> None:
    """A size universe on a day (ranked at the previous month end)."""

    try:
        u = _vinculum().universe(on, top=top, size=size.split(",") if size else None, by=by)
    except (FileNotFoundError, ValueError) as exc:
        _fail(str(exc))
    typer.echo(f"{u.height:,} companies (ranked on {u['rank_date'][0] if u.height else '-'})")
    shown = u.select("rank", "size", "ticker", "rank_market_cap", "market_cap", "float_fraction", "close")
    typer.echo(frame_text(shown, rows=rows, width=terminal_width(), last=False,
                          money={"rank_market_cap", "market_cap"}))


@service_app.command("install")
def service_install() -> None:
    """Install and start the nightly build (Tue-Sat 07:45, after both data syncs)."""
    from . import _services

    try:
        path = _services.install(_settings())
    except RuntimeError as exc:
        _fail(str(exc))
    s = _settings()
    typer.echo(f"Installed {path} (Tue-Sat {s.build_hour:02d}:{s.build_minute:02d}).")


@service_app.command("remove")
def service_remove() -> None:
    """Stop and remove the nightly build."""
    from . import _services

    typer.echo("Removed." if _services.remove() else "Not installed.")


@service_app.command("status")
def service_status(
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """The nightly build job (launchd): installed and loaded, its state, schedule and log."""
    from . import _services

    info = _services.status()
    typer.echo(json_text(info) if as_json else "\n".join(table(_service_rows(info), terminal_width())))


def _service_rows(info: dict) -> list[tuple[str, str]]:
    """The job in words. The nightly `collective run` has replaced this schedule (decision 0018)."""
    from . import _services

    rows = job_rows(_services.LABEL, info, "the nightly job runs `vinculum build`: `collective service status`")
    if info.get("installed"):
        rows.append(("nightly job", "`collective run` runs this step too; "
                     "`collective service install --replace` removes this schedule"))
    return rows
