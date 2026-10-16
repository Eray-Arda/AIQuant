"""[G p.27]'s reference library: versioned expressions with manually verified output arrays.

"Keep a library of reference expressions with manually verified output arrays so operator changes
cannot silently alter previous research." The library holds the versioned reference expressions and
an **exact** evaluation engine: rational arithmetic with :class:`fractions.Fraction`, exact
detection of rational squares (a trailing standard deviation is an exact rational when its variance
is a square, and an exact surd otherwise) and Kleene three-valued logic for missing Boolean operands
(R8). No floating-point value is ever compared; the only rendering is
:meth:`ExactRoot.decimal_string`, which reproduces the fixture's stored decimal strings bit for bit.

Missing values are never zero: a missing cell is :class:`Missing` carrying one of the seven [G p.7]
reason codes or one of the two named markers (``not_in_eligible_universe`` for an instrument outside
the decision's universe, R17; ``division_by_zero`` for invalid output, [G p.27]/PD44).
Cross-sectional operators skip an instrument whose operand is missing and never promote it into a
rank (PD44); division by zero is invalid output, never infinity promoted into an extreme rank
[G p.27].
"""

from __future__ import annotations

import decimal
import math
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from fractions import Fraction
from typing import Final, TypeAlias

from aiquant.search.dsl.errors import MissingMarker, MissingReason
from aiquant.search.dsl.grammar import ROLLING_OPERATORS, Expr, ExprKind
from aiquant.search.dsl.types import field_spec, resolve_alias

__all__ = [
    "REFERENCE_LIBRARY",
    "ExactRoot",
    "Missing",
    "Panel",
    "ReferenceExpression",
    "Value",
    "decimal_string",
    "derive_returns",
    "evaluate",
    "evaluate_all",
    "table_of",
]

#: The decimal context in which a surd's square root is computed (fixture SCHEMA section 3).
_SQRT_CONTEXT: Final = decimal.Context(prec=40, rounding=ROUND_HALF_EVEN)


@dataclass(frozen=True, slots=True)
class Missing:
    """A missing or invalid cell; the reason is a [G p.7] code or one of the two markers."""

    reason: MissingReason | MissingMarker

    def __str__(self) -> str:  # pragma: no cover - display only
        return f"missing({self.reason})"


@dataclass(frozen=True, slots=True)
class ExactRoot:
    """The exact value ``sign * sqrt(radicand)`` for an irrational cell.

    ``radicand`` is the exact rational whose square root is the magnitude (for a trailing standard
    deviation this is the exact variance, so a calculator can recheck it; for a cross-sectional
    z-score it is ``num**2 / var``), and ``negative`` carries the sign.
    """

    radicand: Fraction
    negative: bool = False

    def decimal_string(self) -> str:
        """The fixture's encoding: the prec-40 square root rendered in the default context.

        The stored strings in ``tests/fixtures/hand/c2`` are produced exactly this way (a unary
        ``+`` applies the *default* context, precision 28); ``decimal_significant_digits: 25`` in
        SCHEMA section 3 describes the trailing-sd cells only (design doc ES-3).
        """
        with decimal.localcontext(_SQRT_CONTEXT):
            value = (Decimal(self.radicand.numerator) / Decimal(self.radicand.denominator)).sqrt()
        rendered = str(+value)
        return f"-{rendered}" if self.negative else rendered


#: One value of the reference engine.
Value: TypeAlias = Fraction | bool | Missing | ExactRoot


def _fraction(value: Value) -> Fraction:
    if not isinstance(value, Fraction):  # pragma: no cover - guarded by the caller
        raise TypeError(f"expected a rational value, got {value!r}")
    return value


def decimal_string(value: ExactRoot) -> str:
    """The fixture's decimal encoding of a surd (see :meth:`ExactRoot.decimal_string`)."""
    return value.decimal_string()


def _rational_sqrt(square: Fraction) -> Fraction | None:
    """The exact rational square root, or ``None`` when the square is not a perfect square."""
    numerator, denominator = square.numerator, square.denominator
    root_numerator = math.isqrt(numerator)
    root_denominator = math.isqrt(denominator)
    if root_numerator * root_numerator == numerator and root_denominator**2 == denominator:
        return Fraction(root_numerator, root_denominator)
    return None


