"""The published text of an exact value: the class-7 full-span serialization rule (PB5).

The PB5 report publishes exact ``Fraction`` values as plain strings — one string per day, one per
instrument — and the real full-span run compounds price **ratios** (the xsmom growth factor, the
venue benchmark's returns) day after day, so the exact form of a late-span value is a fraction
whose terms run to hundreds of thousands of digits (the class-7 family: the run died serializing a
2,376th-day equity at CPython's 200,000-digit ``int <-> str`` bound). CPython's ``int -> str`` is
also quadratic, so even the values that *fit* under the run's raised guard made the report phase of
a 634-day probe run for hours without finishing.

This module is the single place the PB5 paths decide how such a value is rendered. It routes
through the shared exact-number vocabulary of :mod:`aiquant.runs.numbers` (the runner/equity
reports' existing conventions, D104 follow-up) — never through ``str(Fraction)`` on a value that may
be huge:

* a value whose exact text is at most :data:`MAX_FRACTION_CHARS` characters is published as that
  text, byte-for-byte what ``str(Fraction)`` renders (``"n/d"``, an integer as ``"n"``), so every
  value the fixtures and the earlier runs rendered keeps its exact bytes;
* a value above it is published as the documented digest, ``{"fraction_sha256": <hex>}``: the
  SHA-256 of the fraction text when that text is producible, else of the documented byte encoding
  of :func:`~aiquant.runs.numbers.fraction_bytes_sha256` — the same definition
  :func:`~aiquant.runs.numbers.exact_number_json` publishes. The digest is a pure function of the
  value, so two runs of the same inputs render identical bytes and can be compared directly.

The route is decided from the integers' bit lengths and never converts a huge integer to text, and
the digest is linear in the value's bytes (the xsmom record alone carries hundreds of thousands of
above-the-limit values per book, so a per-value exact character count would cost hours). The report
stays small: a digest is ~90 bytes where the text it replaces can be hundreds of kilobytes.

**A reader that parses a published series as numbers must know this form.** The full-span report's
per-day series (`daily_net_account_returns`, `no_cost_daily_net_returns`, the cost scenarios, the
equity path) are exact fraction strings only while they fit the limit: from the class-7 boundary
on, an entry is the ``{"fraction_sha256": ...}`` digest object, which is deliberately *not* a
number. The measured boundary on the real archive is early (a completed 200-day probe already has
72 of 200 xsmom net-return entries above the limit; the last is 4,777 characters), so every
consumer of the frozen report — C0b's MERNE reader (PD46), PB6's checks — must accept the digest
form or read a run that publishes the exact text under its own name. Do not "fix" a consumer by
lowering the limit: the pair's byte comparison rests on it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from fractions import Fraction
from typing import Any, Final, TypeAlias

from aiquant.runs.numbers import exact_text as _exact_text

__all__ = [
    "MAX_FRACTION_CHARS",
    "ExactText",
    "exact_text",
    "exact_text_list",
    "exact_text_map",
]

#: The established project convention (the same 200 characters as ``recon.packet``,
#: ``runs.phase2b``, ``runs.counts_cli``, ``runs.performance_cli`` and ``search.eval.packet``): a
#: fraction text longer than this is published as its digest instead. The pb5 fixture's longest
#: published fraction is 188 characters, so every fixture-scale value renders exactly as before.
MAX_FRACTION_CHARS: Final = 200

#: The published text of one exact value: the fraction text, or its digest form above the limit.
ExactText: TypeAlias = str | dict[str, Any]


def exact_text(value: Fraction) -> ExactText:
    """The published text of one exact value (:data:`MAX_FRACTION_CHARS`, never ``str`` on huge)."""
    return _exact_text(value, max_fraction_chars=MAX_FRACTION_CHARS)


def exact_text_list(values: Iterable[Fraction]) -> list[ExactText]:
    """Every value of a per-day exact series, each rendered by :func:`exact_text`."""
    return [exact_text(value) for value in values]


def exact_text_map(values: Mapping[str, Fraction]) -> dict[str, ExactText]:
    """A per-instrument exact map, keys sorted (the report's deterministic order).

    The callers all rendered these maps ``sorted`` before this module existed; sorting here keeps
    every map's key order, and so every rendered byte, exactly as it was.
    """
    return {name: exact_text(values[name]) for name in sorted(values)}
