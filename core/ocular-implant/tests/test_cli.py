"""fail and day_option: a short message and an exit code, never a traceback."""

from typing import Annotated

import typer
from ocular_implant import day_option, fail
from typer.testing import CliRunner

app = typer.Typer()


@app.command()
def show(day: Annotated[str, typer.Argument(callback=day_option)],
         end: Annotated[list[str] | None, typer.Option("--end", callback=day_option)] = None) -> None:
    if day == "2026-11-28":
        fail(f"no bars on {day}: not a trading day")
    typer.echo(f"ok {day} {end}")


def test_a_bad_date_is_a_usage_error_and_fail_exits_1():
    run = CliRunner()
    r = run.invoke(app, ["notadate"])
    assert r.exit_code == 2 and "'notadate' is not a date: use YYYY-MM-DD" in r.output
    r = run.invoke(app, ["2026-11-27", "--end", "2026-11-30", "--end", "11/30"])
    assert r.exit_code == 2 and "'11/30' is not a date" in r.output
    r = run.invoke(app, ["2026-11-28"])
    assert r.exit_code == 1 and r.output.strip() == "no bars on 2026-11-28: not a trading day"
    assert "Traceback" not in r.output
    r = run.invoke(app, ["2026-11-27T10:00", "--end", "2026-11-30"])      # a timestamp's date counts
    assert r.exit_code == 0 and r.output.startswith("ok 2026-11-27T10:00")
