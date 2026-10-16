"""The frozen decision function's screens: feasibility, cost and the PD52 neighborhood.

Authority: ``docs/search_protocol.md`` §(e) stages 1-3, [G p.29] (the reject list and the
neighborhood screen), PD42 (the cost scenarios: the decision is taken at **1x**, 2x and 3x are
computed and reported, and no scenario is ever switched) and PD52 (the declared neighborhood grid,
its caps and its screen).

Every check is exact and inspectable; a rejection is a **reason code**, never a silent drop:

* feasibility - the [G p.29] list: insufficient valid history, impossible orders (the frozen book
  cannot be formed), unidentified return sources (the account identity does not reconcile),
  unresolved terminal positions (a holding the world does not price and no rule resolves - a
  position the walk closed at its last observed close is RESOLVED and therefore inert, D130),
  excessive concentration (a held weight above the frozen instrument cap) and reliance on an
  unavailable input (the compiled program names a field the evaluator cannot read);
* cost - the candidate's mean daily **net** return at the decision scenario (1x) must be positive
  (the neighborhood screen's own "positive net mean", [G p.29]); 2x and 3x are computed and
  reported for every evaluated candidate and never decide (PD42);
* neighborhood - PD52's declared grid (±1 window-grid step on each declared window, ±1 step on each
  declared parameter, plus one universe variant), the <= 8 **variant slots** cap and the <= 200
  evaluations cap, and the [G p.29] screen: the neighborhood **median** retains at least half the
  selected variant's positive net mean under identical risk normalization. The slots are counted
  over declared slots while the evaluations actually run are deduplicated by canonical hash
  (reading C6-R4; the fixture's 7 slots → 6 distinct evaluations).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Final

from aiquant.search.dsl import CompiledProgram, DslLimits
from aiquant.search.eval import FrozenPortfolioSpec, Legs, SummaryMoments
from aiquant.search.eval.world import WorldTables

__all__ = [
    "FEASIBILITY_REJECTIONS",
    "CostOutcome",
    "FeasibilityOutcome",
    "NeighborhoodOutcome",
    "NeighborhoodSlot",
    "cost_decision",
    "cost_screen",
    "feasibility_screen",
    "neighborhood_screen",
    "neighborhood_slots",
    "refused_neighborhood",
    "universe_variant_source",
]

#: The [G p.29] feasibility reject codes, in the order the screen tests them.
FEASIBILITY_REJECTIONS: Final[tuple[str, ...]] = (
    "insufficient_valid_history",
    "impossible_orders",
    "unidentified_return_sources",
    "unresolved_terminal_positions",
    "excessive_concentration",
    "reliance_on_an_unavailable_input",
)


@dataclass(frozen=True, slots=True)
class FeasibilityOutcome:
    """One candidate's feasibility outcome: passed, or the reason code that rejected it."""

    candidate: str
    passed: bool
    code: str | None
    detail: str


@dataclass(frozen=True, slots=True)
class CostOutcome:
    """One candidate's cost screen: the three scenario means, the decision and the reason."""

    candidate: str
    net_mean_1x: Fraction
    net_mean_2x: Fraction | None
    net_mean_3x: Fraction | None
    passed: bool
    code: str | None
    detail: str


@dataclass(frozen=True, slots=True)
class NeighborhoodSlot:
    """One declared slot: what it perturbs, its hash and its duplicate link."""

    slot_kind: str
    source: str
    canonical_hash: str
    duplicate_of: str | None


@dataclass(frozen=True, slots=True)
class NeighborhoodOutcome:
    """One candidate's neighborhood: its declared slots, its distinct evaluations and the screen.

    ``median_net_mean`` is ``None`` exactly when the study was **refused before it ran** (§16.2: a
    slot colliding with a differently-declared walk refuses the candidate's study with
    ``declared_parameters_conflict``): a refused study has no median, and missing is never zero. A
    study that ran always reports its median, passing or failing.
    """

    candidate: str
    slots: tuple[NeighborhoodSlot, ...]
    variant_slots: int
    evaluations_run: int
    median_net_mean: Fraction | None
    selected_net_mean: Fraction
    threshold: Fraction
    passed: bool
    code: str | None


