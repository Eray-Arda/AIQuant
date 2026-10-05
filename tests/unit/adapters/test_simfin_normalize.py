"""SimFin normalization: schema contract, units, quote rules, statement_version mapping."""

from __future__ import annotations

import csv
import importlib.util
import io
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import polars as pl
import pytest

from aiquant.adapters.errors import ParseError, UnitsError
from aiquant.adapters.simfin import SIMFIN_TABLES, SimfinTable, TableKind, table_by_name
from aiquant.adapters.simfin_normalize import (
    annotate_statement_clocks,
    check_units,
    classify_vintage,
    extract_member,
    normalize_bars,
    read_table,
    statements_to_long,
    to_statement_versions,
)
from aiquant.pit import (
    JoinStatus,
    MissingDetail,
    Panel,
    PeriodRule,
    Route,
    VintageStatus,
    as_of_join_one,
    validate_dataset,
)

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic" / "wp4"
INGESTED = datetime(2026, 10, 4, 12, 0, tzinfo=UTC)


def _load_synthetic() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "wp4_synth_norm", _FIXTURES / "synthetic_simfin.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp4_synth_norm"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def syn() -> ModuleType:
    return _load_synthetic()


def _write(tmp_path: Path, table: SimfinTable, text: str) -> Path:
    path = tmp_path / table.csv_member
    path.write_bytes(text.encode("utf-8"))
    return path


def _wide(tmp_path: Path, syn: ModuleType, name: str) -> tuple[SimfinTable, pl.DataFrame]:
    table = table_by_name(name)
    path = _write(tmp_path, table, syn.build_tables()[name])
    return table, read_table(path, table)


# --- schema contract per table ----------------------------------------------------------------


@pytest.mark.parametrize("table", SIMFIN_TABLES, ids=lambda t: t.logical_name)
def test_every_table_loads_with_the_exact_schema(
    tmp_path: Path, syn: ModuleType, table: SimfinTable
) -> None:
    frame = read_table(_write(tmp_path, table, syn.build_tables()[table.logical_name]), table)
    assert frame.columns == list(table.columns)  # all source columns kept, same order
    assert frame.height > 0


def test_dtypes_are_typed(tmp_path: Path, syn: ModuleType) -> None:
    _, bars = _wide(tmp_path, syn, "shareprices_daily")
    assert bars.schema["Date"] == pl.Date
    assert bars.schema["Close"] == pl.Float64
    assert bars.schema["Volume"] == pl.Int64
    _, income = _wide(tmp_path, syn, "income_annual")
    assert income.schema["Report Date"] == pl.Date
    assert income.schema["Revenue"] == pl.Int64
    assert income.schema["Fiscal Period"] == pl.Utf8


def test_header_change_is_rejected(tmp_path: Path, syn: ModuleType) -> None:
    table = table_by_name("industries")
    text = syn.build_tables()["industries"]
    for bad in (
        text.replace("Sector", "Sektor", 1),
        text.replace("Sector", "Sector;Extra", 1),
        text.replace("Industry;Sector", "Sector;Industry", 1),
    ):
        with pytest.raises(ParseError, match="header"):
            read_table(_write(tmp_path, table, bad), table)


def test_malformed_cell_and_null_key_are_rejected(tmp_path: Path, syn: ModuleType) -> None:
    table = table_by_name("shareprices_daily")
    text = syn.build_tables()["shareprices_daily"]
    with pytest.raises(ParseError, match="schema"):
        read_table(_write(tmp_path, table, text.replace(";1000;", ";abc;", 1)), table)
    with pytest.raises(ParseError):
        read_table(_write(tmp_path, table, text.replace("2024-01-03", "2024-13-45", 1)), table)
    comp = table_by_name("companies")
    ctext = syn.build_tables()["companies"]
    first_id = "9000001"
    with pytest.raises(ParseError, match="null"):
        read_table(_write(tmp_path, comp, ctext.replace(f";{first_id};", ";;", 1)), comp)


def test_companies_multiline_text_is_one_record(tmp_path: Path, syn: ModuleType) -> None:
    _, companies = _wide(tmp_path, syn, "companies")
    assert companies.height == 15
    assert "\r\n" in str(companies["Business Summary"][0])
    assert companies.filter(pl.col("Ticker").is_null()).height == 1  # the tickerless record


