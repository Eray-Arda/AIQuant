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

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from aiquant.clocks import ObservationClocks
from aiquant.storage.reasons import MissingReason

__all__ = [
    "FiscalPeriod",
    "HindsightCause",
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
    "period_key",
    "validate_dataset",
]


class StatementVersionSchemaError(ValueError):
    """A row or a dataset violates the W01 schema rules (the dataset is invalid)."""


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


class HindsightCause(StrEnum):
    """Layer-2 (hindsight, not PIT) cause attached to a missing result (W06)."""

    LATE_PUBLICATION_AFTER_DECISION = "LATE_PUBLICATION_AFTER_DECISION"
    NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET = (
        "NO_VERIFIED_ROW_FOR_REQUIRED_PERIOD_IN_DATASET"
    )
    NO_ROW_IN_DATASET = "NO_ROW_IN_DATASET"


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

    @property
    def key(self) -> tuple[str, str, str, int]:
        """The [G p.7] unique key ``(entity, period, concept, version)``."""
        return (self.entity, self.period, self.concept, self.version)


def validate_dataset(rows: Iterable[StatementVersion]) -> tuple[StatementVersion, ...]:
    """Check dataset-level W01 rules and return the rows as a tuple.

    Rules: every element is a :class:`StatementVersion`; the key is unique; ``row_id`` is
    unique. This reads every row, so it belongs to load/registration time and is never called
    by the decision-time join.

    Raises:
        StatementVersionSchemaError: on a non-row element, a duplicate key or a duplicate row_id.
    """
    materialized = tuple(rows)
    seen_keys: dict[tuple[str, str, str, int], str] = {}
    seen_ids: set[str] = set()
    for row in materialized:
        if not isinstance(row, StatementVersion):
            raise StatementVersionSchemaError(
                f"dataset element must be a StatementVersion, got {type(row).__name__}"
            )
        if row.key in seen_keys:
            raise StatementVersionSchemaError(
                f"duplicate key {row.key!r}: rows {seen_keys[row.key]!r} and {row.row_id!r} "
                "(duplicate reconciliation is a release step, [G p.7])"
            )
        if row.row_id in seen_ids:
            raise StatementVersionSchemaError(f"duplicate row_id {row.row_id!r}")
        seen_keys[row.key] = row.row_id
        seen_ids.add(row.row_id)
    return materialized
