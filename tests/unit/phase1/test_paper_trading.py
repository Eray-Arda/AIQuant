"""The paper adapter (PD62): determinism, the ledger identity, the window, the seal, the record.

Design: ``specs/paper_trading_design.md`` §8. These tests run on a small synthetic tape: the real
tape is a gitignored, multi-gigabyte input and is read only by the presence-conditional CLI. The
synthetic world has the same typed shape (the ledger's ``MarketWorld`` inputs and the PB5 rule
inputs), so the replay, the record builder and the ``--check`` mode are exercised end to end.
"""

from __future__ import annotations

import dataclasses
import gzip
import io
import json
from collections.abc import Callable, Mapping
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
    InstrumentTerms,
)
from aiquant.crypto.ledger.inputs import (
    InstrumentTerms as LedgerInstrumentTerms,
)
from aiquant.crypto.ledger.inputs import (
    LedgerParameters,
)
from aiquant.crypto.spec import load_frozen_crypto_spec
from aiquant.phase1.paper import (
    ARTIFACT_NAMES,
    PAPER_RECORD_JSON,
    PaperRecordError,
    build_artifacts,
    check_artifacts,
    cross_check,
    paper_source_digest,
    read_seal_status,
    write_artifacts,
)
from aiquant.phase1.paper_engine import (
    BASELINE_ORDER,
    BookResult,
    TargetDecision,
    render_decimal,
    run_series,
)
from aiquant.phase1.paper_tape import (
    HOLDOUT_START,
    PaperTape,
    PaperTapeError,
    PaperWindow,
    TapeIdentity,
    paper_window,
)
from aiquant.search.spec import load_search_spec

REPO = Path(__file__).resolve().parents[3]
CRYPTO_SPEC = REPO / "specs" / "crypto_spec.yaml"
SEARCH_SPEC = REPO / "specs" / "search_spec.yaml"
SHORTLIST = REPO / "reports" / "phase1" / "shortlist_freeze.json"
PHASE1_MANIFEST = REPO / "reports" / "phase1" / "manifest.json"
FROZEN_BASELINES = REPO / "reports" / "pb5" / "baselines.json"
FREEZE_MANIFEST = REPO / "reports" / "pb5" / "baseline_freeze.json"

DAYS = tuple(date(2024, 1, 1) + timedelta(days=index) for index in range(4))
WINDOW = PaperWindow(
    start=DAYS[0],
    end=DAYS[-1],
    validation_start=date(2024, 1, 1),
    validation_end=date(2025, 3, 31),
    holdout_start=HOLDOUT_START,
    decision_days=DAYS,
)

PERPS = ("binance_usdm:AAAUSDT", "binance_usdm:BBBUSDT", "binance_usdm:BTCUSDT")
SPOTS = ("binance_spot:BTCUSDT_SPOT", "binance_spot:ETHUSDT_SPOT")
ALL_INSTRUMENTS = PERPS + SPOTS


def _daily_bars(instrument_id: str) -> tuple[DailyBar, ...]:
    bars: list[DailyBar] = []
    base = (
        100
        if instrument_id.endswith("AAAUSDT")
        else 200
        if instrument_id.endswith("BBBUSDT")
        else 1000
    )
    day = date(2023, 12, 20)
    index = 0
    while day <= DAYS[-1] + timedelta(days=1):
        bars.append(
            DailyBar(
                instrument_id=instrument_id,
                day_utc=day,
                close_usd=Fraction(base + index),
                quote_volume_usd=Fraction(1_000_000),
                hours_present=24,
                usable=True,
                reason=None,
            )
        )
        day += timedelta(days=1)
        index += 1
    return tuple(bars)


def _hourly_bars(instrument_id: str, closes: Mapping[date, Fraction]) -> tuple[HourlyBar, ...]:
    rows: list[HourlyBar] = []
    for day in (DAYS[0] - timedelta(days=1), *DAYS):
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
    return tuple(
        FundingRow(
            instrument_id=instrument_id,
            calc_time_utc=datetime.combine(day, time(0, 0), tzinfo=UTC),
            interval_hours=8,
            rate_decimal=Fraction(1, 10_000),
        )
        for day in (DAYS[0] - timedelta(days=1), *DAYS)
    )


