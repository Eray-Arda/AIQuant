"""WP1 negative, boundary and branch tests for ``aiquant.storage.snapshot``."""

import hashlib
import json
import shutil
import stat
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.errors import (
    ChecksumMismatchError,
    ImmutableSnapshotError,
    SnapshotIntegrityError,
    SnapshotNotFoundError,
    StorageError,
)
from aiquant.storage.snapshot import (
    DEFAULT_RAW_ROOT,
    MANIFEST_NAME,
    SnapshotStore,
    sha256_file,
    write_once,
)

from .conftest import ingest_kwargs

CSV = b"a,b\n1,2\n3,4\n"


def _ingest(store: SnapshotStore, data: bytes | Path = CSV, **overrides: Any) -> SourceSnapshot:
    kwargs: dict[str, Any] = {**ingest_kwargs(), **overrides}
    if isinstance(data, bytes):
        kwargs.setdefault("original_filename", "prices.csv")
    return store.ingest_file(kwargs.pop("source", "simfin"), data, **kwargs)


def _basis(registry: Registry, snap: SourceSnapshot) -> object:
    return registry.events("source_snapshot", snap.snapshot_id)[0].payload["row_count_basis"]


def _raw_zone_is_untouched(store: SnapshotStore) -> bool:
    return not store.raw_root.exists() or not any(store.raw_root.rglob("*"))


# -- error hierarchy -------------------------------------------------------------------------


def test_error_hierarchy() -> None:
    assert issubclass(ChecksumMismatchError, SnapshotIntegrityError)
    for cls in (
        ImmutableSnapshotError,
        SnapshotNotFoundError,
        SnapshotIntegrityError,
        ChecksumMismatchError,
    ):
        assert issubclass(cls, StorageError)
    assert issubclass(StorageError, Exception)
    assert not issubclass(SnapshotNotFoundError, SnapshotIntegrityError)


def test_default_roots_and_accessors(registry: Registry, tmp_path: Path) -> None:
    assert Path("data/raw") == DEFAULT_RAW_ROOT
    store = SnapshotStore(registry)
    assert store.raw_root == Path("data/raw")
    assert store.registry is registry
    assert SnapshotStore(registry, str(tmp_path)).raw_root == tmp_path


# -- snapshot_id / path helpers --------------------------------------------------------------

_BAD_IDS = [
    "",
    "simfin",
    "simfin-",
    "-0123456789abcdef",
    "simfin-0123456789abcde",  # 15 hex
    "simfin-0123456789abcdef0",  # 17 hex
    "simfin-0123456789ABCDEF",  # uppercase
    "simfin-0123456789abcdeg",
    "Simfin-0123456789abcdef",
    "sim-fin-0123456789abcdef",
    "../x-0123456789abcdef",
    "a/b-0123456789abcdef",
    "simfin-0123456789abcdef\n",
    " simfin-0123456789abcdef",
    "simfin-0123456789abcdef/../../etc",
]


@pytest.mark.parametrize("bad", _BAD_IDS)
def test_malformed_snapshot_ids_are_rejected_everywhere(store: SnapshotStore, bad: str) -> None:
    for call in (
        store.snapshot_dir,
        store.snapshot_path,
        store.get_snapshot,
        store.verify_snapshot,
    ):
        with pytest.raises(ValueError, match="invalid snapshot_id"):
            call(bad)


def test_snapshot_dir_layout_is_raw_source_snapshot(store: SnapshotStore) -> None:
    assert store.snapshot_dir("simfin-0123456789abcdef") == (
        store.raw_root / "simfin" / "simfin-0123456789abcdef"
    )
    assert store.snapshot_dir("my_src9-0123456789abcdef").parent.name == "my_src9"


