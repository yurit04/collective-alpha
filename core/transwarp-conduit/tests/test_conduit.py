"""transwarp-conduit offline: SimBroker, a fake security master, fake market data, a fixed clock."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import polars as pl
import pytest
from transwarp_conduit import (
    Conduit,
    ConduitError,
    ConduitSettings,
    ContractBook,
    Journal,
    Limits,
    SimBroker,
    ib_symbol,
    is_paper,
    load_settings,
    make_orders,
    names_match,
)

DAY = date(2026, 11, 4)                                       # a Wednesday
MORNING = datetime(2026, 11, 4, 15, 0, tzinfo=UTC)            # 10:00 ET
SECURITIES = [  # security_id, ticker, name, MIC, IB con_id, IB name, price, adv
    ("BBG_AAPL", "AAPL", "Apple Inc.", "XNAS", 265598, "APPLE INC", 200.0, 1e10),
    ("BBG_MSFT", "MSFT", "Microsoft Corp", "XNAS", 272093, "MICROSOFT CORP", 400.0, 8e9),
    ("BBG_BRKB", "BRK.B", "BERKSHIRE HATHAWAY Class B", "XNYS", 72063691, "BERKSHIRE HATHAWAY INC-CL B", 500.0, 3e9),
    ("BBG_XOM", "XOM", "Exxon Mobil Corporation", "XNYS", 13977, "EXXON MOBIL CORP", 100.0, 2e9),
    ("BBG_IBM", "IBM", "International Business Machines Corp", "XNYS", 8314, "INTL BUSINESS MACHINES CORP", 250.0, 1e9),
    ("BBG_THIN", "THIN", "Thin Trading Inc", "XNAS", 999001, "THIN TRADING INC", 10.0, 5e4),
]


class FakeStore:
    splits: list[tuple] = []                                  # security_id, execution_date, split_from, split_to

    def security_actions(self, kind="splits", security_ids=None):
        return pl.DataFrame(self.splits, orient="row",
                            schema={"security_id": pl.String, "execution_date": pl.Date,
                                    "split_from": pl.Float64, "split_to": pl.Float64})

    def security_master(self, tickers=None):
        return pl.DataFrame({"ticker": [s[1] for s in SECURITIES], "valid_from": [date(2010, 1, 1)] * len(SECURITIES),
                             "valid_to": [None] * len(SECURITIES), "security_id": [s[0] for s in SECURITIES],
                             "name": [s[2] for s in SECURITIES], "primary_exchange": [s[3] for s in SECURITIES],
                             "composite_figi": [s[0] for s in SECURITIES]},
                            schema_overrides={"valid_to": pl.Date})

    def sessions(self, start, end):   # weekdays, 9:30-16:00 New York (EST)
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        days = [d for d in days if d.weekday() < 5]
        return pl.DataFrame({"date": days,
                             "market_open": [datetime(d.year, d.month, d.day, 14, 30, tzinfo=UTC) for d in days],
                             "market_close": [datetime(d.year, d.month, d.day, 21, 0, tzinfo=UTC) for d in days]},
                            schema={"date": pl.Date, "market_open": pl.Datetime("us", "UTC"),
                                    "market_close": pl.Datetime("us", "UTC")})


class FakeEngine:
    def returns(self, ids, start, end):
        rows = [{"security_id": s[0], "date": DAY - timedelta(days=1), "raw_close": s[6], "adv": s[7], "vol": 0.02}
                for s in SECURITIES if s[0] in ids]
        return pl.DataFrame(rows, schema={"security_id": pl.String, "date": pl.Date, "raw_close": pl.Float64,
                                          "adv": pl.Float64, "vol": pl.Float64})


def sim(**kw) -> SimBroker:
    contracts = {ib_symbol(s[1]): [{"con_id": s[4], "primary_exchange": {"XNAS": "NASDAQ", "XNYS": "NYSE"}[s[3]],
                                    "long_name": s[5]}] for s in SECURITIES}
    return SimBroker(contracts=contracts, **kw)


def conduit(tmp_path, broker=None, clock=MORNING, **settings) -> Conduit:
    s = ConduitSettings(root=str(tmp_path / "root"), **settings)
    return Conduit(s, broker=broker or sim(), store=FakeStore(), engine=FakeEngine(), clock=lambda: clock)


def targets(**w) -> pl.DataFrame:
    return pl.DataFrame({"security_id": [f"BBG_{k}" for k in w], "weight": list(w.values())})


PRICES = {s[4]: s[6] for s in SECURITIES}


REAL_PAIRS = [
    ("YPF Sociedad Anonima American Depositary Shares", "YPF S.A.-SPONSORED ADR"),
    ("McDonald's Corporation", "MC DONALD'S-CORP"), ("United Microelectronic Corp.", "UNITED MICROELECTRON-SP ADR"),
    ("Dillard's, Inc. Class A Common Stock", "DILLARDS INC-CL A"),
    ("PRUDENTIAL PLC ADS (REP 2 ORD SHARES)", "PRUDENTIAL PLC-ADR"), ("Mercado Libre, Inc", "MERCADOLIBRE INC"),
    ("Ternium S.A. American Depositary Shares", "TERNIUM SA-SPONSORED ADR"),
    ("Suzano S.A. American Depositary Shares (each representing one)", "SUZANO SA - SPON ADR"),
    ("Charter Comm Inc Del CL A New", "CHARTER COMMUNICATIONS INC-A"),
    ("Cloudflare, Inc. Class A common stock, par value $0.001 per share", "CLOUDFLARE INC - CLASS A"),
    ("Alibaba Group Holding Limited American Depositary Shares", "ALIBABA GROUP HOLDING-SP ADR"),
    ("Shopify Inc. Class A subordinate voting shares", "SHOPIFY INC - CLASS A"),
    ("Sea Limited American Depositary Shares, each representing one Class A", "SEA LTD-ADR"),
    ("NIO Inc. American depositary shares, each representing one", "NIO INC - ADR"),
    ("Joint Stock Company Kaspi.kz American Depositary Shares", "JSC KASPI.KZ ADR"),
    ("KE Holdings Inc. American Depositary Shares (each representing three)", "KE HOLDINGS INC-ADR"),
    ("XPeng Inc. American depositary shares, each representing two", "XPENG INC - ADR"),
    ("Haleon plc American Depositary Shares (Each representing two)", "HALEON PLC-ADR"),
    ("ASML Holding NV", "ASML HOLDING NV-NY REG SHS"), ("Ferrovial N.V. Ordinary Shares", "FERROVIAL NV"),
    ("Nebius Group N.V. Class A Ordinary Shares", "NEBIUS GROUP NV"), ("Stellantis N.V.", "STELLANTIS NV"),
    ("Elastic N.V.", "ELASTIC NV"), ("Brown-Forman Corporation Class B", "BROWN-FORMAN CORP-CLASS B"),
    ("Joint Stock Company Kaspi.kz American Depository Shares", "JSC KASPI.KZ ADR"),
    ("U-Haul Holding Company", "U-HAUL HOLDING CO-NON VOTING"),
]


# ---------------------------------------------------------------------------- settings, names
def test_names_and_symbols():
    assert names_match("Apple Inc.", "APPLE INC")
    assert names_match("International Business Machines Corp", "INTL BUSINESS MACHINES CORP")
    assert names_match("BERKSHIRE HATHAWAY Class B", "BERKSHIRE HATHAWAY INC-CL B")
    assert names_match("Taiwan Semiconductor Manufacturing Company Ltd.", "TAIWAN SEMICONDUCTOR-SP ADR")
    for a, b in REAL_PAIRS:                                   # security master vs IB, 2026-11-04
        assert names_match(a, b), (a, b)
    assert not names_match("First Solar, Inc.", "FIRST HORIZON CORP")
    assert not names_match("Apple Inc.", "APPLE HOSPITALITY REIT INC")
    assert not names_match("American Airlines Group Inc.", "AMERICAN EXPRESS CO")
    assert not names_match("Arrowhead Research Corporation", "ARROWHEAD PHARMACEUTICALS IN")   # renamed: FIGI finds it
    assert ib_symbol("BRK.B") == "BRK B" and ib_symbol("AAPL") == "AAPL"
    assert is_paper("DU1234567") and not is_paper("U1234567")


def test_load_settings(tmp_path, monkeypatch):
    cfg = tmp_path / "collective.toml"
    cfg.write_text('[transwarp_conduit]\nport = 4001\ncapital = 50000\n[transwarp_conduit.limits]\nmax_weight = 0.05\n')
    monkeypatch.setenv("TRANSWARP_CLIENT_ID", "23")
    s = load_settings(cfg, account="DU1")
    assert (s.port, s.capital, s.client_id, s.account, s.limits.max_weight) == (4001, 50000.0, 23, "DU1", 0.05)
    with pytest.raises(ConduitError):
        load_settings(cfg, password="x")


def test_order_type_is_checked(tmp_path):
    """Only order types the sheets can express: a typo or LOC (needs a limit price) is refused,
    and the MOC cutoff check sees the type whatever its case."""
    cfg = tmp_path / "collective.toml"
    cfg.write_text('[transwarp_conduit]\norder_type = "moc"\n')
    assert load_settings(cfg).order_type == "MOC"
    assert ConduitSettings(order_type="mkt").order_type == "MKT"
    for bad in ("MOCC", "LOC", ""):
        with pytest.raises(ConduitError, match="order_type"):
            ConduitSettings(order_type=bad)


# ---------------------------------------------------------------------------- contracts
def test_contract_book(tmp_path):
    b = sim()
    b.contracts["XOM"].append({"con_id": 5, "primary_exchange": "NYSE", "long_name": "EXXON OTHER"})   # ambiguous
    b.contracts["IBM"] = [{"con_id": 8314, "primary_exchange": "NYSE", "long_name": "IBM CREDIT LLC"}]  # wrong company
    b.contracts["MSFT"] = [{"con_id": 272093, "primary_exchange": "ARCA", "long_name": "MICROSOFT CORP"}]
    del b.contracts["THIN"]
    book = ContractBook(tmp_path, FakeStore())
    r = {x["security_id"]: x for x in book.resolve([s[0] for s in SECURITIES] + ["BBG_GONE"], DAY, b).iter_rows(named=True)}
    assert r["BBG_AAPL"]["status"] == "ok" and r["BBG_AAPL"]["con_id"] == 265598
    assert r["BBG_BRKB"]["status"] == "ok" and r["BBG_BRKB"]["ib_symbol"] == "BRK B"
    assert r["BBG_MSFT"]["status"] == "ok" and "exchange ARCA" in r["BBG_MSFT"]["note"]
    assert r["BBG_XOM"]["status"] == "ambiguous"
    assert r["BBG_IBM"]["status"] == "name_mismatch"
    assert r["BBG_THIN"]["status"] == "not_found"
    assert r["BBG_GONE"]["status"] == "no_ticker"
    # cached: a second resolve does not ask the broker again
    calls = []
    b.contract_details = lambda sym: calls.append(sym) or sim().contract_details("NONE")
    again = book.resolve(["BBG_AAPL"], DAY, b)
    assert calls == [] and again["con_id"][0] == 265598
    # by FIGI: an exact identity, even when the name changed or the symbol differs
    b.figis["BBG_IBM"] = "IBM"
    b.contract_details = lambda sym: sim().contract_details("NONE")
    r = book.resolve(["BBG_IBM"], DAY, b, refresh=True).row(0, named=True)
    assert (r["method"], r["status"], r["con_id"]) == ("figi", "ok", 8314)
    # a manual pin wins
    (tmp_path / "contract_overrides.csv").write_text("security_id,con_id,note\nBBG_IBM,8314,checked by hand\n")
    assert book.resolve(["BBG_IBM"], DAY, b)["status"][0] == "override"
    assert book.by_con_id()[8314] == "BBG_IBM"


# ---------------------------------------------------------------------------- order rules
def _inputs(tmp_path, b=None):
    b = b or sim()
    contracts = ContractBook(tmp_path, FakeStore()).resolve([s[0] for s in SECURITIES], DAY, b)
    market = FakeEngine().returns([s[0] for s in SECURITIES], None, None).rename({"raw_close": "price"})
    return contracts, market


EMPTY_HELD = pl.DataFrame(schema={"security_id": pl.String, "con_id": pl.Int64, "shares": pl.Float64})


def test_make_orders_rules(tmp_path):
    contracts, market = _inputs(tmp_path)
    held = pl.DataFrame({"security_id": ["BBG_XOM", "BBG_IBM"], "con_id": [13977, 8314], "shares": [1000.0, 4.0]})
    t = targets(AAPL=0.02, MSFT=-0.02, BRKB=0.0006, IBM=0.0, THIN=0.01)   # BRKB: 1 share, $500
    lim = Limits(max_order_usd=15_000, min_trade_usd=1_000)
    o, issues, warns = make_orders(t, held, contracts, market, 1_000_000, lim, shortable={272093: 10.0})
    r = {x["security_id"]: x for x in o.iter_rows(named=True)}
    assert r["BBG_AAPL"]["target_shares"] == 100 and r["BBG_AAPL"]["status"] == "blocked: order size"   # $20k > $15k
    assert r["BBG_MSFT"]["status"] == "blocked: order size"
    assert r["BBG_BRKB"]["status"] == "skip: small" and r["BBG_BRKB"]["post_weight"] == 0
    assert r["BBG_IBM"]["status"] == "send" and r["BBG_IBM"]["trade_shares"] == -4      # closing: never too small
    assert r["BBG_XOM"]["action"] == "SELL" and r["BBG_XOM"]["trade_shares"] == -1000   # held, no target: sold
    assert r["BBG_THIN"]["status"] == "blocked: participation"                          # $10k > 10% of $50k a day
    assert issues and "blocked" in issues[0]
    o2, issues2, warns2 = make_orders(t, held, contracts, market, 1_000_000, Limits(), shortable={272093: 10.0},
                                      drop_blocked=True)
    r2 = {x["security_id"]: x for x in o2.iter_rows(named=True)}
    assert r2["BBG_MSFT"]["status"] == "blocked: not shortable"                          # 50 shares, 10 available
    assert not any("blocked" in i for i in issues2) and "dropped" in warns2[0]
    assert r2["BBG_AAPL"]["status"] == "send" and r2["BBG_AAPL"]["est_cost_bps"] > 1.0  # commission + spread
    assert r2["BBG_AAPL"]["est_cost_usd"] == pytest.approx(r2["BBG_AAPL"]["est_cost_bps"] / 1e4 * 20_000)


def test_no_price_blocks_instead_of_skipping(tmp_path):
    contracts, market = _inputs(tmp_path)
    market = market.filter(pl.col("security_id") != "BBG_AAPL")                       # AAPL has no close
    held = pl.DataFrame({"security_id": ["BBG_XOM"], "con_id": [13977], "shares": [100.0]})
    o, issues, _ = make_orders(targets(AAPL=0.02, MSFT=0.01), held, contracts, market.filter(
        pl.col("security_id") != "BBG_XOM"), 1_000_000, Limits())
    r = {x["security_id"]: x for x in o.iter_rows(named=True)}
    assert r["BBG_AAPL"]["status"] == "blocked: no price"                              # a target without a price
    assert r["BBG_XOM"]["status"] == "blocked: no price"                               # a position to close without one
    assert r["BBG_MSFT"]["status"] == "send"
    assert len(issues) == 1 and "2 order(s) blocked" in issues[0] and "no price" in issues[0]


def test_sheet_limits(tmp_path):
    contracts, market = _inputs(tmp_path)
    t = targets(AAPL=0.05, MSFT=0.04, XOM=0.03)
    _, issues, _ = make_orders(t, EMPTY_HELD, contracts, market, 1_000_000, Limits(max_order_usd=1e9))
    text = " ".join(issues)
    assert "max_weight" in text and "AAPL" in text and "net after trading" in text
    _, issues, _ = make_orders(targets(AAPL=0.02), EMPTY_HELD, contracts, market, 1_000_000,
                               Limits(max_turnover=0.01))
    assert any("turnover" in i for i in issues)



def test_plan_warns_when_every_price_is_old(tmp_path):
    """Prices all from one close, but not the last session before the plan date (the nightly
    update did not run): the sheet says so."""
    c = conduit(tmp_path, sim())
    fresh = c.plan(targets(AAPL=0.02), on=DAY)                   # prices from DAY - 1: the last session
    assert not any("up to date" in w for w in fresh.warnings)
    old = c.plan(targets(AAPL=0.02), on=DAY + timedelta(days=2))   # Friday; Thursday's close missing
    assert any("up to date" in w and str(DAY + timedelta(days=1)) in w for w in old.warnings)

def test_no_close_before_it_happens(tmp_path):
    """The store already holds DAY's close (a fixed clock, or a re-run after the nightly sync):
    a plan made during DAY's session must still price at DAY - 1, and at DAY once it has closed."""
    class SameDay(FakeEngine):
        def returns(self, ids, start, end):
            prev = super().returns(ids, start, end)
            today = prev.with_columns(pl.lit(DAY).alias("date"), pl.col("raw_close") * 1.1)
            return pl.concat([prev, today]).filter(pl.col("date") <= end)

    def make(clock):
        s = ConduitSettings(root=str(tmp_path / clock.isoformat()))
        return Conduit(s, broker=sim(), store=FakeStore(), engine=SameDay(), clock=lambda: clock)

    morning = make(MORNING)
    assert morning.closed_through() == DAY - timedelta(days=1)
    for on in (None, DAY, DAY + timedelta(days=3)):
        sheet = morning.plan(targets(AAPL=0.02), on=on)
        assert sheet.price_date == DAY - timedelta(days=1) and sheet.orders["price"][0] == 200.0
    assert morning.market(["BBG_AAPL"], DAY)["price_date"][0] == DAY - timedelta(days=1)
    evening = make(datetime(2026, 11, 4, 21, 5, tzinfo=UTC))          # 16:05 ET
    assert evening.closed_through() == DAY
    sheet = evening.plan(targets(AAPL=0.02))
    assert sheet.price_date == DAY and sheet.orders["price"][0] == pytest.approx(220.0)
    weekend = make(datetime(2026, 11, 7, 15, 0, tzinfo=UTC))          # Saturday
    assert weekend.closed_through() == date(2026, 11, 6)


