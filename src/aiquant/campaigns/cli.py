"""``make calibrate`` and ``make gate-c``: the C6 command-line entries.

Design: ``specs/c6_design.md`` sections 6, 9 and 13.

``calibrate`` runs one campaign phase (``--phase calibration|certification|power``, the default
``calibration`` — D146: a bare ``make calibrate`` must never launch a 100-per-design certification)
over the C5 worlds and writes the per-campaign records; ``gate-c`` runs the calibration and
certification phases plus the power cells and writes the Gate C record into ``reports/gate_c/``.

Two modes:

* the **frozen** mode (the default) requires ``aiquant.search.spec.FROZEN_STATUS`` (``FROZEN_v4``
  today), the locked partition, the frozen seed draw procedure and the measured MERNE, runs the
  spec's own counts and writes ``reports/gate_c/``. It refuses while the spec is ``DRAFT_v1`` -
  which is correct today.
* the **fixture** mode (``--fixture-scale``, the D46 pattern) runs the *same* code on the fixture
  worlds with **declared** counts, writes into ``--out-dir`` (never ``reports/gate_c/``) and records
  the declared counts in the record and the manifest; the Gate C record is validated against the
  schema with the two count constants replaced by the declared ones, and the substitution is written
  into ``manifest.json`` and printed. A fixture-scale run is not the [G p.25] certification, and it
  never overwrites the committed record.

Both modes are deterministic: two runs on identical inputs write identical bytes, which is what the
two-run determinism tests assert.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.gate_c import GateCInputs, build_record, open_exceptions, write_record
from aiquant.campaigns.phases import (
    CALIBRATION_PHASE,
    CERTIFICATION_PHASE,
    POWER_PHASE,
    PhaseConfig,
    PhaseResult,
    run_phase,
)
from aiquant.campaigns.runner import CampaignSettings, require_fitted_generator
from aiquant.campaigns.runtime import SliceMeasurement
from aiquant.campaigns.seeds import (
    FrozenManifestIdentity,
    SeedManifest,
    draw_manifest,
    frozen_manifest_identity,
    require_manifest_identity,
    seed_blocks_from_spec,
)
from aiquant.gates.jsonschema_lite import SchemaError, load_schema
from aiquant.runs.errors import RunnerError
from aiquant.search.dsl import load_limits
from aiquant.search.spec import FROZEN_STATUS, load_search_spec
from aiquant.search.stats.spec import load_c4_parameters

__all__ = ["EXIT_FAILED", "EXIT_INPUT_MISSING", "EXIT_OK", "EXIT_REFUSED", "main"]

EXIT_OK: int = 0
EXIT_FAILED: int = 1
EXIT_INPUT_MISSING: int = 2
EXIT_REFUSED: int = 3

_REPO: Path = Path(__file__).resolve().parents[3]
_SPEC: Path = _REPO / "specs" / "search_spec.yaml"
_SCHEMA: Path = _REPO / "reports" / "gate_c" / "record_schema.json"
_FIXTURE_OUT: Path = _REPO / "data" / "reports" / "campaigns"
_FIXTURE_GATE_C_OUT: Path = _REPO / "data" / "reports" / "gate_c_fixture"

#: The [G p.33] Days-9-10 slice the estimate is extrapolated from, until a real slice is measured.
_DECLARED_SLICE: SliceMeasurement = SliceMeasurement(
    campaigns_measured=1, evaluations_in_the_campaign=16, wall_clock_seconds=Decimal(48)
)

#: The spec leaf each phase's campaign count comes from when the CLI declares no override (PD39,
#: PD41; [G p.25, 35]): the calibration phase runs the 20 calibration campaigns per design and the
#: certification phase the 100 fresh-null certification campaigns, each drawn from its own block of
#: the frozen manifest. The power phase counts its runs by ``power.runs_per_cell`` (PD50) and never
#: by this leaf, so its entry only names the count the phase's configuration carries.
_CAMPAIGNS_PER_DESIGN_PATH: Final[Mapping[str, str]] = {
    CALIBRATION_PHASE: "seeds.calibration_campaigns_per_design",
    CERTIFICATION_PHASE: "nulls.campaigns_per_design",
    POWER_PHASE: "nulls.campaigns_per_design",
}


def _settings(
    spec_path: Path, *, scale: str, allow_dirty: bool, repo_root: Path
) -> CampaignSettings:
    """The frozen settings: the spec and its gates first, the code commit resolved from git last.

    The order matters: a DRAFT spec refuses before git is consulted (the freeze gate is the first
    boundary of ``specs/c6_design.md`` §6), and the commit is resolved by
    ``aiquant.runs.provenance`` - never invented, and never a placeholder.
    """
    from aiquant.runs.provenance import code_commit

    spec = load_search_spec(spec_path)
    try:
        recorded_path = str(spec_path.relative_to(repo_root))
    except ValueError:  # a declared fixture spec outside the tree: record the path as given
        recorded_path = str(spec_path)
    settings = CampaignSettings.from_spec(
        spec,
        spec_path=recorded_path,
        code_commit="",  # filled below, after the freeze gate
        limits=load_limits(spec_path),
        parameters=load_c4_parameters(spec_path),
        scale=scale,
    )
    settings.require_frozen()
    require_fitted_generator(spec)
    return replace(settings, code_commit=code_commit(repo_root, allow_dirty=allow_dirty))


def _campaigns_per_design(args: argparse.Namespace, settings: CampaignSettings, phase: str) -> int:
    """The phase's declared campaign count: the CLI override, else the phase's own spec leaf.

    One count for every phase is the defect the 0C certification refused on: the calibration phase
    was asked for the certification count (``nulls.campaigns_per_design`` = 100) while its block of
    the frozen manifest holds ``seeds.calibration_campaigns_per_design`` = 20 seeds (PD39), so
    ``run_phase`` refused with ``SEED_MANIFEST_MISSING`` before drawing a single world.

    Raises:
        CampaignError: the phase is not a campaign phase (``UNKNOWN_PHASE``).
    """
    if args.campaigns_per_design is not None:
        return int(args.campaigns_per_design)
    try:
        path = _CAMPAIGNS_PER_DESIGN_PATH[phase]
    except KeyError:
        raise CampaignError(
            f"{phase!r} is not a campaign phase (calibration/certification/power)",
            CampaignRefusal.UNKNOWN_PHASE,
        ) from None
    return int(settings.spec.value(path))


def _phase_config(
    args: argparse.Namespace,
    settings: CampaignSettings,
    seed_manifest: SeedManifest,
    *,
    phase: str,
) -> PhaseConfig:
    """One phase's configuration, with the counts the mode declares."""
    campaigns_per_design = _campaigns_per_design(args, settings, phase)
    power_runs = (
        int(settings.spec.value("power.runs_per_cell"))
        if args.power_runs_per_cell is None
        else args.power_runs_per_cell
    )
    return PhaseConfig(
        settings=settings,
        phase=phase,
        seed_manifest=seed_manifest,
        designs=tuple(args.worlds) if args.worlds else _principal_designs(settings),
        out_dir=Path(args.out_dir),
        campaigns_per_design=campaigns_per_design,
        power_runs_per_cell=power_runs,
        workers=args.workers,
        scale=settings.scale,
        slice_measurement=None if args.no_extrapolation else _DECLARED_SLICE,
        registry_path=Path(args.registry) if args.registry else None,
    )


