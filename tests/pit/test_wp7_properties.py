"""WP7 hypothesis properties (derandomized): the future never changes a decision ([G p.6, 27]).

Rows are random but always schema-valid; ties, contradictory ordinals, unverified vintages,
off-calendar year ends and non-annual periods all occur. For a random decision ``d``:

* adding, removing or editing rows whose ``published_at`` is after ``d`` never changes the
  layer-1 result at ``d`` (invariant 1; prefix-vs-full equality);
* ``ingested_at`` never matters;
* a selected value always comes from a visible, correctly-vintaged row ending in the required
  year, and a missing or rejected result never carries a value.
"""

from __future__ import annotations

import dataclasses
from calendar import monthrange
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aiquant.pit import (
    FiscalPeriod,
    JoinStatus,
    Panel,
    PeriodRule,
    PublishedAtPrecision,
    Query,
    StatementVersion,
    VintageStatus,
    as_of_join,
    event_time_from_period_end,
    period_key,
)
from aiquant.storage.reasons import MissingReason

ENTITIES = ("E1", "E2")
CONCEPTS = ("Assets",)
YEARS = (2022, 2023)
EPOCH = datetime(2022, 1, 1, tzinfo=UTC)
QUERIES = [Query(e, c) for e in ENTITIES for c in CONCEPTS]
PROFILE = settings(
    derandomize=True,
    max_examples=500,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)


@st.composite
def _row(
    draw: st.DrawFn, entity: str, concept: str, year: int, version: int, idx: int
) -> StatementVersion:
    month = draw(st.sampled_from((1, 6, 12)))
    end = date(year, month, monthrange(year, month)[1])
    fp_type = draw(st.sampled_from(("FY", "FY", "FY", "Q4")))
    fiscal = FiscalPeriod(fp_type, date(end.year - 1, end.month, 1), end)
    event = event_time_from_period_end(end)
    # Coarse 6-hour grid so identical instants and same-day ties occur often.
    published = event + timedelta(hours=6 * draw(st.integers(0, 80)))
    available = published + timedelta(hours=6 * draw(st.integers(0, 60)))
    vintage = draw(
        st.sampled_from(
            (
                VintageStatus.ORIGINAL,
                VintageStatus.ORIGINAL,
                VintageStatus.AMENDMENT,
                VintageStatus.RESTATED_UNKNOWN_VINTAGE,
            )
        )
    )
    unverified = not vintage.is_verified
    return StatementVersion(
        row_id=f"r{idx}",
        entity=entity,
        concept=concept,
        period=period_key(fiscal),
        version=version,
        value=Decimal(draw(st.integers(-1000, 1000))),
        units="USD",
        form=None if unverified else "10-K",
        accession=None if unverified else f"acc-{idx}",
        fiscal_period=fiscal,
        vintage_status=vintage,
        event_time=event,
        published_at=published,
        published_at_precision=draw(
            st.sampled_from((PublishedAtPrecision.INSTANT, PublishedAtPrecision.DATE))
        ),
        available_at=available,
        ingested_at=EPOCH + timedelta(hours=6 * draw(st.integers(0, 10_000))),
        form_missing_reason=MissingReason.UNKNOWN if unverified else None,
        accession_missing_reason=MissingReason.UNKNOWN if unverified else None,
    )


@st.composite
def _dataset(draw: st.DrawFn) -> list[tuple[StatementVersion, bool]]:
    """Unique-key rows, each flagged True if it belongs to the 'base' part of the dataset."""
    keys = draw(
        st.lists(
            st.tuples(
                st.sampled_from(ENTITIES),
                st.sampled_from(CONCEPTS),
                st.sampled_from(YEARS),
                st.integers(1, 4),
            ),
            unique=True,
            max_size=14,
        )
    )
    out = []
    for idx, (entity, concept, year, version) in enumerate(keys):
        row = draw(_row(entity, concept, year, version, idx))
        out.append((row, draw(st.booleans())))
    return out


_free_decisions = st.integers(0, 3 * 365 * 4).map(lambda q: EPOCH + timedelta(hours=6 * q))


