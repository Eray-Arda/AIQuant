"""Unit tests for the PB2 instrument master (``aiquant.crypto.instruments``).

Every rejection path is exercised: an empty symbol, a whitespace symbol, an unknown contract
type, a non-positive tick/lot, a negative min-notional, a naive onboard date, a multiplier that
contradicts the 1000X rule, an inconsistent effective interval, a foreign instrument id, a
missing PD7 list, a PD7 list entry that is not a string. The PD7 lists used here are the FROZEN
ones read from ``specs/crypto_spec.yaml`` (never the fixture's illustrative defaults).
"""

from __future__ import annotations

from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.crypto.instruments import (
    ARCHIVE_SETTLED_ARTIFACT,
    DATED_DELIVERY_RE,
    DEFAULT_QUOTE_ASSETS,
    NOT_PERPETUAL_DATED_DELIVERY,
    PERPETUAL_CONTRACT_TYPE,
    QUOTE_NOT_STABLECOIN_MARGINED,
    VENUE,
    ArchiveFamily,
    ContractFamily,
    FamilyClassification,
    InstrumentError,
    InstrumentRecord,
    MetadataConfidence,
    MetadataVerdict,
    SymbolMetadata,
    build_instrument,
    classify_archive_family,
    classify_contract_type,
    classify_pd7,
    instrument_id,
    metadata_from_exchange_info_row,
    metadata_verdict,
    scale_prefix,
    split_base_quote,
    symbol_from_instrument_id,
    underlying_base_asset,
)
from aiquant.crypto.spec import load_crypto_spec

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"

DECISION = datetime(2024, 1, 31, tzinfo=UTC)
ONBOARD = datetime(2023, 10, 25, tzinfo=UTC)


@pytest.fixture(scope="module")
def frozen_lists() -> tuple[tuple[str, ...], tuple[str, ...]]:
    spec = load_crypto_spec(SPEC_PATH)
    stablecoins = tuple(str(v) for v in spec.value("unresolved.stablecoin_underlying_list"))
    patterns = tuple(str(v) for v in spec.value("unresolved.leveraged_token_pattern_list"))
    return stablecoins, patterns


# --- symbol and family classification -----------------------------------------------------------
@pytest.mark.parametrize(
    ("symbol", "family", "reason"),
    [
        ("PERP01USDT", ArchiveFamily.PERPETUAL, None),
        ("1000SHIBUSDT", ArchiveFamily.PERPETUAL, None),
        ("XAUTUSDT", ArchiveFamily.PERPETUAL, None),
        ("哈基米USDT", ArchiveFamily.PERPETUAL, None),
        ("BTCUSDT_210625", ArchiveFamily.DATED_DELIVERY, NOT_PERPETUAL_DATED_DELIVERY),
        ("BTCBUSD_210129", ArchiveFamily.DATED_DELIVERY, NOT_PERPETUAL_DATED_DELIVERY),
        ("AERGOUSDTSETTLED", ArchiveFamily.SETTLED_ARTIFACT, ARCHIVE_SETTLED_ARTIFACT),
        ("AERGOUSDTSETTLEDSETTLED", ArchiveFamily.SETTLED_ARTIFACT, ARCHIVE_SETTLED_ARTIFACT),
        ("ICPUSDT_SETTLED", ArchiveFamily.SETTLED_ARTIFACT, ARCHIVE_SETTLED_ARTIFACT),
    ],
)
def test_classify_archive_family(symbol: str, family: ArchiveFamily, reason: str | None) -> None:
    classification = classify_archive_family(symbol)
    assert classification.family == family
    assert classification.reason_code == reason
    assert classification.symbol == symbol
    assert classification.evidence


def test_classify_archive_family_rejections() -> None:
    for bad in ("", "   ", "\t"):
        with pytest.raises(InstrumentError, match="non-empty"):
            classify_archive_family(bad)
    with pytest.raises(InstrumentError, match="whitespace"):
        classify_archive_family(" PERP01USDT")
    with pytest.raises(InstrumentError, match="whitespace"):
        classify_archive_family("PERP01USDT ")


