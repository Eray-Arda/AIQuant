"""The 0C DSL grammar: tokenizer, AST, recursive-descent parser, block/fragment units.

The language is the closed vocabulary of [G p.27] (fields, operators, comparisons, Boolean
operators) plus the strategy-block keys of the guide's example. There is **no production for
executable code, for a filesystem or network surface, or for a forward join**: names outside the
frozen operator set are classified by the closed :data:`REJECT_SURFACES` table and refused at the
parse stage, so the refusal is a structural property of the grammar rather than a runtime sandbox.

Arithmetic is infix (``+ - * /``), comparisons are infix (``< <= > >= ==``), ``AND``/``OR`` accept
both the infix and the functional form and ``NOT`` is prefix; the fixture's own expressions use
``AND(...)``/``OR(...)``/``NOT(...)``. A minus sign directly attached to a digit is part of the
literal (``-1/10``), exactly as the fixtures write it, and ``/`` is the division operator so that a
literal division is constant-folded by CR4 and ``1/0`` survives to evaluation as invalid output
([G p.27] division-by-zero rule).

A *unit* is either a strategy block (one or more ``key: value`` lines whose keys are the seven
[G p.27] block keys; absent keys are omitted, never defaulted -- CR7) or a bare fragment (a single
expression). The distinction is load-bearing for the ratified reading R11 (a block binds the
time-specific eligible universe; a fragment has no binding).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from typing import Final

from aiquant.search.dsl.errors import (
    DslRefusalError,
    Refusal,
    RefusalCode,
    RefusalStage,
)

__all__ = [
    "BLOCK_KEYS",
    "EXPRESSION_KEYS",
    "FROZEN_OPERATORS",
    "REJECT_SURFACES",
    "Expr",
    "ExprKind",
    "ParsedUnit",
    "SourceLine",
    "Token",
    "TokenKind",
    "parse_expression",
    "parse_unit",
    "referenced_inputs",
    "tokenize",
]

#: The seven strategy-block keys in the canonical order of [G p.27]'s example (CR7).
BLOCK_KEYS: Final[tuple[str, ...]] = (
    "strategy",
    "score",
    "mask",
    "portfolio",
    "gross_limit",
    "decision",
    "execution",
)
#: The two block keys that carry an expression the compiler parses (the others are declarations).
EXPRESSION_KEYS: Final[tuple[str, ...]] = ("score", "mask")
#: The frozen operator set of [G p.27] plus the arithmetic and comparison operators it implies.
FROZEN_OPERATORS: Final[tuple[str, ...]] = (
    "lag",
    "trailing_mean",
    "trailing_sd",
    "delta",
    "rank",
    "zscore",
    "sign",
    "clip",
    "+",
    "-",
    "*",
    "/",
    "<",
    "<=",
    ">",
    ">=",
    "==",
    "AND",
    "OR",
    "NOT",
)
#: Operators whose operands are commutative (CR3 sorts them by canonical string; the C2 fixer
#: landing extends CR3 to ``*`` and flattens associativity for all four -- controller ratification
#: recorded in ``specs/c2_design.md`` section 3.2, [G p.26] "normalize commutative operations where
#: safe"). ``canonical.normalise_expression`` is the single consumer that flattens the chains.
COMMUTATIVE_OPERATORS: Final[tuple[str, ...]] = ("AND", "OR", "+", "*")
#: The five comparison operators ([G p.27] plan section 6 C2).
COMPARISON_OPERATORS: Final[tuple[str, ...]] = ("<", "<=", ">", ">=", "==")
#: The operators that take a rolling window argument (``days=``), plus the windowed fields.
ROLLING_OPERATORS: Final[tuple[str, ...]] = ("delta", "trailing_mean", "trailing_sd")
#: Aliases resolved before canonicalisation (reading R12; CR1) -- the complete table.
OPERATOR_ALIASES: Final[Mapping[str, str]] = {"momentum": "delta"}
#: Keywords that are declarations rather than operands (never graph children; R18/R19).
DECLARATION_KEYWORDS: Final[frozenset[str]] = frozenset(
    {"days", "n", "universe", "center", "centered"}
)
#: Fields that carry their own trailing window argument (readings R13 and 06_availability).
WINDOWED_FIELDS: Final[tuple[str, ...]] = ("past_funding_sum", "volatility")

#: Closed classification of names that denote host-language surfaces. A name here is refused when
#: it is called, before its arguments are parsed, so ``read_csv("/etc/passwd")`` reports the
#: filesystem surface rather than the string literal. Any *other* name outside the frozen operator
#: set, the declared field table and the declared parameters is refused as
#: ``UNRESTRICTED_CODE_EXECUTION`` (the grammar has no production for it).
REJECT_SURFACES: Final[Mapping[str, RefusalCode]] = {
    # code execution
    "eval": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "exec": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "compile": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "import": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "__import__": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "getattr": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "setattr": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "globals": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "locals": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "lambda": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "system": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "popen": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "subprocess": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    "os": RefusalCode.UNRESTRICTED_CODE_EXECUTION,
    # filesystem surfaces
    "read_csv": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "read_parquet": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "read_json": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "read_table": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "open": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "file": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "path": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "pathlib": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "load": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    # network surfaces
    "http_get": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "http_post": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "requests": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "socket": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "urllib": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "urlopen": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "fetch": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    "download": RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS,
    # joins
    "join": RefusalCode.FUTURE_DEPENDENT_JOIN,
    "merge": RefusalCode.FUTURE_DEPENDENT_JOIN,
    "merge_asof": RefusalCode.FUTURE_DEPENDENT_JOIN,
    "asof_join": RefusalCode.FUTURE_DEPENDENT_JOIN,
    "lookup": RefusalCode.FUTURE_DEPENDENT_JOIN,
}
#: Direction markers that make a join surface *not* future-dependent (then it is simply outside
#: the frozen operator set).
_BACKWARD_DIRECTION: Final[frozenset[str]] = frozenset(
    {"backward", "back", "past", "asof_previous"}
)
_DIRECTION_RE: Final = re.compile(r"direction\s*=\s*([A-Za-z_][A-Za-z0-9_]*)")
_BLOCK_LINE_RE: Final = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)[ \t]*:[ \t]*(.*)$")
_IDENT_RE: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_NUMBER_RE: Final = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?$")


def _refuse(code: RefusalCode, detail: str, node: str, stage: RefusalStage) -> DslRefusalError:
    return DslRefusalError(Refusal(code=code, detail=detail, node=node, refused_at=stage))


# --------------------------------------------------------------------------- parse stage
def window_days(expr: Expr, *, keyword: str = "days", node: str = "") -> int:
    """The integer literal of a window/shift argument (the unit must be explicit)."""
    value = expr.keyword(keyword)
    if value is None:
        raise _refuse(
            RefusalCode.WINDOW_UNIT_NOT_EXPLICIT,
            f"{expr.name} needs an explicit {keyword}= window in completed days "
            "(a bare integer does not say whether it means days or observed rows)",
            node,
            RefusalStage.PARSE,
        )
    if value.kind is not ExprKind.LITERAL or value.literal is None:
        raise _refuse(
            RefusalCode.WINDOW_UNIT_NOT_EXPLICIT,
            f"{expr.name} needs a whole number of completed days, got {value.text!r}",
            node,
            RefusalStage.PARSE,
        )
    literal = value.literal
    if literal.denominator != 1:
        raise _refuse(
            RefusalCode.WINDOW_UNIT_NOT_EXPLICIT,
            f"{expr.name}: a window is a whole number of completed days, got {value.text!r}",
            node,
            RefusalStage.PARSE,
        )
    return int(literal)


def _positional(expr: Expr, index: int) -> Expr | None:
    return expr.args[index] if index < len(expr.args) else None


def lag_shift(expr: Expr) -> int:
    """The shift of a ``lag`` node in decisions (R4); the grammar has validated the shape."""
    value = expr.keyword("n") if expr.keyword("n") is not None else _positional(expr, 1)
    if value is None or value.literal is None:  # pragma: no cover - checked by check_structure
        raise ValueError("lag needs an integer shift")
    return int(value.literal)


def check_structure(expr: Expr, *, unit_text: str) -> None:
    """Argument-shape checks of the lag/rolling/windowed nodes (parse stage)."""
    if expr.kind is ExprKind.REFERENCE:
        surface = REJECT_SURFACES.get(expr.name)
        if surface is not None:
            raise _refuse(
                surface,
                f"host-language surface {expr.name!r} is outside the frozen operator set",
                unit_text,
                RefusalStage.PARSE,
            )
        if expr.name in WINDOWED_FIELDS:
            raise _refuse(
                RefusalCode.WINDOW_UNIT_NOT_EXPLICIT,
                f"{expr.name} is a field carrying a trailing window (R13); write "
                f"{expr.name}(days=<n>) so the window is explicit",
                unit_text,
                RefusalStage.PARSE,
            )
        return
    if expr.kind is ExprKind.COMPARISON:
        for child in expr.args:
            check_structure(child, unit_text=unit_text)
        return
    if expr.kind is not ExprKind.CALL:
        return
    surface = REJECT_SURFACES.get(expr.name)
    if surface is not None:
        raise _refuse(
            surface,
            f"host-language surface {expr.name!r} is outside the frozen operator set",
            unit_text,
            RefusalStage.PARSE,
        )
    name = resolve_alias(expr.name)
    if name not in FROZEN_OPERATORS and expr.name not in WINDOWED_FIELDS:
        raise _refuse(
            RefusalCode.UNRESTRICTED_CODE_EXECUTION,
            f"{expr.name!r} is not a frozen operator ([G p.27])",
            unit_text,
            RefusalStage.PARSE,
        )
    for key in expr.keyword_names():
        if key not in DECLARATION_KEYWORDS:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"{expr.name}: unknown argument {key!r}",
                unit_text,
                RefusalStage.PARSE,
            )
    if "center" in expr.keyword_names() or "centered" in expr.keyword_names():
        raise _refuse(
            RefusalCode.CENTERED_ROLLING_WINDOW,
            f"centered rolling window declared on {expr.name}; rolling windows are strictly "
            "trailing ([G p.27])",
            unit_text,
            RefusalStage.PARSE,
        )
    argument_counts = {
        "lag": (1, 2),
        "sign": (1, 1),
        "clip": (3, 3),
        "rank": (1, 1),
        "zscore": (1, 1),
        "AND": (2, 2),
        "OR": (2, 2),
        "NOT": (1, 1),
        "+": (2, 2),
        "-": (2, 2),
        "*": (2, 2),
        "/": (2, 2),
    }
    expected = argument_counts.get(name)
    if expected is not None and not (expected[0] <= len(expr.args) <= expected[1]):
        raise _refuse(
            RefusalCode.UNRESTRICTED_CODE_EXECUTION,
            f"{expr.name} takes {expected[0]} positional argument(s), got {len(expr.args)}",
            unit_text,
            RefusalStage.PARSE,
        )
    if name in ROLLING_OPERATORS:
        if len(expr.args) != 1:
            raise _refuse(
                RefusalCode.WINDOW_UNIT_NOT_EXPLICIT,
                f"{expr.name}: a positional window is not an explicit unit; write days=<n>",
                unit_text,
                RefusalStage.PARSE,
            )
        window_days(expr, node=unit_text)
    if expr.name in WINDOWED_FIELDS:
        window_days(expr, node=unit_text)
    if name == "lag":
        if expr.keyword("n") is not None and _positional(expr, 1) is not None:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                "lag: the shift is declared twice (positional and n=); the canonical form carries "
                "one positional shift (R4)",
                unit_text,
                RefusalStage.PARSE,
            )
        shift = expr.keyword("n") if expr.keyword("n") is not None else _positional(expr, 1)
        if shift is None or shift.kind is not ExprKind.LITERAL or shift.literal is None:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"lag needs a non-negative integer shift, got {shift.text if shift else None!r}",
                unit_text,
                RefusalStage.PARSE,
            )
        if shift.literal.denominator != 1:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"lag needs an integer shift, got {shift.text!r}",
                unit_text,
                RefusalStage.PARSE,
            )
        if shift.literal < 0:
            raise _refuse(
                RefusalCode.NEGATIVE_SHIFT,
                f"lag argument {shift.text} < 0 reads the value at t+1, which is not observable at "
                "the decision instant (R4)",
                unit_text,
                RefusalStage.PARSE,
            )
    if name in ("rank", "zscore"):
        universe = expr.keyword("universe")
        if universe is not None and (universe.kind is not ExprKind.REFERENCE):
            raise _refuse(
                RefusalCode.CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE,
                f"{name}: the universe must be an identifier, got {universe.text!r}",
                unit_text,
                RefusalStage.TYPE_CHECK,
            )
    for child in expr.args:
        check_structure(child, unit_text=unit_text)
    for key, value in expr.kwargs:
        if key in DECLARATION_KEYWORDS:
            continue
        check_structure(value, unit_text=unit_text)


def resolve_alias(name: str) -> str:
    """Resolve a declared operator alias before canonicalisation (CR1; reading R12)."""
    return OPERATOR_ALIASES.get(name, name)


def literal_text(value: Fraction) -> str:
    """The canonical text of a numeric literal (CR4/CR5: constants are resolved)."""
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


class TokenKind(StrEnum):
    """Token kinds produced by :func:`tokenize`."""

    NUMBER = "number"
    IDENT = "identifier"
    STRING = "string"
    PUNCT = "punctuation"
    EOF = "eof"


@dataclass(frozen=True, slots=True)
class Token:
    """One token with its position in the source text."""

    kind: TokenKind
    text: str
    position: int


class ExprKind(StrEnum):
    """AST node kinds."""

    LITERAL = "literal"
    REFERENCE = "reference"
    CALL = "call"
    COMPARISON = "comparison"


@dataclass(frozen=True, slots=True)
class Expr:
    """A parsed expression.

    ``REFERENCE`` is a name that is not yet classified: it resolves to a declared field (CR5 keeps
    the declared id) or to a declared tunable parameter (R20). ``CALL`` covers the frozen operators
    and the arithmetic/Boolean operators named by ``name``; ``COMPARISON`` carries ``op``.
    ``kwargs`` is sorted by argument name (CR2) and holds only the *declaration* arguments
    (``days``, ``n``, ``universe``, ``center``), never operands.
    """

    kind: ExprKind
    text: str
    name: str = ""
    literal: Fraction | None = None
    args: tuple[Expr, ...] = ()
    kwargs: tuple[tuple[str, Expr], ...] = ()
    op: str = ""

    def keyword(self, key: str) -> Expr | None:
        """The value node of the named argument ``key``, or ``None``."""
        for name, value in self.kwargs:
            if name == key:
                return value
        return None

    def keyword_names(self) -> tuple[str, ...]:
        """The named-argument names in canonical (sorted) order."""
        return tuple(name for name, _ in self.kwargs)


_PUNCT: Final[tuple[str, ...]] = (
    "<=",
    ">=",
    "==",
    "<",
    ">",
    "(",
    ")",
    ",",
    "=",
    "+",
    "-",
    "*",
    "/",
)
_WHITESPACE: Final[frozenset[str]] = frozenset(" \t\n\r")
_IDENT_START: Final[frozenset[str]] = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_"
)
_IDENT_BODY: Final[frozenset[str]] = _IDENT_START | frozenset("0123456789")


def tokenize(text: str) -> tuple[Token, ...]:
    """Split ``text`` into tokens.

    Raises:
        DslRefusalError: an unexpected character (``UNRESTRICTED_CODE_EXECUTION``, parse stage; a
            character the grammar has no production for).
    """
    tokens: list[Token] = []
    i = 0
    n = len(text)
    while i < n:
        char = text[i]
        if char in _WHITESPACE:
            i += 1
            continue
        if char == '"':
            end = text.find('"', i + 1)
            if end < 0:
                raise _refuse(
                    RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                    "unterminated string literal",
                    text,
                    RefusalStage.PARSE,
                )
            tokens.append(Token(TokenKind.STRING, text[i + 1 : end], i))
            i = end + 1
            continue
        if char.isdigit() or (
            char == "-" and i + 1 < n and text[i + 1].isdigit() and _minus_is_sign(text, i)
        ):
            j = i + 1 if char == "-" else i
            while j < n and (text[j].isdigit() or text[j] == "."):
                j += 1
            tokens.append(Token(TokenKind.NUMBER, text[i:j], i))
            i = j
            continue
        if char in _IDENT_START:
            j = i
            while j < n and text[j] in _IDENT_BODY:
                j += 1
            tokens.append(Token(TokenKind.IDENT, text[i:j], i))
            i = j
            continue
        for punct in _PUNCT:
            if text.startswith(punct, i):
                tokens.append(Token(TokenKind.PUNCT, punct, i))
                i += len(punct)
                break
        else:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"unexpected character {char!r} (the grammar has no production for it)",
                text,
                RefusalStage.PARSE,
            )
    tokens.append(Token(TokenKind.EOF, "", n))
    return tuple(tokens)


def _minus_is_sign(text: str, position: int) -> bool:
    """``True`` when the ``-`` at ``position`` starts a literal rather than a binary subtraction.

    A minus directly attached to a digit is part of the literal (``-1/10``) only when it does not
    follow an operand (an identifier, a number or a closing parenthesis).
    """
    i = position - 1
    while i >= 0 and text[i] in _WHITESPACE:
        i -= 1
    if i < 0:
        return True
    return text[i] not in _IDENT_BODY and text[i] != ")" and text[i] != "]"


def _parse_number(token: Token, source: str) -> Fraction:
    if not _NUMBER_RE.match(token.text):
        raise _refuse(
            RefusalCode.UNRESTRICTED_CODE_EXECUTION,
            f"malformed numeric literal {token.text!r}",
            source,
            RefusalStage.PARSE,
        )
    return Fraction(token.text)


class _Parser:
    """Recursive-descent parser (precedence: OR < AND < NOT < comparison < +- < */ < primary)."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.tokens = tokenize(source)
        self.index = 0

    # -- token helpers ---------------------------------------------------------------------
    def _peek(self) -> Token:
        return self.tokens[self.index]

    def _next(self) -> Token:
        token = self.tokens[self.index]
        self.index += 1
        return token

    def _accept(self, text: str) -> bool:
        if self._peek().text == text:
            self.index += 1
            return True
        return False

    def _expect(self, text: str) -> None:
        if not self._accept(text):
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"malformed expression: expected {text!r}, got {self._peek().text!r}",
                self.source,
                RefusalStage.PARSE,
            )

    def parse(self) -> Expr:
        """Parse the whole source; trailing tokens are a malformed expression."""
        expr = self._parse_or()
        if self._peek().kind is not TokenKind.EOF:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"malformed expression: trailing token {self._peek().text!r}",
                self.source,
                RefusalStage.PARSE,
            )
        return expr

    # -- productions -----------------------------------------------------------------------
    def _parse_or(self) -> Expr:
        left = self._parse_and()
        while self._accept("OR"):
            right = self._parse_and()
            left = _call("OR", (left, right), self.source)
        return left

    def _parse_and(self) -> Expr:
        left = self._parse_not()
        while self._accept("AND"):
            right = self._parse_not()
            left = _call("AND", (left, right), self.source)
        return left

    def _parse_not(self) -> Expr:
        if self._accept("NOT"):
            inner = self._parse_not()
            return _call("NOT", (inner,), self.source)
        return self._parse_comparison()

    def _parse_comparison(self) -> Expr:
        left = self._parse_additive()
        token = self._peek()
        if token.text in COMPARISON_OPERATORS:
            self.index += 1
            right = self._parse_additive()
            return Expr(
                kind=ExprKind.COMPARISON,
                text=f"{left.text} {token.text} {right.text}",
                args=(left, right),
                op=token.text,
            )
        return left

    def _parse_additive(self) -> Expr:
        left = self._parse_multiplicative()
        while self._peek().text in ("+", "-"):
            op = self._next().text
            right = self._parse_multiplicative()
            left = _call(op, (left, right), self.source)
        return left

    def _parse_multiplicative(self) -> Expr:
        left = self._parse_primary()
        while self._peek().text in ("*", "/"):
            op = self._next().text
            right = self._parse_primary()
            left = _call(op, (left, right), self.source)
        return left

    def _parse_primary(self) -> Expr:
        token = self._next()
        if token.text == "(":
            inner = self._parse_or()
            self._expect(")")
            return inner
        if token.kind is TokenKind.NUMBER:
            literal = _parse_number(token, self.source)
            following = self._peek()
            if (
                following.kind is TokenKind.IDENT
                and following.text == "d"
                and following.position == token.position + len(token.text)
            ):
                # CR5 writes a resolved window unit into the canonical text (`days=30d`); the
                # canonical text is a fixed point of the compiler, so the suffix parses back.
                self.index += 1
            # A literal's canonical text comes from its value (``1.0`` -> ``1``), so two spellings
            # of one constant are one node and the canonical form round-trips exactly.
            return Expr(kind=ExprKind.LITERAL, text=literal_text(literal), literal=literal)
        if token.kind is TokenKind.STRING:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"string literal {token.text!r}: the grammar has no production for a file or URL "
                "surface",
                self.source,
                RefusalStage.PARSE,
            )
        if token.kind is TokenKind.IDENT:
            if self._peek().text == "(":
                return self._parse_call(token)
            return Expr(kind=ExprKind.REFERENCE, text=token.text, name=token.text)
        raise _refuse(
            RefusalCode.UNRESTRICTED_CODE_EXECUTION,
            f"malformed expression: unexpected token {token.text!r}",
            self.source,
            RefusalStage.PARSE,
        )

    def _parse_call(self, name_token: Token) -> Expr:
        name = name_token.text
        self._classify_surface(name)
        self._expect("(")
        args: list[Expr] = []
        kwargs: dict[str, Expr] = {}
        if self._peek().text != ")":
            while True:
                token = self._peek()
                if token.kind is TokenKind.IDENT and self.tokens[self.index + 1].text == "=":
                    key = self._next().text
                    self._next()  # '='
                    if key in kwargs:
                        raise _refuse(
                            RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                            f"duplicate argument {key!r}",
                            self.source,
                            RefusalStage.PARSE,
                        )
                    kwargs[key] = self._parse_or()
                else:
                    args.append(self._parse_or())
                if not self._accept(","):
                    break
        self._expect(")")
        return Expr(
            kind=ExprKind.CALL,
            text=self.source[name_token.position : self.tokens[self.index - 1].position + 1],
            name=name,
            args=tuple(args),
            kwargs=tuple(sorted(kwargs.items())),
        )

    def _classify_surface(self, name: str) -> None:
        """Refuse a closed host-language surface before its arguments are parsed."""
        code = REJECT_SURFACES.get(name)
        if code is None:
            return
        detail = f"host-language surface {name}(...) is outside the frozen operator set"
        if code is RefusalCode.FUTURE_DEPENDENT_JOIN:
            match = _DIRECTION_RE.search(self.source)
            direction = match.group(1) if match else "unspecified"
            if direction in _BACKWARD_DIRECTION:
                raise _refuse(
                    RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                    f"a backward join (direction={direction}) is not in the frozen operator set; "
                    "trailing features are expressed with lag/rolling operators",
                    self.source,
                    RefusalStage.PARSE,
                )
            detail = f"forward / as-of-next join: direction={direction}"
        else:
            detail = f"{detail} ({code})"
        raise _refuse(code, detail, self.source, RefusalStage.PARSE)


