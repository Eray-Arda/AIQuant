"""SimFin acquisition offline: MockTransport, synthetic archives, key hygiene, failure paths."""

from __future__ import annotations

import importlib.util
import io
import json
import logging
import sys
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

import aiquant.adapters.simfin as simfin
from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.http import HttpClient, HttpClientConfig
from aiquant.adapters.simfin import (
    API_KEY_ENV,
    SIMFIN_ALLOWED_HOSTS,
    SIMFIN_TABLES,
    ApiKey,
    acquire_simfin,
    build_entitlement_audit,
    build_source_manifest,
    measure_archive,
    redact,
    table_by_name,
    table_url,
    write_canonical_json,
)
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.snapshot import SnapshotStore, validate_source_url

SECRET = "synthetic-test-key-0000"  # noqa: S105 (a fictional test constant, not a credential)
S3_HOST = SIMFIN_ALLOWED_HOSTS[1]
COMMIT = "a" * 40
_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic" / "wp4"


def _load_synthetic() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "wp4_synthetic_simfin", _FIXTURES / "synthetic_simfin.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp4_synthetic_simfin"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def syn() -> ModuleType:
    return _load_synthetic()


@pytest.fixture
def key() -> ApiKey:
    return ApiKey(SECRET)


def _tables(syn: ModuleType) -> dict[str, bytes]:
    texts = syn.build_tables()
    return {name: syn.make_zip(syn.MEMBERS[name], texts[name]) for name in texts}


def make_handler(
    archives: dict[str, bytes],
    seen: list[httpx.Request],
    *,
    override: Callable[[httpx.Request], httpx.Response | None] | None = None,
) -> Callable[[httpx.Request], httpx.Response]:
    """A fake SimFin: bulk endpoint 302 to an object-store URL, probes, dead listing endpoint."""
    by_member = {t.zip_name: archives[t.logical_name] for t in SIMFIN_TABLES}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if override is not None:
            forced = override(request)
            if forced is not None:
                return forced
        host = request.url.host
        if host == "prod.simfin.com":
            query = parse_qs(request.url.query.decode())
            dataset = query["dataset"][0]
            variant = query.get("variant", [None])[0]
            market = query.get("market", [None])[0]
            if variant in ("annual-asreported", "annual-full"):
                return httpx.Response(
                    500,
                    json={"status": "500", "message": "Premium dataset selected, please upgrade"},
                )
            for table in SIMFIN_TABLES:
                if (table.dataset, table.variant, table.market) == (dataset, variant, market):
                    location = f"https://{S3_HOST}/free/{table.zip_name}?X-Amz-Signature=sig-secret"
                    return httpx.Response(302, headers={"location": location})
            return httpx.Response(500, json={"message": "Dataset not found"})
        if host == S3_HOST:
            name = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, content=by_member[name], headers={"etag": '"e1"'})
        if host == "simfin.com":
            return httpx.Response(
                301, headers={"location": "https://www.simfin.com" + request.url.path}
            )
        if host == "www.simfin.com":
            return httpx.Response(404, json={"message": "Page not found"})
        raise AssertionError(f"unexpected host {host}")

    return handler


def make_acquisition(
    tmp_path: Path,
    syn: ModuleType,
    key: ApiKey,
    *,
    override: Callable[[httpx.Request], httpx.Response | None] | None = None,
    archives: dict[str, bytes] | None = None,
):  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    data = archives if archives is not None else _tables(syn)
    config = HttpClientConfig(
        user_agent="aiquant-tests (offline)", min_interval_s=0.0, max_attempts=2
    )
    sleeps: list[float] = []
    client = HttpClient(
        config,
        transport=httpx.MockTransport(make_handler(data, seen, override=override)),
        sleep=sleeps.append,
    )
    registry = Registry(tmp_path / "registry.sqlite")
    store = SnapshotStore(registry, tmp_path / "raw")
    fixed = datetime(2026, 10, 4, 12, 0, 0, tzinfo=UTC)
    result = acquire_simfin(store, client, key, adapter_commit=COMMIT, now=lambda: fixed)
    return result, seen, registry, store, client


