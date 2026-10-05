"""WP9 rejection paths of ``aiquant.factors`` not covered elsewhere (tester gap closure).

Every error carries a stable ``FactorErrorCode`` (``specs/wp9_design.md`` section 6); a failure is
never turned into a fallback value, so each test asserts the exact code and that nothing is
returned. Covered here: the price-basis rejections (raw, unverified vendor total return, dividends
together with a vendor total return), invalid months and months of the wrong type, duplicate and
descending observation months, duplicate or invalid security ids, non-finite values on every
entry point, mixed number types at pipeline level, and the code enumeration itself.
"""

from __future__ import annotations

import math
from datetime import date
from fractions import Fraction
from typing import Any

import pytest

from aiquant.engine.errors import DoubleCountedDividendError
from aiquant.factors.errors import FactorError, FactorErrorCode, SignalIdentityError
from aiquant.factors.momentum import (
    MissingMonth,
    MonthEndObservation,
    PriceBasis,
    VendorVerification,
    build_month_end_tr_index,
    compute_signal,
    compute_universe_signals,
    form_momentum_portfolio,
    signal_window,
)
from aiquant.factors.months import (
    formation_session,
    month_end_session,
    month_label,
    month_ordinal,
    year_month,
)
from aiquant.factors.portfolios import (
    NO_WP8_SCREENS_SYNTHETIC_ONLY,
    PortfolioLabel,
    form_rebalance,
    freeze_targets,
    holding_period_returns,
    rank_signals,
)
from aiquant.storage.reasons import MissingReason

BASE = month_ordinal(2023, 1)
F = month_ordinal(2024, 1)


def fr(x: int, y: int = 1) -> Fraction:
    return Fraction(x, y)


def obs(i: int, close: Any = None, **kwargs: Any) -> MonthEndObservation[Any]:
    month = BASE + i
    return MonthEndObservation(
        month, month_end_session(month), close, kwargs.pop("reason", None), **kwargs
    )


def build(observations: list[Any], **kwargs: Any) -> dict[int, Any]:
    kwargs.setdefault("price_basis", PriceBasis.SPLIT_ADJUSTED)
    kwargs.setdefault("base_level", fr(100))
    return build_month_end_tr_index("T", observations, **kwargs)


def flat_history() -> dict[int, Any]:
    return {m: fr(100) for m in signal_window(F).tr_months}


# ------------------------------------------------------------------------------------ price basis


@pytest.mark.parametrize("basis", [PriceBasis.RAW, PriceBasis.DIVIDEND_ADJUSTED])
def test_every_basis_but_the_two_supported_ones_is_unsupported(basis: PriceBasis) -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, fr(100)), obs(1, fr(101))], price_basis=basis)
    assert caught.value.code is FactorErrorCode.UNSUPPORTED_PRICE_BASIS
    assert type(caught.value) is FactorError


@pytest.mark.parametrize(
    "basis", ["raw", "RAW", "Split_Adjusted", "", "adjusted", "total_return", "split_adjusted"]
)
def test_a_free_string_basis_is_unsupported_even_if_it_spells_a_member(basis: str) -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, fr(100)), obs(1, fr(101))], price_basis=basis)
    assert caught.value.code is FactorErrorCode.UNSUPPORTED_PRICE_BASIS
    assert type(caught.value) is FactorError


def test_raw_basis_is_rejected_even_when_a_verification_is_passed() -> None:
    with pytest.raises(FactorError) as caught:
        build(
            [obs(0, fr(100)), obs(1, fr(101))],
            price_basis=PriceBasis.RAW,
            vendor_verification=VendorVerification("report-1"),
        )
    assert caught.value.code is FactorErrorCode.UNSUPPORTED_PRICE_BASIS


