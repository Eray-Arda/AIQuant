# ruff: noqa: PT018  (compound asserts narrow Optional values for the checks that follow)
"""WP7 unit and negative tests: record validation, join edge cases, rejection paths, snapshots.

Every rejection and validation path of ``aiquant.pit`` is exercised here (plan section 6:
>= 95% branch coverage on ``pit/``). The oracle comparison itself is in
``test_wp7_fixtures.py``.
"""

from __future__ import annotations

import dataclasses
import inspect
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.clocks import available_from_acceptance_timestamp
from aiquant.pit import (
    AvailabilityRuleError,
    FiscalPeriod,
    JoinRejectedError,
    JoinResult,
    JoinStatus,
    MissingDetail,
    Panel,
    PeriodRule,
    PeriodRuleError,
    PublishedAtPrecision,
    Query,
    RejectionCode,
    ReleaseSource,
    Route,
    SnapshotContentMismatchError,
    StatementVersion,
    StatementVersionSchemaError,
    UnknownSnapshotError,
    VerifiedRelease,
    VintageStatus,
    as_of_join,
    as_of_join_one,
    derive_clocks_from_acceptance_timestamp,
    derive_clocks_from_filing_date,
    derive_clocks_reconstructed,
    event_time_from_period_end,
    filing_date_availability,
    is_stale,
    june_formation_join,
    june_formation_rule,
    load_verified_release,
    local_date_new_york,
    period_key,
    published_at_from_filing_date,
    release_source_from_manifest,
    shift_months,
    staleness_cutoff,
    validate_dataset,
    write_statement_version_parquet,
)
from aiquant.pit.hindsight import HindsightCause, hindsight_audit
from aiquant.pit.statement_versions import _join_verified
from aiquant.registry.sqlite_events import Registry, ReleaseRecord
from aiquant.storage.catalog import ResolvedTable, RunManifest
from aiquant.storage.errors import UnresolvedTableError
from aiquant.storage.reasons import MissingReason

EQ = "StockholdersEquity"
JUNE_28 = datetime(2024, 6, 28, 20, 0, tzinfo=UTC)
RULE_2023 = PeriodRule(calendar_year=2023, max_age_months=None)
PIT: Any = None  # the session PitStore, bound per module by tests/pit/conftest.py


def _utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def make_row(
    row_id: str = "r1",
    *,
    entity: str = "ENT_A",
    concept: str = EQ,
    year: int = 2023,
    period_end: date | None = None,
    fp_type: str = "FY",
    version: int = 1,
    value: Any = 100,
    vintage: VintageStatus = VintageStatus.ORIGINAL,
    published_at: datetime | None = None,
    precision: PublishedAtPrecision = PublishedAtPrecision.INSTANT,
    available_at: datetime | None = None,
    **overrides: Any,
) -> StatementVersion:
    """A valid row; keyword overrides replace any field (used to build invalid rows)."""
    end = period_end or date(year, 12, 31)
    fiscal = FiscalPeriod(fp_type, date(end.year - 1, end.month, 28), end)
    published = published_at or _utc(2024, 2, 20, 12)
    if available_at is None and precision is not PublishedAtPrecision.RECONSTRUCTED:
        # D34/D50: a row is available no earlier than the D9 availability of its New York day.
        try:
            available_at = filing_date_availability(local_date_new_york(published))
        except (TypeError, ValueError):  # a deliberately invalid clock: the record rejects it
            available_at = None
    fields: dict[str, Any] = {
        "row_id": row_id,
        "entity": entity,
        "concept": concept,
        "period": period_key(fiscal),
        "version": version,
        "value": Decimal(str(value)) if isinstance(value, int | str) else value,
        "units": "USD",
        "form": "10-K",
        "accession": f"acc-{row_id}",
        "fiscal_period": fiscal,
        "vintage_status": vintage,
        "event_time": event_time_from_period_end(end),
        "published_at": published,
        "published_at_precision": precision,
        "available_at": available_at or published + timedelta(days=1),
        "ingested_at": _utc(2026, 10, 4, 9),
    }
    fields.update(overrides)
    return StatementVersion(**fields)


# ---------------------------------------------------------------------------------------------
# Record validation (W01)
# ---------------------------------------------------------------------------------------------


def test_valid_row_properties() -> None:
    row = make_row()
    assert row.key == ("ENT_A", "FY:2023-12-31", EQ, 1)
    assert row.vintage_status.is_verified
    assert not VintageStatus.RESTATED_UNKNOWN_VINTAGE.is_verified
    assert row.fiscal_period.is_annual
    assert not FiscalPeriod("Q1", date(2024, 1, 1), date(2024, 3, 31)).is_annual


