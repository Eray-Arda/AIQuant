"""Run catalog: logical names to exact IDs, DuckDB views over releases, derived-cache keys.

Guide basis: [G p.7] ("A DuckDB catalog can query Parquet while SQLite stores registry
metadata"; "Every run resolves all logical table names to exact snapshot IDs before evaluation.
Derived caches include data version, operator version, universe version and split in their key.
Reusing a cache with a changed mask or vendor revision must fail visibly").

Design: ``specs/wp1_design.md`` section 4.5.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, Self

import duckdb

from aiquant.registry.sqlite_events import Registry, canonical_json
from aiquant.storage.errors import (
    CacheCorruptError,
    ChecksumMismatchError,
    StaleCacheError,
    UnresolvedTableError,
)
from aiquant.storage.release import DEFAULT_NORMALIZED_ROOT
from aiquant.storage.snapshot import sha256_file

__all__ = [
    "DerivedCache",
    "ResolvedTable",
    "RunManifest",
    "cache_key",
    "create_release_view",
    "create_views",
    "latest_release_id",
    "resolve_run",
]

_LOGICAL_NAME_RE: Final = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_SNAPSHOT_ID_RE: Final = re.compile(r"^[a-z0-9_]+-[0-9a-f]{16}$")
_CACHE_NAME_RE: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_GLOB_CHARS: Final = frozenset("*?[")
_CACHE_KEY_NAMESPACE: Final = "aiquant.cache_key.v1"

TableKind = Literal["snapshot", "release"]


@dataclass(frozen=True)
class ResolvedTable:
    """One logical table name bound to an exact snapshot or release ID.

    Raises:
        ValueError: on an invalid logical name, an unknown kind or a blank resolved ID.
    """

    logical_name: str
    kind: TableKind
    resolved_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.logical_name, str) or not _LOGICAL_NAME_RE.fullmatch(
            self.logical_name
        ):
            raise ValueError(f"invalid logical table name {self.logical_name!r}")
        if self.kind not in ("snapshot", "release"):
            raise ValueError(f"unknown table kind {self.kind!r}")
        if not isinstance(self.resolved_id, str) or not self.resolved_id.strip():
            raise ValueError("resolved_id must be a non-empty string")


@dataclass(frozen=True)
class RunManifest:
    """Every logical table of a run bound to exact IDs [G p.7].

    ``tables`` is sorted by ``logical_name`` with unique names. :attr:`data_version` is the
    SHA-256 of the canonical JSON, suitable as ``data_version`` in :func:`cache_key`.
    """

    tables: tuple[ResolvedTable, ...]

    def __post_init__(self) -> None:
        names = [t.logical_name for t in self.tables]
        if names != sorted(set(names)):
            raise ValueError("RunManifest tables must have unique logical names, sorted")

    def get(self, logical_name: str) -> ResolvedTable:
        """The binding for ``logical_name``.

        Raises:
            UnresolvedTableError: if the run did not resolve that name.
        """
        for table in self.tables:
            if table.logical_name == logical_name:
                return table
        raise UnresolvedTableError(f"logical table {logical_name!r} is not in this run manifest")

    def to_dict(self) -> dict[str, object]:
        """JSON-compatible form."""
        return {
            "tables": [
                {"logical_name": t.logical_name, "kind": t.kind, "resolved_id": t.resolved_id}
                for t in self.tables
            ]
        }

    def to_json(self) -> str:
        """Canonical JSON text."""
        return canonical_json(self.to_dict())

    @property
    def data_version(self) -> str:
        """SHA-256 hex of :meth:`to_json`."""
        return hashlib.sha256(self.to_json().encode("utf-8")).hexdigest()

    @classmethod
    def from_json(cls, text: str) -> Self:
        """Parse :meth:`to_json` output.

        Raises:
            ValueError: on a malformed manifest.
        """
        data = json.loads(text)
        if (
            not isinstance(data, dict)
            or set(data) != {"tables"}
            or not isinstance(data["tables"], list)
        ):
            raise ValueError("malformed run manifest")
        tables: list[ResolvedTable] = []
        for item in data["tables"]:
            if not isinstance(item, dict) or set(item) != {"logical_name", "kind", "resolved_id"}:
                raise ValueError("malformed run manifest entry")
            kind = item["kind"]
            if kind not in ("snapshot", "release"):
                raise ValueError(f"unknown table kind {kind!r}")
            if not isinstance(item["logical_name"], str) or not isinstance(
                item["resolved_id"], str
            ):
                raise ValueError("run manifest logical_name and resolved_id must be strings")
            tables.append(
                ResolvedTable(
                    logical_name=item["logical_name"],
                    kind=kind,
                    resolved_id=item["resolved_id"],
                )
            )
        return cls(tuple(tables))


def resolve_run(registry: Registry, requests: Mapping[str, str]) -> RunManifest:
    """Resolve logical names to exact, registered snapshot or release IDs.

    Each value must already be an exact ``snapshot_id`` or ``release_id`` (``table@version``);
    there is no implicit "latest" (see :func:`latest_release_id` to pin one explicitly).

    Raises:
        UnresolvedTableError: empty request, bad logical name, or an ID that is not
            registered.
    """
    if not requests:
        raise UnresolvedTableError("a run must resolve at least one logical table")
    resolved: list[ResolvedTable] = []
    for logical_name in sorted(requests):
        reference = requests[logical_name]
        if not _LOGICAL_NAME_RE.fullmatch(logical_name):
            raise UnresolvedTableError(f"invalid logical table name {logical_name!r}")
        if "@" in reference:
            if registry.get_release(reference) is None:
                raise UnresolvedTableError(
                    f"{logical_name!r}: release {reference!r} is not registered"
                )
            resolved.append(ResolvedTable(logical_name, "release", reference))
        elif _SNAPSHOT_ID_RE.fullmatch(reference):
            if registry.get_snapshot(reference) is None:
                raise UnresolvedTableError(
                    f"{logical_name!r}: snapshot {reference!r} is not registered"
                )
            resolved.append(ResolvedTable(logical_name, "snapshot", reference))
        else:
            raise UnresolvedTableError(
                f"{logical_name!r}: {reference!r} is not an exact snapshot_id or release_id"
            )
    return RunManifest(tuple(resolved))


def latest_release_id(registry: Registry, table_name: str) -> str:
    """ID of the most recently published release of ``table_name`` (pin it in a manifest).

    Raises:
        UnresolvedTableError: if the table has no release.
    """
    releases = registry.list_releases(table_name)
    if not releases:
        raise UnresolvedTableError(f"table {table_name!r} has no published release")
    return releases[-1].release_id


def create_release_view(
    con: duckdb.DuckDBPyConnection,
    registry: Registry,
    release_id: str,
    *,
    normalized_root: Path | str = DEFAULT_NORMALIZED_ROOT,
    view_name: str | None = None,
    verify: bool = True,
) -> str:
    """Create (or replace) a DuckDB view over a release's Parquet files.

    No SQL is built from file paths: the files are handed to ``read_parquet`` and the relation
    is registered with ``create_view``. With ``verify`` the files are re-hashed against the
    registry first.

    Returns:
        The view name (default: the release's table name).

    Raises:
        UnresolvedTableError: unknown release.
        ChecksumMismatchError: a file is missing or no longer matches its recorded hash.
        ValueError: invalid view name or a path containing glob characters.
    """
    record = registry.get_release(release_id)
    if record is None:
        raise UnresolvedTableError(f"release {release_id!r} is not registered")
    name = view_name if view_name is not None else record.table_name
    if not _LOGICAL_NAME_RE.fullmatch(name):
        raise ValueError(f"invalid view name {name!r}")
    directory = Path(normalized_root) / record.table_name / record.version
    paths: list[str] = []
    for entry in record.files:
        path = directory / entry.path
        if _GLOB_CHARS & set(str(path)):
            raise ValueError(
                f"path contains glob characters, refusing to hand it to DuckDB: {path}"
            )
        if verify:
            if not path.is_file():
                raise ChecksumMismatchError(f"release file missing: {path}")
            sha256, size = sha256_file(path)
            if sha256 != entry.sha256 or size != entry.byte_size:
                raise ChecksumMismatchError(
                    f"{path}: expected sha256={entry.sha256} size={entry.byte_size}, "
                    f"found sha256={sha256} size={size}"
                )
        paths.append(str(path))
    con.read_parquet(paths).create_view(name, replace=True)
    return name


def create_views(
    con: duckdb.DuckDBPyConnection,
    registry: Registry,
    manifest: RunManifest,
    *,
    normalized_root: Path | str = DEFAULT_NORMALIZED_ROOT,
    verify: bool = True,
) -> list[str]:
    """Create one view per *release* entry of the manifest, named by its logical name.

    Snapshot entries are raw vendor files in arbitrary formats and get no view.
    """
    return [
        create_release_view(
            con,
            registry,
            table.resolved_id,
            normalized_root=normalized_root,
            view_name=table.logical_name,
            verify=verify,
        )
        for table in manifest.tables
        if table.kind == "release"
    ]


# ---------------------------------------------------------------------------
# Derived caches [G p.7]
# ---------------------------------------------------------------------------


def cache_key(
    data_version: str,
    operator_version: str,
    universe_version: str,
    split_version: str,
    spec_hash: str,
) -> str:
    """Stable 64-hex cache key over every input that can change a derived result [G p.7].

    Canonical JSON (sorted keys, namespaced) hashed with SHA-256, so no concatenation
    ambiguity exists. Changing any argument changes the key.

    Raises:
        ValueError: if any argument is empty.
    """
    parts = {
        "data_version": data_version,
        "operator_version": operator_version,
        "universe_version": universe_version,
        "split_version": split_version,
        "spec_hash": spec_hash,
    }
    for name, value in parts.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a non-empty string")
    document = {"namespace": _CACHE_KEY_NAMESPACE, **parts}
    return hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()


def _atomic_replace(path: Path, data: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".cache-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


class DerivedCache:
    """A small keyed cache that fails visibly on a key mismatch [G p.7].

    Entries live in ``<root>/<name>/{payload.bin,entry.json}``. A cache is derived and
    disposable (unlike snapshots and releases), so :meth:`put` replaces an entry.
    """

    def __init__(self, root: Path | str) -> None:
        self._root = Path(root)

    def _entry_dir(self, name: str) -> Path:
        if not _CACHE_NAME_RE.fullmatch(name):
            raise ValueError(f"invalid cache name {name!r}")
        return self._root / name

    def put(self, name: str, key: str, payload: bytes) -> None:
        """Store ``payload`` under ``key``, replacing any previous entry for ``name``."""
        if not key.strip():
            raise ValueError("key must be a non-empty string")
        directory = self._entry_dir(name)
        directory.mkdir(parents=True, exist_ok=True)
        entry_path = directory / "entry.json"
        entry_path.unlink(missing_ok=True)  # a crash below then reads as a miss, never stale
        _atomic_replace(directory / "payload.bin", payload)
        entry = {
            "key": key,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "byte_size": len(payload),
        }
        _atomic_replace(entry_path, canonical_json(entry).encode("utf-8"))

    def get(self, name: str, key: str) -> bytes | None:
        """Return the cached payload, ``None`` on a miss.

        Raises:
            CacheCorruptError: ``entry.json`` is unreadable or structurally invalid.
            StaleCacheError: the entry was stored under a different key (no data returned).
            ChecksumMismatchError: the payload no longer matches its recorded hash.
        """
        directory = self._entry_dir(name)
        entry_path = directory / "entry.json"
        if not entry_path.is_file():
            return None
        try:
            entry = json.loads(entry_path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:  # JSONDecodeError/UnicodeDecodeError are ValueErrors
            raise CacheCorruptError(f"cache entry {entry_path} is unreadable: {exc}") from exc
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("key"), str)
            or not isinstance(entry.get("sha256"), str)
        ):
            raise CacheCorruptError(f"cache entry {entry_path} lacks a string 'key' and 'sha256'")
        stored_key = entry["key"]
        if stored_key != key:
            raise StaleCacheError(
                f"cache {name!r} was stored under key {stored_key}, requested key {key}; "
                "recompute and invalidate explicitly"
            )
        payload_path = directory / "payload.bin"
        if not payload_path.is_file():
            raise ChecksumMismatchError(f"cache payload missing: {payload_path}")
        payload = payload_path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != entry["sha256"]:
            raise ChecksumMismatchError(f"cache payload {payload_path} does not match its hash")
        return payload

    def invalidate(self, name: str) -> None:
        """Delete the entry for ``name`` (no error if absent)."""
        directory = self._entry_dir(name)
        for filename in ("entry.json", "payload.bin"):
            (directory / filename).unlink(missing_ok=True)
