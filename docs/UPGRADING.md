# Upgrading: manual steps after a `git pull`

Most changes take effect on the next run once you `git pull` (the workspace packages are
installed editable). The ones below also need something done by hand on each machine. Newest
first. Delete an entry once every machine has done it.

## 2026-12-12: re-date the daily and minute bars from 2026-12-07 on
Bars of the Dec 7 to Dec 11 sessions were stored one day early (decision 0021). On each machine
that holds the Massive store:
`uv run subspace backfill history --dataset bars_day --start 2026-12-07 --end 2026-12-11 --force`,
the same with `--dataset bars_minute`, `uv run subspace verify --dataset bars_day --start 2026-12-01 --repair`
(removes the Sunday Dec 6 rows), then `uv run collective run --force` to rebuild the security
master, vinculum, nanoprobe and the risk model. `uv run collective status` then shows no
`catalogued through` or `non-trading days` note.

## 2026-11-30: restart the live stream
The stream keeps running the code it started with. To get the compaction fix (rows stored twice after a
crash), restart it on the machine that runs it. As a launchd service:
`launchctl kickstart -k gui/$(id -u)/com.collective-alpha.subspace.stream`; as a background process:
`uv run subspace stream stop`, then `uv run subspace stream start`.
