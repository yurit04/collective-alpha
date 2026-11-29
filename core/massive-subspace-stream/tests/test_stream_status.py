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
