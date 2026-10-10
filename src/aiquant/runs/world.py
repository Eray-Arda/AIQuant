"""The typed inputs of the runner and the single month builder of the real and synthetic run.

``RunnerWorld`` holds the daily bars (one frame, ``SimFinId`` numeric key plus ``security_id``
string used everywhere downstream), the rebuilt raw close (D41/D45), the security-type and
financial-class decisions as functions of the decision date, the identifier decisions and the export
window. It has no I/O: the real run builds it from the normalized release and the SEC records
(:mod:`aiquant.runs.real`), the synthetic run from the hand fixture with the declared split events,
types and financial classes injected (D78 U-R2, U-R3: :mod:`aiquant.runs.synthetic`).

:func:`month_universe` assembles, for one decision date ``d``, the 60-entry session windows by exact
session lookup and the price evidence at ``d`` and calls ``equity.universe.build_month``. A row
after ``d`` can never enter a window, and a first-row date after ``d`` is "no row yet" (look-ahead
is structurally impossible). The prices are converted from the vendor float to the vendor decimal
before any arithmetic (D53).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import polars as pl

from aiquant.equity.corporate_actions import (
    SPLIT_EVENT_SCHEMA,
    SplitDetection,
    SplitEvent,
)
from aiquant.equity.liquidity import TRAILING_SESSIONS
from aiquant.equity.universe import (
    MonthUniverse,
    PriceEvidence,
    SecurityMonthInput,
    SessionQuote,
    build_month,
    decision_window,
    exact_decimal_from_float,
)
from aiquant.factors.discontinuity import AcceptedSplit
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.storage.reasons import MissingReason

__all__ = [
    "BAR_COLUMNS",
    "DeclaredSplit",
    "FinancialClassFn",
    "RunnerWorld",
    "TypeDecisionFn",
    "accepted_split_events_by_name",
    "accepted_splits_by_name",
    "declared_split_detection",
    "first_row_dates",
    "month_universe",
]

#: Columns of the bar frame the runner reads (the normalized ``simfin_equity_bar`` names).
BAR_COLUMNS: tuple[str, ...] = (
    "SimFinId",
    "security_id",
    "Date",
    "Close",
    "Volume",
    "Dividend",
    "quote_status",
    "missing_reason",
    "missing_detail",
)
_RAW_COLUMNS = (
    "simfin_id",
    "Date",
    "raw_close_status",
    "cumulative_split_factor",
    "raw_close_missing_reason",
    "raw_close_missing_detail",
    "split_date_uncertain",
)
_QUOTE_OK = "ok"

#: ``(key, decision date) -> (type exclusion code or None, classification basis or None)``.
TypeDecisionFn = Callable[[int, date], tuple[str | None, str | None]]
#: ``(key, decision date) -> 'bank' | 'insurer' | None``.
FinancialClassFn = Callable[[int, date], str | None]


@dataclass(frozen=True, eq=False)
class RunnerWorld:
    """Everything a month needs; frozen, no I/O, never mutated by the runner.

    ``bars`` must be sorted by ``(SimFinId, Date)`` with unique keys (the builders ensure it);
    ``keys`` are the securities of the master (a key without bars is allowed: it has no row);
    ``name_of`` maps every key to the string id used in gates, formations and reports;
    ``first_row_date`` the date of the first row of each key that has rows; ``accepted_splits`` the
    accepted dated split events by string id (used by the U23 precount only).
    """

    bars: pl.DataFrame
    raw_close: pl.DataFrame
    keys: tuple[int, ...]
    name_of: Mapping[int, str]
    type_decision: TypeDecisionFn
    identifier_exclusion: Mapping[int, str | None]
    financial_class: FinancialClassFn
    export_first_date: date
    export_last_date: date
    first_row_date: Mapping[int, date]
    accepted_splits: Mapping[str, tuple[date, ...]]
    #: Accepted dated split events by name (effective date, factor, D42 uncertainty window start,
    #: kind): the events that may EXPLAIN a D79 flagged pair. ``accepted_splits`` keeps the dates
    #: only (the U23 precount reads them); this mapping is the rule's input (D79 (a), D81).
    accepted_split_events: Mapping[str, tuple[AcceptedSplit, ...]]

    def __post_init__(self) -> None:
        missing = [c for c in BAR_COLUMNS if c not in self.bars.columns]
        if missing:
            raise RunnerError(f"the bar frame lacks columns {missing}")
        absent = [c for c in _RAW_COLUMNS if c not in self.raw_close.columns]
        if absent:
            raise RunnerError(f"the raw-close frame lacks columns {absent}")
        if self.export_first_date > self.export_last_date:
            raise RunnerError("export_first_date must not be after export_last_date")
        names = [self.name_of[key] for key in self.keys]
        if len(set(names)) != len(names):
            raise RunnerError("security names must be unique")


def first_row_dates(bars: pl.DataFrame) -> dict[int, date]:
    """Date of the first row of every ``SimFinId`` of ``bars`` (any row, usable or not)."""
    return {
        int(key): first
        for key, first in bars.group_by("SimFinId")
        .agg(pl.col("Date").min())
        .sort("SimFinId")
        .rows()
    }


def _quote(
    close: float | None,
    volume: int | None,
    status: str,
    reason: str | None,
    detail: str | None,
) -> SessionQuote:
    """One window row: a usable quote (exact vendor decimal) or a missing quote with reason."""
    shares = None if volume is None else int(volume)
    if status == _QUOTE_OK and close is not None:
        return SessionQuote(exact_decimal_from_float(float(close)), shares)
    if status == _QUOTE_OK:
        # an ok row without a close is a malformed vendor row: missing, never zero
        return SessionQuote(None, shares, MissingReason.SCHEMA_ERROR.value, "ok_row_without_close")
    return SessionQuote(None, shares, reason or MissingReason.UNKNOWN.value, detail)


def month_universe(world: RunnerWorld, decision_date: date) -> MonthUniverse:
    """The WP8 universe of one decision date (``U``, screens, ``N``, records).

    Raises:
        InvariantViolationError: a member with a usable quote on ``d`` has no raw-close row.
        NotASessionError: ``decision_date`` is not an NYSE session.
    """
    sessions = decision_window(decision_date)
    position = {s: i for i, s in enumerate(sessions)}
    windows: dict[int, list[SessionQuote | None]] = {}
    in_window = world.bars.filter(
        (pl.col("Date") >= sessions[0]) & (pl.col("Date") <= decision_date)
    ).select(
        "SimFinId", "Date", "Close", "Volume", "quote_status", "missing_reason", "missing_detail"
    )
    for key, day, close, volume, status, reason, detail in in_window.iter_rows():
        index = position.get(day)
        if index is None:
            continue  # a vendor row on a day that is not an NYSE session is outside the window
        row = windows.setdefault(int(key), [None] * TRAILING_SESSIONS)
        row[index] = _quote(close, volume, status, reason, detail)
    at_d = {
        int(r["simfin_id"]): r
        for r in world.raw_close.filter(pl.col("Date") == decision_date)
        .select(_RAW_COLUMNS)
        .iter_rows(named=True)
    }
    empty: tuple[SessionQuote | None, ...] = (None,) * TRAILING_SESSIONS
    inputs: list[SecurityMonthInput] = []
    for key in world.keys:
        name = world.name_of[key]
        type_code, basis = world.type_decision(key, decision_date)
        window = tuple(windows[key]) if key in windows else empty
        last = window[-1]
        price: PriceEvidence | None = None
        if last is not None and last.close_usd is not None:
            raw = at_d.get(key)
            if raw is None:
                raise InvariantViolationError(f"no raw-close row for {name} on {decision_date}")
            status = str(raw["raw_close_status"])
            factor = raw["cumulative_split_factor"]
            price = PriceEvidence(
                close_usd=last.close_usd,
                cumulative_factor=int(factor) if status == "ok" and factor is not None else None,
                raw_close_status=status,
                missing_reason=raw["raw_close_missing_reason"],
                missing_detail=raw["raw_close_missing_detail"],
                split_date_uncertain=bool(raw["split_date_uncertain"]),
            )
        inputs.append(
            SecurityMonthInput(
                security_id=name,
                type_exclusion=type_code,
                identifier_exclusion=world.identifier_exclusion.get(key),
                financial_class=world.financial_class(key, decision_date),
                window=window,
                first_row_session=world.first_row_date.get(key),
                price=price,
                type_basis=basis,
            )
        )
    return build_month(
        decision_date,
        sessions,
        inputs,
        history_start_session=world.export_first_date,
        keep_series=False,
    )


# --- declared split evidence (synthetic runs, D78 U-R2) ----------------------------------------
@dataclass(frozen=True)
class DeclaredSplit:
    """One declared accepted dated split of one security (reference data, never detected).

    ``uncertain_from_date`` is the start of the date-uncertainty window (D42/D65); ``None`` means
    no window. The same table is given to a full run and to its prefix runs (variant a, D78 U-R1).
    """

    security_id: str
    effective_date: date
    factor: int
    uncertain_from_date: date | None = None
    date_uncertainty_rows: int | None = None
    kind: str = "forward_split"

    def __post_init__(self) -> None:
        if isinstance(self.factor, bool) or self.factor < 2:
            raise RunnerError(f"a declared split factor must be an int >= 2, got {self.factor!r}")


def _declared_events(
    key_of: Mapping[str, int], declared: Sequence[DeclaredSplit]
) -> tuple[SplitEvent, ...]:
    """``SplitEvent`` objects; ``cum_factor_before`` = own factor times every later accepted one."""
    by_security: dict[str, list[DeclaredSplit]] = {}
    for split in declared:
        if split.security_id not in key_of:
            raise RunnerError(f"declared split for unknown security {split.security_id!r}")
        by_security.setdefault(split.security_id, []).append(split)
    events: list[SplitEvent] = []
    for name in sorted(by_security):
        ordered = sorted(by_security[name], key=lambda s: s.effective_date)
        running = 1
        before: dict[int, int] = {}
        for index in range(len(ordered) - 1, -1, -1):
            running *= ordered[index].factor
            before[index] = running
        for index, split in enumerate(ordered):
            events.append(
                SplitEvent(
                    simfin_id=key_of[name],
                    ticker=None,
                    detection_basis="declared",
                    event_kind=split.kind,
                    status="accepted",
                    unsupported_reason=None,
                    effective_date=split.effective_date,
                    effective_date_basis="declared",
                    factor=split.factor,
                    cum_factor_before=before[index],
                    cum_factor_after=None,
                    pre_run_rows=0,
                    pre_run_start_date=None,
                    pre_run_gcd=None,
                    post_window_rows=0,
                    post_window_gcd=None,
                    post_window_non_divisible_rows=None,
                    log10_p_chance_pre_run=None,
                    p_effective_date_earlier=None,
                    date_uncertainty_rows=split.date_uncertainty_rows,
                    uncertain_from_date=split.uncertain_from_date,
                    close_min_ratio_in_window=None,
                    close_n_fold_step=None,
                )
            )
    return tuple(events)


def declared_split_detection(
    key_of: Mapping[str, int], declared: Sequence[DeclaredSplit]
) -> SplitDetection:
    """A ``SplitDetection`` made of declared events; every security is assessable.

    The result goes through the production ``reconstruct_raw_close`` like a detected one. A
    security without a declared event has factor 1 for the whole file (declared reference data
    says there is no split to undo).
    """
    objects = _declared_events(key_of, declared)
    accepted: dict[int, int] = {}
    for event in objects:
        accepted[event.simfin_id] = accepted.get(event.simfin_id, 0) + 1
    assessment = pl.DataFrame(
        [
            {
                "simfin_id": key,
                "evidence_rows": TRAILING_SESSIONS,
                "assessable": True,
                "n_accepted": accepted.get(key, 0),
                "n_unsupported": 0,
            }
            for key in sorted(key_of.values())
        ],
        schema={
            "simfin_id": pl.Int64,
            "evidence_rows": pl.Int64,
            "assessable": pl.Boolean,
            "n_accepted": pl.Int64,
            "n_unsupported": pl.Int64,
        },
    )
    events = pl.DataFrame([e.to_row() for e in objects], schema=SPLIT_EVENT_SCHEMA)
    return SplitDetection(
        min_run=TRAILING_SESSIONS, events=events, assessment=assessment, event_objects=objects
    )


def accepted_splits_by_name(
    detection: SplitDetection, name_of: Mapping[int, str]
) -> dict[str, tuple[date, ...]]:
    """Accepted dated split effective dates by security name (sorted), from any detection."""
    out: dict[str, list[date]] = {}
    for event in detection.event_objects:
        if event.status == "accepted" and event.effective_date is not None:
            name = name_of.get(event.simfin_id)
            if name is not None:
                out.setdefault(name, []).append(event.effective_date)
    return {name: tuple(sorted(days)) for name, days in sorted(out.items())}


def accepted_split_events_by_name(
    detection: SplitDetection, name_of: Mapping[int, str]
) -> dict[str, tuple[AcceptedSplit, ...]]:
    """Accepted dated split events by name (sorted), with factor and D42 uncertainty window.

    The D79 (a) explanation reads these events; an accepted event without an effective date is
    dropped (an undated post-export factor explains nothing, D45).
    """
    out: dict[str, list[AcceptedSplit]] = {}
    for event in detection.event_objects:
        if event.status != "accepted" or event.effective_date is None or event.factor is None:
            continue
        name = name_of.get(event.simfin_id)
        if name is None:
            continue
        out.setdefault(name, []).append(
            AcceptedSplit(
                effective_date=event.effective_date,
                factor=event.factor,
                uncertain_from_date=event.uncertain_from_date,
                kind=event.event_kind,
            )
        )
    return {
        name: tuple(sorted(events, key=lambda s: (s.effective_date, s.factor)))
        for name, events in sorted(out.items())
    }
