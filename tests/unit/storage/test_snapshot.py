"""WP1 builder smoke tests for the raw zone (full harness: quant-tester)."""

import json
import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.registry.sqlite_events import Registry
from aiquant.storage.snapshot import (
    ChecksumMismatchError,
    ImmutableSnapshotError,
    SnapshotIntegrityError,
    SnapshotNotFoundError,
    SnapshotStore,
    write_once,
)

from .conftest import FETCHED_AT, ingest_kwargs

CSV = b"a,b\n1,2\n3,4\n5,6\n"


def _ingest(store: SnapshotStore, data: bytes = CSV, **overrides: Any) -> Any:
    kwargs = {**ingest_kwargs(), "original_filename": "prices.csv", **overrides}
    return store.ingest_file("simfin", data, **kwargs)


def test_ingest_layout_hash_manifest_and_registry(store: SnapshotStore, registry: Registry) -> None:
    snap = _ingest(store)
    assert snap.provider == "simfin"
    assert snap.snapshot_id == f"simfin-{snap.sha256[:16]}"
    assert snap.byte_size == len(CSV)
    assert snap.row_count is None  # CSV rows are never counted automatically (D14)
    assert snap.row_count_basis == "unavailable:csv_not_auto_counted"
    assert snap.fetched_at == "2026-10-04T09:30:00.000000Z"
    path = store.raw_root / "simfin" / snap.snapshot_id / "prices.csv"
    assert path.read_bytes() == CSV
    manifest = json.loads((path.parent / "manifest.json").read_text())
    assert manifest == snap.to_manifest_dict()
    assert list(manifest) == sorted(manifest)  # canonical key order in the file
    assert registry.get_snapshot(snap.snapshot_id) == snap
    event = registry.events("source_snapshot", snap.snapshot_id)[0]
    assert event.code_commit == snap.adapter_commit
    assert event.payload["row_count_basis"] == "unavailable:csv_not_auto_counted"
    assert event.payload["original_filename"] == "prices.csv"


def test_manifest_fields_exact(store: SnapshotStore) -> None:
    snap = _ingest(store)
    manifest_path = store.snapshot_path(snap.snapshot_id).parent / "manifest.json"
    assert set(json.loads(manifest_path.read_text())) == {
        "snapshot_id", "provider", "url", "fetched_at", "sha256", "byte_size",
        "row_count", "row_count_basis", "schema_version", "license_note", "coverage",
        "adapter_commit",
    }  # fmt: skip


def test_files_are_read_only(store: SnapshotStore) -> None:
    snap = _ingest(store)
    path = store.snapshot_path(snap.snapshot_id)
    assert stat.S_IMODE(path.stat().st_mode) == 0o444
    assert stat.S_IMODE((path.parent / "manifest.json").stat().st_mode) == 0o444


def test_identical_bytes_are_idempotent(store: SnapshotStore, registry: Registry) -> None:
    first = _ingest(store)
    path = store.snapshot_path(first.snapshot_id)
    inode_before = path.stat().st_ino
    second = _ingest(store, fetched_at_utc=FETCHED_AT + timedelta(days=3), url="https://other")
    assert second == first  # the stored record, not the new arguments
    assert path.stat().st_ino == inode_before
    assert len(registry.list_snapshots()) == 1
    assert len(registry.events()) == 1
    assert sorted(p.name for p in path.parent.iterdir()) == ["manifest.json", "prices.csv"]
    assert [p.name for p in (store.raw_root / "simfin").iterdir()] == [first.snapshot_id]  # no temp


def test_changed_bytes_give_new_snapshot_and_keep_the_old_one(store: SnapshotStore) -> None:
    old = _ingest(store)
    new = _ingest(store, CSV + b"7,8\n")
    assert new.snapshot_id != old.snapshot_id
    assert store.verify_snapshot(old.snapshot_id) == old
    assert store.verify_snapshot(new.snapshot_id) == new
    assert store.snapshot_path(old.snapshot_id).read_bytes() == CSV
    assert new.row_count is None


def test_same_bytes_different_source_is_a_different_snapshot(store: SnapshotStore) -> None:
    a = store.ingest_file("simfin", CSV, original_filename="x.csv", **ingest_kwargs())  # type: ignore[arg-type]
    b = store.ingest_file("french", CSV, original_filename="x.csv", **ingest_kwargs())  # type: ignore[arg-type]
    assert a.snapshot_id != b.snapshot_id
    assert a.sha256 == b.sha256


def test_write_once_refuses_different_content_and_accepts_identical(tmp_path: Path) -> None:
    target = tmp_path / "x" / "file.bin"
    write_once(target, b"one")
    write_once(target, b"one")  # identical: no-op
    with pytest.raises(ImmutableSnapshotError):
        write_once(target, b"two")
    assert target.read_bytes() == b"one"
    assert stat.S_IMODE(target.stat().st_mode) == 0o444
    assert [p.name for p in target.parent.iterdir()] == ["file.bin"]  # no temp left behind


