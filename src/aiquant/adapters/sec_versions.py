"""From SEC facts to WP7 ``StatementVersion`` rows (bounded repair workflow, [G p.5, 6, 7]).

For one ``(CIK, concept, unit, fiscal period)`` this module takes every fact the XBRL API reports
and the filing records of the submissions API (accession, form, filing date, precise acceptance
timestamp) and produces the version rows the PIT join consumes (``aiquant.pit``). It adds no
selection logic: which value a decision uses is decided by ``aiquant.pit.as_of_join_one``.

Availability has no default and no numeric parameter. Both policies use the one D9 rule
(``NEXT_SESSION_CLOSE``, [G p.6]); they differ only in the date it is applied to and in the
``published_at`` clock: the filing-path uses the filing date (precision ``date``), the
acceptance-path the New York calendar date of the precise acceptance timestamp (precision
``instant``). D50/D60: there is no operational delay (H19 resolved); "the next scheduled
decision" is applied by the as-of join (``available_at <= decision``). Design:
``specs/wp6_design.md`` section 4.4.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final

from aiquant.adapters.errors import AdapterError
from aiquant.adapters.sec_parse import (
    EDGAR_LOCAL_ZONE,
    FilingRecord,
    ReportedFact,
)
from aiquant.calendar import nyse
from aiquant.pit import (
    DerivedClocks,
    FiscalPeriod,
    PublishedAtPrecision,
    StatementVersion,
    VintageStatus,
    derive_clocks_from_filing_date,
    event_time_from_period_end,
    filing_date_availability,
    period_key,
    validate_dataset,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "PERIODIC_REPORT_FORM_PREFIXES",
    "AcceptanceNotFoundError",
    "AcceptanceTimestampAvailability",
    "AvailabilityPolicy",
    "ConceptRef",
    "ConflictingFactsError",
    "EvidenceInconsistentError",
    "FactEvidence",
    "FactRole",
    "FilingDateAvailability",
    "FiscalPeriodNotVerifiedError",
    "FiscalPeriodSpec",
    "PeriodNotFoundError",
    "PeriodStartRequiredError",
    "VersionSet",
    "build_statement_versions",
    "month_end_close_schedule",
]

PERIODIC_REPORT_FORM_PREFIXES: Final = ("10-K", "10-Q")
"""Only these filings (and their ``/A`` amendments) become versions (specs/wp6_design.md 9.4)."""

_ANNUAL_FORM_PREFIX: Final = "10-K"
_TAXONOMY_RE: Final = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_TAG_RE: Final = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,199}$")
_UNIT_RE: Final = re.compile(r"^[A-Za-z0-9_]+(/[A-Za-z0-9_]+)?$")
_MIN_INSTANT: Final = datetime.min.replace(tzinfo=UTC)


class PeriodNotFoundError(AdapterError):
    """No fact of the concept and unit has the requested fiscal period."""


class PeriodStartRequiredError(AdapterError):
    """Facts ending on the requested date have a start date (a duration concept): the caller
    must name ``period_start`` explicitly; no start is inferred, so a quarter can never be taken
    for a fiscal year."""


class FiscalPeriodNotVerifiedError(AdapterError):
    """No 10-K filing among the fact accessions has ``reportDate`` equal to the period end, so
    the period is not shown to be a fiscal year end."""


class ConflictingFactsError(AdapterError):
    """One accession reports two different values for the same concept, unit and period."""


class EvidenceInconsistentError(AdapterError):
    """A fact disagrees with the submissions record of its accession (form, filing date)."""


class AcceptanceNotFoundError(AdapterError):
    """The acceptance-timestamp path needs a precise acceptance time and the filing has none."""


@dataclass(frozen=True)
class ConceptRef:
    """``(taxonomy, tag, unit)`` of an XBRL concept; validated for URL and path safety."""

    taxonomy: str
    tag: str
    unit: str

    def __post_init__(self) -> None:
        if not isinstance(self.taxonomy, str) or not _TAXONOMY_RE.match(self.taxonomy):
            raise ValueError("taxonomy must match ^[a-z][a-z0-9-]{0,31}$")
        if not isinstance(self.tag, str) or not _TAG_RE.match(self.tag):
            raise ValueError("tag must match ^[A-Za-z][A-Za-z0-9_]{0,199}$")
        if not isinstance(self.unit, str) or not _UNIT_RE.match(self.unit):
            raise ValueError("unit must match ^[A-Za-z0-9_]+(/[A-Za-z0-9_]+)?$")

    @property
    def concept_id(self) -> str:
        """The ``statement_version.concept`` value: ``{taxonomy}:{tag}``."""
        return f"{self.taxonomy}:{self.tag}"


@dataclass(frozen=True)
class FiscalPeriodSpec:
    """The annual fiscal period to audit: its end date and, for duration concepts, its start.

    ``period_start`` is ``None`` for balance-sheet (instant) concepts; a duration concept
    requires it (``PeriodStartRequiredError`` otherwise).
    """

    period_end: date
    period_start: date | None = None

    def __post_init__(self) -> None:
        for name in ("period_end", "period_start"):
            value = getattr(self, name)
            if value is None and name == "period_start":
                continue
            if isinstance(value, datetime) or not isinstance(value, date):
                raise TypeError(f"{name} must be a datetime.date")
        if self.period_start is not None and self.period_start > self.period_end:
            raise ValueError("period_start is after period_end")


@dataclass(frozen=True)
class AcceptanceTimestampAvailability:
    """``available_at`` from the precise acceptance timestamp ([G p.6], D50, D60).

    The policy has no parameters on purpose: ``available_at`` is the D9 availability
    (``NEXT_SESSION_CLOSE``) of the New York calendar date of the acceptance instant, exactly as
    for a date-only filing, so a filing accepted late on a day waits for the same session as one
    accepted early that day. ``published_at`` is the acceptance instant itself (precision
    ``instant``). There is no operational delay and no decision schedule here: "the next
    scheduled decision" is applied by the as-of join. A filing without a precise acceptance
    timestamp raises ``AcceptanceNotFoundError``.
    """


@dataclass(frozen=True)
class FilingDateAvailability:
    """``available_at`` from the filing date only (D9: close of the next NYSE session)."""


AvailabilityPolicy = AcceptanceTimestampAvailability | FilingDateAvailability


class FactRole(StrEnum):
    """What a reported fact is in the version history."""

    VERSION = "version"
    REPUBLICATION_UNCHANGED = "republication_unchanged"
    EXCLUDED_FORM = "excluded_form"


@dataclass(frozen=True)
class FactEvidence:
    """One reported fact of the period with its filing evidence and its role."""

    accession: str
    form: str
    filed: date
    period_start: date | None
    period_end: date
    value: Decimal
    frame: str | None
    fy_of_filing: int | None
    fp_of_filing: str | None
    accepted_at_utc: datetime | None
    acceptance_missing_reason: MissingReason | None
    acceptance_note: str | None
    role: FactRole
    version: int | None
    row_id: str | None


@dataclass(frozen=True)
class VersionSet:
    """The version rows of one period and the evidence of every reported fact."""

    rows: tuple[StatementVersion, ...]
    evidence: tuple[FactEvidence, ...]
    original_vintage_missing: bool


def month_end_close_schedule(instant_utc: datetime) -> datetime:
    """The first month-end NYSE close at or after the instant. ILLUSTRATIVE only.

    [G p.8] makes the month-end close the decision point, but the project's real decision
    schedule is a calibration choice (WP8). This helper is NOT part of any availability rule
    (D60): it is kept only as an example schedule for tests.
    """
    year, month = instant_utc.year, instant_utc.month
    while True:
        close = nyse.session_close_utc(nyse.last_session_of_month(year, month))
        if close >= instant_utc:
            return close
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def _is_amendment(form: str) -> bool:
    return form.endswith("/A")


def _is_periodic(form: str) -> bool:
    return form.startswith(PERIODIC_REPORT_FORM_PREFIXES)


def _select_period(facts: Sequence[ReportedFact], spec: FiscalPeriodSpec) -> list[ReportedFact]:
    at_end = [f for f in facts if f.period_end == spec.period_end]
    if not at_end:
        raise PeriodNotFoundError(
            f"no fact ends on {spec.period_end.isoformat()} "
            f"({len(facts)} facts of the concept and unit were examined)"
        )
    if spec.period_start is None:
        starts = sorted({f.period_start for f in at_end if f.period_start is not None})
        if starts:
            raise PeriodStartRequiredError(
                f"facts ending on {spec.period_end.isoformat()} are durations starting "
                f"{[s.isoformat() for s in starts]}; pass period_start explicitly"
            )
        return at_end
    matched = [f for f in at_end if f.period_start == spec.period_start]
    if not matched:
        found = sorted(
            {f.period_start.isoformat() if f.period_start else "instant" for f in at_end}
        )
        raise PeriodNotFoundError(
            f"no fact for {spec.period_start.isoformat()}..{spec.period_end.isoformat()}; "
            f"periods ending that day start: {found}"
        )
    return matched


def _one_fact_per_accession(matched: Sequence[ReportedFact]) -> dict[str, ReportedFact]:
    by_accession: dict[str, ReportedFact] = {}
    for fact in matched:
        existing = by_accession.get(fact.accession)
        if existing is None:
            by_accession[fact.accession] = fact
        elif existing.value != fact.value:
            raise ConflictingFactsError(
                f"accession {fact.accession} reports two different values for the same period"
            )
        elif existing.frame is None and fact.frame is not None:
            by_accession[fact.accession] = fact
    return by_accession


def _check_against_filing(fact: ReportedFact, filing: FilingRecord) -> None:
    if fact.form != filing.form:
        raise EvidenceInconsistentError(
            f"accession {fact.accession}: facts say form {fact.form!r}, "
            f"submissions say {filing.form!r}"
        )
    if fact.filed != filing.filing_date:
        raise EvidenceInconsistentError(
            f"accession {fact.accession}: facts say filed {fact.filed.isoformat()}, "
            f"submissions say filingDate {filing.filing_date.isoformat()}"
        )
    accepted = filing.acceptance_at_utc
    if accepted is not None and fact.filed < accepted.astimezone(EDGAR_LOCAL_ZONE).date():
        raise EvidenceInconsistentError(
            f"accession {fact.accession}: filing date {fact.filed.isoformat()} is before the "
            "New York date of its acceptance time"
        )


def _publication_order(
    accession: str, fact: ReportedFact, filings: Mapping[str, FilingRecord]
) -> tuple[date, datetime, str]:
    filing = filings.get(accession)
    accepted = None if filing is None else filing.acceptance_at_utc
    return (fact.filed, accepted or _MIN_INSTANT, accession)


def _acceptance_clocks(accepted_at_utc: datetime) -> DerivedClocks:
    """D60: the D9 availability of the New York date of acceptance; no delay, no schedule.

    Deliberately not ``derive_clocks_from_acceptance_timestamp`` (D12), which takes a free
    numeric delay and is only the illustrative mechanism of the WP7 fixtures.
    """
    return DerivedClocks(
        published_at=accepted_at_utc,
        published_at_precision=PublishedAtPrecision.INSTANT,
        available_at=filing_date_availability(accepted_at_utc.astimezone(EDGAR_LOCAL_ZONE).date()),
    )


def _clocks(
    fact: ReportedFact, filing: FilingRecord | None, availability: AvailabilityPolicy
) -> DerivedClocks:
    if isinstance(availability, AcceptanceTimestampAvailability):
        accepted = None if filing is None else filing.acceptance_at_utc
        if accepted is None:
            note = (
                "accession is absent from the submissions loaded"
                if filing is None
                else f"acceptance timestamp unavailable ({filing.acceptance_note})"
            )
            raise AcceptanceNotFoundError(
                f"accession {fact.accession}: the acceptance-timestamp path needs a precise "
                f"acceptance time but the {note}; use the filing-date path or load more of "
                "the submissions history"
            )
        return _acceptance_clocks(accepted)
    if isinstance(availability, FilingDateAvailability):
        return derive_clocks_from_filing_date(fact.filed)
    raise TypeError(
        "availability must be an AcceptanceTimestampAvailability or FilingDateAvailability"
    )


def build_statement_versions(
    *,
    facts: Sequence[ReportedFact],
    filings: Mapping[str, FilingRecord],
    fiscal_period: FiscalPeriodSpec,
    availability: AvailabilityPolicy,
    ingested_at_utc: datetime,
) -> VersionSet:
    """Version rows (and evidence) of one concept, unit and annual fiscal period.

    Args:
        facts: every fact of one ``(taxonomy, tag, unit)`` of one CIK (all periods).
        filings: the submissions records by accession.
        fiscal_period: the annual period to build (end, and start for durations).
        availability: REQUIRED. ``AcceptanceTimestampAvailability`` (D60: the D9 availability of
            the New York date of acceptance) or ``FilingDateAvailability`` (D9, filing date).
        ingested_at_utc: when the project downloaded the facts (provenance only).

    Returns:
        The rows (validated, unique keys) and the evidence of every fact of the period.

    Raises:
        PeriodNotFoundError, PeriodStartRequiredError, ConflictingFactsError,
        EvidenceInconsistentError, FiscalPeriodNotVerifiedError, AcceptanceNotFoundError:
            see the classes. Nothing is guessed.
    """
    if not isinstance(availability, AcceptanceTimestampAvailability | FilingDateAvailability):
        raise TypeError(
            "availability must be an AcceptanceTimestampAvailability or FilingDateAvailability"
        )
    if not facts:
        raise PeriodNotFoundError("no facts were supplied")
    first = facts[0]
    identity = {(f.cik10, f.taxonomy, f.tag, f.unit) for f in facts}
    if len(identity) != 1:
        raise ValueError("facts must belong to exactly one cik, taxonomy, tag and unit")
    concept = ConceptRef(first.taxonomy, first.tag, first.unit)
    entity = f"CIK{first.cik10}"

    matched = _select_period(facts, fiscal_period)
    by_accession = _one_fact_per_accession(matched)
    for accession, fact in by_accession.items():
        filing = filings.get(accession)
        if filing is not None:
            _check_against_filing(fact, filing)
    annual_verified = any(
        (filing := filings.get(accession)) is not None
        and filing.form.startswith(_ANNUAL_FORM_PREFIX)
        and filing.report_date == fiscal_period.period_end
        for accession in by_accession
    )
    if not annual_verified:
        known = sum(1 for accession in by_accession if accession in filings)
        raise FiscalPeriodNotVerifiedError(
            f"no 10-K filing with reportDate {fiscal_period.period_end.isoformat()} among the "
            f"{len(by_accession)} accession(s) reporting it ({known} found in the submissions "
            "loaded): the period is not shown to be a fiscal year end"
        )

    order = sorted(by_accession, key=lambda a: _publication_order(a, by_accession[a], filings))
    period_start = (
        fiscal_period.period_end
        if fiscal_period.period_start is None
        else fiscal_period.period_start
    )
    fiscal = FiscalPeriod("FY", period_start, fiscal_period.period_end)
    period = period_key(fiscal)

    rows: list[StatementVersion] = []
    roles: dict[str, tuple[FactRole, int | None, str | None]] = {}
    previous_value: Decimal | None = None
    for accession in order:
        fact = by_accession[accession]
        filing = filings.get(accession)
        if not _is_periodic(fact.form):
            roles[accession] = (FactRole.EXCLUDED_FORM, None, None)
            continue
        is_first = not rows
        if not (is_first or fact.value != previous_value):
            roles[accession] = (FactRole.REPUBLICATION_UNCHANGED, None, None)
            continue
        version = len(rows) + 1
        clocks = _clocks(fact, filing, availability)
        status = (
            VintageStatus.AMENDMENT
            if _is_amendment(fact.form) or version > 1
            else VintageStatus.ORIGINAL
        )
        row_id = f"sec:{entity}:{concept.concept_id}:{concept.unit}:{period}:{accession}"
        rows.append(
            StatementVersion(
                row_id=row_id,
                entity=entity,
                concept=concept.concept_id,
                period=period,
                version=version,
                value=fact.value,
                units=concept.unit,
                form=fact.form,
                accession=accession,
                fiscal_period=fiscal,
                vintage_status=status,
                event_time=event_time_from_period_end(fiscal_period.period_end),
                published_at=clocks.published_at,
                published_at_precision=clocks.published_at_precision,
                available_at=clocks.available_at,
                ingested_at=ingested_at_utc,
            )
        )
        roles[accession] = (FactRole.VERSION, version, row_id)
        previous_value = fact.value

    evidence = tuple(
        _evidence(by_accession[accession], filings.get(accession), *roles[accession])
        for accession in order
    )
    validated = validate_dataset(rows)
    original_missing = bool(validated) and _is_amendment(validated[0].form or "")
    return VersionSet(rows=validated, evidence=evidence, original_vintage_missing=original_missing)


def _evidence(
    fact: ReportedFact,
    filing: FilingRecord | None,
    role: FactRole,
    version: int | None,
    row_id: str | None,
) -> FactEvidence:
    accepted: datetime | None = None
    reason: MissingReason | None = MissingReason.UNKNOWN
    note: str | None = "accession_not_in_submissions_loaded"
    if filing is not None:
        accepted = filing.acceptance_at_utc
        reason = filing.acceptance_missing_reason
        note = filing.acceptance_note
    return FactEvidence(
        accession=fact.accession,
        form=fact.form,
        filed=fact.filed,
        period_start=fact.period_start,
        period_end=fact.period_end,
        value=fact.value,
        frame=fact.frame,
        fy_of_filing=fact.fy_of_filing,
        fp_of_filing=fact.fp_of_filing,
        accepted_at_utc=accepted,
        acceptance_missing_reason=reason,
        acceptance_note=note,
        role=role,
        version=version,
        row_id=row_id,
    )