def test_published_before_event_time_is_allowed_when_available_after_event() -> None:
    """D10: published_at >= event_time is not required; available_at must be >= both."""
    row = make_row(published_at=_utc(2023, 12, 1), available_at=_utc(2024, 1, 5))
    assert row.published_at < row.event_time <= row.available_at


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"value": 1.5}, "Decimal"),
        ({"value": Fraction(1, 3)}, "Decimal"),
        ({"value": Decimal("NaN")}, "finite"),
        ({"value": Decimal("Infinity")}, "finite"),
        ({"version": 0}, "version"),
        ({"version": True}, "version"),
        ({"version": 1.0}, "version"),
        ({"row_id": ""}, "row_id"),
        ({"entity": " "}, "entity"),
        ({"concept": 3}, "concept"),
        ({"units": ""}, "units"),
        ({"period": "FY:2022-12-31"}, "disagrees"),
        ({"vintage_status": "original"}, "VintageStatus"),
        ({"published_at_precision": "date"}, "PublishedAtPrecision"),
        ({"fiscal_period": "FY"}, "FiscalPeriod"),
        ({"form": None}, "form"),
        ({"form": None, "form_missing_reason": "unknown"}, "form"),
        ({"form": "10-K", "form_missing_reason": MissingReason.UNKNOWN}, "form"),
        ({"form": " "}, "form"),
        ({"accession": None}, "accession"),
        ({"accession": "x", "accession_missing_reason": MissingReason.UNKNOWN}, "accession"),
        ({"published_at": datetime(2024, 2, 20, 12)}, "clocks"),
        (
            {"available_at": datetime(2024, 2, 21, 12, tzinfo=timezone(timedelta(hours=-5)))},
            "clocks",
        ),
        ({"ingested_at": "2026-10-04"}, "clocks"),
        ({"available_at": _utc(2024, 2, 20, 11)}, "published_at"),
        ({"available_at": _utc(2023, 12, 31), "published_at": _utc(2023, 12, 30)}, "event_time"),
    ],
)
def test_invalid_rows_are_schema_errors(overrides: dict[str, Any], match: str) -> None:
    with pytest.raises(StatementVersionSchemaError, match=match):
        make_row(**overrides)


def test_null_form_and_accession_need_a_reason_code() -> None:
    row = make_row(
        form=None,
        form_missing_reason=MissingReason.UNKNOWN,
        accession=None,
        accession_missing_reason=MissingReason.UNKNOWN,
        vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE,
    )
    assert row.form is None and row.accession is None


@pytest.mark.parametrize(
    "args",
    [
        ("", date(2023, 1, 1), date(2023, 12, 31)),
        ("F:Y", date(2023, 1, 1), date(2023, 12, 31)),
        ("FY", date(2024, 1, 1), date(2023, 12, 31)),
        ("FY", datetime(2023, 1, 1), date(2023, 12, 31)),
        ("FY", date(2023, 1, 1), "2023-12-31"),
    ],
)
def test_invalid_fiscal_periods(args: tuple[Any, ...]) -> None:
    with pytest.raises(StatementVersionSchemaError):
        FiscalPeriod(*args)


def test_validate_dataset_rules() -> None:
    a, b = make_row("a", version=1), make_row("b", version=2, published_at=_utc(2024, 3, 1))
    assert validate_dataset([a, b]) == (a, b)
    with pytest.raises(StatementVersionSchemaError, match="duplicate key"):
        validate_dataset([a, make_row("other", version=1)])
    with pytest.raises(StatementVersionSchemaError, match="duplicate row_id"):
        validate_dataset([a, make_row("a", version=2)])
    with pytest.raises(StatementVersionSchemaError, match="StatementVersion"):
        validate_dataset([a, "not a row"])  # type: ignore[list-item]


# ---------------------------------------------------------------------------------------------
# Availability helpers (no defaults for delay or schedule)
# ---------------------------------------------------------------------------------------------


def test_operational_delay_and_schedule_have_no_default() -> None:
    sig = inspect.signature(derive_clocks_from_acceptance_timestamp)
    for name in ("operational_delay", "decision_schedule"):
        param = sig.parameters[name]
        assert param.default is inspect.Parameter.empty
        assert param.kind is inspect.Parameter.KEYWORD_ONLY
    with pytest.raises(TypeError):
        derive_clocks_from_acceptance_timestamp(_utc(2024, 2, 20))  # type: ignore[call-arg]


def test_filing_date_clocks_and_input_types() -> None:
    clocks = derive_clocks_from_filing_date(date(2024, 2, 20))
    assert clocks.published_at == _utc(2024, 2, 20, 5)
    assert clocks.available_at == _utc(2024, 2, 21, 21)
    assert clocks.published_at_precision is PublishedAtPrecision.DATE
    for bad in (datetime(2024, 2, 20, tzinfo=UTC), "2024-02-20"):
        with pytest.raises(TypeError):
            published_at_from_filing_date(bad)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            event_time_from_period_end(bad)  # type: ignore[arg-type]


def test_acceptance_clocks_equal_the_clock_primitive() -> None:
    def schedule(t: datetime) -> datetime:
        return max(t, _utc(2024, 3, 1))

    accepted = _utc(2024, 2, 20, 21, 15)
    delay = timedelta(hours=7)  # arbitrary test input, not a project value
    clocks = derive_clocks_from_acceptance_timestamp(
        accepted, operational_delay=delay, decision_schedule=schedule
    )
    assert clocks.available_at == available_from_acceptance_timestamp(accepted, delay, schedule)
    assert clocks.published_at == accepted
    assert clocks.published_at_precision is PublishedAtPrecision.INSTANT


def test_reconstructed_clocks() -> None:
    clocks = derive_clocks_reconstructed(date(2024, 6, 30))
    assert clocks.available_at == clocks.published_at == _utc(2024, 7, 1, 20)
    assert clocks.published_at_precision is PublishedAtPrecision.RECONSTRUCTED


# ---------------------------------------------------------------------------------------------
# Periods (P7)
# ---------------------------------------------------------------------------------------------


