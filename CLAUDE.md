# collective-alpha

Personal quant research, backtesting and execution platform (Borg-themed). One
uv workspace: reusable **core** packages plus independent **projects**.

## Layout

```
core/<package>/        reusable building blocks (src layout, own tests, own CLAUDE.md)
projects/<project>/    research / strategies; consume core packages only
projects/subspace-probe/notebooks/<core-package>/   demo notebooks, one folder per core module (rule 6)
tools/check_architecture.py   enforces the dependency rules below
tools/bootstrap.sh, reset.sh  build everything from nothing / stop all jobs and delete the stores (macOS, Linux, WSL2)
tools/nightly_sync.sh, systemd/   the nightly run on Linux (systemd user units installed by bootstrap.sh)
tools/windows/wsl-keepalive.ps1   WSL2: Windows logon task that keeps WSL up for the nightly run (bootstrap.sh installs, reset.sh removes)
tests/                 repo-level tests (architecture rules, dry runs of bootstrap.sh and reset.sh)
.github/workflows/ci.yml      lint, dependency rules and offline tests on push and pull request (3.12, 3.13)
docs/decisions/        short design records: why X over Y
docs/UPGRADING.md      manual steps a machine needs after a `git pull` (reinstall a job, ...); add one when a change needs it
.claude/skills/        new-core-module, new-project, query-market-data
```

## Dependency rules (enforced)

1. Core packages may depend on other core packages; the graph must stay acyclic.
2. Projects depend on core packages only.
3. A project never depends on another project.
4. Core never depends on a project.
5. Import another workspace package only if your `pyproject.toml` declares it, and only
   its public API (names exported from its top-level `__init__`). Modules starting with
   `_` are private.
6. Demo notebooks live in `projects/subspace-probe/notebooks/<core-package>/`, one folder per
   core package. A notebook there shows that package and may use only it, the packages it
   declares as dependencies, and the project's own helpers. Outputs are committed (the
   notebooks are read on GitHub); never strip them.

`python tools/check_architecture.py` checks all of this, notebooks included (also run by pytest
and by a Claude Code hook after every edit). `--graph` prints the current graph.

Current core graph:

| Package | Purpose | Depends on |
|---|---|---|
| `ocular-implant` | How the CLIs print: aligned tables, Polars frames without shape/type rows, numbers with separators and units, ET times, the `--json` layout, one logging setup, short errors instead of tracebacks; the writer lock of every store | nothing in repo |
| `massive-subspace-stream` | Massive market data: backfill, live stream, queries, security master | ocular-implant |
| `edgar-cortical-node` | SEC EDGAR company facts: point-in-time fundamentals (31 items) and share counts by CIK | ocular-implant |
| `finra-sensor-array` | FINRA short interest (from 2017-12) and daily short sale volume (from 2009-08), with publication dates | ocular-implant |
| `vinculum` | Massive x EDGAR x FINRA join: checked CIKs, successors, market cap, public float, size universes, fundamentals and short data per security | massive-subspace-stream, edgar-cortical-node, finra-sensor-array, ocular-implant |
| `neural-processor` | Point-in-time signals per security (value, profitability, quality, leverage, growth, price, short interest), per-date transforms and composites | vinculum, edgar-cortical-node, massive-subspace-stream |
| `unimatrix-zero` | Daily backtests: returns across successors with delisting exits, portfolio builders, daily engine with lag and costs, analytics, deflated Sharpe, whole shares and IBKR commission for small books | neural-processor, vinculum, massive-subspace-stream |
| `borg-queen` | Risk model: market, sector and style factors, daily factor returns, EWMA covariance with regime adjustment, specific risk, forecasts, attribution; cost-aware optimizer (cvxpy) and rebalance loop | unimatrix-zero, neural-processor, vinculum, massive-subspace-stream, ocular-implant |
| `transwarp-conduit` | Execution through Interactive Brokers: IB contract mapping, order sheets with limits, paper-first MOC orders, journal, reconciliation | unimatrix-zero, massive-subspace-stream, ocular-implant |
| `nanoprobe-array` | Intraday: regular-session bar clock, minute bars resampled with gap rules, auction prices, per-bar features, daily intraday summaries store | massive-subspace-stream, vinculum, ocular-implant |
| `tactical-cube` | Intraday backtests: decisions at bar ends, lagged VWAP or auction fills, participation caps, flat-by times or overnight holds, intraday costs, look-ahead check; daily output in unimatrix-zero's format | nanoprobe-array, unimatrix-zero, vinculum |
| `adaptation-matrix` | Transaction costs from trades and NBBO quotes, measured on a schedule of days before the plan loses them: quoted, effective and realized half-spreads, price impact, the close against the quote, minute quotes and signed flow, matched trades of the largest names (an archive); `adapt calibrate` fits the cost models on them (unimatrix-zero's `SPREAD_FIT`, tactical-cube's time-of-day profile) | massive-subspace-stream, vinculum, unimatrix-zero, ocular-implant |
| `unicomplex` | Orchestration: `collective run`, every nightly sync and build in order under one lock and log (one launchd job, with same-day catch-ups of failed steps and no steps on battery); `collective status`, a read-only freshness report over the data stores; `collective roots`, every store's root (read by tools/bootstrap.sh and reset.sh) | massive-subspace-stream, edgar-cortical-node, finra-sensor-array, vinculum, nanoprobe-array, borg-queen, transwarp-conduit, adaptation-matrix, ocular-implant |

