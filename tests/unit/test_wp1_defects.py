"""WP1 production defects found by the tester, expressed as FAILING tests (no xfail, no skip).

Each test states the documented contract it checks. They failed against commit a4d7e02 (26
failing cases) and pass since the fixer corrected production code; they were NOT weakened to get
green (only the two constructor inputs ``row_count_basis`` and a 40-hex ``adapter_commit`` were
added, decisions D14 and D16). Production locations are given as ``file:line`` at the time of
writing, on a4d7e02.

D1  src/aiquant/utc.py:33          to_utc_iso_z is not fixed-width for years < 1000
D2  src/aiquant/utc.py:43          parse_utc_iso_z accepts non-canonical text
D3  src/aiquant/registry/sqlite_events.py:173
                                   SourceSnapshot accepts any fetched_at that ends in 'Z'
D4  src/aiquant/storage/snapshot.py:264 (+ sqlite_events.py:166-169)
                                   row_count/byte_size type and range are not validated
D5  src/aiquant/storage/snapshot.py:292-296,321-327
                                   adopted-manifest ingest records a wrong row_count_basis
"""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.snapshot import SnapshotStore
from aiquant.utc import parse_utc_iso_z, to_utc_iso_z

SHA = "ab" * 32
FETCHED_AT = datetime(2026, 10, 4, 9, 30, 0, tzinfo=UTC)


def _kwargs(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "url": "https://example.invalid/data.bin",
        "fetched_at_utc": FETCHED_AT,
        "schema_version": "v1",
        "license_note": "test",
        "adapter_commit": "0" * 40,
        "coverage_note": "not yet measured",
        "original_filename": "x.bin",
    }
    base.update(overrides)
    return base


def _valid() -> SourceSnapshot:
    return SourceSnapshot(
        snapshot_id=f"simfin-{SHA[:16]}",
        provider="simfin",
        url="u",
        fetched_at="2026-10-04T09:30:00.000000Z",
        sha256=SHA,
        byte_size=3,
        row_count=2,
        row_count_basis="caller_supplied",
        schema_version="v",
        license_note="l",
        coverage="c",
        adapter_commit="a" * 40,
    )


@pytest.fixture
def store(tmp_path: Path) -> Any:
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: datetime(2026, 10, 4, tzinfo=UTC))
    yield SnapshotStore(registry, tmp_path / "raw")
    registry.close()


# -- D1 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (datetime(5, 1, 1, tzinfo=UTC), "0005-01-01T00:00:00.000000Z"),
        (datetime(999, 12, 31, 23, 59, 59, tzinfo=UTC), "0999-12-31T23:59:59.000000Z"),
        (datetime(1, 1, 1, tzinfo=UTC), "0001-01-01T00:00:00.000000Z"),
    ],
)
def test_d1_to_utc_iso_z_is_fixed_width_for_years_below_1000(
    moment: datetime, expected: str
) -> None:
    """Contract (utc.py docstring, design 3.1): fixed width so lexical order equals time order."""
    assert to_utc_iso_z(moment) == expected
    assert parse_utc_iso_z(to_utc_iso_z(moment)) == moment


def test_d1_lexical_order_equals_time_order_across_the_year_1000_boundary() -> None:
    early = datetime(999, 12, 31, 23, 59, 59, tzinfo=UTC)
    late = datetime(1000, 1, 1, tzinfo=UTC)
    assert early < late
    assert to_utc_iso_z(early) < to_utc_iso_z(late)  # currently '999-...' > '1000-...'


# -- D2 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "2026-1-4T9:3:0.5Z",  # unpadded fields
        "2026-10-04T09:30:00.5Z",  # fewer than six fractional digits
        "2026-10-04T09:30:00.123Z",
        "2026-10-04T09:30:00.000000z",  # lowercase z
    ],
)
def test_d2_parse_utc_iso_z_rejects_everything_that_is_not_canonical(text: str) -> None:
    """Contract (utc.py docstring): raises ValueError if text is not the canonical format."""
    with pytest.raises(ValueError, match="not a canonical UTC timestamp"):
        parse_utc_iso_z(text)


