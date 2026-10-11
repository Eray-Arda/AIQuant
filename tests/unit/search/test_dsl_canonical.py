"""The canonicaliser: CR1-CR9, frozen verbatim in ``specs/c2_design.md`` section 4.

Every rule is asserted on its own (alias resolution, argument ordering, commutative normalisation,
constant folding, unit resolution, spacing, block-key order, the universe argument and the hash
rule), so a change to any one of them fails a named test rather than silently altering a pinned
hash.
"""

from __future__ import annotations

import hashlib
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.search.dsl import (
    canonical_expression,
    canonical_hash,
    canonical_lines,
    canonical_text,
    fold_literals,
    parse_expression,
    parse_unit,
)

REPO = Path(__file__).resolve().parents[3]


def canonical(source: str) -> str:
    return canonical_expression(parse_expression(source))


def test_cr1_alias_resolution_precedes_canonicalisation() -> None:
    """``momentum`` is ``delta`` (R12); the alias never reaches the canonical text."""
    assert canonical("momentum(close, days=30)") == "delta(close, days=30d)"
    assert "momentum" not in canonical("momentum(close, days=30)")


def test_cr2_named_arguments_are_sorted_after_the_positional_ones() -> None:
    """The positional operand comes first, then the named arguments by name."""
    assert canonical("trailing_mean(close, days=3)") == "trailing_mean(close, days=3d)"
    assert canonical("rank(close, universe=eligible)") == "rank(close, universe=eligible)"


def test_cr3_commutative_operands_are_sorted_by_canonical_string() -> None:
    """AND, OR, + and * sort their operands; the source order is irrelevant."""
    assert canonical("quote_volume > 1500 AND eligible") == ("AND(eligible, quote_volume > 1500)")
    assert canonical("OR(ret_1d < 0, eligible)") == "OR(eligible, ret_1d < 0)"
    assert canonical("ret_1d + close") == canonical("close + ret_1d")
    assert canonical("close + ret_1d") == "close + ret_1d"
    assert canonical("ret_1d * 2") == canonical("2 * ret_1d") == "2 * ret_1d"
    assert canonical("sign(ret_1d) * close") == "close * sign(ret_1d)"


def test_cr3_associativity_is_flattened_for_the_commutative_operators() -> None:
    """Parentheses do not survive: a chain is sorted by its operands' canonical strings."""
    assert canonical("(ret_1d + ret_5d) + ret_21d") == canonical("ret_1d + (ret_5d + ret_21d)")
    assert canonical("(quote_volume * 2) * sign(ret_1d)") == (
        canonical("quote_volume * (2 * sign(ret_1d))")
    )
    assert canonical("(quote_volume * 2) * sign(ret_1d)") == ("2 * quote_volume * sign(ret_1d)")
    assert canonical("(eligible AND ret_1d > 0) AND quote_volume > 1500") == canonical(
        "eligible AND (ret_1d > 0 AND quote_volume > 1500)"
    )
    assert canonical("(eligible OR ret_1d > 0) OR quote_volume > 1500") == canonical(
        "eligible OR (ret_1d > 0 OR quote_volume > 1500)"
    )
    assert canonical("2 + (3 + close)") == "5 + close"


def test_cr3_non_commutative_operators_keep_source_order() -> None:
    """``-`` and ``/`` preserve the declared order."""
    assert canonical("close - ret_1d") == "close - ret_1d"
    assert canonical("ret_1d - close") == "ret_1d - close"
    assert canonical("quote_volume / sign(ret_1d)") == "quote_volume / sign(ret_1d)"


def test_cr4_constant_folding_collapses_literal_arithmetic() -> None:
    """Literal arithmetic folds to one literal; a parameter is a symbol and is never folded."""
    assert canonical("close > 1 + 2") == "close > 3"
    assert canonical("close > 1/10 + 1/4") == "close > 7/20"
    # CR3's ratified extension sorts a product's operands, so the folded literal leads (CR4 folds
    # the chain after CR3 has rebuilt it; the pair folds and then sorts as one literal).
    assert canonical("close * (3 - 1)") == "2 * close"
    assert "cap" in canonical("close > cap + 1")
    folded = fold_literals(parse_expression("1/10 + 1/4"))
    assert folded.literal == Fraction(7, 20)


def test_cr4_division_by_zero_is_not_folded() -> None:
    """``1/0`` survives to evaluation: division by zero is invalid output, not a compile error."""
    folded = fold_literals(parse_expression("1/0"))
    assert folded.kind.value == "call"
    assert folded.name == "/"
    assert canonical("1/0") == "1 / 0"


