"""Tables, numbers, times, frames and the logging setup."""

import logging
from datetime import UTC, date, datetime

import polars as pl
from ocular_implant import (
    compact,
    count,
    duration,
    et_time,
    frame_text,
    json_text,
    setup_logging,
    size,
    table,
    yes_no,
)


def test_table_aligns_wraps_the_last_column_and_right_aligns_numbers():
    rows = [("step", "took", "what it does"), ("massive", "3m", "bars " * 20), ("edgar", "12m", "facts")]
    lines = table(rows, width=60, right=[1])
    assert lines[0] == "step     took  what it does"
    assert lines[1].startswith("massive    3m  bars") and lines[-1] == "edgar     12m  facts"
    assert all(line.startswith(" " * 15 + "bars") for line in lines[2:-1]) and len(lines) > 4
    assert all(len(line) <= 60 for line in lines)
    assert table(rows)[1].endswith("bars")                         # no width: one line per row
    assert table([("a", "n"), ("x", "5"), ("y", "12")], right=[1]) == ["a   n", "x   5", "y  12"]


def test_numbers_read_with_units():
    assert count(49679476) == "49,679,476" and count(1234.6) == "1,235" and count(None) == "-"
    assert compact(14_532_000_000) == "14.5B" and compact(391_040_000_000) == "391B"
    assert compact(3.91e12, money=True) == "$3.91T" and compact(-1_204_000, money=True) == "-$1.20M"
    assert compact(999_600) == "1.00M" and compact(950) == "950" and compact(0.04571) == "0.0457"
    assert compact(float("nan")) == "-" and compact(0) == "0"
    assert size(103_543_722) == "98.7 MB" and size(512) == "512 B" and size(None) == "-"
    assert yes_no(True) == "yes" and yes_no(False) == "no" and yes_no(None) == "-"
    assert duration(45) == "45s" and duration(720) == "12m" and duration(3900) == "1h05m"


def test_times_read_in_et_to_the_minute():
    assert et_time("2026-11-28T13:56:41+00:00") == "2026-11-28 08:56"
    assert et_time("Wed, 11 Nov 2026 04:28:57 GMT") == "2026-11-10 23:28"
    assert et_time(datetime(2026, 7, 1, 12, 0, tzinfo=UTC)) == "2026-07-01 08:00"   # EDT
    assert et_time(datetime(2026, 7, 1, 12, 0)) == "2026-07-01 08:00"                # naive = UTC
    assert et_time(date(2026, 11, 27)) == "2026-11-27" and et_time("2026-11-27") == "2026-11-27"
    assert et_time("running") == "running" and et_time(None) == "-"
    assert et_time("2026-11-28T13:56") == "2026-11-28T13:56"                         # no zone: as is


def test_frame_text_formats_by_type_and_says_what_it_leaves_out():
    df = pl.DataFrame({
        "date": [date(2026, 11, d) for d in (24, 25, 27)],
        "ticker": ["AAPL", "AAPL", None],
        "shares": [1.4532e10, 1.4703e10, None],
        "close": [354.07, 355.58, 358.54],
        "ret": [-0.006546, 0.000614, 0.002596],
        "volume": [41_270_000, 54_285_000, 22_684_000],
        "primary": [True, True, False],
        "at": [datetime(2026, 11, 24, 21, 0, tzinfo=UTC)] * 3,
        "cap": [5.1e12, 5.2e12, 5.3e12],
    })
    lines = frame_text(df, money={"cap"}).splitlines()
    assert lines[0].split() == df.columns
    assert lines[1].split() == ["2026-11-24", "AAPL", "14.5B", "354.07", "-0.0065", "41,270,000", "yes",
                                "2026-11-24", "16:00", "$5.10T"]
    assert lines[3].split()[1:3] == ["-", "-"]                    # nulls
    assert lines[1].index("354.07") + len("354.07") == lines[3].index("358.54") + len("358.54")  # right-aligned
    assert not any("shape" in line or "f64" in line for line in lines)

    cut = frame_text(df, rows=2).splitlines()
    assert len(cut) == 5 and cut[1].startswith("2026-11-25") and cut[-1] == "3 rows; showing the last 2"
    assert frame_text(df, rows=2, last=False).splitlines()[1].startswith("2026-11-24")

    narrow = frame_text(df, width=60).splitlines()
    assert all(len(line) <= 60 for line in narrow[:-2])
    assert narrow[-1].startswith("not shown (too wide): ") and narrow[-1].endswith("cap")
    assert frame_text(df.head(0)) == "no rows"
    assert frame_text(pl.DataFrame({"x": [0.5]}), decimals={"x": 1}).splitlines()[1] == "0.5"


