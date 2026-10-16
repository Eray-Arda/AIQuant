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

The declared grid's construction is in :func:`neighborhood_slots` (design: ``specs/p2_design.md``
§16.7). Every declared slot is a **genuine, compilable perturbation** or it carries a **published
refusal reason**: a parameter step is the owner's own text with the declared symbol replaced by the
stepped value as an exact literal the grammar accepts (T7 makes the literal adopt the position's
unit, so the evaluated program is the owner's program at that value), and a step that cannot be
written that way — a value with no exact literal, or a substitution the grammar refuses — is
recorded with its own code rather than dropped or approximated.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Any, Final

from aiquant.search.dsl import (
    CompiledProgram,
    DslError,
    DslLimits,
    DslRefusalError,
    Expr,
    ExprKind,
    ParsedUnit,
    canonical_text,
    field_spec,
    parse_unit,
)
from aiquant.search.dsl.grammar import DECLARATION_KEYWORDS, literal_text
from aiquant.search.eval import FrozenPortfolioSpec, Legs, SummaryMoments
from aiquant.search.eval.world import WorldTables

__all__ = [
    "FEASIBILITY_REJECTIONS",
    "PARAMETER_STEP",
    "PARAMETER_VALUE_NOT_EXACT",
    "PARAMETER_VALUE_STEP",
    "UNIVERSE_VARIANT",
    "WINDOW_STEP",
    "CostOutcome",
    "DeclaredSlot",
    "FeasibilityOutcome",
    "NeighborhoodOutcome",
    "NeighborhoodSlot",
    "cost_decision",
    "cost_screen",
    "dsl_refusal_code",
    "dsl_refusal_detail",
    "feasibility_screen",
    "neighborhood_screen",
    "neighborhood_slots",
    "refused_neighborhood",
    "universe_variant_source",
]

#: The three PD52 slot kinds, in the declared order (``NeighborhoodSlot.slot_kind``).
WINDOW_STEP: Final = "window_step"
PARAMETER_STEP: Final = "parameter_step"
UNIVERSE_VARIANT: Final = "universe_variant"

#: PD52's ``±1 step`` on a declared parameter: one unit of the declared value. The window group's
#: step is the PD43 grid's own neighbour rule (``DslLimits.nearest_grid_members``).
PARAMETER_VALUE_STEP: Final = Fraction(1)

#: The refusal code of a parameter step whose declared value has **no exact literal** (a value that
#: is not an exact rational): the value is never approximated, so the step is refused instead.
PARAMETER_VALUE_NOT_EXACT: Final = "parameter_value_not_exact"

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
class DeclaredSlot:
    """One declared PD52 slot: the source it perturbs, or the published reason it has none.

    ``source`` is the executable text the pipeline compiles and walks. It is ``None`` exactly when
    the step could not be built at all, and then ``refused_code`` names why — a declared slot is
    never silently dropped and a value is never approximated. The pipeline completes the record:
    a step that was built but that the grammar refuses gets the DSL's own refusal code and detail
    (:func:`dsl_refusal_code`, :func:`dsl_refusal_detail`) written onto the same slot, so every
    declared slot carries either its walk or its reason (§16.7).

    A slot whose text is the owner's own — a declared parameter the unit never reads is inert
    (R20) — is not a refusal: the walk it would run is the owner's, and the study records it as the
    duplicate it is.
    """

    slot_kind: str
    source: str | None
    refused_code: str | None = None
    refused_detail: str | None = None


@dataclass(frozen=True, slots=True)
class NeighborhoodSlot:
    """One declared slot: what it perturbs, its hash and its duplicate or refusal link.

    ``canonical_hash`` is ``""`` exactly when the slot has no program to walk, and then
    ``refused_code`` (with ``refused_detail``) is its published reason; otherwise ``duplicate_of``
    links it to the already-walked digest whose mean serves it (``None`` when its own walk was its
    own). One of the three is always present: a declared slot is never without a walk *and* without
    a reason.
    """

    slot_kind: str
    source: str
    canonical_hash: str
    duplicate_of: str | None
    refused_code: str | None = None
    refused_detail: str | None = None


@dataclass(frozen=True, slots=True)
class NeighborhoodOutcome:
    """One candidate's neighborhood: its declared slots, its distinct evaluations and the screen.

    ``median_net_mean`` is ``None`` exactly when the study was **refused before it ran** (§16.2: a
    slot colliding with a differently-declared walk refuses the candidate's study with
    ``declared_parameters_conflict``): a refused study has no median, and missing is never zero. A
    study that ran always reports its median, passing or failing.

    A study that ran reconciles over its declared slots (§16.7):
    ``variant_slots == evaluations_run + deduplicated_slots + refused_slots`` — every slot is its
    own distinct hash of the study, the repeat of one (C6-R4's dedup), or a refusal with a reason
    code.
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

    @property
    def deduplicated_slots(self) -> int:
        """The declared slots whose hash repeats an **earlier slot of the same study** (C6-R4).

        One evaluation serves both: the repeat carries no walk of its own and its mean is the
        first occurrence's (the pipeline walks it once). A slot whose hash was walked by **another
        candidate** reuses that walk too (§16.2), but its hash is the first of its own study — it
        is counted in ``evaluations_run`` and has no trial of its own (``neighborhood_trials``).
        """
        return sum(
            1 for slot in self.slots if slot.canonical_hash != "" and slot.duplicate_of is not None
        )

    @property
    def refused_slots(self) -> int:
        """The declared slots that carry a published refusal reason instead of a program."""
        return sum(1 for slot in self.slots if slot.canonical_hash == "")

    @property
    def reconciles(self) -> bool:
        """Whether every declared slot is a distinct hash, a repeat of one, or a refusal.

        The reconciliation of §16.7: ``neighborhood_variant_slots > neighborhood_evaluations`` is
        exactly the deduplicated plus refused slots, and both are readable from the slots
        themselves.
        """
        return (
            self.variant_slots
            == self.evaluations_run + self.deduplicated_slots + self.refused_slots
        )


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
            (instrument, record.day_iso)
            for record in day_records
            for instrument in record.held_before
            # a position the walk RESOLVED this day is inert, never "unresolved" (D130): the
            # class-10 termination closed it at its last observed close, so the day record names it
            if instrument not in {exit_.instrument_id for exit_ in record.terminations}
            and world.daily_bar(instrument, _day_index(world, record.day_iso)) is None
        }
    )
    if terminal:
        held = sorted({instrument for instrument, _day in terminal})
        return FeasibilityOutcome(
            candidate=candidate,
            passed=False,
            code="unresolved_terminal_positions",
            detail=(
                f"{held} are held on a day the world does not price "
                f"({', '.join(f'{instrument} {day_iso}' for instrument, day_iso in terminal)})"
            ),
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
) -> tuple[DeclaredSlot, ...]:
    """PD52's declared slots in the declared order, each with its source or its refusal reason.

    ``±1 window-grid step`` on each declared window uses the PD43 grid's own neighbours
    (:meth:`aiquant.search.dsl.DslLimits.nearest_grid_members`), ``±1 step`` on each declared
    parameter (:data:`PARAMETER_VALUE_STEP`) is the exact-literal perturbation
    :func:`_parameter_step` builds, and one universe variant is appended. The cap is ``<= 8`` slots;
    a grid that would exceed it refuses rather than silently dropping slots.

    A slot is **built** (``source`` set) or, when its step has none, refused with a recorded code —
    never dropped, never approximated (§16.7). A step whose text does not compile is refused by the
    pipeline, which writes the DSL's own refusal code onto the same slot before the study runs.
    """
    slots: list[DeclaredSlot] = []
    for window in declared_windows_days:
        below, above = limits.nearest_grid_members(window)
        if below != window:
            slots.append(
                DeclaredSlot(slot_kind=WINDOW_STEP, source=_with_window(source, window, below))
            )
        if above != window:
            slots.append(
                DeclaredSlot(slot_kind=WINDOW_STEP, source=_with_window(source, window, above))
            )
    for name, value in declared_parameters:
        step = PARAMETER_VALUE_STEP
        slots.append(_parameter_step(source, symbol=name, value=value - step))
        slots.append(_parameter_step(source, symbol=name, value=value + step))
    slots.append(DeclaredSlot(slot_kind=UNIVERSE_VARIANT, source=universe_variant_source(source)))
    return tuple(slots)


def _with_window(source: str, window: int, replacement: int) -> str:
    """The source with one declared window replaced by another grid member."""
    return source.replace(f"days={window}d", f"days={replacement}d")


def dsl_refusal_code(error: DslError) -> str:
    """The published code of a DSL refusal: its closed-list code, or the exception's own name.

    A :class:`~aiquant.search.dsl.DslRefusalError` carries exactly one code from the frozen
    ``RefusalCode`` list (fixture SCHEMA section 5), which is what a reader needs (the code the
    grammar refused with); anything else names its own class, the C6 path's own mapping for a
    compile refusal.
    """
    if isinstance(error, DslRefusalError):
        return str(error.refusal.code)
    return type(error).__name__


def dsl_refusal_detail(error: DslError) -> str:
    """The published detail of a DSL refusal: the refusal's own message, never the whole node."""
    if isinstance(error, DslRefusalError):
        return error.refusal.detail
    return str(error)


def _parameter_step(source: str, *, symbol: str, value: Fraction) -> DeclaredSlot:
    """PD52's ``±1 step`` slot on one declared parameter, as an **exact-literal** perturbation.

    The step's source is the owner's own text with every reference the program reads as the declared
    symbol replaced by ``value`` rendered as a literal the grammar accepts
    (:func:`~aiquant.search.dsl.grammar.literal_text`, the compiler's own renderer, so the literal
    is written exactly as the compiler would have written it). T7's unit-polymorphic rule makes the
    literal adopt the position's own unit — the value "sits in the expression exactly where a
    numeric literal would" (``dsl.library.evaluate``) — and the reference engine resolves the symbol
    to the same exact rational, so the evaluated program is the owner's program **at that value**
    (``tests/unit/search/test_c3_declared_parameters.py`` pins the symbol/literal pair's equality).

    Two shapes are refusals, each with a recorded code and detail, never a guess:

    * the value has no exact literal (:data:`PARAMETER_VALUE_NOT_EXACT`) — a declared value that is
      not an exact rational is never rendered by approximation;
    * the owner's text does not parse (:func:`dsl_refusal_code` of the grammar's own refusal) — a
      substitution that cannot be published at all.

    A symbol the program does not read is **not** a refusal: a name the declared field table carries
    (R20: a field is never shadowed by a declared symbol) or a name no expression references leaves
    the text unchanged, so the slot's program is the owner's own — the study records that duplicate
    (C6-R4's counting) instead of inventing a perturbation that does not exist.
    """
    literal = _exact_literal(value)
    if literal is None:
        return DeclaredSlot(
            slot_kind=PARAMETER_STEP,
            source=None,
            refused_code=PARAMETER_VALUE_NOT_EXACT,
            refused_detail=(
                f"the declared value {value!r} is not an exact rational, so no literal renders it "
                "exactly; a declared value is never approximated (R20, [G p.27])"
            ),
        )
    try:
        unit = parse_unit(source)
    except DslError as error:
        return DeclaredSlot(
            slot_kind=PARAMETER_STEP,
            source=None,
            refused_code=dsl_refusal_code(error),
            refused_detail=dsl_refusal_detail(error),
        )
    stepped = tuple(
        (key, _bind_literal(expression, symbol, value, literal=literal))
        for key, expression in unit.expressions
    )
    if stepped == unit.expressions:
        # the declared symbol is inert here (R20): the stepped program **is** the owner's program
        return DeclaredSlot(slot_kind=PARAMETER_STEP, source=source)
    return DeclaredSlot(slot_kind=PARAMETER_STEP, source=_stepped_text(unit, stepped))


def _exact_literal(value: object) -> str | None:
    """The exact literal text of a declared value, or ``None`` when it has none.

    An exact rational renders exactly under the compiler's own rule (an integer, or
    ``numerator/denominator``, the fixed-point textual form of a folded division); anything else — a
    float, a string, a structure — has no exact rendering and is refused rather than approximated
    (``eval.evaluate._declared_parameters_of`` refuses such a declaration at the walk for the same
    reason). The parameter is deliberately typed ``object``: this is the runtime check of the
    declared type (``Variant.declared_parameters`` is annotated ``Fraction``, and a caller that
    violates it must be refused here, never approximated).
    """
    if isinstance(value, bool) or not isinstance(value, (int, Fraction)):
        return None
    if isinstance(value, Fraction):
        return literal_text(value)
    return literal_text(Fraction(value))


def _bind_literal(expression: Expr, symbol: str, value: Fraction, *, literal: str) -> Expr:
    """The expression with every read of the declared ``symbol`` replaced by ``value``'s literal.

    The walk is leaf-for-leaf over the operand positions: a reference the declared field table
    carries is a **field read**, not a tunable (R20: a declared symbol never shadows a field), so it
    is left alone; a keyword that is a declaration (``days``, ``n``, ``universe``, ...) is left
    alone, because a window argument and a universe name are declarations, never operands (CR7).
    """
    if expression.kind is ExprKind.LITERAL:
        return expression
    if expression.kind is ExprKind.REFERENCE:
        if expression.name != symbol or field_spec(expression.name) is not None:
            return expression
        return Expr(kind=ExprKind.LITERAL, text=literal, literal=value)
    operands = tuple(_bind_literal(arg, symbol, value, literal=literal) for arg in expression.args)
    keywords = tuple(
        (key, node)
        if key in DECLARATION_KEYWORDS
        else (key, _bind_literal(node, symbol, value, literal=literal))
        for key, node in expression.kwargs
    )
    if operands == expression.args and keywords == expression.kwargs:
        return expression
    return replace(expression, args=operands, kwargs=keywords)


def _stepped_text(unit: ParsedUnit, stepped: tuple[tuple[str, Expr], ...]) -> str:
    """The canonical text of a unit whose expressions have been rewritten (CR9's own renderer).

    The declaration lines are the unit's own, byte for byte: a step changes the program's
    **values**, never its declarations (the strategy block is the same frozen block), and the
    rendering is :func:`~aiquant.search.dsl.canonical.canonical_text`, so the text is the canonical
    text the compiler itself would produce for the rewritten trees.
    """
    return canonical_text(
        ParsedUnit(
            text=unit.text, is_block=unit.is_block, declared=unit.declared, expressions=stepped
        )
    )


def neighborhood_screen(
    *,
    candidate: str,
    slots: Sequence[DeclaredSlot],
    canonical_hashes: Sequence[str | None],
    selected_net_mean: Fraction,
    slot_net_means: Mapping[str, Fraction],
    max_slots: int,
) -> NeighborhoodOutcome:
    """The [G p.29] neighborhood screen over a candidate's declared slots.

    Args:
        candidate: the selected variant's canonical hash.
        slots: the declared slots, in the declared order (each with its kind and, when it has no
            program, the refusal reason the campaign recorded for it).
        canonical_hashes: the compiled hash of each slot (``None`` exactly when the slot has no
            program, and then the slot itself carries the refusal's code and detail).
        selected_net_mean: the selected variant's mean daily net return (must be positive).
        slot_net_means: canonical hash -> the slot's mean daily net return under the SAME risk
            normalization (the frozen portfolio specification is not varied).
        max_slots: PD52's ``<= 8`` cap.

    Raises:
        ValueError: a slot has no compiled hash and no refusal reason (a caller that would drop a
            declared slot silently — the study records a reason instead, never a gap).
    """
    if len(slots) > max_slots:
        raise ValueError(f"a neighborhood declares at most {max_slots} variants, got {len(slots)}")
    outcomes: list[NeighborhoodSlot] = []
    seen: dict[str, str] = {}
    distinct: list[str] = []
    for slot, hashed in zip(slots, canonical_hashes, strict=True):
        if hashed is None:
            if slot.refused_code is None:
                raise ValueError(
                    f"declared slot {slot.slot_kind!r} has no compiled hash and no refusal reason; "
                    "a declared slot is either walked or refused with a recorded code "
                    "(specs/p2_design.md section 16.7)"
                )
            outcomes.append(
                NeighborhoodSlot(
                    slot_kind=slot.slot_kind,
                    source=slot.source or "",
                    canonical_hash="",
                    duplicate_of=None,
                    refused_code=slot.refused_code,
                    refused_detail=slot.refused_detail,
                )
            )
            continue
        duplicate_of = seen.get(hashed)
        if duplicate_of is None:
            seen[hashed] = hashed
            distinct.append(hashed)
        outcomes.append(
            NeighborhoodSlot(
                slot_kind=slot.slot_kind,
                source=slot.source or "",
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
    slots: Sequence[DeclaredSlot],
    canonical_hashes: Sequence[str | None],
    selected_net_mean: Fraction,
    code: str,
) -> NeighborhoodOutcome:
    """A neighborhood study the pipeline refused **before it ran** (§16.2).

    The refusal the declaration gate produces: a slot's canonical text collides with a walk made
    under another declared table, and the study cannot be completed at the candidate's own
    declaration (serving the other walk's mean is forbidden; silently dropping the slot would
    weaken the study; re-walking the text under a second declaration is the escalated C6-R17
    identity question). The outcome therefore reports the **declared** slots (their own hashes and
    their own refusal reasons — a slot with no program still carries one), ``evaluations_run = 0`` —
    nothing ran — no median (``None``, never a zero) and the refusal's own code, with
    ``passed = False``.

    ``threshold`` stays the candidate's own derived value (the selected mean's half): it depends on
    nothing the refusal touched, and the frozen rule's own threshold is published whether a study
    ran or not.
    """
    outcomes = tuple(
        NeighborhoodSlot(
            slot_kind=slot.slot_kind,
            source=slot.source or "",
            canonical_hash="" if hashed is None else hashed,
            duplicate_of=None,
            refused_code=slot.refused_code if hashed is None else None,
            refused_detail=slot.refused_detail if hashed is None else None,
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