def _call(name: str, args: tuple[Expr, ...], source: str) -> Expr:
    """Build an operator call node whose ``text`` is the operator applied to its operands."""
    rendered = ", ".join(arg.text for arg in args)
    return Expr(kind=ExprKind.CALL, text=f"{name}({rendered})", name=name, args=args)


def parse_expression(source: str) -> Expr:
    """Parse one expression.

    Raises:
        DslRefusalError: a parse-stage refusal (see :mod:`aiquant.search.dsl.grammar`).
    """
    if not source.strip():
        raise _refuse(
            RefusalCode.UNRESTRICTED_CODE_EXECUTION,
            "empty expression",
            source,
            RefusalStage.PARSE,
        )
    text = source.strip()
    expr = _Parser(text).parse()
    check_structure(expr, unit_text=text)
    return expr


@dataclass(frozen=True, slots=True)
class SourceLine:
    """One ``key: value`` line of a strategy block, in source order."""

    key: str
    value_text: str


@dataclass(frozen=True, slots=True)
class ParsedUnit:
    """A compilation unit: a strategy block or a bare fragment."""

    text: str
    is_block: bool
    declared: tuple[SourceLine, ...]
    expressions: tuple[tuple[str, Expr], ...]

    def expression(self, key: str) -> Expr | None:
        """The parsed expression for a block key (``score``/``mask``), or ``None``."""
        for name, expr in self.expressions:
            if name == key:
                return expr
        return None

    def expressions_in_order(self) -> tuple[Expr, ...]:
        """Every parsed expression, in the canonical block-key order (CR7)."""
        return tuple(expr for _, expr in self.expressions)

    def declaration(self, key: str) -> SourceLine | None:
        """The declared line for a block key, or ``None`` when absent (never defaulted)."""
        for line in self.declared:
            if line.key == key:
                return line
        return None


