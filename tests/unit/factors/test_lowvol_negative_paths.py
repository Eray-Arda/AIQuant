"""WP10 negative paths: one test per rejection (``specs/wp10_design.md`` section 6).

Every rejection raises before any partial output, with a stable code; none turns into a fallback
value (missing is never zero, the sample is never filled, no default for ``max_gap_sessions``).
"""

from __future__ import annotations

import importlib.util
import math
import sys
from datetime import date, datetime
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from aiquant.calendar.nyse import CalendarBoundsError
from aiquant.engine.errors import DoubleCountedDividendError
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.lowvol import (
    REQUIRED_CLOSES,
    CloseObservation,
    GapRun,
    LowVolDetail,
    LowVolResult,
    LowVolStatus,
    TerminalEventRecord,
    compute_lowvol,
    exact_close_observation,
    form_lowvol_portfolio,
)
from aiquant.factors.portfolios import NO_WP8_SCREENS_SYNTHETIC_ONLY
from aiquant.factors.tr_index import PriceBasis, VendorVerification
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
D1 = date(2024, 1, 2)  # an ordinary NYSE session for the observation constructors


def clean() -> dict[date, CloseObservation]:
    return W.window_observations(W.alternating(REQUIRED_CLOSES))


def code_of(excinfo: pytest.ExceptionInfo[FactorError]) -> FactorErrorCode:
    return excinfo.value.code


# --------------------------------------------------------------------------- max_gap_sessions


def test_max_gap_none_is_rejected_with_its_own_code() -> None:
    """P-L8 / fixture 02 ``parameter_absent_rejection``: no default, no fallback, no signals."""
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol("X", clean(), F1, max_gap_sessions=None, price_basis=W.BASIS)
    assert code_of(excinfo) is FactorErrorCode.MAX_GAP_SESSIONS_NOT_SPECIFIED
    assert excinfo.value.code.value == "MAX_GAP_SESSIONS_NOT_SPECIFIED"


def test_max_gap_keyword_cannot_be_omitted() -> None:
    with pytest.raises(TypeError, match="max_gap_sessions"):
        compute_lowvol("X", clean(), F1, price_basis=W.BASIS)  # type: ignore[call-arg]
    with pytest.raises(TypeError, match="max_gap_sessions"):
        form_lowvol_portfolio(  # type: ignore[call-arg]
            {}, [], W.FM, price_basis=W.BASIS, pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY
        )


@pytest.mark.parametrize("bad", [-1, True, False, 2.0, "5", 5.5])
def test_max_gap_must_be_a_non_negative_int(bad: Any) -> None:
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol("X", clean(), F1, max_gap_sessions=bad, price_basis=W.BASIS)
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


def test_max_gap_none_is_rejected_by_the_portfolio_even_for_an_empty_universe() -> None:
    with pytest.raises(FactorError) as excinfo:
        form_lowvol_portfolio(
            {},
            [],
            W.FM,
            max_gap_sessions=None,
            price_basis=W.BASIS,
            pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
        )
    assert code_of(excinfo) is FactorErrorCode.MAX_GAP_SESSIONS_NOT_SPECIFIED


# --------------------------------------------------------------------------- price basis, dividends


def _with_dividend(basis: PriceBasis, **kwargs: Any) -> None:
    session = W.window_of().sessions[100]
    observations = W.window_observations(
        W.alternating(REQUIRED_CLOSES), dividends={session: Fraction(1)}
    )
    compute_lowvol("X", observations, F1, max_gap_sessions=5, price_basis=basis, **kwargs)


@pytest.mark.parametrize("basis", [PriceBasis.DIVIDEND_ADJUSTED, PriceBasis.VENDOR_TOTAL_RETURN])
def test_adjusted_series_plus_explicit_dividend_is_double_counted_dr5(basis: PriceBasis) -> None:
    """Fixture 01 DR5: ``dividend_adjusted`` + explicit dividend: whole run rejected [G p.8]."""
    kwargs = (
        {"vendor_verification": VendorVerification("verified: report wp4-x")}
        if basis is PriceBasis.VENDOR_TOTAL_RETURN
        else {}
    )
    with pytest.raises(DoubleCountedDividendError) as excinfo:
        _with_dividend(basis, **kwargs)
    assert excinfo.value.code == "DOUBLE_COUNTED_DIVIDEND"


