"""D79 price discontinuities: the exact pair test, the windows and the split explanation.

D79 (a) (``docs/decision_log.md``, approved readings D81 in ``specs/d79_conventions.md``): "a
security whose signal window (momentum month-end window; low-vol 253-close window) contains a
single-session split-adjusted close ratio >= 10 or <= 1/10 not explained by an accepted split is
EXCLUDED with code ``price_discontinuity_unverified`` (only data up to the decision session are
read: no look-ahead)". D79 (b): "if such a move falls in a leg name's holding month, the computed
return is kept and the month is FLAGGED ``price_discontinuity_in_holding``"; D79 (c): "every flagged
case is listed in the run report".

This module is the pure rule; it decides nothing by itself and holds no state:

* a **usable close** is a bar row with ``Close > 0`` (a zero-OHLC row is a missing quote, never a
  price, ``specs/wp4_design.md`` 3.3; a usable bar with Volume 0 is a usable close, D64);
* a **pair** is two consecutive usable closes; its ratio is exact (``Fraction``, D53: vendor floats
  are converted with ``Fraction(Decimal(repr(x)))`` before any arithmetic - a float64 quotient is
  not safe: ``200.10/20.01`` is exactly 10 but ``9.999999999999998`` in float64);
* a pair is **flagged raw** iff ``c >= 10 c_prev`` or ``10 c <= c_prev`` (equality counts on both
  bounds, D79/R1);
* a pair is **inside** a window iff both of its closes are inside (D81; EDGE=later is the probe
  reading of U-D79-3);
* **pairs** are consecutive usable closes (D81, GP=U; GP=Ad counts adjacent sessions only, the
  U-D79-2 probe reading);
* a flagged pair is **explained** by an accepted FORWARD split when the step lies inside the split's
  D42 date-uncertainty window and ``|c F - c_prev|`` is within the D45 cent band
  ``0.005 x F`` dollars (equality allowed, band d1; D81). The accepted split table never transforms
  the closes (D45); D42 rejects a split whose window shows an N-fold step, so this branch is rarely
  reachable on real data (R6f).

Only sessions up to and including the decision session are ever read: every lookup is a slice of the
close series ending at the window end, and the split events used are those dated on or before the
decision session (R-D79-1, ``specs/d79_design.md`` section 8).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from fractions import Fraction
from itertools import pairwise
from typing import Final, cast

from aiquant.calendar.nyse import CalendarBoundsError, is_session, next_session, previous_session
from aiquant.factors._numeric import require_exact
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.months import month_end_session
from aiquant.storage.reasons import MissingReason

__all__ = [
    "EXCLUSION_CODE",
    "EXCLUSION_DETAIL",
    "EXCLUSION_REASON_CODE",
    "HOLDING_FLAG_CODE",
    "HOLDING_WINDOW_SPEC",
    "LOWVOL_WINDOW_CLOSES",
    "MOMENTUM_WINDOW_SPEC",
    "PAIRS_SPEC",
    "PAIR_MEMBERSHIP_SPEC",
    "RATIO_FACTOR",
    "REPORT_LISTS_FLAGGED_CASES",
    "SPLIT_EXPLANATION_SPEC",
    "STAGE_SPEC",
    "AcceptedSplit",
    "DiscontinuityOutcome",
    "DiscontinuityReadings",
    "MomentumWindow",
    "PairConvention",
    "PairEvaluation",
    "PairRecord",
    "SplitBand",
    "SplitDateRule",
    "SplitExplanationRecord",
    "UsableClose",
    "WindowEdge",
    "evaluate_window",
    "flagged_series",
    "flagged_series_pairs",
    "is_flagged_pair",
    "lowvol_window_sessions",
    "momentum_window",
    "pair_record",
    "split_explanations",
    "validated_exclusions",
]

#: D79 (frozen in calibration spec v2, D81): a pair is flagged iff ``c >= ratio c_prev`` or
#: ``ratio c <= c_prev``; the lower bound 1/ratio is the reciprocal, not a second number.
RATIO_FACTOR: Final = Fraction(10)
_RATIO: Final = RATIO_FACTOR  # a local binding for the hot pair loop of ``flagged_series``
#: The low-volatility window closes (D79 "the 253-close window", D38; cross-checked against
#: ``factors.lowvol.REQUIRED_CLOSES`` by the runner).
LOWVOL_WINDOW_CLOSES: Final = 253
#: The lowercase test code listed among the failed tests of a name (not a [G p.7] reason code).
EXCLUSION_CODE: Final = "price_discontinuity_unverified"
#: The [G p.7] reason code carried by a D79 (a) exclusion (the code itself is the detail).
EXCLUSION_REASON_CODE: Final = MissingReason.UNKNOWN.value
#: The detail code of the signal-stage exclusion (the P6 / P-L7 pattern), D81.
EXCLUSION_DETAIL: Final = "PRICE_DISCONTINUITY_UNVERIFIED"
#: The holding-month flag code, D79 (b) / D81.
HOLDING_FLAG_CODE: Final = "price_discontinuity_in_holding"
#: The D45 half-cent-per-unit-factor band: ``band_usd = band_per_unit_factor x F`` dollars.
BAND_PER_UNIT_FACTOR: Final = Fraction(5, 1000)

_FORWARD_SPLIT_KIND: Final = "forward_split"


class MomentumWindow(StrEnum):
    """The momentum signal window (U-D79-1; D81 approves B)."""

    #: The sessions that feed the twelve month-end levels: ``M(t-13)..M(t-2)``.
    MONTH_END_T_MINUS_13_TO_T_MINUS_2 = "A"
    #: ``M(t-13)`` through the formation close ``d = M(t-1)`` (the skipped month included).
    MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE = "B"


class PairConvention(StrEnum):
    """Which pairs count (U-D79-2; D81 approves U)."""

    #: Consecutive usable closes; a pair may span a missing quote or an absent session.
    CONSECUTIVE_USABLE_CLOSES = "U"
    #: Only closes on adjacent NYSE sessions (the probe reading of ``GAP_J``).
    ADJACENT_SESSIONS_ONLY = "Ad"


class WindowEdge(StrEnum):
    """Window membership of a pair (U-D79-3; D81 approves both)."""

    #: Both closes of the pair are inside the window.
    BOTH_CLOSES = "both"
    #: Only the later close is inside (probes only).
    LATER_CLOSE = "later"


class SplitDateRule(StrEnum):
    """The date test of an explaining split (U-D79-4; D81 approves W)."""

    #: The step session equals the effective date of the accepted split (probe ``PRB_SPL_E1``).
    EFFECTIVE_DATE = "X"
    #: ``uncertain_from_date <= step session <= effective_date`` (D42; the approved reading).
    UNCERTAINTY_WINDOW = "W"


class SplitBand(StrEnum):
    """The amount test of an explaining split (U-D79-4; D81 approves the D45 band d1)."""

    #: ``|c F - c_prev| <= 0.005 x F`` dollars, equality allowed (the D45 cent band).
    HALF_WIDTH_F = "d1"
    #: Strictly less than the band (probe).
    STRICTLY_LESS_F = "d1s"
    #: ``|c F - c_prev| <= 0.005 x (F + 1)`` dollars (probe).
    HALF_WIDTH_F_PLUS_1 = "d2"


#: The frozen spec values of the readings (cross-checked by ``Phase1Parameters.from_spec``).
MOMENTUM_WINDOW_SPEC: Final = MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE.value
PAIRS_SPEC: Final = PairConvention.CONSECUTIVE_USABLE_CLOSES.value
PAIR_MEMBERSHIP_SPEC: Final = WindowEdge.BOTH_CLOSES.value
SPLIT_EXPLANATION_SPEC: Final = "step_in_d42_uncertainty_window_within_d45_cent_band"
STAGE_SPEC: Final = "per_factor_signal_stage_before_history_tests"
HOLDING_WINDOW_SPEC: Final = "later_session_after_d_both_closes_inside_holding_month"
REPORT_LISTS_FLAGGED_CASES: Final = True


@dataclass(frozen=True)
class DiscontinuityReadings:
    """The readings of the rule. The default is the FROZEN set approved by D81."""

    momentum_window: MomentumWindow = MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE
    pairs: PairConvention = PairConvention.CONSECUTIVE_USABLE_CLOSES
    edge: WindowEdge = WindowEdge.BOTH_CLOSES
    split_date: SplitDateRule = SplitDateRule.UNCERTAINTY_WINDOW
    split_band: SplitBand = SplitBand.HALF_WIDTH_F

    def __post_init__(self) -> None:
        for name in ("momentum_window", "pairs", "edge", "split_date", "split_band"):
            value = getattr(self, name)
            if not isinstance(value, StrEnum):
                raise _schema_error(f"readings.{name} must be a reading member, got {value!r}")


def _schema_error(message: str) -> FactorError:
    return FactorError(FactorErrorCode.SCHEMA_ERROR, message)


def _require_plain_date(value: object, name: str) -> None:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise _schema_error(f"{name} must be a datetime.date, got {value!r}")


def _require_readings(readings: object) -> DiscontinuityReadings:
    if not isinstance(readings, DiscontinuityReadings):
        raise _schema_error(f"readings must be a DiscontinuityReadings, got {readings!r}")
    return readings


def _require_exact_usd(value: object, name: str) -> Fraction:
    require_exact([value], name)
    return cast(Fraction, value)


# ---------------------------------------------------------------------------------------------
# Inputs of the rule
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class UsableClose:
    """One usable close (R3a): a session and its exact split-adjusted close in dollars (> 0)."""

    session: date
    close_usd: Fraction

    def __post_init__(self) -> None:
        _require_plain_date(self.session, "close session")
        value = _require_exact_usd(self.close_usd, f"close of {self.session.isoformat()}")
        if value <= 0:
            raise _schema_error(
                f"close of {self.session.isoformat()} is {value!r}: a usable close is positive "
                "(a zero-OHLC row is a missing quote, missing is never zero, [G p.7])"
            )


@dataclass(frozen=True)
class AcceptedSplit:
    """An accepted split event used to EXPLAIN a flagged pair (D42/D45); it never transforms data.

    ``uncertain_from_date`` is the start of the D42 date-uncertainty window (the effective date is
    an upper bound of the true date); ``None`` means no window and no explanation. Only
    ``kind == "forward_split"`` events explain (D45(b): reverse splits are never recoverable).
    """

    effective_date: date
    factor: int
    uncertain_from_date: date | None = None
    kind: str = _FORWARD_SPLIT_KIND

    def __post_init__(self) -> None:
        _require_plain_date(self.effective_date, "split effective_date")
        if isinstance(self.factor, bool) or not isinstance(self.factor, int) or self.factor < 2:
            raise _schema_error(
                f"an accepted split factor must be an int >= 2, got {self.factor!r}"
            )
        if self.uncertain_from_date is not None:
            _require_plain_date(self.uncertain_from_date, "split uncertain_from_date")
            if self.uncertain_from_date > self.effective_date:
                raise _schema_error(
                    f"the uncertainty window of an accepted split cannot start after its "
                    f"effective date ({self.uncertain_from_date} > {self.effective_date})"
                )
        if not isinstance(self.kind, str) or not self.kind:
            raise _schema_error(f"split kind must be a non-empty string, got {self.kind!r}")

    @property
    def forward(self) -> bool:
        """True for a forward split (the only kind that explains a step, R6c/D45(b))."""
        return self.kind == _FORWARD_SPLIT_KIND


# ---------------------------------------------------------------------------------------------
# The pair test (R1)
# ---------------------------------------------------------------------------------------------
def is_flagged_pair(
    close_usd: Fraction, prev_close_usd: Fraction, *, ratio: Fraction = RATIO_FACTOR
) -> bool:
    """True iff ``close >= ratio x prev`` or ``ratio x close <= prev`` (equality counts, D79).

    Exact: both closes are ``Fraction`` dollars (cents-exact vendor decimals are integers of
    cents), the test is two exact comparisons, never a float quotient (D53; the float64 ratio of
    ``200.10/20.01`` is 9.999999999999998 and would miss an exact 10).

    Raises:
        FactorError: ``SCHEMA_ERROR`` for a non-positive close or a bad ratio;
            ``EXACT_PATH_REQUIRED`` for float64 (D53); ``MIXED_NUMBER_TYPES`` for a mix of
            ``Fraction`` and ``float``.
        TypeError: for a value that is neither ``Fraction`` nor ``float``.
    """
    require_exact([close_usd, prev_close_usd, ratio], "a price-discontinuity pair")
    if close_usd <= 0 or prev_close_usd <= 0:
        raise _schema_error("a pair needs two positive usable closes")
    if ratio <= 1:
        raise _schema_error(f"the ratio threshold must be > 1, got {ratio!r}")
    return close_usd >= ratio * prev_close_usd or ratio * close_usd <= prev_close_usd


@dataclass(frozen=True)
class SplitExplanationRecord:
    """The explanation of one flagged pair by ONE accepted split event under one reading."""

    effective_date: date
    factor: int
    uncertainty_window_start: date | None
    #: ``step session == effective date`` (the X date test of U-D79-4).
    step_session_equals_effective_date: bool
    #: ``uncertain_from_date <= step session <= effective_date`` (the W date test of U-D79-4).
    in_uncertainty_window: bool
    #: ``|c x F - c_prev|`` in dollars (the fixture's deviation, exact).
    deviation_usd: Fraction
    #: ``0.005 x F`` (d1), ``0.005 x (F + 1)`` (d2) dollars; the strictness is in ``explained``.
    band_usd: Fraction
    date_test_passes: bool
    amount_test_passes: bool
    explained: bool


def split_explanations(
    prev_close_usd: Fraction,
    close_usd: Fraction,
    *,
    step_session: date,
    splits: Iterable[AcceptedSplit],
    readings: DiscontinuityReadings,
) -> tuple[SplitExplanationRecord, ...]:
    """One record per accepted forward split of the security (empty for a security without one).

    An explanation needs the date test (W: the step session lies in the D42 uncertainty window; X:
    it equals the effective date) and the amount test ``|c F - c_prev|`` within the D45 band
    (``0.005 x F`` dollars, equality allowed for d1; d1s strict; d2 ``0.005 x (F + 1)``). The
    amount test is one-sided, which is the direction rule R6c: a forward split never explains a
    RISE. An event without a date-uncertainty window explains nothing.
    """
    chosen = _require_readings(readings)
    prev = _require_exact_usd(prev_close_usd, "previous close")
    close = _require_exact_usd(close_usd, "close")
    _require_plain_date(step_session, "step session")
    validated: list[AcceptedSplit] = []
    for split in splits:
        if not isinstance(split, AcceptedSplit):
            raise _schema_error(f"an accepted split must be an AcceptedSplit, got {split!r}")
        validated.append(split)
    records: list[SplitExplanationRecord] = []
    for split in sorted(validated, key=lambda s: (s.effective_date, s.factor)):
        if not split.forward:
            continue
        deviation = abs(close * split.factor - prev)
        if chosen.split_band is SplitBand.HALF_WIDTH_F_PLUS_1:
            band = BAND_PER_UNIT_FACTOR * (split.factor + 1)
        else:
            band = BAND_PER_UNIT_FACTOR * split.factor
        if chosen.split_band is SplitBand.STRICTLY_LESS_F:
            amount = deviation < band
        else:
            amount = deviation <= band
        equal_dates = step_session == split.effective_date
        in_window = (
            split.uncertain_from_date is not None
            and split.uncertain_from_date <= step_session <= split.effective_date
        )
        date_ok = equal_dates if chosen.split_date is SplitDateRule.EFFECTIVE_DATE else in_window
        records.append(
            SplitExplanationRecord(
                effective_date=split.effective_date,
                factor=split.factor,
                uncertainty_window_start=split.uncertain_from_date,
                step_session_equals_effective_date=equal_dates,
                in_uncertainty_window=in_window,
                deviation_usd=deviation,
                band_usd=band,
                date_test_passes=date_ok,
                amount_test_passes=amount,
                explained=date_ok and amount,
            )
        )
    return tuple(records)


@dataclass(frozen=True)
class FlaggedPair:
    """One flagged pair of a series: geometry, the exact ratio and adjacency (no reading yet)."""

    prev_close: UsableClose
    close: UsableClose
    ratio: Fraction
    adjacent_sessions: bool

    @property
    def prev_session(self) -> date:
        """The session of the earlier close."""
        return self.prev_close.session

    @property
    def session(self) -> date:
        """The session of the later close."""
        return self.close.session


@dataclass(frozen=True)
class PairRecord:
    """One flagged pair with its readings' flags at one decision (or over a whole series).

    ``counted`` is the pairs reading (GP): under U every pair counts, under Ad only adjacent
    sessions. ``explanations`` holds one record per accepted forward split (empty means no
    accepted forward split explains the step; D81). A pair outside a window is never evaluated as
    a record, so ``explained`` is only meaningful for a pair the rule considered.
    """

    prev_close: UsableClose
    close: UsableClose
    ratio: Fraction
    adjacent_sessions: bool
    counted: bool
    explanations: tuple[SplitExplanationRecord, ...] = ()

    @property
    def prev_session(self) -> date:
        """The session of the earlier close."""
        return self.prev_close.session

    @property
    def session(self) -> date:
        """The session of the later close."""
        return self.close.session

    @property
    def explained(self) -> bool:
        """True iff an accepted forward split explains the step (D81)."""
        return any(record.explained for record in self.explanations)


def _adjacent(prev_session: date, session: date) -> bool:
    """True iff the two sessions are consecutive NYSE sessions (GP=Ad)."""
    try:
        return next_session(prev_session) == session
    except CalendarBoundsError:
        return False


def pair_record(
    prev_close: UsableClose,
    close: UsableClose,
    *,
    readings: DiscontinuityReadings,
    splits: Iterable[AcceptedSplit] = (),
    as_of: date | None = None,
) -> PairRecord:
    """One flagged pair under the readings: the pairs (GP) flag and the split explanation.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for bad readings, closes or split events.
    """
    chosen = _require_readings(readings)
    if not isinstance(prev_close, UsableClose) or not isinstance(close, UsableClose):
        raise _schema_error("a pair holds two UsableClose values")
    if close.session <= prev_close.session:
        raise _schema_error("a pair's later close must be on a later session")
    if not is_flagged_pair(close.close_usd, prev_close.close_usd):
        raise _schema_error(
            f"the pair {prev_close.session} -> {close.session} is not flagged: "
            "an unflagged pair has no reading verdict (unflagged names are never excluded)"
        )
    events = _visible_splits(splits, as_of)
    adjacent = _adjacent(prev_close.session, close.session)
    counted = True if chosen.pairs is PairConvention.CONSECUTIVE_USABLE_CLOSES else adjacent
    return PairRecord(
        prev_close=prev_close,
        close=close,
        ratio=close.close_usd / prev_close.close_usd,
        adjacent_sessions=adjacent,
        counted=counted,
        explanations=split_explanations(
            prev_close.close_usd,
            close.close_usd,
            step_session=close.session,
            splits=events,
            readings=chosen,
        ),
    )


@dataclass(frozen=True)
class FlaggedSeries:
    """Every flagged pair of one whole usable-close series (geometry only, ascending).

    Built once per security (:func:`flagged_series`); the read rule of one decision looks up only
    the pairs of its own window (:meth:`within`), so the series may carry later pairs without any
    look-ahead (the evaluation never reads them).
    """

    pairs: tuple[FlaggedPair, ...]

    def within(
        self, window_first_session: date, window_last_session: date
    ) -> tuple[FlaggedPair, ...]:
        """The flagged pairs whose later session lies in ``[window_first, window_last]``."""
        return tuple(
            pair
            for pair in self.pairs
            if window_first_session <= pair.close.session <= window_last_session
        )


def flagged_series(closes: Sequence[UsableClose]) -> FlaggedSeries:
    """Every flagged pair of one security's whole series, ascending (the runner's cache).

    ``closes`` must be ascending by session with unique sessions. Only the exact ratio test is
    applied here (D79/R1); the readings' flags and the split explanation are decided per decision
    session by :func:`pair_record` / :func:`evaluate_window`.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for an unsorted or duplicated series.
    """
    ordered = _validated_closes(closes)
    pairs: list[FlaggedPair] = []
    for previous, current in pairwise(ordered):
        # the closes are validated ``UsableClose`` values: the exact test inline, without the
        # per-pair argument validation of the public :func:`is_flagged_pair` (the series of a real
        # run holds millions of pairs)
        close_usd = current.close_usd
        prev_usd = previous.close_usd
        if close_usd >= _RATIO * prev_usd or _RATIO * close_usd <= prev_usd:
            pairs.append(
                FlaggedPair(
                    prev_close=previous,
                    close=current,
                    ratio=close_usd / prev_usd,
                    adjacent_sessions=_adjacent(previous.session, current.session),
                )
            )
    return FlaggedSeries(pairs=tuple(pairs))


def flagged_series_pairs(
    closes: Sequence[UsableClose],
    *,
    readings: DiscontinuityReadings,
    splits: Iterable[AcceptedSplit] = (),
    as_of: date | None = None,
) -> tuple[PairRecord, ...]:
    """Every FLAGGED pair of one security's series with its readings' flags, ascending.

    The function-level form (no window, file 01 of the oracle): only pairs whose later close is on
    or before ``as_of`` are read (``None`` = no information cutoff); the accepted split events used
    are those dated on or before ``as_of`` (R-D79-1).

    Raises:
        FactorError: ``SCHEMA_ERROR`` for an unsorted or duplicated series, a non-``AcceptedSplit``
            or bad readings.
    """
    chosen = _require_readings(readings)
    events = _visible_splits(splits, as_of)
    return tuple(
        pair_record(pair.prev_close, pair.close, readings=chosen, splits=events, as_of=as_of)
        for pair in flagged_series(closes).pairs
    )


def _visible_splits(
    splits: Iterable[AcceptedSplit], as_of: date | None
) -> tuple[AcceptedSplit, ...]:
    events: list[AcceptedSplit] = []
    for split in splits:
        if not isinstance(split, AcceptedSplit):
            raise _schema_error(f"an accepted split must be an AcceptedSplit, got {split!r}")
        if as_of is None or split.effective_date <= as_of:
            events.append(split)
    return tuple(events)


def _validated_closes(closes: Sequence[UsableClose]) -> tuple[UsableClose, ...]:
    ordered = tuple(closes)
    seen: date | None = None
    for close in ordered:
        if not isinstance(close, UsableClose):
            raise _schema_error(f"a close series holds UsableClose values, got {close!r}")
        if seen is not None and close.session <= seen:
            raise _schema_error(
                f"a close series must be strictly ascending by session, got {seen} then "
                f"{close.session}"
            )
        seen = close.session
    return ordered


# ---------------------------------------------------------------------------------------------
# The windows
# ---------------------------------------------------------------------------------------------
def momentum_window(
    formation_month: int,
    window: MomentumWindow = MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE,
) -> tuple[date, date]:
    """The first and last session of the momentum window of a formation month ``f = t - 1``.

    B (D81): ``[M(t-13), M(t-1)]`` = ``[M(f-12), d]``; A: ``[M(f-12), M(f-1)]``.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for a bad month or an unknown window.
        CalendarBoundsError: a month outside the NYSE calendar bounds.
    """
    if isinstance(formation_month, bool) or not isinstance(formation_month, int):
        raise _schema_error(f"formation_month must be an int ordinal, got {formation_month!r}")
    if not isinstance(window, MomentumWindow):
        raise _schema_error(f"window must be a MomentumWindow, got {window!r}")
    first = month_end_session(formation_month - 12)
    last_month = (
        formation_month
        if window is MomentumWindow.MONTH_END_T_MINUS_13_TO_FORMATION_CLOSE
        else formation_month - 1
    )
    return first, month_end_session(last_month)


def lowvol_window_sessions(formation_session: date) -> tuple[date, date]:
    """The first and last session of the low-vol window: ``s_(d-252)`` and ``d`` (253 closes).

    Raises:
        FactorError: ``SCHEMA_ERROR`` if the formation session is not an NYSE session.
        CalendarBoundsError: the window leaves the NYSE calendar bounds.
    """
    _require_plain_date(formation_session, "formation session")
    if not is_session(formation_session):
        raise _schema_error(
            f"{formation_session.isoformat()} is not an NYSE session; the discontinuity window is "
            "read at a completed session"
        )
    first = formation_session
    for _ in range(LOWVOL_WINDOW_CLOSES - 1):
        first = previous_session(first)
    return first, formation_session


# ---------------------------------------------------------------------------------------------
# One security, one window, one decision session
# ---------------------------------------------------------------------------------------------
def validated_exclusions(
    discontinuity: Mapping[str, DiscontinuityOutcome] | None, unscreened: Iterable[str]
) -> dict[str, DiscontinuityOutcome]:
    """Validate the D79 (a) exclusions of one formation (D81, R8b: pre-excluded names never).

    A key must be an unscreened universe id, the outcome must be for that id and must be flagged
    (a name without a decisive unexplained pair is never excluded).

    Raises:
        FactorError: ``SCHEMA_ERROR`` for a key that is not an unscreened universe id, an outcome
            of another name, an unflagged outcome or a bad mapping.
    """
    if discontinuity is None:
        return {}
    if not isinstance(discontinuity, Mapping):
        raise _schema_error(
            f"discontinuity must be a mapping of unscreened ids, got {discontinuity!r}"
        )
    allowed = set(unscreened)
    chosen: dict[str, DiscontinuityOutcome] = {}
    for name in sorted(discontinuity):
        outcome = discontinuity[name]
        if not isinstance(outcome, DiscontinuityOutcome):
            raise _schema_error(
                f"{name}: a discontinuity exclusion needs a DiscontinuityOutcome, got {outcome!r}"
            )
        if outcome.security_id != name:
            raise _schema_error(
                f"the discontinuity outcome of {outcome.security_id!r} is stored under {name!r}"
            )
        if name not in allowed:
            raise _schema_error(
                f"{name} is not an unscreened member of the universe of this formation: a "
                "pre-excluded (WP8) or outside name is never evaluated by the signal stage (D81)"
            )
        if not outcome.flagged:
            raise _schema_error(
                f"{name}: a name without a decisive unexplained pair in its window is never "
                "excluded (D79 (a))"
            )
        chosen[name] = outcome
    return chosen


@dataclass(frozen=True)
class PairEvaluation:
    """A flagged pair inside the window, with the verdict of this decision (D79 (a)).

    ``decisive`` is True iff the pair is counted under the pairs reading and NOT explained; a
    decisive pair excludes the security.
    """

    pair: PairRecord
    decisive: bool


@dataclass(frozen=True)
class DiscontinuityOutcome:
    """The D79 (a) evaluation of ONE security on ONE factor's window at one decision session."""

    security_id: str
    window_first_session: date
    window_last_session: date
    #: The flagged pairs the window admits at this decision, ascending (both closes inside).
    evaluations: tuple[PairEvaluation, ...]

    @property
    def flagged(self) -> bool:
        """True iff an unexplained counted pair is inside the window (the name is excluded)."""
        return any(evaluation.decisive for evaluation in self.evaluations)

    @property
    def unexplained_pairs(self) -> tuple[PairRecord, ...]:
        """The flagged pairs that are counted and not explained, ascending."""
        return tuple(e.pair for e in self.evaluations if e.decisive)

    @property
    def first_unexplained(self) -> PairRecord | None:
        """The first unexplained pair (the earliest decisive one), or ``None``."""
        unexplained = self.unexplained_pairs
        return unexplained[0] if unexplained else None


