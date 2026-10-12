"""The PD49 calibration margin, read per the controller's ratification **C6-A1**.

PD49: "on calibration seeds, zero promotions across the 20 calibration campaigns per design (the
bound has margin) AND the power curve reaches its PD50 target at 1x MERNE". PD49 names no *margin
quantity*, and the candidates disagree (the fixture's escalation): 0 of 20 → 13.9108 %, 0 of 80
pooled → 3.6754 %, 0 of 100 → 2.9513 %.

**C6-A1 (implemented here)**: the margin is the certified bound's headroom **evaluated at the
design's declared certification size (100)**: ``bound(failures at n = 100) <= 0.05`` with
``margin = 0.05 - bound`` recorded. The calibration phase (20 campaigns per design) demonstrates
**zero promotions on calibration seeds** - process integrity - and does **not** carry the bound
test: an n = 20 bound is 13.9108 % by construction and cannot demonstrate the 5 % ceiling. The
fixture records all three sizes for the record; this module records them as informational.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from fractions import Fraction
from typing import Any, Final

from aiquant.campaigns.bound import render_bound
from aiquant.search.stats.bounds import campaign_error_bound, closed_form_bound_zero_failures
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "CALIBRATION_ACCEPTANCE",
    "CalibrationMargin",
    "calibration_margin",
    "declared_certification_size",
]

#: The PD49 acceptance, stated once (the record quotes it).
CALIBRATION_ACCEPTANCE: Final = (
    "zero_promotions_across_the_20_calibration_campaigns_per_design_and_the_power_target_at_1x_"
    "merne_before_FROZEN_v1"
)


def declared_certification_size(spec: Any) -> int:
    """The design's declared certification size ([G p.35] ``fresh_null_campaigns_per_design``)."""
    return int(spec.value("certification.fresh_null_campaigns_per_design"))


@dataclass(frozen=True, slots=True)
class CalibrationMargin:
    """The C6-A1 margin: the calibrated headroom at the declared size, plus the recorded sizes."""

    designs: tuple[str, ...]
    calibration_campaigns_per_design: int
    promotions_observed: int
    mean_i_b: Fraction
    zero_promotions: bool
    declared_certification_size: int
    margin_bound_upper_95: str
    margin: str
    margin_pp: str
    margin_meets_the_ceiling: bool
    informational_sizes: tuple[tuple[int, str], ...]

    @property
    def passes(self) -> bool:
        """The calibration acceptance: zero promotions **and** the declared-size margin holds."""
        return self.zero_promotions and self.margin_meets_the_ceiling

    def to_record(self) -> dict[str, object]:
        """The calibration block as the record carries it (before ``FROZEN_v1``)."""
        return {
            "acceptance": CALIBRATION_ACCEPTANCE,
            "designs": list(self.designs),
            "calibration_campaigns_per_design": self.calibration_campaigns_per_design,
            "promotions_observed": self.promotions_observed,
            "mean_i_b": str(self.mean_i_b),
            "zero_promotions": self.zero_promotions,
            "declared_certification_size": self.declared_certification_size,
            "margin_bound_upper_95": self.margin_bound_upper_95,
            "margin": self.margin,
            "margin_pp": self.margin_pp,
            "margin_meets_the_ceiling": self.margin_meets_the_ceiling,
            "informational_sizes": [
                {"campaigns": size, "bound_upper_95": bound}
                for size, bound in self.informational_sizes
            ],
            "ratification": "C6-A1",
            "why": "the calibration block (20 per design) demonstrates zero promotions on "
            "calibration seeds and records the margin at the declared certification size (100); "
            "an n=20 bound is 13.9108% by construction and does not carry the 5% test",
        }


def calibration_margin(
    *,
    designs: tuple[str, ...],
    calibration_campaigns_per_design: int,
    promotions_observed: int,
    declared_size: int,
    parameters: C4Parameters,
    pooled_calibration_size: int | None = None,
) -> CalibrationMargin:
    """The C6-A1 margin from the calibration phase's observed promotions.

    Args:
        designs: the designs the calibration block covered (PD38's four).
        calibration_campaigns_per_design: PD39's 20.
        promotions_observed: the promotions seen across the whole calibration block (PD49: zero).
        declared_size: the declared certification size (100), at which the margin is evaluated.
        parameters: the frozen C4 values (the 5 % ceiling).
        pooled_calibration_size: the whole block's count (80), recorded informationally.

    Raises:
        StatisticInputError: an impossible count (C4's refusals).
    """
    campaigns = calibration_campaigns_per_design * len(designs)
    if not 0 <= promotions_observed <= campaigns:
        raise ValueError(
            f"{promotions_observed} promotions in {campaigns} calibration campaigns is not an "
            "observable count"
        )
    ceiling = parameters.campaign_error_upper_95_max
    margin_bound = campaign_error_bound(0, declared_size, parameters=parameters)
    margin_decimal = Decimal(ceiling.numerator) / Decimal(ceiling.denominator) - margin_bound.bound
    margin_pp = (margin_decimal * 100).quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)
    informational: list[tuple[int, str]] = [
        (
            calibration_campaigns_per_design,
            render_bound(
                closed_form_bound_zero_failures(calibration_campaigns_per_design, alpha=ceiling)
            ),
        ),
    ]
    if pooled_calibration_size is not None:
        informational.append(
            (
                pooled_calibration_size,
                render_bound(
                    closed_form_bound_zero_failures(pooled_calibration_size, alpha=ceiling)
                ),
            )
        )
    informational.append((declared_size, render_bound(margin_bound.bound)))
    return CalibrationMargin(
        designs=designs,
        calibration_campaigns_per_design=calibration_campaigns_per_design,
        promotions_observed=promotions_observed,
        mean_i_b=Fraction(promotions_observed, campaigns),
        zero_promotions=promotions_observed == 0,
        declared_certification_size=declared_size,
        margin_bound_upper_95=render_bound(margin_bound.bound),
        margin=render_bound(margin_decimal),
        margin_pp=str(margin_pp),
        margin_meets_the_ceiling=margin_bound.passed,
        informational_sizes=tuple(informational),
    )
