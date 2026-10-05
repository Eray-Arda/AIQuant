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
* D54, the WP8 gate is mandatory and typed (review M1). The production entry points take a
  :class:`Wp8Gate` (decision date, the universe ``U``, the WP8 screen failures
  ``{id: ExclusionRecord}`` and the SHA-256 of the frozen calibration spec). The gate's decision
  date must equal the formation session of the call and its universe must be the universe of the
  call (typed ``WP8_GATE_DATE_MISMATCH`` / ``WP8_GATE_UNIVERSE_MISMATCH``). ``{}`` is NOT a gate.
  The only other way to form a rebalance is the explicit argument ``synthetic=True`` (synthetic
  tests and fixtures only); the outcome records ``wp8_screens_applied`` (and the spec hash when a
  gate was used), and ``freeze_targets`` / the WP3 emitters of :class:`FrozenTargets` refuse an
  unscreened outcome unless ``synthetic=True`` is passed again.
  Screen failures count in ``U``, are never ranked and raise ``fraction_excluded``; the 100/20
  minimum applies to the per-factor eligible count (the ranked names, D59 U10).
* D55, terminal events in the holding month, and D68, stale marks of a missing holding-month
  close that is not a terminal event. See :func:`holding_period_returns`. D63: an unavailable
  rebalance is a missing month of the academic series, returned as :class:`UnavailableMonth` by
  :func:`academic_holding_result` (never zero, never carried).

Unresolved and not guessed (``specs/wp9_design.md`` section 9): U1 (what happens to carried
positions when a rebalance is unavailable: no target is emitted, :func:`freeze_targets` refuses).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from itertools import pairwise
from types import MappingProxyType
from typing import Final, Generic, TypeGuard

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
from aiquant.factors.months import formation_session, month_ordinal
from aiquant.factors.tr_index import MissingMonth
from aiquant.storage.reasons import MissingReason

