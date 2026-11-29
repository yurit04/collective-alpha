"""`nanoprobe status`: labelled lines by default, the status dict with --json."""

import json

from nanoprobe_array import cli
from typer.testing import CliRunner


def test_status_on_empty_stores_and_json(tmp_path, monkeypatch):
    monkeypatch.delenv("COLLECTIVE_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NANOPROBE_DATA_ROOT", str(tmp_path / "n"))
    monkeypatch.setenv("SUBSPACE_DATA_ROOT", str(tmp_path / "m"))
    r = CliRunner().invoke(cli.app, ["status"])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[1] == "summaries    none yet (`nanoprobe build`)" and lines[2] == "minute bars  none stored"
    assert json.loads(CliRunner().invoke(cli.app, ["status", "--json"]).output)["years"] == 0
