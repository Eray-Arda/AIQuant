"""Immutable raw zone: ``raw/<source>/<snapshot_id>/<original_filename>``.

Guide basis: [G p.5] ("Keep original archives in a restricted raw zone. Record SHA-256, byte
size, row count, schema and adapter version. A refreshed vendor file is a new snapshot; never
overwrite the evidence behind an old experiment") and [G p.7] (``source_snapshot`` payload;
"A source checksum authenticates the downloaded bytes against that source, not their economic
correctness").

Design: ``specs/wp1_design.md`` sections 3.1, 4.1-4.3.

``snapshot_id = f"{source}-{sha256_hex[:16]}"``: deterministic in (source, bytes), so identical
bytes are idempotent and a refreshed file is a new snapshot. The full hash is stored and
compared, so an ID collision between different bytes raises instead of aliasing evidence.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import fields
from datetime import datetime
from itertools import pairwise
from pathlib import Path
from typing import Final
from urllib.parse import parse_qsl, urlsplit

import pyarrow as pa
import pyarrow.parquet as pq

from aiquant.registry.sqlite_events import (
    MAX_SOURCE_LENGTH,
    Registry,
    SourceSnapshot,
    require_db_int,
    validate_adapter_commit,
)
from aiquant.storage.errors import (
    ChecksumMismatchError,
    ImmutableSnapshotError,
    SecretInUrlError,
    SnapshotIntegrityError,
    SnapshotNotFoundError,
)
from aiquant.utc import to_utc_iso_z

__all__ = [
    "DEFAULT_RAW_ROOT",
    "MANIFEST_NAME",
    "ChecksumMismatchError",
    "ImmutableSnapshotError",
    "SecretInUrlError",
    "SnapshotIntegrityError",
    "SnapshotNotFoundError",
    "SnapshotStore",
    "SourceSnapshot",
    "sha256_file",
    "write_once",
]

DEFAULT_RAW_ROOT: Final = Path("data/raw")
MANIFEST_NAME: Final = "manifest.json"

_CHUNK_BYTES: Final = 1024 * 1024
_READ_ONLY_MODE: Final = 0o444
_SOURCE_RE: Final = re.compile(rf"[a-z0-9_]{{1,{MAX_SOURCE_LENGTH}}}")
_SNAPSHOT_ID_RE: Final = re.compile(rf"[a-z0-9_]{{1,{MAX_SOURCE_LENGTH}}}-[0-9a-f]{{16}}")
_MAX_FILENAME_BYTES: Final = 255
_TMP_RESIDUE_PREFIX: Final = ".write-once-"
# Decision D15: a query or fragment parameter name is split into tokens (camelCase boundaries
# and any non-alphanumeric character); the name looks like a credential when any token, or the
# concatenation of two adjacent tokens, is in this set. Values are never echoed in errors.
_SECRET_TOKENS: Final = frozenset(
    {
        "key",
        "apikey",
        "token",
        "accesstoken",
        "secret",
        "signature",
        "sig",
        "password",
        "pass",
        "passwd",
        "auth",
        "authorization",
        "credential",
        "credentials",
        "session",
        "sessionid",
        "bearer",
        "jwt",
    }
)
_CAMEL_BOUNDARY_RE: Final = re.compile(r"(?<=[a-z])(?=[A-Z])")
_NON_ALNUM_RE: Final = re.compile(r"[^a-z0-9]+")


def sha256_file(path: Path) -> tuple[str, int]:
    """Stream a file and return ``(sha256_hex, byte_size)``."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _install_file(tmp: Path, dest: Path, sha256: str) -> None:
    """Atomically place ``tmp`` at ``dest`` without ever overwriting.

    ``os.link`` fails if ``dest`` exists. An existing ``dest`` is accepted only when its
    content hash equals ``sha256`` (crash residue of the same ingest); otherwise
    :class:`ImmutableSnapshotError`. The caller unlinks ``tmp``.
    """
    _reject_symlink(dest)
    os.chmod(tmp, _READ_ONLY_MODE)
    try:
        os.link(tmp, dest)
    except FileExistsError:
        existing_sha, _ = sha256_file(dest)
        if existing_sha != sha256:
            raise ImmutableSnapshotError(
                f"refusing to overwrite {dest}: existing content sha256={existing_sha} differs "
                f"from new content sha256={sha256}"
            ) from None
        os.chmod(dest, _READ_ONLY_MODE)