def parse_unit(text: str) -> ParsedUnit:
    """Parse a compilation unit: a strategy block or a bare expression fragment.

    Raises:
        DslRefusalError: a parse-stage refusal. An unknown block key, a duplicate key, a multi-line
            fragment and an empty unit are malformed units (``UNRESTRICTED_CODE_EXECUTION``, parse
            stage; see the design doc's ES-5).
    """
    lines = [line for line in (raw.rstrip() for raw in text.split("\n")) if line.strip()]
    if not lines:
        raise _refuse(
            RefusalCode.UNRESTRICTED_CODE_EXECUTION,
            "empty compilation unit",
            text,
            RefusalStage.PARSE,
        )
    matched: list[tuple[str, str]] = []
    is_block = False
    for line in lines:
        match = _BLOCK_LINE_RE.match(line.strip())
        if match is None:
            matched.append(("", line.strip()))
            continue
        key, value = match.group(1), match.group(2).strip()
        if key in BLOCK_KEYS:
            is_block = True
        matched.append((key, value))
    if not is_block:
        if len(matched) != 1:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"a fragment must be a single expression, got {len(matched)} lines",
                text,
                RefusalStage.PARSE,
            )
        key, value = matched[0]
        if key:
            # ``<ident>: <value>`` with a key outside the closed seven is a malformed unit, never a
            # fragment of its value.
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"unknown block key {key!r}; the closed key set is {list(BLOCK_KEYS)}",
                text,
                RefusalStage.PARSE,
            )
        expr = parse_expression(value)
        return ParsedUnit(text=text, is_block=False, declared=(), expressions=(("fragment", expr),))
    declared: list[SourceLine] = []
    expressions: list[tuple[str, Expr]] = []
    seen: set[str] = set()
    for key, value in matched:
        if key not in BLOCK_KEYS:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"unknown block key {key!r}; the closed key set is {list(BLOCK_KEYS)}",
                text,
                RefusalStage.PARSE,
            )
        if key in seen:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"duplicate block key {key!r}",
                text,
                RefusalStage.PARSE,
            )
        seen.add(key)
        if not value:
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"block key {key!r} carries no value",
                text,
                RefusalStage.PARSE,
            )
        declared.append(SourceLine(key=key, value_text=value))
        if key in EXPRESSION_KEYS:
            expressions.append((key, parse_expression(value)))
        else:
            _check_declaration(key, value, text)
    ordered = sorted(expressions, key=lambda item: BLOCK_KEYS.index(item[0]))
    return ParsedUnit(
        text=text, is_block=True, declared=tuple(declared), expressions=tuple(ordered)
    )


