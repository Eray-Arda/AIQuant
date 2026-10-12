"""The C2 refusal envelope, the closed refusal-code list and the missing-value vocabulary.

Fixture ``tests/fixtures/hand/c2/SCHEMA.md`` sections 3 and 5 are the authority: every refusal
carries exactly one code from a closed list, the class string of that table, a machine-readable
detail, the offending sub-expression and the stage it was refused at
(``parse | type_check | limit_check``); no partial compiled object is produced and nothing is
cached. The list is closed -- adding a code is a schema version bump.

**The C5-A4 written-reason extension (19th code).** ``SCALER_NOT_FOLD_SCOPED`` is added to the list
by controller ratification (C5, ``docs/plan_phase0c.md`` section 6 C5; the C5 hand fixture
``tests/fixtures/hand/c5/04_traps.yaml`` T3c): the full-sample-scaler rejection is a hard
``[G p.27]`` requirement ("For a learned scaler, fit only within the permitted training segment and
store its parameters as part of that fold") and the c2 fixture arrays no refusal row for it, so the
trap had no named code. The c2 fixture directory is not edited (fixtures are owned by the
fixture-author and manifest-locked); the addition is recorded in ``specs/c5_design.md`` section 8
and its class string is the mechanism's own wording. The code's site is the compiler's fold check
(``refused_at = limit_check``): what is rejected is a *declaration* on the compiled object's folds,
so the check is compile-time, not fold-behavioural.

Missing values are never zero. A missing value carries either one of the seven [G p.7] reason codes
or one of the two named markers that are **not** missing-data codes (reading R17 / ambiguity
C2-A3): ``not_in_eligible_universe`` is a scope condition and ``division_by_zero`` is invalid output
([G p.27]).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

__all__ = [
    "MISSING_MARKERS",
    "REASON_CODES",
    "DslError",
    "DslRefusalError",
    "MissingMarker",
    "MissingReason",
    "Refusal",
    "RefusalCode",
    "RefusalStage",
    "UncompiledExpressionError",
    "refusal_class",
]


class DslError(Exception):
    """Base class for every failure raised by the DSL sub-package."""


class RefusalCode(StrEnum):
    """The closed refusal-code list (fixture SCHEMA section 5); exactly one per refusal."""

    INVALID_ARITHMETIC_UNIT_MISMATCH = "INVALID_ARITHMETIC_UNIT_MISMATCH"
    NEGATIVE_SHIFT = "NEGATIVE_SHIFT"
    CENTERED_ROLLING_WINDOW = "CENTERED_ROLLING_WINDOW"
    UNRESTRICTED_CODE_EXECUTION = "UNRESTRICTED_CODE_EXECUTION"
    FILESYSTEM_OR_NETWORK_ACCESS = "FILESYSTEM_OR_NETWORK_ACCESS"
    FUTURE_DEPENDENT_JOIN = "FUTURE_DEPENDENT_JOIN"
    EXPRESSION_DEPTH_EXCEEDED = "EXPRESSION_DEPTH_EXCEEDED"
    WINDOW_NOT_ON_GRID = "WINDOW_NOT_ON_GRID"
    TOO_MANY_TUNABLE_PARAMETERS = "TOO_MANY_TUNABLE_PARAMETERS"
    MISSING_CROSS_SECTIONAL_UNIVERSE = "MISSING_CROSS_SECTIONAL_UNIVERSE"
    CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE = "CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE"
    WINDOW_UNIT_NOT_EXPLICIT = "WINDOW_UNIT_NOT_EXPLICIT"
    AVAILABILITY_AFTER_DECISION = "AVAILABILITY_AFTER_DECISION"
    AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION = "AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION"
    TYPE_INCOMPATIBLE_ADDITIVE = "TYPE_INCOMPATIBLE_ADDITIVE"
    TYPE_INCOMPATIBLE_COMPARISON = "TYPE_INCOMPATIBLE_COMPARISON"
    TYPE_SQUARED_UNIT_NOT_IN_SET = "TYPE_SQUARED_UNIT_NOT_IN_SET"
    TYPE_REQUIRES_BOOLEAN_MASK = "TYPE_REQUIRES_BOOLEAN_MASK"
    #: C5-A4: a learned scaler that is not scoped to a fold (the [G p.27] fold obligation).
    SCALER_NOT_FOLD_SCOPED = "SCALER_NOT_FOLD_SCOPED"


class RefusalStage(StrEnum):
    """``refused_at``: which stage of the compiler refused the compilation unit."""

    PARSE = "parse"
    TYPE_CHECK = "type_check"
    LIMIT_CHECK = "limit_check"


#: The class strings of fixture SCHEMA section 5, verbatim (``{code: class}``).
_CLASS_OF: Final[dict[RefusalCode, str]] = {
    RefusalCode.INVALID_ARITHMETIC_UNIT_MISMATCH: "arithmetic between incompatible units",
    RefusalCode.NEGATIVE_SHIFT: "a shift that reads the future",
    RefusalCode.CENTERED_ROLLING_WINDOW: "a window centred on the decision",
    RefusalCode.UNRESTRICTED_CODE_EXECUTION: "host-language constructs",
    RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS: "filesystem or network surfaces",
    RefusalCode.FUTURE_DEPENDENT_JOIN: "a forward / as-of-next join",
    RefusalCode.EXPRESSION_DEPTH_EXCEEDED: "depth > 4",
    RefusalCode.WINDOW_NOT_ON_GRID: "a window off the PD43 grid",
    RefusalCode.TOO_MANY_TUNABLE_PARAMETERS: "more than 2 declared parameters",
    RefusalCode.MISSING_CROSS_SECTIONAL_UNIVERSE: "no universe binding in scope",
    RefusalCode.CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE: (
        "a universe that is not the time-specific eligible set"
    ),
    RefusalCode.WINDOW_UNIT_NOT_EXPLICIT: ("calendar duration would silently become a row count"),
    RefusalCode.AVAILABILITY_AFTER_DECISION: "a field observable only after the decision instant",
    RefusalCode.AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION: (
        "a field observable exactly at the decision instant"
    ),
    RefusalCode.TYPE_INCOMPATIBLE_ADDITIVE: "`+`/`-` across types, or arithmetic on a mask",
    RefusalCode.TYPE_INCOMPATIBLE_COMPARISON: "a comparison across types",
    RefusalCode.TYPE_SQUARED_UNIT_NOT_IN_SET: "`*` of two same-type numerics",
    RefusalCode.TYPE_REQUIRES_BOOLEAN_MASK: "`AND`/`OR`/`NOT` on a non-mask",
    RefusalCode.SCALER_NOT_FOLD_SCOPED: (
        "a learned scaler not fit inside a declared fold's training segment"
    ),
}


def refusal_class(code: RefusalCode) -> str:
    """The fixture's class string for ``code`` (the refusal envelope's ``class`` field)."""
    return _CLASS_OF[code]


@dataclass(frozen=True, slots=True)
class Refusal:
    """The refusal envelope: ``{code, class, detail, node, refused_at}`` (fixture 03)."""

    code: RefusalCode
    detail: str
    node: str
    refused_at: RefusalStage

    @property
    def refusal_class(self) -> str:
        """The human class string of the code (fixture SCHEMA section 5)."""
        return refusal_class(self.code)

    def as_dict(self) -> dict[str, str]:
        """The registry-ready form (``class`` is a reserved word, hence the alias)."""
        return {
            "code": str(self.code),
            "class": self.refusal_class,
            "detail": self.detail,
            "node": self.node,
            "refused_at": str(self.refused_at),
        }


class DslRefusalError(DslError):
    """A compilation unit was refused; :attr:`refusal` carries the envelope."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(
            f"{refusal.code} at {refusal.refused_at}: {refusal.detail} (node {refusal.node!r})"
        )
        self.refusal = refusal


