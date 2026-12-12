from datetime import UTC, date, datetime, timedelta

import pandas as pd
import polars as pl
import pytest
from massive_subspace_stream import Store
from massive_subspace_stream._adjust import split_factor_table
from massive_subspace_stream._catalog import Catalog
from massive_subspace_stream._layout import Layout
from massive_subspace_stream._storage import write_parquet


def utc(*args) -> datetime:
    return datetime(*args, tzinfo=UTC)


def bars_frame(rows):
    return pl.DataFrame(rows, schema={
        "ticker": pl.String, "date": pl.Date, "timestamp": pl.Datetime("ns", "UTC"), "open": pl.Float64,
        "high": pl.Float64, "low": pl.Float64, "close": pl.Float64, "volume": pl.Float64,
        "transactions": pl.Int64}, orient="row")


@pytest.fixture
def store(settings):
    layout = Layout(settings.data_root)
    layout.ensure()
    cat = Catalog(layout.catalog_path)
    # Daily: AAPL across a 4:1 split on 2020-08-31, plus a dividend.
    days = [date(2020, 8, 27), date(2020, 8, 28), date(2020, 8, 31), date(2020, 9, 1)]
    closes = [500.0, 500.0, 125.0, 130.0]
    daily = bars_frame([("AAPL", d, utc(d.year, d.month, d.day, 4), c, c, c, c, 1000.0, 1) for d, c in zip(days, closes)]
                       + [("MSFT", d, utc(d.year, d.month, d.day, 4), 200.0, 200, 200, 200, 10.0, 1) for d in days])
    write_parquet(daily, layout.bars_day_file(2020))
    cat.mark_many("bars_day", [(d.isoformat(), 2, 0) for d in days])
    write_parquet(pl.DataFrame({"ticker": ["AAPL"], "execution_date": [date(2020, 8, 31)],
                                "split_from": [1.0], "split_to": [4.0]}),
                  layout.rest_file("corporate_actions/splits"))
    write_parquet(pl.DataFrame({"ticker": ["AAPL"], "ex_dividend_date": [date(2020, 9, 1)],
                                "cash_amount": [1.3], "historical_adjustment_factor": [0.99]}),
                  layout.rest_file("corporate_actions/dividends"))
    write_parquet(pl.DataFrame({"ticker": ["AAPL", "AAPL", "MSFT"], "active": [True, False, True],
                                "type": ["CS", "CS", "CS"], "name": ["Apple", "Old", "Microsoft"]}),
                  layout.rest_file("reference/tickers"))
    # Minute: 2024-11-29 is an early close (13:00 ET = 18:00 UTC).
    day = date(2024, 11, 29)
    minute = bars_frame([
        ("SPY", day, utc(2024, 11, 29, 14, 29), 1, 1, 1, 1, 1.0, 1),   # 09:29 ET pre-market
        ("SPY", day, utc(2024, 11, 29, 14, 30), 2, 2, 2, 2, 1.0, 1),   # 09:30 ET regular
        ("SPY", day, utc(2024, 11, 29, 17, 59), 3, 3, 3, 3, 1.0, 1),   # 12:59 ET regular
        ("SPY", day, utc(2024, 11, 29, 18, 30), 4, 4, 4, 4, 1.0, 1),   # 13:30 ET after early close
    ])
    write_parquet(minute, layout.bars_minute_file(day))
    cat.mark("bars_minute", day.isoformat(), minute.height, 0)
    return Store(settings=settings)


def test_daily_bars_filters_and_backends(store):
    df = store.bars("aapl", start="2020-08-28", end="2020-08-31")
    assert df["date"].to_list() == [date(2020, 8, 28), date(2020, 8, 31)]
    pdf = store.bars(["AAPL", "MSFT"], start="2020-08-27", backend="pandas")
    assert isinstance(pdf, pd.DataFrame) and len(pdf) == 8
    assert isinstance(store.bars("MSFT", start="2020-08-27", lazy=True), pl.LazyFrame)


def test_split_adjustment(store):
    df = store.bars("AAPL", start="2020-08-27", adjust="splits")
    assert df["close"].to_list() == [125.0, 125.0, 125.0, 130.0]
    assert df["volume"].to_list() == [4000.0, 4000.0, 1000.0, 1000.0]
    msft = store.bars("MSFT", start="2020-08-27", adjust="splits")
    assert msft["close"].to_list() == [200.0] * 4


def test_total_return_adjustment(store):
    df = store.bars("AAPL", start="2020-08-27", adjust="all")
    assert df["close"].to_list() == pytest.approx([125 * 0.99, 125 * 0.99, 125 * 0.99, 130.0])


