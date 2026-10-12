"""The staged compiler: source text -> :class:`CompiledProgram` ([G p.27] compilation output).

The evaluator accepts **only** this compiled object and the frozen portfolio specification
[G p.27]; a raw string has no compiled object to pass. The object carries the canonical expression
and its hash, the dependency graph, a typed node per compiled node (type, unit, required history
window, availability rule, feature cache key), the maximum lookback, the parameter-count summary and
the validation report.

The stages run in a fixed order and the first failure is reported with its code and stage
(``specs/c2_design.md`` section 7):

1. **parse** -- tokenize, parse, classify host-language surfaces, resolve names, check the argument
   shapes of the lag/rolling operators (explicit window unit, no negative shift, no centring).
2. **limit_check** -- depth > 4, a window off the PD43 grid, more than two declared parameters.
3. **type_check** -- the [G p.27] specification unit rule for a strategy-block line (design doc
   ES-1), the T1-T8 typing rules, the cross-sectional universe resolution (R11) and availability.

The compile path performs no I/O and calls no dynamic code: it is a pure function of the source text
and a :class:`~aiquant.search.dsl.limits.DslLimits` value (the structural guard test asserts it).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from typing import Final

from aiquant.search.dsl.canonical import (
    canonical_hash,
    canonical_text,
    normalise_expression,
    render_expression,
)
from aiquant.search.dsl.errors import (
    DslRefusalError,
    Refusal,
    RefusalCode,
    RefusalStage,
    UncompiledExpressionError,
)
from aiquant.search.dsl.grammar import (
    BLOCK_KEYS,
    DECLARATION_KEYWORDS,
    ROLLING_OPERATORS,
    WINDOWED_FIELDS,
    Expr,
    ExprKind,
    ParsedUnit,
    lag_shift,
    parse_unit,
    window_days,
)
from aiquant.search.dsl.limits import DslLimits
from aiquant.search.dsl.types import (
    AvailabilityKind,
    NodeType,
    TypeContext,
    TypeState,
    UnitDimension,
    check_node,
    declared_parameters,
    field_spec,
    parameter_symbols,
    resolve_alias,
    unit_dimension_of,
)

__all__ = [
    "COMPILER_VERSION",
    "EXECUTION_DELAY_HOURS",
    "OPERATOR_SET_VERSION",
    "CompiledProgram",
    "DependencyGraph",
    "FieldResolution",
    "FoldBinding",
    "ScalerFit",
    "StrategyBlock",
    "TypedNode",
    "ValidationReport",
    "WindowUse",
    "accept_for_evaluation",
    "compile_source",
    "compile_with_folds",
    "try_compile_source",
    "validate_scaler_fold_scoping",
]

#: The compiler version recorded per trial in the registry's ``trial_specification`` [G p.26].
COMPILER_VERSION: Final = "c2-dsl-1"
#: The operator-set version participating in a feature cache key ([G p.7]).
OPERATOR_SET_VERSION: Final = "c2-operators-1"
#: The execution delay of the frozen execution convention, in hours (0B PD20 / D83).
EXECUTION_DELAY_HOURS: Final = 1
_EXECUTION_DELAY_SOURCE: Final = (
    "0B PD20 / D83: fill at the open of the first hourly bar that opens one hour after the "
    "00:00 UTC decision; no fill at the signal price. An execution convention key, not a feature "
    "window, so it is excluded from maximum_lookback (R19)."
)
_DEPTH_RULE: Final = (
    "depth = the number of nodes on the longest root-to-leaf path of the compiled expression, "
    "leaves (field references and literals) included (R18)"
)
_LOOKBACK_RULE: Final = (
    "lookback of a path = the sum of the window/lag arguments along it, measured in completed "
    "days; a field read at the decision needs no earlier history (R19)"
)
_CROSS_SECTIONAL_RULE: Final = (
    "[G p.27]: 'Cross-sectional operators must use the time-specific eligible universe.' A "
    "strategy block binds that universe, so an omitted universe= resolves to eligible and is "
    "recorded here; a bare fragment has no binding and refuses (R11; CR8 writes it into the "
    "canonical form)."
)
#: The universe a strategy block binds (the PB2 membership ledger).
ELIGIBLE_UNIVERSE: Final = "eligible"


def _refuse(code: RefusalCode, detail: str, node: str, stage: RefusalStage) -> DslRefusalError:
    return DslRefusalError(Refusal(code=code, detail=detail, node=node, refused_at=stage))


@dataclass(frozen=True, slots=True)
class WindowUse:
    """One window argument used by the unit, with its grid membership (PD43)."""

    argument: str
    node: str
    on_pd43_grid: bool


@dataclass(frozen=True, slots=True)
class FieldResolution:
    """One declared field resolved by the unit, with its availability and history rules."""

    field: str
    role: str
    node_type: NodeType
    available_at: str
    exact_time_window: str
    source_table: str


@dataclass(frozen=True, slots=True)
class DepthReport:
    """The depth count and its per-path breakdown (R18)."""

    value: int
    limit: int
    limit_source: str
    counting_rule: str
    per_path: tuple[str, ...]
    maximum_path: str
    verdict: str


@dataclass(frozen=True, slots=True)
class LookbackReport:
    """The maximum-lookback count and its per-path breakdown (R19)."""

    value_days: int
    counting_rule: str
    per_path: tuple[str, ...]
    maximum_path: str
    execution_delay_hours: int | None
    execution_delay_source: str | None
    #: The count itself, as the fixture's report states it (``verdict: 30``).
    verdict: int


@dataclass(frozen=True, slots=True)
class ParameterReport:
    """The parameter-count summary: declared symbols and their inferred types (R20)."""

    value: int
    limit: int
    limit_source: str
    declared: tuple[tuple[str, str], ...]
    not_parameters: tuple[str, ...]
    verdict: str


@dataclass(frozen=True, slots=True)
class CrossSectionalResolution:
    """The resolved universe of every cross-sectional node (R11; CR8)."""

    nodes: tuple[str, ...]
    resolved_universe: str | None
    rule: str


@dataclass(frozen=True, slots=True)
class IdentifierNote:
    """One identifier resolution worth recording ([G p.26] trial identity)."""

    source_identifier: str
    resolution: str
    rule: str


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """The [G p.27] validation report: depth, lookback, parameters, windows, fields, universe."""

    depth: DepthReport
    maximum_lookback: LookbackReport
    parameter_count: ParameterReport
    windows_used: tuple[WindowUse, ...]
    fields_resolved: tuple[FieldResolution, ...]
    cross_sectional_resolution: CrossSectionalResolution
    identifier_notes: tuple[IdentifierNote, ...]
    verdict: str

    def as_dict(self) -> dict[str, object]:
        """The registry-ready form (keys follow ``tests/fixtures/hand/c2/02_example_dsl.yaml``)."""
        return {
            "depth": {
                "value": self.depth.value,
                "limit": self.depth.limit,
                "limit_source": self.depth.limit_source,
                "counting_rule": self.depth.counting_rule,
                "per_path": list(self.depth.per_path),
                "maximum_path": self.depth.maximum_path,
                "verdict": self.depth.verdict,
            },
            "maximum_lookback": {
                "value_days": self.maximum_lookback.value_days,
                "unit": (
                    "completed days of history required immediately before the decision instant"
                ),
                "counting_rule": self.maximum_lookback.counting_rule,
                "per_path": list(self.maximum_lookback.per_path),
                "maximum_path": self.maximum_lookback.maximum_path,
                "execution_delay_reported_separately": {
                    "value_hours": self.maximum_lookback.execution_delay_hours,
                    "source": self.maximum_lookback.execution_delay_source,
                },
                "verdict": self.maximum_lookback.verdict,
            },
            "parameter_count": {
                "value": self.parameter_count.value,
                "limit": self.parameter_count.limit,
                "limit_source": self.parameter_count.limit_source,
                "declared": [
                    {"name": name, "type": node_type}
                    for name, node_type in self.parameter_count.declared
                ],
                "not_parameters": list(self.parameter_count.not_parameters),
                "verdict": self.parameter_count.verdict,
            },
            "windows_used": [
                {
                    "argument": use.argument,
                    "node": use.node,
                    "on_pd43_grid": use.on_pd43_grid,
                }
                for use in self.windows_used
            ],
            "fields_resolved": [
                {
                    "field": resolved.field,
                    "role": resolved.role,
                    "type": str(resolved.node_type),
                    "available_at": resolved.available_at,
                    "exact_time_window": resolved.exact_time_window,
                    "source_table": resolved.source_table,
                }
                for resolved in self.fields_resolved
            ],
            "cross_sectional_resolution": {
                "nodes": list(self.cross_sectional_resolution.nodes),
                "resolved_universe": self.cross_sectional_resolution.resolved_universe,
                "rule": self.cross_sectional_resolution.rule,
            },
            "identifier_notes": [
                {
                    "source_identifier": note.source_identifier,
                    "resolution": note.resolution,
                    "rule": note.rule,
                }
                for note in self.identifier_notes
            ],
            "verdict": self.verdict,
        }


@dataclass(frozen=True, slots=True)
class TypedNode:
    """One compiled node with its type, unit, history window, availability rule and cache key."""

    node_id: str
    canonical: str
    node_type: NodeType
    unit: UnitDimension
    operator: str | None
    field_id: str | None
    parameter_id: str | None
    window_days: int | None
    universe: str | None
    depth: int
    lookback_days: int
    required_history_window_days: int
    #: The availability rule text (0B D86 / PD19 / PB2), as fixture 02's report states it.
    available_at: str
    #: The exact time window the node reads before the decision instant.
    exact_time_window: str
    source_table: str | None
    children: tuple[str, ...]
    cache_key: str


@dataclass(frozen=True, slots=True)
class DependencyGraph:
    """The dependency graph of the compilation unit: nodes, edges, roots and the stores it reads."""

    nodes: tuple[TypedNode, ...]
    edges: tuple[tuple[str, str], ...]
    roots: tuple[str, ...]
    field_ids: tuple[str, ...]
    source_tables: tuple[str, ...]
    universes: tuple[str, ...]

    def node(self, node_id: str) -> TypedNode | None:
        """The node with this id (its canonical form), or ``None``."""
        for node in self.nodes:
            if node.node_id == node_id:
                return node
        return None


@dataclass(frozen=True, slots=True)
class StrategyBlock:
    """The declared block keys, absent keys omitted and never defaulted (CR7)."""

    strategy: str | None
    portfolio: str | None
    gross_limit: str | None
    decision: str | None
    execution: str | None
    keys: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FoldBinding:
    """A learned scaler's per-fold parameters ([G p.27] "store its parameters in that fold").

    Empty in 0C: no frozen operator fits a parameter (the pilot's formulas are declared, not
    fitted), so every compiled program carries an empty tuple. The structure exists so C4's CPCV
    wiring can attach per-fold fits without a schema change.
    """

    fold_id: str
    training_start_utc: str
    training_end_utc: str
    fitted_parameters: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class CompiledProgram:
    """The compiled object: the only thing the evaluator accepts [G p.27]."""

    compiler_version: str
    canonical_text: str
    canonical_hash: str
    is_strategy_block: bool
    block: StrategyBlock | None
    expressions: tuple[tuple[str, Expr], ...]
    nodes: tuple[TypedNode, ...]
    dependency_graph: DependencyGraph
    max_lookback_days: int
    parameter_count: int
    parameters: tuple[tuple[str, NodeType], ...]
    validation_report: ValidationReport
    folds: tuple[FoldBinding, ...]
    limits: DslLimits

    def expression(self, key: str) -> Expr | None:
        """The normalised expression for a block key (``score``/``mask``) or ``fragment``."""
        for name, expr in self.expressions:
            if name == key:
                return expr
        return None

    def node(self, node_id: str) -> TypedNode | None:
        """The compiled node with this id, or ``None``."""
        return self.dependency_graph.node(node_id)

    def cache_keys(self) -> tuple[tuple[str, str], ...]:
        """``(node canonical, feature cache key)`` for every node, in graph order."""
        return tuple((node.node_id, node.cache_key) for node in self.nodes)


# --------------------------------------------------------------------------- counting
@dataclass(frozen=True, slots=True)
class _PathStep:
    label: str
    canonical: str
    window_days: int | None


def _step_of(expr: Expr) -> _PathStep:
    if expr.kind is ExprKind.LITERAL:
        return _PathStep(label=expr.text, canonical=expr.text, window_days=None)
    if expr.kind is ExprKind.REFERENCE:
        return _PathStep(label=expr.name, canonical=expr.name, window_days=None)
    if expr.kind is ExprKind.COMPARISON:
        return _PathStep(label=expr.op, canonical=expr.text, window_days=None)
    name = resolve_alias(expr.name)
    window: int | None = None
    if name in ROLLING_OPERATORS or expr.name in WINDOWED_FIELDS:
        window = window_days(expr, node=expr.text)
    if name == "lag":
        window = lag_shift(expr)
    return _PathStep(label=name, canonical=render_expression(expr), window_days=window)


def _operand_children(expr: Expr) -> tuple[Expr, ...]:
    """Operand children: positional arguments plus non-declaration keyword values (R18)."""
    extra = tuple(value for key, value in expr.kwargs if key not in DECLARATION_KEYWORDS)
    return expr.args + extra


def _paths(expr: Expr, prefix: tuple[_PathStep, ...] = ()) -> tuple[tuple[_PathStep, ...], ...]:
    """Every root-to-leaf path of a normalised expression (R18/R19 breakdown)."""
    step = _step_of(expr)
    children = _operand_children(expr)
    if not children:
        return ((*prefix, step),)
    found: list[tuple[_PathStep, ...]] = []
    for child in children:
        found.extend(_paths(child, (*prefix, step)))
    return tuple(found)


def _path_depth(path: tuple[_PathStep, ...]) -> int:
    return len(path)


def _path_lookback(path: tuple[_PathStep, ...]) -> int:
    return sum(step.window_days or 0 for step in path)


def _lookback_carrier(path: tuple[_PathStep, ...]) -> str:
    carriers = [step for step in path if step.window_days]
    return carriers[-1].canonical if carriers else path[-1].canonical


def _required_history_days(expr: Expr) -> int:
    """The completed days of history this node needs immediately before the decision.

    A bar-based chain reads one bar per day back (so a window of ``w`` adds ``w`` to the child's
    requirement); a windowed field states its own requirement (``w`` days, fixture 06); a lag in
    decisions adds its shift.
    """
    if expr.kind is ExprKind.LITERAL:
        return 0
    if expr.kind is ExprKind.REFERENCE:
        spec = field_spec(expr.name)
        if spec is None:
            return 0
        return spec.required_history_days(None)
    if expr.kind is ExprKind.COMPARISON:
        return max((_required_history_days(child) for child in expr.args), default=0)
    name = resolve_alias(expr.name)
    if expr.name in WINDOWED_FIELDS:
        return window_days(expr, node=expr.text)
    children = _operand_children(expr)
    base = max((_required_history_days(child) for child in children), default=0)
    if name in ROLLING_OPERATORS:
        return base + window_days(expr, node=expr.text)
    if name == "lag":
        return base + lag_shift(expr)
    if name in ("sign", "clip", "rank", "zscore", "AND", "OR", "NOT", "+", "-", "*", "/"):
        return base
    return base


# --------------------------------------------------------------------------- nodes and graph
def _cache_key(
    canonical: str, *, universe: str | None, required_days: int, limits: DslLimits
) -> str:
    """A feature cache key, versioned by operator, universe, history and spec ([G p.7]).

    The data-release version is not known at compile time; C3 combines this key with it at run time,
    and a stale cache fails visibly ([G p.7]; ``docs/search_protocol.md`` (h) item 5).
    """
    payload = "|".join(
        (
            canonical,
            OPERATOR_SET_VERSION,
            universe or "-",
            str(required_days),
            limits.spec_sha256 or "-",
        )
    )
    return "ck1:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _resolved_universe(expr: Expr) -> str | None:
    universe = expr.keyword("universe")
    if universe is None:
        return None
    return universe.name


def _membership_shifts(expr: Expr) -> tuple[int, ...]:
    """The decisions, relative to the decision instant, at which this node reads membership rows.

    The ``universe_member`` ledger is the one field observable **at** the decision instant (PB2,
    fixture 06); a ``lag`` over it reads the row of an earlier decision (R4, reading FR-1 in
    ``specs/c2_design.md`` section 3.2), so the node's true availability window is that earlier
    instant plus the field's own rule. Every other operator of a pure-mask subtree (``NOT``,
    ``clip``, ``AND``, ``OR``, a bare reference) reads at the decision instant itself.
    """
    if expr.kind is ExprKind.REFERENCE:
        spec = field_spec(expr.name)
        if spec is not None and spec.availability_kind is AvailabilityKind.MEMBERSHIP_AT_DECISION:
            return (0,)
        return ()
    shifts: set[int] = set()
    for child in _operand_children(expr):
        shifts.update(_membership_shifts(child))
    if resolve_alias(expr.name) == "lag" and shifts:
        return tuple(sorted(shift + lag_shift(expr) for shift in shifts))
    return tuple(sorted(shifts))


def _node_availability(expr: Expr) -> tuple[str, str, str | None]:
    """``(available_at rule, exact time window, source table)`` of a node.

    A field node states its own rule (fixtures 02 and 06). An operator node derives the union of its
    field inputs: the rule of the single input when they agree, and the exact window the node reads,
    in the input's own terms (completed daily bars, settlement days, or the decision instant for the
    cross-sectional operators). The one-hour execution delay is not part of any of them (R19).
    """
    if expr.kind is ExprKind.REFERENCE:
        spec = field_spec(expr.name)
        if spec is None:
            return (
                "a declared parameter symbol: available with the expression",
                "not applicable (a symbol, not a window)",
                None,
            )
        return (spec.available_at, spec.exact_time_window, spec.source_table)
    if expr.kind is ExprKind.LITERAL:
        return ("a literal: available with the expression", "not applicable (a constant)", None)
    sources = sorted(_field_ids(expr))
    specs = [spec for spec in (field_spec(field) for field in sources) if spec is not None]
    name = resolve_alias(expr.name)
    if name in ("rank", "zscore"):
        return (
            "the decision instant (cross-sectional within one decision)",
            "the cross-sectional window is the decision instant itself",
            specs[0].source_table if len(specs) == 1 else None,
        )
    if not specs:
        return ("derived from the expression's own inputs", "not applicable", None)
    kinds = {spec.availability_kind for spec in specs}
    tables = sorted({spec.source_table for spec in specs})
    table = tables[0] if len(tables) == 1 else None
    if len(kinds) != 1:
        return (
            "the later of the field inputs' availability rules",
            "the union of the field inputs' exact time windows",
            table,
        )
    spec = specs[0]
    if spec.node_type is NodeType.BOOLEAN_MASK:
        shifts = _membership_shifts(expr)
        if shifts == (0,):
            return (spec.available_at, "the decision instant itself", table)
        if len(shifts) == 1:
            shift = shifts[0]
            unit = "decision" if shift == 1 else "decisions"
            return (
                "the membership row at an earlier decision instant (the field's own rule applies "
                f"there: available at that instant, strictly before the current decision instant; "
                f"{shift} {unit} back)",
                f"the membership row at the decision instant {shift} {unit} back (t-{shift})",
                table,
            )
        shifts_text = ", ".join("t" if shift == 0 else f"t-{shift}" for shift in shifts)
        return (
            "the membership rows at the decision instants read (the row at t is available at t; "
            "earlier rows strictly before it)",
            f"the membership rows at {shifts_text} (t is the current decision instant)",
            table,
        )
    days = _required_history_days(expr)
    if spec.availability_kind.value.startswith("bar_close"):
        return (
            spec.available_at,
            _span_text(days, "daily bar", "ending before the decision instant"),
            table,
        )
    return (
        spec.available_at,
        _span_text(days, "day of settlements", "strictly before the decision instant"),
        table,
    )


def _span_text(days: int, noun: str, tail: str) -> str:
    """``the N completed <noun>(s) <tail>`` -- the exact window a node reads."""
    plural = "" if days == 1 else "s"
    return f"the {days} completed {noun}{plural} {tail}"


def _field_ids(expr: Expr) -> tuple[str, ...]:
    found: list[str] = []
    if expr.kind is ExprKind.REFERENCE:
        if field_spec(expr.name) is not None:
            found.append(expr.name)
        return tuple(found)
    if expr.kind is ExprKind.CALL and expr.name in WINDOWED_FIELDS:
        return (expr.name,)
    for child in expr.args:
        for name in _field_ids(child):
            if name not in found:
                found.append(name)
    for key, value in expr.kwargs:
        if key in DECLARATION_KEYWORDS:
            continue
        for name in _field_ids(value):
            if name not in found:
                found.append(name)
    return tuple(found)


def _build_graph(
    roots: tuple[tuple[str, Expr], ...],
    *,
    types: dict[str, NodeType],
    universe_of: dict[str, str | None],
    is_block: bool,
    limits: DslLimits,
) -> DependencyGraph:
    nodes: list[TypedNode] = []
    edges: list[tuple[str, str]] = []
    seen: dict[str, TypedNode] = {}
    root_ids: list[str] = []

    def visit(expr: Expr) -> str:
        node_id = render_expression(expr)
        if node_id in seen:
            return node_id
        children = tuple(visit(child) for child in _operand_children(expr))
        paths = _paths(expr)
        depth = max((_path_depth(path) for path in paths), default=1)
        lookback = max((_path_lookback(path) for path in paths), default=0)
        name = resolve_alias(expr.name) if expr.kind is ExprKind.CALL else None
        field_id: str | None = None
        parameter_id: str | None = None
        if expr.kind is ExprKind.REFERENCE:
            if field_spec(expr.name) is not None:
                field_id = expr.name
            else:
                parameter_id = expr.name
        elif expr.kind is ExprKind.CALL and expr.name in WINDOWED_FIELDS:
            field_id = expr.name
            name = None
        availability_rule, exact_time_window, source_table = _node_availability(expr)
        required = _required_history_days(expr)
        node = TypedNode(
            node_id=node_id,
            canonical=node_id,
            node_type=types[node_id],
            unit=unit_dimension_of(types[node_id]) or UnitDimension.NONE,
            operator=name,
            field_id=field_id,
            parameter_id=parameter_id,
            window_days=_step_of(expr).window_days,
            universe=universe_of.get(node_id),
            depth=depth,
            lookback_days=lookback,
            required_history_window_days=required,
            available_at=availability_rule,
            exact_time_window=exact_time_window,
            source_table=source_table,
            children=children,
            cache_key=_cache_key(
                node_id,
                universe=universe_of.get(node_id),
                required_days=required,
                limits=limits,
            ),
        )
        seen[node_id] = node
        nodes.append(node)
        edges.extend((node_id, child) for child in children)
        return node_id

    for _, expr in roots:
        root_ids.append(visit(expr))
    field_ids: list[str] = []
    universes: list[str] = []
    for node in nodes:
        if node.field_id is not None and node.field_id not in field_ids:
            field_ids.append(node.field_id)
        if node.universe is not None and node.universe not in universes:
            universes.append(node.universe)
    tables = sorted(
        {
            spec.source_table
            for spec in (field_spec(field) for field in field_ids)
            if spec is not None
        }
    )
    return DependencyGraph(
        nodes=tuple(nodes),
        edges=tuple(edges),
        roots=tuple(root_ids),
        field_ids=tuple(field_ids),
        source_tables=tuple(tables),
        universes=tuple(universes),
    )


# --------------------------------------------------------------------------- limit checks
def _max_depth(roots: tuple[tuple[str, Expr], ...]) -> tuple[int, str, tuple[str, ...]]:
    """The maximum path depth, its description and every path's description (R18)."""
    best = 0
    best_path = ""
    described: list[str] = []
    for key, expr in roots:
        for path in _paths(expr):
            depth = _path_depth(path)
            described.append(
                f"{key}: "
                + " -> ".join(f"{step.label} ({index + 1})" for index, step in enumerate(path))
                + f" => {depth}"
            )
            if depth > best:
                best = depth
                best_path = " -> ".join(step.label for step in path)
    return best, best_path, tuple(described)


