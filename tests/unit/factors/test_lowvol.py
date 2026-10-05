"""WP10 low-volatility signal: unit tests of definition, validity, gaps, boundaries, terminal rule.

Plan WP10 tests covered here: annualization factor, zero-return stretches, illiquid stale prices,
exactly the 240-observation boundary, the maximum gap (5 kept, 6 excluded, edge runs), the terminal
rule and its precedence, exclusion reasons. Hand-checkable series: alternating closes 100/110
(returns +1/10 and -1/11, 126 each: vol^2 = 1750329/759275, fixture 01 S001). The forward-vol
leakage trap, the property tests and the portfolio live in the sibling ``test_lowvol_*`` modules and
in ``tests/integration/test_wp10_fixtures.py``.
"""

from __future__ import annotations

import importlib.util
import math
import random
import sys
from collections.abc import Mapping
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType

import pytest

from aiquant.factors.lowvol import (
    ANNUALISATION_FACTOR,
    ANNUALISATION_SESSIONS,
    MIN_VALID_OBSERVATIONS,
    REQUIRED_CLOSES,
    WINDOW_RETURN_SLOTS,
    CloseObservation,
    LowVolDetail,
    LowVolResult,
    LowVolStatus,
    TerminalEventRecord,
    compute_lowvol,
    daily_total_return,
    lowvol_window,
    sample_variance_exact,
)
from aiquant.storage.reasons import MissingReason


def _load_world() -> ModuleType:
    path = Path(__file__).with_name("wp10_world.py")
    spec = importlib.util.spec_from_file_location("wp10_world", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp10_world"] = module
    spec.loader.exec_module(module)
    return module


W = _load_world()
F1: date = W.F1
GAP = W.MAX_GAP_D37
#: vol^2 of the alternating 100/110 series on the full window (fixture 01 S001), exact.
ALT_VOL_SQUARED = Fraction(1750329, 759275)


def run(
    observations: Mapping[date, CloseObservation],
    *,
    gap: int = GAP,
    formation: date = F1,
    **kwargs: object,
) -> LowVolResult:
    return compute_lowvol(
        "X",
        observations,
        formation,
        max_gap_sessions=gap,
        price_basis=W.BASIS,
        **kwargs,  # type: ignore[arg-type]
    )


def alt_run(
    invalid: dict[int, str] | None = None, *, gap: int = GAP, **kwargs: object
) -> LowVolResult:
    """The alternating series with ``{index: 'S'|'M'}`` applied (index 0 = the anchor)."""
    closes, flags = W.with_flags(W.alternating(REQUIRED_CLOSES), invalid or {})
    return run(W.window_observations(closes, flags), gap=gap, **kwargs)


def deviation_variance(returns: list[Fraction]) -> Fraction:
    """The textbook form sum (x - mean)^2 / (n - 1), written independently of the module."""
    n = len(returns)
    mean = sum(returns, Fraction(0)) / n
    return sum(((x - mean) ** 2 for x in returns), Fraction(0)) / (n - 1)


# --------------------------------------------------------------------------- constants and window


def test_constants_are_the_guide_values() -> None:
    assert WINDOW_RETURN_SLOTS == 252  # [G p.10], D38
    assert REQUIRED_CLOSES == 253  # D38: anchor close plus one close per slot
    assert MIN_VALID_OBSERVATIONS == 240  # [G p.10]
    assert ANNUALISATION_SESSIONS == 252  # [G p.10]
    assert math.sqrt(252) == ANNUALISATION_FACTOR


@pytest.mark.parametrize(
    ("formation", "anchor", "first"),
    [
        (date(2024, 1, 31), date(2023, 1, 30), date(2023, 1, 31)),
        (date(2024, 2, 29), date(2023, 2, 28), date(2023, 3, 1)),
    ],
)
def test_window_ends_at_the_formation_close_and_has_253_closes(
    formation: date, anchor: date, first: date
) -> None:
    window = lowvol_window(formation)
    assert window.anchor_session == anchor
    assert window.return_sessions[0] == first
    assert window.return_sessions[-1] == formation  # inclusive: the formation close is a slot
    assert len(window.return_sessions) == 252
    assert len(window.sessions) == 253
    assert window.sessions[0] == anchor
    assert list(window.sessions) == sorted(set(window.sessions))
    assert all(day <= formation for day in window.sessions)


@pytest.mark.parametrize(
    "bad", [date(2024, 2, 3), date(2024, 1, 15), date(2024, 3, 29), date(2023, 12, 25)]
)
def test_formation_must_be_an_nyse_session(bad: date) -> None:
    with pytest.raises(ValueError, match="SCHEMA_ERROR"):
        lowvol_window(bad)


# --------------------------------------------------------------------------- the return


@pytest.mark.parametrize(
    ("prev", "close", "dividend", "expected"),
    [
        (50, 51, None, Fraction(1, 50)),  # DR1 plain
        (50, 51, 1, Fraction(1, 25)),  # DR2 dividend on the ex-date (price-only trap 1/50)
        (Fraction(100, 2), 55, None, Fraction(1, 10)),  # DR3 split-adjusted previous close
        (110, 100, 1, Fraction(-9, 110)),  # S003 case: (100+1)/110-1, not -1/11
        (100, 100, None, Fraction(0)),  # genuine unchanged price: a valid zero return
    ],
)
def test_daily_total_return_formula(
    prev: int | Fraction, close: int, dividend: int | None, expected: Fraction
) -> None:
    got = daily_total_return(
        Fraction(prev), Fraction(close), None if dividend is None else Fraction(dividend)
    )
    assert got == expected


def test_daily_total_return_refuses_floats_and_bad_values() -> None:
    with pytest.raises(ValueError, match="EXACT_PATH_REQUIRED"):
        daily_total_return(50.0, 51.0, 0.0)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="MIXED_NUMBER_TYPES"):
        daily_total_return(50.0, 51.0)  # type: ignore[arg-type]  # the implicit 0 is exact
    with pytest.raises(TypeError):
        daily_total_return(50, 51)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="strictly positive"):
        daily_total_return(Fraction(0), Fraction(1))


