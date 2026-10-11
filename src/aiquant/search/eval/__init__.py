"""The deterministic evaluator ([G p.20, 27]; plan section 6 C3).

The public surface is one entry point and the objects it consumes and produces::

    from aiquant.search.eval import (
        EvaluationRequest, evaluate_trial, evaluation_cost_model, FeatureCache,
        frozen_portfolio_specification, load_world_tables,
    )

    world = load_world_tables("tests/fixtures/hand/c3", context=context)
    outcome = evaluate_trial(EvaluationRequest(
        program=program,                     # a C2 CompiledProgram (the only accepted form)
        portfolio=frozen_portfolio_specification(),
        world=world,
        decision_days=("2026-03-05", ...),
        cost_model=evaluation_cost_model(),  # a declared input: the pipeline reads no files
        cache=FeatureCache(context),         # optional; keyed by the compiled keys, region-gated
        materialize_packet_at="screened",    # the full-vs-summary split
    ))
    outcome.result.series.net_returns        # exact fractions
    outcome.result.result_hash()             # deterministic, two runs equal

Design decisions, the region discipline, the cache-key versioning and the full-vs-summary split are
frozen in ``specs/c3_design.md``; the fixture readings and values live in
``tests/fixtures/hand/c3/SCHEMA.md`` and its six YAML files.
"""

from __future__ import annotations

from aiquant.search.eval.account import AccountRun, DayRecord, run_account
from aiquant.search.eval.cachekeys import (
    CACHE_KEY_SCHEME,
    CACHE_KEY_VERSION,
    CacheKeyComponents,
    CacheKeyRequest,
    data_version_of,
    node_key_of,
    sha256_prefixed,
    spec_version_of,
    universe_version_of,
)
from aiquant.search.eval.errors import (
    EvalCode,
    EvaluationError,
    EvaluationInputError,
    MissingObservationError,
    PortfolioRuleNotFrozenError,
    StaleFeatureCacheError,
)
from aiquant.search.eval.evaluate import EvaluationOutcome, EvaluationRequest, evaluate_trial
from aiquant.search.eval.execution import (
    CostBreakdown,
    FundingCharge,
    SizedOrder,
    cost_breakdown,
    day_funding_charges,
    evaluation_cost_model,
    evaluation_risk_limits,
    size_orders,
)
from aiquant.search.eval.features import (
    CacheEntry,
    CacheLookup,
    FeatureCache,
    PanelBuild,
    build_decision_panel,
    score_key_request,
)
from aiquant.search.eval.ic import (
    NO_LABEL_REASON,
    NO_UNCERTAINTY_REASON,
    IcObservation,
    IcSeries,
    ic_series,
    spearman_rho,
)
from aiquant.search.eval.ledger_reference import (
    LedgerEvent,
    ReferenceEventLedger,
    SettlementGroup,
    funding_charge,
    walk_ledger,
)
from aiquant.search.eval.packet import (
    FULL_PACKET_REQUIRED_FROM,
    FULL_PACKET_STAGES,
    ResultPacket,
    SummaryMoments,
    autocorrelation_lag1,
    exact_twenty_sig,
    fixture_twenty_sig,
    iso_week_key,
    materialize_packet,
    significant_decimal,
    summarise,
)
from aiquant.search.eval.portfolio import (
    FrozenPortfolioSpec,
    Legs,
    TargetOrder,
    drifting_weights,
    frozen_portfolio_specification,
    legs_of,
    require_frozen_portfolio,
    require_frozen_program_block,
    risk_limits_of,
    turnover_of,
)
from aiquant.search.eval.result import (
    STORED_DECIMAL_SIGNIFICANT_DIGITS,
    TrialResult,
    TrialSeries,
    read_series,
    store_series,
)
from aiquant.search.eval.scores import (
    DecisionScores,
    ScoreCell,
    ScoreRows,
    auxiliary_rows,
    decision_scores_from_rows,
    ordering_operand,
    ranked_cross_section,
    score_decisions,
    score_rows,
)
from aiquant.search.eval.world import (
    RELEASE_FILES,
    DailyBar,
    FundingRow,
    HourlyBar,
    InstrumentTerms,
    MarkBar,
    MemberRow,
    WorldTables,
    decision_instant_text,
    fill_instant_text,
    load_world_tables,
    parse_instant_text,
    render_instant_text,
)

__all__ = [
    "CACHE_KEY_SCHEME",
    "CACHE_KEY_VERSION",
    "FULL_PACKET_REQUIRED_FROM",
    "FULL_PACKET_STAGES",
    "NO_LABEL_REASON",
    "NO_UNCERTAINTY_REASON",
    "RELEASE_FILES",
    "STORED_DECIMAL_SIGNIFICANT_DIGITS",
    "AccountRun",
    "CacheEntry",
    "CacheKeyComponents",
    "CacheKeyRequest",
    "CacheLookup",
    "CostBreakdown",
    "DailyBar",
    "DayRecord",
    "DecisionScores",
    "EvalCode",
    "EvaluationError",
    "EvaluationInputError",
    "EvaluationOutcome",
    "EvaluationRequest",
    "FeatureCache",
    "FrozenPortfolioSpec",
    "FundingCharge",
    "FundingRow",
    "HourlyBar",
    "IcObservation",
    "IcSeries",
    "InstrumentTerms",
    "LedgerEvent",
    "Legs",
    "MarkBar",
    "MemberRow",
    "MissingObservationError",
    "PanelBuild",
    "PortfolioRuleNotFrozenError",
    "ReferenceEventLedger",
    "ResultPacket",
    "ScoreCell",
    "ScoreRows",
    "SettlementGroup",
    "SizedOrder",
    "StaleFeatureCacheError",
    "SummaryMoments",
    "TargetOrder",
    "TrialResult",
    "TrialSeries",
    "WorldTables",
    "autocorrelation_lag1",
    "auxiliary_rows",
    "build_decision_panel",
    "cost_breakdown",
    "data_version_of",
    "day_funding_charges",
    "decision_instant_text",
    "decision_scores_from_rows",
    "drifting_weights",
    "evaluate_trial",
    "evaluation_cost_model",
    "evaluation_risk_limits",
    "exact_twenty_sig",
    "fill_instant_text",
    "fixture_twenty_sig",
    "frozen_portfolio_specification",
    "funding_charge",
    "ic_series",
    "iso_week_key",
    "legs_of",
    "load_world_tables",
    "materialize_packet",
    "node_key_of",
    "ordering_operand",
    "parse_instant_text",
    "ranked_cross_section",
    "read_series",
    "render_instant_text",
    "require_frozen_portfolio",
    "require_frozen_program_block",
    "risk_limits_of",
    "run_account",
    "score_decisions",
    "score_key_request",
    "score_rows",
    "sha256_prefixed",
    "significant_decimal",
    "size_orders",
    "spearman_rho",
    "spec_version_of",
    "store_series",
    "summarise",
    "turnover_of",
    "universe_version_of",
    "walk_ledger",
]
