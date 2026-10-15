"""Runtime and cost: the [G p.32] measurements and the [G p.33] extrapolation discipline.

[G p.25]: "Publish runtime and cost alongside error/power estimates." [G p.32]: "Measure evaluation
seconds, memory peak, failed-job rate and model cost per campaign"; "Measure memory on a
representative slice and cap concurrent workers". [G p.33] Days 9-10: "Estimate runtime for 100
matched-budget certification campaigns before committing a search budget."

The estimate is **committed** for the full exercise: the 4 designs x 100 certification campaigns
**plus** the 4 x 20 calibration campaigns **plus** the 1,000 planted power runs (plan §9: "must
extrapolate to …, not to 100 campaigns"). The [G p.33] literal 100-campaign reading is published
beside it with its own source label, and the ratio between them (14.8x on the fixture's declared
    slice) is printed rather than hidden (C6-R7). The per-unit count is the realized
count of the runs, never the 1,000 ceiling (PD41); the ceiling case is published as the
counterfactual.

Every measured field that does not exist yet is ``None`` with a reason: no campaign run exists while
0C builds, and the model cost has its own reason (``no_llm_in_0c``), never the measurement reason.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from functools import reduce
from operator import mul
from typing import Final

from aiquant.nulls.manifest import RuntimeSizing

__all__ = [
    "HOURS_DECIMAL_PLACES",
    "MEASURED_ONLY_REASON",
    "MEASUREMENT_FIELDS",
    "MODEL_COST_REASON",
    "Extrapolation",
    "ExtrapolationStage",
    "SliceMeasurement",
    "extrapolate",
    "measurement_field_rows",
]

#: The reason a measured field has no value while 0C builds no campaign run.
MEASURED_ONLY_REASON: Final = "measured_only_no_campaign_run_exists_in_0c"
#: The model-cost reason: there is no model call in 0C (prompt_hash reason ``no_llm_in_0c``).
MODEL_COST_REASON: Final = "no_llm_in_0c"
#: The hours rendering: 10 decimal places (the fixture's ``19.7333333333``).
HOURS_DECIMAL_PLACES: Final[int] = 10

#: The [G p.32] measurement list with its unit and its denominator ([G p.25] publishes them).
MEASUREMENT_FIELDS: Final[tuple[tuple[str, str | None, str, str], ...]] = (
    (
        "seconds_per_evaluation",
        MEASURED_ONLY_REASON,
        "seconds/evaluation",
        "one unique specification evaluated",
    ),
    ("memory_peak_mib", MEASURED_ONLY_REASON, "MiB", "one campaign process, workers capped"),
    (
        "failed_job_rate",
        MEASURED_ONLY_REASON,
        "ratio",
        "failed evaluations / attempted evaluations (reading C6-R3)",
    ),
    ("per_campaign_cost", MEASURED_ONLY_REASON, "host cost units", "one campaign"),
    ("model_cost_per_campaign", MODEL_COST_REASON, "currency", "one campaign"),
    (
        "certification_runtime_hours",
        MEASURED_ONLY_REASON,
        "hours",
        "the full certification ([G p.25, 35])",
    ),
    (
        "calibration_runtime_hours",
        MEASURED_ONLY_REASON,
        "hours",
        "the calibration block (PD39)",
    ),
    (
        "power_runtime_hours",
        MEASURED_ONLY_REASON,
        "hours",
        "the planted power runs (PD50)",
    ),
)


def measurement_field_rows(
    measurement: SliceMeasurement | None = None,
    *,
    model_cost_per_campaign: Decimal | None = None,
) -> tuple[dict[str, object], ...]:
    """The [G p.32] field rows: ``None`` with a reason until a slice measurement exists.

    With a measurement in hand the per-campaign fields carry the measured values and the three
    horizon fields carry the extrapolation's own stage hours; without one every value is ``None``
    with its reason.

    ``model_cost_per_campaign`` is where the Phase-1 LLM roles publish their cost ([G p.32]:
    "Measure … model cost per campaign"): the proposer/critic recording's cost estimate for one
    campaign (``aiquant.search.proposer.llm.ProposerRecording.model_cost_per_campaign``). While no
    model call exists - 0C, and every Phase-1 dry run - the row keeps ``None`` with
    :data:`MODEL_COST_REASON`; a *provided* value is published as the measured value, never summed
    into the compute-only hours.
    """
    rows: list[dict[str, object]] = []
    for field, reason, unit, denominator in MEASUREMENT_FIELDS:
        rows.append(
            {
                "field": field,
                "value": None,
                "reason": reason,
                "unit": unit,
                "denominator": denominator,
            }
        )
    if measurement is not None:
        for row in rows:
            if row["field"] == "seconds_per_evaluation":
                row["value"] = str(measurement.seconds_per_evaluation)
                row["reason"] = None
            if row["field"] == "failed_job_rate":
                row["value"] = str(measurement.failed_job_rate)
                row["reason"] = None
    if model_cost_per_campaign is not None:
        for row in rows:
            if row["field"] == "model_cost_per_campaign":
                row["value"] = str(model_cost_per_campaign)
                row["reason"] = None
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class SliceMeasurement:
    """One measured slice ([G p.32]: measure on a representative slice before committing a budget).

    ``campaigns_measured`` campaigns of ``evaluations_in_the_campaign`` unique evaluations took
    ``wall_clock_seconds`` seconds; ``failed_evaluations`` counts the evaluations that produced no
    readable result (the failed-job-rate numerator, reading C6-R3).
    """

    campaigns_measured: int
    evaluations_in_the_campaign: int
    wall_clock_seconds: Decimal
    failed_evaluations: int = 0

    def __post_init__(self) -> None:
        if self.campaigns_measured < 1:
            raise ValueError("a slice measures at least one campaign")
        if self.evaluations_in_the_campaign < 1:
            raise ValueError("a campaign evaluates at least one specification")

    @property
    def seconds_per_evaluation(self) -> Decimal:
        """``wall_clock_seconds / (campaigns * evaluations)``: the [G p.32] evaluation second."""
        total = self.campaigns_measured * self.evaluations_in_the_campaign
        return self.wall_clock_seconds / Decimal(total)

    @property
    def failed_job_rate(self) -> Decimal:
        """Failed evaluations over attempted evaluations (reading C6-R3)."""
        attempted = self.campaigns_measured * self.evaluations_in_the_campaign
        return Decimal(self.failed_evaluations) / Decimal(attempted)


@dataclass(frozen=True, slots=True)
class ExtrapolationStage:
    """One stage of the estimate: its units, the per-unit evaluations, the seconds and the hours."""

    stage: str
    units: int
    evaluations_per_unit: int
    evaluations: int
    seconds: Decimal
    hours: str

    def to_mapping(self) -> dict[str, object]:
        """The stage as the report's mapping (the hours stay a quoted decimal string)."""
        return {
            "stage": self.stage,
            "units": self.units,
            "evaluations_per_unit": self.evaluations_per_unit,
            "evaluations": self.evaluations,
            "seconds": str(self.seconds),
            "hours": self.hours,
        }