def test_dividend_enters_exactly_the_ex_date_slot() -> None:
    """A dividend of 1 on a 110 -> 100 session gives -9/110 for that slot only (P-L5)."""
    closes = W.alternating(REQUIRED_CLOSES)
    # even index = 100, odd = 110: index 100 closes at 100 after 110 at index 99, a down session
    ex_date = W.window_of().sessions[100]
    plain = run(W.window_observations(closes))
    paid = run(W.window_observations(closes, dividends={ex_date: Fraction(1)}))
    returns = [Fraction(1, 10) if i % 2 == 1 else Fraction(-1, 11) for i in range(1, 253)]
    assert plain.variance_sample == deviation_variance(returns)
    returns[99] = Fraction(-9, 110)  # slot index 100 is returns[99]
    assert paid.variance_sample == deviation_variance(returns)
    assert paid.variance_sample != plain.variance_sample


def test_dividend_on_an_invalid_slot_is_ignored_not_bridged() -> None:
    closes, flags = W.with_flags(W.alternating(REQUIRED_CLOSES), {100: "M"})
    ex_date = W.window_of().sessions[100]  # the missing close's own session
    base = run(W.window_observations(closes, flags))
    paid = run(W.window_observations(closes, flags, dividends={ex_date: Fraction(5)}))
    assert paid == base
    assert base.valid_observation_count == 250


def test_anchor_session_dividend_is_used_by_no_slot() -> None:
    closes = W.alternating(REQUIRED_CLOSES)
    anchor = W.window_of().anchor_session
    base = run(W.window_observations(closes))
    paid = run(W.window_observations(closes, dividends={anchor: Fraction(5)}))
    assert paid == base


# --------------------------------------------------------------------------- the variance


def test_sample_variance_exact_hand_case() -> None:
    """n = 2: variance = (a - b)^2 / 2; a = 1/10, b = -1/11: (21/110)^2 / 2 = 441/24200."""
    mean, ssd, variance = sample_variance_exact([Fraction(1, 10), Fraction(-1, 11)])
    assert mean == Fraction(1, 220)
    assert ssd == Fraction(441, 24200)
    assert variance == Fraction(441, 24200)  # divisor n - 1 = 1