def test_period_rule_validation() -> None:
    assert PeriodRule(2023, None).annual is True
    for bad in (
        {"calendar_year": 2023, "max_age_months": 18, "annual": False},
        {"calendar_year": "2023", "max_age_months": None},
        {"calendar_year": True, "max_age_months": None},
        {"calendar_year": 2023, "max_age_months": 0},
        {"calendar_year": 2023, "max_age_months": True},
        {"calendar_year": 2023, "max_age_months": 1.5},
    ):
        with pytest.raises(ValueError, match=r"annual|calendar_year|max_age_months"):
            PeriodRule(**bad)  # type: ignore[arg-type]


def test_shift_months_and_local_date() -> None:
    assert shift_months(date(2024, 3, 31), -1) == date(2024, 2, 29)
    assert shift_months(date(2024, 1, 15), -13) == date(2022, 12, 15)
    assert shift_months(date(2024, 12, 31), 2) == date(2025, 2, 28)
    assert local_date_new_york(_utc(2024, 7, 1, 2)) == date(2024, 6, 30)
    with pytest.raises(ValueError, match="UTC"):
        local_date_new_york(datetime(2024, 7, 1))
    with pytest.raises(ValueError, match="UTC"):
        local_date_new_york(datetime(2024, 7, 1, tzinfo=timezone(timedelta(hours=2))))
    with pytest.raises(TypeError):
        local_date_new_york("2024-07-01")  # type: ignore[arg-type]


def test_staleness_boundary_and_june_rule_values() -> None:
    d = _utc(2024, 6, 28, 20)
    assert staleness_cutoff(d, 18) == date(2022, 12, 28)
    assert not is_stale(date(2022, 12, 28), d, 18)
    assert is_stale(date(2022, 12, 27), d, 18)
    assert june_formation_rule(d, 1) == PeriodRule(2023, 18)
    assert june_formation_rule(d, 2) == PeriodRule(2022, None)


def test_june_rule_check_order_and_types() -> None:
    july = _utc(2024, 7, 31, 20)
    with pytest.raises(PeriodRuleError) as info:
        june_formation_rule(july, 3)  # offset is checked before the month
    assert info.value.code is RejectionCode.UNSUPPORTED_OFFSET
    for bad in (0, True, 1.0, None):
        with pytest.raises(PeriodRuleError) as info2:
            june_formation_rule(JUNE_28, bad)  # type: ignore[arg-type]
        assert info2.value.code is RejectionCode.UNSUPPORTED_OFFSET
    with pytest.raises(PeriodRuleError) as info3:
        june_formation_rule(july, 1)
    assert info3.value.code is RejectionCode.NOT_A_JUNE_DECISION


# ---------------------------------------------------------------------------------------------
# JoinResult consistency
# ---------------------------------------------------------------------------------------------


def _result_kwargs(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "snapshot_id": "statement_version@v1",
        "decision_utc": JUNE_28,
        "entity": "E",
        "concept": EQ,
        "panel": Panel.PIT,
        "period_rule": RULE_2023,
    }
    base.update(over)
    return base


def test_join_result_rejects_impossible_field_combinations() -> None:
    selected_ok = {
        "status": JoinStatus.SELECTED,
        "step2": (),
        "period": "FY:2023-12-31",
        "version": 1,
        "value": Decimal(1),
        "units": "USD",
        "row_id": "r",
        "published_at_precision": PublishedAtPrecision.INSTANT,
    }
    JoinResult(**_result_kwargs(**selected_ok))
    bad_selected = [
        {**selected_ok, "value": None},
        {**selected_ok, "units": None},  # units travel with every value (MINOR 4)
        {**selected_ok, "published_at_precision": None},
        {**selected_ok, "step2": None},
        {**selected_ok, "reason_code": MissingReason.UNKNOWN},
        {**selected_ok, "error_code": RejectionCode.AMBIGUOUS_VERSION_ORDER, "message": "m"},
        {**selected_ok, "period_rule": None},
    ]
    missing_ok = {
        "status": JoinStatus.MISSING,
        "step2": (),
        "reason_code": MissingReason.UNKNOWN,
        "detail": MissingDetail.NO_VISIBLE_ROWS,
    }
    JoinResult(**_result_kwargs(**missing_ok))
    bad_missing = [
        {**missing_ok, "value": Decimal(0)},  # missing is never zero
        {**missing_ok, "reason_code": None},
        {**missing_ok, "reason_code": "unknown"},
        {**missing_ok, "detail": None},
        {**missing_ok, "route": Route.EXPLORATORY_PANEL_ONLY},  # only with UNVERIFIED_VINTAGE_ONLY
        {**missing_ok, "step2": None},
        {**missing_ok, "exclude_from_pit_claim": True},
        {**missing_ok, "units": "USD"},
        {**missing_ok, "published_at_precision": PublishedAtPrecision.INSTANT},
    ]
    rejected_ok = {
        "status": JoinStatus.REJECTED,
        "error_code": RejectionCode.AMBIGUOUS_VERSION_ORDER,
        "message": "m",
    }
    JoinResult(**_result_kwargs(**rejected_ok))
    bad_rejected = [
        {**rejected_ok, "message": ""},
        {**rejected_ok, "error_code": None},
        {**rejected_ok, "step2": ()},
        {**rejected_ok, "value": Decimal(1)},
        {**rejected_ok, "reason_code": MissingReason.UNKNOWN},
        {**rejected_ok, "units": "USD"},
    ]
    for bad in (*bad_selected, *bad_missing, *bad_rejected):
        with pytest.raises(ValueError, match="inconsistent JoinResult"):
            JoinResult(**_result_kwargs(**bad))
    # D35: the snapshot id is the exact release id, never empty or absent.
    for bad_id in ("", None):
        with pytest.raises(ValueError, match="snapshot_id"):
            JoinResult(**_result_kwargs(**{**selected_ok, "snapshot_id": bad_id}))
    # D36: a reconstructed row can never be reported without the reconstruction flag.
    with pytest.raises(ValueError, match="is_reconstruction"):
        JoinResult(
            **_result_kwargs(
                **{**selected_ok, "published_at_precision": PublishedAtPrecision.RECONSTRUCTED}
            )
        )


