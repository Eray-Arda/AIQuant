"""The DSL limits, read from the frozen search spec.

The window grid (PD43), the expression depth and the tunable-parameter count ([G p.35]) are **not**
hard-coded: they are read from ``specs/search_spec.yaml`` through the C0a loader
(:mod:`aiquant.search.spec`, canonical-JSON SHA-256), together with their own ``source`` strings, so
a refusal's detail and the compiled object's validation report can cite where the limit comes from.
The compiler hard-codes no limit of its own.

This module is the **only** place in :mod:`aiquant.search.dsl` that touches a file: the compile
path (:func:`aiquant.search.dsl.compiler.compile_source`) takes a :class:`DslLimits` value and
performs no I/O at all, which is what makes the "no filesystem or network access" property
structural rather than a runtime sandbox (design doc section 6.2; the static guard is
``tests/unit/search/test_dsl_structural.py``).

A DRAFT spec is accepted here: C2 ships before ``FROZEN_v1`` and compiles the fixture sources, which
were authored from ``DRAFT_v1``. Campaign use requires a frozen spec, which C6 enforces through
``aiquant.search.spec.require_frozen``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aiquant.search.spec import DEFAULT_SPEC_PATH, SearchSpec, load_search_spec

__all__ = ["DslLimits", "load_limits"]


@dataclass(frozen=True, slots=True)
class DslLimits:
    """The frozen DSL limits and their spec provenance."""

    window_grid_days: tuple[int, ...]
    expression_depth_max: int
    tunable_parameters_max: int
    window_grid_source: str
    depth_source: str
    parameters_source: str
    spec_sha256: str | None = None
    spec_path: str | None = None

    def on_grid(self, days: int) -> bool:
        """Whether a window in completed days is a member of the PD43 grid."""
        return days in self.window_grid_days

    def nearest_grid_members(self, days: int) -> tuple[int, int]:
        """The grid members just below and just above ``days`` (clamped at the ends)."""
        below = [member for member in self.window_grid_days if member < days]
        above = [member for member in self.window_grid_days if member > days]
        return (
            max(below) if below else min(self.window_grid_days),
            min(above) if above else max(self.window_grid_days),
        )


def _value(spec: SearchSpec, dotted_path: str) -> object:
    return spec.value(dotted_path)


def _source(spec: SearchSpec, dotted_path: str) -> str:
    """The ``source`` string of one parameter node (the loader guarantees the shape)."""
    node: object = spec.tree
    for part in dotted_path.split("."):
        if not isinstance(node, dict):  # pragma: no cover - the loader guarantees the shape
            raise ValueError(f"{dotted_path} is not a parameter node")
        node = node[part]
    if not isinstance(node, dict):  # pragma: no cover - the loader guarantees the shape
        raise ValueError(f"{dotted_path} is not a parameter node")
    source = node.get("source")
    if not isinstance(source, str):  # pragma: no cover - the loader guarantees the shape
        raise ValueError(f"{dotted_path} carries no source string")
    return source


def load_limits(path: Path | str = DEFAULT_SPEC_PATH) -> DslLimits:
    """Read, validate and hash ``specs/search_spec.yaml`` and return the DSL limits.

    Raises:
        aiquant.search.spec.SearchSpecError: the spec is not format-valid.
        KeyError: a limit is unresolved (it has no frozen value).
        TypeError: a limit carries an unexpected type (a defensive check; the loader already
            refuses floats and bare scalars).
    """
    spec = load_search_spec(path)
    grid = _value(spec, "dsl_limits.window_grid_days")
    depth = _value(spec, "search.expression_depth_max")
    parameters = _value(spec, "search.tunable_parameters_max")
    if not isinstance(grid, list) or not all(isinstance(day, int) for day in grid):
        raise TypeError("dsl_limits.window_grid_days must be a list of integers")
    if not isinstance(depth, int) or not isinstance(parameters, int):
        raise TypeError("the depth and parameter limits must be integers")
    return DslLimits(
        window_grid_days=tuple(grid),
        expression_depth_max=depth,
        tunable_parameters_max=parameters,
        window_grid_source=_source(spec, "dsl_limits.window_grid_days"),
        depth_source=_source(spec, "search.expression_depth_max"),
        parameters_source=_source(spec, "search.tunable_parameters_max"),
        spec_sha256=spec.sha256,
        spec_path=str(path),
    )