def test_overwrite_of_an_existing_snapshot_path_raises(store: SnapshotStore) -> None:
    snap = _ingest(store)
    with pytest.raises(ImmutableSnapshotError):
        write_once(store.snapshot_path(snap.snapshot_id), b"different bytes")
    assert store.verify_snapshot(snap.snapshot_id) == snap


def test_id_collision_with_different_bytes_raises(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same 16-hex prefix, different full hash: refuse to alias the existing evidence.

    A real 64-bit prefix collision cannot be constructed, so the hashing step is faked.
    """
    first = _ingest(store)
    colliding_sha = first.sha256[:16] + "0" * 48
    assert colliding_sha != first.sha256

    def fake_stream(fd: int, source: object) -> tuple[str, int]:
        os.close(fd)
        return colliding_sha, 1

    monkeypatch.setattr("aiquant.storage.snapshot._stream_to", fake_stream)
    with pytest.raises(ImmutableSnapshotError, match="different bytes"):
        _ingest(store, b"anything else")
    monkeypatch.undo()
    assert store.verify_snapshot(first.snapshot_id) == first


def test_verify_detects_tampering(store: SnapshotStore) -> None:
    snap = _ingest(store)
    path = store.snapshot_path(snap.snapshot_id)
    path.chmod(0o644)
    path.write_bytes(b"a,b\n9,9\n9,9\n9,9\n")  # same length class, different bytes
    with pytest.raises(ChecksumMismatchError, match=snap.sha256):
        store.verify_snapshot(snap.snapshot_id)
    with pytest.raises(ChecksumMismatchError):  # re-ingesting the original bytes also fails loudly
        _ingest(store)


def test_verify_detects_missing_file_extra_file_and_manifest_edit(store: SnapshotStore) -> None:
    snap = _ingest(store)
    directory = store.snapshot_dir(snap.snapshot_id)
    manifest = directory / "manifest.json"
    manifest.chmod(0o644)
    original = manifest.read_text()
    manifest.write_text(original.replace('"test-v1"', '"edited"'))
    with pytest.raises(SnapshotIntegrityError, match="disagrees"):
        store.verify_snapshot(snap.snapshot_id)
    manifest.write_text(original)
    (directory / "stray.txt").write_text("x")
    with pytest.raises(SnapshotIntegrityError, match="exactly one data file"):
        store.verify_snapshot(snap.snapshot_id)
    (directory / "stray.txt").unlink()
    (directory / "prices.csv").unlink()
    with pytest.raises(SnapshotIntegrityError):
        store.verify_snapshot(snap.snapshot_id)


def test_verify_unknown_snapshot(store: SnapshotStore) -> None:
    with pytest.raises(SnapshotNotFoundError):
        store.verify_snapshot("simfin-0123456789abcdef")
    with pytest.raises(ValueError, match="invalid snapshot_id"):
        store.verify_snapshot("../../etc/passwd")


def test_naive_fetched_at_rejected(store: SnapshotStore) -> None:
    with pytest.raises(ValueError, match="naive"):
        _ingest(store, fetched_at_utc=datetime(2026, 10, 4, 9, 30))
    assert not (store.raw_root / "simfin").exists() or not any(
        p for p in (store.raw_root / "simfin").iterdir()
    )


def test_non_utc_fetched_at_rejected(store: SnapshotStore) -> None:
    with pytest.raises(ValueError, match="UTC"):
        _ingest(
            store, fetched_at_utc=datetime(2026, 10, 4, 9, 30, tzinfo=timezone(timedelta(hours=3)))
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"original_filename": "../evil.csv"},
        {"original_filename": "a/b.csv"},
        {"original_filename": "manifest.json"},
        {"original_filename": ".."},
        {"original_filename": ""},
        {"url": " "},
        {"license_note": ""},
        {"coverage_note": ""},
        {"schema_version": ""},
        {"adapter_commit": ""},
        {"row_count": -1},
        {"row_count": True},
    ],
)
def test_invalid_arguments_rejected_before_any_write(
    store: SnapshotStore, overrides: dict[str, Any]
) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - message varies per parameter
        _ingest(store, **overrides)
    assert not store.raw_root.exists() or not list(store.raw_root.rglob("*"))


@pytest.mark.parametrize("source", ["Simfin", "sim-fin", "../x", "", "a b", "a/b"])
def test_invalid_source_rejected(store: SnapshotStore, source: str) -> None:
    with pytest.raises(ValueError, match="invalid source"):
        store.ingest_file(source, CSV, original_filename="x.csv", **ingest_kwargs())  # type: ignore[arg-type]


def test_bytes_need_a_filename_and_path_defaults_to_its_name(
    store: SnapshotStore, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="original_filename is required"):
        store.ingest_file("simfin", CSV, **ingest_kwargs())  # type: ignore[arg-type]
    src = tmp_path / "vendor_drop" / "export.csv"
    src.parent.mkdir()
    src.write_bytes(CSV)
    snap = store.ingest_file("simfin", src, **ingest_kwargs())  # type: ignore[arg-type]
    assert store.snapshot_path(snap.snapshot_id).name == "export.csv"
    assert src.read_bytes() == CSV  # the source file is untouched
    with pytest.raises(FileNotFoundError):
        store.ingest_file("simfin", tmp_path / "nope.csv", **ingest_kwargs())  # type: ignore[arg-type]


def test_row_count_rules(store: SnapshotStore, registry: Registry, tmp_path: Path) -> None:
    # CSV: never counted automatically (D14), not even a header-only file (no stand-in 0).
    header_only = _ingest(store, b"a,b\n", original_filename="h.csv")
    assert header_only.row_count is None
    quoted = _ingest(store, b'a,b\n"x\ny",2\n\n3,4\n', original_filename="q.csv")
    assert quoted.row_count is None
    assert quoted.row_count_basis == "unavailable:csv_not_auto_counted"
    counted = _ingest(store, b"a,b\n1,2\n3,4\n5,6\n", original_filename="q.csv", row_count=3)
    assert counted.row_count == 3
    assert counted.row_count_basis == "caller_supplied"
    # Parquet: from the footer.
    parquet_path = tmp_path / "t.parquet"
    pl.DataFrame({"x": [1, 2, 3, 4, 5]}).write_parquet(parquet_path)
    pq_snap = store.ingest_file("osap", parquet_path, **ingest_kwargs())  # type: ignore[arg-type]
    assert pq_snap.row_count == 5
    # Unsupported format: None, never 0, with the reason recorded.
    zipped = _ingest(store, b"PK\x03\x04 not really", original_filename="f.zip")
    assert zipped.row_count is None
    payload = registry.events("source_snapshot", zipped.snapshot_id)[0].payload
    assert payload["row_count_basis"] == "unavailable:unsupported_format:.zip"
    # Undecodable CSV and empty CSV: None with the same reason.
    bad = _ingest(store, b"\xff\xfe\x00\x01,\x80\n1,2\n", original_filename="bad.csv")
    assert bad.row_count is None
    assert (
        registry.events("source_snapshot", bad.snapshot_id)[0].payload["row_count_basis"]
        == "unavailable:csv_not_auto_counted"
    )
    empty = _ingest(store, b"", original_filename="empty.csv")
    assert empty.row_count is None
    # Corrupt Parquet: None with reason.
    corrupt = _ingest(store, b"not parquet", original_filename="c.parquet")
    assert corrupt.row_count is None
    # Caller-supplied count wins and is recorded as such.
    supplied = _ingest(store, b"zzz", original_filename="s.zip", row_count=42)
    assert supplied.row_count == 42
    assert (
        registry.events("source_snapshot", supplied.snapshot_id)[0].payload["row_count_basis"]
        == "caller_supplied"
    )


def test_interrupted_ingest_is_completed_by_the_next_one(
    store: SnapshotStore, registry: Registry
) -> None:
    """Crash between manifest write and registry insert: rerun adopts the surviving manifest."""
    first = _ingest(store)
    directory = store.snapshot_dir(first.snapshot_id)
    # Simulate the crash by rebuilding a registry that never saw the row.
    fresh = Registry(registry.path.parent / "fresh.sqlite3")
    try:
        store2 = SnapshotStore(fresh, store.raw_root)
        # A retry that supplies a different fetched_at is refused, naming the field ...
        with pytest.raises(SnapshotIntegrityError, match=r"fields \['fetched_at'\]"):
            store2.ingest_file(
                "simfin", CSV, original_filename="prices.csv",
                **{**ingest_kwargs(), "fetched_at_utc": FETCHED_AT + timedelta(days=9)},
            )  # type: ignore[arg-type]  # fmt: skip
        assert fresh.get_snapshot(first.snapshot_id) is None
        # ... and one that agrees on every supplied field adopts the surviving manifest.
        again = store2.ingest_file("simfin", CSV, original_filename="prices.csv", **ingest_kwargs())  # type: ignore[arg-type]
        assert again == first
        assert fresh.get_snapshot(first.snapshot_id) == first
        assert (
            fresh.events("source_snapshot")[0].payload["recovered_from_existing_manifest"] is True
        )
    finally:
        fresh.close()
    fresh2 = Registry(registry.path.parent / "fresh2.sqlite3")
    try:
        store3 = SnapshotStore(fresh2, store.raw_root)
        # A different file name in that directory is refused.
        with pytest.raises(SnapshotIntegrityError, match="different file"):
            store3.ingest_file(
                "simfin", CSV, original_filename="other.csv",
                **{**ingest_kwargs(), "fetched_at_utc": FETCHED_AT},
            )  # type: ignore[arg-type]  # fmt: skip
    finally:
        fresh2.close()
    assert sorted(p.name for p in directory.iterdir()) == ["manifest.json", "prices.csv"]
