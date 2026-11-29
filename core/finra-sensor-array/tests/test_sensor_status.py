"""`sensor status`: a table of both datasets by default, the status dict with --json."""

import json

from finra_sensor_array import cli
from typer.testing import CliRunner


def test_status_table_and_json_on_an_empty_store(tmp_path, monkeypatch):
    monkeypatch.delenv("COLLECTIVE_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FINRA_DATA_ROOT", str(tmp_path / "finra"))
    r = CliRunner().invoke(cli.app, ["status"])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[2].split() == ["dataset", "days", "first", "last", "rows", "size"]
    assert lines[3].split() == ["short_interest", "0", "-", "-", "0", "0", "B"]
    assert "Nothing stored yet" in r.output
    data = json.loads(CliRunner().invoke(cli.app, ["status", "--json"]).output)
    assert data["short_volume"]["days"] == 0