def _ledger_terms(instrument_id: str, *, spot: bool) -> LedgerInstrumentTerms:
    symbol = instrument_id.split(":")[-1]
    return LedgerInstrumentTerms(
        instrument_id=instrument_id,
        symbol=symbol,
        venue=instrument_id.split(":")[0],
        base_asset=symbol.removesuffix("_SPOT").removesuffix("USDT"),
        quote_asset="USDT",
        settlement_currency="USDT",
        multiplier=1,
        lot_step=Fraction(1, 1000),
        tick_size=Fraction(1, 100),
        min_notional=Fraction(5),
        funding_interval_hours=None if spot else 8,
        is_spot=spot,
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


def synthetic_tape(parameters: BaselineParameters) -> PaperTape:
    daily = {instrument_id: _daily_bars(instrument_id) for instrument_id in ALL_INSTRUMENTS}
    hourly = {
        instrument_id: _hourly_bars(
            instrument_id,
            {
                bar.day_utc: bar.close_usd
                for bar in daily[instrument_id]
                if bar.close_usd is not None
            },
        )
        for instrument_id in ALL_INSTRUMENTS
    }
    marks = {
        instrument_id: tuple(
            row for row in hourly[instrument_id] if row.open_time_utc.hour in (0, 8, 16)
        )
        for instrument_id in PERPS
    }
    funding = {instrument_id: _funding_rows(instrument_id) for instrument_id in PERPS}
    terms = {
        instrument_id: InstrumentTerms(
            instrument_id=instrument_id,
            symbol=instrument_id.split(":")[-1],
            lot_step=Fraction(1, 1000),
            min_notional_usd=Fraction(5),
            is_spot=instrument_id in SPOTS,
            funding_interval_hours=None if instrument_id in SPOTS else 8,
        )
        for instrument_id in ALL_INSTRUMENTS
    }
    eligibility = dict.fromkeys(DAYS, PERPS)
    inputs = BaselineInputs(
        daily_bars=MappingProxyType(daily),
        hourly_bars=MappingProxyType(hourly),
        mark_bars=MappingProxyType(marks),
        funding=MappingProxyType(funding),
        terms=MappingProxyType(terms),
        eligibility=MappingProxyType(eligibility),
        parameters=parameters,
        archive_periods=MappingProxyType(
            {instrument_id: frozenset({(2023, 12), (2024, 1)}) for instrument_id in ALL_INSTRUMENTS}
        ),
    )
    medians = {day: {instrument_id: Fraction(1_000_000) for instrument_id in PERPS} for day in DAYS}
    ledger_terms = {
        instrument_id: _ledger_terms(instrument_id, spot=instrument_id in SPOTS)
        for instrument_id in ALL_INSTRUMENTS
    }
    daily_close = {
        instrument_id: {
            bar.day_utc: bar.close_usd
            for bar in daily[instrument_id]
            if bar.usable and bar.close_usd is not None
        }
        for instrument_id in ALL_INSTRUMENTS
    }
    return PaperTape(
        window=WINDOW,
        inputs=inputs,
        medians=MappingProxyType(
            {day: MappingProxyType(values) for day, values in medians.items()}
        ),
        ledger_terms=MappingProxyType(ledger_terms),
        last_usable_day=MappingProxyType(
            {name: max(series) for name, series in daily_close.items()}
        ),
        archive_periods=inputs.archive_periods,
        identity=_identity(),
        daily_close=MappingProxyType(
            {name: MappingProxyType(series) for name, series in daily_close.items()}
        ),
    )


def _fixed_decision(
    targets: Mapping[str, Fraction],
) -> Callable[[PaperTape, date, Mapping[str, Fraction]], TargetDecision]:
    def decide(_tape: PaperTape, _day: date, _held: Mapping[str, Fraction]) -> TargetDecision:
        return TargetDecision(MappingProxyType(dict(targets)))

    return decide


def _no_decision(_tape: PaperTape, _day: date, _held: Mapping[str, Fraction]) -> TargetDecision:
    return TargetDecision(None)


def _run_books(tape: PaperTape, parameters: LedgerParameters) -> Mapping[str, BookResult]:
    books: dict[str, BookResult] = {}
    targets = {
        "trend": {
            "binance_usdm:AAAUSDT": Fraction(1, 10),
            "binance_usdm:BBBUSDT": Fraction(-1, 10),
        },
        "xsmom": {"binance_usdm:AAAUSDT": Fraction(1, 2), "binance_usdm:BBBUSDT": Fraction(-1, 2)},
        "venue_benchmark": {
            "binance_usdm:AAAUSDT": Fraction(1, 2),
            "binance_usdm:BBBUSDT": Fraction(1, 2),
        },
    }
    for name in ("trend", "xsmom", "venue_benchmark"):
        books[name] = run_series(
            name=name,
            label=name,
            tape=tape,
            window=WINDOW,
            parameters=parameters,
            decision=_fixed_decision(targets[name]),
            denominator=parameters.starting_equity_usd,
            starting_equity=parameters.starting_equity_usd,
            cost_multiplier=0,
            start_state="test cold start",
            charge_funding=name == "trend",  # exercise the funding event's Fraction/mapping extra
        )
    from aiquant.phase1.paper_engine import run_buy_and_hold

    # the carry rule core needs a 168-hour funding window and the declared arms; the synthetic
    # tape is too short for it, so the record path is exercised with a flat carry-shaped book.
    books["carry"] = run_series(
        name="carry",
        label="carry",
        tape=tape,
        window=WINDOW,
        parameters=parameters,
        decision=_no_decision,
        denominator=parameters.starting_equity_usd,
        starting_equity=parameters.starting_equity_usd,
        cost_multiplier=0,
        start_state="test carry",
        charge_funding=False,
    )
    books["btc_buy_and_hold"] = run_buy_and_hold(tape=tape, window=WINDOW, parameters=parameters)
    books["cash"] = run_series(
        name="cash",
        label="cash",
        tape=tape,
        window=WINDOW,
        parameters=parameters,
        decision=_no_decision,
        denominator=parameters.starting_equity_usd,
        starting_equity=parameters.starting_equity_usd,
        cost_multiplier=0,
        start_state="test cash",
        charge_funding=False,
    )
    return MappingProxyType({name: books[name] for name in BASELINE_ORDER})


def _frozen_document(books: Mapping[str, BookResult], *, shift: Fraction) -> dict[str, object]:
    def series(name: str) -> list[str]:
        return [render_decimal(row.net_return + shift) for row in books[name].days]

    def calendar(name: str) -> dict[str, int]:
        return {row.day.isoformat(): 3 for row in books[name].days}

    baselines = {
        name: {
            "label": name,
            "daily_net_account_returns": series(name),
            "eligible_count": calendar(name),
        }
        for name in ("trend", "xsmom", "carry", "venue_benchmark")
    }
    return {
        "baselines": baselines,
        "comparators": {
            "cash": {
                "days": [row.day.isoformat() for row in books["cash"].days],
                "daily_returns": ["0"] * len(books["cash"].days),
            },
            "btc_buy_and_hold": {"two_point_return": "1/2"},
        },
    }


def _write_freeze(path: Path, *, status: str = "never_used", read: bool = False) -> None:
    path.write_text(
        json.dumps(
            {
                "freeze_id": "TEST-FREEZE",
                "frozen_selection": [],
                "qualifying_families": [],
                "reason": "no candidate reached frozen_for_validation in any campaign",
                "holdout": {
                    "status": status,
                    "read": read,
                    "receipt_count": 0,
                    "used": 0,
                    "uses_per_pair": 1,
                },
            }
        ),
        encoding="utf-8",
    )


def _parameters() -> tuple[LedgerParameters, BaselineParameters]:
    spec = load_frozen_crypto_spec(CRYPTO_SPEC)
    return (
        LedgerParameters.from_spec(spec),
        BaselineParameters.from_spec(spec, spec_path=CRYPTO_SPEC),
    )


# ------------------------------------------------------------------------------------------ window
def test_window_is_inside_the_validation_region_and_before_the_holdout() -> None:
    window = paper_window(load_search_spec(SEARCH_SPEC))
    assert window.start == date(2024, 1, 1)
    assert window.end == date(2025, 3, 31)
    assert window.holdout_start == date(2025, 4, 1)
    assert window.days == 456
    assert window.validation_start <= window.start <= window.end <= window.validation_end
    assert window.end < window.holdout_start
    assert all(day < window.holdout_start for day in window.decision_days)
    window.assert_inside()


def test_a_window_reaching_the_holdout_refuses() -> None:
    bad = dataclasses.replace(
        WINDOW,
        end=date(2025, 4, 1),
        decision_days=(*DAYS, date(2025, 4, 1)),
    )
    with pytest.raises(PaperTapeError):
        bad.assert_inside()


def test_the_tape_identity_publishes_the_measured_holdout_boundary() -> None:
    baseline_parameters = _parameters()[1]
    tape = synthetic_tape(baseline_parameters)
    projection = tape.identity.as_mapping()["projection"]
    assert isinstance(projection, dict)
    assert projection["loaded_rows_at_or_after_holdout"] == 0
    assert projection["projected_entries_in_span"] == 10
    assert projection["entries_at_or_after_holdout_excluded"] == 0
    assert "monthly only" in str(projection["rule"])


# ------------------------------------------------------------------------------------------- seal
def test_seal_status_is_never_used_from_its_own_sources(tmp_path: Path) -> None:
    freeze = tmp_path / "shortlist.json"
    _write_freeze(freeze)
    status = read_seal_status(data_root=tmp_path, shortlist_path=freeze)
    assert status.status == "never_used"
    assert status.read is False
    assert status.registry_cited is False


def test_a_used_seal_refuses(tmp_path: Path) -> None:
    freeze = tmp_path / "shortlist.json"
    _write_freeze(freeze, status="used", read=True)
    with pytest.raises(PaperRecordError):
        read_seal_status(data_root=tmp_path, shortlist_path=freeze)


def test_a_freeze_receipt_count_refuses_without_a_registry(tmp_path: Path) -> None:
    freeze = tmp_path / "shortlist.json"
    _write_freeze(freeze)
    payload = json.loads(freeze.read_text(encoding="utf-8"))
    payload["holdout"]["receipt_count"] = 1
    freeze.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperRecordError):
        read_seal_status(data_root=tmp_path, shortlist_path=freeze)


