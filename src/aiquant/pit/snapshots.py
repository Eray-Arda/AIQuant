"""Persistent snapshot access for the as-of join (WP7 P11, W10 invariant 2, D35).

[G p.7]: "Every run resolves all logical table names to exact snapshot IDs before evaluation ...
Reusing a cache with a changed mask or vendor revision must fail visibly." [G p.6]: "Appending
later statement versions must not alter an earlier replay unless the snapshot identifier
deliberately changes."

The join does not accept rows. It accepts a :class:`ReleaseSource`: a WP1 registry, an exact
release id (``<table>@<version>``) and the normalized-zone root. :func:`load_verified_release`
re-hashes every Parquet file of the release against the SHA-256, byte size and row count recorded
in the registry at publication, in the same read that decodes it (no check-then-read gap), and
validates the dataset. A release is immutable (publishing an existing ``(table, version)`` fails
in WP1), so one release id resolves to exactly one row set; appending rows is a new release.
There is no in-memory registry and no free-text snapshot label: the only identifier is the
registered release id.

A digest mismatch is a :class:`SnapshotContentMismatchError`; the join turns it into a
``rejected`` record with code ``SNAPSHOT_CONTENT_MISMATCH`` for every query. An unregistered
release raises :class:`UnknownSnapshotError`.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from aiquant.pit.model import RejectionCode, StatementVersion, validate_dataset
from aiquant.pit.parquet_io import read_statement_version_parquet_bytes
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.catalog import RunManifest
from aiquant.storage.errors import UnresolvedTableError

__all__ = [
    "ReleaseSource",
    "SnapshotContentMismatchError",
    "UnknownSnapshotError",
    "VerifiedRelease",
    "load_verified_release",
    "release_source_from_manifest",
]


class SnapshotContentMismatchError(ValueError):
    """The bytes on disk differ from the digest the registry recorded for the release."""

    code = RejectionCode.SNAPSHOT_CONTENT_MISMATCH

    def __init__(self, snapshot_id: str, message: str) -> None:
        super().__init__(f"{self.code.value}: snapshot {snapshot_id!r}: {message}")
        self.snapshot_id = snapshot_id
        self.detail = message


class UnknownSnapshotError(KeyError):
    """The release id is not registered in the WP1 registry."""


@dataclass(frozen=True)
class ReleaseSource:
    """Where a persistent release lives: registry, exact release id, normalized-zone root.

    Raises:
        ValueError: if ``release_id`` is not of the form ``<table>@<version>``.
        TypeError: if ``registry`` is not a WP1 :class:`Registry`.
    """

    registry: Registry
    release_id: str
    normalized_root: Path

    def __post_init__(self) -> None:
        if not isinstance(self.registry, Registry):
            raise TypeError(f"registry must be a WP1 Registry, got {type(self.registry).__name__}")
        parts = self.release_id.split("@") if isinstance(self.release_id, str) else []
        if len(parts) != 2 or not all(parts):
            raise ValueError(
                f"release_id must be an exact '<table>@<version>' WP1 release id, "
                f"got {self.release_id!r}"
            )
        object.__setattr__(self, "normalized_root", Path(self.normalized_root))


@dataclass(frozen=True)
class VerifiedRelease:
    """The rows of one release after the digest check and dataset validation.

    ``content_digest`` is the SHA-256 of the canonical JSON of the registered per-file
    ``(path, sha256, byte_size, row_count)`` entries; it identifies the exact content.
    """

    release_id: str
    content_digest: str
    rows: tuple[StatementVersion, ...]


def load_verified_release(source: ReleaseSource) -> VerifiedRelease:
    """Read a release, verify its recorded digests and validate the dataset (D35).

    Raises:
        UnknownSnapshotError: the release id is not registered.
        SnapshotContentMismatchError: a file is missing, or its SHA-256, byte size or row count
            differs from the registry record.
        StatementVersionSchemaError: a file is not a valid ``statement_version`` Parquet file,
            a row is invalid, or the dataset has a duplicate key or row_id.
    """
    record = source.registry.get_release(source.release_id)
    if record is None:
        raise UnknownSnapshotError(source.release_id)
    directory = source.normalized_root / record.table_name / record.version
    rows: list[StatementVersion] = []
    for entry in sorted(record.files, key=lambda f: f.path):
        path = directory / entry.path
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise SnapshotContentMismatchError(
                source.release_id, f"release file {entry.path!r} cannot be read: {exc}"
            ) from exc
        sha256 = hashlib.sha256(data).hexdigest()
        if sha256 != entry.sha256 or len(data) != entry.byte_size:
            raise SnapshotContentMismatchError(
                source.release_id,
                f"release file {entry.path!r} differs from the registry record "
                f"(expected sha256={entry.sha256} size={entry.byte_size}, "
                f"found sha256={sha256} size={len(data)})",
            )
        file_rows = read_statement_version_parquet_bytes(data)
        if len(file_rows) != entry.row_count:
            raise SnapshotContentMismatchError(
                source.release_id,
                f"release file {entry.path!r} has {len(file_rows)} rows, registry recorded "
                f"{entry.row_count}",
            )
        rows.extend(file_rows)
    digest_text = json.dumps(
        [
            [f.path, f.sha256, f.byte_size, f.row_count]
            for f in sorted(record.files, key=lambda f: f.path)
        ],
        separators=(",", ":"),
    )
    return VerifiedRelease(
        release_id=source.release_id,
        content_digest=hashlib.sha256(digest_text.encode("ascii")).hexdigest(),
        rows=validate_dataset(rows),
    )


def release_source_from_manifest(
    registry: Registry,
    manifest: RunManifest,
    logical_name: str,
    *,
    normalized_root: Path | str,
) -> ReleaseSource:
    """The :class:`ReleaseSource` a WP1 ``RunManifest`` binds to ``logical_name`` ([G p.7]).

    Raises:
        UnresolvedTableError: the run did not resolve that logical name, or it resolved to a
            raw snapshot rather than a normalized release.
    """
    table = manifest.get(logical_name)
    if table.kind != "release":
        raise UnresolvedTableError(
            f"logical table {logical_name!r} resolves to a {table.kind}, not a normalized release"
        )
    return ReleaseSource(registry, table.resolved_id, Path(normalized_root))
