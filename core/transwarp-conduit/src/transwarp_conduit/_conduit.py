"""Conduit: the workflow. plan (dry run, saved) -> submit (checks, then orders) -> fills ->
reconcile. Reads use a read-only broker connection; only submit and cancel open a writable one."""

from __future__ import annotations

import hashlib
import logging
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import polars as pl
from ocular_implant import WriterLock, exclusive

from ._broker import Broker, OrderRequest, PlacementError
from ._config import ConduitError, ConduitSettings, is_paper, load_settings, mask
from ._contracts import OK, ContractBook, ib_symbol
from ._journal import Journal
from ._orders import OrderSheet, make_orders, positions_hash

log = logging.getLogger("transwarp_conduit")
NY = ZoneInfo("America/New_York")
OPEN_STATES = ("PendingSubmit", "ApiPending", "PreSubmitted", "Submitted", "PendingCancel")
MARKET_LOOKBACK_DAYS = 120       # calendar days of returns for ADV (21 days) and vol (63 days)


def _day(d: Any) -> date | None:
    """None, a date, a datetime (its date) or an ISO string -> date. Every package has this same
    copy (tests/test_shared_helpers.py checks they agree)."""
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    return date.fromisoformat(str(d)[:10])


class Conduit:
    """broker: a Broker to use for everything (tests, SimBroker rehearsals); None connects to IB
    with the settings (read-only unless sending or cancelling orders)."""

    def __init__(self, settings: ConduitSettings | None = None, broker: Broker | None = None, store=None,
                 engine=None, costs=None, clock=None):
        self.s = settings or load_settings()
        self.root = self.s.data_root()
        self.journal = Journal(self.root)
        self.writer = WriterLock(self.root)          # one submit (or fills sync) at a time
        self.book = ContractBook(self.root, store, self.s.contract_max_age_days)
        self._broker, self._store, self._engine, self.costs = broker, store, engine, costs
        self._clock = clock or (lambda: datetime.now(UTC))

    # ------------------------------------------------------------------ plumbing
    @property
    def store(self):
        if self._store is None:
            from massive_subspace_stream import Store

            self._store = Store()
        return self._store

    @property
    def engine(self):
        if self._engine is None:
            from unimatrix_zero import Engine

            self._engine = Engine(store=self.store)
        return self._engine

    @contextmanager
    def session(self, write: bool = False):
        if self._broker is not None:
            yield self._broker
            return
        from ._ib import IBBroker

        b = IBBroker(self.s, readonly=not write)
        try:
            yield b
        finally:
            b.close()

    def now(self) -> datetime:
        return self._clock()

    def today(self) -> date:
        return self.now().astimezone(NY).date()

    # ------------------------------------------------------------------ reads
    def status(self) -> dict:
        with self.session() as b:
            acct, a = b.account_id(), b.account()
            pos, orders = b.positions(), b.orders()
        mine = orders.filter(pl.col("order_ref").is_not_null() & pl.col("status").is_in(OPEN_STATES))
        sheets = self.journal.sheet_ids()
        return {"account": mask(acct), "paper": is_paper(acct), "port": self.s.port,
                "net_liquidation": a.get("net_liquidation"), "cash": a.get("cash"),
                "gross_position_value": a.get("gross_position_value"), "positions": pos.height,
                "open_conduit_orders": mine.height, "capital_setting": self.s.capital,
                "last_sheet": sheets[-1] if sheets else None, "data_root": str(self.root)}

    def _classify(self, positions: pl.DataFrame, target_ids: set[str]) -> tuple[pl.DataFrame, pl.DataFrame]:
        """Split positions into managed (security_id, con_id, shares) and unmanaged ones. A
        position is managed if its security is a target or this package has ordered it before,
        under this contract or another one."""
        contracts = self.journal.traded_contracts()
        sid = {**contracts, **self.book.by_con_id()}
        traded, traded_ids = self.journal.traded_con_ids(), set(contracts.values())
        p = positions.with_columns(pl.col("con_id").replace_strict(sid, default=None, return_dtype=pl.String)
                                   .alias("security_id"))
        managed = p.filter((pl.col("security_id").is_in(list(target_ids | traded_ids)) | pl.col("con_id").is_in(list(traded)))
                           & pl.col("security_id").is_not_null())
        return managed.select("security_id", "con_id", "shares"), p.join(managed.select("con_id"), on="con_id", how="anti")

    def _recognize(self, positions: pl.DataFrame, target_ids: set[str], on: date, broker: Broker) -> None:
        """Positions under contracts not seen before whose symbol is a target's or one this
        package has traded: ask IB for that security's contract again, so a stock that got a new
        contract id (a reverse split, a new CUSIP) is still known. The check is ContractBook's:
        another company under the symbol stays unknown."""
        contracts = self.journal.traded_contracts()
        known = {**contracts, **self.book.by_con_id()}
        new = set(positions.filter(~pl.col("con_id").is_in(list(known)))["symbol"].to_list())
        ids = target_ids | set(contracts.values())
        if not new or not ids:
            return
        cached = self.book.cached().select("security_id", "ib_symbol")
        names = {*self.book.identities(sorted(ids), on).select("security_id", "ticker").iter_rows()}
        symbols = {*cached.iter_rows(), *((s, ib_symbol(t)) for s, t in names if t)}
        ask = sorted({s for s, sym in symbols if s in ids and sym in new})
        if ask:
            self.book.resolve(ask, on, broker, refresh=True)

    def closed_through(self) -> date:
        """The newest day whose close has happened at now(): today once its session has closed,
        otherwise the day before (prices never come from a close still to come)."""
        today = self.today()
        close = self._close(today)
        return today if close is not None and self.now() >= close else today - timedelta(days=1)

    def market(self, ids: list[str], on: date) -> pl.DataFrame:
        """security_id, price (last raw close on or before `on`, and never after
        `closed_through()`: a plan made during the session uses the previous close even when the
        clock is fixed or the store already holds the day), adv, vol, price_date, split_factor.

        The price is in today's shares, as the broker's positions are: splits after price_date,
        up to today (the day orders go out, whatever `on` is), are applied to it. split_factor is
        their product (1.0: none); null, and the price with it, when a ratio is unusable."""
        on = min(on, self.closed_through())
        r = self.engine.returns(ids, on - timedelta(days=MARKET_LOOKBACK_DAYS), on)
        r = r.filter(pl.col("raw_close").is_not_null()).sort("date")
        m = r.group_by("security_id").agg(pl.col("raw_close").last().alias("price"), pl.col("adv").last(),
                                          pl.col("vol").last(), pl.col("date").last().alias("price_date"))
        ok = (pl.col("split_from") > 0) & (pl.col("split_to") > 0)
        f = (self.store.security_actions("splits").join(m.select("security_id", "price_date"), on="security_id")
             .filter((pl.col("execution_date") > pl.col("price_date")) & (pl.col("execution_date") <= self.today()))
             .group_by("security_id").agg(
                 pl.when(ok.fill_null(False).all()).then((pl.col("split_from") / pl.col("split_to")).product())
                 .alias("split_factor"), pl.lit(True).alias("__split")))
        m = m.join(f, on="security_id", how="left").with_columns(
            pl.when(pl.col("__split").is_null()).then(1.0).otherwise(pl.col("split_factor")).alias("split_factor"))
        return m.with_columns(pl.col("price") * pl.col("split_factor")).drop("__split")

    def holdings(self) -> pl.DataFrame:
        """Managed positions as weights of capital (security_id, weight): the current book for
        borg_queen.Optimizer.solve(w0=...)."""
        with self.session() as b:
            a, pos = b.account(), b.positions()
            self._recognize(pos, set(), self.today(), b)
        cap = self.s.capital or a["net_liquidation"]
        managed, _ = self._classify(pos, set())
        if managed.is_empty():
            return pl.DataFrame(schema={"security_id": pl.String, "weight": pl.Float64})
        m = self.market(managed["security_id"].to_list(), self.today())
        return managed.join(m, on="security_id", how="left").select(
            "security_id", (pl.col("shares") * pl.col("price") / cap).alias("weight"))

    # ------------------------------------------------------------------ plan
    def plan(self, targets: pl.DataFrame, on: Any = None, capital: float | None = None, refresh_contracts: bool = False,
             drop_blocked: bool = False, check_borrow: bool = True) -> OrderSheet:
        """Dry run: target weights (security_id, weight; a date column, if any, must hold one
        date) -> an OrderSheet, saved under the data root. Nothing is sent."""
        if "date" in targets.columns and targets["date"].n_unique() > 1:
            raise ConduitError("targets hold several dates; pass one rebalance")
        on = _day(on) or self.today()
        dated = _day(targets["date"][0]) if "date" in targets.columns and targets.height else None
        targets = targets.filter(pl.col("weight").is_not_null() & (pl.col("weight") != 0))
        tids = set(targets["security_id"].to_list())
        with self.session() as b:
            acct, a, pos = b.account_id(), b.account(), b.positions()
            self._recognize(pos, tids, on, b)
            contracts = self.book.resolve(sorted(tids), on, b, refresh=refresh_contracts)
            managed, unmanaged = self._classify(pos, tids)
            extra = sorted(set(managed["security_id"].to_list()) - tids)
            if extra:
                contracts = pl.concat([contracts, self.book.resolve(extra, on, b)])
            cap = capital or self.s.capital or a["net_liquidation"]
            if not cap or cap <= 0:
                raise ConduitError("no capital: the account reports no net liquidation value")
            mkt = self.market(sorted(tids | set(extra)), on)
            short_ids = []
            if check_borrow:
                neg = targets.filter(pl.col("weight") < 0)["security_id"].to_list()
                short_ids = contracts.filter(pl.col("security_id").is_in(neg) & pl.col("status").is_in(OK)
                                             )["con_id"].drop_nulls().to_list()
            shortable = b.shortable(short_ids) if short_ids else {}
        orders, issues, warnings = make_orders(targets, managed, contracts, mkt, cap, self.s.limits, self.costs,
                                               shortable, drop_blocked)
        if cap > a["net_liquidation"] * 1.0001:
            warnings.append(f"capital {cap:,.0f} is above the account's net liquidation {a['net_liquidation']:,.0f}")
        stale = mkt.filter(pl.col("price_date") < mkt["price_date"].max())
        if stale.height:
            warnings.append(f"{stale.height} name(s) priced from an older close than {mkt['price_date'].max()}")
        # All prices can be equally old (the nightly update did not run): compare with the calendar.
        prior = self.store.sessions(on - timedelta(days=MARKET_LOOKBACK_DAYS), on - timedelta(days=1))
        if mkt.height and prior.height and mkt["price_date"].max() < prior["date"].max():
            warnings.append(f"newest price is from {mkt['price_date'].max()}, before the last session "
                            f"{prior['date'].max()} ahead of {on}: is the market data up to date?")
        if dated and prior.height and dated < prior["date"].max():
            late = prior.filter(pl.col("date") > dated).height
            warnings.append(f"the targets are dated {dated}, {late} session(s) before the last one ahead of {on}"
                            if dated >= prior["date"].min() else f"the targets are dated {dated}, long before {on}")
        elif dated and dated > on:
            warnings.append(f"the targets are dated {dated}, after {on}")
        tickers = dict(contracts.select("security_id", "ticker").iter_rows())
        for r in mkt.filter(pl.col("split_factor").is_null() | (pl.col("split_factor") != 1)).sort("security_id").iter_rows(named=True):
            name = tickers.get(r["security_id"]) or r["security_id"]
            if r["split_factor"] is None:
                warnings.append(f"{name}: a split after the {r['price_date']} close has no usable ratio; no price")
            else:
                warnings.append(f"{name}: split after the {r['price_date']} close; {r['price'] / r['split_factor']:,.2f} "
                                f"taken as {r['price']:,.2f}: check that the account shows post-split shares")
        if unmanaged.height:
            warnings.append(f"{unmanaged.height} position(s) not managed by this package are left alone")
        price_date = mkt["price_date"].max() if mkt.height else on
        ph = positions_hash(pos)
        key = f"{self.now().isoformat()}|{acct}|{ph}|{targets.sort('security_id').write_csv()}"
        sheet_id = f"{self.today():%Y%m%d}-{hashlib.sha256(key.encode()).hexdigest()[:6]}"
        sheet = OrderSheet(sheet_id=sheet_id, created_at=self.now(), price_date=price_date, account=acct, capital=cap,
                           net_liquidation=a["net_liquidation"], order_type=self.s.order_type, positions_hash=ph,
                           orders=orders, unmanaged=unmanaged.select("con_id", "symbol", "shares"), issues=issues,
                           warnings=warnings, status="blocked" if issues else "planned")
        sheet.save(self.journal.sheets)
        self.journal.event("plan", sheet_id=sheet_id, account=mask(acct), status=sheet.status,
                           orders=sheet.to_send.height, issues=issues)
        return sheet

    def sheet(self, sheet_id: str) -> OrderSheet:
        return OrderSheet.load(self.journal.sheets, sheet_id)

    # ------------------------------------------------------------------ submit
    def _session(self, day: date) -> tuple[datetime, datetime] | None:
        """The session open and close of `day` in UTC (None: not a trading day)."""
        s = self.store.sessions(day, day)
        if s.is_empty():
            return None
        times = s["market_open"][0], s["market_close"][0]
        return tuple(t.replace(tzinfo=UTC) if t.tzinfo is None else t for t in times)

    def _close(self, day: date) -> datetime | None:
        session = self._session(day)
        return session[1] if session else None

    def cutoff(self, day: date) -> datetime | None:
        """Last time to send market-on-close orders on `day` (None: not a trading day)."""
        close = self._close(day)
        return None if close is None else close - timedelta(minutes=self.s.cutoff_minutes)

    @exclusive
    def submit(self, sheet_id: str, live: bool = False) -> pl.DataFrame:
        """Send a planned sheet's orders after every check passes; otherwise raise ConduitError
        and send nothing. Paper accounts only, unless live=True, settings.live and
        settings.account name this (non-paper) account."""
        sheet = self.sheet(sheet_id)
        if sheet.status != "planned":
            raise ConduitError(f"sheet {sheet_id} is {sheet.status}" + (": " + "; ".join(sheet.issues) if sheet.issues else ""))
        if sheet_id in set(self.journal.submitted()["sheet_id"].to_list()):
            raise ConduitError(f"sheet {sheet_id} was already submitted")
        if sheet_id in self.journal.started():
            raise ConduitError(f"sheet {sheet_id} was cut off while being sent; its orders may already be at the broker "
                               "(`conduit orders`): plan again")
        today = self.today()
        if sheet.created_at.astimezone(NY).date() != today:
            raise ConduitError("the sheet was planned on another day; plan again")
        session = self._session(today)
        if session is None:
            raise ConduitError(f"{today} is not a trading day")
        cut = self.cutoff(today)
        if sheet.order_type == "MOC" and self.now() >= cut:
            raise ConduitError(f"too late for market-on-close orders today (cutoff {cut.astimezone(NY):%H:%M} ET)")
        if sheet.order_type != "MOC" and not session[0] <= self.now() < session[1]:
            raise ConduitError("market orders are sent during the session only "
                               f"({session[0].astimezone(NY):%H:%M} to {session[1].astimezone(NY):%H:%M} ET)")
        send = sheet.to_send
        if send.is_empty():
            raise ConduitError("nothing to send")
        with self.session(write=True) as b:
            acct = b.account_id()
            if acct != sheet.account:
                raise ConduitError(f"connected to {mask(acct)}, but the sheet is for {mask(sheet.account)}")
            if not is_paper(acct):
                if not live:
                    raise ConduitError(f"{mask(acct)} is a live account: pass live=True (CLI: --live)")
                if not self.s.live or self.s.account != acct:
                    raise ConduitError("live orders need settings live = true and account = this account id")
            if positions_hash(b.positions()) != sheet.positions_hash:
                raise ConduitError("positions changed since the sheet was planned; plan again")
            open_mine = b.orders().filter(pl.col("order_ref").is_not_null() & pl.col("status").is_in(OPEN_STATES))
            if open_mine.height:
                raise ConduitError(f"{open_mine.height} order(s) from an earlier sheet are still open; "
                                   "cancel them or wait for them to finish")
            reqs = [OrderRequest(con_id=int(r["con_id"]), symbol=r["ib_symbol"], primary_exchange=r["ib_exchange"],
                                 action=r["action"], quantity=abs(float(r["trade_shares"])),
                                 order_type=sheet.order_type, order_ref=sheet_id) for r in send.iter_rows(named=True)]
            # Recorded before anything is sent: if journaling the placed orders fails, the event
            # still shows that this sheet's orders (orderRef = sheet id) may be at the broker.
            self.journal.event("submitting", sheet_id=sheet_id, account=mask(acct), orders=len(reqs),
                               live=not is_paper(acct))
            cut_off = None
            try:
                placed = b.place(reqs)
            except PlacementError as exc:
                placed, cut_off = exc.placed, exc
        self.journal.record_orders(placed, sheet_id, acct)
        sheet.status = "partial" if cut_off else "submitted"
        sheet.save(self.journal.sheets)
        self.journal.event("submit", sheet_id=sheet_id, account=mask(acct), orders=placed.height, live=not is_paper(acct),
                           **({"cut_off": str(cut_off)} if cut_off else {}))
        if cut_off:
            raise ConduitError(f"cut off after {placed.height} of {len(reqs)} orders ({cut_off}); check `conduit orders "
                               f"{sheet_id}`, then plan again") from cut_off
        return placed

    # ------------------------------------------------------------------ after
    def orders(self, sheet_id: str | None = None) -> pl.DataFrame:
        with self.session() as b:
            o = b.orders()
        return o.filter(pl.col("order_ref") == sheet_id) if sheet_id else o.filter(pl.col("order_ref").is_not_null())

    @exclusive
    def sync_fills(self) -> pl.DataFrame:
        """Pull today's executions into the journal; returns all journaled fills."""
        with self.session() as b:
            new = self.journal.record_fills(b.executions())
        if new:
            self.journal.event("fills", new=new)
        return self.journal.fills()

    def reconcile(self, sheet_id: str) -> pl.DataFrame:
        """Per name: shares before, target, ordered, filled (journal), expected, actual (broker),
        diff = actual - expected (should be 0) and unfilled = target - actual for sent orders."""
        sheet = self.sheet(sheet_id)
        fills = self.sync_fills().filter(pl.col("order_ref") == sheet_id)
        with self.session() as b:
            pos = b.positions()
        f = fills.group_by("con_id").agg(
            pl.when(pl.col("side") == "BOT").then(pl.col("shares")).otherwise(-pl.col("shares")).sum().alias("filled"),
            (pl.col("shares") * pl.col("price")).sum().alias("__px"), pl.col("shares").sum().alias("__q"),
            pl.col("commission").sum().alias("commission"))
        o = (sheet.orders.select("security_id", "ticker", "con_id", "current_shares", "target_shares", "status",
                                 pl.when(pl.col("status") == "send").then(pl.col("trade_shares")).otherwise(0.0)
                                 .alias("ordered"), pl.col("price").alias("decision_price"))
             .join(f, on="con_id", how="left")
             .join(pos.select("con_id", pl.col("shares").alias("actual")), on="con_id", how="left")
             .with_columns(pl.col("filled").fill_null(0.0), pl.col("actual").fill_null(0.0),
                           (pl.col("__px") / pl.col("__q")).alias("avg_fill_price")))
        o = o.with_columns((pl.col("current_shares") + pl.col("filled")).alias("expected"))
        o = o.with_columns((pl.col("actual") - pl.col("expected")).alias("diff"),
                           pl.when(pl.col("status") == "send").then(pl.col("target_shares") - pl.col("actual"))
                           .otherwise(0.0).alias("unfilled"),
                           ((pl.col("avg_fill_price") / pl.col("decision_price") - 1) * 1e4
                            * pl.col("ordered").sign()).alias("slippage_bps"))
        out = o.select("security_id", "ticker", "con_id", "current_shares", "target_shares", "ordered", "filled",
                       "expected", "actual", "diff", "unfilled", "avg_fill_price", "decision_price", "slippage_bps",
                       "commission")
        self.journal.event("reconcile", sheet_id=sheet_id, mismatches=int((out["diff"] != 0).sum()),
                           unfilled=int((out["unfilled"] != 0).sum()))
        return out

    def cancel(self, sheet_id: str) -> int:
        """Cancel this sheet's open orders."""
        with self.session(write=True) as b:
            ids = b.orders().filter((pl.col("order_ref") == sheet_id) & pl.col("status").is_in(OPEN_STATES))["order_id"]
            n = b.cancel(ids.to_list()) if ids.len() else 0
        self.journal.event("cancel", sheet_id=sheet_id, orders=n)
        return n

    def cancel_all(self) -> None:
        """Kill switch: every open order in the account, from any client."""
        with self.session(write=True) as b:
            b.cancel_all()
        self.journal.event("cancel_all")