# ------------------------------------------------------------------------------------ identity run
def test_engine_identity_residual_is_zero_on_the_cash_book() -> None:
    parameters, baseline_parameters = _parameters()
    tape = synthetic_tape(baseline_parameters)
    books = _run_books(tape, parameters)
    cash = books["cash"]
    assert cash.max_abs_residual_usd == 0.0
    assert cash.max_reconciliation_gap_usd == 0.0
    assert cash.max_continuity_gap_usd <= 1e-9
    # a constant-cash account: every daily net return is zero
    assert all(row.net_return == 0 for row in cash.days)


def test_a_position_book_closes_the_identity_within_the_frozen_tolerance() -> None:
    parameters, baseline_parameters = _parameters()
    tape = synthetic_tape(baseline_parameters)
    books = _run_books(tape, parameters)
    for name in BASELINE_ORDER:
        book = books[name]
        assert book.max_abs_residual_usd <= float(parameters.small_fixture_cash_abs_usd)
        assert book.max_reconciliation_gap_usd <= 1e-6
        assert book.max_continuity_gap_usd <= 1e-6
        assert len(book.days) == len(DAYS)


# --------------------------------------------------------------------------------------- the record
def _build(
    tmp_path: Path, *, shift: Fraction = Fraction(0)
) -> tuple[object, PaperTape, Mapping[str, BookResult], dict[str, object]]:
    parameters, baseline_parameters = _parameters()
    tape = synthetic_tape(baseline_parameters)
    books = _run_books(tape, parameters)
    frozen_path = tmp_path / "baselines.json"
    frozen = _frozen_document(books, shift=shift)
    frozen_path.write_text(json.dumps(frozen), encoding="utf-8")
    freeze_path = tmp_path / "freeze.json"
    freeze_path.write_text(json.dumps({"header": {"spec_status": "FROZEN_v2"}}), encoding="utf-8")
    crypto_spec = load_frozen_crypto_spec(CRYPTO_SPEC)
    search_spec = load_search_spec(SEARCH_SPEC)
    seal = read_seal_status(data_root=tmp_path, shortlist_path=SHORTLIST)
    cross = cross_check(
        books=books,
        tape=tape,
        frozen_baselines=frozen_path,
        frozen_manifest_note="test note",
    )
    artifacts = build_artifacts(
        tape=tape,
        books=books,
        cross=cross,
        seal=seal,
        code_commit="0123456789abcdef0123456789abcdef01234567",
        crypto_spec=crypto_spec,
        search_spec=search_spec,
        parameters=parameters,
        frozen_baselines=frozen_path,
        freeze_manifest=freeze_path,
        shortlist_freeze=SHORTLIST,
        phase1_manifest=PHASE1_MANIFEST,
        source_digest="c" * 64,
    )
    return artifacts, tape, books, frozen