def test_unknown_but_well_formed_snapshot_id(store: SnapshotStore) -> None:
    with pytest.raises(SnapshotNotFoundError, match="simfin-0123456789abcdef"):
        store.get_snapshot("simfin-0123456789abcdef")
    with pytest.raises(SnapshotNotFoundError):
        store.verify_snapshot("simfin-0123456789abcdef")
    with pytest.raises(SnapshotIntegrityError, match="exactly one data file"):
        store.snapshot_path("simfin-0123456789abcdef")  # no directory at all


# -- ingest validation: nothing is written on any rejection ----------------------------------


@pytest.mark.parametrize("source", ["Simfin", "sim-fin", "../x", "", " ", "a b", "a/b", "é", "a.b"])
def test_invalid_source_is_rejected_before_any_write(store: SnapshotStore, source: str) -> None:
    with pytest.raises(ValueError, match="invalid source"):
        _ingest(store, source=source, original_filename="x.csv")
    assert _raw_zone_is_untouched(store)


def test_source_with_trailing_newline_is_rejected(store: SnapshotStore) -> None:
    with pytest.raises(ValueError, match="invalid source"):
        _ingest(store, source="simfin\n", original_filename="x.csv")
    assert _raw_zone_is_untouched(store)


@pytest.mark.parametrize("field", ["url", "schema_version", "license_note", "adapter_commit"])
@pytest.mark.parametrize("blank", ["", " ", "\t\n", None, 5])
def test_required_text_fields_must_be_non_empty_strings(
    store: SnapshotStore, field: str, blank: object
) -> None:
    with pytest.raises(ValueError, match=f"{field} must be a non-empty string"):
        _ingest(store, **{field: blank})
    assert _raw_zone_is_untouched(store)
    assert store.registry.list_snapshots() == []


@pytest.mark.parametrize("blank", ["", " ", None])
def test_coverage_note_must_be_non_empty(store: SnapshotStore, blank: object) -> None:
    with pytest.raises(ValueError, match="coverage_note must be a non-empty string"):
        _ingest(store, coverage_note=blank)
    assert _raw_zone_is_untouched(store)


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2026, 10, 4, 9, 30),
        datetime(2026, 10, 4, 9, 30, tzinfo=timezone(timedelta(hours=3))),
        datetime(2026, 10, 4, 9, 30, tzinfo=timezone(timedelta(hours=-5))),
        datetime(2026, 10, 4, 9, 30, tzinfo=timezone(timedelta(seconds=1))),
    ],
    ids=["naive", "plus3", "minus5", "plus1s"],
)
def test_fetched_at_must_be_aware_utc(store: SnapshotStore, moment: datetime) -> None:
    with pytest.raises(ValueError, match=r"naive|UTC"):
        _ingest(store, fetched_at_utc=moment)
    assert _raw_zone_is_untouched(store)


@pytest.mark.parametrize("not_a_datetime", ["2026-10-04T09:30:00Z", 1_790_000_000, None])
def test_fetched_at_must_be_a_datetime(store: SnapshotStore, not_a_datetime: object) -> None:
    with pytest.raises(TypeError, match="must be a datetime"):
        _ingest(store, fetched_at_utc=not_a_datetime)
    assert _raw_zone_is_untouched(store)


def test_fetched_at_is_stored_as_canonical_z_string(store: SnapshotStore) -> None:
    moment = datetime(2026, 10, 4, 9, 30, 15, 250000, tzinfo=UTC)
    assert _ingest(store, fetched_at_utc=moment).fetched_at == "2026-10-04T09:30:15.250000Z"


