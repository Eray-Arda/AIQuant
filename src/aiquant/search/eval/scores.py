"""The score stage: the compiled expression's own values, per decision and instrument.

Design: ``specs/c3_design.md`` section 3 (stage 4). The evaluator accepts only the compiled object
(`[G p.27]`; C2's ``accept_for_evaluation``), and the values are produced by C2's exact-rational
reference engine over the panel — the same engine that re-derives the C2 fixture arrays, so an
operator's meaning cannot drift between the compiler's fixtures and the evaluator.

The score is in rank units when the expression is a ``rank`` (C2 R10): ties break by instrument id
ascending (PD5) and a missing operand **skips** the instrument carrying the operand's reason (PD44)
— a missing value is never promoted into a rank. The mask is the second expression of the strategy
block: a name the mask excludes is out of the cross-section for that decision (a *scope* condition,
C2 R17), not a missing observation.

A **declared tunable parameter** (C2 R20: a bare name outside the declared field table) is not a
panel input: every entry point below takes the evaluation's declared parameter table and the engine
reads the symbol's declared value from it ([G p.27]: "The funding cap has to be declared before
evaluation"). The table is validated once, against the symbols the unit reads, in ``evaluate_trial``
(``evaluate._declared_parameters_of``), so a symbol the program reads without a declaration refuses
there rather than arriving here unbound.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from aiquant.search.dsl import (
    ComparableKey,
    ExactRoot,
    Expr,
    ExprKind,
    Missing,
    MissingMarker,
    evaluate_all,
)
from aiquant.search.dsl.library import Value
from aiquant.search.eval.errors import EvaluationInputError
from aiquant.search.eval.features import PanelBuild

__all__ = [
    "DecisionScores",
    "ScoreCell",
    "ScoreRows",
    "auxiliary_rows",
    "check_expression_fields",
    "decision_scores_from_rows",
    "ordering_operand",
    "ranked_cross_section",
    "score_decisions",
    "score_rows",
]

#: The panel column each windowed field's reference engine reads (``library._rolling``; R13):
#: ``past_funding_sum(days=w)`` sums ``funding_rate``, ``volatility(days=w)`` uses ``ret_1d``.
_WINDOWED_FIELD_COLUMNS: Final[Mapping[str, str]] = {
    "past_funding_sum": "funding_rate",
    "volatility": "ret_1d",
}


@dataclass(frozen=True, slots=True)
class ScoreCell:
    """One instrument's cell at one decision: its score, whether it is in, and why not."""

    instrument_id: str
    score: Value
    included: bool
    exclusion: str | None
    order_key: Fraction | ExactRoot | None = None

    @property
    def score_value(self) -> Fraction | None:
        """The score as an exact rational, or ``None`` when it has no rational value.

        A compiled score is a rational, an exact surd (`volatility`/`zscore` outputs), a Boolean (a
        mask) or a missing cell. Only a rational is returned: the surd's rankable value is its
        exact order, carried by the ordering operand (`order_key`) and consumed by
        :func:`ranked_cross_section`; the arithmetic readers of a score stay rational-only, and a
        Boolean has no rank value at all (the mask paths decide inclusion, not this accessor).
        """
        if isinstance(self.score, Fraction):
            return self.score
        return None

    @property
    def ordering_value(self) -> Fraction | ExactRoot | None:
        """The value the cross-section is ordered by (see :func:`ordering_operand`).

        Defaults to the score itself; a ``rank(x, ...)`` score orders by ``x``, so PD5's tie sense
        survives a tie in ``x`` (the rank operator's ascending-position convention assigns the
        smaller instrument id the *lower* rank at a tie, which is the opposite of PD5's ordering
        sense — the fixture's own published orders D6/D8 are the PD5 orders). The ordering operand
        may be an exact surd (``rank(volatility(days=w))``, ``rank(zscore(x))``); ordering is exact
        (:class:`~aiquant.search.dsl.library.ComparableKey`), never arithmetic.
        """
        if self.order_key is not None:
            return self.order_key
        return self.score_value

    @property
    def reason(self) -> str | None:
        """The reason code of an excluded cell (a `[G p.7]` code or a typed marker)."""
        if isinstance(self.score, Missing):
            return str(self.score.reason)
        return self.exclusion


