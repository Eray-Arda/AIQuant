"""WP11 value: the numerator leg and the E3 refusal (D97/U11-4, U11-5).

Historical market equity is UNRESOLVED, so the module publishes the accounting leg only and refuses
every ratio. These tests pin: the numerator leg (a selected period with positive ``Total Equity``),
the ``NON_POSITIVE_BOOK_EQUITY`` filter, the cascade detail with no missing-entry override, the
frozen refusal wording and the ``VALUE_UNRESOLVED_E3`` raise on any ratio attempt.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType

import pytest

from aiquant.factors.value import (
    VALUE_REASON_CODE,
    VALUE_REFUSAL_WORDING,
    VALUE_UNRESOLVED_STATUS,
    book_equity_result,
    refuse_value_ratio,
    value_refusal,
)
from aiquant.factors.wp11_common import (
    CONCEPT_TOTAL_EQUITY,
    LIMITED_LABEL,
    MissingCell,
    RecipeName,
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


def equity_company(
    value: int, *, period_end: str = "2024-12-31", available: str = "2025-02-11T21:00:00Z"
):
    return world.company(
        ENTITY, [world.panel_row(ENTITY, CONCEPT_TOTAL_EQUITY, period_end, value, available)]
    )


def test_numerator_leg_is_selected_period_and_positive_equity() -> None:
    result = book_equity_result(equity_company(800), CONTEXT)
    assert result.status.value == "selected"
    assert result.signal is None
    assert result.period_end == date(2024, 12, 31)
    assert result.component_map == {"total_equity": Fraction(800)}
    assert result.label is None
    assert result.limited_label == LIMITED_LABEL
    assert result.exclude_from_pit_claim is True
    assert len(result.per_concept) == 1


def test_non_positive_equity_is_a_filter_exclusion() -> None:
    for value in (0, -100):
        result = book_equity_result(equity_company(value), CONTEXT)
        assert result.status.value == "excluded"
        assert result.detail == "NON_POSITIVE_BOOK_EQUITY"
        assert result.stage is Stage.FILTER
        assert result.signal is None
        assert result.component_map["total_equity"] == value


def test_a_missing_period_keeps_the_cascade_detail() -> None:
    stale = world.company(
        ENTITY,
        [world.panel_row(ENTITY, CONCEPT_TOTAL_EQUITY, "2023-01-31", 100, "2023-03-11T20:00:00Z")],
    )
    result = book_equity_result(stale, CONTEXT)
    assert result.detail == "STALE_OVER_MAX_AGE"
    assert result.stage is Stage.SELECTION
    assert result.missing_concept == CONCEPT_TOTAL_EQUITY
    assert result.signal is None
    empty = book_equity_result(world.company(ENTITY, []), CONTEXT)
    assert empty.detail == "NO_VISIBLE_ROWS"


def test_the_value_leg_has_no_missing_entry_override() -> None:
    """S11.1: the release carries no blank Total Equity cell; the cascade detail is the cause."""
    company = world.company(
        ENTITY,
        [world.panel_row(ENTITY, CONCEPT_TOTAL_EQUITY, "2023-01-31", 100, "2023-03-11T20:00:00Z")],
        missing=[
            MissingCell(
                holder=ENTITY,
                source_family="balance",
                concept=CONCEPT_TOTAL_EQUITY,
                period_end=date(2024, 12, 31),
                reason=MissingReason.UNKNOWN,
                detail="vendor_blank",
            )
        ],
    )
    result = book_equity_result(company, CONTEXT)
    assert result.detail == "STALE_OVER_MAX_AGE"
    assert result.stage is Stage.SELECTION


def test_no_numerator_period_on_the_publish_clock_is_selected_on_restated() -> None:
    company = world.company(
        ENTITY,
        [
            world.panel_row(
                ENTITY,
                CONCEPT_TOTAL_EQUITY,
                "2024-12-31",
                540,
                "2025-02-21T21:00:00Z",
                publish_available_at="2025-02-11T21:00:00Z",
                restated_available_at="2025-02-21T21:00:00Z",
                availability_basis="restated_date",
            )
        ],
    )
    result = book_equity_result(company, CONTEXT)
    assert result.status.value == "selected"
    assert result.per_concept[0].availability_basis == "restated_date"


def test_financial_companies_are_refused() -> None:
    insurer = world.company(
        ENTITY, [], financial_class="insurer", financial_basis=("industry_id:104005",)
    )
    with pytest.raises(Wp11Error) as excinfo:
        book_equity_result(insurer, CONTEXT)
    assert excinfo.value.code is Wp11ErrorCode.FINANCIAL_COMPANY_IN_RECIPE


def test_refusal_contract_is_frozen() -> None:
    refusal = value_refusal()
    assert refusal.status == VALUE_UNRESOLVED_STATUS == "UNRESOLVED"
    assert refusal.reason_code == VALUE_REASON_CODE == "market_equity_unvalidated"
    assert refusal.refusal_wording == VALUE_REFUSAL_WORDING
    assert refusal.refusal_wording == "UNRESOLVED / LIMITED — market equity unavailable (E3)"
    assert refusal.limited_label == LIMITED_LABEL
    assert refusal.ratio_emitted is False
    assert refusal.numerator_leg_only is True
    assert "E3 closure" in refusal.unblocking
    assert value_refusal() == refusal


def test_any_value_ratio_is_refused() -> None:
    with pytest.raises(Wp11Error) as excinfo:
        refuse_value_ratio(Fraction(800), Fraction(10))
    assert excinfo.value.code is Wp11ErrorCode.VALUE_UNRESOLVED_E3
    assert "market equity unavailable (E3)" in str(excinfo.value)
    with pytest.raises(Wp11Error):
        refuse_value_ratio(Fraction(1), Fraction(1))


def test_recipe_label_of_value_is_none() -> None:
    from aiquant.factors.wp11_common import recipe_label

    assert recipe_label(RecipeName.VALUE) is None
