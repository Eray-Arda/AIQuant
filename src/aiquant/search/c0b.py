"""C0b orchestration: measure the lock and MERNE, write the evidence, flip the spec.

``specs/c0b_design.md`` §6 fixes the three stages:

1. ``measure`` — read the spec, build the frozen partition request, measure the lock from PB1's
   committed matrix and MERNE from the frozen PB5 report + freeze, and draw the certification seed
   manifest when the identity inputs are declared (C0b-11: through a provisional copy carrying the
   draw-procedure leaf, because the real DRAFT spec has not been flipped yet). Every typed refusal
   is **collected**, not raised, so the dry run reports exactly which block is still unavailable
   (phase 1: the PB5 report).
2. ``write`` — render and write the ``reports/gate_c/c0b/`` artifacts (the C0a schema pattern:
   machine-readable JSON, a human markdown rendering and a dependency manifest). Byte-identical on
   re-run: nothing here reads a clock, and every input is named with its digest.
3. ``freeze`` — apply the enumerated leaf fills (C0b-12) to the real spec text through
   :mod:`aiquant.search.spec_fill`, write it atomically, then re-load it, require ``FROZEN_v1``
   through the real loader and re-derive the drawn manifest through C6's own readers.

Phase 1 writes nothing real: ``measure`` is read-only, and ``write``/``freeze`` refuse (with the
collected refusals) while an input is missing.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from aiquant.campaigns.errors import CampaignError
from aiquant.campaigns.seeds import ManifestShape, seed_blocks_from_spec
from aiquant.search.certification_manifest import (
    DRAW_PROCEDURE_LEAF,
    IDENTITY_LEAF_PATHS,
    DrawnCertificationManifest,
    draw_certification_manifest,
    draw_procedure_text,
    identity_fills,
    require_round_trip,
)
from aiquant.search.merne import (
    DEFAULT_FREEZE_PATH,
    DEFAULT_REPORT_PATH,
    MerneError,
    MerneMeasurement,
    compute_merne,
)
from aiquant.search.partition import (
    DEFAULT_MATRIX_PATH,
    MATRIX_SCHEMA,
    PartitionLock,
    PartitionLockError,
    PartitionRequest,
    measure_partition_lock,
    partition_request_from_spec,
)
from aiquant.search.spec import (
    SearchSpec,
    SearchSpecError,
    SearchSpecNotFrozenError,
    parse_search_spec,
)
from aiquant.search.spec_fill import LeafFill, SpecFillError, apply_fills

#: The status C0b's flip **wrote** (``specs/c0b_design.md`` C0b-12). It is pinned here, not read
#: from the loader: C5 re-issued the spec as ``FROZEN_v2`` ([G p.9]; PD45) and moved
#: ``aiquant.search.spec.FROZEN_STATUS`` with it, while the C0b record (its fills, its artifacts
#: and the replay tests over its recorded copies) must keep producing and accepting exactly the
#: bytes it produced. A C0b flip on a copy therefore writes ``FROZEN_v1``; the *loader's* frozen
#: status — and so a campaign's — is ``FROZEN_v2``.
C0B_FROZEN_STATUS: Final = "FROZEN_v1"

__all__ = [
    "ARTIFACT_FILES",
    "DEFAULT_OUT_DIR",
    "DEFAULT_SPEC_PATH",
    "C0bError",
    "C0bMeasurement",
    "C0bRefusal",
    "FreezePlan",
    "apply_freeze",
    "artifact_mappings",
    "measure",
    "plan_freeze",
    "render_markdown",
    "spec_fills",
    "validate_frozen_spec",
    "write_artifacts",
]

DEFAULT_SPEC_PATH: Final = Path("specs/search_spec.yaml")
DEFAULT_OUT_DIR: Final = Path("reports/gate_c/c0b")
#: The evidence filenames the write stage produces (the C0a schema pattern).
ARTIFACT_FILES: Final[tuple[str, ...]] = (
    "partition_lock.json",
    "partition_lock.md",
    "merne.json",
    "merne.md",
    "manifest.json",
)
#: The anchor the four new ``seeds`` leaves are appended at (the section's end; C0b-12).
SEEDS_ANCHOR: Final = "seeds"
#: PD46's authority label (the plan section 5 default, spelled as the spec's other PD46 rows).
_PD46_SOURCE: Final = (
    "PD46 (frozen by the controller 2026-10-11, user review pending; "
    "docs/plan_phase0c.md section 5)"
)


class C0bRefusal(StrEnum):
    """The C0b orchestration's own refusals (``specs/c0b_design.md`` §5)."""

    SPEC_MISSING = "SPEC_MISSING"
    SPEC_ALREADY_FROZEN = "SPEC_ALREADY_FROZEN"
    SPEC_DRIFT = "SPEC_DRIFT"
    STAGED_SPEC_INVALID = "STAGED_SPEC_INVALID"
    FROZEN_LEAVES_CONTRADICTION = "FROZEN_LEAVES_CONTRADICTION"
    MANIFEST_IDENTITY_NOT_DECLARED = "MANIFEST_IDENTITY_NOT_DECLARED"
    MEASUREMENT_INCOMPLETE = "MEASUREMENT_INCOMPLETE"


