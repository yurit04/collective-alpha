"""macOS launchd jobs: `launchctl` itself, and what the `service status` commands say about a job."""

from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path
from typing import Any
from xml.parsers.expat import ExpatError

from ._cli import fail

WEEKDAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")   # launchd: 0 and 7 are Sunday
NEVER_EXITED = "(never exited)"                                      # launchd's words


def launchctl(*args: str) -> subprocess.CompletedProcess:
    """`launchctl` with its output captured. Where there is no launchd (Linux) it ends the command
    with a short error: `install` calls it before it writes a plist."""
    try:
        return subprocess.run(["launchctl", *args], capture_output=True, text=True)
    except FileNotFoundError:
        fail("no launchd here: `service` commands are for macOS. On Linux `tools/bootstrap.sh --only services` "
             "installs the systemd units; `systemctl --user list-units 'collective-*'` shows them")


def job_state(printed: str) -> dict[str, str]:
    """`state`, `pid` and `last_exit_code` from `launchctl print` output (the first match is the
    job itself; nested blocks such as endpoints repeat `state =`)."""
    info: dict[str, str] = {}
    for line in printed.splitlines():
        line = line.strip()
        if line.startswith(("state =", "pid =", "last exit code =")):
            key, _, value = line.partition(" = ")
            info.setdefault(key.replace(" ", "_"), value)
    return info


def job_schedule(plist_path: Path | str) -> dict[str, Any]:
    """What a job's plist says about when it runs: `weekdays` and `times` (StartCalendarInterval),
    `at_login` (RunAtLoad), `restart` ("after a failure" or "always", from KeepAlive) and `log`.
    {} when the file cannot be read."""
    try:
        plist = plistlib.loads(Path(plist_path).read_bytes())
    except (OSError, plistlib.InvalidFileException, ExpatError):
        return {}
    starts = plist.get("StartCalendarInterval", [])
    starts = [starts] if isinstance(starts, dict) else starts
    info: dict[str, Any] = {}
    if starts:
        info["weekdays"] = sorted({s["Weekday"] for s in starts if "Weekday" in s})
        info["times"] = sorted({f"{s.get('Hour', 0):02d}:{s.get('Minute', 0):02d}" for s in starts})
    if plist.get("RunAtLoad"):
        info["at_login"] = True
    keep = plist.get("KeepAlive")
    if keep:
        info["restart"] = "after a failure" if isinstance(keep, dict) and keep.get("SuccessfulExit") is False \
            else "always"
    info["log"] = plist.get("StandardOutPath")
    return info


def _days(weekdays: list[int]) -> str:
    """[2, 3, 4, 5, 6] -> Tue-Sat; anything not a run of days is listed."""
    if not weekdays:
        return "every day"
    if len(weekdays) > 2 and weekdays == list(range(weekdays[0], weekdays[-1] + 1)):
        return f"{WEEKDAYS[weekdays[0]]}-{WEEKDAYS[weekdays[-1]]}"
    return ", ".join(WEEKDAYS[d] for d in weekdays)


def _schedule(info: dict[str, Any]) -> str:
    parts = []
    if info.get("times"):
        parts.append(f"{_days(info.get('weekdays', []))} at {', '.join(info['times'])}")
    if info.get("at_login"):
        parts.append("at login")
    if info.get("restart"):
        parts.append(f"restarted {info['restart']}")
    return ", ".join(parts) or "-"


def _state(info: dict[str, Any]) -> str:
    state = info.get("state", "unknown")
    if info.get("pid"):
        state += f", pid {info['pid']}"
    code = info.get("last_exit_code")
    if code == NEVER_EXITED:
        if info.get("state") != "running":     # loaded and not run since; a running job is its first run
            state += "; has not run yet"
    elif code not in (None, ""):
        state += f"; last exit code {code}"
    return state


def job_rows(label: str, info: dict[str, Any], missing: str) -> list[tuple[str, str]]:
    """A job's status as (label, text) rows for `table`: job, installed, loaded, state, schedule
    and log. `info` holds `installed`, `loaded` and `plist`, plus what `job_state` and
    `job_schedule` give; `missing` says what to do when it is not installed."""
    if not info.get("installed"):
        return [("job", label), ("installed", f"no ({missing})")]
    plist = info.get("plist", "")
    return [("job", label),
            ("installed", f"yes, {plist}"),
            ("loaded", "yes" if info.get("loaded") else
             f"no (launchd does not know it: `launchctl bootstrap gui/{os.getuid()} {plist}`)"),
            ("state", _state(info) if info.get("loaded") else "-"),
            ("schedule", _schedule(info)),
            ("log", info.get("log") or "-")]
