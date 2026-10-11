"""Canonicalisation (CR1-CR9) and the canonical hash of a compilation unit.

[G p.26]: "Canonicalization should normalize commutative operations where safe and resolve
constants/units." The nine rules are frozen verbatim in ``specs/c2_design.md`` section 4 (from the
fixture SCHEMA) and the [G p.27] example's canonical text and hash are pinned:

``strategy: mom_funding_filter_v1 / score: rank(delta(close, days=30d), universe=eligible) / ...``
with ``sha256:06bc1f459f952f399766ab5ce0aa9199732a8df2c574096c5a069d4dd5ee6fc5``.

CR3 (commutative normalisation; extended to ``*`` and flattened associativity by controller
ratification at the C2 fixer landing, design doc section 3.2) and CR4 (constant folding) are applied
by :func:`normalise_expression` as a pass on the parsed tree, so the depth counter, the canonical
text and the compiled nodes all see the normalised form; a fold that would divide by zero is *not*
performed -- division by zero is an evaluation outcome (invalid output, [G p.27]), and ``1/0`` must
survive to the evaluator. The canonical text of a block is its declared keys in the CR7 order,
absent keys omitted and never defaulted; the text of a fragment is one line.
"""

from __future__ import annotations

import hashlib
from fractions import Fraction
from typing import Final

from aiquant.search.dsl.grammar import (
    BLOCK_KEYS,
    COMMUTATIVE_OPERATORS,
    EXPRESSION_KEYS,
    Expr,
    ExprKind,
    ParsedUnit,
    literal_text,
)
from aiquant.search.dsl.types import resolve_alias

__all__ = [
    "HASH_PREFIX",
    "canonical_expression",
    "canonical_hash",
    "canonical_lines",
    "canonical_text",
    "fold_literals",
    "normalise_expression",
    "render_expression",
]

#: The canonical hash prefix (CR9).
HASH_PREFIX: Final = "sha256:"


def fold_literals(expr: Expr) -> Expr:
    """Apply CR4: fold arithmetic between literals, skip a division by zero.

    Tunable parameters are symbols, never folded (CR4); a parameter is not a literal, so it is left
    alone. The fold is applied bottom-up and idempotent.
    """
    if expr.kind is ExprKind.LITERAL:
        return expr
    if expr.kind is ExprKind.REFERENCE:
        return expr
    if expr.kind is ExprKind.COMPARISON:
        left = fold_literals(expr.args[0])
        right = fold_literals(expr.args[1])
        return Expr(
            kind=expr.kind,
            text=f"{left.text} {expr.op} {right.text}",
            args=(left, right),
            op=expr.op,
        )
    name = resolve_alias(expr.name)
    args = tuple(fold_literals(arg) for arg in expr.args)
    kwargs = tuple((key, fold_literals(value)) for key, value in expr.kwargs)
    if name in ("+", "-", "*", "/") and len(args) == 2:
        left, right = args
        if left.kind is ExprKind.LITERAL and right.kind is ExprKind.LITERAL:
            folded = _fold(name, left.literal, right.literal)
            if folded is not None:
                return Expr(kind=ExprKind.LITERAL, text=literal_text(folded), literal=folded)
    return Expr(kind=expr.kind, text=expr.text, name=expr.name, args=args, kwargs=kwargs)


def _fold(op: str, left: Fraction | None, right: Fraction | None) -> Fraction | None:
    """Fold two literals; ``None`` when the fold is not safe (division by zero)."""
    if left is None or right is None:
        return None
    if op == "+":
        return left + right
    if op == "-":
        return left - right
    if op == "*":
        return left * right
    if right == 0:
        return None
    return left / right


def _collect_operands(name: str, node: Expr, out: list[Expr]) -> None:
    """Collect one flattened commutative chain: nested same-operator nodes are spliced in order."""
    if node.kind is ExprKind.CALL and resolve_alias(node.name) == name:
        for child in node.args:
            _collect_operands(name, child, out)
    else:
        out.append(node)


def _normalise_tree(expr: Expr) -> Expr:
    """The tree rewrite behind :func:`normalise_expression` (CR3's ratified form; R4's shift).

    The operands of a ``+``/``*``/``AND``/``OR`` chain are collected across nested same-operator
    nodes -- parentheses do not survive, so ``(a + b) + c`` and ``a + (b + c)`` are one expression
    -- sorted by their canonical strings (byte order, CR3) and rebuilt as left-nested binary nodes,
    the shape the parser produces, so the canonical text parses back to the same normalised tree.
    A ``lag`` shift declared as ``n=`` moves into the second positional slot (reading FR-2), so the
    two R4 spellings are one tree -- one node set, one dependency graph, one hash.
    """
    if expr.kind is ExprKind.LITERAL or expr.kind is ExprKind.REFERENCE:
        return expr
    if expr.kind is ExprKind.COMPARISON:
        left = _normalise_tree(expr.args[0])
        right = _normalise_tree(expr.args[1])
        return Expr(
            kind=expr.kind,
            text=f"{left.text} {expr.op} {right.text}",
            args=(left, right),
            op=expr.op,
        )
    args = tuple(_normalise_tree(arg) for arg in expr.args)
    kwargs = tuple((key, _normalise_tree(value)) for key, value in expr.kwargs)
    text = expr.text
    if resolve_alias(expr.name) == "lag" and any(key == "n" for key, _ in kwargs):
        shift = next(value for key, value in kwargs if key == "n")
        args = (*args, shift)
        kwargs = tuple((key, value) for key, value in kwargs if key != "n")
        text = f"{expr.name}({', '.join(arg.text for arg in args)})"
    node = Expr(kind=expr.kind, text=text, name=expr.name, args=args, kwargs=kwargs)
    name = resolve_alias(expr.name)
    if name not in COMMUTATIVE_OPERATORS:
        return node
    operands: list[Expr] = []
    _collect_operands(name, node, operands)
    ordered = sorted(operands, key=render_expression)
    rebuilt = ordered[0]
    for operand in ordered[1:]:
        rebuilt = Expr(
            kind=ExprKind.CALL,
            text=f"{expr.name}({rebuilt.text}, {operand.text})",
            name=expr.name,
            args=(rebuilt, operand),
        )
    return rebuilt