def test_cumulative_split_factors():
    t = split_factor_table(pl.DataFrame({"ticker": ["X", "X"], "execution_date": [date(2014, 6, 9), date(2020, 8, 31)],
                                         "split_from": [1.0, 1.0], "split_to": [7.0, 4.0]}))
    got = dict(zip(t["eff_date"].to_list(), t["split_factor"].to_list()))
    assert got[date(2020, 8, 30)] == pytest.approx(0.25)
    assert got[date(2014, 6, 8)] == pytest.approx(1 / 28)


def test_session_filter_respects_early_close(store):
    regular = store.bars("SPY", start="2024-11-29", end="2024-11-29", freq="1min", session="regular")
    assert regular["close"].to_list() == [2.0, 3.0]
    extended = store.bars("SPY", start="2024-11-29", end="2024-11-29", freq="1min", session="extended")
    assert extended["close"].to_list() == [1.0, 4.0]


def test_overnight_minutes_are_extended_hours_of_their_trading_day(store, settings):
    """Since 2026-12-07 a minute file starts at 21:00 ET the evening before; those bars carry the
    file's day and stay out of the regular session."""
    day = date(2026, 12, 7)
    minute = bars_frame([
        ("SPY", day, utc(2026, 12, 7, 2, 0), 1, 1, 1, 1, 1.0, 1),      # 21:00 ET Sunday, overnight
        ("SPY", day, utc(2026, 12, 7, 14, 30), 2, 2, 2, 2, 1.0, 1),    # 09:30 ET regular
    ])
    layout = Layout(settings.data_root)
    write_parquet(minute, layout.bars_minute_file(day))
    Catalog(layout.catalog_path).mark("bars_minute", day.isoformat(), minute.height, 0)
    span = {"start": day, "end": day, "freq": "1min"}
    assert store.bars("SPY", session="regular", **span)["close"].to_list() == [2.0]
    assert store.bars("SPY", session="extended", **span)["close"].to_list() == [1.0]
    assert store.bars("SPY", start="2026-12-06", end="2026-12-06", freq="1min").height == 0


def test_minute_bars_need_a_start_for_all_tickers(store):
    with pytest.raises(ValueError, match="start"):
        store.bars(freq="1min")


def test_universe_includes_reference_and_type_filter(store):
    uni = store.universe("2020-08-31", types=["CS"])
    assert uni["ticker"].to_list() == ["AAPL", "MSFT"]
    assert uni.filter(pl.col("ticker") == "AAPL")["name"].item() == "Apple"  # active row preferred


def test_empty_results_and_missing_dataset(store):
    assert store.bars("AAPL", start="1999-01-01", end="1999-12-31").height == 0
    with pytest.raises(FileNotFoundError, match="subspace backfill rest news"):
        store.news("AAPL")


def test_trades_warn_when_not_covered(store):
    with pytest.warns(UserWarning, match="backfill history --dataset trades"):
        df = store.trades("AAPL", start="2024-11-29")
    assert df.height == 0


def test_include_live_fills_days_without_official_files(store, settings):
    from massive_subspace_stream._ingest.stream import LiveWriter

    writer = LiveWriter(Layout(settings.data_root))
    start = int(utc(2024, 12, 2, 14, 30).timestamp() * 1000)
    writer.add({"ev": "AM", "sym": "SPY", "s": start, "e": start + 60_000, "o": 5, "h": 5, "l": 5, "c": 5, "v": 9})
    writer.flush(now=utc(2024, 12, 2, 15, 0))
    df = store.bars("SPY", start="2024-11-29", end="2024-12-02", freq="1min", include_live=True)
    assert df["close"].to_list() == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert store.live("bars_1m", "SPY", start="2024-12-02").height == 1


def test_coverage_and_trading_days(store):
    cov = store.coverage()
    assert set(cov["dataset"]) == {"bars_day", "bars_minute"}
    days = store.trading_days("2024-11-27", "2024-12-02")
    assert days == [date(2024, 11, 27), date(2024, 11, 29), date(2024, 12, 2)]
    assert date(2024, 11, 28) not in days and timedelta(days=1)


def test_store_on_a_missing_root_reads_empty_and_creates_nothing(tmp_path):
    """Store() used to create the root and an empty catalog, so `collective status` on a
    machine without data (after tools/reset.sh) left ~/market_data behind."""
    from massive_subspace_stream import Store, load_settings

    root = tmp_path / "absent" / "massive"
    store = Store(settings=load_settings(data_root=root, env_file=None))
    assert store.coverage().height == 0
    assert store.catalog.get("bars_day", "2024-01-02") is None and store.catalog.get_state("identity", "last_build") is None
    assert not (tmp_path / "absent").exists()


