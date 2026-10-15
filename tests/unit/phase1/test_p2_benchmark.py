"""P2 acceptance (D148): the frozen venue benchmark artefact — its identity, its grid, its delta.

D148 binds Phase 1 to the **frozen artefact** (``reports/pb5/baselines.json``), never a
re-derivation. These tests read that committed artefact (not ``data/``) through the P2 reader and
pin the facts the campaign wiring rests on: its verified per-day calendar, its item-shape precision,
and the one-day grid delta the controller must rule on.
"""

from __future__ import annotations

from datetime import date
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
    declared: DeclaredBaseline = declared_venue_baseline(benchmark, decisions=decisions)
    assert len(declared.returns) == len(decisions) == COVERED_IN_DISCOVERY
    assert declared.returns == benchmark.returns[:COVERED_IN_DISCOVERY]
    note = declared.note()
    assert "D148" in note
    assert benchmark.sha256 in note
    assert benchmark.code_commit in note


def test_a_grid_the_artefact_does_not_cover_refuses_with_the_options(
    benchmark: FrozenBenchmark,
) -> None:
    """The 2,020-03-31 decision day carries no frozen value: the reader refuses, never trims."""
    covered = alignment_of(
        benchmark, decisions=(), window=(DISCOVERY_FIRST, DISCOVERY_LAST)
    ).covered
    decisions = ("2020-03-31", *covered)
    with pytest.raises(P2Error) as refusal:
        declared_venue_baseline(benchmark, decisions=decisions)
    assert refusal.value.code is P2Refusal.BENCHMARK_GRID_MISMATCH
    message = str(refusal.value)
    assert "2020-03-31" in message
    assert "unblocking options" in message
    assert "D148" in message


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