def test_sample_variance_uses_divisor_n_minus_one_not_n() -> None:
    returns = [Fraction(1), Fraction(2), Fraction(3), Fraction(6)]
    _, ssd, variance = sample_variance_exact(returns)
    assert ssd == Fraction(14)  # mean 3: 4 + 1 + 0 + 9
    assert variance == Fraction(14, 3)  # not 14/4 (the population variance)


def test_ssd_identity_equals_the_deviation_form_on_random_returns() -> None:
    rng = random.Random("ssd-identity")  # noqa: S311 - synthetic data, seeded
    for _ in range(40):
        n = rng.randint(2, 60)
        returns = [Fraction(rng.randint(-99, 400), rng.randint(50, 400)) for _ in range(n)]
        mean, ssd, variance = sample_variance_exact(returns)
        assert mean == sum(returns, Fraction(0)) / n
        assert variance == deviation_variance(returns)
        assert ssd == sum(((x - mean) ** 2 for x in returns), Fraction(0))


def test_sample_variance_rejects_too_few_returns_and_floats() -> None:
    with pytest.raises(ValueError, match="SCHEMA_ERROR"):
        sample_variance_exact([Fraction(1)])
    with pytest.raises(ValueError, match="SCHEMA_ERROR"):
        sample_variance_exact([])
    with pytest.raises(ValueError, match="EXACT_PATH_REQUIRED"):
        sample_variance_exact([0.1, 0.2])  # type: ignore[list-item]


def test_alternating_series_matches_the_independent_exact_value() -> None:
    result = alt_run()
    assert result.status is LowVolStatus.ELIGIBLE
    returns = [Fraction(1, 10) if i % 2 == 1 else Fraction(-1, 11) for i in range(1, 253)]
    assert result.variance_sample == deviation_variance(returns)
    assert result.variance_annualised == ALT_VOL_SQUARED
    assert result.mean_return == Fraction(1, 220)
    assert result.valid_observation_count == 252
    assert result.invalid_return_count == 0
    assert result.gap_runs == ()
    assert result.longest_gap_sessions == 0
    assert result.reason_code is None
    assert result.details == ()


# --------------------------------------------------------------------------- annualisation


def test_annualisation_is_sqrt_252_and_independent_of_n() -> None:
    """vol^2 = 252 x variance for 252 valid returns and for 240 (n does not enter the factor)."""
    full = alt_run()
    reduced = alt_run({20: "S", 60: "M", 100: "S", 140: "M", 180: "S", 220: "M"})
    assert reduced.valid_observation_count == 240
    for result in (full, reduced):
        assert result.variance_sample is not None
        assert result.variance_annualised == 252 * result.variance_sample
        vol = result.vol_annualised_float
        assert vol is not None
        assert math.isclose(vol * vol, float(252 * result.variance_sample), rel_tol=1e-12)
        daily_sd = math.sqrt(float(result.variance_sample))
        assert math.isclose(vol, daily_sd * math.sqrt(252), rel_tol=1e-15)


def test_annualisation_mutations_are_all_different_from_the_implementation() -> None:
    """sqrt(365), none and x252 (fixture 01 mutation references) give other values."""
    result = alt_run()
    assert result.variance_sample is not None
    daily_var = result.variance_sample
    correct = 252 * daily_var
    assert correct == ALT_VOL_SQUARED
    assert 365 * daily_var != correct
    assert daily_var != correct
    assert 252 * 252 * daily_var != correct


def test_float_vol_is_reporting_only_and_matches_the_exact_square_root() -> None:
    result = alt_run()
    vol = result.vol_annualised_float
    assert vol is not None
    assert abs(vol - math.sqrt(float(ALT_VOL_SQUARED))) <= 1e-12
    assert abs(vol - 1.518309445997079253772781) <= 1e-10  # fixture 01 S001 decimal


