"""`adapt status`: labelled lines by default, the status dict with --json."""

import json

from adaptation_matrix import cli
from typer.testing import CliRunner


def test_status_on_an_empty_store_and_json(tmp_path, monkeypatch):
    monkeypatch.delenv("COLLECTIVE_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADAPTATION_DATA_ROOT", str(tmp_path / "a"))
    r = CliRunner().invoke(cli.app, ["status"])
    assert r.exit_code == 0, r.output
    rows = {line[:15].strip(): line[15:] for line in r.output.splitlines()}
    assert rows["days measured"] == "0" and rows["range"] == "- to -" and rows["failed"] == "none"
    assert rows["store"] == "0.0 GB of 480 GB allowed" and rows["new days"].startswith(("open", "closed: "))
    assert json.loads(CliRunner().invoke(cli.app, ["status", "--json"]).output)["days_done"] == 0
