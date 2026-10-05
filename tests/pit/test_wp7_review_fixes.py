# ruff: noqa: PT018  (compound asserts narrow Optional values for the checks that follow)
"""WP7 review fixes: D34/D50 availability floor, D36 reconstruction label, MINORs 1 to 6.

* M1 / D34 + D50: every non-reconstructed row satisfies ``available_at >=`` the D9 availability
  of the New York day of its filing date (date precision) or acceptance instant (instant
  precision, H19 resolved by D50). Expected instants below are derived by hand from the NYSE
  calendar (2024 holidays and the DST dates of ``specs/wp7_conventions.md`` W09), not computed by
  the code under test.
* M3 / D36: reconstructed availability is labelled on the result and is never verified evidence.
* MINOR 2, 4, 6 (single consumption of iterables, units on the result, 1 microsecond boundary).
  MINOR 1 and 3 and 5 live in ``test_wp7_negative.py`` / ``test_wp7_properties.py``.
"""

from __future__ import annotations

import dataclasses
import itertools
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from aiquant.pit import (
    AVAILABILITY_FLOOR_RULE,
    AvailabilityRuleError,
    FiscalPeriod,
    JoinStatus,
    MissingDetail,
    Panel,
    PeriodRule,
    PublishedAtPrecision,
    Query,
    RejectionCode,
    StatementVersion,
    StatementVersionSchemaError,
    VintageStatus,
    as_of_join,
    as_of_join_one,
    derive_clocks_reconstructed,
    event_time_from_period_end,
    filing_date_availability,
    june_formation_join,
    load_verified_release,
    period_key,
    statement_versions_to_table,
    validate_dataset,
)
from aiquant.pit.hindsight import hindsight_audit
from aiquant.storage.reasons import MissingReason

PIT: Any = None  # the session PitStore, bound per module by tests/pit/conftest.py
EQ = "Equity"
RULE_2023 = PeriodRule(calendar_year=2023, max_age_months=None)
JUNE_28 = datetime(2024, 6, 28, 20, tzinfo=UTC)
US_UNITS = "USD"


def utc(y: int, m: int, d: int, h: int = 0, mi: int = 0, s: int = 0, us: int = 0) -> datetime:
    return datetime(y, m, d, h, mi, s, us, tzinfo=UTC)


def row(
    row_id: str = "r",
    *,
    entity: str = "E",
    version: int = 1,
    value: Any = 100,
    units: str = US_UNITS,
    year: int = 2023,
    published: datetime,
    precision: PublishedAtPrecision = PublishedAtPrecision.INSTANT,
    available: datetime | None = None,
    vintage: VintageStatus = VintageStatus.ORIGINAL,
) -> StatementVersion:
    end = date(year, 12, 31)
    fiscal = FiscalPeriod("FY", date(year, 1, 1), end)
    unverified = not vintage.is_verified
    return StatementVersion(
        row_id=row_id,
        entity=entity,
        concept=EQ,
        period=period_key(fiscal),
        version=version,
        value=value if isinstance(value, Decimal) else Decimal(str(value)),
        units=units,
        form=None if unverified else "10-K",
        accession=None if unverified else f"acc-{row_id}",
        fiscal_period=fiscal,
        vintage_status=vintage,
        event_time=event_time_from_period_end(end),
        published_at=published,
        published_at_precision=precision,
        available_at=available if available is not None else utc(2030, 1, 1),
        ingested_at=utc(2026, 10, 4, 9),
        form_missing_reason=MissingReason.UNKNOWN if unverified else None,
        accession_missing_reason=MissingReason.UNKNOWN if unverified else None,
    )


def join_one(rows: list[StatementVersion], when: datetime = JUNE_28, **kw: Any) -> Any:
    kw.setdefault("panel", Panel.PIT)
    kw.setdefault("period_rule", RULE_2023)
    return as_of_join_one(PIT.source(rows), when, entity="E", concept=EQ, **kw)


# =============================================================================================
# M1 / D34 + D50: the record-level availability floor
# =============================================================================================

