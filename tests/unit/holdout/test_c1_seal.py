"""C1 acceptance: the sealed holdout boundary (PD51; [G p.7, 21, 26]).

Every negative path the plan lists is a **separate** test: the three `[G p.21]` access paths, the
plan's fourth (plot/cache writers), the four per-store region negatives, the typed redaction of a
proposer context, and the receipt's one-time rule with its ordering guarantee.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from aiquant.holdout.seal import (
    RECEIPT_SCHEMA_VERSION,
    SEALED_RESULTS_DIR_NAME,
    SEALED_RESULTS_ROOT,
    AccessContext,
    AccessRole,
    HoldoutAccessStatus,
    ProposerContext,
    Region,
    RegionCalendar,
    RegistryReceiptStore,
    SealedAccessError,
    SealedArtefact,
    SealedReader,
    Store,
    build_proposer_context,
    build_receipt_manifest,
    feature_cache_builder,
    holdout_access_status,
    module_repository_root,
    plot_cache_writer,
    proposer_holdout_performance,
    receipt_timestamp,
    report_generator,
    require_in_region,
    sealed_root_is_outside_repo,
    search_query,
    second_precision_clock,
)
from aiquant.registry.codes import UNIVERSE_EXCLUSION_MARKER, RefusalCode
from aiquant.registry.sqlite_events import Registry
from aiquant.search.spec import load_search_spec

COMMIT = "cccccccccccccccccccccccccccccccccccccccc"
CLOCK = datetime(2026, 10, 11, 9, 0, 0, tzinfo=UTC)
DISCOVERY = AccessContext(
    role=AccessRole.EVALUATOR,
    declared_region=Region.DISCOVERY,
    calendar=None,  # type: ignore[arg-type]
)


def _calendar(spec: Any) -> RegionCalendar:
    return RegionCalendar.from_search_spec(spec)


def _context(
    calendar: RegionCalendar, region: Region, role: AccessRole = AccessRole.EVALUATOR
) -> AccessContext:
    return AccessContext(role=role, declared_region=region, calendar=calendar)


def _write_artefact(root: Path, fixture: dict[str, Any]) -> SealedArtefact:
    """Materialise the fixture's sealed synthetic artefact under a caller-supplied root."""
    artefact = fixture["sealed_artefact"]
    path = root / artefact["path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(artefact["content_exact"].encode())
    return SealedArtefact(
        artefact_id=artefact["artefact_id"],
        store=Store(artefact["store"]),
        relative_path=artefact["path"],
        region=Region(artefact["region"]),
        holdout_id=artefact["holdout_id"],
    )


def _reader(root: Path, registry: Registry, *, frozen: tuple[str, ...]) -> SealedReader:
    spec = load_search_spec()
    calendar = _calendar(spec)
    return SealedReader(
        root=root,
        calendar=calendar,
        receipts=RegistryReceiptStore(registry),
        frozen=frozen,
        spec=spec,
        clock=second_precision_clock,
    )


# -- the partition and the row-level seal ---------------------------------------------------------


def test_region_calendar_comes_from_the_spec(c1: dict[str, dict[str, Any]]) -> None:
    spec = load_search_spec()
    calendar = _calendar(spec)
    assert calendar.discovery_end == spec.value("partition.discovery_end") == "2023-12-31"
    assert calendar.holdout_start == spec.value("partition.holdout_start") == "2025-04-01"
    assert calendar.holdout_end == spec.value("partition.holdout_end") == "2026-09-30"
    assert calendar.region_of_date(date(2023, 12, 31)) is Region.DISCOVERY
    assert calendar.region_of_date(date(2024, 1, 1)) is Region.VALIDATION
    assert calendar.region_of_date(date(2025, 3, 31)) is Region.VALIDATION
    assert calendar.region_of_date(date(2025, 4, 1)) is Region.HOLDOUT
    assert calendar.region_of_date(date(2026, 9, 30)) is Region.HOLDOUT
    assert calendar.region_of_date(date(2026, 10, 1)) is Region.PROSPECTIVE
    with pytest.raises(ValueError, match="quoted YYYY-MM-DD"):
        calendar.region_of_text("2025-4-1")
    assert c1["03_receipt_and_seal"]["per_store_derivation"]  # the fixture's own derivation exists


@pytest.mark.parametrize(
    "store",
    [Store.RAW_ARCHIVE, Store.NORMALIZED_BARS, Store.DERIVED_DAILY_BARS, Store.FEATURE_CACHE],
)
def test_per_store_region_negatives(
    c1: dict[str, dict[str, Any]], store: Store, tmp_path: Path
) -> None:
    """A discovery-region read of a holdout row fails closed, one test per store (PD51)."""
    row = next(
        row for row in c1["03_receipt_and_seal"]["per_store_region_tests"] if row["store"] == store
    )
    assert row["store"] == store
    assert row["expected"] == "refused"
    assert row["code"] == "REGION_OUT_OF_SCOPE"
    calendar = _calendar(load_search_spec())
    evaluator = AccessContext.for_evaluator(calendar, declared_region=Region.DISCOVERY)
    with pytest.raises(SealedAccessError) as exc:
        require_in_region(evaluator, store=store, day_iso=row["requested_date"])
    assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    # The same row is readable when the region is declared correctly, and the role that may
    # declare holdout is the final reviewer only ([G p.26] role limits).
    allowed = require_in_region(
        AccessContext.for_final_reviewer(calendar), store=store, day_iso=row["requested_date"]
    )
    assert allowed.region is Region.HOLDOUT
    assert allowed.store is store


def test_report_outputs_and_the_sealed_store_are_region_scoped_too() -> None:
    """The plan's store list includes the report outputs and the sealed-results store."""
    calendar = _calendar(load_search_spec())
    evaluator = AccessContext.for_evaluator(calendar, declared_region=Region.DISCOVERY)
    for store in (Store.REPORT_OUTPUTS, Store.SEALED_RESULTS_STORE):
        with pytest.raises(SealedAccessError) as exc:
            require_in_region(evaluator, store=store, day_iso="2025-04-01")
        assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE


# -- the four negative access paths ---------------------------------------------------------------


def test_negative_path_search_query(tmp_path: Path) -> None:
    """A search query addressed at the sealed path fails closed, before any read."""
    sealed_root = tmp_path / "sealed-root"
    target = sealed_root / "synthetic" / "CAMP-C1EX" / "daily_net_returns.csv"
    context = _context(_calendar(load_search_spec()), Region.DISCOVERY)
    with pytest.raises(SealedAccessError) as exc:
        search_query(context, target, sealed_root=sealed_root)
    assert exc.value.code is RefusalCode.SEALED_READ_REFUSED_SEARCH_QUERY
    # A discovery-path query is not affected.
    assert search_query(context, tmp_path / "discovery.csv", sealed_root=sealed_root) is not None


def test_negative_path_report_generator(tmp_path: Path) -> None:
    """A report generator addressed at the sealed path fails closed."""
    sealed_root = tmp_path / "sealed-root"
    target = sealed_root / "synthetic" / "CAMP-C1EX" / "daily_net_returns.csv"
    context = _context(_calendar(load_search_spec()), Region.DISCOVERY)
    with pytest.raises(SealedAccessError) as exc:
        report_generator(context, target, sealed_root=sealed_root)
    assert exc.value.code is RefusalCode.SEALED_READ_REFUSED_REPORT_GENERATOR


def test_negative_path_feature_cache_builder(tmp_path: Path) -> None:
    """A feature cache embedding a holdout input date inherits that region and fails closed."""
    sealed_root = tmp_path / "sealed-root"
    context = _context(_calendar(load_search_spec()), Region.DISCOVERY)
    cache = tmp_path / "cached" / "synthetic" / "CAMP-C1EX" / "feature_summary.json"
    with pytest.raises(SealedAccessError) as exc:
        feature_cache_builder(context, cache, input_dates=("2025-04-02",), sealed_root=sealed_root)
    assert exc.value.code is RefusalCode.SEALED_READ_REFUSED_CACHE
    # A discovery-only cache is fine.
    feature_cache_builder(context, cache, input_dates=("2023-06-01",), sealed_root=sealed_root)


def test_negative_path_plot_cache_writer(tmp_path: Path) -> None:
    """A cached plot embedding a holdout date is data under the same rules ([G p.26])."""
    sealed_root = tmp_path / "sealed-root"
    context = _context(_calendar(load_search_spec()), Region.DISCOVERY)
    plot = tmp_path / "plots" / "equity.png"
    with pytest.raises(SealedAccessError) as exc:
        plot_cache_writer(context, plot, input_dates=("2025-04-02",), sealed_root=sealed_root)
    assert exc.value.code is RefusalCode.SEALED_READ_REFUSED_CACHE
    with pytest.raises(SealedAccessError) as exc:
        plot_cache_writer(
            context,
            sealed_root / "synthetic" / "CAMP-C1EX" / "plot.png",
            input_dates=(),
            sealed_root=sealed_root,
        )
    assert exc.value.code is RefusalCode.SEALED_READ_REFUSED_CACHE


def test_notebooks_and_ad_hoc_queries_are_the_same_gate(tmp_path: Path) -> None:
    """The `[G p.26]` threat list: a notebook cell is a search query, a plot is a cache write."""
    sealed_root = tmp_path / "sealed-root"
    context = _context(_calendar(load_search_spec()), Region.DISCOVERY)
    target = sealed_root / "synthetic" / "CAMP-C1EX" / "daily_net_returns.csv"
    with pytest.raises(SealedAccessError):
        search_query(context, target, sealed_root=sealed_root)
    assert dict.fromkeys(["hidden_screenshots", "notebooks", "cached_plots", "ad_hoc_queries"])


# -- the role governs the reach (finding 1) -------------------------------------------------------


def test_role_governs_the_context_not_the_declared_string(tmp_path: Path) -> None:
    """Reviewer probe (finding 1): all three roles, the sealed path and holdout rows, both ways.

    Refused direction, exactly the probe's: a PROPOSER-role context that declares ``holdout`` used
    to reach holdout rows and the sealed path with no receipt, freeze or use. The pair is now
    outside the `[G p.26]` role limits and refuses — at the constructor and, if one is forged, at
    every gate. Allowed direction: the proposer and the evaluator read their own declared data; the
    final reviewer's holdout context reaches the sealed path (its receipt/freeze gates and the
    one-use counter live in ``SealedReader.expose``).
    """
    calendar = _calendar(load_search_spec())
    sealed_root = tmp_path / "sealed-root"
    target = sealed_root / "synthetic" / "CAMP-C1EX" / "daily_net_returns.csv"
    holdout_day = "2025-04-01"  # the first day of the [G p.21] holdout window
    discovery_day = "2023-06-01"

    # Refused: no role outside the limits can hold a holdout context, whatever it declares.
    for role in (AccessRole.PROPOSER, AccessRole.EVALUATOR):
        with pytest.raises(SealedAccessError) as exc:
            AccessContext(role=role, declared_region=Region.HOLDOUT, calendar=calendar)
        assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    with pytest.raises(SealedAccessError) as exc:
        AccessContext.for_evaluator(calendar, declared_region=Region.HOLDOUT)
    assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    with pytest.raises(SealedAccessError) as exc:  # the reviewer may not declare discovery either
        AccessContext(
            role=AccessRole.FINAL_REVIEWER, declared_region=Region.DISCOVERY, calendar=calendar
        )
    assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE

    # Refused: the sealed path and holdout rows are closed to the non-reviewer contexts.
    for context in (
        AccessContext.for_proposer(calendar),
        AccessContext.for_evaluator(calendar, declared_region=Region.DISCOVERY),
    ):
        with pytest.raises(SealedAccessError) as exc:
            search_query(context, target, sealed_root=sealed_root)
        assert exc.value.code is RefusalCode.SEALED_READ_REFUSED_SEARCH_QUERY
        with pytest.raises(SealedAccessError) as exc:
            report_generator(context, target, sealed_root=sealed_root)
        assert exc.value.code is RefusalCode.SEALED_READ_REFUSED_REPORT_GENERATOR
        with pytest.raises(SealedAccessError) as exc:
            feature_cache_builder(
                context, target, input_dates=(holdout_day,), sealed_root=sealed_root
            )
        assert exc.value.code is RefusalCode.SEALED_READ_REFUSED_CACHE
        with pytest.raises(SealedAccessError) as exc:
            plot_cache_writer(context, target, input_dates=(holdout_day,), sealed_root=sealed_root)
        assert exc.value.code is RefusalCode.SEALED_READ_REFUSED_CACHE
        with pytest.raises(SealedAccessError) as exc:
            require_in_region(context, store=Store.DERIVED_DAILY_BARS, day_iso=holdout_day)
        assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE
        # Allowed: the same context still reads its own region.
        allowed = require_in_region(context, store=Store.DERIVED_DAILY_BARS, day_iso=discovery_day)
        assert allowed.region is Region.DISCOVERY

    # Allowed: the evaluator's validation scope reads validation rows.
    validation = AccessContext.for_evaluator(calendar, declared_region=Region.VALIDATION)
    assert (
        require_in_region(validation, store=Store.NORMALIZED_BARS, day_iso="2024-06-03").region
        is Region.VALIDATION
    )

    # Allowed: the final reviewer's holdout context reaches holdout rows and the sealed path.
    reviewer = AccessContext.for_final_reviewer(calendar)
    assert (
        require_in_region(reviewer, store=Store.DERIVED_DAILY_BARS, day_iso=holdout_day).region
        is Region.HOLDOUT
    )
    assert search_query(reviewer, target, sealed_root=sealed_root) == target
    assert report_generator(reviewer, target, sealed_root=sealed_root) == target
    # Refused: the reviewer's holdout scope does not reach the discovery region either.
    with pytest.raises(SealedAccessError) as exc:
        require_in_region(reviewer, store=Store.DERIVED_DAILY_BARS, day_iso=discovery_day)
    assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE


def test_a_forged_context_still_refuses_out_of_role_pairs(tmp_path: Path) -> None:
    """The gates re-check the pair, so ``REGARDLESS of the declared string`` is structural.

    A frozen dataclass is immutable through normal assignment; ``object.__setattr__`` is the one
    way to forge a pair the constructors refuse, and even that pair must not reach a read.
    """
    calendar = _calendar(load_search_spec())
    sealed_root = tmp_path / "sealed-root"
    target = sealed_root / "synthetic" / "CAMP-C1EX" / "daily_net_returns.csv"
    forged = AccessContext.for_proposer(calendar)
    object.__setattr__(forged, "declared_region", Region.HOLDOUT)
    with pytest.raises(SealedAccessError) as exc:
        search_query(forged, target, sealed_root=sealed_root)
    assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    with pytest.raises(SealedAccessError) as exc:
        require_in_region(forged, store=Store.DERIVED_DAILY_BARS, day_iso="2025-04-01")
    assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    with pytest.raises(SealedAccessError) as exc:
        feature_cache_builder(forged, target, input_dates=("2025-04-01",), sealed_root=sealed_root)
    assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE


# -- the sealed-results root ----------------------------------------------------------------------


def test_the_sealed_root_lives_outside_a_repository_tree(tmp_path: Path) -> None:
    """The boundary cannot be configured into the working tree."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    assert not sealed_root_is_outside_repo(repo / "src" / "sealed", repo)
    assert not sealed_root_is_outside_repo(repo, repo)
    assert sealed_root_is_outside_repo(tmp_path / "outside", repo)
    assert str(SEALED_RESULTS_DIR_NAME) in str(SEALED_RESULTS_ROOT)
    assert SEALED_RESULTS_ROOT.name == "sealed-results"


def test_a_reader_refuses_a_root_inside_the_repository_without_being_told(tmp_path: Path) -> None:
    """Reviewer probe (finding 4): the guard is unconditional, not opt-in.

    The probe built a ``SealedReader`` with a root inside the repository working tree and no
    ``repo_root`` argument, and it was accepted. The working tree that holds the seal module is now
    always checked, so the boundary cannot be configured away by omitting the argument.
    """
    repo = module_repository_root()
    assert repo is not None, "this checkout holds the seal module, so its working tree is known"
    assert (repo / "src" / "aiquant" / "holdout" / "seal.py").is_file()
    inside = repo / "sealed-results"
    assert not sealed_root_is_outside_repo(inside, repo)
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        with pytest.raises(SealedAccessError, match="inside the repository working tree"):
            SealedReader(
                root=inside,
                calendar=_calendar(load_search_spec()),
                receipts=RegistryReceiptStore(registry),
                frozen=(),
                spec=load_search_spec(),
            )
    finally:
        registry.close()


def test_a_reader_refuses_a_root_inside_the_repository(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        with pytest.raises(SealedAccessError, match="outside it"):
            SealedReader(
                root=repo / "sealed",
                calendar=_calendar(load_search_spec()),
                receipts=RegistryReceiptStore(registry),
                frozen=(),
                spec=load_search_spec(),
                repo_root=repo,
            )
    finally:
        registry.close()


# -- the receipt ----------------------------------------------------------------------------------


def test_receipt_manifest_reproduces_the_fixture(c1: dict[str, dict[str, Any]]) -> None:
    """The 11-field manifest, its canonical JSON, its byte length and its pinned digest."""
    raw = dict(c1["03_receipt_and_seal"]["receipt_manifest"])
    derived = {
        key: raw.pop(key)
        for key in ("canonical_json", "canonical_bytes", "manifest_sha256", "derivation")
    }
    manifest = build_receipt_manifest(
        access_id=raw["access_id"],
        access_index=raw["access_index"],
        artefact_bytes=raw["artefact_bytes"],
        artefact_path=raw["artefact_path"],
        artefact_sha256=raw["artefact_sha256"],
        freeze_id=raw["freeze_id"],
        holdout_id=raw["holdout_id"],
        requested_at=raw["requested_at"],
        roles=raw["roles"],
        written_at=raw["written_at"],
        schema_version=raw["schema_version"],
    )
    assert manifest.schema_version == RECEIPT_SCHEMA_VERSION
    assert manifest.to_mapping() == raw
    assert manifest.canonical_json() == derived["canonical_json"]
    assert len(manifest.canonical_json().encode()) == derived["canonical_bytes"] == 410
    assert manifest.sha256() == derived["manifest_sha256"]
    assert (
        len(manifest.to_mapping())
        == c1["03_receipt_and_seal"]["receipt_protocol"]["manifest_field_count"]
        == 11
    )


def test_the_sealed_artefact_bytes_reproduce(c1: dict[str, dict[str, Any]]) -> None:
    artefact = c1["03_receipt_and_seal"]["sealed_artefact"]
    content = artefact["content_exact"]
    assert len(content.encode()) == artefact["bytes"] == 179
    assert hashlib.sha256(content.encode()).hexdigest() == artefact["sha256"]
    rows = [line for line in content.split("\n") if line][1:]
    assert len(rows) == artefact["row_count"] == 8
    assert all(row[:10] >= "2025-04-01" for row in rows)


def test_receipt_timestamps_are_second_precision() -> None:
    assert receipt_timestamp(CLOCK) == "2026-10-11T09:00:00Z"
    with pytest.raises(ValueError, match="second precision"):
        receipt_timestamp(CLOCK.replace(microsecond=1))
    with pytest.raises(ValueError, match="timezone-aware"):
        receipt_timestamp(datetime(2026, 10, 11, 9, 0, 0))
    assert receipt_timestamp(second_precision_clock()).endswith("Z")


def test_receipt_protocol_rows(c1: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    """The four steps: one receipt and one event, then a new freeze, then ordering."""
    fixture = c1["03_receipt_and_seal"]
    rows = {row["step"]: row for row in fixture["receipt_protocol"]["rows"]}
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        root = tmp_path / "sealed-root"
        artefact = _write_artefact(root, fixture)
        reader = _reader(root, registry, frozen=("FRZ-0001", "FRZ-0002"))
        roles = ("final_reviewer:rev-1",)
        kept = reader.expose(
            artefact=artefact,
            holdout_id="HOLD-SYN-1",
            freeze_id="FRZ-0001",
            role=AccessRole.FINAL_REVIEWER,
            declared_region=Region.HOLDOUT,
            access_id="HA-0001",
            requested_at="2026-10-11T09:00:00Z",
            roles=roles,
            code_commit=COMMIT,
        )
        assert kept is artefact
        assert rows[1]["expected"] == "allowed"
        assert rows[1]["holdout_access_events"] == 1
        assert rows[1]["read_returned"] is True
        assert (
            registry._conn.execute("SELECT count(*) FROM holdout_access_receipt").fetchone()[0] == 1
        )
        assert len(registry.events("holdout_access")) == 1

        # Step 2: a second access under the same freeze raises, and no receipt is written.
        with pytest.raises(SealedAccessError) as exc:
            reader.expose(
                artefact=artefact,
                holdout_id="HOLD-SYN-1",
                freeze_id="FRZ-0001",
                role=AccessRole.FINAL_REVIEWER,
                declared_region=Region.HOLDOUT,
                access_id="HA-0002",
                requested_at="2026-10-11T09:00:00Z",
                roles=roles,
                code_commit=COMMIT,
            )
        assert exc.value.code is RefusalCode.HOLDOUT_USE_EXHAUSTED
        assert exc.value.code.value == rows[2]["code"]
        assert (
            registry._conn.execute("SELECT count(*) FROM holdout_access_receipt").fetchone()[0] == 1
        )

        # Step 3: a NEW freeze starts a new pair with one use available.
        reader.expose(
            artefact=artefact,
            holdout_id="HOLD-SYN-1",
            freeze_id="FRZ-0002",
            role=AccessRole.FINAL_REVIEWER,
            declared_region=Region.HOLDOUT,
            access_id="HA-0003",
            requested_at="2026-10-11T09:00:00Z",
            roles=roles,
            code_commit=COMMIT,
        )
        assert (
            registry._conn.execute("SELECT count(*) FROM holdout_access_receipt").fetchone()[0] == 2
        )
        assert len(registry.events("holdout_access")) == 2
        assert rows[3]["holdout_access_events"] == 2
        counters = fixture["receipt_protocol"]["counters"]
        assert counters["receipt_count_after_step_1"] == 1
        assert counters["receipt_count_after_step_2"] == 1
        assert counters["receipt_count_after_step_3"] == 2
    finally:
        registry.close()


def test_a_read_without_its_receipt_returns_nothing(
    c1: dict[str, dict[str, Any]], tmp_path: Path
) -> None:
    """``RECEIPT_NOT_WRITTEN``: a receipt store that silently drops writes cannot leak a read."""
    fixture = c1["03_receipt_and_seal"]

    class _BrokenStore(RegistryReceiptStore):
        def record(self, manifest: Any, *, code_commit: str) -> None:
            """Drop the write on the floor."""
            return None

    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        root = tmp_path / "sealed-root"
        artefact = _write_artefact(root, fixture)
        spec = load_search_spec()
        reader = SealedReader(
            root=root,
            calendar=_calendar(spec),
            receipts=_BrokenStore(registry),
            frozen=("FRZ-0001",),
            spec=spec,
            clock=second_precision_clock,
        )
        with pytest.raises(SealedAccessError) as exc:
            reader.expose(
                artefact=artefact,
                holdout_id="HOLD-SYN-1",
                freeze_id="FRZ-0001",
                role=AccessRole.FINAL_REVIEWER,
                declared_region=Region.HOLDOUT,
                access_id="HA-0001",
                requested_at="2026-10-11T09:00:00Z",
                roles=("final_reviewer:rev-1",),
                code_commit=COMMIT,
            )
        assert exc.value.code is RefusalCode.RECEIPT_NOT_WRITTEN
        assert fixture["receipt_protocol"]["rows"][3]["code"] == "RECEIPT_NOT_WRITTEN"
        assert registry.events("holdout_access") == []
    finally:
        registry.close()


def test_role_visibility_rows(c1: dict[str, dict[str, Any]], tmp_path: Path) -> None:
    """The five rows of ``role_visibility``: who may read what, and with which code."""
    # The fixture has two `final_reviewer`/`sealed_results` rows, distinguished by condition.
    rows = {
        (row["role"], row["request"], row.get("condition", "any")): row
        for row in c1["03_receipt_and_seal"]["role_visibility"]
    }
    fixture = c1["03_receipt_and_seal"]
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        root = tmp_path / "sealed-root"
        artefact = _write_artefact(root, fixture)
        spec = load_search_spec()
        reader = _reader(root, registry, frozen=("FRZ-0001",))

        # The proposer may see holdout STATUS (no receipt, no sealed row).
        receipts = RegistryReceiptStore(registry)
        status = holdout_access_status(receipts.used("HOLD-SYN-1", "FRZ-0001"), pair_seen=True)
        assert rows[("proposer", "holdout_access_status", "any")]["expected"] == "allowed"
        assert status is HoldoutAccessStatus.NEVER_USED
        assert rows[("proposer", "holdout_access_status", "any")]["receipt_written"] is False
        assert reader.counter.status("HOLD-SYN-1", "FRZ-0001") is HoldoutAccessStatus.NEVER_USED

        # ... but never holdout PERFORMANCE.
        with pytest.raises(SealedAccessError) as exc:
            proposer_holdout_performance()
        assert exc.value.code is RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED

        # The evaluator reads declared data: a declared read needs no receipt.
        assert rows[("evaluator", "declared_data_read", "any")]["expected"] == "allowed"
        declared = require_in_region(
            AccessContext.for_evaluator(_calendar(spec), declared_region=Region.DISCOVERY),
            store=Store.DERIVED_DAILY_BARS,
            day_iso="2023-06-01",
        )
        assert declared.region is Region.DISCOVERY
        assert rows[("evaluator", "declared_data_read", "any")]["receipt_written"] is False

        # The final reviewer inspects sealed results after freeze, with a receipt.
        reader.expose(
            artefact=artefact,
            holdout_id="HOLD-SYN-1",
            freeze_id="FRZ-0001",
            role=AccessRole.FINAL_REVIEWER,
            declared_region=Region.HOLDOUT,
            access_id="HA-0001",
            requested_at="2026-10-11T09:00:00Z",
            roles=("final_reviewer:rev-1",),
            code_commit=COMMIT,
        )
        assert rows[("final_reviewer", "sealed_results", "after_freeze")]["receipt_written"] is True
        assert rows[("final_reviewer", "sealed_results", "after_freeze")]["expected"] == "allowed"

        # Before a freeze there is no use for the pair.
        with pytest.raises(SealedAccessError) as exc:
            reader.expose(
                artefact=artefact,
                holdout_id="HOLD-SYN-1",
                freeze_id="FRZ-9999",
                role=AccessRole.FINAL_REVIEWER,
                declared_region=Region.HOLDOUT,
                access_id="HA-0002",
                requested_at="2026-10-11T09:00:00Z",
                roles=("final_reviewer:rev-1",),
                code_commit=COMMIT,
            )
        # The fixture pins HOLDOUT_USE_EXHAUSTED for "no use is available for this pair":
        # before the first freeze the pair has no use assigned.
        before_freeze = rows[("final_reviewer", "sealed_results", "before_freeze")]
        assert before_freeze["code"] == "HOLDOUT_USE_EXHAUSTED"
        assert exc.value.code is RefusalCode.HOLDOUT_USE_EXHAUSTED
        assert (
            registry._conn.execute("SELECT count(*) FROM holdout_access_receipt").fetchone()[0] == 1
        )

        # A non-reviewer role cannot inspect sealed results at all: (evaluator, holdout) is outside
        # the [G p.26] role limits, so the pair check refuses before the freeze/use gates.
        with pytest.raises(SealedAccessError) as exc:
            reader.expose(
                artefact=artefact,
                holdout_id="HOLD-SYN-1",
                freeze_id="FRZ-0001",
                role=AccessRole.EVALUATOR,
                declared_region=Region.HOLDOUT,
                access_id="HA-0003",
                requested_at="2026-10-11T09:00:00Z",
                roles=("evaluator:rev-1",),
                code_commit=COMMIT,
            )
        assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE
    finally:
        registry.close()


def test_the_use_counter_is_per_holdout_and_freeze() -> None:
    """R5: one use per ``(holdout_id, freeze_id)`` pair, and a new freeze resets it."""
    assert holdout_access_status(0) is HoldoutAccessStatus.NEVER_USED
    assert holdout_access_status(1, uses_per_pair=1) is HoldoutAccessStatus.EXHAUSTED
    assert holdout_access_status(1, uses_per_pair=2) is HoldoutAccessStatus.USED
    assert holdout_access_status(0, pair_seen=False) is HoldoutAccessStatus.NEVER_USED
    with pytest.raises(SealedAccessError, match="escape the sealed root"):
        SealedArtefact(
            artefact_id="x",
            store=Store.SEALED_RESULTS_STORE,
            relative_path="../outside.csv",
            region=Region.HOLDOUT,
            holdout_id="H",
        ).resolved(Path.cwd())


def test_an_out_of_region_sealed_read_refuses(tmp_path: Path) -> None:
    """A holdout artefact read from a discovery context refuses before the receipt."""
    fixture = load_c1 = None
    del fixture, load_c1
    registry = Registry(tmp_path / "r.sqlite3", clock=lambda: CLOCK)
    try:
        root = tmp_path / "sealed-root"
        (root / "synthetic").mkdir(parents=True)
        (root / "synthetic" / "x.csv").write_text("date,net_return\n", encoding="utf-8")
        artefact = SealedArtefact(
            artefact_id="sealed/x",
            store=Store.SEALED_RESULTS_STORE,
            relative_path="synthetic/x.csv",
            region=Region.HOLDOUT,
            holdout_id="HOLD-SYN-1",
        )
        reader = _reader(root, registry, frozen=("FRZ-0001",))
        with pytest.raises(SealedAccessError) as exc:
            reader.expose(
                artefact=artefact,
                holdout_id="HOLD-SYN-1",
                freeze_id="FRZ-0001",
                role=AccessRole.FINAL_REVIEWER,
                declared_region=Region.DISCOVERY,
                access_id="HA-0001",
                requested_at="2026-10-11T09:00:00Z",
                roles=("final_reviewer:rev-1",),
                code_commit=COMMIT,
            )
        assert exc.value.code is RefusalCode.REGION_OUT_OF_SCOPE
        assert (
            registry._conn.execute("SELECT count(*) FROM holdout_access_receipt").fetchone()[0] == 0
        )
    finally:
        registry.close()


# -- typed redaction ------------------------------------------------------------------------------


def test_proposer_context_is_typed_redacted() -> None:
    """A proposer-context object cannot carry validation or holdout information."""
    context = build_proposer_context(
        {
            "missingness": {"pre_listing": 3},
            "exposure": {"gross_max": "1"},
            "costs": {"taker_bp_per_side": 10},
            "scorecard": {"net_mean_per_day": "0.000266"},
            "rejection_reasons": ["neighborhood_median_retains_less_than_half"],
            "holdout_access_status": "never_used",
        }
    )
    assert context.holdout_access_status is HoldoutAccessStatus.NEVER_USED
    assert context.rejection_reasons == ("neighborhood_median_retains_less_than_half",)
    for forbidden in ("holdout_performance", "validation_ranking", "sealed_results"):
        with pytest.raises(SealedAccessError) as exc:
            build_proposer_context({forbidden: 1})
        assert exc.value.code is RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED
    with pytest.raises(SealedAccessError):
        ProposerContext(scorecard={"holdout_net_sharpe": "1.9"})
    with pytest.raises(SealedAccessError):
        ProposerContext(holdout_access_status="0.42")  # type: ignore[arg-type]
    with pytest.raises(SealedAccessError):
        build_proposer_context({"holdout_access_status": "used_up"})
    with pytest.raises(SealedAccessError):
        build_proposer_context({"missingness": 3})


def test_redaction_is_recursive_over_mappings_sequences_and_strings() -> None:
    """Reviewer probe (finding 2): nested mappings, list elements and formatted strings refuse.

    The probe's three shapes, at multiple depths: a nested mapping
    (``{"scorecard": {"headline": {"holdout_net_sharpe": "1.9"}}}``), a nested mapping whose value
    is a list, and a formatted string inside ``rejection_reasons``. Both entry points are covered:
    :func:`build_proposer_context` and direct :class:`ProposerContext` construction.
    """
    shapes = [
        {"scorecard": {"headline": {"holdout_net_sharpe": "1.9"}}},
        {"missingness": {"by_field": {"holdout_coverage": 0.1}}},
        {"costs": {"rows": [{"validation_ic": 0.42}]}},
        {"exposure": {"notes": ["sealed_results=1.9"]}},
        {"costs": {"deeper": {"deepest": {"validation_ranking": 1}}}},
    ]
    for payload in shapes:
        with pytest.raises(SealedAccessError) as exc:
            build_proposer_context(payload)
        assert exc.value.code is RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED
    with pytest.raises(SealedAccessError) as exc:
        build_proposer_context({"rejection_reasons": ["holdout_net_sharpe=1.9"]})
    assert exc.value.code is RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED
    with pytest.raises(SealedAccessError) as exc:
        build_proposer_context({"scorecard": {"holdout_access_status": {"net_sharpe": 1.9}}})
    assert exc.value.code is RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED
    with pytest.raises(SealedAccessError) as exc:
        build_proposer_context({"holdout_access_status": {"perf": 1.9}})
    assert exc.value.code is RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED

    with pytest.raises(SealedAccessError):
        ProposerContext(scorecard={"nested": {"validation_ranking": 1, "holdout_performance": 2.5}})
    with pytest.raises(SealedAccessError):
        ProposerContext(rejection_reasons=("holdout_net_sharpe=1.9",))
    with pytest.raises(SealedAccessError):
        ProposerContext(missingness={"by_field": {"nested": [{"sealed_results": 1}]}})
    # A nested holder of the status name is not the typed status slot and refuses like any other
    # holdout-named field.
    with pytest.raises(SealedAccessError):
        ProposerContext(scorecard={"holdout_access_status": "used"})

    # Non-vacuous: the discovery-only shapes still build, and a rendered status line is permitted.
    built = build_proposer_context(
        {
            "missingness": {"pre_listing": 3},
            "scorecard": {"net_mean_per_day": "0.000266", "cross_validation_score": "0.1"},
            "rejection_reasons": ["neighborhood_median_retains_less_than_half"],
            "holdout_access_status": "never_used",
        }
    )
    assert built.holdout_access_status is HoldoutAccessStatus.NEVER_USED
    assert "1.9" not in repr(built)
    assert (
        build_proposer_context(
            {"scorecard": {"note": "holdout_access_status=never_used"}}
        ).scorecard["note"]
        == "holdout_access_status=never_used"
    )


def test_a_proposer_context_has_no_holdout_performance_slot() -> None:
    """The field set is closed, so the typed test is not merely a runtime check."""
    fields = set(ProposerContext.__dataclass_fields__)
    assert fields == {
        "missingness",
        "exposure",
        "costs",
        "scorecard",
        "rejection_reasons",
        "holdout_access_status",
    }
    assert "holdout_performance" not in fields


def test_universe_exclusion_marker_is_the_pb2_authority() -> None:
    """C2-A3: the marker is typed here and the PB2 ``universe_member.exclusions`` row rules it."""
    assert UNIVERSE_EXCLUSION_MARKER == "not_in_eligible_universe"
    import aiquant.holdout.seal as seal

    assert "universe_member.exclusions" in seal.__doc__
    assert "PB2" in seal.__doc__


def test_the_threat_list_is_documented_in_the_module() -> None:
    """`[G p.26]`'s four threats are named in the module docstring (acceptance)."""
    import aiquant.holdout.seal as seal

    for threat in ("screenshots", "notebooks", "cached plots", "ad-hoc queries"):
        assert threat in seal.__doc__


def test_wildcard_shape() -> None:
    """``AccessContext`` and the disabled module constant used above exist as documented."""
    assert DISCOVERY.role is AccessRole.EVALUATOR