def _max_lookback(roots: tuple[tuple[str, Expr], ...]) -> tuple[int, str, tuple[str, ...]]:
    """The maximum path lookback in completed days, its carrier and every path (R19)."""
    best = 0
    best_carrier = ""
    described: list[str] = []
    for key, expr in roots:
        for path in _paths(expr):
            lookback = _path_lookback(path)
            described.append(
                f"{key}: {_lookback_carrier(path)} needs {lookback} completed days => {lookback}"
            )
            if lookback > best:
                best = lookback
                best_carrier = _lookback_carrier(path)
    return best, best_carrier, tuple(described)


def _check_depth(roots: tuple[tuple[str, Expr], ...], limits: DslLimits, unit_text: str) -> None:
    depth, path, _ = _max_depth(roots)
    if depth > limits.expression_depth_max:
        raise _refuse(
            RefusalCode.EXPRESSION_DEPTH_EXCEEDED,
            f"depth {depth} > {limits.expression_depth_max} along {path} "
            "([G p.35] expression_depth_max)",
            unit_text,
            RefusalStage.LIMIT_CHECK,
        )


def _window_uses(roots: tuple[tuple[str, Expr], ...], limits: DslLimits) -> tuple[WindowUse, ...]:
    uses: list[WindowUse] = []
    for key, expr in roots:
        for name, window in _window_arguments(expr):
            uses.append(
                WindowUse(
                    argument=f"days={window}d",
                    node=f"{name} in the {key}",
                    on_pd43_grid=limits.on_grid(window),
                )
            )
    return tuple(uses)


