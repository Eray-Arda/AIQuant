"""Code provenance of a real-data run: the commit, dirtiness of the code that produces the report.

The report header stores the code commit ([G p.26], plan WP8 "stored in every run"). Dirtiness is
scoped to the code and the spec that produce the numbers (:data:`PROVENANCE_PATHS`); uncommitted
changes there make the commit string a lie, so by default the run is REFUSED; ``allow_dirty=True``
records ``<sha>-dirty`` explicitly. In every case a digest of every ``.py`` file of the package is
recorded too, so a dirty run is still pinned to the exact source that ran.

No shell is used and the argument vector is constant; nothing here reads a secret.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Final

from aiquant.runs.errors import RunnerError

__all__ = ["PROVENANCE_PATHS", "code_commit", "source_digest"]

PROVENANCE_PATHS: Final = ("src/aiquant", "specs/calibration_spec.yaml", "Makefile")
_GIT_TIMEOUT_S: Final = 30.0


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
        raise RunnerError(
            f"cannot determine the code commit: git {args[0]} failed ({type(exc).__name__})"
        ) from exc
    return completed.stdout


def code_commit(repo_root: Path, *, allow_dirty: bool = False) -> str:
    """``git rev-parse HEAD``; ``-dirty`` is appended only for an explicit ``allow_dirty``.

    Raises:
        RunnerError: git fails, or the scoped paths are dirty and ``allow_dirty`` is false. No
            placeholder commit is ever invented.
    """
    head = _git(repo_root, "rev-parse", "HEAD").strip()
    if not head:
        raise RunnerError("git rev-parse HEAD returned nothing")
    lines = [
        line
        for line in _git(repo_root, "status", "--porcelain", "--", *PROVENANCE_PATHS).splitlines()
        if line.strip()
    ]
    if not lines:
        return head
    if not allow_dirty:
        changed = ", ".join(line[3:] for line in lines[:5])
        raise RunnerError(
            f"the runner code is not committed ({changed}); commit it or pass --allow-dirty to "
            "record a '-dirty' code commit explicitly"
        )
    return f"{head}-dirty"


def source_digest(package_root: Path) -> str:
    """SHA-256 over the sorted ``(relative path, file SHA-256)`` pairs of every ``.py`` file."""
    outer = hashlib.sha256()
    for path in sorted(package_root.rglob("*.py")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        outer.update(f"{path.relative_to(package_root).as_posix()}\0{digest}\n".encode())
    return outer.hexdigest()