__all__ = [
    "FUNDED_LEG_WEIGHT",
    "LEG_FRACTION_DENOMINATOR",
    "MIN_NAMES_PER_LEG",
    "MIN_TOTAL_NAMES",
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
    "StaleExposure",
    "StaleMark",
    "TerminalEvent",
    "TerminalExposure",
    "TerminalScenario",
    "UnavailableDetail",
    "UnavailableMonth",
    "Wp8Gate",
    "academic_holding_result",
    "form_rebalance",
    "freeze_targets",
    "holding_period_returns",
    "leg_size",
    "rank_signals",
    "resolve_gate",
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
    never injected here. ``price_band_straddles_5usd`` is an exclusion by D58;
    ``price_split_date_uncertain`` (D65 U8, D70) is the price-stage code of a security-month whose
    decision session lies in the date-uncertainty window of an accepted split: it takes the place
    of pass / fail / straddles at the price stage of the P-W4 order. A drift test pins this set to
    the codes emitted by ``aiquant.equity.universe`` (review M2).
    """

    PRICE_BELOW_MIN = "price_below_min"
    PRICE_UNSUPPORTED_RAW_CLOSE = "price_unsupported_raw_close"
    PRICE_BAND_STRADDLES_5USD = "price_band_straddles_5usd"
    PRICE_SPLIT_DATE_UNCERTAIN = "price_split_date_uncertain"
    DOLLAR_VOLUME_WINDOW_INCOMPLETE = "dollar_volume_window_incomplete"
    DOLLAR_VOLUME_BELOW_MIN = "dollar_volume_below_min"


#: P-W4 / W13 attribution order: price, then dollar-volume coverage, then dollar-volume median.
_ATTRIBUTION_STAGE: Final = {
    PreExclusionReason.PRICE_BELOW_MIN: 0,
    PreExclusionReason.PRICE_UNSUPPORTED_RAW_CLOSE: 0,
    PreExclusionReason.PRICE_BAND_STRADDLES_5USD: 0,
    PreExclusionReason.PRICE_SPLIT_DATE_UNCERTAIN: 0,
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


_SHA256_HEX: Final = re.compile(r"[0-9a-f]{64}")


def _is_plain_date(value: object) -> TypeGuard[date]:
    return isinstance(value, date) and not isinstance(value, datetime)


@dataclass(frozen=True)
class Wp8Gate:
    """The WP8 gate of one formation date (D54, review M1): the proof that the screens were applied.

    ``decision_date`` is the formation session the screens were evaluated at; ``universe_ids`` is
    ``U``, the WP8 base universe at that date (stored as a sorted tuple); ``pre_exclusions`` are the
    WP8 screen failures ``{id: ExclusionRecord}`` (every id must be in ``U``: screen failures stay
    inside ``U``; an empty mapping states "the screens were applied and nothing failed");
    ``calibration_spec_sha256`` is the canonical SHA-256 of the FROZEN calibration spec the screens
    were run with (64 lower-case hex digits; the factors package does not load the spec, the runner
    builds the gate from the WP8 output and passes the hash it computed). The production entry
    points compare the decision date with the formation session and ``U`` with their universe.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for a bad date, id, duplicate id, a pre-exclusion outside
            ``U``, a value that is not an :class:`ExclusionRecord` or a malformed hash.
    """

    decision_date: date
    #: Any collection of ids at construction; stored as a sorted tuple.
    universe_ids: Collection[str]
    pre_exclusions: Mapping[str, ExclusionRecord]
    calibration_spec_sha256: str

    def __post_init__(self) -> None:
        if not _is_plain_date(self.decision_date):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"the gate decision_date must be a datetime.date, got {self.decision_date!r}",
            )
        if isinstance(self.universe_ids, str) or not isinstance(self.universe_ids, Collection):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"the gate universe_ids must be a collection of ids, got {self.universe_ids!r}",
            )
        raw_ids = tuple(self.universe_ids)
        if any(not isinstance(i, str) or not i for i in raw_ids) or len(set(raw_ids)) != len(
            raw_ids
        ):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "the gate universe ids must be unique non-empty strings",
            )
        ids = tuple(sorted(raw_ids))
        if not isinstance(self.calibration_spec_sha256, str) or not _SHA256_HEX.fullmatch(
            self.calibration_spec_sha256
        ):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "the gate needs the SHA-256 of the frozen calibration spec (64 lower-case hex "
                f"digits), got {self.calibration_spec_sha256!r}",
            )
        if not isinstance(self.pre_exclusions, Mapping):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "the gate pre_exclusions must be a mapping {id: ExclusionRecord} (empty = screens "
                f"applied, nothing failed), got {self.pre_exclusions!r}",
            )
        _validated_ids(self.pre_exclusions)
        for security_id, record in self.pre_exclusions.items():
            if not isinstance(record, ExclusionRecord):
                raise FactorError(
                    FactorErrorCode.SCHEMA_ERROR,
                    f"pre_exclusions[{security_id!r}] must be an ExclusionRecord, got {record!r}",
                )
        outside = sorted(set(self.pre_exclusions) - set(ids))
        if outside:
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"pre-excluded ids must belong to the universe U (D54: screen failures stay "
                f"inside U): {outside}",
            )
        object.__setattr__(self, "universe_ids", ids)
        object.__setattr__(
            self,
            "pre_exclusions",
            MappingProxyType(
                {name: self.pre_exclusions[name] for name in sorted(self.pre_exclusions)}
            ),
        )

    @property
    def universe_count(self) -> int:
        """``U``: the number of ids of the WP8 base universe."""
        return len(self.universe_ids)

    def require_decision_date(self, session: date) -> None:
        """The gate must have been evaluated at ``session`` (the formation session of the call).

        Raises:
            FactorError: ``WP8_GATE_DATE_MISMATCH``.
        """
        if self.decision_date != session:
            raise FactorError(
                FactorErrorCode.WP8_GATE_DATE_MISMATCH,
                f"the WP8 gate was evaluated at {self.decision_date.isoformat()} but this "
                f"formation is at {session.isoformat() if _is_plain_date(session) else session!r}: "
                "screens of another date say nothing about this one (D54)",
            )

    def require_universe(self, universe_ids: Collection[str]) -> None:
        """The universe of the call must be exactly the ``U`` the gate vouches for.

        Raises:
            FactorError: ``WP8_GATE_UNIVERSE_MISMATCH``.
        """
        given = set(universe_ids)
        vouched = set(self.universe_ids)
        if given != vouched:
            only_call = sorted(given - vouched)
            only_gate = sorted(vouched - given)
            raise FactorError(
                FactorErrorCode.WP8_GATE_UNIVERSE_MISMATCH,
                "the universe of the call is not the universe of the WP8 gate (D54): "
                f"{len(only_call)} ids only in the call (first {only_call[:5]}), "
                f"{len(only_gate)} ids only in the gate (first {only_gate[:5]})",
            )


def resolve_gate(gate: Wp8Gate | None, *, synthetic: bool) -> Wp8Gate | None:
    """Validate the mandatory WP8 gate arguments (D54, review M1); returns the gate or ``None``.

    Exactly one of a :class:`Wp8Gate` and ``synthetic=True`` is allowed: a gate for production, the
    explicit ``synthetic=True`` (no gate) for synthetic tests and fixtures only. Nothing else is a
    gate: ``{}``, ``None`` without ``synthetic=True`` and a plain mapping are refused.

    Raises:
        FactorError: ``WP8_GATE_REQUIRED``; ``SCHEMA_ERROR`` if ``synthetic`` is not a ``bool``.
    """
    if not isinstance(synthetic, bool):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR, f"synthetic must be a bool, got {synthetic!r}"
        )
    if synthetic:
        if gate is not None:
            raise FactorError(
                FactorErrorCode.WP8_GATE_REQUIRED,
                "synthetic=True means that no WP8 gate exists; pass a Wp8Gate or synthetic=True, "
                "not both (D54)",
            )
        return None
    if not isinstance(gate, Wp8Gate):
        raise FactorError(
            FactorErrorCode.WP8_GATE_REQUIRED,
            "the WP8 gate is mandatory (D54): pass a Wp8Gate (decision date, universe, screen "
            "failures, calibration spec hash) or, for synthetic tests and fixtures only, "
            f"synthetic=True; a mapping, None or {{}} is not a gate; got {gate!r}",
        )
    return gate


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
    #: False only when ``synthetic=True`` was passed (D54): publish it. True means a
    #: :class:`Wp8Gate` was used.
    wp8_screens_applied: bool
    #: The gate's calibration spec SHA-256 (D66); ``None`` exactly when no gate was used.
    calibration_spec_sha256: str | None
    #: The gate's decision date (equal to the formation session); ``None`` without a gate.
    wp8_decision_date: date | None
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

    def __post_init__(self) -> None:
        recorded = self.calibration_spec_sha256 is not None and self.wp8_decision_date is not None
        absent = self.calibration_spec_sha256 is None and self.wp8_decision_date is None
        consistent = (self.wp8_screens_applied is True and recorded) or (
            self.wp8_screens_applied is False and absent
        )
        if not consistent:
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "wp8_screens_applied must be True exactly when the gate's spec hash and decision "
                "date are recorded (D54)",
            )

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


def form_rebalance(
    signals: Mapping[str, Fraction],
    *,
    universe_count: int,
    gate: Wp8Gate | None = None,
    synthetic: bool = False,
    formation_session: date | None = None,
) -> RebalanceOutcome:
    """Form the equal-weight diagnostic portfolios from the eligible signals ([G p.9]).

    Args:
        signals: Exact ``Fraction`` signal of every name with a valid signal (D53). A name that is
            also screened out by the gate is never ranked, whatever its signal (D54).
        universe_count: ``U``, the WP8 base universe at the formation date (D54): the names with a
            valid signal, the WP8 screen failures and the names without a valid signal. With a gate
            it must equal the gate's ``U``.
        gate: The MANDATORY :class:`Wp8Gate` (D54, review M1): the names that failed a WP8 screen
            (price, dollar-volume coverage, dollar-volume median; P-W2 codes) are in
            ``gate.pre_exclusions``; they count in ``U``, are never ranked, raise
            ``fraction_excluded`` and are listed in the outcome with their reasons; the gate's
            spec hash is recorded. The 100/20 minimum applies to the ranked names (the per-factor
            eligible count, D59 U10). Every ranked name must belong to the gate's ``U``.
        synthetic: ``True`` instead of a gate, for synthetic tests and fixtures only; recorded as
            ``wp8_screens_applied = False``.
        formation_session: The formation session of this rebalance; REQUIRED with a gate, whose
            decision date must equal it.

    Returns:
        An available outcome with legs and both weight sets, or (P7) an ``unavailable`` outcome
        with ``reason_code unknown``, sorted detail codes and no legs, weights or ranking. The
        sample is never filled with other names.

    Raises:
        FactorError: ``EXACT_PATH_REQUIRED`` for float64 signals (D53); ``WP8_GATE_REQUIRED``;
            ``WP8_GATE_DATE_MISMATCH``; ``WP8_GATE_UNIVERSE_MISMATCH``; ``SCHEMA_ERROR`` for a bad
            ``universe_count``, ids or signals; ``MIXED_NUMBER_TYPES``.
    """
    resolved = resolve_gate(gate, synthetic=synthetic)
    _validated_exact_signals(signals)
    if isinstance(universe_count, bool) or not isinstance(universe_count, int):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR, f"universe_count must be an int, got {universe_count!r}"
        )
    records: Mapping[str, ExclusionRecord] = {}
    if resolved is not None:
        if not _is_plain_date(formation_session):
            raise FactorError(
                FactorErrorCode.WP8_GATE_DATE_MISMATCH,
                "a WP8 gate can only be checked against the formation session of the call: pass "
                f"formation_session (a datetime.date), got {formation_session!r}",
            )
        resolved.require_decision_date(formation_session)
        if universe_count != resolved.universe_count:
            raise FactorError(
                FactorErrorCode.WP8_GATE_UNIVERSE_MISMATCH,
                f"universe_count {universe_count} is not the gate's universe size "
                f"{resolved.universe_count} (D54)",
            )
        stray = sorted(set(signals) - set(resolved.universe_ids))
        if stray:
            raise FactorError(
                FactorErrorCode.WP8_GATE_UNIVERSE_MISMATCH,
                f"ranked names must belong to the gate's universe U (D54): {stray[:5]}",
            )
        records = resolved.pre_exclusions
    ranked_signals = {name: value for name, value in signals.items() if name not in records}
    eligible = len(ranked_signals)
    needed = eligible + len(records)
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
    screens = MappingProxyType(dict(records))
    post_screen = universe_count - len(records)
    k = leg_size(eligible)
    details: list[UnavailableDetail] = []
    if k < MIN_NAMES_PER_LEG:
        details.append(UnavailableDetail.BELOW_MIN_LEG_NAMES)
    if eligible < MIN_TOTAL_NAMES:
        details.append(UnavailableDetail.BELOW_MIN_TOTAL_NAMES)
    applied = resolved is not None
    spec_hash = None if resolved is None else resolved.calibration_spec_sha256
    decision_date = None if resolved is None else resolved.decision_date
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
            calibration_spec_sha256=spec_hash,
            wp8_decision_date=decision_date,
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
        calibration_spec_sha256=spec_hash,
        wp8_decision_date=decision_date,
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
class StaleMark(Generic[N]):
    """A stale mark of a leg name whose holding-month close is missing but not terminal (D68).

    D68 (user sign-off): the close of a ranked leg name at the end of the holding month is missing
    for a reason that is NOT a terminal event (a halt, a vendor gap): the position is marked at its
    last valid close in or before the holding month and flagged stale (WP3 C10); if the data end
    (no later quote) it is a terminal event and :class:`TerminalEvent` (D55) applies instead.
    The caller supplies the evidence; all prices are on the same split-adjusted basis.

    ``last_valid_session`` is the session of the last valid close, ``last_valid_close`` that close,
    ``start_close`` the close at the formation date (the start of the holding month; needed for the
    return, like :attr:`TerminalEvent.start_close`) and ``dividends_before`` the cash dividends per
    share that went ex after the formation close up to and including ``last_valid_session`` (a
    stated zero is a fact, not a missing value). The holding return is
    ``(last_valid_close + dividends_before) / start_close - 1`` ([G p.8] one-period total return,
    no reinvestment, same as P1).
    """

    last_valid_session: date
    last_valid_close: N
    start_close: N
    dividends_before: N

    def __post_init__(self) -> None:
        if not _is_plain_date(self.last_valid_session):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"stale mark last_valid_session must be a date, got {self.last_valid_session!r}",
            )
        common_kind(
            [self.start_close, self.last_valid_close, self.dividends_before], "stale mark numbers"
        )
        if not (is_positive_finite(self.start_close) and is_positive_finite(self.last_valid_close)):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "stale mark start_close and last_valid_close must be positive and finite",
            )
        if not (is_finite(self.dividends_before) and self.dividends_before >= 0):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "stale mark dividends_before must be finite and non-negative "
                "(state an explicit 0 if none were paid)",
            )

    def holding_return(self) -> N:
        """``(last_valid_close + dividends_before) / start_close - 1`` (D68)."""
        return (self.last_valid_close + self.dividends_before) / self.start_close - 1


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
class StaleExposure(Generic[N]):
    """A leg name marked at its last valid close, flagged stale (D68), with its weights."""

    security_id: str
    leg: LegName
    #: Weight in the economic factor spread (``+1/k`` winner, ``-1/k`` loser).
    economic_weight: Fraction
    #: Weight in the funded research portfolio (``+1/(2k)`` winner, ``-1/(2k)`` loser).
    funded_weight: Fraction
    #: The [G p.7] reason of the missing holding return (``unknown`` when the entry is absent).
    missing_reason: MissingReason
    mark: StaleMark[N]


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

    Stale marks (D68): a leg name whose holding-month close is missing but not terminal enters at
    its last valid close and is listed in ``stale_marks``; the result is resolved (a headline
    exists) but every stale mark is flagged and counted (:attr:`stale_mark_count`), to be published
    each month.
    """

    path: ReturnPath
    resolved: LegReturns[N] | None
    terminal_scenarios: tuple[TerminalScenario[N], ...] = ()
    terminal_exposure: tuple[TerminalExposure[N], ...] = ()
    stale_marks: tuple[StaleExposure[N], ...] = ()

    @property
    def stale_mark_count(self) -> int:
        """Number of leg names marked at a stale last valid close this month (D68)."""
        return len(self.stale_marks)

    @property
    def stale_mark_count_winners(self) -> int:
        """Stale-marked names in the winner leg (D68)."""
        return sum(1 for e in self.stale_marks if e.leg is LegName.WINNER)

    @property
    def stale_mark_count_losers(self) -> int:
        """Stale-marked names in the loser leg (D68)."""
        return sum(1 for e in self.stale_marks if e.leg is LegName.LOSER)

    @property
    def stale_gross_economic(self) -> Fraction:
        """Sum of the absolute economic-spread weights of the stale-marked names (D68)."""
        return sum((abs(e.economic_weight) for e in self.stale_marks), Fraction(0))

    @property
    def stale_gross_funded(self) -> Fraction:
        """Sum of the absolute funded-portfolio weights of the stale-marked names (D68)."""
        return sum((abs(e.funded_weight) for e in self.stale_marks), Fraction(0))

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


@dataclass(frozen=True)
class UnavailableMonth:
    """A holding month whose rebalance is unavailable: the academic factor return is MISSING (D63).

    D63 (user sign-off, WP9 U1): on the academic path the month's factor return is missing, never
    zero and never carried from another month; comparisons skip it. The marker holds no number on
    purpose. ``reason_code`` is ``unknown`` and ``details`` are the sorted detail codes of the
    unavailable rebalance (P7, D56). The account path is a separate WP3 work package (D69).
    """

    formation_month: int
    holding_month: int
    reason_code: MissingReason
    details: tuple[UnavailableDetail, ...]
    path: ReturnPath = ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS

    def __post_init__(self) -> None:
        ordered = tuple(sorted(set(self.details), key=lambda d: d.value))
        if (
            self.reason_code is not MissingReason.UNKNOWN
            or not self.details
            or ordered != self.details
            or self.holding_month != self.formation_month + 1
        ):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "an unavailable month needs reason_code unknown (P7), non-empty sorted unique "
                "detail codes and holding_month = formation_month + 1",
            )


