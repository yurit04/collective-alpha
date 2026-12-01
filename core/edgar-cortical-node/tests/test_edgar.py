"""edgar-cortical-node on small fixture companies, with a fake SEC client."""

import io
import zipfile
from datetime import date
from pathlib import Path

import orjson
import polars as pl
import pytest
from edgar_cortical_node import CONCEPTS, EdgarStore, Ingestor, load_settings
from edgar_cortical_node._client import SecError
from edgar_cortical_node._config import ConfigError
from edgar_cortical_node._ingest import BulkFileError
from edgar_cortical_node._parse import parse_companyfacts, parse_master_index


# ---------------------------------------------------------------- fixture companies and a fake SEC
def fact(start, end, val, accn, filed, form="10-Q", fy=2023, fp="Q1"):
    row = {"end": end, "val": val, "accn": accn, "fy": fy, "fp": fp, "form": form, "filed": filed}
    if start:
        row["start"] = start
    return row


def acme(extra_revenue=()) -> dict:
    """Calendar-year company: restated Q1, YTD-only Q3, Q4 from the 10-K, a 2022 tag switch."""
    q = "2023"
    revenue = [
        fact(f"{q}-01-01", f"{q}-03-31", 100, "A1", "2023-05-01"),
        fact(f"{q}-01-01", f"{q}-03-31", 105, "B1", "2024-05-01", fy=2024),    # restated later
        fact(f"{q}-04-01", f"{q}-06-30", 110, "A2", "2023-08-01", fp="Q2"),
        fact(f"{q}-01-01", f"{q}-06-30", 210, "A2", "2023-08-01", fp="Q2"),    # 6-month YTD
        fact(f"{q}-01-01", f"{q}-09-30", 330, "A3", "2023-11-01", fp="Q3"),    # 9-month YTD only
        fact(f"{q}-01-01", f"{q}-12-31", 460, "A4", "2024-02-15", form="10-K", fp="FY"),
        *extra_revenue,
    ]
    old_tag = [fact("2022-10-01", "2022-12-31", 90, "A0", "2023-02-15", form="10-K", fy=2022, fp="FY")]
    cfo = [
        fact(f"{q}-01-01", f"{q}-03-31", 50, "A1", "2023-05-01"),
        fact(f"{q}-01-01", f"{q}-06-30", 120, "A2", "2023-08-01", fp="Q2"),
        fact(f"{q}-01-01", f"{q}-09-30", 200, "A3", "2023-11-01", fp="Q3"),
        fact(f"{q}-01-01", f"{q}-12-31", 300, "A4", "2024-02-15", form="10-K", fp="FY"),
    ]
    assets = [fact(None, f"{q}-03-31", 1000, "A1", "2023-05-01"),
              fact(None, f"{q}-06-30", 1100, "A2", "2023-08-01", fp="Q2")]
    shares = [fact(None, "2023-04-25", 1_000_000, "A1", "2023-05-01"),
              fact(None, "2023-07-25", 1_010_000, "A2", "2023-08-01", fp="Q2"),
              fact(None, "2023-10-25", 1_010, "A3", "2023-11-01", fp="Q3"),        # unit slip
              fact(None, "2024-02-01", 1_020_000, "A4", "2024-02-15", form="10-K", fp="FY")]
    eps = [fact(f"{q}-01-01", f"{q}-03-31", 0.5, "A1", "2023-05-01")]
    return {"cik": 1111, "entityName": "ACME CORP", "facts": {
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": shares}}},
        "us-gaap": {
            "Revenues": {"units": {"USD": revenue}},
            "SalesRevenueNet": {"units": {"USD": old_tag + [fact(f"{q}-04-01", f"{q}-06-30", 999, "A2", "2023-08-01", fp="Q2")]}},
            "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": cfo}},
            "Assets": {"units": {"USD": assets}},
            "EarningsPerShareDiluted": {"units": {"USD/shares": eps}},
            "DocumentText": {"units": {"pure": [{"end": "2023-03-31", "val": "n/a", "accn": "A1", "filed": "2023-05-01"}]}},
        }}}


def multiclass() -> dict:
    dei = [fact(None, "2023-04-20", 2_000, "M1", "2023-04-28"), fact(None, "2023-04-20", 300, "M1", "2023-04-28")]
    wavg = [fact("2023-01-01", "2023-03-31", 2_290, "M1", "2023-04-28"),
            fact("2023-04-01", "2023-06-30", 2_280, "M2", "2023-07-28", fp="Q2"),
            fact("2023-01-01", "2023-06-30", 2_285, "M2", "2023-07-28", fp="Q2")]
    return {"cik": 2222, "entityName": "MULTI CLASS INC", "facts": {
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": dei}}},
        "us-gaap": {"WeightedAverageNumberOfSharesOutstandingBasic": {"units": {"shares": wavg}}}}}


def ifrs_filer() -> dict:
    rev = [fact("2023-01-01", "2023-12-31", 5_000, "F1", "2024-04-10", form="20-F", fp="FY")]
    return {"cik": 3333, "entityName": "EURO SA", "facts": {"ifrs-full": {"Revenue": {"units": {"EUR": rev}}}}}


def make_zip(docs: list[dict]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for d in docs:
            zf.writestr(f"CIK{d['cik']:010d}.json", orjson.dumps(d))
    return buf.getvalue()


class FakeSec:
    """Stands in for SecClient: a bulk zip, daily indexes and per-company facts."""

    def __init__(self, docs: list[dict], last_modified="Wed, 01 May 2024 04:00:00 GMT"):
        self.zip_bytes = make_zip(docs)
        self.docs = {f"{d['cik']:010d}": d for d in docs}
        self.modified = last_modified
        self.indexes: dict[str, str] = {}
        self.requests: list[str] = []

    def last_modified(self, url):
        return self.modified

    def download(self, url, dest: Path):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.zip_bytes)
        self.requests.append(url)
        return len(self.zip_bytes)

    def get_text(self, url):
        self.requests.append(url)
        ymd = url.rsplit(".", 2)[-2]
        return self.indexes.get(ymd)

    def get_json(self, url):
        self.requests.append(url)
        return self.docs.get(url.split("CIK")[1][:10])


