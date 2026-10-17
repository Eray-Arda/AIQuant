"""[G p.27]'s reference library: versioned expressions with manually verified output arrays.

"Keep a library of reference expressions with manually verified output arrays so operator changes
cannot silently alter previous research." The library holds the versioned reference expressions and
an **exact** evaluation engine: rational arithmetic with :class:`fractions.Fraction`, exact
detection of rational squares (a trailing standard deviation is an exact rational when its variance
is a square, and an exact surd otherwise) and Kleene three-valued logic for missing Boolean operands
(R8). No floating-point value is ever compared; the only rendering is
:meth:`ExactRoot.decimal_string`, which reproduces the fixture's stored decimal strings bit for bit.

Surds are **orderable** and never arithmetic: comparisons, ``rank`` and the evaluator's
cross-section ranking use :class:`ComparableKey`'s exact total order (sign and radicand, with a
rational compared by exact squaring), while any arithmetic node receiving a surd keeps the
fail-closed ``ValueError`` (``specs/c2_design.md`` section 11).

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
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal
from fractions import Fraction
from typing import Final, TypeAlias

from aiquant.search.dsl.errors import MissingMarker, MissingReason
from aiquant.search.dsl.grammar import ROLLING_OPERATORS, Expr, ExprKind
from aiquant.search.dsl.types import field_spec, resolve_alias

__all__ = [
    "REFERENCE_LIBRARY",
    "ComparableKey",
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

    A surd is ordered exactly through :class:`ComparableKey` (comparisons, ``rank`` and the
    evaluator's cross-section ranking); it has no arithmetic in this library -- any arithmetic node
    receiving one keeps the fail-closed ``ValueError`` (see ``specs/c2_design.md`` section 11).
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

#: One value an ordering operation (comparison, rank, the evaluator's ranking) accepts.
Orderable: TypeAlias = Fraction | ExactRoot


def _surd_sign(root: ExactRoot) -> int:
    """The sign of one exact root's value: -1, 0 (a zero radicand) or 1."""
    if root.radicand == 0:
        return 0
    return -1 if root.negative else 1


def _compare_surds(left: ExactRoot, right: ExactRoot) -> int:
    """The exact order of two surds, as -1, 0 or 1 (radicands only; no decimal value).

    Non-negative surds order exactly as their radicands (``sqrt`` is strictly increasing); two
    negative surds order by the radicand **reversed**; a negative surd is below every non-negative
    one, and a zero radicand is the value zero.
    """
    left_sign = _surd_sign(left)
    right_sign = _surd_sign(right)
    if left_sign != right_sign:
        return (left_sign > right_sign) - (left_sign < right_sign)
    if left_sign == 0:
        return 0
    if left_sign > 0:
        return (left.radicand > right.radicand) - (left.radicand < right.radicand)
    return (left.radicand < right.radicand) - (left.radicand > right.radicand)


def _compare_fraction_surd(value: Fraction, root: ExactRoot) -> int:
    """The exact order of a rational and a surd, as ``sign(value - root)`` (squaring only).

    A negative surd is below every non-negative value; otherwise the comparison reduces to
    ``value**2`` against the radicand, in exact ``Fraction`` arithmetic (never a float and never a
    decimal rendering). A perfect-square radicand therefore compares **equal** to its exact root,
    which the engine itself never produces (it reduces every rational square to a ``Fraction``).
    """
    sign = _surd_sign(root)
    if sign == 0:
        return (value > 0) - (value < 0)
    if sign > 0:
        if value < 0:
            return -1
        square = value * value
        return (square > root.radicand) - (square < root.radicand)
    if value >= 0:
        return 1
    # both negative: value <=> -sqrt(radicand) iff radicand <=> value**2
    square = value * value
    return (root.radicand > square) - (root.radicand < square)


def _compare_exact(left: Value, right: Value) -> int:
    """The exact total order of two orderable values, as -1, 0 or 1.

    The operation is ordering only, never arithmetic: a rational and a surd compare by exact
    squaring; two surds by sign and radicand. A Boolean or a missing cell has no order here (a
    comparison of a Boolean mask is refused by the type checker; this guard is the engine's own
    last resort, with the pre-change message).
    """
    if isinstance(left, (Fraction, ExactRoot)) and isinstance(right, (Fraction, ExactRoot)):
        if isinstance(left, Fraction):
            if isinstance(right, Fraction):
                return (left > right) - (left < right)
            return _compare_fraction_surd(left, right)
        if isinstance(right, Fraction):
            return -_compare_fraction_surd(right, left)
        return _compare_surds(left, right)
    bad = left if not isinstance(left, (Fraction, ExactRoot)) else right
    raise TypeError(f"expected a rational value, got {bad!r}")


