# Upgrading: manual steps after a `git pull`

Most changes take effect on the next run once you `git pull` (the workspace packages are
installed editable). The ones below also need something done by hand on each machine. Newest
first. Delete an entry once every machine has done it.

## 2026-11-30: rebuild the derived stores
Not done yet on: the Linux box (done on the Mac on 2026-11-30).

Three changes affect stored results, which the nightly run would only redo in part (the intraday summaries of past
years are never rebuilt by it):
- dividends (`bdf119e`, `8e98094`): 8 special dividends moved from their record date to the real
  ex-date, 11 rows dropped (split ratios filed as cash, one listed twice), about 20 paid on the day of a split read
  in the right shares. Total returns, the summaries' `prev_close` and `ret_overnight`, and the risk model use them.
- share counts (`8bd1f2a`): an older period filed late no longer replaces a newer count. Market caps of about 440
  securities change (Disney 2019: $198B to $240B), and with them the universes, signals and the risk model.
- identity links (`647a81a`): summaries built before it carry the old security ids of QQQ (before 2011 as QQQQ) and
  USO (across its 2020 reverse split).

Nothing is downloaded (`--no-fetch`). Run these when no nightly run is under way (`uv run collective runs -n 1`);
a store another job is writing to ends the command with exit 2. About 25 minutes in all on the Mac, 21 of them
nanoprobe (skip that line on a machine without minute bars):

```bash
git pull
uv sync --all-packages
uv run subspace identity build --no-fetch
uv run vinculum build
uv run nanoprobe build --full
uv run queen build
```

Then check; every line should pass, and `collective status` should show nothing stale or missing:

```bash
uv run subspace identity check
uv run vinculum check
uv run queen check
uv run collective status
```

The dividend table is the quickest comparison (the Mac: 511,129 rows, 8 moved, with data through 2026-11-27;
97 rows of the summaries' `prev_close` changed):

```bash
uv run python - <<'PY'
import polars as pl
from massive_subspace_stream import Store
d = Store().security_actions("dividends")
print(d.height, d.filter(pl.col("ex_dividend_date") != pl.col("listed_ex_date")).height)
PY
```

FINRA short volume: days stored before `a421006` may lack a file (only what the CDN answered was stored, and the day
counted as done). The Mac has none. Check; the only days listed should be 2010-07-30 and 2016-08-17, when FINRA's own
NYSE TRF file is empty:

```bash
uv run python - <<'PY'
import polars as pl
from finra_sensor_array import FinraStore
d = (FinraStore().scan("short_volume").group_by("date")
     .agg(pl.col("markets").str.split(",").explode().unique()).collect())
missing = pl.lit(["N", "O", "Q"]).list.set_difference(pl.col("markets"))
print(d.select("date", missing=missing).filter(pl.col("missing").list.len() > 0).sort("date"))
PY
```

Any other day: take it out of `short_volume` `days` in `state.json` under the FINRA root (`uv run collective roots`)
and fetch it again with `uv run sensor backfill short-volume --start <day> --end <day>`.

Nothing else needs it: EDGAR, the live partitions (no row twice), and the adaptation-matrix archive and calibration are
unaffected (checked on the Mac). `projects/*/_cache` files are recomputed on their own.

## 2026-11-30: restart the live stream
The stream keeps running the code it started with. To get the compaction fix (rows stored twice after a
crash), restart it on the machine that runs it. As a launchd service:
`launchctl kickstart -k gui/$(id -u)/com.collective-alpha.subspace.stream`; as a background process:
`uv run subspace stream stop`, then `uv run subspace stream start`.
