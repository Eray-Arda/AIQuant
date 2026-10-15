"""Unit tests for the PB2 universe audit (``aiquant.crypto.universe_audit``) and its CLI.

The CLI runs end to end against a synthetic mini archive built under ``tmp_path``: two symbols,
three monthly headered 1h kline files each, PB1-style manifests, an ``exchangeInfo`` payload and
a FROZEN copy of ``specs/crypto_spec.yaml``. Two runs must produce byte-identical
``universe.json``/``universe.md``; the measured ``universe_runtime.json`` is deliberately outside
that pair (it carries wall-clock timings).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import zipfile
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.crypto.eligibility import (
    CoverageFlags,
    CryptoBar,
    EligibilityParameters,
    InstrumentSpec,
    UniverseResult,
    run_decisions,
)
from aiquant.crypto.instruments import (
    InstrumentError,
    SymbolMetadata,
    build_instrument,
)
from aiquant.crypto.spec import CryptoSpecNotFrozenError, load_crypto_spec
from aiquant.crypto.universe_audit import (
    CERTIFICATION_CAMPAIGNS,
    LIMITATIONS,
    REPORT_SCHEMA,
    ArchiveFeedFacts,
    UniverseRun,
    build_report,
    coverage_summaries,
    daily_bars_for_rows,
    exact_from_float,
    feed_facts_from_manifest,
    load_feed_manifests,
    main,
    metadata_map_from_exchange_info,
    read_json_file,
    render_markdown,
    resolve_exchange_info_snapshot,
    runtime_estimate,
    sha256_file,
    write_report,
    write_runtime,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
DAY_MS = 86_400_000
HOUR_MS = 3_600_000


# --- primitives ---------------------------------------------------------------------------------
def test_exact_from_float() -> None:
    assert exact_from_float(0.1) == Fraction("0.1")
    assert exact_from_float(12_000_000.0) == Fraction(12_000_000)
    assert exact_from_float(9999999.99) == Fraction("9999999.99")
    with pytest.raises(InstrumentError, match="finite"):
        exact_from_float(float("nan"))
    with pytest.raises(InstrumentError, match="finite"):
        exact_from_float(float("inf"))


def test_read_json_file(tmp_path: Path) -> None:
    path = tmp_path / "x.json"
    path.write_text('{"a": 1}', encoding="utf-8")
    assert read_json_file(path) == {"a": 1}
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(InstrumentError, match="not valid JSON"):
        read_json_file(path)


def test_sha256_file(tmp_path: Path) -> None:
    path = tmp_path / "x.bin"
    path.write_bytes(b"abc")
    assert sha256_file(path) == hashlib.sha256(b"abc").hexdigest()


# --- manifests ----------------------------------------------------------------------------------
def test_feed_facts_from_symbols() -> None:
    payload = {
        "symbols": [
            {
                "symbol": "AAUSDT",
                "files": 3,
                "row_count": 100,
                "first_period": "2023-11",
                "last_period": "2024-01",
                "first_open_time_utc": "2023-11-01T00:00:00.000000Z",
                "last_close_time_utc": "2024-01-31T23:59:59.999000Z",
                "schema_labels": ["label"],
            }
        ]
    }
    facts = feed_facts_from_manifest("klines", payload)
    assert facts["AAUSDT"].files == 3
    assert facts["AAUSDT"].row_count == 100
    assert facts["AAUSDT"].schema_labels == ("label",)


def test_feed_facts_from_entries_aggregates() -> None:
    payload = {
        "entries": [
            {"symbol": "AAUSDT", "period": "2023-11", "row_count": 10, "schema_label": "a"},
            {"symbol": "AAUSDT", "period": "2023-12", "row_count": 20, "schema_label": "b"},
            {"symbol": "BBUSDT", "period": "2023-11", "row_count": 5, "schema_label": "a"},
        ]
    }
    facts = feed_facts_from_manifest("klines", payload)
    assert facts["AAUSDT"].files == 2
    assert facts["AAUSDT"].row_count == 30
    assert facts["AAUSDT"].first_period == "2023-11"
    assert facts["AAUSDT"].last_period == "2023-12"
    assert facts["AAUSDT"].schema_labels == ("a", "b")
    assert facts["BBUSDT"].files == 1


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"symbols": [{"files": 1}]},
        {"symbols": ["nope"]},
        {"entries": ["nope"]},
        {"entries": [{"period": "2023-11"}]},
        {"symbols": [{"symbol": "AAUSDT", "files": "many"}]},
    ],
)
def test_feed_facts_rejections(payload: dict[str, Any]) -> None:
    with pytest.raises(InstrumentError):
        feed_facts_from_manifest("klines", payload)


def test_load_feed_manifests_requires_every_feed(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="klines"):
        load_feed_manifests(tmp_path)
    for feed in ("klines", "mark", "funding"):
        directory = tmp_path / feed
        directory.mkdir(parents=True)
        (directory / "archive_manifest.json").write_text(
            '{"symbols": [{"symbol": "AAUSDT", "files": 1}]}', encoding="utf-8"
        )
    manifests = load_feed_manifests(tmp_path)
    assert set(manifests) == {"klines", "mark", "funding"}
    (tmp_path / "klines" / "archive_manifest.json").write_text("[]", encoding="utf-8")
    with pytest.raises(InstrumentError, match="must be a mapping"):
        load_feed_manifests(tmp_path)


# --- exchangeInfo -------------------------------------------------------------------------------
def _exchange_symbol(symbol: str, base: str, *, status: str = "TRADING") -> dict[str, Any]:
    return {
        "symbol": symbol,
        "baseAsset": base,
        "quoteAsset": "USDT",
        "marginAsset": "USDT",
        "contractType": "PERPETUAL",
        "status": status,
        "onboardDate": 1_696_118_400_000,
        "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": "0.010"},
            {"filterType": "LOT_SIZE", "stepSize": "1"},
            {"filterType": "MIN_NOTIONAL", "notional": "5"},
        ],
    }


def test_metadata_map_from_exchange_info() -> None:
    payload = {"symbols": [_exchange_symbol("AAUSDT", "AA"), _exchange_symbol("BBUSDT", "BB")]}
    mapping = metadata_map_from_exchange_info(payload)
    assert set(mapping) == {"AAUSDT", "BBUSDT"}
    assert mapping["AAUSDT"].base_asset == "AA"
    with pytest.raises(InstrumentError, match="no 'symbols' list"):
        metadata_map_from_exchange_info({})
    with pytest.raises(InstrumentError, match="must be a mapping"):
        metadata_map_from_exchange_info({"symbols": ["nope"]})
    with pytest.raises(InstrumentError, match="duplicate exchangeInfo symbol"):
        metadata_map_from_exchange_info(
            {"symbols": [_exchange_symbol("AAUSDT", "AA"), _exchange_symbol("AAUSDT", "AA")]}
        )


# --- daily bars from hourly rows ----------------------------------------------------------------
class _Row:
    """A minimal stand-in for :class:`aiquant.adapters.binance_archive.KlineRow`."""

    def __init__(self, open_time_ms: int, close: float, quote_volume: float) -> None:
        self.open_time_ms = open_time_ms
        self.close = close
        self.quote_volume = quote_volume


def _day_rows(
    day: date, *, hours: int = 24, close: float = 100.0, hourly: float = 500_000.0
) -> list[_Row]:
    midnight = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
    start = int(midnight.timestamp() * 1000)
    return [_Row(start + index * HOUR_MS, close, hourly) for index in range(hours)]


def test_daily_bars_for_rows_complete_and_partial() -> None:
    rows = [
        *_day_rows(date(2024, 1, 1)),
        *_day_rows(date(2024, 1, 2), hours=23),
        *_day_rows(date(2024, 1, 3), close=0.0),
    ]
    bars = daily_bars_for_rows(rows)
    assert [bar.day for bar in bars] == [date(2024, 1, 1), date(2024, 1, 2), date(2024, 1, 3)]
    complete, partial, zero = bars
    assert complete.is_usable is True
    assert complete.hours == 24
    assert complete.quote_volume == Fraction(12_000_000)
    assert partial.is_usable is False
    assert partial.hours == 23
    assert zero.is_usable is False
    assert zero.close == 0


# --- report building ----------------------------------------------------------------------------
def _fixture_run(spec: Any, params: EligibilityParameters, tmp: Path) -> UniverseRun:
    symbol = "AAAUSDT"
    metadata = SymbolMetadata(
        symbol=symbol,
        base_asset="AAA",
        quote_asset="USDT",
        settlement_currency="USDT",
        contract_type="PERPETUAL",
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
        evidence_pointer="unit",
    )
    instrument = InstrumentSpec(
        record=record,
        metadata=metadata,
        coverage=CoverageFlags(klines=True, marks=True, funding=True),
    )
    start = date(2023, 10, 1)
    bars = tuple(
        CryptoBar(
            day=start + timedelta(days=offset),
            close=Fraction(100),
            quote_volume=Fraction(20_000_000),
            hours=24,
        )
        for offset in range((date(2024, 1, 31) - start).days + 1)
    )
    result: UniverseResult = run_decisions(
        params,
        (instrument,),
        {instrument.instrument_id: bars},
        (date(2024, 1, 31), date(2024, 2, 1)),
        in_scope_quote_assets=params.stablecoin_list,
        capture_marks=True,
    )
    manifests = {
        "klines": {
            symbol: ArchiveFeedFacts(
                feed="klines",
                symbol=symbol,
                files=3,
                row_count=2208,
                first_period="2023-11",
                last_period="2024-01",
                first_open_time_utc="2023-11-01T00:00:00.000000Z",
                last_close_time_utc="2024-01-31T23:59:59.999000Z",
                schema_labels=("label",),
            )
        },
        "mark": {},
        "funding": {},
    }
    coverage = coverage_summaries((instrument,), manifests, engine=result.engine)
    return UniverseRun(
        ledgers=result.decisions,
        instruments=(instrument,),
        coverage=coverage,
        parameters=params,
        spec_text={
            "path": str(SPEC_PATH),
            "status": str(spec.value("metadata.status")),
            "sha256": spec.sha256,
        },
        inputs={"klines_archive_manifest": "deadbeef"},
        survivor_status={symbol: "TRADING"},
        survivor_basis="status TRADING at snapshot time",
        detail_sha256="cafe",
    )


def test_build_report_structure_and_rendering(tmp_path: Path) -> None:
    spec = load_crypto_spec(SPEC_PATH)
    params = EligibilityParameters.from_spec(spec)
    run = _fixture_run(spec, params, tmp_path)
    report = build_report(run)
    assert report["schema"] == REPORT_SCHEMA
    assert report["header"]["spec"]["status"] == "FROZEN_v3"  # the live spec is v3
    assert report["header"]["dataset"]["decisions"] == 2
    assert report["header"]["dataset"]["membership_log"]["sha256"] == "cafe"
    assert report["header"]["dataset"]["membership_log"]["file"] is None  # no detail artefact
    assert report["header"]["parameters"]["eligibility.attribution_order"][0] == "archive_family"
    assert report["bias_diagnostic"]["label"] == "diagnostic_only"
    assert report["bias_diagnostic"]["headline_universe"] == "reconstructed"
    assert "never an alternative to select by Sharpe" in report["bias_diagnostic"]["statement"]
    assert report["limitations"] == list(LIMITATIONS)
    assert [d["decision_day"] for d in report["per_decision"]] == ["2024-01-31", "2024-02-01"]
    first = report["per_decision"][0]
    assert first["counts"]["eligible"] == 1
    # the committed summary keeps the membership count and its rank-band histogram; the ids
    # are in the gitignored membership log (header.dataset.membership_log)
    assert first["membership_count"] == 1
    assert first["membership_by_rank_band"] == [1, 0, 0, 0, 0]
    assert first["information_cutoff_day"] == "2024-01-30"
    assert first["excluded_notional"]["value_usd"] == "0"
    assert first["excluded_notional"]["contributor_count"] == 0
    assert first["counts"]["order_sensitive_count"] == 0
    assert first["bias_diagnostic"]["survivor_eligible_count"] == 1
    assert first["bias_diagnostic"]["reconstructed_eligible_count"] == 1
    assert report["coverage"][0]["klines_files"] == 3
    # the per-decision series IS the sequence of per_decision rows (no duplicate block)
    assert "series" not in report
    assert [d["counts"]["eligible"] for d in report["per_decision"]] == [1, 1]
    markdown = render_markdown(report)
    assert "# PB2 universe audit (Gate B1)" in markdown
    assert "## Per decision" in markdown
    assert "## Bias diagnostic (diagnostic only)" in markdown
    assert "diagnostic only" in markdown
    assert "## Coverage (source-by-instrument matrix)" in markdown
    assert "## Runtime estimate ([G p.33] Days 9-10)" in markdown
    assert "## Limitations" in markdown


def test_write_report_is_deterministic(tmp_path: Path) -> None:
    spec = load_crypto_spec(SPEC_PATH)
    params = EligibilityParameters.from_spec(spec)
    report = build_report(_fixture_run(spec, params, tmp_path))
    first = write_report(report, tmp_path / "one")
    second = write_report(report, tmp_path / "two")
    assert first == second
    assert (tmp_path / "one" / "universe.json").read_bytes() == (
        tmp_path / "two" / "universe.json"
    ).read_bytes()
    assert (tmp_path / "one" / "universe.md").read_bytes() == (
        tmp_path / "two" / "universe.md"
    ).read_bytes()
    # the JSON is sorted and carries no wall-clock text
    text = (tmp_path / "one" / "universe.json").read_text(encoding="utf-8")
    assert "generated_at" not in text
    assert "seconds" not in text


def test_runtime_estimate() -> None:
    estimate = runtime_estimate([0.5, 1.0, 1.5])
    assert estimate["decisions_timed"] == 3
    assert estimate["seconds_per_decision"]["median"] == 1.0
    assert estimate["seconds_full_sample"] == 3.0
    assert estimate["campaigns"] == CERTIFICATION_CAMPAIGNS == 400
    assert estimate["extrapolated_seconds"] == 1200.0
    assert estimate["extrapolated_hours"] == pytest.approx(1200 / 3600, abs=1e-4)
    assert "planning number" in estimate["note"]
    with pytest.raises(InstrumentError, match="at least one"):
        runtime_estimate([])
    with pytest.raises(InstrumentError, match="never negative"):
        runtime_estimate([-1.0])


def test_write_runtime(tmp_path: Path) -> None:
    digest = write_runtime(tmp_path, runtime_estimate([1.0]))
    path = tmp_path / "universe_runtime.json"
    assert path.is_file()
    assert digest == sha256_file(path)


def test_build_report_requires_decisions() -> None:
    spec = load_crypto_spec(SPEC_PATH)
    params = EligibilityParameters.from_spec(spec)
    empty = UniverseRun(
        ledgers=(),
        instruments=(),
        coverage=(),
        parameters=params,
        spec_text={"path": "x", "status": "DRAFT_v1", "sha256": "0"},
    )
    with pytest.raises(InstrumentError, match="at least one decision"):
        build_report(empty)


def test_coverage_summaries_without_engine() -> None:
    spec = load_crypto_spec(SPEC_PATH)
    params = EligibilityParameters.from_spec(spec)
    instrument = _minimal_instrument(params)
    manifests = {
        "klines": {
            "AAAUSDT": ArchiveFeedFacts(
                "klines", "AAAUSDT", 2, 10, "2024-01", "2024-02", None, None, ()
            )
        },
        "mark": {},
        "funding": {},
    }
    rows = coverage_summaries((instrument,), manifests)
    assert rows[0].klines is True
    assert rows[0].marks is False
    assert rows[0].funding is False
    assert rows[0].rows == 0


def _minimal_instrument(params: EligibilityParameters) -> InstrumentSpec:
    metadata = SymbolMetadata(
        symbol="AAAUSDT",
        base_asset="AAA",
        quote_asset="USDT",
        settlement_currency="USDT",
        contract_type="PERPETUAL",
        tick_size=Fraction("0.01"),
        lot_step=Fraction(1),
        onboard_date_utc=datetime(2023, 9, 1, tzinfo=UTC),
        status="TRADING",
        margin_type="linear",
    )
    record = build_instrument(
        "AAAUSDT",
        metadata,
        stablecoin_list=params.stablecoin_list,
        leveraged_pattern_list=params.leveraged_pattern_list,
        evidence_pointer="unit",
    )
    return InstrumentSpec(
        record=record,
        metadata=metadata,
        coverage=CoverageFlags(klines=True, marks=True, funding=True),
    )


# --- the CLI end to end -------------------------------------------------------------------------
_KLINES_HEADER = (
    "open_time,open,high,low,close,volume,close_time,quote_volume,count,"
    "taker_buy_volume,taker_buy_quote_volume,ignore"
)


def _zip_member_name(symbol: str, period: str) -> str:
    return f"{symbol}-1h-{period}.csv"


def _kline_csv(month: str, hourly_quote_volume: float) -> str:
    year, month_number = (int(part) for part in month.split("-"))
    first = date(year, month_number, 1)
    next_month = date(year + (month_number == 12), (month_number % 12) + 1, 1)
    lines = [_KLINES_HEADER]
    day = first
    while day < next_month:
        midnight = datetime.combine(day, datetime.min.time(), tzinfo=UTC)
        start = int(midnight.timestamp() * 1000)
        for hour in range(24):
            open_ms = start + hour * HOUR_MS
            lines.append(
                f"{open_ms},100.00,100.00,100.00,100.00,1.0,{open_ms + 3_599_999},"
                f"{hourly_quote_volume:.8f},1,0.5,{hourly_quote_volume / 2:.8f},0"
            )
        day += timedelta(days=1)
    return "\n".join(lines) + "\n"


def _write_zip(path: Path, symbol: str, period: str, text: str) -> None:
    """Write one monthly archive zip exactly as the venue names it (member inside the zip)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(_zip_member_name(symbol, period), text)