class C0bError(ValueError):
    """A C0b refusal, carrying the code that names the boundary it refused at."""

    def __init__(self, message: str, code: C0bRefusal) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True, slots=True)
class C0bMeasurement:
    """The three measured blocks (or the refusals that stand in for them) and the spec identity."""

    spec_path: str
    spec_status: str | None
    spec_sha256: str | None
    spec_file_sha256: str | None = None
    lock: PartitionLock | None = None
    merne: MerneMeasurement | None = None
    manifest: DrawnCertificationManifest | None = None
    manifest_identity_declared: bool = False
    refusals: tuple[tuple[str, str], ...] = ()

    @property
    def complete(self) -> bool:
        """True iff all three blocks measured (the freeze's precondition)."""
        return self.lock is not None and self.merne is not None and self.manifest is not None

    def as_mapping(self) -> Mapping[str, Any]:
        """The dry-run report (deterministic: sorted keys, no clock)."""
        return {
            "schema": "c0b_measurement_v1",
            "spec": {
                "path": self.spec_path,
                "status": self.spec_status,
                "sha256": self.spec_sha256,
                "file_sha256": self.spec_file_sha256,
            },
            "partition_lock": self.lock.as_mapping() if self.lock is not None else None,
            "merne": self.merne.as_mapping() if self.merne is not None else None,
            "certification_manifest": (
                {
                    **dict(self.manifest.as_mapping()),
                    "draw_procedure_text": draw_procedure_text(self.manifest.shape),
                }
                if self.manifest is not None
                else None
            ),
            "manifest_identity_declared": self.manifest_identity_declared,
            "refusals": [{"code": code, "message": message} for code, message in self.refusals],
            "complete": self.complete,
        }


def measure(
    *,
    spec_path: Path | str = DEFAULT_SPEC_PATH,
    matrix_path: Path | str = DEFAULT_MATRIX_PATH,
    report_path: Path | str = DEFAULT_REPORT_PATH,
    freeze_path: Path | str = DEFAULT_FREEZE_PATH,
    manifest_id: str | None = None,
    manifest_frozen_at: str | None = None,
) -> C0bMeasurement:
    """Measure every available block; collect the typed refusals of the rest (design §6.1)."""
    refusals: list[tuple[str, str]] = []
    spec: SearchSpec | None = None
    spec_text: str | None = None
    status: str | None = None
    digest: str | None = None
    file_digest: str | None = None
    try:
        spec_text = Path(spec_path).read_text(encoding="utf-8")
        file_digest = hashlib.sha256(spec_text.encode("utf-8")).hexdigest()
        spec = parse_search_spec(spec_text)
        digest = spec.sha256
        try:
            status = str(spec.value("metadata.status"))
        except KeyError:
            refusals.append(("metadata.status", "the spec carries no metadata.status"))
    except (SearchSpecError, OSError) as exc:
        refusals.append((C0bRefusal.SPEC_MISSING, f"{spec_path}: {exc}"))

    request: PartitionRequest | None = None
    lock: PartitionLock | None = None
    if spec is not None:
        try:
            request = partition_request_from_spec(spec)
        except PartitionLockError as exc:
            refusals.append((str(exc.code), str(exc)))
        if request is not None:
            try:
                lock = measure_partition_lock(matrix_path, request=request)
            except PartitionLockError as exc:
                refusals.append((str(exc.code), str(exc)))

    merne_measurement: MerneMeasurement | None = None
    if lock is not None and request is not None:
        try:
            merne_measurement = compute_merne(
                report_path=report_path,
                freeze_path=freeze_path,
                discovery_first_day=lock.first_discovery_date,
                discovery_last_day=request.discovery_end,
            )
        except MerneError as exc:
            refusals.append((str(exc.code), str(exc)))

    drawn: DrawnCertificationManifest | None = None
    identity_declared = bool(
        manifest_id is not None
        and str(manifest_id).strip()
        and manifest_frozen_at is not None
        and str(manifest_frozen_at).strip()
    )
    if spec is not None and spec_text is not None:
        if identity_declared:
            try:
                drawn = _draw_from_spec(
                    spec,
                    spec_text,
                    manifest_id=str(manifest_id),
                    frozen_at=str(manifest_frozen_at),
                )
            except CampaignError as exc:
                refusals.append((str(exc.code), str(exc)))
            except (SpecFillError, SearchSpecError) as exc:
                refusals.append(
                    (
                        C0bRefusal.SPEC_MISSING,
                        f"the provisional draw-procedure fill failed: {exc}",
                    )
                )
            except ValueError as exc:  # CertificationManifestError
                refusals.append((C0bRefusal.MANIFEST_IDENTITY_NOT_DECLARED, str(exc)))
        else:
            refusals.append(
                (
                    C0bRefusal.MANIFEST_IDENTITY_NOT_DECLARED,
                    "no --manifest-id/--manifest-frozen-at declared: the certification manifest's "
                    "identity is never defaulted (C6-R13)",
                )
            )
    return C0bMeasurement(
        spec_path=str(spec_path),
        spec_status=status,
        spec_sha256=digest,
        spec_file_sha256=file_digest,
        lock=lock,
        merne=merne_measurement,
        manifest=drawn,
        manifest_identity_declared=identity_declared,
        refusals=tuple(refusals),
    )