def _window_arguments(expr: Expr) -> tuple[tuple[str, int], ...]:
    """Every ``(operator/field, window days)`` in canonical pre-order."""
    found: list[tuple[str, int]] = []
    if expr.kind is ExprKind.CALL:
        name = resolve_alias(expr.name)
        if name in ROLLING_OPERATORS or expr.name in WINDOWED_FIELDS:
            found.append((name, window_days(expr, node=expr.text)))
    for child in _operand_children(expr):
        found.extend(_window_arguments(child))
    return tuple(found)


def _check_windows(roots: tuple[tuple[str, Expr], ...], limits: DslLimits, unit_text: str) -> None:
    for _, expr in roots:
        for _operator, window in _window_arguments(expr):
            if not limits.on_grid(window):
                below, above = limits.nearest_grid_members(window)
                raise _refuse(
                    RefusalCode.WINDOW_NOT_ON_GRID,
                    f"days={window} not in the PD43 grid ({limits.window_grid_source}); "
                    f"the nearest grid members are {below} and {above}",
                    unit_text,
                    RefusalStage.LIMIT_CHECK,
                )


def _check_parameter_count(names: tuple[str, ...], limits: DslLimits, unit_text: str) -> None:
    if len(names) > limits.tunable_parameters_max:
        raise _refuse(
            RefusalCode.TOO_MANY_TUNABLE_PARAMETERS,
            f"declared parameters = {len(names)} ({', '.join(names)}) > "
            f"{limits.tunable_parameters_max} ([G p.35] tunable_parameters_max)",
            unit_text,
            RefusalStage.LIMIT_CHECK,
        )