@st.composite
def _data_and_decision(
    draw: st.DrawFn,
) -> tuple[list[tuple[StatementVersion, bool]], datetime]:
    """A dataset and a decision instant, usually placed right around some row's clocks."""
    data = draw(_dataset())
    if data and draw(st.integers(0, 9)) < 8:
        anchor_row = draw(st.sampled_from([r for r, _ in data]))
        anchor = draw(st.sampled_from((anchor_row.published_at, anchor_row.available_at)))
        delta = timedelta(hours=draw(st.sampled_from((-6, -1, 0, 0, 1, 6, 24, 24 * 30))))
        return data, anchor + delta
    return data, draw(_free_decisions)


_rules = st.builds(
    PeriodRule,
    calendar_year=st.sampled_from((2022, 2023, 2023, 2023)),
    max_age_months=st.sampled_from((None, 3, 18)),
)
_panels = st.sampled_from(list(Panel))


def _join(
    rows: list[StatementVersion], when: datetime, panel: Panel, rule: PeriodRule
) -> list[Any]:
    return list(as_of_join(rows, when, "SNAP", queries=QUERIES, panel=panel, period_rule=rule))


def _touched(row: StatementVersion, when: datetime) -> StatementVersion:
    """Edit every non-key field of a row that is entirely in the future of ``when``."""
    return dataclasses.replace(
        row,
        value=row.value + 1000,
        ingested_at=row.ingested_at + timedelta(days=3),
        published_at=row.published_at + timedelta(days=1),
        available_at=row.available_at + timedelta(days=1),
        published_at_precision=PublishedAtPrecision.INSTANT,
    )


@PROFILE
@given(case=_data_and_decision(), panel=_panels, rule=_rules)
def test_rows_published_after_d_never_change_the_result_at_d(
    case: tuple[list[tuple[StatementVersion, bool]], datetime], panel: Panel, rule: PeriodRule
) -> None:
    data, when = case
    all_rows = [r for r, _ in data]
    base = [r for r, in_base in data if in_base]
    future_extra = [r for r, in_base in data if not in_base and r.published_at > when]
    full = _join(all_rows, when, panel, rule)
    # Prefix: every row published after d removed (the PIT claim of [G p.27]).
    prefix = _join([r for r in all_rows if not r.published_at > when], when, panel, rule)
    assert full == prefix
    # Adding future rows to the base part changes nothing at d.
    base_result = _join(base, when, panel, rule)
    assert _join(base + future_extra, when, panel, rule) == base_result
    # Editing future rows (value, ingested_at, later clocks) changes nothing.
    edited = [_touched(r, when) if r.published_at > when else r for r in all_rows]
    assert _join(edited, when, panel, rule) == full


@PROFILE
@given(case=_data_and_decision(), panel=_panels, rule=_rules)
def test_ingested_at_never_matters(
    case: tuple[list[tuple[StatementVersion, bool]], datetime], panel: Panel, rule: PeriodRule
) -> None:
    data, when = case
    rows = [r for r, _ in data]
    shifted = [dataclasses.replace(r, ingested_at=when + timedelta(days=9999)) for r in rows]
    assert _join(rows, when, panel, rule) == _join(shifted, when, panel, rule)


@PROFILE
@given(case=_data_and_decision(), panel=_panels, rule=_rules)
def test_results_are_sound_and_order_independent(
    case: tuple[list[tuple[StatementVersion, bool]], datetime], panel: Panel, rule: PeriodRule
) -> None:
    data, when = case
    rows = [r for r, _ in data]
    results = _join(rows, when, panel, rule)
    assert results == _join(list(reversed(rows)), when, panel, rule)
    by_id = {r.row_id: r for r in rows}
    for res in results:
        assert res.snapshot_id == "SNAP"
        assert res.step1_row_ids <= {r.row_id for r in rows if r.available_at <= when}
        if panel is Panel.PIT:
            assert all(by_id[i].vintage_status.is_verified for i in res.step1_row_ids)
        if res.status is JoinStatus.SELECTED:
            row = by_id[res.row_id]  # type: ignore[index]
            assert row.available_at <= when
            assert (row.entity, row.concept) == (res.entity, res.concept)
            assert row.fiscal_period.is_annual
            assert row.fiscal_period.period_end.year == rule.calendar_year
            assert res.value == row.value
            assert res.version == row.version
            if panel is Panel.PIT:
                assert row.vintage_status.is_verified
                assert res.exclude_from_pit_claim is None
            else:
                assert res.exclude_from_pit_claim is (not row.vintage_status.is_verified)
        else:
            assert res.value is None
            assert res.row_id is None
            if res.status is JoinStatus.MISSING:
                assert res.reason_code is MissingReason.UNKNOWN
