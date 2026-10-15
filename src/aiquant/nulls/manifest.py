"""The C5 world manifests, the principal-design set and the campaign-error exclusion.

Design: ``specs/c5_design.md`` sections 3.2 and 3.4. Authority: the fixture's ``world_index``
(``tests/fixtures/hand/c5/00_worlds.yaml``), PD38 (the four principal designs and the roles), PD45
(the generator parameters and the per-campaign seed), PD49 (the promotion event C6 computes) and
[G p.25] ("record ... generator parameters ... as part of each campaign").

The manifest is the record a campaign carries: identity, role, seed (or the reason it has none),
the holdout region (or the reason it has none), the generator parameter block, the fitted moment
vector and the world's tables hash. ``require_campaign_error_set`` is the exclusion, mechanically:
the reader that computes the [G p.25] bound walks the design set and **refuses** a row whose
``counts_toward_campaign_error`` is false, so the friction scenario can never be pooled back in.

The index declares the fixture's eight synthetic worlds **and** the real discovery panel
(``W-RD``, added by the controller's ruling on the P2 escalation E-P2-1: the real panel is a world a
campaign may run, and one the [G p.25] bound must never see — its
``counts_toward_campaign_error`` is false for the second reason, not the first).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final, Protocol

from aiquant.search.spec import SearchSpec

__all__ = [
    "DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET",
    "DESIGN_WORLD",
    "PRINCIPAL_DESIGN_IDS",
    "REAL_PANEL_WORLD_ID",
    "WORLD_IDS",
    "CampaignErrorRow",
    "CampaignErrorSetError",
    "DesignRole",
    "RuntimeSizing",
    "WorldIndexRow",
    "WorldManifest",
    "design_index",
    "make_manifest",
    "principal_design_set",
    "require_campaign_error_set",
    "runtime_sizing",
    "world_index",
]

#: The fixture's refusal label for a design set containing a non-counting row (needs ratification:
#: no code exists in the c2/c1 lists; C6 owns the campaign reader, fixture ``03`` says so).
DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET: Final = "DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET"

#: The four complete-null designs (PD38; ``specs/search_spec.yaml`` ``nulls.principal_designs``).
PRINCIPAL_DESIGN_IDS: Final[tuple[str, ...]] = ("W-ZE", "W-BL", "W-XS", "W-FN")

#: The real discovery panel's world id (the E-P2-1 ruling; not a fixture world).
REAL_PANEL_WORLD_ID: Final = "W-RD"

#: Every world this package declares: the fixture's eight synthetic worlds in the fixture's own
#: order, then the real discovery panel's row (``W-RD``; the controller's E-P2-1 ruling).
WORLD_IDS: Final[tuple[str, ...]] = (
    "W-ACC",
    "W-ZE",
    "W-BL",
    "W-XS",
    "W-PE",
    "W-LK",
    "W-FN",
    "W-FR",
    REAL_PANEL_WORLD_ID,
)


class DesignRole(StrEnum):
    """PD38's design roles (``specs/search_spec.yaml`` ``nulls.*``) plus the real panel's.

    ``REAL_DISCOVERY`` is the E-P2-1 ruling's role for :data:`REAL_PANEL_WORLD_ID`: a real-data
    discovery panel, which is neither a null design, a suite, a power curve nor a scenario. The four
    PD38 roles keep their own meaning; a reader that means "the principal null designs" reads
    :func:`principal_design_set`, never "every role but this one".
    """

    PRINCIPAL_NULL_DESIGN = "principal_null_design"
    STRUCTURAL_SUITE = "structural_suite"
    POWER_CURVE = "power_curve"
    SCENARIO_ONLY = "scenario_only"
    REAL_DISCOVERY = "real_discovery"


@dataclass(frozen=True, slots=True)
class WorldIndexRow:
    """One row of the fixture's ``world_index`` (the declared identity of a world)."""

    world_id: str
    guide_name: str
    design_role: DesignRole
    counts_toward_campaign_error: bool
    base_tape: str
    seed: int | None
    seed_null_reason: str | None
    holdout_days: tuple[str, str] | None
    holdout_null_reason: str | None


