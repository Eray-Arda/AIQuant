#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""Deterministic builder of the WP11 hand fixtures (value / profitability / investment accounting factors).

Writes 00_inputs.yaml, statements.csv, bars.csv, 01_op_proxy.yaml, 02_investment.yaml, 03_formation.yaml,
04_value_refusal.yaml, 05_panels_and_labels.yaml and MANIFEST.sha256 into this directory. It imports no project
code and holds every number in exact Fraction arithmetic; SCHEMA.md is hand-written.

Source of truth: specs/wp11_conventions.md (FROZEN stage 1, D97), specs/factor_mapping_sheet.csv,
[G p.11] in full (plus pages 6, 7, 9), specs/wp7_conventions.md (W03/W08, P6/P7), docs/decision_log.md
D29, D30, D39/E1, D44 MINOR-1, D59, D66, D97, docs/exceptions.md E1/E3, specs/calibration_spec.yaml.
Fictional entities, synthetic integers only; no vendor data.

Run:  python3 build_fixture.py     (from anywhere; rewrites every generated file)
Then: python3 verify_oracle.py     (independent re-derivation; must print ALL AGREE, exit 0)
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import os
from decimal import Decimal, localcontext
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))

# ======================================================================================================================
# 1. NYSE calendar 2022-2025 from rules (the oracle re-derives it; both are asserted against the published lists)
# ======================================================================================================================
def nth_weekday(y, m, wd, n):
    d = dt.date(y, m, 1)
    d += dt.timedelta(days=(wd - d.weekday()) % 7)
    return d + dt.timedelta(weeks=n - 1)


def last_weekday(y, m, wd):
    d = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - wd) % 7)


def easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return dt.date(y, month, day)


def observed(d, new_year=False):
    if d.weekday() == 5:
        return None if new_year else d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def holidays(y):
    hs = {
        observed(dt.date(y, 1, 1), new_year=True),
        nth_weekday(y, 1, 0, 3),
        nth_weekday(y, 2, 0, 3),
        easter(y) - dt.timedelta(days=2),
        last_weekday(y, 5, 0),
        observed(dt.date(y, 6, 19)),
        observed(dt.date(y, 7, 4)),
        nth_weekday(y, 9, 0, 1),
        nth_weekday(y, 11, 3, 4),
        observed(dt.date(y, 12, 25)),
    }
    hs.discard(None)
    return hs


SPECIAL_CLOSURES = {dt.date(2025, 1, 9)}  # calibration_spec nyse_special_closures_in_calendar (D65/D11)
YEARS = (2022, 2023, 2024, 2025)
HOL = set().union(*[holidays(y) for y in YEARS])
PUBLISHED_HOLIDAYS = {
    2022: ["2022-01-17", "2022-02-21", "2022-04-15", "2022-05-30", "2022-06-20", "2022-07-04", "2022-09-05", "2022-11-24", "2022-12-26"],
    2023: ["2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29", "2023-06-19", "2023-07-04", "2023-09-04", "2023-11-23", "2023-12-25"],
    2024: ["2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25"],
    2025: ["2025-01-01", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26", "2025-06-19", "2025-07-04", "2025-09-01", "2025-11-27", "2025-12-25"],
}


def is_session(d):
    return d.weekday() < 5 and d not in HOL and d not in SPECIAL_CLOSURES


def next_session(d):
    x = d + dt.timedelta(days=1)
    while not is_session(x):
        x += dt.timedelta(days=1)
    return x


def dst_start(y):
    return nth_weekday(y, 3, 6, 2)


def dst_end(y):
    return nth_weekday(y, 11, 6, 1)


def is_edt(d):
    return dst_start(d.year) <= d < dst_end(d.year)


def month_end_session(y, m):
    d = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
    while not is_session(d):
        d -= dt.timedelta(days=1)
    return d


def minus_months(d, n):
    y, m = d.year, d.month - n
    while m <= 0:
        m += 12
        y -= 1
    while m > 12:
        m -= 12
        y += 1
    last = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m, min(d.day, last))


def duration_months(start, end):
    """Nominal span in whole months: month difference, +1 when the end day is past the start day."""
    return (end.year - start.year) * 12 + (end.month - start.month) + (1 if end.day > start.day else 0)


def d9_available(day):
    """D9 (D9/D50): the close of the first NYSE session strictly after the filing day."""
    s = next_session(day)
    hh = "20" if is_edt(s) else "21"
    return f"{s.isoformat()}T{hh}:00:00Z"


def published_at(day):
    """P2: New York midnight of the date-only filing day, in UTC."""
    hh = "04" if is_edt(day) else "05"
    return f"{day.isoformat()}T{hh}:00:00Z"


# ======================================================================================================================
# 2. The synthetic world
# ======================================================================================================================
DECISIONS = [
    dict(id="D1", date=dt.date(2024, 6, 28), y=2024, required_year=2023, comparison_year=2022, instant="2024-06-28T20:00:00Z",
         rule="close of the last NYSE session of June 2024 (EDT)"),
    dict(id="D2", date=dt.date(2025, 6, 30), y=2025, required_year=2024, comparison_year=2023, instant="2025-06-30T20:00:00Z",
         rule="close of the last NYSE session of June 2025 (EDT)"),
]
DECEMBER_SESSIONS = {2023: dt.date(2023, 12, 29), 2024: dt.date(2024, 12, 31)}

CONCEPTS = {
    "revenue": ("simfin:income:Revenue", "Revenue", "income"),
    "cost_of_revenue": ("simfin:income:Cost of Revenue", "Cost of Revenue", "income"),
    "selling_general_administrative": ("simfin:income:Selling, General & Administrative", "Selling, General & Administrative", "income"),
    "interest_expense_net": ("simfin:income:Interest Expense, Net", "Interest Expense, Net", "income"),
    "total_equity": ("simfin:balance:Total Equity", "Total Equity", "balance"),
    "total_assets": ("simfin:balance:Total Assets", "Total Assets", "balance"),
}
INCOME_CONCEPTS = ["revenue", "cost_of_revenue", "selling_general_administrative", "interest_expense_net"]
OP_CONCEPTS = ["revenue", "cost_of_revenue", "selling_general_administrative", "interest_expense_net", "total_equity"]
GP_CONCEPTS = ["revenue", "cost_of_revenue", "total_assets"]
VALUE_CONCEPTS = ["total_equity"]
INVESTMENT_CONCEPTS = ["total_assets"]

# entity key -> metadata. simfin_id of the ALIAS_EXCLUDED holder is 760017; kept id 760018.
ENTITIES = [
    dict(key="OP01", simfin_id=760001, ticker="OPA1", name="Orion Products (fictional)", families=["income", "balance"],
         note="clean OP proxy; interest EXPENSE year (FY2023) and FY2024"),
    dict(key="OP02", simfin_id=760002, ticker="OPB2", name="Orbital Systems (fictional)", families=["income", "balance"],
         note="net-interest-INCOME years (vendor positive Interest Expense, Net) at both decisions: -value adds"),
    dict(key="NOSGA", simfin_id=760003, ticker="SGAB", name="Sagitta Brands (fictional)", families=["income", "balance"],
         note="SG&A vendor-blank at FY2023: excluded from the OP proxy, never zero; GP still computable"),
    dict(key="NEGE", simfin_id=760004, ticker="NEGE", name="Negentropy Labs (fictional)", families=["income", "balance"],
         note="negative Total Equity at FY2023 (excluded from value numerator and OP), positive at FY2024"),
    dict(key="INVL", simfin_id=760005, ticker="INVL", name="Invicta Low (fictional)", families=["balance"],
         note="low asset growth; balance-only (no income statement): OP/GP NO_VISIBLE_ROWS"),
    dict(key="INVH", simfin_id=760006, ticker="INVH", name="Invicta High (fictional)", families=["balance"],
         note="high asset growth; balance-only"),
    dict(key="JUNE", simfin_id=760007, ticker="JUNE", name="Juniper Foods (fictional)", families=["income", "balance"],
         note="off-calendar June fiscal year-end, kept at its actual period_end"),
    dict(key="JAN", simfin_id=760008, ticker="JANU", name="January Works (fictional)", families=["income", "balance"],
         note="January fiscal year-end: vendor fiscal_year label diverges from year(period_end); a period ending in the decision year is not chosen"),
    dict(key="STALE", simfin_id=760009, ticker="STAL", name="Stalwart Mills (fictional)", families=["income", "balance"],
         note="latest visible annual period 2022-11-30 is stale at D1 (cutoff 2022-12-28): STALE_OVER_MAX_AGE"),
    dict(key="BND0", simfin_id=760010, ticker="BND0", name="Boundary Retail 52w (fictional)", families=["income", "balance"],
         note="52/53-week fiscal year ending exactly on the D1 cutoff 2022-12-28: NOT stale; excluded by the year rule"),
    dict(key="BND1", simfin_id=760011, ticker="BND1", name="Boundary Retail 52w minus one (fictional)", families=["income", "balance"],
         note="fiscal year ending one day before the D1 cutoff 2022-12-27: STALE_OVER_MAX_AGE"),
    dict(key="TRANS", simfin_id=760012, ticker="TRNS", name="Transition Industries (fictional)", families=["balance"],
         note="changes its fiscal year-end: two annual period_ends in calendar 2023, one a 9-month transition stub; excluded from asset growth"),
    dict(key="DLAY", simfin_id=760013, ticker="DLAY", name="Delay Holdings (fictional)", families=["income", "balance"],
         note="FY2023 filed 2024-07-20 (after the June 2024 decision): excluded, no fallback to FY2022 (D29)"),
    dict(key="RSTD", simfin_id=760014, ticker="RSTD", name="Restated Co (fictional)", families=["income", "balance"],
         note="restated availability basis: FY2023 usable only after 2024-09-05 (the exploratory-panel lag)"),
    dict(key="BANK", simfin_id=760015, ticker="BNK1", name="Bank of Fictitia (fictional)", families=["income-banks", "balance-banks"],
         financial_class="bank", industry_id=104002, industry_label="Banks",
         note="D59: excluded from the accounting recipes, stays in price-only diagnostics"),
    dict(key="INSU", simfin_id=760016, ticker="INS1", name="Fictitia Insurance (fictional)", families=["income-insurance", "balance-insurance"],
         financial_class="insurer", industry_id=104005, industry_label="Insurance",
         note="D59: excluded from the accounting recipes, stays in price-only diagnostics"),
    dict(key="ALEX", simfin_id=760017, ticker="ALEX", name="Alias Member (fictional)", families=["income", "balance"],
         note="alias group member EXCLUDED from the identifier map; it holds ALL of the group's statements (D44 MINOR-1)"),
    dict(key="ALKD", simfin_id=760018, ticker="ALKD", name="Alias Kept (fictional)", families=["income", "balance"],
         note="kept id of the alias group; holds no statement rows itself"),
]
ENT = {e["key"]: e for e in ENTITIES}