# ---------------------------------------------------------------- tickers: case and empty lists
def test_ticker_list_upper_cases_only_all_lowercase_input():
    from massive_subspace_stream import ticker_list

    assert ticker_list(None) is None
    assert ticker_list("aapl, MSFT ,brk.b") == ["AAPL", "MSFT", "BRK.B"]
    assert ticker_list(["TpC", "ABRpD", "NTGr"]) == ["TpC", "ABRpD", "NTGr"]   # Massive's suffixes
    assert ticker_list(["BBG000BB07P9:ABXw"]) == ["BBG000BB07P9:ABXw"]         # security ids
    assert ticker_list([]) == [] and ticker_list("") == [] and ticker_list(" , ") == []


@pytest.fixture
def preferred(settings):
    """TPC (Tutor Perini) next to TpC (a preferred): two companies."""
    layout = Layout(settings.data_root)
    layout.ensure()
    cat = Catalog(layout.catalog_path)
    d = date(2024, 11, 29)
    write_parquet(bars_frame([(t, d, utc(2024, 11, 29, 5), c, c, c, c, 1.0, 1) for t, c in (("TPC", 25.0), ("TpC", 18.0))]),
                  layout.bars_day_file(2024))
    cat.mark("bars_day", d.isoformat(), 2, 0)
    window = {"valid_from": [d, d], "valid_to": [d, d], "name": ["Tutor", "Pref"], "type": ["CS", "PFD"],
              "cik": ["1", "2"], "method": ["figi", "figi"], "linked_by": ["", ""]}
    ids = ["BBG1:TPC", "BBG2:TpCw"]
    write_parquet(pl.DataFrame({"security_id": ids, "ticker": ["TPC", "TpC"], **window}),
                  layout.identity_file("security_master"))
    write_parquet(pl.DataFrame({"security_id": ids, "tickers": [["TPC"], ["TpC"]], "name": ["Tutor", "Pref"],
                                "type": ["CS", "PFD"], "last_trade": [d, d], "active": [True, True],
                                "primary_exchange": ["XNYS", "XNYS"], "cik": ["1", "2"], "composite_figi": ["", ""]}),
                  layout.identity_file("securities"))
    write_parquet(pl.DataFrame({"security_id": ids, "as_of": [d, d], "name": ["Tutor", "Pref"], "type": ["CS", "PFD"],
                                "primary_exchange": ["XNYS", "XNYS"], "cik": ["1", "2"], "composite_figi": ["", ""]}),
                  layout.identity_file("security_attributes"))
    write_parquet(pl.DataFrame({"security_id": ids, "ticker": ["TPC", "TpC"], "execution_date": [d, d],
                                "split_from": [1.0, 1.0], "split_to": [2.0, 2.0]}), layout.identity_file("splits"))
    return Store(settings=settings)


def test_a_preferred_is_never_read_as_the_common_stock(preferred):
    day = {"start": "2024-11-29", "end": "2024-11-29"}
    assert preferred.bars("TpC", **day)["close"].to_list() == [18.0]
    assert preferred.bars("tpc", **day)["close"].to_list() == [25.0]
    assert preferred.bars("TpC", by="security", **day)["close"].to_list() == [18.0]
    assert preferred.bars(["BBG2:TpCw"], by="security", **day)["close"].to_list() == [18.0]
    assert preferred.resolve("TpC")["security_id"].to_list() == ["BBG2:TpCw"]
    assert preferred.security_master("TpC")["name"].to_list() == ["Pref"]
    assert preferred.security_attributes("BBG2:TpCw").height == 1
    assert preferred.security_actions("splits", ["BBG2:TpCw"])["ticker"].to_list() == ["TpC"]


def test_an_empty_list_means_nothing_not_everything(preferred):
    day = {"start": "2024-11-29", "end": "2024-11-29"}
    full = preferred.bars(None, **day)
    assert full.height == 2
    for empty in ([], "", ()):
        got = preferred.bars(empty, **day)
        assert got.height == 0 and got.columns == full.columns
        assert preferred.bars(empty, by="security", **day).height == 0
        for read in (preferred.securities, preferred.security_master, preferred.security_attributes):
            assert read(empty).height == 0 and read(None).height == 2
        assert preferred.security_actions("splits", empty).height == 0
        assert preferred.bars(empty, freq="1min").height == 0
    assert preferred.universe("2024-11-29", types=[]).height == 0
    assert preferred.universe("2024-11-29").height == 2


def test_an_empty_list_filters_datasets_and_tickers_too(store):
    assert store.splits([]).height == 0 and store.splits().height == 1
    assert store.tickers(types=[]).height == 0 and store.tickers().height == 3
    assert store.trades([], start="2024-11-29").height == 0
    with pytest.raises(ValueError, match="huge"):
        store.trades(None, start="2024-11-29")


