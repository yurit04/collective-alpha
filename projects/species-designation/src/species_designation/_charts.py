"""Charts for the notebooks (matplotlib). Frequencies keep one colour each everywhere and
quintiles one step each of a single blue ramp. Signs use the blue/red pair. Every chart sits
next to a table that holds its numbers."""

from __future__ import annotations

import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import polars as pl

from ._grid import FREQUENCIES, QUINTILE_FREQUENCY, QUINTILES, FactorResult

COLORS = {"daily": "#257de0", "weekly": "#f47230", "biweekly": "#00b894"}
QUINTILE_COLORS = dict(zip(QUINTILES, ["#84b9f3", "#519ced", "#257de0", "#1b64be", "#0f4a96"], strict=True))
POSITIVE, NEGATIVE = "#257de0", "#ec4647"
CASES = ("zero", "$1M")   # the cost cases, in display order
INK, MUTED, GRID = "#1f1f1f", "#6b6b6b", "#e6e6e6"


def style() -> None:
    plt.rcParams.update({
        "figure.dpi": 110, "axes.spines.top": False, "axes.spines.right": False,
        "axes.edgecolor": MUTED, "axes.labelcolor": INK, "text.color": INK, "xtick.color": MUTED,
        "ytick.color": MUTED, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
        "axes.titleweight": "bold", "axes.titlesize": 11, "legend.frameon": False, "lines.linewidth": 2,
        "text.parse_math": False,   # "$1M" is money, not mathtext
    })


def _log_axis(ax) -> None:
    ax.set_yscale("log")
    ax.yaxis.set_major_locator(mticker.LogLocator(subs=(1, 1.5, 2, 3, 5, 7)))
    ax.yaxis.set_major_formatter(mticker.FuncFormatter(lambda y, _: f"{y:g}"))
    ax.yaxis.set_minor_formatter(mticker.NullFormatter())


def growth_chart(result: FactorResult, title: str, book: str = "long-short"):
    """Growth of $1 in a book: a column per universe, a row per cost case (zero, then $1M), a
    line per frequency; SPY dashed in grey for the long-only book. Log scale; the values are in
    the tables next to it."""
    g = result.growth(book)
    spy = None
    if book == "long-only":
        spy = result.market.join(g.select("date").unique(), on="date").sort("date").with_columns(
            (1 + pl.col("ret")).cum_prod().alias("spy"))
    universes = sorted(g["universe"].unique().to_list(), reverse=True)
    fig, axes = plt.subplots(2, len(universes), figsize=(15, 7.5), sharey=True, sharex=True)
    for row, case in zip(axes, CASES, strict=True):
        for ax, u in zip(row, universes, strict=True):
            for f in FREQUENCIES:
                s = g.filter((pl.col("universe") == u) & (pl.col("frequency") == f))
                if not s.is_empty():
                    ax.plot(s["date"], s[case], color=COLORS[f], lw=1.4, label=f"{f} rebalancing")
            if spy is not None:
                ax.plot(spy["date"], spy["spy"], color=MUTED, lw=1.2, ls="--", label="SPY")
            ax.axhline(1, color=MUTED, lw=0.8)
            _log_axis(ax)
            ax.set_title(f"top {u:,}, {case} costs")
        row[0].set_ylabel("growth of $1 (log scale)")
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=len(labels), fontsize=10, bbox_to_anchor=(0.5, -0.01))
    fig.suptitle(title, fontweight="bold")
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    return fig


