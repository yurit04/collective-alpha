"""macOS launchd job for the nightly run (Tue-Sat, `collective run --quiet --scheduled`, at the
run time and at each catch-up time; decision 0018).

It replaces the four per-package schedules (Massive sync, EDGAR sync, FINRA sync, vinculum
build), which started at fixed times and could overlap. Installing refuses while any of them
is installed; `replace=True` removes them first through each package's own `service remove`
command. The Massive stream service is never touched.

The run is wrapped in `caffeinate -i -s`: a Mac asleep at the scheduled time starts the job
at its next Power Nap wake, and without the assertion it would sleep again ~45 s later and run
the steps in bursts, 15 minutes apart (on 2026-11-06 three minutes of sync took 70). The
assertion lasts only as long as the run; `-s` holds only on AC power. With the lid closed and
no external display macOS may still sleep; `pmset -g log` shows whether it did. On battery the
scheduled run defers its steps and a later start (a catch-up time) picks them up.

The plist carries each package's data root, resolved now through that package's public
settings, so the run sees the same stores the CLIs do. Credentials are not written into it:
the packages read their env files as usual.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path
from typing import Any

from ocular_implant import table

from ._config import ENV_ROOT, Settings
from ._runner import executable

LABEL = "com.collective-alpha.unicomplex.nightly"
AGENTS_DIR = Path("~/Library/LaunchAgents").expanduser()
PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
CAFFEINATE = ("/usr/bin/caffeinate", "-i", "-s")   # no idle or system sleep until the run exits

# The schedules this one replaces, and how each package removes its own.
OLD_SERVICES: dict[str, tuple[str, tuple[str, ...]]] = {
    "massive sync": ("com.collective-alpha.subspace.sync", ("subspace", "service", "remove", "--only", "sync")),
    "edgar sync": ("com.collective-alpha.cortical.sync", ("cortical", "service", "remove")),
    "finra sync": ("com.collective-alpha.sensor.sync", ("sensor", "service", "remove")),
    "vinculum build": ("com.collective-alpha.vinculum.build", ("vinculum", "service", "remove")),
}


def plist_path(agents_dir: Path | None = None) -> Path:
    return (agents_dir or AGENTS_DIR) / f"{LABEL}.plist"


def old_installed(agents_dir: Path | None = None) -> list[str]:
    """The per-package schedules still installed (by their plist files)."""
    d = agents_dir or AGENTS_DIR
    return [name for name, (label, _) in OLD_SERVICES.items() if (d / f"{label}.plist").exists()]


def data_roots() -> dict[str, str]:
    """Each package's data-root variable and the root it resolves to right now."""
    import borg_queen
    import edgar_cortical_node
    import finra_sensor_array
    import massive_subspace_stream
    import nanoprobe_array
    import vinculum

    env = {
        "SUBSPACE_DATA_ROOT": massive_subspace_stream.load_settings().data_root,
        "EDGAR_DATA_ROOT": edgar_cortical_node.load_settings().data_root,
        "FINRA_DATA_ROOT": finra_sensor_array.load_settings().data_root,
        "VINCULUM_DATA_ROOT": vinculum.load_settings().data_root,
    }
    for var in (nanoprobe_array.ENV_ROOT, borg_queen.ENV_ROOT):  # no settings file: env or default
        if os.environ.get(var):
            env[var] = os.environ[var]
    return {k: str(Path(v).expanduser().resolve()) for k, v in env.items()}


def build_plist(settings: Settings, roots: dict[str, str] | None = None) -> dict[str, Any]:
    collective = executable("collective")
    if not collective:
        raise RuntimeError("cannot find the `collective` executable; run `uv sync --all-packages` first")
    root = Path(settings.data_root).expanduser().resolve()
    env = {"PATH": PATH, **(data_roots() if roots is None else roots), ENV_ROOT: str(root)}
    if settings.config_file:
        env["COLLECTIVE_CONFIG"] = str(Path(settings.config_file).resolve())
    log = str(root / "_logs" / "nightly.launchd.log")
    return {
        "Label": LABEL,
        "ProgramArguments": [*CAFFEINATE, collective, "run", "--quiet", "--scheduled"],
        "EnvironmentVariables": env,
        "WorkingDirectory": str(root),
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "ProcessType": "Background",
        # launchd weekdays: 2 = Tuesday ... 6 = Saturday. Starts missed while asleep run once at wake.
        "StartCalendarInterval": [{"Weekday": wd, "Hour": int(t[:2]), "Minute": int(t[3:])}
                                  for t in settings.schedule_times() for wd in range(2, 7)],
    }


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def remove_old(agents_dir: Path | None = None) -> list[str]:
    """Remove the per-package schedules through each package's CLI; returns what was removed."""
    removed = []
    for name in old_installed(agents_dir):
        label, command = OLD_SERVICES[name]
        exe = executable(command[0])
        if not exe:
            raise RuntimeError(f"cannot find `{command[0]}` to remove {label}")
        result = subprocess.run([exe, *command[1:]], capture_output=True, text=True)
        if result.returncode != 0 or ((agents_dir or AGENTS_DIR) / f"{label}.plist").exists():
            raise RuntimeError(f"`{' '.join(command)}` did not remove {label}: "
                               f"{result.stderr.strip() or result.stdout.strip()}")
        removed.append(name)
    return removed


