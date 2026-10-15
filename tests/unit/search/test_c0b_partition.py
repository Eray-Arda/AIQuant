"""C0b partition lock: the real committed matrix, the synthetic refusals and determinism.

Covers ``specs/c0b_design.md`` §3/§5: the coverage rules of C0b-2, the refusals of C0b-3, the
digest rules of C0b-4 and the spec request reader. The real-matrix test measures the committed
``reports/pb1/source_by_instrument.json`` (read-only) and pins the measured lock's invariants —
the exact numbers it produces are reported at the C0b landing and written into the spec by the
phase-2 freeze, never assumed by this test.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from c0b_support import (
    REAL_MATRIX,
    SYNTH_FIRST_MONTH,
    SYNTH_LAST_MONTH,
    SYNTH_REQUEST,
    daily_slice_row,
    matrix_document,
    monthly_row,
    panel_rows,
    real_spec_text,
    write_matrix,
)

from aiquant.search.partition import (
    MIN_HOLDOUT_RESERVE_MONTHS,
    REQUIRED_FEEDS,
    PartitionLockError,
    PartitionLockRefusal,
    PartitionRequest,
    measure_lock,
    measure_partition_lock,
    month_end,
    month_key,
    month_range,
    month_start,
    partition_request_from_spec,
    read_matrix,
)
from aiquant.search.spec import load_search_spec, parse_search_spec


def _refusal_code(exc_info: pytest.ExceptionInfo[PartitionLockError]) -> PartitionLockRefusal:
    return exc_info.value.code


def _synthetic_matrix(tmp_path: Path, **kwargs: object) -> Path:
    rows = panel_rows(**kwargs)  # type: ignore[arg-type]
    return write_matrix(tmp_path / "matrix.json", matrix_document(rows))


# ------------------------------------------------------------------------------------ month math
def test_month_helpers_are_exact_and_refuse_non_months() -> None:
    assert month_key(date(2020, 1, 31)) == "2020-01"
    assert month_start("2020-02") == date(2020, 2, 1)
    assert month_end("2020-02") == date(2020, 2, 29)  # a leap year's own end
    assert month_range("2020-11", "2021-02") == ("2020-11", "2020-12", "2021-01", "2021-02")
    with pytest.raises(PartitionLockError) as exc_info:
        month_start("2020-13")
    # a month argument is request-shaped input: the code names the request path, not a matrix
    assert _refusal_code(exc_info) is PartitionLockRefusal.PARTITION_REQUEST_INVALID
    with pytest.raises(PartitionLockError):
        month_range("2021-02", "2020-11")


# ------------------------------------------------------------------------------- the real matrix
def test_the_committed_matrix_measures_the_locked_panel() -> None:
    """The PD30 lock measured from the committed PB1 matrix (the C0b phase-1 measurement)."""
    spec = load_search_spec(Path("specs/search_spec.yaml"))
    request = partition_request_from_spec(spec)
    lock = measure_partition_lock(REAL_MATRIX, request=request)
    # the required feeds cover the whole span and the panel months are contiguous
    assert lock.panel_months == 81
    assert lock.first_discovery_date == date(2020, 1, 1)
    assert lock.market_data_cutoff == date(2026, 9, 30)  # the PD30 target
    assert lock.discovery_blocks >= request.min_blocks
    # the matrix's own SHA-256 is the coverage digest (the md companion states the same value)
    assert lock.matrix_sha256 == "a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165"
    # the three regions lie inside the panel and the holdout reserves its 12+ months
    discovery = lock.region("discovery")
    validation = lock.region("validation")
    holdout = lock.region("holdout")
    assert (discovery.start, discovery.end) == (date(2020, 1, 1), date(2023, 12, 31))
    assert (validation.start, validation.end) == (date(2024, 1, 1), date(2025, 3, 31))
    assert (holdout.start, holdout.end) == (date(2025, 4, 1), date(2026, 9, 30))
    assert holdout.months >= MIN_HOLDOUT_RESERVE_MONTHS
    for region in (discovery, validation, holdout):
        assert region.panel_months == region.months
        assert region.min_joint > 0
    # the unclosed trailing month's daily slice is recorded and never extends the cutoff
    slice_fact = lock.unclosed_month_slice
    assert slice_fact is not None
    assert slice_fact["feeds"] == ["um_klines"]
    assert slice_fact["first_day"] == "2026-10-01"
    assert slice_fact["last_day"] == "2026-10-09"
    # the fills are the three leaf values the freeze writes
    fills = lock.fills()
    assert fills == {
        "partition.first_discovery_date": "2020-01-01",
        "partition.market_data_cutoff": "2026-09-30",
        "partition.coverage_digest": lock.matrix_sha256,
    }


def test_the_real_matrix_measurement_is_deterministic() -> None:
    spec = load_search_spec(Path("specs/search_spec.yaml"))
    request = partition_request_from_spec(spec)
    first = measure_partition_lock(REAL_MATRIX, request=request)
    second = measure_partition_lock(REAL_MATRIX, request=request)
    assert first.as_mapping() == second.as_mapping()
    assert first.evidence_projection_sha256 == second.evidence_projection_sha256


def test_the_request_reads_the_frozen_spec_leaves() -> None:
    spec = load_search_spec(Path("specs/search_spec.yaml"))
    request = partition_request_from_spec(spec)
    assert request.discovery_end == date(2023, 12, 31)
    assert request.holdout_end == date(2026, 9, 30)
    assert request.min_blocks == 4
    assert request.block_months == 6


# ------------------------------------------------------------------------------------ refusals
def test_a_missing_matrix_refuses_naming_the_input(tmp_path: Path) -> None:
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(tmp_path / "absent.json", request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) is PartitionLockRefusal.MATRIX_MISSING
    assert "absent.json" in str(exc_info.value)


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(matrix_document([], schema="not_the_schema"), id="wrong_schema"),
        pytest.param(matrix_document([]), id="no_rows"),
        pytest.param(
            matrix_document([monthly_row("um_klines", "AAAUSDT", "2020-01", "2020-02")]),
            id="unparseable_month",
        ),
    ],
)
def test_an_unsupported_matrix_refuses(tmp_path: Path, document: dict[str, object]) -> None:
    path = write_matrix(tmp_path / "matrix.json", document)
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(path, request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) in {
        PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
        PartitionLockRefusal.REQUIRED_FEED_MISSING,
    }


def test_a_non_int_matrix_files_field_refuses(tmp_path: Path) -> None:
    """A raw ``ValueError`` from ``int(...)`` can never leak: the field is validated typed."""
    row = monthly_row("um_klines", "AAAUSDT", SYNTH_FIRST_MONTH, SYNTH_LAST_MONTH)
    row["files"] = "many"
    rows = [row, *panel_rows()[1:]]
    path = write_matrix(tmp_path / "matrix.json", matrix_document(rows))
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(path, request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) is PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED
    assert "files='many'" in str(exc_info.value)


def test_a_non_int_walk_forward_leaf_refuses(tmp_path: Path) -> None:
    """The block-rule leaves are read typed too (no ``int('four')`` ValueError leak)."""
    text = real_spec_text().replace(
        "  min_non_overlapping_test_blocks:\n    value: 4",
        '  min_non_overlapping_test_blocks:\n    value: "four"',
        1,
    )
    assert text != real_spec_text()
    with pytest.raises(PartitionLockError) as exc_info:
        partition_request_from_spec(parse_search_spec(text))
    assert _refusal_code(exc_info) is PartitionLockRefusal.PARTITION_SPEC_UNRESOLVED
    assert "not an int" in str(exc_info.value)


def test_a_duplicate_matrix_row_refuses(tmp_path: Path) -> None:
    row = monthly_row("um_klines", "AAAUSDT", SYNTH_FIRST_MONTH, SYNTH_LAST_MONTH)
    path = write_matrix(tmp_path / "matrix.json", matrix_document([row, dict(row)]))
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(path, request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) is PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED


def test_a_missing_required_feed_refuses(tmp_path: Path) -> None:
    path = _synthetic_matrix(tmp_path, feeds=REQUIRED_FEEDS[:2])
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(path, request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) is PartitionLockRefusal.REQUIRED_FEED_MISSING
    assert REQUIRED_FEEDS[2] in str(exc_info.value)


def test_no_jointly_covered_month_refuses(tmp_path: Path) -> None:
    # every feed carries rows, but no instrument is covered by all three in any month
    rows = [
        monthly_row(
            feed, f"{feed.replace('_', '').upper()}ONLY", SYNTH_FIRST_MONTH, SYNTH_LAST_MONTH
        )
        for feed in REQUIRED_FEEDS
    ]
    path = write_matrix(tmp_path / "matrix.json", matrix_document(rows))
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(path, request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) is PartitionLockRefusal.NO_PANEL_MONTH


def test_an_unordered_request_refuses() -> None:
    request = PartitionRequest(
        discovery_end=date(2021, 12, 31),
        validation_start=date(2021, 1, 1),
        validation_end=date(2022, 3, 31),
        holdout_start=date(2022, 4, 1),
        holdout_end=date(2023, 3, 31),
        min_blocks=4,
        block_months=6,
    )
    with pytest.raises(PartitionLockError) as exc_info:
        request.check()
    assert _refusal_code(exc_info) is PartitionLockRefusal.PARTITION_REQUEST_INVALID


def test_a_short_holdout_reserve_refuses() -> None:
    request = PartitionRequest(
        discovery_end=date(2021, 12, 31),
        validation_start=date(2022, 1, 1),
        validation_end=date(2022, 3, 31),
        holdout_start=date(2022, 4, 1),
        holdout_end=date(2022, 12, 31),  # 9 months, below the [G p.21] 12-month floor
        min_blocks=4,
        block_months=6,
    )
    with pytest.raises(PartitionLockError) as exc_info:
        request.check()
    assert _refusal_code(exc_info) is PartitionLockRefusal.PARTITION_REQUEST_INVALID
    assert "12-18-month" in str(exc_info.value)


def test_a_panel_starting_after_the_discovery_end_refuses(tmp_path: Path) -> None:
    path = _synthetic_matrix(tmp_path, first="2022-06", last="2024-06")
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(path, request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) is PartitionLockRefusal.DISCOVERY_REGION_EMPTY


def test_a_hole_inside_the_partition_refuses(tmp_path: Path) -> None:
    # the funding feed loses 2022-02 for both symbols: the month stops being a panel month
    path = _synthetic_matrix(
        tmp_path,
        first="2020-01",
        last="2023-12",
        missing=tuple(("um_funding_rate", symbol, "2022-02") for symbol in ("AAAUSDT", "BBBUSDT")),
    )
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(path, request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) is PartitionLockRefusal.PANEL_GAP_IN_PARTITION
    assert "2022-02" in str(exc_info.value)


def test_a_cutoff_before_the_holdout_end_refuses(tmp_path: Path) -> None:
    # the panel ends before the frozen holdout does: PD30's re-lock case, never a silent shrink
    path = _synthetic_matrix(tmp_path, first="2020-01", last="2022-12")
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(path, request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) is PartitionLockRefusal.CUTOFF_BEFORE_PARTITION_END


def test_insufficient_discovery_blocks_refuse(tmp_path: Path) -> None:
    # one month shorter: 23 months of discovery cannot hold four six-month blocks
    path = _synthetic_matrix(
        tmp_path,
        first="2020-02",
        last=SYNTH_LAST_MONTH,
        extra_rows=(daily_slice_row("AAAUSDT", "2023-04-01", "2023-04-09"),),
    )
    with pytest.raises(PartitionLockError) as exc_info:
        measure_partition_lock(path, request=SYNTH_REQUEST)
    assert _refusal_code(exc_info) is PartitionLockRefusal.DISCOVERY_BLOCKS_INSUFFICIENT


def test_the_boundary_panel_just_supports_the_request(tmp_path: Path) -> None:
    """Exactly four six-month blocks and a 12-month holdout: the lock is written, not refused."""
    rows = panel_rows()
    rows.append(daily_slice_row("AAAUSDT", "2023-04-01", "2023-04-09"))
    path = write_matrix(tmp_path / "matrix.json", matrix_document(rows))
    lock = measure_partition_lock(path, request=SYNTH_REQUEST)
    assert lock.discovery_blocks == 4
    assert lock.first_discovery_date == date(2020, 1, 1)
    assert lock.market_data_cutoff == date(2023, 3, 31)
    assert lock.unclosed_month_slice is not None
    assert lock.unclosed_month_slice["last_day"] == "2023-04-09"


def test_an_unresolved_spec_leaf_refuses() -> None:
    # the request's date leaves are resolved in the real DRAFT; simulate an unresolved one
    text = real_spec_text()
    broken = text.replace(
        '  discovery_end:\n    value: "2023-12-31"',
        "  discovery_end:\n    unresolved: true",
        1,
    )
    assert broken != text
    spec = parse_search_spec(broken)
    with pytest.raises(PartitionLockError) as exc_info:
        partition_request_from_spec(spec)
    assert _refusal_code(exc_info) is PartitionLockRefusal.PARTITION_SPEC_UNRESOLVED
    assert "partition.discovery_end" in str(exc_info.value)


# ------------------------------------------------------------------------------- the evidence
def test_the_projection_digest_changes_with_a_measured_fact(tmp_path: Path) -> None:
    first = measure_partition_lock(
        _synthetic_matrix(tmp_path, last="2023-03"), request=SYNTH_REQUEST
    )
    second_lock = measure_partition_lock(
        _synthetic_matrix(
            tmp_path,
            last="2023-03",
            extra_rows=(monthly_row("um_klines", "CCCUSDT", "2020-01", "2023-03"),),
        ),
        request=SYNTH_REQUEST,
    )
    assert first.evidence_projection_sha256 != second_lock.evidence_projection_sha256
    # ... but the file digest only depends on the bytes, so a different file has a different one
    assert first.matrix_sha256 != second_lock.matrix_sha256


def test_read_matrix_reports_the_file_digest(tmp_path: Path) -> None:
    import hashlib

    path = _synthetic_matrix(tmp_path)
    evidence = read_matrix(path)
    assert evidence.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    lock = measure_lock(evidence, request=SYNTH_REQUEST)
    assert lock.matrix_sha256 == evidence.sha256
