"""W-BL: the broken-link world — signals shifted against outcomes beyond the dependence horizon.

Design: ``specs/c5_design.md`` section 5.4. [G p.24]: "Shift signals versus outcomes in calendar
blocks beyond their dependence horizon" - failure exposed: "Accidental exploitation of
alignment or shared trends". The world reuses the W-ZE tape (fixture: ``base_tape: W-ZE``) so
the alignment
arithmetic is comparable across the shift ``K``, and it publishes the rank-IC tables for
``K in {0, 1, 2, 3}`` with the fixture's own conventions: ranks 1..4 ascending, ties by
instrument id (PD5), the centered-rank correlation ``sum (rx - 2.5)(ry - 2.5) / 5``
(fixture C5-A3).

Two structural facts are asserted rather than hidden: the aligned (``K = 0``) world's IC is non-zero
on every decision, and the ``+1`` / ``-1`` pairings consume the **same** seven products, so the sign
of a shift is invisible in-sample and the refusal must come from the declared horizon and the
availability rule (a label is observable only after the decision instant).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from aiquant.nulls.gates import WorldGateReport
from aiquant.nulls.manifest import WorldManifest, make_manifest
from aiquant.nulls.tables import TableSet
from aiquant.nulls.worlds.zero_edge import (
    ZeroEdgeWorld,
    require_world_gate_of,
    world_gate_of,
    zero_edge_world,
)

__all__ = [
    "DEPENDENCE_HORIZON_DAYS",
    "SHIFT_DAYS_K",
    "BrokenLinkWorld",
    "broken_link_world",
    "rank_ic",
]

#: The declared dependence horizon: PD31's label/holding horizon, one trading day (fixture C5-A3).
DEPENDENCE_HORIZON_DAYS: Final = 1
#: The fixture's declared shift: ``K = 2`` days, one day beyond the horizon.
SHIFT_DAYS_K: Final = 2

_MEAN_RANK: Final = Fraction(5, 2)


def _ranks(values: Sequence[Fraction]) -> tuple[Fraction, ...]:
    """Ranks 1..N ascending, ties by instrument id ascending (PD5); the fixture's own rule."""
    order = sorted(range(len(values)), key=lambda index: (values[index], index))
    ranks = [Fraction(0)] * len(values)
    for position, index in enumerate(order):
        ranks[index] = Fraction(position + 1)
    return tuple(ranks)


def rank_ic(signal: Sequence[Fraction], label: Sequence[Fraction]) -> Fraction:
    """The fixture's centered-rank correlation: ``sum (rx - 2.5)(ry - 2.5) / 5`` (n = 4)."""
    if len(signal) != 4 or len(label) != 4:
        raise ValueError("the fixture's rank IC is defined over the four tape instruments")
    rx = _ranks(signal)
    ry = _ranks(label)
    return (
        sum(
            ((a - _MEAN_RANK) * (b - _MEAN_RANK) for a, b in zip(rx, ry, strict=True)),
            Fraction(0),
        )
        / 5
    )


