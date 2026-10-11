"""Funding settlement: the venue's settlement mark (D98) and the signed cash flow ([G p.17]).

[G p.17]: "At a funding event with signed rate f and settlement mark M, the position's cash flow is
-q times M times f ... Use the position actually held at settlement, not the next target." The
guide's sign convention is explicit: positive ``f`` means longs pay.

The settlement mark is a *data* question, and D98 (the correction to D86, from PB1's verified slice
against the venue) answers it: the settlement mark is the venue's published mark price at
settlement, which from ``markPriceKlines`` is the **OPEN of the hourly mark bar whose ``open_time``
equals the funding settlement time floored to the hour**. Evidence: 75/93 (BTCUSDT) and 77/93
(ETHUSDT) exact matches over 186 real settlements against the close-of-the-previous-bar reading's
14/93 and 22/93. A ``fundingTime`` 1 ms off the hour is floored first (R-10); the bar's open is
known at the settlement instant, so the primary reading has no look-ahead. The superseded D86
sentence (the close of the bar ending at the instant) ships as a labelled **alternative** so the
class-(ii) fixture's sensitivity stays computable.

This module is shared by both engines: it is a data rule plus two closed-form cash-flow formulas,
never the ledger's own accumulation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from aiquant.crypto.ledger.errors import MissingObservationError
from aiquant.crypto.ledger.inputs import (
    FundingEvent,
    MarketWorld,
    SettlementMarkConvention,
    floor_to_hour,
    format_instant,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "SettlementMark",
    "funding_cash_flow",
    "funding_charged",
    "funding_rows_due",
    "settlement_mark",
    "settlement_marks",
]


@dataclass(frozen=True)
class SettlementMark:
    """Both published readings of one settlement ([G p.17]; D98 primary, the D86 alternative).

    ``venue`` is the primary value every ledger uses; ``previous_completed_bar_close`` is the
    superseded reading, published as a labelled alternative ([G p.33] "validate ... funding signs").
    """

    instrument_id: str
    settlement_time_utc: datetime
    venue: Fraction
    previous_completed_bar_close: Fraction | None

    @property
    def readings_agree(self) -> bool:
        """True iff the two readings coincide at this settlement."""
        return self.previous_completed_bar_close == self.venue


def settlement_mark(
    world: MarketWorld,
    instrument_id: str,
    settlement_time_utc: datetime,
    convention: SettlementMarkConvention,
) -> Fraction:
    """The settlement mark under ``convention`` (D98 primary; the D86 alternative is labelled).

    Args:
        world: The observation set.
        instrument_id: The settling instrument.
        settlement_time_utc: The settlement instant (already floored by the caller; a raw 1 ms-off
            ``fundingTime`` is floored again here so no caller can bypass R-10).
        convention: Which reading to return.

    Raises:
        MissingObservationError: the required mark bar does not exist (reason ``no_trade``).
    """
    instant = floor_to_hour(settlement_time_utc)
    if convention is SettlementMarkConvention.VENUE_OPEN_AT_FLOORED_HOUR:
        return world.mark_open_at(instrument_id, instant)
    if convention is SettlementMarkConvention.PREVIOUS_COMPLETED_BAR_CLOSE:
        bar = world.last_completed_mark_bar(instrument_id, instant)
        if bar is None:
            raise MissingObservationError(
                instrument_id=instrument_id,
                instant_utc=format_instant(instant),
                reason=MissingReason.NO_TRADE,
                detail="no mark bar is completed before the settlement (the D86 alternative)",
            )
        return bar.mark_close
    raise MissingObservationError(
        instrument_id=instrument_id,
        instant_utc=format_instant(instant),
        reason=MissingReason.UNKNOWN,
        detail=f"unsupported settlement-mark convention {convention!r}",
    )


def settlement_marks(
    world: MarketWorld, instrument_id: str, settlement_time_utc: datetime
) -> SettlementMark:
    """Both readings of one settlement, for the event record and the class-(ii) sensitivity."""
    instant = floor_to_hour(settlement_time_utc)
    venue = settlement_mark(
        world,
        instrument_id,
        instant,
        SettlementMarkConvention.VENUE_OPEN_AT_FLOORED_HOUR,
    )
    bar = world.last_completed_mark_bar(instrument_id, instant)
    return SettlementMark(
        instrument_id=instrument_id,
        settlement_time_utc=instant,
        venue=venue,
        previous_completed_bar_close=None if bar is None else bar.mark_close,
    )


def funding_cash_flow(
    *, quantity: Fraction, settlement_mark_price: Fraction, rate: Fraction
) -> Fraction:
    """The [G p.17] cash flow ``-q . M . f`` (positive = the position receives).

    ``rate`` is the signed decimal funding rate (positive means longs pay), ``quantity`` the signed
    base quantity held **at settlement** and ``settlement_mark_price`` the venue settlement mark.
    """
    return -quantity * settlement_mark_price * rate


def funding_charged(
    *, quantity: Fraction, settlement_mark_price: Fraction, rate: Fraction
) -> Fraction:
    """The same cash flow with the fixture's sign convention: positive means paid away."""
    return quantity * settlement_mark_price * rate


def funding_rows_due(
    *, world: MarketWorld, instrument_id: str, settlement_instant: datetime
) -> FundingEvent:
    """The realized funding row settling at ``settlement_instant`` (floored to the hour).

    Raises:
        MissingObservationError: the world carries no settlement for the instrument at that hour
            (reason ``late_publication``: a declared settlement that is not in the realized stream
            is a data gap, never a zero).
    """
    instant = floor_to_hour(settlement_instant)
    row = world.funding_event_at(instrument_id, instant)
    if row is None:
        raise MissingObservationError(
            instrument_id=instrument_id,
            instant_utc=format_instant(instant),
            reason=MissingReason.LATE_PUBLICATION,
            detail="no realized settlement row exists at this hour",
        )
    return row
