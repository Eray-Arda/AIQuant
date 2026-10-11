"""C4 unit: CPCV — the frozen layout, the removal rule, the assertion and the five paths.

The fixture module reproduces the PD35 table; this module checks what the fixture cannot state: the
feature-dependency purge (the C2 compiled graph's lookbacks), an incomplete removal,
a non-uniform calendar, the covering property of the five 1-factorizations of K6, and the reporting
arithmetic of the path metrics.
"""

from __future__ import annotations

import itertools
from fractions import Fraction

import pytest

from aiquant.holdout.seal import Region
from aiquant.search.dsl import compile_source, load_limits
from aiquant.search.stats import (
    CpcvLayout,
    LabelIntersectionError,
    StatisticInputError,
    assert_no_label_intersection,
    calendar_groups,
    cpcv_layout,
    cpcv_paths,
    cpcv_splits,
    equal_groups,
    feature_lookback_days,
    label_intersection_violations,
    load_c4_parameters,
    path_report,
)

DISCOVERY = Region.DISCOVERY
IDS = ("G1", "G2", "G3", "G4", "G5", "G6")


@pytest.fixture(scope="module")
def parameters():  # type: ignore[no-untyped-def]
    return load_c4_parameters()


@pytest.fixture(scope="module")
def layout(parameters):  # type: ignore[no-untyped-def]
    return cpcv_layout(parameters=parameters)


def splits_of(parameters, layout, **overrides):  # type: ignore[no-untyped-def]
    """The 36-row fixture-shaped calendar's splits, with optional overrides."""
    groups = equal_groups(36, groups=layout.groups, group_ids=IDS)
    fields = {
        "label_horizon_days": parameters.pilot_label_horizon_days,
        "embargo_fraction": parameters.embargo_fraction,
        "embargo_floor_days": parameters.embargo_floor_days,
    }
    fields.update(overrides)
    return cpcv_splits(groups, layout=layout, region=DISCOVERY, **fields)


def test_the_layout_is_frozen_and_carries_the_spec_values(parameters, layout) -> None:  # type: ignore[no-untyped-def]
    """PD35's layout: 6 groups, 2 test groups, 15 splits, 5 paths, groups >= 6 months, frozen."""
    assert layout.groups == 6
    assert layout.test_groups == 2
    assert layout.splits == 15
    assert layout.paths == 5
    assert layout.min_group_months == 6
    assert layout.frozen is True
    assert layout.stored_per_split == (
        "group_membership",
        "removed_rows",
        "embargo_lengths",
        "training_transformations",
    )
    assert layout.dispersion.startswith("interquartile_range_of_the_path_metrics")
    assert parameters.cpcv_splits == 15
    assert parameters.cpcv_paths == 5


def test_two_runs_produce_the_identical_arrangement(parameters, layout) -> None:  # type: ignore[no-untyped-def]
    """Nothing in the API can reorder or optimize the split arrangement ([G p.22])."""
    first = splits_of(parameters, layout)
    second = splits_of(parameters, layout)
    assert first == second
    assert len(first) == 15
    assert [split.split_id for split in first] == [f"s{index:02d}" for index in range(1, 16)]
    assert all(split.training_transformations == "none" for split in first)


