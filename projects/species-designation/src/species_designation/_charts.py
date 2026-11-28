"""Charts for the notebooks (matplotlib). Frequencies keep one colour each everywhere; line
style separates the cost cases, so colour is never the only cue."""

from __future__ import annotations

import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import polars as pl

from ._grid import FREQUENCIES, FactorResult

COLORS = {"daily": "#257de0", "weekly": "#f47230", "biweekly": "#00b894"}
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


def growth_chart(result: FactorResult, title: str):
    """Growth of $1 in the long-short book: a column per universe, a row per cost case (zero,
    then $1M), a line per frequency. Log scale; the values are in the tables above it."""
    g = result.growth()
    universes = sorted(g["universe"].unique().to_list(), reverse=True)
    fig, axes = plt.subplots(2, len(universes), figsize=(15, 7.5), sharey=True, sharex=True)
    for row, case in zip(axes, CASES, strict=True):
        for ax, u in zip(row, universes, strict=True):
            for f in FREQUENCIES:
                s = g.filter((pl.col("universe") == u) & (pl.col("frequency") == f))
                if not s.is_empty():
                    ax.plot(s["date"], s[case], color=COLORS[f], lw=1.4, label=f)
            ax.axhline(1, color=MUTED, lw=0.8)
            _log_axis(ax)
            ax.set_title(f"top {u:,}, {case} costs")
        row[0].set_ylabel("growth of $1 (log scale)")
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, [f"{lab} rebalancing" for lab in labels], loc="lower center", ncol=3, fontsize=10,
               bbox_to_anchor=(0.5, -0.01))
    fig.suptitle(title, fontweight="bold")
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    return fig


def sharpe_chart(table: pl.DataFrame, title: str):
    """Sharpe ratio per factor (rows) in each universe and frequency, zero costs as a hollow dot
    and $1M costs as a filled one, joined by a line: how much the costs take away."""
    factors = table["signal"].unique(maintain_order=True).to_list()
    universes = sorted(table["universe"].unique().to_list(), reverse=True)
    fig, axes = plt.subplots(1, len(universes), figsize=(15, 0.42 * len(factors) + 1.6), sharey=True, sharex=True)
    offsets = {f: (i - 1) * 0.24 for i, f in enumerate(FREQUENCIES)}
    for ax, u in zip(axes, universes, strict=True):
        for f in FREQUENCIES:
            s = table.filter((pl.col("universe") == u) & (pl.col("frequency") == f))
            y = [factors.index(x) + offsets[f] for x in s["signal"]]
            ax.hlines(y, s["sharpe_zero"], s["sharpe_1m"], color=COLORS[f], lw=1.5)
            ax.scatter(s["sharpe_zero"], y, s=36, facecolor="white", edgecolor=COLORS[f], lw=1.5, zorder=3,
                       label=f"{f}, zero costs")
            ax.scatter(s["sharpe_1m"], y, s=36, color=COLORS[f], zorder=3, label=f"{f}, $1M costs")
        ax.axvline(0, color=MUTED, lw=0.8)
        ax.set_title(f"top {u:,}")
        ax.set_xlabel("Sharpe ratio of the long-short book")
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(range(len(factors)), factors)
    axes[0].invert_yaxis()
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=6, fontsize=9, bbox_to_anchor=(0.5, -0.02))
    fig.suptitle(title, fontweight="bold")
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    return fig