def _hours(seconds: Decimal) -> str:
    """Seconds as the 10-decimal hours string (``19.7333333333``)."""
    return str(
        (seconds / Decimal(3600)).quantize(
            Decimal(1).scaleb(-HOURS_DECIMAL_PLACES), rounding=ROUND_HALF_EVEN
        )
    )


@dataclass(frozen=True, slots=True)
class Extrapolation:
    """The committed estimate, the [G p.33] literal reading beside it, and the ceiling case."""

    stages: tuple[ExtrapolationStage, ...]
    total: ExtrapolationStage
    literal_100_campaign_estimate: ExtrapolationStage
    understatement_factor: str
    ceiling_evaluations: int
    ceiling_hours: str
    rules: tuple[str, ...]

    def to_mapping(self) -> dict[str, object]:
        """The estimate as the report's mapping."""
        return {
            "stages": [stage.to_mapping() for stage in self.stages],
            "total": self.total.to_mapping(),
            "literal_100_campaign_estimate": self.literal_100_campaign_estimate.to_mapping(),
            "understatement_factor": self.understatement_factor,
            "ceiling_evaluations": self.ceiling_evaluations,
            "ceiling_hours": self.ceiling_hours,
            "rules": list(self.rules),
        }

    @property
    def total_hours(self) -> Decimal:
        """The total hours as a ``Decimal`` (the record's ``runtime_hours`` number)."""
        return Decimal(self.total.hours)

    def cost_note(self) -> str:
        """The record's ``cost_note`` line ([G p.25]: published beside the estimates).

        The line labels the number it travels with: ``runtime_hours`` is the [G p.33] Days-9-10
        **declared estimate** extrapolated to the certified counts, never a measured wall. A
        measured duration cannot enter a byte-reproducible artefact and is deliberately excluded
        from it, so the measured wall of the certification runs is published outside the record, in
        ``docs/verification_log.md`` (the 2026-10-15 certification row: the phases ran in 4 m 36 s
        per full pass). The text is a code constant: two regenerations write it byte-identically.
        """
        return (
            f"the total covers the {self.stages[0].units} certification campaigns + the "
            f"{self.stages[1].units} calibration campaigns + the {self.stages[2].units} planted "
            "power runs; compute only, because the model cost is null with reason "
            f"{MODEL_COST_REASON}; runtime_hours is the [G p.33] Days-9-10 declared estimate "
            "extrapolated to the certified counts, not a measured wall; the measured wall of the "
            "certification runs is published in docs/verification_log.md (2026-10-15 row: the "
            "phases ran in 4 m 36 s per full pass), and a measured duration is deliberately "
            "excluded from this byte-reproducible record"
        )


