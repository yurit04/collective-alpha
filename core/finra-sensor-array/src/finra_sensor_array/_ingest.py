"""Downloads: short interest per settlement date, short sale volume per day.

Every business day in a range is tried once; finished days are recorded in state.json and
skipped next time. A day with no data is recorded as empty only once FINRA would certainly
have published it (short interest, 3 business days after its publication date), so a day asked for
too early is tried again. Recent days are fetched again on each run to pick up FINRA's
revisions.

Daily short volume has files for every trading day, so a day is done only when all of them
(`required`) arrived: until 3 business days later a missing one is asked for again, after that
it is a failure (the CDN answers 403 for a missing file and for a refused request alike). A
stored day is never replaced by one reporting fewer markets.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import polars as pl
from ocular_implant import WriterLock, exclusive

from ._calendar import add_business_days, business_days, si_published, today_et
from ._client import FinraClient, FinraError
from ._config import Settings
from ._layout import Layout, write_atomic
from ._parse import (
    CNMS_START,
    SI_SCHEMA,
    SV_SCHEMA,
    combine_facilities,
    facilities,
    parse_daily_file,
    required,
    short_interest_frame,
)

log = logging.getLogger("finra_sensor_array")

SI_START = date(2017, 12, 1)   # the consolidated (exchange-listed + OTC) data begins 2017-12-29
SV_START = date(2009, 8, 3)    # first Reg SHO daily files
SETTLE_DAYS = 3                # business days after publication before a day counts as empty
SI_REFRESH_DAYS = 21           # re-fetch settlement dates published within this many business days
SV_REFRESH_DAYS = 3            # re-fetch the last few daily files, business days (FINRA re-posts some)


@dataclass
class JobResult:
    dataset: str
    done: int = 0
    empty: int = 0
    skipped: int = 0
    rows: int = 0
    failed: dict[str, str] = field(default_factory=dict)
    kept: list[str] = field(default_factory=list)     # stored days a smaller answer did not replace
    note: str = ""

    @property
    def ok(self) -> bool:
        return not self.failed

    def line(self) -> str:
        parts = [f"{self.dataset}: {self.done} with data", f"{self.empty} without", f"{self.skipped} already stored"]
        if self.rows:
            parts.append(f"{self.rows:,} rows")
        if self.kept:
            parts.append(f"{len(self.kept)} kept as stored (the new answer lacked markets)")
        if self.failed:
            parts.append(f"{len(self.failed)} FAILED")
        if self.note:
            parts.append(self.note)
        return ", ".join(parts)


class Ingestor:
    def __init__(self, settings: Settings, client: Any = None, today: Callable[[], date] = today_et):
        self.settings = settings
        self.layout = Layout(settings.data_root)
        self.layout.ensure()
        self.writer = WriterLock(self.layout.root)
        self._client = client
        self._today = today

    @property
    def client(self) -> FinraClient:
        if self._client is None:
            self._client = FinraClient(self.settings.user_agent, self.settings.requests_per_second)
        return self._client

    # ------------------------------------------------------------------ shared
    def _plan(self, dataset: str, start: date, end: date, refresh_days: int,
              published: Callable[[date], date]) -> tuple[list[date], int]:
        state = self.layout.read_state().get(dataset, {})
        have, empty = set(state.get("days", {})), set(state.get("empty", []))
        today = self._today()
        todo, skipped = [], 0
        for d in business_days(start, min(end, today)):
            key = d.isoformat()
            stale = key in have and add_business_days(published(d), refresh_days) < today
            if key in empty or stale:
                skipped += 1
            else:
                todo.append(d)
        return todo, skipped

    def _run(self, dataset: str, days: list[date], fetch: Callable[[date], pl.DataFrame | None],
             published: Callable[[date], date], schema: dict, keys: list[str], date_col: str,
             result: JobResult, partial: set[date] | None = None) -> None:
        """Fetch days in parallel, one year at a time; write each year file once. Days that
        `fetch` adds to `partial` are written but not recorded: the next run asks again."""
        by_year: dict[int, list[date]] = defaultdict(list)
        for d in days:
            by_year[d.year].append(d)
        total, n = len(days), 0
        for year in sorted(by_year):
            frames: list[pl.DataFrame] = []
            found: dict[str, int] = {}
            gone: list[str] = []
            with ThreadPoolExecutor(max_workers=max(1, self.settings.workers)) as pool:
                futures = {pool.submit(fetch, d): d for d in by_year[year]}
                for fut in as_completed(futures):
                    d, n = futures[fut], n + 1
                    try:
                        df = fut.result()
                    except (FinraError, ValueError, pl.exceptions.PolarsError) as exc:
                        result.failed[d.isoformat()] = str(exc)
                        log.error("%s %s failed: %s", dataset, d, exc)
                        continue
                    if df is None or df.is_empty():
                        if add_business_days(published(d), SETTLE_DAYS) < self._today():
                            gone.append(d.isoformat())
                            result.empty += 1
                        continue
                    frames.append(df)
                    if d not in (partial or ()):
                        found[d.isoformat()] = df.height
                    result.done += 1
                    result.rows += df.height
                    if n % 250 == 0:
                        log.info("%s: %d/%d days", dataset, n, total)
            if frames:
                kept = self._write_year(dataset, year, pl.concat(frames), schema, keys, date_col)
                for d in kept:
                    found.pop(d.isoformat(), None)
                    result.done -= 1
                    result.kept.append(d.isoformat())
                log.info("%s %d: %d day(s) with data", dataset, year, len(found))
            self._record(dataset, found, gone)

    def _write_year(self, dataset: str, year: int, new: pl.DataFrame, schema: dict, keys: list[str],
                    date_col: str) -> list[date]:
        """Merge `new` into the year file; returns the stored days left alone because `new`
        reports fewer markets for them (short volume)."""
        path = self.layout.year_file(dataset, year)
        kept: list[date] = []
        if path.exists():
            old = pl.read_parquet(path)
            if "markets" in schema:
                had, has = _markets(old), _markets(new)
                kept = sorted(d for d, m in has.items() if had.get(d, set()) - m)
                for d in kept:
                    log.warning("%s %s: the new answer lacks market(s) %s; the stored day is kept", dataset, d,
                                ",".join(sorted(had[d] - has[d])))
                new = new.filter(~pl.col(date_col).is_in(kept))
            new = pl.concat([old.filter(~pl.col(date_col).is_in(new[date_col].unique().implode())), new],
                            how="diagonal_relaxed")
        write_atomic(new.select(list(schema)).cast(schema).sort(keys), path)
        return kept

    def _record(self, dataset: str, found: dict[str, int], gone: list[str]) -> None:
        state = self.layout.read_state()
        s = state.setdefault(dataset, {"days": {}, "empty": []})
        s["days"].update(found)
        s["empty"] = sorted(set(s["empty"]) | set(gone))
        self.layout.write_state(state)

    # ------------------------------------------------------------------ short interest
    @exclusive
    def short_interest(self, start: Any = None, end: Any = None) -> JobResult:
        """Short interest for every settlement date in [start, end] (default: all since 2017-12)."""
        start, end = _day(start) or SI_START, _day(end) or self._today()
        result = JobResult("short_interest")
        days, result.skipped = self._plan("short_interest", start, end, SI_REFRESH_DAYS, si_published)
        log.info("short_interest: trying %d business day(s) between %s and %s", len(days), start, end)

        def fetch(d: date) -> pl.DataFrame:
            return short_interest_frame(d, self.client.short_interest(d.isoformat()))

        self._run("short_interest", days, fetch, si_published, SI_SCHEMA,
                  ["settlement_date", "symbol", "market"], "settlement_date", result)
        return result

    # ------------------------------------------------------------------ short volume
    @exclusive
    def short_volume(self, start: Any = None, end: Any = None) -> JobResult:
        """Daily off-exchange short sale volume for every business day in [start, end]
        (default: all since 2009-08)."""
        start, end = _day(start) or SV_START, _day(end) or self._today()
        result = JobResult("short_volume")
        same_day = lambda d: d  # noqa: E731  (posted by 6 pm ET on the trade date)
        days, result.skipped = self._plan("short_volume", start, end, SV_REFRESH_DAYS, same_day)
        log.info("short_volume: trying %d business day(s) between %s and %s", len(days), start, end)

        partial: set[date] = set()

        def fetch(d: date) -> pl.DataFrame | None:
            texts = {f: self.client.daily_file(f, d) for f in facilities(d)}
            missing = [f for f in required(d) if not texts[f]]
            if missing and add_business_days(d, SETTLE_DAYS) < self._today():
                raise FinraError(f"no {', '.join(missing)} file (FINRA posts one for every trading day)")
            if required(d)[0] in missing:       # not posted yet: the OTC file alone is not a day
                return None
            if missing:
                partial.add(d)
            return combine_facilities([parse_daily_file(t) for t in texts.values() if t],
                                      "CNMS" if d >= CNMS_START else "TRF+ADF")

        self._run("short_volume", days, fetch, same_day, SV_SCHEMA, ["date", "symbol"], "date", result, partial)
        return result

    @exclusive
    def sync(self) -> list[JobResult]:
        """Daily catch-up: both datasets from a little before their last stored day."""
        out = []
        for name, job in (("short_interest", self.short_interest), ("short_volume", self.short_volume)):
            days = sorted(self.layout.read_state().get(name, {}).get("days", {}))
            if not days:
                out.append(JobResult(name, note=f"skipped: never backfilled (run `sensor backfill {name.replace('_', '-')}`)"))
                continue
            out.append(job(start=date.fromisoformat(days[-1]) - timedelta(days=45)))
        return out


def _markets(df: pl.DataFrame) -> dict[date, set[str]]:
    """The reporting markets present on each day (B, N, Q, D; O = OTC)."""
    got = (df.select("date", pl.col("markets").str.split(",")).explode("markets")
           .group_by("date").agg(pl.col("markets").unique()))
    return {d: set(m) for d, m in got.iter_rows()}


def _day(d: Any) -> date | None:
    """None, a date, a datetime (its date) or an ISO string -> date. Every package has this same
    copy (tests/test_shared_helpers.py checks they agree)."""
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    return date.fromisoformat(str(d)[:10])
