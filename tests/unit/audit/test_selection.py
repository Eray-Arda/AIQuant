"""Audit-company selection: deterministic rules, recorded gaps, no borrowing across categories."""

from __future__ import annotations

from datetime import date

import polars as pl
import pytest

from aiquant.audit.selection import CATEGORY_QUOTAS, REQUIRED_FEATURES, select_audit_companies

FIRST = date(2020, 11, 5)
LAST = date(2025, 10, 9)


def _row(sid: int, **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "simfin_id": sid,
        "ticker": f"T{sid}",
        "company_name": f"Company {sid}",
        "cik": 1000 + sid,
        "sector": "Industrials",
        "status": "included",
        "n_quotes": 1000,
        "first_price": FIRST,
        "last_price": LAST,
        "n_missing_quotes": 0,
        "n_absent_rows": 0,
        "n_income": 5,
        "n_balance": 5,
        "n_income_banks": 0,
        "n_balance_banks": 0,
        "n_income_insurance": 0,
        "n_balance_insurance": 0,
        "restated_all_rows": False,
        "off_cycle_rows": 0,
        "sibling_ids": 0,
        "has_later_sibling": False,
    }
    base.update(overrides)
    return base


def _frame(rows: list[dict[str, object]]) -> pl.DataFrame:
    schema: dict[str, pl.DataType | type[pl.DataType]] = {
        "simfin_id": pl.Int64,
        "ticker": pl.Utf8,
        "company_name": pl.Utf8,
        "cik": pl.Int64,
        "sector": pl.Utf8,
        "status": pl.Utf8,
        "n_quotes": pl.Int64,
        "first_price": pl.Date,
        "last_price": pl.Date,
        "n_missing_quotes": pl.Int64,
        "n_absent_rows": pl.Int64,
        "n_income": pl.Int64,
        "n_balance": pl.Int64,
        "n_income_banks": pl.Int64,
        "n_balance_banks": pl.Int64,
        "n_income_insurance": pl.Int64,
        "n_balance_insurance": pl.Int64,
        "restated_all_rows": pl.Boolean,
        "off_cycle_rows": pl.Int64,
        "sibling_ids": pl.Int64,
        "has_later_sibling": pl.Boolean,
    }
    return pl.DataFrame(rows, schema=schema)


def _evidence(*pairs: tuple[int, int, int, str]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "cik": [p[0] for p in pairs],
            "simfin_id_a": [p[1] for p in pairs],
            "simfin_id_b": [p[2] for p in pairs],
            "relation": [p[3] for p in pairs],
        },
        schema={
            "cik": pl.Int64,
            "simfin_id_a": pl.Int64,
            "simfin_id_b": pl.Int64,
            "relation": pl.Utf8,
        },
    )


def _select(rows: list[dict[str, object]], evidence: pl.DataFrame | None = None):  # type: ignore[no-untyped-def]
    return select_audit_companies(
        _frame(rows),
        evidence if evidence is not None else _evidence(),
        export_first_date=FIRST,
        export_last_date=LAST,
    )


def _full_universe() -> list[dict[str, object]]:
    return [
        _row(1, sector="Technology"),
        _row(2),
        _row(3, sector="Healthcare"),
        _row(4, sector="Utilities"),
        _row(
            5,
            sector="Financial Services",
            n_income=0,
            n_balance=0,
            n_income_banks=5,
            n_balance_banks=5,
        ),
        _row(
            6,
            sector="Financial Services",
            n_income=0,
            n_balance=0,
            n_income_insurance=5,
            n_balance_insurance=5,
        ),
        _row(10, cik=900, sibling_ids=1, status="excluded"),
        _row(11, cik=900, sibling_ids=1, status="excluded"),
        _row(20, last_price=date(2023, 1, 3), n_quotes=500),
        _row(21, last_price=date(2022, 6, 1), n_quotes=300),
        _row(
            22,
            last_price=date(2022, 6, 1),
            n_quotes=900,
            sibling_ids=1,
            has_later_sibling=True,
            status="excluded",
        ),
        _row(30, restated_all_rows=True, off_cycle_rows=2),
        _row(31, restated_all_rows=True, off_cycle_rows=0),
        _row(32, restated_all_rows=True, off_cycle_rows=0),
    ]


def test_every_category_is_filled_with_distinct_companies() -> None:
    selection = _select(_full_universe(), _evidence((900, 10, 11, "distinct_security")))
    by_category: dict[str, list[int]] = {}
    for company in selection.companies:
        by_category.setdefault(company.category, []).append(company.simfin_id)
    assert by_category["financial_bank"] == [5]
    assert by_category["financial_insurer"] == [6]
    assert by_category["multiple_share_classes"] == [10]
    assert by_category["terminated_no_successor"] == [20]  # longest history without a successor
    assert by_category["terminated_with_same_cik_successor"] == [22]
    assert by_category["restatement_off_cycle_evidence"] == [30]
    assert by_category["restatement_mechanical_pattern"] == [31]
    assert by_category["ordinary_operations"] == [1, 2, 3]  # lowest ids, tie-break
    ids = [c.simfin_id for c in selection.companies]
    assert len(ids) == len(set(ids)) == 10
    multi = next(c for c in selection.companies if c.category == "multiple_share_classes")
    assert [s[0] for s in multi.securities] == [10, 11]  # both securities of the company
    # the split gap is always recorded; nothing else is a gap here
    assert [g["category"] for g in selection.gaps] == ["split"]


