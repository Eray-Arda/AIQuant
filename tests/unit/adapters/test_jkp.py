"""JKP adapter: URL construction, availability gate, parsing, refusal paths, acquisition."""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import ModuleType

import httpx
import pytest

from aiquant.adapters.errors import NotPubliclyAvailableError, ParseError, UnitsError
from aiquant.adapters.http import HttpClient
from aiquant.adapters.jkp import (
    JKP_AVAILABILITY_URL,
    JKP_DATA_PAGE_URL,
    JKP_DOCUMENTATION_URL,
    JKP_FACTOR_DETAILS_URL,
    JKP_FACTORS,
    JKP_THEMES,
    acquire_jkp,
    check_availability,
    fetch_jkp_stock_characteristics,
    jkp_file_url,
    parse_jkp_zip,
)
from aiquant.adapters.units import percent_to_decimal
from aiquant.storage.snapshot import SnapshotStore

from .conftest import fixed_now

COMMIT = "0123456789abcdef0123456789abcdef01234567"
S3 = "https://jkpfactors-data.s3.amazonaws.com/public/"


def test_file_url_matches_the_page_script() -> None:
    assert (
        jkp_file_url("usa", "ret_12_1", "monthly", "vw_cap")
        == S3 + "%5Busa%5D_%5Bret_12_1%5D_%5Bmonthly%5D_%5Bvw_cap%5D.zip"
    )


@pytest.mark.parametrize("bad", ["", "US", "us a", "a/b", "a%5D", "a?x=1", "../x"])
def test_file_url_rejects_unsafe_parts(bad: str) -> None:
    with pytest.raises(ValueError, match="must match"):
        jkp_file_url("usa", bad, "monthly", "vw_cap")


def test_names_are_the_exact_ones_requested() -> None:
    assert JKP_THEMES == ("momentum", "low_risk", "value", "profitability", "investment")
    assert {"ret_12_1", "be_me", "ope_be", "at_gr1"} <= set(JKP_FACTORS)


def test_availability_gate(syn: ModuleType) -> None:
    manifest = json.loads(syn.jkp_availability_json())
    check_availability(manifest, "usa", (*JKP_THEMES, *JKP_FACTORS))
    manifest["factors"]["usa"].remove("at_gr1")
    with pytest.raises(NotPubliclyAvailableError, match="at_gr1"):
        check_availability(manifest, "usa", ("at_gr1", "be_me"))
    with pytest.raises(NotPubliclyAvailableError, match="no factor list"):
        check_availability({"factors": {}}, "usa", ("be_me",))
    with pytest.raises(NotPubliclyAvailableError, match="no factor list"):
        check_availability({}, "usa", ("be_me",))


def test_stock_level_data_needs_wrds() -> None:
    with pytest.raises(NotPubliclyAvailableError, match="WRDS"):
        fetch_jkp_stock_characteristics()


def _parse(payload: bytes, name: str, kind: str) -> object:
    return parse_jkp_zip(
        payload, region="usa", name=name, frequency="monthly", weighting="vw_cap", kind=kind
    )


def test_theme_and_factor_parse_as_decimals_never_converted_again(syn: ModuleType) -> None:
    theme = parse_jkp_zip(
        syn.jkp_zip("momentum", "theme"),
        region="usa",
        name="momentum",
        frequency="monthly",
        weighting="vw_cap",
        kind="theme",
    )
    assert theme.values.frame.columns == ["month", "date_orig", "ret", "n_factors"]
    assert theme.values.frame["ret"].to_list() == [0.01, 0.02, 0.03]
    assert theme.values.frame["month"][0] == date(2098, 1, 1)
    assert (theme.first_month, theme.last_month, theme.row_count) == (
        date(2098, 1, 1),
        date(2098, 3, 1),
        3,
    )
    with pytest.raises(UnitsError):
        percent_to_decimal(theme.values)
    factor = parse_jkp_zip(
        syn.jkp_zip("ret_12_1", "factor"),
        region="usa",
        name="ret_12_1",
        frequency="monthly",
        weighting="vw_cap",
        kind="factor",
    )
    assert factor.values.frame.columns == [
        "month",
        "date_orig",
        "ret",
        "direction",
        "n_stocks",
        "n_stocks_min",
    ]
    assert factor.values.frame["n_stocks"].to_list() == [300, 301, 302]
    assert factor.csv_name == "[usa]_[ret_12_1]_[monthly]_[vw_cap].csv"


def test_blank_return_is_null_with_reason_unknown(syn: ModuleType) -> None:
    series = parse_jkp_zip(
        syn.jkp_zip("value", "theme", blank_ret=True),
        region="usa",
        name="value",
        frequency="monthly",
        weighting="vw_cap",
        kind="theme",
    )
    assert series.values.frame["ret"].to_list() == [0.01, None, 0.03]
    assert series.missing.to_dicts() == [
        {"date": "2098-02-27", "column": "ret", "reason": "unknown"}
    ]


def test_mislabelled_file_is_rejected(syn: ModuleType) -> None:
    payload = syn.make_zip(
        "[usa]_[value]_[monthly]_[vw_cap].csv", syn.jkp_csv("value", "theme", label_name="momentum")
    )
    with pytest.raises(ParseError, match="name='momentum'"):
        parse_jkp_zip(
            payload,
            region="usa",
            name="value",
            frequency="monthly",
            weighting="vw_cap",
            kind="theme",
        )


