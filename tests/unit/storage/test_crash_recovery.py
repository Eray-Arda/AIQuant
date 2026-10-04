"""WP1 crash-recovery tests.

Documented behaviour (design ``specs/wp1_design.md`` 4.2 and 4.4):

* Ingest crash points after the data file or manifest is installed and before the registry
  insert leave an *unregistered* directory. The next ingest of the same bytes completes it, and
  step 6 adopts the surviving ``manifest.json`` as the record to register (orphan-manifest
  adoption). A disagreeing or unreadable manifest, a foreign file name or different bytes at the
  destination are ``SnapshotIntegrityError`` / ``ImmutableSnapshotError``, never overwritten.
* Release crash between the directory rename and the registry commit leaves an orphan directory;
  the next publish of that version raises ``ReleaseVersionExistsError`` (visible, human decides)
  and never overwrites it. The registry transaction of a dead process is rolled back.

Soft crashes are injected with monkeypatching; hard crashes use a real subprocess that dies with
``os._exit`` at the crash point.
"""

import hashlib
import json
import shutil
import subprocess
import sys
import textwrap
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.errors import (
    ImmutableSnapshotError,
    ReleaseVersionExistsError,
    SnapshotIntegrityError,
)
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import MANIFEST_NAME, SnapshotStore

from .conftest import COMMIT, FETCHED_AT, ingest_kwargs

CSV = b"a,b\n1,2\n3,4\n5,6\n"
RETRY_LATER = FETCHED_AT + timedelta(days=9)


def _ingest(store: SnapshotStore, data: bytes = CSV, **overrides: Any) -> SourceSnapshot:
    kwargs: dict[str, Any] = {**ingest_kwargs(), "original_filename": "prices.csv", **overrides}
    return store.ingest_file("simfin", data, **kwargs)


def _crash_during_registration(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch, data: bytes = CSV, **overrides: Any
) -> str:
    """Run an ingest that dies when it reaches the registry insert; return the snapshot dir."""

    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("simulated crash before the registry insert")

    monkeypatch.setattr(store.registry, "register_snapshot", crash)
    with pytest.raises(RuntimeError, match="simulated crash"):
        _ingest(store, data, **overrides)
    monkeypatch.undo()
    (directory,) = (p for p in (store.raw_root / "simfin").iterdir() if p.is_dir())
    return directory.name


# ---------------------------------------------------------------------------------------------
# Orphan-manifest adoption
# ---------------------------------------------------------------------------------------------


