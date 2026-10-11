"""Signal diagnostics: the cross-sectional Spearman IC with timestamps and the overlap flag.

Design: ``specs/c3_design.md`` section 8. `[G p.20]`: "For signal diagnostics compute
cross-sectional Spearman correlation between a signal at decision t and a specified future return
label. Save its start/end timestamps. If labels overlap, adjacent IC observations are dependent;
instrument-by-time rows are not independent statistical trials. Daily IC series need
dependence-aware uncertainty just as account returns do."

**The label.** The h-day label at a decision on day ``d`` is the close-to-close return from the last
close **before** the decision (``close(d-1)``) to the close of day ``d-1+h`` — i.e. the return
realized over the ``h`` days the decision governs, which is the fixture's own construction
(``D5``: ``close(5)/close(4) - 1``; the 3-day label at ``D5``: ``close(7)/close(4) - 1``;
`01_stages.yaml`/`03_ic.yaml`). Its start instant is the decision instant and its end instant is the
right edge of the label window, ``t + h`` days — for the 1-day label that is the next decision
instant, exactly as the fixture records it.

**Availability.** A label exists when the world carries both closes **and** the run's decision grid
covers the window's right edge (a decision at ``t + h`` days). The last decision of a run therefore
has no label: ``None`` with reason ``label_beyond_sample_end``, never a zero — the fixture's own
last-decision row, and its ``days_available_*`` counts follow from the same rule (four 1-day labels
over D4…D8, two 3-day labels).

**Dependence.** A label whose horizon exceeds the sampling step sets ``overlap: true``; the series
reports the number of adjacent decision pairs whose label windows intersect (``step < horizon``),
and the record states that instrument-by-time rows are not independent trials. The series'
uncertainty follows the account-return rule: ``block_bootstrap_block_exceeds_sample`` when fewer
than PD37's shortest block (7 days) of observations exist.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise

from aiquant.search.eval.errors import EvaluationInputError, MissingObservationError
from aiquant.search.eval.scores import DecisionScores
from aiquant.search.eval.world import WorldTables, decision_instant_text

__all__ = [
    "NO_LABEL_REASON",
    "NO_UNCERTAINTY_REASON",
    "SHORTEST_BLOCK_DAYS",
    "IcObservation",
    "IcSeries",
    "ic_series",
    "spearman_rho",
]

#: The reason a decision's label does not exist (its window runs past the run's decision grid).
NO_LABEL_REASON = "label_beyond_sample_end"

#: The reason the IC series carries no dependence-aware interval (PD37's shortest block is longer).
NO_UNCERTAINTY_REASON = "block_bootstrap_block_exceeds_sample"

#: PD37's shortest moving-block length in days: a series shorter than this cannot be resampled.
SHORTEST_BLOCK_DAYS = 7


@dataclass(frozen=True, slots=True)
class IcObservation:
    """One decision's IC: the rank correlation, the label's window and the dependence flags."""

    decision_iso: str
    decision_day_iso: str
    label_start_instant: str
    label_end_instant: str
    label_horizon_days: int
    sampling_step_days: int
    overlap: bool
    overlaps_next: bool
    ranked_pairs: int
    spearman_rho: Fraction | None
    spearman_rho_decimal: str | None
    null_reason: str | None
    score_expression: str

    @property
    def defined(self) -> bool:
        """Whether this decision's label existed and a correlation was computed."""
        return self.spearman_rho is not None


@dataclass(frozen=True, slots=True)
class IcSeries:
    """The daily IC series: the observations, their dependence and the series' own uncertainty."""

    observations: tuple[IcObservation, ...]
    uncertainty: str | None
    uncertainty_reason: str | None
    overlapping_adjacent_pairs: int
    sampling_step_days: int
    label_horizon_days: int

    def overlap_is_flagged(self) -> bool:
        """Whether the design's overlapping labels are flagged (`[G p.20]`'s dependence rule)."""
        return bool(self.overlapping_adjacent_pairs) and all(
            observation.overlap for observation in self.observations
        )

    def rhos(self) -> tuple[Fraction, ...]:
        """The defined observations' correlations, in decision order."""
        return tuple(
            observation.spearman_rho
            for observation in self.observations
            if observation.spearman_rho is not None
        )

    def observation(self, decision_iso: str) -> IcObservation:
        """One decision's observation.

        Raises:
            KeyError: the decision has no observation in this series.
        """
        for observation in self.observations:
            if observation.decision_iso == decision_iso:
                return observation
        raise KeyError(decision_iso)


