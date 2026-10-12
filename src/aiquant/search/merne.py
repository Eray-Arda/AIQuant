"""MERNE — the minimum economically relevant net effect (C0b; PD46; [G p.25]).

[G p.25]: "Choose a minimum economically relevant net effect and document the sample size
supporting its recovery." PD46 anchors that effect to a **measured** burden and forbids a
full-sample short-cut: "MERNE = 2 x the measured daily cost drag of the frozen 0B cross-sectional
momentum baseline on the locked discovery region at 1x costs (published in the PB5 baseline
report); computed in C0 from that report **restricted to the discovery region** (fallback:
recompute the drag from the frozen baseline's stored daily return series on the discovery region —
never a full-sample figure, which would leak validation/holdout cost information into the
preregistered effect) and frozen in `search_spec.yaml` before any null or power run".

The reading fixed in ``specs/c0b_design.md`` (C0b-5..C0b-9): the drag is the frozen report's
published **no-cost arm minus its 1x net arm**, per day, averaged over the discovery-region days
(both are [G p.16] report fields; the no-cost arm is the ratified E9 reading "neither trading costs
nor funding", so the difference is the baseline's whole measured cost burden — trading costs
**and** funding — at the decision's 1x scenario, PD42). The measurement also publishes the
decomposition ``mean((funding + trading_costs)/denominator)`` as evidence beside the primary
figure, and MERNE = 2 x the drag exactly.

Two structural guards keep the discovery restriction honest:

* the function that computes the drag **always** takes the locked window and has no parameter or
  mode that computes over the full sample (C0b-9);
* the per-day calendar of the report's series must be *verifiable* — the report's own date-bearing
  fields (per-baseline ``eligible_count`` keys, or the header's span + decision count) have to
  agree with the series length, or the measurement refuses (``CALENDAR_UNVERIFIABLE``) rather than
  silently reporting a full-sample figure (C0b-7).

Nothing here reads a clock, a network or a random source; every number is exact ``Fraction``
arithmetic over the report's own published readings.

**The published item shapes (design C0b-18).** A per-day value (and any exact number this module
reads) is published in one of two documented shapes — the PB5 report writer uses
``aiquant.runs.numbers.exact_number_json`` with a character limit (200), so a value whose exact
fraction text is short stays a plain string and a longer one becomes a mapping:

* a **plain exact string** (``"33/130"``, ``"8"``) — parsed exactly; or
* an **encoded mapping** ``{decimal, decimal_is_exact}`` plus exactly one of ``fraction`` (the
  exact text — the writer emits this variant only with the limit unset or the text fitting) or
  ``fraction_sha256`` (the digest of the exact fraction, with ``fraction_chars`` the length of the
  text it would have had). A ``decimal_is_exact: true`` item's decimal *is* the exact value at
  that precision (``Fraction(decimal)`` is exact — never re-derived), and its ``fraction_sha256``
  is re-derived with the writer's own ``runs.numbers.fraction_sha256`` and must match; a
  ``decimal_is_exact: false`` item's decimal is the writer's 15-significant-digit rendering, used
  as published and recorded as an approximation.

Every item's shape is validated; an unknown key, a missing field, a bare digest without its
decimal or any other shape refuses typed (``NUMBER_SHAPE_UNSUPPORTED``) — an item is never
silently skipped, and no full-sample or raw-value figure is ever substituted. The drag's precision
provenance (exact vs decimal-approximated items per contributing series) is published in the
phase-2 artifact ``reports/gate_c/c0b/merne.json``.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext
from enum import StrEnum
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

from aiquant.runs.numbers import exact_fraction_chars, fraction_sha256

__all__ = [
    "DEFAULT_FREEZE_PATH",
    "DEFAULT_REPORT_PATH",
    "DISPLAY_DECIMAL_DIGITS",
    "DRAG_INPUT_SERIES",
    "ENCODED_ITEM_KEYS",
    "ITEM_KINDS",
    "REPORT_MARKER",
    "XSMOM_NAME",
    "DiscoveryCostDrag",
    "MerneError",
    "MerneMeasurement",
    "MerneRefusal",
    "SeriesPrecision",
    "XsmomDailySeries",
    "compute_merne",
    "discovery_region_drag",
    "fraction_text",
    "read_freeze",
    "read_report",
    "xsmom_daily_series",
]

DEFAULT_REPORT_PATH: Final = Path("reports/pb5/baselines.json")
DEFAULT_FREEZE_PATH: Final = Path("reports/pb5/baseline_freeze.json")
#: The writer's own report marker (``baselines_cli._header``).
REPORT_MARKER: Final = "pb5_crypto_baselines"
#: The frozen baseline PD46 anchors on ([G p.16]'s cross-sectional momentum).
XSMOM_NAME: Final = "xsmom"
#: Display precision of the labelled decimal renderings in the artifact (never the spec value).
DISPLAY_DECIMAL_DIGITS: Final = 30
#: The series that feed the drag (the x1 arm is a comparison input, not a drag input).
DRAG_INPUT_SERIES: Final[tuple[str, ...]] = (
    "daily_net_account_returns",
    "no_cost_daily_net_returns",
    "funding",
    "trading_costs",
    "denominator_usd",
)
#: The keys ``runs.numbers.exact_number_json`` may publish in an encoded item (C0b-18).
ENCODED_ITEM_KEYS: Final[frozenset[str]] = frozenset(
    {"fraction", "fraction_sha256", "fraction_chars", "decimal", "decimal_is_exact"}
)
#: The keys of the **opaque** digest form (``runs.numbers.exact_text`` above the limit): no
#: decimal reading at all. The PB5 writer publishes it for scalars such as ``denominator_usd``.
OPAQUE_TEXT_KEYS: Final[frozenset[str]] = frozenset({"fraction_sha256", "fraction_chars"})
#: The readable published field an opaque ``denominator_usd`` digest is verified against.
DENOMINATOR_COMPANION: Final = "starting_equity_usd"
#: The item kinds the provenance records (one per published item).
_KIND_PLAIN_TEXT: Final = "plain_text"
_KIND_ENCODED_FRACTION: Final = "encoded_fraction"
_KIND_ENCODED_DECIMAL_EXACT: Final = "encoded_decimal_exact"
_KIND_ENCODED_DECIMAL_ROUNDED: Final = "encoded_decimal_rounded"
_KIND_OPAQUE_DIGEST_VERIFIED: Final = "opaque_digest_verified"
ITEM_KINDS: Final[tuple[str, ...]] = (
    _KIND_PLAIN_TEXT,
    _KIND_ENCODED_FRACTION,
    _KIND_ENCODED_DECIMAL_EXACT,
    _KIND_ENCODED_DECIMAL_ROUNDED,
    _KIND_OPAQUE_DIGEST_VERIFIED,
)
#: The report and freeze fields that must agree for the pair to be one frozen run (C0b-8).
FREEZE_IDENTITY_KEYS: Final[tuple[str, ...]] = (
    "spec_path",
    "spec_status",
    "spec_file_sha256",
    "spec_canonical_json_sha256",
    "code_commit",
)
_SHA256_RE: Final = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_RE: Final = re.compile(r"^[0-9a-f]{40}$")


def _brief(value: object, limit: int = 60) -> str:
    """A value as a bounded excerpt for a refusal message (a full-span reading is huge)."""
    text = repr(value)
    if len(text) <= limit:
        return text
    return f"{text[:limit]}… ({len(text)} chars)"


class MerneRefusal(StrEnum):
    """The named refusals of the MERNE measurement (``specs/c0b_design.md`` §5)."""

    REPORT_MISSING = "REPORT_MISSING"
    REPORT_SCHEMA_UNSUPPORTED = "REPORT_SCHEMA_UNSUPPORTED"
    FREEZE_MISSING = "FREEZE_MISSING"
    FREEZE_SCHEMA_UNSUPPORTED = "FREEZE_SCHEMA_UNSUPPORTED"
    FREEZE_REPORT_MISMATCH = "FREEZE_REPORT_MISMATCH"
    XSMOM_ABSENT = "XSMOM_ABSENT"
    CALENDAR_UNVERIFIABLE = "CALENDAR_UNVERIFIABLE"
    DISCOVERY_REGION_NOT_REPRESENTED = "DISCOVERY_REGION_NOT_REPRESENTED"
    X1_ARM_MISMATCH = "X1_ARM_MISMATCH"
    NUMBER_SHAPE_UNSUPPORTED = "NUMBER_SHAPE_UNSUPPORTED"
    NUMBER_DIGEST_MISMATCH = "NUMBER_DIGEST_MISMATCH"
    NON_POSITIVE_DRAG = "NON_POSITIVE_DRAG"


class MerneError(ValueError):
    """A MERNE refusal, carrying the code that names the boundary it refused at."""

    def __init__(self, message: str, code: MerneRefusal) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def file_sha256(path: Path | str) -> str:
    """SHA-256 (hex) of a file's bytes."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _load_json(path: Path | str, *, code: MerneRefusal, label: str) -> Mapping[str, Any]:
    """Read a JSON mapping, refusing typed (naming the path) when it cannot be read."""
    target = Path(path)
    if not target.is_file():
        raise MerneError(
            f"{target}: the frozen PB5 {label} is missing; MERNE is measured from the frozen "
            "baselines and never invented (PD46; [G p.16])",
            code,
        )
    try:
        document: Any = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise MerneError(f"{target}: the {label} is unreadable ({exc})", code) from None
    if not isinstance(document, Mapping):
        raise MerneError(
            f"{target}: the {label} is {type(document).__name__}, not a JSON mapping", code
        )
    return document


