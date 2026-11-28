"""species-designation: single-factor quintile books (long-short, long-only, each quintile) at
three rebalance frequencies in three size universes, without costs and with the costs of a $1M
book (README.md)."""

from ._charts import COLORS, growth_chart, quintile_chart, sharpe_chart, style
from ._grid import (
    BOOKS,
    CONFIG,
    FREQUENCIES,
    PROJECT,
    QUINTILE_FREQUENCY,
    QUINTILES,
    FactorResult,
    FactorStudy,
    beta_neutral,
    load,
    percent,
    portfolio,
    quintile_portfolio,
    rebalance_dates,
)

__all__ = ["BOOKS", "COLORS", "CONFIG", "FREQUENCIES", "PROJECT", "QUINTILES", "QUINTILE_FREQUENCY", "FactorResult",
           "FactorStudy", "beta_neutral", "growth_chart", "load", "percent", "portfolio", "quintile_chart", "quintile_portfolio",
           "rebalance_dates", "sharpe_chart", "style"]
