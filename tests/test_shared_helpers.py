"""Small helpers are copied into each core package (so packages stay independent) and must
behave the same everywhere. Every `_day` in core/*/src is found and checked here, new copies
included."""

from __future__ import annotations

import ast
import importlib
import os
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES = [
    (None, None),
    (date(2024, 1, 2), date(2024, 1, 2)),
    (datetime(2024, 1, 2, 15, 30), date(2024, 1, 2)),
    (pd.Timestamp("2024-01-02 15:30"), date(2024, 1, 2)),
    ("2024-01-02", date(2024, 1, 2)),
    ("2024-01-02T15:30:00", date(2024, 1, 2)),
]


def _copies(name: str) -> list[str]:
    """module paths (pkg.mod) of every top-level function `name` in core/*/src."""
    found = []
    for src in sorted(ROOT.glob("core/*/src")):
        for f in sorted(src.rglob("*.py")):
            tree = ast.parse(f.read_text())
            if any(isinstance(n, ast.FunctionDef) and n.name == name for n in tree.body):
                found.append(".".join(f.relative_to(src).with_suffix("").parts))
    return found


DAY = _copies("_day")


def test_day_copies_found():
    assert len(DAY) >= 10, DAY


@pytest.mark.parametrize("module", [*DAY, "massive_subspace_stream._dates:to_date"])
def test_day_copies_agree(module):
    mod, _, fn = module.partition(":")
    f = getattr(importlib.import_module(mod), fn or "_day")
    for given, want in CASES:
        got = f(given)
        assert got == want and type(got) is type(want), (module, given, got)


def test_ticker_list_copies_agree():
    """finra-sensor-array has its own copy of massive-subspace-stream's ticker rule."""
    from finra_sensor_array._store import ticker_list as finra
    from massive_subspace_stream import ticker_list as massive

    for given in (None, "", [], "aapl, MSFT", ["TpC", " brk.b ", "BBG000BB07P9:ABXw", ""], ("ABRpD",)):
        assert finra(given) == massive(given), given


def test_no_store_upper_cases_tickers_by_itself():
    """Reads take tickers through ticker_list: a bare .upper() turns TpC into another company."""
    own = []
    for f in sorted(ROOT.glob("core/*/src/*/_store.py")) + sorted(ROOT.glob("core/*/src/*/_probe.py")):
        for i, line in enumerate(f.read_text().splitlines(), 1):
            if ".upper()" in line and "n.upper() if n == n.lower() else n" not in line:
                own.append(f"{f.relative_to(ROOT)}:{i}")
    assert own == []


def test_clis_log_through_ocular_implant():
    """Every CLI sets up its logging with ocular_implant.setup_logging (short terminal lines,
    full log files); none builds its own handlers or formats (decision 0019)."""
    own = []
    for f in sorted(ROOT.glob("core/*/src/*/cli.py")):
        text = f.read_text()
        if any(h in text for h in ("logging.StreamHandler", "logging.FileHandler", "logging.Formatter")):
            own.append(str(f.relative_to(ROOT)))
        elif "setup_logging(" not in text and "logging" in text:
            own.append(f"{f.relative_to(ROOT)} (no setup_logging)")
    assert not own, own


DATE_PARAMS = {"start", "end", "day", "on", "since", "test_start"}


def test_cli_dates_and_errors_go_through_ocular_implant():
    """Every date option or argument of a command is checked by ocular_implant.day_option (a
    usage error, not a traceback), and no CLI keeps its own `_fail` (decision 0019)."""
    found, bad = 0, []
    for f in sorted(ROOT.glob("core/*/src/*/cli.py")):
        tree = ast.parse(f.read_text())
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            if fn.name == "_fail":
                bad.append(f"{f.relative_to(ROOT)}: def _fail (use ocular_implant.fail)")
            if not any("command" in ast.unparse(d) for d in fn.decorator_list):
                continue
            for arg in fn.args.args + fn.args.kwonlyargs:
                if arg.arg in DATE_PARAMS:
                    found += 1
                    if "day_option" not in ast.unparse(arg.annotation or ast.Constant(None)):
                        bad.append(f"{f.relative_to(ROOT)}: {fn.name}({arg.arg}) without day_option")
    assert found >= 20 and not bad, bad


def test_every_store_has_one_writer_and_its_cli_exits_2_when_busy(tmp_path):
    """Each store's writing jobs hold `<root>/_run/writer.lock`; a nightly step waits for exit 2."""
    from types import SimpleNamespace

    from ocular_implant import BusyError, WriterLock
    from unicomplex._runner import STEPS

    assert all(s.busy_exit == 2 for s in STEPS)
    jobs = [("edgar_cortical_node._ingest", "Ingestor", ["bulk", "series", "profiles", "refresh_profiles",
                                                         "refresh_ciks", "sync"]),
            ("finra_sensor_array._ingest", "Ingestor", ["short_interest", "short_volume", "sync"]),
            ("massive_subspace_stream._ingest.backfill", "Ingestor", ["sync"]),
            ("vinculum._store", "Vinculum", ["build"]), ("nanoprobe_array._probe", "Nanoprobe", ["build"]),
            ("borg_queen._model", "RiskModel", ["build"])]
    for module, cls, methods in jobs:
        for m in methods:
            job = getattr(getattr(importlib.import_module(module), cls), m)
            fake = SimpleNamespace(writer=WriterLock(tmp_path))
            with WriterLock(tmp_path)("other"), pytest.raises(BusyError):
                job(fake, [])


def test_the_example_config_lists_every_setting_at_its_default(tmp_path, monkeypatch):
    """collective.toml.example, uncommented, loads in every package and changes nothing but the
    lines that only show a form (a contact e-mail, an account, ...)."""
    import re
    from dataclasses import fields

    text = (ROOT / "collective.toml.example").read_text()
    on = re.sub(r"^# (\w+ = )", r"\1", text, flags=re.M)
    path = tmp_path / "collective.toml"
    path.write_text(on)
    for var in [v for v in os.environ if v.endswith("_DATA_ROOT") or v.startswith("TRANSWARP_")]:
        monkeypatch.delenv(var)
    examples = {"edgar_cortical_node": {"user_agent"}, "transwarp_conduit": {"account", "capital"},
                "massive_subspace_stream": {"plan", "stream_channels", "stream_watchlist", "stream_watchlist_channels"},
                "unicomplex": {"step_timeout_minutes"}}
    sections = re.findall(r"^\[(\w+)\]", on, flags=re.M)
    assert {"unicomplex", "transwarp_conduit", "adaptation_matrix"} <= set(sections)
    for name in sections:
        load = importlib.import_module(f"{name}._config").load_settings
        empty = tmp_path / "empty.toml"
        empty.write_text("")
        got, default = load(config_file=path), load(config_file=empty)
        listed = {f.name for f in fields(default)} & set(re.findall(r"^(\w+) = ", on, flags=re.M))
        skip = {"config_file", "data_root", "root", "env_file"} | examples.get(name, set())
        for f in listed - skip:
            assert getattr(got, f) == getattr(default, f), f"[{name}] {f}"