@dataclass(frozen=True, slots=True)
class Panel:
    """A hand panel: decisions x listed instruments, with the raw declared columns.

    ``columns`` maps a declared field id to rows of :data:`Value`; ``ret_1d`` is always **derived**
    from ``close`` (both bars strictly before the decision instant, PD2/PD23), so an edited input
    column cannot hide behind a stale derived one. ``eligible`` carries booleans.
    """

    decisions: tuple[str, ...]
    assets: tuple[str, ...]
    columns: tuple[tuple[str, tuple[tuple[Value, ...], ...]], ...]

    @property
    def n_decisions(self) -> int:
        """The number of decisions in the panel."""
        return len(self.decisions)

    def column(self, field_id: str, decision_index: int) -> tuple[Value, ...]:
        """One column of one decision; ``ret_1d`` is derived from ``close`` on demand.

        Raises:
            KeyError: the field is not declared by the panel.
            IndexError: the decision index is outside the panel.
        """
        if decision_index < 0 or decision_index >= self.n_decisions:
            raise IndexError(decision_index)
        return self.field_values(field_id)[decision_index]

    def field_values(self, field_id: str) -> tuple[tuple[Value, ...], ...]:
        """A field's rows in decision order (``ret_1d`` always derived from ``close``).

        Raises:
            KeyError: the field is not declared by the panel.
        """
        if field_id == "ret_1d":
            return derive_returns(self.close_rows())
        for name, rows in self.columns:
            if name == field_id:
                return rows
        raise KeyError(field_id)

    def close_rows(self) -> tuple[tuple[Value, ...], ...]:
        """The ``close`` rows in decision order.

        Raises:
            KeyError: the panel carries no ``close`` column.
        """
        for name, rows in self.columns:
            if name == "close":
                return rows
        raise KeyError("close")


def derive_returns(close_rows: tuple[tuple[Value, ...], ...]) -> tuple[tuple[Value, ...], ...]:
    """Derive ``ret_1d`` from ``close``: ``close(t)/close(t-1) - 1``, ``pre_listing`` at ``t0``.

    A cell whose previous close is missing is missing with that reason (a missing operand
    propagates, PD44); "missing is never zero" [G p.7].
    """
    out: list[tuple[Value, ...]] = []
    for index, row in enumerate(close_rows):
        if index == 0:
            out.append(tuple(Missing(MissingReason.PRE_LISTING) for _ in row))
            continue
        previous = close_rows[index - 1]
        derived: list[Value] = []
        for cell, prior in zip(row, previous, strict=True):
            if isinstance(prior, Missing):
                derived.append(prior)
            elif isinstance(cell, Missing):
                derived.append(cell)
            else:
                derived.append(_fraction(cell) / _fraction(prior) - 1)
        out.append(tuple(derived))
    return tuple(out)


def _window_days(expr: Expr) -> int:
    """The declared window in completed days (the compiler has already checked its shape)."""
    value = expr.keyword("days")
    if value is None or value.literal is None:  # pragma: no cover - checked by the compiler
        raise ValueError(f"{expr.name} needs an explicit days= window")
    return int(value.literal)


def _shift(expr: Expr) -> int:
    value = (
        expr.keyword("n")
        if expr.keyword("n") is not None
        else (expr.args[1] if len(expr.args) > 1 else None)
    )
    if value is None or value.literal is None:  # pragma: no cover - checked by the compiler
        raise ValueError("lag needs an integer shift")
    return int(value.literal)


