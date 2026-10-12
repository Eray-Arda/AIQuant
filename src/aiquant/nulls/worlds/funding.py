"""W-FN: the coherent funding null — predictable funding is ABSENT (rate identically zero).

Design: ``specs/c5_design.md`` section 5.7. [G p.24]: "For funding, choose a coherent null in which
predictable funding is absent or offset by the defined risk/price process." This world takes the
**absent** branch: the W-ZE tape with a funding table whose rate is exactly 0 at every settlement of
every instrument, so ``-q*M*f = 0`` for any position and no side is favoured. The other branch
("offset by the defined risk/price process") would need a measured risk premium and is recorded as
an escalation for FROZEN_v1 rather than guessed.

Funding features read **past realized settlements only** ([G p.24]/PD19): a settlement is an input
only when its instant is strictly before the decision instant, and a later one refuses
``AVAILABILITY_AFTER_DECISION`` by C2's own availability surface.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from typing import Final

from aiquant.nulls.gates import WorldGateReport
from aiquant.nulls.manifest import WorldManifest, make_manifest
from aiquant.nulls.tables import TableSet
from aiquant.nulls.worlds.common import SETTLEMENT_HOURS
from aiquant.nulls.worlds.zero_edge import (
    DECISION_DAY_INDICES,
    ZERO_EDGE_DAY_DATES,
    ZERO_EDGE_SYMBOLS,
    ZeroEdgeWorld,
    require_world_gate_of,
    world_gate_of,
    zero_edge_world,
)
from aiquant.search.dsl import Refusal, refuse_non_strict

__all__ = [
    "FUNDING_NULL_RATE",
    "FundingNullWorld",
    "funding_null_world",
    "future_settlement_refusal",
    "settlement_cash_flow",
]

#: The declared funding rate of every W-FN settlement: exactly zero (the absent branch).
FUNDING_NULL_RATE: Final = Fraction(0)


#: The [G p.17] cash flow of a settlement, positive = paid away: ``-q * M * f``.
def settlement_cash_flow(*, contracts: Fraction, mark: Fraction, rate: Fraction) -> Fraction:
    """``-q * M * f`` ([G p.17]): the charge on the position actually held at settlement."""
    return -contracts * mark * rate


def future_settlement_refusal(
    *, settlement_instant: datetime, decision_instant: datetime, node: str
) -> Refusal | None:
    """The C2 availability refusal for a settlement instant, or ``None`` when strictly earlier.

    Reused from C2 so one vocabulary describes one rule (PD19/D86): a settlement published after
    the decision instant is not an input.
    """
    return refuse_non_strict(settlement_instant, decision_instant, node=node)


@dataclass(frozen=True, slots=True)
class FundingNullWorld:
    """The W-FN world: the W-ZE tape with the zero-rate funding table of the fixture."""

    zero_edge: ZeroEdgeWorld

    @property
    def world_id(self) -> str:
        """``W-FN``."""
        return "W-FN"

    @property
    def rate(self) -> Fraction:
        """The declared rate of every settlement (exactly zero)."""
        return FUNDING_NULL_RATE

    def tables(self) -> TableSet:
        """The five M2 tables: the W-ZE tables, whose funding rate is identically 0."""
        return self.zero_edge.tables()

    def manifest(self) -> WorldManifest:
        """The world's manifest: the funding construction and its zero-rate parameter block."""
        return make_manifest(
            "W-FN",
            tables_hash=self.tables().world_hash(),
            generator_parameters={
                **self.zero_edge.parameter_block(),
                "funding_rate_every_settlement": str(FUNDING_NULL_RATE),
                "settlements_per_day": str(len(SETTLEMENT_HOURS)),
                "funding_branch": "absent",
            },
            moment_vector={row.moment: row.fitted for row in self.zero_edge.fit_report()},
        )

    def campaign_gate(self) -> WorldGateReport:
        """The pre-campaign gate of this world's W-ZE realization (C5 §5.3)."""
        return world_gate_of("W-FN", self.zero_edge)

    def require_campaign_gate(self) -> WorldGateReport:
        """The hard pre-campaign gate of this world's W-ZE realization (C5 §5.3).

        Raises:
            WorldGateError: the realization is not the declared, enumerated, detected one.
        """
        return require_world_gate_of("W-FN", self.zero_edge)

    def settlement_instants(self) -> tuple[str, ...]:
        """Every settlement instant of the world (3 per day over the tape days)."""
        return tuple(
            f"{day}T{hour:02d}:00:00.000Z"
            for day in ZERO_EDGE_DAY_DATES[1:]
            for hour in SETTLEMENT_HOURS
        )

    def funding_rows(self) -> int:
        """The declared row count: instruments x settlements x days (fixture ``funding_rows``)."""
        return len(ZERO_EDGE_SYMBOLS) * len(self.settlement_instants())

    def predictable_component(self) -> Fraction:
        """The funding-rate series' best linear predictor: a constant, here exactly 0."""
        return self.rate

    def validate(self) -> None:
        """Assert the world's own structures (called by the builder and by ``make nulls``)."""
        rows = self.tables().rows("funding")
        if len(rows) != self.funding_rows():
            raise ValueError(
                f"W-FN declares {self.funding_rows()} funding rows but emitted {len(rows)}"
            )
        for row in rows:
            if Fraction(row[3]) != FUNDING_NULL_RATE:
                raise ValueError("W-FN: every settlement rate must be exactly 0")
        if len(DECISION_DAY_INDICES) != 4:
            raise ValueError("W-FN: the fixture's decision grid is four decisions")


def funding_null_world(zero_edge: ZeroEdgeWorld | None = None) -> FundingNullWorld:
    """Build the W-FN world (the W-ZE tables: its funding table already carries the zero rate)."""
    world = FundingNullWorld(zero_edge=zero_edge if zero_edge is not None else zero_edge_world())
    world.validate()
    return world
