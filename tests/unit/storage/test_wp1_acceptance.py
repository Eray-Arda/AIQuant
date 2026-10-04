"""WP1 plan acceptance tests (docs/plan_phase0a.md, WP1 "Tests") [G p.5, 7, 26].

Mapping from the plan bullet to the tests below (registry bullet: see
``tests/unit/registry/test_wp1_acceptance_registry.py``):

=====================================================  =======================================
Plan WP1 test                                           Test(s)
=====================================================  =======================================
Overwrite attempts raise                                test_plan_overwrite_attempts_raise_*
A SHA-256 mismatch is detected                          test_plan_sha256_mismatch_is_detected_*
A refreshed file yields a new snapshot_id               test_plan_refreshed_file_*
The registry rejects UPDATE/DELETE                      (registry acceptance module)
A cache-key change invalidates the cache                test_plan_cache_key_change_*
A release is blocked when the coverage report is        test_plan_release_blocked_when_coverage_*
  missing (and the other release-gate conditions)       test_plan_release_blocked_when_*_
                                                        test_plan_release_blocked_lists_all_*
=====================================================  =======================================
"""

import hashlib
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.registry.sqlite_events import Registry
from aiquant.storage.catalog import DerivedCache, RunManifest, cache_key, resolve_run
from aiquant.storage.errors import (
    ChecksumMismatchError,
    ImmutableSnapshotError,
    ReleaseBlockedError,
    ReleaseVersionExistsError,
    SnapshotIntegrityError,
    StaleCacheError,
    StorageError,
)
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore, write_once

from .conftest import COMMIT, FETCHED_AT, ingest_kwargs

CSV = b"a,b\n1,2\n3,4\n5,6\n"
PASS = CheckResult(passed=True, summary="ok", details={"rows": 3})
PUBLISHED_AT = datetime(2026, 10, 4, 11, 0, 0, tzinfo=UTC)


def _ingest(store: SnapshotStore, data: bytes = CSV, **overrides: Any) -> Any:
    kwargs = {**ingest_kwargs(), "original_filename": "prices.csv", **overrides}
    return store.ingest_file("simfin", data, **kwargs)


