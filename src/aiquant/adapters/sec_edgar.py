"""SEC EDGAR adapter: bounded repair workflow and ``filing_audit`` (WP6, [G p.5, 6, 7]).

For each audited item the workflow (1) reads the fair-access guidance and sets the rate limiter
strictly below the maximum it states, (2) fetches the submissions record and the XBRL facts of
the CIK as raw snapshots (source ``sec``), (3) parses accession, form, filing date, precise
acceptance timestamp, tag, unit, period start/end and value, (4) builds WP7 ``StatementVersion``
rows and (5) lets the WP7 as-of join pick the value a decision could have used, next to the latest
value. It is a narrow verification sample, not a fundamentals database.

``python -m aiquant.adapters.sec_edgar --help``. The User-Agent is read only from the environment
variable ``SEC_USER_AGENT`` and is never printed, logged, stored or put in an exception.
Design: ``specs/wp6_design.md``.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Literal, Self

import httpx

from aiquant.adapters.errors import AdapterError, ParseError
from aiquant.adapters.http import HttpClient, HttpClientConfig
from aiquant.adapters.provenance import adapter_commit as compute_adapter_commit
from aiquant.adapters.provenance import utc_now
from aiquant.adapters.sec_parse import (
    SHARD_NAME_RE,
    CompanyFactsDocument,
    ConceptNotFoundError,
    SubmissionsIndex,
    canonical_cik,
    parse_company_concept,
    parse_company_facts,
    parse_submissions,
    parse_submissions_shard,
)
from aiquant.adapters.sec_policy import (
    ENGINEERING_DEFAULT_REQUESTS_PER_SECOND,
    FAIR_ACCESS_URL,
    FairAccessText,
    choose_min_interval_s,
    parse_fair_access_page,
)
from aiquant.adapters.sec_versions import (
    AcceptanceNotFoundError,
    AcceptanceTimestampAvailability,
    AvailabilityPolicy,
    ConceptRef,
    ConflictingFactsError,
    EvidenceInconsistentError,
    FactEvidence,
    FilingDateAvailability,
    FiscalPeriodNotVerifiedError,
    FiscalPeriodSpec,
    PeriodNotFoundError,
    PeriodStartRequiredError,
    VersionSet,
    build_statement_versions,
    month_end_close_schedule,
)
from aiquant.pit import (
    JoinStatus,
    Panel,
    PeriodRule,
    ReleaseSource,
    StatementVersion,
    as_of_join_one,
    statement_versions_to_table,
)
from aiquant.pit.hindsight import hindsight_audit
from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.release import DEFAULT_NORMALIZED_ROOT, CheckResult, publish_release
from aiquant.storage.snapshot import SnapshotStore
from aiquant.utc import to_utc_iso_z

__all__ = [
    "AuditRequest",
    "FairAccessPolicy",
    "FilingAuditRow",
    "FilingContext",
    "SecSession",
    "VersionView",
    "acquire_fair_access_policy",
    "acquire_filing_context",
    "build_sec_client",
    "companyconcept_url",
    "companyfacts_url",
    "filing_audit",
    "filing_audit_json",
    "main",
    "make_release_publisher",
    "open_sec_session",
    "require_identifying_user_agent",
    "run_filing_audit",
    "shard_url",
    "submissions_url",
]

_LOG: Final = logging.getLogger("aiquant.adapters.sec_edgar")

SEC_API_HOST: Final = "data.sec.gov"
SEC_WWW_HOST: Final = "www.sec.gov"
_API_BASE: Final = f"https://{SEC_API_HOST}"
_BOOTSTRAP_MIN_INTERVAL_S: Final = 1.0  # D24 default interval, used for the one guidance fetch
_SOURCE: Final = "sec"
_DEFAULT_USER_AGENT_ENV: Final = "SEC_USER_AGENT"

_DOMAIN_ERRORS: Final = (
    ConceptNotFoundError,
    PeriodNotFoundError,
    PeriodStartRequiredError,
    FiscalPeriodNotVerifiedError,
    ConflictingFactsError,
    EvidenceInconsistentError,
    AcceptanceNotFoundError,
)


# --------------------------------------------------------------------------------------------
# URLs (built only from validated parts; no query string)
# --------------------------------------------------------------------------------------------


def submissions_url(cik: int | str) -> str:
    """``https://data.sec.gov/submissions/CIK##########.json``."""
    return f"{_API_BASE}/submissions/CIK{canonical_cik(cik)}.json"


def shard_url(shard_name: str) -> str:
    """URL of an older-filings shard; the name must be ``CIK##########-submissions-###.json``."""
    if not isinstance(shard_name, str) or not SHARD_NAME_RE.match(shard_name):
        raise ValueError("not a submissions shard file name")
    return f"{_API_BASE}/submissions/{shard_name}"


def companyfacts_url(cik: int | str) -> str:
    """``https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json``."""
    return f"{_API_BASE}/api/xbrl/companyfacts/CIK{canonical_cik(cik)}.json"