# ---------------------------------------------------------------------------- splits after the price date
def _with_splits(tmp_path, splits, b, clock=MORNING) -> Conduit:
    c = conduit(tmp_path, b, clock=clock)
    c._store.splits = splits
    return c


@pytest.mark.parametrize(("split_from", "split_to", "held"), [(1, 2, 200.0), (1, 10, 1000.0), (10, 1, 10.0)])
def test_split_on_the_trade_date_prices_the_shares_the_broker_shows(tmp_path, split_from, split_to, held):
    """Priced at yesterday's close of 200, split today: the broker already holds post-split
    shares, so a position at its target weight needs no trade."""
    b = sim(holdings={265598: held}, marks={265598: 20_000 / held}, cash=980_000.0)
    c = _with_splits(tmp_path, [("BBG_AAPL", DAY, split_from, split_to)], b)
    sheet = c.plan(targets(AAPL=0.02))
    r = sheet.orders.row(0, named=True)
    assert (r["price"], r["current_shares"], r["target_shares"], r["status"]) == (20_000 / held, held, held, "none")
    assert any("AAPL" in w and "split" in w for w in sheet.warnings)
    c.book.resolve(["BBG_AAPL"], DAY, b)
    assert c.market(["BBG_AAPL"], DAY)["price"][0] == 20_000 / held             # holdings() uses it too


