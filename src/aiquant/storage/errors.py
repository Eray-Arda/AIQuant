"""Exceptions of the storage layer. Every one signals a visible failure, never a fallback."""

from __future__ import annotations


class StorageError(Exception):
    """Base class for storage-contract violations."""


class ImmutableSnapshotError(StorageError):
    """An attempt to write different bytes to an existing snapshot path or snapshot ID."""


class SnapshotNotFoundError(StorageError):
    """The registry has no snapshot with the requested ID."""


class SnapshotIntegrityError(StorageError):
    """A snapshot directory or manifest disagrees with the registry record."""


class ChecksumMismatchError(SnapshotIntegrityError):
    """Stored bytes no longer match the recorded SHA-256 (or byte size)."""


class ReleaseBlockedError(StorageError):
    """A normalized release cannot be published; the message names what is missing."""


class ReleaseVersionExistsError(StorageError):
    """The (table, version) release already exists; corrections need a new version."""


class UnresolvedTableError(StorageError):
    """A logical table name could not be resolved to an exact snapshot or release ID."""


class StaleCacheError(StorageError):
    """A cache entry was stored under a different key than the one requested."""


class SecretInUrlError(StorageError, ValueError):
    """A source URL embeds credentials (userinfo or a secret-looking query parameter).

    Raised before anything is written: URLs are stored verbatim in the registry and the
    manifest, so a secret in a URL would be persisted as evidence.
    """


class CacheCorruptError(StorageError):
    """A derived-cache entry exists but is unreadable or structurally invalid."""
