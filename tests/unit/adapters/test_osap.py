"""OSAP adapter: discovery from the data page, parsing, refusal paths, acquisition."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from types import ModuleType

import httpx
import polars as pl
import pytest

from aiquant.adapters.errors import (
    DiscoveryError,
    NotPubliclyAvailableError,
    ParseError,
    UnitsError,
)
from aiquant.adapters.http import HttpClient
from aiquant.adapters.osap import (
    OSAP_DATA_PAGE_URL,
    OSAP_SELECTED_SIGNALS,
    acquire_osap,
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


def test_selected_signals_match_the_synthetic_columns(syn: ModuleType) -> None:
    assert OSAP_SELECTED_SIGNALS == syn.OSAP_SIGNALS


def test_discovery_reads_release_and_drive_links(syn: ModuleType) -> None:
    release, links = discover_osap_links(syn.osap_page_html())
    assert release == "2.0.0"
    assert links == {
        "signal_doc": (DRIVE + "SYNSIGDOC", "SignalDoc.csv"),
        "ls_wide": (DRIVE + "SYNLSWIDE", "PredictorLSretWide.csv"),
        "ports_full": (DRIVE + "SYNPORTS", "PredictorPortsFull.csv"),
    }


def test_discovery_refuses_a_release_other_than_the_pinned_one(syn: ModuleType) -> None:
    with pytest.raises(DiscoveryError, match=r"pinned to 2\.0\.0"):
        discover_osap_links(syn.osap_page_html(release="2.1.0"))


def test_discovery_requires_a_stated_release() -> None:
    with pytest.raises(DiscoveryError, match="does not state"):
        discover_osap_links("<html><body>nothing</body></html>")


def test_discovery_reports_missing_link(syn: ModuleType) -> None:
    with pytest.raises(DiscoveryError, match="no link with text"):
        discover_osap_links(syn.osap_page_html(omit="ls_wide"))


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
    assert ls.missing.filter(pl.col("signal") == "Mom12m").to_dicts() == [
        {"date": "2098-01-30", "signal": "Mom12m", "reason": "unknown"}
    ]
    assert set(ls.missing["reason"].to_list()) == {"unknown"}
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
        store, make_client(_handler(_site(syn))), adapter_commit=COMMIT, now=fixed_now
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
        acquire_osap(store, make_client(_handler(site)), adapter_commit=COMMIT, now=fixed_now)


def test_wrong_filename_in_content_disposition_raises(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    site = _site(syn)
    site[DRIVE + "SYNSIGDOC"] = (
        syn.osap_signal_doc_csv().encode(),
        'attachment; filename="Other.csv"',
    )
    with pytest.raises(DiscoveryError, match="different file"):
        acquire_osap(store, make_client(_handler(site)), adapter_commit=COMMIT, now=fixed_now)


def test_parse_failure_keeps_downloaded_bytes(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    site = _site(syn)
    bad = syn.osap_ls_wide_csv().replace("Mom12m", "Mom12mX", 1).encode()
    site[DRIVE + "SYNLSWIDE"] = (bad, 'attachment; filename="PredictorLSretWide.csv"')
    with pytest.raises(ParseError):
        acquire_osap(store, make_client(_handler(site)), adapter_commit=COMMIT, now=fixed_now)
    kept = [s for s in store.registry.list_snapshots("osap") if s.url.endswith("SYNLSWIDE")]
    assert len(kept) == 1
    assert kept[0].coverage.startswith("PARSE FAILED")