# (accepted or filed instant UTC, expected floor UTC, why). Floors are the close of the first NYSE
# session strictly after the New York calendar day of the instant (D9): 16:00 ET, which is 21:00Z
# in EST and 20:00Z in EDT (DST 2024: 10 March to 3 November).
FLOOR_CASES = [
    # Thursday 23:59:59 NY (EST) vs Friday 00:00:00 NY, the week DST starts (Sunday 10 March):
    # the floor moves from Friday's EST close to Monday's EDT close.
    (utc(2024, 3, 8, 4, 59, 59), utc(2024, 3, 8, 21), "Thu 23:59:59 EST -> Fri close (EST)"),
    (utc(2024, 3, 8, 5, 0, 0), utc(2024, 3, 11, 20), "Fri 00:00:00 EST -> Mon close (EDT)"),
    # Sunday 23:59:59 NY (EDT) vs Monday 00:00:00 NY: the UTC date is 11 March for both.
    (utc(2024, 3, 11, 3, 59, 59), utc(2024, 3, 11, 20), "Sun 23:59:59 EDT -> Mon close"),
    (utc(2024, 3, 11, 4, 0, 0), utc(2024, 3, 12, 20), "Mon 00:00:00 EDT -> Tue close"),
    # DST ends Sunday 3 November: Monday 4 and Tuesday 5 November are EST (21:00Z close).
    (utc(2024, 11, 5, 4, 59, 59), utc(2024, 11, 5, 21), "Mon 23:59:59 EST -> Tue close (EST)"),
    (utc(2024, 11, 5, 5, 0, 0), utc(2024, 11, 6, 21), "Tue 00:00:00 EST -> Wed close (EST)"),
    # Friday before a holiday Monday (Memorial Day, Monday 27 May 2024): next session is Tuesday.
    (utc(2024, 5, 24, 14, 0, 0), utc(2024, 5, 28, 20), "Fri 10:00 EDT -> Tue 28 May close"),
    (utc(2024, 5, 25, 3, 59, 59), utc(2024, 5, 28, 20), "Fri 23:59:59 EDT -> Tue 28 May close"),
    # Friday 12 January 2024 before Martin Luther King Day (Monday 15 January): Tuesday 16.
    (utc(2024, 1, 12, 21, 30, 0), utc(2024, 1, 16, 21), "Fri 16:30 EST -> Tue 16 Jan close"),
    # Early close (Wednesday 3 July 2024, 13:00 EDT = 17:00Z) is the floor for a 2 July filing.
    (utc(2024, 7, 2, 12, 0, 0), utc(2024, 7, 3, 17), "Tue 8:00 EDT -> Wed early close"),
]


@pytest.mark.parametrize("precision", [PublishedAtPrecision.INSTANT, PublishedAtPrecision.DATE])
@pytest.mark.parametrize(
    ("published", "floor", "why"), FLOOR_CASES, ids=[c[2] for c in FLOOR_CASES]
)
def test_available_at_must_not_precede_the_d9_floor_of_the_new_york_day(
    published: datetime, floor: datetime, why: str, precision: PublishedAtPrecision
) -> None:
    ok = row(published=published, available=floor, precision=precision)  # equality is allowed
    assert ok.available_at == floor, why
    assert row(published=published, available=floor + timedelta(days=1), precision=precision)
    with pytest.raises(AvailabilityRuleError) as info:
        row(published=published, available=floor - timedelta(microseconds=1), precision=precision)
    err = info.value
    assert isinstance(err, StatementVersionSchemaError)  # typed, and still a schema error
    assert err.earliest_available_at == floor, why
    assert err.available_at == floor - timedelta(microseconds=1)
    assert err.row_id == "r"
    assert err.reason in str(err)
    assert "D9" in err.reason and floor.isoformat() in err.reason
    assert err.filing_date.isoformat() in err.reason
    assert precision.value in err.reason


def test_the_floor_is_the_production_d9_helper_for_every_case() -> None:
    """Cross-check of the hand-derived table against ``filing_date_availability``."""
    for published, floor, why in FLOOR_CASES:
        local = published.astimezone(ZoneInfo("America/New_York")).date()
        assert filing_date_availability(local) == floor, why