def master_index(rows: list[tuple]) -> str:
    head = "Description: Master Index\n\nCIK|Company Name|Form Type|Date Filed|Filename\n" + "-" * 40 + "\n"
    return head + "\n".join("|".join(map(str, r)) for r in rows) + "\n"


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch, tmp_path):
    for var in ("EDGAR_DATA_ROOT", "EDGAR_USER_AGENT", "COLLECTIVE_CONFIG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def settings(tmp_path):
    return load_settings(data_root=tmp_path / "edgar", parse_workers=2, workers=2)

D = date


@pytest.fixture
def loaded(settings):
    fake = FakeSec([acme(), multiclass(), ifrs_filer()])
    ing = Ingestor(settings, client=fake)
    result = ing.bulk()
    return {"ingestor": ing, "fake": fake, "result": result, "store": EdgarStore(settings=settings)}


def q(df, end):
    return df.filter((pl.col("end") == end) & (pl.col("period") == "quarter")).row(0, named=True)


def test_parse_keeps_numeric_facts_only():
    df = parse_companyfacts(acme())
    assert df["cik"].unique().to_list() == ["0000001111"]
    assert "DocumentText" not in df["tag"].to_list()
    assert df.filter(pl.col("tag") == "Assets")["start"].null_count() == 2


def test_bulk_load(loaded):
    store, res = loaded["store"], loaded["result"]
    assert res.ok and res.done == 3
    assert set(store.companies()["name"]) == {"ACME CORP", "MULTI CLASS INC", "EURO SA"}
    state = store.layout.read_state()
    assert state["sync_through"] == "2024-04-30"
    # Every filing is kept: the Q1 value and its restatement.
    q1 = store.facts(1111, tags="us-gaap:Revenues", start="2023-03-31", end="2023-03-31")
    assert sorted(q1["val"].to_list()) == [100.0, 105.0]


def test_quarters_derived_from_ytd_and_annual(loaded):
    rev = loaded["store"].series("revenue", ciks=1111)
    assert q(rev, D(2023, 3, 31))["value"] == 100            # first-filed, not the restatement
    q3 = q(rev, D(2023, 9, 30))
    assert q3["value"] == 120 and q3["source"] == "derived" and q3["filed"] == D(2023, 11, 1)
    q4 = q(rev, D(2023, 12, 31))
    assert q4["value"] == 130 and q4["available_from"] == D(2024, 2, 16)
    assert q4["ttm"] == 460                                    # 100 + 110 + 120 + 130
    assert q(rev, D(2023, 9, 30))["ttm"] == 420                # includes Q4 2022 under the old tag
    assert q(rev, D(2022, 12, 31))["tag"] == "us-gaap:SalesRevenueNet"
    assert q(rev, D(2023, 6, 30))["value"] == 110              # Revenues beats SalesRevenueNet (999)
    latest = loaded["store"].series("revenue", ciks=1111, policy="latest")
    assert q(latest, D(2023, 3, 31))["value"] == 105 and q(latest, D(2023, 12, 31))["ttm"] == 465
    cfo = loaded["store"].series("operating_cash_flow", ciks=1111).filter(pl.col("period") == "quarter")
    assert cfo.sort("end")["value"].to_list() == [50, 70, 80, 100]


def test_instants_per_share_and_annual_only_filers(loaded):
    s = loaded["store"]
    assets = s.series("assets", ciks=1111)
    assert assets["value"].to_list() == [1000, 1100] and set(assets["period"]) == {"instant"}
    eps = s.series("eps_diluted", ciks=1111)
    assert eps.row(0, named=True)["value"] == 0.5
    euro = s.series("revenue", ciks=3333)
    row = euro.row(0, named=True)
    assert row["period"] == "annual" and row["unit"] == "EUR" and row["ttm"] == 5000


def test_shares_concept_choice_and_outliers(loaded):
    sh = loaded["store"].shares([1111, 2222])
    acme_sh = sh.filter(pl.col("cik") == "0000001111")
    assert acme_sh["shares"].to_list() == [1_000_000, 1_010_000, 1_020_000]   # unit slip dropped
    assert acme_sh["tag"][0] == "dei:EntityCommonStockSharesOutstanding"
    multi = sh.filter(pl.col("cik") == "0000002222")
    assert multi["tag"][0] == "us-gaap:WeightedAverageNumberOfSharesOutstandingBasic"   # per-class dei skipped
    assert multi.filter(pl.col("end") == D(2023, 6, 30))["shares"][0] == 2_280          # quarter, not YTD


def test_as_of_respects_filing_dates(loaded):
    s = loaded["store"]
    before = s.as_of("2023-11-01", ciks=1111, items=["revenue"])
    rev = before.filter(pl.col("item") == "revenue").row(0, named=True)
    assert rev["end"] == D(2023, 6, 30)            # Q3 was filed on 11-01: usable only from 11-02
    after = s.as_of("2023-11-02", ciks=1111, items=["revenue"]).filter(pl.col("item") == "revenue").row(0, named=True)
    assert after["end"] == D(2023, 9, 30) and after["ttm"] == 420
    shares = s.as_of("2023-11-02", ciks=1111, items=[]).filter(pl.col("item") == "shares").row(0, named=True)
    assert shares["value"] == 1_010_000
    stale = s.as_of("2025-06-30", ciks=1111, items=["revenue"])
    assert stale.filter(pl.col("item") == "revenue").height == 0   # last period ended > 400 days before


def test_sync_refreshes_only_filers(loaded, settings):
    ing, fake = loaded["ingestor"], loaded["fake"]
    new_q1 = fact("2024-01-01", "2024-03-31", 140, "C1", "2024-05-02", fy=2024)
    fake.docs["0000001111"] = acme(extra_revenue=[new_q1])
    fake.indexes["20240502"] = master_index([(1111, "ACME CORP", "10-Q", "20240502", "edgar/data/1111/x.txt"),
                                             (9999, "SOMEONE", "4", "20240502", "edgar/data/9999/y.txt")])
    fake.requests.clear()
    res = ing.sync(through=D(2024, 5, 3))
    assert res.ok and res.done == 1
    assert sum("companyfacts" in r for r in fake.requests) == 1        # form 4 filer not fetched
    rev = EdgarStore(settings=settings).series("revenue", ciks=1111)
    assert q(rev, D(2024, 3, 31))["value"] == 140
    assert EdgarStore(settings=settings).layout.read_state()["sync_through"] == "2024-05-03"
    # Other companies untouched.
    assert EdgarStore(settings=settings).series("revenue", ciks=3333).height == 1


def test_sync_asks_again_for_a_weekday_without_an_index(loaded, settings):
    """403/404 for a daily index is a holiday, an index not posted yet or a throttled request:
    the day used to be passed for good, and its filers waited for the monthly reload."""
    ing, fake = loaded["ingestor"], loaded["fake"]
    state = lambda: EdgarStore(settings=settings).layout.read_state()  # noqa: E731
    fake.docs["0000001111"] = acme(extra_revenue=[fact("2024-01-01", "2024-03-31", 140, "C1", "2024-05-02", fy=2024)])
    res = ing.sync(through=D(2024, 5, 3))            # Wed 1st to Fri 3rd, no index for any of them yet
    assert res.ok and res.done == 0 and "no daily index for 2024-05-01" in res.note
    assert state()["sync_through"] == "2024-05-03"
    assert state()["index_pending"] == ["2024-05-01", "2024-05-02", "2024-05-03"]

    fake.indexes["20240502"] = master_index([(1111, "ACME CORP", "10-Q", "20240502", "edgar/data/1111/x.txt")])
    fake.requests.clear()
    res = ing.sync(through=D(2024, 5, 6))            # the next sync: Thursday's index is there now
    assert res.done == 1 and sum("companyfacts" in r for r in fake.requests) == 1
    assert q(EdgarStore(settings=settings).series("revenue", ciks=1111), D(2024, 3, 31))["value"] == 140
    assert sum("master.202405" in r for r in fake.requests) == 6        # 1st-3rd again, 4th-6th new
    assert state()["index_pending"] == ["2024-05-01", "2024-05-03", "2024-05-06"]   # never a weekend day

    ing.sync(through=D(2024, 5, 10))                 # a week on, the 1st and 3rd count as holidays
    assert state()["index_pending"] == ["2024-05-06", "2024-05-07", "2024-05-08", "2024-05-09", "2024-05-10"]


def test_sync_survives_a_company_document_it_cannot_read(loaded, settings):
    """One unreadable answer failed the whole sync before its progress was saved, every night."""
    ing, fake = loaded["ingestor"], loaded["fake"]
    fake.indexes["20240502"] = master_index([(1111, "ACME CORP", "10-Q", "20240502", "a.txt"),
                                             (2222, "MULTI", "10-Q", "20240502", "b.txt")])
    fake.docs["0000001111"] = acme(extra_revenue=[fact("2024-01-01", "2024-03-31", 140, "C1", "2024-05-02", fy=2024)])
    fake.docs["0000002222"] = ["not", "a", "company", "document"]
    res = ing.sync(through=D(2024, 5, 3))
    assert not res.ok and list(res.failed) == ["0000002222"] and res.done == 1
    state = EdgarStore(settings=settings).layout.read_state()
    assert state["sync_through"] == "2024-05-03" and state["retry_ciks"] == ["0000002222"]
    assert q(EdgarStore(settings=settings).series("revenue", ciks=1111), D(2024, 3, 31))["value"] == 140


def test_a_download_cut_off_on_the_way_starts_again(tmp_path):
    """A dropped connection during the 1.4 GB bulk file raised an httpx error and failed the job."""
    import httpx
    from edgar_cortical_node._client import SecClient

    class CutOff(httpx.SyncByteStream):
        def __iter__(self):
            yield b"half"
            raise httpx.ReadError("connection reset")

    calls = []

    def flaky(request):
        calls.append(1)
        return httpx.Response(200, stream=CutOff()) if len(calls) == 1 else httpx.Response(200, content=b"whole file")

    client = SecClient("ua a@b.c", requests_per_second=1000, sleep=lambda s: None, transport=httpx.MockTransport(flaky))
    dest = tmp_path / "raw" / "companyfacts.zip"
    assert client.download("https://www.sec.gov/x.zip", dest) == 10 and dest.read_bytes() == b"whole file"
    assert len(calls) == 2 and [p.name for p in dest.parent.iterdir()] == ["companyfacts.zip"]   # no .part left

    never = SecClient("ua a@b.c", requests_per_second=1000, sleep=lambda s: None,
                      transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=CutOff())))
    with pytest.raises(SecError, match="network error"):
        never.download("https://www.sec.gov/x.zip", tmp_path / "raw" / "other.zip")
    assert not (tmp_path / "raw" / "other.zip").exists()
    refused = []
    no = SecClient("ua a@b.c", requests_per_second=1000, sleep=lambda s: None,
                   transport=httpx.MockTransport(lambda r: refused.append(1) or httpx.Response(403)))
    with pytest.raises(SecError, match="HTTP 403"):
        no.download("https://www.sec.gov/x.zip", tmp_path / "raw" / "other.zip")
    assert len(refused) == 1                                        # a refusal is not retried


