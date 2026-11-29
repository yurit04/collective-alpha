# 0019: ocular-implant, one way for the CLIs to print

Date: 2026-11-29. Status: accepted.

## Problem
Each package's CLI printed in its own way. Status commands dumped JSON or Python dicts
(`{'installed': False, ...}`); `show` and `query` printed raw Polars frames, with a shape line,
a type row and scientific notation (`1.4532e10` shares, `3.9104e11` revenue), hid columns
behind `…` and printed anywhere from 20 rows to all 424; times were UTC ISO strings or HTTP
dates while `collective status` showed ET; counts and sizes had no separators or units. The
same console logging setup was copied into eight CLIs. A bad input ended in a traceback:
`cortical show AAPL` said "invalid literal for int()", `nanoprobe show` on a Saturday a missing
column, a mistyped date a parser error from deep inside a read.

`collective` got readable output first (tables, ET times, durations, a `--json` layout) in
unicomplex's private `_text.py`. Rule 5 keeps other packages from importing it.

## Decision
- **A core package of its own, `ocular-implant`**, depending on nothing in the repo (Polars
  and typer), so every package can declare it without touching the graph's shape. The alternative,
  a copy of the helpers in each of nine packages, would drift.
- **Public API**: `table` (aligned columns, right-aligned numbers, the last column wrapped to
  the terminal), `terminal_width`, `frame_text` (a frame as a table), `count`, `compact`,
  `size`, `yes_no`, `duration`, `et_time`/`ET`, `json_text`, `check_text`, `setup_logging`/`add_log_file`,
  `fail` and `day_option` (typer, which every CLI already uses);
  `job_state`/`job_schedule`/`job_rows`, one `service status` report for every launchd job
  (they read `launchctl print` text and a plist, but never run launchctl themselves).
  unicomplex's `_text.py` moved here unchanged in behaviour; `collective` prints the same.
- **Rules every CLI follows** (the later phases apply them package by package):
  - labelled lines or a table by default; `--json` for the data (layout from `json_text`);
    anything a script reads keeps a fixed format of its own (`collective roots --tsv`);
  - times on screen in ET to the minute; the stores and `--json` keep UTC;
  - numbers with separators (49,679,476) or three digits and a unit (14.5B, $3.91T); sizes
    1024-based like `subspace status`;
  - frames without shape or type rows; past a row limit, the last rows and a note; columns
    that do not fit the terminal are named, not hidden behind `…`;
  - wrap only on a terminal: piped output keeps one line per row;
  - log lines on the terminal as `08:41:55 message`, the level shown only when not INFO;
    log files keep date, level and logger;
  - an input the command cannot use is a short message, never a traceback: a date that is not
    YYYY-MM-DD is a usage error (exit 2, `day_option`); a store not built, an unknown ticker or
    CIK, or a day without data is one line saying what was not found and what to run or pass
    instead (exit 1, `fail`); a ticker given where a CIK is wanted names the CIK, never
    picks it. The fix goes where the data is wrong (an empty read keeps its columns), not in
    a `try` around the traceback.

## Consequences
- Formatting never changes data: tests compare parsed `--json` with the data, and the
  human layouts are free to improve.
- A changed default output can break a habit like `cortical status | jq`; those commands get
  `--json` in the same change.