def test_only_splits_between_the_price_and_the_trade_count(tmp_path):
    """Splits up to the price date are in the close already, and a later one has not happened."""
    splits = [("BBG_AAPL", DAY - timedelta(days=1), 1, 2), ("BBG_AAPL", DAY + timedelta(days=1), 1, 3),
              ("BBG_MSFT", DAY, 1, 4)]
    c = _with_splits(tmp_path, splits, sim())
    for on in (None, DAY + timedelta(days=2)):                 # planned ahead: sent today, so today decides
        sheet = c.plan(targets(AAPL=0.02), on=on)
        assert sheet.orders["price"].to_list() == [200.0] and not any("split" in w for w in sheet.warnings)


def test_split_without_a_usable_ratio_blocks_the_name(tmp_path):
    for k, bad in enumerate([(None, 2.0), (1.0, 0.0)]):
        c = _with_splits(tmp_path / str(k), [("BBG_AAPL", DAY, *bad)], sim())
        sheet = c.plan(targets(AAPL=0.02, MSFT=0.02))
        assert sheet.status == "blocked" and any("AAPL" in i for i in sheet.issues)
        assert any("AAPL" in w and "split" in w for w in sheet.warnings)
        assert dict(zip(sheet.orders["ticker"], sheet.orders["status"])) == {"AAPL": "blocked: no price", "MSFT": "send"}


