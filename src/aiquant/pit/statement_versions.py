"""Point-in-time as-of join over ``statement_version`` rows (WP7, Gate A2, [G p.6, 11]).

[G p.6]: "At decision time d, filter candidate statement versions to available_at <= d. Within
each company, fiscal period and accounting concept, choose the most recent version satisfying
that rule. Then choose the eligible fiscal period required by the factor. Never select the
latest fiscal period globally and lag it afterwards; the selection itself can already have used
future knowledge."

The join is a pure function of ``(rows, d, panel, period_rule)`` and runs three steps in this
order (``specs/wp7_conventions.md`` W03):

1. eligibility: keep rows with ``available_at <= d`` (PIT panel: also verified vintages only);
2. latest version per ``(entity, concept, period)`` group (P5: greatest ``published_at``;
   ties and ordinal contradictions are rejected, decision-scoped);
3. choose the fiscal period required by the factor (W08), with no fallback to an older year.

The join takes a :class:`~aiquant.pit.snapshots.ReleaseSource` (a persistent WP1 release), never
rows: the release digest is verified and the dataset validated at join time, before the decision
logic runs (D35). Structure enforces the order: the unfiltered rows are touched exactly once, by
:func:`_visible_rows`, which reads ``available_at`` only. Every later function receives the
filtered rows. ``ingested_at`` is never read. The hindsight audit (W06 layer 2, the only code
allowed to look at rows with ``available_at > d``) lives in :mod:`aiquant.pit.hindsight` and is
not imported here.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import pairwise
from typing import cast

from aiquant.pit.model import (
    JoinRejectedError,
    JoinStatus,
    MissingDetail,
    Panel,
    PublishedAtPrecision,
    RejectionCode,
    Route,
    StatementVersion,
)
from aiquant.pit.periods import (
    PeriodRule,
    PeriodRuleError,
    is_stale,
    june_formation_rule,
    local_date_new_york,
)
from aiquant.pit.snapshots import (
    ReleaseSource,
    SnapshotContentMismatchError,
    VerifiedRelease,
    load_verified_release,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "JoinResult",
    "Query",
    "as_of_join",
    "as_of_join_one",
    "june_formation_join",
]


@dataclass(frozen=True)
class Query:
    """One ``(entity, concept)`` question asked at a decision instant."""

    entity: str
    concept: str

    def __post_init__(self) -> None:
        for name in ("entity", "concept"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Query.{name} must be a non-empty string, got {value!r}")


@dataclass(frozen=True)
class JoinResult:
    """One join record (W07): ``selected``, ``missing`` or ``rejected``.

    ``snapshot_id`` is the exact WP1 release id the rows were read from (P11, D35) and
    ``snapshot_digest`` the verified content digest of that release (``None`` only when no
    release content was read: a period-rule rejection, or a digest mismatch).

    ``step2`` lists ``(period, version)`` sorted by period; the version is ``None`` for a group
    whose most recent version cannot be decided (a defect outside the chosen period, which does
    not affect the selection). ``step2`` is ``None`` only for ``rejected``.
    ``exclude_from_pit_claim`` is ``None`` on the PIT panel (not applicable) and a bool on the
    exploratory panel (W04). ``reason_code`` of a missing result is always ``unknown`` at
    decision time (P6 layer 1); the cause is in ``detail``.

    ``units`` and ``published_at_precision`` are those of the selected row (``None`` otherwise).
    ``is_reconstruction`` (D36, [G p.6] "classify the result as a reconstruction") is true if any
    row the outcome depends on (the rows of the chosen period group; for a missing result the
    candidate rows) carries a reconstructed availability; such a result is never verified PIT
    evidence (:attr:`is_verified_pit_evidence`).
    """

    snapshot_id: str
    decision_utc: datetime
    entity: str
    concept: str
    panel: Panel
    period_rule: PeriodRule | None
    status: JoinStatus
    snapshot_digest: str | None = None
    step1_row_ids: frozenset[str] = frozenset()
    step2: tuple[tuple[str, int | None], ...] | None = None
    period: str | None = None
    version: int | None = None
    value: Decimal | None = None
    units: str | None = None
    row_id: str | None = None
    published_at_precision: PublishedAtPrecision | None = None
    is_reconstruction: bool = False
    exclude_from_pit_claim: bool | None = None
    reason_code: MissingReason | None = None
    detail: MissingDetail | None = None
    route: Route | None = None
    error_code: RejectionCode | None = None
    message: str | None = None
    error_period: str | None = None
    error_versions: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        selected_fields = (
            self.period,
            self.version,
            self.value,
            self.units,
            self.row_id,
            self.published_at_precision,
        )
        has_selected = any(f is not None for f in selected_fields)
        if not isinstance(self.snapshot_id, str) or not self.snapshot_id:
            raise ValueError("snapshot_id must be the exact, non-empty WP1 release id")
        if self.published_at_precision is PublishedAtPrecision.RECONSTRUCTED and not (
            self.is_reconstruction
        ):
            raise ValueError("a reconstructed row must set is_reconstruction (D36)")
        if self.status is JoinStatus.SELECTED:
            ok = (
                all(f is not None for f in selected_fields)
                and self.step2 is not None
                and self.period_rule is not None
                and self.reason_code is None
                and self.detail is None
                and self.route is None
                and self.error_code is None
                and self.message is None
            )
        elif self.status is JoinStatus.MISSING:
            ok = (
                not has_selected
                and self.step2 is not None
                and self.period_rule is not None
                and isinstance(self.reason_code, MissingReason)
                and self.detail is not None
                and (self.route is None or self.detail is MissingDetail.UNVERIFIED_VINTAGE_ONLY)
                and self.exclude_from_pit_claim is None
                and self.error_code is None
                and self.message is None
            )
        else:
            ok = (
                not has_selected
                and self.step2 is None
                and self.error_code is not None
                and bool(self.message)
                and self.reason_code is None
                and self.detail is None
                and self.route is None
                and self.exclude_from_pit_claim is None
            )
        if not ok:
            raise ValueError(f"inconsistent JoinResult fields for status {self.status.value!r}")

    @property
    def is_verified_pit_evidence(self) -> bool:
        """True only for a selected PIT-panel value not built on a reconstruction (D36).

        Exploratory-panel results and reconstructions never certify a PIT claim ([G p.6]).
        """
        return (
            self.status is JoinStatus.SELECTED
            and self.panel is Panel.PIT
            and not self.is_reconstruction
        )

    def step2_map(self) -> dict[str, int | None]:
        """``step2`` as ``{period: version}`` (empty if the record is rejected)."""
        return dict(self.step2 or ())

    def raise_if_rejected(self) -> None:
        """Raise :class:`JoinRejectedError` if this record is ``rejected`` (P9 fail visibly)."""
        if self.status is JoinStatus.REJECTED:
            raise JoinRejectedError(cast(RejectionCode, self.error_code), cast(str, self.message))


@dataclass(frozen=True)
class _Defect:
    """A group whose most recent version cannot be decided (P5)."""

    code: RejectionCode
    rows: tuple[StatementVersion, ...]


def _require_utc_decision(decision_utc: datetime) -> datetime:
    if not isinstance(decision_utc, datetime):
        raise TypeError(f"decision_utc must be a datetime, got {type(decision_utc).__name__}")
    if decision_utc.tzinfo is None or decision_utc.utcoffset() != timedelta(0):
        raise ValueError("decision_utc must be timezone-aware UTC (offset 0)")
    return decision_utc


def _visible_rows(
    rows: Sequence[StatementVersion], decision_utc: datetime
) -> list[StatementVersion]:
    """Step 1a: rows with ``available_at <= d`` (equality counts). Reads ``available_at`` only."""
    return [row for row in rows if row.available_at <= decision_utc]


def _same_local_day_tie(first: StatementVersion, second: StatementVersion) -> bool:
    """P5.2: same New York local date of ``published_at`` and at least one date-only row."""
    if local_date_new_york(first.published_at) != local_date_new_york(second.published_at):
        return False
    return PublishedAtPrecision.DATE in (
        first.published_at_precision,
        second.published_at_precision,
    )


def _resolve_group(rows: Sequence[StatementVersion]) -> StatementVersion | _Defect:
    """Step 2 for one group: the most recent eligible version or a defect (P5).

    Order: (1) ordinal consistency, (2) tie with the greatest ``published_at``. Keys are unique
    inside a verified release (:func:`~aiquant.pit.model.validate_dataset` ran at load time).
    """
    if len(rows) == 1:
        return rows[0]
    ordered = sorted(rows, key=lambda r: r.version)
    for lower, higher in pairwise(ordered):
        if higher.published_at < lower.published_at:
            return _Defect(RejectionCode.VERSION_ORDER_INCONSISTENT, tuple(ordered))
    latest_published_at = max(r.published_at for r in ordered)
    top = [r for r in ordered if r.published_at == latest_published_at][-1]
    tied = [
        r
        for r in ordered
        if r is not top and (r.published_at == top.published_at or _same_local_day_tie(r, top))
    ]
    if tied:
        return _Defect(
            RejectionCode.AMBIGUOUS_VERSION_ORDER,
            tuple(sorted([top, *tied], key=lambda r: r.version)),
        )
    return top


def _defect_message(entity: str, concept: str, period: str, defect: _Defect) -> str:
    versions = [r.version for r in defect.rows]
    published = [r.published_at.isoformat() for r in defect.rows]
    reason = (
        "version ordinals contradict publication order"
        if defect.code is RejectionCode.VERSION_ORDER_INCONSISTENT
        else "most recent version cannot be ordered (identical publication instant or day)"
    )
    return (
        f"{reason}: entity={entity!r} concept={concept!r} period={period!r} "
        f"versions={versions} published_at={published}"
    )


def _rejected(
    *,
    snapshot_id: str,
    snapshot_digest: str | None,
    decision_utc: datetime,
    query: Query,
    panel: Panel,
    period_rule: PeriodRule | None,
    code: RejectionCode,
    message: str,
    step1_row_ids: frozenset[str] = frozenset(),
    error_period: str | None = None,
    error_versions: tuple[int, ...] = (),
    is_reconstruction: bool = False,
) -> JoinResult:
    return JoinResult(
        snapshot_id=snapshot_id,
        snapshot_digest=snapshot_digest,
        decision_utc=decision_utc,
        entity=query.entity,
        concept=query.concept,
        panel=panel,
        period_rule=period_rule,
        status=JoinStatus.REJECTED,
        step1_row_ids=step1_row_ids,
        is_reconstruction=is_reconstruction,
        error_code=code,
        message=message,
        error_period=error_period,
        error_versions=error_versions,
    )


def _has_reconstruction(rows: Iterable[StatementVersion]) -> bool:
    return any(r.published_at_precision is PublishedAtPrecision.RECONSTRUCTED for r in rows)


def _select_one(
    visible_for_key: Sequence[StatementVersion],
    *,
    query: Query,
    decision_utc: datetime,
    release: VerifiedRelease,
    panel: Panel,
    period_rule: PeriodRule,
) -> JoinResult:
    """Steps 1b to 3 for one ``(entity, concept)`` given only the rows visible at ``d``."""
    # Step 1b: panel eligibility. Unverified rows stay visible for the detail code only.
    if panel is Panel.PIT:
        candidates = [r for r in visible_for_key if r.vintage_status.is_verified]
    else:
        candidates = list(visible_for_key)
    step1_row_ids = frozenset(r.row_id for r in candidates)

    # Step 2: latest version per period group.
    groups: dict[str, list[StatementVersion]] = {}
    for row in candidates:
        groups.setdefault(row.period, []).append(row)
    resolved = {period: _resolve_group(group_rows) for period, group_rows in groups.items()}
    step2 = tuple(
        sorted(
            (period, None if isinstance(r, _Defect) else r.version)
            for period, r in resolved.items()
        )
    )

    def period_end_of(period: str) -> date:
        return groups[period][0].fiscal_period.period_end

    # Step 3: choose the fiscal period required by the factor (W08).
    annual_periods = [p for p, g in groups.items() if g[0].fiscal_period.is_annual]
    in_year = [p for p in annual_periods if period_end_of(p).year == period_rule.calendar_year]

    def missing(detail: MissingDetail, route: Route | None = None) -> JoinResult:
        return JoinResult(
            status=JoinStatus.MISSING,
            step1_row_ids=step1_row_ids,
            step2=step2,
            reason_code=MissingReason.UNKNOWN,
            detail=detail,
            route=route,
            is_reconstruction=_has_reconstruction(candidates),
            snapshot_id=release.release_id,
            snapshot_digest=release.content_digest,
            decision_utc=decision_utc,
            entity=query.entity,
            concept=query.concept,
            panel=panel,
            period_rule=period_rule,
        )

    if in_year:
        chosen = max(in_year, key=period_end_of)
        outcome = resolved[chosen]
        if isinstance(outcome, _Defect):
            return _rejected(
                snapshot_id=release.release_id,
                snapshot_digest=release.content_digest,
                decision_utc=decision_utc,
                query=query,
                panel=panel,
                period_rule=period_rule,
                code=outcome.code,
                message=_defect_message(query.entity, query.concept, chosen, outcome),
                step1_row_ids=step1_row_ids,
                error_period=chosen,
                error_versions=tuple(r.version for r in outcome.rows),
                is_reconstruction=_has_reconstruction(groups[chosen]),
            )
        if period_rule.max_age_months is not None and is_stale(
            outcome.fiscal_period.period_end, decision_utc, period_rule.max_age_months
        ):
            return missing(MissingDetail.STALE_OVER_MAX_AGE)
        return JoinResult(
            status=JoinStatus.SELECTED,
            step1_row_ids=step1_row_ids,
            step2=step2,
            period=outcome.period,
            version=outcome.version,
            value=outcome.value,
            units=outcome.units,
            row_id=outcome.row_id,
            published_at_precision=outcome.published_at_precision,
            is_reconstruction=_has_reconstruction(groups[chosen]),
            exclude_from_pit_claim=(
                outcome.vintage_status.is_verified is False if panel is Panel.EXPLORATORY else None
            ),
            snapshot_id=release.release_id,
            snapshot_digest=release.content_digest,
            decision_utc=decision_utc,
            entity=query.entity,
            concept=query.concept,
            panel=panel,
            period_rule=period_rule,
        )

    # No candidate period: first applicable detail of the W08.3 cascade.
    if panel is Panel.PIT and any(
        r.fiscal_period.is_annual and r.fiscal_period.period_end.year == period_rule.calendar_year
        for r in visible_for_key
    ):
        return missing(MissingDetail.UNVERIFIED_VINTAGE_ONLY, Route.EXPLORATORY_PANEL_ONLY)
    if not candidates:
        return missing(MissingDetail.NO_VISIBLE_ROWS)
    if (
        period_rule.max_age_months is not None
        and annual_periods
        and is_stale(
            period_end_of(max(annual_periods, key=period_end_of)),
            decision_utc,
            period_rule.max_age_months,
        )
    ):
        return missing(MissingDetail.STALE_OVER_MAX_AGE)
    return missing(MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR)


def _validated_inputs(
    source: ReleaseSource,
    decision_utc: datetime,
    queries: Iterable[Query],
    panel: Panel,
    period_rule: PeriodRule,
) -> tuple[datetime, tuple[Query, ...]]:
    """Validate the arguments once, at entry; the result does not depend on the query order."""
    if not isinstance(source, ReleaseSource):
        raise TypeError(
            "the as-of join reads a persistent WP1 release: pass a ReleaseSource, not "
            f"{type(source).__name__} (D35: no in-memory rows, no free-text snapshot label)"
        )
    d = _require_utc_decision(decision_utc)
    if not isinstance(panel, Panel):
        raise TypeError(f"panel must be a Panel, got {panel!r}")
    if not isinstance(period_rule, PeriodRule):
        raise TypeError(f"period_rule must be a PeriodRule, got {period_rule!r}")
    query_tuple = tuple(queries)  # one pass: a generator is consumed exactly once
    invalid = sorted(repr(q) for q in query_tuple if not isinstance(q, Query))
    if invalid:
        raise TypeError(f"queries must hold Query objects, got {', '.join(invalid)}")
    return d, query_tuple


def _join_verified(
    release: VerifiedRelease,
    decision_utc: datetime,
    queries: Sequence[Query],
    panel: Panel,
    period_rule: PeriodRule,
) -> tuple[JoinResult, ...]:
    """The decision logic over the rows of a verified release (inputs already validated)."""
    # Step 1a is the only pass over the unfiltered rows; nothing below sees a future row.
    visible = _visible_rows(release.rows, decision_utc)
    by_key: dict[tuple[str, str], list[StatementVersion]] = {}
    for row in visible:
        by_key.setdefault((row.entity, row.concept), []).append(row)
    return tuple(
        _select_one(
            by_key.get((q.entity, q.concept), ()),
            query=q,
            decision_utc=decision_utc,
            release=release,
            panel=panel,
            period_rule=period_rule,
        )
        for q in queries
    )


def as_of_join(
    source: ReleaseSource,
    decision_utc: datetime,
    *,
    queries: Iterable[Query],
    panel: Panel,
    period_rule: PeriodRule,
) -> tuple[JoinResult, ...]:
    """Run the [G p.6] join at decision ``d`` for each query (one record per query, in order).

    Args:
        source: the persistent WP1 release to read (registry, exact release id, normalized
            root). Its Parquet files are re-hashed against the registry and the dataset is
            validated at join time (D35); there is no in-memory row path.
        decision_utc: decision instant, timezone-aware UTC.
        queries: the ``(entity, concept)`` pairs to resolve (any iterable, consumed once).
        panel: ``Panel.PIT`` (verified vintages only) or ``Panel.EXPLORATORY`` (all rows,
            flagged ``exclude_from_PIT_claim``).
        period_rule: step-3 parameters (see :func:`june_formation_join` for the June rule).

    Returns:
        One :class:`JoinResult` per query, each carrying the release id and the verified
        digest. Rejections (ties, contradictory ordinals, digest mismatch) are returned as
        ``rejected`` records, never as a missing value or an older version;
        :meth:`JoinResult.raise_if_rejected` turns them into exceptions. If the release digest
        does not match, every record is ``rejected`` with ``SNAPSHOT_CONTENT_MISMATCH`` and no
        value is returned.

    Raises:
        TypeError / ValueError: for a non-``ReleaseSource`` source, a naive/non-UTC decision, a
            bad panel/rule/query.
        UnknownSnapshotError: the release id is not registered.
        StatementVersionSchemaError: the release holds an invalid row or dataset.
    """
    d, query_tuple = _validated_inputs(source, decision_utc, queries, panel, period_rule)
    try:
        release = load_verified_release(source)
    except SnapshotContentMismatchError as exc:
        return tuple(
            _rejected(
                snapshot_id=source.release_id,
                snapshot_digest=None,
                decision_utc=d,
                query=q,
                panel=panel,
                period_rule=period_rule,
                code=RejectionCode.SNAPSHOT_CONTENT_MISMATCH,
                message=str(exc),
            )
            for q in query_tuple
        )
    return _join_verified(release, d, query_tuple, panel, period_rule)


def as_of_join_one(
    source: ReleaseSource,
    decision_utc: datetime,
    *,
    entity: str,
    concept: str,
    panel: Panel,
    period_rule: PeriodRule,
) -> JoinResult:
    """Single-query form of :func:`as_of_join`."""
    (result,) = as_of_join(
        source,
        decision_utc,
        queries=[Query(entity, concept)],
        panel=panel,
        period_rule=period_rule,
    )
    return result


def june_formation_join(
    source: ReleaseSource,
    decision_utc: datetime,
    *,
    offset: int,
    queries: Iterable[Query],
    panel: Panel,
) -> tuple[JoinResult, ...]:
    """:func:`as_of_join` with the June-formation rule derived from ``d`` (W08, D29).

    If the rule is undefined (offset not 1 or 2, or ``d`` not in June New York time) every
    query is ``rejected`` with ``UNSUPPORTED_OFFSET`` / ``NOT_A_JUNE_DECISION``; no release
    content is read.
    """
    query_tuple = tuple(queries)  # consumed once here, then passed on as a tuple
    if not isinstance(source, ReleaseSource):
        raise TypeError(f"source must be a ReleaseSource, got {type(source).__name__}")
    d = _require_utc_decision(decision_utc)
    try:
        rule = june_formation_rule(d, offset)
    except PeriodRuleError as exc:
        invalid = sorted(repr(q) for q in query_tuple if not isinstance(q, Query))
        if invalid:
            raise TypeError(f"queries must hold Query objects, got {', '.join(invalid)}") from exc
        return tuple(
            _rejected(
                snapshot_id=source.release_id,
                snapshot_digest=None,
                decision_utc=d,
                query=q,
                panel=panel,
                period_rule=None,
                code=exc.code,
                message=exc.detail,
            )
            for q in query_tuple
        )
    return as_of_join(source, d, queries=query_tuple, panel=panel, period_rule=rule)
