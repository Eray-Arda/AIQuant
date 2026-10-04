"""WP1 fixer regression tests: reviewer MAJOR/MINOR items M1, M2, D14-D16 and their neighbours.

Every behaviour here was observed to be wrong on commit a4d7e02 (the pre-fix code): secrets in
URLs were stored, CSV rows were auto-counted, ``.write-once-*`` residue blocked recovery,
dangling symlinks raised raw ``FileNotFoundError``, tampered input snapshots were published,
``CheckResult(passed=1)`` was accepted, corrupt cache entries raised ``JSONDecodeError`` and a
``RunManifest`` accepted blank IDs.
"""

import json
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.catalog import DerivedCache, ResolvedTable, RunManifest
from aiquant.storage.errors import (
    CacheCorruptError,
    ChecksumMismatchError,
    ReleaseBlockedError,
    SecretInUrlError,
    SnapshotIntegrityError,
    StorageError,
)
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import (
    MANIFEST_NAME,
    SnapshotStore,
    validate_source_url,
    write_once,
)

from .conftest import COMMIT, FETCHED_AT, ingest_kwargs

CSV = b"a,b\n1,2\n3,4\n"
PUBLISHED_AT = datetime(2026, 10, 4, 11, 0, 0, tzinfo=UTC)
PASS = CheckResult(passed=True, summary="ok", details={"rows": 3})


def _ingest(store: SnapshotStore, data: bytes | Path = CSV, **overrides: Any) -> SourceSnapshot:
    kwargs: dict[str, Any] = {**ingest_kwargs(), **overrides}
    if isinstance(data, bytes):
        kwargs.setdefault("original_filename", "prices.csv")
    return store.ingest_file(kwargs.pop("source", "simfin"), data, **kwargs)


def _nothing_written(store: SnapshotStore) -> bool:
    return (not store.raw_root.exists() or not any(store.raw_root.rglob("*"))) and (
        store.registry.list_snapshots() == [] and store.registry.events() == []
    )


def _crash_before_registration(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch, data: bytes = CSV, **overrides: Any
) -> str:
    def crash(*_: object, **__: object) -> None:
        raise RuntimeError("simulated crash before the registry insert")

    monkeypatch.setattr(store.registry, "register_snapshot", crash)
    with pytest.raises(RuntimeError, match="simulated crash"):
        _ingest(store, data, **overrides)
    monkeypatch.undo()
    (directory,) = (p for p in (store.raw_root / "simfin").iterdir() if p.is_dir())
    return directory.name