def test_regeneration_is_byte_identical_and_check_detects_a_moved_byte(tmp_path: Path) -> None:
    first, _tape, _books, _frozen = _build(tmp_path)
    second, _tape2, _books2, _frozen2 = _build(tmp_path)
    assert first.files == second.files  # type: ignore[attr-defined]
    assert first.detail_bytes == second.detail_bytes  # type: ignore[attr-defined]
    reports = tmp_path / "reports"
    detail = tmp_path / "detail"
    written = write_artifacts(first, reports, detail)  # type: ignore[arg-type]
    assert {path.name for path in written} >= set(ARTIFACT_NAMES)
    assert check_artifacts(first, reports, detail) == ()  # type: ignore[arg-type]
    # move one byte of the committed JSON: the check must report it
    record = reports / "paper" / PAPER_RECORD_JSON
    raw = json.loads(record.read_text(encoding="utf-8"))
    raw["code_commit"] = "f" * 40
    record.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    mismatches = check_artifacts(first, reports, detail)  # type: ignore[arg-type]
    assert any(PAPER_RECORD_JSON in mismatch for mismatch in mismatches)


def test_the_record_states_the_empty_shortlist_with_its_hash(tmp_path: Path) -> None:
    artifacts, _tape, _books, _frozen = _build(tmp_path)
    payload = json.loads(artifacts.files[PAPER_RECORD_JSON])  # type: ignore[attr-defined]
    subject = payload["subject"]["shortlist"]
    assert subject["status"] == "empty"
    assert subject["frozen_selection"] == []
    assert subject["sha256"] == "8efdbf7521ed6c5b6fd42f1a9e2d59f43ef762101676b5c9f4ce389f8e168ef8"
    assert payload["statements"]["not_evidence_for_the_discovery"]
    assert payload["statements"]["harness_demonstration"]


