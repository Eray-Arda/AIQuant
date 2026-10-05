"""WP9 momentum signal: window, validity (D31), reasons (P6), identity ([G p.10]), no look-ahead."""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

import pytest

import aiquant.factors.momentum as momentum
from aiquant.calendar.nyse import CalendarBoundsError
from aiquant.factors.errors import FactorError, FactorErrorCode, SignalIdentityError
from aiquant.factors.momentum import (
    ExclusionDetail,
    MissingMonth,
    SignalStatus,
    ValidityRule,
    compute_signal,
    compute_universe_signals,
    form_momentum_portfolio,
    monthly_returns,
    signal_window,
)
from aiquant.factors.months import month_ordinal
from aiquant.storage.reasons import MissingReason

F = month_ordinal(2024, 1)  # formation month t-1 (close 2024-01-31); t = 2024-02
TOL = 1e-10  # [G p.12] small Float64 fixtures


def fr(x: int, y: int = 1) -> Fraction:
    return Fraction(x, y)


def flat(level: int = 100, last: int | None = None) -> dict[int, Any]:
    """TR history for months t-13..t-2 (and t-1): flat at ``level``; ``last`` sets TR_(t-2)."""
    series: dict[int, Any] = {m: fr(level) for m in signal_window(F).tr_months}
    if last is not None:
        series[F - 1] = fr(last)
    series[F] = fr(level)
    return series


def test_window_covers_eleven_returns_and_skips_t_minus_1() -> None:
    w = signal_window(F)
    t = F + 1
    assert w.holding_month == t
    assert w.formation_month == w.skipped_month == t - 1
    assert w.return_months == tuple(range(t - 12, t - 1))  # t-12 .. t-2
    assert len(w.return_months) == 11
    assert w.tr_months == tuple(range(t - 13, t - 1))  # t-13 .. t-2
    assert len(w.tr_months) == 12
    assert w.skipped_month not in w.tr_months


@pytest.mark.parametrize("bad", [True, "2024-01", 1.0, None])
def test_window_rejects_non_int_month(bad: object) -> None:
    with pytest.raises(FactorError) as caught:
        signal_window(bad)  # type: ignore[arg-type]
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_signal_hand_example_product_equals_ratio() -> None:
    levels = [100, 110, 99, 99, 108, 120, 118, 130, 125, 140, 150, 160]  # t-13 .. t-2
    history: dict[int, Any] = dict(zip(signal_window(F).tr_months, map(fr, levels), strict=True))
    result = compute_signal("X", history, F)
    assert result.status is SignalStatus.SELECTED
    assert result.eligible
    assert result.validity_rule is ValidityRule.ALL_11_RETURNS_VALID
    assert result.signal == fr(160, 100) - 1 == fr(3, 5)
    assert result.identity_ratio == result.signal
    assert result.window_returns is not None
    assert len(result.window_returns) == 11
    product = Fraction(1)
    for r in result.window_returns:
        product *= 1 + r
    assert product - 1 == result.signal
    assert result.reason is None
    assert result.detail is None
    assert result.valid_return_count == 11
    assert result.holding_month == F + 1
    assert result.formation_month == F


def test_winner_has_a_higher_signal_than_loser() -> None:
    winner = compute_signal("W", flat(100, 150), F)
    loser = compute_signal("L", flat(100, 60), F)
    assert winner.signal is not None
    assert loser.signal is not None
    assert winner.signal > 0 > loser.signal


def test_skipped_month_never_changes_the_signal_and_never_excludes() -> None:
    base = flat(100, 120)
    for crazy in (fr(1), fr(10_000), MissingMonth(MissingReason.NO_TRADE), None):
        history = dict(base)
        if crazy is None:
            del history[F]
        else:
            history[F] = crazy
        result = compute_signal("X", history, F)
        assert result.eligible
        assert result.signal == fr(1, 5)
    # month t-1 appears only in the diagnostics when it is explicitly missing
    history = dict(base)
    history[F] = MissingMonth(MissingReason.NO_TRADE)
    assert compute_signal("X", history, F).missing_outside_window[0].month == F