def test_the_removal_rule_is_exactly_the_label_and_the_embargo(parameters, layout) -> None:  # type: ignore[no-untyped-def]
    """For every split the removed set is the label purge plus the embargo, and nothing else."""
    horizon = parameters.pilot_label_horizon_days
    for split in splits_of(parameters, layout):
        test_rows = set(split.test_rows)
        expected_purge = {
            row
            for row in range(1, 37)
            if row not in test_rows
            and any(row < end and row + horizon >= start for start, end in split.segments)
        }
        assert set(split.purge_rows) == expected_purge, split.split_id
        expected_embargo: set[int] = set()
        for start, end in split.segments:
            days = max(1, -(-(end - start + 1) // 100))  # ceil(0.01 x segment rows), floor 1
            expected_embargo |= {
                row
                for row in (*range(max(start - days, 1), start), *range(end + 1, end + 1 + days))
                if row not in test_rows and row <= 36
            }
        assert set(split.embargo_rows) == expected_embargo - expected_purge, split.split_id
        assert set(split.removed_rows) == expected_purge | expected_embargo, split.split_id
        assert split.training_row_count + len(split.test_rows) + len(split.removed_rows) == 36


def test_a_declared_feature_dependency_extends_the_purge(parameters, layout) -> None:  # type: ignore[no-untyped-def]
    """[G p.21] "Audit feature dependencies, not only labels": the purge grows with a lookback.

    The added rows are re-derived from the read window itself: a feature read at row ``t`` with
    lookback ``L`` consumes rows ``t - L … t`` (R19's completed days; a ``delta(x, days=3)`` read at
    row 5 touches row 2), so every training row whose window reaches a test segment is removed.
    """
    plain = splits_of(parameters, layout)
    extended = splits_of(parameters, layout, feature_lookback_days=(3,))
    assert [item.removed_rows for item in plain] != [item.removed_rows for item in extended]
    grew = [
        item.split_id
        for item, other in zip(plain, extended, strict=True)
        if set(other.removed_rows) > set(item.removed_rows)
    ]
    assert grew, "at least one split's removal must grow with a declared feature lookback"
    for before, after in zip(plain, extended, strict=True):
        test_rows = set(before.test_rows)
        segment_rows = {row for start, end in before.segments for row in range(start, end + 1)}
        expected_feature_purge = {
            row
            for row in range(1, 37)
            if row not in test_rows and set(range(row - 3, row + 1)) & segment_rows
        }
        assert set(after.purge_rows) >= expected_feature_purge, before.split_id
        added = set(after.removed_rows) - set(before.removed_rows)
        assert added <= expected_feature_purge, before.split_id
        assert set(before.removed_rows) <= set(after.removed_rows)
        assert_no_label_intersection(
            after,
            label_horizon_days=parameters.pilot_label_horizon_days,
            feature_lookback_days=(3,),
        )


def test_the_boundary_feature_read_is_purged(parameters, layout) -> None:  # type: ignore[no-untyped-def]
    """A read at ``t = end + L`` touches the segment's last row ``end``: it is purged.

    A ``delta(x, days=3)`` read at row ``end + 3`` consumes row ``end`` (C2 R19's completed days),
    so the row belongs in the removed set. The pre-fix predicate ``t - L + 1 <= end`` left exactly
    this boundary row in training, so this case fails on it, and the fixture module's 36-row
    calendar really produces such a row (asserted here, so the case is not vacuous).
    """
    lookback = 3
    boundary_cases = 0
    for split in splits_of(parameters, layout, feature_lookback_days=(lookback,)):
        test_rows = set(split.test_rows)
        removed = set(split.removed_rows)
        for _start, end in split.segments:
            row = end + lookback
            if row > 36 or row in test_rows:
                continue
            boundary_cases += 1
            assert row in removed, (split.split_id, end, row)
            # the row's window really does reach the segment - by set membership, not the rule
            segment_rows = set(range(_start, end + 1))
            assert set(range(row - lookback, row + 1)) & segment_rows
            # and the pre-fix predicate would have missed it
            assert not (row - lookback + 1 <= end)
    assert boundary_cases > 0


def test_a_violating_removal_is_detected(parameters, layout) -> None:  # type: ignore[no-untyped-def]
    """The assertion refuses a split whose training set still sees a test interval."""
    split = splits_of(parameters, layout)[1]  # G1 + G3: two segments with removals at both edges
    assert (
        label_intersection_violations(
            split,
            label_horizon_days=parameters.pilot_label_horizon_days,
            feature_lookback_days=(),
        )
        == ()
    )
    # the same split with the purge rows put back into training: the label rule must catch them
    leaked = type(split)(
        split_id=split.split_id,
        test_groups=split.test_groups,
        test_rows=split.test_rows,
        segments=split.segments,
        purge_rows=(),
        embargo_rows=split.embargo_rows,
        removed_rows=split.embargo_rows,
        training_rows=tuple(sorted(split.training_rows + split.purge_rows)),
        training_transformations=split.training_transformations,
        edge_removals=split.edge_removals,
        embargo_days=split.embargo_days,
    )
    violations = label_intersection_violations(
        leaked, label_horizon_days=parameters.pilot_label_horizon_days, feature_lookback_days=()
    )
    assert violations == tuple((row, "label") for row in split.purge_rows)
    with pytest.raises(LabelIntersectionError):
        assert_no_label_intersection(
            leaked, label_horizon_days=parameters.pilot_label_horizon_days, feature_lookback_days=()
        )
    with pytest.raises(LabelIntersectionError):
        assert_no_label_intersection(
            split,
            label_horizon_days=parameters.pilot_label_horizon_days,
            feature_lookback_days=(5,),
        )


def test_the_five_paths_are_the_five_factorizations_of_k6(parameters, layout) -> None:  # type: ignore[no-untyped-def]
    """Every split in exactly one path; every group a test group exactly once per path (R9)."""
    groups = equal_groups(36, groups=layout.groups, group_ids=IDS)
    splits = splits_of(parameters, layout)
    paths = cpcv_paths(groups, splits, layout=layout)
    assert len(paths) == 5
    matchings = {frozenset(path.splits) for path in paths}
    assert len(matchings) == 5
    for path in paths:
        assert len(path.splits) == 3
        assert sorted(group for pair in path.test_groups for group in pair) == list(IDS)
        assert len({group for pair in path.test_groups for group in pair}) == 6
    covered = [split for path in paths for split in path.splits]
    assert sorted(covered) == [split.split_id for split in splits]
    # every perfect matching of K6 appears exactly once: the pairings are the 1-factorization
    pairings = {frozenset(frozenset(pair) for pair in path.test_groups) for path in paths}
    assert len(pairings) == 5
    for pairing in pairings:
        assert len(pairing) == 3
    assert {pair for pairing in pairings for pair in pairing} == {
        frozenset(pair) for pair in itertools.combinations(IDS, 2)
    }


def test_path_report_arithmetic(parameters) -> None:  # type: ignore[no-untyped-def]
    """Median, quartiles and worst on the ascending list with the floor(q x n) index."""
    report = path_report(
        {
            "P1": Fraction(1, 10),
            "P2": Fraction(5, 10),
            "P3": Fraction(2, 10),
            "P4": Fraction(9, 10),
            "P5": Fraction(3, 10),
        }
    )
    assert report.sorted_metrics == (
        Fraction(1, 10),
        Fraction(2, 10),
        Fraction(3, 10),
        Fraction(5, 10),
        Fraction(9, 10),
    )
    assert report.median == Fraction(3, 10)
    assert report.q25 == Fraction(2, 10)
    assert report.q75 == Fraction(5, 10)
    assert report.dispersion_iqr == Fraction(3, 10)
    assert report.worst == Fraction(1, 10)
    assert report.index_rule.startswith("nearest-rank floor(q * n)")
    with pytest.raises(StatisticInputError):
        path_report({})


def test_feature_lookbacks_come_from_the_c2_dependency_graph(layout) -> None:  # type: ignore[no-untyped-def]
    """[G p.21, 27]: the purge uses the compiled program's own lookback, not a copied constant."""
    limits = load_limits()
    program = compile_source("score: delta(close, days=7)", limits=limits)
    lookbacks = feature_lookback_days(program)
    assert lookbacks == (7,)
    flat = compile_source("score: close", limits=limits)
    assert feature_lookback_days(flat) == (0,)
    assert program.max_lookback_days == 7


def test_a_non_uniform_calendar_is_handled_by_the_rule(layout) -> None:  # type: ignore[no-untyped-def]
    """Unequal group lengths: the removals follow the rule, and the assertion still holds."""
    rows = (
        (1, 2, 3, 4, 5),
        (6, 7, 8, 9, 10, 11, 12),
        (13, 14, 15),
        (16, 17, 18, 19, 20, 21, 22, 23),
        (24, 25, 26, 27),
        (28, 29, 30, 31, 32, 33, 34, 35),
    )
    groups = calendar_groups(rows, group_ids=IDS)
    splits = cpcv_splits(
        groups,
        layout=layout,
        label_horizon_days=1,
        embargo_fraction=Fraction(9, 100),
        embargo_floor_days=1,
        feature_lookback_days=(2,),
        region=DISCOVERY,
    )
    assert len(splits) == 15
    for split in splits:
        assert split.test_rows
        assert split.training_rows
        assert not set(split.test_rows) & set(split.training_rows)
        assert split.embargo_days >= 1
        assert_no_label_intersection(split, label_horizon_days=1, feature_lookback_days=(2,))
    # a longer maximal segment gets a longer embargo: the split whose test rows form one long
    # run (G4 + G6 are adjacent here) applies ceil(0.09 x 16) = 2 rows at each edge
    longest = max(splits, key=lambda split: max(end - start + 1 for start, end in split.segments))
    span = max(end - start + 1 for start, end in longest.segments)
    assert longest.embargo_days == max(1, -(-(span * 9) // 100)) == 2
    assert min(split.embargo_days for split in splits) == 1


def test_inconsistent_partitions_and_layouts_refuse(layout, parameters) -> None:  # type: ignore[no-untyped-def]
    """A partition that is not a partition, or a layout that does not describe it, refuses."""
    with pytest.raises(StatisticInputError):
        calendar_groups(((1, 2), (3, 4), (5, 5)), group_ids=("A", "B", "C"))
    with pytest.raises(StatisticInputError):
        calendar_groups(((1, 2), (4, 5)), group_ids=("A", "B"))
    with pytest.raises(StatisticInputError):
        calendar_groups(((1, 2), (2, 3)), group_ids=("A", "B"))
    with pytest.raises(StatisticInputError):
        equal_groups(5, groups=6, group_ids=IDS)
    with pytest.raises(StatisticInputError):
        equal_groups(6, groups=6, group_ids=("G1",))
    contradicting = CpcvLayout(
        groups=6,
        test_groups=2,
        splits=10,
        paths=5,
        min_group_months=6,
        stored_per_split=layout.stored_per_split,
        dispersion=layout.dispersion,
        frozen=True,
    )
    with pytest.raises(StatisticInputError):
        cpcv_splits(
            equal_groups(36, groups=6, group_ids=IDS),
            layout=contradicting,
            label_horizon_days=1,
            embargo_fraction=parameters.embargo_fraction,
            embargo_floor_days=1,
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        cpcv_splits(
            equal_groups(30, groups=5, group_ids=("G1", "G2", "G3", "G4", "G5")),
            layout=layout,
            label_horizon_days=1,
            embargo_fraction=parameters.embargo_fraction,
            embargo_floor_days=1,
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        cpcv_splits(
            equal_groups(36, groups=6, group_ids=IDS),
            layout=layout,
            label_horizon_days=-1,
            embargo_fraction=parameters.embargo_fraction,
            embargo_floor_days=1,
            region=DISCOVERY,
        )


def test_the_remaining_cpcv_guards_refuse() -> None:
    """The defensive paths: group/row/split-id mismatches and a lookback that is never negative."""
    with pytest.raises(StatisticInputError):
        calendar_groups(((1, 2), (3, 4)), group_ids=("A",))
    with pytest.raises(StatisticInputError):
        calendar_groups(((), (1, 2)), group_ids=("A", "B"))
    groups = equal_groups(36, groups=6, group_ids=IDS)
    layout = cpcv_layout(parameters=load_c4_parameters())
    with pytest.raises(StatisticInputError):
        cpcv_splits(
            groups,
            layout=layout,
            label_horizon_days=1,
            embargo_fraction=Fraction(1, 100),
            embargo_floor_days=1,
            split_ids=("only-one",),
            region=DISCOVERY,
        )
    with pytest.raises(StatisticInputError):
        cpcv_splits(
            groups,
            layout=layout,
            label_horizon_days=1,
            embargo_fraction=Fraction(1, 100),
            embargo_floor_days=1,
            feature_lookback_days=(-1,),
            region=DISCOVERY,
        )
    groups_with_named_splits = cpcv_splits(
        groups,
        layout=layout,
        label_horizon_days=1,
        embargo_fraction=Fraction(1, 100),
        embargo_floor_days=1,
        split_ids=tuple(f"x{index}" for index in range(15)),
        region=DISCOVERY,
    )
    assert groups_with_named_splits[0].split_id == "x0"
