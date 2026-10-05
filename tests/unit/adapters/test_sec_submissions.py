"""WP8 SEC submissions adapter (D57): offline (``httpx.MockTransport``), fictional issuers only.

No network. The User-Agent is a fictional marker; the tests assert it never reaches a log record, an
index, a manifest, a registry row or a raw snapshot.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import httpx
import polars as pl
import pytest

from aiquant.adapters import sec_submissions
from aiquant.adapters.errors import ParseError
from aiquant.adapters.sec_edgar import open_sec_session
from aiquant.adapters.sec_submissions import (
    INDEX_SCHEMA,
    FetchIndex,
    FetchRecord,
    fetch_submissions,
    load_profiles,
    parse_company_profile,
)
from aiquant.equity.security_types import AnnualFiling, classify_security_type
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.errors import ChecksumMismatchError
from aiquant.storage.snapshot import SnapshotStore

from .conftest import FakeClock, fixed_now
from .test_sec_support import (
    COMMIT,
    GUIDANCE_FINAL_URL,
    GUIDANCE_URL,
    REPO_ROOT,
    UA_EMAIL_PART,
    UA_MARKER,
    guidance_html,
)

HOST = "https://data.sec.gov/submissions"


def main_json(
    cik: int,
    *,
    sic: str | None = "3990",
    state: str | None = "DE",
    forms: tuple[tuple[str, str], ...] = (("10-K", "2023-02-20"), ("8-K", "2023-03-01")),
    shards: tuple[str, ...] = (),
    business: str | None = None,
) -> bytes:
    cik10 = f"{cik:010d}"
    recent = {
        "accessionNumber": [f"{cik:010d}-23-{i:06d}" for i in range(len(forms))],
        "filingDate": [f for _, f in forms],
        "reportDate": ["" for _ in forms],
        "acceptanceDateTime": [f"{f}T13:15:00.000Z" for _, f in forms],
        "form": [x for x, _ in forms],
    }
    doc: dict[str, object] = {
        "cik": cik10,
        "name": "Fictional Widgets Corp",
        "sic": sic,
        "stateOfIncorporation": state,
        "filings": {
            "recent": recent,
            "files": [
                {
                    "name": name,
                    "filingCount": 1,
                    "filingFrom": "2010-01-01",
                    "filingTo": "2019-01-01",
                }
                for name in shards
            ],
        },
    }
    if business is not None:
        doc["addresses"] = {
            "mailing": {"stateOrCountry": "ZZ"},  # the mailing address is never used (D62)
            "business": {"street1": "1 Fictional Way", "stateOrCountry": business},
        }
    return json.dumps(doc).encode()


def shard_json(cik: int, forms: tuple[tuple[str, str], ...]) -> bytes:
    return json.dumps(
        {
            "accessionNumber": [f"{cik:010d}-10-{i:06d}" for i in range(len(forms))],
            "filingDate": [f for _, f in forms],
            "reportDate": ["" for _ in forms],
            "acceptanceDateTime": [f"{f}T13:15:00.000Z" for _, f in forms],
            "form": [x for x, _ in forms],
        }
    ).encode()


class Server:
    """Recording fake of the SEC hosts; ``routes`` maps a URL to (status, body) or a list."""

    def __init__(self, routes: dict[str, tuple[int, bytes] | list[tuple[int, bytes]]]) -> None:
        self.routes = routes
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        if url == GUIDANCE_URL:
            return httpx.Response(301, headers={"location": GUIDANCE_FINAL_URL})
        if url == GUIDANCE_FINAL_URL:
            return httpx.Response(200, content=guidance_html())
        entry = self.routes.get(url, (404, b"not found"))
        if isinstance(entry, list):
            entry = entry.pop(0) if len(entry) > 1 else entry[0]
        status, body = entry
        return httpx.Response(status, content=body)

    @property
    def urls(self) -> list[str]:
        return [str(c.url) for c in self.calls]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SnapshotStore]:
    registry = Registry(tmp_path / "registry.sqlite")
    yield SnapshotStore(registry, tmp_path / "raw")
    registry.close()


def session_for(store: SnapshotStore, server: Server, clock: FakeClock):  # type: ignore[no-untyped-def]
    return open_sec_session(
        store,
        UA_MARKER,
        adapter_commit=COMMIT,
        transport=httpx.MockTransport(server),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=fixed_now,
    )


# ----------------------------------------------------------------------------- parsing
def test_parse_profile_merges_shards_and_keeps_only_annual_forms() -> None:
    shard_name = "CIK0000000101-submissions-001.json"
    main = main_json(
        101,
        forms=(("10-K", "2023-02-20"), ("10-K/A", "2023-05-01"), ("10-Q", "2023-05-02")),
        shards=(shard_name,),
    )
    shard = shard_json(
        101, (("20-F", "2012-03-01"), ("10-K405", "2011-03-01"), ("8-K", "2012-01-01"))
    )
    profile = parse_company_profile(main, [shard], cik=101)
    assert profile.sic == "3990"
    assert profile.state_of_incorporation == "DE"
    assert profile.annual_filings == (
        AnnualFiling(date(2011, 3, 1), "10-K"),
        AnnualFiling(date(2012, 3, 1), "foreign"),
        AnnualFiling(date(2023, 2, 20), "10-K"),
    )
    # the dated history drives the classification
    assert classify_security_type(101, profile, date(2012, 6, 30)).code == "security_type_foreign"
    assert classify_security_type(101, profile, date(2024, 2, 29)).code is None


def test_parse_profile_blank_fields_are_none() -> None:
    profile = parse_company_profile(main_json(7, sic="  ", state=None), [], cik=7)
    assert profile.sic is None
    assert profile.state_of_incorporation is None


def test_parse_profile_reads_the_business_address_not_the_mailing_one_d62() -> None:
    profile = parse_company_profile(main_json(7, state=None, business="D0"), [], cik=7)
    assert profile.business_state_or_country == "D0"
    decision = classify_security_type(7, profile, date(2024, 2, 29))
    assert (decision.code, decision.basis) == (
        "security_type_foreign",
        "business_address_fallback",
    )
    us = parse_company_profile(main_json(7, state=None, business="PR"), [], cik=7)
    assert classify_security_type(7, us, date(2024, 2, 29)).code is None


def test_parse_profile_missing_address_is_none_never_a_default() -> None:
    plain = parse_company_profile(main_json(7, state=None), [], cik=7)  # no addresses block
    assert plain.business_state_or_country is None
    assert classify_security_type(7, plain, date(2024, 2, 29)).code == "security_type_unresolved"
    for addresses in (
        None,
        {},
        {"business": None},
        {"business": {"stateOrCountry": None}},
        {"business": {"stateOrCountry": "  "}},
    ):
        doc = json.loads(main_json(7))
        doc["addresses"] = addresses
        profile = parse_company_profile(json.dumps(doc).encode(), [], cik=7)
        assert profile.business_state_or_country is None, addresses


def test_parse_profile_rejects_malformed_address_blocks() -> None:
    for addresses in ("CA", ["CA"], {"business": "CA"}, {"business": {"stateOrCountry": 5}}):
        doc = json.loads(main_json(7))
        doc["addresses"] = addresses
        with pytest.raises(ParseError):
            parse_company_profile(json.dumps(doc).encode(), [], cik=7)


def test_parse_profile_rejects_other_cik_bad_json_and_bad_field_types() -> None:
    with pytest.raises(ParseError):
        parse_company_profile(main_json(7), [], cik=8)
    with pytest.raises(ParseError):
        parse_company_profile(b"not json", [], cik=7)
    doc = json.loads(main_json(7))
    doc["sic"] = 3990  # a number, not the documented string
    with pytest.raises(ParseError, match="string"):
        parse_company_profile(json.dumps(doc).encode(), [], cik=7)
    with pytest.raises(ParseError):
        parse_company_profile(main_json(7), [b"{}"], cik=7)


def test_parse_profile_conflicting_duplicate_accession_across_files() -> None:
    main = main_json(
        9, forms=(("10-K", "2023-02-20"),), shards=("CIK0000000009-submissions-001.json",)
    )
    clash = json.dumps(
        {
            "accessionNumber": ["0000000009-23-000000"],
            "filingDate": ["2023-02-21"],
            "reportDate": [""],
            "acceptanceDateTime": ["2023-02-21T13:15:00.000Z"],
            "form": ["10-K"],
        }
    ).encode()
    with pytest.raises(ParseError, match="conflicting"):
        parse_company_profile(main, [clash], cik=9)


# ----------------------------------------------------------------------------- fetching
def routes_for_three() -> dict[str, tuple[int, bytes] | list[tuple[int, bytes]]]:
    shard_name = "CIK0000000001-submissions-001.json"
    return {
        f"{HOST}/CIK0000000001.json": (200, main_json(1, shards=(shard_name,))),
        f"{HOST}/{shard_name}": (200, shard_json(1, (("10-K", "2015-03-01"),))),
        # CIK 2 -> 404 (default route); CIK 3 -> an unparsable body
        f"{HOST}/CIK0000000003.json": (200, b"<html>maintenance</html>"),
    }


def test_fetch_ingests_snapshots_records_failures_and_resumes(
    store: SnapshotStore, tmp_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    server = Server(routes_for_three())
    index = FetchIndex()
    index_path = tmp_path / "index.json"
    caplog.set_level(logging.DEBUG)
    with session_for(store, server, clock) as session:
        summary = fetch_submissions(
            [3, 1, 2, 1],
            store,
            session,
            index,
            adapter_commit=COMMIT,
            index_path=index_path,
            now=fixed_now,
            save_every=1,
        )
    assert (summary.requested, summary.ok, summary.http_404, summary.errors) == (3, 1, 1, 1)
    assert summary.logical_requests == 4  # CIK 1 (+1 shard), CIK 2, CIK 3
    entries = index.entries
    assert entries["0000000001"].status == "ok"
    assert len(entries["0000000001"].shard_snapshot_ids) == 1
    assert entries["0000000002"].status == "http_404"
    assert entries["0000000002"].snapshot_id is None
    assert entries["0000000003"].status == "error:ParseError"
    # failed bytes are kept as a raw snapshot flagged PARSE FAILED
    failed = store.get_snapshot(entries["0000000003"].snapshot_id or "")
    assert failed.coverage.startswith("PARSE FAILED")
    ok_snapshot = store.verify_snapshot(entries["0000000001"].snapshot_id or "")
    assert ok_snapshot.provider == "sec"
    assert ok_snapshot.url == f"{HOST}/CIK0000000001.json"
    assert ok_snapshot.schema_version == "sec-submissions-json-v1"
    assert ok_snapshot.row_count == 2
    assert "CURRENT SEC values" in ok_snapshot.coverage
    # order of requests: ascending CIK, the shard right after its record
    data_urls = [u for u in server.urls if u.startswith(HOST)]
    assert data_urls == [
        f"{HOST}/CIK0000000001.json",
        f"{HOST}/CIK0000000001-submissions-001.json",
        f"{HOST}/CIK0000000002.json",
        f"{HOST}/CIK0000000003.json",
    ]
    # the saved index round-trips and holds no secret
    text = index_path.read_text(encoding="utf-8")
    assert FetchIndex.load(index_path).entries == index.entries
    assert UA_EMAIL_PART not in text
    assert UA_EMAIL_PART not in caplog.text
    assert json.loads(text)["schema"] == INDEX_SCHEMA

    # resume: CIK 1 is never refetched; the failures are retried (now CIK 3 is fixed)
    server2 = Server({**routes_for_three(), f"{HOST}/CIK0000000003.json": (200, main_json(3))})
    with session_for(store, server2, clock) as session:
        summary2 = fetch_submissions(
            [1, 2, 3], store, session, index, adapter_commit=COMMIT, now=fixed_now
        )
    assert summary2.skipped_already_ok == 1
    assert summary2.ok == 1
    assert summary2.http_404 == 1
    assert f"{HOST}/CIK0000000001.json" not in server2.urls
    assert index.entries["0000000003"].status == "ok"


def test_no_secret_in_any_stored_artifact(
    store: SnapshotStore, tmp_path: Path, clock: FakeClock
) -> None:
    server = Server({f"{HOST}/CIK0000000005.json": (200, main_json(5))})
    index = FetchIndex()
    with session_for(store, server, clock) as session:
        fetch_submissions([5], store, session, index, adapter_commit=COMMIT, now=fixed_now)
    # the identifying User-Agent travels in a header only
    assert all(call.headers["user-agent"] == UA_MARKER for call in server.calls)
    assert all(UA_EMAIL_PART not in str(call.url) for call in server.calls)
    for path in (tmp_path / "raw").rglob("*"):
        if path.is_file():
            assert UA_EMAIL_PART.encode() not in path.read_bytes(), path
    registry = sqlite3.connect(tmp_path / "registry.sqlite")
    try:
        dump = "\n".join(registry.iterdump())
    finally:
        registry.close()
    assert UA_EMAIL_PART not in dump


def test_http_errors_other_than_404_are_recorded_not_raised(
    store: SnapshotStore, clock: FakeClock
) -> None:
    url = f"{HOST}/CIK0000000004.json"
    server = Server({url: (503, b"busy")})
    index = FetchIndex()
    with session_for(store, server, clock) as session:
        summary = fetch_submissions(
            [4], store, session, index, adapter_commit=COMMIT, now=fixed_now
        )
    assert summary.errors == 1
    assert index.entries["0000000004"].status == "error:RetryExhaustedError"
    assert not index.is_done("0000000004")


def test_http_403_is_an_error_entry_not_a_404(store: SnapshotStore, clock: FakeClock) -> None:
    server = Server({f"{HOST}/CIK0000000006.json": (403, b"forbidden")})
    index = FetchIndex()
    with session_for(store, server, clock) as session:
        fetch_submissions([6], store, session, index, adapter_commit=COMMIT, now=fixed_now)
    assert index.entries["0000000006"].status == "error:HttpStatusError"


def test_failed_shard_makes_the_entry_an_error_and_it_is_retried(
    store: SnapshotStore, clock: FakeClock
) -> None:
    shard_name = "CIK0000000008-submissions-001.json"
    routes: dict[str, tuple[int, bytes] | list[tuple[int, bytes]]] = {
        f"{HOST}/CIK0000000008.json": (200, main_json(8, shards=(shard_name,))),
        f"{HOST}/{shard_name}": (404, b"gone"),
    }
    index = FetchIndex()
    with session_for(store, Server(routes), clock) as session:
        fetch_submissions([8], store, session, index, adapter_commit=COMMIT, now=fixed_now)
    entry = index.entries["0000000008"]
    assert entry.status == "http_404"  # the shard 404; the main snapshot id is still recorded
    assert entry.snapshot_id is not None
    assert load_profiles(index, store) == {8: None}


# ----------------------------------------------------------------------------- load_profiles
def test_load_profiles_round_trip_and_integrity(
    store: SnapshotStore, tmp_path: Path, clock: FakeClock
) -> None:
    server = Server(routes_for_three())
    index = FetchIndex()
    with session_for(store, server, clock) as session:
        fetch_submissions([1, 2, 3], store, session, index, adapter_commit=COMMIT, now=fixed_now)
    profiles = load_profiles(index, store)
    assert profiles[2] is None  # 404
    assert profiles[3] is None  # unparsable
    profile = profiles[1]
    assert profile is not None
    assert [f.family for f in profile.annual_filings] == ["10-K", "10-K"]
    # tamper with a stored snapshot: the checksum verification refuses it
    snap_id = index.entries["0000000001"].snapshot_id or ""
    path = store.snapshot_path(snap_id)
    path.chmod(0o644)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ChecksumMismatchError):
        load_profiles(index, store)


def test_load_profiles_unparsable_stored_record_is_none(
    store: SnapshotStore, clock: FakeClock
) -> None:
    index = FetchIndex()
    snap = store.ingest_file(
        "sec",
        b"{}",
        url=f"{HOST}/CIK0000000011.json",
        fetched_at_utc=fixed_now(),
        schema_version="sec-submissions-json-v1",
        license_note="x",
        adapter_commit=COMMIT,
        coverage_note="x",
        original_filename="CIK0000000011.json",
    )
    index.entries["0000000011"] = FetchRecord("ok", snap.snapshot_id, snap.sha256, (), "t")
    assert load_profiles(index, store) == {11: None}
    assert clock.sleeps == []


# ----------------------------------------------------------------------------- the index file
def test_index_load_errors_and_missing_file(tmp_path: Path) -> None:
    assert FetchIndex.load(tmp_path / "absent.json").entries == {}
    bad = tmp_path / "bad.json"
    bad.write_text('{"schema": "other"}', encoding="utf-8")
    with pytest.raises(ValueError, match="not a"):
        FetchIndex.load(bad)
    bad.write_text(json.dumps({"schema": INDEX_SCHEMA, "entries": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="entries"):
        FetchIndex.load(bad)
    bad.write_text(
        json.dumps({"schema": INDEX_SCHEMA, "entries": {}, "logical_requests": "x"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="header"):
        FetchIndex.load(bad)
    with pytest.raises(ValueError, match="entry"):
        FetchRecord.from_json(
            {
                "status": 1,
                "snapshot_id": None,
                "sha256": None,
                "shard_snapshot_ids": [],
                "fetched_at_utc": "t",
            }
        )


# ----------------------------------------------------------------------------- the CLI
def company_parquet(tmp_path: Path) -> Path:
    path = tmp_path / "company.parquet"
    pl.DataFrame({"CIK": [3, 1, None, 0, 1, 2]}, schema={"CIK": pl.Int64}).write_parquet(path)
    return path


def cli_args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "--company-parquet",
        str(company_parquet(tmp_path)),
        "--index",
        str(tmp_path / "idx.json"),
        "--registry",
        str(tmp_path / "reg.sqlite"),
        "--raw-root",
        str(tmp_path / "raw"),
        "--repo-root",
        str(REPO_ROOT),
        "--allow-dirty",
        *extra,
    ]


def test_cli_requires_an_identifying_user_agent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert sec_submissions.main(cli_args(tmp_path), env={}) == 2
    assert sec_submissions.main(cli_args(tmp_path), env={"SEC_USER_AGENT": "  "}) == 2
    assert sec_submissions.main(cli_args(tmp_path), env={"SEC_USER_AGENT": "no-email-here"}) == 2
    assert (
        sec_submissions.main(cli_args(tmp_path), env={"SEC_USER_AGENT": "'" + UA_MARKER + "'"}) == 2
    )
    captured = capsys.readouterr()
    assert UA_EMAIL_PART not in captured.out + captured.err


def test_cli_runs_skips_cik_placeholder_and_never_prints_the_user_agent(
    tmp_path: Path, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    server = Server(routes_for_three())
    code = sec_submissions.main(
        cli_args(tmp_path),
        env={"SEC_USER_AGENT": UA_MARKER},
        transport=httpx.MockTransport(server),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=fixed_now,
    )
    out = capsys.readouterr()
    assert code == 1  # CIK 3 is an unparsable record: recorded as an error, non-zero exit
    assert "requested=3" in out.out  # CIKs 1, 2, 3 (the null and the 0 placeholder are not CIKs)
    assert UA_EMAIL_PART not in out.out + out.err
    index = FetchIndex.load(tmp_path / "idx.json")
    assert sorted(index.entries) == ["0000000001", "0000000002", "0000000003"]
    assert index.policy_snapshot_id is not None


def test_cli_limit_and_success_exit_code(tmp_path: Path, clock: FakeClock) -> None:
    server = Server(routes_for_three())
    code = sec_submissions.main(
        cli_args(tmp_path, "--limit", "1", "--requests-per-second", "2"),
        env={"SEC_USER_AGENT": UA_MARKER},
        transport=httpx.MockTransport(server),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=fixed_now,
    )
    assert code == 0
    assert list(FetchIndex.load(tmp_path / "idx.json").entries) == ["0000000001"]


def test_cli_rate_at_the_stated_maximum_is_refused_before_any_data_request(
    tmp_path: Path, clock: FakeClock
) -> None:
    server = Server(routes_for_three())
    code = sec_submissions.main(
        cli_args(tmp_path, "--requests-per-second", "10"),
        env={"SEC_USER_AGENT": UA_MARKER},
        transport=httpx.MockTransport(server),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=fixed_now,
    )
    assert code == 1
    assert not [u for u in server.urls if u.startswith(HOST)]


def test_cli_unreadable_company_table_is_a_usage_error(tmp_path: Path) -> None:
    args = cli_args(tmp_path)
    args[1] = str(tmp_path / "missing.parquet")
    assert sec_submissions.main(args, env={"SEC_USER_AGENT": UA_MARKER}) == 2
