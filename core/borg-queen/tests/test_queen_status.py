"""`queen status`: the build in words by default, build.json with --json."""

import json

from borg_queen import FACTORS, cli
from typer.testing import CliRunner

BUILD = {"built_at": "2026-11-28T14:05:14+00:00", "start": "2011-01-01", "end": None,
         "first_month": "2011-01-31", "last_month": "2026-11-27", "days": 3980, "median_r2": 0.3285,
         "factors": list(FACTORS), "settings": {"top": 1000, "shrink": 0.3}, "seconds": 121.0}


def test_status_before_and_after_a_build(tmp_path, monkeypatch):
    monkeypatch.setenv("BORG_QUEEN_DATA_ROOT", str(tmp_path / "q"))
    r = CliRunner().invoke(cli.app, ["status"])
    assert r.exit_code == 0 and "not yet (`queen build`)" in r.output
    (tmp_path / "q").mkdir()
    (tmp_path / "q" / "build.json").write_text(json.dumps(BUILD))
    lines = CliRunner().invoke(cli.app, ["status"]).output.splitlines()
    assert lines[1] == "built           2026-11-28 09:05, took 2m"
    assert lines[2] == "estimated       from 2011-01-01 to the latest data"
    assert lines[4] == "factor returns  3,980 days, median R2 0.3285"
    assert lines[5].startswith("factors         21: market; 12 sectors (") and "8 styles (size, value" in lines[5]
    assert lines[6] == "settings        top 1000, shrink 0.3"
    assert json.loads(CliRunner().invoke(cli.app, ["status", "--json"]).output) == BUILD
