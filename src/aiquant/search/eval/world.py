"""The evaluator's declared world: the tables it reads, and the region-named gate on every read.

Design: ``specs/c3_design.md`` sections 3 (stages 2 and 6), 5 (region discipline), 14 (reading 7).

The world is the 0B table contract as data: derived UTC daily bars (PD2/PD23), hourly bars, realized
funding settlements with their D98 settlement marks (PD19/D98), hourly mark bars, the PB2 membership
ledger (``universe_member``) and the instrument metadata (PD5/PD9). Every value is exact
(:class:`fractions.Fraction` or :class:`~aiquant.search.dsl.Missing`); no float is constructed from
a price, a quantity, a weight or a return.

**Region discipline (PD51).** Every read goes through
:func:`aiquant.holdout.seal.require_in_region` with the store and the row's own day: the normalized
venue tables (hourly bars, funding, mark bars, the membership ledger) declare ``normalized_bars``;
the derived daily bars declare ``derived_daily_bars``. A read outside the context's declared region
raises ``SealedAccessError(REGION_OUT_OF_SCOPE)`` **before the row is returned**, both at load time
(no out-of-region row ever enters the world) and at read time (the stage that reads a day names it).
The evaluator holds no path to the sealed-results store and never names it.

**Availability (D86/PD19/PB2).** A derived daily bar of day ``d`` is available at ``t`` iff its
``close_time`` is **strictly** before ``t``; a funding settlement is an input only when its
``calc_time`` is strictly before ``t``; the membership row for ``t`` is observable **at** ``t``. The
predicate is C2's :func:`~aiquant.search.dsl.refuse_non_strict`, reused so one vocabulary describes
one rule.

**Missing is never zero.** A bar that is present but unusable carries its own reason code
(``outage`` for the 23-of-24 gap, ``no_trade`` for a stale zero-volume day that still counts as a
genuine zero return — PD23); a slot before the panel's first row is ``pre_listing``; a slot inside
the panel with no row at all is a gap carrying ``outage``. The reason travels with the value.
"""

from __future__ import annotations

import bisect
import csv
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Final, TypeVar

from aiquant.holdout.seal import AccessContext, Store, require_in_region
from aiquant.search.dsl import Missing, MissingReason, Refusal, refuse_non_strict
from aiquant.search.eval.cachekeys import data_version_of, sha256_prefixed
from aiquant.search.eval.errors import EvaluationInputError, MissingObservationError

__all__ = [
    "DAILY_FILE",
    "FUNDING_FILE",
    "HOURLY_FILE",
    "MARK_FILE",
    "MEMBERSHIP_FILE",
    "RELEASE_FILES",
    "DailyBar",
    "FundingRow",
    "HourlyBar",
    "InstrumentTerms",
    "MarkBar",
    "MemberRow",
    "WorldTables",
    "decision_instant_text",
    "fill_instant_text",
    "load_world_tables",
    "parse_instant_text",
    "render_instant_text",
]

#: The five release tables the world's data version digests, in the declared R18 file order.
DAILY_FILE: Final = "bars_daily.csv"
HOURLY_FILE: Final = "bars_hourly.csv"
FUNDING_FILE: Final = "funding.csv"
MARK_FILE: Final = "hourly_mark_bars.csv"
MEMBERSHIP_FILE: Final = "universe_member.csv"
RELEASE_FILES: Final = (DAILY_FILE, HOURLY_FILE, FUNDING_FILE, MARK_FILE, MEMBERSHIP_FILE)

#: The fixture's own metadata file (an input of the fixture directory, not a release table).
INSTRUMENTS_FILE: Final = "00_inputs.yaml"

_INSTANT_RE: Final = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\.(\d{3})Z")
_DAY_RE: Final = re.compile(r"\d{4}-\d{2}-\d{2}")

#: The declared tape gap of the fixture world's fill rule (fixture ``world.price_rule``).
TAPE_GAP: Final = Fraction(1001, 1000)

#: The declared D86 mark/trade dislocation (fixture ``settlement_mark_alternative_rule``).
MARK_DISLOCATION: Final = Fraction(1, 4)


def parse_instant_text(text: str) -> datetime:
    """Parse the fixture's millisecond-precision UTC instant ``YYYY-MM-DDTHH:MM:SS.mmmZ``.

    Raises:
        EvaluationInputError: the string is not that canonical form.
    """
    match = _INSTANT_RE.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        raise EvaluationInputError(f"not a canonical millisecond UTC instant: {text!r}")
    year, month, day, hour, minute, second, milli = (int(g) for g in match.groups())
    try:
        return datetime(year, month, day, hour, minute, second, milli * 1000, tzinfo=UTC)
    except ValueError as exc:  # pragma: no cover - the regex fixes the shape
        raise EvaluationInputError(f"not a canonical millisecond UTC instant: {text!r}") from exc


def render_instant_text(instant: datetime) -> str:
    """Render a UTC instant in the fixture's millisecond form (the inverse of the parser)."""
    offset = instant.utcoffset()
    if instant.tzinfo is None or offset is None or offset.total_seconds() != 0:
        raise EvaluationInputError("an instant must be timezone-aware UTC")
    return (
        f"{instant.year:04d}-{instant.month:02d}-{instant.day:02d}T"
        f"{instant.hour:02d}:{instant.minute:02d}:{instant.second:02d}."
        f"{instant.microsecond // 1000:03d}Z"
    )


def decision_instant_text(day_iso: str) -> str:
    """The ``daily_00_UTC`` decision instant of a decision day (the fixture's convention)."""
    if not isinstance(day_iso, str) or _DAY_RE.fullmatch(day_iso) is None:
        raise EvaluationInputError(f"a decision day must be a quoted YYYY-MM-DD date: {day_iso!r}")
    return f"{day_iso}T00:00:00.000Z"


def fill_instant_text(day_iso: str) -> str:
    """The PD20/D83 fill instant: the bar that **opens one hour after** the 00:00 decision."""
    return f"{day_iso}T01:00:00.000Z"


def _fraction(text: str, *, what: str) -> Fraction:
    """Parse an exact decimal string (never through a float)."""
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise EvaluationInputError(f"{what}: not an exact decimal value: {text!r}") from exc


def _optional_fraction(text: str, *, what: str) -> Fraction | None:
    if text == "":
        return None
    return _fraction(text, what=what)


def _bool(text: str, *, what: str) -> bool:
    if text == "true":
        return True
    if text == "false":
        return False
    raise EvaluationInputError(f"{what}: expected 'true' or 'false', got {text!r}")