def test_extract_member_verifies_and_reuses(tmp_path: Path, syn: ModuleType) -> None:
    table = table_by_name("industries")
    zip_path = tmp_path / "x.zip"
    zip_path.write_bytes(syn.make_zip(table.csv_member, syn.build_tables()["industries"]))
    first = extract_member(zip_path, table, tmp_path / "work")
    stamp = first.stat().st_mtime_ns
    second = extract_member(zip_path, table, tmp_path / "work")
    assert first == second
    assert second.stat().st_mtime_ns == stamp  # reused, not rewritten
    wrong = table_by_name("companies")
    with pytest.raises(ParseError):
        extract_member(zip_path, wrong, tmp_path / "work2")


# --- units ------------------------------------------------------------------------------------


def test_usd_only_passes(tmp_path: Path, syn: ModuleType) -> None:
    table, frame = _wide(tmp_path, syn, "income_annual")
    check_units(frame, table)
    ctable, companies = _wide(tmp_path, syn, "companies")
    check_units(companies, ctable)


def test_unit_mismatch_is_rejected(tmp_path: Path, syn: ModuleType) -> None:
    table, frame = _wide(tmp_path, syn, "income_annual")
    eur = frame.with_columns(
        Currency=pl.when(pl.int_range(pl.len()) == 0)
        .then(pl.lit("EUR"))
        .otherwise(pl.col("Currency"))
    )
    with pytest.raises(UnitsError, match="EUR"):
        check_units(eur, table)
    all_eur = frame.with_columns(Currency=pl.lit("EUR"))
    with pytest.raises(UnitsError, match="no explicit conversion"):
        check_units(all_eur, table)
    ctable, companies = _wide(tmp_path, syn, "companies")
    with pytest.raises(UnitsError):
        check_units(companies.with_columns(**{"Main Currency": pl.lit("GBP")}), ctable)


# --- bars: missing is not zero ----------------------------------------------------------------


def test_zero_ohlc_is_missing_not_price(tmp_path: Path, syn: ModuleType) -> None:
    _, raw = _wide(tmp_path, syn, "shareprices_daily")
    bars = normalize_bars(raw)
    cc = bars.filter(pl.col("SimFinId") == 9000003)
    no_trade = cc.filter(pl.col("Date") == date(2024, 1, 10)).row(0, named=True)
    with_volume = cc.filter(pl.col("Date") == date(2024, 1, 11)).row(0, named=True)
    assert no_trade["quote_status"] == "missing"
    assert no_trade["missing_reason"] == "no_trade"
    assert no_trade["missing_detail"] == "zero_ohlc_zero_volume"
    assert with_volume["quote_status"] == "missing"
    assert with_volume["missing_reason"] == "unknown"
    assert with_volume["missing_detail"] == "zero_ohlc_with_positive_volume"
    # source columns are untouched (lossless): the vendor zero is still in its own column
    assert no_trade["Close"] == 0.0
    assert bars.filter(pl.col("quote_status") == "missing").height == 2
    ok = bars.filter(pl.col("quote_status") == "ok")
    assert ok.filter(pl.col("missing_reason").is_not_null()).height == 0
    assert set(raw.columns) <= set(bars.columns)
    assert bars["price_basis"].unique().to_list() == ["split_adjusted_not_raw_as_of_download"]


def test_quality_flags_and_blank_prices() -> None:
    raw = pl.DataFrame(
        {
            "Ticker": ["A", "A", "A", "A"],
            "SimFinId": [1, 1, 1, 1],
            "Date": [date(2024, 1, d) for d in (2, 3, 4, 5)],
            "Open": [10.0, 10.0, 0.0, None],
            "High": [10.5, 10.5, 0.5, 10.0],
            "Low": [9.5, 9.5, 0.0, 9.0],
            "Close": [10.0, 10.0, 0.5, 9.5],
            "Adj. Close": [10.0, 0.0, 0.5, 9.5],
            "Volume": [0, 100, 100, 100],
            "Dividend": [None, 0.0, None, None],
            "Shares Outstanding": [None, None, None, None],
        }
    )
    bars = normalize_bars(raw)
    rows = {r["Date"].day: r for r in bars.iter_rows(named=True)}
    assert rows[2]["flag_zero_volume"] is True
    assert rows[2]["quote_status"] == "ok"
    assert rows[3]["flag_adj_close_zero_with_close"] is True
    assert rows[3]["flag_dividend_rounded_to_zero"] is True
    assert rows[4]["flag_partial_zero_price"] is True
    assert rows[4]["quote_status"] == "ok"
    assert rows[5]["quote_status"] == "missing"
    assert rows[5]["missing_detail"] == "blank_price_field"
    assert rows[5]["missing_reason"] == "unknown"