def test_family_classification_validates_its_reason_code() -> None:
    with pytest.raises(InstrumentError, match="carries reason"):
        FamilyClassification(
            symbol="XUSDT", family=ArchiveFamily.PERPETUAL, reason_code="oops", evidence="e"
        )
    with pytest.raises(InstrumentError, match="expected 'archive_settled_artifact'"):
        FamilyClassification(
            symbol="XUSDT", family=ArchiveFamily.SETTLED_ARTIFACT, reason_code=None, evidence="e"
        )


def test_dated_delivery_regex_is_the_frozen_one() -> None:
    assert DATED_DELIVERY_RE.pattern == r"^[A-Z0-9]+(USDT|USDC|BUSD)_\d{6}$"


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("PERP01USDT", ("PERP01", "USDT")),
        ("ETHUSDC", ("ETH", "USDC")),
        ("1000SHIBUSDT", ("1000SHIB", "USDT")),
        ("BTCUSDT_210625", ("BTC", "USDT")),
        ("AERGOUSDTSETTLEDSETTLED", ("AERGO", "USDT")),
        ("哈基米USDT", ("哈基米", "USDT")),
        ("ETHBTC", ("ETHBTC", None)),
        ("BTCU", ("BTCU", None)),
    ],
)
def test_split_base_quote(symbol: str, expected: tuple[str, str | None]) -> None:
    assert split_base_quote(symbol) == expected


def test_split_base_quote_rejects_bad_input() -> None:
    with pytest.raises(InstrumentError, match="non-empty"):
        split_base_quote("")
    with pytest.raises(InstrumentError, match="whitespace"):
        split_base_quote(" PERP01USDT ")


def test_default_quote_assets_are_the_measured_ones() -> None:
    assert DEFAULT_QUOTE_ASSETS == ("USDT", "USDC", "BUSD")


# --- instrument ids -----------------------------------------------------------------------------
def test_instrument_id_round_trip() -> None:
    assert instrument_id("PERP01USDT") == f"{VENUE}:PERP01USDT"
    assert symbol_from_instrument_id(f"{VENUE}:PERP01USDT") == "PERP01USDT"
    assert VENUE == "binance_usdm"


@pytest.mark.parametrize("bad", ["", "PERP01USDT", "other:PERP01USDT", f"{VENUE}:", "binance:"])
def test_symbol_from_instrument_id_rejections(bad: str) -> None:
    with pytest.raises(InstrumentError):
        symbol_from_instrument_id(bad)


# --- the 1000X denomination rule ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("SHIB", ("", 1)),
        ("1000SHIB", ("1000", 1000)),
        ("1000000BOB", ("1000000", 1_000_000)),
        ("1INCH", ("", 1)),
        ("1000X", ("1000", 1000)),
        ("1000", ("1000", 1000)),
        ("10SET", ("", 1)),
        ("10", ("", 1)),
        ("100ABC", ("", 1)),
    ],
)
def test_scale_prefix(base: str, expected: tuple[str, int]) -> None:
    assert scale_prefix(base) == expected


def test_scale_prefix_rejects_bad_input() -> None:
    with pytest.raises(InstrumentError, match="non-empty"):
        scale_prefix("")


def test_underlying_base_asset_strips_the_scale_prefix() -> None:
    assert underlying_base_asset("1000SHIB") == "SHIB"
    assert underlying_base_asset("1000X") == "X"
    assert underlying_base_asset("SHIB") == "SHIB"