def _in_calendar_month(value: date, month: int) -> bool:
    return month_ordinal(value.year, value.month) == month


def holding_period_returns(
    outcome: RebalanceOutcome,
    returns: Mapping[str, N | MissingMonth],
    *,
    holding_month: int | None = None,
    terminal_events: Mapping[str, TerminalEvent[N]] | None = None,
    stale_marks: Mapping[str, StaleMark[N]] | None = None,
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
    no headline return is chosen (see :class:`HoldingPeriodReturns`).

    Stale marks (D68). A leg name whose return is missing (any reason except ``terminated``, or
    absent) and that has a caller-supplied :class:`StaleMark` is marked at its last valid close in
    or before the holding month, flagged stale and counted on the result; its return is
    ``(last_valid_close + dividends_before)/start_close - 1``. A stale mark is a resolved value,
    so the headline stays defined unless a terminal exposure is also present. A missing return with
    neither a terminal event nor a stale mark still raises ``MISSING_HOLDING_RETURN``. Events and
    marks of names outside the legs are not used.

    Args:
        outcome: The available rebalance.
        returns: Holding-month returns of the leg names, or :class:`MissingMonth` markers.
        holding_month: Ordinal of the holding month t; REQUIRED when ``terminal_events`` or
            ``stale_marks`` are supplied, to check their dates (review m6, D68).
        terminal_events: Terminal events by id (D55); an event's effective date must lie in the
            holding month.
        stale_marks: Stale marks by id (D68); the last valid session must lie in the holding month
            or before it, and not before the formation month (and not before the formation session
            when the outcome carries the gate's decision date).

    Raises:
        FactorError: ``REBALANCE_UNAVAILABLE`` (use :func:`academic_holding_result` to get an
            :class:`UnavailableMonth` instead); ``MISSING_HOLDING_RETURN`` if a winner or a loser
            has no return, no terminal event and no stale mark (never dropped, never zero);
            ``TERMINAL_EVENT_OUTSIDE_HOLDING_MONTH``; ``STALE_MARK_OUTSIDE_WINDOW``;
            ``SCHEMA_ERROR`` for a terminal event or stale mark next to a valid return, a stale
            mark next to a ``terminated`` return, a terminal event and a stale mark of one name, a
            missing ``holding_month`` and non-finite returns; ``MIXED_NUMBER_TYPES``.
    """
    if outcome.winners is None or outcome.losers is None:
        raise FactorError(
            FactorErrorCode.REBALANCE_UNAVAILABLE,
            "no legs exist for an unavailable rebalance (P7), so there is no holding return",
        )
    events: Mapping[str, TerminalEvent[N]] = terminal_events or {}
    marks: Mapping[str, StaleMark[N]] = stale_marks or {}
    for event_name, supplied in events.items():
        if not isinstance(event_name, str) or not isinstance(supplied, TerminalEvent):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"terminal_events must map ids to TerminalEvent, got {event_name!r}: {supplied!r}",
            )
    for mark_name, supplied_mark in marks.items():
        if not isinstance(mark_name, str) or not isinstance(supplied_mark, StaleMark):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"stale_marks must map ids to StaleMark, got {mark_name!r}: {supplied_mark!r}",
            )
    # the holding month is only read to check the dates of events and marks
    month_t = _require_holding_month(holding_month) if (events or marks) else 0
    win_ids: tuple[str, ...] = tuple(outcome.winners)
    lose_ids: tuple[str, ...] = tuple(outcome.losers)
    values: dict[str, N] = {}
    terminal_names: list[str] = []
    stale_names: list[str] = []
    stale_reasons: dict[str, MissingReason] = {}
    for name in [*win_ids, *lose_ids]:
        entry = returns.get(name)
        event = events.get(name)
        mark = marks.get(name)
        missing = entry is None or isinstance(entry, MissingMonth)
        terminated = isinstance(entry, MissingMonth) and entry.reason is MissingReason.TERMINATED
        if event is not None and mark is not None:
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"{name} has both a terminal event and a stale mark: a missing close is either a "
                "terminal event (D55) or a stale mark (D68), never both",
            )
        if event is not None:
            if not (entry is None or terminated):
                raise FactorError(
                    FactorErrorCode.SCHEMA_ERROR,
                    f"{name} has a terminal event but its holding return is {entry!r}: a terminal "
                    "event needs a return that is missing with the reason terminated",
                )
            if not _in_calendar_month(event.effective_date, month_t):
                raise FactorError(
                    FactorErrorCode.TERMINAL_EVENT_OUTSIDE_HOLDING_MONTH,
                    f"{name}: the terminal event effective {event.effective_date.isoformat()} "
                    f"does not lie in the holding month ({_label(month_t)})",
                )
            terminal_names.append(name)
            continue
        if mark is not None:
            if not missing or terminated:
                raise FactorError(
                    FactorErrorCode.SCHEMA_ERROR,
                    f"{name} has a stale mark but its holding return is {entry!r}: a stale mark "
                    "(D68) needs a return that is absent or missing for a reason other than "
                    "terminated (a terminated name needs a TerminalEvent, D55)",
                )
            _check_stale_window(name, mark, month_t, outcome)
            stale_names.append(name)
            stale_reasons[name] = (
                entry.reason if isinstance(entry, MissingMonth) else MissingReason.UNKNOWN
            )
            continue
        if entry is None or isinstance(entry, MissingMonth):
            reason = "absent" if entry is None else entry.reason.value
            raise FactorError(
                FactorErrorCode.MISSING_HOLDING_RETURN,
                f"{name} has no return in the holding month ({reason}), no terminal event and no "
                "stale mark; the academic path has no convention for it, so nothing is dropped and "
                "nothing is set to zero (supply a TerminalEvent for a terminated name, D55, or a "
                "StaleMark for a halt or vendor gap, D68)",
            )
        values[name] = entry
    for value in values.values():
        if not is_finite(value):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                f"a holding return is not finite ({value!r}); it is never averaged",
            )
    used_events: dict[str, TerminalEvent[N]] = {name: events[name] for name in terminal_names}
    used_marks: dict[str, StaleMark[N]] = {name: marks[name] for name in stale_names}
    common_kind(
        [
            *values.values(),
            *(e.start_close for e in used_events.values()),
            *(m.start_close for m in used_marks.values()),
        ],
        "holding returns",
    )
    k = outcome.leg_size
    economic = outcome.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
    funded = outcome.weights_for(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
    for name in stale_names:
        values[name] = used_marks[name].holding_return()
    stale_exposure = tuple(
        StaleExposure(
            security_id=name,
            leg=LegName.WINNER if name in win_ids else LegName.LOSER,
            economic_weight=economic.weights[name],
            funded_weight=funded.weights[name],
            missing_reason=stale_reasons[name],
            mark=used_marks[name],
        )
        for name in sorted(stale_names)
    )
    if not terminal_names:
        return HoldingPeriodReturns(
            path=ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS,
            resolved=_leg_returns(values, win_ids, lose_ids, k),
            stale_marks=stale_exposure,
        )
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
        stale_marks=stale_exposure,
    )


def _require_holding_month(holding_month: int | None) -> int:
    """The holding month ordinal against which dated evidence (events, stale marks) is checked."""
    if isinstance(holding_month, bool) or not isinstance(holding_month, int):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR,
            "holding_month (an int month ordinal) is required when terminal events or stale marks "
            f"are supplied, to check their dates, got {holding_month!r}",
        )
    return holding_month


def _label(month: int) -> str:
    year, month_zero_based = divmod(month, 12)
    return f"{year:04d}-{month_zero_based + 1:02d}"


def _check_stale_window(
    name: str, mark: StaleMark[N], holding_month: int, outcome: RebalanceOutcome
) -> None:
    """The mark lies in the holding month or before it, and not before the formation (D68)."""
    session = mark.last_valid_session
    ordinal = month_ordinal(session.year, session.month)
    formation_month = holding_month - 1
    before_formation = outcome.wp8_decision_date is not None and session < outcome.wp8_decision_date
    if ordinal > holding_month or ordinal < formation_month or before_formation:
        raise FactorError(
            FactorErrorCode.STALE_MARK_OUTSIDE_WINDOW,
            f"{name}: the stale mark's last valid session {session.isoformat()} must lie in the "
            f"holding month ({_label(holding_month)}) or at the formation close, not after the "
            "holding month and not before the formation: a name without a valid formation close "
            "has no start close (U4, unresolved)",
        )


def academic_holding_result(
    outcome: RebalanceOutcome,
    returns: Mapping[str, N | MissingMonth],
    *,
    formation_month: int,
    terminal_events: Mapping[str, TerminalEvent[N]] | None = None,
    stale_marks: Mapping[str, StaleMark[N]] | None = None,
) -> HoldingPeriodReturns[N] | UnavailableMonth:
    """The academic result of one rebalance month, or the missing-month marker (D63, WP9 U1).

    An available rebalance gives :func:`holding_period_returns`; an unavailable one gives an
    :class:`UnavailableMonth` instead of raising, so the academic series records the month as
    MISSING (never zero, never carried) and comparisons skip it. :func:`holding_period_returns`
    keeps raising ``REBALANCE_UNAVAILABLE`` for direct misuse.

    Raises:
        FactorError: ``SCHEMA_ERROR`` for a bad month, ``WP8_GATE_DATE_MISMATCH`` if the outcome's
            gate decision date is not the formation session of ``formation_month``; see
            :func:`holding_period_returns`.
    """
    decision = formation_session(formation_month)
    if outcome.wp8_decision_date is not None and outcome.wp8_decision_date != decision:
        raise FactorError(
            FactorErrorCode.WP8_GATE_DATE_MISMATCH,
            f"the outcome was gated at {outcome.wp8_decision_date.isoformat()}, not at the "
            f"formation session {decision.isoformat()} of the month asked for",
        )
    if not outcome.available:
        return UnavailableMonth(
            formation_month=formation_month,
            holding_month=formation_month + 1,
            reason_code=MissingReason.UNKNOWN,  # P7: the reason code of every unavailable rebalance
            details=outcome.details,
        )
    return holding_period_returns(
        outcome,
        returns,
        holding_month=formation_month + 1,
        terminal_events=terminal_events,
        stale_marks=stale_marks,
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

    ``wp8_screens_applied`` (required, keyword-only; D54, review M1) records whether the outcome
    behind the targets went through a WP8 gate; ``calibration_spec_sha256`` is then the gate's spec
    hash. The three WP3 emitters (:meth:`wp3_target`, :meth:`wp3_target_entry`,
    :meth:`wp3_inputs_fragment`) refuse unscreened targets unless ``synthetic=True`` is passed.
    """

    decision_date: date
    formation_month: int
    holding_month: int
    portfolio_label: PortfolioLabel
    weights: Mapping[str, Fraction]
    path: ReturnPath = ReturnPath.NEXT_OPEN_EXECUTION
    wp8_screens_applied: bool = field(kw_only=True)
    calibration_spec_sha256: str | None = field(kw_only=True, default=None)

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
        if not isinstance(self.wp8_screens_applied, bool) or (
            self.wp8_screens_applied != (self.calibration_spec_sha256 is not None)
        ):
            raise FactorError(
                FactorErrorCode.SCHEMA_ERROR,
                "wp8_screens_applied must be a bool that is True exactly when the gate's "
                "calibration spec hash is recorded (D54)",
            )
        # a read-only copy: a caller's dict (or a later edit of it) can never change the target
        object.__setattr__(self, "weights", MappingProxyType(dict(self.weights)))

    def _require_screened(self, synthetic: bool) -> None:
        """Refuse unscreened targets unless ``synthetic=True`` (D54, review M1)."""
        _require_screened_or_synthetic(self.wp8_screens_applied, synthetic, "these targets")

    def wp3_target(self, *, synthetic: bool = False) -> Target:
        """The typed WP3 target (exact ``Fraction`` weights, ids sorted).

        Raises:
            FactorError: ``WP8_GATE_REQUIRED`` for unscreened targets unless ``synthetic=True``.
        """
        self._require_screened(synthetic)
        ordered = {name: self.weights[name] for name in sorted(self.weights)}
        return Target(self.decision_date.isoformat(), MappingProxyType(ordered))

    def wp3_target_entry(self, *, synthetic: bool = False) -> dict[str, object]:
        """One ``inputs.targets`` entry in the parsed-YAML shape of the WP3 scenario format.

        Raises:
            FactorError: ``NON_TERMINATING_WEIGHT`` if a weight has no finite decimal expansion;
                ``WP8_GATE_REQUIRED`` for unscreened targets unless ``synthetic=True``.
        """
        self._require_screened(synthetic)
        return {
            "decision_date": self.decision_date.isoformat(),
            "weights": {
                name: _terminating_decimal(self.weights[name]) for name in sorted(self.weights)
            },
        }

    def wp3_inputs_fragment(self, *, synthetic: bool = False) -> dict[str, object]:
        """``{"portfolio_label": ..., "targets": [entry]}`` for a WP3 scenario ``inputs`` block.

        Raises:
            FactorError: ``WP8_GATE_REQUIRED`` for unscreened targets unless ``synthetic=True``;
                see :meth:`wp3_target_entry`.
        """
        self._require_screened(synthetic)
        return {
            "portfolio_label": self.portfolio_label.value,
            "targets": [self.wp3_target_entry(synthetic=synthetic)],
        }


def _require_screened_or_synthetic(applied: bool, synthetic: bool, what: str) -> None:
    """``what`` needs a WP8-screened outcome unless the caller states ``synthetic=True`` (D54)."""
    if not isinstance(synthetic, bool):
        raise FactorError(
            FactorErrorCode.SCHEMA_ERROR, f"synthetic must be a bool, got {synthetic!r}"
        )
    if not applied and not synthetic:
        raise FactorError(
            FactorErrorCode.WP8_GATE_REQUIRED,
            f"{what} come from an outcome that no WP8 gate screened (D54): form the rebalance "
            "with a Wp8Gate, or pass synthetic=True for synthetic tests and fixtures only",
        )


def freeze_targets(
    outcome: RebalanceOutcome,
    *,
    formation_month: int,
    label: PortfolioLabel | str,
    synthetic: bool = False,
) -> FrozenTargets:
    """Freeze the target weights of one portfolio convention at the formation close.

    Refuses an outcome that no WP8 gate screened unless ``synthetic=True`` is passed (D54, review
    M1); the flag is a permission, not an assertion. A gated outcome must have been gated at the
    formation session of ``formation_month``.

    Raises:
        FactorError: ``REBALANCE_UNAVAILABLE`` (P7; U1: no exit target is invented for carried
            positions), ``UNKNOWN_PORTFOLIO_LABEL``, ``SCHEMA_ERROR`` for a bad month,
            ``WP8_GATE_REQUIRED`` (unscreened outcome, no ``synthetic=True``),
            ``WP8_GATE_DATE_MISMATCH`` (the gate's decision date is not the formation session).
        CalendarBoundsError: the formation month is outside the NYSE calendar bounds.
    """
    chosen = outcome.weights_for(label)
    decision = formation_session(formation_month)
    _require_screened_or_synthetic(outcome.wp8_screens_applied, synthetic, "targets")
    if outcome.wp8_decision_date is not None and outcome.wp8_decision_date != decision:
        raise FactorError(
            FactorErrorCode.WP8_GATE_DATE_MISMATCH,
            f"the outcome was gated at {outcome.wp8_decision_date.isoformat()}, not at the "
            f"formation session {decision.isoformat()} of formation month {formation_month}",
        )
    return FrozenTargets(
        decision_date=decision,
        formation_month=formation_month,
        holding_month=formation_month + 1,
        portfolio_label=chosen.label,
        weights=chosen.weights,
        wp8_screens_applied=outcome.wp8_screens_applied,
        calibration_spec_sha256=outcome.calibration_spec_sha256,
    )
