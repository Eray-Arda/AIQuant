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
"""

from __future__ import annotations

from fractions import Fraction
from typing import TypeVar

from aiquant.engine.errors import LedgerIdentityError

#: Absolute tolerance for small Float64 fixtures [G p.12].
FLOAT_TOLERANCE_ABS = 1e-10

N = TypeVar("N", Fraction, float)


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