def evaluate(
    expr: Expr,
    panel: Panel,
    decision_index: int,
    asset_index: int,
    *,
    parameters: Mapping[str, Fraction] | None = None,
) -> Value:
    """Evaluate one parsed expression for one (decision, asset) cell.

    Internal-only path (reading FR-4, ``specs/c2_design.md`` section 3.2): this is the reference
    library's exact-rational engine over a **parsed** tree -- it re-derives the fixture arrays and
    serves the library's own tests. It is **not** the evaluator interface: [G p.27]'s evaluator
    accepts only the compiled object, so C3's entry point calls
    :func:`~aiquant.search.dsl.compiler.accept_for_evaluation` first (a raw string or AST is refused
    there with the stable code ``UNCOMPILED_EXPRESSION``).

    ``parameters`` is the **declared parameter table** in force for this evaluation (R20):

    * a reference the field table carries reads the panel, and ``parameters`` is never consulted
      for it -- a declared symbol can never shadow a field;
    * a reference the field table does **not** carry is a declared parameter symbol (R20), and its
      value is the declaration's own **exact rational**, never a panel column, never a default and
      never invented ([G p.27]: "The funding cap has to be declared before evaluation"). The value
      sits in the expression exactly where a numeric literal would (T7's unit-polymorphic rule), so
      ``quote_volume < cap`` means ``quote_volume < <the declared value>`` and nothing else;
    * a symbol the table does not bind has no value, so the reference refuses: the evaluator
      pre-validates the declaration against the symbols the unit reads (``evaluate_trial``), and
      this is the engine's own last-resort guard.

    Raises:
        ValueError: the panel does not declare a referenced field, or the reference is an unbound
            declared parameter symbol (the compiler guarantees the vocabulary; the panel and the
            declaration are caller-supplied inputs).
    """
    kind = expr.kind
    if kind is ExprKind.LITERAL:
        assert expr.literal is not None  # noqa: S101 - guaranteed by the parser
        return expr.literal
    if kind is ExprKind.REFERENCE:
        spec = field_spec(expr.name)
        if spec is None:
            if parameters is not None and expr.name in parameters:
                return parameters[expr.name]
            raise ValueError(f"panel cannot provide the parameter {expr.name!r}")
        return panel.column(expr.name, decision_index)[asset_index]
    if kind is ExprKind.COMPARISON:
        left = evaluate(expr.args[0], panel, decision_index, asset_index, parameters=parameters)
        right = evaluate(expr.args[1], panel, decision_index, asset_index, parameters=parameters)
        if isinstance(left, Missing):
            return left
        if isinstance(right, Missing):
            return right
        return _compare(expr.op, _fraction(left), _fraction(right))
    name = resolve_alias(expr.name)
    if name in ("+", "-", "*", "/"):
        left = evaluate(expr.args[0], panel, decision_index, asset_index, parameters=parameters)
        right = evaluate(expr.args[1], panel, decision_index, asset_index, parameters=parameters)
        return _arithmetic(name, left, right)
    if name in ("AND", "OR", "NOT"):
        return _boolean(name, expr, panel, decision_index, asset_index, parameters=parameters)
    if name in ("sign", "clip"):
        return _sign_or_clip(name, expr, panel, decision_index, asset_index, parameters=parameters)
    if name in ("rank", "zscore"):
        return _cross_sectional(
            name, expr, panel, decision_index, asset_index, parameters=parameters
        )
    if name == "lag":
        return _lag(expr, panel, decision_index, asset_index, parameters=parameters)
    if name in ROLLING_OPERATORS or expr.name == "past_funding_sum" or expr.name == "volatility":
        return _rolling(name, expr, panel, decision_index, asset_index, parameters=parameters)
    raise ValueError(f"unsupported operator {expr.name!r}")


def evaluate_all(
    expr: Expr, panel: Panel, *, parameters: Mapping[str, Fraction] | None = None
) -> tuple[tuple[Value, ...], ...]:
    """Evaluate one expression over every (decision, asset) cell: a ``decisions x assets`` array.

    ``parameters`` is the declared parameter table (see :func:`evaluate`); it travels unchanged into
    every cell's evaluation, so one call binds one table.
    """
    return tuple(
        tuple(
            evaluate(expr, panel, decision_index, asset_index, parameters=parameters)
            for asset_index in range(len(panel.assets))
        )
        for decision_index in range(panel.n_decisions)
    )


def table_of(panel: Panel, field_id: str) -> tuple[tuple[Value, ...], ...]:
    """The declared column of a field as an array (``ret_1d`` derived from ``close``)."""
    if field_id == "ret_1d":
        return derive_returns(panel.close_rows())
    for name, rows in panel.columns:
        if name == field_id:
            return rows
    raise KeyError(field_id)


def _compare(op: str, left: Fraction, right: Fraction) -> bool:
    if op == "<":
        return left < right
    if op == "<=":
        return left <= right
    if op == ">":
        return left > right
    if op == ">=":
        return left >= right
    if op == "==":
        return left == right
    raise ValueError(f"unsupported comparison {op!r}")  # pragma: no cover - closed set


def _arithmetic(op: str, left: Value, right: Value) -> Value:
    if isinstance(left, Missing):
        return left
    if isinstance(right, Missing):
        return right
    if isinstance(left, ExactRoot) or isinstance(right, ExactRoot):  # pragma: no cover
        raise ValueError("arithmetic on an exact surd is not used by the reference library")
    a, b = _fraction(left), _fraction(right)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if b == 0:
        return Missing(MissingMarker.DIVISION_BY_ZERO)
    return a / b


