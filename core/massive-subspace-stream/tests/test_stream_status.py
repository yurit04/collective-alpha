"""`subspace stream status`: labelled lines by default, the status dict with --json."""

import json

from massive_subspace_stream import cli
from massive_subspace_stream._layout import Layout
from typer.testing import CliRunner

LAST = {"subscriptions": ["AM.*", "A.*"], "started_at": "2026-11-13T21:37:26+00:00", "connected": True,
        "connects": 550, "last_message_at": "2026-11-29T16:23:22+00:00", "last_flush_at": "2026-11-29T17:49:22+00:00",
        "messages": {"A": 14360066, "AM": 2606443}, "rows_written": {"bars_1s": 14360066},
        "last_error": None, "stopped_reason": "login refused", "updated_at": "2026-11-29T17:49:22+00:00"}


def test_stream_status_in_words_and_json(tmp_path):
    root = tmp_path / "massive"
    r = CliRunner().invoke(cli.app, ["--data-root", str(root), "stream", "status"])
    assert r.exit_code == 0, r.output
    assert r.output.startswith("running  no (`subspace stream start`")
    layout = Layout(root)
    layout.run_dir.mkdir(parents=True, exist_ok=True)
    (layout.run_dir / "stream.status.json").write_text(json.dumps(LAST))
    lines = CliRunner().invoke(cli.app, ["--data-root", str(root), "stream", "status"]).output.splitlines()
    assert lines[0].startswith("running        no (stopped: login refused)")
    assert "connected      yes (550 connects)" in lines and "subscriptions  AM.*, A.*" in lines
    assert "last message   2026-11-29 11:23" in lines and "received       A 14,360,066, AM 2,606,443" in lines
    assert "last error     none" in lines
    data = json.loads(CliRunner().invoke(cli.app, ["--data-root", str(root), "stream", "status", "--json"]).output)
    assert data == {"running": False, "last_status": LAST}


def test_stream_stop_says_what_the_launchd_job_does_next(tmp_path, monkeypatch):
    """A clean stop is not restarted before the next login. Without the job (Linux), launchd is not asked."""
    from massive_subspace_stream import _services
    from massive_subspace_stream._ingest import stream

    states = []
    monkeypatch.setattr(stream, "read_status", lambda layout: {"running": states.pop(0), "pid": 4711})
    killed = []
    monkeypatch.setattr(cli.os, "kill", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    monkeypatch.setattr(_services, "AGENTS_DIR", tmp_path)

    def no_launchd(*a):
        raise AssertionError("launchd was asked")

    monkeypatch.setattr(_services, "launchctl", no_launchd)
    states[:] = [True, False]
    r = CliRunner().invoke(cli.app, ["--data-root", str(tmp_path), "stream", "stop"])
    assert r.exit_code == 0 and r.output.strip() == "stream stopped" and killed == [4711]

    monkeypatch.setattr(_services, "status", lambda name: {"loaded": True})
    _services.plist_path("stream").write_text("")
    states[:] = [True, False]
    out = CliRunner().invoke(cli.app, ["--data-root", str(tmp_path), "stream", "stop"]).output
    assert "starts it again at the next login" in out and "launchctl kickstart gui/" in out


def test_service_status_shows_both_jobs(tmp_path, monkeypatch):
    import plistlib
    import subprocess

    from massive_subspace_stream import _services

    printed = "\tstate = running\n\tpid = 1924\n\tlast exit code = (never exited)\n"
    monkeypatch.setattr(_services, "AGENTS_DIR", tmp_path)
    monkeypatch.setattr(_services, "launchctl", lambda *a: subprocess.CompletedProcess(a, 0, printed, ""))
    _services.plist_path("stream").write_bytes(plistlib.dumps(
        {"RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False}, "StandardOutPath": "/l/stream.log"}))
    out = CliRunner().invoke(cli.app, ["service", "status"]).output
    sync, stream = out.split("\n\n")
    assert sync.splitlines()[1] == "installed  no (the nightly job runs `subspace sync`: `collective service status`)"
    assert "state      running, pid 1924" in stream and "schedule   at login, restarted after a failure" in stream
    data = json.loads(CliRunner().invoke(cli.app, ["service", "status", "--only", "stream", "--json"]).output)
    assert list(data) == ["stream"] and data["stream"]["restart"] == "after a failure"


def test_identity_report_rows_in_words():
    rows = dict(cli._report_rows({"bar_days": 50398749, "bar_days_mapped_pct": 100.0, "id_source":
                                  {"symbol": 7023, "composite_figi": 17529}, "ok": True}))
    assert rows["bar days"] == "50,398,749" and rows["bar days mapped pct"] == "100.0"
    assert rows["id source"] == "composite_figi 17,529, symbol 7,023" and rows["ok"] == "True"
