"""The input reader: what one compilation unit reads, split by the field table (R20).

``unit_inputs`` is the read-set extractor the [G p.28] critic's unavailable-input check consumes:
the parse stage only (no typing, no limits, no evaluation), it reports the names a unit references
and classifies each against the declared field table - a **field read** (the table carries the name;
a windowed field's ``name(days=..)`` call form included, R13) or a **declared parameter symbol**
(R20: a name outside the table, whose value comes from the caller's declaration, [G p.27]'s "The
funding cap has to be declared before evaluation"). Block keys and their declared values are
declarations, never references (CR7), and operator names are the grammar's own vocabulary.

The classification lives here, with :data:`FIELDS`, because the two questions - "what does this
unit read" and "is that name a field" - are answered by the same table; a caller that checks
"does this unit depend on an input I do not have" needs the split, since a field read is excused by
the readable set and a symbol only by its own declaration.
"""

from __future__ import annotations

import pytest

from aiquant.search.dsl import DslRefusalError, RefusalCode, unit_inputs

#: The seven-key block of [G p.27], as the scripted proposer renders it.
_BLOCK_INPUTS_EXAMPLE = (
    "strategy: trend_v1\n"
    "score: rank(momentum(close, days=1d))\n"
    "mask: eligible\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)


def test_the_read_set_is_the_fields_and_symbols_the_unit_names() -> None:
    """A field read, a windowed field's call form and a symbol, in source order."""
    inputs = unit_inputs("mask: eligible AND past_funding_sum(days=7) < cap")
    assert inputs.names == ("eligible", "past_funding_sum", "cap")
    assert inputs.fields == ("eligible", "past_funding_sum")
    assert inputs.symbols == ("cap",)
    # a bare fragment has no block binding; the window argument's keyword is a declaration
    fragment = unit_inputs("lag(volatility(days=3), 1)")
    assert fragment.names == ("volatility",)
    assert fragment.fields == ("volatility",)
    assert fragment.symbols == ()
    # ``universe=eligible`` names a field: its *value* is a reference, the keyword is not
    universe = unit_inputs("score: rank(close, universe=eligible)")
    assert universe.names == ("close", "eligible")
    assert universe.symbols == ()


def test_block_declarations_and_operators_are_not_references() -> None:
    """A strategy block declares itself: only its score/mask expressions name inputs.

    No block key, no declared block value (the strategy name, portfolio, gross_limit, decision,
    execution) and no operator name is a reference - operators are the grammar's vocabulary, which
    ``parse_unit`` has already validated ([G p.27]).
    """
    inputs = unit_inputs(_BLOCK_INPUTS_EXAMPLE)
    assert inputs.names == ("close", "eligible")
    assert inputs.fields == ("close", "eligible")
    assert inputs.symbols == ()
    two_reads = "strategy: s\nscore: rank(momentum(close, days=2)) + lag(ret_1d, 1)"
    assert unit_inputs(two_reads).names == ("close", "ret_1d")
    # an operator name used as a *bare* reference is a symbol (R20), nothing else - and the DSL
    # says so (it is not in the field table), which is the classification a caller relies on
    mixed = unit_inputs("score: rank(close) AND sign")
    assert mixed.names == ("close", "sign")
    assert mixed.fields == ("close",)
    assert mixed.symbols == ("sign",)


def test_the_read_set_is_ordered_deduplicated_and_propagates_the_parse_refusal() -> None:
    """Source order, first occurrence kept, and a unit outside the grammar is refused."""
    assert unit_inputs("score: clip(close, ret_1d, close)").names == ("close", "ret_1d")
    assert unit_inputs("score: clip(close, ret_1d, close)").fields == ("close", "ret_1d")
    with pytest.raises(DslRefusalError) as refused:
        unit_inputs("score: rank(text_sentiment(close))")
    assert refused.value.refusal.code is RefusalCode.UNRESTRICTED_CODE_EXECUTION
    with pytest.raises(DslRefusalError):
        unit_inputs("score: read_csv('/etc/passwd')")


def test_every_declared_field_reference_lands_in_fields_never_in_symbols() -> None:
    """The split is the field table's own: each declared field id is a field, never a symbol."""
    from aiquant.search.dsl import FIELDS

    for spec in FIELDS:
        call_form = f"score: rank({spec.field_id}(days=1) + 0)"
        source = call_form if spec.windowed else f"score: {spec.field_id}"
        inputs = unit_inputs(source)
        assert inputs.fields == (spec.field_id,), spec.field_id
        assert inputs.symbols == (), spec.field_id
