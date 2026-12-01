# Upgrading: manual steps after a `git pull`

Most changes take effect on the next run once you `git pull` (the workspace packages are
installed editable). The ones below also need something done by hand on each machine. Newest
first. Delete an entry once every machine has done it.

## 2026-11-30: restart the live stream
The stream keeps running the code it started with. To get the compaction fix (rows stored twice after a
crash), restart it on the machine that runs it. As a launchd service:
`launchctl kickstart -k gui/$(id -u)/com.collective-alpha.subspace.stream`; as a background process:
`uv run subspace stream stop`, then `uv run subspace stream start`.
