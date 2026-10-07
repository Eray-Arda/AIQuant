"""Named errors of the runner (phase 1). A failed run stops and writes nothing."""

from __future__ import annotations

__all__ = ["InvariantViolationError", "RunnerError"]


class RunnerError(RuntimeError):
    """A runner input or parameter is malformed or inconsistent (nothing is guessed)."""


class InvariantViolationError(RunnerError):
    """An internal cross-check failed (the run stops: nothing is smoothed over)."""
