"""tools/reset.sh and tools/bootstrap.sh: syntax, option handling and dry runs against stores in
a temporary folder. Dry runs change nothing (no jobs, no stores, no downloads), so this runs
offline on macOS and on the Linux CI runner alike."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
RESET = ROOT / "tools" / "reset.sh"
BOOTSTRAP = ROOT / "tools" / "bootstrap.sh"
UNITS = sorted((ROOT / "tools" / "systemd").iterdir())
BASH = shutil.which("bash")
VARS = {"massive": "SUBSPACE_DATA_ROOT", "edgar": "EDGAR_DATA_ROOT", "finra": "FINRA_DATA_ROOT",
        "vinculum": "VINCULUM_DATA_ROOT", "nanoprobe": "NANOPROBE_DATA_ROOT", "queen": "BORG_QUEEN_DATA_ROOT",
        "conduit": "TRANSWARP_DATA_ROOT", "unicomplex": "UNICOMPLEX_DATA_ROOT", "adaptation": "ADAPTATION_DATA_ROOT"}

pytestmark = pytest.mark.skipif(not BASH or not shutil.which("uv"), reason="needs bash and uv")


def run(script: Path, *args: str, tmp: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, **{var: str(tmp / name) for name, var in VARS.items()}}
    return subprocess.run([BASH, str(script), *args], env=env, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=120)


@pytest.mark.parametrize("script", [RESET, BOOTSTRAP, ROOT / "tools" / "nightly_sync.sh"])
def test_syntax(script):
    assert subprocess.run([BASH, "-n", str(script)]).returncode == 0
    assert os.access(script, os.X_OK)


def test_reset_dry_run_lists_the_stores_and_deletes_nothing(tmp_path):
    (tmp_path / "massive" / "bars").mkdir(parents=True)
    (tmp_path / "massive" / "bars" / "x.parquet").write_bytes(b"0" * 4096)
    (tmp_path / "conduit").mkdir()
    res = run(RESET, "--dry-run", tmp=tmp_path)
    assert res.returncode == 0, res.stderr
    out = res.stdout
    assert re.search(r"massive .*" + re.escape(str((tmp_path / "massive").resolve())), out)
    assert "(absent)" in out and "kept: trading journal" in out
    assert "Dry run: nothing was stopped or deleted." in out
    assert (tmp_path / "massive" / "bars" / "x.parquet").exists() and (tmp_path / "conduit").exists()


def test_reset_calls_an_absent_journal_absent(tmp_path):
    res = run(RESET, "--dry-run", tmp=tmp_path)
    assert res.returncode == 0, res.stderr
    line = next(x for x in res.stdout.splitlines() if x.strip().startswith("conduit"))
    assert "(absent)" in line and "kept" not in line


def test_reset_deletes_the_stores_and_the_folder_left_with_only_finder_litter(tmp_path, monkeypatch):
    # --yes without --dry-run also removes scheduled jobs. On macOS those are the plists under
    # $HOME, which is isolated here; on Linux the user's systemd units and crontab are not.
    if sys.platform != "darwin" and (shutil.which("systemctl") or shutil.which("crontab")):
        if not os.environ.get("CI"):
            pytest.skip("would touch this machine's systemd units or crontab")
    # reset.sh looks for this checkout's collective processes machine-wide (HOME isolation does
    # not hide them), so a running stream or nightly run makes it refuse without --force.
    tools = "subspace|cortical|sensor|vinculum|nanoprobe|queen|conduit|adapt|collective"
    ps = subprocess.run(["ps", "-eo", "args="], capture_output=True, text=True).stdout
    live = [x for x in ps.splitlines() if re.search(rf"{re.escape(str(ROOT))}/\.venv/bin/({tools})( |$)", x)]
    if live:
        pytest.skip(f"collective processes are running on this machine: {live[0][:80]}")
    home = tmp_path / "home"
    data = home / "market_data"
    (data / "massive" / "bars").mkdir(parents=True)
    (data / "conduit").mkdir()
    (data / "adaptation").mkdir()
    (data / ".DS_Store").write_bytes(b"x")
    monkeypatch.setenv("HOME", str(home))
    res = run(RESET, "--yes", tmp=data)
    assert res.returncode == 0, res.stderr
    assert not (data / "massive").exists() and (data / "conduit").exists()   # the journal stays
    assert (data / "adaptation").exists()                                    # and the cost archive
    res = run(RESET, "--yes", "--include-journal", "--include-archive", tmp=data)
    assert res.returncode == 0, res.stderr
    assert not data.exists()                                                 # .DS_Store did not keep it


@pytest.mark.parametrize("kept", ["conduit", "adaptation"])
@pytest.mark.parametrize("via", ["parent", "symlink", "same"])
def test_reset_refuses_a_store_that_holds_a_kept_one(tmp_path, kept, via):
    """`rm -rf` of the outer root would take the journal or the archive with it."""
    outer = tmp_path / "outer"
    inner = outer / "deep" / "kept"
    inner.mkdir(parents=True)
    (inner / "orders.parquet").write_bytes(b"x")
    root = {"parent": outer, "symlink": tmp_path / "link", "same": inner}[via]
    if via == "symlink":
        root.symlink_to(outer)
    stores = tmp_path / "stores"
    env = {**{var: str(stores / name) for name, var in VARS.items()}, VARS["massive"]: str(root), VARS[kept]: str(inner)}
    res = subprocess.run([BASH, str(RESET), "--dry-run"], env={**os.environ, **env}, capture_output=True, text=True,
                         stdin=subprocess.DEVNULL, timeout=120)
    assert res.returncode == 1 and "refusing to delete massive" in res.stderr and kept in res.stderr
    flag = {"conduit": "--include-journal", "adaptation": "--include-archive"}[kept]
    res = subprocess.run([BASH, str(RESET), "--dry-run", flag], env={**os.environ, **env}, capture_output=True,
                         text=True, stdin=subprocess.DEVNULL, timeout=120)
    assert res.returncode == 0, res.stderr                                   # asked for: both go
    assert (inner / "orders.parquet").exists()


def test_reset_with_nothing_there_says_clean(tmp_path):
    res = run(RESET, "--dry-run", "--include-journal", tmp=tmp_path)
    assert res.returncode == 0, res.stderr
    assert "already clean" in res.stdout


def test_reset_rejects_unknown_options(tmp_path):
    assert run(RESET, "--everything", tmp=tmp_path).returncode == 2


def test_bootstrap_dry_run_shows_every_step_in_order(tmp_path):
    res = run(BOOTSTRAP, "--dry-run", tmp=tmp_path)
    assert res.returncode == 0, res.stderr
    out = res.stdout
    order = ["subspace init", "cortical init", "subspace backfill initial", "subspace identity build",
             "cortical backfill", "cortical profiles", "sensor backfill short-interest",
             "sensor backfill short-volume", "vinculum build", "vinculum check", "nanoprobe build",
             "queen build", "collective status"]
    positions = [out.index(cmd) for cmd in order]
    assert positions == sorted(positions)
    assert not any((tmp_path / name).exists() for name in VARS)      # a dry run creates no store


def test_bootstrap_from_and_options(tmp_path):
    res = run(BOOTSTRAP, "--dry-run", "--from", "vinculum", "--no-minute", "--no-services", tmp=tmp_path)
    assert res.returncode == 0, res.stderr
    steps = re.search(r"steps: (.*?)\s{3}", res.stdout).group(1).split()
    assert steps == ["setup", "vinculum", "queen", "status"]      # no nanoprobe without minute bars
    res = run(BOOTSTRAP, "--dry-run", "--only", "massive", "--since", "2015-01-01", "--no-minute", tmp=tmp_path)
    assert "subspace backfill initial --since 2015-01-01 --no-minute" in res.stdout
    assert "cortical backfill" not in res.stdout


def fetch_harness(tmp_path: Path, fails: int, dry: int = 0) -> tuple[subprocess.CompletedProcess, int]:
    """Run bootstrap.sh's `fetch` function alone against a fake tool that fails `fails` times."""
    tool = tmp_path / "bin" / "subspace"
    tool.parent.mkdir()
    tool.write_text(f'#!/bin/sh\necho "$*" >> "{tmp_path}/calls"\n'
                    f'[ "$(wc -l < "{tmp_path}/calls")" -gt {fails} ] || exit 1\n')
    tool.chmod(0o755)
    text = BOOTSTRAP.read_text()
    function = text[text.index("fetch() {"):]
    function = function[:function.index("\n}\n") + 3]
    script = ('say() { printf "%s\\n" "$*"; }; warn() { printf "warning: %s\\n" "$*" >&2; }\n'
              f'BIN="{tool.parent}" DRY={dry} TRIES=3 RETRY_WAIT=0 CURRENT=massive\n{function}\n'
              'fetch subspace backfill initial --no-minute\necho next-command\n')
    res = subprocess.run([BASH, "-c", script], capture_output=True, text=True, timeout=60)
    calls = (tmp_path / "calls").read_text().splitlines() if (tmp_path / "calls").exists() else []
    assert all(c == "backfill initial --no-minute" for c in calls)
    return res, len(calls)


