"""WP9 winner/loser signs, leg weights, labels and the minimum-count rule at pipeline level.

[G p.9]: "Require at least 100 names total and 20 in each extreme leg; otherwise mark the rebalance
unavailable. Do not fill the sample with later-listed stocks." Winners are the highest signals
(long); economic spread = unit long minus unit short (gross 2); funded research portfolio = +0.5 and
-0.5 of equity (gross 1); the two labels are never merged. Hypothesis uses ``derandomize=True``.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.momentum import MissingMonth, form_momentum_portfolio, signal_window
from aiquant.factors.months import month_ordinal
from aiquant.factors.portfolios import (
    NO_WP8_SCREENS_SYNTHETIC_ONLY,
    LegName,
    PortfolioLabel,
    RebalanceStatus,
    ReturnPath,
    UnavailableDetail,
    form_rebalance,
    freeze_targets,
    holding_period_returns,
)
from aiquant.storage.reasons import MissingReason

F = month_ordinal(2024, 1)
PROPERTY = settings(derandomize=True, deadline=None, max_examples=60)


def fr(x: int, y: int = 1) -> Fraction:
    return Fraction(x, y)


def universe(n: int, invalid: dict[str, MissingReason] | None = None) -> dict[str, dict[int, Any]]:
    """``n`` names S001..; the signal of S<i> is i/1000 (TR_(t-2) = 1000 + i, others 1000).

    ``invalid`` maps a name to the reason of a missing month-end at t-13 (excluded at F, but
    outside the window of the next formation F + 1).
    """
    window = signal_window(F)
    out: dict[str, dict[int, Any]] = {}
    for i in range(1, n + 1):
        series: dict[int, Any] = {m: fr(1000) for m in window.tr_months}
        series[window.tr_months[-1]] = fr(1000 + i)
        out[f"S{i:03d}"] = series
    for name, reason in (invalid or {}).items():
        out[name][window.tr_months[0]] = MissingMonth(reason)
    return out


# ----------------------------------------------------------------------- minimum counts (item 10)


@pytest.mark.parametrize("n", [95, 96, 97, 98, 99])
def test_below_100_total_is_unavailable_with_both_details(n: int) -> None:
    histories = universe(n)
    formation = form_momentum_portfolio(
        histories, sorted(histories), F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    outcome = formation.rebalance
    assert outcome.status is RebalanceStatus.UNAVAILABLE
    assert outcome.reason_code is MissingReason.UNKNOWN  # P7
    assert outcome.details == (
        UnavailableDetail.BELOW_MIN_LEG_NAMES,
        UnavailableDetail.BELOW_MIN_TOTAL_NAMES,
    )
    assert outcome.leg_size == n // 5 == 19  # floor(0.2 N) = 19: one short of the 20 minimum
    assert outcome.eligible_count == formation.eligible_count == n
    assert outcome.universe_count == n
    assert outcome.fraction_excluded == 0
    assert outcome.ranking == ()
    assert outcome.winners is None
    assert outcome.losers is None
    assert outcome.economic is None
    assert outcome.funded is None


def test_99_eligible_names_after_exclusions_is_unavailable_and_never_back_filled() -> None:
    invalid = {f"S{i:03d}": MissingReason.NO_TRADE for i in range(100, 121)}  # 21 of 120
    histories = universe(120, invalid)
    formation = form_momentum_portfolio(
        histories, sorted(histories), F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    outcome = formation.rebalance
    assert formation.universe_count == 120
    assert formation.eligible_count == outcome.eligible_count == 99
    assert formation.fraction_excluded == fr(21, 120) == fr(7, 40)
    assert [s.security_id for s in formation.exclusions] == sorted(invalid)
    assert all(s.reason is MissingReason.NO_TRADE for s in formation.exclusions)
    assert outcome.status is RebalanceStatus.UNAVAILABLE
    assert outcome.leg_size == 19
    assert outcome.details == (
        UnavailableDetail.BELOW_MIN_LEG_NAMES,
        UnavailableDetail.BELOW_MIN_TOTAL_NAMES,
    )
    assert outcome.ranking == ()  # nobody is substituted for the 21 excluded names
    with pytest.raises(FactorError) as caught:
        freeze_targets(outcome, formation_month=F, label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE
    with pytest.raises(FactorError) as caught2:
        holding_period_returns(outcome, {})
    assert caught2.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE


def test_exactly_100_eligible_names_is_available_at_the_boundary() -> None:
    invalid = {f"S{i:03d}": MissingReason.OUTAGE for i in range(101, 106)}  # 5 of 105 excluded
    histories = universe(105, invalid)
    formation = form_momentum_portfolio(
        histories, sorted(histories), F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    outcome = formation.rebalance
    assert formation.eligible_count == 100
    assert formation.universe_count == 105
    assert formation.fraction_excluded == fr(5, 105) == fr(1, 21)
    assert outcome.status is RebalanceStatus.AVAILABLE
    assert outcome.reason_code is None
    assert outcome.details == ()
    assert outcome.leg_size == 20
    assert outcome.winners == tuple(f"S{i:03d}" for i in range(100, 80, -1))
    assert outcome.losers == tuple(f"S{i:03d}" for i in range(20, 0, -1))
    assert len(outcome.ranking) == 100


@pytest.mark.parametrize(
    ("n", "available"), [(98, False), (99, False), (100, True), (101, True), (104, True)]
)
def test_the_boundary_is_exactly_100_total_names(n: int, available: bool) -> None:
    histories = universe(n)
    outcome = form_momentum_portfolio(
        histories, sorted(histories), F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    ).rebalance
    assert outcome.available is available
    assert (outcome.leg_size >= 20) is available  # under floor the two tests coincide


def test_a_later_listed_name_is_never_substituted_it_joins_when_it_has_history() -> None:
    """S100 has no month-end at t-13 for formation F: 99 names, unavailable. At F + 1 the missing
    month is outside the window: 100 names, available. Nothing is back-filled at F."""
    histories = universe(100, {"S100": MissingReason.PRE_LISTING})
    for series in histories.values():
        series[F] = series[F - 1]  # month t-1 of F, which is t-2 of F + 1: level held flat
    ids = sorted(histories)
    at_f = form_momentum_portfolio(histories, ids, F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY)
    assert at_f.eligible_count == 99
    assert at_f.rebalance.status is RebalanceStatus.UNAVAILABLE
    assert "S100" not in {r.id for r in at_f.rebalance.ranking}
    assert at_f.exclusions[0].security_id == "S100"
    assert at_f.exclusions[0].reason is MissingReason.PRE_LISTING
    at_next = form_momentum_portfolio(
        histories, ids, F + 1, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )  # window F-11 .. F: all present
    assert at_next.eligible_count == 100
    assert at_next.rebalance.available
    assert "S100" in {r.id for r in at_next.rebalance.ranking}


@PROPERTY
@given(n=st.integers(min_value=0, max_value=99), extra=st.integers(min_value=0, max_value=30))
def test_fewer_than_100_names_is_always_unavailable_with_total_detail(n: int, extra: int) -> None:
    signals = {f"S{i:04d}": fr(i, 7) for i in range(n)}
    outcome = form_rebalance(
        signals, universe_count=n + extra, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    assert outcome.status is RebalanceStatus.UNAVAILABLE
    assert UnavailableDetail.BELOW_MIN_TOTAL_NAMES in outcome.details
    assert outcome.leg_size < 20
    assert outcome.winners is None
    assert outcome.eligible_count == n


@PROPERTY
@given(n=st.integers(min_value=100, max_value=400))
def test_100_or_more_names_is_always_available_with_legs_of_at_least_20(n: int) -> None:
    outcome = form_rebalance(
        {f"S{i:04d}": fr(i, 7) for i in range(n)},
        universe_count=n,
        pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
    )
    assert outcome.available
    assert outcome.details == ()
    assert outcome.leg_size == n // 5 >= 20


# ----------------------------------------------------------------------------- legs and signs (8)


def _distinct_signals(values: list[int]) -> dict[str, Fraction]:
    return {f"S{i:04d}": fr(v, 1000) for i, v in enumerate(values)}


@PROPERTY
@given(
    values=st.lists(
        st.integers(min_value=-900, max_value=5000), min_size=100, max_size=160, unique=True
    )
)
def test_winners_are_the_top_signals_and_weights_sum_to_plus_one_minus_one(
    values: list[int],
) -> None:
    signals = _distinct_signals(values)
    outcome = form_rebalance(
        signals, universe_count=len(signals), pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    k = len(signals) // 5
    by_signal = sorted(signals, key=lambda name: signals[name], reverse=True)
    assert outcome.winners == tuple(by_signal[:k])  # long = top signal
    assert outcome.losers == tuple(by_signal[-k:])  # short = bottom signal
    assert min(signals[w] for w in outcome.winners) > max(signals[n] for n in by_signal[k:-k])
    economic = outcome.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
    funded = outcome.weights_for(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    for weights, leg_total in ((economic, fr(1)), (funded, fr(1, 2))):
        longs = sum((w for w in weights.weights.values() if w > 0), fr(0))
        shorts = sum((w for w in weights.weights.values() if w < 0), fr(0))
        assert longs == leg_total  # +1 (economic) or +1/2 (funded) per long leg
        assert shorts == -leg_total
        assert weights.gross_exposure == 2 * leg_total
        assert all(weights.weights[w] > 0 for w in outcome.winners)
        assert all(weights.weights[n] < 0 for n in outcome.losers)
        assert len(set(weights.weights.values())) == 2  # equal weights inside each leg
    assert economic.label is PortfolioLabel.ECONOMIC_FACTOR_SPREAD
    assert funded.label is PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO
    assert economic.label != funded.label


@PROPERTY
@given(
    values=st.lists(
        st.integers(min_value=-900, max_value=5000), min_size=100, max_size=160, unique=True
    )
)
def test_negating_all_signals_swaps_winners_and_losers(values: list[int]) -> None:
    """Winner/loser sign: with distinct signals, negation swaps the two legs exactly."""
    signals = _distinct_signals(values)
    outcome = form_rebalance(
        signals, universe_count=len(signals), pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    mirrored = form_rebalance(
        {n: -s for n, s in signals.items()},
        universe_count=len(signals),
        pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
    )
    assert set(mirrored.winners or ()) == set(outcome.losers or ())
    assert set(mirrored.losers or ()) == set(outcome.winners or ())
    assert mirrored.winners == tuple(reversed(outcome.losers or ()))


def test_spread_return_is_the_weight_return_dot_product_and_has_the_winner_loser_sign() -> None:
    signals = {f"S{i:03d}": fr(i) for i in range(1, 121)}
    outcome = form_rebalance(
        signals, universe_count=120, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    winners, losers = outcome.winners or (), outcome.losers or ()
    returns: dict[str, Any] = {name: fr(0) for name in signals}
    for index, name in enumerate(winners):
        returns[name] = fr(index + 1, 100)  # winners earn 1 % .. 24 %
    for index, name in enumerate(losers):
        returns[name] = fr(-(index + 1), 200)  # losers lose 0.5 % .. 12 %
    result = holding_period_returns(outcome, returns)
    assert result.path is ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS
    assert result.r_high > 0 > result.r_low
    assert result.economic_spread == result.r_high - result.r_low > 0
    economic = outcome.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD).weights
    funded = outcome.weights_for(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO).weights
    assert sum((w * returns[n] for n, w in economic.items()), fr(0)) == result.economic_spread
    assert sum((w * returns[n] for n, w in funded.items()), fr(0)) == result.funded_return
    assert result.funded_return == result.economic_spread / 2
    # swapping the legs (a short-winners/long-losers bug) would flip the sign of the spread
    swapped = sum((-w * returns[n] for n, w in economic.items()), fr(0))
    assert swapped == -result.economic_spread < 0


def test_frozen_targets_keep_the_two_labels_separate() -> None:
    outcome = form_rebalance(
        {f"S{i:03d}": fr(i) for i in range(1, 101)},
        universe_count=100,
        pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
    )
    economic = freeze_targets(
        outcome, formation_month=F, label=PortfolioLabel.ECONOMIC_FACTOR_SPREAD
    )
    funded = freeze_targets(
        outcome, formation_month=F, label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO
    )
    assert economic.portfolio_label is PortfolioLabel.ECONOMIC_FACTOR_SPREAD
    assert funded.portfolio_label is PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO
    assert economic.path is funded.path is ReturnPath.NEXT_OPEN_EXECUTION
    assert sum(abs(w) for w in economic.weights.values()) == 2
    assert sum(abs(w) for w in funded.weights.values()) == 1
    assert economic.wp3_inputs_fragment()["portfolio_label"] == "ECONOMIC_FACTOR_SPREAD"
    assert funded.wp3_inputs_fragment()["portfolio_label"] == "FUNDED_RESEARCH_PORTFOLIO"
    assert {n: w / 2 for n, w in economic.weights.items()} == dict(funded.weights)
    assert all(
        r.leg is LegName.WINNER for r in outcome.ranking if economic.weights.get(r.id, 0) > 0
    )