def feasibility_screen(
    *,
    candidate: str,
    program: CompiledProgram,
    legs: Sequence[Legs],
    summary: SummaryMoments,
    day_records: Sequence[Any],
    world: WorldTables,
    portfolio: FrozenPortfolioSpec,
    history_days_available: int,
    available_fields: frozenset[str],
) -> FeasibilityOutcome:
    """The [G p.29] feasibility screen's first pass over a completed evaluation.

    Args:
        candidate: the candidate's canonical hash (the record's own id).
        program: the compiled object (its declared lookback and dependency-graph fields are read
            here).
        legs: the book's per-decision legs (the frozen portfolio rule's own output).
        summary: the evaluator's summary moments (the identity residual is the account check).
        day_records: the evaluator's per-day records (weights and terminal states).
        world: the loaded world (a terminal position is one the world no longer prices).
        portfolio: the frozen portfolio specification (the concentration cap).
        history_days_available: the daily-bar history the world holds before the first decision.
        available_fields: the fields the evaluator can read (the C2/C3 declared set).
    """
    if program.max_lookback_days > history_days_available:
        return FeasibilityOutcome(
            candidate=candidate,
            passed=False,
            code="insufficient_valid_history",
            detail=(
                f"the program needs {program.max_lookback_days} days of history but the world "
                f"holds {history_days_available} before the first decision"
            ),
        )
    unavailable = sorted(set(program.dependency_graph.field_ids) - available_fields)
    if unavailable:
        return FeasibilityOutcome(
            candidate=candidate,
            passed=False,
            code="reliance_on_an_unavailable_input",
            detail=f"the compiled program reads {unavailable}, which the evaluator cannot read",
        )
    if not any(leg.available for leg in legs):
        reasons = {leg.unavailable_reason for leg in legs if leg.unavailable_reason is not None}
        return FeasibilityOutcome(
            candidate=candidate,
            passed=False,
            code="impossible_orders",
            detail=f"the frozen book could not be formed at any decision: {sorted(reasons)}",
        )
    if summary.max_identity_residual != 0:
        return FeasibilityOutcome(
            candidate=candidate,
            passed=False,
            code="unidentified_return_sources",
            detail=(
                f"the account identity does not reconcile (residual "
                f"{summary.max_identity_residual})"
            ),
        )
    over_cap = sorted(
        {
            instrument
            for record in day_records
            for instrument, weight in record.target_weights.items()
            if abs(weight) > portfolio.instrument_weight_max
        }
    )
    if over_cap:
        return FeasibilityOutcome(
            candidate=candidate,
            passed=False,
            code="excessive_concentration",
            detail=f"{over_cap} exceed the frozen instrument cap {portfolio.instrument_weight_max}",
        )
    terminal = sorted(
        {
            instrument
            for record in day_records
            for instrument in record.held_before
            # a position the walk RESOLVED this day is inert, never "unresolved" (D130): the
            # class-10 termination closed it at its last observed close, so the day record names it
            if instrument not in {exit_.instrument_id for exit_ in record.terminations}
            and world.daily_bar(instrument, _day_index(world, record.day_iso)) is None
        }
    )
    if terminal:
        return FeasibilityOutcome(
            candidate=candidate,
            passed=False,
            code="unresolved_terminal_positions",
            detail=f"{terminal} are held on a day the world does not price",
        )
    return FeasibilityOutcome(candidate=candidate, passed=True, code=None, detail="feasible")


def _day_index(world: WorldTables, day_iso: str) -> int:
    """The world's day index of a quoted date (the M2 ``day`` column)."""
    for index, date_iso in world.day_dates.items():
        if date_iso == day_iso:
            return index
    return -1


