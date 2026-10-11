"""PB2 frozen starter eligibility ledger at each 00:00 UTC crypto decision (Gate B1).

Guide basis: [G p.14] ("At each 00:00 UTC daily decision, use data ending before that decision and
apply: linear stablecoin-margined perpetual; at least 90 days of observed history; 30-day trailing
median daily quote volume above $10 million; complete required feature windows; and valid instrument
metadata. Select at most the top 50 by that lagged liquidity measure... Exclude stablecoin-
underlying and leveraged-token products... Do not exclude an instrument retrospectively if it later
failed. If fewer than 20 contracts qualify, suspend the cross-sectional benchmark for that decision;
single-instrument trend tests may continue. Define what happens to existing holdings separately from
whether new positions can be opened."), [G p.7] (the ``universe_member`` row contract and "missing
is never zero"), [G p.27] (a later-listed asset must not change earlier ranks), [G p.33] Days 9-10.

Frozen rules: the plan's PB2 section and PD3-PD6, PD14, PD15, PD17, PD22, PD23, PD25, PD26 (values
read from ``specs/crypto_spec.yaml``, never hard-coded), the D86/D87/D98 readings and the accepted
hand fixtures ``tests/fixtures/hand/pb2/`` (SCHEMA.md U-B2-1 fixes the attribution order this module
freezes: ``specs/pb2_design.md`` section 3.2).

Properties enforced by construction:

* **No look-ahead.** Bars are fed to :class:`BarWindow` in ascending day order and a decision can
  only read days whose derived daily bar satisfies the strict D86 availability rule
  ``close_time < decision instant``; a bar at or after the instant raises rather than being ignored
  silently, so the prefix-invariance test of [G p.27] is structural.
* **Exactness.** Every threshold is decided on ``Fraction``/``int``; no float participates.
* **Missing is never zero.** An unusable or absent window slot makes the median ``None`` and the
  instrument fails the window stage with a reason code; the not-computable series is reason-coded.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from itertools import pairwise
from typing import Final

from aiquant.crypto.instruments import (
    ArchiveFamily,
    InstrumentError,
    InstrumentRecord,
    MetadataVerdict,
    Pd7Classification,
    SymbolMetadata,
    metadata_verdict,
    symbol_from_instrument_id,
)
from aiquant.crypto.spec import CryptoSpec
from aiquant.storage.reasons import MissingReason
from aiquant.utc import to_utc_iso_z

__all__ = [
    "ATTRIBUTION_STAGES",
    "COVERAGE_MISSING_CODE",
    "EXCLUDED_ARCHIVE_FAMILY",
    "PRE_LISTING_OR_INCOMPLETE_WINDOW",
    "STAGE_CODES",
    "BarWindow",
    "CoverageFlags",
    "CryptoBar",
    "DecisionLedger",
    "EligibilityEngine",
    "EligibilityInputError",
    "EligibilityParameters",
    "EligibilityRecord",
    "EntryStop",
    "InstrumentSpec",
    "MarkedBook",
    "MarkedPosition",
    "NotComputableSeries",
    "Position",
    "RankedInstrument",
    "TieGroup",
    "Turnover",
    "UniverseResult",
    "WindowFacts",
    "day_close_time_ms",
    "day_is_available",
    "is_available",
    "liquidity_window_days",
    "mark_book",
    "median_of_slots",
]

#: The FROZEN attribution order (specs/pb2_design.md section 3.2; fixture file 00
#: ``attribution_order_proposed_plan_text_order``): the plan and [G p.14] list the conditions in
#: this order, and the first failing stage is the primary reason.
ATTRIBUTION_STAGES: Final = (
    "archive_family",
    "observed_history",
    "liquidity_median",
    "feature_window",
    "instrument_metadata",
    "coverage",
    "stablecoin",
    "leveraged_token",
    "top_50_cut",
)
#: The failure code each stage emits (fixture file 00 ``codes``; PD25 supplies the second family
#: code ``archive_settled_artifact`` at the same stage).
STAGE_CODES: Final = {
    "archive_family": "not_perpetual_dated_delivery",
    "observed_history": "below_min_observed_days",
    "liquidity_median": "below_median_daily_quote_volume",
    "feature_window": "incomplete_feature_window",
    "instrument_metadata": "invalid_or_missing_metadata",
    "coverage": "mark_or_funding_coverage_missing",
    "stablecoin": "stablecoin_underlying",
    "leveraged_token": "leveraged_token",
    "top_50_cut": "outside_top_50",
}
COVERAGE_MISSING_CODE: Final = STAGE_CODES["coverage"]
#: PD14 v2 not-computable causes (fixture SCHEMA.md section 5).
EXCLUDED_ARCHIVE_FAMILY: Final = "excluded_archive_family"
PRE_LISTING_OR_INCOMPLETE_WINDOW: Final = "pre_listing_or_incomplete_window"
_MISSING_REASONS: Final = frozenset(str(reason) for reason in MissingReason)


class EligibilityInputError(ValueError):
    """A malformed eligibility input or a violated precondition (nothing is guessed)."""


# --- availability (D86) -------------------------------------------------------------------------
def is_available(close_time_ms: int, decision_ms: int) -> bool:
    """The D86 rule: a bar is available at instant ``t`` iff ``close_time < t`` (strict)."""
    if isinstance(close_time_ms, bool) or isinstance(decision_ms, bool):
        raise EligibilityInputError("timestamps must be integers")
    return close_time_ms < decision_ms


def day_close_time_ms(day: date) -> int:
    """The ``close_time`` of a derived UTC daily bar: the last millisecond of ``day``."""
    if isinstance(day, datetime):
        raise EligibilityInputError("a day must be a date, not a datetime")
    start = datetime.combine(day, time(0, 0), tzinfo=UTC)
    return int((start + timedelta(days=1)).timestamp() * 1000) - 1


def day_is_available(day: date, decision_ms: int) -> bool:
    """True iff the derived daily bar of ``day`` is available at ``decision_ms`` (D86)."""
    return is_available(day_close_time_ms(day), decision_ms)


def decision_midnight_utc(decision_day: date) -> datetime:
    """The 00:00 UTC decision instant of a decision day (spec ``decision.decision``)."""
    return datetime.combine(decision_day, time(0, 0), tzinfo=UTC)


# --- the daily bar (PD2/PD23) -------------------------------------------------------------------
@dataclass(frozen=True)
class CryptoBar:
    """One derived UTC daily bar ([G p.7] ``crypto_bar``; PD2/PD23).

    ``hours`` is the number of hourly bars present in the UTC day (1..24); ``close`` and
    ``quote_volume`` are exact. A bar is USABLE iff ``hours == 24`` and ``close > 0`` (PD23). A
    usable bar with ``quote_volume == 0`` is stale with reason ``no_trade`` and still counts as a
    window slot contributing exactly 0 (PD23, the 0A D64 reading carried into crypto).
    """

    day: date
    close: Fraction
    quote_volume: Fraction
    hours: int

    def __post_init__(self) -> None:
        if isinstance(self.day, datetime):
            raise EligibilityInputError("the bar day must be a date, not a datetime")
        if (
            isinstance(self.hours, bool)
            or not isinstance(self.hours, int)
            or not 1 <= self.hours <= 24
        ):
            raise EligibilityInputError(f"{self.day}: hours must be an integer in 1..24")
        for label, value in (("close", self.close), ("quote_volume", self.quote_volume)):
            if not isinstance(value, Fraction):
                raise EligibilityInputError(f"{self.day}: {label} must be a Fraction")
        if self.close < 0:
            raise EligibilityInputError(f"{self.day}: a close is never negative")
        if self.quote_volume < 0:
            raise EligibilityInputError(f"{self.day}: quote volume is never negative")

    @property
    def is_usable(self) -> bool:
        """PD23: a complete 24/24 hourly set and a positive close."""
        return self.hours == 24 and self.close > 0

    @property
    def stale_reason(self) -> str | None:
        """``no_trade`` for a usable bar with zero quote volume, else ``None``."""
        if self.is_usable and self.quote_volume == 0:
            return MissingReason.NO_TRADE.value
        return None


def median_of_slots(values: Sequence[Fraction]) -> Fraction:
    """PD4: the median of an ordered multiset; even counts take the mean of the two middle values.

    The eligibility window is fixed at 30 slots (always even), but the rule is general and is
    asserted on 29- and 31-element multisets by the fixture (file 04 ``median_rule_probes``).
    """
    if not values:
        raise EligibilityInputError("a median needs at least one value")
    ordered = sorted(values)
    n = len(ordered)
    if n % 2:
        return ordered[n // 2]
    return (ordered[n // 2 - 1] + ordered[n // 2]) / 2


def liquidity_window_days(window_days: int, cutoff_day: date) -> tuple[date, ...]:
    """The window: the ``window_days`` UTC days ending at and including the cutoff day (PD3)."""
    if isinstance(window_days, bool) or window_days < 1:
        raise EligibilityInputError("window_days must be a positive integer")
    return tuple(cutoff_day - timedelta(days=offset) for offset in range(window_days - 1, -1, -1))


@dataclass(frozen=True)
class WindowFacts:
    """The outcome of the trailing liquidity window at one decision (PD3/PD4)."""

    first_day: date
    last_day: date
    slots_required: int
    usable_slots: int
    complete: bool
    median: Fraction | None
    passes: bool | None


# --- the streaming window -----------------------------------------------------------------------
class BarWindow:
    """One instrument's daily bars in ascending day order, with the trailing window state.

    The window keeps at most ``window_days`` calendar slots (the day and its usable quote volume,
    ``None`` for a day without a usable bar). Days without a row are filled in as ``None`` and
    counted per reason for the gap classification of [G p.14]; they are never zero-filled.
    """

    def __init__(self, window_days: int) -> None:
        if isinstance(window_days, bool) or not isinstance(window_days, int) or window_days < 1:
            raise EligibilityInputError("window_days must be a positive integer")
        self._window_days = window_days
        self._slots: list[tuple[date, Fraction | None]] = []
        self._last_day: date | None = None
        self._rows = 0
        self._usable_days = 0
        self._unusable_days = 0
        self._absent_days: dict[str, int] = {}
        self._first_bar_day: date | None = None
        self._last_bar_day: date | None = None
        self._last_usable: tuple[date, Fraction] | None = None

    # -- reading state ---------------------------------------------------------------------------
    @property
    def window_days(self) -> int:
        return self._window_days

    @property
    def rows(self) -> int:
        """Days with a row (a bar may still be unusable)."""
        return self._rows

    @property
    def usable_days(self) -> int:
        """Usable daily bars observed so far (the observed-history unit, PD22)."""
        return self._usable_days

    @property
    def unusable_days(self) -> int:
        """Days with a row whose derived bar is unusable (PD23)."""
        return self._unusable_days

    @property
    def absent_days_by_reason(self) -> Mapping[str, int]:
        """Declared absences inside the observed range, counted per [G p.7] reason code."""
        return dict(self._absent_days)

    @property
    def first_bar_day(self) -> date | None:
        return self._first_bar_day

    @property
    def last_observed_day(self) -> date | None:
        return self._last_day

    def last_usable_close(self, cutoff_day: date) -> tuple[date, Fraction] | None:
        """The close of the last usable bar on or before ``cutoff_day`` (PD6 marking input)."""
        if self._last_usable is None or self._last_usable[0] > cutoff_day:
            return None
        return self._last_usable

    # -- feeding ---------------------------------------------------------------------------------
    def observe(self, day: date, bar: CryptoBar) -> None:
        """Add a day with a row (``bar.day`` must equal ``day``).

        Raises:
            EligibilityInputError: out-of-order days, a day already observed, or a mismatched bar.
        """
        if bar.day != day:
            raise EligibilityInputError(f"{day}: the bar carries day {bar.day}")
        self._advance(day, reason=None)
        self._rows += 1
        self._slots.append((day, bar.quote_volume if bar.is_usable else None))
        if bar.is_usable:
            self._usable_days += 1
            if bar.quote_volume is not None:
                self._last_usable = (day, bar.close)
        else:
            self._unusable_days += 1
        self._first_bar_day = self._first_bar_day or day
        self._last_bar_day = day
        self._trim(day)

    def observe_absent(self, day: date, reason_code: str) -> None:
        """Add a day with no row, carrying its [G p.7] reason code from source evidence."""
        if reason_code not in _MISSING_REASONS:
            raise EligibilityInputError(f"{day}: unknown missing reason {reason_code!r}")
        self._advance(day, reason=reason_code)
        self._slots.append((day, None))
        self._absent_days[reason_code] = self._absent_days.get(reason_code, 0) + 1
        self._trim(day)

    def _advance(self, day: date, reason: str | None) -> None:
        if isinstance(day, datetime):
            raise EligibilityInputError("a day must be a date, not a datetime")
        if self._last_day is not None and day <= self._last_day:
            raise EligibilityInputError(
                f"{day}: bars must be observed in strictly ascending day order "
                f"(last observed {self._last_day})"
            )
        if self._last_day is not None:
            gap = day - self._last_day
            for offset in range(1, gap.days):
                self._slots.append((self._last_day + timedelta(days=offset), None))
                code = reason or MissingReason.UNKNOWN.value
                # an interior day with no row and no declared reason is `unknown`
                self._absent_days[code] = self._absent_days.get(code, 0) + 1
        self._last_day = day

    def _trim(self, day: date) -> None:
        floor = day - timedelta(days=self._window_days - 1)
        while self._slots and self._slots[0][0] < floor:
            self._slots.pop(0)

    # -- reading the window ----------------------------------------------------------------------
    def at_decision(self, cutoff_day: date) -> WindowFacts:
        """The trailing window ending at ``cutoff_day`` (PD3) with its PD4 median.

        Raises:
            EligibilityInputError: ``cutoff_day`` precedes the last observed day (a decision may
                not read a bar that is not yet available, D86).
        """
        if self._last_day is not None and cutoff_day < self._last_day:
            raise EligibilityInputError(
                f"{cutoff_day}: the cutoff precedes the last observed day {self._last_day}"
            )
        expected = liquidity_window_days(self._window_days, cutoff_day)
        # Days before the first bar are `pre_listing` (no slot) and days after the last observed
        # day have no bar yet; both read as an unusable slot, never as a zero (PD23, [G p.7]).
        observed = dict(self._slots)
        volumes = [volume for day in expected if (volume := observed.get(day)) is not None]
        usable = len(volumes)
        complete = usable == self._window_days
        median = median_of_slots(volumes) if complete else None
        return WindowFacts(
            first_day=expected[0],
            last_day=cutoff_day,
            slots_required=self._window_days,
            usable_slots=usable,
            complete=complete,
            median=median,
            passes=None,
        )


# --- static inputs ------------------------------------------------------------------------------
@dataclass(frozen=True)
class CoverageFlags:
    """The PD26 source-by-instrument matrix flags (measured, never assumed)."""

    klines: bool
    marks: bool
    funding: bool

    def __post_init__(self) -> None:
        flags = (("klines", self.klines), ("marks", self.marks), ("funding", self.funding))
        for label, value in flags:
            if not isinstance(value, bool):
                raise EligibilityInputError(f"coverage.{label} must be a bool")


@dataclass(frozen=True)
class InstrumentSpec:
    """Everything the rule needs about one instrument at every decision (decision-independent)."""

    record: InstrumentRecord
    metadata: SymbolMetadata
    coverage: CoverageFlags

    def __post_init__(self) -> None:
        if self.record.symbol != self.metadata.symbol:
            raise EligibilityInputError(
                f"the record symbol {self.record.symbol!r} and the metadata symbol "
                f"{self.metadata.symbol!r} disagree"
            )

    @property
    def instrument_id(self) -> str:
        return self.record.instrument_id


@dataclass(frozen=True)
class Position:
    """One existing holding (PB2 marks the book; it never trades it)."""

    instrument_id: str
    signed_quantity: Fraction
    entry_price_usd: Fraction

    def __post_init__(self) -> None:
        if not isinstance(self.instrument_id, str) or not self.instrument_id:
            raise EligibilityInputError("a position needs an instrument id")
        try:
            symbol_from_instrument_id(self.instrument_id)
        except InstrumentError as exc:
            raise EligibilityInputError(str(exc)) from exc
        if not isinstance(self.signed_quantity, Fraction):
            raise EligibilityInputError("the signed quantity must be a Fraction")
        if not isinstance(self.entry_price_usd, Fraction) or self.entry_price_usd < 0:
            raise EligibilityInputError("the entry price must be a non-negative Fraction")


@dataclass(frozen=True)
class MarkedPosition:
    """One holding marked at the last usable close strictly before the decision (PD6/D86)."""

    instrument_id: str
    signed_quantity: Fraction
    entry_price_usd: Fraction
    mark_day: date
    mark_price_usd: Fraction
    mark_value_usd: Fraction


@dataclass(frozen=True)
class MarkedBook:
    """The existing book reported separately when the cross-sectional benchmark is suspended."""

    starting_equity_usd: Fraction
    cost_basis_usd: Fraction
    cash_usd: Fraction
    market_value_usd: Fraction
    equity_usd: Fraction
    unrealized_usd: Fraction
    positions: tuple[MarkedPosition, ...]


def mark_book(
    positions: Sequence[Position],
    marks: Mapping[str, tuple[date, Fraction]],
    *,
    cutoff_day: date,
    starting_equity_usd: Fraction,
) -> MarkedBook:
    """Mark an existing book at the last usable close on or before ``cutoff_day``.

    ``marks`` maps an instrument id to its last usable ``(day, close)`` as of the cutoff. A
    position without a mark raises: an unmarked position is an unresolved exposure and is never
    silently dropped ([G p.14]).

    Raises:
        EligibilityInputError: a duplicate position, a missing mark, a mark after the cutoff.
    """
    if not isinstance(starting_equity_usd, Fraction) or starting_equity_usd <= 0:
        raise EligibilityInputError("the starting equity must be a positive Fraction")
    seen: set[str] = set()
    marked: list[MarkedPosition] = []
    for position in positions:
        if position.instrument_id in seen:
            raise EligibilityInputError(f"duplicate position {position.instrument_id!r}")
        seen.add(position.instrument_id)
        mark = marks.get(position.instrument_id)
        if mark is None:
            raise EligibilityInputError(
                f"{position.instrument_id}: no usable mark at or before {cutoff_day}"
            )
        mark_day, mark_price = mark
        if mark_day > cutoff_day:
            raise EligibilityInputError(
                f"{position.instrument_id}: mark day {mark_day} is after the cutoff {cutoff_day}"
            )
        marked.append(
            MarkedPosition(
                instrument_id=position.instrument_id,
                signed_quantity=position.signed_quantity,
                entry_price_usd=position.entry_price_usd,
                mark_day=mark_day,
                mark_price_usd=mark_price,
                mark_value_usd=position.signed_quantity * mark_price,
            )
        )
    cost = sum((p.signed_quantity * p.entry_price_usd for p in positions), Fraction(0))
    market_value = sum((p.mark_value_usd for p in marked), Fraction(0))
    cash = starting_equity_usd - cost
    return MarkedBook(
        starting_equity_usd=starting_equity_usd,
        cost_basis_usd=cost,
        cash_usd=cash,
        market_value_usd=market_value,
        equity_usd=cash + market_value,
        unrealized_usd=market_value - cost,
        positions=tuple(sorted(marked, key=lambda p: p.instrument_id)),
    )


# --- parameters ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class EligibilityParameters:
    """The frozen starter-rule parameters, read from ``specs/crypto_spec.yaml``."""

    min_observed_days: int
    liquidity_window_days: int
    median_daily_quote_volume_min: Fraction
    max_contracts: int
    min_qualifying_contracts: int
    trend_warmup_closes: int
    xsmom_warmup_closes: int
    stablecoin_list: tuple[str, ...]
    leveraged_pattern_list: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.min_observed_days < 1 or self.liquidity_window_days < 1:
            raise EligibilityInputError("the window and history parameters must be positive")
        if self.max_contracts < 1 or self.min_qualifying_contracts < 1:
            raise EligibilityInputError("the cut and the suspension threshold must be positive")
        if self.median_daily_quote_volume_min < 0:
            raise EligibilityInputError("the liquidity threshold is non-negative")
        if not self.stablecoin_list or not self.leveraged_pattern_list:
            raise EligibilityInputError("the PD7 lists must not be empty")

    @classmethod
    def from_spec(cls, spec: CryptoSpec) -> EligibilityParameters:
        """Read every parameter from the spec (values only: the spec is the source of truth)."""
        lookback = int(spec.value("baselines.trend_lookback_days"))
        xsmom = int(spec.value("baselines.xsmom_lookback_days"))
        return cls(
            min_observed_days=int(spec.value("eligibility.min_observed_days")),
            liquidity_window_days=int(spec.value("eligibility.liquidity_window_days")),
            median_daily_quote_volume_min=Fraction(
                int(spec.value("eligibility.median_daily_quote_volume_min"))
            ),
            max_contracts=int(spec.value("eligibility.max_contracts")),
            min_qualifying_contracts=int(spec.value("eligibility.min_qualifying_contracts")),
            trend_warmup_closes=lookback + 1,
            xsmom_warmup_closes=xsmom + 1,
            stablecoin_list=tuple(
                str(v) for v in spec.value("unresolved.stablecoin_underlying_list")
            ),
            leveraged_pattern_list=tuple(
                str(v) for v in spec.value("unresolved.leveraged_token_pattern_list")
            ),
        )


# --- records ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class EligibilityRecord:
    """One instrument's full outcome at one decision (the [G p.7] membership row's evidence)."""

    instrument_id: str
    symbol: str
    archive_family: ArchiveFamily
    archive_family_exclusion: str | None
    #: The contract-type family of the venue row (v2: crypto_perpetual / tradifi_perpetual /
    #: quarterly / unknown).
    contract_family: str
    observed_usable_daily_bars: int
    window: WindowFacts
    metadata: MetadataVerdict
    coverage: CoverageFlags
    pd7: Pd7Classification
    #: The two-tier metadata source of the instrument (``current_exchange_info`` or
    #: ``archive_derived``): an archive-derived instrument is a delisted contract whose identity
    #: comes from archive evidence, so it is retained instead of being excluded as a survivor
    #: ([G p.14] "do not exclude an instrument retrospectively if it later failed").
    metadata_source: str
    lagged_liquidity_rank: int | None
    eligible: bool
    primary_reason: str | None
    failing_reasons: tuple[str, ...]
    failing_reasons_set: tuple[str, ...]
    not_computable_median: bool
    not_computable_reason: str | None

    def __post_init__(self) -> None:
        if self.eligible != (not self.failing_reasons):
            raise EligibilityInputError(f"{self.instrument_id}: the eligible flag contradicts")
        if (self.primary_reason is None) != (not self.failing_reasons):
            raise EligibilityInputError(f"{self.instrument_id}: the primary reason contradicts")
        if self.primary_reason is not None and self.primary_reason != self.failing_reasons[0]:
            raise EligibilityInputError(
                f"{self.instrument_id}: the primary reason is not the first failure"
            )
        if self.failing_reasons_set != tuple(sorted(self.failing_reasons)):
            raise EligibilityInputError(
                f"{self.instrument_id}: failing_reasons_set is not the sorted failure list"
            )


@dataclass(frozen=True)
class RankedInstrument:
    """One row of the PD5 ranking (median descending, instrument id ascending by code point)."""

    rank: int
    instrument_id: str
    median: Fraction


@dataclass(frozen=True)
class TieGroup:
    """A group of instruments whose lagged liquidity medians are exactly equal (PD5)."""

    median: Fraction
    members: tuple[str, ...]
    ranks: tuple[int, ...]
    survives_cut: tuple[str, ...]
    cut_by_cut: tuple[str, ...]
    straddles_cut: bool


@dataclass(frozen=True)
class NotComputableSeries:
    """PD14 v2: the reason-coded series that is NEVER zero-filled."""

    count: int
    by_reason_code: Mapping[str, tuple[str, ...]]
    by_cause: Mapping[str, tuple[str, ...]]


@dataclass(frozen=True)
class Turnover:
    """PD15 rank turnover between two consecutive decisions of the same calendar."""

    from_decision: date
    to_decision: date
    membership_prev: tuple[str, ...]
    membership_curr: tuple[str, ...]
    symmetric_difference: tuple[str, ...]
    entered: tuple[str, ...]
    left: tuple[str, ...]
    intersection: tuple[str, ...]
    union_size: int
    rank_turnover: Fraction

    def __post_init__(self) -> None:
        if self.symmetric_difference != tuple(
            sorted(set(self.membership_prev) ^ set(self.membership_curr))
        ):
            raise EligibilityInputError("the symmetric difference is inconsistent")
        intersection = tuple(sorted(set(self.membership_prev) & set(self.membership_curr)))
        if self.intersection != intersection:
            raise EligibilityInputError("the intersection is inconsistent")
        if self.union_size != len(self.membership_prev) + len(self.membership_curr) - len(
            self.intersection
        ):
            raise EligibilityInputError("the union size is inconsistent")


@dataclass(frozen=True)
class EntryStop:
    """PD17: new entries stop at the first decision where the instrument fails PD3 completeness."""

    instrument_id: str
    stop_decision_day: date
    previous_decision_day: date
    failing_reasons: tuple[str, ...]
    primary_reason: str


@dataclass(frozen=True)
class DecisionLedger:
    """The complete frozen-rule outcome of one 00:00 UTC decision (Gate B1 evidence)."""

    decision_utc: datetime
    decision_day: date
    cutoff_day: date
    instruments_screened: int
    eligible_ids: tuple[str, ...]
    records: tuple[EligibilityRecord, ...]
    ranked: tuple[RankedInstrument, ...]
    cut_ids: tuple[str, ...]
    ties: tuple[TieGroup, ...]
    by_primary_reason: Mapping[str, int]
    failing_reason_incidence: Mapping[str, int]
    not_computable: NotComputableSeries
    excluded_notional: Fraction
    excluded_notional_contributions: tuple[tuple[str, Fraction], ...]
    order_sensitive: tuple[str, ...]
    trend_signal_skipped_ids: tuple[str, ...]
    xsmom_signal_skipped_ids: tuple[str, ...]
    benchmark_status: str
    suspension_reason: str | None
    turnover: Turnover | None
    entry_stops: tuple[EntryStop, ...]
    #: The eligible set partitioned by the two-tier metadata source (current vs archive-derived).
    eligible_by_metadata_source: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        split_union = tuple(
            sorted(iid for ids in self.eligible_by_metadata_source.values() for iid in ids)
        )
        if split_union != self.eligible_ids:
            raise EligibilityInputError(
                "the eligible split by metadata source must partition the eligible set"
            )
        if self.decision_utc.tzinfo is None:
            raise EligibilityInputError("the decision instant must be timezone-aware")
        if self.decision_utc != decision_midnight_utc(self.decision_day):
            raise EligibilityInputError("the decision instant is not 00:00 UTC of the decision day")
        if self.cutoff_day != self.decision_day - timedelta(days=1):
            raise EligibilityInputError("the cutoff day is not the day before the decision")
        excluded = self.instruments_screened - len(self.eligible_ids)
        if sum(self.by_primary_reason.values()) != excluded:
            raise EligibilityInputError("the primary-reason breakdown must sum to the excluded")
        if self.benchmark_status not in {"active", "suspended"}:
            raise EligibilityInputError(f"unknown benchmark status {self.benchmark_status!r}")

    @property
    def eligible_count(self) -> int:
        return len(self.eligible_ids)

    @property
    def excluded_count(self) -> int:
        return self.instruments_screened - len(self.eligible_ids)

    @property
    def candidates_before_cut(self) -> int:
        return len(self.ranked)

    @property
    def suspended(self) -> bool:
        """[G p.14]: fewer than ``min_qualifying_contracts`` qualify at this decision."""
        return self.benchmark_status == "suspended"

    def record_by_id(self, instrument_id: str) -> EligibilityRecord:
        """The record of one instrument (raises ``KeyError`` when it was not screened)."""
        for record in self.records:
            if record.instrument_id == instrument_id:
                return record
        raise KeyError(instrument_id)

    def membership_rows(self) -> tuple[dict[str, object], ...]:
        """The [G p.7] ``universe_member`` rows: eligibility, lagged rank, exclusions, cutoff.

        One row per screened instrument, so the question "why was this exact instrument tradable
        on this exact date?" is answered from the recorded inputs alone.
        """
        decision_text = to_utc_iso_z(self.decision_utc)
        cutoff_text = self.cutoff_day.isoformat()
        return tuple(
            {
                "universe_id": "binance_usdm_starter_v1",
                "decision_time_utc": decision_text,
                "information_cutoff_day": cutoff_text,
                "instrument_id": record.instrument_id,
                "eligible": record.eligible,
                "lagged_liquidity_rank": record.lagged_liquidity_rank,
                "primary_reason": record.primary_reason,
                "failing_reasons": list(record.failing_reasons),
                "not_computable_median": record.not_computable_median,
                "not_computable_reason": record.not_computable_reason,
            }
            for record in self.records
        )


# --- the engine ---------------------------------------------------------------------------------
class EligibilityEngine:
    """Streaming evaluation of the frozen starter rule over ascending days and decisions.

    Usage: feed every instrument's bars in ascending day order with :meth:`observe` /
    :meth:`observe_absent`, then call :meth:`decide` for each 00:00 UTC decision. A decision raises
    when a bar at or after its instant has already been fed: the engine can never read the future
    ([G p.27]).
    """

    def __init__(
        self,
        parameters: EligibilityParameters,
        instruments: Sequence[InstrumentSpec],
        *,
        in_scope_quote_assets: Sequence[str] | None = None,
        capture_marks: bool = False,
    ) -> None:
        self._parameters = parameters
        self._in_scope_quotes = tuple(in_scope_quote_assets) if in_scope_quote_assets else None
        self._specs: dict[str, InstrumentSpec] = {}
        for spec in instruments:
            if spec.instrument_id in self._specs:
                raise EligibilityInputError(f"duplicate instrument {spec.instrument_id!r}")
            self._specs[spec.instrument_id] = spec
        if not self._specs:
            raise EligibilityInputError("at least one instrument is required")
        self._windows = {
            instrument_id: BarWindow(parameters.liquidity_window_days)
            for instrument_id in self._specs
        }
        self._decisions: list[DecisionLedger] = []
        self._last_fed_day: date | None = None
        #: When requested, the last usable marks are snapshotted at every decision (they are only
        #: answerable while the stream has not advanced past the decision's cutoff).
        self._capture_marks = capture_marks
        self._marks_by_decision: dict[date, dict[str, tuple[date, Fraction]]] = {}

    # -- feeding ---------------------------------------------------------------------------------
    def observe(self, day: date, instrument_id: str, bar: CryptoBar) -> None:
        """Feed one day's bar of one instrument (ascending day order across all instruments)."""
        self._check_order(day)
        self._window(instrument_id).observe(day, bar)

    def observe_absent(self, day: date, instrument_id: str, reason_code: str) -> None:
        """Feed a day with no row, carrying its [G p.7] reason code."""
        self._check_order(day)
        self._window(instrument_id).observe_absent(day, reason_code)

    def _check_order(self, day: date) -> None:
        if self._last_fed_day is not None and day < self._last_fed_day:
            raise EligibilityInputError(
                f"{day}: bars must be fed in ascending day order (last {self._last_fed_day})"
            )
        self._last_fed_day = day

    def _window(self, instrument_id: str) -> BarWindow:
        try:
            return self._windows[instrument_id]
        except KeyError:
            raise EligibilityInputError(f"unknown instrument {instrument_id!r}") from None

    # -- reading ---------------------------------------------------------------------------------
    @property
    def decisions(self) -> tuple[DecisionLedger, ...]:
        return tuple(self._decisions)

    def last_usable_marks(self, cutoff_day: date) -> dict[str, tuple[date, Fraction]]:
        """Every instrument's last usable ``(day, close)`` at or before ``cutoff_day``.

        Only meaningful while the stream has not advanced past ``cutoff_day``; a consumer that
        needs the marks of several decisions should build the engine with ``capture_marks=True``
        and read :attr:`marks_by_decision` instead.
        """
        marks: dict[str, tuple[date, Fraction]] = {}
        for instrument_id, window in self._windows.items():
            close = window.last_usable_close(cutoff_day)
            if close is not None:
                marks[instrument_id] = close
        return marks

    @property
    def marks_by_decision(self) -> Mapping[date, Mapping[str, tuple[date, Fraction]]]:
        """The marks snapshotted at each decision (empty unless ``capture_marks=True``)."""
        return {day: dict(marks) for day, marks in self._marks_by_decision.items()}

    def window_state(self, instrument_id: str) -> BarWindow:
        """The instrument's live :class:`BarWindow` (read-only consumers use its counters)."""
        return self._window(instrument_id)

    # -- the rule --------------------------------------------------------------------------------
    def decide(self, decision_day: date) -> DecisionLedger:
        """Apply the frozen starter rule at the 00:00 UTC decision of ``decision_day``."""
        decision_utc = decision_midnight_utc(decision_day)
        decision_ms = int(decision_utc.timestamp() * 1000)
        cutoff_day = decision_day - timedelta(days=1)
        if self._last_fed_day is not None and not day_is_available(self._last_fed_day, decision_ms):
            raise EligibilityInputError(
                f"{decision_day}: a bar of {self._last_fed_day} is at or after the decision "
                "instant; the engine must not see the future (D86/PD6)"
            )
        records = [
            self._evaluate(self._specs[instrument_id], decision_day, cutoff_day)
            for instrument_id in sorted(self._specs)
        ]
        ranked = self._rank(records)
        ranks = {row.instrument_id: row.rank for row in ranked}
        params = self._parameters
        final: list[EligibilityRecord] = []
        for record in records:
            rank = ranks.get(record.instrument_id)
            if rank is None:
                # an earlier failure: the instrument is not ranked and the rank stays unpublished
                final.append(record)
                continue
            if rank <= params.max_contracts:
                final.append(replace(record, lagged_liquidity_rank=rank))
                continue
            failing = (*record.failing_reasons, STAGE_CODES["top_50_cut"])
            final.append(
                _replace_outcome(
                    record,
                    failing=failing,
                    rank=rank,
                )
            )
        eligible = tuple(r.instrument_id for r in final if r.eligible)
        split: dict[str, list[str]] = {}
        for record in final:
            if record.eligible:
                split.setdefault(record.metadata_source, []).append(record.instrument_id)
        eligible_by_metadata_source = {key: tuple(value) for key, value in sorted(split.items())}
        by_primary: dict[str, int] = {}
        incidence: dict[str, int] = {}
        for record in final:
            if record.primary_reason is not None:
                by_primary[record.primary_reason] = by_primary.get(record.primary_reason, 0) + 1
            for code in record.failing_reasons:
                incidence[code] = incidence.get(code, 0) + 1
        not_computable = _not_computable_series(final)
        contributions = tuple(
            (r.instrument_id, r.window.median)
            for r in sorted(final, key=lambda r: r.instrument_id)
            if r.failing_reasons and not r.not_computable_median and r.window.median is not None
        )
        excluded_notional = sum((median for _, median in contributions), Fraction(0))
        order_sensitive = tuple(r.instrument_id for r in final if len(r.failing_reasons) > 1)
        trend_skips = tuple(
            r.instrument_id
            for r in final
            if r.eligible and r.observed_usable_daily_bars < params.trend_warmup_closes
        )
        xsmom_skips = tuple(
            r.instrument_id
            for r in final
            if r.eligible and r.observed_usable_daily_bars < params.xsmom_warmup_closes
        )
        suspended = len(eligible) < params.min_qualifying_contracts
        previous = self._decisions[-1] if self._decisions else None
        turnover = _turnover(previous, decision_day, eligible) if previous is not None else None
        stops = _entry_stops(previous, final, decision_day)
        ledger = DecisionLedger(
            decision_utc=decision_utc,
            decision_day=decision_day,
            cutoff_day=cutoff_day,
            instruments_screened=len(final),
            eligible_ids=eligible,
            records=tuple(final),
            ranked=ranked,
            cut_ids=tuple(row.instrument_id for row in ranked if row.rank > params.max_contracts),
            ties=_tie_groups(ranked, params.max_contracts),
            by_primary_reason=dict(sorted(by_primary.items())),
            failing_reason_incidence=dict(sorted(incidence.items())),
            not_computable=not_computable,
            excluded_notional=excluded_notional,
            excluded_notional_contributions=contributions,
            order_sensitive=order_sensitive,
            eligible_by_metadata_source=eligible_by_metadata_source,
            trend_signal_skipped_ids=trend_skips,
            xsmom_signal_skipped_ids=xsmom_skips,
            benchmark_status="suspended" if suspended else "active",
            suspension_reason="fewer_than_min_qualifying_contracts" if suspended else None,
            turnover=turnover,
            entry_stops=stops,
        )
        if self._capture_marks:
            self._marks_by_decision[decision_day] = self.last_usable_marks(cutoff_day)
        self._decisions.append(ledger)
        return ledger

    def _evaluate(
        self, spec: InstrumentSpec, decision_day: date, cutoff_day: date
    ) -> EligibilityRecord:
        params = self._parameters
        record = spec.record
        window = self._windows[spec.instrument_id].at_decision(cutoff_day)
        observed = self._windows[spec.instrument_id].usable_days
        verdict = metadata_verdict(
            spec.metadata,
            decision_midnight_utc(decision_day),
            in_scope_quote_assets=self._in_scope_quotes,
        )
        failing: list[str] = []
        if record.archive_family is not ArchiveFamily.PERPETUAL:
            if record.archive_family_reason is None:
                raise EligibilityInputError(
                    f"{record.instrument_id}: a non-perpetual family needs a reason code"
                )
            failing.append(record.archive_family_reason)
        # v2: the ARCHIVE-FAMILY stage also carries the CONTRACT-TYPE family of the venue row
        # (a plain directory symbol whose exchangeInfo contractType is TradFi or a quarterly
        # contract is excluded here with its own code; an unlisted type stays for the metadata
        # stage, which records the observed string).
        if not failing and record.contract_family_reason is not None:
            failing.append(record.contract_family_reason)
        if observed < params.min_observed_days:
            failing.append(STAGE_CODES["observed_history"])
        median = window.median
        passes = None if median is None else median >= params.median_daily_quote_volume_min
        window = replace(window, passes=passes)
        if passes is False:
            failing.append(STAGE_CODES["liquidity_median"])
        if not window.complete:
            failing.append(STAGE_CODES["feature_window"])
        if not verdict.valid:
            failing.append(STAGE_CODES["instrument_metadata"])
        if not (spec.coverage.marks and spec.coverage.funding):
            failing.append(STAGE_CODES["coverage"])
        if record.pd7 is not None and record.pd7.stablecoin_underlying:
            failing.append(STAGE_CODES["stablecoin"])
        if record.pd7 is not None and record.pd7.leveraged_token:
            failing.append(STAGE_CODES["leveraged_token"])
        not_computable = median is None or record.archive_family is not ArchiveFamily.PERPETUAL
        not_computable_reason = (
            None
            if not not_computable
            else (
                EXCLUDED_ARCHIVE_FAMILY
                if record.archive_family is not ArchiveFamily.PERPETUAL
                else PRE_LISTING_OR_INCOMPLETE_WINDOW
            )
        )
        if record.pd7 is None:
            raise EligibilityInputError(f"{record.instrument_id}: a PD7 classification is required")
        failing_tuple = tuple(failing)
        metadata_source = str(record.metadata_confidence.source)
        return EligibilityRecord(
            instrument_id=record.instrument_id,
            symbol=record.symbol,
            archive_family=record.archive_family,
            archive_family_exclusion=record.archive_family_reason,
            contract_family=str(record.contract_family),
            observed_usable_daily_bars=observed,
            window=window,
            metadata=verdict,
            coverage=spec.coverage,
            pd7=record.pd7,
            metadata_source=metadata_source,
            lagged_liquidity_rank=None,
            eligible=not failing_tuple,
            primary_reason=failing_tuple[0] if failing_tuple else None,
            failing_reasons=failing_tuple,
            failing_reasons_set=tuple(sorted(failing_tuple)),
            not_computable_median=not_computable,
            not_computable_reason=not_computable_reason,
        )

    def _rank(self, records: Sequence[EligibilityRecord]) -> tuple[RankedInstrument, ...]:
        pre_cut = [r for r in records if not r.failing_reasons]
        for record in pre_cut:
            if record.window.median is None:
                raise EligibilityInputError(
                    f"{record.instrument_id}: an instrument before the cut has no median"
                )
        ordered = sorted(pre_cut, key=lambda r: (-_median_of(r), r.instrument_id))
        return tuple(
            RankedInstrument(rank=n + 1, instrument_id=r.instrument_id, median=_median_of(r))
            for n, r in enumerate(ordered)
        )