def test_dividend_on_an_invalid_slot_still_triggers_the_guard() -> None:
    """An explicit dividend anywhere in the window with an adjusted series is a double count."""
    session = W.window_of().sessions[100]
    closes, flags = W.with_flags(W.alternating(REQUIRED_CLOSES), {100: "M"})
    observations = W.window_observations(closes, flags, dividends={session: Fraction(1)})
    with pytest.raises(DoubleCountedDividendError):
        compute_lowvol(
            "X",
            observations,
            F1,
            max_gap_sessions=5,
            price_basis=PriceBasis.DIVIDEND_ADJUSTED,
        )


def test_an_anchor_session_dividend_next_to_an_adjusted_series_is_rejected_too() -> None:
    """No slot uses the anchor's dividend, but the mixed basis is still evidence: conservative."""
    anchor = W.window_of().anchor_session
    observations = W.window_observations(
        W.alternating(REQUIRED_CLOSES), dividends={anchor: Fraction(1)}
    )
    with pytest.raises(DoubleCountedDividendError):
        compute_lowvol(
            "X",
            observations,
            F1,
            max_gap_sessions=5,
            price_basis=PriceBasis.DIVIDEND_ADJUSTED,
        )
    # on the split-adjusted basis the same dividend is simply unused (see test_lowvol.py)
    assert compute_lowvol(
        "X", observations, F1, max_gap_sessions=5, price_basis=PriceBasis.SPLIT_ADJUSTED
    ).eligible


def test_vendor_series_without_verification_is_refused() -> None:
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol(
            "X", clean(), F1, max_gap_sessions=5, price_basis=PriceBasis.VENDOR_TOTAL_RETURN
        )
    assert code_of(excinfo) is FactorErrorCode.UNVERIFIED_VENDOR_SERIES


def test_vendor_series_alone_equals_split_adjusted_with_the_same_total_return_dr4() -> None:
    """DR4: a verified adjusted series is used ALONE and gives the same total returns as the
    explicit-dividend series it was built from (50 -> 51 plus dividend 1 is 50 -> 52, 1/25)."""
    sessions = W.window_of().sessions
    base = W.alternating(REQUIRED_CLOSES, 50, 51)
    dividends = {sessions[101]: Fraction(1), sessions[151]: Fraction(1, 2)}
    explicit = compute_lowvol(
        "X",
        W.window_observations(base, dividends=dividends),
        F1,
        max_gap_sessions=5,
        price_basis=PriceBasis.SPLIT_ADJUSTED,
    )
    # the total-return index: TR_i = TR_(i-1) (P_i + D_i) / P_(i-1), started at the first close
    level = Fraction(base[0])
    adjusted = [level]
    for index in range(1, REQUIRED_CLOSES):
        level = (
            level * (Fraction(base[index]) + dividends.get(sessions[index], 0)) / base[index - 1]
        )
        adjusted.append(level)
    alone = compute_lowvol(
        "X",
        W.window_observations(adjusted),
        F1,
        max_gap_sessions=5,
        price_basis=PriceBasis.VENDOR_TOTAL_RETURN,
        vendor_verification=VendorVerification("verified: report wp4-x"),
    )
    assert alone.variance_sample == explicit.variance_sample
    price_only = compute_lowvol(
        "X",
        W.window_observations(base),
        F1,
        max_gap_sessions=5,
        price_basis=PriceBasis.SPLIT_ADJUSTED,
    )
    assert price_only.variance_sample != explicit.variance_sample  # the dividends matter


@pytest.mark.parametrize("basis", [PriceBasis.RAW, PriceBasis.DIVIDEND_ADJUSTED])
def test_unsupported_basis_without_dividend_is_refused(basis: PriceBasis) -> None:
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol("X", clean(), F1, max_gap_sessions=5, price_basis=basis)
    assert code_of(excinfo) is FactorErrorCode.UNSUPPORTED_PRICE_BASIS


def test_raw_basis_with_a_dividend_is_refused_as_unsupported() -> None:
    with pytest.raises(FactorError) as excinfo:
        _with_dividend(PriceBasis.RAW)
    assert code_of(excinfo) is FactorErrorCode.UNSUPPORTED_PRICE_BASIS


