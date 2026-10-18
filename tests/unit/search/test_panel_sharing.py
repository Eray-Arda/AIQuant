"""The shared, immutable panel and the day-chunked evaluation ([G p.32]; D210).

Design: ``specs/shared_eval_design.md``. These tests run on the C3 hand fixture's own world
(``tests/fixtures/hand/c3``): the shared block round-trips every cell, the chunked expression
evaluation is element-for-element the serial engine's array at every chunk count, the lookback
boundary (a derived ``ret_1d`` at a chunk's first read row) is exact, and a value outside the
declared int64 representation is refused rather than approximated. Nothing here reads ``data/``,
calls a provider or runs a campaign.
"""

from __future__ import annotations

import dataclasses
from fractions import Fraction

import pytest
from eval_support import DAYS, fixture_context, fixture_world

from aiquant.search.dsl import Missing, MissingReason, compile_source
from aiquant.search.dsl.limits import load_limits
from aiquant.search.eval import (
    EvaluationRequest,
    FeatureCache,
    evaluate_trial,
    evaluation_cost_model,
    frozen_portfolio_specification,
)
from aiquant.search.eval.errors import EvaluationInputError
from aiquant.search.eval.features import PanelBuild, build_decision_panel
from aiquant.search.eval.panel_sharing import (
    PanelNotShareableError,
    SharedPanel,
    SharedPanelRef,
    SharedPanelView,
    chunked_score_rows,
    plan_chunks,
    scan_int64_fit,
)
from aiquant.search.eval.scores import ordering_operand, score_rows

