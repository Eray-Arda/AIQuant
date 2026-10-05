"""End-to-end acquisition audit on the synthetic export: reproducibility, content, licence rules."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType

import polars as pl
import pytest

import aiquant.audit.acquisition_audit as audit_module
from aiquant.adapters.errors import AdapterError, UnitsError
from aiquant.audit.acquisition_audit import (
    EXTERNAL_SPLIT_PROBES,
    AuditConfig,
    render_markdown,
    run_audit,
)
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.errors import ChecksumMismatchError

IngestFn = Callable[..., Path]
COMMIT = "c" * 40


def _config(
    tmp_path: Path, manifest: Path, *, tag: str = "a", publish: bool = False
) -> AuditConfig:
    return AuditConfig(
        manifest_path=manifest,
        registry_path=tmp_path / "registry.sqlite",
        raw_root=tmp_path / "raw",
        work_root=tmp_path / f"work_{tag}",
        normalized_root=tmp_path / "normalized",
        detail_dir=tmp_path / f"detail_{tag}",
        report_dir=tmp_path / f"report_{tag}",
        repo_root=tmp_path,
        publish_releases=publish,
        # the synthetic window has 20 sessions; the production default is 60 common dates
        alias_min_common_dates=10,
        split_verification_files=(),
    )


def test_report_hash_identical_across_runs(tmp_path: Path, ingest: IngestFn) -> None:
    manifest = ingest()
    first = run_audit(_config(tmp_path, manifest, tag="a"))
    second = run_audit(_config(tmp_path, manifest, tag="b"))  # fresh work, detail and report dirs
    assert first.json_sha256 == second.json_sha256
    assert first.md_sha256 == second.md_sha256
    assert first.json_path.read_bytes() == second.json_path.read_bytes()
    assert first.md_path.read_bytes() == second.md_path.read_bytes()
    assert hashlib.sha256(first.json_path.read_bytes()).hexdigest() == first.json_sha256
    recorded = (tmp_path / "detail_a" / "report_sha256.txt").read_text()
    assert first.json_sha256 in recorded
    assert first.md_sha256 in recorded


def test_report_changes_when_a_snapshot_changes(
    tmp_path: Path, ingest: IngestFn, syn: ModuleType
) -> None:
    base = run_audit(_config(tmp_path, ingest(), tag="a"))
    texts = syn.build_tables()
    changed_prices = texts["shareprices_daily"].replace(
        "ZZBB;9000002;2024-02-06", "ZZBB;9000002;2024-02-06", 1
    )
    # drop the last session of one instrument: a different snapshot, so a different report
    lines = texts["shareprices_daily"].split("\r\n")
    kept = [ln for ln in lines if not ln.startswith("ZZBB;9000002;2024-02-06")]
    assert len(kept) == len(lines) - 1
    changed = "\r\n".join(kept)
    assert changed_prices != changed
    other = run_audit(
        _config(tmp_path, ingest({"shareprices_daily": changed}, name="m2.json"), tag="b")
    )
    assert other.json_sha256 != base.json_sha256
    inputs_a = base.report["inputs"]
    inputs_b = other.report["inputs"]
    assert isinstance(inputs_a, dict)
    assert isinstance(inputs_b, dict)
    assert inputs_a["run_manifest_data_version"] != inputs_b["run_manifest_data_version"]


def test_report_content_on_the_synthetic_export(tmp_path: Path, ingest: IngestFn) -> None:
    outcome = run_audit(_config(tmp_path, ingest()))
    report = json.loads(outcome.json_path.read_text())
    assert report["schema"] == "simfin_acquisition_audit_v2"
    coverage = report["coverage"]
    assert set(coverage) == {
        "shareprices_daily",
        "companies",
        "industries",
        "income_annual",
        "balance_annual",
        "income_banks_annual",
        "balance_banks_annual",
        "income_insurance_annual",
        "balance_insurance_annual",
    }
    assert coverage["shareprices_daily"]["rows"] == 245
    assert coverage["income_annual"]["rows_without_usable_availability"] == 1
    # every invariant of the bars passes on the synthetic export; none is vacuous
    for result in report["invariants"]["equity_bar"]:
        assert result["passed"], result["name"]
        assert result["checked"] > 0
    for results in report["invariants"]["statements"].values():
        assert all(r["passed"] for r in results)
    assert all(r["passed"] for r in report["invariants"]["identifier_map"])
    loadable = report["invariants"]["statement_versions_loadable_into_pit"]
    assert loadable["loadable"] is True
    assert loadable["rows_built_and_validated"] > 0
    items = report["audit_items"]
    assert items["1_raw_vs_split_adjusted_prices"]["exact_unadjustment_possible"] is False
    assert items["1_raw_vs_split_adjusted_prices"]["split_columns_found"] == []
    assert "UNRESOLVED" in items["3_shares_basis"]["verdict"]
    assert items["4_vintage"]["verdict"].startswith("ONLY LATEST RESTATEMENTS")
    assert items["4_vintage"]["routing"].startswith(
        "every statement row is restated_unknown_vintage"
    )
    probes = items["1_raw_vs_split_adjusted_prices"]["external_split_probes"]
    assert [p["ticker"] for p in probes] == [t for t, _ in EXTERNAL_SPLIT_PROBES]
    assert all(p["simfin_id"] is None for p in probes)  # synthetic export holds none of them
    assert "unverified" in probes[0]["source"].lower() or "NOT verified" in probes[0]["source"]
    survivors = report["survivorship"]
    assert survivors["unresolved_terminal_observation"] == 3
    assert report["identifier_map"]["included"] == 8
    assert report["units"]["currencies_found"]["income_annual"] == ["USD"]
    assert report["fiscal_period_labels"]["balance_annual"] == ["Q4"]
    assert report["fiscal_period_labels"]["income_annual"] == ["FY"]
    assert report["release"]["tables"][0].startswith("simfin_")


def test_audit_companies_gaps_are_recorded_never_substituted(
    tmp_path: Path, ingest: IngestFn
) -> None:
    outcome = run_audit(_config(tmp_path, ingest()))
    report = json.loads(outcome.json_path.read_text())
    companies = report["audit_companies"]["companies"]
    by_category: dict[str, list[dict[str, object]]] = {}
    for company in companies:
        by_category.setdefault(company["category"], []).append(company)
    assert by_category["financial_bank"][0]["ticker"] == "ZZBK"
    assert by_category["financial_insurer"][0]["ticker"] == "ZZIN"
    multi = by_category["multiple_share_classes"][0]
    assert sorted(s["ticker"] for s in multi["securities"]) == ["ZZDA", "ZZDB"]
    assert by_category["terminated_no_successor"][0]["ticker"] == "ZZGONE"
    assert by_category["terminated_with_same_cik_successor"][0]["ticker"] == "ZZOLD"
    ordinary = sorted(c["ticker"] for c in by_category["ordinary_operations"])
    assert ordinary == ["ZZAA", "ZZBB"]  # ZZCC has missing quotes: not clean, not substituted
    gaps = {g["category"]: g["reason"] for g in report["audit_companies"]["gaps"]}
    # no split can be detected (or SEC-verified) in the 20-session synthetic export: a recorded
    # gap, never a substitute
    assert "found 0 of 1" in gaps["split_sec_verified"]
    assert "nothing is substituted" in gaps["split_sec_verified"]
    assert "split_sec_verified" not in by_category
    assert "ordinary_operations" not in gaps  # the two clean ordinary companies are found
    assert "restatement_off_cycle_evidence" in gaps  # no company is restated on every row
    assert "restatement_mechanical_pattern" in gaps
    # the four items were evaluated on the selected securities only
    names = [p["ticker"] for p in report["audit_items"]["2_adj_close_methodology"]["per_name"]]
    selected = {s["ticker"] for c in companies for s in c["securities"]}
    assert set(names) == selected


_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?(?![\w.])")


def _raw_values(syn: ModuleType) -> set[str]:
    """Every vendor-looking cell of the synthetic export: prices, volumes, shares, statements."""
    values: set[str] = set()
    texts = syn.build_tables()
    for name, text in texts.items():
        if name in ("companies", "industries"):
            continue
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=";")
        header = next(reader)
        for record in reader:
            for column, cell in zip(header, record, strict=True):
                if column in ("Ticker", "SimFinId", "Currency", "Fiscal Year", "Fiscal Period"):
                    continue
                if "Date" in column or column == "Date" or not cell:
                    continue
                values.add(cell)
    return values


def test_report_contains_no_raw_values(tmp_path: Path, ingest: IngestFn, syn: ModuleType) -> None:
    outcome = run_audit(_config(tmp_path, ingest()))
    raw = _raw_values(syn)
    # a raw cell may legitimately equal a count or a year; only flag values that are clearly
    # vendor data: prices with decimals, and integers of six or more digits
    suspicious = {
        v for v in raw if re.fullmatch(r"-?\d+\.\d{2}", v) or re.fullmatch(r"-?\d{6,}", v)
    }
    assert len(suspicious) > 100
    for path in (outcome.json_path, outcome.md_path):
        text = path.read_text()
        tokens = {t.replace(",", "") for t in _NUMBER.findall(text)}
        leaked = suspicious & tokens
        assert not leaked, f"{path.name} leaks vendor values: {sorted(leaked)[:5]}"
    # raw statement text such as the fictional company summaries is not in the report either
    assert "serves tests" not in outcome.md_path.read_text()
    assert "serves tests" not in outcome.json_path.read_text()


def test_detail_outputs_go_to_the_gitignored_dir_only(tmp_path: Path, ingest: IngestFn) -> None:
    outcome = run_audit(_config(tmp_path, ingest()))
    detail = tmp_path / "detail_a"
    names = {p.name for p in detail.iterdir()}
    assert {
        "identifier_map.parquet",
        "alias_evidence.parquet",
        "survivorship_detail.parquet",
        "statement_missing.parquet",
        "audit_companies_detail.json",
        "invariants.json",
        "report_sha256.txt",
    } <= names
    assert {p.name for p in outcome.json_path.parent.iterdir()} == {
        "acquisition_audit.json",
        "acquisition_audit.md",
    }
    id_map = pl.read_parquet(detail / "identifier_map.parquet")
    assert id_map.height == 15
    company_detail = json.loads((detail / "audit_companies_detail.json").read_text())
    assert company_detail["companies"]  # per-company detail (may hold vendor values) lives here


def test_markdown_is_a_pure_function_of_the_json(tmp_path: Path, ingest: IngestFn) -> None:
    outcome = run_audit(_config(tmp_path, ingest()))
    payload = json.loads(outcome.json_path.read_text())
    assert render_markdown(payload, outcome.json_sha256) == outcome.md_path.read_text()
    text = outcome.md_path.read_text()
    for heading in (
        "## Source snapshots",
        "## Coverage: one row per table",
        "## Domain invariants [G p.7]",
        "## Survivors versus names that disappear",
        "## The four audit items",
        "## Audit companies",
    ):
        assert heading in text


def test_markdown_escapes_company_names(tmp_path: Path, ingest: IngestFn, syn: ModuleType) -> None:
    texts = syn.build_tables()
    evil = texts["companies"].replace("Fictional Bank Holdings", "Evil | Bank <b>x</b>", 1)
    outcome = run_audit(_config(tmp_path, ingest({"companies": evil})))
    md = outcome.md_path.read_text()
    assert "Evil \\| Bank" in md


def test_tampered_archive_stops_the_audit(
    tmp_path: Path, ingest: IngestFn, registry_and_store: tuple[Registry, object]
) -> None:
    manifest = ingest()
    registry, _ = registry_and_store
    snap = next(s for s in registry.list_snapshots("simfin") if s.row_count == 245)
    raw_file = tmp_path / "raw" / "simfin" / snap.snapshot_id / "us-shareprices-daily.zip"
    raw_file.chmod(0o644)
    raw_file.write_bytes(raw_file.read_bytes() + b"x")
    with pytest.raises(ChecksumMismatchError):
        run_audit(_config(tmp_path, manifest))


def test_incomplete_manifest_is_an_error(tmp_path: Path, ingest: IngestFn) -> None:
    manifest = ingest()
    doc = json.loads(manifest.read_text())
    del doc["tables"]["industries"]
    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps(doc))
    with pytest.raises(AdapterError, match="industries"):
        run_audit(_config(tmp_path, broken))
    broken.write_text(json.dumps({"tables": "nope"}))
    with pytest.raises(AdapterError, match="tables"):
        run_audit(_config(tmp_path, broken))


def test_unregistered_snapshot_in_manifest_is_an_error(tmp_path: Path, ingest: IngestFn) -> None:
    from aiquant.storage.catalog import UnresolvedTableError

    manifest = ingest()
    doc = json.loads(manifest.read_text())
    doc["tables"]["industries"]["snapshot_id"] = "simfin-0000000000000000"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(doc))
    with pytest.raises(UnresolvedTableError):
        run_audit(_config(tmp_path, bad))


def test_mixed_units_in_a_snapshot_stop_the_audit(
    tmp_path: Path, ingest: IngestFn, syn: ModuleType
) -> None:
    eur = syn.build_tables()["income_annual"].replace(";USD;", ";EUR;", 1)
    with pytest.raises(UnitsError, match="EUR"):
        run_audit(_config(tmp_path, ingest({"income_annual": eur})))


def test_duplicate_price_rows_surface_as_a_failed_invariant(
    tmp_path: Path, ingest: IngestFn, syn: ModuleType
) -> None:
    lines = syn.build_tables()["shareprices_daily"].split("\r\n")
    duplicated = "\r\n".join([*lines[:3], lines[2], *lines[3:]])
    outcome = run_audit(_config(tmp_path, ingest({"shareprices_daily": duplicated})))
    report = json.loads(outcome.json_path.read_text())
    failed = {r["name"] for r in report["invariants"]["equity_bar"] if not r["passed"]}
    assert "unique_simfinid_date" in failed
    assert "unique_simfinid_date" in report["release"]["invariants_failed"]
    assert report["coverage"]["shareprices_daily"]["duplicate_key_groups"] == 1


def test_ohlc_violation_in_the_export_is_reported(
    tmp_path: Path, ingest: IngestFn, syn: ModuleType
) -> None:
    text = syn.build_tables()["shareprices_daily"]
    lines = text.split("\r\n")
    # raise the Low of the first ZZAA row above its Close: Low > min(Open, Close)
    first = next(i for i, ln in enumerate(lines) if ln.startswith("ZZAA;9000001;2024-01-02"))
    cells = lines[first].split(";")
    cells[5] = "999.00"
    lines[first] = ";".join(cells)
    outcome = run_audit(_config(tmp_path, ingest({"shareprices_daily": "\r\n".join(lines)})))
    report = json.loads(outcome.json_path.read_text())
    low = next(r for r in report["invariants"]["equity_bar"] if r["name"] == "ohlc_low")
    assert low["violations"] == 1
    assert low["sample_keys"] == ["9000001|2024-01-02"]
    assert "999.00" not in outcome.json_path.read_text()  # keys only, never the value


def test_publishing_releases_is_gated_and_idempotent(
    tmp_path: Path,
    ingest: IngestFn,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(audit_module, "adapter_commit", lambda root, allow_dirty=False: COMMIT)
    manifest = ingest()
    when = datetime(2026, 10, 4, 12, 0, tzinfo=UTC)
    config = _config(tmp_path, manifest, publish=True)
    first = run_audit(config, now_utc=when)
    assert len(first.releases) == 6
    version = first.release_version
    assert version == f"v1-{first.json_sha256[:16]}"
    assert all(r.endswith(f"@{version}") for r in first.releases)
    with Registry(tmp_path / "registry.sqlite") as registry:
        releases = {r.release_id: r for r in registry.list_releases()}
        assert set(releases) == set(first.releases)
        bars = releases[f"simfin_equity_bar@{version}"]
        assert bars.coverage_report_path.endswith("acquisition_audit.json")
        assert bars.code_commit == COMMIT
    second = run_audit(_config(tmp_path, manifest, tag="b", publish=True), now_utc=when)
    assert second.releases == first.releases  # existing releases are reused, never overwritten
    with Registry(tmp_path / "registry.sqlite") as registry:
        assert len(registry.list_releases()) == 6


def test_failed_invariant_blocks_the_bar_release(
    tmp_path: Path,
    ingest: IngestFn,
    syn: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aiquant.storage.errors import ReleaseBlockedError

    monkeypatch.setattr(audit_module, "adapter_commit", lambda root, allow_dirty=False: COMMIT)
    lines = syn.build_tables()["shareprices_daily"].split("\r\n")
    duplicated = "\r\n".join([*lines[:3], lines[2], *lines[3:]])
    manifest = ingest({"shareprices_daily": duplicated})
    with pytest.raises(ReleaseBlockedError):
        run_audit(_config(tmp_path, manifest, publish=True))


def test_no_wall_clock_in_the_committed_report(tmp_path: Path, ingest: IngestFn) -> None:
    outcome = run_audit(_config(tmp_path, ingest()))
    text = outcome.json_path.read_text()
    today = datetime.now(UTC).strftime("%Y-%m-%dT%H")
    assert today not in text
    assert "generated_at" not in text


# --- D41: split detection, SEC verification and the data-derived split audit company -----------

_SPLIT_RUN = 6  # the synthetic window has 25 sessions: the production default is 60
_SPLIT_FACTOR = 5
_SPLIT_INDEX = 12  # first post-split session (index into the 25 synthetic sessions)


def _prices_with_a_split(syn: ModuleType) -> str:
    """ZZAA with a 5-for-1 split: 12 vendor-adjusted volumes that are multiples of 5, then raw
    volumes; the close path is the unchanged (continuous) synthetic one."""
    out: list[str] = []
    for source_line in syn.build_tables()["shareprices_daily"].split("\r\n"):
        if source_line.startswith("ZZAA;"):
            cells = source_line.split(";")
            i = syn.SESSIONS.index(date.fromisoformat(cells[2]))
            cells[8] = str(_SPLIT_FACTOR * (401 + 7 * i) if i < _SPLIT_INDEX else 301 + 13 * i)
            out.append(";".join(cells))
        else:
            out.append(source_line)
    return "\r\n".join(out)


def _verification_file(path: Path, syn: ModuleType, *, status: str = "verified") -> Path:
    doc = {
        "schema": "split_sec_verification_v1",
        "results": [
            {
                "simfin_id": 9000001,
                "ticker": "ZZAA",
                "cik": 9100001,
                "event_kind": "forward_split",
                "detected_factor": _SPLIT_FACTOR,
                "detected_effective_date": syn.SESSIONS[_SPLIT_INDEX].isoformat(),
                "status": status,
                "method": "reported_ratio+share_count",
                "detail": "synthetic",
                "evidence": {
                    "reported_ratio_matches": [{"accession": "0000000001-24-000001"}],
                    "share_count_across_split": {
                        "pre_accession": "0000000001-24-000002",
                        "post_accession": "0000000001-24-000003",
                    },
                },
            }
        ],
    }
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _split_config(
    tmp_path: Path, manifest: Path, verification: Path | None, tag: str
) -> AuditConfig:
    base = _config(tmp_path, manifest, tag=tag)
    return AuditConfig(
        manifest_path=base.manifest_path,
        registry_path=base.registry_path,
        raw_root=base.raw_root,
        work_root=base.work_root,
        normalized_root=base.normalized_root,
        detail_dir=base.detail_dir,
        report_dir=base.report_dir,
        repo_root=base.repo_root,
        alias_min_common_dates=10,
        split_min_run=_SPLIT_RUN,
        split_verification_files=() if verification is None else (verification,),
    )


def test_split_company_is_chosen_from_detected_and_sec_verified_events(
    tmp_path: Path, ingest: IngestFn, syn: ModuleType
) -> None:
    manifest = ingest({"shareprices_daily": _prices_with_a_split(syn)})
    verification = _verification_file(tmp_path / "verification.json", syn)
    outcome = run_audit(_split_config(tmp_path, manifest, verification, "a"))
    report = json.loads(outcome.json_path.read_text())
    companies = {c["category"]: c for c in report["audit_companies"]["companies"]}
    split = companies["split_sec_verified"]
    assert split["ticker"] == "ZZAA"
    assert split["evidence"]["n_split_events_verified"] == 1
    assert "ordinary_operations" in {g["category"] for g in report["audit_companies"]["gaps"]}
    # ZZAA moved from the ordinary category to the (earlier) split category: ZZBB stays ordinary
    tickers = [c["ticker"] for c in report["audit_companies"]["companies"]]
    assert tickers.count("ZZAA") == 1
    ordinary = [
        c["ticker"]
        for c in report["audit_companies"]["companies"]
        if c["category"] == "ordinary_operations"
    ]
    assert ordinary == ["ZZBB"]
    section = report["audit_items"]["1_raw_vs_split_adjusted_prices"]["split_detection"]
    detection = section["detection"]
    assert detection["accepted_dated_forward_split_events"] == 1
    assert detection["accepted_forward_factor_distribution"] == {"5": 1}
    verified = section["sec_verification"]["audit_names"]
    assert [(n["ticker"], n["detected_factor"], n["status"]) for n in verified] == [
        ("ZZAA", 5, "verified")
    ]
    assert verified[0]["accessions"] == [
        "0000000001-24-000001",
        "0000000001-24-000002",
        "0000000001-24-000003",
    ]
    assert report["inputs"]["split_sec_verification_sha256"] == {
        "verification.json": hashlib.sha256(
            (tmp_path / "verification.json").read_bytes()
        ).hexdigest()
    }
    raw = section["raw_close_reconstruction"]
    assert raw["rows_by_status"]["ok"] > 0
    assert raw["rows_ok_with_factor_above_1"] > 0
    # the verdict wording of review MAJOR-1
    verdict = report["audit_items"]["1_raw_vs_split_adjusted_prices"]["verdict"]
    assert verdict.startswith("exact un-adjustment impossible; approximate reconstruction")
    # per-row outputs stay in the gitignored detail directory
    detail = {p.name for p in (tmp_path / "detail_a").iterdir()}
    assert {
        "split_events.parquet",
        "split_assessment.parquet",
        "raw_close_reconstruction.parquet",
        "dollar_volume_split_invariance.parquet",
    } <= detail
    events = pl.read_parquet(tmp_path / "detail_a" / "split_events.parquet")
    row = events.filter(pl.col("simfin_id") == 9000001).row(0, named=True)
    assert row["factor"] == 5
    assert row["effective_date"] == syn.SESSIONS[_SPLIT_INDEX]
    assert row["sec_verification_status"] == "verified"
    rebuilt = pl.read_parquet(tmp_path / "detail_a" / "raw_close_reconstruction.parquet").filter(
        pl.col("simfin_id") == 9000001
    )
    factors = dict(
        zip(rebuilt["Date"].to_list(), rebuilt["cumulative_split_factor"].to_list(), strict=True)
    )
    assert [factors[d] for d in syn.SESSIONS[:_SPLIT_INDEX]] == [5] * _SPLIT_INDEX
    assert [factors[d] for d in syn.SESSIONS[_SPLIT_INDEX:]] == [1] * (25 - _SPLIT_INDEX)


def test_an_unverified_split_never_selects_the_split_company(
    tmp_path: Path, ingest: IngestFn, syn: ModuleType
) -> None:
    manifest = ingest({"shareprices_daily": _prices_with_a_split(syn)})
    for tag, verification in (
        ("a", _verification_file(tmp_path / "v1.json", syn, status="not_verifiable")),
        ("b", None),
    ):
        outcome = run_audit(_split_config(tmp_path, manifest, verification, tag))
        report = json.loads(outcome.json_path.read_text())
        categories = {c["category"] for c in report["audit_companies"]["companies"]}
        assert "split_sec_verified" not in categories
        gaps = {g["category"]: g["reason"] for g in report["audit_companies"]["gaps"]}
        assert "nothing is substituted" in gaps["split_sec_verified"]
        # the detection itself is unchanged: it is the verdict that gates the audit company
        detection = report["audit_items"]["1_raw_vs_split_adjusted_prices"]["split_detection"]
        assert detection["detection"]["accepted_dated_forward_split_events"] == 1


def test_split_audit_report_is_reproducible(
    tmp_path: Path, ingest: IngestFn, syn: ModuleType
) -> None:
    manifest = ingest({"shareprices_daily": _prices_with_a_split(syn)})
    verification = _verification_file(tmp_path / "verification.json", syn)
    first = run_audit(_split_config(tmp_path, manifest, verification, "a"))
    second = run_audit(_split_config(tmp_path, manifest, verification, "b"))
    assert first.json_sha256 == second.json_sha256
    assert first.md_sha256 == second.md_sha256
    text = first.md_path.read_text()
    assert "Splits (D41)" in text
    assert "raw_close_reconstruction" in text


def test_split_report_contains_no_vendor_values(
    tmp_path: Path, ingest: IngestFn, syn: ModuleType
) -> None:
    manifest = ingest({"shareprices_daily": _prices_with_a_split(syn)})
    outcome = run_audit(
        _split_config(tmp_path, manifest, _verification_file(tmp_path / "v.json", syn), "a")
    )
    raw = _raw_values(syn)
    suspicious = {
        v for v in raw if re.fullmatch(r"-?\d+\.\d{2}", v) or re.fullmatch(r"-?\d{6,}", v)
    }
    for path in (outcome.json_path, outcome.md_path):
        tokens = {t.replace(",", "") for t in _NUMBER.findall(path.read_text())}
        assert not suspicious & tokens, path.name
