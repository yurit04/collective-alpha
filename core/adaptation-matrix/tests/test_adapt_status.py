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


def test_calibration_report_in_words_and_tables():
    from types import SimpleNamespace

    import polars as pl

    by_size = pl.DataFrame({"size": ["<1M", ">10B"], "stock_days": [183423, 1400], "measured_bps": [86.27409, 0.841455],
                            "fit_ratio": [1.18, 1.2153]})
    spread = SimpleNamespace(rows=2143076, adv_slope=-0.388, vol_slope=0.6244, knots=[(1e6, -0.1122)],
                             levels={y: 3.0 for y in range(2003, 2027)})
    cal = SimpleNamespace(spread=spread, test_start="2026-05-11", validation=by_size, close=by_size, impact=by_size,
                          tod_pairs=lambda: ((1, 3.71), (390, 0.6)))
    text = cli._calibration_text(cal, 100)
    lines = text.splitlines()
    assert lines[0] == "spread fit  2,143,076 stock-days: ADV slope -0.3880, volatility slope 0.6244; knots"
    assert lines[1] == " " * 12 + "$1.00M ADV -0.1122"                         # wrapped, kept together
    assert "\xa0" not in text and all(len(line) <= 100 for line in lines)
    assert "held out from 2026-05-11 (fit on earlier days), by ADV:" in lines
    i = lines.index("held out from 2026-05-11 (fit on earlier days), by ADV:")
    assert lines[i + 2].split() == ["<1M", "183,423", "86.27", "1.18"]               # bps and ratios: 2 decimals
    assert any(line.startswith("time of day  ") and "1 3.71, 390 0.60" in line for line in lines)
    assert lines[-1].startswith("SPREAD_FIT   unimatrix_zero.SPREAD_FIT ")


def test_show_on_an_empty_store_and_a_bad_date(tmp_path, monkeypatch):
    monkeypatch.delenv("COLLECTIVE_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADAPTATION_DATA_ROOT", str(tmp_path / "a"))
    r = CliRunner().invoke(cli.app, ["show", "AAPL", "--start", "2026-01-02"])
    assert r.exit_code == 1 and r.output.strip() == (
        "no measured days for AAPL from 2026-01-02 to the last day (`adapt status` shows the range measured)")
    bad = CliRunner().invoke(cli.app, ["show", "AAPL", "--end", "2026-13-01"])
    assert bad.exit_code == 2 and "'2026-13-01' is not a date: use YYYY-MM-DD" in bad.output


def test_calibrate_on_an_empty_store_says_so(tmp_path, monkeypatch):
    monkeypatch.delenv("COLLECTIVE_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ADAPTATION_DATA_ROOT", str(tmp_path / "a"))
    r = CliRunner().invoke(cli.app, ["calibrate"])
    assert r.exit_code == 1 and r.output.strip() == (
        "no measured day to calibrate on (`adapt status`; `adapt run` measures)")