@pytest.mark.parametrize(
    "name",
    [
        "",
        " ",
        ".",
        "..",
        "manifest.json",
        "../evil.csv",
        "a/b.csv",
        "/abs.csv",
        "a\\b.csv",
        "nul\x00byte.csv",
        "new\nline.csv",
        "tab\t.csv",
        "bell\x07.csv",
        pytest.param("x" * 256, id="256-ascii-bytes"),
        pytest.param("é" * 128, id="256-utf8-bytes"),  # 128 characters but 256 bytes in UTF-8
    ],
)
def test_invalid_original_filename_is_rejected_before_any_write(
    store: SnapshotStore, name: str
) -> None:
    with pytest.raises(ValueError, match="original_filename"):
        _ingest(store, original_filename=name)
    assert _raw_zone_is_untouched(store)


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("x" * 251 + ".csv", id="255-ascii-bytes"),
        pytest.param("é" * 127 + "a", id="255-utf8-bytes"),
        pytest.param("a b.csv", id="space"),
        pytest.param("UPPER.CSV", id="upper"),
        pytest.param("a.b.c", id="dots"),
    ],
)
def test_boundary_valid_original_filenames_are_accepted(store: SnapshotStore, name: str) -> None:
    snap = _ingest(store, original_filename=name)
    assert store.snapshot_path(snap.snapshot_id).name == name
    assert store.verify_snapshot(snap.snapshot_id) == snap


def test_non_str_filename_is_rejected(store: SnapshotStore) -> None:
    with pytest.raises(ValueError, match="original_filename must be a non-empty string"):
        _ingest(store, original_filename=5)
    assert _raw_zone_is_untouched(store)


@pytest.mark.parametrize("bad", [-1, -100, True, False])
def test_row_count_must_be_none_or_non_negative_int(store: SnapshotStore, bad: Any) -> None:
    with pytest.raises(ValueError, match="row_count must be None or an int >= 0"):
        _ingest(store, row_count=bad)
    assert _raw_zone_is_untouched(store)


def test_row_count_zero_is_a_legitimate_supplied_value(store: SnapshotStore) -> None:
    snap = _ingest(store, b"zz", original_filename="s.zip", row_count=0)
    assert snap.row_count == 0
    assert _basis(store.registry, snap) == "caller_supplied"


def test_bytes_need_a_filename(store: SnapshotStore) -> None:
    with pytest.raises(ValueError, match="original_filename is required when ingesting bytes"):
        _ingest(store, CSV, original_filename=None)
    assert _raw_zone_is_untouched(store)


def test_missing_path_and_directory_are_file_not_found(
    store: SnapshotStore, tmp_path: Path
) -> None:
    with pytest.raises(FileNotFoundError, match="not a file"):
        _ingest(store, tmp_path / "does_not_exist.csv")
    directory = tmp_path / "a_directory.csv"
    directory.mkdir()
    with pytest.raises(FileNotFoundError, match="not a file"):
        _ingest(store, directory)
    assert _raw_zone_is_untouched(store)


def test_validation_precedes_file_checks(store: SnapshotStore, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="invalid source"):
        _ingest(store, tmp_path / "does_not_exist.csv", source="BAD")


# -- ingest content paths --------------------------------------------------------------------


def test_path_and_bytes_ingest_agree_and_leave_the_source_file_alone(
    store: SnapshotStore, tmp_path: Path
) -> None:
    src = tmp_path / "drop" / "export.csv"
    src.parent.mkdir()
    src.write_bytes(CSV)
    src.chmod(0o640)
    before = (src.read_bytes(), stat.S_IMODE(src.stat().st_mode), src.stat().st_mtime_ns)
    from_path = _ingest(store, src)
    from_bytes = _ingest(store, CSV, original_filename="other_name.csv")
    assert from_path == from_bytes  # same bytes, same snapshot; stored record wins
    assert store.snapshot_path(from_path.snapshot_id).name == "export.csv"
    assert (src.read_bytes(), stat.S_IMODE(src.stat().st_mode), src.stat().st_mtime_ns) == before
    assert len(store.registry.list_snapshots()) == 1


def test_identical_bytes_under_another_filename_do_not_create_a_second_file(
    store: SnapshotStore,
) -> None:
    first = _ingest(store, original_filename="a.csv")
    _ingest(store, original_filename="b.csv")
    assert sorted(p.name for p in store.snapshot_dir(first.snapshot_id).iterdir()) == [
        "a.csv",
        MANIFEST_NAME,
    ]


