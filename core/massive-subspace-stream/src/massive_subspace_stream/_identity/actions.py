"""Map Massive's splits and dividends to securities and compute dividend factors per security.

Massive files a company's historical actions under its *current* ticker (United Technologies'
2004-2020 dividends appear under RTX), and sometimes under the old ticker too. So an action is
assigned to:
1. the security whose last ticker is the action's ticker and whose life covers the date
   (when several do, the one still trading, else the ticker's holder on that date);
2. otherwise the security holding that ticker on that date (with a few days of grace, since a
   final dividend can come after the last trade);
3. otherwise nothing (counted as unmapped or ambiguous).
Duplicates are then dropped per security.
"""

from __future__ import annotations

import math

import polars as pl

from .build import map_to_security

GRACE_DAYS = 7


def map_actions(actions: pl.DataFrame, date_col: str, master: pl.DataFrame,
                securities: pl.DataFrame, grace_days: int = GRACE_DAYS) -> pl.DataFrame:
    """Add `security_id` and `mapped_by` to an actions table that has `ticker` and `date_col`."""
    a = actions.filter(pl.col(date_col).is_not_null()).with_row_index("__row")
    sec = securities.select("security_id", "last_ticker", "first_trade", "last_trade", "active")
    cur = (a.select("__row", "ticker", date_col)
           .join(sec, left_on="ticker", right_on="last_ticker")
           .filter(pl.col(date_col) >= pl.col("first_trade"),
                   pl.col("active") | (pl.col(date_col) <= pl.col("last_trade") + pl.duration(days=grace_days)))
           .group_by("__row")
           .agg(pl.col("security_id").alias("__cand"),
                pl.col("security_id").filter(pl.col("active")).alias("__cand_active")))
    holder = (map_to_security(a.select("__row", "ticker", date_col), master, date_col, grace_days)
              .select("__row", pl.col("security_id").alias("__holder")))
    j = a.join(cur, on="__row", how="left").join(holder, on="__row", how="left")
    n = pl.col("__cand").list.len().fill_null(0)
    n_active = pl.col("__cand_active").list.len().fill_null(0)
    holder_in = pl.col("__cand").list.contains(pl.col("__holder")).fill_null(False)
    sid = (pl.when(n == 1).then(pl.col("__cand").list.first())
           .when((n > 1) & (n_active == 1)).then(pl.col("__cand_active").list.first())
           .when((n > 1) & holder_in).then(pl.col("__holder"))
           .when(n == 0).then(pl.col("__holder"))
           .otherwise(None))
    how = (pl.when(n == 1).then(pl.lit("current_ticker"))
           .when((n > 1) & (n_active == 1)).then(pl.lit("current_ticker"))
           .when((n > 1) & holder_in).then(pl.lit("holder"))
           .when((n == 0) & pl.col("__holder").is_not_null()).then(pl.lit("holder"))
           .when(n > 1).then(pl.lit("ambiguous"))
           .otherwise(pl.lit("unmapped")))
    return (j.with_columns(sid.alias("security_id"), how.alias("mapped_by"))
            .drop("__row", "__cand", "__cand_active", "__holder"))


MALFORMED_STOCK_DIVIDEND = 10.0


def fix_stock_dividends(splits: pl.DataFrame) -> pl.DataFrame:
    """Massive records some stock dividends as 1 -> N instead of (N-1) -> N (TotalEnergies'
    scrip dividends appear as 1 -> 91.6, a 91-for-1 split). A stock dividend above 900% is not
    plausible: read those as (N-1) -> N. But Massive also files some real splits this way
    (Alphabet 1 -> 20 in 2022, O'Reilly 1 -> 15 in 2025), so such rows keep their literal
    reading in `__split_from_literal` for `read_stock_dividends` to choose from the price."""
    if "adjustment_type" not in splits.columns or splits.is_empty():
        return splits.with_columns(pl.lit(None, pl.Float64).alias("__split_from_literal"))
    bad = ((pl.col("adjustment_type") == "stock_dividend") & (pl.col("split_from") == 1)
           & (pl.col("split_to") > MALFORMED_STOCK_DIVIDEND))
    return splits.with_columns(pl.when(bad).then(pl.col("split_from")).otherwise(None)
                               .cast(pl.Float64).alias("__split_from_literal"),
                               pl.when(bad).then(pl.col("split_to") - 1).otherwise(pl.col("split_from"))
                               .alias("split_from"))