def test_unverified_route_is_allowed_with_its_detail() -> None:
    res = JoinResult(
        **_result_kwargs(
            status=JoinStatus.MISSING,
            step2=(),
            reason_code=MissingReason.UNKNOWN,
            detail=MissingDetail.UNVERIFIED_VINTAGE_ONLY,
            route=Route.EXPLORATORY_PANEL_ONLY,
        )
    )
    assert res.step2_map() == {}
    res.raise_if_rejected()  # not rejected: no-op


def test_raise_if_rejected_carries_the_code() -> None:
    rows = [
        make_row("a", version=1, precision=PublishedAtPrecision.DATE),
        make_row("b", version=2, precision=PublishedAtPrecision.DATE),
    ]
    res = _join(rows)
    with pytest.raises(JoinRejectedError) as info:
        res.raise_if_rejected()
    assert info.value.code is RejectionCode.AMBIGUOUS_VERSION_ORDER
    assert "ENT_A" in info.value.detail


# ---------------------------------------------------------------------------------------------
# Argument validation of the join
# ---------------------------------------------------------------------------------------------


def _join(rows: list[StatementVersion], when: datetime = JUNE_28, **kw: Any) -> JoinResult:
    """Join against a persistent release holding exactly ``rows`` (D35)."""
    params: dict[str, Any] = {
        "entity": "ENT_A",
        "concept": EQ,
        "panel": Panel.PIT,
        "period_rule": RULE_2023,
    }
    params.update(kw)
    return as_of_join_one(PIT.source(rows), when, **params)


def test_join_rejects_bad_arguments() -> None:
    row = make_row()
    with pytest.raises(ValueError, match="UTC"):
        _join([row], datetime(2024, 6, 28, 20))
    with pytest.raises(ValueError, match="UTC"):
        _join([row], datetime(2024, 6, 28, 20, tzinfo=timezone(timedelta(hours=1))))
    with pytest.raises(TypeError, match="datetime"):
        _join([row], "2024-06-28")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Panel"):
        _join([row], panel="pit")
    with pytest.raises(TypeError, match="PeriodRule"):
        _join([row], period_rule={"calendar_year": 2023})
    with pytest.raises(TypeError, match="Query"):
        as_of_join(
            PIT.source([row]),
            JUNE_28,
            queries=[("ENT_A", EQ)],  # type: ignore[list-item]
            panel=Panel.PIT,
            period_rule=RULE_2023,
        )
    with pytest.raises(ValueError, match=r"Query\.entity"):
        Query("", EQ)


def test_join_has_no_in_memory_row_path_and_no_free_text_snapshot_label() -> None:
    """D35: rows (or a label) are not accepted; only a ReleaseSource is."""
    row = make_row()
    for not_a_source in ([row], (row,), "statement_version@v1", None):
        with pytest.raises(TypeError, match="ReleaseSource"):
            as_of_join(
                not_a_source,  # type: ignore[arg-type]
                JUNE_28,
                queries=[Query("ENT_A", EQ)],
                panel=Panel.PIT,
                period_rule=RULE_2023,
            )
        with pytest.raises(TypeError, match="ReleaseSource"):
            june_formation_join(
                not_a_source,  # type: ignore[arg-type]
                JUNE_28,
                offset=1,
                queries=[],
                panel=Panel.PIT,
            )
    assert "registry" not in inspect.signature(as_of_join).parameters
    assert "snapshot_id" not in inspect.signature(as_of_join).parameters
    assert "snapshot_id" not in inspect.signature(as_of_join_one).parameters
    assert "registry" not in inspect.signature(june_formation_join).parameters
    with pytest.raises(ValueError, match="release_id"):
        ReleaseSource(PIT.registry, "free-text-label", PIT.normalized_root)
    with pytest.raises(ValueError, match="release_id"):
        ReleaseSource(PIT.registry, "a@", PIT.normalized_root)
    with pytest.raises(TypeError, match="Registry"):
        ReleaseSource(object(), "statement_version@v1", PIT.normalized_root)  # type: ignore[arg-type]


def test_unregistered_release_is_an_error_not_an_empty_result() -> None:
    ghost = ReleaseSource(PIT.registry, "statement_version@never_published", PIT.normalized_root)
    with pytest.raises(UnknownSnapshotError):
        as_of_join(
            ghost, JUNE_28, queries=[Query("ENT_A", EQ)], panel=Panel.PIT, period_rule=RULE_2023
        )