def _principal_designs(settings: CampaignSettings) -> tuple[str, ...]:
    """The spec's four principal design names (PD38)."""
    designs: Any = settings.spec.value("nulls.principal_designs")
    return tuple(str(design) for design in designs)


def _is_the_pinned_manifest(manifest: SeedManifest, identity: FrozenManifestIdentity) -> bool:
    """Whether the drawn manifest **is** the frozen one (id, freeze instant, canonical digest)."""
    return (
        manifest.manifest_id == identity.manifest_id
        and manifest.frozen_at == identity.frozen_at
        and manifest.sha256() == identity.sha256
    )


def _spec_declared_manifest(
    settings: CampaignSettings, identity: FrozenManifestIdentity
) -> SeedManifest:
    """The manifest the spec's **own declared shape** draws: what the pin must describe (C6-R13).

    The shape is the spec's frozen leaves (``seed_blocks_from_spec``) and the identity the pin's
    own ``manifest_id``/``frozen_at``, so the reconstruction is a pure function of the spec: its
    canonical digest equals the pinned ``sha256`` exactly when the pin describes this spec's
    declared certification manifest.
    """
    return draw_manifest(
        settings.spec,
        seed_blocks_from_spec(settings.spec),
        frozen_at=identity.frozen_at,
        manifest_id=identity.manifest_id,
    )