BLOCK = (
    "strategy: shared_panel_probe\n"
    "score: rank(trailing_mean(sign(ret_1d), days=2))\n"
    "mask: eligible AND quote_volume > floor\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)
DECLARED = (("floor", Fraction(5_000_000)),)

PROGRAMS = (
    "score: rank(trailing_mean(sign(ret_1d), days=2))\nmask: eligible AND quote_volume > 1",
    "score: volatility(days=3)\nmask: close > 1",
    "score: zscore(ret_1d)\nmask: eligible",
    "score: lag(ret_1d, 4)",
    "score: delta(close, days=3)",
    "score: trailing_sd(ret_1d, days=3)",
    "score: past_funding_sum(days=3)\nmask: eligible",
    "score: rank(volatility(days=2)) - rank(ret_1d)",
)


@pytest.fixture(scope="module")
def build() -> PanelBuild:
    """The C3 fixture world's full decision panel (the builder's own object)."""
    return build_decision_panel(fixture_world())


@pytest.fixture(scope="module")
def shared(build: PanelBuild) -> SharedPanel:
    """One published shared panel for the module (the parent's own object, closed at the end)."""
    panel = SharedPanel.from_build(build)
    yield panel
    panel.close()


def test_the_fit_scan_covers_every_panel_column(build: PanelBuild) -> None:
    """The scan names every column, counts every cell, and every value fits signed 64-bit."""
    report = scan_int64_fit(build)
    assert report.row_count == len(build.days)
    assert report.asset_count == len(build.panel.assets)
    assert report.fits
    names = tuple(column.name for column in report.columns)
    assert names == tuple(name for name, _rows in build.panel.columns)
    for summary in report.columns:
        assert summary.cells == report.row_count * report.asset_count
        if summary.kind == "rational":
            assert summary.max_numerator_abs is not None
            assert summary.max_denominator is not None
            assert summary.max_numerator_abs <= 2**63 - 1
            assert 0 < summary.max_denominator <= 2**63 - 1


def test_the_shared_panel_round_trips_every_cell(build: PanelBuild, shared: SharedPanel) -> None:
    """Every cell the builder produced is read back exactly (values, presence and reasons)."""
    ref = shared.ref
    assert ref.row_count == len(build.days)
    assert ref.asset_count == len(build.panel.assets)
    assert ref.days == tuple(build.days)
    assert ref.assets == tuple(build.panel.assets)
    assert ref.decisions == tuple(build.panel.decisions)
    view = SharedPanelView(ref, first_row=0, last_row=ref.row_count)
    try:
        for name, _rows in build.panel.columns:
            expected = build.panel.field_values(name)
            assert view.field_values(name) == expected, name
        # the derived return is the serial panel's own derivation, not the stored column
        assert view.field_values("ret_1d") == build.panel.field_values("ret_1d")
        # every missing cell carries its [G p.7] reason, never a blank
        cells = tuple(cell for _name, rows in build.panel.columns for row in rows for cell in row)
        reasons = {cell.reason for cell in cells if isinstance(cell, Missing)}
        assert reasons <= set(MissingReason)
    finally:
        view.close()


def test_a_value_outside_int64_is_refused_not_approximated() -> None:
    """A numerator or denominator outside signed 64-bit stops the panel, naming the value."""
    from aiquant.search.dsl import Panel

    huge = Fraction(2**63, 1)
    build = PanelBuild(
        panel=Panel(
            decisions=("2026-03-05T00:00:00Z",),
            assets=("A",),
            columns=(("close", ((huge,),)),),
        ),
        days=("2026-03-05",),
        assets=("A",),
        membership={},
        read_days=(),
    )
    with pytest.raises(PanelNotShareableError, match="numerator"):
        scan_int64_fit(build)
    tiny = Fraction(1, 2**63)
    build = PanelBuild(
        panel=Panel(
            decisions=("2026-03-05T00:00:00Z",),
            assets=("A",),
            columns=(("close", ((tiny,),)),),
        ),
        days=("2026-03-05",),
        assets=("A",),
        membership={},
        read_days=(),
    )
    with pytest.raises(PanelNotShareableError, match="denominator"):
        scan_int64_fit(build)


def test_a_non_exact_cell_is_refused() -> None:
    """A float is not an exact rational and is refused (never coerced to one)."""
    from aiquant.search.dsl import Panel

    build = PanelBuild(
        panel=Panel(
            decisions=("2026-03-05T00:00:00Z",),
            assets=("A",),
            columns=(("close", ((1.5,),)),),  # type: ignore[arg-type]
        ),
        days=("2026-03-05",),
        assets=("A",),
        membership={},
        read_days=(),
    )
    with pytest.raises(PanelNotShareableError, match="float"):
        scan_int64_fit(build)


def test_the_chunk_plan_is_contiguous_and_covers_every_row() -> None:
    """Chunks tile ``[0, rows)`` in order; sizes differ by at most one; warm-up is bounded."""
    plan = plan_chunks(10, 3, lookback_days=4)
    assert [chunk.index for chunk in plan] == [0, 1, 2]
    assert [chunk.start for chunk in plan] == [0, 4, 7]
    assert [chunk.stop for chunk in plan] == [4, 7, 10]
    assert [chunk.read_start for chunk in plan] == [0, 0, 2]
    covered = [row for chunk in plan for row in range(chunk.start, chunk.stop)]
    assert covered == list(range(10))
    for chunk in plan:
        assert chunk.start - chunk.read_start <= 5
        assert chunk.warmup_rows == min(5, chunk.start)
    # a count above the row count is clamped: no empty chunk, every row once
    assert len(plan_chunks(3, 9, 0)) == 3
    with pytest.raises(ValueError, match="at least one chunk"):
        plan_chunks(10, 0, 1)
    with pytest.raises(ValueError, match="at least one row"):
        plan_chunks(0, 1, 1)


@pytest.mark.parametrize("source", PROGRAMS)
@pytest.mark.parametrize("chunks", [2, 3, 5])
def test_chunked_rows_equal_the_serial_arrays(
    build: PanelBuild, shared: SharedPanel, source: str, chunks: int
) -> None:
    """At every chunk count the score, mask and ordering arrays are the serial arrays exactly."""
    program = compile_source(source, limits=load_limits())
    score = program.expression("score")
    mask = program.expression("mask")
    assert score is not None
    serial = score_rows(score, build, mask=mask, parameters={})
    chunked = chunked_score_rows(
        ref=shared.ref,
        chunks=chunks,
        lookback_days=program.max_lookback_days,
        score=score,
        mask=mask,
        operand=ordering_operand(score),
        parameters={},
    )
    assert chunked.score == serial.score
    assert chunked.mask == serial.mask
    assert chunked.operand == serial.operand


def test_a_chunk_boundary_derives_the_return_from_real_history(
    build: PanelBuild, shared: SharedPanel
) -> None:
    """The lookback includes the previous close: a lag at a boundary is not ``pre_listing``.

    ``lag(ret_1d, n)`` reads the derived return ``n`` rows back; the ``+1`` warm-up row is what
    puts that return's own previous close inside the slice. The serial array is the authority.
    """
    program = compile_source("score: lag(ret_1d, 4)", limits=load_limits())
    score = program.expression("score")
    assert score is not None
    serial = score_rows(score, build, parameters={})
    for chunks in (2, 3):
        chunked = chunked_score_rows(
            ref=shared.ref,
            chunks=chunks,
            lookback_days=program.max_lookback_days,
            score=score,
            mask=None,
            operand=None,
            parameters={},
        )
        assert chunked.score == serial.score
        # every chunk's first returned row is the global row it claims to be (the warm-up rows are
        # discarded, never shifted into the result)
        assert chunked.score is not None
        for chunk in plan_chunks(shared.ref.row_count, chunks, program.max_lookback_days):
            assert chunked.score[chunk.start] == serial.score[chunk.start]


def test_evaluate_trial_at_one_chunk_is_the_serial_path() -> None:
    """``day_chunks = 1`` (or no shared panel) is byte-identical: same result hash."""
    world = fixture_world()
    panel = build_decision_panel(world)
    program = compile_source(BLOCK, limits=load_limits())
    shared = SharedPanel.from_build(panel)
    try:
        serial = evaluate_trial(
            EvaluationRequest(
                program=program,
                portfolio=frozen_portfolio_specification(),
                world=world,
                decision_days=DAYS,
                return_days=DAYS,
                cost_model=evaluation_cost_model(),
                panel=panel,
                declared_parameters=DECLARED,
            )
        )
        one = evaluate_trial(
            EvaluationRequest(
                program=program,
                portfolio=frozen_portfolio_specification(),
                world=world,
                decision_days=DAYS,
                return_days=DAYS,
                cost_model=evaluation_cost_model(),
                panel=panel,
                declared_parameters=DECLARED,
                shared_panel=shared.ref,
                day_chunks=1,
            )
        )
        assert serial.result.result_hash() == one.result.result_hash()
    finally:
        shared.close()


@pytest.mark.parametrize("chunks", [2, 3, 4, 8])
def test_evaluate_trial_at_several_chunks_is_byte_identical(chunks: int) -> None:
    """A chunked evaluation hashes exactly like the serial one (spawned workers included)."""
    world = fixture_world()
    panel = build_decision_panel(world)
    program = compile_source(BLOCK, limits=load_limits())
    shared = SharedPanel.from_build(panel)
    try:
        request = EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=DAYS,
            return_days=DAYS,
            cost_model=evaluation_cost_model(),
            panel=panel,
            declared_parameters=DECLARED,
        )
        serial = evaluate_trial(request)
        chunked = evaluate_trial(
            dataclasses.replace(request, shared_panel=shared.ref, day_chunks=chunks)
        )
        assert chunked.result.result_hash() == serial.result.result_hash()
        assert chunked.result.series == serial.result.series
        assert chunked.result.day_records == serial.result.day_records
        assert chunked.result.ic == serial.result.ic
    finally:
        shared.close()