def _build_mini_archive(root: Path) -> Path:
    """A three-month, two-symbol synthetic PB1 output tree; returns the exchangeInfo path."""
    archive_root = root / "reports" / "pb1"
    raw_root = root / "raw"
    symbols = {"AAUSDT": 500_000.0, "BBUSDT": 200_000.0}
    klines_symbols: list[dict[str, Any]] = []
    klines_entries: list[dict[str, Any]] = []
    periods = ("2023-11", "2023-12", "2024-01")
    for index, (symbol, hourly) in enumerate(sorted(symbols.items())):
        snapshot_ids = []
        for period in periods:
            digest = hashlib.sha256(f"{symbol}-{period}".encode()).hexdigest()
            snapshot_id = f"binance-{digest[:16]}"
            snapshot_ids.append(snapshot_id)
            # WP1 raw-zone layout: raw/<provider>/<snapshot_id>/<file> (SnapshotStore)
            _write_zip(
                raw_root / "binance" / snapshot_id / f"{symbol}-1h-{period}.zip",
                symbol,
                period,
                _kline_csv(period, hourly),
            )
            klines_entries.append(
                {
                    "feed": "um_klines",
                    "symbol": symbol,
                    "period": period,
                    "period_kind": "month",
                    "snapshot_id": snapshot_id,
                    "row_count": 24,
                    "schema_label": "binance-um-klines-1h-headered-12col-ms-v1",
                }
            )
        klines_symbols.append(
            {
                "feed": "um_klines",
                "symbol": symbol,
                "files": len(periods),
                "row_count": 24 * 31 * len(periods),
                "first_period": periods[0],
                "last_period": periods[-1],
                "first_open_time_utc": "2023-11-01T00:00:00.000000Z",
                "last_close_time_utc": "2024-01-31T23:59:59.999000Z",
                "schema_labels": ["binance-um-klines-1h-headered-12col-ms-v1"],
            }
        )
        _ = index
    for feed in ("mark", "funding"):
        directory = archive_root / feed
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "archive_manifest.json").write_text(
            json.dumps(
                {
                    "provider": "binance",
                    "schema": "pb1_archive_manifest_v1",
                    "symbols": [
                        {
                            "feed": feed,
                            "symbol": symbol,
                            "files": 3,
                            "row_count": 93,
                            "first_period": periods[0],
                            "last_period": periods[-1],
                            "first_open_time_utc": None,
                            "last_close_time_utc": None,
                            "schema_labels": [],
                        }
                        for symbol in sorted(symbols)
                    ],
                }
            ),
            encoding="utf-8",
        )
    klines_directory = archive_root / "klines"
    klines_directory.mkdir(parents=True, exist_ok=True)
    (klines_directory / "archive_manifest.json").write_text(
        json.dumps(
            {
                "provider": "binance",
                "schema": "pb1_archive_manifest_v1",
                "symbols": klines_symbols,
                "entries": klines_entries,
            }
        ),
        encoding="utf-8",
    )
    exchange_info = root / "exchangeInfo.json"
    exchange_info.write_text(
        json.dumps(
            {
                "symbols": [
                    _exchange_symbol("AAUSDT", "AA"),
                    _exchange_symbol("BBUSDT", "BB", status="CLOSED"),
                ]
            }
        ),
        encoding="utf-8",
    )
    return exchange_info


