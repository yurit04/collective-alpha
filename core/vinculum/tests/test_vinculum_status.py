"""`vinculum status`: the build's counts in words by default, the status dict with --json."""

import json

from typer.testing import CliRunner
from vinculum import cli

INFO = {"root": "/data/vinculum", "market_cap_bytes": 926_000_000, "built_at": "2026-11-28T13:56:41+00:00",
        "seconds": 224.2, "through": "2026-11-27", "years": [2003, 2026], "rewritten": [2026, 2026],
        "rows": 31637625, "cik_status": {"verified": 23665, "rejected": 961, "filled": 2041},
        "basis": {"calibrated_raw": 7, "assumed": 14269}, "share_counts": 356256, "share_jumps": 2332,
        "unit_fixed": 2793, "implausible_counts": 655, "penny_adr_days": 24975, "splits_not_applied": 132,
        "price_only_events": 18, "public_float": {"ok": 53742}, "successors": {"cik": 297, "security": 122},
        "inherited_counts": 531}


def test_status_rows_say_it_in_words():
    rows = dict(cli._status_rows(INFO))
    assert rows["built"] == "2026-11-28 08:56, took 4m (rewrote 2026-2026)"
    assert rows["market cap"] == "2003-2026, through 2026-11-27, 31,637,625 rows"
    assert rows["CIKs"] == "verified 23,665, filled 2,041, rejected 961"          # largest first
    assert rows["basis"] == "assumed 14,269, calibrated raw 7"
    assert rows["share counts"] == ("356,256 (2,332 jumps, 2,793 fixed by a power of 1000, "
                                    "531 inherited from predecessors)")
    assert rows["withheld"] == "655 implausible share counts; 24,975 penny-ADR security-days"


def test_status_on_an_empty_store_and_json(tmp_path, monkeypatch):
    monkeypatch.delenv("COLLECTIVE_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("VINCULUM_DATA_ROOT", str(tmp_path / "v"))
    r = CliRunner().invoke(cli.app, ["status"])
    assert r.exit_code == 0, r.output
    assert "not yet (`vinculum build`)" in r.output
    assert json.loads(CliRunner().invoke(cli.app, ["status", "--json"]).output)["market_cap_size"] == "0.00 GB"


def test_service_status_in_words_and_json(tmp_path, monkeypatch):
    import plistlib
    import subprocess

    from vinculum import _services

    monkeypatch.setattr(_services, "AGENTS_DIR", tmp_path)
    monkeypatch.setattr(_services, "_launchctl", lambda *a: subprocess.CompletedProcess(a, 113, "", ""))
    r = CliRunner().invoke(cli.app, ["service", "status"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[1] == "installed  no (the nightly job runs `vinculum build`: `collective service status`)"
    _services.plist_path().write_bytes(plistlib.dumps(
        {"StartCalendarInterval": [{"Weekday": d, "Hour": 7, "Minute": 0} for d in range(2, 7)]}))
    lines = CliRunner().invoke(cli.app, ["service", "status"]).output.splitlines()
    assert "loaded       no (launchd does not know it: `launchctl bootstrap gui/" in lines[2]
    assert lines[4] == "schedule     Tue-Sat at 07:00" and lines[-1].startswith("nightly job  `collective run` runs")
    data = json.loads(CliRunner().invoke(cli.app, ["service", "status", "--json"]).output)
    assert data["installed"] is True and data["times"] == ["07:00"]


def test_build_ends_with_the_status_report(monkeypatch):
    from types import SimpleNamespace

    fake = SimpleNamespace(build=lambda years: dict(INFO), status=lambda: dict(INFO))
    monkeypatch.setattr(cli, "_vinculum", lambda: fake)
    lines = CliRunner().invoke(cli.app, ["build"]).output.splitlines()
    assert lines[0].startswith("root ") and lines[1] == "built         2026-11-28 08:56, took 4m (rewrote 2026-2026)"
