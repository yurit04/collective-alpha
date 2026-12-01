# finra-sensor-array (core, depends on ocular-implant)

FINRA short interest (twice monthly, from 2017-12-29) and daily off-exchange short sale volume
(from 2009-08-03): free public data, stored as Parquet, keyed by FINRA symbols.
User docs: README.md in this folder. Design: docs/decisions/0006-finra-sensor-array.md.

## Public API (`from finra_sensor_array import ...`)

| Name | Use |
|---|---|
| `FinraStore(root=None, settings=None)` | reads; see below |
| `Ingestor(settings, client=None, today=...)` | `.short_interest(start, end)`, `.short_volume(start, end)`, `.sync()` -> `JobResult` |
| `load_settings(config_file=None, **overrides)` / `Settings` | data_root (`FINRA_DATA_ROOT`), rate limit, workers, sync time |
| `finra_symbols(tickers, dataset)` | Massive tickers -> FINRA symbols: short_interest BRK.B->BRKB, ABRpD->ABRPRD; short_volume BRK.B->BRK/B; other lowercase suffixes unchanged |
| `ConfigError`, `JobResult` | errors / job summaries |

`FinraStore` methods (take `backend="polars"|"pandas"`, `lazy=False`):
- `short_interest(tickers, start, end, date_by="settlement"|"published")`: settlement_date,
  published_date, symbol, issue_name, market, short_interest, previous_short_interest, change,
  change_pct, avg_daily_volume, days_to_cover, split_flag, revision_flag, fetched_at
- `short_volume(tickers, start, end)`: date, symbol, short_volume, short_exempt_volume,
  total_volume (off-exchange), markets, source (CNMS | TRF+ADF | ORF)
- `scan(dataset)`, `status()`
- `tickers` accept Massive-style tickers (BRK.B, ABRpD) or FINRA symbols; None reads everything,
  an empty list nothing (a copy of massive-subspace-stream's `ticker_list`)

CLI: `sensor backfill short-interest|short-volume [--start --end] | sync | status [--json] | show T | service install|remove|status [--json]`.

## Internals (private)

```
_config.py    settings ([finra_sensor_array] in collective.toml, FINRA_DATA_ROOT)
_layout.py    paths, state.json, atomic writes
_client.py    API (POST, paged by 5000 up to Record-Total; without that header, until a short
              page) and CDN (403/404 = no file); shared rate limit, retries
_calendar.py  NYSE business days, si_published() = settlement + 7 business days
_parse.py     API rows / daily files -> tables; facility summing; finra_symbols()
_ingest.py    Ingestor: per-day fetch, one write per year file, state of done/empty days
_store.py     FinraStore
_services.py  launchd plist (com.collective-alpha.sensor.sync)
cli.py        `sensor`
```

Invariants:
- `short_interest`, `short_volume` and `sync` hold the store's writer lock (`Ingestor.writer`,
  ocular-implant): one at a time, a second one raises BusyError (CLI exit 2).
- Point in time: short interest is usable from `published_date`, never `settlement_date`; daily
  short volume from the next trading day.
- Symbols are not identifiers: never join to other data by symbol; go through the security master
  (vinculum).
- A short interest date without data is recorded as empty only after it would surely have been
  published (3 business days later), so an early request never hides a day.
- Short volume days are never "empty": FINRA posts every file but the ADF's (FNRA) for every
  session, even an empty one (checked 2009-2026), and answers 403 for a missing file and a refused
  request alike. A day is done only with all of `required(d)`; the OTC file alone is not a day;
  missing files are asked for again for 3 business days, then fail. A stored day is never
  replaced by an answer reporting fewer markets (`JobResult.kept`).
- Refresh windows count business days (nightly runs skip Sunday and Monday).
- An empty page before Record-Total is reached is an error, never a short answer.
- Short volume = consolidated NMS file (2018-08+) or the sum of FNSQ+FNYX+FNRA before, plus ORF
  (OTC); the consolidated file equals the facility sum (checked).
- Tests are offline (fake client); never hit FINRA in tests.
