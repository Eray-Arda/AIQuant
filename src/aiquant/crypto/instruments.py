"""PB2 instrument master: identity, archive-family classification, PD7 and metadata validity.

Guide basis: [G p.7] (the ``instrument`` table contract: venue symbol, base/quote, contract
multiplier, linear/inverse, tick/lot sizes, status and effective interval, evidence pointer),
[G p.14] ("Identify each contract by venue, contract type, base, quote, settlement currency and
multiplier... Keep effective-dated mappings and conversion evidence. Never concatenate similarly
named histories without proving continuity and adjusting quantities correctly... The first archived
bar is evidence of observed history, not necessarily the exact listing time. Last-bar time is not
necessarily an announced delisting. Preserve these distinctions in metadata confidence flags").
Authority for the rules: the frozen plan ``docs/plan_phase0b.md`` PB2 and PD5/PD7/PD8/PD25, the
frozen decisions D87 (symbol families) and D88, and the DRAFT ``specs/crypto_spec.yaml`` (every
parameter is read from the spec by the caller, never hard-coded here).

Three facts this module refuses to guess:

* ``*SETTLED*`` and dated-delivery directories are **separate instruments** with their own reason
  codes (PD25); they are never concatenated with a plain symbol of the same name ([G p.14]).
* A missing metadata field excludes the instrument with a named field and a reason code; it is
  never defaulted ([G p.14]).
* A leading ``1000``/``1000000`` in the base asset is denomination scaling (the contract
  multiplier), never a leveraged token (PD7 ``thousand_x_prefix_rule``).

The two PD7 lists are finalised by PB2 from measured archive evidence and live in
``specs/crypto_spec.yaml`` (see ``specs/pb2_design.md`` section 6); entries of the leveraged-token
pattern list that start with :data:`LEVERAGED_TOKEN_EXEMPTION_PREFIX` are explicit carve-outs for
symbols that match a pattern but are genuine assets (evidence recorded in the spec note).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from fnmatch import fnmatchcase
from fractions import Fraction
from typing import Any, Final

__all__ = [
    "ARCHIVE_SETTLED_ARTIFACT",
    "DATED_DELIVERY_RE",
    "DEFAULT_QUOTE_ASSETS",
    "LEVERAGED_TOKEN_EXEMPTION_PREFIX",
    "NOT_PERPETUAL_DATED_DELIVERY",
    "PERPETUAL_CONTRACT_TYPE",
    "VENUE",
    "ArchiveFamily",
    "FamilyClassification",
    "InstrumentError",
    "InstrumentRecord",
    "MetadataConfidence",
    "MetadataVerdict",
    "Pd7Classification",
    "SymbolMetadata",
    "build_instrument",
    "classify_archive_family",
    "classify_pd7",
    "instrument_id",
    "metadata_from_exchange_info_row",
    "metadata_verdict",
    "scale_prefix",
    "split_base_quote",
    "symbol_from_instrument_id",
    "underlying_base_asset",
]

#: One venue, one contract convention [G p.13].
VENUE: Final = "binance_usdm"
PERPETUAL_CONTRACT_TYPE: Final = "PERPETUAL"
#: PD25 reason codes (frozen in the spec ``eligibility.not_perpetual_dated_delivery_reason`` /
#: ``eligibility.archive_settled_artifact_reason``).
NOT_PERPETUAL_DATED_DELIVERY: Final = "not_perpetual_dated_delivery"
ARCHIVE_SETTLED_ARTIFACT: Final = "archive_settled_artifact"
#: PD25 / D87: ``BASEQUOTE_YYMMDD`` (the fixture's own regex, file 06).
DATED_DELIVERY_RE: Final = re.compile(r"^[A-Z0-9]+(USDT|USDC|BUSD)_\d{6}$")
#: Quote assets of the measured UM archive (PD28 names USDT/USDC; BUSD is measured too and is in
#: the frozen stablecoin list). Used only to split a symbol when no metadata record exists.
DEFAULT_QUOTE_ASSETS: Final = ("USDT", "USDC", "BUSD")
#: PD7: the frozen marker that turns a pattern into an explicit, evidenced carve-out.
LEVERAGED_TOKEN_EXEMPTION_PREFIX: Final = "!"  # noqa: S105  (a list marker, not a secret)
_SCALE_RE: Final = re.compile(r"^(1(?:000)+)(?=\D|$)")
_SETTLED_SUFFIXES: Final = ("SETTLEDSETTLED", "SETTLED")
_CONTRACT_TYPES: Final = frozenset(
    {"PERPETUAL", "CURRENT_QUARTER", "NEXT_QUARTER", "PERPETUAL_DELIVERING"}
)
_MISSING_METADATA_FIELDS: Final = (
    "base_asset",
    "quote_asset",
    "settlement_currency",
    "contract_type",
    "multiplier",
    "tick_size",
    "lot_step",
)
#: The failure vocabulary code of the metadata stage (spec ``eligibility.exclusion_reason_codes``).
INVALID_METADATA_CODE: Final = "invalid_or_missing_metadata"
#: E-PB2-1: a quote asset outside the frozen stablecoin list. The ten-code vocabulary has no
#: dedicated code, so the field is named inside ``missing_fields`` and the metadata code is used.
QUOTE_NOT_STABLECOIN_MARGINED: Final = "quote_asset_not_stablecoin_margined"


class InstrumentError(ValueError):
    """A malformed instrument input: nothing is guessed, defaulted or silently repaired."""


class ArchiveFamily(StrEnum):
    """The three PD25 families of an archive directory symbol."""

    PERPETUAL = "perpetual"
    DATED_DELIVERY = "dated_delivery"
    SETTLED_ARTIFACT = "settled_artifact"


@dataclass(frozen=True)
class FamilyClassification:
    """PD25 classification of one archive directory symbol, with its evidence."""

    symbol: str
    family: ArchiveFamily
    reason_code: str | None
    evidence: str

    def __post_init__(self) -> None:
        expected = {
            ArchiveFamily.PERPETUAL: None,
            ArchiveFamily.DATED_DELIVERY: NOT_PERPETUAL_DATED_DELIVERY,
            ArchiveFamily.SETTLED_ARTIFACT: ARCHIVE_SETTLED_ARTIFACT,
        }[self.family]
        if self.reason_code != expected:
            raise InstrumentError(
                f"{self.symbol}: family {self.family} carries reason {self.reason_code!r}, "
                f"expected {expected!r}"
            )


@dataclass(frozen=True)
class Pd7Classification:
    """PD7 classification of one symbol's base asset (evidence per instrument)."""

    base_asset: str
    thousand_x_prefix: bool
    multiplier: int
    stablecoin_underlying: bool
    leveraged_token: bool
    classification: str
    evidence: str


