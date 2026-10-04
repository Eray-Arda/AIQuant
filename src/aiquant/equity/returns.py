"""Single-period equity total returns [G p.8] and the double-counted-dividend guard.

For an unadjusted (raw) price ``P`` and a cash dividend ``D``, the one-period total return with an
unchanged share count is ``(P_end + D) / P_start - 1`` [G p.8]. A split requires the matching
change in shares, so a split-adjusted return must carry the share ratio. Never add a dividend to a
series that already contains it ("Never use a dividend-adjusted return and add the same dividend
again", [G p.8]).

Functions are generic over ``Fraction`` (exact reference ledger) and ``float`` (vector engine);
they never mix the two and never convert silently.
"""

from __future__ import annotations

from fractions import Fraction
from typing import TypeVar

from aiquant.engine.errors import DoubleCountedDividendError

#: The only price basis the account simulator accepts together with explicit dividends (C02, C08).
RAW_PRICE_BASIS = "raw"

N = TypeVar("N", Fraction, float)


def total_return(
    price_start: N,
    price_end: N,
    dividend: N,
    *,
    shares_start: N | None = None,
    shares_end: N | None = None,
) -> N:
    """Return ``(price_end + dividend) / price_start - 1`` for an unchanged share count.

    ``price_start`` and ``price_end`` are raw (contemporaneous, unadjusted) prices on the same
    share basis; ``dividend`` is the cash dividend per share (0 if none).

    Args:
        price_start: Raw price at the start of the period, strictly positive.
        price_end: Raw price at the end of the period, strictly positive.
        dividend: Cash dividend per share paid over the period, not negative.
        shares_start: Optional share count at the start, for the unchanged-count guard.
        shares_end: Optional share count at the end, for the unchanged-count guard.

    Raises:
        ValueError: on a non-positive price, a negative dividend, or a changed share count
            (use :func:`split_adjusted_total_return`).
    """
    if price_start <= 0 or price_end <= 0:
        raise ValueError("prices must be strictly positive")
    if dividend < 0:
        raise ValueError("a cash dividend per share cannot be negative")
    if (shares_start is None) != (shares_end is None):
        raise ValueError("pass both shares_start and shares_end, or neither")
    if shares_start is not None and shares_end is not None and shares_start != shares_end:
        raise ValueError(
            "share count changed over the period; (P_end + D)/P_start - 1 only holds for an "
            "unchanged count, use split_adjusted_total_return [G p.8]"
        )
    return (price_end + dividend) / price_start - 1


def split_adjusted_total_return(price_start: N, price_end: N, split_ratio: N) -> N:
    """Return the price return of one pre-split share across a split, ``r P_end / P_start - 1``.

    ``split_ratio`` is the number of new shares per old share (2 means 2-for-1); ``price_end`` is
    the raw post-split price. One old share becomes ``split_ratio`` shares, so the holder's value
    is ``split_ratio x price_end``. A dividend in the same period is rejected: whether it is per
    pre- or post-split share is the unspecified case U5 of the conventions.

    Raises:
        ValueError: on a non-positive price or ratio.
    """
    if price_start <= 0 or price_end <= 0:
        raise ValueError("prices must be strictly positive")
    if split_ratio <= 0:
        raise ValueError("split_ratio must be strictly positive")
    return split_ratio * price_end / price_start - 1


def guard_against_double_counted_dividend(
    asset: str, price_basis: str, has_explicit_dividend: bool, location: str = ""
) -> None:
    """Reject a non-raw price series combined with an explicit dividend for the same asset.

    A dividend-adjusted (or total-return) series already contains the dividend; adding it again
    inflates the return (fixture 13: adjusted 98 plus dividend 2 gives +2.04 percent instead of 0).

    Raises:
        DoubleCountedDividendError: code ``DOUBLE_COUNTED_DIVIDEND``.
    """
    if has_explicit_dividend and price_basis != RAW_PRICE_BASIS:
        raise DoubleCountedDividendError(asset, price_basis, location)


def total_return_from_series(
    asset: str,
    price_basis: str,
    price_start: N,
    price_end: N,
    dividend: N | None = None,
) -> N:
    """Total return for one period, refusing the double-counting combination.

    ``price_basis == "raw"``: adds ``dividend`` (if any) as in :func:`total_return`.
    Any other basis: the series is used as supplied (its methodology must have been verified,
    [G p.8]) and an explicit ``dividend`` is rejected by the guard.

    Raises:
        DoubleCountedDividendError: non-raw basis with an explicit dividend.
        ValueError: as :func:`total_return`.
    """
    guard_against_double_counted_dividend(asset, price_basis, dividend is not None)
    if price_basis == RAW_PRICE_BASIS and dividend is not None:
        return total_return(price_start, price_end, dividend)
    if price_start <= 0 or price_end <= 0:
        raise ValueError("prices must be strictly positive")
    return price_end / price_start - 1
