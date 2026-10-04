"""WP1 property-based tests (hypothesis, ``derandomize=True``).

Properties covered (plan WP1 + task brief):

* ingest of arbitrary bytes is idempotent;
* ``snapshot_id`` is a pure function of ``(source, bytes)``;
* ``cache_key`` changes when any single input changes, is stable across calls and across
  processes (subprocess with different ``PYTHONHASHSEED`` / locale);
* manifest JSON round-trips (file and registry);
* tamper detection for any single-byte change;
* UTC formatting, canonical JSON, run-manifest JSON, derived cache and the trial state machine.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from aiquant.registry.sqlite_events import (
    TRIAL_TRANSITIONS,
    InvalidTransitionError,
    Registry,
    SourceSnapshot,
    canonical_json,
)
from aiquant.storage.catalog import DerivedCache, ResolvedTable, RunManifest, cache_key
from aiquant.storage.errors import ChecksumMismatchError, ImmutableSnapshotError, StaleCacheError
from aiquant.storage.release import CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore, write_once
from aiquant.utc import parse_utc_iso_z, to_utc_iso_z

CLOCK = datetime(2026, 10, 4, 10, 0, 0, tzinfo=UTC)
FETCHED_AT = datetime(2026, 10, 4, 9, 30, 0, tzinfo=UTC)
COMMIT = "0123456789abcdef0123456789abcdef01234567"

PROPERTY = settings(derandomize=True, deadline=None, max_examples=60)
PROPERTY_SLOW = settings(derandomize=True, deadline=None, max_examples=25)


# -- strategies ---------------------------------------------------------------------------------

non_blank_text = st.text(min_size=1, max_size=40).filter(lambda s: bool(s.strip()))
sources = st.from_regex(r"[a-z0-9_]{1,12}", fullmatch=True)
filenames = st.sampled_from(["f.csv", "f.bin", "f.parquet", "f.zip", "f.CSV", "noext", "a b.txt"])
payloads = st.binary(max_size=3000)
adapter_commits = st.from_regex(r"[0-9a-f]{40}(-dirty)?", fullmatch=True)
sha256s = st.binary(min_size=32, max_size=32).map(lambda b: b.hex())
canonical_datetimes = st.datetimes(
    min_value=datetime(1000, 1, 1), max_value=datetime(9999, 12, 31, 23, 59, 59, 999999)
).map(lambda d: d.replace(tzinfo=UTC))


@contextmanager
def fresh_store(*, wal: bool = False) -> Iterator[tuple[SnapshotStore, Path]]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with Registry(root / "registry" / "r.sqlite3", clock=lambda: CLOCK, wal=wal) as registry:
            yield SnapshotStore(registry, root / "raw"), root


@contextmanager
def temp_registry() -> Iterator[Registry]:
    with (
        tempfile.TemporaryDirectory() as tmp,
        Registry(Path(tmp) / "r.sqlite3", clock=lambda: CLOCK, wal=False) as registry,
    ):
        yield registry


def ingest(
    store: SnapshotStore,
    source: str,
    data: bytes | Path,
    *,
    filename: str | None = "f.bin",
    fetched_at: datetime = FETCHED_AT,
    url: str = "https://example.invalid/f",
    coverage: str = "not yet measured",
    license_note: str = "test",
    schema_version: str = "v1",
    adapter_commit: str = COMMIT,
) -> SourceSnapshot:
    return store.ingest_file(
        source,
        data,
        url=url,
        fetched_at_utc=fetched_at,
        schema_version=schema_version,
        license_note=license_note,
        adapter_commit=adapter_commit,
        coverage_note=coverage,
        original_filename=filename,
    )


def tree(directory: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(directory)): p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


# -- ingest idempotence ---------------------------------------------------------------------------


@PROPERTY
@given(source=sources, data=payloads, filename=filenames)
def test_ingest_of_arbitrary_bytes_is_idempotent(source: str, data: bytes, filename: str) -> None:
    with fresh_store() as (store, root):
        first = ingest(store, source, data, filename=filename)
        directory = store.snapshot_dir(first.snapshot_id)
        data_path = directory / filename
        snapshot_files = tree(directory)
        inode = data_path.stat().st_ino
        mtime = data_path.stat().st_mtime_ns
        events = store.registry.events()

        # Re-ingest with every provenance argument different: nothing may change.
        second = ingest(
            store,
            source,
            data,
            filename=filename,
            fetched_at=FETCHED_AT + timedelta(days=400, microseconds=7),
            url="https://other.invalid/elsewhere",
            coverage="other",
            license_note="other",
            schema_version="v2",
            adapter_commit="f" * 40,
        )
        assert second == first
        assert tree(directory) == snapshot_files
        assert data_path.stat().st_ino == inode
        assert data_path.stat().st_mtime_ns == mtime
        assert store.registry.events() == events
        assert store.registry.list_snapshots() == [first]
        # And once more through a path instead of bytes.
        src = root / "incoming" / filename
        src.parent.mkdir()
        src.write_bytes(data)
        assert ingest(store, source, src, filename=None) == first
        assert store.registry.events() == events

        assert data_path.read_bytes() == data
        assert first.byte_size == len(data)
        assert first.sha256 == hashlib.sha256(data).hexdigest()
        assert store.verify_snapshot(first.snapshot_id) == first
        assert sorted(p.name for p in (root / "raw" / source).iterdir()) == [first.snapshot_id]


@PROPERTY
@given(source=sources, data=payloads, filename=filenames)
def test_row_count_is_never_a_stand_in_zero_for_files_that_cannot_be_counted(
    source: str, data: bytes, filename: str
) -> None:
    with fresh_store() as (store, _):
        snap = ingest(store, source, data, filename=filename)
        (event,) = store.registry.events("source_snapshot", snap.snapshot_id)
        basis = str(event.payload["row_count_basis"])
        if snap.row_count is None:
            assert basis.startswith("unavailable:")
        else:
            assert basis.startswith("computed:")
            assert snap.row_count >= 0
        if not filename.lower().endswith((".csv", ".parquet")):
            assert snap.row_count is None


# -- snapshot_id is a pure function of (source, bytes) -------------------------------------------


@PROPERTY
@given(
    source=sources,
    data=payloads,
    other_url=non_blank_text,
    other_cov=non_blank_text,
    other_license=non_blank_text,
    delta=st.integers(min_value=0, max_value=10**9),
)
def test_snapshot_id_is_a_pure_function_of_source_and_bytes(
    source: str, data: bytes, other_url: str, other_cov: str, other_license: str, delta: int
) -> None:
    with fresh_store() as (store_a, _), fresh_store() as (store_b, _):
        a = ingest(store_a, source, data, filename="one.bin")
        b = ingest(
            store_b,
            source,
            data,
            filename="a completely different name.txt",
            url=other_url,
            coverage=other_cov,
            license_note=other_license,
            fetched_at=FETCHED_AT + timedelta(seconds=delta),
            adapter_commit="e" * 40,
        )
        expected = f"{source}-{hashlib.sha256(data).hexdigest()[:16]}"
        assert a.snapshot_id == b.snapshot_id == expected
        assert a.sha256 == b.sha256


@PROPERTY
@given(source=sources, other=sources, data=payloads)
def test_snapshot_id_depends_on_the_source_name(source: str, other: str, data: bytes) -> None:
    assume(source != other)
    with fresh_store() as (store, _):
        a = ingest(store, source, data)
        b = ingest(store, other, data)
        assert a.snapshot_id != b.snapshot_id
        assert a.sha256 == b.sha256
        assert len(store.registry.list_snapshots()) == 2


@PROPERTY
@given(source=sources, one=payloads, two=payloads)
def test_different_bytes_give_different_snapshots_and_leave_the_first_intact(
    source: str, one: bytes, two: bytes
) -> None:
    assume(one != two)
    with fresh_store() as (store, _):
        a = ingest(store, source, one)
        before = tree(store.snapshot_dir(a.snapshot_id))
        b = ingest(store, source, two)
        assert a.snapshot_id != b.snapshot_id
        assert tree(store.snapshot_dir(a.snapshot_id)) == before
        assert store.verify_snapshot(a.snapshot_id) == a
        assert store.verify_snapshot(b.snapshot_id) == b


@PROPERTY
@given(
    data=st.binary(min_size=1, max_size=500),
    position=st.integers(min_value=0, max_value=10_000),
    xor=st.integers(min_value=1, max_value=255),
    mode=st.sampled_from(["flip", "truncate", "append"]),
)
def test_any_tampering_of_the_stored_bytes_is_detected(
    data: bytes, position: int, xor: int, mode: str
) -> None:
    with fresh_store() as (store, _):
        snap = ingest(store, "simfin", data)
        path = store.snapshot_path(snap.snapshot_id)
        mutated = bytearray(data)
        if mode == "flip":
            mutated[position % len(data)] ^= xor
        elif mode == "truncate":
            mutated = mutated[: position % len(data)]
        else:
            mutated += bytes([xor])
        path.chmod(0o644)
        path.write_bytes(bytes(mutated))
        with pytest.raises(ChecksumMismatchError):
            store.verify_snapshot(snap.snapshot_id)


@PROPERTY
@given(first=payloads, second=payloads)
def test_write_once_only_ever_accepts_identical_content(first: bytes, second: bytes) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "x" / "f.bin"
        write_once(target, first)
        if first == second:
            write_once(target, second)
        else:
            with pytest.raises(ImmutableSnapshotError):
                write_once(target, second)
        assert target.read_bytes() == first
        assert [p.name for p in target.parent.iterdir()] == ["f.bin"]


# -- cache_key -----------------------------------------------------------------------------------

five_parts = st.tuples(
    non_blank_text, non_blank_text, non_blank_text, non_blank_text, non_blank_text
)


@PROPERTY
@given(parts=five_parts)
def test_cache_key_is_stable_across_calls(parts: tuple[str, ...]) -> None:
    keys = {cache_key(*parts) for _ in range(3)}
    assert len(keys) == 1
    (key,) = keys
    assert len(key) == 64
    assert set(key) <= set("0123456789abcdef")


@PROPERTY
@given(parts=five_parts, index=st.integers(min_value=0, max_value=4), replacement=non_blank_text)
def test_cache_key_changes_when_any_single_input_changes(
    parts: tuple[str, ...], index: int, replacement: str
) -> None:
    assume(replacement != parts[index])
    changed = list(parts)
    changed[index] = replacement
    assert cache_key(*changed) != cache_key(*parts)


@PROPERTY
@given(parts=five_parts)
def test_cache_key_is_injective_over_the_part_order(parts: tuple[str, ...]) -> None:
    rotated = (*parts[1:], parts[0])
    assume(rotated != parts)
    assert cache_key(*rotated) != cache_key(*parts)


_KEY_SCRIPT = textwrap.dedent(
    """
    import json, sys
    from aiquant.storage.catalog import RunManifest, cache_key

    payload = json.loads(sys.stdin.read())
    keys = [cache_key(*parts) for parts in payload["vectors"]]
    versions = [RunManifest.from_json(text).data_version for text in payload["manifests"]]
    print(json.dumps({"keys": keys, "versions": versions}))
    """
)

_FIXED_VECTORS = [
    ["data-v1", "operator-v1", "universe-v1", "split-v1", "spec-hash-v1"],
    ["a", "b", "c", "d", "e"],
    ["é", "日本語", "🙂", "\u0000x", "line\nbreak"],
    ['q"uote', "back\\slash", "tab\tchar", "{}", "[]"],
    ["ab", "c", "d", "e", "f"],
    ["a", "bc", "d", "e", "f"],
]
_FIXED_MANIFESTS = [
    '{"tables":[]}',
    '{"tables":[{"kind":"release","logical_name":"prices","resolved_id":"prices@v1"}]}',
]


def _keys_in_subprocess(
    vectors: list[list[str]], manifests: list[str], *, seed: str, locale: str
) -> dict[str, list[str]]:
    env = {**os.environ, "PYTHONHASHSEED": seed, "LC_ALL": locale, "LANG": locale}
    env.pop("PYTHONUTF8", None)
    result = subprocess.run(  # noqa: S603 - fixed argv, test-controlled script
        [sys.executable, "-c", _KEY_SCRIPT],
        input=json.dumps({"vectors": vectors, "manifests": manifests}),
        capture_output=True,
        text=True,
        check=True,
        env=env,
        cwd=tempfile.gettempdir(),
    )
    return json.loads(result.stdout)  # type: ignore[no-any-return]


@pytest.mark.parametrize(
    ("seed", "locale"), [("0", "C"), ("1", "C.UTF-8"), ("12345", "C"), ("random", "C.UTF-8")]
)
def test_cache_key_and_data_version_are_stable_across_processes(seed: str, locale: str) -> None:
    here_keys = [cache_key(*v) for v in _FIXED_VECTORS]
    here_versions = [RunManifest.from_json(m).data_version for m in _FIXED_MANIFESTS]
    there = _keys_in_subprocess(_FIXED_VECTORS, _FIXED_MANIFESTS, seed=seed, locale=locale)
    assert there["keys"] == here_keys
    assert there["versions"] == here_versions
    assert len(set(here_keys)) == len(_FIXED_VECTORS)  # all distinct, including near-collisions


@settings(derandomize=True, deadline=None, max_examples=4)
@given(batch=st.lists(five_parts, min_size=1, max_size=15))
def test_cache_key_is_stable_across_processes_for_generated_inputs(
    batch: list[tuple[str, ...]],
) -> None:
    vectors = [list(parts) for parts in batch]
    there = _keys_in_subprocess(vectors, [], seed="random", locale="C")
    assert there["keys"] == [cache_key(*parts) for parts in batch]


# -- manifest JSON round trips -------------------------------------------------------------------


@st.composite
def snapshots(draw: st.DrawFn) -> SourceSnapshot:
    provider = draw(sources)
    sha = draw(sha256s)
    row_count = draw(st.none() | st.integers(min_value=0, max_value=2**62))
    return SourceSnapshot(
        snapshot_id=f"{provider}-{sha[:16]}",
        provider=provider,
        url=draw(non_blank_text),
        fetched_at=to_utc_iso_z(draw(canonical_datetimes)),
        sha256=sha,
        byte_size=draw(st.integers(min_value=0, max_value=2**62)),
        row_count=row_count,
        row_count_basis=(
            "unavailable:unsupported_format:.bin"
            if row_count is None
            else draw(st.sampled_from(["caller_supplied", "computed:parquet_metadata"]))
        ),
        schema_version=draw(non_blank_text),
        license_note=draw(non_blank_text),
        coverage=draw(non_blank_text),
        adapter_commit=draw(adapter_commits),
    )


@PROPERTY
@given(snap=snapshots())
def test_manifest_json_round_trips(snap: SourceSnapshot) -> None:
    text = snap.to_manifest_json()
    assert text.endswith("\n")
    decoded = json.loads(text)
    assert list(decoded) == sorted(decoded)
    assert decoded == snap.to_manifest_dict()
    assert SourceSnapshot.from_manifest_dict(decoded) == snap
    assert SourceSnapshot.from_manifest_dict(json.loads(text)).to_manifest_json() == text
    assert list(snap.to_manifest_dict()) == list(SourceSnapshot.__dataclass_fields__)


@PROPERTY
@given(snap=snapshots())
def test_snapshot_round_trips_through_the_registry(snap: SourceSnapshot) -> None:
    with temp_registry() as registry:
        registry.register_snapshot(snap, event_payload={"u": snap.url})
        assert registry.get_snapshot(snap.snapshot_id) == snap
        assert registry.list_snapshots(snap.provider) == [snap]
        assert registry.events("source_snapshot", snap.snapshot_id)[0].payload == {"u": snap.url}


@PROPERTY
@given(
    source=sources,
    data=payloads,
    filename=filenames,
    url=non_blank_text,
    coverage=non_blank_text,
    note=non_blank_text,
)
def test_manifest_on_disk_equals_registry_record_for_any_ingest(
    source: str, data: bytes, filename: str, url: str, coverage: str, note: str
) -> None:
    with fresh_store() as (store, _):
        snap = ingest(
            store, source, data, filename=filename, url=url, coverage=coverage, license_note=note
        )
        manifest = store.snapshot_dir(snap.snapshot_id) / "manifest.json"
        assert SourceSnapshot.from_manifest_dict(json.loads(manifest.read_text("utf-8"))) == snap
        assert manifest.read_text("utf-8") == snap.to_manifest_json()
        assert store.registry.get_snapshot(snap.snapshot_id) == snap


# -- UTC -----------------------------------------------------------------------------------------


@PROPERTY
@given(moment=canonical_datetimes)
def test_utc_format_parses_back_exactly(moment: datetime) -> None:
    text = to_utc_iso_z(moment)
    assert len(text) == 27
    assert text.endswith("Z")
    assert parse_utc_iso_z(text) == moment
    assert to_utc_iso_z(parse_utc_iso_z(text)) == text


@PROPERTY
@given(a=canonical_datetimes, b=canonical_datetimes)
def test_utc_text_order_equals_time_order(a: datetime, b: datetime) -> None:
    assert (to_utc_iso_z(a) < to_utc_iso_z(b)) == (a < b)
    assert (to_utc_iso_z(a) == to_utc_iso_z(b)) == (a == b)


@PROPERTY
@given(
    moment=st.datetimes(
        min_value=datetime(1001, 1, 1),
        max_value=datetime(9998, 12, 31),
        timezones=st.timezones(),
    )
)
def test_utc_accepts_exactly_the_zero_offset_datetimes(moment: datetime) -> None:
    if moment.utcoffset() == timedelta(0):
        assert to_utc_iso_z(moment) == moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    else:
        with pytest.raises(ValueError, match="UTC"):
            to_utc_iso_z(moment)


@PROPERTY
@given(moment=st.datetimes(min_value=datetime(1001, 1, 1), max_value=datetime(9998, 12, 31)))
def test_utc_never_accepts_a_naive_datetime(moment: datetime) -> None:
    with pytest.raises(ValueError, match="naive"):
        to_utc_iso_z(moment)


# -- canonical JSON ------------------------------------------------------------------------------

json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(max_size=10),
    lambda inner: (
        st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=6), inner, max_size=4)
    ),
    max_leaves=12,
)


@PROPERTY
@given(obj=st.dictionaries(st.text(max_size=6), json_values, max_size=6), seed=st.randoms())
def test_canonical_json_ignores_key_order_and_round_trips(obj: dict[str, Any], seed: Any) -> None:
    keys = list(obj)
    seed.shuffle(keys)
    shuffled = {k: obj[k] for k in keys}
    assert canonical_json(shuffled) == canonical_json(obj)
    assert json.loads(canonical_json(obj)) == obj


# -- run manifest --------------------------------------------------------------------------------

logical_names = st.from_regex(r"[a-z][a-z0-9_]{0,15}", fullmatch=True)
resolved_entries = st.tuples(st.sampled_from(["snapshot", "release"]), non_blank_text)


@st.composite
def run_manifests(draw: st.DrawFn) -> RunManifest:
    entries = draw(st.dictionaries(logical_names, resolved_entries, max_size=6))
    return RunManifest(
        tuple(ResolvedTable(name, kind, rid) for name, (kind, rid) in sorted(entries.items()))  # type: ignore[arg-type]
    )


@PROPERTY
@given(manifest=run_manifests())
def test_run_manifest_json_round_trips_and_data_version_follows_content(
    manifest: RunManifest,
) -> None:
    again = RunManifest.from_json(manifest.to_json())
    assert again == manifest
    assert again.data_version == manifest.data_version
    assert manifest.data_version == hashlib.sha256(manifest.to_json().encode()).hexdigest()


@PROPERTY
@given(manifest=run_manifests(), suffix=non_blank_text)
def test_run_manifest_data_version_changes_when_a_binding_changes(
    manifest: RunManifest, suffix: str
) -> None:
    assume(manifest.tables)
    first = manifest.tables[0]
    altered = RunManifest(
        (
            ResolvedTable(first.logical_name, first.kind, first.resolved_id + suffix),
            *manifest.tables[1:],
        )
    )
    assert altered.data_version != manifest.data_version


# -- derived cache -------------------------------------------------------------------------------


@PROPERTY
@given(key=non_blank_text, other=non_blank_text, payload=st.binary(max_size=200))
def test_derived_cache_round_trips_and_any_other_key_is_stale(
    key: str, other: str, payload: bytes
) -> None:
    assume(key != other)
    with tempfile.TemporaryDirectory() as tmp:
        cache = DerivedCache(Path(tmp))
        assert cache.get("entry", key) is None
        cache.put("entry", key, payload)
        assert cache.get("entry", key) == payload
        result: bytes | None = None
        with pytest.raises(StaleCacheError):
            result = cache.get("entry", other)
        assert result is None
        assert cache.get("entry", key) == payload  # failing visibly changed nothing


# -- release round trip --------------------------------------------------------------------------

check_details = st.dictionaries(
    st.text(max_size=8),
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**53), max_value=2**53)
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(max_size=12),
    min_size=1,  # CheckResult requires evidence: empty details are rejected
    max_size=5,
)


@PROPERTY_SLOW
@given(
    rows=st.lists(st.integers(min_value=-1000, max_value=1000), max_size=30),
    schema_details=check_details,
    dup_details=check_details,
    summary=non_blank_text,
)
def test_published_release_round_trips_through_registry_and_release_json(
    rows: list[int], schema_details: dict[str, Any], dup_details: dict[str, Any], summary: str
) -> None:
    with fresh_store() as (store, root):
        snap = ingest(store, "simfin", b"x")
        parquet = root / "work" / "part-0.parquet"
        parquet.parent.mkdir()
        pq.write_table(pa.table({"x": pa.array(rows, type=pa.int64())}), parquet)
        coverage = root / "work" / "coverage.txt"
        coverage.write_text("covered\n")
        record = publish_release(
            store.registry,
            table_name="t",
            version="v1",
            parquet_files=[parquet],
            input_snapshot_ids=[snap.snapshot_id],
            schema_check=CheckResult(True, summary, schema_details),
            duplicate_reconciliation=CheckResult(True, summary, dup_details),
            coverage_report_path=coverage,
            code_commit=COMMIT,
            published_at_utc=CLOCK,
            normalized_root=root / "normalized",
            raw_root=root / "raw",
        )
        assert store.registry.get_release("t@v1") == record
        on_disk = json.loads((root / "normalized" / "t" / "v1" / "release.json").read_text("utf-8"))
        assert on_disk == record.to_dict()
        assert record.files[0].row_count == len(rows)
        assert record.schema_check["details"] == schema_details


# -- trial state machine -------------------------------------------------------------------------

_STATES = [*sorted(TRIAL_TRANSITIONS), "bogus"]


@PROPERTY
@given(attempts=st.lists(st.sampled_from(_STATES), max_size=25))
def test_trial_history_is_always_a_legal_path_whatever_is_attempted(attempts: list[str]) -> None:
    with temp_registry() as registry:
        model: str | None = None
        for target in attempts:
            legal = (model is None and target == "proposed") or (
                model is not None and target in TRIAL_TRANSITIONS[model]
            )
            kwargs: dict[str, Any] = {
                "entity_type": "trial",
                "entity_id": "t",
                "from_state": model,
                "to_state": target,
                "payload": {},
                "code_commit": COMMIT,
            }
            if legal:
                registry.append_event(**kwargs)
                model = target
            else:
                with pytest.raises(InvalidTransitionError):
                    registry.append_event(**kwargs)
            assert registry.current_state("trial", "t") == model
        history = [(e.from_state, e.to_state) for e in registry.events("trial", "t")]
        previous: str | None = None
        for from_state, to_state in history:
            assert from_state == previous
            if previous is None:
                assert to_state == "proposed"
            else:
                assert to_state in TRIAL_TRANSITIONS[previous]
            previous = to_state
        if model is not None and not TRIAL_TRANSITIONS[model]:
            for target in _STATES:  # terminal: nothing can follow
                with pytest.raises(InvalidTransitionError):
                    registry.append_event(
                        entity_type="trial", entity_id="t", from_state=model, to_state=target,
                        payload={}, code_commit=COMMIT,
                    )  # fmt: skip


@PROPERTY
@given(
    attempts=st.lists(
        st.tuples(st.sampled_from(["a", "b", "c"]), st.sampled_from(_STATES)), max_size=30
    )
)
def test_interleaved_trials_never_affect_each_other(attempts: list[tuple[str, str]]) -> None:
    with temp_registry() as registry:
        models: dict[str, str | None] = {"a": None, "b": None, "c": None}
        for trial, target in attempts:
            model = models[trial]
            legal = (model is None and target == "proposed") or (
                model is not None and target in TRIAL_TRANSITIONS[model]
            )
            kwargs: dict[str, Any] = {
                "entity_type": "trial", "entity_id": trial, "from_state": model,
                "to_state": target, "payload": {}, "code_commit": COMMIT,
            }  # fmt: skip
            if legal:
                registry.append_event(**kwargs)
                models[trial] = target
            else:
                with pytest.raises(InvalidTransitionError):
                    registry.append_event(**kwargs)
        for trial, model in models.items():
            assert registry.current_state("trial", trial) == model


# -- utc: the whole datetime range (D1) -----------------------------------------------------------

full_range_datetimes = st.datetimes(
    min_value=datetime(1, 1, 1), max_value=datetime(9999, 12, 31, 23, 59, 59, 999999)
).map(lambda d: d.replace(tzinfo=UTC))


@PROPERTY
@given(a=full_range_datetimes, b=full_range_datetimes)
def test_utc_text_round_trips_and_sorts_like_time_over_years_1_to_9999(
    a: datetime, b: datetime
) -> None:
    text_a, text_b = to_utc_iso_z(a), to_utc_iso_z(b)
    assert len(text_a) == len("2026-10-04T09:30:00.000000Z")
    assert parse_utc_iso_z(text_a) == a
    assert (text_a < text_b) == (a < b)
    assert (text_a == text_b) == (a == b)
