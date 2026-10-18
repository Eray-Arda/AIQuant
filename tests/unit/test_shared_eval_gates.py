"""The shared-panel/day-chunk gates on the recorded real tape ([G p.32]; D210).

Design: ``specs/shared_eval_design.md``. This module is the **presence-conditional** gate: it
re-evaluates recorded candidates (their specifications and result arrays are read from
``data/registry.sqlite`` and the campaign world's own tables) and compares, exactly:

* the program's canonical hash with the registry's;
* every daily net and gross return decimal with the values in the recorded ``result_array`` rows;
* the **recorded array digest**: the re-encoded Parquet bytes (the registry writer's own frame and
  compression, written under a temporary directory) hash to the recorded ``sha256``;
* the serial path's ``TrialResult.result_hash()`` with the chunked path's, and the hash's
  independence from the chunk count.

It also scans the real panel for the int64 fit of the shared representation. A worktree without
the gitignored tape skips with a named message (``AIQUANT_REPO_ROOT`` points at the checkout that
has it); nothing here writes under ``data/`` or touches a hand fixture.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

import polars as pl
import pytest

from aiquant.holdout.seal import AccessContext, Region, RegionCalendar
from aiquant.search.dsl import compile_source
from aiquant.search.dsl.limits import load_limits
from aiquant.search.eval import (
    EvaluationOutcome,
    EvaluationRequest,
    evaluate_trial,
    evaluation_cost_model,
    frozen_portfolio_specification,
    load_world_tables,
)
from aiquant.search.eval.features import PanelBuild
from aiquant.search.eval.panel_sharing import SharedPanel, scan_int64_fit
from aiquant.search.eval.panelcache import PanelCache, panel_key

#: The checkout that carries the gitignored tape (a worktree is pointed here explicitly).
REPO: Final = Path(os.environ.get("AIQUANT_REPO_ROOT", Path(__file__).resolve().parents[2]))
REGISTRY: Final = REPO / "data" / "registry.sqlite"
PHASE1: Final = REPO / "data" / "reports" / "phase1"
CACHE_DIR: Final = PHASE1 / "cache"

#: Three recorded candidates across three families (each a completed registry evaluation).
CANDIDATES: Final = (
    "P1-REAL-0026-A0001",  # trend
    "P1-REAL-0036-A0009",  # cross_sectional_momentum
    "P1-REAL-0036-A0017",  # past_funding_interaction
)
#: The candidate used for the chunk-count sweep (the lightest recorded score stage).
CHUNK_SWEEP_CANDIDATE: Final = "P1-REAL-0026-A0001"


#: The campaign worlds this module has loaded, by root (the tape is the same for both campaigns).
_WORLDS: dict[Path, Any] = {}


def _require(*paths: Path) -> None:
    """Skip when the gitignored tape is absent (an environment condition, not a weak assertion)."""
    missing = [str(path) for path in paths if not path.exists()]
    if missing:
        pytest.skip(f"the gitignored real tape is not in this checkout: {missing}")


def _context() -> AccessContext:
    """The real campaigns' declared discovery context (the frozen partition's dates)."""
    return AccessContext.for_evaluator(
        RegionCalendar(
            discovery_end="2023-12-31",
            validation_start="2024-01-01",
            validation_end="2025-03-31",
            holdout_start="2025-04-01",
            holdout_end="2026-09-30",
        ),
        declared_region=Region.DISCOVERY,
    )


@dataclass(frozen=True, slots=True)
class Recorded:
    """One recorded candidate's specification, grid and recorded arrays."""

    attempt_id: str
    campaign_id: str
    canonical_hash: str
    source: str
    declared: tuple[tuple[str, Fraction], ...]
    decision_days: tuple[str, ...]
    net_path: Path
    net_sha256: str
    gross_path: Path
    gross_sha256: str
    world_digest: str


@dataclass(frozen=True, slots=True)
class Tape:
    """The shared real-tape objects (loaded once per module)."""

    world: Any
    panel: PanelBuild
    shared: SharedPanel