def _fixture_scale_identity_note(
    settings: CampaignSettings, manifest: SeedManifest, identity: FrozenManifestIdentity
) -> str | None:
    """The written reason a fixture-scale run does not compare its drawn manifest with the pin.

    A fixture-scale run substitutes the manifest **shape** with declared arguments (the D46
    pattern; C6-A6's precedent): the design set gains ``planted_edge`` so the power phase draws
    from its own certification seed block while the counts stay the spec's. The pin covers the
    spec's declared **certification** manifest, so a substituted draw can never equal it - and the
    substitution must be admitted out loud rather than by weakening the pin.

    The skip is therefore narrow and is itself checked before it is taken: it applies only when

    * the drawn manifest is **not** the pinned one (a drawn manifest that *is* the pin is returned
      with nothing to record), and
    * the pin **verifies against the spec's own declared shape**
      (:func:`_spec_declared_manifest`, the C0b pin's own construction).

    A pin that does not describe the spec's declared shape - absent, or mutated, or drawn for some
    other shape - fails that check and ``require_manifest_identity`` is enforced, so a redrawn or
    foreign manifest is still refused (``SEED_MANIFEST_MISMATCH``).

    Returns:
        The note (printed by the caller and written into the fixture ``manifest.json``), or
        ``None`` when the comparison must run.
    """
    if _is_the_pinned_manifest(manifest, identity):
        return None
    declared = _spec_declared_manifest(settings, identity)
    if declared.sha256() != identity.sha256:
        return None
    return (
        "skipped: FIXTURE_SCALE_MANIFEST_SUBSTITUTION - the pin "
        f"({identity.manifest_id} @ {identity.frozen_at}, sha256 {identity.sha256}) verifies "
        "against the spec's own declared certification shape (designs "
        f"{list(declared.designs)}, {declared.campaigns_per_design} certification and "
        f"{declared.calibration_campaigns_per_design} calibration campaigns per design, first "
        f"seed {declared.seeds('calibration', declared.designs[0])[0]}), and this fixture-scale "
        f"run draws a declared substitution of it (designs {list(manifest.designs)}: the "
        "principal designs plus planted_edge, the power phase's own seed block), drawn sha256 "
        f"{manifest.sha256()}; the pinned digest is therefore not comparable and is not compared "
        "- a fixture-scale run is not the [G p.25] certification (C6-A6's pattern) - while the "
        "pinned digest itself was verified against the spec's declared shape first; the drawn "
        "digest is recorded in the record and in manifest.json"
    )