def _require_symbol(symbol: str) -> str:
    if not isinstance(symbol, str) or not symbol.strip():
        raise InstrumentError("a symbol must be a non-empty string")
    if symbol != symbol.strip():
        raise InstrumentError(f"symbol {symbol!r} carries surrounding whitespace")
    return symbol


def instrument_id(symbol: str) -> str:
    """``binance_usdm:<SYMBOL>`` (PD5 ``instrument_id_scheme``); the code-point sort key."""
    return f"{VENUE}:{_require_symbol(symbol)}"


def symbol_from_instrument_id(value: str) -> str:
    """The verbatim venue symbol of an ``instrument_id`` (raises on a foreign prefix)."""
    prefix = f"{VENUE}:"
    if not isinstance(value, str) or not value.startswith(prefix) or len(value) == len(prefix):
        raise InstrumentError(f"not a {VENUE} instrument id: {value!r}")
    return _require_symbol(value[len(prefix) :])


def classify_archive_family(symbol: str) -> FamilyClassification:
    """PD25/D87 family of an archive directory symbol.

    A ``*SETTLED*`` suffix wins (the doubled ``*SETTLEDSETTLED*`` artifact included); then the
    dated-delivery pattern ``BASEQUOTE_YYMMDD``; everything else is the perpetual family
    (PD25's definition by exclusion). An empty symbol raises: an unclassified symbol never
    reaches the eligibility stage (it fails closed).
    """
    name = _require_symbol(symbol)
    for suffix in _SETTLED_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            return FamilyClassification(
                symbol=name,
                family=ArchiveFamily.SETTLED_ARTIFACT,
                reason_code=ARCHIVE_SETTLED_ARTIFACT,
                evidence=f"the symbol ends in {suffix}",
            )
    if DATED_DELIVERY_RE.match(name):
        return FamilyClassification(
            symbol=name,
            family=ArchiveFamily.DATED_DELIVERY,
            reason_code=NOT_PERPETUAL_DATED_DELIVERY,
            evidence=f"matches BASEQUOTE_YYMMDD: {name}",
        )
    return FamilyClassification(
        symbol=name,
        family=ArchiveFamily.PERPETUAL,
        reason_code=None,
        evidence="plain symbol: neither a dated-delivery pattern nor a *SETTLED* artifact",
    )