def spearman_rho(
    score_by_instrument: Mapping[str, Fraction], label_by_instrument: Mapping[str, Fraction]
) -> Fraction:
    """The Spearman rank correlation with average ranks (the standard tie step).

    Both sides are ranked ascending; equal values share the average of the positions they span,
    which is what makes the statistic a correlation of ranks rather than of an arbitrary tie order.
    ``rho = 1 - 6 * sum(d^2) / (n (n^2 - 1))`` with ``d`` the rank difference.

    Raises:
        EvaluationInputError: fewer than two paired instruments, or the two maps do not cover the
            same cross-section (a correlation over a mismatched cross-section is not defined).
    """
    if set(score_by_instrument) != set(label_by_instrument):
        raise EvaluationInputError(
            "the score and the label must cover the same cross-section: "
            f"{sorted(score_by_instrument)} vs {sorted(label_by_instrument)}"
        )
    names = sorted(score_by_instrument)
    count = len(names)
    if count < 2:
        raise EvaluationInputError("a Spearman correlation needs at least two paired instruments")
    score_ranks = _average_ranks(score_by_instrument, names)
    label_ranks = _average_ranks(label_by_instrument, names)
    squared = sum(((score_ranks[name] - label_ranks[name]) ** 2 for name in names), Fraction(0))
    return 1 - 6 * squared / (count * (count * count - 1))


def _average_ranks(values: Mapping[str, Fraction], names: Sequence[str]) -> Mapping[str, Fraction]:
    """Ascending average ranks: equal values share the mean of the positions they span."""
    ordered = sorted(names, key=lambda name: (values[name], name))
    ranks: dict[str, Fraction] = {}
    index = 0
    while index < len(ordered):
        end = index
        while end + 1 < len(ordered) and values[ordered[end + 1]] == values[ordered[index]]:
            end += 1
        average = Fraction((index + 1) + (end + 1), 2)
        for position in range(index, end + 1):
            ranks[ordered[position]] = average
        index = end + 1
    return ranks


def _decimal_text(value: Fraction) -> str:
    """A terminating decimal of a rational (display only; comparisons use the fraction)."""
    with_local = Decimal(value.numerator) / Decimal(value.denominator)
    return format(with_local.normalize(), "f")


def ic_series(
    scores: Sequence[DecisionScores],
    *,
    world: WorldTables,
    score_expression: str,
    label_horizon_days: int = 1,
    sampling_step_days: int = 1,
) -> IcSeries:
    """The daily IC series of a run (S3).

    Args:
        scores: the decisions' scores, in decision order (the score's own cross-section is used).
        world: the loaded world (the labels are read through its region-named day readers).
        score_expression: the compiled score's canonical text, recorded with every observation.
        label_horizon_days: the label's horizon in days (the fixture's 1-day label by default).
        sampling_step_days: the decision step in days (the decision convention the run declares).

    Raises:
        EvaluationInputError: a non-positive horizon or step, or a decision day outside the world.
        MissingObservationError: a label's close is absent from the world (the observation then does
            not exist; a missing close is never a zero label).
    """
    if label_horizon_days <= 0 or sampling_step_days <= 0:
        raise EvaluationInputError("a label horizon and a sampling step are whole positive days")
    decisions = _decision_dates(scores)
    overlap = label_horizon_days > sampling_step_days
    observations: list[IcObservation] = []
    for index, decision in enumerate(scores):
        day = decisions[index]
        end_day = _plus_days(day, label_horizon_days)
        window_closed = _replace_in(decisions, day, label_horizon_days)
        pairs: Mapping[str, Mapping[str, Fraction]] | None = None
        if window_closed:
            pairs = _label_pairs(decision, world=world, day=day, horizon=label_horizon_days)
        if pairs is None or len(pairs["score"]) < 2:
            observations.append(
                IcObservation(
                    decision_iso=decision.decision_iso,
                    decision_day_iso=decision.day_iso,
                    label_start_instant=decision_instant_text(decision.day_iso),
                    label_end_instant=decision_instant_text(end_day),
                    label_horizon_days=label_horizon_days,
                    sampling_step_days=sampling_step_days,
                    overlap=overlap,
                    overlaps_next=False,
                    ranked_pairs=0,
                    spearman_rho=None,
                    spearman_rho_decimal=None,
                    null_reason=NO_LABEL_REASON,
                    score_expression=score_expression,
                )
            )
            continue
        rho = spearman_rho(pairs["score"], pairs["label"])
        observations.append(
            IcObservation(
                decision_iso=decision.decision_iso,
                decision_day_iso=decision.day_iso,
                label_start_instant=decision_instant_text(decision.day_iso),
                label_end_instant=decision_instant_text(end_day),
                label_horizon_days=label_horizon_days,
                sampling_step_days=sampling_step_days,
                overlap=overlap,
                overlaps_next=False,
                ranked_pairs=len(pairs["score"]),
                spearman_rho=rho,
                spearman_rho_decimal=_decimal_text(rho),
                null_reason=None,
                score_expression=score_expression,
            )
        )
    pairs_overlapping = _overlapping_pairs(decisions, horizon=label_horizon_days)
    observations = [
        _with_next_overlap(observation, observations, index, overlap)
        for index, observation in enumerate(observations)
    ]
    defined = [observation for observation in observations if observation.defined]
    reason = NO_UNCERTAINTY_REASON if len(defined) < SHORTEST_BLOCK_DAYS else None
    return IcSeries(
        observations=tuple(observations),
        uncertainty=None,
        uncertainty_reason=reason,
        overlapping_adjacent_pairs=pairs_overlapping,
        sampling_step_days=sampling_step_days,
        label_horizon_days=label_horizon_days,
    )