def test_multiple_queries_keep_order_and_never_mix_concepts() -> None:
    rows = [
        make_row("e", concept=EQ, value=1),
        make_row("a", concept="Assets", value=2),
    ]
    source = PIT.source(rows)
    results = as_of_join(
        source,
        JUNE_28,
        queries=[Query("ENT_A", "Assets"), Query("ENT_A", EQ), Query("ENT_Z", EQ)],
        panel=Panel.PIT,
        period_rule=RULE_2023,
    )
    assert [r.value for r in results] == [Decimal(2), Decimal(1), None]
    assert {r.snapshot_id for r in results} == {source.release_id}
    assert len({r.snapshot_digest for r in results}) == 1


# ---------------------------------------------------------------------------------------------
# Step 2 and step 3 edge cases
# ---------------------------------------------------------------------------------------------


def test_latest_version_is_by_published_at_not_by_available_at_or_row_order() -> None:
    older = make_row("a", version=1, published_at=_utc(2024, 2, 1), available_at=_utc(2024, 3, 1))
    newer = make_row("b", version=2, published_at=_utc(2024, 2, 5), available_at=_utc(2024, 3, 1))
    for rows in ([older, newer], [newer, older]):  # input order is irrelevant
        res = _join(rows)
        assert res.version == 2 and res.row_id == "b"


def test_same_local_day_tie_is_asymmetric_free_and_needs_a_date_row() -> None:
    # Two instants on the same New York day, both precise: ordered, not a tie.
    a = make_row("a", version=1, published_at=_utc(2024, 2, 20, 15))
    b = make_row("b", version=2, published_at=_utc(2024, 2, 20, 21))
    assert _join([a, b]).row_id == "b"
    # Same instant: tie even without date precision.
    c = make_row("c", version=3, published_at=_utc(2024, 2, 20, 21))
    res = _join([a, b, c])
    assert res.error_code is RejectionCode.AMBIGUOUS_VERSION_ORDER
    assert res.error_versions == (2, 3)
    # Same local day with a date-only row (either one): tie.
    d1 = make_row(
        "d1", version=1, published_at=_utc(2024, 2, 20, 5), precision=PublishedAtPrecision.DATE
    )
    d2 = make_row("d2", version=2, published_at=_utc(2024, 2, 20, 21))
    assert _join([d1, d2]).error_code is RejectionCode.AMBIGUOUS_VERSION_ORDER
    # Different local days: ordered even with date precision.
    e1 = make_row(
        "e1", version=1, published_at=_utc(2024, 2, 19, 5), precision=PublishedAtPrecision.DATE
    )
    assert _join([e1, d2]).row_id == "d2"
    # UTC dates differ but New York date is the same (late evening): still a tie with a date row.
    f1 = make_row(
        "f1", version=1, published_at=_utc(2024, 2, 21, 4), precision=PublishedAtPrecision.DATE
    )
    f2 = make_row("f2", version=2, published_at=_utc(2024, 2, 21, 4, 30))
    assert _join([f1, f2]).error_code is RejectionCode.AMBIGUOUS_VERSION_ORDER


def test_inconsistent_ordinals_win_over_tie_and_name_all_versions() -> None:
    a = make_row("a", version=1, published_at=_utc(2024, 3, 1))
    b = make_row("b", version=2, published_at=_utc(2024, 2, 1))
    c = make_row("c", version=3, published_at=_utc(2024, 2, 1))  # ties with b too
    res = _join([a, b, c])
    assert res.error_code is RejectionCode.VERSION_ORDER_INCONSISTENT
    assert res.error_versions == (1, 2, 3)
    assert res.error_period == "FY:2023-12-31"
    assert res.message is not None and "ENT_A" in res.message and EQ in res.message


def test_defect_in_a_non_chosen_period_does_not_fail_the_query() -> None:
    good = make_row("g", year=2023, value=7)
    bad1 = make_row("b1", year=2022, version=1, published_at=_utc(2023, 3, 1))
    bad2 = make_row("b2", year=2022, version=2, published_at=_utc(2023, 3, 1))
    res = _join([good, bad1, bad2])
    assert res.status is JoinStatus.SELECTED and res.value == Decimal(7)
    assert res.step2_map() == {"FY:2022-12-31": None, "FY:2023-12-31": 1}
    # The same defect rejects once that period is the required one.
    rejected = _join([good, bad1, bad2], period_rule=PeriodRule(2022, None))
    assert rejected.status is JoinStatus.REJECTED
    assert rejected.step2 is None


def test_older_tie_is_harmless_when_a_later_unique_version_is_eligible() -> None:
    a = make_row(
        "a", version=1, published_at=_utc(2024, 2, 20, 5), precision=PublishedAtPrecision.DATE
    )
    b = make_row(
        "b", version=2, published_at=_utc(2024, 2, 20, 5), precision=PublishedAtPrecision.DATE
    )
    c = make_row(
        "c", version=3, published_at=_utc(2024, 3, 20, 5), precision=PublishedAtPrecision.DATE
    )
    assert _join([a, b, c]).row_id == "c"