# --- PD7 ----------------------------------------------------------------------------------------
def test_pd7_frozen_lists_classify_the_fixture_cases(
    frozen_lists: tuple[tuple[str, ...], tuple[str, ...]],
) -> None:
    stablecoins, patterns = frozen_lists
    stable = classify_pd7(
        "USDC", "USDCUSDT", stablecoin_list=stablecoins, leveraged_pattern_list=patterns
    )
    assert stable.stablecoin_underlying is True
    assert stable.leveraged_token is False
    assert stable.classification == "stablecoin_underlying"
    assert stable.multiplier == 1

    leveraged = classify_pd7(
        "BTCUP", "BTCUPUSDT", stablecoin_list=stablecoins, leveraged_pattern_list=patterns
    )
    assert leveraged.leveraged_token is True
    assert leveraged.stablecoin_underlying is False
    assert leveraged.classification == "leveraged_token"

    scaled = classify_pd7(
        "1000SHIB", "1000SHIBUSDT", stablecoin_list=stablecoins, leveraged_pattern_list=patterns
    )
    assert scaled.thousand_x_prefix is True
    assert scaled.multiplier == 1000
    assert scaled.leveraged_token is False
    assert scaled.classification == "denomination_scaling"


def test_pd7_thousand_x_prefix_is_never_a_leveraged_token(
    frozen_lists: tuple[tuple[str, ...], tuple[str, ...]],
) -> None:
    stablecoins, patterns = frozen_lists
    # even a name that matches a pattern is scaling, not a leveraged token (PD7 unconditional rule)
    result = classify_pd7(
        "1000BTCUP", "1000BTCUPUSDT", stablecoin_list=stablecoins, leveraged_pattern_list=patterns
    )
    assert result.thousand_x_prefix is True
    assert result.leveraged_token is False


def test_pd7_exemptions_are_honoured() -> None:
    # an exemption list binds by name: the exempt symbol is an ordinary perpetual
    result = classify_pd7(
        "JUP",
        "JUPUSDT",
        stablecoin_list=("USDT",),
        leveraged_pattern_list=("*UPUSDT", "!JUPUSDT"),
    )
    assert result.leveraged_token is False
    assert result.classification == "ordinary_perpetual"
    assert "no pattern matched" not in result.evidence
    assert "exempted" in result.evidence
    # SYRUP without an exemption is caught by the raw pattern (the measured false positive)
    caught = classify_pd7(
        "SYRUP", "SYRUPUSDT", stablecoin_list=("USDT",), leveraged_pattern_list=("*UPUSDT",)
    )
    assert caught.leveraged_token is True


def test_pd7_rejections(frozen_lists: tuple[tuple[str, ...], tuple[str, ...]]) -> None:
    stablecoins, patterns = frozen_lists
    with pytest.raises(InstrumentError, match="non-empty"):
        classify_pd7("", "XUSDT", stablecoin_list=stablecoins, leveraged_pattern_list=patterns)
    with pytest.raises(InstrumentError, match="base asset"):
        classify_pd7("", "XUSDT", stablecoin_list=stablecoins, leveraged_pattern_list=patterns)
    with pytest.raises(InstrumentError, match="symbol"):
        classify_pd7("X", "", stablecoin_list=stablecoins, leveraged_pattern_list=patterns)
    with pytest.raises(InstrumentError, match="stablecoin list"):
        classify_pd7("X", "XUSDT", stablecoin_list=(), leveraged_pattern_list=patterns)
    with pytest.raises(InstrumentError, match="pattern list"):
        classify_pd7("X", "XUSDT", stablecoin_list=stablecoins, leveraged_pattern_list=())
    with pytest.raises(InstrumentError, match="non-empty string"):
        classify_pd7("X", "XUSDT", stablecoin_list=("",), leveraged_pattern_list=patterns)


# --- metadata -----------------------------------------------------------------------------------
def _metadata(**overrides: object) -> SymbolMetadata:
    values: dict[str, object] = {
        "symbol": "PERP01USDT",
        "base_asset": "PERP01",
        "quote_asset": "USDT",
        "settlement_currency": "USDT",
        "contract_type": PERPETUAL_CONTRACT_TYPE,
        "tick_size": Fraction("0.01"),
        "lot_step": Fraction(1),
        "onboard_date_utc": ONBOARD,
        "status": "TRADING",
        "margin_type": "linear",
    }
    values.update(overrides)
    return SymbolMetadata(**values)  # type: ignore[arg-type]


