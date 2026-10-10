"""Profitability: the OP proxy and the optional gross-profitability benchmark ([G p.11], D97).

[G p.11] verbatim: "Profitability | (Revenue - COGS - SG&A - interest expense) / positive book
equity | Same fiscal period and availability screen. Label OP proxy unless all source definitions
match." and "Gross profitability, optional | (Revenue - COGS) / total assets | Separate benchmark;
never label it the same signal as operating profitability."

Operational readings frozen by D97:

* expenses are normalized to positive amounts before subtraction, ``normalized_expense = -value``
  for Cost of Revenue, SG&A and ``Interest Expense, Net`` (U11-2: the interest line is NET, so a
  net-interest-income year is ADDED by the subtraction);
* the label ``"OP proxy"`` is mandatory on every serialized result (P11-4: no definition-match
  record against French's five-factor reference exists, so the label can never be dropped);
* the concepts of a recipe must resolve to the SAME ``period_end`` (P11-5); a mismatch excludes
  with ``PERIOD_MISMATCH_ACROSS_CONCEPTS``;
* the book-equity denominator must be POSITIVE ([G p.11] "positive book equity"), else
  ``NON_POSITIVE_BOOK_EQUITY``;
* a required input absent at the selected period excludes the company with the missing entry's
  reason and detail (S3.5), never a zero;
* no winsorization, no clipping, no outlier exclusion (P11-12).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from fractions import Fraction
from typing import Final

from aiquant.factors.wp11_common import (
    CONCEPT_COST_OF_REVENUE,
    CONCEPT_INTEREST_EXPENSE_NET,
    CONCEPT_REVENUE,
    CONCEPT_SELLING_GENERAL_ADMINISTRATIVE,
    CONCEPT_TOTAL_ASSETS,
    CONCEPT_TOTAL_EQUITY,
    GP_CONCEPTS,
    GP_NEVER_LABEL,
    OP_CONCEPTS,
    OP_PROXY_LABEL,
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
    concept_failure,
    excluded_result,
    recipe_label,
    select_concept,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "GP_NEVER_LABEL",
    "OP_PROXY_LABEL",
    "common_period_or_exclusion",
    "gross_profitability_from_selections",
    "gross_profitability_result",
    "op_proxy_from_selections",
    "op_proxy_result",
    "op_proxy_signal",
    "require_recipe_company",
    "selections_for",
]

#: The numerator lines in the recipe's order, as the mapping sheet names them (raw vendor values;
#: the normalization ``-value`` is applied by :func:`op_proxy_signal`).
_NUMERATOR_TERMS: Final = (
    ("revenue", CONCEPT_REVENUE),
    ("cost_of_revenue", CONCEPT_COST_OF_REVENUE),
    ("selling_general_administrative", CONCEPT_SELLING_GENERAL_ADMINISTRATIVE),
    ("interest_expense_net", CONCEPT_INTEREST_EXPENSE_NET),
)


def require_recipe_company(company: PanelCompany, recipe: RecipeName) -> None:
    """D59/[G p.9]: the general-industrial recipes refuse a bank or an insurer, never mix them.

    The company stays in the price-only diagnostics and in the WP8 ``N``; the accounting recipe
    must not be run on statement lines whose meaning differs. Callers iterate
    ``CompanyPanel.general``.
    """
    if company.is_financial:
        raise Wp11Error(
            Wp11ErrorCode.FINANCIAL_COMPANY_IN_RECIPE,
            f"{company.entity!r} is flagged {company.exclusion_code} (D59: "
            f"{', '.join(company.financial_basis)}): it is excluded from the "
            f"{recipe.value!r} recipe and counted separately ([G p.9])",
        )


def op_proxy_signal(
    revenue: Fraction, cogs: Fraction, sga: Fraction, interest: Fraction
) -> Fraction:
    """``Revenue + COGS + SG&A + interest`` with the vendor's signed expenses (D97/U11-2).

    The vendor stores expenses negative, so subtracting ``normalized = -value`` is adding the
    signed value: ``revenue - (-cogs) - (-sga) - (-interest)``. A positive ``Interest Expense, Net``
    is net interest income and is therefore ADDED ([G p.11]; U11-2).
    """
    return revenue + cogs + sga + interest


def _exclude_on_missing(
    company: PanelCompany,
    recipe: RecipeName,
    selections: Sequence[ConceptSelection],
) -> RecipeResult | None:
    """S3.5: the first unresolved concept, with the missing-entry detail when one exists.

    The per-concept cascade of ``select_concept`` runs first (WP7 W08); when it fails, the entry in
    ``simfin_statement_missing`` for that concept at the period the OTHER concepts selected decides
    the detail (the vendor's cell was blank, or its row was rejected at build). Both are exclusions
    with a reason code, never a zero.
    """
    resolved = [s for s in selections if s.status is SelectionStatus.SELECTED]
    for selection in selections:
        if selection.status is SelectionStatus.SELECTED:
            continue
        reason_code, detail, stage = concept_failure(company, selection, resolved)
        return excluded_result(
            company.entity,
            recipe,
            reason_code=reason_code,
            detail=detail,
            stage=stage,
            missing_concept=selection.concept,
            period_end=resolved[0].period_end if resolved else None,
            per_concept=tuple(selections),
        )
    return None


def common_period_or_exclusion(
    company: PanelCompany,
    recipe: RecipeName,
    selections: Sequence[ConceptSelection],
) -> tuple[date, dict[str, Fraction]] | RecipeResult:
    """The same-period screen (P11-5), the USD screen (S7) and the selected values.

    Returns either the single common ``period_end`` with the selected values, or the exclusion
    record that stops the recipe (a mismatch is never repaired by mixing periods, and a non-USD
    period is excluded rather than converted, [G p.5]).
    """
    periods = sorted({s.period_end for s in selections if s.period_end is not None})
    if len(periods) != 1:
        return excluded_result(
            company.entity,
            recipe,
            reason_code=MissingReason.UNKNOWN,
            detail="PERIOD_MISMATCH_ACROSS_CONCEPTS",
            stage=Stage.SAME_PERIOD_SCREEN,
            per_concept=tuple(selections),
        )
    for selection in selections:
        if selection.currency != "USD" or selection.units != "USD":
            return excluded_result(
                company.entity,
                recipe,
                reason_code=MissingReason.UNKNOWN,
                detail="NON_USD_CURRENCY",
                stage=Stage.SELECTION,
                missing_concept=selection.concept,
                period_end=periods[0],
                per_concept=tuple(selections),
            )
    values = {
        s.concept: s.value
        for s in selections
        if s.value is not None  # checked by the screen
    }
    return periods[0], values


def selections_for(
    company: PanelCompany,
    context: DecisionContext,
    concepts: Sequence[str],
    *,
    select: SelectFn = select_concept,
) -> tuple[ConceptSelection, ...]:
    """The selection of every concept of a recipe, in the recipe's own order.

    ``select`` is the cascade :func:`aiquant.factors.wp11_common.select_concept` by default; the
    driver passes the FROZEN WP7 join's selections for the primary restated basis.
    """
    return tuple(select(company, concept, context, None) for concept in concepts)


def op_proxy_result(
    company: PanelCompany,
    context: DecisionContext,
    *,
    select: SelectFn = select_concept,
) -> RecipeResult:
    """The OP proxy of one company at ``context`` ([G p.11]; label ``"OP proxy"`` mandatory)."""
    require_recipe_company(company, RecipeName.OP_PROXY)
    return op_proxy_from_selections(
        company, selections_for(company, context, OP_CONCEPTS, select=select), context
    )


def op_proxy_from_selections(
    company: PanelCompany,
    selections: Sequence[ConceptSelection],
    context: DecisionContext,
) -> RecipeResult:
    """The OP proxy of one company from already-resolved concept selections.

    The driver passes the FROZEN WP7 join's selections here (the primary restated basis); tests and
    the labelled publish-basis counterfactual pass the cascade's.
    """
    del context
    require_recipe_company(company, RecipeName.OP_PROXY)
    if tuple(s.concept for s in selections) != OP_CONCEPTS:
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW,
            f"{company.entity!r}: the OP-proxy recipe needs its {len(OP_CONCEPTS)} concepts in "
            "recipe order",
        )
    unresolved = _exclude_on_missing(company, RecipeName.OP_PROXY, selections)
    if unresolved is not None:
        return unresolved
    screen = common_period_or_exclusion(company, RecipeName.OP_PROXY, selections)
    if isinstance(screen, RecipeResult):
        return screen
    period, values = screen
    equity = values[CONCEPT_TOTAL_EQUITY]
    if equity <= 0:
        return excluded_result(
            company.entity,
            RecipeName.OP_PROXY,
            reason_code=MissingReason.UNKNOWN,
            detail="NON_POSITIVE_BOOK_EQUITY",
            stage=Stage.FILTER,
            period_end=period,
            components=(("total_equity", equity),),
            per_concept=tuple(selections),
        )
    numerator = op_proxy_signal(
        values[CONCEPT_REVENUE],
        values[CONCEPT_COST_OF_REVENUE],
        values[CONCEPT_SELLING_GENERAL_ADMINISTRATIVE],
        values[CONCEPT_INTEREST_EXPENSE_NET],
    )
    components = tuple((name, values[concept]) for name, concept in _NUMERATOR_TERMS)
    return RecipeResult(
        entity=company.entity,
        recipe=RecipeName.OP_PROXY,
        status=RecipeStatus.SELECTED,
        label=recipe_label(RecipeName.OP_PROXY),
        period_end=period,
        signal=numerator / equity,
        reason_code=None,
        detail=None,
        stage=None,
        missing_concept=None,
        components=(
            *components,
            ("numerator", numerator),
            ("book_equity", equity),
        ),
        per_concept=tuple(selections),
    )


def gross_profitability_result(
    company: PanelCompany,
    context: DecisionContext,
    *,
    select: SelectFn = select_concept,
) -> RecipeResult:
    """The OPTIONAL benchmark ``(Revenue - COGS) / total assets`` ([G p.11], S4.4).

    A separate benchmark: it is never labelled with the OP-proxy label and never merged or averaged
    with the OP proxy (P11-12 keeps its original value; no winsorization applies). A non-positive
    total-asset value is a data condition reported and counted, never flipped or filtered.
    """
    require_recipe_company(company, RecipeName.GROSS_PROFITABILITY_OPTIONAL)
    return gross_profitability_from_selections(
        company, selections_for(company, context, GP_CONCEPTS, select=select), context
    )


def gross_profitability_from_selections(
    company: PanelCompany,
    selections: Sequence[ConceptSelection],
    context: DecisionContext,
) -> RecipeResult:
    """The optional benchmark from already-resolved selections (see :func:`op_proxy_result`)."""
    del context
    require_recipe_company(company, RecipeName.GROSS_PROFITABILITY_OPTIONAL)
    if tuple(s.concept for s in selections) != GP_CONCEPTS:
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW,
            f"{company.entity!r}: the gross-profitability benchmark needs its concepts in order",
        )
    unresolved = _exclude_on_missing(company, RecipeName.GROSS_PROFITABILITY_OPTIONAL, selections)
    if unresolved is not None:
        return unresolved
    screen = common_period_or_exclusion(
        company, RecipeName.GROSS_PROFITABILITY_OPTIONAL, selections
    )
    if isinstance(screen, RecipeResult):
        return screen
    period, values = screen
    revenue = values[CONCEPT_REVENUE]
    cogs = values[CONCEPT_COST_OF_REVENUE]
    assets = values[CONCEPT_TOTAL_ASSETS]
    numerator = revenue - (-cogs)
    return RecipeResult(
        entity=company.entity,
        recipe=RecipeName.GROSS_PROFITABILITY_OPTIONAL,
        status=RecipeStatus.SELECTED,
        label=recipe_label(RecipeName.GROSS_PROFITABILITY_OPTIONAL),
        period_end=period,
        signal=numerator / assets,
        reason_code=None,
        detail=None,
        stage=None,
        missing_concept=None,
        components=(
            ("revenue", revenue),
            ("cost_of_revenue", cogs),
            ("numerator", numerator),
            ("total_assets", assets),
        ),
        per_concept=tuple(selections),
    )
