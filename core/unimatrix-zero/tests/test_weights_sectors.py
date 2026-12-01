"""Sector-neutral books with sectors that cannot have two legs."""

from datetime import date

import polars as pl
import pytest
from unimatrix_zero import quantile_weights, rank_weights

DAY = date(2024, 1, 31)


def panel(sectors: str, caps=None) -> pl.DataFrame:
    n = len(sectors)
    return pl.DataFrame({"date": [DAY] * n, "security_id": [f"S{i}" for i in range(n)], "sector": list(sectors),
                         "s": [float(i) for i in range(n)], "issuer_market_cap": caps or [1.0] * n})


def by_sector(w: pl.DataFrame) -> dict:
    return dict(w.group_by("sector").agg(pl.col("weight").sum().round(9)).iter_rows())


@pytest.mark.parametrize("build", [lambda p: quantile_weights(p, "s", q=0.5, sector_neutral=True, direction=1),
                                   lambda p: rank_weights(p, "s", sector_neutral=True, direction=1)])
def test_a_sector_of_one_name_is_left_out(build):
    w = build(panel("xxyxx"))                             # y used to be short only (or to crash the ranks)
    assert by_sector(w) == {"x": 0.0}
    assert w.filter(pl.col("weight") > 0)["weight"].sum() == pytest.approx(1)


def test_a_name_on_the_edge_is_in_neither_leg():
    """Five names at q=0.1: the lowest sits exactly on the edge and used to be a short without a long."""
    assert by_sector(quantile_weights(panel("xxxxx" + "y" * 20), "s", q=0.1, sector_neutral=True, direction=1)) == {"y": 0.0}
    w = quantile_weights(panel("xxx"), "s", q=0.5, direction=1)
    assert sorted(w["weight"]) == [-1.0, 1.0]             # the median is neither


def test_a_sector_leg_without_caps_does_not_empty_the_book():
    w = quantile_weights(panel("xxxxyy", [1.0, 2.0, 3.0, 4.0, None, None]), "s", q=0.5, weighting="cap",
                         sector_neutral=True, direction=1)
    assert by_sector(w) == {"x": 0.0} and w.height == 4


def test_long_only_sector_books_keep_sectors_with_one_leg():
    w = quantile_weights(panel("xxxxyyyy"), "s", q=0.25, long_short=False, sector_neutral=True, direction=1)
    assert by_sector(w) == {"x": 0.5, "y": 0.5}
