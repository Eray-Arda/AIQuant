"""The compiler: limits, the compiled object, cache keys, determinism and the refusal envelope.

The compiled object is what the C3 evaluator accepts ([G p.27] "the evaluator accepts only this
compiled object and the frozen portfolio specification"): canonical expression and hash, dependency
graph, typed nodes with units / history windows / availability rules, feature cache keys, maximum
lookback, parameter count and the validation report.

The last group of tests covers the **operand-position rule of the type walk** (D155): every typed
operand position of a frozen operator is visited and counted - ``clip``'s two bounds included, which
the walk used to skip - while the declaration positions (windows, block keys) stay outside it, and
the canonical bytes never move for it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Final

import pytest

from aiquant.search.dsl import (
    COMPILER_VERSION,
    CompiledProgram,
    DslLimits,
    DslRefusalError,
    Refusal,
    RefusalCode,
    UncompiledExpressionError,
    accept_for_evaluation,
    compile_source,
    load_limits,
    parameter_symbols,
    parse_expression,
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


# ------------------------------------------- every operand position of every operator (D155)
#: The canonical texts and digests of the clip sources below, captured on the pre-fix tree (commit
#: ``1b1bccf``: the type walk visited ``clip``'s first argument only). CR9 hashes the canonical
#: *text*, which the parse stage builds, and the type walk adds no byte to it: the fix changed the
#: parameter table and the bound node's type, never these. The digest is re-derived from the text
#: in the test (CR9: the SHA-256 of the UTF-8 text), so a moved byte or a moved expectation fails.
CLIP_CANONICAL_PINS: Final[tuple[tuple[str, str, str], ...]] = (
    (
        "score: clip(close, 0, cap)",
        "score: clip(close, 0, cap)",
        "sha256:653a08197427460ce5ab43c0476a825486bd7c6308fe71dba52fd3d7f8233e89",
    ),
    (
        "score: clip(ret_1d, low, high)",
        "score: clip(ret_1d, low, high)",
        "sha256:109512a1267b569adb1dbef6ca8969cdf22adf1a922edb2b2ecb3feb72dadea7",
    ),
    (
        "score: clip(close, -3, 3)",
        "score: clip(close, -3, 3)",
        "sha256:4456b5b3d26735f320a7b43884a2e722ebcd494b1fc6f68c9d10653683ed3feb",
    ),
)

#: One accepted unit per frozen operator, with the tunable written in **each** operand position the
#: operator has. The class-sweep of ``check_node``'s branches: no operand position may be invisible
#: to the type walk, which is exactly what ``clip``'s two bounds were (a symbol there left the
#: declared-parameter table while the parse stage still read it).
OPERAND_POSITION_SOURCES: Final[tuple[str, ...]] = (
    "score: lag(cap, 2)",  # lag, the series (the shift is a declaration: parse refuses a symbol)
    "score: delta(cap, days=2)",
    "score: trailing_mean(cap, days=2)",
    "score: trailing_sd(cap, days=2)",
    "score: clip(cap, 0, 1)",  # clip, the clamped series
    "score: clip(close, cap, 1)",  # clip, the lower bound
    "score: clip(close, 0, cap)",  # clip, the upper bound
    "score: sign(cap)",
    "score: rank(cap, universe=eligible)",
    "score: zscore(cap, universe=eligible)",
    "score: cap + ret_1d",
    "score: ret_1d + cap",
    "score: cap - ret_1d",
    "score: ret_1d - cap",
    "score: cap * 2",
    "score: 2 * cap",
    "score: cap / ret_1d",
    "score: ret_1d / cap",
    "score: cap < close",
    "score: close < cap",
    "score: cap >= close",
    "mask: AND(cap > 0, eligible)",
    "mask: AND(eligible, cap > 0)",
    "mask: OR(eligible, cap > 0)",
    "mask: NOT(cap > 0)",
)

#: The budget probe: two top-level tunables (``cap``, ``floor``) and the third written inside
#: ``clip``'s upper bound. The bound is what varies between the two spellings below, so the pair
#: isolates it: the symbol spelling must refuse on the budget, the literal spelling must compile.
BUDGET_BLOCK = (
    "strategy: clip_bound_budget_v1\n"
    "score: clip(close, 0, {high}) > floor\n"
    "mask: eligible AND quote_volume < cap\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)


def test_a_symbol_in_a_clips_bounds_is_typed_anchored_and_counted(limits: DslLimits) -> None:
    """``clip``'s bounds are operands (T6's clamp; fixture 01: the literals adopt the operand type).

    The type walk visits them, so a symbol written in a bound is typed and counted by the same rules
    as a top-level operand of the same series: it anchors to the clamped series' type (R20, "a
    symbol keeps the type of its first anchoring use") and appears in the declared table, the
    [G p.27] parameter-count summary. The pre-fix walk checked ``args[0]`` only and reported
    ``parameter_count: 0`` for the two sources below while the parse stage read the symbol.
    """
    capped = compile_source("score: clip(close, 0, cap)", limits=limits)
    assert [(name, str(node_type)) for name, node_type in capped.parameters] == [("cap", "price")]
    assert capped.parameter_count == 1
    assert capped.validation_report.parameter_count.declared == (("cap", "price"),)

    # exactly as it would be at top level: the same symbol paired with the same series types the
    # same way (``close < cap`` anchors cap to price; ``ret_1d > low`` to return)
    top_level = compile_source("score: close < cap", limits=limits)
    assert dict(top_level.parameters) == dict(capped.parameters)

    two = compile_source("score: clip(ret_1d, low, high)", limits=limits)
    assert [(name, str(node_type)) for name, node_type in two.parameters] == [
        ("high", "return"),
        ("low", "return"),
    ]
    assert two.parameter_count == len(two.parameters) == limits.tunable_parameters_max
    top_two = dict(compile_source("score: ret_1d > low", limits=limits).parameters)
    assert dict(two.parameters)["low"] is top_two["low"]

    # the bound is a node of the graph like any other operand: it carries its symbol as a parameter
    # id and the anchored type (a literal bound stays the unit-polymorphic literal of T7, which the
    # graph reports as a dimensionless score, exactly as before the fix)
    bound_node = capped.node("cap")
    assert bound_node is not None
    assert bound_node.parameter_id == "cap"
    assert bound_node.field_id is None
    assert str(bound_node.node_type) == "price"


def test_a_clips_bounds_do_not_move_the_canonical_bytes(limits: DslLimits) -> None:
    """CR9: the digest is over the canonical text, so the bound walk changes no hash (D155).

    ``clip(close, 0, cap)`` compiles to one canonical text and one digest whether the walk counts
    ``cap`` or not - byte-identity is what the fix had to preserve (it moved the parameter table
    only). The literal-bound control is the same statement for a program the walk never extended.
    """
    for source, text, digest in CLIP_CANONICAL_PINS:
        program = compile_source(source, limits=limits)
        assert program.canonical_text == text, source
        assert program.canonical_hash == digest, source
        assert digest == "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest(), source
        assert compile_source(source, limits=limits).canonical_hash == digest, source

    literal = compile_source("score: clip(close, -3, 3)", limits=limits)
    assert literal.parameter_count == 0
    assert literal.parameters == ()
    assert [str(node.node_type) for node in literal.nodes] == [
        "price",
        "dimensionless_score",
        "dimensionless_score",
        "price",
    ]


def test_two_tunables_plus_one_in_a_clips_bound_refuse_on_the_budget(limits: DslLimits) -> None:
    """[G p.27, 35]: "at most two tunable economic parameters in the pilot", wherever they are read.

    The limit is enforced from the parse stage's symbol walk (``parameter_symbols``), which reads
    **every** argument - so a bound of ``clip`` never hid a tunable from the budget, and the fix
    keeps that: the same probe still refuses, with the bound symbol named. The literal spelling of
    the identical block compiles with the certified two.
    """
    refusal = try_compile_source(BUDGET_BLOCK.format(high="capped_high"), limits=limits)
    assert isinstance(refusal, Refusal)
    assert refusal.code is RefusalCode.TOO_MANY_TUNABLE_PARAMETERS
    assert refusal.refused_at.value == "limit_check"
    assert "capped_high" in refusal.detail
    assert "> 2" in refusal.detail

    fixed = compile_source(BUDGET_BLOCK.format(high="3"), limits=limits)
    assert [(name, str(node_type)) for name, node_type in fixed.parameters] == [
        ("cap", "volume"),
        ("floor", "price"),
    ]
    assert fixed.parameter_count == len(fixed.parameters) == limits.tunable_parameters_max


def test_every_operand_position_of_every_operator_reaches_the_parameter_table(
    limits: DslLimits,
) -> None:
    """The compiler's declared table names exactly what the parse stage reads (R20; D155).

    ``parameter_symbols`` is the parse-stage reading of what a unit references; the declared table
    is the type walk's. They agree on every accepted unit - the property ``clip``'s bounds broke
    (the parse stage read a name the walk never visited) - so a future branch that skips an operand
    position fails here, whatever the operator.
    """
    for source in OPERAND_POSITION_SOURCES:
        program = compile_source(source, limits=limits)
        from_parse = sorted(
            {name for _, expr in program.expressions for name in parameter_symbols(expr)}
        )
        # non-vacuous: each source carries the tunable in the position under test
        assert from_parse == ["cap"], source
        assert [name for name, _ in program.parameters] == from_parse, source
        assert program.parameter_count == len(from_parse), source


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


def test_fr1_a_lag_over_a_mask_declares_the_earlier_decision_instant(limits: DslLimits) -> None:
    """Reading FR-1: ``lag(eligible, n)`` reads the membership row of t-n and its window says so.

    The membership ledger is the one field observable at the decision instant (fixture 06/PB2); a
    lag over it must not claim "the decision instant itself" for a row that was read n decisions
    earlier (the review's finding 5; PD31's purge audit and C3's region reads consume this window).
    """
    program = try_compile_source("score: lag(eligible, 2)", limits=limits)
    assert isinstance(program, CompiledProgram)
    node = program.node("lag(eligible, 2)")
    assert node is not None
    assert str(node.node_type) == "boolean_mask"
    assert "earlier decision instant" in node.available_at
    assert "strictly before the current decision instant" in node.available_at
    assert "2 decisions back" in node.available_at
    assert node.exact_time_window == (
        "the membership row at the decision instant 2 decisions back (t-2)"
    )

    one = try_compile_source("score: lag(eligible, 1)", limits=limits)
    assert isinstance(one, CompiledProgram)
    one_node = one.node("lag(eligible, 1)")
    assert one_node is not None
    assert "1 decision back" in one_node.available_at
    assert one_node.exact_time_window == (
        "the membership row at the decision instant 1 decision back (t-1)"
    )

    mixed = try_compile_source("score: AND(eligible, lag(eligible, 2))", limits=limits)
    assert isinstance(mixed, CompiledProgram)
    mixed_node = mixed.node(mixed.dependency_graph.roots[0])
    assert mixed_node is not None
    assert mixed_node.exact_time_window == (
        "the membership rows at t, t-2 (t is the current decision instant)"
    )

    plain = try_compile_source("mask: eligible", limits=limits)
    assert isinstance(plain, CompiledProgram)
    plain_node = plain.node("eligible")
    assert plain_node is not None
    assert plain_node.available_at == "the decision instant itself"
    assert plain_node.exact_time_window.startswith("the decision instant itself")


def test_fr1_a_mask_never_participates_in_an_arithmetic_series(limits: DslLimits) -> None:
    """T8, reading FR-1: a mask operand refuses the arithmetic-valued series operators.

    ``delta`` is a subtraction (R5), ``trailing_mean`` an arithmetic mean (R6) and ``trailing_sd``
    a standard deviation (R7), so each end-of-chain type would be a lie over a mask; ``lag`` (a
    shift, R4) and ``clip`` (a clamp) preserve T6's mask type. The binary arithmetic operators are
    the fixture's own T8 instances (fixture 05 TP05/TP10/TP14/TP17/TP19).
    """
    for source in (
        "score: delta(eligible, days=1)",
        "score: trailing_mean(eligible, days=3)",
        "score: trailing_sd(eligible, days=3)",
    ):
        refusal = try_compile_source(source, limits=limits)
        assert isinstance(refusal, Refusal)
        assert refusal.code is RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE
        assert refusal.refused_at.value == "type_check"
    for source in ("score: eligible + eligible", "score: eligible * 2", "score: eligible - ret_1d"):
        refusal = try_compile_source(source, limits=limits)
        assert isinstance(refusal, Refusal)
        assert refusal.code is RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE
    for source in ("score: lag(eligible, 2)", "score: clip(eligible, -1, 1)"):
        program = try_compile_source(source, limits=limits)
        assert isinstance(program, CompiledProgram)
        node = program.node(program.dependency_graph.roots[0])
        assert node is not None
        assert str(node.node_type) == "boolean_mask"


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


def test_r4_the_lag_spellings_are_one_canonical_identity(limits: DslLimits) -> None:
    """R4/reading FR-2: ``lag(x, 1)`` and ``lag(x, n=1)`` compile to one canonical identity.

    The canonical hash is the trial's dedup key [G p.26]; two spellings of R4's shift must not
    consume two trial ids or two unique evaluations.
    """
    positional = compile_source("score: lag(close, 1)", limits=limits)
    keyword = compile_source("score: lag(close, n=1)", limits=limits)
    assert positional.canonical_text == keyword.canonical_text == "score: lag(close, 1)"
    assert positional.canonical_hash == keyword.canonical_hash
    assert positional.nodes == keyword.nodes
    assert positional.dependency_graph == keyword.dependency_graph
    assert positional.validation_report.as_dict() == keyword.validation_report.as_dict()


def test_cr3_product_and_associativity_spellings_compile_identically(limits: DslLimits) -> None:
    """CR3's ratified extension: a product's operands sort, associativity is flattened.

    ``*`` is normalized with ``+``/``AND``/``OR`` ([G p.26] "normalize commutative operations where
    safe"; exact arithmetic makes it safe), so source spellings that differ only in operand order or
    parentheses are one compiled object -- text, hash, nodes, graph and report included.
    """
    pairs = (
        ("score: ret_1d * 2", "score: 2 * ret_1d"),
        ("score: (ret_1d + ret_5d) + ret_21d", "score: ret_1d + (ret_5d + ret_21d)"),
        ("score: close * (3 - 1)", "score: 2 * close"),
        (
            "mask: (eligible AND ret_1d > 0) AND quote_volume > 1500",
            "mask: eligible AND (ret_1d > 0 AND quote_volume > 1500)",
        ),
    )
    for first_source, second_source in pairs:
        first = compile_source(first_source, limits=limits)
        second = compile_source(second_source, limits=limits)
        assert first.canonical_text == second.canonical_text, (first_source, second_source)
        assert first.canonical_hash == second.canonical_hash, (first_source, second_source)
        assert first.nodes == second.nodes, (first_source, second_source)
        assert first.dependency_graph == second.dependency_graph, (first_source, second_source)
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
    """The evaluator accepts only the compiled object; a raw string or AST is refused, typed.

    [G p.27]: "The evaluator accepts only this compiled object and the frozen portfolio
    specification." The acceptance guard is :func:`accept_for_evaluation`: it passes a
    :class:`CompiledProgram` through and refuses everything else with the stable code
    ``UNCOMPILED_EXPRESSION`` (the reference library's ``evaluate`` is the internal exact-rational
    engine over a parsed tree, not the evaluator entry point -- reading FR-4, design doc 3.2).
    """
    program = compile_source(EXAMPLE, limits=limits)
    assert accept_for_evaluation(program) is program
    for candidate in ("score: close", parse_expression("close"), {"score": "close"}, None, 7):
        with pytest.raises(UncompiledExpressionError) as caught:
            accept_for_evaluation(candidate)
        assert caught.value.code == "UNCOMPILED_EXPRESSION"
        assert caught.value.candidate_type == type(candidate).__name__
        assert str(caught.value).startswith("UNCOMPILED_EXPRESSION:")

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
    assert accept_for_evaluation(fragment) is fragment


def test_a_block_without_a_strategy_key_is_still_a_block(limits: DslLimits) -> None:
    """Absent keys are omitted, never defaulted (CR7): a one-line block is still a block."""
    program = compile_source("mask: eligible AND ret_1d > -1/2", limits=limits)
    assert program.is_strategy_block
    assert program.block is not None
    assert program.block.strategy is None
    assert program.canonical_text == "mask: AND(eligible, ret_1d > -1/2)"
