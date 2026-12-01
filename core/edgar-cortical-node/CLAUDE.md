# edgar-cortical-node (core, depends on ocular-implant)

SEC EDGAR XBRL company facts: every filing kept with its filing date, point-in-time queries by CIK.
User docs: README.md in this folder. Design: docs/decisions/0003-edgar-cortical-node.md.

## Public API (`from edgar_cortical_node import ...`)

| Name | Use |
|---|---|
| `EdgarStore(root=None, settings=None)` | all reads; see below |
| `Ingestor(settings)` | `.bulk(force, download)`, `.profiles(force, download)`, `.sync(through)`, `.refresh_ciks(ciks)`, `.refresh_profiles(ciks)`, `.series()` (materialize series.parquet / shares.parquet; bulk and sync call it) |
| `load_settings(config_file=None, **overrides)` / `Settings` | resolved configuration |
| `CONCEPTS` / `Concept` | item name -> kind (flow, instant, per_share), unit, tags in priority order, nonnegative, second_quarter |
| `ConfigError`, `JobResult` | errors / job summaries |

`EdgarStore` methods (all take `backend="polars"|"pandas"`; `ciks` are ints or padded
strings; None reads every company, an empty list none):
- `series(items, ciks, policy="first"|"latest", materialized=None)`: long table cik, item, unit, period
  (quarter/half/annual/instant), start, end, value, filed, available_from, tag, source
  (reported/derived/redated), ttm, ttm_available_from. 31 items (flows, instants, eps_basic and
  eps_diluted); per-share `ttm` = annual figure at fiscal year ends, else four quarters summed,
  empty across a split (values as filed, not split-adjusted). With policy "first" it reads the
  materialized `series.parquet` when that was built from the current facts (a few hundred ms),
  else builds from the facts (~2 s per item for 10k companies); `materialized=True/False` forces a path
- `shares(ciks, policy, materialized=None)`: cik, end, shares, filed, available_from, tag (as reported: splits are
  lasting jumps; main concept plus agreeing concepts; isolated outliers dropped); `shares.parquet` when current
- `series_status()`: built_at, facts_updated_at, series_facts_updated_at, current; `build_tables()`:
  (series of every item, shares) for all companies from the facts (what `Ingestor.series` writes)
- `as_of(on, ciks, items, policy, stale_days=400)`: newest usable value per company and item, plus shares
- `facts(ciks, tags, start, end, filed_before, lazy)`: raw facts; `scan(ciks)`: lazy frame
- `profiles(ciks)`: cik, name, entity_type, sic, sic_description, category, fiscal_year_end,
  state_of_incorporation, tickers, exchanges, first_periodic, last_periodic (current values)
- `names(ciks)`: cik, name, valid_from, valid_to (name history; null = open)
- `companies()`, `concepts()`, `status()`

CLI: `cortical init | backfill | profiles | sync | series | status [--json] | show CIK | service install|remove|status [--json]`.

## Internals (private)

```
_config.py    settings (collective.toml [edgar_cortical_node], EDGAR_DATA_ROOT, EDGAR_USER_AGENT)
_layout.py    paths (facts buckets, companies, profiles, names, series, shares), state.json
_client.py    SEC HTTP: User-Agent, shared rate limit (<= 8/s), retries (a 429 pauses every thread,
              30 s doubling to 10 min, and halves the rate), streamed downloads
              (a transfer cut off on the way starts again, 3 attempts)
_parse.py     company-facts JSON -> long table; submissions -> profiles/names; daily index; workers
_ingest.py    bulk load (parallel processes, per-bucket compaction, swap), profiles, daily sync,
              series() (materialized tables, stamped with the facts version)
_concepts.py  CONCEPTS and share tags
_pit.py       point-in-time rules: choose first/latest, tag priority, quarters, TTM, per-share TTM and
              split guard, float re-dating, shares (stitch, spikes), as-of
_store.py     EdgarStore (reads; the materialized series/shares when current, else built from facts)
_services.py  launchd plist for the daily sync
cli.py        `cortical`
```

Invariants:
- Every job that writes (`bulk`, `series`, `profiles`, `refresh_*`, `sync`) holds the store's writer lock
  (`Ingestor.writer`, ocular-implant); a second one raises BusyError (CLI exit 2).
- Facts are never edited: a re-fetch replaces all rows of that CIK; only exact duplicates are dropped.
- `series.parquet` / `shares.parquet` are a cache of `build_tables()` (policy "first", every
  company). Anything that changes the facts (`bulk`, `refresh_ciks`) increments `facts_version`
  in state.json (a counter, not a timestamp: two writes can share a second); `Ingestor.series`
  records the version it built from (`series_facts_version`), and reads use the tables only
  when the two match. Never read them without that check, and never write facts without
  bumping the version. Design: docs/decisions/0011-materialized-edgar-series.md.
- Every `sort` before a `unique` in `_pit.py` has a complete key (…, filed, start, val):
  polars sorts are not stable, and an incomplete key made ties depend on input order, so the
  same series could differ between a 300-company read and the full build.
- A fact is usable from `filed + 1 day`; never use `end` (period end) as an availability date.
- Default policy is first-filed per (cik, tag, unit, start, end); across tags, the value known first
  wins (tag priority only breaks ties within a filing date). Restated values only with policy="latest".
- Quarters derived from YTD/annual take the later filing date of their two inputs; TTM the latest of four.
- A filing that reports a period in two currencies keeps the company's reporting currency (the
  one most of its facts for the item are in): USD convenience translations never replace it.
- Per-share TTM never sums quarters across a share-count jump (split) between their filings;
  at fiscal year ends it is the reported annual figure. Loading a per-share item also loads the
  share tags (`build_series(..., shares=)`).
- Concepts with `second_quarter=True` (public float): a 10-K value dated within 10 days of the
  filing's fiscal year end (its latest Assets/StockholdersEquity date) moves back six months,
  source "redated"; 10-Q copies and values dated after the year end are never moved.
- A missing daily index (403/404) is final only for weekends: the SEC answers the same for a
  holiday, an index not posted yet and a throttled request. `sync` keeps such weekdays in
  `index_pending` (state.json) and asks again for `INDEX_RECHECK_DAYS` (7); `sync_through` still
  advances. Never treat a missing weekday index as "no filings" at the first answer.
- A bulk refresh that fails, finds no newer file, or holds under 90% of the stored companies
  (`BulkFileError`, nothing loaded) never replaces the incremental sync: that night's filers (and
  their profiles) are still fetched, and the failure is in `JobResult.failed["bulk"]`.
- One company's document that cannot be fetched or read (`get_json` raises SecError for a 200
  that is not JSON) fails that CIK only: it goes to `retry_ciks` and the sync saves its progress.
- Never send the user's own e-mail to the SEC unless they put it in their config.
- Respect the SEC's 10 requests/second limit (default 8, shared across threads).
- The parse workers use the `spawn` start method (`_ingest._SPAWN`). Never let them fork: the
  parent has used polars' thread pool by then, and a forked child deadlocks in it (Linux's
  default; it hung CI and a forced fork hangs on macOS too).