def normalise_expression(expr: Expr) -> Expr:
    """The canonical tree: CR3 (sort + flatten the commutative chains, R4's shift positionally)
    then CR4 (fold literals).

    Folding runs *after* the chain is rebuilt, so a folded literal pair produced by the sort order
    collapses too (``close + 2 + 3`` is ``5 + close``); the result is a fixed point of itself.
    """
    return fold_literals(_normalise_tree(expr))


def render_expression(expr: Expr) -> str:
    """Render one expression under CR1-CR6 and CR8 (the recursive workhorse)."""
    if expr.kind is ExprKind.LITERAL:
        return literal_text(expr.literal) if expr.literal is not None else expr.text.strip()
    if expr.kind is ExprKind.REFERENCE:
        return expr.name
    if expr.kind is ExprKind.COMPARISON:
        return f"{render_expression(expr.args[0])} {expr.op} {render_expression(expr.args[1])}"
    name = resolve_alias(expr.name)
    parts = [render_expression(arg) for arg in expr.args]
    if name == "lag":
        # Reading FR-2 (design doc section 3.2): R4's shift is positional in the canonical form, so
        # ``lag(x, 1)`` and ``lag(x, n=1)`` are one expression -- one canonical text, one hash.
        shift = expr.keyword("n")
        if shift is not None:
            parts.append(render_expression(shift))
    kwargs = [
        f"{key}={_render_keyword(key, value)}"
        for key, value in expr.kwargs
        if not (name == "lag" and key == "n")
    ]
    if name in COMMUTATIVE_OPERATORS:
        parts = sorted(parts)
    if name in ("+", "-", "*", "/"):
        return f"{parts[0]} {name} {parts[1]}"
    if name in ("AND", "OR", "NOT"):
        return f"{name}({', '.join(parts)})"
    ordered = list(parts + kwargs)
    if name in ("rank", "zscore") and not any(key == "universe" for key, _ in expr.kwargs):
        # CR8: a cross-sectional node always carries an explicit universe in the canonical form.
        ordered.append("universe=eligible")
    return f"{name}({', '.join(ordered)})"


def _render_keyword(key: str, value: Expr) -> str:
    """CR5: a window argument carries its resolved unit in completed days."""
    if key in ("days", "n") and value.kind is ExprKind.LITERAL and value.literal is not None:
        if key == "days":
            return f"{literal_text(value.literal)}d"
        return literal_text(value.literal)
    return render_expression(value)


def canonical_expression(expr: Expr) -> str:
    """The canonical string of one expression (CR1-CR6, CR8 applied to the normalised tree)."""
    return render_expression(normalise_expression(expr))


def canonical_lines(unit: ParsedUnit) -> tuple[str, ...]:
    """The canonical lines of a compilation unit (CR7 for a block; one line for a fragment)."""
    if not unit.is_block:
        fragment = unit.expression("fragment")
        if fragment is None:  # pragma: no cover - parse_unit always sets it for a fragment
            raise ValueError("a fragment unit carries no expression")
        return (canonical_expression(fragment),)
    lines: list[str] = []
    for key in BLOCK_KEYS:  # CR7: the fixed canonical order; absent keys are omitted
        line = unit.declaration(key)
        if line is None:
            continue
        if key in EXPRESSION_KEYS:
            expr = unit.expression(key)
            if expr is None:  # pragma: no cover - parse_unit keeps them in step
                raise ValueError(f"block key {key!r} carries no parsed expression")
            lines.append(f"{key}: {canonical_expression(expr)}")
        else:
            lines.append(f"{key}: {line.value_text}")
    return tuple(lines)


def canonical_text(unit: ParsedUnit) -> str:
    """The canonical text: the canonical lines joined with LF, UTF-8, no trailing newline (CR9)."""
    return "\n".join(canonical_lines(unit))


def canonical_hash(text: str) -> str:
    """CR9: ``"sha256:" + sha256(canonical_text)`` over the UTF-8 encoding."""
    return HASH_PREFIX + hashlib.sha256(text.encode("utf-8")).hexdigest()