# ------------------------------------------------------------------------------- the fill set
def _evidence_note(measurement: C0bMeasurement, artifact: str) -> str:
    return f"Evidence: {DEFAULT_OUT_DIR.as_posix()}/{artifact} (C0b)."


def _merne_precision_clause(measurement: MerneMeasurement) -> str:
    """The drag's precision provenance as spec-note text (C0b-18; the artifact has the detail)."""
    summary = measurement.drag.precision_summary()
    rounded = summary["decimal_rounded_items"]
    if rounded == 0:
        return (
            f"every one of the {summary['items']} contributing items was published exactly "
            "(plain exact strings or digest-verified encoded items); "
        )
    return (
        f"{summary['exact_items']} of the {summary['items']} contributing items are exact "
        f"readings and {rounded} are the writer's 15-significant-digit renderings "
        "(decimal_is_exact=false), used as published; "
    )


def _procedure_fill(shape: ManifestShape) -> LeafFill:
    """The ``seeds.certification_draw_procedure`` leaf fill (C6-A3; inserted at the seeds end)."""
    return LeafFill(
        path=DRAW_PROCEDURE_LEAF,
        value=draw_procedure_text(shape),
        source="C6-A3; PD39; docs/plan_phase0c.md C0",
        note=(
            "Frozen at C0b (the C6-A3 leaf): aiquant.campaigns.seeds.draw_manifest reads it "
            "and refuses with DRAW_PROCEDURE_MISSING when absent; the drawn manifest's "
            "identity is pinned by the three leaves below (C6-R13)."
        ),
        insert_after=SEEDS_ANCHOR,
    )


def _draw_from_spec(
    spec: SearchSpec, spec_text: str, *, manifest_id: str, frozen_at: str
) -> DrawnCertificationManifest:
    """Draw from the spec — via a provisional copy when the draw-procedure leaf is not filled yet.

    ``draw_manifest`` reads the procedure from the spec (C6-A3), so on a spec that has not been
    flipped the freezer fills the procedure leaf into a **provisional** copy, parses it and draws
    from that (design C0b-11). The drawn blocks do not depend on the pins, so the identity is the
    one the filled spec will carry; :func:`plan_freeze` applies the full fill set to the original
    text and :func:`validate_frozen_spec` re-derives the identity from the final spec.

    Raises:
        CampaignError: C6's ``DRAW_PROCEDURE_MISSING``/``SEED_REUSED_ACROSS_BLOCKS``.
        SpecFillError, SearchSpecError: the provisional fill of this spec text failed.
    """
    draw_spec = spec
    try:
        spec.value(DRAW_PROCEDURE_LEAF)
    except KeyError:
        shape = seed_blocks_from_spec(spec)
        provisional = apply_fills(spec_text, (_procedure_fill(shape),))
        draw_spec = parse_search_spec(provisional)
    return draw_certification_manifest(draw_spec, manifest_id=manifest_id, frozen_at=frozen_at)


