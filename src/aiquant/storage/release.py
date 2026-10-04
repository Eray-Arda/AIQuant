"""Normalized releases: ``normalized/<table>/<version>/`` [G p.7 "Dataset release rule"].

"A normalized release is published only after schema checks, duplicate reconciliation and a
coverage report. Corrections produce a new version." Design: ``specs/wp1_design.md`` 4.4.

A release is blocked (:class:`ReleaseBlockedError`, naming every missing or failing item) unless
all three pieces of evidence are supplied and the two checks passed. Publishing an existing
``(table, version)`` raises :class:`ReleaseVersionExistsError`: a correction is a new version.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq

from aiquant.registry.sqlite_events import Registry, ReleaseFile, ReleaseRecord
from aiquant.storage.errors import ReleaseBlockedError, ReleaseVersionExistsError
from aiquant.storage.snapshot import DEFAULT_RAW_ROOT, SnapshotStore, sha256_file
from aiquant.utc import to_utc_iso_z

__all__ = [
    "DEFAULT_NORMALIZED_ROOT",
    "RELEASE_MANIFEST_NAME",
    "CheckResult",
    "ReleaseRecord",
    "check_release_gate",
    "publish_release",
    "release_id_for",
]

DEFAULT_NORMALIZED_ROOT: Final = Path("data/normalized")
RELEASE_MANIFEST_NAME: Final = "release.json"

_TABLE_RE: Final = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_VERSION_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_PARQUET_NAME_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.parquet$")
_READ_ONLY_MODE: Final = 0o444


@dataclass(frozen=True)
class CheckResult:
    """Outcome of a release-gate check (schema check or duplicate-key reconciliation).

    Attributes:
        passed: Whether the check passed; must be a real ``bool`` (a truthy non-bool such as
            ``1`` or ``"yes"`` is rejected). A failed result is kept as evidence but blocks
            publication.
        summary: Non-empty one-line human-readable outcome.
        details: Non-empty, JSON-serializable supporting numbers (for example duplicate
            counts). A check that records no evidence is not accepted as a gate result.
            Serializability is enforced when the release is published.

    Raises:
        ValueError: on a non-bool ``passed``, blank ``summary`` or empty ``details``.
    """

    passed: bool
    summary: str
    details: Mapping[str, object]

    def __post_init__(self) -> None:
        if not isinstance(self.passed, bool):
            raise ValueError(f"passed must be a bool, got {type(self.passed).__name__}")
        if not isinstance(self.summary, str) or not self.summary.strip():
            raise ValueError("summary must be a non-empty string")
        if not isinstance(self.details, Mapping) or not self.details:
            raise ValueError("details must be a non-empty mapping")

    def as_record(self) -> dict[str, object]:
        """JSON-compatible form stored in the registry."""
        return {"passed": self.passed, "summary": self.summary, "details": dict(self.details)}


def release_id_for(table_name: str, version: str) -> str:
    """``"<table>@<version>"`` after validating both parts."""
    if not _TABLE_RE.fullmatch(table_name):
        raise ValueError(f"invalid table name {table_name!r}: must match [a-z][a-z0-9_]{{0,63}}")
    if not _VERSION_RE.fullmatch(version):
        raise ValueError(
            f"invalid version {version!r}: must match [A-Za-z0-9][A-Za-z0-9._-]{{0,63}}"
        )
    return f"{table_name}@{version}"


def check_release_gate(
    *,
    schema_check: CheckResult | None,
    duplicate_reconciliation: CheckResult | None,
    coverage_report_path: Path | None,
) -> list[str]:
    """Problems that block publication (empty list means the gate is open) [G p.7]."""
    problems: list[str] = []
    if schema_check is None:
        problems.append("schema check result is missing")
    elif not schema_check.passed:
        problems.append(f"schema check did not pass: {schema_check.summary}")
    if duplicate_reconciliation is None:
        problems.append("duplicate-key reconciliation result is missing")
    elif not duplicate_reconciliation.passed:
        problems.append(
            f"duplicate-key reconciliation did not pass: {duplicate_reconciliation.summary}"
        )
    if coverage_report_path is None:
        problems.append("coverage report path is missing")
    elif not coverage_report_path.is_file():
        problems.append(f"coverage report does not exist: {coverage_report_path}")
    elif coverage_report_path.stat().st_size == 0:
        problems.append(f"coverage report is empty: {coverage_report_path}")
    return problems


def publish_release(
    registry: Registry,
    *,
    table_name: str,
    version: str,
    parquet_files: Sequence[Path],
    input_snapshot_ids: Sequence[str],
    schema_check: CheckResult | None,
    duplicate_reconciliation: CheckResult | None,
    coverage_report_path: Path | None,
    code_commit: str,
    published_at_utc: datetime,
    normalized_root: Path | str = DEFAULT_NORMALIZED_ROOT,
    raw_root: Path | str = DEFAULT_RAW_ROOT,
) -> ReleaseRecord:
    """Publish ``normalized/<table_name>/<version>/`` once the gate is satisfied.

    Args:
        registry: Registry holding snapshots and receiving the release.
        table_name: Logical table, ``[a-z][a-z0-9_]{0,63}``.
        version: Release version, ``[A-Za-z0-9][A-Za-z0-9._-]{0,63}``.
        parquet_files: Parquet files to publish (copied; names must be unique, also when
            compared case-insensitively). Hashes and row counts are taken from the copies.
        input_snapshot_ids: Registered snapshots this release was derived from.
        schema_check: Schema check result (must have passed).
        duplicate_reconciliation: Duplicate-key reconciliation result (must have passed).
        coverage_report_path: Existing, non-empty coverage report file. Its absolute resolved
            path and SHA-256 are recorded.
        code_commit: Git commit of the code that produced the release.
        published_at_utc: Timezone-aware UTC publication time (explicit, not read from a clock).
        normalized_root: Normalized zone root (default ``data/normalized``).
        raw_root: Raw zone root used to re-verify every input snapshot (default
            ``data/raw``).

    Raises:
        ValueError: invalid names, naive/non-UTC time or empty ``code_commit``.
        ReleaseBlockedError: gate not satisfied; the message lists every problem.
        StorageError: an input snapshot no longer verifies against the registry
            (:class:`ChecksumMismatchError` or :class:`SnapshotIntegrityError`), checked
            after the gate and before anything is written.
        ReleaseVersionExistsError: ``(table_name, version)`` already published.
    """
    release_id = release_id_for(table_name, version)
    if not code_commit.strip():
        raise ValueError("code_commit must be a non-empty string")
    published_at = to_utc_iso_z(published_at_utc)

    problems = check_release_gate(
        schema_check=schema_check,
        duplicate_reconciliation=duplicate_reconciliation,
        coverage_report_path=coverage_report_path,
    )
    problems.extend(_input_problems(registry, input_snapshot_ids))
    problems.extend(_parquet_problems(parquet_files))
    if problems:
        raise ReleaseBlockedError(f"release {release_id} is blocked: " + "; ".join(problems))
    # Narrowing for the type checker: an empty problem list implies all three are present.
    if schema_check is None or duplicate_reconciliation is None or coverage_report_path is None:
        raise AssertionError("unreachable: gate returned no problems with missing evidence")

    store = SnapshotStore(registry, raw_root)
    for snapshot_id in sorted(set(input_snapshot_ids)):
        store.verify_snapshot(snapshot_id)

    root = Path(normalized_root)
    final_dir = root / table_name / version
    if registry.release_exists(table_name, version) or final_dir.exists():
        raise ReleaseVersionExistsError(
            f"release {release_id} already exists; a correction must use a new version"
        )

    table_dir = root / table_name
    table_dir.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=table_dir, prefix=".staging-"))
    try:
        files: list[ReleaseFile] = []
        for src in parquet_files:
            dest = staging / src.name
            shutil.copyfile(src, dest)
            # Everything recorded below comes from the copy that is published, not the source.
            sha256, size = sha256_file(dest)
            try:
                rows = int(pq.read_metadata(dest).num_rows)
            except (pa.ArrowException, OSError) as exc:
                raise ReleaseBlockedError(
                    f"release {release_id} is blocked: copied Parquet file {src.name!r} is "
                    f"unreadable: {type(exc).__name__}"
                ) from exc
            files.append(ReleaseFile(path=src.name, sha256=sha256, byte_size=size, row_count=rows))
            os.chmod(dest, _READ_ONLY_MODE)
        coverage_resolved = coverage_report_path.resolve()
        coverage_sha256, _ = sha256_file(coverage_resolved)
        record = ReleaseRecord(
            release_id=release_id,
            table_name=table_name,
            version=version,
            published_at_utc=published_at,
            input_snapshot_ids=tuple(sorted(input_snapshot_ids)),
            schema_check=schema_check.as_record(),
            duplicate_reconciliation=duplicate_reconciliation.as_record(),
            coverage_report_path=os.fspath(coverage_resolved),
            coverage_report_sha256=coverage_sha256,
            files=tuple(sorted(files, key=lambda f: f.path)),
            code_commit=code_commit,
        )
        manifest = staging / RELEASE_MANIFEST_NAME
        manifest.write_text(
            json.dumps(record.to_dict(), sort_keys=True, indent=2) + "\n", encoding="utf-8"
        )
        os.chmod(manifest, _READ_ONLY_MODE)

        renamed = False
        try:
            with registry.transaction():
                registry.register_release(record)
                os.rename(staging, final_dir)
                renamed = True
        except BaseException:
            if renamed and final_dir.exists() and not staging.exists():
                os.rename(final_dir, staging)
            raise
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return record


def _input_problems(registry: Registry, input_snapshot_ids: Sequence[str]) -> list[str]:
    if not input_snapshot_ids:
        return ["no input snapshot IDs given (a release must list its inputs)"]
    problems: list[str] = []
    if len(set(input_snapshot_ids)) != len(input_snapshot_ids):
        problems.append("input snapshot IDs contain duplicates")
    problems.extend(
        f"input snapshot {snapshot_id!r} is not registered"
        for snapshot_id in sorted(set(input_snapshot_ids))
        if registry.get_snapshot(snapshot_id) is None
    )
    return problems


def _parquet_problems(parquet_files: Sequence[Path]) -> list[str]:
    """Problems with the Parquet inputs: none given, bad/duplicate names, unreadable files."""
    if not parquet_files:
        return ["no Parquet files given"]
    problems: list[str] = []
    names = [p.name for p in parquet_files]
    if len(set(names)) != len(names):
        problems.append("Parquet file names are not unique")
    elif len({n.casefold() for n in names}) != len(names):
        problems.append("Parquet file names collide when compared case-insensitively")
    for path in parquet_files:
        if not _PARQUET_NAME_RE.fullmatch(path.name):
            problems.append(f"invalid Parquet file name {path.name!r}")
            continue
        try:
            pq.read_metadata(path)
        except (pa.ArrowException, OSError) as exc:
            problems.append(f"unreadable Parquet file {path}: {type(exc).__name__}")
    return problems
