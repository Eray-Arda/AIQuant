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
code-point comparison), winners = first k, losers = last k.

PROPOSED DEFAULTS marked here (``specs/wp9_conventions.md``, not signed off): P7 an unavailable
rebalance is ``unavailable`` with ``reason_code unknown`` plus sorted detail codes and no legs,
weights or targets; P8 ``fraction_excluded = (U - N)/U``; P9 the path labels
``ACADEMIC_CLOSE_TO_CLOSE_GROSS`` and ``NEXT_OPEN_EXECUTION``.

Unresolved and not guessed (``specs/wp9_design.md`` section 9): U1 (what happens to carried
positions when a rebalance is unavailable: no target is emitted, :func:`freeze_targets` refuses),
U3 (a missing return of a leg name in the holding month raises).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from types import MappingProxyType
from typing import Final, Generic

from aiquant.engine.scenario import Target
from aiquant.factors._numeric import N, common_kind, is_finite, sum_values
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.months import formation_session
from aiquant.factors.tr_index import MissingMonth
from aiquant.storage.reasons import MissingReason

__all__ = [
    "FUNDED_LEG_WEIGHT",
    "LEG_FRACTION_DENOMINATOR",
    "MIN_NAMES_PER_LEG",
    "MIN_TOTAL_NAMES",
    "FrozenTargets",
    "HoldingPeriodReturns",
    "LegName",
    "PortfolioLabel",
    "PortfolioWeights",
    "RankedName",
    "RebalanceOutcome",
    "RebalanceStatus",
    "ReturnPath",
    "UnavailableDetail",
    "form_rebalance",
    "freeze_targets",
    "holding_period_returns",
    "leg_size",
    "rank_signals",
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


class PortfolioLabel(StrEnum):
    """The two portfolio conventions, never merged ([G p.9]; the WP3 labels, C14 and C15)."""

    ECONOMIC_FACTOR_SPREAD = "ECONOMIC_FACTOR_SPREAD"
    FUNDED_RESEARCH_PORTFOLIO = "FUNDED_RESEARCH_PORTFOLIO"


class ReturnPath(StrEnum):
    """Return paths, labelled separately and never compared as if identical ([G p.8], P9).

    PROPOSED DEFAULT P9 (needs sign-off): the label spellings.
    """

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
    """Detail codes of an unavailable rebalance (PROPOSED DEFAULT P7)."""

    BELOW_MIN_LEG_NAMES = "BELOW_MIN_LEG_NAMES"
    BELOW_MIN_TOTAL_NAMES = "BELOW_MIN_TOTAL_NAMES"


@dataclass(frozen=True)
class RankedName(Generic[N]):
    """One eligible name in the global order (D33); ``position`` is 1-based, 1 = strongest."""

    id: str
    signal: N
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
class RebalanceOutcome(Generic[N]):
    """The result of one formation: legs and weights, or an unavailable marker (P7, P8)."""

    status: RebalanceStatus
    #: ``None`` when available; ``MissingReason.UNKNOWN`` when unavailable (P7).
    reason_code: MissingReason | None
    details: tuple[UnavailableDetail, ...]
    universe_count: int
    eligible_count: int
    #: PROPOSED DEFAULT P8: ``(U - N)/U``; ``None`` when ``U == 0`` (undefined, never 0).
    fraction_excluded: Fraction | None
    leg_size: int
    ranking: tuple[RankedName[N], ...]
    winners: tuple[str, ...] | None
    losers: tuple[str, ...] | None
    economic: PortfolioWeights | None
    funded: PortfolioWeights | None

    @property
    def available(self) -> bool:
        """True if the rebalance can be formed."""
        return self.status is RebalanceStatus.AVAILABLE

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


def _validated_signals(signals: Mapping[str, N]) -> None:
    """Reject empty ids, non-finite signals and mixed number types."""
    for security_id, value in signals.items():
        if not isinstance(security_id, str) or not security_id:
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"security ids must be non-empty strings: {security_id!r}",
            )
        if not is_finite(value):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"signal of {security_id} is not finite ({value!r}); a missing signal is excluded "
                "upstream with a reason code, never ranked",
            )
    common_kind(signals.values(), "signals")


def rank_signals(signals: Mapping[str, N], legs: int) -> tuple[RankedName[N], ...]:
    """Rank eligible names in one global order (D33) and mark the extreme ``legs`` names.

    Key: ``(signal descending, security id ascending)``; ids are compared as code-point strings;
    equal signals are compared exactly. Position 1 is the strongest. Winners are positions
    ``1..legs``, losers the last ``legs`` positions. The result does not depend on the iteration
    order of ``signals``.

    Raises:
        FactorError: ``SCHEMA_ERROR`` (empty id, non-finite signal, ``legs`` negative or larger
            than half the names) or ``MIXED_NUMBER_TYPES``.
        TypeError: a signal that is neither ``Fraction`` nor ``float``.
    """
    _validated_signals(signals)
    count = len(signals)
    if isinstance(legs, bool) or not isinstance(legs, int) or legs < 0 or 2 * legs > count:
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            f"legs must be an int in 0..{count // 2} for {count} names, got {legs!r}",
        )
    ordered = sorted(signals.items(), key=lambda item: (-item[1], item[0]))
    ranked: list[RankedName[N]] = []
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


