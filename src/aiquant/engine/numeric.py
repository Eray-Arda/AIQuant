"""Number types of the reference simulator: exact ``Fraction`` and checked 34-digit ``Decimal``.

[G p.7]: "decimals or checked precision for the final ledger". The reference simulator offers two
modes (decision D21):

* ``"exact"``: ``fractions.Fraction``. Every operation of the conventions is ``+ - * /`` of finite
  decimals, so the ledger is exact and there is no rounding step to check.
* ``"decimal34"``: ``decimal`` with ``Context(prec=34, rounding=ROUND_HALF_EVEN, traps=[
  InvalidOperation, DivisionByZero, Overflow])``. Every operation is routed through that context
  and :class:`CheckedDecimal` counts the operations whose result was **Inexact** (digits lost).
  The count is reported in :class:`RunMetadata` ("checked precision"): a run with zero inexact
  operations is exact, and a run with many reports honestly how much rounding it contains. The
  traps turn an invalid operation, a division by zero or an overflow into a loud exception;
  ``Inexact``, ``Rounded`` and ``Underflow`` are not trapped (they are counted or ignored).

``CheckedDecimal`` implements only what the simulator uses. It is typed so that one generic
simulator body serves both modes (``N = TypeVar("N", Fraction, CheckedDecimal)``).
"""

from __future__ import annotations

import decimal
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Context, Decimal
from fractions import Fraction
from typing import Any, Final, Generic, Literal, TypeVar

Precision = Literal["exact", "decimal34"]
PRECISIONS: Final[tuple[str, ...]] = ("exact", "decimal34")
DECIMAL_PRECISION: Final = 34


@dataclass(frozen=True)
class RunMetadata:
    """How a run was computed (the "checked precision" record of [G p.7])."""

    precision: str
    #: ``None`` in exact mode (nothing is rounded).
    decimal_precision: int | None
    rounding: str | None
    #: Number of counted decimal operations; ``None`` in exact mode.
    operations: int | None
    #: Operations whose result lost digits (the Inexact flag); 0 in exact mode by construction.
    inexact_operations: int


class DecimalRun:
    """The shared ``decimal.Context`` and the operation counters of one decimal34 run."""

    __slots__ = ("ctx", "inexact", "operations")

    def __init__(self) -> None:
        self.ctx = Context(
            prec=DECIMAL_PRECISION,
            rounding=decimal.ROUND_HALF_EVEN,
            traps=[decimal.InvalidOperation, decimal.DivisionByZero, decimal.Overflow],
        )
        self.operations = 0
        self.inexact = 0

    def apply(self, fn: Callable[[Any, Any], Decimal], left: Any, right: Any) -> Decimal:
        """Run one context operation; count it, and count it as inexact if digits were lost."""
        ctx = self.ctx
        ctx.clear_flags()
        result = fn(left, right)
        self.operations += 1
        if ctx.flags[decimal.Inexact]:
            self.inexact += 1
        return result


class CheckedDecimal:
    """A ``Decimal`` whose arithmetic runs in the run's context and is counted."""

    __slots__ = ("run", "value")

    def __init__(self, value: Decimal, run: DecimalRun) -> None:
        self.value = value
        self.run = run

    # ---- arithmetic: each result is rounded by the 34-digit context and counted
    def _bin(
        self, fn: Callable[[Any, Any], Decimal], other: CheckedDecimal | int
    ) -> CheckedDecimal:
        right = other.value if isinstance(other, CheckedDecimal) else other
        return CheckedDecimal(self.run.apply(fn, self.value, right), self.run)

    def _rbin(self, fn: Callable[[Any, Any], Decimal], other: int) -> CheckedDecimal:
        return CheckedDecimal(self.run.apply(fn, other, self.value), self.run)

    def __add__(self, other: CheckedDecimal | int) -> CheckedDecimal:
        return self._bin(self.run.ctx.add, other)

    def __radd__(self, other: int) -> CheckedDecimal:
        return self._rbin(self.run.ctx.add, other)

    def __sub__(self, other: CheckedDecimal | int) -> CheckedDecimal:
        return self._bin(self.run.ctx.subtract, other)

    def __rsub__(self, other: int) -> CheckedDecimal:
        return self._rbin(self.run.ctx.subtract, other)

    def __mul__(self, other: CheckedDecimal | int) -> CheckedDecimal:
        return self._bin(self.run.ctx.multiply, other)

    def __rmul__(self, other: int) -> CheckedDecimal:
        return self._rbin(self.run.ctx.multiply, other)

    def __truediv__(self, other: CheckedDecimal | int) -> CheckedDecimal:
        return self._bin(self.run.ctx.divide, other)

    def __rtruediv__(self, other: int) -> CheckedDecimal:
        return self._rbin(self.run.ctx.divide, other)

    def __neg__(self) -> CheckedDecimal:
        return CheckedDecimal(self.value.copy_negate(), self.run)  # sign flip: always exact

    def __abs__(self) -> CheckedDecimal:
        return CheckedDecimal(self.value.copy_abs(), self.run)  # sign drop: always exact

    # ---- comparisons are exact (Decimal comparison never rounds)
    def _value_of(self, other: object) -> Decimal | None:
        if isinstance(other, CheckedDecimal):
            return other.value
        if isinstance(other, int) and not isinstance(other, bool):
            return Decimal(other)
        return None

    def __eq__(self, other: object) -> bool:
        right = self._value_of(other)
        return right is not None and self.value == right

    def __hash__(self) -> int:
        return hash(self.value)

    def __lt__(self, other: CheckedDecimal | int) -> bool:
        return self.value < _decimal_of(other)

    def __le__(self, other: CheckedDecimal | int) -> bool:
        return self.value <= _decimal_of(other)

    def __gt__(self, other: CheckedDecimal | int) -> bool:
        return self.value > _decimal_of(other)

    def __ge__(self, other: CheckedDecimal | int) -> bool:
        return self.value >= _decimal_of(other)

    def __bool__(self) -> bool:
        return self.value != 0

    def __str__(self) -> str:
        return format(self.value, "f")

    def __repr__(self) -> str:
        return f"CheckedDecimal({format(self.value, 'f')})"


