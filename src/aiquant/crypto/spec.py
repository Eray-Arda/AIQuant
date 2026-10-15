"""Loader and canonical hash of ``specs/crypto_spec.yaml`` (PB0; plan_phase0b PB0, [G p.9, 35]).

The Phase 0B parameters live in their own spec file with their own version and freeze discipline
(plan section 5, D82): the equity ``specs/calibration_spec.yaml`` is untouched by Phase 0B and its
version numbering is independent. This module mirrors the discipline of
:mod:`aiquant.equity.calibration` and adds two Phase 0B facts:

* a ``source`` may cite a ``[G p.N]`` page, a ``PDn`` proposed default (frozen by the controller
  under the AFK mandate of 2026-10-11, user review pending; ``docs/plan_phase0b.md`` section 5), or
  a ``Dn``/``En`` identifier;
* ``metadata.status`` is the current frozen version of the crypto spec; the real default and every
  real-data run must load the spec with :func:`load_frozen_crypto_spec` (or call
  :func:`require_frozen`) and will refuse anything other than :data:`FROZEN_STATUS`. The spec moves
  v1 -> v2 -> v3, each with a written reason on the ``metadata`` rows
  (``version_2_change_reason`` / ``version_3_change_reason``): v2 (2026-10-11, D110) added the
  ``TRADIFI_PERPETUAL`` venue contract family found in the live ``exchangeInfo`` snapshot; v3
  (2026-10-12, the controller's E7 decision) added the ``records`` section — the report manifest's
  form — and is ADDITIVE (no existing value changed). **The v3 addendum does not rebase any frozen
  run**: the frozen PB5 baselines pair ran under ``FROZEN_v2``, whose canonical hash its own freeze
  manifest records (``reports/pb5/baseline_freeze.json spec_canonical_json_sha256``), and all later
  comparisons use the pair's exact frozen versions ([G p.16]); a re-run under a later version is a
  new pair, never a mutation of this one.

File format (every rule is enforced here, nothing is guessed):

* the document is a tree of mappings; the leaves are PARAMETER nodes ``{value, source[, note]}`` or
  UNRESOLVED nodes ``{unresolved: true, source[, note]}`` (no value: not frozen);
* ``value`` is an ``int``, a ``bool``, a ``str`` (non-integers are quoted decimal strings: a YAML
  float is rejected so every number is exact) or a list of those;
* ``source`` is a non-empty string that cites a ``[G p.N]`` page, a ``PDn`` default or a
  ``Dn``/``En`` identifier: "never invent a number";
* a bare scalar anywhere else (a number outside a ``value``/``source`` pair) is rejected, and so is
  a duplicate key.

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
    "FROZEN_STATUS",
    "CryptoSpec",
    "CryptoSpecError",
    "CryptoSpecNotFrozenError",
    "canonical_json",
    "iter_parameters",
    "load_crypto_spec",
    "load_frozen_crypto_spec",
    "parse_crypto_spec",
    "require_frozen",
    "spec_hash",
]

DEFAULT_SPEC_PATH: Final = Path("specs/crypto_spec.yaml")
#: The only ``metadata.status`` on which a real-data pipeline may run (plan PB0; D82; v2 from the
#: TRADIFI_PERPETUAL classification follow-up, D110; v3 from the ``records``-section addendum that
#: closes the PK5 escalation E7, additive — the frozen PB5 pair's provenance stays its own freeze
#: manifest, which records the FROZEN_v2 canonical hash it ran under).
FROZEN_STATUS: Final = "FROZEN_v3"
_SOURCE_RE: Final = re.compile(r"(\[G p\.\d+[^\]]*\]|\bPD\d+\b|\bD\d+\b|\bE\d+\b)")
_PARAMETER_KEYS: Final = frozenset({"value", "source", "note"})
_UNRESOLVED_KEYS: Final = frozenset({"unresolved", "source", "note"})
_REQUIRED_SECTIONS: Final = (
    "metadata",
    "venue",
    "acquisition",
    "bars",
    "decision",
    "eligibility",
    "accounting",
    "costs",
    "capacity",
    "risk",
    "baselines",
    "comparators",
    "report",
    "records",
    "labels",
    "tolerance",
    "gates",
    "missing_data",
    "dates",
    "unresolved",
)


class CryptoSpecError(ValueError):
    """The crypto spec does not follow the format (the message names the path)."""


class CryptoSpecNotFrozenError(CryptoSpecError):
    """A real-data pipeline was asked to run on a spec that is not ``FROZEN_v3`` (plan PB0)."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    out: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if key in out:
            raise CryptoSpecError(f"duplicate key {key!r} at line {key_node.start_mark.line + 1}")
        out[key] = loader.construct_object(value_node, deep=True)
    return out


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def _is_scalar_value(value: object) -> bool:
    return isinstance(value, (bool, int, str)) and not isinstance(value, float)


