"""The reference-library engine: exact arithmetic, surds, Kleene logic and the PD44 skip rule.

[G p.27]: "Division by zero yields invalid output, not infinity promoted into an extreme rank.
Missing signals exclude the affected instrument under a fixed rule." A missing cell is
:class:`Missing` carrying a [G p.7] reason code or one of the two named markers -- missing is never
zero -- and every value is exact (``Fraction`` or an exact root), never a float.
"""

from __future__ import annotations

from fractions import Fraction

import pytest

from aiquant.search.dsl import (
    ExactRoot,
    Missing,
    MissingMarker,
    MissingReason,
    Panel,
    canonical_expression,
    derive_returns,
    evaluate_all,
    parse_expression,
)

CLOSE = (
    (Fraction(100), Fraction(150), Fraction(200)),
    (Fraction(110), Fraction(165), Fraction(220)),
    (Fraction(132), Fraction(165), Fraction(198)),
    (Fraction(198), Fraction(165), Fraction(132)),
    (Fraction(264), Fraction(165), Fraction(66)),
)
VOLUME = (
    (Fraction(1000), Fraction(2000), Fraction(500)),
    (Fraction(2000), Fraction(2000), Fraction(1500)),
    (Fraction(3000), Fraction(1000), Fraction(1500)),
    (Fraction(1500), Fraction(2500), Fraction(500)),
    (Fraction(2500), Fraction(500), Fraction(1000)),
)
FUNDING = (
    (Fraction(1, 10000), Fraction(1, 5000), Fraction(-1, 10000)),
    (Fraction(1, 5000), Fraction(-1, 10000), Fraction(3, 10000)),
    (Fraction(-1, 10000), Fraction(3, 10000), Fraction(1, 5000)),
    (Fraction(3, 10000), Fraction(1, 10000), Fraction(-1, 5000)),
    (Fraction(1, 10000), Fraction(-1, 5000), Fraction(1, 10000)),
)


def panel(*, eligible: tuple[tuple[bool, ...], ...] | None = None) -> Panel:
    """The 5x3 fixture-shaped panel; ``eligible`` defaults to every instrument every decision."""
    membership = eligible or tuple(tuple(True for _ in range(3)) for _ in range(5))
    return Panel(
        decisions=("d0", "d1", "d2", "d3", "d4"),
        assets=("A", "B", "C"),
        columns=(
            ("close", CLOSE),
            ("quote_volume", VOLUME),
            ("funding_rate", FUNDING),
            ("eligible", membership),
        ),
    )


def series(source: str, *, p: Panel | None = None, asset: int = 0) -> list[object]:
    """One asset's column of an expression over the panel."""
    table = evaluate_all(parse_expression(source), p or panel())
    return [row[asset] for row in table]


def first_row(source: str, *, p: Panel) -> tuple[object, ...]:
    """The whole first decision's cross-section of an expression."""
    return evaluate_all(parse_expression(source), p)[0]


def test_derive_returns_is_the_library_definition() -> None:
    """``ret_1d`` is derived: ``close(d)/close(d-1) - 1`` with ``pre_listing`` at t0."""
    derived = derive_returns(CLOSE)
    assert derived[0] == (
        Missing(MissingReason.PRE_LISTING),
        Missing(MissingReason.PRE_LISTING),
        Missing(MissingReason.PRE_LISTING),
    )
    assert derived[1][0] == Fraction(1, 10)
    assert derived[2][2] == Fraction(-1, 10)
    assert derived[4][2] == Fraction(-1, 2)


def test_arithmetic_is_exact_and_missing_propagates() -> None:
    """A missing operand propagates its reason; nothing becomes zero."""
    column = series("ret_1d + 1")
    assert isinstance(column[0], Missing)
    assert column[0].reason is MissingReason.PRE_LISTING
    assert column[1] == Fraction(11, 10)
    assert series("1 / 0")[1] is not None
    assert series("ret_1d / 0")[1] == Missing(MissingMarker.DIVISION_BY_ZERO)


def test_sign_clip_and_lag() -> None:
    """``sign``, ``clip`` and ``lag`` on the derived returns (every value hand-checkable)."""
    # ret_1d for A: t1 = 1/10, t2 = 1/5, t3 = 1/2, t4 = 1/3.
    assert series("sign(ret_1d)")[1:] == [
        Fraction(1),
        Fraction(1),
        Fraction(1),
        Fraction(1),
    ]
    assert series("sign(ret_1d)", asset=2)[1:] == [
        Fraction(1),
        Fraction(-1),
        Fraction(-1),
        Fraction(-1),
    ]
    # clip(1/3, -1/10, 1/4) = 1/4 at t4 for A.
    assert series("clip(ret_1d, -1/10, 1/4)")[4] == Fraction(1, 4)
    assert series("clip(ret_1d, -1/10, 1/4)")[2] == Fraction(1, 5)
    assert series("lag(ret_1d, 1)")[2] == Fraction(1, 10)
    assert series("lag(ret_1d, 1)")[4] == Fraction(1, 2)
    assert isinstance(series("lag(ret_1d, 1)")[1], Missing)
    assert isinstance(series("lag(ret_1d, 9)")[4], Missing)


