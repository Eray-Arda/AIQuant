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
    StatementVersion,
    StatementVersionSchemaError,
    UnknownSnapshotError,
    VintageStatus,
    as_of_join,
    as_of_join_one,
    derive_clocks_from_acceptance_timestamp,
    event_time_from_period_end,
    filing_date_availability,
    june_formation_join,
    june_formation_rule,
    load_verified_release,
    period_key,
    statement_versions_to_table,
    validate_dataset,
    write_statement_version_parquet,
)
from aiquant.pit.hindsight import HindsightCause, hindsight_audit
from aiquant.pit.periods import is_stale, local_date_new_york, shift_months, staleness_cutoff
from aiquant.storage.errors import ReleaseVersionExistsError
from aiquant.storage.reasons import MissingReason

CONCEPT = "Equity"
JUNE_28 = datetime(2024, 6, 28, 20, 0, tzinfo=UTC)
RULE_2023 = PeriodRule(calendar_year=2023, max_age_months=None)
PIT: Any = None  # the session PitStore, bound per module by tests/pit/conftest.py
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
    if available is None and precision is not PublishedAtPrecision.RECONSTRUCTED:
        # D34/D50: no earlier than the D9 availability of the New York day of publication.
        available = filing_date_availability(local_date_new_york(published))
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


def plain(res: JoinResult) -> JoinResult:
    """Neutralise the release identity: different datasets are different releases."""
    return dataclasses.replace(res, snapshot_id="-", snapshot_digest=None)


def one(rows: list[StatementVersion], when: datetime = JUNE_28, **kw: Any) -> JoinResult:
    kw.setdefault("panel", Panel.PIT)
    kw.setdefault("period_rule", RULE_2023)
    kw.setdefault("entity", "E")
    return as_of_join_one(PIT.source(rows), when, concept=CONCEPT, **kw)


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
    # equality is allowed on both sides (reconstructed precision: published_at is available_at,
    # P2; instant/date rows additionally need the D9 floor of D34/D50, tested separately)
    row = mk(
        published=utc(2024, 2, 20),
        available=utc(2024, 2, 20),
        precision=PublishedAtPrecision.RECONSTRUCTED,
    )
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


def test_writing_a_release_rejects_duplicate_keys() -> None:
    with pytest.raises(StatementVersionSchemaError, match="duplicate key"):
        statement_versions_to_table([mk("a"), mk("b")])
    with pytest.raises(StatementVersionSchemaError, match="duplicate key"):
        PIT.source([mk("a"), mk("b")])