def _check_node(node: object, path: str) -> None:
    if not isinstance(node, dict):
        raise CryptoSpecError(
            f"{path}: a bare {type(node).__name__} is not allowed; wrap it in {{value, source}}"
        )
    for key in node:
        if not isinstance(key, str):
            raise CryptoSpecError(f"{path}: keys must be strings, got {key!r}")
    if "value" in node or "unresolved" in node:
        _check_leaf(node, path)
        return
    if not node:
        raise CryptoSpecError(f"{path}: an empty section")
    for key, child in node.items():
        _check_node(child, f"{path}.{key}" if path else key)


def _check_leaf(node: dict[str, Any], path: str) -> None:
    unresolved = "unresolved" in node
    allowed = _UNRESOLVED_KEYS if unresolved else _PARAMETER_KEYS
    extra = set(node) - allowed
    if extra:
        raise CryptoSpecError(f"{path}: unexpected keys {sorted(extra)}")
    if unresolved:
        if node["unresolved"] is not True:
            raise CryptoSpecError(f"{path}: 'unresolved' must be true")
        if "value" in node:
            raise CryptoSpecError(f"{path}: an unresolved item carries no value")
    else:
        value = node["value"]
        items = value if isinstance(value, list) else [value]
        if isinstance(value, list) and not value:
            raise CryptoSpecError(f"{path}: an empty list value")
        for item in items:
            if isinstance(item, float):
                raise CryptoSpecError(
                    f"{path}: a float is not allowed; quote non-integers as decimal strings"
                )
            if not _is_scalar_value(item):
                raise CryptoSpecError(f"{path}: unsupported value type {type(item).__name__}")
    source = node.get("source")
    if not isinstance(source, str) or not source.strip():
        raise CryptoSpecError(f"{path}: every value needs a non-empty 'source'")
    if _SOURCE_RE.search(source) is None:
        raise CryptoSpecError(
            f"{path}: source must cite a [G p.N] page, a PDn default or a D/E identifier"
        )
    note = node.get("note")
    if note is not None and not isinstance(note, str):
        raise CryptoSpecError(f"{path}: note must be a string")


def canonical_json(tree: Mapping[str, Any]) -> str:
    """Sorted keys, no whitespace, ASCII only: the exact bytes that are hashed."""
    return json.dumps(tree, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def spec_hash(tree: Mapping[str, Any]) -> str:
    """SHA-256 (hex) of the canonical JSON of a validated spec tree."""
    return hashlib.sha256(canonical_json(tree).encode("ascii")).hexdigest()


@dataclass(frozen=True)
class CryptoSpec:
    """A validated crypto spec: the tree and its canonical SHA-256."""

    tree: Mapping[str, Any]
    sha256: str

    def value(self, dotted_path: str) -> Any:
        """The ``value`` of one parameter, e.g. ``value('decision.decision')``.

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


def parse_crypto_spec(text: str) -> CryptoSpec:
    """Validate spec text and return the spec with its hash.

    Raises:
        CryptoSpecError: any format violation, a missing required section, a duplicate key.
    """
    try:
        loaded = yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506  (SafeLoader subclass)
    except yaml.YAMLError as exc:
        raise CryptoSpecError(f"not valid YAML: {exc}") from None
    if not isinstance(loaded, dict):
        raise CryptoSpecError("the document must be a mapping of sections")
    missing = [s for s in _REQUIRED_SECTIONS if s not in loaded]
    if missing:
        raise CryptoSpecError(f"missing sections: {missing}")
    unknown = sorted(set(loaded) - set(_REQUIRED_SECTIONS))
    if unknown:
        raise CryptoSpecError(f"unknown sections: {unknown}")
    for section, child in loaded.items():
        if not isinstance(child, dict) or "value" in child or "unresolved" in child:
            raise CryptoSpecError(f"{section}: a section must be a mapping of parameters")
        _check_node(child, str(section))
    return CryptoSpec(tree=loaded, sha256=spec_hash(loaded))


def load_crypto_spec(path: Path | str = DEFAULT_SPEC_PATH) -> CryptoSpec:
    """Read, validate and hash the spec file (UTF-8, newlines normalized by the YAML parser)."""
    return parse_crypto_spec(Path(path).read_text(encoding="utf-8"))


def require_frozen(spec: CryptoSpec) -> CryptoSpec:
    """Return ``spec`` if its ``metadata.status`` is :data:`FROZEN_STATUS`, else refuse.

    Raises:
        CryptoSpecNotFrozenError: the status is missing, not a string, or not ``FROZEN_v3``.
    """
    try:
        status = spec.value("metadata.status")
    except KeyError:
        raise CryptoSpecNotFrozenError(
            "metadata.status is missing: the spec is not frozen"
        ) from None
    if status != FROZEN_STATUS:
        raise CryptoSpecNotFrozenError(
            f"metadata.status is {status!r}, not {FROZEN_STATUS!r}: a real-data pipeline must not "
            "run on a crypto spec that is not frozen (plan_phase0b PB0)"
        )
    return spec


def load_frozen_crypto_spec(path: Path | str = DEFAULT_SPEC_PATH) -> CryptoSpec:
    """Read, validate and hash the spec, and require ``FROZEN_v3`` (entry of real-data runs)."""
    return require_frozen(load_crypto_spec(path))