def test_excluded_result_has_no_vol_and_no_signal() -> None:
    result = alt_run({100: "M"}, gap=1)
    assert result.status is LowVolStatus.EXCLUDED
    assert result.vol_annualised_float is None
    assert result.signal is None
    assert result.variance_sample is None
    assert result.variance_annualised is None
    assert result.mean_return is None
    assert result.sum_squared_deviations is None


def test_signal_is_the_negative_variance_so_low_risk_ranks_first() -> None:
    calm = alt_run()
    wild_closes = W.alternating(REQUIRED_CLOSES, 100, 150)
    wild = run(W.window_observations(wild_closes))
    assert calm.signal is not None
    assert wild.signal is not None
    assert calm.signal == -calm.variance_sample  # type: ignore[operator]
    assert calm.signal > wild.signal  # lower risk = larger signal = long leg


# --------------------------------------------------------------------------- zero returns and stale


def test_genuine_constant_close_is_252_valid_zero_returns_vol_zero_eligible() -> None:
    """Fixture 03 S001: a name that really traded at one price all year has vol exactly 0."""
    result = run(W.window_observations([100] * REQUIRED_CLOSES))
    assert result.status is LowVolStatus.ELIGIBLE
    assert result.valid_observation_count == 252
    assert result.variance_sample == 0
    assert result.vol_annualised_float == 0.0
    assert result.signal == 0  # -0 == 0: ties with any other zero-vol name by id


def test_all_stale_constant_close_is_not_a_zero_vol_name() -> None:
    """Fixture 03 S002: the same close list, every bar stale: no observation, excluded."""
    closes, flags = W.with_flags([100] * REQUIRED_CLOSES, dict.fromkeys(range(1, 253), "S"))
    result = run(W.window_observations(closes, flags))
    assert result.status is LowVolStatus.EXCLUDED
    assert result.valid_observation_count == 0
    assert result.longest_gap_sessions == 252
    assert result.reason_code is MissingReason.NO_TRADE
    assert result.details == (
        LowVolDetail.BELOW_MIN_VALID_OBSERVATIONS,
        LowVolDetail.MAX_GAP_EXCEEDED,
    )
    assert result.vol_annualised_float is None  # never a "safest name" with vol 0


def test_genuine_zero_stretch_enters_the_variance_but_a_stale_stretch_does_not() -> None:
    base = W.alternating(REQUIRED_CLOSES)
    stretch = dict.fromkeys(range(100, 110), 100)  # ten sessions at close 100
    zeros = [100 if i in stretch else c for i, c in enumerate(base)]
    genuine = run(W.window_observations(zeros))
    assert genuine.valid_observation_count == 252  # ten genuine zero returns are valid
    returns = [
        daily_total_return(Fraction(zeros[i - 1]), Fraction(zeros[i])) for i in range(1, 253)
    ]
    assert returns.count(Fraction(0)) >= 10
    assert genuine.variance_sample == deviation_variance(returns)
    closes, flags = W.with_flags(zeros, dict.fromkeys(range(100, 110), "S"))
    stale = run(W.window_observations(closes, flags))
    assert stale.valid_observation_count == 252 - 11  # L stale closes invalidate L + 1 slots
    assert stale.longest_gap_sessions == 11
    assert stale.status is LowVolStatus.EXCLUDED
    # mutation: counting the stale carry as a valid zero return gives the genuine value
    assert stale.variance_sample is None
    assert genuine.variance_sample is not None


def test_stale_close_value_is_never_read() -> None:
    base_closes, flags = W.with_flags(W.alternating(REQUIRED_CLOSES), {100: "S", 101: "S"})
    base = run(W.window_observations(base_closes, flags))
    tampered = list(base_closes)
    tampered[100] = 987_654  # the stale carried value is arbitrary: it must not matter
    tampered[101] = 3
    assert run(W.window_observations(tampered, flags)) == base


# --------------------------------------------------------------------------- slot validity and runs