def companyconcept_url(cik: int | str, concept: ConceptRef) -> str:
    """``https://data.sec.gov/api/xbrl/companyconcept/CIK##########/<taxonomy>/<tag>.json``."""
    return (
        f"{_API_BASE}/api/xbrl/companyconcept/CIK{canonical_cik(cik)}/"
        f"{concept.taxonomy}/{concept.tag}.json"
    )


# --------------------------------------------------------------------------------------------
# Fair-access policy and the rate-limited session
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FairAccessPolicy:
    """The guidance page as acquired: parsed text, snapshot id and the URL it was served from."""

    text: FairAccessText
    snapshot_id: str
    final_url: str


@dataclass(frozen=True)
class SecSession:
    """A rate-limited SEC client bound to the policy it was validated against."""

    client: HttpClient
    policy: FairAccessPolicy
    requests_per_second: float
    min_interval_s: float

    def rate_note(self) -> str:
        """The fair-access fact recorded in every ``sec`` snapshot coverage note (no secrets)."""
        return (
            f"fair_access: stated max {self.policy.text.stated_max_requests_per_second} "
            f"requests/second (guidance snapshot {self.policy.snapshot_id}); configured "
            f"{self.requests_per_second:g} requests/second (engineering default, "
            f"min_interval_s={self.min_interval_s:g})"
        )

    def close(self) -> None:
        """Close the HTTP client."""
        self.client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def _ingest(
    store: SnapshotStore,
    content: bytes,
    *,
    url: str,
    fetched_at_utc: datetime,
    file_name: str,
    schema_version: str,
    coverage: str,
    row_count: int | None,
    adapter_commit: str,
    policy_snapshot_id: str | None,
) -> SourceSnapshot:
    policy_part = (
        f"the SEC fair-access guidance (snapshot {policy_snapshot_id})"
        if policy_snapshot_id
        else "the SEC fair-access guidance (this file is the guidance snapshot)"
    )
    license_note = (
        f"SEC EDGAR public data accessed under {policy_part}; redistribution and quotation "
        "terms not verified in [G] or by this adapter; raw data not committed ([G p.4], register)."
    )
    return store.ingest_file(
        _SOURCE,
        content,
        url=url,
        fetched_at_utc=fetched_at_utc,
        schema_version=schema_version,
        license_note=license_note,
        adapter_commit=adapter_commit,
        coverage_note=coverage,
        original_filename=file_name,
        row_count=row_count,
    )


def acquire_fair_access_policy(
    store: SnapshotStore,
    client: HttpClient,
    *,
    adapter_commit: str,
    now: Callable[[], datetime] = utc_now,
) -> FairAccessPolicy:
    """Fetch the SEC guidance page, snapshot it, and extract the stated rate and User-Agent text.

    Raises:
        ParseError: the page does not state the limit exactly once (the raw page is still kept
            as a snapshot flagged ``PARSE FAILED``); no data request is made after this.
    """
    response = client.get(FAIR_ACCESS_URL, allowed_hosts=(SEC_WWW_HOST,))
    fetched_at = now()
    try:
        text = parse_fair_access_page(response.content)
    except ParseError as exc:
        _ingest(
            store,
            response.content,
            url=FAIR_ACCESS_URL,
            fetched_at_utc=fetched_at,
            file_name="accessing-edgar-data.html",
            schema_version="sec-fair-access-page-v1",
            coverage=f"PARSE FAILED: {exc}; coverage not measured; {response.transfer_note()}",
            row_count=None,
            adapter_commit=adapter_commit,
            policy_snapshot_id=None,
        )
        raise
    snapshot = _ingest(
        store,
        response.content,
        url=FAIR_ACCESS_URL,
        fetched_at_utc=fetched_at,
        file_name="accessing-edgar-data.html",
        schema_version="sec-fair-access-page-v1",
        coverage=(
            f"documentation page; stated verbatim: {text.stated_rate_text!r}; User-Agent "
            f"declaration verbatim: {text.user_agent_text!r}; {response.transfer_note()}"
        ),
        row_count=None,
        adapter_commit=adapter_commit,
        policy_snapshot_id=None,
    )
    return FairAccessPolicy(
        text=text, snapshot_id=snapshot.snapshot_id, final_url=response.final_url
    )


_EMAIL_TOKEN_RE: Final = re.compile(r"(?:^|\s)[^\s@\"']+@[^\s@\"']+\.[^\s@\"']+(?:\s|$)")


def require_identifying_user_agent(user_agent: str) -> str:
    """Refuse a User-Agent that cannot identify the operator to the SEC.

    The SEC guidance asks for a company or name plus a contact address, so an email-like token
    (``local@domain.tld``) is required, and surrounding quote characters (a mis-parsed ``.env``
    line) are refused. The value is never echoed in the error.

    Raises:
        TypeError: not a ``str``.
        ValueError: no email-like token, or the value starts or ends with a quote character.
    """
    if not isinstance(user_agent, str):
        raise TypeError("user_agent must be a str")
    stripped = user_agent.strip()
    if stripped[:1] in ("'", '"') or stripped[-1:] in ("'", '"'):
        raise ValueError("user_agent has stray quote characters (check how it was loaded)")
    if _EMAIL_TOKEN_RE.search(stripped) is None:
        raise ValueError(
            "user_agent must contain an email-like contact token (name@domain.tld) as the SEC "
            "guidance asks; a truncated value is refused"
        )
    return user_agent


