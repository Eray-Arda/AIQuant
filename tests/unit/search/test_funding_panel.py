"""The funding panel: the two columns, the vocabulary and the full-path funding family.

Design: ``specs/funding_panel_design.md``. The change carries the two columns the reference engine
already reads (``funding_rate``: the completed prior day's exact settlement sum, PD19;
``ret_1d``: ``close(t)/close(t-1) - 1``, exact), publishes them with the windowed fields
(``past_funding_sum``/``volatility``) so the pipeline's availability screen admits the funding
family ([G p.29]), and keeps every missing cell a typed reason ([G p.7]).

The value checks are hand-derivable from the fixture tables, never from the engine's own output:

* the C3 fixture's AAAUSDT settlements on 2026-03-05 are ``0, 1/10000, 1/10000`` (sum
  ``1/5000``); DDDUSDT's are ``0, -1/5000, 1/10000`` (sum ``-1/10000``). The panel row of the
  2026-03-06 decision carries 2026-03-05's sums.
* the W-FR friction world declares ``f = 1/10000`` at all three settlements of every day from tape
  day 1, so the 2026-09-09 decision's ``past_funding_sum(days=7)`` is
  ``7 days * 3 settlements * 1/10000 = 21/10000``.
* the C3 closes are ``100, 102, 104, 106, 108, 110, ...`` for AAAUSDT: the 2026-03-08 decision's
  ``volatility(days=2)`` is the sample sd of ``110/108 - 1`` and ``112/110 - 1``, i.e.
  ``ExactRoot(radicand=1/(2*2970**2))``.
"""

from __future__ import annotations

import csv
import json
from fractions import Fraction
from pathlib import Path
from typing import Any

import eval_support
import pytest

from aiquant.holdout.seal import AccessContext, Region, SealedAccessError
from aiquant.nulls.worlds.common import synthetic_calendar
from aiquant.nulls.worlds.friction import FRICTION_RATE_F, friction_world
from aiquant.nulls.worlds.planted import planted_edge_world
from aiquant.nulls.worlds.zero_edge import zero_edge_world
from aiquant.search.dsl import (
    Missing,
    MissingMarker,
    MissingReason,
    compile_source,
    derive_returns,
    load_limits,
)
from aiquant.search.dsl.library import ExactRoot
from aiquant.search.eval import (
    EvaluationRequest,
    evaluate_trial,
    evaluation_cost_model,
    frozen_portfolio_specification,
    load_world_tables,
)
from aiquant.search.eval.features import (
    PANEL_COLUMNS,
    PANEL_FIELDS,
    PanelBuild,
    build_decision_panel,
)
from aiquant.search.eval.panelcache import PANEL_CACHE_VERSION, PanelCache, panel_key
from aiquant.search.eval.scores import score_rows
from aiquant.search.eval.world import WorldTables
from aiquant.search.proposer.prompt import ProposalLimits

C3 = eval_support.C3_FIXTURE_DIR
#: The C3 fixture's instruments, in the panel's sorted order. ``FFFUSDT`` is the gate-only ledger
#: instrument: it carries no daily bar and no funding settlement, so every funding cell is
#: ``pre_listing`` and it is never in the eligible cross-section.
C3_ASSETS = (
    "binance_usdm:AAAUSDT",
    "binance_usdm:BBBUSDT",
    "binance_usdm:CCCUSDT",
    "binance_usdm:DDDUSDT",
    "binance_usdm:EEEUSDT",
    "binance_usdm:FFFUSDT",
)
#: The instruments the funding table and the daily tape carry (``FFFUSDT`` carries neither).
C3_TAPE_ASSETS = C3_ASSETS[:5]
#: 2026-03-05's realized settlement sums, hand-derived from `tests/fixtures/hand/c3/funding.csv`.
C3_FUNDING_2026_03_05 = {
    "binance_usdm:AAAUSDT": Fraction(1, 5000),
    "binance_usdm:BBBUSDT": Fraction(1, 5000),
    "binance_usdm:CCCUSDT": Fraction(3, 20000),
    "binance_usdm:DDDUSDT": Fraction(-1, 10000),
    "binance_usdm:EEEUSDT": Fraction(1, 5000),
}