def test_a_200_answer_that_is_not_json_is_a_sec_error():
    import httpx
    from edgar_cortical_node._client import SecClient

    client = SecClient("ua a@b.c", requests_per_second=1000, sleep=lambda s: None,
                       transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>busy</html>")))
    with pytest.raises(SecError, match="not JSON"):
        client.get_json("https://data.sec.gov/api/xbrl/companyfacts/CIK0000001111.json")


def test_a_429_pauses_every_thread_and_slows_the_client(monkeypatch):
    """2026-11-14: eight threads each retried their own 429 after 1, 2, 4... s while the others
    kept sending, so the SEC's block outlasted every retry and the sync failed (540 429s)."""
    import httpx
    from edgar_cortical_node import _client
    from edgar_cortical_node._client import COOLDOWN_FIRST, SecClient

    clock = [1000.0]
    monkeypatch.setattr(_client.time, "monotonic", lambda: clock[0])
    slept = []

    def sleep(s):
        slept.append(s)
        clock[0] += s

    answers = iter([429, 429, 200])
    client = SecClient("ua a@b.c", requests_per_second=8, sleep=sleep,
                       transport=httpx.MockTransport(lambda r: httpx.Response(next(answers), json={})))
    assert client.get_json("https://data.sec.gov/x.json") == {}
    assert slept[0] == pytest.approx(COOLDOWN_FIRST) and slept[1] == pytest.approx(2 * COOLDOWN_FIRST)
    assert client._interval == pytest.approx(0.5)                 # 8/s -> 4/s -> 2/s
    # Another thread's 429 for a request sent before this pause ended does not lengthen it.
    clock[0] = client._paused_until - 5
    assert client._rate_limited(None) == pytest.approx(5) and client._cooldown == 2 * COOLDOWN_FIRST
    # Every thread's next request waits for the pause.
    assert client._next >= client._paused_until


def test_materialized_series_match_the_facts_and_track_their_version(loaded, settings):
    from edgar_cortical_node import CONCEPTS

    store, ing, fake = loaded["store"], loaded["ingestor"], loaded["fake"]
    assert store.series_status()["current"] and "series:" in loaded["result"].note   # built by bulk
    items = sorted(CONCEPTS)
    fast = store.series(items, materialized=True).sort("item", "cik", "end", "start", "unit")
    slow = store.series(items, materialized=False).sort("item", "cik", "end", "start", "unit")
    assert fast.equals(slow) and fast.height > 0
    assert store.shares(materialized=True).sort("cik", "end").equals(store.shares(materialized=False).sort("cik", "end"))
    with pytest.raises(ValueError, match="policy"):
        store.series("revenue", policy="latest", materialized=True)
    # A facts refresh outside sync leaves the tables stale: reads fall back to the facts.
    new_q1 = fact("2024-01-01", "2024-03-31", 140, "C1", "2024-05-02", fy=2024)
    fake.docs["0000001111"] = acme(extra_revenue=[new_q1])
    ing.refresh_ciks(["0000001111"])
    assert not store.series_status()["current"] and store.status()["series_current"] is False
    assert q(store.series("revenue", ciks=1111), D(2024, 3, 31))["value"] == 140   # fresh, from the facts
    with pytest.raises(FileNotFoundError, match="cortical series"):
        store.series("revenue", materialized=True)
    res = ing.series()
    assert res.ok and res.rows == fast.height + 1 and store.series_status()["current"]   # one new quarter
    assert q(store.series("revenue", ciks=1111, materialized=True), D(2024, 3, 31))["value"] == 140


def test_bulk_skips_unchanged_file(loaded):
    again = loaded["ingestor"].bulk()
    assert again.note.startswith("bulk file unchanged")


def test_master_index_and_settings():
    idx = parse_master_index(master_index([(320193, "Apple Inc.", "10-Q", "20240503", "edgar/data/320193/a.txt")]))
    assert idx.row(0, named=True)["cik"] == "0000320193" and idx["filed"][0] == D(2024, 5, 3)
    with pytest.raises(ConfigError):
        load_settings(user_agent="no contact")
    assert all(c.tags for c in CONCEPTS.values())


def test_cli_show_status_and_service_plist(loaded, settings, monkeypatch):
    from edgar_cortical_node import _services
    from edgar_cortical_node.cli import app
    from typer.testing import CliRunner

    monkeypatch.setenv("EDGAR_DATA_ROOT", str(settings.data_root))
    runner = CliRunner()
    out = runner.invoke(app, ["show", "1111", "--items", "revenue"])
    assert out.exit_code == 0, out.output
    assert "ACME CORP" in out.output and "shares outstanding: 1,020,000" in out.output
    bad = runner.invoke(app, ["show", "9999"])
    assert bad.exit_code == 1 and bad.output.strip() == "no company with CIK 9999 in the EDGAR store"
    ticker = runner.invoke(app, ["show", "acme"])
    assert ticker.exit_code == 1 and ticker.output.strip() == "acme is not a CIK (a number such as 320193)"
    st = runner.invoke(app, ["status"])
    assert st.exit_code == 0 and "companies       3 (" in st.output
    assert '"companies": 3' in runner.invoke(app, ["status", "--json"]).output
    monkeypatch.setattr(_services, "cortical_executable", lambda: "/bin/cortical")
    plist = _services.build_plist(settings)
    assert plist["ProgramArguments"] == ["/bin/cortical", "sync"]
    assert plist["EnvironmentVariables"]["EDGAR_DATA_ROOT"] == str(settings.data_root)
    assert {d["Weekday"] for d in plist["StartCalendarInterval"]} == {2, 3, 4, 5, 6}


def test_restated_annual_does_not_make_negative_revenue():
    from edgar_cortical_node._pit import build_series

    doc = {"cik": 4444, "entityName": "RESTATER", "facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        fact("2023-01-01", "2023-09-30", 500, "R3", "2023-11-01", fp="Q3"),
        fact("2023-07-01", "2023-09-30", 170, "R3", "2023-11-01", fp="Q3"),
        fact("2023-01-01", "2023-12-31", 420, "R4", "2024-02-15", form="10-K", fp="FY"),  # disc. ops restated
    ]}}}}}
    s = build_series(parse_companyfacts(doc), "revenue", CONCEPTS["revenue"])
    assert s.filter(pl.col("end") == D(2023, 12, 31), pl.col("period") == "quarter").height == 0
    assert s.filter(pl.col("period") == "annual")["value"].to_list() == [420]


