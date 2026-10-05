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
    FrozenTargets,
    LegName,
    PortfolioLabel,
    RebalanceStatus,
    ReturnPath,
    UnavailableDetail,
    form_rebalance,
    freeze_targets,
    holding_period_returns,
    leg_size,
    rank_signals,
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


def test_rank_float_signals_work_and_negative_zero_ties_with_zero() -> None:
    ranked = rank_signals({"B": 0.0, "A": -0.0, "C": 0.5}, 0)
    assert [r.id for r in ranked] == ["C", "A", "B"]


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_rank_rejects_non_finite_signal(bad: float) -> None:
    with pytest.raises(FactorError) as caught:
        rank_signals({"A": 1.0, "B": bad}, 0)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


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
    outcome = form_rebalance(signals_n(100), universe_count=100)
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
    outcome = form_rebalance(signals_n(n), universe_count=n + 3)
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
        assert form_rebalance(signals_n(n), universe_count=n).details == ()


def test_fraction_excluded_p8() -> None:
    outcome = form_rebalance(signals_n(120), universe_count=150)
    assert outcome.fraction_excluded == fr(30, 150) == fr(1, 5)
    assert form_rebalance({}, universe_count=0).fraction_excluded is None  # undefined, never 0
    assert form_rebalance({}, universe_count=0).details != ()


@pytest.mark.parametrize("bad", [99, -1, True, 100.0, "100"])
def test_universe_count_must_cover_the_eligible_names(bad: Any) -> None:
    with pytest.raises(FactorError) as caught:
        form_rebalance(signals_n(100), universe_count=bad)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_weights_economic_and_funded_conventions() -> None:
    outcome = form_rebalance(signals_n(100), universe_count=100)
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
    outcome = form_rebalance(signals_n(100), universe_count=100)
    assert outcome.weights_for("FUNDED_RESEARCH_PORTFOLIO").gross_exposure == 1
    for bad in ("funded", "", "ECONOMIC", None):
        with pytest.raises(FactorError) as caught:
            outcome.weights_for(bad)  # type: ignore[arg-type]
        assert caught.value.code is FactorErrorCode.UNKNOWN_PORTFOLIO_LABEL


def test_weights_for_unavailable_outcome_raises() -> None:
    outcome = form_rebalance(signals_n(50), universe_count=50)
    with pytest.raises(FactorError) as caught:
        outcome.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
    assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE


def test_float_signals_form_the_same_legs_as_exact() -> None:
    exact = form_rebalance(signals_n(130), universe_count=130)
    approx = form_rebalance({k: float(v) for k, v in signals_n(130).items()}, universe_count=130)
    assert exact.winners == approx.winners
    assert exact.losers == approx.losers
    assert exact.economic == approx.economic  # weights are exact on both paths (B11)


def test_form_rebalance_rejects_bad_signals() -> None:
    with pytest.raises(FactorError):
        form_rebalance({"A": math.nan}, universe_count=1)
    with pytest.raises(FactorError):
        form_rebalance({"A": fr(1), "B": 2.0}, universe_count=2)


def test_holding_period_returns_hand_values() -> None:
    outcome = form_rebalance(signals_n(100), universe_count=100)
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
    outcome = form_rebalance(signals_n(100), universe_count=100)
    returns: dict[str, Any] = {}
    for name in (*(outcome.winners or ()), *(outcome.losers or ())):
        returns[name] = 0.01
    returns["S0050"] = MissingMonth(MissingReason.NO_TRADE)  # a middle name: irrelevant
    result = holding_period_returns(outcome, returns)
    assert result.r_high == pytest.approx(0.01)
    assert result.economic_spread == pytest.approx(0.0)


def test_missing_leg_return_raises_never_zero_never_dropped_u3() -> None:
    outcome = form_rebalance(signals_n(100), universe_count=100)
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
        holding_period_returns(form_rebalance(signals_n(10), universe_count=10), {})
    assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE
    outcome = form_rebalance(signals_n(100), universe_count=100)
    names = [*(outcome.winners or ()), *(outcome.losers or ())]
    mixed: dict[str, Any] = {n: fr(1, 100) for n in names}
    mixed[names[0]] = 0.01
    with pytest.raises(FactorError) as caught2:
        holding_period_returns(outcome, mixed)
    assert caught2.value.code is FactorErrorCode.MIXED_NUMBER_TYPES


F = month_ordinal(2024, 1)


def test_freeze_targets_funded_and_economic() -> None:
    outcome = form_rebalance(signals_n(100), universe_count=100)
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
    small = form_rebalance(signals_n(60), universe_count=60)
    with pytest.raises(FactorError) as caught:
        freeze_targets(small, formation_month=F, label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE
    ok = form_rebalance(signals_n(100), universe_count=100)
    with pytest.raises(FactorError) as caught2:
        freeze_targets(ok, formation_month=F, label="nope")
    assert caught2.value.code is FactorErrorCode.UNKNOWN_PORTFOLIO_LABEL
    with pytest.raises(CalendarBoundsError):
        freeze_targets(
            ok, formation_month=month_ordinal(2027, 1), label="FUNDED_RESEARCH_PORTFOLIO"
        )


def test_wp3_target_is_exact_sorted_and_typed() -> None:
    outcome = form_rebalance(signals_n(100), universe_count=100)
    frozen = freeze_targets(
        outcome, formation_month=F, label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO
    )
    target = frozen.wp3_target()
    assert isinstance(target, Target)
    assert target.decision_date == "2024-01-31"
    assert list(target.weights) == sorted(target.weights)
    assert set(target.weights.values()) == {fr(1, 40), fr(-1, 40)}


def test_wp3_target_entry_is_exact_decimal_document_form() -> None:
    outcome = form_rebalance(signals_n(100), universe_count=100)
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
    outcome = form_rebalance(signals_n(n), universe_count=n)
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
    outcome = form_rebalance(signals_n(105), universe_count=105)  # k = 21, weight 1/21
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