@pytest.fixture(scope="module")
def world() -> WorldTables:
    """The C3 hand fixture's world."""
    return eval_support.fixture_world()


@pytest.fixture(scope="module")
def build(world: WorldTables) -> PanelBuild:
    """The C3 fixture's decision panel (one row per fixture day)."""
    return build_decision_panel(world)


def _column(build: PanelBuild, name: str) -> tuple[tuple[Any, ...], ...]:
    """One panel column, in panel-row order."""
    for column, rows in build.panel.columns:
        if column == name:
            return rows
    raise KeyError(name)


# --------------------------------------------------------------------- the two new columns
def test_the_panel_carries_the_declared_columns_and_the_readable_vocabulary(
    build: PanelBuild,
) -> None:
    """The physical columns are PANEL_COLUMNS; the published vocabulary adds the windowed fields."""
    assert PANEL_COLUMNS == ("close", "eligible", "quote_volume", "funding_rate", "ret_1d")
    assert (*PANEL_COLUMNS, "past_funding_sum", "volatility") == PANEL_FIELDS
    assert tuple(name for name, _rows in build.panel.columns) == PANEL_COLUMNS


def test_the_funding_column_is_the_completed_prior_days_exact_settlement_sum(
    build: PanelBuild,
) -> None:
    """2026-03-06's decision carries 2026-03-05's settlements, exactly, per instrument."""
    funding = _column(build, "funding_rate")
    assert build.assets == C3_ASSETS
    row = build.row_index("2026-03-06")
    assert tuple(funding[row]) == (
        *(C3_FUNDING_2026_03_05[asset] for asset in C3_TAPE_ASSETS),
        Missing(MissingReason.PRE_LISTING),
    )
    # the 2026-03-05 decision's own cell reads 2026-03-04, which the fixture's funding table does
    # not carry: an in-life hole is ``outage``, never a zero.
    earlier = funding[build.row_index("2026-03-05")]
    assert all(
        earlier[index] == Missing(MissingReason.OUTAGE) for index in range(len(C3_TAPE_ASSETS))
    )
    assert earlier[len(C3_TAPE_ASSETS)] == Missing(MissingReason.PRE_LISTING)
    # the panel's first row (2026-03-01) has no prior completed day inside the world: pre_listing.
    first = funding[0]
    assert all(
        isinstance(cell, Missing) and cell.reason is MissingReason.PRE_LISTING for cell in first
    )


def test_the_funding_reasons_are_derived_from_the_worlds_own_tables(world: WorldTables) -> None:
    """pre_listing / outage / terminated, each from the instrument's bar (or funding) span."""
    before = world.funding_day_cells("2026-02-28")  # before the first derived daily bar
    assert {cell.reason for cell in before.values() if isinstance(cell, Missing)} == {
        MissingReason.PRE_LISTING
    }
    in_life = world.funding_day_cells("2026-03-04")  # inside the tape life, no settlement row
    assert all(in_life[asset] == Missing(MissingReason.OUTAGE) for asset in C3_TAPE_ASSETS)
    assert in_life["binance_usdm:FFFUSDT"] == Missing(MissingReason.PRE_LISTING)
    after = world.funding_day_cells("2026-03-10")  # after the last derived daily bar
    assert all(after[asset] == Missing(MissingReason.TERMINATED) for asset in C3_TAPE_ASSETS)
    assert after["binance_usdm:FFFUSDT"] == Missing(MissingReason.PRE_LISTING)
    present = world.funding_day_cells("2026-03-05")
    assert {asset: present[asset] for asset in C3_TAPE_ASSETS} == C3_FUNDING_2026_03_05
    assert present["binance_usdm:FFFUSDT"] == Missing(MissingReason.PRE_LISTING)
    with pytest.raises(SealedAccessError):
        world.funding_day_cells("2027-05-01")  # outside the declared discovery region