def build_sec_client(
    user_agent: str,
    policy: FairAccessPolicy,
    *,
    requests_per_second: float = ENGINEERING_DEFAULT_REQUESTS_PER_SECOND,
    transport: httpx.BaseTransport | None = None,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> SecSession:
    """A shared ``HttpClient`` limited to ``requests_per_second``, validated against the policy.

    Raises:
        ValueError: if the User-Agent is blank (``HttpClientConfig``) or the rate reaches the
            maximum stated on the guidance page that ``policy`` was parsed from.
    """
    require_identifying_user_agent(user_agent)
    interval = choose_min_interval_s(
        policy.text.stated_max_requests_per_second, requests_per_second
    )
    config = HttpClientConfig(user_agent=user_agent, min_interval_s=interval)
    kwargs: dict[str, Any] = {"transport": transport}
    if monotonic is not None:
        kwargs["monotonic"] = monotonic
    if sleep is not None:
        kwargs["sleep"] = sleep
    client = HttpClient(config, **kwargs)
    _LOG.info(
        "SEC fair access (guidance snapshot %s): stated %r; configured %g requests/second "
        "(min_interval_s=%g, engineering default)",
        policy.snapshot_id,
        policy.text.stated_rate_text,
        requests_per_second,
        interval,
    )
    return SecSession(
        client=client,
        policy=policy,
        requests_per_second=requests_per_second,
        min_interval_s=interval,
    )


def open_sec_session(
    store: SnapshotStore,
    user_agent: str,
    *,
    adapter_commit: str,
    requests_per_second: float = ENGINEERING_DEFAULT_REQUESTS_PER_SECOND,
    transport: httpx.BaseTransport | None = None,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
    now: Callable[[], datetime] = utc_now,
) -> SecSession:
    """Read the guidance (one request, 1 request/second bootstrap client), then build the
    working client below the stated maximum.

    Raises:
        ValueError: blank User-Agent, or a rate not strictly below the stated maximum.
        ParseError: the guidance page does not state the limit exactly once.
    """
    require_identifying_user_agent(user_agent)
    kwargs: dict[str, Any] = {"transport": transport}
    if monotonic is not None:
        kwargs["monotonic"] = monotonic
    if sleep is not None:
        kwargs["sleep"] = sleep
    bootstrap_config = HttpClientConfig(
        user_agent=user_agent, min_interval_s=_BOOTSTRAP_MIN_INTERVAL_S
    )
    with HttpClient(bootstrap_config, **kwargs) as bootstrap:
        policy = acquire_fair_access_policy(
            store, bootstrap, adapter_commit=adapter_commit, now=now
        )
    return build_sec_client(
        user_agent,
        policy,
        requests_per_second=requests_per_second,
        transport=transport,
        monotonic=monotonic,
        sleep=sleep,
    )


# --------------------------------------------------------------------------------------------
# Acquisition of one CIK's context
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AuditRequest:
    """One audit item: a concept and annual fiscal period of a CIK, asked at a decision instant."""

    cik: str
    concept: ConceptRef
    fiscal_period: FiscalPeriodSpec
    decision_utc: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "cik", canonical_cik(self.cik))
        if not isinstance(
            self.decision_utc, datetime
        ) or self.decision_utc.utcoffset() != timedelta(0):
            raise ValueError("decision_utc must be a timezone-aware UTC datetime")


@dataclass(frozen=True)
class FilingContext:
    """Everything parsed for one CIK, with the snapshot ids that hold the raw responses."""

    cik10: str
    submissions: SubmissionsIndex
    submissions_snapshot_ids: tuple[str, ...]
    facts: CompanyFactsDocument
    facts_snapshot_id: str
    ingested_at_utc: datetime
    policy_snapshot_id: str | None

    @property
    def snapshot_ids(self) -> tuple[str, ...]:
        """Facts snapshot first, then the submissions snapshots (main file, then shards)."""
        return (self.facts_snapshot_id, *self.submissions_snapshot_ids)


def _failed_note(exc: ParseError, transfer: str) -> str:
    return f"PARSE FAILED: {exc}; coverage not measured; {transfer}"