def _terminal_reason(text: str, *, what: str) -> MissingReason:
    if text == "":
        raise EvaluationInputError(f"{what}: an empty reason code is not a reason")
    if text == "no_trade":
        return MissingReason.NO_TRADE
    try:
        return MissingReason(text)
    except ValueError as exc:
        raise EvaluationInputError(f"{what}: unknown [G p.7] reason code {text!r}") from exc


# ------------------------------------------------------------------------------------------- rows
@dataclass(frozen=True, slots=True)
class DailyBar:
    """One derived UTC daily bar (PD2/PD23); ``reason`` is set whenever ``usable`` is false."""

    instrument_id: str
    symbol: str
    day: int
    date_iso: str
    close: Fraction
    quote_volume: Fraction
    hours: int
    close_time_iso: str
    usable: bool
    reason: MissingReason | None


@dataclass(frozen=True, slots=True)
class HourlyBar:
    """One hourly bar; ``kind`` is the fixture's declared role (fill bar, signal-price bar, …)."""

    instrument_id: str
    symbol: str
    open_time_iso: str
    close_time_iso: str
    open: Fraction
    high: Fraction
    low: Fraction
    close: Fraction
    volume: Fraction
    quote_volume: Fraction
    kind: str


@dataclass(frozen=True, slots=True)
class FundingRow:
    """One realized funding settlement with its D98 mark and the labelled D86 alternative."""

    instrument_id: str
    calc_time_iso: str
    interval_hours: int
    rate: Fraction
    settlement_mark: Fraction
    d86_alternative: Fraction


@dataclass(frozen=True, slots=True)
class MarkBar:
    """One hourly mark bar: the D98 settlement mark is its ``open`` at the settlement instant."""

    instrument_id: str
    open_time_iso: str
    close_time_iso: str
    mark_open: Fraction
    mark_close: Fraction


@dataclass(frozen=True, slots=True)
class MemberRow:
    """One row of the PB2 membership ledger (``universe_member``); eligibility's authority."""

    universe_id: str
    decision_time_iso: str
    instrument_id: str
    eligible: bool
    lagged_rank: int
    lagged_median_daily_quote_volume: Fraction
    exclusion_reasons: str
    supporting_information_cutoff_iso: str


@dataclass(frozen=True, slots=True)
class InstrumentTerms:
    """The declared contract metadata of one instrument (PD5/PD9/PD21)."""

    instrument_id: str
    symbol: str
    lot_step: Fraction
    tick_size: Fraction
    min_notional: Fraction
    funding_interval_hours: int


# ------------------------------------------------------------------------------------------ world
T = TypeVar("T")


def _by_day(rows: Sequence[T], *, key: Callable[[T], str]) -> Mapping[str, tuple[T, ...]]:
    """One table's rows grouped by day, in the table's own declared order.

    The four day readers (:meth:`WorldTables.daily_day` and friends) are then O(rows of that day)
    instead of a full-table scan per call; the rows are the same objects in the same order, so a
    reader's tuple is unchanged (``specs/p2_design.md`` §19). A day with no row is simply absent
    from the mapping, and the readers return the empty tuple for it exactly as the scans did.
    """
    grouped: dict[str, list[T]] = {}
    for row in rows:
        grouped.setdefault(key(row), []).append(row)
    return {day: tuple(items) for day, items in grouped.items()}