def split_base_quote(
    symbol: str, quote_assets: Sequence[str] = DEFAULT_QUOTE_ASSETS
) -> tuple[str, str | None]:
    """``(base, quote)`` derived from the symbol alone (metadata rows win when they exist).

    The family decoration (``_YYMMDD``, ``SETTLED[SETTLED]``) and the longest matching quote
    suffix are stripped; a symbol with no resolvable quote keeps its whole name as the base.
    """
    name = _require_symbol(symbol)
    for suffix in _SETTLED_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            name = name[: -len(suffix)]
            break
    name = re.sub(r"_\d{6}$", "", name)
    for quote in sorted(quote_assets, key=len, reverse=True):
        if name.endswith(quote) and len(name) > len(quote):
            return name[: -len(quote)], quote
    return name, None


def scale_prefix(base_asset: str) -> tuple[str, int]:
    """The ``1000X`` denomination prefix and multiplier of a base asset (PD7).

    ``1000SHIB`` -> ``("1000", 1000)``; ``1000000BOB`` -> ``("1000000", 1000000)``; ``1INCH``,
    ``10SET`` and ``FLOKI`` -> ``("", 1)``. The prefix is a leading ``1`` followed by a MULTIPLE OF
    THREE zeroes (the venue's denomination scales: the measured archive carries ``1000``- and
    ``1000000``-prefixed bases only, 13 + 2 directories on 2026-10-10) and then a non-digit, so a
    genuine asset whose name merely starts with digits (``10SET``, ``1INCH``) is untouched.
    """
    if not isinstance(base_asset, str) or not base_asset:
        raise InstrumentError("a base asset must be a non-empty string")
    match = _SCALE_RE.match(base_asset)
    if match is None:
        return "", 1
    prefix = match.group(1)
    return prefix, int(prefix)


def underlying_base_asset(base_asset: str) -> str:
    """The base asset with its ``1000X`` denomination prefix removed."""
    prefix, _ = scale_prefix(base_asset)
    return base_asset[len(prefix) :]


