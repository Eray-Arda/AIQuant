"""Slow-vs-fast parity: the PD13 v2 tolerance (D85) and the [G p.19] difference decomposition.

[G p.19]: "Under identical assumptions, position changes, funding and fees should reconcile exactly
apart from declared rounding. For a small fixture use $0.01 cash tolerance; for larger ledgers
define tolerance from rounding units and event count." The frozen formula (PD13 v2, D85) is:

* per-event bound = ``max($0.01, 2 x lot-step notional at that event's price)``;
* total = the sum of the per-event bounds, additionally capped at ``1 bp x mean account equity``
  (``tolerance.parity_total_cap_bp_of_mean_equity`` = 1);
* the record publishes the **largest single-event residual** and the total;
* a residual that is **not attributable to a rounding event** blocks promotion regardless of the
  totals; the rounding event is the D102 definition — "an event where either engine applied lot,
  price or cash rounding" (fills with a lot-rounded quantity, and any event carrying the flag).

This module is a *check* over published event rows: it contains no accounting of its own, which is
why the two engines may share it. Every comparison is exact: the fast engine's float64 values are
converted to ``Fraction`` before a residual is formed, so "within tolerance" is never an
approximation of an approximation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from types import MappingProxyType

from aiquant.crypto.ledger.errors import ParityBlockedError
from aiquant.crypto.ledger.inputs import LedgerParameters
from aiquant.runs.numbers import decimal_text

__all__ = [
    "REGIME_PD13_V2",
    "REGIME_SMALL_FIXTURE",
    "DifferenceDecomposition",
    "ParityReport",
    "ParitySample",
    "ParityTolerance",
    "check_parity",
    "difference_decomposition",
    "evaluate_parity",
    "event_residual",
    "lot_step_notional_2x",
    "residual_by_field",
    "summarize_largest",
]

REGIME_SMALL_FIXTURE = "small_fixture"
REGIME_PD13_V2 = "pd13_v2"

#: Event kinds whose difference is an execution difference ([G p.19] "fills").
_FILL_KINDS = frozenset({"fill", "spot_fill"})
#: Event kinds whose difference is a margin-event difference ([G p.19] "margin events"); PB4 owns
#: the liquidation model, so this is empty until it lands and is published as 0.
_MARGIN_KINDS = frozenset({"liquidation", "margin_call"})


@dataclass(frozen=True)
class ParityTolerance:
    """The frozen PD13 v2 tolerance parameters, read from the crypto spec (no local defaults)."""

    small_fixture_cash_abs_usd: Fraction
    total_cap_bp: Fraction

    @classmethod
    def from_parameters(cls, parameters: LedgerParameters) -> ParityTolerance:
        """Build the tolerance from the spec-derived ledger parameters."""
        return cls(
            small_fixture_cash_abs_usd=parameters.small_fixture_cash_abs_usd,
            total_cap_bp=parameters.parity_total_cap_bp,
        )

    def per_event_bound(self, *, lot_step_notional_2x: Fraction, small_fixture: bool) -> Fraction:
        """``max($0.01, 2 x lot-step notional)``; the small-fixture regime is the flat $0.01.

        The small-fixture regime of [G p.19] uses "$0.01 cash tolerance" regardless of the rounding
        unit; PD13 v2's per-event bound applies to the larger ledgers, and there the floor is the
        same $0.01 so a narrow lot step never produces a zero bound.
        """
        if small_fixture:
            return self.small_fixture_cash_abs_usd
        return max(self.small_fixture_cash_abs_usd, lot_step_notional_2x)

    def materiality_cap(self, mean_account_equity: Fraction) -> Fraction:
        """``1 bp x mean account equity`` (the PD13 v2 materiality cap)."""
        return self.total_cap_bp * mean_account_equity / 10_000


def parity_sample(
    *,
    index: int,
    time_utc: datetime,
    kind: str,
    instrument_id: str | None,
    fields: Mapping[str, Fraction],
    rounding_applied: bool,
    held: Mapping[str, Fraction],
    marks: Mapping[str, Fraction],
    lot_steps: Mapping[str, Fraction],
    ledger_instruments: Sequence[str] = (),
    event_rounding_only: bool = False,
) -> ParitySample:
    """Build one :class:`ParitySample` from an engine's event row (PD13 v2).

    The caller passes the fields it wants compared (the two engines publish the same names), the
    event's holdings and mark vector, and the instrument terms; the per-event bound is computed here
    from ``2 x lot-step notional`` at the event's price, so every caller applies the same formula.
    ``ledger_instruments`` are the instruments the run is concerned with, used for a world-wide mark
    row (see :func:`lot_step_notional_2x`).
    """
    del event_rounding_only
    return ParitySample(
        index=index,
        time_utc=time_utc,
        kind=kind,
        instrument_id=instrument_id,
        fields=fields,
        rounding_applied=rounding_applied,
        lot_step_notional_2x=lot_step_notional_2x(
            instrument_id=instrument_id,
            held=held,
            marks=marks,
            lot_steps=lot_steps,
            ledger_instruments=ledger_instruments,
        ),
    )


@dataclass(frozen=True)
class ParitySample:
    """One event row, reduced to what the parity check needs (the values are exact fractions)."""

    index: int
    time_utc: datetime
    kind: str
    instrument_id: str | None
    fields: Mapping[str, Fraction]
    rounding_applied: bool
    lot_step_notional_2x: Fraction

    def __post_init__(self) -> None:
        if self.lot_step_notional_2x < 0:
            raise ValueError("2 x lot-step notional must not be negative")
        for name, value in self.fields.items():
            if not isinstance(value, Fraction):
                raise TypeError(f"{name}: a parity field must be an exact Fraction, got {value!r}")


def lot_step_notional_2x(
    *,
    instrument_id: str | None,
    held: Mapping[str, Fraction],
    marks: Mapping[str, Fraction],
    lot_steps: Mapping[str, Fraction],
    ledger_instruments: Sequence[str] = (),
) -> Fraction:
    """``2 x lot-step notional at that event's price`` (PD13 v2).

    For an event of one instrument the bound uses that instrument's lot step and its mark at the
    event. For a world-wide event (a ``mark`` row) no single instrument is implicated, so the bound
    is the maximum over the instruments the ledger is concerned with: those held at the instant plus
    ``ledger_instruments`` (the program's own instruments, which the caller knows). The pb3 ``07``
    fixture resolves the same way — its single-instrument ledger uses EEEUSDT's lot-step notional at
    every event, including the opening mark where nothing is held yet (R-PB3-7 of
    ``specs/pb3_design.md``). An event with neither holding nor ledger instrument has a zero
    lot-step term and falls back to the $0.01 floor.
    """
    if instrument_id is not None:
        price = marks.get(instrument_id)
        lot_step = lot_steps.get(instrument_id)
        if price is None or lot_step is None:
            return Fraction(0)
        return 2 * lot_step * price
    names = {name for name, quantity in held.items() if quantity != 0}
    names.update(ledger_instruments)
    terms = [
        2 * lot_steps[name] * marks[name]
        for name in sorted(names)
        if name in marks and name in lot_steps
    ]
    return max(terms) if terms else Fraction(0)


def residual_by_field(reference: ParitySample, fast: ParitySample) -> Mapping[str, Fraction]:
    """``|fast - reference|`` per compared field.

    Raises:
        ValueError: the two samples do not describe the same field set.
    """
    if set(reference.fields) != set(fast.fields):
        raise ValueError(
            f"event {reference.index}: the field sets differ "
            f"({sorted(reference.fields)} vs {sorted(fast.fields)})"
        )
    return MappingProxyType(
        {name: abs(fast.fields[name] - reference.fields[name]) for name in sorted(reference.fields)}
    )


def event_residual(reference: ParitySample, fast: ParitySample) -> Fraction:
    """The event's residual: the largest per-field absolute difference (PD13 v2 "at that event")."""
    return max(residual_by_field(reference, fast).values(), default=Fraction(0))


@dataclass(frozen=True)
class DifferenceDecomposition:
    """The [G p.19] difference decomposition of two engines' runs (all quantities are exact)."""

    timing: Fraction
    fills: Fraction
    rounding: Fraction
    costs: Fraction
    margin_events: Fraction
    unexplained: Fraction
    total: Fraction
    ordering_sensitivity: Fraction | None = None

    def as_mapping(self) -> Mapping[str, Fraction]:
        """The named components, for the report."""
        return MappingProxyType(
            {
                "timing": self.timing,
                "fills": self.fills,
                "rounding": self.rounding,
                "costs": self.costs,
                "margin_events": self.margin_events,
                "unexplained": self.unexplained,
                "total": self.total,
            }
        )


@dataclass(frozen=True)
class ParityEventResult:
    """One event's parity outcome."""

    index: int
    time_utc: datetime
    kind: str
    instrument_id: str | None
    residual: Fraction
    bound: Fraction
    rounding_applied: bool
    blocking: bool
    detail: str


@dataclass(frozen=True)
class ParityReport:
    """The record PD13 v2 requires: largest residual, totals, applied tolerance, verdict."""

    regime: str
    events: tuple[ParityEventResult, ...]
    largest_single_event_residual: Fraction
    largest_single_event_index: int | None
    total_residual: Fraction
    sum_of_per_event_bounds: Fraction
    materiality_cap: Fraction
    applied_total_tolerance: Fraction
    mean_account_equity: Fraction
    decomposition: DifferenceDecomposition
    blocking: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        """True iff nothing blocks promotion ([G p.19], PD13 v2)."""
        return not self.blocking

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe summary (decimal strings) for a report or the CLI."""
        return MappingProxyType(
            {
                "regime": self.regime,
                "events": len(self.events),
                "largest_single_event_residual": _text(self.largest_single_event_residual),
                "largest_single_event_index": self.largest_single_event_index,
                "total_residual": _text(self.total_residual),
                "sum_of_per_event_bounds": _text(self.sum_of_per_event_bounds),
                "materiality_cap": _text(self.materiality_cap),
                "applied_total_tolerance": _text(self.applied_total_tolerance),
                "mean_account_equity": _text(self.mean_account_equity),
                "decomposition": {k: _text(v) for k, v in self.decomposition.as_mapping().items()},
                "passed": self.passed,
                "blocking": list(self.blocking),
            }
        )


def _text(value: Fraction) -> str:
    """A decimal display string of an exact value (15 significant digits when inexact)."""
    return decimal_text(value)[0]


def evaluate_parity(
    reference: Sequence[ParitySample],
    fast: Sequence[ParitySample],
    *,
    tolerance: ParityTolerance,
    small_fixture: bool,
) -> ParityReport:
    """Evaluate the PD13 v2 tolerance over two aligned event runs.

    ``reference`` and ``fast`` must describe the same event sequence (same length, same indices,
    same instants); a shape mismatch is itself blocking, because a comparison that silently skips an
    event is not a comparison ([G p.19]).

    The check is exact and pure; :func:`check_parity` turns the report into an error, so this
    function can be used to publish the record even when it fails.
    """
    blocking: list[str] = []
    if len(reference) != len(fast):
        raise ParityBlockedError(
            f"the two runs have {len(reference)} and {len(fast)} events: "
            "an event-by-event comparison needs the same sequence"
        )
    results: list[ParityEventResult] = []
    total_residual = Fraction(0)
    total_bounds = Fraction(0)
    largest = Fraction(0)
    largest_index: int | None = None
    for ref, fst in zip(reference, fast, strict=True):
        if ref.index != fst.index or ref.time_utc != fst.time_utc:
            raise ParityBlockedError(
                f"event {ref.index} vs {fst.index} at {ref.time_utc} vs {fst.time_utc}: "
                "the sequences are not aligned"
            )
        residual = event_residual(ref, fst)
        bound = tolerance.per_event_bound(
            lot_step_notional_2x=ref.lot_step_notional_2x, small_fixture=small_fixture
        )
        total_residual += residual
        total_bounds += bound
        if residual > largest:
            largest = residual
            largest_index = ref.index
        above = residual > bound
        # D102: the rounding event is one where EITHER engine applied lot, price or cash rounding
        rounding_event = ref.rounding_applied or fst.rounding_applied
        blocking_here = above and not rounding_event
        if blocking_here:
            blocking.append(
                f"event {ref.index} ({ref.kind} {ref.instrument_id} at {ref.time_utc}): residual "
                f"{_text(residual)} exceeds the bound {_text(bound)} and the event is not a "
                "rounding event: an unexplained residual blocks promotion (PD13 v2 / [G p.19])"
            )
        results.append(
            ParityEventResult(
                index=ref.index,
                time_utc=ref.time_utc,
                kind=ref.kind,
                instrument_id=ref.instrument_id,
                residual=residual,
                bound=bound,
                rounding_applied=rounding_event,
                blocking=blocking_here,
                detail=(
                    "within bound"
                    if not above
                    else (
                        "above bound, declared rounding (D102 rounding event)"
                        if rounding_event
                        else "above bound and unexplained"
                    )
                ),
            )
        )
    mean_equity = (
        sum((sample.fields["equity"] for sample in reference), Fraction(0)) / len(reference)
        if reference
        else Fraction(0)
    )
    cap = tolerance.materiality_cap(mean_equity)
    applied = min(total_bounds, cap)
    if total_residual > applied:
        blocking.append(
            f"the total residual {_text(total_residual)} exceeds the applied total tolerance "
            f"{_text(applied)} (min(sum of per-event bounds {_text(total_bounds)}, 1 bp x mean "
            f"equity {_text(cap)})): PD13 v2"
        )
    decomposition = difference_decomposition(fast, reference)
    return ParityReport(
        regime=REGIME_SMALL_FIXTURE if small_fixture else REGIME_PD13_V2,
        events=tuple(results),
        largest_single_event_residual=largest,
        largest_single_event_index=largest_index,
        total_residual=total_residual,
        sum_of_per_event_bounds=total_bounds,
        materiality_cap=cap,
        applied_total_tolerance=applied,
        mean_account_equity=mean_equity,
        decomposition=decomposition,
        blocking=tuple(blocking),
    )


def check_parity(report: ParityReport) -> ParityReport:
    """Return ``report``, raising :class:`ParityBlockedError` if anything blocks promotion.

    Raises:
        ParityBlockedError: at least one blocking condition ([G p.19]: "unexplained P&L residuals
            block promotion"), with every blocking message in the exception text.
    """
    if report.blocking:
        raise ParityBlockedError(
            f"parity blocked at {len(report.blocking)} condition(s): " + "; ".join(report.blocking)
        )
    return report


def difference_decomposition(
    fast: Sequence[ParitySample],
    reference: Sequence[ParitySample],
    *,
    ordering_sensitivity: Fraction | None = None,
) -> DifferenceDecomposition:
    """Attribute the two engines' difference to the five [G p.19] components.

    * ``timing`` — the ordering sensitivity, when the caller ran both within-timestamp orderings
      (a timing difference is invisible in an engine-to-engine comparison of one ordering);
    * ``fills`` — the absolute difference of the per-event traded notional at execution events;
    * ``rounding`` — the absolute equity difference at events flagged as rounding events (D102);
    * ``costs`` — the absolute difference of the cumulative fees by event;
    * ``margin_events`` — the absolute equity difference at margin/liquidation events (0 until
      PB4's model lands; the component exists so the record is never silent about it);
    * ``unexplained`` — the total account difference minus what the components explain; an
      unexplained residual beyond the applied tolerance is exactly what blocks promotion.

    A field the samples do not carry is treated as zero for its component (a reduced sample compares
    fewer quantities); the total is always the final equity difference, so a missing field can never
    silently *explain* a difference.
    """
    if len(fast) != len(reference):
        raise ParityBlockedError(
            f"the two runs have {len(fast)} and {len(reference)} events: no decomposition possible"
        )
    fills = Fraction(0)
    rounding = Fraction(0)
    costs = Fraction(0)
    margin_events = Fraction(0)
    for ref, fst in zip(reference, fast, strict=True):
        if ref.index != fst.index:
            raise ParityBlockedError("the sequences are not aligned")
        if ref.kind in _FILL_KINDS:
            fills += abs(
                fst.fields.get("traded_notional_cum", Fraction(0))
                - ref.fields.get("traded_notional_cum", Fraction(0))
            )
        if ref.rounding_applied or fst.rounding_applied:
            rounding += abs(
                fst.fields.get("equity", Fraction(0)) - ref.fields.get("equity", Fraction(0))
            )
        costs += abs(
            fst.fields.get("fees_cum", Fraction(0)) - ref.fields.get("fees_cum", Fraction(0))
        )
        if ref.kind in _MARGIN_KINDS:
            margin_events += abs(fst.fields["equity"] - ref.fields["equity"])
    total = abs(fast[-1].fields["equity"] - reference[-1].fields["equity"]) if fast else Fraction(0)
    timing = ordering_sensitivity if ordering_sensitivity is not None else Fraction(0)
    explained = fills + rounding + costs + margin_events + timing
    return DifferenceDecomposition(
        timing=timing,
        fills=fills,
        rounding=rounding,
        costs=costs,
        margin_events=margin_events,
        unexplained=total - explained,
        total=total,
        ordering_sensitivity=ordering_sensitivity,
    )


def summarize_largest(report: ParityReport) -> str:
    """One line for a log or CLI: the largest residual, the applied tolerance and the verdict."""
    return (
        f"parity {report.regime}: largest single-event residual "
        f"{_text(report.largest_single_event_residual)} "
        f"(event {report.largest_single_event_index}), "
        f"total {_text(report.total_residual)}, applied tolerance "
        f"{_text(report.applied_total_tolerance)}, "
        f"{'PASS' if report.passed else 'BLOCKED'}"
    )