def test_json_text_writes_dates_as_text():
    assert json_text({"built": date(2026, 11, 28), "days": (1, 2)}) == '{\n  "built": "2026-11-28",\n  "days": [1, 2]\n}'


def test_setup_logging_shows_the_level_only_off_info(tmp_path, capsys):
    log = setup_logging("ocular_test_pkg", log_file=tmp_path / "logs" / "pkg.log")
    log.info("bars_day: 1 day(s) to fetch")
    log.warning("news: slow")
    err = capsys.readouterr().err.splitlines()
    assert err[0][8:] == " bars_day: 1 day(s) to fetch" and err[1][8:] == " WARNING news: slow"
    written = (tmp_path / "logs" / "pkg.log").read_text()
    assert "INFO    ocular_test_pkg bars_day" in written and "WARNING ocular_test_pkg news" in written
    assert setup_logging("ocular_test_pkg", verbose=True).level == logging.DEBUG
    assert len(log.handlers) == 2                                 # a second call adds nothing
    assert len(setup_logging("ocular_test_nofile", log_file=tmp_path / "f" / "\0bad").handlers) == 1


def test_a_launchd_job_in_words(tmp_path):
    import plistlib

    from ocular_implant import job_rows, job_schedule, job_state

    printed = "\tstate = running\n\truns = 1\n\tpid = 1924\n\tlast exit code = (never exited)\n\t\tstate = active\n"
    assert job_state(printed) == {"state": "running", "pid": "1924", "last_exit_code": "(never exited)"}
    path = tmp_path / "job.plist"
    path.write_bytes(plistlib.dumps({"RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False},
                                     "StandardOutPath": "/logs/stream.log"}))
    info = {"installed": True, "loaded": True, "plist": str(path), **job_state(printed), **job_schedule(path)}
    rows = dict(job_rows("com.example.stream", info, "-"))
    assert rows["state"] == "running, pid 1924"                     # its first run, not "has not run yet"
    assert rows["schedule"] == "at login, restarted after a failure" and rows["log"] == "/logs/stream.log"

    path.write_bytes(plistlib.dumps({"StartCalendarInterval": [{"Weekday": d, "Hour": 6, "Minute": 30}
                                                               for d in range(2, 7)]}))
    idle = {"installed": True, "loaded": True, "plist": str(path), "state": "not running",
            "last_exit_code": "(never exited)", **job_schedule(path)}
    rows = dict(job_rows("com.example.sync", idle, "-"))
    assert rows["state"] == "not running; has not run yet" and rows["schedule"] == "Tue-Sat at 06:30"
    assert dict(job_rows("x", {**idle, "loaded": False}, "-"))["loaded"].startswith("no (launchd does not know")
    assert job_rows("x", {"installed": False}, "`x install`") == [("job", "x"), ("installed", "no (`x install`)")]
    assert job_schedule(tmp_path / "missing.plist") == {}


