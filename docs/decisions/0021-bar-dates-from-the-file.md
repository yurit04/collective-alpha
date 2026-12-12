# 0021: a bar's date is the trading day of its file

Date: 2026-12-12. Status: accepted.

## Problem
From the 2026-12-07 session on, Massive starts each trading day's flat files at 21:00 ET the
evening before, with the overnight session. The day bar's `window_start` moved from 00:00 ET of the day to
21:00 ET of the previous calendar day, and the minute files open with three hours of the
previous evening. We dated every bar by its timestamp in ET, so each session from Dec 7 to Dec 11 was
stored one day early (the Dec 7 session under Sunday Dec 6). The sync still catalogued
the file's day, so the catalogue claimed Dec 11 while no row carried it. Every job reported
success; vinculum, nanoprobe and the risk model were built on the shifted days, and only their
"one day behind" status gave it away.

## Decision
- **`date` is the file's trading day** (`read_bars_csv(path, day)`), never derived from the
  timestamp. Each flat file is one session, so this holds whatever hour Massive starts it at.
  Timestamps are unchanged (UTC bar start).
- **Overnight minutes belong to the next trading day, as extended hours.** `session="regular"`
  already joins on `date` and keeps exchange hours, so they stay out of it (and of nanoprobe's
  bar clock); `session="extended"` includes them. Day-bar OHLCV is still the regular session's
  (its open is the 09:30 open).
- **The daily bars are checked by their rows, not the catalogue.** `collective status` reads the
  dates of the last two weeks of daily bars: a date on no trading day, or rows ending before the
  catalogue's last day, is stale and names `subspace verify --dataset bars_day --repair`.
  `verify` reports such dates as `stray` and `--repair` deletes them.

## Consequences
Live stream rows are still dated by their ET calendar day, so an overnight live bar sits under
the evening's date. They are pruned once the official files exist and are only read for days
without them, so this is left as is.