def _check_universe(roots: tuple[tuple[str, Expr], ...], *, is_block: bool, unit_text: str) -> None:
    """The cross-sectional universe rule (R11; [G p.27])."""
    for _, expr in roots:
        for node in _walk(expr):
            if node.kind is not ExprKind.CALL:
                continue
            if resolve_alias(node.name) not in ("rank", "zscore"):
                continue
            universe = node.keyword("universe")
            if universe is None:
                if not is_block:
                    raise _refuse(
                        RefusalCode.MISSING_CROSS_SECTIONAL_UNIVERSE,
                        f"cross-sectional node {resolve_alias(node.name)} with no universe "
                        "argument and no enclosing strategy block: the time-specific eligible "
                        "universe cannot be named (R11)",
                        unit_text,
                        RefusalStage.TYPE_CHECK,
                    )
                continue
            if universe.name != ELIGIBLE_UNIVERSE:
                raise _refuse(
                    RefusalCode.CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE,
                    f"universe argument {universe.name!r} is not the time-specific eligible set "
                    "([G p.27])",
                    unit_text,
                    RefusalStage.TYPE_CHECK,
                )


def _walk(expr: Expr) -> tuple[Expr, ...]:
    """Every node of a normalised expression in canonical pre-order."""
    found: list[Expr] = [expr]
    for child in expr.args:
        found.extend(_walk(child))
    for key, value in expr.kwargs:
        if key in DECLARATION_KEYWORDS:
            continue
        found.extend(_walk(value))
    return tuple(found)


