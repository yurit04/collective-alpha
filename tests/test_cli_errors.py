"""No CLI answers what was typed, or a store that is not built, with a traceback: each command below
runs on empty data roots, without credentials or network, and ends by itself or with a short error."""

from __future__ import annotations

import importlib
import socket

import pytest
from typer.testing import CliRunner
from unicomplex import roots

COMMANDS = {
    "massive_subspace_stream": ["status", "coverage", "init", "query bars AAPL", "query bars AAPL --freq 5min",
                                "query bars AAPL --adjust zzz", "identity check", "stream status", "service status",
                                "verify --dataset nope", "verify", "backfill history --dataset nope --start 2024-01-02",
                                "backfill rest nope", "backfill rest splits", "sync", "plan"],
    "edgar_cortical_node": ["status", "show 320193", "show abc", "series", "service status", "profiles --no-download",
                            "backfill --no-download"],
    "finra_sensor_array": ["status", "show AAPL", "sync", "service status"],
    "vinculum": ["status", "check", "build", "build --years abc", "build --years 20", "universe 2024-01-02",
                 "company AAPL", "service status"],
    "nanoprobe_array": ["status", "build", "build --years abc", "show AAPL 2024-01-02", "show AAPL 2024-01-02 --freq 7x"],
    "borg_queen": ["status", "build", "build --top 0", "check", "factors"],
    "transwarp_conduit": ["show x", "reconcile x", "submit x --yes", "plan /nope.csv", "plan {tmp}/bad.csv",
                          "plan {tmp}/text.txt", "contracts /nope.parquet", "status", "orders"],
    "adaptation_matrix": ["status", "plan", "plan --days", "show AAPL", "calibrate", "measure-stored 2024-01-02"],
    "unicomplex": ["status", "runs", "runs -n 0", "roots", "run --dry-run", "run --dry-run --only nope", "service status"],
}


@pytest.mark.parametrize(("package", "command"), [(p, c) for p, cs in COMMANDS.items() for c in cs])
def test_a_command_never_ends_in_a_traceback(package, command, tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise OSError("no network in this test")

    for r in roots():
        monkeypatch.setenv(r.env, str(tmp_path / r.name))
    for var in ("MASSIVE_API_KEY", "POLYGON_API_KEY", "MASSIVE_S3_ACCESS_KEY_ID", "MASSIVE_S3_SECRET_ACCESS_KEY",
                "COLLECTIVE_CONFIG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    (tmp_path / "bad.csv").write_text("a,b\n1,2\n")
    (tmp_path / "text.txt").write_text("hello")
    app = importlib.import_module(f"{package}.cli").app
    r = CliRunner().invoke(app, command.format(tmp=tmp_path).split())
    assert r.exception is None or isinstance(r.exception, SystemExit), repr(r.exception)


@pytest.mark.parametrize("command", ["install", "remove", "status"])
@pytest.mark.parametrize("package", [p for p, cs in COMMANDS.items() if "service status" in cs])
def test_service_without_launchd_is_a_short_error(package, command, tmp_path, monkeypatch):
    """Linux: says where the jobs are instead, and leaves no plist behind."""
    def missing(*a, **k):
        raise FileNotFoundError(2, "No such file or directory")

    for r in roots():
        monkeypatch.setenv(r.env, str(tmp_path / r.name))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(importlib.import_module("ocular_implant._jobs").subprocess, "run", missing)
    monkeypatch.setattr(importlib.import_module(f"{package}._services"), "AGENTS_DIR", tmp_path / "agents")
    r = CliRunner().invoke(importlib.import_module(f"{package}.cli").app, ["service", command])
    assert r.exit_code == 1 and isinstance(r.exception, SystemExit), repr(r.exception)
    assert "no launchd here" in r.output and "bootstrap.sh --only services" in r.output
    assert not (tmp_path / "agents").exists()


def test_a_bad_setting_is_a_short_error(tmp_path, monkeypatch):
    cfg = tmp_path / "collective.toml"
    monkeypatch.setenv("COLLECTIVE_CONFIG", str(cfg))
    for package, command in (("massive_subspace_stream", "status"), ("edgar_cortical_node", "status"),
                             ("finra_sensor_array", "status"), ("vinculum", "status"), ("adaptation_matrix", "status"),
                             ("unicomplex", "runs"), ("transwarp_conduit", "show x")):
        cfg.write_text(f"[{package}]\nno_such_setting = 1\n")
        r = CliRunner().invoke(importlib.import_module(f"{package}.cli").app, command.split())
        assert r.exit_code in (1, 2) and isinstance(r.exception, SystemExit) and "no_such_setting" in r.output, package
    cfg.unlink()                                                   # named, but not there
    for package, command in (("massive_subspace_stream", "status"), ("transwarp_conduit", "show x")):
        r = CliRunner().invoke(importlib.import_module(f"{package}.cli").app, command.split())
        assert r.exit_code in (1, 2) and isinstance(r.exception, SystemExit) and "missing file" in r.output, package