def quintile_chart(result: FactorResult, title: str):
    """Each quintile alone, without costs: growth of $1 (top row, a line per quintile, darker is
    higher), and its return a year minus the average of the five (bottom row, blue above zero,
    red below, labelled)."""
    g = result.quintile_growth()
    t = result.quintile_table().filter(pl.col("costs") == "zero")
    universes = sorted(g["universe"].unique().to_list(), reverse=True)
    fig, axes = plt.subplots(2, len(universes), figsize=(15, 8), gridspec_kw={"height_ratios": [1.3, 1]})
    for i, u in enumerate(universes):
        ax = axes[0][i]
        for k in QUINTILES:
            s = g.filter((pl.col("universe") == u) & (pl.col("quintile") == k))
            ax.plot(s["date"], s["zero"], color=QUINTILE_COLORS[k], lw=1.4, label=f"Q{k}")
        _log_axis(ax)
        ax.set_title(f"top {u:,}: growth of $1 per quintile")
        ax.set_ylabel("growth of $1 (log scale)" if i == 0 else "")
        ax = axes[1][i]
        s = t.filter(pl.col("universe") == u).sort("quintile")
        vals = (s["vs_average"] * 100).to_list()
        bars = ax.bar(s["quintile"], vals, width=0.7, color=[POSITIVE if v >= 0 else NEGATIVE for v in vals])
        for b, v in zip(bars, vals, strict=True):
            ax.annotate(f"{v:+.1f}", (b.get_x() + b.get_width() / 2, v), xytext=(0, 3 if v >= 0 else -3),
                        textcoords="offset points", ha="center", va="bottom" if v >= 0 else "top", fontsize=9)
        ax.axhline(0, color=INK, lw=0.8)
        ax.grid(axis="x", visible=False)
        ax.set_xticks(list(QUINTILES), [f"Q{k}" for k in QUINTILES])
        ax.set_xlabel("quintile (Q5 = the side expected to win)")
        ax.set_ylabel("% a year vs the average of the five" if i == 0 else "")
        ax.set_title(f"top {u:,}: return a year minus the quintiles' average")
        ax.margins(y=0.2)
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=5, fontsize=10, bbox_to_anchor=(0.5, 0.955))
    fig.suptitle(f"{title} (rebalanced {QUINTILE_FREQUENCY}, zero costs)", fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    return fig


def sharpe_chart(table: pl.DataFrame, title: str, reference: tuple[str, float] | None = None):
    """Sharpe ratio per factor (rows) in each universe and frequency, zero costs as a hollow dot
    and $1M costs as a filled one, joined by a line: how much the costs take away. `table`:
    FactorResult.table rows with a `signal` column. `reference` (label, value): a dashed line,
    such as SPY's Sharpe ratio over the same years."""
    factors = table["signal"].unique(maintain_order=True).to_list()
    universes = sorted(table["universe"].unique().to_list(), reverse=True)
    wide = (table.select("signal", "universe", "frequency", "costs", "sharpe")
            .pivot(on="costs", index=["signal", "universe", "frequency"], values="sharpe"))
    fig, axes = plt.subplots(1, len(universes), figsize=(15, 0.42 * len(factors) + 1.6), sharey=True, sharex=True)
    offsets = {f: (i - 1) * 0.24 for i, f in enumerate(FREQUENCIES)}
    for ax, u in zip(axes, universes, strict=True):
        for f in FREQUENCIES:
            s = wide.filter((pl.col("universe") == u) & (pl.col("frequency") == f))
            y = [factors.index(x) + offsets[f] for x in s["signal"]]
            ax.hlines(y, s["zero"], s["$1M"], color=COLORS[f], lw=1.5)
            ax.scatter(s["zero"], y, s=36, facecolor="white", edgecolor=COLORS[f], lw=1.5, zorder=3,
                       label=f"{f}, zero costs")
            ax.scatter(s["$1M"], y, s=36, color=COLORS[f], zorder=3, label=f"{f}, $1M costs")
        ax.axvline(0, color=MUTED, lw=0.8)
        if reference:
            ax.axvline(reference[1], color=INK, lw=1, ls="--")
            ax.annotate(reference[0], (reference[1], 1.0), xycoords=("data", "axes fraction"), xytext=(3, -2),
                        textcoords="offset points", fontsize=9, va="top")
        ax.set_title(f"top {u:,}")
        ax.set_xlabel("Sharpe ratio")
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(range(len(factors)), factors)
    axes[0].invert_yaxis()
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=6, fontsize=9, bbox_to_anchor=(0.5, -0.02))
    fig.suptitle(title, fontweight="bold")
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    return fig
