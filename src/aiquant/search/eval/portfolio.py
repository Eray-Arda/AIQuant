"""The portfolio stage: the frozen construction — legs, weights and the caps pipeline.

Design: ``specs/c3_design.md`` sections 3 (stage 5) and 4. The frozen portfolio specification is the
C3 fixture's ratified object (``tests/fixtures/hand/c3/SCHEMA.md`` section 6; escalation C3-A1):

``portfolio: top_bottom_quintile``, ``leg_rule: floor(N/5)``, ``leg_weight_max: 1/2``,
``gross_limit: 98/100``, ``instrument_weight_max: 1/10``, ``excess_to_cash: true``,
``min_per_leg: 4`` with ``min_per_leg_applies: false``, ``starting_equity: 100000``,
``cash_buffer: 2/100``.

`[G p.27]`: "The evaluator accepts only this compiled object and the **frozen portfolio
specification**." :func:`require_frozen_portfolio` refuses any other object with
``PORTFOLIO_RULE_NOT_FROZEN`` — a different rule is never interpreted, because a prose rationale
does not change the code path.

The legs, the weights and the caps come from the frozen layers: the caps pipeline is
:func:`aiquant.crypto.ledger.risk.apply_caps` (D102's order instrument → leg → gross, excess to
cash, no redistribution), the limits are :class:`aiquant.crypto.ledger.risk.RiskLimits` built from
the frozen crypto spec's ``risk.instrument_weight_max`` and ``accounting.cash_buffer_fraction``, and
the drift normalisation is the PB5 xsmom form (``w_i (1 + r_i) / growth``) the fixture's turnover
rows pin.

D128 is implemented as the fixture states it: a **computed** zero target means flat and exits at the
next fill; an **uncomputed** (skipped) name holds its realised position, and no target is created
for it. A cross-section whose leg rule yields ``floor(N/5) = 0`` names per leg leaves the rebalance
UNAVAILABLE: the previous book stands, nothing is traded (the fixture's declared probe, C3-A9).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from aiquant.crypto.ledger.radical import Weight
from aiquant.crypto.ledger.risk import RiskLimits, apply_caps
from aiquant.search.dsl import CompiledProgram
from aiquant.search.eval.errors import PortfolioRuleNotFrozenError
from aiquant.search.eval.scores import DecisionScores, ranked_cross_section

__all__ = [
    "FrozenPortfolioSpec",
    "Legs",
    "TargetOrder",
    "drifting_weights",
    "frozen_portfolio_specification",
    "legs_of",
    "require_frozen_portfolio",
    "require_frozen_program_block",
    "risk_limits_of",
    "turnover_of",
]


@dataclass(frozen=True, slots=True)
class FrozenPortfolioSpec:
    """The frozen portfolio specification (the fixture's ratified declaration, C3-A1)."""

    portfolio: str
    leg_rule: str
    leg_weight_max: Fraction
    gross_limit: Fraction
    instrument_weight_max: Fraction
    excess_to_cash: bool
    min_per_leg: int
    min_per_leg_applies: bool
    starting_equity: Fraction
    cash_buffer: Fraction

    @property
    def per_leg_divisor(self) -> int:
        """The leg rule's divisor: ``floor(N / 5)`` names per leg (PB5 E-PB5-7)."""
        return 5

    def per_leg(self, ranked_count: int) -> int:
        """The number of names in each leg of a cross-section of ``ranked_count`` names."""
        return ranked_count // self.per_leg_divisor


def frozen_portfolio_specification() -> FrozenPortfolioSpec:
    """The frozen portfolio object, constructed once from the fixture's ratified declaration."""
    return FrozenPortfolioSpec(
        portfolio="top_bottom_quintile",
        leg_rule="floor(N/5)",
        leg_weight_max=Fraction(1, 2),
        gross_limit=Fraction(98, 100),
        instrument_weight_max=Fraction(1, 10),
        excess_to_cash=True,
        min_per_leg=4,
        min_per_leg_applies=False,
        starting_equity=Fraction(100_000),
        cash_buffer=Fraction(2, 100),
    )


def require_frozen_portfolio(candidate: object) -> FrozenPortfolioSpec:
    """Accept only the frozen portfolio specification ([G p.27]).

    Args:
        candidate: the object the caller wants the evaluator to use.

    Returns:
        The frozen specification when ``candidate`` is exactly it.

    Raises:
        PortfolioRuleNotFrozenError: the object is not the frozen declaration (a different portfolio
            name, a different cap, a different leg rule, a look-alike built by hand).
    """
    frozen = frozen_portfolio_specification()
    if candidate != frozen:
        raise PortfolioRuleNotFrozenError(
            "the evaluator accepts only the frozen portfolio specification "
            f"({frozen.portfolio}, instrument cap {frozen.instrument_weight_max}, gross "
            f"{frozen.gross_limit}); got {candidate!r} — an unfrozen rule is refused, never "
            "interpreted ([G p.27])"
        )
    return frozen


def require_frozen_program_block(program: CompiledProgram, spec: FrozenPortfolioSpec) -> None:
    """The compiled program's declared block values must be the frozen ones ([G p.27]).

    A block declaring another ``portfolio`` or another ``gross_limit`` refuses; a block that
    declares neither is accepted (the frozen specification is the rule either way, and CR7 never
    defaults an absent key).

    Raises:
        PortfolioRuleNotFrozenError: a declared value differs from the frozen one.
    """
    block = program.block
    if block is None:
        return
    if block.portfolio is not None and block.portfolio != spec.portfolio:
        raise PortfolioRuleNotFrozenError(
            f"the compiled program declares portfolio={block.portfolio!r}; the frozen "
            f"specification is {spec.portfolio!r}"
        )
    if block.gross_limit is not None:
        declared = Fraction(block.gross_limit)
        if declared != spec.gross_limit:
            raise PortfolioRuleNotFrozenError(
                f"the compiled program declares gross_limit={block.gross_limit}; the frozen "
                f"specification is {spec.gross_limit} (PD21's 2 % cash buffer under [G p.19]'s "
                "gross limit 1.0)"
            )


def risk_limits_of(spec: FrozenPortfolioSpec, *, instrument_weight_max: Fraction) -> RiskLimits:
    """The frozen caps pipeline's limits (PD21/PB4; the caps order is D102's).

    ``instrument_weight_max`` is passed in from the frozen crypto spec's
    ``risk.instrument_weight_max`` (the same value the fixture declares) so the evaluator cannot
    quietly loosen the [G p.19] cap.
    """
    if instrument_weight_max != spec.instrument_weight_max:
        raise PortfolioRuleNotFrozenError(
            f"the instrument cap {instrument_weight_max} is not the frozen "
            f"{spec.instrument_weight_max} ([G p.19]: cap each instrument at 10 % of equity)"
        )
    return RiskLimits(
        instrument_weight_max=instrument_weight_max,
        leg_weight_max=spec.leg_weight_max,
        gross_target=spec.gross_limit,
        gross_hard_max=Fraction(1),
        cash_buffer_fraction=spec.cash_buffer,
        book="xsmom",
    )


@dataclass(frozen=True, slots=True)
class TargetOrder:
    """One name's target for one decision: a weight, or ``None`` when no target was created."""

    instrument_id: str
    target_weight: Fraction | None
    computed: bool
    reason: str | None

    def as_text(self) -> str:
        """``instrument=weight`` (or ``instrument=None(reason)``) for a deterministic record."""
        if self.target_weight is None:
            return f"{self.instrument_id}=None({self.reason})"
        return f"{self.instrument_id}={self.target_weight}"


@dataclass(frozen=True, slots=True)
class Legs:
    """One decision's legs, targets and the availability of the rebalance."""

    decision_iso: str
    ranked_count: int
    per_leg: int
    long_leg: tuple[str, ...]
    short_leg: tuple[str, ...]
    available: bool
    unavailable_reason: str | None
    targets: tuple[TargetOrder, ...]
    instrument_excess: Fraction
    leg_excess: Fraction
    gross_excess: Fraction
    excess_to_cash: Fraction
    target_gross: Fraction

    def target_of(self, instrument_id: str) -> Fraction | None:
        """One name's target weight (``None`` when no target exists for it)."""
        for order in self.targets:
            if order.instrument_id == instrument_id:
                return order.target_weight
        return None

    @property
    def target_weights(self) -> Mapping[str, Fraction]:
        """The numeric targets (names with no target are absent: they hold, D128)."""
        return {
            order.instrument_id: order.target_weight
            for order in self.targets
            if order.target_weight is not None
        }


def legs_of(scores: DecisionScores, spec: FrozenPortfolioSpec) -> Legs:
    """The frozen construction of one decision's book ([G p.19]; PD5; C3-A9).

    The cross-section is ranked by score descending with the PD5 id tie-break; ``k = floor(N/5)``
    names per leg; each leg carries ``leg_weight_max`` (1/2) in total, equal within the leg; the
    caps pipeline (instrument 1/10 → leg 1/2 → gross 98/100) applies **after** scaling with the
    excess to cash. ``k = 0`` leaves the rebalance unavailable and the previous book standing.
    """
    ranked = ranked_cross_section(scores)
    ranked_count = len(ranked)
    per_leg = spec.per_leg(ranked_count)
    targets: list[TargetOrder] = []
    for cell in scores.cells:
        if cell.included and cell.score_value is not None:
            targets.append(
                TargetOrder(
                    instrument_id=cell.instrument_id,
                    target_weight=Fraction(0),
                    computed=True,
                    reason=None,
                )
            )
        else:
            targets.append(
                TargetOrder(
                    instrument_id=cell.instrument_id,
                    target_weight=None,
                    computed=False,
                    reason=cell.reason,
                )
            )
    if per_leg == 0:
        return Legs(
            decision_iso=scores.decision_iso,
            ranked_count=ranked_count,
            per_leg=0,
            long_leg=(),
            short_leg=(),
            available=False,
            unavailable_reason="leg_rule_yields_zero_names_per_leg",
            targets=tuple(targets),
            instrument_excess=Fraction(0),
            leg_excess=Fraction(0),
            gross_excess=Fraction(0),
            excess_to_cash=Fraction(0),
            target_gross=Fraction(0),
        )
    long_leg = tuple(name for name, _ in ranked[:per_leg])
    short_leg = tuple(name for name, _ in ranked[-per_leg:])
    weights: dict[str, Fraction] = {}
    per_name = spec.leg_weight_max / per_leg
    for name in long_leg:
        weights[name] = per_name
    for name in short_leg:
        weights[name] = -per_name
    limits = RiskLimits(
        instrument_weight_max=spec.instrument_weight_max,
        leg_weight_max=spec.leg_weight_max,
        gross_target=spec.gross_limit,
        gross_hard_max=Fraction(1),
        cash_buffer_fraction=spec.cash_buffer,
        book="xsmom",
    )
    capped = apply_caps(weights, limits)
    final: Mapping[str, Fraction] = {
        name: _rational(weight, what=f"the capped target of {name}")
        for name, weight in capped.final.weights.items()
    }
    targets = [
        TargetOrder(
            instrument_id=order.instrument_id,
            target_weight=final.get(order.instrument_id, Fraction(0)) if order.computed else None,
            computed=order.computed,
            reason=order.reason,
        )
        for order in targets
    ]
    return Legs(
        decision_iso=scores.decision_iso,
        ranked_count=ranked_count,
        per_leg=per_leg,
        long_leg=long_leg,
        short_leg=short_leg,
        available=True,
        unavailable_reason=None,
        targets=tuple(targets),
        instrument_excess=_rational(capped.instrument_excess, what="the instrument-cap excess"),
        leg_excess=_rational(capped.leg_excess, what="the leg-cap excess"),
        gross_excess=_rational(capped.gross_excess, what="the gross-cap excess"),
        excess_to_cash=_rational(capped.excess_to_cash, what="the excess to cash"),
        target_gross=_rational(capped.final.gross, what="the target gross"),
    )


def _rational(value: Weight, *, what: str) -> Fraction:
    """A weight as an exact rational.

    The frozen long-short construction is rational by definition (the fixture's weights, caps and
    excesses are fractions); a weight carrying a surd means the construction was changed, so it
    refuses rather than rounding an invented number into a book.

    Raises:
        PortfolioRuleNotFrozenError: the weight is irrational.
    """
    if isinstance(value, Fraction):
        return value
    rational = value.rational_value
    if rational is None:
        raise PortfolioRuleNotFrozenError(
            f"{what} is irrational ({value!r}); the frozen portfolio construction's weights are "
            "exact rationals"
        )
    return rational


def drifting_weights(
    previous_targets: Mapping[str, Fraction], day_returns: Mapping[str, Fraction]
) -> Mapping[str, Fraction]:
    """The pre-trade weights: the previous targets drifted by the day's returns, normalised.

    The PB5 xsmom form the fixture's turnover rows pin (R12): ``w_i (1 + r_i) / growth`` with
    ``growth = 1 + sum(w_i r_i)``. A missing return for a held name is refused by the caller (a held
    book is never valued at an invented price).

    Raises:
        ZeroDivisionError: the book's growth factor is exactly zero.
    """
    growth = Fraction(1)
    for name, weight in previous_targets.items():
        growth += weight * day_returns.get(name, Fraction(0))
    if growth == 0:
        raise ZeroDivisionError("a book whose growth factor is zero cannot be reweighted")
    return {
        name: weight * (Fraction(1) + day_returns.get(name, Fraction(0))) / growth
        for name, weight in previous_targets.items()
        if weight != 0
    }


def turnover_of(
    pretrade_weights: Mapping[str, Fraction], targets: Mapping[str, Fraction]
) -> Fraction:
    """``sum |target - pretrade|`` over the names that carry a target ([G p.18]; R12).

    A name with no target (a skipped name holding its position, D128) contributes nothing: nothing
    trades for it, so its turnover term is exactly zero — not a substituted zero weight.
    """
    return sum(
        (abs(weight - pretrade_weights.get(name, Fraction(0))) for name, weight in targets.items()),
        Fraction(0),
    )


def frozen_targets_text(legs: Sequence[Legs]) -> str:
    """A deterministic text of the legs and targets (used by the two-run hash equality test)."""
    return "\n".join(
        f"{leg.decision_iso} k={leg.per_leg} L={','.join(leg.long_leg)} "
        f"S={','.join(leg.short_leg)} " + " ".join(order.as_text() for order in leg.targets)
        for leg in legs
    )
