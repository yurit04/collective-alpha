"""`collective status` on fake stores: fresh, stale and missing cases, and the CLI exit code."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import polars as pl
import pytest
from typer.testing import CliRunner
from unicomplex import Check, collect, render
from unicomplex._checks import today_et

NOW = datetime(2026, 11, 4, 15, 0, tzinfo=UTC)          # Wednesday 10:00 ET
TODAY = today_et(NOW)                                    # 2026-11-04
YESTERDAY = date(2026, 11, 3)


@pytest.fixture(autouse=True)
def _own_root(tmp_path_factory, monkeypatch):
    """Never read or write the real unicomplex root (run history, lock) from a test."""
    monkeypatch.setenv("UNICOMPLEX_DATA_ROOT", str(tmp_path_factory.mktemp("unicomplex")))


def weekdays(a, b):
    out, d = [], a
    while d <= b:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


class FakeMassive:
    def __init__(self, last=YESTERDAY, running=True, last_message=None, rows_through=None, stray=()):
        self.last, self.running = last, running
        self.last_message = last_message or (NOW - timedelta(minutes=1)).isoformat()
        self.rows_through, self.stray = rows_through or last, list(stray)

    def trading_days(self, start, end):
        return weekdays(start, end)

    def bars(self, start, end, columns):
        days = [d for d in weekdays(start, min(end, self.rows_through)) + self.stray if start <= d <= end]
        return pl.DataFrame({"date": days}, schema={"date": pl.Date}).select(columns)

    def coverage(self):
        return pl.DataFrame({"dataset": ["bars_day", "bars_minute", "tickers"], "partitions": [5825, 5825, 1],
                             "first": ["2003-09-10"] * 2 + ["all"], "last": [self.last.isoformat()] * 2 + ["all"],
                             "rows": [1, 2, 3], "bytes": [1, 2, 3], "updated_at": ["x"] * 3})

    def stream_status(self):
        return {"running": self.running, "pid": 1,
                "last_status": {"connected": True, "last_message_at": self.last_message, "last_error": None}}


class FakeEdgar:
    def __init__(self, through="2026-11-03", current=True):
        self.through, self.current = through, current

    def status(self):
        return {"sync_through": self.through, "companies": 20000, "bulk_loaded_at": "2026-11-01T12:08:40+00:00",
                "last_sync": "2026-11-04T12:19:43+00:00", "series_current": self.current}


class FakeFinra:
    def __init__(self, si="2026-10-15", sv="2026-11-03"):
        self.si, self.sv = si, sv

    def status(self):
        return {"short_interest": {"days": 212, "last": self.si}, "short_volume": {"days": 4341, "last": self.sv}}


class FakeVinculum:
    def __init__(self, through="2026-11-03"):
        self.through = through

    def status(self):
        return {"through": self.through, "built_at": "2026-11-04T12:45:00+00:00", "rows": 123}


class FakeNanoprobe:
    def __init__(self, last="2026-11-03", built=True, behind=False):
        self.last, self.built, self.behind = last, built, behind

    def status(self):
        if not self.built:
            return {"built_at": None, "years": 0, "rows": 0, "first_date": None, "last_date": None,
                    "minute_bars_last": "2026-11-03", "behind": True}
        return {"built_at": "2026-11-04T11:50:00+00:00", "years": 24, "rows": 49_500_000, "first_date": "2003-09-10",
                "last_date": self.last, "minute_bars_last": "2026-11-03", "behind": self.behind}


class FakeRisk:
    def __init__(self, last_month="2026-11-02", built=True):
        self.last_month, self.built = last_month, built

    def status(self):
        return {"built_at": "2026-11-03T19:50:31", "last_month": self.last_month, "days": 3962} if self.built else {}


class FakeAdaptation:
    def __init__(self, days=0):
        self.days = days

    def status(self):
        return {"days_done": self.days, "by_set": {"recent": self.days}, "last": "2026-11-03", "store_gb": 1.5,
                "failed": []}


class Broken:
    def status(self):
        raise FileNotFoundError("not built yet. Run: vinculum build")


def _run(**kw):
    base = {"massive": FakeMassive(), "edgar": FakeEdgar(), "finra": FakeFinra(), "vinculum": FakeVinculum(),
            "nanoprobe": FakeNanoprobe(), "risk": FakeRisk(), "adaptation": FakeAdaptation(), "now": NOW}
    return collect(**{**base, **kw})


def by_name(checks: list[Check]) -> dict[str, Check]:
    return {f"{c.source}/{c.name}": c for c in checks}


def test_everything_fresh(tmp_path):
    c = by_name(_run(conduit_root=tmp_path))
    assert {k: v.state for k, v in c.items()} == {
        "massive/bars_day": "ok", "massive/bars_minute": "ok", "massive/stream": "ok", "edgar/facts": "ok",
        "edgar/series": "ok", "finra/short_interest": "ok", "finra/short_volume": "ok", "vinculum/market_cap": "ok",
        "nanoprobe/summaries": "ok", "borg-queen/risk_model": "ok", "adaptation-matrix/costs": "info", "transwarp-conduit/orders": "info",
        "unicomplex/nightly_run": "info"}
    assert c["massive/bars_day"].expected == "2026-11-03" and c["massive/bars_day"].last == "2026-11-03"
    text = render(list(c.values()), NOW)
    assert "everything is as fresh" in text and "collective status at 2026-11-04 10:00 ET" in text


def test_render_names_each_source_once_shows_et_and_wraps_details():
    checks = [Check("vinculum", "market_cap", "ok", "2026-11-03", "2026-11-03",
                    "built 2026-11-04 09:56, " + "a long detail " * 8),
              Check("vinculum", "other", "stale", "2026-11-04T14:05+00:00", "2026-11-04T11:30+00:00", "x")]
    lines = render(checks, NOW, width=100).splitlines()
    assert lines[1] == "" and lines[2].split()[:3] == ["source", "check", "state"]
    rows = lines[3:-2]
    assert rows[0].startswith("vinculum  market_cap") and all(len(r) <= 100 for r in rows)
    detail_at = rows[0].index("built")
    assert all(r[:detail_at].strip() == "" for r in rows[1:-1])   # wrapped under the detail column
    assert "2026-11-04 09:56" in rows[0] or "2026-11-04 09:56" in rows[1]
    assert rows[-1].startswith(" " * len("vinculum")) and "2026-11-04 09:05  2026-11-04 06:30" in rows[-1]
    assert lines[-1].startswith("1 check(s) need attention: vinculum/other")
    one_line = render(checks, NOW).splitlines()   # no width (piped output): rows are never wrapped
    assert len(one_line) == len(checks) + 5


def test_stale_and_missing(tmp_path):
    two_days_ago = date(2026, 11, 2)
    c = by_name(_run(massive=FakeMassive(last=two_days_ago, running=False), edgar=FakeEdgar("2026-10-30", current=False),
                     finra=FakeFinra(si="2026-10-01"), vinculum=Broken(), nanoprobe=FakeNanoprobe(built=False),
                     risk=FakeRisk(built=False), conduit_root=tmp_path))
    assert c["massive/bars_day"].state == "stale" and c["massive/bars_day"].expected == "2026-11-03"
    assert c["massive/stream"].state == "stale" and "not running" in c["massive/stream"].detail
    assert c["edgar/facts"].state == "stale" and c["edgar/series"].state == "stale"
    assert c["finra/short_interest"].state == "stale" and c["finra/short_volume"].state == "ok"
    assert c["vinculum/market_cap"].state == "missing" and "vinculum build" in c["vinculum/market_cap"].detail
    assert c["nanoprobe/summaries"].state == "missing" and "nanoprobe build" in c["nanoprobe/summaries"].detail
    assert c["borg-queen/risk_model"].state == "missing"
    assert "need attention" in render(list(c.values()), NOW)


def test_monday_expects_friday_and_edgar_slack():
    monday = datetime(2026, 11, 9, 14, 0, tzinfo=UTC)
    c = by_name(collect(massive=FakeMassive(last=date(2026, 11, 6)), edgar=FakeEdgar("2026-11-06"),
                        finra=FakeFinra(sv="2026-11-06"), vinculum=FakeVinculum("2026-11-06"),
                        nanoprobe=FakeNanoprobe("2026-11-06"), risk=FakeRisk(),
                        conduit_root="/nonexistent", now=monday))
    assert c["massive/bars_day"].state == "ok" and c["edgar/facts"].state == "ok" and c["finra/short_volume"].state == "ok"
    assert c["transwarp-conduit/orders"].state == "info" and "no order sheets" in c["transwarp-conduit/orders"].detail


def test_day_bars_on_non_trading_days_or_short_of_the_catalogue_are_stale():
    """The catalogue said 2026-12-11 was stored while the rows, dated a day early, ended on
    12-10 and one sat on a Sunday: status reads the dates of the rows."""
    c = by_name(_run(massive=FakeMassive(rows_through=date(2026, 11, 2), stray=[date(2026, 11, 1)]),
                     conduit_root="/x"))["massive/bars_day"]
    assert c.state == "stale" and c.last == "2026-11-02"
    assert "catalogued through 2026-11-03, rows through 2026-11-02" in c.detail
    assert "non-trading days 2026-11-01" in c.detail and "verify --dataset bars_day --repair" in c.detail
    fresh = by_name(_run(conduit_root="/x"))["massive/bars_day"]
    assert fresh.state == "ok" and "verify" not in fresh.detail


def test_quiet_stream_in_market_hours_is_stale():
    c = by_name(_run(massive=FakeMassive(last_message=(NOW - timedelta(hours=2)).isoformat()), conduit_root="/x"))
    assert c["massive/stream"].state == "stale"
    night = datetime(2026, 11, 4, 2, 0, tzinfo=UTC)
    c = by_name(collect(massive=FakeMassive(last_message=(night - timedelta(hours=5)).isoformat()), edgar=FakeEdgar(),
                        finra=FakeFinra(), vinculum=FakeVinculum(), nanoprobe=FakeNanoprobe(), risk=FakeRisk(),
                        conduit_root="/x", now=night))
    assert c["massive/stream"].state == "ok"                 # outside market hours a quiet stream is fine


def test_nanoprobe_summaries_behind():
    c = by_name(_run(nanoprobe=FakeNanoprobe(last="2026-10-30", behind=True), conduit_root="/x"))["nanoprobe/summaries"]
    assert c.state == "stale" and c.last == "2026-10-30" and c.expected == "2026-11-03"
    assert "behind the minute bars (2026-11-03)" in c.detail


def test_nanoprobe_uses_the_given_massive_store(tmp_path, monkeypatch):
    """Without a nanoprobe fake, the default Nanoprobe reads the same Massive store as the rest."""
    monkeypatch.setenv("NANOPROBE_DATA_ROOT", str(tmp_path / "nanoprobe"))
    calls = []

    class Counting(FakeMassive):
        def coverage(self):
            calls.append(1)
            return super().coverage()

    c = by_name(_run(massive=Counting(), nanoprobe=None, conduit_root="/x"))["nanoprobe/summaries"]
    assert c.state == "missing" and "nanoprobe build" in c.detail      # empty root: not built
    assert len(calls) == 2                                               # massive_checks, then Nanoprobe.status


def test_conduit_journal_is_read(tmp_path):
    from transwarp_conduit import Journal

    Journal(tmp_path).event("plan", sheet_id="x")             # events only, no sheet folders
    assert by_name(_run(conduit_root=tmp_path))["transwarp-conduit/orders"].detail == "no order sheets yet"


def test_cli_exit_code(monkeypatch):
    from unicomplex import cli

    monkeypatch.setattr(cli, "collect", lambda: [Check("massive", "bars_day", "ok", "2026-11-03", "2026-11-03", "")])
    r = CliRunner().invoke(cli.app, ["status"])
    assert r.exit_code == 0 and "everything is as fresh" in r.output
    monkeypatch.setattr(cli, "collect", lambda: [Check("edgar", "series", "stale", None, "current", "rebuild")])
    r = CliRunner().invoke(cli.app, ["status", "--json"])
    assert r.exit_code == 1 and '"state": "stale"' in r.output


def test_cost_archive_is_context_only():
    c = by_name(_run(conduit_root="/x"))["adaptation-matrix/costs"]
    assert c.state == "info" and "adapt run" in c.detail
    c = by_name(_run(adaptation=FakeAdaptation(days=3), conduit_root="/x"))["adaptation-matrix/costs"]
    assert c.state == "info" and c.last == "2026-11-03" and "3 days (recent 3)" in c.detail


def test_the_night_expects_what_the_last_run_stored(tmp_path):
    """Between midnight and the nightly run's ready-by time, the morning's data is not stale; once
    the run has finished, or ready-by has passed, it is."""
    from types import SimpleNamespace

    from unicomplex import Settings
    from unicomplex._checks import ET, synced_day

    def at(h, m=0, day=4):
        return datetime(2026, 11, day, h, m, tzinfo=ET)

    def runner(*runs):
        return SimpleNamespace(settings=Settings(), day_runs=lambda now: list(runs))

    wed, tue = date(2026, 11, 4), date(2026, 11, 3)
    assert synced_day(runner(), at(0, 30), ET) == tue            # Tuesday's run is the latest due
    assert synced_day(runner(), at(6, 31), ET) == tue            # running
    assert synced_day(runner({"run_id": "x"}), at(7, 30), ET) == wed   # finished
    assert synced_day(runner(), at(9, 1), ET) == wed             # should have finished
    assert synced_day(runner(), at(8, 0, day=9), ET) == date(2026, 11, 7)   # Monday: Saturday's run
    assert synced_day(runner(), at(1, 0, day=10), ET) == date(2026, 11, 7)  # Tuesday night too


def test_status_at_night_is_fresh_after_the_days_run(tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        night = datetime(2026, 11, 5, 5, 0, tzinfo=UTC)          # Thursday 00:00 ET, data through Tuesday
        c = by_name(_run(now=night, conduit_root=tmp_path))
        assert c["massive/bars_day"].state == c["finra/short_volume"].state == c["vinculum/market_cap"].state == "ok"
        late = by_name(_run(now=night + timedelta(hours=10), conduit_root=tmp_path))
        assert late["massive/bars_day"].state == "stale" and late["massive/bars_day"].expected == "2026-11-04"
    finally:
        monkeypatch.undo()
        time.tzset()