def cost_decision(net_mean_1x: Fraction) -> bool:
    """The cost screen's decision: the candidate's mean daily net return at 1x is positive.

    [G p.29] is the neighbourhood screen's own phrase ("positive net mean"); the decision scenario
    is PD42's frozen 1x, and a non-positive mean cannot be selected under the frozen rule, so a
    non-positive candidate is rejected here rather than carried to the primary test.
    """
    return net_mean_1x > 0


def cost_screen(
    *,
    candidate: str,
    net_mean_1x: Fraction,
    net_mean_2x: Fraction | None = None,
    net_mean_3x: Fraction | None = None,
) -> CostOutcome:
    """The [G p.29]/PD42 cost screen: the 1x scenario decides, 2x and 3x are reported."""
    passed = cost_decision(net_mean_1x)
    return CostOutcome(
        candidate=candidate,
        net_mean_1x=net_mean_1x,
        net_mean_2x=net_mean_2x,
        net_mean_3x=net_mean_3x,
        passed=passed,
        code=None if passed else "net_mean_not_positive_at_1x",
        detail=(
            "the 1x net mean is positive"
            if passed
            else "the candidate's net mean at the frozen 1x decision scenario is not positive"
        ),
    )


def universe_variant_source(source: str, *, mask_key: str = "mask") -> str:
    """The PD52 universe variant: the declared cross-sectional universe is replaced by the panel.

    The declared universe is the decision's eligible cross-section (PD44's skip rule); the variant
    declares the unrestricted panel instead, so the neighborhood studies whether the eligibility
    restriction carries the result.
    """
    lines = source.splitlines()
    out: list[str] = []
    for line in lines:
        if line.startswith(f"{mask_key}:"):
            out.append(f"{mask_key}: close > 0")
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def neighborhood_slots(
    *,
    source: str,
    declared_windows_days: Sequence[int],
    declared_parameters: Sequence[tuple[str, Fraction]],
    limits: DslLimits,
) -> tuple[str, ...]:
    """PD52's declared slots as source texts, in the declared order.

    ``±1 window-grid step`` on each declared window uses the PD43 grid's own neighbours
    (:meth:`aiquant.search.dsl.DslLimits.nearest_grid_members`), ``±1 step`` on each declared
    parameter is a declared value step (no parameter is declared in the scripted families, so that
    group is empty), and one universe variant is appended. The cap is ``<= 8`` slots; a grid that
    would exceed it refuses rather than silently dropping slots.
    """
    slots: list[str] = []
    for window in declared_windows_days:
        below, above = limits.nearest_grid_members(window)
        if below != window:
            slots.append(_with_window(source, window, below))
        if above != window:
            slots.append(_with_window(source, window, above))
    for name, value in declared_parameters:
        step = Fraction(1)
        slots.append(_with_parameter(source, name, value - step))
        slots.append(_with_parameter(source, name, value + step))
    slots.append(universe_variant_source(source))
    return tuple(slots)


def _with_window(source: str, window: int, replacement: int) -> str:
    """The source with one declared window replaced by another grid member."""
    return source.replace(f"days={window}d", f"days={replacement}d")


def _with_parameter(source: str, name: str, value: Fraction) -> str:
    """The source with one declared parameter bound to a new value (declared, never fitted)."""
    text = str(value) if value.denominator != 1 else str(value.numerator)
    return f"{source}\n# parameter {name} = {text}\n"


