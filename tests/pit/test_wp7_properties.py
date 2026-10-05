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
    JoinResult,
    JoinStatus,
    Panel,
    PeriodRule,
    PublishedAtPrecision,
    Query,
    StatementVersion,
    VerifiedRelease,
    VintageStatus,
    as_of_join,
    event_time_from_period_end,
    filing_date_availability,
    local_date_new_york,
    period_key,
    validate_dataset,
)
from aiquant.pit.statement_versions import _join_verified
from aiquant.storage.reasons import MissingReason

PIT: Any = None  # the session PitStore, bound per module by tests/pit/conftest.py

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
    # D34/D50: never earlier than the D9 availability of the New York day of publication.
    floor = filing_date_availability(local_date_new_york(published))
    available = max(published + timedelta(hours=6 * draw(st.integers(0, 60))), floor)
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


def _plain(res: JoinResult) -> JoinResult:
    """Neutralise the release identity (datasets that differ are different releases)."""
    return dataclasses.replace(res, snapshot_id="-", snapshot_digest=None)


def _join(
    rows: list[StatementVersion], when: datetime, panel: Panel, rule: PeriodRule
) -> list[Any]:
    """The decision core on the validated rows: thousands of joins per property run.

    The same dataset through a real persistent release is covered by
    ``test_persistent_release_gives_the_same_decisions_as_the_core`` below."""
    release = VerifiedRelease("statement_version@core", "0" * 64, validate_dataset(rows))
    return [_plain(r) for r in _join_verified(release, when, tuple(QUERIES), panel, rule)]


def _join_persistent(
    rows: list[StatementVersion], when: datetime, panel: Panel, rule: PeriodRule
) -> list[Any]:
    results = as_of_join(PIT.source(rows), when, queries=QUERIES, panel=panel, period_rule=rule)
    return [_plain(r) for r in results]


def _touched(row: StatementVersion, when: datetime) -> StatementVersion:
    """Edit every non-key field of a row that is entirely in the future of ``when``."""
    published = row.published_at + timedelta(days=1)
    floor = filing_date_availability(local_date_new_york(published))
    return dataclasses.replace(
        row,
        value=row.value + 1000,
        ingested_at=row.ingested_at + timedelta(days=3),
        published_at=published,
        available_at=max(row.available_at + timedelta(days=1), floor),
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
        assert res.snapshot_id == "-"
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


@st.composite
def _inflight_case(
    draw: st.DrawFn,
) -> tuple[list[StatementVersion], datetime, StatementVersion, datetime]:
    """A dataset, a decision d, and a version published after d but before the run's ingest.

    "In flight": at the real time of the run (``run_ingest``) the version already existed
    (published after the decision instant, ingested by the run), yet a PIT replay of decision d
    must not see it. It is the next version of an existing group, so it competes for the
    "most recent version" slot, the most dangerous place for a leak.
    """
    data, when = draw(_data_and_decision())
    rows = [r for r, _ in data]
    if not rows:
        rows = [draw(_row("E1", "Assets", 2023, 1, 0))]
    template = draw(st.sampled_from(rows))
    top = max(
        r.version
        for r in rows
        if (r.entity, r.concept, r.period) == (template.entity, template.concept, template.period)
    )
    published = when + timedelta(hours=6 * draw(st.integers(1, 40)))
    run_ingest = published + timedelta(hours=6 * draw(st.integers(0, 40)))
    floor = filing_date_availability(local_date_new_york(published))
    available = max(
        published + timedelta(hours=6 * draw(st.integers(0, 20))), floor, template.event_time
    )
    vintage = draw(st.sampled_from(list(VintageStatus)))
    unverified = not vintage.is_verified
    inflight = dataclasses.replace(
        template,
        row_id="inflight",
        version=top + 1,
        value=Decimal(draw(st.integers(5000, 6000))),
        vintage_status=vintage,
        form=None if unverified else "10-K/A",
        accession=None if unverified else "acc-inflight",
        form_missing_reason=MissingReason.UNKNOWN if unverified else None,
        accession_missing_reason=MissingReason.UNKNOWN if unverified else None,
        published_at=published,
        published_at_precision=draw(
            st.sampled_from((PublishedAtPrecision.INSTANT, PublishedAtPrecision.DATE))
        ),
        available_at=available,
        ingested_at=run_ingest,
    )
    return rows, when, inflight, run_ingest


@PROFILE
@given(case=_inflight_case(), panel=_panels, rule=_rules)
def test_a_version_published_after_d_but_before_the_run_ingest_leaves_decisions_at_d_unchanged(
    case: tuple[list[StatementVersion], datetime, StatementVersion, datetime],
    panel: Panel,
    rule: PeriodRule,
) -> None:
    rows, when, inflight, run_ingest = case
    assert when < inflight.published_at <= run_ingest  # in flight: after d, known at the run
    assert inflight.available_at > when
    for decision in (when, when - timedelta(hours=6), when - timedelta(days=40)):
        assert _join([*rows, inflight], decision, panel, rule) == _join(rows, decision, panel, rule)


def test_the_in_flight_property_is_not_vacuous() -> None:
    """Exhibit a concrete case where the in-flight version changes a LATER decision."""
    template = _fixed_row("a", 1, 100, published=datetime(2024, 2, 20, 15, tzinfo=UTC))
    inflight = dataclasses.replace(
        _fixed_row("b", 2, 80, published=datetime(2024, 7, 1, 15, tzinfo=UTC)),
        ingested_at=datetime(2024, 7, 5, tzinfo=UTC),
    )
    rule = PeriodRule(2023, None)
    d = datetime(2024, 6, 28, 20, tzinfo=UTC)
    assert _join([template, inflight], d, Panel.PIT, rule) == _join([template], d, Panel.PIT, rule)
    after = inflight.available_at
    assert _join([template, inflight], after, Panel.PIT, rule) != _join(
        [template], after, Panel.PIT, rule
    )


def _fixed_row(row_id: str, version: int, value: int, *, published: datetime) -> StatementVersion:
    end = date(2023, 12, 31)
    fiscal = FiscalPeriod("FY", date(2023, 1, 1), end)
    return StatementVersion(
        row_id=row_id,
        entity="E1",
        concept="Assets",
        period=period_key(fiscal),
        version=version,
        value=Decimal(value),
        units="USD",
        form="10-K",
        accession=f"acc-{row_id}",
        fiscal_period=fiscal,
        vintage_status=VintageStatus.ORIGINAL,
        event_time=event_time_from_period_end(end),
        published_at=published,
        published_at_precision=PublishedAtPrecision.INSTANT,
        available_at=filing_date_availability(local_date_new_york(published)),
        ingested_at=published,
    )


@settings(
    derandomize=True,
    max_examples=15,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(case=_data_and_decision(), panel=_panels, rule=_rules)
def test_persistent_release_gives_the_same_decisions_as_the_core(
    case: tuple[list[tuple[StatementVersion, bool]], datetime], panel: Panel, rule: PeriodRule
) -> None:
    """The full D35 path (published release, hash check, Parquet decode, validation) agrees
    with the decision core on random datasets, including the prefix and perturbation variants."""
    data, when = case
    all_rows = [r for r, _ in data]
    assert _join_persistent(all_rows, when, panel, rule) == _join(all_rows, when, panel, rule)
    prefix = [r for r in all_rows if not r.published_at > when]
    assert _join_persistent(prefix, when, panel, rule) == _join_persistent(
        all_rows, when, panel, rule
    )