@pytest.mark.parametrize("kind", ["S", "M"])
@pytest.mark.parametrize("index", [1, 2, 50, 126, 251])
def test_one_invalid_interior_close_invalidates_exactly_two_slots(index: int, kind: str) -> None:
    result = alt_run({index: kind})
    assert result.invalid_return_count == 2
    assert result.valid_observation_count == 250
    sessions = W.window_of().sessions
    assert [(g.first_session, g.last_session, g.length) for g in result.gap_runs] == [
        (sessions[index], sessions[index + 1], 2)
    ]


@pytest.mark.parametrize("length", [1, 2, 3, 4, 5, 6, 7])
def test_l_consecutive_invalid_closes_give_a_run_of_l_plus_one(length: int) -> None:
    start = 100
    result = alt_run(dict.fromkeys(range(start, start + length), "M"), gap=100)
    assert result.longest_gap_sessions == length + 1
    assert result.invalid_return_count == length + 1
    assert result.status is LowVolStatus.ELIGIBLE  # 252 - 8 >= 240 and the gap is allowed


def test_invalid_closes_two_apart_merge_into_one_run_three_apart_do_not() -> None:
    sessions = W.window_of().sessions
    merged = alt_run({50: "M", 52: "M"})
    assert [g.length for g in merged.gap_runs] == [4]  # slots 50, 51, 52, 53
    split = alt_run({50: "M", 53: "M"})
    assert [g.length for g in split.gap_runs] == [2, 2]  # slots 50, 51 and 53, 54
    assert split.gap_runs[0].last_session == sessions[51]
    assert split.gap_runs[1].first_session == sessions[53]


def test_leading_run_counts_and_the_anchor_alone_invalidates_one_slot() -> None:
    result = alt_run({0: "M"})  # the anchor close is missing: slot 1 has no previous close
    assert result.invalid_return_count == 1
    assert result.longest_gap_sessions == 1
    assert result.gap_runs[0].first_session == W.window_of().return_sessions[0]
    leading = alt_run({0: "M", 1: "M", 2: "M"})  # like fixture 02 S007
    assert leading.longest_gap_sessions == 3
    assert leading.gap_runs[0].first_session == W.window_of().return_sessions[0]


def test_trailing_run_counts_the_formation_close_slot() -> None:
    last = {252: "S"}
    one = alt_run(last)
    assert one.invalid_return_count == 1  # the formation close is stale: its own slot only
    assert one.gap_runs[0].last_session == F1
    three = alt_run({250: "S", 251: "S", 252: "S"})  # like fixture 02 S008
    assert three.longest_gap_sessions == 3
    assert three.gap_runs[0].last_session == F1


@pytest.mark.parametrize("edge", ["leading", "trailing"])
@pytest.mark.parametrize(("length", "kept"), [(5, True), (6, False)])
def test_edge_run_gap_5_kept_6_excluded(edge: str, length: int, kept: bool) -> None:
    if edge == "leading":
        invalid = dict.fromkeys(range(0, length), "M")  # anchor and first length-1 sessions
    else:
        invalid = dict.fromkeys(range(253 - length, 253), "S")
    result = alt_run(invalid)
    assert result.longest_gap_sessions == length
    assert (result.status is LowVolStatus.ELIGIBLE) is kept
    if not kept:
        assert result.details == (LowVolDetail.MAX_GAP_EXCEEDED,)  # count 246 passes


@pytest.mark.parametrize(("closes_invalid", "kept"), [(4, True), (5, False)])
def test_interior_gap_5_is_kept_and_gap_6_is_excluded(closes_invalid: int, kept: bool) -> None:
    result = alt_run(dict.fromkeys(range(120, 120 + closes_invalid), "M"))
    assert result.longest_gap_sessions == closes_invalid + 1
    assert (result.status is LowVolStatus.ELIGIBLE) is kept
    if not kept:
        assert result.reason_code is MissingReason.OUTAGE
        assert result.details == (LowVolDetail.MAX_GAP_EXCEEDED,)


