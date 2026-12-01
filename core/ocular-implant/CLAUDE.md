# ocular-implant (core, depends on nothing in the repo)

How the collective's CLIs print: tables, frames, numbers, times, `--json`, logging, errors. Also the
writer lock every store uses, with what a command prints when it is held (this is the one package all
of them declare).
User docs: README.md in this folder. Design: docs/decisions/0019-ocular-implant.md.

## Public API (`from ocular_implant import ...`)

| Name | Use |
|---|---|
| `table(rows, width=None, right=())` -> list[str] | aligned lines (first row = header); `right`: right-aligned column positions; with `width` the last column wraps (never between a date and its time, nor at a no-break space `\xa0`, printed as a space); a right-aligned last column never wraps |
| `check_text(results, width=None)` -> str | check results `(name, outcome, detail)` (outcome True/False/a word such as "skipped") as a table result, check, found, then `N passed, M failed[, K skipped] (failed names)`; the caller sets the exit code |
| `terminal_width()` | columns of the terminal; None when stdout is not a tty (pass it as `width`) |
| `frame_text(df, rows=20, width=None, *, last=True, money=(), decimals=None)` -> str | a Polars frame as a table: ints `count` (integer `id`/`*_id` columns plain), floats >= 1e6 `compact` (`$` for `money` columns), a float column of whole values as ints, else 2 decimals (4 for a column within 1; `decimals` per column; a rounded zero has no minus), bools yes/no, aware datetimes ET to the minute (seconds or microseconds when a value has them), nulls `-`, numbers right-aligned; more than `rows`: last/first `rows` plus a note; with `width` the columns that do not fit are dropped and named; an empty frame is "no rows" |
| `count(n)`, `compact(x, money=False)`, `size(bytes)`, `yes_no(x)`, `duration(seconds)` | `49,679,476`; `14.5B`/`$3.91T`; `98.7 MB` (1024-based); `yes`/`no`; `45s`/`12m`/`1h05m`; missing -> `-` |
| `et_time(value)`, `ET` | aware datetime / ISO with offset / HTTP date -> `2026-11-28 08:56` (US Eastern); naive datetime = UTC; naive ISO strings, dates and other text unchanged |
| `json_text(value, line=100)` | `--json` layout: indent 2, lists of plain values on one line when they fit; `default=str` (dates as text) |
| `setup_logging(name, verbose=False, log_file=None)`, `add_log_file(logger, path)` | the package logger to stderr as `HH:MM:SS message` (level shown only when not INFO) and in full (`asctime levelname name message`) to a file; `log_file` may be a function, called only when the handlers are first set up; a file that cannot be opened is skipped; a second call only sets the level. Every CLI's callback uses it (tests/test_shared_helpers.py checks) |
| `fail(message, code=1)` | the message in red on stderr, then exit `code` (no traceback): for a store not built, an unknown ticker or CIK, a day without data. Say what was not found and what to run or pass instead |
| `short_errors(*kinds)` | decorator: a command whose errors of these kinds (`FileNotFoundError` for a store not built, a package's `ConfigError`) print as `fail(str(exc))`. Put it under `@one_writer` |
| `years_option(value)` | typer callback for comma-separated years |
| `day_option(value)` | typer callback for every date option or argument (a value or a list; None passes): a value whose first 10 characters are not YYYY-MM-DD is a usage error (exit 2) naming the option |
| `WriterLock(root, name="writer.lock")`, `exclusive`, `one_writer`, `BusyError` | one writing job per data store: a flock on `<root>/_run/writer.lock`, `with self.writer("sync"):` (reentrant within the object; BusyError names the job that holds it). `@exclusive` on a method holds `self.writer`; `@one_writer` on a CLI command exits 2 with the message (what `collective run` retries) |
| `launchctl(*args)` | runs launchctl, output captured; where there is none (Linux) a short error, exit 1 |
| `job_state(printed)`, `job_schedule(plist_path)`, `job_rows(label, info, missing)` | launchd jobs for `service status`: `launchctl print` text -> state, pid, last_exit_code (the job's own lines); a plist -> weekdays, times, at_login, restart ("after a failure"/"always"), log ({} when unreadable); `info` (installed, loaded, plist, plus those) -> rows job, installed (`missing` says what to do when not), loaded, state, schedule, log. |

## Internals (private)

```
_text.py      table, terminal_width, duration, json_text, check_text
_numbers.py   count, compact, size, yes_no
_time.py      ET, et_time
_frames.py    frame_text
_logging.py   setup_logging, add_log_file
_jobs.py      launchctl, job_state, job_schedule, job_rows
_cli.py       fail, short_errors, day_option, years_option (typer)
_lock.py      WriterLock, exclusive, one_writer, BusyError
```

Rules:
- Human output only: formatting never changes data. `--json` stays the machine format; anything
  a script reads (e.g. `collective roots --tsv`) keeps its own fixed layout.
- No dependencies inside the repo (Polars and typer only), so any package (core or project) can
  declare this one.
- Times on screen are ET; the stores and `--json` keep UTC.
