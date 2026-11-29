"""`cortical status`: labelled lines by default, the status dict with --json."""

import json

from edgar_cortical_node import cli
from typer.testing import CliRunner

INFO = {"root": "/data/edgar", "facts_bytes": 529_000_000, "companies": 20515, "profiles": 48049,
        "bulk_last_modified": "Wed, 11 Nov 2026 04:28:57 GMT", "bulk_loaded_at": "2026-11-11T22:18:41+00:00",
        "profiles_last_modified": "Wed, 11 Nov 2026 04:36:55 GMT", "profiles_loaded_at": "2026-11-11T22:22:10+00:00",
        "facts_version": 11, "facts_updated_at": "2026-11-28T13:48:33+00:00", "last_sync": "2026-11-28T13:48:58+00:00",
        "sync_through": "2026-11-27", "index_pending": ["2026-11-26"], "retry_ciks": ["0000320193"],
        "series_built_at": "2026-11-28T13:52:45+00:00", "series_facts_version": 10, "series_current": False}


def test_status_rows_say_it_in_words():
    rows = dict(cli._status_rows(INFO))
    assert rows["root"] == "/data/edgar (504.5 MB of facts)"
    assert rows["companies"] == "20,515 (48,049 profiles)"
    assert rows["synced through"] == "2026-11-27, last sync 2026-11-28 08:48"
    assert rows["waiting"] == "daily index for 2026-11-26 (asked again next sync); 1 companies to fetch again"
    assert rows["bulk file"] == "the SEC's of 2026-11-10 23:28, loaded 2026-11-11 17:18"
    assert rows["series"].startswith("out of date, built 2026-11-28 08:52 from facts version 10")


def test_status_on_an_empty_store_and_json(tmp_path, monkeypatch):
    monkeypatch.delenv("COLLECTIVE_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EDGAR_DATA_ROOT", str(tmp_path / "edgar"))
    r = CliRunner().invoke(cli.app, ["status"])
    assert r.exit_code == 0, r.output
    assert "not loaded (`cortical backfill`" in r.output and "{" not in r.output
    data = json.loads(CliRunner().invoke(cli.app, ["status", "--json"]).output)
    assert data["companies"] == 0 and data["facts_size"] == "0.00 GB"


def test_service_status_in_words_and_json(tmp_path, monkeypatch):
    import plistlib
    import subprocess

    from edgar_cortical_node import _services

    monkeypatch.setattr(_services, "AGENTS_DIR", tmp_path)
    monkeypatch.setattr(_services, "_launchctl", lambda *a: subprocess.CompletedProcess(a, 113, "", ""))
    r = CliRunner().invoke(cli.app, ["service", "status"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[1] == "installed  no (the nightly job runs `cortical sync`: `collective service status`)"
    _services.plist_path().write_bytes(plistlib.dumps(
        {"StartCalendarInterval": [{"Weekday": d, "Hour": 7, "Minute": 0} for d in range(2, 7)]}))
    lines = CliRunner().invoke(cli.app, ["service", "status"]).output.splitlines()
    assert "loaded       no (launchd does not know it: `launchctl bootstrap gui/" in lines[2]
    assert lines[4] == "schedule     Tue-Sat at 07:00" and lines[-1].startswith("nightly job  `collective run` runs")
    data = json.loads(CliRunner().invoke(cli.app, ["service", "status", "--json"]).output)
    assert data["installed"] is True and data["times"] == ["07:00"]