#: The world index, transcribed from ``00_worlds.yaml`` ``world_index`` and ``holds.rows``.
_INDEX: Final[tuple[WorldIndexRow, ...]] = (
    WorldIndexRow(
        world_id="W-ACC",
        guide_name="accounting_world",
        design_role=DesignRole.STRUCTURAL_SUITE,
        counts_toward_campaign_error=False,
        base_tape="c3",
        seed=None,
        seed_null_reason="deterministic_replay_no_rng",
        holdout_days=None,
        holdout_null_reason="declared_by_the_c3_and_c1_fixtures_not_redeclared_here",
    ),
    WorldIndexRow(
        world_id="W-ZE",
        guide_name="zero_edge_world",
        design_role=DesignRole.PRINCIPAL_NULL_DESIGN,
        counts_toward_campaign_error=True,
        base_tape="own_4x8",
        seed=20261012,
        seed_null_reason=None,
        holdout_days=("2026-06-08", "2026-06-09"),
        holdout_null_reason=None,
    ),
    WorldIndexRow(
        world_id="W-BL",
        guide_name="broken_link_world",
        design_role=DesignRole.PRINCIPAL_NULL_DESIGN,
        counts_toward_campaign_error=True,
        base_tape="W-ZE",
        seed=20261012,
        seed_null_reason=None,
        holdout_days=("2026-06-08", "2026-06-09"),
        holdout_null_reason=None,
    ),
    WorldIndexRow(
        world_id="W-XS",
        guide_name="cross_sectional_null",
        design_role=DesignRole.PRINCIPAL_NULL_DESIGN,
        counts_toward_campaign_error=True,
        base_tape="W-ZE",
        seed=20261012,
        seed_null_reason=None,
        holdout_days=("2026-06-08", "2026-06-09"),
        holdout_null_reason=None,
    ),
    WorldIndexRow(
        world_id="W-PE",
        guide_name="planted_edge_world",
        design_role=DesignRole.POWER_CURVE,
        counts_toward_campaign_error=False,
        base_tape="own_5x6",
        seed=20261013,
        seed_null_reason=None,
        holdout_days=("2026-07-06", "2026-07-07"),
        holdout_null_reason=None,
    ),
    WorldIndexRow(
        world_id="W-LK",
        guide_name="leakage_trap",
        design_role=DesignRole.STRUCTURAL_SUITE,
        counts_toward_campaign_error=False,
        base_tape="W-PE",
        seed=20261013,
        seed_null_reason=None,
        holdout_days=("2026-07-06", "2026-07-07"),
        holdout_null_reason=None,
    ),
    WorldIndexRow(
        world_id="W-FN",
        guide_name="funding_null",
        design_role=DesignRole.PRINCIPAL_NULL_DESIGN,
        counts_toward_campaign_error=True,
        base_tape="W-ZE",
        seed=20261012,
        seed_null_reason=None,
        holdout_days=("2026-06-08", "2026-06-09"),
        holdout_null_reason=None,
    ),
    WorldIndexRow(
        world_id="W-FR",
        guide_name="economic_friction_stress_world",
        design_role=DesignRole.SCENARIO_ONLY,
        counts_toward_campaign_error=False,
        base_tape="own_4x8_positive_carry",
        seed=20261014,
        seed_null_reason=None,
        holdout_days=None,
        holdout_null_reason="a_scenario_world_is_never_certified_and_never_sealed",
    ),
    WorldIndexRow(
        # The real discovery panel (E-P2-1 ruling). It is **runnable** (the campaign-start reader
        # refuses ``scenario_only``, and this role is not it) and it is **never pooled** into the
        # [G p.25] bound (``counts_toward_campaign_error`` is false, and the bound reader walks
        # every row). The real panel is not drawn, so it carries no seed; its holdout is the C1
        # sealed region, not a synthetic world holdout.
        world_id=REAL_PANEL_WORLD_ID,
        guide_name="real_panel",
        design_role=DesignRole.REAL_DISCOVERY,
        counts_toward_campaign_error=False,
        base_tape="pb2_pb5_pb1_locked_region",
        seed=None,
        seed_null_reason="the_real_panel_is_not_drawn",
        holdout_days=None,
        holdout_null_reason="the_real_holdout_is_the_C1_sealed_region_never_a_world_holdout",
    ),
)


