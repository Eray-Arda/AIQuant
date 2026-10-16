"""The typed layer: the six-type set, units, the field table and the typing rules T1-T8.

[G p.27]: "Assign every node a type (price, return, volume, rate, Boolean mask or dimensionless
score), a required history window and an availability rule." The six-type set and the refusal
obligation are the guide's; rules T2-T8 are the fixture author's reading
(``tests/fixtures/hand/c2/05_typing.yaml`` rules, ``needs ratification``) and are reproduced exactly
because fixture 05's 21 ordered pairs pin them one row at a time.

The field table below carries every field id the fixtures use, its type, its unit, its source table,
its availability rule and its required history window (fixture ``06_availability.yaml`` pins each
field row). Availability is a *strict* rule: a bar or a settlement is an input only when its instant
is strictly before the decision instant (0B PD6/D86, PD19); the membership ledger row (``eligible``)
is the one field observable **at** the decision instant (PB2), and the table validation refuses any
other field whose observation instant is not strictly before the decision.

The specification-level unit rule of [G p.27] ("Reject invalid arithmetic such as adding dollar
volume to a return unless a valid normalization produces compatible units") is applied at the
``+``/``-`` nodes of a declared strategy-block line, where it takes precedence over the typed code;
see ``specs/c2_design.md`` section 10 ES-1 for why that is the only reading that reproduces every
fixture row.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from aiquant.search.dsl.errors import (
    DslRefusalError,
    Refusal,
    RefusalCode,
    RefusalStage,
)
from aiquant.search.dsl.grammar import (
    COMPARISON_OPERATORS,
    OPERATOR_ALIASES,
    REJECT_SURFACES,
    WINDOWED_FIELDS,
    Expr,
    ExprKind,
    parse_unit,
)

__all__ = [
    "ARITHMETIC_SERIES_OPERATORS",
    "BAR_CLOSE_TIME_OF_DAY",
    "FIELDS",
    "NODE_TYPES",
    "Availability",
    "AvailabilityKind",
    "FieldSpec",
    "NodeType",
    "TypeCode",
    "TypeContext",
    "TypeState",
    "UnitDimension",
    "UnitInputs",
    "binary_result",
    "check_node",
    "classify_availability",
    "declared_parameters",
    "field_spec",
    "last_settlement_before",
    "newest_input_instant",
    "parameter_symbols",
    "refuse_non_strict",
    "resolve_alias",
    "specification_unit_code",
    "unit_dimension_of",
    "unit_inputs",
    "validate_field_table",
]


class NodeType(StrEnum):
    """The six-type closed set, verbatim from [G p.27]."""

    PRICE = "price"
    RETURN = "return"
    VOLUME = "volume"
    RATE = "rate"
    BOOLEAN_MASK = "boolean_mask"
    DIMENSIONLESS_SCORE = "dimensionless_score"


#: The six node types, in the fixture's order.
NODE_TYPES: Final[tuple[NodeType, ...]] = (
    NodeType.PRICE,
    NodeType.RETURN,
    NodeType.VOLUME,
    NodeType.RATE,
    NodeType.BOOLEAN_MASK,
    NodeType.DIMENSIONLESS_SCORE,
)


class UnitDimension(StrEnum):
    """The unit dimension of a node, used by the specification-level unit rule of [G p.27]."""

    USD = "USD"
    DIMENSIONLESS = "dimensionless ratio"
    RATE_PER_SETTLEMENT = "decimal per settlement"
    NONE = "none"


class _PseudoType(StrEnum):
    """Not node types: the unit-polymorphic literal (T7) and an unanchored parameter symbol."""

    LITERAL = "LITERAL"
    UNBOUND = "UNBOUND"


#: Every code the type machinery can produce for an operand position.
TypeCode = NodeType | _PseudoType
_LITERAL = _PseudoType.LITERAL
_UNBOUND = _PseudoType.UNBOUND

#: T6 operators whose value is an arithmetic transform of the operand series (delta is a
#: subtraction, R5; trailing_mean an arithmetic mean, R6; trailing_sd a standard deviation, R7).
#: Reading FR-1 (design doc section 3.2): T8's "a Boolean mask never participates in arithmetic"
#: covers the binary arithmetic operators and these three, so a mask operand refuses; ``lag`` (a
#: shift, R4) and ``clip`` (a clamp, no arithmetic) preserve the mask type of T6.
ARITHMETIC_SERIES_OPERATORS: Final[tuple[str, ...]] = ("delta", "trailing_mean", "trailing_sd")


def unit_dimension_of(code: TypeCode) -> UnitDimension | None:
    """The unit dimension of a node type (``None`` for a literal or an unanchored parameter)."""
    if code is NodeType.PRICE or code is NodeType.VOLUME:
        return UnitDimension.USD
    if code is NodeType.RETURN or code is NodeType.DIMENSIONLESS_SCORE:
        return UnitDimension.DIMENSIONLESS
    if code is NodeType.RATE:
        return UnitDimension.RATE_PER_SETTLEMENT
    if code is NodeType.BOOLEAN_MASK:
        return UnitDimension.NONE
    return None


class AvailabilityKind(StrEnum):
    """How a field becomes available relative to the decision instant."""

    #: A derived UTC daily bar of day ``d`` is usable iff its ``close_time`` is < t (D86).
    BAR_CLOSE_STRICTLY_BEFORE = "bar_close_time_strictly_before_the_decision"
    #: Only settlements with ``calc_time`` strictly before t count (PD19).
    SETTLEMENT_STRICTLY_BEFORE = "settlement_calc_time_strictly_before_the_decision"
    #: The ``universe_member`` row keyed by (universe_id, decision_time, instrument_id) is available
    #: at the decision instant itself (PB2).
    MEMBERSHIP_AT_DECISION = "membership_row_at_the_decision_instant"


class Availability(StrEnum):
    """The classification of one observation instant against one decision instant."""

    STRICTLY_BEFORE = "strictly_before"
    AT_INSTANT = "at_instant"
    AFTER = "after"


#: The close_time of a Binance UTC daily bar (last millisecond of the day; D86).
BAR_CLOSE_TIME_OF_DAY: Final[dt.time] = dt.time(23, 59, 59, 999000)


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """One declared field: type, unit, source table, availability rule and history window."""

    field_id: str
    guide_name: str
    role: str
    node_type: NodeType
    unit: UnitDimension
    source_table: str
    definition: str
    availability_kind: AvailabilityKind
    available_at: str
    exact_time_window: str
    #: Required history in completed days (0 for the membership row); ``None`` for a windowed field.
    required_history_window_days: int | None
    #: ``True`` for a field that carries a trailing window argument (R13; fixture 06).
    windowed: bool = False

    def required_history_days(self, window_days: int | None = None) -> int:
        """Completed days of history the field needs for ``window_days`` (windowed fields)."""
        if self.windowed:
            if window_days is None:
                raise ValueError(f"{self.field_id} requires a window argument")
            return window_days
        if self.required_history_window_days is None:
            raise ValueError(f"{self.field_id} has no history window")
        return self.required_history_window_days

    def exact_time_window_for(self, window_days: int | None = None) -> str:
        """The exact time window text for the validation report."""
        if self.windowed:
            if window_days is None:
                raise ValueError(f"{self.field_id} requires a window argument")
            return self.exact_time_window.format(window_days=window_days)
        return self.exact_time_window


_D86: Final = "close_time < the decision instant (D86)"
_PD19: Final = "settlements with calc_time strictly before the decision instant (PD19)"
_PB2: Final = "the decision instant itself"


FIELDS: Final[tuple[FieldSpec, ...]] = (
    FieldSpec(
        field_id="close",
        guide_name="price",
        role="a price field used as a signal (0B PD23 usable-daily-bar rule applies)",
        node_type=NodeType.PRICE,
        unit=UnitDimension.USD,
        source_table="crypto_bar.close (derived UTC daily bar, PD23)",
        definition="the close of the derived UTC daily bar",
        availability_kind=AvailabilityKind.BAR_CLOSE_STRICTLY_BEFORE,
        available_at=_D86,
        exact_time_window="the derived UTC daily bar of the day before the decision",
        required_history_window_days=1,
    ),
    FieldSpec(
        field_id="ret_1d",
        guide_name="lagged returns",
        role="the lagged-return field [G p.27]",
        node_type=NodeType.RETURN,
        unit=UnitDimension.DIMENSIONLESS,
        source_table="crypto_bar.close (derived UTC daily bar, PD2/PD23)",
        definition="close(d)/close(d-1) - 1, both bars strictly before the decision instant",
        availability_kind=AvailabilityKind.BAR_CLOSE_STRICTLY_BEFORE,
        available_at="the close_time of the newest bar in the window",
        exact_time_window="the two derived UTC daily bars ending the day before the decision",
        required_history_window_days=2,
    ),
    FieldSpec(
        field_id="volatility",
        guide_name="volatility",
        role="the volatility field [G p.27], a scale of returns",
        node_type=NodeType.RETURN,
        unit=UnitDimension.DIMENSIONLESS,
        source_table="trailing_sd of crypto_bar.close derived returns",
        definition="trailing_sd(ret_1d, days=w), sample divisor (w-1)",
        availability_kind=AvailabilityKind.BAR_CLOSE_STRICTLY_BEFORE,
        available_at="the close_time of the newest bar in the window",
        exact_time_window="the {window_days} completed daily bars strictly before the decision",
        required_history_window_days=None,
        windowed=True,
    ),
    FieldSpec(
        field_id="quote_volume",
        guide_name="volume",
        role="the volume field [G p.27]",
        node_type=NodeType.VOLUME,
        unit=UnitDimension.USD,
        source_table="crypto_bar.quote_volume",
        definition="the quote-currency turnover of the derived UTC daily bar",
        availability_kind=AvailabilityKind.BAR_CLOSE_STRICTLY_BEFORE,
        available_at="the bar's close_time",
        exact_time_window="the derived UTC daily bar of the day before the decision",
        required_history_window_days=1,
    ),
    FieldSpec(
        field_id="dollar_volume",
        guide_name="volume (the guide's 'dollar volume')",
        role="the volume field under the [G p.27] phrase 'dollar volume' (design doc ES-2)",
        node_type=NodeType.VOLUME,
        unit=UnitDimension.USD,
        source_table="crypto_bar.quote_volume",
        definition="the quote-currency turnover of the derived UTC daily bar",
        availability_kind=AvailabilityKind.BAR_CLOSE_STRICTLY_BEFORE,
        available_at="the bar's close_time",
        exact_time_window="the derived UTC daily bar of the day before the decision",
        required_history_window_days=1,
    ),
    FieldSpec(
        field_id="funding_rate",
        guide_name="past realized funding (one settlement)",
        role="one realized funding settlement (0B PD19 window)",
        node_type=NodeType.RATE,
        unit=UnitDimension.RATE_PER_SETTLEMENT,
        source_table="funding_event.realized_rate",
        definition="the realized funding rate of one settlement",
        availability_kind=AvailabilityKind.SETTLEMENT_STRICTLY_BEFORE,
        available_at=_PD19,
        exact_time_window="the newest settlement strictly before the decision instant",
        required_history_window_days=1,
    ),
    FieldSpec(
        field_id="past_funding_sum",
        guide_name="past realized funding",
        role="[G p.27] field 'past realized funding' with a trailing-sum window",
        node_type=NodeType.RATE,
        unit=UnitDimension.RATE_PER_SETTLEMENT,
        source_table="funding_event.realized_rate",
        definition="the sum of realized funding settlement rates over the declared window",
        availability_kind=AvailabilityKind.SETTLEMENT_STRICTLY_BEFORE,
        available_at="the instant of the last counted settlement",
        exact_time_window="the {window_days} completed days strictly before the decision instant",
        required_history_window_days=None,
        windowed=True,
    ),
    FieldSpec(
        field_id="eligible",
        guide_name="eligibility",
        role="[G p.27] field 'eligibility'",
        node_type=NodeType.BOOLEAN_MASK,
        unit=UnitDimension.NONE,
        source_table="universe_member (the PB2 membership ledger)",
        definition=(
            "the time-specific eligible universe: the universe_member row keyed by "
            "(universe_id, decision_time, instrument_id)"
        ),
        availability_kind=AvailabilityKind.MEMBERSHIP_AT_DECISION,
        available_at=_PB2,
        exact_time_window="the decision instant itself (the membership row for decision_time = t)",
        required_history_window_days=0,
    ),
)

_FIELD_BY_ID: Final[dict[str, FieldSpec]] = {spec.field_id: spec for spec in FIELDS}


def field_spec(field_id: str) -> FieldSpec | None:
    """The declared field spec for ``field_id``, or ``None``."""
    return _FIELD_BY_ID.get(field_id)


def resolve_alias(name: str) -> str:
    """Resolve a declared operator alias (CR1/R12); the table is complete."""
    return OPERATOR_ALIASES.get(name, name)


def classify_availability(observed_at_utc: dt.datetime, decision_utc: dt.datetime) -> Availability:
    """Classify an observation instant against the decision instant (before / at / after)."""
    if observed_at_utc < decision_utc:
        return Availability.STRICTLY_BEFORE
    if observed_at_utc == decision_utc:
        return Availability.AT_INSTANT
    return Availability.AFTER


def refuse_non_strict(
    observed_at_utc: dt.datetime, decision_utc: dt.datetime, *, node: str
) -> Refusal | None:
    """The availability refusal for an observation instant, or ``None`` when strictly before.

    ``AVAILABILITY_AFTER_DECISION`` for an instant after the decision and
    ``AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION`` for one exactly at it (fixture 06 FA01/FA02).
    """
    availability = classify_availability(observed_at_utc, decision_utc)
    if availability is Availability.STRICTLY_BEFORE:
        return None
    if availability is Availability.AT_INSTANT:
        return Refusal(
            code=RefusalCode.AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION,
            detail=(
                f"observable at {observed_at_utc.isoformat()} which equals the decision instant "
                f"{decision_utc.isoformat()}; only a strictly earlier instant is an input"
            ),
            node=node,
            refused_at=RefusalStage.TYPE_CHECK,
        )
    return Refusal(
        code=RefusalCode.AVAILABILITY_AFTER_DECISION,
        detail=(
            f"observable at {observed_at_utc.isoformat()}, after the decision instant "
            f"{decision_utc.isoformat()}"
        ),
        node=node,
        refused_at=RefusalStage.TYPE_CHECK,
    )


def last_settlement_before(
    decision_utc: dt.datetime, settlement_times_utc: Sequence[dt.datetime]
) -> dt.datetime | None:
    """The newest settlement instant strictly before ``decision_utc`` (PD19)."""
    earlier = [instant for instant in settlement_times_utc if instant < decision_utc]
    return max(earlier) if earlier else None


def newest_input_instant(
    spec: FieldSpec,
    decision_utc: dt.datetime,
    *,
    settlement_times_utc: Sequence[dt.datetime] | None = None,
) -> dt.datetime:
    """The newest input instant of ``spec`` for a decision at ``decision_utc``.

    A bar-close field's newest input is the close_time of the derived UTC daily bar of the day
    before the decision (D86; the decision instant must be 00:00:00.000Z, the daily convention);
    a settlement field's is the newest settlement strictly before the decision (PD19); the
    membership row's is the decision instant itself.

    Raises:
        ValueError: a settlement field without ``settlement_times_utc``, or a bar-close field whose
            decision instant is not 00:00:00.000Z UTC.
    """
    if spec.availability_kind is AvailabilityKind.MEMBERSHIP_AT_DECISION:
        return decision_utc
    if spec.availability_kind is AvailabilityKind.SETTLEMENT_STRICTLY_BEFORE:
        if not settlement_times_utc:
            raise ValueError(f"{spec.field_id} needs the settlement schedule")
        newest = last_settlement_before(decision_utc, settlement_times_utc)
        if newest is None:
            raise ValueError(f"{spec.field_id}: no settlement strictly before {decision_utc}")
        return newest
    if decision_utc.time() != dt.time(0, 0, 0, 0):
        raise ValueError("the derived-daily-bar rule needs a 00:00 UTC decision instant")
    return dt.datetime.combine(
        decision_utc.date() - dt.timedelta(days=1), BAR_CLOSE_TIME_OF_DAY, tzinfo=dt.UTC
    )


def validate_field_table(fields: Sequence[FieldSpec] = FIELDS) -> None:
    """Validate the declared field table against the availability rules of [G p.27].

    Exactly one field is observable **at** the decision instant (``eligible``, PB2); every other
    field is observable strictly before it. A table where a second field is at the instant, or where
    a field's rule is missing, is a defect of the table itself.

    Raises:
        DslRefusalError: the table violates the rule (availability refusal codes).
    """
    at_instant = [
        spec for spec in fields if spec.availability_kind is AvailabilityKind.MEMBERSHIP_AT_DECISION
    ]
    if len(at_instant) != 1:
        raise DslRefusalError(
            Refusal(
                code=RefusalCode.AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION,
                detail=(
                    f"{len(at_instant)} fields are observable exactly at the decision instant; "
                    "exactly one (the membership ledger) may be"
                ),
                node=",".join(spec.field_id for spec in at_instant),
                refused_at=RefusalStage.TYPE_CHECK,
            )
        )
    for spec in fields:
        if (
            spec.availability_kind is AvailabilityKind.MEMBERSHIP_AT_DECISION
            and spec.field_id != "eligible"
        ):
            raise DslRefusalError(
                Refusal(
                    code=RefusalCode.AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION,
                    detail=f"{spec.field_id} is not the membership ledger",
                    node=spec.field_id,
                    refused_at=RefusalStage.TYPE_CHECK,
                )
            )
        if not spec.available_at:
            raise DslRefusalError(
                Refusal(
                    code=RefusalCode.AVAILABILITY_AFTER_DECISION,
                    detail=f"{spec.field_id} carries no availability rule",
                    node=spec.field_id,
                    refused_at=RefusalStage.TYPE_CHECK,
                )
            )


@dataclass(slots=True)
class TypeState:
    """Mutable typing state: the anchored parameter types and every symbol seen (R20)."""

    bindings: dict[str, NodeType] = field(default_factory=dict)
    seen: set[str] = field(default_factory=set)

    def note(self, name: str) -> None:
        """Record a parameter symbol encountered in the walk."""
        self.seen.add(name)

    def bind(self, name: str, node_type: NodeType) -> None:
        """Anchor a symbol: the first anchoring use wins, deterministically."""
        self.seen.add(name)
        self.bindings.setdefault(name, node_type)

    def declared(self) -> tuple[tuple[str, NodeType], ...]:
        """The declared parameter table, sorted by name (R20; [G p.26] trial identity)."""
        return tuple(sorted(self.bindings.items()))


@dataclass(frozen=True, slots=True)
class TypeContext:
    """Whether the compilation unit is a declared strategy block (R11; design doc ES-1)."""

    is_strategy_block: bool


def _refusal_for(code: RefusalCode, detail: str, node: str) -> DslRefusalError:
    return DslRefusalError(
        Refusal(code=code, detail=detail, node=node, refused_at=RefusalStage.TYPE_CHECK)
    )


def binary_result(op: str, left: TypeCode, right: TypeCode, *, node: str) -> TypeCode:
    """The result type of a binary operator, applying T2/T3/T4/T5/T8 (fixture 05).

    Raises:
        DslRefusalError: the operator is refused; the code is the one fixture 05 pins for the pair.
    """
    if op in ("+", "-"):
        if left is NodeType.BOOLEAN_MASK or right is NodeType.BOOLEAN_MASK:
            raise _refusal_for(
                RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE,
                "a Boolean mask never participates in arithmetic (T8)",
                node,
            )
        merged = _merge(left, right)
        if merged is None:
            raise _refusal_for(
                RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE,
                f"{op} requires identical operand types (T2): {left} vs {right}",
                node,
            )
        if merged is _LITERAL:
            return NodeType.DIMENSIONLESS_SCORE
        return merged
    if op == "*":
        if left is NodeType.BOOLEAN_MASK or right is NodeType.BOOLEAN_MASK:
            raise _refusal_for(
                RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE,
                "a Boolean mask never participates in arithmetic (T8)",
                node,
            )
        if left is NodeType.DIMENSIONLESS_SCORE or right is NodeType.DIMENSIONLESS_SCORE:
            other = right if left is NodeType.DIMENSIONLESS_SCORE else left
            if other is NodeType.DIMENSIONLESS_SCORE:
                raise _refusal_for(
                    RefusalCode.TYPE_SQUARED_UNIT_NOT_IN_SET,
                    "dimensionless*dimensionless has no defined unit in the closed set (T3)",
                    node,
                )
            return _LITERAL if other is _LITERAL else other
        if left is _LITERAL:
            return right
        if right is _LITERAL:
            return left
        raise _refusal_for(
            RefusalCode.TYPE_SQUARED_UNIT_NOT_IN_SET,
            f"{op} of two {left} operands would leave the closed type set (T3)",
            node,
        )
    if op == "/":
        if left is NodeType.BOOLEAN_MASK or right is NodeType.BOOLEAN_MASK:
            raise _refusal_for(
                RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE,
                "a Boolean mask never participates in arithmetic (T8)",
                node,
            )
        if left is NodeType.DIMENSIONLESS_SCORE or right is NodeType.DIMENSIONLESS_SCORE:
            other = right if left is NodeType.DIMENSIONLESS_SCORE else left
            if other is NodeType.PRICE or other is NodeType.RETURN:
                return other
            if other is NodeType.VOLUME or other is NodeType.RATE:
                return other
            return NodeType.DIMENSIONLESS_SCORE
        merged = _merge(left, right)
        if merged is None:
            raise _refusal_for(
                RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE,
                f"/ requires identical operand types (T3): {left} vs {right}",
                node,
            )
        return NodeType.DIMENSIONLESS_SCORE
    if op in COMPARISON_OPERATORS:
        merged = _merge(left, right)
        if merged is None:
            raise _refusal_for(
                RefusalCode.TYPE_INCOMPATIBLE_COMPARISON,
                f"comparisons require identical operand types (T4): {left} vs {right}",
                node,
            )
        return NodeType.BOOLEAN_MASK
    raise _refusal_for(RefusalCode.UNRESTRICTED_CODE_EXECUTION, f"unknown operator {op!r}", node)


def _merge(left: TypeCode, right: TypeCode) -> TypeCode | None:
    """Resolve a literal or an unanchored parameter symbol against a typed operand (T7)."""
    if left is _LITERAL:
        return right
    if right is _LITERAL:
        return left
    if left is _UNBOUND:
        return right
    if right is _UNBOUND:
        return left
    return left if left is right else None


def specification_unit_code(left: TypeCode, right: TypeCode) -> RefusalCode | None:
    """The [G p.27] specification-level unit code for a ``+``/``-`` pair, or ``None``.

    Applied only to declared strategy-block lines (design doc ES-1): the two operand types differ
    **and** their unit dimensions differ. A mask, a literal or an unanchored parameter is never a
    unit question; two operands whose dimensions agree (``price`` and ``volume`` are both USD) fall
    through to the typed code, exactly as fixture 05 TP03 describes.
    """
    if left in (_LITERAL, _UNBOUND) or right in (_LITERAL, _UNBOUND):
        return None
    if left is NodeType.BOOLEAN_MASK or right is NodeType.BOOLEAN_MASK:
        return None
    if left is right:
        return None
    left_unit = unit_dimension_of(left)
    right_unit = unit_dimension_of(right)
    if left_unit is None or right_unit is None or left_unit is right_unit:
        return None
    return RefusalCode.INVALID_ARITHMETIC_UNIT_MISMATCH


def parameter_symbols(expr: Expr) -> tuple[str, ...]:
    """Every declared parameter symbol referenced by ``expr``, in canonical pre-order."""
    found: list[str] = []
    _collect_symbols(expr, found)
    return tuple(found)


# --------------------------------------------------------------------------- inputs read
@dataclass(frozen=True, slots=True)
class UnitInputs:
    """What one compilation unit reads, split by the DSL's own name resolution (R20).

    ``names`` is every referenced name (fields and symbols together), in source order,
    deduplicated; ``fields`` is the subset the declared field table carries, and ``symbols`` the
    subset outside it - by R20 those are **declared parameter symbols**, whose values come from the
    caller's declaration (``Variant.declared_parameters``; [G p.27]: "Use at most two tunable
    economic parameters in the pilot ... The funding cap has to be declared before evaluation"),
    never from a table. A caller that checks "does this unit read an input I do not have" needs the
    split: a field read is excused by the readable set, a symbol only by its own declaration.
    """

    names: tuple[str, ...]
    fields: tuple[str, ...]
    symbols: tuple[str, ...]


def unit_inputs(source: str) -> UnitInputs:
    """The inputs a compilation unit references, classified against the declared field table.

    The **parse stage only**: this touches neither the typing rules, nor the limits, nor the
    evaluator, so it never judges what an expression means - it reports what it *reads*. What is
    read:

    * a field reference (``close``, ``eligible``, ...), including a declared windowed field's
      ``name(days=..)`` call form (``past_funding_sum``, ``volatility``; R13) - reported in
      :attr:`UnitInputs.fields`;
    * a name outside the field table - reported in :attr:`UnitInputs.symbols`: a declared parameter
      symbol (R20), not a data read.

    Nothing else is an input. A block key and its declared value (the strategy name, portfolio,
    gross_limit, decision, execution) is a *declaration*, never a reference (CR7); a window
    argument's keyword (``days``, ``n``, ``universe``) is a declaration too, while its value is
    collected when it is itself a reference (``universe=eligible``); and an operator call's name
    (``rank``, ``lag``, ``+``, ``AND``, ...) is the grammar's own vocabulary, not an input -
    :func:`~aiquant.search.dsl.grammar.parse_unit` has already refused any call outside the frozen
    operator set ([G p.27]).

    Raises:
        DslRefusalError: the unit does not parse; the parse-stage refusals of ``parse_unit``.
    """
    ordered: list[str] = []
    symbols: list[str] = []
    for _, expr in parse_unit(source).expressions:
        _collect_unit_inputs(expr, ordered, symbols)
    declared_symbols = frozenset(symbols)
    return UnitInputs(
        names=tuple(ordered),
        fields=tuple(name for name in ordered if name not in declared_symbols),
        symbols=tuple(symbols),
    )


def _collect_unit_inputs(expr: Expr, ordered: list[str], symbols: list[str]) -> None:
    """Collect one expression's input references (source order, deduplicated, field table split)."""
    if expr.kind is ExprKind.REFERENCE:
        if expr.name not in ordered:
            ordered.append(expr.name)
            if field_spec(expr.name) is None:
                symbols.append(expr.name)
        return
    if expr.kind is ExprKind.CALL and expr.name in WINDOWED_FIELDS and expr.name not in ordered:
        # a declared field carrying its own trailing window (R13): a field read, not a call
        ordered.append(expr.name)
    for child in expr.args:
        _collect_unit_inputs(child, ordered, symbols)
    for _, value in expr.kwargs:
        _collect_unit_inputs(value, ordered, symbols)