def _reject_symlink(path: Path) -> None:
    """Raise if ``path`` is a symlink (checked with ``lstat``, so dangling links count)."""
    if path.is_symlink():
        raise SnapshotIntegrityError(f"{path} is a symlink; snapshot paths must be real files")


def _looks_like_secret_name(name: str) -> bool:
    """True if a parameter name has a sensitive token or a sensitive adjacent-token join.

    ``accessToken`` -> ``access``, ``token``; ``X-Amz-Signature`` -> ``x``, ``amz``,
    ``signature``; ``api_key`` -> ``api``, ``key``, ``apikey``. Whole tokens only, so
    ``keyword``, ``monkey``, ``passage``, ``signal`` and ``author`` are not flagged.
    """
    tokens = [t for t in _NON_ALNUM_RE.split(_CAMEL_BOUNDARY_RE.sub("-", name).lower()) if t]
    joins = (a + b for a, b in pairwise(tokens))
    return any(t in _SECRET_TOKENS for t in (*tokens, *joins))


def validate_source_url(url: str) -> None:
    """Reject URLs that embed credentials (decision D15).

    Rejected: userinfo (``user:pass@host``) and any query or fragment parameter whose
    percent-decoded name, split into tokens on camelCase boundaries and non-alphanumeric
    characters, has a token (or the join of two adjacent tokens) in the sensitive set
    key/apikey/token/accesstoken/secret/signature/sig/password/pass/passwd/auth/authorization/
    credential(s)/session/sessionid/bearer/jwt. Known over-rejection: any name with such a
    token, e.g. ``session_date``; the screen errs toward refusing to store the URL.

    Raises:
        SecretInUrlError: the URL carries a credential. The message names the offending
            part but never echoes a value.
        ValueError: the URL cannot be parsed.
    """
    parts = urlsplit(url)
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise SecretInUrlError("url embeds userinfo (credentials before '@'); refusing to store it")
    for component in (parts.query, parts.fragment):
        for name, _ in parse_qsl(component, keep_blank_values=True):
            if _looks_like_secret_name(name):
                raise SecretInUrlError(
                    f"url parameter {name!r} looks like a credential; refusing to store the url"
                )