def spec_fills(measurement: C0bMeasurement) -> tuple[LeafFill, ...]:
    """The enumerated leaf fills (C0b-12): the measured blocks, the seeds leaves, the status flip.

    Raises:
        C0bError: ``MEASUREMENT_INCOMPLETE`` when a block is missing (the freeze never guesses).
    """
    if not measurement.complete:
        missing = ", ".join(f"{code}" for code, _ in measurement.refusals) or "unknown"
        raise C0bError(
            "the spec flip needs the lock, MERNE and the drawn manifest measured; refusals: "
            f"{missing}",
            C0bRefusal.MEASUREMENT_INCOMPLETE,
        )
    lock = measurement.lock
    merne_measurement = measurement.merne
    manifest = measurement.manifest
    if lock is None or merne_measurement is None or manifest is None:
        # unreachable after the completeness check; the explicit test narrows the types
        raise C0bError(
            "a measured block is missing", C0bRefusal.MEASUREMENT_INCOMPLETE
        )  # pragma: no cover
    identity = manifest.identity
    identity_values = identity_fills(manifest)
    identity_leaf_paths = IDENTITY_LEAF_PATHS
    if len(identity_leaf_paths) != 3 or any(
        path not in identity_values for path in identity_leaf_paths
    ):  # pragma: no cover - C6 fixes the triple
        raise C0bError(
            "C6's frozen-manifest identity must be the three id/frozen_at/sha256 leaves",
            C0bRefusal.MANIFEST_IDENTITY_NOT_DECLARED,
        )
    drag = merne_measurement.drag
    fills: list[LeafFill] = [
        LeafFill(
            path="metadata.status",
            value=C0B_FROZEN_STATUS,
            source="[G p.3, 35]; docs/plan_phase0c.md C0",
            note=(
                f"{C0B_FROZEN_STATUS} (C0b, frozen at {identity.frozen_at}): the partition lock is "
                "measured from PB1's source-by-instrument matrix, MERNE is measured from the "
                "frozen PB5 baseline report on the locked discovery region and the certification "
                "seed manifest is drawn and pinned below; reached before the first calibration "
                "campaign and before any result is viewed [G p.3, 25]."
            ),
        ),
        LeafFill(
            path="metadata.c0a_draft_scope",
            value=("c0b_complete_partition_locked_merne_measured_certification_manifest_pinned"),
            source="[G p.21, 35]; docs/plan_phase0c.md C0",
            note=(
                "C0a's scope is complete and C0b's measured blocks are filled: the partition "
                f"lock's coverage evidence "
                f"({_evidence_note(measurement, 'partition_lock.json')}), MERNE "
                f"({_evidence_note(measurement, 'merne.json')}) and the drawn certification seed "
                f"manifest ({_evidence_note(measurement, 'manifest.json')}). The generator "
                "parameters remain C5's (generator.fitted_vector stays unresolved)."
            ),
        ),
        LeafFill(
            path="partition.first_discovery_date",
            value=lock.first_discovery_date.isoformat(),
            source="[G p.21]; PD30",
            note=(
                "Measured in C0b from PB1's source-by-instrument matrix (schema "
                f"{MATRIX_SCHEMA}, sha256 {lock.matrix_sha256}): the first day of "
                "the earliest month covered by all three required feeds (um_klines, "
                "um_mark_price_klines, um_funding_rate) with at least one jointly covered "
                f"instrument; the panel carries {lock.panel_months} such months, discovery "
                f"supports {lock.discovery_blocks} six-month blocks. "
                + _evidence_note(measurement, "partition_lock.json")
            ),
        ),
        LeafFill(
            path="partition.market_data_cutoff",
            value=lock.market_data_cutoff.isoformat(),
            source="[G p.21]; PD30",
            note=(
                "Measured in C0b: the last day of the latest month covered by all three required "
                "feeds; the unclosed trailing month's daily slice never extends it (a month is "
                "covered only when its archived month is). "
                + _evidence_note(measurement, "partition_lock.json")
            ),
        ),
        LeafFill(
            path="partition.coverage_digest",
            value=lock.matrix_sha256,
            source="[G p.13, 21]; PD30",
            note=(
                "The SHA-256 of the committed PB1 source-by-instrument matrix file "
                "(whole-file digest, verifiable byte-for-byte; the file path is recorded in the "
                "evidence artifact, never here, so the spec hash does not depend on where the "
                "repository is checked out); the partition-evidence projection digest over the "
                "measured per-month coverage facts (the 'restricted to the partition evidence' "
                f"evidence) is {lock.evidence_projection_sha256}. "
                + _evidence_note(measurement, "partition_lock.json")
            ),
        ),
        LeafFill(
            path="merne.measured_daily_cost_drag",
            value=merne_measurement.fills()["merne.measured_daily_cost_drag"],
            source=_PD46_SOURCE,
            note=(
                "Measured in C0b from the frozen PB5 baseline report "
                f"(sha256 {merne_measurement.report_sha256}) and its freeze manifest (sha256 "
                f"{merne_measurement.freeze_sha256}); the paths are recorded in "
                f"{DEFAULT_OUT_DIR.as_posix()}/merne.json, never here, so the spec hash does not "
                "depend on where the repository is checked out. The mean over "
                f"the locked discovery-region days ({drag.first_day.isoformat()}.."
                f"{drag.last_day.isoformat()}, {drag.days_covered} days covered) of "
                "no_cost_daily_net_returns minus daily_net_account_returns of the frozen xsmom "
                "baseline at 1x costs (exact fraction; PD46). Precision: "
                + _merne_precision_clause(merne_measurement)
                + _evidence_note(measurement, "merne.json")
            ),
        ),
        LeafFill(
            path="merne.merne_value",
            value=merne_measurement.fills()["merne.merne_value"],
            source=_PD46_SOURCE,
            note=(
                "MERNE = 2 x the measured daily cost drag (PD46), frozen before any null or power "
                "run; the power grid {0, 0.5, 1, 2, 4} x MERNE over the 1- and 5-day horizons "
                "(merne.power_grid_multipliers / merne.power_horizons_days). "
                + _evidence_note(measurement, "merne.json")
            ),
        ),
        _procedure_fill(manifest.shape),
        LeafFill(
            path=identity_leaf_paths[0],
            value=identity_values[identity_leaf_paths[0]],
            source="C6-R13; PD39",
            note=(
                "The drawn certification seed manifest's declared id (C0b): "
                + _evidence_note(measurement, "manifest.json")
            ),
            insert_after="seeds.certification_draw_procedure",
        ),
        LeafFill(
            path=identity_leaf_paths[1],
            value=identity_values[identity_leaf_paths[1]],
            source="C6-R13; PD39",
            note=(
                "The manifest's declared freeze instant (drawn after the procedure freeze; PD39); "
                "the manifest digest below is over this instant, so a re-draw with another instant "
                "is a different manifest and refuses (SEED_MANIFEST_MISMATCH)."
            ),
            insert_after=identity_leaf_paths[0],
        ),
        LeafFill(
            path=identity_leaf_paths[2],
            value=identity_values[identity_leaf_paths[2]],
            source="C6-R13; PD39",
            note=(
                "The canonical SHA-256 of the drawn SeedManifest (canonical JSON: sorted keys, "
                "separators (',', ':'), ensure_ascii false); C6's require_manifest_identity "
                "refuses a redrawn manifest that differs in the id, the instant or this digest. "
                + _evidence_note(measurement, "manifest.json")
            ),
            insert_after=identity_leaf_paths[1],
        ),
        LeafFill(
            path="unresolved.c0b_measured_blocks",
            value=(
                "c0b_complete_partition_lock_merne_and_certification_manifest_filled_the_generator_"
                "vector_remains_for_c5"
            ),
            source="docs/plan_phase0c.md C0; [G p.21, 35]",
            note=(
                "C0b completed: the partition-lock coverage evidence, MERNE and the certification "
                "seed manifest are frozen in the leaves above; the remaining unresolved leaf is "
                "generator.fitted_vector (C5's, not C0b's). This row's C0a text described the "
                "DRAFT state and is superseded here."
            ),
        ),
    ]
    return tuple(fills)


