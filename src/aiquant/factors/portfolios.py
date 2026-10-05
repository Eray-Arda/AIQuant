"""Diagnostic equal-weight quintile portfolios, the two portfolio labels and frozen targets (WP9).

Mandated [G p.9]: "rank eligible names by the specified signal; break ties using stable security ID.
Form bottom/top 20% portfolios using a documented integer allocation rule. Require at least 100
names total and 20 in each extreme leg; otherwise mark the rebalance unavailable. Do not fill the
sample with later-listed stocks." Equal weights first. ECONOMIC FACTOR SPREAD: unit long minus unit
short, gross exposure 2, return ``R_high - R_low``. FUNDED RESEARCH PORTFOLIO: +0.5 and -0.5 of
starting equity, gross exposure 1, return contribution ``0.5 (R_high - R_low)`` before costs.
"A security excluded at the next decision is exited under the ordinary execution convention"; the
signal is computed at the last close, targets are frozen, execution is at the next session's open
([G p.8], WP3). The measured return of that path differs slightly from the academic close-to-close
series, which is retained separately and labelled ([G p.8], P9).

Approved by the user (``docs/decision_log.md``): D32 the legs hold ``floor(0.2 N)`` names, minimum
100 names total and 20 per leg; D33 one global order by (signal descending, security id ascending,
code-point comparison), winners = first k, losers = last k; D56 P7 an unavailable rebalance is
``unavailable`` with ``reason_code unknown`` plus sorted detail codes and no legs, weights or
targets, and P9 the path labels ``ACADEMIC_CLOSE_TO_CLOSE_GROSS`` and ``NEXT_OPEN_EXECUTION``.

Review fixes (``specs/wp9_design.md`` "Review fixes (D53-D55)"):

* D53, exact decisions. Ranking, eligibility and legs are decided on exact ``Fraction`` signals.
  :func:`rank_signals` and :func:`form_rebalance` refuse float64 (``EXACT_PATH_REQUIRED``), so the
  float path cannot choose a leg member by construction. Convert vendor float64 prices with
  :func:`aiquant.factors.exact.exact_from_vendor_float` first.
* D54, the WP8 gate is mandatory. :func:`form_rebalance` needs ``pre_excluded``: either the mapping
  of WP8 screen failures ``{id: ExclusionRecord}`` (an empty mapping states "the screens were
  applied and nothing failed") or the explicit, named :data:`NO_WP8_SCREENS_SYNTHETIC_ONLY`,
  which exists only for synthetic tests and fixtures and is recorded in the outcome
  (``wp8_screens_applied``).
  Screen failures count in ``U``, are never ranked and raise ``fraction_excluded``; the 100/20
  minimum applies to the per-factor eligible count (the ranked names, D59 U10).
* D55, terminal events in the holding month. See :func:`holding_period_returns`.

Unresolved and not guessed (``specs/wp9_design.md`` section 9): U1 (what happens to carried
positions when a rebalance is unavailable: no target is emitted, :func:`freeze_targets` refuses).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum, StrEnum
from fractions import Fraction
from itertools import pairwise
from types import MappingProxyType
from typing import Final, Generic

from aiquant.engine.scenario import Target
from aiquant.factors._numeric import (
    N,
    common_kind,
    is_finite,
    is_positive_finite,
    require_exact,
    sum_values,
)
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.months import formation_session
from aiquant.factors.tr_index import MissingMonth
from aiquant.storage.reasons import MissingReason

__all__ = [
    "FUNDED_LEG_WEIGHT",
    "LEG_FRACTION_DENOMINATOR",
    "MIN_NAMES_PER_LEG",
    "MIN_TOTAL_NAMES",
    "NO_WP8_SCREENS_SYNTHETIC_ONLY",
    "TERMINAL_RECOVERY_FRACTIONS",
    "ExclusionRecord",
    "FrozenTargets",
    "HoldingPeriodReturns",
    "LegName",
    "LegReturns",
    "PortfolioLabel",
    "PortfolioWeights",
    "PreExclusionReason",
    "RankedName",
    "RebalanceOutcome",
    "RebalanceStatus",
    "ReturnPath",
    "TerminalEvent",
    "TerminalExposure",
    "TerminalScenario",
    "UnavailableDetail",
    "Wp8ScreensNotApplied",
    "form_rebalance",
    "freeze_targets",
    "holding_period_returns",
    "leg_size",
    "rank_signals",
    "resolve_pre_exclusions",
]

#: Minimum number of eligible names in total ([G p.9]).
MIN_TOTAL_NAMES: Final = 100
#: Minimum number of names in each extreme leg ([G p.9]).
MIN_NAMES_PER_LEG: Final = 20
#: The extreme legs hold 20 percent = 1/5 of the eligible names ([G p.9]); with D32 the leg size is
#: ``floor(N / 5)``, computed in exact integer arithmetic (never ``floor(0.2 * N)`` in float).
LEG_FRACTION_DENOMINATOR: Final = 5
#: Funded research portfolio: +0.5 to the long leg and -0.5 to the short leg ([G p.9]).
FUNDED_LEG_WEIGHT: Final = Fraction(1, 2)
#: D55 (user sign-off): the recovery scenarios of a terminal event with unreconstructable proceeds,
#: as exact fractions of the last valid close, in this order: full (1.0), 0.7 and total loss (0.0).
#: [G p.8] asks for "alternative conservative loss/recovery scenarios"; the three values are the
#: user's decision D55, not an estimate. Same representation as WP3 C12 (``recovery_scenarios``).
TERMINAL_RECOVERY_FRACTIONS: Final = (Fraction(1), Fraction(7, 10), Fraction(0))


class PortfolioLabel(StrEnum):
    """The two portfolio conventions, never merged ([G p.9]; the WP3 labels, C14 and C15)."""

    ECONOMIC_FACTOR_SPREAD = "ECONOMIC_FACTOR_SPREAD"
    FUNDED_RESEARCH_PORTFOLIO = "FUNDED_RESEARCH_PORTFOLIO"


class ReturnPath(StrEnum):
    """Return paths, labelled separately and never compared as if identical ([G p.8], P9)."""

    ACADEMIC_CLOSE_TO_CLOSE_GROSS = "ACADEMIC_CLOSE_TO_CLOSE_GROSS"
    NEXT_OPEN_EXECUTION = "NEXT_OPEN_EXECUTION"


class LegName(StrEnum):
    """Membership of a ranked name."""

    WINNER = "winner"
    MIDDLE = "middle"
    LOSER = "loser"


class RebalanceStatus(StrEnum):
    """Whether the rebalance can be formed ([G p.9])."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


