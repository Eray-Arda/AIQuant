"""Snapshot-content registry: one snapshot id, one immutable row set (WP7 P11, W10 invariant 2).

[G p.7]: "Every run resolves all logical table names to exact snapshot IDs before evaluation ...
Reusing a cache with a changed mask or vendor revision must fail visibly." [G p.6]: "Appending
later statement versions must not alter an earlier replay unless the snapshot identifier
deliberately changes."

The registry binds a snapshot id to the SHA-256 of the canonical content of its rows. Registering
the same id with different content raises ``SnapshotContentMismatchError`` (code
``SNAPSHOT_CONTENT_MISMATCH``); appending rows therefore needs a new id. The registry is an
explicit in-memory object (no global state); persisting digests into the WP1 registry is a later
integration step. The digest covers every field (including ``ingested_at`` and ``row_id``) and
the textual form of ``value``: ``100`` and ``100.0`` are different content (conservative).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime

from aiquant.pit.model import (
    RejectionCode,
    StatementVersion,
    validate_dataset,
)
from aiquant.storage.catalog import RunManifest

__all__ = [
    "SnapshotContentMismatchError",
    "SnapshotContentRegistry",
    "UnknownSnapshotError",
    "content_digest",
    "snapshot_id_from_manifest",
]


class SnapshotContentMismatchError(ValueError):
    """The rows supplied for a snapshot id differ from the content registered under it."""

    code = RejectionCode.SNAPSHOT_CONTENT_MISMATCH

    def __init__(self, snapshot_id: str, message: str) -> None:
        super().__init__(f"{self.code.value}: snapshot {snapshot_id!r}: {message}")
        self.snapshot_id = snapshot_id
        self.detail = message


class UnknownSnapshotError(KeyError):
    """The snapshot id is not registered (a registry was supplied but has no such id)."""


def _instant_text(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _row_record(row: StatementVersion) -> dict[str, object]:
    return {
        "row_id": row.row_id,
        "entity": row.entity,
        "concept": row.concept,
        "period": row.period,
        "version": row.version,
        "value": str(row.value),
        "units": row.units,
        "form": row.form,
        "form_missing_reason": None
        if row.form_missing_reason is None
        else str(row.form_missing_reason),
        "accession": row.accession,
        "accession_missing_reason": (
            None if row.accession_missing_reason is None else str(row.accession_missing_reason)
        ),
        "fiscal_period": {
            "type": row.fiscal_period.type,
            "period_start": row.fiscal_period.period_start.isoformat(),
            "period_end": row.fiscal_period.period_end.isoformat(),
        },
        "vintage_status": str(row.vintage_status),
        "event_time": _instant_text(row.event_time),
        "published_at": _instant_text(row.published_at),
        "published_at_precision": str(row.published_at_precision),
        "available_at": _instant_text(row.available_at),
        "ingested_at": _instant_text(row.ingested_at),
    }


def content_digest(rows: Sequence[StatementVersion]) -> str:
    """SHA-256 hex of the canonical content of ``rows`` (independent of row order).

    Raises:
        StatementVersionSchemaError: if the dataset has a duplicate key or row_id.
    """
    validated = validate_dataset(rows)
    records = [_row_record(r) for r in sorted(validated, key=lambda r: r.key)]
    text = json.dumps(records, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


class SnapshotContentRegistry:
    """Binds snapshot ids to immutable content digests (P11)."""

    def __init__(self) -> None:
        self._digests: dict[str, str] = {}

    def register(self, snapshot_id: str, rows: Sequence[StatementVersion]) -> str:
        """Bind ``snapshot_id`` to the content of ``rows`` and return the digest.

        Registering the same id with identical content is idempotent.

        Raises:
            ValueError: if ``snapshot_id`` is not a non-empty string.
            SnapshotContentMismatchError: if the id is already bound to different content.
        """
        _require_snapshot_id(snapshot_id)
        digest = content_digest(rows)
        registered = self._digests.get(snapshot_id)
        if registered is None:
            self._digests[snapshot_id] = digest
        elif registered != digest:
            raise SnapshotContentMismatchError(
                snapshot_id,
                "the id is already bound to different content (a correction needs a new id)",
            )
        return digest

    def verify(self, snapshot_id: str, rows: Sequence[StatementVersion]) -> None:
        """Check that ``rows`` are exactly the content registered under ``snapshot_id``.

        Raises:
            UnknownSnapshotError: if the id is not registered.
            SnapshotContentMismatchError: if the content differs.
        """
        _require_snapshot_id(snapshot_id)
        registered = self._digests.get(snapshot_id)
        if registered is None:
            raise UnknownSnapshotError(snapshot_id)
        if content_digest(rows) != registered:
            raise SnapshotContentMismatchError(
                snapshot_id, "the supplied rows differ from the registered content"
            )

    def digest(self, snapshot_id: str) -> str:
        """The registered digest of ``snapshot_id`` (``UnknownSnapshotError`` if absent)."""
        registered = self._digests.get(snapshot_id)
        if registered is None:
            raise UnknownSnapshotError(snapshot_id)
        return registered


def _require_snapshot_id(snapshot_id: str) -> None:
    if not isinstance(snapshot_id, str) or not snapshot_id.strip():
        raise ValueError(f"snapshot_id must be a non-empty string, got {snapshot_id!r}")


def snapshot_id_from_manifest(manifest: RunManifest, logical_name: str) -> str:
    """The exact snapshot/release id a WP1 ``RunManifest`` binds to ``logical_name`` ([G p.7]).

    Raises:
        UnresolvedTableError: if the run did not resolve that logical name.
    """
    return manifest.get(logical_name).resolved_id
