"""Combinatorial purged cross-validation: the frozen PD35 split component ([G p.22]).

[G p.22]: "Combinatorial purged cross-validation selects multiple test groups from a chronological
partition and removes overlap. With six groups and two test groups, there are 15 splits and five
combinatorial paths; … Implement split generation as a separate tested component. Store group
membership, removed rows, embargo lengths and training transformations for every split. Check that
no label or forbidden feature dependency intersects a test interval. Report path median, dispersion
and worst outcomes without optimizing the split arrangement."

Purging and the embargo are [G p.21]: "Every label has an information interval from forecast time to
outcome end. Remove training labels overlapping evaluation intervals. For adjacent periods, leave a
conservative buffer related to the maximum holding/label horizon. … When training includes dates
after a test block, those training features can also contain observations from the test period.
Audit feature dependencies, not only labels." The frozen values are PD31's (``specs/search_spec.yaml
purge_embargo``): the label/holding horizon (1 day for the daily pilot), the embargo ``max(1 day,
ceil(1 % x test-block days))`` at both edges of every maximal test segment, and "audit feature
dependencies, not only labels" -- the lookbacks come from the C2 compiled program's dependency graph
(:func:`feature_lookback_days`), whose R19 "completed days" counting makes the read at row ``t`` the
window ``[t - L, t]`` (a ``delta(x, days=L)`` consumes ``x(t) - x(t - L)``).

Rows are **the calendar's 1-based row numbers**, exactly the convention the PD35 fixture stores
(``rows: '1-6'``, ``removed_rows: '[7, 12, 19]'``); a row is a decision day of a
one-decision-per-day calendar, and the row → date mapping is the calendar's own object (C1/C3)."""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from aiquant.holdout.seal import Region
from aiquant.search.dsl.compiler import CompiledProgram
from aiquant.search.stats.numeric import Number, StatisticInputError, quantile
from aiquant.search.stats.region import require_discovery_region
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "CalendarGroup",
    "CpcvLayout",
    "CpcvPath",
    "CpcvSplit",
    "EdgeRemoval",
    "LabelIntersectionError",
    "PathReport",
    "RemovalKind",
    "SegmentEdge",
    "assert_no_label_intersection",
    "calendar_groups",
    "cpcv_layout",
    "cpcv_paths",
    "cpcv_splits",
    "equal_groups",
    "feature_lookback_days",
    "label_intersection_violations",
    "path_report",
]

#: PD35: dispersion is the interquartile range of the path metrics across the five paths.
_QUARTILES: tuple[Fraction, Fraction, Fraction] = (Fraction(1, 4), Fraction(1, 2), Fraction(3, 4))


class SegmentEdge(StrEnum):
    """Which edge of a maximal test segment a removal sits on ([G p.21]; fixture R8)."""

    LEADING = "leading"
    TRAILING = "trailing"


class RemovalKind(StrEnum):
    """Why a training row is removed: a label interval ([G p.21]) or the conservative embargo."""

    PURGE = "purge"
    EMBARGO = "embargo"


class LabelIntersectionError(ValueError):
    """A training row left in a split still carries test information (a split-construction bug)."""


@dataclass(frozen=True, slots=True)
class CpcvLayout:
    """PD35's frozen layout. ``frozen`` is structural: nothing in the API can reorder the splits."""

    groups: int
    test_groups: int
    splits: int
    paths: int
    min_group_months: int
    stored_per_split: tuple[str, ...]
    dispersion: str
    frozen: bool


def cpcv_layout(*, parameters: C4Parameters) -> CpcvLayout:
    """PD35's 6 groups x 2 test groups → 15 splits / 5 paths, from the frozen spec."""
    return CpcvLayout(
        groups=parameters.cpcv_groups,
        test_groups=parameters.cpcv_test_groups,
        splits=parameters.cpcv_splits,
        paths=parameters.cpcv_paths,
        min_group_months=parameters.cpcv_min_group_months,
        stored_per_split=parameters.cpcv_stored_per_split,
        dispersion=parameters.cpcv_dispersion,
        frozen=True,
    )