# --- statements -> statement_version ----------------------------------------------------------


def _long(tmp_path: Path, syn: ModuleType, name: str):  # type: ignore[no-untyped-def]
    table, wide = _wide(tmp_path, syn, name)
    annotated = annotate_statement_clocks(wide, table, ingested_at=INGESTED)
    return (
        table,
        annotated,
        statements_to_long(annotated, table, snapshot_id="simfin-0123456789abcdef"),
    )


def test_annotation_adds_clocks_without_dropping_source_columns(
    tmp_path: Path, syn: ModuleType
) -> None:
    table, annotated, _ = _long(tmp_path, syn, "income_annual")
    assert set(table.columns) <= set(annotated.columns)
    for column in ("event_time", "published_at", "available_at", "vintage_status", "reject_reason"):
        assert column in annotated.columns


def test_availability_follows_d9_filing_date_rule(tmp_path: Path, syn: ModuleType) -> None:
    _, annotated, _ = _long(tmp_path, syn, "income_annual")
    row = annotated.filter(
        (pl.col("SimFinId") == 9000001) & (pl.col("Report Date") == date(2023, 12, 31))
    ).row(0, named=True)
    # filed Wednesday 2024-02-14: usable at the close of the first session after that day
    assert row["published_at"] == datetime(2024, 2, 14, 5, 0, tzinfo=UTC)  # NY midnight (EST)
    assert row["available_at"] == datetime(2024, 2, 15, 21, 0, tzinfo=UTC)  # Thu close, EST
    assert row["event_time"] == datetime(2024, 1, 1, 0, 0, tzinfo=UTC)  # day after the period end
    assert row["ingested_at"] == INGESTED
    first = annotated.filter(
        (pl.col("SimFinId") == 9000001) & (pl.col("Report Date") == date(2022, 12, 31))
    ).row(0, named=True)
    # a restated row carries the availability of its RESTATED date: the value in hand was
    # published then; the availability of the original publish date is kept separately
    assert first["publish_available_at"] == datetime(2023, 2, 16, 21, 0, tzinfo=UTC)
    assert first["restated_available_at"] == datetime(2024, 2, 15, 21, 0, tzinfo=UTC)
    assert first["available_at"] == first["restated_available_at"]
    assert first["availability_basis"] == "restated_date"
    assert first["published_at"] == datetime(2023, 2, 15, 5, 0, tzinfo=UTC)  # original filing clock
    assert row["restated_available_at"] is None  # restated == publish
    assert row["availability_basis"] == "publish_date"
    assert row["available_at"] == row["publish_available_at"]


def test_publish_before_period_end_is_rejected_not_a_version(
    tmp_path: Path, syn: ModuleType
) -> None:
    _, annotated, long = _long(tmp_path, syn, "income_annual")
    bad = annotated.filter(pl.col("reject_reason").is_not_null())
    assert bad.height == 1
    assert bad.row(0, named=True)["SimFinId"] == 9000012
    assert bad.row(0, named=True)["reject_reason"] == "publish_date_before_period_end"
    rejected_period = long.versions.filter(
        (pl.col("simfin_id") == 9000012) & (pl.col("period_end") == date(2022, 12, 31))
    )
    assert rejected_period.height == 0
    missing = long.missing.filter(pl.col("scope") == "row")
    assert missing.height == 1
    assert missing.row(0, named=True)["reason"] == "schema_error"


def test_null_dates_are_rejected_as_unusable_availability(tmp_path: Path, syn: ModuleType) -> None:
    table, wide = _wide(tmp_path, syn, "income_annual")
    nulled = wide.with_columns(
        **{
            "Publish Date": pl.when(pl.int_range(pl.len()) == 0)
            .then(None)
            .otherwise(pl.col("Publish Date"))
        }
    )
    annotated = annotate_statement_clocks(nulled, table, ingested_at=INGESTED)
    reasons = annotated["reject_reason"].drop_nulls().to_list()
    assert "no_usable_availability_timestamp" in reasons