def classify_pd7(
    base_asset: str,
    symbol: str,
    *,
    stablecoin_list: Sequence[str],
    leveraged_pattern_list: Sequence[str],
) -> Pd7Classification:
    """PD7 classification of one instrument (stablecoin underlying / leveraged token).

    ``stablecoin_list`` is the frozen base-asset list (whole-token match). A leveraged token is a
    symbol matching a frozen pattern (``fnmatch`` case-sensitive, e.g. ``*UPUSDT``) that is not
    exempted by a ``!``-prefixed entry and does not carry a ``1000X`` scaling prefix: the frozen
    ``thousand_x_prefix_rule`` says a leading ``1000`` is denomination scaling, never a leveraged
    token.
    """
    name = _require_symbol(symbol)
    if not isinstance(base_asset, str) or not base_asset:
        raise InstrumentError(f"{name}: a base asset must be a non-empty string")
    stablecoins = tuple(stablecoin_list)
    patterns = tuple(leveraged_pattern_list)
    if not stablecoins:
        raise InstrumentError("the frozen stablecoin list must not be empty")
    if not patterns:
        raise InstrumentError("the frozen leveraged-token pattern list must not be empty")
    if any(not isinstance(p, str) or not p.strip() for p in stablecoins + patterns):
        raise InstrumentError("every PD7 list entry must be a non-empty string")

    exempt = {
        p[1:] for p in patterns if p.startswith(LEVERAGED_TOKEN_EXEMPTION_PREFIX) and len(p) > 1
    }
    matches = [
        p
        for p in patterns
        if not p.startswith(LEVERAGED_TOKEN_EXEMPTION_PREFIX) and fnmatchcase(name, p)
    ]
    _prefix, multiplier = scale_prefix(base_asset)
    scaled = multiplier > 1
    leveraged = bool(matches) and not scaled and name not in exempt
    stablecoin = base_asset in stablecoins
    if stablecoin:
        classification = "stablecoin_underlying"
    elif leveraged:
        classification = "leveraged_token"
    elif scaled:
        classification = "denomination_scaling"
    else:
        classification = "ordinary_perpetual"
    evidence = (
        f"base asset {base_asset}: leading-1000 rule -> denomination scaling with multiplier "
        f"{multiplier}; stablecoin-underlying match -> {str(stablecoin).lower()}; frozen "
        f"leveraged-token pattern match -> {str(leveraged).lower()} "
        f"({', '.join(matches) if matches else 'no pattern matched'}"
        f"{'; exempted' if matches and name in exempt else ''})"
    )
    return Pd7Classification(
        base_asset=base_asset,
        thousand_x_prefix=scaled,
        multiplier=multiplier,
        stablecoin_underlying=stablecoin,
        leveraged_token=leveraged,
        classification=classification,
        evidence=evidence,
    )


@dataclass(frozen=True)
class MetadataConfidence:
    """[G p.14] metadata confidence flags (never values)."""

    first_archived_bar_is_observed_history_not_listing_time: bool = True
    last_archived_bar_is_not_an_announced_delisting: bool = True
    #: PD8: the current ``exchangeInfo`` specifications are applied to all history.
    current_spec_applied_to_history: bool = True

    def __post_init__(self) -> None:
        for value in (
            self.first_archived_bar_is_observed_history_not_listing_time,
            self.last_archived_bar_is_not_an_announced_delisting,
            self.current_spec_applied_to_history,
        ):
            if value is not True:
                raise InstrumentError(
                    "the metadata-confidence flags are [G p.14]/PD8 statements: each must be True"
                )


@dataclass(frozen=True)
class SymbolMetadata:
    """Identity and contract specifications of one symbol (from ``exchangeInfo`` or a fixture).

    Every field is optional: an absent field is a named ``missing_fields`` entry at the metadata
    stage ([G p.14]), never a default.
    """

    symbol: str
    base_asset: str | None
    quote_asset: str | None
    settlement_currency: str | None
    contract_type: str | None
    tick_size: Fraction | None
    lot_step: Fraction | None
    onboard_date_utc: datetime | None
    status: str | None
    margin_type: str | None = None
    min_notional: Fraction | None = None
    multiplier: int | None = None
    evidence_pointer: str = ""

    def __post_init__(self) -> None:
        _require_symbol(self.symbol)
        if self.contract_type is not None and self.contract_type not in _CONTRACT_TYPES:
            raise InstrumentError(f"{self.symbol}: unknown contract type {self.contract_type!r}")
        for label, value in (("tick_size", self.tick_size), ("lot_step", self.lot_step)):
            if value is not None and (not isinstance(value, Fraction) or value <= 0):
                raise InstrumentError(f"{self.symbol}: {label} must be a positive Fraction")
        if self.min_notional is not None and (
            not isinstance(self.min_notional, Fraction) or self.min_notional < 0
        ):
            raise InstrumentError(f"{self.symbol}: min_notional must be a non-negative Fraction")
        if self.multiplier is not None and (
            isinstance(self.multiplier, bool) or self.multiplier < 1
        ):
            raise InstrumentError(f"{self.symbol}: multiplier must be an integer >= 1")
        if self.onboard_date_utc is not None and self.onboard_date_utc.tzinfo is None:
            raise InstrumentError(f"{self.symbol}: onboard date must be timezone-aware")


@dataclass(frozen=True)
class MetadataVerdict:
    """The metadata stage's outcome: validity plus every missing-field name."""

    valid: bool
    missing_fields: tuple[str, ...]
    onboard_before_decision: bool