def test_the_chunked_cache_hit_serves_the_stored_score_and_recomputes_the_mask() -> None:
    """A cache hit is chunked too: the stored score array is served, mask/operand are recomputed.

    The result is the serial path's: the cache is an optimisation of the same computation, so the
    hit and the miss (and the serial run with no cache) hash identically.
    """
    world = fixture_world()
    panel = build_decision_panel(world)
    program = compile_source(BLOCK, limits=load_limits())
    shared = SharedPanel.from_build(panel)
    try:
        request = EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=DAYS,
            return_days=DAYS,
            cost_model=evaluation_cost_model(),
            panel=panel,
            declared_parameters=DECLARED,
        )
        serial = evaluate_trial(dataclasses.replace(request, cache=FeatureCache(fixture_context())))
        chunk_cache = FeatureCache(fixture_context())
        miss = evaluate_trial(
            dataclasses.replace(request, cache=chunk_cache, shared_panel=shared.ref, day_chunks=2)
        )
        hit = evaluate_trial(
            dataclasses.replace(request, cache=chunk_cache, shared_panel=shared.ref, day_chunks=2)
        )
        assert serial.cache_hit is False
        assert miss.cache_hit is False
        assert hit.cache_hit is True
        assert hit.result.result_hash() == miss.result.result_hash()
        assert hit.result.result_hash() == serial.result.result_hash()
    finally:
        shared.close()