def test_symbol_metadata_rejections() -> None:
    # v2: an UNLISTED contract type is accepted as a measured value (it fails closed later)
    unlisted = _metadata(contract_type="WEIRD")
    assert unlisted.contract_type == "WEIRD"
    assert classify_contract_type(unlisted.contract_type).family is ContractFamily.UNKNOWN
    with pytest.raises(InstrumentError, match="non-empty string"):
        _metadata(contract_type="")
    with pytest.raises(InstrumentError, match="tick_size"):
        _metadata(tick_size=Fraction(0))
    with pytest.raises(InstrumentError, match="lot_step"):
        _metadata(lot_step=Fraction(-1))
    with pytest.raises(InstrumentError, match="min_notional"):
        _metadata(min_notional=Fraction(-1))
    with pytest.raises(InstrumentError, match="multiplier"):
        _metadata(multiplier=0)
    with pytest.raises(InstrumentError, match="timezone-aware"):
        _metadata(onboard_date_utc=datetime(2024, 1, 1))
    with pytest.raises(InstrumentError, match="non-empty"):
        _metadata(symbol="")


def test_metadata_verdict_valid_and_missing_fields() -> None:
    verdict = metadata_verdict(_metadata(), DECISION)
    assert isinstance(verdict, MetadataVerdict)
    assert verdict.valid is True
    assert verdict.missing_fields == ()
    assert verdict.onboard_before_decision is True


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"base_asset": None}, ("base_asset",)),
        ({"quote_asset": ""}, ("quote_asset",)),
        ({"settlement_currency": None}, ("settlement_currency",)),
        ({"contract_type": None}, ("contract_type", "contract_type_perpetual")),
        ({"contract_type": "CURRENT_QUARTER"}, ("contract_type_perpetual",)),
        ({"tick_size": None}, ("tick_size",)),
        ({"lot_step": None}, ("lot_step",)),
    ],
)
def test_metadata_verdict_names_every_missing_field(
    overrides: dict[str, object], expected: tuple[str, ...]
) -> None:
    verdict = metadata_verdict(_metadata(**overrides), DECISION)
    assert verdict.valid is False
    assert verdict.missing_fields == expected


def test_metadata_verdict_onboard_and_quote_scope() -> None:
    late = metadata_verdict(_metadata(onboard_date_utc=DECISION), DECISION)
    assert late.valid is False
    assert late.onboard_before_decision is False
    assert late.missing_fields == ()  # a late onboard date is not a missing field

    out_of_scope = metadata_verdict(
        _metadata(quote_asset="USD1"), DECISION, in_scope_quote_assets=("USDT", "USDC", "BUSD")
    )
    assert out_of_scope.valid is False
    assert out_of_scope.missing_fields == (QUOTE_NOT_STABLECOIN_MARGINED,)
    assert QUOTE_NOT_STABLECOIN_MARGINED == "quote_asset_not_stablecoin_margined"

    in_scope = metadata_verdict(
        _metadata(quote_asset="USDC"), DECISION, in_scope_quote_assets=("USDT", "USDC", "BUSD")
    )
    assert in_scope.valid is True


def test_metadata_verdict_rejects_a_naive_decision() -> None:
    with pytest.raises(InstrumentError, match="timezone-aware"):
        metadata_verdict(_metadata(), datetime(2024, 1, 31))


def test_metadata_confidence_flags_are_statements() -> None:
    assert MetadataConfidence().current_spec_applied_to_history is True
    with pytest.raises(InstrumentError, match="must be True"):
        MetadataConfidence(current_spec_applied_to_history=False)  # type: ignore[arg-type]


# --- exchangeInfo parsing -----------------------------------------------------------------------
def _exchange_row(symbol: str = "PERP01USDT") -> dict[str, object]:
    return {
        "symbol": symbol,
        "baseAsset": "PERP01",
        "quoteAsset": "USDT",
        "marginAsset": "USDT",
        "contractType": "PERPETUAL",
        "status": "TRADING",
        "onboardDate": 1_697_191_200_000,
        "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": "0.010"},
            {"filterType": "LOT_SIZE", "stepSize": "1"},
            {"filterType": "MIN_NOTIONAL", "notional": "5"},
        ],
    }