def write_once(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` atomically, read-only, and never overwrite.

    Identical existing content is a no-op.

    Raises:
        ImmutableSnapshotError: if ``path`` exists with different content.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=_TMP_RESIDUE_PREFIX)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        _install_file(tmp, path, hashlib.sha256(data).hexdigest())
    finally:
        tmp.unlink(missing_ok=True)


def _require_text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _validate_filename(name: str) -> None:
    _require_text("original_filename", name)
    if (
        name in (".", "..", MANIFEST_NAME)
        or any(sep in name for sep in ("/", "\\", "\x00"))
        or any(ord(ch) < 0x20 for ch in name)
        or len(name.encode("utf-8")) > _MAX_FILENAME_BYTES
    ):
        raise ValueError(f"invalid original_filename: {name!r}")


def _count_rows(path: Path, filename: str) -> tuple[int | None, str]:
    """Row count of a Parquet file from its footer, else ``None`` plus the reason (never 0).

    CSV rows are deliberately not counted (decision D14): multi-block or preamble files make
    any automatic count unreliable, so the caller must supply ``row_count`` for them.
    """
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        return None, "unavailable:csv_not_auto_counted"
    if suffix == ".parquet":
        try:
            return int(pq.read_metadata(path).num_rows), "computed:parquet_metadata"
        except (pa.ArrowException, OSError) as exc:
            return None, f"unavailable:parquet_unreadable:{type(exc).__name__}"
    return None, f"unavailable:unsupported_format:{suffix or 'no_extension'}"


class SnapshotStore:
    """The raw zone plus its registry.

    Args:
        registry: Where ``source_snapshot`` rows and events are persisted.
        raw_root: Raw zone root (default ``data/raw``, relative to the working directory).
    """

    def __init__(self, registry: Registry, raw_root: Path | str = DEFAULT_RAW_ROOT) -> None:
        self._registry = registry
        self._raw_root = Path(raw_root)

    @property
    def raw_root(self) -> Path:
        """The raw zone root."""
        return self._raw_root

    @property
    def registry(self) -> Registry:
        """The backing registry."""
        return self._registry

    # -- paths --------------------------------------------------------------

    def snapshot_dir(self, snapshot_id: str) -> Path:
        """Directory ``raw/<source>/<snapshot_id>/`` (does not check existence)."""
        if not _SNAPSHOT_ID_RE.fullmatch(snapshot_id):
            raise ValueError(f"invalid snapshot_id: {snapshot_id!r}")
        source = snapshot_id.rsplit("-", 1)[0]
        return self._raw_root / source / snapshot_id

    def snapshot_path(self, snapshot_id: str) -> Path:
        """Path of the snapshot's single data file.

        Raises:
            SnapshotIntegrityError: if the directory does not hold exactly one data file.
        """
        directory = self.snapshot_dir(snapshot_id)
        files = self._data_files(directory)
        if len(files) != 1:
            raise SnapshotIntegrityError(
                f"{directory} must hold exactly one data file besides {MANIFEST_NAME}, "
                f"found {sorted(f.name for f in files)}"
            )
        return files[0]

    @staticmethod
    def _data_files(directory: Path) -> list[Path]:
        """Data files of a snapshot directory, ignoring the manifest and temp residue.

        ``.write-once-*`` files are residue of a crashed atomic write and are not data.

        Raises:
            SnapshotIntegrityError: the directory or any entry in it is a symlink.
        """
        _reject_symlink(directory)
        if not directory.is_dir():
            return []
        files: list[Path] = []
        for entry in directory.iterdir():
            _reject_symlink(entry)
            if entry.name == MANIFEST_NAME or entry.name.startswith(_TMP_RESIDUE_PREFIX):
                continue
            files.append(entry)
        return sorted(files)

    # -- ingest -------------------------------------------------------------

    def ingest_file(
        self,
        source: str,
        path_or_bytes: Path | bytes,
        *,
        url: str,
        fetched_at_utc: datetime,
        schema_version: str,
        license_note: str,
        adapter_commit: str,
        coverage_note: str,
        original_filename: str | None = None,
        row_count: int | None = None,
    ) -> SourceSnapshot:
        """Ingest one vendor file as an immutable snapshot (idempotent for identical bytes).

        Args:
            source: Provider key, ``[a-z0-9_]{1,64}`` (``simfin``, ``french``, ...).
            path_or_bytes: A file path or the downloaded bytes.
            url: Source URL. Must not embed credentials: userinfo or a secret-looking query
                parameter raises :class:`SecretInUrlError` before anything is written.
            fetched_at_utc: Timezone-aware UTC download time; naive or non-UTC is rejected.
            schema_version: Adapter/vendor schema label.
            license_note: Licence and permitted-use note.
            adapter_commit: Git commit of the adapter code: 40 lowercase hex characters,
                optionally suffixed ``-dirty``.
            coverage_note: Measured coverage, or an explicit "not yet measured".
            original_filename: Name under the snapshot directory. Defaults to the path's
                name; required for ``bytes``.
            row_count: Caller-supplied row count (an ``int``, ``0 <= n < 2**63``); wins over
                automatic counting. Only ``.parquet`` footers are counted automatically; for
                every other file, including CSV, the count stays ``None`` with basis
                ``unavailable:<reason>`` (decision D14). The basis is stored in the manifest
                and the registry row.

        Returns:
            The (new or existing) :class:`SourceSnapshot`.

        Raises:
            ValueError: on invalid arguments, including naive/non-UTC ``fetched_at_utc``, a
                non-int or out-of-range ``row_count`` and a malformed ``adapter_commit``.
            SecretInUrlError: ``url`` embeds credentials.
            ImmutableSnapshotError: if a different file would land on an existing path/ID.
            ChecksumMismatchError: if an existing identical snapshot no longer verifies.
            SnapshotIntegrityError: a symlink, stray file, or a surviving manifest that
                disagrees with this call (the message names the fields).

        All argument validation happens before any file is written.
        """
        if not _SOURCE_RE.fullmatch(source):
            raise ValueError(
                f"invalid source {source!r}: must match [a-z0-9_]{{1,{MAX_SOURCE_LENGTH}}}"
            )
        for name, value in (
            ("url", url),
            ("schema_version", schema_version),
            ("license_note", license_note),
            ("adapter_commit", adapter_commit),
            ("coverage_note", coverage_note),
        ):
            _require_text(name, value)
        validate_adapter_commit(adapter_commit)
        validate_source_url(url)
        fetched_at = to_utc_iso_z(fetched_at_utc)
        if row_count is not None:
            require_db_int("row_count", row_count, or_none=True)
        if original_filename is None:
            if isinstance(path_or_bytes, bytes):
                raise ValueError("original_filename is required when ingesting bytes")
            original_filename = path_or_bytes.name
        _validate_filename(original_filename)
        if isinstance(path_or_bytes, Path) and not path_or_bytes.is_file():
            raise FileNotFoundError(f"not a file: {path_or_bytes}")

        source_dir = self._raw_root / source
        source_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=source_dir, prefix=".ingest-")
        tmp = Path(tmp_name)
        try:
            sha256, byte_size = _stream_to(fd, path_or_bytes)
            snapshot_id = f"{source}-{sha256[:16]}"

            existing = self._registry.get_snapshot(snapshot_id)
            if existing is not None:
                if existing.sha256 != sha256:
                    raise ImmutableSnapshotError(
                        f"snapshot_id {snapshot_id} is already registered for different bytes "
                        f"(registered sha256={existing.sha256}, new sha256={sha256})"
                    )
                self._verify_record(existing)
                return existing

            if row_count is not None:
                counted: int | None = row_count
                basis = "caller_supplied"
            else:
                counted, basis = _count_rows(tmp, original_filename)

            snapshot_dir = self.snapshot_dir(snapshot_id)
            _reject_symlink(snapshot_dir)
            snapshot_dir.mkdir(exist_ok=True)
            for stray in self._data_files(snapshot_dir):
                if stray.name != original_filename:
                    raise SnapshotIntegrityError(
                        f"{snapshot_dir} already holds a different file {stray.name!r}"
                    )
            _install_file(tmp, snapshot_dir / original_filename, sha256)

            record = SourceSnapshot(
                snapshot_id=snapshot_id,
                provider=source,
                url=url,
                fetched_at=fetched_at,
                sha256=sha256,
                byte_size=byte_size,
                row_count=counted,
                row_count_basis=basis,
                schema_version=schema_version,
                license_note=license_note,
                coverage=coverage_note,
                adapter_commit=adapter_commit,
            )
            record, recovered, ignored_row_count = self._write_manifest(
                snapshot_dir, record, row_count_supplied=row_count is not None
            )
            payload: dict[str, object] = {
                "event": "ingested",
                "original_filename": original_filename,
                "relative_path": f"{source}/{snapshot_id}/{original_filename}",
                # The registered record's basis, which for an adopted manifest is the
                # adopted record's basis, not this call's.
                "row_count_basis": record.row_count_basis,
                "recovered_from_existing_manifest": recovered,
            }
            if ignored_row_count is not None:
                payload["ignored_retry_row_count"] = ignored_row_count
            self._registry.register_snapshot(record, event_payload=payload)
            return record
        finally:
            tmp.unlink(missing_ok=True)

    @staticmethod
    def _write_manifest(
        snapshot_dir: Path, record: SourceSnapshot, *, row_count_supplied: bool
    ) -> tuple[SourceSnapshot, bool, int | None]:
        """Write ``manifest.json`` or adopt a surviving one from an interrupted ingest.

        Returns ``(record_to_register, adopted, ignored_retry_row_count)``.

        Adoption compares every field this call supplies; any difference raises
        :class:`SnapshotIntegrityError` naming the fields. ``row_count`` is compared only
        when the caller passed one explicitly and the surviving manifest has a count; a
        surviving manifest without a count wins (its ``row_count_basis`` explains why) and
        the ignored retry value is returned so the event can record it. ``row_count_basis``
        is never compared: the adopted record's basis is authoritative.
        """
        manifest_path = snapshot_dir / MANIFEST_NAME
        _reject_symlink(manifest_path)
        if not manifest_path.exists():
            write_once(manifest_path, record.to_manifest_json().encode("utf-8"))
            return record, False, None
        adopted = _read_manifest(manifest_path)
        mismatched = [
            f.name
            for f in fields(SourceSnapshot)
            if f.name not in ("row_count", "row_count_basis")
            and getattr(adopted, f.name) != getattr(record, f.name)
        ]
        ignored: int | None = None
        if row_count_supplied:
            if adopted.row_count is None:
                ignored = record.row_count
            elif adopted.row_count != record.row_count:
                mismatched.append("row_count")
        if mismatched:
            raise SnapshotIntegrityError(
                f"existing {manifest_path} disagrees with this ingest on fields "
                f"{sorted(mismatched)}"
            )
        return adopted, True, ignored

    # -- read / verify ------------------------------------------------------

    def get_snapshot(self, snapshot_id: str) -> SourceSnapshot:
        """The registered snapshot.

        Raises:
            ValueError: if ``snapshot_id`` is malformed.
            SnapshotNotFoundError: if the registry has no such snapshot.
        """
        if not _SNAPSHOT_ID_RE.fullmatch(snapshot_id):
            raise ValueError(f"invalid snapshot_id: {snapshot_id!r}")
        record = self._registry.get_snapshot(snapshot_id)
        if record is None:
            raise SnapshotNotFoundError(f"no registered snapshot {snapshot_id!r}")
        return record

    def verify_snapshot(self, snapshot_id: str) -> SourceSnapshot:
        """Recompute the SHA-256 and compare it with the registry.

        Returns:
            The verified record.

        Raises:
            SnapshotNotFoundError: unknown ID.
            ChecksumMismatchError: bytes differ from the recorded SHA-256 or size.
            SnapshotIntegrityError: missing or extra file, or manifest disagrees with the
                registry.
        """
        record = self.get_snapshot(snapshot_id)
        self._verify_record(record)
        return record

    def _verify_record(self, record: SourceSnapshot) -> None:
        path = self.snapshot_path(record.snapshot_id)
        manifest_path = path.parent / MANIFEST_NAME
        _reject_symlink(manifest_path)
        if not manifest_path.is_file():
            raise SnapshotIntegrityError(f"missing {manifest_path}")
        manifest = _read_manifest(manifest_path)
        if manifest != record:
            raise SnapshotIntegrityError(f"{manifest_path} disagrees with the registry record")
        sha256, size = sha256_file(path)
        if sha256 != record.sha256 or size != record.byte_size:
            raise ChecksumMismatchError(
                f"{path}: expected sha256={record.sha256} size={record.byte_size}, "
                f"found sha256={sha256} size={size}"
            )


def _read_manifest(manifest_path: Path) -> SourceSnapshot:
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("manifest is not a JSON object")
        return SourceSnapshot.from_manifest_dict(data)
    except (ValueError, OSError) as exc:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise SnapshotIntegrityError(
            f"unreadable or invalid manifest {manifest_path}: {exc}"
        ) from exc


def _stream_to(fd: int, source: Path | bytes) -> tuple[str, int]:
    """Copy ``source`` into the open temp file ``fd`` while hashing, in one pass."""
    digest = hashlib.sha256()
    size = 0
    with os.fdopen(fd, "wb") as out:
        if isinstance(source, bytes):
            out.write(source)
            digest.update(source)
            size = len(source)
        else:
            with source.open("rb") as src:
                while chunk := src.read(_CHUNK_BYTES):
                    out.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
        out.flush()
        os.fsync(out.fileno())
    return digest.hexdigest(), size
