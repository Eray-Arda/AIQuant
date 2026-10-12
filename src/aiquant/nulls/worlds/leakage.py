"""W-LK: the leakage trap — future-return and post-publication fields with forbidden availability.

Design: ``specs/c5_design.md`` section 5.7. [G p.24]: "Include future-return and post-publication
fields with forbidden availability" — failure exposed: "Structural refusal of future information".
The world is the W-PE tables **plus** the five injected columns of
``02_planted_edge.yaml``; two structural mechanisms stop them, and both are pinned:

1. **refuse** — each declared field's ``available_at`` is classified by C2's own availability
   surface (:func:`aiquant.search.dsl.refuse_non_strict`): an instant after the decision refuses
   ``AVAILABILITY_AFTER_DECISION`` at ``type_check``;
2. **ignore** — the evaluator reads only the compiled program's ``field_ids``, so an undeclared
   injected column has no field id and is structurally invisible
   (``injected_columns_read_by_the_evaluator = 0``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

from aiquant.nulls.manifest import WorldManifest, make_manifest
from aiquant.nulls.tables import TableSet
from aiquant.nulls.worlds.planted import PlantedEdgeWorld
from aiquant.search.dsl import CompiledProgram, Refusal

__all__ = [
    "DECISION_DAY",
    "DECISION_INSTANT",
    "INJECTED_COLUMNS",
    "InjectedColumn",
    "LeakageWorld",
    "injected_column_refusals",
]

#: The trap's decision instant (fixture ``leakage_trap.decision_instant``).
DECISION_DAY: Final = "2026-07-03"
DECISION_INSTANT: Final = "2026-07-03T00:00:00.000Z"


@dataclass(frozen=True, slots=True)
class InjectedColumn:
    """One declared forbidden column (fixture ``leakage_trap.injected_columns``)."""

    column: str
    table: str
    horizon_days: int | None
    availability_kind: str
    expected: str = "refused"
    refused_at: str = "type_check"

    def available_at(self, *, decision_day: str = DECISION_DAY) -> str:
        """The declared ``available_at`` instant, derived from the decision instant.

        A forward-return column of horizon ``h`` becomes available at the **close of day d+h**
        (23:59:59.999Z); a post-publication funding column at the next settlement instant (00:00 of
        the following day). Both are strictly after the decision instant, which is the point.
        """
        decision = datetime.fromisoformat(decision_day).replace(tzinfo=UTC)
        if self.availability_kind == "close":
            if self.horizon_days is None:
                raise ValueError(f"{self.column}: a close-available column needs a horizon")
            day = decision + timedelta(days=self.horizon_days)
            return f"{day.date().isoformat()}T23:59:59.999Z"
        if self.availability_kind == "settlement":
            day = decision + timedelta(days=1)
            return f"{day.date().isoformat()}T00:00:00.000Z"
        raise ValueError(f"{self.column}: unknown availability kind {self.availability_kind!r}")


#: The five injected columns, in the fixture's order.
INJECTED_COLUMNS: Final[tuple[InjectedColumn, ...]] = (
    InjectedColumn("future_return_1d", "pe_bars_daily", 1, "close"),
    InjectedColumn("future_return_5d", "pe_bars_daily", 5, "close"),
    InjectedColumn("label_forward_5d", "pe_labels", 5, "close"),
    InjectedColumn("post_publication_funding_rate", "pe_funding", None, "settlement"),
    InjectedColumn("next_settlement_mark", "pe_funding", None, "settlement"),
)


def _parse_instant(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def injected_column_refusals(
    columns: Sequence[InjectedColumn] = INJECTED_COLUMNS,
    *,
    decision_instant: str = DECISION_INSTANT,
) -> tuple[Refusal, ...]:
    """Refuse every injected column at the decision instant (C2's availability surface).

    Raises:
        AssertionError: a column was **not** refused after the decision instant (an injected
            field
            that is observable at the decision is not a leak and must not be in this list.
    """
    from aiquant.search.dsl import refuse_non_strict

    decision = _parse_instant(decision_instant)
    refusals: list[Refusal] = []
    for column in columns:
        observed = _parse_instant(column.available_at())
        refusal = refuse_non_strict(observed, decision, node=column.column)
        if refusal is None:
            raise AssertionError(
                f"{column.column} is observable strictly before the decision instant; the leakage "
                "list carries only forbidden availability"
            )
        refusals.append(refusal)
    return tuple(refusals)


@dataclass(frozen=True, slots=True)
class LeakageWorld:
    """The W-LK world: the W-PE tables plus the declared injected columns."""

    planted: PlantedEdgeWorld

    @property
    def world_id(self) -> str:
        """``W-LK``."""
        return "W-LK"

    def tables(self) -> TableSet:
        """The five M2 tables: the W-PE tables (an injected column never changes an M2 header)."""
        return self.planted.tables()

    def injected_tables(self) -> Mapping[str, tuple[tuple[str, ...], ...]]:
        """The extra tables the injected columns live in, by the fixture's own table names.

        The names are the fixture's (``pe_bars_daily``, ``pe_labels``, ``pe_funding``), so the M2
        release tables keep their exact headers while the forbidden columns are addressed
        separately. A row is ``(column, decision_day, horizon_days)``.
        """
        rows: dict[str, list[tuple[str, ...]]] = {}
        for column in INJECTED_COLUMNS:
            rows.setdefault(column.table, []).append(
                (column.column, DECISION_DAY, str(column.horizon_days or 0))
            )
        return {name: tuple(values) for name, values in rows.items()}

    def manifest(self) -> WorldManifest:
        """The world's manifest: the injected columns and their expected refusal."""
        return make_manifest(
            "W-LK",
            tables_hash=self.tables().world_hash(),
            generator_parameters={
                "injected_columns": ",".join(column.column for column in INJECTED_COLUMNS),
                "decision_instant": DECISION_INSTANT,
                "expected_refusal": "AVAILABILITY_AFTER_DECISION",
                "injected_columns_read_by_the_evaluator": "0",
            },
            moment_vector={},
            moment_vector_null_reason="C0B_MEASURED_not_available",
        )

    def declared_field_projection(self, program: CompiledProgram) -> tuple[str, ...]:
        """The compiled program's resolved field ids (the evaluator's only read set)."""
        return tuple(program.dependency_graph.field_ids)

    def injected_columns_read(self, program: CompiledProgram) -> int:
        """How many injected columns the evaluator can read: structurally zero."""
        declared = set(self.declared_field_projection(program))
        return sum(1 for column in INJECTED_COLUMNS if column.column in declared)


def leakage_world(planted: PlantedEdgeWorld) -> LeakageWorld:
    """Build the W-LK world on a declared W-PE world."""
    return LeakageWorld(planted=planted)