def test_a_free_string_basis_is_never_accepted() -> None:
    for text in ("split_adjusted", "raw", "anything"):
        with pytest.raises(FactorError) as excinfo:
            compute_lowvol(
                "X",
                clean(),
                F1,
                max_gap_sessions=5,
                price_basis=text,  # type: ignore[arg-type]
            )
        assert code_of(excinfo) is FactorErrorCode.UNSUPPORTED_PRICE_BASIS
    with pytest.raises(FactorError) as excinfo:
        form_lowvol_portfolio(
            {},
            [],
            W.FM,
            max_gap_sessions=5,
            price_basis="split_adjusted",  # type: ignore[arg-type]
            pre_excluded=NO_WP8_SCREENS_SYNTHETIC_ONLY,
        )
    assert code_of(excinfo) is FactorErrorCode.UNSUPPORTED_PRICE_BASIS


# --------------------------------------------------------------------------- compute inputs


@pytest.mark.parametrize("bad", ["", None, 7])
def test_security_id_must_be_a_non_empty_string(bad: Any) -> None:
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol(bad, clean(), F1, max_gap_sessions=5, price_basis=W.BASIS)
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize("bad", [date(2024, 2, 3), date(2024, 1, 15), date(2024, 3, 29)])
def test_formation_must_be_an_nyse_session(bad: date) -> None:
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol("X", {}, bad, max_gap_sessions=5, price_basis=W.BASIS)
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


def test_formation_must_be_a_date_not_a_datetime() -> None:
    with pytest.raises(TypeError):
        compute_lowvol(
            "X",
            {},
            datetime(2024, 1, 31, 16),  # type: ignore[arg-type]
            max_gap_sessions=5,
            price_basis=W.BASIS,
        )


@pytest.mark.parametrize("bad", [date(1990, 3, 1), date(2027, 1, 4)])
def test_a_window_outside_the_calendar_bounds_raises(bad: date) -> None:
    """The calendar never extrapolates: 1990-03-01 needs sessions before 1990-01-01."""
    with pytest.raises(CalendarBoundsError):
        compute_lowvol("X", {}, bad, max_gap_sessions=5, price_basis=W.BASIS)


def test_observation_stored_under_another_session_is_rejected() -> None:
    observations = clean()
    sessions = W.window_of().sessions
    observations[sessions[10]] = CloseObservation(sessions[11], Fraction(100))
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol("X", observations, F1, max_gap_sessions=5, price_basis=W.BASIS)
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


def test_a_non_observation_value_is_rejected() -> None:
    observations: dict[date, Any] = dict(clean())
    observations[W.window_of().sessions[10]] = Fraction(100)
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol("X", observations, F1, max_gap_sessions=5, price_basis=W.BASIS)
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


def test_terminal_events_must_be_records() -> None:
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol(
            "X",
            clean(),
            F1,
            max_gap_sessions=5,
            price_basis=W.BASIS,
            terminal_events=[date(2024, 1, 1)],  # type: ignore[list-item]
        )
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


def test_resolved_terminal_event_raises_its_named_code() -> None:
    with pytest.raises(FactorError) as excinfo:
        compute_lowvol(
            "X",
            clean(),
            F1,
            max_gap_sessions=5,
            price_basis=W.BASIS,
            terminal_events=[TerminalEventRecord(F1, Fraction(10))],
        )
    assert code_of(excinfo) is FactorErrorCode.UNSPECIFIED_RESOLVED_TERMINAL_EVENT


# --------------------------------------------------------------------------- CloseObservation


def test_float64_close_is_refused_d53() -> None:
    with pytest.raises(FactorError) as excinfo:
        CloseObservation(D1, 100.0)  # type: ignore[arg-type]
    assert code_of(excinfo) is FactorErrorCode.EXACT_PATH_REQUIRED
    with pytest.raises(FactorError) as excinfo:
        CloseObservation(D1, 100.0, dividend_split_adjusted=0.5)  # type: ignore[arg-type]
    assert code_of(excinfo) is FactorErrorCode.EXACT_PATH_REQUIRED
    with pytest.raises(FactorError) as excinfo:  # a mixture is refused too
        CloseObservation(D1, Fraction(100), dividend_split_adjusted=0.5)  # type: ignore[arg-type]
    assert code_of(excinfo) is FactorErrorCode.MIXED_NUMBER_TYPES