Planned (not built):
`transwarp-conduit` phases 2-3 (comparing paper fills with the fitted costs, live).

## Commands

```bash
uv sync --all-packages                 # install every workspace package
uv run pytest                          # offline tests (live API tests: uv run pytest -m live)
uv run ruff check .                    # lint
uv run python tools/check_architecture.py
uv run subspace --help                 # data CLI (see core/massive-subspace-stream/README.md)
uv run cortical --help                 # SEC EDGAR CLI (see core/edgar-cortical-node/README.md)
uv run vinculum --help                 # market cap / universes (see core/vinculum/README.md)
uv run sensor --help                   # FINRA short data (see core/finra-sensor-array/README.md)
uv run queen --help                    # risk model (see core/borg-queen/README.md)
uv run conduit --help                  # IB execution (see core/transwarp-conduit/README.md)
uv run nanoprobe --help                # intraday bars, features, daily intraday summaries (core/nanoprobe-array/README.md)
uv run adapt plan                      # cost measurement days and download size (core/adaptation-matrix/README.md)
uv run adapt calibrate                 # refit the cost models on the archive; says whether SPREAD_FIT still matches
uv run collective status               # are the stores as fresh as the schedule allows? (core/unicomplex/README.md)
uv run collective run --dry-run        # the nightly steps in order (`run` runs them; `runs` shows history)
uv run collective roots                # where every store lives (as each package resolves it)
tools/bootstrap.sh --dry-run           # fresh machine: every download and build, then the jobs
tools/reset.sh --dry-run               # what a reset would stop and delete
```

## Market data

- Data root: `~/market_data/massive` (override: `SUBSPACE_DATA_ROOT` or `collective.toml`).
- Read data through `massive_subspace_stream.Store`, never by globbing Parquet paths
  in project code. See `.claude/skills/query-market-data/SKILL.md`.
- The Massive plan is the `plan` setting (`starter`, `developer` or `advanced`). Downloads,
  the stream and refreshes follow it. Never work around a plan limit by changing endpoints.
- Bars are stored unadjusted. Pass `adjust="splits"` or `adjust="all"` when a
  study needs continuous prices.
- Market cap, size universes and fundamentals per security come from `vinculum.Vinculum`;
  never join EDGAR to Massive by ticker.