def _median_of(record: EligibilityRecord) -> Fraction:
    median = record.window.median
    if median is None:
        raise EligibilityInputError(f"{record.instrument_id}: no computable median")
    return median


def _replace_outcome(
    record: EligibilityRecord, *, failing: tuple[str, ...], rank: int
) -> EligibilityRecord:
    return EligibilityRecord(
        instrument_id=record.instrument_id,
        symbol=record.symbol,
        archive_family=record.archive_family,
        archive_family_exclusion=record.archive_family_exclusion,
        contract_family=record.contract_family,
        observed_usable_daily_bars=record.observed_usable_daily_bars,
        window=record.window,
        metadata=record.metadata,
        coverage=record.coverage,
        pd7=record.pd7,
        metadata_source=record.metadata_source,
        lagged_liquidity_rank=rank,
        eligible=False,
        primary_reason=failing[0],
        failing_reasons=failing,
        failing_reasons_set=tuple(sorted(failing)),
        not_computable_median=record.not_computable_median,
        not_computable_reason=record.not_computable_reason,
    )


def _not_computable_series(records: Sequence[EligibilityRecord]) -> NotComputableSeries:
    by_reason: dict[str, list[str]] = {}
    by_cause: dict[str, list[str]] = {}
    for record in records:
        if not record.not_computable_median:
            continue
        reason = record.primary_reason
        if reason is None:
            raise EligibilityInputError(
                f"{record.instrument_id}: a not-computable instrument must carry a reason code"
            )
        by_reason.setdefault(reason, []).append(record.instrument_id)
        cause = record.not_computable_reason
        if cause is None:
            raise EligibilityInputError(
                f"{record.instrument_id}: a not-computable instrument must carry a cause"
            )
        by_cause.setdefault(cause, []).append(record.instrument_id)
    return NotComputableSeries(
        count=sum(len(v) for v in by_reason.values()),
        by_reason_code={k: tuple(v) for k, v in sorted(by_reason.items())},
        by_cause={k: tuple(v) for k, v in sorted(by_cause.items())},
    )