def test_split_is_always_a_gap_and_never_substituted() -> None:
    selection = _select(_full_universe(), _evidence((900, 10, 11, "distinct_security")))
    assert selection.gaps[0]["category"] == "split"
    assert "no split" in selection.gaps[0]["reason"]
    assert all(c.category != "split" for c in selection.companies)
    assert {q for q, _ in CATEGORY_QUOTAS}.isdisjoint({"split"})


def test_shortfall_is_recorded_and_categories_do_not_borrow() -> None:
    rows = [r for r in _full_universe() if r["simfin_id"] not in (30, 31, 32)]
    selection = _select(rows, _evidence((900, 10, 11, "distinct_security")))
    gap_categories = [g["category"] for g in selection.gaps]
    assert "restatement_off_cycle_evidence" in gap_categories
    assert "restatement_mechanical_pattern" in gap_categories
    reasons = {g["category"]: g["reason"] for g in selection.gaps}
    assert "found 0 of 1" in reasons["restatement_off_cycle_evidence"]
    # no ordinary company was promoted into the restatement categories
    assert all(c.category != "restatement_mechanical_pattern" for c in selection.companies)
    ordinary = [c.simfin_id for c in selection.companies if c.category == "ordinary_operations"]
    assert ordinary == [1, 2, 3]


def test_ordinary_shortfall_reports_found_count() -> None:
    rows = [_row(1), _row(2)]
    selection = _select(rows)
    ordinary = [c for c in selection.companies if c.category == "ordinary_operations"]
    assert len(ordinary) == 2
    gap = next(g for g in selection.gaps if g["category"] == "ordinary_operations")
    assert "found 2 of 3" in gap["reason"]


@pytest.mark.parametrize(
    ("override", "excluded"),
    [
        ({"n_missing_quotes": 1}, True),
        ({"n_absent_rows": 1}, True),
        ({"last_price": date(2025, 10, 8)}, True),
        ({"first_price": date(2020, 11, 6)}, True),
        ({"ticker": None}, True),
        ({"status": "excluded"}, True),
        ({"sibling_ids": 1}, True),
        ({"sector": "Financial Services"}, True),
        ({"n_income": 4}, True),
        ({}, False),
    ],
)
def test_ordinary_preconditions(override: dict[str, object], excluded: bool) -> None:
    rows = [_row(1, **override), _row(2), _row(3), _row(4)]
    selection = _select(rows)
    ordinary = [c.simfin_id for c in selection.companies if c.category == "ordinary_operations"]
    assert (1 not in ordinary) is excluded


def test_excluded_multi_class_members_are_still_audited() -> None:
    rows = [
        _row(10, cik=900, status="excluded", sibling_ids=1),
        _row(11, cik=900, status="excluded", sibling_ids=1),
    ]
    selection = _select(rows, _evidence((900, 10, 11, "distinct_security")))
    multi = next(c for c in selection.companies if c.category == "multiple_share_classes")
    assert multi.evidence["status_in_identifier_map"] == ["excluded"]


def test_multi_class_group_needs_clean_prices_for_every_member() -> None:
    rows = [
        _row(10, cik=900, n_missing_quotes=3, sibling_ids=1),
        _row(11, cik=900, sibling_ids=1),
        _row(12, cik=901, sibling_ids=1),
        _row(13, cik=901, sibling_ids=1),
    ]
    selection = _select(
        rows, _evidence((900, 10, 11, "distinct_security"), (901, 12, 13, "distinct_security"))
    )
    multi = next(c for c in selection.companies if c.category == "multiple_share_classes")
    assert multi.cik == 901  # the group with a dirty member is skipped, the next CIK is used


def test_terminated_categories_require_a_ticker_and_an_early_end() -> None:
    rows = [
        _row(20, last_price=LAST),  # survivor: not terminated
        _row(21, last_price=date(2023, 1, 3), ticker=None),
        _row(22, last_price=date(2023, 1, 3), n_income=0, n_balance=0),  # no statements
        _row(23, last_price=date(2023, 1, 3), n_quotes=10),
        _row(24, last_price=date(2023, 1, 3), n_quotes=10),
    ]
    selection = _select(rows)
    chosen = [c.simfin_id for c in selection.companies if c.category == "terminated_no_successor"]
    assert chosen == [23]  # ties on history break by the lowest id


def test_restatement_needs_all_rows_restated_and_clean_history() -> None:
    rows = [
        _row(30, restated_all_rows=False, off_cycle_rows=3),
        _row(31, restated_all_rows=True, off_cycle_rows=0, n_missing_quotes=1),
        _row(32, restated_all_rows=True, off_cycle_rows=0),
    ]
    selection = _select(rows)
    mech = [
        c.simfin_id for c in selection.companies if c.category == "restatement_mechanical_pattern"
    ]
    off = [
        c.simfin_id for c in selection.companies if c.category == "restatement_off_cycle_evidence"
    ]
    assert mech == [32]
    assert off == []


def test_selection_is_deterministic_and_order_independent() -> None:
    rows = _full_universe()
    evidence = _evidence((900, 10, 11, "distinct_security"))
    first = _select(rows, evidence)
    second = _select(list(reversed(rows)), evidence)
    assert [c.to_dict() for c in first.companies] == [c.to_dict() for c in second.companies]
    assert first.gaps == second.gaps


def test_missing_feature_column_is_an_error() -> None:
    frame = _frame([_row(1)]).drop("n_income")
    with pytest.raises(ValueError, match="n_income"):
        select_audit_companies(frame, _evidence(), export_first_date=FIRST, export_last_date=LAST)
    assert "n_income" in REQUIRED_FEATURES