def _decimal_of(other: CheckedDecimal | int) -> Decimal:
    return other.value if isinstance(other, CheckedDecimal) else Decimal(other)


N = TypeVar("N", Fraction, CheckedDecimal)


class Arithmetic(ABC, Generic[N]):
    """What the generic simulator needs from a number type."""

    precision: str
    zero: N
    one: N

    @abstractmethod
    def convert(self, value: Fraction) -> N:
        """Convert an exact scenario input (a finite decimal) into this number type."""

    @abstractmethod
    def inexact_count(self) -> int:
        """Inexact operations so far (always 0 in exact mode)."""

    @abstractmethod
    def budget(self, scale: N, inexact_operations: int) -> N:
        """Largest residual that ``inexact_operations`` roundings can explain at ``scale``."""

    @abstractmethod
    def unwrap(self, value: Any) -> Any:
        """Replace this type's numbers inside an event log by plain ``Fraction``/``Decimal``."""

    @abstractmethod
    def metadata(self) -> RunMetadata:
        """The "checked precision" record of the run."""


class ExactArithmetic(Arithmetic[Fraction]):
    """``fractions.Fraction``: exact, no rounding, tolerance 0 everywhere."""

    precision = "exact"

    def __init__(self) -> None:
        self.zero = Fraction(0)
        self.one = Fraction(1)

    def convert(self, value: Fraction) -> Fraction:
        return value

    def inexact_count(self) -> int:
        return 0

    def budget(self, scale: Fraction, inexact_operations: int) -> Fraction:
        del scale, inexact_operations
        return self.zero

    def unwrap(self, value: Any) -> Any:
        return value

    def metadata(self) -> RunMetadata:
        return RunMetadata("exact", None, None, None, 0)


class DecimalArithmetic(Arithmetic[CheckedDecimal]):
    """34-digit decimal arithmetic with a counted Inexact flag (decision D21)."""

    precision = "decimal34"

    def __init__(self) -> None:
        self.run = DecimalRun()
        self.zero = CheckedDecimal(Decimal(0), self.run)
        self.one = CheckedDecimal(Decimal(1), self.run)
        self._cache: dict[Fraction, CheckedDecimal] = {}

    def convert(self, value: Fraction) -> CheckedDecimal:
        cached = self._cache.get(value)
        if cached is None:
            ctx = self.run.ctx
            if value.denominator == 1:
                result = self.run.apply(lambda a, _b: ctx.plus(a), Decimal(value.numerator), 0)
            else:
                result = self.run.apply(
                    ctx.divide, Decimal(value.numerator), Decimal(value.denominator)
                )
            cached = CheckedDecimal(result, self.run)
            self._cache[value] = cached
        return cached

    def inexact_count(self) -> int:
        return self.run.inexact

    def budget(self, scale: CheckedDecimal, inexact_operations: int) -> CheckedDecimal:
        """``inexact_operations`` units in the last place of ``scale`` (0 if nothing was rounded).

        One rounding of a result of magnitude at most ``scale`` is off by at most half a unit in
        the last place (``10**(adjusted(scale) - 33)``); one full unit per inexact operation also
        covers the propagation of that error into the quantities of one session. This is an
        engineering bound, not a [G] number: it only distinguishes rounding noise from an
        accounting error, and it is zero whenever no operation of the session was inexact.
        """
        if inexact_operations == 0 or scale.value == 0:
            return self.zero
        exponent = scale.value.adjusted() - (DECIMAL_PRECISION - 1)
        unit = Decimal((0, (1,), exponent))
        return CheckedDecimal(self.run.ctx.multiply(unit, inexact_operations), self.run)

    def unwrap(self, value: Any) -> Any:
        """Replace every ``CheckedDecimal`` of a node by its bare ``Decimal``, IN PLACE.

        A dict node is rewritten key by key instead of being rebuilt: the event log of a real
        account holds one position entry per asset per close (millions of three-key dicts), so a
        rebuilt copy would double the peak memory of the log and allocate that many short-lived
        dicts. The values are only REPLACED (the key set never changes), which is safe while
        iterating; list and tuple nodes keep their existing copy semantics.
        """
        if isinstance(value, CheckedDecimal):
            return value.value
        if isinstance(value, dict):
            for key in value:
                value[key] = self.unwrap(value[key])
            return value
        if isinstance(value, list | tuple):
            return [self.unwrap(v) for v in value]
        return value

    def metadata(self) -> RunMetadata:
        return RunMetadata(
            "decimal34",
            DECIMAL_PRECISION,
            decimal.ROUND_HALF_EVEN,
            self.run.operations,
            self.run.inexact,
        )


def make_arithmetic(precision: str) -> Arithmetic[Fraction] | Arithmetic[CheckedDecimal]:
    """Return the arithmetic for ``"exact"`` or ``"decimal34"``.

    Raises:
        ValueError: for any other precision name.
    """
    if precision == "exact":
        return ExactArithmetic()
    if precision == "decimal34":
        return DecimalArithmetic()
    raise ValueError(f"precision must be one of {PRECISIONS}, got {precision!r}")