def test_semiannual_filer_gets_halves_and_ttm():
    from edgar_cortical_node._pit import build_series, latest_as_of

    doc = {"cik": 5555, "entityName": "HALFER PLC", "facts": {"ifrs-full": {"Revenue": {"units": {"USD": [
        fact("2023-01-01", "2023-06-30", 400, "H1", "2023-09-01", form="6-K", fp="Q2"),
        fact("2023-01-01", "2023-12-31", 900, "H2", "2024-04-01", form="20-F", fp="FY"),
        fact("2024-01-01", "2024-06-30", 450, "H3", "2024-09-02", form="6-K", fp="Q2", fy=2024),
    ]}}}}}
    s = build_series(parse_companyfacts(doc), "revenue", CONCEPTS["revenue"])
    halves = s.filter(pl.col("period") == "half").sort("end")
    assert halves["value"].to_list() == [400, 500, 450]           # H2 2023 = 900 - 400
    assert halves["ttm"].to_list()[1:] == [900, 950]               # 400 + 500, 500 + 450
    pick = latest_as_of(s, D(2024, 9, 3), ["cik", "item"])
    assert pick["period"][0] == "half" and pick["ttm"][0] == 950
    # A quarterly filer's six-month YTD figure is not reported as a half.
    q = build_series(parse_companyfacts(acme()), "revenue", CONCEPTS["revenue"])
    assert q.filter(pl.col("period") == "half").height == 0