def test_orphan_manifest_is_adopted_by_the_next_ingest_of_the_same_bytes(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = _crash_during_registration(store, monkeypatch)
    directory = store.raw_root / "simfin" / snapshot_id
    # State after the crash: evidence on disk, nothing in the registry.
    assert sorted(p.name for p in directory.iterdir()) == [MANIFEST_NAME, "prices.csv"]
    assert store.registry.get_snapshot(snapshot_id) is None
    assert store.registry.events() == []
    orphan_manifest = (directory / MANIFEST_NAME).read_bytes()
    orphan_data = (directory / "prices.csv").read_bytes()

    # A retry with *different* provenance arguments is refused, naming every differing field.
    with pytest.raises(SnapshotIntegrityError, match=r"fields \['coverage', 'fetched_at', 'url'\]"):
        _ingest(
            store,
            fetched_at_utc=RETRY_LATER,
            url="https://retry.invalid/other",
            coverage_note="later",
        )
    assert store.registry.get_snapshot(snapshot_id) is None
    assert (directory / MANIFEST_NAME).read_bytes() == orphan_manifest

    # A retry that agrees on every supplied field adopts the surviving manifest.
    recovered = _ingest(store)

    assert recovered.snapshot_id == snapshot_id
    assert recovered.fetched_at == "2026-10-04T09:30:00.000000Z"
    assert recovered.url == "https://example.invalid/data.csv"
    assert recovered.coverage == "not yet measured"
    assert recovered.to_manifest_json().encode() == orphan_manifest  # byte-identical adoption
    assert (directory / MANIFEST_NAME).read_bytes() == orphan_manifest  # file not rewritten
    assert (directory / "prices.csv").read_bytes() == orphan_data
    assert store.registry.get_snapshot(snapshot_id) == recovered
    (event,) = store.registry.events("source_snapshot", snapshot_id)
    assert event.payload["recovered_from_existing_manifest"] is True
    assert store.verify_snapshot(snapshot_id) == recovered
    # A third ingest is now the ordinary idempotent path.
    assert _ingest(store) == recovered
    assert len(store.registry.events()) == 1


def test_orphan_adoption_preserves_the_original_row_count_even_if_the_retry_differs(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = _crash_during_registration(store, monkeypatch, row_count=3)
    recovered = _ingest(store)  # the retry supplies no count: the adopted record's count stands
    assert recovered.row_count == 3
    assert recovered.row_count_basis == "caller_supplied"
    assert store.registry.get_snapshot(snapshot_id).row_count == 3  # type: ignore[union-attr]
    (event,) = store.registry.events("source_snapshot", snapshot_id)
    assert event.payload["row_count_basis"] == "caller_supplied"


def test_orphan_adoption_refuses_a_conflicting_explicit_row_count(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = _crash_during_registration(store, monkeypatch, row_count=3)
    with pytest.raises(SnapshotIntegrityError, match=r"fields \['row_count'\]"):
        _ingest(store, row_count=4)
    assert store.registry.get_snapshot(snapshot_id) is None
    assert _ingest(store, row_count=3).row_count == 3  # the same explicit count is fine


def test_crash_after_data_file_before_manifest_is_completed_with_the_new_arguments(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("simulated crash before the manifest")

    monkeypatch.setattr(SnapshotStore, "_write_manifest", crash)
    with pytest.raises(RuntimeError, match="before the manifest"):
        _ingest(store)
    monkeypatch.undo()
    (directory,) = (p for p in (store.raw_root / "simfin").iterdir() if p.is_dir())
    assert [p.name for p in directory.iterdir()] == ["prices.csv"]  # data only, no manifest
    assert store.registry.list_snapshots() == []

    done = _ingest(store, fetched_at_utc=RETRY_LATER, url="https://retry.invalid/x")
    # RETRY_LATER: no manifest survived, so the retry's own arguments are used.
    assert done.fetched_at == "2026-10-13T09:30:00.000000Z"
    assert done.url == "https://retry.invalid/x"
    (event,) = store.registry.events("source_snapshot")
    assert event.payload["recovered_from_existing_manifest"] is False
    assert store.verify_snapshot(done.snapshot_id) == done


def test_crash_after_mkdir_before_any_file_is_completed(
    store: SnapshotStore,
) -> None:
    snapshot_id = "simfin-" + hashlib.sha256(CSV).hexdigest()[:16]
    empty_dir = store.snapshot_dir(snapshot_id)
    empty_dir.mkdir(parents=True)
    done = _ingest(store)
    assert done.snapshot_id == snapshot_id
    assert sorted(p.name for p in empty_dir.iterdir()) == [MANIFEST_NAME, "prices.csv"]
    assert store.verify_snapshot(snapshot_id) == done


def test_stale_temp_file_from_a_killed_ingest_does_not_disturb_the_next_one(
    store: SnapshotStore,
) -> None:
    source_dir = store.raw_root / "simfin"
    source_dir.mkdir(parents=True)
    (source_dir / ".ingest-deadbeef").write_bytes(b"half written")
    done = _ingest(store)
    assert store.verify_snapshot(done.snapshot_id) == done
    assert (source_dir / ".ingest-deadbeef").read_bytes() == b"half written"  # left alone


def test_orphan_data_file_with_different_content_is_never_overwritten(
    store: SnapshotStore,
) -> None:
    snapshot_id = "simfin-" + hashlib.sha256(CSV).hexdigest()[:16]
    directory = store.snapshot_dir(snapshot_id)
    directory.mkdir(parents=True)
    (directory / "prices.csv").write_bytes(b"corrupt residue")
    with pytest.raises(ImmutableSnapshotError, match="refusing to overwrite"):
        _ingest(store)
    assert (directory / "prices.csv").read_bytes() == b"corrupt residue"
    assert store.registry.get_snapshot(snapshot_id) is None
    assert not (directory / MANIFEST_NAME).exists()
    assert store.registry.events() == []


def test_orphan_directory_with_a_different_file_name_is_refused(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = _crash_during_registration(store, monkeypatch)
    directory = store.raw_root / "simfin" / snapshot_id
    before = sorted(p.name for p in directory.iterdir())
    with pytest.raises(SnapshotIntegrityError, match="already holds a different file"):
        _ingest(store, original_filename="renamed.csv")
    assert sorted(p.name for p in directory.iterdir()) == before
    assert store.registry.get_snapshot(snapshot_id) is None


def test_orphan_manifest_that_disagrees_on_byte_size_is_refused(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = _crash_during_registration(store, monkeypatch)
    manifest = store.raw_root / "simfin" / snapshot_id / MANIFEST_NAME
    data = json.loads(manifest.read_text())
    data["byte_size"] = data["byte_size"] + 1
    manifest.chmod(0o644)
    manifest.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    with pytest.raises(SnapshotIntegrityError, match=r"fields \['byte_size'\]"):
        _ingest(store)
    assert store.registry.get_snapshot(snapshot_id) is None
    assert store.registry.events() == []


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "unreadable or invalid manifest"),
        (b"{broken", "unreadable or invalid manifest"),
        (b"[]", "manifest is not a JSON object"),
        (b'{"snapshot_id": "x"}', "manifest keys differ"),
    ],
)
def test_orphan_manifest_that_is_unreadable_is_refused_not_overwritten(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch, content: bytes, message: str
) -> None:
    snapshot_id = _crash_during_registration(store, monkeypatch)
    manifest = store.raw_root / "simfin" / snapshot_id / MANIFEST_NAME
    manifest.chmod(0o644)
    manifest.write_bytes(content)
    with pytest.raises(SnapshotIntegrityError, match=message):
        _ingest(store)
    assert manifest.read_bytes() == content  # evidence of the problem preserved
    assert store.registry.get_snapshot(snapshot_id) is None


def test_orphan_manifest_with_a_changed_provider_hash_pair_is_refused(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manifest that is internally valid but describes other bytes cannot be adopted."""
    snapshot_id = _crash_during_registration(store, monkeypatch)
    manifest = store.raw_root / "simfin" / snapshot_id / MANIFEST_NAME
    forged = SourceSnapshot(
        snapshot_id="simfin-" + "ab" * 8,
        provider="simfin",
        url="u",
        fetched_at="2026-10-04T09:30:00.000000Z",
        sha256="ab" * 32,
        byte_size=len(CSV),
        row_count=3,
        row_count_basis="caller_supplied",
        schema_version="v",
        license_note="l",
        coverage="c",
        adapter_commit="a" * 40,
    )
    manifest.chmod(0o644)
    manifest.write_text(forged.to_manifest_json())
    with pytest.raises(SnapshotIntegrityError, match=r"fields \[.*'snapshot_id'.*\]"):
        _ingest(store)
    assert store.registry.get_snapshot(snapshot_id) is None


def test_registry_row_without_files_is_reported_not_silently_recreated(
    store: SnapshotStore,
) -> None:
    """The opposite inconsistency: the registry knows a snapshot whose directory vanished."""
    done = _ingest(store)
    shutil.rmtree(store.snapshot_dir(done.snapshot_id))
    with pytest.raises(SnapshotIntegrityError):
        _ingest(store)
    assert not store.snapshot_dir(done.snapshot_id).exists()


def test_failed_registration_is_atomic_row_and_event_together(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_append(**_: object) -> int:
        raise RuntimeError("event append failed")

    monkeypatch.setattr(store.registry, "append_event", failing_append)
    with pytest.raises(RuntimeError, match="event append failed"):
        _ingest(store)
    monkeypatch.undo()
    assert store.registry.list_snapshots() == []  # no row without its event
    done = _ingest(store)  # and the recovery path still completes afterwards
    assert store.registry.get_snapshot(done.snapshot_id) == done
    assert len(store.registry.events()) == 1


# ---------------------------------------------------------------------------------------------
# Hard crash (os._exit) during ingest, in a real subprocess
# ---------------------------------------------------------------------------------------------

_INGEST_CRASH_SCRIPT = textwrap.dedent(
    """
    import os, sys
    from datetime import UTC, datetime
    from pathlib import Path
    from aiquant.registry.sqlite_events import Registry
    from aiquant.storage.snapshot import SnapshotStore

    root = Path(sys.argv[1])
    registry = Registry(root / "registry.sqlite3")

    def die(*args, **kwargs):
        os._exit(9)  # no cleanup handlers, no finally blocks

    registry.register_snapshot = die
    store = SnapshotStore(registry, root / "raw")
    store.ingest_file(
        "simfin", b"a,b\\n1,2\\n3,4\\n5,6\\n", original_filename="prices.csv",
        url="https://example.invalid/data.csv",
        fetched_at_utc=datetime(2026, 10, 4, 9, 30, tzinfo=UTC),
        schema_version="test-v1", license_note="test data, not redistributable",
        adapter_commit="0123456789abcdef0123456789abcdef01234567",
        coverage_note="not yet measured",
    )
    """
)


def test_hard_crash_during_ingest_is_recoverable_by_rerunning(tmp_path: Path) -> None:
    result = subprocess.run(  # noqa: S603 - fixed argv, test-controlled script
        [sys.executable, "-c", _INGEST_CRASH_SCRIPT, str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 9, result.stderr
    (source_dir,) = [tmp_path / "raw" / "simfin"]
    snapshot_dirs = [p for p in source_dir.iterdir() if p.is_dir()]
    assert len(snapshot_dirs) == 1
    assert sorted(p.name for p in snapshot_dirs[0].iterdir()) == [MANIFEST_NAME, "prices.csv"]
    leftovers = [p.name for p in source_dir.iterdir() if p.is_file()]
    assert all(name.startswith(".ingest-") for name in leftovers)  # the killed run's temp file

    with Registry(
        tmp_path / "registry.sqlite3", clock=lambda: datetime(2026, 10, 5, tzinfo=UTC)
    ) as reg:
        assert reg.list_snapshots() == []  # the dead process never registered anything
        store = SnapshotStore(reg, tmp_path / "raw")
        done = store.ingest_file("simfin", CSV, original_filename="prices.csv", **ingest_kwargs())  # type: ignore[arg-type]
        assert done.snapshot_id == snapshot_dirs[0].name
        assert done.fetched_at == "2026-10-04T09:30:00.000000Z"
        assert reg.events()[0].payload["recovered_from_existing_manifest"] is True
        assert store.verify_snapshot(done.snapshot_id) == done


# ---------------------------------------------------------------------------------------------
# Releases
# ---------------------------------------------------------------------------------------------

PASS = CheckResult(passed=True, summary="ok", details={"rows": 3})
PUBLISHED_AT = datetime(2026, 10, 4, 11, 0, 0, tzinfo=UTC)


@pytest.fixture
def release_kwargs(store: SnapshotStore, tmp_path: Path) -> dict[str, Any]:
    snapshot = _ingest(store)
    parquet = tmp_path / "work" / "part-0.parquet"
    parquet.parent.mkdir()
    pl.DataFrame({"x": [1, 2, 3]}).write_parquet(parquet)
    coverage = tmp_path / "work" / "coverage.txt"
    coverage.write_text("covered\n")
    return {
        "table_name": "prices",
        "version": "v1",
        "parquet_files": [parquet],
        "input_snapshot_ids": [snapshot.snapshot_id],
        "schema_check": PASS,
        "duplicate_reconciliation": PASS,
        "coverage_report_path": coverage,
        "code_commit": COMMIT,
        "published_at_utc": PUBLISHED_AT,
        "normalized_root": tmp_path / "normalized",
        "raw_root": tmp_path / "raw",
    }


def _no_release_residue(tmp_path: Path) -> bool:
    table_dir = tmp_path / "normalized" / "prices"
    return not table_dir.exists() or not any(table_dir.iterdir())


class _CommitFailsConnection:
    """Proxy for the registry's sqlite connection whose COMMIT fails once."""

    def __init__(self, real: Any) -> None:
        self._real = real
        self.commit_attempts = 0

    def execute(self, sql: str, *args: Any) -> Any:
        if sql == "COMMIT":
            self.commit_attempts += 1
            raise RuntimeError("simulated COMMIT failure")
        return self._real.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def test_failed_commit_after_rename_restores_everything(
    registry: Registry, tmp_path: Path, release_kwargs: dict[str, Any]
) -> None:
    real = registry._conn
    proxy = _CommitFailsConnection(real)
    registry._conn = proxy  # type: ignore[assignment]
    try:
        with pytest.raises(RuntimeError, match="simulated COMMIT failure"):
            publish_release(registry, **release_kwargs)
    finally:
        registry._conn = real
    assert proxy.commit_attempts == 1
    assert _no_release_residue(tmp_path)  # directory renamed back, then staging removed
    assert registry.list_releases() == []
    assert [e for e in registry.events() if e.entity_type == "release"] == []
    # The version is still free: a clean retry succeeds.
    record = publish_release(registry, **release_kwargs)
    assert registry.get_release("prices@v1") == record


def test_failed_rename_rolls_the_registry_transaction_back_and_cleans_staging(
    registry: Registry,
    tmp_path: Path,
    release_kwargs: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_rename(src: object, dst: object) -> None:
        raise OSError("simulated rename failure")

    monkeypatch.setattr("aiquant.storage.release.os.rename", failing_rename)
    with pytest.raises(OSError, match="simulated rename failure"):
        publish_release(registry, **release_kwargs)
    monkeypatch.undo()
    assert _no_release_residue(tmp_path)
    assert registry.list_releases() == []
    assert registry.releases_using_snapshot(release_kwargs["input_snapshot_ids"][0]) == []
    assert [e for e in registry.events() if e.entity_type == "release"] == []
    publish_release(registry, **release_kwargs)  # retry works


def test_failed_file_copy_leaves_no_staging_directory(
    registry: Registry,
    tmp_path: Path,
    release_kwargs: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_copy(src: object, dst: object) -> None:
        raise OSError("simulated copy failure")

    monkeypatch.setattr("aiquant.storage.release.shutil.copyfile", failing_copy)
    with pytest.raises(OSError, match="simulated copy failure"):
        publish_release(registry, **release_kwargs)
    monkeypatch.undo()
    assert _no_release_residue(tmp_path)
    assert registry.list_releases() == []


_RELEASE_CRASH_SCRIPT = textwrap.dedent(
    """
    import os, sys
    from datetime import UTC, datetime
    from pathlib import Path
    import pyarrow as pa
    import pyarrow.parquet as pq
    import aiquant.storage.release as release_module
    from aiquant.registry.sqlite_events import Registry
    from aiquant.storage.release import CheckResult, publish_release

    root = Path(sys.argv[1])
    registry = Registry(Path(sys.argv[3]))
    work = root / "work"
    work.mkdir(exist_ok=True)
    pq.write_table(pa.table({"x": [1, 2, 3]}), work / "part-0.parquet")
    (work / "coverage.txt").write_text("covered\\n")
    real_rename = os.rename

    def rename_then_die(src, dst):
        real_rename(src, dst)  # the directory is now in place ...
        os._exit(9)  # ... but the registry transaction was never committed

    release_module.os.rename = rename_then_die
    publish_release(
        registry,
        table_name="prices",
        version="v1",
        parquet_files=[work / "part-0.parquet"],
        input_snapshot_ids=[sys.argv[2]],
        schema_check=CheckResult(passed=True, summary="ok", details={"rows": 3}),
        duplicate_reconciliation=CheckResult(passed=True, summary="ok", details={"rows": 3}),
        coverage_report_path=work / "coverage.txt",
        code_commit="0" * 40,
        published_at_utc=datetime(2026, 10, 4, 11, tzinfo=UTC),
        normalized_root=root / "normalized",
        raw_root=root / "raw",
    )
    """
)


def test_hard_crash_between_rename_and_commit_leaves_a_visible_orphan_not_a_silent_overwrite(
    store: SnapshotStore, tmp_path: Path
) -> None:
    snapshot = _ingest(store)
    registry = store.registry
    registry.close()  # the child process opens its own connection to the same file
    result = subprocess.run(  # noqa: S603 - fixed argv, test-controlled script
        [
            sys.executable,
            "-c",
            _RELEASE_CRASH_SCRIPT,
            str(tmp_path),
            snapshot.snapshot_id,
            str(registry.path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 9, result.stderr
    orphan = tmp_path / "normalized" / "prices" / "v1"
    assert sorted(p.name for p in orphan.iterdir()) == ["part-0.parquet", "release.json"]
    orphan_bytes = {p.name: p.read_bytes() for p in orphan.iterdir()}

    with Registry(registry.path, clock=lambda: datetime(2026, 10, 5, tzinfo=UTC)) as reopened:
        # The dead process's open transaction is rolled back: no release, inputs or event.
        assert reopened.list_releases() == []
        assert reopened.releases_using_snapshot(snapshot.snapshot_id) == []
        assert [e.entity_type for e in reopened.events()] == ["source_snapshot"]
        assert len(reopened.list_snapshots()) == 1

        parquet = tmp_path / "work" / "part-0.parquet"
        kwargs: dict[str, Any] = {
            "table_name": "prices",
            "version": "v1",
            "parquet_files": [parquet],
            "input_snapshot_ids": [snapshot.snapshot_id],
            "schema_check": PASS,
            "duplicate_reconciliation": PASS,
            "coverage_report_path": tmp_path / "work" / "coverage.txt",
            "code_commit": COMMIT,
            "published_at_utc": PUBLISHED_AT,
            "normalized_root": tmp_path / "normalized",
            "raw_root": tmp_path / "raw",
        }
        with pytest.raises(ReleaseVersionExistsError):
            publish_release(reopened, **kwargs)  # visible, needs a human
        assert {p.name: p.read_bytes() for p in orphan.iterdir()} == orphan_bytes
        assert reopened.list_releases() == []
        # The documented way forward is a new version.
        record = publish_release(reopened, **{**kwargs, "version": "v2"})
        assert record.release_id == "prices@v2"
        assert [r.release_id for r in reopened.list_releases()] == ["prices@v2"]
