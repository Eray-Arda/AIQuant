"""``make nulls``: generate the C5 worlds and run the structural-trap suite (deterministic).

Design: ``specs/c5_design.md`` section 9 and plan section 8. The command prints, for every world,
its manifest hash and tables hash (run it twice: the printed values must not change), the
zero-edge world's coherence verdict and shuffle-enumeration counts, the PD45 moment-fit report
(measured ``null`` with its reason until C0b), the trap suite's outcomes and the S28 runtime
sizing. It reads only the frozen documents (``specs/search_spec.yaml``) and writes nothing.

Exit codes: 0 = every world and trap agreed; 1 = a world or a trap contradicted its own record;
2 = an input was missing (the spec or the c3 fixture directory the accounting replay consumes).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from collections.abc import Callable, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

from aiquant.holdout.seal import AccessContext, Region
from aiquant.nulls.gates import WorldGateReport, not_applicable
from aiquant.nulls.generator import enumerate_two_row_shuffles
from aiquant.nulls.manifest import (
    RuntimeSizing,
    WorldManifest,
    principal_design_set,
    require_campaign_error_set,
    runtime_sizing,
)
from aiquant.nulls.traps import trap_suite
from aiquant.nulls.worlds.accounting import C3_FIXTURE_DIR, accounting_world
from aiquant.nulls.worlds.broken_link import broken_link_world
from aiquant.nulls.worlds.common import synthetic_calendar
from aiquant.nulls.worlds.cross_sectional import cross_sectional_null
from aiquant.nulls.worlds.friction import friction_world
from aiquant.nulls.worlds.funding import funding_null_world
from aiquant.nulls.worlds.leakage import leakage_world
from aiquant.nulls.worlds.planted import planted_edge_world
from aiquant.nulls.worlds.zero_edge import zero_edge_world
from aiquant.search.dsl import DslLimits, load_limits
from aiquant.search.spec import SearchSpec, load_search_spec

__all__ = ["EXIT_FAILED", "EXIT_INPUT_MISSING", "EXIT_OK", "main"]

EXIT_OK: int = 0
EXIT_FAILED: int = 1
EXIT_INPUT_MISSING: int = 2

_REPO = Path(__file__).resolve().parents[3]
_SPEC = _REPO / "specs" / "search_spec.yaml"


def _campaign_gate(world: Any, world_id: str) -> WorldGateReport:
    """The pre-campaign gate of one world (the report form; never raises)."""
    gate: Callable[[], WorldGateReport] | None = getattr(world, "campaign_gate", None)
    if gate is None:
        return not_applicable(
            world_id,
            "the world carries no zero-edge innovation tape: the shuffle-detection family is "
            "defined on the zero-edge construction",
        )
    report: WorldGateReport = gate()
    return report


def _gate_lines(reports: Sequence[WorldGateReport]) -> list[str]:
    """The [G p.24]/PD38 pre-campaign gate of every world, one line each (C5 §5.3)."""
    return [
        f"gate {report.world_id:5s} applicable={report.applicable!s:5s} "
        f"coherent={report.coherent!s:5s} enumerated={report.enumerated!s:5s} "
        f"family={report.family_size if report.family_size is not None else '-':<4} "
        f"single_row_undetected="
        f"{report.single_row.total_undetected_alternatives if report.single_row else '-'} "
        f"two_row_undetected="
        f"{report.two_row.total_undetected_alternatives if report.two_row else '-'} "
        f"passed={'n/a' if not report.applicable else str(report.passed)}"
        + ("" if report.note is None else f" note={report.note}")
        for report in reports
    ]


def _world_lines(manifests: Sequence[WorldManifest]) -> list[str]:
    lines: list[str] = []
    for manifest in manifests:
        seed = (
            str(manifest.seed)
            if manifest.seed is not None
            else f"null({manifest.seed_null_reason})"
        )
        lines.append(
            f"world {manifest.world_id:5s} role={manifest.design_role:22s} "
            f"campaign_error={manifest.counts_toward_campaign_error!s:5s} "
            f"seed={seed:32s} tables={manifest.tables_hash[:16]} "
            f"manifest={manifest.sha256()[:16]}"
        )
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    """Generate the worlds, run the traps and print the deterministic record."""
    parser = argparse.ArgumentParser(
        prog="python -m aiquant.nulls.cli",
        description="C5 null worlds, generators, coherence gates and the structural-trap suite.",
    )
    parser.add_argument(
        "--spec", type=Path, default=_SPEC, help="the frozen search spec (default: specs/...)"
    )
    parser.add_argument(
        "--repo-root", type=Path, default=_REPO, help="the repository root (for the c3 replay)"
    )
    parser.add_argument(
        "--sealed-root",
        type=Path,
        default=None,
        help=(
            "the sealed-results root the holdout-path trap probes (default: a synthetic root under "
            "the temporary directory, outside the repository; the module outside holdout/ never "
            "holds the real root, so the C1 static guard stays satisfied)"
        ),
    )
    parser.add_argument(
        "--plant-shift",
        default="1/10000",
        help=(
            "the W-PE plant shift as an exact fraction; an ILLUSTRATIVE scale for this smoke run "
            "(the project value is C0b's measured MERNE, PD46, and is recorded per PD50 cell by C6)"
        ),
    )
    args = parser.parse_args(argv)
    try:
        spec: SearchSpec = load_search_spec(args.spec)
        limits: DslLimits = load_limits(args.spec)
    except OSError as exc:
        sys.stderr.write(f"INPUT MISSING: {exc}\n")
        return EXIT_INPUT_MISSING

    zero_edge = zero_edge_world()
    broken_link = broken_link_world(zero_edge)
    cross_sectional = cross_sectional_null(zero_edge)
    funding = funding_null_world(zero_edge)
    # The planted world's shift is a declared input (the fixture's own ``rate_f`` pattern): the
    # CLI-scale value is illustrative and labelled; C6 supplies the measured MERNE per PD50 cell.
    planted = planted_edge_world(Fraction(args.plant_shift))
    leakage = leakage_world(planted)
    friction = friction_world()
    accounting = accounting_world(args.repo_root)
    if not (args.repo_root / C3_FIXTURE_DIR).is_dir():
        sys.stderr.write(f"INPUT MISSING: {args.repo_root / C3_FIXTURE_DIR}\n")
        return EXIT_INPUT_MISSING

    manifests = [
        accounting.manifest(),
        zero_edge.manifest(),
        broken_link.manifest(),
        cross_sectional.manifest(),
        planted.manifest(),
        leakage.manifest(),
        funding.manifest(),
        friction.manifest(),
    ]
    principal = (
        zero_edge.manifest(),
        broken_link.manifest(),
        cross_sectional.manifest(),
        funding.manifest(),
    )
    try:
        require_campaign_error_set(principal)
    except Exception as exc:  # pragma: no cover - the declared set is principal by construction
        sys.stderr.write(f"REFUSED: {exc}\n")
        return EXIT_FAILED

    verdict = zero_edge.verdict()
    enumeration = zero_edge.shuffle_enumeration()
    two_row = enumerate_two_row_shuffles(
        zero_edge.tape, zero_edge.tape.parameters.declared_factor_path()
    )
    sizing: RuntimeSizing = runtime_sizing(spec, wze_cells=zero_edge.tape.days * 4)
    world_gates = [
        _campaign_gate(accounting, "W-ACC"),
        _campaign_gate(zero_edge, "W-ZE"),
        _campaign_gate(broken_link, "W-BL"),
        _campaign_gate(cross_sectional, "W-XS"),
        _campaign_gate(planted, "W-PE"),
        _campaign_gate(leakage, "W-LK"),
        _campaign_gate(funding, "W-FN"),
        _campaign_gate(friction, "W-FR"),
    ]
    refused = [report for report in world_gates if report.applicable and not report.passed]
    if refused:
        sys.stderr.write(
            "REFUSED: the pre-campaign gate failed for "
            + ", ".join(report.world_id for report in refused)
            + " (a campaign never starts on a world that is not coherent, not an enumerated "
            "realization, or not detected; C5 section 5.3)\n"
        )
        return EXIT_FAILED

    context = AccessContext.for_evaluator(
        synthetic_calendar(None), declared_region=Region.DISCOVERY
    )
    # the sealed-results root is held only by aiquant/holdout/: this module takes it as an
    # argument (a synthetic root by default) and never names or constructs the real one (PD51)
    sealed_root = args.sealed_root or (Path(tempfile.gettempdir()) / "c5-sealed-synthetic")
    outcomes = trap_suite(
        limits=limits,
        context=context,
        sealed_root=sealed_root,
        sealed_target=sealed_root / "synthetic" / "W-ZE" / "daily_net_returns.csv",
        world=zero_edge,
    )

    lines: list[str] = []
    lines.append(f"spec: {args.spec} ({spec.value('metadata.status')})")
    lines.extend(_world_lines(manifests))
    lines.append(
        "zero-edge gates: "
        f"G1={verdict.g1_zero_mean} G2={verdict.g2_factor_path} "
        f"G3={verdict.g3_clustering} G4={verdict.g4_risk_structure} "
        f"passed={verdict.gates_passed}/4 verdict={'coherent' if verdict.coherent else 'DETECTED'}"
    )
    lines.append(
        "shuffle enumeration (single-row family): "
        f"arrangements={enumeration.total_arrangements} "
        f"detected={enumeration.total_detected} "
        f"undetected_alternatives={enumeration.total_undetected_alternatives} "
        f"tolerance={enumeration.tolerance}"
    )
    lines.append(
        "shuffle enumeration (two-row family, published): "
        f"arrangements={two_row.total_arrangements} "
        f"passing={two_row.total_passing} "
        f"identities={two_row.passing_identities} "
        f"undetected_alternatives={two_row.total_undetected_alternatives} "
        "(outside the single-row tolerance; three-or-more-row families are not enumerated: "
        "see specs/c5_design.md section 5.3)"
    )
    lines.extend(_gate_lines(world_gates))
    lines.extend(
        f"fit {row.moment:28s} measured={row.measured} "
        f"({row.measured_null_reason}) fitted={row.fitted} "
        f"tolerance={row.tolerance} ({row.tolerance_null_reason}) within={row.within}"
        for row in zero_edge.fit_report()
    )
    lines.extend(
        f"trap {outcome.trap:30s} stage={outcome.stage:18s} code={outcome.code} "
        f"owner={outcome.owner}"
        for outcome in outcomes
    )
    lines.append(
        "runtime sizing: "
        f"certification={sizing.certification_campaigns} "
        f"calibration={sizing.calibration_campaigns} power_runs={sizing.power_runs} "
        f"tape_cells_wze={sizing.world_tape_cells_wze} tape_cells_wpe={sizing.world_tape_cells_wpe}"
    )
    lines.append("campaign error set: " + ",".join(row.world_id for row in principal_design_set()))
    lines.append("nulls: OK")
    sys.stdout.write("".join(line + "\n" for line in lines))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