def mapped_splits(splits: pl.DataFrame, master: pl.DataFrame, securities: pl.DataFrame,
                  overrides: pl.DataFrame | None = None) -> pl.DataFrame:
    """security_id, ticker, execution_date, split_from, split_to, source (one row per security and date)."""
    cols = ["ticker", "execution_date", "split_from", "split_to", "__split_from_literal"]
    if splits.height:
        splits = fix_stock_dividends(splits.cast({"split_from": pl.Float64, "split_to": pl.Float64}))
    base = splits.select(cols).with_columns(pl.lit("massive").alias("source")) if splits.height \
        else pl.DataFrame(schema={"ticker": pl.String, "execution_date": pl.Date, "split_from": pl.Float64,
                                  "split_to": pl.Float64, "__split_from_literal": pl.Float64,
                                  "source": pl.String})
    m = map_actions(base.cast({"split_from": pl.Float64, "split_to": pl.Float64}), "execution_date",
                    master, securities)
    if overrides is not None and overrides.height:
        ov = overrides.filter(pl.col("action") == "split").select(
            "ticker", pl.col("date").alias("execution_date"), pl.col("split_from").cast(pl.Float64),
            pl.col("split_to").cast(pl.Float64), pl.lit("override").alias("source"))
        if ov.height:
            ovm = map_to_security(ov, master, "execution_date").with_columns(pl.lit("override").alias("mapped_by"))
            m = pl.concat([ovm, m], how="diagonal_relaxed")  # overrides win the de-duplication
    return (m.filter(pl.col("security_id").is_not_null() & (pl.col("split_to") > 0))
            .unique(["security_id", "execution_date"], keep="first", maintain_order=True)
            .select("security_id", "ticker", "execution_date", "split_from", "split_to", "source", "mapped_by",
                    "__split_from_literal")
            .sort("security_id", "execution_date"))


PRICE_CHECK_MIN = 1.25   # splits closer to 1 than this are not checked against prices
PRICE_CHECK_GAP = 10     # days: the bars on both sides must be this close to the split


def _closes_around(t: pl.DataFrame, closes: pl.LazyFrame) -> pl.DataFrame:
    """t (security_id, execution_date, ...) + `close_before` (the last close before the date),
    `first_day` (the first day with a close on or after it) and `seen`: log of the close before
    over that day's close, null unless the two are within PRICE_CHECK_GAP days."""
    px = (closes.filter(pl.col("security_id").is_in(t["security_id"].unique().to_list()) & pl.col("close").gt(0))
          .select("security_id", "date", "close").collect().sort("date"))
    t = t.sort("execution_date").with_columns((pl.col("execution_date") - pl.duration(days=1)).alias("__before"))
    t = t.join_asof(px.rename({"date": "__d0", "close": "__c0"}), left_on="__before", right_on="__d0",
                    by="security_id", strategy="backward", check_sortedness=False)
    t = t.join_asof(px.rename({"date": "__d1", "close": "__c1"}), left_on="execution_date", right_on="__d1",
                    by="security_id", strategy="forward", check_sortedness=False)
    testable = pl.col("__c0").is_not_null() & pl.col("__c1").is_not_null() & (
        (pl.col("__d1") - pl.col("__d0")).dt.total_days() <= PRICE_CHECK_GAP)
    return (t.with_columns(pl.when(testable).then((pl.col("__c0") / pl.col("__c1")).log()).alias("seen"))
            .rename({"__c0": "close_before", "__d1": "first_day"}).drop("__before", "__d0", "__c1"))


