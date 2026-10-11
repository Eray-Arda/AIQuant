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
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from fnmatch import fnmatchcase
from fractions import Fraction
from typing import Any, Final

__all__ = [
    "ARCHIVE_SETTLED_ARTIFACT",
    "DATED_DELIVERY_RE",
    "DEFAULT_QUOTE_ASSETS",
    "DERIVED_DEFAULTS_UNAVAILABLE",
    "DERIVED_SPECS_BASIS",
    "LEVERAGED_TOKEN_EXEMPTION_PREFIX",
    "NON_CRYPTO_CONTRACT_TYPE",
    "NOT_PERPETUAL_DATED_DELIVERY",
    "PERPETUAL_CONTRACT_TYPE",
    "VENUE",
    "ArchiveFamily",
    "ContractFamily",
    "ContractTypeClassification",
    "DerivedSpecDefaults",
    "FamilyClassification",
    "InstrumentError",
    "InstrumentRecord",
    "MetadataConfidence",
    "MetadataSource",
    "MetadataVerdict",
    "Pd7Classification",
    "SymbolMetadata",
    "archive_derived_metadata",
    "build_instrument",
    "classify_archive_family",
    "classify_contract_type",
    "classify_pd7",
    "instrument_id",
    "metadata_from_exchange_info_row",
    "metadata_verdict",
    "same_quote_defaults",
    "scale_prefix",
    "settlement_currency_for_quote",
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
#: Known venue contract types (v2): the families this spec classifies.
_KNOWN_CONTRACT_TYPES: Final = frozenset(
    {"PERPETUAL", "TRADIFI_PERPETUAL", "CURRENT_QUARTER", "NEXT_QUARTER"}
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
#: v2 code (spec eligibility.contract_family_classification): the venue's non-crypto contract
#: family (measured: ``TRADIFI_PERPETUAL``, 217 symbols on 2026-10-11) - not this project's
#: instrument, because [G p.14] defines the universe as linear stablecoin-margined crypto
#: perpetuals.
NON_CRYPTO_CONTRACT_TYPE: Final = "non_crypto_contract_type"
#: The marker prefix that records an UNLISTED contract type string in ``missing_fields`` (the
#: instrument fails closed with ``invalid_or_missing_metadata``; the type travels with it).
UNKNOWN_CONTRACT_TYPE_MARKER: Final = "unknown_contract_type"
#: The quarterly (dated-delivery) contract types: the venue's quarterly futures.
QUARTERLY_CONTRACT_TYPES: Final = frozenset({"CURRENT_QUARTER", "NEXT_QUARTER"})
#: Archive tier: no current instrument shares the quote, so the derived defaults cannot be built.
DERIVED_DEFAULTS_UNAVAILABLE: Final = "derived_defaults_unavailable"
#: The frozen basis note every derived-default record carries (PD8 extended; PB2 follow-up).
DERIVED_SPECS_BASIS: Final = (
    "execution-conservative derived defaults: the maxima (coarsest tick, coarsest lot step, "
    "largest minimum notional) observed among the CURRENT instruments sharing the quote asset; "
    "not per-instrument historical values (PD8 extended: conservative derived specs for delisted "
    "instruments, flagged; PB2 follow-up; D-row pending)"
)


class InstrumentError(ValueError):
    """A malformed instrument input: nothing is guessed, defaulted or silently repaired."""


class ContractFamily(StrEnum):
    """The contract-type family of a venue symbol (v2; the ``exchangeInfo`` ``contractType``).

    ``CRYPTO_PERPETUAL`` is the in-scope family ([G p.14]: linear stablecoin-margined crypto
    perpetual); ``TRADIFI_PERPETUAL`` is the venue's non-crypto family (metals, energy, equities,
    indices - out of scope, reason ``non_crypto_contract_type``); ``QUARTERLY`` is the dated
    delivery family (reason ``not_perpetual_dated_delivery``); ``UNKNOWN`` is an unlisted type,
    which fails closed with ``invalid_or_missing_metadata`` and the observed type string.
    """

    CRYPTO_PERPETUAL = "crypto_perpetual"
    TRADIFI_PERPETUAL = "tradifi_perpetual"
    QUARTERLY = "quarterly"
    UNKNOWN = "unknown"


#: The exclusion code of each contract family (``None``: not an exclusion by itself).
CONTRACT_FAMILY_REASONS: Final = {
    ContractFamily.CRYPTO_PERPETUAL: None,
    ContractFamily.TRADIFI_PERPETUAL: NON_CRYPTO_CONTRACT_TYPE,
    ContractFamily.QUARTERLY: NOT_PERPETUAL_DATED_DELIVERY,
    ContractFamily.UNKNOWN: None,
}


@dataclass(frozen=True)
class ContractTypeClassification:
    """The measured ``contractType`` and the family it belongs to (v2 classification)."""

    contract_type: str | None
    family: ContractFamily
    reason_code: str | None
    evidence: str

    def __post_init__(self) -> None:
        if self.reason_code != CONTRACT_FAMILY_REASONS[self.family]:
            raise InstrumentError(
                f"{self.contract_type!r}: family {self.family} carries reason "
                f"{self.reason_code!r}, expected {CONTRACT_FAMILY_REASONS[self.family]!r}"
            )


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


def classify_contract_type(contract_type: str | None) -> ContractTypeClassification:
    """Map the venue's ``contractType`` to a family (v2; the value is a measured input).

    Known types classify; an unlisted type is ``UNKNOWN`` (it excludes with
    ``invalid_or_missing_metadata`` and the observed string is recorded), never an exception. An
    absent type is ``UNKNOWN`` with no reason: the metadata stage names the missing field.
    """
    if contract_type is None or not str(contract_type).strip():
        return ContractTypeClassification(
            contract_type=contract_type,
            family=ContractFamily.UNKNOWN,
            reason_code=None,
            evidence="the snapshot row carries no contractType",
        )
    name = str(contract_type)
    if name == "PERPETUAL":
        family = ContractFamily.CRYPTO_PERPETUAL
        evidence = "contractType PERPETUAL: the crypto perpetual family"
    elif name == "TRADIFI_PERPETUAL":
        family = ContractFamily.TRADIFI_PERPETUAL
        evidence = (
            "contractType TRADIFI_PERPETUAL: the venue's non-crypto family (metals, energy, "
            "equities, indices); outside the [G p.14] crypto perpetual universe"
        )
    elif name in QUARTERLY_CONTRACT_TYPES:
        family = ContractFamily.QUARTERLY
        evidence = f"contractType {name}: the quarterly (dated-delivery) contract family"
    else:
        family = ContractFamily.UNKNOWN
        evidence = (
            f"contractType {name!r} is not a type this spec classifies: the instrument fails "
            "closed with invalid_or_missing_metadata and the observed type recorded"
        )
    return ContractTypeClassification(
        contract_type=name,
        family=family,
        reason_code=CONTRACT_FAMILY_REASONS[family],
        evidence=evidence,
    )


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


class MetadataSource(StrEnum):
    """Where an instrument's identity and contract specifications come from (two-tier model).

    ``CURRENT_EXCHANGE_INFO``: the instrument has an ``exchangeInfo`` row (PD8: current
    specifications applied to history, flagged). ``ARCHIVE_DERIVED``: the instrument is NOT in
    the current snapshot (a delisted contract - [G p.14] "today's exchange-info response ... cannot
    prove the past universe"), and its identity is derived from archive evidence, its contract
    specifications from execution-conservative derived defaults (the same-quote maxima of the
    current instruments), each flagged.
    """

    CURRENT_EXCHANGE_INFO = "current_exchange_info"
    ARCHIVE_DERIVED = "archive_derived"


@dataclass(frozen=True)
class DerivedSpecDefaults:
    """Execution-conservative contract specifications derived for a delisted instrument.

    The values are the MAXIMA observed among the CURRENT instruments that share the quote asset
    (coarsest tick size, coarsest lot step, largest minimum notional). A coarser tick/lot and a
    larger minimum notional can only make an order appear smaller or be dropped, never
    larger-than-available - the direction an execution simulation must err on. They are NOT the
    instrument's historical values and are labelled as such (metadata_confidence note; PD8's
    "current specs applied to history, flagged" extended to "conservative derived specs for
    delisted instruments, flagged"; PB2 follow-up, D-row pending).
    """

    quote_asset: str
    tick_size: Fraction
    lot_step: Fraction
    min_notional: Fraction | None
    contributing_instruments: int
    basis: str

    def __post_init__(self) -> None:
        if not isinstance(self.quote_asset, str) or not self.quote_asset:
            raise InstrumentError("a derived default needs the quote asset it was derived from")
        if not isinstance(self.tick_size, Fraction) or self.tick_size <= 0:
            raise InstrumentError("a derived tick size must be a positive Fraction")
        if not isinstance(self.lot_step, Fraction) or self.lot_step <= 0:
            raise InstrumentError("a derived lot step must be a positive Fraction")
        if self.min_notional is not None and (
            not isinstance(self.min_notional, Fraction) or self.min_notional < 0
        ):
            raise InstrumentError("a derived minimum notional must be a non-negative Fraction")
        if self.contributing_instruments < 1:
            raise InstrumentError("a derived default needs at least one contributing instrument")
        if self.basis != DERIVED_SPECS_BASIS:
            raise InstrumentError("a derived default carries the frozen basis note")


@dataclass(frozen=True)
class MetadataConfidence:
    """[G p.14] metadata confidence flags (never values), plus the two-tier metadata source."""

    source: MetadataSource = MetadataSource.CURRENT_EXCHANGE_INFO
    first_archived_bar_is_observed_history_not_listing_time: bool = True
    last_archived_bar_is_not_an_announced_delisting: bool = True
    #: PD8: the current ``exchangeInfo`` specifications are applied to all history (current tier).
    current_spec_applied_to_history: bool = True
    #: True iff the contract specifications are the conservative derived defaults (archive tier).
    derived_spec_defaults: bool = False
    derived_spec_note: str | None = None

    def __post_init__(self) -> None:
        for value in (
            self.first_archived_bar_is_observed_history_not_listing_time,
            self.last_archived_bar_is_not_an_announced_delisting,
        ):
            if value is not True:
                raise InstrumentError(
                    "the metadata-confidence flags are [G p.14] statements: each must be True"
                )
        if self.source is MetadataSource.CURRENT_EXCHANGE_INFO:
            if self.current_spec_applied_to_history is not True:
                raise InstrumentError(
                    "current_spec_applied_to_history must be True for a current_exchange_info "
                    "record (PD8)"
                )
            if self.derived_spec_defaults or self.derived_spec_note is not None:
                raise InstrumentError(
                    "derived spec defaults belong to the archive_derived tier only"
                )
        else:
            if self.current_spec_applied_to_history is not False:
                raise InstrumentError(
                    "current_spec_applied_to_history must be False for an archive_derived record: "
                    "the delisted contract has no current speculation snapshot (PD8 extended)"
                )
            if self.derived_spec_defaults is not True or not self.derived_spec_note:
                raise InstrumentError(
                    "an archive_derived record must flag its conservative derived specs and state "
                    "the basis note"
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
    #: The two-tier metadata source: current ``exchangeInfo`` row or archive-derived identity.
    metadata_source: MetadataSource = MetadataSource.CURRENT_EXCHANGE_INFO
    #: The conservative derived defaults of an archive-derived record (None when unavailable).
    derived_defaults: DerivedSpecDefaults | None = None

    def __post_init__(self) -> None:
        _require_symbol(self.symbol)
        # The contract type is a MEASURED venue value: an unlisted string is classified as
        # ContractFamily.UNKNOWN and the instrument fails closed at the metadata stage with the
        # observed type recorded - it is never a bare exception (v2).
        if self.contract_type is not None and not str(self.contract_type).strip():
            raise InstrumentError(f"{self.symbol}: contract_type must be a non-empty string")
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
        if self.metadata_source is MetadataSource.CURRENT_EXCHANGE_INFO and (
            self.derived_defaults is not None
        ):
            raise InstrumentError(
                f"{self.symbol}: a current_exchange_info record carries no derived defaults"
            )
        if (
            self.metadata_source is MetadataSource.ARCHIVE_DERIVED
            and self.derived_defaults is not None
        ):
            defaults = self.derived_defaults
            if self.tick_size != defaults.tick_size or self.lot_step != defaults.lot_step:
                raise InstrumentError(
                    f"{self.symbol}: the tick/lot of an archive-derived record must be its derived "
                    "defaults"
                )
            if self.min_notional != defaults.min_notional:
                raise InstrumentError(
                    f"{self.symbol}: the minimum notional of an archive-derived record must be its "
                    "derived default"
                )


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
    classification = classify_contract_type(metadata.contract_type)
    if classification.family is ContractFamily.UNKNOWN and classification.contract_type is not None:
        # v2: an unlisted venue type fails closed and travels with the instrument
        missing.append(f"{UNKNOWN_CONTRACT_TYPE_MARKER}:{classification.contract_type}")
    if metadata.tick_size is None:
        missing.append(
            DERIVED_DEFAULTS_UNAVAILABLE
            if metadata.metadata_source is MetadataSource.ARCHIVE_DERIVED
            else "tick_size"
        )
    if metadata.lot_step is None:
        missing.append(
            DERIVED_DEFAULTS_UNAVAILABLE
            if metadata.metadata_source is MetadataSource.ARCHIVE_DERIVED
            else "lot_step"
        )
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
    #: The contract-type family of the venue row (v2): crypto perpetual, TradFi, quarterly, unknown.
    contract_family: ContractFamily
    contract_family_reason: str | None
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
        if self.contract_family_reason != CONTRACT_FAMILY_REASONS[self.contract_family]:
            raise InstrumentError(
                f"{self.symbol}: contract family {self.contract_family} carries reason "
                f"{self.contract_family_reason!r}, expected "
                f"{CONTRACT_FAMILY_REASONS[self.contract_family]!r}"
            )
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
            "contract_family": str(self.contract_family),
            "contract_family_reason": self.contract_family_reason,
            "evidence_pointer": self.evidence_pointer,
            "metadata_source": str(self.metadata_confidence.source),
            "current_spec_applied_to_history": (
                self.metadata_confidence.current_spec_applied_to_history
            ),
            "derived_spec_defaults": self.metadata_confidence.derived_spec_defaults,
            "derived_spec_note": self.metadata_confidence.derived_spec_note,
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


def same_quote_defaults(
    current: Sequence[SymbolMetadata], quote_asset: str
) -> DerivedSpecDefaults | None:
    """The conservative derived defaults for a delisted instrument quoted in ``quote_asset``.

    The values are the MAXIMA over the CURRENT instruments with that quote that publish a tick
    size and a lot step (a coarser tick/lot and a larger minimum notional can only make a
    simulated order smaller, never larger than what the venue allowed). ``None`` when no current
    instrument shares the quote with both values - the caller then fails that instrument closed
    (``derived_defaults_unavailable``), never guesses.
    """
    if not isinstance(quote_asset, str) or not quote_asset:
        raise InstrumentError("the quote asset of a derived default must be a non-empty string")
    contributing = [
        metadata
        for metadata in current
        if metadata.quote_asset == quote_asset
        and metadata.tick_size is not None
        and metadata.lot_step is not None
    ]
    if not contributing:
        return None
    min_notionals = [
        metadata.min_notional for metadata in contributing if metadata.min_notional is not None
    ]
    return DerivedSpecDefaults(
        quote_asset=quote_asset,
        tick_size=max(metadata.tick_size for metadata in contributing if metadata.tick_size),
        lot_step=max(metadata.lot_step for metadata in contributing if metadata.lot_step),
        min_notional=max(min_notionals) if min_notionals else None,
        contributing_instruments=len(contributing),
        basis=DERIVED_SPECS_BASIS,
    )


def settlement_currency_for_quote(
    current: Sequence[SymbolMetadata], quote_asset: str
) -> str | None:
    """The settlement currency implied by the current instruments sharing ``quote_asset``.

    The venue's measured ``marginAsset`` decides: it is returned only when every current
    instrument with that quote publishes the SAME settlement currency. Otherwise ``None`` (the
    archive tier fails closed rather than assuming the quote is the settlement asset).
    """
    if not isinstance(quote_asset, str) or not quote_asset:
        raise InstrumentError("the quote asset must be a non-empty string")
    settlements = {
        metadata.settlement_currency
        for metadata in current
        if metadata.quote_asset == quote_asset and metadata.settlement_currency
    }
    if len(settlements) == 1:
        return next(iter(settlements))
    return None


def archive_derived_metadata(
    symbol: str,
    *,
    first_bar_day: date,
    defaults: DerivedSpecDefaults | None,
    settlement_currency: str | None,
    status: str | None = None,
    evidence_pointer: str = "",
) -> SymbolMetadata:
    """Archive-derived identity for an instrument absent from the current ``exchangeInfo``.

    The base and quote come from the symbol (PD25 strips the family decoration), the contract
    type is ``PERPETUAL`` because the symbol passed the PD25 family classification (a plain
    directory symbol is the perpetual family by definition, PD25), the multiplier comes from the
    frozen 1000X rule, and the onboard date is the FIRST ARCHIVED BAR - flagged "observed
    history, not the listing time" ([G p.14]). The contract specifications are the conservative
    derived defaults when they exist, else ``None`` and the instrument fails closed.
    """
    if isinstance(first_bar_day, datetime):
        raise InstrumentError("the first archived bar must be a date, not a datetime")
    base_asset, quote_asset = split_base_quote(symbol)
    return SymbolMetadata(
        symbol=symbol,
        base_asset=base_asset,
        quote_asset=quote_asset,
        settlement_currency=settlement_currency,
        contract_type=PERPETUAL_CONTRACT_TYPE,
        tick_size=defaults.tick_size if defaults is not None else None,
        lot_step=defaults.lot_step if defaults is not None else None,
        onboard_date_utc=datetime.combine(first_bar_day, time(0, 0), tzinfo=UTC),
        status=status,
        margin_type="linear",
        min_notional=defaults.min_notional if defaults is not None else None,
        evidence_pointer=evidence_pointer,
        metadata_source=MetadataSource.ARCHIVE_DERIVED,
        derived_defaults=defaults,
    )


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
    contract = classify_contract_type(metadata.contract_type if metadata is not None else None)
    if metadata is not None:
        source = metadata.metadata_source
        defaults = metadata.derived_defaults
        if source is MetadataSource.ARCHIVE_DERIVED:
            confidence = MetadataConfidence(
                source=source,
                current_spec_applied_to_history=False,
                derived_spec_defaults=True,
                derived_spec_note=defaults.basis if defaults is not None else DERIVED_SPECS_BASIS,
            )
        else:
            confidence = MetadataConfidence(source=source)
    else:
        confidence = MetadataConfidence()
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
        contract_family=contract.family,
        contract_family_reason=contract.reason_code,
        evidence_pointer=evidence_pointer,
        metadata_confidence=confidence,
        pd7=pd7,
    )
