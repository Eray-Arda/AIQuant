"""The three campaign phases: calibration, certification and the planted power cells.

Design: ``specs/c6_design.md`` sections 8, 9, 10 and 13. Authority: PD38/PD39 (20 calibration
campaigns per design, then exactly 100 certification campaigns per design on the frozen fresh-seed
manifest), PD41 (the campaign count is never reduced; only the per-campaign evaluation ceiling may
shrink, uniformly and published), PD46/PD50 (the power grid and the cell rule) and [G p.25] (the
bound, the promotion event, "publish runtime and cost alongside error/power estimates").

A **site** is the pure description of one campaign's world: its discovery-region tables, its
decision days, its return days and its world manifest. The phases build sites, write each site's
tables **once** in the parent process (so the fork pool's workers only read), then run the campaigns
serially or through the capped pool of :mod:`aiquant.campaigns.parallel`, in the frozen order.

Nothing here reads a clock: every instant and every count is a declared value.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from aiquant.campaigns.baseline import BASELINE_NOTE
from aiquant.campaigns.bound import PerDesignDecision, decide_per_design
from aiquant.campaigns.budget import InMemoryBudget, RegistryBudget
from aiquant.campaigns.calibration import CalibrationMargin, calibration_margin
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.parallel import map_declared, worker_cap
from aiquant.campaigns.power import PowerGrid, power_grid_from_spec, power_rule_from_spec
from aiquant.campaigns.power import power_cell as build_power_cell
from aiquant.campaigns.proposer import ScriptedProposer
from aiquant.campaigns.runner import CampaignOutcome, CampaignSettings, run_campaign
from aiquant.campaigns.runtime import Extrapolation, SliceMeasurement, extrapolate
from aiquant.campaigns.seeds import CALIBRATION, CERTIFICATION, SeedManifest
from aiquant.holdout.seal import AccessContext, Region
from aiquant.nulls.manifest import RuntimeSizing, WorldManifest, runtime_sizing
from aiquant.nulls.tables import TableSet
from aiquant.nulls.worlds.common import synthetic_calendar
from aiquant.nulls.worlds.planted import delta_for, planted_edge_world
from aiquant.search.eval.world import WorldTables, load_world_tables
from aiquant.search.spec import SearchSpec

__all__ = [
    "CALIBRATION_PHASE",
    "CERTIFICATION_PHASE",
    "DESIGN_NAMES",
    "DESIGN_WORLD",
    "POWER_PHASE",
    "CampaignSite",
    "PhaseConfig",
    "PhaseResult",
    "principal_sites",
    "run_phase",
]

CALIBRATION_PHASE: Final = "calibration"
CERTIFICATION_PHASE: Final = "certification"
POWER_PHASE: Final = "power"

#: The design -> world mapping (the C5 fixture's own identity: ``guide_name`` per world id).
DESIGN_WORLD: Final[Mapping[str, str]] = {
    "zero_edge": "W-ZE",
    "broken_link": "W-BL",
    "cross_sectional": "W-XS",
    "funding": "W-FN",
}

#: The design names the certification recognises (the Gate C record's own enum).
DESIGN_NAMES: Final[tuple[str, ...]] = ("zero_edge", "broken_link", "cross_sectional", "funding")


@dataclass(frozen=True, slots=True)
class CampaignSite:
    """One campaign's declared world: the discovery-region tables, its calendar and its manifest."""

    world_id: str
    design: str
    tables: TableSet
    decisions: tuple[str, ...]
    return_days: tuple[str, ...]
    manifest: WorldManifest
    context: AccessContext
    root: Path

    def write(self) -> None:
        """Write the discovery-region tables (once, in the parent, before any worker reads)."""
        self.tables.write(self.root)

    def world(self) -> WorldTables:
        """Load the written tables through the region-gated reader (no write: read-only)."""
        return load_world_tables(self.root, context=self.context)


def _world_decision_days(tables: TableSet) -> tuple[str, ...]:
    """A world's declared decision days: the distinct dates of its membership ledger, in order.

    The ledger is the PB2 gate's published output (PD45), so the decision grid is read from the
    world's own contract rather than from a second, world-class-specific attribute.
    """
    seen: dict[str, None] = {}
    for row in tables.rows("universe_member"):
        seen.setdefault(row[1][:10], None)
    return tuple(seen)