class UnavailableDetail(StrEnum):
    """Detail codes of an unavailable rebalance (P7, D56)."""

    BELOW_MIN_LEG_NAMES = "BELOW_MIN_LEG_NAMES"
    BELOW_MIN_TOTAL_NAMES = "BELOW_MIN_TOTAL_NAMES"


class PreExclusionReason(StrEnum):
    """WP8 screen failure codes (``specs/wp8_conventions.md`` P-W2, approved D59).

    Only screen failures are pre-exclusions: they stay inside ``U`` (D54). Base-universe failures
    (security type, identifier, no quote on the formation session) are outside ``U`` (W03) and are
    never injected here. ``price_band_straddles_5usd`` is an exclusion by D58.
    """

    PRICE_BELOW_MIN = "price_below_min"
    PRICE_UNSUPPORTED_RAW_CLOSE = "price_unsupported_raw_close"
    PRICE_BAND_STRADDLES_5USD = "price_band_straddles_5usd"
    DOLLAR_VOLUME_WINDOW_INCOMPLETE = "dollar_volume_window_incomplete"
    DOLLAR_VOLUME_BELOW_MIN = "dollar_volume_below_min"


#: P-W4 / W13 attribution order: price, then dollar-volume coverage, then dollar-volume median.
_ATTRIBUTION_STAGE: Final = {
    PreExclusionReason.PRICE_BELOW_MIN: 0,
    PreExclusionReason.PRICE_UNSUPPORTED_RAW_CLOSE: 0,
    PreExclusionReason.PRICE_BAND_STRADDLES_5USD: 0,
    PreExclusionReason.DOLLAR_VOLUME_WINDOW_INCOMPLETE: 1,
    PreExclusionReason.DOLLAR_VOLUME_BELOW_MIN: 2,
}


@dataclass(frozen=True)
class ExclusionRecord:
    """One WP8 screen failure injected into the portfolio formation (D54).

    ``reason`` is the primary reason (P-W4: the first failing screen in the order price, coverage,
    median); ``failing_reasons`` lists every failing screen in that order (default: only
    ``reason``); ``data_level_reason`` is the optional [G p.7] code of the missing data behind the
    failure.
    """

    reason: PreExclusionReason
    failing_reasons: tuple[PreExclusionReason, ...] = ()
    data_level_reason: MissingReason | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.reason, PreExclusionReason):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"an exclusion needs a PreExclusionReason (P-W2), got {self.reason!r}",
            )
        failing = self.failing_reasons or (self.reason,)
        if not all(isinstance(r, PreExclusionReason) for r in failing) or failing[0] != self.reason:
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"failing_reasons must be PreExclusionReason codes starting with the primary "
                f"reason {self.reason.value!r} (P-W4), got {failing!r}",
            )
        stages = [_ATTRIBUTION_STAGE[r] for r in failing]
        if any(later <= earlier for earlier, later in pairwise(stages)):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "failing_reasons must follow the P-W4 order price, coverage, median with at most "
                f"one reason per stage, got {[r.value for r in failing]}",
            )
        if self.data_level_reason is not None and not isinstance(
            self.data_level_reason, MissingReason
        ):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "data_level_reason must be a [G p.7] MissingReason, got "
                f"{self.data_level_reason!r}",
            )
        object.__setattr__(self, "failing_reasons", tuple(failing))