def _turnover(previous: DecisionLedger, decision_day: date, eligible: tuple[str, ...]) -> Turnover:
    prev = set(previous.eligible_ids)
    curr = set(eligible)
    union = prev | curr
    intersection = prev & curr
    value = Fraction(len(prev ^ curr), len(union)) if union else Fraction(0)
    return Turnover(
        from_decision=previous.decision_day,
        to_decision=decision_day,
        membership_prev=tuple(sorted(prev)),
        membership_curr=tuple(sorted(curr)),
        symmetric_difference=tuple(sorted(prev ^ curr)),
        entered=tuple(sorted(curr - prev)),
        left=tuple(sorted(prev - curr)),
        intersection=tuple(sorted(intersection)),
        union_size=len(union),
        rank_turnover=value,
    )


def _entry_stops(
    previous: DecisionLedger | None, records: Sequence[EligibilityRecord], decision_day: date
) -> tuple[EntryStop, ...]:
    if previous is None:
        return ()
    was_eligible = set(previous.eligible_ids)
    stops: list[EntryStop] = []
    for record in records:
        if record.instrument_id not in was_eligible:
            continue
        if STAGE_CODES["feature_window"] not in record.failing_reasons:
            continue
        stops.append(
            EntryStop(
                instrument_id=record.instrument_id,
                stop_decision_day=decision_day,
                previous_decision_day=previous.decision_day,
                failing_reasons=record.failing_reasons,
                primary_reason=record.failing_reasons[0],
            )
        )
    return tuple(stops)


