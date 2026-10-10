"""WP11 panel loader: alias resolution, D59 classification, availability counts, release frames.

The loader is exercised on small release-shaped Parquet files (the same column contract the real
release uses) so the polars paths, the alias map, the missing-entry filter and the availability
ledger are all covered without the real data.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType

import polars as pl
import pytest

from aiquant.factors.wp11_common import (
    CONCEPT_REVENUE,
    CONCEPT_TOTAL_ASSETS,
    SOURCE_COLUMN,
    AvailabilityClock,
    DecisionContext,
    MissingCell,
    Wp11Error,
    Wp11ErrorCode,
)
from aiquant.factors.wp11_panel import (
    ALIAS_REASON,
    MULTI_CLASS_REASON,
    AliasResolution,
    AvailabilityRow,
    alias_resolution,
    availability_counts,
    build_company_panel,
    classify_financial,
    load_release_panel,
    panel_rows_from_records,
    require_frozen_spec_status,
    visible_period_ends_by_entity,
)
from aiquant.pit.model import VintageStatus
from aiquant.storage.reasons import MissingReason

ENTITY = "simfin:1"
OTHER = "simfin:2"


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
CONTEXT = world.world_context()


# ----------------------------------------------------------------------------- alias resolution
def identifier(
    simfin_id: int, status: str = "included", reason: str | None = None, group: str | None = None
) -> dict[str, object]:
    return {
        "security_id": f"simfin:{simfin_id}",
        "simfin_id": simfin_id,
        "ticker": f"T{simfin_id}",
        "status": status,
        "exclusion_reason": reason,
        "alias_group": group,
    }


def test_alias_resolution_maps_the_excluded_member_to_the_kept_id() -> None:
    """The kept member is the INCLUDED member of the group, whatever the group label names."""
    resolution = alias_resolution(
        [
            identifier(760018, group="simfin:760018"),
            identifier(760017, "excluded", ALIAS_REASON, "simfin:760018"),
        ]
    )
    assert resolution.kept_by_holder == {"simfin:760017": "simfin:760018"}
    assert resolution.unresolved_holders == ()
    assert resolution.multi_class_unresolved_ids == ()
    # the label may name the statement-holding (excluded) member: the kept one is its partner
    self_labelled = alias_resolution(
        [
            identifier(760017, "excluded", ALIAS_REASON, "simfin:760017"),
            identifier(760018, group="simfin:760017"),
        ]
    )
    assert self_labelled.kept_by_holder == {"simfin:760017": "simfin:760018"}


def test_alias_resolution_reports_what_it_cannot_resolve() -> None:
    missing_kept = alias_resolution([identifier(760017, "excluded", ALIAS_REASON, "simfin:999999")])
    assert missing_kept.kept_by_holder == {}
    assert missing_kept.unresolved_holders == ("simfin:760017",)
    excluded_kept = alias_resolution(
        [
            identifier(760018, "excluded", "shared_isin", "simfin:760018"),
            identifier(760017, "excluded", ALIAS_REASON, "simfin:760018"),
        ]
    )
    assert excluded_kept.unresolved_holders == ("simfin:760017",)
    self_alias = alias_resolution([identifier(760017, "excluded", ALIAS_REASON, "simfin:760017")])
    assert self_alias.unresolved_holders == ("simfin:760017",)


def test_alias_resolution_lists_multi_class_ids_and_rejects_bad_records() -> None:
    resolution = alias_resolution(
        [
            identifier(1),
            identifier(2, "excluded", MULTI_CLASS_REASON),
            identifier(3, "excluded", "no_price_history"),
        ]
    )
    assert resolution.multi_class_unresolved_ids == ("simfin:2",)
    assert resolution.kept_by_holder == {}
    with pytest.raises(Wp11Error) as excinfo:
        alias_resolution([{"security_id": "simfin:1"}])
    assert excinfo.value.code is Wp11ErrorCode.RELEASE_MANIFEST_MISMATCH
    with pytest.raises(Wp11Error):
        alias_resolution([identifier(1, "excluded", ALIAS_REASON, None)])


# ----------------------------------------------------------------------------- classification
def test_classify_financial_uses_families_and_industry_ids() -> None:
    bank_row = world.panel_row(
        ENTITY,
        CONCEPT_TOTAL_ASSETS,
        "2024-12-31",
        8000,
        "2025-03-01T21:00:00Z",
        source_family="balance-banks",
    )
    insurer_row = world.panel_row(
        ENTITY,
        CONCEPT_TOTAL_ASSETS,
        "2024-12-31",
        6000,
        "2025-03-01T21:00:00Z",
        source_family="balance-insurance",
    )
    general_row = world.panel_row(
        ENTITY, CONCEPT_TOTAL_ASSETS, "2024-12-31", 100, "2025-03-01T21:00:00Z"
    )
    assert classify_financial([bank_row], 104002) == (
        "bank",
        ("statement_family:balance-banks", "industry_id:104002"),
    )
    assert classify_financial([bank_row], None) == ("bank", ("statement_family:balance-banks",))
    assert classify_financial([insurer_row], 104005)[0] == "insurer"
    assert classify_financial([general_row], 104002) == ("bank", ("industry_id:104002",))
    assert classify_financial([general_row], 104013) == ("insurer", ("industry_id:104013",))
    assert classify_financial([general_row], 99999) == (None, ())


# ----------------------------------------------------------------------------- panel building
def test_build_company_panel_rekeys_alias_rows() -> None:
    row = world.panel_row(
        "simfin:760017", CONCEPT_REVENUE, "2024-12-31", 700, "2025-03-07T21:00:00Z"
    )
    panel = build_company_panel(
        [row], [], aliases=AliasResolution({"simfin:760017": "simfin:760018"})
    )
    assert [company.entity for company in panel.companies] == ["simfin:760018"]
    assert panel.companies[0].statements_holder == "simfin:760017"
    assert panel.companies[0].rows[0].entity == "simfin:760018"


def test_build_company_panel_drops_multi_class_companies() -> None:
    rows = [
        world.panel_row(ENTITY, CONCEPT_REVENUE, "2024-12-31", 100, "2025-03-01T21:00:00Z"),
        world.panel_row(OTHER, CONCEPT_REVENUE, "2024-12-31", 200, "2025-03-01T21:00:00Z"),
    ]
    panel = build_company_panel(rows, [], aliases=AliasResolution({}, (), (OTHER,)))
    assert [company.entity for company in panel.companies] == [ENTITY]
    assert panel.multi_class_unresolved == (OTHER,)


def test_build_company_panel_drops_an_unresolved_alias_holder_and_counts_it() -> None:
    """S10.2: an alias group without a usable kept member is unused and counted, never guessed."""
    row = world.panel_row(ENTITY, CONCEPT_REVENUE, "2024-12-31", 100, "2025-03-01T21:00:00Z")
    panel = build_company_panel([row], [], aliases=AliasResolution({}, (ENTITY,), ()))
    assert panel.companies == ()
    assert panel.unresolved_alias_holders == (ENTITY,)


def test_build_company_panel_attaches_the_missing_cells() -> None:
    cell = MissingCell(
        holder=ENTITY,
        source_family="income",
        concept=CONCEPT_REVENUE,
        period_end=date(2024, 12, 31),
        reason=MissingReason.UNKNOWN,
        detail="vendor_blank",
    )
    panel = build_company_panel(
        [world.panel_row(ENTITY, CONCEPT_TOTAL_ASSETS, "2024-12-31", 100, "2025-03-01T21:00:00Z")],
        [cell],
    )
    assert panel.companies[0].missing_cells == (cell,)


def test_panel_rows_from_records_is_exact() -> None:
    record = {
        "row_id": "income|1|2024-12-31|Revenue",
        "entity": ENTITY,
        "concept": CONCEPT_REVENUE,
        "period_end": "2024-12-31",
        "period_start": "2023-12-31",
        "period_start_basis": "nominal_12_months_not_from_vendor",
        "fiscal_period_type": "FY",
        "version": 1,
        "value": "1234.5",
        "units": "USD",
        "currency": "USD",
        "source_family": "income",
        "published_at": "2025-02-11T21:00:00Z",
        "publish_available_at": "2025-02-11T21:00:00Z",
        "restated_available_at": None,
        "available_at": "2025-02-11T21:00:00Z",
        "availability_basis": "publish_date",
        "vintage_status": "restated_unknown_vintage",
    }
    rows = panel_rows_from_records([record])
    assert rows[0].value == Fraction(12345, 10)
    assert rows[0].period_end == date(2024, 12, 31)
    assert rows[0].vintage_status is VintageStatus.RESTATED_UNKNOWN_VINTAGE
    assert rows[0].exclude_from_pit_claim is True
    assert rows[0].is_financial is False
    assert rows[0].usability(AvailabilityClock.PUBLISH) == rows[0].publish_available_at
    del record


def test_panel_rows_from_records_accepts_datetime_objects() -> None:
    base = panel_rows_from_records(
        [
            {
                "row_id": "r",
                "entity": ENTITY,
                "concept": CONCEPT_TOTAL_ASSETS,
                "period_end": date(2024, 12, 31),
                "period_start": date(2023, 12, 31),
                "period_start_basis": "nominal_12_months_not_from_vendor",
                "fiscal_period_type": "FY",
                "version": 1,
                "value": Fraction(10),
                "units": "USD",
                "currency": "USD",
                "source_family": "balance",
                "published_at": world.instant("2025-02-11T21:00:00Z"),
                "publish_available_at": world.instant("2025-02-11T21:00:00Z"),
                "restated_available_at": None,
                "available_at": world.instant("2025-02-11T21:00:00Z"),
                "availability_basis": "publish_date",
                "vintage_status": "restated_unknown_vintage",
            }
        ]
    )
    assert base[0].value == Fraction(10)


# ----------------------------------------------------------------------------- availability
def availability_row(
    entity: str,
    period_end: str,
    *,
    available: str,
    publish: str | None = None,
    financial: bool = False,
) -> AvailabilityRow:
    return AvailabilityRow(
        entity=entity,
        is_financial=financial,
        period_end=date.fromisoformat(period_end),
        available_at=world.instant(available),
        publish_available_at=world.instant(publish or available),
    )


def test_availability_counts_split_general_and_all_families() -> None:
    ledger = [
        availability_row(ENTITY, "2024-12-31", available="2025-02-11T21:00:00Z"),
        availability_row(ENTITY, "2023-12-31", available="2024-02-11T21:00:00Z"),
        availability_row(
            OTHER, "2024-12-31", available="2025-07-22T20:00:00Z", publish="2025-02-11T21:00:00Z"
        ),
        availability_row(
            "simfin:3", "2024-12-31", available="2025-02-11T21:00:00Z", financial=True
        ),
        availability_row(
            "simfin:3", "2023-12-31", available="2024-02-11T21:00:00Z", financial=True
        ),
    ]
    counts = availability_counts(ledger, CONTEXT)
    assert counts.entities_with_formation_period_available == 1
    assert counts.entities_with_formation_period_available_all_families == 2
    assert counts.original_publish_available_after_decision == 0
    assert counts.restated_available_after_decision == 1
    assert availability_counts([], CONTEXT).entities_with_formation_period_available == 0


def test_visible_period_ends_use_the_decision_clock() -> None:
    ledger = [
        availability_row(ENTITY, "2024-12-31", available="2025-02-11T21:00:00Z"),
        availability_row(
            ENTITY, "2024-06-30", available="2025-08-01T21:00:00Z", publish="2024-09-05T20:00:00Z"
        ),
    ]
    restated = visible_period_ends_by_entity(ledger, CONTEXT)
    assert restated[ENTITY] == (date(2024, 12, 31),)
    publish_context = DecisionContext(
        decision_utc=CONTEXT.decision_utc,
        calendar_year=CONTEXT.calendar_year,
        comparison_year=CONTEXT.comparison_year,
        clock=AvailabilityClock.PUBLISH,
    )
    assert visible_period_ends_by_entity(ledger, publish_context)[ENTITY] == (
        date(2024, 6, 30),
        date(2024, 12, 31),
    )


# ----------------------------------------------------------------------------- release frames
def alias_row() -> dict[str, object]:
    """One statement row held by the ALIAS-EXCLUDED member of a group (D44 MINOR-1)."""
    return {
        "row_id": "income|3|2024-12-31|Revenue",
        "entity": "simfin:3",
        "simfin_id": 3,
        "ticker": "T3",
        "concept": CONCEPT_REVENUE,
        "source_column": "Revenue",
        "source_family": "income",
        "period": "FY:2024-12-31",
        "period_start": date(2023, 12, 31),
        "period_end": date(2024, 12, 31),
        "period_start_basis": "nominal_12_months_not_from_vendor",
        "fiscal_period_type": "FY",
        "version": 1,
        "value": 150,
        "units": "USD",
        "currency": "USD",
        "value_basis": "as_reported",
        "vintage_status": "restated_unknown_vintage",
        "publish_date": date(2025, 2, 10),
        "published_at": world.instant("2025-02-10T05:00:00Z"),
        "publish_available_at": world.instant("2025-02-11T21:00:00Z"),
        "restated_date": None,
        "restated_available_at": None,
        "available_at": world.instant("2025-02-11T21:00:00Z"),
        "availability_basis": "publish_date",
        "fiscal_year": 2024,
    }


def write_release(directory: Path, *, missing_column: str | None = None) -> Path:
    statements = pl.DataFrame(
        [
            {
                "row_id": "income|1|2024-12-31|Revenue",
                "entity": ENTITY,
                "simfin_id": 1,
                "ticker": "T1",
                "concept": CONCEPT_REVENUE,
                "source_column": "Revenue",
                "source_family": "income",
                "period": "FY:2024-12-31",
                "period_start": date(2023, 12, 31),
                "period_end": date(2024, 12, 31),
                "period_start_basis": "nominal_12_months_not_from_vendor",
                "fiscal_period_type": "FY",
                "version": 1,
                "value": 1000,
                "units": "USD",
                "currency": "USD",
                "value_basis": "as_reported",
                "vintage_status": "restated_unknown_vintage",
                "publish_date": date(2025, 2, 10),
                "published_at": world.instant("2025-02-10T05:00:00Z"),
                "publish_available_at": world.instant("2025-02-11T21:00:00Z"),
                "restated_date": None,
                "restated_available_at": None,
                "available_at": world.instant("2025-02-11T21:00:00Z"),
                "availability_basis": "publish_date",
                "fiscal_year": 2024,
            },
            {
                "row_id": "balance|1|2024-12-31|Total Assets",
                "entity": ENTITY,
                "simfin_id": 1,
                "ticker": "T1",
                "concept": CONCEPT_TOTAL_ASSETS,
                "source_column": "Total Assets",
                "source_family": "balance",
                "period": "FY:2024-12-31",
                "period_start": date(2023, 12, 31),
                "period_end": date(2024, 12, 31),
                "period_start_basis": "nominal_12_months_not_from_vendor",
                "fiscal_period_type": "FY",
                "version": 1,
                "value": 5000,
                "units": "USD",
                "currency": "USD",
                "value_basis": "as_reported",
                "vintage_status": "restated_unknown_vintage",
                "publish_date": date(2025, 2, 10),
                "published_at": world.instant("2025-02-10T05:00:00Z"),
                "publish_available_at": world.instant("2025-02-11T21:00:00Z"),
                "restated_date": None,
                "restated_available_at": None,
                "available_at": world.instant("2025-02-11T21:00:00Z"),
                "availability_basis": "publish_date",
                "fiscal_year": 2024,
            },
            {
                "row_id": "income|2|2024-12-31|Revenue",
                "entity": OTHER,
                "simfin_id": 2,
                "ticker": "T2",
                "concept": CONCEPT_REVENUE,
                "source_column": "Revenue",
                "source_family": "income-banks",
                "period": "FY:2024-12-31",
                "period_start": date(2023, 12, 31),
                "period_end": date(2024, 12, 31),
                "period_start_basis": "nominal_12_months_not_from_vendor",
                "fiscal_period_type": "FY",
                "version": 1,
                "value": 700,
                "units": "USD",
                "currency": "USD",
                "value_basis": "as_reported",
                "vintage_status": "restated_unknown_vintage",
                "publish_date": date(2025, 2, 10),
                "published_at": world.instant("2025-02-10T05:00:00Z"),
                "publish_available_at": world.instant("2025-02-11T21:00:00Z"),
                "restated_date": None,
                "restated_available_at": None,
                "available_at": world.instant("2025-02-11T21:00:00Z"),
                "availability_basis": "publish_date",
                "fiscal_year": 2024,
            },
        ],
        schema=world._statement_schema(),
    )
    statements = pl.concat(
        [statements, pl.DataFrame([alias_row()], schema=world._statement_schema())]
    )
    statements.write_parquet(directory / "simfin_statement_version.parquet")
    missing = pl.DataFrame(
        [
            {
                "scope": "cell",
                "source_family": "income",
                "simfin_id": 1,
                "ticker": "T1",
                "report_date": date(2024, 12, 31),
                "source_column": missing_column or SOURCE_COLUMN["cost_of_revenue"],
                "reason": "unknown",
                "detail": "vendor_blank",
                "source_snapshot_id": "fixture",
            },
            {
                "scope": "row",
                "source_family": "income",
                "simfin_id": 1,
                "ticker": "T1",
                "report_date": date(2023, 12, 31),
                "source_column": None,
                "reason": "schema_error",
                "detail": "publish_date_before_period_end",
                "source_snapshot_id": "fixture",
            },
        ],
        schema=world._missing_schema(),
    )
    missing.write_parquet(directory / "simfin_statement_missing.parquet")
    identifiers = pl.DataFrame(
        [
            identifier(1),
            identifier(2),
            identifier(4, group="simfin:3"),
            identifier(3, "excluded", ALIAS_REASON, "simfin:3"),
        ],
        schema=world._identifier_schema(),
    )
    identifiers.write_parquet(directory / "simfin_identifier_map.parquet")
    companies = pl.DataFrame(
        [
            {"Ticker": "T1", "SimFinId": 1, "IndustryId": None},
            {"Ticker": "T2", "SimFinId": 2, "IndustryId": 104002},
            {"Ticker": "T4", "SimFinId": 4, "IndustryId": None},
        ],
        schema=world._company_schema(),
    )
    companies.write_parquet(directory / "simfin_company.parquet")
    return directory


def test_load_release_panel_reads_a_release_directory(tmp_path: Path) -> None:
    directory = write_release(tmp_path)
    loaded = load_release_panel(
        statement_parquet=directory / "simfin_statement_version.parquet",
        missing_parquet=directory / "simfin_statement_missing.parquet",
        identifier_map_parquet=directory / "simfin_identifier_map.parquet",
        company_parquet=directory / "simfin_company.parquet",
    )
    facts = loaded.facts
    assert facts.statement_rows == 4
    assert facts.statement_entities == 3
    assert facts.panel_companies == 3
    assert facts.general_companies == 2
    assert facts.financial_companies == {"bank": 1, "insurer": 0}
    assert facts.alias_holders_attributed == 1
    assert facts.recipe_concept_rows["revenue"] == 2
    assert facts.recipe_concepts_missing == (
        "cost_of_revenue",
        "interest_expense_net",
        "selling_general_administrative",
        "total_equity",
    )
    assert facts.vintage_status_counts == {"restated_unknown_vintage": 4}
    assert facts.availability_basis_counts == {"publish_date": 4}
    assert facts.source_family_counts == {"balance": 1, "income": 2, "income-banks": 1}
    assert facts.holders_absent_from_identifier_map == ()
    assert len(loaded.ledger) == 4
    company = next(c for c in loaded.panel.companies if c.entity == ENTITY)
    # the missing table is sorted by (concept, period_end): the row-scope entry has no concept
    assert sorted(cell.detail for cell in company.missing_cells) == [
        "publish_date_before_period_end",
        "vendor_blank",
    ]
    assert company.missing_for("simfin:income:Cost of Revenue", date(2024, 12, 31)) is not None
    bank = next(c for c in loaded.panel.companies if c.entity == OTHER)
    assert bank.financial_class == "bank"
    assert loaded.panel.financial_counts() == {"bank": 1, "insurer": 0}
    kept = next(c for c in loaded.panel.companies if c.entity == "simfin:4")
    assert kept.statements_holder == "simfin:3"
    assert facts.alias_holders_attributed == 1


def test_load_release_panel_without_the_optional_frames(tmp_path: Path) -> None:
    directory = write_release(tmp_path)
    loaded = load_release_panel(statement_parquet=directory / "simfin_statement_version.parquet")
    assert loaded.facts.statement_rows == 4
    assert loaded.panel.unresolved_alias_holders == ()
    assert loaded.facts.holders_absent_from_identifier_map == ()
    assert loaded.facts.recipe_concept_rows["revenue"] == 2


def test_load_release_panel_reports_holders_absent_from_the_identifier_map(tmp_path: Path) -> None:
    directory = write_release(tmp_path)
    pl.DataFrame([identifier(1)], schema=world._identifier_schema()).write_parquet(
        directory / "simfin_identifier_map.parquet"
    )
    loaded = load_release_panel(
        statement_parquet=directory / "simfin_statement_version.parquet",
        identifier_map_parquet=directory / "simfin_identifier_map.parquet",
    )
    assert loaded.facts.holders_absent_from_identifier_map == ("simfin:2", "simfin:3")
    assert loaded.facts.alias_holders_attributed == 0


def test_load_release_panel_ignores_a_missing_entry_outside_the_recipe_concepts(
    tmp_path: Path,
) -> None:
    directory = write_release(tmp_path, missing_column="Income Tax (Expense) Benefit, Net")
    loaded = load_release_panel(
        statement_parquet=directory / "simfin_statement_version.parquet",
        missing_parquet=directory / "simfin_statement_missing.parquet",
    )
    company = next(c for c in loaded.panel.companies if c.entity == ENTITY)
    assert [cell.detail for cell in company.missing_cells] == ["publish_date_before_period_end"]


def test_require_frozen_spec_status() -> None:
    assert require_frozen_spec_status("FROZEN_v2") == "FROZEN_v2"
    with pytest.raises(Wp11Error) as excinfo:
        require_frozen_spec_status("FROZEN_v1")
    assert excinfo.value.code is Wp11ErrorCode.SPEC_STATUS_NOT_FROZEN
    with pytest.raises(Wp11Error):
        require_frozen_spec_status(None)


# ------------------------------------------------------------- reader branches (part 2)
def test_build_company_panel_refuses_two_holders_claiming_one_entity() -> None:
    rows = [
        world.panel_row("simfin:1", CONCEPT_REVENUE, "2024-12-31", 100, "2025-03-01T21:00:00Z"),
        world.panel_row("simfin:3", CONCEPT_REVENUE, "2024-12-31", 100, "2025-03-01T21:00:00Z"),
    ]
    with pytest.raises(Wp11Error) as excinfo:
        build_company_panel(rows, [], aliases=AliasResolution({"simfin:3": "simfin:1"}))
    assert excinfo.value.code is Wp11ErrorCode.DUPLICATE_STATEMENT_ROW


def test_classify_financial_keeps_the_insurer_family_without_an_industry_id() -> None:
    insurer_row = world.panel_row(
        ENTITY,
        CONCEPT_TOTAL_ASSETS,
        "2024-12-31",
        6000,
        "2025-03-01T21:00:00Z",
        source_family="balance-insurance",
    )
    assert classify_financial([insurer_row], 104002) == (
        "insurer",
        ("statement_family:balance-insurance",),
    )


def test_panel_rows_from_records_converts_datetime_columns() -> None:
    record = {
        "row_id": "r",
        "entity": ENTITY,
        "concept": CONCEPT_REVENUE,
        "period_end": world.instant("2024-12-31T21:00:00Z"),
        "period_start": world.instant("2023-12-31T21:00:00Z"),
        "period_start_basis": "nominal_12_months_not_from_vendor",
        "fiscal_period_type": "FY",
        "version": 1,
        "value": 100,
        "units": "USD",
        "currency": "USD",
        "source_family": "income",
        "published_at": world.instant("2025-02-11T21:00:00Z"),
        "publish_available_at": world.instant("2025-02-11T21:00:00Z"),
        "restated_available_at": None,
        "available_at": world.instant("2025-02-11T21:00:00Z"),
        "availability_basis": "publish_date",
        "vintage_status": "restated_unknown_vintage",
    }
    rows = panel_rows_from_records([record])
    assert rows[0].period_end == date(2024, 12, 31)
    assert rows[0].period_start == date(2023, 12, 31)


def test_missing_entries_outside_the_vocabulary_and_without_a_date(tmp_path: Path) -> None:
    directory = write_release(tmp_path)
    frame = pl.read_parquet(str(directory / "simfin_statement_missing.parquet"))
    extra = pl.DataFrame(
        [
            {
                "scope": "cell",
                "source_family": "income",
                "simfin_id": 1,
                "ticker": "T1",
                "report_date": date(2024, 12, 31),
                "source_column": SOURCE_COLUMN["revenue"],
                "reason": "unknown",
                "detail": "not_a_frozen_detail",
                "source_snapshot_id": "fixture",
            },
            {
                "scope": "cell",
                "source_family": "income",
                "simfin_id": 1,
                "ticker": "T1",
                "report_date": None,
                "source_column": SOURCE_COLUMN["revenue"],
                "reason": "unknown",
                "detail": "vendor_blank",
                "source_snapshot_id": "fixture",
            },
        ],
        schema=world._missing_schema(),
    )
    pl.concat([frame, extra], how="diagonal").write_parquet(
        directory / "simfin_statement_missing.parquet"
    )
    with pytest.raises(Wp11Error) as excinfo:
        load_release_panel(
            statement_parquet=directory / "simfin_statement_version.parquet",
            missing_parquet=directory / "simfin_statement_missing.parquet",
        )
    assert excinfo.value.code is Wp11ErrorCode.RELEASE_MANIFEST_MISMATCH