# ------------------------------------------------------------------------------- artifacts
def _dump_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def render_markdown(name: str, measurement: C0bMeasurement) -> str:
    """The human rendering of one artifact (deterministic; every number cited).

    Raises:
        C0bError: the requested rendering's block is not measured.
    """
    if name == "partition_lock.md":
        lock = measurement.lock
        if lock is None:
            raise C0bError(
                f"{name}: the partition lock is not measured", C0bRefusal.MEASUREMENT_INCOMPLETE
            )
        lines = [
            "# The measured partition lock (C0b; PD30; [G p.21])",
            "",
            f"Matrix: `{lock.matrix_path}` — sha256 `{lock.matrix_sha256}`",
            f"Evidence projection sha256: `{lock.evidence_projection_sha256}`",
            "",
            f"- First discovery date: **{lock.first_discovery_date.isoformat()}**",
            f"- Market-data cutoff: **{lock.market_data_cutoff.isoformat()}** (the PD30 target)",
            f"- Panel months: {lock.panel_months}; discovery supports {lock.discovery_blocks} "
            "non-overlapping six-month blocks (PD32 floor: the spec's walk_forward leaves)",
            "",
            "| Region | Start | End | Days | Months | Panel months | Joint instruments "
            "min/median/max |",
            "|---|---|---|---|---|---|---|",
        ]
        lines.extend(
            f"| {row.name} | {row.start.isoformat()} | {row.end.isoformat()} | {row.days} | "
            f"{row.months} | {row.panel_months} | {row.min_joint} / {row.median_joint} / "
            f"{row.max_joint} |"
            for row in lock.regions
        )
        lines += [
            "",
            "The coverage rules are PB1's measured coverage as read in `specs/c0b_design.md` "
            "C0b-2: a date meets the rules iff its month is covered by every required feed "
            "(`um_klines`, `um_mark_price_klines`, `um_funding_rate`) and at least one instrument "
            "is jointly covered in it. The unclosed trailing month's daily slice never extends the "
            "cutoff.",
            "",
        ]
        return "\n".join(lines)
    if name == "merne.md":
        merne_measurement = measurement.merne
        if merne_measurement is None:
            raise C0bError(f"{name}: MERNE is not measured", C0bRefusal.MEASUREMENT_INCOMPLETE)
        drag = merne_measurement.drag
        return "\n".join(
            [
                "# MERNE (C0b; PD46; [G p.25])",
                "",
                "MERNE = 2 x the measured daily cost drag of the frozen 0B cross-sectional "
                "momentum baseline on the locked discovery region at 1x costs.",
                "",
                f"- Discovery region: {merne_measurement.discovery_first_day.isoformat()} .. "
                f"{merne_measurement.discovery_last_day.isoformat()}",
                f"- Days covered: {drag.days_covered} of {drag.region_days} calendar days "
                f"({drag.first_day.isoformat()} .. {drag.last_day.isoformat()})",
                "- Daily cost drag: "
                f"`{merne_measurement.fills()['merne.measured_daily_cost_drag']}` (mean over the "
                "covered days of no_cost_daily_net_return - daily_net_account_return at 1x)",
                f"- MERNE: `{merne_measurement.fills()['merne.merne_value']}`",
                f"- Charged-burden decomposition over the same days: funding "
                f"`{merne_measurement.drag.funding_daily}`, trading costs "
                f"`{merne_measurement.drag.trading_cost_daily}` (per day, as fractions of the "
                "baseline's denominator)",
                f"- Report: `{merne_measurement.report_path}` (sha256 "
                f"`{merne_measurement.report_sha256}`); freeze: `{merne_measurement.freeze_path}` "
                f"(sha256 `{merne_measurement.freeze_sha256}`)",
                "",
            ]
        )
    raise C0bError(f"{name}: no markdown renderer", C0bRefusal.MEASUREMENT_INCOMPLETE)