# -- M2 / D15: secrets in URLs ---------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://user:hunter2@example.invalid/x",
        "https://user@example.invalid/x",
        "https://@example.invalid/x",
        "https://:pw@example.invalid/x",
        "https://example.invalid/x?api_key=SECRETVALUE",
        "https://example.invalid/x?API-KEY=SECRETVALUE",
        "https://example.invalid/x?apikey=SECRETVALUE",
        "https://example.invalid/x?ApiKey=SECRETVALUE",
        "https://example.invalid/x?a=1&key=SECRETVALUE",
        "https://example.invalid/x?token=SECRETVALUE",
        "https://example.invalid/x?access_token=SECRETVALUE",
        "https://example.invalid/x?access-token=SECRETVALUE",
        "https://example.invalid/x?accesstoken=SECRETVALUE",
        "https://example.invalid/x?secret=SECRETVALUE",
        "https://example.invalid/x?signature=SECRETVALUE",
        "https://example.invalid/x?sig=SECRETVALUE",
        "https://example.invalid/x?password=SECRETVALUE",
        "https://example.invalid/x?pass=SECRETVALUE",
        "https://example.invalid/x?auth=SECRETVALUE",
        "https://example.invalid/x?credential=SECRETVALUE",
        "https://example.invalid/x?credentials=SECRETVALUE",
        "https://example.invalid/x?TOKEN",  # no value at all
        "https://example.invalid/x?api%5Fkey=SECRETVALUE",  # percent-encoded name
        "https://example.invalid/x?a=1&&token=SECRETVALUE#frag",
        "https://example.invalid/x#access_token=SECRETVALUE",  # OAuth-style fragment
        "https://example.invalid/x?client_secret=SECRETVALUE",
        "https://example.invalid/x?x-api-key=SECRETVALUE",
        "https://example.invalid/x?accessToken=SECRETVALUE",  # camelCase
        "https://example.invalid/x?X-Amz-Signature=SECRETVALUE",
        "https://example.invalid/x?passwd=SECRETVALUE",
        "https://example.invalid/x?authorization=SECRETVALUE",
        "https://example.invalid/x?session=SECRETVALUE",
        "https://example.invalid/x?sessionId=SECRETVALUE",
        "https://example.invalid/x?session_date=SECRETVALUE",  # documented over-rejection
        "https://example.invalid/x?bearer=SECRETVALUE",
        "https://example.invalid/x?jwt=SECRETVALUE",
        "https://example.invalid/x?x%2Dapi%2Dkey=SECRETVALUE",  # percent-encoded separators
        "https://example.invalid/x#client_secret=SECRETVALUE",
        "https://example.invalid/x#x-api-key=SECRETVALUE",
        "https://example.invalid/x#X-Amz-Signature=SECRETVALUE",
    ],
)
def test_urls_with_credentials_are_rejected_before_any_write(
    store: SnapshotStore, url: str
) -> None:
    with pytest.raises(SecretInUrlError) as info:
        _ingest(store, url=url)
    assert "SECRETVALUE" not in str(info.value)  # the value is never echoed
    assert "hunter2" not in str(info.value)
    assert _nothing_written(store)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.invalid/data.csv",
        "https://example.invalid/data.csv?format=csv&year=2026",
        "https://example.invalid/data.csv?keyword=a&monkey=b&signing=c&author=d&passport=e",
        "https://example.invalid/path/key/token/secret",  # names only count as query parameters
        "https://example.invalid/data.csv#section-2",
        "https://example.invalid:8443/data.csv",
        "mailto-not-a-url",
        "https://example.invalid/x?keyword=a&monkey=b&passage=c&signal=d&author=e",
        "https://example.invalid/x?tokenizer=a&sigma=b&Keyword=c",
        "https://example.invalid/x#keyword=a&signal=b&author=c",
        "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip",
        "https://data.sec.gov/submissions/CIK0000320193.json",
        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000320193&type=10-K",
    ],
)
def test_ordinary_urls_are_accepted_verbatim(store: SnapshotStore, url: str) -> None:
    assert _ingest(store, url=url).url == url


def test_secret_in_url_error_is_a_storage_error_and_a_value_error() -> None:
    assert issubclass(SecretInUrlError, StorageError)
    assert issubclass(SecretInUrlError, ValueError)


@pytest.mark.parametrize(
    "url",
    [
        "https://a/b?client_secret=1",
        "https://a/b?x-api-key=1",
        "https://a/b?api_key=1",
        "https://a/b?API-KEY=1",
        "https://a/b?access_token=1",
        "https://a/b?accessToken=1",
        "https://a/b?X-Amz-Signature=1",
        "https://a/b?password=1",
        "https://a/b?auth=1",
        "https://a/b?sig=1",
        "https://a/b#client_secret=1",
        "https://a/b#x-api-key=1",
    ],
)
def test_validate_source_url_rejects_tokenised_credential_names(url: str) -> None:
    with pytest.raises(SecretInUrlError) as info:
        validate_source_url(url)
    assert "=1" not in str(info.value)  # the value is never echoed


@pytest.mark.parametrize(
    "url",
    [
        "https://a/b?keyword=1",
        "https://a/b?monkey=1",
        "https://a/b?passage=1",
        "https://a/b?signal=1",
        "https://a/b?author=1",
        "https://a/b?tokenizer=1",
        "https://a/b?sigma=1",
        "https://a/b#keyword=1&signal=2",
        "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip",
        "https://data.sec.gov/submissions/CIK0000320193.json",
        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000320193&type=10-K",
    ],
)
def test_validate_source_url_accepts_benign_names(url: str) -> None:
    validate_source_url(url)


def test_validate_source_url_is_usable_on_its_own() -> None:
    validate_source_url("https://example.invalid/ok?x=1")
    with pytest.raises(SecretInUrlError):
        validate_source_url("https://a:b@example.invalid/")


# -- D16: adapter_commit -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "commit", ["0" * 40, "0123456789abcdef" * 2 + "01234567", "a" * 40 + "-dirty"]
)
def test_adapter_commit_git_sha_forms_are_accepted(store: SnapshotStore, commit: str) -> None:
    assert _ingest(store, adapter_commit=commit).adapter_commit == commit