class Wp8ScreensNotApplied(Enum):
    """The explicit choice "no WP8 screens were applied" (D54), a one-member enum.

    ONLY for synthetic tests and fixtures. A production caller passes the (possibly empty) mapping
    that the WP8 gate returned; the outcome records which of the two was used.
    """

    SYNTHETIC_ONLY = "synthetic_only"


#: Pass this as ``pre_excluded`` to state, by name, that no WP8 screen was applied (synthetic only).
NO_WP8_SCREENS_SYNTHETIC_ONLY: Final = Wp8ScreensNotApplied.SYNTHETIC_ONLY


@dataclass(frozen=True)
class RankedName:
    """One eligible name in the global order (D33); ``position`` is 1-based, 1 = strongest."""

    id: str
    signal: Fraction
    position: int
    leg: LegName


@dataclass(frozen=True)
class PortfolioWeights:
    """Equal weights of one portfolio convention (exact ``Fraction``)."""

    label: PortfolioLabel
    gross_exposure: Fraction
    winner_weight: Fraction
    loser_weight: Fraction
    weights: Mapping[str, Fraction]


@dataclass(frozen=True)
class RebalanceOutcome:
    """The result of one formation: legs and weights, or an unavailable marker (P7, P8 as D54).

    Counts (D54, D59 U10): ``universe_count`` = U, the WP8 base universe; ``post_screen_count`` =
    U minus the WP8 screen failures; ``eligible_count`` = N, the names with a valid signal that
    survive the screens, i.e. the names actually ranked (the 100/20 minimum applies to N);
    ``fraction_excluded = (U - N)/U``. ``U - N = len(pre_exclusions) + signal_excluded_count``.
    """

    status: RebalanceStatus
    #: ``None`` when available; ``MissingReason.UNKNOWN`` when unavailable (P7).
    reason_code: MissingReason | None
    details: tuple[UnavailableDetail, ...]
    universe_count: int
    #: U minus the WP8 screen failures (the first count of D59 U10).
    post_screen_count: int
    #: N, the per-factor eligible count (the second count of D59 U10).
    eligible_count: int
    #: ``(U - N)/U`` (D54); ``None`` when ``U == 0`` (undefined, never 0).
    fraction_excluded: Fraction | None
    #: False only when the explicit synthetic-only sentinel was passed (D54): publish it.
    wp8_screens_applied: bool
    #: The injected WP8 screen failures by id (read-only, ascending id); never ranked.
    pre_exclusions: Mapping[str, ExclusionRecord]
    #: Per-reason breakdown of ``pre_exclusions`` by primary reason (P-W4); zero counts omitted.
    screen_exclusions_by_reason: Mapping[PreExclusionReason, int]
    leg_size: int
    ranking: tuple[RankedName, ...]
    winners: tuple[str, ...] | None
    losers: tuple[str, ...] | None
    economic: PortfolioWeights | None
    funded: PortfolioWeights | None

    @property
    def available(self) -> bool:
        """True if the rebalance can be formed."""
        return self.status is RebalanceStatus.AVAILABLE

    @property
    def signal_excluded_count(self) -> int:
        """Names of ``U`` that passed the screens but have no valid signal."""
        return self.post_screen_count - self.eligible_count

    def weights_for(self, label: PortfolioLabel | str) -> PortfolioWeights:
        """Return the weights of ``label`` (a :class:`PortfolioLabel` or its exact string value).

        Raises:
            FactorError: ``REBALANCE_UNAVAILABLE`` (P7: no weights exist) or
                ``UNKNOWN_PORTFOLIO_LABEL``.
        """
        try:
            parsed = PortfolioLabel(label)
        except ValueError:
            raise FactorError(
                FactorErrorCode.UNKNOWN_PORTFOLIO_LABEL,
                f"portfolio label must be one of {[m.value for m in PortfolioLabel]}, "
                f"got {label!r}",
            ) from None
        chosen = self.economic if parsed is PortfolioLabel.ECONOMIC_FACTOR_SPREAD else self.funded
        if not self.available or chosen is None:
            raise FactorError(
                FactorErrorCode.REBALANCE_UNAVAILABLE,
                f"the rebalance is unavailable ({', '.join(d.value for d in self.details)}); "
                "no legs, weights or targets exist (P7)",
            )
        return chosen


def leg_size(eligible_count: int) -> int:
    """Return ``floor(0.2 N)``, the number of names in each extreme leg (D32, [G p.9]).

    Exact integer arithmetic: ``N // 5``.

    Raises:
        TypeError: if ``eligible_count`` is not an int.
        ValueError: if it is negative.
    """
    if isinstance(eligible_count, bool) or not isinstance(eligible_count, int):
        raise TypeError(f"eligible_count must be an int, got {eligible_count!r}")
    if eligible_count < 0:
        raise ValueError(f"eligible_count must be non-negative, got {eligible_count}")
    return eligible_count // LEG_FRACTION_DENOMINATOR


def _validated_ids(values: Mapping[str, object]) -> None:
    """Reject empty or non-string ids."""
    for security_id in values:
        if not isinstance(security_id, str) or not security_id:
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"security ids must be non-empty strings: {security_id!r}",
            )