def artifact_mappings(
    measurement: C0bMeasurement,
    *,
    spec_sha256_before: str | None = None,
    spec_sha256_after: str | None = None,
) -> Mapping[str, Mapping[str, Any]]:
    """The JSON artifact bodies (the manifest.json carries the dependency identities).

    The ``spec`` block records the flip's own hashes when the caller knows them (the freeze stage
    passes its plan's before/after): ``sha256_before`` is the hash of the text that was actually
    flipped, never a hash of some later text, and ``sha256_after`` is the frozen spec's canonical
    hash. A standalone ``--phase write`` passes neither and the block states the state it found.

    Raises:
        C0bError: ``MEASUREMENT_INCOMPLETE`` while a block is unmeasured.
    """
    if not measurement.complete:
        raise C0bError(
            "the artifacts are written only from a complete measurement",
            C0bRefusal.MEASUREMENT_INCOMPLETE,
        )
    lock = measurement.lock
    merne_measurement = measurement.merne
    manifest = measurement.manifest
    if lock is None or merne_measurement is None or manifest is None:
        raise C0bError(  # pragma: no cover - the completeness check above guarantees it
            "a measured block is missing", C0bRefusal.MEASUREMENT_INCOMPLETE
        )
    return {
        "partition_lock.json": dict(lock.as_mapping()),
        "merne.json": dict(merne_measurement.as_mapping()),
        "manifest.json": {
            "schema": "c0b_manifest_v1",
            "spec": {
                "path": measurement.spec_path,
                "status_before": measurement.spec_status,
                "sha256_before": (
                    spec_sha256_before
                    if spec_sha256_before is not None
                    else measurement.spec_sha256
                ),
                "status_after": C0B_FROZEN_STATUS if spec_sha256_after is not None else None,
                "sha256_after": spec_sha256_after,
                "sha256_before_canonical": measurement.spec_sha256,
                "sha256_before_note": (
                    "sha256_before is the raw hash of the text the flip actually replaced (the "
                    "freeze plan's before_sha256, which plan_freeze has verified these bytes "
                    "against); sha256_before_canonical is the tree the measured values came from"
                    if spec_sha256_before is not None
                    else "no flip ran with this write: sha256_before is the hash of the spec the "
                    "measurement read (the freeze stage records the plan's own before/after "
                    "hashes here)"
                ),
                "sha256_after_note": (
                    "null until the freeze stage writes the filled spec; the flip's fills are "
                    "listed in the freeze plan printed by the CLI"
                    if spec_sha256_after is None
                    else "the canonical hash the filled spec must re-derive (verified before the "
                    "staged file replaced the spec)"
                ),
            },
            "partition_lock": {
                "first_discovery_date": lock.first_discovery_date.isoformat(),
                "market_data_cutoff": lock.market_data_cutoff.isoformat(),
                "coverage_digest": lock.matrix_sha256,
                "evidence_projection_sha256": lock.evidence_projection_sha256,
            },
            "merne": {
                "measured_daily_cost_drag": merne_measurement.fills()[
                    "merne.measured_daily_cost_drag"
                ],
                "merne_value": merne_measurement.fills()["merne.merne_value"],
                "days_covered": merne_measurement.drag.days_covered,
            },
            "seed_manifest": {
                "manifest_id": manifest.identity.manifest_id,
                "frozen_at": manifest.identity.frozen_at,
                "sha256": manifest.identity.sha256,
                "canonical_json": manifest.manifest.canonical_json(),
            },
            "commands": {
                "measure": "uv run python -m aiquant.search.c0b_cli --phase measure",
                "write": "uv run python -m aiquant.search.c0b_cli --phase write",
                "freeze": (
                    "uv run python -m aiquant.search.c0b_cli --phase freeze "
                    f"--manifest-id {manifest.identity.manifest_id} "
                    f"--manifest-frozen-at {manifest.identity.frozen_at}"
                ),
            },
        },
    }