def test_frame_text_keeps_seconds_when_a_time_has_them_and_four_decimals_for_fractions():
    t = [datetime(2026, 11, 27, 14, 30, 0, tzinfo=UTC), datetime(2026, 11, 27, 14, 30, 1, 250000, tzinfo=UTC)]
    assert frame_text(pl.DataFrame({"t": t})).splitlines()[1:] == ["2026-11-27 09:30:00.000000",
                                                                   "2026-11-27 09:30:01.250000"]
    whole = pl.DataFrame({"t": [datetime(2026, 11, 27, 14, 30, 5)]})              # naive: as stored
    assert frame_text(whole).splitlines()[1] == "2026-11-27 14:30:05"
    assert frame_text(pl.DataFrame({"f": [0.997011, 1.0]})).splitlines()[1:] == ["0.9970", "1.0000"]
    assert frame_text(pl.DataFrame({"shares": [100.0, -1500.0, None]})).splitlines()[1:] == ["   100", "-1,500", "     -"]
    assert frame_text(pl.DataFrame({"con_id": [265598], "n": [265598]})).splitlines()[1].split() == ["265598", "265,598"]
    assert frame_text(pl.DataFrame({"x": [-0.00001, -2.5]}), decimals={"x": 1}).splitlines()[1:] == [" 0.0", "-2.5"]


def test_check_text_counts_and_names_the_failures():
    from ocular_implant import check_text

    text = check_text([("AAPL market cap ~656B", True, "658.1B"), ("TSM market cap ~2,100B", False, "1.2B"),
                       ("BRK.B lookup", "skipped", "")])
    lines = text.splitlines()
    assert lines[0].split() == ["result", "check", "found"]
    assert lines[1] == "pass     AAPL market cap ~656B   658.1B" and lines[2].startswith("FAIL     TSM")
    assert lines[3] == "skipped  BRK.B lookup"
    assert lines[-1] == "1 passed, 1 failed, 1 skipped (TSM market cap ~2,100B)"


def test_table_keeps_no_break_spaces_together_and_prints_them_as_spaces():
    text = ", ".join(f"{y}\xa0{v:.2f}" for y, v in zip(range(2003, 2027), [3.0] * 24, strict=True))
    lines = table([("k", "v"), ("levels", text)], width=60)
    assert all("\xa0" not in line for line in lines) and len(lines) > 2
    pieces = [x.strip(" ,") for line in lines[1:] for x in line[len("levels  "):].split(", ")]
    assert len(pieces) == 24 and all(len(x) == 9 and x[4] == " " for x in pieces)    # "2003 3.00"
    assert table([("k", "v"), ("a", "x\xa0y")]) == ["k  v", "a  x y"]            # no width: spaces too


def test_setup_logging_calls_a_log_file_function_only_when_it_sets_up(tmp_path):
    calls = []

    def path():
        calls.append(1)
        return tmp_path / "f.log"

    log = setup_logging("ocular_test_lazy", log_file=path)
    setup_logging("ocular_test_lazy", verbose=True, log_file=path)
    assert calls == [1] and len(log.handlers) == 2 and log.level == logging.DEBUG
    assert len(setup_logging("ocular_test_none", log_file=lambda: None).handlers) == 1


def test_infinite_values_print_instead_of_failing():
    import polars as pl
    from ocular_implant import compact, count, frame_text
    inf = float("inf")
    assert (compact(inf), compact(-inf, money=True), count(-inf)) == ("inf", "-inf", "-inf")
    # One infinite ratio leaves the column's other values as they were.
    assert [ln.split() for ln in frame_text(pl.DataFrame({"r": [0.5, inf, None]})).splitlines()] == \
        [["r"], ["0.5000"], ["inf"], ["-"]]
    assert frame_text(pl.DataFrame({"n": [2.0, inf, 3e6]})).split() == ["n", "2.00", "inf", "3.00M"]


def test_a_damaged_plist_is_an_unknown_schedule(tmp_path):
    from ocular_implant import job_schedule
    (tmp_path / "x.plist").write_text('<?xml version="1.0"?><plist><dict><key>')
    assert job_schedule(tmp_path / "x.plist") == {}