@pytest.fixture(scope="module")
def tape() -> Tape:
    """The P1-REAL-0026 world (the same digest the 0036 campaign recorded) and its panel."""
    _require(REGISTRY, PHASE1 / "P1-REAL-0026" / "world", CACHE_DIR)
    world = load_world_tables(PHASE1 / "P1-REAL-0026" / "world", context=_context())
    key = panel_key(world)
    if not (CACHE_DIR / f"{key}.panel.json").is_file():
        pytest.skip(
            f"the versioned panel cache entry {key}.panel.json is absent; a cold build on the "
            "complete tape is out of this gate's scope"
        )
    panel = PanelCache(cache_dir=CACHE_DIR).load_or_build(world)
    shared = SharedPanel.from_build(panel)
    yield Tape(world=world, panel=panel, shared=shared)
    shared.close()


def _recorded(attempt_id: str, world: Any) -> Recorded:
    """Read one recorded candidate; its grid is filtered on the tape world's own day list.

    The campaign record's `cache.world_digest` proves the tape world here is the campaign's world
    (the tests assert it), so the 2.5 GB world is loaded once per module, not once per campaign.
    """
    connection = sqlite3.connect(f"file:{REGISTRY}?mode=ro", uri=True)
    try:
        attempt = connection.execute(
            "select campaign_id, canonical_hash from trial_attempt where attempt_id=?",
            (attempt_id,),
        ).fetchone()
        specification = connection.execute(
            "select row_json from trial_specification where attempt_id=?", (attempt_id,)
        ).fetchone()
        arrays = connection.execute(
            "select column_name, path, sha256 from result_array where attempt_id=?",
            (attempt_id,),
        ).fetchall()
    finally:
        connection.close()
    assert attempt is not None
    assert specification is not None
    document = json.loads(specification[0])
    by_column = {str(name): (Path(path), str(digest)) for name, path, digest in arrays}
    campaign_id = str(attempt[0])
    record = json.loads((PHASE1 / campaign_id / "record.json").read_text(encoding="utf-8"))
    grid = record["baseline"]["grid"]
    world_digest = str(record["cache"]["world_digest"])
    days = tuple(world.day_dates[index] for index in sorted(world.day_dates))
    decision_days = tuple(
        day for day in days if str(grid["covered_first"]) <= day <= str(grid["covered_last"])
    )
    return Recorded(
        attempt_id=attempt_id,
        campaign_id=campaign_id,
        canonical_hash=str(attempt[1]),
        source=str(document["canonical_dsl"]),
        declared=tuple(
            (str(name), Fraction(str(value)))
            for name, value in sorted(document.get("declared_parameters", {}).items())
        ),
        decision_days=decision_days,
        net_path=by_column["net_return"][0],
        net_sha256=by_column["net_return"][1],
        gross_path=by_column["gross_return"][0],
        gross_sha256=by_column["gross_return"][1],
        world_digest=world_digest,
    )


def _request(
    recorded: Recorded,
    program: Any,
    tape: Tape,
    *,
    shared: SharedPanel | None,
    chunks: int,
) -> EvaluationRequest:
    """One recorded evaluation's request at a declared chunk count."""
    return EvaluationRequest(
        program=program,
        portfolio=frozen_portfolio_specification(),
        world=tape.world,
        decision_days=recorded.decision_days,
        return_days=recorded.decision_days,
        cost_model=evaluation_cost_model(),
        panel=tape.panel,
        materialize_packet_at="screened",
        declared_parameters=recorded.declared,
        shared_panel=None if shared is None else shared.ref,
        day_chunks=chunks,
    )


def _stored_values(path: Path) -> tuple[str, ...]:
    """One recorded array's exact decimal strings (the file the registry wrote)."""
    frame = pl.read_parquet(path)
    assert tuple(frame.columns) == ("date", "value")
    return tuple(str(value) for value in frame["value"].to_list())