def test_months_after_the_formation_month_are_never_read() -> None:
    base = flat(100, 120)
    reference = compute_signal("X", base, F)
    for future in (
        {F + 1: fr(5)},
        {F + 1: MissingMonth(MissingReason.OUTAGE), F + 2: "garbage"},
        {F + 3: 12345},  # not even a valid number type: it is not read
    ):
        altered: dict[int, Any] = {**base, **future}
        assert compute_signal("X", altered, F) == reference


def test_the_exact_path_identity_is_a_tautology_and_cannot_see_an_off_by_one_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review m4: both forms read the same (possibly wrong) window, so a window shifted by one month
    still satisfies the identity; the window is guarded by the hand fixtures' off-by-one mutation
    tests (fixtures 01 and 05), not by this check."""
    levels = [100, 110, 99, 99, 108, 120, 118, 130, 125, 140, 150, 160]  # t-13 .. t-2
    history: dict[int, Any] = dict(zip(signal_window(F).tr_months, map(fr, levels), strict=True))
    history[F] = fr(200)  # TR_(t-1), the skipped month
    correct = compute_signal("X", history, F)
    assert correct.signal == fr(3, 5)

    def shifted_window(formation_month: int) -> momentum.SignalWindow:
        """The classic off-by-one: the window includes t-1 (returns t-11 .. t-1, TR t-12 .. t-1)."""
        honest = signal_window(formation_month)
        returns = tuple(m + 1 for m in honest.return_months)
        return momentum.SignalWindow(
            formation_month=honest.formation_month,
            holding_month=honest.holding_month,
            skipped_month=honest.skipped_month,
            return_months=returns,
            tr_months=(returns[0] - 1, *returns),
        )

    monkeypatch.setattr(momentum, "signal_window", shifted_window)
    wrong = compute_signal("X", history, F)  # no SignalIdentityError: the identity still holds
    assert wrong.signal == wrong.identity_ratio == fr(200, 110) - 1  # TR_(t-1)/TR_(t-12) - 1
    assert wrong.signal != correct.signal  # but the signal is wrong: only the fixtures see that


class _GuardedHistory(dict[int, Any]):
    """A history that fails the test on any VALUE access to a month after the formation month."""

    def get(self, key: int, default: Any = None) -> Any:  # type: ignore[override]
        assert key <= F, f"month {key} lies after the formation month"
        return super().get(key, default)

    def __getitem__(self, key: int) -> Any:
        assert key <= F, f"month {key} lies after the formation month"
        return super().__getitem__(key)


def test_the_diagnostic_scan_runs_over_the_allowed_months_by_range() -> None:
    """Review NIT: the diagnostics for months outside the required range are found by iterating
    the allowed months (first month of the history .. formation month), never a later month."""
    history = _GuardedHistory(flat(100, 125))
    history[F - 30] = MissingMonth(MissingReason.PRE_LISTING)  # far before the window
    history[F - 14] = MissingMonth(MissingReason.NO_TRADE)  # just before t-13
    history[F] = MissingMonth(MissingReason.OUTAGE)  # the skipped month t-1
    dict.__setitem__(history, F + 1, "a later month: never looked up")
    dict.__setitem__(history, F + 5, MissingMonth(MissingReason.OUTAGE))
    result = compute_signal("X", history, F)
    assert result.eligible
    assert [(e.month, e.reason) for e in result.missing_outside_window] == [
        (F - 30, MissingReason.PRE_LISTING),
        (F - 14, MissingReason.NO_TRADE),
        (F, MissingReason.OUTAGE),
    ]
    # holes of the history (absent months) are not listed, as before; months of the required
    # range are never listed twice
    assert all(e.month not in signal_window(F).tr_months for e in result.missing_outside_window)


def test_a_history_with_only_later_months_has_no_diagnostics_and_is_excluded_as_unknown() -> None:
    history: dict[int, Any] = {F + 1: fr(100), F + 2: fr(100)}
    result = compute_signal("X", history, F)
    assert not result.eligible
    assert result.reason is MissingReason.UNKNOWN  # every required month is absent (B2)
    assert result.missing_outside_window == ()
    assert compute_signal("X", {}, F).missing_outside_window == ()


@pytest.mark.parametrize("position", [0, 5, 11])
def test_any_missing_required_month_excludes_with_its_reason(position: int) -> None:
    window = signal_window(F)
    history = flat(100, 130)
    month = window.tr_months[position]
    history[month] = MissingMonth(MissingReason.OUTAGE)
    result = compute_signal("X", history, F)
    assert result.status is SignalStatus.EXCLUDED
    assert not result.eligible
    assert result.signal is None
    assert result.identity_ratio is None
    assert result.window_returns is None
    assert result.reason is MissingReason.OUTAGE
    assert result.detail is ExclusionDetail.MISSING_RETURN_IN_WINDOW
    assert [e.month for e in result.missing_month_ends] == [month]
    expected_invalid = [k for k in window.return_months if k in (month, month + 1)]
    assert list(result.invalid_return_months) == expected_invalid
    assert result.valid_return_count == 11 - len(expected_invalid)


def test_reason_is_that_of_the_earliest_missing_month_p6() -> None:
    window = signal_window(F)
    history = flat()
    history[window.tr_months[2]] = MissingMonth(MissingReason.PRE_LISTING)
    history[window.tr_months[8]] = MissingMonth(MissingReason.TERMINATED)
    assert compute_signal("X", history, F).reason is MissingReason.PRE_LISTING
    history = flat()
    history[window.tr_months[2]] = MissingMonth(MissingReason.TERMINATED)
    history[window.tr_months[8]] = MissingMonth(MissingReason.PRE_LISTING)
    assert compute_signal("X", history, F).reason is MissingReason.TERMINATED
    both = compute_signal("X", history, F)
    assert [e.reason for e in both.missing_month_ends] == [
        MissingReason.TERMINATED,
        MissingReason.PRE_LISTING,
    ]


def test_absent_month_is_missing_with_reason_unknown_never_zero() -> None:
    history = flat()
    del history[signal_window(F).tr_months[4]]
    result = compute_signal("X", history, F)
    assert result.signal is None
    assert result.reason is MissingReason.UNKNOWN
    history[signal_window(F).tr_months[4]] = None  # type: ignore[assignment]
    assert compute_signal("X", history, F).reason is MissingReason.UNKNOWN


def test_empty_history_is_excluded_with_unknown() -> None:
    result = compute_signal("X", {}, F)
    assert result.reason is MissingReason.UNKNOWN
    assert result.valid_return_count == 0
    assert len(result.missing_month_ends) == 12


@pytest.mark.parametrize("bad", [fr(0), fr(-3), 0.0, -1.0, math.nan, math.inf])
def test_non_positive_or_non_finite_level_is_missing_with_schema_error(bad: Any) -> None:
    history: dict[int, Any] = (
        dict.fromkeys(signal_window(F).tr_months, 100.0)
        if isinstance(bad, float)
        else {m: fr(100) for m in signal_window(F).tr_months}
    )
    history[signal_window(F).tr_months[3]] = bad
    result = compute_signal("X", history, F)
    assert result.signal is None
    assert result.reason is MissingReason.SCHEMA_ERROR


def test_integer_and_bool_levels_are_rejected_not_converted() -> None:
    for bad in (100, True, "100"):
        history = flat()
        history[signal_window(F).tr_months[3]] = bad
        with pytest.raises(TypeError):
            compute_signal("X", history, F)


def test_garbage_before_the_formation_month_but_outside_the_window_is_rejected() -> None:
    history = flat()
    history[F - 20] = 7  # an int level that would be silently misread
    with pytest.raises(TypeError):
        compute_signal("X", history, F)


def test_missing_months_outside_the_required_range_are_listed_not_excluding() -> None:
    history = flat(100, 125)
    history[F - 20] = MissingMonth(MissingReason.PRE_LISTING)
    history[F - 13 - 1] = MissingMonth(MissingReason.NO_TRADE)  # just before t-13
    result = compute_signal("X", history, F)
    assert result.eligible
    assert result.signal == fr(1, 4)
    assert [(e.month, e.reason) for e in result.missing_outside_window] == [
        (F - 20, MissingReason.PRE_LISTING),
        (F - 14, MissingReason.NO_TRADE),
    ]


def test_mixed_number_types_rejected() -> None:
    history = flat()
    history[signal_window(F).tr_months[1]] = 100.0
    with pytest.raises(FactorError) as caught:
        compute_signal("X", history, F)
    assert caught.value.code is FactorErrorCode.MIXED_NUMBER_TYPES


def test_float_signal_needs_an_explicit_tolerance() -> None:
    history: dict[int, Any] = dict.fromkeys(signal_window(F).tr_months, 100.0)
    with pytest.raises(FactorError) as caught:
        compute_signal("X", history, F)
    assert caught.value.code is FactorErrorCode.TOLERANCE_NOT_SPECIFIED
    assert compute_signal("X", history, F, identity_abs_tol=TOL).signal == 0.0


@pytest.mark.parametrize("bad", [-1.0, math.nan, math.inf])
def test_float_tolerance_must_be_finite_and_non_negative(bad: float) -> None:
    history: dict[int, Any] = dict.fromkeys(signal_window(F).tr_months, 100.0)
    with pytest.raises(FactorError) as caught:
        compute_signal("X", history, F, identity_abs_tol=bad)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_excluded_float_history_needs_no_tolerance() -> None:
    history: dict[int, Any] = dict.fromkeys(signal_window(F).tr_months, 100.0)
    del history[signal_window(F).tr_months[0]]
    assert compute_signal("X", history, F).signal is None


def test_identity_disagreement_raises_for_exact_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never silently pick one: a wrong product form (simulated off-by-one) is an error."""
    monkeypatch.setattr(momentum, "reduce", lambda function, iterable: fr(3, 2))
    with pytest.raises(SignalIdentityError) as caught:
        compute_signal("S9", flat(100, 130), F)
    err = caught.value
    assert err.code is FactorErrorCode.SIGNAL_IDENTITY_DISAGREEMENT
    assert err.security_id == "S9"
    assert err.formation_month == F
    assert err.product == fr(1, 2)
    assert err.ratio == fr(3, 10)
    assert "S9" in str(err)
    assert isinstance(err, ValueError)