@pytest.mark.parametrize("verification", [None, VendorVerification("report-1")])
def test_vendor_total_return_with_an_explicit_dividend_is_double_counting(
    verification: VendorVerification | None,
) -> None:
    """Verified or not, a total-return series plus a dividend adds the dividend twice ([G p.8])."""
    with pytest.raises(DoubleCountedDividendError) as caught:
        build(
            [obs(0, fr(100)), obs(1, fr(104), dividends_split_adjusted=(fr(1),))],
            price_basis=PriceBasis.VENDOR_TOTAL_RETURN,
            vendor_verification=verification,
        )
    assert caught.value.code == "DOUBLE_COUNTED_DIVIDEND"


def test_unverified_vendor_series_raises_and_returns_nothing() -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, fr(100)), obs(1, fr(104))], price_basis=PriceBasis.VENDOR_TOTAL_RETURN)
    assert caught.value.code is FactorErrorCode.UNVERIFIED_VENDOR_SERIES


@pytest.mark.parametrize("flag", [None, 0, "", 0.0, True, "report-1"])
def test_vendor_series_needs_a_vendor_verification_object_not_a_flag(flag: Any) -> None:
    """A bare bool or string is not evidence (review MINOR 2)."""
    with pytest.raises(FactorError) as caught:
        build(
            [obs(0, fr(100)), obs(1, fr(104))],
            price_basis=PriceBasis.VENDOR_TOTAL_RETURN,
            vendor_verification=flag,
        )
    assert caught.value.code is FactorErrorCode.UNVERIFIED_VENDOR_SERIES


@pytest.mark.parametrize("evidence", ["", " \t\n", None])
def test_vendor_verification_with_a_blank_reference_is_a_schema_error(evidence: Any) -> None:
    with pytest.raises(FactorError) as caught:
        VendorVerification(evidence)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


# ------------------------------------------------------------------------------- months and order


@pytest.mark.parametrize("month", [0, 13, -5, 100])
def test_month_ordinal_rejects_invalid_calendar_months(month: int) -> None:
    with pytest.raises(ValueError, match=r"month must be in 1\.\.12"):
        month_ordinal(2024, month)


@pytest.mark.parametrize("bad", [None, 1.5, "2024-01", True, False, (2024, 1)])
def test_month_helpers_reject_non_int_ordinals(bad: Any) -> None:
    for function in (year_month, month_label, month_end_session):
        with pytest.raises(TypeError):
            function(bad)
    with pytest.raises(FactorError) as caught:
        formation_session(bad)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize("bad", [None, 1.5, "2024-01", True])
def test_pipeline_entry_points_reject_a_non_int_formation_month(bad: Any) -> None:
    for call in (
        lambda: compute_signal("X", flat_history(), bad),
        lambda: compute_universe_signals({}, ["A"], bad),
        lambda: form_momentum_portfolio({}, [], bad, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY),
        lambda: form_momentum_portfolio({}, ["A"], bad, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY),
    ):
        with pytest.raises(FactorError) as caught:
            call()
        assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize("bad", [None, 1.5, "2024-01", True])
def test_compute_universe_signals_rejects_a_bad_month_even_for_an_empty_universe(bad: Any) -> None:
    with pytest.raises(FactorError) as caught:
        compute_universe_signals({}, [], bad)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_freeze_targets_rejects_a_non_int_formation_month() -> None:
    outcome = form_rebalance(
        {f"S{i:03d}": fr(i) for i in range(100)},
        universe_count=100,
        pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
    )
    for bad in ("2024-01", 1.0, None, True):
        with pytest.raises(FactorError) as caught:
            freeze_targets(
                outcome, formation_month=bad, label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO
            )  # type: ignore[arg-type]
        assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_duplicate_or_descending_observation_months_are_refused() -> None:
    for observations in (
        [obs(0, fr(100)), obs(0, fr(101))],  # duplicate month
        [obs(1, fr(100)), obs(0, fr(101))],  # descending
        [obs(0, fr(100)), obs(2, fr(101))],  # gap without an explicit missing observation
    ):
        with pytest.raises(FactorError) as caught:
            build(observations)
        assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_a_session_that_is_not_the_month_end_is_refused_with_its_own_code() -> None:
    month = BASE + 3
    wrong = date(month_end_session(month).year, month_end_session(month).month, 1)
    with pytest.raises(FactorError) as caught:
        MonthEndObservation(month, wrong, fr(100), None)
    assert caught.value.code is FactorErrorCode.NOT_MONTH_END_SESSION