def test_the_ret_1d_column_is_the_engines_own_derivation(build: PanelBuild) -> None:
    """The stored ``ret_1d`` is ``derive_returns(close)`` — one implementation, one value."""
    close_rows = _column(build, "close")
    assert _column(build, "ret_1d") == derive_returns(close_rows)
    assert build.panel.field_values("ret_1d") == derive_returns(close_rows)
    # row 0 is pre_listing; the 2026-03-07 decision's return is close(03-06)/close(03-05) - 1.
    assert all(
        isinstance(cell, Missing) and cell.reason is MissingReason.PRE_LISTING
        for cell in _column(build, "ret_1d")[0]
    )
    returns = _column(build, "ret_1d")[build.row_index("2026-03-07")]
    assert returns[0] == Fraction(110, 108) - 1
    assert returns[1] == Fraction(107, 106) - 1


def test_a_missing_close_propagates_its_own_reason_into_ret_1d() -> None:
    """A missing operand is never zero (PD44): the derived cell carries the operand's reason."""
    missing = Missing(MissingReason.OUTAGE)
    rows = derive_returns(
        (
            (Fraction(100), Fraction(100)),
            (Fraction(101), missing),
            (Fraction(102), Fraction(102)),
        )
    )
    assert rows[0] == (Missing(MissingReason.PRE_LISTING), Missing(MissingReason.PRE_LISTING))
    assert rows[1] == (Fraction(101, 100) - 1, Missing(MissingReason.OUTAGE))
    # the prior close is still missing, so the next return propagates that reason too (PD44).
    assert rows[2] == (Fraction(102, 101) - 1, Missing(MissingReason.OUTAGE))


# ------------------------------------------------------------------ the panel cache (identity)
def test_the_panel_cache_version_is_v2_and_round_trips_the_new_columns(
    world: WorldTables, build: PanelBuild, tmp_path: Path
) -> None:
    """The builder's conventions changed, so the version moved and the payload carries the columns.

    A warm cache is the builder's own output (a hit is byte-identical to a cold build); a document
    written under v1 would never be addressed, because the version participates in the key.
    """
    assert PANEL_CACHE_VERSION == "p2panel:v2"
    cache = PanelCache(cache_dir=tmp_path)
    cold = cache.load_or_build(world)
    assert cache.misses == 1
    assert cache.hits == 0
    assert tuple(name for name, _rows in cold.panel.columns) == PANEL_COLUMNS
    warm_cache = PanelCache(cache_dir=tmp_path)
    warm = warm_cache.load_or_build(world)
    assert warm_cache.hits == 1
    assert warm_cache.misses == 0
    assert tuple(name for name, _rows in warm.panel.columns) == PANEL_COLUMNS
    for name in PANEL_COLUMNS:
        assert _column(warm, name) == _column(cold, name)
    document = json.loads((tmp_path / f"{panel_key(world)}.panel.json").read_text("ascii"))
    assert document["version"] == PANEL_CACHE_VERSION
    assert {name for name, _rows in document["payload"]["columns"]} == set(PANEL_COLUMNS)
    assert warm.days == build.days


# --------------------------------------------------------------------------- the vocabulary
def test_the_request_publishes_the_funding_vocabulary() -> None:
    """`from_spec` publishes PANEL_FIELDS; the request schema is untouched (v2)."""
    from proposer_support import frozen_fixture_spec, proposal_limits

    limits = ProposalLimits.from_spec(frozen_fixture_spec())
    assert tuple(limits.readable_fields) == PANEL_FIELDS
    assert proposal_limits().readable_fields == PANEL_FIELDS
    assert "funding_rate" in limits.readable_fields
    assert "ret_1d" in limits.readable_fields
    assert "past_funding_sum" in limits.readable_fields
    assert "volatility" in limits.readable_fields


