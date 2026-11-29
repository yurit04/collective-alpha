"""macOS launchd job for the nightly vinculum build (Tue-Sat, after the Massive and EDGAR syncs)."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from ocular_implant import job_schedule, job_state

from ._config import Settings
from ._layout import Layout

LABEL = "com.collective-alpha.vinculum.build"
AGENTS_DIR = Path("~/Library/LaunchAgents").expanduser()


def vinculum_executable() -> str:
    candidate = Path(sys.executable).parent / "vinculum"
    if candidate.exists():
        return str(candidate)
    found = shutil.which("vinculum")
    if not found:
        raise RuntimeError("cannot find the `vinculum` executable; run `uv sync --all-packages` first")
    return found


def plist_path() -> Path:
    return AGENTS_DIR / f"{LABEL}.plist"


def build_plist(settings: Settings) -> dict:
    layout = Layout(settings.data_root)
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "VINCULUM_DATA_ROOT": str(layout.root)}
    if settings.config_file:
        env["COLLECTIVE_CONFIG"] = str(Path(settings.config_file).resolve())
    return {
        "Label": LABEL,
        "ProgramArguments": [vinculum_executable(), "build"],
        "EnvironmentVariables": env,
        "WorkingDirectory": str(layout.root),
        "StandardOutPath": str(layout.logs_dir / "build.launchd.log"),
        "StandardErrorPath": str(layout.logs_dir / "build.launchd.log"),
        "ProcessType": "Background",
        "StartCalendarInterval": [{"Weekday": wd, "Hour": settings.build_hour, "Minute": settings.build_minute}
                                  for wd in range(2, 7)],
    }


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install(settings: Settings) -> Path:
    Layout(settings.data_root).ensure()
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    if path.exists():
        _launchctl("bootout", f"{domain}/{LABEL}")
    path.write_bytes(plistlib.dumps(build_plist(settings)))
    result = _launchctl("bootstrap", domain, str(path))
    if result.returncode != 0:
        raise RuntimeError(f"launchctl bootstrap failed: {result.stderr.strip() or result.stdout.strip()}")
    return path


def remove() -> bool:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    if plist_path().exists():
        plist_path().unlink()
        return True
    return False


def status() -> dict:
    """installed, loaded, plist; state, pid, last_exit_code (launchd); weekdays, times, log (the plist)."""
    result = _launchctl("print", f"gui/{os.getuid()}/{LABEL}")
    path = plist_path()
    info = {"installed": path.exists(), "loaded": result.returncode == 0, "plist": str(path),
            **job_state(result.stdout)}
    if info["installed"]:
        info.update(job_schedule(path))
    return info