def read_stock_dividends(splits: pl.DataFrame, closes: pl.LazyFrame) -> pl.DataFrame:
    """Choose the reading of each 1 -> N stock dividend `fix_stock_dividends` flagged: the
    literal 1 -> N split when the security's close falls by nearer N than N/(N-1) across the
    date (Alphabet: 2,236 -> 109 on 1 -> 20), else (N-1) -> N (TotalEnergies: flat). Rows
    without bars on both sides keep (N-1) -> N. Drops `__split_from_literal`."""
    lit = "__split_from_literal"
    if lit not in splits.columns:
        return splits
    flagged = splits.filter(pl.col(lit).is_not_null())
    if flagged.is_empty():
        return splits.drop(lit)
    t = _closes_around(flagged.select("security_id", "execution_date", "split_from", "split_to", lit), closes)
    as_split = (pl.col("seen") - (pl.col("split_to") / pl.col(lit)).log()).abs() < (
        pl.col("seen") - (pl.col("split_to") / pl.col("split_from")).log()).abs()
    t = t.filter(as_split.fill_null(False)).select("security_id", "execution_date", pl.col(lit).alias("__literal"))
    return (splits.join(t, on=["security_id", "execution_date"], how="left")
            .with_columns(pl.coalesce("__literal", "split_from").alias("split_from"))
            .drop("__literal", lit))


def check_splits_against_prices(splits: pl.DataFrame, closes: pl.LazyFrame) -> pl.DataFrame:
    """Drop mapped splits the security's own price contradicts: a real split moves the close
    by about the split ratio; when the price is flat across it (or moves the other way), the
    record belongs to another company or is wrong (Health Care REIT never had the 1-for-165
    reverse split mapped to it). Splits without bars close on both sides, and overrides, stay.
    Adds `price_check` (confirmed, unchecked)."""
    if splits.is_empty():
        return splits.with_columns(pl.lit(None, pl.String).alias("price_check"))
    k = (pl.col("split_to") / pl.col("split_from")).log()
    test = splits.filter((k.abs() > math.log(PRICE_CHECK_MIN)) & (pl.col("source") != "override"))
    t = _closes_around(test.select("security_id", "execution_date", k.alias("__k")), closes)
    t = t.with_columns(pl.when(pl.col("seen").is_null()).then(pl.lit("unchecked"))
                       .when((pl.col("seen") - pl.col("__k")).abs() < pl.col("seen").abs()).then(pl.lit("confirmed"))
                       .otherwise(pl.lit("contradicted")).alias("price_check"))
    out = splits.join(t.select("security_id", "execution_date", "price_check"),
                      on=["security_id", "execution_date"], how="left")
    return (out.with_columns(pl.col("price_check").fill_null("unchecked"))
            .filter(pl.col("price_check") != "contradicted"))


def _massive_step_factor(dividends: pl.DataFrame) -> pl.DataFrame:
    """Per-dividend factor implied by Massive's cumulative `historical_adjustment_factor`."""
    if "historical_adjustment_factor" not in dividends.columns:
        return dividends.with_columns(pl.lit(None, pl.Float64).alias("__massive_factor"))
    d = dividends.sort("ticker", "ex_dividend_date")
    haf = pl.col("historical_adjustment_factor")
    nxt = haf.shift(-1).over("ticker")
    return d.with_columns(pl.when(nxt.is_null()).then(haf).otherwise(haf / nxt).alias("__massive_factor"))


DUE_BILL_SHARE = 0.2     # a dividend of this share of the price may trade with due bills (exchange rule: 25%)
RATIO_DAYS = 40          # a split ratio filed as cash comes at most this long before the split
BASIS_MIN_SPLIT = 1.2    # same-day splits closer to 1 than this do not change a dividend's factor much
BASIS_NEIGHBOUR_DAYS = 400


