"""Canonical serialisation and a stable hash of reference-engine output (plan WP3, [G p.33]).

``Fraction`` values serialise as exact strings (``"3/2"`` or ``"5"``), so the hash is exact and
independent of float formatting or platform. Keys are sorted, separators fixed, ``None`` is
``null``. Equal event logs always give identical text and hash; nondeterminism would show up as a
changed hash (it is a defect, never a flaky test).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any


def _jsonable(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, str | int):
        return value
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, Sequence):
        return [_jsonable(v) for v in value]
    raise TypeError(f"cannot serialise {type(value).__name__} canonically (floats are not allowed)")


def canonical_json(events: Sequence[Mapping[str, Any]]) -> str:
    """Return the canonical JSON text of an event log.

    Raises:
        TypeError: for a value that is not str, int, bool, None, Fraction, mapping or sequence
            (in particular a float: the reference ledger must stay exact).
    """
    return json.dumps(_jsonable(list(events)), sort_keys=True, separators=(",", ":"))


def events_hash(events: Sequence[Mapping[str, Any]]) -> str:
    """SHA-256 (hex) of :func:`canonical_json`."""
    return hashlib.sha256(canonical_json(events).encode("utf-8")).hexdigest()