@pytest.mark.parametrize(
    "commit",
    ["a", "deadbeef", "0" * 39, "0" * 41, "A" * 40, "g" * 40, "0" * 40 + "-clean",
     "0" * 40 + "-DIRTY", "0" * 40 + "-dirty ", " " + "0" * 40, "0" * 40 + "\n",
     "0" * 40 + "-dirty-dirty"],
)  # fmt: skip
def test_adapter_commit_must_be_a_full_git_sha(store: SnapshotStore, commit: str) -> None:
    with pytest.raises(ValueError, match="adapter_commit"):
        _ingest(store, adapter_commit=commit)
    assert _nothing_written(store)


# -- source length -------------------------------------------------------------------------------


def test_source_may_be_64_characters_but_not_65(store: SnapshotStore) -> None:
    snap = store.ingest_file("s" * 64, CSV, original_filename="x.csv", **ingest_kwargs())  # type: ignore[arg-type]
    assert snap.provider == "s" * 64
    assert store.verify_snapshot(snap.snapshot_id) == snap
    with pytest.raises(ValueError, match="invalid source"):
        store.ingest_file("s" * 65, CSV, original_filename="x.csv", **ingest_kwargs())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="invalid snapshot_id"):
        store.snapshot_dir("s" * 65 + "-" + "0" * 16)


# -- D4: integer validation happens before any write ----------------------------------------


@pytest.mark.parametrize("bad", [True, False, -1, 2**63, 2**64, 1.0, "3", b"3", [3]])
def test_row_count_must_be_a_real_int_below_2_pow_63(store: SnapshotStore, bad: Any) -> None:
    with pytest.raises(ValueError, match="row_count"):
        _ingest(store, row_count=bad)
    assert _nothing_written(store)


def test_row_count_boundaries_are_accepted(store: SnapshotStore) -> None:
    assert _ingest(store, b"a", original_filename="a.bin", row_count=0).row_count == 0
    top = _ingest(store, b"b", original_filename="b.bin", row_count=2**63 - 1)
    assert top.row_count == 2**63 - 1
    assert store.registry.get_snapshot(top.snapshot_id) == top
    assert store.verify_snapshot(top.snapshot_id) == top


# -- M1 / D14: no automatic CSV counting, basis stored everywhere --------------------------


def test_csv_is_not_counted_and_the_reason_is_stored_in_manifest_and_registry(
    store: SnapshotStore,
) -> None:
    snap = _ingest(store)
    assert snap.row_count is None
    assert snap.row_count_basis == "unavailable:csv_not_auto_counted"
    manifest = json.loads((store.snapshot_dir(snap.snapshot_id) / MANIFEST_NAME).read_text())
    assert manifest["row_count"] is None
    assert manifest["row_count_basis"] == "unavailable:csv_not_auto_counted"
    assert store.registry.get_snapshot(snap.snapshot_id) == snap
    (event,) = store.registry.events("source_snapshot", snap.snapshot_id)
    assert event.payload["row_count_basis"] == snap.row_count_basis


def test_multi_block_csv_with_a_caller_count_records_the_caller_basis(store: SnapshotStore) -> None:
    multi = b"preamble\n\nblock1\na,b\n1,2\n\nblock2\nc\n9\n"
    snap = _ingest(store, multi, row_count=3)
    assert (snap.row_count, snap.row_count_basis) == (3, "caller_supplied")
    manifest = json.loads((store.snapshot_dir(snap.snapshot_id) / MANIFEST_NAME).read_text())
    assert manifest["row_count_basis"] == "caller_supplied"
    assert store.registry.get_snapshot(snap.snapshot_id) == snap


def test_parquet_footer_count_is_kept_and_stored_with_its_basis(
    store: SnapshotStore, tmp_path: Path
) -> None:
    path = tmp_path / "t.parquet"
    pl.DataFrame({"x": [1, 2, 3, 4]}).write_parquet(path)
    snap = store.ingest_file("osap", path, **ingest_kwargs())  # type: ignore[arg-type]
    assert (snap.row_count, snap.row_count_basis) == (4, "computed:parquet_metadata")
    assert store.registry.get_snapshot(snap.snapshot_id) == snap


# -- D5 + adoption: compare every field the retry supplies --------------------------------------


