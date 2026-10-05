"""WP8 base universe and liquid diagnostic screen at a month-end decision date ([G p.9]).

[G p.9]: "Use US ordinary common shares with unambiguous identifiers and USD statements. Exclude
ETFs, preferreds, funds and unresolved multiple-share-class mappings. Do not require current index
membership. ... Suggested liquid diagnostic screen: prior raw close >= $5 and trailing 60-session
median dollar volume >= $1 million, using only completed sessions. ... Publish both the eligible
count and the fraction excluded each month. ... Do not fill the sample with later-listed stocks."

Definitions (``specs/wp8_conventions.md`` APPROVED v1, decisions D41, D45, D47, D48, D54, D57-D59):

* ``U`` (base universe at the decision session ``d``): a security with B1 an ordinary-common
  security type, B2 an unambiguous identifier mapping and B3 a USABLE quote on session ``d``. A
  security failing B1, B2 or B3 is outside ``U``, listed in ``base_exclusions`` (first failing
  condition in the order B1, B2, B3 is the recorded reason, all failures are listed) and is NOT
  counted in ``fraction_excluded`` (D59 U9).
* Screens, inside ``U``, in the order price, window coverage, median (P-W4); a failing member is
  listed with ALL its failing reasons and the first is the primary reason:
  - price: the prior raw close is the close of the decision session (P-W3), rebuilt as
    ``Close x F`` with band ``0.005 x F`` (D41, D45); ``pass`` iff the band low is at or above $5
    (equality passes), ``fail`` iff the band high is below $5, else ``straddles`` -> EXCLUDED with
    ``price_band_straddles_5usd`` (D58); an unsupported raw close is EXCLUDED with
    ``price_unsupported_raw_close`` (D47, no adjusted-level fallback, [G p.8]); a decision
    session inside the date-uncertainty window of an accepted split (U8, D65) is EXCLUDED with
    ``price_split_date_uncertain`` (the applied factor is only an upper bound, so the raw close
    cannot be shown to be at or above $5; the same logic as D58); this code replaces the
    pass / fail / straddles code at the price stage of the P-W4 attribution order;
  - coverage: all 60 NYSE sessions ending at ``d`` carry a usable quote, else the screen is
    unavailable (``dollar_volume_window_incomplete``, D48) and the median is not evaluated;
  - median: ``(x_(30) + x_(31)) / 2`` of the ascending 60 dollar volumes, ``>= 1,000,000``
    (equality passes) else ``dollar_volume_below_min`` ([G p.9], H04).
* ``fraction_excluded = (U - N) / U``, exact (``Fraction``); ``None`` when ``U == 0`` (undefined,
  never 0).

Exactness. Every eligibility decision is made on exact numbers (``Fraction`` / ``int``); the vendor
floats are converted to the vendor's decimal string by :func:`exact_decimal_from_float` (D53). A
float never decides a threshold.

No look-ahead. A month function can only see the 60-entry ``window`` ending at ``d`` and the first
row date compared with ``d``; rows after ``d`` cannot be passed in (the window is the only market
data), and a first-row date after ``d`` is treated exactly like "no row yet".

Missing is never zero ([G p.7]): a zero-OHLC row, an absent row and an unsupported raw close carry
a reason code; a usable quote with volume 0 is the only genuine zero dollar volume.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from itertools import pairwise
from math import isfinite, lcm
from typing import Final

from aiquant.calendar import nyse
from aiquant.equity.corporate_actions import CENT_HALF_WIDTH_USD, PRICE_SCREEN_MINIMUM_USD
from aiquant.equity.identifiers import ExclusionReason
from aiquant.equity.liquidity import DOLLAR_VOLUME_SCREEN_MINIMUM_USD, TRAILING_SESSIONS
from aiquant.equity.security_types import TYPE_EXCLUSION_CODES
from aiquant.factors.portfolios import MIN_NAMES_PER_LEG, MIN_TOTAL_NAMES, leg_size
from aiquant.storage.reasons import MissingReason

__all__ = [
    "BASE_NO_QUOTE",
    "DOLLAR_VOLUME_MINIMUM_USD",
    "DV_BELOW_MIN",
    "DV_INCOMPLETE",
    "FINANCIAL_CLASSES",
    "FLAG_BANK",
    "FLAG_INSURER",
    "PRICE_BAND_HALF_WIDTH_USD",
    "PRICE_BELOW_MIN",
    "PRICE_MINIMUM_USD",
    "PRICE_SPLIT_UNCERTAIN",
    "PRICE_STRADDLES",
    "PRICE_UNSUPPORTED",
    "DataReason",
    "DollarVolumeScreen",
    "MissingSession",
    "MonthUniverse",
    "PriceEvidence",
    "PriceScreen",
    "RebalancePreview",
    "SecurityMonthInput",
    "SecurityRecord",
    "SessionQuote",
    "UniverseInputError",
    "absent_session_reason",
    "build_month",
    "decision_window",
    "dollar_volume_screen",
    "exact_decimal_from_float",
    "first_row_as_of",
    "price_screen",
    "rebalance_preview",
    "window_from_rows",
]

# --- reason codes (specs/wp8_conventions.md P-W2, D58) -----------------------------------------
PRICE_BELOW_MIN: Final = "price_below_min"
PRICE_UNSUPPORTED: Final = "price_unsupported_raw_close"
PRICE_STRADDLES: Final = "price_band_straddles_5usd"
#: D65 (U8): the decision session lies inside the date-uncertainty window of an accepted split.
PRICE_SPLIT_UNCERTAIN: Final = "price_split_date_uncertain"
DV_INCOMPLETE: Final = "dollar_volume_window_incomplete"
DV_BELOW_MIN: Final = "dollar_volume_below_min"
BASE_NO_QUOTE: Final = "no_quote_on_formation_session"
FLAG_BANK: Final = "financial_statement_meaning_bank"
FLAG_INSURER: Final = "financial_statement_meaning_insurer"
FINANCIAL_CLASSES: Final = frozenset({"bank", "insurer"})

_IDENTIFIER_CODES: Final = frozenset(e.value for e in ExclusionReason)
_RAW_OK: Final = "ok"
_RAW_UNSUPPORTED_STATUSES: Final = frozenset({"unsupported_split_pattern", "splits_not_assessable"})
_RAW_STATUSES: Final = frozenset({_RAW_OK, "quote_missing", *_RAW_UNSUPPORTED_STATUSES})
_MISSING_REASONS: Final = frozenset(r.value for r in MissingReason)


class UniverseInputError(ValueError):
    """An input of the universe functions is malformed (nothing is guessed or defaulted)."""


def exact_decimal_from_float(value: float) -> Fraction:
    """The vendor's decimal string of ``value`` as an exact ``Fraction`` (D53).

    ``repr`` of a Python float is the shortest string that round-trips, i.e. the decimal the
    vendor wrote (prices have two decimals), so analytic ties and band edges are exact.
    """
    if not isfinite(value):
        raise UniverseInputError("a price must be finite")
    return _exact_cached(value)


@lru_cache(maxsize=1_000_000)
def _exact_cached(value: float) -> Fraction:
    return Fraction(Decimal(repr(value)))


#: [G p.9] H03, exact. The float constants live with the split-detection code (WP4).
PRICE_MINIMUM_USD: Final = exact_decimal_from_float(PRICE_SCREEN_MINIMUM_USD)
#: D41/D45: the vendor rounds the adjusted close to cents, so the raw close is known to within
#: half a cent times the factor.
PRICE_BAND_HALF_WIDTH_USD: Final = exact_decimal_from_float(CENT_HALF_WIDTH_USD)
#: [G p.9] H04, exact.
DOLLAR_VOLUME_MINIMUM_USD: Final = exact_decimal_from_float(DOLLAR_VOLUME_SCREEN_MINIMUM_USD)


# --- inputs -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SessionQuote:
    """One row of the daily file (a session on which the vendor wrote a row).

    ``close_usd is None`` is a MISSING quote (zero-OHLC row, W10) and then ``missing_reason`` is one
    of the [G p.7] codes. A usable quote has a ``Fraction`` close; ``volume_shares`` is an integer
    ``>= 0`` (0 is a genuine zero), or ``None`` when the vendor gave none (the session then has no
    dollar volume: missing, reason ``unknown``, detail ``volume_missing``).
    """

    close_usd: Fraction | None
    volume_shares: int | None
    missing_reason: str | None = None
    missing_detail: str | None = None

    def __post_init__(self) -> None:
        if self.close_usd is None:
            if self.missing_reason not in _MISSING_REASONS:
                raise UniverseInputError("a missing quote needs a [G p.7] reason code")
            return
        if self.missing_reason is not None:
            raise UniverseInputError("a usable quote has no missing_reason")
        if self.close_usd < 0:
            # a usable close may be 0.00: a sub-cent price rounded by the vendor (Open or High is
            # positive; WP4 ``quote_status`` ok); its dollar volume is a genuine 0
            raise UniverseInputError("a usable close must not be negative")
        if self.volume_shares is not None and (
            isinstance(self.volume_shares, bool) or self.volume_shares < 0
        ):
            raise UniverseInputError("volume must be a non-negative integer")

    @property
    def is_usable(self) -> bool:
        """True if the row is a usable quote (a price exists)."""
        return self.close_usd is not None


@dataclass(frozen=True)
class PriceEvidence:
    """The raw-close evidence at the decision session (built from ``reconstruct_raw_close``).

    ``close_usd`` is the vendor's split-adjusted, NOT dividend-adjusted, close (never ``Adj.
    Close``); ``cumulative_factor`` is the integer factor ``F`` of the accepted splits dated
    strictly after ``d`` times any undated post-export factor (``None`` unless ``raw_close_status``
    is ``ok``); ``raw_close_status`` is one of ``ok``, ``unsupported_split_pattern``,
    ``splits_not_assessable``, ``quote_missing``. ``split_date_uncertain`` (D65, U8) is the
    ``split_date_uncertain`` flag of ``reconstruct_raw_close``: the session lies in the
    date-uncertainty window before an accepted split, so ``cumulative_factor`` is an upper bound.
    """

    close_usd: Fraction | None
    cumulative_factor: int | None
    raw_close_status: str
    missing_reason: str | None = None
    missing_detail: str | None = None
    split_date_uncertain: bool = False

    def __post_init__(self) -> None:
        if self.raw_close_status not in _RAW_STATUSES:
            raise UniverseInputError(f"unknown raw_close_status {self.raw_close_status!r}")
        if self.raw_close_status == _RAW_OK:
            if self.close_usd is None or self.close_usd < 0:
                raise UniverseInputError("an ok raw close needs the non-negative adjusted close")
            if (
                self.cumulative_factor is None
                or isinstance(self.cumulative_factor, bool)
                or self.cumulative_factor < 1
            ):
                raise UniverseInputError("an ok raw close needs an integer factor >= 1")
        elif self.cumulative_factor is not None:
            raise UniverseInputError("a factor exists only for an ok raw close")
        if self.split_date_uncertain and self.raw_close_status != _RAW_OK:
            raise UniverseInputError("a split-date uncertainty needs an ok raw close")


@dataclass(frozen=True)
class SecurityMonthInput:
    """Everything one month function reads about one security at the decision session ``d``.

    ``window`` has exactly 60 entries in session order, the last being session ``d`` (``None`` = no
    row for that session). ``first_row_session`` is the date of the security's first row; a value
    after ``d`` and ``None`` both mean "no row yet" (the later date is never used). ``price`` may
    be ``None`` only for a security that is outside ``U`` anyway.
    """

    security_id: str
    type_exclusion: str | None
    identifier_exclusion: str | None
    financial_class: str | None
    window: tuple[SessionQuote | None, ...]
    first_row_session: date | None
    price: PriceEvidence | None
    type_basis: str | None = None  # D62: state_of_incorporation | business_address_fallback


# --- screens ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class DataReason:
    """A data-level missing reason ([G p.7] code) with a detail string."""

    reason_code: str
    detail: str | None


@dataclass(frozen=True)
class PriceScreen:
    """Outcome of the prior-raw-close screen (exact numbers; ``None`` when unsupported)."""

    raw_close_status: str
    cumulative_factor: int | None
    raw_close: Fraction | None
    band: Fraction | None
    band_low: Fraction | None
    band_high: Fraction | None
    status: str  # pass | fail | straddles | missing | uncertain (D65: split date uncertain)
    exclusion_code: str | None
    raw_close_missing: DataReason | None


@dataclass(frozen=True)
class MissingSession:
    """One window session without a usable dollar volume, with its reason."""

    session: date
    reason_code: str
    detail: str | None


@dataclass(frozen=True)
class DollarVolumeScreen:
    """Outcome of the trailing 60-session dollar-volume screen."""

    n_usable: int
    n_missing: int
    dollar_volume_by_session: tuple[Fraction | None, ...]
    status: str  # available | unavailable
    x30: Fraction | None
    x31: Fraction | None
    median: Fraction | None
    passes: bool | None
    missing_sessions: tuple[MissingSession, ...]
    exclusion_code: str | None


def price_screen(evidence: PriceEvidence) -> PriceScreen:
    """The $5 prior-raw-close screen on the rebuilt raw close (D41, D45, D47, D58, D65, [G p.9]).

    A ``quote_missing`` status is a base-universe matter (B3) and is rejected here. A raw close
    inside a split date-uncertainty window (D65, U8) is excluded ``price_split_date_uncertain``;
    its raw close and band are still reported (computed with the upper-bound factor).
    """
    status = evidence.raw_close_status
    if status == "quote_missing":
        raise UniverseInputError("a missing quote is outside U (B3); it has no price screen")
    if status in _RAW_UNSUPPORTED_STATUSES:
        return PriceScreen(
            raw_close_status=status,
            cumulative_factor=None,
            raw_close=None,
            band=None,
            band_low=None,
            band_high=None,
            status="missing",
            exclusion_code=PRICE_UNSUPPORTED,
            # canonical detail = the status name (wp4 4.8: reason unknown); the evidence keeps the
            # finer reconstruction detail
            raw_close_missing=DataReason(MissingReason.UNKNOWN.value, status),
        )
    if evidence.close_usd is None or evidence.cumulative_factor is None:
        raise UniverseInputError("an ok raw close needs the adjusted close and the factor")
    factor = evidence.cumulative_factor
    raw = evidence.close_usd * factor
    band = PRICE_BAND_HALF_WIDTH_USD * factor
    low, high = raw - band, raw + band
    if evidence.split_date_uncertain:
        outcome, code = "uncertain", PRICE_SPLIT_UNCERTAIN
    elif low >= PRICE_MINIMUM_USD:
        outcome, code = "pass", None
    elif high < PRICE_MINIMUM_USD:
        outcome, code = "fail", PRICE_BELOW_MIN
    else:
        outcome, code = "straddles", PRICE_STRADDLES
    return PriceScreen(
        raw_close_status=status,
        cumulative_factor=factor,
        raw_close=raw,
        band=band,
        band_low=low,
        band_high=high,
        status=outcome,
        exclusion_code=code,
        raw_close_missing=None,
    )


def absent_session_reason(
    session: date, first_row_session: date | None, history_start_session: date | None
) -> DataReason:
    """Reason code of a session without any row (P-W7, spec note A4, D65).

    Before the first row: ``pre_listing`` (``before_first_row``), or ``unknown`` with detail
    ``before_export_start`` when the session precedes the export (left-censored; D65); an interior
    absent row is ``unknown`` (``row_absent_interior``).
    """
    if first_row_session is None or first_row_session >= session:
        if history_start_session is not None and session < history_start_session:
            return DataReason(MissingReason.UNKNOWN.value, "before_export_start")
        return DataReason(MissingReason.PRE_LISTING.value, "before_first_row")
    return DataReason(MissingReason.UNKNOWN.value, "row_absent_interior")


def dollar_volume_screen(
    window: Sequence[SessionQuote | None],
    sessions: Sequence[date],
    *,
    first_row_session: date | None,
    history_start_session: date | None = None,
    keep_series: bool = True,
) -> DollarVolumeScreen:
    """Trailing 60-session median dollar volume on exact numbers (D48, [G p.9], H04).

    ``window[i]`` is the row of ``sessions[i]`` (``None`` = no row). Dollar volume is ``close x
    volume`` of a usable quote (a zero volume is a genuine 0); every other session is missing with a
    reason. All 60 must be usable, else the screen is ``unavailable`` and no median is computed.
    ``keep_series=False`` skips building the 60 per-session ``Fraction`` values (counts, median and
    the decision are unchanged) for the large real-data run.
    """
    if len(window) != TRAILING_SESSIONS or len(sessions) != TRAILING_SESSIONS:
        raise UniverseInputError(f"the window must have exactly {TRAILING_SESSIONS} sessions")
    closes: list[Fraction] = []
    volumes: list[int] = []
    series: list[Fraction | None] = []
    missing: list[MissingSession] = []
    for session, quote in zip(sessions, window, strict=True):
        if quote is None:
            reason = absent_session_reason(session, first_row_session, history_start_session)
            missing.append(MissingSession(session, reason.reason_code, reason.detail))
            series.append(None)
        elif quote.close_usd is None:
            reason_code = quote.missing_reason or MissingReason.UNKNOWN.value
            missing.append(MissingSession(session, reason_code, quote.missing_detail))
            series.append(None)
        elif quote.volume_shares is None:
            missing.append(MissingSession(session, MissingReason.UNKNOWN.value, "volume_missing"))
            series.append(None)
        else:
            closes.append(quote.close_usd)
            volumes.append(quote.volume_shares)
            if keep_series:
                series.append(quote.close_usd * quote.volume_shares)
            else:
                series.append(None)
    n_usable = len(closes)
    n_missing = TRAILING_SESSIONS - n_usable
    if n_missing:
        return DollarVolumeScreen(
            n_usable=n_usable,
            n_missing=n_missing,
            dollar_volume_by_session=tuple(series) if keep_series else (),
            status="unavailable",
            x30=None,
            x31=None,
            median=None,
            passes=None,
            missing_sessions=tuple(missing),
            exclusion_code=DV_INCOMPLETE,
        )
    common = lcm(*(c.denominator for c in closes))
    scaled = sorted(
        c.numerator * (common // c.denominator) * v for c, v in zip(closes, volumes, strict=True)
    )
    half = TRAILING_SESSIONS // 2
    x30 = Fraction(scaled[half - 1], common)
    x31 = Fraction(scaled[half], common)
    median = (x30 + x31) / 2
    passes = median >= DOLLAR_VOLUME_MINIMUM_USD
    return DollarVolumeScreen(
        n_usable=n_usable,
        n_missing=0,
        dollar_volume_by_session=tuple(series) if keep_series else (),
        status="available",
        x30=x30,
        x31=x31,
        median=median,
        passes=passes,
        missing_sessions=(),
        exclusion_code=None if passes else DV_BELOW_MIN,
    )


# --- one security at one date and the month ---------------------------------------------------
@dataclass(frozen=True)
class SecurityRecord:
    """The full outcome of one security at the decision session."""

    security_id: str
    in_universe: bool
    base_exclusion_reason: str | None
    all_failing_base_conditions: tuple[str, ...]
    base_exclusion_data_reason: DataReason | None
    price: PriceScreen | None
    dollar_volume: DollarVolumeScreen | None
    failing_reasons: tuple[str, ...]
    primary_reason: str | None
    eligible: bool
    financial_class: str | None
    accounting_recipes_status: str | None
    accounting_recipes_reason: str | None
    type_basis: str | None = None  # D62


@dataclass(frozen=True)
class MonthUniverse:
    """Counts and records of one decision date (all sequences sorted by security id)."""

    decision_date: date
    window_first_session: date
    universe_count: int
    eligible_count: int
    excluded_count: int
    fraction_excluded: Fraction | None
    primary_reason_breakdown: Mapping[str, int]
    incidence_by_reason: Mapping[str, int]
    base_exclusions_by_reason: Mapping[str, int]
    base_exclusion_ids: Mapping[str, tuple[str, ...]]
    outside_universe: tuple[tuple[str, DataReason], ...]
    financial_flags_in_universe: Mapping[str, tuple[str, ...]]
    financial_flags_in_eligible: Mapping[str, tuple[str, ...]]
    eligible_ids: tuple[str, ...]
    excluded: tuple[tuple[str, str, tuple[str, ...]], ...]
    records: tuple[SecurityRecord, ...]
    #: D62: members of ``U`` by classification basis (``state_of_incorporation`` or
    #: ``business_address_fallback``); a member with no recorded basis is counted under ``none``.
    type_basis_in_universe: Mapping[str, int] = field(default_factory=dict)


def _validate_input(item: SecurityMonthInput) -> None:
    if not item.security_id:
        raise UniverseInputError("security_id must be a non-empty string")
    if item.type_exclusion is not None and item.type_exclusion not in TYPE_EXCLUSION_CODES:
        raise UniverseInputError(f"{item.security_id}: unknown type code {item.type_exclusion!r}")
    if item.identifier_exclusion is not None and item.identifier_exclusion not in _IDENTIFIER_CODES:
        raise UniverseInputError(
            f"{item.security_id}: unknown identifier code {item.identifier_exclusion!r}"
        )
    if item.financial_class is not None and item.financial_class not in FINANCIAL_CLASSES:
        raise UniverseInputError(
            f"{item.security_id}: unknown financial class {item.financial_class!r}"
        )
    if len(item.window) != TRAILING_SESSIONS:
        raise UniverseInputError(
            f"{item.security_id}: the window must have {TRAILING_SESSIONS} entries"
        )


def _decision_quote_data_reason(
    last: SessionQuote | None, first_row_session: date | None, decision_date: date
) -> DataReason:
    """Data-level reason of a B3 failure (no usable quote on the formation session)."""
    if last is not None:
        return DataReason(last.missing_reason or MissingReason.UNKNOWN.value, last.missing_detail)
    if first_row_session is None or first_row_session > decision_date:
        return DataReason(MissingReason.PRE_LISTING.value, "no_row_on_or_before_decision_session")
    return DataReason(
        MissingReason.TERMINATED.value, "no_row_on_decision_session_after_earlier_rows"
    )


def _evaluate(
    item: SecurityMonthInput,
    decision_date: date,
    sessions: Sequence[date],
    history_start_session: date | None,
    keep_series: bool,
) -> SecurityRecord:
    last = item.window[-1]
    failing_base: list[str] = []
    if item.type_exclusion is not None:
        failing_base.append(item.type_exclusion)
    if item.identifier_exclusion is not None:
        failing_base.append(item.identifier_exclusion)
    data_reason: DataReason | None = None
    if last is None or not last.is_usable:
        failing_base.append(BASE_NO_QUOTE)
        data_reason = _decision_quote_data_reason(last, item.first_row_session, decision_date)
    if failing_base:
        return SecurityRecord(
            security_id=item.security_id,
            in_universe=False,
            base_exclusion_reason=failing_base[0],
            all_failing_base_conditions=tuple(failing_base),
            base_exclusion_data_reason=data_reason,
            price=None,
            dollar_volume=None,
            failing_reasons=(),
            primary_reason=None,
            eligible=False,
            financial_class=item.financial_class,
            accounting_recipes_status=None,
            accounting_recipes_reason=None,
            type_basis=item.type_basis,
        )
    if item.price is None:
        raise UniverseInputError(f"{item.security_id}: a member of U needs price evidence")
    price = price_screen(item.price)
    volume = dollar_volume_screen(
        item.window,
        sessions,
        first_row_session=item.first_row_session,
        history_start_session=history_start_session,
        keep_series=keep_series,
    )
    failing: list[str] = []
    if price.exclusion_code is not None:
        failing.append(price.exclusion_code)
    if volume.exclusion_code is not None:
        failing.append(volume.exclusion_code)  # window incomplete, or median below the minimum
    flag = {"bank": FLAG_BANK, "insurer": FLAG_INSURER}.get(item.financial_class or "")
    return SecurityRecord(
        security_id=item.security_id,
        in_universe=True,
        base_exclusion_reason=None,
        all_failing_base_conditions=(),
        base_exclusion_data_reason=None,
        price=price,
        dollar_volume=volume,
        failing_reasons=tuple(failing),
        primary_reason=failing[0] if failing else None,
        eligible=not failing,
        financial_class=item.financial_class,
        accounting_recipes_status="excluded" if flag else "not_flagged",
        accounting_recipes_reason=flag,
        type_basis=item.type_basis,
    )


def build_month(
    decision_date: date,
    window_sessions: Sequence[date],
    inputs: Iterable[SecurityMonthInput],
    *,
    history_start_session: date | None = None,
    keep_series: bool = True,
) -> MonthUniverse:
    """``U``, ``N``, the breakdowns and every record of one decision date.

    Raises:
        UniverseInputError: a malformed window or input, a duplicate security id.
    """
    sessions = tuple(window_sessions)
    if len(sessions) != TRAILING_SESSIONS:
        raise UniverseInputError(f"window_sessions must have {TRAILING_SESSIONS} sessions")
    if any(a >= b for a, b in pairwise(sessions)):
        raise UniverseInputError("window_sessions must be strictly ascending")
    if sessions[-1] != decision_date:
        raise UniverseInputError("the window must end at the decision session (included)")
    items = sorted(inputs, key=lambda i: i.security_id)
    for left, right in pairwise(items):
        if left.security_id == right.security_id:
            raise UniverseInputError(f"duplicate security id {left.security_id!r}")
    records: list[SecurityRecord] = []
    for item in items:
        _validate_input(item)
        records.append(_evaluate(item, decision_date, sessions, history_start_session, keep_series))

    members = [r for r in records if r.in_universe]
    eligible = [r for r in members if r.eligible]
    breakdown: dict[str, int] = {}
    incidence: dict[str, int] = {}
    for r in members:
        if r.primary_reason is not None:
            breakdown[r.primary_reason] = breakdown.get(r.primary_reason, 0) + 1
        for code in r.failing_reasons:
            incidence[code] = incidence.get(code, 0) + 1
    base_counts: dict[str, int] = {}
    base_ids: dict[str, list[str]] = {}
    outside: list[tuple[str, DataReason]] = []
    for r in records:
        if r.base_exclusion_reason is not None:
            base_counts[r.base_exclusion_reason] = base_counts.get(r.base_exclusion_reason, 0) + 1
            base_ids.setdefault(r.base_exclusion_reason, []).append(r.security_id)
            if r.base_exclusion_data_reason is not None:
                outside.append((r.security_id, r.base_exclusion_data_reason))
    basis_counts: dict[str, int] = {}
    for r in members:
        key = r.type_basis if r.type_basis is not None else "none"
        basis_counts[key] = basis_counts.get(key, 0) + 1
    u_count, n_count = len(members), len(eligible)
    excluded_count = u_count - n_count
    if sum(breakdown.values()) != excluded_count:
        raise AssertionError("the primary-reason breakdown must sum to U - N")

    def flags(rows: Sequence[SecurityRecord]) -> dict[str, tuple[str, ...]]:
        return {
            cls: tuple(r.security_id for r in rows if r.financial_class == cls)
            for cls in sorted(FINANCIAL_CLASSES)
        }

    return MonthUniverse(
        decision_date=decision_date,
        window_first_session=sessions[0],
        universe_count=u_count,
        eligible_count=n_count,
        excluded_count=excluded_count,
        fraction_excluded=Fraction(excluded_count, u_count) if u_count else None,
        primary_reason_breakdown=dict(sorted(breakdown.items())),
        incidence_by_reason=dict(sorted(incidence.items())),
        base_exclusions_by_reason=dict(sorted(base_counts.items())),
        base_exclusion_ids={k: tuple(v) for k, v in sorted(base_ids.items())},
        outside_universe=tuple(outside),
        financial_flags_in_universe=flags(members),
        financial_flags_in_eligible=flags(eligible),
        eligible_ids=tuple(r.security_id for r in eligible),
        excluded=tuple(
            (r.security_id, r.primary_reason or "", r.failing_reasons)
            for r in members
            if not r.eligible
        ),
        records=tuple(records),
        type_basis_in_universe=dict(sorted(basis_counts.items())),
    )


# --- helpers that bind the month function to the calendar and to rows ---------------------------
def decision_window(decision_date: date) -> tuple[date, ...]:
    """The 60 NYSE sessions ending at and including ``decision_date`` (W01, W02, D48).

    Raises:
        nyse.NotASessionError: ``decision_date`` is not a session.
    """
    if not nyse.is_session(decision_date):
        raise nyse.NotASessionError(f"{decision_date} is not an NYSE session")
    start = max(nyse.CALENDAR_START, decision_date - timedelta(days=130))
    window = nyse.sessions(start, decision_date)[-TRAILING_SESSIONS:]
    if len(window) != TRAILING_SESSIONS or window[-1] != decision_date:
        raise UniverseInputError("the calendar has fewer than 60 sessions before the date")
    return tuple(window)


def window_from_rows(
    rows_by_session: Mapping[date, SessionQuote], sessions: Sequence[date]
) -> tuple[SessionQuote | None, ...]:
    """The window by key lookup: rows outside ``sessions`` (later, or older) are never read."""
    return tuple(rows_by_session.get(s) for s in sessions)


def first_row_as_of(
    rows_by_session: Mapping[date, SessionQuote], decision_date: date
) -> date | None:
    """The first row date on or before ``decision_date`` (``None`` if there is none)."""
    return min((s for s in rows_by_session if s <= decision_date), default=None)


# --- the 100/20 rule on N (preview; D59 U10 applies it to the per-factor count) ------------------
@dataclass(frozen=True)
class RebalancePreview:
    """The 100-names / 20-per-leg rule evaluated on a count (WP9 P7 encoding, D32, D56)."""

    status: str  # available | unavailable
    reason_code: str | None
    details: tuple[str, ...]
    leg_size_floor_0_2_n: int


def rebalance_preview(eligible_count: int) -> RebalancePreview:
    """``available`` iff ``N >= 100`` and ``floor(0.2 N) >= 20`` ([G p.9], H13, D32).

    An unavailable rebalance reports ``reason_code unknown`` and sorted detail codes (D56 P7).
    """
    k = leg_size(eligible_count)
    details: list[str] = []
    if k < MIN_NAMES_PER_LEG:
        details.append("BELOW_MIN_LEG_NAMES")
    if eligible_count < MIN_TOTAL_NAMES:
        details.append("BELOW_MIN_TOTAL_NAMES")
    if details:
        return RebalancePreview("unavailable", MissingReason.UNKNOWN.value, tuple(details), k)
    return RebalancePreview("available", None, (), k)