@dataclass(frozen=True, slots=True)
class CalendarGroup:
    """One group of the chronological partition: its id and the calendar rows it holds."""

    group_id: str
    rows: tuple[int, ...]


def equal_groups(
    calendar_rows: int, *, groups: int, group_ids: tuple[str, ...]
) -> tuple[CalendarGroup, ...]:
    """Split ``1 .. calendar_rows`` into ``groups`` consecutive groups of near-equal length.

    The fixture's 36-row calendar into 6 groups of 6 (R8's one-decision-per-day pilot shape).

    Raises:
        StatisticInputError: fewer rows than groups, or ``group_ids`` of the wrong length.
    """
    if groups < 1 or calendar_rows < groups:
        raise StatisticInputError("a partition needs at least one row per group")
    if len(group_ids) != groups:
        raise StatisticInputError(f"{len(group_ids)} group ids for {groups} groups")
    bounds = [1 + (index * calendar_rows) // groups for index in range(groups + 1)]
    return tuple(
        CalendarGroup(
            group_id=group_ids[index], rows=tuple(range(bounds[index], bounds[index + 1]))
        )
        for index in range(groups)
    )


def calendar_groups(
    rows: tuple[tuple[int, ...], ...], *, group_ids: tuple[str, ...]
) -> tuple[CalendarGroup, ...]:
    """Build the partition from explicit row lists (the caller's frozen calendar).

    Raises:
        StatisticInputError: the rows do not form a partition of one contiguous calendar, or the ids
            do not match the group count.
    """
    if len(group_ids) != len(rows):
        raise StatisticInputError(f"{len(group_ids)} group ids for {len(rows)} groups")
    seen: set[int] = set()
    for group_rows in rows:
        if not group_rows:
            raise StatisticInputError("a group holds at least one row")
        for row in group_rows:
            if row in seen:
                raise StatisticInputError(f"row {row} appears in two groups")
            seen.add(row)
    if seen and seen != set(range(1, max(seen) + 1)):
        raise StatisticInputError("the groups must partition the calendar's rows with no gap")
    return tuple(
        CalendarGroup(group_id=group_ids[index], rows=tuple(sorted(group_rows)))
        for index, group_rows in enumerate(rows)
    )


@dataclass(frozen=True, slots=True)
class EdgeRemoval:
    """One edge removal: the segment, the edge, the kind, the rows and the removal's length."""

    segment: tuple[int, int]
    edge: SegmentEdge
    kind: RemovalKind
    rows: tuple[int, ...]
    length_days: int


@dataclass(frozen=True, slots=True)
class CpcvSplit:
    """One split with everything `[G p.22]`/PD35 requires to be stored for it."""

    split_id: str
    test_groups: tuple[str, ...]
    test_rows: tuple[int, ...]
    segments: tuple[tuple[int, int], ...]
    purge_rows: tuple[int, ...]
    embargo_rows: tuple[int, ...]
    removed_rows: tuple[int, ...]
    training_rows: tuple[int, ...]
    training_transformations: str
    edge_removals: tuple[EdgeRemoval, ...]
    embargo_days: int

    @property
    def training_row_count(self) -> int:
        """The number of training rows (the fixture's ``training_rows`` count)."""
        return len(self.training_rows)

    @property
    def embargo_lengths(self) -> dict[str, int]:
        """The configured removal length at each maximal-segment edge ([G p.22], fixture R8).

        PD31's embargo is ``max(floor, ceil(fraction x segment rows))`` at **both** edges of every
        maximal test segment, and on a one-decision-per-day calendar the label purge coincides with
        it (one row per edge); the calendar's ends have no row to remove, so the configured length
        what this field reports and :attr:`edge_removals` records the rows actually removed.
        """
        return {"leading": self.embargo_days, "trailing": self.embargo_days}


def cpcv_splits(
    groups: tuple[CalendarGroup, ...],
    *,
    layout: CpcvLayout,
    label_horizon_days: int,
    embargo_fraction: Fraction,
    embargo_floor_days: int,
    feature_lookback_days: tuple[int, ...] = (),
    split_ids: tuple[str, ...] | None = None,
    training_transformations: str = "none",
    region: Region,
) -> tuple[CpcvSplit, ...]:
    """The frozen split table: every ``C(groups, test_groups)`` split with its removals.

    For each split the implementation computes, per **maximal test segment**:

    * the ``purge`` rows -- the training rows whose label interval ``(t, t + label_horizon]``
    intersects the segment ([G p.21] "Remove training labels overlapping evaluation intervals"),
    plus, for every declared feature lookback ``L``, the training rows whose feature window
    ``[t - L, t]`` reaches into the segment ([G p.21] "Audit feature dependencies, not only labels";
    the lookbacks are the C2 compiled program's own ``lookback_days``, see
    :func:`feature_lookback_days`); * the ``embargo``
    rows -- ``max(floor, ceil(fraction x segment rows))`` rows at both edges (PD31; [G p.21] "The
    original's fixed 1% embargo is a starting heuristic").

    ``removed_rows`` is the union, minus any row that is itself a test row ([G p.21]'s exclusion);
    every removal is recorded with its edge and its length, and :func:`assert_no_label_intersection`
    re-checks the result before it is returned.

    Args:
        groups: the chronological partition (see :func:`equal_groups` / :func:`calendar_groups`).
        layout: the frozen PD35 layout.
        label_horizon_days: the trial's label/holding horizon in rows (PD31's pilot: 1).
        embargo_fraction: PD31's fraction (``purge_embargo.embargo_fraction``).
        embargo_floor_days: PD31's floor, so a short block never has a zero embargo.
        feature_lookback_days: the compiled graph's lookbacks (empty when no dependency is
            declared).
        split_ids: the ids to assign, ``s01…`` by default (the fixture's convention).
        training_transformations: what the training rows were transformed with ([G p.22] "store …
            training transformations"); the 0C pilot fits nothing, recorded as ``none``.
        region: the read region -- family statistics are discovery-only (PD51).

    Returns:
        The splits, in the order of :func:`itertools.combinations` over the group indices (the
            fixture's ``s01 … s15``).

    Raises:
        StatisticInputError: the partition's size disagrees with the layout, a negative horizon or a
            negative lookback.
    """
    require_discovery_region(region, what="the CPCV split table")
    if len(groups) != layout.groups:
        raise StatisticInputError(
            f"the partition holds {len(groups)} groups but PD35's layout freezes {layout.groups}"
        )
    if label_horizon_days < 0 or any(lookback < 0 for lookback in feature_lookback_days):
        raise StatisticInputError("a label horizon and a feature lookback are never negative")
    expected = math.comb(len(groups), layout.test_groups)
    if expected != layout.splits:
        raise StatisticInputError(
            f"C({len(groups)}, {layout.test_groups}) = {expected} splits, "
            f"not the layout's {layout.splits}"
        )
    calendar_rows = tuple(sorted(row for group in groups for row in group.rows))
    ids = (
        split_ids
        if split_ids is not None
        else tuple(f"s{index:02d}" for index in range(1, expected + 1))
    )
    if len(ids) != expected:
        raise StatisticInputError(f"{len(ids)} split ids for {expected} splits")
    splits: list[CpcvSplit] = []
    for index, chosen in enumerate(itertools.combinations(range(len(groups)), layout.test_groups)):
        test_groups = tuple(groups[position].group_id for position in chosen)
        test_rows = tuple(sorted(row for position in chosen for row in groups[position].rows))
        segments = _segments(test_rows)
        removals = tuple(
            removal
            for segment in segments
            for removal in _edge_removals(
                segment,
                calendar_rows=calendar_rows,
                test_rows=frozenset(test_rows),
                label_horizon_days=label_horizon_days,
                feature_lookback_days=feature_lookback_days,
                embargo_fraction=embargo_fraction,
                embargo_floor_days=embargo_floor_days,
            )
        )
        purge_rows = tuple(
            sorted(
                {
                    row
                    for removal in removals
                    for row in removal.rows
                    if removal.kind is RemovalKind.PURGE
                }
            )
        )
        embargo_rows = tuple(
            sorted(
                {
                    row
                    for removal in removals
                    for row in removal.rows
                    if removal.kind is RemovalKind.EMBARGO
                }
                - set(purge_rows)
            )
        )
        removed = tuple(sorted(set(purge_rows) | set(embargo_rows)))
        embargo_days = max(
            _embargo_days(segment, embargo_fraction=embargo_fraction, floor_days=embargo_floor_days)
            for segment in segments
        )
        split = CpcvSplit(
            split_id=ids[index],
            test_groups=test_groups,
            test_rows=test_rows,
            segments=segments,
            purge_rows=purge_rows,
            embargo_rows=embargo_rows,
            removed_rows=removed,
            training_rows=tuple(
                row
                for row in calendar_rows
                if row not in set(test_rows) and row not in set(removed)
            ),
            training_transformations=training_transformations,
            edge_removals=removals,
            embargo_days=embargo_days,
        )
        assert_no_label_intersection(
            split,
            label_horizon_days=label_horizon_days,
            feature_lookback_days=feature_lookback_days,
        )
        splits.append(split)
    return tuple(splits)


def _segments(test_rows: tuple[int, ...]) -> tuple[tuple[int, int], ...]:
    """The maximal contiguous runs of the test rows, as inclusive ``(start, end)`` pairs."""
    segments: list[tuple[int, int]] = []
    start = previous = test_rows[0]
    for row in test_rows[1:]:
        if row == previous + 1:
            previous = row
            continue
        segments.append((start, previous))
        start = previous = row
    segments.append((start, previous))
    return tuple(segments)


def _edge_removals(
    segment: tuple[int, int],
    *,
    calendar_rows: tuple[int, ...],
    test_rows: frozenset[int],
    label_horizon_days: int,
    feature_lookback_days: tuple[int, ...],
    embargo_fraction: Fraction,
    embargo_floor_days: int,
) -> tuple[EdgeRemoval, ...]:
    """The purge and embargo removals of one maximal test segment (both edges)."""
    start, end = segment
    embargo_days = _embargo_days(
        segment, embargo_fraction=embargo_fraction, floor_days=embargo_floor_days
    )
    purge_rows = tuple(
        sorted(
            {
                row
                for row in calendar_rows
                if row not in test_rows and _label_intersects(row, label_horizon_days, segment)
            }
            | {
                row
                for row in calendar_rows
                if row not in test_rows
                for lookback in feature_lookback_days
                if _feature_intersects(row, lookback, segment)
            }
        )
    )
    leading = tuple(row for row in purge_rows if row < start)
    trailing = tuple(row for row in purge_rows if row > end)
    embargo_leading = tuple(
        row
        for row in range(max(start - embargo_days, calendar_rows[0]), start)
        if row not in test_rows and row not in purge_rows
    )
    embargo_trailing = tuple(
        row
        for row in range(end + 1, end + 1 + embargo_days)
        if row <= calendar_rows[-1] and row not in test_rows and row not in purge_rows
    )
    removals: list[EdgeRemoval] = []
    if leading:
        removals.append(
            EdgeRemoval(
                segment=segment,
                edge=SegmentEdge.LEADING,
                kind=RemovalKind.PURGE,
                rows=leading,
                length_days=label_horizon_days,
            )
        )
    if trailing:  # a feature dependency reaches into the segment from after it ([G p.21])
        removals.append(
            EdgeRemoval(
                segment=segment,
                edge=SegmentEdge.TRAILING,
                kind=RemovalKind.PURGE,
                rows=trailing,
                length_days=max(feature_lookback_days),
            )
        )
    if embargo_leading:
        removals.append(
            EdgeRemoval(
                segment=segment,
                edge=SegmentEdge.LEADING,
                kind=RemovalKind.EMBARGO,
                rows=embargo_leading,
                length_days=embargo_days,
            )
        )
    if embargo_trailing:
        removals.append(
            EdgeRemoval(
                segment=segment,
                edge=SegmentEdge.TRAILING,
                kind=RemovalKind.EMBARGO,
                rows=embargo_trailing,
                length_days=embargo_days,
            )
        )
    return tuple(removals)


def _embargo_days(segment: tuple[int, int], *, embargo_fraction: Fraction, floor_days: int) -> int:
    """PD31's embargo at one maximal test segment's edges.

    ``max(floor, ceil(fraction x segment rows))``: the frozen floor (default 1 day) keeps a short
    block from having a zero embargo and the fraction is the [G p.21] 1 % starting heuristic.
    """
    start, end = segment
    return max(floor_days, math.ceil(float(embargo_fraction) * (end - start + 1)))


def _label_intersects(row: int, horizon_days: int, segment: tuple[int, int]) -> bool:
    """Whether ``(row, row + horizon]`` intersects ``segment`` ([G p.21] label interval)."""
    if horizon_days <= 0:
        return False
    start, end = segment
    return row < end and row + horizon_days >= start


def _feature_intersects(row: int, lookback_days: int, segment: tuple[int, int]) -> bool:
    """Whether a feature read at ``row`` (window ``[row - L, row]``, R19's counting) reaches it.

    ``[G p.27]``'s maximum lookback counts **completed days**: a ``delta(x, days=L)`` read at row
    ``t`` consumes ``x(t) - x(t - L)``, so the oldest input row is ``t - L`` (the C2 dependency
    graph's own ``lookback_days``; `[G p.21]` "Audit feature dependencies, not only labels"). The
    window therefore touches the segment iff ``row >= start`` and ``row - L <= end``.
    """
    if lookback_days <= 0:
        return False
    start, end = segment
    return row >= start and row - lookback_days <= end


def label_intersection_violations(
    split: CpcvSplit,
    *,
    label_horizon_days: int,
    feature_lookback_days: tuple[int, ...] = (),
) -> tuple[tuple[int, str], ...]:
    """The training rows of ``split`` that still carry test information ([G p.21]).

    A violation is a training row whose label interval intersects a test segment, or whose feature
    window reaches into one: ``(row, 'label' | 'feature')``. The frozen splits have none; the
    function exists so the property is asserted against the produced table rather than assumed.

    The feature check is **independent of the purge predicate**: it materialises the row's whole
    read window ``[row - L, row]`` (the C2 dependency graph's lookback, R19's completed days) and
    intersects it with the segment's own rows as sets, so a mutation of the removal arithmetic
    cannot make the assertion agree with it.
    """
    violations: list[tuple[int, str]] = []
    segment_rows = {row for start, end in split.segments for row in range(start, end + 1)}
    for row in split.training_rows:
        for segment in split.segments:
            if _label_intersects(row, label_horizon_days, segment):
                violations.append((row, "label"))
                break
            if any(
                lookback > 0 and set(range(row - lookback, row + 1)) & segment_rows
                for lookback in feature_lookback_days
            ):
                violations.append((row, "feature"))
                break
    return tuple(violations)


def assert_no_label_intersection(
    split: CpcvSplit,
    *,
    label_horizon_days: int,
    feature_lookback_days: tuple[int, ...] = (),
) -> None:
    """Refuse a split whose training rows still see a test interval ([G p.22]).

    "Check that no label or forbidden feature dependency intersects a test interval."

    Raises:
        LabelIntersectionError: at least one training row carries test information.
    """
    violations = label_intersection_violations(
        split,
        label_horizon_days=label_horizon_days,
        feature_lookback_days=feature_lookback_days,
    )
    if violations:
        raise LabelIntersectionError(
            f"{split.split_id}: training rows {violations} still intersect a test segment "
            f"(segments {split.segments}); the removal is incomplete"
        )


def feature_lookback_days(program: CompiledProgram) -> tuple[int, ...]:
    """The trailing rows a compiled program reads at one decision -- from the C2 dependency graph.

    The lookback of each root node of the compilation unit is the number of completed days between
    the decision instant and the oldest input the expression reads ([G p.27] "maximum lookback",
    R19), so a training decision ``t`` reads rows ``[t - lookback, t]`` -- a ``delta(x, days=L)``
    read at ``t`` consumes ``x(t) - x(t - L)``, which the C2 reference engine's own evaluation
    confirms. That is exactly the feature dependency [G p.21] asks to audit beside the labels, and
    PD31's purge adds it to the label horizon."""
    graph = program.dependency_graph
    roots = set(graph.roots)
    lookbacks = {node.lookback_days for node in graph.nodes if not roots or node.node_id in roots}
    return tuple(sorted(lookbacks))


@dataclass(frozen=True, slots=True)
class CpcvPath:
    """One combinatorial path: three splits that test every group exactly once (fixture R9)."""

    path_id: str
    splits: tuple[str, ...]
    test_groups: tuple[tuple[str, str], ...]


def cpcv_paths(
    groups: tuple[CalendarGroup, ...],
    splits: tuple[CpcvSplit, ...],
    *,
    layout: CpcvLayout,
) -> tuple[CpcvPath, ...]:
    """The five combinatorial paths: the perfect matchings of ``K6`` (fixture R9).

    Generated by the round-robin circle method (a labeling choice; the checked content is the
    covering property -- every split in exactly one path, every group a test group exactly once per
    path), which the tests assert rather than a historical label.

    Raises:
        StatisticInputError: the number of paths differs from the frozen layout.
    """
    ids = [group.group_id for group in groups]
    by_pairing = {frozenset(split.test_groups): split.split_id for split in splits}
    fixed = ids[-1]
    circle = ids[:-1]
    paths: list[CpcvPath] = []
    for index in range(len(circle)):
        pairing = [(fixed, circle[0])] + [
            (circle[position], circle[len(circle) - position])
            for position in range(1, len(circle) // 2 + 1)
        ]
        normalised: tuple[tuple[str, str], ...] = tuple(
            (min(pair), max(pair)) for pair in sorted(pairing)
        )
        try:
            member_ids = tuple(by_pairing[frozenset(pair)] for pair in normalised)
        except KeyError as exc:  # pragma: no cover - a partition always carries every pairing
            raise StatisticInputError(f"no split for the pairing {exc}") from None
        paths.append(
            CpcvPath(
                path_id=f"P{index + 1}",
                splits=tuple(sorted(member_ids)),
                test_groups=normalised,
            )
        )
        circle = [circle[-1], *circle[:-1]]
    if len(paths) != layout.paths:
        raise StatisticInputError(
            f"the 1-factorisation gives {len(paths)} paths, not the layout's {layout.paths}"
        )
    return tuple(paths)


@dataclass(frozen=True, slots=True)
class PathReport:
    """The PD35 reporting arithmetic over the paths' metrics: median, IQR dispersion and worst."""

    path_metrics: tuple[tuple[str, Number], ...]
    sorted_metrics: tuple[Number, ...]
    median: Number
    q25: Number
    q75: Number
    dispersion_iqr: Number
    worst: Number
    index_rule: str


def path_report(path_metrics: Mapping[str, Number]) -> PathReport:
    """Median, quartiles (nearest rank ``floor(q·n)``) and worst of the paths' metrics.

    Raises:
        StatisticInputError: no path metric was supplied.
    """
    if not path_metrics:
        raise StatisticInputError("a path report needs at least one path metric")
    ordered = tuple(sorted(path_metrics.values()))
    q25, median, q75 = (quantile(ordered, level) for level in _QUARTILES)
    return PathReport(
        path_metrics=tuple(sorted(path_metrics.items())),
        sorted_metrics=ordered,
        median=median,
        q25=q25,
        q75=q75,
        dispersion_iqr=q75 - q25,
        worst=ordered[0],
        index_rule="nearest-rank floor(q * n), 0-based, on the ascending list (fixture R13/PD35)",
    )