def _frozen_spec_copy(root: Path) -> Path:
    """A copy of the (now FROZEN_v3) real spec, for the frozen-loader round trip."""
    text = SPEC_PATH.read_text(encoding="utf-8")
    assert 'value: "FROZEN_v3"' in text
    path = root / "crypto_spec_frozen.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _draft_spec_copy(root: Path, status: str = "DRAFT_v1") -> Path:
    """A copy whose status is not FROZEN_v3 (the refusal path)."""
    text = SPEC_PATH.read_text(encoding="utf-8")
    edited = text.replace('value: "FROZEN_v3"', f'value: "{status}"', 1)
    assert edited != text
    path = root / f"crypto_spec_{status}.yaml"
    path.write_text(edited, encoding="utf-8")
    return path


def test_cli_end_to_end_is_deterministic(tmp_path: Path) -> None:
    root = tmp_path / "world"
    root.mkdir()
    exchange_info = _build_mini_archive(root)
    spec = _frozen_spec_copy(root)
    common = [
        "--spec",
        str(spec),
        "--archive-root",
        str(root / "reports" / "pb1"),
        "--raw-root",
        str(root / "raw"),
        "--exchange-info",
        str(exchange_info),
    ]
    out_one = tmp_path / "out_one"
    out_two = tmp_path / "out_two"
    detail = tmp_path / "detail"
    assert (
        main(
            [
                *common,
                "--out-dir",
                str(out_one),
                "--detail-dir",
                str(detail),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                *common,
                "--out-dir",
                str(out_two),
                "--detail-dir",
                str(tmp_path / "detail_two"),
            ]
        )
        == 0
    )
    assert (out_one / "universe.json").read_bytes() == (out_two / "universe.json").read_bytes()
    assert (out_one / "universe.md").read_bytes() == (out_two / "universe.md").read_bytes()
    report = json.loads((out_one / "universe.json").read_text(encoding="utf-8"))
    assert report["schema"] == REPORT_SCHEMA
    assert report["header"]["spec"]["status"] == "FROZEN_v3"
    assert report["header"]["dataset"]["decisions"] == 3
    membership_log = report["header"]["dataset"]["membership_log"]
    assert membership_log["file"] == "membership_log.jsonl.gz"
    assert membership_log["default_directory"] == "data/reports/pb2"
    assert membership_log["sha256"] == sha256_file(detail / "membership_log.jsonl.gz")
    assert membership_log["rows"] == 6
    assert report["header"]["inputs"]["exchange_info"] == sha256_file(exchange_info)
    assert [d["decision_day"] for d in report["per_decision"]] == [
        "2024-01-30",
        "2024-01-31",
        "2024-02-01",
    ]
    first = report["per_decision"][0]
    assert first["counts"]["instruments_screened"] == 2
    assert first["counts"]["eligible"] == 1
    assert first["membership_count"] == 1
    assert first["membership_by_rank_band"] == [1, 0, 0, 0, 0]
    assert first["counts"]["by_primary_reason"] == {"below_median_daily_quote_volume": 1}
    assert first["excluded_notional"]["value_usd"] == "4800000"
    assert first["benchmark"]["status"] == "suspended"
    coverage = {row["instrument_id"]: row for row in report["coverage"]}
    assert coverage["binance_usdm:AAUSDT"]["klines_files"] == 3
    assert coverage["binance_usdm:AAUSDT"]["marks"] is True
    assert coverage["binance_usdm:BBUSDT"]["funding"] is True
    runtime = json.loads((out_one / "universe_runtime.json").read_text(encoding="utf-8"))
    assert runtime["decisions_timed"] == 3
    assert runtime["campaigns"] == 400
    # the membership log is deterministic gzip (mtime 0): same bytes across runs
    assert (detail / "membership_log.jsonl.gz").read_bytes() == (
        tmp_path / "detail_two" / "membership_log.jsonl.gz"
    ).read_bytes()
    with gzip.open(detail / "membership_log.jsonl.gz", "rt", encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle]
    assert len(rows) == 6
    assert {row["instrument_id"] for row in rows} == {"binance_usdm:AAUSDT", "binance_usdm:BBUSDT"}
    assert rows[1]["primary_reason"] == "below_median_daily_quote_volume"
    assert rows[0]["eligible"] is True
    assert rows[0]["lagged_liquidity_rank"] == 1
    # the detail log carries what the committed summary drops (the size-discipline split)
    assert rows[0]["median_daily_quote_volume_usd"] == "12000000"
    assert rows[0]["observed_usable_daily_bars"] == 90  # 2023-11-01..2024-01-29
    assert rows[0]["order_sensitive"] is False
    assert rows[1]["order_sensitive"] is False
    assert rows[1]["median_daily_quote_volume_usd"] == "4800000"