def test_tag_switch_keeps_the_original_filing_date():
    from edgar_cortical_node._pit import build_series

    doc = {"cik": 6666, "entityName": "SWITCHER", "facts": {"us-gaap": {
        "SalesRevenueNet": {"units": {"USD": [fact("2017-04-01", "2017-06-30", 200, "S1", "2017-08-01", fy=2017, fp="Q2")]}},
        "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
            fact("2017-04-01", "2017-06-30", 201, "S2", "2018-08-01", fy=2018, fp="Q2")]}}}}}
    row = build_series(parse_companyfacts(doc), "revenue", CONCEPTS["revenue"]).row(0, named=True)
    assert (row["value"], row["filed"]) == (200, D(2017, 8, 1))       # known in 2017, under the old tag
    latest = build_series(parse_companyfacts(doc), "revenue", CONCEPTS["revenue"], policy="latest").row(0, named=True)
    assert latest["value"] == 201


def test_convenience_translation_never_replaces_the_reporting_currency():
    from edgar_cortical_node._pit import build_series

    years = [("2022", "F1", "2023-07-01"), ("2023", "F2", "2024-07-01"), ("2024", "F3", "2025-07-01")]
    cny = [fact(f"{y}-01-01", f"{y}-12-31", 700 + i, a, d, form="20-F", fp="FY")
           for i, (y, a, d) in enumerate(years)]
    cny.append(fact("2023-01-01", "2023-12-31", 701, "F3", "2025-07-01", form="20-F", fp="FY"))  # comparative
    usd = [fact("2024-01-01", "2024-12-31", 100, "F3", "2025-07-01", form="20-F", fp="FY")]  # same filing
    doc = {"cik": 7777, "entityName": "TRANSLATOR LTD", "facts": {"us-gaap": {"Revenues": {"units": {
        "USD": usd, "CNY": cny}}}}}
    for _ in range(5):  # used to depend on row order
        s = build_series(parse_companyfacts(doc), "revenue", CONCEPTS["revenue"]).sort("end")
        assert s["unit"].to_list() == ["CNY"] * 3 and s["value"].to_list() == [700, 701, 702]
    # A company that switched currency keeps each period in the currency it was filed in.
    doc["facts"]["us-gaap"]["Revenues"]["units"] = {
        "CNY": cny[:2], "USD": [fact("2024-01-01", "2024-12-31", 100, "F3", "2025-07-01", form="20-F", fp="FY")]}
    s = build_series(parse_companyfacts(doc), "revenue", CONCEPTS["revenue"]).sort("end")
    assert s["unit"].to_list() == ["CNY", "CNY", "USD"]


