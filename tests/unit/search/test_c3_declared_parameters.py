"""The declared tunable parameter's value is **bound at evaluation** (R20; P1-REAL-0007).

The first multi-round real campaign (P1-REAL-0007, attempt ``A0003``) declared the prompt's own
tunable — ``declared_parameters: [["cap", <number>]]``, the symbol its mask reads — and the walk
died with::

    evaluation_failed:ValueError: panel cannot provide the parameter 'cap'

The evaluation treated a **declared parameter symbol** as a panel input: R20 makes a bare name
outside the declared field table a parameter symbol, the compiler types and counts it (``cap``, type
``volume``, ``parameter_count: 1``), and the prompt's worked example teaches exactly that source —
but no path ever bound the proposal's declared value, so the reference engine's field lookup
refused it. [G p.27]: "The funding cap has to be declared before evaluation; searching several caps
creates several trials."

These tests pin the binding and its rules at fixture scale (the C3 fixture world, whose eligible
instruments carry distinct volumes, so a declared value changes the mask):

* the value the walk uses is the proposal's own declared exact rational — every expectation here is
  derived from the panel's own ``eligible``/``quote_volume``/``close`` columns, never from the
  engine's output;
* a bound symbol and the same source with the value written as a literal evaluate to the same
  arrays (the symbol stays in the canonical text — CR4; the value is a declared input);
* two tunables (the certified ``tunable_parameters_max``) are both bound;
* an undeclared symbol still refuses, with the evaluator's own typed error, and a declaration never
  shadows a declared field of the same name;
* a score node that reads a declared symbol is never served by the feature cache (its key carries
  the node's canonical text, which carries the symbol and never the value).

No test here makes a live call, reads ``data/`` or runs a campaign.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

import pytest
from eval_support import DAYS, fixture_build, fixture_context, fixture_world, walk

from aiquant.search.dsl import CompiledProgram, compile_source, load_limits, parameter_symbols
from aiquant.search.dsl.library import Value
from aiquant.search.eval import EvaluationInputError, FeatureCache
from aiquant.search.eval.features import PanelBuild
from aiquant.search.eval.scores import ScoreRows, score_rows

#: The [G p.27] block shape, with the score line the fixture's own block uses.
SCORE = "rank(delta(close, days=2d), universe=eligible)"


def _block(mask: str, *, score: str = SCORE) -> str:
    """One strategy block with the given mask and score lines (the frozen block values)."""
    return (
        "strategy: c3_declared_parameter_v1\n"
        f"score: {score}\n"
        f"mask: {mask}\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n"
    )


@pytest.fixture(scope="module")
def world() -> Any:
    """The C3 fixture world, gated by its declared region."""
    return fixture_world()


@pytest.fixture(scope="module")
def build(world: Any) -> PanelBuild:
    """The fixture panel: one row per fixture day, one column per instrument."""
    return fixture_build(world)


def _compile(mask: str, *, score: str = SCORE) -> CompiledProgram:
    """Compile one block under the real frozen spec's limits."""
    return compile_source(_block(mask, score=score), limits=load_limits())


def _walk(
    program: CompiledProgram,
    world: Any,
    *,
    declared: tuple[tuple[str, Fraction], ...] = (),
    cache: FeatureCache | None = None,
) -> Any:
    """One fixture-scale walk of a compiled program (the shared harness)."""
    return walk(program, world, declared=declared, cache=cache)


def _mask_rows(
    program: CompiledProgram, build: PanelBuild, declared: tuple[tuple[str, Fraction], ...]
) -> ScoreRows:
    """The raw score/mask arrays of a program under the declared parameter table."""
    return score_rows(
        program.expression("score"),
        build,
        mask=program.expression("mask"),
        parameters=dict(declared),
    )


def _derived_mask(
    build: PanelBuild, *, cap: Fraction | None = None, floor: Fraction | None = None
) -> tuple[tuple[bool, ...], ...]:
    """``eligible AND quote_volume < cap [AND close > floor]`` from the panel's own columns.

    A cell with a missing operand under an ineligible cell is ``False`` anyway (Kleene's ``AND`` is
    false if either operand is false, C2 R8), and the fixture's eligible cells always carry a
    traded volume, so the ordinary comparison is exact here.
    """
    rows: list[tuple[bool, ...]] = []
    for day_index in range(len(build.days)):
        eligible = build.panel.column("eligible", day_index)
        volume = build.panel.column("quote_volume", day_index)
        close = build.panel.column("close", day_index)
        cells: list[bool] = []
        for index in range(len(build.assets)):
            cell = bool(eligible[index])
            if cap is not None:
                cell = cell and isinstance(volume[index], Fraction) and volume[index] < cap
            if floor is not None:
                cell = cell and isinstance(close[index], Fraction) and close[index] > floor
            cells.append(cell)
        rows.append(tuple(cells))
    return tuple(rows)