def _release_with_raw_rows(version: str, *row_sets: list[StatementVersion]) -> ReleaseSource:
    """A release whose file concatenates row sets WITHOUT dataset validation (a bad publisher)."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    table = pa.concat_tables([statement_versions_to_table(rows) for rows in row_sets])
    path = PIT.root / f"{version}.parquet"
    pq.write_table(table, path)
    return PIT.publish_files([path], version)


def test_duplicate_keys_in_a_release_fail_at_join_time_as_a_data_defect() -> None:
    """Dataset rules are checked when the release is loaded, for the whole release (D35)."""
    source = _release_with_raw_rows("NEG_DUP_KEY", [mk("a")], [mk("b")])
    for when in (JUNE_28, utc(2024, 3, 1)):  # also when the duplicate is not yet available
        with pytest.raises(StatementVersionSchemaError, match="duplicate key"):
            as_of_join(
                source, when, queries=[Query("E", CONCEPT)], panel=Panel.PIT, period_rule=RULE_2023
            )


def test_duplicate_row_id_in_a_release_fails_at_join_time() -> None:
    source = _release_with_raw_rows("NEG_DUP_ID", [mk("a")], [mk("a", version=2)])
    with pytest.raises(StatementVersionSchemaError, match="duplicate row_id"):
        load_verified_release(source)


def test_invalid_dataset_error_does_not_depend_on_the_row_order() -> None:
    """MINOR 1: the same invalid set yields the same error for every input order."""
    import itertools

    bad = [mk("a"), mk("b"), mk("c", version=2), mk("c", version=3, value=1)]
    # duplicate key (a, b), duplicate row_id (c)
    messages = set()
    for perm in itertools.permutations(bad):
        with pytest.raises(StatementVersionSchemaError) as info:
            validate_dataset(perm)
        messages.add(str(info.value))
    assert len(messages) == 1
    (message,) = messages
    assert "duplicate key" in message
    assert "duplicate row_id" in message
    assert "'a', 'b'" in message  # row ids named in sorted order
    # the same through a Parquet file whose rows are stored in each order
    file_messages = set()
    for idx, perm in enumerate(itertools.permutations([[bad[0]], [bad[1]], [bad[2]], [bad[3]]])):
        src = _release_with_raw_rows(f"NEG_ORDER_{idx}", *perm)
        with pytest.raises(StatementVersionSchemaError) as info:
            load_verified_release(src)
        file_messages.add(str(info.value))
    assert len(file_messages) == 1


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
           available=utc(2024, 2, 22, 21))  # fmt: skip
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
    assert plain(early) == plain(one([v1]))  # identical to the prefix
    late = one([v1, v2, v3], when=utc(2024, 9, 30, 20))
    _assert_rejected(late, RejectionCode.AMBIGUOUS_VERSION_ORDER, (2, 3))
    # the same with a contradiction instead of a tie
    v2c = mk("b", version=2, value=80, published=utc(2024, 1, 5), available=utc(2024, 8, 30, 20))
    assert plain(one([v1, v2c])) == plain(one([v1]))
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
        PIT.source(rows),
        JUNE_28,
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


_BASE_ROWS = [mk("a", version=1), mk("b", version=2, value=80, published=utc(2024, 8, 15, 14))]


def _published(version: str, rows: list[StatementVersion] | None = None) -> ReleaseSource:
    return PIT.source(_BASE_ROWS if rows is None else rows, version=version)


def _overwrite(source: ReleaseSource, rows: list[StatementVersion]) -> None:
    """Replace the bytes behind a published release (what an immutable release must detect)."""
    (target,) = sorted(PIT.release_dir(source).glob("*.parquet"))
    target.chmod(0o644)
    write_statement_version_parquet(rows, target)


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
def test_changed_content_under_the_same_release_id_rejects_every_query(
    mutate: Any, request: pytest.FixtureRequest
) -> None:
    name = "NEG_P11_" + request.node.callspec.id.upper()
    source = _published(name)
    queries = [Query("E", CONCEPT), Query("F", CONCEPT)]
    _overwrite(source, mutate(_BASE_ROWS))
    results = as_of_join(source, JUNE_28, queries=queries, panel=Panel.PIT, period_rule=RULE_2023)
    assert len(results) == 2
    for res in results:
        assert res.status is JoinStatus.REJECTED
        assert res.error_code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH
        assert res.snapshot_id == source.release_id
        assert name in (res.message or "")
        assert res.value is None
        assert res.step2 is None
        with pytest.raises(JoinRejectedError, match="SNAPSHOT_CONTENT_MISMATCH"):
            res.raise_if_rejected()


def test_unchanged_content_passes_even_when_input_order_differs() -> None:
    """A release is content-addressed in the tests: any row order yields the same bytes."""
    forward = PIT.source(_BASE_ROWS)
    backward = PIT.source(list(reversed(_BASE_ROWS)))
    assert forward.release_id == backward.release_id
    res = as_of_join_one(
        backward, JUNE_28, entity="E", concept=CONCEPT, panel=Panel.PIT, period_rule=RULE_2023
    )
    assert res.status is JoinStatus.SELECTED
    assert res.snapshot_id == forward.release_id
    assert res.snapshot_digest == load_verified_release(forward).content_digest


def test_a_published_release_cannot_be_republished_with_other_content() -> None:
    source = _published("NEG_REBIND")
    before = load_verified_release(source)
    other = PIT.root / "NEG_REBIND_other.parquet"
    write_statement_version_parquet([mk("c", version=3)], other)
    with pytest.raises(ReleaseVersionExistsError):
        PIT.publish_files([other], "NEG_REBIND")  # WP1: a correction needs a new version
    after = load_verified_release(source)
    assert after.content_digest == before.content_digest
    assert after.rows == before.rows


def test_unknown_release_ids() -> None:
    ghost = ReleaseSource(PIT.registry, "statement_version@OTHER_NEVER", PIT.normalized_root)
    with pytest.raises(UnknownSnapshotError):
        load_verified_release(ghost)
    with pytest.raises(UnknownSnapshotError):
        as_of_join(
            ghost, JUNE_28, queries=[Query("E", CONCEPT)], panel=Panel.PIT, period_rule=RULE_2023
        )


@pytest.mark.parametrize("bad_id", ["", "   ", None, 5, "no_at_sign", "@v", "t@", "a@b@c"])
def test_blank_or_malformed_release_ids_are_rejected(bad_id: Any) -> None:
    with pytest.raises(ValueError, match="release_id"):
        ReleaseSource(PIT.registry, bad_id, PIT.normalized_root)


def test_unreadable_or_foreign_parquet_is_a_schema_error_not_a_decision() -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    # Bytes that are Parquet but not a statement_version table (a column is missing).
    path = PIT.root / "NEG_FOREIGN.parquet"
    pq.write_table(pa.table({"x": [1]}), path)
    with pytest.raises(StatementVersionSchemaError, match="columns missing"):
        load_verified_release(PIT.publish_files([path], "NEG_FOREIGN"))
    # A float value column is rejected, never converted.
    good = statement_versions_to_table([mk("a")])
    floaty = good.set_column(
        good.schema.get_field_index("value"), "value", pa.array([100.0], type=pa.float64())
    )
    path2 = PIT.root / "NEG_FLOAT.parquet"
    pq.write_table(floaty, path2)
    with pytest.raises(StatementVersionSchemaError, match="binary floating point"):
        load_verified_release(PIT.publish_files([path2], "NEG_FLOAT"))
    # Registered bytes that are not Parquet at all: WP1 refuses to publish them, and a release
    # whose registered file was swapped for garbage is a content mismatch (hash differs).
    source = _published("NEG_GARBAGE")
    (target,) = sorted(PIT.release_dir(source).glob("*.parquet"))
    target.chmod(0o644)
    target.write_bytes(b"not parquet")
    res = as_of_join_one(
        source, JUNE_28, entity="E", concept=CONCEPT, panel=Panel.PIT, period_rule=RULE_2023
    )
    assert res.error_code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH


def test_one_invalid_row_names_every_invalid_row_in_sorted_order() -> None:
    """Row-level failures found while loading are reported together, order independent."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    good = statement_versions_to_table([mk("zz"), mk("aa", version=2)])
    bad_vintage = good.set_column(
        good.schema.get_field_index("vintage_status"),
        "vintage_status",
        pa.array(["original", "bogus"]),
    )
    bad_precision = bad_vintage.set_column(
        bad_vintage.schema.get_field_index("published_at_precision"),
        "published_at_precision",
        pa.array(["nope", "instant"]),
    )
    messages = set()
    for idx, table in enumerate((bad_precision, bad_precision.take([1, 0]))):
        path = PIT.root / f"NEG_BADROWS_{idx}.parquet"
        pq.write_table(table, path)
        with pytest.raises(StatementVersionSchemaError) as info:
            load_verified_release(PIT.publish_files([path], f"NEG_BADROWS_{idx}"))
        messages.add(str(info.value))
    assert len(messages) == 1
    (message,) = messages
    assert message.startswith("2 invalid row(s)")
    assert message.index("'aa'") < message.index("'zz'")