def test_layout_violations_raise(syn: ModuleType, tmp_path: Path) -> None:
    kwargs = {"region": "usa", "name": "value", "frequency": "monthly", "weighting": "vw_cap"}
    good = syn.jkp_csv("value", "theme")
    member = "[usa]_[value]_[monthly]_[vw_cap].csv"
    with pytest.raises(ParseError, match="not a ZIP"):
        parse_jkp_zip(b"nope", kind="theme", **kwargs)
    with pytest.raises(ParseError, match="exactly one member"):
        parse_jkp_zip(syn.make_zip("other.csv", good), kind="theme", **kwargs)
    with pytest.raises(ParseError, match="header"):
        parse_jkp_zip(
            syn.make_zip(member, good.replace("n_factors", "n_fact")), kind="theme", **kwargs
        )
    with pytest.raises(ParseError, match="strictly increasing"):
        parse_jkp_zip(
            syn.make_zip(member, good.replace("2098-02-27", "2098-01-30")), kind="theme", **kwargs
        )
    with pytest.raises(ParseError, match="invalid date"):
        parse_jkp_zip(syn.make_zip(member, good.replace("2098-02-27", "x")), kind="theme", **kwargs)
    with pytest.raises(ParseError, match="non-numeric ret"):
        parse_jkp_zip(syn.make_zip(member, good.replace("0.0200", "abc")), kind="theme", **kwargs)
    with pytest.raises(ParseError, match="non-finite"):
        parse_jkp_zip(syn.make_zip(member, good.replace("0.0200", "nan")), kind="theme", **kwargs)
    with pytest.raises(ParseError, match="no data rows"):
        parse_jkp_zip(syn.make_zip(member, good.splitlines()[0] + "\n"), kind="theme", **kwargs)
    with pytest.raises(ParseError, match="fields, header has"):
        parse_jkp_zip(
            syn.make_zip(member, good.replace("usa,value,monthly,vw_cap,2,", "usa,value,2,")),
            kind="theme",
            **kwargs,
        )
    two = tmp_path / "two.zip"
    with zipfile.ZipFile(two, "w") as archive:
        archive.writestr(member, good)
        archive.writestr("x.txt", "x")
    with pytest.raises(ParseError, match="exactly one member"):
        parse_jkp_zip(two.read_bytes(), kind="theme", **kwargs)


# ------------------------------------------------------------------ acquisition


def _site(syn: ModuleType, *, drop: str | None = None) -> dict[str, bytes]:
    site: dict[str, bytes] = {
        JKP_AVAILABILITY_URL: syn.jkp_availability_json(drop=drop),
        JKP_DATA_PAGE_URL: b"<html>footer: CC BY-NC 4.0</html>",
        JKP_DOCUMENTATION_URL: b"%PDF-synthetic",
        JKP_FACTOR_DETAILS_URL: b"PK-synthetic-xlsx",
    }
    for name in JKP_THEMES:
        site[jkp_file_url("usa", name, "monthly", "vw_cap")] = syn.jkp_zip(name, "theme")
    for name in JKP_FACTORS:
        site[jkp_file_url("usa", name, "monthly", "vw_cap")] = syn.jkp_zip(name, "factor")
    return site


def _handler(site: dict[str, bytes], seen: list[str]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        body = site.get(url)
        return httpx.Response(200, content=body) if body is not None else httpx.Response(404)

    return handler


def test_acquire_jkp_ingests_metadata_and_every_series(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    seen: list[str] = []
    result = acquire_jkp(
        store, make_client(_handler(_site(syn), seen)), adapter_commit=COMMIT, now=fixed_now
    )
    expected = 4 + len(JKP_THEMES) + len(JKP_FACTORS)
    assert len(result.items) == expected == len(store.registry.list_snapshots("jkp"))
    assert seen[0] == JKP_AVAILABILITY_URL
    series = [i for i in result.items if i.series is not None]
    assert len(series) == len(JKP_THEMES) + len(JKP_FACTORS)
    first = series[0]
    assert first.snapshot.row_count == 3
    assert first.snapshot.coverage.startswith("measured after parse: 2098-01..2098-03 monthly")
    assert first.snapshot.schema_version == "jkp-monthly-vw_cap-csv-v1"
    assert first.snapshot.url.startswith(S3)
    for item in result.items:
        assert "CC BY-NC 4.0" in item.snapshot.license_note
        store.verify_snapshot(item.snapshot.snapshot_id)
    assert "betabab_1260d" in result.low_risk_like_names
    assert "low_risk" in result.low_risk_like_names


def test_name_missing_from_availability_aborts_before_downloading_series(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    seen: list[str] = []
    client = make_client(_handler(_site(syn, drop="at_gr1"), seen))
    with pytest.raises(NotPubliclyAvailableError, match="at_gr1"):
        acquire_jkp(store, client, adapter_commit=COMMIT, now=fixed_now)
    assert seen == [JKP_AVAILABILITY_URL]
    assert store.registry.list_snapshots("jkp") == []


def test_invalid_availability_json_raises(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    for body in (b"not json", b"[1, 2]"):
        site = _site(syn)
        site[JKP_AVAILABILITY_URL] = body
        with pytest.raises(ParseError):
            acquire_jkp(
                store, make_client(_handler(site, [])), adapter_commit=COMMIT, now=fixed_now
            )


def test_parse_failure_keeps_downloaded_bytes(
    syn: ModuleType, store: SnapshotStore, make_client: Callable[..., HttpClient]
) -> None:
    site = _site(syn)
    url = jkp_file_url("usa", "momentum", "monthly", "vw_cap")
    site[url] = b"not a zip"
    with pytest.raises(ParseError):
        acquire_jkp(store, make_client(_handler(site, [])), adapter_commit=COMMIT, now=fixed_now)
    kept = [s for s in store.registry.list_snapshots("jkp") if s.url == url]
    assert len(kept) == 1
    assert kept[0].coverage.startswith("PARSE FAILED")