@pytest.mark.parametrize(
    ("gap", "expected_status"),
    [
        (0, LowVolStatus.EXCLUDED),
        (1, LowVolStatus.EXCLUDED),
        (2, LowVolStatus.ELIGIBLE),
        (3, LowVolStatus.ELIGIBLE),
        (5, LowVolStatus.ELIGIBLE),
        (12, LowVolStatus.ELIGIBLE),
    ],
)
def test_the_maximum_gap_is_a_parameter_and_equality_is_allowed(
    gap: int, expected_status: LowVolStatus
) -> None:
    """One invalid close = a run of 2: excluded at 0 and 1, allowed from 2 (equality allowed)."""
    assert alt_run({100: "M"}, gap=gap).status is expected_status


def test_no_invalid_slot_is_kept_even_at_gap_zero() -> None:
    assert alt_run(gap=0).status is LowVolStatus.ELIGIBLE


def test_absent_window_session_is_missing_unknown_never_zero() -> None:
    observations = W.window_observations(W.alternating(REQUIRED_CLOSES))
    gone = W.window_of().sessions[100]
    del observations[gone]
    result = run(observations, gap=1)
    assert result.status is LowVolStatus.EXCLUDED
    assert result.reason_code is MissingReason.UNKNOWN
    assert result.invalid_return_count == 2


def test_security_without_any_observation_is_excluded_unknown() -> None:
    result = run({})
    assert result.status is LowVolStatus.EXCLUDED
    assert result.reason_code is MissingReason.UNKNOWN
    assert result.valid_observation_count == 0
    assert result.longest_gap_sessions == 252
    assert result.details == (
        LowVolDetail.BELOW_MIN_VALID_OBSERVATIONS,
        LowVolDetail.MAX_GAP_EXCEEDED,
    )


@pytest.mark.parametrize("bad_close", [Fraction(0), Fraction(-5)])
def test_non_positive_close_is_missing_schema_error_not_a_return(bad_close: Fraction) -> None:
    closes = W.alternating(REQUIRED_CLOSES)
    observations = W.window_observations(closes)
    session = W.window_of().sessions[100]
    observations[session] = CloseObservation(session, bad_close)
    result = run(observations, gap=1)
    assert result.status is LowVolStatus.EXCLUDED
    assert result.reason_code is MissingReason.SCHEMA_ERROR
    assert result.invalid_return_count == 2


# --------------------------------------------------------------------------- 240 boundary


def test_exactly_240_valid_observations_is_kept() -> None:
    result = alt_run({20: "S", 60: "M", 100: "S", 140: "M", 180: "S", 220: "M"}, gap=2)
    assert result.valid_observation_count == 240
    assert result.invalid_return_count == 12
    assert result.longest_gap_sessions == 2
    assert result.status is LowVolStatus.ELIGIBLE


def test_239_valid_observations_is_excluded_by_the_count_alone() -> None:
    result = alt_run({0: "M", 20: "S", 60: "M", 100: "S", 140: "M", 180: "S", 220: "M"}, gap=2)
    assert result.valid_observation_count == 239
    assert result.longest_gap_sessions == 2
    assert result.status is LowVolStatus.EXCLUDED
    assert result.details == (LowVolDetail.BELOW_MIN_VALID_OBSERVATIONS,)


def test_240_boundary_with_runs_of_four_decides_by_count_and_gap_separately() -> None:
    """Three runs of three invalid closes (4 slots each) = 12 invalid slots = 240 valid."""
    invalid = dict.fromkeys((20, 21, 22, 100, 101, 102, 180, 181, 182), "M")
    at_five = alt_run(invalid, gap=5)
    assert (at_five.valid_observation_count, at_five.longest_gap_sessions) == (240, 4)
    assert at_five.status is LowVolStatus.ELIGIBLE
    at_three = alt_run(invalid, gap=3)  # count passes, gap fails
    assert at_three.details == (LowVolDetail.MAX_GAP_EXCEEDED,)
    plus_one = alt_run({**invalid, 252: "M"}, gap=5)  # a 13th invalid slot: 239
    assert plus_one.valid_observation_count == 239
    assert plus_one.details == (LowVolDetail.BELOW_MIN_VALID_OBSERVATIONS,)


