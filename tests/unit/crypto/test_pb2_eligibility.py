"""Unit tests for the PB2 frozen starter eligibility rule (``aiquant.crypto.eligibility``).

Every rejection path and every branch of the rule is exercised on synthetic worlds built here:
the D86 availability rule, the PD23 usable/stale bar, PD4 medians, the window state machine, the
PD5 ranking and tie-break, the frozen attribution order, the cut, PD14 v2 excluded notional and
the not-computable series, PD15 turnover, PD17 stops, PD22 skips, the min-20 suspension, the
[G p.27] rank invariance (including a later-listed instrument) and the marked book.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.crypto.eligibility import (
    ATTRIBUTION_STAGES,
    COVERAGE_MISSING_CODE,
    EXCLUDED_ARCHIVE_FAMILY,
    PRE_LISTING_OR_INCOMPLETE_WINDOW,
    STAGE_CODES,
    BarWindow,
    CoverageFlags,
    CryptoBar,
    DecisionLedger,
    EligibilityEngine,
    EligibilityInputError,
    EligibilityParameters,
    InstrumentSpec,
    Position,
    UniverseResult,
    day_close_time_ms,
    day_is_available,
    is_available,
    liquidity_window_days,
    mark_book,
    median_of_slots,
    run_decisions,
)
from aiquant.crypto.instruments import (
    ArchiveFamily,
    SymbolMetadata,
    build_instrument,
    split_base_quote,
)
from aiquant.crypto.spec import load_crypto_spec

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
D1 = date(2024, 1, 31)
D2 = date(2024, 2, 1)
D3 = date(2024, 2, 2)
ONSET = date(2023, 10, 1)
LIQUID = Fraction(20_000_000)


@pytest.fixture(scope="module")
def params() -> EligibilityParameters:
    return EligibilityParameters.from_spec(load_crypto_spec(SPEC_PATH))


def _metadata(
    symbol: str,
    *,
    contract_type: str | None = "PERPETUAL",
    quote: str = "USDT",
    lot_step: Fraction | None = Fraction(1),
    onboard: datetime | None = datetime(2023, 9, 1, tzinfo=UTC),
    status: str = "TRADING",
) -> SymbolMetadata:
    base, derived_quote = split_base_quote(symbol)
    return SymbolMetadata(
        symbol=symbol,
        base_asset=base,
        quote_asset=quote or derived_quote,
        settlement_currency="USDT",
        contract_type=contract_type,
        tick_size=Fraction("0.01"),
        lot_step=lot_step,
        onboard_date_utc=onboard,
        status=status,
        margin_type="linear",
    )


def run(
    params: EligibilityParameters,
    specs: tuple[InstrumentSpec, ...],
    streams: dict[str, tuple[CryptoBar, ...]],
    decisions: tuple[date, ...],
    **kwargs: object,
) -> UniverseResult:
    """``run_decisions`` with the bar streams clipped to the last decision's cutoff.

    The production driver refuses a bar after the last decision's cutoff (it could not influence
    any decision and silently ignoring it would hide a caller mistake); the unit worlds here feed
    long streams, so this helper clips them explicitly.
    """
    horizon = decisions[-1] - timedelta(days=1)
    clipped = {
        key: tuple(bar for bar in value if bar.day <= horizon) for key, value in streams.items()
    }
    return run_decisions(
        params, specs, clipped, decisions, in_scope_quote_assets=params.stablecoin_list, **kwargs
    )


def spec_for(
    symbol: str,
    params: EligibilityParameters,
    *,
    coverage: CoverageFlags | None = None,
    metadata: SymbolMetadata | None = None,
) -> InstrumentSpec:
    metadata = metadata if metadata is not None else _metadata(symbol)
    record = build_instrument(
        symbol,
        metadata,
        stablecoin_list=params.stablecoin_list,
        leveraged_pattern_list=params.leveraged_pattern_list,
        evidence_pointer="unit test",
    )
    return InstrumentSpec(
        record=record,
        metadata=metadata,
        coverage=coverage or CoverageFlags(klines=True, marks=True, funding=True),
    )


def bars(
    start: date,
    end: date,
    *,
    quote_volume: Fraction = LIQUID,
    close: Fraction = Fraction(100),
    hours: int = 24,
) -> tuple[CryptoBar, ...]:
    """Daily bars for every day in ``[start, end]`` (day-ascending)."""
    out: list[CryptoBar] = []
    day = start
    while day <= end:
        out.append(CryptoBar(day=day, close=close, quote_volume=quote_volume, hours=hours))
        day += timedelta(days=1)
    return tuple(out)


def single_world(
    params: EligibilityParameters,
    *,
    symbol: str = "AAAUSDT",
    start: date = ONSET,
    end: date | None = None,
    decisions: tuple[date, ...] = (D1, D2, D3),
    quote_volume: Fraction = LIQUID,
    close: Fraction = Fraction(100),
    hours: int = 24,
    **spec_kwargs: object,
) -> tuple[UniverseResult, InstrumentSpec]:
    spec = spec_for(symbol, params, **spec_kwargs)  # type: ignore[arg-type]
    stop = end if end is not None else decisions[-1] - timedelta(days=1)
    result = run(
        params,
        (spec,),
        {
            spec.instrument_id: bars(
                start, stop, quote_volume=quote_volume, close=close, hours=hours
            )
        },
        decisions,
    )
    return result, spec


# --- availability (D86) -------------------------------------------------------------------------
def test_is_available_is_strict() -> None:
    assert is_available(1_706_659_199_999, 1_706_659_200_000) is True
    assert is_available(1_706_659_200_000, 1_706_659_200_000) is False
    assert is_available(1_706_659_200_001, 1_706_659_200_000) is False
    with pytest.raises(EligibilityInputError, match="integers"):
        is_available(True, 1)  # type: ignore[arg-type]


def test_day_availability() -> None:
    assert day_close_time_ms(date(2024, 1, 30)) == 1_706_659_199_999
    assert day_is_available(date(2024, 1, 30), 1_706_659_200_000) is True
    assert day_is_available(date(2024, 1, 31), 1_706_659_200_000) is False
    with pytest.raises(EligibilityInputError, match="date, not a datetime"):
        day_close_time_ms(datetime(2024, 1, 30))  # type: ignore[arg-type]


# --- the bar ------------------------------------------------------------------------------------
def test_crypto_bar_usable_and_stale() -> None:
    usable = CryptoBar(day=D1, close=Fraction(1), quote_volume=Fraction(5), hours=24)
    assert usable.is_usable is True
    assert usable.stale_reason is None
    zero = CryptoBar(day=D1, close=Fraction(1), quote_volume=Fraction(0), hours=24)
    assert zero.is_usable is True  # PD23: a zero-volume day is usable...
    assert zero.stale_reason == "no_trade"  # ...and stale with reason no_trade
    partial = CryptoBar(day=D1, close=Fraction(1), quote_volume=Fraction(5), hours=23)
    assert partial.is_usable is False
    assert partial.stale_reason is None
    zero_close = CryptoBar(day=D1, close=Fraction(0), quote_volume=Fraction(5), hours=24)
    assert zero_close.is_usable is False


@pytest.mark.parametrize(
    "kwargs",
    [
        {"hours": 0},
        {"hours": 25},
        {"hours": True},
        {"close": Fraction(-1)},
        {"quote_volume": Fraction(-1)},
        {"close": 1.0},
        {"day": datetime(2024, 1, 31)},  # type: ignore[dict-item]
    ],
)
def test_crypto_bar_rejections(kwargs: dict[str, object]) -> None:
    values: dict[str, object] = {
        "day": D1,
        "close": Fraction(1),
        "quote_volume": Fraction(1),
        "hours": 24,
    }
    values.update(kwargs)
    with pytest.raises(EligibilityInputError):
        CryptoBar(**values)  # type: ignore[arg-type]


# --- medians and windows ------------------------------------------------------------------------
def test_median_of_slots() -> None:
    assert median_of_slots([Fraction(1)]) == 1
    assert median_of_slots([Fraction(3), Fraction(1), Fraction(2)]) == 2
    assert median_of_slots([Fraction(1), Fraction(2), Fraction(3), Fraction(4)]) == Fraction(5, 2)
    assert median_of_slots([Fraction(i) for i in range(1, 30)]) == 15
    assert median_of_slots([Fraction(i) for i in range(1, 31)]) == Fraction(31, 2)
    assert median_of_slots([Fraction(i) for i in range(1, 32)]) == 16
    with pytest.raises(EligibilityInputError, match="at least one"):
        median_of_slots([])


def test_liquidity_window_days() -> None:
    window = liquidity_window_days(3, D1)
    assert window == (date(2024, 1, 29), date(2024, 1, 30), D1)
    with pytest.raises(EligibilityInputError, match="positive integer"):
        liquidity_window_days(0, D1)


def test_bar_window_rejections() -> None:
    with pytest.raises(EligibilityInputError, match="positive integer"):
        BarWindow(0)
    window = BarWindow(3)
    window.observe(date(2024, 1, 29), CryptoBar(date(2024, 1, 29), Fraction(1), Fraction(1), 24))
    with pytest.raises(EligibilityInputError, match="ascending"):
        window.observe(
            date(2024, 1, 29), CryptoBar(date(2024, 1, 29), Fraction(1), Fraction(1), 24)
        )
    with pytest.raises(EligibilityInputError, match="carries day"):
        window.observe(
            date(2024, 1, 30), CryptoBar(date(2024, 1, 29), Fraction(1), Fraction(1), 24)
        )
    with pytest.raises(EligibilityInputError, match="unknown missing reason"):
        window.observe_absent(date(2024, 1, 30), "nonsense")
    with pytest.raises(EligibilityInputError, match="date, not a datetime"):
        window.observe_absent(datetime(2024, 1, 30), "outage")  # type: ignore[arg-type]


def test_bar_window_state_and_counters() -> None:
    window = BarWindow(3)
    window.observe(date(2024, 1, 28), CryptoBar(date(2024, 1, 28), Fraction(7), Fraction(5), 24))
    window.observe(date(2024, 1, 29), CryptoBar(date(2024, 1, 29), Fraction(7), Fraction(5), 23))
    window.observe_absent(date(2024, 1, 30), "outage")
    facts = window.at_decision(date(2024, 1, 30))
    assert facts.first_day == date(2024, 1, 28)
    assert facts.usable_slots == 1
    assert facts.complete is False
    assert facts.median is None
    assert window.rows == 2
    assert window.usable_days == 1
    assert window.unusable_days == 1
    assert window.absent_days_by_reason == {"outage": 1}
    assert window.first_bar_day == date(2024, 1, 28)
    assert window.last_observed_day == date(2024, 1, 30)
    assert window.last_usable_close(date(2024, 1, 30)) == (date(2024, 1, 28), Fraction(7))
    assert window.last_usable_close(date(2024, 1, 27)) is None
    with pytest.raises(EligibilityInputError, match="cutoff precedes"):
        window.at_decision(date(2024, 1, 29))


def test_bar_window_fills_interior_gaps_as_unknown() -> None:
    window = BarWindow(30)
    window.observe(date(2024, 1, 1), CryptoBar(date(2024, 1, 1), Fraction(1), Fraction(1), 24))
    window.observe(date(2024, 1, 4), CryptoBar(date(2024, 1, 4), Fraction(1), Fraction(1), 24))
    assert window.absent_days_by_reason == {"unknown": 2}
    facts = window.at_decision(date(2024, 1, 30))
    assert facts.usable_slots == 2
    assert facts.first_day == date(2024, 1, 1)


def test_bar_window_empty_history() -> None:
    window = BarWindow(30)
    facts = window.at_decision(D1 - timedelta(days=1))
    assert facts.usable_slots == 0
    assert facts.complete is False
    assert facts.median is None
    assert window.first_bar_day is None


def test_bar_window_complete_window_gives_the_pd4_median() -> None:
    window = BarWindow(30)
    for offset, volume in enumerate([Fraction(2), Fraction(4)] + [Fraction(3)] * 28):
        day = date(2023, 11, 1) + timedelta(days=offset)
        window.observe(day, CryptoBar(day, Fraction(1), volume, 24))
    facts = window.at_decision(date(2023, 11, 30))
    assert facts.complete is True
    assert facts.usable_slots == 30
    assert facts.median == 3


# --- parameters ---------------------------------------------------------------------------------
def test_parameters_from_spec(params: EligibilityParameters) -> None:
    assert params.min_observed_days == 90
    assert params.liquidity_window_days == 30
    assert params.median_daily_quote_volume_min == 10_000_000
    assert params.max_contracts == 50
    assert params.min_qualifying_contracts == 20
    assert params.trend_warmup_closes == 91
    assert params.xsmom_warmup_closes == 31
    assert params.stablecoin_list[0] == "USDT"
    assert params.leveraged_pattern_list[:4] == ("*UPUSDT", "*DOWNUSDT", "*BULLUSDT", "*BEARUSDT")


@pytest.mark.parametrize(
    "overrides",
    [
        {"min_observed_days": 0},
        {"liquidity_window_days": 0},
        {"max_contracts": 0},
        {"min_qualifying_contracts": 0},
        {"median_daily_quote_volume_min": Fraction(-1)},
        {"stablecoin_list": ()},
        {"leveraged_pattern_list": ()},
    ],
)
def test_parameters_rejections(overrides: dict[str, object]) -> None:
    values: dict[str, object] = {
        "min_observed_days": 90,
        "liquidity_window_days": 30,
        "median_daily_quote_volume_min": Fraction(10_000_000),
        "max_contracts": 50,
        "min_qualifying_contracts": 20,
        "trend_warmup_closes": 91,
        "xsmom_warmup_closes": 31,
        "stablecoin_list": ("USDT",),
        "leveraged_pattern_list": ("*UPUSDT",),
    }
    values.update(overrides)
    with pytest.raises(EligibilityInputError):
        EligibilityParameters(**values)  # type: ignore[arg-type]


# --- engine preconditions -----------------------------------------------------------------------
def test_engine_rejections(params: EligibilityParameters) -> None:
    spec = spec_for("AAAUSDT", params)
    with pytest.raises(EligibilityInputError, match="duplicate instrument"):
        EligibilityEngine(params, (spec, spec))
    with pytest.raises(EligibilityInputError, match="at least one instrument"):
        EligibilityEngine(params, ())
    engine = EligibilityEngine(params, (spec,), in_scope_quote_assets=params.stablecoin_list)
    with pytest.raises(EligibilityInputError, match="unknown instrument"):
        engine.observe(
            D1 - timedelta(days=1),
            "binance_usdm:ZZZUSDT",
            CryptoBar(D1 - timedelta(days=1), Fraction(1), Fraction(1), 24),
        )
    day = D1 - timedelta(days=1)
    engine.observe(day, spec.instrument_id, CryptoBar(day, Fraction(1), Fraction(1), 24))
    with pytest.raises(EligibilityInputError, match="ascending day order"):
        engine.observe(
            day - timedelta(days=1),
            spec.instrument_id,
            CryptoBar(day, Fraction(1), Fraction(1), 24),
        )
    with pytest.raises(EligibilityInputError, match="must not see the future"):
        engine.decide(D1 - timedelta(days=1))


def test_run_decisions_rejections(params: EligibilityParameters) -> None:
    spec = spec_for("AAAUSDT", params)
    good_bars = bars(ONSET, D3 - timedelta(days=1))
    with pytest.raises(EligibilityInputError, match="strictly ascending"):
        run_decisions(
            params,
            (spec,),
            {spec.instrument_id: good_bars},
            (D2, D1),
            in_scope_quote_assets=params.stablecoin_list,
        )
    with pytest.raises(EligibilityInputError, match="not part of this run"):
        run_decisions(
            params,
            (spec,),
            {spec.instrument_id: bars(ONSET, D3)},
            (D1,),
            in_scope_quote_assets=params.stablecoin_list,
        )
    with pytest.raises(EligibilityInputError, match="declared absent AND carries a bar"):
        run_decisions(
            params,
            (spec,),
            {spec.instrument_id: bars(ONSET, D1 - timedelta(days=1))},
            (D1,),
            in_scope_quote_assets=params.stablecoin_list,
            absent_by_instrument={spec.instrument_id: {ONSET: "outage"}},
        )


# --- the rule, stage by stage -------------------------------------------------------------------
def test_fully_observant_instrument_is_eligible(params: EligibilityParameters) -> None:
    result, spec = single_world(params)
    ledger = result.decisions[0]
    record = ledger.record_by_id(spec.instrument_id)
    assert record.eligible is True
    assert record.failing_reasons == ()
    assert record.primary_reason is None
    assert record.lagged_liquidity_rank == 1
    assert record.window.median == LIQUID
    assert record.window.passes is True
    assert record.observed_usable_daily_bars >= 90
    assert ledger.eligible_ids == (spec.instrument_id,)
    assert ledger.benchmark_status == "suspended"  # one contract: fewer than 20 qualify
    assert ledger.suspension_reason == "fewer_than_min_qualifying_contracts"
    assert ledger.excluded_notional == 0
    assert ledger.not_computable.count == 0


def test_stage_codes_and_order_are_frozen() -> None:
    assert ATTRIBUTION_STAGES == (
        "archive_family",
        "observed_history",
        "liquidity_median",
        "feature_window",
        "instrument_metadata",
        "coverage",
        "stablecoin",
        "leveraged_token",
        "top_50_cut",
    )
    assert STAGE_CODES["archive_family"] == "not_perpetual_dated_delivery"
    assert STAGE_CODES["top_50_cut"] == "outside_top_50"
    assert COVERAGE_MISSING_CODE == "mark_or_funding_coverage_missing"


@pytest.mark.parametrize("family_symbol", ["DEADUSDT_210625", "DEADUSDTSETTLED"])
def test_family_stage_rejects_and_is_not_computable(
    params: EligibilityParameters, family_symbol: str
) -> None:
    result, spec = single_world(params, symbol=family_symbol)
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.eligible is False
    assert record.primary_reason in {"not_perpetual_dated_delivery", "archive_settled_artifact"}
    assert record.not_computable_median is True
    assert record.not_computable_reason == EXCLUDED_ARCHIVE_FAMILY
    assert record.lagged_liquidity_rank is None
    assert result.decisions[0].excluded_notional == 0  # excluded family contributes nothing


def test_observed_history_stage(params: EligibilityParameters) -> None:
    result, spec = single_world(params, start=D1 - timedelta(days=89))
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.observed_usable_daily_bars == 89
    assert record.primary_reason == STAGE_CODES["observed_history"]
    assert record.failing_reasons == (STAGE_CODES["observed_history"],)
    # 90 bars pass (the fixture's boundary, and PD22's warm-up boundary)
    ninety, spec_ninety = single_world(params, symbol="BBBUSDT", start=D1 - timedelta(days=90))
    record = ninety.decisions[0].record_by_id(spec_ninety.instrument_id)
    assert record.observed_usable_daily_bars == 90
    assert record.eligible is True
    assert record.instrument_id in ninety.decisions[0].trend_signal_skipped_ids  # 90 < 91 closes


def test_liquidity_stage_boundaries(params: EligibilityParameters) -> None:
    below, spec_below = single_world(params, quote_volume=Fraction("9999999.99"))
    record = below.decisions[0].record_by_id(spec_below.instrument_id)
    assert record.window.median == Fraction("9999999.99")
    assert record.window.passes is False
    assert record.primary_reason == STAGE_CODES["liquidity_median"]

    equal, spec_equal = single_world(
        params, symbol="CCCUSDT", start=ONSET, quote_volume=Fraction(10_000_000)
    )
    record = equal.decisions[0].record_by_id(spec_equal.instrument_id)
    assert record.window.passes is True
    assert record.eligible is True


def test_feature_window_stage_and_not_computable(params: EligibilityParameters) -> None:
    spec = spec_for("AAAUSDT", params)
    stream = list(bars(ONSET, D3 - timedelta(days=1)))
    # drop one window day (2024-01-15) entirely
    trimmed = tuple(bar for bar in stream if bar.day != date(2024, 1, 15))
    result = run(params, (spec,), {spec.instrument_id: trimmed}, (D1,))
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.window.usable_slots == 29
    assert record.window.complete is False
    assert record.window.median is None
    assert record.observed_usable_daily_bars >= 90  # the drop costs one day, not 90
    assert record.failing_reasons == (STAGE_CODES["feature_window"],)
    assert record.primary_reason == STAGE_CODES["feature_window"]
    assert record.failing_reasons_set == (STAGE_CODES["feature_window"],)
    assert record.not_computable_median is True
    assert record.not_computable_reason == PRE_LISTING_OR_INCOMPLETE_WINDOW
    ledger = result.decisions[0]
    assert ledger.excluded_notional == 0
    assert ledger.not_computable.count == 1
    assert ledger.not_computable.by_reason_code == {
        STAGE_CODES["feature_window"]: (spec.instrument_id,)
    }
    assert ledger.not_computable.by_cause == {
        PRE_LISTING_OR_INCOMPLETE_WINDOW: (spec.instrument_id,)
    }


def test_metadata_stage(params: EligibilityParameters) -> None:
    spec = spec_for("AAAUSDT", params, metadata=_metadata("AAAUSDT", lot_step=None))
    result = run(params, (spec,), {spec.instrument_id: bars(ONSET, D3 - timedelta(days=1))}, (D1,))
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.metadata.valid is False
    assert record.metadata.missing_fields == ("lot_step",)
    assert record.primary_reason == STAGE_CODES["instrument_metadata"]


def test_metadata_stage_quote_scope(params: EligibilityParameters) -> None:
    spec = spec_for("BTCUSD1USDT", params, metadata=_metadata("BTCUSD1USDT", quote="USD1"))
    result = run(params, (spec,), {spec.instrument_id: bars(ONSET, D3 - timedelta(days=1))}, (D1,))
    record = result.decisions[0].record_by_id(spec.instrument_id)
    assert record.primary_reason == STAGE_CODES["instrument_metadata"]
    assert record.metadata.missing_fields == ("quote_asset_not_stablecoin_margined",)


def test_coverage_stage(params: EligibilityParameters) -> None:
    for coverage, expected in (
        (CoverageFlags(klines=True, marks=False, funding=True), COVERAGE_MISSING_CODE),
        (CoverageFlags(klines=True, marks=True, funding=False), COVERAGE_MISSING_CODE),
    ):
        spec = spec_for("AAAUSDT", params, coverage=coverage)
        result = run(params, (spec,), {spec.instrument_id: bars(ONSET, D1)}, (D1,))
        record = result.decisions[0].record_by_id(spec.instrument_id)
        assert record.primary_reason == expected
        assert record.lagged_liquidity_rank is None


def test_coverage_flags_validation() -> None:
    with pytest.raises(EligibilityInputError, match="must be a bool"):
        CoverageFlags(klines=1, marks=True, funding=True)  # type: ignore[arg-type]


def test_pd7_stages(params: EligibilityParameters) -> None:
    stable = spec_for("USDCUSDT", params)
    result = run(params, (stable,), {stable.instrument_id: bars(ONSET, D1)}, (D1,))
    record = result.decisions[0].record_by_id(stable.instrument_id)
    assert record.pd7.stablecoin_underlying is True
    assert record.primary_reason == STAGE_CODES["stablecoin"]

    leveraged = spec_for("BTCUPUSDT", params)
    result = run(params, (leveraged,), {leveraged.instrument_id: bars(ONSET, D1)}, (D1,))
    record = result.decisions[0].record_by_id(leveraged.instrument_id)
    assert record.pd7.leveraged_token is True
    assert record.primary_reason == STAGE_CODES["leveraged_token"]


def test_multiply_failing_instrument_keeps_both_codes(params: EligibilityParameters) -> None:
    """U-B2-1: the primary follows the frozen order; the set is order-independent."""
    spec = spec_for("AAAUSDT", params, metadata=_metadata("AAAUSDT", contract_type=None))
    result = run(params, (spec,), {spec.instrument_id: bars(D1 - timedelta(days=20), D3)}, (D1,))
    ledger = result.decisions[0]
    record = ledger.record_by_id(spec.instrument_id)
    assert record.failing_reasons == (
        STAGE_CODES["observed_history"],
        STAGE_CODES["feature_window"],
        STAGE_CODES["instrument_metadata"],
    )
    assert record.primary_reason == STAGE_CODES["observed_history"]
    assert record.failing_reasons_set == tuple(sorted(record.failing_reasons))
    assert ledger.order_sensitive == (spec.instrument_id,)
    assert len(record.failing_reasons) == len(set(record.failing_reasons))


# --- ranking, the cut and the tie-break ---------------------------------------------------------
def test_ranking_and_cut(params: EligibilityParameters) -> None:
    # three instruments with the same history and different liquidity, plus a coder-space tie
    specs = []
    quotes = {"AAAUSDT": Fraction(20_000_000), "BBBUSDT": Fraction(30_000_000)}
    specs = [spec_for(symbol, params) for symbol in quotes]
    tie_a = spec_for("TIEB10USDT", params)
    tie_b = spec_for("TIEB1USDT", params)
    all_specs = (*specs, tie_a, tie_b)
    streams = {
        "binance_usdm:AAAUSDT": bars(ONSET, D3 - timedelta(days=1), quote_volume=quotes["AAAUSDT"]),
        "binance_usdm:BBBUSDT": bars(ONSET, D3 - timedelta(days=1), quote_volume=quotes["BBBUSDT"]),
        "binance_usdm:TIEB10USDT": bars(
            ONSET, D3 - timedelta(days=1), quote_volume=Fraction(25_000_000)
        ),
        "binance_usdm:TIEB1USDT": bars(
            ONSET, D3 - timedelta(days=1), quote_volume=Fraction(25_000_000)
        ),
    }
    result = run(params, all_specs, streams, (D1,))
    ledger = result.decisions[0]
    assert [row.instrument_id for row in ledger.ranked] == [
        "binance_usdm:BBBUSDT",
        "binance_usdm:TIEB10USDT",  # code-point tie-break: '0' < '1'
        "binance_usdm:TIEB1USDT",
        "binance_usdm:AAAUSDT",
    ]
    assert len(ledger.ties) == 1
    tie = ledger.ties[0]
    assert tie.members == ("binance_usdm:TIEB10USDT", "binance_usdm:TIEB1USDT")
    assert tie.ranks == (2, 3)
    assert tie.straddles_cut is False
    assert tie.survives_cut == tie.members
    assert tie.cut_by_cut == ()
    assert ledger.eligible_count == 4
    assert all(record.lagged_liquidity_rank is not None for record in ledger.records)


def test_cut_applies_after_the_tie_break(params: EligibilityParameters) -> None:
    """Three tied instruments and a cut at 2: the code-point order decides the survivor."""
    symbols = ["TIEB10USDT", "TIEB1USDT", "TIEB2USDT"]
    specs = tuple(spec_for(symbol, params) for symbol in symbols)
    streams = {
        spec.instrument_id: bars(ONSET, D3 - timedelta(days=1), quote_volume=Fraction(25_000_000))
        for spec in specs
    }
    small = EligibilityParameters(
        min_observed_days=params.min_observed_days,
        liquidity_window_days=params.liquidity_window_days,
        median_daily_quote_volume_min=params.median_daily_quote_volume_min,
        max_contracts=2,
        min_qualifying_contracts=1,
        trend_warmup_closes=params.trend_warmup_closes,
        xsmom_warmup_closes=params.xsmom_warmup_closes,
        stablecoin_list=params.stablecoin_list,
        leveraged_pattern_list=params.leveraged_pattern_list,
    )
    result = run_decisions(
        small,
        specs,
        {
            k: tuple(bar for bar in v if bar.day <= D1 - timedelta(days=1))
            for k, v in streams.items()
        },
        (D1,),
        in_scope_quote_assets=small.stablecoin_list,
    )
    ledger = result.decisions[0]
    assert ledger.eligible_ids == ("binance_usdm:TIEB10USDT", "binance_usdm:TIEB1USDT")
    cut = ledger.record_by_id("binance_usdm:TIEB2USDT")
    assert cut.failing_reasons == (STAGE_CODES["top_50_cut"],)
    assert cut.lagged_liquidity_rank == 3
    tie = ledger.ties[0]
    assert tie.straddles_cut is True
    assert tie.survives_cut == ("binance_usdm:TIEB10USDT", "binance_usdm:TIEB1USDT")
    assert tie.cut_by_cut == ("binance_usdm:TIEB2USDT",)
    assert ledger.cut_ids == ("binance_usdm:TIEB2USDT",)
    # the cut instruments contribute their median to the excluded-notional sum (U-B2-8)
    assert ledger.excluded_notional == Fraction(25_000_000)
    assert ledger.excluded_notional_contributions == (
        ("binance_usdm:TIEB2USDT", Fraction(25_000_000)),
    )


def test_rank_invariance_under_permutation_and_a_later_listing(
    params: EligibilityParameters,
) -> None:
    """[G p.27]: input order and a later-listed instrument must not change earlier ranks."""
    symbols = ["AAAUSDT", "BBBUSDT", "CCCUSDT"]
    specs = tuple(spec_for(symbol, params) for symbol in symbols)
    streams = {
        "binance_usdm:AAAUSDT": bars(
            ONSET, D3 - timedelta(days=1), quote_volume=Fraction(20_000_000)
        ),
        "binance_usdm:BBBUSDT": bars(
            ONSET, D3 - timedelta(days=1), quote_volume=Fraction(30_000_000)
        ),
        "binance_usdm:CCCUSDT": bars(
            ONSET, D3 - timedelta(days=1), quote_volume=Fraction(10_000_000)
        ),
    }
    base = run(params, specs, streams, (D1, D2))
    reversed_result = run(params, tuple(reversed(specs)), streams, (D1, D2))
    assert [r.instrument_id for r in base.decisions[0].ranked] == [
        r.instrument_id for r in reversed_result.decisions[0].ranked
    ]
    late = spec_for("LATEUSDT", params)
    extended_streams = dict(streams)
    extended_streams[late.instrument_id] = bars(
        D2, D2 + timedelta(days=5), quote_volume=Fraction(99_000_000)
    )
    extended = run(params, (*specs, late), extended_streams, (D1, D2))
    for ledger, extended_ledger in zip(base.decisions, extended.decisions, strict=True):
        assert extended_ledger.eligible_ids == ledger.eligible_ids
        assert [(row.rank, row.instrument_id) for row in extended_ledger.ranked] == [
            (row.rank, row.instrument_id) for row in ledger.ranked
        ]
    late_record = extended.decisions[0].record_by_id(late.instrument_id)
    assert late_record.lagged_liquidity_rank is None
    assert late_record.observed_usable_daily_bars == 0


# --- turnover, PD22, PD17, suspension -----------------------------------------------------------
def test_turnover_and_pd17_stop(params: EligibilityParameters) -> None:
    stop_spec = spec_for("STOPUSDT", params)
    keep_spec = spec_for("KEEPUSDT", params)
    stop_bars = tuple(
        bar
        for bar in bars(ONSET, D3 - timedelta(days=1), quote_volume=Fraction(20_000_000))
        if bar.day != D1
    )
    streams = {
        stop_spec.instrument_id: stop_bars,
        keep_spec.instrument_id: bars(
            ONSET, D3 - timedelta(days=1), quote_volume=Fraction(30_000_000)
        ),
    }
    result = run(params, (stop_spec, keep_spec), streams, (D1, D2, D3))
    first, second, third = result.decisions
    assert stop_spec.instrument_id in first.eligible_ids
    assert second.turnover is not None
    assert second.turnover.entered == ()
    assert second.turnover.left == (stop_spec.instrument_id,)
    assert second.turnover.rank_turnover == Fraction(1, 2)
    assert [stop.instrument_id for stop in second.entry_stops] == [stop_spec.instrument_id]
    stop = second.entry_stops[0]
    assert stop.stop_decision_day == D2
    assert stop.previous_decision_day == D1
    assert stop.primary_reason == STAGE_CODES["feature_window"]
    assert third.turnover is not None
    assert third.turnover.rank_turnover == 0
    assert third.entry_stops == ()


def test_turnover_is_undefined_for_the_first_decision(params: EligibilityParameters) -> None:
    result, _spec = single_world(params, decisions=(D1,))
    assert result.decisions[0].turnover is None


def test_pd22_skips_are_not_exclusions(params: EligibilityParameters) -> None:
    result, spec = single_world(params, start=D1 - timedelta(days=90))  # 90 bars: eligible
    ledger = result.decisions[0]
    record = ledger.record_by_id(spec.instrument_id)
    assert record.eligible is True
    assert ledger.trend_signal_skipped_ids == (spec.instrument_id,)
    assert ledger.xsmom_signal_skipped_ids == ()
    assert ledger.eligible_count == 1


def test_xsmom_never_skips_an_eligible_instrument(params: EligibilityParameters) -> None:
    """The 90-bar history condition dominates the 31-close xsmom warm-up: no reachable skip."""
    for days in (90, 120):
        result, spec = single_world(params, start=D1 - timedelta(days=days))
        ledger = result.decisions[0]
        assert ledger.eligible_ids == (spec.instrument_id,)
        assert ledger.xsmom_signal_skipped_ids == ()
        assert ledger.trend_signal_skipped_ids == ((spec.instrument_id,) if days == 90 else ())


def test_suspension_boundary(params: EligibilityParameters) -> None:
    symbols = [f"S{index:02d}USDT" for index in range(20)]
    specs = tuple(spec_for(symbol, params) for symbol in symbols)
    streams = {
        spec.instrument_id: bars(ONSET, D1, quote_volume=Fraction(30_000_000)) for spec in specs
    }
    result = run(params, specs, streams, (D1,))
    ledger = result.decisions[0]
    assert ledger.eligible_count == 20
    assert ledger.benchmark_status == "active"
    assert ledger.suspended is False
    assert ledger.suspension_reason is None
    thin = run(
        params,
        specs[:19],
        {k: v for k, v in streams.items() if k in {s.instrument_id for s in specs[:19]}},
        (D1,),
    )
    assert thin.decisions[0].eligible_count == 19
    assert thin.decisions[0].suspended is True


# --- the membership rows and marks --------------------------------------------------------------
def test_membership_rows_and_record_lookup(params: EligibilityParameters) -> None:
    result, spec = single_world(params)
    ledger = result.decisions[0]
    rows = ledger.membership_rows()
    assert len(rows) == 1
    row = rows[0]
    assert row["instrument_id"] == spec.instrument_id
    assert row["decision_time_utc"] == "2024-01-31T00:00:00.000000Z"
    assert row["information_cutoff_day"] == "2024-01-30"
    assert row["eligible"] is True
    assert row["lagged_liquidity_rank"] == 1
    with pytest.raises(KeyError):
        ledger.record_by_id("binance_usdm:NOPEUSDT")
    assert isinstance(result, UniverseResult)
    assert result.marks_by_decision == {}
    assert result.engine.window_state(spec.instrument_id).usable_days > 0


def test_marks_by_decision_capture(params: EligibilityParameters) -> None:
    spec = spec_for("AAAUSDT", params)
    result = run(
        params,
        (spec,),
        {spec.instrument_id: bars(ONSET, D3 - timedelta(days=1))},
        (D1, D2),
        capture_marks=True,
    )
    assert set(result.marks_by_decision) == {D1, D2}
    marks_d1 = result.marks_by_decision[D1]
    assert marks_d1[spec.instrument_id] == (D1 - timedelta(days=1), Fraction(100))
    marks_d2 = result.marks_by_decision[D2]
    assert marks_d2[spec.instrument_id] == (D2 - timedelta(days=1), Fraction(100))
    assert result.engine.last_usable_marks(D2 - timedelta(days=1))[spec.instrument_id] == (
        D2 - timedelta(days=1),
        Fraction(100),
    )


def test_mark_book(params: EligibilityParameters) -> None:
    positions = (
        Position(
            instrument_id="binance_usdm:S01USDT",
            signed_quantity=Fraction(20),
            entry_price_usd=Fraction("95.00"),
        ),
        Position(
            instrument_id="binance_usdm:S05USDT",
            signed_quantity=Fraction(-10),
            entry_price_usd=Fraction("60.00"),
        ),
    )
    marks = {
        "binance_usdm:S01USDT": (date(2024, 5, 14), Fraction(100)),
        "binance_usdm:S05USDT": (date(2024, 5, 14), Fraction(50)),
    }
    book = mark_book(
        positions, marks, cutoff_day=date(2024, 5, 14), starting_equity_usd=Fraction(1_000_000)
    )
    assert book.cost_basis_usd == Fraction(1900 - 600)
    assert book.cash_usd == Fraction(1_000_000 - 1300)
    assert book.market_value_usd == Fraction(2000 - 500)
    assert book.equity_usd == book.cash_usd + book.market_value_usd
    assert book.unrealized_usd == book.market_value_usd - book.cost_basis_usd
    assert [p.instrument_id for p in book.positions] == [
        "binance_usdm:S01USDT",
        "binance_usdm:S05USDT",
    ]


def test_mark_book_rejections() -> None:
    position = Position(
        instrument_id="binance_usdm:S01USDT",
        signed_quantity=Fraction(1),
        entry_price_usd=Fraction(1),
    )
    with pytest.raises(EligibilityInputError, match="no usable mark"):
        mark_book((position,), {}, cutoff_day=date(2024, 5, 14), starting_equity_usd=Fraction(1))
    with pytest.raises(EligibilityInputError, match="after the cutoff"):
        mark_book(
            (position,),
            {"binance_usdm:S01USDT": (date(2024, 5, 15), Fraction(1))},
            cutoff_day=date(2024, 5, 14),
            starting_equity_usd=Fraction(1),
        )
    with pytest.raises(EligibilityInputError, match="duplicate position"):
        mark_book(
            (position, position),
            {"binance_usdm:S01USDT": (date(2024, 5, 14), Fraction(1))},
            cutoff_day=date(2024, 5, 14),
            starting_equity_usd=Fraction(1),
        )
    with pytest.raises(EligibilityInputError, match="positive Fraction"):
        mark_book((), {}, cutoff_day=date(2024, 5, 14), starting_equity_usd=Fraction(0))


def test_position_rejections() -> None:
    with pytest.raises(EligibilityInputError, match="instrument id"):
        Position(instrument_id="", signed_quantity=Fraction(1), entry_price_usd=Fraction(1))
    with pytest.raises(EligibilityInputError, match="not a binance_usdm instrument id"):
        Position(
            instrument_id="other:S01USDT", signed_quantity=Fraction(1), entry_price_usd=Fraction(1)
        )
    with pytest.raises(EligibilityInputError, match="signed quantity"):
        Position(
            instrument_id="binance_usdm:S01USDT",
            signed_quantity=1,  # type: ignore[arg-type]
            entry_price_usd=Fraction(1),
        )
    with pytest.raises(EligibilityInputError, match="entry price"):
        Position(
            instrument_id="binance_usdm:S01USDT",
            signed_quantity=Fraction(1),
            entry_price_usd=Fraction(-1),
        )


def test_instrument_spec_symbols_must_match(params: EligibilityParameters) -> None:
    spec = spec_for("AAAUSDT", params)
    with pytest.raises(EligibilityInputError, match="disagree"):
        InstrumentSpec(
            record=spec.record,
            metadata=_metadata("BBBUSDT"),
            coverage=spec.coverage,
        )


def test_instrument_spec_requires_a_pd7_classification(params: EligibilityParameters) -> None:
    spec = spec_for("AAAUSDT", params)
    import dataclasses

    stripped = dataclasses.replace(spec.record, pd7=None)
    broken = InstrumentSpec(record=stripped, metadata=spec.metadata, coverage=spec.coverage)
    with pytest.raises(EligibilityInputError, match="PD7 classification is required"):
        run(params, (broken,), {broken.instrument_id: bars(ONSET, D3 - timedelta(days=1))}, (D1,))


def test_decision_ledger_validations() -> None:
    with pytest.raises(EligibilityInputError, match="timezone-aware"):
        DecisionLedger(
            decision_utc=datetime(2024, 1, 31),
            decision_day=D1,
            cutoff_day=date(2024, 1, 30),
            instruments_screened=0,
            eligible_ids=(),
            records=(),
            ranked=(),
            cut_ids=(),
            ties=(),
            by_primary_reason={},
            failing_reason_incidence={},
            not_computable=_empty_series(),
            excluded_notional=Fraction(0),
            excluded_notional_contributions=(),
            order_sensitive=(),
            trend_signal_skipped_ids=(),
            xsmom_signal_skipped_ids=(),
            benchmark_status="active",
            suspension_reason=None,
            turnover=None,
            entry_stops=(),
        )


def _empty_series() -> object:
    from aiquant.crypto.eligibility import NotComputableSeries

    return NotComputableSeries(count=0, by_reason_code={}, by_cause={})


def test_archive_family_enum_members() -> None:
    assert {str(family) for family in ArchiveFamily} == {
        "perpetual",
        "dated_delivery",
        "settled_artifact",
    }