def test_ticks_and_live_default_to_today_not_to_2003(store, settings, monkeypatch):
    import massive_subspace_stream._store as mod
    from massive_subspace_stream._ingest.stream import LiveWriter

    monkeypatch.setattr(mod, "today_et", lambda: date(2024, 12, 3))
    writer = LiveWriter(Layout(settings.data_root))
    for day in (2, 3):
        start = int(utc(2024, 12, day, 14, 30).timestamp() * 1000)
        writer.add({"ev": "AM", "sym": "SPY", "s": start, "e": start + 60_000, "o": day, "h": 5, "l": 5, "c": 5, "v": 9})
    writer.flush(now=utc(2024, 12, 3, 15, 0))
    assert store.live("bars_1m")["date"].to_list() == [date(2024, 12, 3)]
    assert store.live("bars_1m", end="2024-12-02")["date"].to_list() == [date(2024, 12, 2)]
    with pytest.warns(UserWarning, match=r"2024-12-03\.\.2024-12-03"):
        store.trades("SPY")
    with pytest.warns(UserWarning, match=r"2024-12-02\.\.2024-12-02"):
        store.trades("SPY", end="2024-12-02")


@pytest.mark.parametrize("kind", ["trades", "quotes"])
def test_empty_ticks_have_the_columns_of_stored_ones(store, kind):
    from massive_subspace_stream._datasets.flat import empty_ticks

    with pytest.warns(UserWarning):
        got = getattr(store, kind)("AAPL", start="2024-11-29")
    assert got.schema == empty_ticks(kind).schema
    assert {"ticker", "sip_timestamp", "sequence_number"} <= set(got.columns)


@pytest.mark.parametrize("kind", ["bars_1m", "bars_1s", "trades", "quotes", "luld"])
def test_empty_live_reads_have_the_columns_of_captured_ones(store, kind):
    got = store.live(kind, "SPY", start="2024-12-02")
    assert got.height == 0 and {"ticker", "date", "received_at"} <= set(got.columns)


def test_live_empty_schema_is_what_the_writer_stores(store, settings):
    from massive_subspace_stream._ingest.stream import LiveWriter

    empty = store.live("bars_1m", start="2024-12-02")
    writer = LiveWriter(Layout(settings.data_root))
    start = int(utc(2024, 12, 2, 14, 30).timestamp() * 1000)
    writer.add({"ev": "AM", "sym": "SPY", "s": start, "e": start + 60_000, "o": 5, "h": 5, "l": 5, "c": 5, "v": 9})
    writer.flush(now=utc(2024, 12, 2, 15, 0))
    assert store.live("bars_1m", start="2024-12-02").schema == empty.schema


def test_identity_show_keeps_the_case_of_a_preferred(preferred, settings, monkeypatch):
    from massive_subspace_stream import cli
    from typer.testing import CliRunner

    monkeypatch.setattr(cli, "_settings", lambda: settings)
    out = CliRunner().invoke(cli.app, ["identity", "show", "TpC"])
    assert out.exit_code == 0 and "BBG2:TpCw" in out.output and "BBG1:TPC" not in out.output
    assert "BBG1:TPC" in CliRunner().invoke(cli.app, ["identity", "show", "tpc"]).output
    assert "BBG2:TpCw" in CliRunner().invoke(cli.app, ["identity", "show", "BBG2:TpCw"]).output


def test_adjustment_stops_at_the_actions_in_effect_today(preferred, monkeypatch):
    """An announced split or dividend does not move the price history before its day."""
    import massive_subspace_stream._store as m

    layout, d, ids = preferred.layout, date(2024, 11, 29), ["BBG1:TPC", "BBG2:TpCw"]
    write_parquet(pl.DataFrame({"security_id": ids, "ticker": ["TPC", "TpC"],
                                "execution_date": [date(2024, 12, 10), date(2024, 12, 20)],
                                "split_from": [1.0, 1.0], "split_to": [2.0, 4.0]}), layout.identity_file("splits"))
    write_parquet(pl.DataFrame({"security_id": ids, "ticker": ["TPC", "TpC"], "factor": [0.5, 0.8],
                                "ex_dividend_date": [date(2024, 12, 10), date(2024, 12, 20)],
                                "cash_amount": [1.0, 1.0]}), layout.identity_file("dividends"))

    def closes(today, adjust):
        monkeypatch.setattr(m, "today_et", lambda: today)
        store = m.Store(settings=preferred.settings)
        assert store.security_actions("splits").height == store.security_actions("dividends").height == 2
        n = store.security_actions("splits", effective=True).height
        assert n == store.security_actions("dividends", effective=True).height
        return n, store.bars(["TPC", "TpC"], start=d, end=d, adjust=adjust)["close"].to_list()

    assert closes(date(2024, 12, 9), "splits") == (0, [25.0, 18.0]) == closes(date(2024, 12, 9), "all")
    assert closes(date(2024, 12, 10), "splits") == (1, [12.5, 18.0])
    assert closes(date(2024, 12, 10), "all") == (1, [6.25, 18.0])
    assert closes(date(2024, 12, 20), "splits") == (2, [12.5, 4.5])
