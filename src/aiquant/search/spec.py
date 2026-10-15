"""Loader and canonical hash of ``specs/search_spec.yaml`` (C0a; plan_phase0c C0, [G p.35]).

The Phase 0C parameters live in their own spec file with their own version and freeze discipline
(plan_phase0c C0): ``specs/calibration_spec.yaml`` (equity) and ``specs/crypto_spec.yaml`` (0B) are
untouched and their version numbering is independent. This module mirrors the discipline of
:mod:`aiquant.crypto.spec` and adds the Phase 0C status pair:

* the real file is ``DRAFT_v1`` while C0a's two measured blocks (``C0B-MEASURED``: the partition
  lock's coverage evidence and MERNE) carry no value; the only status on which a campaign may run
  is :data:`FROZEN_STATUS` (``FROZEN_v4``): C0b reached ``FROZEN_v1`` with MERNE filled from the
  PB5 baseline report and the partition lock evidenced, C5's fit filled the generator parameters
  as ``FROZEN_v2`` ([G p.9]; PD45), the shape/clustering completion (the fitted volatility-scale
  process, design §19) re-issued it as ``FROZEN_v3``, and the sign-mix completion (design §21,
  which closes the skew row) re-issued it as ``FROZEN_v4`` — so ``FROZEN_v1``, ``FROZEN_v2`` and
  ``FROZEN_v3`` are *superseded* statuses and are refused (plan section 9, before the first
  calibration campaign and before any result is viewed [G p.3, 25]).
* a ``source`` may cite a ``[G p.N]`` page, a ``PDn`` proposed default (frozen by the controller
  under the AFK mandate of 2026-10-11, user review pending; plan_phase0c section 5), or a
  ``Dn``/``En`` identifier.

File format (every rule is enforced here, nothing is guessed):

* the document is a tree of mappings; the leaves are PARAMETER nodes ``{value, source[, note]}`` or
  UNRESOLVED nodes ``{unresolved: true, source[, note]}`` (no value: not frozen);
* ``value`` is an ``int``, a ``bool``, a ``str`` (non-integers are quoted decimal strings: a YAML
  float is rejected so every number is exact) or a list of those;
* a bare scalar anywhere else (a number outside a ``value``/``source`` pair) is rejected, and so is
  a duplicate key; a missing or unknown top-level section is rejected.

``spec_hash`` is the SHA-256 of the canonical JSON (sorted keys, no whitespace, ASCII) of the
validated tree: it does not depend on key order, comments, quoting style or line endings of the YAML
file, and it changes if and only if a key, a value, a source or a note changes.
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
    "DRAFT_STATUS",
    "FROZEN_STATUS",
    "SUPERSEDED_STATUSES",
    "SearchSpec",
    "SearchSpecError",
    "SearchSpecNotFrozenError",
    "canonical_json",
    "iter_parameters",
    "load_frozen_search_spec",
    "load_search_spec",
    "parse_search_spec",
    "require_frozen",
    "spec_hash",
]

DEFAULT_SPEC_PATH: Final = Path("specs/search_spec.yaml")
#: The only ``metadata.status`` on which a campaign may run (plan_phase0c C0; PD45; [G p.9]).
#: ``FROZEN_v1`` was C0b's measured freeze; C5 re-issued the spec as ``FROZEN_v2`` with
#: ``generator.fitted_vector`` filled and the stale header refreshed, then as ``FROZEN_v3`` with
#: the shape/clustering completion of the fitted construction (design §19), and then as
#: ``FROZEN_v4`` with the sign-mix completion (design §21). Only the latest version is
#: campaign-legal.
FROZEN_STATUS: Final = "FROZEN_v4"
#: The superseded frozen statuses: frozen once, refused now (``v1`` has the generator unfitted,
#: ``v2`` has it fitted without the volatility-scale process, ``v3`` without the sign-mix — the
#: certification gate needs v4, whose every PD45 row sits inside its estimator band).
SUPERSEDED_STATUSES: Final = ("FROZEN_v1", "FROZEN_v2", "FROZEN_v3")
#: The C0a status: format-valid, hashable, and refused by :func:`require_frozen`.
DRAFT_STATUS: Final = "DRAFT_v1"
_SOURCE_RE: Final = re.compile(r"(\[G p\.\d+[^\]]*\]|\bPD\d+\b|\bD\d+\b|\bE\d+\b)")
_PARAMETER_KEYS: Final = frozenset({"value", "source", "note"})
_UNRESOLVED_KEYS: Final = frozenset({"unresolved", "source", "note"})
_REQUIRED_SECTIONS: Final = (
    "metadata",
    "search",
    "certification",
    "partition",
    "purge_embargo",
    "walk_forward",
    "primary_test",
    "pbo",
    "cpcv",
    "dsr",
    "bootstrap",
    "nulls",
    "seeds",
    "proposer",
    "budget",
    "costs",
    "dsl_limits",
    "missing_score",
    "generator",
    "merne",
    "registry",
    "promotion",
    "power",
    "region_scoping",
    "neighborhood",
    "gates",
    "missing_data",
    "unresolved",
)


class SearchSpecError(ValueError):
    """The search spec does not follow the format (the message names the path)."""


class SearchSpecNotFrozenError(SearchSpecError):
    """A campaign path was asked to run on a spec that is not ``FROZEN_v4`` (plan_phase0c C0)."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    out: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in out:
            raise SearchSpecError(f"duplicate key {key!r} at line {key_node.start_mark.line + 1}")
        out[key] = loader.construct_object(value_node, deep=True)
    return out


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _is_scalar_value(value: object) -> bool:
    return isinstance(value, (bool, int, str)) and not isinstance(value, float)