def _validated_exact_signals(signals: Mapping[str, Fraction]) -> None:
    """Ids valid and every signal an exact ``Fraction`` (D53); float64 never decides a leg."""
    _validated_ids(signals)
    require_exact(signals.values(), "signals")


def rank_signals(signals: Mapping[str, Fraction], legs: int) -> tuple[RankedName, ...]:
    """Rank eligible names in one global order (D33) and mark the extreme ``legs`` names.

    Key: ``(signal descending, security id ascending)``; ids are compared as code-point strings;
    equal signals are compared exactly (D53: exact ``Fraction`` only). Position 1 is the strongest.
    Winners are positions ``1..legs``, losers the last ``legs`` positions. The result does not
    depend on the iteration order of ``signals``.

    Raises:
        FactorError: ``SCHEMA_ERROR`` (empty id, ``legs`` negative or larger than half the names),
            ``MIXED_NUMBER_TYPES`` or ``EXACT_PATH_REQUIRED`` (a float64 signal: the float path is
            for statistics and never chooses leg members, D53).
        TypeError: a signal that is neither ``Fraction`` nor ``float``.
    """
    _validated_exact_signals(signals)
    count = len(signals)
    if isinstance(legs, bool) or not isinstance(legs, int) or legs < 0 or 2 * legs > count:
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            f"legs must be an int in 0..{count // 2} for {count} names, got {legs!r}",
        )
    ordered = sorted(signals.items(), key=lambda item: (-item[1], item[0]))
    ranked: list[RankedName] = []
    for index, (security_id, value) in enumerate(ordered):
        position = index + 1
        if position <= legs:
            leg = LegName.WINNER
        elif position > count - legs:
            leg = LegName.LOSER
        else:
            leg = LegName.MIDDLE
        ranked.append(RankedName(security_id, value, position, leg))
    return tuple(ranked)


def _equal_weights(
    label: PortfolioLabel, winners: tuple[str, ...], losers: tuple[str, ...], k: int
) -> PortfolioWeights:
    """Equal weights within each leg: unit legs (gross 2) or +-0.5 legs (gross 1), [G p.9]."""
    leg_total = Fraction(1) if label is PortfolioLabel.ECONOMIC_FACTOR_SPREAD else FUNDED_LEG_WEIGHT
    winner_weight = leg_total / k
    loser_weight = -leg_total / k
    weights: dict[str, Fraction] = dict.fromkeys(winners, winner_weight)
    weights.update(dict.fromkeys(losers, loser_weight))
    return PortfolioWeights(
        label=label,
        gross_exposure=2 * leg_total,
        winner_weight=winner_weight,
        loser_weight=loser_weight,
        weights=MappingProxyType(weights),
    )


def resolve_pre_exclusions(
    pre_excluded: Mapping[str, ExclusionRecord] | Wp8ScreensNotApplied,
) -> tuple[dict[str, ExclusionRecord], bool]:
    """Validate the mandatory WP8 gate argument (D54); returns ``(records by id, applied)``.

    Raises:
        FactorError: ``WP8_GATE_REQUIRED`` unless it is a mapping or the explicit sentinel;
            ``SCHEMA_ERROR`` for a bad id or a value that is not an :class:`ExclusionRecord`.
    """
    if isinstance(pre_excluded, Wp8ScreensNotApplied):
        return {}, False
    if not isinstance(pre_excluded, Mapping):
        raise FactorError(
            FactorErrorCode.WP8_GATE_REQUIRED,
            "the WP8 gate is mandatory (D54): pass the mapping of WP8 screen failures "
            "{id: ExclusionRecord} (empty = screens applied, nothing failed) or, for synthetic "
            f"tests and fixtures only, NO_WP8_SCREENS_SYNTHETIC_ONLY; got {pre_excluded!r}",
        )
    _validated_ids(pre_excluded)
    for security_id, record in pre_excluded.items():
        if not isinstance(record, ExclusionRecord):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"pre_excluded[{security_id!r}] must be an ExclusionRecord, got {record!r}",
            )
    return {name: pre_excluded[name] for name in sorted(pre_excluded)}, True