def test_each_table_is_one_raw_snapshot(tmp_path: Path, syn: ModuleType, key: ApiKey) -> None:
    result, _, registry, store, client = make_acquisition(tmp_path, syn, key)
    try:
        assert not result.failures
        assert len(result.items) == len(SIMFIN_TABLES) == 9
        texts = syn.build_tables()
        for item in result.items:
            snap = item.snapshot
            assert snap.provider == "simfin"
            assert snap.adapter_commit == COMMIT
            assert snap.row_count_basis == "caller_supplied"
            records = (
                sum(
                    1
                    for _ in __import__("csv").reader(
                        io.StringIO(texts[item.table.logical_name], newline=""), delimiter=";"
                    )
                )
                - 1
            )
            assert snap.row_count == records
            assert snap.coverage.startswith("measured after parse:")
            assert "final_url=https://" + S3_HOST + "/free/" in snap.coverage
            assert "sig-secret" not in snap.coverage  # pre-signed query never stored
            assert item.tier_prefix == "free"
            store.verify_snapshot(snap.snapshot_id)
            validate_source_url(snap.url)  # WP1 screen passes: no credential in the URL
            assert snap.url == table_url(item.table)
        bars = next(i for i in result.items if i.table.logical_name == "shareprices_daily")
        assert "Date 2024-01-02..2024-02-06" in bars.snapshot.coverage
    finally:
        client.close()
        registry.close()


def test_acquisition_is_idempotent_for_identical_bytes(
    tmp_path: Path, syn: ModuleType, key: ApiKey
) -> None:
    first, _, registry, store, client = make_acquisition(tmp_path, syn, key)
    try:
        seen2: list[httpx.Request] = []
        client2 = HttpClient(
            HttpClientConfig(user_agent="aiquant-tests (offline)", min_interval_s=0.0),
            transport=httpx.MockTransport(make_handler(_tables(syn), seen2)),
        )
        second = acquire_simfin(
            store,
            client2,
            key,
            adapter_commit=COMMIT,
            now=lambda: datetime(2026, 10, 5, tzinfo=UTC),
        )
        client2.close()
        assert [i.snapshot.snapshot_id for i in first.items] == [
            i.snapshot.snapshot_id for i in second.items
        ]
        assert len(registry.list_snapshots("simfin")) == 9
    finally:
        client.close()
        registry.close()


def test_key_is_sent_only_in_a_header_to_the_simfin_host(
    tmp_path: Path, syn: ModuleType, key: ApiKey
) -> None:
    result, seen, registry, _, client = make_acquisition(tmp_path, syn, key)
    try:
        assert not result.failures
        assert seen  # requests were made
        for request in seen:
            assert SECRET not in str(request.url)
            if request.url.host == "prod.simfin.com":
                assert request.headers["authorization"] == f"api-key {SECRET}"
            else:
                assert "authorization" not in request.headers
        assert {r.url.host for r in seen} == {
            "prod.simfin.com",
            S3_HOST,
            "simfin.com",
            "www.simfin.com",
        }
    finally:
        client.close()
        registry.close()


def test_key_appears_nowhere_in_outputs(
    tmp_path: Path, syn: ModuleType, key: ApiKey, caplog
) -> None:  # type: ignore[no-untyped-def]
    with caplog.at_level(logging.DEBUG):
        result, _, registry, _, client = make_acquisition(tmp_path, syn, key)
    try:
        report_dir = tmp_path / "reports"
        write_canonical_json(report_dir / "source_manifest.json", build_source_manifest(result))
        write_canonical_json(report_dir / "entitlement_audit.json", build_entitlement_audit(result))
        needle = SECRET.encode()
        for path in tmp_path.rglob("*"):
            if path.is_file():
                assert needle not in path.read_bytes(), path
        for record in caplog.records:
            assert SECRET not in record.getMessage()
            assert "sig-secret" not in record.getMessage()
        assert SECRET not in repr(key)
        assert SECRET not in str(key)
        assert SECRET not in json.dumps(build_entitlement_audit(result))
    finally:
        client.close()
        registry.close()