# --------------------------------------------------------------------------- report
def _field_resolutions(graph: DependencyGraph) -> tuple[FieldResolution, ...]:
    windows: dict[str, int] = {}
    for node in graph.nodes:
        if node.field_id is not None and node.window_days is not None:
            windows.setdefault(node.field_id, node.window_days)
    resolved: list[FieldResolution] = []
    for field_id in graph.field_ids:
        spec = field_spec(field_id)
        if spec is None:  # pragma: no cover - the graph only holds declared fields
            continue
        resolved.append(
            FieldResolution(
                field=field_id,
                role=spec.role,
                node_type=spec.node_type,
                available_at=spec.available_at,
                exact_time_window=spec.exact_time_window_for(windows.get(field_id)),
                source_table=spec.source_table,
            )
        )
    return tuple(resolved)


def _identifier_notes(
    roots: tuple[tuple[str, Expr], ...], parameters: tuple[tuple[str, NodeType], ...]
) -> tuple[IdentifierNote, ...]:
    notes: list[IdentifierNote] = []
    for _, expr in roots:
        for node in _walk(expr):
            if node.kind is not ExprKind.CALL:
                continue
            if node.name != resolve_alias(node.name):
                notes.append(
                    IdentifierNote(
                        source_identifier=node.name,
                        resolution=resolve_alias(node.name),
                        rule=(
                            f"declared alias of the frozen operator {resolve_alias(node.name)}; "
                            "alias resolution happens before canonicalisation (R12, CR1)"
                        ),
                    )
                )
            if node.name in WINDOWED_FIELDS:
                spec = field_spec(node.name)
                guide_name = spec.guide_name if spec is not None else node.name
                notes.append(
                    IdentifierNote(
                        source_identifier=node.name,
                        resolution=(
                            f"the [G p.27] field {guide_name!r} carrying a trailing window, "
                            "not an operator"
                        ),
                        rule="R13: a declared field-with-window (a leaf of the dependency graph)",
                    )
                )
    for name, node_type in parameters:
        notes.append(
            IdentifierNote(
                source_identifier=name,
                resolution=(
                    f"declared tunable economic parameter, type {node_type}; declared before "
                    "evaluation and part of the trial identity ([G p.26])"
                ),
                rule=(
                    "R20: a declared, named symbol; window arguments and block keys are not "
                    "parameters"
                ),
            )
        )
    return tuple(notes)


