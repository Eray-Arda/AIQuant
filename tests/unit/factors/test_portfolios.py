"""WP9 portfolios: ordering (D33), legs (D32), minimum counts (P7), weights, labels, targets."""

from __future__ import annotations

import math
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest

from aiquant.calendar.nyse import CalendarBoundsError
from aiquant.engine.scenario import PORTFOLIO_LABELS, Target
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.months import month_ordinal
from aiquant.factors.portfolios import (
    FUNDED_LEG_WEIGHT,
    MIN_NAMES_PER_LEG,
    MIN_TOTAL_NAMES,
    NO_WP8_SCREENS_SYNTHETIC_ONLY,
    TERMINAL_RECOVERY_FRACTIONS,
    ExclusionRecord,
    FrozenTargets,
    LegName,
    PortfolioLabel,
    PreExclusionReason,
    RebalanceStatus,
    ReturnPath,
    TerminalEvent,
    UnavailableDetail,
    Wp8ScreensNotApplied,
    form_rebalance,
    freeze_targets,
    holding_period_returns,
    leg_size,
    rank_signals,
    resolve_pre_exclusions,
)
from aiquant.factors.tr_index import MissingMonth
from aiquant.storage.reasons import MissingReason


def fr(x: int, y: int = 1) -> Fraction:
    return Fraction(x, y)


def signals_n(n: int) -> dict[str, Fraction]:
    return {f"S{i:04d}": fr(i, 1000) for i in range(1, n + 1)}


def test_constants_cite_the_guide() -> None:
    assert MIN_TOTAL_NAMES == 100
    assert MIN_NAMES_PER_LEG == 20
    assert fr(1, 2) == FUNDED_LEG_WEIGHT  # [G p.9]


def test_label_spellings_match_the_wp3_engine() -> None:
    assert {m.value for m in PortfolioLabel} == set(PORTFOLIO_LABELS)
    assert {m.value for m in ReturnPath} == {
        "ACADEMIC_CLOSE_TO_CLOSE_GROSS",
        "NEXT_OPEN_EXECUTION",
    }


@pytest.mark.parametrize(
    ("n", "k"),
    [
        (0, 0),
        (4, 0),
        (5, 1),
        (99, 19),
        (100, 20),
        (101, 20),
        (104, 20),
        (105, 21),
        (109, 21),
        (110, 22),
    ],
)
def test_leg_size_is_floor_of_a_fifth(n: int, k: int) -> None:
    assert leg_size(n) == k


@pytest.mark.parametrize("bad", [True, 1.0, "100", None])
def test_leg_size_rejects_non_int(bad: Any) -> None:
    with pytest.raises(TypeError):
        leg_size(bad)


def test_leg_size_rejects_negative() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        leg_size(-1)


def test_rank_orders_by_signal_descending_then_id_ascending() -> None:
    signals = {"C": fr(1), "A": fr(3), "B": fr(1), "D": fr(2), "E": fr(3)}
    ranked = rank_signals(signals, 1)
    assert [r.id for r in ranked] == ["A", "E", "D", "B", "C"]
    assert [r.position for r in ranked] == [1, 2, 3, 4, 5]
    assert [r.leg for r in ranked] == [
        LegName.WINNER,
        LegName.MIDDLE,
        LegName.MIDDLE,
        LegName.MIDDLE,
        LegName.LOSER,
    ]
    # the tie at the loser boundary puts the LARGER id at the lower position (D33)
    assert ranked[-1].id == "C"


def test_rank_ids_compare_as_code_point_strings() -> None:
    ranked = rank_signals({"S10": fr(0), "S9": fr(0), "S2": fr(0)}, 0)
    assert [r.id for r in ranked] == ["S10", "S2", "S9"]  # not numeric


def test_rank_zero_legs_and_empty() -> None:
    assert rank_signals({}, 0) == ()
    assert all(r.leg is LegName.MIDDLE for r in rank_signals({"A": fr(1), "B": fr(2)}, 0))


def test_rank_refuses_float64_signals_even_when_they_would_tie() -> None:
    """D53: the float path never chooses leg members, so rank_signals takes Fraction only."""
    with pytest.raises(FactorError) as caught:
        rank_signals({"B": 0.0, "A": -0.0, "C": 0.5}, 0)  # type: ignore[arg-type]
    assert caught.value.code is FactorErrorCode.EXACT_PATH_REQUIRED


def test_rank_negative_zero_is_not_a_fraction_tie_problem() -> None:
    """An exact zero is one number: ties between zeros are broken by id, never by a sign bit."""
    ranked = rank_signals({"B": fr(0), "A": fr(0, 7), "C": fr(1, 2)}, 0)
    assert [r.id for r in ranked] == ["C", "A", "B"]


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_rank_refuses_non_finite_float_signals(bad: float) -> None:
    with pytest.raises(FactorError) as caught:
        rank_signals({"A": 1.0, "B": bad}, 0)  # type: ignore[arg-type]
    assert caught.value.code is FactorErrorCode.EXACT_PATH_REQUIRED


def test_rank_rejects_mixed_types_ints_and_bad_ids() -> None:
    with pytest.raises(FactorError) as caught:
        rank_signals({"A": fr(1), "B": 1.0}, 0)
    assert caught.value.code is FactorErrorCode.MIXED_NUMBER_TYPES
    with pytest.raises(TypeError):
        rank_signals({"A": 1}, 0)  # type: ignore[dict-item]
    with pytest.raises(FactorError):
        rank_signals({"": fr(1)}, 0)