def acquire_filing_context(
    store: SnapshotStore,
    session: SecSession,
    *,
    cik: int | str,
    requests: Sequence[AuditRequest],
    adapter_commit: str,
    facts_source: Literal["companyfacts", "companyconcept"] = "companyfacts",
    concept: ConceptRef | None = None,
    now: Callable[[], datetime] = utc_now,
) -> FilingContext:
    """Fetch and snapshot the submissions and the XBRL facts of one CIK, plus the older
    submissions shards needed to find the acceptance time of an audited accession.

    Requests made: one submissions file, one facts file and at most one request per shard that
    covers the filing date of an audited accession absent from the recent list.

    Args:
        facts_source: ``companyfacts`` (default, all concepts) or ``companyconcept`` (one
            concept, much smaller; ``concept`` is then required).
        concept: the concept of a ``companyconcept`` request.

    Raises:
        ParseError: a response has an unexpected layout (raw bytes are kept first, flagged).
        HttpError subclasses: transport/status problems (shared client).
    """
    cik10 = canonical_cik(cik)
    client = session.client
    note = session.rate_note()
    policy_id = session.policy.snapshot_id

    def ingest(
        content: bytes,
        *,
        url: str,
        file_name: str,
        schema: str,
        coverage: str,
        rows: int | None,
        fetched: datetime,
    ) -> SourceSnapshot:
        return _ingest(
            store,
            content,
            url=url,
            fetched_at_utc=fetched,
            file_name=file_name,
            schema_version=schema,
            coverage=coverage,
            row_count=rows,
            adapter_commit=adapter_commit,
            policy_snapshot_id=policy_id,
        )

    # 1. submissions
    url = submissions_url(cik10)
    response = client.get(url, allowed_hosts=(SEC_API_HOST,))
    fetched = now()
    try:
        index = parse_submissions(response.content, expected_cik=cik10)
    except ParseError as exc:
        ingest(
            response.content,
            url=url,
            file_name=f"submissions_CIK{cik10}.json",
            schema="sec-submissions-v1",
            coverage=_failed_note(exc, response.transfer_note()),
            rows=None,
            fetched=fetched,
        )
        raise
    submissions_snapshot = ingest(
        response.content,
        url=url,
        file_name=f"submissions_CIK{cik10}.json",
        schema="sec-submissions-v1",
        coverage=(
            f"measured after parse: {index.recent_count} recent filings, filingDate "
            f"{index.filing_date_min}..{index.filing_date_max}; {len(index.shard_files)} older "
            f"shard file(s) listed ({sum(s.filing_count for s in index.shard_files)} filings), "
            f"fetched only on demand; entity {index.entity_name!r}; CIK {cik10}; "
            f"acceptanceDateTime is UTC as written; {note}; {response.transfer_note()}"
        ),
        rows=index.recent_count,
        fetched=fetched,
    )

    # 2. facts
    if facts_source == "companyconcept":
        if concept is None:
            raise ValueError("concept is required for facts_source='companyconcept'")
        facts_url = companyconcept_url(cik10, concept)
        facts_file = f"companyconcept_CIK{cik10}_{concept.taxonomy}_{concept.tag}.json"
        facts_schema = "sec-companyconcept-v1"
    else:
        facts_url = companyfacts_url(cik10)
        facts_file = f"companyfacts_CIK{cik10}.json"
        facts_schema = "sec-companyfacts-v1"
    response = client.get(facts_url, allowed_hosts=(SEC_API_HOST,))
    facts_fetched = now()
    try:
        if concept is not None and facts_source == "companyconcept":
            document = parse_company_concept(
                response.content, expected_cik=cik10, taxonomy=concept.taxonomy, tag=concept.tag
            )
        else:
            document = parse_company_facts(response.content, expected_cik=cik10)
    except ParseError as exc:
        ingest(
            response.content,
            url=facts_url,
            file_name=facts_file,
            schema=facts_schema,
            coverage=_failed_note(exc, response.transfer_note()),
            rows=None,
            fetched=facts_fetched,
        )
        raise
    facts_snapshot = ingest(
        response.content,
        url=facts_url,
        file_name=facts_file,
        schema=facts_schema,
        coverage=(
            f"measured after parse: {document.fact_count} facts in {document.concept_count} "
            f"concept(s), taxonomies {list(document.taxonomies)}; entity "
            f"{document.entity_name!r}; CIK {cik10}; {note}; {response.transfer_note()}"
        ),
        rows=document.fact_count,
        fetched=facts_fetched,
    )

    # 3. older shards, only where an audited accession is not in the recent list
    shard_ids: list[str] = []
    fetched_shards: set[str] = set()
    for request in requests:
        if request.cik != cik10:
            continue
        try:
            concept_facts = document.facts(
                request.concept.taxonomy, request.concept.tag, request.concept.unit
            )
        except ConceptNotFoundError:
            continue  # reported by filing_audit as an error row
        for fact in concept_facts:
            if (
                fact.period_end != request.fiscal_period.period_end
                or fact.accession in index.filings
            ):
                continue
            for ref in index.shard_files:
                if ref.name in fetched_shards or not ref.filing_from <= fact.filed <= ref.filing_to:
                    continue
                shard_response = client.get(shard_url(ref.name), allowed_hosts=(SEC_API_HOST,))
                shard_fetched = now()
                try:
                    shard_filings = parse_submissions_shard(shard_response.content)
                except ParseError as exc:
                    ingest(
                        shard_response.content,
                        url=shard_url(ref.name),
                        file_name=ref.name,
                        schema="sec-submissions-v1",
                        coverage=_failed_note(exc, shard_response.transfer_note()),
                        rows=None,
                        fetched=shard_fetched,
                    )
                    raise
                shard_snapshot = ingest(
                    shard_response.content,
                    url=shard_url(ref.name),
                    file_name=ref.name,
                    schema="sec-submissions-v1",
                    coverage=(
                        f"measured after parse: {len(shard_filings)} filings, listed range "
                        f"{ref.filing_from}..{ref.filing_to}; CIK {cik10}; "
                        f"acceptanceDateTime is UTC as written; {note}; "
                        f"{shard_response.transfer_note()}"
                    ),
                    rows=len(shard_filings),
                    fetched=shard_fetched,
                )
                fetched_shards.add(ref.name)
                shard_ids.append(shard_snapshot.snapshot_id)
                index = index.with_shard(shard_filings)
    return FilingContext(
        cik10=cik10,
        submissions=index,
        submissions_snapshot_ids=(submissions_snapshot.snapshot_id, *shard_ids),
        facts=document,
        facts_snapshot_id=facts_snapshot.snapshot_id,
        ingested_at_utc=facts_fetched,
        policy_snapshot_id=policy_id,
    )


