"""French acquisition end to end on a fake transport: snapshots, discovery, frozen hashes."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import httpx
import pytest

from aiquant.adapters.errors import DiscoveryError, ParseError
from aiquant.adapters.french import (
    DATA_LIBRARY_URL,
    FRENCH_BASE_URL,
    FRENCH_FILES,
    FRENCH_LICENSE_NOTE,
    acquire_french,
    discover_detail_urls,
    extract_library_notes,
    html_to_text,
)
from aiquant.adapters.http import HttpClient
from aiquant.registry.sqlite_events import SourceSnapshot
from aiquant.storage.snapshot import SnapshotStore

from .conftest import fixed_now

COMMIT = "0123456789abcdef0123456789abcdef01234567"
ZIP_NAMES = tuple(spec.zip_name for spec in FRENCH_FILES)

FROZEN_SHA256 = {
    "SYN_Momentum.zip": "717831c9fe22cb900dd40cefd041e6bfa5fdd541a71b5e5a9c5d4f8c31314252",
    "SYN_SixPortfolios.zip": "c531a189c2b74db1aecbc60e05c1852f63c2045bdacf4a2d4e2c302652d89f05",
    "SYN_ThreeFactors.zip": "13390c9fb4b0dd3eac87bc7bc7078e80f6f5c22e285c1ceddff2707f4f777bd6",
}


def _csv_for(syn: ModuleType, zip_name: str) -> str:
    return {
        "F-F_Momentum_Factor_CSV.zip": syn.momentum_csv(),
        "F-F_Research_Data_Factors_CSV.zip": syn.three_factor_csv(),
        "F-F_Research_Data_5_Factors_2x3_CSV.zip": syn.five_factor_csv(),
        "6_Portfolios_ME_Prior_12_2_CSV.zip": syn.six_portfolio_csv(),
    }[zip_name]


def _site(syn: ModuleType, *, overrides: dict[str, bytes] | None = None) -> dict[str, bytes]:
    """URL -> body for a complete synthetic French site."""
    site: dict[str, bytes] = {DATA_LIBRARY_URL: syn.library_html().encode()}
    for spec in FRENCH_FILES:
        site[spec.url] = syn.make_zip(spec.csv_name, _csv_for(syn, spec.zip_name))
    for zip_name, detail in syn._DETAIL_PATHS.items():
        site[FRENCH_BASE_URL + detail] = syn.detail_html(zip_name).encode()
    site.update(overrides or {})
    return site


def _handler(site: dict[str, bytes], seen: list[str]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        if url in site:
            return httpx.Response(200, content=site[url])
        return httpx.Response(404)

    return handler


# ------------------------------------------------------------------ discovery


def test_detail_urls_are_discovered_from_the_page(syn: ModuleType) -> None:
    urls = discover_detail_urls(syn.library_html(), ZIP_NAMES)
    assert urls == {
        "F-F_Momentum_Factor_CSV.zip": FRENCH_BASE_URL + "Data_Library/det_mom_factor.html",
        "F-F_Research_Data_Factors_CSV.zip": FRENCH_BASE_URL + "Data_Library/f-f_factors.html",
        "F-F_Research_Data_5_Factors_2x3_CSV.zip": FRENCH_BASE_URL
        + "Data_Library/f-f_5_factors_2x3.html",
        "6_Portfolios_ME_Prior_12_2_CSV.zip": FRENCH_BASE_URL
        + "Data_Library/det_6_port_form_sz_pr_12_2.html",
    }


def test_missing_details_link_raises_discovery_error(syn: ModuleType) -> None:
    html = syn.library_html(omit_details_for="F-F_Momentum_Factor_CSV.zip")
    with pytest.raises(DiscoveryError, match="no Details link"):
        discover_detail_urls(html, ZIP_NAMES)


def test_missing_zip_link_raises_discovery_error(syn: ModuleType) -> None:
    html = syn.library_html(omit_zip="F-F_Momentum_Factor_CSV.zip")
    with pytest.raises(DiscoveryError, match="link not found"):
        discover_detail_urls(html, ZIP_NAMES)


@pytest.mark.parametrize(
    "href", ["https://evil.test/x.html", "Data_Library/../../x.html", "other/x.html"]
)
def test_hostile_details_link_is_rejected(href: str) -> None:
    html = (
        '<a href="ftp/F-F_Momentum_Factor_CSV.zip">CSV</a>'
        f'<a href="{href}"><font>Details</font></a><br />'
    )
    with pytest.raises(DiscoveryError, match="unexpected Details link"):
        discover_detail_urls(html, ("F-F_Momentum_Factor_CSV.zip",))


def test_library_notes_are_extracted_across_tags_and_line_breaks(syn: ModuleType) -> None:
    notes = extract_library_notes(syn.library_html())
    assert notes.missing_codes == (-99.99, -999.0)
    assert any("FIZ" in s for s in notes.fiz_ciz_sentences)
    assert any("Historical returns can change" in s for s in notes.revision_sentences)
    assert "color:red" not in html_to_text(syn.library_html())  # style content is not text


# ------------------------------------------------------------------ acquisition


def test_acquires_exactly_the_four_zips_and_detail_pages(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    seen: list[str] = []
    client = make_client(_handler(_site(syn), seen))
    result = acquire_french(store, client, adapter_commit=COMMIT, now=fixed_now)

    zip_urls = [u for u in seen if u.endswith(".zip")]
    assert zip_urls == [FRENCH_BASE_URL + "ftp/" + name for name in ZIP_NAMES]
    assert seen[0] == DATA_LIBRARY_URL
    assert len(seen) == 1 + 4 + 4
    snapshots = store.registry.list_snapshots("french")
    assert len(snapshots) == 9
    assert {i.name for i in result.items if i.kind == "zip"} == set(ZIP_NAMES)
    html_names = {i.name for i in result.items if i.kind == "html"}
    assert {"data_library.html", "det_mom_factor.html", "f-f_5_factors_2x3.html"} <= html_names


def test_zip_snapshot_contents_and_provenance(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    site = _site(syn)
    client = make_client(_handler(site, []))
    result = acquire_french(store, client, adapter_commit=COMMIT, now=fixed_now)
    for item in result.items:
        snap: SourceSnapshot = item.snapshot
        assert snap.provider == "french"
        assert snap.adapter_commit == COMMIT
        assert snap.license_note == FRENCH_LICENSE_NOTE
        assert snap.fetched_at == "2026-10-04T12:00:00.000000Z"
        stored = store.snapshot_path(snap.snapshot_id).read_bytes()
        assert hashlib.sha256(stored).hexdigest() == snap.sha256
        assert snap.sha256 == hashlib.sha256(site[snap.url]).hexdigest()
        store.verify_snapshot(snap.snapshot_id)
    mom = next(i for i in result.items if i.name == "F-F_Momentum_Factor_CSV.zip")
    assert mom.parsed is not None
    assert mom.snapshot.row_count == mom.parsed.row_count == 6  # explicit, multi-block aware
    assert mom.snapshot.coverage.startswith("measured after parse: 2098-01..2098-05 monthly")
    assert "release 209901 CRSP database" in mom.snapshot.coverage
    assert mom.snapshot.schema_version == "french-csv-blocks-v1"
    six = next(i for i in result.items if i.name == "6_Portfolios_ME_Prior_12_2_CSV.zip")
    assert six.snapshot.row_count == 26
    assert "LAYOUT ANOMALY" in six.snapshot.coverage
    page = next(i for i in result.items if i.name == "data_library.html")
    assert page.snapshot.row_count is None
    assert page.snapshot.coverage.startswith("not applicable")


def test_second_run_is_idempotent_and_changed_bytes_are_a_new_snapshot(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    client = make_client(_handler(_site(syn), []))
    first = acquire_french(store, client, adapter_commit=COMMIT, now=fixed_now)
    again = acquire_french(store, client, adapter_commit=COMMIT, now=fixed_now)
    assert [i.snapshot.snapshot_id for i in first.items] == [
        i.snapshot.snapshot_id for i in again.items
    ]
    assert len(store.registry.list_snapshots("french")) == 9

    revised = syn.momentum_csv().replace("209804,   3.00", "209804,   3.01")
    spec = FRENCH_FILES[0]
    overrides = {spec.url: syn.make_zip(spec.csv_name, revised)}
    client2 = make_client(_handler(_site(syn, overrides=overrides), []))
    third = acquire_french(store, client2, adapter_commit=COMMIT, now=fixed_now)
    old_mom = next(i for i in first.items if i.name == spec.zip_name).snapshot.snapshot_id
    new_mom = next(i for i in third.items if i.name == spec.zip_name).snapshot.snapshot_id
    assert old_mom != new_mom  # a refreshed vendor file never overwrites the old evidence
    store.verify_snapshot(old_mom)
    assert len(store.registry.list_snapshots("french")) == 10


def test_parse_failure_still_preserves_the_raw_bytes(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    spec = FRENCH_FILES[0]
    broken = syn.make_zip(spec.csv_name, syn.momentum_csv().replace("Copyright", "Nothing"))
    client = make_client(_handler(_site(syn, overrides={spec.url: broken}), []))
    with pytest.raises(ParseError, match="Copyright"):
        acquire_french(store, client, adapter_commit=COMMIT, now=fixed_now)
    kept = [s for s in store.registry.list_snapshots("french") if s.url == spec.url]
    assert len(kept) == 1
    assert kept[0].coverage.startswith("PARSE FAILED")
    assert kept[0].row_count is None
    assert store.snapshot_path(kept[0].snapshot_id).read_bytes() == broken


def test_missing_library_page_aborts_before_any_download(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    site = _site(syn)
    del site[DATA_LIBRARY_URL]
    seen: list[str] = []
    client = make_client(_handler(site, seen))
    with pytest.raises(Exception, match="404"):
        acquire_french(store, client, adapter_commit=COMMIT, now=fixed_now)
    assert seen == [DATA_LIBRARY_URL]
    assert store.registry.list_snapshots("french") == []


# ------------------------------------------------------------------ frozen synthetic hashes


def test_synthetic_zip_hash_is_frozen(syn: ModuleType, synthetic_dir: Path) -> None:
    for name, payload in syn.committed_zips().items():
        committed = (synthetic_dir / name).read_bytes()
        assert committed == payload  # the committed file equals the deterministic builder output
        assert hashlib.sha256(committed).hexdigest() == FROZEN_SHA256[name]


def test_frozen_zip_snapshot_id_is_stable(
    syn: ModuleType, synthetic_dir: Path, store: SnapshotStore
) -> None:
    payload = (synthetic_dir / "SYN_Momentum.zip").read_bytes()
    snap = store.ingest_file(
        "french",
        payload,
        url="https://example.test/SYN_Momentum.zip",
        fetched_at_utc=fixed_now(),
        schema_version="french-csv-blocks-v1",
        license_note="synthetic",
        adapter_commit=COMMIT,
        coverage_note="synthetic",
        original_filename="SYN_Momentum.zip",
        row_count=6,
    )
    assert snap.snapshot_id == "french-" + FROZEN_SHA256["SYN_Momentum.zip"][:16]
