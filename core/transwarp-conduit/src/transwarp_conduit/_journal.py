"""Append-only record of order sheets, submitted orders, fills and events under the data root.
Never edited by hand; nothing in it is ever deleted by this package."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import polars as pl

from ._broker import FILLS, ORDERS

SUBMITTED = {**ORDERS, "sheet_id": pl.String, "account": pl.String, "submitted_at": pl.Datetime("us", "UTC")}


class Journal:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.sheets = self.root / "sheets"
        self.orders_path = self.root / "orders.parquet"
        self.fills_path = self.root / "fills.parquet"
        self.events_path = self.root / "events.jsonl"

    def _write(self, df: pl.DataFrame, path: Path) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        df.write_parquet(tmp)
        tmp.replace(path)

    def event(self, kind: str, **detail) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self.events_path.open("a") as f:
            f.write(json.dumps({"time": datetime.now(UTC).isoformat(), "event": kind, **detail}, default=str) + "\n")

    def events(self) -> list[dict]:
        if not self.events_path.exists():
            return []
        return [json.loads(line) for line in self.events_path.read_text().splitlines() if line.strip()]

    def submitted(self) -> pl.DataFrame:
        return pl.read_parquet(self.orders_path) if self.orders_path.exists() else pl.DataFrame(schema=SUBMITTED)

    def record_orders(self, placed: pl.DataFrame, sheet_id: str, account: str) -> None:
        rows = placed.with_columns(pl.lit(sheet_id).alias("sheet_id"), pl.lit(account).alias("account"),
                                   pl.lit(datetime.now(UTC)).cast(SUBMITTED["submitted_at"]).alias("submitted_at"))
        self._write(pl.concat([self.submitted(), rows.select(list(SUBMITTED)).cast(SUBMITTED)]), self.orders_path)

    def executions(self) -> pl.DataFrame:
        """Every execution journaled, those IB has corrected since included."""
        return pl.read_parquet(self.fills_path) if self.fills_path.exists() else pl.DataFrame(schema=FILLS)

    def fills(self) -> pl.DataFrame:
        """The executions that count. IB corrects one by reporting it again under the same id with
        the next number at its end (...01.01, then ...01.02): the last one stands."""
        base, n = pl.col("exec_id").str.replace(r"\.\d+$", ""), pl.col("exec_id").str.extract(r"\.(\d+)$").cast(pl.Int64)
        return self.executions().filter(n.is_null() | (n == n.max().over("account", base)))

    def record_fills(self, fills: pl.DataFrame) -> int:
        """Add executions not seen before (by exec_id), and the commission of those first seen
        without one (IB reports it after the execution). Returns how many were new."""
        old, fills = self.executions(), fills.select(list(FILLS)).cast(FILLS)
        new = fills.filter(~pl.col("exec_id").is_in(old["exec_id"].to_list()))
        late = fills.filter(pl.col("commission").is_not_null()).unique("exec_id", keep="last")
        known = old.join(late.select("exec_id", pl.col("commission").alias("__late")), on="exec_id", how="left",
                         maintain_order="left")
        known = known.with_columns(pl.coalesce("commission", "__late").alias("commission")).drop("__late")
        if new.height or not known.equals(old):
            self._write(pl.concat([known, new]).sort("time"), self.fills_path)
        return new.height

    def sheet_ids(self) -> list[str]:
        """The saved sheets, oldest first by creation time (an id is a date and a hash, so names do
        not order the sheets of one day)."""
        found = []
        for p in self.sheets.glob("*/sheet.json"):
            found.append((datetime.fromisoformat(json.loads(p.read_text())["created_at"]), p.parent.name))
        return [name for _, name in sorted(found)]

    def started(self) -> set[str]:
        """Sheets whose orders began to be sent (journaled before the first one goes out)."""
        return {e["sheet_id"] for e in self.events() if e["event"] == "submitting"}

    def traded_con_ids(self) -> set[int]:
        """Contracts of journaled orders."""
        return set(self.submitted()["con_id"].drop_nulls().to_list())

    def traded_contracts(self) -> dict[int, str]:
        """con_id -> security_id of everything this package has ordered, from the sheets that
        began to be sent: a crash or a lost connection can leave orders at the broker that were
        never journaled."""
        out: dict[int, str] = {}
        for sheet_id in sorted(self.started()):
            path = self.sheets / sheet_id / "orders.parquet"
            if path.exists():
                o = pl.read_parquet(path, columns=["con_id", "security_id", "status"])
                out.update(o.filter((pl.col("status") == "send") & pl.col("con_id").is_not_null())
                           .select("con_id", "security_id").iter_rows())
        return out