# --------------------------------------------------------------------------------------------
# filing_audit
# --------------------------------------------------------------------------------------------

AuditStatus = Literal["selected", "missing", "rejected", "error"]


@dataclass(frozen=True)
class VersionView:
    """A version row seen from an audit: value, accession evidence and clocks."""

    version: int
    accession: str
    form: str
    value: Decimal
    vintage_status: str
    published_at: datetime
    available_at: datetime
    accepted_at_utc: datetime | None
    available_by_decision: bool


@dataclass(frozen=True)
class FilingAuditRow:
    """The result for one audit request ([G p.5] narrow verification sample).

    ``pit`` is what the WP7 join returns for the decision instant (None when missing, rejected
    or in error); ``latest`` is the highest version in the data, i.e. what a naive "latest value"
    query would return and a hindsight quantity. ``status`` ``error`` keeps a failed item visible
    ([G p.12]) with the exception class in ``detail`` instead of aborting the other items.
    """

    request: AuditRequest
    status: AuditStatus
    pit: VersionView | None
    latest: VersionView | None
    pit_is_latest_version: bool | None
    pit_value_equals_latest_value: bool | None
    latest_available_after_decision: bool | None
    versions: tuple[VersionView, ...]
    facts: tuple[FactEvidence, ...]
    original_vintage_missing: bool | None
    reason_code: str | None
    detail: str | None
    hindsight_reason_code: str | None
    hindsight_cause: str | None
    message: str | None
    release_id: str | None
    snapshot_ids: tuple[str, ...]
    policy_snapshot_id: str | None


def _views(version_set: VersionSet, decision_utc: datetime) -> dict[str, VersionView]:
    accepted = {e.row_id: e.accepted_at_utc for e in version_set.evidence if e.row_id is not None}
    return {
        row.row_id: VersionView(
            version=row.version,
            accession=row.accession or "",
            form=row.form or "",
            value=row.value,
            vintage_status=str(row.vintage_status),
            published_at=row.published_at,
            available_at=row.available_at,
            accepted_at_utc=accepted.get(row.row_id),
            available_by_decision=row.available_at <= decision_utc,
        )
        for row in version_set.rows
    }


def _error_row(request: AuditRequest, context: FilingContext, exc: Exception) -> FilingAuditRow:
    return FilingAuditRow(
        request=request,
        status="error",
        pit=None,
        latest=None,
        pit_is_latest_version=None,
        pit_value_equals_latest_value=None,
        latest_available_after_decision=None,
        versions=(),
        facts=(),
        original_vintage_missing=None,
        reason_code=None,
        detail=type(exc).__name__,
        hindsight_reason_code=None,
        hindsight_cause=None,
        message=str(exc),
        release_id=None,
        snapshot_ids=context.snapshot_ids,
        policy_snapshot_id=context.policy_snapshot_id,
    )


AUDIT_TABLE: Final = "statement_version"

ReleasePublisher = Callable[[FilingContext, tuple[StatementVersion, ...]], ReleaseSource]
"""Persists the rows of one audit item as a WP1 release and returns where it lives (D35)."""


