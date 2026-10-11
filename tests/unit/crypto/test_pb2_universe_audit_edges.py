"""Additional PB2 coverage tests: manifest parsing corners, report edge cases, CLI error paths."""

from __future__ import annotations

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
    run_decisions,
)
from aiquant.crypto.instruments import (
    InstrumentError,
    SymbolMetadata,
    build_instrument,
    metadata_verdict,
)
from aiquant.crypto.spec import load_crypto_spec
from aiquant.crypto.universe_audit import (
    ArchiveFeedFacts,
    UniverseRun,
    build_report,
    coverage_summaries,
    feed_facts_from_manifest,
    main,
    metadata_map_from_exchange_info,
    render_markdown,
)

from . import test_pb2_universe_audit as base  # type: ignore[import-not-found]

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"


# --- manifest corners ---------------------------------------------------------------------------
def test_feed_facts_rejects_a_negative_file_count() -> None:
    with pytest.raises(InstrumentError, match="non-negative"):
        ArchiveFeedFacts("klines", "AAUSDT", -1, None, None, None, None, None, ())


def test_int_or_zero_accepts_numeric_strings_and_rejects_bools() -> None:
    payload = {"symbols": [{"symbol": "AAUSDT", "files": "3", "row_count": "10"}]}
    facts = feed_facts_from_manifest("klines", payload)
    assert facts["AAUSDT"].files == 3
    assert facts["AAUSDT"].row_count == 10
    with pytest.raises(InstrumentError, match="not a bool"):
        feed_facts_from_manifest("klines", {"symbols": [{"symbol": "AA", "files": True}]})
    with pytest.raises(InstrumentError, match="not an integer"):
        feed_facts_from_manifest("klines", {"symbols": [{"symbol": "AA", "files": "many"}]})


def test_metadata_map_rejects_non_mapping_entries() -> None:
    with pytest.raises(InstrumentError, match="symbol entry must be a mapping"):
        metadata_map_from_exchange_info({"symbols": ["AAUSDT"]})