@pytest.mark.parametrize(
    ("product", "raises"),
    [(1.3, False), (1.3 + 5e-11, False), (1.3 + 1e-6, True), (math.nan, True), (math.inf, True)],
)
def test_identity_tolerance_for_floats(
    monkeypatch: pytest.MonkeyPatch, product: float, raises: bool
) -> None:
    history: dict[int, Any] = dict.fromkeys(signal_window(F).tr_months, 100.0)
    history[F - 1] = 130.0
    monkeypatch.setattr(momentum, "reduce", lambda function, iterable: product)
    if raises:
        with pytest.raises(SignalIdentityError):
            compute_signal("X", history, F, identity_abs_tol=TOL)
    else:
        assert compute_signal("X", history, F, identity_abs_tol=TOL).signal is not None


def test_monthly_returns_validity_and_missing_marker() -> None:
    history = {
        1: fr(100),
        2: fr(110),
        3: MissingMonth(MissingReason.OUTAGE),
        4: fr(121),
        5: fr(121),
    }
    out = monthly_returns(history, [2, 3, 4, 5, 9])
    assert out[2] == fr(1, 10)
    assert out[3] == MissingMonth(MissingReason.OUTAGE)  # current missing
    assert out[4] == MissingMonth(MissingReason.OUTAGE)  # previous missing: not bridged
    assert out[5] == 0
    assert out[9] == MissingMonth(MissingReason.UNKNOWN)  # absent months are unknown
    two = monthly_returns(
        {1: MissingMonth(MissingReason.PRE_LISTING), 2: MissingMonth(MissingReason.OUTAGE)}, [2]
    )
    assert two[2] == MissingMonth(MissingReason.PRE_LISTING)  # the earlier month's reason