def test_cross_check_publishes_the_numbers_and_explains_zero(tmp_path: Path) -> None:
    _artifacts, tape, books, _frozen = _build(tmp_path)
    frozen_path = tmp_path / "baselines.json"
    cross = cross_check(
        books=books,
        tape=tape,
        frozen_baselines=frozen_path,
        frozen_manifest_note="test note",
    )
    cash = cross["cash"]
    assert cash.comparable is True
    assert cash.days_compared == len(DAYS)
    assert cash.difference_zero is True
    assert cash.max_abs_diff == "0"
    assert "exactly 0" in cash.reason
    assert cash.daily is not None
    assert len(cash.daily) == len(DAYS)
    assert all(row["difference"] == "0" for row in cash.daily)
    for name in ("trend", "xsmom", "carry", "venue_benchmark"):
        row = cross[name]
        assert row.days_compared == len(DAYS)
        assert row.max_abs_diff is not None
        assert row.reason
        assert row.daily is not None
        assert len(row.daily) == len(DAYS)
        assert all(
            set(item) == {"day", "paper_net_return", "frozen_net_return", "difference"}
            for item in row.daily
        )
    btc = cross["btc_buy_and_hold"]
    assert btc.comparable is False
    assert btc.daily is None
    assert Fraction(btc.cumulative_frozen or "0") == Fraction(1, 2)