# --------------------------------------------------------------------- the value the walk uses
def test_the_declared_value_is_the_one_the_mask_uses(build: PanelBuild, world: Any) -> None:
    """[G p.27]'s cap: the mask is the declared value compared, cell by cell, against the panel.

    ``cap = 20,000,000`` admits AAAUSDT (19.2M), CCCUSDT and DDDUSDT (12M) and refuses BBBUSDT
    (24M) and EEEUSDT (28.8M); ``cap = 25,000,000`` admits BBBUSDT too and still refuses EEEUSDT.
    A walk that invented a value, defaulted to zero or read a column named ``cap`` could not
    reproduce these cells.
    """
    program = _compile("eligible AND quote_volume < cap")
    assert program.parameter_count == 1
    assert [name for name, _ in program.parameters] == ["cap"]
    assert parameter_symbols(program.expression("mask")) == ("cap",)

    masks: dict[Fraction, tuple[tuple[Value, ...], ...]] = {}
    for cap in (Fraction(20_000_000), Fraction(25_000_000)):
        rows = _mask_rows(program, build, (("cap", cap),))
        assert rows.mask is not None
        assert rows.mask == _derived_mask(build, cap=cap)
        masks[cap] = rows.mask
        outcome = _walk(program, world, declared=(("cap", cap),))
        assert outcome.summary.daily_mean is not None
        assert len(outcome.legs) == len(DAYS)
    assert masks[Fraction(20_000_000)] != masks[Fraction(25_000_000)], (
        "the two caps must not produce the same mask; the case would be vacuous"
    )


def test_a_bound_symbol_and_its_literal_evaluate_identically(build: PanelBuild, world: Any) -> None:
    """The declared value *is* the value: the symbol's walk equals the literal source's walk.

    CR4 keeps the symbol in the canonical text (the two compilations have different hashes, and the
    symbol-bearing one carries a parameter table; the literal one carries none), while every
    evaluated value — mask, score, legs and the net series — is identical.
    """
    cap = Fraction(20_000_000)
    declared = _compile("eligible AND quote_volume < cap")
    literal = _compile("eligible AND quote_volume < 20000000")
    assert declared.canonical_hash != literal.canonical_hash
    assert declared.parameter_count == 1
    assert literal.parameter_count == 0

    bound_rows = _mask_rows(declared, build, (("cap", cap),))
    literal_rows = _mask_rows(literal, build, ())
    assert bound_rows.mask == literal_rows.mask
    assert bound_rows.score == literal_rows.score

    bound = _walk(declared, world, declared=(("cap", cap),))
    fixed = _walk(literal, world)
    assert bound.result.series.net_returns == fixed.result.series.net_returns
    assert bound.result.series.equity_path == fixed.result.series.equity_path
    assert bound.summary == fixed.summary
    assert [leg.long_leg for leg in bound.legs] == [leg.long_leg for leg in fixed.legs]
    assert [leg.short_leg for leg in bound.legs] == [leg.short_leg for leg in fixed.legs]


def test_two_declared_tunables_are_both_bound(build: PanelBuild, world: Any) -> None:
    """The certified ceiling is two tunables ([G p.27, 35]): both are bound, and both are used.

    The second symbol moves the same mask through a different comparison (``close > floor``), so a
    walk that bound only the first would fail the derivation. ``tunable_parameters_max`` is read
    from the frozen spec, so this is the boundary the compiler enforces.
    """
    limits = load_limits()
    assert limits.tunable_parameters_max == 2
    program = _compile("eligible AND quote_volume < cap AND close > floor")
    assert program.parameter_count == len(program.parameters) == limits.tunable_parameters_max
    assert sorted(name for name, _ in program.parameters) == ["cap", "floor"]

    cap = Fraction(25_000_000)
    floor = Fraction(45)
    rows = _mask_rows(program, build, (("cap", cap), ("floor", floor)))
    assert rows.mask == _derived_mask(build, cap=cap, floor=floor)
    # the second symbol is not decoration: a floor that admits nothing changes the mask
    above_everything = _mask_rows(program, build, (("cap", cap), ("floor", Fraction(1000))))
    assert above_everything.mask == _derived_mask(build, cap=cap, floor=Fraction(1000))
    assert above_everything.mask != rows.mask

    outcome = _walk(program, world, declared=(("cap", cap), ("floor", floor)))
    assert outcome.summary.daily_mean is not None


