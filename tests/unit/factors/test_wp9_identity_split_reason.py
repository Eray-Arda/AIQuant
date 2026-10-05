"""WP9 hand-selected identity ([G p.10]), split neutrality ([G p.8, p.10]) and the P6 reason rule.

* Off-by-one identity on hand-selected months, on the exact ``Fraction`` path: the product of the
  eleven returns t-12..t-2 equals ``TR_(t-2)/TR_(t-13) - 1``; month t-1 is skipped (perturbing its
  return leaves the signal unchanged), month t-12 is the first used (perturbing it changes the
  signal), month t-13 and older cancel in the ratio.
* A split inside the window leaves the signal unchanged on a split-adjusted basis.
* P6: the exclusion reason is that of the EARLIEST missing required month-end, not the latest.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction
from itertools import combinations
from typing import Any

import pytest

from aiquant.factors.momentum import (
    MissingMonth,
    MonthEndObservation,
    PriceBasis,
    build_month_end_tr_index,
    compute_signal,
    signal_window,
)
from aiquant.factors.months import formation_session, month_end_session, month_ordinal
from aiquant.storage.reasons import MissingReason


def fr(x: int, y: int = 1) -> Fraction:
    return Fraction(x, y)


#: Hand-chosen monthly returns by offset from t (the holding month): -14 .. +2. All distinct, the
#: skipped month t-1 is a big jump (+25 %), the holding month a crash (-30 %).
HAND_RETURNS: dict[int, Fraction] = {
    -14: fr(3, 100),
    -13: fr(-2, 100),
    -12: fr(5, 100),
    -11: fr(7, 100),
    -10: fr(-4, 100),
    -9: fr(1, 100),
    -8: fr(9, 100),
    -7: fr(-6, 100),
    -6: fr(2, 100),
    -5: fr(8, 100),
    -4: fr(-3, 100),
    -3: fr(4, 100),
    -2: fr(6, 100),
    -1: fr(1, 4),
    0: fr(-3, 10),
    1: fr(11, 100),
    2: fr(-1, 50),
}
#: prod_(k=t-12)^(t-2) (1 + r_k) - 1 for HAND_RETURNS, computed once by hand with exact fractions.
HAND_SIGNAL = fr(76851925266733163, 244140625000000000)
#: Formation months (t-1) with a year boundary inside the window and a plain mid-year one.
FORMATIONS = [month_ordinal(2024, 1), month_ordinal(2023, 12), month_ordinal(2023, 6)]


def tr_levels(returns: dict[int, Fraction], t: int) -> dict[int, Fraction]:
    """TR levels for months t-14 .. t+2 from the returns by offset; TR_(t-14) = 100."""
    levels = {t - 14: fr(100)}
    for offset in range(-13, 3):
        levels[t + offset] = levels[t + offset - 1] * (1 + returns[offset])
    return levels


def signal_of(levels: dict[int, Fraction], f: int) -> Fraction:
    result = compute_signal("X", levels, f)
    assert result.signal is not None
    return result.signal


@pytest.mark.parametrize("f", FORMATIONS)
def test_hand_months_product_of_eleven_returns_equals_the_tr_ratio_exactly(f: int) -> None:
    t = f + 1
    levels = tr_levels(HAND_RETURNS, t)
    product = fr(1)
    used: list[int] = []
    for k in range(t - 12, t - 1):  # t-12 .. t-2, eleven returns
        product *= 1 + levels[k] / levels[k - 1] - 1
        used.append(k)
    assert len(used) == 11
    assert used[0] == t - 12
    assert used[-1] == t - 2
    ratio = levels[t - 2] / levels[t - 13] - 1
    assert product - 1 == ratio == HAND_SIGNAL  # exact: Fraction path
    result = compute_signal("X", levels, f)
    assert result.signal == result.identity_ratio == HAND_SIGNAL
    assert result.window_returns == tuple(HAND_RETURNS[o] for o in range(-12, -1))
    assert result.formation_month == f
    assert result.holding_month == t


def test_hand_formation_sessions_cover_weekend_month_ends() -> None:
    assert formation_session(month_ordinal(2024, 1)) == date(2024, 1, 31)
    assert formation_session(month_ordinal(2023, 12)) == date(2023, 12, 29)  # Dec 30, 31 weekend
    assert formation_session(month_ordinal(2023, 6)) == date(2023, 6, 30)


@pytest.mark.parametrize("f", FORMATIONS)
@pytest.mark.parametrize("offset", range(-14, 3))
def test_perturbing_one_return_moves_the_signal_only_for_t_minus_12_to_t_minus_2(
    f: int, offset: int
) -> None:
    """Month t-1 (offset -1), the holding month and later, and t-13 and older never matter."""
    t = f + 1
    perturbed = dict(HAND_RETURNS)
    perturbed[offset] = HAND_RETURNS[offset] * 3 + fr(1, 50)
    assert perturbed[offset] != HAND_RETURNS[offset]
    new_signal = signal_of(tr_levels(perturbed, t), f)
    if -12 <= offset <= -2:
        expected = (1 + HAND_SIGNAL) * (1 + perturbed[offset]) / (1 + HAND_RETURNS[offset]) - 1
        assert new_signal != HAND_SIGNAL
        assert new_signal == expected  # exactly one factor of the product changed
    else:
        assert new_signal == HAND_SIGNAL


@pytest.mark.parametrize("f", FORMATIONS)
def test_skipped_month_t_minus_1_leaves_signal_unchanged_and_t_minus_12_changes_it(f: int) -> None:
    t = f + 1
    base = tr_levels(HAND_RETURNS, t)
    jump = dict(HAND_RETURNS)
    jump[-1] = fr(-9, 10)  # the skipped month collapses
    assert signal_of(tr_levels(jump, t), f) == signal_of(base, f)
    first = dict(HAND_RETURNS)
    first[-12] = fr(1, 2)
    assert signal_of(tr_levels(first, t), f) != signal_of(base, f)
    older = dict(HAND_RETURNS)
    older[-13] = fr(1, 2)  # TR_(t-13) is the base of the ratio: its own return cancels
    assert signal_of(tr_levels(older, t), f) == signal_of(base, f)


@pytest.mark.parametrize("f", FORMATIONS)
def test_off_by_one_mutations_are_not_the_signal(f: int) -> None:
    """The three wrong windows of the conventions (M03) all differ from the implementation."""
    t = f + 1
    tr = tr_levels(HAND_RETURNS, t)
    signal = signal_of(tr, f)
    shifted_forward = tr[t - 1] / tr[t - 12] - 1  # window includes t-1, drops t-12
    twelve_returns = tr[t - 1] / tr[t - 13] - 1  # twelve returns including t-1
    lagged = tr[t - 3] / tr[t - 14] - 1  # window t-13 .. t-3
    assert len({signal, shifted_forward, twelve_returns, lagged}) == 4
    assert shifted_forward == fr(5519734536511103, 9765625000000000)
    assert twelve_returns == fr(125680050266733163, 195312500000000000)
    assert lagged == fr(52626072416413679, 244140625000000000)


# ------------------------------------------------------------------------------------- split dates

F0 = month_ordinal(2024, 1)
#: Month-end closes on the final (post-split) basis, months t-14 .. t+1, integers on purpose.
ADJUSTED_CLOSES = [100, 104, 98, 101, 110, 107, 112, 120, 115, 118, 125, 123, 130, 137, 90, 95]
SPLIT_RATIOS = [fr(2), fr(3, 2), fr(3)]


def _obs(month: int, close: Fraction, dividends: tuple[Fraction, ...] = ()) -> Any:
    return MonthEndObservation(month, month_end_session(month), close, None, dividends)


def _build(closes: list[Fraction], dividends: dict[int, Fraction] | None = None) -> dict[int, Any]:
    t = F0 + 1
    observations = []
    for index, close in enumerate(closes):
        month = t - 14 + index
        paid = (dividends[month],) if dividends and month in dividends else ()
        observations.append(_obs(month, close, paid))
    return build_month_end_tr_index(
        "X", observations, price_basis=PriceBasis.SPLIT_ADJUSTED, base_level=fr(100)
    )


@pytest.mark.parametrize("ratio", SPLIT_RATIOS)
@pytest.mark.parametrize("split_offset", range(-14, 2))
def test_split_inside_the_window_leaves_the_signal_unchanged_when_adjusted(
    split_offset: int, ratio: Fraction
) -> None:
    """The split is effective at the month-end of month t+split_offset; closes before it are raw
    (pre-split) quotes. Dividing them by the split ratio restores one basis: the signal equals
    the no-split signal exactly. The unadjusted raw closes give a different signal exactly when
    the split lies strictly between TR_(t-13) and TR_(t-2), the only place it can matter."""
    t = F0 + 1
    split_month = t + split_offset
    adjusted = [fr(c) for c in ADJUSTED_CLOSES]
    raw = [
        c * ratio if t - 14 + i < split_month else c for i, c in enumerate(adjusted)
    ]  # raw quotes: higher before the split
    readjusted = [
        c / ratio if t - 14 + i < split_month else c for i, c in enumerate(raw)
    ]  # the split adjustment under test
    assert readjusted == adjusted
    no_split_signal = signal_of(_build(adjusted), F0)
    assert no_split_signal == fr(ADJUSTED_CLOSES[12], ADJUSTED_CLOSES[1]) - 1  # TR_(t-2)/TR_(t-13)
    assert signal_of(_build(readjusted), F0) == no_split_signal
    raw_signal = signal_of(_build(raw), F0)
    if t - 13 < split_month <= t - 2:
        assert raw_signal != no_split_signal  # trap: the split read as a price move
    else:
        assert raw_signal == no_split_signal  # the split lies outside the ratio endpoints


@pytest.mark.parametrize("split_offset", [-12, -8, -3, -2])
def test_split_in_a_window_with_a_dividend_elsewhere_is_exact(split_offset: int) -> None:
    """Split in one month, a dividend in another month (never the same month, WP3 U5): the signal
    is the product of (P_end + D)/P_start over the window on the adjusted basis (P1)."""
    t = F0 + 1
    dividend_month = t - 6
    assert dividend_month != t + split_offset
    ratio = fr(2)
    adjusted = [fr(c) for c in ADJUSTED_CLOSES]
    raw = [c * ratio if t - 14 + i < t + split_offset else c for i, c in enumerate(adjusted)]
    # raw dividend is quoted per pre-split share before the split: adjust it to the final basis
    raw_dividend = fr(3) * ratio if dividend_month < t + split_offset else fr(3)
    adjusted_dividend = raw_dividend / ratio if dividend_month < t + split_offset else raw_dividend
    assert adjusted_dividend == fr(3)
    readjusted = [c / ratio if t - 14 + i < t + split_offset else c for i, c in enumerate(raw)]
    index = _build(readjusted, {dividend_month: adjusted_dividend})
    result = compute_signal("X", index, F0)
    expected = fr(1)
    for k in range(t - 12, t - 1):
        close_now = adjusted[k - (t - 14)]
        close_before = adjusted[k - 1 - (t - 14)]
        dividend = fr(3) if k == dividend_month else fr(0)
        expected *= (close_now + dividend) / close_before
    assert result.signal == expected - 1
    assert result.identity_ratio == expected - 1
    no_dividend = signal_of(_build(adjusted), F0)
    assert result.signal != no_dividend  # the dividend month matters, the split does not


# ------------------------------------------------------------------------------------------ P6


def _required_history() -> dict[int, Any]:
    return {m: fr(100) for m in signal_window(F0).tr_months}


@pytest.mark.parametrize(("i", "j"), list(combinations(range(12), 2)))
def test_p6_reason_is_that_of_the_earliest_missing_month_for_every_pair(i: int, j: int) -> None:
    """Two missing required month-ends with different reasons: the earlier month's reason wins,
    whichever of the two reasons is on the earlier month (kills a 'latest' mutation)."""
    months = signal_window(F0).tr_months
    for first, second in (
        (MissingReason.PRE_LISTING, MissingReason.TERMINATED),
        (MissingReason.TERMINATED, MissingReason.PRE_LISTING),
    ):
        history = _required_history()
        history[months[i]] = MissingMonth(first)
        history[months[j]] = MissingMonth(second)
        result = compute_signal("X", history, F0)
        assert result.reason is first
        assert [(e.month, e.reason) for e in result.missing_month_ends] == [
            (months[i], first),
            (months[j], second),
        ]


@pytest.mark.parametrize(("i", "j"), [(0, 11), (3, 4), (10, 11)])
def test_p6_absent_month_is_unknown_and_obeys_the_same_earliest_rule(i: int, j: int) -> None:
    months = signal_window(F0).tr_months
    history = _required_history()
    del history[months[i]]  # absent: unknown (B2)
    history[months[j]] = MissingMonth(MissingReason.OUTAGE)
    assert compute_signal("X", history, F0).reason is MissingReason.UNKNOWN
    history = _required_history()
    history[months[i]] = MissingMonth(MissingReason.OUTAGE)
    del history[months[j]]
    assert compute_signal("X", history, F0).reason is MissingReason.OUTAGE
