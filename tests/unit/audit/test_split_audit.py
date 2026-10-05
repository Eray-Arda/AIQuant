"""Split section of the audit: verification loading, aggregates and the dollar-volume check."""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl

from aiquant.audit.split_audit import build_split_audit, load_verifications

from ..equity.conftest import make_series

K = 20


def _result(
    sid: int, status: str, factor: int = 5, when: str | None = "2022-05-02"
) -> dict[str, object]:
    return {
        "simfin_id": sid,
        "ticker": f"T{sid}",
        "cik": sid,
        "event_kind": "forward_split",
        "detected_factor": factor,
        "detected_effective_date": when,
        "status": status,
        "method": "reported_ratio",
        "evidence": {},
    }


def _write(path: Path, *results: dict[str, object]) -> Path:
    path.write_text(json.dumps({"results": list(results)}), encoding="utf-8")
    return path


def test_the_first_file_wins_and_missing_files_are_skipped(tmp_path: Path) -> None:
    first = _write(tmp_path / "a.json", _result(1, "verified"))
    second = _write(tmp_path / "b.json", _result(1, "contradicted"), _result(2, "not_verifiable"))
    verdicts, hashes = load_verifications([first, tmp_path / "missing.json", second])
    key1 = (1, "forward_split", 5, "2022-05-02")
    key2 = (2, "forward_split", 5, "2022-05-02")
    assert verdicts[key1]["status"] == "verified"
    assert verdicts[key1]["source_rank"] == 0
    assert verdicts[key2]["source_rank"] == 2  # rank is the position in the argument list
    assert set(hashes) == {"a.json", "b.json"}
    assert load_verifications([]) == ({}, {})


def test_split_audit_on_a_two_name_frame(tmp_path: Path) -> None:
    split = make_series(simfin_id=1, ticker="SPL", n=200, splits=[(110, 5)], seed=11)
    plain = make_series(simfin_id=2, ticker="PLN", n=200, seed=5)
    bars = pl.concat([split.frame, plain.frame])
    effective = split.dates[next(i for i in range(110, 200) if split.adj_volume[i] % 5)]
    path = tmp_path / "v.json"
    _write(path, _result(1, "verified", 5, effective.isoformat()))
    audit = build_split_audit(
        bars,
        export_first=split.dates[0],
        export_last=split.dates[-1],
        verification_paths=[path],
        min_run=K,
    )
    detection = audit.section["detection"]
    assert isinstance(detection, dict)
    assert detection["accepted_dated_forward_split_events"] == 1
    assert detection["securities_with_accepted_forward_split"] == 1
    assert detection["not_assessable_fewer_than_min_run_rows"] == 0
    features = {r["simfin_id"]: r for r in audit.features.iter_rows(named=True)}
    assert features[1]["n_split_events_verified"] == 1
    assert features[1]["n_split_events_accepted"] == 1
    assert 2 not in features  # no event, no feature row: the pipeline fills zeros
    assert audit.events.row(0, named=True)["sec_verification_status"] == "verified"
    profile = audit.section["false_positive_profile"]
    assert isinstance(profile, dict)
    windows = profile["windows"]
    assert isinstance(windows, list)
    at_min_run = next(w for w in windows if w["run_length"] == K)
    assert at_min_run["false_positive_rate"] is None  # zero by construction: only a bound
    assert at_min_run["windows_with_common_factor"] == 0
    raw = audit.section["raw_close_reconstruction"]
    assert isinstance(raw, dict)
    assert raw["rows_total"] == 400
    rebuilt = audit.raw_close.filter(pl.col("simfin_id") == 1)
    before = rebuilt.filter(pl.col("Date") < effective)
    assert set(before["cumulative_split_factor"].to_list()) == {5}
    assert set(
        rebuilt.filter(pl.col("Date") >= effective)["cumulative_split_factor"].to_list()
    ) == {1}
