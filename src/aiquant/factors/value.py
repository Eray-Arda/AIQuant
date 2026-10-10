"""Value: the accounting leg only, and the E3 refusal of every real-data ratio ([G p.11], D97).

[G p.11] verbatim: "Value | Positive common book equity / December market equity | June formation
using the latest eligible annual fiscal period ending in year y-1; hold July-June." and "Join
December market equity for value only if the security mapping is supported at both dates. ... There
is no honest shortcut from current accounting values to a fully point-in-time historical panel."

Frozen state (D97/U11-4, U11-5; E3; ``calibration_spec.unresolved.historical_market_equity``):
historical market equity is UNRESOLVED, so NO real-data value ratio is ever emitted. This module

* computes the NUMERATOR leg — the latest eligible annual fiscal period ending in ``y - 1`` whose
  ``Total Equity`` is positive ([G p.11] "positive common book equity"; common book equity = the
  general-family ``Total Equity`` used as-is, P11-2, with the treatment disclosed because the
  general balance sheet carries no ``Preferred Equity`` line) — and publishes it as
  numerator-availability evidence;
* refuses the ratio with the frozen wording ``"UNRESOLVED / LIMITED — market equity unavailable
  (E3)"``: :func:`refuse_value_ratio` raises ``VALUE_UNRESOLVED_E3``, and a value record cannot
  even be constructed with a signal;
* never multiplies a close by a share count (the raw venue inputs are not market equity).

Unblocking requires E3 closure, a new controller decision and a new freeze (S6).
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Final, NoReturn

from aiquant.factors.profitability import require_recipe_company
from aiquant.factors.wp11_common import (
    LIMITED_LABEL,
    VALUE_CONCEPTS,
    VALUE_REASON_CODE,
    VALUE_REFUSAL_WORDING,
    VALUE_UNRESOLVED_STATUS,
    ConceptSelection,
    DecisionContext,
    PanelCompany,
    RecipeName,
    RecipeResult,
    RecipeStatus,
    SelectFn,
    SelectionStatus,
    Stage,
    Wp11Error,
    Wp11ErrorCode,
    excluded_result,
    recipe_label,
    select_concept,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "VALUE_REASON_CODE",
    "VALUE_REFUSAL_WORDING",
    "VALUE_UNRESOLVED_STATUS",
    "ValueRefusal",
    "book_equity_result",
    "refuse_value_ratio",
    "value_refusal",
]


@dataclass(frozen=True)
class ValueRefusal:
    """The per-decision refusal line of the value recipe (D97/U11-4/U11-5; E3).

    Published verbatim in the report so the free-data boundary is visible where the number would
    be: status ``UNRESOLVED``, reason ``market_equity_unvalidated``, the frozen wording, the
    LIMITED label and ``ratio_emitted`` always false.
    """

    status: str = VALUE_UNRESOLVED_STATUS
    reason_code: str = VALUE_REASON_CODE
    refusal_wording: str = VALUE_REFUSAL_WORDING
    limited_label: str = LIMITED_LABEL
    ratio_emitted: bool = False
    numerator_leg_only: bool = True
    unblocking: Final = (
        "E3 closure (SEC verification of the share counts plus a reliable shares series), a new "
        "controller decision and a new freeze (S6)"
    )


def value_refusal() -> ValueRefusal:
    """The frozen refusal line; identical at every decision, ratio never emitted."""
    return ValueRefusal()


def refuse_value_ratio(book_equity: Fraction, market_equity: Fraction) -> NoReturn:
    """Refuse to compute the value ratio under E3 (D97/U11-4).

    The two inputs are accepted so that a caller reaching this point is stopped with an explicit
    message rather than a silently plausible number: no ratio is returned, ever, on real data.

    Raises:
        Wp11Error: always, code ``VALUE_UNRESOLVED_E3``.
    """
    raise Wp11Error(
        Wp11ErrorCode.VALUE_UNRESOLVED_E3,
        f"{VALUE_REFUSAL_WORDING}: positive common book equity {book_equity} over a December "
        "market equity of "
        f"{market_equity} is not emitted; market equity is unvalidated (E3; D97/U11-4/U11-5)",
    )


def book_equity_result(
    company: PanelCompany,
    context: DecisionContext,
    *,
    select: SelectFn = select_concept,
) -> RecipeResult:
    """The value NUMERATOR leg of one company: the selected period and its positive book equity.

    The result carries no signal (never a ratio) and is labelled by the recipe. A non-positive
    ``Total Equity`` excludes with ``NON_POSITIVE_BOOK_EQUITY``; an unresolved period carries the
    WP7 W08 detail of its own cascade.
    """
    require_recipe_company(company, RecipeName.VALUE)
    (selection,) = tuple(select(company, concept, context, None) for concept in VALUE_CONCEPTS)
    if selection.status is not SelectionStatus.SELECTED:
        return _exclude(company, selection, context)
    if selection.value is None or selection.period_end is None:  # pragma: no cover
        # unreachable: ConceptSelection guarantees a selected concept carries both
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW,
            f"{company.entity!r}: a selected concept without a value or a period",
        )
    if selection.value <= 0:
        return excluded_result(
            company.entity,
            RecipeName.VALUE,
            reason_code=MissingReason.UNKNOWN,
            detail="NON_POSITIVE_BOOK_EQUITY",
            stage=Stage.FILTER,
            period_end=selection.period_end,
            components=(("total_equity", selection.value),),
            per_concept=(selection,),
        )
    return RecipeResult(
        entity=company.entity,
        recipe=RecipeName.VALUE,
        status=RecipeStatus.SELECTED,
        label=recipe_label(RecipeName.VALUE),
        period_end=selection.period_end,
        signal=None,
        reason_code=None,
        detail=None,
        stage=None,
        missing_concept=None,
        components=(("total_equity", selection.value),),
        per_concept=(selection,),
    )


def _exclude(
    company: PanelCompany, selection: ConceptSelection, context: DecisionContext
) -> RecipeResult:
    """The numerator leg cannot resolve: the WP7 W08 detail of its own cascade (S5.1).

    There is no missing-entry override here: the release carries no blank ``Total Equity`` cell
    (S11.1), and the value leg has a single concept, so the WP7 cascade's detail is the whole
    cause (measured: ``NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR``, ``STALE_OVER_MAX_AGE`` or
    ``NO_VISIBLE_ROWS``).
    """
    if selection.reason_code is None or selection.detail is None:  # pragma: no cover
        # unreachable: an unresolved selection always carries a reason code and a detail
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW,
            f"{company.entity!r}: unresolved selection without a reason ({context.calendar_year})",
        )
    return excluded_result(
        company.entity,
        RecipeName.VALUE,
        reason_code=selection.reason_code,
        detail=selection.detail,
        stage=Stage.SELECTION,
        missing_concept=selection.concept,
        per_concept=(selection,),
    )