def form_rebalance(
    signals: Mapping[str, Fraction],
    *,
    universe_count: int,
    pre_excluded: Mapping[str, ExclusionRecord] | Wp8ScreensNotApplied,
) -> RebalanceOutcome:
    """Form the equal-weight diagnostic portfolios from the eligible signals ([G p.9]).

    Args:
        signals: Exact ``Fraction`` signal of every name with a valid signal (D53). A name that is
            also in ``pre_excluded`` is never ranked, whatever its signal (D54).
        universe_count: ``U``, the WP8 base universe at the formation date (D54): the names with a
            valid signal, the WP8 screen failures and the names without a valid signal. At least
            ``len(pre_excluded) + `` the number of ranked names.
        pre_excluded: MANDATORY WP8 gate (D54). Either ``{id: ExclusionRecord}``, the names that
            failed a WP8 screen (price, dollar-volume coverage, dollar-volume median; P-W2 codes),
            or the named :data:`NO_WP8_SCREENS_SYNTHETIC_ONLY` for synthetic tests and fixtures
            only. These names count in ``U``, are never ranked, raise ``fraction_excluded`` and are
            listed in the outcome with their reasons. The 100/20 minimum applies to the ranked
            names (the per-factor eligible count, D59 U10).

    Returns:
        An available outcome with legs and both weight sets, or (P7) an ``unavailable`` outcome
        with ``reason_code unknown``, sorted detail codes and no legs, weights or ranking. The
        sample is never filled with other names.

    Raises:
        FactorError: ``EXACT_PATH_REQUIRED`` for float64 signals (D53); ``WP8_GATE_REQUIRED``;
            ``SCHEMA_ERROR`` for a bad ``universe_count``, ids, signals or exclusion records;
            ``MIXED_NUMBER_TYPES``.
    """
    records, applied = resolve_pre_exclusions(pre_excluded)
    _validated_exact_signals(signals)
    ranked_signals = {name: value for name, value in signals.items() if name not in records}
    eligible = len(ranked_signals)
    needed = eligible + len(records)
    if isinstance(universe_count, bool) or not isinstance(universe_count, int):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR, f"universe_count must be an int, got {universe_count!r}"
        )
    if universe_count < needed:
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            f"universe_count must be an int >= the {eligible} ranked names plus the "
            f"{len(records)} pre-excluded names, got {universe_count!r}",
        )
    fraction_excluded = (
        Fraction(universe_count - eligible, universe_count) if universe_count > 0 else None
    )
    counts: dict[PreExclusionReason, int] = {}
    for record in records.values():
        counts[record.reason] = counts.get(record.reason, 0) + 1
    counts_by_reason = MappingProxyType(
        {reason: counts[reason] for reason in PreExclusionReason if reason in counts}
    )
    screens = MappingProxyType(records)
    post_screen = universe_count - len(records)
    k = leg_size(eligible)
    details: list[UnavailableDetail] = []
    if k < MIN_NAMES_PER_LEG:
        details.append(UnavailableDetail.BELOW_MIN_LEG_NAMES)
    if eligible < MIN_TOTAL_NAMES:
        details.append(UnavailableDetail.BELOW_MIN_TOTAL_NAMES)
    if details:
        return RebalanceOutcome(
            status=RebalanceStatus.UNAVAILABLE,
            reason_code=MissingReason.UNKNOWN,
            details=tuple(sorted(details, key=lambda d: d.value)),
            universe_count=universe_count,
            post_screen_count=post_screen,
            eligible_count=eligible,
            fraction_excluded=fraction_excluded,
            wp8_screens_applied=applied,
            pre_exclusions=screens,
            screen_exclusions_by_reason=counts_by_reason,
            leg_size=k,
            ranking=(),
            winners=None,
            losers=None,
            economic=None,
            funded=None,
        )
    ranking = rank_signals(ranked_signals, k)
    winners = tuple(r.id for r in ranking if r.leg is LegName.WINNER)
    losers = tuple(r.id for r in ranking if r.leg is LegName.LOSER)
    return RebalanceOutcome(
        status=RebalanceStatus.AVAILABLE,
        reason_code=None,
        details=(),
        universe_count=universe_count,
        post_screen_count=post_screen,
        eligible_count=eligible,
        fraction_excluded=fraction_excluded,
        wp8_screens_applied=applied,
        pre_exclusions=screens,
        screen_exclusions_by_reason=counts_by_reason,
        leg_size=k,
        ranking=ranking,
        winners=winners,
        losers=losers,
        economic=_equal_weights(PortfolioLabel.ECONOMIC_FACTOR_SPREAD, winners, losers, k),
        funded=_equal_weights(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO, winners, losers, k),
    )


def _like(like: N, value: Fraction) -> N:
    """``value`` in the number kind of ``like`` (exact stays exact; float for statistics)."""
    if isinstance(like, float):
        return float(value)
    return value


