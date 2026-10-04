"""OSAP adapter: discovery from the data page, parsing, refusal paths, acquisition."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from datetime import date
from types import ModuleType

import httpx
import polars as pl
import pytest

from aiquant.adapters import osap
from aiquant.adapters.errors import (
    DiscoveryError,
    NotPubliclyAvailableError,
    ParseError,
    PinMismatchError,
    UnitsError,
)
from aiquant.adapters.http import HttpClient, RedirectRefusedError
from aiquant.adapters.osap import (
    OSAP_ALLOWED_HOSTS,
    OSAP_DATA_PAGE_URL,
    OSAP_PINS,
    OSAP_SELECTED_SIGNALS,
    OSAP_UNITS_EVIDENCE_URL,
    OsapPin,
    acquire_osap,
    acquire_osap_units_evidence,
    discover_osap_links,
    fetch_osap_crsp_characteristics,
    parse_osap_ls_wide,
    parse_osap_signal_doc,
    scan_osap_ports_full,
)
from aiquant.adapters.units import percent_to_decimal
from aiquant.storage.snapshot import SnapshotStore

from .conftest import fixed_now

COMMIT = "0123456789abcdef0123456789abcdef01234567"
DRIVE = "https://drive.google.com/uc?id="


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _pins(syn: ModuleType, **overrides: bytes) -> Mapping[str, OsapPin]:
    """Pins for the synthetic ids and the bytes the synthetic site serves."""
    contents = {
        "signal_doc": overrides.get("signal_doc", syn.osap_signal_doc_csv().encode()),
        "ls_wide": overrides.get("ls_wide", syn.osap_ls_wide_csv().encode()),
        "ports_full": overrides.get("ports_full", syn.osap_ports_csv().encode()),
    }
    ids = {"signal_doc": "SYNSIGDOC", "ls_wide": "SYNLSWIDE", "ports_full": "SYNPORTS"}
    return {
        key: OsapPin(ids[key], OSAP_PINS[key].file_name, _sha(contents[key])) for key in contents
    }


def test_selected_signals_match_the_synthetic_columns(syn: ModuleType) -> None:
    assert OSAP_SELECTED_SIGNALS == syn.OSAP_SIGNALS


def test_discovery_reads_release_and_drive_links(syn: ModuleType) -> None:
    release, links = discover_osap_links(syn.osap_page_html(), _pins(syn))
    assert release == "2.0.0"
    assert links == {
        "signal_doc": (DRIVE + "SYNSIGDOC", "SignalDoc.csv"),
        "ls_wide": (DRIVE + "SYNLSWIDE", "PredictorLSretWide.csv"),
        "ports_full": (DRIVE + "SYNPORTS", "PredictorPortsFull.csv"),
    }


def test_discovery_refuses_a_release_other_than_the_pinned_one(syn: ModuleType) -> None:
    with pytest.raises(DiscoveryError, match=r"pinned to 2\.0\.0"):
        discover_osap_links(syn.osap_page_html(release="2.1.0"), _pins(syn))


def test_discovery_requires_a_stated_release() -> None:
    with pytest.raises(DiscoveryError, match="does not state"):
        discover_osap_links("<html><body>nothing</body></html>")


def test_discovery_reports_missing_link(syn: ModuleType) -> None:
    with pytest.raises(DiscoveryError, match="no link with text"):
        discover_osap_links(syn.osap_page_html(omit="ls_wide"), _pins(syn))


def test_discovery_rejects_non_drive_links() -> None:
    html = (
        "<p>The current data release is version 2.0.0 (x)</p>"
        '<a href="https://evil.test/file/d/abc/view">Signal Documentation csv file</a>'
    )
    with pytest.raises(DiscoveryError, match="not a Drive file link"):
        discover_osap_links(html)


def test_ls_wide_na_is_null_with_reason_and_percent_converted_once(syn: ModuleType) -> None:
    ls = parse_osap_ls_wide(syn.osap_ls_wide_csv().encode(), OSAP_SELECTED_SIGNALS)
    frame = ls.values.frame
    assert frame["month"].to_list() == [date(2098, 1, 1), date(2098, 2, 1), date(2098, 3, 1)]
    assert frame["date_orig"][0] == date(2098, 1, 30)
    assert frame["Mom12m"].to_list() == [None, 1.5 / 100.0, -2.5 / 100.0]
    assert frame["GP"].to_list() == [0.5 / 100.0] * 3
    assert ls.row_count == 3
    assert ls.n_columns_total == len(OSAP_SELECTED_SIGNALS) + 1
    assert (ls.first_month, ls.last_month) == (date(2098, 1, 1), date(2098, 3, 1))
    assert ls.signal_ranges["Mom12m"] == (date(2098, 2, 1), date(2098, 3, 1))
    assert ls.signal_ranges["GP"] == (date(2098, 1, 1), date(2098, 3, 1))
    # a leading NA run before the signal's first observation is pre_listing (F7)
    assert ls.missing.filter(pl.col("signal") == "Mom12m").to_dicts() == [
        {"date": "2098-01-30", "signal": "Mom12m", "reason": "pre_listing"}
    ]
    assert set(ls.missing["reason"].to_list()) == {"pre_listing"}
    with pytest.raises(UnitsError):
        percent_to_decimal(ls.values)


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        ("date,", "day,", "first column must be 'date'"),
        ("2098-02-27", "2098-01-30", "strictly increasing"),
        ("2098-02-27", "not-a-date", "invalid date"),
        ("1.50", "abc", "non-numeric"),
        ("1.50", "inf", "non-finite"),
    ],
)
def test_ls_wide_layout_violations(syn: ModuleType, old: str, new: str, match: str) -> None:
    text = syn.osap_ls_wide_csv().replace(old, new, 1)
    with pytest.raises(ParseError, match=match):
        parse_osap_ls_wide(text.encode(), OSAP_SELECTED_SIGNALS)


def test_ls_wide_missing_selected_signal_raises(syn: ModuleType) -> None:
    text = syn.osap_ls_wide_csv().replace("Mom12m", "Mom12mX", 1)
    with pytest.raises(ParseError, match="lacks selected signals"):
        parse_osap_ls_wide(text.encode(), OSAP_SELECTED_SIGNALS)


def test_ls_wide_ragged_row_and_empty_file_raise() -> None:
    with pytest.raises(ParseError, match="empty"):
        parse_osap_ls_wide(b"", ("A",))
    with pytest.raises(ParseError, match="2 fields, header has 3"):
        parse_osap_ls_wide(b"date,A,B\n2098-01-30,1.0\n", ("A",))
    with pytest.raises(ParseError, match="no data rows"):
        parse_osap_ls_wide(b"date,A\n", ("A",))


def test_signal_doc_selected_rows_keep_sign_and_weight_conventions(syn: ModuleType) -> None:
    frame = parse_osap_signal_doc(syn.osap_signal_doc_csv().encode(), OSAP_SELECTED_SIGNALS)
    assert frame["Acronym"].to_list() == list(OSAP_SELECTED_SIGNALS)
    assert frame["Sign"].to_list()[:2] == ["1", "-1"]
    assert set(frame["Stock Weight"].to_list()) == {"EW"}
    assert "Portfolio Period" in frame.columns


def test_signal_doc_missing_signal_or_column_raises(syn: ModuleType) -> None:
    text = syn.osap_signal_doc_csv()
    with pytest.raises(ParseError, match="lacks selected signals"):
        parse_osap_signal_doc(text.replace("Mom12m,", "Zzz,", 1).encode(), OSAP_SELECTED_SIGNALS)
    with pytest.raises(ParseError, match="lacks columns"):
        parse_osap_signal_doc(text.replace("Sign,", "Sgn,", 1).encode(), OSAP_SELECTED_SIGNALS)
    with pytest.raises(ParseError, match="duplicate Acronym"):
        parse_osap_signal_doc(
            text.replace("ExtraSignal,", "BM,", 1).encode(), OSAP_SELECTED_SIGNALS
        )


def test_ports_full_scan(syn: ModuleType) -> None:
    summary = scan_osap_ports_full(syn.osap_ports_csv().encode())
    assert (summary.row_count, summary.n_signals) == (4, 2)
    assert (summary.first_date, summary.last_date) == (date(2098, 1, 30), date(2098, 2, 27))
    with pytest.raises(ParseError, match="header"):
        scan_osap_ports_full(b"a,b\n1,2\n")
    with pytest.raises(ParseError, match="no data rows"):
        scan_osap_ports_full(syn.osap_ports_csv().splitlines()[0].encode() + b"\n")


def test_crsp_characteristics_need_wrds_and_raise() -> None:
    with pytest.raises(NotPubliclyAvailableError, match="WRDS"):
        fetch_osap_crsp_characteristics()


# ------------------------------------------------------------------ acquisition


def _site(
    syn: ModuleType, **overrides: tuple[bytes, str | None]
) -> dict[str, tuple[bytes, str | None]]:
    site: dict[str, tuple[bytes, str | None]] = {
        OSAP_DATA_PAGE_URL: (syn.osap_page_html().encode(), None),
        DRIVE + "SYNSIGDOC": (
            syn.osap_signal_doc_csv().encode(),
            'attachment; filename="SignalDoc.csv"',
        ),
        DRIVE + "SYNLSWIDE": (
            syn.osap_ls_wide_csv().encode(),
            'attachment; filename="PredictorLSretWide.csv"',
        ),
        DRIVE + "SYNPORTS": (
            syn.osap_ports_csv().encode(),
            'attachment; filename="PredictorPortsFull.csv"',
        ),
    }
    site.update({k.replace("__", ":"): v for k, v in overrides.items()})
    return site


def _handler(
    site: dict[str, tuple[bytes, str | None]],
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        entry = site.get(str(request.url))
        if entry is None:
            return httpx.Response(404)
        body, disposition = entry
        headers = {"Content-Disposition": disposition} if disposition else {}
        return httpx.Response(200, content=body, headers=headers)

    return handler


def test_acquire_osap_ingests_page_and_three_files(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    result = acquire_osap(
        store,
        make_client(_handler(_site(syn))),
        adapter_commit=COMMIT,
        now=fixed_now,
        pins=_pins(syn),
    )
    names = [i.name for i in result.items]
    assert names == [
        "data.html",
        "SignalDoc.csv",
        "PredictorLSretWide.csv",
        "PredictorPortsFull.csv",
    ]
    assert result.release == "2.0.0"
    by_name = {i.name: i.snapshot for i in result.items}
    assert by_name["PredictorLSretWide.csv"].row_count == 3
    assert by_name["PredictorPortsFull.csv"].row_count == 4
    assert by_name["SignalDoc.csv"].row_count == len(OSAP_SELECTED_SIGNALS) + 1
    assert "2098-01..2098-03 monthly" in by_name["PredictorLSretWide.csv"].coverage
    assert "Mom12m=2098-02..2098-03" in by_name["PredictorLSretWide.csv"].coverage
    assert "openassetpricing==0.0.2" in by_name["SignalDoc.csv"].schema_version
    assert by_name["data.html"].coverage.startswith("not applicable")
    for snap in by_name.values():
        assert snap.provider == "osap"
        assert "GPLv2" in snap.license_note
        store.verify_snapshot(snap.snapshot_id)


def test_drive_html_page_instead_of_data_raises_not_publicly_available(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    html = b"<!DOCTYPE html><html><body>Sign in</body></html>"
    site = _site(syn)
    site[DRIVE + "SYNPORTS"] = (html, 'attachment; filename="PredictorPortsFull.csv"')
    with pytest.raises(NotPubliclyAvailableError, match="HTML page"):
        acquire_osap(
            store,
            make_client(_handler(site)),
            adapter_commit=COMMIT,
            now=fixed_now,
            pins=_pins(syn),
        )


def test_wrong_filename_in_content_disposition_raises(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    site = _site(syn)
    site[DRIVE + "SYNSIGDOC"] = (
        syn.osap_signal_doc_csv().encode(),
        'attachment; filename="Other.csv"',
    )
    with pytest.raises(DiscoveryError, match="different file"):
        acquire_osap(
            store,
            make_client(_handler(site)),
            adapter_commit=COMMIT,
            now=fixed_now,
            pins=_pins(syn),
        )


def test_parse_failure_keeps_downloaded_bytes(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    site = _site(syn)
    bad = syn.osap_ls_wide_csv().replace("Mom12m", "Mom12mX", 1).encode()
    site[DRIVE + "SYNLSWIDE"] = (bad, 'attachment; filename="PredictorLSretWide.csv"')
    with pytest.raises(ParseError):
        acquire_osap(
            store,
            make_client(_handler(site)),
            adapter_commit=COMMIT,
            now=fixed_now,
            pins=_pins(syn, ls_wide=bad),
        )
    kept = [s for s in store.registry.list_snapshots("osap") if s.url.endswith("SYNLSWIDE")]
    assert len(kept) == 1
    assert kept[0].coverage.startswith("PARSE FAILED")


# ------------------------------------------------------------------ pins, hosts, filenames (F6)


def test_real_pins_are_the_release_2_0_0_ids_and_digests() -> None:
    assert {k: (v.file_id, v.file_name) for k, v in OSAP_PINS.items()} == {
        "signal_doc": ("1Sev9s6cPFUGgxp1pFiej0lGzpsMqJCI2", "SignalDoc.csv"),
        "ls_wide": ("10sOryk_ddjkXagaajTKUk1nwJs2ZLRiI", "PredictorLSretWide.csv"),
        "ports_full": ("1g7w-yQ6Cg2qbMEkER9Q3vgns4JszXQo6", "PredictorPortsFull.csv"),
    }
    assert OSAP_PINS["signal_doc"].sha256 == (
        "590a308e40483fa87c0cbb95f73c010d09a61e22a3e2059627d2b3de9b77e0d9"
    )
    assert OSAP_PINS["ls_wide"].sha256 == (
        "79aa0896d79924e1efa83f9afe51a3b4ce94137adfd2c5c3fd2d5d350532ee18"
    )
    assert OSAP_PINS["ports_full"].sha256 == (
        "6cdaf0ff051222b813e6f8404d7a30b94e146b421625f202bd04473fe97a1817"
    )
    assert osap.OSAP_RELEASE == "2.0.0"


def test_allowed_hosts_are_the_observed_ones() -> None:
    assert {
        "www.openassetpricing.com",
        "drive.google.com",
        "drive.usercontent.google.com",
    } == OSAP_ALLOWED_HOSTS


def test_discovery_refuses_a_drive_id_that_is_not_the_pinned_one(syn: ModuleType) -> None:
    with pytest.raises(PinMismatchError, match="adapter pins"):
        discover_osap_links(syn.osap_page_html())  # default = the real release-2.0.0 pins
    changed = {**_pins(syn), "ls_wide": OsapPin("OTHERID", "PredictorLSretWide.csv", "0" * 64)}
    with pytest.raises(PinMismatchError, match="'ls_wide'"):
        discover_osap_links(syn.osap_page_html(), changed)


def test_downloaded_bytes_with_a_different_sha256_are_refused_but_kept(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    pins = _pins(syn)
    site = _site(syn)
    tampered = syn.osap_ports_csv().replace("1.25", "1.26").encode()
    site[DRIVE + "SYNPORTS"] = (tampered, 'attachment; filename="PredictorPortsFull.csv"')
    with pytest.raises(PinMismatchError, match="differs from the pinned"):
        acquire_osap(
            store, make_client(_handler(site)), adapter_commit=COMMIT, now=fixed_now, pins=pins
        )
    kept = [s for s in store.registry.list_snapshots("osap") if s.url.endswith("SYNPORTS")]
    assert len(kept) == 1
    assert kept[0].coverage.startswith("PIN MISMATCH")
    assert _sha(tampered) in kept[0].coverage
    assert store.snapshot_path(kept[0].snapshot_id).read_bytes() == tampered


@pytest.mark.parametrize(
    "disposition",
    [
        None,
        "attachment",
        'attachment; filename="SignalDoc.csv.exe"',
        'attachment; filename="xSignalDoc.csv"',
        'attachment; filename="Other.csv; SignalDoc.csv"',
        'attachment; filename="signaldoc.csv"',
        'attachment; filename="../SignalDoc.csv"',
    ],
)
def test_content_disposition_must_name_exactly_the_expected_file(
    syn: ModuleType,
    store: SnapshotStore,
    make_client: Callable[..., HttpClient],
    disposition: str | None,
) -> None:
    site = _site(syn)
    site[DRIVE + "SYNSIGDOC"] = (syn.osap_signal_doc_csv().encode(), disposition)
    with pytest.raises(DiscoveryError, match="different file"):
        acquire_osap(
            store,
            make_client(_handler(site)),
            adapter_commit=COMMIT,
            now=fixed_now,
            pins=_pins(syn),
        )


@pytest.mark.parametrize(
    "disposition",
    [
        'attachment; filename="SignalDoc.csv"',
        "attachment; filename=SignalDoc.csv",
        "attachment; filename*=UTF-8''SignalDoc.csv",
        "attachment; filename=\"SignalDoc.csv\"; filename*=UTF-8''SignalDoc.csv",
    ],
)
def test_exact_content_disposition_forms_are_accepted(
    syn: ModuleType,
    store: SnapshotStore,
    make_client: Callable[..., HttpClient],
    disposition: str,
) -> None:
    site = _site(syn)
    site[DRIVE + "SYNSIGDOC"] = (syn.osap_signal_doc_csv().encode(), disposition)
    result = acquire_osap(
        store,
        make_client(_handler(site)),
        adapter_commit=COMMIT,
        now=fixed_now,
        pins=_pins(syn),
    )
    assert result.release == "2.0.0"


def _redirecting_handler(
    site: dict[str, tuple[bytes, str | None]], via: str
) -> Callable[[httpx.Request], httpx.Response]:
    """Drive-like: ``drive.google.com/uc?id=X`` answers 303 to ``via + X``."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.startswith(DRIVE):
            return httpx.Response(303, headers={"Location": via + url[len(DRIVE) :]})
        key = DRIVE + url.rsplit("id=", 1)[-1] if "id=" in url else url
        entry = site.get(key)
        if entry is None:
            return httpx.Response(404)
        body, disposition = entry
        headers = {"Content-Disposition": disposition} if disposition else {}
        headers["ETag"] = '"e-1"'
        headers["Last-Modified"] = "Tue, 21 Oct 2025 12:11:20 GMT"
        return httpx.Response(200, content=body, headers=headers)

    return handler