def test_cross_check_explains_a_nonzero_difference(tmp_path: Path) -> None:
    _artifacts, tape, books, _frozen = _build(tmp_path, shift=Fraction(1, 1000))
    frozen_path = tmp_path / "baselines.json"
    cross = cross_check(
        books=books,
        tape=tape,
        frozen_baselines=frozen_path,
        frozen_manifest_note="test note",
    )
    trend = cross["trend"]
    assert trend.difference_zero is False
    assert trend.max_abs_diff != "0"
    assert "cold start" in trend.reason
    assert "first-30-day" in trend.reason


def test_a_non_empty_shortlist_refuses(tmp_path: Path) -> None:
    parameters, baseline_parameters = _parameters()
    tape = synthetic_tape(baseline_parameters)
    books = _run_books(tape, parameters)
    frozen_path = tmp_path / "baselines.json"
    frozen_path.write_text(json.dumps(_frozen_document(books, shift=Fraction(0))), encoding="utf-8")
    freeze_path = tmp_path / "freeze.json"
    freeze_path.write_text("{}", encoding="utf-8")
    shortlist = tmp_path / "shortlist.json"
    _write_freeze(shortlist)
    payload = json.loads(shortlist.read_text(encoding="utf-8"))
    payload["frozen_selection"] = [{"family": "x"}]
    shortlist.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(PaperRecordError):
        build_artifacts(
            tape=tape,
            books=books,
            cross=cross_check(
                books=books,
                tape=tape,
                frozen_baselines=frozen_path,
                frozen_manifest_note="test note",
            ),
            seal=read_seal_status(data_root=tmp_path, shortlist_path=shortlist),
            code_commit="0" * 40,
            crypto_spec=load_frozen_crypto_spec(CRYPTO_SPEC),
            search_spec=load_search_spec(SEARCH_SPEC),
            parameters=parameters,
            frozen_baselines=frozen_path,
            freeze_manifest=freeze_path,
            shortlist_freeze=shortlist,
            phase1_manifest=PHASE1_MANIFEST,
            source_digest="c" * 64,
        )


def test_detail_bytes_are_a_deterministic_gzip() -> None:
    parameters, baseline_parameters = _parameters()
    tape = synthetic_tape(baseline_parameters)
    books = _run_books(tape, parameters)
    from aiquant.phase1.paper import build_detail_bytes

    first, rows = build_detail_bytes(books)
    second, rows_again = build_detail_bytes(books)
    assert first == second
    assert rows == rows_again > 0
    with gzip.GzipFile(fileobj=io.BytesIO(first)) as handle:
        lines = handle.read().decode("utf-8").splitlines()
    assert len(lines) == rows
    assert all(json.loads(line)["book"] in BASELINE_ORDER for line in lines)


def test_embedded_paths_are_cited_repository_relative(tmp_path: Path) -> None:
    from aiquant.phase1.paper_tape import cite_embedded_paths

    value = {
        "path": str(REPO / "reports/pb2/universe.json"),
        "nested": ["/not/a/repo/path.json", 1],
    }
    cited = cite_embedded_paths(value, data_root=tmp_path)
    assert isinstance(cited, dict)
    assert cited["path"] == "reports/pb2/universe.json"
    assert cited["nested"] == ["path.json", 1]


def test_the_paper_source_digest_is_stable_and_64_hex() -> None:
    digest = paper_source_digest(REPO)
    assert len(digest) == 64
    assert digest == paper_source_digest(REPO)