def _cross_sectional(
    roots: tuple[tuple[str, Expr], ...], *, is_block: bool
) -> CrossSectionalResolution:
    nodes: list[str] = []
    resolved: str | None = None
    for _, expr in roots:
        for node in _walk(expr):
            if node.kind is not ExprKind.CALL:
                continue
            if resolve_alias(node.name) not in ("rank", "zscore"):
                continue
            nodes.append(render_expression(node))
            universe = node.keyword("universe")
            if universe is None:
                resolved = ELIGIBLE_UNIVERSE if is_block else None
            else:
                resolved = universe.name
    return CrossSectionalResolution(
        nodes=tuple(nodes), resolved_universe=resolved, rule=_CROSS_SECTIONAL_RULE
    )


# --------------------------------------------------------------------------- entry points
def compile_source(text: str, *, limits: DslLimits) -> CompiledProgram:
    """Compile a source text into the object the evaluator accepts [G p.27].

    Raises:
        DslRefusalError: the compilation unit was refused; :attr:`DslRefusalError.refusal` carries
            the ``{code, class, detail, node, refused_at}`` envelope. No partial compiled object is
            produced and nothing is cached.
    """
    unit: ParsedUnit = parse_unit(text)
    roots = unit.expressions
    normalised: tuple[tuple[str, Expr], ...] = tuple(
        (key, normalise_expression(expr)) for key, expr in roots
    )
    parameter_names = sorted({name for _, expr in normalised for name in parameter_symbols(expr)})
    _check_depth(normalised, limits, text)
    _check_windows(normalised, limits, text)
    _check_parameter_count(tuple(parameter_names), limits, text)
    _check_universe(normalised, is_block=unit.is_block, unit_text=text)
    context = TypeContext(is_strategy_block=unit.is_block)
    parameters = declared_parameters(tuple(expr for _, expr in normalised), context)

    canonical = canonical_text(unit)
    digest = canonical_hash(canonical)

    node_types = _node_types_from(normalised, parameters, is_strategy_block=unit.is_block)
    universes: dict[str, str | None] = {}
    for _, expr in normalised:
        for node in _walk(expr):
            if node.kind is ExprKind.CALL and resolve_alias(node.name) in ("rank", "zscore"):
                universes.setdefault(
                    render_expression(node),
                    _declared_universe(node) or (ELIGIBLE_UNIVERSE if unit.is_block else None),
                )
    graph = _build_graph(
        normalised,
        types=node_types,
        universe_of=universes,
        is_block=unit.is_block,
        limits=limits,
    )
    depth_value, depth_path, depth_paths = _max_depth(normalised)
    lookback_value, lookback_path, lookback_paths = _max_lookback(normalised)
    execution = unit.declaration("execution")
    delay_hours = (
        EXECUTION_DELAY_HOURS
        if execution is not None and execution.value_text == "next_hour_with_delay_costs"
        else None
    )
    report = ValidationReport(
        depth=DepthReport(
            value=depth_value,
            limit=limits.expression_depth_max,
            limit_source=limits.depth_source,
            counting_rule=_DEPTH_RULE,
            per_path=depth_paths,
            maximum_path=depth_path,
            verdict=f"accepted ({depth_value} <= {limits.expression_depth_max})",
        ),
        maximum_lookback=LookbackReport(
            value_days=lookback_value,
            counting_rule=_LOOKBACK_RULE,
            per_path=lookback_paths,
            maximum_path=lookback_path,
            execution_delay_hours=delay_hours,
            execution_delay_source=_EXECUTION_DELAY_SOURCE if delay_hours else None,
            verdict=lookback_value,
        ),
        parameter_count=ParameterReport(
            value=len(parameters),
            limit=limits.tunable_parameters_max,
            limit_source=limits.parameters_source,
            declared=tuple((name, str(node_type)) for name, node_type in parameters),
            not_parameters=(
                "window arguments are grid values (PD43), not parameters",
                "strategy, portfolio, gross_limit, decision and execution are block keys (CR7)",
            ),
            verdict=f"accepted ({len(parameters)} <= {limits.tunable_parameters_max})",
        ),
        windows_used=_window_uses(normalised, limits),
        fields_resolved=_field_resolutions(graph),
        cross_sectional_resolution=_cross_sectional(normalised, is_block=unit.is_block),
        identifier_notes=_identifier_notes(normalised, parameters),
        verdict="ACCEPTED",
    )
    return CompiledProgram(
        compiler_version=COMPILER_VERSION,
        canonical_text=canonical,
        canonical_hash=digest,
        is_strategy_block=unit.is_block,
        block=_strategy_block(unit) if unit.is_block else None,
        expressions=normalised,
        nodes=graph.nodes,
        dependency_graph=graph,
        max_lookback_days=lookback_value,
        parameter_count=len(parameters),
        parameters=parameters,
        validation_report=report,
        folds=(),
        limits=limits,
    )