@dataclass(frozen=True)
class TerminalEvent(Generic[N]):
    """A terminal event of one security inside the holding month, caller-supplied (D55).

    Used when the proceeds cannot be reconstructed (SimFin FREE has no delisting returns); the
    missing return carries the reason ``terminated`` ([G p.7]). All prices are on the same
    split-adjusted basis as the total-return index.

    ``start_close`` is the close at the formation date (the start of the holding month),
    ``last_valid_close`` the last valid close before the termination, and
    ``dividends_before_termination`` the cash dividends per share paid before it inside the holding
    month (a stated zero means none were paid; it is not a missing value). The holding return under
    a recovery fraction ``f`` is ``(f x last_valid_close + dividends) / start_close - 1``. This
    matches WP3 C12 (``specs/wp3_conventions.md``): the position is valued at ``f`` times the last
    valid close, and dividends that went ex before the terminal event were credited as cash first
    (the intra-session order of C01: dividends C07, then terminal events C11/C12).
    """

    effective_date: date
    start_close: N
    last_valid_close: N
    dividends_before_termination: N

    def __post_init__(self) -> None:
        if not isinstance(self.effective_date, date):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"terminal effective_date must be a date, got {self.effective_date!r}",
            )
        common_kind(
            [self.start_close, self.last_valid_close, self.dividends_before_termination],
            "terminal event numbers",
        )
        if not (is_positive_finite(self.start_close) and is_positive_finite(self.last_valid_close)):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "terminal start_close and last_valid_close must be positive and finite",
            )
        dividends = self.dividends_before_termination
        if not (is_finite(dividends) and dividends >= 0):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "terminal dividends_before_termination must be finite and non-negative "
                "(state an explicit 0 if none were paid)",
            )

    @property
    def reason(self) -> MissingReason:
        """The [G p.7] reason code of the missing return."""
        return MissingReason.TERMINATED

    def holding_return(self, recovery_fraction: Fraction) -> N:
        """``(f x last_valid_close + dividends) / start_close - 1`` for one recovery fraction."""
        scaled = _like(self.last_valid_close, recovery_fraction) * self.last_valid_close
        return (scaled + self.dividends_before_termination) / self.start_close - 1


@dataclass(frozen=True)
class LegReturns(Generic[N]):
    """``R_high``, ``R_low`` and the two portfolio returns of one set of holding returns."""

    r_high: N
    r_low: N
    #: ``R_high - R_low``: a spread (gross 2, ``ECONOMIC_FACTOR_SPREAD``), not an account return.
    economic_spread: N
    #: ``0.5 (R_high - R_low)``: funded research portfolio return before costs.
    funded_return: N


@dataclass(frozen=True)
class TerminalExposure(Generic[N]):
    """A leg name with an unresolved terminal event and its affected weights (D55, [G p.8])."""

    security_id: str
    leg: LegName
    #: Weight in the economic factor spread (``+1/k`` winner, ``-1/k`` loser).
    economic_weight: Fraction
    #: Weight in the funded research portfolio (``+1/(2k)`` winner, ``-1/(2k)`` loser).
    funded_weight: Fraction
    event: TerminalEvent[N]


@dataclass(frozen=True)
class TerminalScenario(Generic[N]):
    """The leg returns when every terminal name recovers ``recovery_fraction`` of its last close."""

    recovery_fraction: Fraction
    returns: LegReturns[N]
    #: The holding return assumed for each terminal name under this scenario.
    terminal_returns: Mapping[str, N]


@dataclass(frozen=True)
class HoldingPeriodReturns(Generic[N]):
    """Leg returns of one holding month on the gross academic close-to-close path (P9).

    Without a terminal exposure ``resolved`` holds the single result and ``terminal_scenarios`` is
    empty. With a terminal exposure (D55) ``resolved`` is ``None`` and ``terminal_scenarios`` holds
    the three scenarios side by side (recovery 1.0, 0.7, 0.0); no headline picks one, so reading
    ``r_high``, ``r_low``, ``economic_spread`` or ``funded_return`` then raises
    ``UNRESOLVED_TERMINAL_EXPOSURE``. A material unresolved terminal exposure blocks any
    investment-grade performance claim (D55, [G p.8]).

    ``economic_spread = R_high - R_low`` is a spread, not an account return (gross exposure 2,
    label ``ECONOMIC_FACTOR_SPREAD``); ``funded_return = 0.5 (R_high - R_low)`` is the funded
    research portfolio contribution before costs, financing and cash treatment (gross exposure 1,
    label ``FUNDED_RESEARCH_PORTFOLIO``). The two are never merged.
    """

    path: ReturnPath
    resolved: LegReturns[N] | None
    terminal_scenarios: tuple[TerminalScenario[N], ...] = ()
    terminal_exposure: tuple[TerminalExposure[N], ...] = ()

    @property
    def has_unresolved_terminal_exposure(self) -> bool:
        """True if at least one leg name has an unresolved terminal event (D55)."""
        return bool(self.terminal_exposure)

    @property
    def affected_gross_economic(self) -> Fraction:
        """Sum of the absolute economic-spread weights of the terminal names."""
        return sum((abs(e.economic_weight) for e in self.terminal_exposure), Fraction(0))

    @property
    def affected_gross_funded(self) -> Fraction:
        """Sum of the absolute funded-portfolio weights of the terminal names."""
        return sum((abs(e.funded_weight) for e in self.terminal_exposure), Fraction(0))

    def _headline(self) -> LegReturns[N]:
        if self.resolved is None:
            raise FactorError(
                FactorErrorCode.UNRESOLVED_TERMINAL_EXPOSURE,
                "a terminal event with unreconstructable proceeds is unresolved: no headline "
                "return exists (D55); read terminal_scenarios (recovery 1.0, 0.7, 0.0) side by "
                "side together with terminal_exposure",
            )
        return self.resolved

    @property
    def r_high(self) -> N:
        """``R_high`` of the resolved result (raises while a terminal exposure is unresolved)."""
        return self._headline().r_high

    @property
    def r_low(self) -> N:
        """``R_low`` of the resolved result (raises while a terminal exposure is unresolved)."""
        return self._headline().r_low

    @property
    def economic_spread(self) -> N:
        """``R_high - R_low`` (raises while a terminal exposure is unresolved)."""
        return self._headline().economic_spread

    @property
    def funded_return(self) -> N:
        """``0.5 (R_high - R_low)`` (raises while a terminal exposure is unresolved)."""
        return self._headline().funded_return