def test_bootstrap_runs_a_download_with_failed_items_again(tmp_path):
    """One failed day out of thousands used to stop the bootstrap in the middle of the night."""
    res, calls = fetch_harness(tmp_path, fails=2)
    assert res.returncode == 0 and calls == 3 and "next-command" in res.stdout
    assert res.stderr.count("running it again") == 2


def test_bootstrap_gives_up_on_a_download_that_keeps_failing(tmp_path):
    res, calls = fetch_harness(tmp_path, fails=99)
    assert res.returncode == 1 and calls == 3 and "next-command" not in res.stdout
    assert "failed 3 times" in res.stderr and "tools/bootstrap.sh --from massive" in res.stderr


def test_bootstrap_dry_run_runs_no_download(tmp_path):
    res, calls = fetch_harness(tmp_path, fails=0, dry=1)
    assert res.returncode == 0 and calls == 0 and "subspace backfill initial --no-minute" in res.stdout


def test_bootstrap_rejects_unknown_steps(tmp_path):
    res = run(BOOTSTRAP, "--dry-run", "--from", "borg", tmp=tmp_path)
    assert res.returncode == 1 and "unknown step" in res.stderr


def test_systemd_units_use_only_the_known_placeholders():
    assert [u.name for u in UNITS] == ["collective-stream.service", "collective-sync.service",
                                       "collective-sync.timer"]
    for unit in UNITS:
        assert set(re.findall(r"@[A-Z_]+@", unit.read_text())) <= {"@REPO@", "@RUN_TIME@", "@SCHEDULE@"}, unit


def test_the_timer_gets_one_start_per_scheduled_time():
    """bootstrap.sh's render_unit, on its own: the run time and each catch-up time (decision 0018)."""
    script = (f"eval \"$(sed -n '/^render_unit()/,/^}}/p' '{BOOTSTRAP}')\"; "
              f"REPO='{ROOT}' RUN_TIME=06:30 SCHEDULE='06:30 08:30 18:30'; "
              "render_unit collective-sync.timer; render_unit collective-sync.service")
    res = subprocess.run([BASH, "-c", script], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert re.findall(r"^OnCalendar=.*$", res.stdout, re.M) == [
        "OnCalendar=Tue..Sat *-*-* 06:30:00", "OnCalendar=Tue..Sat *-*-* 08:30:00",
        "OnCalendar=Tue..Sat *-*-* 18:30:00"]
    assert f"ExecStart={ROOT}/tools/nightly_sync.sh --scheduled" in res.stdout and "@" not in res.stdout