def _seed_manifest(args: argparse.Namespace, settings: CampaignSettings) -> SeedManifest:
    """Draw the manifest from the spec's declared procedure and frozen identity (C6-A3; plan C6).

    The **frozen identity** (``seeds.certification_manifest``: ``manifest_id``, ``frozen_at`` and
    the canonical ``sha256``) is read from the spec, exactly as the draw procedure is: a spec that
    does not carry it refuses with ``MANIFEST_NOT_FROZEN`` (until C0b fills it at ``FROZEN_v1``,
    that is every run), and the drawn manifest must match the pin or the run refuses with
    ``SEED_MANIFEST_MISMATCH``.

    A ``--worlds``/``--manifest-id``/``--frozen-at`` override is a **declared fixture-scale
    deviation** (the D46 pattern: a fixture-scale run is not the certification). It is printed and
    recorded in ``manifest.json``; the pinned digest is then not comparable and is not compared
    silently. In the frozen mode no override is accepted at all.

    A fixture-scale run with **no** override still substitutes the shape (``planted_edge`` joins the
    design set), so its drawn digest cannot equal the certification pin on a spec whose pin is the
    real one either. That substitution is admitted only when the pin verifies against the spec's
    declared shape, is printed like every other declared deviation and is recorded in the fixture
    ``manifest.json`` (:func:`_fixture_scale_identity_note`); the frozen (non-fixture-scale) path
    always enforces the pin.
    """
    identity = frozen_manifest_identity(settings.spec)
    overridden = bool(args.worlds) or args.manifest_id is not None or args.frozen_at is not None
    if overridden and not args.fixture_scale:
        raise CampaignError(
            "a frozen (non-fixture-scale) run draws exactly the spec's frozen manifest identity "
            "and shape: --worlds/--manifest-id/--frozen-at are declared fixture-scale overrides",
            CampaignRefusal.SEED_MANIFEST_MISMATCH,
        )
    designs = tuple(args.worlds) if args.worlds else _principal_designs(settings)
    if args.fixture_scale and "planted_edge" not in designs:
        designs = (*designs, "planted_edge")
    shape = seed_blocks_from_spec(settings.spec)
    manifest = draw_manifest(
        settings.spec,
        type(shape)(
            designs=designs,
            certification_campaigns_per_design=shape.certification_campaigns_per_design,
            calibration_campaigns_per_design=shape.calibration_campaigns_per_design,
            first_seed=shape.first_seed,
        ),
        frozen_at=identity.frozen_at if args.frozen_at is None else args.frozen_at,
        manifest_id=identity.manifest_id if args.manifest_id is None else args.manifest_id,
    )
    if overridden:
        sys.stdout.write(
            "manifest identity: a declared fixture-scale override (--worlds/--manifest-id/"
            f"--frozen-at) changed the shape or the identity from {identity.manifest_id} "
            f"@{identity.frozen_at} ({identity.sha256}); the pinned digest is not compared, and "
            "the drawn digest is recorded in the record and manifest.json\n"
        )
        return manifest
    if args.fixture_scale:
        note = _fixture_scale_identity_note(settings, manifest, identity)
        if note is not None:
            sys.stdout.write(f"manifest identity: {note}\n")
            return manifest
    return require_manifest_identity(manifest, identity)