def test_out_of_calendar_publish_date_is_rejected(tmp_path: Path, syn: ModuleType) -> None:
    table, wide = _wide(tmp_path, syn, "income_annual")
    late = wide.with_columns(
        **{
            "Publish Date": pl.when(pl.int_range(pl.len()) == 0)
            .then(pl.lit(date(2030, 1, 4)))
            .otherwise(pl.col("Publish Date"))
        }
    )
    annotated = annotate_statement_clocks(late, table, ingested_at=INGESTED)
    assert "availability_not_derivable" in annotated["reject_reason"].drop_nulls().to_list()


def test_blank_cell_is_missing_with_reason_never_zero(tmp_path: Path, syn: ModuleType) -> None:
    _, _, long = _long(tmp_path, syn, "income_annual")
    cells = long.missing.filter(pl.col("scope") == "cell")
    assert cells.height > 0
    assert set(cells["reason"].to_list()) == {"unknown"}
    assert set(cells["detail"].to_list()) == {"vendor_blank"}
    blank = cells.filter(
        (pl.col("simfin_id") == 9000003)
        & (pl.col("report_date") == date(2022, 12, 31))
        & (pl.col("source_column") == "Research & Development")
    )
    assert blank.height == 1
    absent = long.versions.filter(
        (pl.col("simfin_id") == 9000003)
        & (pl.col("period_end") == date(2022, 12, 31))
        & (pl.col("source_column") == "Research & Development")
    )
    assert absent.height == 0  # no zero row was invented
    assert long.versions["value"].null_count() == 0


def test_every_row_is_an_unverified_vintage_with_documented_evidence(
    tmp_path: Path, syn: ModuleType
) -> None:
    _, _, long = _long(tmp_path, syn, "income_annual")
    assert set(long.versions["vintage_status"].to_list()) == {"restated_unknown_vintage"}
    evidence = {
        (r["period_end"], r["simfin_id"]): r["vendor_vintage_evidence"]
        for r in long.versions.unique(subset=["simfin_id", "period_end"]).iter_rows(named=True)
    }
    assert evidence[(date(2022, 12, 31), 9000001)] == "restated_after_publish"
    assert evidence[(date(2023, 12, 31), 9000001)] == "never_restated_per_vendor"
    assert evidence[(date(2022, 12, 31), 9000010)] == "restated_date_before_publish_date"


def test_classify_vintage_branches() -> None:
    d1, d2 = date(2024, 1, 1), date(2024, 6, 1)
    unknown = VintageStatus.RESTATED_UNKNOWN_VINTAGE.value
    assert classify_vintage(d1, d2) == (unknown, "restated_after_publish")
    assert classify_vintage(d1, d1) == (unknown, "never_restated_per_vendor")
    assert classify_vintage(d2, d1) == (unknown, "restated_date_before_publish_date")
    assert classify_vintage(None, d1) == (unknown, "restated_date_missing")
    assert classify_vintage(d1, None) == (unknown, "restated_date_missing")


def test_statement_version_shape_and_units(tmp_path: Path, syn: ModuleType) -> None:
    _, _, long = _long(tmp_path, syn, "income_annual")
    row = long.versions.filter(
        (pl.col("simfin_id") == 9000001)
        & (pl.col("period_end") == date(2023, 12, 31))
        & (pl.col("source_column") == "Revenue")
    ).row(0, named=True)
    assert row["entity"] == "simfin:9000001"  # company id, not a share class
    assert row["concept"] == "simfin:income:Revenue"  # family keeps statements apart
    assert row["period"] == "FY:2023-12-31"
    assert row["version"] == 1
    assert isinstance(row["value"], Decimal)
    assert row["units"] == "USD"
    assert row["form"] is None
    assert row["form_missing_reason"] == "unknown"
    assert row["accession"] is None
    assert row["accession_missing_reason"] == "unknown"
    assert row["fiscal_period_type"] == "FY"
    assert row["period_start"] == date(2023, 1, 1)
    assert row["period_start_basis"] == "nominal_12_months_not_from_vendor"
    assert row["published_at_precision"] == "date"
    assert row["fiscal_period_vendor"] == "FY"
    assert row["source_snapshot_id"] == "simfin-0123456789abcdef"
    shares = long.versions.filter(pl.col("source_column") == "Shares (Basic)")
    assert set(shares["units"].to_list()) == {"shares"}
    assert set(shares["value_basis"].to_list()) == {"weighted_average"}
    assert long.versions["row_id"].n_unique() == long.versions.height


