"""The compiler: limits, the compiled object, cache keys, determinism and the refusal envelope.

The compiled object is what the C3 evaluator accepts ([G p.27] "the evaluator accepts only this
compiled object and the frozen portfolio specification"): canonical expression and hash, dependency
graph, typed nodes with units / history windows / availability rules, feature cache keys, maximum
lookback, parameter count and the validation report.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from aiquant.search.dsl import (
    COMPILER_VERSION,
    CompiledProgram,
    DslLimits,
    DslRefusalError,
    Refusal,
    RefusalCode,
    compile_source,
    load_limits,
    try_compile_source,
)

REPO = Path(__file__).resolve().parents[3]
SPEC = REPO / "specs" / "search_spec.yaml"
EXAMPLE = (
    "strategy: mom_funding_filter_v1\n"
    "score: rank(momentum(close, days=30))\n"
    "mask: eligible AND past_funding_sum(days=7) < cap\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 1.0\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs"
)


@pytest.fixture(scope="module")
def limits() -> DslLimits:
    return load_limits(SPEC)


def test_limits_come_from_the_frozen_spec(limits: DslLimits) -> None:
    """The grid, depth and parameter limits carry their spec provenance; none is hard-coded."""
    assert limits.window_grid_days == (1, 2, 3, 5, 7, 10, 14, 21, 30, 60, 90, 180, 365)
    assert limits.expression_depth_max == 4
    assert limits.tunable_parameters_max == 2
    assert limits.spec_sha256 is not None
    assert len(limits.spec_sha256) == 64
    for source in (limits.window_grid_source, limits.depth_source, limits.parameters_source):
        assert source
    assert limits.on_grid(30)
    assert not limits.on_grid(45)
    assert limits.nearest_grid_members(45) == (30, 60)
    assert limits.nearest_grid_members(1) == (1, 2)
    assert limits.nearest_grid_members(400) == (365, 365)


def test_a_narrower_limit_changes_acceptance(limits: DslLimits) -> None:
    """The compiler reads the limits it is given: no hidden default can mask a refusal."""
    narrow = replace(limits, expression_depth_max=2)
    with pytest.raises(DslRefusalError) as caught:
        compile_source("score: sign(delta(close, days=30))", limits=narrow)
    assert caught.value.refusal.code is RefusalCode.EXPRESSION_DEPTH_EXCEEDED
    assert compile_source("score: delta(close, days=30)", limits=limits) is not None
    grid_minus_30 = replace(limits, window_grid_days=(1, 7))
    with pytest.raises(DslRefusalError) as caught_grid:
        compile_source("score: delta(close, days=30)", limits=grid_minus_30)
    assert caught_grid.value.refusal.code is RefusalCode.WINDOW_NOT_ON_GRID


def test_depth_boundary(limits: DslLimits) -> None:
    """Depth 4 passes; depth 5 refuses (R18 counts leaves)."""
    boundary = "score: clip(zscore(delta(close, days=30), universe=eligible), -3, 3)"
    program = compile_source(boundary, limits=limits)
    assert program.validation_report.depth.value == 4
    with pytest.raises(DslRefusalError) as caught:
        compile_source(f"score: sign({boundary.split(': ', 1)[1]})", limits=limits)
    assert caught.value.refusal.code is RefusalCode.EXPRESSION_DEPTH_EXCEEDED


def test_window_boundary(limits: DslLimits) -> None:
    """45 completed days refuse; 30 and 365 (the grid's edges) pass."""
    with pytest.raises(DslRefusalError) as caught:
        compile_source("score: trailing_mean(close, days=45)", limits=limits)
    assert caught.value.refusal.code is RefusalCode.WINDOW_NOT_ON_GRID
    assert compile_source("score: trailing_mean(close, days=30)", limits=limits) is not None
    assert compile_source("score: trailing_mean(close, days=365)", limits=limits) is not None


def test_parameter_boundary(limits: DslLimits) -> None:
    """Two declared parameters pass; a third refuses (R20: windows and block keys are not ones)."""
    two = compile_source("mask: close > cap AND funding_rate > min_rate", limits=limits)
    assert two.parameter_count == 2
    assert [(name, str(node_type)) for name, node_type in two.parameters] == [
        ("cap", "price"),
        ("min_rate", "rate"),
    ]
    with pytest.raises(DslRefusalError) as caught:
        compile_source(
            "mask: close > cap AND funding_rate > min_rate AND ret_1d > entry_threshold",
            limits=limits,
        )
    assert caught.value.refusal.code is RefusalCode.TOO_MANY_TUNABLE_PARAMETERS
    assert "entry_threshold" in caught.value.refusal.detail


def test_the_compiled_object_carries_the_g007_compilation_output(limits: DslLimits) -> None:
    """Canonical text/hash, graph, typed nodes, lookback, parameters and the report."""
    program = compile_source(EXAMPLE, limits=limits)
    assert isinstance(program, CompiledProgram)
    assert program.compiler_version == COMPILER_VERSION
    assert program.is_strategy_block
    assert program.canonical_hash.startswith("sha256:")
    assert (
        program.canonical_hash
        == "sha256:" + hashlib.sha256(program.canonical_text.encode("utf-8")).hexdigest()
    )

    graph = program.dependency_graph
    assert graph.roots == (
        "rank(delta(close, days=30d), universe=eligible)",
        "AND(eligible, past_funding_sum(days=7d) < cap)",
    )
    assert graph.field_ids == ("close", "eligible", "past_funding_sum")
    assert graph.source_tables == (
        "crypto_bar.close (derived UTC daily bar, PD23)",
        "funding_event.realized_rate",
        "universe_member (the PB2 membership ledger)",
    )
    assert graph.universes == ("eligible",)
    assert set(graph.edges) >= {
        (graph.roots[0], "delta(close, days=30d)"),
        ("delta(close, days=30d)", "close"),
    }

    close_node = program.node("close")
    assert close_node is not None
    assert str(close_node.node_type) == "price"
    assert str(close_node.unit) == "USD"
    assert close_node.required_history_window_days == 1
    assert close_node.depth == 1
    assert close_node.lookback_days == 0
    assert close_node.children == ()
    assert "D86" in close_node.available_at
    assert "day before the decision" in close_node.exact_time_window
    assert close_node.source_table == "crypto_bar.close (derived UTC daily bar, PD23)"

    delta_node = program.node("delta(close, days=30d)")
    assert delta_node is not None
    assert delta_node.window_days == 30
    assert delta_node.lookback_days == 30
    assert delta_node.required_history_window_days == 31
    assert "D86" in delta_node.available_at
    assert delta_node.exact_time_window == (
        "the 31 completed daily bars ending before the decision instant"
    )

    rank_node = program.node("rank(delta(close, days=30d), universe=eligible)")
    assert rank_node is not None
    assert rank_node.universe == "eligible"
    assert str(rank_node.node_type) == "dimensionless_score"
    assert "decision instant" in rank_node.available_at

    funding_node = program.node("past_funding_sum(days=7d)")
    assert funding_node is not None
    assert funding_node.field_id == "past_funding_sum"
    assert funding_node.operator is None
    assert funding_node.window_days == 7
    assert funding_node.required_history_window_days == 7
    assert funding_node.source_table == "funding_event.realized_rate"

    eligible_node = program.node("eligible")
    assert eligible_node is not None
    assert str(eligible_node.node_type) == "boolean_mask"
    assert eligible_node.required_history_window_days == 0

    parameter_node = program.node("cap")
    assert parameter_node is not None
    assert parameter_node.parameter_id == "cap"
    assert parameter_node.field_id is None

    assert program.max_lookback_days == 30
    assert program.parameter_count == 1
    assert program.folds == ()
    report = program.validation_report.as_dict()
    assert set(report) == {
        "depth",
        "maximum_lookback",
        "parameter_count",
        "windows_used",
        "fields_resolved",
        "cross_sectional_resolution",
        "identifier_notes",
        "verdict",
    }
    assert report["verdict"] == "ACCEPTED"
    assert json.dumps(report)  # the registry-ready form is JSON-serialisable
    assert compile_source(EXAMPLE, limits=limits).validation_report.as_dict() == report


def test_required_history_windows_follow_the_field_table_and_the_windows(limits: DslLimits) -> None:
    """A bar-based chain reads one bar per day back; a windowed field states its own window."""
    program = compile_source("score: ret_1d", limits=limits)
    ret_node = program.node("ret_1d")
    assert ret_node is not None
    assert ret_node.required_history_window_days == 2
    lagged = compile_source("score: lag(close, 2)", limits=limits)
    lag_node = lagged.node("lag(close, 2)")
    assert lag_node is not None
    assert lag_node.lookback_days == 2
    assert lag_node.required_history_window_days == 3
    trailing = compile_source("score: trailing_mean(close, days=2)", limits=limits)
    mean_node = trailing.node("trailing_mean(close, days=2d)")
    assert mean_node is not None
    assert mean_node.required_history_window_days == 3


def test_feature_cache_keys_are_versioned_and_shared(limits: DslLimits) -> None:
    """Keys version the operator set, the universe, the history and the spec ([G p.7]).

    Two programs that contain the same node share its key (the cache is reusable); a different spec
    hash changes every key; different nodes have different keys; and the data-release version is
    *not* in the key because it is not known at compile time -- C3 combines this key with it.
    """
    program = compile_source(EXAMPLE, limits=limits)
    keys = dict(program.cache_keys())
    assert all(key.startswith("ck1:") for key in keys.values())
    close_node = program.node("close")
    assert close_node is not None
    assert keys["close"] == close_node.cache_key
    assert keys["close"] != keys["eligible"]

    again = compile_source("strategy: s\nscore: close", limits=limits)
    assert dict(again.cache_keys())["close"] == keys["close"]

    changed_spec = replace(limits, spec_sha256="0" * 64)
    assert dict(compile_source(EXAMPLE, limits=changed_spec).cache_keys())["close"] != keys["close"]


def test_two_compilations_are_byte_identical(limits: DslLimits) -> None:
    """Determinism: same text, same limits, byte-identical canonical text and equal objects."""
    first = compile_source(EXAMPLE, limits=limits)
    second = compile_source(EXAMPLE, limits=limits)
    assert first.canonical_text.encode("utf-8") == second.canonical_text.encode("utf-8")
    assert first.canonical_hash == second.canonical_hash
    assert first == second
    assert first.nodes == second.nodes
    assert first.validation_report.as_dict() == second.validation_report.as_dict()


def test_try_compile_returns_the_refusal_envelope(limits: DslLimits) -> None:
    """The runner's path records a rejection instead of raising (nothing is cached or produced)."""
    outcome = try_compile_source("score: trailing_mean(close, days=45)", limits=limits)
    assert isinstance(outcome, Refusal)
    assert outcome.code is RefusalCode.WINDOW_NOT_ON_GRID
    assert outcome.as_dict()["code"] == "WINDOW_NOT_ON_GRID"
    assert outcome.as_dict()["class"] == "a window off the PD43 grid"
    assert outcome.as_dict()["refused_at"] == "limit_check"
    assert try_compile_source("score: trailing_mean(close, days=45)", limits=limits) == outcome
    accepted = try_compile_source("score: close", limits=limits)
    assert isinstance(accepted, CompiledProgram)


def test_a_block_compiles_the_cross_sectional_node_a_bare_fragment_refuses(
    limits: DslLimits,
) -> None:
    """R11 and the R11/CR8 pair: the block resolves the universe, the fragment has none."""
    fragment = try_compile_source("rank(close)", limits=limits)
    assert isinstance(fragment, Refusal)
    assert fragment.code is RefusalCode.MISSING_CROSS_SECTIONAL_UNIVERSE
    block = compile_source("score: rank(close)", limits=limits)
    assert block.validation_report.cross_sectional_resolution.resolved_universe == "eligible"
    assert block.canonical_text == "score: rank(close, universe=eligible)"
    not_eligible = try_compile_source("score: rank(close, universe=all_panel)", limits=limits)
    assert isinstance(not_eligible, Refusal)
    assert not_eligible.code is RefusalCode.CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE


def test_specification_unit_rule_applies_to_block_lines_only(limits: DslLimits) -> None:
    """Design doc ES-1: one construct, the fixture's two codes, distinguished by the block context.

    The fixtures pin both: fixture 03 R01 refuses ``score: dollar_volume + ret_1d`` with
    ``INVALID_ARITHMETIC_UNIT_MISMATCH`` and fixture 05 TP08 refuses the bare fragment
    ``ret_1d + quote_volume`` with ``TYPE_INCOMPATIBLE_ADDITIVE``. The reading is isolated here so a
    ratification can flip it in one function (``types.specification_unit_code``).
    """
    block = try_compile_source("score: ret_1d + quote_volume", limits=limits)
    assert isinstance(block, Refusal)
    assert block.code is RefusalCode.INVALID_ARITHMETIC_UNIT_MISMATCH
    assert block.refused_at.value == "type_check"
    fragment = try_compile_source("ret_1d + quote_volume", limits=limits)
    assert isinstance(fragment, Refusal)
    assert fragment.code is RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE
    same_dimension = try_compile_source("score: close + quote_volume", limits=limits)
    assert isinstance(same_dimension, Refusal)
    assert same_dimension.code is RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE
    mask = try_compile_source("score: eligible + ret_1d", limits=limits)
    assert isinstance(mask, Refusal)
    assert mask.code is RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE


def test_the_evaluator_interface_is_the_compiled_object(limits: DslLimits) -> None:
    """The compiled object exposes the expressions, nodes and keys an evaluator consumes."""
    program = compile_source(EXAMPLE, limits=limits)
    score = program.expression("score")
    assert score is not None
    assert score.name == "rank"
    assert program.expression("mask") is not None
    assert program.expression("fragment") is None
    assert program.block is not None
    assert program.block.strategy == "mom_funding_filter_v1"
    assert program.block.portfolio == "top_bottom_quintile"
    assert program.block.gross_limit == "1.0"
    assert program.block.decision == "daily_00_UTC"
    assert program.block.execution == "next_hour_with_delay_costs"
    assert program.block.keys == (
        "strategy",
        "score",
        "mask",
        "portfolio",
        "gross_limit",
        "decision",
        "execution",
    )
    assert program.limits is limits
    fragment = compile_source("delta(close, days=1)", limits=limits)
    assert not fragment.is_strategy_block
    assert fragment.block is None
    assert fragment.expression("fragment") is not None


def test_a_block_without_a_strategy_key_is_still_a_block(limits: DslLimits) -> None:
    """Absent keys are omitted, never defaulted (CR7): a one-line block is still a block."""
    program = compile_source("mask: eligible AND ret_1d > -1/2", limits=limits)
    assert program.is_strategy_block
    assert program.block is not None
    assert program.block.strategy is None
    assert program.canonical_text == "mask: AND(eligible, ret_1d > -1/2)"
