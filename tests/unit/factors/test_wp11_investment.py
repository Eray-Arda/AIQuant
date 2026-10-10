"""WP11 investment: asset growth, the duration table and the transition exclusion (D97/S7).

Pins the two offsets (offset 1 with the 18-month rule, offset 2 with none), the transition
entity-year exclusion with its review flag and its not-emitted growth, the zero-denominator and
non-USD exclusions, the direction rule and the review-only extreme ranking.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType

import pytest

from aiquant.factors.investment import (
    DIRECTION_RULE,
    TRANSITION_DETAIL,
    DurationCheck,
    duration_check,
    investment_direction,
    investment_result,
    months_between,
    non_positive_asset_pairs,
    review_extremes,
    transition_entity_years,
)
from aiquant.factors.wp11_common import (
    CONCEPT_TOTAL_ASSETS,
    LIMITED_LABEL,
    RecipeName,
    RecipeResult,
    RecipeStatus,
    Stage,
    Wp11Error,
    Wp11ErrorCode,
    recipe_label,
)

ENTITY = "simfin:1"


def _load_world() -> ModuleType:
    path = Path(__file__).with_name("wp11_world.py")
    spec = importlib.util.spec_from_file_location("wp11_world", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["wp11_world"] = module
    spec.loader.exec_module(module)
    return module


world = _load_world()
CONTEXT = world.world_context("2025-06-30T20:00:00Z")
#: The fixture's D1 shape: y = 2024, so the formation year is 2023 and the comparison year 2022.
CONTEXT_2024 = world.world_context("2024-06-28T20:00:00Z")


def pair_company(
    assets_y1: int,
    assets_y2: int,
    *,
    y1_period: str = "2024-12-31",
    y2_period: str = "2023-12-31",
    y1_available: str = "2025-03-04T21:00:00Z",
    y2_available: str = "2024-03-04T21:00:00Z",
    currency: str = "USD",
    units: str = "USD",
):
    return world.company(
        ENTITY,
        [
            world.panel_row(ENTITY, CONCEPT_TOTAL_ASSETS, y1_period, assets_y1, y1_available),
            world.panel_row(
                ENTITY,
                CONCEPT_TOTAL_ASSETS,
                y2_period,
                assets_y2,
                y2_available,
                currency=currency,
                units=units,
            ),
        ],
    )


def test_two_eligible_periods_and_the_growth_signal() -> None:
    result = investment_result(pair_company(1200, 1000), CONTEXT, transition_years=())
    assert result.status is RecipeStatus.SELECTED
    assert result.signal == Fraction(1, 5)
    assert result.label == recipe_label(RecipeName.INVESTMENT) == "investment"
    assert result.limited_label == LIMITED_LABEL
    assert result.period_end == date(2024, 12, 31)
    assert result.component_map == {
        "assets_y_minus_1": Fraction(1200),
        "assets_y_minus_2": Fraction(1000),
    }
    check = duration_check(result.per_concept[0], result.per_concept[1])
    assert isinstance(check, DurationCheck)
    assert check.duration_months_y1 == check.duration_months_y2 == 12
    assert check.durations_comparable is True
    assert check.duration_months_difference == 0


def test_months_between_counts_a_partial_month() -> None:
    assert months_between(date(2023, 4, 1), date(2023, 12, 31)) == 9
    assert months_between(date(2023, 1, 31), date(2024, 1, 31)) == 12


def test_transition_entity_years_detects_two_periods_in_one_year() -> None:
    ends = [date(2023, 3, 31), date(2023, 12, 31), date(2024, 12, 31)]
    assert transition_entity_years(ends, calendar_years=(2023, 2024)) == (2023,)
    assert transition_entity_years(ends, calendar_years=(2024,)) == ()
    assert transition_entity_years([], calendar_years=(2023,)) == ()


def test_transition_pair_is_excluded_and_flagged() -> None:
    company = pair_company(
        1100,
        900,
        y1_period="2023-12-31",
        y2_period="2022-03-31",
        y1_available="2024-03-04T21:00:00Z",
    )
    result = investment_result(company, CONTEXT_2024, transition_years=(2023,))
    assert result.status is RecipeStatus.EXCLUDED
    assert result.detail == TRANSITION_DETAIL == "NOT_COMPARABLE_FISCAL_DURATION"
    assert result.stage is Stage.TRANSITION_ENTITY_YEAR
    assert result.signal is None
    assert result.flagged_for_review is True
    assert result.transition_entity_years == (2023,)
    assert "would_be_growth" not in result.component_map


def test_transition_pair_without_a_comparison_period() -> None:
    company = world.company(
        ENTITY,
        [world.panel_row(ENTITY, CONCEPT_TOTAL_ASSETS, "2024-12-31", 1100, "2025-03-04T21:00:00Z")],
    )
    result = investment_result(company, CONTEXT, transition_years=(2024,))
    assert result.detail == TRANSITION_DETAIL
    assert result.component_map == {}


def test_offset_one_failure_is_a_selection_offset1_exclusion() -> None:
    result = investment_result(world.company(ENTITY, []), CONTEXT, transition_years=())
    assert result.stage is Stage.SELECTION_OFFSET1
    assert result.detail == "NO_VISIBLE_ROWS"
    assert result.missing_concept == CONCEPT_TOTAL_ASSETS


def test_offset_two_failure_is_a_selection_offset2_exclusion() -> None:
    company = world.company(
        ENTITY,
        [world.panel_row(ENTITY, CONCEPT_TOTAL_ASSETS, "2024-12-31", 1100, "2025-03-04T21:00:00Z")],
    )
    result = investment_result(company, CONTEXT, transition_years=())
    assert result.stage is Stage.SELECTION_OFFSET2
    assert result.detail == "NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR"


def test_a_zero_comparison_period_is_excluded_never_a_number() -> None:
    result = investment_result(pair_company(1200, 0), CONTEXT, transition_years=())
    assert result.status is RecipeStatus.EXCLUDED
    assert result.detail == "ZERO_ASSET_DENOMINATOR"
    assert result.stage is Stage.SELECTION_OFFSET2
    assert result.component_map["assets_y_minus_2"] == 0


def test_a_non_usd_period_is_excluded_not_converted() -> None:
    result = investment_result(
        pair_company(1200, 1000, currency="EUR", units="EUR"), CONTEXT, transition_years=()
    )
    assert result.detail == "NON_USD_CURRENCY"
    assert result.signal is None


def test_financial_companies_are_refused() -> None:
    bank = world.company(
        ENTITY, [], financial_class="bank", financial_basis=("industry_id:104002",)
    )
    with pytest.raises(Wp11Error) as excinfo:
        investment_result(bank, CONTEXT, transition_years=())
    assert excinfo.value.code is Wp11ErrorCode.FINANCIAL_COMPANY_IN_RECIPE


def test_review_extremes_is_report_only_and_carries_the_transition_pair() -> None:
    results = (
        investment_result(pair_company(1400, 800), CONTEXT, transition_years=()),
        investment_result(pair_company(1200, 1000), CONTEXT, transition_years=()),
        investment_result(
            pair_company(
                1100,
                900,
                y1_period="2023-12-31",
                y2_period="2022-03-31",
                y1_available="2024-03-04T21:00:00Z",
            ),
            CONTEXT_2024,
            transition_years=(2023,),
        ),
    )
    extremes = review_extremes(results)
    assert [(entry.label, entry.abs_growth) for entry in extremes] == [
        ("selected_pair", Fraction(3, 4)),
        ("excluded_pair_review_only", Fraction(2, 9)),
        ("selected_pair", Fraction(1, 5)),
    ]
    assert extremes[1].transition_entity_years == (2023,)
    assert all(entry.entity == ENTITY for entry in extremes)


def test_review_extremes_orders_ties_by_entity_ascending() -> None:
    """The documented rule: decreasing |growth|, ties by entity ascending (see the docstring)."""
    first = investment_result(pair_company(1200, 1000), CONTEXT, transition_years=())
    second = investment_result(
        world.company(
            "simfin:0",
            [
                world.panel_row(
                    "simfin:0", CONCEPT_TOTAL_ASSETS, "2024-12-31", 1200, "2025-03-04T21:00:00Z"
                ),
                world.panel_row(
                    "simfin:0", CONCEPT_TOTAL_ASSETS, "2023-12-31", 1000, "2024-03-04T21:00:00Z"
                ),
            ],
        ),
        CONTEXT,
        transition_years=(),
    )
    extremes = review_extremes([first, second])
    assert [entry.entity for entry in extremes] == ["simfin:0", ENTITY]
    assert [entry.abs_growth for entry in extremes] == [Fraction(1, 5), Fraction(1, 5)]


def test_review_extremes_skips_a_pair_without_values_and_ignores_other_recipes() -> None:
    without_pair = investment_result(
        world.company(
            ENTITY,
            [
                world.panel_row(
                    ENTITY, CONCEPT_TOTAL_ASSETS, "2024-12-31", 1100, "2025-03-04T21:00:00Z"
                )
            ],
        ),
        CONTEXT,
        transition_years=(2023,),
    )
    assert without_pair.detail == TRANSITION_DETAIL
    assert review_extremes([without_pair]) == ()
    other = RecipeResult(
        entity=ENTITY,
        recipe=RecipeName.VALUE,
        status=RecipeStatus.SELECTED,
        label=None,
        period_end=date(2024, 12, 31),
        signal=None,
        reason_code=None,
        detail=None,
        stage=None,
        missing_concept=None,
    )
    assert review_extremes([other, without_pair]) == ()


def test_direction_check_reports_the_frozen_rule() -> None:
    results = (
        investment_result(pair_company(1400, 800), CONTEXT, transition_years=()),
        investment_result(pair_company(1200, 1000), CONTEXT, transition_years=()),
    )
    direction = investment_direction(results)
    assert direction.rule == DIRECTION_RULE == "long_low_growth_short_high_growth"
    assert direction.ascending == (ENTITY, ENTITY)
    assert direction.descending == (ENTITY, ENTITY)
    assert direction.long_candidate_lowest_growth == ENTITY
    assert direction.short_candidate_highest_growth == ENTITY
    empty = investment_direction([])
    assert empty.ascending == ()
    assert empty.long_candidate_lowest_growth is None


def test_non_positive_asset_pairs_are_reported() -> None:
    negative = investment_result(pair_company(1200, -1000), CONTEXT, transition_years=())
    assert non_positive_asset_pairs([negative]) == (ENTITY,)
    assert negative.status is RecipeStatus.SELECTED
    assert negative.signal == Fraction(1200, -1000) - 1
    assert (
        non_positive_asset_pairs(
            [investment_result(pair_company(1200, 1000), CONTEXT, transition_years=())]
        )
        == ()
    )


def test_duration_check_needs_both_selected_periods() -> None:
    result = investment_result(pair_company(1200, 1000), CONTEXT, transition_years=())
    assert duration_check(result.per_concept[0], result.per_concept[1]) is not None
    missing = investment_result(world.company(ENTITY, []), CONTEXT, transition_years=())
    assert duration_check(missing.per_concept[0], missing.per_concept[0]) is None


def test_non_positive_asset_pairs_ignores_other_recipes() -> None:
    value_result = RecipeResult(
        entity=ENTITY,
        recipe=RecipeName.VALUE,
        status=RecipeStatus.EXCLUDED,
        label=None,
        period_end=None,
        signal=None,
        reason_code=__import__(
            "aiquant.storage.reasons", fromlist=["MissingReason"]
        ).MissingReason.UNKNOWN,
        detail="NON_POSITIVE_BOOK_EQUITY",
        stage=Stage.FILTER,
        missing_concept=None,
    )
    negative = investment_result(pair_company(1200, -1000), CONTEXT, transition_years=())
    assert non_positive_asset_pairs([value_result, negative]) == (ENTITY,)