@pytest.mark.parametrize("legs", [-1, 3, True, 1.5])
def test_rank_rejects_bad_leg_size(legs: Any) -> None:
    with pytest.raises(FactorError) as caught:
        rank_signals({"A": fr(1), "B": fr(2), "C": fr(3), "D": fr(4)}, legs)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_available_at_exactly_100_names() -> None:
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    assert outcome.status is RebalanceStatus.AVAILABLE
    assert outcome.available
    assert outcome.reason_code is None
    assert outcome.details == ()
    assert outcome.leg_size == 20
    assert outcome.eligible_count == 100
    assert outcome.winners == tuple(f"S{i:04d}" for i in range(100, 80, -1))
    assert outcome.losers == tuple(f"S{i:04d}" for i in range(20, 0, -1))
    assert sum(1 for r in outcome.ranking if r.leg is LegName.MIDDLE) == 60


@pytest.mark.parametrize("n", [0, 1, 19, 20, 50, 99])
def test_unavailable_below_100_names_p7(n: int) -> None:
    outcome = form_rebalance(
        signals_n(n), universe_count=n + 3, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    assert outcome.status is RebalanceStatus.UNAVAILABLE
    assert not outcome.available
    assert outcome.reason_code is MissingReason.UNKNOWN
    # both tests fail below 100 names under floor (k >= 20 iff N >= 100), in sorted order
    assert outcome.details == (
        UnavailableDetail.BELOW_MIN_LEG_NAMES,
        UnavailableDetail.BELOW_MIN_TOTAL_NAMES,
    )
    assert [d.value for d in outcome.details] == sorted(d.value for d in outcome.details)
    assert outcome.winners is None
    assert outcome.losers is None
    assert outcome.economic is None
    assert outcome.funded is None
    assert outcome.ranking == ()
    assert outcome.leg_size == n // 5
    assert outcome.universe_count == n + 3
    assert outcome.eligible_count == n


def test_leg_test_alone_cannot_bind_when_total_passes() -> None:
    """N >= 100 implies k >= 20: no outcome has only BELOW_MIN_LEG_NAMES with N >= 100."""
    for n in (100, 101, 104, 105):
        assert (
            form_rebalance(
                signals_n(n), universe_count=n, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
            ).details
            == ()
        )


def test_fraction_excluded_p8() -> None:
    outcome = form_rebalance(
        signals_n(120), universe_count=150, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    assert outcome.fraction_excluded == fr(30, 150) == fr(1, 5)
    assert (
        form_rebalance(
            {}, universe_count=0, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
        ).fraction_excluded
        is None
    )  # undefined, never 0
    assert (
        form_rebalance({}, universe_count=0, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY).details
        != ()
    )


@pytest.mark.parametrize("bad", [99, -1, True, 100.0, "100"])
def test_universe_count_must_cover_the_eligible_names(bad: Any) -> None:
    with pytest.raises(FactorError) as caught:
        form_rebalance(
            signals_n(100), universe_count=bad, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
        )
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_weights_economic_and_funded_conventions() -> None:
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    economic = outcome.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
    funded = outcome.weights_for(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    assert economic.label is PortfolioLabel.ECONOMIC_FACTOR_SPREAD
    assert economic.gross_exposure == 2
    assert (economic.winner_weight, economic.loser_weight) == (fr(1, 20), fr(-1, 20))
    assert funded.label is PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO
    assert funded.gross_exposure == 1
    assert (funded.winner_weight, funded.loser_weight) == (fr(1, 40), fr(-1, 40))
    for name in outcome.winners or ():
        assert funded.weights[name] == economic.weights[name] / 2 > 0
    for name in outcome.losers or ():
        assert funded.weights[name] == economic.weights[name] / 2 < 0
    assert len(economic.weights) == 40  # the middle names are not weighted (zero by absence)
    with pytest.raises(TypeError):
        economic.weights["S0001"] = fr(1)  # type: ignore[index]


def test_weights_for_accepts_label_strings_and_rejects_unknown() -> None:
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    assert outcome.weights_for("FUNDED_RESEARCH_PORTFOLIO").gross_exposure == 1
    for bad in ("funded", "", "ECONOMIC", None):
        with pytest.raises(FactorError) as caught:
            outcome.weights_for(bad)  # type: ignore[arg-type]
        assert caught.value.code is FactorErrorCode.UNKNOWN_PORTFOLIO_LABEL


def test_weights_for_unavailable_outcome_raises() -> None:
    outcome = form_rebalance(
        signals_n(50), universe_count=50, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    with pytest.raises(FactorError) as caught:
        outcome.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
    assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE


def test_float_signals_cannot_form_a_rebalance_d53() -> None:
    """Review M1: float64 signals are refused by the production formation, structurally."""
    floats = {k: float(v) for k, v in signals_n(130).items()}
    with pytest.raises(FactorError) as caught:
        form_rebalance(floats, universe_count=130, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY)  # type: ignore[arg-type]
    assert caught.value.code is FactorErrorCode.EXACT_PATH_REQUIRED


def test_form_rebalance_rejects_bad_signals() -> None:
    with pytest.raises(FactorError):
        form_rebalance(
            {"A": math.nan}, universe_count=1, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
        )
    with pytest.raises(FactorError):
        form_rebalance(
            {"A": fr(1), "B": 2.0}, universe_count=2, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
        )


def test_holding_period_returns_hand_values() -> None:
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    returns: dict[str, Any] = {f"S{i:04d}": fr(0) for i in range(1, 101)}
    for name in outcome.winners or ():
        returns[name] = fr(1, 10)
    for name in outcome.losers or ():
        returns[name] = fr(-1, 20)
    result = holding_period_returns(outcome, returns)
    assert result.path is ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS
    assert result.r_high == fr(1, 10)
    assert result.r_low == fr(-1, 20)
    assert result.economic_spread == fr(3, 20)
    assert result.funded_return == fr(3, 40) == result.economic_spread / 2


def test_holding_period_returns_float_path_and_middle_names_do_not_matter() -> None:
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    returns: dict[str, Any] = {}
    for name in (*(outcome.winners or ()), *(outcome.losers or ())):
        returns[name] = 0.01
    returns["S0050"] = MissingMonth(MissingReason.NO_TRADE)  # a middle name: irrelevant
    result = holding_period_returns(outcome, returns)
    assert abs(result.r_high - 0.01) <= 1e-10
    assert abs(result.economic_spread - 0.0) <= 1e-10


def test_missing_leg_return_raises_never_zero_never_dropped_u3() -> None:
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    winner = (outcome.winners or ())[0]
    full = {n: fr(1, 100) for n in (*(outcome.winners or ()), *(outcome.losers or ()))}
    absent = {k: v for k, v in full.items() if k != winner}
    with pytest.raises(FactorError) as caught:
        holding_period_returns(outcome, absent)  # type: ignore[arg-type]
    assert caught.value.code is FactorErrorCode.MISSING_HOLDING_RETURN
    assert "absent" in str(caught.value)
    marked: dict[str, Any] = {**full, winner: MissingMonth(MissingReason.TERMINATED)}
    with pytest.raises(FactorError) as caught2:
        holding_period_returns(outcome, marked)
    assert caught2.value.code is FactorErrorCode.MISSING_HOLDING_RETURN
    assert "terminated" in str(caught2.value)


def test_holding_period_returns_refuses_unavailable_and_mixed_types() -> None:
    with pytest.raises(FactorError) as caught:
        holding_period_returns(
            form_rebalance(
                signals_n(10), universe_count=10, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
            ),
            {},
        )
    assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    names = [*(outcome.winners or ()), *(outcome.losers or ())]
    mixed: dict[str, Any] = {n: fr(1, 100) for n in names}
    mixed[names[0]] = 0.01
    with pytest.raises(FactorError) as caught2:
        holding_period_returns(outcome, mixed)
    assert caught2.value.code is FactorErrorCode.MIXED_NUMBER_TYPES


F = month_ordinal(2024, 1)


def test_freeze_targets_funded_and_economic() -> None:
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    funded = freeze_targets(
        outcome, formation_month=F, label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO
    )
    assert funded.decision_date == date(2024, 1, 31)
    assert funded.formation_month == F
    assert funded.holding_month == F + 1
    assert funded.path is ReturnPath.NEXT_OPEN_EXECUTION
    assert sum(funded.weights.values()) == 0
    assert sum(abs(w) for w in funded.weights.values()) == 1
    economic = freeze_targets(outcome, formation_month=F, label="ECONOMIC_FACTOR_SPREAD")
    assert economic.portfolio_label is PortfolioLabel.ECONOMIC_FACTOR_SPREAD
    assert sum(abs(w) for w in economic.weights.values()) == 2
    assert {n: w / 2 for n, w in economic.weights.items()} == dict(funded.weights)


def test_freeze_targets_refuses_unavailable_and_unknown_label_and_bad_month() -> None:
    small = form_rebalance(
        signals_n(60), universe_count=60, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    with pytest.raises(FactorError) as caught:
        freeze_targets(small, formation_month=F, label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE
    ok = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    with pytest.raises(FactorError) as caught2:
        freeze_targets(ok, formation_month=F, label="nope")
    assert caught2.value.code is FactorErrorCode.UNKNOWN_PORTFOLIO_LABEL
    with pytest.raises(CalendarBoundsError):
        freeze_targets(
            ok, formation_month=month_ordinal(2027, 1), label="FUNDED_RESEARCH_PORTFOLIO"
        )


def test_wp3_target_is_exact_sorted_and_typed() -> None:
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    frozen = freeze_targets(
        outcome, formation_month=F, label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO
    )
    target = frozen.wp3_target()
    assert isinstance(target, Target)
    assert target.decision_date == "2024-01-31"
    assert list(target.weights) == sorted(target.weights)
    assert set(target.weights.values()) == {fr(1, 40), fr(-1, 40)}


def test_wp3_target_entry_is_exact_decimal_document_form() -> None:
    outcome = form_rebalance(
        signals_n(100), universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    entry = freeze_targets(
        outcome, formation_month=F, label="FUNDED_RESEARCH_PORTFOLIO"
    ).wp3_target_entry()
    assert entry["decision_date"] == "2024-01-31"
    weights = entry["weights"]
    assert isinstance(weights, dict)
    assert list(weights) == sorted(weights)
    assert set(weights.values()) == {Decimal("0.025"), Decimal("-0.025")}
    assert all(isinstance(w, Decimal) for w in weights.values())
    fragment = freeze_targets(
        outcome, formation_month=F, label="ECONOMIC_FACTOR_SPREAD"
    ).wp3_inputs_fragment()
    assert fragment["portfolio_label"] == "ECONOMIC_FACTOR_SPREAD"
    assert fragment["targets"] == [
        freeze_targets(
            outcome, formation_month=F, label="ECONOMIC_FACTOR_SPREAD"
        ).wp3_target_entry()
    ]


@pytest.mark.parametrize("n", [125, 160, 320, 500])
def test_wp3_entry_decimals_are_exact_for_terminating_weights(n: int) -> None:
    """k = 25, 32, 64, 100: weights 1/k have a finite decimal expansion."""
    outcome = form_rebalance(
        signals_n(n), universe_count=n, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    k = n // 5
    entry = freeze_targets(
        outcome, formation_month=F, label="ECONOMIC_FACTOR_SPREAD"
    ).wp3_target_entry()
    weights: Any = entry["weights"]
    assert {Fraction(w) for w in weights.values()} == {fr(1, k), fr(-1, k)}
    funded = freeze_targets(outcome, formation_month=F, label="FUNDED_RESEARCH_PORTFOLIO")
    funded_weights: Any = funded.wp3_target_entry()["weights"]
    assert {Fraction(w) for w in funded_weights.values()} == {fr(1, 2 * k), fr(-1, 2 * k)}


def test_wp3_entry_rejects_non_terminating_weights_but_typed_target_is_exact() -> None:
    outcome = form_rebalance(
        signals_n(105), universe_count=105, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )  # k = 21, weight 1/21
    frozen = freeze_targets(outcome, formation_month=F, label="ECONOMIC_FACTOR_SPREAD")
    with pytest.raises(FactorError) as caught:
        frozen.wp3_target_entry()
    assert caught.value.code is FactorErrorCode.NON_TERMINATING_WEIGHT
    with pytest.raises(FactorError):
        frozen.wp3_inputs_fragment()
    assert set(frozen.wp3_target().weights.values()) == {fr(1, 21), fr(-1, 21)}


def test_terminating_decimal_is_exact_without_context_rounding() -> None:
    from aiquant.factors.portfolios import _terminating_decimal

    assert _terminating_decimal(Fraction(1, 2**40)) == Decimal(1) / Decimal(2**40)
    assert Fraction(_terminating_decimal(Fraction(1, 2**60))) == Fraction(1, 2**60)  # 60 digits
    assert _terminating_decimal(Fraction(-3, 8)) == Decimal("-0.375")
    assert _terminating_decimal(Fraction(0)) == Decimal(0)
    assert _terminating_decimal(Fraction(7)) == Decimal(7)
    with pytest.raises(FactorError):
        _terminating_decimal(Fraction(1, 3))


@pytest.mark.parametrize(
    "weights",
    [
        {"A": fr(1, 2), "B": fr(-1, 2)},  # funded exposure for an economic label
        {"A": fr(1), "B": fr(-1, 2)},  # not net zero
        {},  # no exposure at all
    ],
)
def test_frozen_targets_validate_exposure_against_the_label(weights: dict[str, Fraction]) -> None:
    with pytest.raises(FactorError) as caught:
        FrozenTargets(date(2024, 1, 31), F, F + 1, PortfolioLabel.ECONOMIC_FACTOR_SPREAD, weights)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_frozen_targets_validate_funded_exposure() -> None:
    with pytest.raises(FactorError):
        FrozenTargets(
            date(2024, 1, 31),
            F,
            F + 1,
            PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO,
            {"A": fr(1), "B": fr(-1)},
        )
    ok = FrozenTargets(
        date(2024, 1, 31),
        F,
        F + 1,
        PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO,
        {"A": fr(1, 2), "B": fr(-1, 2)},
    )
    assert ok.wp3_target_entry()["weights"] == {"A": Decimal("0.5"), "B": Decimal("-0.5")}


# ---------------------------------------------------------------- D54: the WP8 gate (review M2)

GATE = NO_WP8_SCREENS_SYNTHETIC_ONLY


def screened(reason: PreExclusionReason = PreExclusionReason.PRICE_BELOW_MIN) -> ExclusionRecord:
    return ExclusionRecord(reason)


def test_a_screened_name_with_a_valid_signal_is_never_ranked_and_raises_fraction_excluded() -> None:
    """S0105 has the HIGHEST signal and a valid one, but failed the WP8 price screen.

    Without the screen: N = 105, k = 21, S0105 is the first winner. With it: N = 104, k = 20 (floor
    of 104/5), the winners are S0104..S0085, U = 105 and fraction_excluded = (105 - 104)/105.
    """
    outcome = form_rebalance(signals_n(105), universe_count=105, pre_excluded={"S0105": screened()})
    assert "S0105" not in {r.id for r in outcome.ranking}
    assert "S0105" not in (outcome.winners or ())
    assert outcome.eligible_count == 104
    assert outcome.universe_count == 105
    assert outcome.post_screen_count == 104
    assert outcome.leg_size == 20
    assert outcome.winners == tuple(f"S{i:04d}" for i in range(104, 84, -1))
    assert outcome.fraction_excluded == fr(1, 105)
    assert outcome.pre_exclusions["S0105"].reason is PreExclusionReason.PRICE_BELOW_MIN
    assert dict(outcome.screen_exclusions_by_reason) == {PreExclusionReason.PRICE_BELOW_MIN: 1}
    assert outcome.signal_excluded_count == 0
    assert outcome.wp8_screens_applied is True
    unscreened = form_rebalance(signals_n(105), universe_count=105, pre_excluded=GATE)
    assert unscreened.winners is not None
    assert unscreened.winners[0] == "S0105"  # the screen really changed the outcome
    assert unscreened.fraction_excluded == 0
    assert unscreened.wp8_screens_applied is False


def test_the_100_20_rule_applies_to_the_per_factor_eligible_count_d59_u10() -> None:
    """101 valid signals: screening one leaves N = 100 (available); screening two leaves 99."""
    ok = form_rebalance(signals_n(101), universe_count=101, pre_excluded={"S0101": screened()})
    assert ok.available
    assert ok.eligible_count == 100
    assert ok.leg_size == 20
    two = {"S0101": screened(), "S0100": screened(PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN)}
    blocked = form_rebalance(signals_n(101), universe_count=101, pre_excluded=two)
    assert not blocked.available
    assert blocked.eligible_count == 99
    assert blocked.details == (
        UnavailableDetail.BELOW_MIN_LEG_NAMES,
        UnavailableDetail.BELOW_MIN_TOTAL_NAMES,
    )
    assert blocked.ranking == ()
    assert blocked.winners is None
    assert blocked.fraction_excluded == fr(2, 101)  # never filled with other names


def test_screen_failures_without_a_signal_count_in_u_and_the_breakdown_sums_to_u_minus_n() -> None:
    pre = {
        "X1": screened(PreExclusionReason.PRICE_BELOW_MIN),
        "X2": screened(PreExclusionReason.PRICE_BELOW_MIN),
        "X3": ExclusionRecord(
            PreExclusionReason.DOLLAR_VOLUME_WINDOW_INCOMPLETE,
            data_level_reason=MissingReason.OUTAGE,
        ),
        "X4": ExclusionRecord(
            PreExclusionReason.PRICE_UNSUPPORTED_RAW_CLOSE,
            (
                PreExclusionReason.PRICE_UNSUPPORTED_RAW_CLOSE,
                PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN,
            ),
        ),
    }
    # 100 ranked + 4 screened + 3 names without a valid signal = U 107
    outcome = form_rebalance(signals_n(100), universe_count=107, pre_excluded=pre)
    assert outcome.universe_count == 107
    assert outcome.post_screen_count == 103
    assert outcome.eligible_count == 100
    assert outcome.signal_excluded_count == 3
    assert outcome.fraction_excluded == fr(7, 107)
    by_reason = dict(outcome.screen_exclusions_by_reason)
    assert by_reason == {
        PreExclusionReason.PRICE_BELOW_MIN: 2,
        PreExclusionReason.PRICE_UNSUPPORTED_RAW_CLOSE: 1,
        PreExclusionReason.DOLLAR_VOLUME_WINDOW_INCOMPLETE: 1,
    }
    assert sum(by_reason.values()) + outcome.signal_excluded_count == (
        outcome.universe_count - outcome.eligible_count
    )
    assert list(outcome.pre_exclusions) == ["X1", "X2", "X3", "X4"]  # ascending id
    # the primary reason is the first failing screen (P-W4); all failures are kept
    assert outcome.pre_exclusions["X4"].failing_reasons == (
        PreExclusionReason.PRICE_UNSUPPORTED_RAW_CLOSE,
        PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN,
    )
    assert outcome.pre_exclusions["X3"].data_level_reason is MissingReason.OUTAGE


def test_universe_must_cover_ranked_plus_pre_excluded_names() -> None:
    with pytest.raises(FactorError) as caught:
        form_rebalance(signals_n(100), universe_count=100, pre_excluded={"X1": screened()})
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR
    form_rebalance(signals_n(100), universe_count=101, pre_excluded={"X1": screened()})


def test_the_pre_exclusion_mapping_of_the_outcome_is_read_only() -> None:
    outcome = form_rebalance(signals_n(100), universe_count=101, pre_excluded={"X1": screened()})
    with pytest.raises(TypeError):
        outcome.pre_exclusions["X2"] = screened()  # type: ignore[index]
    with pytest.raises(TypeError):
        outcome.screen_exclusions_by_reason[PreExclusionReason.PRICE_BELOW_MIN] = 5  # type: ignore[index]


def test_the_wp8_gate_is_a_mandatory_explicit_argument() -> None:
    with pytest.raises(TypeError):
        form_rebalance(signals_n(100), universe_count=100)  # type: ignore[call-arg]
    for missing in (None, "none", [], 0, ()):
        with pytest.raises(FactorError) as caught:
            form_rebalance(
                signals_n(100),
                universe_count=100,
                pre_excluded=missing,  # type: ignore[arg-type]
            )
        assert caught.value.code is FactorErrorCode.WP8_GATE_REQUIRED


def test_empty_mapping_means_screens_applied_and_the_sentinel_means_not_applied() -> None:
    applied = form_rebalance(signals_n(100), universe_count=100, pre_excluded={})
    synthetic = form_rebalance(signals_n(100), universe_count=100, pre_excluded=GATE)
    assert applied.wp8_screens_applied is True
    assert synthetic.wp8_screens_applied is False
    assert applied.winners == synthetic.winners
    assert isinstance(GATE, Wp8ScreensNotApplied)
    assert resolve_pre_exclusions(GATE) == ({}, False)


@pytest.mark.parametrize("bad", ["price_below_min", None, 3, (PreExclusionReason.PRICE_BELOW_MIN,)])
def test_pre_exclusion_values_must_be_exclusion_records(bad: Any) -> None:
    with pytest.raises(FactorError) as caught:
        form_rebalance(signals_n(100), universe_count=101, pre_excluded={"X1": bad})
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR
    with pytest.raises(FactorError) as caught2:
        form_rebalance(signals_n(100), universe_count=101, pre_excluded={"": screened()})
    assert caught2.value.code is FactorErrorCode.SCHEMA_ERROR


def test_exclusion_record_validation_follows_p_w2_and_p_w4() -> None:
    price, coverage, median = (
        PreExclusionReason.PRICE_BELOW_MIN,
        PreExclusionReason.DOLLAR_VOLUME_WINDOW_INCOMPLETE,
        PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN,
    )
    assert ExclusionRecord(price).failing_reasons == (price,)
    assert ExclusionRecord(price, (price, coverage)).failing_reasons == (price, coverage)
    assert ExclusionRecord(price, (price, median)).failing_reasons == (price, median)
    bad_records: list[Any] = [
        lambda: ExclusionRecord("price_below_min"),  # type: ignore[arg-type]
        lambda: ExclusionRecord(price, (median,)),  # primary reason must come first
        lambda: ExclusionRecord(median, (median, price)),  # order is price, coverage, median
        lambda: ExclusionRecord(coverage, (coverage, median, median)),  # one reason per stage
        lambda: ExclusionRecord(
            PreExclusionReason.PRICE_BAND_STRADDLES_5USD,
            (PreExclusionReason.PRICE_BAND_STRADDLES_5USD, price),
        ),  # two price reasons are one stage
        lambda: ExclusionRecord(price, ("price_below_min",)),  # type: ignore[arg-type]
        lambda: ExclusionRecord(price, data_level_reason="outage"),  # type: ignore[arg-type]
    ]
    for make in bad_records:
        with pytest.raises(FactorError) as caught:
            make()
        assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_pre_exclusion_vocabulary_is_the_p_w2_screen_codes() -> None:
    assert {r.value for r in PreExclusionReason} == {
        "price_below_min",
        "price_unsupported_raw_close",
        "price_band_straddles_5usd",
        "dollar_volume_window_incomplete",
        "dollar_volume_below_min",
    }


# ---------------------------------------------------- D55: terminal events in the holding month

WINNER = "S0100"  # strongest signal in signals_n(100): a winner (economic 1/20, funded 1/40)
LOSER = "S0020"  # a loser (positions 81..100 are S0020..S0001)


def leg_returns_100() -> tuple[Any, dict[str, Any]]:
    """Winners +10 percent, losers -5 percent, everybody else 0 (hand values of the tests above)."""
    outcome = form_rebalance(signals_n(100), universe_count=100, pre_excluded=GATE)
    returns: dict[str, Any] = {f"S{i:04d}": fr(0) for i in range(1, 101)}
    for name in outcome.winners or ():
        returns[name] = fr(1, 10)
    for name in outcome.losers or ():
        returns[name] = fr(-1, 20)
    return outcome, returns


def test_terminal_recovery_fractions_are_the_d55_values() -> None:
    assert (Fraction(1), Fraction(7, 10), Fraction(0)) == TERMINAL_RECOVERY_FRACTIONS


def test_terminal_winner_three_scenarios_side_by_side_hand_derived() -> None:
    """S0100 (a winner) terminates in the holding month: P_start 50, last valid close 40, one
    dividend of 1 paid before. Holding return = (f x 40 + 1)/50 - 1 (WP3 C12: f x last valid close;
    dividends ex before the event are cash first, C01/C07).

        f = 1.0: (40 + 1)/50 - 1       = 41/50 - 1 = -9/50
        f = 0.7: (28 + 1)/50 - 1       = 29/50 - 1 = -21/50
        f = 0.0: (0 + 1)/50 - 1        = 1/50 - 1  = -49/50

    R_high = (19 x 1/10 + r)/20 = (95/50 + r)/20:
        f = 1.0: (95 - 9)/50/20  = 86/1000 = 43/500
        f = 0.7: (95 - 21)/50/20 = 74/1000 = 37/500
        f = 0.0: (95 - 49)/50/20 = 46/1000 = 23/500
    R_low = -1/20 = -25/500, so the spread is R_high + 25/500 and the funded return half of it:
        f = 1.0: 68/500 = 17/125, funded 17/250
        f = 0.7: 62/500 = 31/250, funded 31/500
        f = 0.0: 48/500 = 12/125, funded 6/125
    """
    outcome, returns = leg_returns_100()
    returns[WINNER] = MissingMonth(MissingReason.TERMINATED)
    event = TerminalEvent(date(2024, 2, 14), fr(50), fr(40), fr(1))
    result = holding_period_returns(outcome, returns, terminal_events={WINNER: event})
    assert result.path is ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS
    assert result.resolved is None
    assert result.has_unresolved_terminal_exposure
    scenarios = result.terminal_scenarios
    assert [s.recovery_fraction for s in scenarios] == [fr(1), fr(7, 10), fr(0)]
    assert [dict(s.terminal_returns) for s in scenarios] == [
        {WINNER: fr(-9, 50)},
        {WINNER: fr(-21, 50)},
        {WINNER: fr(-49, 50)},
    ]
    assert [s.returns.r_high for s in scenarios] == [fr(43, 500), fr(37, 500), fr(23, 500)]
    assert [s.returns.r_low for s in scenarios] == [fr(-1, 20)] * 3
    assert [s.returns.economic_spread for s in scenarios] == [fr(17, 125), fr(31, 250), fr(12, 125)]
    assert [s.returns.funded_return for s in scenarios] == [fr(17, 250), fr(31, 500), fr(6, 125)]
    (exposure,) = result.terminal_exposure
    assert (exposure.security_id, exposure.leg) == (WINNER, LegName.WINNER)
    assert (exposure.economic_weight, exposure.funded_weight) == (fr(1, 20), fr(1, 40))
    assert exposure.event is event
    assert result.affected_gross_economic == fr(1, 20)
    assert result.affected_gross_funded == fr(1, 40)


def test_terminal_loser_three_scenarios_side_by_side_hand_derived() -> None:
    """S0020 (a loser, held short) terminates: P_start 20, last valid close 4, no dividend.

        f = 1.0: 4/20 - 1   = -4/5
        f = 0.7: 2.8/20 - 1 = 7/50 - 1 = -43/50
        f = 0.0: 0/20 - 1   = -1
    R_low = (19 x (-1/20) + r)/20 = (-19/20 + r)/20:
        f = 1.0: (-19/20 - 16/20)/20 = -35/400 = -7/80
        f = 0.7: (-95/100 - 86/100)/20 = -181/2000
        f = 0.0: (-19/20 - 20/20)/20 = -39/400
    R_high = 1/10, spread = 1/10 - R_low:
        f = 1.0: 8/80 + 7/80 = 15/80 = 3/16, funded 3/32
        f = 0.7: 200/2000 + 181/2000 = 381/2000, funded 381/4000
        f = 0.0: 40/400 + 39/400 = 79/400, funded 79/800
    """
    outcome, returns = leg_returns_100()
    returns[LOSER] = MissingMonth(MissingReason.TERMINATED)
    event = TerminalEvent(date(2024, 2, 20), fr(20), fr(4), fr(0))
    result = holding_period_returns(outcome, returns, terminal_events={LOSER: event})
    scenarios = result.terminal_scenarios
    assert [dict(s.terminal_returns) for s in scenarios] == [
        {LOSER: fr(-4, 5)},
        {LOSER: fr(-43, 50)},
        {LOSER: fr(-1)},
    ]
    assert [s.returns.r_low for s in scenarios] == [fr(-7, 80), fr(-181, 2000), fr(-39, 400)]
    assert [s.returns.r_high for s in scenarios] == [fr(1, 10)] * 3
    assert [s.returns.economic_spread for s in scenarios] == [fr(3, 16), fr(381, 2000), fr(79, 400)]
    assert [s.returns.funded_return for s in scenarios] == [fr(3, 32), fr(381, 4000), fr(79, 800)]
    (exposure,) = result.terminal_exposure
    assert (exposure.leg, exposure.economic_weight, exposure.funded_weight) == (
        LegName.LOSER,
        fr(-1, 20),
        fr(-1, 40),
    )


def test_two_terminal_names_one_per_leg_with_an_absent_return() -> None:
    """Winner S0100 (f = 0: r = (0 + 1)/50 - 1 = -49/50) and loser S0020 (f = 0: r = -1):

    R_high = (95/50 - 49/50)/20 = 23/500; R_low = (-19/20 - 1)/20 = -39/400;
    spread = 23/500 + 39/400 = 92/2000 + 195/2000 = 287/2000; funded 287/4000.
    The winner's return is ABSENT from the mapping (not just marked): a supplied event explains it.
    """
    outcome, returns = leg_returns_100()
    del returns[WINNER]
    returns[LOSER] = MissingMonth(MissingReason.TERMINATED)
    events = {
        WINNER: TerminalEvent(date(2024, 2, 14), fr(50), fr(40), fr(1)),
        LOSER: TerminalEvent(date(2024, 2, 20), fr(20), fr(4), fr(0)),
    }
    result = holding_period_returns(outcome, returns, terminal_events=events)
    zero = result.terminal_scenarios[2]
    assert zero.recovery_fraction == 0
    assert dict(zero.terminal_returns) == {WINNER: fr(-49, 50), LOSER: fr(-1)}
    assert zero.returns.r_high == fr(23, 500)
    assert zero.returns.r_low == fr(-39, 400)
    assert zero.returns.economic_spread == fr(287, 2000)
    assert zero.returns.funded_return == fr(287, 4000)
    assert [e.security_id for e in result.terminal_exposure] == sorted([WINNER, LOSER])
    assert result.affected_gross_economic == fr(1, 10)
    assert result.affected_gross_funded == fr(1, 20)


def test_no_headline_exists_while_a_terminal_exposure_is_unresolved() -> None:
    outcome, returns = leg_returns_100()
    returns[WINNER] = MissingMonth(MissingReason.TERMINATED)
    event = TerminalEvent(date(2024, 2, 14), fr(50), fr(40), fr(1))
    result = holding_period_returns(outcome, returns, terminal_events={WINNER: event})
    for attribute in ("r_high", "r_low", "economic_spread", "funded_return"):
        with pytest.raises(FactorError) as caught:
            getattr(result, attribute)
        assert caught.value.code is FactorErrorCode.UNRESOLVED_TERMINAL_EXPOSURE


def test_without_terminal_exposure_the_result_is_the_plain_headline() -> None:
    outcome, returns = leg_returns_100()
    event = TerminalEvent(date(2024, 2, 14), fr(50), fr(40), fr(1))
    # an event for a MIDDLE name (S0050) is not a leg exposure and is not used
    result = holding_period_returns(outcome, returns, terminal_events={"S0050": event})
    assert result.resolved is not None
    assert result.terminal_scenarios == ()
    assert result.terminal_exposure == ()
    assert not result.has_unresolved_terminal_exposure
    assert result.affected_gross_economic == 0
    assert result.economic_spread == fr(3, 20)
    assert result == holding_period_returns(outcome, returns)


def test_a_missing_return_that_is_not_a_terminal_event_still_raises() -> None:
    outcome, returns = leg_returns_100()
    returns[WINNER] = MissingMonth(MissingReason.TERMINATED)  # no event supplied
    with pytest.raises(FactorError) as caught:
        holding_period_returns(outcome, returns)
    assert caught.value.code is FactorErrorCode.MISSING_HOLDING_RETURN
    assert "terminated" in str(caught.value)
    event = TerminalEvent(date(2024, 2, 14), fr(50), fr(40), fr(1))
    with pytest.raises(FactorError) as caught2:  # an event for ANOTHER name does not explain it
        holding_period_returns(outcome, returns, terminal_events={LOSER: event})
    assert caught2.value.code is FactorErrorCode.MISSING_HOLDING_RETURN
    returns[WINNER] = MissingMonth(MissingReason.NO_TRADE)
    with pytest.raises(FactorError) as caught3:
        holding_period_returns(outcome, returns)
    assert caught3.value.code is FactorErrorCode.MISSING_HOLDING_RETURN
    del returns[WINNER]
    with pytest.raises(FactorError) as caught4:
        holding_period_returns(outcome, returns)
    assert caught4.value.code is FactorErrorCode.MISSING_HOLDING_RETURN


def test_a_terminal_event_that_contradicts_the_supplied_return_is_a_schema_error() -> None:
    outcome, returns = leg_returns_100()
    event = TerminalEvent(date(2024, 2, 14), fr(50), fr(40), fr(1))
    with pytest.raises(FactorError) as valid_return:  # the return exists: nothing to resolve
        holding_period_returns(outcome, returns, terminal_events={WINNER: event})
    assert valid_return.value.code is FactorErrorCode.SCHEMA_ERROR
    returns[WINNER] = MissingMonth(MissingReason.NO_TRADE)  # missing for another reason
    with pytest.raises(FactorError) as other_reason:
        holding_period_returns(outcome, returns, terminal_events={WINNER: event})
    assert other_reason.value.code is FactorErrorCode.SCHEMA_ERROR
    for bad in ({WINNER: "event"}, {3: event}):
        with pytest.raises(FactorError) as malformed:
            holding_period_returns(outcome, returns, terminal_events=bad)  # type: ignore[arg-type]
        assert malformed.value.code is FactorErrorCode.SCHEMA_ERROR


def test_terminal_event_reason_and_validation() -> None:
    event = TerminalEvent(date(2024, 2, 14), fr(50), fr(40), fr(0))
    assert event.reason is MissingReason.TERMINATED
    bad_events: list[Any] = [
        lambda: TerminalEvent("2024-02-14", fr(50), fr(40), fr(0)),  # type: ignore[arg-type]
        lambda: TerminalEvent(date(2024, 2, 14), fr(0), fr(40), fr(0)),
        lambda: TerminalEvent(date(2024, 2, 14), fr(50), fr(-1), fr(0)),
        lambda: TerminalEvent(date(2024, 2, 14), fr(50), fr(40), fr(-1)),
        lambda: TerminalEvent(date(2024, 2, 14), math.nan, 40.0, 0.0),
        lambda: TerminalEvent(date(2024, 2, 14), 50.0, math.inf, 0.0),
        lambda: TerminalEvent(date(2024, 2, 14), 50.0, 40.0, math.nan),
    ]
    for make in bad_events:
        with pytest.raises(FactorError) as caught:
            make()
        assert caught.value.code is FactorErrorCode.SCHEMA_ERROR
    with pytest.raises(FactorError) as mixed:
        TerminalEvent(date(2024, 2, 14), fr(50), 40.0, fr(0))  # type: ignore[type-var]
    assert mixed.value.code is FactorErrorCode.MIXED_NUMBER_TYPES
    with pytest.raises(TypeError):
        TerminalEvent(date(2024, 2, 14), 50, 40, 0)  # type: ignore[type-var]


def test_terminal_scenarios_on_the_float_statistics_path_and_mixed_kinds() -> None:
    """Float returns (statistics) over the exact legs: same arithmetic within 1e-10."""
    outcome, exact_returns = leg_returns_100()
    returns: dict[str, Any] = {k: float(v) for k, v in exact_returns.items()}
    returns[WINNER] = MissingMonth(MissingReason.TERMINATED)
    event = TerminalEvent(date(2024, 2, 14), 50.0, 40.0, 1.0)
    result = holding_period_returns(outcome, returns, terminal_events={WINNER: event})
    expected = [fr(17, 125), fr(31, 250), fr(12, 125)]
    for scenario, spread in zip(result.terminal_scenarios, expected, strict=True):
        assert abs(scenario.returns.economic_spread - float(spread)) <= 1e-10
    exact_event = TerminalEvent(date(2024, 2, 14), fr(50), fr(40), fr(1))
    with pytest.raises(FactorError) as caught:  # float returns with an exact event: never mixed
        holding_period_returns(outcome, returns, terminal_events={WINNER: exact_event})
    assert caught.value.code is FactorErrorCode.MIXED_NUMBER_TYPES


def test_frozen_targets_weights_are_a_read_only_copy() -> None:
    source = {"A": fr(1, 2), "B": fr(-1, 2)}
    frozen = FrozenTargets(
        date(2024, 1, 31), F, F + 1, PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO, source
    )
    with pytest.raises(TypeError):
        frozen.weights["C"] = fr(1)  # type: ignore[index]
    source["A"] = fr(5)  # a later edit of the caller's dict does not reach the target
    assert frozen.weights["A"] == fr(1, 2)
    outcome = form_rebalance(signals_n(100), universe_count=100, pre_excluded=GATE)
    targets = freeze_targets(outcome, formation_month=F, label="ECONOMIC_FACTOR_SPREAD")
    with pytest.raises(TypeError):
        targets.weights["S0001"] = fr(0)  # type: ignore[index]
