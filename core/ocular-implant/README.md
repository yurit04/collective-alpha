# ocular-implant

How the collective's command-line tools print. One place for the rules, so every CLI reads the
same way: aligned columns, numbers with separators and units, times in US Eastern, readable
`--json`, log lines that show their level only when it is not INFO, and short errors
instead of tracebacks.
Design: [docs/decisions/0019-ocular-implant.md](../../docs/decisions/0019-ocular-implant.md).

```python
from ocular_implant import table, frame_text, count, compact, size, et_time, json_text, setup_logging

print("\n".join(table([("store", "size"), ("massive", "97.3 GB"), ("edgar", "0.5 GB")], right=[1])))
# store       size
# massive  97.3 GB
# edgar     0.5 GB

compact(14_532_000_000)            # '14.5B'
compact(3.91e12, money=True)       # '$3.91T'
count(49679476)                    # '49,679,476'
size(103_543_722)                  # '98.7 MB'
et_time("2026-11-28T13:56:41+00:00")   # '2026-11-28 08:56'

print(frame_text(df, rows=20, width=terminal_width(), money={"market_cap"}))
```

`frame_text` prints a Polars frame without the shape line, the type row or scientific notation:

```
date        ticker  shares   close      volume  primary
2026-11-25  AAPL     14.7B  355.58  54,285,000  yes
2026-11-27  AAPL     14.7B  358.54  22,684,000  yes

424 rows; showing the last 2
```

| Function | What it does |
|---|---|
| `table(rows, width=None, right=())` | aligned lines; the first row is the header; `right` = right-aligned column positions; with a `width` the last column wraps inside it |
| `check_text(results, width=None)` | `vinculum check`, `queen check` and `subspace identity check`: a table of results (pass, FAIL, skipped) and `57 passed, 0 failed` (with the failed checks named) |
| `terminal_width()` | the terminal's width, or None when the output is piped (rows stay whole) |
| `frame_text(df, rows=20, width=None, last=True, money=(), decimals=None)` | a frame as a table (see below) |
| `count(n)` | `49,679,476` |
| `compact(x, money=False)` | three digits and K/M/B/T: `14.5B`, `$3.91T` |
| `size(bytes)` | `98.7 MB` (1024-based, like `subspace status`) |
| `yes_no(x)`, `duration(seconds)` | `yes`/`no`; `45s`, `12m`, `1h05m` |
| `et_time(value)` | a timestamp (aware datetime, ISO with offset, HTTP date; a naive datetime counts as UTC) as `2026-11-28 08:56` ET |
| `json_text(value)` | JSON indented by 2, short lists of plain values on one line; dates as text |
| `setup_logging(name, verbose=False, log_file=None)` | the package logger to stderr (`08:41:55 message`, `08:41:55 WARNING message`) and, in full, to `log_file` (a path, or a function returning one, called only on the first setup); every CLI uses it |
| `fail(message, code=1)` | prints the message in red on stderr and exits (1 by default), no traceback: `no bars for AAPL on 2026-11-28: not a trading day, ...` |
| `day_option(value)` | the callback on every date option: `--start 11/30` is a usage error, `'11/30' is not a date: use YYYY-MM-DD` (exit 2) |
| `launchctl(*args)` | runs launchctl, output captured; where there is none (Linux) a short error, exit 1 |
| `job_state(printed)`, `job_schedule(plist_path)`, `job_rows(label, info, missing)` | a launchd job for `service status`: state, pid and last exit code from `launchctl print`; schedule, restart and log from its plist; the labelled rows (`installed`, `loaded`, `state`, `schedule`, `log`) |

`frame_text` rules: whole numbers with separators (but `id` and `*_id` columns plain: con_id
265598); floats of a million or more as `compact` (`$` for the `money` columns); a float column
holding only whole values (shares) as whole numbers; other floats with 2 decimals, or 4 when the
column stays within 1 (`decimals={"col": n}` sets one); booleans yes/no; datetimes with a zone in
ET, to the minute, or to the second or microsecond when a value has them (trades); nulls `-`;
numbers right-aligned. Past `rows` rows it shows the last (or first) ones and says so; with a
`width`, columns that do not fit are left out and named.

Depends on nothing in the repo (Polars and typer only), so every package can use it.