def _print_phase(result: PhaseResult) -> None:
    """Print one phase's deterministic summary."""
    summary = result.to_mapping()
    sys.stdout.write(f"phase: {result.phase} scale={result.scale}\n")
    reason = "" if result.workers_reason is None else f" reason={result.workers_reason}"
    sys.stdout.write(
        f"campaigns: {summary['campaigns']} per_design={result.campaigns_per_design} "
        f"workers={result.workers} mode={result.execution_mode}{reason}\n"
    )
    sys.stdout.write(f"failures: {json.dumps(summary['failures_per_design'], sort_keys=True)}\n")
    sys.stdout.write(f"campaigns_reaching_primary_test: {result.campaigns_reaching_primary_test}\n")
    decision = summary["decision"]
    if decision is not None:
        for row in decision["designs"]:
            sys.stdout.write(
                f"bound {row['design']:16s} {row['failures']}/{row['campaigns']} "
                f"= {row['bound_upper_95']} passes={row['passes']}\n"
            )
        pooled = decision["pooled"]
        sys.stdout.write(
            f"pooled (information only) {pooled['failures']}/{pooled['campaigns']} "
            f"= {pooled['bound_upper_95']}\n"
        )
        sys.stdout.write(
            f"status: {'pass' if result.decision and result.decision.passes else 'FAIL'}\n"
        )
    margin = summary["calibration_margin"]
    if margin is not None:
        sys.stdout.write(
            f"calibration margin: promotions={margin['promotions_observed']} "
            f"margin={margin['margin']} ({margin['margin_pp']} pp) "
            f"at n={margin['declared_certification_size']}\n"
        )
        for row in margin["informational_sizes"]:
            sys.stdout.write(f"  bound n={row['campaigns']}: {row['bound_upper_95']}\n")
    power = summary["power"]
    if power is not None:
        for cell in power["cells"]:
            sys.stdout.write(
                f"cell {cell['planted_multiple_of_merne']}x {cell['horizon_days']}d "
                f"recovery={cell['recovery']} ci=[{cell['ci_lower']}, {cell['ci_upper']}] "
                f"rule={cell['pass_rule_applies']}\n"
            )
        sys.stdout.write(f"pass_at_1x_merne: {power['pass_at_1x_merne']}\n")
    runtime = summary["runtime_and_cost"]
    if runtime is not None:
        sys.stdout.write(
            f"runtime estimate: {runtime['total']['units']} units, "
            f"{runtime['total']['evaluations']} evaluations, "
            f"{runtime['total']['hours']} h; the [G p.33] literal 100-campaign reading: "
            f"{runtime['literal_100_campaign_estimate']['hours']} h "
            f"({runtime['understatement_factor']}x)\n"
        )
    sys.stdout.write(f"records_sha256: {result.digest()}\n")