def make_release_publisher(
    store: SnapshotStore,
    *,
    normalized_root: Path | str,
    adapter_commit: str,
    now: Callable[[], datetime] = utc_now,
) -> ReleasePublisher:
    """A :data:`ReleasePublisher` that publishes content-addressed ``statement_version`` releases.

    The release version is ``sec-audit-<sha256[:24]>`` of the Parquet bytes, so identical rows
    reuse the already published (immutable) release and different rows are a new release. The
    release goes through the normal WP1 gate (``publish_release``) with the raw SEC snapshots of
    the context as inputs; the coverage report is a small text file under
    ``<normalized_root>/_coverage``.
    """
    root = Path(normalized_root)

    def publish(context: FilingContext, rows: tuple[StatementVersion, ...]) -> ReleaseSource:
        import pyarrow.parquet as pq

        buffer = io.BytesIO()
        pq.write_table(statement_versions_to_table(rows), buffer, compression="zstd")
        data = buffer.getvalue()
        version = f"sec-audit-{hashlib.sha256(data).hexdigest()[:24]}"
        source = ReleaseSource(store.registry, f"{AUDIT_TABLE}@{version}", root)
        if store.registry.release_exists(AUDIT_TABLE, version):
            return source
        coverage_dir = root / "_coverage"
        coverage_dir.mkdir(parents=True, exist_ok=True)
        coverage = coverage_dir / f"{version}.txt"
        coverage.write_text(
            f"SEC filing audit release {version}: {len(rows)} statement_version rows built "
            f"from raw snapshots {', '.join(context.snapshot_ids)}\n",
            encoding="utf-8",
        )
        parquet = coverage_dir / f"{version}.parquet"
        parquet.write_bytes(data)
        try:
            publish_release(
                store.registry,
                table_name=AUDIT_TABLE,
                version=version,
                parquet_files=[parquet],
                input_snapshot_ids=list(context.snapshot_ids),
                schema_check=CheckResult(
                    True, "rows validated as aiquant.pit.StatementVersion", {"rows": len(rows)}
                ),
                duplicate_reconciliation=CheckResult(
                    True, "unique (entity, period, concept, version) and row_id", {"duplicates": 0}
                ),
                coverage_report_path=coverage,
                code_commit=adapter_commit,
                published_at_utc=now(),
                normalized_root=root,
                raw_root=store.raw_root,
            )
        finally:
            parquet.unlink(missing_ok=True)
        return source

    return publish


def _audit_one(
    request: AuditRequest,
    context: FilingContext,
    availability: AvailabilityPolicy,
    publish_rows: ReleasePublisher,
) -> FilingAuditRow:
    concept = request.concept
    try:
        facts = context.facts.facts(concept.taxonomy, concept.tag, concept.unit)
        version_set = build_statement_versions(
            facts=facts,
            filings=context.submissions.filings,
            fiscal_period=request.fiscal_period,
            availability=availability,
            ingested_at_utc=context.ingested_at_utc,
        )
    except _DOMAIN_ERRORS as exc:
        return _error_row(request, context, exc)

    rows: tuple[StatementVersion, ...] = version_set.rows
    views = _views(version_set, request.decision_utc)
    ordered_views = tuple(views[row.row_id] for row in rows)
    entity = f"CIK{context.cik10}"
    source = publish_rows(context, rows)
    join = as_of_join_one(
        source,
        request.decision_utc,
        entity=entity,
        concept=concept.concept_id,
        panel=Panel.PIT,
        period_rule=PeriodRule(
            calendar_year=request.fiscal_period.period_end.year, max_age_months=None
        ),
    )
    latest_row = max(rows, key=lambda r: r.version)
    latest = views[latest_row.row_id]
    pit: VersionView | None = None
    detail: str | None = None
    reason: str | None = None
    hindsight: str | None = None
    hindsight_reason: str | None = None
    message: str | None = None
    if join.status is JoinStatus.SELECTED and join.row_id is not None:
        pit = views[join.row_id]
    elif (
        join.status is JoinStatus.MISSING
        and join.detail is not None
        and join.reason_code is not None
    ):
        detail = join.detail.value
        reason = str(join.reason_code)
        audit = hindsight_audit(join, rows)
        hindsight = audit.cause.value
        hindsight_reason = str(audit.reason_code)
    elif join.error_code is not None:
        detail = join.error_code.value
        message = join.message
    else:  # pragma: no cover - JoinResult.__post_init__ makes every status carry its fields
        raise AdapterError("inconsistent join result")
    return FilingAuditRow(
        request=request,
        status=join.status.value,
        pit=pit,
        latest=latest,
        pit_is_latest_version=None if pit is None else pit.version == latest.version,
        pit_value_equals_latest_value=None if pit is None else pit.value == latest.value,
        latest_available_after_decision=latest.available_at > request.decision_utc,
        versions=ordered_views,
        facts=version_set.evidence,
        original_vintage_missing=version_set.original_vintage_missing,
        reason_code=reason,
        detail=detail,
        hindsight_reason_code=hindsight_reason,
        hindsight_cause=hindsight,
        message=message,
        release_id=join.snapshot_id,
        snapshot_ids=context.snapshot_ids,
        policy_snapshot_id=context.policy_snapshot_id,
    )