@dataclass(frozen=True, slots=True)
class DecisionScores:
    """Every instrument's score at one decision, plus the included cross-section."""

    decision_iso: str
    day_iso: str
    cells: tuple[ScoreCell, ...]

    def included(self) -> tuple[ScoreCell, ...]:
        """The cells in the cross-section, in instrument-id order (the ranking sorts them)."""
        return tuple(cell for cell in self.cells if cell.included)

    def cell(self, instrument_id: str) -> ScoreCell:
        """One instrument's cell.

        Raises:
            KeyError: the instrument is not in the panel.
        """
        for cell in self.cells:
            if cell.instrument_id == instrument_id:
                return cell
        raise KeyError(instrument_id)


def score_decisions(
    program_score: object,
    build: PanelBuild,
    *,
    mask: object = None,
    decisions: Sequence[str] | None = None,
    parameters: Mapping[str, Fraction] | None = None,
) -> tuple[DecisionScores, ...]:
    """Evaluate the compiled score (and mask) expression over the panel, per decision.

    Args:
        program_score: the compiled program's ``score`` expression (a
            :class:`~aiquant.search.dsl.Expr`, taken from the **compiled** object).
        build: the built panel.
        mask: the compiled program's ``mask`` expression, or ``None`` when the block declares none.
        decisions: the decision days to report (default: every row of the panel).
        parameters: the **declared parameter table** in force (R20; see
            :func:`~aiquant.search.eval.evaluate.evaluate_trial`), or ``None`` when the program
            declares no parameter symbol. A declared symbol reads this table and never the panel.

    Raises:
        EvaluationInputError: a referenced field is not a column of this panel (the evaluator
            provides ``close``, ``eligible``, ``quote_volume``, ``funding_rate`` and ``ret_1d``,
            and evaluates the windowed fields ``past_funding_sum``/``volatility`` from the last
            two); a field it cannot provide refuses rather than borrowing an invented column.
    """
    rows = score_rows(program_score, build, mask=mask, parameters=parameters)
    return decision_scores_from_rows(
        rows.score,
        operand_rows=rows.operand,
        mask_rows=rows.mask,
        build=build,
        decisions=decisions,
    )


@dataclass(frozen=True, slots=True)
class ScoreRows:
    """The raw evaluation arrays of a compiled score (the cacheable artefact)."""

    score: tuple[tuple[Value, ...], ...]
    mask: tuple[tuple[Value, ...], ...] | None
    operand: tuple[tuple[Value, ...], ...] | None


def score_rows(
    program_score: object,
    build: PanelBuild,
    *,
    mask: object = None,
    parameters: Mapping[str, Fraction] | None = None,
) -> ScoreRows:
    """Evaluate the compiled score (and mask) over the panel: the cacheable node arrays.

    ``parameters`` is the declared parameter table (R20): a symbol it binds is the exact value the
    evaluation uses, a field reference never reads it (see
    :func:`~aiquant.search.dsl.library.evaluate_all`).

    Raises:
        EvaluationInputError: a referenced field is not a column of this panel (the evaluator
            provides ``close``, ``eligible``, ``quote_volume``, ``funding_rate`` and ``ret_1d``,
            and evaluates the windowed fields ``past_funding_sum``/``volatility`` from the last
            two); a field it cannot provide refuses rather than borrowing an invented column.
    """
    if not isinstance(program_score, Expr):  # pragma: no cover - the compiler guarantees it
        raise EvaluationInputError("the score must be a compiled expression")
    _check_fields(program_score, build)
    if mask is not None:
        if not isinstance(mask, Expr):  # pragma: no cover - the compiler guarantees the type
            raise EvaluationInputError("the mask must be a compiled expression")
        _check_fields(mask, build)
    operand = ordering_operand(program_score)
    return ScoreRows(
        score=evaluate_all(program_score, build.panel, parameters=parameters),
        mask=evaluate_all(mask, build.panel, parameters=parameters) if mask is not None else None,
        operand=(
            evaluate_all(operand, build.panel, parameters=parameters)
            if operand is not None
            else None
        ),
    )