class UncompiledExpressionError(DslError):
    """The evaluator was handed something that is not a compiled object ([G p.27]).

    "The evaluator accepts only this compiled object and the frozen portfolio specification": a raw
    string, a parsed AST (:class:`~aiquant.search.dsl.grammar.Expr`) or any other object is refused
    with the stable :attr:`code`. This is an API-contract code, **not** a DSL refusal code -- the
    closed 18-code list of fixture SCHEMA section 5 governs compilation refusals only.
    """

    code: Final = "UNCOMPILED_EXPRESSION"

    def __init__(self, candidate: object) -> None:
        super().__init__(
            f"{self.code}: the evaluator accepts only a CompiledProgram ([G p.27]), got "
            f"{type(candidate).__name__}; compile the source first"
        )
        self.candidate_type = type(candidate).__name__


class MissingReason(StrEnum):
    """The seven [G p.7] missing-data reason codes (``specs/search_spec.yaml missing_data``)."""

    PRE_LISTING = "pre_listing"
    NO_TRADE = "no_trade"
    OUTAGE = "outage"
    LATE_PUBLICATION = "late_publication"
    SCHEMA_ERROR = "schema_error"
    TERMINATED = "terminated"
    UNKNOWN = "unknown"


class MissingMarker(StrEnum):
    """Markers that are **not** [G p.7] missing-data codes (reading R17; ambiguity C2-A3)."""

    NOT_IN_ELIGIBLE_UNIVERSE = "not_in_eligible_universe"
    DIVISION_BY_ZERO = "division_by_zero"


#: The [G p.7] reason codes, in the spec's order.
REASON_CODES: Final[tuple[str, ...]] = tuple(str(m) for m in MissingReason)
#: The two named markers, in the fixture's order.
MISSING_MARKERS: Final[tuple[str, ...]] = tuple(str(m) for m in MissingMarker)