def test_cli_requires_a_frozen_spec(tmp_path: Path) -> None:
    root = tmp_path / "world"
    root.mkdir()
    exchange_info = _build_mini_archive(root)
    for status in ("DRAFT_v1", "FROZEN_v1"):
        draft = _draft_spec_copy(root, status)
        with pytest.raises(CryptoSpecNotFrozenError, match="FROZEN_v3"):
            main(
                [
                    "--spec",
                    str(draft),
                    "--archive-root",
                    str(root / "reports" / "pb1"),
                    "--raw-root",
                    str(root / "raw"),
                    "--exchange-info",
                    str(exchange_info),
                    "--out-dir",
                    str(tmp_path / "out"),
                    "--detail-dir",
                    str(tmp_path / "detail"),
                ]
            )


def test_cli_requires_an_exchange_info_payload(tmp_path: Path) -> None:
    root = tmp_path / "world"
    root.mkdir()
    _build_mini_archive(root)
    spec = _frozen_spec_copy(root)
    with pytest.raises(SystemExit, match="no exchangeInfo payload"):
        main(
            [
                "--spec",
                str(spec),
                "--archive-root",
                str(root / "reports" / "pb1"),
                "--raw-root",
                str(root / "raw"),
                "--out-dir",
                str(tmp_path / "out"),
                "--detail-dir",
                str(tmp_path / "detail"),
            ]
        )