def evaluate_window(
    security_id: str,
    series: FlaggedSeries,
    *,
    window_first_session: date,
    window_last_session: date,
    as_of: date,
    readings: DiscontinuityReadings,
    splits: Iterable[AcceptedSplit] = (),
) -> DiscontinuityOutcome:
    """Evaluate one security's window at the decision session ``as_of`` (D79 (a)).

    ``series`` is the security's :func:`flagged_series` (the whole series, built once); only the
    pairs of this window are looked up, so later pairs are never read (``as_of`` must be the
    decision session, on or after the window end, and the split events used are those dated on or
    before ``as_of``). A pair is inside the window iff both of its closes are (EDGE=both, D81) and
    its later close is at or before the window end; it must be counted under the pairs reading.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for bad dates, a window end after ``as_of``, a bad series or
            bad readings.
    """
    chosen = _require_readings(readings)
    if not isinstance(series, FlaggedSeries):
        raise _schema_error(f"evaluate_window needs a FlaggedSeries, got {series!r}")
    _require_plain_date(window_first_session, "window_first_session")
    _require_plain_date(window_last_session, "window_last_session")
    _require_plain_date(as_of, "as_of")
    if window_first_session > window_last_session:
        raise _schema_error("the window start is after its end")
    if window_last_session > as_of:
        raise _schema_error(
            f"the window ends on {window_last_session} but the decision session is {as_of}: only "
            "data up to the decision session are read (D79 (a))"
        )
    events = _visible_splits(splits, as_of)
    evaluations: list[PairEvaluation] = []
    for pair in series.within(window_first_session, window_last_session):
        record = pair_record(
            pair.prev_close, pair.close, readings=chosen, splits=events, as_of=as_of
        )
        if not record.counted:
            continue
        if chosen.edge is WindowEdge.BOTH_CLOSES and record.prev_session < window_first_session:
            continue
        evaluations.append(PairEvaluation(pair=record, decisive=not record.explained))
    return DiscontinuityOutcome(
        security_id=security_id,
        window_first_session=window_first_session,
        window_last_session=window_last_session,
        evaluations=tuple(evaluations),
    )