def neighborhood_screen(
    *,
    candidate: str,
    slots: Sequence[str],
    canonical_hashes: Sequence[str | None],
    selected_net_mean: Fraction,
    slot_net_means: Mapping[str, Fraction],
    max_slots: int,
) -> NeighborhoodOutcome:
    """The [G p.29] neighborhood screen over a candidate's declared slots.

    Args:
        candidate: the selected variant's canonical hash.
        slots: the declared slot source texts, in the declared order.
        canonical_hashes: the compiled hash of each slot (``None`` when the slot did not compile).
        selected_net_mean: the selected variant's mean daily net return (must be positive).
        slot_net_means: canonical hash -> the slot's mean daily net return under the SAME risk
            normalization (the frozen portfolio specification is not varied).
        max_slots: PD52's ``<= 8`` cap.
    """
    if len(slots) > max_slots:
        raise ValueError(f"a neighborhood declares at most {max_slots} variants, got {len(slots)}")
    outcomes: list[NeighborhoodSlot] = []
    seen: dict[str, str] = {}
    distinct: list[str] = []
    for slot, hashed in zip(slots, canonical_hashes, strict=True):
        if hashed is None:
            outcomes.append(
                NeighborhoodSlot(
                    slot_kind=_slot_kind(slot), source=slot, canonical_hash="", duplicate_of=None
                )
            )
            continue
        duplicate_of = seen.get(hashed)
        if duplicate_of is None:
            seen[hashed] = hashed
            distinct.append(hashed)
        outcomes.append(
            NeighborhoodSlot(
                slot_kind=_slot_kind(slot),
                source=slot,
                canonical_hash=hashed,
                duplicate_of=duplicate_of,
            )
        )
    values = sorted(slot_net_means[hashed] for hashed in distinct if hashed in slot_net_means)
    median = _median(values)
    threshold = selected_net_mean / 2
    passed = selected_net_mean > 0 and median >= threshold
    return NeighborhoodOutcome(
        candidate=candidate,
        slots=tuple(outcomes),
        variant_slots=len(slots),
        evaluations_run=len(distinct),
        median_net_mean=median,
        selected_net_mean=selected_net_mean,
        threshold=threshold,
        passed=passed,
        code=None if passed else "neighborhood_median_below_half",
    )


def refused_neighborhood(
    *,
    candidate: str,
    slots: Sequence[str],
    canonical_hashes: Sequence[str | None],
    selected_net_mean: Fraction,
    code: str,
) -> NeighborhoodOutcome:
    """A neighborhood study the pipeline refused **before it ran** (§16.2).

    The refusal the declaration gate produces: a slot's canonical text collides with a walk made
    under another declared table, and the study cannot be completed at the candidate's own
    declaration (serving the other walk's mean is forbidden; silently dropping the slot would
    weaken the study; re-walking the text under a second declaration is the escalated C6-R17
    identity question). The outcome therefore reports the **declared** slots (their own hashes, the
    uncompiled ones as ``neighborhood_screen`` reports them), ``evaluations_run = 0`` — nothing ran
    — no median (``None``, never a zero) and the refusal's own code, with ``passed = False``.

    ``threshold`` stays the candidate's own derived value (the selected mean's half): it depends on
    nothing the refusal touched, and the frozen rule's own threshold is published whether a study
    ran or not.
    """
    outcomes = tuple(
        NeighborhoodSlot(
            slot_kind=_slot_kind(slot),
            source=slot,
            canonical_hash="" if hashed is None else hashed,
            duplicate_of=None,
        )
        for slot, hashed in zip(slots, canonical_hashes, strict=True)
    )
    return NeighborhoodOutcome(
        candidate=candidate,
        slots=outcomes,
        variant_slots=len(slots),
        evaluations_run=0,
        median_net_mean=None,
        selected_net_mean=selected_net_mean,
        threshold=selected_net_mean / 2,
        passed=False,
        code=code,
    )


def _slot_kind(source: str) -> str:
    """The declared kind of one slot (window step, parameter step or universe variant)."""
    if "close > 0" in source:
        return "universe_variant"
    if source.rstrip().endswith(tuple("0123456789")) and "# parameter" in source:
        return "parameter_step"
    return "window_step"


def _median(values: Sequence[Fraction]) -> Fraction:
    """The median of a non-empty sequence of exact values (the lower middle when even).

    Raises:
        ValueError: the sequence is empty (an empty neighborhood has no median, never 0).
    """
    if not values:
        raise ValueError("a neighborhood median needs at least one evaluated slot")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