def metadata_verdict(
    metadata: SymbolMetadata,
    decision_utc: datetime,
    *,
    in_scope_quote_assets: Sequence[str] | None = None,
) -> MetadataVerdict:
    """The frozen "valid instrument metadata" condition ([G p.14], plan PB2).

    A field that is absent or empty is named in ``missing_fields``; ``contract_type`` must be
    ``PERPETUAL`` (otherwise ``contract_type_perpetual`` is named); ``onboard_date`` must be
    strictly before the decision instant (reported through ``onboard_before_decision``, not as a
    missing field: an onboard date that exists but is late is not a missing field). When
    ``in_scope_quote_assets`` is given, a quote asset outside it (or an unparseable quote) is named
    as :data:`QUOTE_NOT_STABLECOIN_MARGINED` (E-PB2-1: the family is *linear stablecoin-margined*).
    The multiplier is derived from the base asset (the 1000X rule) and is never a missing field; an
    unknown base asset is named once.
    """
    if decision_utc.tzinfo is None:
        raise InstrumentError("the decision instant must be timezone-aware")
    missing: list[str] = []
    values: Mapping[str, str | None] = {
        "base_asset": metadata.base_asset,
        "quote_asset": metadata.quote_asset,
        "settlement_currency": metadata.settlement_currency,
        "contract_type": metadata.contract_type,
    }
    for field in _MISSING_METADATA_FIELDS:
        if field in values:
            value = values[field]
            if value is None or not str(value).strip():
                missing.append(field)
    if metadata.contract_type != PERPETUAL_CONTRACT_TYPE:
        missing.append("contract_type_perpetual")
    if metadata.tick_size is None:
        missing.append("tick_size")
    if metadata.lot_step is None:
        missing.append("lot_step")
    if in_scope_quote_assets is not None and (
        metadata.quote_asset is None or metadata.quote_asset not in tuple(in_scope_quote_assets)
    ):
        missing.append(QUOTE_NOT_STABLECOIN_MARGINED)
    onboard_before = (
        metadata.onboard_date_utc is not None and metadata.onboard_date_utc < decision_utc
    )
    # deduplicate while keeping the frozen field order
    seen: list[str] = []
    for field in missing:
        if field not in seen:
            seen.append(field)
    return MetadataVerdict(
        valid=not seen and onboard_before,
        missing_fields=tuple(seen),
        onboard_before_decision=onboard_before,
    )