def test_decoder_rejects_each_malformed_cell() -> None:
    """Every cell-level decode failure is a schema error naming the row (never a crash)."""
    import pyarrow as pa

    good = statement_versions_to_table([mk("a")])

    def replaced(name: str, array: Any) -> Any:
        return good.set_column(good.schema.get_field_index(name), name, array)

    cases = {
        "value_text": replaced("value", pa.array(["1,0"])),
        "reason": replaced("form_missing_reason", pa.array(["bogus"])),
        "reason_with_value": replaced("form_missing_reason", pa.array(["unknown"])),
        "naive_ts": replaced("event_time", pa.array([datetime(2024, 1, 1)], pa.timestamp("us"))),
        "date_as_ts": replaced(
            "period_start", pa.array([datetime(2023, 1, 1)], pa.timestamp("us"))
        ),
        "text_ts": replaced("event_time", pa.array(["2024-01-01T00:00:00Z"])),
        "int_reason": replaced("form_missing_reason", pa.array([3])),
        "int_value": replaced("value", pa.array([3])),
    }
    from aiquant.pit import rows_from_table

    for name, table in cases.items():
        with pytest.raises(StatementVersionSchemaError, match=r"invalid row\(s\)"):
            rows_from_table(table)
        assert name


def test_bytes_that_are_not_parquet_are_a_schema_error() -> None:
    from aiquant.pit import read_statement_version_parquet_bytes

    with pytest.raises(StatementVersionSchemaError, match="unreadable"):
        read_statement_version_parquet_bytes(b"not parquet at all")


def test_decoder_accepts_decimal_columns_and_derives_the_period() -> None:
    import pyarrow as pa

    from aiquant.pit import rows_from_table

    table = statement_versions_to_table([mk("a", value=123)])
    table = table.set_column(
        table.schema.get_field_index("value"),
        "value",
        pa.array([Decimal("123")], pa.decimal128(10, 0)),
    ).drop_columns(["period"])
    (row,) = rows_from_table(table)
    assert row.value == Decimal(123)
    assert row.period == "FY:2023-12-31"


def test_every_field_is_part_of_the_release_content() -> None:
    base_release = load_verified_release(PIT.source([mk("a")]))
    for name in sorted(_DIGEST_VARIANTS):
        variant = _DIGEST_VARIANTS[name](mk("a"))
        changed = load_verified_release(PIT.source([variant]))
        assert changed.content_digest != base_release.content_digest, name
        assert changed.rows == (variant,), name  # and the round trip is exact


