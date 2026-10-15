"""The pre-campaign coherence gate: a campaign refuses to start on a non-enumerated world.

Design: ``specs/c5_design.md`` section 5.3 (the detection statistic and its enumerated families)
and ``specs/c6_design.md`` section 6 (the refusal boundaries). Authority: [G p.24] ("Independently
shuffling every cell destroys cross-sectional dependence"; a shuffled return panel must be
**detected as a different world**) and [G p.25] ("Run 100 independent certification campaigns per
principal null design ... so repeated runs can be assessed").

A world is admissible for a campaign only when all three of its declared conditions hold:

* **coherent** — the four declared gates G1-G4 pass against the world's own declared factor path
  (:func:`aiquant.nulls.generator.coherence_gates`), so the world matches its generator record;
* **enumerated** — the realization is a joint day permutation of its declared construction, i.e. a
  member of the enumerated draw family of :mod:`aiquant.nulls.generator` and not an un-enumerated
  variant. The two-row family's 168 undetected non-identity alternatives are exactly the kind of
  variant this refuses; families permuting three or more rows are outside the published tolerance
  (the single-row family's exact-0 tolerance is the published claim);
* **detected** — the world's single-row shuffle enumeration carries no undetected alternative
  (``ShuffleEnumeration.detection_failed`` is false), so a cell-level shuffle of this world is
  detected.

A refusal is typed (``WorldGateError.code``) and never a silent default. The two-row counts are
carried in the report as published information (they are enumerated, and they are what the fixture's
single-row scope note has to disclose): they are not the per-campaign tolerance.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from aiquant.nulls.generator import (
    ShuffleEnumeration,
    TwoRowShuffleEnumeration,
    ZeroEdgeTape,
    coherence_gates,
    coherent_day_orders,
    day_order_of,
    enumerate_single_row_shuffles,
    enumerate_two_row_shuffles,
)

__all__ = [
    "NOT_APPLICABLE_NO_TAPE",
    "SHUFFLE_DETECTION_FAILED",
    "WORLD_NOT_COHERENT",
    "WORLD_VARIANT_NOT_ENUMERATED",
    "WorldGateError",
    "WorldGateReport",
    "not_applicable",
    "require_campaign_world",
    "world_gate_report",
]

#: The world's four gates fail against its own declared generator record.
WORLD_NOT_COHERENT: Final = "WORLD_NOT_COHERENT"
#: A single-row alternative arrangement passed the gates (the published tolerance is violated).
SHUFFLE_DETECTION_FAILED: Final = "SHUFFLE_DETECTION_FAILED"
#: The realization is not a member of the enumerated draw family (an un-enumerated variant).
WORLD_VARIANT_NOT_ENUMERATED: Final = "WORLD_VARIANT_NOT_ENUMERATED"
#: The gate does not apply: the world carries no zero-edge innovation tape (a replay/scenario).
NOT_APPLICABLE_NO_TAPE: Final = "not_applicable_no_zero_edge_innovation_tape"


class WorldGateError(ValueError):
    """A world that fails the pre-campaign coherence gate, carrying the code that names the check.

    The three codes mirror the C6 refusal codes, so a refusal is greppable from the campaign path
    back to the null it refused (the ``require_campaign_error_set`` pattern of
    :mod:`aiquant.nulls.manifest`).
    """

    def __init__(self, message: str, code: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True, slots=True)
class WorldGateReport:
    """One world's pre-campaign gate outcome: the verdict, its evidence and the published counts."""

    world_id: str
    applicable: bool
    coherent: bool
    failed_gates: tuple[str, ...]
    enumerated: bool
    day_order: tuple[int, ...] | None
    family_size: int | None
    family_index: int | None
    single_row: ShuffleEnumeration | None
    two_row: TwoRowShuffleEnumeration | None
    note: str | None = None

    @property
    def detection_failed(self) -> bool:
        """Whether the single-row family's published tolerance is violated."""
        return self.single_row is not None and self.single_row.detection_failed

    @property
    def passed(self) -> bool:
        """Whether the world may start a campaign (``applicable`` worlds only)."""
        if not self.applicable:
            return False
        return self.coherent and self.enumerated and not self.detection_failed

    def to_mapping(self) -> dict[str, object]:
        """The report as plain data (``make nulls`` prints it; tests pin it)."""
        return {
            "world_id": self.world_id,
            "applicable": self.applicable,
            "coherent": self.coherent,
            "failed_gates": list(self.failed_gates),
            "enumerated": self.enumerated,
            "day_order": None if self.day_order is None else list(self.day_order),
            "family_size": self.family_size,
            "family_index": self.family_index,
            "single_row_arrangements": None
            if self.single_row is None
            else self.single_row.total_arrangements,
            "single_row_undetected_alternatives": None
            if self.single_row is None
            else self.single_row.total_undetected_alternatives,
            "two_row_arrangements": None
            if self.two_row is None
            else self.two_row.total_arrangements,
            "two_row_undetected_alternatives": None
            if self.two_row is None
            else self.two_row.total_undetected_alternatives,
            "passed": self.passed,
            "note": self.note,
        }