def _reencoded_sha256(days: tuple[str, ...], values: tuple[str, ...]) -> str:
    """The recorded file digest, reproduced by the writer's own frame and compression."""
    with tempfile.TemporaryDirectory(prefix="aiquant-shared-gate-") as directory:
        path = Path(directory) / "array.parquet"
        pl.DataFrame({"date": list(days), "value": list(values)}).write_parquet(
            path, compression="zstd"
        )
        return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_int64_scan_covers_every_real_panel_value(tape: Tape) -> None:
    """The real panel's every numerator and denominator fits signed 64-bit (no approximation).

    The measured maxima (close 6,556,839/10,000,000; quote_volume 27,845,696,641,988,071/10,000,000;
    funding_rate 17,166,137/100,000,000; ret_1d 760,207/6,700,998) are the evidence the gate
    reports; the assertion is the representation's own bound.
    """
    report = scan_int64_fit(tape.panel)
    assert report.fits
    assert report.row_count == len(tape.panel.days) == 1461
    assert report.asset_count == len(tape.panel.panel.assets) == 209
    assert tuple(column.name for column in report.columns) == (
        "close",
        "eligible",
        "quote_volume",
        "funding_rate",
        "ret_1d",
    )
    for column in report.columns:
        assert column.cells == report.row_count * report.asset_count
        if column.max_numerator_abs is not None:
            assert 0 <= column.max_numerator_abs <= 2**63 - 1
        if column.max_denominator is not None:
            assert 0 < column.max_denominator <= 2**63 - 1
    # the recorded world is the one the shared panel was published from (the same digest)
    record = json.loads((PHASE1 / "P1-REAL-0026" / "record.json").read_text(encoding="utf-8"))
    assert record["cache"]["world_digest"] == tape.world.cache_data_version()


@pytest.mark.parametrize("attempt_id", CANDIDATES)
def test_a_recorded_candidate_re_evaluates_to_its_recorded_series(
    tape: Tape, attempt_id: str
) -> None:
    """The recorded series, canonical hash and recorded array digests match exactly.

    The chunked evaluation (4 chunks) produces the recorded daily decimals and re-encodes to the
    recorded Parquet ``sha256``; the serial evaluation of the same specification produces the same
    ``result_hash`` as the chunked one.
    """
    _require(REGISTRY)
    recorded = _recorded(attempt_id, tape.world)
    # the campaign's own world is the shared panel's world (one digest, one panel)
    assert recorded.world_digest == tape.world.cache_data_version()
    program = compile_source(recorded.source, limits=load_limits())
    assert program.canonical_hash == f"sha256:{recorded.canonical_hash.removeprefix('sha256:')}"
    serial: EvaluationOutcome = evaluate_trial(
        _request(recorded, program, tape, shared=None, chunks=1)
    )
    chunked: EvaluationOutcome = evaluate_trial(
        _request(recorded, program, tape, shared=tape.shared, chunks=4)
    )
    assert chunked.result.result_hash() == serial.result.result_hash()
    for column, recorded_sha, path in (
        ("net_return", recorded.net_sha256, recorded.net_path),
        ("gross_return", recorded.gross_sha256, recorded.gross_path),
    ):
        recorded_values = _stored_values(path)
        values = chunked.result.series.stored_decimals(column)
        assert values == recorded_values, (attempt_id, column)
        assert _reencoded_sha256(recorded.decision_days, values) == recorded_sha, (
            attempt_id,
            column,
        )


def test_the_result_hash_is_independent_of_the_chunk_count(tape: Tape) -> None:
    """1 (serial), 2, 4 and 8 chunks produce the same result hash and the same series."""
    _require(REGISTRY)
    recorded = _recorded(CHUNK_SWEEP_CANDIDATE, tape.world)
    program = compile_source(recorded.source, limits=load_limits())
    hashes: dict[int, str] = {}
    series: dict[int, tuple[str, ...]] = {}
    for chunks in (1, 2, 4, 8):
        outcome = evaluate_trial(
            _request(
                recorded,
                program,
                tape,
                shared=None if chunks == 1 else tape.shared,
                chunks=chunks,
            )
        )
        hashes[chunks] = outcome.result.result_hash()
        series[chunks] = outcome.result.series.stored_decimals("net_return")
    assert len(set(hashes.values())) == 1
    assert len(set(series.values())) == 1


def test_the_gate_names_a_candidate_family_per_series() -> None:
    """The three candidates are three distinct program families (the gate's stated coverage)."""
    _require(REGISTRY)
    connection = sqlite3.connect(f"file:{REGISTRY}?mode=ro", uri=True)
    try:
        families = []
        for attempt_id in CANDIDATES:
            row = connection.execute(
                "select row_json from trial_specification where attempt_id=?", (attempt_id,)
            ).fetchone()
            assert row is not None
            families.append(json.loads(row[0])["family"])
    finally:
        connection.close()
    assert len(set(families)) == len(CANDIDATES), families