def test_a_mismatched_shared_panel_is_refused(build: PanelBuild, shared: SharedPanel) -> None:
    """A ref whose days are not this build's refuses before a worker reads a cell."""
    world = fixture_world()
    program = compile_source(BLOCK, limits=load_limits())
    wrong: SharedPanelRef = dataclasses.replace(
        shared.ref, days=("1999-01-01", *shared.ref.days[1:])
    )
    request = EvaluationRequest(
        program=program,
        portfolio=frozen_portfolio_specification(),
        world=world,
        decision_days=DAYS,
        return_days=DAYS,
        cost_model=evaluation_cost_model(),
        panel=build,
        declared_parameters=DECLARED,
        shared_panel=wrong,
        day_chunks=2,
    )
    with pytest.raises(EvaluationInputError, match="days or assets"):
        evaluate_trial(request)


def test_a_chunk_plan_without_a_shared_panel_is_refused() -> None:
    """A count above one without the panel the workers attach to refuses (never a silent serial)."""
    world = fixture_world()
    program = compile_source(BLOCK, limits=load_limits())
    request = EvaluationRequest(
        program=program,
        portfolio=frozen_portfolio_specification(),
        world=world,
        decision_days=DAYS,
        return_days=DAYS,
        cost_model=evaluation_cost_model(),
        declared_parameters=DECLARED,
        day_chunks=2,
    )
    with pytest.raises(EvaluationInputError, match="shared panel"):
        evaluate_trial(request)


def test_day_chunks_below_one_is_refused() -> None:
    """A chunk plan is at least one chunk."""
    world = fixture_world()
    program = compile_source(BLOCK, limits=load_limits())
    request = EvaluationRequest(
        program=program,
        portfolio=frozen_portfolio_specification(),
        world=world,
        decision_days=DAYS,
        return_days=DAYS,
        cost_model=evaluation_cost_model(),
        declared_parameters=DECLARED,
        day_chunks=0,
    )
    with pytest.raises(EvaluationInputError, match="at least one chunk"):
        evaluate_trial(request)


def test_a_missing_reason_survives_the_shared_representation(build: PanelBuild) -> None:
    """Every missing cell's [G p.7] reason is the one the builder wrote (no invented code)."""
    shared = SharedPanel.from_build(build)
    try:
        view = SharedPanelView(shared.ref, first_row=0, last_row=shared.ref.row_count)
        try:
            for name, rows in build.panel.columns:
                got = view.field_values(name)
                for row_index, row in enumerate(rows):
                    for asset_index, cell in enumerate(row):
                        if isinstance(cell, Missing):
                            assert isinstance(got[row_index][asset_index], Missing)
                            assert got[row_index][asset_index].reason == cell.reason  # type: ignore[union-attr]
        finally:
            view.close()
    finally:
        shared.close()


def test_the_context_is_the_fixture_worlds_own() -> None:
    """The fixture context is the discovery region the walk is gated by (a sanity pin)."""
    assert fixture_context().declared_region.value == "discovery"
    assert DAYS[0] == "2026-03-05"