def test_missing_reason_is_part_of_the_release_content() -> None:
    a = mk("a", vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE)
    b = dataclasses.replace(a, form_missing_reason=MissingReason.OUTAGE)
    c = dataclasses.replace(a, accession_missing_reason=MissingReason.OUTAGE)
    digests = {load_verified_release(PIT.source([r])).content_digest for r in (a, b, c)}
    assert len(digests) == 3


def test_decimal_values_with_more_than_17_significant_digits_survive_the_release_exactly() -> None:
    """MINOR 3: no float round trip anywhere between the record, Parquet and the join result."""
    exact = Decimal("12345678901234567890.123456789012345678")
    assert len(exact.as_tuple().digits) > 17
    assert Decimal(float(exact)) != exact  # a float round trip would lose digits
    rows = [mk("a", version=1, value="1234567890123456789"), mk("b", version=2, value=str(exact))]
    rows[1] = dataclasses.replace(
        rows[1], published_at=utc(2024, 3, 1, 15), available_at=None or utc(2024, 3, 4, 21)
    )
    res = one(rows)
    assert res.value == exact
    assert str(res.value) == str(exact)
    assert res.units == "USD"
    # the loaded row is identical to the one written
    assert load_verified_release(PIT.source(rows)).rows == tuple(sorted(rows, key=lambda r: r.key))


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
    "published_at": lambda r: dataclasses.replace(
        r, published_at=r.published_at - timedelta(hours=1)
    ),
    "precision": lambda r: dataclasses.replace(r, published_at_precision=PublishedAtPrecision.DATE),
    "available_at": lambda r: dataclasses.replace(r, available_at=r.available_at + timedelta(1)),
    "ingested_at": lambda r: dataclasses.replace(r, ingested_at=r.ingested_at + timedelta(1)),
    "version": lambda r: dataclasses.replace(r, version=2),
    "fiscal_start": lambda r: dataclasses.replace(
        r, fiscal_period=FiscalPeriod("FY", date(2023, 1, 2), date(2023, 12, 31))
    ),
}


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
    ghost = ReleaseSource(PIT.registry, "statement_version@NEVER_PUBLISHED", PIT.normalized_root)
    results = june_formation_join(
        ghost,  # not registered: reading it would raise UnknownSnapshotError
        when,
        offset=offset,
        queries=[Query("E", CONCEPT), Query("F", "Assets")],
        panel=Panel.PIT,
    )
    assert [(r.entity, r.concept) for r in results] == [("E", CONCEPT), ("F", "Assets")]
    for res in results:
        assert res.status is JoinStatus.REJECTED
        assert res.error_code is code
        assert res.period_rule is None
        assert res.snapshot_id == ghost.release_id
        assert res.value is None
        assert res.step2 is None
        assert res.message
        with pytest.raises(JoinRejectedError) as info:
            res.raise_if_rejected()
        assert info.value.code is code


def test_june_formation_join_requires_a_utc_decision() -> None:
    source = PIT.source([mk("a")])
    for bad in (
        datetime(2024, 6, 28, 16),
        datetime(2024, 6, 28, 16, tzinfo=timezone(timedelta(hours=2))),
    ):
        with pytest.raises(ValueError, match="UTC"):
            june_formation_join(
                source, bad, offset=1, queries=[Query("E", CONCEPT)], panel=Panel.PIT
            )
    with pytest.raises(TypeError):
        june_formation_join(
            source,
            "2024-06-28",  # type: ignore[arg-type]
            offset=1,
            queries=[Query("E", CONCEPT)],
            panel=Panel.PIT,
        )


def test_june_formation_join_still_checks_release_content() -> None:
    source = _published("NEG_JUNE_TAMPER")
    _overwrite(source, [dataclasses.replace(_BASE_ROWS[0], value=Decimal(1)), _BASE_ROWS[1]])
    (res,) = june_formation_join(
        source, JUNE_28, offset=1, queries=[Query("E", CONCEPT)], panel=Panel.PIT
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
            PIT.source(rows),
            JUNE_28,
            queries=[("E", CONCEPT)],  # type: ignore[list-item]
            panel=Panel.PIT,
            period_rule=RULE_2023,
        )


def test_empty_query_list_returns_no_records() -> None:
    source = PIT.source([mk("a")])
    assert as_of_join(source, JUNE_28, queries=[], panel=Panel.PIT, period_rule=RULE_2023) == ()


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
        "snapshot_id": "statement_version@S",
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
        units="USD",
        published_at_precision=PublishedAtPrecision.INSTANT,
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