def test_drive_redirect_to_usercontent_is_followed_and_recorded(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    via = "https://drive.usercontent.google.com/download?id="
    result = acquire_osap(
        store,
        make_client(_redirecting_handler(_site(syn), via)),
        adapter_commit=COMMIT,
        now=fixed_now,
        pins=_pins(syn),
    )
    by_name = {i.name: i.snapshot for i in result.items}
    for name in ("SignalDoc.csv", "PredictorLSretWide.csv", "PredictorPortsFull.csv"):
        coverage = by_name[name].coverage
        assert "final_url=https://drive.usercontent.google.com/download" in coverage
        assert 'etag="e-1"' in coverage
        assert "last_modified=Tue, 21 Oct 2025 12:11:20 GMT" in coverage
    assert "final_url=https://www.openassetpricing.com/data/" in by_name["data.html"].coverage


def test_drive_redirect_to_a_foreign_host_is_refused(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    with pytest.raises(RedirectRefusedError, match="allow-list"):
        acquire_osap(
            store,
            make_client(_redirecting_handler(_site(syn), "https://evil.test/download?id=")),
            adapter_commit=COMMIT,
            now=fixed_now,
            pins=_pins(syn),
        )
    # the page was kept; no Drive file was ingested
    assert [s.url for s in store.registry.list_snapshots("osap")] == [OSAP_DATA_PAGE_URL]


def test_coverage_notes_state_units_percent_with_primary_evidence(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    result = acquire_osap(
        store,
        make_client(_handler(_site(syn))),
        adapter_commit=COMMIT,
        now=fixed_now,
        pins=_pins(syn),
    )
    by_name = {i.name: i.snapshot for i in result.items}
    for name in ("PredictorLSretWide.csv", "PredictorPortsFull.csv"):
        coverage = by_name[name].coverage
        assert "units percent" in coverage
        assert "11_ProcessCRSP.R" in coverage
        assert osap.OSAP_UNITS_EVIDENCE_COMMIT in coverage
        assert "inferred" not in coverage
        assert "to be confirmed" not in coverage
    assert "unit=percent" in by_name["PredictorPortsFull.csv"].coverage
    assert "final_url=" in by_name["PredictorLSretWide.csv"].coverage


# ------------------------------------------------------------------ missing-value reasons (F7)


def _ls_csv(rows: list[tuple[str, str, str]]) -> bytes:
    lines = ["date,Mom12m,Mom6m"]
    lines.extend(f"{day},{a},{b}" for day, a, b in rows)
    return ("\n".join(lines) + "\n").encode()


def test_leading_na_run_is_pre_listing_and_every_other_na_is_unknown() -> None:
    content = _ls_csv(
        [
            ("2098-01-30", "NA", "NA"),
            ("2098-02-27", "NA", "1.0"),
            ("2098-03-31", "2.0", "NA"),  # Mom12m starts; Mom6m has an interior NA
            ("2098-04-30", "NA", "3.0"),  # Mom12m interior NA
            ("2098-05-29", "4.0", "NA"),  # Mom6m trailing NA
            ("2098-06-30", "5.0", "NA"),
        ]
    )
    ls = parse_osap_ls_wide(content, ("Mom12m", "Mom6m"))
    reasons = {(r["date"], r["signal"]): r["reason"] for r in ls.missing.to_dicts()}
    assert reasons == {
        ("2098-01-30", "Mom12m"): "pre_listing",
        ("2098-02-27", "Mom12m"): "pre_listing",
        ("2098-04-30", "Mom12m"): "unknown",
        ("2098-01-30", "Mom6m"): "pre_listing",
        ("2098-03-31", "Mom6m"): "unknown",
        ("2098-05-29", "Mom6m"): "unknown",
        ("2098-06-30", "Mom6m"): "unknown",
    }
    assert ls.values.frame["Mom12m"].to_list()[:2] == [None, None]  # never zero


def test_a_signal_with_no_observation_at_all_is_unknown_not_pre_listing() -> None:
    ls = parse_osap_ls_wide(
        _ls_csv([("2098-01-30", "NA", "1.0"), ("2098-02-27", "NA", "2.0")]), ("Mom12m", "Mom6m")
    )
    assert set(ls.missing["reason"].to_list()) == {"unknown"}
    assert ls.signal_ranges["Mom12m"] is None


# ------------------------------------------------------------------ text errors (F6e)


def test_invalid_utf8_and_oversize_csv_fields_become_parse_errors(syn: ModuleType) -> None:
    with pytest.raises(ParseError, match="UTF-8"):
        parse_osap_ls_wide(b"date,Mom12m\n2098-01-30,\xff\xfe\n", ("Mom12m",))
    with pytest.raises(ParseError, match="UTF-8"):
        parse_osap_signal_doc(b"Acronym,\xff\n", ("Mom12m",))
    with pytest.raises(ParseError, match="UTF-8"):
        scan_osap_ports_full(b"signalname,\xff\n")
    huge = b"date,Mom12m\n2098-01-30," + b"1" * 200_000 + b"\n"
    with pytest.raises(ParseError, match="malformed CSV"):
        parse_osap_ls_wide(huge, ("Mom12m",))
    with pytest.raises(ParseError, match="malformed CSV"):
        scan_osap_ports_full(b"signalname,port,date,ret,signallag,Nlong,Nshort\n" + b"x" * 200_000)


# ------------------------------------------------------------------ units evidence document


def test_units_evidence_url_is_pinned_to_a_commit_on_the_raw_host() -> None:
    assert OSAP_UNITS_EVIDENCE_URL == (
        "https://raw.githubusercontent.com/OpenSourceAP/CrossSection/"
        "8db892442c2c3a3779b0f1eac4370d3655be15a1/Portfolios/Code/11_ProcessCRSP.R"
    )


def test_units_evidence_is_snapshotted_as_osap_document(
    store: SnapshotStore,
    make_client: Callable[..., HttpClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = b"# convert ret to pct\nret = 100*ret\n"
    monkeypatch.setattr(osap, "OSAP_UNITS_EVIDENCE_SHA256", _sha(body))

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == OSAP_UNITS_EVIDENCE_URL
        return httpx.Response(200, content=body, headers={"ETag": '"abc"'})

    item = acquire_osap_units_evidence(
        store, make_client(handler), adapter_commit=COMMIT, now=fixed_now
    )
    assert item.name == "11_ProcessCRSP.R"
    snap = item.snapshot
    assert snap.provider == "osap"
    assert snap.url == OSAP_UNITS_EVIDENCE_URL
    assert snap.row_count is None
    assert "8db892442c2c3a3779b0f1eac4370d3655be15a1" in snap.coverage
    assert "ret = 100*ret" in snap.coverage
    assert 'etag="abc"' in snap.coverage
    store.verify_snapshot(snap.snapshot_id)


def test_units_evidence_with_a_different_digest_is_refused_but_kept(
    store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    body = b"something else\n"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    with pytest.raises(PinMismatchError):
        acquire_osap_units_evidence(
            store, make_client(handler), adapter_commit=COMMIT, now=fixed_now
        )
    kept = store.registry.list_snapshots("osap")
    assert len(kept) == 1
    assert kept[0].coverage.startswith("PIN MISMATCH")
