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

Approved too (D56): P6 the exclusion reason is the [G p.7] code of the earliest missing required
month-end and the detail is ``MISSING_RETURN_IN_WINDOW``; P1 and P2 live in
:mod:`aiquant.factors.tr_index`; P8 (as revised by D54) and P9 in :mod:`aiquant.factors.portfolios`.
(Earlier wording of these as "PROPOSED DEFAULT" is superseded by D56.)

Review fixes (``specs/wp9_design.md`` "Review fixes (D53-D55)"): D53 the production entry point
:func:`form_momentum_portfolio` works on exact ``Fraction`` histories only (float64 is refused
with ``EXACT_PATH_REQUIRED``; convert vendor prices with :mod:`aiquant.factors.exact`), so the
identity check there is exact equality and the float identity tolerance is not reachable from it;
D54 the WP8 gate is mandatory and typed (a :class:`~aiquant.factors.portfolios.Wp8Gate` whose
decision date must equal the formation session, or the explicit ``synthetic=True``). The float64
path
(:func:`compute_signal`, :func:`compute_universe_signals` with ``identity_abs_tol``) remains for
statistics (signal distributions) and never chooses leg members.

Builder decisions (``specs/wp9_design.md`` section 9): B2 a month absent from a history is missing
with reason ``unknown``; B3 a non-positive or non-finite level is missing with reason
``schema_error``; B5 the returned signal is the product form and must agree with the TR ratio
(exactly for ``Fraction``; within a caller-supplied absolute tolerance for ``float``, statistics
path only; on disagreement :class:`SignalIdentityError` is raised and neither value is picked); B6
diagnostics never include a month after the formation month.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from enum import StrEnum
from fractions import Fraction
from functools import reduce
from types import MappingProxyType
from typing import Final, Generic

from aiquant.factors._numeric import (
    N,
    common_kind,
    is_positive_finite,
    number_kind,
    require_exact,
)
from aiquant.factors.discontinuity import DiscontinuityOutcome, validated_exclusions
from aiquant.factors.errors import FactorError, FactorErrorCode, SignalIdentityError
from aiquant.factors.months import formation_session, month_label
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
from aiquant.factors.tr_index import (
    SPLIT_ADJUSTED_BASIS,
    VENDOR_TOTAL_RETURN_BASIS,
    MissingMonth,
    MonthEndObservation,
    PriceBasis,
    VendorVerification,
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
    "PriceBasis",
    "ScreenExclusion",
    "SignalResult",
    "SignalStatus",
    "SignalWindow",
    "ValidityRule",
    "VendorVerification",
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
    """Detail code of an exclusion (P6, approved D56; formerly a proposed default).

    ``PRICE_DISCONTINUITY_UNVERIFIED`` is the D79 (a) signal-stage exclusion (D81): the name was
    evaluated before the history tests and excluded for an unexplained flagged pair in its window;
    the reason code is ``unknown`` (the code is not in the [G p.7] vocabulary, so it is carried as
    the detail, D81).
    """

    MISSING_RETURN_IN_WINDOW = "MISSING_RETURN_IN_WINDOW"
    PRICE_DISCONTINUITY_UNVERIFIED = "PRICE_DISCONTINUITY_UNVERIFIED"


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
    #: P6 (approved D56): reason of the earliest missing required month-end.
    reason: MissingReason | None
    detail: ExclusionDetail | None
    #: Missing month-ends in the required range t-13..t-2, ascending.
    missing_month_ends: tuple[MissingMonthEnd, ...]
    #: Return months k in t-12..t-2 whose return needs a missing month-end, ascending.
    invalid_return_months: tuple[int, ...]
    valid_return_count: int
    #: Missing entries of the history outside the required range, up to and including month t-1.
    missing_outside_window: tuple[MissingMonthEnd, ...]
    #: D79 (a) / D81: the discontinuity evaluation that excluded this name at the signal stage
    #: (``None`` for every other result). The history fields above still describe the history test
    #: (all failures stay listed, P-W4), while ``reason`` / ``detail`` carry the signal-stage
    #: exclusion that D81 evaluates first.
    discontinuity: DiscontinuityOutcome | None = None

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


def _validated_tolerance(identity_abs_tol: float | None) -> float | None:
    """The identity tolerance must be ``None`` or a finite, non-negative ``float``.

    Validated on every call, also for ``Fraction`` inputs (which ignore it), so that a bad value is
    never silently accepted on one number type and rejected on the other.
    """
    if identity_abs_tol is None:
        return None
    if (
        isinstance(identity_abs_tol, bool)
        or not isinstance(identity_abs_tol, float)
        or not (math.isfinite(identity_abs_tol) and identity_abs_tol >= 0)
    ):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            f"identity_abs_tol must be None or a finite, non-negative float, got "
            f"{identity_abs_tol!r}",
        )
    return identity_abs_tol


