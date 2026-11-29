"""The two forms as borg-queen constraints and the long-only benchmark. Whole shares and IBKR
commission come from unimatrix-zero (re-exported here)."""

from __future__ import annotations

from typing import Any

import polars as pl
from unimatrix_zero import ib_commission, round_to_shares, with_commission

FORMS = ("long_short", "long_only")
__all__ = ["FORMS", "benchmark", "constraints", "ib_commission", "round_to_shares", "with_commission"]


def constraints(protocol: dict[str, Any], form: str):
    """borg_queen.Constraints for a form, from the protocol."""
    from borg_queen import Constraints

    if form == "long_short":
        c = protocol["long_short"]
        return Constraints(gross=c["gross"], target_vol=c["target_vol"], sector_net=c["sector_net"], beta=c["beta"],
                           styles=(("size", c["size"]),), max_weight=c["max_weight"],
                           horizon_days=protocol["alpha"]["horizon_days"])
    if form == "long_only":
        c = protocol["long_only"]
        return Constraints.long_only(max_weight=c["max_weight"], target_vol=c["tracking_error"],
                                     sector_net=c["sector_active"], beta=c["beta_active"],
                                     styles=(("size", c["size_active"]),), horizon_days=protocol["alpha"]["horizon_days"])
    raise ValueError(f"form must be one of {FORMS}")


def benchmark(panel: pl.DataFrame, top: int) -> pl.DataFrame:
    """Per date, the `top` largest names of the panel by issuer market cap, cap weighted:
    date, security_id, weight."""
    p = panel.filter(pl.col("issuer_market_cap").is_not_null() & (pl.col("issuer_market_cap") > 0))
    p = p.with_columns(pl.col("issuer_market_cap").rank("ordinal", descending=True).over("date").alias("__r"))
    p = p.filter(pl.col("__r") <= top)
    return p.select("date", "security_id",
                    (pl.col("issuer_market_cap") / pl.col("issuer_market_cap").sum().over("date")).alias("weight")
                    ).sort("date", "security_id")
