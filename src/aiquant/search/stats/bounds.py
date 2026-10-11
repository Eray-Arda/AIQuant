"""The one-sided 95 % binomial (Clopper-Pearson) upper bound on the campaign error ([G p.25, 35]).

[G p.25]: "Require the one-sided 95% binomial upper bound on campaign false-promotion probability to
be <= 5%"; "If a failure occurs, calculate the bound rather than treating the whole exercise as
automatically passed or failed by intuition"; and "zero observed failures does not mean zero risk"
-- with zero failures in 100 campaigns the bound is ``1 - 0.05**(1/100)``, approximately 2.95 %.

The bound is **computed**, never counted from the observed failure count: ``b(k)`` solves ``P(X <=
k; n = 100, p) = 0.05`` for ``X ~ Binomial(n, p)``, which is the 0.95 quantile of ``Beta(k + 1, n -
k)``. The implementation solves the polynomial ``P(X <= k; p) = (1 - p)**(n - k) * R_k(p)`` (with
``R_k(p) = sum_{j<=k} C(n, j) p**j (1-p)**(k-j)`` expanded in ``p``) by bisection in 60-digit
:mod:`decimal`, so the arithmetic is the fixture's own and the closed form for ``k = 0`` is an
independent cross-check (:func:`closed_form_bound_zero_failures`).

The gate is decided **per design** (PD38; ``certification.decided_per_design``): the pooled row is
reported for information only and a pooled pass cannot rescue a failing design."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from typing import Final

from aiquant.search.stats.numeric import StatisticInputError
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "BISECTION_STEPS",
    "BOUND_PRECISION_DIGITS",
    "CampaignBound",
    "campaign_error_bound",
    "closed_form_bound_zero_failures",
    "pooled_bound",
]

#: Digits of working precision for the bisection (the fixture's own re-derivation used 50).
BOUND_PRECISION_DIGITS: Final[int] = 60

#: Bisection steps: 240 halvings of (0, 1) at 60 digits settle far below the last stored digit.
BISECTION_STEPS: Final[int] = 240

VERDICT_MEETS_THE_REQUIREMENT: Final[str] = "pass"
VERDICT_OVER_THE_REQUIREMENT: Final[str] = "fail"


def _binomial_tail(k: int, n: int, p: Decimal) -> Decimal:
    """``P(X <= k; n, p)`` in the working precision, evaluated as ``(1-p)^(n-k) * R_k(p)``."""
    total = Decimal(0)
    for j in range(k + 1):
        total += Decimal(math.comb(n, j)) * p**j * (1 - p) ** (k - j)
    return (1 - p) ** (n - k) * total


def campaign_error_bound(
    failures: int, campaigns: int, *, parameters: C4Parameters
) -> CampaignBound:
    """The one-sided 95 % upper bound on the false-promotion probability ([G p.25]).

    Args:
        failures: the observed number of campaigns with at least one promotion (``I_b = 1``, PD49).
        campaigns: the number of independent certification campaigns for this design.
        parameters: the frozen C4 values (the 5 % requirement and the per-design rule).

    Returns:
        The :class:`CampaignBound` with the computed bound, its 4-dp percentage and the verdict.

    Raises:
        StatisticInputError: ``campaigns < 1`` or ``failures`` outside ``0 .. campaigns``.
    """
    if campaigns < 1:
        raise StatisticInputError("a bound needs at least one campaign")
    if not 0 <= failures <= campaigns:
        raise StatisticInputError(
            f"{failures} failures in {campaigns} campaigns is not an observable count"
        )
    alpha = parameters.campaign_error_upper_95_max
    with localcontext() as context:
        context.prec = BOUND_PRECISION_DIGITS
        target = Decimal(alpha.numerator) / Decimal(alpha.denominator)
        low, high = Decimal(0), Decimal(1)
        for _ in range(BISECTION_STEPS):
            middle = (low + high) / 2
            if _binomial_tail(failures, campaigns, middle) > target:
                low = middle
            else:
                high = middle
        bound = (low + high) / 2
    percent = bound * 100
    return CampaignBound(
        failures=failures,
        campaigns=campaigns,
        alpha=alpha,
        bound=bound,
        percent_text=str(percent.quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)),
        verdict=(
            VERDICT_MEETS_THE_REQUIREMENT if bound <= target else VERDICT_OVER_THE_REQUIREMENT
        ),
        role="per_design",
        decided_per_design=parameters.decided_per_design,
    )


def pooled_bound(failures: int, campaigns: int, *, parameters: C4Parameters) -> CampaignBound:
    """The pooled bound: reported for information only, never a decision (PD38).

    The same arithmetic with ``certification.decided_per_design`` carried as ``False`` for this row
    and the frozen role text: "a pooled pass cannot rescue a failing design"."""
    per_design = campaign_error_bound(failures, campaigns, parameters=parameters)
    return CampaignBound(
        failures=per_design.failures,
        campaigns=per_design.campaigns,
        alpha=per_design.alpha,
        bound=per_design.bound,
        percent_text=per_design.percent_text,
        verdict=per_design.verdict,
        role=parameters.pooled_bound_role,
        decided_per_design=False,
    )


def closed_form_bound_zero_failures(campaigns: int, *, alpha: Fraction) -> Decimal:
    """``1 - alpha**(1/n)``: the closed form of the zero-failure bound ([G p.25]).

    Used as an independent cross-check of :func:`campaign_error_bound` at ``k = 0``; the gate itself
    always goes through the general polynomial solve, so a campaign's bound never depends on which
    of the two paths a caller happens to reach.

    Raises:
        StatisticInputError: ``campaigns < 1`` or ``alpha`` outside ``(0, 1)``.
    """
    if campaigns < 1:
        raise StatisticInputError("a bound needs at least one campaign")
    if not 0 < alpha < 1:
        raise StatisticInputError(f"a tail probability lies in (0, 1), got {alpha}")
    with localcontext() as context:
        context.prec = BOUND_PRECISION_DIGITS
        target = Decimal(alpha.numerator) / Decimal(alpha.denominator)
        return 1 - target ** (Decimal(1) / Decimal(campaigns))


@dataclass(frozen=True, slots=True)
class CampaignBound:
    """A computed campaign-error bound: the count, the value, its percentage and the verdict."""

    failures: int
    campaigns: int
    alpha: Fraction
    bound: Decimal
    percent_text: str
    verdict: str
    role: str
    decided_per_design: bool

    @property
    def bound_float(self) -> float:
        """The bound as a float (for reports that carry floats; the Decimal is the record)."""
        return float(self.bound)

    @property
    def passed(self) -> bool:
        """Whether the bound is inside the [G p.25] requirement (``<= 5 %``)."""
        return self.verdict == VERDICT_MEETS_THE_REQUIREMENT