def test_empty_file_is_a_valid_snapshot_with_unknown_row_count(store: SnapshotStore) -> None:
    snap = _ingest(store, b"", original_filename="empty.bin")
    assert snap.byte_size == 0
    assert snap.sha256 == hashlib.sha256(b"").hexdigest()
    assert snap.row_count is None
    assert store.verify_snapshot(snap.snapshot_id) == snap


def test_multi_chunk_file_hashes_correctly_from_path_and_bytes(
    store: SnapshotStore, tmp_path: Path
) -> None:
    payload = (b"0123456789abcdef" * 65536) + b"tail"  # 1 MiB + 4 bytes: crosses a chunk boundary
    assert len(payload) == 1024 * 1024 + 4
    src = tmp_path / "big.bin"
    src.write_bytes(payload)
    from_path = _ingest(store, src)
    assert from_path.byte_size == len(payload)
    assert from_path.sha256 == hashlib.sha256(payload).hexdigest()
    assert sha256_file(src) == (from_path.sha256, len(payload))
    assert _ingest(store, payload, original_filename="big.bin") == from_path
    assert store.verify_snapshot(from_path.snapshot_id) == from_path


def test_exact_chunk_multiple_file(store: SnapshotStore, tmp_path: Path) -> None:
    payload = b"x" * (1024 * 1024)
    src = tmp_path / "exact.bin"
    src.write_bytes(payload)
    snap = _ingest(store, src)
    assert snap.byte_size == len(payload)
    assert snap.sha256 == hashlib.sha256(payload).hexdigest()


def test_sha256_file_streams_empty_and_small_files(tmp_path: Path) -> None:
    empty = tmp_path / "e"
    empty.write_bytes(b"")
    assert sha256_file(empty) == (hashlib.sha256(b"").hexdigest(), 0)
    one = tmp_path / "o"
    one.write_bytes(b"abc")
    assert sha256_file(one) == (hashlib.sha256(b"abc").hexdigest(), 3)
    with pytest.raises(FileNotFoundError):
        sha256_file(tmp_path / "missing")


def test_ingest_leaves_no_temporary_files_and_sets_read_only_modes(store: SnapshotStore) -> None:
    snap = _ingest(store)
    assert [p.name for p in (store.raw_root / "simfin").iterdir()] == [snap.snapshot_id]
    for p in store.snapshot_dir(snap.snapshot_id).iterdir():
        assert stat.S_IMODE(p.stat().st_mode) == 0o444
        assert p.stat().st_nlink == 1  # the temp hard link is gone


