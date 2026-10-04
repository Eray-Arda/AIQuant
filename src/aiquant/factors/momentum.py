"""Equity momentum signal: the eleven-return 2-12 month signal and its validity (WP9, [G p.10]).

Mandated [G p.10]: "Let r_i,k be a total return during calendar month k. For a portfolio held in
month t, the standard prior 2-12-month signal is the product of (1+r_i,k) for k = t-12 through t-2,
minus one. It contains eleven monthly returns and skips t-1. With month-end total-return index TR,
the equivalent ratio is TR_(t-2)/TR_(t-13) - 1. Test that identity directly to catch an off-by-one
error." Mandated [G p.8]: at the last exchange close of month m the signal is calculated from
information available at that close; the portfolio held in month t is therefore formed at the close
of the last NYSE session of month t-1 and never reads a month after it.

In this module ``formation_month`` is the ordinal of month t-1 and ``holding_month`` is t = f + 1.

Approved by the user (``docs/decision_log.md``): D31 "12 months of valid history" means all eleven
monthly total returns k = t-12..t-2 are valid; any missing month excludes the security for that
formation (missing is never zero, no bridging). D32 and D33 are implemented in ``portfolios``.

PROPOSED DEFAULTS marked here (``specs/wp9_conventions.md``, not signed off): P6 the exclusion
reason is the [G p.7] code of the earliest missing required month-end and the detail is
``MISSING_RETURN_IN_WINDOW``; P2 and P1 live in :mod:`aiquant.factors.tr_index`; P8 and P9 in
:mod:`aiquant.factors.portfolios`.

Builder decisions (``specs/wp9_design.md`` section 9): B2 a month absent from a history is missing
with reason ``unknown``; B3 a non-positive or non-finite level is missing with reason
``schema_error``; B5 the returned signal is the product form and must agree with the TR ratio
(exactly for ``Fraction``, within a caller-supplied absolute tolerance for ``float``; on
disagreement :class:`SignalIdentityError` is raised and neither value is picked); B6 diagnostics
never include a month after the formation month.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from fractions import Fraction
from functools import reduce
from typing import Final, Generic

from aiquant.factors._numeric import N, common_kind, is_positive_finite, number_kind
from aiquant.factors.errors import FactorError, FactorErrorCode, SignalIdentityError
from aiquant.factors.months import formation_session, month_label
from aiquant.factors.portfolios import RebalanceOutcome, form_rebalance
from aiquant.factors.tr_index import (
    SPLIT_ADJUSTED_BASIS,
    VENDOR_TOTAL_RETURN_BASIS,
    MissingMonth,
    MonthEndObservation,
    build_month_end_tr_index,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "RETURN_COUNT",
    "SPLIT_ADJUSTED_BASIS",
    "VENDOR_TOTAL_RETURN_BASIS",
    "ExclusionDetail",
    "MissingMonth",
    "MissingMonthEnd",
    "MomentumFormation",
    "MonthEndObservation",
    "SignalResult",
    "SignalStatus",
    "SignalWindow",
    "ValidityRule",
    "build_month_end_tr_index",
    "compute_signal",
    "compute_universe_signals",
    "form_momentum_portfolio",
    "monthly_returns",
    "signal_window",
]

#: The signal contains eleven monthly returns, k = t-12 .. t-2 ([G p.10]).
RETURN_COUNT: Final = 11
#: First return month of the window relative to t ([G p.10]: k = t-12).
FIRST_RETURN_OFFSET: Final = 12
#: Last return month of the window relative to t ([G p.10]: k = t-2; month t-1 is skipped).
LAST_RETURN_OFFSET: Final = 2


class ValidityRule(StrEnum):
    """Meaning of "12 months of valid history" ([G p.9]); only the signed-off rule exists (D31)."""

    ALL_11_RETURNS_VALID = "ALL_11_RETURNS_VALID"


class SignalStatus(StrEnum):
    """Outcome of one security at one formation date."""

    SELECTED = "selected"
    EXCLUDED = "excluded"


class ExclusionDetail(StrEnum):
    """Detail code of an exclusion (PROPOSED DEFAULT P6)."""

    MISSING_RETURN_IN_WINDOW = "MISSING_RETURN_IN_WINDOW"


@dataclass(frozen=True)
class SignalWindow:
    """The months a formation reads (all ordinals). ``skipped_month`` is read by nothing."""

    formation_month: int
    holding_month: int
    skipped_month: int
    #: Return months k = t-12 .. t-2, ascending (eleven).
    return_months: tuple[int, ...]
    #: Month-end TR months t-13 .. t-2, ascending (twelve).
    tr_months: tuple[int, ...]


def signal_window(formation_month: int) -> SignalWindow:
    """Return the window of the portfolio formed at the close of ``formation_month`` (= t-1).

    Return months ``t-12..t-2`` (eleven), required TR months ``t-13..t-2`` (twelve), skipped
    month ``t-1`` ([G p.10]).

    Raises:
        FactorError: ``SCHEMA_ERROR`` if ``formation_month`` is not an int.
    """
    if isinstance(formation_month, bool) or not isinstance(formation_month, int):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            f"formation_month must be an int month ordinal, got {formation_month!r}",
        )
    holding = formation_month + 1
    returns = tuple(
        holding - offset for offset in range(FIRST_RETURN_OFFSET, LAST_RETURN_OFFSET - 1, -1)
    )
    return SignalWindow(
        formation_month=formation_month,
        holding_month=holding,
        skipped_month=formation_month,
        return_months=returns,
        tr_months=(returns[0] - 1, *returns),
    )


@dataclass(frozen=True)
class MissingMonthEnd:
    """A missing month-end with its [G p.7] reason."""

    month: int
    reason: MissingReason


@dataclass(frozen=True)
class SignalResult(Generic[N]):
    """Signal, or the exclusion with its reason, of one security at one formation date.

    An excluded result has ``signal is None``: missing is never zero ([G p.7]).
    """

    security_id: str
    formation_month: int
    holding_month: int
    validity_rule: ValidityRule
    status: SignalStatus
    #: ``prod_(k=t-12)^(t-2) (1 + r_k) - 1`` (the definition, [G p.10]); ``None`` if excluded.
    signal: N | None
    #: ``TR_(t-2)/TR_(t-13) - 1``, computed independently; equals ``signal`` (checked).
    identity_ratio: N | None
    #: The eleven monthly returns, offset -12 first; ``None`` if excluded.
    window_returns: tuple[N, ...] | None
    #: PROPOSED DEFAULT P6: reason of the earliest missing required month-end.
    reason: MissingReason | None
    detail: ExclusionDetail | None
    #: Missing month-ends in the required range t-13..t-2, ascending.
    missing_month_ends: tuple[MissingMonthEnd, ...]
    #: Return months k in t-12..t-2 whose return needs a missing month-end, ascending.
    invalid_return_months: tuple[int, ...]
    valid_return_count: int
    #: Missing entries of the history outside the required range, up to and including month t-1.
    missing_outside_window: tuple[MissingMonthEnd, ...]

    @property
    def eligible(self) -> bool:
        """True if the security has a valid signal at this formation date."""
        return self.status is SignalStatus.SELECTED


def _classify(tr_by_month: Mapping[int, N | MissingMonth], month: int) -> N | MissingMonth:
    """The TR level of ``month``, or its missing marker.

    Absent (or ``None``) is missing with reason ``unknown`` (B2); a non-positive or non-finite
    level is missing with reason ``schema_error`` (B3).

    Raises:
        TypeError: for a value that is neither ``Fraction`` nor ``float``.
    """
    entry = tr_by_month.get(month)
    if entry is None:
        return MissingMonth(MissingReason.UNKNOWN)
    if isinstance(entry, MissingMonth):
        return entry
    number_kind(entry)
    if not is_positive_finite(entry):
        return MissingMonth(MissingReason.SCHEMA_ERROR)
    return entry


def monthly_returns(
    tr_by_month: Mapping[int, N | MissingMonth], months: Sequence[int]
) -> dict[int, N | MissingMonth]:
    """Monthly total returns ``r_k = TR_k/TR_(k-1) - 1`` for each month in ``months``.

    ``r_k`` is valid iff both ``TR_k`` and ``TR_(k-1)`` are present levels (D31 definition);
    otherwise it is the missing marker of the earlier-listed missing end, never 0 and never bridged.
    """
    result: dict[int, N | MissingMonth] = {}
    for k in months:
        current = _classify(tr_by_month, k)
        previous = _classify(tr_by_month, k - 1)
        if isinstance(previous, MissingMonth):
            result[k] = previous
        elif isinstance(current, MissingMonth):
            result[k] = current
        else:
            result[k] = current / previous - 1
    return result


def _check_identity(
    security_id: str,
    formation_month: int,
    signal: N,
    ratio: N,
    identity_abs_tol: float | None,
) -> None:
    """The product form and the TR ratio must agree; raise, never pick one ([G p.10])."""
    if number_kind(signal) == "exact":
        if signal != ratio:
            raise SignalIdentityError(security_id, formation_month, signal, ratio)
        return
    if identity_abs_tol is None:
        raise FactorError(
            FactorErrorCode.TOLERANCE_NOT_SPECIFIED,
            "float signals need an explicit identity_abs_tol (no default; [G p.12] gives 1e-10 "
            "for small Float64 fixtures only)",
        )
    if not (math.isfinite(identity_abs_tol) and identity_abs_tol >= 0):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            f"identity_abs_tol must be finite and non-negative, got {identity_abs_tol!r}",
        )
    # ``not (<= tol)`` is also true for NaN, so a degenerate float result raises too.
    if not abs(signal - ratio) <= identity_abs_tol:
        raise SignalIdentityError(security_id, formation_month, signal, ratio)


def compute_signal(
    security_id: str,
    tr_by_month: Mapping[int, N | MissingMonth],
    formation_month: int,
    *,
    identity_abs_tol: float | None = None,
) -> SignalResult[N]:
    """Momentum signal of one security for the portfolio formed at the close of ``formation_month``.

    Only months up to and including ``formation_month`` (= t-1) are read, and month t-1 itself only
    for diagnostics; the signal uses ``TR_(t-13) .. TR_(t-2)`` (D31 validity: all twelve
    month-ends, hence all eleven returns, present; otherwise excluded with the reason of the
    earliest missing month-end, P6).

    Args:
        security_id: Stable security id.
        tr_by_month: Month ordinal -> TR level or :class:`MissingMonth` (see B2, B3).
        formation_month: Ordinal of month t-1.
        identity_abs_tol: Absolute tolerance of the product-versus-ratio identity for float
            inputs ([G p.12]: 1e-10 for small Float64 fixtures); required for float, ignored for
            ``Fraction`` (compared exactly).

    Raises:
        SignalIdentityError: the product form and ``TR_(t-2)/TR_(t-13) - 1`` disagree.
        FactorError: ``TOLERANCE_NOT_SPECIFIED``, ``MIXED_NUMBER_TYPES`` or ``SCHEMA_ERROR``.
        TypeError: a level that is neither ``Fraction`` nor ``float``.
    """
    window = signal_window(formation_month)
    classified = {m: _classify(tr_by_month, m) for m in window.tr_months}
    levels = [v for v in classified.values() if not isinstance(v, MissingMonth)]
    common_kind(levels, f"TR history of {security_id}")

    missing = tuple(
        MissingMonthEnd(m, v.reason) for m, v in classified.items() if isinstance(v, MissingMonth)
    )
    invalid_returns = tuple(
        k
        for k in window.return_months
        if isinstance(classified[k], MissingMonth) or isinstance(classified[k - 1], MissingMonth)
    )
    required = set(window.tr_months)
    outside: list[MissingMonthEnd] = []
    for m in sorted(key for key in tr_by_month if key <= formation_month and key not in required):
        entry = _classify(tr_by_month, m)
        if isinstance(entry, MissingMonth):
            outside.append(MissingMonthEnd(m, entry.reason))

    if missing:
        return SignalResult(
            security_id=security_id,
            formation_month=formation_month,
            holding_month=window.holding_month,
            validity_rule=ValidityRule.ALL_11_RETURNS_VALID,
            status=SignalStatus.EXCLUDED,
            signal=None,
            identity_ratio=None,
            window_returns=None,
            reason=missing[0].reason,
            detail=ExclusionDetail.MISSING_RETURN_IN_WINDOW,
            missing_month_ends=missing,
            invalid_return_months=invalid_returns,
            valid_return_count=RETURN_COUNT - len(invalid_returns),
            missing_outside_window=tuple(outside),
        )

    returns: list[N] = []
    for k in window.return_months:
        current, previous = classified[k], classified[k - 1]
        if isinstance(current, MissingMonth) or isinstance(previous, MissingMonth):
            raise FactorError(FactorErrorCode.SCHEMA_ERROR, "internal: missing level after check")
        returns.append(current / previous - 1)
    product = reduce(lambda a, b: a * b, (1 + r for r in returns))
    signal = product - 1
    last, first = classified[window.tr_months[-1]], classified[window.tr_months[0]]
    if isinstance(last, MissingMonth) or isinstance(first, MissingMonth):
        raise FactorError(FactorErrorCode.SCHEMA_ERROR, "internal: missing level after check")
    ratio = last / first - 1
    _check_identity(security_id, formation_month, signal, ratio, identity_abs_tol)
    return SignalResult(
        security_id=security_id,
        formation_month=formation_month,
        holding_month=window.holding_month,
        validity_rule=ValidityRule.ALL_11_RETURNS_VALID,
        status=SignalStatus.SELECTED,
        signal=signal,
        identity_ratio=ratio,
        window_returns=tuple(returns),
        reason=None,
        detail=None,
        missing_month_ends=(),
        invalid_return_months=(),
        valid_return_count=RETURN_COUNT,
        missing_outside_window=tuple(outside),
    )


def compute_universe_signals(
    histories: Mapping[str, Mapping[int, N | MissingMonth]],
    universe_ids: Iterable[str],
    formation_month: int,
    *,
    identity_abs_tol: float | None = None,
) -> tuple[SignalResult[N], ...]:
    """Signal or exclusion for every security of the master at the formation date (sorted by id).

    Ids of the master without a history are excluded with reason ``unknown`` (B15); histories of
    ids outside the master are ignored. The result does not depend on the iteration order of
    ``universe_ids`` or ``histories``.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for duplicate or empty ids; see :func:`compute_signal`.
    """
    ids = list(universe_ids)
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR, "universe ids must be unique non-empty strings"
        )
    empty: Mapping[int, N | MissingMonth] = {}
    return tuple(
        compute_signal(
            security_id,
            histories.get(security_id, empty),
            formation_month,
            identity_abs_tol=identity_abs_tol,
        )
        for security_id in sorted(ids)
    )


@dataclass(frozen=True)
class MomentumFormation(Generic[N]):
    """One formation: signals, exclusions, counts and the rebalance (legs and weights)."""

    formation_month: int
    #: The formation date: close of the last NYSE session of month t-1 ([G p.8], M01).
    formation_session: date
    holding_month: int
    validity_rule: ValidityRule
    signals: tuple[SignalResult[N], ...]
    rebalance: RebalanceOutcome[N]

    @property
    def eligible_count(self) -> int:
        """Names with a valid signal ([G p.9]: published every month; B14)."""
        return self.rebalance.eligible_count

    @property
    def universe_count(self) -> int:
        """Names in the security master at the formation date (P8 denominator)."""
        return self.rebalance.universe_count

    @property
    def fraction_excluded(self) -> Fraction | None:
        """``(U - N)/U`` ([G p.9], PROPOSED DEFAULT P8)."""
        return self.rebalance.fraction_excluded

    @property
    def exclusions(self) -> tuple[SignalResult[N], ...]:
        """Excluded names with their reason codes, ascending by id."""
        return tuple(s for s in self.signals if not s.eligible)

    def month_label(self) -> str:
        """``YYYY-MM`` of the holding month."""
        return month_label(self.holding_month)


def form_momentum_portfolio(
    histories: Mapping[str, Mapping[int, N | MissingMonth]],
    universe_ids: Iterable[str],
    formation_month: int,
    *,
    identity_abs_tol: float | None = None,
) -> MomentumFormation[N]:
    """Signals, ranking, legs and weights for the portfolio held in ``formation_month + 1``.

    The formation date is the last NYSE session of ``formation_month``; no information after it
    is read. Eligible names are those with a valid signal (D31); ``U`` is the size of the master.
    The sample is never filled with other names ([G p.9]).

    Raises:
        CalendarBoundsError: the formation month is outside the NYSE calendar bounds.
        FactorError, SignalIdentityError, TypeError: see :func:`compute_universe_signals` and
            :func:`aiquant.factors.portfolios.form_rebalance`.
    """
    ids = list(universe_ids)
    signals = compute_universe_signals(
        histories, ids, formation_month, identity_abs_tol=identity_abs_tol
    )
    eligible: dict[str, N] = {}
    for result in signals:
        if result.signal is not None:
            eligible[result.security_id] = result.signal
    rebalance = form_rebalance(eligible, universe_count=len(ids))
    return MomentumFormation(
        formation_month=formation_month,
        formation_session=formation_session(formation_month),
        holding_month=formation_month + 1,
        validity_rule=ValidityRule.ALL_11_RETURNS_VALID,
        signals=signals,
        rebalance=rebalance,
    )