def try_compile_source(text: str, *, limits: DslLimits) -> CompiledProgram | Refusal:
    """Compile, returning the :class:`Refusal` envelope instead of raising (C6's runner path)."""
    try:
        return compile_source(text, limits=limits)
    except DslRefusalError as exc:
        return exc.refusal


# ------------------------------------------------------------------ the fold obligation (C5-A4)
@dataclass(frozen=True, slots=True)
class ScalerFit:
    """A declared learned-scaler fit ([G p.27]'s fold obligation).

    ``fold_id`` names the fold; ``training_start_utc``/``training_end_utc`` are the **training
    segment** the scaler was fitted inside; ``fitted_parameters`` are the stored parameters. A fit
    with no fold, no segment, or a segment covering the whole declared sample is refused
    (``SCALER_NOT_FOLD_SCOPED``): [G p.27] requires "fit only within the permitted training segment
    and store its parameters as part of that fold", and a full-sample fit has no such segment.
    """

    fold_id: str | None
    training_start_utc: str | None
    training_end_utc: str | None
    fitted_parameters: tuple[tuple[str, str], ...] = ()


def validate_scaler_fold_scoping(
    fit: ScalerFit,
    *,
    sample_start_utc: str,
    sample_end_utc: str,
    node: str = "scaler",
) -> FoldBinding:
    """Accept only a fold-scoped scaler fit; refuse the full-sample one.

    The check is a **compile-time** declaration check (``refused_at = limit_check``): what is
    rejected is the fit's declared scope, not its behaviour on data. It refuses, in this order: an
    absent or empty fold id; an absent training segment; a segment equal to the whole declared
    sample (any order of its bounds); a segment outside the declared sample.

    Raises:
        DslRefusalError: with ``SCALER_NOT_FOLD_SCOPED`` and the refused-at stage ``limit_check``.
    """

    def refuse(detail: str) -> DslRefusalError:
        return DslRefusalError(
            Refusal(
                code=RefusalCode.SCALER_NOT_FOLD_SCOPED,
                detail=detail,
                node=node,
                refused_at=RefusalStage.LIMIT_CHECK,
            )
        )

    if fit.fold_id is None or not fit.fold_id.strip():
        raise refuse(
            "the scaler fit declares no fold id; [G p.27] requires its parameters to be stored as "
            "part of a fold"
        )
    if fit.training_start_utc is None or fit.training_end_utc is None:
        raise refuse(
            "the scaler fit declares no training segment; [G p.27] requires fitting only within "
            "the permitted training segment"
        )
    start, end = fit.training_start_utc, fit.training_end_utc
    if end < start:
        raise refuse(f"the training segment {start}..{end} is inverted")
    if (start, end) == (sample_start_utc, sample_end_utc):
        raise refuse(
            f"the scaler is fitted on the full declared sample "
            f"{sample_start_utc}..{sample_end_utc}; "
            "a full-sample fit has no fold's training segment ([G p.27])"
        )
    if start < sample_start_utc or end > sample_end_utc:
        raise refuse(
            f"the training segment {start}..{end} reaches outside the declared sample "
            f"{sample_start_utc}..{sample_end_utc}"
        )
    return FoldBinding(
        fold_id=fit.fold_id,
        training_start_utc=start,
        training_end_utc=end,
        fitted_parameters=tuple(fit.fitted_parameters),
    )


