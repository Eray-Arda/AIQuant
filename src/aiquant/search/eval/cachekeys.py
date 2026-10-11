"""The versioned feature-cache key of a score node ([G p.7]; fixture R17/R18).

[G p.7]: "Derived caches include data version, operator version, universe version and split in their
key. Reusing a cache with a changed mask or vendor revision must fail visibly." The C3 fixture
(``tests/fixtures/hand/c3/05_cache_keys.yaml``) fixes the string form:

``material = "c3feature:v1" + "|data=" + data_version + "|op=" + operator_version
+ "|uni=" + universe_version + "|split=" + split + "|spec=" + spec_version + "|node=" + node_key``
and ``key = "sha256:" + sha256(material)``.

Every component is derived here from the request's own bytes/values — a caller cannot present a key
independently of the material it claims to describe (``FeatureCache.lookup`` refuses a presented key
that differs from the derived one). The construction is pure: no clock, no randomness, no IO.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from aiquant.search.eval.errors import EvaluationInputError

__all__ = [
    "CACHE_KEY_SCHEME",
    "CACHE_KEY_VERSION",
    "CacheKeyComponents",
    "CacheKeyRequest",
    "data_version_of",
    "node_key_of",
    "sha256_prefixed",
    "spec_version_of",
    "universe_version_of",
]

#: The declared key scheme prefix (fixture R17).
CACHE_KEY_VERSION: Final = "c3feature:v1"

#: The five components' order inside the material string (fixture R17).
CACHE_KEY_SCHEME: Final = ("data", "op", "uni", "split", "spec", "node")


def sha256_prefixed(payload: bytes | str) -> str:
    """``"sha256:" + sha256(payload)`` — the form every digest component is written in."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def hex_digest(payload: bytes) -> str:
    """The bare lowercase hex digest (no prefix), used inside the data-version construction."""
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True, slots=True)
class CacheKeyComponents:
    """The six components of one feature-cache key, each derived from its own input."""

    data_version: str
    operator_version: str
    universe_version: str
    split: str
    spec_version: str
    node_key: str

    def __post_init__(self) -> None:
        for name, value in (
            ("data_version", self.data_version),
            ("operator_version", self.operator_version),
            ("universe_version", self.universe_version),
            ("spec_version", self.spec_version),
            ("node_key", self.node_key),
        ):
            if not value.startswith("sha256:") or len(value) != len("sha256:") + 64:
                raise EvaluationInputError(
                    f"{name} must be a 'sha256:<64 hex>' digest, got {value!r}"
                )
        if not self.split:
            raise EvaluationInputError("the split component must name a region")

    def material(self) -> str:
        """The joined key material (fixture R17's fixed component order)."""
        return "|".join(
            (
                CACHE_KEY_VERSION,
                f"data={self.data_version}",
                f"op={self.operator_version}",
                f"uni={self.universe_version}",
                f"split={self.split}",
                f"spec={self.spec_version}",
                f"node={self.node_key}",
            )
        )

    def key(self) -> str:
        """``"sha256:" + sha256(material)`` — the cache key itself."""
        return sha256_prefixed(self.material())


@dataclass(frozen=True, slots=True)
class CacheKeyRequest:
    """Everything a key derives from: the components' inputs, not pre-computed digests.

    The request carries the **values** the digests are computed from (the world's table bytes, the
    compiled program, the membership table, the declared split and the frozen spec block), so a key
    is always a function of the request's own inputs.
    """

    program_hash: str
    release_tables: tuple[tuple[str, bytes], ...]
    membership_bytes: bytes
    split: str
    spec_block: Mapping[str, str]
    canonical_node: str
    required_history_days: int
    resolved_universe: str | None
    operator_set: str

    def components(self) -> CacheKeyComponents:
        """Derive the six components from this request's own inputs."""
        return CacheKeyComponents(
            data_version=data_version_of(self.release_tables),
            operator_version=self.program_hash,
            universe_version=universe_version_of(self.membership_bytes),
            split=self.split,
            spec_version=spec_version_of(self.spec_block),
            node_key=node_key_of(
                self.canonical_node,
                required_history_days=self.required_history_days,
                resolved_universe=self.resolved_universe,
                operator_set=self.operator_set,
            ),
        )

    def key(self) -> str:
        """The request's own cache key."""
        return self.components().key()


def data_version_of(release_tables: Sequence[tuple[str, bytes]]) -> str:
    """The `[G p.7]` data version: ``sha256`` of the LF-joined bare digests, in declared order.

    Fixture R18: the digest is computed from the release tables' own bytes in the world's declared
    file order, so the key reproduces bit-exactly from the fixture directory. Reordering the tables
    changes the version — the order is part of the declared construction, never a set.
    """
    if not release_tables:
        raise EvaluationInputError("a data version needs at least one release table")
    names = [name for name, _ in release_tables]
    if len(set(names)) != len(names):
        raise EvaluationInputError(f"a release table is declared twice: {names}")
    joined = "\n".join(hex_digest(payload) for _, payload in release_tables)
    return sha256_prefixed(joined)


def universe_version_of(membership_bytes: bytes) -> str:
    """The `[G p.7]` universe version: the digest of the membership table's own bytes."""
    return sha256_prefixed(membership_bytes)


def spec_version_of(spec_block: Mapping[str, str]) -> str:
    """The frozen parameter block's digest: the SHA-256 of its canonical JSON.

    The canonical JSON is sorted keys, compact separators, every value a string (the fixture's
    ``parameters_used.spec_block``; C2 section 5.1's spec hash).
    """
    import json

    if not spec_block:
        raise EvaluationInputError("a spec version needs a non-empty frozen parameter block")
    canonical = json.dumps(dict(spec_block), sort_keys=True, separators=(",", ":"))
    return sha256_prefixed(canonical)


def node_key_of(
    canonical_node: str,
    *,
    required_history_days: int,
    resolved_universe: str | None,
    operator_set: str,
) -> str:
    """The C2 node key: ``sha256("<canonical>@hist=<h>d@uni=<u>@ops=<v>")``.

    ``resolved_universe`` is ``None`` for a node without a cross-sectional universe; the placeholder
    ``-`` in the material is the declared spelling for that case, so no two cases collide.
    """
    if not canonical_node:
        raise EvaluationInputError("a node key needs the node's canonical text")
    if required_history_days < 0:
        raise EvaluationInputError("a node's required history must not be negative")
    material = (
        f"{canonical_node}@hist={required_history_days}d"
        f"@uni={resolved_universe if resolved_universe is not None else '-'}@ops={operator_set}"
    )
    return sha256_prefixed(material)