def test_metadata_from_exchange_info_row() -> None:
    metadata = metadata_from_exchange_info_row(_exchange_row())
    assert metadata.symbol == "PERP01USDT"
    assert metadata.base_asset == "PERP01"
    assert metadata.quote_asset == "USDT"
    assert metadata.settlement_currency == "USDT"
    assert metadata.contract_type == PERPETUAL_CONTRACT_TYPE
    assert metadata.tick_size == Fraction("0.01")
    assert metadata.lot_step == Fraction(1)
    assert metadata.min_notional == Fraction(5)
    assert metadata.status == "TRADING"
    assert metadata.onboard_date_utc == datetime.fromtimestamp(1_697_191_200, tz=UTC)
    assert "current_only" in metadata.evidence_pointer


def test_metadata_from_exchange_info_row_partial() -> None:
    metadata = metadata_from_exchange_info_row({"symbol": "XUSDT"})
    assert metadata.base_asset is None
    assert metadata.tick_size is None
    assert metadata.onboard_date_utc is None
    assert metadata_verdict(metadata, DECISION).valid is False


@pytest.mark.parametrize(
    "row",
    [
        {},
        {"symbol": ""},
        {"symbol": "XUSDT", "filters": "nope"},
        {"symbol": "XUSDT", "filters": [42]},
        {"symbol": "XUSDT", "filters": [{"filterType": "PRICE_FILTER", "tickSize": "abc"}]},
        {"symbol": "XUSDT", "filters": [{"filterType": "LOT_SIZE", "stepSize": "1e"}]},
        {"symbol": "XUSDT", "filters": [{"filterType": "MIN_NOTIONAL", "notional": "x"}]},
        {"symbol": "XUSDT", "baseAsset": 5},
        {"symbol": "XUSDT", "quoteAsset": 5},
        {"symbol": "XUSDT", "marginAsset": 5},
        {"symbol": "XUSDT", "onboardDate": "2024-01-01"},
    ],
)
def test_metadata_from_exchange_info_row_rejections(row: dict[str, object]) -> None:
    with pytest.raises(InstrumentError):
        metadata_from_exchange_info_row(row)


# --- building a record --------------------------------------------------------------------------
def test_build_instrument_derives_identity_and_multiplier(
    frozen_lists: tuple[tuple[str, ...], tuple[str, ...]],
) -> None:
    stablecoins, patterns = frozen_lists
    metadata = _metadata(symbol="1000SHIBUSDT", base_asset=None, tick_size=Fraction("0.01"))
    record = build_instrument(
        "1000SHIBUSDT",
        metadata,
        stablecoin_list=stablecoins,
        leveraged_pattern_list=patterns,
        evidence_pointer="test",
    )
    assert isinstance(record, InstrumentRecord)
    assert record.instrument_id == f"{VENUE}:1000SHIBUSDT"
    assert record.base_asset == "1000SHIB"  # derived from the symbol when metadata lacks it
    assert record.multiplier == 1000
    assert record.archive_family == ArchiveFamily.PERPETUAL
    assert record.archive_family_reason is None
    assert record.effective_from_utc == ONBOARD
    assert record.effective_to_utc is None
    assert record.is_perpetual is True
    row = record.as_row()
    assert row["tick_size"] == "0.01"
    assert row["multiplier"] == 1000
    assert row["onboard_date_utc"] is not None


def test_build_instrument_without_metadata_fails_closed(
    frozen_lists: tuple[tuple[str, ...], tuple[str, ...]],
) -> None:
    stablecoins, patterns = frozen_lists
    record = build_instrument(
        "DEADUSDT_210625",
        None,
        stablecoin_list=stablecoins,
        leveraged_pattern_list=patterns,
        evidence_pointer="archive only",
    )
    assert record.archive_family == ArchiveFamily.DATED_DELIVERY
    assert record.archive_family_reason == NOT_PERPETUAL_DATED_DELIVERY
    assert record.contract_type is None
    assert record.tick_size is None
    assert record.onboard_date_utc is None
    verdict = metadata_verdict(_metadata_missing_base(record), DECISION)
    assert verdict.valid is False