def _check_node(node: object, path: str) -> None:
    if not isinstance(node, dict):
        raise SearchSpecError(
            f"{path}: a bare {type(node).__name__} is not allowed; wrap it in {{value, source}}"
        )
    for key in node:
        if not isinstance(key, str):
            raise SearchSpecError(f"{path}: keys must be strings, got {key!r}")
    if "value" in node or "unresolved" in node:
        _check_leaf(node, path)
        return
    if not node:
        raise SearchSpecError(f"{path}: an empty section")
    for key, child in node.items():
        _check_node(child, f"{path}.{key}" if path else key)


def _check_leaf(node: dict[str, Any], path: str) -> None:
    unresolved = "unresolved" in node
    allowed = _UNRESOLVED_KEYS if unresolved else _PARAMETER_KEYS
    extra = set(node) - allowed
    if extra:
        raise SearchSpecError(f"{path}: unexpected keys {sorted(extra)}")
    if unresolved:
        if node["unresolved"] is not True:
            raise SearchSpecError(f"{path}: 'unresolved' must be true")
        if "value" in node:
            raise SearchSpecError(f"{path}: an unresolved item carries no value")
    else:
        value = node["value"]
        items = value if isinstance(value, list) else [value]
        if isinstance(value, list) and not value:
            raise SearchSpecError(f"{path}: an empty list value")
        for item in items:
            if isinstance(item, float):
                raise SearchSpecError(
                    f"{path}: a float is not allowed; quote non-integers as decimal strings"
                )
            if not _is_scalar_value(item):
                raise SearchSpecError(f"{path}: unsupported value type {type(item).__name__}")
    source = node.get("source")
    if not isinstance(source, str) or not source.strip():
        raise SearchSpecError(f"{path}: every value needs a non-empty 'source'")
    if _SOURCE_RE.search(source) is None:
        raise SearchSpecError(
            f"{path}: source must cite a [G p.N] page, a PDn default or a D/E identifier"
        )
    note = node.get("note")
    if note is not None and not isinstance(note, str):
        raise SearchSpecError(f"{path}: note must be a string")


def canonical_json(tree: Mapping[str, Any]) -> str:
    """Sorted keys, no whitespace, ASCII only: the exact bytes that are hashed."""
    return json.dumps(tree, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def spec_hash(tree: Mapping[str, Any]) -> str:
    """SHA-256 (hex) of the canonical JSON of a validated spec tree."""
    return hashlib.sha256(canonical_json(tree).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class SearchSpec:
    """A validated search spec: the tree and its canonical SHA-256."""

    tree: Mapping[str, Any]
    sha256: str

    def value(self, dotted_path: str) -> Any:
        """The ``value`` of one parameter, e.g. ``value('search.hypotheses_max')``.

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


def parse_search_spec(text: str) -> SearchSpec:
    """Validate spec text and return the spec with its hash.

    Raises:
        SearchSpecError: any format violation, a missing/unknown required section, a duplicate key.
    """
    try:
        loaded = yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506  (SafeLoader subclass)
    except yaml.YAMLError as exc:
        raise SearchSpecError(f"not valid YAML: {exc}") from None
    if not isinstance(loaded, dict):
        raise SearchSpecError("the document must be a mapping of sections")
    missing = [s for s in _REQUIRED_SECTIONS if s not in loaded]
    if missing:
        raise SearchSpecError(f"missing sections: {missing}")
    unknown = sorted(set(loaded) - set(_REQUIRED_SECTIONS))
    if unknown:
        raise SearchSpecError(f"unknown sections: {unknown}")
    for section, child in loaded.items():
        if not isinstance(child, dict) or "value" in child or "unresolved" in child:
            raise SearchSpecError(f"{section}: a section must be a mapping of parameters")
        _check_node(child, str(section))
    return SearchSpec(tree=loaded, sha256=spec_hash(loaded))


def load_search_spec(path: Path | str = DEFAULT_SPEC_PATH) -> SearchSpec:
    """Read, validate and hash the spec file (UTF-8, newlines normalized by the YAML parser)."""
    return parse_search_spec(Path(path).read_text(encoding="utf-8"))


def require_frozen(spec: SearchSpec) -> SearchSpec:
    """Return ``spec`` if its ``metadata.status`` is :data:`FROZEN_STATUS`, else refuse.

    Raises:
        SearchSpecNotFrozenError: the status is missing, not a string, or not ``FROZEN_v4``. A
            *superseded* frozen status (``FROZEN_v1``/``FROZEN_v2``/``FROZEN_v3``) refuses with its
            own message: the campaign path never runs on a version the current freeze supersedes.
    """
    try:
        status = spec.value("metadata.status")
    except KeyError:
        raise SearchSpecNotFrozenError(
            "metadata.status is missing: the search spec is not frozen"
        ) from None
    if status in SUPERSEDED_STATUSES:
        raise SearchSpecNotFrozenError(
            f"metadata.status is {status!r}, a superseded frozen status: the spec was re-issued as "
            f"{FROZEN_STATUS!r} with generator.fitted_vector filled (PD45; C5) and a campaign must "
            "not run on the version it supersedes"
        )
    if status != FROZEN_STATUS:
        raise SearchSpecNotFrozenError(
            f"metadata.status is {status!r}, not {FROZEN_STATUS!r}: a campaign must not run on a "
            "search spec that is not frozen (plan_phase0c C0; C0B-MEASURED blocks unfilled)"
        )
    return spec


def load_frozen_search_spec(path: Path | str = DEFAULT_SPEC_PATH) -> SearchSpec:
    """Read, validate and hash the spec, and require ``FROZEN_v4`` (entry of campaign runs)."""
    return require_frozen(load_search_spec(path))