def not_applicable(world_id: str, note: str) -> WorldGateReport:
    """A report for a world with no zero-edge innovation tape (a replay or a scenario world)."""
    return WorldGateReport(
        world_id=world_id,
        applicable=False,
        coherent=True,
        failed_gates=(),
        enumerated=True,
        day_order=None,
        family_size=None,
        family_index=None,
        single_row=None,
        two_row=None,
        note=note,
    )


def world_gate_report(
    world_id: str,
    tape: ZeroEdgeTape,
    factor_path: Sequence[Fraction],
    *,
    base_tape: ZeroEdgeTape,
) -> WorldGateReport:
    """Evaluate the three checks of the pre-campaign gate without raising (the report form)."""
    verdict = coherence_gates(tape, factor_path)
    order: tuple[int, ...] | None = None
    try:
        order = day_order_of(base_tape, tape)
    except ValueError:  # a base with ambiguous columns: no membership claim is made
        order = None
    family = coherent_day_orders(base_tape.parameters)
    enumerated = order is not None and order in family
    single_row = enumerate_single_row_shuffles(tape, factor_path)
    two_row = enumerate_two_row_shuffles(tape, factor_path)
    return WorldGateReport(
        world_id=world_id,
        applicable=True,
        coherent=verdict.coherent,
        failed_gates=verdict.failed_gates(),
        enumerated=enumerated,
        day_order=order,
        family_size=len(family),
        family_index=None if not enumerated or order is None else family.index(order),
        single_row=single_row,
        two_row=two_row,
    )


def require_campaign_world(
    world_id: str,
    tape: ZeroEdgeTape,
    factor_path: Sequence[Fraction],
    *,
    base_tape: ZeroEdgeTape,
) -> WorldGateReport:
    """The hard pre-campaign gate: return the report, or refuse with a typed code.

    Raises:
        WorldGateError: the world is not coherent (``WORLD_NOT_COHERENT``), its realization is
            outside the enumerated family (``WORLD_VARIANT_NOT_ENUMERATED``: the two-row family's
            undetected alternatives are such variants, and families permuting three or more rows
            are outside the published tolerance), or a single-row alternative arrangement passed
            the gates (``SHUFFLE_DETECTION_FAILED``).
    """
    report = world_gate_report(world_id, tape, factor_path, base_tape=base_tape)
    if not report.coherent:
        raise WorldGateError(
            f"{world_id} fails its own coherence gates {list(report.failed_gates)} against its "
            "declared generator record; a campaign never starts on an incoherent world",
            WORLD_NOT_COHERENT,
        )
    if not report.enumerated:
        raise WorldGateError(
            f"{world_id}'s realization is not a member of the enumerated draw family of its "
            "declared construction (a joint day permutation whose tape is coherent): it is an "
            "un-enumerated variant. The two-row family's undetected alternatives and every "
            "three-or-more-row shuffle are outside the published tolerance (C5 section 5.3); a "
            "campaign refuses them rather than certifying a world whose detection claim is not "
            "enumerated",
            WORLD_VARIANT_NOT_ENUMERATED,
        )
    if report.single_row is None:  # pragma: no cover - an applicable report always carries it
        raise WorldGateError(
            f"{world_id}: the gate report carries no single-row enumeration",
            SHUFFLE_DETECTION_FAILED,
        )
    if report.detection_failed:
        raise WorldGateError(
            f"{world_id}'s single-row shuffle enumeration finds "
            f"{report.single_row.total_undetected_alternatives} undetected alternative "
            "arrangement(s); the published tolerance is the exact 0 and the campaign refuses to "
            "run on a world that is not detected",
            SHUFFLE_DETECTION_FAILED,
        )
    return report