@dataclass(frozen=True)
class InstrumentRecord:
    """One [G p.7] ``instrument`` row of the crypto universe (PB2)."""

    instrument_id: str
    symbol: str
    venue: str
    base_asset: str | None
    quote_asset: str | None
    settlement_currency: str | None
    contract_type: str | None
    margin: str | None
    multiplier: int
    tick_size: Fraction | None
    lot_step: Fraction | None
    min_notional: Fraction | None
    status: str | None
    onboard_date_utc: datetime | None
    effective_from_utc: datetime | None
    effective_to_utc: datetime | None
    archive_family: ArchiveFamily
    archive_family_reason: str | None
    evidence_pointer: str
    metadata_confidence: MetadataConfidence
    pd7: Pd7Classification | None

    def __post_init__(self) -> None:
        if self.instrument_id != instrument_id(self.symbol):
            raise InstrumentError(
                f"{self.symbol}: instrument_id {self.instrument_id!r} is not the PD5 scheme"
            )
        if self.venue != VENUE:
            raise InstrumentError(f"{self.symbol}: venue must be {VENUE!r}")
        perpetual = self.archive_family is ArchiveFamily.PERPETUAL
        if perpetual and self.archive_family_reason is not None:
            raise InstrumentError(f"{self.symbol}: a perpetual carries no family reason code")
        if not perpetual and self.archive_family_reason is None:
            raise InstrumentError(f"{self.symbol}: a non-perpetual family needs its reason code")
        if self.multiplier < 1 or isinstance(self.multiplier, bool):
            raise InstrumentError(f"{self.symbol}: multiplier must be an integer >= 1")
        if (
            self.effective_from_utc is not None
            and self.effective_to_utc is not None
            and self.effective_to_utc <= self.effective_from_utc
        ):
            raise InstrumentError(
                f"{self.symbol}: the effective interval must not overlap or be empty"
            )
        if self.pd7 is not None and self.pd7.multiplier != self.multiplier:
            raise InstrumentError(
                f"{self.symbol}: the PD7 multiplier {self.pd7.multiplier} and the record "
                f"multiplier {self.multiplier} disagree"
            )

    @property
    def is_perpetual(self) -> bool:
        """True iff the archive family is the perpetual family (PD25)."""
        return self.archive_family is ArchiveFamily.PERPETUAL

    def as_row(self) -> dict[str, str | int | None]:
        """The [G p.7] ``instrument`` row as plain JSON-safe values."""
        return {
            "instrument_id": self.instrument_id,
            "venue": self.venue,
            "symbol": self.symbol,
            "base_asset": self.base_asset,
            "quote_asset": self.quote_asset,
            "settlement_currency": self.settlement_currency,
            "contract_type": self.contract_type,
            "margin": self.margin,
            "multiplier": self.multiplier,
            "tick_size": _fr_text(self.tick_size),
            "lot_step": _fr_text(self.lot_step),
            "min_notional": _fr_text(self.min_notional),
            "status": self.status,
            "onboard_date_utc": _dt_text(self.onboard_date_utc),
            "effective_from_utc": _dt_text(self.effective_from_utc),
            "effective_to_utc": _dt_text(self.effective_to_utc),
            "archive_family": str(self.archive_family),
            "archive_family_reason": self.archive_family_reason,
            "evidence_pointer": self.evidence_pointer,
        }


def _fr_text(value: Fraction | None) -> str | None:
    """An exact Fraction as a decimal string when it is a terminating decimal, else ``a/b``."""
    if value is None:
        return None
    if value.denominator == 1:
        return str(value.numerator)
    denominator = value.denominator
    while denominator % 2 == 0:
        denominator //= 2
    while denominator % 5 == 0:
        denominator //= 5
    if denominator != 1:
        return f"{value.numerator}/{value.denominator}"
    return str(value.numerator / value.denominator)


