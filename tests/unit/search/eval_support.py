"""The fixture-scale evaluation harness the C3/P1 unit tests share (the C6 ``support`` pattern).

``tests/unit/search/conftest.py`` makes this directory importable by name; the module holds the C3
hand fixture's own world (``tests/fixtures/hand/c3``, the five eligible instruments with distinct
volumes) under its declared discovery region, and a one-call walk of a compiled program under its
declared parameter table. Nothing here reads ``data/``, calls a provider or runs a campaign.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any

from aiquant.holdout.seal import AccessContext, Region, RegionCalendar
from aiquant.search.dsl import CompiledProgram
from aiquant.search.eval import (
    EvaluationRequest,
    FeatureCache,
    evaluate_trial,
    evaluation_cost_model,
    frozen_portfolio_specification,
    load_world_tables,
)
from aiquant.search.eval.features import PanelBuild, build_decision_panel

REPO = Path(__file__).resolve().parents[3]
C3_FIXTURE_DIR = REPO / "tests" / "fixtures" / "hand" / "c3"

#: The fixture world's decision days (the C3 fixture's own grid).
DAYS = ("2026-03-05", "2026-03-06", "2026-03-07", "2026-03-08", "2026-03-09")


def fixture_context() -> AccessContext:
    """The C3 fixture world's declared access context (2026-03 discovery)."""
    return AccessContext.for_evaluator(
        RegionCalendar(
            discovery_end="2026-12-31",
            validation_start="2027-01-01",
            validation_end="2027-03-31",
            holdout_start="2027-04-01",
            holdout_end="2028-09-30",
        ),
        declared_region=Region.DISCOVERY,
    )


def fixture_world() -> Any:
    """The C3 fixture world, gated by its declared region."""
    return load_world_tables(C3_FIXTURE_DIR, context=fixture_context())


def fixture_build(world: Any) -> PanelBuild:
    """The decision panel of a fixture world (one row per fixture day)."""
    return build_decision_panel(world)


def walk(
    program: CompiledProgram,
    world: Any,
    *,
    declared: tuple[tuple[str, Fraction], ...] = (),
    cache: FeatureCache | None = None,
) -> Any:
    """One fixture-scale walk of a compiled program under its declared parameter table."""
    return evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=world,
            decision_days=DAYS,
            return_days=DAYS,
            cost_model=evaluation_cost_model(),
            cache=cache,
            declared_parameters=declared,
        )
    )
