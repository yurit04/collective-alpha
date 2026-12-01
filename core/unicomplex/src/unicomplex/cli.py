"""`collective` command line: `status` (read-only), `run` (the nightly steps in order),
`runs` (history) and `service` (the launchd job)."""

from __future__ import annotations

from typing import Annotated

import typer
from ocular_implant import (
    fail,
    json_text,
    short_errors,
    table,
    terminal_width,
)

from ._checks import collect, render, to_json
from ._config import ConfigError

app = typer.Typer(help="unicomplex: orchestration for the collective.", no_args_is_help=True,
                  pretty_exceptions_show_locals=False)
service_app = typer.Typer(help="The nightly run as a launchd job (macOS).", no_args_is_help=True)
app.add_typer(service_app, name="service")


def _names(value: str | None) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()] if value else []


@app.callback()
def main() -> None:
    """`status` only reads; `run` starts each package's own sync and build commands in order."""


@app.command()
@short_errors(ConfigError)
def status(
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """How fresh each store is against the nightly schedule. Exit code 1 when anything is
    stale or missing, so a cron job or a shell prompt can use it."""
    checks = collect()
    typer.echo(to_json(checks) if as_json else render(checks, width=terminal_width()))
    if any(c.state in ("stale", "missing") for c in checks):
        raise typer.Exit(1)


@app.command()
@short_errors(ConfigError)
def run(
    only: Annotated[str | None, typer.Option(help="Comma-separated steps to run (default: all).")] = None,
    skip: Annotated[str | None, typer.Option(help="Comma-separated steps to leave out.")] = None,
    force: Annotated[bool, typer.Option(help="Run even if a full run succeeded in the last few hours.")] = False,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Show the steps and commands; run nothing.")] = False,
    quiet: Annotated[bool, typer.Option(help="Print only progress lines (the log has everything).")] = False,
    scheduled: Annotated[bool, typer.Option(
        "--scheduled", help="What the scheduled job runs: the full run, a catch-up of what the day's run "
                            "left failed or deferred, or nothing; defers steps while on battery.")] = False,
) -> None:
    """Run the nightly steps one after another: massive, edgar, finra, vinculum, nanoprobe, queen.
    A failed step does not stop the rest; the exit code is 1 if any step failed. A second run
    while one holds the lock exits 0 without doing anything."""
    from ._runner import Runner

    runner = Runner()
    try:
        res = runner.run(_names(only), _names(skip), force=force, dry_run=dry_run, echo=typer.echo, quiet=quiet,
                         scheduled=scheduled)
    except ValueError as exc:
        fail(str(exc), 2)
    if res.status == "dry-run":
        from ._runner import render_dry_run

        typer.echo(render_dry_run(res, runner.root, terminal_width()))
    elif res.status in ("skipped", "locked"):
        typer.echo(res.detail)
    else:
        typer.echo(f"log: {res.log}")
        from ._notify import after_run

        after_run(res, runner.settings, echo=typer.echo)
    raise typer.Exit(res.exit_code)


@app.command()
@short_errors(ConfigError)
def runs(
    n: Annotated[int, typer.Option("-n", help="How many recent runs.")] = 10,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Recent runs, newest last: status, steps and how long each took."""
    from ._runner import Runner

    rows = Runner().history(n)
    if as_json:
        typer.echo(json_text(rows))
        return
    if not rows:
        typer.echo("no runs recorded yet")
        return
    from ._runner import render_runs

    typer.echo(render_runs(rows, terminal_width()))


@app.command()
@short_errors(ConfigError)
def roots(
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
    tsv: Annotated[bool, typer.Option(
        "--tsv", help="Tab-separated lines without a header (read by tools/*.sh).")] = False,
) -> None:
    """Where every store lives, as each package resolves it (collective.toml, *_DATA_ROOT).
    One row per store: name, kind (data, archive or journal), the variable that moves it, and the
    path. Only reads."""
    from ._roots import roots as all_roots

    found = all_roots()
    if as_json:
        typer.echo(json_text([r.to_dict() for r in found]))
        return
    rows = [(r.name, r.kind, r.env, str(r.path)) for r in found]
    if tsv:
        for row in rows:
            typer.echo("\t".join(row))
        return
    typer.echo("\n".join(table([("store", "kind", "variable", "path"), *rows])))


@service_app.command("install")
@short_errors(ConfigError)
def service_install(
    replace: Annotated[bool, typer.Option(
        help="First remove the per-package sync/build schedules (never the Massive stream).")] = False,
) -> None:
    """Install the launchd job: `collective run --scheduled` Tue-Sat at the run time (06:30) and
    at each catch-up time. Then shows the job as `collective service status` does."""
    from . import _services
    from ._config import load_settings

    s = load_settings()
    try:
        _, removed = _services.install(s, replace=replace)
    except RuntimeError as exc:
        fail(str(exc))
    typer.secho("installed the nightly job"
                + (f", after removing the old schedules: {', '.join(removed)}" if removed else ""),
                fg=typer.colors.GREEN)
    typer.echo("")
    typer.echo(_services.render_status(_services.status(s), terminal_width()))


@service_app.command("remove")
@short_errors(ConfigError)
def service_remove() -> None:
    """Unload and delete the launchd job (the per-package schedules are not reinstalled)."""
    from . import _services

    typer.echo("removed" if _services.remove() else "was not installed")


@service_app.command("status")
@short_errors(ConfigError)
def service_status(
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
) -> None:
    """Show the launchd job: installed and loaded, its state and last exit code, its schedule
    (and whether collective.toml still says the same), its log, and any per-package schedules
    still installed."""
    from . import _services
    from ._config import load_settings

    info = _services.status(load_settings())
    typer.echo(json_text(info) if as_json else _services.render_status(info, terminal_width()))


if __name__ == "__main__":
    app()