def test_trailing_windows_are_exact_and_need_every_slot() -> None:
    """``trailing_mean``/``trailing_sd`` over completed days, PD3's complete-window rule."""
    # trailing_mean(close, 2) for A: (100+110)/2 = 105 at t1, (110+132)/2 = 121 at t2.
    assert series("trailing_mean(close, days=2)")[1] == Fraction(105)
    assert series("trailing_mean(close, days=2)")[2] == Fraction(121)
    assert series("trailing_mean(close, days=2)", asset=1)[1] == Fraction(315, 2)
    # The window of three completed days does not exist at t1: pre_listing, never a short mean.
    assert isinstance(series("trailing_mean(close, days=3)")[1], Missing)
    assert series("trailing_mean(close, days=3)")[2] == Fraction(114)
    # past_funding_sum(days=3) for A at t2 = 1/10000 + 1/5000 - 1/10000 = 1/5000.
    assert series("past_funding_sum(days=3)")[2] == Fraction(1, 5000)
    assert isinstance(series("past_funding_sum(days=3)")[1], Missing)


def test_volatility_is_the_sample_sd_of_the_window_returns() -> None:
    """``volatility(days=w)`` is ``trailing_sd(ret_1d, days=w)`` (fixture 06's definition)."""
    windowed = series("volatility(days=3)")
    hand = series("trailing_sd(ret_1d, days=3)")
    assert windowed == hand
    assert windowed[1] == Missing(MissingReason.PRE_LISTING)
    assert isinstance(windowed[3], ExactRoot)


def test_surds_keep_their_exact_radicand_and_sign() -> None:
    """A non-square variance is an exact root: the radicand, the sign and the decimal string."""
    # trailing_sd(close, 2) for A at t1: mean 105, SSD 50, var 50/1 -> sqrt(50).
    value = series("trailing_sd(close, days=2)", asset=0)[1]
    assert isinstance(value, ExactRoot)
    assert value.radicand == Fraction(50)
    assert not value.negative
    assert value.decimal_string() == "7.071067811865475244008443621"
    # An exactly-squaring variance stays rational: t2 B (165, 165) has sd 0.
    assert series("trailing_sd(close, days=2)", asset=1)[2] == Fraction(0)
    # zscore(close) has an exactly-squaring cross-sectional spread at t3: A = (198-165)/33 = +1.
    assert series("zscore(close, universe=eligible)", asset=0)[3] == Fraction(1)
    # zscore(quote_volume) has not: t0 A = -500/3 over sd = sqrt(5,250,000/9) -> radicand 1/21.
    surd_z = series("zscore(quote_volume, universe=eligible)", asset=0)[0]
    assert isinstance(surd_z, ExactRoot)
    assert surd_z.radicand == Fraction(1, 21)
    assert surd_z.negative
    assert surd_z.decimal_string().startswith("-0.2182")


def test_rank_normalisation_and_tie_break() -> None:
    """``rank = (position-1)/(N-1)`` ascending with instrument-id ties broken ascending (PD5)."""
    assert series("rank(close, universe=eligible)")[0] == Fraction(0)
    assert series("rank(close, universe=eligible)", asset=1)[0] == Fraction(1, 2)
    assert series("rank(close, universe=eligible)", asset=2)[0] == Fraction(1)
    ones = Panel(
        decisions=("d0",),
        assets=("A", "B", "C"),
        columns=(
            ("close", ((Fraction(5), Fraction(5), Fraction(5)),)),
            ("quote_volume", ((Fraction(1), Fraction(1), Fraction(1)),)),
            ("funding_rate", ((Fraction(0), Fraction(0), Fraction(0)),)),
            ("eligible", ((True, True, True),)),
        ),
    )
    assert first_row("rank(close, universe=eligible)", p=ones) == (
        Fraction(0),
        Fraction(1, 2),
        Fraction(1),
    )
    single = Panel(
        decisions=("d0",),
        assets=("A", "B", "C"),
        columns=(
            ("close", ((Fraction(5), Fraction(6), Fraction(7)),)),
            ("quote_volume", ((Fraction(1), Fraction(1), Fraction(1)),)),
            ("funding_rate", ((Fraction(0), Fraction(0), Fraction(0)),)),
            ("eligible", ((True, False, False),)),
        ),
    )
    assert first_row("rank(close, universe=eligible)", p=single) == (
        Fraction(0),
        Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE),
        Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE),
    )