# --- report edge cases --------------------------------------------------------------------------
def _two_instrument_run(params: EligibilityParameters) -> UniverseRun:
    symbols = ("AAAUSDT", "BBBUSDT")
    specs = []
    for symbol in symbols:
        metadata = SymbolMetadata(
            symbol=symbol,
            base_asset=symbol[:-4],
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
        specs.append(
            InstrumentSpec(
                record=record,
                metadata=metadata,
                coverage=CoverageFlags(klines=True, marks=True, funding=True),
            )
        )
    start = date(2023, 10, 1)

    def stream(end: date) -> tuple[CryptoBar, ...]:
        return tuple(
            CryptoBar(
                day=start + timedelta(days=offset),
                close=Fraction(100),
                quote_volume=Fraction(20_000_000),
                hours=24,
            )
            for offset in range((end - start).days + 1)
        )

    result = run_decisions(
        params,
        tuple(specs),
        {
            "binance_usdm:AAAUSDT": stream(date(2024, 1, 31)),
            "binance_usdm:BBBUSDT": stream(date(2024, 1, 30)),
        },
        (date(2024, 1, 31), date(2024, 2, 1)),
        in_scope_quote_assets=params.stablecoin_list,
    )
    return UniverseRun(
        ledgers=result.decisions,
        instruments=tuple(specs),
        coverage=coverage_summaries(tuple(specs), {}),
        parameters=params,
        spec_text={"path": "x", "status": "DRAFT_v1", "sha256": "0"},
        inputs={},
        survivor_status={"AAAUSDT": "TRADING", "BBBUSDT": "TRADING"},
        survivor_basis="status",
        detail_sha256=None,
    )


def test_report_with_a_fractional_turnover_and_no_detail_hash() -> None:
    spec = load_crypto_spec(SPEC_PATH)
    params = EligibilityParameters.from_spec(spec)
    report = build_report(_two_instrument_run(params))
    assert report["header"]["dataset"]["membership_log"]["sha256"] is None
    assert [d["counts"]["eligible"] for d in report["per_decision"]] == [2, 1]
    turnover = [d["turnover"] for d in report["per_decision"] if d["turnover"] is not None]
    assert len(turnover) == 1
    assert turnover[0]["rank_turnover"] == "1/2"
    assert turnover[0]["left_ids"] == ["binance_usdm:BBBUSDT"]
    assert report["per_decision"][1]["excluded_notional"]["value_usd"] == "0"
    markdown = render_markdown(report)
    assert "| 2024-02-01 |" in markdown
    assert "membership log sha256" not in markdown


# --- CLI error paths ----------------------------------------------------------------------------
def _cli_world(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "world"
    root.mkdir()
    exchange_info = base._build_mini_archive(root)
    spec = base._frozen_spec_copy(root)
    return root, exchange_info, spec


def _run_cli(root: Path, exchange_info: Path, spec: Path, extra: list[str]) -> int:
    return main(
        [
            "--spec",
            str(spec),
            "--archive-root",
            str(root / "reports" / "pb1"),
            "--raw-root",
            str(root / "raw"),
            "--exchange-info",
            str(exchange_info),
            "--out-dir",
            str(root / "out"),
            "--detail-dir",
            str(root / "detail"),
            *extra,
        ]
    )


def test_cli_rejects_an_empty_symbol_set(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    with pytest.raises(InstrumentError, match="no measured kline symbols"):
        _run_cli(root, exchange_info, spec, ["--max-symbols", "0"])


def test_cli_rejects_a_non_mapping_payload(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    exchange_info.write_text("[]", encoding="utf-8")
    with pytest.raises(InstrumentError, match="payload must be a mapping"):
        _run_cli(root, exchange_info, spec, [])


def test_cli_rejects_a_manifest_without_entries(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    manifest_path = root / "reports" / "pb1" / "klines" / "archive_manifest.json"
    payload: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload.pop("entries")
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(InstrumentError, match="no entries list"):
        _run_cli(root, exchange_info, spec, [])


def test_cli_rejects_a_non_mapping_entry(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    manifest_path = root / "reports" / "pb1" / "klines" / "archive_manifest.json"
    payload: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["entries"].append("nope")
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(InstrumentError, match="entry must be a mapping"):
        _run_cli(root, exchange_info, spec, [])


def test_cli_screens_a_symbol_without_files(tmp_path: Path) -> None:
    """A listed symbol with no kline file is screened (PD26 coverage false), not skipped."""
    root, exchange_info, spec = _cli_world(tmp_path)
    manifest_path = root / "reports" / "pb1" / "klines" / "archive_manifest.json"
    payload: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["symbols"].append({"symbol": "CCUSDT", "files": 0})
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    assert _run_cli(root, exchange_info, spec, []) == 0
    report = json.loads((root / "out" / "universe.json").read_text(encoding="utf-8"))
    first = report["per_decision"][0]
    assert first["counts"]["instruments_screened"] == 3
    assert first["membership_count"] == 1  # CCUSDT is not eligible
    coverage = {row["instrument_id"]: row for row in report["coverage"]}
    assert coverage["binance_usdm:CCUSDT"]["klines"] is False
    assert coverage["binance_usdm:CCUSDT"]["klines_files"] == 0


def test_cli_rejects_missing_bar_timestamps(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    manifest_path = root / "reports" / "pb1" / "klines" / "archive_manifest.json"
    payload: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    for row in payload["symbols"]:
        row["first_open_time_utc"] = None
        row["last_close_time_utc"] = None
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(InstrumentError, match="no usable first/last bar timestamps"):
        _run_cli(root, exchange_info, spec, [])


def test_cli_rejects_an_empty_decision_span(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    with pytest.raises(InstrumentError, match="decision span is empty"):
        _run_cli(
            root,
            exchange_info,
            spec,
            ["--start-day", "2024-02-05", "--end-day", "2024-02-04"],
        )


def test_cli_rejects_an_entry_without_a_snapshot(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    manifest_path = root / "reports" / "pb1" / "klines" / "archive_manifest.json"
    payload: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["entries"][0].pop("snapshot_id")
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(InstrumentError, match="no snapshot_id"):
        _run_cli(root, exchange_info, spec, [])


def test_cli_rejects_a_non_zip_raw_file(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    manifest_path = root / "reports" / "pb1" / "klines" / "archive_manifest.json"
    payload: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    snapshot_id = payload["entries"][0]["snapshot_id"]
    member = next((root / "raw" / "binance" / snapshot_id).glob("*.zip"))
    member.rename(member.with_suffix(".csv"))
    with pytest.raises(InstrumentError, match="expected the archive zip member"):
        _run_cli(root, exchange_info, spec, [])


def test_cli_rejects_a_multi_member_zip(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    manifest_path = root / "reports" / "pb1" / "klines" / "archive_manifest.json"
    payload: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    snapshot_id = payload["entries"][0]["snapshot_id"]
    member = next((root / "raw" / "binance" / snapshot_id).glob("*.zip"))
    with zipfile.ZipFile(member, "a") as archive:
        archive.writestr("extra.csv", "1")
    with pytest.raises(InstrumentError, match="expected exactly one zip member"):
        _run_cli(root, exchange_info, spec, [])


def test_cli_derives_the_base_asset_when_exchange_info_lacks_it(tmp_path: Path) -> None:
    root, exchange_info, spec = _cli_world(tmp_path)
    payload = json.loads(exchange_info.read_text(encoding="utf-8"))
    for row in payload["symbols"]:
        row.pop("baseAsset")
    exchange_info.write_text(json.dumps(payload), encoding="utf-8")
    assert _run_cli(root, exchange_info, spec, []) == 0
    report = json.loads((root / "out" / "universe.json").read_text(encoding="utf-8"))
    instruments = {row["symbol"]: row for row in report["instruments"]}
    assert instruments["AAUSDT"]["base_asset"] == "AA"
    assert report["per_decision"][0]["counts"]["eligible"] == 1


def test_cli_accepts_a_registry_snapshot(tmp_path: Path) -> None:
    from aiquant.registry.sqlite_events import Registry
    from aiquant.storage.snapshot import SnapshotStore

    root, exchange_info, spec = _cli_world(tmp_path)
    registry_path = root / "registry.sqlite"
    raw_root = root / "raw"
    with Registry(registry_path) as registry:
        store = SnapshotStore(registry, raw_root)
        record = store.ingest_file(
            "binance",
            exchange_info.read_bytes(),
            url="https://fapi.binance.com/fapi/v1/exchangeInfo",
            fetched_at_utc=datetime(2024, 2, 1, tzinfo=UTC),
            schema_version="binance-um-exchangeinfo-json-current_only-v1",
            license_note="test",
            adapter_commit="0" * 40,
            coverage_note="current_only test",
            original_filename="exchange_info.json",
            row_count=1,
        )
    assert (
        main(
            [
                "--spec",
                str(spec),
                "--archive-root",
                str(root / "reports" / "pb1"),
                "--raw-root",
                str(raw_root),
                "--exchange-info-snapshot",
                record.snapshot_id,
                "--registry",
                str(registry_path),
                "--out-dir",
                str(root / "out"),
                "--detail-dir",
                str(root / "detail"),
            ]
        )
        == 0
    )
    report = json.loads((root / "out" / "universe.json").read_text(encoding="utf-8"))
    assert "snapshot binance-" in report["header"]["inputs"]["exchange_info_note"]


def test_cli_classifies_a_missing_archive_month_as_outage(tmp_path: Path) -> None:
    """[G p.14]: a gap is classified from source evidence (a missing month is a broken archive)."""
    root, exchange_info, spec = _cli_world(tmp_path)
    manifest_path = root / "reports" / "pb1" / "klines" / "archive_manifest.json"
    payload: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    payload["entries"] = [
        entry
        for entry in payload["entries"]
        if not (
            (entry["symbol"] == "BBUSDT" and entry["period"] == "2023-12")
            or (entry["symbol"] == "AAUSDT" and entry["period"] == "2024-01")
        )
    ]
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")
    assert _run_cli(root, exchange_info, spec, ["--max-symbols", "2"]) == 0
    report = json.loads((root / "out" / "universe.json").read_text(encoding="utf-8"))
    coverage = {row["instrument_id"]: row for row in report["coverage"]}
    # a missing month INSIDE the observed range is a broken archive (outage)
    assert coverage["binance_usdm:BBUSDT"]["absent_days_by_reason"] == {"outage": 31}
    # days after the last archived bar are the observed end, unverified (terminated)
    assert coverage["binance_usdm:AAUSDT"]["absent_days_by_reason"] == {"terminated": 31}


def test_cli_retains_a_delisted_instrument_with_archive_metadata(tmp_path: Path) -> None:
    """PB2 follow-up: a symbol absent from exchangeInfo keeps archive-derived metadata and is
    retained (no survivor bias); its specs are the same-quote conservative maxima, flagged."""
    root, exchange_info, spec = _cli_world(tmp_path)
    payload = json.loads(exchange_info.read_text(encoding="utf-8"))
    payload["symbols"] = [row for row in payload["symbols"] if row["symbol"] != "AAUSDT"]
    # make the surviving current instrument coarser so the maxima are observable
    for row in payload["symbols"]:
        row["filters"] = [
            {"filterType": "PRICE_FILTER", "tickSize": "0.5"},
            {"filterType": "LOT_SIZE", "stepSize": "10"},
            {"filterType": "MIN_NOTIONAL", "notional": "100"},
        ]
    exchange_info.write_text(json.dumps(payload), encoding="utf-8")
    assert _run_cli(root, exchange_info, spec, []) == 0
    report = json.loads((root / "out" / "universe.json").read_text(encoding="utf-8"))
    instruments = {row["symbol"]: row for row in report["instruments"]}
    retained = instruments["AAUSDT"]
    assert retained["metadata_source"] == "archive_derived"
    assert retained["tick_size"] == "0.5"  # the coarsest tick of the same-quote instruments
    assert retained["lot_step"] == "10"
    assert retained["min_notional"] == "100"
    assert retained["current_spec_applied_to_history"] is False
    assert retained["derived_spec_defaults"] is True
    # the frozen basis note is published once in the header definitions, not per instrument
    assert "derived_spec_note" not in retained
    assert "execution-conservative" in report["definitions"]["archive_derived_specs"]
    assert instruments["BBUSDT"]["metadata_source"] == "current_exchange_info"
    first = report["per_decision"][0]
    assert first["counts"]["eligible_by_metadata_source"] == {"archive_derived": 1}
    assert first["bias_diagnostic"]["delisted_with_archive_metadata_retained"] == 1
    assert first["bias_diagnostic"]["survivor_eligible_count"] == 0  # the survivor view loses it
    assert first["bias_diagnostic"]["reconstructed_eligible_count"] == 1
    markdown = (root / "out" / "universe.md").read_text(encoding="utf-8")
    assert "eligible archive-derived" in markdown
    assert "delisted-with-archive-metadata retained" in markdown


def test_cli_archive_tier_is_deterministic(tmp_path: Path) -> None:
    """Two runs with an archive-derived instrument stay byte-identical."""
    root, exchange_info, spec = _cli_world(tmp_path)
    payload = json.loads(exchange_info.read_text(encoding="utf-8"))
    payload["symbols"] = [row for row in payload["symbols"] if row["symbol"] != "AAUSDT"]
    exchange_info.write_text(json.dumps(payload), encoding="utf-8")
    assert _run_cli(root, exchange_info, spec, []) == 0
    first_json = (root / "out" / "universe.json").read_bytes()
    first_md = (root / "out" / "universe.md").read_bytes()
    assert _run_cli(root, exchange_info, spec, []) == 0
    assert (root / "out" / "universe.json").read_bytes() == first_json
    assert (root / "out" / "universe.md").read_bytes() == first_md


def test_archive_derived_or_null_branches() -> None:
    """The archive tier applies only to a plain perpetual with a quote and a first bar."""
    from aiquant.crypto.universe_audit import (
        ArchiveFeedFacts,
        _archive_derived_or_null,
    )

    def facts(first: str | None) -> ArchiveFeedFacts:
        return ArchiveFeedFacts("klines", "X", 1, 1, "2021-01", "2021-01", first, None, ())

    current = [
        SymbolMetadata(
            symbol="AAAUSDT",
            base_asset="AAA",
            quote_asset="USDT",
            settlement_currency="USDT",
            contract_type="PERPETUAL",
            tick_size=Fraction("0.01"),
            lot_step=Fraction(1),
            onboard_date_utc=None,
            status="TRADING",
        )
    ]
    first = "2021-01-05T00:00:00.000000Z"
    # a plain perpetual with a known first bar -> archive tier
    derived = _archive_derived_or_null("DEADUSDT", facts(first), current, "note")
    assert derived.metadata_source.value == "archive_derived"
    assert derived.onboard_date_utc == datetime(2021, 1, 5, tzinfo=UTC)
    # a dated-delivery symbol keeps null metadata (the family stage decides)
    dated = _archive_derived_or_null("DEADUSDT_210625", facts(first), current, "note")
    assert dated.metadata_source.value == "current_exchange_info"
    assert dated.base_asset is None
    assert metadata_verdict(dated, datetime(2024, 1, 1, tzinfo=UTC)).valid is False
    # no first archived bar -> null metadata
    assert _archive_derived_or_null("DEADUSDT", facts(None), current, "note").base_asset is None
    # no resolvable quote -> null metadata
    no_quote = _archive_derived_or_null("DEADU", facts(first), current, "note")
    assert no_quote.base_asset is None
    # a quote with no current instrument -> archive tier without derived defaults (fails closed)
    usdc = _archive_derived_or_null("DEADUSDC", facts(first), current, "note")
    assert usdc.metadata_source.value == "archive_derived"
    assert usdc.derived_defaults is None


def test_cli_fails_closed_when_no_derived_defaults_exist(tmp_path: Path) -> None:
    """A delisted symbol quoted in a stablecoin with no current same-quote instrument is excluded
    with invalid_or_missing_metadata/derived_defaults_unavailable, never given guessed specs."""
    from aiquant.crypto.instruments import DERIVED_DEFAULTS_UNAVAILABLE
    from aiquant.crypto.universe_audit import (
        ArchiveFeedFacts,
        _archive_derived_or_null,
    )

    facts = ArchiveFeedFacts(
        "klines", "X", 1, 1, "2021-01", "2021-01", "2021-01-05T00:00:00.000000Z", None, ()
    )
    metadata = _archive_derived_or_null("DEADUSDC", facts, [], "note")
    verdict = metadata_verdict(
        metadata, datetime(2024, 1, 1, tzinfo=UTC), in_scope_quote_assets=("USDT", "USDC")
    )
    assert verdict.valid is False
    assert DERIVED_DEFAULTS_UNAVAILABLE in verdict.missing_fields


def test_cli_excludes_a_tradifi_contract_family(tmp_path: Path) -> None:
    """v2: a TRADIFI_PERPETUAL row in the live snapshot is out of scope, counted and published."""
    root, exchange_info, spec = _cli_world(tmp_path)
    payload = json.loads(exchange_info.read_text(encoding="utf-8"))
    for row in payload["symbols"]:
        if row["symbol"] == "BBUSDT":
            row["contractType"] = "TRADIFI_PERPETUAL"
    exchange_info.write_text(json.dumps(payload), encoding="utf-8")
    assert _run_cli(root, exchange_info, spec, []) == 0
    report = json.loads((root / "out" / "universe.json").read_text(encoding="utf-8"))
    counts = report["contract_family_counts"]
    assert counts["instruments"] == {"crypto_perpetual": 1, "tradifi_perpetual": 1}
    assert counts["excluded_by_reason"] == {
        "non_crypto_contract_type": 1,
        "not_perpetual_dated_delivery": 0,
    }
    first = report["per_decision"][0]
    assert first["counts"]["by_primary_reason"] == {"non_crypto_contract_type": 1}
    assert first["membership_count"] == 1
    instruments = {row["symbol"]: row for row in report["instruments"]}
    assert instruments["BBUSDT"]["contract_family"] == "tradifi_perpetual"
    assert instruments["BBUSDT"]["contract_family_reason"] == "non_crypto_contract_type"
    assert instruments["AAUSDT"]["contract_family"] == "crypto_perpetual"
    markdown = (root / "out" / "universe.md").read_text(encoding="utf-8")
    assert "contract families: crypto_perpetual 1, tradifi_perpetual 1" in markdown


def test_cli_quarterly_contract_type_is_dated_delivery(tmp_path: Path) -> None:
    """v2: a CURRENT_QUARTER row on a plain symbol is the dated-delivery family."""
    root, exchange_info, spec = _cli_world(tmp_path)
    payload = json.loads(exchange_info.read_text(encoding="utf-8"))
    for row in payload["symbols"]:
        if row["symbol"] == "BBUSDT":
            row["contractType"] = "CURRENT_QUARTER"
    exchange_info.write_text(json.dumps(payload), encoding="utf-8")
    assert _run_cli(root, exchange_info, spec, []) == 0
    report = json.loads((root / "out" / "universe.json").read_text(encoding="utf-8"))
    assert report["contract_family_counts"]["instruments"] == {
        "crypto_perpetual": 1,
        "quarterly": 1,
    }
    first = report["per_decision"][0]
    assert first["counts"]["by_primary_reason"] == {"not_perpetual_dated_delivery": 1}


def test_cli_unknown_contract_type_fails_closed(tmp_path: Path) -> None:
    """v2: an unlisted contract type is excluded (invalid_or_missing_metadata), never a crash."""
    root, exchange_info, spec = _cli_world(tmp_path)
    payload = json.loads(exchange_info.read_text(encoding="utf-8"))
    for row in payload["symbols"]:
        if row["symbol"] == "AAUSDT":  # the liquid instrument: the metadata stage is the primary
            row["contractType"] = "FUTURE_FAMILY"
    exchange_info.write_text(json.dumps(payload), encoding="utf-8")
    assert _run_cli(root, exchange_info, spec, []) == 0
    report = json.loads((root / "out" / "universe.json").read_text(encoding="utf-8"))
    assert report["contract_family_counts"]["instruments"] == {
        "crypto_perpetual": 1,
        "unknown": 1,
    }
    first = report["per_decision"][0]
    assert first["counts"]["eligible"] == 0
    assert first["counts"]["by_primary_reason"] == {
        "invalid_or_missing_metadata": 1,
        "below_median_daily_quote_volume": 1,
    }
    instruments = {row["symbol"]: row for row in report["instruments"]}
    assert instruments["AAUSDT"]["contract_type"] == "FUTURE_FAMILY"
    assert instruments["AAUSDT"]["contract_family"] == "unknown"


def test_raw_root_resolves_under_the_provider_segment(tmp_path: Path) -> None:
    """WP1 layout: raw/<provider>/<snapshot_id>; the provider comes from the record."""
    from aiquant.crypto.universe_audit import (
        _raw_file_for_snapshot,
        _snapshot_directory,
        manifest_provider,
    )

    snapshot_id = "binance-0123456789abcdef"
    directory = tmp_path / "raw" / "binance" / snapshot_id
    directory.mkdir(parents=True)
    (directory / "BTCUSDT-1h-2024-01.zip").write_bytes(b"zip")
    (directory / "manifest.json").write_text("{}", encoding="utf-8")
    resolved = _raw_file_for_snapshot(tmp_path / "raw", snapshot_id, "binance")
    assert resolved == directory / "BTCUSDT-1h-2024-01.zip"
    assert _snapshot_directory(tmp_path / "raw", "binance", snapshot_id) == directory
    # a provider directory passed as the base (the old assumption) fails loudly
    with pytest.raises(InstrumentError, match="no raw directory"):
        _raw_file_for_snapshot(tmp_path / "raw" / "binance", snapshot_id, "binance")
    # the provider segment is required, and it must match the id prefix
    with pytest.raises(InstrumentError, match="provider segment is required"):
        _raw_file_for_snapshot(tmp_path / "raw", snapshot_id, "")
    with pytest.raises(InstrumentError, match="is not the recorded provider"):
        _raw_file_for_snapshot(tmp_path / "raw", snapshot_id, "simfin")
    # the manifest's provider field wins; without it the ids' prefix decides; ambiguity raises
    assert manifest_provider({"provider": "binance", "entries": []}) == "binance"
    assert manifest_provider({"entries": [{"snapshot_id": snapshot_id}]}) == "binance"
    with pytest.raises(InstrumentError, match="do not agree"):
        manifest_provider({"entries": []})


def test_cli_rejects_a_provider_directory_as_the_base(tmp_path: Path) -> None:
    """--raw-root is the raw-zone BASE; pointing it at data/raw/binance is a loud error."""
    root, exchange_info, spec = _cli_world(tmp_path)
    with pytest.raises(InstrumentError, match="no raw directory"):
        main(
            [
                "--spec",
                str(spec),
                "--archive-root",
                str(root / "reports" / "pb1"),
                "--raw-root",
                str(root / "raw" / "binance"),
                "--exchange-info",
                str(exchange_info),
                "--out-dir",
                str(root / "out"),
                "--detail-dir",
                str(root / "detail"),
            ]
        )


def test_summary_report_size_stays_small_at_real_scale(tmp_path: Path) -> None:
    """Size discipline: the committed summary is a small per-decision block.

    Measured on a 1,050-instrument world (the real archive scale) with one fully populated
    decision: the per-decision block stays under the documented bound, so the real 2,376-decision
    report stays below the repo-hygiene 10 MiB data budget instead of the 276 MB full-detail shape
    (the per-instrument detail lives in the gitignored membership log). Real-scale measurement and
    projection: specs/pb2_design.md, "Size discipline".
    """
    from datetime import UTC, date, datetime, timedelta
    from fractions import Fraction

    from aiquant.crypto.eligibility import (
        CoverageFlags,
        CryptoBar,
        EligibilityParameters,
        InstrumentSpec,
        run_decisions,
    )
    from aiquant.crypto.instruments import SymbolMetadata, build_instrument, split_base_quote
    from aiquant.crypto.spec import load_crypto_spec
    from aiquant.crypto.universe_audit import UniverseRun, build_report, coverage_summaries

    spec = load_crypto_spec(REPO_ROOT / "specs" / "crypto_spec.yaml")
    params = EligibilityParameters.from_spec(spec)
    start = date(2023, 10, 1)
    cutoff = date(2024, 1, 30)
    specs: list[InstrumentSpec] = []
    streams: dict[str, tuple[CryptoBar, ...]] = {}
    for index in range(1_050):
        symbol = f"S{index:04d}USDT"
        base, _ = split_base_quote(symbol)
        metadata = SymbolMetadata(
            symbol=symbol,
            base_asset=base,
            quote_asset="USDT",
            settlement_currency="USDT",
            contract_type="PERPETUAL",
            tick_size=Fraction("0.01"),
            lot_step=Fraction(1),
            onboard_date_utc=datetime(2023, 9, 1, tzinfo=UTC),
            status="TRADING",
            margin_type="linear",
            multiplier=1,
        )
        record = build_instrument(
            symbol,
            metadata,
            stablecoin_list=params.stablecoin_list,
            leveraged_pattern_list=params.leveraged_pattern_list,
            evidence_pointer="size test",
        )
        specs.append(
            InstrumentSpec(
                record=record,
                metadata=metadata,
                coverage=CoverageFlags(klines=True, marks=True, funding=True),
            )
        )
        streams[record.instrument_id] = tuple(
            CryptoBar(
                day=start + timedelta(days=offset),
                close=Fraction(100),
                quote_volume=Fraction(10_000_000 + index * 1000),
                hours=24,
            )
            for offset in range((cutoff - start).days + 1)
        )
    result = run_decisions(
        params,
        tuple(specs),
        streams,
        (date(2024, 1, 31),),
        in_scope_quote_assets=params.stablecoin_list,
    )
    run = UniverseRun(
        ledgers=result.decisions,
        instruments=tuple(specs),
        coverage=coverage_summaries(tuple(specs), {}),
        parameters=params,
        spec_text={"path": "x", "status": "FROZEN_v2", "sha256": "0" * 64},
        detail_path="membership_log.jsonl.gz",
        detail_sha256="0" * 64,
        detail_rows=len(specs),
    )
    report = build_report(run)
    decision_block = len(json.dumps(report["per_decision"][0]))
    total = len(json.dumps(report, sort_keys=True, indent=1, ensure_ascii=False))
    # measured at this fixture scale (1,050 instruments, one decision): 1,041 B per decision; the
    # real 2,376-decision/924-instrument report projects to 2,219 B per decision and 7,269,092 B
    # (6.93 MiB) total, under the repo-hygiene 10 MiB data budget (specs/pb2_design.md, "Size
    # discipline"). The bounds assert this fixture scale and leave room for longer symbols.
    assert decision_block < 1_500, f"per-decision block grew to {decision_block} B"
    # the bulk fields are gone from the summary
    block = report["per_decision"][0]
    assert "excluded_notional" in block
    assert "contributors" not in block["excluded_notional"]
    assert "order_sensitive_ids" not in block
    assert "membership_ids_by_rank" not in block
    assert "order_sensitive_count" in block["counts"]
    assert block["membership_count"] == 50, "the membership count stays in the summary"
    assert sum(block["membership_by_rank_band"]) == block["membership_count"]
    # the fixture-scale report is far below the committed-file budget
    assert total < 3_000_000, f"fixture-scale report grew to {total} B"
