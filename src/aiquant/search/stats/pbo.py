"""PBO (probability of backtest overfitting) on the complete preregistered family matrix ([G p.22]).

[G p.22]: "The Bailey et al. procedure uses a matrix of candidate returns, splits time blocks into
complementary halves, selects the best in one half and examines its rank in the other. The
proportion of poor out-of-sample ranks diagnoses backtesting overfitting for that selection
procedure. It is not a posterior probability that a particular strategy is false." and "Use a
complete preregistered family matrix on a common valid calendar, including failed variants. Start
with eight blocks (70 half-splits); expand to sixteen (12,870) if economically adequate block
lengths remain. Rank by the frozen selection metric, resolve ties deterministically, and count ties
at the median conservatively. Do not run PBO only on winners." / "Keep the original PBO < 0.20 as a
proposed warning gate, not a universal theorem. High PBO blocks the family's promotion under this
protocol. … If the matrix is incomplete or sample overlap is inadequate, report PBO as unavailable,
not zero. Null campaigns must exercise the same selection and split code."

The frozen readings this module implements (fixture R5/R6, ratified):

* **rank orientation** ``omega = r / (N + 1)`` with rank 1 = the **best** out-of-sample value
(largest half score); ``omega`` near 1 is poor; the overfit event is ``omega >= 1/2`` -- a poor
out-of-sample rank at or below the out-of-sample median; * **the conservative average-rank tie
rule** for the selected candidate: ``r = n_strictly_better + (t + 1)/2`` where ``t`` is the size of
the out-of-sample tie group containing the selected candidate -- a tie group straddling the median
counts on the overfit side; * **ties at the median conservatively** means an exact median tie
(``omega = 1/2``) is an event.

One code path serves real and null families: there is no campaign/world argument and no branch on a
world name, so "null campaigns must exercise the same selection and split code" is structural."""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from typing import Final

from aiquant.holdout.seal import Region
from aiquant.search.stats.numeric import Number, StatisticInputError, mean
from aiquant.search.stats.region import require_discovery_region
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "CommonOverlap",
    "FamilyMatrix",
    "MatrixMember",
    "PboPlan",
    "PboResult",
    "PboUnavailableReason",
    "PboValue",
    "SplitOutcome",
    "Unavailable",
    "blocks_plan",
    "members_without_vectors",
    "pbo",
]

# : The outward orientation statement, carried in every value so the sign convention is never
# implicit.
ORIENTATION: Final[str] = (
    "omega = rank/(N+1); rank 1 = best out of sample; omega >= 1/2 is a poor OOS rank"
)


@dataclass(frozen=True, slots=True)
class PboPlan:
    """The frozen block plan for one family ([G p.22], PD34): 8 blocks (70) or 16 (12,870)."""

    blocks: int
    half_splits: int
    expanded: bool
    block_span_days: int
    min_block_days: int
    warning_gate: Fraction


def blocks_plan(block_span_days: int, *, parameters: C4Parameters) -> PboPlan:
    """PD34's plan: stay at 8 blocks (70 half-splits) unless every block spans >= 90 days.

    Args:
        block_span_days: the measured calendar span of one block of the family's common calendar.
        parameters: the frozen C4 values (``specs/search_spec.yaml pbo``).

    Returns:
        The :class:`PboPlan` (16 blocks only when ``block_span_days >=
            pbo.expand_only_if_min_block_days``).

    Raises:
        StatisticInputError: a non-positive span (a block with no days is not a block).
    """
    if block_span_days < 1:
        raise StatisticInputError("a block has at least one calendar day")
    if block_span_days >= parameters.pbo_expand_min_block_days:
        return PboPlan(
            blocks=parameters.pbo_expand_blocks,
            half_splits=parameters.pbo_expand_half_splits,
            expanded=True,
            block_span_days=block_span_days,
            min_block_days=parameters.pbo_expand_min_block_days,
            warning_gate=parameters.pbo_warning_gate,
        )
    return PboPlan(
        blocks=parameters.pbo_blocks,
        half_splits=parameters.pbo_half_splits,
        expanded=False,
        block_span_days=block_span_days,
        min_block_days=parameters.pbo_expand_min_block_days,
        warning_gate=parameters.pbo_warning_gate,
    )


@dataclass(frozen=True, slots=True)
class MatrixMember:
    """One preregistered family member's per-block values of the frozen selection metric."""

    trial_id: str
    block_values: tuple[Number, ...] | None
    absent_reason: str | None = None


