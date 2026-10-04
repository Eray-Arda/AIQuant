"""Provenance helpers for the adapters: adapter commit string and the UTC clock.

Dirtiness is scoped to the code that produces a snapshot (:data:`PROVENANCE_PATHS`): adapters,
storage and registry. A change elsewhere (engine, docs, tests) does not make the recorded commit
a lie about the adapter code, but uncommitted adapter/storage/registry code does, so by default
the commit string is REFUSED in that case; ``allow_dirty=True`` (CLI ``--allow-dirty``) records
``<sha>-dirty`` explicitly instead.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from aiquant.adapters.errors import AdapterError

__all__ = ["PROVENANCE_PATHS", "adapter_commit", "utc_now"]

_GIT_TIMEOUT_S = 30.0

PROVENANCE_PATHS: Final = (
    "src/aiquant/adapters",
    "src/aiquant/storage",
    "src/aiquant/registry",
)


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


def adapter_commit(repo_root: Path, *, allow_dirty: bool = False) -> str:
    """``git rev-parse HEAD``; ``-dirty`` is appended only for an explicit ``allow_dirty``.

    Only changes (modified, staged or untracked files) under :data:`PROVENANCE_PATHS` count.

    Raises:
        AdapterError: git fails, or the scoped paths are dirty and ``allow_dirty`` is false. No
            placeholder commit is ever invented.
    """
    head = _git(repo_root, "rev-parse", "HEAD").strip()
    if not head:
        raise AdapterError("git rev-parse HEAD returned nothing")
    # No .strip() on the whole output: porcelain lines start with a status column that may be
    # a space (" M path"), and the path begins at offset 3.
    lines = [
        ln
        for ln in _git(repo_root, "status", "--porcelain", "--", *PROVENANCE_PATHS).splitlines()
        if ln.strip()
    ]
    if not lines:
        return head
    if not allow_dirty:
        changed = ", ".join(line[3:] for line in lines[:5])
        raise AdapterError(
            f"adapter code is not committed ({changed}); commit it or pass --allow-dirty to "
            "record a '-dirty' adapter_commit explicitly"
        )
    return f"{head}-dirty"