# --------------------------------------------------------------------------------- duplicate ids


@pytest.mark.parametrize("ids", [["A", "A"], ["S1", "S2", "S1"], ["", "A"], [None, "A"], [7, "A"]])
def test_universe_ids_must_be_unique_non_empty_strings_in_every_entry_point(ids: list[Any]) -> None:
    for call in (
        lambda: compute_universe_signals({}, ids, F),
        lambda: form_momentum_portfolio({}, ids, F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY),
    ):
        with pytest.raises(FactorError) as caught:
            call()
        assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_ids_differing_only_in_case_are_distinct_not_duplicates() -> None:
    results = compute_universe_signals({}, ["a", "A"], F)
    assert [r.security_id for r in results] == ["A", "a"]  # code-point order: upper before lower


def test_duplicate_ids_in_a_universe_given_as_a_generator_are_still_caught() -> None:
    with pytest.raises(FactorError):
        form_momentum_portfolio(
            {}, (name for name in ["A", "B", "A"]), F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
        )


# ---------------------------------------------------------------------------------- non-finite


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_base_level_is_rejected(bad: float) -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, 100.0), obs(1, 101.0)], base_level=bad)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, 0.0, -1.0])
def test_non_finite_or_non_positive_close_is_missing_never_a_level(bad: float) -> None:
    index = build([obs(0, 100.0), obs(1, bad), obs(2, 102.0)], base_level=100.0)
    assert index[BASE + 1] == MissingMonth(MissingReason.SCHEMA_ERROR)
    assert index[BASE + 2] == 100.0  # the chain restarts at the base after a gap (B4), no bridging
    assert not any(isinstance(v, float) and not math.isfinite(v) for v in index.values())


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, -1.0])
def test_a_bad_dividend_makes_the_month_missing_never_a_level(bad: float) -> None:
    index = build([obs(0, 100.0), obs(1, 101.0, dividends_split_adjusted=(bad,))], base_level=100.0)
    assert index[BASE + 1] == MissingMonth(MissingReason.SCHEMA_ERROR)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_holding_return_is_rejected_not_averaged(bad: float) -> None:
    outcome = form_rebalance(
        {f"S{i:03d}": fr(i) for i in range(100)},
        universe_count=100,
        pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
    )
    returns: dict[str, Any] = dict.fromkeys(
        (*(outcome.winners or ()), *(outcome.losers or ())), 0.01
    )
    returns[(outcome.winners or ())[0]] = bad
    with pytest.raises(FactorError) as caught:
        holding_period_returns(outcome, returns)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_float_signals_are_refused_by_ranking_and_rebalance_non_finite_or_not(bad: float) -> None:
    """D53: a float64 signal never reaches the order, so a NaN cannot either."""
    signals = {f"S{i:03d}": float(i) for i in range(100)}
    for variant in (signals, {**signals, "S050": bad}):
        with pytest.raises(FactorError) as caught:
            rank_signals(variant, 20)  # type: ignore[arg-type]
        assert caught.value.code is FactorErrorCode.EXACT_PATH_REQUIRED
        with pytest.raises(FactorError) as caught2:
            form_rebalance(
                variant,  # type: ignore[arg-type]
                universe_count=100,
                pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
            )
        assert caught2.value.code is FactorErrorCode.EXACT_PATH_REQUIRED


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_non_finite_float_levels_are_excluded_with_schema_error_on_the_statistics_path(
    bad: float,
) -> None:
    window = signal_window(F)
    histories = {f"S{i:03d}": dict.fromkeys(window.tr_months, 100.0) for i in range(1, 121)}
    histories["S007"][window.tr_months[5]] = bad
    results = compute_universe_signals(histories, sorted(histories), F, identity_abs_tol=1e-10)
    (excluded,) = (r for r in results if not r.eligible)
    assert sum(r.eligible for r in results) == 119
    assert excluded.security_id == "S007"
    assert excluded.reason is MissingReason.SCHEMA_ERROR
    assert excluded.signal is None  # missing is never zero


