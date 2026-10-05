"""WP9 hypothesis properties (``derandomize=True``): the plan section 6 invariants.

* permutation invariance of rank, legs, weights and counts (input order never matters);
* rank stability under ID ties (equal signals are ordered by id);
* look-ahead trap: months after the formation month never change any result;
* the [G p.10] identity on random histories, missing never zero, float agrees with exact.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from fractions import Fraction
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from aiquant.factors._numeric import sum_values
from aiquant.factors.momentum import (
    MissingMonth,
    SignalStatus,
    compute_signal,
    compute_universe_signals,
    signal_window,
)
from aiquant.factors.months import month_ordinal
from aiquant.factors.portfolios import (
    NO_WP8_SCREENS_SYNTHETIC_ONLY,
    LegName,
    PortfolioLabel,
    form_rebalance,
    holding_period_returns,
    rank_signals,
)
from aiquant.storage.reasons import MissingReason

PROPERTY = settings(derandomize=True, deadline=None, max_examples=60)
F = month_ordinal(2024, 1)
TOL = 1e-10  # [G p.12]

ids = st.integers(min_value=1, max_value=999).map(lambda n: f"S{n:03d}")
#: Small integers give many exact ties.
tied_signals = st.integers(min_value=-4, max_value=4).map(Fraction)
reasons = st.sampled_from(list(MissingReason))


def universes(min_size: int, max_size: int) -> st.SearchStrategy[dict[str, Fraction]]:
    return st.dictionaries(ids, tied_signals, min_size=min_size, max_size=max_size)


@PROPERTY
@given(signals=universes(0, 30), data=st.data())
def test_rank_is_permutation_invariant(signals: dict[str, Fraction], data: st.DataObject) -> None:
    legs = data.draw(st.integers(min_value=0, max_value=len(signals) // 2))
    shuffled = data.draw(st.permutations(list(signals.items())))
    assert rank_signals(dict(shuffled), legs) == rank_signals(signals, legs)


@PROPERTY
@given(signals=universes(100, 130), data=st.data())
def test_rebalance_is_permutation_invariant(
    signals: dict[str, Fraction], data: st.DataObject
) -> None:
    shuffled = dict(data.draw(st.permutations(list(signals.items()))))
    extra = data.draw(st.integers(min_value=0, max_value=10))
    a = form_rebalance(
        signals, universe_count=len(signals) + extra, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    b = form_rebalance(
        shuffled, universe_count=len(signals) + extra, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    assert a == b


@PROPERTY
@given(signals=universes(100, 130))
def test_rebalance_structure(signals: dict[str, Fraction]) -> None:
    outcome = form_rebalance(
        signals, universe_count=len(signals), pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    n, k = len(signals), len(signals) // 5
    assert outcome.available
    assert outcome.leg_size == k >= 20
    assert [r.position for r in outcome.ranking] == list(range(1, n + 1))
    assert outcome.winners is not None
    assert outcome.losers is not None
    assert len(outcome.winners) == len(outcome.losers) == k
    assert not set(outcome.winners) & set(outcome.losers)
    assert set(outcome.winners) | set(outcome.losers) <= set(signals)
    # the order is monotone: every winner's signal >= every loser's signal; ties are by id
    values = [r.signal for r in outcome.ranking]
    assert values == sorted(values, reverse=True)
    for earlier, later in zip(outcome.ranking, outcome.ranking[1:], strict=False):
        if earlier.signal == later.signal:
            assert earlier.id < later.id
    assert min(signals[w] for w in outcome.winners) >= max(signals[w] for w in outcome.losers)
    economic = outcome.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
    funded = outcome.weights_for(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    assert sum(economic.weights.values()) == 0 == sum(funded.weights.values())
    assert sum(abs(w) for w in economic.weights.values()) == 2
    assert sum(abs(w) for w in funded.weights.values()) == 1
    assert {name: w / 2 for name, w in economic.weights.items()} == dict(funded.weights)


@PROPERTY
@given(
    names=st.sets(ids, min_size=100, max_size=140),
    value=st.integers(min_value=-3, max_value=3).map(Fraction),
)
def test_rank_stability_under_id_ties_all_equal_signals(names: set[str], value: Fraction) -> None:
    """With every signal tied, the order is id ascending: winners the first k, losers the last k."""
    signals = dict.fromkeys(names, value)
    ordered = sorted(names)
    k = len(names) // 5
    outcome = form_rebalance(
        signals, universe_count=len(names), pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    assert [r.id for r in outcome.ranking] == ordered
    assert outcome.winners == tuple(ordered[:k])
    assert outcome.losers == tuple(ordered[-k:])


@PROPERTY
@given(signals=universes(100, 130))
def test_adding_a_clearly_dominated_name_never_promotes_it(signals: dict[str, Fraction]) -> None:
    """A name below every other signal is never a winner and moves nobody above it."""
    low = "S000"  # sorts before every generated id
    base = form_rebalance(
        signals, universe_count=len(signals) + 1, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    bigger = form_rebalance(
        {**signals, low: Fraction(-99)},
        universe_count=len(signals) + 1,
        pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
    )
    assert low not in (bigger.winners or ())
    assert [r.id for r in bigger.ranking][-1] == low
    assert [r.id for r in bigger.ranking][:-1] == [r.id for r in base.ranking]


def history_strategy() -> st.SearchStrategy[dict[int, Any]]:
    """TR histories over months F-16 .. F+8 with random positive levels and gaps."""
    entry = st.one_of(
        st.integers(min_value=1, max_value=1000).map(Fraction),
        reasons.map(MissingMonth),
        st.none(),
    )
    months = list(range(F - 16, F + 9))
    return st.fixed_dictionaries(dict.fromkeys(months, entry)).map(
        lambda d: {m: v for m, v in d.items() if v is not None}
    )


@PROPERTY
@given(history=history_strategy(), future=history_strategy())
def test_look_ahead_trap_future_months_never_change_the_result(
    history: dict[int, Any], future: dict[int, Any]
) -> None:
    """Altering, removing or replacing every month after the formation month changes nothing."""
    reference = compute_signal("X", history, F)
    altered = {m: v for m, v in history.items() if m <= F}
    altered.update({m: v for m, v in future.items() if m > F})
    assert compute_signal("X", altered, F) == reference
    assert compute_signal("X", {m: v for m, v in history.items() if m <= F}, F) == reference


@PROPERTY
@given(history=history_strategy(), replacement=st.integers(min_value=1, max_value=5000))
def test_the_skipped_month_never_changes_the_signal_or_eligibility(
    history: dict[int, Any], replacement: int
) -> None:
    reference = compute_signal("X", history, F)
    altered = {**history, F: Fraction(replacement)}
    result = compute_signal("X", altered, F)
    assert result.status == reference.status
    assert result.signal == reference.signal
    assert result.reason == reference.reason
    assert result.missing_month_ends == reference.missing_month_ends


@PROPERTY
@given(history=history_strategy())
def test_missing_is_never_zero_and_identity_holds(history: dict[int, Any]) -> None:
    result = compute_signal("X", history, F)
    window = signal_window(F)
    required = [history.get(m) for m in window.tr_months]
    complete = all(isinstance(v, Fraction) for v in required)
    if complete:
        assert result.status is SignalStatus.SELECTED
        assert result.signal is not None
        assert result.signal == result.identity_ratio
        last, first = history[window.tr_months[-1]], history[window.tr_months[0]]
        assert result.signal == last / first - 1
        assert result.valid_return_count == 11
    else:
        assert result.status is SignalStatus.EXCLUDED
        assert result.signal is None
        assert result.identity_ratio is None
        assert result.reason is not None
        assert result.valid_return_count < 11
        first_missing = next(
            m
            for m, v in zip(window.tr_months, required, strict=True)
            if not isinstance(v, Fraction)
        )
        assert result.missing_month_ends[0].month == first_missing
        value = history.get(first_missing)
        expected_reason = value.reason if isinstance(value, MissingMonth) else MissingReason.UNKNOWN
        assert result.reason is expected_reason


@PROPERTY
@given(levels=st.lists(st.integers(min_value=1, max_value=1000), min_size=12, max_size=12))
def test_float_statistics_path_agrees_with_exact_path_values(levels: list[int]) -> None:
    window = signal_window(F)
    exact_history = dict(zip(window.tr_months, map(Fraction, levels), strict=True))
    float_history = dict(zip(window.tr_months, map(float, levels), strict=True))
    exact = compute_signal("X", exact_history, F)
    approx = compute_signal("X", float_history, F, identity_abs_tol=TOL)
    assert exact.signal is not None
    assert approx.signal is not None
    assert abs(approx.signal - float(exact.signal)) <= TOL


@PROPERTY
@given(
    values=st.dictionaries(ids, st.integers(min_value=1, max_value=500), min_size=1, max_size=40),
    data=st.data(),
)
def test_universe_signals_are_order_independent(
    values: Mapping[str, int], data: st.DataObject
) -> None:
    window = signal_window(F)
    histories: dict[str, dict[int, Any]] = {}
    for name, last in values.items():
        series: dict[int, Any] = {m: Fraction(100) for m in window.tr_months}
        series[window.tr_months[-1]] = Fraction(last)
        histories[name] = series
    order = data.draw(st.permutations(sorted(values)))
    shuffled = dict(data.draw(st.permutations(list(histories.items()))))
    a = compute_universe_signals(histories, sorted(values), F)
    b = compute_universe_signals(shuffled, order, F)
    assert a == b


@PROPERTY
@given(
    returns=st.lists(
        st.integers(min_value=-90, max_value=200).map(lambda n: Fraction(n, 100)),
        min_size=100,
        max_size=100,
    ),
    data=st.data(),
)
def test_funded_return_is_half_the_economic_spread(
    returns: list[Fraction], data: st.DataObject
) -> None:
    signals = {f"S{i:03d}": Fraction(i) for i in range(1, 101)}
    outcome = form_rebalance(
        signals, universe_count=100, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
    )
    by_name = {f"S{i:03d}": r for i, r in enumerate(returns, start=1)}
    result = holding_period_returns(outcome, by_name)  # type: ignore[arg-type]
    assert result.funded_return * 2 == result.economic_spread == result.r_high - result.r_low
    # equal weights: the leg return is the plain mean, whatever the return dictionary order
    shuffled = dict(data.draw(st.permutations(list(by_name.items()))))
    assert holding_period_returns(outcome, shuffled) == result  # type: ignore[arg-type]
    winners = outcome.winners or ()
    assert result.r_high == sum((by_name[w] for w in winners), Fraction(0)) / len(winners)


@PROPERTY
@given(
    values=st.lists(
        st.floats(min_value=-1e3, max_value=1e3, allow_nan=False, allow_infinity=False),
        min_size=1,
        max_size=60,
    ),
    data=st.data(),
)
def test_float_sums_do_not_depend_on_order(values: list[float], data: st.DataObject) -> None:
    shuffled = data.draw(st.permutations(values))
    assert sum_values(list(shuffled)) == sum_values(values) == math.fsum(values)


@PROPERTY
@given(signals=universes(0, 60))
def test_positions_are_a_permutation_and_legs_are_extreme(signals: dict[str, Fraction]) -> None:
    legs = len(signals) // 5
    ranked = rank_signals(signals, legs)
    assert sorted(r.position for r in ranked) == list(range(1, len(signals) + 1))
    winners = [r for r in ranked if r.leg is LegName.WINNER]
    losers = [r for r in ranked if r.leg is LegName.LOSER]
    assert len(winners) == len(losers) == legs
    for r in ranked:
        larger = sum(1 for v in signals.values() if v > r.signal)
        tied_smaller_id = sum(1 for n, v in signals.items() if v == r.signal and n < r.id)
        assert r.position == 1 + larger + tied_smaller_id  # the fixtures' position formula
