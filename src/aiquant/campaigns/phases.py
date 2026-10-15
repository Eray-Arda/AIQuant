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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from aiquant.campaigns.baseline import BASELINE_NOTE
from aiquant.campaigns.bound import PerDesignDecision, decide_per_design
from aiquant.campaigns.budget import InMemoryBudget, RegistryBudget
from aiquant.campaigns.calibration import CalibrationMargin, calibration_margin
from aiquant.campaigns.critic import ScriptedCritic
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.parallel import map_declared, worker_cap
from aiquant.campaigns.power import PowerGrid, power_grid_from_spec, power_rule_from_spec
from aiquant.campaigns.power import power_cell as build_power_cell
from aiquant.campaigns.proposer import ScriptedProposer
from aiquant.campaigns.runner import (
    CampaignOutcome,
    CampaignSettings,
    require_fitted_generator,
    run_campaign,
)
from aiquant.campaigns.runtime import Extrapolation, SliceMeasurement, extrapolate
from aiquant.campaigns.seeds import CALIBRATION, CERTIFICATION, SeedManifest
from aiquant.holdout.seal import AccessContext, Region
from aiquant.nulls.gates import WorldGateError, WorldGateReport, not_applicable
from aiquant.nulls.manifest import (
    DESIGN_WORLD,
    DesignRole,
    RuntimeSizing,
    WorldManifest,
    design_index,
    runtime_sizing,
)
from aiquant.nulls.tables import TableSet
from aiquant.nulls.worlds.common import synthetic_calendar
from aiquant.nulls.worlds.planted import delta_for, planted_edge_world
from aiquant.nulls.worlds.zero_edge import drawn_zero_edge_world, zero_edge_world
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
    "drawn_site",
    "principal_sites",
    "require_principal_design",
    "run_phase",
]

CALIBRATION_PHASE: Final = "calibration"
CERTIFICATION_PHASE: Final = "certification"
POWER_PHASE: Final = "power"

#: The design names the certification recognises (the Gate C record's own enum).
DESIGN_NAMES: Final[tuple[str, ...]] = ("zero_edge", "broken_link", "cross_sectional", "funding")

#: The canonical design name of each world id (the C5 index is the single source of truth).
_CANONICAL_BY_WORLD: Final[Mapping[str, str]] = {
    world_id: design for design, world_id in DESIGN_WORLD.items()
}