def test_universe_signals_are_sorted_and_order_independent() -> None:
    histories = {"B": flat(100, 110), "A": flat(100, 120), "C": flat(100, 90)}
    a = compute_universe_signals(histories, ["B", "A", "C"], F)
    b = compute_universe_signals(dict(reversed(list(histories.items()))), ["C", "A", "B"], F)
    assert a == b
    assert [r.security_id for r in a] == ["A", "B", "C"]


def test_universe_ids_without_history_are_excluded_and_extra_histories_ignored() -> None:
    histories = {"A": flat(100, 120), "ZZZ": flat(100, 90)}
    results = compute_universe_signals(histories, ["A", "NEW"], F)
    assert [r.security_id for r in results] == ["A", "NEW"]
    assert results[0].eligible
    assert results[1].reason is MissingReason.UNKNOWN
    assert not results[1].eligible


@pytest.mark.parametrize("ids", [["A", "A"], ["A", ""], ["A", 3]])
def test_universe_ids_must_be_unique_non_empty_strings(ids: list[Any]) -> None:
    with pytest.raises(FactorError) as caught:
        compute_universe_signals({}, ids, F)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def _synthetic_universe(
    n: int, window_missing: dict[str, MissingReason] | None = None
) -> dict[str, Any]:
    window = signal_window(F)
    out: dict[str, Any] = {}
    for i in range(1, n + 1):
        series: dict[int, Any] = {m: fr(1000) for m in window.tr_months}
        series[window.tr_months[-1]] = fr(1000 + i)
        out[f"S{i:03d}"] = series
    for name, reason in (window_missing or {}).items():
        out[name][window.tr_months[3]] = MissingMonth(reason)
    return out


