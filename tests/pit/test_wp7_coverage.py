"""WP7 acceptance tests, leakage harness and the harness's own teeth test (plan section 6).

Plan WP7 acceptance list, each item exercised here with an independent dataset (own builders,
clocks derived with ``aiquant.pit.derive_clocks_*``) and, for the archive, with an independent
YAML loader over the hand fixtures (read only):

* worked example [G p.6]: June gets 100, September gets 80; a revised-only dataset never returns
  80 to the PIT panel, with a six-month lag as well; the result holds for every illustrative
  operational delay (0 h and 48 h are test inputs, never defaults, H19);
* invariant 1 (future perturbation), invariant 2 (append later version), prefix-vs-full equality;
* regression archive: ``MANIFEST.sha256`` verified, every fixture row builds, fixtures 01 and 07
  replayed against their hand-derived expected records.

The harness (``assert_prefix_equals_full``, ``assert_future_perturbation_invariant``,
``assert_append_stable``) is then attacked: deliberately leaky joins must be caught by the very
same helpers, and a vacuous scenario (nothing in the future of any decision) must itself fail.
Hypothesis tests use ``derandomize=True``.
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import HealthCheck, find, given, settings
from hypothesis import strategies as st

from aiquant.calendar import nyse
from aiquant.pit import (
    FiscalPeriod,
    JoinResult,
    JoinStatus,
    MissingDetail,
    Panel,
    PeriodRule,
    PublishedAtPrecision,
    Query,
    RejectionCode,
    ReleaseSource,
    Route,
    StatementVersion,
    VerifiedRelease,
    VintageStatus,
    as_of_join,
    derive_clocks_from_acceptance_timestamp,
    derive_clocks_from_filing_date,
    derive_clocks_reconstructed,
    event_time_from_period_end,
    filing_date_availability,
    june_formation_join,
    june_formation_rule,
    load_verified_release,
    local_date_new_york,
    period_key,
    validate_dataset,
    write_statement_version_parquet,
)
from aiquant.pit.statement_versions import _join_verified
from aiquant.storage.reasons import MissingReason

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp7"
EQ = "StockholdersEquity"
RULE_2023 = PeriodRule(calendar_year=2023, max_age_months=None)
PIT: Any = None  # the session PitStore, bound per module by tests/pit/conftest.py
QUERIES = (Query("ENT_A", EQ), Query("ENT_B", EQ), Query("ENT_C", EQ))
# derandomize=True everywhere: the example sequence is a pure function of the test source.
DET = settings(
    derandomize=True,
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)


def rows_join(
    rows: Sequence[StatementVersion],
    when: datetime,
    *,
    queries: Sequence[Query],
    panel: Panel,
    period_rule: PeriodRule,
) -> tuple[JoinResult, ...]:
    """The join against a persistent release holding exactly ``rows`` (D35)."""
    return as_of_join(PIT.source(rows), when, queries=queries, panel=panel, period_rule=period_rule)


def rows_june(
    rows: Sequence[StatementVersion],
    when: datetime,
    *,
    offset: int,
    queries: Sequence[Query],
    panel: Panel,
) -> tuple[JoinResult, ...]:
    return june_formation_join(PIT.source(rows), when, offset=offset, queries=queries, panel=panel)


def plain(res: JoinResult) -> JoinResult:
    """Neutralise the release identity: datasets that differ are necessarily different releases."""
    return dataclasses.replace(res, snapshot_id="-", snapshot_digest=None)


def utc(y: int, m: int, d: int, h: int = 0, mi: int = 0, s: int = 0) -> datetime:
    return datetime(y, m, d, h, mi, s, tzinfo=UTC)


INGESTED = utc(2026, 10, 4, 9)


# ---------------------------------------------------------------------------------------------
# Row builders (clocks derived by the production helpers; values are fictional)
# ---------------------------------------------------------------------------------------------


def fy_row(
    row_id: str,
    entity: str,
    version: int,
    value: int,
    *,
    year: int = 2023,
    vintage: VintageStatus = VintageStatus.ORIGINAL,
    published_at: datetime,
    precision: PublishedAtPrecision,
    available_at: datetime,
    ingested_at: datetime = INGESTED,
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
        value=Decimal(value),
        units="USD",
        form=None if unverified else ("10-K" if version == 1 else "10-K/A"),
        accession=None if unverified else f"acc-{row_id}",
        fiscal_period=fiscal,
        vintage_status=vintage,
        event_time=event_time_from_period_end(end),
        published_at=published_at,
        published_at_precision=precision,
        available_at=available_at,
        ingested_at=ingested_at,
        form_missing_reason=MissingReason.UNKNOWN if unverified else None,
        accession_missing_reason=MissingReason.UNKNOWN if unverified else None,
    )


def filed_row(
    row_id: str,
    entity: str,
    version: int,
    value: int,
    filing_date: date,
    *,
    year: int = 2023,
    vintage: VintageStatus = VintageStatus.ORIGINAL,
) -> StatementVersion:
    """A row known by its New York filing date only (D9, P2)."""
    clocks = derive_clocks_from_filing_date(filing_date)
    return fy_row(
        row_id, entity, version, value, year=year, vintage=vintage,
        published_at=clocks.published_at,
        precision=clocks.published_at_precision,
        available_at=clocks.available_at,
    )  # fmt: skip


def month_end_close(instant_utc: datetime) -> datetime:
    """ILLUSTRATIVE decision schedule: first month-end close at or after the instant."""
    year, month = instant_utc.year, instant_utc.month
    while True:
        close = nyse.session_close_utc(nyse.last_session_of_month(year, month))
        if close >= instant_utc:
            return close
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def accepted_row(
    row_id: str,
    entity: str,
    version: int,
    value: int,
    accepted_at: datetime,
    delay: timedelta,
    *,
    vintage: VintageStatus = VintageStatus.ORIGINAL,
) -> StatementVersion:
    clocks = derive_clocks_from_acceptance_timestamp(
        accepted_at, operational_delay=delay, decision_schedule=month_end_close
    )
    return fy_row(
        row_id, entity, version, value, vintage=vintage,
        published_at=clocks.published_at,
        precision=clocks.published_at_precision,
        available_at=clocks.available_at,
    )  # fmt: skip


MONTH_END_2024 = tuple(
    nyse.session_close_utc(nyse.last_session_of_month(2024, month)) for month in range(1, 13)
)
BOUNDARIES = (
    utc(2024, 2, 20, 21),  # close of the filing day
    utc(2024, 2, 21, 20, 59, 59),  # one second before the next-session close
    utc(2024, 2, 21, 21),  # equality with available_at
    utc(2024, 8, 15, 20),  # close of the amendment filing day
    utc(2024, 8, 16, 19, 59, 59),
    utc(2024, 8, 16, 20),
)
DECISIONS = tuple(sorted({*MONTH_END_2024, *BOUNDARIES, utc(2024, 6, 28, 20)}))
JUNE_CLOSE = utc(2024, 6, 28, 20)
SEPT_CLOSE = utc(2024, 9, 30, 20)


def worked_example_rows() -> list[StatementVersion]:
    """ENT_A: [G p.6] (100 filed 20 Feb, 80 filed 15 Aug); ENT_B: FY2022 and FY2023 versions
    plus a restated vendor row; ENT_C: a vendor-only (restated, unknown vintage) FY2023 row."""
    return [
        filed_row("a1", "ENT_A", 1, 100, date(2024, 2, 20)),
        filed_row("a2", "ENT_A", 2, 80, date(2024, 8, 15), vintage=VintageStatus.AMENDMENT),
        filed_row("b0", "ENT_B", 1, 40, date(2023, 2, 28), year=2022),
        filed_row("b1", "ENT_B", 1, 50, date(2024, 3, 12)),
        filed_row("b2", "ENT_B", 2, 55, date(2024, 10, 22), vintage=VintageStatus.AMENDMENT),
        filed_row(
            "b3", "ENT_B", 3, 45, date(2024, 11, 20), vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE
        ),
        filed_row(
            "c1", "ENT_C", 1, 80, date(2024, 2, 20), vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE
        ),
    ]


JoinFn = Callable[[Sequence[StatementVersion], datetime], list[JoinResult]]


def genuine_join(
    panel: Panel = Panel.PIT,
    rule: PeriodRule = RULE_2023,
    queries: Sequence[Query] = QUERIES,
    *,
    persistent: bool = True,
) -> JoinFn:
    """The production join. ``persistent=True`` goes through a published WP1 release (file
    hash, Parquet decode, dataset validation: the whole D35 path). ``persistent=False`` runs the
    same decision core on the validated rows, without the file round trip: used where hypothesis
    needs thousands of joins (one Parquet round trip costs ~4 ms)."""

    def run(rows: Sequence[StatementVersion], when: datetime) -> list[JoinResult]:
        if persistent:
            results = rows_join(rows, when, queries=queries, panel=panel, period_rule=rule)
        else:
            release = VerifiedRelease("statement_version@core", "0" * 64, validate_dataset(rows))
            results = _join_verified(release, when, tuple(queries), panel, rule)
        return [plain(r) for r in results]

    return run


def value_at(rows: Sequence[StatementVersion], when: datetime, entity: str = "ENT_A") -> Any:
    (res,) = rows_join(
        rows, when, queries=[Query(entity, EQ)], panel=Panel.PIT, period_rule=RULE_2023
    )
    return res.value


# =============================================================================================
# Worked example [G p.6]
# =============================================================================================


def _expected_equity_at(month: int) -> int | None:
    """Hand sequence for ENT_A at the month-end closes of 2024 (100 from Feb, 80 from Aug)."""
    if month < 2:
        return None
    return 100 if month < 8 else 80


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(
            lambda: [
                filed_row("a1", "ENT_A", 1, 100, date(2024, 2, 20)),
                filed_row("a2", "ENT_A", 2, 80, date(2024, 8, 15), vintage=VintageStatus.AMENDMENT),
            ],
            id="filing_date_only",
        ),
        pytest.param(
            lambda: [
                accepted_row("a1", "ENT_A", 1, 100, utc(2024, 2, 20, 21, 15), timedelta(hours=0)),
                accepted_row(
                    "a2",
                    "ENT_A",
                    2,
                    80,
                    utc(2024, 8, 15, 14, 5),
                    timedelta(hours=0),
                    vintage=VintageStatus.AMENDMENT,
                ),
            ],
            id="timestamp_delay_0h",
        ),
        pytest.param(
            lambda: [
                accepted_row("a1", "ENT_A", 1, 100, utc(2024, 2, 20, 21, 15), timedelta(hours=48)),
                accepted_row(
                    "a2",
                    "ENT_A",
                    2,
                    80,
                    utc(2024, 8, 15, 14, 5),
                    timedelta(hours=48),
                    vintage=VintageStatus.AMENDMENT,
                ),
            ],
            id="timestamp_delay_48h",
        ),
    ],
)
def test_worked_example_june_gets_100_september_gets_80(build: Callable[[], Any]) -> None:
    rows = build()
    june = rows_june(rows, JUNE_CLOSE, offset=1, queries=[Query("ENT_A", EQ)], panel=Panel.PIT)[0]
    assert june.status is JoinStatus.SELECTED
    assert june.value == Decimal(100)
    assert june.version == 1
    assert june.period == "FY:2023-12-31"
    september = value_at(rows, SEPT_CLOSE)
    assert september == Decimal(80)
    # month by month: 100 and 80 only ever appear at the right closes, never earlier
    for month, close in enumerate(MONTH_END_2024, start=1):
        expected = _expected_equity_at(month)
        got = value_at(rows, close)
        assert got == (None if expected is None else Decimal(expected)), (month, close)


def test_the_amendment_is_never_visible_before_its_availability_instant() -> None:
    rows = [
        filed_row("a1", "ENT_A", 1, 100, date(2024, 2, 20)),
        filed_row("a2", "ENT_A", 2, 80, date(2024, 8, 15), vintage=VintageStatus.AMENDMENT),
    ]
    assert value_at(rows, utc(2024, 8, 15, 20)) == Decimal(100)  # filing day close
    assert value_at(rows, utc(2024, 8, 16, 19, 59, 59)) == Decimal(100)  # one second early
    assert value_at(rows, utc(2024, 8, 16, 20)) == Decimal(80)  # equality counts


@pytest.mark.parametrize("panel", list(Panel))
def test_revised_only_dataset_never_returns_80_to_the_pit_panel(panel: Panel) -> None:
    revised_only = [
        filed_row(
            "d1", "ENT_A", 1, 80, date(2024, 2, 20), vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE
        )
    ]
    for close in (*MONTH_END_2024, SEPT_CLOSE):
        (res,) = rows_join(
            revised_only,
            close,
            queries=[Query("ENT_A", EQ)],
            panel=panel,
            period_rule=RULE_2023,
        )
        if panel is Panel.PIT:
            assert res.value != Decimal(80)
            assert res.status is JoinStatus.MISSING
            assert res.step1_row_ids == frozenset()
        elif res.status is JoinStatus.SELECTED:
            assert res.value == Decimal(80)
            assert res.exclude_from_pit_claim is True  # exploratory only, never certifies PIT
    june = rows_june(revised_only, JUNE_CLOSE, offset=1, queries=[Query("ENT_A", EQ)], panel=panel)[
        0
    ]
    if panel is Panel.PIT:
        assert june.status is JoinStatus.MISSING
        assert june.detail is MissingDetail.UNVERIFIED_VINTAGE_ONLY
        assert june.route is Route.EXPLORATORY_PANEL_ONLY
        assert june.reason_code is MissingReason.UNKNOWN
        assert june.value is None
    else:
        assert june.status is JoinStatus.SELECTED
        assert june.value == Decimal(80)
        assert june.exclude_from_pit_claim is True


def test_a_six_month_lag_does_not_make_a_revised_only_value_pit_usable() -> None:
    lag = derive_clocks_reconstructed(date(2024, 6, 30))  # FYE + six months
    lagged = fy_row(
        "f1", "ENT_A", 1, 80, vintage=VintageStatus.RESTATED_UNKNOWN_VINTAGE,
        published_at=lag.published_at,
        precision=lag.published_at_precision,
        available_at=lag.available_at,
    )  # fmt: skip
    assert value_at([lagged], JUNE_CLOSE) is None
    assert value_at([lagged], SEPT_CLOSE) is None
    (res,) = rows_join([lagged], SEPT_CLOSE, queries=[Query("ENT_A", EQ)],
        panel=Panel.PIT, period_rule=RULE_2023,
    )  # fmt: skip
    assert res.detail is MissingDetail.UNVERIFIED_VINTAGE_ONLY


def test_mixed_vintages_pit_ignores_the_restated_row_and_exploratory_flags_it() -> None:
    rows = worked_example_rows()
    pit = genuine_join(Panel.PIT)(rows, utc(2024, 12, 31, 21))
    by_entity = {r.entity: r for r in pit}
    assert by_entity["ENT_B"].value == Decimal(55)  # b2 (amendment), not the restated b3
    assert by_entity["ENT_B"].step1_row_ids == frozenset({"b0", "b1", "b2"})
    assert by_entity["ENT_C"].status is JoinStatus.MISSING
    exploratory = {
        r.entity: r for r in genuine_join(Panel.EXPLORATORY)(rows, utc(2024, 12, 31, 21))
    }
    assert exploratory["ENT_B"].value == Decimal(45)
    assert exploratory["ENT_B"].exclude_from_pit_claim is True
    assert exploratory["ENT_A"].exclude_from_pit_claim is False


def test_latest_period_is_not_chosen_globally_then_lagged() -> None:
    """[G p.6]: FY2023 is not yet available in January 2024; the FY2022 row must not be
    returned for the FY2023 question, and no fiscal year is fabricated."""
    rows = worked_example_rows()
    (res,) = rows_join(
        rows, utc(2024, 1, 31, 21), queries=[Query("ENT_B", EQ)],
        panel=Panel.PIT, period_rule=RULE_2023,
    )  # fmt: skip
    assert res.status is JoinStatus.MISSING
    assert res.detail is MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR
    assert res.step2_map() == {"FY:2022-12-31": 1}
    assert res.value is None


# =============================================================================================
# Leakage harness: prefix-vs-full, invariant 1, invariant 2
# =============================================================================================


def _prefix_by_published(
    rows: Sequence[StatementVersion], when: datetime
) -> list[StatementVersion]:
    return [r for r in rows if r.published_at <= when]


def _prefix_by_available(
    rows: Sequence[StatementVersion], when: datetime
) -> list[StatementVersion]:
    return [r for r in rows if r.available_at <= when]


def assert_prefix_equals_full(
    join: JoinFn, rows: Sequence[StatementVersion], decisions: Sequence[datetime]
) -> int:
    """[G p.27]: running on a prefix of the dataset (only what existed by d) equals the full run.

    Two prefixes are used (rows published by d; rows available by d). Returns the number of
    decisions at which a prefix really was smaller than the full dataset and fails if there is
    none (a vacuous run proves nothing).
    """
    effective = 0
    for when in decisions:
        full = join(rows, when)
        for name, prefix in (
            ("published", _prefix_by_published(rows, when)),
            ("available", _prefix_by_available(rows, when)),
        ):
            assert join(prefix, when) == full, f"prefix({name}) != full at {when.isoformat()}"
            if len(prefix) < len(rows):
                effective += 1
    assert effective > 0, "vacuous prefix test: nothing lies in the future of any decision"
    return effective


def _perturb(row: StatementVersion) -> StatementVersion:
    """Edit everything the join may not read about a not-yet-available row (key kept)."""
    text_edits: dict[str, Any] = {}
    if row.form is not None:
        text_edits["form"] = "10-K/A"
    if row.accession is not None:
        text_edits["accession"] = f"changed-{row.row_id}"
    return dataclasses.replace(
        row,
        value=row.value + 1000,
        ingested_at=row.ingested_at + timedelta(days=30),
        **text_edits,
    )


def _extra_future_row(rows: Sequence[StatementVersion], when: datetime) -> StatementVersion:
    """A brand new version published and available after ``when`` (unused key)."""
    top = max(r.version for r in rows)
    template = rows[0]
    published = when + timedelta(days=3)
    floor = filing_date_availability(local_date_new_york(published))  # D34/D50 record rule
    return dataclasses.replace(
        template,
        row_id=f"extra-{when.isoformat()}",
        version=top + 1,
        value=Decimal(-999),
        published_at=published,
        available_at=max(when + timedelta(days=4), floor),
        published_at_precision=PublishedAtPrecision.INSTANT,
        vintage_status=VintageStatus.AMENDMENT,
        form="10-K/A",
        accession="extra",
        form_missing_reason=None,
        accession_missing_reason=None,
    )


def assert_future_perturbation_invariant(
    join: JoinFn, rows: Sequence[StatementVersion], decisions: Sequence[datetime]
) -> int:
    """Invariant 1 ([G p.6]): data first available after d cannot change the result at d.

    For each decision: edit, remove, and add rows whose ``available_at`` (and hence
    ``published_at`` for the added row) lies after d. The result must not move. Returns the
    number of decisions where there was a not-yet-available row to perturb; fails if none.
    """
    effective = 0
    for when in decisions:
        base = join(rows, when)
        future = [r for r in rows if r.available_at > when]
        if future:
            effective += 1
        edited = [_perturb(r) if r.available_at > when else r for r in rows]
        removed = [r for r in rows if r.available_at <= when]
        added = [*rows, _extra_future_row(rows, when)]
        for name, variant in (("edited", edited), ("removed", removed), ("added", added)):
            assert join(variant, when) == base, f"future {name} rows moved {when.isoformat()}"
    assert effective > 0, "vacuous perturbation test: no row is in the future of any decision"
    return effective


def assert_append_stable(
    join: JoinFn,
    base: Sequence[StatementVersion],
    appended: Sequence[StatementVersion],
    decisions: Sequence[datetime],
) -> int:
    """Invariant 2 ([G p.6]): appending later versions leaves earlier decisions unchanged.

    Only decisions strictly before the appended rows become available are compared (a
    back-filled row may legitimately change earlier decisions under a NEW snapshot id).
    """
    first_available = min(r.available_at for r in appended)
    checked = 0
    for when in decisions:
        if when < first_available:
            assert join([*base, *appended], when) == join(base, when), when.isoformat()
            checked += 1
    assert checked > 0, "vacuous append test: no decision precedes the appended rows"
    return checked


# --- genuine join: the three helpers pass on every panel, with non-vacuous coverage ------------


@pytest.mark.parametrize("panel", list(Panel))
def test_prefix_equals_full_for_the_worked_dataset(panel: Panel) -> None:
    rows = worked_example_rows()
    effective = assert_prefix_equals_full(genuine_join(panel), rows, DECISIONS)
    assert effective >= len(MONTH_END_2024)  # the check bit at (at least) every month end


@pytest.mark.parametrize("panel", list(Panel))
def test_invariant_1_future_perturbation_on_the_worked_dataset(panel: Panel) -> None:
    rows = worked_example_rows()
    assert assert_future_perturbation_invariant(genuine_join(panel), rows, DECISIONS) > 0


def test_invariant_1_perturbation_is_visible_after_d() -> None:
    """Non-vacuity of the oracle itself: the edited row does change later decisions."""
    rows = worked_example_rows()
    join = genuine_join(Panel.PIT)
    edited = [_perturb(r) if r.row_id == "a2" else r for r in rows]
    assert join(rows, SEPT_CLOSE) != join(edited, SEPT_CLOSE)
    assert join(rows, JUNE_CLOSE) == join(edited, JUNE_CLOSE)


def test_invariant_1_holds_for_june_formation_both_offsets() -> None:
    rows = worked_example_rows()
    for offset in (1, 2):

        def join(
            data: Sequence[StatementVersion], when: datetime, offset: int = offset
        ) -> list[JoinResult]:
            return [
                plain(r)
                for r in rows_june(data, when, offset=offset, queries=QUERIES, panel=Panel.PIT)
            ]

        decisions = [utc(2024, 6, 3, 20), utc(2024, 6, 14, 20), JUNE_CLOSE]
        # decisions in June see rows filed in the second half of the year as the future
        assert_future_perturbation_invariant(join, rows, decisions)
        assert_prefix_equals_full(join, rows, decisions)


def test_invariant_2_appending_later_versions_does_not_alter_an_earlier_replay() -> None:
    base = worked_example_rows()
    later = [filed_row("a3", "ENT_A", 3, 60, date(2024, 11, 12), vintage=VintageStatus.AMENDMENT)]
    join = genuine_join(Panel.PIT)
    assert assert_append_stable(join, base, later, DECISIONS) >= 9
    # ... and the appended version does change later decisions (not vacuous)
    assert join([*base, *later], utc(2024, 12, 31, 21)) != join(base, utc(2024, 12, 31, 21))


def test_invariant_2_with_release_ids_old_id_replays_identically() -> None:
    s1 = worked_example_rows()
    s2 = [*s1, filed_row("a3", "ENT_A", 3, 60, date(2024, 11, 12), vintage=VintageStatus.AMENDMENT)]
    old = PIT.source(s1, version="COV_INV2_S1")

    def replay(source: ReleaseSource) -> list[JoinResult]:
        out: list[JoinResult] = []
        for when in DECISIONS:
            out.extend(
                as_of_join(source, when, queries=QUERIES, panel=Panel.PIT, period_rule=RULE_2023)
            )
        return out

    before = replay(old)
    new = PIT.source(s2, version="COV_INV2_S2")  # the append is a NEW release id
    assert load_verified_release(old).content_digest != load_verified_release(new).content_digest
    assert replay(old) == before  # (a) the old id replays identically
    after = replay(new)
    assert {r.snapshot_id for r in after} == {new.release_id}
    plain_before = [plain(r) for r in before]
    plain_after = [plain(r) for r in after]
    differing = {r.decision_utc for r, q in zip(plain_before, plain_after, strict=True) if r != q}
    assert differing, "the appended version must change some later decision"
    assert min(differing) >= utc(2024, 11, 13)  # (b) nothing before it is available changes
    # presenting S2 content under the S1 id fails visibly
    (target,) = sorted(PIT.release_dir(old).glob("*.parquet"))
    target.chmod(0o644)
    write_statement_version_parquet(s2, target)
    for res in as_of_join(old, JUNE_CLOSE, queries=QUERIES, panel=Panel.PIT, period_rule=RULE_2023):
        assert res.status is JoinStatus.REJECTED
        assert res.error_code is RejectionCode.SNAPSHOT_CONTENT_MISMATCH


# =============================================================================================
# Regression archive: hand fixtures (read only, independent loader)
# =============================================================================================


def _verified_fixture_names() -> list[str]:
    entries: dict[str, str] = {}
    for line in (FIXTURE_DIR / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(None, 1)
            entries[name.strip()] = digest
    for name, digest in entries.items():
        assert hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest() == digest, name
    return sorted(entries)


def _load(name: str) -> dict[str, Any]:
    _verified_fixture_names()  # never trust a fixture before its checksum is verified
    doc = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(doc, dict)
    return doc


def _instant(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _build_row(raw: dict[str, Any]) -> StatementVersion:
    fp = raw["fiscal_period"]
    return StatementVersion(
        row_id=raw["row_id"],
        entity=raw["entity"],
        concept=raw["concept"],
        period=raw["period"],
        version=raw["version"],
        value=Decimal(str(raw["value"])),
        units=raw["units"],
        form=raw["form"],
        accession=raw["accession"],
        fiscal_period=FiscalPeriod(
            fp["type"], date.fromisoformat(fp["period_start"]), date.fromisoformat(fp["period_end"])
        ),
        vintage_status=VintageStatus(raw["vintage_status"]),
        event_time=_instant(raw["event_time"]),
        published_at=_instant(raw["published_at"]),
        published_at_precision=PublishedAtPrecision(raw["published_at_precision"]),
        available_at=_instant(raw["available_at"]),
        ingested_at=_instant(raw["ingested_at"]),
        form_missing_reason=(
            MissingReason(raw["form_missing_reason"]) if "form_missing_reason" in raw else None
        ),
        accession_missing_reason=(
            MissingReason(raw["accession_missing_reason"])
            if "accession_missing_reason" in raw
            else None
        ),
    )


def _row_lists(node: Any) -> list[list[dict[str, Any]]]:
    """Every list of fixture rows (items with a ``fiscal_period``) anywhere in a document."""
    found: list[list[dict[str, Any]]] = []
    if isinstance(node, list):
        if node and all(isinstance(i, dict) and "fiscal_period" in i for i in node):
            found.append(node)
        else:
            for item in node:
                found.extend(_row_lists(item))
    elif isinstance(node, dict):
        for value in node.values():
            found.extend(_row_lists(value))
    return found


def test_archive_manifest_lists_exactly_the_nine_fixture_files_and_the_oracle_script() -> None:
    names = _verified_fixture_names()
    yaml_names = [n for n in names if n.endswith(".yaml")]
    assert [n for n in names if not n.endswith(".yaml")] == ["verify_oracle.py"]
    assert yaml_names == sorted(p.name for p in FIXTURE_DIR.glob("*.yaml"))
    assert [n[:2] for n in yaml_names] == [f"{i:02d}" for i in range(1, 10)]


@pytest.mark.parametrize("name", [f"{n}.yaml" for n in (
    "01_worked_example", "02_future_perturbation", "03_append_later_version",
    "04_latest_period_trap", "05_off_calendar_fye", "06_delayed_filing",
    "07_same_day_versions", "08_weekend_holiday_filing", "09_timestamp_delay_cases",
)])  # fmt: skip
def test_every_archived_fixture_row_builds_and_is_unique(name: str) -> None:
    doc = _load(name)
    assert doc["schema_version"] == 1
    assert doc["fixture"] == name.removesuffix(".yaml")
    lists = _row_lists(doc)
    assert lists, name
    for raw_rows in lists:
        rows = validate_dataset(_build_row(r) for r in raw_rows)
        assert all(r.units == "USD" for r in rows)


def _rule_for(decision: dict[str, Any], default: dict[str, Any], when: datetime) -> PeriodRule:
    if decision.get("period_rule") == "june_formation_offset_1":
        return june_formation_rule(when, 1)
    return PeriodRule(
        calendar_year=default["calendar_year"], max_age_months=default["max_age_months"]
    )


@pytest.mark.parametrize("name", ["01_worked_example.yaml", "07_same_day_versions.yaml"])
def test_archived_fixtures_replay_to_their_hand_derived_records(name: str) -> None:
    doc = _load(name)
    checked = 0
    for case in doc["cases"]:
        rows = validate_dataset(_build_row(r) for r in case["rows"])
        decisions = {d["id"]: d for d in case["decisions"]}
        for exp in case["expected"]:
            dec = decisions[exp["decision"]]
            when = _instant(dec["time_utc"])
            rule = _rule_for(dec, case["period_rule_default"], when)
            (res,) = rows_join(rows, when, queries=[Query(exp["entity"], exp["concept"])],
                panel=Panel(exp["panel"]), period_rule=rule,
            )  # fmt: skip
            where = (case["case_id"], exp["decision"], exp["panel"])
            assert res.status.value == exp["status"], where
            assert res.step1_row_ids == frozenset(exp["step1_row_ids"]), where
            if exp["status"] == "selected":
                assert res.value == Decimal(str(exp["value"])), where
                assert (res.version, res.period, res.row_id) == (
                    exp["version"], exp["period"], exp["row_id"],
                ), where  # fmt: skip
                assert res.step2_map() == exp["step2"], where
            else:
                assert res.value is None, where
            if exp["status"] == "missing":
                assert res.reason_code is MissingReason(exp["reason_code"]), where
                assert res.detail is MissingDetail(exp["detail"]), where
                assert (res.route.value if res.route else None) == exp.get("route"), where
                assert res.step2_map() == exp["step2"], where
            if exp["status"] == "rejected":
                assert res.error_code is RejectionCode(exp["error_code"]), where
                for needle in exp["error_message_must_contain"]:
                    assert needle in (res.message or ""), where
            for forbidden in exp.get("forbidden_values", []):
                assert res.value != Decimal(str(forbidden)), where
            if "exclude_from_PIT_claim" in exp:
                assert res.exclude_from_pit_claim is exp["exclude_from_PIT_claim"], where
            checked += 1
    assert checked == sum(len(case["expected"]) for case in doc["cases"]) > 0


# =============================================================================================
# Meta: the harness has teeth (deliberately leaky joins must be caught by the same helpers)
# =============================================================================================


def leaky_peek_at_latest_row(rows: Sequence[StatementVersion], when: datetime) -> list[JoinResult]:
    """Ignores ``available_at``: joins at the instant the LAST row becomes available."""
    horizon = max((r.available_at for r in rows), default=when)
    out = genuine_join()(rows, max(horizon, when))
    return [dataclasses.replace(r, decision_utc=when) for r in out]


def leaky_uses_published_instead_of_available(
    rows: Sequence[StatementVersion], when: datetime
) -> list[JoinResult]:
    """The classic filing-day leak: eligibility by ``published_at`` instead of ``available_at``."""
    # A row with available_at < D9 floor cannot exist any more (D34/D50): the leak is simulated
    # with reconstructed precision (published_at == available_at is the only valid shape) and the
    # original precision is restored in the output so only the leak itself differs.
    shifted = [
        dataclasses.replace(
            r,
            available_at=r.published_at,
            published_at_precision=PublishedAtPrecision.RECONSTRUCTED,
        )
        for r in rows
    ]
    precision = {r.row_id: r.published_at_precision for r in rows}
    out: list[JoinResult] = []
    for res in genuine_join()(shifted, when):
        restored = precision.get(res.row_id) if res.row_id is not None else None
        out.append(
            dataclasses.replace(res, published_at_precision=restored, is_reconstruction=False)
        )
    return out


def leaky_value_from_latest_version(
    rows: Sequence[StatementVersion], when: datetime
) -> list[JoinResult]:
    """Right row, restated value: reports the latest value of the group, available or not."""
    latest: dict[tuple[str, str], StatementVersion] = {}
    for row in rows:
        key = (row.entity, row.period)
        if key not in latest or row.version > latest[key].version:
            latest[key] = row
    out: list[JoinResult] = []
    for res in genuine_join()(rows, when):
        if res.status is JoinStatus.SELECTED:
            assert res.period is not None
            res_value = latest[(res.entity, res.period)].value
            out.append(dataclasses.replace(res, value=res_value))
        else:
            out.append(res)
    return out


def leaky_latest_period_over_all_rows(
    rows: Sequence[StatementVersion], when: datetime
) -> list[JoinResult]:
    """[G p.6] forbidden strategy: pick the latest period globally, only then look at d.

    A period that exists in the dataset but is not yet available is reported as missing with
    a distinct detail, which already encodes future knowledge.
    """
    out: list[JoinResult] = []
    for res in genuine_join()(rows, when):
        known_years = {r.fiscal_period.period_end.year for r in rows if r.entity == res.entity}
        if res.status is JoinStatus.MISSING and max(known_years, default=0) >= 2023:
            out.append(dataclasses.replace(res, detail=MissingDetail.STALE_OVER_MAX_AGE))
        else:
            out.append(res)
    return out


LEAKY: dict[str, JoinFn] = {
    "peek_at_latest_row": leaky_peek_at_latest_row,
    "published_instead_of_available": leaky_uses_published_instead_of_available,
    "value_from_latest_version": leaky_value_from_latest_version,
    "latest_period_over_all_rows": leaky_latest_period_over_all_rows,
}


def test_the_genuine_join_passes_every_helper() -> None:
    rows = worked_example_rows()
    join = genuine_join()
    assert assert_prefix_equals_full(join, rows, DECISIONS) > 0
    assert assert_future_perturbation_invariant(join, rows, DECISIONS) > 0


@pytest.mark.parametrize("name", sorted(LEAKY))
def test_every_leaky_join_is_caught_by_the_future_perturbation_helper(name: str) -> None:
    with pytest.raises(AssertionError, match=r"future (edited|removed|added) rows moved"):
        assert_future_perturbation_invariant(LEAKY[name], worked_example_rows(), DECISIONS)


@pytest.mark.parametrize("name", sorted(LEAKY))
def test_every_leaky_join_is_caught_by_the_prefix_helper(name: str) -> None:
    with pytest.raises(AssertionError, match=r"prefix\((published|available)\) != full"):
        assert_prefix_equals_full(LEAKY[name], worked_example_rows(), DECISIONS)


def test_append_helper_catches_the_peeking_join_and_passes_the_genuine_one() -> None:
    base = worked_example_rows()
    later = [filed_row("a3", "ENT_A", 3, 60, date(2024, 11, 12), vintage=VintageStatus.AMENDMENT)]
    assert assert_append_stable(genuine_join(), base, later, DECISIONS) > 0
    for name in ("peek_at_latest_row", "value_from_latest_version"):
        with pytest.raises(AssertionError):
            assert_append_stable(LEAKY[name], base, later, DECISIONS)


def test_the_published_gate_leak_is_visible_only_between_filing_and_availability() -> None:
    """Pins why BOUNDARIES contains the filing-day close: month ends alone would miss it."""
    rows = worked_example_rows()
    month_end_only = [d for d in MONTH_END_2024 if d not in BOUNDARIES]
    # at month ends every filed row is already available or still unpublished, so this leak
    # is invisible to the perturbation helper there ...
    assert_future_perturbation_invariant(
        leaky_uses_published_instead_of_available, rows, month_end_only
    )
    # ... but the filing-day-close boundary exposes it.
    with pytest.raises(AssertionError):
        assert_future_perturbation_invariant(
            leaky_uses_published_instead_of_available, rows, [utc(2024, 2, 20, 21)]
        )


def test_vacuous_scenarios_fail_instead_of_passing() -> None:
    rows = worked_example_rows()
    after_everything = [utc(2026, 6, 1)]  # after every row, inside the calendar bounds
    with pytest.raises(AssertionError, match="vacuous prefix"):
        assert_prefix_equals_full(genuine_join(), rows, after_everything)
    with pytest.raises(AssertionError, match="vacuous perturbation"):
        assert_future_perturbation_invariant(genuine_join(), rows, after_everything)
    later = [filed_row("a3", "ENT_A", 3, 60, date(2024, 11, 12), vintage=VintageStatus.AMENDMENT)]
    with pytest.raises(AssertionError, match="vacuous append"):
        assert_append_stable(genuine_join(), rows, later, after_everything)
    # even the leaky peek "passes" a vacuous scenario: that is why the guard exists
    assert leaky_peek_at_latest_row(rows, after_everything[0]) == genuine_join()(
        rows, after_everything[0]
    )


# --- hypothesis: the helpers do not raise false alarms, and they find the leaks on their own ---


@st.composite
def _version_chain(draw: st.DrawFn) -> list[StatementVersion]:
    """ENT_A FY2023 versions filed on strictly increasing days, mixed vintages."""
    count = draw(st.integers(1, 4))
    day = date(2024, 2, 1)
    rows: list[StatementVersion] = []
    for version in range(1, count + 1):
        day = day + timedelta(days=draw(st.integers(1, 60)))
        vintage = draw(
            st.sampled_from(
                (
                    VintageStatus.ORIGINAL,
                    VintageStatus.AMENDMENT,
                    VintageStatus.RESTATED_UNKNOWN_VINTAGE,
                )
            )
        )
        rows.append(
            filed_row(
                f"h{version}", "ENT_A", version, draw(st.integers(-500, 500)), day, vintage=vintage
            )
        )
    return rows


@DET
@given(rows=_version_chain(), panel=st.sampled_from(list(Panel)))
def test_helpers_never_flag_the_genuine_join(rows: list[StatementVersion], panel: Panel) -> None:
    join = genuine_join(panel, queries=[Query("ENT_A", EQ)], persistent=False)
    assert_prefix_equals_full(join, rows, DECISIONS)
    assert_future_perturbation_invariant(join, rows, DECISIONS)


@settings(
    derandomize=True,
    max_examples=8,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(rows=_version_chain(), panel=st.sampled_from(list(Panel)))
def test_helpers_never_flag_the_persistent_join(rows: list[StatementVersion], panel: Panel) -> None:
    """The same property through real persistent releases (every join re-verifies the digest)."""
    join = genuine_join(panel, queries=[Query("ENT_A", EQ)])
    assert_prefix_equals_full(join, rows, DECISIONS)
    assert_future_perturbation_invariant(join, rows, DECISIONS)


@pytest.mark.parametrize("name", ["peek_at_latest_row", "value_from_latest_version"])
def test_hypothesis_finds_a_dataset_that_exposes_each_value_leak(name: str) -> None:
    def leaky_join(rows: Sequence[StatementVersion], when: datetime) -> list[JoinResult]:
        return [r for r in LEAKY[name](rows, when) if r.entity == "ENT_A"]

    def exposes(rows: list[StatementVersion]) -> bool:
        try:
            assert_future_perturbation_invariant(leaky_join, rows, DECISIONS)
        except AssertionError:
            return True
        return False

    counterexample = find(_version_chain(), exposes, settings=DET)
    assert exposes(counterexample)
    genuine = genuine_join(queries=[Query("ENT_A", EQ)])
    assert_future_perturbation_invariant(genuine, counterexample, DECISIONS)
