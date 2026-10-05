"""SEC adapter: fair-access policy, rate limiting, backoff, snapshots, filing_audit, CLI.

Offline: ``httpx.MockTransport`` serves the synthetic fixtures; a fake clock replaces sleeping.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from aiquant.adapters import sec_edgar
from aiquant.adapters.errors import ParseError
from aiquant.adapters.http import (
    HttpStatusError,
    RedirectRefusedError,
    RetryExhaustedError,
)
from aiquant.adapters.sec_edgar import (
    AuditRequest,
    acquire_filing_context,
    build_sec_client,
    companyconcept_url,
    companyfacts_url,
    filing_audit,
    filing_audit_json,
    make_release_publisher,
    open_sec_session,
    run_filing_audit,
    shard_url,
    submissions_url,
)
from aiquant.adapters.sec_parse import canonical_cik
from aiquant.adapters.sec_versions import (
    AcceptanceTimestampAvailability,
    ConceptRef,
    FilingDateAvailability,
    FiscalPeriodSpec,
)
from aiquant.registry.sqlite_events import Registry
from aiquant.storage.snapshot import SnapshotStore

from .conftest import FakeClock, fixed_now
from .test_sec_support import (
    A_10K,
    A_10KA,
    CIK,
    COMMIT,
    CONCEPT_URL,
    FACTS_URL,
    GUIDANCE_FINAL_URL,
    GUIDANCE_URL,
    REPO_ROOT,
    SHARD_URL,
    SUBMISSIONS_URL,
    UA_EMAIL_PART,
    UA_MARKER,
    SecServer,
    fixture_bytes,
    guidance_html,
    transport_for,
)

SE = ConceptRef("us-gaap", "StockholdersEquity", "USD")
FY2023 = FiscalPeriodSpec(date(2023, 12, 31))
JUNE_CLOSE = datetime(2024, 6, 28, 20, 0, tzinfo=UTC)
SEPTEMBER_CLOSE = datetime(2024, 9, 30, 20, 0, tzinfo=UTC)
JANUARY_CLOSE = datetime(2024, 1, 31, 21, 0, tzinfo=UTC)


@pytest.fixture
def sec_store(tmp_path: Path) -> Iterator[SnapshotStore]:
    registry = Registry(tmp_path / "registry.sqlite")
    yield SnapshotStore(registry, tmp_path / "raw")
    registry.close()


def open_session(
    store: SnapshotStore,
    server: SecServer,
    clock: FakeClock,
    *,
    user_agent: str = UA_MARKER,
    requests_per_second: float = 4,
) -> sec_edgar.SecSession:
    return open_sec_session(
        store,
        user_agent,
        adapter_commit=COMMIT,
        requests_per_second=requests_per_second,
        transport=transport_for(server),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=fixed_now,
    )


def acceptance() -> AcceptanceTimestampAvailability:
    return AcceptanceTimestampAvailability()  # D60: no operational delay, no schedule


def requests_for(*decisions: datetime, concept: ConceptRef = SE) -> list[AuditRequest]:
    return [AuditRequest(CIK, concept, FY2023, d) for d in decisions]


# ----------------------------------------------------------------------------------------------
# URLs
# ----------------------------------------------------------------------------------------------


def test_urls_are_built_from_validated_parts() -> None:
    assert submissions_url(320193) == "https://data.sec.gov/submissions/CIK0000320193.json"
    assert companyfacts_url("320193") == (
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"
    )
    assert companyconcept_url(320193, SE) == (
        "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/StockholdersEquity.json"
    )
    assert shard_url("CIK0000320193-submissions-001.json") == (
        "https://data.sec.gov/submissions/CIK0000320193-submissions-001.json"
    )
    assert canonical_cik(320193) == "0000320193"


@pytest.mark.parametrize("cik", ["../1", "1/../../x", "0", "", "abc", "12345678901", "1?x=y"])
def test_invalid_ciks_never_reach_a_url(cik: str) -> None:
    for build in (submissions_url, companyfacts_url, lambda c: companyconcept_url(c, SE)):
        with pytest.raises(ValueError, match="cik"):
            build(cik)


@pytest.mark.parametrize(
    "name",
    ["../x.json", "CIK0000999001-submissions-001.json/..", "x", "CIK1-submissions-1.json", ""],
)
def test_shard_names_are_validated(name: str) -> None:
    with pytest.raises(ValueError, match="shard"):
        shard_url(name)


# ----------------------------------------------------------------------------------------------
# Fair-access policy and rate limiter
# ----------------------------------------------------------------------------------------------


def test_the_guidance_page_is_fetched_first_snapshotted_and_the_rate_is_below_the_stated_max(
    sec_store: SnapshotStore, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    server = SecServer()
    caplog.set_level(logging.INFO)
    with open_session(sec_store, server, clock) as session:
        assert server.urls == [GUIDANCE_URL, GUIDANCE_FINAL_URL]  # one 301, same host
        assert session.policy.text.stated_max_requests_per_second == 10
        assert session.requests_per_second == 4
        assert session.min_interval_s == 0.25
        assert 1 / session.min_interval_s < session.policy.text.stated_max_requests_per_second
        snapshot = sec_store.get_snapshot(session.policy.snapshot_id)
    assert snapshot.provider == "sec"
    assert snapshot.url == GUIDANCE_URL
    assert snapshot.sha256 == hashlib.sha256(guidance_html()).hexdigest()
    assert "Current max request rate: 10 requests/second." in snapshot.coverage
    assert "AdminContact@<sample company domain>.com" in snapshot.coverage
    assert snapshot.row_count is None
    assert snapshot.row_count_basis.startswith("unavailable:")
    # The configured rate is logged, without any User-Agent.
    text = caplog.text
    assert "configured 4 requests/second" in text
    assert "Current max request rate: 10 requests/second." in text
    assert UA_MARKER not in text


def test_a_page_stating_a_lower_limit_refuses_the_default_rate_before_any_data_request(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    low = guidance_html("Current max request rate: 4 requests/second.")
    server = SecServer({GUIDANCE_FINAL_URL: (200, {}, low)})
    with pytest.raises(ValueError, match="strictly below"):
        open_session(sec_store, server, clock)
    assert all("data.sec.gov" not in url for url in server.urls)


def test_a_rate_at_the_stated_maximum_is_refused(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer()
    with pytest.raises(ValueError, match="strictly below"):
        open_session(sec_store, server, clock, requests_per_second=10)
    assert all("data.sec.gov" not in url for url in server.urls)


def test_a_guidance_page_without_a_stated_limit_stops_everything_but_keeps_the_page(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    broken = guidance_html("Please moderate requests.")
    server = SecServer({GUIDANCE_FINAL_URL: (200, {}, broken)})
    with pytest.raises(ParseError, match="never assumed"):
        open_session(sec_store, server, clock)
    assert all("data.sec.gov" not in url for url in server.urls)
    # The failed result is kept (flagged), not discarded.
    (snapshot,) = [
        sec_store.get_snapshot(f"sec-{hashlib.sha256(broken).hexdigest()[:16]}"),
    ]
    assert snapshot.coverage.startswith("PARSE FAILED")


def test_requests_are_spaced_by_the_configured_interval(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer()
    with open_session(sec_store, server, clock) as session:
        clock.sleeps.clear()
        for _ in range(5):
            session.client.get(SUBMISSIONS_URL, allowed_hosts=("data.sec.gov",))
        assert clock.sleeps == [0.25, 0.25, 0.25, 0.25]


def test_the_working_client_is_built_from_the_parsed_policy_only(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer(
        {
            GUIDANCE_FINAL_URL: (
                200,
                {},
                guidance_html("Current max request rate: 6 requests/second."),
            )
        }
    )
    with open_session(sec_store, server, clock, requests_per_second=5) as session:
        assert session.min_interval_s == 0.2
        assert session.policy.text.stated_max_requests_per_second == 6
    with pytest.raises(ValueError, match="strictly below"):
        open_session(sec_store, server, clock, requests_per_second=6)


# ----------------------------------------------------------------------------------------------
# Refusal without a User-Agent, retries and backoff
# ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("agent", ["", "   ", "agent\r\nX-Injected: 1", "agent\x00"])
def test_the_session_refuses_a_blank_or_unsafe_user_agent_before_any_request(
    sec_store: SnapshotStore, clock: FakeClock, agent: str
) -> None:
    server = SecServer()
    with pytest.raises(ValueError, match="user_agent"):
        open_session(sec_store, server, clock, user_agent=agent)
    assert server.calls == []


def test_build_sec_client_requires_a_user_agent(sec_store: SnapshotStore, clock: FakeClock) -> None:
    with open_session(sec_store, SecServer(), clock) as session:
        with pytest.raises(ValueError, match="user_agent"):
            build_sec_client("  ", session.policy)
        with pytest.raises(TypeError):
            build_sec_client(None, session.policy)  # type: ignore[arg-type]


def test_every_request_carries_the_user_agent_over_https_to_sec_hosts_without_a_query(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer()
    with open_session(sec_store, server, clock) as session:
        acquire_filing_context(
            sec_store,
            session,
            cik=CIK,
            requests=requests_for(JUNE_CLOSE),
            adapter_commit=COMMIT,
            now=fixed_now,
        )
    assert len(server.calls) >= 4
    for call in server.calls:
        assert call.headers["user-agent"] == UA_MARKER
        assert call.url.scheme == "https"
        assert call.url.host in {"www.sec.gov", "data.sec.gov"}
        assert call.url.query == b""
        assert call.method == "GET"


def test_backoff_on_429_and_5xx_follows_the_shared_schedule(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer(
        {
            SUBMISSIONS_URL: [
                (429, {"retry-after": "7"}, b""),
                (503, {}, b""),
                (200, {}, fixture_bytes(f"submissions_CIK{CIK}.json")),
            ]
        }
    )
    with open_session(sec_store, server, clock) as session:
        clock.sleeps.clear()
        context = acquire_filing_context(
            sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
        )
    # 429 with Retry-After 7 -> 7 s; 503 -> 2nd schedule step (1 s doubled); then the facts
    # request waits only for the 0.25 s rate limit.
    assert clock.sleeps[:2] == [7.0, 2.0]
    assert context.submissions.recent_count == 5
    assert server.urls.count(SUBMISSIONS_URL) == 3


def test_exhausted_retries_raise_after_the_bounded_attempts(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer({SUBMISSIONS_URL: (500, {}, b"")})
    with open_session(sec_store, server, clock) as session:
        clock.sleeps.clear()
        with pytest.raises(RetryExhaustedError) as caught:
            acquire_filing_context(
                sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
            )
        assert caught.value.attempts == 5
        assert clock.sleeps == [1.0, 2.0, 4.0, 8.0]
    assert FACTS_URL not in server.urls


def test_a_404_is_not_retried(sec_store: SnapshotStore, clock: FakeClock) -> None:
    server = SecServer({SUBMISSIONS_URL: (404, {}, b"")})
    with open_session(sec_store, server, clock) as session:
        with pytest.raises(HttpStatusError) as caught:
            acquire_filing_context(
                sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
            )
        assert caught.value.status_code == 404
    assert server.urls.count(SUBMISSIONS_URL) == 1


def test_a_redirect_to_another_host_is_refused(sec_store: SnapshotStore, clock: FakeClock) -> None:
    server = SecServer({SUBMISSIONS_URL: (302, {"location": "https://evil.example/x"}, b"")})
    with open_session(sec_store, server, clock) as session, pytest.raises(RedirectRefusedError):
        acquire_filing_context(
            sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
        )
    assert not any("evil.example" in url for url in server.urls)


# ----------------------------------------------------------------------------------------------
# Snapshots
# ----------------------------------------------------------------------------------------------


def test_each_response_is_a_raw_unchanged_snapshot_of_source_sec(
    sec_store: SnapshotStore, clock: FakeClock, tmp_path: Path
) -> None:
    server = SecServer()
    with open_session(sec_store, server, clock) as session:
        context = acquire_filing_context(
            sec_store,
            session,
            cik=CIK,
            requests=requests_for(JUNE_CLOSE),
            adapter_commit=COMMIT,
            now=fixed_now,
        )
    submissions = sec_store.get_snapshot(context.submissions_snapshot_ids[0])
    facts = sec_store.get_snapshot(context.facts_snapshot_id)
    for snapshot, name, url, rows, schema in (
        (submissions, f"submissions_CIK{CIK}.json", SUBMISSIONS_URL, 5, "sec-submissions-v1"),
        (facts, f"companyfacts_CIK{CIK}.json", FACTS_URL, 14, "sec-companyfacts-v1"),
    ):
        raw = fixture_bytes(name)
        assert snapshot.provider == "sec"
        assert snapshot.url == url
        assert snapshot.sha256 == hashlib.sha256(raw).hexdigest()
        assert snapshot.byte_size == len(raw)
        assert snapshot.row_count == rows
        assert snapshot.row_count_basis == "caller_supplied"
        assert snapshot.schema_version == schema
        assert snapshot.adapter_commit == COMMIT
        assert snapshot.fetched_at == "2026-10-04T12:00:00.000000Z"
        assert sec_store.snapshot_path(snapshot.snapshot_id).read_bytes() == raw
        sec_store.verify_snapshot(snapshot.snapshot_id)
        assert "fair_access: stated max 10 requests/second" in snapshot.coverage
        assert f"guidance snapshot {session_policy_id(context)}" in snapshot.coverage
        assert "configured 4 requests/second (engineering default, min_interval_s=0.25)" in (
            snapshot.coverage
        )
        assert "final_url=" in snapshot.coverage
        assert str(session_policy_id(context)) in snapshot.license_note
    assert "5 recent filings" in submissions.coverage
    assert "2024-02-15..2025-02-18" in submissions.coverage
    assert "14 facts in 5 concept(s)" in facts.coverage
    assert "Fictional Widgets Corp" in facts.coverage
    assert context.ingested_at_utc == fixed_now()


def session_policy_id(context: sec_edgar.FilingContext) -> str:
    assert context.policy_snapshot_id is not None
    return context.policy_snapshot_id


def test_the_older_shard_is_fetched_only_when_an_audited_accession_needs_it(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer()
    with open_session(sec_store, server, clock) as session:
        recent_only = acquire_filing_context(
            sec_store,
            session,
            cik=CIK,
            requests=requests_for(JUNE_CLOSE),
            adapter_commit=COMMIT,
            now=fixed_now,
        )
        assert SHARD_URL not in server.urls
        assert len(recent_only.submissions_snapshot_ids) == 1
        old = AuditRequest(CIK, SE, FiscalPeriodSpec(date(2018, 12, 31)), JUNE_CLOSE)
        needed = acquire_filing_context(
            sec_store, session, cik=CIK, requests=[old], adapter_commit=COMMIT, now=fixed_now
        )
    assert server.urls.count(SHARD_URL) == 1
    assert len(needed.submissions_snapshot_ids) == 2
    shard = sec_store.get_snapshot(needed.submissions_snapshot_ids[1])
    assert shard.url == SHARD_URL
    assert shard.row_count == 2
    assert (
        shard.sha256 == hashlib.sha256(fixture_bytes(f"CIK{CIK}-submissions-001.json")).hexdigest()
    )
    assert len(needed.submissions.filings) == 7


def test_a_repeated_acquisition_of_identical_bytes_returns_the_same_snapshots(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer()
    with open_session(sec_store, server, clock) as session:
        first = acquire_filing_context(
            sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
        )
        second = acquire_filing_context(
            sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
        )
    assert first.snapshot_ids == second.snapshot_ids


def test_a_refreshed_response_is_a_new_snapshot_and_the_old_one_stays(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer()
    with open_session(sec_store, server, clock) as session:
        first = acquire_filing_context(
            sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
        )
        refreshed = fixture_bytes(f"companyfacts_CIK{CIK}.json").replace(b"80000000", b"80000001")
        server.set_override(FACTS_URL, (200, {}, refreshed))
        second = acquire_filing_context(
            sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
        )
    assert first.facts_snapshot_id != second.facts_snapshot_id
    old = sec_store.snapshot_path(first.facts_snapshot_id).read_bytes()
    assert old == fixture_bytes(f"companyfacts_CIK{CIK}.json")
    sec_store.verify_snapshot(first.facts_snapshot_id)


def test_a_response_for_another_cik_is_refused_and_the_raw_bytes_are_kept(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    other = fixture_bytes(f"companyfacts_CIK{CIK}.json").replace(b'"cik": 999001', b'"cik": 5')
    server = SecServer({FACTS_URL: (200, {}, other)})
    with (
        open_session(sec_store, server, clock) as session,
        pytest.raises(ParseError, match="another entity"),
    ):
        acquire_filing_context(
            sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
        )
    snapshot = sec_store.get_snapshot(f"sec-{hashlib.sha256(other).hexdigest()[:16]}")
    assert snapshot.coverage.startswith("PARSE FAILED")
    assert snapshot.row_count is None


@pytest.mark.parametrize("which", ["submissions", "facts", "shard"])
def test_malformed_json_is_a_parse_error_and_the_bytes_are_kept(
    sec_store: SnapshotStore, clock: FakeClock, which: str
) -> None:
    broken = b'{"cik": '
    url = {"submissions": SUBMISSIONS_URL, "facts": FACTS_URL, "shard": SHARD_URL}[which]
    server = SecServer({url: (200, {}, broken)})
    request = (
        AuditRequest(CIK, SE, FiscalPeriodSpec(date(2018, 12, 31)), JUNE_CLOSE)
        if which == "shard"
        else AuditRequest(CIK, SE, FY2023, JUNE_CLOSE)
    )
    with open_session(sec_store, server, clock) as session, pytest.raises(ParseError):
        acquire_filing_context(
            sec_store,
            session,
            cik=CIK,
            requests=[request],
            adapter_commit=COMMIT,
            now=fixed_now,
        )
    snapshot = sec_store.get_snapshot(f"sec-{hashlib.sha256(broken).hexdigest()[:16]}")
    assert snapshot.coverage.startswith("PARSE FAILED")


def test_companyconcept_source_needs_its_concept_and_is_fetched_by_its_own_url(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    server = SecServer()
    with open_session(sec_store, server, clock) as session:
        with pytest.raises(ValueError, match="concept is required"):
            acquire_filing_context(
                sec_store,
                session,
                cik=CIK,
                requests=[],
                adapter_commit=COMMIT,
                facts_source="companyconcept",
                now=fixed_now,
            )
        context = acquire_filing_context(
            sec_store,
            session,
            cik=CIK,
            requests=requests_for(JUNE_CLOSE),
            adapter_commit=COMMIT,
            facts_source="companyconcept",
            concept=SE,
            now=fixed_now,
        )
    assert CONCEPT_URL in server.urls
    assert FACTS_URL not in server.urls
    snapshot = sec_store.get_snapshot(context.facts_snapshot_id)
    assert snapshot.schema_version == "sec-companyconcept-v1"
    assert snapshot.row_count == 8
    (row,) = filing_audit(
        requests_for(JUNE_CLOSE),
        contexts={CIK: context},
        availability=acceptance(),
        publish_rows=publisher(sec_store),
    )
    assert row.status == "selected"
    assert row.pit is not None
    assert row.pit.value == Decimal(100_000_000)


# ----------------------------------------------------------------------------------------------
# filing_audit end to end
# ----------------------------------------------------------------------------------------------


def run_audit(
    sec_store: SnapshotStore,
    clock: FakeClock,
    requests: list[AuditRequest],
    availability: AcceptanceTimestampAvailability | FilingDateAvailability,
) -> tuple[sec_edgar.FilingAuditRow, ...]:
    with open_session(sec_store, SecServer(), clock) as session:
        return run_filing_audit(
            sec_store,
            session,
            requests,
            availability=availability,
            adapter_commit=COMMIT,
            normalized_root=sec_store.raw_root.parent / "normalized",
            now=fixed_now,
        )


def publisher(sec_store: SnapshotStore) -> sec_edgar.ReleasePublisher:
    return make_release_publisher(
        sec_store,
        normalized_root=sec_store.raw_root.parent / "normalized",
        adapter_commit=COMMIT,
        now=fixed_now,
    )


@pytest.mark.parametrize(
    "availability",
    [acceptance(), FilingDateAvailability()],
    ids=["acceptance", "filing-date"],
)
def test_audit_returns_the_pit_value_next_to_the_latest_value_with_accession_evidence(
    sec_store: SnapshotStore,
    clock: FakeClock,
    availability: AcceptanceTimestampAvailability | FilingDateAvailability,
) -> None:
    june, september, january = run_audit(
        sec_store, clock, requests_for(JUNE_CLOSE, SEPTEMBER_CLOSE, JANUARY_CLOSE), availability
    )
    # June: the original, while the latest value is the later amendment.
    assert june.status == "selected"
    assert june.pit is not None
    assert (june.pit.value, june.pit.accession, june.pit.form) == (
        Decimal(100_000_000),
        A_10K,
        "10-K",
    )
    assert june.pit.accepted_at_utc == datetime(2024, 2, 20, 15, 30, tzinfo=UTC)
    assert june.latest is not None
    assert (june.latest.value, june.latest.accession, june.latest.form) == (
        Decimal(80_000_000),
        A_10KA,
        "10-K/A",
    )
    assert june.latest.accepted_at_utc == datetime(2024, 8, 15, 14, 0, tzinfo=UTC)
    assert june.pit_is_latest_version is False
    assert june.pit_value_equals_latest_value is False
    assert june.latest_available_after_decision is True
    assert [v.available_by_decision for v in june.versions] == [True, False]
    # September: the amendment is used and equals the latest.
    assert september.pit is not None
    assert (september.pit.value, september.pit.accession) == (Decimal(80_000_000), A_10KA)
    assert september.pit_is_latest_version is True
    assert september.pit_value_equals_latest_value is True
    assert september.latest_available_after_decision is False
    # January, before the original is available: missing with a reason, never zero.
    assert january.status == "missing"
    assert january.pit is None
    assert january.detail == "NO_VISIBLE_ROWS"
    assert january.reason_code == "unknown"
    assert january.hindsight_reason_code == "late_publication"
    assert january.hindsight_cause == "LATE_PUBLICATION_AFTER_DECISION"
    assert january.latest is not None  # hindsight value, labelled as such
    assert january.latest_available_after_decision is True
    # Evidence and snapshot ids are carried on every row.
    assert len(june.facts) == 5
    assert june.snapshot_ids == september.snapshot_ids
    # D35: the join ran on a persistent WP1 release; its exact id is on the row (no free label).
    assert june.release_id is not None
    assert june.release_id.startswith("statement_version@sec-audit-")
    assert june.release_id == september.release_id == january.release_id
    assert june.policy_snapshot_id is not None
    assert june.original_vintage_missing is False


def test_the_audit_runs_the_same_wp7_join_rows_it_returns(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    # Both availability paths: June 28 close is before the amendment is available and after the
    # original is available.
    for availability in (acceptance(), FilingDateAvailability()):
        (row,) = run_audit(sec_store, clock, requests_for(JUNE_CLOSE), availability)
        v1, v2 = row.versions
        assert v1.available_at <= JUNE_CLOSE < v2.available_at


def test_the_acceptance_path_audit_uses_the_d9_availability_of_the_acceptance_date(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    # D60: no operational delay; accepted Tue 2024-02-20 15:30Z and Thu 2024-08-15 14:00Z.
    (row,) = run_audit(sec_store, clock, requests_for(JUNE_CLOSE), acceptance())
    assert [v.available_at for v in row.versions] == [
        datetime(2024, 2, 21, 21, 0, tzinfo=UTC),
        datetime(2024, 8, 16, 20, 0, tzinfo=UTC),
    ]


def test_an_item_that_cannot_be_audited_is_an_error_row_not_an_abort(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    requests = [
        AuditRequest(CIK, SE, FY2023, JUNE_CLOSE),
        AuditRequest(CIK, ConceptRef("us-gaap", "NoSuchTag", "USD"), FY2023, JUNE_CLOSE),
        AuditRequest(CIK, SE, FiscalPeriodSpec(date(2022, 12, 31)), JUNE_CLOSE),
        AuditRequest(CIK, SE, FiscalPeriodSpec(date(1998, 12, 31)), JUNE_CLOSE),
    ]
    ok, bad_tag, bad_period, placeholder = run_audit(sec_store, clock, requests, acceptance())
    assert ok.status == "selected"
    assert bad_tag.status == "error"
    assert bad_tag.detail == "ConceptNotFoundError"
    assert bad_period.status == "error"
    assert bad_period.detail == "PeriodNotFoundError"
    # 1998 has a placeholder acceptance time: refused on the acceptance path ...
    assert placeholder.status == "error"
    assert placeholder.detail == "AcceptanceNotFoundError"
    assert placeholder.message is not None
    assert "placeholder_midnight_et" in placeholder.message
    # ... but not on the filing-date path.
    (dated,) = run_audit(sec_store, clock, [requests[3]], FilingDateAvailability())
    assert dated.status == "selected"
    assert dated.pit is not None
    assert dated.pit.value == Decimal(40_000_000)


def test_filing_audit_requires_availability_publisher_and_context(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    with open_session(sec_store, SecServer(), clock) as session:
        context = acquire_filing_context(
            sec_store,
            session,
            cik=CIK,
            requests=requests_for(JUNE_CLOSE),
            adapter_commit=COMMIT,
            now=fixed_now,
        )
    publish = publisher(sec_store)
    with pytest.raises(TypeError, match="availability"):
        filing_audit(
            requests_for(JUNE_CLOSE),
            contexts={CIK: context},
            availability=None,  # type: ignore[arg-type]
            publish_rows=publish,
        )
    with pytest.raises(TypeError):
        filing_audit(requests_for(JUNE_CLOSE), contexts={CIK: context}, availability=acceptance())  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="no context"):
        filing_audit(
            requests_for(JUNE_CLOSE),
            contexts={},
            availability=FilingDateAvailability(),
            publish_rows=publish,
        )
    first = filing_audit(
        requests_for(JUNE_CLOSE),
        contexts={CIK: context},
        availability=acceptance(),
        publish_rows=publish,
    )
    second = filing_audit(
        requests_for(JUNE_CLOSE),
        contexts={CIK: context},
        availability=acceptance(),
        publish_rows=publish,
    )
    assert first == second  # identical rows reuse the same immutable release


def test_audit_request_validation() -> None:
    with pytest.raises(ValueError, match="UTC"):
        AuditRequest(CIK, SE, FY2023, datetime(2024, 6, 28, 20, 0))
    with pytest.raises(ValueError, match="cik"):
        AuditRequest("../1", SE, FY2023, JUNE_CLOSE)
    assert AuditRequest(320193, SE, FY2023, JUNE_CLOSE).cik == "0000320193"  # type: ignore[arg-type]


def test_audit_json_is_canonical_exact_and_free_of_the_user_agent(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    rows = run_audit(sec_store, clock, requests_for(JUNE_CLOSE, SEPTEMBER_CLOSE), acceptance())
    text = filing_audit_json(rows)
    assert text == filing_audit_json(rows)
    parsed = json.loads(text)
    assert parsed[0]["pit"]["value"] == "100000000"
    assert parsed[0]["latest"]["value"] == "80000000"
    assert parsed[0]["pit"]["accepted_at_utc"] == "2024-02-20T15:30:00.000000Z"
    assert parsed[0]["request"]["decision_utc"] == "2024-06-28T20:00:00.000000Z"
    assert parsed[0]["request"]["fiscal_period"]["period_end"] == "2023-12-31"
    assert parsed[0]["facts"][0]["role"] == "excluded_form"
    assert UA_MARKER not in text
    assert UA_EMAIL_PART not in text


def test_run_filing_audit_companyconcept_needs_one_concept_per_cik(
    sec_store: SnapshotStore, clock: FakeClock
) -> None:
    mixed = [
        AuditRequest(CIK, SE, FY2023, JUNE_CLOSE),
        AuditRequest(CIK, ConceptRef("us-gaap", "Assets", "USD"), FY2023, JUNE_CLOSE),
    ]
    with (
        open_session(sec_store, SecServer(), clock) as session,
        pytest.raises(ValueError, match="exactly one concept"),
    ):
        run_filing_audit(
            sec_store,
            session,
            mixed,
            availability=FilingDateAvailability(),
            adapter_commit=COMMIT,
            normalized_root=sec_store.raw_root.parent / "normalized",
            facts_source="companyconcept",
            now=fixed_now,
        )


# ----------------------------------------------------------------------------------------------
# The User-Agent never leaks
# ----------------------------------------------------------------------------------------------


def _everything_on_disk(root: Path) -> Iterator[tuple[Path, bytes]]:
    for path in sorted(root.rglob("*")):
        if path.is_file():
            yield path, path.read_bytes()


@pytest.mark.parametrize("scenario", ["success", "http_404", "retry_exhausted", "parse_failure"])
def test_user_agent_never_appears_in_logs_exceptions_manifests_or_registry(
    sec_store: SnapshotStore,
    clock: FakeClock,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    scenario: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    overrides: dict[str, object] = {}
    if scenario == "http_404":
        overrides = {SUBMISSIONS_URL: (404, {}, b"")}
    elif scenario == "retry_exhausted":
        overrides = {FACTS_URL: (503, {}, b"")}
    elif scenario == "parse_failure":
        overrides = {FACTS_URL: (200, {}, b"{not json")}
    server = SecServer(overrides)  # type: ignore[arg-type]
    errors: list[BaseException] = []
    with open_session(sec_store, server, clock) as session:
        try:
            run_filing_audit(
                sec_store,
                session,
                requests_for(JUNE_CLOSE),
                availability=acceptance(),
                adapter_commit=COMMIT,
                normalized_root=sec_store.raw_root.parent / "normalized",
                now=fixed_now,
            )
        except Exception as exc:
            errors.append(exc)
    assert bool(errors) == (scenario != "success")
    for exc in errors:
        for rendering in (str(exc), repr(exc)):
            assert UA_MARKER not in rendering
            assert UA_EMAIL_PART not in rendering
        assert UA_EMAIL_PART not in "".join(f"{a!r}" for a in exc.args)
    assert UA_MARKER not in caplog.text
    assert UA_EMAIL_PART not in caplog.text
    assert any(record.name.startswith("aiquant.adapters") for record in caplog.records)
    for path, content in _everything_on_disk(tmp_path):
        assert UA_EMAIL_PART.encode() not in content, path


def test_the_snapshot_record_and_manifest_never_hold_the_user_agent(
    sec_store: SnapshotStore, clock: FakeClock, tmp_path: Path
) -> None:
    server = SecServer()
    with open_session(sec_store, server, clock) as session:
        context = acquire_filing_context(
            sec_store, session, cik=CIK, requests=[], adapter_commit=COMMIT, now=fixed_now
        )
    for snapshot_id in (*context.snapshot_ids, session.policy.snapshot_id):
        snapshot = sec_store.get_snapshot(snapshot_id)
        for value in (
            snapshot.url,
            snapshot.coverage,
            snapshot.license_note,
            snapshot.schema_version,
            snapshot.adapter_commit,
            snapshot.provider,
        ):
            assert UA_EMAIL_PART not in value
        manifest = sec_store.snapshot_path(snapshot_id).parent / "manifest.json"
        assert UA_EMAIL_PART not in manifest.read_text()
    registry_file = tmp_path / "registry.sqlite"
    assert registry_file.is_file()
    assert UA_EMAIL_PART.encode() not in registry_file.read_bytes()


# ----------------------------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------------------------


def cli_args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "--cik",
        CIK,
        "--tag",
        "StockholdersEquity",
        "--unit",
        "USD",
        "--period-end",
        "2023-12-31",
        "--decision-utc",
        "2024-06-28T20:00:00Z",
        "--decision-utc",
        "2024-09-30T20:00:00Z",
        "--registry",
        str(tmp_path / "cli.sqlite"),
        "--raw-root",
        str(tmp_path / "cli_raw"),
        "--normalized-root",
        str(tmp_path / "cli_normalized"),
        "--repo-root",
        str(REPO_ROOT),
        "--allow-dirty",
        *extra,
    ]


def test_cli_refuses_without_a_user_agent_before_any_network_access(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    server = SecServer()
    for env in ({}, {"SEC_USER_AGENT": ""}, {"SEC_USER_AGENT": "   "}):
        status = sec_edgar.main(
            cli_args(tmp_path, "--availability", "filing-date"),
            env=env,
            transport=transport_for(server),
        )
        assert status == 2
    assert server.calls == []
    assert "SEC_USER_AGENT" in capsys.readouterr().err
    assert not (tmp_path / "cli.sqlite").exists()


@pytest.mark.parametrize(
    "extra",
    [
        ("--availability", "acceptance", "--operational-delay-hours", "0"),
        ("--availability", "acceptance", "--operational-delay-hours", "720"),
        ("--availability", "filing-date", "--operational-delay-hours", "24"),
        ("--availability", "acceptance", "--operational-delay-hours=0"),
        ("--availability", "acceptance", "--decision-schedule", "month_end_close"),
    ],
)
def test_cli_rejects_the_removed_operational_delay_and_schedule_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], extra: tuple[str, ...]
) -> None:
    """D60: no number (operational delay) can be supplied on any production path."""
    server = SecServer()
    with pytest.raises(SystemExit) as excinfo:
        sec_edgar.main(
            cli_args(tmp_path, *extra),
            env={"SEC_USER_AGENT": UA_MARKER},
            transport=transport_for(server),
        )
    assert excinfo.value.code == 2
    assert server.calls == []
    assert "unrecognized arguments" in capsys.readouterr().err


def test_cli_help_does_not_offer_an_operational_delay(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        sec_edgar.main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "--availability" in out
    assert "operational-delay" not in out
    assert "--decision-schedule" not in out


def test_cli_acceptance_path_needs_no_further_arguments(tmp_path: Path, clock: FakeClock) -> None:
    server = SecServer()
    status = sec_edgar.main(
        cli_args(tmp_path, "--availability", "acceptance"),
        env={"SEC_USER_AGENT": UA_MARKER},
        transport=transport_for(server),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=fixed_now,
    )
    assert status == 0


def test_cli_rejects_bad_arguments_without_network_access(tmp_path: Path) -> None:
    server = SecServer()
    status = sec_edgar.main(
        [
            "--cik",
            "../1",
            "--tag",
            "StockholdersEquity",
            "--unit",
            "USD",
            "--period-end",
            "2023-12-31",
            "--decision-utc",
            "2024-06-28T20:00:00Z",
            "--availability",
            "filing-date",
            "--repo-root",
            str(REPO_ROOT),
            "--allow-dirty",
        ],
        env={"SEC_USER_AGENT": UA_MARKER},
        transport=transport_for(server),
    )
    assert status == 2
    assert server.calls == []
    with pytest.raises(SystemExit):
        sec_edgar.main(
            [
                "--cik",
                CIK,
                "--tag",
                "T",
                "--unit",
                "USD",
                "--period-end",
                "2023-12-31",
                "--decision-utc",
                "2024-06-28T20:00:00",
                "--availability",
                "filing-date",
            ],
            env={"SEC_USER_AGENT": UA_MARKER},
        )


@pytest.mark.parametrize(
    "extra",
    [
        ("--availability", "filing-date"),
        ("--availability", "acceptance"),
    ],
    ids=["filing-date", "acceptance"],
)
def test_cli_end_to_end_prints_evidence_and_writes_json_without_the_user_agent(
    tmp_path: Path,
    clock: FakeClock,
    capsys: pytest.CaptureFixture[str],
    extra: tuple[str, ...],
) -> None:
    server = SecServer()
    out = tmp_path / "audit.json"
    status = sec_edgar.main(
        cli_args(tmp_path, *extra, "--out", str(out)),
        env={"SEC_USER_AGENT": UA_MARKER},
        transport=transport_for(server),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=fixed_now,
    )
    captured = capsys.readouterr()
    assert status == 0, captured.err
    assert UA_MARKER not in captured.out + captured.err
    assert UA_EMAIL_PART not in captured.out + captured.err
    assert "stated (verbatim): Current max request rate: 10 requests/second." in captured.out
    assert "configured 4 requests/second" in captured.out
    assert f"accn={A_10K}" in captured.out
    assert f"accn={A_10KA}" in captured.out
    assert "PIT value=100000000" in captured.out
    assert "PIT value=80000000" in captured.out
    assert "snapshot sec-" in captured.out
    rows = json.loads(out.read_text())
    assert [r["pit"]["value"] for r in rows] == ["100000000", "80000000"]
    assert UA_EMAIL_PART not in out.read_text()
    for call in server.calls:
        assert call.headers["user-agent"] == UA_MARKER


def test_cli_reports_failure_with_exit_1_and_no_secret(
    tmp_path: Path, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    server = SecServer({SUBMISSIONS_URL: (404, {}, b"")})
    status = sec_edgar.main(
        cli_args(tmp_path, "--availability", "filing-date"),
        env={"SEC_USER_AGENT": UA_MARKER},
        transport=transport_for(server),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=fixed_now,
    )
    captured = capsys.readouterr()
    assert status == 1
    assert "FAILED: HttpStatusError" in captured.err
    assert UA_EMAIL_PART not in captured.out + captured.err


def test_cli_companyconcept_source(
    tmp_path: Path, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    server = SecServer()
    status = sec_edgar.main(
        cli_args(tmp_path, "--availability", "filing-date", "--facts-source", "companyconcept"),
        env={"SEC_USER_AGENT": UA_MARKER},
        transport=transport_for(server),
        monotonic=clock.monotonic,
        sleep=clock.sleep,
        now=fixed_now,
    )
    assert status == 0, capsys.readouterr().err
    assert CONCEPT_URL in server.urls


# ----------------------------------------------------------------------------------------------
# The User-Agent must identify the operator (email-like token, no stray quotes)
# ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "agent",
    [
        "Eray",
        "Eray Arda",
        "Name Surname",
        "someone@localhost",
        '"Name Surname n@d.example"',
        "x n@d.example'",
    ],
)
def test_a_user_agent_without_an_email_like_token_or_with_stray_quotes_is_refused(
    sec_store: SnapshotStore, clock: FakeClock, agent: str
) -> None:
    server = SecServer()
    with pytest.raises(ValueError, match="user_agent") as caught:
        open_session(sec_store, server, clock, user_agent=agent)
    assert agent not in str(caught.value)
    assert server.calls == []


def test_the_cli_refuses_a_truncated_user_agent_before_any_network_access(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    server = SecServer()
    status = sec_edgar.main(
        cli_args(tmp_path, "--availability", "filing-date"),
        env={"SEC_USER_AGENT": "Zeta"},
        transport=transport_for(server),
    )
    assert status == 2
    assert server.calls == []
    captured = capsys.readouterr()
    assert "email-like" in captured.err
    assert "Zeta" not in captured.err.replace("SEC_USER_AGENT", "")


def test_a_real_looking_user_agent_is_accepted() -> None:
    assert sec_edgar.require_identifying_user_agent("Name Surname name@example.org") == (
        "Name Surname name@example.org"
    )
    assert sec_edgar.require_identifying_user_agent("Org admin@example.co.uk")
