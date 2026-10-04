"""Provenance helpers for the adapters: adapter commit string and the UTC clock."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

from aiquant.adapters.errors import AdapterError

__all__ = ["adapter_commit", "utc_now"]

_GIT_TIMEOUT_S = 30.0


def utc_now() -> datetime:
    """Timezone-aware UTC wall clock (the only wall-clock read of the adapters)."""
    return datetime.now(UTC)


def _git(repo_root: Path, *args: str) -> str:
    try:
        completed = subprocess.run(  # noqa: S603  (constant argument vector, no shell)
            ["git", "-C", str(repo_root), *args],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_S,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise AdapterError(
            f"cannot determine adapter commit: git {args[0]} failed ({type(exc).__name__})"
        ) from exc
    return completed.stdout


def adapter_commit(repo_root: Path) -> str:
    """``git rev-parse HEAD`` plus ``-dirty`` when the working tree has uncommitted changes.

    A git failure raises :class:`AdapterError`; no placeholder commit is ever invented.
    """
    head = _git(repo_root, "rev-parse", "HEAD").strip()
    if not head:
        raise AdapterError("git rev-parse HEAD returned nothing")
    dirty = bool(_git(repo_root, "status", "--porcelain").strip())
    return f"{head}-dirty" if dirty else head
