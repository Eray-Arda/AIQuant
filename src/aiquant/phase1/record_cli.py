"""``make phase1-record``: write or check the Phase-1 record and the shortlist freeze.

The campaign CLI's shape (``aiquant.campaigns.cli --command ...``): a flat parser with a
``--command`` selector. ``record`` builds from the read-only inputs and writes the four artifacts
under ``reports/phase1/``; ``check`` rebuilds them in memory and compares every byte with the
committed files. ``--check`` is an alias for ``--command check`` (the design note's "``--check``
mode").

Exit codes: 0 ok, 1 check mismatch, 2 input missing, 3 refused (the campaign CLI's convention).
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from aiquant.phase1.record import (
    ARTIFACT_NAMES,
    DEFAULT_DATA_ROOT,
    DEFAULT_EXCEPTIONS,
    DEFAULT_GATE_C_MANIFEST,
    DEFAULT_GATE_C_RECORD,
    DEFAULT_REPORTS_DIR,
    DEFAULT_SPEC,
    REPORTS_SUBDIR,
    Phase1Artifacts,
    Phase1RecordError,
    build_artifacts,
    check_artifacts,
    write_artifacts,
)

__all__ = ["EXIT_FAILED", "EXIT_INPUT_MISSING", "EXIT_OK", "EXIT_REFUSED", "build_parser", "main"]

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_INPUT_MISSING: Final = 2
EXIT_REFUSED: Final = 3

_COMMANDS: Final = ("record", "check")


def build_parser() -> argparse.ArgumentParser:
    """The flat parser (the campaign CLI's shape: no subcommands)."""
    parser = argparse.ArgumentParser(
        prog="python -m aiquant.phase1.record_cli",
        description=(
            "Build or check the Phase-1 record (P6) and the shortlist freeze (P3) from the "
            "read-only campaign records and registry."
        ),
    )
    parser.add_argument("--command", default="record", choices=_COMMANDS)
    parser.add_argument(
        "--check",
        action="store_true",
        help="alias for --command check: regenerate in memory and compare byte-for-byte",
    )
    parser.add_argument(
        "--data-root",
        default=str(DEFAULT_DATA_ROOT),
        help="the read-only data root (default: <repo>/data; override when data is not in-tree)",
    )
    parser.add_argument(
        "--reports-dir",
        default=str(DEFAULT_REPORTS_DIR),
        help="the reports root; the artifacts are written to <reports-dir>/phase1/",
    )
    parser.add_argument("--spec", default=str(DEFAULT_SPEC))
    parser.add_argument("--gate-c-record", default=str(DEFAULT_GATE_C_RECORD))
    parser.add_argument("--gate-c-manifest", default=str(DEFAULT_GATE_C_MANIFEST))
    parser.add_argument("--exceptions", default=str(DEFAULT_EXCEPTIONS))
    return parser


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _run_check(artifacts: Phase1Artifacts, reports_dir: Path) -> int:
    mismatches = check_artifacts(artifacts, reports_dir)
    if mismatches:
        for mismatch in mismatches:
            sys.stderr.write(f"MISMATCH: {mismatch}\n")
        return EXIT_FAILED
    for name in ARTIFACT_NAMES:
        raw = artifacts.files[name]
        sys.stdout.write(f"check {REPORTS_SUBDIR.as_posix()}/{name} sha256={_sha256(raw)}\n")
    sys.stdout.write("check: all artifacts match the regeneration\n")
    return EXIT_OK


def _run_record(artifacts: Phase1Artifacts, reports_dir: Path) -> int:
    paths = write_artifacts(artifacts, reports_dir)
    for path in paths:
        raw = path.read_bytes()
        sys.stdout.write(f"wrote {path} sha256={_sha256(raw)}\n")
    sys.stdout.write(
        f"content assertions: {'passed' if not artifacts.content_failures else 'FAILED'}\n"
    )
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """The entry point: ``record`` writes, ``check`` compares; both print the artifact hashes."""
    args = build_parser().parse_args(argv)
    command = "check" if args.check else args.command
    try:
        artifacts = build_artifacts(
            data_root=Path(args.data_root),
            reports_dir=Path(args.reports_dir),
            spec_path=Path(args.spec),
            gate_c_record_path=Path(args.gate_c_record),
            gate_c_manifest_path=Path(args.gate_c_manifest),
            exceptions_path=Path(args.exceptions),
        )
        reports_dir = Path(args.reports_dir)
        if command == "check":
            return _run_check(artifacts, reports_dir)
        return _run_record(artifacts, reports_dir)
    except Phase1RecordError as exc:
        sys.stderr.write(f"REFUSED: {exc}\n")
        return EXIT_REFUSED
    except (FileNotFoundError, OSError) as exc:
        sys.stderr.write(f"INPUT MISSING: {exc}\n")
        return EXIT_INPUT_MISSING


if __name__ == "__main__":
    raise SystemExit(main())