def _tree(root: Path) -> dict[str, tuple[bytes, int]]:
    """Relative path -> (bytes, mode) of every file under ``root``."""
    return {
        str(p.relative_to(root)): (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


# ---------------------------------------------------------------------------------------------
# Plan test: overwrite attempts raise
# ---------------------------------------------------------------------------------------------


def test_plan_overwrite_attempts_raise_write_once_on_the_stored_data_file(
    store: SnapshotStore,
) -> None:
    snap = _ingest(store)
    data_path = store.snapshot_path(snap.snapshot_id)
    before = _tree(store.raw_root)
    for attempt in (b"different bytes", b"", CSV + b"x", CSV[:-1], CSV.upper()):
        with pytest.raises(ImmutableSnapshotError):
            write_once(data_path, attempt)
    assert _tree(store.raw_root) == before  # every byte and every mode unchanged
    assert store.verify_snapshot(snap.snapshot_id) == snap


def test_plan_overwrite_attempts_raise_write_once_on_the_manifest(store: SnapshotStore) -> None:
    snap = _ingest(store)
    manifest = store.snapshot_dir(snap.snapshot_id) / "manifest.json"
    before = manifest.read_bytes()
    with pytest.raises(ImmutableSnapshotError):
        write_once(manifest, b'{"tampered": true}\n')
    assert manifest.read_bytes() == before


def test_plan_overwrite_attempts_raise_write_once_identical_content_is_the_only_noop(
    tmp_path: Path,
) -> None:
    target = tmp_path / "evidence.bin"
    write_once(target, b"payload")
    inode = target.stat().st_ino
    write_once(target, b"payload")
    assert target.stat().st_ino == inode
    with pytest.raises(ImmutableSnapshotError, match="refusing to overwrite"):
        write_once(target, b"payload!")
    assert target.read_bytes() == b"payload"


def test_plan_overwrite_attempts_raise_snapshot_id_collision_with_different_bytes(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same snapshot_id prefix but a different full SHA-256 must never alias old evidence.

    A real 64-bit prefix collision cannot be built, so the hashing step is replaced.
    """
    first = _ingest(store)
    before = _tree(store.raw_root)

    def fake_stream(fd: int, source: object) -> tuple[str, int]:
        os.close(fd)
        return first.sha256[:16] + "0" * 48, 5

    monkeypatch.setattr("aiquant.storage.snapshot._stream_to", fake_stream)
    with pytest.raises(ImmutableSnapshotError, match="already registered for different bytes"):
        _ingest(store, b"other bytes")
    monkeypatch.undo()
    assert _tree(store.raw_root) == before
    assert len(store.registry.list_snapshots()) == 1
    assert len(store.registry.events()) == 1


def test_plan_overwrite_attempts_raise_unregistered_file_at_the_target_path(
    store: SnapshotStore,
) -> None:
    """A foreign file already sitting at the destination is never replaced."""
    snap = _ingest(store)
    refreshed = CSV + b"7,8\n"
    new_id = f"simfin-{hashlib.sha256(refreshed).hexdigest()[:16]}"
    squatter = store.raw_root / "simfin" / new_id / "prices.csv"
    squatter.parent.mkdir()
    squatter.write_bytes(b"squatting bytes")
    with pytest.raises(ImmutableSnapshotError, match="refusing to overwrite"):
        _ingest(store, refreshed)
    assert squatter.read_bytes() == b"squatting bytes"
    assert store.registry.get_snapshot(new_id) is None
    assert store.verify_snapshot(snap.snapshot_id) == snap


def test_plan_overwrite_attempts_raise_publishing_an_existing_release_version(
    registry: Registry, tmp_path: Path, store: SnapshotStore
) -> None:
    snap = _ingest(store)
    parquet = tmp_path / "w" / "part.parquet"
    parquet.parent.mkdir()
    pl.DataFrame({"x": [1, 2, 3]}).write_parquet(parquet)
    coverage = tmp_path / "w" / "cov.txt"
    coverage.write_text("covered\n")
    kwargs: dict[str, Any] = {
        "table_name": "prices", "version": "v1", "parquet_files": [parquet],
        "input_snapshot_ids": [snap.snapshot_id], "schema_check": PASS,
        "duplicate_reconciliation": PASS, "coverage_report_path": coverage,
        "code_commit": COMMIT, "published_at_utc": PUBLISHED_AT,
        "normalized_root": tmp_path / "normalized",
        "raw_root": tmp_path / "raw",
    }  # fmt: skip
    publish_release(registry, **kwargs)
    before = _tree(tmp_path / "normalized")
    pl.DataFrame({"x": [9, 9, 9, 9]}).write_parquet(parquet)  # corrected data, same version
    with pytest.raises(ReleaseVersionExistsError):
        publish_release(registry, **kwargs)
    assert _tree(tmp_path / "normalized") == before
    assert len(registry.list_releases()) == 1


# ---------------------------------------------------------------------------------------------
# Plan test: a SHA-256 mismatch is detected (tamper with the stored file bytes)
# ---------------------------------------------------------------------------------------------


def _flip_first_bit(data: bytes) -> bytes:
    return bytes([data[0] ^ 0x01]) + data[1:]


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_flip_first_bit, id="one-bit-flip-same-size"),
        pytest.param(lambda b: b[:-1] + bytes([b[-1] ^ 0xFF]), id="last-byte-changed"),
        pytest.param(lambda b: b[:-1], id="truncated-by-one-byte"),
        pytest.param(lambda b: b + b"\n", id="one-byte-appended"),
        pytest.param(lambda b: b"", id="emptied"),
        pytest.param(lambda b: b.replace(b"1,2", b"2,1"), id="values-swapped-same-size"),
    ],
)
def test_plan_sha256_mismatch_is_detected_when_stored_bytes_are_tampered(
    store: SnapshotStore, tamper: Any
) -> None:
    snap = _ingest(store)
    path = store.snapshot_path(snap.snapshot_id)
    original = path.read_bytes()
    path.chmod(0o644)  # tamper as an adversary with write access would
    path.write_bytes(tamper(original))
    assert path.read_bytes() != original
    with pytest.raises(ChecksumMismatchError) as info:
        store.verify_snapshot(snap.snapshot_id)
    assert snap.sha256 in str(info.value)  # the expected hash is reported
    assert isinstance(info.value, SnapshotIntegrityError)
    assert isinstance(info.value, StorageError)
    # Re-ingesting the *original* bytes must not paper over the damage.
    with pytest.raises(ChecksumMismatchError):
        _ingest(store, original)
    assert path.read_bytes() == tamper(original)  # and it did not "repair" the file either
    assert len(store.registry.list_snapshots()) == 1


def test_plan_sha256_mismatch_is_detected_for_the_untampered_file_it_passes(
    store: SnapshotStore,
) -> None:
    """Control: verification does not cry wolf."""
    snap = _ingest(store)
    for _ in range(3):
        assert store.verify_snapshot(snap.snapshot_id) == snap


def test_plan_sha256_mismatch_detection_is_per_snapshot(store: SnapshotStore) -> None:
    good = _ingest(store)
    bad = _ingest(store, CSV + b"7,8\n")
    path = store.snapshot_path(bad.snapshot_id)
    path.chmod(0o644)
    path.write_bytes(b"corrupted")
    assert store.verify_snapshot(good.snapshot_id) == good
    with pytest.raises(ChecksumMismatchError):
        store.verify_snapshot(bad.snapshot_id)


# ---------------------------------------------------------------------------------------------
# Plan test: a refreshed file yields a new snapshot_id; old snapshot + manifest byte-identical
# ---------------------------------------------------------------------------------------------


def test_plan_refreshed_file_gets_new_snapshot_id_and_old_snapshot_stays_byte_identical(
    store: SnapshotStore,
) -> None:
    old = _ingest(store)
    old_dir = store.snapshot_dir(old.snapshot_id)
    old_data = (old_dir / "prices.csv").read_bytes()
    old_manifest = (old_dir / "manifest.json").read_bytes()
    old_tree = _tree(old_dir)
    old_inodes = {p.name: p.stat().st_ino for p in old_dir.iterdir()}
    old_mtimes = {p.name: p.stat().st_mtime_ns for p in old_dir.iterdir()}
    old_row = store.registry.get_snapshot(old.snapshot_id)
    old_events = store.registry.events("source_snapshot", old.snapshot_id)

    refreshed = CSV.replace(b"5,6", b"5,7")  # vendor restated one value; same size
    new = _ingest(
        store, refreshed, fetched_at_utc=FETCHED_AT + timedelta(days=30), url="https://x.invalid/v2"
    )

    assert new.snapshot_id != old.snapshot_id
    assert new.sha256 != old.sha256
    assert new.provider == old.provider
    new_dir = store.snapshot_dir(new.snapshot_id)
    assert new_dir != old_dir
    assert (new_dir / "prices.csv").read_bytes() == refreshed
    # Old evidence: bytes, manifest, modes, inodes, mtimes, registry row and events untouched.
    assert (old_dir / "prices.csv").read_bytes() == old_data
    assert (old_dir / "manifest.json").read_bytes() == old_manifest
    assert _tree(old_dir) == old_tree
    assert {p.name: p.stat().st_ino for p in old_dir.iterdir()} == old_inodes
    assert {p.name: p.stat().st_mtime_ns for p in old_dir.iterdir()} == old_mtimes
    assert store.registry.get_snapshot(old.snapshot_id) == old_row == old
    assert store.registry.events("source_snapshot", old.snapshot_id) == old_events
    assert store.verify_snapshot(old.snapshot_id) == old
    assert store.verify_snapshot(new.snapshot_id) == new
    assert [s.snapshot_id for s in store.registry.list_snapshots()] == [
        old.snapshot_id,
        new.snapshot_id,
    ]


def test_plan_refreshed_file_with_unchanged_bytes_is_not_a_new_snapshot(
    store: SnapshotStore,
) -> None:
    first = _ingest(store)
    again = _ingest(store, fetched_at_utc=FETCHED_AT + timedelta(days=30))
    assert again.snapshot_id == first.snapshot_id
    assert len(store.registry.list_snapshots()) == 1


def test_plan_refreshed_file_in_another_source_is_a_different_snapshot(
    store: SnapshotStore,
) -> None:
    a = store.ingest_file("simfin", CSV, original_filename="p.csv", **ingest_kwargs())  # type: ignore[arg-type]
    b = store.ingest_file("french", CSV, original_filename="p.csv", **ingest_kwargs())  # type: ignore[arg-type]
    assert a.sha256 == b.sha256
    assert a.snapshot_id.startswith("simfin-")
    assert b.snapshot_id.startswith("french-")
    assert a.snapshot_id != b.snapshot_id


def test_plan_refreshed_file_ids_follow_an_independent_sha256_oracle(store: SnapshotStore) -> None:
    """snapshot_id is checked against hashlib here, not against the production helper."""
    for data in (b"", b"x", CSV, os.urandom(0) + b"\x00\xff" * 100):
        snap = store.ingest_file("simfin", data, original_filename="f.bin", **ingest_kwargs())  # type: ignore[arg-type]
        assert snap.snapshot_id == "simfin-" + hashlib.sha256(data).hexdigest()[:16]
        assert snap.byte_size == len(data)
    # Published constant: SHA-256 of the empty string.
    empty = store.ingest_file("simfin", b"", original_filename="f.bin", **ingest_kwargs())  # type: ignore[arg-type]
    assert empty.snapshot_id == "simfin-e3b0c44298fc1c14"


# ---------------------------------------------------------------------------------------------
# Plan test: a cache-key change invalidates the cache (StaleCacheError, no data returned)
# ---------------------------------------------------------------------------------------------

_BASE_KEY_ARGS = ("data-v1", "operator-v1", "universe-v1", "split-v1", "spec-hash-v1")
_KEY_PARTS = ("data_version", "operator_version", "universe_version", "split_version", "spec_hash")


@pytest.mark.parametrize("index", range(5), ids=_KEY_PARTS)
def test_plan_cache_key_change_raises_stale_cache_error_and_returns_no_data(
    tmp_path: Path, index: int
) -> None:
    cache = DerivedCache(tmp_path / "features")
    original = cache_key(*_BASE_KEY_ARGS)
    secret_payload = b"SENTINEL-PAYLOAD-0xC0FFEE"
    cache.put("momentum", original, secret_payload)
    assert cache.get("momentum", original) == secret_payload

    changed_args = list(_BASE_KEY_ARGS)
    changed_args[index] += "-changed"
    changed = cache_key(*changed_args)
    assert changed != original

    result: bytes | None = None
    with pytest.raises(StaleCacheError) as info:
        result = cache.get("momentum", changed)
    assert result is None  # nothing was returned
    assert b"SENTINEL" not in str(info.value).encode()  # nor leaked through the message
    assert original in str(info.value)
    assert changed in str(info.value)
    # Failing visibly must not silently refresh or delete the entry.
    assert cache.get("momentum", original) == secret_payload


def test_plan_cache_key_change_through_a_changed_run_manifest(
    registry: Registry, store: SnapshotStore, tmp_path: Path
) -> None:
    """A refreshed vendor file changes the resolved snapshot, hence the data version, hence key."""
    old = _ingest(store)
    refreshed = _ingest(store, CSV + b"7,8\n")
    manifest_old = resolve_run(registry, {"prices": old.snapshot_id})
    manifest_new = resolve_run(registry, {"prices": refreshed.snapshot_id})
    assert manifest_old.data_version != manifest_new.data_version
    key_old = cache_key(manifest_old.data_version, "op-1", "uni-1", "split-1", "spec-1")
    key_new = cache_key(manifest_new.data_version, "op-1", "uni-1", "split-1", "spec-1")
    cache = DerivedCache(tmp_path / "features")
    cache.put("signal", key_old, b"computed on the old vendor file")
    with pytest.raises(StaleCacheError):
        cache.get("signal", key_new)
    assert cache.get("signal", key_old) == b"computed on the old vendor file"
    # Same bindings re-resolved give the same data version (cache stays valid).
    assert resolve_run(registry, {"prices": old.snapshot_id}).data_version == (
        manifest_old.data_version
    )
    assert RunManifest.from_json(manifest_old.to_json()).data_version == manifest_old.data_version


def test_plan_cache_key_golden_vector_pins_the_key_format() -> None:
    """Pinned literal: any change to the key format would silently orphan every cache.

    The literal was produced by an independent implementation of the documented formula
    (design 4.5): sha256 of sorted-key compact JSON with the namespace string.
    """
    import json

    document = {
        "namespace": "aiquant.cache_key.v1",
        "data_version": "data-v1",
        "operator_version": "operator-v1",
        "universe_version": "universe-v1",
        "split_version": "split-v1",
        "spec_hash": "spec-hash-v1",
    }
    independent = hashlib.sha256(
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert cache_key(*_BASE_KEY_ARGS) == independent
    assert independent == "23cf46e49caa970ff8b0f7658aa31aa15bf8739198a1f543198d4abc5e98f0fc"


# ---------------------------------------------------------------------------------------------
# Plan test: a release is blocked when the coverage report is missing (and its siblings)
# ---------------------------------------------------------------------------------------------


@pytest.fixture
def snapshot_id(store: SnapshotStore) -> str:
    return str(_ingest(store).snapshot_id)


@pytest.fixture
def parquet(tmp_path: Path) -> Path:
    path = tmp_path / "work" / "part-0.parquet"
    path.parent.mkdir(exist_ok=True)
    pl.DataFrame({"security_id": ["A", "B", "C"], "close": [1.0, 2.0, 3.0]}).write_parquet(path)
    return path


@pytest.fixture
def coverage(tmp_path: Path) -> Path:
    path = tmp_path / "work" / "coverage.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text("coverage: 3 securities\n")
    return path


def _good_kwargs(tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path) -> dict[str, Any]:
    return {
        "table_name": "prices",
        "version": "v1",
        "parquet_files": [parquet],
        "input_snapshot_ids": [snapshot_id],
        "schema_check": PASS,
        "duplicate_reconciliation": PASS,
        "coverage_report_path": coverage,
        "code_commit": COMMIT,
        "published_at_utc": PUBLISHED_AT,
        "normalized_root": tmp_path / "normalized",
        "raw_root": tmp_path / "raw",
    }


def _assert_nothing_published(registry: Registry, tmp_path: Path) -> None:
    assert registry.list_releases() == []
    assert [e for e in registry.events() if e.entity_type == "release"] == []
    assert not (tmp_path / "normalized").exists(), "a blocked release must not touch the zone"


def test_plan_release_gate_passes_with_all_evidence(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    """Control for the blocked cases below: the same inputs publish when complete."""
    record = publish_release(registry, **_good_kwargs(tmp_path, snapshot_id, parquet, coverage))
    assert record.release_id == "prices@v1"
    assert registry.get_release("prices@v1") == record


def test_plan_release_blocked_when_coverage_report_is_missing_none(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage) | {"coverage_report_path": None}
    with pytest.raises(ReleaseBlockedError) as info:
        publish_release(registry, **kwargs)
    message = str(info.value)
    assert "coverage report path is missing" in message
    assert "schema check" not in message
    assert "duplicate" not in message
    assert "snapshot" not in message
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_when_coverage_report_is_missing_on_disk(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage)
    kwargs["coverage_report_path"] = tmp_path / "work" / "never_written.txt"
    with pytest.raises(ReleaseBlockedError, match="coverage report does not exist"):
        publish_release(registry, **kwargs)
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_when_coverage_report_is_empty(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    coverage.write_text("")
    with pytest.raises(ReleaseBlockedError, match="coverage report is empty"):
        publish_release(registry, **_good_kwargs(tmp_path, snapshot_id, parquet, coverage))
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_when_coverage_report_is_a_directory(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage)
    kwargs["coverage_report_path"] = tmp_path / "work"
    with pytest.raises(ReleaseBlockedError, match="coverage report does not exist"):
        publish_release(registry, **kwargs)
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_when_schema_check_failed(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage)
    kwargs["schema_check"] = CheckResult(
        passed=False, summary="column close has type str", details={"bad_columns": 1}
    )
    with pytest.raises(ReleaseBlockedError) as info:
        publish_release(registry, **kwargs)
    message = str(info.value)
    assert "schema check did not pass: column close has type str" in message
    assert "duplicate" not in message
    assert "coverage" not in message
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_when_schema_check_is_absent(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage) | {"schema_check": None}
    with pytest.raises(ReleaseBlockedError, match="schema check result is missing"):
        publish_release(registry, **kwargs)
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_when_duplicate_reconciliation_failed(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage)
    kwargs["duplicate_reconciliation"] = CheckResult(
        passed=False, summary="3 duplicate keys unresolved", details={"duplicates": 3}
    )
    with pytest.raises(ReleaseBlockedError) as info:
        publish_release(registry, **kwargs)
    message = str(info.value)
    assert "duplicate-key reconciliation did not pass: 3 duplicate keys unresolved" in message
    assert "schema check" not in message
    assert "coverage" not in message
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_when_duplicate_reconciliation_is_absent(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage)
    kwargs["duplicate_reconciliation"] = None
    with pytest.raises(ReleaseBlockedError, match="duplicate-key reconciliation result is missing"):
        publish_release(registry, **kwargs)
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_when_there_are_no_input_snapshots(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage) | {"input_snapshot_ids": []}
    with pytest.raises(ReleaseBlockedError) as info:
        publish_release(registry, **kwargs)
    message = str(info.value)
    assert "no input snapshot IDs given" in message
    assert "schema check" not in message
    assert "coverage" not in message
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_when_an_input_snapshot_is_not_registered(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage)
    kwargs["input_snapshot_ids"] = [snapshot_id, "simfin-0123456789abcdef"]
    with pytest.raises(ReleaseBlockedError, match="'simfin-0123456789abcdef' is not registered"):
        publish_release(registry, **kwargs)
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_lists_all_problems_together(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path
) -> None:
    kwargs = _good_kwargs(tmp_path, snapshot_id, parquet, coverage)
    kwargs.update(
        schema_check=CheckResult(passed=False, summary="schema broke", details={"bad_columns": 1}),
        duplicate_reconciliation=CheckResult(
            passed=False, summary="dups remain", details={"duplicates": 2}
        ),
        coverage_report_path=None,
        input_snapshot_ids=[],
    )
    with pytest.raises(ReleaseBlockedError) as info:
        publish_release(registry, **kwargs)
    message = str(info.value)
    for expected in (
        "schema check did not pass: schema broke",
        "duplicate-key reconciliation did not pass: dups remain",
        "coverage report path is missing",
        "no input snapshot IDs given",
    ):
        assert expected in message
    assert message.count(";") == 3  # exactly four problems, in one message
    assert message.startswith("release prices@v1 is blocked: ")
    _assert_nothing_published(registry, tmp_path)


def test_plan_release_blocked_lists_every_kind_of_problem_in_one_message(
    registry: Registry, tmp_path: Path, snapshot_id: str, parquet: Path
) -> None:
    junk = tmp_path / "work" / "junk.parquet"
    junk.write_bytes(b"not parquet at all")
    with pytest.raises(ReleaseBlockedError) as info:
        publish_release(
            registry,
            table_name="prices",
            version="v1",
            parquet_files=[junk, tmp_path / "work" / "no spaces allowed.parquet"],
            input_snapshot_ids=["simfin-0123456789abcdef", "simfin-0123456789abcdef"],
            schema_check=None,
            duplicate_reconciliation=CheckResult(
                passed=False, summary="bad", details={"duplicates": 1}
            ),
            coverage_report_path=tmp_path / "work" / "missing.txt",
            code_commit=COMMIT,
            published_at_utc=PUBLISHED_AT,
            normalized_root=tmp_path / "normalized",
            raw_root=tmp_path / "raw",
        )
    message = str(info.value)
    for expected in (
        "schema check result is missing",
        "duplicate-key reconciliation did not pass: bad",
        "coverage report does not exist",
        "input snapshot IDs contain duplicates",
        "'simfin-0123456789abcdef' is not registered",
        "unreadable Parquet file",
        "invalid Parquet file name 'no spaces allowed.parquet'",
    ):
        assert expected in message, expected
    _assert_nothing_published(registry, tmp_path)