# ---------------------------------------------------------------------------- workflow
def test_plan_submit_fill_reconcile(tmp_path):
    b = sim()
    c = conduit(tmp_path, b)
    sheet = c.plan(targets(AAPL=0.02, MSFT=-0.02, XOM=0.01))
    assert sheet.status == "planned" and sheet.to_send.height == 3 and not sheet.issues
    assert sheet.capital == 1_000_000 and sheet.price_date == DAY - timedelta(days=1)
    again = c.sheet(sheet.sheet_id)                                 # saved and reloaded
    assert again.orders.equals(sheet.orders) and again.positions_hash == sheet.positions_hash
    placed = c.submit(sheet.sheet_id)
    assert placed.height == 3 and set(placed["order_type"]) == {"MOC"} and set(placed["order_ref"]) == {sheet.sheet_id}
    with pytest.raises(ConduitError, match="submitted"):
        c.submit(sheet.sheet_id)
    b.fill(PRICES)
    r = c.reconcile(sheet.sheet_id)
    assert (r["diff"] == 0).all() and (r["unfilled"] == 0).all()
    assert dict(zip(r["ticker"], r["actual"])) == {"AAPL": 100, "MSFT": -50, "XOM": 100}
    assert c.journal.fills().height == 3 and c.sync_fills().height == 3          # no duplicates
    h = c.holdings()
    assert dict(zip(h["security_id"], h["weight"].round(4))) == {"BBG_AAPL": 0.02, "BBG_MSFT": -0.02, "BBG_XOM": 0.01}
    # next rebalance: a name dropped from the targets is sold; a held name stays if still a target
    nxt = c.plan(targets(AAPL=0.02, MSFT=-0.02))
    r = {x["ticker"]: x for x in nxt.orders.iter_rows(named=True)}
    assert r["XOM"]["trade_shares"] == -100 and r["AAPL"]["status"] == "none"
    assert [e["event"] for e in c.journal.events()] == ["plan", "submitting", "submit", "fills", "reconcile", "plan"]


def test_partial_fill_shows_unfilled(tmp_path):
    b = sim()
    c = conduit(tmp_path, b)
    sheet = c.plan(targets(AAPL=0.02))
    c.submit(sheet.sheet_id)
    b.fill(PRICES, fraction=0.5)
    r = c.reconcile(sheet.sheet_id).row(0, named=True)
    assert r["filled"] == 50 and r["diff"] == 0 and r["unfilled"] == 50


def test_unmanaged_positions_left_alone(tmp_path):
    b = sim(holdings={424242: 10.0, 13977: 30.0}, marks={424242: 50.0, 13977: 100.0})
    c = conduit(tmp_path, b)
    sheet = c.plan(targets(AAPL=0.02))
    assert sheet.unmanaged["con_id"].to_list() == [13977, 424242] or set(sheet.unmanaged["con_id"]) == {13977, 424242}
    assert "XOM" not in sheet.orders["ticker"].to_list()           # XOM was never ordered here: not touched
    assert any("not managed" in w for w in sheet.warnings)