def _discovery_view(
    tables: TableSet, decisions: tuple[str, ...], holdout: tuple[str, str] | None
) -> tuple[TableSet, tuple[str, ...]]:
    """The discovery-region rows and decisions of a world (its synthetic holdout is excluded)."""
    if holdout is None:
        return (tables, decisions)
    inside = tuple(day for day in decisions if day < holdout[0])
    keep = frozenset(
        day for day in {row[3] for row in tables.rows("bars_daily")} if day < holdout[0]
    )
    return (tables.restrict_to_days(keep), inside)


def principal_sites(designs: Sequence[str], *, out_dir: Path) -> tuple[CampaignSite, ...]:
    """The principal null designs' sites, in the frozen design order (PD38).

    Each site holds only its **discovery-region** rows: the world's own synthetic holdout is
    excluded by the region gate (PD51), so a campaign can never read it.

    Raises:
        KeyError: a design is not one of the four principal designs.
    """
    from aiquant.nulls.worlds.broken_link import broken_link_world
    from aiquant.nulls.worlds.cross_sectional import cross_sectional_null
    from aiquant.nulls.worlds.funding import funding_null_world
    from aiquant.nulls.worlds.zero_edge import zero_edge_world

    zero_edge = zero_edge_world()
    built: dict[str, Any] = {
        "zero_edge": zero_edge,
        "broken_link": broken_link_world(zero_edge),
        "cross_sectional": cross_sectional_null(zero_edge),
        "funding": funding_null_world(zero_edge),
    }
    sites: list[CampaignSite] = []
    for design in designs:
        if design not in built:
            raise KeyError(f"{design!r} is not one of the principal designs {DESIGN_NAMES}")
        world = built[design]
        manifest = world.manifest()
        tables = world.tables()
        keep, decisions = _discovery_view(
            tables, _world_decision_days(tables), manifest.holdout_days
        )
        sites.append(
            CampaignSite(
                world_id=manifest.world_id,
                design=design,
                tables=keep,
                decisions=decisions,
                return_days=decisions,
                manifest=manifest,
                context=AccessContext.for_evaluator(
                    synthetic_calendar(manifest.holdout_days), declared_region=Region.DISCOVERY
                ),
                root=out_dir / manifest.world_id,
            )
        )
    return tuple(sites)


def planted_site(
    *,
    multiplier_text: str,
    merne: Fraction,
    horizon_days: int,
    out_dir: Path,
) -> CampaignSite:
    """One planted-edge site for a power cell (PD46/PD50; reading C6-R9)."""
    multiplier = Fraction(multiplier_text)
    world = planted_edge_world(
        delta_for(multiplier, merne),
        multiplier=multiplier,
        merne=merne,
        plant_horizon_days=horizon_days,
    )
    manifest = world.manifest()
    keep, decisions = _discovery_view(
        world.tables(), _world_decision_days(world.tables()), manifest.holdout_days
    )
    return CampaignSite(
        world_id=manifest.world_id,
        design="planted_edge",
        tables=keep,
        decisions=decisions,
        return_days=decisions,
        manifest=manifest,
        context=AccessContext.for_evaluator(
            synthetic_calendar(manifest.holdout_days), declared_region=Region.DISCOVERY
        ),
        root=out_dir / f"{manifest.world_id}-{multiplier_text.replace('/', '_')}-{horizon_days}d",
    )


@dataclass(frozen=True, slots=True)
class PhaseConfig:
    """One phase run's declared configuration (no count is invented at the call site)."""

    settings: CampaignSettings
    phase: str
    seed_manifest: SeedManifest
    designs: tuple[str, ...]
    out_dir: Path
    campaigns_per_design: int
    power_runs_per_cell: int
    merne: Fraction | None = None
    workers: int = 1
    scale: str = "frozen"
    slice_measurement: SliceMeasurement | None = None
    registry_path: Path | None = None