@pytest.mark.parametrize(
    ("override", "fields"),
    [
        ({"url": "https://retry.invalid/x"}, ["url"]),
        ({"fetched_at_utc": FETCHED_AT.replace(year=2025)}, ["fetched_at"]),
        ({"schema_version": "other"}, ["schema_version"]),
        ({"license_note": "other"}, ["license_note"]),
        ({"coverage_note": "other"}, ["coverage"]),
        ({"adapter_commit": "f" * 40}, ["adapter_commit"]),
        (
            {"url": "https://retry.invalid/x", "coverage_note": "other"},
            ["coverage", "url"],
        ),
    ],
)
def test_adoption_refuses_any_differing_supplied_field_and_names_it(
    store: SnapshotStore,
    monkeypatch: pytest.MonkeyPatch,
    override: dict[str, Any],
    fields: list[str],
) -> None:
    snapshot_id = _crash_before_registration(store, monkeypatch)
    manifest = store.snapshot_dir(snapshot_id) / MANIFEST_NAME
    before = manifest.read_bytes()
    with pytest.raises(
        SnapshotIntegrityError, match=rf"fields {fields!r}".replace("[", r"\[").replace("]", r"\]")
    ):
        _ingest(store, **override)
    assert manifest.read_bytes() == before
    assert store.registry.get_snapshot(snapshot_id) is None
    assert store.registry.events() == []


