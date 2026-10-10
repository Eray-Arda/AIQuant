"""D79 price discontinuities (D81): the exact pair test, the windows, the split explanation.

Every value asserted here is the fixture author's expectation of ``tests/fixtures/hand/d79``
(00_inputs.yaml, 01_pair_evaluations.yaml, 07_probes.yaml) or the explicit text of D79/D81; the
module under test is pure, so no window is needed for the pair-level cases.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction

import pytest

from aiquant.calendar.nyse import next_session, sessions
from aiquant.factors.discontinuity import (
    EXCLUSION_CODE,
    EXCLUSION_DETAIL,
    EXCLUSION_REASON_CODE,
    HOLDING_FLAG_CODE,
    LOWVOL_WINDOW_CLOSES,
    MOMENTUM_WINDOW_SPEC,
    PAIR_MEMBERSHIP_SPEC,
    PAIRS_SPEC,
    RATIO_FACTOR,
    REPORT_LISTS_FLAGGED_CASES,
    SPLIT_EXPLANATION_SPEC,
    STAGE_SPEC,
    AcceptedSplit,
    DiscontinuityOutcome,
    DiscontinuityReadings,
    MomentumWindow,
    PairConvention,
    SplitBand,
    SplitDateRule,
    UsableClose,
    WindowEdge,
    evaluate_window,
    flagged_series,
    flagged_series_pairs,
    is_flagged_pair,
    lowvol_window_sessions,
    momentum_window,
    pair_record,
    split_explanations,
    validated_exclusions,
)
from aiquant.factors.errors import FactorError
from aiquant.factors.lowvol import REQUIRED_CLOSES, lowvol_window
from aiquant.factors.months import month_ordinal
from aiquant.storage.reasons import MissingReason

HEADLINE = DiscontinuityReadings()


def day(text: str) -> date:
    return date.fromisoformat(text)


def closes(*rows: tuple[str, str]) -> tuple[UsableClose, ...]:
    """A close series from ``(session, dollars)`` rows."""
    return tuple(UsableClose(day(session), Fraction(value)) for session, value in rows)


def flat_series(start: str, end: str, value: str = "20.00") -> tuple[UsableClose, ...]:
    """A flat close series on every NYSE session of ``[start, end]``."""
    return tuple(
        UsableClose(session, Fraction(value)) for session in sessions(day(start), day(end))
    )


def with_jump(base: tuple[UsableClose, ...], at: str, ratio: str) -> tuple[UsableClose, ...]:
    """The same series with every close on or after ``at`` multiplied by ``ratio``."""
    step = Fraction(ratio)
    factor = Fraction(1)
    out: list[UsableClose] = []
    for close in base:
        if close.session == day(at):
            factor = step
        out.append(UsableClose(close.session, close.close_usd * factor))
    return tuple(out)


def outcome(
    series: tuple[UsableClose, ...],
    *,
    first: str,
    last: str,
    as_of: str,
    readings: DiscontinuityReadings = HEADLINE,
    splits: tuple[AcceptedSplit, ...] = (),
    name: str = "X",
) -> DiscontinuityOutcome:
    return evaluate_window(
        name,
        flagged_series(series),
        window_first_session=day(first),
        window_last_session=day(last),
        as_of=day(as_of),
        readings=readings,
        splits=splits,
    )


def split_10x(effective: str = "2023-07-12", start: str = "2023-07-07") -> AcceptedSplit:
    return AcceptedSplit(effective_date=day(effective), factor=10, uncertain_from_date=day(start))


# ------------------------------------------------------------------ the ratio test (R1, file 01)
def test_exactly_ten_is_flagged() -> None:
    assert is_flagged_pair(Fraction("200.00"), Fraction("20.00")) is True


def test_exactly_one_tenth_is_flagged() -> None:
    assert is_flagged_pair(Fraction("20.00"), Fraction("200.00")) is True


def test_999_and_0101_are_kept() -> None:
    assert is_flagged_pair(Fraction("199.80"), Fraction("20.00")) is False
    assert is_flagged_pair(Fraction("20.02"), Fraction("200.00")) is False


def test_the_two_float_traps_pass_exactly_and_fail_a_float_quotient() -> None:
    """BND_FT10 / BND_FTM10: the exact test flags both, the float64 quotient misses them."""
    # 200.10 / 20.01 is exactly 10; float64 gives 9.999999999999998
    assert is_flagged_pair(Fraction("200.10"), Fraction("20.01")) is True
    assert 200.10 / 20.01 < 10.0
    # 20.17 / 201.70 is exactly 1/10; float64 gives 0.10000000000000002
    assert is_flagged_pair(Fraction("20.17"), Fraction("201.70")) is True
    assert 20.17 / 201.70 > 0.1


def test_the_test_refuses_floats_and_non_positive_closes() -> None:
    with pytest.raises(FactorError, match="MIXED_NUMBER_TYPES"):
        is_flagged_pair(200.0, Fraction("20.00"))  # type: ignore[arg-type]
    with pytest.raises(FactorError, match="EXACT_PATH_REQUIRED"):
        is_flagged_pair(200.0, 20.0, ratio=10.0)  # type: ignore[arg-type]
    with pytest.raises(FactorError, match="positive"):
        is_flagged_pair(Fraction("0"), Fraction("20.00"))


def test_usable_closes_are_positive_exact_numbers() -> None:
    with pytest.raises(FactorError, match="usable close is positive"):
        UsableClose(day("2024-01-02"), Fraction(0))
    with pytest.raises(FactorError, match="exact Fraction"):
        UsableClose(day("2024-01-02"), 20.0)  # type: ignore[arg-type]


def test_a_pair_must_be_flagged_to_have_a_record() -> None:
    series = closes(("2024-01-02", "20.00"), ("2024-01-03", "20.20"))
    with pytest.raises(FactorError, match="not flagged"):
        pair_record(series[0], series[1], readings=HEADLINE)


def test_a_close_series_must_be_ascending_and_unique() -> None:
    with pytest.raises(FactorError, match="strictly ascending"):
        flagged_series(closes(("2024-01-03", "20.00"), ("2024-01-02", "20.00")))
    with pytest.raises(FactorError, match="strictly ascending"):
        flagged_series(closes(("2024-01-02", "20.00"), ("2024-01-02", "20.00")))


# ------------------------------------------------------------- pairs and gaps (R3b, file 01)
def test_a_gap_pair_counts_under_u_and_not_under_ad() -> None:
    """GAP_J: 20.00 on 2023-09-11 to 250.00 on 2023-09-14 (a zero-OHLC row and an absent row)."""
    series = closes(("2023-09-11", "20.00"), ("2023-09-14", "250.00"))
    usable = flagged_series_pairs(series, readings=HEADLINE)
    assert len(usable) == 1
    assert usable[0].counted is True
    assert usable[0].adjacent_sessions is False
    assert usable[0].ratio == Fraction(25, 2)
    adjacent = flagged_series_pairs(
        series, readings=DiscontinuityReadings(pairs=PairConvention.ADJACENT_SESSIONS_ONLY)
    )
    assert len(adjacent) == 1
    assert adjacent[0].counted is False
    assert adjacent[0].explanations == ()


def test_adjacent_sessions_count_under_ad() -> None:
    series = closes(("2023-09-12", "20.00"), ("2023-09-13", "200.00"))
    assert next_session(day("2023-09-12")) == day("2023-09-13")
    for reading in (
        DiscontinuityReadings(),
        DiscontinuityReadings(pairs=PairConvention.ADJACENT_SESSIONS_ONLY),
    ):
        pairs = flagged_series_pairs(series, readings=reading)
        assert len(pairs) == 1
        assert pairs[0].counted is True


# ----------------------------------------------------------------------- the windows (R4)
def test_momentum_windows_a_and_b() -> None:
    d1 = month_ordinal(2024, 1)
    assert momentum_window(d1, MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE) == (
        day("2023-01-31"),
        day("2024-01-31"),
    )
    assert momentum_window(d1, MomentumWindow.MONTH_END_T_MINUS_13_TO_T_MINUS_2) == (
        day("2023-01-31"),
        day("2023-12-29"),
    )
    d2 = month_ordinal(2024, 2)
    assert momentum_window(d2, MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE) == (
        day("2023-02-28"),
        day("2024-02-29"),
    )
    assert momentum_window(d2, MomentumWindow.MONTH_END_T_MINUS_13_TO_T_MINUS_2) == (
        day("2023-02-28"),
        day("2024-01-31"),
    )


def test_the_lowvol_window_is_the_formation_close_and_252_prior_sessions() -> None:
    for decision in ("2024-01-31", "2024-02-29", "2024-03-28", "2024-04-30"):
        first, last = lowvol_window_sessions(day(decision))
        window = lowvol_window(day(decision))
        assert LOWVOL_WINDOW_CLOSES == REQUIRED_CLOSES == 253
        assert (first, last) == (window.anchor_session, window.formation_session)


def test_the_outcome_reports_the_first_unexplained_pair_or_none() -> None:
    calm = outcome(
        flat_series("2023-01-30", "2024-01-31"),
        first="2023-01-31",
        last="2024-01-31",
        as_of="2024-01-31",
    )
    assert calm.flagged is False
    assert calm.first_unexplained is None
    assert calm.unexplained_pairs == ()
    jump = outcome(
        with_jump(flat_series("2023-01-30", "2024-01-31"), "2023-09-13", "10"),
        first="2023-01-31",
        last="2024-01-31",
        as_of="2024-01-31",
    )
    assert jump.flagged is True
    assert jump.first_unexplained == jump.unexplained_pairs[0]
    assert jump.first_unexplained.session == day("2023-09-13")


def test_a_jump_on_the_decision_session_is_read() -> None:
    """TIM_D1END: 20.00 -> 200.00 on d = 2024-01-31 (momentum B and low-vol, D1)."""
    series = with_jump(flat_series("2023-01-30", "2024-01-31"), "2024-01-31", "10")
    d1 = month_ordinal(2024, 1)
    start, end = momentum_window(d1, MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE)
    assert outcome(
        series, first=start.isoformat(), last=end.isoformat(), as_of="2024-01-31"
    ).flagged


def test_a_jump_after_the_decision_session_is_never_read() -> None:
    """TIM_AFTER: the jump on 2024-02-01 is invisible at D1 (no look-ahead)."""
    series = with_jump(flat_series("2023-01-30", "2024-02-29"), "2024-02-01", "10")
    d1 = month_ordinal(2024, 1)
    start, end = momentum_window(d1, MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE)
    first = outcome(series, first=start.isoformat(), last=end.isoformat(), as_of="2024-01-31")
    assert first.evaluations == ()
    assert first.flagged is False
    # at D2 the same jump is inside window B (momentum) and the low-vol window of 2024-02-29
    d2 = month_ordinal(2024, 2)
    start_b, end_b = momentum_window(d2, MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE)
    assert outcome(
        series, first=start_b.isoformat(), last=end_b.isoformat(), as_of="2024-02-29"
    ).flagged
    start_a, end_a = momentum_window(d2, MomentumWindow.MONTH_END_T_MINUS_13_TO_T_MINUS_2)
    assert not outcome(
        series, first=start_a.isoformat(), last=end_a.isoformat(), as_of="2024-02-29"
    ).flagged


def test_a_jump_on_the_first_momentum_month_end_session_is_outside() -> None:
    """TIM_E0228: the pair (02-27, 02-28) has its earlier close before M(t-13) at D2."""
    series = with_jump(flat_series("2023-01-30", "2024-02-29"), "2023-02-28", "10")
    d2 = month_ordinal(2024, 2)
    for window in (
        MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE,
        MomentumWindow.MONTH_END_T_MINUS_13_TO_T_MINUS_2,
    ):
        start, end = momentum_window(d2, window)
        result = outcome(series, first=start.isoformat(), last=end.isoformat(), as_of="2024-02-29")
        assert result.evaluations == ()
        assert result.flagged is False


def test_window_membership_needs_both_closes_when_the_edge_has_a_missing_quote() -> None:
    """PRB_EDGEGAP at D2: the anchor close 2023-02-28 is a zero-OHLC row; the pair spans it."""
    series = closes(("2023-02-27", "20.00"), ("2023-03-01", "200.00"))
    first, last = lowvol_window_sessions(day("2024-02-29"))
    assert first == day("2023-02-28")
    both = outcome(series, first=first.isoformat(), last=last.isoformat(), as_of="2024-02-29")
    assert both.evaluations == ()
    assert both.flagged is False
    later = outcome(
        series,
        first=first.isoformat(),
        last=last.isoformat(),
        as_of="2024-02-29",
        readings=DiscontinuityReadings(edge=WindowEdge.LATER_CLOSE),
    )
    assert later.flagged is True


def test_daily_pairs_not_month_end_levels() -> None:
    """PRB_GRAD: three sessions of x2.2 have no single-session ratio >= 10 (20.00 -> 212.96)."""
    series = closes(
        ("2023-09-12", "20.00"),
        ("2023-09-13", "44.00"),
        ("2023-09-14", "96.80"),
        ("2023-09-15", "212.96"),
        ("2023-09-18", "212.96"),
    )
    assert flagged_series(series).pairs == ()
    # the cumulative rise over the month-end levels is 10.648: the month-end-level reading would
    # exclude; the single-session reading of D79 does not
    assert Fraction("212.96") / Fraction("20.00") >= RATIO_FACTOR


def test_evaluate_window_refuses_a_window_beyond_the_decision_session() -> None:
    series = flat_series("2023-01-30", "2024-01-31")
    with pytest.raises(FactorError, match="only"):
        evaluate_window(
            "X",
            flagged_series(series),
            window_first_session=day("2023-01-31"),
            window_last_session=day("2024-01-31"),
            as_of=day("2024-01-30"),
            readings=HEADLINE,
        )


def test_a_later_extreme_close_cannot_change_a_window_outcome() -> None:
    series = with_jump(flat_series("2023-01-30", "2024-01-31"), "2023-09-13", "10")
    without_later = flagged_series(series)
    extended = flagged_series((*series, UsableClose(day("2024-02-01"), Fraction("100000"))))
    d1 = month_ordinal(2024, 1)
    start, end = momentum_window(d1, MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE)
    first = evaluate_window(
        "X",
        without_later,
        window_first_session=start,
        window_last_session=end,
        as_of=day("2024-01-31"),
        readings=HEADLINE,
    )
    second = evaluate_window(
        "X",
        extended,
        window_first_session=start,
        window_last_session=end,
        as_of=day("2024-01-31"),
        readings=HEADLINE,
    )
    assert first == second
    assert all(e.pair.session <= day("2024-01-31") for e in second.evaluations)


# ------------------------------------------------------------ the split explanation (R6, D81)
def test_a_step_on_the_effective_date_of_a_ten_for_one_split_is_explained() -> None:
    """SPL_10: 100.00 -> 10.00 on 2023-07-12, accepted 10-for-1 of the same date."""
    pair = pair_record(
        UsableClose(day("2023-07-11"), Fraction("100.00")),
        UsableClose(day("2023-07-12"), Fraction("10.00")),
        readings=HEADLINE,
        splits=(split_10x(),),
    )
    assert pair.explained is True
    assert pair.explanations[0].deviation_usd == Fraction(0)
    assert pair.explanations[0].band_usd * 100 == 5  # 0.005 x F dollars = 5 cents


def test_a_step_next_to_a_two_for_one_split_is_not_explained() -> None:
    """SPL_2X: the same 1/10 step next to an accepted 2-for-1 (the factor does not match)."""
    pair = pair_record(
        UsableClose(day("2023-07-11"), Fraction("100.00")),
        UsableClose(day("2023-07-12"), Fraction("10.00")),
        readings=HEADLINE,
        splits=(
            AcceptedSplit(
                effective_date=day("2023-07-12"), factor=2, uncertain_from_date=day("2023-06-27")
            ),
        ),
    )
    assert pair.explained is False
    assert pair.explanations[0].deviation_usd * 100 == 8000  # |10 x 2 - 100| dollars = 8000 cents
    assert pair.explanations[0].band_usd * 100 == 1


def test_a_rise_on_the_effective_date_of_a_ten_for_one_split_is_not_explained() -> None:
    """SPL_UP: 10.00 -> 100.00 next to an accepted 10-for-1 (R6c: forward splits only drop)."""
    pair = pair_record(
        UsableClose(day("2023-07-11"), Fraction("10.00")),
        UsableClose(day("2023-07-12"), Fraction("100.00")),
        readings=HEADLINE,
        splits=(split_10x(),),
    )
    assert pair.explained is False
    assert pair.explanations[0].deviation_usd * 100 == 99000


def test_the_uncertainty_window_reading_keeps_a_step_before_the_effective_date() -> None:
    """PRB_SPL_E1: the step is on 2023-07-11, inside [2023-07-07, 2023-07-12] but not the date."""
    splits = (split_10x(),)
    prev = UsableClose(day("2023-07-10"), Fraction("100.00"))
    cur = UsableClose(day("2023-07-11"), Fraction("10.00"))
    under_w = pair_record(prev, cur, readings=HEADLINE, splits=splits)
    assert under_w.explained is True
    under_x = pair_record(
        prev,
        cur,
        readings=DiscontinuityReadings(split_date=SplitDateRule.EFFECTIVE_DATE),
        splits=splits,
    )
    assert under_x.explained is False


def test_the_band_edge_is_inclusive_in_d1_and_strict_in_d1s() -> None:
    """PRB_SPL_BAND: |10 x 10.00 - 100.05| = 0.05 = 0.005 x 10 exactly."""
    prev = UsableClose(day("2023-07-11"), Fraction("100.05"))
    cur = UsableClose(day("2023-07-12"), Fraction("10.00"))
    for band, expected in (
        (SplitBand.HALF_WIDTH_F, True),
        (SplitBand.STRICTLY_LESS_F, False),
        (SplitBand.HALF_WIDTH_F_PLUS_1, True),
    ):
        pair = pair_record(
            prev,
            cur,
            readings=DiscontinuityReadings(split_band=band),
            splits=(split_10x(),),
        )
        assert pair.explained is expected, band


def test_a_deviation_beyond_the_band_is_never_explained() -> None:
    """PRB_SPL_TOL: 100.00 -> 9.99 deviates by 0.10 dollars from the 1/10 step."""
    pair = pair_record(
        UsableClose(day("2023-07-11"), Fraction("100.00")),
        UsableClose(day("2023-07-12"), Fraction("9.99")),
        readings=HEADLINE,
        splits=(split_10x(),),
    )
    assert pair.explained is False
    for band in (
        SplitBand.HALF_WIDTH_F,
        SplitBand.STRICTLY_LESS_F,
        SplitBand.HALF_WIDTH_F_PLUS_1,
    ):
        assert (
            pair_record(
                UsableClose(day("2023-07-11"), Fraction("100.00")),
                UsableClose(day("2023-07-12"), Fraction("9.99")),
                readings=DiscontinuityReadings(split_band=band),
                splits=(split_10x(),),
            ).explained
            is False
        ), band


def test_an_event_dated_after_the_decision_session_does_not_explain() -> None:
    """R-D79-1: only events dated on or before the decision session are read."""
    prev = UsableClose(day("2023-07-11"), Fraction("100.00"))
    cur = UsableClose(day("2023-07-12"), Fraction("10.00"))
    splits = (
        AcceptedSplit(
            effective_date=day("2023-07-20"), factor=10, uncertain_from_date=day("2023-07-07")
        ),
    )
    # a decision session before the effective date does not know the event
    assert (
        pair_record(prev, cur, readings=HEADLINE, splits=splits, as_of=day("2023-07-19")).explained
        is False
    )
    # the same event at or before the decision session: the step lies in its uncertainty window
    assert (
        pair_record(prev, cur, readings=HEADLINE, splits=splits, as_of=day("2023-07-20")).explained
        is True
    )


def test_an_event_without_an_uncertainty_window_explains_nothing() -> None:
    prev = UsableClose(day("2023-07-11"), Fraction("100.00"))
    cur = UsableClose(day("2023-07-12"), Fraction("10.00"))
    splits = (AcceptedSplit(effective_date=day("2023-07-12"), factor=10),)
    assert pair_record(prev, cur, readings=HEADLINE, splits=splits).explained is False


def test_a_reverse_split_event_never_explains() -> None:
    prev = UsableClose(day("2023-07-11"), Fraction("100.00"))
    cur = UsableClose(day("2023-07-12"), Fraction("10.00"))
    splits = (
        AcceptedSplit(
            effective_date=day("2023-07-12"),
            factor=10,
            uncertain_from_date=day("2023-07-07"),
            kind="reverse_split_signature",
        ),
    )
    assert pair_record(prev, cur, readings=HEADLINE, splits=splits).explained is False


def test_an_accepted_split_needs_a_factor_and_a_window_order() -> None:
    with pytest.raises(FactorError, match="int >= 2"):
        AcceptedSplit(effective_date=day("2023-07-12"), factor=1)
    with pytest.raises(FactorError, match="cannot start after"):
        AcceptedSplit(
            effective_date=day("2023-07-12"), factor=10, uncertain_from_date=day("2023-07-13")
        )


# ------------------------------------------------------------------ the exclusion mapping
def test_the_exclusion_mapping_is_validated() -> None:
    flagged = outcome(
        with_jump(flat_series("2023-01-30", "2024-01-31"), "2023-09-13", "10"),
        first="2023-01-31",
        last="2024-01-31",
        as_of="2024-01-31",
        name="A",
    )
    assert flagged.flagged is True
    assert validated_exclusions({"A": flagged}, ["A", "B"]) == {"A": flagged}
    with pytest.raises(FactorError, match="not an unscreened member"):
        validated_exclusions({"A": flagged}, ["B"])
    with pytest.raises(FactorError, match="stored under"):
        validated_exclusions({"B": flagged}, ["A", "B"])
    calm = outcome(
        flat_series("2023-01-30", "2024-01-31"),
        first="2023-01-31",
        last="2024-01-31",
        as_of="2024-01-31",
        name="A",
    )
    with pytest.raises(FactorError, match="decisive unexplained pair"):
        validated_exclusions({"A": calm}, ["A"])


def test_the_frozen_reading_constants_are_the_d81_words() -> None:
    readings = DiscontinuityReadings()
    assert MOMENTUM_WINDOW_SPEC == readings.momentum_window.value == "B"
    assert PAIRS_SPEC == readings.pairs.value == "U"
    assert PAIR_MEMBERSHIP_SPEC == readings.edge.value == "both"
    assert readings.split_date is SplitDateRule.UNCERTAINTY_WINDOW
    assert readings.split_band is SplitBand.HALF_WIDTH_F
    assert SPLIT_EXPLANATION_SPEC
    assert STAGE_SPEC
    assert REPORT_LISTS_FLAGGED_CASES is True
    assert EXCLUSION_CODE == "price_discontinuity_unverified"
    assert EXCLUSION_DETAIL == "PRICE_DISCONTINUITY_UNVERIFIED"
    assert EXCLUSION_REASON_CODE == MissingReason.UNKNOWN.value == "unknown"
    assert HOLDING_FLAG_CODE == "price_discontinuity_in_holding"
    assert RATIO_FACTOR == 10


# ------------------------------------------------------------------ the rejections
def test_the_readings_and_their_members_are_validated() -> None:
    with pytest.raises(FactorError, match="must be a reading member"):
        DiscontinuityReadings(momentum_window="B")  # type: ignore[arg-type]
    with pytest.raises(FactorError, match="must be a DiscontinuityReadings"):
        pair_record(
            UsableClose(day("2024-01-02"), Fraction("20.00")),
            UsableClose(day("2024-01-03"), Fraction("200.00")),
            readings="headline",  # type: ignore[arg-type]
        )
    with pytest.raises(FactorError, match="must be a DiscontinuityReadings"):
        evaluate_window(
            "X",
            flagged_series(()),
            window_first_session=day("2024-01-02"),
            window_last_session=day("2024-01-03"),
            as_of=day("2024-01-03"),
            readings="headline",  # type: ignore[arg-type]
        )


def test_the_windows_reject_bad_months_sessions_and_bounds() -> None:
    with pytest.raises(FactorError, match="int ordinal"):
        momentum_window(1.0)  # type: ignore[arg-type]
    with pytest.raises(FactorError, match="must be a MomentumWindow"):
        momentum_window(month_ordinal(2024, 1), "B")  # type: ignore[arg-type]
    saturday = day("2024-01-27")
    assert saturday.isoweekday() == 6
    with pytest.raises(FactorError, match="not an NYSE session"):
        lowvol_window_sessions(saturday)


def test_the_rule_rejects_bad_dates_ratios_and_split_kinds() -> None:
    with pytest.raises(FactorError, match=r"must be a datetime\.date"):
        UsableClose("2024-01-02", Fraction("20.00"))  # type: ignore[arg-type]
    with pytest.raises(FactorError, match=r"threshold must be > 1"):
        is_flagged_pair(Fraction("200.00"), Fraction("20.00"), ratio=Fraction(1))
    with pytest.raises(FactorError, match="non-empty string"):
        AcceptedSplit(effective_date=day("2023-07-12"), factor=10, kind="")
    with pytest.raises(FactorError, match="an AcceptedSplit"):
        pair_record(
            UsableClose(day("2023-07-11"), Fraction("100.00")),
            UsableClose(day("2023-07-12"), Fraction("10.00")),
            readings=HEADLINE,
            splits=("SPL_10",),  # type: ignore[arg-type]
        )


def test_pair_record_rejects_bad_closes_and_a_non_later_session() -> None:
    with pytest.raises(FactorError, match="two UsableClose"):
        pair_record(
            UsableClose(day("2024-01-02"), Fraction("20.00")),
            ("2024-01-03", Fraction("200.00")),  # type: ignore[arg-type]
            readings=HEADLINE,
        )
    same_day = UsableClose(day("2024-01-03"), Fraction("200.00"))
    with pytest.raises(FactorError, match="later session"):
        pair_record(same_day, same_day, readings=HEADLINE)


def test_a_non_forward_split_never_explains() -> None:
    prev = UsableClose(day("2023-07-11"), Fraction("100.00"))
    cur = UsableClose(day("2023-07-12"), Fraction("10.00"))
    split = AcceptedSplit(
        effective_date=day("2023-07-12"),
        factor=10,
        uncertain_from_date=day("2023-07-07"),
        kind="post_export_split",
    )
    assert pair_record(prev, cur, readings=HEADLINE, splits=(split,)).explained is False


def test_a_close_series_and_a_window_reject_bad_input() -> None:
    with pytest.raises(FactorError, match="holds UsableClose values"):
        flagged_series((("2024-01-02", Fraction("20.00")),))  # type: ignore[arg-type]
    series = flagged_series(closes(("2024-01-02", "20.00"), ("2024-01-03", "200.00")))
    with pytest.raises(FactorError, match="FlaggedSeries"):
        evaluate_window(
            "X",
            (),  # type: ignore[arg-type]
            window_first_session=day("2024-01-02"),
            window_last_session=day("2024-01-03"),
            as_of=day("2024-01-03"),
            readings=HEADLINE,
        )
    with pytest.raises(FactorError, match="start is after its end"):
        evaluate_window(
            "X",
            series,
            window_first_session=day("2024-01-03"),
            window_last_session=day("2024-01-02"),
            as_of=day("2024-01-03"),
            readings=HEADLINE,
        )


def test_split_explanations_reject_a_non_event() -> None:
    with pytest.raises(FactorError, match="an AcceptedSplit"):
        split_explanations(
            Fraction("100.00"),
            Fraction("10.00"),
            step_session=day("2023-07-12"),
            splits=("SPL_10",),  # type: ignore[arg-type]
            readings=HEADLINE,
        )


def test_the_exclusion_mapping_must_be_a_mapping_of_outcomes() -> None:
    with pytest.raises(FactorError, match="must be a mapping"):
        validated_exclusions(["A"], ["A"])  # type: ignore[arg-type]
    with pytest.raises(FactorError, match="needs a DiscontinuityOutcome"):
        validated_exclusions({"A": "flagged"}, ["A"])  # type: ignore[dict-item]
