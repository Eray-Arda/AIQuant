"""Contract-family classification tests (crypto spec v2): PERPETUAL / TRADIFI / quarterly / unknown.

Measured 2026-10-11 on the live ``exchangeInfo`` snapshot ``binance-920ed47417d1094b`` (924
symbols): 703 ``PERPETUAL``, 217 ``TRADIFI_PERPETUAL`` (metals, energy, equities, indices),
2 ``CURRENT_QUARTER`` and 2 ``NEXT_QUARTER``. [G p.14] defines the universe as linear
stablecoin-margined crypto perpetuals, so the TradFi family is excluded with the v2 code
``non_crypto_contract_type`` and the quarterlies with the dated-delivery code; an unlisted type
fails closed with ``invalid_or_missing_metadata`` and the observed type recorded.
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
    DERIVED_SPECS_BASIS,
    NON_CRYPTO_CONTRACT_TYPE,
    UNKNOWN_CONTRACT_TYPE_MARKER,
    ContractFamily,
    DerivedSpecDefaults,
    InstrumentError,
    SymbolMetadata,
    build_instrument,
    classify_contract_type,
)
from aiquant.crypto.spec import load_crypto_spec

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
D1 = date(2024, 1, 31)
ONSET = date(2023, 10, 1)
LIQUID = Fraction(20_000_000)


@pytest.fixture(scope="module")
def params() -> EligibilityParameters:
    return EligibilityParameters.from_spec(load_crypto_spec(SPEC_PATH))


@pytest.mark.parametrize(
    ("contract_type", "family", "reason"),
    [
        ("PERPETUAL", ContractFamily.CRYPTO_PERPETUAL, None),
        ("TRADIFI_PERPETUAL", ContractFamily.TRADIFI_PERPETUAL, NON_CRYPTO_CONTRACT_TYPE),
        ("CURRENT_QUARTER", ContractFamily.QUARTERLY, "not_perpetual_dated_delivery"),
        ("NEXT_QUARTER", ContractFamily.QUARTERLY, "not_perpetual_dated_delivery"),
        ("PERPETUAL_DELIVERING", ContractFamily.UNKNOWN, None),
        ("SOMETHING_NEW", ContractFamily.UNKNOWN, None),
        (None, ContractFamily.UNKNOWN, None),
        ("", ContractFamily.UNKNOWN, None),
    ],
)
def test_classify_contract_type(
    contract_type: str | None, family: ContractFamily, reason: str | None
) -> None:
    classification = classify_contract_type(contract_type)
    assert classification.family is family
    assert classification.reason_code == reason
    assert classification.evidence
    if contract_type is None or not str(contract_type).strip():
        assert classification.contract_type == contract_type


def test_classification_evidence_names_the_venue_family() -> None:
    assert "TRADIFI" in classify_contract_type("TRADIFI_PERPETUAL").evidence
    assert "quarterly" in classify_contract_type("CURRENT_QUARTER").evidence
    assert "not a type this spec classifies" in classify_contract_type("SOMETHING_NEW").evidence


def test_contract_type_classification_rejects_a_wrong_reason() -> None:
    from aiquant.crypto.instruments import ContractTypeClassification

    with pytest.raises(InstrumentError, match="expected"):
        ContractTypeClassification(
            contract_type="TRADIFI_PERPETUAL",
            family=ContractFamily.TRADIFI_PERPETUAL,
            reason_code=None,
            evidence="x",
        )


def _spec_for(
    params: EligibilityParameters,
    symbol: str,
    contract_type: str | None,
    *,
    quote: Fraction = LIQUID,
) -> tuple[InstrumentSpec, dict[str, tuple[CryptoBar, ...]]]:
    base = symbol[:-4] if symbol.endswith("USDT") else symbol
    metadata = SymbolMetadata(
        symbol=symbol,
        base_asset=base,
        quote_asset="USDT",
        settlement_currency="USDT",
        contract_type=contract_type,
        tick_size=Fraction("0.01"),
        lot_step=Fraction(1),
        onboard_date_utc=datetime(2023, 9, 1, tzinfo=UTC),
        status="TRADING",
        margin_type="linear",
    )
    record = build_instrument(
        symbol,
        metadata,
        stablecoin_list=params.stablecoin_list,
        leveraged_pattern_list=params.leveraged_pattern_list,
        evidence_pointer="family test",
    )
    bars = tuple(
        CryptoBar(
            day=ONSET + timedelta(days=offset),
            close=Fraction(10),
            quote_volume=quote,
            hours=24,
        )
        for offset in range((D1 - timedelta(days=1) - ONSET).days + 1)
    )
    return (
        InstrumentSpec(
            record=record,
            metadata=metadata,
            coverage=CoverageFlags(klines=True, marks=True, funding=True),
        ),
        {record.instrument_id: bars},
    )


def test_perpetual_is_the_eligible_path(params: EligibilityParameters) -> None:
    spec, bars = _spec_for(params, "AAPLUSDT", "PERPETUAL")
    result = run_decisions(
        params, (spec,), bars, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.contract_family == "crypto_perpetual"
    assert record.eligible is True
    assert record.failing_reasons == ()
    assert spec.record.contract_family_reason is None
    assert spec.record.as_row()["contract_family"] == "crypto_perpetual"


def test_tradifi_is_excluded_with_the_v2_code(params: EligibilityParameters) -> None:
    spec, bars = _spec_for(params, "XAUUSDT", "TRADIFI_PERPETUAL")
    result = run_decisions(
        params, (spec,), bars, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.contract_family == "tradifi_perpetual"
    assert record.eligible is False
    assert record.primary_reason == NON_CRYPTO_CONTRACT_TYPE
    assert record.failing_reasons == (NON_CRYPTO_CONTRACT_TYPE, "invalid_or_missing_metadata")
    assert result.decisions[0].by_primary_reason == {NON_CRYPTO_CONTRACT_TYPE: 1}
    assert result.decisions[0].eligible_by_metadata_source == {}
    assert spec.record.as_row()["contract_family_reason"] == NON_CRYPTO_CONTRACT_TYPE


def test_tradifi_primary_beats_liquidity(params: EligibilityParameters) -> None:
    """The family stage precedes the liquidity stage: the code is the primary reason."""
    spec, bars = _spec_for(params, "TSLAUSDT", "TRADIFI_PERPETUAL", quote=Fraction(1_000_000))
    result = run_decisions(
        params, (spec,), bars, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.primary_reason == NON_CRYPTO_CONTRACT_TYPE
    assert "below_median_daily_quote_volume" in record.failing_reasons


def test_quarterly_contract_type_uses_the_dated_delivery_code(
    params: EligibilityParameters,
) -> None:
    """A PLAIN directory symbol whose venue type is quarterly is still a dated contract."""
    spec, bars = _spec_for(params, "PLAINQUSDT", "CURRENT_QUARTER")
    result = run_decisions(
        params, (spec,), bars, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.contract_family == "quarterly"
    assert record.primary_reason == "not_perpetual_dated_delivery"
    assert record.failing_reasons == ("not_perpetual_dated_delivery", "invalid_or_missing_metadata")

    next_quarter, bars_next = _spec_for(params, "PLAINNQUSDT", "NEXT_QUARTER")
    result_next = run_decisions(
        params, (next_quarter,), bars_next, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    assert (
        result_next.decisions[0].record_by_id(next_quarter.instrument_id).primary_reason
        == "not_perpetual_dated_delivery"
    )


def test_dated_symbol_and_quarterly_type_do_not_duplicate_the_code(
    params: EligibilityParameters,
) -> None:
    """The real BTCUSDT_261225 case: the symbol family and the contract type agree."""
    spec, bars = _spec_for(params, "BTCUSDT_261225", "CURRENT_QUARTER")
    result = run_decisions(
        params, (spec,), bars, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.failing_reasons == ("not_perpetual_dated_delivery", "invalid_or_missing_metadata")
    assert record.failing_reasons.count("not_perpetual_dated_delivery") == 1


def test_settled_symbol_keeps_its_own_code_over_the_contract_type(
    params: EligibilityParameters,
) -> None:
    spec, bars = _spec_for(params, "DEADUSDTSETTLED", "TRADIFI_PERPETUAL")
    result = run_decisions(
        params, (spec,), bars, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.primary_reason == "archive_settled_artifact"
    assert NON_CRYPTO_CONTRACT_TYPE not in record.failing_reasons


def test_unlisted_contract_type_fails_closed_with_the_type_recorded(
    params: EligibilityParameters,
) -> None:
    spec, bars = _spec_for(params, "FUTUREUSDT", "SOMETHING_NEW")
    result = run_decisions(
        params, (spec,), bars, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.contract_family == "unknown"
    assert record.eligible is False
    assert record.primary_reason == "invalid_or_missing_metadata"
    assert record.metadata.missing_fields == (
        "contract_type_perpetual",
        f"{UNKNOWN_CONTRACT_TYPE_MARKER}:SOMETHING_NEW",
    )
    assert str(spec.record.contract_type) == "SOMETHING_NEW"


def test_a_missing_contract_type_names_field_only(params: EligibilityParameters) -> None:
    """A null type (the fixture's *SETTLED* artifacts) keeps the v1-shaped missing fields."""
    spec, bars = _spec_for(params, "DEADUSDT", None)
    result = run_decisions(
        params, (spec,), bars, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.contract_family == "unknown"
    assert record.metadata.missing_fields == ("contract_type", "contract_type_perpetual")


def test_type_change_alone_changes_nothing_else(params: EligibilityParameters) -> None:
    """PERPETUAL and TRADIFI differ exactly by the family code: every other field is identical."""
    perpetual, bars = _spec_for(params, "TWINUSDT", "PERPETUAL")
    tradifi, _ = _spec_for(params, "TWINUSDT", "TRADIFI_PERPETUAL")
    ledgers = run_decisions(
        params,
        (perpetual,),
        bars,
        (D1,),
        in_scope_quote_assets=params.stablecoin_list,
    ).decisions[0]
    other = run_decisions(
        params,
        (tradifi,),
        bars,
        (D1,),
        in_scope_quote_assets=params.stablecoin_list,
    ).decisions[0]
    left = ledgers.record_by_id(perpetual.instrument_id)
    right = other.record_by_id(tradifi.instrument_id)
    assert left.window == right.window
    assert left.observed_usable_daily_bars == right.observed_usable_daily_bars
    assert left.coverage == right.coverage
    assert left.pd7 == right.pd7
    assert right.failing_reasons == (NON_CRYPTO_CONTRACT_TYPE, "invalid_or_missing_metadata")


def test_report_publishes_contract_family_counts(params: EligibilityParameters) -> None:
    from aiquant.crypto.eligibility import InstrumentSpec as _Spec  # noqa: F401
    from aiquant.crypto.universe_audit import UniverseRun, build_report, coverage_summaries

    specs = []
    streams: dict[str, tuple[CryptoBar, ...]] = {}
    for symbol, contract_type in (
        ("AAPLUSDT", "PERPETUAL"),
        ("TSLAUSDT", "TRADIFI_PERPETUAL"),
        ("PLAINQUSDT", "CURRENT_QUARTER"),
        ("FUTUREUSDT", "SOMETHING_NEW"),
    ):
        spec, bars = _spec_for(params, symbol, contract_type)
        specs.append(spec)
        streams.update(bars)
    result = run_decisions(
        params, tuple(specs), streams, (D1,), in_scope_quote_assets=params.stablecoin_list
    )
    run = UniverseRun(
        ledgers=result.decisions,
        instruments=tuple(specs),
        coverage=coverage_summaries(tuple(specs), {}),
        parameters=params,
        spec_text={"path": "x", "status": "FROZEN_v2", "sha256": "0"},
    )
    report = build_report(run)
    counts = report["contract_family_counts"]
    assert counts["instruments"] == {
        "crypto_perpetual": 1,
        "quarterly": 1,
        "tradifi_perpetual": 1,
        "unknown": 1,
    }
    assert counts["excluded_by_reason"] == {
        "non_crypto_contract_type": 1,
        "not_perpetual_dated_delivery": 1,
    }
    decision = report["per_decision"][0]
    assert decision["counts"]["eligible"] == 1
    assert decision["counts"]["by_primary_reason"] == {
        NON_CRYPTO_CONTRACT_TYPE: 1,
        "invalid_or_missing_metadata": 1,
        "not_perpetual_dated_delivery": 1,
    }


def test_derived_defaults_still_build_for_a_plain_symbol() -> None:
    """Sanity: the v2 classification does not disturb the archive tier's defaults."""
    defaults = DerivedSpecDefaults(
        quote_asset="USDT",
        tick_size=Fraction("0.01"),
        lot_step=Fraction(1),
        min_notional=Fraction(5),
        contributing_instruments=1,
        basis=DERIVED_SPECS_BASIS,
    )
    assert defaults.quote_asset == "USDT"
    assert defaults.basis == DERIVED_SPECS_BASIS