def _boolean(
    name: str,
    expr: Expr,
    panel: Panel,
    decision_index: int,
    asset_index: int,
    *,
    parameters: Mapping[str, Fraction] | None = None,
) -> Value:
    """AND/OR/NOT under Kleene three-valued logic (R8)."""
    if name == "NOT":
        operand = evaluate(expr.args[0], panel, decision_index, asset_index, parameters=parameters)
        return operand if isinstance(operand, Missing) else (not operand)
    left = evaluate(expr.args[0], panel, decision_index, asset_index, parameters=parameters)
    right = evaluate(expr.args[1], panel, decision_index, asset_index, parameters=parameters)
    left_missing = left if isinstance(left, Missing) else None
    right_missing = right if isinstance(right, Missing) else None
    left_bool = None if left_missing is not None else bool(left)
    right_bool = None if right_missing is not None else bool(right)
    reason = left_missing or right_missing
    if name == "AND":
        if left_bool is False or right_bool is False:
            return False
        if left_bool is None or right_bool is None:
            return Missing(reason.reason if reason is not None else MissingReason.UNKNOWN)
        return True
    if left_bool is True or right_bool is True:
        return True
    if left_bool is None or right_bool is None:
        return Missing(reason.reason if reason is not None else MissingReason.UNKNOWN)
    return False


def _sign_or_clip(
    name: str,
    expr: Expr,
    panel: Panel,
    decision_index: int,
    asset_index: int,
    *,
    parameters: Mapping[str, Fraction] | None = None,
) -> Value:
    operand = evaluate(expr.args[0], panel, decision_index, asset_index, parameters=parameters)
    if isinstance(operand, Missing):
        return operand
    if name == "sign":
        value = _fraction(operand)
        return Fraction(1) if value > 0 else (Fraction(-1) if value < 0 else Fraction(0))
    low_cell = evaluate(expr.args[1], panel, decision_index, asset_index, parameters=parameters)
    high_cell = evaluate(expr.args[2], panel, decision_index, asset_index, parameters=parameters)
    if isinstance(low_cell, Missing):
        return low_cell
    if isinstance(high_cell, Missing):
        return high_cell
    low, high = _fraction(low_cell), _fraction(high_cell)
    return max(low, min(high, _fraction(operand)))


def _lag(
    expr: Expr,
    panel: Panel,
    decision_index: int,
    asset_index: int,
    *,
    parameters: Mapping[str, Fraction] | None = None,
) -> Value:
    shift = _shift(expr)
    if decision_index - shift < 0:
        return Missing(MissingReason.PRE_LISTING)
    return evaluate(expr.args[0], panel, decision_index - shift, asset_index, parameters=parameters)


def _rolling(
    name: str,
    expr: Expr,
    panel: Panel,
    decision_index: int,
    asset_index: int,
    *,
    parameters: Mapping[str, Fraction] | None = None,
) -> Value:
    """delta / trailing_mean / trailing_sd over an operand, and the two windowed fields.

    ``past_funding_sum(days=w)`` sums the ``funding_rate`` settlements of the ``w`` completed days
    strictly before the decision (PD19); ``volatility(days=w)`` is the sample standard deviation of
    the same window's derived returns (fixture 06's field definitions). Every slot of a frozen
    window must be present, else the node is missing with the slot's reason (0B PD3; R3).
    """
    window = _window_days(expr)
    if name == "delta":
        if decision_index - window < 0:
            return Missing(MissingReason.PRE_LISTING)
        current = evaluate(expr.args[0], panel, decision_index, asset_index, parameters=parameters)
        prior = evaluate(
            expr.args[0], panel, decision_index - window, asset_index, parameters=parameters
        )
        return _arithmetic("-", current, prior)
    if decision_index - window + 1 < 0:
        return Missing(MissingReason.PRE_LISTING)
    if expr.name == "past_funding_sum":
        cells = [
            panel.column("funding_rate", index)[asset_index]
            for index in range(decision_index - window + 1, decision_index + 1)
        ]
    elif expr.name == "volatility":
        cells = [
            panel.column("ret_1d", index)[asset_index]
            for index in range(decision_index - window + 1, decision_index + 1)
        ]
    elif name in ("trailing_mean", "trailing_sd"):
        cells = [
            evaluate(expr.args[0], panel, index, asset_index, parameters=parameters)
            for index in range(decision_index - window + 1, decision_index + 1)
        ]
    else:  # pragma: no cover - the compiler refuses anything else
        raise ValueError(f"unsupported rolling operator {expr.name!r}")
    for cell in cells:
        if isinstance(cell, Missing):
            return cell
    values = [_fraction(cell) for cell in cells]
    if expr.name == "past_funding_sum":
        return sum(values, Fraction(0))
    if name == "trailing_mean":
        return sum(values, Fraction(0)) / window
    mean = sum(values, Fraction(0)) / window
    squared = sum(((value - mean) ** 2 for value in values), Fraction(0))
    variance = squared / (window - 1)
    root = _rational_sqrt(variance)
    return root if root is not None else ExactRoot(radicand=variance)


