"""The real-data path on a tiny published release: resolution, world, cross-check, the CLI."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.adapters.sec_submissions import FetchIndex
from aiquant.calendar import nyse
from aiquant.equity.security_types import AnnualFiling, SecProfile
from aiquant.registry.sqlite_events import Registry
from aiquant.runs import counts_cli, real
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.phase1 import Phase1Parameters, run_phase1
from aiquant.runs.real import (
    TABLES,
    ReleaseSet,
    build_real_world,
    cross_check_wp8_report,
    decision_dates_for,
    latest_common_version,
    resolve_releases,
)
from aiquant.runs.report import no_performance_keys
from aiquant.storage.catalog import UnresolvedTableError
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
PASS = CheckResult(passed=True, summary="ok", details={"rows": 1})
FIRST, LAST = date(2023, 1, 3), date(2024, 3, 28)
SESSIONS = nyse.sessions(FIRST, LAST)
# SimFinId -> (CIK, close, state of incorporation record)
SECURITIES = {
    101: (1, 50.0),
    102: (2, 51.0),
    103: (3, 52.0),
    104: (4, 1.0),  # price below $5 on every session
    105: (None, 50.0),  # no CIK: an ETF or trust (D57)
    106: (6, 50.0),
}


def _bars() -> pl.DataFrame:
    rows: list[dict[str, Any]] = []
    for sid, (_cik, close) in SECURITIES.items():
        for i, day in enumerate(SESSIONS):
            usable = not (sid == 106 and day == date(2024, 2, 20))
            rows.append(
                {
                    "Ticker": f"T{sid}",
                    "SimFinId": sid,
                    "security_id": f"simfin:{sid}",
                    "Date": day,
                    "Close": close + (i % 7) * 0.5 if usable else 0.0,
                    "Volume": 100_000 + i if usable else 0,
                    "Dividend": 0.25 if (sid == 101 and day == date(2023, 6, 15)) else None,
                    "quote_status": "ok" if usable else "missing",
                    "missing_reason": None if usable else "no_trade",
                    "missing_detail": None if usable else "zero_ohlc_zero_volume",
                }
            )
    return pl.DataFrame(
        rows,
        schema_overrides={
            "Dividend": pl.Float64,
            "missing_reason": pl.Utf8,
            "missing_detail": pl.Utf8,
        },
    )


def _tables() -> dict[str, pl.DataFrame]:
    return {
        "simfin_company": pl.DataFrame(
            {
                "SimFinId": list(SECURITIES),
                "CIK": [v[0] for v in SECURITIES.values()],
                "IndustryId": [104002 if sid == 102 else 100001 for sid in SECURITIES],
            },
            schema={"SimFinId": pl.Int64, "CIK": pl.Int64, "IndustryId": pl.Int64},
        ),
        "simfin_equity_bar": _bars(),
        "simfin_identifier_map": pl.DataFrame(
            {"simfin_id": list(SECURITIES), "exclusion_reason": [None] * len(SECURITIES)},
            schema={"simfin_id": pl.Int64, "exclusion_reason": pl.Utf8},
        ),
        "simfin_industry": pl.DataFrame({"IndustryId": [100001]}),
        "simfin_statement_version": pl.DataFrame(
            {
                "simfin_id": [103, 103],
                "source_family": ["income-insurance", "balance-insurance"],
                "publish_date": [date(2022, 3, 1), date(2022, 3, 5)],
            }
        ),
    }


def publish_tiny(tmp_path: Path, version: str = "v1-aaaa", day: int = 4) -> dict[str, Path]:
    registry_path = tmp_path / "registry.sqlite"
    raw_root = tmp_path / "raw"
    normalized = tmp_path / "normalized"
    coverage = tmp_path / "coverage.txt"
    coverage.write_text("coverage\n", encoding="utf-8")
    with Registry(registry_path) as registry:
        snapshot = SnapshotStore(registry, raw_root).ingest_file(
            "simfin",
            f"a,b\n1,{day}\n".encode(),
            original_filename="x.csv",
            url="https://example.invalid/data.csv",
            fetched_at_utc=datetime(2026, 10, 4, 9, 30, tzinfo=UTC),
            schema_version="test-v1",
            license_note="test data",
            adapter_commit=COMMIT,
            coverage_note="n/a",
        )
        for table, frame in _tables().items():
            staging = tmp_path / "staging" / table
            staging.mkdir(parents=True, exist_ok=True)
            path = staging / f"{table}.parquet"
            frame.write_parquet(path)
            publish_release(
                registry,
                table_name=table,
                version=version,
                parquet_files=[path],
                input_snapshot_ids=[snapshot.snapshot_id],
                schema_check=PASS,
                duplicate_reconciliation=PASS,
                coverage_report_path=coverage,
                code_commit=COMMIT,
                published_at_utc=datetime(2026, 10, day, 11, 0, tzinfo=UTC),
                normalized_root=normalized,
                raw_root=raw_root,
            )
    index = tmp_path / "sec_index.json"
    FetchIndex().save(index)
    return {"registry": registry_path, "raw": raw_root, "normalized": normalized, "index": index}


@pytest.fixture
def tiny(tmp_path: Path) -> dict[str, Path]:
    return publish_tiny(tmp_path)


def _profiles(_index: FetchIndex, _store: SnapshotStore) -> dict[int, SecProfile | None]:
    filings = (AnnualFiling(date(2020, 2, 20), "10-K"),)
    out: dict[int, SecProfile | None] = {}
    for cik in (1, 2, 3, 4):
        out[cik] = SecProfile(cik, "3990", "DE", filings)
    out[6] = None  # fetched but unparsable: classified unresolved, never assumed ordinary
    return out


@pytest.fixture(autouse=True)
def _stub_profiles(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(real, "load_profiles", _profiles)


# --- release resolution -------------------------------------------------------------------------
def test_resolve_releases_binds_exact_ids_and_verifies_digests(tiny: dict[str, Path]) -> None:
    releases = resolve_releases(tiny["normalized"], tiny["registry"])
    assert releases.version == "v1-aaaa"
    assert releases.release_ids == {t: f"{t}@v1-aaaa" for t in TABLES}
    assert set(releases.paths) == set(TABLES)
    assert all(len(d) == 64 for d in releases.sha256.values())
    assert all(len(ids) == 1 for ids in releases.input_snapshot_ids.values())
    assert len(releases.run_manifest_data_version) == 64
    again = resolve_releases(tiny["normalized"], tiny["registry"], "v1-aaaa")
    assert again == releases
    assert latest_common_version(tiny["normalized"]) == "v1-aaaa"


def test_the_newest_common_version_is_chosen(tmp_path: Path) -> None:
    first = publish_tiny(tmp_path, "v1-old", day=4)
    # a second release of every table, published later, in the same registry and zones
    registry_path = first["registry"]
    coverage = tmp_path / "coverage.txt"
    with Registry(registry_path) as registry:
        (snapshot,) = [s.snapshot_id for s in registry.list_snapshots("simfin")]
        for table, frame in _tables().items():
            path = tmp_path / "staging" / f"{table}-2.parquet"
            path.parent.mkdir(parents=True, exist_ok=True)
            frame.write_parquet(path)
            publish_release(
                registry,
                table_name=table,
                version="v1-new",
                parquet_files=[path],
                input_snapshot_ids=[snapshot],
                schema_check=PASS,
                duplicate_reconciliation=PASS,
                coverage_report_path=coverage,
                code_commit=COMMIT,
                published_at_utc=datetime(2026, 10, 5, 11, 0, tzinfo=UTC),
                normalized_root=first["normalized"],
                raw_root=first["raw"],
            )
    assert latest_common_version(first["normalized"]) == "v1-new"
    assert resolve_releases(first["normalized"], registry_path).version == "v1-new"
    assert resolve_releases(first["normalized"], registry_path, "v1-old").version == "v1-old"


def test_no_common_version_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "normalized" / "simfin_company" / "v1").mkdir(parents=True)
    (tmp_path / "normalized" / "simfin_company" / "v1" / "release.json").write_text(
        json.dumps({"published_at_utc": "2026-10-04T00:00:00Z"}), encoding="utf-8"
    )
    with pytest.raises(RunnerError, match="no release version"):
        latest_common_version(tmp_path / "normalized")


def test_an_unregistered_release_is_refused(tiny: dict[str, Path], tmp_path: Path) -> None:
    with pytest.raises(UnresolvedTableError):
        resolve_releases(tiny["normalized"], tiny["registry"], "v9-missing")


def test_a_modified_release_file_is_refused(tiny: dict[str, Path]) -> None:
    path = next((tiny["normalized"] / "simfin_company" / "v1-aaaa").glob("*.parquet"))
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    pl.DataFrame({"SimFinId": [1], "CIK": [1], "IndustryId": [1]}).write_parquet(path)
    with pytest.raises(InvariantViolationError, match="digest differs"):
        resolve_releases(tiny["normalized"], tiny["registry"])


def test_a_release_with_two_files_is_refused(tiny: dict[str, Path]) -> None:
    manifest = tiny["normalized"] / "simfin_company" / "v1-aaaa" / "release.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["files"].append(data["files"][0])
    os.chmod(manifest, stat.S_IRUSR | stat.S_IWUSR)
    manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RunnerError, match="exactly one file"):
        resolve_releases(tiny["normalized"], tiny["registry"])


# --- the world ----------------------------------------------------------------------------------
def world_of(tiny: dict[str, Path]) -> Any:
    releases = resolve_releases(tiny["normalized"], tiny["registry"])
    world, facts = build_real_world(
        releases,
        sec_index_path=tiny["index"],
        registry_path=tiny["registry"],
        raw_root=tiny["raw"],
    )
    return releases, world, facts


def test_the_real_world_classifies_types_flags_and_names(tiny: dict[str, Path]) -> None:
    _releases, world, facts = world_of(tiny)
    assert world.keys == tuple(SECURITIES)
    assert world.name_of[101] == "simfin:101"
    assert (world.export_first_date, world.export_last_date) == (FIRST, LAST)
    assert world.type_decision(101, LAST) == (None, "state_of_incorporation")
    assert world.type_decision(105, LAST)[0] == "security_type_etf"  # no CIK
    assert world.type_decision(106, LAST)[0] == "security_type_unresolved"  # profile unparsable
    # D59 U7: the SimFin industry flags a bank; a statement family flags only AFTER its publish date
    assert world.financial_class(102, LAST) == "bank"
    assert world.financial_class(103, date(2022, 3, 1)) is None
    assert world.financial_class(103, date(2023, 6, 1)) == "insurer"
    assert world.financial_class(101, LAST) is None
    assert facts["sec_submissions_ciks"] == 5
    assert facts["sec_submissions_status_counts"] == {"not_fetched": 5}
    assert facts["sec_submissions_complete"] is False
    dates = decision_dates_for(world)
    assert dates[0] == date(2023, 1, 31)
    assert dates[-1] == LAST  # 2024-03-28 is the last session of March 2024 (Good Friday closed)


def test_a_bar_id_that_is_not_simfin_id_is_refused(tiny: dict[str, Path], tmp_path: Path) -> None:
    releases = resolve_releases(tiny["normalized"], tiny["registry"])
    broken = _bars().with_columns(pl.lit("other").alias("security_id"))
    path = tmp_path / "broken.parquet"
    broken.write_parquet(path)
    swapped = ReleaseSet(
        version=releases.version,
        release_ids=releases.release_ids,
        paths={**releases.paths, "simfin_equity_bar": path},
        sha256=releases.sha256,
        input_snapshot_ids=releases.input_snapshot_ids,
        run_manifest_data_version=releases.run_manifest_data_version,
    )
    with pytest.raises(InvariantViolationError, match="simfin:<id>"):
        build_real_world(
            swapped,
            sec_index_path=tiny["index"],
            registry_path=tiny["registry"],
            raw_root=tiny["raw"],
        )


def test_duplicate_bar_keys_are_refused(tiny: dict[str, Path], tmp_path: Path) -> None:
    releases = resolve_releases(tiny["normalized"], tiny["registry"])
    bars = _bars()
    path = tmp_path / "dup.parquet"
    pl.concat([bars, bars.head(1)]).write_parquet(path)
    swapped = ReleaseSet(
        version=releases.version,
        release_ids=releases.release_ids,
        paths={**releases.paths, "simfin_equity_bar": path},
        sha256=releases.sha256,
        input_snapshot_ids=releases.input_snapshot_ids,
        run_manifest_data_version=releases.run_manifest_data_version,
    )
    with pytest.raises(InvariantViolationError, match="duplicate"):
        build_real_world(
            swapped,
            sec_index_path=tiny["index"],
            registry_path=tiny["registry"],
            raw_root=tiny["raw"],
        )


def test_phase_one_on_the_real_world_is_counts_only(
    tiny: dict[str, Path], params: Phase1Parameters
) -> None:
    _releases, world, _facts = world_of(tiny)
    dates = decision_dates_for(world)
    result = run_phase1(world, dates, params)
    assert [m.decision_date for m in result.months] == list(dates)
    first_full = next(m for m in result.months if m.decision_date == date(2024, 1, 31))
    records = {r.security_id: r for r in first_full.universe.records}
    assert records["simfin:105"].base_exclusion_reason == "security_type_etf"
    assert records["simfin:106"].base_exclusion_reason == "security_type_unresolved"
    assert records["simfin:104"].primary_reason == "price_below_min"
    assert records["simfin:101"].eligible
    assert records["simfin:102"].financial_class == "bank"
    assert first_full.universe.universe_count == 4  # 101, 102, 103, 104
    # the last holding month is beyond the data: no count, never 0
    last = result.months[-1]
    assert last.momentum.holding.stale_mark_count is None or not last.momentum.rebalance_available


# --- the WP8 cross-check ------------------------------------------------------------------------
def _wp8_report(
    result: Any, release_ids: dict[str, str], spec: str, shift: int = 0
) -> dict[str, Any]:
    return {
        "inputs": {
            "release_simfin_equity_bar": release_ids["simfin_equity_bar"],
            "calibration_spec_sha256": spec,
        },
        "months": [
            {
                "decision_date": m.decision_date.isoformat(),
                "U_base_universe_count": m.universe.universe_count + shift,
                "N_post_screen_count": m.universe.eligible_count,
            }
            for m in result.months
        ],
    }


def test_cross_check_with_the_wp8_report(
    tiny: dict[str, Path], params: Phase1Parameters, tmp_path: Path
) -> None:
    releases, world, _ = world_of(tiny)
    result = run_phase1(world, decision_dates_for(world), params)
    ids = dict(releases.release_ids)
    path = tmp_path / "wp8.json"
    assert cross_check_wp8_report(
        path, result, release_ids=ids, spec_sha256=params.spec_sha256
    ) == {
        "status": "skipped",
        "reason": "no WP8 report found",
    }
    path.write_text(json.dumps(_wp8_report(result, ids, params.spec_sha256)), encoding="utf-8")
    checked = cross_check_wp8_report(path, result, release_ids=ids, spec_sha256=params.spec_sha256)
    assert checked == {"status": "matched", "months_compared": len(result.months)}
    other = cross_check_wp8_report(
        path,
        result,
        release_ids={**ids, "simfin_equity_bar": "x@y"},
        spec_sha256=params.spec_sha256,
    )
    assert other["status"] == "skipped"
    assert "another release or spec" in other["reason"]
    path.write_text(
        json.dumps(_wp8_report(result, ids, params.spec_sha256, shift=1)), encoding="utf-8"
    )
    with pytest.raises(InvariantViolationError, match="differs from the WP8 report"):
        cross_check_wp8_report(path, result, release_ids=ids, spec_sha256=params.spec_sha256)
    partial = _wp8_report(result, ids, params.spec_sha256)
    partial["months"] = partial["months"][1:]
    path.write_text(json.dumps(partial), encoding="utf-8")
    with pytest.raises(InvariantViolationError, match="no such month"):
        cross_check_wp8_report(path, result, release_ids=ids, spec_sha256=params.spec_sha256)


# --- the CLI ------------------------------------------------------------------------------------
def _args(tiny: dict[str, Path], tmp_path: Path, out: str = "out") -> list[str]:
    return [
        "--normalized-root",
        str(tiny["normalized"]),
        "--registry",
        str(tiny["registry"]),
        "--raw-root",
        str(tiny["raw"]),
        "--sec-index",
        str(tiny["index"]),
        "--spec",
        str(SPEC_PATH),
        "--wp8-report",
        str(tmp_path / "no-wp8.json"),
        "--out-dir",
        str(tmp_path / out),
        "--detail-dir",
        str(tmp_path / out / "detail"),
        "--repo-root",
        str(REPO_ROOT),
        "--allow-dirty",
    ]


def test_cli_writes_reports_twice_with_identical_hashes(
    tiny: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert counts_cli.main(_args(tiny, tmp_path, "one")) == 0
    first = capsys.readouterr().out
    assert counts_cli.main(_args(tiny, tmp_path, "two")) == 0
    second = capsys.readouterr().out
    hashes = [
        line for line in first.splitlines() if "sha256=" in line and "security_months" not in line
    ]
    assert len(hashes) == 2
    assert hashes == [
        line for line in second.splitlines() if "sha256=" in line and "security_months" not in line
    ]
    report_one = json.loads((tmp_path / "one" / "counts_and_distributions.json").read_text("utf-8"))
    assert (tmp_path / "one" / "counts_and_distributions.json").read_bytes() == (
        tmp_path / "two" / "counts_and_distributions.json"
    ).read_bytes()
    assert (tmp_path / "one" / "counts_and_distributions.md").read_bytes() == (
        tmp_path / "two" / "counts_and_distributions.md"
    ).read_bytes()
    header = report_one["header"]
    assert header["run_kind"] == "real_data"
    assert header["release_ids"] == {t: f"{t}@v1-aaaa" for t in TABLES}
    assert header["calibration_spec"]["status"] == "FROZEN_v2"
    assert header["calibration_spec"]["sha256"] == header["calibration_spec_sha256"]
    head = subprocess.run(  # noqa: S603  (constant argument vector, no shell)
        ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert header["code_commit"].startswith(head)
    assert len(header["code_source_sha256"]) == 64
    assert header["wp8_cross_check"]["status"] == "skipped"
    assert set(header["open_cases"]) == {"momentum", "lowvol"}
    assert report_one["summary"]["n_months"] == 15
    assert no_performance_keys(report_one) == []
    detail = pl.read_parquet(tmp_path / "one" / "detail" / "security_months.parquet")
    assert detail.height > 0
    assert {"decision_date", "security_id", "momentum_status", "lowvol_status"} <= set(
        detail.columns
    )
    assert detail["security_id"].str.starts_with("simfin:").all()
    assert (detail["decision_date"].max() or LAST) <= LAST + timedelta(days=0)


def test_cli_refuses_a_spec_that_is_not_frozen(tiny: dict[str, Path], tmp_path: Path) -> None:
    draft = tmp_path / "draft.yaml"
    draft.write_text(
        SPEC_PATH.read_text("utf-8").replace('value: "FROZEN_v2"', 'value: "DRAFT"'), "utf-8"
    )
    args = _args(tiny, tmp_path)
    args[args.index("--spec") + 1] = str(draft)
    with pytest.raises(Exception, match=r"not frozen|FROZEN_v2"):
        counts_cli.main(args)
    assert not (tmp_path / "out").exists()  # a refused run writes nothing