def test_acceptance_at_the_new_york_midnight_moves_the_floor_by_one_session() -> None:
    before = row(published=utc(2024, 3, 8, 4, 59, 59), available=utc(2024, 3, 8, 21))
    after = row("r2", published=utc(2024, 3, 8, 5, 0, 0), available=utc(2024, 3, 11, 20))
    assert after.available_at - before.available_at == timedelta(days=2, hours=23)
    # the same available_at is fine for the Thursday acceptance, and too early for Friday's
    row("r3", published=utc(2024, 3, 8, 4, 59, 59), available=utc(2024, 3, 11, 20))
    with pytest.raises(AvailabilityRuleError):
        row("r4", published=utc(2024, 3, 8, 5, 0, 0), available=utc(2024, 3, 8, 21))


def test_the_rule_is_a_named_constant_and_not_a_delay_parameter() -> None:
    assert "D50" in AVAILABILITY_FLOOR_RULE and "D9" in AVAILABILITY_FLOOR_RULE
    import inspect

    from aiquant.pit import model

    assert "delay" not in inspect.signature(model.StatementVersion).parameters


def test_reconstructed_rows_are_exempt_from_the_floor() -> None:
    clocks = derive_clocks_reconstructed(date(2024, 6, 30))
    ok = row(
        published=clocks.published_at,
        available=clocks.available_at,
        precision=PublishedAtPrecision.RECONSTRUCTED,
    )
    assert ok.available_at == ok.published_at


def test_a_filing_date_outside_the_calendar_cannot_be_checked_and_is_rejected() -> None:
    with pytest.raises(AvailabilityRuleError) as info:
        row(published=utc(2031, 1, 6, 15), available=utc(2031, 1, 7, 21))
    assert info.value.earliest_available_at is None
    assert "cannot be derived" in info.value.reason


def test_an_invalid_release_row_fails_the_load_with_the_typed_error_sorted_by_row() -> None:
    good = [row("z", published=utc(2024, 2, 20, 15), available=utc(2024, 2, 21, 21))]
    table = statement_versions_to_table(good)
    table = pa.concat_tables(
        [table, statement_versions_to_table([dataclasses.replace(good[0], row_id="a", version=2)])]
    )
    early = pa.array([utc(2024, 2, 20, 16), utc(2024, 2, 20, 16)], pa.timestamp("us", tz="UTC"))
    bad = table.set_column(table.schema.get_field_index("available_at"), "available_at", early)
    path = PIT.root / "REVIEW_BAD_FLOOR.parquet"
    pq.write_table(bad, path)
    source = PIT.publish_files([path], "REVIEW_BAD_FLOOR")
    with pytest.raises(StatementVersionSchemaError) as info:
        load_verified_release(source)
    text = str(info.value)
    assert text.startswith("2 invalid row(s)")
    assert text.index("'a'") < text.index("'z'")
    assert "D9" in text


# =============================================================================================
# M3 / D36: reconstruction label
# =============================================================================================


def _lagged(
    row_id: str = "f", *, vintage: VintageStatus = VintageStatus.ORIGINAL, **kw: Any
) -> Any:
    clocks = derive_clocks_reconstructed(date(2024, 2, 20))  # disclosed conservative lag date
    return row(
        row_id,
        published=clocks.published_at,
        available=clocks.available_at,
        precision=PublishedAtPrecision.RECONSTRUCTED,
        vintage=vintage,
        **kw,
    )


def test_a_result_built_on_a_reconstructed_availability_is_a_reconstruction() -> None:
    res = join_one([_lagged()])
    assert res.status is JoinStatus.SELECTED
    assert res.published_at_precision is PublishedAtPrecision.RECONSTRUCTED
    assert res.is_reconstruction is True
    assert res.is_verified_pit_evidence is False  # never counts as verified PIT evidence
    # the exploratory panel is never PIT evidence either
    explor = join_one([_lagged()], panel=Panel.EXPLORATORY)
    assert explor.is_reconstruction is True and explor.is_verified_pit_evidence is False