def _tie_groups(ranked: Sequence[RankedInstrument], max_contracts: int) -> tuple[TieGroup, ...]:
    groups: list[TieGroup] = []
    rows = list(ranked)
    ranks = {row.instrument_id: row.rank for row in rows}
    index = 0
    while index < len(rows):
        end = index
        while end + 1 < len(rows) and rows[end + 1].median == rows[index].median:
            end += 1
        members = tuple(row.instrument_id for row in rows[index : end + 1])
        if len(members) > 1:
            member_ranks = tuple(row.rank for row in rows[index : end + 1])
            groups.append(
                TieGroup(
                    median=rows[index].median,
                    members=members,
                    ranks=member_ranks,
                    survives_cut=tuple(m for m in members if ranks[m] <= max_contracts),
                    cut_by_cut=tuple(m for m in members if ranks[m] > max_contracts),
                    straddles_cut=member_ranks[0] <= max_contracts < member_ranks[-1],
                )
            )
        index = end + 1
    return tuple(groups)


@dataclass(frozen=True)
class UniverseResult:
    """The ledgers of a run plus the engine that produced them (for marks and coverage)."""

    decisions: tuple[DecisionLedger, ...]
    engine: EligibilityEngine
    #: Last usable marks per decision day (populated when ``capture_marks=True``).
    marks_by_decision: Mapping[date, Mapping[str, tuple[date, Fraction]]] = field(
        default_factory=dict
    )


