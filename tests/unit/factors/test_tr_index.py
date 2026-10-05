"""WP9 month-end TR index from split-adjusted closes plus dividends (M02, P1, P2, [G p.8])."""

from __future__ import annotations

import math
from datetime import date
from fractions import Fraction
from typing import Any

import pytest

from aiquant.engine.errors import DoubleCountedDividendError
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.months import month_end_session, month_ordinal
from aiquant.factors.tr_index import (
    MissingMonth,
    MonthEndObservation,
    PriceBasis,
    VendorVerification,
    build_month_end_tr_index,
)
from aiquant.storage.reasons import MissingReason

BASE = month_ordinal(2023, 1)


def obs(
    i: int,
    close: Any = None,
    *,
    reason: MissingReason | None = None,
    dividends: tuple[Any, ...] = (),
) -> MonthEndObservation[Any]:
    """Observation of month ``BASE + i`` at its month-end session."""
    month = BASE + i
    if close is None and reason is None:
        raise AssertionError("test helper needs a close or a reason")
    return MonthEndObservation(month, month_end_session(month), close, reason, dividends)


def build(observations: list[Any], **kwargs: Any) -> dict[int, Any]:
    kwargs.setdefault("price_basis", PriceBasis.SPLIT_ADJUSTED)
    kwargs.setdefault("base_level", Fraction(100))
    return build_month_end_tr_index("T", observations, **kwargs)


def F(x: int, y: int = 1) -> Fraction:  # noqa: N802 - short test helper
    return Fraction(x, y)


def test_price_only_chain() -> None:
    index = build([obs(0, F(100)), obs(1, F(110)), obs(2, F(121))])
    assert index == {BASE: F(100), BASE + 1: F(110), BASE + 2: F(121)}


def test_dividend_is_added_in_the_month_it_is_paid() -> None:
    """P1: (P_end + D)/P_start - 1 = (51 + 1)/50 - 1 = 1/25 (fixture 01 month 9)."""
    index = build([obs(0, F(50)), obs(1, F(51), dividends=(F(1),))])
    assert index[BASE + 1] / index[BASE] - 1 == F(1, 25)


def test_several_dividends_in_a_month_are_summed_not_reinvested() -> None:
    index = build([obs(0, F(50)), obs(1, F(51), dividends=(F(1), F(1, 2)))])
    assert index[BASE + 1] / index[BASE] - 1 == (F(51) + F(3, 2)) / 50 - 1


def test_split_is_neutral_on_a_common_adjusted_basis() -> None:
    """Adjusted closes carry the split: 50 -> 55 is +10 percent whatever the raw quote did."""
    index = build([obs(0, F(50)), obs(1, F(55))])
    assert index[BASE + 1] / index[BASE] - 1 == F(1, 10)


def test_unadjusted_series_across_a_split_gives_the_trap_return() -> None:
    """A raw close that halves at a 2-for-1 split reads -45 percent: the input must be adjusted."""
    index = build([obs(0, F(100)), obs(1, F(55))])
    assert index[BASE + 1] / index[BASE] - 1 == F(-9, 20)


VERIFIED = VendorVerification("WP4-report-vendor-tr-methodology-check")


@pytest.mark.parametrize("basis", [PriceBasis.DIVIDEND_ADJUSTED, PriceBasis.VENDOR_TOTAL_RETURN])
def test_dividend_with_non_split_adjusted_series_is_rejected(basis: PriceBasis) -> None:
    """A series that already contains the dividend must not get it again ([G p.8], WP3 guard)."""
    with pytest.raises(DoubleCountedDividendError) as caught:
        build(
            [obs(0, F(50)), obs(1, F(51), dividends=(F(1),))],
            price_basis=basis,
            vendor_verification=VERIFIED,
        )
    assert caught.value.code == "DOUBLE_COUNTED_DIVIDEND"
    assert "dividend" in str(caught.value)
    assert "T" in str(caught.value)


def test_raw_series_with_a_dividend_is_unsupported_not_double_counted() -> None:
    """B13: a raw series is not split-neutral across a split, so it is not a builder input."""
    with pytest.raises(FactorError) as caught:
        build([obs(0, F(50)), obs(1, F(51), dividends=(F(1),))], price_basis=PriceBasis.RAW)
    assert caught.value.code is FactorErrorCode.UNSUPPORTED_PRICE_BASIS


def test_dividend_on_a_missing_close_month_still_triggers_the_guard() -> None:
    with pytest.raises(DoubleCountedDividendError):
        build(
            [obs(0, F(50)), obs(1, reason=MissingReason.NO_TRADE, dividends=(F(1),))],
            price_basis=PriceBasis.DIVIDEND_ADJUSTED,
        )