def test_a_genuine_result_is_verified_pit_evidence_only_on_the_pit_panel() -> None:
    genuine = row(published=utc(2024, 2, 20, 15), available=utc(2024, 2, 21, 21))
    pit = join_one([genuine])
    assert pit.published_at_precision is PublishedAtPrecision.INSTANT
    assert pit.is_reconstruction is False
    assert pit.is_verified_pit_evidence is True
    assert join_one([genuine], panel=Panel.EXPLORATORY).is_verified_pit_evidence is False
    assert join_one([genuine], when=utc(2024, 1, 1)).is_verified_pit_evidence is False  # missing


def test_a_reconstruction_in_the_chosen_group_taints_the_result_even_if_not_selected() -> None:
    """The ordering of the group depends on the reconstructed published_at, so the result does."""
    lagged_v1 = _lagged("v1", value=1)
    later = row(
        "v2",
        version=2,
        value=2,
        published=utc(2024, 4, 1, 15),
        available=utc(2024, 4, 2, 21),
    )
    res = join_one([lagged_v1, later])
    assert res.row_id == "v2" and res.published_at_precision is PublishedAtPrecision.INSTANT
    assert res.is_reconstruction is True
    assert res.is_verified_pit_evidence is False


def test_a_reconstruction_of_another_period_does_not_taint_the_chosen_group() -> None:
    other_year = row(
        "o",
        year=2022,
        published=utc(2023, 2, 20, 15),
        available=utc(2023, 2, 21, 21),
        precision=PublishedAtPrecision.INSTANT,
    )
    lagged_2023 = _lagged("g")
    res = join_one([other_year, lagged_2023], period_rule=PeriodRule(2022, None))
    assert res.row_id == "o"
    assert res.is_reconstruction is False  # the 2023 reconstruction is not what was selected


def test_missing_and_rejected_results_carry_the_reconstruction_flag_too() -> None:
    stale = join_one([_lagged()], when=utc(2025, 12, 31, 21), period_rule=PeriodRule(2023, 3))
    assert stale.status is JoinStatus.MISSING and stale.detail is MissingDetail.STALE_OVER_MAX_AGE
    assert stale.is_reconstruction is True and stale.is_verified_pit_evidence is False
    assert stale.published_at_precision is None  # no selected row
    tie = join_one(
        [
            _lagged("a"),
            dataclasses.replace(_lagged("b"), version=2, accession="acc-b2"),
        ],
        when=utc(2024, 3, 1),
    )
    assert tie.status is JoinStatus.REJECTED
    assert tie.error_code is RejectionCode.AMBIGUOUS_VERSION_ORDER
    assert tie.is_reconstruction is True
    none_visible = join_one([_lagged()], when=utc(2024, 1, 1))
    assert none_visible.is_reconstruction is False  # nothing was visible: nothing was used


# =============================================================================================
# MINOR 4: units on the result
# =============================================================================================


def test_units_are_carried_on_selected_results() -> None:
    shares = row(units="shares", published=utc(2024, 2, 20, 15), available=utc(2024, 2, 21, 21))
    res = join_one([shares])
    assert res.units == "shares" and res.value == Decimal(100)
    assert join_one([shares], panel=Panel.EXPLORATORY).units == "shares"
    for missing in (join_one([], when=JUNE_28), join_one([shares], when=utc(2024, 1, 1))):
        assert missing.units is None and missing.value is None


# =============================================================================================
# MINOR 2: iterables are consumed exactly once
# =============================================================================================


class _OnePass:
    """An iterable that can be iterated once; a second pass raises."""

    def __init__(self, items: list[Any]) -> None:
        self._items = items
        self.passes = 0

    def __iter__(self) -> Iterator[Any]:
        self.passes += 1
        if self.passes > 1:
            raise AssertionError("iterable consumed twice")
        return iter(self._items)