def _cross_sectional(
    name: str,
    expr: Expr,
    panel: Panel,
    decision_index: int,
    asset_index: int,
    *,
    parameters: Mapping[str, Fraction] | None = None,
) -> Value:
    """rank/zscore over the time-specific eligible universe (R9/R10; [G p.27])."""
    eligible = table_of(panel, "eligible")[decision_index]
    entries: list[tuple[Fraction, str, int]] = []
    own_reason: Missing | None = None
    for index, asset in enumerate(panel.assets):
        member = eligible[index]
        if not isinstance(member, bool):
            raise ValueError("the eligible column must carry booleans, not missing values")
        if not member:
            if index == asset_index:
                return Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE)
            continue
        cell = evaluate(expr.args[0], panel, decision_index, index, parameters=parameters)
        if isinstance(cell, Missing):
            if index == asset_index:
                own_reason = cell
            continue
        entries.append((_fraction(cell), asset, index))
    if own_reason is not None:
        return own_reason
    if all(entry[2] != asset_index for entry in entries):
        return Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE)
    ordered = sorted(entries, key=lambda entry: (entry[0], entry[1]))
    count = len(ordered)
    position = next(pos for pos, entry in enumerate(ordered) if entry[2] == asset_index)
    if name == "rank":
        return Fraction(0) if count == 1 else Fraction(position, count - 1)
    if count < 2:
        return Missing(MissingMarker.DIVISION_BY_ZERO)
    mean = sum((entry[0] for entry in entries), Fraction(0)) / count
    squared = sum(((entry[0] - mean) ** 2 for entry in entries), Fraction(0))
    variance = squared / (count - 1)
    if variance == 0:
        return Missing(MissingMarker.DIVISION_BY_ZERO)
    deviation = ordered[position][0] - mean
    root = _rational_sqrt(variance)
    if root is not None:
        return deviation / root
    return ExactRoot(radicand=deviation * deviation / variance, negative=deviation < 0)


@dataclass(frozen=True, slots=True)
class ReferenceExpression:
    """One versioned reference expression with its expected output type."""

    expression_id: str
    source: str
    output_type: str


#: The [G p.27] reference-library expressions, verified in
#: ``tests/integration/test_c2_fixtures.py`` against the hand-verified arrays and derivations of
#: ``tests/fixtures/hand/c2/01_reference_library``.
REFERENCE_LIBRARY: Final[tuple[ReferenceExpression, ...]] = (
    ReferenceExpression("RL01", "close", "price"),
    ReferenceExpression("RL02", "lag(ret_1d, 1)", "return"),
    ReferenceExpression("RL03", "delta(close, days=1)", "price"),
    ReferenceExpression("RL04", "trailing_mean(close, days=2)", "price"),
    ReferenceExpression("RL05", "trailing_sd(close, days=2)", "price"),
    ReferenceExpression("RL06", "trailing_sd(close, days=3)", "price"),
    ReferenceExpression("RL07", "rank(close, universe=eligible)", "dimensionless_score"),
    ReferenceExpression("RL08", "zscore(close, universe=eligible)", "dimensionless_score"),
    ReferenceExpression("RL09", "sign(ret_1d)", "dimensionless_score"),
    ReferenceExpression("RL10", "clip(ret_1d, -1/10, 1/4)", "return"),
    ReferenceExpression("RL11", "ret_1d < 0", "boolean_mask"),
    ReferenceExpression("RL12", "ret_1d <= 0", "boolean_mask"),
    ReferenceExpression("RL13", "ret_1d > 1/5", "boolean_mask"),
    ReferenceExpression("RL14", "ret_1d >= 1/5", "boolean_mask"),
    ReferenceExpression("RL15", "ret_1d == 0", "boolean_mask"),
    ReferenceExpression("RL16", "quote_volume > 1500", "boolean_mask"),
    ReferenceExpression("RL17", "AND(ret_1d > 1/5, quote_volume > 1500)", "boolean_mask"),
    ReferenceExpression("RL18", "OR(ret_1d < 0, quote_volume < 1000)", "boolean_mask"),
    ReferenceExpression("RL19", "NOT(ret_1d > 1/5)", "boolean_mask"),
)