def _dt_text(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _decimal_fraction(text: str, *, label: str, symbol: str) -> Fraction:
    try:
        value = Fraction(Decimal(text))
    except (InvalidOperation, ValueError, ArithmeticError) as exc:
        raise InstrumentError(f"{symbol}: {label} {text!r} is not a decimal number") from exc
    return value


def metadata_from_exchange_info_row(row: Mapping[str, Any]) -> SymbolMetadata:
    """One ``exchangeInfo`` symbol entry -> :class:`SymbolMetadata` (PD8, current-only).

    The venue's fields are read as published: ``baseAsset``, ``quoteAsset``, ``marginAsset`` (the
    settlement currency of a linear contract), ``contractType``, ``status``, ``onboardDate`` (ms)
    and the ``PRICE_FILTER`` ``tickSize`` / ``LOT_SIZE`` ``stepSize`` / ``MIN_NOTIONAL``
    ``notional`` filters. A field that is absent stays ``None`` - it is never guessed.
    """
    symbol = row.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise InstrumentError(f"exchangeInfo row without a usable symbol: {row!r}")
    tick: Fraction | None = None
    step: Fraction | None = None
    min_notional: Fraction | None = None
    filters = row.get("filters")
    if filters is not None:
        if not isinstance(filters, list):
            raise InstrumentError(f"{symbol}: the exchangeInfo filters must be a list")
        for entry in filters:
            if not isinstance(entry, Mapping):
                raise InstrumentError(f"{symbol}: a filter entry must be a mapping")
            kind = entry.get("filterType")
            if kind == "PRICE_FILTER" and isinstance(entry.get("tickSize"), str):
                tick = _decimal_fraction(entry["tickSize"], label="tickSize", symbol=symbol)
            elif kind == "LOT_SIZE" and isinstance(entry.get("stepSize"), str):
                step = _decimal_fraction(entry["stepSize"], label="stepSize", symbol=symbol)
            elif kind == "MIN_NOTIONAL" and isinstance(entry.get("notional"), str):
                min_notional = _decimal_fraction(
                    entry["notional"], label="min notional", symbol=symbol
                )
    onboard: datetime | None = None
    raw_onboard = row.get("onboardDate")
    if raw_onboard is not None:
        if isinstance(raw_onboard, bool) or not isinstance(raw_onboard, int):
            raise InstrumentError(f"{symbol}: onboardDate must be an integer millisecond value")
        onboard = datetime.fromtimestamp(raw_onboard / 1000, tz=UTC)
    contract_type = row.get("contractType")
    status = row.get("status")
    return SymbolMetadata(
        symbol=symbol,
        base_asset=_opt_str(row.get("baseAsset"), symbol=symbol, label="baseAsset"),
        quote_asset=_opt_str(row.get("quoteAsset"), symbol=symbol, label="quoteAsset"),
        settlement_currency=_opt_str(row.get("marginAsset"), symbol=symbol, label="marginAsset"),
        contract_type=contract_type if isinstance(contract_type, str) else None,
        tick_size=tick,
        lot_step=step,
        onboard_date_utc=onboard,
        status=status if isinstance(status, str) else None,
        margin_type=None,
        min_notional=min_notional,
        evidence_pointer="exchangeInfo snapshot row (current_only, PD8)",
    )


def _opt_str(value: Any, *, symbol: str, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InstrumentError(f"{symbol}: {label} must be a string when present")
    return value or None


def build_instrument(
    symbol: str,
    metadata: SymbolMetadata | None,
    *,
    stablecoin_list: Sequence[str],
    leveraged_pattern_list: Sequence[str],
    evidence_pointer: str,
) -> InstrumentRecord:
    """Assemble one [G p.7] ``instrument`` row from a symbol and its (possibly absent) metadata.

    ``metadata`` may be ``None``: a delisted directory has no ``exchangeInfo`` row, and the record
    then carries the symbol-derived identity with every metadata field absent (the metadata stage
    of the eligibility rule excludes it with a reason code, never a default). The base asset is
    the metadata's ``baseAsset`` when present, else derived from the symbol (family decoration and
    quote stripped). The multiplier always comes from the frozen 1000X rule.
    """
    family = classify_archive_family(symbol)
    derived_base, derived_quote = split_base_quote(symbol)
    metadata_base = metadata.base_asset if metadata is not None else None
    base_asset = metadata_base or derived_base
    if metadata is not None and metadata.multiplier is not None:
        _, derived_multiplier = scale_prefix(base_asset)
        if metadata.multiplier != derived_multiplier:
            raise InstrumentError(
                f"{symbol}: the metadata multiplier {metadata.multiplier} disagrees with the "
                f"1000X denomination rule ({derived_multiplier} for base {base_asset!r})"
            )
    pd7 = classify_pd7(
        base_asset,
        symbol,
        stablecoin_list=stablecoin_list,
        leveraged_pattern_list=leveraged_pattern_list,
    )
    quote = metadata.quote_asset if metadata is not None and metadata.quote_asset else derived_quote
    settlement = metadata.settlement_currency if metadata is not None else None
    onboard = metadata.onboard_date_utc if metadata is not None else None
    return InstrumentRecord(
        instrument_id=instrument_id(symbol),
        symbol=symbol,
        venue=VENUE,
        base_asset=base_asset,
        quote_asset=quote,
        settlement_currency=settlement,
        contract_type=metadata.contract_type if metadata is not None else None,
        margin=metadata.margin_type if metadata is not None else None,
        multiplier=pd7.multiplier,
        tick_size=metadata.tick_size if metadata is not None else None,
        lot_step=metadata.lot_step if metadata is not None else None,
        min_notional=metadata.min_notional if metadata is not None else None,
        status=metadata.status if metadata is not None else None,
        onboard_date_utc=onboard,
        effective_from_utc=onboard,
        effective_to_utc=None,
        archive_family=family.family,
        archive_family_reason=family.reason_code,
        evidence_pointer=evidence_pointer,
        metadata_confidence=MetadataConfidence(),
        pd7=pd7,
    )
