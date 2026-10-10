"""Loader and canonical hash of ``specs/calibration_spec.yaml`` (WP8, [G p.9]).

[G p.9]: "Deliver a calibration_spec before evaluating performance. It must include all signal
signs, dates, breakpoints, weights, holding periods, return definitions, exclusions, cost scenarios
and missing-data actions. Any subsequent change receives a new version and an explanation."
Plan WP8: "The spec hash is stored in every run."

File format (every rule is enforced here, nothing is guessed):

* the document is a tree of mappings; the leaves are PARAMETER nodes ``{value, source[, note]}``
  or UNRESOLVED nodes ``{unresolved: true, source[, note]}`` (no value: not frozen);
* ``value`` is an ``int``, a ``bool``, a ``str`` (non-integers are quoted decimal strings: a YAML
  float is rejected so every number is exact) or a list of those;
* ``source`` is a non-empty string that cites a ``[G p.N]`` page or a decision ID (``D<n>``) or an
  exception ID (``E<n>``): "never invent a number";
* a bare scalar anywhere else (a number outside a ``value``/``source`` pair) is rejected, and so
  is a duplicate key.

``spec_hash`` is the SHA-256 of the canonical JSON (sorted keys, no whitespace, ASCII) of the
validated tree: it does not depend on key order, comments, quoting style or line endings of the
YAML file, and it changes if and only if a key, a value, a source or a note changes.

Freeze (D66, D79/D81): ``metadata.status`` is ``FROZEN_v2`` since the price-discontinuity ratio
of D79 was added (v1 was frozen by D66; D81 added the readings). A real-data pipeline must load the
spec with :func:`load_frozen_calibration_spec` (or call :func:`require_frozen`), which raises
:class:`CalibrationSpecNotFrozenError` for any other status; the plain
:func:`load_calibration_spec` still reads a draft (tests, drafting).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import yaml

__all__ = [
    "DEFAULT_SPEC_PATH",
    "FROZEN_STATUS",
    "CalibrationSpec",
    "CalibrationSpecError",
    "CalibrationSpecNotFrozenError",
    "canonical_json",
    "iter_parameters",
    "load_calibration_spec",
    "load_frozen_calibration_spec",
    "parse_calibration_spec",
    "require_frozen",
    "spec_hash",
]

DEFAULT_SPEC_PATH: Final = Path("specs/calibration_spec.yaml")
#: D66, D79/D81: the only ``metadata.status`` on which a real-data pipeline may run.
FROZEN_STATUS: Final = "FROZEN_v2"
_SOURCE_RE: Final = re.compile(r"(\[G p\.\d+[^\]]*\]|\bD\d+\b|\bE\d+\b)")
_PARAMETER_KEYS: Final = frozenset({"value", "source", "note"})
_UNRESOLVED_KEYS: Final = frozenset({"unresolved", "source", "note"})
_REQUIRED_SECTIONS: Final = (
    "metadata",
    "universe",
    "screen",
    "history",
    "dates",
    "signals",
    "ranking_and_legs",
    "portfolios",
    "holding_and_returns",
    "costs",
    "tolerance",
    "availability",
    "terminal_events",
    "labels",
    "missing_data",
    "unresolved",
)


class CalibrationSpecError(ValueError):
    """The calibration spec does not follow the format (the message names the path)."""


class CalibrationSpecNotFrozenError(CalibrationSpecError):
    """A real-data pipeline was asked to run on a spec that is not ``FROZEN_v2`` (D66, D79/D81)."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    out: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in out:
            raise CalibrationSpecError(
                f"duplicate key {key!r} at line {key_node.start_mark.line + 1}"
            )
        out[key] = loader.construct_object(value_node, deep=True)
    return out


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _is_scalar_value(value: object) -> bool:
    return isinstance(value, (bool, int, str)) and not isinstance(value, float)


def _check_node(node: object, path: str) -> None:
    if not isinstance(node, dict):
        raise CalibrationSpecError(
            f"{path}: a bare {type(node).__name__} is not allowed; wrap it in {{value, source}}"
        )
    for key in node:
        if not isinstance(key, str):
            raise CalibrationSpecError(f"{path}: keys must be strings, got {key!r}")
    if "value" in node or "unresolved" in node:
        _check_leaf(node, path)
        return
    if not node:
        raise CalibrationSpecError(f"{path}: an empty section")
    for key, child in node.items():
        _check_node(child, f"{path}.{key}" if path else key)


