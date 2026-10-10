"""Investment: asset growth ``Assets(y-1) / Assets(y-2) - 1``, low growth long ([G p.11], D97).

[G p.11] verbatim: "Investment | Assets_y-1 / Assets_y-2 - 1 | Two eligible annual periods; long low
growth, short high growth." and "For asset growth, verify comparable fiscal durations and stable
currency units. Flag mergers, reorganizations and denominator changes for review. Do not winsorize
a suspicious ratio until its underlying records have been checked."

Frozen readings (D97, S7; ``specs/wp7_conventions.md`` W08/P7):

* both offsets are selected by the WP7 W08 rule against the SAME June decision; offset 1 (the
  formation year ``y - 1``) carries the 18-month staleness rule, offset 2 (``y - 2``) has NO age
  rule (D30);
* the fiscal-duration comparison is REPORT-ONLY (U11-6): the vendor ``period_start`` is nominal on
  every release row, so the two nominal spans and their difference are published and no exclusion
  arises from the comparison itself;
* a pair that includes a TRANSITION entity-year (two annual ``period_end`` values visible in one
  calendar year) is EXCLUDED from asset growth with ``NOT_COMPARABLE_FISCAL_DURATION`` and flagged
  for review (U11-7); the growth it would give is listed for review only and is never emitted;
* a non-USD period is excluded rather than converted (``NON_USD_CURRENCY``);
* no winsorization, no clipping and no outlier threshold: :func:`review_extremes` ranks
  ``|growth|`` for a human, and any future threshold is a preregistered controller decision
  (P11-12, U11-6).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from typing import Final

from aiquant.factors.profitability import require_recipe_company
from aiquant.factors.wp11_common import (
    CONCEPT_TOTAL_ASSETS,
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
    "DIRECTION_RULE",
    "TRANSITION_DETAIL",
    "DurationCheck",
    "ExtremePair",
    "InvestmentDirection",
    "duration_check",
    "investment_direction",
    "investment_result",
    "months_between",
    "non_positive_asset_pairs",
    "review_extremes",
    "transition_entity_years",
]

#: [G p.11] "long low growth, short high growth"; ``calibration_spec.signals.investment_sign``.
DIRECTION_RULE: Final = "long_low_growth_short_high_growth"
#: The one non-numeric detail of a transition exclusion (S7(b)/P11-13; D97/U11-7).
TRANSITION_DETAIL: Final = "NOT_COMPARABLE_FISCAL_DURATION"


@dataclass(frozen=True)
class DurationCheck:
    """The report-only fiscal-duration comparison of one asset-growth pair (U11-6, R3).

    ``duration_months_y1``/``duration_months_y2`` are the nominal calendar spans of the two vendor
    periods (inclusive of the end month, as the fixture's ``months_between``), reported with their
    ``period_start_basis`` labels rather than used as an exclusion rule.
    """

    period_start_y1: date
    period_start_y2: date
    period_start_basis_y1: str
    period_start_basis_y2: str
    duration_months_y1: int
    duration_months_y2: int

    @property
    def durations_comparable(self) -> bool:
        """True when the two nominal spans are equal (the only statement the release supports)."""
        return self.duration_months_y1 == self.duration_months_y2

    @property
    def duration_months_difference(self) -> int:
        """The published difference ``y1 - y2`` (never a tolerance, never a threshold)."""
        return self.duration_months_y1 - self.duration_months_y2


@dataclass(frozen=True)
class ExtremePair:
    """One entry of the review-only ``|growth|`` ranking (P11-12, U11-6).

    ``label`` is ``selected_pair`` or ``excluded_pair_review_only``; the second kind carries the
    transition entity-years that excluded it. The value is published for review, never as a signal.
    """

    entity: str
    label: str
    abs_growth: Fraction
    transition_entity_years: tuple[int, ...] = ()


@dataclass(frozen=True)
class InvestmentDirection:
    """The direction check of a decision: low growth is the long leg ([G p.11])."""

    ascending: tuple[str, ...]
    descending: tuple[str, ...]
    long_candidate_lowest_growth: str | None
    short_candidate_highest_growth: str | None
    rule: str = DIRECTION_RULE


def months_between(start: date, end: date) -> int:
    """Nominal calendar months between two dates, counting a partial month at the end.

    The fixture's own arithmetic (``verify_oracle.months_between``): whole months plus one when the
    end day lies beyond the start day. Used ONLY for the report-only duration table.
    """
    months = (end.year - start.year) * 12 + (end.month - start.month)
    return months + (1 if end.day > start.day else 0)


def transition_entity_years(
    visible_period_ends: list[date] | tuple[date, ...], *, calendar_years: tuple[int, ...]
) -> tuple[int, ...]:
    """The transition years among ``calendar_years`` (D97/U11-7; WP7 U2).

    A transition entity-year is a calendar year in which the company shows MORE THAN ONE annual
    ``period_end`` among the rows usable at the decision (WP7 W08 takes the latest of them; WP11
    then refuses to build asset growth across it).
    """
    out: list[int] = []
    for year in sorted(set(calendar_years)):
        ends = {period_end for period_end in visible_period_ends if period_end.year == year}
        if len(ends) > 1:
            out.append(year)
    return tuple(out)


def duration_check(
    selection_y1: ConceptSelection, selection_y2: ConceptSelection
) -> DurationCheck | None:
    """The report-only duration record of a selected pair (``None`` when a period is unresolved)."""
    if (
        selection_y1.period_end is None
        or selection_y2.period_end is None
        or selection_y1.period_start is None
        or selection_y2.period_start is None
        or selection_y1.period_start_basis is None
        or selection_y2.period_start_basis is None
    ):
        return None
    return DurationCheck(
        period_start_y1=selection_y1.period_start,
        period_start_y2=selection_y2.period_start,
        period_start_basis_y1=selection_y1.period_start_basis,
        period_start_basis_y2=selection_y2.period_start_basis,
        duration_months_y1=months_between(selection_y1.period_start, selection_y1.period_end),
        duration_months_y2=months_between(selection_y2.period_start, selection_y2.period_end),
    )


def investment_result(
    company: PanelCompany,
    context: DecisionContext,
    *,
    transition_years: tuple[int, ...],
    select: SelectFn = select_concept,
) -> RecipeResult:
    """Asset growth of one company at ``context`` ([G p.11]; both offsets eligible by ``d``).

    Args:
        company: a general-industrial company (``CompanyPanel.general``; D59).
        context: the decision; offset 1 reads ``calendar_year`` with the 18-month age rule, offset 2
            reads ``comparison_year`` with none (D30).
        transition_years: the company's transition entity-years at this decision — required, so a
            caller can never forget the U11-7 exclusion.
        select: :func:`aiquant.factors.wp11_common.select_concept` (the cascade) by default; the
            driver passes the FROZEN WP7 join's selections for the primary restated basis.
    """
    require_recipe_company(company, RecipeName.INVESTMENT)
    selection_y1 = select(company, CONCEPT_TOTAL_ASSETS, context, 1)
    if selection_y1.status is not SelectionStatus.SELECTED:
        return _exclusion(company, selection_y1, Stage.SELECTION_OFFSET1)
    if {context.calendar_year, context.comparison_year} & set(transition_years):
        selection_y2 = select(company, CONCEPT_TOTAL_ASSETS, context, 2)
        components: tuple[tuple[str, Fraction], ...] = ()
        if selection_y1.value is not None and selection_y2.value is not None:
            components = (
                ("assets_y_minus_1", selection_y1.value),
                ("assets_y_minus_2", selection_y2.value),
            )
        return excluded_result(
            company.entity,
            RecipeName.INVESTMENT,
            reason_code=MissingReason.UNKNOWN,
            detail=TRANSITION_DETAIL,
            stage=Stage.TRANSITION_ENTITY_YEAR,
            period_end=selection_y1.period_end,
            components=components,
            per_concept=(selection_y1, selection_y2),
            transition_entity_years=transition_years,
            flagged_for_review=True,
        )
    selection_y2 = select(company, CONCEPT_TOTAL_ASSETS, context, 2)
    if selection_y2.status is not SelectionStatus.SELECTED:
        return _exclusion(company, selection_y2, Stage.SELECTION_OFFSET2)
    if selection_y1.value is None or selection_y2.value is None:  # pragma: no cover
        # unreachable: a selected concept always carries its value (ConceptSelection)
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW, f"{company.entity!r}: selected asset without a value"
        )
    if selection_y2.value == 0:
        return excluded_result(
            company.entity,
            RecipeName.INVESTMENT,
            reason_code=MissingReason.UNKNOWN,
            detail="ZERO_ASSET_DENOMINATOR",
            stage=Stage.SELECTION_OFFSET2,
            period_end=selection_y1.period_end,
            components=(
                ("assets_y_minus_1", selection_y1.value),
                ("assets_y_minus_2", selection_y2.value),
            ),
            per_concept=(selection_y1, selection_y2),
        )
    if (
        selection_y1.currency != "USD"
        or selection_y2.currency != "USD"
        or selection_y1.units != "USD"
        or selection_y2.units != "USD"
    ):
        return excluded_result(
            company.entity,
            RecipeName.INVESTMENT,
            reason_code=MissingReason.UNKNOWN,
            detail="NON_USD_CURRENCY",
            stage=Stage.SELECTION_OFFSET2,
            period_end=selection_y1.period_end,
            per_concept=(selection_y1, selection_y2),
        )
    return RecipeResult(
        entity=company.entity,
        recipe=RecipeName.INVESTMENT,
        status=RecipeStatus.SELECTED,
        label=recipe_label(RecipeName.INVESTMENT),
        period_end=selection_y1.period_end,
        signal=selection_y1.value / selection_y2.value - 1,
        reason_code=None,
        detail=None,
        stage=None,
        missing_concept=None,
        components=(
            ("assets_y_minus_1", selection_y1.value),
            ("assets_y_minus_2", selection_y2.value),
        ),
        per_concept=(selection_y1, selection_y2),
    )


def _exclusion(company: PanelCompany, selection: ConceptSelection, stage: Stage) -> RecipeResult:
    """The offset's own WP7 W08 detail; there is no fallback to another fiscal year (D29)."""
    if selection.reason_code is None or selection.detail is None:  # pragma: no cover
        # unreachable: an unresolved selection always carries a reason and a detail
        raise Wp11Error(
            Wp11ErrorCode.INVALID_PANEL_ROW,
            f"{company.entity!r}/{selection.concept!r}: unresolved selection without a reason",
        )
    return excluded_result(
        company.entity,
        RecipeName.INVESTMENT,
        reason_code=selection.reason_code,
        detail=selection.detail,
        stage=stage,
        missing_concept=selection.concept,
        per_concept=(selection,),
    )


def review_extremes(
    results: tuple[RecipeResult, ...] | list[RecipeResult],
) -> tuple[ExtremePair, ...]:
    """The review-only ranking of ``|growth|`` (P11-12/U11-6): no clipping, nothing excluded.

    Selected pairs come first as ``selected_pair``; a transition-excluded pair whose two asset
    values are known is listed as ``excluded_pair_review_only`` with the growth it would have given
    (review only — the exclusion record itself carries no signal). Ordered by decreasing
    ``|growth|``, ties by entity ascending.

    The tie order is a property of the entity NAMES (the release names a company
    ``simfin:<SimFinId>``), so only the magnitudes and the (entity, magnitude, label) content are
    comparable with a fixture that names its companies differently: the hand fixture's derivation
    string asks for "ties broken by entity key ascending" while its encoded list (and its oracle's
    ``reverse=True`` comparator) reverses the key as well.
    """
    pairs: list[tuple[Fraction, str, str, tuple[int, ...]]] = []
    for result in results:
        if result.recipe is not RecipeName.INVESTMENT:
            continue
        years = _transition_years_of(result)
        if result.status is RecipeStatus.SELECTED and result.signal is not None:
            pairs.append((abs(result.signal), result.entity, "selected_pair", years))
        elif result.detail == TRANSITION_DETAIL:
            component = dict(result.components)
            first = component.get("assets_y_minus_1")
            second = component.get("assets_y_minus_2")
            if first is not None and second is not None and second != 0:
                pairs.append(
                    (abs(first / second - 1), result.entity, "excluded_pair_review_only", years)
                )
    pairs.sort(key=lambda item: (-item[0], item[1]))
    return tuple(
        ExtremePair(entity=entity, label=label, abs_growth=growth, transition_entity_years=years)
        for growth, entity, label, years in pairs
    )


def _transition_years_of(result: RecipeResult) -> tuple[int, ...]:
    """The transition years recorded on an exclusion record (empty for a selected pair)."""
    return result.transition_entity_years


def non_positive_asset_pairs(
    results: tuple[RecipeResult, ...] | list[RecipeResult],
) -> tuple[str, ...]:
    """Companies whose comparison-period assets are non-positive (a data condition, S7/R3).

    The mapping sheet: "a non-positive Total Assets value is a data condition reported and counted,
    never flipped". The growth of a negative denominator is computed exactly and counted here;
    exactly-zero denominators are excluded (``ZERO_ASSET_DENOMINATOR``) and appear in the exclusion
    table instead.
    """
    reported: list[str] = []
    for result in results:
        if result.recipe is not RecipeName.INVESTMENT:
            continue
        component = dict(result.components)
        second = component.get("assets_y_minus_2")
        if second is not None and second < 0:
            reported.append(result.entity)
    return tuple(sorted(reported))


def investment_direction(
    results: tuple[RecipeResult, ...] | list[RecipeResult],
) -> InvestmentDirection:
    """The direction check: the lowest growth name is the long candidate ([G p.11]; M08)."""
    selected = [
        (result.signal, result.entity)
        for result in results
        if result.recipe is RecipeName.INVESTMENT
        and result.status is RecipeStatus.SELECTED
        and result.signal is not None
    ]
    ascending = tuple(entity for _, entity in sorted(selected))
    descending = tuple(reversed(ascending))
    return InvestmentDirection(
        ascending=ascending,
        descending=descending,
        long_candidate_lowest_growth=ascending[0] if ascending else None,
        short_candidate_highest_growth=descending[0] if descending else None,
    )
