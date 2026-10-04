"""WP7 negative tests: every rejection and error path of ``aiquant.pit`` (plan section 6).

Independent of ``test_wp7_units.py``: own row builder, every case asserts the exact rejection
code or exception type and, where the conventions fix it, the content of the message. Sections:

* record and dataset validation (W01, P1, P10, [G p.7]);
* P5 ties and ordinal contradictions (``AMBIGUOUS_VERSION_ORDER``,
  ``VERSION_ORDER_INCONSISTENT``) including their decision scope (W05.4, invariant 1);
* snapshot content mismatch (P11, invariant 2);
* June rule (``NOT_A_JUNE_DECISION``, ``UNSUPPORTED_OFFSET``);
* naive datetimes, bad arguments, missing delay / schedule (H19), staleness boundaries,
  impossible result records, hindsight-audit misuse.

Values like 6 or 12 months in the staleness tests are explicit test inputs for the generic
``PeriodRule``; they are not project parameters (the only project age rule is 18 months,
[G p.11]).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from aiquant.clocks import ClockError
from aiquant.pit import (
    FiscalPeriod,
    HindsightCause,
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
    Route,
    SnapshotContentMismatchError,
    SnapshotContentRegistry,
    StatementVersion,
    StatementVersionSchemaError,
    UnknownSnapshotError,
    VintageStatus,
    as_of_join,
    as_of_join_one,
    content_digest,
    derive_clocks_from_acceptance_timestamp,
    event_time_from_period_end,
    hindsight_audit,
    june_formation_join,
    june_formation_rule,
    period_key,
    validate_dataset,
)
from aiquant.pit.periods import is_stale, local_date_new_york, shift_months, staleness_cutoff
from aiquant.storage.reasons import MissingReason

CONCEPT = "Equity"
JUNE_28 = datetime(2024, 6, 28, 20, 0, tzinfo=UTC)
RULE_2023 = PeriodRule(calendar_year=2023, max_age_months=None)
PUBLISHED = datetime(2024, 2, 20, 21, 15, tzinfo=UTC)


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def mk(
    row_id: str = "r1",
    *,
    entity: str = "E",
    version: int = 1,
    value: int | str = 100,
    end: date = date(2023, 12, 31),
    fp_type: str = "FY",
    vintage: VintageStatus = VintageStatus.ORIGINAL,
    published: datetime = PUBLISHED,
    precision: PublishedAtPrecision = PublishedAtPrecision.INSTANT,
    available: datetime | None = None,
    **overrides: Any,
) -> StatementVersion:
    """A valid row; ``overrides`` replace any field (used to make invalid rows)."""
    fiscal = FiscalPeriod(fp_type, date(end.year - 1, end.month, 1), end)
    unverified = not vintage.is_verified
    fields: dict[str, Any] = {
        "row_id": row_id,
        "entity": entity,
        "concept": CONCEPT,
        "period": period_key(fiscal),
        "version": version,
        "value": Decimal(str(value)),
        "units": "USD",
        "form": None if unverified else "10-K",
        "accession": None if unverified else f"acc-{row_id}",
        "fiscal_period": fiscal,
        "vintage_status": vintage,
        "event_time": event_time_from_period_end(end),
        "published_at": published,
        "published_at_precision": precision,
        "available_at": available or published + timedelta(days=1),
        "ingested_at": utc(2026, 10, 4, 9),
        "form_missing_reason": MissingReason.UNKNOWN if unverified else None,
        "accession_missing_reason": MissingReason.UNKNOWN if unverified else None,
    }
    if "value_raw" in overrides:  # an invalid value must reach the record unconverted
        fields["value"] = overrides.pop("value_raw")
    fields.update(overrides)
    return StatementVersion(**fields)


def one(rows: list[StatementVersion], when: datetime = JUNE_28, **kw: Any) -> JoinResult:
    kw.setdefault("panel", Panel.PIT)
    kw.setdefault("period_rule", RULE_2023)
    kw.setdefault("entity", "E")
    return as_of_join_one(rows, when, "SNAP", concept=CONCEPT, **kw)


# =============================================================================================
# Record validation (W01)
# =============================================================================================


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"row_id": ""}, "row_id"),
        ({"row_id": "   "}, "row_id"),
        ({"row_id": 7}, "row_id"),
        ({"entity": ""}, "entity"),
        ({"concept": ""}, "concept"),
        ({"units": ""}, "units"),
        ({"units": None}, "units"),
        ({"version": 0}, "version"),
        ({"version": -1}, "version"),
        ({"version": True}, "version"),
        ({"version": 1.0}, "version"),
        ({"version": "1"}, "version"),
        ({"value_raw": 100.0}, "Decimal"),
        ({"value_raw": 100}, "Decimal"),
        ({"value_raw": "100"}, "Decimal"),
        ({"value_raw": None}, "Decimal"),
        ({"value_raw": Decimal("NaN")}, "finite"),
        ({"value_raw": Decimal("Infinity")}, "finite"),
        ({"value_raw": Decimal("-Infinity")}, "finite"),
        ({"form": None}, "form is null"),
        ({"accession": None}, "accession is null"),
        ({"form": "", "form_missing_reason": None}, "form"),
        ({"form": "10-K", "form_missing_reason": MissingReason.UNKNOWN}, "form is present"),
        (
            {"accession": "x", "accession_missing_reason": MissingReason.NO_TRADE},
            "accession is present",
        ),
        ({"form": None, "form_missing_reason": "unknown"}, "form is null"),
        ({"fiscal_period": {"type": "FY"}}, "FiscalPeriod"),
        ({"vintage_status": "original"}, "vintage_status"),
        ({"vintage_status": "restated"}, "vintage_status"),
        ({"published_at_precision": "instant"}, "published_at_precision"),
        ({"period": "FY:2022-12-31"}, "disagrees"),
        ({"period": "2023-12-31"}, "disagrees"),
        ({"period": "Q4:2023-12-31"}, "disagrees"),
    ],
)
def test_invalid_row_fields_are_schema_errors(overrides: dict[str, Any], match: str) -> None:
    with pytest.raises(StatementVersionSchemaError, match=match):
        mk(**overrides)


@pytest.mark.parametrize("clock", ["event_time", "published_at", "available_at", "ingested_at"])
def test_naive_clock_is_a_schema_error(clock: str) -> None:
    naive = datetime(2024, 3, 1, 12, 0)
    with pytest.raises(StatementVersionSchemaError, match="invalid clocks"):
        mk(**{clock: naive})


@pytest.mark.parametrize("clock", ["event_time", "published_at", "available_at", "ingested_at"])
def test_non_utc_clock_is_a_schema_error(clock: str) -> None:
    est = datetime(2024, 3, 1, 12, 0, tzinfo=timezone(timedelta(hours=-5)))
    with pytest.raises(StatementVersionSchemaError, match="invalid clocks"):
        mk(published=utc(2024, 2, 1), available=utc(2024, 3, 2), **{clock: est})


@pytest.mark.parametrize("clock", ["event_time", "published_at", "available_at", "ingested_at"])
def test_non_datetime_clock_is_a_schema_error(clock: str) -> None:
    with pytest.raises(StatementVersionSchemaError, match="invalid clocks"):
        mk(**{clock: "2024-03-01T12:00:00Z"})


def test_available_before_published_or_event_is_a_schema_error() -> None:
    """D10 / wp2 I2: available_at must be >= published_at and >= event_time."""
    with pytest.raises(StatementVersionSchemaError, match="invalid clocks"):
        mk(published=utc(2024, 2, 20), available=utc(2024, 2, 19, 23, 59))
    with pytest.raises(StatementVersionSchemaError, match="invalid clocks"):
        mk(published=utc(2023, 11, 1), available=utc(2023, 12, 31, 23, 59))
    # equality is allowed on both sides
    row = mk(published=utc(2024, 2, 20), available=utc(2024, 2, 20))
    assert row.available_at == row.published_at


@pytest.mark.parametrize(
    "args",
    [
        ("", date(2023, 1, 1), date(2023, 12, 31)),
        ("F:Y", date(2023, 1, 1), date(2023, 12, 31)),
        (None, date(2023, 1, 1), date(2023, 12, 31)),
        ("FY", date(2023, 12, 31), date(2023, 1, 1)),
        ("FY", datetime(2023, 1, 1, tzinfo=UTC), date(2023, 12, 31)),
        ("FY", date(2023, 1, 1), datetime(2023, 12, 31, tzinfo=UTC)),
        ("FY", "2023-01-01", date(2023, 12, 31)),
        ("FY", date(2023, 1, 1), None),
    ],
)
def test_invalid_fiscal_periods(args: tuple[Any, ...]) -> None:
    with pytest.raises(StatementVersionSchemaError):
        FiscalPeriod(*args)


def test_single_day_fiscal_period_is_valid() -> None:
    assert FiscalPeriod("FY", date(2023, 12, 31), date(2023, 12, 31)).is_annual


def test_schema_error_is_a_value_error() -> None:
    assert issubclass(StatementVersionSchemaError, ValueError)


# =============================================================================================
# Dataset validation
# =============================================================================================


def test_duplicate_key_is_a_dataset_error_naming_both_rows() -> None:
    a, b = mk("a"), mk("b")  # same key (E, FY:2023-12-31, Equity, 1)
    with pytest.raises(StatementVersionSchemaError, match="duplicate key") as info:
        validate_dataset([a, b])
    assert "'a'" in str(info.value)
    assert "'b'" in str(info.value)


def test_duplicate_row_id_is_a_dataset_error() -> None:
    with pytest.raises(StatementVersionSchemaError, match="duplicate row_id"):
        validate_dataset([mk("a"), mk("a", version=2)])


def test_non_row_element_is_a_dataset_error() -> None:
    with pytest.raises(StatementVersionSchemaError, match="StatementVersion"):
        validate_dataset([mk("a"), {"row_id": "b"}])  # type: ignore[list-item]


def test_validate_dataset_accepts_empty_and_iterators() -> None:
    assert validate_dataset([]) == ()
    rows = [mk("a"), mk("b", version=2)]
    assert validate_dataset(iter(rows)) == tuple(rows)


def test_content_digest_rejects_duplicate_keys() -> None:
    with pytest.raises(StatementVersionSchemaError):
        content_digest([mk("a"), mk("b")])


def test_two_eligible_rows_with_one_key_raise_a_schema_error_not_a_decision() -> None:
    with pytest.raises(StatementVersionSchemaError, match="share the key"):
        one([mk("a"), mk("b")])


def test_a_duplicate_key_that_is_not_yet_available_does_not_affect_the_decision() -> None:
    """Decision scope: only rows with available_at <= d are examined by the join."""
    keeper = mk("a")
    future_dup = mk("b", published=utc(2024, 8, 1), available=utc(2024, 8, 2))
    res = one([keeper, future_dup])
    assert res.status is JoinStatus.SELECTED
    assert res.row_id == "a"
    with pytest.raises(StatementVersionSchemaError):
        one([keeper, future_dup], when=utc(2024, 9, 30, 20))


# =============================================================================================
# P5: AMBIGUOUS_VERSION_ORDER
# =============================================================================================


def _assert_rejected(res: JoinResult, code: RejectionCode, versions: tuple[int, ...]) -> None:
    assert res.status is JoinStatus.REJECTED
    assert res.error_code is code
    assert res.error_versions == versions
    assert res.error_period == "FY:2023-12-31"
    # fail visibly: no value, no row, no fallback, no audit map
    assert res.value is None
    assert res.row_id is None
    assert res.version is None
    assert res.period is None
    assert res.step2 is None
    assert res.reason_code is None
    assert res.detail is None
    message = res.message or ""
    assert "'E'" in message
    assert f"'{CONCEPT}'" in message
    assert "'FY:2023-12-31'" in message
    assert str(list(versions)) in message
    with pytest.raises(JoinRejectedError, match=code.value) as info:
        res.raise_if_rejected()
    assert info.value.code is code
    assert isinstance(info.value, ValueError)


@pytest.mark.parametrize(("v1", "v2"), [(100, 80), (100, 100)])
def test_identical_published_at_rejects_whatever_the_values(v1: int, v2: int) -> None:
    """P5.2 and P5.6: equal values do not rescue a tie."""
    t = utc(2024, 2, 20, 21, 15)
    res = one(
        [mk("a", version=1, value=v1, published=t), mk("b", version=2, value=v2, published=t)]
    )
    _assert_rejected(res, RejectionCode.AMBIGUOUS_VERSION_ORDER, (1, 2))


def test_tie_rejects_in_both_panels_and_never_returns_the_older_version() -> None:
    t = utc(2024, 2, 20, 21, 15)
    older = mk("a", version=1, value=1, published=utc(2024, 1, 15, 15))
    tied_x = mk("b", version=2, value=2, published=t)
    tied_y = mk("c", version=3, value=3, published=t)
    for panel in Panel:
        res = one([older, tied_x, tied_y], panel=panel)
        _assert_rejected(res, RejectionCode.AMBIGUOUS_VERSION_ORDER, (2, 3))


def test_tie_is_independent_of_row_order() -> None:
    t = utc(2024, 2, 20, 21, 15)
    rows = [mk("a", version=1, published=t), mk("b", version=2, published=t)]
    assert one(rows) == one(list(reversed(rows)))


def test_same_ny_day_with_a_date_only_row_is_a_tie() -> None:
    date_row = mk(
        "a", version=1, published=utc(2024, 2, 20, 5), precision=PublishedAtPrecision.DATE
    )
    instant_row = mk("b", version=2, published=utc(2024, 2, 20, 22), available=utc(2024, 2, 21, 21))
    _assert_rejected(one([date_row, instant_row]), RejectionCode.AMBIGUOUS_VERSION_ORDER, (1, 2))
    # the date-only row may be the later version as well
    date_later = mk(
        "c", version=2, published=utc(2024, 2, 20, 5), precision=PublishedAtPrecision.DATE
    )
    instant_first = mk(
        "d", version=1, published=utc(2024, 2, 20, 4), available=utc(2024, 2, 21, 21)
    )
    # published 04:00Z is NY Feb 19 23:00 (EST): different local day -> NOT a tie, v2 wins
    assert one([instant_first, date_later]).version == 2


def test_same_ny_day_with_two_instant_rows_is_not_a_tie() -> None:
    first = mk("a", version=1, value=1, published=utc(2024, 2, 20, 15))
    second = mk("b", version=2, value=2, published=utc(2024, 2, 20, 21), available=utc(2024, 2, 22))
    res = one([first, second])
    assert (res.status, res.version, res.value) == (JoinStatus.SELECTED, 2, Decimal(2))


def test_ny_local_day_boundary_decides_the_date_tie_not_the_utc_day() -> None:
    # Both on NY Feb 20 although the UTC dates differ: tie.
    a = mk("a", version=1, published=utc(2024, 2, 20, 5), precision=PublishedAtPrecision.DATE)
    b = mk("b", version=2, published=utc(2024, 2, 21, 4, 59), precision=PublishedAtPrecision.DATE,
           available=utc(2024, 2, 21, 21))  # fmt: skip
    _assert_rejected(one([a, b]), RejectionCode.AMBIGUOUS_VERSION_ORDER, (1, 2))
    # One minute later it is NY Feb 21 (00:00 EST = 05:00Z): different day, v2 wins.
    c = mk("c", version=2, published=utc(2024, 2, 21, 5), precision=PublishedAtPrecision.DATE,
           available=utc(2024, 2, 21, 21))  # fmt: skip
    res = one([a, c])
    assert (res.status, res.version) == (JoinStatus.SELECTED, 2)


def test_two_date_rows_on_different_days_order_normally() -> None:
    a = mk("a", version=1, published=utc(2024, 2, 20, 5), precision=PublishedAtPrecision.DATE)
    b = mk("b", version=2, published=utc(2024, 2, 21, 5), precision=PublishedAtPrecision.DATE,
           available=utc(2024, 2, 22, 21))  # fmt: skip
    assert one([a, b]).version == 2


def test_only_the_tie_with_the_top_row_matters() -> None:
    """An older same-day pair is harmless when a strictly later unique version is eligible."""
    old_a = mk("a", version=1, published=utc(2024, 1, 10, 5), precision=PublishedAtPrecision.DATE)
    old_b = mk("b", version=2, published=utc(2024, 1, 10, 6), precision=PublishedAtPrecision.DATE)
    top = mk("c", version=3, value=3, published=utc(2024, 3, 1, 15))
    res = one([old_a, old_b, top])
    assert (res.status, res.version) == (JoinStatus.SELECTED, 3)
    assert res.step2_map() == {"FY:2023-12-31": 3}


# =============================================================================================
# P5: VERSION_ORDER_INCONSISTENT
# =============================================================================================


def test_higher_version_published_earlier_is_inconsistent() -> None:
    v1 = mk("a", version=1, published=utc(2024, 3, 1, 15))
    v2 = mk("b", version=2, published=utc(2024, 2, 1, 15))
    _assert_rejected(one([v1, v2]), RejectionCode.VERSION_ORDER_INCONSISTENT, (1, 2))


def test_ordinal_gaps_are_fine_but_a_contradiction_across_a_gap_is_not() -> None:
    ok = one([mk("a", version=1, published=utc(2024, 2, 1, 15)),
              mk("b", version=5, value=5, published=utc(2024, 3, 1, 15))])  # fmt: skip
    assert (ok.status, ok.version) == (JoinStatus.SELECTED, 5)
    bad = one([mk("a", version=1, published=utc(2024, 3, 1, 15)),
               mk("b", version=5, published=utc(2024, 2, 1, 15))])  # fmt: skip
    _assert_rejected(bad, RejectionCode.VERSION_ORDER_INCONSISTENT, (1, 5))


def test_inconsistency_takes_precedence_over_a_tie() -> None:
    """W05.3: the ordinal check runs first. v2/v3 tie, but v1 is later than both."""
    t = utc(2024, 2, 1, 15)
    rows = [
        mk("a", version=1, published=utc(2024, 3, 1, 15)),
        mk("b", version=2, published=t),
        mk("c", version=3, published=t),
    ]
    _assert_rejected(one(rows), RejectionCode.VERSION_ORDER_INCONSISTENT, (1, 2, 3))


def test_equal_published_at_across_versions_is_a_tie_not_an_inconsistency() -> None:
    t = utc(2024, 2, 1, 15)
    res = one([mk("a", version=1, published=t), mk("b", version=2, published=t)])
    assert res.error_code is RejectionCode.AMBIGUOUS_VERSION_ORDER


# =============================================================================================
# P5.4 / P5.5: decision scope and query scope of a rejection
# =============================================================================================


def test_a_future_tie_or_contradiction_never_changes_an_earlier_decision() -> None:
    v1 = mk("a", version=1, value=100, published=utc(2024, 2, 20, 21, 15))
    # v2 and v3 are published (and available) after d and tie with each other.
    t = utc(2024, 8, 15, 14)
    v2 = mk("b", version=2, value=80, published=t, available=utc(2024, 8, 30, 20))
    v3 = mk("c", version=3, value=70, published=t, available=utc(2024, 8, 30, 20))
    early = one([v1, v2, v3])
    assert (early.status, early.version, early.value) == (JoinStatus.SELECTED, 1, Decimal(100))
    assert early == one([v1])  # identical to the prefix
    late = one([v1, v2, v3], when=utc(2024, 9, 30, 20))
    _assert_rejected(late, RejectionCode.AMBIGUOUS_VERSION_ORDER, (2, 3))
    # the same with a contradiction instead of a tie
    v2c = mk("b", version=2, value=80, published=utc(2024, 1, 5), available=utc(2024, 8, 30, 20))
    assert one([v1, v2c]) == one([v1])
    _assert_rejected(
        one([v1, v2c], when=utc(2024, 9, 30, 20)), RejectionCode.VERSION_ORDER_INCONSISTENT, (1, 2)
    )


def test_a_defect_in_another_period_does_not_fail_the_query() -> None:
    t = utc(2023, 3, 1, 15)
    bad_2022 = [
        mk("a", version=1, end=date(2022, 12, 31), published=t),
        mk("b", version=2, end=date(2022, 12, 31), published=t),
    ]
    good_2023 = mk("c", version=1, value=7)
    res = one([*bad_2022, good_2023])
    assert (res.status, res.value) == (JoinStatus.SELECTED, Decimal(7))
    assert res.step2_map() == {"FY:2022-12-31": None, "FY:2023-12-31": 1}
    # Asking for the defective year rejects, with the other year ignored.
    bad = one([*bad_2022, good_2023], period_rule=PeriodRule(2022, None))
    assert bad.status is JoinStatus.REJECTED
    assert bad.error_period == "FY:2022-12-31"


def test_no_fallback_to_an_older_year_when_the_required_group_is_defective() -> None:
    t = utc(2024, 2, 1, 15)
    older_fresh = mk("o", end=date(2022, 12, 31), published=utc(2023, 2, 1, 15))
    tie = [mk("a", version=1, published=t), mk("b", version=2, published=t)]
    res = one([older_fresh, *tie])
    _assert_rejected(res, RejectionCode.AMBIGUOUS_VERSION_ORDER, (1, 2))


def test_rejection_is_per_query() -> None:
    t = utc(2024, 2, 20, 21, 15)
    rows = [
        mk("a", version=1, published=t),
        mk("b", version=2, published=t),
        mk("c", entity="F", value=9),
    ]
    results = as_of_join(
        rows,
        JUNE_28,
        "SNAP",
        queries=[Query("E", CONCEPT), Query("F", CONCEPT), Query("G", CONCEPT)],
        panel=Panel.PIT,
        period_rule=RULE_2023,
    )
    assert [r.status for r in results] == [
        JoinStatus.REJECTED,
        JoinStatus.SELECTED,
        JoinStatus.MISSING,
    ]
    assert [r.entity for r in results] == ["E", "F", "G"]


def test_unverified_rows_cannot_make_the_pit_panel_reject_but_can_the_exploratory_one() -> None:
    """P4: restated rows are removed in step 1 of the PIT panel, so their tie is invisible."""
    verified = mk("v", version=1, value=100, published=utc(2024, 2, 20, 21, 15))
    t = utc(2024, 4, 1, 15)
    r2 = mk("x", version=2, value=80, vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE, published=t)
    r3 = mk("y", version=3, value=70, vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE, published=t)
    pit = one([verified, r2, r3], panel=Panel.PIT)
    assert (pit.status, pit.version, pit.value) == (JoinStatus.SELECTED, 1, Decimal(100))
    assert pit.step1_row_ids == frozenset({"v"})
    exploratory = one([verified, r2, r3], panel=Panel.EXPLORATORY)
    _assert_rejected(exploratory, RejectionCode.AMBIGUOUS_VERSION_ORDER, (2, 3))


# =============================================================================================
# P11: SNAPSHOT_CONTENT_MISMATCH
# =============================================================================================


def _registered() -> tuple[SnapshotContentRegistry, list[StatementVersion]]:
    rows = [mk("a", version=1), mk("b", version=2, value=80, published=utc(2024, 8, 15, 14))]
    registry = SnapshotContentRegistry()
    registry.register("SNAP", rows)
    return registry, rows


@pytest.mark.parametrize(
    "mutate",
    [
        lambda rows: [dataclasses.replace(rows[0], value=Decimal(101)), rows[1]],
        lambda rows: [rows[0]],
        lambda rows: [*rows, mk("c", version=3, published=utc(2024, 9, 1, 15))],
        lambda rows: [rows[0], dataclasses.replace(rows[1], ingested_at=utc(2026, 10, 5))],
        lambda rows: [],
    ],
    ids=["changed_value", "removed_row", "appended_row", "changed_ingested_at", "emptied"],
)
def test_changed_content_under_the_same_snapshot_id_rejects_every_query(mutate: Any) -> None:
    registry, rows = _registered()
    queries = [Query("E", CONCEPT), Query("F", CONCEPT)]
    results = as_of_join(
        mutate(rows),
        JUNE_28,
        "SNAP",
        queries=queries,
        panel=Panel.PIT,
        period_rule=RULE_2023,
        registry=registry,
    )
    assert len(results) == 2
    for res in results:
        assert res.status is JoinStatus.REJECTED
        assert res.error_code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH
        assert res.snapshot_id == "SNAP"
        assert "SNAP" in (res.message or "")
        assert res.value is None
        assert res.step2 is None
        with pytest.raises(JoinRejectedError, match="SNAPSHOT_CONTENT_MISMATCH"):
            res.raise_if_rejected()


def test_unchanged_content_passes_even_when_order_differs() -> None:
    registry, rows = _registered()
    res = as_of_join_one(
        list(reversed(rows)),
        JUNE_28,
        "SNAP",
        entity="E",
        concept=CONCEPT,
        panel=Panel.PIT,
        period_rule=RULE_2023,
        registry=registry,
    )
    assert res.status is JoinStatus.SELECTED
    assert res.snapshot_id == "SNAP"


def test_registry_refuses_to_rebind_an_id_and_keeps_the_old_content() -> None:
    registry, rows = _registered()
    old = registry.digest("SNAP")
    with pytest.raises(SnapshotContentMismatchError, match="SNAPSHOT_CONTENT_MISMATCH") as info:
        registry.register("SNAP", [*rows, mk("c", version=3, published=utc(2024, 9, 1, 15))])
    assert info.value.code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH
    assert info.value.snapshot_id == "SNAP"
    assert registry.digest("SNAP") == old
    assert registry.register("SNAP", rows) == old  # idempotent for identical content
    registry.verify("SNAP", rows)


def test_unknown_snapshot_ids() -> None:
    registry, rows = _registered()
    with pytest.raises(UnknownSnapshotError):
        registry.verify("OTHER", rows)
    with pytest.raises(UnknownSnapshotError):
        registry.digest("OTHER")
    with pytest.raises(UnknownSnapshotError):
        as_of_join(
            rows,
            JUNE_28,
            "OTHER",
            queries=[Query("E", CONCEPT)],
            panel=Panel.PIT,
            period_rule=RULE_2023,
            registry=registry,
        )


@pytest.mark.parametrize("bad_id", ["", "   ", None, 5])
def test_blank_or_non_string_snapshot_ids_are_rejected(bad_id: Any) -> None:
    registry = SnapshotContentRegistry()
    with pytest.raises(ValueError, match="snapshot_id"):
        registry.register(bad_id, [mk("a")])
    with pytest.raises(ValueError, match="snapshot_id"):
        registry.verify(bad_id, [mk("a")])


def test_registry_given_without_a_snapshot_id_is_a_usage_error() -> None:
    registry, rows = _registered()
    with pytest.raises(ValueError, match="snapshot_id is None"):
        as_of_join(
            rows,
            JUNE_28,
            None,
            queries=[Query("E", CONCEPT)],
            panel=Panel.PIT,
            period_rule=RULE_2023,
            registry=registry,
        )


_DIGEST_VARIANTS: dict[str, Any] = {
    "row_id": lambda r: dataclasses.replace(r, row_id="other"),
    "entity": lambda r: dataclasses.replace(r, entity="E2"),
    "concept": lambda r: dataclasses.replace(r, concept="Assets"),
    "value": lambda r: dataclasses.replace(r, value=Decimal("100.0")),
    "units": lambda r: dataclasses.replace(r, units="EUR"),
    "form": lambda r: dataclasses.replace(r, form="10-K/A"),
    "accession": lambda r: dataclasses.replace(r, accession="acc-other"),
    "vintage": lambda r: dataclasses.replace(r, vintage_status=VintageStatus.AMENDMENT),
    "event_time": lambda r: dataclasses.replace(r, event_time=r.event_time + timedelta(days=1)),
    "published_at": lambda r: dataclasses.replace(r, published_at=r.published_at + timedelta(1)),
    "precision": lambda r: dataclasses.replace(r, published_at_precision=PublishedAtPrecision.DATE),
    "available_at": lambda r: dataclasses.replace(r, available_at=r.available_at + timedelta(1)),
    "ingested_at": lambda r: dataclasses.replace(r, ingested_at=r.ingested_at + timedelta(1)),
    "version": lambda r: dataclasses.replace(r, version=2),
    "fiscal_start": lambda r: dataclasses.replace(
        r, fiscal_period=FiscalPeriod("FY", date(2023, 1, 2), date(2023, 12, 31))
    ),
}


@pytest.mark.parametrize("name", sorted(_DIGEST_VARIANTS))
def test_every_field_is_part_of_the_snapshot_digest(name: str) -> None:
    base = mk("a")
    assert content_digest([_DIGEST_VARIANTS[name](base)]) != content_digest([base])


def test_missing_reason_is_part_of_the_snapshot_digest() -> None:
    a = mk("a", vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE)
    b = dataclasses.replace(a, form_missing_reason=MissingReason.OUTAGE)
    c = dataclasses.replace(a, accession_missing_reason=MissingReason.OUTAGE)
    assert len({content_digest([a]), content_digest([b]), content_digest([c])}) == 3


# =============================================================================================
# June rule: NOT_A_JUNE_DECISION / UNSUPPORTED_OFFSET
# =============================================================================================


@pytest.mark.parametrize("offset", [1, 2])
@pytest.mark.parametrize("month", [1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12])
def test_outside_june_is_not_a_june_decision(month: int, offset: int) -> None:
    when = datetime(2024, month, 15, 16, tzinfo=UTC)
    with pytest.raises(PeriodRuleError, match="NOT_A_JUNE_DECISION") as info:
        june_formation_rule(when, offset)
    assert info.value.code is RejectionCode.NOT_A_JUNE_DECISION
    assert isinstance(info.value, ValueError)
    assert f"2024-{month:02d}-15" in info.value.detail


@pytest.mark.parametrize(
    ("instant", "is_june"),
    [
        (datetime(2024, 5, 31, 23, 59, 59, tzinfo=UTC), False),
        (datetime(2024, 6, 1, 3, 59, 59, tzinfo=UTC), False),  # NY: May 31 23:59:59 EDT
        (datetime(2024, 6, 1, 4, 0, 0, tzinfo=UTC), True),  # NY: June 1 00:00 EDT
        (datetime(2024, 7, 1, 3, 59, 59, tzinfo=UTC), True),  # NY: June 30 23:59:59 EDT
        (datetime(2024, 7, 1, 4, 0, 0, tzinfo=UTC), False),  # NY: July 1 00:00 EDT
    ],
)
def test_june_is_decided_by_the_new_york_local_date_not_utc(
    instant: datetime, is_june: bool
) -> None:
    if is_june:
        assert june_formation_rule(instant, 1).calendar_year == 2023
    else:
        with pytest.raises(PeriodRuleError) as info:
            june_formation_rule(instant, 1)
        assert info.value.code is RejectionCode.NOT_A_JUNE_DECISION


@pytest.mark.parametrize("offset", [0, 3, -1, 10, 1.0, 2.0, True, False, "1", None, (1,)])
def test_unsupported_offsets(offset: Any) -> None:
    with pytest.raises(PeriodRuleError, match="UNSUPPORTED_OFFSET") as info:
        june_formation_rule(JUNE_28, offset)
    assert info.value.code is RejectionCode.UNSUPPORTED_OFFSET


def test_offset_is_checked_before_the_month() -> None:
    """Design choice 4: offset 3 in July is UNSUPPORTED_OFFSET."""
    with pytest.raises(PeriodRuleError) as info:
        june_formation_rule(utc(2024, 7, 15, 16), 3)
    assert info.value.code is RejectionCode.UNSUPPORTED_OFFSET


def test_june_rule_values_are_exact() -> None:
    one_rule, two_rule = june_formation_rule(JUNE_28, 1), june_formation_rule(JUNE_28, 2)
    assert (one_rule.calendar_year, one_rule.max_age_months) == (2023, 18)
    assert (two_rule.calendar_year, two_rule.max_age_months) == (2022, None)
    assert one_rule.annual
    assert two_rule.annual


def test_june_rule_requires_a_utc_decision() -> None:
    with pytest.raises(ValueError, match="UTC"):
        june_formation_rule(datetime(2024, 6, 28, 16), 1)
    with pytest.raises(TypeError):
        june_formation_rule("2024-06-28", 1)  # type: ignore[arg-type]


class _ExplodingRows:
    """Any access to the rows fails: proves the join did not read them."""

    def __iter__(self) -> Iterator[StatementVersion]:
        raise AssertionError("rows were read")

    def __len__(self) -> int:
        raise AssertionError("rows were read")

    def __getitem__(self, item: object) -> StatementVersion:
        raise AssertionError("rows were read")


@pytest.mark.parametrize(
    ("when", "offset", "code"),
    [
        (utc(2024, 7, 2, 16), 1, RejectionCode.NOT_A_JUNE_DECISION),
        (utc(2024, 7, 2, 16), 2, RejectionCode.NOT_A_JUNE_DECISION),
        (JUNE_28, 3, RejectionCode.UNSUPPORTED_OFFSET),
        (JUNE_28, 0, RejectionCode.UNSUPPORTED_OFFSET),
        (utc(2024, 7, 2, 16), 3, RejectionCode.UNSUPPORTED_OFFSET),
    ],
)
def test_june_formation_join_returns_rejected_records_without_reading_rows(
    when: datetime, offset: int, code: RejectionCode
) -> None:
    results = june_formation_join(
        _ExplodingRows(),  # type: ignore[arg-type]
        when,
        "SNAP",
        offset=offset,
        queries=[Query("E", CONCEPT), Query("F", "Assets")],
        panel=Panel.PIT,
    )
    assert [(r.entity, r.concept) for r in results] == [("E", CONCEPT), ("F", "Assets")]
    for res in results:
        assert res.status is JoinStatus.REJECTED
        assert res.error_code is code
        assert res.period_rule is None
        assert res.snapshot_id == "SNAP"
        assert res.value is None
        assert res.step2 is None
        assert res.message
        with pytest.raises(JoinRejectedError) as info:
            res.raise_if_rejected()
        assert info.value.code is code


def test_june_formation_join_requires_a_utc_decision() -> None:
    for bad in (
        datetime(2024, 6, 28, 16),
        datetime(2024, 6, 28, 16, tzinfo=timezone(timedelta(hours=2))),
    ):
        with pytest.raises(ValueError, match="UTC"):
            june_formation_join(
                [mk("a")], bad, "SNAP", offset=1, queries=[Query("E", CONCEPT)], panel=Panel.PIT
            )
    with pytest.raises(TypeError):
        june_formation_join(
            [mk("a")],
            "2024-06-28",  # type: ignore[arg-type]
            "SNAP",
            offset=1,
            queries=[Query("E", CONCEPT)],
            panel=Panel.PIT,
        )


def test_june_formation_join_with_a_registry_still_checks_content() -> None:
    registry, rows = _registered()
    changed = [dataclasses.replace(rows[0], value=Decimal(1)), rows[1]]
    (res,) = june_formation_join(
        changed,
        JUNE_28,
        "SNAP",
        offset=1,
        queries=[Query("E", CONCEPT)],
        panel=Panel.PIT,
        registry=registry,
    )
    assert res.error_code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH


# =============================================================================================
# Naive datetimes and bad arguments
# =============================================================================================


@pytest.mark.parametrize(
    "bad",
    [
        datetime(2024, 6, 28, 20),
        datetime(2024, 6, 28, 16, tzinfo=timezone(timedelta(hours=-4))),
        datetime(2024, 6, 28, 22, tzinfo=timezone(timedelta(hours=2))),
    ],
    ids=["naive", "utc_minus_4", "utc_plus_2"],
)
def test_join_rejects_naive_and_non_utc_decisions(bad: datetime) -> None:
    with pytest.raises(ValueError, match="UTC"):
        one([mk("a")], when=bad)


def test_join_rejects_a_non_datetime_decision() -> None:
    for bad in ("2024-06-28T20:00:00Z", date(2024, 6, 28), 1719604800, None):
        with pytest.raises(TypeError, match="decision_utc"):
            one([mk("a")], when=bad)  # type: ignore[arg-type]


def test_a_decision_with_a_utc_alias_offset_zero_is_accepted() -> None:
    res = one([mk("a")], when=datetime(2024, 6, 28, 20, tzinfo=timezone(timedelta(0))))
    assert res.status is JoinStatus.SELECTED


def test_bad_panel_rule_and_queries_are_type_errors() -> None:
    rows = [mk("a")]
    with pytest.raises(TypeError, match="panel"):
        one(rows, panel="pit")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="period_rule"):
        one(rows, period_rule={"calendar_year": 2023})  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Query"):
        as_of_join(
            rows,
            JUNE_28,
            "SNAP",
            queries=[("E", CONCEPT)],  # type: ignore[list-item]
            panel=Panel.PIT,
            period_rule=RULE_2023,
        )


def test_empty_query_list_returns_no_records() -> None:
    assert (
        as_of_join([mk("a")], JUNE_28, "SNAP", queries=[], panel=Panel.PIT, period_rule=RULE_2023)
        == ()
    )


@pytest.mark.parametrize("entity", ["", "  ", None, 3])
def test_query_fields_must_be_non_empty_strings(entity: Any) -> None:
    with pytest.raises(ValueError, match=r"Query\.entity"):
        Query(entity, CONCEPT)
    with pytest.raises(ValueError, match=r"Query\.concept"):
        Query("E", entity)


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"calendar_year": 2023, "max_age_months": None, "annual": False}, "annual"),
        ({"calendar_year": 2023, "max_age_months": None, "annual": 1}, "annual"),
        ({"calendar_year": "2023", "max_age_months": None}, "calendar_year"),
        ({"calendar_year": True, "max_age_months": None}, "calendar_year"),
        ({"calendar_year": 2023.0, "max_age_months": None}, "calendar_year"),
        ({"calendar_year": 2023, "max_age_months": 0}, "max_age_months"),
        ({"calendar_year": 2023, "max_age_months": -18}, "max_age_months"),
        ({"calendar_year": 2023, "max_age_months": True}, "max_age_months"),
        ({"calendar_year": 2023, "max_age_months": 1.5}, "max_age_months"),
        ({"calendar_year": 2023, "max_age_months": "18"}, "max_age_months"),
    ],
)
def test_invalid_period_rules(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        PeriodRule(**kwargs)


def test_non_utc_and_naive_inputs_to_period_helpers() -> None:
    with pytest.raises(ValueError, match="UTC"):
        local_date_new_york(datetime(2024, 6, 28, 20))
    with pytest.raises(ValueError, match="UTC"):
        staleness_cutoff(datetime(2024, 6, 28, 20), 18)
    with pytest.raises(ValueError, match="UTC"):
        is_stale(date(2023, 12, 31), datetime(2024, 6, 28, 20), 18)
    with pytest.raises(TypeError):
        local_date_new_york(date(2024, 6, 28))  # type: ignore[arg-type]


# =============================================================================================
# Availability: no default delay / schedule (H19), bad inputs
# =============================================================================================


def _schedule(instant: datetime) -> datetime:
    return instant  # a valid schedule: "now" is always a decision


def test_missing_delay_or_schedule_is_a_type_error() -> None:
    accepted = utc(2024, 2, 20, 21, 15)
    with pytest.raises(TypeError):
        derive_clocks_from_acceptance_timestamp(  # type: ignore[call-arg]
            accepted, decision_schedule=_schedule
        )
    with pytest.raises(TypeError):
        derive_clocks_from_acceptance_timestamp(  # type: ignore[call-arg]
            accepted, operational_delay=timedelta(0)
        )
    with pytest.raises(TypeError):
        derive_clocks_from_acceptance_timestamp(accepted)  # type: ignore[call-arg]
    with pytest.raises(TypeError):  # keyword-only: no positional use
        derive_clocks_from_acceptance_timestamp(  # type: ignore[misc]
            accepted, timedelta(0), _schedule
        )


def test_bad_delay_values_and_clock_inputs() -> None:
    accepted = utc(2024, 2, 20, 21, 15)
    with pytest.raises(ValueError, match=">= 0"):
        derive_clocks_from_acceptance_timestamp(
            accepted, operational_delay=timedelta(seconds=-1), decision_schedule=_schedule
        )
    with pytest.raises(TypeError, match="timedelta"):
        derive_clocks_from_acceptance_timestamp(
            accepted,
            operational_delay=48,  # type: ignore[arg-type]
            decision_schedule=_schedule,
        )
    with pytest.raises(ValueError, match="UTC"):
        derive_clocks_from_acceptance_timestamp(
            datetime(2024, 2, 20, 21, 15),
            operational_delay=timedelta(0),
            decision_schedule=_schedule,
        )


def test_a_schedule_that_breaks_its_contract_is_a_clock_error() -> None:
    accepted = utc(2024, 2, 20, 21, 15)

    def earlier(instant: datetime) -> datetime:
        return instant - timedelta(hours=1)

    def naive(instant: datetime) -> datetime:
        return instant.replace(tzinfo=None)

    for schedule in (earlier, naive):
        with pytest.raises(ClockError):
            derive_clocks_from_acceptance_timestamp(
                accepted, operational_delay=timedelta(0), decision_schedule=schedule
            )


def test_ready_exactly_at_a_decision_waits_for_the_next_one() -> None:
    """D12: strictly after. The schedule here has decisions at the top of every hour."""

    def hourly(instant: datetime) -> datetime:
        floor = instant.replace(minute=0, second=0, microsecond=0)
        return floor if floor == instant else floor + timedelta(hours=1)

    on_the_hour = utc(2024, 2, 20, 21)
    clocks = derive_clocks_from_acceptance_timestamp(
        on_the_hour, operational_delay=timedelta(0), decision_schedule=hourly
    )
    assert clocks.available_at == utc(2024, 2, 20, 22)
    assert clocks.published_at == on_the_hour


# =============================================================================================
# Staleness boundaries through the join (P7)
# =============================================================================================


def _fy2023_available() -> StatementVersion:
    return mk("a", published=utc(2024, 2, 20, 21, 15))


@pytest.mark.parametrize(
    ("when", "stale"),
    [
        # 12-month limit, FY ends 2023-12-31. Cutoff = local date of d minus 12 months.
        (datetime(2024, 12, 31, 20, tzinfo=UTC), False),  # cutoff 2023-12-31: equality, allowed
        (datetime(2025, 1, 1, 3, 59, tzinfo=UTC), False),  # NY still 2024-12-31 22:59
        (datetime(2025, 1, 1, 5, 0, tzinfo=UTC), True),  # NY 2025-01-01 00:00: cutoff 2024-01-01
        (datetime(2025, 3, 3, 20, tzinfo=UTC), True),
    ],
)
def test_staleness_boundary_uses_the_local_date_and_allows_equality(
    when: datetime, stale: bool
) -> None:
    res = one([_fy2023_available()], when=when, period_rule=PeriodRule(2023, 12))
    if stale:
        assert res.status is JoinStatus.MISSING
        assert res.detail is MissingDetail.STALE_OVER_MAX_AGE
        assert res.value is None
        assert res.reason_code is MissingReason.UNKNOWN
        assert res.step2_map() == {"FY:2023-12-31": 1}
    else:
        assert res.status is JoinStatus.SELECTED
        assert res.value == Decimal(100)


def test_stale_result_is_missing_not_zero_and_not_an_older_year() -> None:
    older = mk("o", end=date(2022, 12, 31), published=utc(2023, 2, 1, 15), value=55)
    res = one(
        [older, _fy2023_available()], when=utc(2025, 3, 3, 20), period_rule=PeriodRule(2023, 12)
    )
    assert res.status is JoinStatus.MISSING
    assert res.value is None  # in particular not Decimal(0) and not 55
    assert res.row_id is None


def test_max_age_none_never_makes_a_candidate_stale() -> None:
    res = one([_fy2023_available()], when=utc(2040, 1, 5, 20))
    assert res.status is JoinStatus.SELECTED


def test_missing_detail_stale_versus_no_annual_period_when_no_candidate() -> None:
    only_2022 = [mk("o", end=date(2022, 12, 31), published=utc(2023, 2, 1, 15))]
    # cutoff for 6 months at 2024-06-28 = 2023-12-28; 2022-12-31 is older: stale
    stale = one(only_2022, period_rule=PeriodRule(2023, 6))
    assert stale.detail is MissingDetail.STALE_OVER_MAX_AGE
    # cutoff for 24 months = 2022-06-28; 2022-12-31 is newer: not stale -> no annual period
    fresh = one(only_2022, period_rule=PeriodRule(2023, 24))
    assert fresh.detail is MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR
    unlimited = one(only_2022)
    assert unlimited.detail is MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR


def test_non_annual_rows_are_never_selected() -> None:
    quarterly = mk("q", fp_type="Q4", published=utc(2024, 2, 20, 21, 15))
    res = one([quarterly])
    assert res.status is JoinStatus.MISSING
    assert res.detail is MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR
    assert res.step2_map() == {"Q4:2023-12-31": 1}


def test_unverified_year_wins_over_every_later_missing_detail() -> None:
    restated = mk("x", vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE)
    res = one([restated], period_rule=PeriodRule(2023, 1))  # would also be stale
    assert res.detail is MissingDetail.UNVERIFIED_VINTAGE_ONLY
    assert res.route is Route.EXPLORATORY_PANEL_ONLY
    assert res.step1_row_ids == frozenset()
    # on the exploratory panel the same row is selected and flagged, even at 1 month of age
    exploratory = one([restated], panel=Panel.EXPLORATORY, period_rule=PeriodRule(2023, None))
    assert exploratory.status is JoinStatus.SELECTED
    assert exploratory.exclude_from_pit_claim is True


def test_shift_months_edge_cases() -> None:
    assert shift_months(date(2024, 5, 31), -18) == date(2022, 11, 30)
    assert shift_months(date(2024, 2, 29), -12) == date(2023, 2, 28)
    assert shift_months(date(2024, 3, 31), -1) == date(2024, 2, 29)
    assert shift_months(date(2024, 1, 31), -1) == date(2023, 12, 31)
    assert shift_months(date(2024, 12, 15), 1) == date(2025, 1, 15)
    assert shift_months(date(2024, 6, 28), 0) == date(2024, 6, 28)


# =============================================================================================
# Missing is never zero; impossible records cannot exist
# =============================================================================================


def test_missing_results_never_carry_a_value_and_always_a_reason() -> None:
    for rows, rule in (
        ([], RULE_2023),
        ([mk("a", vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE)], RULE_2023),
        ([mk("a", end=date(2021, 12, 31))], RULE_2023),
        ([mk("a", published=utc(2024, 8, 1))], RULE_2023),  # not yet available at JUNE_28
    ):
        res = one(rows, period_rule=rule)
        assert res.status is JoinStatus.MISSING
        assert res.value is None
        assert res.value != Decimal(0)
        assert res.reason_code is MissingReason.UNKNOWN
        assert res.detail is not None


def _base_result_kwargs(**over: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "snapshot_id": "S",
        "decision_utc": JUNE_28,
        "entity": "E",
        "concept": CONCEPT,
        "panel": Panel.PIT,
        "period_rule": RULE_2023,
        "status": JoinStatus.MISSING,
        "step2": (),
        "reason_code": MissingReason.UNKNOWN,
        "detail": MissingDetail.NO_VISIBLE_ROWS,
    }
    kwargs.update(over)
    return kwargs


@pytest.mark.parametrize(
    "over",
    [
        {"value": Decimal(0)},  # missing carrying a zero
        {"reason_code": None},
        {"reason_code": "unknown"},
        {"detail": None},
        {"step2": None},
        {"period_rule": None},
        {"route": Route.EXPLORATORY_PANEL_ONLY},  # route only with UNVERIFIED_VINTAGE_ONLY
        {"exclude_from_pit_claim": True},
        {"error_code": RejectionCode.UNSUPPORTED_OFFSET},
        {"message": "x"},
        {"period": "FY:2023-12-31"},
        {"row_id": "a"},
    ],
)
def test_missing_record_field_combinations(over: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="inconsistent JoinResult"):
        JoinResult(**_base_result_kwargs(**over))


@pytest.mark.parametrize(
    "over",
    [
        {"value": None},
        {"row_id": None},
        {"period": None},
        {"version": None},
        {"step2": None},
        {"reason_code": MissingReason.UNKNOWN},
        {"detail": MissingDetail.NO_VISIBLE_ROWS},
        {"error_code": RejectionCode.UNSUPPORTED_OFFSET},
    ],
)
def test_selected_record_field_combinations(over: dict[str, Any]) -> None:
    kwargs = _base_result_kwargs(
        status=JoinStatus.SELECTED,
        reason_code=None,
        detail=None,
        period="FY:2023-12-31",
        version=1,
        value=Decimal(1),
        row_id="a",
    )
    JoinResult(**kwargs)  # the base record is valid
    kwargs.update(over)
    with pytest.raises(ValueError, match="inconsistent JoinResult"):
        JoinResult(**kwargs)


@pytest.mark.parametrize(
    "over",
    [
        {"error_code": None},
        {"message": None},
        {"message": ""},
        {"step2": ()},
        {"value": Decimal(0)},
        {"reason_code": MissingReason.UNKNOWN},
        {"detail": MissingDetail.NO_VISIBLE_ROWS},
        {"route": Route.EXPLORATORY_PANEL_ONLY},
        {"exclude_from_pit_claim": False},
        {"period": "FY:2023-12-31"},
    ],
)
def test_rejected_record_field_combinations(over: dict[str, Any]) -> None:
    kwargs = _base_result_kwargs(
        status=JoinStatus.REJECTED,
        step2=None,
        reason_code=None,
        detail=None,
        error_code=RejectionCode.AMBIGUOUS_VERSION_ORDER,
        message="m",
    )
    JoinResult(**kwargs)
    kwargs.update(over)
    with pytest.raises(ValueError, match="inconsistent JoinResult"):
        JoinResult(**kwargs)


def test_raise_if_rejected_is_silent_for_selected_and_missing() -> None:
    selected = one([mk("a")])
    missing = one([])
    assert selected.status is JoinStatus.SELECTED
    assert missing.status is JoinStatus.MISSING
    selected.raise_if_rejected()
    missing.raise_if_rejected()


# =============================================================================================
# Hindsight audit misuse (layer 2 is defined for missing PIT results only)
# =============================================================================================


def test_hindsight_audit_refuses_selected_rejected_and_exploratory_results() -> None:
    selected = one([mk("a")])
    t = utc(2024, 2, 20, 21, 15)
    rejected = one([mk("a", version=1, published=t), mk("b", version=2, published=t)])
    exploratory_missing = one([], panel=Panel.EXPLORATORY)
    for res in (selected, rejected, exploratory_missing):
        with pytest.raises(ValueError, match="missing PIT-panel"):
            hindsight_audit(res, [mk("a")])


def test_hindsight_audit_uses_only_verified_annual_rows_ending_in_the_required_year() -> None:
    res = one([])  # nothing visible at JUNE_28
    later = utc(2024, 8, 1)
    cases = {
        "late": (mk("a", published=later), MissingReason.LATE_PUBLICATION),
        "unverified": (
            mk("a", published=later, vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE),
            MissingReason.UNKNOWN,
        ),
        "wrong_year": (mk("a", published=later, end=date(2022, 12, 31)), MissingReason.UNKNOWN),
        "non_annual": (mk("a", published=later, fp_type="Q4"), MissingReason.UNKNOWN),
        "other_entity": (mk("a", published=later, entity="F"), MissingReason.UNKNOWN),
    }
    for name, (row, reason) in cases.items():
        assert hindsight_audit(res, [row]).reason_code is reason, name
    no_row = hindsight_audit(res, [cases["other_entity"][0]])
    assert no_row.cause is HindsightCause.NO_ROW_IN_DATASET
    # a row visible at d (available_at == d) is not "late"
    visible = mk("v", published=utc(2024, 6, 27, 20), available=JUNE_28)
    assert hindsight_audit(one([]), [visible]).reason_code is MissingReason.UNKNOWN


def test_transition_period_takes_the_latest_period_end_in_the_required_year() -> None:
    """W08.1: several FY periods ending in the year (transition period): latest period_end."""
    early = mk("e", end=date(2023, 3, 31), value=1, published=utc(2023, 5, 1, 15))
    late = mk("l", end=date(2023, 12, 31), value=2, published=utc(2024, 2, 20, 21, 15))
    for rows in ([early, late], [late, early]):
        res = one(rows)
        assert (res.status, res.period, res.value) == (
            JoinStatus.SELECTED,
            "FY:2023-12-31",
            Decimal(2),
        )
    # before the later one is available the earlier one is the only candidate (no fallback
    # applies: it ends in the required year itself)
    assert one([early, late], when=utc(2024, 1, 31, 21)).period == "FY:2023-03-31"
    # a defect in the earlier period is ignored while the later period is chosen
    tie_v2 = mk("u", end=date(2023, 3, 31), version=2, published=utc(2023, 5, 1, 15))
    assert one([early, tie_v2, late]).period == "FY:2023-12-31"