@dataclass(frozen=True, slots=True, eq=False)
class ComparableKey:
    """An exact total-order key over a rational or an exact surd (ordering only).

    The evaluator ranks a cross-section descending with the PD5 instrument-id tie-break, a tuple
    sort of ``(-value, instrument_id)``. A surd has no ``__neg__`` and no ordering of its own: this
    key carries the exact order (sign and radicand) and the negated key for the descending sort.
    Every comparison is section :func:`_compare_exact`; no float and no decimal is ever built.
    A program that never produces a surd sorts exactly as it always did (the rational order is
    unchanged).
    """

    value: Orderable

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, ComparableKey):
            return NotImplemented
        return _compare_exact(self.value, other.value) < 0

    def __le__(self, other: object) -> bool:
        if not isinstance(other, ComparableKey):
            return NotImplemented
        return _compare_exact(self.value, other.value) <= 0

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, ComparableKey):
            return NotImplemented
        return _compare_exact(self.value, other.value) > 0

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, ComparableKey):
            return NotImplemented
        return _compare_exact(self.value, other.value) >= 0

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ComparableKey):
            return NotImplemented
        return _compare_exact(self.value, other.value) == 0

    def __hash__(self) -> int:
        """A hash consistent with the exact order's equality (a perfect-square radicand hashes
        as its rational value, because the order says the two are equal)."""
        value = self.value
        if isinstance(value, Fraction):
            return hash(value)
        root = _rational_sqrt(value.radicand)
        if root is not None:
            return hash(-root if value.negative else root)
        return hash((value.negative, value.radicand))

    def __neg__(self) -> ComparableKey:
        """The key of the opposite value (the evaluator sorts descending with ``-key``)."""
        value = self.value
        if isinstance(value, ExactRoot):
            return ComparableKey(ExactRoot(radicand=value.radicand, negative=not value.negative))
        return ComparableKey(-value)


#: One evaluation's cross-section memo: ``(id(expr), decision) -> (expr, per-asset values)``.
#: A rank/zscore cross-section is the same for every asset cell of one decision, but the reference
#: engine's cell entry point recomputes it per cell (an operand evaluation for every eligible
#: asset scanned, and one sort per eligible cell). :func:`evaluate_all` creates this cache for one
#: evaluation and discards it at the end; the stored expression keeps its ``id`` from being reused
#: while it is a key.
CrossSectionCache: TypeAlias = dict[tuple[int, int], tuple[Expr, tuple[Value, ...]]]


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

    The two memos are derived data, not panel inputs: ``ret_1d``'s derivation is kept once per
    panel (the engine reads the column cell by cell and ``volatility`` reads it once per window
    slot), and each windowed field's whole row array is computed once per ``(field, window)`` with
    the engine's own per-cell algorithm (``specs/funding_panel_design.md`` §10). They are excluded
    from equality and hashing, are filled lazily, and belong to this panel instance alone.
    """

    decisions: tuple[str, ...]
    assets: tuple[str, ...]
    columns: tuple[tuple[str, tuple[tuple[Value, ...], ...]], ...]
    #: The derived ``ret_1d`` rows (always ``derive_returns(close_rows())``, computed once).
    _derived: dict[str, tuple[tuple[Value, ...], ...]] = field(
        default_factory=dict, compare=False, hash=False, repr=False
    )
    #: One whole row array per ``(field, window)`` for ``past_funding_sum``/``volatility``.
    _windows: dict[tuple[str, int], tuple[tuple[Value, ...], ...]] = field(
        default_factory=dict, compare=False, hash=False, repr=False
    )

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

        The derivation is :func:`derive_returns` over this panel's ``close`` rows -- never the
        stored ``ret_1d`` column -- and its result is memoised on the panel, so the whole-panel
        derivation runs once per panel instead of once per cell read.

        Raises:
            KeyError: the field is not declared by the panel.
        """
        if field_id == "ret_1d":
            derived = self._derived.get("ret_1d")
            if derived is None:
                derived = derive_returns(self.close_rows())
                self._derived["ret_1d"] = derived
            return derived
        for name, rows in self.columns:
            if name == field_id:
                return rows
        raise KeyError(field_id)

    def window_values(self, field_id: str, window: int) -> tuple[tuple[Value, ...], ...]:
        """One windowed field's rows, computed once per ``(field, window)`` and served exactly.

        ``past_funding_sum``/``volatility`` are pure functions of this panel's own columns and the
        window, so the array is built once with the engine's per-cell algorithm (the window slots,
        the first-``Missing`` rule, the exact sum / sample standard deviation) and every later
        cell read is a lookup. The memo is this panel's own and is excluded from equality/hashing.

        Raises:
            KeyError: the field is not one of the two windowed fields, or its column is absent.
        """
        key = (field_id, window)
        cached = self._windows.get(key)
        if cached is None:
            cached = _window_rows(self, field_id, window)
            self._windows[key] = cached
        return cached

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


