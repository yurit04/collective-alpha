"""ocular-implant: how the collective's CLIs print.

- `table`, `terminal_width`: aligned columns, the last one wrapped to the terminal
- `check_text`: check results as a table and a passed/failed count
- `frame_text`: a Polars frame as a plain table (numbers with units, times in ET)
- `count`, `compact`, `size`, `yes_no`, `duration`: numbers and durations as people read them
- `et_time`, `ET`: timestamps in US Eastern, to the minute
- `json_text`: the `--json` layout (indent 2, short plain lists on one line)
- `setup_logging`, `add_log_file`: short terminal lines, full log files
- `fail`, `day_option`: a short error and an exit code; a Typer check for date options
- `WriterLock`, `exclusive`, `one_writer`, `BusyError`: one writing job per data store (exit 2)
- `job_state`, `job_schedule`, `job_rows`: a launchd job as `service status` reports it
"""

from ._cli import day_option, fail
from ._frames import frame_text
from ._jobs import job_rows, job_schedule, job_state
from ._lock import BusyError, WriterLock, exclusive, one_writer
from ._logging import add_log_file, setup_logging
from ._numbers import compact, count, size, yes_no
from ._text import check_text, duration, json_text, table, terminal_width
from ._time import ET, et_time

__all__ = ["ET", "BusyError", "WriterLock", "add_log_file", "check_text", "compact", "count", "day_option",
           "duration", "et_time", "exclusive", "fail", "frame_text", "job_rows", "job_schedule", "job_state",
           "json_text", "one_writer", "setup_logging", "size", "table", "terminal_width", "yes_no"]