def test_shares_keep_splits_fill_gaps_and_skip_disagreeing_concepts():
    from edgar_cortical_node._pit import build_shares

    def rows(tag, vals):
        tax, name = tag.split(":")
        return [{"cik": "0000004444", "taxonomy": tax, "tag": name, "unit": "shares", "start": None,
                 "end": date.fromisoformat(e), "val": v, "accn": a, "fy": 2020, "fp": "Q1", "form": "10-Q",
                 "filed": date.fromisoformat(f), "frame": None} for e, v, a, f in vals]

    dei = rows("dei:EntityCommonStockSharesOutstanding", [
        ("2019-04-20", 1.00e8, "D1", "2019-05-01"), ("2019-07-20", 1.01e8, "D2", "2019-08-01"),
        ("2019-10-20", 1.01e5, "D3", "2019-11-01"),                       # isolated unit slip
        ("2020-01-20", 1.02e8, "D4", "2020-02-01"), ("2020-04-20", 4.08e8, "D5", "2020-05-01"),  # 4:1 split
        ("2020-07-20", 4.10e8, "D6", "2020-08-01")])
    bs = rows("us-gaap:CommonStockSharesOutstanding", [
        ("2017-12-31", 0.95e8, "B0", "2018-02-15"), ("2018-12-31", 0.98e8, "B1", "2019-02-15"),
        ("2019-03-31", 1.00e8, "D1", "2019-05-01")])                       # overlaps dei: agrees
    ads = rows("us-gaap:WeightedAverageNumberOfSharesOutstandingBasic", [
        ("2016-12-31", 5.0e8, "W0", "2017-02-15"), ("2019-03-31", 5.0e8, "D1", "2019-05-01")])  # 5x off: never mixed
    facts = pl.DataFrame(dei + bs + ads, schema=FACT_SCHEMA_FOR_TEST)
    sh = build_shares(facts).sort("end")
    assert sh["end"].min() == date(2017, 12, 31)                        # filled from the balance sheet
    assert 5.0e8 not in sh["shares"].to_list()                          # disagreeing concept left out
    assert 1.01e5 not in sh["shares"].to_list()                         # slip dropped
    assert 4.08e8 in sh["shares"].to_list() and 1.00e8 in sh["shares"].to_list()   # split kept (no 20x rule)


FACT_SCHEMA_FOR_TEST = {"cik": pl.String, "taxonomy": pl.String, "tag": pl.String, "unit": pl.String,
                        "start": pl.Date, "end": pl.Date, "val": pl.Float64, "accn": pl.String, "fy": pl.Int32,
                        "fp": pl.String, "form": pl.String, "filed": pl.Date, "frame": pl.String}


def submission(cik, name, forms, former=(), tickers=()):
    return {"cik": f"{cik:010d}", "name": name, "entityType": "operating", "sic": "3571",
            "sicDescription": "Electronic Computers", "category": "Large accelerated filer", "fiscalYearEnd": "0930",
            "stateOfIncorporation": "CA", "tickers": list(tickers), "exchanges": ["Nasdaq"] * len(tickers),
            "formerNames": [{"name": n, "from": f"{a}T00:00:00.000Z", "to": f"{b}T00:00:00.000Z"} for n, a, b in former],
            "filings": {"recent": {"form": [f for f, _ in forms], "filingDate": [d for _, d in forms]}}}


class FakeSecWithProfiles(FakeSec):
    def __init__(self, docs, subs):
        super().__init__(docs)
        self.subs = {s["cik"]: s for s in subs}
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for s in subs:
                zf.writestr(f"CIK{s['cik']}.json", orjson.dumps(s))
                zf.writestr(f"CIK{s['cik']}-submissions-001.json", b"{}")   # old-filings page: skipped
        self.sub_zip = buf.getvalue()

    def download(self, url, dest: Path):
        if "submissions" not in url:
            return super().download(url, dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.sub_zip)
        return len(self.sub_zip)

    def get_json(self, url):
        if "/submissions/" in url:
            self.requests.append(url)
            return self.subs.get(url.split("CIK")[1][:10])
        return super().get_json(url)


def test_profiles_bulk_and_refresh(settings):
    subs = [submission(1111, "ACME CORP", [("10-Q", "2023-05-01"), ("10-K", "2024-02-15")],
                       former=[("ACME WIDGETS INC", "2001-01-01", "2015-06-30")], tickers=["ACME"]),
            submission(7777, "JOHN SMITH", [("4", "2023-01-01")])]                     # an individual: left out
    fake = FakeSecWithProfiles([acme()], subs)
    ing = Ingestor(settings, client=fake)
    res = ing.profiles()
    store = EdgarStore(settings=settings)
    p = store.profiles()
    assert res.ok and p["cik"].to_list() == ["0000001111"]
    row = p.row(0, named=True)
    assert row["sic"] == "3571" and row["tickers"] == ["ACME"] and row["last_periodic"] == date(2024, 2, 15)
    names = store.names(1111).sort("valid_from", nulls_last=True)
    assert names["name"].to_list() == ["ACME WIDGETS INC", "ACME CORP"]
    assert names["valid_to"][0] == date(2015, 6, 30) and names["valid_from"][1] == date(2015, 6, 30)
    assert ing.profiles().note.startswith("submissions file unchanged")
    fake.subs["0000001111"]["name"] = "ACME HOLDINGS INC"
    assert ing.refresh_profiles(["0000001111"]) == []
    assert store.profiles(1111)["name"][0] == "ACME HOLDINGS INC"
    from edgar_cortical_node.cli import app
    from typer.testing import CliRunner

    r = CliRunner().invoke(app, ["show", "acme"], env={"EDGAR_DATA_ROOT": str(settings.data_root)})
    assert r.exit_code == 1 and r.output.strip() == ("acme is not a CIK (a number such as 320193): as a "
                                                     "ticker, ACME HOLDINGS INC is CIK 1111 (`cortical show 1111`)")