def test_full_pipeline_100_names_available() -> None:
    histories = _synthetic_universe(100)
    formation = form_momentum_portfolio(histories, sorted(histories), F, synthetic=True)
    assert formation.formation_session.isoformat() == "2024-01-31"
    assert formation.holding_month == F + 1
    assert formation.month_label() == "2024-02"
    assert formation.eligible_count == formation.universe_count == 100
    assert formation.fraction_excluded == 0
    assert formation.exclusions == ()
    rebalance = formation.rebalance
    assert rebalance.available
    assert rebalance.winners is not None
    assert rebalance.losers is not None
    assert rebalance.winners[0] == "S100"
    assert rebalance.losers[-1] == "S001"
    assert len(rebalance.winners) == len(rebalance.losers) == 20


def test_full_pipeline_exclusions_reduce_eligibility_and_block_the_rebalance() -> None:
    histories = _synthetic_universe(101, {"S050": MissingReason.NO_TRADE})
    formation = form_momentum_portfolio(histories, sorted(histories), F, synthetic=True)
    assert formation.universe_count == 101
    assert formation.eligible_count == 100
    assert formation.fraction_excluded == fr(1, 101)
    assert [e.security_id for e in formation.exclusions] == ["S050"]
    assert formation.rebalance.available  # exactly 100 remain
    histories = _synthetic_universe(
        101, {"S050": MissingReason.NO_TRADE, "S051": MissingReason.OUTAGE}
    )
    formation = form_momentum_portfolio(histories, sorted(histories), F, synthetic=True)
    assert formation.eligible_count == 99
    assert not formation.rebalance.available
    assert formation.rebalance.winners is None  # the sample is not filled


def test_empty_universe_has_undefined_fraction_not_zero() -> None:
    formation = form_momentum_portfolio({}, [], F, synthetic=True)
    assert formation.universe_count == 0
    assert formation.fraction_excluded is None
    assert not formation.rebalance.available


def test_pipeline_formation_outside_the_calendar_is_refused() -> None:
    with pytest.raises(CalendarBoundsError):
        form_momentum_portfolio({}, [], month_ordinal(2027, 1), synthetic=True)
