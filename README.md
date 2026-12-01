<p align="center"><img src="docs/assets/logo.webp" alt="collective-alpha logo" width="300"></p>

# collective-alpha

[![ci](https://github.com/yurit04/collective-alpha/actions/workflows/ci.yml/badge.svg)](https://github.com/yurit04/collective-alpha/actions/workflows/ci.yml)

Assimilation of multi-asset market data, quantitative signals, and systematic execution algorithms. Resistance to alpha decay is futile.

A personal quant platform for US equities, end to end: market data, SEC fundamentals and FINRA
short data, stored locally and joined point in time; signals; backtests; a factor risk model and
optimizer; and paper execution through Interactive Brokers.

## How it fits together

One [uv](https://docs.astral.sh/uv/) workspace. Reusable **core** packages form a dependency
DAG; **projects** use core packages and never each other.

```mermaid
flowchart LR
    ocular[ocular-implant] --> massive[massive-subspace-stream]
    ocular --> edgar[edgar-cortical-node]
    ocular --> finra[finra-sensor-array]
    massive --> vinculum
    vinculum --> nanoprobe[nanoprobe-array]
    nanoprobe --> tactical[tactical-cube]
    unimatrix --> tactical
    edgar --> vinculum
    finra --> vinculum
    vinculum --> neural[neural-processor]
    neural --> unimatrix[unimatrix-zero]
    unimatrix --> queen[borg-queen]
    unimatrix --> conduit[transwarp-conduit]
    queen --> unicomplex
    conduit --> unicomplex
    nanoprobe --> unicomplex
    vinculum --> adaptation[adaptation-matrix]
    unimatrix --> adaptation
    adaptation --> unicomplex
```

<sub>An arrow points from a package to one that depends on it. Indirect dependencies are left
out; `uv run python tools/check_architecture.py --graph` prints the full graph.</sub>

| Package | CLI | What it does |
|---|---|---|
| [`ocular-implant`](core/ocular-implant/README.md) | | How the CLIs print: aligned tables, frames with numbers in units (14.5B, $3.91T), times in ET, readable `--json`, one logging setup, short errors instead of tracebacks; the writer lock of every store |
| [`massive-subspace-stream`](core/massive-subspace-stream/README.md) | `subspace` | [Massive](https://massive.com) equity data: backfill, live stream, pandas/polars queries, security master |
| [`edgar-cortical-node`](core/edgar-cortical-node/README.md) | `cortical` | SEC EDGAR company facts: point-in-time fundamentals and share counts by CIK |
| [`finra-sensor-array`](core/finra-sensor-array/README.md) | `sensor` | FINRA short interest (from 2017) and daily short sale volume (from 2009) |
| [`vinculum`](core/vinculum/README.md) | `vinculum` | The join: checked CIKs, daily market cap, public float, size universes, fundamentals and short data per security |
| [`neural-processor`](core/neural-processor/README.md) | | ~50 point-in-time signals in seven groups (value, profitability, quality, leverage, growth, price, short interest), transforms and composites |
| [`unimatrix-zero`](core/unimatrix-zero/README.md) | | Daily backtests: returns across successors with delisting exits, portfolio builders, daily engine with lag and costs, analytics |
| [`borg-queen`](core/borg-queen/README.md) | `queen` | Factor risk model (market, sector, style), covariance forecasts, attribution; cost-aware optimizer |
| [`transwarp-conduit`](core/transwarp-conduit/README.md) | `conduit` | Execution through Interactive Brokers: order sheets with limits, paper-first market-on-close orders, journal, reconciliation |
| [`nanoprobe-array`](core/nanoprobe-array/README.md) | `nanoprobe` | Intraday: minute bars resampled on a session clock with gap rules, auction prices, per-bar features, daily intraday summaries since 2003 |
| [`tactical-cube`](core/tactical-cube/README.md) | | Intraday backtests: lagged VWAP and auction fills, participation caps, flat-by times or overnight holds, intraday costs, a look-ahead check |
| [`adaptation-matrix`](core/adaptation-matrix/README.md) | `adapt` | Transaction costs from trades and NBBO quotes: spreads, realized spread and price impact, the close against the quote, by minute and day; an archive measured before a smaller plan loses the data, and the fits behind the backtesters' cost models |
| [`unicomplex`](core/unicomplex/README.md) | `collective` | Orchestration: `collective run`, every nightly sync and build in order under one lock and log (one launchd job, with same-day catch-ups); `collective status`, a read-only freshness report; `collective roots`, where every store lives |

Projects:

- [`subspace-probe`](projects/subspace-probe/README.md): demo notebooks, one folder per core
  package, each using only that package and its dependencies. Outputs are committed, so they
  read on GitHub.
- [`assimilation-trials`](projects/assimilation-trials/README.md): four published intraday
  effects (SPY momentum, overnight vs intraday, opening range breakout, top-500 reversal) run
  through tactical-cube, net of costs.

## Quick start

One script builds everything from nothing, on macOS or Linux / WSL2: packages, stores, every
download, the security master, vinculum, the intraday summaries, the risk model, then the
nightly job (and on macOS the live stream). It takes hours and about 150 GB with minute bars;
every step can be stopped and resumed.

```bash
tools/bootstrap.sh --dry-run       # the steps and commands; runs nothing
tools/bootstrap.sh                 # everything (asks once before the long download)
tools/bootstrap.sh --from edgar    # resume at a step after fixing a failure
tools/reset.sh --dry-run           # what a reset would stop and delete
tools/reset.sh                     # stop every job, delete the stores (asks; keeps the IB journal)
```

A download that ends with a few failed items (one day of thousands, one ticker) is run again,
up to 3 times a minute apart, fetching only what is still missing; Ctrl-C stops the bootstrap at
once and prints the `--from` step to resume with.
`tools/bootstrap.sh --help` and `tools/reset.sh --help` list the options (`--since`,
`--no-minute`, `--no-services`, `--stream`, `--include-journal`, ...). On Linux the bootstrap
installs the systemd user units in `tools/systemd/` (a crontab line on WSL2 without systemd); the
stream runs there only with `--stream`, since Massive allows one websocket per key.

The same by hand:

```bash
uv sync --all-packages
```

Load the data once. These are long downloads, so pick what you need:

```bash
uv run subspace init                 # checks credentials (~/.massive.env) and plan coverage
uv run subspace backfill initial     # reference data, day + minute bars since 2003, REST datasets
uv run cortical init
uv run cortical backfill             # SEC company facts: 1.4 GB, ~10-20 min
uv run cortical profiles             # company profiles and name history: 1.6 GB
uv run sensor backfill short-interest
uv run sensor backfill short-volume  # ~13,000 files, ~3 GB
uv run vinculum build                # the join, ~30 s
uv run nanoprobe build               # intraday summaries from the minute bars, ~30 min
uv run queen build                   # the risk model
```

After that, one nightly run keeps the stores current: `uv run collective service install
--replace` on macOS (one launchd job, Tue-Sat 06:30, replacing the per-package schedules), or the
systemd user timer in `tools/systemd/` on Linux, which starts `tools/nightly_sync.sh`. Both run
`collective run`: every sync, then the vinculum, intraday and risk-model builds, one after
another. Later starts the same day (08:30 to 18:30) re-run only what failed, and a Mac on
battery defers its steps until it is plugged in (decision 0018). The live stream is a separate, always-on service (Massive allows one websocket per key,
so run it on one machine only):

```bash
uv run collective service install --replace     # macOS
uv run subspace service install --only stream   # macOS
tools/bootstrap.sh --only services              # Linux: the timer (add --stream for the stream)
```

One command says whether it all worked:

```bash
uv run collective status
```

From a signal to a backtest:

```python
from neural_processor import Processor, composite
from unimatrix_zero import Engine, quantile_weights

names = ["fcf_yield", "roe", "momentum_12_1"]
sig = composite(Processor().panel(names, start="2012-01-01", top=1000), names, name="score")
bt = Engine().run(quantile_weights(sig, "score", q=0.2))   # long top fifth, short bottom fifth
bt.summary()
```

Paper trading needs IB Gateway logged in to a paper account; see the
[transwarp-conduit README](core/transwarp-conduit/README.md).

## Development

```bash
uv run pytest                                  # offline tests (live API tests: -m live)
uv run ruff check .
uv run python tools/check_architecture.py      # dependency rules, notebooks included
```

CI runs all three on Python 3.12 and 3.13 for every push to `main` and every pull request.

- Design records ("why X over Y") live in [`docs/decisions/`](docs/decisions/).
- Agent guidance lives in [CLAUDE.md](CLAUDE.md); each core package has its own `CLAUDE.md`
  describing its public API. Claude Code skills in [`.claude/skills/`](.claude/skills/) scaffold
  new core packages and projects and explain how to query the data.