def test_balance_q4_label_is_kept_as_vendor_text_and_mapped_to_fy(
    tmp_path: Path, syn: ModuleType
) -> None:
    _, _, long = _long(tmp_path, syn, "balance_annual")
    assert set(long.versions["fiscal_period_vendor"].to_list()) == {"Q4"}
    assert set(long.versions["fiscal_period_type"].to_list()) == {"FY"}
    assert set(long.versions["concept"].str.slice(0, 15).to_list()) == {"simfin:balance:"}


def test_bank_and_insurance_concepts_are_separate_families(tmp_path: Path, syn: ModuleType) -> None:
    _, _, banks = _long(tmp_path, syn, "income_banks_annual")
    _, _, insurers = _long(tmp_path, syn, "income_insurance_annual")
    assert all(c.startswith("simfin:income-banks:") for c in banks.versions["concept"].to_list())
    assert all(
        c.startswith("simfin:income-insurance:") for c in insurers.versions["concept"].to_list()
    )


def test_loadable_into_pit_join(tmp_path: Path, syn: ModuleType) -> None:
    _, _, long = _long(tmp_path, syn, "income_annual")
    rows = validate_dataset(to_statement_versions(long.versions))
    assert len(rows) == long.versions.height
    decision = datetime(2024, 6, 28, 20, 0, tzinfo=UTC)
    rule = PeriodRule(calendar_year=2023, max_age_months=18)
    kwargs = {"entity": "simfin:9000001", "concept": "simfin:income:Revenue", "period_rule": rule}
    pit = as_of_join_one(rows, decision, "simfin-0123456789abcdef", panel=Panel.PIT, **kwargs)
    # no SimFin row is a verified vintage: nothing reaches the PIT panel
    assert pit.status is JoinStatus.MISSING
    assert pit.detail is MissingDetail.UNVERIFIED_VINTAGE_ONLY
    assert pit.route is Route.EXPLORATORY_PANEL_ONLY
    exploratory = as_of_join_one(
        rows, decision, "simfin-0123456789abcdef", panel=Panel.EXPLORATORY, **kwargs
    )
    assert exploratory.status is JoinStatus.SELECTED
    assert exploratory.exclude_from_pit_claim is True
    assert exploratory.period == "FY:2023-12-31"
    # the decision before the publish date sees nothing: no future row leaks
    early = datetime(2024, 2, 14, 20, 0, tzinfo=UTC)
    assert (
        as_of_join_one(
            rows, early, "simfin-0123456789abcdef", panel=Panel.EXPLORATORY, **kwargs
        ).status
        is JoinStatus.MISSING
    )


def test_all_statement_tables_load_into_pit(tmp_path: Path, syn: ModuleType) -> None:
    versions = [
        _long(tmp_path, syn, table.logical_name)[2].versions
        for table in SIMFIN_TABLES
        if table.kind is TableKind.STATEMENT
    ]
    rows = validate_dataset(to_statement_versions(pl.concat(versions)))
    assert len(rows) == sum(v.height for v in versions)


def test_csv_round_trip_values_equal_source(tmp_path: Path, syn: ModuleType) -> None:
    """Lossless: every non-blank cell of the source CSV is a version or a retained source column."""
    table, wide = _wide(tmp_path, syn, "income_annual")
    text = syn.build_tables()["income_annual"]
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=";")
    source_cells = 0
    value_columns = [
        c
        for c in table.columns
        if c
        not in (
            "Ticker",
            "SimFinId",
            "Currency",
            "Fiscal Year",
            "Fiscal Period",
            "Report Date",
            "Publish Date",
            "Restated Date",
        )
    ]
    for rec in reader:
        source_cells += sum(1 for c in value_columns if rec[c] != "")
    annotated = annotate_statement_clocks(wide, table, ingested_at=INGESTED)
    long = statements_to_long(annotated, table, snapshot_id="simfin-0123456789abcdef")
    rejected_cells = 0
    for rec in annotated.filter(pl.col("reject_reason").is_not_null()).iter_rows(named=True):
        rejected_cells += sum(1 for c in value_columns if rec[c] is not None)
    assert long.versions.height + rejected_cells == source_cells