def _metadata_missing_base(record: InstrumentRecord) -> SymbolMetadata:
    return SymbolMetadata(
        symbol=record.symbol,
        base_asset=record.base_asset,
        quote_asset=record.quote_asset,
        settlement_currency=record.settlement_currency,
        contract_type=record.contract_type,
        tick_size=record.tick_size,
        lot_step=record.lot_step,
        onboard_date_utc=record.onboard_date_utc,
        status=record.status,
    )


def test_build_instrument_rejects_a_contradicting_multiplier(
    frozen_lists: tuple[tuple[str, ...], tuple[str, ...]],
) -> None:
    stablecoins, patterns = frozen_lists
    metadata = _metadata(multiplier=1000)  # base PERP01 has no 1000X prefix
    with pytest.raises(InstrumentError, match="disagrees with the 1000X"):
        build_instrument(
            "PERP01USDT",
            metadata,
            stablecoin_list=stablecoins,
            leveraged_pattern_list=patterns,
            evidence_pointer="test",
        )


def test_instrument_record_validation(
    frozen_lists: tuple[tuple[str, ...], tuple[str, ...]],
) -> None:
    stablecoins, patterns = frozen_lists
    record = build_instrument(
        "PERP01USDT",
        _metadata(),
        stablecoin_list=stablecoins,
        leveraged_pattern_list=patterns,
        evidence_pointer="test",
    )
    with pytest.raises(InstrumentError, match="PD5 scheme"):
        InstrumentRecord(**{**_as_kwargs(record), "instrument_id": "other:PERP01USDT"})
    with pytest.raises(InstrumentError, match="venue"):
        InstrumentRecord(**{**_as_kwargs(record), "venue": "kraken"})
    with pytest.raises(InstrumentError, match="no family reason code"):
        InstrumentRecord(**{**_as_kwargs(record), "archive_family_reason": "oops"})
    with pytest.raises(InstrumentError, match="needs its reason code"):
        InstrumentRecord(
            **{
                **_as_kwargs(record),
                "archive_family": ArchiveFamily.SETTLED_ARTIFACT,
                "archive_family_reason": None,
            }
        )
    with pytest.raises(InstrumentError, match="multiplier"):
        InstrumentRecord(**{**_as_kwargs(record), "multiplier": 0})
    with pytest.raises(InstrumentError, match="overlap"):
        InstrumentRecord(
            **{
                **_as_kwargs(record),
                "effective_from_utc": ONBOARD,
                "effective_to_utc": ONBOARD,
            }
        )
    bad_pd7 = classify_pd7(
        "1000SHIB", "1000SHIBUSDT", stablecoin_list=stablecoins, leveraged_pattern_list=patterns
    )
    with pytest.raises(InstrumentError, match="PD7 multiplier"):
        InstrumentRecord(**{**_as_kwargs(record), "pd7": bad_pd7})


def _as_kwargs(record: InstrumentRecord) -> dict[str, object]:
    return {
        "instrument_id": record.instrument_id,
        "symbol": record.symbol,
        "venue": record.venue,
        "base_asset": record.base_asset,
        "quote_asset": record.quote_asset,
        "settlement_currency": record.settlement_currency,
        "contract_type": record.contract_type,
        "margin": record.margin,
        "multiplier": record.multiplier,
        "tick_size": record.tick_size,
        "lot_step": record.lot_step,
        "min_notional": record.min_notional,
        "status": record.status,
        "onboard_date_utc": record.onboard_date_utc,
        "effective_from_utc": record.effective_from_utc,
        "effective_to_utc": record.effective_to_utc,
        "archive_family": record.archive_family,
        "archive_family_reason": record.archive_family_reason,
        "contract_family": record.contract_family,
        "contract_family_reason": record.contract_family_reason,
        "evidence_pointer": record.evidence_pointer,
        "metadata_confidence": record.metadata_confidence,
        "pd7": record.pd7,
    }
