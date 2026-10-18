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
from fractions import Fraction
from typing import TypeAlias

from aiquant.crypto.ledger.costs import CostModel
from aiquant.holdout.seal import Region
from aiquant.search.dsl import (
    CompiledProgram,
    Expr,
    TypedNode,
    accept_for_evaluation,
    canonical_expression,
    parameter_symbols,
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
from aiquant.search.eval.panel_sharing import SharedPanelRef, chunked_score_rows
from aiquant.search.eval.portfolio import (
    FrozenPortfolioSpec,
    Legs,
    legs_of,
    require_frozen_portfolio,
    require_frozen_program_block,
)
from aiquant.search.eval.result import TrialResult, TrialSeries
from aiquant.search.eval.scores import (
    ScoreRows,
    auxiliary_rows,
    check_expression_fields,
    decision_scores_from_rows,
    ordering_operand,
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
    #: The **declared parameter table** of this evaluation (R20), exactly as the proposal declared
    #: it (``Variant.declared_parameters``): each requested tunable symbol's exact rational value.
    #: [G p.27]: "The funding cap has to be declared before evaluation" — the value is a declared
    #: input of the walk, never a panel column and never a default. Empty for a unit that reads no
    #: symbol (every 0C and certified fixture program), so the certified paths are unchanged.
    declared_parameters: tuple[tuple[str, Fraction], ...] = ()
    #: The **shared, immutable panel** the campaign published from ``panel`` (see
    #: ``panel_sharing.SharedPanel``; ``specs/shared_eval_design.md``). ``None`` is the certified
    #: serial path: the expressions are evaluated in this process exactly as before.
    shared_panel: SharedPanelRef | None = None
    #: The day-chunk plan of this evaluation: the requested contiguous chunk count. ``1`` keeps the
    #: serial ``score_rows`` path; ``> 1`` evaluates the compiled expressions over contiguous day
    #: chunks in spawned workers attached to ``shared_panel`` and concatenates their rows in
    #: order. The result is identical to the serial path (the same engine per row, the same row
    #: order); see ``panel_sharing`` for the lookback rule.
    day_chunks: int = 1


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
        EvaluationInputError: the declared parameter table cannot be bound to the compiled program
            (a declared symbol the table omits, a name declared twice, or a value that is not an
            exact rational).
    """
    program: CompiledProgram = accept_for_evaluation(request.program)
    spec: FrozenPortfolioSpec = require_frozen_portfolio(request.portfolio)
    require_frozen_program_block(program, spec)
    parameters = _declared_parameters_of(program, request.declared_parameters)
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
    chunk_plan = _chunk_plan(request, build)
    cache_key: str | None = None
    cache_hit = False
    rows = None
    # the feature-cache key is built from the compiled node's canonical text, which carries a
    # declared parameter **symbol**, never its value (CR4). A score node whose value depends on the
    # declaration is therefore not described by that key, so it is never served from (or stored
    # under) it: the array is recomputed, exactly as the mask and the ordering operand already are
    # (``auxiliary_rows``). A unit that reads no symbol keys as it always did.
    cache = request.cache if not parameter_symbols(score_expr) else None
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
            if chunk_plan is None:
                mask_rows_hit, operand_rows_hit = auxiliary_rows(
                    score_expr, build, mask=mask_expr, parameters=parameters
                )
            else:
                chunk = _chunked_rows(
                    chunk_plan,
                    program,
                    score_expr,
                    mask_expr,
                    build=build,
                    include_score=False,
                    parameters=parameters,
                )
                mask_rows_hit, operand_rows_hit = chunk.mask, chunk.operand
            scores = decision_scores_from_rows(
                lookup.values,
                operand_rows=operand_rows_hit,
                mask_rows=mask_rows_hit,
                build=build,
                decisions=request.decision_days,
            )
        else:
            rows = _rows_for(
                chunk_plan,
                program,
                score_expr,
                mask_expr,
                build=build,
                parameters=parameters,
            )
            cache.store(key_request, rows.score, row_days=build.days)
            scores = decision_scores_from_rows(
                rows.score,
                operand_rows=rows.operand,
                mask_rows=rows.mask,
                build=build,
                decisions=request.decision_days,
            )
    else:
        rows = _rows_for(
            chunk_plan,
            program,
            score_expr,
            mask_expr,
            build=build,
            parameters=parameters,
        )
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


#: One evaluation's chunk plan: the shared panel's ref and the declared chunk count.
_ChunkPlan: TypeAlias = tuple[SharedPanelRef, int]


def _chunk_plan(request: EvaluationRequest, build: PanelBuild) -> _ChunkPlan | None:
    """The validated chunk plan of one evaluation, or ``None`` for the serial path.

    The plan is the caller's declared chunk count and the shared panel's ref. A count below one is
    refused; a count above one without a shared panel is refused (the evaluator never publishes a
    panel behind the caller's back); a ref whose rows, assets, days or column set disagree with the
    built panel is refused rather than read. ``None`` (or a count of one, or a one-row panel) keeps
    the serial ``score_rows`` path exactly as it always ran.

    Raises:
        EvaluationInputError: an inconsistent plan or a ref that is not this panel.
    """
    if request.day_chunks < 1:
        raise EvaluationInputError(
            f"a day-chunk plan is at least one chunk, got {request.day_chunks}"
        )
    ref = request.shared_panel
    if ref is None:
        if request.day_chunks > 1:
            raise EvaluationInputError(
                "a day-chunk plan needs the shared panel its workers attach to; pass "
                "EvaluationRequest.shared_panel (the campaign publishes one from the built panel)"
            )
        return None
    if request.day_chunks <= 1:
        return None
    if request.panel is None:
        raise EvaluationInputError(
            "a shared panel is published from the built panel; pass EvaluationRequest.panel "
            "alongside shared_panel so the decisions, membership and days are the same build"
        )
    if ref.row_count != len(build.days) or ref.asset_count != len(build.assets):
        raise EvaluationInputError(
            f"the shared panel carries {ref.row_count} rows x {ref.asset_count} assets; this "
            f"build carries {len(build.days)} x {len(build.assets)}"
        )
    if ref.days != tuple(build.days) or ref.assets != tuple(build.assets):
        raise EvaluationInputError(
            "the shared panel's days or assets are not this build's; a worker would read another "
            "panel's cells and no value is ever taken from a mismatched panel"
        )
    columns = {column.name for column in ref.layout}
    declared = {name for name, _rows in build.panel.columns}
    if columns != declared:
        raise EvaluationInputError(
            f"the shared panel carries the columns {sorted(columns)}; this build declares "
            f"{sorted(declared)}"
        )
    chunks = min(request.day_chunks, ref.row_count)
    return None if chunks <= 1 else (ref, chunks)


def _rows_for(
    chunk_plan: _ChunkPlan | None,
    program: CompiledProgram,
    score_expr: Expr,
    mask_expr: Expr | None,
    *,
    build: PanelBuild,
    parameters: Mapping[str, Fraction],
) -> ScoreRows:
    """The score/mask/operand arrays: the serial call, or the chunked plan when one is declared."""
    if chunk_plan is None:
        return score_rows(score_expr, build, mask=mask_expr, parameters=parameters)
    return _chunked_rows(
        chunk_plan,
        program,
        score_expr,
        mask_expr,
        build=build,
        include_score=True,
        parameters=parameters,
    )


def _chunked_rows(
    chunk_plan: _ChunkPlan,
    program: CompiledProgram,
    score_expr: Expr,
    mask_expr: Expr | None,
    *,
    build: PanelBuild,
    include_score: bool,
    parameters: Mapping[str, Fraction],
) -> ScoreRows:
    """The chunked array set: workers evaluate contiguous day chunks over the shared panel.

    Every expression the serial path would field-check is checked **here, in the parent**, before a
    worker starts, so a program naming an absent column refuses with the serial path's own
    ``EvaluationInputError``. The declared lookback is the compiled program's own
    ``max_lookback_days``; each worker reads ``lookback + 1`` rows before its chunk (the extra row
    is the derived-return guard) and returns only its own rows. Concatenation in chunk order is the
    serial array (``specs/shared_eval_design.md`` §4.2).
    """
    ref, chunks = chunk_plan
    if include_score:
        check_expression_fields(score_expr, build)
    if mask_expr is not None:
        check_expression_fields(mask_expr, build)
    chunk = chunked_score_rows(
        ref=ref,
        chunks=chunks,
        lookback_days=program.max_lookback_days,
        score=score_expr if include_score else None,
        mask=mask_expr,
        operand=ordering_operand(score_expr),
        parameters=parameters,
    )
    if include_score and chunk.score is None:  # pragma: no cover - the worker returns its rows
        raise EvaluationInputError("the chunked evaluation returned no score rows")
    score_values = chunk.score if chunk.score is not None else ()
    return ScoreRows(score=score_values, mask=chunk.mask, operand=chunk.operand)


def _declared_parameters_of(
    program: CompiledProgram, declared: tuple[tuple[str, Fraction], ...]
) -> Mapping[str, Fraction]:
    """Bind one evaluation's declared parameter table to the symbols the unit reads (R20).

    The unit's own expressions are the authority on **which** symbols it reads — the parse-stage
    reading :func:`~aiquant.search.dsl.parameter_symbols` applies to every node of every compiled
    expression, exactly the classification the critic's available-input check reads
    (``dsl.unit_inputs``): a bare name outside the declared field table is a declared parameter
    symbol. The declaration is the authority on **what those symbols are worth** ([G p.27]: "The
    funding cap has to be declared before evaluation"; [G p.26]: a parameter change "must be
    traceable"). The two must agree:

    * a symbol the unit reads that the declaration omits has **no value** — the declaration is the
      only source one, and none is invented, so the evaluation refuses here rather than letting the
      engine fail on an unbound reference;
    * a name the declaration carries twice has no single value, and a declaration is never silently
      dropped or doubled (the R4/FR-2 rule), so it refuses;
    * a declared value must be an exact rational: the reference engine compares exact values and
      never floats (C2 invariant 6), so a float is refused rather than silently approximated.

    A declaration the unit does not read is accepted and has no effect: it binds no reference, so it
    changes no value, and the evaluation is not the place that polices a proposal's declaration
    hygiene (the critic reads what the source *references*; a declared name the source never uses is
    already inert there).

    The reading is deliberately the **parse-stage** symbol set and not the compiler's typed table
    (``CompiledProgram.parameters``): the two agree on every operand the type walk visits, but the
    typed walk does not visit ``clip``'s two bound arguments, so a symbol written there is counted
    by no parameter table while the engine still resolves it. Validating against the parse-stage set
    is fail-closed in that gap (an undeclared one refuses here, a declared one binds); the
    compiler's own undercount of that position is a separate, reported finding.

    Raises:
        EvaluationInputError: a symbol the unit reads is not declared, a name is declared twice, or
            a value is not an exact rational.
    """
    bound: dict[str, Fraction] = {}
    for name, value in declared:
        if name in bound:
            raise EvaluationInputError(
                f"the declared parameter table names {name!r} twice; a declaration is never "
                "silently dropped or doubled"
            )
        if not isinstance(value, Fraction):
            raise EvaluationInputError(
                f"the declared parameter {name!r} carries {value!r}, not an exact rational; the "
                "reference engine never compares a floating-point value"
            )
        bound[name] = value
    reads = {name for _key, expr in program.expressions for name in parameter_symbols(expr)}
    unbound = sorted(reads - bound.keys())
    if unbound:
        raise EvaluationInputError(
            f"the compiled program reads the declared parameter(s) {unbound}, which this "
            "evaluation does not declare; the funding cap has to be declared before evaluation "
            "([G p.27]) and is never read from the panel, defaulted or invented"
        )
    return bound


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
