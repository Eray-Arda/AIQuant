"""Real-data phase 1: counts and signal distributions of the latest normalized releases.

``python -m aiquant.runs.counts_cli`` (``make runner-counts``) loads the FROZEN calibration spec
(D66: refused otherwise), resolves the release ids and verifies the file digests, builds the world
(SEC security types, identifier map, split evidence), runs :func:`aiquant.runs.phase1.run_phase1`
for every month-end of the export and writes

* ``reports/runner/counts_and_distributions.json`` and ``.md`` (committed aggregates, no return, no
  performance; the header stores the release ids, the code commit, the spec SHA-256 and the counts
  of every open case: U-R12, D74/U26, U23);
* ``data/reports/runner/security_months.parquet`` (gitignored detail).

Run it twice: the printed SHA-256 of the report files must not change (determinism). Nothing here
touches the network, ``.env`` or a secret; a failed run writes nothing.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from aiquant.equity.calibration import DEFAULT_SPEC_PATH, load_frozen_calibration_spec
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.provenance import code_commit, source_digest
from aiquant.runs.real import (
    build_real_world,
    cross_check_wp8_report,
    decision_dates_for,
    resolve_releases,
)
from aiquant.runs.report import (
    build_report,
    canonical_json,
    detail_frame,
    render_markdown,
    sha256_bytes,
    write_atomic,
)
from aiquant.runs.results import Phase1Result
from aiquant.storage.snapshot import sha256_file

__all__ = ["main"]

#: Fractions longer than this many characters are published as length + SHA-256 (design 4.3).
MAX_FRACTION_CHARS = 200


def _say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def write_outputs(
    result: Phase1Result, header: Mapping[str, Any], out_dir: Path, detail_dir: Path
) -> dict[str, str]:
    """Build every artifact in memory first, then write them atomically; returns their SHA-256.

    The JSON and markdown report (committed aggregates) go to ``out_dir``, the typed detail
    parquet (gitignored) to ``detail_dir``. Nothing is written if building any artifact fails.
    """
    report = build_report(result, header, max_fraction_chars=MAX_FRACTION_CHARS)
    json_bytes = canonical_json(report).encode("utf-8")
    md_bytes = render_markdown(report).encode("utf-8")
    detail = detail_frame(result)
    detail_path = detail_dir / "security_months.parquet"
    detail_dir.mkdir(parents=True, exist_ok=True)
    detail_tmp = detail_path.with_suffix(".parquet.tmp")
    try:
        detail.write_parquet(detail_tmp)
        detail_tmp.replace(detail_path)
    except BaseException:
        detail_tmp.unlink(missing_ok=True)
        raise
    write_atomic(out_dir / "counts_and_distributions.json", json_bytes)
    write_atomic(out_dir / "counts_and_distributions.md", md_bytes)
    detail_digest, _size = sha256_file(detail_path)
    return {
        "json": sha256_bytes(json_bytes),
        "md": sha256_bytes(md_bytes),
        "detail": detail_digest,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Run phase 1 on the real export. Exit status 0 on success."""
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
    parameters = Phase1Parameters.from_spec(spec)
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
    result = run_phase1(world, dates, parameters, progress=_say)
    cross_check = cross_check_wp8_report(
        args.wp8_report,
        result,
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
    }
    hashes = write_outputs(result, header, args.out_dir, args.detail_dir)
    _say(
        f"months={len(result.months)} wp8_cross_check={cross_check['status']} "
        f"elapsed={time.monotonic() - started:.1f}s\n"
        f"counts_and_distributions.json sha256={hashes['json']}\n"
        f"counts_and_distributions.md sha256={hashes['md']}\n"
        f"security_months.parquet sha256={hashes['detail']}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