def test_submit_refusals(tmp_path):
    b = sim()
    c = conduit(tmp_path, b)
    blocked = c.plan(targets(AAPL=0.10))                            # above max_weight
    assert blocked.status == "blocked"
    with pytest.raises(ConduitError, match="blocked"):
        c.submit(blocked.sheet_id)
    s = c.plan(targets(AAPL=0.02))
    b.holdings[265598] = 5.0                                        # someone traded in between
    with pytest.raises(ConduitError, match="positions changed"):
        c.submit(s.sheet_id)
    del b.holdings[265598]
    late = conduit(tmp_path, b, clock=datetime(2026, 11, 4, 20, 50, tzinfo=UTC))    # 15:50 ET
    with pytest.raises(ConduitError, match="too late"):
        late.submit(s.sheet_id)
    tomorrow = conduit(tmp_path, b, clock=MORNING + timedelta(days=1))
    with pytest.raises(ConduitError, match="another day"):
        tomorrow.submit(s.sheet_id)
    assert c.journal.submitted().is_empty()                          # nothing was sent


def test_failed_contract_check_keeps_the_position_managed(tmp_path):
    """IB stops answering for a held name: its trades are blocked until the check passes again,
    and it is still known as ours (so it can be sold), never left as an unmanaged position."""
    b = sim()
    c = conduit(tmp_path, b)
    c.submit(c.plan(targets(AAPL=0.02)).sheet_id)
    b.fill(PRICES)
    aapl = b.contracts.pop("AAPL")
    failed = c.plan(targets(AAPL=0.02), refresh_contracts=True)
    assert failed.unmanaged.is_empty() and failed.orders["contract_status"].to_list() == ["not_found"]
    assert "not_found" in c.plan(targets(MSFT=0.02)).issues[0]          # asked again: not traded on the old check
    b.contracts["AAPL"] = aapl
    sell = c.plan(targets(MSFT=0.02))
    assert dict(zip(sell.orders["ticker"], sell.orders["trade_shares"])) == {"AAPL": -100.0, "MSFT": 50.0}
    assert sell.status == "planned" and sell.unmanaged.is_empty()


def _held_aapl(tmp_path) -> tuple[SimBroker, Conduit]:
    """100 AAPL bought through this package."""
    b = sim()
    c = conduit(tmp_path, b)
    c.submit(c.plan(targets(AAPL=0.02)).sheet_id)
    b.fill(PRICES)
    return b, c


def _new_contract(b: SimBroker, con_id: int = 888, name: str = "APPLE INC") -> None:
    b.contracts["AAPL"] = [{"con_id": con_id, "primary_exchange": "NASDAQ", "long_name": name}]


def test_position_under_a_new_contract_id_stays_managed(tmp_path):
    """A reverse split (or any CUSIP change) gives the stock a new IB contract: the position is
    the same security, so it is held, weighed and sold as before, under the new contract."""
    b, c = _held_aapl(tmp_path)
    _new_contract(b)
    b.holdings = {888: 10.0}
    c._store.splits = [("BBG_AAPL", DAY, 10, 1)]
    b.marks, b.cash = {888: 2000.0}, 980_000.0
    assert c.holdings().rows() == [("BBG_AAPL", pytest.approx(0.02))]
    keep = c.plan(targets(AAPL=0.02), capital=1_000_000.0)
    assert keep.unmanaged.is_empty() and keep.orders["status"].to_list() == ["none"]
    sell = c.plan(targets(MSFT=0.02), capital=1_000_000.0).to_send.filter(pl.col("ticker") == "AAPL").row(0, named=True)
    assert (sell["con_id"], sell["trade_shares"]) == (888, -10.0)


def test_position_still_under_the_old_contract_id_is_blocked(tmp_path):
    """IB already maps the stock to the new contract while the account shows the old one: an
    order would open a second position, so the name is blocked, never sold short or doubled."""
    b, c = _held_aapl(tmp_path)
    _new_contract(b)
    for t in (targets(AAPL=0.03), targets(MSFT=0.02)):
        c.book.resolve(["BBG_AAPL"], DAY, b, refresh=True)
        sheet = c.plan(t)
        status = dict(zip(sheet.orders["ticker"], sheet.orders["status"]))
        assert status["AAPL"] == "blocked: held under another contract" and sheet.unmanaged.is_empty()


def test_another_company_under_the_old_symbol_is_not_ours(tmp_path):
    b, c = _held_aapl(tmp_path)
    _new_contract(b, 777, "APPLE HOSPITALITY REIT INC")
    b.holdings = {777: 10.0}
    sheet = c.plan(targets(MSFT=0.02))
    assert sheet.unmanaged["con_id"].to_list() == [777] and sheet.orders["ticker"].to_list() == ["MSFT"]


def test_cached_contract_is_checked_again_after_a_split(tmp_path):
    from zoneinfo import ZoneInfo

    today = datetime.now(ZoneInfo("America/New_York")).date()
    store, b = FakeStore(), sim()
    book = ContractBook(tmp_path, store)
    store.splits = [("BBG_AAPL", today - timedelta(days=1), 10, 1), ("BBG_MSFT", today + timedelta(days=2), 10, 1)]
    ids = ["BBG_AAPL", "BBG_MSFT"]
    book.resolve(ids, today, b)
    _new_contract(b)
    assert book.resolve(ids, today, b)["con_id"].to_list() == [265598, 272093]      # no split since the check
    store.splits = [("BBG_AAPL", today, 10, 1)]
    assert book.resolve(ids, today, b)["con_id"].to_list() == [888, 272093]


