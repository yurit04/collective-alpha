"""`queen` command line: build the risk model and look at it."""

from __future__ import annotations

import logging
import sys
from typing import Annotated

import typer
from ocular_implant import count, duration, et_time, json_text, table, terminal_width

app = typer.Typer(help="borg-queen: factor risk model (and, later, portfolio construction).",
                  no_args_is_help=True, pretty_exceptions_show_locals=False)


@app.callback()
def main(verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False) -> None:
    root = logging.getLogger("borg_queen")
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    if not root.handlers:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
        root.addHandler(h)


@app.command()
def build(start: Annotated[str, typer.Option(help="First month of exposures.")] = "2011-01-01",
          top: Annotated[int, typer.Option(help="Estimation universe: top N companies.")] = 1000) -> None:
    """Estimate the risk model from `start` and write it under the data root."""
    from ._model import RiskModel, RiskSettings

    info = RiskModel().build(start, settings=RiskSettings(top=top))
    typer.echo(f"  {info['days']:,} days ({info['first_month']} to {info['last_month']}), "
               f"median R2 {info['median_r2']:.3f}, {info['seconds']}s")


@app.command()
def status(as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False) -> None:
    """When the risk model was built and with what settings."""
    from ._model import RiskModel

    model = RiskModel()
    info = model.status()
    if as_json:
        typer.echo(json_text(info))
        return
    if not info.get("built_at"):
        typer.echo(f"root   {model.root}\nbuilt  not yet (`queen build`)")
        return
    from ._styles import FACTORS, MARKET, STYLES

    factors = info.get("factors", [])
    styles = [f for f in factors if f in STYLES]
    sectors = [f for f in factors if f != MARKET and f not in STYLES]
    settings = ", ".join(f"{k} {v}" for k, v in (info.get("settings") or {}).items())
    rows = [
        ("root", str(model.root)),
        ("built", f"{et_time(info['built_at'])}, took {duration(info.get('seconds'))}"),
        ("estimated", f"from {info.get('start', '-')} to {info.get('end') or 'the latest data'}"),
        ("exposures", f"{info.get('first_month', '-')} to {info.get('last_month', '-')}"),
        ("factor returns", f"{count(info.get('days'))} days, median R2 {info.get('median_r2', '-')}"),
        ("factors", f"{len(factors)}: market; {len(sectors)} sectors ({', '.join(sectors)}); "
                    f"{len(styles)} styles ({', '.join(styles)})"
                    + ("" if len(factors) == len(FACTORS) else f" (this version has {len(FACTORS)})")),
        ("settings", settings or "-"),
    ]
    typer.echo("\n".join(table(rows, terminal_width())))


@app.command()
def check() -> None:
    """Forecast against realized risk on test portfolios; the market factor against SPY."""
    from ._model import RiskModel

    results = RiskModel().check()
    for name, ok, detail in results:
        typer.secho(f"  {'pass' if ok else 'FAIL'}    {name}  ({detail})", fg=None if ok else typer.colors.RED)
    if not all(ok for _, ok, _ in results):
        raise typer.Exit(1)