# ----------------------------------------------------------------------- the full path (C3)
def _compile(source: str) -> Any:
    """Compile one source under the frozen limits (the real compiler, never a shortcut)."""
    return compile_source(source, limits=load_limits())


def _walk_with_mask(program: Any, world: WorldTables) -> Any:
    """One C3 fixture walk under its declared decision days."""
    return eval_support.walk(program, world)


def test_the_past_funding_sum_program_runs_the_full_path_with_hand_checked_values(
    world: WorldTables, build: PanelBuild
) -> None:
    """parse -> compile -> evaluate, and the score array is the hand-derived funding sums.

    ``past_funding_sum(days=2)`` at the 2026-03-07 decision sums the 2026-03-05 and 2026-03-06
    cells: AAAUSDT ``1/5000 + 1/5000 = 1/2500``; DDDUSDT ``-1/10000 + -1/10000 = -1/5000``.
    """
    program = _compile(
        "strategy: funding_carry_v1\n"
        "score: rank(past_funding_sum(days=2d))\n"
        "mask: eligible\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n"
    )
    rows = score_rows(program.expression("score"), build, mask=program.expression("mask"))
    score = rows.score[build.row_index("2026-03-07")]
    # the rank operator's own ordering is by the operand: recompute the operand's exact sums.
    operand = program.expression("score").args[0]
    operand_rows = score_rows(operand, build).score[build.row_index("2026-03-07")]
    by_asset = dict(zip(C3_ASSETS, operand_rows, strict=True))
    assert by_asset["binance_usdm:AAAUSDT"] == Fraction(1, 2500)
    assert by_asset["binance_usdm:DDDUSDT"] == Fraction(-1, 5000)
    assert by_asset["binance_usdm:FFFUSDT"] == Missing(MissingReason.PRE_LISTING)
    # rank over the five eligible values: ascending positions / (count - 1); the gate-only
    # instrument is out of the cross-section with the marker reason.
    eligible_scores = [cell for index, cell in enumerate(score) if index < len(C3_TAPE_ASSETS)]
    assert sorted(eligible_scores) == [
        Fraction(0),
        Fraction(1, 4),
        Fraction(1, 2),
        Fraction(3, 4),
        Fraction(1),
    ]
    assert score[len(C3_TAPE_ASSETS)] == Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE)
    # the mask is the eligible column, evaluated cell by cell (the gate-only name is excluded).
    assert rows.mask[build.row_index("2026-03-07")] == (*((True,) * 5), False)

    outcome = _walk_with_mask(program, world)
    assert outcome.result.series.days == eval_support.DAYS
    assert outcome.result.program_canonical_hash == program.canonical_hash


def test_the_volatility_program_runs_the_full_path_with_an_exact_hand_checked_value(
    world: WorldTables, build: PanelBuild
) -> None:
    """``volatility(days=2)`` at the 2026-03-08 decision is the sample sd of two exact returns."""
    program = _compile(
        "strategy: vol_v1\n"
        "score: volatility(days=2d)\n"
        "mask: eligible\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n"
    )
    rows = score_rows(program.expression("score"), build, mask=program.expression("mask"))
    value = rows.score[build.row_index("2026-03-08")][0]
    # AAAUSDT closes 108, 110, 112 at 03-05, 03-06, 03-07: the returns are 110/108-1 and
    # 112/110-1; for two values the sample sd is |x - y| / sqrt(2) = (1/2970) / sqrt(2).
    assert isinstance(value, ExactRoot)
    assert not value.negative
    assert value.radicand == Fraction(1, 2 * 2970**2)
    outcome = _walk_with_mask(program, world)
    assert outcome.result.series.days == eval_support.DAYS


# ------------------------------------------------------- the null/planted worlds carry the columns
def _world_from_tables(tables: Any, root: Path) -> WorldTables:
    """Write a C5 world's tables through the real writer and read them back under a context."""
    tables.write(root)
    context = AccessContext.for_evaluator(
        synthetic_calendar(None), declared_region=Region.DISCOVERY
    )
    return load_world_tables(root, context=context)