def _collect_symbols(expr: Expr, found: list[str]) -> None:
    if expr.kind is ExprKind.REFERENCE:
        if (
            field_spec(expr.name) is None
            and expr.name not in REJECT_SURFACES
            and expr.name not in found
        ):
            found.append(expr.name)
        return
    for arg in expr.args:
        _collect_symbols(arg, found)
    for _, value in expr.kwargs:
        _collect_symbols(value, found)


def _reference_type(name: str, state: TypeState, *, node: str) -> TypeCode:
    """Resolve a name: a declared field, an anchored parameter symbol, or a refusal."""
    spec = field_spec(name)
    if spec is not None:
        return spec.node_type
    surface = REJECT_SURFACES.get(name)
    if surface is not None:
        raise DslRefusalError(
            Refusal(
                code=surface,
                detail=f"host-language surface {name!r} is outside the frozen operator set",
                node=node,
                refused_at=RefusalStage.PARSE,
            )
        )
    if name in state.bindings:
        return state.bindings[name]
    state.note(name)
    return _UNBOUND


def _anchor(
    left_expr: Expr, left: TypeCode, right_expr: Expr, right: TypeCode, state: TypeState
) -> tuple[TypeCode, TypeCode]:
    """Anchor parameter symbols of an untyped operand to the sibling type (R20; T7 analogy)."""
    if left is _UNBOUND and isinstance(right, NodeType):
        for name in parameter_symbols(left_expr):
            state.bind(name, right)
        return right, right
    if right is _UNBOUND and isinstance(left, NodeType):
        for name in parameter_symbols(right_expr):
            state.bind(name, left)
        return left, left
    if left is _UNBOUND and right is _UNBOUND:
        for expr in (left_expr, right_expr):
            for name in parameter_symbols(expr):
                state.bind(name, NodeType.DIMENSIONLESS_SCORE)
        return NodeType.DIMENSIONLESS_SCORE, NodeType.DIMENSIONLESS_SCORE
    return left, right