def frozen_leaf_contradictions(
    measurement: C0bMeasurement,
) -> tuple[tuple[str, str, str | None], ...]:
    """``(path, frozen value, measured value)`` for every enumerated leaf a frozen spec contradicts.

    The measured value is ``LeafFill.value``; it is ``None`` only for a fill that carries an inline
    list (``value_items``, the C5 extension) — C0b's own fill set is all string scalars, so the row
    shape never changes for a C0b measurement.

    The freeze is a one-way transition, so a stage that runs after it publishes **evidence for the
    frozen record**: this check compares the measurement's own leaf values against the leaves the
    frozen spec carries and reports every disagreement. A spec that is absent, unparseable or still
    ``DRAFT_v1`` has no frozen record to contradict and yields no rows (the first write of a fresh
    flip).
    """
    target = Path(measurement.spec_path)
    try:
        spec = parse_search_spec(target.read_text(encoding="utf-8"))
    except (OSError, SearchSpecError):
        return ()
    try:
        status = str(spec.value("metadata.status"))
    except KeyError:
        return ()
    if status != C0B_FROZEN_STATUS:
        return ()
    rows: list[tuple[str, str, str | None]] = []
    for fill in spec_fills(measurement):
        try:
            frozen = str(spec.value(fill.path))
        except KeyError:
            rows.append((fill.path, "<absent>", fill.value))
            continue
        if frozen != fill.value:
            rows.append((fill.path, frozen, fill.value))
    return tuple(rows)


def write_artifacts(
    measurement: C0bMeasurement,
    *,
    out_dir: Path | str = DEFAULT_OUT_DIR,
    spec_sha256_before: str | None = None,
    spec_sha256_after: str | None = None,
) -> tuple[Path, ...]:
    """Write the artifact set (JSON + markdown + the manifest) and return the paths.

    Each file is written through its own temporary file and ``os.replace`` (per-file atomic: a
    reader never sees a half-written artifact), and every artifact is validated against a frozen
    spec before anything is written.

    Raises:
        C0bError: ``MEASUREMENT_INCOMPLETE`` (a block is missing) or
            ``FROZEN_LEAVES_CONTRADICTION`` (the spec is ``FROZEN_v1`` and this measurement's leaf
            values disagree with the frozen ones — a re-run against a regenerated report can never
            silently publish evidence that contradicts the frozen record); the files are then not
            written at all.
    """
    if not measurement.complete:
        raise C0bError(
            "the artifacts are written only from a complete measurement",
            C0bRefusal.MEASUREMENT_INCOMPLETE,
        )
    contradictions = frozen_leaf_contradictions(measurement)
    if contradictions:
        detail = "; ".join(
            f"{path}: frozen {frozen!r} vs measured {measured!r}"
            for path, frozen, measured in contradictions[:4]
        )
        raise C0bError(
            f"the spec at {measurement.spec_path} is {C0B_FROZEN_STATUS} and this measurement "
            f"contradicts {len(contradictions)} of its frozen leaves ({detail}); the artifacts "
            "never publish evidence against the frozen record (the report or the declared "
            "identity changed after the flip)",
            C0bRefusal.FROZEN_LEAVES_CONTRADICTION,
        )
    bodies = artifact_mappings(
        measurement, spec_sha256_before=spec_sha256_before, spec_sha256_after=spec_sha256_after
    )
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in ARTIFACT_FILES:
        path = directory / name
        body = (
            _dump_json(bodies[name])
            if name.endswith(".json")
            else render_markdown(name, measurement)
        )
        pending = path.with_name(path.name + ".pending")
        try:
            pending.write_text(body, encoding="utf-8")
            os.replace(pending, path)
        except BaseException:
            pending.unlink(missing_ok=True)
            raise
        written.append(path)
    return tuple(written)


# ---------------------------------------------------------------------------------- the freeze
@dataclass(frozen=True, slots=True)
class FreezePlan:
    """The planned flip: the exact filled text, its hashes and the leaf fills applied."""

    spec_path: str
    before_sha256: str
    after_sha256: str
    filled_text: str
    fills: tuple[LeafFill, ...]


def _load_c0b_frozen(path: Path | str) -> SearchSpec:
    """Parse a C0b-flipped spec and require the status C0b writes (``FROZEN_v1``).

    Not the loader's ``load_frozen_search_spec``: the loader's frozen status moved to
    ``FROZEN_v2`` when C5 re-issued the spec, and C0b's own staged/committed text is
    ``FROZEN_v1`` by design (this module's ``C0B_FROZEN_STATUS``).

    Raises:
        SearchSpecNotFrozenError: the parsed text is not ``FROZEN_v1``.
    """
    spec = parse_search_spec(Path(path).read_text(encoding="utf-8"))
    try:
        status = str(spec.value("metadata.status"))
    except KeyError:
        raise SearchSpecNotFrozenError("metadata.status is missing") from None
    if status != C0B_FROZEN_STATUS:
        raise SearchSpecNotFrozenError(
            f"metadata.status is {status!r}, not {C0B_FROZEN_STATUS!r}: the C0b flip writes only "
            "its own recorded status"
        )
    return spec