def auxiliary_rows(
    program_score: object,
    build: PanelBuild,
    *,
    mask: object = None,
    parameters: Mapping[str, Fraction] | None = None,
) -> tuple[tuple[tuple[Value, ...], ...] | None, tuple[tuple[Value, ...], ...] | None]:
    """The mask and ordering-operand arrays of a compiled score (the non-cacheable parts).

    A cache hit serves the **score** node's array; the mask and the ordering operand are different
    nodes and are evaluated on every run, so a hit cannot silently apply another revision's mask.
    A declared parameter symbol in either expression takes its declared value from ``parameters``,
    exactly as it does on the miss path.
    """
    if not isinstance(program_score, Expr):  # pragma: no cover - the compiler guarantees it
        raise EvaluationInputError("the score must be a compiled expression")
    operand = ordering_operand(program_score)
    mask_rows = None
    if mask is not None:
        if not isinstance(mask, Expr):  # pragma: no cover - the compiler guarantees the type
            raise EvaluationInputError("the mask must be a compiled expression")
        _check_fields(mask, build)
        mask_rows = evaluate_all(mask, build.panel, parameters=parameters)
    return mask_rows, (
        evaluate_all(operand, build.panel, parameters=parameters) if operand is not None else None
    )


def decision_scores_from_rows(
    score_array: Sequence[Sequence[Value]],
    *,
    operand_rows: Sequence[Sequence[Value]] | None,
    mask_rows: Sequence[Sequence[Value]] | None,
    build: PanelBuild,
    decisions: Sequence[str] | None = None,
) -> tuple[DecisionScores, ...]:
    """Build the per-decision score records from evaluated arrays (cached or freshly computed)."""
    rows = build.days if decisions is None else tuple(decisions)
    out: list[DecisionScores] = []
    for day_iso in rows:
        try:
            index = build.row_index(day_iso)
        except ValueError as exc:
            raise EvaluationInputError(
                f"{day_iso}: not a row of this panel (its rows are {list(build.days)})"
            ) from exc
        cells: list[ScoreCell] = []
        for asset_index, asset in enumerate(build.assets):
            mask_cell: Value = True if mask_rows is None else mask_rows[index][asset_index]
            score_cell = score_array[index][asset_index]
            included, exclusion = _included(mask_cell, score_cell)
            order_key: Fraction | ExactRoot | None = None
            if operand_rows is not None:
                candidate = operand_rows[index][asset_index]
                order_key = candidate if isinstance(candidate, (Fraction, ExactRoot)) else None
            cells.append(
                ScoreCell(
                    instrument_id=asset,
                    score=score_cell,
                    included=included,
                    exclusion=exclusion,
                    order_key=order_key,
                )
            )
        out.append(
            DecisionScores(
                decision_iso=build.decision_instant(day_iso),
                day_iso=day_iso,
                cells=tuple(cells),
            )
        )
    return tuple(out)


def ordering_operand(program_score: object) -> Expr | None:
    """The operand a ``rank(x, universe=…)`` score induces its ordering by, or ``None``.

    The rank operator's value is a strictly increasing function of ``x`` within one decision, so the
    ordering it induces **is** ``x``'s ordering — and PD5's tie rule ("instrument id ascending")
    applies to that ordering. C2's ``rank`` implementation breaks a tie by instrument id in the
    *ascending position* sense, which assigns the smaller id the lower rank and so inverts PD5's
    sense at a tie; ordering by ``x`` with the PD5 tie-break is the convention the C3 fixture's
    published orders use (its `01_stages.yaml` D6 and the load-bearing D8 tie), and this function is
    the single place that convention lives.

    Raises:
        EvaluationInputError: a ``rank`` node does not carry exactly one positional operand.
    """
    if not isinstance(program_score, Expr) or program_score.kind is not ExprKind.CALL:
        return None
    if program_score.name != "rank":
        return None
    if len(program_score.args) != 1:
        raise EvaluationInputError(
            f"rank takes exactly one operand; the compiled node carries {len(program_score.args)}"
        )
    return program_score.args[0]


