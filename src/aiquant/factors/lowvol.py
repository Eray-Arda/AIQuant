"""Low-volatility signal and diagnostic portfolio (WP10, [G p.10]).

Mandated [G p.10]: "Define vol_i,t as the sample standard deviation of daily total returns over the
trailing 252 exchange sessions ending at the formation close, multiplied by sqrt(252). Require at
least 240 valid observations, no unresolved terminal event, and a specified maximum gap. Rank the
negative of volatility, so low risk is the positive leg. Rebalance monthly and use the same
eligibility/execution rules as the diagnostic universe." [G p.9]: "Require ... 252 sessions for low
volatility"; [G p.8]: the one-period total return is ``(P_end + D)/P_start - 1`` and "Never use a
dividend-adjusted return and add the same dividend again"; [G p.7]: missing is never zero and every
missing value carries a reason code.

Approved by the user (``docs/decision_log.md``): D37 ``max_gap_sessions`` = 5 (supplied by the
CALLER from the calibration spec; there is no default here, P-L8); D38 the window holds 252 daily
returns on the 252 sessions ending at and including the formation close, so 253 closes are needed;
D61 conventions P-L2..P-L11 (``specs/wp10_conventions.md``): P-L2 gap = maximal run of consecutive
invalid return slots, edge runs included, excluded iff the longest run exceeds ``max_gap_sessions``;
P-L3 a slot is valid iff both closes are genuine (a genuine unchanged price is a valid zero return,
a stale or missing close invalidates its slot and the next, invalid slots are dropped); P-L4 stale
is an INPUT flag; P-L5 daily total return ``(P + D)/P_prev - 1`` with the dividend on the ex-date
session, split-adjusted basis; P-L6 sample variance with divisor ``n - 1`` over the ``n`` valid
returns, annualised by the constant ``sqrt(252)``; P-L7 exclusion reason ``terminated`` if the
terminal rule fires, else the reason of the earliest invalid slot, sorted detail codes; P-L8
``max_gap_sessions`` required; P-L9 an unresolved terminal event on or before the formation close
excludes; P-L10 signal ``-vol`` with the WP9 legs and encodings; P-L11 (revised for D53) ranking on
the EXACT sample variance, ties exact and broken by security id. D32, D33, D54: see
:mod:`aiquant.factors.portfolios`.

Exactness (D53, D61). Variance, eligibility, ranking key and legs are exact ``Fraction`` numbers;
float64 input is refused (``EXACT_PATH_REQUIRED``). ``vol`` is a strictly increasing function of the
variance, so ranking on ``-variance`` is ranking on ``-vol``; the float ``vol`` is derived from the
exact variance for reporting only and never decides a leg member.

No look-ahead. Only the 253 sessions of the window (the anchor and the 252 return sessions, the last
being the formation close) are ever looked up in a security's observation mapping; the mapping is
never iterated or measured, so nothing dated after the formation close is read.

Builder decisions: ``specs/wp10_design.md`` section 9. Unresolved and not guessed: U-L2, a RESOLVED
terminal event on or before the formation close raises ``UNSPECIFIED_RESOLVED_TERMINAL_EVENT``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum
from fractions import Fraction
from types import MappingProxyType
from typing import Final

from aiquant.calendar.nyse import is_session, previous_session
from aiquant.equity.returns import RAW_PRICE_BASIS, guard_against_double_counted_dividend
from aiquant.equity.returns import total_return as one_period_total_return
from aiquant.factors._numeric import require_exact
from aiquant.factors.discontinuity import DiscontinuityOutcome, validated_exclusions
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.exact import exact_from_vendor_float
from aiquant.factors.momentum import ScreenExclusion
from aiquant.factors.months import formation_session as month_end_formation_session
from aiquant.factors.months import month_label
from aiquant.factors.portfolios import (
    ExclusionRecord,
    FrozenTargets,
    PortfolioLabel,
    PreExclusionReason,
    RebalanceOutcome,
    Wp8Gate,
    form_rebalance,
    freeze_targets,
    resolve_gate,
)
from aiquant.factors.tr_index import PriceBasis, VendorVerification
from aiquant.storage.reasons import MissingReason

__all__ = [
    "ANNUALISATION_FACTOR",
    "ANNUALISATION_SESSIONS",
    "MIN_VALID_OBSERVATIONS",
    "REQUIRED_CLOSES",
    "WINDOW_RETURN_SLOTS",
    "CloseObservation",
    "GapRun",
    "LowVolDetail",
    "LowVolFormation",
    "LowVolResult",
    "LowVolStatus",
    "LowVolWindow",
    "TerminalEventRecord",
    "compute_lowvol",
    "daily_total_return",
    "discontinuity_result",
    "exact_close_observation",
    "form_lowvol_portfolio",
    "form_lowvol_portfolio_from_results",
    "lowvol_window",
    "sample_variance_exact",
]

#: Daily return slots of the window: the trailing 252 exchange sessions ending at the formation
#: close ([G p.10]; D38, P-L1).
WINDOW_RETURN_SLOTS: Final = 252
#: Closes needed: the anchor close of the session before the window plus one close per slot (D38).
REQUIRED_CLOSES: Final = WINDOW_RETURN_SLOTS + 1
#: At least 240 valid observations in the window ([G p.10], H07).
MIN_VALID_OBSERVATIONS: Final = 240
#: Sessions per year in the annualisation ([G p.10]: sqrt(252), H08).
ANNUALISATION_SESSIONS: Final = 252
#: ``sqrt(252)`` as a float; used for the reporting volatility only.
ANNUALISATION_FACTOR: Final = math.sqrt(ANNUALISATION_SESSIONS)


class LowVolStatus(StrEnum):
    """Outcome of one security at one formation date."""

    ELIGIBLE = "eligible"
    EXCLUDED = "excluded"


class LowVolDetail(StrEnum):
    """Detail codes of an exclusion (P-L7); the member order is the code-point order.

    ``PRICE_DISCONTINUITY_UNVERIFIED`` is the D79 (a) signal-stage exclusion (D81): the name was
    evaluated before the history tests and excluded for an unexplained flagged pair in its window.
    """

    BELOW_MIN_VALID_OBSERVATIONS = "BELOW_MIN_VALID_OBSERVATIONS"
    MAX_GAP_EXCEEDED = "MAX_GAP_EXCEEDED"
    PRICE_DISCONTINUITY_UNVERIFIED = "PRICE_DISCONTINUITY_UNVERIFIED"
    UNRESOLVED_TERMINAL_EVENT = "UNRESOLVED_TERMINAL_EVENT"


def _schema_error(message: str) -> FactorError:
    return FactorError(FactorErrorCode.SCHEMA_ERROR, message)


def _require_plain_date(value: object, name: str) -> None:
    """``value`` must be a ``date`` (a ``datetime`` is refused)."""
    if not isinstance(value, date) or isinstance(value, datetime):
        raise _schema_error(f"{name} must be a datetime.date, got {value!r}")


# ---------------------------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class CloseObservation:
    """The close of one security on one NYSE session, as supplied by the data layer (P-L4).

    ``close_split_adjusted`` is the split-adjusted close (exact ``Fraction``; float64 is refused,
    D53; use :func:`exact_close_observation` for vendor floats) or ``None`` for a missing close,
    which then needs a [G p.7] ``missing_reason`` (missing is never zero). ``stale = True`` flags a
    carried copy of the previous close (no trade): the data layer supplies the flag, the code never
    infers staleness from equal prices (a genuine unchanged price is a valid zero return, P-L3,
    P-L4). A stale bar needs a close and no ``missing_reason``; its value is never read.
    ``dividend_split_adjusted`` is the cash dividend per share going ex on ``session``, on the same
    split basis (P-L5); ``None`` means no dividend event.
    """

    session: date
    close_split_adjusted: Fraction | None = None
    stale: bool = False
    missing_reason: MissingReason | None = None
    dividend_split_adjusted: Fraction | None = None

    def __post_init__(self) -> None:
        _require_plain_date(self.session, "session")
        if not isinstance(self.stale, bool):
            raise _schema_error(f"{self.session}: stale must be a bool, got {self.stale!r}")
        numbers = [
            v for v in (self.close_split_adjusted, self.dividend_split_adjusted) if v is not None
        ]
        require_exact(numbers, f"observation of {self.session.isoformat()}")
        if (self.close_split_adjusted is None) == (self.missing_reason is None):
            raise _schema_error(
                f"{self.session}: exactly one of a close and a missing_reason must be given "
                "(missing is never zero and never silent, [G p.7])"
            )
        if self.missing_reason is not None and not isinstance(self.missing_reason, MissingReason):
            raise _schema_error(f"{self.session}: missing_reason must be a MissingReason")
        if self.stale and self.close_split_adjusted is None:
            raise _schema_error(f"{self.session}: a stale bar is a carried close, it needs one")
        dividend = self.dividend_split_adjusted
        if dividend is not None and dividend < 0:
            raise _schema_error(f"{self.session}: a cash dividend per share cannot be negative")


def exact_close_observation(
    session: date,
    close: float | None,
    *,
    stale: bool = False,
    missing_reason: MissingReason | None = None,
    dividend: float | None = None,
) -> CloseObservation:
    """Exact observation from vendor float64 values (D53), converted before any arithmetic.

    A non-finite close, or a non-finite dividend next to a close, makes the close missing with
    reason ``schema_error`` (nothing is zeroed). A close that is already missing keeps its own
    reason (the first cause); only a finite dividend next to it is kept.
    """
    if close is None:
        kept = dividend if dividend is not None and math.isfinite(dividend) else None
        return CloseObservation(
            session,
            None,
            False,
            missing_reason,
            None if kept is None else exact_from_vendor_float(kept),
        )
    try:
        exact_close = exact_from_vendor_float(close)
        exact_dividend = None if dividend is None else exact_from_vendor_float(dividend)
    except FactorError:
        return CloseObservation(session, None, False, MissingReason.SCHEMA_ERROR, None)
    return CloseObservation(session, exact_close, stale, missing_reason, exact_dividend)


@dataclass(frozen=True)
class TerminalEventRecord:
    """A terminal event of one security (P-L9, WP3 C12), caller-supplied.

    ``proceeds_per_share is None`` means unresolved (no documented proceeds); a ``Fraction >= 0``
    means resolved. Only ``effective_date`` decides visibility: an event with an effective date
    after the formation close is not known at that close and never changes the result.
    """

    effective_date: date
    proceeds_per_share: Fraction | None = None

    def __post_init__(self) -> None:
        _require_plain_date(self.effective_date, "terminal event effective_date")
        proceeds = self.proceeds_per_share
        if proceeds is not None:
            require_exact([proceeds], "terminal event proceeds")
            if proceeds < 0:
                raise _schema_error("terminal event proceeds per share cannot be negative")

    @property
    def resolved(self) -> bool:
        """True if proceeds are documented."""
        return self.proceeds_per_share is not None


# ---------------------------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LowVolWindow:
    """The 252 return sessions ending at the formation close and the anchor session (D38)."""

    formation_session: date
    #: ``s_(t-252)``: only its close is read (the previous close of the first slot).
    anchor_session: date
    #: ``s_(t-251) .. s_t`` ascending, the last one is the formation session; one slot each.
    return_sessions: tuple[date, ...]

    @property
    def sessions(self) -> tuple[date, ...]:
        """The 253 sessions whose closes are read: the anchor and the return sessions."""
        return (self.anchor_session, *self.return_sessions)


def lowvol_window(formation_session: date) -> LowVolWindow:
    """The window of the signal formed at the close of ``formation_session`` (P-L1, D38).

    Raises:
        FactorError: ``SCHEMA_ERROR`` if ``formation_session`` is not an NYSE session.
        CalendarBoundsError: the window leaves the NYSE calendar bounds (never extrapolated).
        TypeError: ``formation_session`` is not a ``date``.
    """
    if not is_session(formation_session):
        raise _schema_error(
            f"{formation_session.isoformat()} is not an NYSE session; the signal is formed at a "
            "session close"
        )
    chain = [formation_session]
    for _ in range(WINDOW_RETURN_SLOTS):
        chain.append(previous_session(chain[-1]))
    ordered = tuple(reversed(chain))
    return LowVolWindow(
        formation_session=formation_session,
        anchor_session=ordered[0],
        return_sessions=ordered[1:],
    )


# ---------------------------------------------------------------------------------------------
# Pure arithmetic
# ---------------------------------------------------------------------------------------------


def daily_total_return(
    prev_close_split_adjusted: Fraction,
    close_split_adjusted: Fraction,
    dividend_split_adjusted: Fraction | None = None,
) -> Fraction:
    """``(P + D)/P_prev - 1`` on one split-adjusted basis (P-L5, [G p.8]); no dividend means 0.

    Raises:
        FactorError: ``EXACT_PATH_REQUIRED`` for float64.
        TypeError: for an ``int`` or other non-``Fraction``.
        ValueError: non-positive price or negative dividend (WP3 formula checks).
    """
    dividend = Fraction(0) if dividend_split_adjusted is None else dividend_split_adjusted
    require_exact([prev_close_split_adjusted, close_split_adjusted, dividend], "daily return")
    return one_period_total_return(prev_close_split_adjusted, close_split_adjusted, dividend)


def sample_variance_exact(returns: Sequence[Fraction]) -> tuple[Fraction, Fraction, Fraction]:
    """Exact ``(mean, sum of squared deviations, sample variance)`` with divisor ``n - 1`` (P-L6).

    ``SSD = sum x^2 - (sum x)^2 / n``, which equals ``sum (x - mean)^2`` exactly (builder
    decision B6).

    Raises:
        FactorError: ``SCHEMA_ERROR`` for fewer than two returns; ``EXACT_PATH_REQUIRED`` for
            float64.
    """
    count = len(returns)
    if count < 2:
        raise _schema_error(f"a sample variance needs at least 2 returns, got {count}")
    require_exact(returns, "returns")
    total = sum(returns, Fraction(0))
    total_squares = sum((x * x for x in returns), Fraction(0))
    mean = total / count
    ssd = total_squares - total * total / count
    return mean, ssd, ssd / (count - 1)


# ---------------------------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class GapRun:
    """A maximal run of consecutive invalid return slots (P-L2), by return session."""

    first_session: date
    last_session: date
    #: Number of sessions (slots) in the run.
    length: int


@dataclass(frozen=True)
class LowVolResult:
    """Signal inputs, or the exclusion with its reason, of one security at one formation (P-L7).

    An excluded result carries no mean, variance or signal: missing is never zero ([G p.7]).
    ``variance_sample`` is the exact sample variance (divisor ``n - 1``, P-L6); the annualised
    variance ``252 x variance`` (the square of ``vol``), the exact ranking key ``signal`` and the
    float ``vol`` are derived from it on access, so they cannot disagree.
    """

    security_id: str
    formation_session: date
    anchor_session: date
    first_return_session: date
    #: The parameter the exclusion was decided with (D37 supplies 5; no default exists here).
    max_gap_sessions: int
    status: LowVolStatus
    #: ``None`` if eligible; ``terminated`` if the terminal rule fires, else the reason of the
    #: earliest invalid slot (P-L7).
    reason_code: MissingReason | None
    #: Violated tests, ascending by code point (P-L7); empty if eligible.
    details: tuple[LowVolDetail, ...]
    valid_observation_count: int
    invalid_return_count: int
    gap_runs: tuple[GapRun, ...]
    longest_gap_sessions: int
    mean_return: Fraction | None
    sum_squared_deviations: Fraction | None
    variance_sample: Fraction | None
    #: D79 (a) / D81: the discontinuity evaluation that excluded this name at the signal stage
    #: (``None`` for every other result). The history counts above still describe the window, and
    #: ``details`` still lists every violated history test (all failures stay listed, P-W4).
    discontinuity: DiscontinuityOutcome | None = None
    #: P-L7 data-level reason of the history test when it failed although another signal-stage test
    #: (D79) is the primary exclusion; ``None`` otherwise. The primary ``reason_code`` of a
    #: discontinuity exclusion is ``unknown`` (D81), so the history reason is kept here.
    history_reason_code: MissingReason | None = None

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        """Re-run every consistency check of the result (also callable on a stored result).

        Counts, gap runs, status against reason and details, the D79 (a) discontinuity fields, and
        for an eligible result the statistics: ``variance_sample = ssd / (n - 1)`` with ``ssd >= 0``
        and a mean above ``-1`` (every daily total return of a positive price is above ``-1``). The
        mean itself cannot be re-derived from the other two numbers.

        Raises:
            FactorError: ``SCHEMA_ERROR`` or ``EXACT_PATH_REQUIRED``.
        """
        self._check_counts()
        self._check_discontinuity()
        numbers = (self.mean_return, self.sum_squared_deviations, self.variance_sample)
        require_exact(
            [v for v in numbers if v is not None], f"low-vol result of {self.security_id}"
        )
        if self.status is LowVolStatus.ELIGIBLE:
            self._check_eligible(numbers)
        else:
            self._check_excluded(numbers)

    def _check_discontinuity(self) -> None:
        """D79 (a) fields: an exclusion by the discontinuity rule and nothing else claims them."""
        outcome = self.discontinuity
        reason = self.history_reason_code
        if reason is not None and not isinstance(reason, MissingReason):
            raise _schema_error(f"{self.security_id}: history_reason_code must be a MissingReason")
        if outcome is None:
            if reason is not None:
                raise _schema_error(
                    f"{self.security_id}: history_reason_code is only set with a discontinuity "
                    "exclusion (D79 (a))"
                )
            return
        if not isinstance(outcome, DiscontinuityOutcome):
            raise _schema_error(f"{self.security_id}: discontinuity must be a DiscontinuityOutcome")
        if self.status is not LowVolStatus.EXCLUDED:
            raise _schema_error(f"{self.security_id}: a discontinuity outcome excludes the name")
        if self.reason_code is not MissingReason.UNKNOWN:
            raise _schema_error(
                f"{self.security_id}: the reason code of a D79 (a) exclusion is unknown (D81), got "
                f"{self.reason_code!r}"
            )
        if LowVolDetail.PRICE_DISCONTINUITY_UNVERIFIED not in self.details:
            raise _schema_error(
                f"{self.security_id}: a D79 (a) exclusion lists PRICE_DISCONTINUITY_UNVERIFIED"
            )
        if outcome.security_id != self.security_id:
            raise _schema_error(
                f"the discontinuity outcome of {outcome.security_id!r} is stored on "
                f"{self.security_id!r}"
            )
        if not outcome.flagged:
            raise _schema_error(
                f"{self.security_id}: a name without a decisive unexplained pair is never excluded"
            )

    def _check_counts(self) -> None:
        if not isinstance(self.status, LowVolStatus):
            raise _schema_error(f"{self.security_id}: status must be a LowVolStatus")
        if self.valid_observation_count + self.invalid_return_count != WINDOW_RETURN_SLOTS:
            raise _schema_error(
                f"{self.security_id}: valid {self.valid_observation_count} + invalid "
                f"{self.invalid_return_count} must equal the {WINDOW_RETURN_SLOTS} return slots"
            )
        if sum(run.length for run in self.gap_runs) != self.invalid_return_count:
            raise _schema_error(f"{self.security_id}: gap runs must cover the invalid slots")
        longest = max((run.length for run in self.gap_runs), default=0)
        if longest != self.longest_gap_sessions:
            raise _schema_error(f"{self.security_id}: longest_gap_sessions disagrees with the runs")

    def _check_eligible(self, numbers: tuple[Fraction | None, ...]) -> None:
        mean, ssd, variance = numbers
        if self.reason_code is not None or self.details:
            raise _schema_error(f"{self.security_id}: an eligible result has no reason or detail")
        if mean is None or ssd is None or variance is None:
            raise _schema_error(f"{self.security_id}: an eligible result needs its statistics")
        if (
            self.valid_observation_count < MIN_VALID_OBSERVATIONS
            or self.longest_gap_sessions > self.max_gap_sessions
        ):
            raise _schema_error(
                f"{self.security_id}: an eligible result needs at least {MIN_VALID_OBSERVATIONS} "
                "valid observations and a longest gap within max_gap_sessions"
            )
        if ssd < 0 or variance != ssd / (self.valid_observation_count - 1):
            raise _schema_error(
                f"{self.security_id}: variance_sample must be ssd/(n-1) with ssd not negative"
            )
        if mean <= -1:
            raise _schema_error(
                f"{self.security_id}: the mean of daily total returns of positive prices > -1"
            )

    def _check_excluded(self, numbers: tuple[Fraction | None, ...]) -> None:
        if not isinstance(self.reason_code, MissingReason):
            raise _schema_error(f"{self.security_id}: an excluded result needs a [G p.7] reason")
        ordered = tuple(sorted(set(self.details), key=lambda d: d.value))
        if not self.details or ordered != self.details:
            raise _schema_error(
                f"{self.security_id}: details must be a non-empty, duplicate-free, sorted tuple "
                "of LowVolDetail codes"
            )
        if any(v is not None for v in numbers):
            raise _schema_error(
                f"{self.security_id}: an excluded result has no statistics (missing is never zero)"
            )

    @property
    def eligible(self) -> bool:
        """True if the security has a valid signal at this formation date."""
        return self.status is LowVolStatus.ELIGIBLE

    @property
    def variance_annualised(self) -> Fraction | None:
        """``252 x variance_sample``, the exact square of ``vol`` (P-L6); ``None`` if excluded."""
        if self.variance_sample is None:
            return None
        return ANNUALISATION_SESSIONS * self.variance_sample

    @property
    def signal(self) -> Fraction | None:
        """The exact ranking key ``-variance_sample`` (P-L10, P-L11 revised); ``None`` if excluded.

        ``vol`` is a strictly increasing function of the variance, so the order of ``-variance``
        is the order of ``-vol``: the lowest-risk names come first (the long leg).
        """
        if self.variance_sample is None:
            return None
        return -self.variance_sample

    @property
    def vol_annualised_float(self) -> float | None:
        """``sqrt(variance) x sqrt(252)`` as a float, for reporting only (never ranks)."""
        if self.variance_sample is None:
            return None
        return math.sqrt(float(self.variance_sample)) * ANNUALISATION_FACTOR


# ---------------------------------------------------------------------------------------------
# One security
# ---------------------------------------------------------------------------------------------

#: One close of the window: its value, or the reason it is invalid; plus the dividend (0 if none).
_Bar = tuple[Fraction | MissingReason, Fraction]


def _validated_max_gap(max_gap_sessions: int | None) -> int:
    """P-L8: required; ``None`` is rejected; otherwise an ``int >= 0``."""
    if max_gap_sessions is None:
        raise FactorError(
            FactorErrorCode.MAX_GAP_SESSIONS_NOT_SPECIFIED,
            "max_gap_sessions has no default (P-L8, [G p.10] 'a specified maximum gap'); the "
            "caller supplies the frozen spec value (D37)",
        )
    if (
        isinstance(max_gap_sessions, bool)
        or not isinstance(max_gap_sessions, int)
        or max_gap_sessions < 0
    ):
        raise _schema_error(
            f"max_gap_sessions must be an int >= 0 (sessions), got {max_gap_sessions!r}"
        )
    return max_gap_sessions


def _require_price_basis_type(price_basis: PriceBasis) -> None:
    if not isinstance(price_basis, PriceBasis):
        raise FactorError(
            FactorErrorCode.UNSUPPORTED_PRICE_BASIS,
            f"price_basis must be a PriceBasis member, got {price_basis!r}; a free string is "
            "never accepted",
        )


def _check_supported_basis(
    security_id: str, price_basis: PriceBasis, vendor_verification: VendorVerification | None
) -> None:
    """After the dividend guard: only split-adjusted or a verified vendor series are usable."""
    if price_basis is PriceBasis.VENDOR_TOTAL_RETURN:
        if not isinstance(vendor_verification, VendorVerification):
            raise FactorError(
                FactorErrorCode.UNVERIFIED_VENDOR_SERIES,
                f"{security_id}: a vendor total-return series is accepted only with a "
                f"VendorVerification (evidence reference, [G p.8]), got {vendor_verification!r}",
            )
    elif price_basis is not PriceBasis.SPLIT_ADJUSTED:
        raise FactorError(
            FactorErrorCode.UNSUPPORTED_PRICE_BASIS,
            f"{security_id}: price basis {price_basis.value!r} is not supported; use "
            f"{PriceBasis.SPLIT_ADJUSTED.value!r} (with explicit dividends) or "
            f"{PriceBasis.VENDOR_TOTAL_RETURN.value!r}",
        )


def _lookup(
    observations: Mapping[date, CloseObservation], session: date, security_id: str
) -> CloseObservation | None:
    """The observation of one WINDOW session (the only lookups ever made)."""
    observation = observations.get(session)
    if observation is None:
        return None
    if not isinstance(observation, CloseObservation):
        raise _schema_error(f"{security_id} {session}: expected a CloseObservation")
    if observation.session != session:
        raise _schema_error(
            f"{security_id}: the observation stored under {session.isoformat()} is for "
            f"{observation.session.isoformat()}"
        )
    return observation


def _bar(observation: CloseObservation | None) -> _Bar:
    """Classify one close (P-L3): a valid close, or the reason it is invalid."""
    if observation is None:
        return MissingReason.UNKNOWN, Fraction(0)  # absent from the data: B1
    dividend = observation.dividend_split_adjusted
    used_dividend = Fraction(0) if dividend is None else dividend
    if observation.stale:
        return MissingReason.NO_TRADE, used_dividend
    if observation.missing_reason is not None:
        return observation.missing_reason, used_dividend
    close = observation.close_split_adjusted
    if close is None or close <= 0:  # None is excluded by the constructor; B2 for non-positive
        return MissingReason.SCHEMA_ERROR, used_dividend
    return close, used_dividend


def _gap_runs(slot_sessions: Sequence[date], slot_valid: Sequence[bool]) -> tuple[GapRun, ...]:
    """Maximal runs of consecutive invalid slots (P-L2); edge runs count."""
    runs: list[GapRun] = []
    start: int | None = None
    for index, valid in enumerate(slot_valid):
        if not valid and start is None:
            start = index
        elif valid and start is not None:
            runs.append(GapRun(slot_sessions[start], slot_sessions[index - 1], index - start))
            start = None
    if start is not None:
        last = len(slot_valid) - 1
        runs.append(GapRun(slot_sessions[start], slot_sessions[last], last - start + 1))
    return tuple(runs)


def _terminal_state(
    security_id: str, events: Sequence[TerminalEventRecord], formation_session: date
) -> bool:
    """True iff an UNRESOLVED terminal event is effective on or before the formation close (P-L9).

    Raises:
        FactorError: ``UNSPECIFIED_RESOLVED_TERMINAL_EVENT`` for a resolved event on or before the
            formation close when no unresolved one already excludes the name (U-L2 is undecided).
    """
    for event in events:
        if not isinstance(event, TerminalEventRecord):
            raise _schema_error(f"{security_id}: terminal_events must be TerminalEventRecord")
    visible = [e for e in events if e.effective_date <= formation_session]
    if any(not e.resolved for e in visible):
        return True
    if any(e.resolved for e in visible):
        raise FactorError(
            FactorErrorCode.UNSPECIFIED_RESOLVED_TERMINAL_EVENT,
            f"{security_id} has a RESOLVED terminal event on or before the formation close "
            f"{formation_session.isoformat()}: [G p.10] says 'no unresolved terminal event' and "
            "nothing decides what a resolved one does to eligibility (U-L2); no value is produced "
            "by an unapproved rule",
        )
    return False


def _compute(
    security_id: str,
    observations: Mapping[date, CloseObservation],
    window: LowVolWindow,
    *,
    max_gap_sessions: int,
    price_basis: PriceBasis,
    vendor_verification: VendorVerification | None,
    terminal_events: Sequence[TerminalEventRecord],
) -> LowVolResult:
    """The result of one security on a precomputed window (no argument validation of the window)."""
    terminal_fires = _terminal_state(security_id, terminal_events, window.formation_session)
    sessions = window.sessions
    observed = [_lookup(observations, session, security_id) for session in sessions]
    bars = [_bar(observation) for observation in observed]
    # every looked-up session counts, the anchor too: an explicit dividend next to an adjusted
    # series is evidence of a mixed basis even where no slot uses it (B7)
    has_explicit_dividend = any(
        observation is not None and observation.dividend_split_adjusted is not None
        for observation in observed
    )
    guard_basis = RAW_PRICE_BASIS if price_basis is PriceBasis.SPLIT_ADJUSTED else price_basis.value
    guard_against_double_counted_dividend(security_id, guard_basis, has_explicit_dividend)
    _check_supported_basis(security_id, price_basis, vendor_verification)

    returns: list[Fraction] = []
    slot_valid: list[bool] = []
    invalid_reasons: list[MissingReason] = []
    for index in range(1, REQUIRED_CLOSES):
        previous_close, _ = bars[index - 1]
        close, dividend = bars[index]
        if isinstance(previous_close, MissingReason):
            slot_valid.append(False)
            invalid_reasons.append(previous_close)  # the earlier invalid close names the reason
        elif isinstance(close, MissingReason):
            slot_valid.append(False)
            invalid_reasons.append(close)
        else:
            slot_valid.append(True)
            returns.append(one_period_total_return(previous_close, close, dividend))
    runs = _gap_runs(window.return_sessions, slot_valid)
    longest = max((run.length for run in runs), default=0)

    details: list[LowVolDetail] = []
    if len(returns) < MIN_VALID_OBSERVATIONS:
        details.append(LowVolDetail.BELOW_MIN_VALID_OBSERVATIONS)
    if longest > max_gap_sessions:
        details.append(LowVolDetail.MAX_GAP_EXCEEDED)
    if terminal_fires:
        details.append(LowVolDetail.UNRESOLVED_TERMINAL_EVENT)
    excluded = bool(details)
    reason: MissingReason | None = None
    mean: Fraction | None = None
    ssd: Fraction | None = None
    variance: Fraction | None = None
    if excluded:
        # the terminal rule has precedence, else the earliest invalid slot names the reason (P-L7);
        # an exclusion by count or gap implies at least one invalid slot
        reason = MissingReason.TERMINATED if terminal_fires else invalid_reasons[0]
    else:
        mean, ssd, variance = sample_variance_exact(returns)
    return LowVolResult(
        security_id=security_id,
        formation_session=window.formation_session,
        anchor_session=window.anchor_session,
        first_return_session=window.return_sessions[0],
        max_gap_sessions=max_gap_sessions,
        status=LowVolStatus.EXCLUDED if excluded else LowVolStatus.ELIGIBLE,
        reason_code=reason,
        details=tuple(sorted(details, key=lambda d: d.value)),
        valid_observation_count=len(returns),
        invalid_return_count=len(invalid_reasons),
        gap_runs=runs,
        longest_gap_sessions=longest,
        mean_return=mean,
        sum_squared_deviations=ssd,
        variance_sample=variance,
    )


def compute_lowvol(
    security_id: str,
    observations: Mapping[date, CloseObservation],
    formation_session: date,
    *,
    max_gap_sessions: int | None,
    price_basis: PriceBasis,
    terminal_events: Sequence[TerminalEventRecord] = (),
    vendor_verification: VendorVerification | None = None,
) -> LowVolResult:
    """Low-volatility inputs of one security for the portfolio formed at the close of a session.

    Reads only the 253 closes of the window (the anchor and the 252 sessions ending at and
    including ``formation_session``), by exact date lookup; nothing later is read (no forward-vol
    leakage). Slots, validity, gaps, the 240-observation rule, the terminal rule, the reason and the
    exact sample variance follow ``specs/wp10_design.md`` section 4.

    Args:
        security_id: Stable security id.
        observations: Session -> :class:`CloseObservation`; an absent window session is a missing
            close with reason ``unknown`` (B1). The mapping is never iterated.
        formation_session: The formation close (an NYSE session).
        max_gap_sessions: REQUIRED (P-L8, D37: the caller passes the frozen spec value, 5);
            ``None`` raises ``MAX_GAP_SESSIONS_NOT_SPECIFIED``.
        price_basis: ``SPLIT_ADJUSTED`` (explicit dividends added) or ``VENDOR_TOTAL_RETURN``
            (verified vendor series used alone); a dividend next to any other basis is rejected
            (``DOUBLE_COUNTED_DIVIDEND``, [G p.8]).
        terminal_events: Terminal events of this security (P-L9); only those effective on or
            before the formation close matter.
        vendor_verification: Required for ``VENDOR_TOTAL_RETURN``.

    Raises:
        DoubleCountedDividendError: a non-split-adjusted basis together with an explicit dividend.
        FactorError: ``MAX_GAP_SESSIONS_NOT_SPECIFIED``, ``UNSUPPORTED_PRICE_BASIS``,
            ``UNVERIFIED_VENDOR_SERIES``, ``UNSPECIFIED_RESOLVED_TERMINAL_EVENT``,
            ``EXACT_PATH_REQUIRED`` or ``SCHEMA_ERROR``.
        CalendarBoundsError: the window leaves the NYSE calendar bounds.
    """
    gap = _validated_max_gap(max_gap_sessions)
    _require_price_basis_type(price_basis)
    if not isinstance(security_id, str) or not security_id:
        raise _schema_error(f"security ids must be non-empty strings: {security_id!r}")
    return _compute(
        security_id,
        observations,
        lowvol_window(formation_session),
        max_gap_sessions=gap,
        price_basis=price_basis,
        vendor_verification=vendor_verification,
        terminal_events=terminal_events,
    )


# ---------------------------------------------------------------------------------------------
# The portfolio
# ---------------------------------------------------------------------------------------------


def _validated_universe_ids(universe_ids: Iterable[str]) -> list[str]:
    """The universe ids as a list: unique, non-empty strings (a generator is consumed once)."""
    ids = list(universe_ids)
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise _schema_error("universe ids must be unique non-empty strings")
    return ids


@dataclass(frozen=True)
class LowVolFormation:
    """One exact formation: results, exclusions, counts and the rebalance (legs and weights).

    Counts (D54, D59 U10): ``universe_count`` = U (the WP8 base universe), ``post_screen_count`` =
    U minus the WP8 screen failures, ``eligible_count`` = N (valid signal and survived the screens:
    the names ranked), ``fraction_excluded = (U - N)/U``.
    """

    formation_month: int
    #: The formation date: close of the last NYSE session of month t-1 ([G p.8], M01).
    formation_session: date
    holding_month: int
    max_gap_sessions: int
    #: Results of the names that passed the WP8 gate (screened names have none), ascending id.
    results: tuple[LowVolResult, ...]
    #: WP8 screen failures injected before ranking, ascending by id (D54).
    screen_exclusions: tuple[ScreenExclusion, ...]
    rebalance: RebalanceOutcome

    @property
    def eligible_count(self) -> int:
        """N: names with a valid signal that passed the WP8 screens ([G p.9]: published monthly)."""
        return self.rebalance.eligible_count

    @property
    def post_screen_count(self) -> int:
        """U minus the WP8 screen failures (the first count of D59 U10)."""
        return self.rebalance.post_screen_count

    @property
    def universe_count(self) -> int:
        """U: the WP8 base universe at the formation date (P8 denominator as revised by D54)."""
        return self.rebalance.universe_count

    @property
    def fraction_excluded(self) -> Fraction | None:
        """``(U - N)/U`` ([G p.9], P8 as revised by D54): screen and low-vol exclusions."""
        return self.rebalance.fraction_excluded

    @property
    def wp8_screens_applied(self) -> bool:
        """False only for a ``synthetic=True`` formation (D54): publish it."""
        return self.rebalance.wp8_screens_applied

    @property
    def calibration_spec_sha256(self) -> str | None:
        """The calibration spec SHA-256 recorded by the gate (D66, review m5); ``None`` without."""
        return self.rebalance.calibration_spec_sha256

    @property
    def signal_exclusions(self) -> tuple[LowVolResult, ...]:
        """Names that passed the screens but have no valid signal (P-L7), with their reasons."""
        return tuple(r for r in self.results if not r.eligible)

    @property
    def exclusions(self) -> tuple[LowVolResult | ScreenExclusion, ...]:
        """Every excluded name with its reason code, ascending by id: WP8 screen failures
        (:class:`ScreenExclusion`) and low-vol exclusions (:class:`LowVolResult`)."""
        merged: list[LowVolResult | ScreenExclusion] = [
            *self.screen_exclusions,
            *self.signal_exclusions,
        ]
        return tuple(sorted(merged, key=lambda item: item.security_id))

    @property
    def signal_exclusions_by_reason(self) -> Mapping[MissingReason, int]:
        """Per-reason breakdown of the low-vol exclusions ([G p.7] codes, P-L7)."""
        reasons = [r.reason_code for r in self.signal_exclusions if r.reason_code is not None]
        return MappingProxyType({r: reasons.count(r) for r in MissingReason if r in reasons})

    @property
    def signal_exclusions_by_detail(self) -> Mapping[LowVolDetail, int]:
        """How many low-vol exclusions violated each test (a name can violate several)."""
        counts: dict[LowVolDetail, int] = {}
        for result in self.signal_exclusions:
            for detail in result.details:
                counts[detail] = counts.get(detail, 0) + 1
        return MappingProxyType({d: counts[d] for d in LowVolDetail if d in counts})

    @property
    def screen_exclusions_by_reason(self) -> Mapping[PreExclusionReason, int]:
        """Per-reason breakdown of the WP8 screen failures (primary reason, P-W4)."""
        return self.rebalance.screen_exclusions_by_reason

    def month_label(self) -> str:
        """``YYYY-MM`` of the holding month."""
        return month_label(self.holding_month)

    def freeze(self, label: PortfolioLabel | str, *, synthetic: bool = False) -> FrozenTargets:
        """Freeze the targets of ``label`` at this formation's own formation month.

        An unscreened formation (``synthetic=True`` at formation) is refused unless
        ``synthetic=True`` is passed here too (D54, review M1).

        Raises:
            FactorError: ``REBALANCE_UNAVAILABLE`` (P7, U1), ``UNKNOWN_PORTFOLIO_LABEL``,
                ``WP8_GATE_REQUIRED``.
        """
        return freeze_targets(
            self.rebalance, formation_month=self.formation_month, label=label, synthetic=synthetic
        )


def _split_universe(
    universe_ids: Iterable[str], gate: Wp8Gate | None, synthetic: bool, session: date
) -> tuple[list[str], Wp8Gate | None, dict[str, ExclusionRecord], list[str]]:
    """``(U ids, resolved gate, screen failures by id, unscreened ids ascending)`` (D54).

    A gate must have been evaluated at ``session`` and for exactly this universe.
    """
    ids = _validated_universe_ids(universe_ids)
    resolved = resolve_gate(gate, synthetic=synthetic)
    records: dict[str, ExclusionRecord] = {}
    if resolved is not None:
        resolved.require_decision_date(session)
        resolved.require_universe(ids)
        records = dict(resolved.pre_exclusions)
    return ids, resolved, records, sorted(name for name in ids if name not in records)


def _recheck_result(result: LowVolResult, window: LowVolWindow, gap: int) -> None:
    """Re-validate a precomputed result against this formation (review m3).

    The result must have been formed at this session on exactly this window (anchor and first
    return session equal ``lowvol_window(session)``), with this ``max_gap_sessions``, and its
    own statistics must still be consistent (:meth:`LowVolResult.validate`).
    """
    if result.formation_session != window.formation_session or result.max_gap_sessions != gap:
        raise _schema_error(
            f"{result.security_id}: the result was formed at {result.formation_session} with "
            f"max_gap_sessions {result.max_gap_sessions}, this formation is "
            f"{window.formation_session} / {gap}"
        )
    if (
        result.anchor_session != window.anchor_session
        or result.first_return_session != window.return_sessions[0]
    ):
        raise _schema_error(
            f"{result.security_id}: the result's window (anchor {result.anchor_session}, first "
            f"return session {result.first_return_session}) is not the window of "
            f"{window.formation_session} (anchor {window.anchor_session}, first return session "
            f"{window.return_sessions[0]}), D38"
        )
    result.validate()


def discontinuity_result(result: LowVolResult, outcome: DiscontinuityOutcome) -> LowVolResult:
    """The D79 (a) exclusion form of one computed history result (D81).

    The primary code is the discontinuity (evaluated before the history tests): status excluded,
    reason ``unknown``, ``PRICE_DISCONTINUITY_UNVERIFIED`` added to the violated-test codes (the
    history tests stay listed, P-W4), no statistics (missing is never zero) and the history's
    data-level reason kept in ``history_reason_code``.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for a result that already carries a discontinuity outcome.
    """
    if result.discontinuity is not None:
        raise _schema_error(
            f"{result.security_id}: the result already carries a discontinuity exclusion"
        )
    details = tuple(
        sorted(
            {*result.details, LowVolDetail.PRICE_DISCONTINUITY_UNVERIFIED},
            key=lambda detail: detail.value,
        )
    )
    return replace(
        result,
        status=LowVolStatus.EXCLUDED,
        reason_code=MissingReason.UNKNOWN,
        details=details,
        history_reason_code=result.reason_code,
        discontinuity=outcome,
        mean_return=None,
        sum_squared_deviations=None,
        variance_sample=None,
    )


def form_lowvol_portfolio_from_results(
    results: Iterable[LowVolResult],
    universe_ids: Iterable[str],
    formation_month: int,
    *,
    max_gap_sessions: int | None,
    gate: Wp8Gate | None = None,
    synthetic: bool = False,
    discontinuity: Mapping[str, DiscontinuityOutcome] | None = None,
) -> LowVolFormation:
    """Rebalance from precomputed :class:`LowVolResult` s (one per unscreened universe id).

    Exact and gated like :func:`form_lowvol_portfolio` (D53, D54): the ranking key is the exact
    ``-variance_sample`` of the eligible results, so the global order of D33 is variance ascending
    with ties by id ascending; legs of ``floor(0.2 N)``; the 100/20 minimum applies to ``N``.
    Strict (B9): every unscreened universe id needs exactly one result with the formation session
    and ``max_gap_sessions`` of this call; results for screened ids or ids outside ``U`` raise.
    Review m3: every result is re-checked against ``lowvol_window(formation session)`` (anchor and
    first return session) and for statistic consistency before it is ranked.
    D79 (a) / D81: ``discontinuity`` holds the :class:`DiscontinuityOutcome` of every unscreened
    name the price-discontinuity rule flagged. The result of such a name is replaced by
    :func:`discontinuity_result` (excluded at the signal stage before the history tests, reason
    ``unknown``, detail ``PRICE_DISCONTINUITY_UNVERIFIED``, history tests still listed); a
    pre-excluded (WP8) name is never evaluated.

    Raises:
        FactorError: ``SCHEMA_ERROR`` (months, ids, inconsistent or missing results, a result of
            another window, discontinuity exclusions), ``MAX_GAP_SESSIONS_NOT_SPECIFIED``,
            ``WP8_GATE_REQUIRED``, ``WP8_GATE_DATE_MISMATCH``, ``WP8_GATE_UNIVERSE_MISMATCH``; see
            :func:`aiquant.factors.portfolios.form_rebalance`.
        CalendarBoundsError: the formation month is outside the NYSE calendar bounds.
    """
    gap = _validated_max_gap(max_gap_sessions)
    session = month_end_formation_session(formation_month)
    ids, resolved, records, unscreened = _split_universe(universe_ids, gate, synthetic, session)
    excluded = validated_exclusions(discontinuity, unscreened)
    by_id: dict[str, LowVolResult] = {}
    for result in results:
        if not isinstance(result, LowVolResult):
            raise _schema_error(f"results must be LowVolResult, got {result!r}")
        if result.security_id in by_id:
            raise _schema_error(f"duplicate result for {result.security_id}")
        by_id[result.security_id] = result
    stray = sorted(set(by_id) - set(unscreened))
    absent = sorted(set(unscreened) - set(by_id))
    if stray or absent:
        raise _schema_error(
            f"results must cover exactly the unscreened universe ids; results without a place "
            f"(outside U or screened): {stray}; ids without a result: {absent}"
        )
    window = lowvol_window(session)
    for result in by_id.values():
        _recheck_result(result, window, gap)
    ordered = tuple(
        discontinuity_result(by_id[name], excluded[name]) if name in excluded else by_id[name]
        for name in unscreened
    )
    eligible: dict[str, Fraction] = {}
    for item in ordered:
        if item.signal is not None:
            eligible[item.security_id] = item.signal
    rebalance = form_rebalance(
        eligible,
        universe_count=len(ids),
        gate=resolved,
        synthetic=synthetic,
        formation_session=session,
    )
    return LowVolFormation(
        formation_month=formation_month,
        formation_session=session,
        holding_month=formation_month + 1,
        max_gap_sessions=gap,
        results=ordered,
        screen_exclusions=tuple(ScreenExclusion(name, records[name]) for name in sorted(records)),
        rebalance=rebalance,
    )


def form_lowvol_portfolio(
    observations_by_id: Mapping[str, Mapping[date, CloseObservation]],
    universe_ids: Iterable[str],
    formation_month: int,
    *,
    max_gap_sessions: int | None,
    price_basis: PriceBasis,
    gate: Wp8Gate | None = None,
    synthetic: bool = False,
    terminal_events_by_id: Mapping[str, Sequence[TerminalEventRecord]] | None = None,
    vendor_verification: VendorVerification | None = None,
) -> LowVolFormation:
    """Signals, ranking, legs and weights for the portfolio held in ``formation_month + 1``.

    The production entry point. It is exact and gated (mirrors ``form_momentum_portfolio``):

    * D53: closes are exact ``Fraction`` (:class:`CloseObservation` refuses float64), so variance,
      eligibility, ranking and legs are exact.
    * D54 (review M1): ``universe_ids`` is ``U``, the WP8 base universe at the formation date.
      ``gate`` is the MANDATORY :class:`~aiquant.factors.portfolios.Wp8Gate`: its decision date
      must equal the formation session and its universe must be ``universe_ids``; its screen
      failures count in ``U``, are never ranked (and never read) and raise ``fraction_excluded``;
      its calibration spec hash is recorded on the result (``calibration_spec_sha256``, review
      m5). ``{}`` is not a gate. The ONLY other way is ``synthetic=True`` (synthetic tests and
      fixtures; recorded in ``rebalance.wp8_screens_applied``).
    * The 100/20 minimum and ``floor(0.2 N)`` apply to the per-factor eligible count ``N`` (the
      names ranked, D59 U10).
    * P-L8: ``max_gap_sessions`` is required (D37 supplies 5; no default). The runner reads it from
      the frozen calibration spec (review m5); this function never assumes a value.

    The formation date is the last NYSE session of ``formation_month``; no information after it is
    read. The sample is never filled with other names ([G p.9]). An id of ``U`` without
    observations is excluded with reason ``unknown`` (B1); observations of ids outside ``U`` and
    terminal-event lists of screened or outside ids are ignored.

    Raises:
        CalendarBoundsError: the formation month is outside the NYSE calendar bounds.
        FactorError: ``MAX_GAP_SESSIONS_NOT_SPECIFIED``, ``WP8_GATE_REQUIRED``,
            ``WP8_GATE_DATE_MISMATCH``, ``WP8_GATE_UNIVERSE_MISMATCH``, ``SCHEMA_ERROR``,
            ``UNSUPPORTED_PRICE_BASIS``, ``UNVERIFIED_VENDOR_SERIES``,
            ``UNSPECIFIED_RESOLVED_TERMINAL_EVENT``; see :func:`compute_lowvol` and
            :func:`aiquant.factors.portfolios.form_rebalance`.
        DoubleCountedDividendError: a non-split-adjusted basis with an explicit dividend.
    """
    gap = _validated_max_gap(max_gap_sessions)
    _require_price_basis_type(price_basis)
    session = month_end_formation_session(formation_month)
    ids, resolved, _records, unscreened = _split_universe(universe_ids, gate, synthetic, session)
    window = lowvol_window(session)
    no_observations: Mapping[date, CloseObservation] = {}
    no_events: Sequence[TerminalEventRecord] = ()
    events = terminal_events_by_id or {}
    results = [
        _compute(
            name,
            observations_by_id.get(name, no_observations),
            window,
            max_gap_sessions=gap,
            price_basis=price_basis,
            vendor_verification=vendor_verification,
            terminal_events=events.get(name, no_events),
        )
        for name in unscreened
    ]
    return form_lowvol_portfolio_from_results(
        results,
        universe_ids=ids,
        formation_month=formation_month,
        max_gap_sessions=gap,
        gate=resolved,
        synthetic=synthetic,
    )