def _check_declaration(key: str, value: str, text: str) -> None:
    """A non-expression block value is a declaration, not an expression (CR7)."""
    if key == "gross_limit":
        if not _NUMBER_RE.match(value):
            raise _refuse(
                RefusalCode.UNRESTRICTED_CODE_EXECUTION,
                f"gross_limit must be a decimal literal, got {value!r}",
                text,
                RefusalStage.PARSE,
            )
        return
    if not _IDENT_RE.match(value):
        raise _refuse(
            RefusalCode.UNRESTRICTED_CODE_EXECUTION,
            f"{key} must be a declared identifier, got {value!r}",
            text,
            RefusalStage.PARSE,
        )


# --------------------------------------------------------------------------- inputs read
def referenced_inputs(source: str) -> tuple[str, ...]:
    """Every input identifier a compilation unit references, in source order, deduplicated.

    The **parse stage only**: this touches neither the typed layer, nor the limits, nor the
    evaluator, so it never judges what an expression means - it reports what it *reads*. The names
    returned are the unit's input references:

    * a field reference (``close``, ``eligible``, ...), including a declared windowed field's
      ``name(days=..)`` call form (``past_funding_sum``, ``volatility``; R13);
    * a declared parameter symbol (R20): a name outside the field table is, by the design's own
      rule, a declared tunable parameter, and it is part of what the unit reads.

    Nothing else is an input. A block key and its declared value (the strategy name, portfolio,
    gross_limit, decision, execution) is a *declaration*, never a reference (CR7); a window
    argument's keyword (``days``, ``n``, ``universe``) is a declaration too, while its value is
    collected when it is itself a reference (``universe=eligible``); and an operator call's name
    (``rank``, ``lag``, ``+``, ``AND``, ...) is the grammar's own vocabulary, not an input -
    :func:`parse_unit` has already refused any call outside the frozen operator set ([G p.27]).

    Raises:
        DslRefusalError: the unit does not parse; the parse-stage refusals of :func:`parse_unit`.
    """
    found: list[str] = []
    for _, expr in parse_unit(source).expressions:
        _collect_input_references(expr, found)
    return tuple(found)


def _collect_input_references(expr: Expr, found: list[str]) -> None:
    """Collect one expression's input references into ``found`` (source order, deduplicated)."""
    if expr.kind is ExprKind.REFERENCE:
        if expr.name not in found:
            found.append(expr.name)
        return
    if expr.kind is ExprKind.CALL and expr.name in WINDOWED_FIELDS and expr.name not in found:
        found.append(expr.name)
        # its days= argument is a declaration keyword; the walk below adds nothing for it
    for child in expr.args:
        _collect_input_references(child, found)
    for _, value in expr.kwargs:
        _collect_input_references(value, found)