@dataclass(frozen=True, slots=True)
class FamilyMatrix:
    """The complete preregistered family matrix on a common valid calendar ([G p.22])."""

    blocks: tuple[str, ...]
    members: tuple[MatrixMember, ...]


@dataclass(frozen=True, slots=True)
class CommonOverlap:
    """The family's measured coverage of the planned block rows on the common valid calendar.

    ``planned_rows_per_block`` is the plan's declared count -- a caller input, never a code default,
    because [G p.22] names no fraction and no minimum (ES-3 in ``specs/c4_design.md``). A
    non-positive count on either side is not coverage: a block with no rows is not a block, so
    :func:`pbo` reports ``insufficient_common_overlap`` (never a value computed on an empty
    overlap)."""

    planned_rows_per_block: int
    observed_rows_per_block: int


class PboUnavailableReason(StrEnum):
    """The unavailable reasons ([G p.22] "report PBO as unavailable, not zero")."""

    MATRIX_INCOMPLETE = "matrix_incomplete"
    COMMON_CALENDAR_BELOW_8_BLOCKS = "common_calendar_below_8_blocks"
    INSUFFICIENT_COMMON_OVERLAP = "insufficient_common_overlap"


@dataclass(frozen=True, slots=True)
class Unavailable:
    """``PBO unavailable`` -- a reason, never 0 ([G p.22])."""

    reason: PboUnavailableReason
    detail: str


@dataclass(frozen=True, slots=True)
class SplitOutcome:
    """One half-split: the selection, the out-of-sample ranks and the conservative event flag."""

    is_blocks: tuple[str, ...]
    selected: str
    is_values: tuple[tuple[str, Number], ...]
    oos_values: tuple[tuple[str, Number], ...]
    n_strictly_better: int
    tie_group_size: int
    rank: Fraction
    omega: Fraction
    overfit: bool


@dataclass(frozen=True, slots=True)
class PboValue:
    """The computed PBO with the terms that produced it and the [G p.22] diagnostic gate."""

    pbo: Fraction
    overfit_events: int
    half_splits: int
    blocks: int
    family_size: int
    warning_gate: Fraction
    warning: bool
    orientation: str
    splits: tuple[SplitOutcome, ...]


PboResult = PboValue | Unavailable


def members_without_vectors(matrix: FamilyMatrix) -> tuple[str, ...]:
    """The ids of the members without a usable return vector ([G p.22] failed variants included).

    A member that failed before evaluation has no vector and no matrix cell: it is counted and
    published separately, and it makes the matrix incomplete -- PBO is then *unavailable*, never 0.
    """
    block_count = len(matrix.blocks)
    return tuple(
        member.trial_id
        for member in matrix.members
        if member.block_values is None or len(member.block_values) != block_count
    )