def _with_next_overlap(
    observation: IcObservation,
    observations: Sequence[IcObservation],
    index: int,
    overlap: bool,
) -> IcObservation:
    """Mark whether this observation's label window intersects its successor's."""
    if not overlap or index + 1 >= len(observations):
        return observation
    current_day = date.fromisoformat(observation.decision_day_iso)
    next_day = date.fromisoformat(observations[index + 1].decision_day_iso)
    step = (next_day - current_day).days
    intersects = step < observation.label_horizon_days
    if not intersects:
        return observation
    from dataclasses import replace

    return replace(observation, overlaps_next=True)


def _decision_dates(scores: Sequence[DecisionScores]) -> tuple[date, ...]:
    """The decision days as calendar dates, verified strictly increasing."""
    days = tuple(date.fromisoformat(score.day_iso) for score in scores)
    for earlier, later in pairwise(days):
        if later <= earlier:
            raise EvaluationInputError("the IC decisions must be strictly increasing in time")
    return days


def _plus_days(day: date, days: int) -> str:
    """``day + days`` as an ISO date string."""
    return (day + timedelta(days=days)).isoformat()


def _replace_in(decisions: Sequence[date], day: date, horizon: int) -> bool:
    """Whether the decision grid contains the label window's right edge (``day + horizon``)."""
    edge = day + timedelta(days=horizon)
    return edge in decisions


def _overlapping_pairs(decisions: Sequence[date], *, horizon: int) -> int:
    """The number of adjacent decision pairs whose label windows intersect.

    Two consecutive windows ``[t_i, t_i + h)`` and ``[t_{i+1}, t_{i+1} + h)`` intersect iff the step
    is shorter than the horizon — a property of the sampling design, computed without the data.
    """
    return sum(1 for earlier, later in pairwise(decisions) if (later - earlier).days < horizon)


def _label_pairs(
    decision: DecisionScores, *, world: WorldTables, day: date, horizon: int
) -> Mapping[str, Mapping[str, Fraction]] | None:
    """The score and label pairs of one decision, or ``None`` when a close is absent.

    The label is ``close(day - 1 + horizon) / close(day - 1) - 1`` for the instruments **of the
    score's own cross-section**, read from the world's gated day readers. A name whose closes are
    absent is not part of the correlation (a missing label is never a zero).
    """
    start_day = day - timedelta(days=1)
    end_day = start_day + timedelta(days=horizon)
    world.daily_day(start_day.isoformat())
    world.daily_day(end_day.isoformat())
    start_index = _day_index(world, start_day.isoformat())
    end_index = _day_index(world, end_day.isoformat())
    score: dict[str, Fraction] = {}
    label: dict[str, Fraction] = {}
    for cell in decision.included():
        value = cell.score_value
        if value is None:
            continue
        try:
            start_close = world.close_day_value(cell.instrument_id, start_index)
            end_close = world.close_day_value(cell.instrument_id, end_index)
        except MissingObservationError:
            continue
        score[cell.instrument_id] = value
        label[cell.instrument_id] = end_close / start_close - 1
    if not score:
        return None
    return {"score": score, "label": label}


def _day_index(world: WorldTables, day_iso: str) -> int:
    """The world's day index of an ISO date.

    Raises:
        EvaluationInputError: the date is not a day of the world.
    """
    for index, date_iso in world.day_dates.items():
        if date_iso == day_iso:
            return index
    raise EvaluationInputError(f"{day_iso}: not a day of this world")