# statements: (entity key, period_end, {concept: value}, publish_date, restated_date or None,
#              period_start_basis or None, period_start or None)
# Periods end in 2022-2025; values are exact integer USD; expenses are NEGATIVE where the vendor convention says so
# (D97/U11-2: normalized_expense = -value). The interest line is NET (OP02 is positive = net interest income).
STATEMENTS = [
    # OP01
    ("OP01", "2022-12-31", dict(revenue=900, cost_of_revenue=-550, selling_general_administrative=-140, interest_expense_net=-40, total_equity=700, total_assets=1500), "2023-02-15", None, None, None),
    ("OP01", "2023-12-31", dict(revenue=1000, cost_of_revenue=-600, selling_general_administrative=-150, interest_expense_net=-50, total_equity=800, total_assets=1600), "2024-02-20", None, None, None),
    ("OP01", "2024-12-31", dict(revenue=1200, cost_of_revenue=-700, selling_general_administrative=-200, interest_expense_net=-100, total_equity=900, total_assets=1800), "2025-02-20", None, None, None),
    # OP02
    ("OP02", "2022-12-31", dict(revenue=480, cost_of_revenue=-290, selling_general_administrative=-95, interest_expense_net=-10, total_equity=580, total_assets=950), "2023-03-01", None, None, None),
    ("OP02", "2023-12-31", dict(revenue=500, cost_of_revenue=-300, selling_general_administrative=-100, interest_expense_net=20, total_equity=600, total_assets=1000), "2024-02-28", None, None, None),
    ("OP02", "2024-12-31", dict(revenue=550, cost_of_revenue=-330, selling_general_administrative=-110, interest_expense_net=10, total_equity=620, total_assets=1100), "2025-03-03", None, None, None),
    # NOSGA (SG&A blank at 2023-12-31 -> simfin_statement_missing entry)
    ("NOSGA", "2022-12-31", dict(revenue=280, cost_of_revenue=-95, selling_general_administrative=-35, interest_expense_net=-18, total_equity=380, total_assets=560), "2023-02-24", None, None, None),
    ("NOSGA", "2023-12-31", dict(revenue=300, cost_of_revenue=-100, interest_expense_net=-20, total_equity=400, total_assets=600), "2024-02-23", None, None, None),
    ("NOSGA", "2024-12-31", dict(revenue=320, cost_of_revenue=-110, selling_general_administrative=-60, interest_expense_net=-20, total_equity=420, total_assets=630), "2025-02-24", None, None, None),
    # NEGE
    ("NEGE", "2022-12-31", dict(revenue=180, cost_of_revenue=-110, selling_general_administrative=-35, interest_expense_net=-8, total_equity=40, total_assets=300), "2023-02-17", None, None, None),
    ("NEGE", "2023-12-31", dict(revenue=200, cost_of_revenue=-120, selling_general_administrative=-40, interest_expense_net=-10, total_equity=-100, total_assets=320), "2024-02-16", None, None, None),
    ("NEGE", "2024-12-31", dict(revenue=260, cost_of_revenue=-160, selling_general_administrative=-50, interest_expense_net=-10, total_equity=250, total_assets=360), "2025-02-18", None, None, None),
    # INVL / INVH (balance-only)
    ("INVL", "2022-12-31", dict(total_equity=600, total_assets=1000), "2023-02-20", None, None, None),
    ("INVL", "2023-12-31", dict(total_equity=700, total_assets=1200), "2024-02-20", None, None, None),
    ("INVL", "2024-12-31", dict(total_equity=760, total_assets=1320), "2025-02-20", None, None, None),
    ("INVH", "2022-12-31", dict(total_equity=300, total_assets=800), "2023-02-21", None, None, None),
    ("INVH", "2023-12-31", dict(total_equity=500, total_assets=1400), "2024-02-21", None, None, None),
    ("INVH", "2024-12-31", dict(total_equity=700, total_assets=2100), "2025-02-21", None, None, None),
    # JUNE (June fiscal year-end)
    ("JUNE", "2022-06-30", dict(revenue=840, cost_of_revenue=-500, selling_general_administrative=-165, interest_expense_net=-25, total_equity=460, total_assets=640), "2022-09-02", None, None, None),
    ("JUNE", "2023-06-30", dict(revenue=900, cost_of_revenue=-540, selling_general_administrative=-180, interest_expense_net=-30, total_equity=500, total_assets=770), "2023-09-05", None, None, None),
    ("JUNE", "2024-06-30", dict(revenue=960, cost_of_revenue=-600, selling_general_administrative=-200, interest_expense_net=-40, total_equity=560, total_assets=840), "2024-09-04", None, None, None),
    # JAN (January fiscal year-end; vendor fiscal_year label = year(period_end) - 1 for Jan-Mar ends)
    ("JAN", "2022-01-31", dict(total_equity=280, total_assets=500), "2022-03-04", None, None, None),
    ("JAN", "2023-01-31", dict(revenue=400, cost_of_revenue=-250, selling_general_administrative=-80, interest_expense_net=-10, total_equity=300, total_assets=550), "2023-03-10", None, None, None),
    ("JAN", "2024-01-31", dict(revenue=440, cost_of_revenue=-280, selling_general_administrative=-90, interest_expense_net=-10, total_equity=320, total_assets=616), "2024-03-08", None, None, None),
    ("JAN", "2025-01-31", dict(revenue=460, cost_of_revenue=-300, selling_general_administrative=-95, interest_expense_net=-10, total_equity=340, total_assets=680), "2025-03-10", None, None, None),
    # STALE / BND0 / BND1
    ("STALE", "2022-11-30", dict(revenue=700, cost_of_revenue=-420, selling_general_administrative=-130, interest_expense_net=-25, total_equity=550, total_assets=880), "2023-01-25", None, None, None),
    ("BND0", "2022-12-28", dict(revenue=500, cost_of_revenue=-300, selling_general_administrative=-100, interest_expense_net=-15, total_equity=400, total_assets=700), "2023-01-24", None, None, None),
    ("BND1", "2022-12-27", dict(revenue=520, cost_of_revenue=-310, selling_general_administrative=-105, interest_expense_net=-15, total_equity=410, total_assets=710), "2023-01-24", None, None, None),
    # TRANS (balance-only; fiscal year-end change; the 2023-12-31 row is the 9-month transition stub with a
    # vendor-reported start date -- the only row of this world whose period_start is not nominally 12 months)
    ("TRANS", "2022-03-31", dict(total_assets=900), "2022-06-01", None, None, None),
    ("TRANS", "2023-03-31", dict(total_assets=1000), "2023-06-01", None, None, None),
    ("TRANS", "2023-12-31", dict(total_assets=1100), "2024-03-01", None, "vendor_reported", "2023-04-01"),
    ("TRANS", "2024-12-31", dict(total_assets=1200), "2025-03-03", None, None, None),
    # DLAY (FY2023 filed after the June 2024 decision)
    ("DLAY", "2022-12-31", dict(revenue=800, cost_of_revenue=-500, selling_general_administrative=-100, interest_expense_net=-20, total_equity=450, total_assets=900), "2023-03-15", None, None, None),
    ("DLAY", "2023-12-31", dict(revenue=850, cost_of_revenue=-520, selling_general_administrative=-110, interest_expense_net=-25, total_equity=500, total_assets=990), "2024-07-20", None, None, None),
    # RSTD (restated availability basis)
    ("RSTD", "2022-12-31", dict(revenue=560, cost_of_revenue=-370, selling_general_administrative=-95, interest_expense_net=-12, total_equity=470, total_assets=880), "2023-02-10", "2023-09-05", None, None),
    ("RSTD", "2023-12-31", dict(revenue=600, cost_of_revenue=-400, selling_general_administrative=-100, interest_expense_net=-10, total_equity=500, total_assets=1000), "2024-02-10", "2024-09-05", None, None),
    ("RSTD", "2024-12-31", dict(revenue=640, cost_of_revenue=-420, selling_general_administrative=-110, interest_expense_net=-10, total_equity=540, total_assets=1200), "2025-02-10", "2025-02-20", None, None),
    # BANK / INSU (excluded families: the fixture keeps the general concept names; the family and the SimFin
    # industry id drive the D59 exclusion, not the concepts)
    ("BANK", "2023-12-31", dict(revenue=900, total_equity=2000, total_assets=8000), "2024-03-01", None, None, None),
    ("BANK", "2024-12-31", dict(revenue=950, total_equity=2100, total_assets=8400), "2025-03-03", None, None, None),
    ("INSU", "2023-12-31", dict(revenue=700, total_equity=1500, total_assets=6000), "2024-03-05", None, None, None),
    ("INSU", "2024-12-31", dict(revenue=720, total_equity=1600, total_assets=6200), "2025-03-05", None, None, None),
    # ALIAS group: the statements are held by the EXCLUDED member 760017 and must be attributed to the kept id
    ("ALEX", "2022-12-31", dict(revenue=620, cost_of_revenue=-350, selling_general_administrative=-110, interest_expense_net=-25, total_equity=460, total_assets=640), "2023-03-06", None, None, None),
    ("ALEX", "2023-12-31", dict(revenue=700, cost_of_revenue=-400, selling_general_administrative=-120, interest_expense_net=-30, total_equity=500, total_assets=750), "2024-03-06", None, None, None),
    ("ALEX", "2024-12-31", dict(revenue=760, cost_of_revenue=-420, selling_general_administrative=-130, interest_expense_net=-30, total_equity=540, total_assets=900), "2025-03-06", None, None, None),
]

MISSING_ENTRIES = [
    # modelled on simfin_statement_missing: a blank vendor cell has no statement row and one entry here
    dict(simfin_id=760003, entity="NOSGA", source_family="income", concept="selling_general_administrative",
         concept_path=CONCEPTS["selling_general_administrative"][0], period_end="2023-12-31",
         fiscal_year=2023, reason="unknown", detail="vendor_blank",
         note="SG&A of FY2023: the OP proxy EXCLUDES NOSGA at D1; no zero is substituted ([G p.11], D97)"),
]

IDENTIFIER_MAP = [
    dict(simfin_id=760001, ticker="OPA1", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760002, ticker="OPB2", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760003, ticker="SGAB", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760004, ticker="NEGE", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760005, ticker="INVL", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760006, ticker="INVH", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760007, ticker="JUNE", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760008, ticker="JANU", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760009, ticker="STAL", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760010, ticker="BND0", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760011, ticker="BND1", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760012, ticker="TRNS", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760013, ticker="DLAY", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760014, ticker="RSTD", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760015, ticker="BNK1", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760016, ticker="INS1", included=True, exclusion_reason=None, alias_of=None),
    dict(simfin_id=760017, ticker="ALEX", included=False, exclusion_reason="alias_of_other_simfin_id", alias_of=760018),
    dict(simfin_id=760018, ticker="ALKD", included=True, exclusion_reason=None, alias_of=None),
]

# bars: (security_id, date, close 2-dp string or None, shares_outstanding or None, purpose)
BARS = [
    ("OPA1", "2024-06-28", "40.00", None, "formation_close"),
    ("OPA1", "2025-06-30", "42.00", None, "formation_close"),
    ("OPA1", "2023-12-29", "40.00", 10000000, "december_market_equity_candidate_raw_only"),
    ("OPB2", "2024-06-28", "25.00", None, "formation_close"),
    ("OPB2", "2025-06-30", "26.00", None, "formation_close"),
    ("SGAB", "2024-06-28", "31.00", None, "formation_close"),
    ("SGAB", "2025-06-30", "33.00", None, "formation_close"),
    ("NEGE", "2024-06-28", "12.00", None, "formation_close"),
    ("NEGE", "2025-06-30", "12.50", None, "formation_close"),
    ("INVL", "2024-06-28", "55.00", None, "formation_close"),
    ("INVL", "2025-06-30", "58.00", None, "formation_close"),
    ("INVH", "2024-06-28", "70.00", None, "formation_close"),
    ("INVH", "2025-06-30", "74.00", None, "formation_close"),
    ("JUNE", "2024-06-28", "44.00", None, "formation_close"),
    ("JUNE", "2025-06-30", "46.00", None, "formation_close"),
    ("JANU", "2024-06-28", "18.00", None, "formation_close"),
    ("JANU", "2025-06-30", "19.00", None, "formation_close"),
    ("STAL", "2024-06-28", "9.00", None, "formation_close"),
    ("STAL", "2025-06-30", "8.50", None, "formation_close"),
    ("BND0", "2024-06-28", "27.00", None, "formation_close"),
    ("BND0", "2025-06-30", "28.00", None, "formation_close"),
    ("BND1", "2024-06-28", "15.00", None, "formation_close"),
    ("BND1", "2025-06-30", "15.50", None, "formation_close"),
    ("TRNS", "2024-06-28", "61.00", None, "formation_close"),
    ("TRNS", "2025-06-30", "63.00", None, "formation_close"),
    ("DLAY", "2024-06-28", "35.00", None, "formation_close"),
    ("DLAY", "2025-06-30", "36.00", None, "formation_close"),
    ("RSTD", "2024-06-28", "52.00", None, "formation_close"),
    ("RSTD", "2025-06-30", "54.00", None, "formation_close"),
    ("BNK1", "2024-06-28", "88.00", None, "formation_close"),
    ("BNK1", "2025-06-30", "90.00", None, "formation_close"),
    ("INS1", "2024-06-28", "77.00", None, "formation_close"),
    ("INS1", "2025-06-30", "79.00", None, "formation_close"),
    ("ALKD", "2024-06-28", "21.00", None, "formation_close"),
    ("ALKD", "2025-06-30", "22.00", None, "formation_close"),
]

