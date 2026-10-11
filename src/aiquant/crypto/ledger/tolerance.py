"""The PD13 v2 tolerance applied to a residual stream (PB4; [G p.19], D85 and D102).

[G p.19]: "For a small fixture use $0.01 cash tolerance; for larger ledgers define tolerance from
rounding units and event count." PD13 v2 (D85) freezes the formula and the three verdicts of a
larger ledger:

* per-event bound = ``max($0.01, 2 x lot-step notional at that event's price)``;
* total tolerance = the sum of the per-event bounds, **additionally capped at 1 bp x mean account
  equity** (the materiality cap the review added: an unbounded sum can exceed the ledger it
  reconciles);
* a residual at an event that is **not** a rounding event blocks promotion regardless of the totals
  (an unexplained residual, [G p.19]).

D102 defines the rounding event as "an event where either engine applied lot, price or cash
rounding"; the pb4 fixture flags its fill events explicitly (its escalation E-1), so this module
takes the flag as an input and publishes it.

The arithmetic is not re-implemented here: this module builds one parity pair per event and calls
:func:`aiquant.crypto.ledger.parity.evaluate_parity`, so the formula has exactly one implementation
and the engine-to-engine record and the residual-stream record cannot drift apart.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from fractions import Fraction
from types import MappingProxyType

from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.parity import (
    ParityReport,
    ParitySample,
    ParityTolerance,
    evaluate_parity,
)
from aiquant.runs.numbers import decimal_text

__all__ = [
    "ResidualStreamReport",
    "StreamVerdict",
    "ToleranceEvent",
    "apply_residual_stream",
]

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class StreamVerdict(StrEnum):
    """The three PD13 v2 outcomes of a residual stream ([G p.19], D85)."""

    PASS = "PASS"  # noqa: S105 - a PD13 v2 verdict text, not a credential
    #: The total residual exceeds the applied tolerance (the materiality cap, D85).
    FAIL = "FAIL"
    #: A residual above its bound at a non-rounding event: promotion is blocked regardless of
    #: totals.
    BLOCK = "BLOCK"


@dataclass(frozen=True)
class ToleranceEvent:
    """One event of a larger ledger, as the PD13 v2 application needs it (all values exact)."""

    index: int
    kind: str
    instrument_id: str | None
    price: Fraction
    equity: Fraction
    lot_step: Fraction
    rounding_event: bool
    time_utc: datetime = _EPOCH

    def __post_init__(self) -> None:
        if self.price <= 0:
            raise InputError(f"event {self.index}: a per-event bound needs a positive price")
        if self.lot_step <= 0:
            raise InputError(f"event {self.index}: a lot step must be positive")


@dataclass(frozen=True)
class ResidualStreamReport:
    """The published record of one residual stream (largest, total, applied tolerance, verdict)."""

    name: str
    residuals: tuple[Fraction, ...]
    events: tuple[ToleranceEvent, ...]
    parity: ParityReport
    verdict: StreamVerdict
    unexplained_events: tuple[int, ...]
    bound_exceeded_events: tuple[int, ...]

    @property
    def total_residual(self) -> Fraction:
        """The sum of the residuals (never an average)."""
        return self.parity.total_residual

    @property
    def largest_single_event_residual(self) -> Fraction:
        """The largest single-event residual (PD13 v2 requires it to be published)."""
        return self.parity.largest_single_event_residual

    @property
    def largest_single_event_index(self) -> int | None:
        """The index of the largest residual, ``None`` for an empty stream."""
        return self.parity.largest_single_event_index

    @property
    def applied_total_tolerance(self) -> Fraction:
        """``min(sum of bounds, 1 bp x mean equity)``."""
        return self.parity.applied_total_tolerance

    @property
    def sum_of_bounds(self) -> Fraction:
        """The sum of the per-event bounds."""
        return self.parity.sum_of_per_event_bounds

    @property
    def per_event_bounds_satisfied(self) -> bool:
        """True iff every event's residual is within its own bound."""
        return not self.bound_exceeded_events

    @property
    def cap_exceeded(self) -> bool:
        """True iff the total residual exceeds the applied tolerance."""
        return self.verdict is StreamVerdict.FAIL

    @property
    def blocks_promotion(self) -> bool:
        """True iff the stream blocks promotion ([G p.19]: an unexplained residual does)."""
        return self.verdict is StreamVerdict.BLOCK

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe summary (decimal strings) for a report or the CLI."""
        return MappingProxyType(
            {
                "name": self.name,
                "events": len(self.events),
                "total_residual": decimal_text(self.total_residual)[0],
                "largest_single_event_residual": decimal_text(self.largest_single_event_residual)[
                    0
                ],
                "largest_single_event_index": self.largest_single_event_index,
                "sum_of_per_event_bounds": decimal_text(self.sum_of_bounds)[0],
                "materiality_cap": decimal_text(self.parity.materiality_cap)[0],
                "applied_total_tolerance": decimal_text(self.applied_total_tolerance)[0],
                "mean_account_equity": decimal_text(self.parity.mean_account_equity)[0],
                "per_event_bounds_satisfied": self.per_event_bounds_satisfied,
                "unexplained_events": list(self.unexplained_events),
                "bound_exceeded_events": list(self.bound_exceeded_events),
                "cap_exceeded": self.cap_exceeded,
                "verdict": self.verdict.value,
            }
        )


def apply_residual_stream(
    *,
    name: str,
    events: Sequence[ToleranceEvent],
    residuals: Sequence[Fraction],
    tolerance: ParityTolerance,
) -> ResidualStreamReport:
    """Apply PD13 v2 to one residual stream over a larger ledger.

    Raises:
        InputError: an empty stream, a length mismatch (an event without its residual is not a
            comparison), a negative residual (a residual is an absolute difference) or a duplicate
            event index.
    """
    if not events:
        raise InputError(f"the stream {name!r} has no events")
    if len(events) != len(residuals):
        raise InputError(
            f"the stream {name!r} has {len(events)} events but {len(residuals)} residuals"
        )
    if len({event.index for event in events}) != len(events):
        raise InputError(f"the stream {name!r} repeats an event index")
    reference: list[ParitySample] = []
    fast: list[ParitySample] = []
    for event, residual in zip(events, residuals, strict=True):
        if residual < 0:
            raise InputError(f"the stream {name!r}: event {event.index} has a negative residual")
        fields = MappingProxyType(
            {
                "equity": event.equity,
                "fees_cum": Fraction(0),
                "traded_notional_cum": Fraction(0),
            }
        )
        bound_term = 2 * event.lot_step * event.price
        reference.append(
            ParitySample(
                index=event.index,
                time_utc=event.time_utc,
                kind=event.kind,
                instrument_id=event.instrument_id,
                fields=fields,
                rounding_applied=event.rounding_event,
                lot_step_notional_2x=bound_term,
            )
        )
        fast.append(
            ParitySample(
                index=event.index,
                time_utc=event.time_utc,
                kind=event.kind,
                instrument_id=event.instrument_id,
                fields=MappingProxyType(
                    {
                        "equity": event.equity + residual,
                        "fees_cum": Fraction(0),
                        "traded_notional_cum": Fraction(0),
                    }
                ),
                rounding_applied=False,
                lot_step_notional_2x=bound_term,
            )
        )
    parity = evaluate_parity(reference, fast, tolerance=tolerance, small_fixture=False)
    unexplained = tuple(
        event.index
        for event, residual, result in zip(events, residuals, parity.events, strict=True)
        if residual != 0 and not event.rounding_event
    )
    exceeded = tuple(
        event.index
        for event, result in zip(events, parity.events, strict=True)
        if result.residual > result.bound
    )
    # D85/D102 read literally (and as the pb4 fixture applies it): a residual that is NOT
    # attributable to a rounding event is unexplained and blocks promotion regardless of totals -
    # including one that happens to sit inside its per-event bound. The bound still bounds the
    # *rounding* events, and the parity record publishes the bound-level detail either way.
    if unexplained:
        verdict = StreamVerdict.BLOCK
    elif parity.total_residual > parity.applied_total_tolerance:
        verdict = StreamVerdict.FAIL
    else:
        verdict = StreamVerdict.PASS
    return ResidualStreamReport(
        name=name,
        residuals=tuple(residuals),
        events=tuple(events),
        parity=parity,
        verdict=verdict,
        unexplained_events=unexplained,
        bound_exceeded_events=exceeded,
    )