def test_rejected_ingest_leaves_no_temporary_files(
    store: SnapshotStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _ingest(store)
    monkeypatch.setattr(
        "aiquant.storage.snapshot._stream_to",
        lambda fd, source: (_ for _ in ()).throw(OSError("disk on fire")),
    )
    with pytest.raises(OSError, match="disk on fire"):
        _ingest(store, b"other")
    monkeypatch.undo()
    assert [p.name for p in (store.raw_root / "simfin").iterdir()] == [first.snapshot_id]


def test_event_payload_documents_the_ingest(store: SnapshotStore) -> None:
    snap = _ingest(store, original_filename="p.csv")
    (event,) = store.registry.events("source_snapshot", snap.snapshot_id)
    assert (event.from_state, event.to_state) == (None, "ingested")
    assert event.code_commit == snap.adapter_commit
    assert event.payload == {
        "event": "ingested",
        "original_filename": "p.csv",
        "relative_path": f"simfin/{snap.snapshot_id}/p.csv",
        "row_count_basis": "unavailable:csv_not_auto_counted",
        "recovered_from_existing_manifest": False,
    }
    assert event.created_at_utc == "2026-10-04T10:00:00.000000Z"  # injected clock, not wall time


# -- row counting ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "data", "expected", "basis"),
    [
        ("a.csv", b"h1,h2\n1,2\n3,4\n", None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"h1,h2\r\n1,2\r\n3,4\r\n", None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"h1,h2\n1,2\n3,4", None, "unavailable:csv_not_auto_counted"),  # no final EOL
        ("a.CSV", b"h1,h2\n1,2\n", None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"\xef\xbb\xbfh1,h2\n1,2\n", None, "unavailable:csv_not_auto_counted"),  # BOM
        ("a.csv", b"h1,h2\n\n\n1,2\n\n", None, "unavailable:csv_not_auto_counted"),  # blanks
        ("a.csv", b"h\n" + b"x\n" * 1000, None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b'h\n"multi\nline"\n"a,b"\n', None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"only_header\n", None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"only_header", None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"", None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"\n\n\n", None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"\xef\xbb\xbf", None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"\xff\xfe\x00\x01", None, "unavailable:csv_not_auto_counted"),
        ("a.csv", b"h\n" + b"x" * 200_000 + b"\n", None, "unavailable:csv_not_auto_counted"),
        ("a.zip", b"PK\x03\x04", None, "unavailable:unsupported_format:.zip"),
        ("a.txt", b"h\n1\n", None, "unavailable:unsupported_format:.txt"),
        ("noext", b"h\n1\n", None, "unavailable:unsupported_format:no_extension"),
        ("a.csv.gz", b"\x1f\x8b", None, "unavailable:unsupported_format:.gz"),
        ("a.parquet", b"not parquet", None, "unavailable:parquet_unreadable:ArrowInvalid"),
        ("a.parquet", b"", None, "unavailable:parquet_unreadable:ArrowInvalid"),
        ("a.PARQUET", b"PAR1", None, "unavailable:parquet_unreadable:ArrowInvalid"),
    ],
)
def test_automatic_row_count_rules(
    store: SnapshotStore, name: str, data: bytes, expected: int | None, basis: str
) -> None:
    snap = _ingest(store, data, original_filename=name)
    assert snap.row_count == expected
    assert _basis(store.registry, snap) == basis
    assert store.verify_snapshot(snap.snapshot_id) == snap


@pytest.mark.parametrize("rows", [0, 1, 7, 5000])
def test_parquet_row_count_comes_from_the_footer(
    store: SnapshotStore, tmp_path: Path, rows: int
) -> None:
    path = tmp_path / f"t{rows}.parquet"
    pl.DataFrame({"x": list(range(rows))}, schema={"x": pl.Int64}).write_parquet(path)
    snap = _ingest(store, path)
    assert snap.row_count == rows
    assert _basis(store.registry, snap) == "computed:parquet_metadata"


def test_caller_supplied_row_count_wins_over_automatic_counting(store: SnapshotStore) -> None:
    snap = _ingest(store, b"h\n1\n2\n3\n", original_filename="x.csv", row_count=99)
    assert snap.row_count == 99
    assert _basis(store.registry, snap) == "caller_supplied"


def test_unknown_row_count_is_null_in_manifest_and_registry_not_zero(
    store: SnapshotStore,
) -> None:
    snap = _ingest(store, b"PK", original_filename="x.zip")
    manifest = json.loads((store.snapshot_dir(snap.snapshot_id) / MANIFEST_NAME).read_text())
    assert manifest["row_count"] is None
    assert store.registry.get_snapshot(snap.snapshot_id).row_count is None  # type: ignore[union-attr]


# -- verify branches --------------------------------------------------------------------------


def _unlock(path: Path) -> None:
    path.chmod(0o644)


def test_verify_detects_a_missing_snapshot_directory(store: SnapshotStore) -> None:
    snap = _ingest(store)
    shutil.rmtree(store.snapshot_dir(snap.snapshot_id))
    with pytest.raises(SnapshotIntegrityError, match="exactly one data file"):
        store.verify_snapshot(snap.snapshot_id)