def test_time_checks_follow_the_sheets_order_type(tmp_path):
    """The cutoff is for what the sheet sends, not for the setting at submit time, and market
    orders go out during the session only."""
    b = sim()
    moc = conduit(tmp_path, b).plan(targets(AAPL=0.02))
    late = conduit(tmp_path, b, clock=datetime(2026, 11, 4, 20, 58, tzinfo=UTC), order_type="MKT")     # 15:58 ET
    with pytest.raises(ConduitError, match="too late"):
        late.submit(moc.sheet_id)
    for clock in (datetime(2026, 11, 4, 14, 29, tzinfo=UTC), datetime(2026, 11, 4, 21, 0, tzinfo=UTC)):
        c = conduit(tmp_path, b, clock=clock, order_type="MKT")
        with pytest.raises(ConduitError, match="session"):
            c.submit(c.plan(targets(AAPL=0.02)).sheet_id)
    mkt = late.plan(targets(AAPL=0.02))
    moc_setting = conduit(tmp_path, b, clock=datetime(2026, 11, 4, 20, 58, tzinfo=UTC))
    assert moc_setting.submit(mkt.sheet_id)["order_type"].to_list() == ["MKT"]


def test_connection_lost_while_placing(tmp_path):
    """The orders already at the broker are journaled, the sheet cannot be sent again, and their
    positions are managed afterwards."""
    from transwarp_conduit import PlacementError

    class Drops(SimBroker):
        def place(self, orders):
            raise PlacementError("socket closed", super().place(orders[:1]))

    b = Drops(contracts=sim().contracts)
    c = conduit(tmp_path, b)
    sheet = c.plan(targets(AAPL=0.02, MSFT=0.02))
    with pytest.raises(ConduitError, match="1 of 2"):
        c.submit(sheet.sheet_id)
    assert c.journal.submitted()["con_id"].to_list() == b.orders()["con_id"].to_list()
    assert c.sheet(sheet.sheet_id).status == "partial"
    with pytest.raises(ConduitError, match="partial"):
        c.submit(sheet.sheet_id)
    b.fill(PRICES)
    after = c.plan(targets(XOM=0.01))
    assert after.unmanaged.is_empty() and after.orders.filter(pl.col("trade_shares") < 0).height == 1


def test_crash_while_placing_leaves_positions_managed(tmp_path):
    """Nothing was journaled after "submitting" (a crash, a kill): the sheet's names still count
    as ours, and it is not sent a second time."""
    class Crashes(SimBroker):
        def place(self, orders):
            super().place(orders)
            raise RuntimeError("killed")

    b = Crashes(contracts=sim().contracts)
    c = conduit(tmp_path, b)
    sheet = c.plan(targets(AAPL=0.02))
    with pytest.raises(RuntimeError):
        c.submit(sheet.sheet_id)
    c.cancel(sheet.sheet_id)
    with pytest.raises(ConduitError, match="may already be at the broker"):
        c.submit(sheet.sheet_id)
    b.holdings[265598] = 100.0
    assert c.plan(targets(MSFT=0.01)).unmanaged.is_empty()


def test_late_commission_is_filled_in(tmp_path):
    j = Journal(tmp_path)
    row = {"exec_id": "E1", "time": MORNING, "account": "DU1", "con_id": 1, "symbol": "X", "side": "BOT",
           "shares": 1.0, "price": 1.0, "commission": None, "order_id": 1, "perm_id": 1, "order_ref": "s"}
    schema = sim().executions().schema

    def seen(**kw):
        return pl.DataFrame([{**row, **kw}], schema=schema)

    assert j.record_fills(seen()) == 1
    assert j.record_fills(seen(commission=0.35)) == 0 and j.fills()["commission"].to_list() == [0.35]
    assert j.record_fills(seen()) == 0 and j.fills()["commission"].to_list() == [0.35]      # never lost again
    assert j.record_fills(pl.concat([seen(), seen(exec_id="E2")])) == 1 and j.fills().height == 2


def test_live_account_needs_explicit_opt_in(tmp_path):
    b = sim(account_no="U7654321")
    c = conduit(tmp_path, b)
    s = c.plan(targets(AAPL=0.02))
    with pytest.raises(ConduitError, match="live account"):
        c.submit(s.sheet_id)
    with pytest.raises(ConduitError, match="settings live"):
        c.submit(s.sheet_id, live=True)
    ok = conduit(tmp_path, b, live=True, account="U7654321")
    assert ok.submit(s.sheet_id, live=True).height == 1


def test_open_orders_block_a_new_sheet_and_cancel(tmp_path):
    b = sim()
    c = conduit(tmp_path, b)
    first = c.plan(targets(AAPL=0.02))
    c.submit(first.sheet_id)
    second = c.plan(targets(AAPL=0.02, MSFT=0.01))
    with pytest.raises(ConduitError, match="still open"):
        c.submit(second.sheet_id)
    assert c.cancel(first.sheet_id) == 1
    assert c.orders(first.sheet_id)["status"].to_list() == ["Cancelled"]
    assert c.submit(second.sheet_id).height == 2


def test_capital_setting_and_journal_dedupe(tmp_path):
    c = conduit(tmp_path, capital=100_000.0)
    s = c.plan(targets(AAPL=0.02))
    assert s.capital == 100_000 and s.orders.filter(pl.col("ticker") == "AAPL")["target_shares"][0] == 10
    j = Journal(tmp_path / "j")
    f = sim().executions()
    assert j.record_fills(f) == 0
    row = pl.DataFrame([{"exec_id": "E1", "time": MORNING, "account": "DU1", "con_id": 1, "symbol": "X", "side": "BOT",
                         "shares": 1.0, "price": 1.0, "commission": 0.0, "order_id": 1, "perm_id": 1, "order_ref": "s"}],
                       schema=f.schema)
    assert j.record_fills(row) == 1 and j.record_fills(row) == 0


def test_settings_replace_keeps_limits():
    s = replace(ConduitSettings(), port=4001)
    assert s.limits == Limits() and s.data_root().name == "transwarp_conduit"