class WorldTables:
    """The gated world tables plus the region-named accessors the pipeline reads through.

    Instances are built by :func:`load_world_tables` (which gates every row) or by
    :meth:`injected_closes` (which rebuilds the price columns under the world's own declared price
    rules). The class is intentionally not a frozen dataclass: the row collections are validated
    once in :meth:`_validate` and are never mutated afterwards — no method writes to them.
    """

    def __init__(
        self,
        *,
        context: AccessContext,
        data_version: str,
        release_tables: tuple[tuple[str, bytes], ...],
        membership_bytes: bytes,
        instruments: Mapping[str, InstrumentTerms],
        daily: Sequence[DailyBar],
        hourly: Sequence[HourlyBar],
        funding: Sequence[FundingRow],
        marks: Sequence[MarkBar],
        membership: Sequence[MemberRow],
        price_variant: str = "as_declared",
    ) -> None:
        self.context = context
        self.data_version = data_version
        self.price_variant = price_variant
        self.release_tables = release_tables
        self.membership_bytes = membership_bytes
        self.instruments = dict(instruments)
        self.daily = tuple(daily)
        self.hourly = tuple(hourly)
        self.funding = tuple(funding)
        self.marks = tuple(marks)
        self.membership = tuple(membership)
        self._validate()

    # -- validation -------------------------------------------------------------------------
    def _validate(self) -> None:
        """Refuse a world whose tables contradict themselves (the declared rules are checked)."""
        day_dates: dict[int, str] = {}
        seen_daily: set[tuple[str, int]] = set()
        for bar in self.daily:
            key = (bar.instrument_id, bar.day)
            if key in seen_daily:
                raise EvaluationInputError(f"duplicate daily bar {key}")
            seen_daily.add(key)
            previous = day_dates.setdefault(bar.day, bar.date_iso)
            if previous != bar.date_iso:
                raise EvaluationInputError(f"day {bar.day} is both {previous} and {bar.date_iso}")
            if bar.hours < 0:
                raise EvaluationInputError(f"{bar.instrument_id} day {bar.day}: negative hours")
            if bar.usable and bar.reason is not None and bar.reason is not MissingReason.NO_TRADE:
                raise EvaluationInputError(
                    f"{bar.instrument_id} day {bar.day}: a usable bar carries reason "
                    f"{bar.reason.value!r}; only the stale no_trade reason accompanies a usable bar"
                )
            if not bar.usable and bar.reason is None:
                raise EvaluationInputError(
                    f"{bar.instrument_id} day {bar.day}: an unusable bar needs a reason code"
                )
        self._days = day_dates
        seen_funding: set[tuple[str, str]] = set()
        funding_day_sets: dict[str, set[str]] = {}
        for settlement in self.funding:
            settlement_key = (settlement.instrument_id, settlement.calc_time_iso)
            if settlement_key in seen_funding:
                raise EvaluationInputError(f"duplicate funding settlement {settlement_key}")
            seen_funding.add(settlement_key)
            if settlement.interval_hours <= 0:
                raise EvaluationInputError(f"{settlement_key}: a funding interval must be positive")
            funding_day_sets.setdefault(settlement.instrument_id, set()).add(
                settlement.calc_time_iso[:10]
            )
        # the funding stream's own day span per instrument: the reason of an instrument-day with no
        # settlement row is derived from it when the instrument carries no derived daily bar
        self._funding_days = {name: tuple(sorted(days)) for name, days in funding_day_sets.items()}
        self._daily_index = {(bar.instrument_id, bar.day): bar for bar in self.daily}
        # per-instrument day lists and month coverage: the held-mark and termination reads are
        # otherwise O(rows) each, and a full-span walk asks them once per held name per day
        by_instrument: dict[str, list[int]] = {}
        months: dict[str, set[str]] = {}
        for bar in self.daily:
            by_instrument.setdefault(bar.instrument_id, []).append(bar.day)
            months.setdefault(bar.instrument_id, set()).add(bar.date_iso[:7])
        self._bar_days = {name: tuple(sorted(days)) for name, days in by_instrument.items()}
        self._months = {name: frozenset(covered) for name, covered in months.items()}
        # per-day slices of the four day readers (specs/p2_design.md §19): each reader used to
        # re-scan its whole table per call, and a full-span walk calls them once or twice per day
        # per walk — 1.37 billion row tests on the complete tape (measured). The slices hold the
        # same rows in the same declared order, so every returned tuple is unchanged.
        self._daily_by_date = _by_day(self.daily, key=lambda bar: bar.date_iso)
        self._hourly_by_day = _by_day(self.hourly, key=lambda bar: bar.open_time_iso[:10])
        self._funding_by_day = _by_day(self.funding, key=lambda row: row.calc_time_iso[:10])
        self._marks_by_day = _by_day(self.marks, key=lambda mark: mark.open_time_iso[:10])
        # the membership ledger's rows by decision instant: the panel builder and the declared
        # baseline resolver ask for one decision at a time, and the ledger is the largest table of
        # the complete tape (the same per-day read, the same scan)
        self._membership_by_decision = _by_day(
            self.membership, key=lambda row: row.decision_time_iso
        )
        # the day index by date, built once (``day_dates`` hands out a copy, and the held-mark and
        # IC reads asked for a day index per row: a copy per call is the same quadratic trap)
        self._index_by_date = {date_iso: index for index, date_iso in day_dates.items()}
        # the declared instrument set (a set union over every daily and membership row, otherwise
        # rebuilt on every read of a walk's own day)
        names = {bar.instrument_id for bar in self.daily}
        names.update(row.instrument_id for row in self.membership)
        self._instrument_ids = tuple(sorted(names))
        # an hourly key carries its declared kind: the fixture's own day-3 derivation rows and its
        # signal-price row share an open_time, and collapsing them would merge two declared facts
        self._hourly_index = {
            (bar.instrument_id, bar.open_time_iso, bar.kind): bar for bar in self.hourly
        }
        self._funding_index = {(row.instrument_id, row.calc_time_iso): row for row in self.funding}
        self._mark_index = {(row.instrument_id, row.open_time_iso): row for row in self.marks}
        self._membership_index = {
            (row.instrument_id, row.decision_time_iso): row for row in self.membership
        }
        if len(self._hourly_index) != len(self.hourly):
            raise EvaluationInputError("duplicate hourly bar key")
        if len(self._mark_index) != len(self.marks):
            raise EvaluationInputError("duplicate mark bar key")
        if len(self._membership_index) != len(self.membership):
            raise EvaluationInputError("duplicate membership row key")

    # -- identity ---------------------------------------------------------------------------
    @property
    def day_dates(self) -> Mapping[int, str]:
        """``{day index: ISO date}`` as the world declares it."""
        return dict(self._days)

    def cache_data_version(self) -> str:
        """The data version used in a cache key: the R18 digest, plus the price variant if injected.

        The declared world's key is exactly the fixture's pinned digest; an injected world is
        different data and keys differently, which this explicit variant makes visible.
        """
        if self.price_variant == "as_declared":
            return self.data_version
        variant = self.price_variant
        return sha256_prefixed(f"{self.data_version}|variant={variant}")

    def instrument_ids(self) -> tuple[str, ...]:
        """Every instrument the world declares (daily bars + membership), sorted.

        Built once in :meth:`_validate` (the rows never change afterwards): the walk asks for the
        declared set once per day, and rebuilding it per call is a set union over every daily and
        membership row.
        """
        return self._instrument_ids

    def day_index_of(self, day_iso: str) -> int:
        """The day index of a quoted date.

        Raises:
            EvaluationInputError: the date is not a day of this world.
        """
        try:
            return self._index_by_date[day_iso]
        except KeyError as exc:
            raise EvaluationInputError(f"{day_iso}: not a day of this world") from exc

    def terms(self, instrument_id: str) -> InstrumentTerms:
        """The declared terms of one instrument.

        Raises:
            EvaluationInputError: the instrument is not declared.
        """
        try:
            return self.instruments[instrument_id]
        except KeyError as exc:
            raise EvaluationInputError(f"{instrument_id}: no declared instrument terms") from exc

    # -- region-named reads -----------------------------------------------------------------
    def _gate(self, store: Store, day_iso: str) -> None:
        """The PD51 gate: name the store and the row's day before returning any row."""
        require_in_region(self.context, store=store, day_iso=day_iso)

    def daily_day(self, day_iso: str) -> tuple[DailyBar, ...]:
        """Every derived daily bar dated ``day_iso``, region-gated (`derived_daily_bars`)."""
        self._gate(Store.DERIVED_DAILY_BARS, day_iso)
        return self._daily_by_date.get(day_iso, ())

    def hourly_day(self, day_iso: str) -> tuple[HourlyBar, ...]:
        """Every hourly bar opening on ``day_iso``, region-gated (`normalized_bars`)."""
        self._gate(Store.NORMALIZED_BARS, day_iso)
        return self._hourly_by_day.get(day_iso, ())

    def funding_day(self, day_iso: str) -> tuple[FundingRow, ...]:
        """Every realized settlement at an instant on ``day_iso``, region-gated."""
        self._gate(Store.NORMALIZED_BARS, day_iso)
        return self._funding_by_day.get(day_iso, ())

    def funding_day_cells(self, day_iso: str) -> Mapping[str, Fraction | Missing]:
        """Every declared instrument's realized funding total of one completed UTC day (PD19).

        The cell is the **exact rational sum** of the settlement rates the funding table carries
        for that instrument on that UTC date (``[day 00:00, day+1 00:00)``); a position held through
        the day pays every settlement, so the day's funding multiple is their sum. The day is
        region-gated (``Store.NORMALIZED_BARS``) **before** any row is returned, even when the table
        carries no row for it.

        An instrument with no settlement row on the day gets a :class:`Missing` carrying the reason
        the world's own tables derive ([G p.7]; never a zero):

        * ``pre_listing`` — the day is before the instrument's first derived daily bar (or, for an
          instrument with no daily bar at all, before its first funding day);
        * ``terminated`` — the day is after the instrument's last derived daily bar (or its last
          funding day);
        * ``outage`` — the day lies inside the instrument's observed life and the feed carries no
          settlement (a coverage hole, not a zero and not an inferred settlement).

        Raises:
            SealedAccessError: the day lies outside the context's declared region (fails closed).
        """
        self._gate(Store.NORMALIZED_BARS, day_iso)
        totals: dict[str, Fraction] = {}
        for row in self._funding_by_day.get(day_iso, ()):
            totals[row.instrument_id] = totals.get(row.instrument_id, Fraction(0)) + row.rate
        cells: dict[str, Fraction | Missing] = {}
        for instrument_id in self._instrument_ids:
            total = totals.get(instrument_id)
            if total is not None:
                cells[instrument_id] = total
            else:
                cells[instrument_id] = Missing(self._funding_missing_reason(instrument_id, day_iso))
        return cells

    def _funding_missing_reason(self, instrument_id: str, day_iso: str) -> MissingReason:
        """The [G p.7] reason of an instrument-day with no settlement row.

        The classification is the one pinned in ``specs/funding_panel_design.md`` §2.2.

        The classification reads only the world's own tables: the instrument's derived daily-bar
        span when it has one, else its funding-stream span. A day before the observed life is
        ``pre_listing``; a day after it is ``terminated``; a day inside it is a coverage hole
        (``outage``).
        """
        bar_days = self._bar_days.get(instrument_id)
        if bar_days:
            first = self._days[bar_days[0]]
            last = self._days[bar_days[-1]]
            if day_iso < first:
                return MissingReason.PRE_LISTING
            if day_iso > last:
                return MissingReason.TERMINATED
            return MissingReason.OUTAGE
        funding_days = self._funding_days.get(instrument_id)
        if not funding_days or day_iso < funding_days[0]:
            return MissingReason.PRE_LISTING
        if day_iso > funding_days[-1]:
            return MissingReason.TERMINATED
        return MissingReason.OUTAGE

    def marks_day(self, day_iso: str) -> tuple[MarkBar, ...]:
        """Every mark bar opening on ``day_iso``, region-gated (`normalized_bars`)."""
        self._gate(Store.NORMALIZED_BARS, day_iso)
        return self._marks_by_day.get(day_iso, ())

    def membership_at(self, decision_iso: str) -> tuple[MemberRow, ...]:
        """The membership rows keyed at ``decision_iso``, region-gated (`normalized_bars`)."""
        day_iso = decision_iso[:10]
        self._gate(Store.NORMALIZED_BARS, day_iso)
        return self._membership_by_decision.get(decision_iso, ())

    def tape_has_ended(self, instrument_id: str, day_iso: str) -> bool:
        """Whether the instrument's published tape ends **before** ``day_iso`` (the venue ended it).

        The world's daily rows are the venue's own record for the panel, and a delisted contract's
        ranked rows simply stop (the M2 daily contract carries no termination cell; ``specs/
        p2_design.md`` §12 E-P2-4): an instrument with no row on ``day_iso`` or later has been
        ENDED by the venue. That is the class-10 fact the PB5 books read from the archive's periods
        ("the day's month is strictly after the symbol's last archived period, the venue ENDED the
        instrument", ``crypto/baselines/trend.py``: the held position is closed at its last
        observed close there). A hole **inside** the tape — no row today, but a later one exists —
        is a data gap, not a termination, and a held position is never marked from an unobserved
        day.

        Raises:
            EvaluationInputError: the day is not a day of this world, or the instrument is not
                declared by it at all (an undeclared instrument has no tape to reason about).
        """
        index = self._day_index_of(day_iso)
        days = self._bar_days.get(instrument_id)
        if not days:
            raise EvaluationInputError(
                f"{instrument_id}: the world declares no daily bar for it, so its tape has no end "
                "to read (an undeclared instrument is not a terminated one)"
            )
        return days[-1] < index

    def _day_index_of(self, day_iso: str) -> int:
        """The day index of a quoted date (see :meth:`day_index_of`)."""
        return self.day_index_of(day_iso)

    # -- availability-gated value reads ------------------------------------------------------
    def daily_bar(self, instrument_id: str, day: int) -> DailyBar | None:
        """The daily bar of one instrument on one day index, or ``None`` (no region gate here).

        The caller must already have gated the day: this is the pure lookup the gated day readers
        feed, kept separate so the panel builder can walk a *gated* day slice without re-gating
        every cell.
        """
        return self._daily_index.get((instrument_id, day))

    def newest_bar_before(self, instrument_id: str, decision_iso: str) -> DailyBar | Missing:
        """The newest daily bar available at the decision instant (D86: ``close_time < t``).

        Returns a :class:`~aiquant.search.dsl.Missing` with ``pre_listing`` when the panel has no
        earlier row for the instrument, and with the bar's own reason when the row is present but
        unusable (PD23). The strict-availability predicate is C2's, so an equal-to-``t`` close_time
        refuses with C2's own code before any value is returned.

        Raises:
            EvaluationInputError: a bar's ``close_time`` is after the decision instant (an
                out-of-region-in-time row: the strict test is a design invariant, not a filter that
                silently drops data).
        """
        decision = parse_instant_text(decision_iso)
        candidates: list[DailyBar] = []
        for bar in self.daily:
            if bar.instrument_id != instrument_id:
                continue
            close_time = parse_instant_text(bar.close_time_iso)
            if close_time < decision:
                candidates.append(bar)
            elif close_time == decision:
                refusal = refuse_non_strict(close_time, decision, node=f"close({instrument_id})")
                assert refusal is not None  # noqa: S101 - equality refuses by construction
                raise EvaluationInputError(_refusal_text(refusal))
        if not candidates:
            return Missing(MissingReason.PRE_LISTING)
        newest = max(candidates, key=lambda bar: (bar.day, bar.close_time_iso))
        if not newest.usable:
            return Missing(_missing_reason(newest))
        return newest

    def close_value(self, instrument_id: str, decision_iso: str) -> Fraction | Missing:
        """The close value of the newest available bar (its reason when it is unusable)."""
        bar = self.newest_bar_before(instrument_id, decision_iso)
        if isinstance(bar, Missing):
            return bar
        return bar.close

    def close_reason(self, instrument_id: str, decision_iso: str) -> MissingReason | None:
        """The reason code accompanying the newest available bar (``no_trade`` on a stale bar)."""
        bar = self.newest_bar_before(instrument_id, decision_iso)
        if isinstance(bar, Missing):
            return MissingReason(bar.reason.value)
        return bar.reason

    def fill_bar(self, instrument_id: str, decision_iso: str) -> HourlyBar:
        """The PD20/D83 fill bar: the hourly bar that opens one hour after the decision instant.

        Raises:
            MissingObservationError: the bar is absent (no fill is ever simulated at the signal
                price, and a missing execution bar stops the trade).
        """
        decision = parse_instant_text(decision_iso)
        target = render_instant_text(decision + timedelta(hours=1))
        bar = self._hourly_index.get((instrument_id, target, "fill_bar"))
        if bar is None:
            raise MissingObservationError(
                f"{instrument_id}: no hourly bar opens at {target}, one hour after the decision "
                f"{decision_iso}; a fill cannot occur at the signal price",
                reason=MissingReason.NO_TRADE,
            )
        return bar

    def fill_bar_if_any(self, instrument_id: str, decision_iso: str) -> HourlyBar | None:
        """The PD20/D83 fill bar, or ``None`` when the venue published none at that instant.

        The non-raising read the walk uses for a name that carries a target: an order with no fill
        bar is **unfilled** (the PB5 books' ``no_trade`` rule, design section 6/PD24 — the position
        stands and the gap is recorded), never an invented price and never a whole-run refusal.
        """
        decision = parse_instant_text(decision_iso)
        target = render_instant_text(decision + timedelta(hours=1))
        return self._hourly_index.get((instrument_id, target, "fill_bar"))

    def signal_price(self, instrument_id: str, decision_iso: str) -> Fraction | None:
        """The forbidden fill price: the newest close at the decision (published, never used)."""
        bar = self.newest_bar_before(instrument_id, decision_iso)
        if isinstance(bar, Missing):
            return None
        return bar.close

    def held_mark_at_day(self, instrument_id: str, day: int) -> tuple[Fraction, str] | Missing:
        """The close used to MARK an already-held position on one day, with its provenance.

        The declared readings of the PB5 books (``crypto/baselines/trend.py::held_mark``, whose own
        docstring is the ruling) and of the panel's own gap classification
        (``specs/pb2_design.md`` §8, ``specs/pb5_design.md`` §12/§13):

        * a **usable** bar marks at its close (the walk's ``daily_close``: the same value
          ``close_at_day`` returns);
        * an **incomplete day** — fewer than 24 hourly slots — still holds a *fresh, real venue
          observation*, the last hour that traded, and that is what a held position is marked at
          (D68's prohibition targets carrying an OLD day's mark forward without a fresh quote, and
          PD23's complete-day rule governs usability for signals, fills, eligibility and the
          benchmark composition, never this mark). The published provenance is the books' own
          string, ``incomplete_day_last_close(hours=<n>,reason=<code>)``;
        * a **row-less day of a month the instrument's own archive carries** is a venue **no-trade
          day** (the venue omits hours without trades, ``pb2_design.md`` §8): the mark is
          **unchanged** — the prior observation — the day's contribution is exactly zero, and the
          provenance is ``venue_no_trade_day(prior_mark=<day>)``;
        * a row-less day of a month the instrument's archive does **not** carry is an **acquisition
          hole** and refuses (a data problem is never masked by a stale price): the :class:`Missing`
          carries the day's own reason.

        Returns:
            ``(value, provenance)`` for a markable day, or a :class:`Missing` carrying the day's
            own reason (never a zero, and never an invented price).

        Raises:
            EvaluationInputError: the instrument is not declared by the world, or a row-less day
                inside a covered month has no earlier observation at all (nothing to carry).
        """
        bar = self._daily_index.get((instrument_id, day))
        if bar is None:
            return self._mark_without_a_bar(instrument_id, day)
        if bar.usable:
            return bar.close, "daily_close"
        if bar.close > 0 and bar.hours >= 1:
            reason = bar.reason.value if bar.reason is not None else "unknown"
            return (
                bar.close,
                f"incomplete_day_last_close(hours={bar.hours},reason={reason})",
            )
        return Missing(_missing_reason(bar))

    def _mark_without_a_bar(self, instrument_id: str, day: int) -> tuple[Fraction, str] | Missing:
        """The held mark of a day the instrument carries no bar for (the class-9/hole split)."""
        if instrument_id not in self._bar_days:
            raise EvaluationInputError(
                f"{instrument_id}: the world declares no daily bar for it, so a held position has "
                "no mark to read (an undeclared instrument is not an empty one)"
            )
        day_iso = self._days.get(day)
        if day_iso is not None and day_iso[:7] in self._months_of(instrument_id):
            prior = self._newest_bar_before_day(instrument_id, day)
            if prior is None:
                raise EvaluationInputError(
                    f"{instrument_id} day {day}: a row-less day inside the archive's own coverage "
                    "with no earlier observation at all; a held position cannot be carried from "
                    "nothing"
                )
            return prior.close, f"venue_no_trade_day(prior_mark={prior.date_iso})"
        first = min(self._days) if self._days else None
        if day_iso is None and first is not None and day < first:
            return Missing(MissingReason.PRE_LISTING)
        return Missing(MissingReason.OUTAGE)

    def _months_of(self, instrument_id: str) -> frozenset[str]:
        """The ``YYYY-MM`` keys the instrument's own daily rows cover (its archive's coverage)."""
        return self._months.get(instrument_id, frozenset())

    def _newest_bar_before_day(self, instrument_id: str, day: int) -> DailyBar | None:
        """The instrument's newest bar strictly before one day index (its last observation)."""
        days = self._bar_days[instrument_id]
        position = bisect.bisect_left(days, day) - 1
        if position < 0:
            return None
        return self._daily_index[(instrument_id, days[position])]

    def last_observation(self, instrument_id: str) -> tuple[Fraction, str] | Missing:
        """The instrument's last observed close, for the class-10 terminal closure.

        The PB5 books' own reader (``crypto/baselines/trend.py::_prior_mark``, which both the
        class-9 prior mark and the class-10 close go through) counts an observation as any row whose
        published close is **real**: a usable bar, or an **incomplete day that traded at least one
        hour** — class 8's fresh, real observation, since PD23's complete-day rule governs signals,
        fills and eligibility, never the close a position is realized at. A row with no traded close
        at all (a non-positive close, the contract's ``schema_error`` cell) is nothing to close at,
        so the :class:`Missing` carries that row's own reason ([G p.7]: never an invented price).

        Returns:
            ``(close, day_iso)`` of the tape's last observation, or a :class:`Missing`.

        Raises:
            EvaluationInputError: the world declares no daily bar for the instrument at all.
        """
        days = self._bar_days.get(instrument_id)
        if not days:
            raise EvaluationInputError(
                f"{instrument_id}: the world declares no daily bar for it, so its tape has no last "
                "observation to read (an undeclared instrument is not a terminated one)"
            )
        bar = self._daily_index[(instrument_id, days[-1])]
        if bar.usable or (bar.close > 0 and bar.hours >= 1):
            return bar.close, bar.date_iso
        return Missing(_missing_reason(bar))

    def close_at_day(self, instrument_id: str, day: int) -> Fraction | Missing:
        """The close of one day index, or a ``Missing`` carrying the bar's reason.

        Raises:
            EvaluationInputError: the day index does not exist for the instrument at all (a gap
                inside the panel: ``outage`` is returned instead, never a zero).
        """
        bar = self._daily_index.get((instrument_id, day))
        if bar is None:
            first = min(self._days) if self._days else None
            if first is not None and day < first:
                return Missing(MissingReason.PRE_LISTING)
            return Missing(MissingReason.OUTAGE)
        if not bar.usable:
            return Missing(_missing_reason(bar))
        return bar.close

    def close_day_value(self, instrument_id: str, day: int) -> Fraction:
        """The close of one day index as a value.

        Raises:
            MissingObservationError: the close is absent or unusable (never valued at zero).
        """
        value = self.close_at_day(instrument_id, day)
        if isinstance(value, Missing):
            raise MissingObservationError(
                f"{instrument_id} day {day}: no usable close (reason {value.reason.value})",
                reason=MissingReason(value.reason.value),
            )
        return value

    def funding_row(self, instrument_id: str, calc_time_iso: str) -> FundingRow:
        """The realized settlement of one instrument at one instant.

        Raises:
            MissingObservationError: no row exists (``late_publication``: a declared settlement
                that is not in the realized stream is a data gap, never a zero rate).
        """
        row = self._funding_index.get((instrument_id, calc_time_iso))
        if row is None:
            raise MissingObservationError(
                f"{instrument_id}: no realized funding settlement at {calc_time_iso}",
                reason=MissingReason.LATE_PUBLICATION,
            )
        return row

    def mark_bar(self, instrument_id: str, open_time_iso: str) -> MarkBar | None:
        """The mark bar opening at one instant, or ``None`` (used for the D98 cross-check)."""
        return self._mark_index.get((instrument_id, open_time_iso))

    def member(self, instrument_id: str, decision_iso: str) -> MemberRow | None:
        """The PB2 membership row for an instrument at a decision instant, or ``None``."""
        return self._membership_index.get((instrument_id, decision_iso))

    def assert_settlement_mark(self, row: FundingRow) -> None:
        """Cross-check the D98 mark: where a mark bar opens at the settlement instant, agree.

        The funding row's own published mark is the authority (the fixture's ``funding.csv`` carries
        it); the mark bar is the same value in the venue's mark series (D98's "open of the hourly
        mark bar at the settlement instant"). A disagreement is a ``schema_error`` refusal — never a
        silent preference for one of the two.

        Raises:
            EvaluationInputError: the two published marks disagree.
        """
        bar = self.mark_bar(row.instrument_id, row.calc_time_iso)
        if bar is None:
            return
        if bar.mark_open != row.settlement_mark:
            raise EvaluationInputError(
                f"{row.instrument_id} {row.calc_time_iso}: the funding row's D98 mark "
                f"{row.settlement_mark} disagrees with the mark bar's open {bar.mark_open} "
                "(schema_error)"
            )

    # -- the declared price rules and the extreme injection ----------------------------------
    def injected_closes(self, *, days: Iterable[int], factor: Fraction) -> WorldTables:
        """A new world whose price levels of the injected days are multiplied by ``factor``.

        The world's declared price rules (fixture ``00_inputs.yaml`` ``world``) are **validated**
        against the current rows first — the +10 bp fill rule, the signal-price bar at the day's
        close, the mark rules (00:00 at the previous close, 08:00/16:00 at the day's close, and a
        23:00 bar at the day's close plus the declared dislocation) and the funding marks' D98
        levels — then applied to the rows whose level derives from a close of an injected day. A
        row whose stored value contradicts its declared rule raises: the injection never guesses.

        Args:
            days: the day indices whose closes are multiplied (the fixture injects day 6 onward).
            factor: the multiplier (the fixture's ``2``).

        Raises:
            EvaluationInputError: a row contradicts its declared rule, or a day is unknown.
        """
        injected = set(days)
        if not injected:
            raise EvaluationInputError("an injection needs at least one day")
        unknown = sorted(day for day in injected if day not in self._days)
        if unknown:
            raise EvaluationInputError(f"injected day(s) {unknown} are not in this world")
        if factor <= 0:
            raise EvaluationInputError("an injection factor must be positive")

        def scaled(value: Fraction, day: int) -> Fraction:
            return value * factor if day in injected else value

        daily = [
            replace(bar, close=scaled(bar.close, bar.day)) if bar.usable else bar
            for bar in self.daily
        ]
        hourly: list[HourlyBar] = []
        for bar in self.hourly:
            level_day = self._hourly_level_day(bar)
            if not self._rule_holds_hourly(bar, level_day):
                raise EvaluationInputError(
                    f"{bar.instrument_id} {bar.open_time_iso}: the stored price contradicts the "
                    "declared rule for a kind='%s' bar" % bar.kind
                )
            hourly.append(
                replace(
                    bar,
                    open=scaled(bar.open, level_day),
                    high=scaled(bar.high, level_day),
                    low=scaled(bar.low, level_day),
                    close=scaled(bar.close, level_day),
                )
                if level_day in injected
                else bar
            )
        marks: list[MarkBar] = []
        for mark in self.marks:
            level_day, dislocation = self._mark_level(mark)
            if level_day in injected:
                injected_level = (
                    self.close_day_value(mark.instrument_id, level_day) * factor + dislocation
                )
                marks.append(replace(mark, mark_open=injected_level, mark_close=injected_level))
            else:
                marks.append(mark)
        funding: list[FundingRow] = []
        for row in self.funding:
            level_day = self._funding_level_day(row)
            if not self._rule_holds_funding(row, level_day):
                raise EvaluationInputError(
                    f"{row.instrument_id} {row.calc_time_iso}: the stored settlement mark "
                    "contradicts the declared D98 rule"
                )
            if level_day in injected:
                funding.append(
                    replace(
                        row,
                        settlement_mark=row.settlement_mark * factor,
                        d86_alternative=row.settlement_mark * factor + MARK_DISLOCATION,
                    )
                )
            else:
                funding.append(row)
        return WorldTables(
            context=self.context,
            data_version=self.data_version,
            price_variant=(
                f"injected:{','.join(str(day) for day in sorted(injected))}x{_factor_label(factor)}"
            ),
            release_tables=self.release_tables,
            membership_bytes=self.membership_bytes,
            instruments=self.instruments,
            daily=daily,
            hourly=hourly,
            funding=funding,
            marks=marks,
            membership=self.membership,
        )

    def _day_of_instant(self, instant_iso: str) -> int:
        """The day index of an instant (its own date's index)."""
        day_iso = instant_iso[:10]
        for index, date_iso in self._days.items():
            if date_iso == day_iso:
                return index
        raise EvaluationInputError(f"{instant_iso}: the instant's date is not in this world")

    def _hourly_level_day(self, bar: HourlyBar) -> int:
        """The day whose close the bar's price level derives from (the declared rule)."""
        day = self._day_of_instant(bar.open_time_iso)
        hour = int(bar.open_time_iso[11:13])
        if bar.kind == "fill_bar" and hour == 1:
            return day - 1 if day > 0 else day
        return day

    def _rule_holds_hourly(self, bar: HourlyBar, level_day: int) -> bool:
        """Validate the declared price rules for one hourly bar (fixture ``world.price_rule``)."""
        if bar.kind == "derivation_day":
            return True
        if bar.kind == "fill_bar":
            expected = self.close_day_value(bar.instrument_id, level_day) * TAPE_GAP
            return bar.open == expected
        if bar.kind == "signal_price_bar":
            return bar.close == self.close_day_value(bar.instrument_id, level_day)
        return False

    def _mark_level(self, bar: MarkBar) -> tuple[int, Fraction]:
        """The mark bar's declared level: the day whose close it derives from, and its dislocation.

        The declared mark rule (fixture ``00_inputs.yaml`` ``world``): a 00:00 bar carries the
        previous day's close; an 08:00/16:00 bar carries its own day's close; a 23:00 bar carries
        its own day's close **plus** the declared mark/trade dislocation (the labelled D86
        alternative), and a 23:00 bar without the dislocation is the same day's level.

        Raises:
            EvaluationInputError: the bar matches neither form (the mark series is checked, never
                assumed).
        """
        day = self._day_of_instant(bar.open_time_iso)
        hour = int(bar.open_time_iso[11:13])
        if hour == 0:
            return (day - 1 if day > 0 else day), Fraction(0)
        close = self.close_day_value(bar.instrument_id, day)
        if bar.mark_close != bar.mark_open:
            raise EvaluationInputError(
                f"{bar.instrument_id} {bar.open_time_iso}: a mark bar's close differs from its open"
            )
        if bar.mark_open == close + MARK_DISLOCATION:
            return day, MARK_DISLOCATION
        if bar.mark_open == close:
            return day, Fraction(0)
        raise EvaluationInputError(
            f"{bar.instrument_id} {bar.open_time_iso}: the stored mark {bar.mark_open} is neither "
            f"the declared close level {close} nor that level plus the declared dislocation "
            f"{MARK_DISLOCATION}"
        )

    def _funding_level_day(self, row: FundingRow) -> int:
        """The day whose close the settlement mark derives from (the D98 rule's level)."""
        day = self._day_of_instant(row.calc_time_iso)
        hour = int(row.calc_time_iso[11:13])
        if hour == 0:
            return day - 1 if day > 0 else day
        return day

    def _rule_holds_funding(self, row: FundingRow, level_day: int) -> bool:
        """Validate the funding row's D98 mark against the declared level rule."""
        return row.settlement_mark == self.close_day_value(row.instrument_id, level_day)

    def injected_closes_unchecked(self, *, days: Iterable[int], factor: Fraction) -> WorldTables:
        """The injection without the rule validation (used only to prove the validation fires)."""
        injected = set(days)
        daily = [
            replace(bar, close=bar.close * factor) if bar.day in injected else bar
            for bar in self.daily
        ]
        return WorldTables(
            context=self.context,
            data_version=self.data_version,
            release_tables=self.release_tables,
            membership_bytes=self.membership_bytes,
            instruments=self.instruments,
            daily=daily,
            hourly=self.hourly,
            funding=self.funding,
            marks=self.marks,
            membership=self.membership,
        )


