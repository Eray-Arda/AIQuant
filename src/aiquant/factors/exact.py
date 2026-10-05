"""Exact conversion of vendor float64 values (D53): the entry to the exact path.

Signals, eligibility, ranking and legs are computed on exact ``Fraction`` numbers (D53, D33): a tie
between two names is a tie of exact numbers, never of float products that differ in the last bits.
Vendor prices are stored as float64 (the vendor published a decimal string such as ``"10.2"``);
the shortest decimal string that round-trips the float64 is that string, so
``Fraction(Decimal(repr(x)))`` recovers the vendor's decimal exactly (``Fraction(10.2)`` would be
the binary approximation, not ``51/5``). Convert the vendor prices BEFORE any arithmetic (the TR
builder, the signal): converting a float TR level that this code computed would only freeze its
rounding error.

The float64 path remains for statistics only (distributions, plots); it never chooses leg members:
the production entry points (:func:`aiquant.factors.portfolios.rank_signals`,
:func:`~aiquant.factors.portfolios.form_rebalance`,
:func:`~aiquant.factors.momentum.form_momentum_portfolio`) refuse float input.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import Decimal
from fractions import Fraction

from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.tr_index import MissingMonth, MonthEndObservation
from aiquant.storage.reasons import MissingReason

__all__ = ["exact_from_vendor_float", "exact_history", "exact_observation"]


def exact_from_vendor_float(value: float) -> Fraction:
    """Return the exact decimal the vendor published: ``Fraction(Decimal(repr(value)))`` (D53).

    ``repr`` of a float is its shortest round-trip decimal string, so for a vendor value written
    with at most 17 significant digits the result is exactly the vendor's decimal (``10.2`` gives
    ``51/5``, not the binary approximation ``Fraction(10.2)``).

    Raises:
        TypeError: ``value`` is not a ``float`` (``int``, ``bool`` and ``str`` are not silently
            converted).
        FactorError: ``SCHEMA_ERROR`` for NaN or an infinity (never a number, never zero).
    """
    if isinstance(value, bool) or not isinstance(value, float):
        raise TypeError(f"expected a float64 vendor value, got {type(value).__name__}: {value!r}")
    plain = float(
        value
    )  # a float subclass (numpy float64) reprs differently; the value is unchanged
    if not math.isfinite(plain):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            f"vendor value {plain!r} is not finite; a missing value carries a reason code "
            "([G p.7])",
        )
    return Fraction(Decimal(repr(plain)))


def exact_observation(obs: MonthEndObservation[float]) -> MonthEndObservation[Fraction]:
    """Exact copy of a float64 month-end observation (D53).

    A non-finite close, or a non-finite dividend next to a close, makes the month missing with
    reason ``schema_error`` (builder decision B3), exactly as the TR builder treats it; nothing is
    zeroed. A month that is already missing keeps its own reason (the first cause), and its
    dividends are not used by the builder (B4), so only the finite ones are converted.
    """
    if obs.close_split_adjusted is None:
        finite = tuple(
            exact_from_vendor_float(d) for d in obs.dividends_split_adjusted if math.isfinite(d)
        )
        return MonthEndObservation(obs.month, obs.session, None, obs.missing_reason, finite)
    try:
        close = exact_from_vendor_float(obs.close_split_adjusted)
        dividends = tuple(exact_from_vendor_float(d) for d in obs.dividends_split_adjusted)
    except FactorError:
        return MonthEndObservation(obs.month, obs.session, None, MissingReason.SCHEMA_ERROR, ())
    return MonthEndObservation(obs.month, obs.session, close, None, dividends)


def exact_history(
    levels: Mapping[int, float | MissingMonth],
) -> dict[int, Fraction | MissingMonth]:
    """Exact copy of vendor-published month-end TR levels (float64) (D53).

    Only for levels the VENDOR published as decimal strings; a TR level computed here in float
    arithmetic has already lost the information. A non-finite level becomes
    ``MissingMonth(schema_error)`` (B3). Missing markers are kept unchanged.
    """
    out: dict[int, Fraction | MissingMonth] = {}
    for month, level in levels.items():
        if isinstance(level, MissingMonth):
            out[month] = level
        elif isinstance(level, float) and not isinstance(level, bool) and not math.isfinite(level):
            out[month] = MissingMonth(MissingReason.SCHEMA_ERROR)
        else:
            out[month] = exact_from_vendor_float(level)
    return out