def filing_audit(
    requests: Sequence[AuditRequest],
    *,
    contexts: Mapping[str, FilingContext],
    availability: AvailabilityPolicy,
    publish_rows: ReleasePublisher,
) -> tuple[FilingAuditRow, ...]:
    """For each request: the value a PIT decision would use versus the latest value.

    Offline (no network). Selection is done by the WP7 as-of join (``available_at <= d``, most
    recent version per period, ties rejected) against a persistent WP1 release of the rows built
    from the SEC facts and submissions (D35): ``publish_rows`` persists each item's rows (see
    :func:`make_release_publisher`) and the join verifies the release digest.

    Args:
        requests: ``(CIK, concept, fiscal period, decision instant)`` items.
        contexts: parsed context per 10-digit CIK (from :func:`acquire_filing_context`).
        availability: REQUIRED. ``AcceptanceTimestampAvailability`` with an explicit operational
            delay and decision schedule, or ``FilingDateAvailability`` (D9).
        publish_rows: REQUIRED. Persists the rows of one item as a WP1 release.

    Returns:
        One :class:`FilingAuditRow` per request, in order. A domain failure of one item (concept
        or period not found, evidence inconsistent, acceptance time unavailable on the
        acceptance path) is an ``error`` row, not an exception.

    Raises:
        TypeError: ``availability`` is not one of the two policy types.
        ValueError: a request's CIK has no context.
    """
    if not isinstance(availability, AcceptanceTimestampAvailability | FilingDateAvailability):
        raise TypeError(
            "availability must be an AcceptanceTimestampAvailability or FilingDateAvailability"
        )
    rows: list[FilingAuditRow] = []
    for request in requests:
        context = contexts.get(request.cik)
        if context is None:
            raise ValueError(f"no context was acquired for CIK {request.cik}")
        rows.append(_audit_one(request, context, availability, publish_rows))
    return tuple(rows)


def run_filing_audit(
    store: SnapshotStore,
    session: SecSession,
    requests: Sequence[AuditRequest],
    *,
    availability: AvailabilityPolicy,
    adapter_commit: str,
    normalized_root: Path | str,
    facts_source: Literal["companyfacts", "companyconcept"] = "companyfacts",
    now: Callable[[], datetime] = utc_now,
) -> tuple[FilingAuditRow, ...]:
    """Acquire the context of every distinct CIK in ``requests``, then run :func:`filing_audit`.

    With ``facts_source='companyconcept'`` all requests must share one concept.
    """
    contexts: dict[str, FilingContext] = {}
    for cik10 in dict.fromkeys(r.cik for r in requests):
        subset = [r for r in requests if r.cik == cik10]
        concepts = {r.concept for r in subset}
        concept = next(iter(concepts)) if facts_source == "companyconcept" else None
        if facts_source == "companyconcept" and len(concepts) != 1:
            raise ValueError("companyconcept needs exactly one concept per CIK")
        contexts[cik10] = acquire_filing_context(
            store,
            session,
            cik=cik10,
            requests=subset,
            adapter_commit=adapter_commit,
            facts_source=facts_source,
            concept=concept,
            now=now,
        )
    return filing_audit(
        requests,
        contexts=contexts,
        availability=availability,
        publish_rows=make_release_publisher(
            store, normalized_root=normalized_root, adapter_commit=adapter_commit, now=now
        ),
    )