def extrapolate(
    sizing: RuntimeSizing,
    measurement: SliceMeasurement,
    *,
    unique_evaluations_max: int,
) -> Extrapolation:
    """The [G p.33] Days-9-10 estimate over the whole committed exercise (plan §9).

    Args:
        sizing: the counts from the frozen spec (:func:`aiquant.nulls.manifest.runtime_sizing`).
        measurement: the declared slice measurement.
        unique_evaluations_max: the [G p.35] ceiling, for the published counterfactual.

    Returns:
        The estimate: the three stages, the total, the [G p.33] literal 100-campaign reading, their
        ratio, the ceiling case and the five rules the estimate is published under.
    """
    per_unit = measurement.evaluations_in_the_campaign
    seconds_per_evaluation = measurement.seconds_per_evaluation

    def stage(name: str, units: int) -> ExtrapolationStage:
        evaluations = units * per_unit
        seconds = Decimal(evaluations) * seconds_per_evaluation
        return ExtrapolationStage(
            stage=name,
            units=units,
            evaluations_per_unit=per_unit,
            evaluations=evaluations,
            seconds=seconds,
            hours=_hours(seconds),
        )

    certification = stage("certification", sizing.certification_campaigns)
    calibration = stage("calibration", sizing.calibration_campaigns)
    power = stage("power", sizing.power_runs)
    stages = (certification, calibration, power)
    total_units = sum(item.units for item in stages)
    total = ExtrapolationStage(
        stage="total",
        units=total_units,
        evaluations_per_unit=per_unit,
        evaluations=sum(item.evaluations for item in stages),
        seconds=sum((item.seconds for item in stages), Decimal(0)),
        hours=_hours(sum((item.seconds for item in stages), Decimal(0))),
    )
    literal = stage("literal_100_certification_campaigns", 100)
    factor = (
        Decimal(total.evaluations) / Decimal(literal.evaluations)
        if literal.evaluations
        else Decimal(0)
    )
    ceiling_evaluations = sizing.certification_campaigns * unique_evaluations_max
    ceiling_hours = _hours(Decimal(ceiling_evaluations) * seconds_per_evaluation)
    rules = (
        "the estimate covers the full certification, the calibration block and the power runs: "
        "never 100 campaigns (plan section 9)",
        "the per-campaign count used is the REALIZED unique-evaluation count of the runs, not the "
        "ceiling (PD41)",
        "the estimate is published BESIDE the error/power estimates, in the same record ([G p.25])",
        "the trial budget is increased only when throughput, storage and matched-budget null "
        "controls have all been demonstrated ([G p.32]); a faster host is not by itself a reason",
        f"the model cost is null with reason {MODEL_COST_REASON}, so the published cost in 0C is "
        "compute only",
    )
    return Extrapolation(
        stages=stages,
        total=total,
        literal_100_campaign_estimate=literal,
        understatement_factor=str(factor.quantize(Decimal("0.1"), rounding=ROUND_HALF_EVEN)),
        ceiling_evaluations=ceiling_evaluations,
        ceiling_hours=ceiling_hours,
        rules=rules,
    )


def worst_case_memory_bytes(
    instrument_bars: int, dense_fields: int, bytes_per_field: int = 8
) -> int:
    """The [G p.32] sizing reference: ``instrument_bars x dense_fields x 8`` bytes.

    The guide's own figure ("At 100 instruments and six years of hourly data there are about 5.26
    million instrument-bars. Eight dense Float64 fields alone occupy about 337 MB") is reproduced
    from its own inputs; it is a reference for the slice measurement, not a 0C measurement.
    """
    return reduce(mul, (instrument_bars, dense_fields, bytes_per_field), 1)


def measured_rows_from_slice(measurement: SliceMeasurement) -> Mapping[str, object]:
    """The measured per-campaign field values the record publishes beside the estimates."""
    return {
        "seconds_per_evaluation": str(measurement.seconds_per_evaluation),
        "failed_job_rate": str(measurement.failed_job_rate),
        "evaluations_in_the_campaign": measurement.evaluations_in_the_campaign,
    }
