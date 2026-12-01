"""Small helpers are copied into each core package (so packages stay independent) and must
behave the same everywhere. Every `_day` in core/*/src is found and checked here, new copies
included."""

from __future__ import annotations

import ast
import importlib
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