def test_verified_vendor_total_return_series_is_used_alone() -> None:
    index = build(
        [obs(0, F(100)), obs(1, F(104))],
        price_basis=PriceBasis.VENDOR_TOTAL_RETURN,
        vendor_verification=VERIFIED,
    )
    assert index[BASE + 1] / index[BASE] - 1 == F(1, 25)


def test_unverified_vendor_series_is_refused() -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, F(100)), obs(1, F(104))], price_basis=PriceBasis.VENDOR_TOTAL_RETURN)
    assert caught.value.code is FactorErrorCode.UNVERIFIED_VENDOR_SERIES


@pytest.mark.parametrize("basis", [PriceBasis.RAW, PriceBasis.DIVIDEND_ADJUSTED])
def test_other_bases_are_unsupported_without_dividends(basis: PriceBasis) -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, F(100)), obs(1, F(104))], price_basis=basis)
    assert caught.value.code is FactorErrorCode.UNSUPPORTED_PRICE_BASIS


@pytest.mark.parametrize(
    "basis", ["split_adjusted", "vendor_total_return", "raw", "dividend_adjusted", "mystery", None]
)
def test_a_free_string_is_never_a_price_basis(basis: Any) -> None:
    """Review MINOR 2: the basis is typed; even a string that spells a member is refused."""
    with pytest.raises(FactorError) as caught:
        build([obs(0, F(100)), obs(1, F(104))], price_basis=basis)
    assert caught.value.code is FactorErrorCode.UNSUPPORTED_PRICE_BASIS


def test_price_basis_members_keep_the_accepted_spellings() -> None:
    assert [m.value for m in PriceBasis] == [
        "split_adjusted",
        "vendor_total_return",
        "raw",
        "dividend_adjusted",
    ]


@pytest.mark.parametrize("evidence", ["", "   ", None, 7])
def test_vendor_verification_needs_a_non_blank_evidence_reference(evidence: Any) -> None:
    with pytest.raises(FactorError) as caught:
        VendorVerification(evidence)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


@pytest.mark.parametrize("flag", [True, False, "verified", 1])
def test_a_bare_flag_is_not_vendor_verification_evidence(flag: Any) -> None:
    with pytest.raises(FactorError) as caught:
        build(
            [obs(0, F(100)), obs(1, F(104))],
            price_basis=PriceBasis.VENDOR_TOTAL_RETURN,
            vendor_verification=flag,
        )
    assert caught.value.code is FactorErrorCode.UNVERIFIED_VENDOR_SERIES


def test_missing_month_is_kept_with_its_reason_and_the_chain_restarts() -> None:
    """B4: no bridging across the gap; levels are comparable only within a contiguous run."""
    index = build(
        [
            obs(0, F(100)),
            obs(1, F(110)),
            obs(2, reason=MissingReason.OUTAGE),
            obs(3, F(121)),
            obs(4, F(133, 1)),
        ]
    )
    assert index[BASE + 2] == MissingMonth(MissingReason.OUTAGE)
    assert index[BASE + 3] == F(100)  # restarted at base_level
    assert index[BASE + 4] == F(100) * F(133) / F(121)


def test_dividend_of_a_month_without_a_close_is_not_used() -> None:
    index = build(
        [obs(0, F(100)), obs(1, reason=MissingReason.NO_TRADE, dividends=(F(5),)), obs(2, F(105))]
    )
    assert index[BASE + 2] == F(100)  # restarted, the dividend did not leak into any return


def test_non_positive_close_becomes_missing_with_schema_error() -> None:
    for bad in (F(0), F(-1)):
        index = build([obs(0, F(100)), obs(1, bad), obs(2, F(100))])
        assert index[BASE + 1] == MissingMonth(MissingReason.SCHEMA_ERROR)
        assert index[BASE + 2] == F(100)  # chain restarted


def test_non_finite_float_close_becomes_missing_with_schema_error() -> None:
    for bad in (math.nan, math.inf, -math.inf, 0.0, -2.0):
        index = build([obs(0, 100.0), obs(1, bad)], base_level=100.0)
        assert index[BASE + 1] == MissingMonth(MissingReason.SCHEMA_ERROR)


@pytest.mark.parametrize("bad", [F(-1), F(-1, 3)])
def test_negative_dividend_makes_the_month_missing_with_schema_error(bad: Fraction) -> None:
    index = build([obs(0, F(100)), obs(1, F(101), dividends=(bad,))])
    assert index[BASE + 1] == MissingMonth(MissingReason.SCHEMA_ERROR)