@pytest.mark.parametrize(
    "world_factory",
    [zero_edge_world, lambda: planted_edge_world(Fraction(1, 100))],
    ids=["W-ZE", "W-PE"],
)
def test_the_null_and_planted_worlds_panels_carry_the_columns(
    world_factory: Any, tmp_path: Path
) -> None:
    """The C5 null/planted worlds build the columns; a declared 0 is a value, not Missing.

    Both worlds declare ``funding_interval_hours = 8`` and a settlement rate of exactly zero, so a
    present day is the exact rational ``0`` — distinguishable from a missing cell by type, never
    conflated ([G p.7]: a zero is a value, not an absence).
    """
    world = _world_from_tables(world_factory().tables(), tmp_path / "world")
    build = build_decision_panel(world)
    assert tuple(name for name, _rows in build.panel.columns) == PANEL_COLUMNS
    funding = _column(build, "funding_rate")
    exact_zeros = [cell for row in funding for cell in row if isinstance(cell, Fraction)]
    assert exact_zeros, "the declared zero-rate settlements must appear as values"
    assert all(cell == Fraction(0) for cell in exact_zeros)
    assert any(
        isinstance(cell, Missing) and cell.reason is MissingReason.PRE_LISTING
        for row in funding
        for cell in row
    ), "the days before the funding tape begins must be Missing, not zero"


# ------------------------------------------------------------- the full path (W-FR, days=7)
def _friction_world(tmp_path: Path) -> WorldTables:
    """The W-FR economic-friction world written through the real table writer and read back."""
    return _world_from_tables(friction_world().tables(), tmp_path / "friction-world")


def test_the_seven_day_funding_window_is_exact_on_the_friction_world(tmp_path: Path) -> None:
    """The C5 funding-friction world's panel carries the columns; days=7 is 21 * 1 bp.

    The synthetic funding table starts at tape day 1 (three settlements a day, every day). At the
    last decision (tape day 8) the window's seven cells are tape days 1..7; at tape day 7 the window
    includes tape day 0, which the funding table does not carry — an in-life hole, ``outage``.
    """
    world = _friction_world(tmp_path)
    build = build_decision_panel(world)
    program = _compile(
        "strategy: carry_v1\n"
        "score: rank(past_funding_sum(days=7d))\n"
        "mask: eligible\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n"
    )
    score_expr = program.expression("score")
    assert score_expr is not None
    operand = score_expr.args[0]
    operand_rows = score_rows(operand, build).score
    last = build.row_index("2026-09-09")
    assert tuple(operand_rows[last]) == (7 * 3 * FRICTION_RATE_F,) * 4
    assert Fraction(21, 10_000) == 7 * 3 * FRICTION_RATE_F
    earlier = build.row_index("2026-09-08")
    assert all(
        isinstance(cell, Missing) and cell.reason is MissingReason.OUTAGE
        for cell in operand_rows[earlier]
    )
    first_decision = build.row_index("2026-09-06")
    assert all(
        isinstance(cell, Missing) and cell.reason is MissingReason.PRE_LISTING
        for cell in operand_rows[first_decision]
    )

    decisions = ("2026-09-06", "2026-09-07", "2026-09-08", "2026-09-09")
    outcome = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=decisions,
            return_days=decisions,
            cost_model=evaluation_cost_model(),
            panel=build,
        )
    )
    assert outcome.result.series.days == decisions
    assert outcome.result.program_canonical_hash == program.canonical_hash


# ---------------------------------------------------------------- the funding table's schema
def test_the_funding_table_headers_are_the_declared_contract() -> None:
    """The loader reads exactly the five release tables' declared funding header."""
    with (C3 / "funding.csv").open(newline="", encoding="utf-8") as handle:
        header = next(csv.reader(handle))
    assert header == [
        "instrument_id",
        "calc_time",
        "funding_interval_hours",
        "rate",
        "settlement_mark",
        "settlement_mark_alternative_d86",
    ]
