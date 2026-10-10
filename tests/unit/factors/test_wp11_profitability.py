"""WP11 profitability: the OP proxy and the optional gross-profitability benchmark (D97).

The rejection paths of ``aiquant.factors.profitability`` are exercised on small synthetic worlds:
the mandatory label, the ``-value`` normalization, the missing-input exclusion (with and without a
``simfin_statement_missing`` entry), the same-period screen, the non-USD screen, the positive
book-equity filter and the separate GP benchmark.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType

import pytest

from aiquant.factors.profitability import (
    GP_NEVER_LABEL,
    OP_PROXY_LABEL,
    common_period_or_exclusion,
    gross_profitability_result,
    op_proxy_result,
    op_proxy_signal,
    require_recipe_company,
    selections_for,
)
from aiquant.factors.wp11_common import (
    CONCEPT_COST_OF_REVENUE,
    CONCEPT_INTEREST_EXPENSE_NET,
    CONCEPT_REVENUE,
    CONCEPT_SELLING_GENERAL_ADMINISTRATIVE,
    CONCEPT_TOTAL_ASSETS,
    CONCEPT_TOTAL_EQUITY,
    GP_CONCEPTS,
    LIMITED_LABEL,
    MISSING_DETAIL_VENDOR_BLANK,
    OP_CONCEPTS,
    MissingCell,
    RecipeName,
    RecipeResult,
    Stage,
    Wp11Error,
    Wp11ErrorCode,
)
from aiquant.storage.reasons import MissingReason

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


def annual(
    concept: str, value: int, *, available_at: str = "2025-02-11T21:00:00Z", **kwargs: object
):
    return world.panel_row(ENTITY, concept, "2024-12-31", value, available_at, **kwargs)


def clean_company(
    *,
    revenue: int = 1000,
    cogs: int = -600,
    sga: int = -150,
    interest: int = -50,
    equity: int = 800,
    assets: int = 1600,
    **kwargs: object,
):
    rows = [
        annual(CONCEPT_REVENUE, revenue),
        annual(CONCEPT_COST_OF_REVENUE, cogs),
        annual(CONCEPT_SELLING_GENERAL_ADMINISTRATIVE, sga),
        annual(CONCEPT_INTEREST_EXPENSE_NET, interest),
        annual(CONCEPT_TOTAL_EQUITY, equity),
        annual(CONCEPT_TOTAL_ASSETS, assets),
    ]
    del kwargs
    return world.company(ENTITY, rows)


def test_op_proxy_signal_identity() -> None:
    assert op_proxy_signal(Fraction(1000), Fraction(-600), Fraction(-150), Fraction(-50)) == 200
    # a positive net interest line is ADDED by the subtraction (U11-2)
    assert op_proxy_signal(Fraction(500), Fraction(-300), Fraction(-100), Fraction(20)) == 120


def test_op_proxy_selected_record() -> None:
    result = op_proxy_result(clean_company(), CONTEXT)
    assert result.status.value == "selected"
    assert result.signal == Fraction(1, 4)
    assert result.label == OP_PROXY_LABEL
    assert result.limited_label == LIMITED_LABEL
    assert result.period_end == date(2024, 12, 31)
    components = result.component_map
    assert components["numerator"] == 200
    assert components["book_equity"] == 800
    assert len(result.per_concept) == len(OP_CONCEPTS)
    assert [selection.concept for selection in result.per_concept] == list(OP_CONCEPTS)


def test_net_interest_income_is_added() -> None:
    result = op_proxy_result(
        clean_company(interest=20, revenue=500, cogs=-300, sga=-100, equity=600), CONTEXT
    )
    assert result.signal == Fraction(120, 600) == Fraction(1, 5)


def test_non_positive_book_equity_is_a_filter_exclusion() -> None:
    result = op_proxy_result(clean_company(equity=-100), CONTEXT)
    assert result.status.value == "excluded"
    assert result.detail == "NON_POSITIVE_BOOK_EQUITY"
    assert result.stage is Stage.FILTER
    assert result.period_end == date(2024, 12, 31)
    assert result.component_map["total_equity"] == -100
    assert result.signal is None
    zero = op_proxy_result(clean_company(equity=0), CONTEXT)
    assert zero.detail == "NON_POSITIVE_BOOK_EQUITY"


def test_missing_input_with_a_missing_entry_is_a_missing_input_exclusion() -> None:
    company = world.company(
        ENTITY,
        [
            annual(CONCEPT_REVENUE, 300),
            annual(CONCEPT_COST_OF_REVENUE, -100),
            annual(CONCEPT_INTEREST_EXPENSE_NET, -20),
            annual(CONCEPT_TOTAL_EQUITY, 400),
        ],
        missing=[
            MissingCell(
                holder=ENTITY,
                source_family="income",
                concept=CONCEPT_SELLING_GENERAL_ADMINISTRATIVE,
                period_end=date(2024, 12, 31),
                reason=MissingReason.UNKNOWN,
                detail=MISSING_DETAIL_VENDOR_BLANK,
            )
        ],
    )
    result = op_proxy_result(company, CONTEXT)
    assert result.detail == MISSING_DETAIL_VENDOR_BLANK
    assert result.stage is Stage.MISSING_INPUT
    assert result.missing_concept == CONCEPT_SELLING_GENERAL_ADMINISTRATIVE
    assert result.period_end == date(2024, 12, 31)
    assert result.reason_code is MissingReason.UNKNOWN
    # the zero-substitution value is never produced
    assert all(
        selection.value != 0 for selection in result.per_concept if selection.value is not None
    )


def test_missing_input_without_an_entry_keeps_the_cascade_detail() -> None:
    company = world.company(
        ENTITY,
        [
            annual(CONCEPT_REVENUE, 300),
            annual(CONCEPT_COST_OF_REVENUE, -100),
            annual(CONCEPT_TOTAL_EQUITY, 400),
        ],
    )
    result = op_proxy_result(company, CONTEXT)
    assert result.stage is Stage.SELECTION
    assert result.detail == "NO_VISIBLE_ROWS"
    assert result.missing_concept in (
        CONCEPT_SELLING_GENERAL_ADMINISTRATIVE,
        CONCEPT_INTEREST_EXPENSE_NET,
    )


def test_same_period_screen_excludes_a_mismatch() -> None:
    rows = [
        annual(CONCEPT_REVENUE, 300),
        world.panel_row(
            ENTITY,
            CONCEPT_COST_OF_REVENUE,
            "2024-06-30",
            -100,
            "2024-09-05T20:00:00Z",
        ),
        annual(CONCEPT_SELLING_GENERAL_ADMINISTRATIVE, -20),
        annual(CONCEPT_INTEREST_EXPENSE_NET, -10),
        annual(CONCEPT_TOTAL_EQUITY, 400),
    ]
    result = op_proxy_result(world.company(ENTITY, rows), CONTEXT)
    assert result.detail == "PERIOD_MISMATCH_ACROSS_CONCEPTS"
    assert result.stage is Stage.SAME_PERIOD_SCREEN
    assert result.signal is None


def test_non_usd_period_is_excluded_not_converted() -> None:
    rows = [
        annual(CONCEPT_REVENUE, 1000),
        annual(CONCEPT_COST_OF_REVENUE, -600, currency="EUR", units="EUR"),
        annual(CONCEPT_SELLING_GENERAL_ADMINISTRATIVE, -150),
        annual(CONCEPT_INTEREST_EXPENSE_NET, -50),
        annual(CONCEPT_TOTAL_EQUITY, 800),
    ]
    result = op_proxy_result(world.company(ENTITY, rows), CONTEXT)
    assert result.detail == "NON_USD_CURRENCY"
    assert result.stage is Stage.SELECTION
    assert result.missing_concept == CONCEPT_COST_OF_REVENUE


def test_financial_companies_are_refused() -> None:
    bank = world.company(
        ENTITY, [], financial_class="bank", financial_basis=("statement_family:balance-banks",)
    )
    with pytest.raises(Wp11Error) as excinfo:
        op_proxy_result(bank, CONTEXT)
    assert excinfo.value.code is Wp11ErrorCode.FINANCIAL_COMPANY_IN_RECIPE
    assert "financial_statement_meaning_bank" in str(excinfo.value)
    with pytest.raises(Wp11Error):
        require_recipe_company(bank, RecipeName.INVESTMENT)
    general = clean_company()
    require_recipe_company(general, RecipeName.OP_PROXY)


def test_selections_for_requires_the_recipe_order() -> None:
    company = clean_company()
    selections = selections_for(company, CONTEXT, OP_CONCEPTS)
    assert len(selections) == len(OP_CONCEPTS)
    empty = common_period_or_exclusion(company, RecipeName.OP_PROXY, ())
    assert isinstance(empty, RecipeResult)
    assert empty.detail == "PERIOD_MISMATCH_ACROSS_CONCEPTS"


def test_gross_profitability_is_a_separate_labelled_benchmark() -> None:
    company = clean_company()
    gross = gross_profitability_result(company, CONTEXT)
    assert gross.signal == Fraction(400, 1600) == Fraction(1, 4)
    assert gross.label == "gross_profitability_optional"
    assert gross.label != OP_PROXY_LABEL
    assert gross.label != GP_NEVER_LABEL
    assert [selection.concept for selection in gross.per_concept] == list(GP_CONCEPTS)
    assert gross.component_map["numerator"] == 400
    op = op_proxy_result(company, CONTEXT)
    assert op.component_map["numerator"] == 200


def test_gross_profitability_has_no_equity_or_asset_filter() -> None:
    negative_equity = gross_profitability_result(clean_company(equity=-100), CONTEXT)
    assert negative_equity.status.value == "selected"
    negative_assets = gross_profitability_result(clean_company(assets=-800), CONTEXT)
    assert negative_assets.status.value == "selected"
    assert negative_assets.signal == Fraction(400, -800)


def test_gross_profitability_shares_the_exclusion_paths() -> None:
    without_assets = world.company(
        ENTITY,
        [
            annual(CONCEPT_REVENUE, 300),
            annual(CONCEPT_COST_OF_REVENUE, -100),
        ],
    )
    result = gross_profitability_result(without_assets, CONTEXT)
    assert result.status.value == "excluded"
    assert result.detail == "NO_VISIBLE_ROWS"
    assert result.missing_concept == CONCEPT_TOTAL_ASSETS


def test_from_selections_requires_the_recipe_concept_order() -> None:
    from aiquant.factors.profitability import (
        gross_profitability_from_selections,
        op_proxy_from_selections,
    )

    company = clean_company()
    op_selections = selections_for(company, CONTEXT, OP_CONCEPTS)
    gp_selections = selections_for(company, CONTEXT, GP_CONCEPTS)
    with pytest.raises(Wp11Error) as excinfo:
        op_proxy_from_selections(company, gp_selections, CONTEXT)
    assert excinfo.value.code is Wp11ErrorCode.INVALID_PANEL_ROW
    with pytest.raises(Wp11Error):
        gross_profitability_from_selections(company, op_selections, CONTEXT)


def test_gross_profitability_reports_a_screen_exclusion() -> None:
    from aiquant.factors.profitability import gross_profitability_from_selections
    from aiquant.factors.wp11_common import select_concept

    company = world.company(
        ENTITY,
        [
            annual(CONCEPT_REVENUE, 1000),
            annual(CONCEPT_COST_OF_REVENUE, -600),
            world.panel_row(
                ENTITY, CONCEPT_TOTAL_ASSETS, "2024-06-30", 1600, "2024-09-05T20:00:00Z"
            ),
        ],
    )
    mismatched = tuple(select_concept(company, concept, CONTEXT) for concept in GP_CONCEPTS)
    result = gross_profitability_from_selections(company, mismatched, CONTEXT)
    assert result.status.value == "excluded"
    assert result.detail == "PERIOD_MISMATCH_ACROSS_CONCEPTS"