# --- restated rows are available at the restated date, not the publish date (review MINOR-2) -----


def test_restated_row_is_not_visible_before_its_restated_date_even_in_the_exploratory_panel(
    tmp_path: Path, syn: ModuleType
) -> None:
    _, _, long = _long(tmp_path, syn, "income_annual")
    rows = validate_dataset(to_statement_versions(long.versions))
    # FY2022 of 9000001: published 2023-02-15 but its value is the one of the restatement dated
    # 2024-02-14 (D9 availability: 2024-02-15 21:00Z)
    kwargs = {
        "entity": "simfin:9000001",
        "concept": "simfin:income:Revenue",
        "period_rule": PeriodRule(calendar_year=2022, max_age_months=18),
    }
    between = datetime(
        2023, 6, 30, 20, 0, tzinfo=UTC
    )  # after the publish date, before the restatement
    before = as_of_join_one(
        rows, between, "simfin-0123456789abcdef", panel=Panel.EXPLORATORY, **kwargs
    )
    assert before.status is JoinStatus.MISSING
    after = as_of_join_one(
        rows,
        datetime(2024, 2, 16, 20, 0, tzinfo=UTC),
        "simfin-0123456789abcdef",
        panel=Panel.EXPLORATORY,
        **kwargs,
    )
    assert after.status is JoinStatus.SELECTED
    assert after.exclude_from_pit_claim is True


def test_restated_before_publish_keeps_the_later_publish_availability(
    tmp_path: Path, syn: ModuleType
) -> None:
    _, annotated, _ = _long(tmp_path, syn, "income_annual")
    row = annotated.filter(
        (pl.col("SimFinId") == 9000010) & (pl.col("Report Date") == date(2022, 12, 31))
    ).row(0, named=True)
    assert row["vendor_vintage_evidence"] == "restated_date_before_publish_date"
    assert row["restated_available_at"] < row["publish_available_at"]
    assert row["available_at"] == row["publish_available_at"]  # never earlier than the publish
    assert row["availability_basis"] == "publish_date"


def test_every_accepted_row_is_available_no_earlier_than_either_date(
    tmp_path: Path, syn: ModuleType
) -> None:
    for table in SIMFIN_TABLES:
        if table.kind is not TableKind.STATEMENT:
            continue
        _, annotated, long = _long(tmp_path, syn, table.logical_name)
        accepted = annotated.filter(pl.col("reject_reason").is_null())
        assert (accepted["available_at"] >= accepted["publish_available_at"]).all()
        restated = accepted.filter(pl.col("restated_available_at").is_not_null())
        assert (restated["available_at"] >= restated["restated_available_at"]).all()
        assert set(accepted["availability_basis"].to_list()) <= {"publish_date", "restated_date"}
        # the long table carries both availabilities for the exploratory-panel consumer
        for column in ("publish_available_at", "restated_available_at", "availability_basis"):
            assert column in long.versions.columns


def test_restated_date_outside_the_calendar_rejects_the_row_instead_of_using_publish(
    tmp_path: Path, syn: ModuleType
) -> None:
    table, wide = _wide(tmp_path, syn, "income_annual")
    later = wide.with_columns(
        **{
            "Restated Date": pl.when(pl.int_range(pl.len()) == 0)
            .then(pl.lit(date(2030, 1, 4)))
            .otherwise(pl.col("Restated Date"))
        }
    )
    annotated = annotate_statement_clocks(later, table, ingested_at=INGESTED)
    first = annotated.row(0, named=True)
    assert first["reject_reason"] == "availability_not_derivable"
    assert first["restated_available_at"] is None


def test_the_publish_before_period_end_anomaly_stays_rejected_even_if_restated_is_later(
    tmp_path: Path, syn: ModuleType
) -> None:
    _, annotated, _ = _long(tmp_path, syn, "income_annual")
    bad = annotated.filter(pl.col("reject_reason") == "publish_date_before_period_end")
    assert bad.height == 1
    row = bad.row(0, named=True)
    assert row["publish_available_at"] < row["event_time"]