def _leg_returns(
    values: Mapping[str, N], winners: tuple[str, ...], losers: tuple[str, ...], k: int
) -> LegReturns[N]:
    r_high = sum_values([values[name] for name in winners]) / k
    r_low = sum_values([values[name] for name in losers]) / k
    spread = r_high - r_low
    return LegReturns(r_high=r_high, r_low=r_low, economic_spread=spread, funded_return=spread / 2)


def holding_period_returns(
    outcome: RebalanceOutcome,
    returns: Mapping[str, N | MissingMonth],
    *,
    terminal_events: Mapping[str, TerminalEvent[N]] | None = None,
) -> HoldingPeriodReturns[N]:
    """Equal-weight leg returns over the holding month, path ``ACADEMIC_CLOSE_TO_CLOSE_GROSS``.

    ``returns`` holds ``r_(i,t) = TR_(i,t)/TR_(i,t-1) - 1``, close of month t-1 to close of month t,
    with no costs, no execution lag and no borrow ([G p.8]). ``R_high`` and ``R_low`` are the means
    over the ``k`` winners and ``k`` losers ([G p.9]: equal weights, no clipping). The legs come
    from the exact ``outcome`` (D53); the return values themselves may be exact or float64
    (statistics).

    Terminal events (D55). A leg name whose return is missing with the reason ``terminated`` (or
    absent) AND that has a caller-supplied :class:`TerminalEvent` is not dropped and not set to
    zero: the three recovery scenarios 1.0, 0.7 and 0.0 of the last valid close
    (:data:`TERMINAL_RECOVERY_FRACTIONS`) are reported side by side with the affected weights, and
    no headline return is chosen (see :class:`HoldingPeriodReturns`). A missing return that is not
    a terminal event (no supplied event) still raises ``MISSING_HOLDING_RETURN``. Events of names
    outside the legs are not used.

    Raises:
        FactorError: ``REBALANCE_UNAVAILABLE``; ``MISSING_HOLDING_RETURN`` if a winner or a loser
            has no return and no terminal event (never dropped, never zero); ``SCHEMA_ERROR`` for
            a terminal event next to a valid return or a return missing for another reason, and
            for non-finite returns; ``MIXED_NUMBER_TYPES``.
    """
    if outcome.winners is None or outcome.losers is None:
        raise FactorError(
            FactorErrorCode.REBALANCE_UNAVAILABLE,
            "no legs exist for an unavailable rebalance (P7), so there is no holding return",
        )
    events: Mapping[str, TerminalEvent[N]] = terminal_events or {}
    for event_name, supplied in events.items():
        if not isinstance(event_name, str) or not isinstance(supplied, TerminalEvent):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"terminal_events must map ids to TerminalEvent, got {event_name!r}: {supplied!r}",
            )
    win_ids: tuple[str, ...] = tuple(outcome.winners)
    lose_ids: tuple[str, ...] = tuple(outcome.losers)
    values: dict[str, N] = {}
    terminal_names: list[str] = []
    for name in [*win_ids, *lose_ids]:
        entry = returns.get(name)
        event = events.get(name)
        terminated_or_absent = entry is None or (
            isinstance(entry, MissingMonth) and entry.reason is MissingReason.TERMINATED
        )
        if event is not None:
            if not terminated_or_absent:
                raise FactorError(
                    FactorErrorCode.SCHEMA_ERROR,
                    f"{name} has a terminal event but its holding return is {entry!r}: a terminal "
                    "event needs a return that is missing with the reason terminated",
                )
            terminal_names.append(name)
            continue
        if entry is None or isinstance(entry, MissingMonth):
            reason = "absent" if entry is None else entry.reason.value
            raise FactorError(
                FactorErrorCode.MISSING_HOLDING_RETURN,
                f"{name} has no return in the holding month ({reason}) and no terminal event; the "
                "academic path has no convention for it, so nothing is dropped and nothing is set "
                "to zero (supply a TerminalEvent for a terminated name, D55)",
            )
        values[name] = entry
    for value in values.values():
        if not is_finite(value):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"a holding return is not finite ({value!r}); it is never averaged",
            )
    used_events: dict[str, TerminalEvent[N]] = {name: events[name] for name in terminal_names}
    common_kind(
        [*values.values(), *(e.start_close for e in used_events.values())], "holding returns"
    )
    k = outcome.leg_size
    if not terminal_names:
        return HoldingPeriodReturns(
            path=ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS,
            resolved=_leg_returns(values, win_ids, lose_ids, k),
        )
    economic = outcome.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
    funded = outcome.weights_for(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    scenarios: list[TerminalScenario[N]] = []
    for fraction in TERMINAL_RECOVERY_FRACTIONS:
        assumed = {name: used_events[name].holding_return(fraction) for name in terminal_names}
        scenarios.append(
            TerminalScenario(
                recovery_fraction=fraction,
                returns=_leg_returns({**values, **assumed}, win_ids, lose_ids, k),
                terminal_returns=MappingProxyType(assumed),
            )
        )
    exposure = tuple(
        TerminalExposure(
            security_id=name,
            leg=LegName.WINNER if name in win_ids else LegName.LOSER,
            economic_weight=economic.weights[name],
            funded_weight=funded.weights[name],
            event=used_events[name],
        )
        for name in sorted(terminal_names)
    )
    return HoldingPeriodReturns(
        path=ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS,
        resolved=None,
        terminal_scenarios=tuple(scenarios),
        terminal_exposure=exposure,
    )


def _terminating_decimal(value: Fraction) -> Decimal:
    """Exact ``Decimal`` of a fraction whose denominator is ``2^a 5^b``, else raise."""
    denominator = value.denominator
    twos = fives = 0
    while denominator % 2 == 0:
        denominator //= 2
        twos += 1
    while denominator % 5 == 0:
        denominator //= 5
        fives += 1
    if denominator != 1:
        raise FactorError(
            FactorErrorCode.NON_TERMINATING_WEIGHT,
            f"weight {value} has no finite decimal expansion; the WP3 document form accepts only "
            "int and Decimal (no float, no silent rounding): use FrozenTargets.wp3_target()",
        )
    scale = max(twos, fives)
    scaled = value.numerator * (10**scale // value.denominator)
    return Decimal(f"{scaled}E-{scale}")  # string construction is exact (no context rounding)


@dataclass(frozen=True)
class FrozenTargets:
    """Target weights frozen at the formation close, input of the next-open execution path.

    ``decision_date`` is the formation session (last NYSE session of month t-1). Executed by the
    WP3 engine at the next listed session's open with costs (path ``NEXT_OPEN_EXECUTION``, P9,
    [G p.8]). Names not listed have target 0 and are exited by the ordinary execution convention
    ([G p.9], WP3 C03). ``weights`` is a read-only copy.
    """

    decision_date: date
    formation_month: int
    holding_month: int
    portfolio_label: PortfolioLabel
    weights: Mapping[str, Fraction]
    path: ReturnPath = ReturnPath.NEXT_OPEN_EXECUTION

    def __post_init__(self) -> None:
        longs = sum((w for w in self.weights.values() if w > 0), Fraction(0))
        shorts = sum((-w for w in self.weights.values() if w < 0), Fraction(0))
        required = (
            Fraction(2)
            if self.portfolio_label is PortfolioLabel.ECONOMIC_FACTOR_SPREAD
            else 2 * FUNDED_LEG_WEIGHT
        )
        if longs + shorts != required or longs != shorts:
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"{self.portfolio_label.value} needs gross exposure {required} and net 0, got "
                f"gross {longs + shorts} and net {longs - shorts} ([G p.9])",
            )
        # a read-only copy: a caller's dict (or a later edit of it) can never change the target
        object.__setattr__(self, "weights", MappingProxyType(dict(self.weights)))

    def wp3_target(self) -> Target:
        """The typed WP3 target (exact ``Fraction`` weights, ids sorted)."""
        ordered = {name: self.weights[name] for name in sorted(self.weights)}
        return Target(self.decision_date.isoformat(), MappingProxyType(ordered))

    def wp3_target_entry(self) -> dict[str, object]:
        """One ``inputs.targets`` entry in the parsed-YAML shape of the WP3 scenario format.

        Raises:
            FactorError: ``NON_TERMINATING_WEIGHT`` if a weight has no finite decimal expansion.
        """
        return {
            "decision_date": self.decision_date.isoformat(),
            "weights": {
                name: _terminating_decimal(self.weights[name]) for name in sorted(self.weights)
            },
        }

    def wp3_inputs_fragment(self) -> dict[str, object]:
        """``{"portfolio_label": ..., "targets": [entry]}`` for a WP3 scenario ``inputs`` block."""
        return {
            "portfolio_label": self.portfolio_label.value,
            "targets": [self.wp3_target_entry()],
        }


def freeze_targets(
    outcome: RebalanceOutcome, *, formation_month: int, label: PortfolioLabel | str
) -> FrozenTargets:
    """Freeze the target weights of one portfolio convention at the formation close.

    Raises:
        FactorError: ``REBALANCE_UNAVAILABLE`` (P7; U1: no exit target is invented for carried
            positions), ``UNKNOWN_PORTFOLIO_LABEL``, ``SCHEMA_ERROR`` for a bad month.
        CalendarBoundsError: the formation month is outside the NYSE calendar bounds.
    """
    chosen = outcome.weights_for(label)
    decision = formation_session(formation_month)
    return FrozenTargets(
        decision_date=decision,
        formation_month=formation_month,
        holding_month=formation_month + 1,
        portfolio_label=chosen.label,
        weights=chosen.weights,
    )