def test_transition_period_takes_latest_period_end_and_non_fy_is_ignored() -> None:
    early = make_row("e", period_end=date(2023, 6, 30), value=1)
    late = make_row("l", period_end=date(2023, 12, 31), value=2)
    quarter = make_row("q", period_end=date(2023, 12, 31), fp_type="Q4", value=3)
    res = _join([early, late, quarter])
    assert res.value == Decimal(2) and res.period == "FY:2023-12-31"
    assert set(res.step2_map()) == {"FY:2023-06-30", "FY:2023-12-31", "Q4:2023-12-31"}
    # Only a quarterly period ends in the required year: no annual candidate.
    only_q = _join([quarter])
    assert only_q.detail is MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR
    stale_rule = PeriodRule(2023, 1)
    assert _join([quarter], period_rule=stale_rule).detail is (
        MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR
    )


def test_stale_candidate_with_explicit_short_age() -> None:
    row = make_row("a", year=2023, published_at=_utc(2024, 1, 4), available_at=_utc(2024, 1, 5))
    fresh = _join([row], when=_utc(2024, 3, 29, 20), period_rule=PeriodRule(2023, 3))
    assert fresh.status is JoinStatus.SELECTED  # cutoff 2023-12-29, end 2023-12-31
    stale = _join([row], when=_utc(2024, 4, 1, 20), period_rule=PeriodRule(2023, 3))
    assert stale.detail is MissingDetail.STALE_OVER_MAX_AGE
    assert stale.value is None and stale.step1_row_ids == frozenset({"a"})


def test_missing_detail_cascade() -> None:
    verified_2022 = make_row("v22", year=2022, published_at=_utc(2023, 2, 1))
    unverified_2023 = make_row(
        "u23",
        year=2023,
        vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE,
        form=None,
        form_missing_reason=MissingReason.UNKNOWN,
        accession=None,
        accession_missing_reason=MissingReason.UNKNOWN,
    )
    # 1. unverified row for the required year only -> UNVERIFIED_VINTAGE_ONLY + route.
    res = _join([verified_2022, unverified_2023])
    assert res.detail is MissingDetail.UNVERIFIED_VINTAGE_ONLY
    assert res.route is Route.EXPLORATORY_PANEL_ONLY
    assert res.step1_row_ids == frozenset({"v22"}) and res.value is None
    assert res.reason_code is MissingReason.UNKNOWN
    # 2. only unverified rows of another year -> NO_VISIBLE_ROWS (the PIT panel sees nothing).
    unverified_2022 = dataclasses.replace(
        make_row("u22", year=2022),
        vintage_status=VintageStatus.RESTATED_UNKNOWN_VINTAGE,
        form=None,
        form_missing_reason=MissingReason.UNKNOWN,
    )
    assert _join([unverified_2022]).detail is MissingDetail.NO_VISIBLE_ROWS
    # 3. no rows -> NO_VISIBLE_ROWS; the required year is unverified-only in the future -> same.
    assert _join([]).detail is MissingDetail.NO_VISIBLE_ROWS
    # 4. stale latest period -> STALE_OVER_MAX_AGE; fresh -> NO_ANNUAL_PERIOD_...
    rule = PeriodRule(2023, 18)
    late = _utc(2024, 8, 30, 20)
    assert _join([verified_2022], when=late, period_rule=rule).detail is (
        MissingDetail.STALE_OVER_MAX_AGE
    )
    assert _join([verified_2022], when=JUNE_28, period_rule=rule).detail is (
        MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR
    )


def test_exploratory_panel_flags_unverified_rows_and_keeps_all_vintages() -> None:
    verified = make_row("v", version=1, published_at=_utc(2024, 2, 1))
    unverified = make_row(
        "u",
        version=2,
        published_at=_utc(2024, 2, 10),
        vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE,
        form=None,
        form_missing_reason=MissingReason.UNKNOWN,
    )
    pit = _join([verified, unverified])
    exploratory = _join([verified, unverified], panel=Panel.EXPLORATORY)
    assert pit.row_id == "v" and pit.exclude_from_pit_claim is None
    assert exploratory.row_id == "u" and exploratory.exclude_from_pit_claim is True
    only_verified = _join([verified], panel=Panel.EXPLORATORY)
    assert only_verified.exclude_from_pit_claim is False
    missing = _join([], panel=Panel.EXPLORATORY)
    assert missing.detail is MissingDetail.NO_VISIBLE_ROWS and missing.route is None


def test_pit_panel_never_returns_an_unverified_value_even_if_it_is_the_only_row() -> None:
    only = make_row(
        "u",
        value=80,
        vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE,
        form=None,
        form_missing_reason=MissingReason.UNKNOWN,
    )
    res = _join([only])
    assert res.status is JoinStatus.MISSING and res.value is None


# ---------------------------------------------------------------------------------------------
# June formation join
# ---------------------------------------------------------------------------------------------


def test_june_join_rejects_outside_june_without_reading_the_release() -> None:
    # The release does not exist: reading it would raise UnknownSnapshotError.
    ghost = ReleaseSource(PIT.registry, "statement_version@never_published", PIT.normalized_root)
    july = _utc(2024, 7, 31, 20)
    results = june_formation_join(
        ghost,
        july,
        offset=1,
        queries=[Query("A", EQ), Query("B", EQ)],
        panel=Panel.PIT,
    )
    assert [r.error_code for r in results] == [RejectionCode.NOT_A_JUNE_DECISION] * 2
    assert all(
        r.period_rule is None and r.snapshot_id == ghost.release_id and r.snapshot_digest is None
        for r in results
    )
    with pytest.raises(ValueError, match="UTC"):
        june_formation_join(ghost, datetime(2024, 6, 28), offset=1, queries=[], panel=Panel.PIT)
    # A bad query is reported even when the rule is undefined (arguments are validated once).
    with pytest.raises(TypeError, match="Query"):
        june_formation_join(
            ghost,
            july,
            offset=1,
            queries=["A"],  # type: ignore[list-item]
            panel=Panel.PIT,
        )