# --------------------------------------------------------------------------- exclusion reasons


def test_reason_is_the_earliest_invalid_slot_not_the_one_that_decides() -> None:
    """P-L7 (B10): an early single outage names the reason although a later no_trade run decides."""
    closes, flags = W.with_flags(
        W.alternating(REQUIRED_CLOSES), {10: "M", **dict.fromkeys(range(150, 156), "S")}
    )
    reasons = {W.window_of().sessions[10]: MissingReason.OUTAGE}
    result = run(W.window_observations(closes, flags, missing_reasons=reasons))
    assert result.details == (LowVolDetail.MAX_GAP_EXCEEDED,)
    assert result.reason_code is MissingReason.OUTAGE


def test_reason_of_a_slot_with_two_invalid_closes_is_the_earlier_close() -> None:
    """Slot 1: invalid anchor (pre_listing) and invalid first close (stale): the earlier wins."""
    closes = W.alternating(REQUIRED_CLOSES)
    flags = "M" + "S" * 5 + "." * 247
    closes = [None, *closes[1:]]
    reasons = {W.window_of().sessions[0]: MissingReason.PRE_LISTING}
    result = run(W.window_observations(closes, flags, missing_reasons=reasons), gap=2)
    assert result.reason_code is MissingReason.PRE_LISTING
    assert result.longest_gap_sessions == 6


@pytest.mark.parametrize("reason", [r for r in MissingReason if r is not MissingReason.TERMINATED])
def test_each_missing_reason_code_is_carried_through(reason: MissingReason) -> None:
    closes, flags = W.with_flags(
        W.alternating(REQUIRED_CLOSES), dict.fromkeys(range(120, 126), "M")
    )
    reasons = dict.fromkeys(W.window_of().sessions[120:126], reason)
    result = run(W.window_observations(closes, flags, missing_reasons=reasons))
    assert result.reason_code is reason
    assert result.status is LowVolStatus.EXCLUDED


def test_stale_reason_is_no_trade() -> None:
    result = alt_run(dict.fromkeys(range(120, 127), "S"))
    assert result.reason_code is MissingReason.NO_TRADE


def test_details_are_sorted_by_code_point_and_complete() -> None:
    result = alt_run(dict.fromkeys(range(40, 80), "M"), gap=5)
    assert result.details == (
        LowVolDetail.BELOW_MIN_VALID_OBSERVATIONS,
        LowVolDetail.MAX_GAP_EXCEEDED,
    )
    assert [d.value for d in result.details] == sorted(d.value for d in result.details)


# --------------------------------------------------------------------------- terminal events


def test_unresolved_terminal_event_on_the_formation_session_excludes() -> None:
    """Fixture 06 S003 shape: only the formation close is missing; the rule decides alone."""
    closes, flags = W.with_flags(W.alternating(REQUIRED_CLOSES), {252: "M"})
    observations = W.window_observations(
        closes, flags, missing_reasons={F1: MissingReason.TERMINATED}
    )
    result = run(observations, terminal_events=[TerminalEventRecord(F1)])
    assert result.status is LowVolStatus.EXCLUDED
    assert result.reason_code is MissingReason.TERMINATED
    assert result.details == (LowVolDetail.UNRESOLVED_TERMINAL_EVENT,)
    assert result.valid_observation_count == 251


def test_terminal_rule_fires_regardless_of_count_and_gaps() -> None:
    """Perfect data and an unresolved event on or before the close: excluded, vol never computed."""
    result = alt_run(terminal_events=[TerminalEventRecord(date(2023, 12, 20))])
    assert result.valid_observation_count == 252
    assert result.longest_gap_sessions == 0
    assert result.status is LowVolStatus.EXCLUDED
    assert result.details == (LowVolDetail.UNRESOLVED_TERMINAL_EVENT,)
    assert result.reason_code is MissingReason.TERMINATED
    assert result.variance_sample is None


def test_unresolved_event_before_the_window_start_still_excludes_p_l9_literal() -> None:
    result = alt_run(terminal_events=[TerminalEventRecord(date(2022, 6, 1))])
    assert result.reason_code is MissingReason.TERMINATED


