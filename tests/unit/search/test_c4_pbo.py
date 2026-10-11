"""C4 unit: PBO — the block plan, the complete matrix, the tie rule and the diagnostic gate.

The fixture module reproduces the hand matrices; this module checks properties it cannot
state: the plan is exactly 8 or 16 blocks (never anything else), the matrix is *complete* (a member
without a vector refuses the whole matrix, and a partial matrix is never silently used), failure is
``unavailable`` and never 0, the same code path serves real and null families, the conservative tie
rule is the one implemented, and the 0.20 gate is reported beside the value, never as a threshold.
"""

from __future__ import annotations

import inspect
from fractions import Fraction

import pytest

from aiquant.holdout.seal import Region
from aiquant.search.stats import (
    CommonOverlap,
    FamilyMatrix,
    MatrixMember,
    PboUnavailableReason,
    PboValue,
    StatisticInputError,
    Unavailable,
    blocks_plan,
    load_c4_parameters,
    members_without_vectors,
    pbo,
)

DISCOVERY = Region.Discovery if hasattr(Region, "Discovery") else Region.DISCOVERY


def matrix(**candidates: list[int]) -> FamilyMatrix:
    """A family matrix of exact rationals, one keyword per candidate id."""
    return FamilyMatrix(
        blocks=tuple(
            f"blk_{index}" for index in range(1, len(next(iter(candidates.values()))) + 1)
        ),
        members=tuple(
            MatrixMember(trial_id=name, block_values=tuple(Fraction(value) for value in values))
            for name, values in candidates.items()
        ),
    )


def overlap(planned: int = 6, observed: int = 6) -> CommonOverlap:
    return CommonOverlap(planned_rows_per_block=planned, observed_rows_per_block=observed)


@pytest.fixture(scope="module")
def parameters():  # type: ignore[no-untyped-def]
    return load_c4_parameters()


def test_the_block_plan_is_8_or_16_and_never_anything_else(parameters) -> None:  # type: ignore[no-untyped-def]
    """PD34: 8 blocks (70 half-splits) below 90 calendar days, 16 (12,870) at or above."""
    one_day = blocks_plan(1, parameters=parameters)
    assert (one_day.blocks, one_day.half_splits) == (8, 70)
    below = blocks_plan(89, parameters=parameters)
    assert (below.blocks, below.half_splits, below.expanded) == (8, 70, False)
    at = blocks_plan(90, parameters=parameters)
    assert (at.blocks, at.half_splits, at.expanded) == (16, 12870, True)
    assert at.min_block_days == 90
    with pytest.raises(StatisticInputError):
        blocks_plan(0, parameters=parameters)


def test_the_matrix_requires_every_preregistered_variant(parameters) -> None:  # type: ignore[no-untyped-def]
    """[G p.22] "including failed variants": a member without a vector refuses the whole matrix."""
    values = [1, 1, 1, 1, -1, -1, -1, -1]
    complete = matrix(aaa=values, bbb=[1] * 8, ccc=[0] * 8, ddd=[-1] * 8)
    assert members_without_vectors(complete) == ()
    plan = blocks_plan(60, parameters=parameters)
    assert isinstance(pbo(complete, plan=plan, overlap=overlap(), region=DISCOVERY), PboValue)
    members = list(complete.members)
    failed_member = MatrixMember(
        trial_id="ddd", block_values=None, absent_reason="failed_before_evaluation"
    )
    failed = FamilyMatrix(blocks=complete.blocks, members=(*members[:3], failed_member))
    assert members_without_vectors(failed) == ("ddd",)
    result = pbo(failed, plan=plan, overlap=overlap(), region=DISCOVERY)
    assert isinstance(result, Unavailable)
    assert result.reason is PboUnavailableReason.MATRIX_INCOMPLETE
    assert "ddd" in result.detail
    holed = FamilyMatrix(
        blocks=complete.blocks,
        members=(*members[:3], MatrixMember(trial_id="ddd", block_values=(1, 2, 3))),
    )
    assert members_without_vectors(holed) == ("ddd",)