def run_decisions(
    parameters: EligibilityParameters,
    instruments: Sequence[InstrumentSpec],
    bars_by_instrument: Mapping[str, Iterable[CryptoBar]],
    decision_days: Sequence[date],
    *,
    in_scope_quote_assets: Sequence[str] | None = None,
    absent_by_instrument: Mapping[str, Mapping[date, str]] | None = None,
    capture_marks: bool = False,
) -> UniverseResult:
    """Convenience driver: feed whole bar streams (day-ascending per instrument) then decide.

    Bars of every instrument are merged and fed in ascending day order; a day fed after a decision
    at or before it raises (the engine never sees the future). The decision days must be strictly
    ascending.
    """
    if any(a >= b for a, b in pairwise(decision_days)):
        raise EligibilityInputError("the decision days must be strictly ascending")
    engine = EligibilityEngine(
        parameters,
        instruments,
        in_scope_quote_assets=in_scope_quote_assets,
        capture_marks=capture_marks,
    )
    horizon = decision_days[-1] - timedelta(days=1)
    merged: list[tuple[date, str, CryptoBar | None, str | None]] = []
    for spec in instruments:
        absent = (absent_by_instrument or {}).get(spec.instrument_id, {})
        for bar in bars_by_instrument.get(spec.instrument_id, ()):
            if bar.day > horizon:
                raise EligibilityInputError(
                    f"{spec.instrument_id}: the bar of {bar.day} is after the last decision's "
                    f"cutoff {horizon} and is not part of this run"
                )
            merged.append((bar.day, spec.instrument_id, bar, absent.get(bar.day)))
        for day, reason in absent.items():
            if any(bar.day == day for bar in bars_by_instrument.get(spec.instrument_id, ())):
                raise EligibilityInputError(
                    f"{spec.instrument_id}: {day} is declared absent AND carries a bar"
                )
            merged.append((day, spec.instrument_id, None, reason))
    merged.sort(key=lambda item: (item[0], item[1]))
    pending = list(decision_days)
    results: list[DecisionLedger] = []
    for fed_day, fed_id, fed_bar, fed_reason in merged:
        while pending and pending[0] - timedelta(days=1) < fed_day:
            results.append(engine.decide(pending.pop(0)))
        if fed_bar is not None:
            engine.observe(fed_day, fed_id, fed_bar)
        else:
            engine.observe_absent(fed_day, fed_id, fed_reason or MissingReason.UNKNOWN.value)
    while pending:
        results.append(engine.decide(pending.pop(0)))
    return UniverseResult(
        decisions=tuple(results),
        engine=engine,
        marks_by_decision={day: dict(marks) for day, marks in engine.marks_by_decision.items()},
    )