def test_terminal_event_after_the_formation_close_is_invisible() -> None:
    plain = alt_run()
    for effective in (date(2024, 2, 1), date(2024, 2, 5), date(2030, 1, 1)):
        assert alt_run(terminal_events=[TerminalEventRecord(effective)]) == plain


def test_terminal_precedence_over_gap_and_count_reasons() -> None:
    """Fixture 06 S002 shape at gap 2: details sorted, reason terminated."""
    invalid = dict.fromkeys((249, 250, 251, 252), "M")
    closes, flags = W.with_flags(W.alternating(REQUIRED_CLOSES), invalid)
    reasons = dict.fromkeys(W.window_of().sessions[249:], MissingReason.TERMINATED)
    observations = W.window_observations(closes, flags, missing_reasons=reasons)
    event = [TerminalEventRecord(W.window_of().sessions[249])]
    at_two = run(observations, gap=2, terminal_events=event)
    assert at_two.details == (
        LowVolDetail.MAX_GAP_EXCEEDED,
        LowVolDetail.UNRESOLVED_TERMINAL_EVENT,
    )
    assert at_two.reason_code is MissingReason.TERMINATED
    at_five = run(observations, gap=5, terminal_events=event)  # the rule alone decides at 5
    assert at_five.details == (LowVolDetail.UNRESOLVED_TERMINAL_EVENT,)
    assert at_five.valid_observation_count == 248
    assert at_five.longest_gap_sessions == 4
    without = run(observations, gap=5)  # no event given: the count and gap pass, so eligible
    assert without.status is LowVolStatus.ELIGIBLE


def test_terminal_rule_has_precedence_over_an_earlier_other_reason() -> None:
    closes, flags = W.with_flags(W.alternating(REQUIRED_CLOSES), {10: "S"})
    result = run(
        W.window_observations(closes, flags), terminal_events=[TerminalEventRecord(F1)], gap=1
    )
    assert result.reason_code is MissingReason.TERMINATED  # not no_trade of the earlier slot


def test_resolved_terminal_event_on_or_before_the_close_is_an_explicit_error_u_l2() -> None:
    event = TerminalEventRecord(date(2024, 1, 26), Fraction(108))
    with pytest.raises(ValueError, match="UNSPECIFIED_RESOLVED_TERMINAL_EVENT"):
        alt_run(terminal_events=[event])


def test_resolved_event_with_an_unresolved_one_is_excluded_without_error() -> None:
    resolved = TerminalEventRecord(date(2024, 1, 26), Fraction(108))
    unresolved = TerminalEventRecord(date(2024, 1, 30))
    result = alt_run(terminal_events=[resolved, unresolved])
    assert result.reason_code is MissingReason.TERMINATED


def test_resolved_event_after_the_close_is_invisible() -> None:
    event = TerminalEventRecord(date(2024, 2, 5), Fraction(108))
    assert alt_run(terminal_events=[event]) == alt_run()


def test_terminal_event_record_properties() -> None:
    assert not TerminalEventRecord(date(2024, 1, 1)).resolved
    assert TerminalEventRecord(date(2024, 1, 1), Fraction(0)).resolved  # zero proceeds documented


# --------------------------------------------------------------------------- lookups


def test_only_the_253_window_sessions_are_ever_looked_up() -> None:
    data = W.window_observations(W.alternating(REQUIRED_CLOSES))
    guarded = W.GuardedObservations(data, F1)
    run(guarded)
    assert sorted(guarded.lookups) == sorted(W.window_of().sessions)
    assert len(guarded.lookups) == REQUIRED_CLOSES  # each session looked up once (no re-reads)


def test_a_session_before_the_anchor_is_never_read() -> None:
    far = W.SESSIONS[0]
    data = W.build_observations(W.SESSIONS, W.alternating(len(W.SESSIONS)))
    guarded = W.GuardedObservations(data, F1)
    run(guarded)
    assert far not in guarded.lookups
    assert min(guarded.lookups) == W.window_of().anchor_session