def real_ex_dates(dividends: pl.DataFrame, closes: pl.LazyFrame, splits: pl.DataFrame) -> pl.DataFrame:
    """Large dividends trade with due bills until they are paid, and go ex on the first trading day
    after the pay date; Massive lists some under the date they would otherwise have had (SITE
    Centers 2025: listed 08-15, ex 09-02). Such a row moves to that day when the price says so: it
    was about flat on the listed date and fell by the dividend on the first day after payment, with no
    split around the two. Adds `listed_ex_date`."""
    d = dividends.with_row_index("__row").with_columns(pl.col("ex_dividend_date").alias("listed_ex_date"))
    t = d.filter(pl.col("cash_amount") > 0, pl.col("currency").is_null() | (pl.col("currency") == "USD"),
                 pl.col("pay_date") >= pl.col("ex_dividend_date")).select(
        "__row", "security_id", "cash_amount", "pay_date", pl.col("ex_dividend_date").alias("execution_date"))
    split = (t.join(splits.select("security_id", pl.col("execution_date").alias("__split")), on="security_id")
             .filter(pl.col("__split") >= pl.col("execution_date") - pl.duration(days=PRICE_CHECK_GAP),
                     pl.col("__split") <= pl.col("pay_date") + pl.duration(days=PRICE_CHECK_GAP)))
    t = t.join(split, on="__row", how="anti")
    if t.is_empty():
        return d.drop("__row")
    # The fall the dividend makes; `seen` is measured the same way around (a fall is positive).
    share = pl.col("cash_amount") / pl.col("close_before")
    k = -(1 - share).log()
    t = (_closes_around(t, closes).filter(share >= DUE_BILL_SHARE, share < 1, pl.col("seen").abs() < k / 2)
         .select("__row", "security_id", "cash_amount", (pl.col("pay_date") + pl.duration(days=1)).alias("execution_date")))
    if t.is_empty():
        return d.drop("__row")
    moved = (_closes_around(t, closes).filter(share < 1, pl.col("seen").is_between(k / 2, k * 1.5))
             .select("__row", pl.col("first_day").alias("__ex")))
    return (d.join(moved, on="__row", how="left")
            .with_columns(pl.coalesce("__ex", "ex_dividend_date").alias("ex_dividend_date")).drop("__row", "__ex"))


def drop_split_ratios(dividends: pl.DataFrame, splits: pl.DataFrame) -> pl.DataFrame:
    """Drop split ratios filed as cash (Claire's 2003-12-22: "$2.00", a 2-for-1 split): rows of
    unknown type whose amount is exactly the ratio of a forward split on or soon after their date."""
    k = (pl.col("split_to") / pl.col("split_from")).alias("__k")
    s = splits.select("security_id", "execution_date", k).filter(pl.col("__k") > 1)
    d = dividends.with_row_index("__row")
    bad = (d.filter(pl.col("distribution_type").is_null() | (pl.col("distribution_type") == "unknown"))
           .join(s, on="security_id")
           .filter((pl.col("execution_date") - pl.col("ex_dividend_date")).dt.total_days().is_between(0, RATIO_DAYS),
                   (pl.col("cash_amount") - pl.col("__k")).abs() < 1e-6).select("__row").unique())
    return d.join(bad, on="__row", how="anti").sort("__row").drop("__row")


def cash_before_split(dividends: pl.DataFrame, splits: pl.DataFrame) -> pl.DataFrame:
    """Add `__cash`: the amount per share held before the ex-date, which the previous close prices.
    On the day of a split Massive has some regular dividends per new share (Avon 2004-06-01: 0.14
    after a 2-for-1, 0.28 before). Those are the ones that fit the security's dividends before and
    after (the later ones times the ratio) better per new share than per old."""
    d = dividends.with_row_index("__row").with_columns(pl.col("cash_amount").alias("__cash"))
    k = (pl.col("split_to") / pl.col("split_from")).alias("__k")
    regular = pl.col("distribution_type").is_null() | pl.col("distribution_type").is_in(["recurring", "unknown"])
    paid = d.filter(regular, pl.col("cash_amount") > 0)
    t = (paid.join(splits.select("security_id", pl.col("execution_date").alias("ex_dividend_date"), k),
                   on=["security_id", "ex_dividend_date"])
         .filter(pl.col("__k").log().abs() > math.log(BASIS_MIN_SPLIT))
         .select("__row", "security_id", "__k", pl.col("ex_dividend_date").alias("__ex"), pl.col("cash_amount").alias("__c")))
    if t.is_empty():
        return d.drop("__row")
    near = t.join(paid.select("security_id", "ex_dividend_date", "cash_amount"), on="security_id")
    gap = (pl.col("ex_dividend_date") - pl.col("__ex")).dt.total_days()
    near = near.filter(gap != 0, gap.abs() <= BASIS_NEIGHBOUR_DAYS).with_columns(gap.alias("__gap"))
    near = (near.sort(pl.col("__gap").abs())
            .group_by("__row", pl.col("__gap") > 0, maintain_order=True).first()
            .with_columns(pl.when(pl.col("__gap")).then(pl.col("cash_amount") * pl.col("__k"))
                          .otherwise(pl.col("cash_amount")).alias("__want")))
    off_old = (pl.col("__c") / pl.col("__want")).log().abs().mean()
    off_new = (pl.col("__c") * pl.col("__k") / pl.col("__want")).log().abs().mean()
    per_new = (near.group_by("__row").agg(pl.col("__k").first(), off_old.alias("__old"), off_new.alias("__new"))
               .filter(pl.col("__new") < pl.col("__old") - 0.01, pl.col("__new") < math.log(BASIS_MIN_SPLIT) * 1.5)
               .select("__row", "__k"))
    return (d.join(per_new, on="__row", how="left").sort("__row")
            .with_columns((pl.col("__cash") * pl.col("__k").fill_null(1.0)).alias("__cash")).drop("__row", "__k"))


