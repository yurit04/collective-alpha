"""`collective run` with fake commands, clock and sleep: order, failures, the lock, busy
retries, dry runs, skip-if-recent; the nightly status check; the launchd plist and the
refusal to install next to the per-package schedules."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from unicomplex import STEPS, Runner, Settings, Step, _runner, _services
from unicomplex._checks import last_scheduled, nightly_checks
from unicomplex._runner import StepTimeout

ET = ZoneInfo("America/New_York")
START = datetime(2026, 11, 6, 11, 30, tzinfo=UTC)  # Friday 06:30 ET


@pytest.fixture(autouse=True)
def _own_root(tmp_path_factory, monkeypatch):
    """Never read or write the real unicomplex root (run history, lock) from a test."""
    monkeypatch.setenv("UNICOMPLEX_DATA_ROOT", str(tmp_path_factory.mktemp("unicomplex")))


class Clock:
    def __init__(self, start=START):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class Fake:
    """Records each command; exit codes per step name (a list is consumed one per attempt)."""

    def __init__(self, clock, codes=None, seconds=60):
        self.clock, self.codes, self.seconds, self.calls = clock, dict(codes or {}), seconds, []
        self.timeouts = {}

    def __call__(self, argv, out, timeout=None):
        name = Path(argv[0]).name
        self.calls.append([name, *argv[1:]])
        self.timeouts[name] = timeout
        out(f"{name} working")
        self.clock.advance(self.seconds)
        code = self.codes.get(name, 0)
        if isinstance(code, list):
            return code.pop(0) if len(code) > 1 else code[0]
        return code


def make(tmp_path, codes=None, steps=STEPS, power="ac", **settings):
    """`power`: what the fake power source answers, a string or a list consumed one per check."""
    clock = Clock()
    fake = Fake(clock, codes)
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        clock.advance(s)

    def source():
        return power.pop(0) if isinstance(power, list) and len(power) > 1 else (
            power[0] if isinstance(power, list) else power)

    runner = Runner(Settings(data_root=tmp_path, **settings), steps=steps, execute=fake, clock=clock,
                    sleep=sleep, resolve=lambda name: f"/bin/{name}", power=source)
    return runner, fake, clock, sleeps


def test_runs_every_step_in_order_and_records_it(tmp_path):
    runner, fake, _, _ = make(tmp_path)
    lines = []
    res = runner.run(echo=lines.append)
    assert res.status == "ok" and res.exit_code == 0
    assert fake.calls == [["subspace", "sync"], ["cortical", "sync"], ["sensor", "sync"],
                          ["vinculum", "build"], ["nanoprobe", "build"], ["queen", "build"]]
    log = Path(res.log).read_text()
    def at(minutes):   # progress lines carry the machine's local time
        return (START + timedelta(minutes=minutes)).astimezone().strftime("%H:%M:%S")

    assert "    subspace working" in log and f"=== {at(6)} [6/6] queen: ok, 1m" in log
    assert lines[0].startswith(f"=== {START.astimezone():%Y-%m-%d} {at(0)} run ")  # the date once
    assert lines[1] == f"=== {at(0)} [1/6] massive: subspace sync"
    assert "    subspace working" in lines                   # not quiet: step output is echoed, indented
    assert lines[-1] == (f"=== {at(6)} done: ok in 6m: massive 1m, edgar 1m, finra 1m, vinculum 1m, "
                         "nanoprobe 1m, queen 1m")
    [row] = runner.history()
    assert row["status"] == "ok" and row["full"] and row["failed"] == []
    assert [s["seconds"] for s in row["steps"]] == [60.0] * 6
    assert runner.running() is None                          # the lock was released


def test_quiet_echoes_progress_only(tmp_path):
    runner, _, _, _ = make(tmp_path)
    lines = []
    runner.run(echo=lines.append, quiet=True)
    assert not any("working" in x for x in lines) and any("queen: ok" in x for x in lines)


def test_a_failed_step_does_not_stop_the_rest(tmp_path):
    runner, fake, _, _ = make(tmp_path, codes={"cortical": 1})
    res = runner.run()
    assert len(fake.calls) == 6                               # vinculum still rebuilt
    assert res.status == "failed" and res.exit_code == 1 and res.failed == ["edgar"]
    assert runner.last()["failed"] == ["edgar"]


def test_missing_executable_fails_that_step(tmp_path):
    runner, fake, _, _ = make(tmp_path)
    runner.resolve = lambda name: None if name == "nanoprobe" else f"/bin/{name}"
    res = runner.run()
    assert res.failed == ["nanoprobe"] and res.steps[4].exit_code == 127
    assert ["queen", "build"] in fake.calls


def test_a_program_that_cannot_be_started_fails_only_its_step(tmp_path):
    script = tmp_path / "broken"
    script.write_text("#!/no/such/interpreter\n")      # a virtual environment that was moved
    script.chmod(0o755)
    runner, fake, _, _ = make(tmp_path)
    execute = _runner._subprocess
    runner.execute = lambda argv, out, timeout: (execute if argv[0] == str(script) else fake)(argv, out, timeout)
    runner.resolve = lambda name: str(script) if name == "cortical" else f"/bin/{name}"
    res = runner.run()
    assert res.status == "failed" and res.failed == ["edgar"] and len(res.steps) == len(STEPS)
    assert res.steps[1].exit_code == 127 and "cannot start it" in res.steps[1].detail
    assert runner.last()["status"] == "failed"


def test_busy_step_is_retried_then_succeeds(tmp_path):
    runner, fake, _, sleeps = make(tmp_path, codes={"subspace": [2, 2, 0]})
    res = runner.run()
    assert res.status == "ok"
    assert res.steps[0].attempts == 3 and sleeps == [300, 300]
    assert res.steps[0].seconds == 60 * 3 + 600


def test_busy_step_gives_up_after_the_wait(tmp_path):
    runner, fake, _, sleeps = make(tmp_path, codes={"subspace": 2}, busy_retry_minutes=5, busy_wait_minutes=15)
    res = runner.run()
    assert res.steps[0].status == "busy" and res.steps[0].attempts == 4 and len(sleeps) == 3
    assert res.failed == ["massive"] and len(fake.calls) == 4 + 5   # the other steps still ran


def test_busy_code_only_counts_for_the_step_that_has_one(tmp_path):
    steps = tuple(Step(s.name, s.command) if s.name == "edgar" else s for s in STEPS)
    runner, _, _, sleeps = make(tmp_path, codes={"cortical": 2}, steps=steps)
    res = runner.run()
    assert res.failed == ["edgar"] and sleeps == [] and res.steps[1].attempts == 1


def test_only_and_skip(tmp_path):
    runner, fake, _, _ = make(tmp_path)
    res = runner.run(only=["vinculum", "massive"])
    assert fake.calls == [["subspace", "sync"], ["vinculum", "build"]] and not res.full
    fake.calls.clear()
    runner.run(skip=["queen"], force=True)
    assert [c[0] for c in fake.calls] == ["subspace", "cortical", "sensor", "vinculum", "nanoprobe"]
    with pytest.raises(ValueError, match="unknown step"):
        runner.run(only=["bogus"])
    assert runner.last(full=True) is None                     # neither was a full run


def test_dry_run_runs_and_writes_nothing(tmp_path):
    root = tmp_path / "uc"
    runner, fake, _, _ = make(root)
    res = runner.run(dry_run=True)
    assert res.status == "dry-run" and fake.calls == [] and not root.exists()
    assert res.steps[0].command == ["/bin/subspace", "sync"]


def test_skips_when_a_full_run_succeeded_recently(tmp_path):
    runner, fake, clock, _ = make(tmp_path)
    runner.run()
    clock.advance(3600)
    fake.calls.clear()
    res = runner.run()
    assert res.status == "skipped" and res.exit_code == 0 and fake.calls == []
    assert runner.run(force=True).status == "ok" and len(fake.calls) == 6
    clock.advance(4 * 3600)
    fake.calls.clear()
    assert runner.run().status == "ok"                       # older than 3 hours: runs


def test_a_failed_run_is_not_skipped(tmp_path):
    runner, fake, clock, _ = make(tmp_path, codes={"sensor": 1})
    runner.run()
    clock.advance(600)
    fake.codes = {}
    assert runner.run().status == "ok"


def test_second_runner_exits_while_the_lock_is_held(tmp_path):
    runner, fake, _, _ = make(tmp_path)
    seen = {}

    def nested(argv, out, timeout=None):
        if not seen:
            other, _, _, _ = make(tmp_path)
            seen["held"] = other.running()
            seen["res"] = other.run()
        return fake(argv, out)

    runner.execute = nested
    assert runner.run().status == "ok"
    assert seen["held"]["steps"][0] == "massive" and seen["held"]["pid"]
    assert seen["res"].status == "locked" and seen["res"].exit_code == 0
    assert len(runner.history()) == 1                        # the refused run records nothing


def test_lock_holds_across_processes(tmp_path):
    runner, _, _, _ = make(tmp_path)
    code = (
        "import sys, time\n"
        "from unicomplex import Runner, Settings\n"
        f"r = Runner(Settings(data_root={str(tmp_path)!r}), execute=lambda a, o, t: (print('in', flush=True), "
        "time.sleep(3), 0)[-1], resolve=lambda n: n, steps=[__import__('unicomplex').Step('x', ('x',))])\n"
        "r.run()\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "in"
    try:
        assert runner.running() is not None
        assert runner.run(only=["massive"]).status == "locked"
    finally:
        proc.wait()
    assert runner.running() is None


def test_real_subprocess_execute(tmp_path):
    steps = [Step("yes", (sys.executable, "-c", "print('hello')")),
             Step("no", (sys.executable, "-c", "import sys; sys.exit(3)"))]
    runner = Runner(Settings(data_root=tmp_path), steps=steps, resolve=lambda n: n)
    res = runner.run()
    assert [s.status for s in res.steps] == ["ok", "failed"] and res.steps[1].exit_code == 3
    assert "hello" in Path(res.log).read_text()


def test_interrupted_run_is_recorded(tmp_path):
    runner, fake, _, _ = make(tmp_path)

    def stop(argv, out, timeout=None):
        if Path(argv[0]).name == "sensor":
            raise KeyboardInterrupt
        return fake(argv, out)

    runner.execute = stop
    with pytest.raises(KeyboardInterrupt):
        runner.run()
    row = runner.last()
    assert row["status"] == "interrupted" and row["steps"][2]["status"] == "interrupted"
    assert runner.running() is None


def test_unreadable_history_lines_are_skipped(tmp_path):
    runner, _, _, _ = make(tmp_path)
    runner.run()
    with open(runner.history_path, "a") as fh:
        fh.write('{"run_id": "cut sho')
    assert len(runner.history()) == 1


# ------------------------------------------------------------------ status check
def test_last_scheduled_follows_the_tue_sat_schedule():
    sat = datetime(2026, 11, 7, 12, 0, tzinfo=ET)
    assert last_scheduled(sat, 6, 30, ET) == datetime(2026, 11, 7, 6, 30, tzinfo=ET)
    early = datetime(2026, 11, 7, 6, 40, tzinfo=ET)            # inside the grace period
    assert last_scheduled(early, 6, 30, ET) == datetime(2026, 11, 6, 6, 30, tzinfo=ET)
    monday = datetime(2026, 11, 9, 20, 0, tzinfo=ET)          # no runs Sun/Mon
    assert last_scheduled(monday, 6, 30, ET) == datetime(2026, 11, 7, 6, 30, tzinfo=ET)


def status_of(runner, now):
    [c] = nightly_checks(runner, now, tz=ET)
    return c


def test_status_nightly_run(tmp_path):
    runner, fake, clock, _ = make(tmp_path)
    assert status_of(runner, START).state == "info"           # nothing recorded yet
    runner.run()                                              # Friday 06:30-06:36 ET
    fri_noon = datetime(2026, 11, 6, 17, 0, tzinfo=UTC)
    c = status_of(runner, fri_noon)
    assert c.state == "ok" and "6 steps OK" in c.detail
    sat_noon = datetime(2026, 11, 7, 17, 0, tzinfo=UTC)
    assert status_of(runner, sat_noon).state == "stale"       # Saturday's run never happened
    monday = datetime(2026, 11, 9, 17, 0, tzinfo=UTC)
    assert status_of(runner, monday).state == "stale"         # still Saturday's that is missing

    clock.now = datetime(2026, 11, 7, 11, 30, tzinfo=UTC)
    fake.codes = {"vinculum": 1}
    runner.run()
    c = status_of(runner, sat_noon)
    assert c.state == "stale" and "vinculum" in c.detail and ".log" in c.detail


def test_status_accepts_a_manual_run_shortly_before_the_schedule(tmp_path):
    runner, _, clock, _ = make(tmp_path)
    clock.now = datetime(2026, 11, 7, 9, 45, tzinfo=UTC)     # 04:45 ET, before the 06:30 run
    runner.run()
    assert status_of(runner, datetime(2026, 11, 7, 17, 0, tzinfo=UTC)).state == "ok"


def test_status_says_running_while_the_lock_is_held(tmp_path):
    runner, fake, _, _ = make(tmp_path)
    seen = {}

    def peek(argv, out, timeout=None):
        seen.setdefault("c", status_of(runner, START + timedelta(hours=1)))
        return fake(argv, out)

    runner.execute = peek
    runner.run()
    assert seen["c"].state == "info" and seen["c"].detail.startswith("running now")


def test_partial_runs_do_not_count_as_the_nightly_run(tmp_path):
    runner, _, _, _ = make(tmp_path)
    runner.run(only=["vinculum"])
    assert status_of(runner, datetime(2026, 11, 6, 17, 0, tzinfo=UTC)).state == "info"


# ------------------------------------------------------------------ launchd
def test_plist(tmp_path, monkeypatch):
    monkeypatch.setattr(_services, "executable", lambda name: f"/venv/bin/{name}")
    cfg = tmp_path / "collective.toml"
    cfg.write_text("")
    plist = _services.build_plist(Settings(data_root=tmp_path / "uc", config_file=cfg),
                                  roots={"SUBSPACE_DATA_ROOT": "/data/massive"})
    assert plist["Label"] == "com.collective-alpha.unicomplex.nightly"
    assert plist["ProgramArguments"] == ["/usr/bin/caffeinate", "-i", "-s", "/venv/bin/collective", "run", "--quiet",
                                         "--scheduled"]
    env = plist["EnvironmentVariables"]
    assert env["SUBSPACE_DATA_ROOT"] == "/data/massive" and env["UNICOMPLEX_DATA_ROOT"].endswith("uc")
    assert env["COLLECTIVE_CONFIG"] == str(cfg.resolve())
    assert not any("KEY" in k or "SECRET" in k for k in env)
    starts = plist["StartCalendarInterval"]
    assert {d["Weekday"] for d in starts} == {2, 3, 4, 5, 6}
    assert sorted({(d["Hour"], d["Minute"]) for d in starts}) == [(6, 30), (8, 30), (10, 30), (12, 30), (14, 30),
                                                                   (18, 30)]
    assert len(starts) == 6 * 5
    none = _services.build_plist(Settings(data_root=tmp_path / "uc", catch_up_times=()), roots={})
    assert {(d["Hour"], d["Minute"]) for d in none["StartCalendarInterval"]} == {(6, 30)}


def test_data_roots_come_from_each_package(monkeypatch, tmp_path):
    monkeypatch.setenv("VINCULUM_DATA_ROOT", str(tmp_path / "v"))
    monkeypatch.setenv("NANOPROBE_DATA_ROOT", str(tmp_path / "n"))
    monkeypatch.delenv("BORG_QUEEN_DATA_ROOT", raising=False)
    roots = _services.data_roots()
    assert roots["VINCULUM_DATA_ROOT"] == str((tmp_path / "v").resolve())
    assert roots["NANOPROBE_DATA_ROOT"] == str((tmp_path / "n").resolve())
    assert "BORG_QUEEN_DATA_ROOT" not in roots
    assert {"SUBSPACE_DATA_ROOT", "EDGAR_DATA_ROOT", "FINRA_DATA_ROOT"} <= set(roots)


def test_install_refuses_next_to_the_old_schedules(tmp_path, monkeypatch):
    monkeypatch.setattr(_services, "AGENTS_DIR", tmp_path)
    calls = []
    monkeypatch.setattr(_services, "launchctl", lambda *a: calls.append(a))
    (tmp_path / "com.collective-alpha.cortical.sync.plist").write_text("")
    (tmp_path / "com.collective-alpha.subspace.stream.plist").write_text("")
    assert _services.old_installed() == ["edgar sync"]          # the stream is not one of them
    with pytest.raises(RuntimeError, match="--replace"):
        _services.install(Settings(data_root=tmp_path / "uc"))
    assert calls == [] and not _services.plist_path().exists()


def test_replace_removes_old_schedules_through_their_own_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(_services, "AGENTS_DIR", tmp_path)
    monkeypatch.setattr(_services, "executable", lambda name: f"/venv/bin/{name}")
    monkeypatch.setattr(_services, "data_roots", lambda: {})
    for label in ("subspace.sync", "vinculum.build", "subspace.stream"):
        (tmp_path / f"com.collective-alpha.{label}.plist").write_text("")
    ran = []

    def fake_run(argv, **kw):
        ran.append(argv)
        label = {"subspace": "subspace.sync", "vinculum": "vinculum.build"}[Path(argv[0]).name]
        (tmp_path / f"com.collective-alpha.{label}.plist").unlink()
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(_services.subprocess, "run", fake_run)
    monkeypatch.setattr(_services, "launchctl", lambda *a: subprocess.CompletedProcess(a, 0, "", ""))
    path, removed = _services.install(Settings(data_root=tmp_path / "uc"), replace=True)
    assert removed == ["massive sync", "vinculum build"]
    assert ran == [["/venv/bin/subspace", "service", "remove", "--only", "sync"],
                   ["/venv/bin/vinculum", "service", "remove"]]
    assert (tmp_path / "com.collective-alpha.subspace.stream.plist").exists()   # stream untouched
    assert path.exists() and json.dumps(_services.old_installed()) == "[]"



def test_service_install_cli_reports_the_job_as_status_does(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from unicomplex import cli

    monkeypatch.setattr(_services, "AGENTS_DIR", tmp_path)
    monkeypatch.setattr(_services, "executable", lambda name: f"/venv/bin/{name}")
    monkeypatch.setattr(_services, "data_roots", lambda: {})
    (tmp_path / "com.collective-alpha.vinculum.build.plist").write_text("")

    def fake_run(argv, **kw):
        (tmp_path / "com.collective-alpha.vinculum.build.plist").unlink()
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(_services.subprocess, "run", fake_run)
    printed = "\tstate = not running\n\tlast exit code = (never exited)\n"
    monkeypatch.setattr(_services, "launchctl", lambda *a: subprocess.CompletedProcess(a, 0, printed, ""))
    monkeypatch.setenv("UNICOMPLEX_DATA_ROOT", str(tmp_path / "uc"))
    r = CliRunner().invoke(cli.app, ["service", "install", "--replace"])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[0] == "installed the nightly job, after removing the old schedules: vinculum build"
    assert lines[1] == "" and lines[2].split() == ["job", _services.LABEL]
    assert "loaded         yes" in lines and "state          not running; has not run yet" in lines
    assert any(line.startswith("schedule       Tue-Sat at 06:30") for line in lines)
    assert lines[-1] == "old schedules  none"


# ------------------------------------------------------------------ CLI
def test_cli_run(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from unicomplex import cli

    monkeypatch.setenv("UNICOMPLEX_DATA_ROOT", str(tmp_path / "uc"))
    r = CliRunner().invoke(cli.app, ["run", "--dry-run"])
    assert r.exit_code == 0 and "subspace sync" in r.output and "queen build" in r.output
    assert not (tmp_path / "uc").exists()
    r = CliRunner().invoke(cli.app, ["run", "--only", "bogus"])
    assert r.exit_code == 2 and "unknown step" in r.output
    r = CliRunner().invoke(cli.app, ["runs"])
    assert r.exit_code == 0 and "no runs recorded yet" in r.output


def test_each_step_gets_its_time_limit_and_settings_override_it(tmp_path):
    runner, fake, _, _ = make(tmp_path, step_timeout_minutes={"edgar": 0, "queen": 5})
    runner.run()
    assert fake.timeouts["subspace"] == 240 * 60 and fake.timeouts["cortical"] is None
    assert fake.timeouts["queen"] == 5 * 60
    with pytest.raises(ValueError, match="unknown step"):
        Runner(Settings(data_root=tmp_path, step_timeout_minutes={"edgr": 10}))


def test_a_step_past_its_limit_fails_and_the_run_goes_on(tmp_path):
    runner, fake, _, _ = make(tmp_path)

    def slow_edgar(argv, out, timeout=None):
        if Path(argv[0]).name == "cortical":
            raise StepTimeout(timeout / 60, -15)
        return fake(argv, out, timeout)

    runner.execute = slow_edgar
    res = runner.run()
    edgar = res.steps[1]
    assert edgar.status == "timeout" and "240 min" in edgar.detail and edgar.attempts == 1
    assert [s.status for s in res.steps[2:]] == ["ok"] * 4
    assert res.status == "failed" and res.failed == ["edgar"] and res.exit_code == 1


def test_real_subprocess_timeout_stops_the_whole_process_group(tmp_path):
    """The step and the worker it spawned are both stopped (spawned build workers would
    otherwise keep running after the step was given up)."""
    pidfile = tmp_path / "child.pid"
    code = ("import subprocess, sys, time\n"
            f"c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(pidfile)!r}, 'w').write(str(c.pid))\n"
            "print('started', flush=True)\n"
            "time.sleep(60)\n")
    steps = [Step("slow", (sys.executable, "-c", code), timeout_minutes=0.02),   # 1.2 s
             Step("next", (sys.executable, "-c", "print('next ran')"))]
    runner = Runner(Settings(data_root=tmp_path), steps=steps, resolve=lambda n: n)
    res = runner.run()
    assert [s.status for s in res.steps] == ["timeout", "ok"]
    log = Path(res.log).read_text()
    assert "started" in log and "next ran" in log and "TIMEOUT" in log
    child = int(pidfile.read_text())
    import os
    import time
    for _ in range(50):                      # the child is reaped by init; give it a moment
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        os.kill(child, 9)
        raise AssertionError("the spawned worker outlived its step")


def test_status_flags_a_run_that_finished_after_ready_by(tmp_path):
    runner, fake, clock, _ = make(tmp_path)
    fake.seconds = 2 * 3600                                    # 6 steps x 2 h: 06:30 -> 18:30 ET
    runner.run()
    c = status_of(runner, datetime(2026, 11, 6, 23, 30, tzinfo=UTC))
    assert c.state == "stale" and "18:30" in c.detail and "09:00 ready-by" in c.detail


def test_status_accepts_a_late_manual_run_started_after_ready_by(tmp_path):
    runner, _, clock, _ = make(tmp_path, skip_if_ok_hours=12)
    clock.now = datetime(2026, 11, 6, 19, 0, tzinfo=UTC)      # 14:00 ET, by hand
    runner.run()
    assert status_of(runner, datetime(2026, 11, 6, 21, 0, tzinfo=UTC)).state == "ok"


def test_status_flags_a_run_still_going_past_ready_by(tmp_path):
    runner, fake, _, _ = make(tmp_path)
    seen = {}

    def peek(argv, out, timeout=None):
        seen.setdefault("early", status_of(runner, START + timedelta(hours=1)))
        seen.setdefault("late", status_of(runner, START + timedelta(hours=4)))  # 10:30 ET
        return fake(argv, out, timeout)

    runner.execute = peek
    runner.run()
    assert seen["early"].state == "info"
    assert seen["late"].state == "stale" and "still running past the 09:00" in seen["late"].detail


def test_after_run_notifies_only_when_something_needs_attention(tmp_path):
    from unicomplex._checks import Check
    from unicomplex._notify import after_run

    sent = []
    runner, fake, clock, _ = make(tmp_path)
    ok = runner.run()
    fresh = [Check("massive", "bars_day", "ok"), Check("unicomplex", "nightly_run", "ok")]
    assert after_run(ok, runner.settings, collect=lambda: fresh, send=lambda t, m: sent.append((t, m)), tz=ET) == []
    assert sent == []

    clock.now = datetime(2026, 11, 7, 11, 30, tzinfo=UTC)
    fake.codes, fake.seconds = {"cortical": 1}, 2 * 3600       # edgar fails and the run ends 18:30
    bad = runner.run()
    stale = [*fresh, Check("finra", "short_volume", "stale", detail="last 2026-11-05")]
    found = after_run(bad, runner.settings, collect=lambda: stale, send=lambda t, m: sent.append((t, m)), tz=ET)
    assert found == ["edgar failed: exit code 1", "finished 18:30, after the 09:00 ready-by time",
                     "finra short_volume stale: last 2026-11-05"]
    [(title, message)] = sent
    assert "3 problem(s)" in title and message.splitlines() == found

    partial = runner.run(only=["finra"], force=True)
    assert after_run(partial, runner.settings, collect=lambda: stale, send=lambda t, m: sent.append((t, m))) == []
    quiet = Settings(data_root=tmp_path, notify=False)
    assert after_run(bad, quiet, collect=lambda: stale, send=lambda t, m: sent.append((t, m)), tz=ET)
    assert len(sent) == 1


def test_ready_by_must_follow_the_run_time(tmp_path):
    from unicomplex import ConfigError, load_settings

    cfg = tmp_path / "collective.toml"
    cfg.write_text('[unicomplex]\nready_by = "06:00"\n')
    with pytest.raises(ConfigError, match="after the run time"):
        load_settings(cfg)
    cfg.write_text('[unicomplex]\nready_by = "10:15"\nnotify = false\n[unicomplex.step_timeout_minutes]\nedgar = 300\n')
    s = load_settings(cfg)
    assert s.ready_by == "10:15" and s.notify is False and s.step_timeout_minutes == {"edgar": 300.0}


# ------------------------------------------------------------------ scheduled runs and catch-ups
def at_et(hour, minute=0, day=6):
    """An instant on Friday 2026-11-06 (or `day`) at hour:minute ET."""
    return datetime(2026, 11, day, hour, minute, tzinfo=ET)


def names(fake):
    return [c[0] for c in fake.calls]


def test_scheduled_runs_the_full_run_first_then_nothing(tmp_path):
    runner, fake, clock, _ = make(tmp_path)
    res = runner.run(scheduled=True)
    assert res.status == "ok" and res.full and res.mode == "full" and len(fake.calls) == 6
    clock.now = at_et(8, 30)
    res = runner.run(scheduled=True)
    assert res.status == "skipped" and "nothing to do" in res.detail and len(fake.calls) == 6
    assert len(runner.history()) == 1                        # a no-op is not recorded


def test_a_catch_up_reruns_the_failed_step_and_everything_that_needs_it(tmp_path):
    runner, fake, clock, _ = make(tmp_path, codes={"cortical": 1})
    res = runner.run(scheduled=True)                         # edgar fails, vinculum builds on old facts
    assert res.status == "failed" and res.failed == ["edgar"]
    fake.calls.clear()
    fake.codes = {}
    clock.now = at_et(8, 30)
    res = runner.run(scheduled=True)
    assert res.mode == "catch-up" and not res.full and res.catch_up_of == runner.history()[0]["run_id"]
    assert names(fake) == ["cortical", "vinculum", "nanoprobe", "queen"]   # not massive or finra
    assert res.status == "ok" and res.exit_code == 0
    fake.calls.clear()
    clock.now = at_et(10, 30)
    assert runner.run(scheduled=True).status == "skipped" and fake.calls == []
    c = status_of(runner, at_et(12))
    assert c.state == "ok" and "caught up by" in c.detail and "edgar" in c.detail


def test_a_catch_up_whose_input_fails_again_does_not_rebuild(tmp_path):
    runner, fake, clock, _ = make(tmp_path, codes={"cortical": 1})
    runner.run(scheduled=True)
    fake.calls.clear()
    clock.now = at_et(8, 30)
    res = runner.run(scheduled=True)                         # edgar fails again
    assert names(fake) == ["cortical"]
    assert [(s.name, s.status) for s in res.steps] == [("edgar", "failed"), ("vinculum", "deferred"),
                                                      ("nanoprobe", "deferred"), ("queen", "deferred")]
    assert res.steps[1].detail == "waits for edgar" and res.status == "failed"
    c = status_of(runner, at_et(9, 30))
    assert c.state == "stale" and "after 1 catch-up(s) still to do: edgar, vinculum, nanoprobe, queen" in c.detail


def test_a_full_run_still_builds_after_a_failed_sync(tmp_path):
    runner, fake, _, _ = make(tmp_path, codes={"cortical": 1})
    runner.run(scheduled=True)
    assert names(fake) == ["subspace", "cortical", "sensor", "vinculum", "nanoprobe", "queen"]


def test_on_battery_a_scheduled_run_defers_the_rest(tmp_path):
    # Unplugged after massive: the 2026-11-17 run slept through edgar and finra for 14 hours.
    runner, fake, clock, _ = make(tmp_path, power=["ac", "battery"])
    res = runner.run(scheduled=True)
    assert names(fake) == ["subspace"]
    assert res.status == "deferred" and res.exit_code == 0
    assert {s.status for s in res.steps[1:]} == {"deferred"} and res.steps[1].detail == "on battery power"
    assert "plug the Mac in" in Path(res.log).read_text()
    c = status_of(runner, at_et(7))
    assert c.state == "stale" and "plug the Mac in" in c.detail
    clock.now = at_et(10, 30)                                # still on battery: deferred again, nothing run
    res = runner.run(scheduled=True)
    assert res.mode == "catch-up" and names(fake) == ["subspace"] and res.status == "deferred"
    runner.power = lambda: "ac"                              # plugged in by 12:30
    clock.now = at_et(12, 30)
    res = runner.run(scheduled=True)
    assert names(fake)[1:] == ["cortical", "sensor", "vinculum", "nanoprobe", "queen"] and res.status == "ok"
    assert status_of(runner, at_et(13)).state == "ok"


def test_a_run_by_hand_on_battery_only_warns(tmp_path):
    runner, fake, _, _ = make(tmp_path, power="battery")
    res = runner.run()
    assert res.status == "ok" and len(fake.calls) == 6
    assert "warning: on battery power" in Path(res.log).read_text()
    runner2, fake2, _, _ = make(tmp_path / "off", power="battery", require_ac=False)
    assert runner2.run(scheduled=True).status == "ok" and len(fake2.calls) == 6


def test_a_hand_run_counts_toward_the_catch_up(tmp_path):
    runner, fake, clock, _ = make(tmp_path, codes={"sensor": 1})
    runner.run(scheduled=True)
    fake.codes = {}
    clock.now = at_et(7, 30)
    runner.run(only=["finra"])                               # finra fixed by hand; vinculum still old
    assert runner.todo(clock.now)[:2] == ("catch-up", ["vinculum", "nanoprobe", "queen"])


def test_scheduled_on_a_new_day_starts_a_full_run(tmp_path):
    runner, fake, clock, _ = make(tmp_path, codes={"cortical": 1})
    runner.run(scheduled=True)                               # Friday: edgar failed
    clock.now = at_et(6, 30, day=7)                          # Saturday's scheduled start
    assert runner.todo(clock.now)[0] == "full"
    clock.now = at_et(6, 29, day=7)                          # a minute early: launchd's slack
    assert runner.todo(clock.now)[0] == "full"


def test_scheduled_refuses_step_choices_and_dry_runs_its_plan(tmp_path):
    runner, fake, clock, _ = make(tmp_path, codes={"sensor": 1})
    with pytest.raises(ValueError, match="--scheduled"):
        runner.run(only=["edgar"], scheduled=True)
    runner.run(scheduled=True)
    clock.now = at_et(8, 30)
    res = runner.run(scheduled=True, dry_run=True)
    assert res.mode == "catch-up" and [s.name for s in res.steps] == ["finra", "vinculum", "nanoprobe", "queen"]


def test_steps_may_only_need_earlier_steps(tmp_path):
    with pytest.raises(ValueError, match="earlier steps"):
        Runner(Settings(data_root=tmp_path), steps=(Step("a", ("x",), needs=("b",)), Step("b", ("y",))))


def test_catch_up_times_are_checked(tmp_path):
    from unicomplex import ConfigError, load_settings

    cfg = tmp_path / "collective.toml"
    cfg.write_text('[unicomplex]\ncatch_up_times = ["8:30", "13:00"]\nrequire_ac = false\n')
    s = load_settings(cfg)
    assert s.schedule_times() == ["06:30", "08:30", "13:00"] and s.require_ac is False
    for bad in ('["06:00"]', '["10:00", "09:00"]', '["25:00"]', '"08:30"'):
        cfg.write_text(f"[unicomplex]\ncatch_up_times = {bad}\n")
        with pytest.raises(ConfigError):
            load_settings(cfg)


def test_runs_table_groups_steps_by_outcome():
    from unicomplex._runner import render_runs

    def step(name, status, seconds=0.0, detail=""):
        return {"name": name, "status": status, "seconds": seconds, "detail": detail,
                "started": "2026-11-04T11:30:00+00:00" if seconds else None}

    rows = [
        {"run_id": "20261104-063000", "status": "deferred", "full": True, "mode": "full",
         "started": "2026-11-04T11:30:00+00:00", "finished": "2026-11-04T11:30:00+00:00",
         "steps": [step("massive", "deferred", detail="on battery power"),
                   step("edgar", "deferred", detail="on battery power")]},
        {"run_id": "20261104-083000", "status": "failed", "full": False, "mode": "catch-up",
         "catch_up_of": "20261104-063000",
         "started": "2026-11-04T13:30:00+00:00", "finished": "2026-11-04T14:35:00+00:00",
         "steps": [step("massive", "ok", 150), step("edgar", "failed", 40, "exit code 1"),
                   step("finra", "deferred", detail="on battery power"), step("vinculum", "ok", 3900)]},
    ]
    lines = render_runs(rows).splitlines()
    assert lines[0].split() == ["run", "status", "took", "kind", "steps"]
    assert lines[1].split()[:4] == ["20261104-063000", "deferred", "0s", "full"]
    assert lines[1].endswith("all deferred (on battery power)")
    assert "1h05m  catch-up of 20261104-063000" in lines[2]
    assert lines[2].endswith("massive 2m, vinculum 1h05m; failed (exit code 1): edgar 40s; "
                             "deferred (on battery power): finra")
    wrapped = render_runs(rows, width=110).splitlines()
    assert len(wrapped) > len(lines) and all(len(line) <= 110 for line in wrapped)


def test_dry_run_report_names_programs_once_and_flags_missing_ones(tmp_path):
    from unicomplex._runner import RunResult, StepResult, render_dry_run

    bin_ = tmp_path / ".venv" / "bin"
    res = RunResult("dry-run", steps=[
        StepResult("massive", [str(bin_ / "subspace"), "sync"], "skipped", detail="bars " * 30),
        StepResult("edgar", ["cortical", "sync"], "skipped", detail="cannot find `cortical`")])
    lines = render_dry_run(res, tmp_path / "uc", width=100).splitlines()
    assert lines[0] == "dry run (nothing was run): the full run, all 2 steps in order"
    assert lines[2].split() == ["step", "command", "what", "it", "does"]
    assert lines[3].startswith("massive  subspace sync  bars") and all(len(line) <= 100 for line in lines[:-2])
    assert any(line.startswith("edgar    cortical sync  cannot find `cortical`") for line in lines)
    assert lines[-2:] == [f"programs from {bin_}", f"log and history under {tmp_path / 'uc'}"]
    catch_up = RunResult("dry-run", full=False, mode="catch-up", catch_up_of="20261104-063000",
                         steps=res.steps[:1])
    assert render_dry_run(catch_up, tmp_path).startswith(
        "dry run (nothing was run): a catch-up of 20261104-063000, the steps it left failed or deferred")
    assert render_dry_run(RunResult("dry-run"), tmp_path).endswith(": nothing to do")


def test_service_status_reads_the_installed_plist_and_reports_in_words(tmp_path, monkeypatch):
    import plistlib

    monkeypatch.setattr(_services, "AGENTS_DIR", tmp_path)
    printed = "\tstate = not running\n\truns = 3\n\tlast exit code = 0\n\t\tstate = active\n"
    monkeypatch.setattr(_services, "launchctl", lambda *a: subprocess.CompletedProcess(a, 0, printed, ""))
    info = _services.status(Settings(data_root=tmp_path / "uc"))
    assert info["installed"] is False and "matches_settings" not in info
    text = _services.render_status(info)
    assert "installed      no (`collective service install` installs it)" in text
    assert not any(line.startswith("schedule ") for line in text.splitlines())

    plist = _services.build_plist(Settings(data_root=tmp_path / "uc", catch_up_times=("08:30",)),
                                  roots={})
    _services.plist_path().write_bytes(plistlib.dumps(plist))
    (tmp_path / "com.collective-alpha.cortical.sync.plist").write_bytes(b"")
    info = _services.status(Settings(data_root=tmp_path / "uc", catch_up_times=("08:30",)))
    assert info["state"] == "not running" and info["last_exit_code"] == "0"
    assert info["weekdays"] == [2, 3, 4, 5, 6] and info["times"] == ["06:30", "08:30"]
    assert info["matches_settings"] is True and info["old_schedules"] == ["edgar sync"]
    lines = _services.render_status(info).splitlines()
    assert "state          not running; last exit code 0" in lines
    assert "schedule       Tue-Sat at 06:30, 08:30" in lines
    assert lines[-1].startswith("old schedules  edgar sync (`collective service install --replace`")

    info = _services.status(Settings(data_root=tmp_path / "uc", catch_up_times=("09:00",)))
    assert info["matches_settings"] is False
    assert "collective.toml now says otherwise" in _services.render_status(info)


def test_step_output_that_is_not_utf8_or_cannot_be_written_never_stalls_the_step():
    from unicomplex._runner import _subprocess

    lines = []
    code = "import sys; sys.stdout.buffer.write(b'a\\xff\\n' + b'x' * 99 + b'\\n' * 1); sys.stdout.buffer.write(b'y\\n' * 200_000)"
    assert _subprocess([sys.executable, "-c", code], lines.append, 60) == 0
    assert lines[0] == "a\ufffd" and len(lines) == 200_002

    def full(line):
        raise OSError("no space left on device")

    assert _subprocess([sys.executable, "-c", code], full, 60) == 0