def form_rebalance(signals: Mapping[str, N], *, universe_count: int) -> RebalanceOutcome[N]:
    """Form the equal-weight diagnostic portfolios from the eligible signals ([G p.9]).

    Args:
        signals: Signal of every eligible name (all valid; excluded names are not in it).
        universe_count: ``U``, the names present in the security master at the formation date
            (PROPOSED DEFAULT P8); at least the number of eligible names.

    Returns:
        An available outcome with legs and both weight sets, or (PROPOSED DEFAULT P7) an
        ``unavailable`` outcome with ``reason_code unknown``, sorted detail codes and no legs,
        weights or ranking. The sample is never filled with other names.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for a bad ``universe_count``, ids or signals;
            ``MIXED_NUMBER_TYPES``.
    """
    _validated_signals(signals)
    eligible = len(signals)
    if (
        isinstance(universe_count, bool)
        or not isinstance(universe_count, int)
        or universe_count < eligible
    ):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            f"universe_count must be an int >= the {eligible} eligible names, "
            f"got {universe_count!r}",
        )
    fraction_excluded = (
        Fraction(universe_count - eligible, universe_count) if universe_count > 0 else None
    )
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
            eligible_count=eligible,
            fraction_excluded=fraction_excluded,
            leg_size=k,
            ranking=(),
            winners=None,
            losers=None,
            economic=None,
            funded=None,
        )
    ranking = rank_signals(signals, k)
    winners = tuple(r.id for r in ranking if r.leg is LegName.WINNER)
    losers = tuple(r.id for r in ranking if r.leg is LegName.LOSER)
    return RebalanceOutcome(
        status=RebalanceStatus.AVAILABLE,
        reason_code=None,
        details=(),
        universe_count=universe_count,
        eligible_count=eligible,
        fraction_excluded=fraction_excluded,
        leg_size=k,
        ranking=ranking,
        winners=winners,
        losers=losers,
        economic=_equal_weights(PortfolioLabel.ECONOMIC_FACTOR_SPREAD, winners, losers, k),
        funded=_equal_weights(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO, winners, losers, k),
    )


@dataclass(frozen=True)
class HoldingPeriodReturns(Generic[N]):
    """Leg returns of one holding month on the gross academic close-to-close path (P9).

    ``economic_spread = R_high - R_low`` is a spread, not an account return (gross exposure 2,
    label ``ECONOMIC_FACTOR_SPREAD``); ``funded_return = 0.5 (R_high - R_low)`` is the funded
    research portfolio contribution before costs, financing and cash treatment (gross exposure 1,
    label ``FUNDED_RESEARCH_PORTFOLIO``). The two are never merged.
    """

    path: ReturnPath
    r_high: N
    r_low: N
    economic_spread: N
    funded_return: N


def holding_period_returns(
    outcome: RebalanceOutcome[N], returns: Mapping[str, N | MissingMonth]
) -> HoldingPeriodReturns[N]:
    """Equal-weight leg returns over the holding month, path ``ACADEMIC_CLOSE_TO_CLOSE_GROSS``.

    ``returns`` holds ``r_(i,t) = TR_(i,t)/TR_(i,t-1) - 1``, close of month t-1 to close of month t,
    with no costs, no execution lag and no borrow ([G p.8]). ``R_high`` and ``R_low`` are the means
    over the ``k`` winners and ``k`` losers ([G p.9]: equal weights, no clipping).

    Raises:
        FactorError: ``REBALANCE_UNAVAILABLE``; ``MISSING_HOLDING_RETURN`` if a winner or a loser
            has no return (U3: no convention exists; never dropped, never zero);
            ``MIXED_NUMBER_TYPES``.
    """
    if outcome.winners is None or outcome.losers is None:
        raise FactorError(
            FactorErrorCode.REBALANCE_UNAVAILABLE,
            "no legs exist for an unavailable rebalance (P7), so there is no holding return",
        )
    win_ids: tuple[str, ...] = tuple(outcome.winners)
    lose_ids: tuple[str, ...] = tuple(outcome.losers)
    leg_names = [*win_ids, *lose_ids]
    values: dict[str, N] = {}
    for name in leg_names:
        entry = returns.get(name)
        if entry is None or isinstance(entry, MissingMonth):
            reason = "absent" if entry is None else entry.reason.value
            raise FactorError(
                FactorErrorCode.MISSING_HOLDING_RETURN,
                f"{name} has no return in the holding month ({reason}); the academic path has no "
                "convention for it (U3), so nothing is dropped and nothing is set to zero",
            )
        values[name] = entry
    _validated_signals(values)
    k = outcome.leg_size
    r_high = sum_values([values[name] for name in win_ids]) / k
    r_low = sum_values([values[name] for name in lose_ids]) / k
    spread = r_high - r_low
    return HoldingPeriodReturns(
        path=ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS,
        r_high=r_high,
        r_low=r_low,
        economic_spread=spread,
        funded_return=spread / 2,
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
    ([G p.9], WP3 C03).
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
    outcome: RebalanceOutcome[N], *, formation_month: int, label: PortfolioLabel | str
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
