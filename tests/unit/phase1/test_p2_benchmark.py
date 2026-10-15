"""P2 acceptance (D148): the frozen venue benchmark artefact — its identity, its grid, its delta.

D148 binds Phase 1 to the **frozen artefact** (``reports/pb5/baselines.json``), never a
re-derivation. These tests read that committed artefact (not ``data/``) through the P2 reader and
pin the facts the campaign wiring rests on: its verified per-day calendar, its item-shape precision,
the one-day grid delta and the controller's ruling on it (``specs/p2_design.md`` §13.3: the
campaign's grid is the covered intersection, the uncovered day is dropped and recorded, and the
artefact is not touched).
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.campaigns.baseline import DeclaredBaseline
from aiquant.phase1.benchmark import (
    FrozenBenchmark,
    alignment_of,
    declared_venue_baseline,
    read_frozen_benchmark,
)
from aiquant.phase1.site import P2Error, P2Refusal

REPO = Path(__file__).resolve().parents[3]
REPORT = REPO / "reports" / "pb5" / "baselines.json"
FREEZE = REPO / "reports" / "pb5" / "baseline_freeze.json"
#: E-P2-3: the other three baselines carry 2020-03-31; the venue benchmark's own grid does not.
BENCHMARK_FIRST_DAY = date(2020, 4, 1)
BENCHMARK_LAST_DAY = date(2026, 10, 1)
BENCHMARK_ITEMS = 2375
DISCOVERY_FIRST, DISCOVERY_LAST = "2020-01-01", "2023-12-31"
DISCOVERY_WINDOW_DAYS = 1461
COVERED_IN_DISCOVERY = 1370


@pytest.fixture(scope="module")
def benchmark() -> FrozenBenchmark:
    """The frozen venue benchmark series, read once for the module."""
    return read_frozen_benchmark(report_path=REPORT, freeze_path=FREEZE)


def test_the_frozen_artefact_verifies_its_own_identity(benchmark: FrozenBenchmark) -> None:
    """The report, the freeze and the pinned module agree (re-checked at read)."""
    assert benchmark.code_commit == "76fcb878943891fe45c17d2c0be80295c694d91b"
    assert len(benchmark.sha256) == 64
    assert len(benchmark.freeze_sha256) == 64
    assert benchmark.path.endswith("reports/pb5/baselines.json")
    assert benchmark.calendar_source.startswith("eligible_count keys")


def test_the_artefacts_grid_is_its_own_and_one_day_short(
    benchmark: FrozenBenchmark,
) -> None:
    """The venue benchmark publishes 2,375 items from 2020-04-01 (the other three: 2,376)."""
    assert benchmark.days[0] == BENCHMARK_FIRST_DAY
    assert benchmark.days[-1] == BENCHMARK_LAST_DAY
    assert len(benchmark.days) == BENCHMARK_ITEMS == len(benchmark.returns)
    assert len(set(benchmark.days)) == len(benchmark.days)


def test_the_two_arms_are_the_same_series(benchmark: FrozenBenchmark) -> None:
    """The benchmark's net and no-cost arms are identical (no fees, no funding, no impact)."""
    assert benchmark.returns == benchmark.net_returns


def test_the_item_precision_is_recorded_per_item(benchmark: FrozenBenchmark) -> None:
    """Both published shapes occur, and every item is counted (no item is skipped)."""
    assert benchmark.precision.items == len(benchmark.returns)
    assert benchmark.precision.exact_items > 0
    assert benchmark.precision.decimal_rounded_items > 0


def test_the_discovery_region_coverage_is_the_reported_delta(
    benchmark: FrozenBenchmark,
) -> None:
    """E-P2-3: the artefact covers 1,370 of the locked region's 1,461 calendar days."""
    alignment = alignment_of(benchmark, decisions=(), window=(DISCOVERY_FIRST, DISCOVERY_LAST))
    assert len(alignment.covered) == COVERED_IN_DISCOVERY
    assert len(alignment.missing) == DISCOVERY_WINDOW_DAYS - COVERED_IN_DISCOVERY
    assert alignment.missing[0] == DISCOVERY_FIRST
    assert alignment.missing[-1] == "2020-03-31"
    assert len(alignment.extra) == BENCHMARK_ITEMS - COVERED_IN_DISCOVERY
    assert alignment.extra[0] == "2024-01-01"
    assert not alignment.fully_covered
    assert alignment.as_mapping()["missing_days"] == 91


def test_a_grid_the_artefact_covers_builds_the_declared_baseline(
    benchmark: FrozenBenchmark,
) -> None:
    """The declared baseline is the artefact's own items, aligned day for day, with its label."""
    decisions = alignment_of(
        benchmark, decisions=(), window=(DISCOVERY_FIRST, DISCOVERY_LAST)
    ).covered
    declared = declared_venue_baseline(benchmark, decisions=decisions)
    assert declared.decisions == decisions
    assert declared.dropped == ()
    assert len(declared.baseline.returns) == len(decisions) == COVERED_IN_DISCOVERY
    assert declared.baseline.returns == benchmark.returns[:COVERED_IN_DISCOVERY]
    note = declared.baseline.note()
    assert "D148" in note
    assert benchmark.sha256 in note
    assert benchmark.code_commit in note