def require_principal_design(design: str) -> str:
    """The canonical name of a design that may run calibration/certification campaigns.

    The exclusion is enforced **here**, at the campaign start, and not only in the nulls CLI: the
    economic-friction scenario, the accounting/leakage suites and the planted power curve resolve
    through :func:`aiquant.nulls.manifest.design_index` and are refused with the typed
    ``DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET`` (PD38; [G p.25]: the bound is over the principal null
    designs, and pooling a non-counting world in would lower it).

    Raises:
        KeyError: the design resolves to no declared world under any spelling.
        CampaignError: the design is declared but does not count toward the campaign error estimate.
    """
    row = design_index(design)
    if (
        not row.counts_toward_campaign_error
        or row.design_role is not DesignRole.PRINCIPAL_NULL_DESIGN
    ):
        raise CampaignError(
            f"the design {design!r} resolves to {row.world_id} ({row.design_role}), which does not "
            "count toward the campaign error estimate; the [G p.25]/PD38 bound is decided per "
            "principal null design and a non-principal world is refused at the campaign start",
            CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET,
        )
    return _CANONICAL_BY_WORLD[row.world_id]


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
    seed: int | None = None
    gate: WorldGateReport | None = None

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

    These are the **declared constructions** (the identity realization), used to report the family
    and as the reproducible base of the per-campaign draws; a campaign builds its own site through
    :func:`drawn_site`, so no two campaigns share one world realization ([G p.25]).

    Raises:
        KeyError: a design resolves to no declared world under any spelling.
        CampaignError: a design does not count toward the campaign error estimate.
    """
    sites: list[CampaignSite] = []
    for design in designs:
        canonical = require_principal_design(design)
        world = _declared_world(canonical, zero_edge_world())
        sites.append(
            _site(
                design=canonical,
                world=world,
                out_dir=out_dir,
                root_name=world.manifest().world_id,
                seed=None,
            )
        )
    return tuple(sites)


def _declared_world(design: str, zero_edge: Any, *, seed: int | None = None) -> Any:
    """The declared world of one principal design, on a given (possibly drawn) W-ZE realization.

    The cross-sectional null's own signal-transform seed is the campaign seed when the world is a
    per-campaign draw (its ``signal_transform_seed`` is recorded in the manifest beside the W-ZE
    draw parameters).
    """
    from aiquant.nulls.worlds.broken_link import broken_link_world
    from aiquant.nulls.worlds.cross_sectional import cross_sectional_null
    from aiquant.nulls.worlds.funding import funding_null_world

    if design == "zero_edge":
        return zero_edge
    if design == "broken_link":
        return broken_link_world(zero_edge)
    if design == "cross_sectional":
        if seed is None:
            return cross_sectional_null(zero_edge)
        return cross_sectional_null(zero_edge, seed=seed)
    if design == "funding":
        return funding_null_world(zero_edge)
    raise CampaignError(  # pragma: no cover - require_principal_design admits only these four
        f"{design!r} has no declared world builder",
        CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET,
    )


def _gate_report(world: Any) -> WorldGateReport:
    """The pre-campaign coherence gate of one world, translated into a typed C6 refusal.

    Raises:
        CampaignError: the world is not coherent, not an enumerated realization, or not detected
            (``specs/c5_design.md`` section 5.3; the C5 codes are preserved in the message).
    """
    gate: Callable[[], WorldGateReport] | None = getattr(world, "require_campaign_gate", None)
    if gate is None:
        return not_applicable(
            world.world_id,
            "the world carries no zero-edge innovation tape: the shuffle-detection family is "
            "defined on the zero-edge construction",
        )
    try:
        report: WorldGateReport = gate()
    except WorldGateError as exc:
        raise CampaignError(str(exc), CampaignRefusal(str(exc.code))) from None
    return report


def _site(
    *,
    design: str,
    world: Any,
    out_dir: Path,
    root_name: str,
    seed: int | None,
) -> CampaignSite:
    """Build one site and run the pre-campaign gate on its world before any campaign starts."""
    report = _gate_report(world)
    manifest = world.manifest()
    tables = world.tables()
    keep, decisions = _discovery_view(tables, _world_decision_days(tables), manifest.holdout_days)
    return CampaignSite(
        world_id=manifest.world_id,
        design=design,
        tables=keep,
        decisions=decisions,
        return_days=decisions,
        manifest=manifest,
        context=AccessContext.for_evaluator(
            synthetic_calendar(manifest.holdout_days), declared_region=Region.DISCOVERY
        ),
        root=out_dir / root_name,
        seed=seed,
        gate=report,
    )


def drawn_site(design: str, *, seed: int, out_dir: Path, root_name: str) -> CampaignSite:
    """One campaign's own world realization, drawn deterministically from its campaign seed.

    [G p.25] ("100 independent certification campaigns per principal null design ... so repeated
    runs can be assessed"; PD45: "the fitted vector and the per-campaign draw seed are recorded in
    every campaign manifest"): each campaign regenerates its world from ``(world_id,
    campaign_seed)`` and its site carries that seed and the gate report of the drawn realization.
    """
    canonical = require_principal_design(design)
    zero_edge = drawn_zero_edge_world(seed)
    world = _declared_world(canonical, zero_edge, seed=seed)
    return _site(design=canonical, world=world, out_dir=out_dir, root_name=root_name, seed=seed)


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
    return _site(
        design="planted_edge",
        world=world,
        out_dir=out_dir,
        root_name=(
            f"{world.manifest().world_id}-{multiplier_text.replace('/', '_')}-{horizon_days}d"
        ),
        seed=None,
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
    workers_reason: str | None = None
    sites: tuple[CampaignSite, ...] = field(default_factory=tuple)

    @property
    def execution_mode(self) -> str:
        """The mode the phase actually used: the fork pool, or serial for a declared reason."""
        return "fork_pool" if self.workers_reason is None and self.workers > 1 else "serial"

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
            "workers_mode": self.execution_mode,
            "workers_reason": self.workers_reason,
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
    campaign's record as plain data, so the parallel result equals the serial one exactly. The
    campaign's scripted critic is constructed **inside** the worker (reading C6-R15): it is a fresh
    per-campaign instance, so no verdict state crosses a campaign boundary or a process boundary.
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
        critic=ScriptedCritic(),
    )
    return outcome.record


def _run_tasks(
    tasks: Sequence[_Task], *, workers: int, registry: Any
) -> tuple[tuple[Mapping[str, Any], ...], int, str | None]:
    """Run the tasks in declared order: serially, or through the capped fork pool.

    With a registry present the run is **serial**: a worker never writes to the registry, so the
    parent records every campaign and authorizes through C1's ledger in declared order. The return
    value carries the **actual** worker count and the reason the mode was chosen, so a phase never
    reports a requested parallelism it did not use.

    Returns:
        ``(records, workers_used, mode_reason)`` with ``mode_reason`` ``None`` for the pool path.
    """
    cap = worker_cap(workers)
    if registry is None and cap > 1 and len(tasks) > 1:
        return (tuple(map_declared(_worker, tuple(tasks), workers=workers).results), cap, None)
    reason = (
        "registry_open_no_worker_touches_the_registry"
        if registry is not None
        else ("worker_cap_is_one" if cap <= 1 else "a_single_task_has_no_pool")
    )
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
            critic=ScriptedCritic(),
        )
        records.append(outcome.record)
    return (tuple(records), 1, reason)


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
    require_fitted_generator(settings.spec)
    if config.phase == POWER_PHASE:
        return _run_power_phase(config)
    if config.phase not in (CALIBRATION_PHASE, CERTIFICATION_PHASE):
        raise CampaignError(
            f"{config.phase!r} is not a campaign phase (calibration/certification/power)",
            CampaignRefusal.UNKNOWN_PHASE,
        )
    block = CALIBRATION if config.phase == CALIBRATION_PHASE else CERTIFICATION
    # design enforcement at the campaign start: every design must be a principal null design
    # (the friction scenario and the structural suites are refused here, with their own code); the
    # names are canonicalised so a design's alias and its canonical name cannot both appear
    designs = tuple(require_principal_design(design) for design in config.designs)
    if len(set(designs)) != len(designs):
        raise CampaignError(
            f"the phase declares the design(s) {list(config.designs)} more than once under their "
            "canonical names; a design has one campaign block per phase",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    tasks = _design_tasks(config, block)
    for task in tasks:
        task.site.write()
    registry = _open_registry(config)
    _record_campaigns(registry, tasks, code_commit=settings.code_commit)
    records, workers_used, workers_reason = _run_tasks(
        tasks, workers=config.workers, registry=registry
    )
    failures = _failures_per_design(records, designs)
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
            designs=designs,
            calibration_campaigns_per_design=config.campaigns_per_design,
            promotions_observed=promotions,
            declared_size=int(settings.spec.value("certification.fresh_null_campaigns_per_design")),
            parameters=settings.parameters,
            pooled_calibration_size=config.campaigns_per_design * len(designs),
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
        workers=workers_used,
        workers_reason=workers_reason,
        sites=tuple(task.site for task in tasks),
    )


def _design_tasks(config: PhaseConfig, block: str) -> tuple[_Task, ...]:
    """The campaign tasks of a design phase, in the frozen manifest's own seed order.

    Every campaign's site is **its own world realization**, drawn from the campaign's seed
    (``drawn_site``), so the [G p.25] independence claim ("100 independent certification campaigns
    per principal null design") is a property of the run and not a note about it.
    """
    tasks: list[_Task] = []
    for design in config.designs:
        canonical = require_principal_design(design)
        seeds = config.seed_manifest.seeds(block, design)
        if len(seeds) < config.campaigns_per_design:
            raise CampaignError(
                f"the frozen manifest holds {len(seeds)} {block} seeds for {design} but the "
                f"phase needs {config.campaigns_per_design}",
                CampaignRefusal.SEED_MANIFEST_MISSING,
            )
        for index, seed in enumerate(seeds[: config.campaigns_per_design], start=1):
            campaign_id = f"{design}-{block}-{index:04d}"
            site = drawn_site(
                canonical,
                seed=seed,
                out_dir=config.out_dir / config.phase,
                root_name=campaign_id,
            )
            tasks.append(
                _Task(
                    site=site,
                    campaign_id=campaign_id,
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
    records, workers_used, workers_reason = _run_tasks(
        tuple(tasks), workers=config.workers, registry=None
    )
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
        workers=workers_used,
        workers_reason=workers_reason,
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
