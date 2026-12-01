"""`conduit` command line: look at the IB account, plan order sheets, send them, check fills."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import polars as pl
import typer
from ocular_implant import (
    compact,
    day_option,
    fail,
    frame_text,
    json_text,
    one_writer,
    setup_logging,
    table,
    terminal_width,
)

app = typer.Typer(help="transwarp-conduit: execution through Interactive Brokers (paper first).",
                  no_args_is_help=True, pretty_exceptions_show_locals=False)
_state: dict = {}   # options of the command being run (set by the callback)
SHOW = ["ticker", "action", "trade_shares", "price", "trade_value", "post_weight", "est_cost_bps", "status", "note"]


@app.callback()
def main(verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
         port: Annotated[int | None, typer.Option(help="IB Gateway/TWS port (paper 4002/7497, live 4001/7496).")] = None
         ) -> None:
    setup_logging("transwarp_conduit", verbose)
    _state.clear()
    _state["port"] = port


def _conduit():
    from ._conduit import Conduit
    from ._config import load_settings

    over = {"port": _state["port"]} if _state.get("port") else {}
    return _run(lambda: Conduit(load_settings(**over)))


def _run(fn):
    from ._config import ConduitError

    try:
        return fn()
    except ConduitError as exc:
        typer.secho(f"refused: {exc}", fg="red", err=True)
        raise typer.Exit(2) from None


def _targets(path: Path, on: str | None) -> pl.DataFrame:
    try:
        t = pl.read_parquet(path) if path.suffix == ".parquet" else pl.read_csv(path)
    except (OSError, pl.exceptions.PolarsError) as exc:
        raise typer.BadParameter(f"cannot read {path}: {str(exc).splitlines()[0]}") from None
    missing = {"security_id", "weight"} - set(t.columns)
    if missing:
        raise typer.BadParameter(f"{path} needs columns security_id and weight (missing {', '.join(missing)})")
    if "date" in t.columns:
        t = t.with_columns(pl.col("date").cast(pl.Date))
        d = pl.lit(on).str.to_date() if on else pl.col("date").max()
        t = t.filter(pl.col("date") == d)
    return t


JSON = typer.Option("--json", help="Machine-readable output.")


def _print_sheet(sheet, rows: int = 25, as_json: bool = False) -> None:
    """The sheet's summary as labelled lines and its orders as a table; with `as_json`, the
    summary and every order as data."""
    orders = sheet.orders.filter(pl.col("status") != "none").select(SHOW)
    if as_json:
        typer.echo(json_text({"summary": sheet.summary(), "orders": orders.to_dicts()}))
        return
    width = terminal_width()
    typer.echo("\n".join(table(_sheet_rows(sheet.summary()), width)) + "\n")
    typer.echo(frame_text(orders, rows=rows, width=width, last=False, money={"trade_value"}))


def _sheet_rows(s: dict) -> list[tuple[str, str]]:
    """`OrderSheet.summary()` in words."""
    def usd(x) -> str:
        return compact(x, money=True)

    left = [f"{s['skipped_small']} skipped as too small"] if s["skipped_small"] else []
    left += [f"{s['blocked']} blocked"] if s["blocked"] else []
    unmanaged = s["unmanaged_positions"]
    return [("sheet", s["sheet_id"]),
            ("status", s["status"] + (" (nothing is sent until `conduit submit`)" if s["status"] == "planned" else "")),
            ("prices", f"closes of {s['price_date']}"),
            ("capital", usd(s["capital"])),
            ("orders", f"{s['orders']} to send: {usd(s['buy_usd'])} bought, {usd(s['sell_usd'])} sold, "
                       f"turnover {s['turnover']:.1%}" + (f"; {', '.join(left)}" if left else "")),
            ("after", f"gross {s['gross_after']:.1%}, net {s['net_after']:+.1%}"),
            ("est. cost", f"${s['est_cost_usd']:,.2f}"),
            ("unmanaged", f"{unmanaged} position(s) this package did not order (left alone)" if unmanaged
             else "none"),
            ("issues", "; ".join(s["issues"]) or "none"),
            ("warnings", "; ".join(s["warnings"]) or "none")]


def _status_rows(info: dict) -> list[tuple[str, str]]:
    """`Conduit.status()` in words (the account id is already masked)."""
    def usd(x) -> str:
        return "-" if x is None else compact(x, money=True)

    cap = info["capital_setting"]
    return [("account", f"{info['account']} ({'paper' if info['paper'] else 'LIVE'}), port {info['port']}"),
            ("net liquidation", usd(info["net_liquidation"])),
            ("cash", usd(info["cash"])),
            ("positions", f"{info['positions']:,}, gross value {usd(info['gross_position_value'])}"),
            ("open orders", f"{info['open_conduit_orders']} from this package"),
            ("capital", usd(cap) if cap else "net liquidation (no `capital` setting)"),
            ("last sheet", info["last_sheet"] or "none"),
            ("data root", info["data_root"])]


@app.command()
def status(as_json: Annotated[bool, JSON] = False) -> None:
    """Account (masked id), paper or live, NAV, positions, open orders from this package."""
    info = _run(lambda: _conduit().status())
    typer.echo(json_text(info) if as_json else "\n".join(table(_status_rows(info), terminal_width())))


@app.command()
def contracts(targets: Path, on: Annotated[str | None, typer.Option(callback=day_option, help="Rebalance date in the file.")] = None,
              refresh: bool = False) -> None:
    """Map the targets' securities to IB contracts and show the ones that cannot be traded."""
    c = _conduit()
    t = _targets(targets, on)

    def go():
        with c.session() as b:
            return c.book.resolve(t["security_id"].to_list(), c.today(), b, refresh=refresh)

    res = _run(go)
    typer.echo(frame_text(res.group_by("status").len("names").sort("names", descending=True), rows=None))
    bad = res.filter(~pl.col("status").is_in(["ok", "override"])).select("security_id", "ticker", "status", "note")
    if bad.height:
        typer.echo("\ncannot be traded:\n" + frame_text(bad, rows=50, width=terminal_width(), last=False))


