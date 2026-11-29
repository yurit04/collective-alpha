"""temporal-vortex: trend following across 20 ETFs at $100k, under the protocol in
configs/protocol.toml (README.md, "Protocol")."""

from ._protocol import CONFIG, DEVIATIONS, GROUPS, PROJECT, basket, group_of, load, month_ends
from ._rules import ALWAYS_ON, RULES, book, signal_table
from ._study import (
    Result,
    Study,
    choose,
    development,
    doubled_costs,
    figures,
    sharpe,
    with_doubled_costs,
)

__all__ = ["ALWAYS_ON", "CONFIG", "DEVIATIONS", "GROUPS", "PROJECT", "RULES", "Result", "Study", "basket", "book", "choose",
           "development", "doubled_costs", "figures", "group_of", "load", "month_ends", "sharpe", "signal_table",
           "with_doubled_costs"]
