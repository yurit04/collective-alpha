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


def test_service_status_in_words_and_json(tmp_path, monkeypatch):
    import plistlib
    import subprocess

    from finra_sensor_array import _services

    monkeypatch.setattr(_services, "AGENTS_DIR", tmp_path)
    monkeypatch.setattr(_services, "_launchctl", lambda *a: subprocess.CompletedProcess(a, 113, "", ""))
    r = CliRunner().invoke(cli.app, ["service", "status"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[1] == "installed  no (the nightly job runs `sensor sync`: `collective service status`)"
    _services.plist_path().write_bytes(plistlib.dumps(
        {"StartCalendarInterval": [{"Weekday": d, "Hour": 7, "Minute": 0} for d in range(2, 7)]}))
    lines = CliRunner().invoke(cli.app, ["service", "status"]).output.splitlines()
    assert "loaded       no (launchd does not know it: `launchctl bootstrap gui/" in lines[2]
    assert lines[4] == "schedule     Tue-Sat at 07:00" and lines[-1].startswith("nightly job  `collective run` runs")
    data = json.loads(CliRunner().invoke(cli.app, ["service", "status", "--json"]).output)
    assert data["installed"] is True and data["times"] == ["07:00"]