@dataclass(frozen=True, slots=True)
class PhaseResult:
    """One phase's result: the records, the aggregates, the bound/margin/power and the digest."""

    phase: str
    scale: str
    records: tuple[Mapping[str, Any], ...]
    campaigns_per_design: int
    failures_per_design: Mapping[str, int]
    campaigns_reaching_primary_test: int
    promotions: int
    campaign_events: int
    decision: PerDesignDecision | None
    margin: CalibrationMargin | None
    power: PowerGrid | None
    extrapolation: Extrapolation | None
    workers: int
    sites: tuple[CampaignSite, ...] = field(default_factory=tuple)

    def digest(self) -> str:
        """SHA-256 over the records' canonical JSON (two runs must agree, byte for byte)."""
        text = json.dumps(
            list(self.records), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def records_json(self) -> str:
        """The records as canonical JSON (the CLI's own artefact)."""
        return json.dumps(list(self.records), sort_keys=True, indent=2, ensure_ascii=False)

    def to_mapping(self) -> dict[str, Any]:
        """The phase's machine-readable summary (the CLI prints its digest)."""
        return {
            "phase": self.phase,
            "scale": self.scale,
            "campaigns_per_design": self.campaigns_per_design,
            "campaigns": len(self.records),
            "failures_per_design": dict(self.failures_per_design),
            "campaigns_reaching_primary_test": self.campaigns_reaching_primary_test,
            "promotions": self.promotions,
            "campaign_error_events": self.campaign_events,
            "workers": self.workers,
            "records_sha256": self.digest(),
            "decision": None if self.decision is None else self.decision.to_record(),
            "calibration_margin": None if self.margin is None else self.margin.to_record(),
            "power": None if self.power is None else self.power.to_record(),
            "power_floor_context": None if self.power is None else self.power.floor_context(),
            "runtime_and_cost": None
            if self.extrapolation is None
            else self.extrapolation.to_mapping(),
            "baseline_note": BASELINE_NOTE,
        }


@dataclass(frozen=True, slots=True)
class _Task:
    """One campaign to run: its site, its identity and its seed (picklable, plain data)."""

    site: CampaignSite
    campaign_id: str
    seed: int
    block: str
    settings: CampaignSettings
    seed_manifest: SeedManifest


def _worker(task: _Task) -> Mapping[str, Any]:
    """The module-level pool worker: one campaign, no registry, no shared handle.

    The worker writes nothing (its site's tables were written by the parent) and returns the
    campaign's record as plain data, so the parallel result equals the serial one exactly.
    """
    outcome: CampaignOutcome = run_campaign(
        settings=task.settings,
        campaign_id=task.campaign_id,
        seed=task.seed,
        expected_block=task.block,
        design=task.site.design,
        world=task.site.world(),
        manifest=task.site.manifest,
        world_root=task.site.root,
        decisions=task.site.decisions,
        return_days=task.site.return_days,
        proposer=ScriptedProposer(),
        budget=InMemoryBudget(ceiling=task.settings.unique_evaluations_max),
        seed_manifest=task.seed_manifest,
    )
    return outcome.record


def _run_tasks(
    tasks: Sequence[_Task], *, workers: int, registry: Any
) -> tuple[Mapping[str, Any], ...]:
    """Run the tasks in declared order: serially, or through the capped fork pool.

    With a registry present the run is **serial**: a worker never writes to the registry, so the
    parent records every campaign and authorizes through C1's ledger in declared order.
    """
    if registry is None and worker_cap(workers) > 1 and len(tasks) > 1:
        return tuple(map_declared(_worker, tuple(tasks), workers=workers).results)
    records: list[Mapping[str, Any]] = []
    for task in tasks:
        outcome = run_campaign(
            settings=task.settings,
            campaign_id=task.campaign_id,
            seed=task.seed,
            expected_block=task.block,
            design=task.site.design,
            world=task.site.world(),
            manifest=task.site.manifest,
            world_root=task.site.root,
            decisions=task.site.decisions,
            return_days=task.site.return_days,
            proposer=ScriptedProposer(),
            budget=_budget_for(task, registry),
            seed_manifest=task.seed_manifest,
        )
        records.append(outcome.record)
    return tuple(records)


def _budget_for(task: _Task, registry: Any) -> Any:
    """C1's ledger for a recorded campaign, the pure counter otherwise (both read the spec)."""
    if registry is None:
        return InMemoryBudget(ceiling=task.settings.unique_evaluations_max)
    return RegistryBudget.open(registry, task.campaign_id, task.settings.spec)


def _open_registry(config: PhaseConfig) -> Any:
    """Open the registry when the run records its attempts."""
    if config.registry_path is None:
        return None
    from aiquant.registry.sqlite_events import Registry

    return Registry(config.registry_path)


def _record_campaigns(registry: Any, tasks: Sequence[_Task], *, code_commit: str) -> None:
    """Create the campaign rows before any of their attempts (C1's append-only event log)."""
    if registry is None:
        return
    from aiquant.registry.trials import record_campaign

    for task in tasks:
        record_campaign(registry, campaign_id=task.campaign_id, code_commit=code_commit)


def run_phase(config: PhaseConfig) -> PhaseResult:
    """Run one phase: calibration, certification or the power cells.

    Raises:
        CampaignError: any refusal of ``specs/c6_design.md`` §6 (``SPEC_NOT_FROZEN``,
            ``PARTITION_NOT_LOCKED``, ``DRAW_PROCEDURE_MISSING``, ``SEED_MANIFEST_MISSING``,
            ``MERNE_NOT_FROZEN`` for a power phase without a measured value).
    """
    settings = config.settings
    settings.require_frozen()
    if config.phase == POWER_PHASE:
        return _run_power_phase(config)
    if config.phase not in (CALIBRATION_PHASE, CERTIFICATION_PHASE):
        raise CampaignError(
            f"{config.phase!r} is not a campaign phase (calibration/certification/power)",
            CampaignRefusal.UNKNOWN_PHASE,
        )
    block = CALIBRATION if config.phase == CALIBRATION_PHASE else CERTIFICATION
    sites = principal_sites(config.designs, out_dir=config.out_dir / config.phase)
    for site in sites:
        site.write()
    tasks = _design_tasks(config, sites, block)
    registry = _open_registry(config)
    _record_campaigns(registry, tasks, code_commit=settings.code_commit)
    records = _run_tasks(tasks, workers=config.workers, registry=registry)
    failures = _failures_per_design(records, config.designs)
    reaching = sum(1 for record in records if record["reached_primary_test"])
    promotions = sum(int(record["promotion"]["R_b"]) for record in records)
    events = sum(int(record["promotion"]["I_b"]) for record in records)
    decision = (
        decide_per_design(failures, config.campaigns_per_design, parameters=settings.parameters)
        if config.phase == CERTIFICATION_PHASE
        else None
    )
    margin = (
        calibration_margin(
            designs=config.designs,
            calibration_campaigns_per_design=config.campaigns_per_design,
            promotions_observed=promotions,
            declared_size=int(settings.spec.value("certification.fresh_null_campaigns_per_design")),
            parameters=settings.parameters,
            pooled_calibration_size=config.campaigns_per_design * len(config.designs),
        )
        if config.phase == CALIBRATION_PHASE
        else None
    )
    return PhaseResult(
        phase=config.phase,
        scale=config.scale,
        records=records,
        campaigns_per_design=config.campaigns_per_design,
        failures_per_design=failures,
        campaigns_reaching_primary_test=reaching,
        promotions=promotions,
        campaign_events=events,
        decision=decision,
        margin=margin,
        power=None,
        extrapolation=_extrapolation(settings.spec, config),
        workers=worker_cap(config.workers),
        sites=sites,
    )


def _design_tasks(
    config: PhaseConfig, sites: Sequence[CampaignSite], block: str
) -> tuple[_Task, ...]:
    """The campaign tasks of a design phase, in the frozen manifest's own seed order."""
    tasks: list[_Task] = []
    for site in sites:
        seeds = config.seed_manifest.seeds(block, site.design)
        if len(seeds) < config.campaigns_per_design:
            raise CampaignError(
                f"the frozen manifest holds {len(seeds)} {block} seeds for {site.design} but the "
                f"phase needs {config.campaigns_per_design}",
                CampaignRefusal.SEED_MANIFEST_MISSING,
            )
        for index, seed in enumerate(seeds[: config.campaigns_per_design], start=1):
            tasks.append(
                _Task(
                    site=site,
                    campaign_id=f"{site.design}-{block}-{index:04d}",
                    seed=seed,
                    block=block,
                    settings=config.settings,
                    seed_manifest=config.seed_manifest,
                )
            )
    return tuple(tasks)


def _failures_per_design(
    records: Sequence[Mapping[str, Any]], designs: Sequence[str]
) -> dict[str, int]:
    """The per-design ``I_b`` counts (PD49: a campaign that promoted at least one candidate)."""
    counts = dict.fromkeys(designs, 0)
    for record in records:
        design = str(record["design"])
        if design in counts and record["promotion"]["I_b"] == 1:
            counts[design] += 1
    return counts


def _extrapolation(spec: SearchSpec, config: PhaseConfig) -> Extrapolation | None:
    """The [G p.33] estimate, when a slice measurement is declared (never invented)."""
    if config.slice_measurement is None:
        return None
    sizing: RuntimeSizing = runtime_sizing(spec, wze_cells=32, wpe_cells=30)
    return extrapolate(
        sizing,
        config.slice_measurement,
        unique_evaluations_max=int(spec.value("search.unique_evaluations_max")),
    )


def _merne_value(spec: SearchSpec) -> Fraction:
    """The measured MERNE value (C0b; PD46).

    Raises:
        CampaignError: the leaf is unresolved (``MERNE_NOT_FROZEN``): the power grid is never sized
            against an invented effect.
    """
    try:
        value = spec.value("merne.merne_value")
    except KeyError:
        raise CampaignError(
            "merne.merne_value carries no value (C0B-MEASURED): the power grid is sized against "
            "the measured effect and never against an invented one (PD46)",
            CampaignRefusal.MERNE_NOT_FROZEN,
        ) from None
    return Fraction(str(value))


def _run_power_phase(config: PhaseConfig) -> PhaseResult:
    """The planted power cells: one campaign per run, the declared variant chosen by the seed."""
    settings = config.settings
    merne = config.merne if config.merne is not None else _merne_value(settings.spec)
    multipliers: Sequence[Any] = settings.spec.value("merne.power_grid_multipliers")
    horizons: Sequence[Any] = settings.spec.value("merne.power_horizons_days")
    power_design = _power_design_of(config.seed_manifest)
    seeds = config.seed_manifest.seeds(CERTIFICATION, power_design)
    if len(seeds) < config.power_runs_per_cell:
        raise CampaignError(
            f"the frozen manifest holds {len(seeds)} power seeds for {power_design} but the phase "
            f"needs {config.power_runs_per_cell}",
            CampaignRefusal.SEED_MANIFEST_MISSING,
        )
    tasks: list[_Task] = []
    sites: list[CampaignSite] = []
    for multiplier in multipliers:
        multiplier_text = str(multiplier)
        for horizon in horizons:
            horizon_days = int(horizon)
            site = planted_site(
                multiplier_text=multiplier_text,
                merne=merne,
                horizon_days=horizon_days,
                out_dir=config.out_dir / POWER_PHASE,
            )
            site.write()
            sites.append(site)
            tasks.extend(
                _Task(
                    site=site,
                    campaign_id=f"planted-{multiplier_text}-{horizon_days}d-{index:04d}",
                    seed=seeds[index],
                    block=CERTIFICATION,
                    settings=settings,
                    seed_manifest=config.seed_manifest,
                )
                for index in range(config.power_runs_per_cell)
            )
    records = _run_tasks(tuple(tasks), workers=config.workers, registry=None)
    recovered: dict[tuple[str, int], int] = {}
    for task, record in zip(tasks, records, strict=True):
        multiplier_text = task.campaign_id.split("-")[1]
        horizon_days = int(task.campaign_id.split("-")[2].removesuffix("d"))
        key = (multiplier_text, horizon_days)
        if record["promotion"]["R_b"]:
            recovered[key] = recovered.get(key, 0) + 1
        recovered.setdefault(key, recovered.get(key, 0))
    grid = _power_grid(settings.spec, recovered, config.power_runs_per_cell)
    reaching = sum(1 for record in records if record["reached_primary_test"])
    promotions = sum(int(record["promotion"]["R_b"]) for record in records)
    return PhaseResult(
        phase=POWER_PHASE,
        scale=config.scale,
        records=records,
        campaigns_per_design=config.power_runs_per_cell,
        failures_per_design={"planted_edge": promotions},
        campaigns_reaching_primary_test=reaching,
        promotions=promotions,
        campaign_events=sum(int(record["promotion"]["I_b"]) for record in records),
        decision=None,
        margin=None,
        power=grid,
        extrapolation=_extrapolation(settings.spec, config),
        workers=worker_cap(config.workers),
        sites=tuple(sites),
    )


def _power_design_of(manifest: SeedManifest) -> str:
    """The manifest design whose certification block seeds the power runs (declared order)."""
    for design in ("planted_edge", *manifest.designs):
        if design in manifest.designs:
            return design
    raise CampaignError(
        "the frozen manifest declares no design for the power seeds",
        CampaignRefusal.SEED_MANIFEST_MISSING,
    )


def _power_grid(
    spec: SearchSpec, recovered: Mapping[tuple[str, int], int], runs_per_cell: int
) -> PowerGrid:
    """The grid at the run's declared per-cell count (the spec's count in a frozen run)."""
    declared = int(spec.value("power.runs_per_cell"))
    if runs_per_cell >= declared:
        return power_grid_from_spec(spec, recovered)
    rule = power_rule_from_spec(spec)
    cells = tuple(
        build_power_cell(text, int(horizon), count, runs_per_cell, rule=rule)
        for (text, horizon), count in recovered.items()
    )
    return PowerGrid(
        cells=cells, rule=rule, runs_per_cell=runs_per_cell, ci_method="clopper_pearson"
    )