## Safety rules for agents

- Credentials live in environment variables / `~/.massive.env`. Never print, log, or commit
  them, and never put them in `collective.toml` (the code rejects that).
- Do not delete anything under the data root without asking. `tools/reset.sh` deletes every store:
  run it only with `--dry-run` unless the user asks for a reset in so many words. Never pass
  `--include-archive`: the adaptation-matrix store cannot be rebuilt once the plan lacks trades
  and quotes.
- Ask before starting long or large jobs: `backfill initial`, minute-bar history, any
  `trades`/`quotes` download without `--symbols` (3–9 GB per day), `cortical backfill` /
  `cortical profiles` (1.4 / 1.6 GB), `sensor backfill short-volume` (~13,000 files, ~3 GB),
  `adapt run` (trades and quotes, ~14 GB a day downloaded; the full schedule ~2.6 TB, ~2 days),
  `service install` (any package, including `collective service install`), `collective run`
  (the whole nightly sequence, about 15 minutes) or `tools/bootstrap.sh` without `--dry-run`
  (all of the above, hours and ~150 GB).
- Only one websocket connection per API key: use the stream service, don't open another.
- Orders (transwarp-conduit): `conduit status`, `contracts`, `plan`, `show`, `orders`, `fills` and
  `reconcile` only read. Never run `submit`, `cancel` or `cancel-all` (or the same `Conduit`
  methods) without the user's explicit go-ahead for that sheet, and never pass `--live` or set
  `live = true` unless the user asks for live trading in so many words.

## Conventions

- Python 3.12+, src layout, hatchling build, ruff (line length 100).
- Tests must run offline; mark real-API tests `@pytest.mark.live`.
- Every core package has a `CLAUDE.md` describing its public API, so other packages
  never need to read its internals.
- Record notable design choices in `docs/decisions/NNNN-title.md`.

## CLI output

Every CLI prints through `ocular-implant` (declare it; API in `core/ocular-implant/CLAUDE.md`,
why in `docs/decisions/0019-ocular-implant.md`). Never format by hand what it already does.

- **For people by default.** Labelled lines (`table(rows, terminal_width())`) or a frame through
  `frame_text(df, width=terminal_width())`; never `print(df)`, a dict or raw JSON. Say it in
  words: "none yet (`nanoprobe build`)" rather than 0 or null, and name the command that fixes
  a problem in the row that shows it.
- **`--json` for the data**: the dict or rows the Python method returns, through `json_text`.
  Output a script reads keeps a fixed format of its own (`collective roots --tsv`).
- **Times on screen in ET** (`et_time`, to the minute); stores and `--json` keep UTC. Numbers
  through `count`, `compact` (`money=` columns get `$`), `size`, `duration`.
- **Wrap only on a terminal**: pass `terminal_width()`, which is None when piped (one line per row).
- **A job ends with a short report** of what it did (rows, days, sizes, time) or the store's
  status rows, not its result object. Checks print through `check_text` and exit 1 on a failure.
- **Errors, never tracebacks, for what the user typed or what is not there yet**: every date
  option or argument gets `callback=day_option` (usage error, exit 2); a store not built, an
  unknown ticker or CIK, or a day without data is `fail("what was not found; what to run or
  pass instead")` (exit 1). Fix a crash on empty data where the data is wrong (an empty read
  keeps its columns), not with a `try` around it. Bugs still raise.
- **Logging**: `setup_logging(package, verbose, log_file=...)` in the app callback; log lines
  for progress (stderr), `typer.echo` for the result (stdout).
- **`service status`** goes through `launchctl`, `job_state`, `job_schedule` and `job_rows`.
- **Tests**: `CliRunner` on a tmp root; assert on lines and on the parsed `--json`.
  `tests/test_shared_helpers.py` checks that every CLI logs through `setup_logging`, every date
  parameter has `day_option` and none keeps its own `_fail`.
