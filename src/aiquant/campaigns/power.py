"""The PD50 power cells: recovery, the Clopper-Pearson interval and the pass rule.

[G p.25]: "Plant several strengths, including zero, weak and stronger effects, across more than one
holding horizon … Choose a minimum economically relevant net effect and document the sample size
supporting its recovery. Suggested target: at least 80 % recovery at the preregistered relevant
effect, with a confidence interval. Do not require every realization of a weak planted signal to
pass."

PD46 preregisters the relevant effect as **1x MERNE** and freezes the grid
({0, 0.5, 1, 2, 4} x MERNE over the 1- and 5-day horizons); PD50 fixes 100 runs per cell and the
Clopper-Pearson interval. The controller's ratification **C6-A2** makes the criterion the **point
estimate >= 0.80** at the preregistered relevant effect per cell, with the interval reported and its
floor (0.65) recorded as context: at 100 runs ``LB(80) = 0.7227997503290864 > 0.65``, so the floor
cannot bind and is not the test.

The interval is the project's one-sided 95 % convention ([G p.25]'s 95 %/5 % pair, the same the C2
gate uses; PD33), solved exactly by bisection in 60-digit :mod:`decimal` - the arithmetic the C6
fixture re-derives independently (``lb_at_74``, ``lb_at_80``, the worked ``k = 84`` cell).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from typing import Any, Final

from aiquant.campaigns.bound import render_bound
from aiquant.search.stats.numeric import StatisticInputError

__all__ = [
    "CI_TAIL",
    "POWER_CELL_EVALUATIONS",
    "PowerCell",
    "PowerGrid",
    "PowerRule",
    "clopper_pearson_interval",
    "clopper_pearson_lower",
    "clopper_pearson_upper",
    "power_grid_from_spec",
    "power_rule_from_spec",
    "render_recovery",
]

#: The one-sided tail of every reported interval (the [G p.25] 95 %/5 % convention; PD50).
CI_TAIL: Final = Fraction(1, 20)

#: Bisection steps and working precision (the same order the C4 bound uses).
_PRECISION_DIGITS: Final[int] = 60
_BISECTION_STEPS: Final[int] = 240


def _tail_le(k: int, n: int, p: Decimal) -> Decimal:
    """``P(X <= k; n, p)`` evaluated as ``(1-p)^(n-k) * sum_{j<=k} C(n, j) p^j (1-p)^(k-j)``."""
    total = Decimal(0)
    for j in range(k + 1):
        total += Decimal(math.comb(n, j)) * p**j * (1 - p) ** (k - j)
    return (1 - p) ** (n - k) * total


def _tail_ge(k: int, n: int, p: Decimal) -> Decimal:
    """``P(X >= k; n, p)``, the complement of ``P(X <= k-1; n, p)``."""
    if k == 0:
        return Decimal(1)
    return 1 - _tail_le(k - 1, n, p)


def _bisect(*, target: Decimal, tail: Any, increasing: bool) -> Decimal:
    """Bisect ``(0, 1)`` for the root of ``tail(p) = target`` (``increasing`` in ``p`` or not)."""
    low, high = Decimal(0), Decimal(1)
    for _ in range(_BISECTION_STEPS):
        middle = (low + high) / 2
        value = tail(middle)
        above = value > target
        if above == increasing:
            high = middle
        else:
            low = middle
    return (low + high) / 2


def clopper_pearson_lower(k: int, n: int, *, tail: Fraction = CI_TAIL) -> Decimal:
    """The exact one-sided 95 % **lower** bound: the ``p`` solving ``P(X >= k; n, p) = tail``.

    ``k = 0`` gives exactly 0 (``P(X >= 0) = 1`` for every ``p``: the interval's lower end is the
    closed end of the parameter space, as the fixture's ``0.00`` cell records).

    Raises:
        StatisticInputError: ``n < 1``, or ``k`` outside ``0 .. n``.
    """
    _check(k, n)
    if k == 0:
        return Decimal(0)
    target = Decimal(tail.numerator) / Decimal(tail.denominator)
    with localcontext() as context:
        context.prec = _PRECISION_DIGITS
        return _bisect(target=target, tail=lambda p: _tail_ge(k, n, p), increasing=True)


def clopper_pearson_upper(k: int, n: int, *, tail: Fraction = CI_TAIL) -> Decimal:
    """The exact one-sided 95 % **upper** bound: the ``p`` solving ``P(X <= k; n, p) = tail``.

    ``k = n`` gives exactly 1 (the upper end of the parameter space).

    Raises:
        StatisticInputError: ``n < 1``, or ``k`` outside ``0 .. n``.
    """
    _check(k, n)
    if k == n:
        return Decimal(1)
    target = Decimal(tail.numerator) / Decimal(tail.denominator)
    with localcontext() as context:
        context.prec = _PRECISION_DIGITS
        return _bisect(target=target, tail=lambda p: _tail_le(k, n, p), increasing=False)


def _check(k: int, n: int) -> None:
    """Refuse an impossible count (a bound needs a real denominator)."""
    if n < 1:
        raise StatisticInputError("an interval needs at least one run")
    if not 0 <= k <= n:
        raise StatisticInputError(f"{k} successes in {n} runs is not an observable count")


def clopper_pearson_interval(
    k: int, n: int, *, tail: Fraction = CI_TAIL
) -> tuple[Decimal, Decimal]:
    """The two exact one-sided bounds: ``(lower, upper)``."""
    return (clopper_pearson_lower(k, n, tail=tail), clopper_pearson_upper(k, n, tail=tail))


def render_recovery(k: int, n: int) -> str:
    """The cell's recovery as the record's 2-decimal string (``0.84``, ``1.00``, ``0.00``).

    Raises:
        StatisticInputError: ``n < 1`` or an impossible count.
    """
    _check(k, n)
    value = (Decimal(k) / Decimal(n)).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
    return str(value)


def render_interval_end(bound: Decimal) -> str:
    """An interval end as the record's string: ``0.00``/``1.00`` at the ends, else 16 decimals."""
    if bound == 0:
        return "0.00"
    if bound == 1:
        return "1.00"
    return render_bound(bound)


@dataclass(frozen=True, slots=True)
class PowerRule:
    """PD50's pass rule, with C6-A2's ratification: the point estimate is the test."""

    point_recovery_min: Fraction
    ci_lower_bound_min: Fraction
    applies_at: str
    weaker_cells_informational: bool
    ci_floor_is_the_test: bool = False


def power_rule_from_spec(spec: Any) -> PowerRule:
    """The rule read from the spec's frozen leaves (no number is invented here)."""
    return PowerRule(
        point_recovery_min=Fraction(str(spec.value("power.pass_point_recovery_min"))),
        ci_lower_bound_min=Fraction(str(spec.value("power.pass_ci_lower_bound_min"))),
        applies_at="1x MERNE (the preregistered relevant effect of PD46)",
        weaker_cells_informational=bool(spec.value("power.weaker_cells_informational")),
        ci_floor_is_the_test=False,
    )


@dataclass(frozen=True, slots=True)
class PowerCell:
    """One (strength x horizon) cell: its runs, recovery, interval and verdict."""

    planted_multiple_of_merne: str
    horizon_days: int
    runs: int
    recovered: int
    recovery: str
    ci_lower: str
    ci_upper: str
    pass_rule_applies: bool
    passes: bool

    def to_record(self) -> dict[str, object]:
        """The cell as ``power.cells[]`` of the Gate C record (the schema's field set)."""
        return {
            "planted_multiple_of_merne": self.planted_multiple_of_merne,
            "horizon_days": self.horizon_days,
            "runs": self.runs,
            "recovery": self.recovery,
            "ci_lower": self.ci_lower,
            "ci_upper": self.ci_upper,
            "pass_rule_applies": self.pass_rule_applies,
        }


@dataclass(frozen=True, slots=True)
class PowerGrid:
    """The declared grid: the multipliers x the horizons, with the per-cell rule verdict."""

    cells: tuple[PowerCell, ...]
    rule: PowerRule
    runs_per_cell: int
    ci_method: str = "clopper_pearson"

    @property
    def pass_at_1x_merne(self) -> bool:
        """Whether every cell carrying the pass rule meets the point criterion (C6-A2)."""
        applicable = [cell for cell in self.cells if cell.pass_rule_applies]
        return bool(applicable) and all(cell.passes for cell in applicable)

    def to_record(self) -> dict[str, object]:
        """The ``power`` block of the Gate C record."""
        return {
            "runs_per_cell": self.runs_per_cell,
            "ci_method": self.ci_method,
            "pass_at_1x_merne": self.pass_at_1x_merne,
            "cells": [cell.to_record() for cell in self.cells],
        }

    def floor_context(self) -> dict[str, object]:
        """The C6-A2 context for the evidence file: the floor reported, not applied."""
        return {
            "ratification": "C6-A2",
            "criterion": "point estimate >= point_recovery_min at 1x MERNE per cell",
            "point_recovery_min": str(self.rule.point_recovery_min),
            "ci_lower_bound_min_recorded": str(self.rule.ci_lower_bound_min),
            "ci_lower_bound_min_is_the_test": self.rule.ci_floor_is_the_test,
            "why": "at 100 runs the point rule already requires k >= 80 and the interval's lower "
            "bound at 80 runs is 0.7227997503290864 > 0.65, so the floor can never bind; it is "
            "reported as context (the fixture's decision-boundary block)",
            "pass_requirement_scope": self.rule.applies_at,
            "weaker_cells_informational": self.rule.weaker_cells_informational,
        }


def _passes(recovered: int, runs: int, *, applies: bool, rule: PowerRule) -> bool:
    """The cell's verdict: the point estimate when the rule applies (C6-A2), else informational."""
    if not applies:
        return False
    return Fraction(recovered, runs) >= rule.point_recovery_min


def power_cell(
    multiplier_text: str,
    horizon_days: int,
    recovered: int,
    runs: int,
    *,
    rule: PowerRule,
) -> PowerCell:
    """One cell from its recovery count.

    Raises:
        StatisticInputError: an impossible count (C4's numeric refusals apply here too).
    """
    lower, upper = clopper_pearson_interval(recovered, runs)
    applies = Fraction(multiplier_text) == Fraction(1)
    return PowerCell(
        planted_multiple_of_merne=multiplier_text,
        horizon_days=horizon_days,
        runs=runs,
        recovered=recovered,
        recovery=render_recovery(recovered, runs),
        ci_lower=render_interval_end(lower),
        ci_upper=render_interval_end(upper),
        pass_rule_applies=applies,
        passes=_passes(recovered, runs, applies=applies, rule=rule),
    )


def power_grid_from_spec(spec: Any, recovery_counts: Mapping[tuple[str, int], int]) -> PowerGrid:
    """The whole grid from the spec's frozen shape and the measured recovery counts.

    Args:
        spec: the loaded search spec.
        recovery_counts: ``(multiplier text, horizon days) -> recovered runs``; a missing cell is a
            measurement that does not exist yet and refuses rather than defaulting to zero.

    Raises:
        KeyError: a declared cell has no recovery count.
        StatisticInputError: a count is impossible for its cell size.
    """
    multipliers: Sequence[Any] = spec.value("merne.power_grid_multipliers")
    horizons: Sequence[Any] = spec.value("merne.power_horizons_days")
    runs_per_cell = int(spec.value("power.runs_per_cell"))
    rule = power_rule_from_spec(spec)
    cells: list[PowerCell] = []
    for multiplier in multipliers:
        text = str(multiplier)
        for horizon in horizons:
            key = (text, int(horizon))
            if key not in recovery_counts:
                raise KeyError(f"no recovery count for the cell {key}: a cell is never valued at 0")
            cells.append(
                power_cell(text, int(horizon), int(recovery_counts[key]), runs_per_cell, rule=rule)
            )
    return PowerGrid(
        cells=tuple(cells), rule=rule, runs_per_cell=runs_per_cell, ci_method="clopper_pearson"
    )


#: The documented sample size supporting a cell's recovery ([G p.25]; PD50's cell size).
POWER_CELL_EVALUATIONS: Final = "100 runs per cell (PD50)"
