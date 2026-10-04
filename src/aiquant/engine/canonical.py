"""Canonical serialisation and a stable hash of engine output (plan WP3, [G p.33]).

Representation (explicit and documented, decision D21):

* ``Fraction`` serialises as the JSON string ``"p/q"`` (or ``"p"`` when ``q == 1``), ``Decimal`` as
  the JSON string of its exact positional text (``format(d, "f")``), keys are sorted, separators are
  fixed, ``None`` is ``null``, ``int`` is a JSON number. Equal event logs always give identical
  text and hash; nondeterminism would show up as a changed hash (it is a defect, never flaky).
* Integers are written digit by digit through :func:`format_int`, **not** through ``str(int)`` or
  ``json.dumps``, because CPython refuses ``int <-> str`` conversion beyond
  ``sys.get_int_max_str_digits()`` (4300 digits by default). A long exact run (thousands of
  sessions) produces fractions with numerators and denominators far above that limit, and hashing
  must never fail on them. Large integers go through ``decimal.Decimal(int)``, which is exact and
  not subject to that limit, and give the same text as ``str(int)``; so the hash of a log whose
  integers are small is unchanged by this rule. The process-wide limit is never modified.
* Floats are rejected: the ledger must stay exact or decimal.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from fractions import Fraction
from typing import Any

#: Integers below this many bits are formatted with ``str`` (far under any legal digit limit, the
#: smallest configurable one being 640 digits = about 2127 bits); larger ones through ``Decimal``.
_SMALL_INT_BITS = 2000


def format_int(value: int) -> str:
    """Decimal text of an integer of any size, independent of ``sys.get_int_max_str_digits``."""
    if value.bit_length() <= _SMALL_INT_BITS:
        return str(value)
    return format(Decimal(value), "f")


def _write(value: Any, out: list[str]) -> None:
    if value is None:
        out.append("null")
    elif isinstance(value, bool):
        out.append("true" if value else "false")
    elif isinstance(value, str):
        out.append(json.dumps(value))
    elif isinstance(value, int):
        out.append(format_int(value))
    elif isinstance(value, Fraction):
        text = format_int(value.numerator)
        if value.denominator != 1:
            text += "/" + format_int(value.denominator)
        out.append(json.dumps(text))
    elif isinstance(value, Decimal):
        if not value.is_finite():
            raise TypeError(f"cannot serialise the non-finite Decimal {value!r} canonically")
        out.append(json.dumps(format(value, "f")))
    elif isinstance(value, Mapping):
        items = sorted(((str(k), v) for k, v in value.items()), key=lambda kv: kv[0])
        out.append("{")
        for i, (key, item) in enumerate(items):
            if i:
                out.append(",")
            out.append(json.dumps(key))
            out.append(":")
            _write(item, out)
        out.append("}")
    elif isinstance(value, Sequence):
        out.append("[")
        for i, item in enumerate(value):
            if i:
                out.append(",")
            _write(item, out)
        out.append("]")
    else:
        raise TypeError(
            f"cannot serialise {type(value).__name__} canonically (floats are not allowed)"
        )


def canonical_json(events: Sequence[Mapping[str, Any]]) -> str:
    """Return the canonical JSON text of an event log.

    Raises:
        TypeError: for a value that is not str, int, bool, None, Fraction, finite Decimal, mapping
            or sequence (in particular a float: the ledger must stay exact or decimal).
    """
    out: list[str] = []
    _write(list(events), out)
    return "".join(out)


def events_hash(events: Sequence[Mapping[str, Any]]) -> str:
    """SHA-256 (hex) of :func:`canonical_json`."""
    return hashlib.sha256(canonical_json(events).encode("utf-8")).hexdigest()