def _run_calibrate(args: argparse.Namespace) -> int:
    settings = _settings(
        Path(args.spec),
        scale="fixture_scale" if args.fixture_scale else "frozen",
        allow_dirty=args.allow_dirty or args.fixture_scale,
        repo_root=Path(args.repo_root),
    )
    manifest = _seed_manifest(args, settings)
    config = _phase_config(args, settings, manifest, phase=args.phase)
    result = run_phase(config)
    _print_phase(result)
    if args.records_out:
        out = Path(args.records_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(result.records_json() + "\n", encoding="utf-8")
        sys.stdout.write(f"records: {out}\n")
    return EXIT_OK


def _fixture_scale_schema(
    schema: dict[str, Any], campaigns: int, *, design_count: int
) -> dict[str, Any]:
    """The schema with the two certification-count constants replaced (a written reason).

    A fixture-scale run is not the [G p.25] certification, so the frozen ``const`` counts cannot
    hold; the substitution is written into ``manifest.json`` and printed, never silent. The
    per-design count stays a ``const`` and the pooled count stays the **sum of the declared
    per-design rows** (``campaigns x design_count``), so the relaxation never lets a pooled total
    drift from the rows it reports (PD38; the pooled row is the same campaigns).
    """
    derived = deepcopy(schema)
    derived["properties"]["spec"]["properties"]["path"] = {"type": "string", "minLength": 1}
    designs = derived["properties"]["certification"]["properties"]["designs"]
    designs["items"]["properties"]["campaigns"] = {"const": campaigns, "type": "integer"}
    designs["minItems"] = 1
    designs["maxItems"] = max(design_count, 1)
    derived["properties"]["certification"]["properties"]["pooled"]["properties"]["campaigns"] = {
        "const": campaigns * max(design_count, 1),
        "type": "integer",
    }
    derived["properties"]["power"]["properties"]["runs_per_cell"] = {
        "type": "integer",
        "minimum": 1,
    }
    derived["properties"]["power"]["properties"]["cells"]["items"]["properties"]["runs"] = {
        "type": "integer",
        "minimum": 1,
    }
    # a fixture-scale run may realize no evaluation at all (the 4-name worlds cannot form the frozen
    # book): the realized certified budget is then 0, which the frozen schema forbids by its minimum
    for field in ("unique_evaluations_max", "neighborhood_size"):
        derived["properties"]["certified_budget"]["properties"][field] = {
            "type": "integer",
            "minimum": 0,
        }
    return derived


def _gate_c_inputs(
    args: argparse.Namespace,
    settings: CampaignSettings,
    manifest: SeedManifest,
    calibration: PhaseResult,
    certification: PhaseResult,
    power: PhaseResult,
) -> GateCInputs:
    """The record's inputs, assembled once (the record and the manifest share them)."""
    dirty = settings.code_commit != settings.code_commit[:40]
    return GateCInputs(
        spec=settings.spec,
        spec_path=settings.spec_path,
        code_commit=settings.code_commit[:40],
        code_commit_note=(
            "the tree is dirty; the record carries the plain commit and this note (a real record "
            "refuses a dirty tree)"
            if dirty
            else None
        ),
        seed_manifest=manifest,
        calibration=calibration,
        certification=certification,
        power=power,
        accounting_fixtures_verdict="pass",
        structural_traps_verdict="pass",
        runtime_and_cost=_runtime_block(certification),
        certified_budget=_certified_budget(certification),
        exceptions=open_exceptions(Path(args.exceptions)),
        partition_lock=_partition_lock(settings),
        manifest=_dependency_manifest(settings, Path(args.repo_root)),
    )


def _run_gate_c(args: argparse.Namespace) -> int:
    settings = _settings(
        Path(args.spec),
        scale="fixture_scale" if args.fixture_scale else "frozen",
        allow_dirty=args.allow_dirty or args.fixture_scale,
        repo_root=Path(args.repo_root),
    )
    manifest = _seed_manifest(args, settings)
    # the same note `_seed_manifest` printed (one helper, one condition): recorded in the fixture
    # manifest.json beside the schema derivation, and absent from a real run's manifest
    manifest_identity_note = (
        _fixture_scale_identity_note(settings, manifest, frozen_manifest_identity(settings.spec))
        if args.fixture_scale
        else None
    )
    calibration = run_phase(_phase_config(args, settings, manifest, phase=CALIBRATION_PHASE))
    certification = run_phase(_phase_config(args, settings, manifest, phase=CERTIFICATION_PHASE))
    power = run_phase(_phase_config(args, settings, manifest, phase=POWER_PHASE))
    inputs = _gate_c_inputs(args, settings, manifest, calibration, certification, power)
    record = build_record(inputs)
    schema = load_schema(Path(args.schema))
    note: str | None = None
    declared = int(settings.spec.value("nulls.campaigns_per_design"))
    if args.fixture_scale and certification.campaigns_per_design != declared:
        if certification.decision is None:  # pragma: no cover - build_record refuses this first
            raise CampaignError(
                "the certification phase produced no per-design decision",
                CampaignRefusal.UNKNOWN_PHASE,
            )
        design_count = len(certification.decision.designs)
        schema = _fixture_scale_schema(
            dict(schema), certification.campaigns_per_design, design_count=design_count
        )
        note = (
            f"the certification count constant ({declared}) was replaced by the declared "
            f"fixture-scale count ({certification.campaigns_per_design}) and the pooled constant "
            f"by its sum over the {design_count} declared design(s) "
            f"({certification.campaigns_per_design * design_count}); "
            "the spec-path const and the two certified-budget minimums were relaxed for the same "
            "reason: a fixture-scale run is not the [G p.25] certification and may realize no "
            "evaluation at all"
        )
        sys.stdout.write(f"schema derivation: {note}\n")
    out_dir = Path(args.out_dir) if args.fixture_scale else _REPO / "reports" / "gate_c"
    written = write_record(
        record,
        inputs,
        directory=out_dir,
        schema=schema,
        schema_note=note,
        manifest_identity_note=manifest_identity_note,
    )
    for path in written:
        sys.stdout.write(f"wrote {path}\n")
    sys.stdout.write(f"status: {record['status']}\n")
    sys.stdout.write(
        f"content_assertions_passed: {record['determinism']['content_assertions_passed']}\n"
    )
    sys.stdout.write(f"gate_c.json sha256: {_file_sha256(out_dir / 'gate_c.json')}\n")
    return EXIT_OK


def _file_sha256(path: Path) -> str:
    """The SHA-256 of a written file (printed so a two-run comparison is one line)."""
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _runtime_block(certification: PhaseResult) -> dict[str, object]:
    """The record's ``runtime_and_cost`` block ([G p.25]: published beside the estimates)."""
    if certification.extrapolation is None:
        return {
            "runtime_hours": 0.0,
            "cost_note": (
                "no slice measurement was declared, so no runtime estimate is published "
                "([G p.32]: measure on a slice first); never zero-filled in a real run"
            ),
        }
    return {
        "runtime_hours": float(certification.extrapolation.total_hours),
        "cost_note": certification.extrapolation.cost_note(),
    }


def _certified_budget(certification: PhaseResult) -> dict[str, object]:
    """PD41's certified budget: the pilot budget with the realized per-campaign counts."""
    realized = [
        int(record["budget"]["unique_evaluations_used"]) for record in certification.records
    ]
    families = [int(record["hypothesis_families"]["count"]) for record in certification.records]
    neighborhood = [
        int(stage["neighborhood_evaluations"])
        for record in certification.records
        for stage in record["stages"]
        if stage["name"] == "neighborhood_study"
    ]
    return {
        "unique_evaluations_max": max(realized, default=1),
        "hypothesis_family_count": max(families, default=1),
        "neighborhood_size": max(neighborhood, default=1),
        "phase_1_relation": "real_search_budget_must_match_null",
    }


def _partition_lock(settings: CampaignSettings) -> dict[str, str]:
    """The partition lock's dates and its C0b-measured leaves (a value each, or a refusal)."""
    value = settings.spec.value
    try:
        return {
            "discovery_end": str(value("partition.discovery_end")),
            "validation_start": str(value("partition.validation_start")),
            "validation_end": str(value("partition.validation_end")),
            "holdout_start": str(value("partition.holdout_start")),
            "holdout_end": str(value("partition.holdout_end")),
            "market_data_cutoff": str(value("partition.market_data_cutoff")),
            "first_discovery_date": str(value("partition.first_discovery_date")),
            "coverage_evidence_digest": str(value("partition.coverage_digest")),
        }
    except KeyError as exc:
        raise CampaignError(
            f"the partition lock is not filled ({exc}): the Gate C record is written after C0b and "
            "never carries a placeholder",
            CampaignRefusal.PARTITION_NOT_LOCKED,
        ) from None


def _dependency_manifest(settings: CampaignSettings, repo_root: Path) -> dict[str, object]:
    """The [G p.26] dependency-resolution manifest the record's digest covers."""
    from aiquant.registry.trials import uv_lock_sha256

    lock = repo_root / "uv.lock"
    return {
        "calendar_version": "synthetic-world-calendar-0c",
        "release_ids": [],
        "release_ids_note": "0C campaigns read synthetic worlds; no real release is consumed",
        "schema_map_version": "m2-contract-0c",
        "snapshot_ids": [],
        "snapshot_ids_note": "0C campaigns read no raw snapshot (the C5 worlds are generated)",
        "uv_lock_sha256": uv_lock_sha256(lock) if lock.is_file() else None,
        "spec_status": FROZEN_STATUS,
        "code_commit": settings.code_commit[:40],
    }


def build_parser() -> argparse.ArgumentParser:
    """The shared argument parser (each Make target keeps its recipe)."""
    parser = argparse.ArgumentParser(
        prog="python -m aiquant.campaigns.cli",
        description="C6: the campaign phases, the bound and the Gate C record.",
    )
    parser.add_argument(
        "--phase",
        # D146 (the controller's ruling): the default is the CALIBRATION phase. A bare
        # `make calibrate` is the documented invocation (docs/ui.md, ui/jobs.example.json) and
        # must never launch a 100-per-design certification; gate-c passes its phases explicitly.
        default=CALIBRATION_PHASE,
        choices=(CALIBRATION_PHASE, CERTIFICATION_PHASE, POWER_PHASE),
    )
    parser.add_argument("--spec", default=str(_SPEC))
    parser.add_argument("--schema", default=str(_SCHEMA))
    parser.add_argument("--exceptions", default=str(_REPO / "docs" / "exceptions.md"))
    parser.add_argument("--repo-root", default=str(_REPO))
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--records-out", default=None)
    parser.add_argument("--registry", default=None)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--worlds", nargs="*", default=None)
    parser.add_argument("--campaigns-per-design", type=int, default=None)
    parser.add_argument("--power-runs-per-cell", type=int, default=None)
    # the frozen manifest's identity comes from the spec (seeds.certification_manifest); these two
    # are fixture-scale overrides only, never defaults (a pinned identity is never invented)
    parser.add_argument("--manifest-id", default=None)
    parser.add_argument("--frozen-at", default=None)
    parser.add_argument("--fixture-scale", action="store_true")
    parser.add_argument("--no-extrapolation", action="store_true")
    parser.add_argument("--allow-dirty", action="store_true")
    parser.add_argument(
        "--command", default="calibrate", choices=("calibrate", "gate-c"), help=argparse.SUPPRESS
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """The entry point: ``calibrate`` returns after one phase, ``gate-c`` writes the record."""
    args = build_parser().parse_args(argv)
    if args.out_dir is None:
        # the documented fixture homes (``specs/c6_design.md`` §13, the ``gate-c`` recipe comment):
        # ``data/reports/campaigns`` for the campaign phases and ``data/reports/gate_c_fixture`` for
        # a fixture-scale Gate C record, so a fixture record never shares a directory with the
        # campaign artefacts (and never touches ``reports/gate_c/``)
        args.out_dir = str(
            _FIXTURE_GATE_C_OUT if args.fixture_scale and args.command == "gate-c" else _FIXTURE_OUT
        )
    try:
        if args.command == "gate-c":
            return _run_gate_c(args)
        return _run_calibrate(args)
    except (CampaignError, SchemaError, RunnerError) as exc:
        # a record-schema violation refuses the same way every other boundary does (the gate_b
        # main pattern, aiquant.gates.gate_b: SchemaError beside the typed error), and so does the
        # runner's own refusal type (``aiquant.runs.errors.RunnerError``: e.g. the provenance
        # boundary's "the runner code is not committed" on a dirty tree, whose docstring already
        # says the run is REFUSED). Each one prints a clear REFUSED line with the standard refusal
        # exit code, never a traceback. Nothing is written by a refused write
        # (``write_record`` validates first).
        sys.stderr.write(f"REFUSED: {exc}\n")
        return EXIT_REFUSED
    except OSError as exc:
        sys.stderr.write(f"INPUT MISSING: {exc}\n")
        return EXIT_INPUT_MISSING


def calibrate_main(argv: Sequence[str] | None = None) -> int:
    """``make calibrate``: the campaign phase entry."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    return main([*arguments, "--command", "calibrate"])


def gate_c_main(argv: Sequence[str] | None = None) -> int:
    """``make gate-c``: the record entry."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    return main([*arguments, "--command", "gate-c"])


if __name__ == "__main__":
    raise SystemExit(main())
