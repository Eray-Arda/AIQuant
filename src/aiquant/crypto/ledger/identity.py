"""The [G p.17] ledger identity and the equity balance, as checks on published components.

[G p.17]: "Maintain cash/collateral, positions, average entry or cost basis, realized P&L,
unrealized P&L, fees, funding and account equity **separately**. Mark-to-market account change
equals the sum of all cash flows plus the change in unrealized P&L. Reconciliation must hold at
every event to the ledger's rounding tolerance."

Two shapes of the same statement are used here:

* **perpetual** (the wallet convention of the pb3 fixture, R-1): entering does not move the
  collateral wallet; realized P&L, fees and funding do. Then

      equity = wallet + sum q.(mark - entry)
      d(equity) = [d(realized) + d(unrealized)] - fees - funding

* **spot** (the carry leg): cash pays or receives the notional,

      equity = cash + q.mark

The functions are *checks*: they take already-computed components and return the residual (or
raise). They contain no accumulation of their own, which is why the slow reference and the fast
engine may share them (the 0A precedent shares ``engine/ledger.py`` between the two 0A engines).
The fast engine keeps its own float arithmetic and calls the float variant with its own components;
the test re-derives the residual independently from the published event row.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction

from aiquant.crypto.ledger.errors import LedgerIdentityError

__all__ = [
    "IdentityComponents",
    "check_equity_balance",
    "check_ledger_identity",
    "check_ledger_identity_float",
    "ledger_residual",
    "perpetual_equity",
    "spot_equity",
]


@dataclass(frozen=True)
class IdentityComponents:
    """The components of one event's identity, exactly as the event row publishes them."""

    index: int
    context: str
    equity: Fraction
    previous_equity: Fraction
    d_realized: Fraction
    d_unrealized: Fraction
    fees_since_prev: Fraction
    funding_since_prev: Fraction

    @property
    def d_equity(self) -> Fraction:
        """The mark-to-market account change of the event."""
        return self.equity - self.previous_equity

    @property
    def residual(self) -> Fraction:
        """``d(equity) - ([d(realized) + d(unrealized)] - fees - funding)``."""
        return ledger_residual(
            equity_change=self.d_equity,
            d_realized=self.d_realized,
            d_unrealized=self.d_unrealized,
            fees=self.fees_since_prev,
            funding=self.funding_since_prev,
        )


def ledger_residual(
    *,
    equity_change: Fraction,
    d_realized: Fraction,
    d_unrealized: Fraction,
    fees: Fraction,
    funding: Fraction,
) -> Fraction:
    """The [G p.17] identity residual of one event (exact).

    ``fees`` and ``funding`` are signed the way the ledger books them ("positive = paid away"), so
    they are subtracted; ``d_realized`` is the realized P&L credited to the wallet over the event.
    """
    return equity_change - (d_realized + d_unrealized - fees - funding)


def check_ledger_identity(*, components: IdentityComponents, tolerance: Fraction) -> Fraction:
    """Return the residual, raising if ``|residual| > tolerance`` (exact arithmetic, PD13 v2).

    Raises:
        ValueError: ``tolerance`` is negative.
        LedgerIdentityError: the identity fails; the message lists every component.
    """
    if tolerance < 0:
        raise ValueError("tolerance must not be negative")
    residual = components.residual
    if abs(residual) > tolerance:
        raise LedgerIdentityError(
            f"ledger identity failed at event {components.index} ({components.context}): "
            f"residual {residual} exceeds tolerance {tolerance} "
            f"(d_equity={components.d_equity}, d_realized={components.d_realized}, "
            f"d_unrealized={components.d_unrealized}, fees={components.fees_since_prev}, "
            f"funding={components.funding_since_prev})"
        )
    return residual


def check_ledger_identity_float(
    *,
    index: int,
    context: str,
    equity: float,
    previous_equity: float,
    d_realized: float,
    d_unrealized: float,
    fees_since_prev: float,
    funding_since_prev: float,
    tolerance: float,
) -> float:
    """The float64 twin of :func:`check_ledger_identity` for the fast engine's own numbers.

    The engine computes the components itself; this function only evaluates the identity and raises
    on a breach, so the same rule is stated once while each engine keeps its own arithmetic.

    Raises:
        ValueError: ``tolerance`` is negative or not finite.
        LedgerIdentityError: ``|residual| > tolerance`` or a non-finite component.
    """
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError(f"tolerance must be finite and non-negative, got {tolerance!r}")
    components = (
        equity,
        previous_equity,
        d_realized,
        d_unrealized,
        fees_since_prev,
        funding_since_prev,
    )
    if not all(math.isfinite(value) for value in components):
        raise LedgerIdentityError(
            f"ledger identity received a non-finite component at event {index} ({context}): "
            f"{components!r}"
        )
    residual = (equity - previous_equity) - (
        d_realized + d_unrealized - fees_since_prev - funding_since_prev
    )
    if abs(residual) > tolerance:
        raise LedgerIdentityError(
            f"ledger identity failed at event {index} ({context}): residual {residual} exceeds "
            f"tolerance {tolerance} (d_equity={equity - previous_equity}, d_realized={d_realized}, "
            f"d_unrealized={d_unrealized}, fees={fees_since_prev}, funding={funding_since_prev})"
        )
    return residual


def perpetual_equity(
    *,
    wallet: Fraction,
    entries: Mapping[str, Fraction | None],
    positions: Mapping[str, Fraction],
    marks: Mapping[str, Fraction],
) -> Fraction:
    """``wallet + sum q.(mark - entry)`` over the held contracts (R-1, [G p.17]).

    Raises:
        KeyError: a held instrument has no mark or no entry price (a valuation gap is never zero).
    """
    total = wallet
    for instrument_id, quantity in positions.items():
        if quantity == 0:
            continue
        entry = entries[instrument_id]
        if entry is None:
            raise KeyError(f"{instrument_id}: a held position without an entry price")
        total += quantity * (marks[instrument_id] - entry)
    return total


def spot_equity(
    *, cash: Fraction, positions: Mapping[str, Fraction], marks: Mapping[str, Fraction]
) -> Fraction:
    """``cash + sum q.mark`` (the spot convention of the carry leg)."""
    total = cash
    for instrument_id, quantity in positions.items():
        if quantity == 0:
            continue
        total += quantity * marks[instrument_id]
    return total


def check_equity_balance(
    *,
    context: str,
    equity: Fraction,
    wallet: Fraction,
    market_value_sum: Fraction,
    tolerance: Fraction,
) -> None:
    """Check ``equity = wallet + market value`` within ``tolerance``.

    Raises:
        ValueError: ``tolerance`` is negative.
        LedgerIdentityError: the balance fails.
    """
    if tolerance < 0:
        raise ValueError("tolerance must not be negative")
    gap = equity - (wallet + market_value_sum)
    if abs(gap) > tolerance:
        raise LedgerIdentityError(
            f"equity balance failed at {context}: equity {equity} != wallet {wallet} + market "
            f"values {market_value_sum} (gap {gap}, tolerance {tolerance})"
        )