# ------------------------------------------------------------------------------- number types


def test_a_float_history_is_refused_by_the_production_pipeline_among_exact_ones() -> None:
    window = signal_window(F)
    histories: dict[str, dict[int, Any]] = {
        f"S{i:03d}": {m: fr(100) for m in window.tr_months} for i in range(1, 121)
    }
    histories["S050"] = dict.fromkeys(window.tr_months, 100.0)
    with pytest.raises(FactorError) as caught:
        form_momentum_portfolio(
            histories, sorted(histories), F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
        )
    assert caught.value.code is FactorErrorCode.EXACT_PATH_REQUIRED
    assert "S050" in str(caught.value)


def test_mixed_exact_and_float_levels_in_one_history_are_rejected_everywhere() -> None:
    window = signal_window(F)
    history: dict[int, Any] = {m: fr(100) for m in window.tr_months}
    history[window.tr_months[2]] = 100.0
    with pytest.raises(FactorError) as caught:
        form_momentum_portfolio(
            {"A": history}, ["A"], F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
        )
    assert caught.value.code is FactorErrorCode.MIXED_NUMBER_TYPES
    with pytest.raises(FactorError) as caught2:
        compute_signal("A", history, F)
    assert caught2.value.code is FactorErrorCode.MIXED_NUMBER_TYPES


def test_float_pipeline_is_refused_by_production_and_needs_a_tolerance_on_the_statistics_path() -> (
    None
):
    window = signal_window(F)
    histories = {f"S{i:03d}": dict.fromkeys(window.tr_months, 100.0) for i in range(1, 121)}
    with pytest.raises(FactorError) as caught:
        form_momentum_portfolio(
            histories, sorted(histories), F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
        )
    assert caught.value.code is FactorErrorCode.EXACT_PATH_REQUIRED
    with pytest.raises(FactorError) as caught2:
        compute_universe_signals(histories, sorted(histories), F)
    assert caught2.value.code is FactorErrorCode.TOLERANCE_NOT_SPECIFIED


def test_production_pipeline_has_no_identity_tolerance_argument() -> None:
    """MINOR 1: the float identity check is not reachable from the exact production path."""
    with pytest.raises(TypeError):
        form_momentum_portfolio(  # type: ignore[call-arg]
            {}, [], F, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY, identity_abs_tol=1e-10
        )


@pytest.mark.parametrize("bad", [100, True, "100"])
def test_integer_like_dividends_and_closes_are_not_silently_converted(bad: Any) -> None:
    with pytest.raises(TypeError):
        build([obs(0, fr(100)), obs(1, fr(101), dividends_split_adjusted=(bad,))])


def test_mixed_dividend_and_close_types_are_rejected() -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, fr(100)), obs(1, fr(101), dividends_split_adjusted=(0.5,))])
    assert caught.value.code is FactorErrorCode.MIXED_NUMBER_TYPES


# -------------------------------------------------------------------------------------- codes


def test_every_error_code_is_stable_upper_case_and_the_identity_error_is_a_factor_error() -> None:
    for code in FactorErrorCode:
        assert code.value == code.name
        assert code.value == code.value.upper()
    error = SignalIdentityError("X", F, fr(1), fr(2))
    assert isinstance(error, FactorError)
    assert isinstance(error, ValueError)
    assert error.code is FactorErrorCode.SIGNAL_IDENTITY_DISAGREEMENT
    assert str(error).startswith("SIGNAL_IDENTITY_DISAGREEMENT: ")