def _factor_label(factor: Fraction) -> str:
    """One injection factor as text: the exact value, or its declared digest when unprintable.

    The label is a cache-key component (``cache_data_version``), so it must be stable and always
    producible: a factor whose exact text exceeds CPython's int-to-str guard (D136's class-7 case;
    §13.17) is named by ``runs.numbers.fraction_sha256`` — the text digest while the text exists,
    else the documented byte digest. Every factor the fixtures inject renders exactly as before.
    """
    from aiquant.runs.numbers import exact_fraction_chars, fraction_sha256

    if exact_fraction_chars(factor) <= 4300:  # the guard's own limit: the text is producible
        return str(factor)
    return "sha256:" + fraction_sha256(factor)


def _missing_reason(bar: DailyBar) -> MissingReason:
    """The `[G p.7]` reason of an unusable bar (its own code, never ``unknown`` by default)."""
    assert bar.reason is not None  # noqa: S101 - the loader guarantees the pairing
    return MissingReason(bar.reason.value)


def _refusal_text(refusal: Refusal) -> str:
    """One line for a C2 availability refusal, so the caller sees the code and the reason."""
    return f"{refusal.code.value}: {refusal.detail}"


# ------------------------------------------------------------------------------------------ loader
def _read_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Read one LF CSV table; the header and the rows, byte-exact (UTF-8, no dialect guessing)."""
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise EvaluationInputError(f"{path.name}: no header row")
        return list(reader.fieldnames), [dict(row) for row in reader]


def load_world_tables(directory: Path | str, *, context: AccessContext) -> WorldTables:
    """Load the world tables from a fixture directory, gating every row's region before use.

    Args:
        directory: the directory holding the six declared tables (and, optionally, the fixture's
            ``00_inputs.yaml`` instrument metadata).
        context: the evaluator's access context; every row's day must lie in its declared region.

    Raises:
        EvaluationInputError: a table is missing or malformed.
        SealedAccessError: a row lies outside the declared region (``REGION_OUT_OF_SCOPE``).
    """
    root = Path(directory)
    payloads: dict[str, bytes] = {}
    for name in RELEASE_FILES:
        path = root / name
        if not path.is_file():
            raise EvaluationInputError(f"{root}: the release table {name} is missing")
        payloads[name] = path.read_bytes()

    _, daily_rows = _read_rows(root / DAILY_FILE)
    _, hourly_rows = _read_rows(root / HOURLY_FILE)
    _, funding_rows = _read_rows(root / FUNDING_FILE)
    _, mark_rows = _read_rows(root / MARK_FILE)
    _, member_rows = _read_rows(root / MEMBERSHIP_FILE)

    daily: list[DailyBar] = []
    for row in daily_rows:
        day = _int(row["day"], what=f"{DAILY_FILE} day")
        date_iso = row["date"]
        require_in_region(context, store=Store.DERIVED_DAILY_BARS, day_iso=date_iso)
        usable = _bool(row["usable"], what=f"{DAILY_FILE} usable")
        reason = (
            _terminal_reason(row["reason"], what=f"{DAILY_FILE} reason") if row["reason"] else None
        )
        if not usable and reason is None:
            raise EvaluationInputError(
                f"{DAILY_FILE} {row['instrument_id']} day {day}: unusable without a reason"
            )
        daily.append(
            DailyBar(
                instrument_id=row["instrument_id"],
                symbol=row["symbol"],
                day=day,
                date_iso=date_iso,
                close=_fraction(row["close"], what=f"{DAILY_FILE} close"),
                quote_volume=_fraction(row["quote_volume"], what=f"{DAILY_FILE} quote_volume"),
                hours=_int(row["hours"], what=f"{DAILY_FILE} hours"),
                close_time_iso=row["close_time"],
                usable=usable,
                reason=reason,
            )
        )
    hourly: list[HourlyBar] = []
    for row in hourly_rows:
        require_in_region(context, store=Store.NORMALIZED_BARS, day_iso=row["open_time"][:10])
        hourly.append(
            HourlyBar(
                instrument_id=row["instrument_id"],
                symbol=row["symbol"],
                open_time_iso=row["open_time"],
                close_time_iso=row["close_time"],
                open=_fraction(row["open"], what=f"{HOURLY_FILE} open"),
                high=_fraction(row["high"], what=f"{HOURLY_FILE} high"),
                low=_fraction(row["low"], what=f"{HOURLY_FILE} low"),
                close=_fraction(row["close"], what=f"{HOURLY_FILE} close"),
                volume=_fraction(row["volume"], what=f"{HOURLY_FILE} volume"),
                quote_volume=_fraction(row["quote_volume"], what=f"{HOURLY_FILE} quote_volume"),
                kind=row["kind"],
            )
        )
    funding: list[FundingRow] = []
    for row in funding_rows:
        require_in_region(context, store=Store.NORMALIZED_BARS, day_iso=row["calc_time"][:10])
        funding.append(
            FundingRow(
                instrument_id=row["instrument_id"],
                calc_time_iso=row["calc_time"],
                interval_hours=_int(row["funding_interval_hours"], what=f"{FUNDING_FILE} interval"),
                rate=_fraction(row["rate"], what=f"{FUNDING_FILE} rate"),
                settlement_mark=_fraction(row["settlement_mark"], what=f"{FUNDING_FILE} mark"),
                d86_alternative=_fraction(
                    row["settlement_mark_alternative_d86"], what=f"{FUNDING_FILE} D86 mark"
                ),
            )
        )
    marks: list[MarkBar] = []
    for row in mark_rows:
        require_in_region(context, store=Store.NORMALIZED_BARS, day_iso=row["open_time"][:10])
        marks.append(
            MarkBar(
                instrument_id=row["instrument_id"],
                open_time_iso=row["open_time"],
                close_time_iso=row["close_time"],
                mark_open=_fraction(row["mark_open"], what=f"{MARK_FILE} mark_open"),
                mark_close=_fraction(row["mark_close"], what=f"{MARK_FILE} mark_close"),
            )
        )
    membership: list[MemberRow] = []
    for row in member_rows:
        require_in_region(context, store=Store.NORMALIZED_BARS, day_iso=row["decision_time"][:10])
        membership.append(
            MemberRow(
                universe_id=row["universe_id"],
                decision_time_iso=row["decision_time"],
                instrument_id=row["instrument_id"],
                eligible=_bool(row["eligible"], what=f"{MEMBERSHIP_FILE} eligible"),
                lagged_rank=_int(row["lagged_rank"], what=f"{MEMBERSHIP_FILE} lagged_rank"),
                lagged_median_daily_quote_volume=_fraction(
                    row["lagged_median_daily_quote_volume"], what=f"{MEMBERSHIP_FILE} median"
                ),
                exclusion_reasons=row["exclusion_reasons"],
                supporting_information_cutoff_iso=row["supporting_information_cutoff"],
            )
        )

    instruments = _instruments(daily, funding, membership)
    release_tables = tuple((name, payloads[name]) for name in RELEASE_FILES)
    return WorldTables(
        context=context,
        data_version=data_version_of(release_tables),
        release_tables=release_tables,
        membership_bytes=payloads[MEMBERSHIP_FILE],
        instruments=instruments,
        daily=daily,
        hourly=hourly,
        funding=funding,
        marks=marks,
        membership=membership,
    )


def _instruments(
    daily: Sequence[DailyBar],
    funding: Sequence[FundingRow],
    membership: Sequence[MemberRow],
) -> dict[str, InstrumentTerms]:
    """The declared contract metadata (the fixture's own declared values, never venue defaults).

    The fixture declares lot step 1/1000, tick 1/100, minimum notional 10 and an 8-hour funding
    interval for every instrument, including the gate-only one (``00_inputs.yaml`` ``instruments``);
    the shape is kept here and the values come from that declaration. An instrument the world never
    names gets no terms at all, so an order for it refuses.
    """
    names = {bar.instrument_id for bar in daily}
    names.update(row.instrument_id for row in funding)
    names.update(row.instrument_id for row in membership)
    symbols = {bar.instrument_id: bar.symbol for bar in daily}
    return {
        name: InstrumentTerms(
            instrument_id=name,
            symbol=symbols.get(name, name.split(":")[-1]),
            lot_step=Fraction(1, 1000),
            tick_size=Fraction(1, 100),
            min_notional=Fraction(10),
            funding_interval_hours=8,
        )
        for name in sorted(names)
    }


def _int(text: str, *, what: str) -> int:
    try:
        return int(text)
    except ValueError as exc:
        raise EvaluationInputError(f"{what}: not an integer: {text!r}") from exc
