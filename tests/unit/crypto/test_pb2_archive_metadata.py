"""Two-tier metadata tests (PB2 follow-up): archive-derived records for delisted instruments.

[G p.14]: "Today's exchange-info response is useful for current specifications but cannot prove
the past universe" and "do not exclude an instrument retrospectively if it later failed". The
archive tier keeps a delisted contract in the reconstructed universe with flagged, conservative
derived specifications instead of excluding it as a survivor.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.crypto.eligibility import (
    CoverageFlags,
    CryptoBar,
    EligibilityParameters,
    InstrumentSpec,
    run_decisions,
)
from aiquant.crypto.instruments import (
    DERIVED_DEFAULTS_UNAVAILABLE,
    DERIVED_SPECS_BASIS,
    QUOTE_NOT_STABLECOIN_MARGINED,
    DerivedSpecDefaults,
    InstrumentError,
    MetadataConfidence,
    MetadataSource,
    SymbolMetadata,
    archive_derived_metadata,
    build_instrument,
    metadata_verdict,
    same_quote_defaults,
    settlement_currency_for_quote,
)
from aiquant.crypto.spec import load_crypto_spec

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
DECISION = datetime(2024, 1, 31, tzinfo=UTC)
ONSET = date(2023, 10, 1)


@pytest.fixture(scope="module")
def params() -> EligibilityParameters:
    return EligibilityParameters.from_spec(load_crypto_spec(SPEC_PATH))


def _current(
    symbol: str,
    *,
    quote: str = "USDT",
    tick: str = "0.01",
    lot: str = "1",
    min_notional: str | None = "5",
    settlement: str = "USDT",
) -> SymbolMetadata:
    return SymbolMetadata(
        symbol=symbol,
        base_asset=symbol[:-4],
        quote_asset=quote,
        settlement_currency=settlement,
        contract_type="PERPETUAL",
        tick_size=Fraction(tick),
        lot_step=Fraction(lot),
        onboard_date_utc=datetime(2023, 1, 1, tzinfo=UTC),
        status="TRADING",
        margin_type="linear",
        min_notional=Fraction(min_notional) if min_notional is not None else None,
    )


# --- same-quote derived defaults -----------------------------------------------------------------
def test_same_quote_defaults_take_the_maxima() -> None:
    current = [
        _current("AAAUSDT", tick="0.01", lot="1", min_notional="5"),
        _current("BBBUSDT", tick="0.1", lot="10", min_notional="20"),
        _current("CCCUSDC", quote="USDC", tick="0.001", lot="0.1", min_notional="5"),
    ]
    defaults = same_quote_defaults(current, "USDT")
    assert defaults is not None
    assert defaults.quote_asset == "USDT"
    assert defaults.tick_size == Fraction("0.1")  # coarsest tick
    assert defaults.lot_step == Fraction(10)  # coarsest lot step
    assert defaults.min_notional == Fraction(20)  # largest minimum notional
    assert defaults.contributing_instruments == 2
    assert defaults.basis == DERIVED_SPECS_BASIS
    assert "execution-conservative" in defaults.basis


def test_same_quote_defaults_without_a_min_notional() -> None:
    current = [_current("AAAUSDT", min_notional=None)]
    defaults = same_quote_defaults(current, "USDT")
    assert defaults is not None
    assert defaults.min_notional is None
    assert defaults.contributing_instruments == 1


def test_same_quote_defaults_unavailable() -> None:
    assert same_quote_defaults([_current("AAAUSDT")], "USDC") is None
    incomplete = [
        SymbolMetadata(
            symbol="AAAUSDT",
            base_asset="AAA",
            quote_asset="USDT",
            settlement_currency="USDT",
            contract_type="PERPETUAL",
            tick_size=None,
            lot_step=None,
            onboard_date_utc=None,
            status=None,
        )
    ]
    assert same_quote_defaults(incomplete, "USDT") is None


def test_same_quote_defaults_rejections() -> None:
    with pytest.raises(InstrumentError, match="non-empty string"):
        same_quote_defaults([], "")
    with pytest.raises(InstrumentError, match="basis note"):
        DerivedSpecDefaults(
            quote_asset="USDT",
            tick_size=Fraction("0.01"),
            lot_step=Fraction(1),
            min_notional=None,
            contributing_instruments=1,
            basis="made up",
        )
    with pytest.raises(InstrumentError, match="quote asset it was derived from"):
        DerivedSpecDefaults(
            quote_asset="",
            tick_size=Fraction("0.01"),
            lot_step=Fraction(1),
            min_notional=None,
            contributing_instruments=1,
            basis=DERIVED_SPECS_BASIS,
        )
    with pytest.raises(InstrumentError, match="positive Fraction"):
        DerivedSpecDefaults(
            quote_asset="USDT",
            tick_size=Fraction(0),
            lot_step=Fraction(1),
            min_notional=None,
            contributing_instruments=1,
            basis=DERIVED_SPECS_BASIS,
        )
    with pytest.raises(InstrumentError, match="non-negative Fraction"):
        DerivedSpecDefaults(
            quote_asset="USDT",
            tick_size=Fraction("0.01"),
            lot_step=Fraction(1),
            min_notional=Fraction(-1),
            contributing_instruments=1,
            basis=DERIVED_SPECS_BASIS,
        )
    with pytest.raises(InstrumentError, match="at least one contributing"):
        DerivedSpecDefaults(
            quote_asset="USDT",
            tick_size=Fraction("0.01"),
            lot_step=Fraction(1),
            min_notional=None,
            contributing_instruments=0,
            basis=DERIVED_SPECS_BASIS,
        )


def test_settlement_currency_for_quote() -> None:
    current = [_current("AAAUSDT"), _current("BBBUSDT")]
    assert settlement_currency_for_quote(current, "USDT") == "USDT"
    assert settlement_currency_for_quote(current, "USDC") is None
    mixed = [_current("AAAUSDT", settlement="USDT"), _current("BBBUSDT", settlement="USDC")]
    assert settlement_currency_for_quote(mixed, "USDT") is None
    with pytest.raises(InstrumentError, match="non-empty string"):
        settlement_currency_for_quote(current, "")


# --- archive-derived metadata --------------------------------------------------------------------
def test_archive_derived_metadata_identity_and_flags() -> None:
    defaults = same_quote_defaults([_current("AAAUSDT", tick="0.1", lot="10")], "USDT")
    assert defaults is not None
    metadata = archive_derived_metadata(
        "DEADUSDT",
        first_bar_day=date(2021, 1, 5),
        defaults=defaults,
        settlement_currency="USDT",
    )
    assert metadata.metadata_source is MetadataSource.ARCHIVE_DERIVED
    assert metadata.base_asset == "DEAD"
    assert metadata.quote_asset == "USDT"
    assert metadata.contract_type == "PERPETUAL"  # the PD25 classification is the evidence
    assert metadata.onboard_date_utc == datetime(2021, 1, 5, tzinfo=UTC)
    assert metadata.tick_size == Fraction("0.1")
    assert metadata.lot_step == Fraction(10)
    assert metadata.min_notional == Fraction(5)

    record = build_instrument(
        "DEADUSDT",
        metadata,
        stablecoin_list=("USDT", "USDC", "BUSD"),
        leveraged_pattern_list=("*UPUSDT",),
        evidence_pointer="archive only",
    )
    confidence = record.metadata_confidence
    assert confidence.source is MetadataSource.ARCHIVE_DERIVED
    assert confidence.current_spec_applied_to_history is False
    assert confidence.derived_spec_defaults is True
    assert confidence.derived_spec_note == DERIVED_SPECS_BASIS
    assert confidence.first_archived_bar_is_observed_history_not_listing_time is True
    assert confidence.last_archived_bar_is_not_an_announced_delisting is True
    row = record.as_row()
    assert row["metadata_source"] == "archive_derived"
    assert row["derived_spec_defaults"] is True


def test_archive_derived_without_defaults_fails_closed() -> None:
    metadata = archive_derived_metadata(
        "DEADUSDC",
        first_bar_day=date(2021, 1, 5),
        defaults=None,
        settlement_currency=None,
    )
    assert metadata.derived_defaults is None
    record = build_instrument(
        "DEADUSDC",
        metadata,
        stablecoin_list=("USDT",),
        leveraged_pattern_list=("*UPUSDT",),
        evidence_pointer="archive only",
    )
    assert record.metadata_confidence.derived_spec_defaults is True
    verdict = metadata_verdict(metadata, DECISION, in_scope_quote_assets=("USDT",))
    assert verdict.valid is False
    assert DERIVED_DEFAULTS_UNAVAILABLE in verdict.missing_fields
    assert "settlement_currency" in verdict.missing_fields
    assert QUOTE_NOT_STABLECOIN_MARGINED in verdict.missing_fields


def test_archive_derived_metadata_rejections() -> None:
    with pytest.raises(InstrumentError, match="date, not a datetime"):
        archive_derived_metadata(
            "DEADUSDT", first_bar_day=datetime(2021, 1, 5), defaults=None, settlement_currency=None
        )
    with pytest.raises(InstrumentError, match="symbol"):
        archive_derived_metadata(
            "", first_bar_day=date(2021, 1, 5), defaults=None, settlement_currency=None
        )


def test_archive_derived_symbol_metadata_validation() -> None:
    defaults = same_quote_defaults([_current("AAAUSDT")], "USDT")
    assert defaults is not None
    # a current-tier record cannot carry derived defaults
    with pytest.raises(InstrumentError, match="no derived defaults"):
        SymbolMetadata(
            symbol="AAAUSDT",
            base_asset="AAA",
            quote_asset="USDT",
            settlement_currency="USDT",
            contract_type="PERPETUAL",
            tick_size=Fraction("0.01"),
            lot_step=Fraction(1),
            onboard_date_utc=None,
            status=None,
            derived_defaults=defaults,
        )
    # an archive-derived record's specs must BE its derived defaults
    with pytest.raises(InstrumentError, match="must be its derived defaults"):
        SymbolMetadata(
            symbol="DEADUSDT",
            base_asset="DEAD",
            quote_asset="USDT",
            settlement_currency="USDT",
            contract_type="PERPETUAL",
            tick_size=Fraction("0.5"),
            lot_step=Fraction(999),
            onboard_date_utc=None,
            status=None,
            metadata_source=MetadataSource.ARCHIVE_DERIVED,
            derived_defaults=defaults,
        )
    with pytest.raises(InstrumentError, match="minimum notional"):
        SymbolMetadata(
            symbol="DEADUSDT",
            base_asset="DEAD",
            quote_asset="USDT",
            settlement_currency="USDT",
            contract_type="PERPETUAL",
            tick_size=Fraction("0.01"),
            lot_step=Fraction(1),
            onboard_date_utc=None,
            status=None,
            metadata_source=MetadataSource.ARCHIVE_DERIVED,
            derived_defaults=defaults,
        )
    with pytest.raises(InstrumentError, match="minimum notional"):
        SymbolMetadata(
            symbol="DEADUSDT",
            base_asset="DEAD",
            quote_asset="USDT",
            settlement_currency="USDT",
            contract_type="PERPETUAL",
            tick_size=Fraction("0.01"),
            lot_step=Fraction(1),
            min_notional=Fraction(999),
            onboard_date_utc=None,
            status=None,
            metadata_source=MetadataSource.ARCHIVE_DERIVED,
            derived_defaults=defaults,
        )


def test_metadata_confidence_two_tier_validation() -> None:
    with pytest.raises(InstrumentError, match="must be True"):
        MetadataConfidence(current_spec_applied_to_history=False)
    with pytest.raises(InstrumentError, match="must be False"):
        MetadataConfidence(
            source=MetadataSource.ARCHIVE_DERIVED,
            derived_spec_defaults=True,
            derived_spec_note="x",
        )
    with pytest.raises(InstrumentError, match="conservative derived specs"):
        MetadataConfidence(
            source=MetadataSource.ARCHIVE_DERIVED, current_spec_applied_to_history=False
        )
    with pytest.raises(InstrumentError, match="belong to the archive_derived tier"):
        MetadataConfidence(derived_spec_defaults=True, derived_spec_note="x")
    ok = MetadataConfidence(
        source=MetadataSource.ARCHIVE_DERIVED,
        current_spec_applied_to_history=False,
        derived_spec_defaults=True,
        derived_spec_note=DERIVED_SPECS_BASIS,
    )
    assert ok.derived_spec_defaults is True


def test_archive_derived_verdict_is_valid_when_complete() -> None:
    defaults = same_quote_defaults([_current("AAAUSDT")], "USDT")
    metadata = archive_derived_metadata(
        "DEADUSDT",
        first_bar_day=date(2021, 1, 5),
        defaults=defaults,
        settlement_currency="USDT",
    )
    verdict = metadata_verdict(metadata, DECISION, in_scope_quote_assets=("USDT", "USDC", "BUSD"))
    assert verdict.valid is True
    assert verdict.missing_fields == ()
    assert verdict.onboard_before_decision is True
    # a decision before the first archived bar still fails the onboard condition
    early = metadata_verdict(
        metadata, datetime(2020, 1, 1, tzinfo=UTC), in_scope_quote_assets=("USDT",)
    )
    assert early.valid is False
    assert early.missing_fields == ()


# --- eligibility integration ---------------------------------------------------------------------
def _archive_derived_spec(
    params: EligibilityParameters, symbol: str = "DEADUSDT", *, defaults_quote: str = "USDT"
) -> InstrumentSpec:
    current = [_current("AAAUSDT", tick="0.1", lot="10", min_notional="20")]
    metadata = archive_derived_metadata(
        symbol,
        first_bar_day=ONSET,
        defaults=same_quote_defaults(current, defaults_quote),
        settlement_currency=settlement_currency_for_quote(current, defaults_quote),
    )
    record = build_instrument(
        symbol,
        metadata,
        stablecoin_list=params.stablecoin_list,
        leveraged_pattern_list=params.leveraged_pattern_list,
        evidence_pointer="archive tier",
    )
    return InstrumentSpec(
        record=record,
        metadata=metadata,
        coverage=CoverageFlags(klines=True, marks=True, funding=True),
    )


def test_archive_derived_instrument_is_eligible_and_split(
    params: EligibilityParameters,
) -> None:
    spec = _archive_derived_spec(params)
    bars = tuple(
        CryptoBar(
            day=ONSET + timedelta(days=offset),
            close=Fraction(10),
            quote_volume=Fraction(20_000_000),
            hours=24,
        )
        for offset in range((date(2024, 1, 31) - ONSET).days + 1)
    )
    result = run_decisions(
        params,
        (spec,),
        {spec.instrument_id: bars},
        (date(2024, 1, 31), date(2024, 2, 1)),
        in_scope_quote_assets=params.stablecoin_list,
    )
    for ledger in result.decisions:
        record = ledger.record_by_id(spec.instrument_id)
        assert record.eligible is True
        assert record.metadata_source == "archive_derived"
        assert record.lagged_liquidity_rank == 1
        assert ledger.eligible_by_metadata_source == {"archive_derived": (spec.instrument_id,)}
        assert ledger.excluded_count == 0


def test_archive_derived_family_rules_are_unchanged(params: EligibilityParameters) -> None:
    """A dated-delivery / *SETTLED* symbol stays out even with archive-derived metadata."""
    for symbol in ("DEADUSDT_210625", "DEADUSDTSETTLED"):
        spec = _archive_derived_spec(params, symbol)
        bars = tuple(
            CryptoBar(
                day=ONSET + timedelta(days=offset),
                close=Fraction(10),
                quote_volume=Fraction(20_000_000),
                hours=24,
            )
            for offset in range((date(2024, 1, 30) - ONSET).days + 1)
        )
        result = run_decisions(
            params,
            (spec,),
            {spec.instrument_id: bars},
            (date(2024, 1, 31),),
            in_scope_quote_assets=params.stablecoin_list,
        )
        record = result.decisions[0].record_by_id(spec.instrument_id)
        assert record.eligible is False
        assert record.primary_reason in {
            "not_perpetual_dated_delivery",
            "archive_settled_artifact",
        }
        assert result.decisions[0].eligible_by_metadata_source == {}


def test_archive_derived_quote_out_of_list_excluded(params: EligibilityParameters) -> None:
    spec = _archive_derived_spec(params, "DEADUSDT", defaults_quote="USDT")
    # the instrument is quoted in USDT but the run's in-scope list excludes it
    bars = tuple(
        CryptoBar(
            day=ONSET + timedelta(days=offset),
            close=Fraction(10),
            quote_volume=Fraction(20_000_000),
            hours=24,
        )
        for offset in range((date(2024, 1, 30) - ONSET).days + 1)
    )
    result = run_decisions(
        params,
        (spec,),
        {spec.instrument_id: bars},
        (date(2024, 1, 31),),
        in_scope_quote_assets=("USDC",),
    )
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.eligible is False
    assert record.primary_reason == "invalid_or_missing_metadata"
    assert record.metadata.missing_fields == (QUOTE_NOT_STABLECOIN_MARGINED,)


def test_eligible_split_must_partition(params: EligibilityParameters) -> None:
    import dataclasses

    spec = _archive_derived_spec(params)
    bars = tuple(
        CryptoBar(
            day=ONSET + timedelta(days=offset),
            close=Fraction(10),
            quote_volume=Fraction(20_000_000),
            hours=24,
        )
        for offset in range((date(2024, 1, 30) - ONSET).days + 1)
    )
    ledger = run_decisions(
        params,
        (spec,),
        {spec.instrument_id: bars},
        (date(2024, 1, 31),),
        in_scope_quote_assets=params.stablecoin_list,
    ).decisions[0]
    with pytest.raises(Exception, match="partition"):
        dataclasses.replace(ledger, eligible_by_metadata_source={})


def test_spec_carries_the_two_tier_rule() -> None:
    """The DRAFT spec states the two-tier rule (PB2 follow-up; the controller freezes it)."""
    spec = load_crypto_spec(SPEC_PATH)
    value = str(spec.value("eligibility.delisted_instrument_metadata_two_tier"))
    assert "archive_derived" in value
    assert "RETAINED" in value
    assert "derived_defaults_unavailable" in value
    assert "first archived bar" in value
    assert "invalid_or_missing_metadata is kept only" in value
    tree = spec.tree["eligibility"]
    assert "PB2 follow-up" in tree["delisted_instrument_metadata_two_tier"]["source"]
    assert "D-row pending" in tree["delisted_instrument_metadata_two_tier"]["source"]
    assert "Two-tier metadata" in tree["valid_instrument_metadata_fields"]["note"]
    assert "CURRENT tier" in tree["missing_metadata_field_action"]["note"]
    # the values the fixture binds to are unchanged
    assert spec.value("eligibility.valid_instrument_metadata_fields") == [
        "base",
        "quote",
        "settlement_currency",
        "contract_type_perpetual",
        "multiplier",
        "tick_size",
        "lot_step",
        "onboard_date_before_the_decision",
    ]
    assert spec.value("eligibility.missing_metadata_field_action") == (
        "exclude_with_a_reason_code_never_defaulted"
    )