def test_new_items_and_fallback_tags():
    from edgar_cortical_node._pit import build_series

    fy = dict(form="10-K", fp="FY")
    doc = {"cik": 8888, "entityName": "TAGGER", "facts": {"us-gaap": {
        "PaymentsToAcquireProductiveAssets": {"units": {"USD": [fact("2023-01-01", "2023-12-31", 50, "T1", "2024-02-15", **fy)]}},
        "PaymentsToAcquireRealEstate": {"units": {"USD": [fact("2023-01-01", "2023-12-31", 999, "T1", "2024-02-15", **fy)]}},
        "PaymentsOfOrdinaryDividends": {"units": {"USD": [fact("2023-01-01", "2023-12-31", 20, "T1", "2024-02-15", **fy)]}},
        "CostOfGoodsAndServicesSold": {"units": {"USD": [fact("2023-01-01", "2023-12-31", 300, "T1", "2024-02-15", **fy)]}},
        "AssetsCurrent": {"units": {"USD": [fact(None, "2023-12-31", 900, "T1", "2024-02-15", **fy)]}},
    }}}
    f = parse_companyfacts(doc)
    for item, val in [("capex", 50), ("dividends_paid", 20), ("cost_of_revenue", 300), ("current_assets", 900)]:
        assert build_series(f, item, CONCEPTS[item])["value"].to_list() == [val], item   # acquisitions not capex
    assert {"buybacks", "debt_current", "short_term_borrowings", "interest_expense"} <= set(CONCEPTS)


def test_per_share_quarters_ttm_and_splits():
    from edgar_cortical_node._pit import build_series, build_shares

    eps = [fact("2023-04-01", "2023-06-30", 1.1, "E2", "2023-08-01", fp="Q2"),
           fact("2023-01-01", "2023-09-30", 3.3, "E3", "2023-11-01", fp="Q3"),
           fact("2023-01-01", "2023-06-30", 2.1, "E2", "2023-08-01", fp="Q2"),
           fact("2023-01-01", "2023-12-31", 4.6, "E4", "2024-02-15", form="10-K", fp="FY"),
           fact("2024-01-01", "2024-03-31", 1.4, "E5", "2024-05-01", fy=2024),
           fact("2024-04-01", "2024-06-30", 0.4, "E6", "2024-08-01", fy=2024, fp="Q2")]   # after a 4:1 split
    sh = [fact(None, d, n, a, f) for d, n, a, f in [
        ("2023-07-25", 100, "E2", "2023-08-01"), ("2023-10-25", 100, "E3", "2023-11-01"),
        ("2024-02-01", 100, "E4", "2024-02-15"), ("2024-05-02", 100, "E8", "2024-05-10"),
        ("2024-07-25", 400, "E6", "2024-08-01")]]
    doc = {"cik": 9999, "entityName": "SPLITTER", "facts": {
        "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": sh}}},
        "us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": eps}}}}}
    f = parse_companyfacts(doc)
    s = build_series(f, "eps_diluted", CONCEPTS["eps_diluted"], shares=build_shares(f))
    qs = s.filter(pl.col("period") == "quarter").sort("end")
    assert qs["value"].to_list() == pytest.approx([1.1, 1.2, 1.3, 1.4, 0.4])          # Q3 = 9M - 6M, Q4 = FY - 9M
    assert qs["source"].to_list()[1:3] == ["derived", "derived"]
    ttm = dict(zip(qs["end"].to_list(), qs["ttm"].to_list(), strict=True))
    assert ttm[D(2023, 12, 31)] == 4.6                                    # the reported annual figure
    assert ttm[D(2024, 3, 31)] == pytest.approx(1.2 + 1.3 + 1.4 + 1.1)     # four quarters, one share basis
    assert ttm[D(2024, 6, 30)] is None                                     # straddles the split
    assert s.filter(pl.col("period") == "annual")["ttm"].to_list() == [4.6]


def test_public_float_dated_at_fiscal_year_end_is_moved_back():
    from edgar_cortical_node._pit import build_series

    pf = [fact(None, "2023-06-30", 8e8, "K0", "2024-02-15", form="10-K", fp="FY"),
          fact(None, "2024-03-31", 9e8, "Q1", "2024-05-01"),                                   # a 10-Q copy
          fact(None, "2024-12-31", 1e9, "K1", "2025-02-14", form="10-K", fp="FY"),             # at the year end
          fact(None, "2026-01-20", 1.1e9, "K2", "2026-02-13", form="10-K", fp="FY")]           # after it
    assets = [fact(None, e, 1, a, f, form=form) for e, a, f, form in [
        ("2023-12-31", "K0", "2024-02-15", "10-K"), ("2024-03-31", "Q1", "2024-05-01", "10-Q"),
        ("2024-12-31", "K1", "2025-02-14", "10-K"), ("2025-12-31", "K2", "2026-02-13", "10-K")]]
    doc = {"cik": 1212, "entityName": "FLOATER", "facts": {
        "dei": {"EntityPublicFloat": {"units": {"USD": pf}}}, "us-gaap": {"Assets": {"units": {"USD": assets}}}}}
    s = build_series(parse_companyfacts(doc), "public_float", CONCEPTS["public_float"]).sort("end")
    assert s["end"].to_list() == [D(2023, 6, 30), D(2024, 3, 31), D(2024, 6, 30), D(2026, 1, 20)]
    assert s["source"].to_list() == ["reported", "reported", "redated", "reported"]
    assert s.filter(pl.col("source") == "redated")["filed"].to_list() == [D(2025, 2, 14)]


def test_an_empty_cik_list_means_nothing_not_everything(loaded):
    store = loaded["store"]
    assert store.scan([]).collect().height == 0 and store.scan().collect().height > 0
    assert store.facts([]).height == 0
    for materialized in (True, False):
        assert store.series("revenue", [], materialized=materialized).height == 0
        assert store.shares([], materialized=materialized).height == 0
        assert store.series("revenue", [], materialized=materialized).columns == store.series("revenue").columns
    assert store.as_of(D(2024, 6, 1), []).height == 0


