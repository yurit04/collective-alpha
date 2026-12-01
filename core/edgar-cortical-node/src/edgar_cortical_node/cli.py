"""`cortical` command line: load and refresh SEC EDGAR company facts, inspect them."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from ocular_implant import (
    count,
    et_time,
    fail,
    frame_text,
    job_rows,
    json_text,
    one_writer,
    setup_logging,
    short_errors,
    size,
    table,
    terminal_width,
)

from ._config import PLACEHOLDER_AGENT, ConfigError, Settings, load_settings
from ._layout import Layout

app = typer.Typer(help="edgar-cortical-node: point-in-time SEC fundamentals for the Collective.",
                  no_args_is_help=True, pretty_exceptions_show_locals=False)
service_app = typer.Typer(help="Daily sync service (macOS launchd).", no_args_is_help=True)
app.add_typer(service_app, name="service")
_state: dict = {}


def _settings() -> Settings:
    if "settings" not in _state:
        try:
            overrides = {"data_root": _state["data_root"]} if _state.get("data_root") else {}
            _state["settings"] = load_settings(**overrides)
        except ConfigError as exc:
            fail(str(exc))
    return _state["settings"]


@app.callback()
def main(
    data_root: Annotated[Path | None, typer.Option(help="Override the data root (default ~/market_data/edgar).")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
) -> None:
    _state.clear()   # one process can run several commands (tests): settings are per command
    _state["data_root"] = data_root
    setup_logging("edgar_cortical_node", verbose, log_file=lambda: Layout(_settings().data_root).logs_dir / "cortical.log")


def _report(result) -> None:
    typer.echo("  " + result.line())
    if not result.ok:
        typer.secho("Some items failed; they are retried on the next sync.", fg=typer.colors.YELLOW)
        raise typer.Exit(1)


@app.command()
def init() -> None:
    """Create folders and show which SEC contact is used."""
    s = _settings()
    Layout(s.data_root).ensure()
    typer.echo(f"Data root: {s.data_root}")
    if s.user_agent == PLACEHOLDER_AGENT:
        typer.echo("SEC contact: placeholder (accepted). To use your own, set user_agent under "
                   "[edgar_cortical_node] in your collective.toml.")
    else:
        typer.echo("SEC contact: set in config")
    typer.echo("Next: `cortical backfill` (1.4 GB download, then conversion).")


@app.command()
@one_writer
def backfill(
    force: Annotated[bool, typer.Option(help="Reload even if the bulk file has not changed.")] = False,
    download: Annotated[bool, typer.Option(help="Download the bulk file (else re-parse the stored one).")] = True,
) -> None:
    """Load every company's facts from the SEC's nightly bulk file."""
    from ._ingest import BULK_ERRORS, Ingestor

    try:
        result = Ingestor(_settings()).bulk(force=force, download=download)
    except BULK_ERRORS as exc:
        fail(f"{exc}. The stored facts are unchanged; run `cortical backfill` again later")
    _report(result)


@app.command()
@one_writer
def profiles(
    force: Annotated[bool, typer.Option(help="Reload even if the file has not changed.")] = False,
    download: Annotated[bool, typer.Option(help="Download submissions.zip (else re-parse the stored one).")] = True,
) -> None:
    """Load company profiles and name histories from the SEC's bulk submissions file (1.6 GB)."""
    from ._ingest import BULK_ERRORS, Ingestor

    try:
        result = Ingestor(_settings()).profiles(force=force, download=download)
    except BULK_ERRORS as exc:
        fail(f"{exc}. The stored profiles are unchanged; run `cortical profiles` again later")
    _report(result)


@app.command()
@one_writer
def sync() -> None:
    """Re-fetch companies that filed since the last sync (full reload once a month)."""
    from ._ingest import Ingestor

    _report(Ingestor(_settings()).sync())


@app.command()
@one_writer
def series() -> None:
    """Rebuild the materialized series and share counts from the facts (also done by backfill
    and sync); reads are then instant instead of rebuilding from facts."""
    from ._ingest import Ingestor

    _report(Ingestor(_settings()).series())


@app.command()
def status(as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False) -> None:
    """Bulk file date, sync progress, number of companies, size on disk, whether the
    materialized series are current."""
    from ._store import EdgarStore

    info = EdgarStore(settings=_settings()).status()
    if as_json:
        info["facts_size"] = f"{info.pop('facts_bytes', 0) / 1e9:.2f} GB"
        typer.echo(json_text(info))
        return
    typer.echo("\n".join(table(_status_rows(info), terminal_width())))