# ---------------------------------------------------------------------------- IB adapter (fake ib_async objects)
def _fake_ib_broker(readonly=True):
    from types import SimpleNamespace as NS

    import ib_async
    from transwarp_conduit._ib import IBBroker

    stk = NS(conId=265598, symbol="AAPL", secType="STK", currency="USD", primaryExchange="NASDAQ")
    order = NS(orderId=7, permId=70, action="BUY", totalQuantity=100, orderType="MOC", orderRef="S1", account="DU1")
    trade = NS(contract=stk, order=order, orderStatus=NS(status="Submitted", filled=0, remaining=100, avgFillPrice=0,
                                                         permId=70))
    fill = NS(contract=stk, time=MORNING, commissionReport=NS(commission=0.35),
              execution=NS(execId="X1", acctNumber="DU1", side="BOT", shares=100, price=200.5, orderId=7, permId=70,
                           orderRef="S1"))

    class FakeIB:
        def accountSummary(self, account):
            return [NS(tag="NetLiquidation", value="1000000", currency="USD"),
                    NS(tag="TotalCashValue", value="250000", currency="USD"), NS(tag="Other", value="1", currency="USD")]

        def positions(self, account):
            return [NS(contract=stk, position=100.0, avgCost=199.0), NS(contract=NS(secType="OPT"), position=1, avgCost=1)]

        def reqContractDetails(self, c):
            return [NS(contract=stk, longName="APPLE INC", stockType="COMMON")]

        def reqAllOpenOrders(self):
            return [trade]

        def reqCompletedOrders(self, apiOnly):
            return []

        def reqExecutions(self, f):
            return [fill]

        def sleep(self, s):
            pass

        def isConnected(self):
            return False

    b = object.__new__(IBBroker)
    b.s, b.readonly, b._ib_mod, b.ib, b._account = ConduitSettings(), readonly, ib_async, FakeIB(), "DU1"
    return b


def test_ib_adapter_mapping():
    b = _fake_ib_broker()
    assert b.account()["net_liquidation"] == 1e6 and b.account()["cash"] == 2.5e5
    assert b.positions().to_dicts() == [{"con_id": 265598, "symbol": "AAPL", "shares": 100.0, "avg_cost": 199.0}]
    d = b.contract_details("AAPL").row(0, named=True)
    assert (d["con_id"], d["primary_exchange"], d["long_name"]) == (265598, "NASDAQ", "APPLE INC")
    o = b.orders().row(0, named=True)
    assert (o["order_ref"], o["status"], o["quantity"]) == ("S1", "Submitted", 100.0)
    f = b.executions().row(0, named=True)
    assert (f["exec_id"], f["price"], f["commission"], f["order_ref"]) == ("X1", 200.5, 0.35, "S1")
    with pytest.raises(ConduitError, match="read-only"):
        b.place([])
    with pytest.raises(ConduitError, match="read-only"):
        b.cancel_all()


def test_ib_adapter_reports_the_orders_placed_before_a_drop():
    from transwarp_conduit import OrderRequest, PlacementError

    b = _fake_ib_broker(readonly=False)
    trade = b.ib.reqAllOpenOrders()[0]
    sent = []

    def place_order(contract, order):
        if sent:
            raise ConnectionError("Not connected")
        sent.append(contract.conId)
        return trade

    b.ib.placeOrder = place_order
    req = OrderRequest(con_id=265598, symbol="AAPL", primary_exchange=None, action="BUY", quantity=100.0,
                       order_type="MOC", order_ref="S1")
    with pytest.raises(PlacementError) as err:
        b.place([req, replace(req, con_id=272093)])
    assert err.value.placed["con_id"].to_list() == [265598] and "Not connected" in str(err.value)


@pytest.mark.live
def test_paper_gateway_read_only():
    """Needs IB Gateway (paper, port 4002) running and logged in. Reads only."""
    c = Conduit()
    st = c.status()
    assert st["paper"] and st["net_liquidation"] > 0
    with c.session() as b:
        r = c.book.resolve(["BBG000B9XRY4", "BBG000DWG505"], c.today(), b)       # AAPL, BRK.B
    assert set(r["status"]) == {"ok"}


def test_cli_read_commands_print_plain_tables(tmp_path, monkeypatch):
    from transwarp_conduit import cli
    from typer.testing import CliRunner

    b = sim()
    c = conduit(tmp_path, b)
    monkeypatch.setattr(cli, "_conduit", lambda: c)
    sheet = c.plan(targets(AAPL=0.02, MSFT=-0.02, XOM=0.01))
    run = CliRunner()

    out = run.invoke(cli.app, ["show", sheet.sheet_id]).output
    lines = out.splitlines()
    header = next(i for i, line in enumerate(lines) if line.startswith("ticker"))
    assert lines[header].split() == ["ticker", "action", "trade_shares", "price", "trade_value", "post_weight",
                                     "est_cost_bps", "status", "note"]
    aapl = next(line for line in lines[header:] if line.startswith("AAPL")).split()
    assert aapl[:5] == ["AAPL", "BUY", "100", "200", "$20.0K"] and aapl[5] == "0.0200"   # whole prices: no decimals
    summary = dict(line.split(None, 1) for line in lines[:header - 1] if line and not line.startswith("est."))
    assert summary["status"] == "planned (nothing is sent until `conduit submit`)"
    assert summary["orders"] == "3 to send: $30.0K bought, $20.0K sold, turnover 5.0%"
    assert summary["after"] == "gross 5.0%, net +1.0%" and summary["issues"] == "none"
    data = json.loads(run.invoke(cli.app, ["show", sheet.sheet_id, "--json"]).output)
    assert data["summary"] == json.loads(json.dumps(sheet.summary())) and len(data["orders"]) == 3
    st = run.invoke(cli.app, ["status"]).output.splitlines()
    assert st[0].startswith("account          DU***0001 (paper), port ")
    assert json.loads(run.invoke(cli.app, ["status", "--json"]).output)["paper"] is True
    assert "shape:" not in out and "┌" not in out

    c.submit(sheet.sheet_id)                       # SimBroker: in memory
    b.fill(PRICES)
    for command in (["orders"], ["fills"], ["reconcile", sheet.sheet_id]):
        r = run.invoke(cli.app, command)
        assert r.exit_code == 0, (command, r.output)
        assert "shape:" not in r.output and "┌" not in r.output and "AAPL" in r.output
    fills = run.invoke(cli.app, ["fills"]).output
    assert "DU0000001" not in fills and "DU***0001" in fills                # the account id masked
    assert run.invoke(cli.app, ["reconcile", sheet.sheet_id]).output.startswith(
        "3 names, 0 position mismatches, 0 not fully filled")