def test_june_join_selects_and_has_no_fallback() -> None:
    fy2022 = make_row("a", year=2022, published_at=_utc(2023, 3, 1))
    source = PIT.source([fy2022])
    res = june_formation_join(
        source, JUNE_28, offset=1, queries=[Query("ENT_A", EQ)], panel=Panel.PIT
    )[0]
    assert res.detail is MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR  # no fallback
    assert res.period_rule == PeriodRule(2023, 18)
    res2 = june_formation_join(
        source, JUNE_28, offset=2, queries=[Query("ENT_A", EQ)], panel=Panel.PIT
    )[0]
    assert res2.value == Decimal(100)


# ---------------------------------------------------------------------------------------------
# Hindsight audit (layer 2)
# ---------------------------------------------------------------------------------------------


def test_hindsight_audit_causes() -> None:
    future = make_row("f", year=2023, published_at=_utc(2024, 7, 15))
    r = _join([future])
    assert r.status is JoinStatus.MISSING
    audit = hindsight_audit(r, [future])
    assert audit.reason_code is MissingReason.LATE_PUBLICATION
    assert audit.cause is HindsightCause.LATE_PUBLICATION_AFTER_DECISION
    none = hindsight_audit(r, [])
    assert (
        none.reason_code is MissingReason.UNKNOWN and none.cause is HindsightCause.NO_ROW_IN_DATASET
    )
    other_year = make_row("o", year=2022, published_at=_utc(2024, 7, 15))
    other = hindsight_audit(r, [other_year])
    assert other.cause is HindsightCause.NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET
    unverified_future = dataclasses.replace(
        future,
        vintage_status=VintageStatus.RESTATED_UNKNOWN_VINTAGE,
        form=None,
        form_missing_reason=MissingReason.UNKNOWN,
    )
    assert (
        hindsight_audit(r, [unverified_future]).cause
        is HindsightCause.NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET
    )
    other_concept = make_row("c", concept="Assets", published_at=_utc(2024, 7, 15))
    assert hindsight_audit(r, [other_concept]).cause is HindsightCause.NO_ROW_IN_DATASET


def test_hindsight_equality_with_the_decision_is_not_the_future() -> None:
    """A row available exactly at d was visible: it cannot be 'late publication'."""
    when = _utc(2024, 4, 1, 20)
    row = make_row("a", year=2023, published_at=_utc(2024, 1, 4), available_at=when)
    res = _join([row], when=when, period_rule=PeriodRule(2023, 3))
    assert res.detail is MissingDetail.STALE_OVER_MAX_AGE
    audit = hindsight_audit(res, [row])
    assert audit.cause is HindsightCause.NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET


def test_hindsight_audit_is_only_defined_for_missing_pit_results() -> None:
    selected = _join([make_row()])
    with pytest.raises(ValueError, match="missing PIT-panel"):
        hindsight_audit(selected, [])
    missing_exploratory = _join([], panel=Panel.EXPLORATORY)
    with pytest.raises(ValueError, match="missing PIT-panel"):
        hindsight_audit(missing_exploratory, [])


# ---------------------------------------------------------------------------------------------
# Structural: the decision-time path never reads future rows
# ---------------------------------------------------------------------------------------------

_ACCESSED: dict[str, set[str]] = defaultdict(set)


@dataclasses.dataclass(frozen=True)
class _SpyRow(StatementVersion):
    """A row that records which public attributes are read."""

    def __getattribute__(self, name: str) -> Any:
        if not name.startswith("_"):
            _ACCESSED[object.__getattribute__(self, "__dict__")["row_id"]].add(name)
        return object.__getattribute__(self, name)


def _spy(row: StatementVersion) -> _SpyRow:
    return _SpyRow(**{f.name: getattr(row, f.name) for f in dataclasses.fields(row)})


@pytest.mark.parametrize("panel", list(Panel))
def test_future_rows_expose_only_available_at_to_the_join(panel: Panel) -> None:
    """I-A on the decision logic. The persistent release is loaded and verified first (it has to
    read every row to hash and validate them: that is outside invariant 1); the spy rows are
    handed to the decision core, exactly as ``as_of_join`` does after verification."""
    rows = [
        make_row("past1", version=1, published_at=_utc(2024, 2, 1)),
        make_row("past2", version=2, published_at=_utc(2024, 3, 1)),
        make_row("fut1", version=3, published_at=_utc(2024, 7, 1), value=999),
        make_row("fut2", entity="ENT_B", published_at=_utc(2024, 8, 1)),
        make_row("fut3", year=2022, published_at=_utc(2024, 9, 1)),
    ]
    verified = load_verified_release(PIT.source(rows))
    assert {r.row_id for r in verified.rows} == {r.row_id for r in rows}
    spies = VerifiedRelease(
        verified.release_id, verified.content_digest, tuple(_spy(r) for r in verified.rows)
    )
    _ACCESSED.clear()
    results = _join_verified(
        spies,
        JUNE_28,
        [Query("ENT_A", EQ), Query("ENT_B", EQ)],
        panel,
        RULE_2023,
    )
    assert results[0].row_id == "past2"
    for row_id in ("fut1", "fut2", "fut3"):
        assert _ACCESSED[row_id] == {"available_at"}, row_id
    assert {"vintage_status", "value", "published_at"} <= _ACCESSED["past2"]
    assert all("ingested_at" not in names for names in _ACCESSED.values())