def test_key_never_in_exception_messages(tmp_path: Path, syn: ModuleType, key: ApiKey) -> None:
    def echo_key(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "prod.simfin.com":
            return httpx.Response(
                401, json={"message": f"bad credential {request.headers['authorization']}"}
            )
        return None

    result, _, registry, _, client = make_acquisition(tmp_path, syn, key, override=echo_key)
    try:
        assert not result.items
        assert len(result.failures) == 9
        for failure in result.failures:
            assert SECRET not in failure.message
            assert failure.error_type == "HttpStatusError"
        assert all(p.status_code == 401 for p in result.probes if p.dataset)
        for probe in result.probes:
            assert SECRET not in (probe.message or "")
    finally:
        client.close()
        registry.close()


def test_server_text_echoing_the_key_is_redacted_in_probes(
    tmp_path: Path, syn: ModuleType, key: ApiKey
) -> None:
    def echo(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "prod.simfin.com" and "bogus" in str(request.url):
            return httpx.Response(500, text=f"unknown dataset for {SECRET}")
        return None

    result, _, registry, _, client = make_acquisition(tmp_path, syn, key, override=echo)
    try:
        control = next(p for p in result.probes if p.probe_id == "control_unknown_variant")
        assert control.message is not None
        assert SECRET not in control.message
        assert "<redacted>" in control.message
    finally:
        client.close()
        registry.close()


def test_failure_of_one_table_does_not_stop_the_others(
    tmp_path: Path, syn: ModuleType, key: ApiKey
) -> None:
    def fail_prices(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "prod.simfin.com" and "dataset=shareprices" in str(request.url):
            return httpx.Response(403)
        return None

    result, _, registry, _, client = make_acquisition(tmp_path, syn, key, override=fail_prices)
    try:
        assert [f.logical_name for f in result.failures] == ["shareprices_daily"]
        assert len(result.items) == 8
    finally:
        client.close()
        registry.close()


def test_5xx_is_retried_boundedly_then_recorded(
    tmp_path: Path, syn: ModuleType, key: ApiKey
) -> None:
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "prod.simfin.com" and "dataset=industries" in str(request.url):
            calls["n"] += 1
            return httpx.Response(503)
        return None

    result, _, registry, _, client = make_acquisition(tmp_path, syn, key, override=flaky)
    try:
        failure = next(f for f in result.failures if f.logical_name == "industries")
        assert failure.error_type == "RetryExhaustedError"
        assert calls["n"] == 2  # max_attempts of the test client, no unbounded retry
    finally:
        client.close()
        registry.close()


def test_redirect_to_unlisted_host_is_refused(tmp_path: Path, syn: ModuleType, key: ApiKey) -> None:
    def evil(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "prod.simfin.com" and "dataset=industries" in str(request.url):
            return httpx.Response(302, headers={"location": "https://evil.example/steal.zip"})
        return None

    result, seen, registry, _, client = make_acquisition(tmp_path, syn, key, override=evil)
    try:
        failure = next(f for f in result.failures if f.logical_name == "industries")
        assert failure.error_type == "RedirectRefusedError"
        assert all(r.url.host != "evil.example" for r in seen)
    finally:
        client.close()
        registry.close()


def test_unparseable_archive_is_kept_with_a_failed_note(
    tmp_path: Path, syn: ModuleType, key: ApiKey
) -> None:
    archives = _tables(syn)
    texts = syn.build_tables()
    broken = texts["industries"].replace("Sector", "Sektor")
    archives["industries"] = syn.make_zip(syn.MEMBERS["industries"], broken)
    result, _, registry, _, client = make_acquisition(tmp_path, syn, key, archives=archives)
    try:
        failure = next(f for f in result.failures if f.logical_name == "industries")
        assert failure.error_type == "ParseError"
        assert failure.snapshot_id is not None  # failed results are kept
        snap = registry.get_snapshot(failure.snapshot_id)
        assert snap is not None
        assert snap.coverage.startswith("PARSE FAILED:")
        assert snap.row_count is None
        assert snap.row_count_basis.startswith("unavailable:")
    finally:
        client.close()
        registry.close()


def test_entitlement_audit_records_tier_variants_and_window(
    tmp_path: Path, syn: ModuleType, key: ApiKey
) -> None:
    result, _, registry, _, client = make_acquisition(tmp_path, syn, key)
    try:
        audit = build_entitlement_audit(result)
        assert audit["account_tier_observed"] == "FREE"
        evidence = audit["tier_evidence"]
        assert isinstance(evidence, dict)
        assert evidence["download_path_tier_prefixes_observed"] == ["free"]
        assert evidence["premium_upgrade_message_seen_for_candidate_names"] is True
        as_reported = audit["as_reported_original_vintage"]
        assert isinstance(as_reported, dict)
        assert as_reported["obtainable_on_free"] is False
        window = audit["history_window"]
        assert isinstance(window, dict)
        prices = window["prices"]
        assert isinstance(prices, dict)
        assert prices["first"] == "2024-01-02"
        assert prices["last"] == "2024-02-06"
        assert audit["currency"] == ["USD"]
        assert audit["acquisition_date_utc"] == "2026-10-04"
        assert "retention" in audit
        assert "permitted_use" in audit
        probes = {p["probe_id"]: p for p in audit["probes"]}  # type: ignore[attr-defined]
        assert probes["control_unknown_variant"]["interpretation"] == "unknown_dataset_name"
        assert probes["income_annual_asreported"]["interpretation"] == "premium_not_entitled"
        assert probes["income_annual_full"]["status_code"] == 500
        assert probes["package_info_endpoint"]["status_code"] == 301
        assert probes["package_info_endpoint_www"]["interpretation"] == "endpoint_not_found"
        manifest = build_source_manifest(result)
        tables = manifest["tables"]
        assert isinstance(tables, dict)
        assert set(tables) == {t.logical_name for t in SIMFIN_TABLES}
    finally:
        client.close()
        registry.close()


def test_canonical_manifest_bytes_are_stable(tmp_path: Path, syn: ModuleType, key: ApiKey) -> None:
    result, _, registry, _, client = make_acquisition(tmp_path, syn, key)
    try:
        h1 = write_canonical_json(tmp_path / "a.json", build_source_manifest(result))
        h2 = write_canonical_json(tmp_path / "b.json", build_source_manifest(result))
        assert h1 == h2
        assert (tmp_path / "a.json").read_bytes() == (tmp_path / "b.json").read_bytes()
    finally:
        client.close()
        registry.close()


# --- key object -------------------------------------------------------------------------------


def test_api_key_from_env_requires_the_variable() -> None:
    with pytest.raises(AdapterError, match=API_KEY_ENV):
        ApiKey.from_env({})
    with pytest.raises(AdapterError, match=API_KEY_ENV):
        ApiKey.from_env({API_KEY_ENV: "   "})
    assert ApiKey.from_env({API_KEY_ENV: f" {SECRET} "}).reveal() == SECRET


@pytest.mark.parametrize("bad", ["", " ", "has space", "tab\tin", "new\nline", "bell\x07"])
def test_api_key_rejects_unsafe_values(bad: str) -> None:
    with pytest.raises(AdapterError):
        ApiKey(bad)


def test_api_key_is_redacted_and_not_copyable() -> None:
    import copy
    import pickle

    k = ApiKey(SECRET)
    assert repr(k) == "ApiKey(<redacted>)"
    assert f"{k}" == "ApiKey(<redacted>)"
    with pytest.raises(TypeError):
        pickle.dumps(k)
    with pytest.raises(TypeError):
        copy.copy(k)
    assert redact(f"x {SECRET} y", k) == "x <redacted> y"


# --- archive measurement (schema contract at the archive level) -------------------------------


def test_every_table_url_passes_the_wp1_secret_screen() -> None:
    for table in SIMFIN_TABLES:
        url = table_url(table)
        validate_source_url(url)
        parts = urlsplit(url)
        assert parts.scheme == "https"
        assert parts.hostname == "prod.simfin.com"
        assert "variant=quarterly" not in url  # annual only [G p.5]
        assert "ttm" not in url


def test_real_header_oracle_matches_the_contract(syn: ModuleType) -> None:
    real = syn.real_headers()
    for table in SIMFIN_TABLES:
        assert list(table.columns) == real[table.logical_name], table.logical_name


def test_measure_archive_counts_records_not_lines(syn: ModuleType) -> None:
    table = table_by_name("companies")
    text = syn.build_tables()["companies"]
    assert text.count("\r\n") > 16  # multi-line quoted summaries: more physical lines than records
    measure = measure_archive(syn.make_zip(table.csv_member, text), table)
    assert measure.row_count == 15
    assert measure.crlf is True
    assert measure.currencies == ("USD",)
    assert measure.distinct_ids == 15


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_measure_archive_rejects_bad_archives(syn: ModuleType) -> None:
    table = table_by_name("industries")
    good = syn.build_tables()["industries"].encode()
    with pytest.raises(ParseError, match="not a valid ZIP"):
        measure_archive(b"not a zip", table)
    with pytest.raises(ParseError, match="exactly one member"):
        measure_archive(_zip({table.csv_member: good, "extra.csv": good}), table)
    with pytest.raises(ParseError, match="expected"):
        measure_archive(_zip({"other.csv": good}), table)
    with pytest.raises(ParseError, match="plain CSV"):
        measure_archive(_zip({"../industries.csv": good}), table)
    with pytest.raises(ParseError, match="empty"):
        measure_archive(_zip({table.csv_member: b""}), table)


def test_measure_archive_rejects_schema_violations(syn: ModuleType) -> None:
    table = table_by_name("industries")
    text = syn.build_tables()["industries"]
    cases = {
        "header": text.replace("IndustryId", "IndustryID", 1),
        "extra column": text.replace("Sector", "Sector;Extra", 1),
        "short record": text + "100009;OnlyTwo\r\n",
        "non-integer id": text + "abc;X;Y\r\n",
    }
    for label, bad in cases.items():
        with pytest.raises(ParseError):
            measure_archive(syn.make_zip(table.csv_member, bad), table)
        assert label  # keeps the case name in the failure report


def test_measure_archive_rejects_non_iso_dates(syn: ModuleType) -> None:
    table = table_by_name("shareprices_daily")
    text = syn.build_tables()["shareprices_daily"]
    bad = text.replace("2024-01-02", "02/01/2024", 1)
    with pytest.raises(ParseError, match="ISO date"):
        measure_archive(syn.make_zip(table.csv_member, bad), table)


def test_quarterly_label_inside_an_annual_table_is_rejected(syn: ModuleType) -> None:
    table = table_by_name("income_annual")
    text = syn.build_tables()["income_annual"]
    bad = text.replace(";FY;", ";Q1;", 1)
    with pytest.raises(ParseError, match="quarterly"):
        measure_archive(syn.make_zip(table.csv_member, bad), table)


def test_balance_tables_use_the_vendor_q4_label(syn: ModuleType) -> None:
    table = table_by_name("balance_annual")
    assert table.fiscal_period_label == "Q4"
    measure = measure_archive(
        syn.make_zip(table.csv_member, syn.build_tables()["balance_annual"]), table
    )
    assert measure.fiscal_periods == ("Q4",)


def test_archive_member_size_is_capped(monkeypatch: pytest.MonkeyPatch, syn: ModuleType) -> None:
    table = table_by_name("industries")
    monkeypatch.setattr(simfin, "MAX_MEMBER_BYTES", 40)
    with pytest.raises(ParseError, match="cap"):
        measure_archive(syn.make_zip(table.csv_member, syn.build_tables()["industries"]), table)


def test_synthetic_files_equal_the_builder_output(syn: ModuleType) -> None:
    for name, text in syn.build_tables().items():
        assert (_FIXTURES / syn.MEMBERS[name]).read_bytes() == text.encode("utf-8")


# --- CLI --------------------------------------------------------------------------------------


def test_cli_requires_key_user_agent_and_a_clean_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(API_KEY_ENV, raising=False)
    monkeypatch.delenv("AIQUANT_USER_AGENT", raising=False)
    assert simfin.main(["--registry", str(tmp_path / "r.sqlite")]) == 2
    assert "user-agent" in capsys.readouterr().err
    assert simfin.main(["--user-agent", "ua", "--registry", str(tmp_path / "r.sqlite")]) == 2
    assert API_KEY_ENV in capsys.readouterr().err
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    code = simfin.main(
        [
            "--user-agent",
            "ua",
            "--registry",
            str(tmp_path / "r.sqlite"),
            "--repo-root",
            str(tmp_path),
        ]
    )
    err = capsys.readouterr().err
    assert code == 2  # not a git repository: the commit is refused, never invented
    assert SECRET not in err


def test_cli_end_to_end_offline(
    tmp_path: Path,
    syn: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen: list[httpx.Request] = []
    handler = make_handler(_tables(syn), seen)
    real_client = HttpClient

    def fake_client(config: HttpClientConfig) -> HttpClient:
        return real_client(config, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(simfin, "HttpClient", fake_client)
    monkeypatch.setattr(simfin, "adapter_commit", lambda root, allow_dirty=False: COMMIT)
    monkeypatch.setenv(API_KEY_ENV, SECRET)
    report_dir = tmp_path / "reports"
    code = simfin.main(
        [
            "--user-agent",
            "aiquant-tests",
            "--registry",
            str(tmp_path / "registry.sqlite"),
            "--raw-root",
            str(tmp_path / "raw"),
            "--report-dir",
            str(report_dir),
            "--min-interval-s",
            "0",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert SECRET not in captured.out
    assert SECRET not in captured.err
    manifest = json.loads((report_dir / "source_manifest.json").read_text())
    assert len(manifest["tables"]) == 9
    entitlement = json.loads((report_dir / "entitlement_audit.json").read_text())
    assert entitlement["account_tier_observed"] == "FREE"
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes(), path


def test_committed_fixture_csvs_keep_crlf_line_endings(syn: ModuleType) -> None:
    """The real export uses CRLF; ``.gitattributes`` marks these files ``-text`` so a checkout
    cannot rewrite them to LF (which would change the bytes the other tests depend on)."""
    import re
    import shutil
    import subprocess

    for name in syn.build_tables():
        data = (_FIXTURES / syn.MEMBERS[name]).read_bytes()
        assert b"\r\n" in data, name
        assert not re.search(rb"(?<!\r)\n", data), f"{name} has a bare LF"
    git = shutil.which("git")
    if git is None:
        pytest.skip("git not available")
    probe = subprocess.run(  # noqa: S603 (constant arguments, no shell)
        [git, "check-attr", "text", "--", str(_FIXTURES / "us-companies.csv")],
        capture_output=True,
        text=True,
        check=False,
        cwd=_FIXTURES,
    )
    if probe.returncode != 0:
        pytest.skip("not inside a git work tree")
    assert probe.stdout.strip().endswith("text: unset")
