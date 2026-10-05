"""Coverage rows, survivor report and identifier map on the fictional synthetic export."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import polars as pl
import pytest

from aiquant.adapters.simfin import table_by_name
from aiquant.adapters.simfin_normalize import annotate_statement_clocks
from aiquant.audit.coverage import (
    absent_session_counts,
    bars_coverage,
    companies_coverage,
    industries_coverage,
    statements_coverage,
)
from aiquant.audit.invariants import (
    check_monotonic_intervals,
    check_non_overlapping_intervals,
    check_unique_keys,
)
from aiquant.audit.survivorship import survivorship_report
from aiquant.calendar import nyse
from aiquant.equity.identifiers import (
    MIN_ALIAS_COMMON_DATES,
    RELATIONS,
    ExclusionReason,
    alias_evidence,
    build_identifier_map,
    summarize_identifier_map,
)

FIRST = date(2024, 1, 2)
LAST = date(2024, 2, 6)
INGESTED = datetime(2026, 10, 4, tzinfo=UTC)
#: the synthetic export has 20 sessions (the real default is 60), so the renamed pair of the
#: fixture (13 common dates) needs an explicit smaller minimum
SYNTH_MIN_COMMON = 10


def _value_cols(name: str) -> list[str]:
    skip = {"Ticker", "SimFinId", "Currency", "Fiscal Year", "Fiscal Period"}
    skip |= {"Report Date", "Publish Date", "Restated Date"}
    return [c for c in table_by_name(name).columns if c not in skip]


# --- coverage ---------------------------------------------------------------------------------


def test_bars_coverage_row(synthetic_frames: dict[str, pl.DataFrame]) -> None:
    bars = synthetic_frames["bars"]
    absent = absent_session_counts(bars)
    # ZZNCA is present on 6 of the 20 file dates inside its own span: 14 absent rows; no other gap
    assert absent.height == 14
    assert set(absent["SimFinId"].to_list()) == {9000014}
    cov = bars_coverage(bars, absent, nyse.sessions(FIRST, LAST))
    row = cov.to_dict()
    assert row["rows"] == 245
    assert row["distinct_instruments"] == 13
    assert row["earliest_usable_date"] == "2024-01-02"
    assert row["latest_usable_date"] == "2024-02-06"
    assert row["duplicate_key_groups"] == 0
    assert row["duplicate_key_rows"] == 0
    assert row["restated_rows"] is None
    assert row["rows_without_usable_availability"] is None
    year = row["missingness_by_year"]["2024"]  # type: ignore[index]
    assert year["rows"] == 245
    assert year["missing_quotes"] == 2
    assert year["missing_no_trade"] == 1
    assert year["missing_unknown"] == 1
    assert year["absent_rows_within_instrument_span"] == 14
    assert year["dividend_events"] == 1
    assert "file dates not NYSE sessions: 0" in row["notes"][0]  # type: ignore[index]
    assert "absent from the file: 0" in row["notes"][1]  # type: ignore[index]


def test_bars_coverage_detects_duplicates_and_calendar_mismatch(
    synthetic_frames: dict[str, pl.DataFrame],
) -> None:
    bars = synthetic_frames["bars"]
    doubled = pl.concat([bars, bars.head(3)])
    cov = bars_coverage(doubled, absent_session_counts(doubled), nyse.sessions(FIRST, LAST))
    assert cov.duplicate_key_groups == 3
    assert cov.duplicate_key_rows == 6
    dropped = bars.filter(pl.col("Date") != date(2024, 1, 5))
    cov2 = bars_coverage(dropped, absent_session_counts(dropped), nyse.sessions(FIRST, LAST))
    assert "absent from the file: 1" in cov2.notes[1]


def test_statement_coverage_row(synthetic_frames: dict[str, pl.DataFrame]) -> None:
    table = table_by_name("income_annual")
    annotated = annotate_statement_clocks(
        synthetic_frames["income_annual"], table, ingested_at=INGESTED
    )
    cov = statements_coverage(annotated, "income_annual", _value_cols("income_annual")).to_dict()
    assert cov["rows"] == 12
    assert cov["distinct_instruments"] == 6
    assert cov["restated_rows"] == 6  # guide definition: Restated Date != Publish Date
    assert cov["rows_without_usable_availability"] == 1  # the publish-before-period-end row
    assert cov["duplicate_key_groups"] == 0
    assert cov["earliest_usable_date"] == "2023-02-16"
    assert cov["latest_usable_date"] == "2024-02-15"
    years = cov["missingness_by_year"]
    assert years["2022"]["rows"] == 6
    assert years["2022"]["rejected_rows"] == 1  # type: ignore[index]
    assert years["2022"]["blank_cells"] > 0  # type: ignore[index]
    assert "publish_date_before_period_end=1" in cov["notes"][0]  # type: ignore[index]


def test_statement_coverage_counts_duplicate_keys(
    synthetic_frames: dict[str, pl.DataFrame],
) -> None:
    table = table_by_name("income_annual")
    wide = synthetic_frames["income_annual"]
    annotated = annotate_statement_clocks(
        pl.concat([wide, wide.head(2)]), table, ingested_at=INGESTED
    )
    cov = statements_coverage(annotated, "income_annual", _value_cols("income_annual"))
    assert cov.duplicate_key_groups == 2
    assert cov.duplicate_key_rows == 4


def test_company_and_industry_coverage(synthetic_frames: dict[str, pl.DataFrame]) -> None:
    companies = synthetic_frames["companies"]
    cov = companies_coverage(companies, {9000001, 9000002, 123}, {9000001})
    assert cov.rows == 15
    assert cov.distinct_instruments == 15
    assert "null counts" in cov.notes[0]
    assert "'Ticker': 1" in cov.notes[0]
    assert "ids with price history: 2" in cov.notes[1]
    assert "no company record: 1" in cov.notes[3]
    ind = industries_coverage(synthetic_frames["industries"])
    assert ind.rows == 4
    assert ind.duplicate_key_groups == 0


# --- survivorship -----------------------------------------------------------------------------


def test_survivorship_report(synthetic_frames: dict[str, pl.DataFrame]) -> None:
    bars = synthetic_frames["bars"]
    companies = synthetic_frames["companies"]
    evidence = alias_evidence(bars, companies, min_common_dates=SYNTH_MIN_COMMON)
    report, detail = survivorship_report(bars, companies, evidence, total_company_ids=15)
    data = report.to_dict()
    assert data["export_first_date"] == "2024-01-02"
    assert data["export_last_date"] == "2024-02-06"
    assert data["ids_with_prices"] == 13
    assert data["survivors"] == 9
    assert data["disappeared"] == 4
    assert data["present_on_first_date"] == 11
    assert data["present_on_first_date_and_disappeared"] == 3
    assert data["started_after_first_date"] == 2
    assert data["alias_continues"] == 1  # ZZOLD continues as ZZNEW
    assert data["same_cik_successor_not_alias"] == 1  # ZZNCB, successor ZZNCA is not identical
    assert data["no_successor"] == 2  # ZZGONE and ZZNCA
    assert data["unresolved_terminal_observation"] == 3
    assert data["ids_without_any_price_row"] == 2
    assert data["ids_with_only_missing_quotes"] == 0
    assert sum(data["disappeared_by_end_year"].values()) == 4  # type: ignore[attr-defined]
    assert "never a zero return" in str(data["treatment"])
    status = {r["SimFinId"]: r["terminal_status"] for r in detail.iter_rows(named=True)}
    assert status[9000010] == "no_successor"
    assert status[9000008] == "alias_continues"
    assert status[9000015] == "same_cik_successor_not_alias"
    assert status[9000001] == "survivor"
    gone = detail.filter(pl.col("SimFinId") == 9000010).row(0, named=True)
    assert gone["gap_days_to_file_end"] == (LAST - date(2024, 1, 12)).days


def test_survivorship_needs_a_usable_quote() -> None:
    bars = pl.DataFrame(
        {"SimFinId": [1], "Date": [FIRST], "quote_status": ["missing"]},
        schema={"SimFinId": pl.Int64, "Date": pl.Date, "quote_status": pl.Utf8},
    )
    companies = pl.DataFrame(
        {"SimFinId": [1], "CIK": [None]}, schema={"SimFinId": pl.Int64, "CIK": pl.Int64}
    )
    empty = alias_evidence(
        bars.with_columns(Open=pl.lit(1.0), High=pl.lit(1.0), Low=pl.lit(1.0), Close=pl.lit(1.0)),
        companies.with_columns(Ticker=pl.lit("A")),
    )
    with pytest.raises(ValueError, match="no usable quotes"):
        survivorship_report(bars, companies, empty, total_company_ids=1)


# --- identifiers ------------------------------------------------------------------------------


def _id_map(frames: dict[str, pl.DataFrame]) -> tuple[pl.DataFrame, pl.DataFrame]:
    bars = frames["bars"]
    companies = frames["companies"]
    evidence = alias_evidence(bars, companies, min_common_dates=SYNTH_MIN_COMMON)
    spans = (
        pl.concat(
            [
                frames[name]
                .group_by("SimFinId")
                .agg(
                    first_report_date=pl.col("Report Date").min(),
                    last_report_date=pl.col("Report Date").max(),
                )
                for name in ("income_annual", "income_banks_annual", "income_insurance_annual")
            ]
        )
        .group_by("SimFinId")
        .agg(
            first_report_date=pl.col("first_report_date").min(),
            last_report_date=pl.col("last_report_date").max(),
        )
    )
    id_map = build_identifier_map(
        companies, bars, spans, evidence, export_last_date=LAST, export_first_date=FIRST
    )
    return id_map, evidence


def test_alias_evidence_classifies_same_cik_pairs(
    synthetic_frames: dict[str, pl.DataFrame],
) -> None:
    evidence = alias_evidence(
        synthetic_frames["bars"], synthetic_frames["companies"], min_common_dates=SYNTH_MIN_COMMON
    )
    relation = {(r["simfin_id_a"], r["simfin_id_b"]): r for r in evidence.iter_rows(named=True)}
    assert set(relation) == {(9000006, 9000007), (9000008, 9000009), (9000014, 9000015)}
    assert relation[(9000008, 9000009)]["relation"] == "alias"  # renamed: identical closes
    assert relation[(9000008, 9000009)]["common_dates"] == 13
    assert relation[(9000006, 9000007)]["relation"] == "distinct_security"  # share classes
    assert relation[(9000014, 9000015)]["relation"] == "no_common_dates"
    assert evidence["cik"].to_list() == sorted(evidence["cik"].to_list())


def test_zero_quotes_are_not_alias_evidence() -> None:
    bars = pl.DataFrame(
        {
            "SimFinId": [1, 2],
            "Date": [FIRST, FIRST],
            "Open": [0.0, 0.0],
            "High": [0.0, 0.0],
            "Low": [0.0, 0.0],
            "Close": [0.0, 0.0],
            "quote_status": ["missing", "missing"],
        }
    )
    companies = pl.DataFrame(
        {"SimFinId": [1, 2], "Ticker": ["A", "B"], "CIK": [7, 7]},
        schema={"SimFinId": pl.Int64, "Ticker": pl.Utf8, "CIK": pl.Int64},
    )
    evidence = alias_evidence(bars, companies)
    assert evidence["relation"].to_list() == ["no_common_dates"]


def test_identifier_map_statuses_and_reasons(synthetic_frames: dict[str, pl.DataFrame]) -> None:
    id_map, evidence = _id_map(synthetic_frames)
    rows = {r["simfin_id"]: r for r in id_map.iter_rows(named=True)}
    assert rows[9000001]["status"] == "included"
    assert rows[9000009]["status"] == "included"  # alias primary: the longer history
    assert rows[9000008]["exclusion_reason"] == ExclusionReason.ALIAS_OF_OTHER_SIMFIN_ID.value
    assert rows[9000008]["alias_group"] == rows[9000009]["alias_group"] == "simfin:9000008"
    for sid in (9000006, 9000007):
        assert rows[sid]["exclusion_reason"] == ExclusionReason.MULTI_CLASS_UNRESOLVED.value
    for sid in (9000014, 9000015):
        assert rows[sid]["exclusion_reason"] == ExclusionReason.OVERLAPPING_CIK_MAPPING.value
    assert rows[9000012]["exclusion_reason"] == ExclusionReason.NO_PRICE_HISTORY.value
    assert rows[9000012]["observation_basis"] == "statements_only"
    assert rows[9000012]["valid_from"] == date(2022, 12, 31)
    tickerless = rows[9000013]
    assert tickerless["exclusion_reason"] == ExclusionReason.NO_TICKER.value
    assert tickerless["exclusion_reasons_all"] == "no_ticker,no_price_history"
    assert tickerless["valid_from"] is None
    assert tickerless["valid_from_missing_reason"] == "unknown"
    assert tickerless["observation_basis"] == "none"
    # every mapping is left-censored and has no share class (reason code, never silent)
    assert set(id_map["validity_basis"].to_list()) == {
        "observed_in_export_left_censored_at_2024-01-02"
    }
    assert set(id_map["share_class_missing_reason"].to_list()) == {"unknown"}
    assert id_map["share_class"].null_count() == id_map.height
    assert set(id_map["ticker_basis"].to_list()) == {"vendor_current_label_back_applied"}
    assert id_map.filter(pl.col("status") == "included").height == 8
    summary = summarize_identifier_map(id_map, evidence)
    assert summary.securities == 15
    assert summary.included == 8
    assert summary.excluded == 7
    assert summary.alias_pairs == 1
    assert summary.distinct_security_pairs == 1
    assert summary.no_common_date_pairs == 1
    assert summary.cik_groups_with_multiple_ids == 3


def test_valid_to_status_reflects_the_file_end(synthetic_frames: dict[str, pl.DataFrame]) -> None:
    id_map, _ = _id_map(synthetic_frames)
    rows = {r["simfin_id"]: r for r in id_map.iter_rows(named=True)}
    assert rows[9000001]["valid_to_status"] == "open_at_export_end"
    assert rows[9000010]["valid_to_status"] == "ended_before_export_end"
    assert rows[9000010]["valid_to"] == date(2024, 1, 12)
    assert rows[9000012]["valid_to_status"] == "not_applicable_statements_only"
    assert rows[9000013]["valid_to_status"] == "no_observation"


def test_mapping_invariants_hold_on_included_and_catch_the_interleaved_pair(
    synthetic_frames: dict[str, pl.DataFrame],
) -> None:
    id_map, _ = _id_map(synthetic_frames)
    included = id_map.filter(pl.col("status") == "included")
    for key in ("ticker", "cik"):
        assert check_non_overlapping_intervals(
            included, key, "valid_from", "valid_to", "simfin_id", key
        ).passed
    assert check_unique_keys(id_map, ("simfin_id",), "k").passed
    assert check_monotonic_intervals(id_map, "valid_from", "valid_to", ("simfin_id",), "m").passed
    # without the exclusion the two ids of one CIK overlap: the invariant is not vacuous
    unfiltered = check_non_overlapping_intervals(
        id_map, "cik", "valid_from", "valid_to", "simfin_id", "cik"
    )
    assert unfiltered.violations >= 1
    assert "9100014" in unfiltered.sample_keys


def test_shared_isin_excludes_both_ids(synthetic_frames: dict[str, pl.DataFrame]) -> None:
    frames = dict(synthetic_frames)
    companies = frames["companies"].with_columns(
        ISIN=pl.when(pl.col("SimFinId").is_in([9000001, 9000002]))
        .then(pl.lit("SHARED0000001"))
        .otherwise(pl.col("ISIN"))
    )
    frames["companies"] = companies
    id_map, _ = _id_map(frames)
    rows = {r["simfin_id"]: r for r in id_map.iter_rows(named=True)}
    assert rows[9000001]["exclusion_reason"] == ExclusionReason.SHARED_ISIN.value
    assert rows[9000002]["exclusion_reason"] == ExclusionReason.SHARED_ISIN.value


def test_identifier_map_is_deterministic(synthetic_frames: dict[str, pl.DataFrame]) -> None:
    first, _ = _id_map(synthetic_frames)
    second, _ = _id_map(synthetic_frames)
    assert first.equals(second)


# --- alias evidence: minimum common dates and identical OHLC (review MINOR-1) -------------------


def _ohlc_bars(
    sid: int, days: list[date], *, open_: float = 9.95, close: float = 10.0, status: str = "ok"
) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "SimFinId": [sid] * len(days),
            "Date": days,
            "Open": [open_] * len(days),
            "High": [11.0] * len(days),
            "Low": [9.0] * len(days),
            "Close": [close] * len(days),
            "quote_status": [status] * len(days),
        },
        schema={
            "SimFinId": pl.Int64,
            "Date": pl.Date,
            "Open": pl.Float64,
            "High": pl.Float64,
            "Low": pl.Float64,
            "Close": pl.Float64,
            "quote_status": pl.Utf8,
        },
    )


def _pair(n_a: int, n_b: int, **b_kwargs: object) -> tuple[pl.DataFrame, pl.DataFrame]:
    days = [date(2024, 1, 2) + timedelta(days=i) for i in range(max(n_a, n_b))]
    bars = pl.concat([_ohlc_bars(1, days[:n_a]), _ohlc_bars(2, days[:n_b], **b_kwargs)])  # type: ignore[arg-type]
    companies = pl.DataFrame(
        {"SimFinId": [1, 2], "Ticker": ["A", "B"], "CIK": [7, 7]},
        schema={"SimFinId": pl.Int64, "Ticker": pl.Utf8, "CIK": pl.Int64},
    )
    return bars, companies


def test_default_minimum_common_dates_is_the_logged_engineering_default() -> None:
    assert MIN_ALIAS_COMMON_DATES == 60


def test_identical_series_over_enough_common_dates_is_an_alias() -> None:
    bars, companies = _pair(60, 60)
    row = alias_evidence(bars, companies).row(0, named=True)
    assert row["relation"] == "alias"
    assert (row["common_dates"], row["equal_close_dates"], row["equal_ohlc_dates"]) == (60, 60, 60)


def test_identical_series_over_too_few_common_dates_is_not_proof_of_an_alias() -> None:
    bars, companies = _pair(59, 59)
    row = alias_evidence(bars, companies).row(0, named=True)
    assert row["relation"] == "insufficient_common_dates"
    assert (row["common_dates"], row["equal_ohlc_dates"]) == (59, 59)
    # the same data with an explicitly smaller minimum is an alias
    assert alias_evidence(bars, companies, min_common_dates=59)["relation"].to_list() == ["alias"]


def test_one_common_date_is_a_coincidence_not_an_alias() -> None:
    bars, companies = _pair(1, 1)
    assert alias_evidence(bars, companies)["relation"].to_list() == ["insufficient_common_dates"]


def test_equal_close_with_different_open_is_a_distinct_security() -> None:
    bars, companies = _pair(100, 100, open_=9.5)
    row = alias_evidence(bars, companies).row(0, named=True)
    assert row["relation"] == "distinct_security"
    assert row["equal_close_dates"] == 100
    assert row["equal_ohlc_dates"] == 0


def test_a_single_differing_date_proves_the_series_distinct_even_with_few_dates() -> None:
    bars, companies = _pair(3, 3, close=10.01)
    assert alias_evidence(bars, companies)["relation"].to_list() == ["distinct_security"]


def test_a_vendor_zero_is_not_a_common_date() -> None:
    bars, companies = _pair(60, 60, status="missing")
    assert alias_evidence(bars, companies)["relation"].to_list() == ["no_common_dates"]


def test_minimum_common_dates_must_be_positive() -> None:
    bars, companies = _pair(2, 2)
    with pytest.raises(ValueError, match="min_common_dates"):
        alias_evidence(bars, companies, min_common_dates=0)


def _map_for(bars: pl.DataFrame, companies: pl.DataFrame) -> pl.DataFrame:
    companies = companies.with_columns(
        **{"Company Name": pl.lit("X"), "ISIN": pl.lit(None, dtype=pl.Utf8)}
    )
    spans = pl.DataFrame(
        schema={
            "SimFinId": pl.Int64,
            "first_report_date": pl.Date,
            "last_report_date": pl.Date,
        }
    )
    last = bars["Date"].max()
    first = bars["Date"].min()
    assert isinstance(last, date)
    assert isinstance(first, date)
    return build_identifier_map(
        companies,
        bars,
        spans,
        alias_evidence(bars, companies),
        export_last_date=last,
        export_first_date=first,
    )


def test_insufficient_overlap_excludes_both_ids_as_overlapping_not_as_an_alias() -> None:
    bars, companies = _pair(30, 30)
    id_map = _map_for(bars, companies)
    assert id_map["status"].to_list() == ["excluded", "excluded"]
    assert set(id_map["exclusion_reason"].to_list()) == {"overlapping_cik_mapping"}
    assert id_map["alias_group"].null_count() == 2  # no alias was claimed


def test_sufficient_overlap_keeps_one_primary_and_excludes_the_other_as_alias() -> None:
    bars, companies = _pair(70, 60)
    id_map = _map_for(bars, companies).sort("simfin_id")
    assert id_map["status"].to_list() == ["included", "excluded"]
    assert id_map["exclusion_reason"].to_list() == [None, "alias_of_other_simfin_id"]
    assert id_map["alias_group"].to_list() == ["simfin:1", "simfin:1"]


def test_summary_counts_the_insufficient_pairs() -> None:
    bars, companies = _pair(30, 30)
    evidence = alias_evidence(bars, companies)
    summary = summarize_identifier_map(_map_for(bars, companies), evidence)
    assert summary.insufficient_common_date_pairs == 1
    assert summary.alias_pairs == 0
    assert "insufficient_common_dates" in RELATIONS


# --- survivorship: last-date zero-OHLC rows (review MINOR-3) -------------------------------------


def test_zero_ohlc_row_on_the_last_date_is_disappeared_but_reported_separately() -> None:
    days = [date(2024, 1, 2) + timedelta(days=i) for i in range(10)]
    bars = pl.concat(
        [
            _ohlc_bars(1, days),  # survivor
            _ohlc_bars(2, days[:6]),  # ends early, no row afterwards (a plain disappearance)
            pl.concat([_ohlc_bars(3, days[:8]), _ohlc_bars(3, days[8:9], status="missing")]),
            pl.concat([_ohlc_bars(4, days[:5]), _ohlc_bars(4, days[9:], status="missing")]),
        ]
    )
    companies = pl.DataFrame(
        {"SimFinId": [1, 2, 3, 4], "CIK": [None, None, None, None]},
        schema={"SimFinId": pl.Int64, "CIK": pl.Int64},
    )
    evidence = alias_evidence(bars, companies.with_columns(Ticker=pl.lit("T")))
    report, detail = survivorship_report(bars, companies, evidence, total_company_ids=4)
    data = report.to_dict()
    assert data["survivors"] == 1
    assert data["disappeared"] == 3  # a missing quote on the last date is not a quote
    assert data["disappeared_with_missing_row_after_last_usable"] == 2  # ids 3 and 4
    assert data["disappeared_with_zero_ohlc_row_on_last_date"] == 1  # id 4 only
    assert "not evidence of termination" in str(data["treatment"])
    # still never a return: every disappeared id keeps an unresolved terminal observation
    assert data["unresolved_terminal_observation"] == 3
    status = {r["SimFinId"]: r["terminal_status"] for r in detail.iter_rows(named=True)}
    assert status == {1: "survivor", 2: "no_successor", 3: "no_successor", 4: "no_successor"}