def pbo(
    matrix: FamilyMatrix,
    *,
    plan: PboPlan,
    overlap: CommonOverlap,
    region: Region,
) -> PboResult:
    """The Bailey et al. PBO over the complete preregistered family matrix ([G p.22]).

    Args:
        matrix: the family's block matrix (every preregistered variant with a return vector).
        plan: the frozen block plan (see :func:`blocks_plan`) -- its gate travels in the value.
        overlap: the measured common-calendar coverage versus the plan's declared rows per block.
        region: the read region -- family statistics are discovery-only (PD51).

    Returns:
        The :class:`PboValue`, or an :class:`Unavailable` with a closed-list reason.

    Raises:
        StatisticInputError: fewer than two candidates, duplicate ids, or a matrix whose block count
            exceeds the plan's (an inconsistent argument pair -- a caller error, not a data
            condition).
    """
    require_discovery_region(region, what="PBO")
    block_count = len(matrix.blocks)
    if block_count < plan.blocks:
        plan_name = f"the {plan.blocks}-block plan" + (" (expanded)" if plan.expanded else "")
        return Unavailable(
            PboUnavailableReason.COMMON_CALENDAR_BELOW_8_BLOCKS,
            f"the family's common valid calendar supports {block_count} blocks; the frozen plan "
            f"builds {plan.blocks} ({plan_name} cannot be formed on this calendar) ([G p.22]; the "
            "reason label is the fixture's own local name for this condition, R7)",
        )
    if block_count > plan.blocks:
        raise StatisticInputError(
            f"the matrix carries {block_count} blocks but the plan builds {plan.blocks}: the block "
            "plan and the matrix must be the same partition"
        )
    if len(matrix.members) < 2:
        raise StatisticInputError("PBO selects among candidates: at least two are needed")
    ids = tuple(member.trial_id for member in matrix.members)
    if len(set(ids)) != len(ids):
        raise StatisticInputError("a family matrix has one row per canonical trial id")
    absent = members_without_vectors(matrix)
    if absent:
        return Unavailable(
            PboUnavailableReason.MATRIX_INCOMPLETE,
            "the family matrix has no stored return vector for "
            + ", ".join(sorted(absent))
            + " ([G p.22] 'Use a complete preregistered family matrix'; a candidate without a "
            "vector is counted and published separately) -- PBO is unavailable, never 0",
        )
    if overlap.planned_rows_per_block < 1:
        return Unavailable(
            PboUnavailableReason.INSUFFICIENT_COMMON_OVERLAP,
            "the plan declares 0 rows per block: a block with no rows has no overlap to measure, "
            "so [G p.22] reports PBO as unavailable, not zero",
        )
    if overlap.observed_rows_per_block < 1:
        return Unavailable(
            PboUnavailableReason.INSUFFICIENT_COMMON_OVERLAP,
            "the common overlap holds 0 rows per block against the plan's "
            f"{overlap.planned_rows_per_block}: [G p.22] reports PBO as unavailable, not zero",
        )
    if overlap.observed_rows_per_block < overlap.planned_rows_per_block:
        return Unavailable(
            PboUnavailableReason.INSUFFICIENT_COMMON_OVERLAP,
            f"the common overlap holds {overlap.observed_rows_per_block} rows per block against "
            f"the plan's {overlap.planned_rows_per_block}: [G p.22] reports PBO as unavailable, "
            "not zero",
        )
    half = block_count // 2
    expected_splits = math.comb(block_count, half)
    if expected_splits != plan.half_splits:
        raise StatisticInputError(
            f"the plan promises {plan.half_splits} half-splits but {block_count} blocks give "
            f"{expected_splits}: the plan does not describe this matrix"
        )
    values: dict[str, tuple[Number, ...]] = {}
    for member in matrix.members:
        if member.block_values is not None:
            values[member.trial_id] = member.block_values
    splits = tuple(
        _evaluate_split(matrix.blocks, values, is_indices)
        for is_indices in itertools.combinations(range(block_count), half)
    )
    events = sum(1 for split in splits if split.overfit)
    value = Fraction(events, len(splits))
    return PboValue(
        pbo=value,
        overfit_events=events,
        half_splits=len(splits),
        blocks=block_count,
        family_size=len(matrix.members),
        warning_gate=plan.warning_gate,
        warning=value > plan.warning_gate,
        orientation=ORIENTATION,
        splits=splits,
    )


def _evaluate_split(
    blocks: tuple[str, ...],
    values: dict[str, tuple[Number, ...]],
    is_indices: tuple[int, ...],
) -> SplitOutcome:
    """One complementary-half split under the frozen rules ([G p.22]; fixture R5/R6)."""
    is_set = frozenset(is_indices)
    is_scores: dict[str, Number] = {}
    oos_scores: dict[str, Number] = {}
    for trial_id, cells in values.items():
        is_values = [cells[index] for index in range(len(blocks)) if index in is_set]
        oos_values = [cells[index] for index in range(len(blocks)) if index not in is_set]
        is_scores[trial_id] = mean(is_values)
        oos_scores[trial_id] = mean(oos_values)
    # the frozen selection metric: the best in-sample half score; equal metric -> the
    # lexicographically smaller canonical trial id wins in BOTH halves (PD34 tie_rule).
    selected = min(is_scores, key=lambda trial_id: (-is_scores[trial_id], trial_id))
    selected_oos = oos_scores[selected]
    n_better = sum(1 for value in oos_scores.values() if value > selected_oos)
    tie_group = sum(1 for value in oos_scores.values() if value == selected_oos)
    # the conservative average rank (fixture R5): r = n_strictly_better + (t + 1)/2
    rank = Fraction(n_better) + Fraction(tie_group + 1, 2)
    omega = rank / (len(oos_scores) + 1)
    return SplitOutcome(
        is_blocks=tuple(blocks[index] for index in is_indices),
        selected=selected,
        is_values=tuple((trial_id, is_scores[trial_id]) for trial_id in values),
        oos_values=tuple((trial_id, oos_scores[trial_id]) for trial_id in values),
        n_strictly_better=n_better,
        tie_group_size=tie_group,
        rank=rank,
        omega=omega,
        overfit=omega >= Fraction(1, 2),
    )