def _status_rows(info: dict) -> list[tuple[str, str]]:
    """`cortical status` in words: one labelled line per thing a reader checks."""
    rows = [("root", f"{info['root']} ({size(info.get('facts_bytes'))} of facts)")]
    if not info.get("bulk_loaded_at"):
        return rows + [("facts", "not loaded (`cortical backfill` loads the SEC's bulk file)")]
    rows.append(("companies", f"{count(info.get('companies'))} ({count(info.get('profiles'))} profiles)"))
    rows.append(("synced through", f"{info.get('sync_through', '-')}, last sync {et_time(info.get('last_sync'))}"))
    waiting = []
    if info.get("index_pending"):
        waiting.append(f"daily index for {', '.join(info['index_pending'])} (asked again next sync)")
    if info.get("retry_ciks"):
        waiting.append(f"{len(info['retry_ciks']):,} companies to fetch again")
    rows.append(("waiting", "; ".join(waiting) or "nothing"))
    rows.append(("bulk file", f"the SEC's of {et_time(info.get('bulk_last_modified'))}, "
                              f"loaded {et_time(info.get('bulk_loaded_at'))}"))
    rows.append(("profiles file", f"the SEC's of {et_time(info.get('profiles_last_modified'))}, "
                                  f"loaded {et_time(info.get('profiles_loaded_at'))}"))
    rows.append(("facts", f"version {info.get('facts_version', '-')}, updated {et_time(info.get('facts_updated_at'))}"))
    built = f"built {et_time(info.get('series_built_at'))} from facts version {info.get('series_facts_version', '-')}"
    rows.append(("series", f"current, {built}" if info.get("series_current")
                 else f"out of date, {built} (`cortical series` rebuilds them)"))
    return rows


@app.command()
def show(
    cik: Annotated[str, typer.Argument(help="A CIK (with or without leading zeros).")],
    items: Annotated[str, typer.Option(help="Comma-separated items from CONCEPTS.")] = "revenue,net_income",
    rows: Annotated[int, typer.Option()] = 12,
) -> None:
    """Latest quarters of some items, with filing dates, for one company."""
    import polars as pl

    from ._store import EdgarStore

    store = EdgarStore(settings=_settings())
    cik = _cik(store, cik)
    wanted = [i.strip() for i in items.split(",") if i.strip()]
    try:
        s = store.series(wanted, ciks=cik)
        name = store.companies().filter(pl.col("cik") == f"{int(cik):010d}")["name"]
    except (ValueError, FileNotFoundError) as exc:
        fail(str(exc))
    if not len(name):
        fail(f"no company with CIK {int(cik)} in the EDGAR store")
    typer.echo(name[0])
    latest = (s.sort("item", "end").group_by("item", maintain_order=True).tail(rows)
              .select("item", "period", "end", "value", "ttm", "filed", "source", "tag"))
    typer.echo(frame_text(latest, rows=None, width=terminal_width()) if latest.height
               else f"nothing filed for {', '.join(wanted)}")
    try:
        prof = store.profiles(cik)
        if prof.height:
            p = prof.row(0, named=True)
            typer.echo(f"SIC {p['sic']} {p['sic_description'] or ''}; fiscal year end {p['fiscal_year_end']}; "
                       f"tickers {', '.join(p['tickers']) or '-'}")
            former = store.names(cik).filter(pl.col("valid_to").is_not_null())
            for r in former.iter_rows(named=True):
                typer.echo(f"  formerly {r['name']} ({r['valid_from']} to {r['valid_to']})")
    except FileNotFoundError:
        pass
    sh = store.shares(cik)
    if sh.height:
        typer.echo(f"shares outstanding: {sh['shares'][-1]:,.0f} at {sh['end'][-1]} ({sh['tag'][-1]})")


def _cik(store, text: str) -> str:
    """`text` when it is a CIK (digits); else a short error, naming the company's CIK when the
    text is one of its tickers (tickers are not identifiers: the command never picks for you)."""
    import polars as pl

    text = text.strip()
    if text.isdigit():
        return text
    hint = ""
    try:
        found = store.profiles().filter(pl.col("tickers").list.contains(text.upper()))
        hint = "; ".join(f"{r['name']} is CIK {int(r['cik'])} (`cortical show {int(r['cik'])}`)"
                         for r in found.head(3).iter_rows(named=True))
    except FileNotFoundError:
        pass
    fail(f"{text} is not a CIK (a number such as 320193)" + (f": as a ticker, {hint}" if hint else ""))


@service_app.command("install")
@short_errors(RuntimeError)
def service_install() -> None:
    """Install the daily sync (Tue-Sat at sync_hour:sync_minute, default 07:00)."""
    from . import _services

    path = _services.install(_settings())
    typer.echo(f"installed {path}")


@service_app.command("remove")
def service_remove() -> None:
    from . import _services

    typer.echo("removed" if _services.remove() else "not installed")


@service_app.command("status")
def service_status(
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """The daily sync job (launchd): installed and loaded, its state, schedule and log."""
    from . import _services

    info = _services.status()
    typer.echo(json_text(info) if as_json else "\n".join(table(_service_rows(info), terminal_width())))


def _service_rows(info: dict) -> list[tuple[str, str]]:
    """The job in words. The nightly `collective run` has replaced this schedule (decision 0018)."""
    from . import _services

    rows = job_rows(_services.LABEL, info, "the nightly job runs `cortical sync`: `collective service status`")
    if info.get("installed"):
        rows.append(("nightly job", "`collective run` runs this step too; "
                     "`collective service install --replace` removes this schedule"))
    return rows


if __name__ == "__main__":
    app()
