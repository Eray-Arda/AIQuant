"""WP11 shared vocabulary, panel rows, the June selection and the recipe records (D97, [G p.11]).

Every rejection path of ``aiquant.factors.wp11_common`` is exercised here on small synthetic
worlds: the WP7 W08 cascade (visible / stale / year / no rows), the duplicate-version defect, the
D44 basis invariants of a panel row, the label rules, the PIT-claim refusal, the value-record
refusal and the exclusion table. No expected value of the hand fixtures is read here.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType

import pytest

from aiquant.factors.wp11_common import (
    ALL_CONCEPTS,
    CONCEPT_COST_OF_REVENUE,
    CONCEPT_PATH,
    CONCEPT_REVENUE,
    CONCEPT_TOTAL_ASSETS,
    CONCEPT_TOTAL_EQUITY,
    DETAIL_CODES,
    EXPLORATORY_VINTAGE_STATUS,
    FREE_DATA_RESULT_STRINGS,
    FUNDAMENTAL_DATA_STATUS,
    GP_CONCEPTS,
    LIMITED_LABEL,
    MISSING_DETAIL_VENDOR_BLANK,
    OP_CONCEPTS,
    OP_PROXY_LABEL,
    SOURCE_COLUMN,
    VALUE_CONCEPTS,
    VALUE_REASON_CODE,
    VALUE_REFUSAL_WORDING,
    VALUE_UNRESOLVED_STATUS,
    AvailabilityClock,
    CompanyPanel,
    ConceptSelection,
    DecisionContext,
    MissingCell,
    PanelCompany,
    PanelRow,
    RecipeCounts,
    RecipeName,
    RecipeResult,
    RecipeStatus,
    Stage,
    Wp11Error,
    Wp11ErrorCode,
    concept_failure,
    concept_family,
    excluded_result,
    exclusion_counts,
    recipe_counts,
    recipe_label,
    select_concept,
)
from aiquant.pit.model import MissingDetail, VintageStatus
from aiquant.storage.reasons import MissingReason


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
ENTITY = "simfin:1"


def revenue_row(period_end: str, available_at: str, value: int = 100, **kwargs: object) -> PanelRow:
    return world.panel_row(ENTITY, CONCEPT_REVENUE, period_end, value, available_at, **kwargs)


def company_with(rows: list[PanelRow], **kwargs: object) -> PanelCompany:
    return world.company(ENTITY, rows, **kwargs)


# --------------------------------------------------------------------------------- vocabulary
def test_vocabulary_is_the_mapping_sheet() -> None:
    assert CONCEPT_PATH["revenue"] == CONCEPT_REVENUE
    assert SOURCE_COLUMN["selling_general_administrative"] == "Selling, General & Administrative"
    assert set(CONCEPT_PATH) == set(SOURCE_COLUMN)
    assert (*OP_CONCEPTS, CONCEPT_TOTAL_ASSETS) == ALL_CONCEPTS
    assert VALUE_CONCEPTS == (CONCEPT_TOTAL_EQUITY,)
    assert GP_CONCEPTS == (CONCEPT_REVENUE, CONCEPT_COST_OF_REVENUE, CONCEPT_TOTAL_ASSETS)
    assert concept_family(CONCEPT_REVENUE) == "income"
    assert concept_family(CONCEPT_TOTAL_ASSETS) == "balance"
    assert VintageStatus.RESTATED_UNKNOWN_VINTAGE.value == EXPLORATORY_VINTAGE_STATUS
    assert FUNDAMENTAL_DATA_STATUS == "LIMITED"
    assert LIMITED_LABEL == "fundamental-panel evidence LIMITED"
    assert FREE_DATA_RESULT_STRINGS == (
        "price-factor validation completed",
        "fundamental-panel evidence limited",
    )
    assert VALUE_UNRESOLVED_STATUS == "UNRESOLVED"
    assert VALUE_REASON_CODE == "market_equity_unvalidated"
    assert VALUE_REFUSAL_WORDING == "UNRESOLVED / LIMITED — market equity unavailable (E3)"
    assert "vendor_blank" in DETAIL_CODES
    assert MissingDetail.STALE_OVER_MAX_AGE.value in DETAIL_CODES


def test_concept_family_rejects_a_malformed_path() -> None:
    with pytest.raises(Wp11Error) as excinfo:
        concept_family("Revenue")
    assert excinfo.value.code is Wp11ErrorCode.INVALID_PANEL_ROW


# --------------------------------------------------------------------------------- panel rows
def test_panel_row_rejects_invalid_fields() -> None:
    with pytest.raises(Wp11Error):
        revenue_row("2024-12-31", "2025-02-01T21:00:00Z", version=0)
    with pytest.raises(Wp11Error):
        revenue_row("2023-12-31", "2025-02-01T21:00:00Z", period_start="2024-06-30")
    with pytest.raises(Wp11Error):
        revenue_row("2024-12-31", "2025-02-01T21:00:00Z", availability_basis="quarterly")
    with pytest.raises(Wp11Error):
        revenue_row("2024-12-31", "2025-02-01T21:00:00Z", vintage_status="original")  # type: ignore[arg-type]


def test_panel_row_d44_basis_invariants() -> None:
    with pytest.raises(Wp11Error) as excinfo:
        revenue_row(
            "2024-12-31",
            "2025-02-11T21:00:00Z",
            availability_basis="restated_date",
            publish_available_at="2025-02-11T21:00:00Z",
        )
    assert excinfo.value.code is Wp11ErrorCode.INVALID_PANEL_ROW
    with pytest.raises(Wp11Error):
        revenue_row(
            "2024-12-31",
            "2025-02-11T21:00:00Z",
            publish_available_at="2025-02-12T21:00:00Z",
        )
    with pytest.raises(Wp11Error):
        revenue_row(
            "2024-12-31",
            "2025-02-21T21:00:00Z",
            publish_available_at="2025-02-11T21:00:00Z",
            restated_available_at="2025-02-20T21:00:00Z",
            availability_basis="restated_date",
        )
    row = revenue_row(
        "2024-12-31",
        "2025-02-21T21:00:00Z",
        publish_available_at="2025-02-11T21:00:00Z",
        restated_available_at="2025-02-21T21:00:00Z",
        availability_basis="restated_date",
    )
    assert row.usability(AvailabilityClock.RESTATED) == row.available_at
    assert row.usability(AvailabilityClock.PUBLISH) == row.publish_available_at
    assert row.exclude_from_pit_claim is True
    assert row.family == "income"
    assert row.is_financial is False


def test_missing_cell_coverage_and_vocabulary() -> None:
    cell = MissingCell(
        holder=ENTITY,
        source_family="income",
        concept=CONCEPT_REVENUE,
        period_end=date(2024, 12, 31),
        reason=MissingReason.UNKNOWN,
        detail=MISSING_DETAIL_VENDOR_BLANK,
    )
    row_scope = MissingCell(
        holder=ENTITY,
        source_family="income",
        concept=None,
        period_end=date(2024, 12, 31),
        reason=MissingReason.SCHEMA_ERROR,
        detail="publish_date_before_period_end",
    )
    company = company_with([], missing=[cell, row_scope])
    assert company.missing_for(CONCEPT_REVENUE, date(2024, 12, 31)) is cell
    assert company.missing_for(CONCEPT_COST_OF_REVENUE, date(2024, 12, 31)) is row_scope
    assert company.missing_for(CONCEPT_TOTAL_EQUITY, date(2024, 12, 31)) is None
    assert company.missing_for(CONCEPT_REVENUE, date(2023, 12, 31)) is None
    with pytest.raises(Wp11Error):
        MissingCell(
            holder=ENTITY,
            source_family="income",
            concept=CONCEPT_REVENUE,
            period_end=date(2024, 12, 31),
            reason=MissingReason.UNKNOWN,
            detail="not_a_code",
        )


def test_panel_company_financial_helpers() -> None:
    general = company_with([revenue_row("2024-12-31", "2025-02-01T21:00:00Z")])
    assert general.is_financial is False
    assert general.exclusion_code is None
    bank = world.company(
        ENTITY, [], financial_class="bank", financial_basis=("industry_id:104002",)
    )
    assert bank.exclusion_code == "financial_statement_meaning_bank"
    panel = CompanyPanel(companies=(general, bank))
    assert panel.financial_counts() == {"bank": 1, "insurer": 0}
    assert len(panel.general) == 1
    assert len(panel.financial) == 1
    with pytest.raises(Wp11Error):
        world.company(ENTITY, [], financial_class="hedge_fund")


def test_company_panel_counts_both_financial_classes() -> None:
    bank = world.company(
        ENTITY, [], financial_class="bank", financial_basis=("industry_id:104002",)
    )
    insurer = world.company(
        "simfin:2", [], financial_class="insurer", financial_basis=("industry_id:104005",)
    )
    general = company_with([revenue_row("2024-12-31", "2025-02-01T21:00:00Z")])
    panel = CompanyPanel(companies=(general, bank, insurer))
    assert panel.financial_counts() == {"bank": 1, "insurer": 1}
    assert len(panel.general) == 1
    assert len(panel.financial) == 2


# --------------------------------------------------------------------------------- selection
def test_select_concept_picks_the_latest_annual_period_in_the_required_year() -> None:
    company = company_with(
        [
            revenue_row("2023-12-31", "2024-02-20T21:00:00Z", value=90),
            revenue_row("2024-06-30", "2024-09-05T20:00:00Z", value=95),
            revenue_row("2024-12-31", "2025-02-20T21:00:00Z", value=100),
        ]
    )
    context = world.world_context("2025-06-30T20:00:00Z")
    selection = select_concept(company, CONCEPT_REVENUE, context)
    assert selection.status is selection_status_selected()
    assert selection.period_end == date(2024, 12, 31)
    assert selection.value == 100
    assert selection.visible_periods == (
        date(2023, 12, 31),
        date(2024, 6, 30),
        date(2024, 12, 31),
    )
    assert selection.latest_annual_period == date(2024, 12, 31)
    assert selection.calendar_year == 2024
    assert selection.short_name == "revenue"


def selection_status_selected() -> object:
    from aiquant.factors.wp11_common import SelectionStatus

    return SelectionStatus.SELECTED


def test_select_concept_ignores_a_period_ending_in_the_decision_year() -> None:
    company = company_with(
        [
            revenue_row("2024-01-31", "2024-03-11T20:00:00Z", value=100),
            revenue_row("2025-01-31", "2025-03-11T20:00:00Z", value=110),
        ]
    )
    context = world.world_context("2025-06-30T20:00:00Z")
    selection = select_concept(company, CONCEPT_REVENUE, context)
    assert selection.period_end == date(2024, 1, 31)
    assert selection.value == 100


def test_select_concept_cascade_details() -> None:
    context = world.world_context("2025-06-30T20:00:00Z")
    empty = company_with([])
    assert select_concept(empty, CONCEPT_REVENUE, context).detail == (
        MissingDetail.NO_VISIBLE_ROWS.value
    )
    stale = company_with([revenue_row("2023-01-31", "2023-03-01T21:00:00Z")])
    assert select_concept(stale, CONCEPT_REVENUE, context).detail == (
        MissingDetail.STALE_OVER_MAX_AGE.value
    )
    fresh_wrong_year = company_with([revenue_row("2023-12-31", "2024-02-01T21:00:00Z")])
    assert select_concept(fresh_wrong_year, CONCEPT_REVENUE, context).detail == (
        MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR.value
    )
    boundary = company_with([revenue_row("2023-12-30", "2024-02-01T21:00:00Z")])
    assert select_concept(boundary, CONCEPT_REVENUE, context).detail == (
        MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR.value
    )
    just_older = company_with([revenue_row("2023-12-29", "2024-02-01T21:00:00Z")])
    assert select_concept(just_older, CONCEPT_REVENUE, context).detail == (
        MissingDetail.STALE_OVER_MAX_AGE.value
    )


def test_select_concept_does_not_fall_back_to_the_previous_year() -> None:
    """D29: a period the decision cannot see yet is missing, never an older fiscal year."""
    company = company_with(
        [
            revenue_row("2023-12-31", "2024-02-01T21:00:00Z", value=100),
            revenue_row("2024-12-31", "2025-07-22T20:00:00Z", value=120),
        ]
    )
    context = world.world_context("2025-06-30T20:00:00Z")
    selection = select_concept(company, CONCEPT_REVENUE, context)
    assert selection.status.value == "missing"
    assert selection.value is None
    assert selection.detail == MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR.value


def test_select_concept_publish_counterfactual_clock() -> None:
    company = company_with(
        [
            revenue_row(
                "2024-12-31",
                "2025-07-22T20:00:00Z",
                value=100,
                publish_available_at="2025-02-11T21:00:00Z",
                restated_available_at="2025-07-22T20:00:00Z",
                availability_basis="restated_date",
            )
        ]
    )
    restated = select_concept(company, CONCEPT_REVENUE, world.world_context())
    assert restated.status.value == "missing"
    publish_context = world.world_context()
    publish_context = DecisionContext(
        decision_utc=publish_context.decision_utc,
        calendar_year=2024,
        comparison_year=2023,
        clock=AvailabilityClock.PUBLISH,
    )
    assert publish_context.is_publish_counterfactual is True
    publish = select_concept(company, CONCEPT_REVENUE, publish_context)
    assert publish.status.value == "selected"
    assert publish.availability_basis == "restated_date"


def test_select_concept_second_offset_has_no_age_rule() -> None:
    """D30/WP7 P7: a 29-month-old comparison period is still eligible at offset 2."""
    company = company_with([revenue_row("2023-01-31", "2023-03-11T20:00:00Z", value=100)])
    context = world.world_context()
    offset_one = select_concept(company, CONCEPT_REVENUE, context, 1)
    assert offset_one.detail == MissingDetail.STALE_OVER_MAX_AGE.value
    offset_two = select_concept(company, CONCEPT_REVENUE, context, 2)
    assert offset_two.status.value == "selected"
    assert offset_two.period_end == date(2023, 1, 31)
    assert offset_two.calendar_year == 2023


def test_select_concept_rejects_a_bad_offset_and_duplicate_versions() -> None:
    context = world.world_context()
    company = company_with([revenue_row("2024-12-31", "2025-02-01T21:00:00Z")])
    with pytest.raises(Wp11Error) as excinfo:
        select_concept(company, CONCEPT_REVENUE, context, 3)
    assert excinfo.value.code is Wp11ErrorCode.INVALID_PANEL_ROW
    duplicated = world.company(
        ENTITY,
        [
            revenue_row("2024-12-31", "2025-02-01T21:00:00Z"),
            revenue_row("2024-12-31", "2025-02-01T21:00:00Z"),
        ],
    )
    with pytest.raises(Wp11Error) as excinfo:
        select_concept(duplicated, CONCEPT_REVENUE, context)
    assert excinfo.value.code is Wp11ErrorCode.DUPLICATE_STATEMENT_ROW


def test_select_concept_uses_the_latest_version_of_one_period() -> None:
    first = revenue_row("2024-12-31", "2025-02-01T21:00:00Z", value=100)
    second = world.panel_row(
        ENTITY, CONCEPT_REVENUE, "2024-12-31", 120, "2025-03-01T21:00:00Z", version=2
    )
    company = world.company(ENTITY, [first, second])
    selection = select_concept(company, CONCEPT_REVENUE, world.world_context())
    assert selection.value == 120


def test_decision_context_invariants() -> None:
    with pytest.raises(Wp11Error):
        DecisionContext(
            decision_utc=world.instant("2025-06-30T20:00:00Z"),
            calendar_year=2024,
            comparison_year=2022,
        )
    naive = date(2025, 6, 30)
    with pytest.raises(Wp11Error):
        DecisionContext(decision_utc=naive, calendar_year=2024, comparison_year=2023)  # type: ignore[arg-type]


# --------------------------------------------------------------------------------- records
def test_recipe_labels_are_frozen() -> None:
    assert recipe_label(RecipeName.OP_PROXY) == OP_PROXY_LABEL
    assert recipe_label(RecipeName.GROSS_PROFITABILITY_OPTIONAL) == "gross_profitability_optional"
    assert recipe_label(RecipeName.INVESTMENT) == "investment"
    assert recipe_label(RecipeName.VALUE) is None


def an_excluded(recipe: RecipeName = RecipeName.OP_PROXY) -> RecipeResult:
    return excluded_result(
        ENTITY,
        recipe,
        reason_code=MissingReason.UNKNOWN,
        detail=MISSING_DETAIL_VENDOR_BLANK,
        stage=Stage.MISSING_INPUT,
    )


def test_excluded_result_shape() -> None:
    result = an_excluded()
    assert result.status is RecipeStatus.EXCLUDED
    assert result.signal is None
    assert result.label == OP_PROXY_LABEL
    assert result.limited_label == LIMITED_LABEL
    assert result.exclude_from_pit_claim is True
    assert result.serialized_label == OP_PROXY_LABEL
    assert result.component_map == {}
    with pytest.raises(Wp11Error) as excinfo:
        RecipeResult(
            entity=ENTITY,
            recipe=RecipeName.OP_PROXY,
            status=RecipeStatus.SELECTED,
            label=OP_PROXY_LABEL,
            period_end=date(2024, 12, 31),
            signal=None,
            reason_code=None,
            detail=None,
            stage=None,
            missing_concept=None,
        )
    assert excinfo.value.code is Wp11ErrorCode.INVALID_PANEL_ROW


def test_value_record_cannot_carry_a_signal() -> None:
    with pytest.raises(Wp11Error) as excinfo:
        RecipeResult(
            entity=ENTITY,
            recipe=RecipeName.VALUE,
            status=RecipeStatus.SELECTED,
            label=None,
            period_end=date(2024, 12, 31),
            signal=Fraction(1, 4),
            reason_code=None,
            detail=None,
            stage=None,
            missing_concept=None,
        )
    assert excinfo.value.code is Wp11ErrorCode.VALUE_UNRESOLVED_E3


def test_records_refuse_a_pit_claim() -> None:
    with pytest.raises(Wp11Error) as excinfo:
        RecipeResult(
            entity=ENTITY,
            recipe=RecipeName.OP_PROXY,
            status=RecipeStatus.SELECTED,
            label=OP_PROXY_LABEL,
            period_end=date(2024, 12, 31),
            signal=Fraction(1, 4),
            reason_code=None,
            detail=None,
            stage=None,
            missing_concept=None,
            exclude_from_pit_claim=False,
        )
    assert excinfo.value.code is Wp11ErrorCode.PIT_CLAIM_REFUSED
    with pytest.raises(Wp11Error):
        RecipeResult(
            entity=ENTITY,
            recipe=RecipeName.INVESTMENT,
            status=RecipeStatus.SELECTED,
            label="investment",
            period_end=date(2024, 12, 31),
            signal=Fraction(1, 4),
            reason_code=None,
            detail=None,
            stage=None,
            missing_concept=None,
            limited_label="",
        )


def test_label_rules_raise() -> None:
    import dataclasses

    selected = RecipeResult(
        entity=ENTITY,
        recipe=RecipeName.OP_PROXY,
        status=RecipeStatus.SELECTED,
        label=OP_PROXY_LABEL,
        period_end=date(2024, 12, 31),
        signal=Fraction(1, 4),
        reason_code=None,
        detail=None,
        stage=None,
        missing_concept=None,
    )
    assert selected.serialized_label == OP_PROXY_LABEL
    with pytest.raises(Wp11Error) as excinfo:
        dataclasses.replace(selected, label=None)
    assert excinfo.value.code is Wp11ErrorCode.OP_PROXY_LABEL_REQUIRED
    gross = dataclasses.replace(
        selected,
        recipe=RecipeName.GROSS_PROFITABILITY_OPTIONAL,
        label="gross_profitability_optional",
    )
    assert gross.serialized_label == "gross_profitability_optional"
    with pytest.raises(Wp11Error):
        dataclasses.replace(gross, label="operating profitability")
    with pytest.raises(Wp11Error):
        dataclasses.replace(gross, label=OP_PROXY_LABEL)


def test_a_concept_selection_is_consistent() -> None:
    with pytest.raises(Wp11Error):
        ConceptSelection(
            entity=ENTITY,
            concept=CONCEPT_REVENUE,
            status=selection_status_selected(),
            period_end=None,
            period_start=None,
            period_start_basis=None,
            value=None,
            units=None,
            currency=None,
            reason_code=None,
            detail=None,
            availability_basis=None,
            visible_periods=(),
            latest_annual_period=None,
            calendar_year=2024,
        )


def test_concept_failure_uses_the_missing_entry_then_the_cascade() -> None:
    from aiquant.factors.wp11_common import SelectionStatus

    company = company_with(
        [],
        missing=[
            MissingCell(
                holder=ENTITY,
                source_family="income",
                concept=CONCEPT_COST_OF_REVENUE,
                period_end=date(2024, 12, 31),
                reason=MissingReason.UNKNOWN,
                detail=MISSING_DETAIL_VENDOR_BLANK,
            )
        ],
    )
    unresolved = ConceptSelection(
        entity=ENTITY,
        concept=CONCEPT_COST_OF_REVENUE,
        status=SelectionStatus.MISSING,
        period_end=None,
        period_start=None,
        period_start_basis=None,
        value=None,
        units=None,
        currency=None,
        reason_code=MissingReason.UNKNOWN,
        detail=MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR.value,
        availability_basis=None,
        visible_periods=(),
        latest_annual_period=None,
        calendar_year=2024,
    )
    resolved = ConceptSelection(
        entity=ENTITY,
        concept=CONCEPT_REVENUE,
        status=SelectionStatus.SELECTED,
        period_end=date(2024, 12, 31),
        period_start=date(2023, 12, 31),
        period_start_basis="nominal_12_months_not_from_vendor",
        value=Fraction(100),
        units="USD",
        currency="USD",
        reason_code=None,
        detail=None,
        availability_basis="publish_date",
        visible_periods=(),
        latest_annual_period=None,
        calendar_year=2024,
    )
    reason, detail, stage = concept_failure(company, unresolved, [resolved])
    assert (reason, detail, stage) == (
        MissingReason.UNKNOWN,
        MISSING_DETAIL_VENDOR_BLANK,
        Stage.MISSING_INPUT,
    )
    reason, detail, stage = concept_failure(company_with([]), unresolved, [])
    assert (reason, detail, stage) == (
        MissingReason.UNKNOWN,
        MissingDetail.NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR.value,
        Stage.SELECTION,
    )
    broken = ConceptSelection(
        entity=ENTITY,
        concept=CONCEPT_TOTAL_EQUITY,
        status=SelectionStatus.MISSING,
        period_end=None,
        period_start=None,
        period_start_basis=None,
        value=None,
        units=None,
        currency=None,
        reason_code=MissingReason.UNKNOWN,
        detail=MissingDetail.NO_VISIBLE_ROWS.value,
        availability_basis=None,
        visible_periods=(),
        latest_annual_period=None,
        calendar_year=2024,
    )
    object.__setattr__(broken, "detail", None)
    with pytest.raises(Wp11Error):
        concept_failure(company, broken, [])


def test_exclusion_table_and_counts() -> None:
    results = [
        an_excluded(RecipeName.OP_PROXY),
        excluded_result(
            ENTITY,
            RecipeName.OP_PROXY,
            reason_code=MissingReason.UNKNOWN,
            detail="NON_POSITIVE_BOOK_EQUITY",
            stage=Stage.FILTER,
        ),
        RecipeResult(
            entity="simfin:2",
            recipe=RecipeName.OP_PROXY,
            status=RecipeStatus.SELECTED,
            label=OP_PROXY_LABEL,
            period_end=date(2024, 12, 31),
            signal=Fraction(1, 4),
            reason_code=None,
            detail=None,
            stage=None,
            missing_concept=None,
        ),
    ]
    table = exclusion_counts(results)
    assert [(bucket.detail, bucket.count) for bucket in table] == [
        ("NON_POSITIVE_BOOK_EQUITY", 1),
        (MISSING_DETAIL_VENDOR_BLANK, 1),
    ]
    counts = recipe_counts(RecipeName.OP_PROXY, results, 3, publish_basis_eligible_count=2)
    assert isinstance(counts, RecipeCounts)
    assert (counts.eligible_count, counts.excluded_count, counts.panel_count) == (1, 2, 3)
    assert counts.fraction_excluded == Fraction(2, 3)
    assert counts.publish_basis_eligible_count == 2
    with pytest.raises(Wp11Error):
        recipe_counts(RecipeName.OP_PROXY, results, 4)
    with pytest.raises(Wp11Error):
        RecipeCounts(
            recipe=RecipeName.OP_PROXY,
            panel_count=3,
            eligible_count=1,
            excluded_count=1,
            fraction_excluded=Fraction(1, 3),
            exclusions=(),
        )
    broken = an_excluded()
    object.__setattr__(broken, "detail", None)
    with pytest.raises(Wp11Error):
        exclusion_counts([broken])


def test_empty_panel_has_no_division_by_zero() -> None:
    counts = recipe_counts(RecipeName.VALUE, [], 0)
    assert counts.fraction_excluded == Fraction(0)
    assert counts.eligible_count == 0


# ------------------------------------------------------------- validation branches (part 2)
def test_panel_row_rejects_each_invalid_field_in_turn() -> None:
    """Every PanelRow guard fires: the loader validates the release contract row by row."""
    import dataclasses

    valid = revenue_row("2024-12-31", "2025-02-01T21:00:00Z")
    with pytest.raises(Wp11Error):
        dataclasses.replace(valid, entity="")
    with pytest.raises(Wp11Error):
        dataclasses.replace(valid, published_at=date(2025, 2, 1))
    with pytest.raises(Wp11Error):
        dataclasses.replace(valid, value=10)
    with pytest.raises(Wp11Error):
        dataclasses.replace(valid, period_end=world.instant("2025-02-01T21:00:00Z"))
    with pytest.raises(Wp11Error):
        dataclasses.replace(valid, period_start=date(2025, 6, 30))
    with pytest.raises(Wp11Error):
        dataclasses.replace(valid, row_id="")


def test_missing_cell_rejects_invalid_fields() -> None:
    with pytest.raises(Wp11Error):
        MissingCell(
            holder=ENTITY,
            source_family="income",
            concept=None,
            period_end=world.instant("2025-02-01T21:00:00Z"),  # type: ignore[arg-type]
            reason=MissingReason.UNKNOWN,
            detail=MISSING_DETAIL_VENDOR_BLANK,
        )
    with pytest.raises(Wp11Error):
        MissingCell(
            holder=ENTITY,
            source_family="income",
            concept=None,
            period_end=date(2024, 12, 31),
            reason="unknown",  # type: ignore[arg-type]
            detail=MISSING_DETAIL_VENDOR_BLANK,
        )
    with pytest.raises(Wp11Error):
        MissingCell(
            holder="",
            source_family="income",
            concept=None,
            period_end=date(2024, 12, 31),
            reason=MissingReason.UNKNOWN,
            detail=MISSING_DETAIL_VENDOR_BLANK,
        )


def test_missing_cell_covers_its_concept_or_family() -> None:
    exact = MissingCell(
        holder=ENTITY,
        source_family="income",
        concept=CONCEPT_REVENUE,
        period_end=date(2024, 12, 31),
        reason=MissingReason.UNKNOWN,
        detail=MISSING_DETAIL_VENDOR_BLANK,
    )
    assert exact.covers(CONCEPT_REVENUE) is True
    assert exact.covers(CONCEPT_COST_OF_REVENUE) is False
    row_scope = MissingCell(
        holder=ENTITY,
        source_family="income",
        concept=None,
        period_end=date(2024, 12, 31),
        reason=MissingReason.SCHEMA_ERROR,
        detail="publish_date_before_period_end",
    )
    assert row_scope.covers(CONCEPT_REVENUE) is True
    assert row_scope.covers(CONCEPT_TOTAL_EQUITY) is False


def test_concept_selection_rejects_inconsistent_statuses() -> None:
    from aiquant.factors.wp11_common import SelectionStatus

    with pytest.raises(Wp11Error):
        ConceptSelection(
            entity=ENTITY,
            concept=CONCEPT_REVENUE,
            status=SelectionStatus.SELECTED,
            period_end=date(2024, 12, 31),
            period_start=date(2023, 12, 31),
            period_start_basis="nominal_12_months_not_from_vendor",
            value=Fraction(1),
            units="USD",
            currency="USD",
            reason_code=MissingReason.UNKNOWN,
            detail=MISSING_DETAIL_VENDOR_BLANK,
            availability_basis="publish_date",
            visible_periods=(),
            latest_annual_period=None,
            calendar_year=2024,
        )
    with pytest.raises(Wp11Error):
        ConceptSelection(
            entity=ENTITY,
            concept=CONCEPT_REVENUE,
            status=SelectionStatus.MISSING,
            period_end=date(2024, 12, 31),
            period_start=None,
            period_start_basis=None,
            value=Fraction(1),
            units=None,
            currency=None,
            reason_code=MissingReason.UNKNOWN,
            detail=MISSING_DETAIL_VENDOR_BLANK,
            availability_basis=None,
            visible_periods=(),
            latest_annual_period=None,
            calendar_year=2024,
        )


def test_decision_context_rejects_a_non_datetime() -> None:
    with pytest.raises(Wp11Error):
        DecisionContext(
            decision_utc="2025-06-30T20:00:00Z",  # type: ignore[arg-type]
            calendar_year=2024,
            comparison_year=2023,
        )


def test_panel_row_rejects_a_naive_clock_and_an_earlier_restated_instant() -> None:
    import dataclasses
    from datetime import datetime as dt

    valid = revenue_row("2024-12-31", "2025-02-01T21:00:00Z")
    with pytest.raises(Wp11Error):
        dataclasses.replace(valid, available_at=dt(2025, 2, 1, 21))
    with pytest.raises(Wp11Error):
        revenue_row(
            "2024-12-31",
            "2025-02-10T21:00:00Z",
            publish_available_at="2025-02-11T21:00:00Z",
            restated_available_at="2025-02-10T21:00:00Z",
            availability_basis="restated_date",
        )


def test_select_concept_staleness_of_the_chosen_in_year_period() -> None:
    """With a shorter max age the chosen period itself can be stale (the rule is real, S5.3)."""
    company = company_with([revenue_row("2024-12-31", "2025-02-01T21:00:00Z")])
    context = DecisionContext(
        decision_utc=world.instant("2025-06-30T20:00:00Z"),
        calendar_year=2024,
        comparison_year=2023,
        max_age_months=1,
    )
    selection = select_concept(company, CONCEPT_REVENUE, context)
    assert selection.status.value == "missing"
    assert selection.detail == MissingDetail.STALE_OVER_MAX_AGE.value


def test_a_missing_concept_needs_a_reason_code_and_a_known_detail() -> None:
    from aiquant.factors.wp11_common import SelectionStatus

    with pytest.raises(Wp11Error):
        ConceptSelection(
            entity=ENTITY,
            concept=CONCEPT_REVENUE,
            status=SelectionStatus.MISSING,
            period_end=None,
            period_start=None,
            period_start_basis=None,
            value=None,
            units=None,
            currency=None,
            reason_code=None,
            detail=None,
            availability_basis=None,
            visible_periods=(),
            latest_annual_period=None,
            calendar_year=2024,
        )


def test_recipe_result_rejects_each_inconsistent_field() -> None:
    import dataclasses

    selected = RecipeResult(
        entity=ENTITY,
        recipe=RecipeName.OP_PROXY,
        status=RecipeStatus.SELECTED,
        label=OP_PROXY_LABEL,
        period_end=date(2024, 12, 31),
        signal=Fraction(1, 4),
        reason_code=None,
        detail=None,
        stage=None,
        missing_concept=None,
    )
    with pytest.raises(Wp11Error):
        dataclasses.replace(selected, period_end=None)
    with pytest.raises(Wp11Error):
        dataclasses.replace(selected, detail=MISSING_DETAIL_VENDOR_BLANK)
    with pytest.raises(Wp11Error):
        dataclasses.replace(an_excluded(), signal=Fraction(1, 4))
    with pytest.raises(Wp11Error):
        dataclasses.replace(an_excluded(), detail=None)
    with pytest.raises(Wp11Error):
        dataclasses.replace(an_excluded(), stage=None)
    with pytest.raises(Wp11Error):
        dataclasses.replace(selected, recipe=RecipeName.GROSS_PROFITABILITY_OPTIONAL, signal=None)
