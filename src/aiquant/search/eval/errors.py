"""The evaluator's typed refusals and their closed code list.

Design: ``specs/c3_design.md`` section 10. The codes are the C3 fixture's own vocabulary
(``tests/fixtures/hand/c3/SCHEMA.md`` and ``01_stages.yaml`` ``refusals``); the registry's
``RefusalCode`` (C1) and the DSL's 18-code list (C2) keep their own meanings and are **not**
extended here — where the evaluator borrows a C2 code it raises that code, it does not redefine it.

Every refusal carries a machine-readable ``code``, a human ``detail`` and the subject it concerns.
A refusal returns no partial result: the caller never receives a series, a packet or a cache entry
from a path that raised.
"""

from __future__ import annotations

from enum import StrEnum

from aiquant.search.dsl import MissingMarker, MissingReason

__all__ = [
    "EvalCode",
    "EvaluationError",
    "EvaluationInputError",
    "MissingObservationError",
    "PortfolioRuleNotFrozenError",
    "StaleFeatureCacheError",
]


class EvalCode(StrEnum):
    """The evaluator's closed refusal-code list (``specs/c3_design.md`` section 10).

    ``UNCOMPILED_EXPRESSION`` and the two availability codes are **not** members: they belong to the
    C2 compiler's API contract and closed refusal list respectively, and the evaluator raises them
    through C2's own types (``UncompiledExpressionError``, a ``Refusal``-carrying error), so one
    vocabulary describes one rule.
    """

    PORTFOLIO_RULE_NOT_FROZEN = "PORTFOLIO_RULE_NOT_FROZEN"
    FEATURE_CACHE_STALE_KEY = "FEATURE_CACHE_STALE_KEY"
    EVALUATION_INPUT_INVALID = "EVALUATION_INPUT_INVALID"
    OBSERVATION_MISSING = "OBSERVATION_MISSING"


class EvaluationError(RuntimeError):
    """A typed evaluator refusal; ``code`` is one of :class:`EvalCode`."""

    def __init__(self, message: str, code: EvalCode) -> None:
        super().__init__(message)
        self.code = code


class EvaluationInputError(EvaluationError):
    """A declared input violates the world's or the request's rules.

    Carries ``EVALUATION_INPUT_INVALID``.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, EvalCode.EVALUATION_INPUT_INVALID)


class PortfolioRuleNotFrozenError(EvaluationError):
    """A portfolio rule that is not the frozen declaration (``PORTFOLIO_RULE_NOT_FROZEN``).

    `[G p.27]`: "The evaluator accepts only this compiled object and the frozen portfolio
    specification." A different rule is refused rather than interpreted, because a prose rationale
    never changes the code path.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, EvalCode.PORTFOLIO_RULE_NOT_FROZEN)


class StaleFeatureCacheError(EvaluationError):
    """A cache key or entry that does not describe the inputs the request declares.

    `[G p.7]`: "Reusing a cache with a changed mask or vendor revision must fail visibly."
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, EvalCode.FEATURE_CACHE_STALE_KEY)


class MissingObservationError(EvaluationError):
    """A required observation is absent; the message names the subject, the instant and the reason.

    `[G p.7]`: missing is never zero. A missing close does not mark a position, a missing fill bar
    stops the trade and a missing funding row is never a zero rate. ``reason`` is C2's own
    vocabulary (``aiquant.search.dsl.MissingReason``/``MissingMarker``), so one fact has one string.
    """

    def __init__(self, message: str, *, reason: MissingReason | MissingMarker) -> None:
        super().__init__(message, EvalCode.OBSERVATION_MISSING)
        self.reason = reason
