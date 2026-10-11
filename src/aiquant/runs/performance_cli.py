"""Real-data phase 2a: the academic gross close-to-close performance of the newest release.

``python -m aiquant.runs.performance_cli`` (``make runner-performance``) loads the FROZEN
calibration spec (D66: refused otherwise), resolves the release ids and verifies the file digests
(D35), builds the world (SEC security types, identifier map, split evidence), runs phase 1 (counts
and signal distributions first, [G p.10]) and then phase 2a on the same world, and writes

* ``reports/runner/performance.json`` and ``.md``: the committed AGGREGATE summary (per factor and
  decision date: the leg counts, ``R_high``, ``R_low``, the economic factor spread, the funded
  research portfolio, the three D55 recovery cases of a terminal exposure, the cumulative series,
  the D79 (b) holding flags with the kept return, the stale/terminal counts and the header
  provenance: release ids, file digests, code commit, spec SHA-256 and status, decision dates);
* ``data/reports/runner/performance_detail.parquet`` (gitignored, like every ``data/`` output): one
  row per leg name with its exact start/end prices, dividends, holding return and derivation; the
  committed header references it by path, SHA-256 and row count. The per-name detail never goes
  into the committed report;
* no cost, borrow or account number is computed here (that is phase 2b).

Run it twice: the printed SHA-256 of the report files must not change (determinism). Nothing here
touches the network, ``.env`` or a secret; a failed run writes nothing.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from aiquant.equity.calibration import DEFAULT_SPEC_PATH, load_frozen_calibration_spec
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.phase2a import (
    Phase2aParameters,
    performance_counts,
    run_phase2a,
    write_performance_outputs,
)
from aiquant.runs.provenance import code_commit, source_digest
from aiquant.runs.real import (
    build_real_world,
    cross_check_wp8_report,
    decision_dates_for,
    resolve_releases,
)
from aiquant.storage.snapshot import sha256_file

__all__ = ["main"]

#: Fractions longer than this many characters are published as length + SHA-256 (the phase-1 rule).
MAX_FRACTION_CHARS = 200


def _say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def main(argv: Sequence[str] | None = None) -> int:
    """Run the academic performance path on the real export. Exit status 0 on success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--normalized-root", type=Path, default=Path("data/normalized"))
    parser.add_argument("--version", default=None, help="release version (default: newest common)")
    parser.add_argument(
        "--sec-index", type=Path, default=Path("data/work/wp8/sec_submissions_index.json")
    )
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument("--wp8-report", type=Path, default=Path("reports/wp8/universe_counts.json"))
    parser.add_argument("--out-dir", type=Path, default=Path("reports/runner"))
    parser.add_argument("--detail-dir", type=Path, default=Path("data/reports/runner"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when the runner code or the spec is not committed",
    )
    args = parser.parse_args(argv)
    started = time.monotonic()

    spec = load_frozen_calibration_spec(args.spec)  # D66: before any data is touched
    phase1_parameters = Phase1Parameters.from_spec(spec)
    parameters = Phase2aParameters.from_spec(spec)
    commit = code_commit(args.repo_root, allow_dirty=args.allow_dirty)
    releases = resolve_releases(args.normalized_root, args.registry, args.version)
    _say(f"release version {releases.version}; code commit {commit}")
    world, sec_facts = build_real_world(
        releases,
        sec_index_path=args.sec_index,
        registry_path=args.registry,
        raw_root=args.raw_root,
    )
    _say(f"world built in {time.monotonic() - started:.1f}s")
    dates = decision_dates_for(world)
    phase1 = run_phase1(world, dates, phase1_parameters, progress=_say)
    result = run_phase2a(world, phase1, parameters, progress=_say)
    cross_check = cross_check_wp8_report(
        args.wp8_report,
        phase1,
        release_ids=releases.release_ids,
        spec_sha256=spec.sha256,
    )
    sec_index_digest, _size = sha256_file(args.sec_index)
    header: dict[str, Any] = {
        "run_kind": "real_data",
        "release_version": releases.version,
        "release_ids": dict(sorted(releases.release_ids.items())),
        "release_file_sha256": dict(sorted(releases.sha256.items())),
        "release_input_snapshot_ids": {
            table: list(ids) for table, ids in sorted(releases.input_snapshot_ids.items())
        },
        "run_manifest_data_version": releases.run_manifest_data_version,
        "calibration_spec": {
            "path": args.spec.as_posix(),
            "status": parameters.spec_status,
            "sha256": spec.sha256,
            "parameters_checked_against_code": [
                {"path": path, "value": value} for path, value in parameters.checked.items()
            ],
        },
        "code_commit": commit,
        "code_source_sha256": source_digest(Path(__file__).resolve().parents[1]),
        "sec_submissions_index_sha256": sec_index_digest,
        **sec_facts,
        "wp8_cross_check": cross_check,
        "phase1_stages": list(phase1.stages),
    }
    hashes = write_performance_outputs(
        result, header, args.out_dir, args.detail_dir, max_fraction_chars=MAX_FRACTION_CHARS
    )
    counts = performance_counts(result)
    _say(
        f"factor-months={len(result.months)} "
        f"stale_marks={counts['total_stale_marks']} "
        f"terminal_events={counts['total_terminal_events']} "
        f"holding_flags={counts['total_holding_flags']} "
        f"missing_months={counts['total_months_missing_unavailable_rebalance']} "
        f"beyond_data_months={counts['total_months_holding_month_beyond_data']} "
        f"elapsed={time.monotonic() - started:.1f}s\n"
        f"performance.json sha256={hashes['json']}\n"
        f"performance.md sha256={hashes['md']}\n"
        f"performance_detail.parquet sha256={hashes['detail']}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
