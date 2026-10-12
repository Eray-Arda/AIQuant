"""``make c0b``: the C0b dry run, the evidence write and the spec freeze (design §6).

Phases (``--phase``):

* ``measure`` (the default) — read-only: measure the partition lock from the committed PB1 matrix,
  MERNE from the frozen PB5 report + freeze, and the drawn certification manifest when
  ``--manifest-id``/``--manifest-frozen-at`` are declared. Prints a compact summary (or the full
  JSON with ``--json``) and every collected refusal; exits 2 while a block is unavailable — an
  honest incomplete C0b, never a fake success.
* ``write`` — write the ``reports/gate_c/c0b/`` artifacts (refuses unless all three blocks are
  measured). Writes no spec file.
* ``freeze`` — write the artifacts, apply the enumerated fills to the spec, write it atomically,
  re-load it through the real loader, require ``FROZEN_v1`` and re-derive the drawn manifest
  through C6's own readers (C6-A3/C6-R13).

Two runs of any phase on identical inputs print identical bytes: nothing here reads a clock, and
the manifest's freeze instant is a declared input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from aiquant.campaigns.errors import CampaignError
from aiquant.holdout.seal import SealedAccessError
from aiquant.search.c0b import (
    ARTIFACT_FILES,
    DEFAULT_OUT_DIR,
    DEFAULT_SPEC_PATH,
    C0bError,
    C0bMeasurement,
    apply_freeze,
    measure,
    plan_freeze,
    validate_frozen_spec,
    write_artifacts,
)
from aiquant.search.merne import DEFAULT_FREEZE_PATH, DEFAULT_REPORT_PATH, MerneError
from aiquant.search.partition import DEFAULT_MATRIX_PATH, PartitionLockError
from aiquant.search.spec import SearchSpecError
from aiquant.search.spec_fill import SpecFillError

__all__ = ["EXIT_OK", "EXIT_REFUSED", "PHASES", "main"]

EXIT_OK: Final = 0
EXIT_REFUSED: Final = 2
PHASE_MEASURE: Final = "measure"
PHASE_WRITE: Final = "write"
PHASE_FREEZE: Final = "freeze"
PHASES: Final[tuple[str, ...]] = (PHASE_MEASURE, PHASE_WRITE, PHASE_FREEZE)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m aiquant.search.c0b_cli",
        description="C0b: the measured partition lock, MERNE, the seed manifest and the spec flip.",
    )
    parser.add_argument("--phase", default=PHASE_MEASURE, choices=PHASES)
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX_PATH)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT_PATH)
    parser.add_argument("--freeze-manifest", type=Path, default=DEFAULT_FREEZE_PATH)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--manifest-id", default=None)
    parser.add_argument("--manifest-frozen-at", default=None)
    parser.add_argument(
        "--json",
        action="store_true",
        help="print the full measurement mapping (deterministic) instead of the summary",
    )
    return parser


def _summary(measurement: C0bMeasurement, *, phase: str) -> list[str]:
    lines = [
        f"phase: {phase}",
        f"spec: {measurement.spec_path}",
        f"status: {measurement.spec_status}",
        f"sha256: {measurement.spec_sha256}",
        f"spec_file_sha256: {measurement.spec_file_sha256}",
    ]
    if measurement.lock is not None:
        lock = measurement.lock
        lines.append(
            f"partition_lock: {lock.first_discovery_date.isoformat()} .. "
            f"{lock.market_data_cutoff.isoformat()} ({lock.panel_months} panel months, "
            f"{lock.discovery_blocks} discovery blocks), matrix digest {lock.matrix_sha256}"
        )
    if measurement.merne is not None:
        lines.append(
            f"merne: drag {measurement.merne.fills()['merne.measured_daily_cost_drag']} over "
            f"{measurement.merne.drag.days_covered} discovery days -> MERNE "
            f"{measurement.merne.fills()['merne.merne_value']}"
        )
    if measurement.manifest is not None:
        identity = measurement.manifest.identity
        lines.append(
            f"certification_manifest: {identity.manifest_id} frozen at {identity.frozen_at} "
            f"sha256 {identity.sha256}"
        )
    for _code, message in measurement.refusals:
        # the refusal's message already carries its code (the ``CODE: text`` constructor)
        lines.append(f"refused: {message}")
    lines.append(f"complete: {str(measurement.complete).lower()}")
    return lines


def _write_lines(out_dir: Path, after: str | None) -> list[str]:
    lines = [f"out_dir: {out_dir}"]
    for name in ARTIFACT_FILES:
        path = out_dir / name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"wrote {path} sha256={digest}")
    lines.append(f"spec_sha256_after: {after}")
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    """Run one C0b phase; print the result; exit 2 on any refusal."""
    args = _build_parser().parse_args(argv)
    try:
        measurement = measure(
            spec_path=args.spec,
            matrix_path=args.matrix,
            report_path=args.report,
            freeze_path=args.freeze_manifest,
            manifest_id=args.manifest_id,
            manifest_frozen_at=args.manifest_frozen_at,
        )
        if args.phase == PHASE_MEASURE:
            if args.json:
                payload = json.dumps(
                    measurement.as_mapping(), sort_keys=True, indent=2, ensure_ascii=False
                )
                sys.stdout.write(payload + "\n")
            else:
                sys.stdout.write(
                    "".join(line + "\n" for line in _summary(measurement, phase=args.phase))
                )
            return EXIT_OK if measurement.complete else EXIT_REFUSED
        if not measurement.complete:
            sys.stdout.write(
                "".join(line + "\n" for line in _summary(measurement, phase=args.phase))
            )
            sys.stderr.write(
                "REFUSED: the phase needs a complete measurement (the partition lock, MERNE and "
                "the drawn certification manifest)\n"
            )
            return EXIT_REFUSED
        if args.phase == PHASE_WRITE:
            write_artifacts(measurement, out_dir=args.out_dir)
            sys.stdout.write(
                "".join(line + "\n" for line in _summary(measurement, phase=args.phase))
            )
            sys.stdout.write("".join(line + "\n" for line in _write_lines(args.out_dir, None)))
            return EXIT_OK
        # the freeze flips FIRST (staged, verified, committed), then writes the artifacts that
        # name that exact flip: a failed flip can never leave artifacts asserting a freeze that
        # did not happen, and a successful flip is recoverable by re-running --phase write
        plan = plan_freeze(measurement, spec_path=args.spec)
        apply_freeze(plan)
        spec = validate_frozen_spec(plan)
        write_artifacts(
            measurement,
            out_dir=args.out_dir,
            spec_sha256_before=plan.before_sha256,
            spec_sha256_after=plan.after_sha256,
        )
        lines = _summary(measurement, phase=args.phase)
        lines += _write_lines(args.out_dir, plan.after_sha256)
        lines += [
            f"frozen: {plan.spec_path}",
            f"spec_sha256_before: {plan.before_sha256}",
            f"spec_sha256_after: {plan.after_sha256}",
            f"fills: {len(plan.fills)}",
        ]
        lines.extend(f"filled {fill.path} = {fill.value}" for fill in plan.fills)
        lines.append(
            f"verified: status={spec.value('metadata.status')} and C6's frozen manifest identity "
            "round trip (require_manifest_identity)"
        )
        sys.stdout.write("".join(line + "\n" for line in lines))
        return EXIT_OK
    except (
        C0bError,
        PartitionLockError,
        MerneError,
        SpecFillError,
        SearchSpecError,
        CampaignError,
        SealedAccessError,
        OSError,
        # the CLI boundary: any remaining ValueError (a malformed input that no reader typed yet)
        # is refused with its message, never leaked as a traceback (design §5)
        ValueError,
    ) as exc:
        sys.stderr.write(f"REFUSED: {exc}\n")
        return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