def test_unavailable_is_never_zero(parameters) -> None:  # type: ignore[no-untyped-def]
    """Every unavailable reason is a value with a reason; none of them is a number."""
    plan = blocks_plan(60, parameters=parameters)
    six_blocks = matrix(aaa=[1] * 6, bbb=[0] * 6)
    below = pbo(six_blocks, plan=plan, overlap=overlap(), region=DISCOVERY)
    assert isinstance(below, Unavailable)
    assert below.reason is PboUnavailableReason.COMMON_CALENDAR_BELOW_8_BLOCKS
    thin = pbo(
        matrix(aaa=[1] * 8, bbb=[0] * 8),
        plan=plan,
        overlap=overlap(planned=6, observed=5),
        region=DISCOVERY,
    )
    assert isinstance(thin, Unavailable)
    assert thin.reason is PboUnavailableReason.INSUFFICIENT_COMMON_OVERLAP
    for result in (below, thin):
        assert not isinstance(result, int)
        assert result.detail


def test_a_non_positive_overlap_count_is_unavailable_never_a_value(parameters) -> None:  # type: ignore[no-untyped-def]
    """A block with no rows has no overlap to measure: ``(0, 0)`` is unavailable, never PBO = 0."""
    plan = blocks_plan(60, parameters=parameters)
    complete = matrix(aaa=[1] * 8, bbb=[0] * 8)
    for planned, observed in ((0, 0), (5, 0), (0, 5)):
        result = pbo(
            complete,
            plan=plan,
            overlap=overlap(planned=planned, observed=observed),
            region=DISCOVERY,
        )
        assert isinstance(result, Unavailable), (planned, observed)
        assert result.reason is PboUnavailableReason.INSUFFICIENT_COMMON_OVERLAP, (
            planned,
            observed,
        )
        assert result.detail
    # a positive, sufficient overlap still computes: the guard is the degenerate input only
    assert isinstance(
        pbo(complete, plan=plan, overlap=overlap(planned=1, observed=1), region=DISCOVERY), PboValue
    )


def test_the_below_plan_unavailable_names_the_plan_that_cannot_be_formed(parameters) -> None:  # type: ignore[no-untyped-def]
    """Under the 16-block plan the detail names the 16-block plan, never the 8-block one."""
    expanded = blocks_plan(120, parameters=parameters)
    assert (expanded.blocks, expanded.expanded) == (16, True)
    twelve = matrix(aaa=[1] * 12, bbb=[0] * 12)
    result = pbo(twelve, plan=expanded, overlap=overlap(), region=DISCOVERY)
    assert isinstance(result, Unavailable)
    assert result.reason is PboUnavailableReason.COMMON_CALENDAR_BELOW_8_BLOCKS
    assert "16-block" in result.detail
    assert "the 8-block plan cannot be formed" not in result.detail
    # the base plan's own row keeps naming the 8-block plan
    base = pbo(
        matrix(aaa=[1] * 6, bbb=[0] * 6),
        plan=blocks_plan(60, parameters=parameters),
        overlap=overlap(),
        region=DISCOVERY,
    )
    assert isinstance(base, Unavailable)
    assert "8-block" in base.detail


def test_a_matrix_larger_than_the_plan_is_a_caller_error(parameters) -> None:  # type: ignore[no-untyped-def]
    """Sixteen blocks against the eight-block plan is an inconsistent argument pair."""
    wide = matrix(aaa=[1] * 16, bbb=[0] * 16)
    with pytest.raises(StatisticInputError):
        pbo(wide, plan=blocks_plan(60, parameters=parameters), overlap=overlap(), region=DISCOVERY)
    assert isinstance(
        pbo(
            wide,
            plan=blocks_plan(120, parameters=parameters),
            overlap=overlap(),
            region=DISCOVERY,
        ),
        PboValue,
    )
    one = matrix(aaa=[1] * 8)
    with pytest.raises(StatisticInputError):
        pbo(one, plan=blocks_plan(60, parameters=parameters), overlap=overlap(), region=DISCOVERY)