def _check_identity(
    security_id: str,
    formation_month: int,
    signal: N,
    ratio: N,
    identity_abs_tol: float | None,
) -> None:
    """The product form and the TR ratio must agree; raise, never pick one ([G p.10]).

    ``Fraction`` (the exact production path, D53): exact equality, ``identity_abs_tol`` is not
    used. ``float`` (statistics path only): within the caller's absolute tolerance; a failure there
    is unreachable from :func:`form_momentum_portfolio`, which refuses float64.

    What this check can and cannot catch (review m4). On the exact path it is a TAUTOLOGY: both
    forms read the SAME window ``TR_(t-13) .. TR_(t-2)`` of one history, and ``prod (1 + r_k)`` with
    ``r_k = TR_k / TR_(k-1) - 1`` telescopes algebraically to ``TR_(t-2) / TR_(t-13)``, so the two
    can only differ through a defect in the arithmetic itself. It does NOT guard the window: a
    window shifted by one month (an off-by-one that includes t-1, lags by one month, or uses twelve
    returns) moves both forms together and the identity still holds. The correctness of the window
    is guarded by the hand fixtures' off-by-one mutation tests (``tests/fixtures/hand/wp9``,
    fixtures 01 and 05, asserted in ``tests/integration/test_wp9_fixtures.py``), which compare named
    signal values and rankings against the three wrong-window values; the identity is kept because
    [G p.10] asks for it and it catches arithmetic regressions and float drift on the statistics
    path.
    """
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
            inputs ([G p.12]: 1e-10 for small Float64 fixtures); required for float (statistics
            path), not used for ``Fraction`` (compared exactly, D53), but validated either way.

    Raises:
        SignalIdentityError: the product form and ``TR_(t-2)/TR_(t-13) - 1`` disagree.
        FactorError: ``TOLERANCE_NOT_SPECIFIED``, ``MIXED_NUMBER_TYPES`` or ``SCHEMA_ERROR``
            (also a bad ``identity_abs_tol``).
        TypeError: a level that is neither ``Fraction`` nor ``float``.
    """
    window = signal_window(formation_month)
    tolerance = _validated_tolerance(identity_abs_tol)
    levels: dict[int, N] = {}
    missing_list: list[MissingMonthEnd] = []
    for m in window.tr_months:
        entry = _classify(tr_by_month, m)
        if isinstance(entry, MissingMonth):
            missing_list.append(MissingMonthEnd(m, entry.reason))
        else:
            levels[m] = entry
    common_kind(levels.values(), f"TR history of {security_id}")
    missing = tuple(missing_list)
    missing_months = {e.month for e in missing}
    invalid_returns = tuple(
        k for k in window.return_months if k in missing_months or k - 1 in missing_months
    )
    required = set(window.tr_months)
    outside: list[MissingMonthEnd] = []
    # Allowed months only: from the first month of the history up to and including the formation
    # month (never a later one, B6), by range, and only months the history actually lists.
    for m in range(min(tr_by_month, default=formation_month + 1), formation_month + 1):
        if m in required or m not in tr_by_month:
            continue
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

    returns = [levels[k] / levels[k - 1] - 1 for k in window.return_months]
    product = reduce(lambda a, b: a * b, (1 + r for r in returns))
    signal = product - 1
    ratio = levels[window.tr_months[-1]] / levels[window.tr_months[0]] - 1
    _check_identity(security_id, formation_month, signal, ratio, tolerance)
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


def _validated_universe_ids(universe_ids: Iterable[str]) -> list[str]:
    """The universe ids as a list: unique, non-empty strings (a generator is consumed once)."""
    ids = list(universe_ids)
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR, "universe ids must be unique non-empty strings"
        )
    return ids


def compute_universe_signals(
    histories: Mapping[str, Mapping[int, N | MissingMonth]],
    universe_ids: Iterable[str],
    formation_month: int,
    *,
    identity_abs_tol: float | None = None,
) -> tuple[SignalResult[N], ...]:
    """Signal or exclusion for every security of the master at the formation date (sorted by id).

    Float64 histories are allowed here (statistics: signal distributions, with ``identity_abs_tol``)
    but their signals can never form a portfolio: :func:`form_momentum_portfolio` and the ranking
    refuse float64 (D53). Ids of the master without a history are excluded with reason ``unknown``
    (B15); histories of ids outside the master are ignored. The result does not depend on the
    iteration order of ``universe_ids`` or ``histories``.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for duplicate or empty ids, a non-int formation month (also
            for an empty universe) or a bad tolerance; see :func:`compute_signal`.
    """
    signal_window(formation_month)  # validates the month even for an empty universe
    _validated_tolerance(identity_abs_tol)
    ids = _validated_universe_ids(universe_ids)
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
class ScreenExclusion:
    """A name removed by the WP8 gate before ranking (D54), with its reason codes."""

    security_id: str
    record: ExclusionRecord

    @property
    def reason(self) -> PreExclusionReason:
        """The primary WP8 screen reason (P-W2, P-W4)."""
        return self.record.reason


@dataclass(frozen=True)
class MomentumFormation:
    """One exact formation: signals, exclusions, counts and the rebalance (legs and weights).

    Counts (D54, D59 U10): ``universe_count`` = U (the WP8 base universe), ``post_screen_count``
    = U minus the WP8 screen failures, ``eligible_count`` = N (valid signal and survived the
    screens: the names ranked), ``fraction_excluded = (U - N)/U``.
    """

    formation_month: int
    #: The formation date: close of the last NYSE session of month t-1 ([G p.8], M01).
    formation_session: date
    holding_month: int
    validity_rule: ValidityRule
    #: Signal results of the names that passed the WP8 gate (screened names have none).
    signals: tuple[SignalResult[Fraction], ...]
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
        """``(U - N)/U`` ([G p.9], P8 as revised by D54): screen and momentum-history exclusions."""
        return self.rebalance.fraction_excluded

    @property
    def wp8_screens_applied(self) -> bool:
        """False only for a ``synthetic=True`` formation (D54): publish it."""
        return self.rebalance.wp8_screens_applied

    @property
    def calibration_spec_sha256(self) -> str | None:
        """The calibration spec SHA-256 recorded by the gate (D66); ``None`` without a gate."""
        return self.rebalance.calibration_spec_sha256

    @property
    def signal_exclusions(self) -> tuple[SignalResult[Fraction], ...]:
        """Names that passed the screens but have no valid signal (D31), with their reasons."""
        return tuple(s for s in self.signals if not s.eligible)

    @property
    def exclusions(self) -> tuple[SignalResult[Fraction] | ScreenExclusion, ...]:
        """Every excluded name with its reason code, ascending by id: WP8 screen failures
        (:class:`ScreenExclusion`) and momentum-history exclusions (:class:`SignalResult`)."""
        merged: list[SignalResult[Fraction] | ScreenExclusion] = [
            *self.screen_exclusions,
            *self.signal_exclusions,
        ]
        return tuple(sorted(merged, key=_exclusion_id))

    @property
    def signal_exclusions_by_reason(self) -> Mapping[MissingReason, int]:
        """Per-reason breakdown of the momentum-history exclusions ([G p.7] codes, P6)."""
        counts: dict[MissingReason, int] = {}
        for result in self.signal_exclusions:
            if result.reason is not None:
                counts[result.reason] = counts.get(result.reason, 0) + 1
        return MappingProxyType({r: counts[r] for r in MissingReason if r in counts})

    @property
    def screen_exclusions_by_reason(self) -> Mapping[PreExclusionReason, int]:
        """Per-reason breakdown of the WP8 screen failures (primary reason, P-W4)."""
        return self.rebalance.screen_exclusions_by_reason

    def month_label(self) -> str:
        """``YYYY-MM`` of the holding month."""
        return month_label(self.holding_month)

    def freeze(self, label: PortfolioLabel | str, *, synthetic: bool = False) -> FrozenTargets:
        """Freeze the targets of ``label`` at this formation's own formation month (review MINOR 3).

        Equivalent to :func:`aiquant.factors.portfolios.freeze_targets` with
        ``formation_month=self.formation_month``; the low-level function stays for callers that
        hold only an outcome (WP10). An unscreened formation (``synthetic=True`` at formation) is
        refused unless ``synthetic=True`` is passed here too (D54, review M1).

        Raises:
            FactorError: ``REBALANCE_UNAVAILABLE`` (P7, U1), ``UNKNOWN_PORTFOLIO_LABEL``,
                ``WP8_GATE_REQUIRED``.
        """
        return freeze_targets(
            self.rebalance, formation_month=self.formation_month, label=label, synthetic=synthetic
        )


def _exclusion_id(item: SignalResult[Fraction] | ScreenExclusion) -> str:
    return item.security_id


def _require_exact_histories(
    histories: Mapping[str, Mapping[int, Fraction | MissingMonth]],
    ids: Iterable[str],
    formation_month: int,
) -> None:
    """Refuse float64 where signals are decided (D53); only information up to the formation month.

    Months after the formation month are never read (no look-ahead), so they are not scanned.
    """
    for security_id in sorted(ids):
        levels = [
            value
            for month, value in histories.get(security_id, {}).items()
            if month <= formation_month
            and value is not None
            and not isinstance(value, MissingMonth)
        ]
        require_exact(levels, f"TR history of {security_id}")


def _discontinuity_signal(
    security_id: str,
    history: Mapping[int, N | MissingMonth],
    formation_month: int,
    outcome: DiscontinuityOutcome,
) -> SignalResult[N]:
    """The D79 (a) exclusion result: the history test is still run and fully kept (P-W4).

    The primary code is the discontinuity (D81: evaluated before the history tests): reason
    ``unknown`` with detail ``PRICE_DISCONTINUITY_UNVERIFIED``; the history failure, if any, stays
    published through ``missing_month_ends`` / ``invalid_return_months`` / ``valid_return_count``.
    """
    history_result = compute_signal(security_id, history, formation_month)
    return replace(
        history_result,
        status=SignalStatus.EXCLUDED,
        signal=None,
        identity_ratio=None,
        window_returns=None,
        reason=MissingReason.UNKNOWN,
        detail=ExclusionDetail.PRICE_DISCONTINUITY_UNVERIFIED,
        discontinuity=outcome,
    )


def form_momentum_portfolio(
    histories: Mapping[str, Mapping[int, Fraction | MissingMonth]],
    universe_ids: Iterable[str],
    formation_month: int,
    *,
    gate: Wp8Gate | None = None,
    synthetic: bool = False,
    discontinuity: Mapping[str, DiscontinuityOutcome] | None = None,
) -> MomentumFormation:
    """Signals, ranking, legs and weights for the portfolio held in ``formation_month + 1``.

    The production entry point. It is exact and gated:

    * D53: ``histories`` hold exact ``Fraction`` TR levels (float64 raises ``EXACT_PATH_REQUIRED``;
      convert vendor prices with :func:`aiquant.factors.exact.exact_from_vendor_float` before
      building the TR index). Signals, eligibility, ranking and legs are exact, so the identity
      check is exact equality and there is no identity tolerance on this path.
    * D54 (review M1): ``universe_ids`` is ``U``, the WP8 base universe at the formation date.
      ``gate`` is the MANDATORY :class:`~aiquant.factors.portfolios.Wp8Gate`: its decision date
      must equal the formation session and its universe must be ``universe_ids``
      (``WP8_GATE_DATE_MISMATCH`` / ``WP8_GATE_UNIVERSE_MISMATCH``); its screen failures count in
      ``U``, appear in ``exclusions`` with their reason, are never ranked (whatever their history,
      and their histories are not read) and raise ``fraction_excluded``; its calibration spec hash
      is recorded. ``{}`` is not a gate. The ONLY other way is ``synthetic=True`` (synthetic tests
      and fixtures; recorded in ``rebalance.wp8_screens_applied``).
    * D79 (a) / D81: ``discontinuity`` holds the :class:`DiscontinuityOutcome` of every unscreened
      name the price-discontinuity rule flagged (built with
      :mod:`aiquant.factors.discontinuity`). Such a name is excluded at the signal stage BEFORE the
      history tests: no signal, reason ``unknown``, detail ``PRICE_DISCONTINUITY_UNVERIFIED``, the
      history test still run so every failure stays listed. A pre-excluded (WP8) name is never
      evaluated.
    * The 100/20 minimum applies to the per-factor eligible count N (the names ranked, D59 U10).

    The formation date is the last NYSE session of ``formation_month``; no information after it is
    read. The sample is never filled with other names ([G p.9]).

    Raises:
        CalendarBoundsError: the formation month is outside the NYSE calendar bounds.
        FactorError: ``EXACT_PATH_REQUIRED``, ``WP8_GATE_REQUIRED``, ``WP8_GATE_DATE_MISMATCH``,
            ``WP8_GATE_UNIVERSE_MISMATCH``, ``SCHEMA_ERROR`` (months, ids, discontinuity
            exclusions), ``MIXED_NUMBER_TYPES``; see :func:`compute_universe_signals` and
            :func:`aiquant.factors.portfolios.form_rebalance`.
        SignalIdentityError: the product form and the TR ratio disagree.
        TypeError: a level that is neither ``Fraction`` nor ``float``.
    """
    session = formation_session(formation_month)
    ids = _validated_universe_ids(universe_ids)
    resolved = resolve_gate(gate, synthetic=synthetic)
    records: Mapping[str, ExclusionRecord] = {}
    if resolved is not None:
        resolved.require_decision_date(session)
        resolved.require_universe(ids)
        records = resolved.pre_exclusions
    unscreened = [name for name in ids if name not in records]
    excluded = validated_exclusions(discontinuity, unscreened)
    tested = [name for name in unscreened if name not in excluded]
    _require_exact_histories(histories, unscreened, formation_month)
    signals = [
        *compute_universe_signals(histories, tested, formation_month),
        *(
            _discontinuity_signal(name, histories.get(name, {}), formation_month, excluded[name])
            for name in sorted(excluded)
        ),
    ]
    ordered = tuple(sorted(signals, key=lambda result: result.security_id))
    eligible: dict[str, Fraction] = {}
    for result in ordered:
        if result.signal is not None:
            eligible[result.security_id] = result.signal
    rebalance = form_rebalance(
        eligible,
        universe_count=len(ids),
        gate=resolved,
        synthetic=synthetic,
        formation_session=session,
    )
    return MomentumFormation(
        formation_month=formation_month,
        formation_session=session,
        holding_month=formation_month + 1,
        validity_rule=ValidityRule.ALL_11_RETURNS_VALID,
        signals=ordered,
        screen_exclusions=tuple(ScreenExclusion(name, records[name]) for name in sorted(records)),
        rebalance=rebalance,
    )