# -- D3 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fetched_at",
    [
        "garbageZ",
        "Z",
        "2026-10-04Z",
        "2026-10-04T09:30:00Z",  # not microsecond precision (design 3.1)
        "2026-13-45T99:99:99.000000Z",
        "2026-10-04T09:30:00.000000+00:00Z",
    ],
)
def test_d3_source_snapshot_requires_a_canonical_utc_timestamp(fetched_at: str) -> None:
    """Contract (design 3.1): fetched_at is UTC ISO-8601 with Z, microsecond precision."""
    with pytest.raises(ValueError, match="fetched_at"):
        replace(_valid(), fetched_at=fetched_at)


def test_d3_tampered_manifest_timestamp_is_rejected_at_parse_time() -> None:
    data = _valid().to_manifest_dict()
    data["fetched_at"] = "not a timestampZ"
    with pytest.raises(ValueError, match="fetched_at"):
        SourceSnapshot.from_manifest_dict(data)


# -- D4 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [3.5, 3.0, float("nan"), float("inf"), 2**63, 2**70],
    ids=["float-3.5", "float-3.0", "nan", "inf", "2**63", "2**70"],
)
def test_d4_ingest_rejects_a_non_integer_or_out_of_range_row_count_before_writing(
    store: SnapshotStore, bad: Any
) -> None:
    """Contract (design 4.2 step 1): row_count, if given, is an int >= 0; invalid -> ValueError.

    Today the raw file and manifest are installed first. A float then yields a snapshot whose
    manifest can never be read back (verify_snapshot raises SnapshotIntegrityError forever; inf
    raises OverflowError), and an int >= 2**63 raises OverflowError from the registry insert
    after the files are already on disk, leaving an orphan that every retry adopts and re-fails.
    """
    with pytest.raises(ValueError, match="row_count"):
        store.ingest_file("simfin", b"payload", row_count=bad, **_kwargs())
    assert not store.raw_root.exists() or not any(store.raw_root.rglob("*"))
    assert store.registry.list_snapshots() == []


@pytest.mark.parametrize("bad", [1.5, 2.0, float("nan"), float("inf")])
def test_d4_source_snapshot_requires_integer_row_count_and_byte_size(bad: float) -> None:
    """Contract (design 3.1): byte_size is an int >= 0; row_count is an int >= 0 or null."""
    with pytest.raises(ValueError, match="row_count"):
        replace(_valid(), row_count=bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="byte_size"):
        replace(_valid(), byte_size=bad)  # type: ignore[arg-type]


# -- D5 ---------------------------------------------------------------------------------------


def test_d5_adopted_manifest_ingest_does_not_claim_the_retry_row_count_was_used(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contract (design 3.1 / decision 3): the ingested event's ``row_count_basis`` explains the
    registered ``row_count``.

    Scenario: an ingest of a .zip (row count not computable, so null) dies before registration.
    The retry passes ``row_count=42``; step 6 adopts the surviving manifest (row_count null), so
    the registry holds null, yet the event says ``caller_supplied`` -- an audit-trail lie about why
    the value is what it is.
    """

    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("simulated crash before the registry insert")

    monkeypatch.setattr(store.registry, "register_snapshot", crash)
    with pytest.raises(RuntimeError, match="simulated crash"):
        store.ingest_file("simfin", b"PK-not-a-real-zip", **_kwargs(original_filename="x.zip"))
    monkeypatch.undo()

    snap = store.ingest_file(
        "simfin", b"PK-not-a-real-zip", row_count=42, **_kwargs(original_filename="x.zip")
    )
    assert snap.row_count is None  # the adopted manifest wins (documented)
    (event,) = store.registry.events("source_snapshot", snap.snapshot_id)
    assert event.payload["recovered_from_existing_manifest"] is True
    assert event.payload["row_count_basis"] != "caller_supplied", json.dumps(event.payload)
