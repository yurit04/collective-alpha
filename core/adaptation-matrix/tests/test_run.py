"""Schedule, ticker blocks, and a whole run against fake Massive files (offline)."""

from __future__ import annotations

import gzip
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl
import pytest
from adaptation_matrix import AdaptationMatrix, BusyError, NothingMeasured, load_settings, schedule
from adaptation_matrix._run import PartWriter, ticker_blocks
from adaptation_matrix._schedule import event_days
from massive_subspace_stream import Ingestor

ET = ZoneInfo("America/New_York")


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    for var in ("ADAPTATION_DATA_ROOT", "COLLECTIVE_CONFIG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path)


def sessions(start: date, end: date, early: set[date] = frozenset()) -> pl.DataFrame:
    rows = []
    d = start
    while d <= end:
        if d.weekday() < 5:
            o = datetime(d.year, d.month, d.day, 9, 30, tzinfo=ET).astimezone(UTC)
            c = datetime(d.year, d.month, d.day, 13 if d in early else 16, 0, tzinfo=ET).astimezone(UTC)
            rows.append((d, o, c))
        d += timedelta(days=1)
    return pl.DataFrame(rows, schema={"date": pl.Date, "market_open": pl.Datetime("us", "UTC"),
                                      "market_close": pl.Datetime("us", "UTC")}, orient="row")


def test_schedule_sets_and_order():
    end = date(2024, 12, 31)
    early = {date(2024, 7, 10)}
    sched = schedule(sessions(date(2023, 1, 1), end, early), end, recent_months=6, first=date(2023, 1, 1))
    assert sched["day"].n_unique() == sched.height
    sample = sched.filter(pl.col("set") == "sample")
    # One day a month, a full Tue-Thu session on or after the 10th, before the recent window.
    assert sample.height == 18 and date(2023, 1, 10) in sample["day"].to_list()
    assert all(d.weekday() in (1, 2, 3) and d.day >= 10 for d in sample["day"].to_list())
    recent = sched.filter(pl.col("set") == "recent")["day"].to_list()
    assert min(recent) > date(2024, 6, 30) and max(recent) == end
    # Order: the last three months newest first, then the sample, then the rest of the recent window.
    pr = sched["priority"].to_list()
    assert pr == sorted(pr)
    assert sched["day"][0] == end
    first_sample = sched.filter(pl.col("priority") == 2)["day"][0]
    assert first_sample == max(sample["day"].to_list())
    assert early.isdisjoint(sample["day"].to_list())


def test_event_days_include_expiries_and_reconstitution():
    ev = event_days(date(2025, 12, 31))
    assert date(2025, 6, 20) in ev and date(2025, 6, 27) in ev   # 3rd Friday (expiry), 4th (Russell)
    assert date(2020, 3, 16) in ev and date(2022, 12, 16) not in ev   # stress day; too old an expiry


def test_ticker_blocks_split_by_quote_rows():
    counts = pl.DataFrame({"ticker": ["A", "B", "C", "D", "E"], "n": [5, 5, 30, 1, 1]})
    assert ticker_blocks(counts, 10) == [("A", "B"), ("C", "C"), ("D", "E")]


def test_part_writer_aligns_later_pieces(tmp_path):
    w = PartWriter(tmp_path / "x" / "part.parquet")
    w.write(pl.DataFrame({"a": [1], "b": [None]}))
    w.write(pl.DataFrame({"a": [2]}))
    w.write(pl.DataFrame({"b": [1.5], "a": [3]}))
    assert w.close() > 0
    out = pl.read_parquet(tmp_path / "x" / "part.parquet")
    assert out.columns == ["a", "b"] and out["a"].to_list() == [1, 2, 3] and out["b"].to_list() == [None, None, 1.5]


# ---------------------------------------------------------------------------- a whole run

D1, D2, D3 = date(2024, 1, 9), date(2024, 1, 10), date(2024, 1, 11)


def _ns(d: date, h: int, m: int, s: int = 0) -> int:
    return int(datetime(d.year, d.month, d.day, h, m, s, tzinfo=UTC).timestamp() * 1e9)


def trades_csv(d: date) -> bytes:
    header = ("ticker,conditions,correction,exchange,id,participant_timestamp,price,sequence_number,"
              "sip_timestamp,size,tape,trf_id,trf_timestamp")
    rows = []
    for i, (t, p) in enumerate([("AAA", 10.02), ("AAA", 10.00), ("BBB", 20.05), ("ETF1", 50.01)]):
        ts = _ns(d, 15, 0, i)
        rows.append(f"{t},,0,11,{i},{ts},{p},{i},{ts},100,1,,0")
    ts = _ns(d, 21, 0, 1)
    rows.append(f'AAA,"19",0,11,9,{ts},10.05,9,{ts},1000,1,,0')
    return gzip.compress(("\n".join([header, *sorted(rows)]) + "\n").encode())


def quotes_csv(d: date) -> bytes:
    header = ("ticker,ask_exchange,ask_price,ask_size,bid_exchange,bid_price,bid_size,conditions,indicators,"
              "participant_timestamp,sequence_number,sip_timestamp,tape,trf_timestamp")
    rows = []
    for t, b, a in [("AAA", 10.00, 10.02), ("BBB", 20.00, 20.10), ("ETF1", 50.00, 50.02)]:
        ts = _ns(d, 14, 0)
        rows.append(f"{t},2,{a},200,1,{b},100,1,,{ts},1,{ts},1,0")
    return gzip.compress(("\n".join([header, *rows]) + "\n").encode())


class FakeIngestor:
    convert_ticks = staticmethod(Ingestor.convert_ticks)

    def __init__(self, days):
        self.files = {(k, d): (trades_csv(d) if k == "trades" else quotes_csv(d)) for d in days
                      for k in ("trades", "quotes")}
        self.downloads = []

    def tick_files(self, kind, start, end=None):
        end = end or start
        return sorted((d, len(b)) for (k, d), b in self.files.items() if k == kind and start <= d <= end)

    def download_ticks(self, kind, day, dest_dir):
        if (kind, day) not in self.files:
            return None
        self.downloads.append((kind, day))
        p = Path(dest_dir) / f"{kind}-{day}.csv.gz"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(self.files[(kind, day)])
        return p


class FakeStore:
    def sessions(self, start, end=None):
        return sessions(start, end or start)

    def scan(self, dataset):
        assert dataset == "bars_day"
        rows = [(d, t, c, c, 1e6) for d in (D1, D2, D3) for t, c in (("AAA", 10.05), ("BBB", 20.0), ("ETF1", 50.0))]
        return pl.DataFrame(rows, schema=["date", "ticker", "open", "close", "volume"], orient="row").lazy()

    def universe(self, on, types=None):
        return pl.DataFrame({"ticker": ["AAA", "BBB", "ETF1"], "security_id": ["S-A", "S-B", "S-E"],
                             "type": ["CS", "CS", "ETF"]})


class NoVinculum:
    def universe(self, *a, **k):
        raise FileNotFoundError("no vinculum store")


def make(tmp_path, days=(D1, D2), **settings):
    s = load_settings(data_root=tmp_path / "am", disk_margin_gb=0, keep_top=1, keep_etfs=1, **settings)
    ing = FakeIngestor(days)
    return AdaptationMatrix(settings=s, store=FakeStore(), ingestor=ing, vinculum=NoVinculum()), ing


def test_run_measures_resumes_and_keeps_named_trades(tmp_path):
    m, ing = make(tmp_path)
    res = m.run(days=[D1, D2, D3])
    assert res.done == [D1, D2] and res.missing == [D3] and not res.failed
    daily = m.daily(start=D1, end=D2)
    assert daily.height == 6 and set(daily["security_id"]) == {"S-A", "S-B", "S-E"}
    aaa = m.daily("AAA", D1, D1).row(0, named=True)
    assert aaa["close_vs_mid_bps"] == pytest.approx((10.05 / 10.01 - 1) * 1e4)
    assert aaa["close_auction_volume"] == 1000
    # Kept: the top stock by dollar volume (BBB, vinculum unavailable) and the top ETF.
    assert set(m.trades(start=D1, end=D1)["ticker"]) == {"BBB", "ETF1"}
    assert m.buckets("AAA", D1, D1, minutes=390)["q_ns"].item() == 390 * 60 * 10**9
    # Nothing left in the work folder; a second run downloads nothing.
    assert not any(m.layout.work_dir.iterdir())
    n = len(ing.downloads)
    again = m.run(days=[D1, D2])
    assert again.skipped == [D1, D2] and len(ing.downloads) == n
    assert m.status()["days_done"] == 2


def test_run_stops_at_the_store_limit(tmp_path):
    m, _ = make(tmp_path, max_store_gb=0.0)
    res = m.run(days=[D1, D2])
    assert res.done == [] and "max_store_gb" in res.stopped


def _on_plan(ing, plan, tmp_path):
    from massive_subspace_stream import load_settings as massive_settings
    ing.settings = massive_settings(env_file=None, plan=plan, data_root=tmp_path / "massive")
    return ing


@pytest.mark.parametrize("plan, why", [
    ("starter", "trades and quotes are not in the Massive starter plan"),
    ("developer", "quotes is not in the Massive developer plan"),
    ("advanced", None),
])
def test_closed_follows_the_massive_plan(tmp_path, plan, why):
    m, ing = make(tmp_path)
    _on_plan(ing, plan, tmp_path)
    assert m.closed() == why


def test_an_ingestor_without_settings_is_assumed_entitled(tmp_path):
    m, _ = make(tmp_path)                   # FakeIngestor has no settings
    assert m.closed() is None


def test_run_on_a_plan_without_ticks_touches_nothing(tmp_path):
    m, ing = make(tmp_path)
    assert m.run(days=[D1]).done == [D1]    # measured while the plan had trades and quotes
    _on_plan(ing, "starter", tmp_path)
    state = m.layout.read_state()
    n = len(ing.downloads)

    res = m.run(days=[D1, D2])
    assert res.done == [] and res.skipped == [D1] and not res.failed and not res.missing
    assert res.stopped == "trades and quotes are not in the Massive starter plan; the archive is closed"
    assert len(ing.downloads) == n                       # nothing listed or downloaded
    assert m.layout.read_state() == state                # D2 not recorded as failed
    assert m.status()["days_done"] == 1 and not m.status()["failed"]
    assert m.daily(start=D1, end=D1).height == 3         # the archive still reads

    # Nothing left to do: a plain run result, not a stop.
    again = m.run(days=[D1])
    assert again.skipped == [D1] and again.stopped is None


def test_one_run_at_a_time(tmp_path):
    m, _ = make(tmp_path)
    m.layout.ensure()
    with m.layout.run_lock("test"), pytest.raises(BusyError):
        m.run(days=[D1])


def test_reads_take_tickers_as_the_other_stores_do(tmp_path):
    m, _ = make(tmp_path)
    m.run(days=[D1])
    assert m.daily("aaa", D1, D1).height == 1 and m.daily("AaA", D1, D1).height == 0
    assert m.daily("AAA,BBB").height == 2 and m.daily([]).height == 0 and m.daily().height == 3
    assert m.daily("S-A", by="security").height == 1


def test_an_empty_span_keeps_the_columns(tmp_path):
    m, _ = make(tmp_path)
    m.run(days=[D1])
    for read in (m.daily, m.minute, m.trades):
        got = read(start=D3, end=D3)
        assert got.height == 0 and got.schema == read().schema
    assert m.buckets(start=D3, end=D3).columns == m.buckets().columns


class TickStore(FakeStore):
    """A Massive store with one day's ticks of the tickers named."""

    def __init__(self, tmp_path, day, tickers):
        self.lf = {}
        for kind, csv in (("trades", trades_csv(day)), ("quotes", quotes_csv(day))):
            src = tmp_path / f"{kind}.csv.gz"
            src.write_bytes(csv)
            Ingestor.convert_ticks(kind, src, tmp_path / f"{kind}.parquet", tickers)
            self.lf[kind] = pl.scan_parquet(tmp_path / f"{kind}.parquet")

    def scan(self, dataset):
        return self.lf[dataset] if dataset in self.lf else super().scan(dataset)


def test_stored_ticks_never_replace_a_day_of_the_archive(tmp_path):
    m, _ = make(tmp_path)
    m.run(days=[D1])
    m.runner._store = TickStore(tmp_path, D1, ["AAA"])
    with pytest.raises(FileExistsError, match="in the archive already"):
        m.measure_stored(D1)
    assert m.daily(start=D1, end=D1).height == 3 and m.days()["set"].to_list() == ["manual"]


def test_stored_ticks_measure_a_day_and_may_be_measured_again(tmp_path):
    m, _ = make(tmp_path)
    m.runner._store = TickStore(tmp_path, D1, ["AAA"])
    rec = m.measure_stored(D1)
    assert rec["rows"]["daily"] == 1 and rec["partial"] and not m.runner.done(D1)
    m.runner._store = TickStore(tmp_path, D1, ["AAA", "BBB"])
    assert m.measure_stored(D1)["rows"]["daily"] == 2
    with pytest.raises(NothingMeasured, match="no trades stored for 2024-01-10"):
        m.measure_stored(D2)
    with pytest.raises(NothingMeasured, match="not a trading day"):
        m.measure_stored(date(2024, 1, 13))
    assert m.days()["day"].to_list() == [D1]                  # a refused day leaves no record


def test_run_measures_a_partial_day_again_but_not_a_whole_stored_one(tmp_path):
    m, ing = make(tmp_path)
    m.runner._store = TickStore(tmp_path, D1, ["AAA"])
    m.measure_stored(D1)
    assert m.days().select("current", "partial").row(0) == (False, True)
    assert m.run(days=[D1]).done == [D1]
    assert m.days().select("set", "current", "partial").row(0) == ("manual", True, False)

    whole, ing = make(tmp_path / "whole")
    whole.runner._store = TickStore(tmp_path, D1, None)
    assert not whole.measure_stored(D1)["partial"]
    assert whole.run(days=[D1]).skipped == [D1] and not ing.downloads


def test_calibrating_a_short_archive(tmp_path, monkeypatch):
    """Fewer measured days than `tod_days` calibrate; nothing before the held-out period is a short error."""
    from adaptation_matrix import _calibrate

    m, _ = make(tmp_path)
    m.run(days=[D1, D2])
    inputs = pl.DataFrame({"date": [D1, D2]})
    monkeypatch.setattr(m, "calibration_inputs", lambda *a, **k: inputs)
    fit = _calibrate.FittedSpread(-0.4, [], 0.6, {2024: 3.0})
    monkeypatch.setattr(_calibrate, "fit_spread", lambda d: fit)
    for name in ("compare", "close_table", "impact_table", "tod_profile"):
        monkeypatch.setattr(_calibrate, name, lambda *a, **k: pl.DataFrame())
    cal = m.calibrate(test_start=D2, write=False)
    assert cal.notes[-1] == f"time of day from {D1}..{D2}"
    with pytest.raises(NothingMeasured, match="no measured day before"):
        m.calibrate(write=False)                              # the default holds out the last six months