# ======================================================================================================================
# 3. Statement rows with clocks
# ======================================================================================================================
def fiscal_year_label(period_end):
    """Vendor label: the fiscal year is named by its start year, so Jan-Mar ends carry the previous year."""
    d = dt.date.fromisoformat(period_end)
    return d.year - 1 if d.month < 4 else d.year


def build_statement_rows():
    rows = []
    for key, period_end, concepts, pub, restated, start_basis, start in STATEMENTS:
        ent = ENT[key]
        pe = dt.date.fromisoformat(period_end)
        for ckey, value in concepts.items():
            path, col, fam = CONCEPTS[ckey]
            family = dict(fam=fam)
            if ent["families"] and fam not in ent["families"] and any(f.startswith(fam) for f in ent["families"]):
                family = {"fam": next(f for f in ent["families"] if f.startswith(fam))}
            ps = start if start is not None else minus_months(pe, 12).isoformat()
            sb = start_basis if start_basis is not None else "nominal_12_months_not_from_vendor"
            if start is None:
                pass  # nominal: period_end minus one nominal year
            pub_d = dt.date.fromisoformat(pub)
            pub_av = d9_available(pub_d)
            if restated is not None:
                res_d = dt.date.fromisoformat(restated)
                res_av = d9_available(res_d)
                avail, basis = (res_av, "restated_date") if res_d > pub_d else (pub_av, "publish_date")
            else:
                res_d, res_av, avail, basis = None, None, pub_av, "publish_date"
            rows.append(dict(
                simfin_id=ent["simfin_id"], entity=key, source_family=family["fam"], concept=ckey,
                concept_path=path, source_column=col, value=value, units="USD", currency="USD",
                value_basis="as_reported", fiscal_period_type="FY", fiscal_year=fiscal_year_label(period_end),
                period_start=ps, period_start_basis=sb, period_end=period_end, version=1,
                vintage_status="restated_unknown_vintage", publish_date=pub,
                published_at=published_at(pub_d), publish_available_at=pub_av,
                restated_date=restated, restated_available_at=res_av, available_at=avail, availability_basis=basis,
            ))
    return sorted(rows, key=lambda r: (r["simfin_id"], r["period_end"], r["concept"]))


ROWS = build_statement_rows()


def holder_id(entity_key):
    """Statements of the alias group are held by the EXCLUDED member (D44 MINOR-1)."""
    if entity_key == "ALKD":
        return 760017
    return ENT[entity_key]["simfin_id"]


def rows_for(entity_key, concept):
    sid = holder_id(entity_key)
    return [r for r in ROWS if r["simfin_id"] == sid and r["concept"] == concept]


def visible_at(rows, decision):
    return sorted([r for r in rows if r["available_at"] <= decision["instant"]], key=lambda r: r["period_end"])


def transition_years(entity_key, decision):
    """Entity-years with more than one annual period_end visible at the decision (WP7 U2 / WP11 U11-7)."""
    sid = holder_id(entity_key)
    years = {}
    for r in ROWS:
        if r["simfin_id"] != sid or r["available_at"] > decision["instant"]:
            continue
        years.setdefault(r["period_end"][:4], set()).add(r["period_end"])
    return sorted(y for y, ps in years.items() if len(ps) > 1)


def select(entity_key, concept, decision, basis="restated"):
    """WP7 W03/W08 re-expressed on this world (frozen rules; the oracle re-implements it independently)."""
    rows = rows_for(entity_key, concept)
    if basis == "publish":
        vis = sorted([r for r in rows if r["publish_available_at"] <= decision["instant"]], key=lambda r: r["period_end"])
    else:
        vis = visible_at(rows, decision)
    cutoff = minus_months(decision["date"], 18).isoformat()
    cands = [r for r in vis if r["period_end"][:4] == str(decision["required_year"])]
    if cands:
        sel = max(cands, key=lambda r: r["period_end"])
        if sel["period_end"] < cutoff:
            return dict(status="missing", reason_code="unknown", detail="STALE_OVER_MAX_AGE", row=None, cutoff=cutoff)
        return dict(status="selected", row=sel, period=sel["period_end"], cutoff=cutoff)
    if not vis:
        return dict(status="missing", reason_code="unknown", detail="NO_VISIBLE_ROWS", row=None, cutoff=cutoff)
    latest = max(vis, key=lambda r: r["period_end"])
    if latest["period_end"] < cutoff:
        return dict(status="missing", reason_code="unknown", detail="STALE_OVER_MAX_AGE", row=None, cutoff=cutoff)
    return dict(status="missing", reason_code="unknown", detail="NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR",
                row=None, cutoff=cutoff)


# ======================================================================================================================
# 4. Recipe computation (exact Fractions)
# ======================================================================================================================
def N(x):
    fr = F(x)
    if fr.denominator == 1:
        return {"fraction": str(fr.numerator), "decimal": str(fr.numerator), "decimal_is_exact": True}
    d = fr.denominator
    for p in (2, 5):
        while d % p == 0:
            d //= p
    exact = d == 1
    with localcontext() as ctx:
        ctx.prec = 50 if exact else 15
        dec = +(Decimal(fr.numerator) / Decimal(fr.denominator))
    return {"fraction": str(fr), "decimal": str(dec), "decimal_is_exact": exact}


def select_offset2(entity_key, decision):
    """offset-2 selection: WP7 W08 with calendar_year = y-2 and max_age_months = None."""
    rows = rows_for(entity_key, "total_assets")
    vis = visible_at(rows, decision)
    cands = [r for r in vis if r["period_end"][:4] == str(decision["comparison_year"])]
    if not cands:
        return None
    return max(cands, key=lambda r: r["period_end"])


MISSING_CONCEPT_REASON = {
    ("NOSGA", "selling_general_administrative", "2023-12-31"): ("unknown", "vendor_blank"),
}


def missing_entry_reason(entity_key, concept, period):
    for m in MISSING_ENTRIES:
        if m["entity"] == entity_key and m["concept"] == concept and m["period_end"] == period:
            return m["reason"], m["detail"]
    return None


def is_financial(entity_key):
    fc = ENT[entity_key].get("financial_class")
    if fc:
        return fc
    return None


def run_recipe(entity_key, recipe, decision):
    """Returns a dict describing the recipe outcome for one entity at one decision (frozen rules)."""
    if recipe == "value":
        sel = select(entity_key, "total_equity", decision)
        if sel["status"] != "selected":
            return dict(status="excluded", reason_code=sel["reason_code"], detail=sel["detail"], stage="selection")
        te = F(sel["row"]["value"])
        if te <= 0:
            return dict(status="excluded", reason_code="unknown", detail="NON_POSITIVE_BOOK_EQUITY", stage="filter",
                        period=sel["period"], total_equity=te)
        return dict(status="numerator_leg", period=sel["period"], total_equity=te, row=sel["row"])
    if recipe in ("op_proxy", "gross_profitability_optional"):
        needed = OP_CONCEPTS if recipe == "op_proxy" else GP_CONCEPTS
        sels = {c: select(entity_key, c, decision) for c in needed}
        # missing inputs first (the missing-entry reason after a period is selected; selection details otherwise)
        for c in needed:
            s = sels[c]
            if s["status"] != "selected":
                # if another concept selected a period ending in the required year, the missing one is a blank cell
                other = [q for cc, q in sels.items() if q["status"] == "selected"]
                if other:
                    r = missing_entry_reason(entity_key, c, other[0]["period"])
                    if r:
                        return dict(status="excluded", reason_code=r[0], detail=r[1], stage="missing_input",
                                    missing_concept=c, period=other[0]["period"])
                return dict(status="excluded", reason_code=s["reason_code"], detail=s["detail"], stage="selection",
                            missing_concept=c)
        periods = sorted({s["row"]["period_end"] for s in sels.values()})
        if len(periods) > 1:
            return dict(status="excluded", reason_code="unknown", detail="PERIOD_MISMATCH_ACROSS_CONCEPTS",
                        stage="same_period_screen", periods=periods)
        period = periods[0]
        equity = F(sels["total_equity"]["row"]["value"]) if recipe == "op_proxy" else None
        if recipe == "op_proxy" and equity <= 0:
            return dict(status="excluded", reason_code="unknown", detail="NON_POSITIVE_BOOK_EQUITY", stage="filter",
                        period=period, total_equity=equity)
        if recipe == "op_proxy":
            rev = F(sels["revenue"]["row"]["value"])
            cogs = F(sels["cost_of_revenue"]["row"]["value"])
            sga = F(sels["selling_general_administrative"]["row"]["value"])
            inte = F(sels["interest_expense_net"]["row"]["value"])
            numer = rev - (-cogs) - (-sga) - (-inte)
            return dict(status="selected", period=period, numerator=numer, denominator=equity,
                        signal=numer / equity,
                        rows={c: sels[c]["row"] for c in needed})
        rev = F(sels["revenue"]["row"]["value"])
        cogs = F(sels["cost_of_revenue"]["row"]["value"])
        ta = F(sels["total_assets"]["row"]["value"])
        numer = rev - (-cogs)
        return dict(status="selected", period=period, numerator=numer, denominator=ta, signal=numer / ta,
                    rows={c: sels[c]["row"] for c in needed})
    if recipe == "investment":
        s1 = select(entity_key, "total_assets", decision)
        if s1["status"] != "selected":
            return dict(status="excluded", reason_code=s1["reason_code"], detail=s1["detail"], stage="selection_offset1")
        tset = transition_years(entity_key, decision)
        if str(decision["required_year"]) in tset or str(decision["comparison_year"]) in tset:
            return dict(status="excluded", reason_code="unknown", detail="NOT_COMPARABLE_FISCAL_DURATION",
                        stage="transition_entity_year", transition_entity_years=tset, flagged_for_review=True,
                        period_y1=s1["period"])
        s2 = select_offset2(entity_key, decision)
        if s2 is None:
            vis2 = visible_at(rows_for(entity_key, "total_assets"), decision)
            if not vis2:
                return dict(status="excluded", reason_code="unknown", detail="NO_VISIBLE_ROWS", stage="selection_offset2")
            return dict(status="excluded", reason_code="unknown",
                        detail="NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR", stage="selection_offset2")
        a1 = F(s1["row"]["value"])
        a2 = F(s2["value"])
        if a1 <= 0 or a2 <= 0:
            return dict(status="excluded", reason_code="unknown", detail="NON_POSITIVE_TOTAL_ASSETS",
                        stage="filter", period_y1=s1["period"], period_y2=s2["period_end"])
        return dict(status="selected", period_y1=s1["period"], period_y2=s2["period_end"], a1=a1, a2=a2,
                    signal=a1 / a2 - 1, row1=s1["row"], row2=s2)
    raise ValueError(recipe)