def plan_freeze(
    measurement: C0bMeasurement, *, spec_path: Path | str = DEFAULT_SPEC_PATH
) -> FreezePlan:
    """Build the filled spec text and its hashes **without writing anything**.

    Raises:
        C0bError: ``MEASUREMENT_INCOMPLETE`` (a block is missing), ``SPEC_MISSING``,
            ``SPEC_ALREADY_FROZEN`` (the flip is a one-way transition; [G p.9]/the spec's own
            ``metadata.changes_need_new_version`` means a frozen spec changes only by a new
            version with a written reason, never by re-running the flip) or ``SPEC_DRIFT`` (the
            text on disk is not the text the measurement was made from — a concurrent edit or a
            stale measurement is refused, never flipped).
        SpecFillError: the spec's shape cannot be spliced safely.
        CampaignError: C6's readers refused the filled text (``MANIFEST_NOT_FROZEN`` /
            ``SEED_MANIFEST_MISMATCH``) — nothing is written.
    """
    fills = spec_fills(measurement)
    target = Path(spec_path)
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise C0bError(f"{target}: {exc}", C0bRefusal.SPEC_MISSING) from None
    current = parse_search_spec(text)
    try:
        current_status = str(current.value("metadata.status"))
    except KeyError:
        current_status = ""
    if current_status == C0B_FROZEN_STATUS:
        raise C0bError(
            f"{target}: the spec is already {C0B_FROZEN_STATUS} (canonical {current.sha256}); "
            "the flip runs once, and a later change needs a new version with a written reason "
            "(metadata.changes_need_new_version; [G p.9])",
            C0bRefusal.SPEC_ALREADY_FROZEN,
        )
    if measurement.spec_sha256 is None or current.sha256 != measurement.spec_sha256:
        raise C0bError(
            f"{target}: the spec's canonical hash {current.sha256} is not the hash the "
            f"measurement was made from ({measurement.spec_sha256}); the flip never writes the "
            "pins of a text it did not measure (a concurrent edit or a stale measurement is "
            "refused — re-run the measure stage)",
            C0bRefusal.SPEC_DRIFT,
        )
    file_digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if measurement.spec_file_sha256 is None or file_digest != measurement.spec_file_sha256:
        raise C0bError(
            f"{target}: the spec's bytes changed since the measurement (canonical "
            f"{current.sha256} unchanged, file {file_digest} against "
            f"{measurement.spec_file_sha256}); the flip records the before-hash of the text it "
            "actually flips, so a text that drifted — comments included — is re-measured, never "
            "spliced (C0b-19)",
            C0bRefusal.SPEC_DRIFT,
        )
    filled = apply_fills(text, fills)
    parsed = parse_search_spec(filled)
    # C6's own readers must accept the filled text and re-derive the pinned identity BEFORE it is
    # written: a broken pin set is refused here, never discovered after the real spec moved.
    require_round_trip(parsed)
    return FreezePlan(
        spec_path=str(target),
        before_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        after_sha256=parsed.sha256,
        filled_text=filled,
        fills=fills,
    )


def apply_freeze(plan: FreezePlan) -> str:
    """Stage, validate, then commit the flip (``os.replace``); a failure leaves no trace.

    The staged file is re-loaded and re-verified (**FROZEN_v1**, the planned canonical hash, C6's
    identity round trip) before it replaces the real spec, and the staging file is removed on any
    failure — a failed flip never leaves a ``.c0b-pending`` beside the spec or a half-flipped one
    in place.

    Raises:
        C0bError: ``STAGED_SPEC_INVALID`` (the staged text did not reproduce the planned hash).
        SearchSpecError, CampaignError: the loader's or C6's refusals on the staged text.
    """
    target = Path(plan.spec_path)
    pending = target.with_name(target.name + ".c0b-pending")
    try:
        pending.write_text(plan.filled_text, encoding="utf-8")
        staged = _load_c0b_frozen(pending)
        if staged.sha256 != plan.after_sha256:
            raise C0bError(
                f"{pending}: the staged flip's canonical hash {staged.sha256} is not the planned "
                f"{plan.after_sha256}; the real spec is left untouched",
                C0bRefusal.STAGED_SPEC_INVALID,
            )
        require_round_trip(staged)
        os.replace(pending, target)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise
    return plan.spec_path


def validate_frozen_spec(plan: FreezePlan) -> SearchSpec:
    """Re-load the frozen spec from disk, require ``FROZEN_v1`` and re-derive the manifest.

    Raises:
        SearchSpecError: the loader refuses the written file.
        CampaignError: C6's ``MANIFEST_NOT_FROZEN``/``SEED_MANIFEST_MISMATCH`` refusals.
    """
    spec = _load_c0b_frozen(plan.spec_path)
    require_round_trip(spec)
    return spec
