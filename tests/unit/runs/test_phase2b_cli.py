"""The phase-2b CLI: the fixture recipe, the header, the artifacts and determinism."""

from __future__ import annotations

import dataclasses
import json
import subprocess
from pathlib import Path

import polars as pl
import pytest

from aiquant.runs import phase2b

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "calibration_spec.yaml"
_SECURITIES = ("AAA", "BBB", "CCC")
_SESSIONS = (
    ("2024-01-31", 100, 200, 300),
    ("2024-02-01", 101, 201, 301),
    ("2024-02-29", 102, 202, 302),
    ("2024-03-01", 103, 203, 303),
    ("2024-03-28", 104, 204, 304),
    ("2024-04-01", 105, 205, 305),
)


def _tiny_fixture(directory: Path) -> Path:
    """A four-security, six-session hand fixture: every rebalance is unavailable (flat)."""
    directory.mkdir(parents=True, exist_ok=True)
    entries = [
        {
            "id": name,
            "role": "SMALL",
            "family": {"kind": "OSC", "P0": 10 + 10 * index, "s": 1},
            "open_offset_cents": 20,
            "volume": {"kind": "alt", "even_j": 1_000_001, "odd_j": 1_000_003},
            "first_row": "2024-01-31",
            "last_row": "2024-04-01",
            "close_overrides": {},
            "zero_ohlc_rows": {},
            "absent_rows": [],
            "dividends": {},
            "note": "a tiny synthetic security",
        }
        for index, name in enumerate(_SECURITIES)
    ]
    payload = {
        "schema_version": 1,
        "fixture": "tiny",
        "securities": entries,
        "split_events_accepted": [],
        "calendar": {
            "decision_dates": [
                {"id": "D1", "decision_date": "2024-02-29"},
                {"id": "D2", "decision_date": "2024-03-28"},
            ]
        },
        "account_sessions_first": "2024-02-29",
        "terminal_events": [],
        "flat_exit_input": None,
        "cost_scenarios": [
            {
                "multiplier": 1,
                "cost_bp_per_side": 10,
                "cost_rate": "1/1000",
                "borrow_rate_per_session": "0.0025/252",
                "label": "cost scenario",
            }
        ],
        "calibration_values_used": {
            "starting_cash": "1000000",
            "recovery_fractions": ["1.0", "0.7", "0.0"],
        },
        "bars_file": {"path": "bars.csv", "row_count": len(_SESSIONS) * len(_SECURITIES)},
    }
    import yaml

    (directory / "00_inputs.yaml").write_text(yaml.safe_dump(payload), encoding="utf-8")
    lines = ["id,session,open,close,volume,dividend"]
    for session, *closes in _SESSIONS:
        for name, close in zip(_SECURITIES, closes, strict=True):
            lines.append(f"{name},{session},{close - 0.20:.2f},{close:.2f},1000001,")
    (directory / "bars.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return directory


def _args(fixture: Path, tmp_path: Path, out: str) -> list[str]:
    return [
        "--fixture",
        str(fixture),
        "--spec",
        str(SPEC_PATH),
        "--out-dir",
        str(tmp_path / out),
        "--detail-dir",
        str(tmp_path / out / "detail"),
        "--allow-dirty",
    ]


def test_cli_writes_reports_twice_with_identical_hashes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fixture = _tiny_fixture(tmp_path / "fixture")
    assert phase2b.main(_args(fixture, tmp_path, "one")) == 0
    first = capsys.readouterr().out
    assert phase2b.main(_args(fixture, tmp_path, "two")) == 0
    second = capsys.readouterr().out
    first_hashes = [line for line in first.splitlines() if "sha256=" in line]
    second_hashes = [line for line in second.splitlines() if "sha256=" in line]
    assert len(first_hashes) == 2
    assert first_hashes == second_hashes
    assert (tmp_path / "one" / "account_performance.json").read_bytes() == (
        tmp_path / "two" / "account_performance.json"
    ).read_bytes()
    assert (tmp_path / "one" / "account_performance.md").read_bytes() == (
        tmp_path / "two" / "account_performance.md"
    ).read_bytes()
    assert (tmp_path / "one" / "detail" / "account_daily.parquet").read_bytes() == (
        tmp_path / "two" / "detail" / "account_daily.parquet"
    ).read_bytes()


def test_cli_header_and_report_content(tmp_path: Path) -> None:
    fixture = _tiny_fixture(tmp_path / "fixture")
    assert phase2b.main(_args(fixture, tmp_path, "one")) == 0
    report = json.loads((tmp_path / "one" / "account_performance.json").read_text("utf-8"))
    header = report["header"]
    assert header["run_kind"] == "synthetic_fixture"
    assert header["calibration_spec"]["status"] == "FROZEN_v2"
    assert header["account"]["precision"] == "exact"
    assert header["account"]["headline_selects_a_scenario"] is False
    assert header["calibration_spec"]["parameters_checked_against_code"]
    assert "starting_cash_note" in header
    assert header["fixture_files_sha256"]["bars.csv"]
    assert header["fixture_files_sha256"]["00_inputs.yaml"]
    assert "MANIFEST.sha256" not in header["fixture_files_sha256"]
    head = subprocess.run(  # noqa: S603  (constant argument vector, no shell)
        ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert header["code_commit"].startswith(head)
    assert len(header["code_source_sha256"]) == 64
    assert report["summary"]["headline_available"] is False
    assert report["summary"]["runs"] == 36  # 4 plans x 3 scenarios x 3 recovery variants
    assert {a["recovery_variant"]["fraction"] for a in report["accounts"]} == {
        "1",
        "7/10",
        "0",
    }
    assert all(a["identical_by_construction"] for a in report["accounts"])
    assert report["summary"]["engine_raises"]["total"] == 0
    assert report["segment_combination"]["unresolved"] == "U21"
    assert report["accounts"][0]["account"]["assets"] == 0  # a whole-run-flat account
    assert report["summary"]["flat_segments"] >= 1
    detail = pl.read_parquet(tmp_path / "one" / "detail" / "account_daily.parquet")
    assert detail.height > 0
    assert "session" in detail.columns
    assert "equity_fraction_text" in detail.columns


def test_cli_writes_nothing_when_the_detail_write_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure while writing the detail parquet leaves no report behind (atomic writes)."""
    fixture = _tiny_fixture(tmp_path / "fixture")

    def explode(self: pl.DataFrame, *_args: object, **_kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(pl.DataFrame, "write_parquet", explode)
    with pytest.raises(OSError, match="disk full"):
        phase2b.main(_args(fixture, tmp_path, "one"))
    assert not (tmp_path / "one" / "account_performance.json").exists()
    assert not (tmp_path / "one" / "account_performance.md").exists()


def test_cli_digests_every_fixture_file_and_no_directory(tmp_path: Path) -> None:
    fixture = _tiny_fixture(tmp_path / "fixture")
    (fixture / "nested").mkdir()
    assert phase2b.main(_args(fixture, tmp_path, "one")) == 0
    report = json.loads((tmp_path / "one" / "account_performance.json").read_text("utf-8"))
    digests = report["header"]["fixture_files_sha256"]
    assert "bars.csv" in digests
    assert "nested" not in digests


def test_cli_refuses_a_spec_that_is_not_frozen(tmp_path: Path) -> None:
    fixture = _tiny_fixture(tmp_path / "fixture")
    draft = tmp_path / "draft.yaml"
    draft.write_text(
        SPEC_PATH.read_text("utf-8").replace('value: "FROZEN_v2"', 'value: "DRAFT"'), "utf-8"
    )
    args = _args(fixture, tmp_path, "one")
    args[args.index("--spec") + 1] = str(draft)
    with pytest.raises(Exception, match=r"not frozen|FROZEN_v2"):
        phase2b.main(args)
    assert not (tmp_path / "one").exists()  # a refused run writes nothing


def test_cli_records_the_starting_cash(tmp_path: Path) -> None:
    fixture = _tiny_fixture(tmp_path / "fixture")
    args = _args(fixture, tmp_path, "one")
    args += ["--starting-cash", "250000.50"]
    assert phase2b.main(args) == 0
    report = json.loads((tmp_path / "one" / "account_performance.json").read_text("utf-8"))
    assert report["header"]["account"]["starting_cash"] == "500001/2"
    assert report["accounts"][0]["status"] == "complete"


def test_precision_is_decimal34_only_on_real_data(tmp_path: Path) -> None:
    assert phase2b.PRECISION_EXACT == "exact"
    assert phase2b.PRECISION_REAL == "decimal34"
    parser = phase2b._parser()
    parsed = parser.parse_args(["--fixture", str(tmp_path)])
    assert parsed.fixture == tmp_path
    assert parsed.out_dir == Path("reports/runner")
    assert parsed.detail_dir == Path("data/reports/runner")
    assert parsed.starting_cash is None  # the fixture default applies


def test_cli_real_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real-data branch: the release resolution is stubbed, everything else is production."""
    from aiquant.runs import phase2b as phase2b_module
    from aiquant.runs import real as real_module

    inputs = phase2b_module.load_account_fixture_inputs(_tiny_fixture(tmp_path / "fixture"))
    built = phase2b_module.synthetic_account_world(inputs)
    # the phase-1 world is close-oriented: the account path reads the release's Open itself
    world = dataclasses.replace(built, bars=built.bars.drop("Open"))
    bars_path = tmp_path / "normalized" / "simfin_equity_bar.parquet"
    bars_path.parent.mkdir(parents=True, exist_ok=True)
    (
        built.bars.select("SimFinId", "Date", "Open", "Close", "Volume", "Dividend")
        .with_columns(pl.lit("TICK").alias("Ticker"), pl.lit("ok").alias("quote_status"))
        .write_parquet(bars_path)
    )
    releases = real_module.ReleaseSet(
        version="v1-unit",
        release_ids={table: f"{table}@v1-unit" for table in real_module.TABLES},
        paths=dict.fromkeys(real_module.TABLES, bars_path),
        sha256=dict.fromkeys(real_module.TABLES, "ab" * 32),
        input_snapshot_ids=dict.fromkeys(real_module.TABLES, ("snap-1",)),
        run_manifest_data_version="dataset-v1",
    )
    monkeypatch.setattr(real_module, "resolve_releases", lambda *_a, **_k: releases)
    monkeypatch.setattr(
        real_module, "build_real_world", lambda *_a, **_k: (world, {"sec_submissions_ciks": 3})
    )
    monkeypatch.setattr(
        real_module, "decision_dates_for", lambda _world: tuple(inputs.decision_dates)
    )
    monkeypatch.setattr(
        real_module, "cross_check_wp8_report", lambda *_a, **_k: {"status": "matched"}
    )
    index = tmp_path / "sec_index.json"
    index.write_text("{}", encoding="utf-8")
    args = [
        "--normalized-root",
        str(tmp_path / "normalized"),
        "--sec-index",
        str(index),
        "--spec",
        str(SPEC_PATH),
        "--out-dir",
        str(tmp_path / "out"),
        "--detail-dir",
        str(tmp_path / "out" / "detail"),
        "--allow-dirty",
    ]
    assert phase2b_module.main(args) == 0
    report = json.loads((tmp_path / "out" / "account_performance.json").read_text("utf-8"))
    header = report["header"]
    assert header["run_kind"] == "real_data"
    assert header["release_version"] == "v1-unit"
    assert header["release_ids"] == {table: f"{table}@v1-unit" for table in real_module.TABLES}
    assert header["sec_submissions_ciks"] == 3
    assert header["wp8_cross_check"] == {"status": "matched"}
    assert len(header["sec_submissions_index_sha256"]) == 64
    assert header["account"]["precision"] == "decimal34"
    assert header["fill_price_source"]["table"] == "simfin_equity_bar@v1-unit"
    assert header["fill_price_source"]["column"] == "Open"
    assert header["fill_price_source"]["sha256"] == "ab" * 32
    assert report["accounts"][0]["precision"] == "decimal34"
    assert report["accounts"][0]["status"] == "complete"
    assert report["summary"]["runs"] == 36