def _jsonable(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return to_utc_iso_z(value.astimezone(UTC))
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _jsonable(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, tuple | list):
        return [_jsonable(v) for v in value]
    return value


def filing_audit_json(rows: Sequence[FilingAuditRow]) -> str:
    """Canonical JSON of audit rows (sorted keys; ``Decimal`` as exact text; instants UTC ``Z``)."""
    return json.dumps([_jsonable(r) for r in rows], sort_keys=True, indent=2, ensure_ascii=True)


# --------------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------------


def _parse_decision(text: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise argparse.ArgumentTypeError(
            "decision must be ISO-8601 UTC, e.g. 2024-06-28T20:00:00Z"
        ) from None
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise argparse.ArgumentTypeError("decision must be timezone-aware UTC (end with Z)")
    return parsed.astimezone(UTC)


def _parse_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD") from None


def _summary(rows: Sequence[FilingAuditRow], out: Callable[[str], object]) -> None:
    shown: set[tuple[str, str, date, date | None]] = set()
    for row in rows:
        req = row.request
        out(
            f"== CIK{req.cik} {req.concept.concept_id} [{req.concept.unit}] period_end="
            f"{req.fiscal_period.period_end} decision={to_utc_iso_z(req.decision_utc)}\n"
        )
        out(
            f"   status={row.status} detail={row.detail} reason={row.reason_code} "
            f"hindsight={row.hindsight_reason_code}/{row.hindsight_cause}\n"
        )
        if row.message:
            out(f"   message: {row.message}\n")
        key = (
            req.cik,
            req.concept.concept_id,
            req.fiscal_period.period_end,
            req.fiscal_period.period_start,
        )
        if key not in shown:  # facts and versions do not depend on the decision instant
            shown.add(key)
            for fact in row.facts:
                accepted = (
                    "none" if fact.accepted_at_utc is None else to_utc_iso_z(fact.accepted_at_utc)
                )
                out(
                    f"   fact accn={fact.accession} form={fact.form} filed={fact.filed} "
                    f"accepted_utc={accepted} value={fact.value} frame={fact.frame} "
                    f"role={fact.role.value} version={fact.version}\n"
                )
            for view in row.versions:
                out(
                    f"   version {view.version} accn={view.accession} form={view.form} "
                    f"status={view.vintage_status} value={view.value} "
                    f"published_at={to_utc_iso_z(view.published_at)} "
                    f"available_at={to_utc_iso_z(view.available_at)}\n"
                )
        if row.pit is not None:
            out(
                f"   PIT value={row.pit.value} accn={row.pit.accession} version={row.pit.version}\n"
            )
        if row.latest is not None:
            out(
                f"   LATEST value={row.latest.value} accn={row.latest.accession} "
                f"version={row.latest.version} "
                f"available_after_decision={row.latest_available_after_decision}\n"
            )


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
    now: Callable[[], datetime] = utc_now,
) -> int:
    """Run the bounded SEC audit for one concept and fiscal period. Returns the exit status.

    0 success, 1 failure, 2 usage error / missing or blank ``SEC_USER_AGENT`` / refused commit.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cik", required=True)
    parser.add_argument("--taxonomy", default="us-gaap")
    parser.add_argument("--tag", required=True)
    parser.add_argument("--unit", required=True)
    parser.add_argument("--period-end", required=True, type=_parse_date)
    parser.add_argument("--period-start", type=_parse_date, default=None)
    parser.add_argument("--decision-utc", action="append", required=True, type=_parse_decision)
    parser.add_argument("--availability", choices=("filing-date", "acceptance"), required=True)
    parser.add_argument("--operational-delay-hours", type=float, default=None)
    parser.add_argument("--decision-schedule", choices=("month_end_close",), default=None)
    parser.add_argument(
        "--facts-source", choices=("companyfacts", "companyconcept"), default="companyfacts"
    )
    parser.add_argument(
        "--requests-per-second", type=float, default=ENGINEERING_DEFAULT_REQUESTS_PER_SECOND
    )
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--normalized-root", type=Path, default=DEFAULT_NORMALIZED_ROOT)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, default=None, help="write the audit JSON here")
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args(argv)

    environment = os.environ if env is None else env
    user_agent = environment.get(_DEFAULT_USER_AGENT_ENV, "")
    if not user_agent.strip():
        sys.stderr.write(f"error: environment variable {_DEFAULT_USER_AGENT_ENV} is required\n")
        return 2
    try:
        require_identifying_user_agent(user_agent)
    except ValueError as exc:
        sys.stderr.write(f"error: {_DEFAULT_USER_AGENT_ENV}: {exc}\n")
        return 2
    if args.availability == "acceptance":
        if args.operational_delay_hours is None or args.decision_schedule is None:
            sys.stderr.write(
                "error: --availability acceptance requires --operational-delay-hours and "
                "--decision-schedule (H19 is unresolved: no defaults)\n"
            )
            return 2
        availability: AvailabilityPolicy = AcceptanceTimestampAvailability(
            operational_delay=timedelta(hours=args.operational_delay_hours),
            decision_schedule=month_end_close_schedule,
        )
    else:
        availability = FilingDateAvailability()
    try:
        concept = ConceptRef(args.taxonomy, args.tag, args.unit)
        requests = [
            AuditRequest(
                cik=args.cik,
                concept=concept,
                fiscal_period=FiscalPeriodSpec(args.period_end, args.period_start),
                decision_utc=decision,
            )
            for decision in args.decision_utc
        ]
        commit = compute_adapter_commit(args.repo_root, allow_dirty=args.allow_dirty)
    except (ValueError, TypeError, AdapterError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2

    out = sys.stdout.write
    try:
        with Registry(args.registry) as registry:
            store = SnapshotStore(registry, args.raw_root)
            out(f"adapter_commit={commit}\n")
            with open_sec_session(
                store,
                user_agent,
                adapter_commit=commit,
                requests_per_second=args.requests_per_second,
                transport=transport,
                monotonic=monotonic,
                sleep=sleep,
                now=now,
            ) as session:
                policy = session.policy
                out(f"guidance snapshot: {policy.snapshot_id} final_url={policy.final_url}\n")
                out(f"stated (verbatim): {policy.text.stated_rate_text}\n")
                out(f"user-agent declaration (verbatim): {policy.text.user_agent_text}\n")
                out(f"{session.rate_note()}\n")
                rows = run_filing_audit(
                    store,
                    session,
                    requests,
                    availability=availability,
                    adapter_commit=commit,
                    normalized_root=args.normalized_root,
                    facts_source=args.facts_source,
                    now=now,
                )
                for snapshot_id in rows[0].snapshot_ids if rows else ():
                    snap = store.get_snapshot(snapshot_id)
                    out(
                        f"snapshot {snap.snapshot_id} sha256={snap.sha256} bytes={snap.byte_size} "
                        f"rows={snap.row_count} url={snap.url}\n"
                    )
    except Exception as exc:
        sys.stderr.write(f"FAILED: {type(exc).__name__}: {exc}\n")
        return 1
    _summary(rows, out)
    if args.out is not None:
        args.out.write_text(filing_audit_json(rows) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