# ------------------------------------------------------------------- the refusals keep their teeth
def test_an_undeclared_symbol_refuses_typed_never_as_a_panel_lookup(world: Any) -> None:
    """A symbol the unit reads without a declaration has no value: the walk refuses, typed.

    The pre-fix behaviour (an untyped ``ValueError`` raised from the engine's field lookup) is what
    the campaign recorded; the evaluator now refuses at its own boundary, naming the symbol, and
    never reads a panel column for it, defaults it to zero or invents it.
    """
    program = _compile("eligible AND quote_volume < cap")
    with pytest.raises(EvaluationInputError) as excinfo:
        _walk(program, world)
    assert "cap" in str(excinfo.value)
    assert "declared before evaluation" in str(excinfo.value)

    # a declaration of *another* name does not excuse the symbol either
    with pytest.raises(EvaluationInputError):
        _walk(program, world, declared=(("floor", Fraction(1, 10)),))


def test_a_malformed_declaration_refuses_typed(world: Any) -> None:
    """A doubled name has no single value and a float is not exact: both refuse, never silently."""
    program = _compile("eligible AND quote_volume < cap")
    with pytest.raises(EvaluationInputError) as doubled:
        _walk(program, world, declared=(("cap", Fraction(1, 100)), ("cap", Fraction(2, 100))))
    assert "twice" in str(doubled.value)
    with pytest.raises(EvaluationInputError) as floating:
        _walk(program, world, declared=(("cap", 0.01),))  # type: ignore[arg-type]
    assert "exact rational" in str(floating.value)


def test_a_declaration_never_shadows_a_field_and_an_unused_one_changes_no_value(
    build: PanelBuild, world: Any
) -> None:
    """The field table wins over the declaration, and a declaration the unit does not read is inert.

    A declaration that names a **declared field** (``close``) is accepted — this unit reads no
    parameter symbol, and the evaluator does not police a declaration the unit never uses — and the
    walk must still read the panel's ``close`` column: if the binding resolved a *field* reference
    from the declaration, the mask below (``close > 0``) would change and the walk would not equal
    the undeclared one.
    """
    program = _compile("eligible AND close > 0")
    assert program.parameter_count == 0
    plain = _mask_rows(program, build, ())
    shadowed = _mask_rows(program, build, (("close", Fraction(0)),))
    assert shadowed.mask == plain.mask
    assert shadowed.mask is not None
    assert any(cell for row in shadowed.mask for cell in row), "the mask must be non-vacuous"

    plain_walk = _walk(program, world)
    shadowed_walk = _walk(program, world, declared=(("close", Fraction(0)),))
    assert shadowed_walk.result.series.net_returns == plain_walk.result.series.net_returns


# ------------------------------------------------------------------------ the feature cache rule
def test_a_score_reading_a_symbol_is_never_served_by_the_feature_cache(
    build: PanelBuild, world: Any
) -> None:
    """The cache key carries the node's canonical text — the symbol, never the value (CR4).

    A score whose *value* depends on the declaration is therefore not described by that key, so it
    must not be served from it: two walks of the same program under two declared values, sharing one
    cache, produce their own arrays and leave the cache without an entry for that key. A score that
    reads no symbol still uses the cache (the certified path, non-vacuously below).

    The bounded-momentum score's two bounds are declared symbols (``low``/``high``): an
    order-preserving use would be vacuous (adding a constant to every score leaves the ranks
    unchanged), while clamping at the declared bounds moves them — and the two bounds are symbols
    the parse stage classifies as declared parameters, which is the set the binding validates
    against.
    """
    clipped = _compile(
        "eligible", score="rank(clip(delta(close, days=2d), low, high), universe=eligible)"
    )
    assert parameter_symbols(clipped.expression("score")) == ("low", "high")
    cache = FeatureCache(fixture_context())
    tight = (("low", Fraction(-1, 100)), ("high", Fraction(1, 100)))
    loose = (("low", Fraction(-1_000_000_000)), ("high", Fraction(1_000_000_000)))
    first = _walk(clipped, world, declared=tight, cache=cache)
    assert first.cache_hit is False
    assert len(cache) == 0, "a declaration-dependent score node is never stored under its node key"
    second = _walk(clipped, world, declared=loose, cache=cache)
    assert second.cache_hit is False
    assert len(cache) == 0
    first_rows = _mask_rows(clipped, build, tight)
    second_rows = _mask_rows(clipped, build, loose)
    assert first_rows.score != second_rows.score, "the declared bounds must move the score"
    assert second.result.series.net_returns != first.result.series.net_returns

    # the certified twin: a score that reads no symbol keys and hits exactly as before
    plain = _compile("eligible")
    cold = _walk(plain, world, cache=cache)
    warm = _walk(plain, world, cache=cache)
    assert cold.cache_hit is False
    assert warm.cache_hit is True
    assert len(cache) == 1