def _check_leaf(node: dict[str, Any], path: str) -> None:
    unresolved = "unresolved" in node
    allowed = _UNRESOLVED_KEYS if unresolved else _PARAMETER_KEYS
    extra = set(node) - allowed
    if extra:
        raise CalibrationSpecError(f"{path}: unexpected keys {sorted(extra)}")
    if unresolved:
        if node["unresolved"] is not True:
            raise CalibrationSpecError(f"{path}: 'unresolved' must be true")
        if "value" in node:
            raise CalibrationSpecError(f"{path}: an unresolved item carries no value")
    else:
        value = node["value"]
        items = value if isinstance(value, list) else [value]
        if isinstance(value, list) and not value:
            raise CalibrationSpecError(f"{path}: an empty list value")
        for item in items:
            if isinstance(item, float):
                raise CalibrationSpecError(
                    f"{path}: a float is not allowed; quote non-integers as decimal strings"
                )
            if not _is_scalar_value(item):
                raise CalibrationSpecError(f"{path}: unsupported value type {type(item).__name__}")
    source = node.get("source")
    if not isinstance(source, str) or not source.strip():
        raise CalibrationSpecError(f"{path}: every value needs a non-empty 'source'")
    if _SOURCE_RE.search(source) is None:
        raise CalibrationSpecError(f"{path}: source must cite a [G p.N] page or a D/E identifier")
    note = node.get("note")
    if note is not None and not isinstance(note, str):
        raise CalibrationSpecError(f"{path}: note must be a string")


def canonical_json(tree: Mapping[str, Any]) -> str:
    """Sorted keys, no whitespace, ASCII only: the exact bytes that are hashed."""
    return json.dumps(tree, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def spec_hash(tree: Mapping[str, Any]) -> str:
    """SHA-256 (hex) of the canonical JSON of a validated spec tree."""
    return hashlib.sha256(canonical_json(tree).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class CalibrationSpec:
    """A validated spec: the tree and its canonical SHA-256."""

    tree: Mapping[str, Any]
    sha256: str

    def value(self, dotted_path: str) -> Any:
        """The ``value`` of one parameter, e.g. ``value('screen.price_minimum_usd')``.

        Raises:
            KeyError: unknown path, or the node is unresolved (it has no value).
        """
        node: Any = self.tree
        for part in dotted_path.split("."):
            if not isinstance(node, dict) or part not in node:
                raise KeyError(dotted_path)
            node = node[part]
        if not isinstance(node, dict) or "value" not in node:
            raise KeyError(f"{dotted_path} is not a frozen parameter")
        return node["value"]


def iter_parameters(tree: Mapping[str, Any]) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Every leaf node (parameter or unresolved) with its dotted path, in sorted path order."""

    def walk(node: Mapping[str, Any], path: str) -> Iterator[tuple[str, Mapping[str, Any]]]:
        for key in sorted(node):
            child = node[key]
            here = f"{path}.{key}" if path else key
            if "value" in child or "unresolved" in child:
                yield here, child
            else:
                yield from walk(child, here)

    yield from walk(tree, "")


def parse_calibration_spec(text: str) -> CalibrationSpec:
    """Validate spec text and return the spec with its hash.

    Raises:
        CalibrationSpecError: any format violation, a missing required section, a duplicate key.
    """
    try:
        loaded = yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506  (SafeLoader subclass)
    except yaml.YAMLError as exc:
        raise CalibrationSpecError(f"not valid YAML: {exc}") from None
    if not isinstance(loaded, dict):
        raise CalibrationSpecError("the document must be a mapping of sections")
    missing = [s for s in _REQUIRED_SECTIONS if s not in loaded]
    if missing:
        raise CalibrationSpecError(f"missing sections: {missing}")
    unknown = sorted(set(loaded) - set(_REQUIRED_SECTIONS))
    if unknown:
        raise CalibrationSpecError(f"unknown sections: {unknown}")
    for section, child in loaded.items():
        if not isinstance(child, dict) or "value" in child or "unresolved" in child:
            raise CalibrationSpecError(f"{section}: a section must be a mapping of parameters")
        _check_node(child, str(section))
    return CalibrationSpec(tree=loaded, sha256=spec_hash(loaded))


def load_calibration_spec(path: Path | str = DEFAULT_SPEC_PATH) -> CalibrationSpec:
    """Read, validate and hash the spec file (UTF-8, newlines normalized by the YAML parser)."""
    return parse_calibration_spec(Path(path).read_text(encoding="utf-8"))


def require_frozen(spec: CalibrationSpec) -> CalibrationSpec:
    """Return ``spec`` if its ``metadata.status`` is :data:`FROZEN_STATUS`, else refuse (D66).

    Raises:
        CalibrationSpecNotFrozenError: the status is missing, not a string, or not ``FROZEN_v2``.
    """
    try:
        status = spec.value("metadata.status")
    except KeyError:
        raise CalibrationSpecNotFrozenError(
            "metadata.status is missing: the spec is not frozen"
        ) from None
    if status != FROZEN_STATUS:
        raise CalibrationSpecNotFrozenError(
            f"metadata.status is {status!r}, not {FROZEN_STATUS!r}: a real-data pipeline must "
            "not run on a spec that is not frozen (D66)"
        )
    return spec


def load_frozen_calibration_spec(path: Path | str = DEFAULT_SPEC_PATH) -> CalibrationSpec:
    """Read, validate and hash the spec, and require ``FROZEN_v2`` (entry of real-data runs)."""
    return require_frozen(load_calibration_spec(path))