def _window_rows(panel: Panel, field_id: str, window: int) -> tuple[tuple[Value, ...], ...]:
    """The engine's own per-cell computation of one windowed field, once for the whole panel.

    This is the pre-change body of ``_rolling``'s ``past_funding_sum``/``volatility`` branches,
    transposed: for every ``(decision, asset)`` it collects the window's cells, returns the first
    ``Missing`` in window order, and otherwise computes the exact sum (or the sample standard
    deviation) with the same operations in the same order. Nothing is approximated.
    """
    if field_id == "past_funding_sum":
        source = panel.field_values("funding_rate")
    elif field_id == "volatility":
        source = panel.field_values("ret_1d")
    else:  # pragma: no cover - the two callers are the two declared windowed fields
        raise KeyError(field_id)
    asset_count = len(panel.assets)
    out: list[tuple[Value, ...]] = []
    for decision_index in range(panel.n_decisions):
        start = decision_index - window + 1
        if start < 0:
            out.append(tuple(Missing(MissingReason.PRE_LISTING) for _asset in range(asset_count)))
            continue
        cells_row: list[Value] = []
        for asset_index in range(asset_count):
            cells = [source[index][asset_index] for index in range(start, decision_index + 1)]
            missing = next((cell for cell in cells if isinstance(cell, Missing)), None)
            if missing is not None:
                cells_row.append(missing)
                continue
            values = [_fraction(cell) for cell in cells]
            if field_id == "past_funding_sum":
                cells_row.append(sum(values, Fraction(0)))
                continue
            mean = sum(values, Fraction(0)) / window
            squared = sum(((value - mean) ** 2 for value in values), Fraction(0))
            variance = squared / (window - 1)
            root = _rational_sqrt(variance)
            cells_row.append(root if root is not None else ExactRoot(radicand=variance))
        out.append(tuple(cells_row))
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
    cache: CrossSectionCache | None = None,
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

    ``cache`` is the optional cross-section memo of one **evaluation**
    (:data:`CrossSectionCache`): :func:`evaluate_all` creates one and threads it through every
    recursive call, so a ``rank``/``zscore`` node's cross-section is computed once per decision
    instead of once per asset cell. ``None`` (a direct one-cell call) computes it per call, which
    is the pre-change behaviour. It never changes a value: the cached entry is the exact tuple the
    same computation produces.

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
        left = evaluate(
            expr.args[0], panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
        right = evaluate(
            expr.args[1], panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
        if isinstance(left, Missing):
            return left
        if isinstance(right, Missing):
            return right
        return _compare(expr.op, left, right)
    name = resolve_alias(expr.name)
    if name in ("+", "-", "*", "/"):
        left = evaluate(
            expr.args[0], panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
        right = evaluate(
            expr.args[1], panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
        return _arithmetic(name, left, right)
    if name in ("AND", "OR", "NOT"):
        return _boolean(
            name, expr, panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
    if name in ("sign", "clip"):
        return _sign_or_clip(
            name, expr, panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
    if name in ("rank", "zscore"):
        return _cross_sectional(
            name, expr, panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
    if name == "lag":
        return _lag(expr, panel, decision_index, asset_index, parameters=parameters, cache=cache)
    if name in ROLLING_OPERATORS or expr.name == "past_funding_sum" or expr.name == "volatility":
        return _rolling(
            name, expr, panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
    raise ValueError(f"unsupported operator {expr.name!r}")


def evaluate_all(
    expr: Expr, panel: Panel, *, parameters: Mapping[str, Fraction] | None = None
) -> tuple[tuple[Value, ...], ...]:
    """Evaluate one expression over every (decision, asset) cell: a ``decisions x assets`` array.

    ``parameters`` is the declared parameter table (see :func:`evaluate`); it travels unchanged into
    every cell's evaluation, so one call binds one table. One cross-section memo lives for this
    call (:data:`CrossSectionCache`), so a cross-sectional node is computed once per decision.
    """
    cache: CrossSectionCache = {}
    return tuple(
        tuple(
            evaluate(expr, panel, decision_index, asset_index, parameters=parameters, cache=cache)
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


def _compare(op: str, left: Value, right: Value) -> bool:
    """A block comparison under the exact total order (:func:`_compare_exact`).

    Ordering, never arithmetic: a rational literal against a surd compares by exact squaring, so a
    mask such as ``volatility(days=7) < 1/10`` is a well-defined exact Boolean.
    """
    order = _compare_exact(left, right)
    if op == "<":
        return order < 0
    if op == "<=":
        return order <= 0
    if op == ">":
        return order > 0
    if op == ">=":
        return order >= 0
    if op == "==":
        return order == 0
    raise ValueError(f"unsupported comparison {op!r}")  # pragma: no cover - closed set


def _arithmetic(op: str, left: Value, right: Value) -> Value:
    if isinstance(left, Missing):
        return left
    if isinstance(right, Missing):
        return right
    if isinstance(left, ExactRoot) or isinstance(right, ExactRoot):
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
    cache: CrossSectionCache | None = None,
) -> Value:
    """AND/OR/NOT under Kleene three-valued logic (R8)."""
    if name == "NOT":
        operand = evaluate(
            expr.args[0], panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
        return operand if isinstance(operand, Missing) else (not operand)
    left = evaluate(
        expr.args[0], panel, decision_index, asset_index, parameters=parameters, cache=cache
    )
    right = evaluate(
        expr.args[1], panel, decision_index, asset_index, parameters=parameters, cache=cache
    )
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
    cache: CrossSectionCache | None = None,
) -> Value:
    operand = evaluate(
        expr.args[0], panel, decision_index, asset_index, parameters=parameters, cache=cache
    )
    if isinstance(operand, Missing):
        return operand
    if name == "sign":
        value = _fraction(operand)
        return Fraction(1) if value > 0 else (Fraction(-1) if value < 0 else Fraction(0))
    low_cell = evaluate(
        expr.args[1], panel, decision_index, asset_index, parameters=parameters, cache=cache
    )
    high_cell = evaluate(
        expr.args[2], panel, decision_index, asset_index, parameters=parameters, cache=cache
    )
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
    cache: CrossSectionCache | None = None,
) -> Value:
    shift = _shift(expr)
    if decision_index - shift < 0:
        return Missing(MissingReason.PRE_LISTING)
    return evaluate(
        expr.args[0],
        panel,
        decision_index - shift,
        asset_index,
        parameters=parameters,
        cache=cache,
    )


def _rolling(
    name: str,
    expr: Expr,
    panel: Panel,
    decision_index: int,
    asset_index: int,
    *,
    parameters: Mapping[str, Fraction] | None = None,
    cache: CrossSectionCache | None = None,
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
        current = evaluate(
            expr.args[0], panel, decision_index, asset_index, parameters=parameters, cache=cache
        )
        prior = evaluate(
            expr.args[0],
            panel,
            decision_index - window,
            asset_index,
            parameters=parameters,
            cache=cache,
        )
        return _arithmetic("-", current, prior)
    if decision_index - window + 1 < 0:
        return Missing(MissingReason.PRE_LISTING)
    if window > 0 and expr.name in ("past_funding_sum", "volatility"):
        # the two windowed FIELDS depend only on this panel's own columns and the window: the
        # whole row array is computed once per (field, window) by `_window_rows` and every cell
        # read is a lookup (the pre-change per-cell recomputation made a funding candidate perform
        # ~7.8 M window sums where 305,349 cells would do; specs/funding_panel_design.md §10).
        # A non-positive window is not on the compiler's PD43 grid; it keeps the exact
        # pre-change per-cell path below (the grammar itself does not forbid `days=0`).
        return panel.window_values(expr.name, window)[decision_index][asset_index]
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
            evaluate(expr.args[0], panel, index, asset_index, parameters=parameters, cache=cache)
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
    cache: CrossSectionCache | None = None,
) -> Value:
    """rank/zscore over the time-specific eligible universe (R9/R10; [G p.27]).

    The cross-section is the same for every asset cell of one decision, but this entry point is
    called once per cell. With an evaluation's ``cache`` the whole decision's values are computed
    once (:func:`_cross_section_values`) and every later cell reads its own entry; a direct
    one-cell call (``cache=None``) computes this cell exactly as the pre-change engine did.
    """
    if asset_index < 0 or asset_index >= len(panel.assets):
        return Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE)
    if cache is not None:
        key = (id(expr), decision_index)
        cached = cache.get(key)
        if cached is not None and cached[0] is expr:
            return cached[1][asset_index]
    values = _cross_section_values(
        name, expr, panel, decision_index, parameters=parameters, cache=cache
    )
    if cache is not None:
        cache[key] = (expr, values)
    return values[asset_index]


def _cross_section_values(
    name: str,
    expr: Expr,
    panel: Panel,
    decision_index: int,
    *,
    parameters: Mapping[str, Fraction] | None = None,
    cache: CrossSectionCache | None = None,
) -> tuple[Value, ...]:
    """Every asset's rank/zscore value at one decision, in asset order.

    This is the pre-change per-cell loop transposed: the eligible members are scanned in panel
    order (the same non-boolean refusal), each eligible asset's operand is evaluated once, and the
    same ``ordered`` list, positions, mean, variance and exact-root construction produce each
    cell's value. An ineligible asset's cell is ``not_in_eligible_universe``; an eligible asset
    whose operand is missing carries that operand's own ``Missing`` (PD44).

    The operand ordering is the exact total order over rationals and surds
    (:class:`ComparableKey`), so ``rank(volatility(days=w))`` and ``rank(zscore(x))`` order surd
    values exactly by sign and radicand. The z-score's own mean/sd is arithmetic: a cross-section
    carrying a surd keeps the arithmetic refusal (the ``ValueError``), never an approximation.
    """
    eligible = table_of(panel, "eligible")[decision_index]
    cells: list[Value | None] = []
    for index in range(len(panel.assets)):
        member = eligible[index]
        if not isinstance(member, bool):
            raise ValueError("the eligible column must carry booleans, not missing values")
        if not member:
            cells.append(None)
            continue
        cells.append(
            evaluate(expr.args[0], panel, decision_index, index, parameters=parameters, cache=cache)
        )
    entries: list[tuple[Orderable, str, int]] = []
    for index, cell in enumerate(cells):
        if cell is None or isinstance(cell, Missing):
            continue
        if not isinstance(cell, (Fraction, ExactRoot)):
            raise TypeError(f"expected a rational value, got {cell!r}")
        entries.append((cell, panel.assets[index], index))
    ordered = sorted(entries, key=lambda entry: (ComparableKey(entry[0]), entry[1]))
    count = len(ordered)
    position_of = {entry[2]: position for position, entry in enumerate(ordered)}
    mean: Fraction | None = None
    variance: Fraction | None = None
    if name == "zscore" and count >= 2:
        # The z-score's mean and sample sd are arithmetic; a cross-section carrying a surd has no
        # exact rational mean/spread in this representation, so the arithmetic boundary refuses
        # exactly as it does for any other arithmetic on a surd. Ranking the surd *values* is an
        # ordering operation and stays supported (`rank(zscore(...))` over rational z-scores).
        rational_values: list[Fraction] = []
        for entry in entries:
            if isinstance(entry[0], ExactRoot):
                raise ValueError("arithmetic on an exact surd is not used by the reference library")
            rational_values.append(entry[0])
        mean = sum(rational_values, Fraction(0)) / count
        squared = sum(((value - mean) ** 2 for value in rational_values), Fraction(0))
        variance = squared / (count - 1)
    out: list[Value] = []
    for index, cell in enumerate(cells):
        if cell is None:
            out.append(Missing(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE))
            continue
        if isinstance(cell, Missing):
            out.append(cell)
            continue
        position = position_of[index]
        if name == "rank":
            out.append(Fraction(0) if count == 1 else Fraction(position, count - 1))
            continue
        if count < 2:
            out.append(Missing(MissingMarker.DIVISION_BY_ZERO))
            continue
        assert mean is not None  # noqa: S101 - computed for a zscore with >= 2 entries
        assert variance is not None  # noqa: S101 - computed for a zscore with >= 2 entries
        if variance == 0:
            out.append(Missing(MissingMarker.DIVISION_BY_ZERO))
            continue
        ranked_value = ordered[position][0]
        assert isinstance(ranked_value, Fraction)  # noqa: S101 - the surd guard above refused
        deviation = ranked_value - mean
        root = _rational_sqrt(variance)
        if root is not None:
            out.append(deviation / root)
        else:
            out.append(ExactRoot(radicand=deviation * deviation / variance, negative=deviation < 0))
    return tuple(out)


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
