"""The operational paper session engine (design ``specs/paper_trading_design.md`` section 11).

The tests run on a small synthetic tape shaped exactly like the ledger's and the evaluator's typed
inputs, plus a fixture registry. Nothing under ``data/`` is read; the two frozen specs are loaded
from the repository (they are inputs, not data).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType

import pytest

from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    FundingRow,
    HourlyBar,
)
from aiquant.crypto.baselines.panels import (
    InstrumentTerms as PanelTerms,
)
from aiquant.crypto.ledger.inputs import InstrumentTerms as LedgerTerms
from aiquant.crypto.spec import CryptoSpec, load_frozen_crypto_spec
from aiquant.phase1.paper_session_data import (
    identity_pins,
    panel_from_tape,
    registry_reference,
)
from aiquant.phase1.paper_sessions import (
    EVENTS_NAME,
    EXPORT_NAME,
    PLAN_NAME,
    REFERENCE_NAME,
    STATE_NAME,
    ReferenceSeries,
    SessionError,
    SessionInputs,
    SessionRegion,
    SessionSource,
    SessionWindow,
    build_export,
    build_plan,
    check_export,
    decision_days_from_tape,
    export_session,
    list_sessions,
    read_events,
    read_state,
    resolve_source,
    session_status,
    session_window,
    start_session,
    step_session,
    validate_session_id,
)
from aiquant.phase1.paper_tape import PaperTape, PaperWindow, TapeIdentity
from aiquant.search.dsl import Missing, compile_source, load_limits
from aiquant.search.eval.portfolio import frozen_portfolio_specification, legs_of
from aiquant.search.eval.scores import decision_scores_from_rows, score_rows
from aiquant.search.spec import load_search_spec

REPO = Path(__file__).resolve().parents[3]
CRYPTO_SPEC = REPO / "specs" / "crypto_spec.yaml"
SEARCH_SPEC = REPO / "specs" / "search_spec.yaml"

DAYS = tuple(date(2024, 1, 1) + timedelta(days=index) for index in range(8))
LAG_DAY = date(2023, 12, 31)
FIRST_BAR_DAY = date(2023, 12, 20)
SYMBOLS = ("AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT", "BTCUSDT")
PERPS = tuple(f"binance_usdm:{symbol}" for symbol in SYMBOLS)

SOURCE_TEXT = """strategy: test_session
score: rank(0 - close)
mask: eligible
portfolio: top_bottom_quintile
gross_limit: 0.98
decision: daily_00_UTC
execution: next_hour_with_delay_costs
"""


def _canonical_hash() -> str:
    program = compile_source(SOURCE_TEXT, limits=load_limits())
    return str(program.canonical_hash).removeprefix("sha256:")


def _daily_bars(instrument_id: str) -> tuple[DailyBar, ...]:
    index = PERPS.index(instrument_id)
    base = 100 + 50 * index
    bars: list[DailyBar] = []
    day = FIRST_BAR_DAY
    offset = 0
    while day <= DAYS[-1] + timedelta(days=1):
        close = Fraction(base + offset * (index + 1))
        bars.append(
            DailyBar(
                instrument_id=instrument_id,
                day_utc=day,
                close_usd=close,
                quote_volume_usd=Fraction(1_000_000),
                hours_present=24,
                usable=True,
                reason=None,
            )
        )
        day += timedelta(days=1)
        offset += 1
    return tuple(bars)


def _hourly_bars(instrument_id: str, closes: Mapping[date, Fraction]) -> tuple[HourlyBar, ...]:
    rows: list[HourlyBar] = []
    days = sorted(set(closes))
    for day in days:
        close = closes[day]
        opened = datetime.combine(day, time(1, 0), tzinfo=UTC)
        rows.append(
            HourlyBar(
                instrument_id=instrument_id,
                open_time_utc=opened,
                close_time_utc=opened + timedelta(minutes=59, seconds=59, milliseconds=999),
                open_usd=close,
                close_usd=close,
                quote_volume_usd=Fraction(1_000_000),
            )
        )
        for hour in (0, 8, 16):
            mark_open = datetime.combine(day, time(hour, 0), tzinfo=UTC)
            rows.append(
                HourlyBar(
                    instrument_id=instrument_id,
                    open_time_utc=mark_open,
                    close_time_utc=mark_open + timedelta(minutes=59, seconds=59, milliseconds=999),
                    open_usd=close,
                    close_usd=close,
                    quote_volume_usd=Fraction(0),
                )
            )
    return tuple(sorted(rows, key=lambda row: row.open_time_utc))


def _funding_rows(instrument_id: str) -> tuple[FundingRow, ...]:
    days = (LAG_DAY, *DAYS)
    return tuple(
        FundingRow(
            instrument_id=instrument_id,
            calc_time_utc=datetime.combine(day, time(8, 0), tzinfo=UTC),
            interval_hours=8,
            rate_decimal=Fraction(1, 10_000),
        )
        for day in days
    )


def _ledger_terms(instrument_id: str) -> LedgerTerms:
    symbol = instrument_id.split(":")[-1]
    return LedgerTerms(
        instrument_id=instrument_id,
        symbol=symbol,
        venue="binance_usdm",
        base_asset=symbol.removesuffix("USDT"),
        quote_asset="USDT",
        settlement_currency="USDT",
        multiplier=1,
        lot_step=Fraction(1, 1000),
        tick_size=Fraction(1, 100),
        min_notional=Fraction(5),
        funding_interval_hours=8,
        is_spot=False,
    )


def _identity() -> TapeIdentity:
    digest = "a" * 64
    return TapeIdentity(
        complete_manifest_path="tape/complete_manifest.json",
        complete_manifest_sha256="b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d",
        pb5_manifest_path="tape/pb5_inputs_manifest.json",
        pb5_manifest_sha256=digest,
        world_hash="75e2ac1f9f3651cab28a68251255fdc5be400bf1b4360e103781e7935cb1de16",
        world_hash_source="test",
        membership_log_path="tape/membership_log.gz",
        membership_log_sha256=digest,
        funding_manifest_path="tape/funding_manifest.json",
        funding_manifest_sha256=digest,
        mark_manifest_path="tape/mark_manifest.json",
        mark_manifest_sha256=digest,
        exchange_info_path="venue/exchangeInfo.json",
        exchange_info_sha256=digest,
        spot_exchange_info_path="venue/spotExchangeInfo.json",
        spot_exchange_info_sha256=digest,
        projected_entries_in_span=10,
        daily_entries_in_span=0,
        monthly_entries_compared=10,
        monthly_entry_differences=(),
        entries_at_or_after_holdout_excluded=0,
        loaded_rows_at_or_after_holdout=0,
        loaded={"daily_bars": 10, "hourly_fill_bars": 10, "mark_bars": 10, "funding_rows": 10},
        terms_tiers={},
    )


def synthetic_tape() -> PaperTape:
    spec = load_frozen_crypto_spec(CRYPTO_SPEC)
    parameters = BaselineParameters.from_spec(spec, spec_path=CRYPTO_SPEC)
    daily = {instrument_id: _daily_bars(instrument_id) for instrument_id in PERPS}
    closes = {
        instrument_id: {
            bar.day_utc: bar.close_usd for bar in daily[instrument_id] if bar.close_usd is not None
        }
        for instrument_id in PERPS
    }
    hourly = {
        instrument_id: _hourly_bars(instrument_id, closes[instrument_id]) for instrument_id in PERPS
    }
    marks = {instrument_id: tuple(hourly[instrument_id]) for instrument_id in PERPS}
    funding = {instrument_id: _funding_rows(instrument_id) for instrument_id in PERPS}
    terms = {
        instrument_id: PanelTerms(
            instrument_id=instrument_id,
            symbol=instrument_id.split(":")[-1],
            lot_step=Fraction(1, 1000),
            min_notional_usd=Fraction(5),
            is_spot=False,
            funding_interval_hours=8,
        )
        for instrument_id in PERPS
    }
    eligibility = dict.fromkeys((LAG_DAY, *DAYS), PERPS)
    inputs = BaselineInputs(
        daily_bars=MappingProxyType(daily),
        hourly_bars=MappingProxyType(hourly),
        mark_bars=MappingProxyType(marks),
        funding=MappingProxyType(funding),
        terms=MappingProxyType(terms),
        eligibility=MappingProxyType(eligibility),
        parameters=parameters,
        mark_source="hourly",
    )
    window = PaperWindow(
        start=DAYS[0],
        end=DAYS[-1],
        validation_start=date(2024, 1, 1),
        validation_end=date(2025, 3, 31),
        holdout_start=date(2025, 4, 1),
        decision_days=DAYS,
    )
    medians = MappingProxyType(
        {day: MappingProxyType({name: Fraction(1_000_000) for name in PERPS}) for day in DAYS}
    )
    ledger_terms = MappingProxyType(
        {instrument_id: _ledger_terms(instrument_id) for instrument_id in PERPS}
    )
    daily_close = MappingProxyType(
        {instrument_id: MappingProxyType(closes[instrument_id]) for instrument_id in PERPS}
    )
    last_usable = MappingProxyType({name: max(series) for name, series in daily_close.items()})
    return PaperTape(
        window=window,
        inputs=inputs,
        medians=medians,
        ledger_terms=ledger_terms,
        last_usable_day=last_usable,
        archive_periods=MappingProxyType({}),
        identity=_identity(),
        daily_close=daily_close,
    )


def fixture_registry(path: Path) -> Path:
    """A minimal read-only registry with one compiled candidate."""
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE trial_specification (row_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "attempt_id TEXT, trial_id TEXT, campaign_id TEXT, canonical_hash TEXT, "
            "row_json TEXT, null_reasons_json TEXT, created_at_utc TEXT, code_commit TEXT)"
        )
        connection.execute(
            "CREATE TABLE hypothesis (row_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "attempt_id TEXT, trial_id TEXT, hypothesis_id TEXT, campaign_id TEXT, "
            "row_json TEXT, null_reasons_json TEXT, created_at_utc TEXT, code_commit TEXT)"
        )
        row = {
            "attempt_id": "P1-REAL-9000-A0001",
            "campaign_id": "P1-REAL-9000",
            "family": "test",
            "variant_name": "v1",
            "canonical_dsl": SOURCE_TEXT,
            "original_proposal": SOURCE_TEXT,
            "declared_parameters": {},
            "compiled": True,
        }
        connection.execute(
            "INSERT INTO trial_specification (attempt_id, campaign_id, canonical_hash, "
            "row_json, null_reasons_json, created_at_utc, code_commit) VALUES (?,?,?,?,?,?,?)",
            (
                "P1-REAL-9000-A0001",
                "P1-REAL-9000",
                _canonical_hash(),
                json.dumps(row, sort_keys=True),
                "{}",
                "2026-10-01T00:00:00Z",
                "test",
            ),
        )
        connection.execute(
            "INSERT INTO hypothesis (attempt_id, campaign_id, hypothesis_id, row_json, "
            "null_reasons_json, created_at_utc, code_commit) VALUES (?,?,?,?,?,?,?)",
            (
                "P1-REAL-9000-A0001",
                "P1-REAL-9000",
                "HYP-test",
                json.dumps({"family": "test"}, sort_keys=True),
                "{}",
                "2026-10-01T00:00:00Z",
                "test",
            ),
        )
        connection.commit()
    finally:
        connection.close()
    return path


def source() -> SessionSource:
    return SessionSource(
        kind="candidate",
        label="candidate:P1-REAL-9000-A0001",
        attempt_id="P1-REAL-9000-A0001",
        campaign_id="P1-REAL-9000",
        canonical_hash=_canonical_hash(),
        canonical_dsl=SOURCE_TEXT,
        canonical_dsl_sha256=__import__("hashlib").sha256(SOURCE_TEXT.encode()).hexdigest(),
        family="test",
        declared_parameters=(),
        program=compile_source(SOURCE_TEXT, limits=load_limits()),
    )


def inputs_for(
    tape: PaperTape,
    *,
    candidate: bool = True,
    reference_rows: Mapping[date, Fraction] | None = None,
) -> SessionInputs:
    search_spec = load_search_spec(SEARCH_SPEC)
    crypto_spec: CryptoSpec = load_frozen_crypto_spec(CRYPTO_SPEC)
    days = decision_days_from_tape(tape, start=DAYS[0], end=DAYS[-1])
    window = session_window(search_spec, region=SessionRegion.VALIDATION, decision_days=days)
    panel = panel_from_tape(tape, panel_days=window.decision_days)
    rows = (
        reference_rows
        if reference_rows is not None
        else {day: Fraction(1, 1000) for day in window.decision_days}
    )
    reference = ReferenceSeries(
        kind="evaluator_stored_series",
        definition="the evaluator's own daily net return",
        comparable=True,
        rows=MappingProxyType(dict(rows)),
        reason=None,
        source={"attempt_id": "P1-REAL-9000-A0001", "path": "data/test.parquet"},
    )
    return SessionInputs(
        source=source() if candidate else _cash_source(),
        region=SessionRegion.VALIDATION,
        window=window,
        tape=tape,
        panel=panel if candidate else None,
        reference=reference,
        identity_pins=identity_pins(tape=tape, crypto_spec=crypto_spec, search_spec=search_spec),
    )


def _cash_source() -> SessionSource:
    return SessionSource(kind="baseline", label="baseline:cash", baseline="cash")


def _start(tmp_path: Path, inputs: SessionInputs, session_id: str = "S1") -> None:
    start_session(
        sessions_dir=tmp_path / "sessions",
        session_id=session_id,
        inputs=inputs,
        code_commit="test-commit",
    )


def _step(
    tmp_path: Path, inputs: SessionInputs, session_id: str = "S1", days: int = 1
) -> tuple[object, int]:
    return step_session(
        sessions_dir=tmp_path / "sessions",
        session_id=session_id,
        inputs=inputs,
        days=days,
    )


def test_start_step_status_list_export_happy_path(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    _start(tmp_path, inputs)
    directory = tmp_path / "sessions" / "S1"
    assert (directory / STATE_NAME).is_file()
    assert (directory / EVENTS_NAME).read_bytes() == b""
    assert (directory / PLAN_NAME).is_file()
    assert (directory / REFERENCE_NAME).is_file()
    state = read_state(tmp_path / "sessions", "S1")
    assert state.days_done == 0
    assert state.next_index == 0
    assert len(inputs.window.decision_days) == len(DAYS)

    state, appended = _step(tmp_path, inputs, days=1)
    assert appended == 1
    assert state.days_done == 1
    events = read_events(tmp_path / "sessions", "S1")
    assert len(events) == 1
    assert events[0]["day"] == DAYS[0].isoformat()
    assert events[0]["targets"] is not None
    assert "state_after" in events[0]

    status = session_status(tmp_path / "sessions", "S1")
    assert status["days_done"] == 1
    assert status["days_remaining"] == len(DAYS) - 1
    assert status["summary"]["equity_usd"] is not None

    listed = list_sessions(tmp_path / "sessions")
    assert [entry["session_id"] for entry in listed] == ["S1"]
    assert listed[0]["identity"]["source"]["kind"] == "candidate"

    state, appended = _step(tmp_path, inputs, days=2)
    assert appended == 2
    assert state.days_done == 3
    export_path = export_session(sessions_dir=tmp_path / "sessions", session_id="S1")
    assert export_path.name == EXPORT_NAME
    export = json.loads(export_path.read_text(encoding="ascii"))
    assert export["run_type"] == "paper_session_export"
    assert export["session_id"] == "S1"
    assert len(export["days"]) == 3
    assert export["summary"]["days_recorded"] == 3
    assert export["summary"]["days_remaining"] == len(DAYS) - 3
    assert export["identity"]["source"]["canonical_hash"] == _canonical_hash()
    assert export["reconciliation"]["days_compared"] == 3
    assert check_export(sessions_dir=tmp_path / "sessions", session_id="S1") == ()


def test_step_is_idempotent_and_appends_nothing(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    _start(tmp_path, inputs)
    before_state = (tmp_path / "sessions" / "S1" / STATE_NAME).read_bytes()
    _step(tmp_path, inputs, days=1)
    # simulate the crash between the event append and the state rename: the state file lags
    (tmp_path / "sessions" / "S1" / STATE_NAME).write_bytes(before_state)
    state, appended = _step(tmp_path, inputs, days=0)
    assert appended == 0
    assert state.days_done == 1
    assert len(read_events(tmp_path / "sessions", "S1")) == 1
    # the next step advances the next day; the committed day is never appended twice
    state, appended = _step(tmp_path, inputs, days=1)
    assert appended == 1
    events = read_events(tmp_path / "sessions", "S1")
    assert [row["day"] for row in events] == [day.isoformat() for day in DAYS[:2]]


def test_refusals(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    _start(tmp_path, inputs)
    with pytest.raises(SessionError, match="does not exist"):
        read_state(tmp_path / "sessions", "missing")
    with pytest.raises(SessionError, match="does not exist"):
        _step(tmp_path, inputs, session_id="missing")
    with pytest.raises(SessionError, match="source is absent"):
        resolve_source(
            fixture_registry(tmp_path / "registry.sqlite"),
            attempt_id="P1-REAL-0001-A0001",
        )
    # the holdout region is not even a member of the enum
    with pytest.raises(ValueError, match="holdout"):
        SessionRegion("holdout")
    forged = SessionWindow(
        region="holdout",  # type: ignore[arg-type]
        start=DAYS[0],
        end=DAYS[-1],
        validation_start=date(2024, 1, 1),
        validation_end=date(2025, 3, 31),
        holdout_start=date(2025, 4, 1),
        decision_days=DAYS,
    )
    with pytest.raises(SessionError, match="not runnable"):
        forged.assert_inside()
    with pytest.raises(SessionError, match="safe single path segment"):
        validate_session_id("../escape")
    state, _appended = _step(tmp_path, inputs, days=len(DAYS))
    assert state.days_done == len(DAYS)
    with pytest.raises(SessionError, match="past the region's last decision"):
        _step(tmp_path, inputs, days=1)


def test_the_state_source_hash_is_checked(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    _start(tmp_path, inputs)
    path = tmp_path / "sessions" / "S1" / STATE_NAME
    payload = json.loads(path.read_text(encoding="ascii"))
    payload["identity"]["source"]["canonical_hash"] = "b" * 64
    path.write_text(json.dumps(payload, sort_keys=True, indent=1) + "\n", encoding="ascii")
    with pytest.raises(SessionError, match="source hash disagrees"):
        _step(tmp_path, inputs, days=1)


def test_three_day_decisions_equal_the_evaluator_scores(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    plans = build_plan(inputs)
    program = inputs.source.program
    assert program is not None
    assert inputs.panel is not None
    score = program.expression("score")
    assert score is not None
    totals = score_rows(
        score,
        inputs.panel,
        mask=program.expression("mask"),
        parameters=dict(inputs.source.declared_parameters),
    )
    for plan, day in zip(plans[:3], DAYS[:3], strict=True):
        decisions = decision_scores_from_rows(
            totals.score,
            operand_rows=totals.operand,
            mask_rows=totals.mask,
            build=inputs.panel,
            decisions=(day.isoformat(),),
        )
        legs = legs_of(decisions[0], frozen_portfolio_specification())
        assert plan.targets == dict(legs.target_weights)
        assert plan.available == legs.available
        assert plan.long_leg == legs.long_leg
        assert plan.short_leg == legs.short_leg
    _start(tmp_path, inputs)
    _step(tmp_path, inputs, days=3)
    events = read_events(tmp_path / "sessions", "S1")
    for event, plan in zip(events, plans[:3], strict=True):
        assert event["targets"] == {
            name: __import__(
                "aiquant.phase1.paper_engine", fromlist=["render_decimal"]
            ).render_decimal(weight)
            for name, weight in sorted(plan.targets.items())
        }


def test_export_carries_the_declared_keys(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    _start(tmp_path, inputs)
    _step(tmp_path, inputs, days=1)
    export = json.loads(
        export_session(sessions_dir=tmp_path / "sessions", session_id="S1").read_text(
            encoding="ascii"
        )
    )
    assert set(export) == {
        "run_type",
        "schema_version",
        "status",
        "authority",
        "session_id",
        "identity",
        "starting_cash_usd",
        "state",
        "summary",
        "days",
        "reconciliation",
        "statements",
        "content_assertions",
    }
    assert set(export["summary"]) == {
        "days_recorded",
        "days_total",
        "days_remaining",
        "equity_usd",
        "cumulative_pnl_usd",
        "cumulative_net_return",
        "max_drawdown",
        "max_drawdown_duration_days",
        "max_drawdown_start",
        "max_drawdown_end",
        "last_day",
    }
    assert export["content_assertions"]["passed"] is True

    # no absolute path and no timestamp key anywhere
    def walk(node: object) -> None:
        if isinstance(node, str):
            assert not node.startswith("/"), node
        elif isinstance(node, Mapping):
            for key, value in node.items():
                assert key not in {"as_of_utc", "timestamp", "generated_at"}
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(export)


def test_two_fresh_sessions_produce_byte_identical_events(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    _start(tmp_path, inputs, session_id="A")
    _start(tmp_path, inputs, session_id="B")
    _step(tmp_path, inputs, session_id="A", days=3)
    _step(tmp_path, inputs, session_id="B", days=3)
    left = (tmp_path / "sessions" / "A" / EVENTS_NAME).read_bytes()
    right = (tmp_path / "sessions" / "B" / EVENTS_NAME).read_bytes()
    assert left == right


def test_region_guard_refuses_the_holdout() -> None:
    search_spec = load_search_spec(SEARCH_SPEC)
    window = session_window(search_spec, region=SessionRegion.VALIDATION, decision_days=DAYS)
    assert window.holdout_start == date(2025, 4, 1)
    assert window.end < window.holdout_start
    with pytest.raises(SessionError):
        session_window(
            search_spec,
            region=SessionRegion.VALIDATION,
            decision_days=(date(2025, 4, 1),),
        )


def test_baseline_session_cross_check(tmp_path: Path) -> None:
    frozen = tmp_path / "baselines.json"
    days = [day.isoformat() for day in (*[LAG_DAY], *DAYS)]
    frozen.write_text(
        json.dumps(
            {
                "comparators": {
                    "cash": {
                        "daily_returns": [{"decimal": "0"} for _ in days],
                        "days": days,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    tape = synthetic_tape()
    search_spec = load_search_spec(SEARCH_SPEC)
    crypto_spec = load_frozen_crypto_spec(CRYPTO_SPEC)
    days_in_window = decision_days_from_tape(tape, start=DAYS[0], end=DAYS[-1])
    window = session_window(
        search_spec, region=SessionRegion.VALIDATION, decision_days=days_in_window
    )
    from aiquant.phase1.paper_session_data import frozen_reference

    reference = frozen_reference(frozen_baselines=frozen, baseline="cash", window=window)
    inputs = SessionInputs(
        source=_cash_source(),
        region=SessionRegion.VALIDATION,
        window=window,
        tape=tape,
        panel=None,
        reference=reference,
        identity_pins=identity_pins(tape=tape, crypto_spec=crypto_spec, search_spec=search_spec),
    )
    _start(tmp_path, inputs)
    _step(tmp_path, inputs, days=2)
    export = json.loads(
        export_session(sessions_dir=tmp_path / "sessions", session_id="S1").read_text(
            encoding="ascii"
        )
    )
    reconciliation = export["reconciliation"]
    assert reconciliation["kind"] == "frozen_pb5_baseline"
    assert reconciliation["comparable"] is True
    assert reconciliation["days_compared"] == 2
    assert reconciliation["difference_zero"] is True
    assert reconciliation["max_abs_diff"] == "0"
    assert "lot rounding" in reconciliation["reason"]
    assert "delay fills" in reconciliation["reason"]
    assert "funding partition" in reconciliation["reason"]


def test_carry_baseline_session_runs_and_persists_the_pair(tmp_path: Path) -> None:
    frozen = tmp_path / "baselines.json"
    days = [day.isoformat() for day in (*[LAG_DAY], *DAYS)]
    frozen.write_text(
        json.dumps(
            {
                "baselines": {
                    "carry": {
                        "daily_net_account_returns": [{"decimal": "0"} for _ in days],
                        "eligible_count": dict.fromkeys(days, 0),
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    tape = synthetic_tape()
    search_spec = load_search_spec(SEARCH_SPEC)
    crypto_spec = load_frozen_crypto_spec(CRYPTO_SPEC)
    days_in_window = decision_days_from_tape(tape, start=DAYS[0], end=DAYS[-1])
    window = session_window(
        search_spec, region=SessionRegion.VALIDATION, decision_days=days_in_window
    )
    from aiquant.phase1.paper_session_data import frozen_reference

    reference = frozen_reference(frozen_baselines=frozen, baseline="carry", window=window)
    carry_source = SessionSource(kind="baseline", label="baseline:carry", baseline="carry")
    inputs = SessionInputs(
        source=carry_source,
        region=SessionRegion.VALIDATION,
        window=window,
        tape=tape,
        panel=None,
        reference=reference,
        identity_pins=identity_pins(tape=tape, crypto_spec=crypto_spec, search_spec=search_spec),
    )
    _start(tmp_path, inputs)
    state, appended = _step(tmp_path, inputs, days=2)
    assert appended == 2
    assert state.carry is not None
    assert state.starting_cash_usd == state.account.wallet
    export = json.loads(
        export_session(sessions_dir=tmp_path / "sessions", session_id="S1").read_text(
            encoding="ascii"
        )
    )
    assert export["reconciliation"]["days_compared"] == 2
    assert export["reconciliation"]["difference_zero"] is True


def test_venue_benchmark_first_decision_without_a_lag_day_holds(tmp_path: Path) -> None:
    """The benchmark's grid starts one decision later (the campaign record's 2020-03-31 drop).

    On a tape whose eligibility begins at the first decision (no preceding day), the benchmark
    cannot read its lagged membership. The frozen artefact's own grid drops exactly that day; the
    session records a reason-coded no-rebalance instead of refusing the whole session.
    """
    import dataclasses

    tape = synthetic_tape()
    inputs_without_lag = dataclasses.replace(
        tape.inputs,
        eligibility=MappingProxyType(dict.fromkeys(DAYS, PERPS)),
    )
    tape = dataclasses.replace(tape, inputs=inputs_without_lag)
    frozen = tmp_path / "baselines.json"
    days = [day.isoformat() for day in DAYS]
    frozen.write_text(
        json.dumps(
            {
                "baselines": {
                    "venue_benchmark": {
                        "daily_net_account_returns": [{"decimal": "0.001"} for _ in days],
                        "eligible_count": dict.fromkeys(days, 6),
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    search_spec = load_search_spec(SEARCH_SPEC)
    crypto_spec = load_frozen_crypto_spec(CRYPTO_SPEC)
    window = session_window(search_spec, region=SessionRegion.VALIDATION, decision_days=DAYS)
    from aiquant.phase1.paper_session_data import frozen_reference

    reference = frozen_reference(frozen_baselines=frozen, baseline="venue_benchmark", window=window)
    inputs = SessionInputs(
        source=SessionSource(
            kind="baseline", label="baseline:venue_benchmark", baseline="venue_benchmark"
        ),
        region=SessionRegion.VALIDATION,
        window=window,
        tape=tape,
        panel=None,
        reference=reference,
        identity_pins=identity_pins(tape=tape, crypto_spec=crypto_spec, search_spec=search_spec),
    )
    _start(tmp_path, inputs)
    _step(tmp_path, inputs, days=1)
    event = read_events(tmp_path / "sessions", "S1")[0]
    assert event["rebalanced"] is False
    assert "no lagged membership" in str(event["suspended_reason"])
    # the next decision has its lagged day and rebalances
    _step(tmp_path, inputs, days=1)
    event = read_events(tmp_path / "sessions", "S1")[1]
    assert event["rebalanced"] is True


def test_registry_reference_reads_the_stored_series(tmp_path: Path) -> None:
    import polars as pl

    array_dir = tmp_path / "arrays" / "P1-REAL-9000"
    array_dir.mkdir(parents=True)
    path = array_dir / "P1-REAL-9000-A0001_net_return.parquet"
    frame = pl.DataFrame(
        {
            "date": [day.isoformat() for day in DAYS],
            "value": [str(Fraction(1, 1000)) for _ in DAYS],
        }
    )
    frame.write_parquet(path, compression="zstd")
    import hashlib

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    registry = fixture_registry(tmp_path / "registry.sqlite")
    connection = sqlite3.connect(registry)
    try:
        connection.execute(
            "CREATE TABLE result_array (array_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "attempt_id TEXT, trial_id TEXT, column_name TEXT, path TEXT, sha256 TEXT, "
            "byte_count INTEGER, row_count INTEGER, calendar_version TEXT, "
            "created_at_utc TEXT, code_commit TEXT)"
        )
        connection.execute(
            "INSERT INTO result_array (attempt_id, column_name, path, sha256, byte_count, "
            "row_count, calendar_version, code_commit) VALUES (?,?,?,?,?,?,?,?)",
            (
                "P1-REAL-9000-A0001",
                "net_return",
                str(path),
                digest,
                path.stat().st_size,
                len(DAYS),
                "v1",
                "test",
            ),
        )
        connection.commit()
    finally:
        connection.close()
    search_spec = load_search_spec(SEARCH_SPEC)
    discovery_days = tuple(date(2023, 12, 1) + timedelta(days=index) for index in range(8))
    window = session_window(
        search_spec, region=SessionRegion.DISCOVERY, decision_days=discovery_days
    )
    reference = registry_reference(
        registry_path=registry, attempt_id="P1-REAL-9000-A0001", window=window
    )
    assert reference.comparable is True
    assert reference.kind == "evaluator_stored_series"
    assert reference.rows == {day: Fraction(1, 1000) for day in DAYS}
    # a torn file is never substituted
    path.write_bytes(b"not parquet")
    torn = registry_reference(
        registry_path=registry, attempt_id="P1-REAL-9000-A0001", window=window
    )
    assert torn.comparable is False
    assert torn.reason is not None


def test_resolve_source_reads_the_verbatim_dsl(tmp_path: Path) -> None:
    registry = fixture_registry(tmp_path / "registry.sqlite")
    resolved = resolve_source(registry, attempt_id="P1-REAL-9000-A0001")
    assert resolved.canonical_dsl == SOURCE_TEXT
    assert resolved.canonical_hash == _canonical_hash()
    assert resolved.program is not None
    assert resolved.family == "test"
    assert resolved.specification_versions == 1


def test_resolve_source_refuses_an_uncompiled_row(tmp_path: Path) -> None:
    registry = fixture_registry(tmp_path / "registry.sqlite")
    connection = sqlite3.connect(registry)
    try:
        row = json.loads(
            connection.execute(
                "SELECT row_json FROM trial_specification WHERE attempt_id = ?",
                ("P1-REAL-9000-A0001",),
            ).fetchone()[0]
        )
        row["compiled"] = False
        connection.execute(
            "UPDATE trial_specification SET canonical_hash = NULL, row_json = ? "
            "WHERE attempt_id = ?",
            (json.dumps(row, sort_keys=True), "P1-REAL-9000-A0001"),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(SessionError, match="never compiled"):
        resolve_source(registry, attempt_id="P1-REAL-9000-A0001")


def test_build_export_is_pure(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    _start(tmp_path, inputs)
    _step(tmp_path, inputs, days=2)
    first = build_export(sessions_dir=tmp_path / "sessions", session_id="S1")
    second = build_export(sessions_dir=tmp_path / "sessions", session_id="S1")
    assert dict(first) == dict(second)


def test_cli_session_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import aiquant.phase1.paper_cli as paper_cli

    tape = synthetic_tape()
    inputs = inputs_for(tape)
    registry = fixture_registry(tmp_path / "registry.sqlite")
    sessions = tmp_path / "sessions"
    monkeypatch.setattr(paper_cli, "_load_session_inputs", lambda *args, **kwargs: inputs)
    monkeypatch.setattr(paper_cli, "resolve_source", lambda *args, **kwargs: source())
    base = [
        "--registry",
        str(registry),
        "--sessions-dir",
        str(sessions),
        "--session-id",
        "S1",
        "--attempt-id",
        "P1-REAL-9000-A0001",
        "--code-commit",
        "test-commit",
    ]
    assert paper_cli.main(["--command", "start", *base]) == 0
    assert paper_cli.main(["--command", "step", *base, "--days", "2"]) == 0
    assert paper_cli.main(["--command", "status", *base]) == 0
    assert paper_cli.main(["--command", "list", "--sessions-dir", str(sessions)]) == 0
    assert paper_cli.main(["--command", "export", *base]) == 0
    assert paper_cli.main(["--command", "check", *base]) == 0
    assert (sessions / "S1" / EXPORT_NAME).is_file()
    assert paper_cli.main(["--command", "status", "--sessions-dir", str(sessions)]) == 3
    # a holdout region is a refusal (exit 3), not an argparse usage error
    assert (
        paper_cli.main(
            [
                "--command",
                "start",
                "--registry",
                str(registry),
                "--sessions-dir",
                str(sessions),
                "--session-id",
                "S2",
                "--attempt-id",
                "P1-REAL-9000-A0001",
                "--region",
                "holdout",
                "--code-commit",
                "test-commit",
            ]
        )
        == 3
    )


def test_cli_refuses_a_missing_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import aiquant.phase1.paper_cli as paper_cli

    registry = fixture_registry(tmp_path / "registry.sqlite")
    monkeypatch.setattr(
        paper_cli, "_load_session_inputs", lambda *args, **kwargs: pytest.fail("must not load")
    )
    code = paper_cli.main(
        [
            "--command",
            "start",
            "--registry",
            str(registry),
            "--sessions-dir",
            str(tmp_path / "sessions"),
            "--session-id",
            "S1",
            "--attempt-id",
            "P1-REAL-0001-A0001",
            "--code-commit",
            "test-commit",
        ]
    )
    assert code == 3


def test_panel_adapter_matches_the_frozen_builder() -> None:
    """The session's panel is the evaluator's own construction (D86/PD19/PD23), measured.

    A synthetic evaluator world is built from the same rows and `build_decision_panel` is run on
    the same decision days. The first decision day differs in `ret_1d` only because the frozen
    builder's panel starts at the first decision (no prior row) while the session's panel carries
    the legitimate warm-up; from the second decision the cells are identical. This is exactly the
    warm-up property the session panel exists for; nothing is assumed.
    """
    from aiquant.holdout.seal import AccessContext, Region, RegionCalendar
    from aiquant.search.eval.features import build_decision_panel
    from aiquant.search.eval.world import (
        DailyBar as EvalDailyBar,
    )
    from aiquant.search.eval.world import (
        FundingRow as EvalFundingRow,
    )
    from aiquant.search.eval.world import (
        HourlyBar as EvalHourlyBar,
    )
    from aiquant.search.eval.world import (
        InstrumentTerms as EvalTerms,
    )
    from aiquant.search.eval.world import (
        MemberRow,
        WorldTables,
        render_instant_text,
    )

    tape = synthetic_tape()
    calendar = RegionCalendar(
        discovery_end="2023-11-30",
        validation_start="2023-12-01",
        validation_end="2025-03-31",
        holdout_start="2025-04-01",
        holdout_end="2026-09-30",
    )
    context = AccessContext.for_evaluator(calendar, declared_region=Region.VALIDATION)
    daily: list[EvalDailyBar] = []
    hourly: list[EvalHourlyBar] = []
    funding: list[EvalFundingRow] = []
    membership: list[MemberRow] = []
    for instrument_id in PERPS:
        bars = tape.inputs.daily_bars[instrument_id]
        daily.extend(
            EvalDailyBar(
                instrument_id=instrument_id,
                symbol=instrument_id.split(":")[-1],
                day=(bar.day_utc - FIRST_BAR_DAY).days,
                date_iso=bar.day_utc.isoformat(),
                close=bar.close_usd,
                quote_volume=bar.quote_volume_usd,
                hours=bar.hours_present,
                close_time_iso=render_instant_text(
                    datetime.combine(bar.day_utc, time(23, 59, 59, 999000), tzinfo=UTC)
                ),
                usable=bar.usable,
                reason=None,
            )
            for bar in bars
        )
        for bar in tape.inputs.hourly_bars[instrument_id]:
            if bar.open_time_utc.hour != 1:
                continue
            hourly.append(
                EvalHourlyBar(
                    instrument_id=instrument_id,
                    symbol=instrument_id.split(":")[-1],
                    open_time_iso=render_instant_text(bar.open_time_utc),
                    close_time_iso=render_instant_text(bar.close_time_utc),
                    open=bar.open_usd,
                    high=bar.close_usd,
                    low=bar.open_usd,
                    close=bar.close_usd,
                    volume=Fraction(0),
                    quote_volume=bar.quote_volume_usd,
                    kind="fill_bar",
                )
            )
        closes = {bar.day_utc: bar.close_usd for bar in bars}
        for row in tape.inputs.funding[instrument_id]:
            mark = closes[row.calc_time_utc.date()]
            funding.append(
                EvalFundingRow(
                    instrument_id=instrument_id,
                    calc_time_iso=render_instant_text(row.calc_time_utc),
                    interval_hours=row.interval_hours,
                    rate=row.rate_decimal,
                    settlement_mark=mark,
                    d86_alternative=mark,
                )
            )
    for day in (LAG_DAY, *DAYS):
        decision_iso = render_instant_text(datetime.combine(day, time(0), tzinfo=UTC))
        membership.extend(
            MemberRow(
                universe_id="test",
                decision_time_iso=decision_iso,
                instrument_id=instrument_id,
                eligible=True,
                lagged_rank=1,
                lagged_median_daily_quote_volume=Fraction(1_000_000),
                exclusion_reasons="",
                supporting_information_cutoff_iso="",
            )
            for instrument_id in PERPS
        )
    instruments = {
        instrument_id: EvalTerms(
            instrument_id=instrument_id,
            symbol=instrument_id.split(":")[-1],
            lot_step=Fraction(1, 1000),
            tick_size=Fraction(1, 100),
            min_notional=Fraction(5),
            funding_interval_hours=8,
        )
        for instrument_id in PERPS
    }
    world = WorldTables(
        context=context,
        data_version="test",
        release_tables=(("test", b"x"),),
        membership_bytes=b"m",
        instruments=instruments,
        daily=daily,
        hourly=hourly,
        funding=funding,
        marks=(),
        membership=membership,
    )
    built = build_decision_panel(world, decision_days=[day.isoformat() for day in DAYS])
    adapted = panel_from_tape(tape, panel_days=DAYS, membership_rows=membership)
    built_columns = dict(built.panel.columns)
    adapted_columns = dict(adapted.panel.columns)
    for day in DAYS[1:]:
        built_row = built.row_index(day.isoformat())
        adapted_row = adapted.row_index(day.isoformat())
        for column in ("close", "eligible", "quote_volume", "funding_rate", "ret_1d"):
            assert built_columns[column][built_row] == adapted_columns[column][adapted_row], (
                day,
                column,
            )
    # the first day: the frozen builder's panel has no prior row; the session's has the warm-up
    assert isinstance(built_columns["ret_1d"][built.row_index(DAYS[0].isoformat())][0], Missing)
    assert isinstance(
        adapted_columns["ret_1d"][adapted.row_index(DAYS[0].isoformat())][0], Fraction
    )


def test_a_plan_row_round_trips(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    plans = build_plan(inputs)
    from aiquant.phase1.paper_sessions import _day_plan_from_mapping

    for plan in plans:
        rebuilt = _day_plan_from_mapping(dict(plan.as_mapping()))
        assert rebuilt == plan


def test_day_plan_targets_are_exact_fractions(tmp_path: Path) -> None:
    tape = synthetic_tape()
    inputs = inputs_for(tape)
    plans = build_plan(inputs)
    for plan in plans:
        for weight in plan.targets.values():
            assert isinstance(weight, Fraction)
    assert any(plan.targets for plan in plans)