GENERAL_KEYS = [e["key"] for e in ENTITIES if e["key"] != "ALEX" and not e.get("financial_class")]
FINANCIAL_KEYS = [e["key"] for e in ENTITIES if e.get("financial_class")]
PANEL_KEYS = GENERAL_KEYS  # after the D59 exclusion; ALEX resolves into ALKD, it is not a panel entity of its own

# ======================================================================================================================
# 5. YAML / CSV emission helpers
# ======================================================================================================================
def dump(name, obj, header):
    text = "# " + header.replace("\n", "\n# ") + "\n" + yaml.safe_dump(obj, sort_keys=False, width=100000, allow_unicode=True, default_flow_style=False)
    with open(os.path.join(HERE, name), "w", encoding="utf-8") as fh:
        fh.write(text)


def write_csv(name, header, rows):
    with open(os.path.join(HERE, name), "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


COMMON_HEADER = (
    "WP11 hand fixture (value / profitability / investment accounting factors).\n"
    "Fictional entities, synthetic statement rows and prices; no vendor data; no src/ import.\n"
    "Rules: specs/wp11_conventions.md (FROZEN stage 1, D97) + specs/factor_mapping_sheet.csv + [G p.11];\n"
    "WP7 W03/W08 + P6/P7 for the availability screen and the 18-month rule; D29 (no fallback), D39/E1\n"
    "(exploratory panel), D44 MINOR-1 (alias-to-kept-id), D59 (bank/insurer exclusion), D66 spec, E3 (value).\n"
    "Numbers are {fraction, decimal, decimal_is_exact}: compare on the exact fraction; the decimal is a display\n"
    "(exact when flagged, otherwise rounded to 15 significant digits). Every number sits under a derivation.\n"
    "Independent oracle: verify_oracle.py (stdlib + PyYAML + fractions + decimal)."
)

# ======================================================================================================================
# 6. 00_inputs.yaml
# ======================================================================================================================
def emit_inputs():
    ents = []
    for e in ENTITIES:
        ents.append(dict(key=e["key"], simfin_id=e["simfin_id"], ticker=e["ticker"], name=e["name"],
                         statement_families=e["families"], financial_class=e.get("financial_class"),
                         simfin_industry_id=e.get("industry_id"), simfin_industry_label=e.get("industry_label"),
                         statements_holder_simfin_id=holder_id(e["key"]) if e["key"] != "ALKD" else 760017,
                         note=e["note"]))
    st_rows = []
    for r in ROWS:
        st_rows.append(dict(simfin_id=r["simfin_id"], entity=r["entity"], source_family=r["source_family"],
                            concept=r["concept"], concept_path=r["concept_path"],
                            fiscal_year=r["fiscal_year"], period_start=r["period_start"],
                            period_start_basis=r["period_start_basis"], period_end=r["period_end"],
                            publish_date=r["publish_date"], restated_date=r["restated_date"],
                            availability_basis=r["availability_basis"]))
    obj = dict(
        schema_version=1, fixture="wp11/00_inputs",
        guide_refs=["[G p.11] (recipes, June formation, 18-month rule, free-data boundary)", "[G p.6]", "[G p.7]", "[G p.9]"],
        conventions_used=["specs/wp11_conventions.md (FROZEN stage 1, D97)", "specs/factor_mapping_sheet.csv",
                          "specs/wp7_conventions.md W03/W08/P6/P7", "specs/calibration_spec.yaml (FROZEN_v1 in this tree; D81 expects FROZEN_v2 after the D79 merge, U11-8)"],
        description=("The full input world of the WP11 accounting fixtures: 18 fictional companies (17 kept after the alias "
                     "resolution), their annual statement rows with four clocks (published_at, publish_available_at, "
                     "restated_available_at, available_at), a minimal identifier map with ONE alias group whose statements sit "
                     "only on the alias-excluded member (D44 MINOR-1), one simfin_statement_missing-style entry, one raw "
                     "December market-equity candidate bar, and a price-bar table sufficient for the formation-date close. "
                     "All values exact integers; expenses NEGATIVE where the vendor convention says so (D97/U11-2 fixes "
                     "normalized_expense = -value)."),
        decisions=[dict(id=d["id"], kind="june_decision", decision_date=d["date"].isoformat(),
                        decision_instant=(f"{d['date'].isoformat()}T20:00:00Z"),
                        y=d["y"], formation_year=d["required_year"], comparison_year=d["comparison_year"],
                        staleness_cutoff=minus_months(d["date"], 18).isoformat(),
                        derivation=(f"the close of the last NYSE session of June {d['y']} ({d['date'].isoformat()}, EDT, 20:00Z); "
                                    f"y = {d['y']}; the required formation year is y-1 = {d['required_year']}; the comparison year "
                                    f"for asset growth is y-2 = {d['comparison_year']}; the 18-month cutoff is the local date of d "
                                    f"minus 18 calendar months (day clamped): {minus_months(d['date'], 18).isoformat()}")) for d in DECISIONS],
        calendar=dict(rule="rule-based NYSE calendar 2022-2025 (nth weekday, Easter by the Gregorian algorithm, Saturday/Sunday observance); asserted equal to the published holiday lists",
                      published_holidays={str(y): PUBLISHED_HOLIDAYS[y] for y in YEARS},
                      special_closures=["2025-01-09"],
                      special_closures_source="specs/calibration_spec.yaml nyse_special_closures_in_calendar (D65/D11)",
                      december_sessions={str(y): DECEMBER_SESSIONS[y].isoformat() for y in DECEMBER_SESSIONS},
                      december_sessions_derivation="last NYSE session of December y-1 (M01/D59 convention; the date is used only for the RAW December-ME candidate row; E3 refuses the ratio)"),
        publication_rule=dict(
            published_at="New York midnight of the date-only vendor Publish Date, in UTC (P2): 05:00Z in EST, 04:00Z in EDT",
            publish_available_at="D9/D50: the close of the first NYSE session strictly after the Publish Date (21:00Z EST / 20:00Z EDT)",
            restated_available_at="D9/D50 availability of the vendor Restated Date",
            available_at="restated_available_at when the Restated Date is later than the Publish Date, else publish_available_at (D44 MINOR-2)",
            selection_clock="available_at <= d ONLY (WP7 W03); publish_available_at is a labelled counterfactual, never an input (D97/U11-3)",
            vintage_status="restated_unknown_vintage on every row (E1/D39; the FREE SimFin export has no verified original vintage)",
            exclude_from_PIT_claim="true on every selected row (E1/D39)"),
        parameters=dict(
            accounting_formation_month=dict(value=6, source="[G p.11]; calibration_spec"),
            accounting_holding_months=dict(value="july_to_june", source="[G p.11]"),
            accounting_fiscal_period=dict(value="latest_eligible_annual_period_ending_in_year_y_minus_1", source="[G p.11]"),
            accounting_max_age_months=dict(value=18, source="[G p.11]; WP7 P7 (offset 1 only; offset 2 has no age rule, D30)"),
            offset2_max_age_months=dict(value=None, source="WP7 P7/D30"),
            missing_required_accounting_input=dict(value="exclude_never_substitute_zero", source="[G p.11]; calibration_spec (D97)"),
            accounting_missing_input_action=dict(value="exclude_never_substitute_zero", source="[G p.11]"),
            value_signal=dict(value="positive_common_book_equity / december_market_equity", source="[G p.11]"),
            value_sign=dict(value="high_minus_low", source="[G p.11]"),
            profitability_signal=dict(value="(revenue - cogs - sga - interest_expense) / positive_book_equity (OP proxy)", source="[G p.11]"),
            profitability_sign=dict(value="robust_minus_weak", source="[G p.11]"),
            investment_signal=dict(value="assets_y-1 / assets_y-2 - 1", source="[G p.11]"),
            investment_sign=dict(value="long_low_growth_short_high_growth", source="[G p.11]"),
            accounting_recipe_excluded_classes=dict(value=["bank", "insurer"], source="[G p.9]; D59"),
            simfin_bank_industry_ids=dict(value=[104002], source="D59"),
            simfin_insurer_industry_ids=dict(value=[104004, 104005, 104006, 104013], source="D59"),
            financial_flag_also_from_statement_family=dict(value=["income-banks", "balance-banks", "income-insurance", "balance-insurance"], source="D59"),
            missing_is_zero=dict(value=False, source="[G p.7]"),
            sign_normalization=dict(value="normalized_expense = -value for Cost of Revenue, SG&A and Interest Expense, Net", source="[G p.11] 'Normalize expenses to positive amounts before subtraction'; D97/U11-2"),
            op_proxy_label=dict(value="OP proxy", source="[G p.11]; D97 (mandatory unless every source definition matches)"),
            gp_label=dict(value="gross_profitability_optional", source="[G p.11] optional row; never labelled operating profitability"),
            fee="no winsorization, no clipping, no outlier exclusion (D97/P11-12)"),
        entities=ents,
        identifier_map=IDENTIFIER_MAP,
        alias_group=dict(
            kept_simfin_id=760018, kept_ticker="ALKD",
            excluded_simfin_id=760017, excluded_ticker="ALEX", exclusion_reason="alias_of_other_simfin_id",
            statements_holder="the EXCLUDED member 760017 holds ALL statement rows of the group (measured release case: 8 of 22 groups)",
            rule="statements held by an alias-excluded id are attributed to the group's kept id before the panel join (D44 MINOR-1; specs/wp11_conventions.md S10.2); the statement entity contributes at most once"),
        missing_entries=MISSING_ENTRIES,
        december_market_equity_candidates=[
            dict(security_id="OPA1", simfin_id=760001, date="2023-12-29", close="40.00", shares_outstanding=10000000,
                 status="raw_input_only_not_market_equity", used_in_any_signal=False,
                 note="the LAST NYSE session of December 2023; Close and Shares Outstanding are the vendor raw fields; statement shares are weighted averages and never period-end shares ([G p.8]); E3 refuses the ratio and no product of close and shares is computed here")],
        statement_rows_summary=dict(total_rows=len(ROWS), entities_with_rows=len({r["simfin_id"] for r in ROWS}),
                                    by_vintage_status={"restated_unknown_vintage": len(ROWS)},
                                    by_availability_basis={b: sum(1 for r in ROWS if r["availability_basis"] == b) for b in ("publish_date", "restated_date")},
                                    period_start_basis={b: sum(1 for r in ROWS if r["period_start_basis"] == b) for b in ("nominal_12_months_not_from_vendor", "vendor_reported")}),
        filing_calendar_note="publish dates reproduce the release's measured lags only in shape (most rows available weeks after filing; RSTD carries a restatement months later; DLAY files after the decision)",
    )
    dump("00_inputs.yaml", obj, COMMON_HEADER + "\nINPUTS: the world itself. Every input value is a literal of this file; nothing here is derived from an expected output.")


def emit_statement_csv():
    header = ["simfin_id", "source_family", "concept", "concept_path", "source_column", "value", "units", "currency",
              "value_basis", "fiscal_period_type", "fiscal_year", "period_start", "period_start_basis", "period_end",
              "version", "vintage_status", "publish_date", "published_at", "publish_available_at", "restated_date",
              "restated_available_at", "available_at", "availability_basis"]
    rows = []
    for r in ROWS:
        rows.append([r["simfin_id"], r["source_family"], r["concept"], r["concept_path"], r["source_column"],
                     str(r["value"]), r["units"], r["currency"], r["value_basis"], r["fiscal_period_type"],
                     r["fiscal_year"], r["period_start"], r["period_start_basis"], r["period_end"], r["version"],
                     r["vintage_status"], r["publish_date"], r["published_at"], r["publish_available_at"],
                     r["restated_date"] or "", r["restated_available_at"] or "", r["available_at"], r["availability_basis"]])
    write_csv("statements.csv", header, rows)


def emit_bars_csv():
    header = ["security_id", "date", "close", "shares_outstanding", "row_purpose"]
    rows = [[sid, d, close, ("" if sh is None else str(sh)), purpose] for sid, d, close, sh, purpose in BARS]
    write_csv("bars.csv", header, rows)


# ======================================================================================================================
# 7. 01_op_proxy.yaml
# ======================================================================================================================
def op_record(entity_key, decision):
    res = run_recipe(entity_key, "op_proxy", decision)
    if res["status"] != "selected":
        rec = dict(entity=entity_key, status="excluded", reason_code=res["reason_code"], detail=res["detail"],
                   stage=res["stage"])
        if res.get("missing_concept"):
            rec["missing_concept"] = res["missing_concept"]
        if res["detail"] == "vendor_blank":
            period = res["period"]
            rev = F(select(entity_key, "revenue", decision)["row"]["value"])
            cogs = F(select(entity_key, "cost_of_revenue", decision)["row"]["value"])
            inte = F(select(entity_key, "interest_expense_net", decision)["row"]["value"])
            te = F(select(entity_key, "total_equity", decision)["row"]["value"])
            zero_num = rev - (-cogs) - F(0) - (-inte)
            rec["derivation"] = (f"required input SG&A is absent at the selected period {period}: no row and one "
                                 f"simfin_statement_missing entry (reason unknown, detail vendor_blank). EXCLUDED; zero is "
                                 f"never substituted ([G p.11]; D97).")
            rec["mutation_zero_substitution"] = dict(
                note="NOT an emitted value: what a zero-substitution implementation would wrongly produce",
                numerator=N(zero_num), denominator=N(te), wrong_signal=N(zero_num / te),
                derivation=(f"(revenue - normalized(COGS) - 0 - normalized(interest)) / equity = "
                            f"({int(rev)} - {int(-cogs)} - 0 - {int(-inte)}) / {int(te)} = {int(zero_num)}/{int(te)} = {zero_num / te}"))
        if res["detail"] == "NON_POSITIVE_BOOK_EQUITY":
            rec["period"] = res["period"]
            rec["total_equity"] = N(res["total_equity"])
            rec["derivation"] = (f"Total Equity = {res['total_equity']} <= 0 at {res['period']}: the OP proxy requires POSITIVE book "
                                 f"equity ([G p.11]); excluded with NON_POSITIVE_BOOK_EQUITY (the ratio would be {res.get('numerator','?')})")
        return rec
    rows = res["rows"]
    rev = F(rows["revenue"]["value"])
    cogs = F(rows["cost_of_revenue"]["value"])
    sga = F(rows["selling_general_administrative"]["value"])
    inte = F(rows["interest_expense_net"]["value"])
    te = F(rows["total_equity"]["value"])
    dirmap = {}
    for ckey, raw in (("cost_of_revenue", cogs), ("selling_general_administrative", sga), ("interest_expense_net", inte)):
        dirmap[ckey] = dict(vendor_value=N(raw), normalized_value=N(-raw),
                            direction_as_usual_expense=raw < 0, normalization_changed_direction=raw > 0)
    return dict(
        entity=entity_key, status="selected", label="OP proxy", period=res["period"],
        revenue=N(rev), cost_of_revenue=N(cogs), selling_general_administrative=N(sga),
        interest_expense_net=N(inte), sign_normalization=dirmap,
        numerator=N(rev - (-cogs) - (-sga) - (-inte)),
        book_equity=N(te), signal=N(res["signal"]),
        vintage_status="restated_unknown_vintage", exclude_from_PIT_claim=True,
        limited_label="fundamental-panel evidence LIMITED",
        derivation=(f"(revenue - normalized(COGS) - normalized(SG&A) - normalized(interest)) / Total Equity = "
                    f"({int(rev)} - {int(-cogs)} - {int(-sga)} - {int(-inte)}) / {int(te)} = "
                    f"{int(rev - (-cogs) - (-sga) - (-inte))}/{int(te)} = {res['signal']}; normalized_expense = -value (D97/U11-2)"
                    + ("" if inte < 0 else f"; the interest line is POSITIVE ({int(inte)}) = net interest income, so -value is negative and the subtraction ADDS it")),
    )


def gp_record(entity_key, decision):
    res = run_recipe(entity_key, "gross_profitability_optional", decision)
    if res["status"] != "selected":
        return dict(entity=entity_key, status="excluded", reason_code=res["reason_code"], detail=res["detail"],
                    stage=res["stage"], label="gross_profitability_optional",
                    derivation="optional GP benchmark ([G p.11]): (Revenue - COGS) / total assets; excluded for the same input reasons as the OP proxy's concept screen")
    rows = res["rows"]
    rev = F(rows["revenue"]["value"])
    cogs = F(rows["cost_of_revenue"]["value"])
    ta = F(rows["total_assets"]["value"])
    return dict(entity=entity_key, status="selected", label="gross_profitability_optional",
                never_label="operating profitability", period=res["period"], revenue=N(rev),
                cost_of_revenue=N(cogs), total_assets=N(ta), numerator=N(rev - (-cogs)), signal=N(res["signal"]),
                derivation=(f"(revenue - normalized(COGS)) / total assets = ({int(rev)} - {int(-cogs)}) / {int(ta)} = "
                            f"{int(rev - (-cogs))}/{int(ta)} = {res['signal']}; a SEPARATE benchmark, never labelled the same "
                            f"signal as the OP proxy and never merged or averaged with it ([G p.11])"))


def emit_op_proxy():
    out = dict(
        schema_version=1, fixture="wp11/01_op_proxy",
        guide_refs=["[G p.11] profitability row: '(Revenue - COGS - SG&A - interest expense) / positive book equity'; 'Label OP proxy unless all source definitions match'; 'Normalize expenses to positive amounts before subtraction'; 'Exclude missing required inputs'"],
        conventions_used=["specs/wp11_conventions.md S3.5/S3.6/S4.2/S4.4/S8 (frozen by D97)", "specs/factor_mapping_sheet.csv rows profitability/* and gross_profitability_optional/*"],
        label_rules=dict(
            op_proxy_label="OP proxy",
            op_proxy_label_mandatory=True,
            serialization_without_label_raises="OP_PROXY_LABEL_REQUIRED",
            definition_match_record="none exists (no controller-signed definition-match record against French's five-factor reference); the label is therefore mandatory on every serialized cross-sectional result (D97)",
            gross_profitability_optional_label="gross_profitability_optional",
            gross_profitability_never_labelled="operating profitability",
            note="GP is never merged with or averaged into the OP proxy; where the OP proxy is shown, GP is shown separately or not at all ([G p.11])"),
        sign_normalization=dict(
            rule="normalized_expense = -value for Cost of Revenue, SG&A and Interest Expense, Net",
            source="[G p.11] 'Normalize expenses to positive amounts before subtraction'; D97/U11-2 (the interest line is NET; a net-interest-income year adds)",
            no_winsorization="no winsorization, clipping or outlier exclusion anywhere (D97/P11-12)"),
        decisions=[],
    )
    for d in DECISIONS:
        op_selected, op_excluded = [], []
        gp_selected, gp_excluded = [], []
        dir_counts = {}
        for k in PANEL_KEYS:
            rec = op_record(k, d)
            if rec["status"] == "selected":
                op_selected.append(rec)
                for c in ("cost_of_revenue", "selling_general_administrative", "interest_expense_net"):
                    if rec["sign_normalization"][c]["normalization_changed_direction"]:
                        dir_counts[c] = dir_counts.get(c, 0) + 1
            else:
                op_excluded.append(rec)
            g = gp_record(k, d)
            (gp_selected if g["status"] == "selected" else gp_excluded).append(g)
        out["decisions"].append(dict(
            decision=d["id"], decision_date=d["date"].isoformat(), required_year=d["required_year"],
            op_proxy=dict(
                label="OP proxy", selected=op_selected, excluded=op_excluded,
                eligible_count=len(op_selected), excluded_count=len(op_excluded),
                panel_count=len(PANEL_KEYS),
                fraction_excluded=N(F(len(op_excluded), len(PANEL_KEYS))),
                fraction_excluded_basis="excluded_general_companies / all general-family companies of this world after the D59 exclusion (15); see SCHEMA.md UNRESOLVED (denominator convention not explicitly frozen)",
                counts_derivation=f"eligible {len(op_selected)} + excluded {len(op_excluded)} = {len(PANEL_KEYS)} general-family companies; fraction excluded = {len(op_excluded)}/{len(PANEL_KEYS)}",
                exclusions_by_reason=summarize_exclusions(op_excluded),
                sign_normalization_changed_direction_counts={c: dir_counts.get(c, 0) for c in ("cost_of_revenue", "selling_general_administrative", "interest_expense_net")}),
            gross_profitability_optional=dict(
                label="gross_profitability_optional", never_label="operating profitability",
                selected=gp_selected, excluded=gp_excluded,
                eligible_count=len(gp_selected), excluded_count=len(gp_excluded),
                panel_count=len(PANEL_KEYS),
                fraction_excluded=N(F(len(gp_excluded), len(PANEL_KEYS))),
                counts_derivation=f"eligible {len(gp_selected)} + excluded {len(gp_excluded)} = {len(PANEL_KEYS)} general-family companies; fraction excluded = {len(gp_excluded)}/{len(PANEL_KEYS)}",
                exclusions_by_reason=summarize_exclusions(gp_excluded)),
        ))
    dump("01_op_proxy.yaml", out, COMMON_HEADER + "\nEXPECTED: the OP proxy (Revenue - COGS - SG&A - interest)/positive book equity with\nD97/U11-2 sign normalization, the missing-input exclusion with its zero-substitution mutation, and the\noptional gross-profitability benchmark with its distinct label.")


def summarize_exclusions(records):
    counts = {}
    order = []
    for r in records:
        d = r["detail"]
        code = r.get("exclusion_code") or r.get("reason_code")
        key = (code, d, r.get("stage"))
        # recipe-level filter codes keep their own spelling in `detail`
        counts.setdefault(key, 0)
        counts[key] += 1
    out = []
    for (code, detail, stage), n in sorted(counts.items()):
        out.append(dict(reason_code=code, detail=detail, stage=stage, count=n))
    return out


# ======================================================================================================================
# 8. 02_investment.yaml
# ======================================================================================================================
def investment_record(entity_key, decision):
    res = run_recipe(entity_key, "investment", decision)
    if res["status"] != "selected":
        rec = dict(entity=entity_key, status="excluded", reason_code=res["reason_code"], detail=res["detail"],
                   stage=res["stage"])
        if res["detail"] == "NOT_COMPARABLE_FISCAL_DURATION":
            rec["transition_entity_years"] = res["transition_entity_years"]
            rec["flagged_for_review"] = True
            rec["code_source_note"] = ("D97/U11-7 says the transition entity-years are excluded from asset growth 'with a reason "
                                       "code'; the literal code is NOT named in the freeze, so this fixture carries "
                                       "NOT_COMPARABLE_FISCAL_DURATION (the only candidate code, specs/wp11_conventions.md "
                                       "S7(b)/P11-13). ESCALATED — see SCHEMA.md UNRESOLVED.")
            # the forbidden-but-derivable growth of the pair, listed for review only (S7: extremes listed)
            s1 = select(entity_key, "total_assets", decision)
            s2 = select_offset2(entity_key, decision)
            if s1["status"] == "selected" and s2 is not None:
                a1, a2 = F(s1["row"]["value"]), F(s2["value"])
                rec["would_be_growth_not_emitted"] = N(a1 / a2 - 1)
                rec["would_be_pair"] = dict(assets_y_minus_1=dict(period=s1["period"], value=N(a1)),
                                            assets_y_minus_2=dict(period=s2["period_end"], value=N(a2)))
                rec["derivation"] = (f"the pair ({s1['period']}, {s2['period_end']}) contains a transition entity-year "
                                     f"(two annual period_ends visible in that calendar year: "
                                     f"{', '.join(res['transition_entity_years'])}), so it is excluded from asset growth "
                                     f"(D97/U11-7) and flagged for review; the growth it would give "
                                     f"({int(a1)}/{int(a2)} - 1 = {a1 / a2 - 1}) is listed for review ONLY and is never emitted")
            else:
                rec["derivation"] = "transition entity-year in the pair: excluded from asset growth (D97/U11-7), flagged for review"
        return rec
    a1, a2 = res["a1"], res["a2"]
    row1, row2 = res["row1"], res["row2"]
    d1dur = duration_months(dt.date.fromisoformat(row1["period_start"]), dt.date.fromisoformat(row1["period_end"]))
    d2dur = duration_months(dt.date.fromisoformat(row2["period_start"]), dt.date.fromisoformat(row2["period_end"]))
    return dict(
        entity=entity_key, status="selected", label="investment",
        assets_y_minus_1=dict(period=res["period_y1"], value=N(a1),
                              period_start=row1["period_start"], period_start_basis=row1["period_start_basis"],
                              duration_months=d1dur),
        assets_y_minus_2=dict(period=res["period_y2"], value=N(a2),
                              period_start=row2["period_start"], period_start_basis=row2["period_start_basis"],
                              duration_months=d2dur),
        durations_comparable=d1dur == d2dur,
        duration_rule="report-only (D97/U11-6): both spans and their difference are published; no numeric tolerance and no exclusion from the duration check itself (the vendor period_start is nominal on every real-release row)",
        period_end_basis="year(period_end) selects the periods; the vendor fiscal_year label is never used (D97/P11-7)",
        signal=N(res["signal"]),
        vintage_status="restated_unknown_vintage", exclude_from_PIT_claim=True,
        limited_label="fundamental-panel evidence LIMITED",
        derivation=(f"Assets(year y-1) / Assets(year y-2) - 1 = {int(a1)}/{int(a2)} - 1 = {res['signal']}; the y-1 period "
                    f"{res['period_y1']} and the y-2 period {res['period_y2']} are each selected by the WP7 W08 rule for "
                    f"their offset and both must be available by {decision['date'].isoformat()} (offset 1 carries the 18-month "
                    f"age rule, offset 2 has none — D30); low growth is the long leg (investment_sign)"),
    )


def emit_investment():
    out = dict(
        schema_version=1, fixture="wp11/02_investment",
        guide_refs=["[G p.11] investment row: 'Assets_y-1 / Assets_y-2 - 1'; 'Two eligible annual periods; long low growth, short high growth'; 'For asset growth, verify comparable fiscal durations and stable currency units. Flag mergers, reorganizations and denominator changes for review.'"],
        conventions_used=["specs/wp11_conventions.md S4.3/S7 (frozen by D97/U11-6/U11-7)", "specs/wp7_conventions.md W08 (offset 1 with 18 months, offset 2 with none; PROPOSED DEFAULT P7 approved by D30)"],
        sign=dict(investment_sign="long_low_growth_short_high_growth", source="[G p.11]; calibration_spec investment_sign"),
        currency_rule="statements are USD everywhere in this world; a non-USD period would be excluded with NON_USD_CURRENCY (D97/P11-13), unreachable here",
        decisions=[],
    )
    for d in DECISIONS:
        selected, excluded = [], []
        for k in PANEL_KEYS:
            rec = investment_record(k, d)
            (selected if rec["status"] == "selected" else excluded).append(rec)
        asc = sorted(selected, key=lambda r: (F(r["signal"]["fraction"]), r["entity"]))
        desc = sorted(selected, key=lambda r: (F(r["signal"]["fraction"]), r["entity"]), reverse=True)
        review = sorted([dict(entity=r["entity"], label="excluded_pair_review_only",
                              abs_growth=N(abs(F(r["would_be_growth_not_emitted"]["fraction"]))),
                              transition_entity_years=r["transition_entity_years"]) for r in excluded
                         if "would_be_growth_not_emitted" in r]
                        + [dict(entity=r["entity"], label="selected_pair", abs_growth=N(abs(F(r["signal"]["fraction"])))) for r in selected],
                        key=lambda r: (F(r["abs_growth"]["fraction"]), r["entity"]), reverse=True)
        out["decisions"].append(dict(
            decision=d["id"], decision_date=d["date"].isoformat(),
            formation_year=d["required_year"], comparison_year=d["comparison_year"],
            selected=selected, excluded=excluded,
            eligible_count=len(selected), excluded_count=len(excluded), panel_count=len(PANEL_KEYS),
            fraction_excluded=N(F(len(excluded), len(PANEL_KEYS))),
            fraction_excluded_basis="excluded_general_companies / all general-family companies of this world after the D59 exclusion (15); see SCHEMA.md UNRESOLVED",
            counts_derivation=f"eligible {len(selected)} + excluded {len(excluded)} = {len(PANEL_KEYS)} general-family companies; fraction excluded = {len(excluded)}/{len(PANEL_KEYS)}",
            exclusions_by_reason=summarize_exclusions(excluded),
            direction_check=dict(
                rule="low growth is the long leg, high growth the short leg ([G p.11]; investment_sign)",                ascending_growth_order=[r["entity"] for r in asc],
                descending_growth_order=[r["entity"] for r in desc],
                long_candidate_lowest_growth=asc[0]["entity"] if asc else None,
                short_candidate_highest_growth=desc[0]["entity"] if desc else None,
                derivation=("a ranking for direction only: the fixture world is far below the 100-name minimum, so no portfolio "
                            "is formed (WP8/WP9 minimum counts are out of scope here); the lowest growth name is the long candidate") if asc else "no eligible pair"),
            review_extremes=dict(
                rule="report-only ranking of |growth| with durations and periods; any exclusion or clip threshold is a future controller decision, no winsorization happens here (D97/U11-6/P11-12)",
                derivation="|growth| compared as exact fractions, descending; ties broken by entity key ascending; the transition pair of TRANS is listed with excluded_pair_review_only",
                ranking=review),
        ))
    dump("02_investment.yaml", out, COMMON_HEADER + "\nEXPECTED: asset growth Assets(y-1)/Assets(y-2)-1 with two eligible annual periods, the\nreport-only duration table, the transition entity-year exclusion (D97/U11-7) and the low-growth-long direction.")


# ======================================================================================================================
# 9. 03_formation.yaml
# ====================================================================================≠==================================
def formation_entity_record(entity_key, decision):
    fin = is_financial(entity_key)
    sels = {c: select(entity_key, c, decision) for c in CONCEPTS}
    visible_periods = sorted({r["period_end"] for c in CONCEPTS for r in visible_at(rows_for(entity_key, c), decision)})
    invisible = sorted({r["period_end"] for c in CONCEPTS for r in rows_for(entity_key, c)
                        if r["available_at"] > decision["instant"]})
    cands = sorted({r["period_end"] for c in CONCEPTS for r in visible_at(rows_for(entity_key, c), decision)
                    if r["period_end"][:4] == str(decision["required_year"])})
    selected = [c for c in CONCEPTS if sels[c]["status"] == "selected"]
    if fin:
        status, detail = "excluded", None
    elif selected:
        status, detail = "selected", None
    else:
        status, detail = "excluded", sels["revenue"]["detail"] if "revenue" in sels else sels["total_assets"]["detail"]
    rec = dict(entity=entity_key, kept_simfin_id=ENT[entity_key]["simfin_id"],
               statements_holder_simfin_id=holder_id(entity_key), financial_class=fin,
               visible_annual_periods_at_decision=visible_periods,
               annual_periods_not_yet_available=invisible,
               candidates_in_required_year=cands,
               transition_entity_years=transition_years(entity_key, decision),
               status=("excluded_financial" if fin else status),
               selected_period=None, concepts_selected=[], concepts_missing=[])
    if fin:
        rec["exclusion_code"] = f"financial_statement_meaning_{fin}"
        rec["reason_code"] = "unknown"
        rec["derivation"] = (f"flagged {fin}: statement family {', '.join(ENT[entity_key]['families'])} and SimFin industry id "
                             f"{ENT[entity_key]['industry_id']} ({ENT[entity_key]['industry_label']}); excluded from the accounting "
                             f"recipes and counted (D59 restated at recipe level; [G p.9]); stays in price-only diagnostics; its "
                             f"statement values seed no panel entry")
        return rec
    if selected and len(selected) == len(CONCEPTS):
        period = sels["revenue"]["row"]["period_end"] if "revenue" in sels else sels["total_assets"]["row"]["period_end"]
        row = sels["revenue"]["row"] if "revenue" in sels else sels["total_assets"]["row"]
        rec.update(selected_period=period, concepts_selected=list(CONCEPTS), concepts_missing=[],
                   selected_available_at=row["available_at"], selected_availability_basis=row["availability_basis"])
        rec["derivation"] = (f"visible annual periods ending in {decision['required_year']}: {cands}; latest = {period}; "
                             f"not stale (cutoff {minus_months(decision['date'], 18).isoformat()}); all six concepts resolve to "
                             f"the same period_end (same-period screen): SELECTED")
        return rec
    if selected:
        period = sels[selected[0]]["row"]["period_end"]
        missing = [c for c in CONCEPTS if sels[c]["status"] != "selected"]
        rec.update(selected_period=period, concepts_selected=selected,
                   selected_available_at=sels[selected[0]]["row"]["available_at"],
                   selected_availability_basis=sels[selected[0]]["row"]["availability_basis"])
        for c in missing:
            r = missing_entry_reason(entity_key, c, period)
            rc, dtl = r if r else (sels[c]["reason_code"], sels[c]["detail"])
            rec["concepts_missing"].append(dict(concept=c, reason_code=rc, detail=dtl))
        rec["derivation"] = (f"period {period} selected; concept(s) {', '.join(missing)} absent at that period "
                             f"({rec['concepts_missing'][0]['detail']}): the recipe that needs them excludes, the others proceed")
        return rec
    det = sels["revenue"]["detail"]
    rec.update(selected_period=None, concepts_selected=[],
               concepts_missing=[dict(concept=c, reason_code="unknown", detail=sels[c]["detail"]) for c in CONCEPTS],
               latest_visible_annual_period=(visible_periods[-1] if visible_periods else None))
    latest = visible_periods[-1] if visible_periods else None
    cutoff = minus_months(decision["date"], 18).isoformat()
    rec["derivation"] = (
        f"no visible annual period ends in {decision['required_year']} "
        + (f"(the filing of the {decision['required_year']} period is after the decision)" if invisible else "")
        + (f"; there are no visible rows for this concept" if not visible_periods else
           f"; the latest visible annual period is {latest} and it is "
           + ("STALE (period_end < cutoff " + cutoff + ")" if latest < cutoff else
              "NOT stale (period_end >= cutoff " + cutoff + "), so the exclusion detail is the YEAR rule"))
        + f"; detail = {det}; NO fallback to an earlier fiscal year (D29)")
    return rec


def emit_formation():
    out = dict(
        schema_version=1, fixture="wp11/03_formation",
        guide_refs=["[G p.11] 'At the June decision, find the issuer's latest eligible annual fiscal period ending in the previous calendar year. Require that the particular statement vintage was available by the decision. For an off-calendar fiscal year, use its actual fiscal end rather than forcing December. Set a maximum age of 18 months as a project staleness rule. A delayed filing can cause exclusion even when its fiscal year would ordinarily qualify.'"],
        conventions_used=["specs/wp11_conventions.md S5 (frozen by D97: restated basis primary, publish counterfactual labelled, year(period_end), no fallback, staleness)",
                          "specs/wp7_conventions.md W03/W08 + P6 detail vocabulary + P7 (staleness month arithmetic)",
                          "docs/decision_log.md D29 (no fallback to FY y-2), D30 (P7 approved), D44 MINOR-2 (restated availability)"],
        selection_rule=dict(
            step1="rows with available_at <= d (equality counts as available)",
            step2="latest version per (entity, period, concept); version = 1 on every row of this world",
            step3=f"candidates = annual periods with year(period_end) = y-1; if several (a transition period), take the latest period_end",
            step4="no candidate: the missing detail is the first that applies of NO_VISIBLE_ROWS / STALE_OVER_MAX_AGE / NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR; NO fallback to y-2 (D29)",
            staleness="stale iff period_end < (the local date of d minus 18 calendar months, day clamped); age exactly 18 months is allowed (WP7 P7)",
            same_period_screen="the concepts of one recipe must resolve to the same period_end; a mismatch would exclude with PERIOD_MISMATCH_ACROSS_CONCEPTS (D97/P11-5; not exercised: this world has no mismatch, see SCHEMA.md)"),
        decisions=[],
    )
    for d in DECISIONS:
        entities = [formation_entity_record(k, d) for k in PANEL_KEYS + FINANCIAL_KEYS]
        per_recipe = {}
        excl_counts = {}
        for recipe, key in (("value_book_equity_leg", "value"), ("op_proxy", "op_proxy"),
                            ("gross_profitability_optional", "gross_profitability_optional"), ("investment", "investment")):
            elig, exc, pb = 0, 0, 0
            reasons = {}
            for k in PANEL_KEYS:
                r = run_recipe(k, key, d)
                ok = r["status"] in ("selected", "numerator_leg")
                elig += 1 if ok else 0
                exc += 0 if ok else 1
                if not ok:
                    kk = (r["reason_code"], r["detail"], r["stage"])
                    reasons[kk] = reasons.get(kk, 0) + 1
            # publish counterfactual: same recipes on the publish basis
            for k in PANEL_KEYS:
                if recipe == "value_book_equity_leg":
                    s = select(k, "total_equity", d, basis="publish")
                    if s["status"] == "selected" and F(s["row"]["value"]) > 0:
                        pb += 1
                elif recipe == "op_proxy":
                    ss = {c: select(k, c, d, basis="publish") for c in OP_CONCEPTS}
                    if all(s["status"] == "selected" for s in ss.values()) and len({s["row"]["period_end"] for s in ss.values()}) == 1 \
                       and F(ss["total_equity"]["row"]["value"]) > 0 and missing_entry_reason(k, "selling_general_administrative", ss["revenue"]["row"]["period_end"]) is None:
                        pb += 1
                elif recipe == "gross_profitability_optional":
                    ss = {c: select(k, c, d, basis="publish") for c in GP_CONCEPTS}
                    if all(s["status"] == "selected" for s in ss.values()) and len({s["row"]["period_end"] for s in ss.values()}) == 1:
                        pb += 1
                else:
                    s1 = select(k, "total_assets", d, basis="publish")
                    if s1["status"] == "selected":
                        vis = sorted([r for r in rows_for(k, "total_assets") if r["publish_available_at"] <= d["instant"]],
                                     key=lambda r: r["period_end"])
                        c2 = [r for r in vis if r["period_end"][:4] == str(d["comparison_year"])]
                        tset = transition_years(k, d)
                        if c2 and str(d["required_year"]) not in tset and str(d["comparison_year"]) not in tset:
                            pb += 1
            per_recipe[recipe] = dict(
                eligible=elig, excluded=exc, panel_count=len(PANEL_KEYS),
                fraction_excluded=N(F(exc, len(PANEL_KEYS))),
                publish_basis_counterfactual_eligible=pb,
                exclusions_by_reason=[dict(reason_code=a, detail=b, stage=c, count=n) for (a, b, c), n in sorted(reasons.items())])
        # availability counts (P11-14 / S11.5)
        avail_general = sum(1 for k in PANEL_KEYS if any(r["period_end"][:4] == str(d["required_year"]) for c in CONCEPTS for r in visible_at(rows_for(k, c), d)))
        avail_all = sum(1 for k in PANEL_KEYS + FINANCIAL_KEYS if any(r["period_end"][:4] == str(d["required_year"]) for c in CONCEPTS for r in visible_at(rows_for(k, c), d)))
        pub_late = sum(1 for k in PANEL_KEYS if any(r["period_end"][:4] == str(d["required_year"]) and r["publish_available_at"] > d["instant"] for c in CONCEPTS for r in rows_for(k, c)))
        res_late = sum(1 for k in PANEL_KEYS if any(r["period_end"][:4] == str(d["required_year"]) and r["available_at"] > d["instant"] for c in CONCEPTS for r in rows_for(k, c)))
        out["decisions"].append(dict(
            decision=d["id"], decision_date=d["date"].isoformat(), decision_instant=f"{d['date'].isoformat()}T20:00:00Z",
            y=d["y"], required_year=d["required_year"], comparison_year=d["comparison_year"],
            staleness_cutoff=minus_months(d["date"], 18).isoformat(),
            staleness_cutoff_derivation=f"local date of d minus 18 calendar months (day clamped): {d['date'].isoformat()} - 18 months = {minus_months(d['date'], 18).isoformat()}",
            entities=entities,
            counts=dict(
                panel_entities=len(PANEL_KEYS),
                panel_definition="all general-family companies of this world after the D59 exclusion (15); the alias member 760017 is not a separate entity (its statements belong to the kept id 760018)",
                counts_derivation="every per-recipe count is over the 15 general-family companies; eligible + excluded = 15 in each recipe; the two availability counts are over the same 15 (all-families variant adds the bank and the insurer)",
                entities_with_any_y_minus_1_period_available=avail_general,
                entities_with_any_y_minus_1_period_available_all_families=avail_all,
                per_recipe=per_recipe,
                publish_counterfactual=dict(
                    label="labelled sensitivity, NOT PIT evidence (D97/U11-3): the publish-basis counterfactual counts entities eligible if publish_available_at were used instead of available_at",
                    note="never merged with the primary restated-basis counts"),
                original_publish_available_after_decision=pub_late,
                restated_available_after_decision=res_late,
                availability_counts_derivation=(
                    f"entities with any y-1 ({d['required_year']}) period whose available_at <= d: {avail_general} general / {avail_all} all families; "
                    f"entities with a y-1 period whose ORIGINAL publish availability is after d (true delayed filings): {pub_late}; "
                    f"entities with a y-1 period whose restated availability is after d: {res_late} (S11.5 pattern; D29 applies to both)")),
            staleness_probes=staleness_probes(d),
        ))
    out["hand_worked_formation"] = hand_worked()
    dump("03_formation.yaml", out, COMMON_HEADER + "\nEXPECTED: the June formation per decision: which fiscal period every entity selects per concept,\nthe exclusion details, the per-decision published counts, the publish counterfactual and the staleness probes.")


def staleness_probes(d):
    cutoff = minus_months(d["date"], 18)
    probes = []
    for days, lab in ((-1, "one day older than the cutoff"), (0, "exactly on the cutoff"), (1, "one day younger")):
        pe = cutoff + dt.timedelta(days=days)
        probes.append(dict(period_end=pe.isoformat(), age_offset_days=days,
                           stale=pe.isoformat() < cutoff.isoformat(), label=lab))
    return dict(decision=d["id"], cutoff=cutoff.isoformat(),
                derivation=f"cutoff = {d['date'].isoformat()} minus 18 calendar months = {cutoff.isoformat()}; stale iff period_end < cutoff; a period ending exactly on the cutoff is NOT stale (WP7 P7)",
                probes=probes,
                note="with a June decision the required year y-1 makes the offset-1 rule unreachable (any period ending in y-1 is at most ~18.0 months old); the rule still governs the cascade when the latest visible annual period is older (STALE_OVER_MAX_AGE), and the offset-2 period has no age rule at all (D30)")


def hand_worked():
    ex = []
    # OP01 at D1: every step of the selection spelled out
    rows = {r["period_end"]: r for r in rows_for("OP01", "revenue")}
    ex.append(dict(entity="OP01", decision="D1", question="which annual period is the formation period?",
                   visible_rows=[dict(period_end=p, available_at=r["available_at"], availability_basis=r["availability_basis"], publish_date=r["publish_date"])
                                 for p, r in sorted(rows.items())],
                   steps=[f"step 1: available_at <= 2024-06-28T20:00:00Z keeps 2022-12-31 (2023-02-16T21:00:00Z) and 2023-12-31 (2024-02-21T21:00:00Z); 2024-12-31 (2025-02-21T21:00:00Z) is not yet available",
                          "step 2: version = 1 on every row: identity",
                          "step 3: candidates ending in 2023 = [2023-12-31]; latest = 2023-12-31",
                          "step 4/5: 2023-12-31 >= cutoff 2022-12-28: not stale",
                          "selected period 2023-12-31; availability_basis publish_date; vintage restated_unknown_vintage; exclude_from_PIT_claim true"],
                   selected_period="2023-12-31",
                   derivation="steps 1-5 above: 2023-12-31 is the latest period ending in 2023 available by d; not stale"))
    # JAN at D2: the vendor label trap and the decision-year rule
    jrows = {r["period_end"]: r for r in rows_for("JAN", "revenue")}
    ex.append(dict(entity="JAN", decision="D2",
                   question="does the vendor fiscal_year label select the period?",
                   visible_rows=[dict(period_end=p, vendor_fiscal_year=r["fiscal_year"], year_of_period_end=p[:4], available_at=r["available_at"]) for p, r in sorted(jrows.items())],
                   steps=["year(period_end) decides, NOT the vendor fiscal_year (D97/P11-7; measured 6.6% divergence)",
                          "the row ending 2025-01-31 (vendor label FY2024) is visible at D2 but its period_end is in the DECISION year: it is not a candidate (WP7 W08 rule 5)",
                          "candidates ending in 2024 = [2024-01-31]; selected period 2024-01-31 (vendor label FY2023)"],
                   selected_period="2024-01-31",
                   derivation="year(2024-01-31) = 2024 = y-1; year(2025-01-31) = 2025 = the decision year: not chosen even though it is available (WP7 W08 rule 5)",
                   wrong_vendor_label_selection=dict(period_end="2025-01-31", vendor_fiscal_year=2025 - 1,
                                                     note="what a vendor-label implementation would wrongly pick; its OP proxy would be 55/340 NOT the fixture's 3/16"),
                   ))
    # DLAY at D1: delayed filing, no fallback
    drows = {r["period_end"]: r for r in rows_for("DLAY", "revenue")}
    ex.append(dict(entity="DLAY", decision="D1",
                   question="is there a fallback to FY y-2?",
                   visible_rows=[dict(period_end=p, publish_date=r["publish_date"], available_at=r["available_at"]) for p, r in sorted(drows.items())],
                   steps=["the FY2023 row (period_end 2023-12-31) is filed 2024-07-20: publish_available_at 2024-07-22T20:00:00Z > d, so it is NOT visible (layer 1 reads available_at only)",
                          "no visible annual period ends in 2023; the latest visible annual period 2022-12-31 >= cutoff 2022-12-28 is not stale, so the detail is NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR",
                          "the FY2022 rows ARE visible and fresh and would give an OP proxy of 180/450 = 2/5 - but NO fallback to fiscal year y-2 is applied (D29; [G p.11] 'A delayed filing can cause exclusion even when its fiscal year would ordinarily qualify')"],
                   selected_period=None,
                   derivation="no candidate for the required year; the older period is not used (D29); the fallback value is recorded as a labelled non-emitted reference only",
                   fallback_value_not_emitted=N(F(180, 450))))
    return ex


# ======================================================================================================================
# 10. 04_value_refusal.yaml and 05_panels_and_labels.yaml
# ======================================================================================================================
def emit_value_refusal():
    out = dict(
        schema_version=1, fixture="wp11/04_value_refusal",
        guide_refs=["[G p.11] 'Join December market equity for value only if the security mapping is supported at both dates. ... Reconcile company-level accounting against security-level market equity so multiple share classes do not double-count equity.'", "[G p.11] free-data boundary"],
        conventions_used=["specs/wp11_conventions.md S6 (frozen by D97/U11-4/U11-5)", "docs/exceptions.md E3", "specs/calibration_spec.yaml unresolved.historical_market_equity"],
        refusal_contract=dict(
            status="UNRESOLVED",
            reason_code="market_equity_unvalidated",
            refusal_wording="UNRESOLVED / LIMITED — market equity unavailable (E3)",
            wording_source="D97 (U11-4/U11-5) quoting the plan WP11 'value is UNRESOLVED / LIMITED, not approximated'; [G p.11] 'There is no honest shortcut from current accounting values to a fully point-in-time historical panel.'",
            free_data_boundary_result_strings=["price-factor validation completed", "fundamental-panel evidence limited"],
            free_data_boundary_note="the two sealed [G p.11] results are emitted as separate labelled lines; the first is the price-factor (WP9/WP10) result, the second is the accounting result of this panel (lowercase 'limited' exactly as [G p.11] writes it; the frozen spec label is uppercase LIMITED)",
            limited_label="fundamental-panel evidence LIMITED",
            ratio_emitted=False,
            serialization_of_a_value_ratio_raises="VALUE_UNRESOLVED_E3",
            permitted_evidence="numerator availability only: Total Equity > 0 with its selected period, and raw December-ME input rows (never a product, never a market equity, never a ratio)",
            unblocking="E3 closure (SEC verification of shares plus a reliable shares series), a new controller decision and a new freeze (S6)",
        ),
        december_market_equity_raw_candidates=[
            dict(security_id="OPA1", simfin_id=760001, date="2023-12-29", close="40.00", shares_outstanding=10000000,
                 status="raw_input_only_not_market_equity", used_in_any_signal=False,
                 note="the raw December y-1 candidate exists and is NOT used: the refusal is not about the input's presence (E3)"),
        ],
        decisions=[],
    )
    for d in DECISIONS:
        leg, excluded = [], []
        for k in PANEL_KEYS:
            r = run_recipe(k, "value", d)
            if r["status"] == "numerator_leg":
                leg.append(dict(entity=k, period=r["period"], total_equity=N(r["total_equity"]),
                                positive_book_equity=True,
                                derivation=f"Total Equity = {int(r['total_equity'])} > 0 at {r['period']}: the numerator-availability leg ([G p.11] 'positive common book equity'); the ratio is NOT computed"))
            else:
                rec = dict(entity=k, status="excluded", reason_code=r["reason_code"], detail=r["detail"], stage=r["stage"])
                if r["detail"] == "NON_POSITIVE_BOOK_EQUITY":
                    rec["period"] = r["period"]
                    rec["total_equity"] = N(r["total_equity"])
                    rec["derivation"] = f"Total Equity = {int(r['total_equity'])} <= 0 at {r['period']}: excluded from the numerator leg (NON_POSITIVE_BOOK_EQUITY; [G p.11] 'positive common book equity')"
                else:
                    rec["derivation"] = f"no numerator period: {r['detail']} (selection stage {r['stage']})"
                excluded.append(rec)
        dec = next(x for x in DECISIONS if x["id"] == d["id"])
        me_date = DECEMBER_SESSIONS[d["comparison_year"] if False else d["y"] - 1]
        out["decisions"].append(dict(
            decision=d["id"], decision_date=d["date"].isoformat(),
            value=dict(
                status="UNRESOLVED", reason_code="market_equity_unvalidated",
                refusal_wording="UNRESOLVED / LIMITED — market equity unavailable (E3)",
                limited_label="fundamental-panel evidence LIMITED",
                ratio_emitted=False,
                numerator_leg=dict(count=len(leg), entities=leg),
                excluded_from_numerator_leg=excluded,
                numerator_leg_count=len(leg),
                counts_derivation=f"numerator leg {len(leg)} + excluded {len(excluded)} = {len(PANEL_KEYS)} general-family companies; the leg counts entities with a selected period and Total Equity > 0, nothing else is computed",
                panel_count=len(PANEL_KEYS),
                december_market_equity_date=me_date.isoformat(),
                december_market_equity_date_derivation=f"last NYSE session of December {d['y'] - 1} (M01/D59 convention, D97/P11-9): {me_date.isoformat()}",
                december_market_equity_candidate=(dict(security_id="OPA1", simfin_id=760001, date="2023-12-29",
                                                       close="40.00", shares_outstanding=10000000,
                                                       status="raw_input_only_not_market_equity", used_in_any_signal=False)
                                                  if d["id"] == "D1" else
                                                  dict(candidate_present_in_this_fixture=False,
                                                       note="the single raw candidate row of this fixture world is at the D1 December date; the refusal does not depend on the candidate's presence (E3)")),
                required_conditions_if_E3_closes=dict(
                    december_date=f"last NYSE session of December {d['y'] - 1}",
                    supported_at_both_dates=True,
                    same_security_identity=True,
                    source="[G p.11]; D97/P11-9; specifications only - nothing here is computed or validated"),
            )))
    dump("04_value_refusal.yaml", out, COMMON_HEADER + "\nEXPECTED: the Value = UNRESOLVED refusal under E3: the numerator (positive common book equity)\nis computed and published as availability evidence; the ratio is REFUSED with the D97 wording and never emitted.")


def emit_panels_and_labels():
    rows_by_basis = {}
    for r in ROWS:
        rows_by_basis[r["availability_basis"]] = rows_by_basis.get(r["availability_basis"], 0) + 1
    representative = None
    rr = [r for r in rows_for("RSTD", "revenue") if r["period_end"] == "2024-12-31"][0]
    representative = dict(entity="RSTD", kept_simfin_id=760014, decision="D2", concept="revenue",
                          concept_path=rr["concept_path"], period_end=rr["period_end"],
                          publish_date=rr["publish_date"], publish_available_at=rr["publish_available_at"],
                          restated_date=rr["restated_date"], restated_available_at=rr["restated_available_at"],
                          available_at=rr["available_at"], availability_basis=rr["availability_basis"],
                          vintage_status=rr["vintage_status"], exclude_from_PIT_claim=True,
                          label="fundamental-panel evidence LIMITED",
                          derivation=("the vendor Restated Date (2025-02-20) is later than the Publish Date (2025-02-10), so the usable "
                                      "value is the RESTATED value and available_at = D9(2025-02-20) = 2025-02-21T21:00:00Z (D44 MINOR-2); "
                                      "the row is carried in the EXPLORATORY panel only, flagged restated_unknown_vintage and "
                                      "exclude_from_PIT_claim = true (E1/D39); a PIT claim from it is refused at serialization"))
    fin_counts = {d["id"]: dict(bank=1, insurer=1, note="stay in the price-only diagnostics and in the WP8 N; excluded from every accounting recipe (D59)") for d in DECISIONS}
    out = dict(
        schema_version=1, fixture="wp11/05_panels_and_labels",
        guide_refs=["[G p.11] 'If the free SimFin export contains only latest-restated values, issue two separate results: price-factor validation completed; fundamental-panel evidence limited.'", "[G p.6] exploratory accounting panel", "[G p.9] banks/insurers"],
        conventions_used=["specs/wp11_conventions.md S5.2/S9/S10 (frozen by D97/P11-8/P11-10/P11-11)", "docs/exceptions.md E1/E3", "docs/decision_log.md D39, D44 MINOR-1, D59"],
        labels=dict(
            calibration_fundamental_data_status="LIMITED",
            accounting_evidence_label="fundamental-panel evidence LIMITED",
            free_data_boundary_result_strings=["price-factor validation completed", "fundamental-panel evidence limited"],
            note="[G p.11] spells the second string with a lowercase 'limited' in the body; the frozen spec label is uppercase LIMITED. The stage-2 report uses both strings exactly where they appear, never one in place of the other (D97/S5.2)."),
        exploratory_panel=dict(
            rule="every selected statement row carries vintage_status = restated_unknown_vintage and exclude_from_PIT_claim = true; the panel never certifies a PIT fundamental factor; a PIT claim is refused at serialization (E1/D39; D97/P11-8)",
            row_flags=dict(total_statement_rows=len(ROWS),
                           restated_unknown_vintage=sum(1 for r in ROWS if r["vintage_status"] == "restated_unknown_vintage"),
                           exclude_from_PIT_claim_on_selected_rows=True,
                           availability_basis_mix=rows_by_basis),
            representative_restated_only_row=representative,
            pit_claim_refused=True),
        financial_exclusions=dict(
            rule="a company in a bank/insurance statement family OR with the D59 SimFin industry ids is excluded from the accounting recipes with financial_statement_meaning_bank / financial_statement_meaning_insurer and counted; it remains in the price-only diagnostics and in the WP8 N ([G p.9]; D59)",
            entities=[dict(entity="BANK", simfin_id=760015, statement_families=["income-banks", "balance-banks"], simfin_industry_id=104002, exclusion_code="financial_statement_meaning_bank"),
                      dict(entity="INSU", simfin_id=760016, statement_families=["income-insurance", "balance-insurance"], simfin_industry_id=104005, exclusion_code="financial_statement_meaning_insurer")],
            per_decision=fin_counts),
        identifier_reconciliation=dict(
            rule="each statement simfin_id maps to at most one identifier-map security; alias-held statements are attributed to the group's kept id exactly once (D44 MINOR-1; S10)",
            alias_group=dict(kept=dict(simfin_id=760018, ticker="ALKD", included=True),
                             excluded=dict(simfin_id=760017, ticker="ALEX", included=False, exclusion_reason="alias_of_other_simfin_id", alias_of=760018),
                             statements_held_by="760017 (the EXCLUDED member) on every row",
                             resolution="all statement rows of 760017 are attributed to 760018 before the panel join; the group contributes one company to every count",
                             measured_context="the release has 22 alias groups; 8 hold statements only on the excluded member, which is the case fixtured here (S11.7)"),
            multi_class_unresolved="none in this world (the release has 46 ids, 21 with statements; not fixtured here)",
            no_double_count="no group holds statements on both members in this world, so no equity can be counted twice"),
        december_market_equity_path=dict(
            rule="December ME enters ONLY through the value recipe, which refuses under E3; the bars table carries one raw candidate row (close and shares_outstanding as supplied, never multiplied)",
            raw_candidate_rows=1,
            note="the formation-date close bars exist for every included security at both decision dates; no market equity and no weight path is fixtured (E3)"),
    )
    dump("05_panels_and_labels.yaml", out, COMMON_HEADER + "\nEXPECTED: exploratory-panel flags and labels, the two [G p.11] sealed strings, the D59 financial\nexclusions and the alias-to-kept-id reconciliation.")


# ======================================================================================================================
# 11. Manifest
# ======================================================================================================================
def write_manifest():
    names = sorted(n for n in os.listdir(HERE) if os.path.isfile(os.path.join(HERE, n)) and n != "MANIFEST.sha256")
    lines = []
    for n in names:
        with open(os.path.join(HERE, n), "rb") as fh:
            lines.append(f"{hashlib.sha256(fh.read()).hexdigest()}  {n}")
    with open(os.path.join(HERE, "MANIFEST.sha256"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main():
    emit_inputs()
    emit_statement_csv()
    emit_bars_csv()
    emit_op_proxy()
    emit_investment()
    emit_formation()
    emit_value_refusal()
    emit_panels_and_labels()
    write_manifest()
    print("wrote wp11 fixtures:", len(ROWS), "statement rows")


if __name__ == "__main__":
    main()