def check_node(expr: Expr, context: TypeContext, state: TypeState) -> TypeCode:
    """Infer and check one node, raising the first typed refusal ([G p.27], T1-T8).

    ``state`` anchors a declared parameter symbol at the first binary operator that pairs it with a
    typed operand; a symbol never paired with a typed operand stays a dimensionless score (T7's
    literal rule by analogy) and is anchored by :func:`declared_parameters` after the walk.

    **Every typed operand position of a frozen operator is visited** - the two operands of the
    arithmetic/comparison operators, every ``AND``/``OR``/``NOT`` operand, ``sign``/``rank``/
    ``zscore``'s operand, the series operand of ``lag``/``delta``/``trailing_mean``/``trailing_sd``/
    ``clip`` **and ``clip``'s two bounds**. The positions that are *not* visited are declarations,
    never operands: a window argument (``days=``/``n=``, an integer literal the parse stage
    validates - ``lag``'s positional shift included, which the parse stage refuses unless it is one)
    and a block key. A name in an unvisited *operand* position would escape both this walk and the
    declared-parameter table it fills, so no branch may leave one.
    """
    if expr.kind is ExprKind.LITERAL:
        return _LITERAL
    if expr.kind is ExprKind.REFERENCE:
        return _reference_type(expr.name, state, node=expr.text)
    if expr.kind is ExprKind.COMPARISON:
        left_expr, right_expr = expr.args[0], expr.args[1]
        left = check_node(left_expr, context, state)
        right = check_node(right_expr, context, state)
        left, right = _anchor(left_expr, left, right_expr, right, state)
        if left is NodeType.BOOLEAN_MASK or right is NodeType.BOOLEAN_MASK:
            raise _refusal_for(
                RefusalCode.TYPE_INCOMPATIBLE_COMPARISON,
                "a comparison operand is a Boolean mask (T4)",
                expr.text,
            )
        return binary_result(expr.op, left, right, node=expr.text)
    if expr.name in WINDOWED_FIELDS:
        # A declared field carrying its own trailing window (R13; fixture 06): a leaf of the graph.
        windowed = field_spec(expr.name)
        if windowed is None:  # pragma: no cover - the windowed set is a subset of the field table
            raise _refusal_for(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"{expr.name!r} is not a declared field",
                expr.text,
            )
        return windowed.node_type
    name = resolve_alias(expr.name)
    if name in ("+", "-", "*", "/"):
        left_expr, right_expr = expr.args[0], expr.args[1]
        left = check_node(left_expr, context, state)
        right = check_node(right_expr, context, state)
        left, right = _anchor(left_expr, left, right_expr, right, state)
        if name in ("+", "-") and context.is_strategy_block:
            unit_code = specification_unit_code(left, right)
            if unit_code is not None:
                raise _refusal_for(
                    unit_code,
                    (
                        f"adding {left} ({unit_dimension_of(left)}) to {right} "
                        f"({unit_dimension_of(right)}) mixes incompatible units; a valid "
                        "normalization is required [G p.27]"
                    ),
                    expr.text,
                )
        return binary_result(name, left, right, node=expr.text)
    if name in ("AND", "OR", "NOT"):
        for arg in expr.args:
            operand = check_node(arg, context, state)
            if operand is not NodeType.BOOLEAN_MASK:
                raise _refusal_for(
                    RefusalCode.TYPE_REQUIRES_BOOLEAN_MASK,
                    f"{name} requires Boolean masks (T5), got {operand}",
                    expr.text,
                )
        return NodeType.BOOLEAN_MASK
    if name in ("sign", "rank", "zscore"):
        check_node(expr.args[0], context, state)
        return NodeType.DIMENSIONLESS_SCORE
    if name in ("lag", "delta", "trailing_mean", "trailing_sd", "clip"):
        operand_expr = expr.args[0]
        operand = check_node(operand_expr, context, state)
        if operand is NodeType.BOOLEAN_MASK and name in ARITHMETIC_SERIES_OPERATORS:
            raise _refusal_for(
                RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE,
                f"{name} over a Boolean mask is arithmetic on a mask (T8, R5-R7); lag shifts a "
                "mask and clip clamps it, an arithmetic transform has no type in the closed set",
                expr.text,
            )
        if name == "clip":
            # clip's two bounds are typed operands, not declarations: the fixture's own reading of
            # the clamp (01_reference_library: "the literals adopt the operand type") puts a bound
            # in the operand's unit, exactly the sibling relation T7 resolves for a binary operator.
            # The walk therefore visits each bound and anchors it to the operand with the same
            # helper (R20: a symbol keeps the type of its first anchoring use), so a symbol written
            # in a bound is typed, counted and anchored - and never silently outside the declared
            # parameter table (the undercount this branch was reported for). A literal bound stays
            # the unit-polymorphic literal of T7 and changes nothing.
            for bound_expr in expr.args[1:]:
                bound = check_node(bound_expr, context, state)
                operand, _ = _anchor(operand_expr, operand, bound_expr, bound, state)
        return operand
    raise _refusal_for(
        RefusalCode.UNRESTRICTED_CODE_EXECUTION,
        f"{expr.name!r} is not a frozen operator ([G p.27])",
        expr.text,
    )


def declared_parameters(
    expressions: Sequence[Expr], context: TypeContext
) -> tuple[tuple[str, NodeType], ...]:
    """Type-check every expression and return the declared parameter table.

    The parameter table is shared across the unit's expressions (a symbol keeps the type of its
    first anchoring use, deterministically), and every symbol seen but never anchored is a
    dimensionless score (T7's literal rule by analogy).

    Raises:
        DslRefusalError: the first typed refusal.
    """
    state = TypeState()
    for expr in expressions:
        check_node(expr, context, state)
    for name in sorted(state.seen):
        state.bind(name, NodeType.DIMENSIONLESS_SCORE)
    return state.declared()