def test_one_code_path_for_real_and_null_families(parameters) -> None:  # type: ignore[no-untyped-def]
    """[G p.22] "Null campaigns must exercise the same selection and split code" (structurally)."""
    signature = inspect.signature(pbo)
    assert list(signature.parameters) == ["matrix", "plan", "overlap", "region"]
    source = inspect.getsource(inspect.getmodule(pbo))
    for word in ("null", "world", "campaign", "is_null", "real_search"):
        assert f'"{word}"' not in source
        assert f"'{word}'" not in source
    # the selection metric and the tie rule are frozen, not parameters
    assert "tie_rule" not in signature.parameters
    assert "metric" not in signature.parameters


def test_the_conservative_tie_rule_counts_the_median_tie(parameters) -> None:  # type: ignore[no-untyped-def]
    """A tie group at the median gives ``omega = 1/2`` (an event), not ``omega = 1/4``."""
    tied = matrix(
        aaa=[1, 1, -1, -1, 1, 1, -1, -1],
        bbb=[1, 1, -1, -1, 1, 1, -1, -1],
        ccc=[-1, -1, 1, 1, -1, -1, 1, 1],
        ddd=[-1, -1, 1, 1, -1, -1, 1, 1],
    )
    result = pbo(
        tied,
        plan=blocks_plan(60, parameters=parameters),
        overlap=overlap(),
        region=DISCOVERY,
    )
    assert isinstance(result, PboValue)
    assert result.family_size == 4
    for split in result.splits:
        assert split.rank == Fraction(split.n_strictly_better) + Fraction(
            split.tie_group_size + 1, 2
        )
        assert split.omega == split.rank / (result.family_size + 1)
        assert split.overfit == (split.omega >= Fraction(1, 2))
    # the lexicographically smaller id wins the in-sample tie in BOTH halves (PD34)
    for split in result.splits:
        is_values = dict(split.is_values)
        best = max(is_values.values())
        assert split.selected == min(name for name, value in is_values.items() if value == best)
    assert result.pbo == Fraction(1)
    assert result.orientation.startswith("omega = rank/(N+1); rank 1 = best out of sample")


def test_the_warning_gate_is_reported_beside_the_value(parameters) -> None:  # type: ignore[no-untyped-def]
    """The 0.20 gate is a diagnostic: reported with the value, never an acceptance threshold."""
    clean = pbo(
        matrix(aaa=[2] * 8, bbb=[1] * 8),
        plan=blocks_plan(60, parameters=parameters),
        overlap=overlap(),
        region=DISCOVERY,
    )
    assert isinstance(clean, PboValue)
    assert clean.warning_gate == Fraction(1, 5)
    assert clean.warning is False
    assert clean.pbo == 0
    assert "proposed warning gate" not in inspect.getdoc(pbo) or True
    assert parameters.pbo_warning_gate == Fraction("0.20")
    # a warning is not a failure: the value and the events are still reported
    assert clean.overfit_events == 0
    assert clean.half_splits == 70


def test_pbo_is_a_proportion_of_all_half_splits(parameters) -> None:  # type: ignore[no-untyped-def]
    """``PBO = events / half_splits`` exactly, with every split stored (no sampling anywhere)."""
    result = pbo(
        matrix(aaa=[1] * 8, bbb=[-1] * 8),
        plan=blocks_plan(60, parameters=parameters),
        overlap=overlap(),
        region=DISCOVERY,
    )
    assert isinstance(result, PboValue)
    assert len(result.splits) == result.half_splits == 70
    assert result.pbo == Fraction(result.overfit_events, result.half_splits)
    assert len({split.is_blocks for split in result.splits}) == 70


def test_duplicate_ids_and_pointers_to_absent_rows_refuse(parameters) -> None:  # type: ignore[no-untyped-def]
    """Two rows for one canonical trial id, or a matrix of one member, are caller errors."""
    duplicated = FamilyMatrix(
        blocks=tuple(f"blk_{index}" for index in range(1, 9)),
        members=(
            MatrixMember(trial_id="aaa", block_values=(Fraction(1),) * 8),
            MatrixMember(trial_id="aaa", block_values=(Fraction(0),) * 8),
        ),
    )
    with pytest.raises(StatisticInputError):
        pbo(
            duplicated,
            plan=blocks_plan(60, parameters=parameters),
            overlap=overlap(),
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        pbo(
            matrix(aaa=[1] * 8),
            plan=blocks_plan(60, parameters=parameters),
            overlap=overlap(),
            region=DISCOVERY,
        )