def install(settings: Settings, replace: bool = False) -> tuple[Path, list[str]]:
    """Install (or reinstall) the nightly job; returns its plist and the old schedules removed."""
    old = old_installed()
    if old and not replace:
        raise RuntimeError(
            f"the per-package schedules are still installed ({', '.join(old)}); they would run next to "
            "this one. Use `collective service install --replace` to remove them first "
            "(the Massive stream service stays).")
    plist = build_plist(settings)
    removed = remove_old() if old else []
    root = Path(plist["WorkingDirectory"])
    (root / "_logs").mkdir(parents=True, exist_ok=True)
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    if path.exists():
        _launchctl("bootout", f"{domain}/{LABEL}")
    path.write_bytes(plistlib.dumps(plist))
    result = _launchctl("bootstrap", domain, str(path))
    if result.returncode != 0:
        raise RuntimeError(f"launchctl bootstrap failed: {result.stderr.strip() or result.stdout.strip()}")
    return path, removed


def remove() -> bool:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    if plist_path().exists():
        plist_path().unlink()
        return True
    return False


WEEKDAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")   # launchd: 0 and 7 are Sunday


def status(settings: Settings | None = None) -> dict[str, Any]:
    """The job as launchd and its plist have it: installed, loaded, state (pid while running),
    last exit code, the schedule (weekdays, times), the log, and the old per-package schedules
    still installed. With `settings`, `matches_settings` says whether the installed schedule is
    still the configured one (False: `collective service install` applies the change)."""
    result = _launchctl("print", f"gui/{os.getuid()}/{LABEL}")
    path = plist_path()
    info: dict[str, Any] = {"installed": path.exists(), "loaded": result.returncode == 0, "plist": str(path)}
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith(("state =", "pid =", "last exit code =")):
            key, _, value = line.partition(" = ")
            info.setdefault(key.replace(" ", "_"), value)
    if info["installed"]:
        try:
            plist = plistlib.loads(path.read_bytes())
        except (OSError, plistlib.InvalidFileException):
            plist = {}
        starts = plist.get("StartCalendarInterval", [])
        info["weekdays"] = sorted({s["Weekday"] for s in starts if "Weekday" in s})
        info["times"] = sorted({f"{s.get('Hour', 0):02d}:{s.get('Minute', 0):02d}" for s in starts})
        info["log"] = plist.get("StandardOutPath")
        if settings is not None:
            info["matches_settings"] = info["times"] == sorted(settings.schedule_times())
    info["old_schedules"] = old_installed()
    return info


def _days(weekdays: list[int]) -> str:
    """[2, 3, 4, 5, 6] -> Tue-Sat; anything not a run of days is listed."""
    if not weekdays:
        return "every day"
    if len(weekdays) > 2 and weekdays == list(range(weekdays[0], weekdays[-1] + 1)):
        return f"{WEEKDAYS[weekdays[0]]}-{WEEKDAYS[weekdays[-1]]}"
    return ", ".join(WEEKDAYS[d] for d in weekdays)


def render_status(info: dict[str, Any], width: int | None = None) -> str:
    """`status()` as labelled lines, with what to do when something is off."""
    if not info["installed"]:
        rows = [("job", LABEL), ("installed", "no (`collective service install` installs it)")]
    else:
        state = info.get("state", "unknown")
        if info.get("pid"):
            state += f", pid {info['pid']}"
        code = info.get("last_exit_code")
        if code == "(never exited)":           # launchd's words for a job loaded but not run since
            state += "; has not run yet"
        elif code not in (None, ""):
            state += f"; last exit code {code}"
        schedule = f"{_days(info.get('weekdays', []))} at {', '.join(info.get('times', [])) or '-'}"
        if info.get("matches_settings") is False:
            schedule += " (collective.toml now says otherwise: `collective service install` applies it)"
        rows = [("job", LABEL),
                ("installed", f"yes, {info['plist']}"),
                ("loaded", "yes" if info["loaded"] else
                 f"no (launchd does not know it: `launchctl bootstrap gui/{os.getuid()} {info['plist']}`)"),
                ("state", state if info["loaded"] else "-"),
                ("schedule", schedule),
                ("log", info.get("log") or "-")]
    old = info.get("old_schedules") or []
    rows.append(("old schedules", ", ".join(old) + " (`collective service install --replace` removes them)"
                 if old else "none"))
    return "\n".join(table(rows, width))