# ---------------------------------------------------------------------------------------------
# Persistent snapshots (P11, D35)
# ---------------------------------------------------------------------------------------------


def _tamper(source: ReleaseSource, rows: list[StatementVersion]) -> None:
    """Overwrite the release's Parquet file in place with the bytes of other content."""
    (target,) = sorted(PIT.release_dir(source).glob("*.parquet"))
    target.chmod(0o644)
    write_statement_version_parquet(rows, target)


def _join_one(source: ReleaseSource, **kw: Any) -> JoinResult:
    params: dict[str, Any] = {
        "entity": "ENT_A",
        "concept": EQ,
        "panel": Panel.PIT,
        "period_rule": RULE_2023,
    }
    params.update(kw)
    return as_of_join_one(source, JUNE_28, **params)


def test_join_on_a_release_carries_the_id_and_the_verified_digest() -> None:
    a = make_row("a", version=1, published_at=_utc(2024, 2, 1))
    source = PIT.source([a], version="UNITS_DIGEST_OK")
    res = _join_one(source)
    assert res.snapshot_id == "statement_version@UNITS_DIGEST_OK"
    assert res.value == Decimal(100)
    release = load_verified_release(source)
    assert res.snapshot_digest == release.content_digest
    # The release content digest identifies the content: another release has another digest.
    other = PIT.source([a, make_row("b", version=2, published_at=_utc(2024, 3, 1), value=70)])
    assert load_verified_release(other).content_digest != release.content_digest
    assert [r.row_id for r in release.rows] == ["a"]


def test_changed_release_content_fails_visibly_for_every_query() -> None:
    a = make_row("a", version=1, published_at=_utc(2024, 2, 1))
    b = make_row("b", version=2, published_at=_utc(2024, 3, 1), value=70)
    source = PIT.source([a], version="UNITS_DIGEST_BAD")
    assert _join_one(source).value == Decimal(100)
    _tamper(source, [a, b])  # same id, different bytes
    bad = as_of_join(
        source,
        JUNE_28,
        queries=[Query("ENT_A", EQ), Query("ENT_B", EQ)],
        panel=Panel.PIT,
        period_rule=RULE_2023,
    )
    assert [r.status for r in bad] == [JoinStatus.REJECTED] * 2
    assert all(r.error_code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH for r in bad)
    assert all(r.value is None and r.snapshot_digest is None for r in bad)
    assert all(r.snapshot_id == source.release_id for r in bad)
    assert all("UNITS_DIGEST_BAD" in (r.message or "") for r in bad)
    with pytest.raises(JoinRejectedError):
        bad[0].raise_if_rejected()
    with pytest.raises(SnapshotContentMismatchError, match="SNAPSHOT_CONTENT_MISMATCH") as info:
        load_verified_release(source)
    assert info.value.code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH
    assert info.value.snapshot_id == source.release_id


def test_missing_release_file_is_a_content_mismatch() -> None:
    a = make_row("a", version=1, published_at=_utc(2024, 2, 1))
    source = PIT.source([a], version="UNITS_FILE_GONE")
    (target,) = sorted(PIT.release_dir(source).glob("*.parquet"))
    target.unlink()
    res = _join_one(source)
    assert res.error_code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH and res.value is None
    assert "cannot be read" in (res.message or "")


def test_release_row_count_must_match_the_registry_record(tmp_path: Path) -> None:
    """Bytes whose hash matches but whose registry row count disagrees are still rejected."""

    class _LyingRegistry(Registry):
        def __init__(self, real: Registry) -> None:
            super().__init__(tmp_path / "lying.sqlite3")
            self._real = real

        def get_release(self, release_id: str) -> ReleaseRecord | None:
            record = self._real.get_release(release_id)
            assert record is not None
            wrong = dataclasses.replace(record.files[0], row_count=record.files[0].row_count + 1)
            return dataclasses.replace(record, files=(wrong,))

    a = make_row("a", version=1, published_at=_utc(2024, 2, 1))
    source = PIT.source([a], version="UNITS_ROWCOUNT")
    liar = ReleaseSource(_LyingRegistry(PIT.registry), source.release_id, PIT.normalized_root)
    with pytest.raises(SnapshotContentMismatchError, match="registry recorded"):
        load_verified_release(liar)


def test_release_source_from_manifest() -> None:
    manifest = RunManifest(
        (
            ResolvedTable("raw_simfin", "snapshot", "simfin-0123456789abcdef"),
            ResolvedTable("statement_version", "release", "statement_version@v1"),
        )
    )
    src = release_source_from_manifest(
        PIT.registry, manifest, "statement_version", normalized_root=PIT.normalized_root
    )
    assert src.release_id == "statement_version@v1"
    with pytest.raises(UnresolvedTableError, match="not a normalized release"):
        release_source_from_manifest(
            PIT.registry, manifest, "raw_simfin", normalized_root=PIT.normalized_root
        )
    with pytest.raises(UnresolvedTableError):
        release_source_from_manifest(
            PIT.registry, manifest, "equity_bar", normalized_root=PIT.normalized_root
        )