def test_verify_detects_a_missing_data_file(store: SnapshotStore) -> None:
    snap = _ingest(store)
    store.snapshot_path(snap.snapshot_id).unlink()
    with pytest.raises(SnapshotIntegrityError, match="exactly one data file"):
        store.verify_snapshot(snap.snapshot_id)


def test_verify_detects_a_missing_manifest(store: SnapshotStore) -> None:
    snap = _ingest(store)
    (store.snapshot_dir(snap.snapshot_id) / MANIFEST_NAME).unlink()
    with pytest.raises(SnapshotIntegrityError, match="missing"):
        store.verify_snapshot(snap.snapshot_id)


def test_verify_detects_an_extra_data_file(store: SnapshotStore) -> None:
    snap = _ingest(store)
    (store.snapshot_dir(snap.snapshot_id) / "extra.csv").write_bytes(b"x")
    with pytest.raises(SnapshotIntegrityError, match="exactly one data file"):
        store.verify_snapshot(snap.snapshot_id)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "unreadable or invalid manifest"),
        (b"{not json", "unreadable or invalid manifest"),
        (b"[1, 2, 3]", "manifest is not a JSON object"),
        (b'"a string"', "manifest is not a JSON object"),
        (b"null", "manifest is not a JSON object"),
        (b"{}", "manifest keys differ"),
        (b"\xff\xfe\xfa", "unreadable or invalid manifest"),
    ],
)
def test_verify_detects_a_corrupt_manifest(
    store: SnapshotStore, content: bytes, message: str
) -> None:
    snap = _ingest(store)
    manifest = store.snapshot_dir(snap.snapshot_id) / MANIFEST_NAME
    _unlock(manifest)
    manifest.write_bytes(content)
    with pytest.raises(SnapshotIntegrityError, match=message):
        store.verify_snapshot(snap.snapshot_id)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("url", "https://evil.invalid/"),
        ("fetched_at", "2000-01-01T00:00:00.000000Z"),
        ("byte_size", 1),
        ("row_count", 999),
        ("row_count", None),
        ("row_count_basis", "computed:parquet_metadata"),
        ("schema_version", "other"),
        ("license_note", "redistributable"),
        ("coverage", "complete"),
        ("adapter_commit", "f" * 40),
    ],
)
def test_verify_detects_a_manifest_edit_of_any_field(
    store: SnapshotStore, field: str, value: object
) -> None:
    snap = _ingest(store, row_count=2)  # a known count, so that row_count may be edited to None
    manifest = store.snapshot_dir(snap.snapshot_id) / MANIFEST_NAME
    data = json.loads(manifest.read_text())
    assert data[field] != value
    data[field] = value
    if field == "row_count" and value is None:
        data["row_count_basis"] = "unavailable:csv_not_auto_counted"  # keep the manifest valid
    _unlock(manifest)
    manifest.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    with pytest.raises(SnapshotIntegrityError, match="disagrees with the registry"):
        store.verify_snapshot(snap.snapshot_id)


def test_verify_detects_a_manifest_from_a_different_snapshot(store: SnapshotStore) -> None:
    one = _ingest(store)
    two = _ingest(store, CSV + b"5,6\n")
    manifest = store.snapshot_dir(one.snapshot_id) / MANIFEST_NAME
    _unlock(manifest)
    manifest.write_bytes((store.snapshot_dir(two.snapshot_id) / MANIFEST_NAME).read_bytes())
    with pytest.raises(SnapshotIntegrityError):
        store.verify_snapshot(one.snapshot_id)
    assert store.verify_snapshot(two.snapshot_id) == two


# -- idempotent re-ingest verifies what is on disk ------------------------------------------


def test_reingest_with_a_changed_manifest_fails_loudly(store: SnapshotStore) -> None:
    snap = _ingest(store)
    manifest = store.snapshot_dir(snap.snapshot_id) / MANIFEST_NAME
    _unlock(manifest)
    manifest.write_text(manifest.read_text().replace('"test-v1"', '"edited"'))
    with pytest.raises(SnapshotIntegrityError, match="disagrees"):
        _ingest(store)
    assert len(store.registry.events()) == 1