@dataclass(frozen=True, slots=True)
class Pb5Report:
    """The frozen PB5 baseline report: its mapping and the digest of the committed bytes."""

    path: str
    sha256: str
    document: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Pb5Freeze:
    """The PB5 freeze manifest ([G p.16]): its mapping and the digest of the committed bytes."""

    path: str
    sha256: str
    document: Mapping[str, Any]


def read_report(path: Path | str = DEFAULT_REPORT_PATH) -> Pb5Report:
    """Read the PB5 baseline report.

    Raises:
        MerneError: ``REPORT_MISSING`` (absent/unreadable/not JSON) or
            ``REPORT_SCHEMA_UNSUPPORTED`` (not the writer's report shape).
    """
    document = _load_json(path, code=MerneRefusal.REPORT_MISSING, label="baseline report")
    header = document.get("header")
    if not isinstance(header, Mapping) or header.get("report") != REPORT_MARKER:
        raise MerneError(
            f"{path}: the document is not a {REPORT_MARKER} report (header report field "
            f"{header.get('report') if isinstance(header, Mapping) else type(header).__name__!r})",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    if not isinstance(document.get("baselines"), Mapping):
        raise MerneError(
            f"{path}: the report carries no baselines mapping",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    return Pb5Report(path=str(path), sha256=file_sha256(path), document=document)


def read_freeze(path: Path | str = DEFAULT_FREEZE_PATH) -> Pb5Freeze:
    """Read the PB5 freeze manifest.

    Raises:
        MerneError: ``FREEZE_MISSING`` (absent/unreadable/not JSON) or
            ``FREEZE_SCHEMA_UNSUPPORTED`` (no ``frozen_before_search``/``spec_*`` identity, or a
            ``code_commit`` that is not a full 40-hex commit — a ``-dirty`` or abbreviated freeze
            is refused, [G p.16]: the freeze pins the **committed** source).
    """
    document = _load_json(path, code=MerneRefusal.FREEZE_MISSING, label="baseline freeze manifest")
    if document.get("frozen_before_search") is not True:
        raise MerneError(
            f"{path}: the freeze manifest does not assert frozen_before_search=true; a report "
            "whose freeze is not before the search cannot preregister MERNE ([G p.16])",
            MerneRefusal.FREEZE_SCHEMA_UNSUPPORTED,
        )
    for key in FREEZE_IDENTITY_KEYS:
        if not isinstance(document.get(key), str) or not document.get(key):
            raise MerneError(
                f"{path}: the freeze manifest lacks {key!r}",
                MerneRefusal.FREEZE_SCHEMA_UNSUPPORTED,
            )
    commit = str(document.get("code_commit"))
    if _COMMIT_RE.fullmatch(commit) is None:
        raise MerneError(
            f"{path}: the freeze manifest's code_commit is {commit!r}, not a full 40-hex commit; "
            "a -dirty or abbreviated freeze is refused (the baselines' freeze must pin the "
            "committed source, [G p.16])",
            MerneRefusal.FREEZE_SCHEMA_UNSUPPORTED,
        )
    return Pb5Freeze(path=str(path), sha256=file_sha256(path), document=document)


# ---------------------------------------------------------------------------------- the series
@dataclass(frozen=True, slots=True)
class SeriesPrecision:
    """How one published series' items were carried: the drag's precision provenance (C0b-18).

    ``kinds`` holds one entry per item, in series order (``ITEM_KINDS``):
    ``plain_text`` (a plain exact string), ``encoded_fraction`` (an encoded item carrying its
    exact ``fraction``), ``encoded_decimal_exact`` (an encoded item whose
    ``decimal_is_exact: true`` decimal is the exact value, its ``fraction_sha256`` re-derived and
    matched) and ``encoded_decimal_rounded`` (an encoded item whose decimal is the writer's
    15-significant-digit rendering, ``decimal_is_exact: false`` — recorded as an approximation).

    ``per_day`` marks a daily series (one item per decision day, so a region selection slices the
    kinds); a scalar (the denominator) keeps its single item whatever region is measured.
    """

    series: str
    kinds: tuple[str, ...]
    per_day: bool = True

    @property
    def items(self) -> int:
        """The number of published items."""
        return len(self.kinds)

    def count(self, kind: str) -> int:
        """How many items were carried in ``kind``."""
        return sum(1 for entry in self.kinds if entry == kind)

    @property
    def exact_items(self) -> int:
        """Items whose published reading is exact (plain text, ``fraction``, exact or opaque)."""
        return (
            self.count(_KIND_PLAIN_TEXT)
            + self.count(_KIND_ENCODED_FRACTION)
            + self.count(_KIND_ENCODED_DECIMAL_EXACT)
            + self.count(_KIND_OPAQUE_DIGEST_VERIFIED)
        )

    @property
    def decimal_rounded_items(self) -> int:
        """Items whose published decimal is the writer's rounded (inexact) rendering."""
        return self.count(_KIND_ENCODED_DECIMAL_ROUNDED)

    def select(self, indices: Sequence[int]) -> SeriesPrecision:
        """The provenance of the locked discovery region's items (a scalar is unchanged).

        Raises:
            MerneError: an index outside this series' items — a series published at a different
                length than the day series is refused typed, never an untyped ``IndexError``
                (design §5).
        """
        if not self.per_day:
            return self
        if any(not 0 <= index < len(self.kinds) for index in indices):
            raise MerneError(
                f"{self.series}: the provenance carries {len(self.kinds)} items against a day "
                f"index reaching {max(indices) if indices else -1}; the series was published at a "
                "different length than the decision days and no statistic is computed over it",
                MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
            )
        return SeriesPrecision(
            series=self.series, kinds=tuple(self.kinds[index] for index in indices)
        )

    def as_mapping(self) -> Mapping[str, object]:
        """The JSON-safe provenance row (the artifact's precision record)."""
        return {
            "series": self.series,
            "items": self.items,
            "exact_items": self.exact_items,
            "decimal_rounded_items": self.decimal_rounded_items,
            "kinds": {kind: self.count(kind) for kind in ITEM_KINDS},
            "note": (
                "plain_text / encoded_fraction / encoded_decimal_exact are exact readings "
                "(every encoded_decimal_exact item's fraction_sha256 was re-derived with "
                "runs.numbers.fraction_sha256 and matched); encoded_decimal_rounded items are the "
                "writer's 15-significant-digit renderings (decimal_is_exact=false), used as "
                "published and recorded here as approximations"
            ),
        }


@dataclass(frozen=True, slots=True)
class XsmomDailySeries:
    """The frozen xsmom baseline's daily series with a **verified** per-day calendar."""

    days: tuple[date, ...]
    net_returns: tuple[Fraction, ...]
    no_cost_returns: tuple[Fraction, ...]
    funding_usd: tuple[Fraction, ...]
    trading_costs_usd: tuple[Fraction, ...]
    denominator_usd: Fraction
    calendar_source: str
    x1_matches_net: bool | None
    precisions: tuple[SeriesPrecision, ...]

    def precision(self, series: str) -> SeriesPrecision:
        """One series' precision provenance.

        Raises:
            KeyError: the series is not carried by this report.
        """
        for row in self.precisions:
            if row.series == series:
                return row
        raise KeyError(series)


def _parse_exact_text(raw: object, *, series: str, index: int | None) -> Fraction:
    """One exact number text as a Fraction, refusing floats, bools and unparseable entries.

    A reading beyond CPython's int-to-str digit guard (4300 digits by default) cannot be parsed
    into an ``int`` and is refused typed rather than crashing. The bound is documented, not
    worked around (no ``sys.set_int_max_str_digits`` call exists in this package): the published
    decimals of the frozen baseline's per-day returns are 15 significant digits and the exact
    terminating readings stay far below the guard, so the bound is unreachable for realistic
    magnitudes — the writer's own ``baselines.exact`` renders past it, and such a value could only
    be published in the digest form, which this reader takes without converting it to text.
    """
    where = series if index is None else f"{series}[{index}]"
    if isinstance(raw, (float, bool)):
        raise MerneError(
            f"the xsmom {where} carries a float or bool ({_brief(raw)}); the report's "
            "exact-number readings are required (a float would round the measurement)",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    if not isinstance(raw, str) or not raw.strip():
        raise MerneError(
            f"the xsmom {where} carries {_brief(raw)}, not an exact number",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    try:
        return Fraction(raw)
    except (ValueError, ZeroDivisionError):
        raise MerneError(
            f"the xsmom {where} carries {_brief(raw)}, not an exact number (a reading beyond "
            "CPython's int-to-str digit guard cannot be parsed and is refused, not approximated)",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        ) from None


def _exact_item(raw: object, *, series: str, index: int | None = None) -> tuple[Fraction, str]:
    """One published item (plain string or encoded mapping) as ``(value, kind)`` (C0b-18).

    Raises:
        MerneError: ``NUMBER_SHAPE_UNSUPPORTED`` (any other shape — an unknown key, a missing
            field, a bare digest without its decimal, an unparseable reading, a ``fraction`` and a
            ``fraction_sha256`` at once) or ``NUMBER_DIGEST_MISMATCH`` (an exact decimal whose
            re-derived ``fraction_sha256`` disagrees).
    """
    if isinstance(raw, str):
        return _parse_exact_text(raw, series=series, index=index), _KIND_PLAIN_TEXT
    if not isinstance(raw, Mapping):
        raise MerneError(
            f"the xsmom {series}[{index}] is {type(raw).__name__} ({_brief(raw)}): an item is "
            "either a plain exact string or the encoded number mapping "
            "{fraction | fraction_sha256(+fraction_chars), decimal, decimal_is_exact} "
            "(C0b-18) — an item is never silently skipped",
            MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
        )
    unknown = sorted(str(key) for key in raw if key not in ENCODED_ITEM_KEYS)
    if unknown:
        raise MerneError(
            f"the xsmom {series}[{index}] encoded item carries unknown keys {unknown}; the "
            f"documented keys are {sorted(ENCODED_ITEM_KEYS)} (C0b-18)",
            MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
        )
    decimal = raw.get("decimal")
    if not isinstance(decimal, str) or not decimal.strip():
        raise MerneError(
            f"the xsmom {series}[{index}] encoded item carries no decimal ({decimal!r}); a bare "
            "digest or an exact text without its decimal reading is refused, never guessed "
            "(C0b-18)",
            MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
        )
    value = _parse_exact_text(decimal, series=series, index=index)
    flag = raw.get("decimal_is_exact")
    if not isinstance(flag, bool):
        raise MerneError(
            f"the xsmom {series}[{index}] encoded item carries decimal_is_exact={flag!r}, not a "
            "bool (C0b-18)",
            MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
        )
    has_fraction = "fraction" in raw
    has_digest = "fraction_sha256" in raw
    if has_fraction and has_digest:
        raise MerneError(
            f"the xsmom {series}[{index}] encoded item carries both 'fraction' and "
            "'fraction_sha256'; the documented shapes carry exactly one (C0b-18)",
            MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
        )
    if "fraction_chars" in raw and not has_digest:
        raise MerneError(
            f"the xsmom {series}[{index}] encoded item carries 'fraction_chars' without "
            "'fraction_sha256'; the documented digest form carries both (C0b-18)",
            MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
        )
    if not has_fraction and not has_digest:
        raise MerneError(
            f"the xsmom {series}[{index}] encoded item carries neither 'fraction' nor "
            "'fraction_sha256': only the decimal reading is published and it is not the documented "
            "shape (a rounded decimal alone would silently become the exact value; C0b-18)",
            MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
        )
    if has_fraction:
        exact_text = raw.get("fraction")
        if not isinstance(exact_text, str) or not exact_text.strip():
            raise MerneError(
                f"the xsmom {series}[{index}] encoded item carries fraction={exact_text!r}, not "
                "the exact text (C0b-18)",
                MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
            )
        exact = _parse_exact_text(exact_text, series=series, index=index)
        if flag and exact != value:
            raise MerneError(
                f"the xsmom {series}[{index}] encoded item claims decimal_is_exact but its "
                f"fraction {exact_text!r} ({exact}) disagrees with its decimal {decimal!r} "
                f"({value}); an item whose own readings disagree is refused (C0b-18)",
                MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
            )
        return exact, _KIND_ENCODED_FRACTION
    digest = raw.get("fraction_sha256")
    if not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None:
        raise MerneError(
            f"the xsmom {series}[{index}] encoded item carries fraction_sha256={digest!r}, not a "
            "lowercase 64-hex digest (C0b-18)",
            MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
        )
    chars = raw.get("fraction_chars")
    if chars is not None and (not isinstance(chars, int) or isinstance(chars, bool) or chars < 1):
        raise MerneError(
            f"the xsmom {series}[{index}] encoded item carries fraction_chars={chars!r}, not a "
            "positive int (C0b-18)",
            MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
        )
    if flag:
        # the decimal IS the exact value at this precision: re-derive the published digest with
        # the writer's own function and refuse a mismatch (never accept an exactness claim blind)
        derived = fraction_sha256(value)
        if derived != digest:
            raise MerneError(
                f"the xsmom {series}[{index}] encoded item claims decimal_is_exact with "
                f"fraction_sha256 {digest}, but the digest of its own decimal re-derived with "
                f"runs.numbers.fraction_sha256 is {derived}; the exactness claim is refused, never "
                "trusted (C0b-18)",
                MerneRefusal.NUMBER_DIGEST_MISMATCH,
            )
        return value, _KIND_ENCODED_DECIMAL_EXACT
    return value, _KIND_ENCODED_DECIMAL_ROUNDED


def _resolve_denominator(record: Mapping[str, Any]) -> tuple[Fraction, str]:
    """The xsmom denominator's value and kind, accepting the writer's shapes for a scalar.

    The writer publishes a scalar through ``baselines.exact.exact_text`` →
    ``runs.numbers.exact_text``: a plain string, or above the character limit the **opaque** digest
    form ``{fraction_chars, fraction_sha256}`` with no readable value at all (unlike the encoded
    readable form of the per-day series). An opaque digest is accepted only when a readable
    published field of the same value verifies it — for the xsmom source its
    :data:`DENOMINATOR_COMPANION` ``starting_equity_usd`` *is* the denominator (both are the
    frozen starting equity), so the digest is re-derived from that field and matched; a digest no
    readable field verifies is refused, never guessed.

    Raises:
        MerneError: ``NUMBER_SHAPE_UNSUPPORTED`` (any other shape, or an opaque digest that no
            readable published field verifies) or the refusals of :func:`_exact_item`.
    """
    raw = record.get("denominator_usd")
    if isinstance(raw, Mapping) and "decimal" not in raw:
        unknown = sorted(str(key) for key in raw if key not in OPAQUE_TEXT_KEYS)
        if unknown or "fraction_sha256" not in raw:
            raise MerneError(
                f"the xsmom denominator_usd is {_brief(dict(raw))}: neither a published exact "
                f"reading nor the opaque digest form (keys {sorted(OPAQUE_TEXT_KEYS)}; unknown "
                f"keys {unknown}) (C0b-18)",
                MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
            )
        digest = raw.get("fraction_sha256")
        if not isinstance(digest, str) or _SHA256_RE.fullmatch(digest) is None:
            raise MerneError(
                f"the xsmom denominator_usd's opaque digest is {_brief(digest)}, not a lowercase "
                "64-hex digest (C0b-18)",
                MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
            )
        chars = raw.get("fraction_chars")
        if chars is not None and (
            not isinstance(chars, int) or isinstance(chars, bool) or chars < 1
        ):
            raise MerneError(
                f"the xsmom denominator_usd's opaque form carries fraction_chars={_brief(chars)}, "
                "not a positive int (C0b-18)",
                MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
            )
        try:
            companion, _kind = _exact_item(
                record.get(DENOMINATOR_COMPANION), series=DENOMINATOR_COMPANION
            )
        except MerneError as exc:
            raise MerneError(
                f"the xsmom denominator_usd is published as an opaque digest with no readable "
                f"value and its {DENOMINATOR_COMPANION} companion is unreadable ({exc}); a "
                "denominator that cannot be established from a readable published field is "
                "refused, never guessed (C0b-18)",
                MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
            ) from None
        derived = fraction_sha256(companion)
        if derived != digest or (chars is not None and exact_fraction_chars(companion) != chars):
            raise MerneError(
                f"the xsmom denominator_usd's opaque digest {digest} is not the digest of the "
                f"report's {DENOMINATOR_COMPANION} ({derived}); an opaque value no readable "
                "published field verifies is refused, never used (C0b-18)",
                MerneRefusal.NUMBER_SHAPE_UNSUPPORTED,
            )
        return companion, _KIND_OPAQUE_DIGEST_VERIFIED
    value, kind = _exact_item(raw, series="denominator_usd")
    return value, kind


def _exact_series(raw: object, *, series: str) -> tuple[tuple[Fraction, ...], SeriesPrecision]:
    """A published series as Fractions plus its precision provenance; no item may be skipped.

    Raises:
        MerneError: ``REPORT_SCHEMA_UNSUPPORTED`` (missing/empty series) or the per-item refusals
            of :func:`_exact_item`.
    """
    if not isinstance(raw, list) or not raw:
        raise MerneError(
            f"the xsmom baseline's {series!r} series is "
            f"{type(raw).__name__} ({_brief(raw)}), not a non-empty list of published items",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    values: list[Fraction] = []
    kinds: list[str] = []
    for index, item in enumerate(raw):
        value, kind = _exact_item(item, series=series, index=index)
        values.append(value)
        kinds.append(kind)
    return tuple(values), SeriesPrecision(series=series, kinds=tuple(kinds))


def _require_mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise MerneError(
            f"the report carries no {label} mapping (got {type(value).__name__})",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    return value


def _iso_date(text: object) -> date:
    return date.fromisoformat(str(text))


def _calendar_from_eligible_count(
    counts: Mapping[str, Any], length: int
) -> tuple[date, ...] | None:
    """The report's per-baseline ``eligible_count`` keys as the calendar, when they can carry it."""
    if not counts or len(counts) != length:
        return None
    try:
        days = tuple(sorted(_iso_date(day) for day in counts))
    except ValueError:
        return None
    if len(set(days)) != length or any(later <= earlier for earlier, later in pairwise(days)):
        return None
    return days


def _calendar_from_header(header: Mapping[str, Any], length: int) -> tuple[date, ...] | None:
    """The header's contiguous span as the calendar, when the span and count verify it."""
    sample = header.get("sample_dates")
    count = header.get("decision_days")
    if not isinstance(sample, str) or " .. " not in sample:
        return None
    first_text, _, last_text = sample.partition(" .. ")
    try:
        first, last = _iso_date(first_text), _iso_date(last_text)
    except ValueError:
        return None
    span = (last - first).days + 1
    if span != length or count != length:
        return None
    days = tuple(first + timedelta(days=offset) for offset in range(span))
    span_note = header.get("decision_span")
    if isinstance(span_note, Mapping):
        first_served = span_note.get("first_served_decision_day")
        last_served = span_note.get("last_served_decision_day")
        if first_served is not None and _iso_date(first_served) != first:
            return None
        if last_served is not None and _iso_date(last_served) != last:
            return None
    return days


def xsmom_daily_series(report: Pb5Report) -> XsmomDailySeries:
    """The frozen xsmom baseline's series and its verified per-day calendar (C0b-7).

    The published item shapes are validated per item (C0b-18): a plain exact string or the encoded
    mapping, each recorded in the series' :class:`SeriesPrecision`; no item is ever skipped.

    Raises:
        MerneError: ``XSMOM_ABSENT`` (the report carries no xsmom record),
            ``REPORT_SCHEMA_UNSUPPORTED`` (malformed fields, a missing/empty series, unequal series
            lengths), ``NUMBER_SHAPE_UNSUPPORTED``/``NUMBER_DIGEST_MISMATCH`` (an item that is
            neither documented shape, or an exactness claim whose digest disagrees; C0b-18),
            ``CALENDAR_UNVERIFIABLE`` (no date-bearing field verifies the per-day calendar — the
            drag is never silently computed over the full sample) or ``X1_ARM_MISMATCH`` (the
            published 1x scenario disagrees with the net arm the drag reads).
    """
    baselines = _require_mapping(report.document.get("baselines"), "baselines")
    record = baselines.get(XSMOM_NAME)
    if not isinstance(record, Mapping):
        raise MerneError(
            f"{report.path}: the report carries no {XSMOM_NAME!r} baseline; MERNE is anchored to "
            "the frozen cross-sectional momentum baseline (PD46)",
            MerneRefusal.XSMOM_ABSENT,
        )
    net, net_precision = _exact_series(
        record.get("daily_net_account_returns"), series="daily_net_account_returns"
    )
    no_cost, no_cost_precision = _exact_series(
        record.get("no_cost_daily_net_returns"), series="no_cost_daily_net_returns"
    )
    funding, funding_precision = _exact_series(record.get("funding"), series="funding")
    costs, costs_precision = _exact_series(record.get("trading_costs"), series="trading_costs")
    lengths = {len(net), len(no_cost), len(funding), len(costs)}
    if len(lengths) != 1:
        raise MerneError(
            f"{report.path}: the xsmom series lengths disagree ({sorted(lengths)}); a drag is "
            "never computed across misaligned arms",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    denominator, denominator_kind = _resolve_denominator(record)
    denominator_precision = SeriesPrecision(
        series="denominator_usd", kinds=(denominator_kind,), per_day=False
    )
    if denominator <= 0:
        raise MerneError(
            f"{report.path}: the xsmom denominator_usd is not positive ({denominator})",
            MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
        )
    header = _require_mapping(report.document.get("header"), "header")
    counts = record.get("eligible_count")
    from_counts = (
        _calendar_from_eligible_count(counts, len(net)) if isinstance(counts, Mapping) else None
    )
    from_header = _calendar_from_header(header, len(net))
    if from_counts is not None and from_header is not None and from_counts != from_header:
        raise MerneError(
            f"{report.path}: the xsmom eligible_count calendar and the header span disagree "
            f"({from_counts[0]}..{from_counts[-1]} vs {from_header[0]}..{from_header[-1]}); a "
            "report whose own day index contradicts itself is not the frozen report (C0b-7)",
            MerneRefusal.CALENDAR_UNVERIFIABLE,
        )
    days = from_counts or from_header
    if days is None:
        raise MerneError(
            f"{report.path}: the report carries no verifiable per-day calendar for xsmom "
            f"({len(net)} series entries): neither eligible_count nor the header span "
            "(sample_dates + decision_days) matches the series; a drag that cannot be restricted "
            "to the locked discovery region is refused, never computed over the full sample "
            "(PD46; C0b-7)",
            MerneRefusal.CALENDAR_UNVERIFIABLE,
        )
    source = "eligible_count_keys" if from_counts is not None else "header_contiguous_span"
    scenarios = record.get("cost_scenarios")
    x1_matches: bool | None = None
    precisions = [
        net_precision,
        no_cost_precision,
        funding_precision,
        costs_precision,
        denominator_precision,
    ]
    if "cost_scenarios" in record:
        scenarios = record.get("cost_scenarios")
        if not isinstance(scenarios, Mapping):
            raise MerneError(
                f"{report.path}: the xsmom cost_scenarios is "
                f"{type(scenarios).__name__} ({_brief(scenarios)}), not a mapping of scenarios; a "
                "present field is never silently ignored (C0b-18)",
                MerneRefusal.REPORT_SCHEMA_UNSUPPORTED,
            )
        if scenarios.get("x1") is not None:
            x1, x1_precision = _exact_series(scenarios["x1"], series="cost_scenarios.x1")
            if len(x1) != len(net):
                raise MerneError(
                    f"{report.path}: the published 'x1' cost scenario carries {len(x1)} items "
                    f"against daily_net_account_returns' {len(net)}; a length mismatch IS a "
                    "disagreement — the drag is measured at 1x costs (PD46) and the report's own "
                    "1x arm must be the net arm it reads, item for item",
                    MerneRefusal.X1_ARM_MISMATCH,
                )
            precisions.append(x1_precision)
            x1_matches = x1 == net
            if not x1_matches:
                rounded = x1_precision.decimal_rounded_items + net_precision.decimal_rounded_items
                note = (
                    f" ({rounded} of the compared items are 15-significant-digit renderings; the "
                    "writer must publish the same value in the same shape in both fields)"
                    if rounded
                    else ""
                )
                raise MerneError(
                    f"{report.path}: the published 'x1' cost scenario disagrees with "
                    "daily_net_account_returns; the drag is measured at 1x costs (PD46) and the "
                    f"report's own 1x arm must be the net arm it reads{note}",
                    MerneRefusal.X1_ARM_MISMATCH,
                )
    return XsmomDailySeries(
        days=days,
        net_returns=net,
        no_cost_returns=no_cost,
        funding_usd=funding,
        trading_costs_usd=costs,
        denominator_usd=denominator,
        calendar_source=source,
        x1_matches_net=x1_matches,
        precisions=tuple(precisions),
    )


# -------------------------------------------------------------------------------- the drag
@dataclass(frozen=True, slots=True)
class DiscoveryCostDrag:
    """The measured daily cost drag over the locked discovery region (exact)."""

    days_covered: int
    region_days: int
    first_day: date
    last_day: date
    drag_daily: Fraction
    funding_daily: Fraction
    trading_cost_daily: Fraction
    precisions: tuple[SeriesPrecision, ...]
    drag_inputs_exact: bool

    @property
    def decimal_rounded_items(self) -> int:
        """How many drag-input items were published as rounded decimals (C0b-18)."""
        return sum(
            row.decimal_rounded_items for row in self.precisions if row.series in DRAG_INPUT_SERIES
        )

    def precision_summary(self) -> Mapping[str, int]:
        """The drag-wide precision counts over the series the drag reads (C0b-18)."""
        rows = [row for row in self.precisions if row.series in DRAG_INPUT_SERIES]
        exact = sum(row.exact_items for row in rows)
        rounded = sum(row.decimal_rounded_items for row in rows)
        return {"exact_items": exact, "decimal_rounded_items": rounded, "items": exact + rounded}

    def as_mapping(self) -> Mapping[str, object]:
        """The JSON-safe evidence row (fraction strings, the decimal renderings and precision)."""
        rounded = self.decimal_rounded_items
        return {
            "days_covered": self.days_covered,
            "region_days": self.region_days,
            "first_day": self.first_day.isoformat(),
            "last_day": self.last_day.isoformat(),
            "drag_daily": fraction_text(self.drag_daily),
            "drag_daily_decimal": decimal_text(self.drag_daily),
            "funding_daily": fraction_text(self.funding_daily),
            "trading_cost_daily": fraction_text(self.trading_cost_daily),
            "definition": (
                "mean over the discovery-region days of (no_cost_daily_net_return - "
                "daily_net_account_return) of the frozen xsmom baseline at its 1x scenario "
                "(PD46; C0b-5); funding_daily/trading_cost_daily are the charged-burden "
                "decomposition mean((funding + trading_costs)/denominator) beside it"
            ),
            "precision": {
                "drag_inputs_exact": self.drag_inputs_exact,
                "decimal_rounded_items": rounded,
                "series": [row.as_mapping() for row in self.precisions],
                "note": (
                    "the drag's arithmetic is exact over the published readings; "
                    + (
                        "every contributing item was published exactly"
                        if rounded == 0
                        else f"{rounded} contributing item(s) were published in the encoded number "
                        "form with decimal_is_exact=false (the writer's 15-significant-digit "
                        "rendering) and the drag carries that declared precision"
                    )
                    + " (C0b-18)"
                ),
            },
        }


def discovery_region_drag(
    series: XsmomDailySeries, *, discovery_first_day: date, discovery_last_day: date
) -> DiscoveryCostDrag:
    """The daily cost drag restricted to the locked discovery window (C0b-5, C0b-9).

    The window is a required argument: there is no mode that averages the whole series.

    Raises:
        MerneError: ``DISCOVERY_REGION_NOT_REPRESENTED`` when no series day falls inside the
            window (the region cannot be measured — never a full-sample substitute).
    """
    if discovery_first_day > discovery_last_day:
        raise MerneError(
            f"the discovery window {discovery_first_day}..{discovery_last_day} is empty",
            MerneRefusal.DISCOVERY_REGION_NOT_REPRESENTED,
        )
    selected = [
        index
        for index, day in enumerate(series.days)
        if discovery_first_day <= day <= discovery_last_day
    ]
    if not selected:
        raise MerneError(
            f"the discovery region {discovery_first_day.isoformat()}.."
            f"{discovery_last_day.isoformat()} is not represented in the xsmom series "
            f"({series.days[0].isoformat()}..{series.days[-1].isoformat()}, "
            f"{len(series.days)} days); the drag is never computed over the full sample (PD46)",
            MerneRefusal.DISCOVERY_REGION_NOT_REPRESENTED,
        )
    count = len(selected)
    drag = (
        sum(
            (series.no_cost_returns[index] - series.net_returns[index] for index in selected),
            Fraction(0),
        )
        / count
    )
    funding = (
        sum((series.funding_usd[index] / series.denominator_usd for index in selected), Fraction(0))
        / count
    )
    costs = (
        sum(
            (series.trading_costs_usd[index] / series.denominator_usd for index in selected),
            Fraction(0),
        )
        / count
    )
    covered = [series.days[index] for index in selected]
    precisions = tuple(row.select(selected) for row in series.precisions)
    return DiscoveryCostDrag(
        days_covered=count,
        region_days=(discovery_last_day - discovery_first_day).days + 1,
        first_day=covered[0],
        last_day=covered[-1],
        drag_daily=drag,
        funding_daily=funding,
        trading_cost_daily=costs,
        precisions=precisions,
        drag_inputs_exact=all(
            row.decimal_rounded_items == 0 for row in precisions if row.series in DRAG_INPUT_SERIES
        ),
    )


@dataclass(frozen=True, slots=True)
class MerneMeasurement:
    """The measured MERNE: the discovery-region drag and 2 x it, with its input identities."""

    drag: DiscoveryCostDrag
    merne_value: Fraction
    discovery_first_day: date
    discovery_last_day: date
    report_path: str
    report_sha256: str
    freeze_path: str
    freeze_sha256: str
    calendar_source: str

    def fills(self) -> Mapping[str, str]:
        """The two MERNE leaf values (C0b-6: exact reduced fraction strings)."""
        return {
            "merne.measured_daily_cost_drag": fraction_text(self.drag.drag_daily),
            "merne.merne_value": fraction_text(self.merne_value),
        }

    def as_mapping(self) -> Mapping[str, object]:
        """The measurement as the artifact body (deterministic)."""
        return {
            "schema": "c0b_merne_v1",
            "rule": (
                "PD46: MERNE = 2 x the measured daily cost drag of the frozen 0B cross-sectional "
                "momentum baseline on the locked discovery region at 1x costs"
            ),
            "discovery_region": {
                "first_day": self.discovery_first_day.isoformat(),
                "last_day": self.discovery_last_day.isoformat(),
            },
            "drag": self.drag.as_mapping(),
            "merne_value": fraction_text(self.merne_value),
            "merne_value_decimal": decimal_text(self.merne_value),
            "exactness": (
                "the spec leaves carry exact reduced fraction strings (C0b-6); the *_decimal "
                f"fields are {DISPLAY_DECIMAL_DIGITS}-significant-digit renderings for display only"
            ),
            "inputs": {
                "report_path": self.report_path,
                "report_sha256": self.report_sha256,
                "freeze_path": self.freeze_path,
                "freeze_sha256": self.freeze_sha256,
                "calendar_source": self.calendar_source,
            },
        }


def compute_merne(
    *,
    report_path: Path | str = DEFAULT_REPORT_PATH,
    freeze_path: Path | str = DEFAULT_FREEZE_PATH,
    discovery_first_day: date,
    discovery_last_day: date,
) -> MerneMeasurement:
    """Measure MERNE from the frozen PB5 report + freeze, on the locked discovery region.

    Raises:
        MerneError: any refusal of ``specs/c0b_design.md`` §5 — the report/freeze absent (named),
            the report and freeze from different runs, xsmom absent, the calendar unverifiable,
            the discovery region not represented, the 1x arm disagreeing with the net arm, or a
            drag that is not positive (a zero drag makes MERNE meaningless — refuse, never
            invent).
    """
    report = read_report(report_path)
    freeze = read_freeze(freeze_path)
    header = _require_mapping(report.document.get("header"), "header")
    mismatched = sorted(
        key for key in FREEZE_IDENTITY_KEYS if str(header.get(key)) != str(freeze.document.get(key))
    )
    if mismatched:
        raise MerneError(
            f"{report.path} and {freeze.path} disagree on {mismatched}: the report is not the "
            "report of that freeze; MERNE reads one frozen run (C0b-8: the pair's spec identity "
            "and code commit must agree, so a forged or mixed pair can never be measured)",
            MerneRefusal.FREEZE_REPORT_MISMATCH,
        )
    series = xsmom_daily_series(report)
    drag = discovery_region_drag(
        series, discovery_first_day=discovery_first_day, discovery_last_day=discovery_last_day
    )
    if drag.drag_daily <= 0:
        raise MerneError(
            f"the measured daily cost drag over {drag.first_day.isoformat()}.."
            f"{drag.last_day.isoformat()} is {fraction_text(drag.drag_daily)} (not positive): a "
            "zero or negative drag makes MERNE meaningless and is refused, never invented (PD46)",
            MerneRefusal.NON_POSITIVE_DRAG,
        )
    return MerneMeasurement(
        drag=drag,
        merne_value=2 * drag.drag_daily,
        discovery_first_day=discovery_first_day,
        discovery_last_day=discovery_last_day,
        report_path=report.path,
        report_sha256=report.sha256,
        freeze_path=freeze.path,
        freeze_sha256=freeze.sha256,
        calendar_source=series.calendar_source,
    )


def fraction_text(value: Fraction) -> str:
    """A reduced exact fraction as its canonical string (``n/d``, or ``n`` when integral)."""
    return str(Fraction(value))


def decimal_text(value: Fraction, *, digits: int = DISPLAY_DECIMAL_DIGITS) -> str:
    """A labelled decimal rendering of an exact fraction (display only; never a spec value).

    Rounds half-even at ``digits`` significant digits inside a local decimal context, so the
    module's rendering never depends on (or mutates) the interpreter's global decimal state.
    """
    with localcontext() as context:
        context.prec = digits
        rendered = Decimal(value.numerator) / Decimal(value.denominator)
    return str(rendered)
