"""The ``statement_version`` record, its enums and dataset validation (WP7, [G p.6, 7]).

[G p.7]: ``statement_version(entity, period, concept, version)`` holds "Value, units, form,
accession, published_at, available_at, fiscal period and vintage status"; [G p.6] adds the other
two clocks. Encodings that [G] leaves open follow ``specs/wp7_conventions.md`` (P1 period key,
P2 clock stand-ins, P3 vintage values, P10 null form/accession with a reason code).

Records are frozen and validated at construction. A failing row is a schema error, never a
decision outcome (W01). ``value`` is an exact ``Decimal``: binary floats are rejected, never
converted ([G p.7] "decimals or checked precision").
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from functools import cache
from typing import Final
from zoneinfo import ZoneInfo

from aiquant.calendar import nyse
from aiquant.clocks import (
    AvailabilityInstant,
    ObservationClocks,
    available_from_filing_date,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "AVAILABILITY_FLOOR_RULE",
    "AvailabilityRuleError",
    "FiscalPeriod",
    "JoinRejectedError",
    "JoinStatus",
    "MissingDetail",
    "Panel",
    "PublishedAtPrecision",
    "RejectionCode",
    "Route",
    "StatementVersion",
    "StatementVersionSchemaError",
    "VintageStatus",
    "filing_date_availability",
    "period_key",
    "validate_dataset",
]

_NEW_YORK: Final = ZoneInfo("America/New_York")


class StatementVersionSchemaError(ValueError):
    """A row or a dataset violates the W01 schema rules (the dataset is invalid)."""


class AvailabilityRuleError(StatementVersionSchemaError):
    """A date- or instant-precision row is available earlier than the D9 rule allows (D34, D50).

    Attributes:
        row_id: the offending row.
        filing_date: the New York local date of the row's ``published_at`` (filing or acceptance).
        available_at: the value the row carries.
        earliest_available_at: the D9 availability derived from ``filing_date`` (``None`` if it
            cannot be derived because the date is outside the calendar bounds).
        reason: a short machine-stable reason string.
    """

    def __init__(
        self,
        row_id: str,
        filing_date: date,
        available_at: datetime,
        earliest_available_at: datetime | None,
        reason: str,
    ) -> None:
        super().__init__(f"row {row_id!r}: {reason}")
        self.row_id = row_id
        self.filing_date = filing_date
        self.available_at = available_at
        self.earliest_available_at = earliest_available_at
        self.reason = reason


class VintageStatus(StrEnum):
    """Vintage status of a row (P3). Verified = the first two values (W04)."""

    ORIGINAL = "original"
    AMENDMENT = "amendment"
    RESTATED_UNKNOWN_VINTAGE = "restated_unknown_vintage"

    @property
    def is_verified(self) -> bool:
        """True if the row traces to its own accession and acceptance time."""
        return self is not VintageStatus.RESTATED_UNKNOWN_VINTAGE


class PublishedAtPrecision(StrEnum):
    """How precisely ``published_at`` is known (P2)."""

    INSTANT = "instant"
    DATE = "date"
    RECONSTRUCTED = "reconstructed"


class Panel(StrEnum):
    """Which rows are candidates (W04): verified rows only, or every row (flagged)."""

    PIT = "pit"
    EXPLORATORY = "exploratory"


class JoinStatus(StrEnum):
    """Outcome of one join query (W07)."""

    SELECTED = "selected"
    MISSING = "missing"
    REJECTED = "rejected"


class MissingDetail(StrEnum):
    """Decision-time (layer 1) cause of a missing value (W06, P6)."""

    NO_VISIBLE_ROWS = "NO_VISIBLE_ROWS"
    UNVERIFIED_VINTAGE_ONLY = "UNVERIFIED_VINTAGE_ONLY"
    NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR = "NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR"
    STALE_OVER_MAX_AGE = "STALE_OVER_MAX_AGE"


class Route(StrEnum):
    """Which of the three [G p.6] paths a missing original takes (W04: path 3 only)."""

    EXPLORATORY_PANEL_ONLY = "exploratory_panel_only"


class RejectionCode(StrEnum):
    """Error codes of a rejected query (W05, W07, W08)."""

    AMBIGUOUS_VERSION_ORDER = "AMBIGUOUS_VERSION_ORDER"
    VERSION_ORDER_INCONSISTENT = "VERSION_ORDER_INCONSISTENT"
    NOT_A_JUNE_DECISION = "NOT_A_JUNE_DECISION"
    UNSUPPORTED_OFFSET = "UNSUPPORTED_OFFSET"
    SNAPSHOT_CONTENT_MISMATCH = "SNAPSHOT_CONTENT_MISMATCH"


class JoinRejectedError(ValueError):
    """A join query was rejected (fail visibly, P9); carries the error code."""

    def __init__(self, code: RejectionCode, message: str) -> None:
        super().__init__(f"{code.value}: {message}")
        self.code = code
        self.detail = message


@dataclass(frozen=True)
class FiscalPeriod:
    """The fiscal period of a row (P1): ``type`` ("FY" is annual) and inclusive dates."""

    type: str
    period_start: date
    period_end: date

    def __post_init__(self) -> None:
        if not isinstance(self.type, str) or not self.type or ":" in self.type:
            raise StatementVersionSchemaError(
                f"fiscal_period.type must be a non-empty string without ':', got {self.type!r}"
            )
        for name in ("period_start", "period_end"):
            value = getattr(self, name)
            if isinstance(value, datetime) or not isinstance(value, date):
                raise StatementVersionSchemaError(
                    f"fiscal_period.{name} must be a datetime.date, got {value!r}"
                )
        if self.period_start > self.period_end:
            raise StatementVersionSchemaError(
                f"fiscal_period.period_start {self.period_start.isoformat()} is after "
                f"period_end {self.period_end.isoformat()}"
            )

    @property
    def is_annual(self) -> bool:
        """True for ``type == "FY"`` (the only type step 3 selects, W11 U1)."""
        return self.type == "FY"


def period_key(fiscal_period: FiscalPeriod) -> str:
    """The P1 encoding of the ``period`` key: ``"<type>:<period_end ISO date>"``."""
    return f"{fiscal_period.type}:{fiscal_period.period_end.isoformat()}"


def _new_york_date(instant_utc: datetime) -> date:
    """The America/New_York calendar date of an instant already validated as aware UTC."""
    return instant_utc.astimezone(_NEW_YORK).date()


@cache
def filing_date_availability(filing_date_local: date) -> datetime:
    """D9: close of the first NYSE session strictly after the New York filing day, in UTC.

    The single place where the frozen filing-date rule (``NEXT_SESSION_CLOSE``) is applied for
    this package; :mod:`aiquant.pit.availability` and the D34 row check both use it. Pure in
    its argument (the calendar is a pinned snapshot), hence memoised: loading a release checks
    every row, and many rows share a filing date.

    Raises:
        TypeError: ``filing_date_local`` is not a ``date``.
        aiquant.calendar.nyse.CalendarBoundsError: the answer is outside the calendar bounds.
    """
    return available_from_filing_date(
        filing_date_local,
        "America/New_York",
        availability_instant=AvailabilityInstant.NEXT_SESSION_CLOSE,
    )


AVAILABILITY_FLOOR_RULE: Final = (
    "D9/D34/D50: available_at is not earlier than the close of the first NYSE session strictly "
    "after the New York calendar day of the filing date (date precision) or of the acceptance "
    "instant (instant precision, H19 resolved by D50)"
)
"""Named rule behind the record-level availability check (no numeric delay exists, D50)."""


def _check_availability_floor(row: StatementVersion) -> None:
    """D34 + D50: ``available_at`` is not earlier than the D9 availability of the filing day.

    For ``date`` precision the filing date is the New York local date of ``published_at`` (P2
    stand-in: New York midnight starting the filing day). For ``instant`` precision it is the New
    York date of the acceptance instant (``published_at``, H19 resolved by D50: the same rule as
    a date-only filing, no separate operational delay). A row that claims to be usable earlier
    would be a look-ahead route ([G p.6]). ``reconstructed`` rows are exempt: their lag date is a
    disclosed caller input and ``published_at`` is already ``available_at`` (P2).
    """
    filing_date = _new_york_date(row.published_at)
    kind = "acceptance" if row.published_at_precision is PublishedAtPrecision.INSTANT else "filing"
    try:
        earliest = filing_date_availability(filing_date)
    except nyse.CalendarBoundsError as exc:
        raise AvailabilityRuleError(
            row.row_id,
            filing_date,
            row.available_at,
            None,
            f"{row.published_at_precision.value}-precision row: the D9 availability of {kind} "
            f"date {filing_date.isoformat()} cannot be derived ({exc})",
        ) from exc
    if row.available_at < earliest:
        raise AvailabilityRuleError(
            row.row_id,
            filing_date,
            row.available_at,
            earliest,
            f"{row.published_at_precision.value}-precision row: available_at "
            f"{row.available_at.astimezone(UTC).isoformat()} is earlier than the D9 availability "
            f"{earliest.isoformat()} of {kind} date {filing_date.isoformat()} (close of the first "
            "NYSE session after the New York day, [G p.6], D50)",
        )


def _require_text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StatementVersionSchemaError(f"{name} must be a non-empty string, got {value!r}")
    return value


def _check_optional_text(value: str | None, reason: MissingReason | None, name: str) -> None:
    """P10: ``None`` only with a reason code; a present value carries no reason."""
    if value is None:
        if not isinstance(reason, MissingReason):
            raise StatementVersionSchemaError(
                f"{name} is null: a MissingReason code is required in {name}_missing_reason "
                "(missing is never silent, [G p.7])"
            )
        return
    _require_text(value, name)
    if reason is not None:
        raise StatementVersionSchemaError(
            f"{name} is present, so {name}_missing_reason must be None, got {reason!r}"
        )


@dataclass(frozen=True)
class StatementVersion:
    """One ``statement_version`` row (W01). Unique key: ``(entity, period, concept, version)``.

    Raises:
        StatementVersionSchemaError: on any W01 row-level violation (see the checks below).
    """

    row_id: str
    entity: str
    concept: str
    period: str
    version: int
    value: Decimal
    units: str
    form: str | None
    accession: str | None
    fiscal_period: FiscalPeriod
    vintage_status: VintageStatus
    event_time: datetime
    published_at: datetime
    published_at_precision: PublishedAtPrecision
    available_at: datetime
    ingested_at: datetime
    form_missing_reason: MissingReason | None = None
    accession_missing_reason: MissingReason | None = None

    def __post_init__(self) -> None:
        for name in ("row_id", "entity", "concept", "units"):
            _require_text(getattr(self, name), name)
        if not isinstance(self.version, int) or isinstance(self.version, bool) or self.version < 1:
            raise StatementVersionSchemaError(
                f"version must be an integer >= 1, got {self.version!r}"
            )
        if not isinstance(self.value, Decimal):
            raise StatementVersionSchemaError(
                f"value must be an exact Decimal (binary floats are rejected), got "
                f"{type(self.value).__name__}"
            )
        if not self.value.is_finite():
            raise StatementVersionSchemaError(f"value must be finite, got {self.value!r}")
        _check_optional_text(self.form, self.form_missing_reason, "form")
        _check_optional_text(self.accession, self.accession_missing_reason, "accession")
        if not isinstance(self.fiscal_period, FiscalPeriod):
            raise StatementVersionSchemaError("fiscal_period must be a FiscalPeriod")
        if not isinstance(self.vintage_status, VintageStatus):
            raise StatementVersionSchemaError(
                f"vintage_status must be a VintageStatus, got {self.vintage_status!r}"
            )
        if not isinstance(self.published_at_precision, PublishedAtPrecision):
            raise StatementVersionSchemaError(
                f"published_at_precision must be a PublishedAtPrecision, "
                f"got {self.published_at_precision!r}"
            )
        expected_period = period_key(self.fiscal_period)
        if self.period != expected_period:
            raise StatementVersionSchemaError(
                f"period {self.period!r} disagrees with fiscal_period (expected "
                f"{expected_period!r}, P1)"
            )
        try:
            # Validates type, UTC and D10 ordering (available_at >= published_at and event_time).
            ObservationClocks(
                event_time=self.event_time,
                published_at=self.published_at,
                available_at=self.available_at,
                ingested_at=self.ingested_at,
            )
        except (TypeError, ValueError) as exc:
            raise StatementVersionSchemaError(
                f"row {self.row_id!r}: invalid clocks: {exc}"
            ) from exc
        if self.published_at_precision is not PublishedAtPrecision.RECONSTRUCTED:
            _check_availability_floor(self)

    @property
    def key(self) -> tuple[str, str, str, int]:
        """The [G p.7] unique key ``(entity, period, concept, version)``."""
        return (self.entity, self.period, self.concept, self.version)


def validate_dataset(rows: Iterable[StatementVersion]) -> tuple[StatementVersion, ...]:
    """Check dataset-level W01 rules and return the rows as a tuple.

    Rules: every element is a :class:`StatementVersion`; the key is unique; ``row_id`` is
    unique. This reads every row, so it belongs to load/registration time and is never part of
    the decision logic. All problems are collected and reported in one error whose text depends
    only on the set of rows, never on their order.

    Raises:
        StatementVersionSchemaError: on a non-row element, a duplicate key or a duplicate row_id.
    """
    materialized = tuple(rows)
    problems: list[str] = []
    bad_types = sorted(
        {type(r).__name__ for r in materialized if not isinstance(r, StatementVersion)}
    )
    if bad_types:
        problems.append(f"dataset elements must be StatementVersion, got {', '.join(bad_types)}")
    typed = [r for r in materialized if isinstance(r, StatementVersion)]
    by_key: defaultdict[tuple[str, str, str, int], list[str]] = defaultdict(list)
    by_id: defaultdict[str, int] = defaultdict(int)
    for row in typed:
        by_key[row.key].append(row.row_id)
        by_id[row.row_id] += 1
    problems.extend(
        f"duplicate key {key!r}: rows {sorted(by_key[key])!r} "
        "(duplicate reconciliation is a release step, [G p.7])"
        for key in sorted(k for k, ids in by_key.items() if len(ids) > 1)
    )
    problems.extend(
        f"duplicate row_id {row_id!r} ({count} rows)"
        for row_id, count in sorted(by_id.items())
        if count > 1
    )
    if problems:
        raise StatementVersionSchemaError("; ".join(problems))
    return materialized