def test_reingest_after_data_file_removal_fails_and_does_not_recreate_it(
    store: SnapshotStore,
) -> None:
    snap = _ingest(store)
    store.snapshot_path(snap.snapshot_id).unlink()
    with pytest.raises(SnapshotIntegrityError):
        _ingest(store)
    assert not (store.snapshot_dir(snap.snapshot_id) / "prices.csv").exists()


# -- write_once ------------------------------------------------------------------------------


def test_write_once_creates_parents_sets_read_only_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "deep" / "er" / "file.bin"
    write_once(target, b"data")
    assert target.read_bytes() == b"data"
    assert stat.S_IMODE(target.stat().st_mode) == 0o444
    assert [p.name for p in target.parent.iterdir()] == ["file.bin"]


def test_write_once_empty_content_and_empty_collision(tmp_path: Path) -> None:
    target = tmp_path / "e.bin"
    write_once(target, b"")
    write_once(target, b"")
    with pytest.raises(ImmutableSnapshotError):
        write_once(target, b"x")
    assert target.read_bytes() == b""


def test_write_once_failed_collision_leaves_no_temp_file(tmp_path: Path) -> None:
    target = tmp_path / "f.bin"
    write_once(target, b"one")
    with pytest.raises(ImmutableSnapshotError):
        write_once(target, b"two")
    assert [p.name for p in tmp_path.iterdir()] == ["f.bin"]


def test_write_once_error_message_has_both_hashes_but_no_content(tmp_path: Path) -> None:
    target = tmp_path / "f.bin"
    write_once(target, b"TOP-SECRET-ONE")
    with pytest.raises(ImmutableSnapshotError) as info:
        write_once(target, b"TOP-SECRET-TWO")
    message = str(info.value)
    assert hashlib.sha256(b"TOP-SECRET-ONE").hexdigest() in message
    assert hashlib.sha256(b"TOP-SECRET-TWO").hexdigest() in message
    assert "TOP-SECRET" not in message


def test_write_once_restores_read_only_on_identical_rewrite(tmp_path: Path) -> None:
    target = tmp_path / "f.bin"
    write_once(target, b"one")
    target.chmod(0o666)
    write_once(target, b"one")
    assert stat.S_IMODE(target.stat().st_mode) == 0o444


# -- manifest/record round trips on disk ----------------------------------------------------


def test_manifest_on_disk_round_trips_to_the_registry_record(store: SnapshotStore) -> None:
    snap = _ingest(store)
    text = (store.snapshot_dir(snap.snapshot_id) / MANIFEST_NAME).read_text(encoding="utf-8")
    assert text == snap.to_manifest_json()
    assert SourceSnapshot.from_manifest_dict(json.loads(text)) == snap
    assert store.registry.get_snapshot(snap.snapshot_id) == snap
    assert snap.fetched_at.endswith("Z")


@pytest.mark.parametrize("glob_name", ["zone[1]", "zone*", "zone?x"])
def test_glob_characters_in_source_or_raw_root_paths_are_read_literally(
    registry: Registry, tmp_path: Path, glob_name: str
) -> None:
    """Only the DuckDB view layer refuses glob characters; raw ingest treats paths literally."""
    decoy = tmp_path / "zone1" / "decoy.csv"
    decoy.parent.mkdir()
    decoy.write_bytes(b"decoy,bytes\n9,9\n")
    source = tmp_path / glob_name / "in[1].csv"
    source.parent.mkdir()
    source.write_bytes(CSV)
    store = SnapshotStore(registry, tmp_path / f"raw{glob_name}")
    snap = _ingest(store, source)
    assert snap.sha256 == hashlib.sha256(CSV).hexdigest()
    assert store.snapshot_path(snap.snapshot_id).name == "in[1].csv"
    assert store.verify_snapshot(snap.snapshot_id) == snap