@app.command()
def plan(targets: Annotated[Path, typer.Argument(help="Parquet or CSV: security_id, weight [, date].")],
         on: Annotated[str | None, typer.Option(callback=day_option, help="Rebalance date in the file (default: the latest).")] = None,
         capital: Annotated[float | None, typer.Option(help="Dollars to run (default: settings, else NAV).")] = None,
         drop_blocked: Annotated[bool, typer.Option(help="Drop blocked orders instead of blocking the sheet.")] = False,
         borrow_check: bool = True, refresh_contracts: bool = False,
         as_json: Annotated[bool, JSON] = False) -> None:
    """Dry run: build and save an order sheet. Nothing is sent."""
    c = _conduit()
    t = _targets(targets, on)
    sheet = _run(lambda: c.plan(t, capital=capital, drop_blocked=drop_blocked, check_borrow=borrow_check,
                                refresh_contracts=refresh_contracts))
    _print_sheet(sheet, as_json=as_json)
    if not as_json:
        typer.echo(f"\nsaved: {c.journal.sheets / sheet.sheet_id}")


@app.command()
def show(sheet_id: str, rows: int = 50, as_json: Annotated[bool, JSON] = False) -> None:
    """An order sheet's summary and orders."""
    _print_sheet(_sheet(_conduit(), sheet_id), rows, as_json)


def _sheet(c, sheet_id: str):
    """The order sheet, or a short error naming the latest ones."""
    try:
        return c.sheet(sheet_id)
    except FileNotFoundError:
        latest = c.journal.sheet_ids()[-5:]
        fail(f"no order sheet {sheet_id}" + (f"; the latest: {', '.join(reversed(latest))}" if latest
                                              else " (none planned yet: `conduit plan`)"))


@app.command()
@one_writer
def submit(sheet_id: str, live: Annotated[bool, typer.Option(help="Allow a live (non-paper) account.")] = False,
           yes: Annotated[bool, typer.Option("--yes", help="Skip the confirmation.")] = False) -> None:
    """Send a planned sheet's orders (market-on-close by default) after every check passes."""
    c = _conduit()
    sheet = _sheet(c, sheet_id)
    _print_sheet(sheet, 10)
    if not yes:
        kind = "LIVE" if live else "paper"
        typer.confirm(f"Send {sheet.to_send.height} {kind} {sheet.order_type} orders?", abort=True)
    placed = _run(lambda: c.submit(sheet_id, live=live))
    typer.echo(frame_text(placed.group_by("status").len("orders"), rows=None))


@app.command()
def orders(sheet_id: Annotated[str | None, typer.Argument()] = None) -> None:
    """Orders from this package (open and today's completed), optionally for one sheet."""
    typer.echo(frame_text(_run(lambda: _conduit().orders(sheet_id)), rows=60, width=terminal_width()))


@app.command()
@one_writer
def fills() -> None:
    """Pull today's executions into the journal and show the latest."""
    from ._config import mask

    fills = _run(lambda: _conduit().sync_fills())
    if "account" in fills.columns:                                  # account ids are printed masked
        fills = fills.with_columns(pl.col("account").map_elements(mask, return_dtype=pl.String))
    typer.echo(frame_text(fills, rows=40, width=terminal_width(), decimals={"commission": 2}))


@app.command()
@one_writer
def reconcile(sheet_id: str) -> None:
    """Expected against actual positions for a sheet, and fill prices against the decision price."""
    c = _conduit()
    _sheet(c, sheet_id)
    r = _run(lambda: c.reconcile(sheet_id))
    bad = r.filter((pl.col("diff") != 0) | (pl.col("unfilled") != 0))
    typer.echo(f"{r.height} names, {int((r['diff'] != 0).sum())} position mismatches, "
               f"{int((r['unfilled'] != 0).sum())} not fully filled, "
               f"median slippage {r['slippage_bps'].median() or 0:.1f} bp")
    typer.echo(frame_text(bad if bad.height else r, rows=40 if bad.height else 10, width=terminal_width(),
                          last=False, decimals={"commission": 2, "slippage_bps": 1}))


@app.command()
def cancel(sheet_id: str) -> None:
    """Cancel a sheet's open orders."""
    typer.echo(f"cancelled {_run(lambda: _conduit().cancel(sheet_id))} order(s)")


@app.command("cancel-all")
def cancel_all(yes: Annotated[bool, typer.Option("--yes")] = False) -> None:
    """Kill switch: cancel every open order in the account, including ones not from this package."""
    if not yes:
        typer.confirm("Cancel EVERY open order in the account?", abort=True)
    _run(lambda: _conduit().cancel_all())
    typer.echo("global cancel sent")
