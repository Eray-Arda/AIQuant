"""SEC facts -> WP7 StatementVersion rows; amendment selection through the WP7 as-of join."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from aiquant.adapters.sec_parse import (
    CompanyFactsDocument,
    FilingRecord,
    ReportedFact,
    SubmissionsIndex,
    parse_company_facts,
    parse_submissions,
    parse_submissions_shard,
)
from aiquant.adapters.sec_versions import (
    PERIODIC_REPORT_FORM_PREFIXES,
    AcceptanceNotFoundError,
    AcceptanceTimestampAvailability,
    AvailabilityPolicy,
    ConceptRef,
    ConflictingFactsError,
    EvidenceInconsistentError,
    FactRole,
    FilingDateAvailability,
    FiscalPeriodNotVerifiedError,
    FiscalPeriodSpec,
    PeriodNotFoundError,
    PeriodStartRequiredError,
    VersionSet,
    build_statement_versions,
    month_end_close_schedule,
)
from aiquant.pit import (
    AvailabilityRuleError,
    JoinStatus,
    Panel,
    PeriodRule,
    PublishedAtPrecision,
    StatementVersion,
    VintageStatus,
    as_of_join_one,
    filing_date_availability,
    june_formation_join,
    load_verified_release,
    validate_dataset,
)
from aiquant.pit.model import MissingDetail
from aiquant.pit.statement_versions import Query
from aiquant.storage.reasons import MissingReason

from .test_sec_support import (
    A_8K,
    A_10K,
    A_10K_1999,
    A_10K_2019,
    A_10K_2025,
    A_10KA,
    A_10Q,
    CIK,
    fixture_bytes,
)

INGESTED = datetime(2026, 10, 4, 12, 0, tzinfo=UTC)
SE = ConceptRef("us-gaap", "StockholdersEquity", "USD")
FY2023 = FiscalPeriodSpec(date(2023, 12, 31))


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def acceptance() -> AcceptanceTimestampAvailability:
    """The D60 policy: it has no parameters (no operational delay, no schedule)."""
    return AcceptanceTimestampAvailability()


@pytest.fixture(scope="module")
def submissions() -> SubmissionsIndex:
    return parse_submissions(fixture_bytes(f"submissions_CIK{CIK}.json"), expected_cik=CIK)


@pytest.fixture(scope="module")
def full_submissions(submissions: SubmissionsIndex) -> SubmissionsIndex:
    shard = parse_submissions_shard(fixture_bytes(f"CIK{CIK}-submissions-001.json"))
    return submissions.with_shard(shard)


@pytest.fixture(scope="module")
def facts_doc() -> CompanyFactsDocument:
    return parse_company_facts(fixture_bytes(f"companyfacts_CIK{CIK}.json"), expected_cik=CIK)


def build(
    facts_doc: CompanyFactsDocument,
    filings: SubmissionsIndex,
    availability: AvailabilityPolicy,
    *,
    concept: ConceptRef = SE,
    period: FiscalPeriodSpec = FY2023,
) -> VersionSet:
    return build_statement_versions(
        facts=facts_doc.facts(concept.taxonomy, concept.tag, concept.unit),
        filings=filings.filings,
        fiscal_period=period,
        availability=availability,
        ingested_at_utc=INGESTED,
    )


# ----------------------------------------------------------------------------------------------
# Original 10-K and later 10-K/A of the same period
# ----------------------------------------------------------------------------------------------


def test_original_and_amendment_become_two_versions_on_the_acceptance_path(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    result = build(facts_doc, submissions, acceptance())
    v1, v2 = result.rows
    assert (v1.version, v1.form, v1.accession) == (1, "10-K", A_10K)
    assert (v2.version, v2.form, v2.accession) == (2, "10-K/A", A_10KA)
    assert (v1.vintage_status, v2.vintage_status) == (
        VintageStatus.ORIGINAL,
        VintageStatus.AMENDMENT,
    )
    assert (v1.value, v2.value) == (Decimal(100_000_000), Decimal(80_000_000))
    for row in result.rows:
        assert row.entity == f"CIK{CIK}"
        assert row.concept == "us-gaap:StockholdersEquity"
        assert row.units == "USD"
        assert row.period == "FY:2023-12-31"
        assert row.fiscal_period.type == "FY"
        assert row.fiscal_period.period_start == row.fiscal_period.period_end == date(2023, 12, 31)
        assert row.event_time == utc(2024, 1, 1)
        assert row.ingested_at == INGESTED
        assert row.published_at_precision is PublishedAtPrecision.INSTANT
    # published_at is the acceptance instant (UTC as written in the submissions record)
    assert v1.published_at == utc(2024, 2, 20, 15, 30)
    assert v2.published_at == utc(2024, 8, 15, 14, 0)
    # available_at (D60): D9 of the New York date of acceptance, no delay
    assert v1.available_at == utc(2024, 2, 21, 21, 0)  # accepted Tue 02-20 -> Wed 02-21 EST close
    assert v2.available_at == utc(2024, 8, 16, 20, 0)  # accepted Thu 08-15 -> Fri 08-16 EDT close
    assert not result.original_vintage_missing


def test_original_and_amendment_on_the_filing_date_path(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    v1, v2 = build(facts_doc, submissions, FilingDateAvailability()).rows
    assert v1.published_at_precision is PublishedAtPrecision.DATE
    assert v1.published_at == utc(2024, 2, 20, 5, 0)  # New York midnight, EST
    assert v1.available_at == utc(2024, 2, 21, 21, 0)  # close of the next session (D9)
    assert v2.published_at == utc(2024, 8, 15, 4, 0)  # New York midnight, EDT
    assert v2.available_at == utc(2024, 8, 16, 20, 0)


def test_every_reported_fact_of_the_period_is_kept_as_evidence_with_its_role(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    result = build(facts_doc, submissions, acceptance())
    summary = [(e.accession, e.form, e.role, e.version) for e in result.evidence]
    assert summary == [
        (A_8K, "8-K", FactRole.EXCLUDED_FORM, None),
        (A_10K, "10-K", FactRole.VERSION, 1),
        (A_10Q, "10-Q", FactRole.REPUBLICATION_UNCHANGED, None),
        (A_10KA, "10-K/A", FactRole.VERSION, 2),
        (A_10K_2025, "10-K", FactRole.REPUBLICATION_UNCHANGED, None),
    ]
    by_accession = {e.accession: e for e in result.evidence}
    assert by_accession[A_8K].value == Decimal(99_000_000)  # the preliminary 8-K number is kept
    assert by_accession[A_10K].accepted_at_utc == utc(2024, 2, 20, 15, 30)
    assert by_accession[A_10K_2025].frame == "CY2023Q4I"
    assert by_accession[A_10K].filed == date(2024, 2, 20)
    assert by_accession[A_10K].row_id == result.rows[0].row_id
    assert by_accession[A_10Q].row_id is None


def test_forms_admitted_as_versions_are_the_periodic_reports() -> None:
    assert PERIODIC_REPORT_FORM_PREFIXES == ("10-K", "10-Q")


def test_rows_load_into_the_wp7_dataset_model(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    for availability in (acceptance(), FilingDateAvailability()):
        rows = build(facts_doc, submissions, availability).rows
        assert validate_dataset(rows) == rows
        assert len(load_verified_release(PIT.source(rows)).content_digest) == 64
        for row in rows:
            assert isinstance(row, StatementVersion)
            assert row.available_at >= row.published_at
            assert row.available_at >= row.event_time


# ----------------------------------------------------------------------------------------------
# Amendment selection by decision date through the WP7 as-of join ([G p.6] worked example)
# ----------------------------------------------------------------------------------------------

JUNE_CLOSE = utc(2024, 6, 28, 20, 0)  # last NYSE session of June 2024, EDT close
SEPTEMBER_CLOSE = utc(2024, 9, 30, 20, 0)
RULE_2023 = PeriodRule(calendar_year=2023, max_age_months=None)
PIT: Any = None  # the session persistent-release store, bound by conftest (D35)


@pytest.mark.parametrize(
    "availability_factory",
    [acceptance, FilingDateAvailability],
    ids=["acceptance", "filing-date"],
)
def test_june_decision_uses_the_original_and_september_uses_the_amendment(
    facts_doc: CompanyFactsDocument,
    submissions: SubmissionsIndex,
    availability_factory: Callable[[], AvailabilityPolicy],
) -> None:
    rows = build(facts_doc, submissions, availability_factory()).rows
    june = as_of_join_one(
        PIT.source(rows),
        JUNE_CLOSE,
        entity=rows[0].entity,
        concept=rows[0].concept,
        panel=Panel.PIT,
        period_rule=RULE_2023,
    )
    assert june.status is JoinStatus.SELECTED
    assert june.value == Decimal(100_000_000)  # the original, not 80
    assert june.version == 1
    september = as_of_join_one(
        PIT.source(rows),
        SEPTEMBER_CLOSE,
        entity=rows[0].entity,
        concept=rows[0].concept,
        panel=Panel.PIT,
        period_rule=RULE_2023,
    )
    assert september.status is JoinStatus.SELECTED
    assert september.value == Decimal(80_000_000)
    assert september.version == 2


def test_june_formation_join_uses_the_original_value(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    rows = build(facts_doc, submissions, acceptance()).rows
    (result,) = june_formation_join(
        PIT.source(rows),
        JUNE_CLOSE,
        offset=1,
        queries=[Query(rows[0].entity, rows[0].concept)],
        panel=Panel.PIT,
    )
    assert result.status is JoinStatus.SELECTED
    assert result.value == Decimal(100_000_000)


def test_before_the_original_is_available_the_pit_panel_is_missing_not_zero(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    rows = build(facts_doc, submissions, acceptance()).rows
    result = as_of_join_one(
        PIT.source(rows),
        utc(2024, 1, 31, 21, 0),
        entity=rows[0].entity,
        concept=rows[0].concept,
        panel=Panel.PIT,
        period_rule=RULE_2023,
    )
    assert result.status is JoinStatus.MISSING
    assert result.detail is MissingDetail.NO_VISIBLE_ROWS
    assert result.reason_code is MissingReason.UNKNOWN
    assert result.value is None


def test_a_june_query_with_only_the_revised_value_must_not_return_it(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    rows = build(facts_doc, submissions, acceptance()).rows
    revised_only = rows[1:]
    result = as_of_join_one(
        PIT.source(revised_only),
        JUNE_CLOSE,
        entity=rows[0].entity,
        concept=rows[0].concept,
        panel=Panel.PIT,
        period_rule=RULE_2023,
    )
    assert result.status is JoinStatus.MISSING
    assert result.value is None  # not 80


def test_equality_of_available_at_and_decision_counts_as_available(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    rows = build(facts_doc, submissions, acceptance()).rows
    for instant, expected in (
        (rows[1].available_at - timedelta(seconds=1), Decimal(100_000_000)),
        (rows[1].available_at, Decimal(80_000_000)),
    ):
        result = as_of_join_one(
            PIT.source(rows),
            instant,
            entity=rows[0].entity,
            concept=rows[0].concept,
            panel=Panel.PIT,
            period_rule=RULE_2023,
        )
        assert result.value == expected


def test_acceptance_path_equals_filing_date_path_when_filed_on_the_acceptance_day(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    # D60: "same as the date-only rule". Both filings were dated on their New York acceptance day,
    # so the two policies give the same availability; they differ only in the published_at clock.
    by_acceptance = build(facts_doc, submissions, acceptance()).rows
    by_filing_date = build(facts_doc, submissions, FilingDateAvailability()).rows
    assert [r.available_at for r in by_acceptance] == [r.available_at for r in by_filing_date]
    assert [r.published_at_precision for r in by_acceptance] == [PublishedAtPrecision.INSTANT] * 2
    assert [r.published_at_precision for r in by_filing_date] == [PublishedAtPrecision.DATE] * 2


# ----------------------------------------------------------------------------------------------
# Vintage statuses and a missing original
# ----------------------------------------------------------------------------------------------


def test_a_later_non_amendment_filing_that_changes_the_value_is_an_amendment_version(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    facts = list(facts_doc.facts("us-gaap", "StockholdersEquity", "USD"))
    facts = [
        dataclasses.replace(f, value=Decimal(70_000_000)) if f.accession == A_10K_2025 else f
        for f in facts
    ]
    result = build_statement_versions(
        facts=facts,
        filings=submissions.filings,
        fiscal_period=FY2023,
        availability=FilingDateAvailability(),
        ingested_at_utc=INGESTED,
    )
    assert [(r.version, r.form, r.value, r.vintage_status) for r in result.rows] == [
        (1, "10-K", Decimal(100_000_000), VintageStatus.ORIGINAL),
        (2, "10-K/A", Decimal(80_000_000), VintageStatus.AMENDMENT),
        (3, "10-K", Decimal(70_000_000), VintageStatus.AMENDMENT),
    ]


def test_an_amendment_with_an_equal_value_adds_no_version_but_stays_in_the_evidence(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    facts = [
        dataclasses.replace(f, value=Decimal(100_000_000)) if f.accession == A_10KA else f
        for f in facts_doc.facts("us-gaap", "StockholdersEquity", "USD")
    ]
    result = build_statement_versions(
        facts=facts,
        filings=submissions.filings,
        fiscal_period=FY2023,
        availability=FilingDateAvailability(),
        ingested_at_utc=INGESTED,
    )
    assert result.rows[0].accession == A_10K
    roles = {e.accession: e.role for e in result.evidence}
    assert roles[A_10KA] is FactRole.REPUBLICATION_UNCHANGED
    # the 2025 10-K reports 80 against the kept value 100: that change is a version
    assert [r.value for r in result.rows] == [Decimal(100_000_000), Decimal(80_000_000)]
    assert result.rows[1].accession == A_10K_2025


def test_a_same_day_restated_10q_and_equal_value_10ka_do_not_tie_in_the_join() -> None:
    # The shape seen on a real restatement: a 10-Q restating the prior year-end and, minutes
    # later the same day, a 10-K/A with the same restated value. Only the value change is a
    # version, so the date-only join sees no same-day tie.
    original = _fact(value=Decimal(100))
    restating_10q = _fact(
        value=Decimal(80), accession=A_10Q, form="10-Q", filed=date(2024, 8, 15), fp_of_filing="Q2"
    )
    amendment = _fact(value=Decimal(80), accession=A_10KA, form="10-K/A", filed=date(2024, 8, 15))
    filings = {
        A_10K: _filing(),
        A_10Q: _filing(
            accession=A_10Q,
            form="10-Q",
            filing_date=date(2024, 8, 15),
            report_date=date(2024, 6, 30),
            acceptance_at_utc=utc(2024, 8, 15, 14, 0),
        ),
        A_10KA: _filing(
            accession=A_10KA,
            form="10-K/A",
            filing_date=date(2024, 8, 15),
            acceptance_at_utc=utc(2024, 8, 15, 14, 2),
        ),
    }
    result = _simple([original, restating_10q, amendment], filings)
    assert [(r.version, r.accession, r.value) for r in result.rows] == [
        (1, A_10K, Decimal(100)),
        (2, A_10Q, Decimal(80)),
    ]
    assert result.rows[1].vintage_status is VintageStatus.AMENDMENT
    assert {e.accession: e.role for e in result.evidence}[
        A_10KA
    ] is FactRole.REPUBLICATION_UNCHANGED
    joined = as_of_join_one(
        PIT.source(result.rows),
        SEPTEMBER_CLOSE,
        entity=result.rows[0].entity,
        concept=result.rows[0].concept,
        panel=Panel.PIT,
        period_rule=RULE_2023,
    )
    assert joined.status is JoinStatus.SELECTED
    assert joined.value == Decimal(80)


def test_when_the_original_is_absent_the_first_version_is_an_amendment_and_flagged(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    facts = [
        f
        for f in facts_doc.facts("us-gaap", "StockholdersEquity", "USD")
        if f.accession not in (A_10K, A_8K, A_10Q)
    ]
    result = build_statement_versions(
        facts=facts,
        filings=submissions.filings,
        fiscal_period=FY2023,
        availability=acceptance(),
        ingested_at_utc=INGESTED,
    )
    assert result.original_vintage_missing
    assert result.rows[0].form == "10-K/A"
    assert result.rows[0].vintage_status is VintageStatus.AMENDMENT
    # A June decision sees nothing: the amendment value never leaks backwards.
    june = as_of_join_one(
        PIT.source(result.rows),
        JUNE_CLOSE,
        entity=result.rows[0].entity,
        concept=result.rows[0].concept,
        panel=Panel.PIT,
        period_rule=RULE_2023,
    )
    assert june.status is JoinStatus.MISSING


# ----------------------------------------------------------------------------------------------
# Missing acceptance timestamps, shards, placeholder midnight
# ----------------------------------------------------------------------------------------------

FY2018 = FiscalPeriodSpec(date(2018, 12, 31))
FY1998 = FiscalPeriodSpec(date(1998, 12, 31))


def test_accession_absent_from_the_loaded_submissions_cannot_be_used_on_either_path(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    # The FY2018 10-K lives in an older shard that has not been loaded: the period cannot even be
    # shown to be a fiscal year end.
    with pytest.raises(FiscalPeriodNotVerifiedError, match="0 found"):
        build(facts_doc, submissions, FilingDateAvailability(), period=FY2018)
    with pytest.raises(FiscalPeriodNotVerifiedError):
        build(facts_doc, submissions, acceptance(), period=FY2018)


def test_with_the_shard_loaded_the_older_period_is_built(
    facts_doc: CompanyFactsDocument, full_submissions: SubmissionsIndex
) -> None:
    (row,) = build(facts_doc, full_submissions, acceptance(), period=FY2018).rows
    assert row.accession == A_10K_2019
    assert row.published_at == utc(2019, 2, 14, 20, 45, 11)
    # accepted Thu 2019-02-14 20:45:11Z (15:45 EST) -> Fri 2019-02-15 EST close
    assert row.available_at == utc(2019, 2, 15, 21, 0)
    assert row.value == Decimal(70_000_000)


def test_placeholder_midnight_acceptance_is_refused_on_the_acceptance_path_only(
    facts_doc: CompanyFactsDocument, full_submissions: SubmissionsIndex
) -> None:
    with pytest.raises(AcceptanceNotFoundError, match="placeholder_midnight_et"):
        build(facts_doc, full_submissions, acceptance(), period=FY1998)
    (row,) = build(facts_doc, full_submissions, FilingDateAvailability(), period=FY1998).rows
    assert row.accession == A_10K_1999
    assert row.published_at == utc(1999, 3, 30, 5, 0)  # New York midnight, EST
    assert row.available_at == utc(1999, 3, 31, 21, 0)  # Wed 1999-03-31 close, EST
    assert row.value == Decimal(40_000_000)


def test_acceptance_path_needs_a_timestamp_even_when_the_accession_is_unknown(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    fixture_filings = dict(submissions.filings)
    # keep the annual evidence, drop only the amendment's record
    del fixture_filings[A_10KA]
    with pytest.raises(AcceptanceNotFoundError, match="absent from the submissions"):
        build_statement_versions(
            facts=facts_doc.facts("us-gaap", "StockholdersEquity", "USD"),
            filings=fixture_filings,
            fiscal_period=FY2023,
            availability=acceptance(),
            ingested_at_utc=INGESTED,
        )
    # On the filing-date path the facts' own filed date is enough, and the evidence records the
    # missing acceptance time with a reason code instead of a zero.
    result = build_statement_versions(
        facts=facts_doc.facts("us-gaap", "StockholdersEquity", "USD"),
        filings=fixture_filings,
        fiscal_period=FY2023,
        availability=FilingDateAvailability(),
        ingested_at_utc=INGESTED,
    )
    amendment = next(e for e in result.evidence if e.accession == A_10KA)
    assert amendment.accepted_at_utc is None
    assert amendment.acceptance_missing_reason is MissingReason.UNKNOWN
    assert amendment.acceptance_note == "accession_not_in_submissions_loaded"


# ----------------------------------------------------------------------------------------------
# Fiscal period identity
# ----------------------------------------------------------------------------------------------

REVENUES = ConceptRef("us-gaap", "Revenues", "USD")


def test_duration_concepts_need_an_explicit_start(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    with pytest.raises(PeriodStartRequiredError, match=r"2023-01-01.*2023-10-01"):
        build(facts_doc, submissions, FilingDateAvailability(), concept=REVENUES)
    (annual,) = build(
        facts_doc,
        submissions,
        FilingDateAvailability(),
        concept=REVENUES,
        period=FiscalPeriodSpec(date(2023, 12, 31), date(2023, 1, 1)),
    ).rows
    assert annual.value == Decimal(500_000_000)
    assert annual.fiscal_period.period_start == date(2023, 1, 1)
    (fourth_quarter,) = build(
        facts_doc,
        submissions,
        FilingDateAvailability(),
        concept=REVENUES,
        period=FiscalPeriodSpec(date(2023, 12, 31), date(2023, 10, 1)),
    ).rows
    assert fourth_quarter.value == Decimal(140_000_000)


def test_unknown_period_or_start_raises_period_not_found(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    with pytest.raises(PeriodNotFoundError, match="no fact ends on 2022-12-31"):
        build(
            facts_doc,
            submissions,
            FilingDateAvailability(),
            period=FiscalPeriodSpec(date(2022, 12, 31)),
        )
    with pytest.raises(PeriodNotFoundError, match="no fact for 2022-01-01"):
        build(
            facts_doc,
            submissions,
            FilingDateAvailability(),
            concept=REVENUES,
            period=FiscalPeriodSpec(date(2023, 12, 31), date(2022, 1, 1)),
        )
    with pytest.raises(PeriodNotFoundError, match="no facts were supplied"):
        build_statement_versions(
            facts=[],
            filings={},
            fiscal_period=FY2023,
            availability=FilingDateAvailability(),
            ingested_at_utc=INGESTED,
        )


def test_an_instant_given_a_start_does_not_match(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    with pytest.raises(PeriodNotFoundError, match="instant"):
        build(
            facts_doc,
            submissions,
            FilingDateAvailability(),
            period=FiscalPeriodSpec(date(2023, 12, 31), date(2023, 1, 1)),
        )


def test_a_quarter_end_is_not_shown_to_be_a_fiscal_year_end(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    # 2024-03-31 revenue exists only in a 10-Q (reportDate 2024-03-31, form 10-Q).
    with pytest.raises(FiscalPeriodNotVerifiedError, match="not shown to be a fiscal year end"):
        build(
            facts_doc,
            submissions,
            FilingDateAvailability(),
            concept=REVENUES,
            period=FiscalPeriodSpec(date(2024, 3, 31), date(2024, 1, 1)),
        )


def test_exact_decimal_text_survives_into_the_row(
    facts_doc: CompanyFactsDocument, submissions: SubmissionsIndex
) -> None:
    (row,) = build(
        facts_doc,
        submissions,
        FilingDateAvailability(),
        concept=ConceptRef("us-gaap", "EarningsPerShareBasic", "USD/shares"),
        period=FiscalPeriodSpec(date(2023, 12, 31), date(2023, 1, 1)),
    ).rows
    assert str(row.value) == "1.10"
    assert row.units == "USD/shares"
    (assets,) = build(
        facts_doc,
        submissions,
        FilingDateAvailability(),
        concept=ConceptRef("us-gaap", "Assets", "USD"),
    ).rows
    assert assets.value == Decimal("123456789012345678")


# ----------------------------------------------------------------------------------------------
# Disagreeing evidence fails visibly
# ----------------------------------------------------------------------------------------------


def _fact(**overrides: object) -> ReportedFact:
    base = ReportedFact(
        cik10=CIK,
        taxonomy="us-gaap",
        tag="StockholdersEquity",
        unit="USD",
        period_start=None,
        period_end=date(2023, 12, 31),
        value=Decimal(100),
        accession=A_10K,
        fy_of_filing=2023,
        fp_of_filing="FY",
        form="10-K",
        filed=date(2024, 2, 20),
        frame=None,
    )
    return dataclasses.replace(base, **overrides)  # type: ignore[arg-type]


def _filing(**overrides: object) -> FilingRecord:
    base = FilingRecord(
        accession=A_10K,
        form="10-K",
        filing_date=date(2024, 2, 20),
        report_date=date(2023, 12, 31),
        acceptance_at_utc=utc(2024, 2, 20, 15, 30),
        acceptance_missing_reason=None,
        acceptance_note=None,
    )
    return dataclasses.replace(base, **overrides)  # type: ignore[arg-type]


def _simple(facts: list[ReportedFact], filings: dict[str, FilingRecord]) -> VersionSet:
    return build_statement_versions(
        facts=facts,
        filings=filings,
        fiscal_period=FY2023,
        availability=FilingDateAvailability(),
        ingested_at_utc=INGESTED,
    )


def test_the_helper_pair_builds_a_valid_single_version() -> None:
    result = _simple([_fact()], {A_10K: _filing()})
    assert [r.version for r in result.rows] == [1]


def test_conflicting_values_in_one_accession_raise() -> None:
    with pytest.raises(ConflictingFactsError):
        _simple([_fact(), _fact(value=Decimal(101))], {A_10K: _filing()})


def test_identical_duplicate_facts_collapse_and_keep_the_frame() -> None:
    result = _simple([_fact(), _fact(frame="CY2023Q4I")], {A_10K: _filing()})
    assert len(result.rows) == 1
    assert result.evidence[0].frame == "CY2023Q4I"


def test_form_disagreement_raises() -> None:
    with pytest.raises(EvidenceInconsistentError, match="form"):
        _simple([_fact()], {A_10K: _filing(form="10-K/A")})


def test_filing_date_disagreement_raises() -> None:
    with pytest.raises(EvidenceInconsistentError, match="filed"):
        _simple([_fact()], {A_10K: _filing(filing_date=date(2024, 2, 21))})


def test_a_filing_dated_before_its_acceptance_day_raises() -> None:
    with pytest.raises(EvidenceInconsistentError, match="before the New York date"):
        _simple(
            [_fact(filed=date(2024, 2, 19))],
            {A_10K: _filing(filing_date=date(2024, 2, 19))},
        )


def test_a_filing_dated_after_the_acceptance_day_is_fine() -> None:
    # Filings accepted after 17:30 ET carry the next business day's date.
    result = _simple(
        [_fact(filed=date(2024, 2, 21))],
        {A_10K: _filing(filing_date=date(2024, 2, 21))},
    )
    assert len(result.rows) == 1


def test_a_non_annual_filing_alone_does_not_verify_the_period() -> None:
    with pytest.raises(FiscalPeriodNotVerifiedError):
        _simple(
            [_fact(form="10-Q")],
            {A_10K: _filing(form="10-Q")},
        )
    with pytest.raises(FiscalPeriodNotVerifiedError):
        _simple([_fact()], {A_10K: _filing(report_date=date(2023, 9, 30))})
    with pytest.raises(FiscalPeriodNotVerifiedError):
        _simple([_fact()], {A_10K: _filing(report_date=None)})


def test_facts_of_several_concepts_are_refused() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        _simple([_fact(), _fact(tag="Assets", accession=A_10KA)], {A_10K: _filing()})


# ----------------------------------------------------------------------------------------------
# The availability policy is required (no default; D60: no numeric parameter)
# ----------------------------------------------------------------------------------------------


def test_availability_is_required() -> None:
    with pytest.raises(TypeError):
        build_statement_versions(  # type: ignore[call-arg]
            facts=[_fact()],
            filings={A_10K: _filing()},
            fiscal_period=FY2023,
            ingested_at_utc=INGESTED,
        )
    with pytest.raises(TypeError, match="availability"):
        build_statement_versions(
            facts=[_fact()],
            filings={A_10K: _filing()},
            fiscal_period=FY2023,
            availability=None,  # type: ignore[arg-type]
            ingested_at_utc=INGESTED,
        )


def test_acceptance_policy_takes_no_number_and_no_schedule() -> None:
    """D60: no operational delay (or schedule) can be supplied to the production policy."""
    assert AcceptanceTimestampAvailability() == AcceptanceTimestampAvailability()
    assert dataclasses.fields(AcceptanceTimestampAvailability) == ()
    for kwargs in (
        {"operational_delay": timedelta(0)},
        {"operational_delay": timedelta(hours=720)},
        {"decision_schedule": month_end_close_schedule},
    ):
        with pytest.raises(TypeError):
            AcceptanceTimestampAvailability(**kwargs)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        AcceptanceTimestampAvailability(timedelta(0))  # type: ignore[call-arg]


# ----------------------------------------------------------------------------------------------
# Small value objects
# ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"taxonomy": "US-GAAP", "tag": "Assets", "unit": "USD"},
        {"taxonomy": "us-gaap", "tag": "../Assets", "unit": "USD"},
        {"taxonomy": "us-gaap", "tag": "Assets;", "unit": "USD"},
        {"taxonomy": "us-gaap", "tag": "1Assets", "unit": "USD"},
        {"taxonomy": "us-gaap", "tag": "Assets", "unit": "USD; rm"},
        {"taxonomy": "us-gaap", "tag": "Assets", "unit": ""},
        {"taxonomy": "", "tag": "Assets", "unit": "USD"},
    ],
)
def test_concept_ref_rejects_unsafe_parts(kwargs: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="must match"):
        ConceptRef(**kwargs)


def test_concept_ref_accepts_real_forms() -> None:
    assert (
        ConceptRef("us-gaap", "StockholdersEquity", "USD").concept_id
        == "us-gaap:StockholdersEquity"
    )
    assert ConceptRef("dei", "EntityCommonStockSharesOutstanding", "shares").unit == "shares"
    assert ConceptRef("us-gaap", "EarningsPerShareBasic", "USD/shares").unit == "USD/shares"


def test_fiscal_period_spec_validation() -> None:
    with pytest.raises(TypeError):
        FiscalPeriodSpec(datetime(2023, 12, 31))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        FiscalPeriodSpec(date(2023, 12, 31), "2023-01-01")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="after"):
        FiscalPeriodSpec(date(2023, 1, 1), date(2023, 12, 31))


def test_month_end_close_schedule_is_illustrative_and_strictly_calendar_based() -> None:
    assert month_end_close_schedule(utc(2024, 2, 20, 15, 30)) == utc(2024, 2, 29, 21, 0)
    assert month_end_close_schedule(utc(2024, 2, 29, 21, 0)) == utc(
        2024, 2, 29, 21, 0
    )  # at or after
    assert month_end_close_schedule(utc(2024, 12, 31, 21, 0, 1)) == utc(2025, 1, 31, 21, 0)


# ----------------------------------------------------------------------------------------------
# D60: D9 availability of the New York calendar date of acceptance
# ----------------------------------------------------------------------------------------------


def _accepted_row(accepted_at_utc: datetime) -> StatementVersion:
    ny_date = accepted_at_utc.astimezone(ZoneInfo("America/New_York")).date()
    result = build_statement_versions(
        facts=[_fact(filed=ny_date)],
        filings={A_10K: _filing(filing_date=ny_date, acceptance_at_utc=accepted_at_utc)},
        fiscal_period=FY2023,
        availability=acceptance(),
        ingested_at_utc=INGESTED,
    )
    (row,) = result.rows
    return row


@pytest.mark.parametrize(
    ("accepted_utc", "expected_ny_date", "expected_available"),
    [
        # Spring forward 2024-03-10 (EST -> EDT at 02:00 local). Sun 23:59:59 EDT is still
        # Sunday in New York although it is already Monday in UTC.
        (utc(2024, 3, 11, 3, 59, 59), date(2024, 3, 10), utc(2024, 3, 11, 20, 0)),
        # 00:00:00 EDT Monday: New York Monday, first session after is Tuesday.
        (utc(2024, 3, 11, 4, 0, 0), date(2024, 3, 11), utc(2024, 3, 12, 20, 0)),
        # Fall back 2024-11-03 (EDT -> EST at 02:00 local).
        (utc(2024, 11, 4, 4, 59, 59), date(2024, 11, 3), utc(2024, 11, 4, 21, 0)),
        (utc(2024, 11, 4, 5, 0, 0), date(2024, 11, 4), utc(2024, 11, 5, 21, 0)),
        # Fri 2024-05-24 before Memorial Day (Mon 05-27): next session Tue 05-28 (EDT close).
        (utc(2024, 5, 24, 19, 0, 0), date(2024, 5, 24), utc(2024, 5, 28, 20, 0)),
        # Fri 2025-01-17 before Martin Luther King Jr. Day (Mon 01-20): Tue 01-21 (EST close).
        (utc(2025, 1, 17, 15, 0, 0), date(2025, 1, 17), utc(2025, 1, 21, 21, 0)),
        # After the close (16:30 EST Tue 2024-02-20): same as an early-morning acceptance.
        (utc(2024, 2, 20, 21, 30, 0), date(2024, 2, 20), utc(2024, 2, 21, 21, 0)),
        (utc(2024, 2, 20, 14, 0, 0), date(2024, 2, 20), utc(2024, 2, 21, 21, 0)),
        # Acceptance on a non-session day (Saturday 2024-02-24): Monday close.
        (utc(2024, 2, 24, 17, 0, 0), date(2024, 2, 24), utc(2024, 2, 26, 21, 0)),
    ],
    ids=[
        "dst-spring-23:59:59-sunday",
        "dst-spring-00:00:00-monday",
        "dst-fall-23:59:59-sunday",
        "dst-fall-00:00:00-monday",
        "friday-before-memorial-day",
        "friday-before-mlk-day",
        "after-the-close",
        "before-the-open",
        "saturday",
    ],
)
def test_acceptance_availability_is_d9_of_the_new_york_acceptance_date(
    accepted_utc: datetime, expected_ny_date: date, expected_available: datetime
) -> None:
    row = _accepted_row(accepted_utc)
    assert row.published_at == accepted_utc
    assert row.published_at_precision is PublishedAtPrecision.INSTANT
    assert row.available_at == expected_available
    # the single D9 helper, applied to the New York date of acceptance
    assert row.available_at == filing_date_availability(expected_ny_date)
    assert accepted_utc.astimezone(ZoneInfo("America/New_York")).date() == expected_ny_date


def test_the_midnight_boundary_moves_availability_by_one_session() -> None:
    before = _accepted_row(utc(2024, 3, 11, 3, 59, 59))  # 23:59:59 EDT, Sunday
    after = _accepted_row(utc(2024, 3, 11, 4, 0, 0))  # 00:00:00 EDT, Monday
    assert before.available_at == utc(2024, 3, 11, 20, 0)
    assert after.available_at == utc(2024, 3, 12, 20, 0)
    assert after.available_at - before.available_at == timedelta(days=1)


@pytest.mark.parametrize(
    "accepted_utc",
    [
        utc(2024, 2, 20, 15, 30),
        utc(2024, 3, 11, 3, 59, 59),
        utc(2024, 3, 11, 4, 0, 0),
        utc(2024, 11, 4, 4, 59, 59),
        utc(2024, 5, 24, 19, 0, 0),
        utc(2024, 2, 20, 21, 30, 0),
    ],
)
def test_adapter_rows_meet_the_d34_floor_with_equality(accepted_utc: datetime) -> None:
    row = _accepted_row(accepted_utc)
    floor = filing_date_availability(
        row.published_at.astimezone(ZoneInfo("America/New_York")).date()
    )
    assert row.available_at == floor  # equality: the production rule is exactly the floor
    assert validate_dataset([row]) == (row,)
    with pytest.raises(AvailabilityRuleError, match="D9 availability"):
        dataclasses.replace(row, available_at=floor - timedelta(microseconds=1))


def test_adapter_rows_of_the_fixture_filings_meet_the_floor_with_equality(
    facts_doc: CompanyFactsDocument, full_submissions: SubmissionsIndex
) -> None:
    for period in (FY2023, FY2018):
        for row in build(facts_doc, full_submissions, acceptance(), period=period).rows:
            ny_date = row.published_at.astimezone(ZoneInfo("America/New_York")).date()
            assert row.available_at == filing_date_availability(ny_date)


def test_no_delay_is_applied_a_filing_is_never_pushed_by_its_clock_time() -> None:
    # Two filings of the same New York day, 20 hours apart, share one availability.
    first = _accepted_row(utc(2024, 2, 20, 5, 0, 0))  # 00:00:00 EST
    last = _accepted_row(utc(2024, 2, 21, 4, 59, 59))  # 23:59:59 EST
    assert first.available_at == last.available_at == utc(2024, 2, 21, 21, 0)