def test_int_close_is_a_type_error_never_converted_silently() -> None:
    with pytest.raises(TypeError):
        CloseObservation(D1, 100)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"close_split_adjusted": Fraction(1), "missing_reason": MissingReason.OUTAGE},
        {},  # neither a close nor a reason
        {"close_split_adjusted": None, "missing_reason": "outage"},
        {"close_split_adjusted": None, "missing_reason": MissingReason.OUTAGE, "stale": True},
        {"close_split_adjusted": Fraction(1), "stale": "yes"},
        {"close_split_adjusted": Fraction(1), "dividend_split_adjusted": Fraction(-1, 10)},
    ],
)
def test_close_observation_invariants(kwargs: dict[str, Any]) -> None:
    with pytest.raises(FactorError) as excinfo:
        CloseObservation(D1, **kwargs)
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize("bad", ["2024-01-02", None, datetime(2024, 1, 2, 9)])
def test_close_observation_session_must_be_a_date(bad: Any) -> None:
    with pytest.raises(FactorError) as excinfo:
        CloseObservation(bad, Fraction(1))
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


def test_valid_observations_are_accepted() -> None:
    assert CloseObservation(D1, Fraction(10)).close_split_adjusted == 10
    assert CloseObservation(D1, None, missing_reason=MissingReason.PRE_LISTING).stale is False
    assert CloseObservation(D1, Fraction(10), stale=True).stale is True
    zero_dividend = CloseObservation(D1, Fraction(10), dividend_split_adjusted=Fraction(0))
    assert zero_dividend.dividend_split_adjusted == 0  # a stated zero is a fact


# --------------------------------------------------------------------------- vendor floats


def test_vendor_float_is_converted_to_the_vendor_decimal_not_the_binary_value() -> None:
    observation = exact_close_observation(D1, 10.2, dividend=0.05)
    assert observation.close_split_adjusted == Fraction(51, 5)  # not Fraction(10.2)
    assert observation.dividend_split_adjusted == Fraction(1, 20)
    assert observation.stale is False


def test_vendor_stale_flag_and_missing_reason_are_kept() -> None:
    stale = exact_close_observation(D1, 10.2, stale=True)
    assert stale.stale is True
    missing = exact_close_observation(D1, None, missing_reason=MissingReason.OUTAGE)
    assert missing.close_split_adjusted is None
    assert missing.missing_reason is MissingReason.OUTAGE
    assert missing.dividend_split_adjusted is None


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_vendor_close_becomes_missing_schema_error_never_zero(bad: float) -> None:
    observation = exact_close_observation(D1, bad, stale=True, dividend=0.1)
    assert observation.close_split_adjusted is None
    assert observation.missing_reason is MissingReason.SCHEMA_ERROR
    assert observation.stale is False
    assert observation.dividend_split_adjusted is None


def test_non_finite_vendor_dividend_next_to_a_close_makes_the_close_missing() -> None:
    observation = exact_close_observation(D1, 10.0, dividend=math.nan)
    assert observation.missing_reason is MissingReason.SCHEMA_ERROR
    assert observation.close_split_adjusted is None


def test_missing_vendor_close_keeps_its_first_cause_and_a_finite_dividend() -> None:
    kept = exact_close_observation(D1, None, missing_reason=MissingReason.NO_TRADE, dividend=0.25)
    assert kept.missing_reason is MissingReason.NO_TRADE
    assert kept.dividend_split_adjusted == Fraction(1, 4)
    dropped = exact_close_observation(
        D1, None, missing_reason=MissingReason.NO_TRADE, dividend=math.inf
    )
    assert dropped.missing_reason is MissingReason.NO_TRADE
    assert dropped.dividend_split_adjusted is None


def test_vendor_conversion_refuses_non_floats() -> None:
    with pytest.raises(TypeError):
        exact_close_observation(D1, 10)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- TerminalEventRecord


def test_terminal_event_record_rejections() -> None:
    with pytest.raises(FactorError) as excinfo:
        TerminalEventRecord("2024-01-01")  # type: ignore[arg-type]
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR
    with pytest.raises(FactorError) as excinfo:
        TerminalEventRecord(D1, Fraction(-1))
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR
    with pytest.raises(FactorError) as excinfo:
        TerminalEventRecord(D1, 1.5)  # type: ignore[arg-type]
    assert code_of(excinfo) is FactorErrorCode.EXACT_PATH_REQUIRED


# --------------------------------------------------------------------------- LowVolResult