def mapped_dividends(dividends: pl.DataFrame, master: pl.DataFrame, securities: pl.DataFrame,
                     closes: pl.LazyFrame, splits: pl.DataFrame) -> pl.DataFrame:
    """One row per security, ex-date and amount, with `factor` = 1 - cash / previous close, on the
    real ex-date (`real_ex_dates`; Massive's is `listed_ex_date`) and in the shares of the previous
    close (`cash_before_split`; `cash_amount` stays as listed). `splits`: the mapped splits.

    `closes` has security_id, date, close (raw daily closes). Non-USD dividends and rows
    without a usable previous close fall back to the factor implied by Massive's cumulative one.
    """
    want = ["ticker", "ex_dividend_date", "pay_date", "cash_amount", "currency", "distribution_type",
            "historical_adjustment_factor"]
    d = dividends.select([c for c in want if c in dividends.columns])
    for c, t in (("ticker", pl.String), ("ex_dividend_date", pl.Date), ("pay_date", pl.Date), ("cash_amount", pl.Float64),
                 ("currency", pl.String), ("distribution_type", pl.String),
                 ("historical_adjustment_factor", pl.Float64)):
        d = d.with_columns(pl.col(c).cast(t) if c in d.columns else pl.lit(None, t).alias(c))
    d = _massive_step_factor(d.filter(pl.col("ex_dividend_date").is_not_null()))
    m = (map_actions(d, "ex_dividend_date", master, securities)
         .filter(pl.col("security_id").is_not_null()))
    # Once each, on its real date: some are listed under that one and an earlier one (TEGS 2021).
    m = (real_ex_dates(drop_split_ratios(m, splits), closes, splits)
         .with_columns(pl.col("cash_amount").round(6).alias("__cash"))
         .unique(["security_id", "ex_dividend_date", "__cash"], keep="first", maintain_order=True)
         .drop("__cash"))
    m = cash_before_split(m, splits)
    prev = (m.lazy().with_columns((pl.col("ex_dividend_date") - pl.duration(days=1)).alias("__d")).sort("__d")
            .join_asof(closes.select("security_id", pl.col("date").alias("__d"), pl.col("close").alias("prev_close"))
                       .sort("__d"), on="__d", by="security_id", strategy="backward", check_sortedness=False)
            .drop("__d").collect())
    usd = pl.col("currency").is_null() | (pl.col("currency") == "USD")
    cash = pl.col("__cash")
    own_ok = usd & (pl.col("prev_close") > 0) & (cash > 0) & (cash < pl.col("prev_close"))
    mf = pl.col("__massive_factor")
    massive_ok = (mf > 0) & (mf <= 1)
    return (prev.with_columns(
                pl.when(own_ok).then(1 - cash / pl.col("prev_close"))
                .when(massive_ok).then(mf).otherwise(1.0).alias("factor"),
                pl.when(own_ok).then(pl.lit("price")).when(massive_ok).then(pl.lit("massive"))
                .otherwise(pl.lit("none")).alias("factor_source"))
            .rename({"historical_adjustment_factor": "massive_cumulative_factor",
                     "__massive_factor": "massive_factor"})
            .drop("__cash", "pay_date")
            .sort("security_id", "ex_dividend_date"))