def test_adoption_with_identical_arguments_succeeds_and_keeps_the_record(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = _crash_before_registration(store, monkeypatch, row_count=3)
    adopted = _ingest(store, row_count=3)
    assert adopted.snapshot_id == snapshot_id
    assert adopted.row_count == 3
    (event,) = store.registry.events("source_snapshot", snapshot_id)
    assert event.payload["recovered_from_existing_manifest"] is True
    assert "ignored_retry_row_count" not in event.payload


def test_adopted_basis_comes_from_the_adopted_record_and_the_ignored_count_is_recorded(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = _crash_before_registration(store, monkeypatch, original_filename="x.zip")
    adopted = _ingest(store, row_count=42, original_filename="x.zip")
    assert adopted.row_count is None
    assert adopted.row_count_basis == "unavailable:unsupported_format:.zip"
    (event,) = store.registry.events("source_snapshot", snapshot_id)
    assert event.payload["row_count_basis"] == "unavailable:unsupported_format:.zip"
    assert event.payload["ignored_retry_row_count"] == 42
    assert store.registry.get_snapshot(snapshot_id) == adopted


# -- .write-once-* residue and symlinks --------------------------------------------------------


def test_write_once_residue_does_not_block_verify_or_recovery(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = _crash_before_registration(store, monkeypatch)
    directory = store.snapshot_dir(snapshot_id)
    (directory / ".write-once-k3j2h1").write_bytes(b"half a manifest")
    assert store.snapshot_path(snapshot_id).name == "prices.csv"
    recovered = _ingest(store)
    assert recovered.snapshot_id == snapshot_id
    assert store.verify_snapshot(snapshot_id) == recovered
    assert (directory / ".write-once-k3j2h1").read_bytes() == b"half a manifest"  # left alone


def test_a_crash_while_installing_the_manifest_leaves_a_state_the_next_ingest_survives(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kill the ingest at the manifest install, add the temp residue a hard kill would leave."""
    import aiquant.storage.snapshot as snapshot_module

    original = snapshot_module._install_file
    calls = {"n": 0}

    def flaky(tmp: Path, dest: Path, sha256: str) -> None:
        calls["n"] += 1
        if calls["n"] == 2:  # the first install is the data file, the second the manifest
            raise RuntimeError("killed while installing the manifest")
        original(tmp, dest, sha256)

    monkeypatch.setattr(snapshot_module, "_install_file", flaky)
    with pytest.raises(RuntimeError, match="killed"):
        _ingest(store)
    monkeypatch.undo()
    (directory,) = (p for p in (store.raw_root / "simfin").iterdir() if p.is_dir())
    assert not (directory / MANIFEST_NAME).exists()
    (directory / ".write-once-dead").write_bytes(b"{")  # what a SIGKILL inside write_once leaves
    done = _ingest(store)
    assert store.verify_snapshot(done.snapshot_id) == done


def test_symlinked_data_file_is_a_storage_error_on_verify(
    store: SnapshotStore, tmp_path: Path
) -> None:
    snap = _ingest(store)
    path = store.snapshot_path(snap.snapshot_id)
    target = tmp_path / "elsewhere.csv"
    shutil.copyfile(path, target)
    path.chmod(0o644)
    path.unlink()
    path.symlink_to(target)
    with pytest.raises(SnapshotIntegrityError, match="symlink"):
        store.verify_snapshot(snap.snapshot_id)
    with pytest.raises(SnapshotIntegrityError, match="symlink"):
        store.snapshot_path(snap.snapshot_id)


def test_dangling_symlink_as_data_file_is_a_storage_error_not_an_oserror(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot_id = _crash_before_registration(store, monkeypatch)
    directory = store.snapshot_dir(snapshot_id)
    data = directory / "prices.csv"
    data.chmod(0o644)
    data.unlink()
    data.symlink_to(directory / "nonexistent")
    with pytest.raises(SnapshotIntegrityError, match="symlink"):
        _ingest(store)
    assert store.registry.get_snapshot(snapshot_id) is None


def test_dangling_symlink_at_the_target_path_of_a_fresh_ingest_is_a_storage_error(
    store: SnapshotStore,
) -> None:
    import hashlib

    sha = hashlib.sha256(CSV).hexdigest()
    directory = store.raw_root / "simfin" / f"simfin-{sha[:16]}"
    directory.mkdir(parents=True)
    (directory / "prices.csv").symlink_to("/nonexistent/target")
    with pytest.raises(SnapshotIntegrityError, match="symlink"):
        _ingest(store)
    assert store.registry.list_snapshots() == []


def test_symlinked_manifest_is_a_storage_error(store: SnapshotStore, tmp_path: Path) -> None:
    snap = _ingest(store)
    manifest = store.snapshot_dir(snap.snapshot_id) / MANIFEST_NAME
    copy = tmp_path / "manifest-copy.json"
    shutil.copyfile(manifest, copy)
    manifest.chmod(0o644)
    manifest.unlink()
    manifest.symlink_to(copy)
    with pytest.raises(SnapshotIntegrityError, match="symlink"):
        store.verify_snapshot(snap.snapshot_id)


def test_symlinked_snapshot_directory_is_a_storage_error(
    store: SnapshotStore, tmp_path: Path
) -> None:
    snap = _ingest(store)
    directory = store.snapshot_dir(snap.snapshot_id)
    moved = tmp_path / "moved"
    shutil.move(directory, moved)
    directory.symlink_to(moved, target_is_directory=True)
    with pytest.raises(SnapshotIntegrityError, match="symlink"):
        store.verify_snapshot(snap.snapshot_id)


def test_write_once_refuses_a_symlink_destination(tmp_path: Path) -> None:
    target = tmp_path / "real.bin"
    target.write_bytes(b"data")
    link = tmp_path / "link.bin"
    link.symlink_to(target)
    with pytest.raises(SnapshotIntegrityError, match="symlink"):
        write_once(link, b"data")
    dangling = tmp_path / "dangling.bin"
    dangling.symlink_to(tmp_path / "nowhere")
    with pytest.raises(SnapshotIntegrityError, match="symlink"):
        write_once(dangling, b"x")
    assert os.readlink(dangling) == str(tmp_path / "nowhere")


# -- publish_release ------------------------------------------------------------------------------


@pytest.fixture
def snapshot_id(store: SnapshotStore) -> str:
    return _ingest(store, b"a,b\n1,2\n", original_filename="x.csv").snapshot_id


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


@pytest.fixture
def kwargs(tmp_path: Path, snapshot_id: str, parquet: Path, coverage: Path) -> dict[str, Any]:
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


def test_publish_verifies_every_input_snapshot_and_publishes_nothing_on_tampering(
    store: SnapshotStore, registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    path = store.snapshot_path(kwargs["input_snapshot_ids"][0])
    path.chmod(0o644)
    path.write_bytes(b"tampered")
    with pytest.raises(ChecksumMismatchError):
        publish_release(registry, **kwargs)
    assert registry.list_releases() == []
    assert not (tmp_path / "normalized").exists()


def test_publish_blocks_when_an_input_snapshot_directory_is_gone(
    store: SnapshotStore, registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    shutil.rmtree(store.snapshot_dir(kwargs["input_snapshot_ids"][0]))
    with pytest.raises(SnapshotIntegrityError):
        publish_release(registry, **kwargs)
    assert registry.list_releases() == []
    assert not (tmp_path / "normalized").exists()


def test_publish_verifies_every_input_not_just_the_first(
    store: SnapshotStore, registry: Registry, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    second = _ingest(store, b"a,b\n9,9\n", original_filename="y.csv").snapshot_id
    path = store.snapshot_path(second)
    path.chmod(0o644)
    path.write_bytes(b"tampered")
    with pytest.raises(ChecksumMismatchError, match=second):
        publish_release(
            registry, **{**kwargs, "input_snapshot_ids": [kwargs["input_snapshot_ids"][0], second]}
        )
    assert registry.list_releases() == []


def test_publish_with_intact_inputs_still_works(registry: Registry, kwargs: dict[str, Any]) -> None:
    assert publish_release(registry, **kwargs).release_id == "prices@v1"


def test_case_insensitive_duplicate_parquet_names_are_blocked(
    registry: Registry, tmp_path: Path, parquet: Path, kwargs: dict[str, Any]
) -> None:
    other_dir = tmp_path / "work2"
    other_dir.mkdir()
    upper = other_dir / "PART-0.parquet"
    shutil.copyfile(parquet, upper)
    with pytest.raises(ReleaseBlockedError, match="case-insensitively"):
        publish_release(registry, **{**kwargs, "parquet_files": [parquet, upper]})
    assert registry.list_releases() == []
    assert not (tmp_path / "normalized").exists()


def test_exact_duplicate_names_keep_their_own_message(
    registry: Registry, tmp_path: Path, parquet: Path, kwargs: dict[str, Any]
) -> None:
    other_dir = tmp_path / "work3"
    other_dir.mkdir()
    twin = other_dir / parquet.name
    shutil.copyfile(parquet, twin)
    with pytest.raises(ReleaseBlockedError, match="not unique"):
        publish_release(registry, **{**kwargs, "parquet_files": [parquet, twin]})


def test_row_count_and_hash_come_from_the_copied_file_not_the_source(
    registry: Registry,
    tmp_path: Path,
    parquet: Path,
    kwargs: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the source changes between inspection and copy, the record describes the copy."""
    import aiquant.storage.release as release_module

    real_copy = shutil.copyfile
    swapped = tmp_path / "swapped.parquet"
    pl.DataFrame({"security_id": ["A"], "close": [9.0]}).write_parquet(swapped)

    def copy_other_bytes(src: Path, dst: Path) -> Any:
        return real_copy(swapped, dst)

    monkeypatch.setattr(release_module.shutil, "copyfile", copy_other_bytes)
    record = publish_release(registry, **kwargs)
    (entry,) = record.files
    assert entry.row_count == 1  # the copy has 1 row; the inspected source had 3
    published = tmp_path / "normalized" / "prices" / "v1" / "part-0.parquet"
    assert entry.byte_size == published.stat().st_size
    assert pl.read_parquet(published).height == 1


def test_unreadable_copy_blocks_and_cleans_up(
    registry: Registry, tmp_path: Path, kwargs: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import aiquant.storage.release as release_module

    def copy_garbage(src: Path, dst: Path) -> Any:
        Path(dst).write_bytes(b"not parquet")

    monkeypatch.setattr(release_module.shutil, "copyfile", copy_garbage)
    with pytest.raises(ReleaseBlockedError, match="copied Parquet file"):
        publish_release(registry, **kwargs)
    table_dir = tmp_path / "normalized" / "prices"
    assert not table_dir.exists() or list(table_dir.iterdir()) == []
    assert registry.list_releases() == []


def test_coverage_report_path_is_stored_absolute_and_resolved_with_its_hash(
    registry: Registry,
    tmp_path: Path,
    coverage: Path,
    kwargs: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib

    link = tmp_path / "cov-link.txt"
    link.symlink_to(coverage)
    monkeypatch.chdir(tmp_path)
    record = publish_release(registry, **{**kwargs, "coverage_report_path": Path("cov-link.txt")})
    assert Path(record.coverage_report_path).is_absolute()
    assert record.coverage_report_path == str(coverage.resolve())
    assert record.coverage_report_sha256 == hashlib.sha256(coverage.read_bytes()).hexdigest()
    stored = registry.get_release("prices@v1")
    assert stored is not None
    assert stored.coverage_report_path == str(coverage.resolve())
    release_json = json.loads(
        (tmp_path / "normalized" / "prices" / "v1" / "release.json").read_text()
    )
    assert release_json["coverage_report_path"] == str(coverage.resolve())


# -- CheckResult ----------------------------------------------------------------------------------


@pytest.mark.parametrize("passed", [1, 0, "yes", "", None, 1.0, [True], object()])
def test_check_result_passed_must_be_a_real_bool(passed: Any) -> None:
    with pytest.raises(ValueError, match="passed must be a bool"):
        CheckResult(passed=passed, summary="ok", details={"n": 1})


@pytest.mark.parametrize("summary", ["", " ", "\t\n", None, 5])
def test_check_result_summary_must_be_non_empty_text(summary: Any) -> None:
    with pytest.raises(ValueError, match="summary"):
        CheckResult(passed=True, summary=summary, details={"n": 1})


@pytest.mark.parametrize("details", [{}, None, [], "x", 5])
def test_check_result_details_must_be_a_non_empty_mapping(details: Any) -> None:
    with pytest.raises(ValueError, match="details"):
        CheckResult(passed=True, summary="ok", details=details)


def test_check_result_details_has_no_default() -> None:
    with pytest.raises(TypeError):
        CheckResult(passed=True, summary="ok")  # type: ignore[call-arg]


def test_check_result_accepts_real_bools() -> None:
    assert CheckResult(passed=False, summary="3 dups", details={"dups": 3}).as_record() == {
        "passed": False,
        "summary": "3 dups",
        "details": {"dups": 3},
    }


# -- DerivedCache corruption ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "content",
    [b"{not json", b"", b"\xff\xfe\x00", b"[1, 2]", b"null", b'"s"', b"{}", b'{"key": "k"}',
     b'{"sha256": "x"}', b'{"key": 1, "sha256": "x"}', b'{"key": "k", "sha256": 5}'],
)  # fmt: skip
def test_corrupt_cache_entry_is_a_storage_error(tmp_path: Path, content: bytes) -> None:
    cache = DerivedCache(tmp_path / "cache")
    cache.put("n", "k", b"payload")
    (tmp_path / "cache" / "n" / "entry.json").write_bytes(content)
    with pytest.raises(CacheCorruptError) as info:
        cache.get("n", "k")
    assert isinstance(info.value, StorageError)
    cache.invalidate("n")  # a corrupt entry can still be cleared
    assert cache.get("n", "k") is None


# -- RunManifest / ResolvedTable validation -------------------------------------------------------


@pytest.mark.parametrize("name", ["", "Bad", "has space", "1abc", "a-b", "a" * 65, "a\n", "../x"])
@pytest.mark.parametrize(
    ("kind", "resolved_id"), [("snapshot", "simfin-0123456789abcdef"), ("release", "prices@v1")]
)
def test_resolved_table_rejects_invalid_logical_names(
    name: str, kind: str, resolved_id: str
) -> None:
    with pytest.raises(ValueError, match="logical table name"):
        ResolvedTable(name, kind, resolved_id)  # type: ignore[arg-type]


@pytest.mark.parametrize("resolved_id", ["", " ", "\t\n"])
def test_resolved_table_rejects_blank_resolved_ids(resolved_id: str) -> None:
    with pytest.raises(ValueError, match="resolved_id"):
        ResolvedTable("prices", "release", resolved_id)


def test_resolved_table_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError, match="kind"):
        ResolvedTable("prices", "latest", "prices@v1")  # type: ignore[arg-type]


def test_from_json_validates_names_ids_and_types() -> None:
    good = '{"tables":[{"kind":"release","logical_name":"prices","resolved_id":"prices@v1"}]}'
    assert RunManifest.from_json(good).tables[0].resolved_id == "prices@v1"
    bad_name = good.replace('"prices","resolved', '"Prices","resolved')
    with pytest.raises(ValueError, match="logical table name"):
        RunManifest.from_json(bad_name)
    with pytest.raises(ValueError, match="resolved_id"):
        RunManifest.from_json(good.replace('"prices@v1"', '""'))
    with pytest.raises(ValueError, match="strings"):
        RunManifest.from_json(good.replace('"prices@v1"', "5"))
    with pytest.raises(ValueError, match="strings"):
        RunManifest.from_json(good.replace('"logical_name":"prices"', '"logical_name":7'))