#: The canonical design names of the declared worlds (the campaign-facing vocabulary): the fixture's
#: eight plus the real panel's. The C6 phases, the design decision and the exclusion reader all
#: resolve a design through :func:`design_index`, so the friction world cannot enter a campaign
#: error estimate under any spelling of its name, and neither can the real panel.
DESIGN_WORLD: Final[Mapping[str, str]] = {
    "accounting": "W-ACC",
    "zero_edge": "W-ZE",
    "broken_link": "W-BL",
    "cross_sectional": "W-XS",
    "planted_edge": "W-PE",
    "leakage": "W-LK",
    "funding": "W-FN",
    "economic_friction": "W-FR",
    "real_panel": REAL_PANEL_WORLD_ID,
}


def world_index(world_id: str) -> WorldIndexRow:
    """The declared index row of one world.

    Raises:
        KeyError: the world id is not one of the declared worlds (:data:`WORLD_IDS`).
    """
    for row in _INDEX:
        if row.world_id == world_id:
            return row
    raise KeyError(f"{world_id!r} is not one of the declared worlds {list(WORLD_IDS)}")


def design_index(design: str) -> WorldIndexRow:
    """The declared index row of a design, by canonical name, world id or guide name.

    The three spellings resolve to the same row, so a caller cannot smuggle a non-principal world
    past the exclusion reader by renaming it (the friction world resolves to ``W-FR`` under
    ``economic_friction``, ``W-FR`` and ``economic_friction_stress_world`` alike; the real panel
    resolves to ``W-RD`` under ``real_panel``, ``W-RD`` and ``real_panel``).

    Raises:
        KeyError: the design is not a declared world under any spelling.
    """
    if design in DESIGN_WORLD:
        return world_index(DESIGN_WORLD[design])
    for row in _INDEX:
        if design in (row.world_id, row.guide_name):
            return row
    raise KeyError(
        f"{design!r} is not one of the declared designs "
        f"{sorted(DESIGN_WORLD)} / world ids {list(WORLD_IDS)}"
    )


def principal_design_set() -> tuple[WorldIndexRow, ...]:
    """The four complete-null designs, in the fixture's order (PD38)."""
    return tuple(world_index(world_id) for world_id in PRINCIPAL_DESIGN_IDS)


class CampaignErrorSetError(ValueError):
    """A design set that would enter the campaign error estimate with a non-counting row."""

    code: Final = DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET


@dataclass(frozen=True, slots=True)
class WorldManifest:
    """The per-world record a campaign carries ([G p.25], PD45)."""

    world_id: str
    guide_name: str
    design_role: DesignRole
    counts_toward_campaign_error: bool
    base_tape: str
    seed: int | None
    seed_null_reason: str | None
    holdout_days: tuple[str, str] | None
    holdout_null_reason: str | None
    generator_parameters: tuple[tuple[str, str], ...]
    moment_vector: tuple[tuple[str, str], ...]
    moment_vector_null_reason: str | None
    tables_hash: str
    signal_transform: str | None = None

    def to_mapping(self) -> dict[str, object]:
        """The manifest as the mapping its canonical JSON is built from."""
        return {
            "world_id": self.world_id,
            "guide_name": self.guide_name,
            "design_role": str(self.design_role),
            "counts_toward_campaign_error": self.counts_toward_campaign_error,
            "base_tape": self.base_tape,
            "seed": self.seed,
            "seed_null_reason": self.seed_null_reason,
            "holdout_days": list(self.holdout_days) if self.holdout_days else None,
            "holdout_null_reason": self.holdout_null_reason,
            "generator_parameters": dict(self.generator_parameters),
            "moment_vector": dict(self.moment_vector),
            "moment_vector_null_reason": self.moment_vector_null_reason,
            "tables_hash": self.tables_hash,
            "signal_transform": self.signal_transform,
        }

    def canonical_json(self) -> str:
        """The manifest's canonical JSON (sorted keys, no whitespace, UTF-8 friendly)."""
        return json.dumps(
            self.to_mapping(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )

    def sha256(self) -> str:
        """The manifest hash: SHA-256 over the canonical JSON."""
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


def make_manifest(
    world_id: str,
    *,
    tables_hash: str,
    generator_parameters: Mapping[str, str],
    moment_vector: Mapping[str, str],
    moment_vector_null_reason: str | None = None,
    signal_transform: str | None = None,
) -> WorldManifest:
    """Build one world's manifest from its declared index row and its generated artefact hashes."""
    row = world_index(world_id)
    return WorldManifest(
        world_id=row.world_id,
        guide_name=row.guide_name,
        design_role=row.design_role,
        counts_toward_campaign_error=row.counts_toward_campaign_error,
        base_tape=row.base_tape,
        seed=row.seed,
        seed_null_reason=row.seed_null_reason,
        holdout_days=row.holdout_days,
        holdout_null_reason=row.holdout_null_reason,
        generator_parameters=tuple(sorted(generator_parameters.items())),
        moment_vector=tuple(sorted(moment_vector.items())),
        moment_vector_null_reason=moment_vector_null_reason,
        tables_hash=tables_hash,
        signal_transform=signal_transform,
    )


class CampaignErrorRow(Protocol):
    """The three declared fields the campaign-error exclusion reads (a manifest or an index row)."""

    @property
    def world_id(self) -> str: ...

    @property
    def design_role(self) -> DesignRole: ...

    @property
    def counts_toward_campaign_error(self) -> bool: ...


def require_campaign_error_set(
    manifests: Sequence[CampaignErrorRow],
) -> tuple[CampaignErrorRow, ...]:
    """Accept only a design set whose every row counts toward the campaign error estimate.

    The [G p.25]/PD38 bound is over the four principal null designs. This reader walks the set and
    refuses any row whose ``counts_toward_campaign_error`` is false — the accounting and leakage
    suites have no campaign error to contribute, the friction world is a scenario, and the real
    discovery panel is **not a certification design at all**, so pooling any of them in (which
    would *lower* the 0/400 bound to 0/500) is a refusal, not a note.

    Raises:
        CampaignErrorSetError: a row does not count toward the campaign error estimate.
    """
    if not manifests:
        raise CampaignErrorSetError("the campaign error estimate needs at least one design")
    refused = [
        manifest.world_id for manifest in manifests if not manifest.counts_toward_campaign_error
    ]
    if refused:
        raise CampaignErrorSetError(
            f"{DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET}: {refused} do not count toward the campaign "
            "error estimate ([G p.24, 25]; PD38): only the four principal null designs do"
        )
    non_principal = [
        manifest.world_id
        for manifest in manifests
        if manifest.design_role is not DesignRole.PRINCIPAL_NULL_DESIGN
    ]
    if non_principal:
        raise CampaignErrorSetError(
            f"{DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET}: {non_principal} are not principal null "
            "designs; the bound is decided per design and a pooled pass cannot rescue a failure"
        )
    return tuple(manifests)


@dataclass(frozen=True, slots=True)
class RuntimeSizing:
    """The S28/[G p.32] counts the runtime estimate must extrapolate to."""

    world_tape_cells_wze: int
    world_tape_cells_wpe: int
    certification_campaigns: int
    calibration_campaigns: int
    power_runs: int


def runtime_sizing(spec: SearchSpec, *, wze_cells: int = 32, wpe_cells: int = 30) -> RuntimeSizing:
    """Compute the certification/calibration/power counts from the frozen spec (never hard-coded).

    ``wze_cells``/``wpe_cells`` are the tape sizes of the two worlds (4x8 and 5x6, the fixture's
    derivation); every other count is a spec value with its own source.
    """
    designs: Any = spec.value("nulls.principal_designs")
    campaigns_per_design: Any = spec.value("nulls.campaigns_per_design")
    calibration: Any = spec.value("seeds.calibration_campaigns_per_design")
    multipliers: Any = spec.value("merne.power_grid_multipliers")
    horizons: Any = spec.value("merne.power_horizons_days")
    runs_per_cell: Any = spec.value("power.runs_per_cell")
    return RuntimeSizing(
        world_tape_cells_wze=wze_cells,
        world_tape_cells_wpe=wpe_cells,
        certification_campaigns=len(designs) * int(campaigns_per_design),
        calibration_campaigns=len(designs) * int(calibration),
        power_runs=len(multipliers) * len(horizons) * int(runs_per_cell),
    )