def test_an_empty_cik_list_filters_profiles_and_names(settings):
    layout = EdgarStore(settings=settings).layout
    layout.profiles_file.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({"cik": ["0000000001"]}).write_parquet(layout.profiles_file)
    pl.DataFrame({"cik": ["0000000001"]}).write_parquet(layout.names_file)
    store = EdgarStore(settings=settings)
    assert store.profiles([]).height == 0 and store.profiles().height == 1
    assert store.names([]).height == 0 and store.names().height == 1


# ---------------------------------------------------------------- a bulk refresh that does not happen
def _aged(ing, key="bulk_loaded_at"):
    state = ing.layout.read_state()
    state[key] = "2024-01-01T00:00:00+00:00"
    ing.layout.write_state(state)


def _with_q1(fake):
    fake.docs["0000001111"] = acme(extra_revenue=[fact("2024-01-01", "2024-03-31", 140, "C1", "2024-05-02", fy=2024)])
    fake.indexes["20240502"] = master_index([(1111, "ACME CORP", "10-Q", "20240502", "a.txt")])


@pytest.mark.parametrize("error", [SecError(503, "u"), OSError("disk full"), zipfile.BadZipFile("cut off")])
def test_sync_goes_on_day_by_day_when_the_bulk_refresh_fails(loaded, settings, error, monkeypatch):
    """Once the last bulk load was 30 days old, every nightly sync tried it and nothing else: a
    failing bulk file meant no new filings at all."""
    ing, fake = loaded["ingestor"], loaded["fake"]
    _with_q1(fake)
    _aged(ing)

    def fails(*a, **k):
        raise error

    monkeypatch.setattr(ing, "bulk", fails)
    res = ing.sync(through=D(2024, 5, 3))
    assert not res.ok and "bulk" in res.failed and res.done == 1
    assert q(EdgarStore(settings=settings).series("revenue", ciks=1111), D(2024, 3, 31))["value"] == 140
    assert ing.layout.read_state()["sync_through"] == "2024-05-03"


def test_sync_goes_on_day_by_day_when_the_bulk_file_is_unchanged(loaded, settings):
    ing, fake = loaded["ingestor"], loaded["fake"]
    _with_q1(fake)
    _aged(ing)
    res = ing.sync(through=D(2024, 5, 3))
    assert res.ok and res.done == 1 and res.job == "sync"


def test_sync_takes_a_newer_bulk_file(loaded):
    ing, fake = loaded["ingestor"], loaded["fake"]
    fake.modified = "Sat, 01 Jun 2024 04:00:00 GMT"
    _aged(ing)
    assert ing.sync(through=D(2024, 6, 2)).job == "sync (bulk refresh)"


def test_a_bulk_file_with_far_fewer_companies_is_not_loaded(loaded, settings):
    ing, fake = loaded["ingestor"], loaded["fake"]
    fake.modified, fake.zip_bytes = "Sat, 01 Jun 2024 04:00:00 GMT", make_zip([acme()])
    with pytest.raises(BulkFileError, match="1 companies, 3 are stored"):
        ing.bulk()
    assert EdgarStore(settings=settings).companies().height == 3
    assert ing.bulk(force=True).done == 1                            # on request, as before


def test_filers_profiles_are_refreshed_when_the_bulk_profiles_fail(settings, monkeypatch):
    sub = lambda name: submission(1111, name, [("10-K", "2024-02-15")])  # noqa: E731
    fake = FakeSecWithProfiles([acme()], [sub("ACME CORP")])
    ing = Ingestor(settings, client=fake)
    ing.profiles()
    _aged(ing, "profiles_loaded_at")
    fake.subs["0000001111"]["name"] = "ACME HOLDINGS INC"
    assert "1 profile(s) refreshed" in ing._sync_profiles(["0000001111"])          # unchanged bulk file
    assert EdgarStore(settings=settings).profiles(1111)["name"][0] == "ACME HOLDINGS INC"

    def fails(*a, **k):
        raise zipfile.BadZipFile("cut off")

    monkeypatch.setattr(ing, "profiles", fails)
    fake.subs["0000001111"]["name"] = "ACME INC"
    note = ing._sync_profiles(["0000001111"])
    assert "bulk refresh failed" in note and "1 profile(s) refreshed" in note
    assert EdgarStore(settings=settings).profiles(1111)["name"][0] == "ACME INC"


def test_a_submissions_file_with_far_fewer_companies_is_not_loaded(settings):
    subs = [submission(c, f"CO {c}", [("10-K", "2024-02-15")]) for c in (1111, 2222, 3333)]
    ing = Ingestor(settings, client=FakeSecWithProfiles([acme()], subs))
    ing.profiles()
    fake = FakeSecWithProfiles([acme()], subs[:1])
    fake.modified = "Sat, 01 Jun 2024 04:00:00 GMT"
    with pytest.raises(BulkFileError, match="1 companies, 3 are stored"):
        Ingestor(settings, client=fake).profiles()
    assert EdgarStore(settings=settings).profiles().height == 3


def test_cli_backfill_says_why_a_bulk_file_was_refused(loaded, settings, monkeypatch):
    from edgar_cortical_node import _ingest
    from edgar_cortical_node.cli import app
    from typer.testing import CliRunner

    fake = loaded["fake"]
    fake.modified, fake.zip_bytes = "Sat, 01 Jun 2024 04:00:00 GMT", make_zip([acme()])
    monkeypatch.setattr(_ingest, "SecClient", lambda *a, **k: fake)
    r = CliRunner().invoke(app, ["backfill"], env={"EDGAR_DATA_ROOT": str(settings.data_root)})
    assert r.exit_code == 1 and "not loaded" in r.output and not isinstance(r.exception, RuntimeError)
