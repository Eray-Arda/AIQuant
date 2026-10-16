"""The evaluator's public entry point: one trial from a compiled object and declared inputs.

Design: ``specs/c3_design.md`` section 3. The stages run in the frozen order: accept the compiled
object and the frozen portfolio specification, read the world through the region-named readers,
build and cache-key the features, score them with the compiled expression, construct the frozen
book, fill it at the PD20/D83 instant, charge the PD10 costs and the D98 funding, and produce the
daily series, the summary, the optional packet and the IC diagnostics.

Nothing else is accepted: a raw string, a parsed AST or a portfolio rule that is not the frozen one
refuses before any data is read (`[G p.27]`), and a cache whose key does not describe this run's
inputs refuses visibly ([G p.7]).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from aiquant.crypto.ledger.costs import CostModel
from aiquant.holdout.seal import Region
from aiquant.search.dsl import (
    CompiledProgram,
    Expr,
    TypedNode,
    accept_for_evaluation,
    canonical_expression,
)
from aiquant.search.eval.account import run_account
from aiquant.search.eval.errors import EvaluationInputError
from aiquant.search.eval.features import (
    FeatureCache,
    PanelBuild,
    build_decision_panel,
    score_key_request,
)
from aiquant.search.eval.ic import ic_series
from aiquant.search.eval.packet import SummaryMoments, materialize_packet, summarise
from aiquant.search.eval.portfolio import (
    FrozenPortfolioSpec,
    Legs,
    legs_of,
    require_frozen_portfolio,
    require_frozen_program_block,
)
from aiquant.search.eval.result import TrialResult, TrialSeries
from aiquant.search.eval.scores import (
    auxiliary_rows,
    decision_scores_from_rows,
    score_rows,
)
from aiquant.search.eval.world import WorldTables

__all__ = ["EvaluationOutcome", "EvaluationRequest", "evaluate_trial"]


def _spec_block_for_keys() -> Mapping[str, str]:
    """The frozen parameter block a cache key's ``spec`` component digests.

    The block is the fixture's own declared parameter table (R18): the values the run's parameters
    are (cash buffer, cost bp, caps, lot step, minimum notional, starting equity and the declared
    split). It is a constant of the construction, not a runtime argument, so a spec change is a code
    change with a new digest.
    """
    return {
        "cash_buffer": "0.02",
        "cost_bp_per_side": "10",
        "gross_limit": "0.98",
        "instrument_weight_max": "0.10",
        "leg_rule": "floor(N/5)",
        "leg_weight_max": "0.5",
        "lot_step": "0.001",
        "max_contracts": "50",
        "min_notional": "10",
        "split": "discovery",
        "starting_equity": "100000",
    }


@dataclass(frozen=True, slots=True)
class EvaluationRequest:
    """Everything one evaluation is a pure function of.

    The evaluator takes no other input: the compiled program, the frozen portfolio object, the
    loaded world (whose own access context carries the declared region), the decision and return
    days, the cost model, the cost scenario and the feature cache. The cost model is a **required
    declared input** - the pipeline performs no file IO (design section 12.1), so a caller names the
    frozen model it means (``evaluation_cost_model()`` is the declared-input loader) instead of the
    pipeline silently reading ``specs/crypto_spec.yaml`` from disk.
    """

    program: object
    portfolio: object
    world: WorldTables
    decision_days: tuple[str, ...]
    cost_model: CostModel
    return_days: tuple[str, ...] | None = None
    cost_multiplier: int = 1
    cache: FeatureCache | None = None
    materialize_packet_at: str | None = None
    label_horizon_days: int = 1
    #: A prebuilt decision panel for this world (the campaign-level cache of a candidate-independent
    #: primitive, ``panelcache.PanelCache``). ``None`` builds it here, as the certified path always
    #: did; a supplied panel is used verbatim, so a caller that can prove the world identity reuses
    #: one build across every candidate and every campaign on the same world.
    panel: PanelBuild | None = None


@dataclass(frozen=True, slots=True)
class EvaluationOutcome:
    """A completed evaluation: the result and the objects a caller may want to inspect."""

    result: TrialResult
    legs: tuple[Legs, ...]
    cache_key: str | None
    cache_hit: bool
    summary: SummaryMoments


def evaluate_trial(request: EvaluationRequest) -> EvaluationOutcome:
    """Run one trial end to end and return its result.

    Raises:
        UncompiledExpressionError: the program is not a compiled object (``UNCOMPILED_EXPRESSION``).
        PortfolioRuleNotFrozenError: the portfolio object, or the program's declared block values,
            are not the frozen specification (``PORTFOLIO_RULE_NOT_FROZEN``).
        StaleFeatureCacheError: the feature cache cannot serve this request's key.
        SealedAccessError: a read lies outside the world's declared region.
        MissingObservationError: a required observation is absent (never valued at zero).
    """
    program: CompiledProgram = accept_for_evaluation(request.program)
    spec: FrozenPortfolioSpec = require_frozen_portfolio(request.portfolio)
    require_frozen_program_block(program, spec)
    if not request.decision_days:
        raise EvaluationInputError("an evaluation needs at least one decision day")
    return_days = request.return_days or request.decision_days
    if len(return_days) != len(request.decision_days):
        raise EvaluationInputError(
            f"{len(request.decision_days)} decisions but {len(return_days)} return days"
        )
    build = request.panel if request.panel is not None else build_decision_panel(request.world)
    score_expr = program.expression("score")
    mask_expr = program.expression("mask")
    if score_expr is None:  # pragma: no cover - a strategy block always declares a score
        raise EvaluationInputError("the compiled program declares no score expression")
    cache_key: str | None = None
    cache_hit = False
    rows = None
    cache = request.cache
    if cache is not None:
        node = _score_node(program)
        key_request = score_key_request(
            request.world,
            program_hash=program.canonical_hash,
            canonical_node=node.canonical,
            required_history_days=node.required_history_window_days,
            resolved_universe=node.universe,
            operator_set=program.compiler_version,
            split=request.world.context.declared_region.value,
            spec_block=_spec_block_for_keys(),
        )
        lookup = cache.lookup(key_request, row_days=build.days)
        cache_key = lookup.key
        if lookup.hit and lookup.values is not None:
            cache_hit = True
            # a hit serves the score node's own array; the mask and the ordering operand are
            # different nodes and are evaluated every run, so a hit cannot apply a stale mask
            mask_rows_hit, operand_rows_hit = auxiliary_rows(score_expr, build, mask=mask_expr)
            scores = decision_scores_from_rows(
                lookup.values,
                operand_rows=operand_rows_hit,
                mask_rows=mask_rows_hit,
                build=build,
                decisions=request.decision_days,
            )
        else:
            rows = score_rows(score_expr, build, mask=mask_expr)
            cache.store(key_request, rows.score, row_days=build.days)
            scores = decision_scores_from_rows(
                rows.score,
                operand_rows=rows.operand,
                mask_rows=rows.mask,
                build=build,
                decisions=request.decision_days,
            )
    else:
        rows = score_rows(score_expr, build, mask=mask_expr)
        scores = decision_scores_from_rows(
            rows.score,
            operand_rows=rows.operand,
            mask_rows=rows.mask,
            build=build,
            decisions=request.decision_days,
        )
    legs = tuple(legs_of(decision, spec) for decision in scores)
    month = request.world.terms(_first_instrument(request.world))
    run = run_account(
        request.world,
        legs_by_decision=legs,
        return_days=return_days,
        starting_equity=spec.starting_equity,
        cost_model=request.cost_model,
        min_notional=month.min_notional,
        cost_multiplier=request.cost_multiplier,
    )
    summary = summarise(run)
    packet = (
        None
        if request.materialize_packet_at is None
        else materialize_packet(run, stage=request.materialize_packet_at)
    )
    ic = ic_series(
        scores,
        world=request.world,
        score_expression=_score_text(program, score_expr),
        label_horizon_days=request.label_horizon_days,
    )
    result = TrialResult(
        program_canonical_hash=program.canonical_hash,
        region=request.world.context.declared_region.value,
        cache_key=cache_key,
        series=TrialSeries(
            days=tuple(return_days),
            starting_equity=spec.starting_equity,
            net_returns=run.net_returns,
            gross_returns=run.gross_returns,
            no_cost_returns=run.no_cost_returns,
            equity_path=run.equity_path,
            no_cost_equity_path=run.no_cost_equity_path,
        ),
        summary=summary,
        packet=packet,
        ic=ic,
        day_records=run.days,
        cost_multiplier=request.cost_multiplier,
    )
    return EvaluationOutcome(
        result=result, legs=legs, cache_key=cache_key, cache_hit=cache_hit, summary=summary
    )


def _score_node(program: CompiledProgram) -> TypedNode:
    """The compiled node whose feature array the cache keys (the score node, by canonical text).

    Raises:
        EvaluationInputError: the score's canonical text is not among the compiled nodes.
    """
    score_expr = program.expression("score")
    if score_expr is None:  # pragma: no cover - guarded by the caller
        raise EvaluationInputError("the compiled program declares no score expression")
    canonical = canonical_expression(score_expr)
    for node in program.nodes:
        if node.canonical == canonical:
            return node
    raise EvaluationInputError(
        f"the score node {canonical!r} is not in the compiled node set"
        # (the node set is the compiler's own; a mismatch means the object was rebuilt by hand)
    )


def _score_text(program: CompiledProgram, score_expr: Expr) -> str:
    """The canonical text of the score line (recorded with every IC observation).

    The canonical form, not the source spelling: an IC record names the compiled expression (the
    fixture's own ``score_expression`` field is the canonical ``days=3d`` form).
    """
    del program
    return canonical_expression(score_expr)


def _first_instrument(world: WorldTables) -> str:
    """Any declared instrument: the terms are uniform in the declared world (PD5/PD9)."""
    names = world.instrument_ids()
    if not names:
        raise EvaluationInputError("the world declares no instruments")
    return names[0]


def region_of(world: WorldTables) -> Region:
    """The world's declared region (published for a receipt or a diagnostic)."""
    return world.context.declared_region


def decimal_returns(result: TrialResult) -> tuple[str, ...]:
    """The net series as the stored decimal strings (a convenience for a caller's report)."""
    return result.series.stored_decimals("net_return")
