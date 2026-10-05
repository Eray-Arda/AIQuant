"""Month-end total-return (TR) index from a split-adjusted close plus dividends (M02, P1).

Mandated [G p.8]: for an unadjusted price P and a dividend D with an unchanged share count the
one-period total return is ``(P_end + D)/P_start - 1``; a split requires the corresponding change in
shares; "Alternatively, use a vendor total-return series whose methodology has been verified. Never
use a dividend-adjusted return and add the same dividend again." Mandated [G p.10]: ``TR`` is the
month-end total-return index.

So the index is built from a **split-adjusted close** (one common basis for every month; a split is
neutral) and the dividends per share on that same basis. A series that is already dividend-adjusted
(or a vendor total-return series) together with an explicit dividend is rejected by the WP3 guard
(:func:`aiquant.equity.returns.guard_against_double_counted_dividend`).

Convention P1 (approved D56, ``specs/wp9_conventions.md`` M02; formerly a proposed default):
within one calendar month the dividends are summed and not reinvested inside the month,
``r_k = (P_end,adj + sum D)/P_start,adj - 1``, ``TR_k = TR_(k-1) x (1 + r_k)``.
Convention P2 (approved D56, M04): a month-end TR is missing when the security has no valid
close on the month-end session; no older close is carried into the index.

Builder decisions (``specs/wp9_design.md`` section 9): B3 a non-positive or non-finite close or
dividend makes that month missing with reason ``schema_error``; B4 after a gap the chain restarts at
``base_level`` (levels are comparable only inside a contiguous run, and the signal never straddles a
gap because a window with a missing month-end is excluded).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from itertools import pairwise
from typing import Final, Generic

from aiquant.equity.returns import (
    RAW_PRICE_BASIS,
    guard_against_double_counted_dividend,
    total_return_from_series,
)
from aiquant.factors._numeric import N, common_kind, is_finite, is_positive_finite, sum_values
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.months import month_end_session, month_label
from aiquant.storage.reasons import MissingReason

__all__ = [
    "SPLIT_ADJUSTED_BASIS",
    "VENDOR_TOTAL_RETURN_BASIS",
    "MissingMonth",
    "MonthEndObservation",
    "PriceBasis",
    "VendorVerification",
    "build_month_end_tr_index",
]


class PriceBasis(StrEnum):
    """What a price series IS, stated by the caller (replaces a free string, review MINOR 2).

    Accepted by :func:`build_month_end_tr_index`: ``SPLIT_ADJUSTED`` (explicit dividends are added,
    M02, P1) and ``VENDOR_TOTAL_RETURN`` (a verified vendor series used alone, [G p.8]). ``RAW`` and
    ``DIVIDEND_ADJUSTED`` exist so that a caller can declare them and be refused with the exact
    reason: a raw series is not split-neutral across a split (M02), and a dividend-adjusted series
    already contains the dividend ([G p.8]: never add the same dividend again).
    """

    SPLIT_ADJUSTED = "split_adjusted"
    VENDOR_TOTAL_RETURN = "vendor_total_return"
    RAW = "raw"
    DIVIDEND_ADJUSTED = "dividend_adjusted"


#: Close on one common split-adjusted basis; explicit dividends allowed (M02).
SPLIT_ADJUSTED_BASIS: Final = PriceBasis.SPLIT_ADJUSTED
#: Verified vendor total-return series, used alone; an explicit dividend is rejected ([G p.8]).
VENDOR_TOTAL_RETURN_BASIS: Final = PriceBasis.VENDOR_TOTAL_RETURN


@dataclass(frozen=True)
class VendorVerification:
    """Evidence that a vendor total-return methodology has been verified ([G p.8], plan WP4 item 2).

    A bare ``True`` is not evidence: ``evidence_reference`` names the verification record (for
    example a report id or a document path) and must not be blank.
    """

    evidence_reference: str

    def __post_init__(self) -> None:
        if not isinstance(self.evidence_reference, str) or not self.evidence_reference.strip():
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "a vendor verification needs a non-blank evidence reference (report id or path), "
                f"got {self.evidence_reference!r}",
            )


@dataclass(frozen=True)
class MissingMonth:
    """A missing month-end value together with its [G p.7] reason code (never zero)."""

    reason: MissingReason

    def __post_init__(self) -> None:
        if not isinstance(self.reason, MissingReason):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"a missing month needs a MissingReason code ([G p.7]), got {self.reason!r}",
            )


@dataclass(frozen=True)
class MonthEndObservation(Generic[N]):
    """One month-end close observation of one security (P2: at the month-end session only).

    Exactly one of ``close_split_adjusted`` and ``missing_reason`` is set.
    ``dividends_split_adjusted`` holds the cash dividends per share of the calendar month on the
    same split basis as the close; an empty tuple means no dividend event (a genuine absence,
    unlike a missing value).
    """

    month: int
    session: date
    close_split_adjusted: N | None
    missing_reason: MissingReason | None
    dividends_split_adjusted: tuple[N, ...] = ()

    def __post_init__(self) -> None:
        if isinstance(self.month, bool) or not isinstance(self.month, int):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR, f"month must be an int ordinal: {self.month!r}"
            )
        if (self.close_split_adjusted is None) == (self.missing_reason is None):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"month {month_label(self.month)}: exactly one of a close and a missing_reason "
                "must be given (missing is never zero and never silent, [G p.7])",
            )
        if self.missing_reason is not None and not isinstance(self.missing_reason, MissingReason):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"month {month_label(self.month)}: missing_reason must be a MissingReason",
            )
        expected = month_end_session(self.month)
        if self.session != expected:
            raise FactorError(
                FactorErrorCode.NOT_MONTH_END_SESSION,
                f"{self.session.isoformat()} is not the last NYSE session of "
                f"{month_label(self.month)} ({expected.isoformat()}); no older close is carried "
                "forward (P2)",
            )


def _usable_close(obs: MonthEndObservation[N]) -> N | MissingMonth:
    """The close as a usable level, or the missing marker (B3 for invalid values)."""
    close = obs.close_split_adjusted
    if close is None:
        if obs.missing_reason is None:  # unreachable by construction; keeps the type honest
            raise FactorError(FactorErrorCode.SCHEMA_ERROR, "observation without close or reason")
        return MissingMonth(obs.missing_reason)
    if not is_positive_finite(close):
        return MissingMonth(MissingReason.SCHEMA_ERROR)
    return close


def build_month_end_tr_index(
    asset: str,
    observations: Sequence[MonthEndObservation[N]],
    *,
    price_basis: PriceBasis,
    base_level: N,
    vendor_verification: VendorVerification | None = None,
) -> dict[int, N | MissingMonth]:
    """Build the month-end TR index of one security (M02, P1, P2).

    Args:
        asset: Security id (only used in messages).
        observations: One observation per consecutive calendar month, strictly increasing; a
            month without a close is an explicit observation with a ``missing_reason``.
        price_basis: A :class:`PriceBasis` member. ``SPLIT_ADJUSTED`` (explicit dividends are
            added, P1) or ``VENDOR_TOTAL_RETURN`` (the series is already a total return; dividends
            forbidden). A plain string is refused even if it spells a member.
        base_level: TR level at the first month and after every gap (positive, finite).
        vendor_verification: Required for ``VENDOR_TOTAL_RETURN`` ([G p.8], plan WP4 item 2): the
            evidence reference of the methodology verification. Not read for other bases (the basis
            error comes first).

    Returns:
        ``{month ordinal: TR level or MissingMonth}`` for every observed month.

    Raises:
        DoubleCountedDividendError: a basis other than split-adjusted together with an explicit
            dividend (code ``DOUBLE_COUNTED_DIVIDEND``, WP3 guard, [G p.8]).
        FactorError: ``UNSUPPORTED_PRICE_BASIS`` (also a plain string),
            ``UNVERIFIED_VENDOR_SERIES``, ``MIXED_NUMBER_TYPES``, or ``SCHEMA_ERROR`` (months not
            strictly consecutive, bad ``base_level``).
        TypeError: a value that is neither ``Fraction`` nor ``float``.
    """
    if not isinstance(price_basis, PriceBasis):
        raise FactorError(
            FactorErrorCode.UNSUPPORTED_PRICE_BASIS,
            f"{asset}: price_basis must be a PriceBasis member, got {price_basis!r}; a free "
            "string is never accepted",
        )
    # RAW_PRICE_BASIS is used here only as the WP3 guard's name for "the series does not contain
    # the dividend, so an explicit dividend may be added" (split-adjusted closes exclude dividends).
    # It does NOT mean the closes are raw: a raw series is rejected below (PriceBasis.RAW). Every
    # other basis is passed to the guard under its own name, so a dividend-adjusted or
    # total-return series together with an explicit dividend is a DOUBLE_COUNTED_DIVIDEND.
    guard_basis = RAW_PRICE_BASIS if price_basis is PriceBasis.SPLIT_ADJUSTED else price_basis.value
    has_explicit_dividend = any(o.dividends_split_adjusted for o in observations)
    guard_against_double_counted_dividend(asset, guard_basis, has_explicit_dividend)
    if price_basis is PriceBasis.VENDOR_TOTAL_RETURN:
        if not isinstance(vendor_verification, VendorVerification):
            raise FactorError(
                FactorErrorCode.UNVERIFIED_VENDOR_SERIES,
                f"{asset}: a vendor total-return series is accepted only with a "
                "VendorVerification (evidence reference of the methodology check, [G p.8], plan "
                f"WP4 item 2), got {vendor_verification!r}",
            )
    elif price_basis is not PriceBasis.SPLIT_ADJUSTED:
        raise FactorError(
            FactorErrorCode.UNSUPPORTED_PRICE_BASIS,
            f"{asset}: price basis {price_basis.value!r} is not supported; use "
            f"{PriceBasis.SPLIT_ADJUSTED.value!r} (with explicit dividends) or "
            f"{PriceBasis.VENDOR_TOTAL_RETURN.value!r}",
        )
    if not is_positive_finite(base_level):
        raise FactorError(FactorErrorCode.SCHEMA_ERROR, "base_level must be positive and finite")
    common_kind(
        [
            base_level,
            *(o.close_split_adjusted for o in observations if o.close_split_adjusted is not None),
            *(d for o in observations for d in o.dividends_split_adjusted),
        ],
        f"{asset} observations",
    )
    for earlier, later in pairwise(observations):
        if later.month != earlier.month + 1:
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"{asset}: months must be strictly consecutive; {month_label(earlier.month)} is "
                f"followed by {month_label(later.month)} (give a missing observation with a "
                "reason for every month without a close)",
            )

    index: dict[int, N | MissingMonth] = {}
    previous_close: N | None = None
    previous_tr: N | None = None
    for obs in observations:
        close = _usable_close(obs)
        if isinstance(close, MissingMonth):
            index[obs.month] = close
            previous_close = previous_tr = None
            continue
        dividends = list(obs.dividends_split_adjusted)
        if any(d < 0 or not is_finite(d) for d in dividends):
            index[obs.month] = MissingMonth(MissingReason.SCHEMA_ERROR)
            previous_close = previous_tr = None
            continue
        if previous_close is None or previous_tr is None:
            level = base_level  # first month, or the chain restarts after a gap (B4)
        else:
            dividend = sum_values(dividends) if dividends else None
            monthly = total_return_from_series(asset, guard_basis, previous_close, close, dividend)
            level = previous_tr * (1 + monthly)
        index[obs.month] = level
        previous_close, previous_tr = close, level
    return index