def compile_with_folds(
    text: str,
    *,
    limits: DslLimits,
    scaler_fits: tuple[ScalerFit, ...] = (),
    sample_start_utc: str,
    sample_end_utc: str,
) -> CompiledProgram:
    """Compile ``text`` and attach only fold-scoped scaler fits (the C5-A4 compile-time check).

    ``compile_source``'s own signature is unchanged; this entry runs the ordinary compile and then
    the fold check, so a full-sample fit refuses with ``SCALER_NOT_FOLD_SCOPED`` at ``limit_check``
    while every other refusal keeps its own code and stage.

    Raises:
        DslRefusalError: the compilation unit or one of its scaler fits was refused.
    """
    program = compile_source(text, limits=limits)
    bindings = tuple(
        validate_scaler_fold_scoping(
            fit, sample_start_utc=sample_start_utc, sample_end_utc=sample_end_utc
        )
        for fit in scaler_fits
    )
    if not bindings:
        return program
    return replace(program, folds=bindings)


def accept_for_evaluation(candidate: object) -> CompiledProgram:
    """The evaluator's acceptance clause [G p.27]: only a compiled object may be evaluated.

    Returns ``candidate`` unchanged when it is a :class:`CompiledProgram`; anything else -- a raw
    source string, a parsed AST (:class:`~aiquant.search.dsl.grammar.Expr`) or another object --
    raises :class:`UncompiledExpressionError` carrying the stable code ``UNCOMPILED_EXPRESSION``.
    C3 calls this at its entry point; the reference library's expression evaluator
    (:func:`~aiquant.search.dsl.library.evaluate`) is a separate, documented internal path over an
    already-compiled tree (reading FR-4, ``specs/c2_design.md`` section 3.2).
    """
    if not isinstance(candidate, CompiledProgram):
        raise UncompiledExpressionError(candidate)
    return candidate


def _declared_universe(expr: Expr) -> str | None:
    universe = expr.keyword("universe")
    return universe.name if universe is not None else None


def _strategy_block(unit: ParsedUnit) -> StrategyBlock:
    def declared(key: str) -> str | None:
        line = unit.declaration(key)
        return line.value_text if line is not None else None

    return StrategyBlock(
        strategy=declared("strategy"),
        portfolio=declared("portfolio"),
        gross_limit=declared("gross_limit"),
        decision=declared("decision"),
        execution=declared("execution"),
        keys=tuple(key for key in BLOCK_KEYS if unit.declaration(key) is not None),
    )


def _node_types_from(
    roots: tuple[tuple[str, Expr], ...],
    parameters: tuple[tuple[str, NodeType], ...],
    *,
    is_strategy_block: bool,
) -> dict[str, NodeType]:
    context = TypeContext(is_strategy_block=is_strategy_block)
    state = TypeState(bindings=dict(parameters))
    types: dict[str, NodeType] = {}
    for _, expr in roots:
        for node in _walk(expr):
            code = check_node(node, context, state)
            types.setdefault(
                render_expression(node),
                code if isinstance(code, NodeType) else NodeType.DIMENSIONLESS_SCORE,
            )
    return types