def test_cli_unknown_sheet_is_a_short_error(tmp_path, monkeypatch):
    from transwarp_conduit import cli
    from typer.testing import CliRunner

    c = conduit(tmp_path, sim())
    monkeypatch.setattr(cli, "_conduit", lambda: c)
    run = CliRunner()
    r = run.invoke(cli.app, ["show", "nosuchsheet"])
    assert r.exit_code == 1 and r.output.strip() == "no order sheet nosuchsheet (none planned yet: `conduit plan`)"
    sheet = c.plan(targets(AAPL=0.02))
    for command in (["show", "nosuchsheet"], ["submit", "nosuchsheet", "--yes"]):   # nothing is sent
        r = run.invoke(cli.app, command)
        assert r.exit_code == 1 and r.output.strip() == f"no order sheet nosuchsheet; the latest: {sheet.sheet_id}"
    assert run.invoke(cli.app, ["plan", "--on", "tomorrow"]).exit_code == 2


def test_a_corrected_execution_counts_once(tmp_path):
    """IB reports a correction as a second execution: same id, the number at its end one higher."""
    j = Journal(tmp_path)
    row = {"exec_id": "0000e0d5.66c31a5f.01.01", "time": MORNING, "account": "DU1", "con_id": 1, "symbol": "X",
           "side": "BOT", "shares": 100.0, "price": 10.0, "commission": 0.35, "order_id": 1, "perm_id": 1, "order_ref": "s"}
    schema = sim().executions().schema
    other = {**row, "exec_id": "0000e0d5.66c31a60.01.01", "shares": 5.0}
    assert j.record_fills(pl.DataFrame([row, other], schema=schema)) == 2
    fixed = {**row, "exec_id": "0000e0d5.66c31a5f.01.02", "price": 10.1}
    assert j.record_fills(pl.DataFrame([row, fixed, other], schema=schema)) == 1
    got = j.fills().sort("shares")
    assert got["shares"].to_list() == [5.0, 100.0] and got["price"].to_list() == [10.0, 10.1]
    assert j.executions().height == 3                                   # nothing is dropped from the journal
    assert j.record_fills(pl.DataFrame([row, fixed, other], schema=schema)) == 0


def test_the_last_sheet_is_the_last_planned(tmp_path):
    b = sim()
    ids = [conduit(tmp_path, b, clock=MORNING + timedelta(minutes=m)).plan(targets(AAPL=0.02 + m / 1000)).sheet_id
           for m in range(6)]
    c = conduit(tmp_path, b)
    assert c.journal.sheet_ids() == ids and sorted(ids) != ids          # hashes do not follow the clock
    assert c.status()["last_sheet"] == ids[-1]


def test_a_sheet_cut_off_while_saved_is_no_sheet(tmp_path, monkeypatch):
    from pathlib import Path

    c = conduit(tmp_path)
    s = c.plan(targets(AAPL=0.02))
    s.status, real = "submitted", Path.write_text

    def cut(self, text, *a, **k):
        real(self, text[:10])
        raise OSError("no space left on device")

    monkeypatch.setattr(Path, "write_text", cut)
    with pytest.raises(OSError):
        s.save(c.journal.sheets)
    monkeypatch.undo()
    assert c.sheet(s.sheet_id).status == "planned"                      # the sheet saved before, whole
    (c.journal.sheets / "20261103-aaaaaa").mkdir()                      # a folder without sheet.json
    assert c.journal.sheet_ids() == [s.sheet_id]


def test_plan_warns_about_targets_of_another_day(tmp_path):
    c = conduit(tmp_path)
    prior = c.store.sessions(DAY - timedelta(days=10), DAY - timedelta(days=1))["date"].to_list()

    def warned(d):
        w = c.plan(targets(AAPL=0.02).with_columns(pl.lit(d).alias("date"))).warnings
        return [x for x in w if "the targets are dated" in x]

    assert warned(prior[-1]) == warned(DAY) == []
    assert warned(prior[-3]) == [f"the targets are dated {prior[-3]}, 2 session(s) before the last one ahead of {DAY}"]
    assert warned(DAY - timedelta(days=200)) == [f"the targets are dated {DAY - timedelta(days=200)}, long before {DAY}"]
    assert warned(DAY + timedelta(days=1)) == [f"the targets are dated {DAY + timedelta(days=1)}, after {DAY}"]


def test_cli_reconcile_of_an_unknown_sheet_is_a_short_error(tmp_path, monkeypatch):
    from transwarp_conduit import cli
    from typer.testing import CliRunner

    c = conduit(tmp_path, sim())
    monkeypatch.setattr(cli, "_conduit", lambda: c)
    r = CliRunner().invoke(cli.app, ["reconcile", "nosuchsheet"])
    assert r.exit_code == 1 and r.output.startswith("no order sheet nosuchsheet")


def test_one_submit_at_a_time(tmp_path):
    from ocular_implant import BusyError, WriterLock

    b = sim()
    c = conduit(tmp_path, b)
    s = c.plan(targets(AAPL=0.02))
    with WriterLock(c.root)("submit"):                                  # another terminal, mid-submit
        with pytest.raises(BusyError, match="submit, pid"):
            c.submit(s.sheet_id)
        with pytest.raises(BusyError):
            c.sync_fills()
    assert b.orders().is_empty() and c.sheet(s.sheet_id).status == "planned"
    assert c.submit(s.sheet_id).height == 1 and c.sync_fills().height == 0


def test_two_names_on_one_contract_are_blocked(tmp_path):
    b = sim()
    c = conduit(tmp_path, b)
    (c.root).mkdir(parents=True, exist_ok=True)
    (c.root / "contract_overrides.csv").write_text("security_id,con_id,note\nBBG_MSFT,265598,wrong\n")
    assert dict(c.plan(targets(AAPL=0.02)).orders.select("con_id", "status").iter_rows()) == {265598: "send"}
    s = c.plan(targets(AAPL=0.02, MSFT=0.01))
    assert s.status == "blocked" and s.to_send.is_empty()
    assert s.orders["status"].to_list() == ["blocked: two names share its contract"] * 2