@dataclass(frozen=True, slots=True)
class BrokenLinkWorld:
    """The W-BL world: the W-ZE tape read with a shifted signal/outcome pairing."""

    zero_edge: ZeroEdgeWorld
    shift_days: int = SHIFT_DAYS_K
    dependence_horizon_days: int = DEPENDENCE_HORIZON_DAYS

    @property
    def world_id(self) -> str:
        """``W-BL``."""
        return "W-BL"

    def tables(self) -> TableSet:
        """The five M2 tables: the W-ZE tape (fixture: ``base_tape: W-ZE``)."""
        return self.zero_edge.tables()

    def manifest(self) -> WorldManifest:
        """The world's manifest, including the declared dependence horizon and the shift."""
        return make_manifest(
            "W-BL",
            tables_hash=self.tables().world_hash(),
            generator_parameters={
                **self.zero_edge.parameter_block(),
                "shift_days_K": str(self.shift_days),
                "dependence_horizon_days": str(self.dependence_horizon_days),
            },
            moment_vector={row.moment: row.fitted for row in self.zero_edge.fit_report()},
        )

    def campaign_gate(self) -> WorldGateReport:
        """The pre-campaign gate of this world's W-ZE realization (C5 §5.3)."""
        return world_gate_of("W-BL", self.zero_edge)

    def require_campaign_gate(self) -> WorldGateReport:
        """The hard pre-campaign gate of this world's W-ZE realization (C5 §5.3).

        Raises:
            WorldGateError: the realization is not the declared, enumerated, detected one.
        """
        return require_world_gate_of("W-BL", self.zero_edge)

    def beyond_horizon(self) -> bool:
        """``K - h > 0``: the pairing lies beyond the declared dependence horizon."""
        return self.shift_days - self.dependence_horizon_days > 0

    def signal_day(self, decision_number: int) -> int:
        """The signal day's tape index for a decision number (1-based, the fixture's convention)."""
        index = (decision_number - 1) - self.shift_days
        if index < 0:
            raise ValueError(f"decision {decision_number} has no signal day at shift K")
        return index

    def label_day(self, decision_number: int) -> int:
        """The label day's tape index: the day after the decision day."""
        index = decision_number
        if index > self.zero_edge.tape.days:
            raise ValueError(f"decision {decision_number} has no label day")
        return index

    def ic(self, decision_number: int, *, shift: int | None = None) -> Fraction:
        """The rank IC at one decision and shift (the fixture's ``ic_K*`` table)."""
        applied = self.shift_days if shift is None else shift
        signal_index = (decision_number - 1) - applied
        if signal_index < 0:
            raise ValueError(f"decision {decision_number} has no signal day at shift {applied}")
        label_index = self.label_day(decision_number)
        signal = tuple(self.zero_edge.tape.tape[i][signal_index] for i in range(4))
        label = tuple(self.zero_edge.tape.tape[i][label_index] for i in range(4))
        return rank_ic(signal, label)

    def ic_table(self, *, shift: int) -> Mapping[int, Fraction]:
        """The IC per decision number for one shift (the fixture's table shape)."""
        return {
            decision: self.ic(decision, shift=shift)
            for decision in range(shift + 1, self.zero_edge.tape.days)
        }

    def ic_sum(self, *, shift: int) -> Fraction:
        """The sum of the table's IC values (the fixture's ``ic_sums``)."""
        return sum(self.ic_table(shift=shift).values(), Fraction(0))

    def aligned_ic_table(self) -> Mapping[int, Fraction]:
        """The aligned (``K = 0``) IC table: the fixture's ``ic_K0_aligned``."""
        return self.ic_table(shift=0)

    def pair_indices(self, *, forward: bool) -> frozenset[tuple[int, int]]:
        """The index set of the ``+1`` (forward) or ``-1`` (backward) product pairing of AAA."""
        length = self.zero_edge.tape.days
        if forward:
            return frozenset((day, day + 1) for day in range(length - 1))
        return frozenset((day, day - 1) for day in range(1, length))

    def pair_products(self, *, forward: bool) -> Fraction:
        """``sum r_d * r_{d+/-1}`` for the first instrument (the fixture's AAA identity)."""
        row = self.zero_edge.tape.row(0)
        if forward:
            return sum((row[day] * row[day + 1] for day in range(len(row) - 1)), Fraction(0))
        return sum((row[day] * row[day - 1] for day in range(1, len(row))), Fraction(0))

    def label_availability(self, decision_number: int) -> str:
        """Whether the outcome paired with the signal is observable at the decision instant.

        The label of a decision is the *next* day's return, so it is never observable at the
        decision: the pairing is refused by the availability rule (C2's surface), never silently
        allowed. This is the honest finding of the fixture — on an 8-day tape no shift makes the
        in-sample dependence vanish, so the horizon and the availability rule carry the world.
        """
        return "after_the_decision_instant"

    def validate(self) -> None:
        """Assert the world's own structures (called by the builder and by ``make nulls``)."""
        aligned = self.aligned_ic_table()
        if not all(value != 0 for value in aligned.values()):
            raise ValueError(
                "W-BL: the aligned pairing must show a non-zero IC on every decision (the "
                "spurious dependence the world exists to expose)"
            )
        if self.beyond_horizon() != (self.shift_days > self.dependence_horizon_days):
            raise ValueError("W-BL: the beyond-horizon flag contradicts its own parameters")
        if self.pair_products(forward=True) != self.pair_products(forward=False):
            raise ValueError(
                "W-BL: the +/- product pairings must consume the same products (the sign of a "
                "shift is invisible in-sample)"
            )


def broken_link_world(
    zero_edge: ZeroEdgeWorld | None = None,
    *,
    shift_days: int = SHIFT_DAYS_K,
    dependence_horizon_days: int = DEPENDENCE_HORIZON_DAYS,
) -> BrokenLinkWorld:
    """Build the W-BL world on the W-ZE tape (the fixture's declared base tape)."""
    world = BrokenLinkWorld(
        zero_edge=zero_edge if zero_edge is not None else zero_edge_world(),
        shift_days=shift_days,
        dependence_horizon_days=dependence_horizon_days,
    )
    world.validate()
    return world
