"""Cached grid cells follow the data they were made from."""

from types import SimpleNamespace

import polars as pl
from species_designation import FactorStudy


def test_cached_cells_are_made_again_when_the_stores_were_rebuilt(tmp_path):
    built = {"vinculum": "a", "identity": "a"}
    made = []

    def study():
        store = SimpleNamespace(coverage=lambda: pl.DataFrame({"dataset": ["identity"], "updated_at": [built["identity"]]}))
        status = lambda: {"through": "2026-11-27", "built_at": built["vinculum"]}  # noqa: E731
        return FactorStudy("book_to_market", config={"start": "2020-01-01"}, processor=object(), cache=tmp_path,
                           engine=SimpleNamespace(store=store, vinculum=SimpleNamespace(status=status)))

    def run():
        study()._cached("cell", lambda: made.append(1) or pl.DataFrame({"x": [1]}))
    run()
    run()
    assert len(made) == 1
    for name in built:
        built[name] = "b"
        run()
    assert len(made) == 3