def test_cr5_unit_resolution() -> None:
    """Windows carry their completed-days unit; field references keep their declared id."""
    assert canonical("delta(close, days=30)") == "delta(close, days=30d)"
    assert canonical("past_funding_sum(days=7)") == "past_funding_sum(days=7d)"
    assert canonical("lag(ret_1d, 2)") == "lag(ret_1d, 2)"
    assert canonical("dollar_volume") == "dollar_volume"


def test_r4_the_lag_shift_has_one_canonical_spelling() -> None:
    """Reading FR-2: R4's shift is positional, so ``lag(x, n=1)`` and ``lag(x, 1)`` are one text."""
    assert canonical("lag(close, n=1)") == canonical("lag(close, 1)") == "lag(close, 1)"
    assert canonical("lag(ret_1d, n=2)") == "lag(ret_1d, 2)"
    assert canonical("lag(ret_1d, 2)") == "lag(ret_1d, 2)"


def test_cr6_spacing() -> None:
    """No space before ``(``, ``, `` between arguments, spaced comparators and Boolean operators."""
    assert canonical("close<ret_1d") == "close < ret_1d"
    assert canonical("close<=ret_1d") == "close <= ret_1d"
    assert canonical("clip(ret_1d,-1/10,1/4)") == "clip(ret_1d, -1/10, 1/4)"
    assert canonical("NOT(ret_1d > 1/5)") == "NOT(ret_1d > 1/5)"
    assert canonical("NOT ret_1d > 1/5") == "NOT(ret_1d > 1/5)"


def test_cr7_block_keys_are_emitted_in_the_fixed_order_and_absent_keys_are_omitted() -> None:
    """The canonical block carries the declared keys in the [G p.27] order, nothing defaulted."""
    unit = parse_unit(
        "execution: next_hour_with_delay_costs\n"
        "score: close\n"
        "strategy: s1\n"
        "portfolio: top_bottom_quintile\n"
        "decision: daily_00_UTC\n"
        "gross_limit: 1.0"
    )
    assert canonical_lines(unit) == (
        "strategy: s1",
        "score: close",
        "portfolio: top_bottom_quintile",
        "gross_limit: 1.0",
        "decision: daily_00_UTC",
        "execution: next_hour_with_delay_costs",
    )
    mask_only = parse_unit("mask: eligible")
    assert canonical_lines(mask_only) == ("mask: eligible",)


def test_cr8_every_cross_sectional_node_carries_its_universe() -> None:
    """An omitted ``universe=`` is written into the canonical form for rank and zscore."""
    assert "universe=eligible" in canonical("rank(close)")
    assert "universe=eligible" in canonical("zscore(close)")
    assert canonical("rank(close, universe=eligible)") == "rank(close, universe=eligible)"


def test_cr8_a_fragment_never_gains_a_universe_silently() -> None:
    """The canonicaliser writes the universe; the *compiler* is what refuses a bare fragment."""
    from aiquant.search.dsl import DslRefusalError, RefusalCode, compile_source, load_limits

    limits = load_limits(REPO / "specs" / "search_spec.yaml")
    with pytest.raises(DslRefusalError, match="MISSING_CROSS_SECTIONAL_UNIVERSE") as caught:
        compile_source("rank(close)", limits=limits)
    assert caught.value.refusal.code is RefusalCode.MISSING_CROSS_SECTIONAL_UNIVERSE


def test_cr9_hash_rule_is_sha256_of_the_exact_text() -> None:
    """``canonical_hash`` is the SHA-256 of the text: LF separators, no trailing newline."""
    unit = parse_unit("strategy: s1\nscore: close")
    text = canonical_text(unit)
    assert text == "strategy: s1\nscore: close"
    assert not text.endswith("\n")
    assert canonical_hash(text) == "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert canonical_hash(text) != canonical_hash(text + "\n")


def test_a_fragment_canonicalises_to_one_line() -> None:
    """A bare fragment's canonical text is a single line (CR9's text is the lines' join)."""
    assert canonical_lines(parse_unit("rank(close, universe=eligible)")) == (
        "rank(close, universe=eligible)",
    )


def test_canonical_form_is_a_fixed_point_of_the_canonicaliser() -> None:
    """Feeding the canonical text back yields the same text (the fixture's round-trip property)."""
    sources = (
        "strategy: s1\nscore: rank(momentum(close, days=30))",
        "score: (2 * quote_volume) * sign(ret_1d)",
        "score: 2 * quote_volume * sign(ret_1d)",
        "score: close + 2 + 3",
        "score: 5 + close",
        "mask: (eligible AND ret_1d > 0) AND quote_volume > 1500",
        "score: lag(close, n=2)",
    )
    for source in sources:
        once = canonical_text(parse_unit(source))
        again = canonical_text(parse_unit(once))
        assert again == once, source