def eligible_fields(**changes: Any) -> dict[str, Any]:
    """Valid fields of an eligible result (n = 252, one genuine variance), then ``changes``."""
    variance = Fraction(3, 100)
    base: dict[str, Any] = {
        "security_id": "X",
        "formation_session": F1,
        "anchor_session": date(2023, 1, 30),
        "first_return_session": date(2023, 1, 31),
        "max_gap_sessions": 5,
        "status": LowVolStatus.ELIGIBLE,
        "reason_code": None,
        "details": (),
        "valid_observation_count": 252,
        "invalid_return_count": 0,
        "gap_runs": (),
        "longest_gap_sessions": 0,
        "mean_return": Fraction(0),
        "sum_squared_deviations": variance * 251,
        "variance_sample": variance,
    }
    base.update(changes)
    return base


def excluded_fields(**changes: Any) -> dict[str, Any]:
    run = GapRun(date(2023, 6, 1), date(2023, 6, 8), 6)
    base = eligible_fields(
        status=LowVolStatus.EXCLUDED,
        reason_code=MissingReason.OUTAGE,
        details=(LowVolDetail.MAX_GAP_EXCEEDED,),
        valid_observation_count=246,
        invalid_return_count=6,
        gap_runs=(run,),
        longest_gap_sessions=6,
        mean_return=None,
        sum_squared_deviations=None,
        variance_sample=None,
    )
    base.update(changes)
    return base


def test_consistent_results_are_accepted() -> None:
    assert LowVolResult(**eligible_fields()).eligible
    assert not LowVolResult(**excluded_fields()).eligible


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "eligible"},
        {"valid_observation_count": 251},  # 251 + 0 != 252
        {"invalid_return_count": 1, "valid_observation_count": 251},  # runs do not cover
        {"longest_gap_sessions": 3},  # disagrees with the (empty) runs
        {"reason_code": MissingReason.OUTAGE},
        {"details": (LowVolDetail.MAX_GAP_EXCEEDED,)},
        {"variance_sample": None},
        {"mean_return": None},
        {"sum_squared_deviations": None},
        {"variance_sample": Fraction(-1, 10), "sum_squared_deviations": Fraction(-251, 10)},
        {"variance_sample": Fraction(1, 7)},  # not ssd/(n-1)
    ],
)
def test_inconsistent_eligible_result_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(FactorError) as excinfo:
        LowVolResult(**eligible_fields(**changes))
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


def test_eligible_result_below_the_minimum_or_over_the_gap_is_rejected() -> None:
    run = GapRun(date(2023, 6, 1), date(2023, 6, 6), 6)
    over_gap = eligible_fields(
        gap_runs=(run,), longest_gap_sessions=6, invalid_return_count=6, valid_observation_count=246
    )
    over_gap["sum_squared_deviations"] = over_gap["variance_sample"] * 245
    with pytest.raises(FactorError) as excinfo:
        LowVolResult(**over_gap)
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR
    short_run = GapRun(date(2023, 6, 1), date(2023, 6, 13), 13)
    short = eligible_fields(
        max_gap_sessions=20,
        gap_runs=(short_run,),
        longest_gap_sessions=13,
        invalid_return_count=13,
        valid_observation_count=239,
    )
    short["sum_squared_deviations"] = short["variance_sample"] * 238
    with pytest.raises(FactorError) as excinfo:
        LowVolResult(**short)
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize(
    "changes",
    [
        {"reason_code": None},
        {"reason_code": "outage"},
        {"details": ()},
        {"details": (LowVolDetail.UNRESOLVED_TERMINAL_EVENT, LowVolDetail.MAX_GAP_EXCEEDED)},
        {"details": (LowVolDetail.MAX_GAP_EXCEEDED, LowVolDetail.MAX_GAP_EXCEEDED)},
        {"variance_sample": Fraction(1, 10)},  # an excluded result has no statistics
        {"mean_return": Fraction(0)},
        {"sum_squared_deviations": Fraction(1)},
    ],
)
def test_inconsistent_excluded_result_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(FactorError) as excinfo:
        LowVolResult(**excluded_fields(**changes))
    assert code_of(excinfo) is FactorErrorCode.SCHEMA_ERROR


def test_float_statistics_in_a_result_are_refused_d53() -> None:
    with pytest.raises(FactorError) as excinfo:
        LowVolResult(
            **eligible_fields(mean_return=0.0, variance_sample=0.03, sum_squared_deviations=7.53)
        )
    assert code_of(excinfo) is FactorErrorCode.EXACT_PATH_REQUIRED
    with pytest.raises(FactorError) as excinfo:  # a mixture is refused too
        LowVolResult(**eligible_fields(variance_sample=0.03))
    assert code_of(excinfo) is FactorErrorCode.MIXED_NUMBER_TYPES