def test_zscore_needs_two_members_and_a_non_zero_spread() -> None:
    """``N < 2`` or a zero sd is invalid output, never an extreme rank (R9; PD44)."""
    flat = Panel(
        decisions=("d0",),
        assets=("A", "B"),
        columns=(
            ("close", ((Fraction(5), Fraction(5)),)),
            ("quote_volume", ((Fraction(1), Fraction(1)),)),
            ("funding_rate", ((Fraction(0), Fraction(0)),)),
            ("eligible", ((True, True),)),
        ),
    )
    assert first_row("zscore(close, universe=eligible)", p=flat) == (
        Missing(MissingMarker.DIVISION_BY_ZERO),
        Missing(MissingMarker.DIVISION_BY_ZERO),
    )
    one_member = Panel(
        decisions=("d0",),
        assets=("A", "B"),
        columns=(
            ("close", ((Fraction(5), Fraction(6)),)),
            ("quote_volume", ((Fraction(1), Fraction(1)),)),
            ("funding_rate", ((Fraction(0), Fraction(0)),)),
            ("eligible", ((True, False),)),
        ),
    )
    assert first_row("zscore(close, universe=eligible)", p=one_member) == (
        Missing(MissingMarker.DIVISION_BY_ZERO),
        Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE),
    )


def test_a_missing_operand_is_skipped_and_carries_its_reason() -> None:
    """PD44: a missing operand skips the instrument from the cross-section with its reason."""
    column = series("rank(ret_1d, universe=eligible)")
    assert isinstance(column[0], Missing)
    assert column[0].reason is MissingReason.PRE_LISTING
    assert column[1] is not None


def test_kleene_logic_for_missing_boolean_operands() -> None:
    """R8 Kleene logic: AND false if either is false, OR true if either is true, NOT unknown."""
    unknown = Missing(MissingReason.PRE_LISTING)
    # t0 A: ret_1d is unobservable (pre_listing) and quote_volume 1000 > 1500 is false.
    assert series("AND(ret_1d > 1/5, quote_volume > 1500)")[0] is False
    # t0 B: pre_listing AND (2000 > 1500 = true) -> unknown, not true and not false.
    assert series("AND(ret_1d > 1/5, quote_volume > 1500)", asset=1)[0] == unknown
    # t0 C: pre_listing OR (500 < 1000 = true) -> true; the true operand dominates.
    assert series("OR(ret_1d < 0, quote_volume < 1000)", asset=2)[0] is True
    # t0 A: pre_listing OR (1000 < 1000 = false) -> unknown.
    assert series("OR(ret_1d < 0, quote_volume < 1000)")[0] == unknown
    assert series("NOT(ret_1d > 1/5)")[0] == unknown
    assert series("NOT(ret_1d > 1/5)")[1] is True
    assert series("NOT(ret_1d > 1/5)", asset=0)[3] is False


def test_extreme_injection_changes_only_the_injected_decision() -> None:
    """An extreme value after the decision cannot move an earlier cell."""
    base = evaluate_all(
        parse_expression("zscore(delta(close, days=1), universe=eligible)"), panel()
    )
    injected_rows = [list(row) for row in CLOSE]
    injected_rows[4][2] = Fraction(1000000)
    injected = Panel(
        decisions=("d0", "d1", "d2", "d3", "d4"),
        assets=("A", "B", "C"),
        columns=(
            ("close", tuple(tuple(row) for row in injected_rows)),
            ("quote_volume", VOLUME),
            ("funding_rate", FUNDING),
            ("eligible", panel().field_values("eligible")),
        ),
    )
    variant = evaluate_all(
        parse_expression("zscore(delta(close, days=1), universe=eligible)"), injected
    )
    assert variant[:4] == base[:4]
    assert variant[4] != base[4]


def test_panel_errors_are_explicit() -> None:
    """A panel that cannot serve a field raises; a non-boolean membership raises."""
    with pytest.raises(KeyError):
        panel().field_values("no_such_field")
    with pytest.raises(IndexError):
        panel().column("close", 99)
    with pytest.raises(ValueError, match="parameter"):
        series("delta(cap, days=1)")
    bad_membership = Panel(
        decisions=("d0",),
        assets=("A",),
        columns=(
            ("close", ((Fraction(5),),)),
            ("eligible", ((Missing(MissingReason.OUTAGE),),)),
        ),
    )
    with pytest.raises(ValueError, match="booleans"):
        series("rank(close, universe=eligible)", p=bad_membership)


def test_canonical_rendering_of_the_library_expressions_is_stable() -> None:
    """A spot check that the library's sources canonicalise to the fixture's spelling."""
    assert canonical_expression(parse_expression("clip(ret_1d, -1/10, 1/4)")) == (
        "clip(ret_1d, -1/10, 1/4)"
    )
    assert canonical_expression(parse_expression("AND(ret_1d > 1/5, quote_volume > 1500)")) == (
        "AND(quote_volume > 1500, ret_1d > 1/5)"
    )