def test_cli_max_symbols_and_explicit_span(tmp_path: Path) -> None:
    root = tmp_path / "world"
    root.mkdir()
    exchange_info = _build_mini_archive(root)
    spec = _frozen_spec_copy(root)
    assert (
        main(
            [
                "--spec",
                str(spec),
                "--archive-root",
                str(root / "reports" / "pb1"),
                "--raw-root",
                str(root / "raw"),
                "--exchange-info",
                str(exchange_info),
                "--max-symbols",
                "1",
                "--start-day",
                "2024-02-01",
                "--end-day",
                "2024-02-02",
                "--out-dir",
                str(tmp_path / "out"),
                "--detail-dir",
                str(tmp_path / "detail"),
            ]
        )
        == 0
    )
    report = json.loads((tmp_path / "out" / "universe.json").read_text(encoding="utf-8"))
    assert report["header"]["dataset"]["instruments"] == 1
    assert report["header"]["dataset"]["decisions"] == 2
    assert {row["instrument_id"] for row in report["coverage"]} == {"binance_usdm:AAUSDT"}


def test_cli_duplicate_raw_files_rejected(tmp_path: Path) -> None:
    root = tmp_path / "world"
    root.mkdir()
    _build_mini_archive(root)
    spec = _frozen_spec_copy(root)
    raw_root = root / "raw"
    snapshot = next(iter(sorted((raw_root / "binance").iterdir())))
    (snapshot / "second.zip").write_bytes(b"nope")
    with pytest.raises(InstrumentError, match="expected exactly one raw file"):
        main(
            [
                "--spec",
                str(spec),
                "--archive-root",
                str(root / "reports" / "pb1"),
                "--raw-root",
                str(raw_root),
                "--exchange-info",
                str(root / "exchangeInfo.json"),
                "--out-dir",
                str(tmp_path / "out"),
                "--detail-dir",
                str(tmp_path / "detail"),
            ]
        )