def test_generators_are_consumed_once_by_the_join_entry_points() -> None:
    source = PIT.source([row(published=utc(2024, 2, 20, 15), available=utc(2024, 2, 21, 21))])
    queries = _OnePass([Query("E", EQ), Query("F", EQ)])
    results = as_of_join(source, JUNE_28, queries=queries, panel=Panel.PIT, period_rule=RULE_2023)
    assert [r.entity for r in results] == ["E", "F"]
    assert queries.passes == 1
    gen = (q for q in [Query("E", EQ), Query("F", EQ)])
    june = june_formation_join(source, JUNE_28, offset=1, queries=gen, panel=Panel.PIT)
    assert [r.entity for r in june] == ["E", "F"]
    # the undefined-rule branch consumes the generator once and still answers every query
    gen2 = (q for q in [Query("E", EQ), Query("F", EQ)])
    july = june_formation_join(
        source, utc(2024, 7, 31, 20), offset=1, queries=gen2, panel=Panel.PIT
    )
    assert [r.error_code for r in july] == [RejectionCode.NOT_A_JUNE_DECISION] * 2


def test_generators_are_consumed_once_by_the_dataset_helpers() -> None:
    rows = [
        row("a", published=utc(2024, 2, 20, 15), available=utc(2024, 2, 21, 21)),
        row("b", version=2, published=utc(2024, 3, 20, 15), available=utc(2024, 3, 21, 21)),
    ]
    assert validate_dataset(r for r in rows) == tuple(rows)
    assert statement_versions_to_table(_OnePass(rows)).num_rows == 2
    missing = join_one([], when=JUNE_28)
    passes = _OnePass(rows)
    audit = hindsight_audit(missing, passes)
    assert passes.passes == 1
    assert audit.reason_code is MissingReason.UNKNOWN  # the rows are not in the future of d
    assert audit.cause.value == "NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET"


def test_invalid_queries_are_reported_identically_in_any_order() -> None:
    """MINOR 1: the same invalid input yields the same error whatever the order."""
    source = PIT.source([row(published=utc(2024, 2, 20, 15), available=utc(2024, 2, 21, 21))])
    items: list[Any] = [Query("E", EQ), ("F", EQ), "G", 3]
    messages = set()
    for perm in itertools.permutations(items):
        with pytest.raises(TypeError) as info:
            as_of_join(source, JUNE_28, queries=perm, panel=Panel.PIT, period_rule=RULE_2023)
        messages.add(str(info.value))
    assert len(messages) == 1


# =============================================================================================
# MINOR 6: the 1 microsecond boundary on available_at == d
# =============================================================================================


def test_available_at_equal_to_d_is_included_one_microsecond_earlier_is_not() -> None:
    available = utc(2024, 2, 21, 21)  # the D9 floor of a 20 February acceptance
    r = row(
        published=utc(2024, 2, 20, 15, 30, 0, 123456),
        available=available,
        value=Decimal("100.000000000000000001"),
    )
    source = PIT.source([r])
    one_us = timedelta(microseconds=1)
    for panel in Panel:
        before = as_of_join_one(
            source, available - one_us, entity="E", concept=EQ, panel=panel, period_rule=RULE_2023
        )
        at = as_of_join_one(
            source, available, entity="E", concept=EQ, panel=panel, period_rule=RULE_2023
        )
        after = as_of_join_one(
            source, available + one_us, entity="E", concept=EQ, panel=panel, period_rule=RULE_2023
        )
        assert (
            before.status is JoinStatus.MISSING and before.detail is MissingDetail.NO_VISIBLE_ROWS
        )
        assert before.step1_row_ids == frozenset()
        assert at.status is JoinStatus.SELECTED and at.row_id == "r"
        assert after.status is JoinStatus.SELECTED and after.row_id == "r"
        assert at.value == after.value == Decimal("100.000000000000000001")
    # the microsecond survives the Parquet round trip exactly
    (loaded,) = load_verified_release(source).rows
    assert loaded.published_at == utc(2024, 2, 20, 15, 30, 0, 123456)
    assert loaded.available_at == available