def _included(mask_cell: Value, score_cell: Value) -> tuple[bool, str | None]:
    """Whether a cell is in the cross-section, and the reason it is not (a scope or a data fact)."""
    if isinstance(mask_cell, Missing):
        return False, str(mask_cell.reason)
    if mask_cell is False:
        return False, str(MissingMarker.NOT_IN_ELIGIBLE_UNIVERSE)
    if mask_cell is not True:  # pragma: no cover - the compiler types a mask as Boolean
        raise EvaluationInputError(f"a mask cell must be a Boolean, got {mask_cell!r}")
    if isinstance(score_cell, Missing):
        return False, str(score_cell.reason)
    return True, None


def check_expression_fields(expr: object, build: PanelBuild) -> None:
    """Refuse an expression naming a field this panel cannot provide (the serial check, one place).

    The chunked evaluation path validates its expressions **in the parent** before any worker
    starts, so a program naming an absent column refuses with exactly the serial path's
    ``EvaluationInputError`` and message. This is the public name of that check; it changes no
    behaviour and returns nothing.

    Raises:
        EvaluationInputError: a referenced field (or a windowed field's source column) is not a
            column of this panel.
    """
    _check_fields(expr, build)


def _check_fields(expr: object, build: PanelBuild) -> None:
    """Refuse a program naming a field this panel cannot provide (never an invented column).

    A field reference must be a declared column (``ret_1d`` is also always derivable from
    ``close``), and a windowed field's call form must find the column its reference engine reads
    (``past_funding_sum`` -> ``funding_rate``, ``volatility`` -> ``ret_1d``), so a hand-built panel
    missing one refuses with this typing rather than failing inside the engine with a ``KeyError``.
    """
    from aiquant.search.dsl import Expr, ExprKind, field_spec

    assert isinstance(expr, Expr)  # noqa: S101 - the caller checked the type
    declared = {name for name, _ in build.panel.columns}
    derived = {"ret_1d"}
    if (
        expr.kind is ExprKind.REFERENCE
        and field_spec(expr.name) is not None
        and expr.name not in declared
        and expr.name not in derived
    ):
        raise EvaluationInputError(
            f"the compiled program reads the field {expr.name!r}, which this world does not "
            f"declare; the evaluator provides {sorted(declared | derived)} and refuses rather "
            "than inventing a column"
        )
    if expr.kind is ExprKind.CALL:
        column = _WINDOWED_FIELD_COLUMNS.get(expr.name)
        if column is not None and column not in declared and column not in derived:
            raise EvaluationInputError(
                f"the compiled program reads the windowed field {expr.name!r}, whose values come "
                f"from the column {column!r}; this panel does not declare it "
                f"({sorted(declared | derived)}) and the evaluator refuses rather than inventing it"
            )
    for argument in (*expr.args, *(value for _, value in expr.kwargs)):
        if argument.kind is not ExprKind.LITERAL:
            _check_fields(argument, build)


def ranked_cross_section(
    scores: DecisionScores,
) -> tuple[tuple[str, Fraction | ExactRoot], ...]:
    """The cross-section ranked descending by score, ties by instrument id ascending (PD5).

    The ranking is the score ordering and nothing else: the instrument id (its code points) is the
    deterministic PD5 tie-break, so two equal scores can never be resolved by insertion order. The
    ordering value may be an exact surd (a ``rank(volatility(days=w))`` score's operand,
    ``rank(zscore(x))``); :class:`~aiquant.search.dsl.library.ComparableKey` carries the exact
    total order and its negation, so the sort never needs arithmetic on a surd and never builds a
    decimal. A rational cross-section sorts exactly as it always did.
    """
    entries: list[tuple[str, Fraction | ExactRoot]] = []
    for cell in scores.included():
        value = cell.ordering_value
        if value is not None:
            entries.append((cell.instrument_id, value))
    entries.sort(key=lambda entry: (-ComparableKey(entry[1]), entry[0]))
    return tuple(entries)


def available_fields(build: PanelBuild) -> Sequence[str]:
    """The field ids this panel can serve (published so a refusal can name them)."""
    return tuple(name for name, _ in build.panel.columns)
