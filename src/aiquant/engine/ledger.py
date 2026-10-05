"""Ledger identity shared by both engines (P21, C19; [G p.17], [G p.20]).

``[G p.17]``: "Mark-to-market account change equals the sum of all cash flows plus the change in
unrealized P&L. Reconciliation must hold at every event to the ledger's rounding tolerance."
[G p.20]: "Store price P&L, funding and costs alongside that total."

For the equity simulator the identity is evaluated at each session close::

    E_close - E_prev_close = dividends - costs - borrow + price_pnl

``price_pnl`` is computed by the caller from shares and prices only, never from equity, so a zero
residual is a real cross-check on the equity computation. The functions are generic over
``Fraction`` (exact reference ledger, tolerance 0) and ``float`` (vector engine, tolerance 1e-10
absolute, [G p.12]).

Tolerance policy (decisions D20 and D51). [G p.12] fixes 1e-10 only "for small Float64 fixtures"
and says to investigate larger production rounding differences "at their actual cash scale". A
dollar quantity of 1e7 carries float64 noise of order 1e-9, so 1e-10 absolute cannot be a cash
tolerance at production scale. :class:`ToleranceSpec` therefore separates a return-scale tolerance
from a cash-scale tolerance and the vector engine has no default: the caller states both.
:data:`FIXTURE_TOLERANCE` is the fixture value, valid only at fixture scale. The production value
is signed off in D51 and built by :func:`production_tolerance`: ``return_abs = 1e-10`` and
``cash_abs = 1e-10 x starting equity``. A breach raises :class:`LedgerIdentityError`; it never
passes silently.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import TypeVar

from aiquant.engine.errors import LedgerIdentityError
from aiquant.engine.numeric import CheckedDecimal

#: Absolute tolerance for small Float64 fixtures [G p.12].
FLOAT_TOLERANCE_ABS = 1e-10

N = TypeVar("N", Fraction, float, CheckedDecimal)


@dataclass(frozen=True)
class ToleranceSpec:
    """Absolute tolerances of the float64 engine, stated by the caller (decisions D20, D51).

    Attributes:
        return_abs: Largest acceptable ledger residual measured as a return, i.e. the residual
            divided by the previous equity.
        cash_abs: Largest acceptable ledger residual and cash-sign noise in currency units (USD).
    """

    return_abs: float
    cash_abs: float

    def __post_init__(self) -> None:
        for name, value in (("return_abs", self.return_abs), ("cash_abs", self.cash_abs)):
            if not isinstance(value, float | int) or isinstance(value, bool):
                raise ValueError(f"{name} must be a number, got {value!r}")
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and not negative, got {value!r}")


#: The [G p.12] fixture tolerance for both quantities. Valid at fixture scale (equity of the order
#: of 1e3) only; not a production tolerance.
FIXTURE_TOLERANCE = ToleranceSpec(return_abs=FLOAT_TOLERANCE_ABS, cash_abs=FLOAT_TOLERANCE_ABS)


def production_tolerance(starting_equity: float) -> ToleranceSpec:
    """The production tolerance of float64 runs on real data (decision D51, [G p.12]).

    ``return_abs = 1e-10`` (the [G p.12] value, kept at return scale) and
    ``cash_abs = 1e-10 x starting_equity`` ("investigate larger production rounding differences at
    their actual cash scale"), e.g. 0.0001 USD on 1,000,000. A residual above either bound raises
    :class:`~aiquant.engine.errors.LedgerIdentityError` in ``run_vector`` and stops the run for
    investigation; the tolerance is never widened by the engine.

    Args:
        starting_equity: Starting equity of the run in USD; finite and strictly positive.

    Raises:
        ValueError: if ``starting_equity`` is not a real number, not finite, or not positive.
    """
    if not isinstance(starting_equity, float | int) or isinstance(starting_equity, bool):
        raise ValueError(f"starting_equity must be a number, got {starting_equity!r}")
    if not math.isfinite(starting_equity) or starting_equity <= 0:
        raise ValueError(f"starting_equity must be finite and positive, got {starting_equity!r}")
    return ToleranceSpec(
        return_abs=FLOAT_TOLERANCE_ABS, cash_abs=FLOAT_TOLERANCE_ABS * float(starting_equity)
    )


def ledger_residual(equity_change: N, dividends: N, costs: N, borrow: N, price_pnl: N) -> N:
    """Return ``equity_change - (dividends - costs - borrow + price_pnl)``.

    ``dividends`` is signed (a short position debits); ``costs`` and ``borrow`` are positive
    amounts that reduce equity.
    """
    return equity_change - (dividends - costs - borrow + price_pnl)


def check_ledger_identity(
    *,
    context: str,
    equity_change: N,
    dividends: N,
    costs: N,
    borrow: N,
    price_pnl: N,
    tolerance: N,
) -> N:
    """Return the residual, raising :class:`LedgerIdentityError` if ``abs(residual) > tolerance``.

    Args:
        context: Label for the message, e.g. the session date and recovery scenario.
        equity_change: ``E_close - E_prev_close``.
        dividends: Signed dividend cash flows of the session.
        costs: Execution costs of the session.
        borrow: Borrow accrual of the session.
        price_pnl: Price P&L computed from shares and prices (C19).
        tolerance: Largest acceptable absolute residual (0 for the exact engine).

    Raises:
        ValueError: if ``tolerance`` is negative.
        LedgerIdentityError: if the identity fails; the message lists every component.
    """
    if tolerance < 0:
        raise ValueError("tolerance must not be negative")
    residual = ledger_residual(equity_change, dividends, costs, borrow, price_pnl)
    if abs(residual) > tolerance:
        raise LedgerIdentityError(
            f"ledger identity failed at {context}: residual {residual} exceeds tolerance "
            f"{tolerance} (equity_change={equity_change}, dividends={dividends}, "
            f"costs={costs}, borrow={borrow}, price_pnl={price_pnl})"
        )
    return residual


def check_equity_balance(
    *, context: str, equity: N, cash: N, market_value_sum: N, tolerance: N
) -> None:
    """Check ``E = K + sum q_i price_i`` (C19) within ``tolerance``.

    Raises:
        ValueError: if ``tolerance`` is negative.
        LedgerIdentityError: if equity differs from cash plus market values.
    """
    if tolerance < 0:
        raise ValueError("tolerance must not be negative")
    gap = equity - (cash + market_value_sum)
    if abs(gap) > tolerance:
        raise LedgerIdentityError(
            f"equity balance failed at {context}: equity {equity} != cash {cash} + "
            f"market values {market_value_sum} (gap {gap}, tolerance {tolerance})"
        )