def test_resolve_exchange_info_snapshot_round_trip(tmp_path: Path) -> None:
    from aiquant.registry.sqlite_events import Registry
    from aiquant.storage.snapshot import SnapshotStore

    registry_path = tmp_path / "registry.sqlite"
    raw_root = tmp_path / "raw"
    payload = json.dumps({"symbols": [_exchange_symbol("AAUSDT", "AA")]})
    with Registry(registry_path) as registry:
        store = SnapshotStore(registry, raw_root)
        record = store.ingest_file(
            "binance",
            payload.encode("utf-8"),
            url="https://fapi.binance.com/fapi/v1/exchangeInfo",
            fetched_at_utc=datetime(2024, 1, 1, tzinfo=UTC),
            schema_version="binance-um-exchangeinfo-json-current_only-v1",
            license_note="test",
            adapter_commit="0" * 40,
            coverage_note="current_only test",
            original_filename="exchange_info.json",
            row_count=1,
        )
        snapshot = record.snapshot_id
    path, record = resolve_exchange_info_snapshot(registry_path, snapshot, raw_root)
    assert path.read_text(encoding="utf-8") == payload
    assert record.schema_version.endswith("current_only-v1")
    with pytest.raises(InstrumentError, match="no snapshot"):
        resolve_exchange_info_snapshot(registry_path, "binance-0000000000000000", raw_root)


def test_daily_bars_from_the_cli_are_exact(tmp_path: Path) -> None:
    """The CLI's daily bars carry exact Fractions and the 24-slot rule."""
    import zipfile as _zipfile

    root = tmp_path / "world"
    root.mkdir()
    _build_mini_archive(root)
    zip_path = next((root / "raw" / "binance").glob("*/AAUSDT-1h-2023-11.zip"))
    with _zipfile.ZipFile(zip_path) as archive:
        text = archive.read(archive.namelist()[0]).decode("utf-8")

    from aiquant.adapters.binance_archive import Feed, parse_kline_csv

    parsed = parse_kline_csv(Feed.UM_KLINES, text, "AAUSDT-1h-2023-11.csv")
    bars = daily_bars_for_rows(parsed.rows)
    assert len(bars) == 30
    assert all(bar.hours == 24 for bar in bars)
    assert all(bar.quote_volume == Fraction(12_000_000) for bar in bars)
    assert bars[0].day == date(2023, 11, 1)