def test_a_grid_outside_the_artefact_refuses_with_the_options(benchmark: FrozenBenchmark) -> None:
    """A grid the artefact does not cover at all has an empty intersection: a typed refusal."""
    decisions = ("2026-10-02", "2026-10-03")  # the day after the artefact's last published item
    with pytest.raises(P2Error) as refusal:
        declared_venue_baseline(benchmark, decisions=decisions)
    assert refusal.value.code is P2Refusal.BENCHMARK_GRID_MISMATCH
    message = str(refusal.value)
    assert "covers none" in message
    assert "empty" in message
    assert "section 13.3" in message


# ---------------------------------------------------------- E-P2-3(2): the covered intersection
def _real_campaign_grid(benchmark: FrozenBenchmark) -> tuple[str, ...]:
    """The locked region's own decision grid: the artefact's 1,370 covered days plus 2020-03-31."""
    covered = alignment_of(
        benchmark, decisions=(), window=(DISCOVERY_FIRST, DISCOVERY_LAST)
    ).covered
    return ("2020-03-31", *covered)


def test_the_covered_intersection_is_the_campaign_grid(benchmark: FrozenBenchmark) -> None:
    """E-P2-3(2): the campaign's grid is the covered intersection, one day shorter than the grid."""
    decisions = _real_campaign_grid(benchmark)
    assert len(decisions) == 1371
    declared = declared_venue_baseline(benchmark, decisions=decisions)
    assert len(declared.decisions) == COVERED_IN_DISCOVERY == 1370
    assert declared.decisions[0] == "2020-04-01"
    assert declared.decisions[-1] == DISCOVERY_LAST
    assert declared.dropped == ("2020-03-31",)
    assert declared.baseline.returns == benchmark.returns[:COVERED_IN_DISCOVERY]
    # the grid and the series travel together: one item per covered day, in the grid's order
    assert len(declared.baseline.returns) == len(declared.decisions)
    assert declared.alignment.covered == declared.decisions


def test_the_dropped_day_is_named_and_the_artefact_is_not_mutated(
    benchmark: FrozenBenchmark,
) -> None:
    """The ruling drops the uncovered day and records it; the frozen artefact is untouched."""
    days_before = benchmark.days
    returns_before = benchmark.returns
    decisions = _real_campaign_grid(benchmark)
    declared = declared_venue_baseline(benchmark, decisions=decisions)
    grid = declared.grid_mapping(decision_grid_days=len(decisions))
    assert grid["decision_grid_days"] == 1371
    assert grid["campaign_return_days"] == 1370
    assert grid["covered_first"] == "2020-04-01"
    assert grid["covered_last"] == DISCOVERY_LAST
    assert grid["dropped_days"] == ["2020-03-31"]
    assert isinstance(grid["dropped_reason"], str)
    assert grid["artefact_grid"] == [
        BENCHMARK_FIRST_DAY.isoformat(),
        BENCHMARK_LAST_DAY.isoformat(),
    ]
    assert grid["artefact_items"] == BENCHMARK_ITEMS
    assert benchmark.days is days_before
    assert benchmark.returns is returns_before
    assert len(benchmark.days) == BENCHMARK_ITEMS
    assert benchmark.days[0] == BENCHMARK_FIRST_DAY
    assert benchmark.returns[-1] == returns_before[-1]


def test_the_declared_identity_is_the_artefacts_own_facts(benchmark: FrozenBenchmark) -> None:
    """The declared series carries the artefact's identity (path, digests, code commit)."""
    decisions = _real_campaign_grid(benchmark)
    declared = declared_venue_baseline(benchmark, decisions=decisions)
    identity = dict(declared.baseline.identity)
    assert identity == {
        "path": benchmark.path,
        "sha256": benchmark.sha256,
        "freeze_path": benchmark.freeze_path,
        "freeze_sha256": benchmark.freeze_sha256,
        "code_commit": benchmark.code_commit,
    }
    assert declared.baseline.identity_reason() is None
    assert declared.baseline.record_block()["identity"]["sha256"] == benchmark.sha256
    assert declared.baseline.record_block()["identity_reason"] is None


def test_a_series_without_an_artefact_says_so() -> None:
    """A declared series with no artefact behind it carries no identity and says why."""
    series = DeclaredBaseline(returns=(Fraction(0),), source="test-only series")
    assert series.identity == ()
    assert series.identity_reason() == "the_declared_series_carries_no_artefact_identity"
    block = series.record_block()
    assert block["identity"] == {}
    assert block["identity_reason"] == "the_declared_series_carries_no_artefact_identity"


def test_a_missing_artefact_refuses_typed(tmp_path: Path) -> None:
    """A missing report is a typed refusal, not an empty series."""
    with pytest.raises(P2Error) as refusal:
        read_frozen_benchmark(report_path=tmp_path / "absent.json", freeze_path=FREEZE)
    assert refusal.value.code is P2Refusal.BENCHMARK_UNREADABLE


def test_a_report_from_another_commit_refuses(tmp_path: Path) -> None:
    """A report whose code commit disagrees with the freeze is not one artefact."""
    import json

    document = json.loads(REPORT.read_text(encoding="utf-8"))
    document["header"]["code_commit"] = "f" * 40
    tampered = tmp_path / "baselines.json"
    tampered.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(P2Error) as refusal:
        read_frozen_benchmark(report_path=tampered, freeze_path=FREEZE)
    assert refusal.value.code is P2Refusal.BENCHMARK_IDENTITY_MISMATCH