def test_non_finite_float_dividend_makes_the_month_missing() -> None:
    index = build([obs(0, 100.0), obs(1, 101.0, dividends=(math.nan,))], base_level=100.0)
    assert index[BASE + 1] == MissingMonth(MissingReason.SCHEMA_ERROR)


def test_float_path_agrees_with_the_exact_path() -> None:
    closes = [100, 104, 99, 120, 118]
    divs = {2: (1,), 4: (2,)}
    exact = build(
        [obs(i, F(c), dividends=tuple(F(d) for d in divs.get(i, ()))) for i, c in enumerate(closes)]
    )
    approx = build(
        [
            obs(i, float(c), dividends=tuple(float(d) for d in divs.get(i, ())))
            for i, c in enumerate(closes)
        ],
        base_level=100.0,
    )
    for month, level in exact.items():
        assert abs(approx[month] - float(level)) <= 1e-10


def test_mixed_number_types_rejected() -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, F(100)), obs(1, 104.0)])
    assert caught.value.code is FactorErrorCode.MIXED_NUMBER_TYPES
    with pytest.raises(FactorError) as caught2:
        build([obs(0, F(100)), obs(1, F(104))], base_level=100.0)
    assert caught2.value.code is FactorErrorCode.MIXED_NUMBER_TYPES


def test_integer_levels_are_not_silently_converted() -> None:
    with pytest.raises(TypeError):
        build([obs(0, 100), obs(1, 104)])  # int, neither Fraction nor float


@pytest.mark.parametrize("base", [F(0), F(-1), math.nan])
def test_bad_base_level_rejected(base: Any) -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, F(100) if not isinstance(base, float) else 100.0)], base_level=base)
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR


def test_months_must_be_consecutive() -> None:
    with pytest.raises(FactorError) as caught:
        build([obs(0, F(100)), obs(2, F(104))])
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR
    assert "missing observation" in str(caught.value)
    with pytest.raises(FactorError):
        build([obs(1, F(100)), obs(0, F(104))])  # not increasing
    with pytest.raises(FactorError):
        build([obs(0, F(100)), obs(0, F(104))])  # duplicate


def test_empty_observations_give_an_empty_index() -> None:
    assert build([]) == {}


def test_a_single_observation_is_the_base_level() -> None:
    assert build([obs(0, F(7))]) == {BASE: F(100)}


def test_observation_needs_exactly_one_of_close_and_reason() -> None:
    month = BASE
    session = month_end_session(month)
    with pytest.raises(FactorError) as neither:
        MonthEndObservation(month, session, None, None)
    assert neither.value.code is FactorErrorCode.SCHEMA_ERROR
    with pytest.raises(FactorError) as both:
        MonthEndObservation(month, session, F(1), MissingReason.NO_TRADE)
    assert both.value.code is FactorErrorCode.SCHEMA_ERROR


def test_observation_reason_must_be_a_missing_reason_code() -> None:
    with pytest.raises(FactorError):
        MonthEndObservation(BASE, month_end_session(BASE), None, "no_trade")  # type: ignore[arg-type]
    with pytest.raises(FactorError):
        MissingMonth("no_trade")  # type: ignore[arg-type]


def test_observation_month_must_be_an_int_ordinal() -> None:
    with pytest.raises(FactorError):
        MonthEndObservation(True, date(2023, 1, 31), F(1), None)  # type: ignore[arg-type]
    with pytest.raises(FactorError):
        MonthEndObservation("2023-01", date(2023, 1, 31), F(1), None)  # type: ignore[arg-type]


@pytest.mark.parametrize("session", [date(2023, 1, 30), date(2023, 1, 29), date(2023, 2, 28)])
def test_close_must_be_at_the_month_end_session_no_carry_forward(session: date) -> None:
    """P2: an older close is never carried into the index."""
    with pytest.raises(FactorError) as caught:
        MonthEndObservation(BASE, session, F(1), None)
    assert caught.value.code is FactorErrorCode.NOT_MONTH_END_SESSION


def test_good_friday_month_end_is_thursday() -> None:
    month = month_ordinal(2024, 3)
    MonthEndObservation(month, date(2024, 3, 28), F(1), None)
    with pytest.raises(FactorError):
        MonthEndObservation(month, date(2024, 3, 29), F(1), None)  # market closed


def test_corrupted_observation_is_refused_loudly() -> None:
    """The invariant (exactly one of close and reason) is re-checked where it is used."""
    corrupted = obs(0, reason=MissingReason.NO_TRADE)
    object.__setattr__(corrupted, "missing_reason", None)  # bypass the frozen dataclass on purpose
    with pytest.raises(FactorError) as caught:
        build([corrupted])
    assert caught.value.code is FactorErrorCode.SCHEMA_ERROR
