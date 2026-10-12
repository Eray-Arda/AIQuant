"""The DSL grammar: tokens, the block/fragment distinction, and the parse-stage refusals.

Design doc ``specs/c2_design.md`` section 7 fixes the stage order: the parse stage covers the closed
vocabulary (a name outside the frozen operator set, the declared field table and the declared
parameters is refused), the argument shapes of the lag/rolling operators (a negative shift, a
centred window, a window without an explicit unit) and the block/fragment split the ratified reading
R11 depends on.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.search.dsl import (
    BLOCK_KEYS,
    FROZEN_OPERATORS,
    DslRefusalError,
    RefusalCode,
    RefusalStage,
    parse_expression,
    parse_unit,
    referenced_inputs,
    tokenize,
)

REPO = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO / "specs" / "search_spec.yaml"


def refusal_of(text: str) -> DslRefusalError:
    """Require a refusal and return the error (raising is the compiler's path)."""
    with pytest.raises(DslRefusalError) as caught:
        parse_unit(text)
    return caught.value


def test_tokenizer_reads_the_fixture_shapes() -> None:
    """Numbers, the attached sign, identifiers and the comparison punctuation."""
    tokens = tokenize("clip(ret_1d, -1/10, 1/4) >= 0")
    assert [token.text for token in tokens][:6] == ["clip", "(", "ret_1d", ",", "-1", "/"]
    assert tokens[-1].kind.value == "eof"
    assert tokenize("30")[0].text == "30"
    assert tokenize("1.5")[0].text == "1.5"


def test_tokenizer_refuses_an_unexpected_character() -> None:
    """A character the grammar has no production for is refused at the parse stage."""
    with pytest.raises(DslRefusalError) as caught:
        tokenize("close & 1")
    assert caught.value.refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    assert caught.value.refusal.refused_at is RefusalStage.PARSE


def test_expression_precedence_matches_the_fixture_grammar() -> None:
    """OR < AND < NOT < comparison < +- < */ ; a comparison does not chain."""
    expr = parse_expression("a AND b OR NOT c")
    assert expr.name == "OR"
    assert expr.args[0].name == "AND"
    assert expr.args[1].name == "NOT"
    with pytest.raises(DslRefusalError) as chained:
        parse_expression("close < ret_1d < 1")
    assert chained.value.refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION


def test_infix_and_functional_boolean_forms_are_the_same_node() -> None:
    """``a AND b`` and ``AND(a, b)`` parse to the same canonical expression."""
    from aiquant.search.dsl import canonical_expression

    infix = parse_expression("eligible AND ret_1d > 0")
    functional = parse_expression("AND(eligible, ret_1d > 0)")
    assert (
        canonical_expression(infix)
        == canonical_expression(functional)
        == ("AND(eligible, ret_1d > 0)")
    )


def test_block_keys_are_the_closed_seven() -> None:
    """The [G p.27] block keys, in the CR7 canonical order."""
    assert BLOCK_KEYS == (
        "strategy",
        "score",
        "mask",
        "portfolio",
        "gross_limit",
        "decision",
        "execution",
    )
    unit = parse_unit("strategy: s\nscore: close\n")
    assert unit.is_block
    assert [line.key for line in unit.declared] == ["strategy", "score"]


def test_fragment_versus_block_detection() -> None:
    """A bare expression is a fragment; a line with a block key is a block (R11)."""
    fragment = parse_unit("rank(close)")
    assert not fragment.is_block
    assert fragment.expression("fragment") is not None
    block = parse_unit("score: rank(close)")
    assert block.is_block
    assert block.expression("score") is not None
    assert block.expression("mask") is None


def test_unknown_block_key_and_duplicate_key_refuse() -> None:
    """The key set is closed and a key appears at most once."""
    assert refusal_of("shape: close").refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    assert (
        refusal_of("score: close\nscore: ret_1d").refusal.code
        is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    )


def test_multiline_fragment_and_empty_unit_refuse() -> None:
    """A fragment is one expression; an empty unit is malformed (design doc ES-5)."""
    assert refusal_of("close\nret_1d").refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    assert refusal_of("   ").refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION


def test_host_language_surfaces_refuse_before_their_arguments() -> None:
    """The reject surfaces are classified before the argument text is read."""
    filesystem = refusal_of('score: read_csv("/etc/passwd")')
    assert filesystem.refusal.code is RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS
    assert filesystem.refusal.refused_at is RefusalStage.PARSE
    network = refusal_of('score: http_get("https://example.com/prices")')
    assert network.refusal.code is RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS
    code = refusal_of("score: eval(\"__import__('os').system('ls')\")")
    assert code.refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    forward = refusal_of("mask: join(funding_event, on=day, direction=forward) > 0")
    assert forward.refusal.code is RefusalCode.FUTURE_DEPENDENT_JOIN
    backward = refusal_of("mask: join(funding_event, on=day, direction=backward) > 0")
    assert backward.refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION


def test_string_literals_have_no_production() -> None:
    """A string literal outside a host-language surface is refused as a foreign construct."""
    assert refusal_of('score: close + "x"').refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION


def test_unknown_operator_refuses_at_the_parse_stage() -> None:
    """An identifier that is not a frozen operator is outside the closed vocabulary."""
    error = refusal_of("score: smooth(close, days=3)")
    assert error.refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    assert "smooth" in error.refusal.node or "smooth" in error.refusal.detail
    assert not any(name in FROZEN_OPERATORS for name in ("smooth", "scaler", "fit"))


def test_negative_shift_refuses() -> None:
    """lag(r, n) with n < 0 reads t+1 (R4; [G p.27] negative shifts)."""
    error = refusal_of("score: lag(ret_1d, -1)")
    assert error.refusal.code is RefusalCode.NEGATIVE_SHIFT
    assert error.refusal.refused_at is RefusalStage.PARSE
    assert parse_unit("score: lag(ret_1d, 1)").is_block
    assert parse_unit("score: lag(ret_1d, n=1)").is_block


def test_centered_rolling_window_refuses() -> None:
    """A centring keyword on a rolling operator is refused."""
    error = refusal_of("score: trailing_mean(close, days=3, center=true)")
    assert error.refusal.code is RefusalCode.CENTERED_ROLLING_WINDOW
    assert error.refusal.refused_at is RefusalStage.PARSE


def test_window_unit_must_be_explicit() -> None:
    """A bare positional window would silently be a row count ([G p.27]; plan section 6 C2)."""
    error = refusal_of("score: trailing_mean(close, 3)")
    assert error.refusal.code is RefusalCode.WINDOW_UNIT_NOT_EXPLICIT
    assert refusal_of("score: delta(close, 3)").refusal.code is (
        RefusalCode.WINDOW_UNIT_NOT_EXPLICIT
    )
    assert refusal_of("mask: past_funding_sum < cap").refusal.code is (
        RefusalCode.WINDOW_UNIT_NOT_EXPLICIT
    )
    assert parse_unit("score: trailing_mean(close, days=3)").is_block


def test_unknown_argument_refuses() -> None:
    """Only the declaration keywords of a node are accepted."""
    assert refusal_of("score: trailing_mean(close, days=3, span=3)").refusal.code is (
        RefusalCode.UNRESTRICTED_CODE_EXECUTION
    )
    assert refusal_of("score: delta(close, days=3, days=4)").refusal.code is (
        RefusalCode.UNRESTRICTED_CODE_EXECUTION
    )


def test_lag_shift_must_be_a_non_negative_integer() -> None:
    """A fractional or missing shift has no production (design doc ES-5)."""
    assert refusal_of("score: lag(ret_1d, 1.5)").refusal.code is (
        RefusalCode.UNRESTRICTED_CODE_EXECUTION
    )
    assert refusal_of("score: lag(ret_1d)").refusal.code is (
        RefusalCode.UNRESTRICTED_CODE_EXECUTION
    )


def test_literals_are_resolved_so_two_spellings_are_one_node() -> None:
    """CR4/CR5: a literal's canonical text comes from its value; ``30d`` round-trips."""
    from aiquant.search.dsl import canonical_expression

    spaced = parse_expression("delta(close, days=30)")
    with_unit = parse_expression("delta(close, days=30d)")
    assert spaced.keyword("days") == with_unit.keyword("days")
    assert (
        canonical_expression(spaced)
        == canonical_expression(with_unit)
        == ("delta(close, days=30d)")
    )
    # The call node keeps the source spelling for refusal messages; the literal node does not.
    assert spaced.text != with_unit.text
    literal = spaced.keyword("days")
    assert literal is not None
    assert literal.literal == Fraction(30)
    decimal_literal = parse_expression("clip(ret_1d, -1.0, 1)")
    assert decimal_literal.args[1].literal == Fraction(-1)
    assert decimal_literal.args[1].text == "-1"


def test_expression_keyword_helpers() -> None:
    """``keyword``/``keyword_names`` expose the declaration arguments (CR2 order)."""
    expr = parse_expression("rank(close, universe=eligible)")
    assert expr.keyword_names() == ("universe",)
    assert expr.keyword("days") is None
    assert expr.keyword("universe") is not None
    windowed = parse_expression("past_funding_sum(days=7)")
    assert windowed.keyword_names() == ("days",)


def test_referenced_inputs_are_the_names_the_unit_reads() -> None:
    """The extractor reports field reads (windowed call form included) and parameter symbols."""
    assert referenced_inputs("score: rank(momentum(close, days=30))") == ("close",)
    assert referenced_inputs("mask: eligible AND past_funding_sum(days=7) < cap") == (
        "eligible",
        "past_funding_sum",
        "cap",
    )
    # a bare fragment has no block binding; the window argument's keyword is a declaration
    assert referenced_inputs("lag(volatility(days=3), 1)") == ("volatility",)
    # ``universe=eligible`` names a field: its *value* is a reference, the keyword is not
    assert referenced_inputs("score: rank(close, universe=eligible)") == ("close", "eligible")


_BLOCK_INPUTS_EXAMPLE = (
    "strategy: trend_v1\n"
    "score: rank(momentum(close, days=1d))\n"
    "mask: eligible\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)


def test_referenced_inputs_exclude_declarations_and_operators() -> None:
    """No block key, no declared block value and no operator name is an input reference.

    The seven-key block of [G p.27] declares itself; only its ``score``/``mask`` expressions read
    inputs, and the operators of those expressions belong to the grammar.
    """
    assert referenced_inputs(_BLOCK_INPUTS_EXAMPLE) == ("close", "eligible")
    two_reads = "strategy: s\nscore: rank(momentum(close, days=2)) + lag(ret_1d, 1)"
    assert referenced_inputs(two_reads) == ("close", "ret_1d")
    # an operator name used as a *bare* reference is a declared parameter symbol (R20), nothing else
    assert referenced_inputs("score: rank(close) AND sign") == ("close", "sign")


def test_referenced_inputs_are_ordered_deduplicated_and_refuse_unparsable_units() -> None:
    """Source order, first occurrence kept, and the parse-stage refusal is propagated."""
    assert referenced_inputs("score: clip(close, ret_1d, close)") == ("close", "ret_1d")
    assert refusal_of("score: rank(text_sentiment(close))").refusal.code is (
        RefusalCode.UNRESTRICTED_CODE_EXECUTION
    )
    with pytest.raises(DslRefusalError):
        referenced_inputs("score: read_csv('/etc/passwd')")
