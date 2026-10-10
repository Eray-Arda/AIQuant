#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""Independent self-check of the WP11 hand fixtures (stdlib + PyYAML + fractions + decimal only; imports no
project code and nothing from build_fixture.py: the builder is a SEPARATE implementation).

It re-derives everything the fixture files claim, from the fixture INPUTS (statements.csv, 00_inputs.yaml,
bars.csv) and from the frozen rules only:

  A  the NYSE calendar 2022-2025 from RULES, asserted equal to the published holiday lists of 00_inputs.yaml;
     the June decision dates (last session of June), the December sessions, all D9 availability instants and
     the 18-month cutoffs (month arithmetic with day clamping), recomputed per statement row.
  B  statement-row invariants: units/currency USD, FY type, version 1, the D44 MINOR-2 availability choice,
     the nominal period_start basis, the vendor fiscal_year label, no duplicate (id, concept, period_end).
  C  the June formation per decision per entity per concept: visibility, candidates, latest-period rule,
     staleness cascade (NO_VISIBLE_ROWS / STALE_OVER_MAX_AGE / NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR),
     the same-period screen, the transition entity-years  -> file 03 (and the alias mapping of 05).
  D  the recipes in exact Fractions from the CSV values: OP proxy with the -value sign normalization, the
     optional gross profitability benchmark, the value numerator leg and the E3 refusal, asset growth with the
     two offsets and the transition exclusion -> files 01, 02, 04.
  E  the published counts per decision and recipe, the exclusions-by-reason tables, the publish-basis
     counterfactual (labelled) and the two availability counts -> files 01, 02, 03.
  F  labels and flags: the mandatory "OP proxy" label, the GP label never "operating profitability", the
     exploratory-panel flags, the LIMITED label, the two sealed [G p.11] strings, the D97 refusal wording.
  G  structure: every number mapping sits under a record carrying a derivation, decimals match fractions,
     no YAML float anywhere, reason/detail vocabulary, missing is never zero, the MANIFEST.sha256 hashes.

Exit code 0 only if everything agrees.  Usage: python3 verify_oracle.py   (run from anywhere)
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import os
import sys
from decimal import Decimal, localcontext
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES: list[str] = []
CHECKS = 0

REASON_CODES = ["pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"]
DETAIL_CODES = ["NO_VISIBLE_ROWS", "UNVERIFIED_VINTAGE_ONLY", "NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR",
                "STALE_OVER_MAX_AGE", "vendor_blank", "PERIOD_MISMATCH_ACROSS_CONCEPTS", "NON_POSITIVE_BOOK_EQUITY",
                "NOT_COMPARABLE_FISCAL_DURATION", "NON_USD_CURRENCY", "publish_date_before_period_end"]
OP_LABEL = "OP proxy"
LIMITED_LABEL = "fundamental-panel evidence LIMITED"
REFUSAL_WORDING = "UNRESOLVED / LIMITED — market equity unavailable (E3)"
SEALED_STRINGS = ["price-factor validation completed", "fundamental-panel evidence limited"]


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_csv(name):
    with open(os.path.join(HERE, name), encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


# ======================================================================================================================
# A. calendar from rules (independent implementation)
# ======================================================================================================================
def nth_weekday(y, m, wd, n):
    d = dt.date(y, m, 1) + dt.timedelta(days=(wd - dt.date(y, m, 1).weekday()) % 7)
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
    return dt.date(y, (h + l - 7 * m + 114) // 31, (h + l - 7 * m + 114) % 31 + 1)


def observe(d, new_year=False):
    if d.weekday() == 5:
        return None if new_year else d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def holiday_set(y):
    h = {observe(dt.date(y, 1, 1), True), nth_weekday(y, 1, 0, 3), nth_weekday(y, 2, 0, 3),
         easter(y) - dt.timedelta(days=2), last_weekday(y, 5, 0), observe(dt.date(y, 6, 19)), observe(dt.date(y, 7, 4)),
         nth_weekday(y, 9, 0, 1), nth_weekday(y, 11, 3, 4), observe(dt.date(y, 12, 25))}
    h.discard(None)
    return {d for d in h if d}


HOL = set().union(*[holiday_set(y) for y in (2022, 2023, 2024, 2025)])
SPECIAL = {dt.date(2025, 1, 9)}


def session(d):
    return d.weekday() < 5 and d not in HOL and d not in SPECIAL


def next_session(d):
    x = d + dt.timedelta(days=1)
    while not session(x):
        x += dt.timedelta(days=1)
    return x


def edt(d):
    return nth_weekday(d.year, 3, 6, 2) <= d < nth_weekday(d.year, 11, 6, 1)


def close_utc(d):
    return f"{d.isoformat()}T{'20' if edt(d) else '21'}:00:00Z"


def midnight_utc(d):
    return f"{d.isoformat()}T{'04' if edt(d) else '05'}:00:00Z"


def month_minus(d, n):
    y, m = d.year, d.month - n
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    last = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m, min(d.day, last))


def month_end_session(y, m):
    d = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
    while not session(d):
        d -= dt.timedelta(days=1)
    return d


def months_between(a, b):
    return (b.year - a.year) * 12 + (b.month - a.month) + (1 if b.day > a.day else 0)


# ======================================================================================================================
# B. inputs and number helpers
# ======================================================================================================================
def fnum(x):
    return F(x["fraction"])


def check_num(x, expected: F, label: str) -> None:
    global CHECKS
    CHECKS += 1
    if not (isinstance(x, dict) and set(x) >= {"fraction", "decimal", "decimal_is_exact"}):
        FAILURES.append(f"{label}: not a number mapping")
        return
    got = F(x["fraction"])
    if got != expected:
        FAILURES.append(f"{label}: fraction {got} != re-derived {expected}")
    dec = Decimal(x["decimal"])
    if x["decimal_is_exact"]:
        if F(dec) != expected:
            FAILURES.append(f"{label}: exact decimal {x['decimal']} != {expected}")
    else:
        if abs(F(dec) - expected) > F(1, 10 ** 14):
            FAILURES.append(f"{label}: rounded decimal {x['decimal']} too far from {expected}")
        d = expected.denominator
        for p in (2, 5):
            while d % p == 0:
                d //= p
        if d == 1:
            FAILURES.append(f"{label}: marked inexact but {expected} terminates")


def check_derivations(node, path="", has=False):
    global CHECKS
    if isinstance(node, dict):
        here = has or any("derivation" in str(k) for k in node)
        if "fraction" in node and "decimal" in node:
            CHECKS += 1
            if not here:
                FAILURES.append(f"{path}: number mapping without a derivation on its record or an ancestor")
            return
        for k, v in node.items():
            check_derivations(v, f"{path}/{k}", here)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            check_derivations(v, f"{path}[{i}]", has)


def check_no_float(node, path=""):
    global CHECKS
    if isinstance(node, float):
        CHECKS += 1
        FAILURES.append(f"{path}: YAML float found (never allowed)")
    elif isinstance(node, dict):
        for k, v in node.items():
            check_no_float(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            check_no_float(v, f"{path}[{i}]")


def check_vocab(node, path="", extra=frozenset()):
    """Every reason_code is in the [G p.7] list OR one of the documented project codes passed in `extra`
    (only the E3 refusal code market_equity_unvalidated is allowed outside the [G p.7] list);
    every detail is in the frozen detail vocabulary."""
    if isinstance(node, dict):
        if "reason_code" in node and isinstance(node["reason_code"], str):
            check(node["reason_code"] in REASON_CODES or node["reason_code"] in extra,
                  f"{path}: reason_code {node['reason_code']} outside the vocabulary")
        if "detail" in node and isinstance(node["detail"], str) and node["detail"] not in ("", None):
            check(node["detail"] in DETAIL_CODES, f"{path}: detail {node['detail']} outside the fixture vocabulary")
        for k, v in node.items():
            check_vocab(v, f"{path}/{k}", extra)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            check_vocab(v, f"{path}[{i}]", extra)


# ======================================================================================================================
# loads
# ======================================================================================================================
INPUTS = load("00_inputs.yaml")
OPFX = load("01_op_proxy.yaml")
INVFX = load("02_investment.yaml")
FORMFX = load("03_formation.yaml")
VALFX = load("04_value_refusal.yaml")
PANFX = load("05_panels_and_labels.yaml")
ROWS = load_csv("statements.csv")
BARS = load_csv("bars.csv")

DECISIONS = {}
for d0 in INPUTS["decisions"]:
    date = dt.date.fromisoformat(d0["decision_date"])
    DECISIONS[d0["id"]] = dict(id=d0["id"], date=date, instant=d0["decision_instant"], y=d0["y"],
                               required_year=d0["formation_year"], comparison_year=d0["comparison_year"])
ENT_META = {e["key"]: e for e in INPUTS["entities"]}
FINANCIAL = {k: e["financial_class"] for k, e in ENT_META.items() if e.get("financial_class")}
GENERAL = [k for k, e in ENT_META.items() if not e.get("financial_class") and k != "ALEX"]
IDMAP = {m["simfin_id"]: m for m in INPUTS["identifier_map"]}
MISSING = {(m["simfin_id"], m["concept"], m["period_end"]): (m["reason"], m["detail"]) for m in INPUTS["missing_entries"]}
HOLDER = {k: e["statements_holder_simfin_id"] for k, e in ENT_META.items()}
BY_KEY = {}
for r in ROWS:
    BY_KEY.setdefault((int(r["simfin_id"]), r["concept"]), []).append(r)
VALUES = {(int(r["simfin_id"]), r["concept"], r["period_end"]): F(r["value"]) for r in ROWS}


def by_holder(entity, concept):
    return sorted(BY_KEY.get((HOLDER[entity], concept), []), key=lambda r: r["period_end"])


# ======================================================================================================================
# A2. calendar facts against the inputs and the published lists
# ======================================================================================================================
def verify_calendar():
    for y, lst in INPUTS["calendar"]["published_holidays"].items():
        derived = sorted(d.isoformat() for d in holiday_set(int(y)))
        check(derived == sorted(lst), f"holiday set {y} differs from the published list: {set(derived) ^ set(lst)}")
    check(INPUTS["calendar"]["special_closures"] == ["2025-01-09"], "special closures list")
    for did, d in DECISIONS.items():
        check(month_end_session(d["y"], 6) == d["date"], f"{did}: decision date is not the last June session")
        check(d["instant"] == close_utc(d["date"]), f"{did}: decision instant {d['instant']} != {close_utc(d['date'])}")
        check(d["required_year"] == d["y"] - 1 and d["comparison_year"] == d["y"] - 2, f"{did}: year offsets")
    for y, ds in INPUTS["calendar"]["december_sessions"].items():
        check(month_end_session(int(y), 12).isoformat() == ds, f"December {y} session mismatch")
    # the staleness cutoff recomputed
    for d0 in INPUTS["decisions"]:
        d = DECISIONS[d0["id"]]
        check(month_minus(d["date"], 18).isoformat() == d0["staleness_cutoff"],
              f"{d0['id']}: cutoff {d0['staleness_cutoff']} != recomputed {month_minus(d['date'], 18).isoformat()}")


# ======================================================================================================================
# B2. statement rows
# ======================================================================================================================
def verify_rows():
    seen = set()
    for r in ROWS:
        sid, con, pe = int(r["simfin_id"]), r["concept"], r["period_end"]
        key = (sid, con, pe)
        check(key not in seen, f"duplicate statement row {key}")
        seen.add(key)
        check(r["units"] == "USD" and r["currency"] == "USD", f"row {key}: units/currency")
        check(r["fiscal_period_type"] == "FY" and r["version"] == "1", f"row {key}: type/version")
        check(r["vintage_status"] == "restated_unknown_vintage", f"row {key}: vintage status")
        pub = dt.date.fromisoformat(r["publish_date"])
        check(r["published_at"] == midnight_utc(pub), f"row {key}: published_at {r['published_at']}")
        check(r["publish_available_at"] == close_utc(next_session(pub)), f"row {key}: publish_available_at")
        if r["restated_date"]:
            res = dt.date.fromisoformat(r["restated_date"])
            check(r["restated_available_at"] == close_utc(next_session(res)), f"row {key}: restated_available_at")
            if res > pub:
                check(r["availability_basis"] == "restated_date" and r["available_at"] == r["restated_available_at"],
                      f"row {key}: D44 MINOR-2 restated basis")
            else:
                check(r["availability_basis"] == "publish_date" and r["available_at"] == r["publish_available_at"],
                      f"row {key}: restated not later -> publish basis")
        else:
            check(not r["restated_date"] and not r["restated_available_at"], f"row {key}: empty restated fields")
            check(r["availability_basis"] == "publish_date" and r["available_at"] == r["publish_available_at"],
                  f"row {key}: publish basis")
        pe_d = dt.date.fromisoformat(pe)
        if r["period_start_basis"] == "nominal_12_months_not_from_vendor":
            check(r["period_start"] == month_minus(pe_d, 12).isoformat(), f"row {key}: nominal period_start")
        else:
            check(r["period_start_basis"] == "vendor_reported", f"row {key}: unknown period_start basis")
        # vendor fiscal_year label: the fiscal year is named by its start year
        check(str(r["fiscal_year"]) == str(pe_d.year - 1 if pe_d.month < 4 else pe_d.year), f"row {key}: fiscal_year label")
        check(int(r["value"]) != 0 or con in ("total_equity",), f"row {key}: zero value (missing is never zero)")
    # the one missing entry: no statement row for it
    for (sid, con, pe), (reason, detail) in MISSING.items():
        check(reason == "unknown" and detail == "vendor_blank", "missing entry vocabulary")
        check((sid, con, pe) not in VALUES, "a missing entry must have no statement row")
    check(len(MISSING) == 1, "exactly one missing entry is fixtured")


# ======================================================================================================================
# C. selection (independent implementation of WP7 W03/W08 on this world)
# ======================================================================================================================
def visible_rows(entity, concept, dec, clock="available_at"):
    vis = [r for r in by_holder(entity, concept) if r[clock] <= dec["instant"]]
    vis.sort(key=lambda r: r["period_end"])
    return vis


def select(entity, concept, dec, clock="available_at"):
    cutoff = month_minus(dec["date"], 18).isoformat()
    vis = visible_rows(entity, concept, dec, clock)
    cands = [r for r in vis if r["period_end"][:4] == str(dec["required_year"])]
    if cands:
        sel = cands[-1]
        if sel["period_end"] < cutoff:
            return dict(status="missing", reason_code="unknown", detail="STALE_OVER_MAX_AGE")
        return dict(status="selected", period=sel["period_end"], row=sel)
    if not vis:
        return dict(status="missing", reason_code="unknown", detail="NO_VISIBLE_ROWS")
    if vis[-1]["period_end"] < cutoff:
        return dict(status="missing", reason_code="unknown", detail="STALE_OVER_MAX_AGE")
    return dict(status="missing", reason_code="unknown", detail="NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR")


def select_offset2(entity, dec):
    vis = visible_rows(entity, "total_assets", dec)
    c = [r for r in vis if r["period_end"][:4] == str(dec["comparison_year"])]
    return c[-1] if c else None


def transition_years(entity, dec):
    years = {}
    for r in by_holder(entity, "total_assets"):
        if r["available_at"] <= dec["instant"]:
            years.setdefault(r["period_end"][:4], set()).add(r["period_end"])
    if entity == "TRANS" or True:
        # any concept: an entity-year with more than one annual period_end visible (WP7 U2 / D97 U11-7)
        years = {}
        for (sid, con), rs in BY_KEY.items():
            if sid != HOLDER[entity]:
                continue
            for r in rs:
                if r["available_at"] <= dec["instant"]:
                    years.setdefault(r["period_end"][:4], set()).add(r["period_end"])
    return sorted(y for y, ps in years.items() if len(ps) > 1)


OP_CONCEPTS = ["revenue", "cost_of_revenue", "selling_general_administrative", "interest_expense_net", "total_equity"]
GP_CONCEPTS = ["revenue", "cost_of_revenue", "total_assets"]
ALL_CONCEPTS = ["revenue", "cost_of_revenue", "selling_general_administrative", "interest_expense_net",
                "total_equity", "total_assets"]


def expect_op(entity, dec):
    if entity in FINANCIAL:
        return dict(status="excluded_financial", code=f"financial_statement_meaning_{FINANCIAL[entity]}")
    sels = {c: select(entity, c, dec) for c in OP_CONCEPTS}
    for c in OP_CONCEPTS:
        if sels[c]["status"] != "selected":
            others = [s for s in sels.values() if s["status"] == "selected"]
            if others:
                miss = MISSING.get((HOLDER[entity], c, others[0]["period"]))
                if miss:
                    return dict(status="excluded", reason_code=miss[0], detail=miss[1], missing_concept=c,
                                period=others[0]["period"], stage="missing_input")
            return dict(status="excluded", reason_code=sels[c]["reason_code"], detail=sels[c]["detail"], stage="selection")
    periods = sorted({s["period"] for s in sels.values()})
    if len(periods) != 1:
        return dict(status="excluded", reason_code="unknown", detail="PERIOD_MISMATCH_ACROSS_CONCEPTS", stage="same_period_screen")
    period = periods[0]
    rev = VALUES[(HOLDER[entity], "revenue", period)]
    cogs = VALUES[(HOLDER[entity], "cost_of_revenue", period)]
    sga = VALUES[(HOLDER[entity], "selling_general_administrative", period)]
    inte = VALUES[(HOLDER[entity], "interest_expense_net", period)]
    eq = VALUES[(HOLDER[entity], "total_equity", period)]
    if eq <= 0:
        return dict(status="excluded", reason_code="unknown", detail="NON_POSITIVE_BOOK_EQUITY", period=period, total_equity=eq, stage="filter")
    numer = rev - (-cogs) - (-sga) - (-inte)
    return dict(status="selected", period=period, rev=rev, cogs=cogs, sga=sga, inte=inte, numer=numer, eq=eq,
                signal=numer / eq)


def expect_gp(entity, dec):
    if entity in FINANCIAL:
        return dict(status="excluded_financial", code=f"financial_statement_meaning_{FINANCIAL[entity]}")
    sels = {c: select(entity, c, dec) for c in GP_CONCEPTS}
    for c in GP_CONCEPTS:
        if sels[c]["status"] != "selected":
            return dict(status="excluded", reason_code=sels[c]["reason_code"], detail=sels[c]["detail"], stage="selection")
    periods = sorted({s["period"] for s in sels.values()})
    if len(periods) != 1:
        return dict(status="excluded", reason_code="unknown", detail="PERIOD_MISMATCH_ACROSS_CONCEPTS", stage="same_period_screen")
    period = periods[0]
    rev = VALUES[(HOLDER[entity], "revenue", period)]
    cogs = VALUES[(HOLDER[entity], "cost_of_revenue", period)]
    ta = VALUES[(HOLDER[entity], "total_assets", period)]
    numer = rev - (-cogs)
    return dict(status="selected", period=period, rev=rev, cogs=cogs, ta=ta, numer=numer, signal=numer / ta)


def expect_value_leg(entity, dec):
    if entity in FINANCIAL:
        return dict(status="excluded_financial", code=f"financial_statement_meaning_{FINANCIAL[entity]}")
    s = select(entity, "total_equity", dec)
    if s["status"] != "selected":
        return dict(status="excluded", reason_code=s["reason_code"], detail=s["detail"], stage="selection")
    te = VALUES[(HOLDER[entity], "total_equity", s["period"])]
    if te <= 0:
        return dict(status="excluded", reason_code="unknown", detail="NON_POSITIVE_BOOK_EQUITY", period=s["period"], total_equity=te, stage="filter")
    return dict(status="numerator_leg", period=s["period"], total_equity=te)


def expect_investment(entity, dec):
    if entity in FINANCIAL:
        return dict(status="excluded_financial", code=f"financial_statement_meaning_{FINANCIAL[entity]}")
    s1 = select(entity, "total_assets", dec)
    if s1["status"] != "selected":
        return dict(status="excluded", reason_code=s1["reason_code"], detail=s1["detail"], stage="selection_offset1")
    tset = transition_years(entity, dec)
    if str(dec["required_year"]) in tset or str(dec["comparison_year"]) in tset:
        s2 = select_offset2(entity, dec)
        out = dict(status="excluded", reason_code="unknown", detail="NOT_COMPARABLE_FISCAL_DURATION", transition_entity_years=tset,
                   stage="transition_entity_year")
        if s2 is not None:
            a1, a2 = VALUES[(HOLDER[entity], "total_assets", s1["period"])], VALUES[(HOLDER[entity], "total_assets", s2["period_end"])]
            out.update(would_be_growth=a1 / a2 - 1, pair=(s1["period"], s2["period_end"]))
        return out
    s2 = select_offset2(entity, dec)
    if s2 is None:
        vis2 = visible_rows(entity, "total_assets", dec)
        detail = "NO_VISIBLE_ROWS" if not vis2 else "NO_ANNUAL_PERIOD_ENDING_IN_REQUIRED_YEAR"
        return dict(status="excluded", reason_code="unknown", detail=detail, stage="selection_offset2")
    a1, a2 = VALUES[(HOLDER[entity], "total_assets", s1["period"])], VALUES[(HOLDER[entity], "total_assets", s2["period_end"])]
    return dict(status="selected", period_y1=s1["period"], period_y2=s2["period_end"], a1=a1, a2=a2, signal=a1 / a2 - 1)


def find_record(records, entity):
    for r in records:
        if r["entity"] == entity:
            return r
    return None


def excl_table(exp_map):
    """(reason_code, detail, stage) counts of an expectation map, in the builder's sorted order."""
    counts = {}
    for e in exp_map.values():
        if e["status"] != "excluded":
            continue
        key = (e["reason_code"], e["detail"], e["stage"])
        counts[key] = counts.get(key, 0) + 1
    return [dict(reason_code=a, detail=b, stage=c, count=n) for (a, b, c), n in sorted(counts.items())]


def verify_input_parameters():
    p = INPUTS["parameters"]
    check(p["accounting_formation_month"]["value"] == 6, "input: June formation month")
    check(p["accounting_holding_months"]["value"] == "july_to_june", "input: July-June holding")
    check(p["accounting_fiscal_period"]["value"] == "latest_eligible_annual_period_ending_in_year_y_minus_1", "input: fiscal period rule")
    check(p["accounting_max_age_months"]["value"] == 18, "input: 18-month rule")
    check(p["offset2_max_age_months"]["value"] is None, "input: offset 2 has no age rule (D30)")
    check(p["missing_required_accounting_input"]["value"] == "exclude_never_substitute_zero", "input: missing inputs")
    check(p["value_signal"]["value"] == "positive_common_book_equity / december_market_equity", "input: value recipe")
    check(p["profitability_signal"]["value"] == "(revenue - cogs - sga - interest_expense) / positive_book_equity (OP proxy)", "input: OP recipe")
    check(p["investment_signal"]["value"] == "assets_y-1 / assets_y-2 - 1", "input: investment recipe")
    check(p["investment_sign"]["value"] == "long_low_growth_short_high_growth", "input: investment sign")
    check(p["accounting_recipe_excluded_classes"]["value"] == ["bank", "insurer"], "input: D59 classes")
    check(p["simfin_bank_industry_ids"]["value"] == [104002], "input: bank industry ids")
    check(p["simfin_insurer_industry_ids"]["value"] == [104004, 104005, 104006, 104013], "input: insurer industry ids")
    check(p["financial_flag_also_from_statement_family"]["value"] == ["income-banks", "balance-banks", "income-insurance", "balance-insurance"], "input: financial families")
    check(p["missing_is_zero"]["value"] is False, "input: missing_is_zero false")
    check(p["op_proxy_label"]["value"] == OP_LABEL, "input: OP label")
    check("normalized_expense = -value" in p["sign_normalization"]["value"], "input: sign normalization")
    check(p["gp_label"]["value"] == "gross_profitability_optional", "input: GP label")
    check(ENT_META["BANK"]["simfin_industry_id"] in p["simfin_bank_industry_ids"]["value"], "input: BANK industry id in the D59 list")
    check(ENT_META["INSU"]["simfin_industry_id"] in p["simfin_insurer_industry_ids"]["value"], "input: INSU industry id in the D59 list")
    check(all(m["included"] for m in INPUTS["identifier_map"] if m["simfin_id"] not in (760017,)) and
          INPUTS["identifier_map"][-2]["simfin_id"] == 760017 and INPUTS["identifier_map"][-2]["included"] is False and
          INPUTS["identifier_map"][-2]["alias_of"] == 760018,
          "input: the identifier map excludes exactly the alias member")


# ======================================================================================================================
# C2/D2/E2. verify files 01, 02, 03, 04, 05 against the re-derivations
# ======================================================================================================================
def verify_formation():
    for dec_ in FORMFX["decisions"]:
        d = DECISIONS[dec_["decision"]]
        check(dec_["decision_date"] == d["date"].isoformat() and dec_["required_year"] == d["required_year"], "03: decision header")
        check(dec_["staleness_cutoff"] == month_minus(d["date"], 18).isoformat(), "03: cutoff")
        ents = {e["entity"]: e for e in dec_["entities"]}
        check(set(ents) == set(GENERAL) | set(FINANCIAL), "03: entity set")
        for k, rec in ents.items():
            spec = expect_op if False else None
            # selection-level expectations, recomputed per concept
            exp_sel = {c: select(k, c, d) for c in ALL_CONCEPTS}
            sel_concepts = sorted(c for c in ALL_CONCEPTS if exp_sel[c]["status"] == "selected")
            vis_periods = sorted({r["period_end"] for c in ALL_CONCEPTS for r in visible_rows(k, c, d)})
            inv_periods = sorted({r["period_end"] for c in ALL_CONCEPTS for r in by_holder(k, c) if r["available_at"] > d["instant"]})
            cands = sorted({r["period_end"] for c in ALL_CONCEPTS for r in visible_rows(k, c, d) if r["period_end"][:4] == str(d["required_year"])})
            check(rec["visible_annual_periods_at_decision"] == vis_periods, f"03 {k}: visible periods")
            check(rec["annual_periods_not_yet_available"] == inv_periods, f"03 {k}: not-yet-available periods")
            check(sorted(rec["candidates_in_required_year"]) == cands, f"03 {k}: candidates")
            check(rec["transition_entity_years"] == transition_years(k, d), f"03 {k}: transition years")
            check(rec["statements_holder_simfin_id"] == HOLDER[k], f"03 {k}: statements holder")
            if k in FINANCIAL:
                check(rec["status"] == "excluded_financial", f"03 {k}: financial status")
                check(rec["exclusion_code"] == f"financial_statement_meaning_{FINANCIAL[k]}", f"03 {k}: financial code")
                continue
            check(sorted(rec["concepts_selected"]) == sel_concepts, f"03 {k}: concepts selected")
            check(rec["status"] == ("selected" if sel_concepts else "excluded"), f"03 {k}: status string")
            if rec["status"] == "selected":
                check(sel_concepts, f"03 {k}: selected but no concept")
                periods = {exp_sel[c]["period"] for c in sel_concepts}
                check(len(periods) == 1, f"03 {k}: same-period screen (fixture world is non-binding)")
                if len(periods) == 1:
                    check(rec["selected_period"] == periods.pop(), f"03 {k}: selected period")
                for mrec in rec["concepts_missing"]:
                    c = mrec["concept"]
                    other = exp_sel[sel_concepts[0]]["period"]
                    miss = MISSING.get((HOLDER[k], c, other))
                    if miss:
                        check((mrec["reason_code"], mrec["detail"]) == miss, f"03 {k}: missing concept {c}")
                    else:
                        check(mrec["reason_code"] == exp_sel[c]["reason_code"] and mrec["detail"] == exp_sel[c]["detail"],
                              f"03 {k}: missing concept {c} detail")
            else:
                check(not sel_concepts, f"03 {k}: excluded but some concept selected")
                if sel_concepts:
                    continue
                dets = {m["detail"] for m in rec["concepts_missing"]}
                check(len(dets) == 1, f"03 {k}: one detail for all concepts")
                if len(dets) == 1:
                    check(dets.pop() == exp_sel["revenue"]["detail"], f"03 {k}: exclusion detail")
                check(rec["selected_period"] is None, f"03 {k}: excluded has no selected period")
        # counts
        c = dec_["counts"]
        avail = sum(1 for k in GENERAL if any(r["period_end"][:4] == str(d["required_year"]) for cc in ALL_CONCEPTS for r in visible_rows(k, cc, d)))
        avail_all = sum(1 for k in GENERAL + list(FINANCIAL) if any(r["period_end"][:4] == str(d["required_year"]) for cc in ALL_CONCEPTS for r in visible_rows(k, cc, d)))
        check(c["entities_with_any_y_minus_1_period_available"] == avail, "03: availability count (general)")
        check(c["entities_with_any_y_minus_1_period_available_all_families"] == avail_all, "03: availability count (all families)")
        # the two availability counts: y-1 periods whose original publish / restated availability is after d
        pub_late = sum(1 for k in GENERAL if any(r["period_end"][:4] == str(d["required_year"]) and r["publish_available_at"] > d["instant"]
                                                 for cc in ALL_CONCEPTS for r in by_holder(k, cc)))
        res_late = sum(1 for k in GENERAL if any(r["period_end"][:4] == str(d["required_year"]) and r["available_at"] > d["instant"]
                                                 for cc in ALL_CONCEPTS for r in by_holder(k, cc)))
        check(c["original_publish_available_after_decision"] == pub_late, "03: delayed-filing count")
        check(c["restated_available_after_decision"] == res_late, "03: restated-late count")
        for recipe, fn in (("value_book_equity_leg", expect_value_leg), ("op_proxy", expect_op),
                           ("gross_profitability_optional", expect_gp), ("investment", expect_investment)):
            exp = [fn(k, d) for k in GENERAL]
            elig = sum(1 for e in exp if e["status"] in ("selected", "numerator_leg"))
            exc = sum(1 for e in exp if e["status"] == "excluded")
            pr = c["per_recipe"][recipe]
            check(pr["eligible"] == elig, f"03 {recipe}: eligible count {pr['eligible']} != {elig}")
            check(pr["excluded"] == exc, f"03 {recipe}: excluded count")
            check_num(pr["fraction_excluded"], F(exc, len(GENERAL)), f"03 {recipe}: fraction excluded")
            check(pr["exclusions_by_reason"] == excl_table({k: e for k, e in zip(GENERAL, exp)}), f"03 {recipe}: exclusions-by-reason table")
            # publish counterfactual
            pb = 0
            for k in GENERAL:
                if recipe == "value_book_equity_leg":
                    s = select(k, "total_equity", d, "publish_available_at")
                    if s["status"] == "selected" and VALUES[(HOLDER[k], "total_equity", s["period"])] > 0:
                        pb += 1
                elif recipe == "op_proxy":
                    ss = [select(k, cc, d, "publish_available_at") for cc in OP_CONCEPTS]
                    if all(s["status"] == "selected" for s in ss) and len({s["period"] for s in ss}) == 1:
                        per = ss[0]["period"]
                        if VALUES[(HOLDER[k], "total_equity", per)] > 0 and (HOLDER[k], "selling_general_administrative", per) not in MISSING:
                            pb += 1
                elif recipe == "gross_profitability_optional":
                    ss = [select(k, cc, d, "publish_available_at") for cc in GP_CONCEPTS]
                    if all(s["status"] == "selected" for s in ss) and len({s["period"] for s in ss}) == 1:
                        pb += 1
                else:
                    s1 = select(k, "total_assets", d, "publish_available_at")
                    if s1["status"] == "selected":
                        vis = [r for r in by_holder(k, "total_assets") if r["publish_available_at"] <= d["instant"]]
                        c2 = [r for r in vis if r["period_end"][:4] == str(d["comparison_year"])]
                        ts = transition_years(k, d)
                        if c2 and str(d["required_year"]) not in ts and str(d["comparison_year"]) not in ts:
                            pb += 1
            check(pr["publish_basis_counterfactual_eligible"] == pb, f"03 {recipe}: publish counterfactual {pr['publish_basis_counterfactual_eligible']} != {pb}")
        # staleness probes
        sp = dec_["staleness_probes"]
        co = month_minus(d["date"], 18)
        check(sp["cutoff"] == co.isoformat(), "03: probe cutoff")
        for pr in sp["probes"]:
            pe = dt.date.fromisoformat(pr["period_end"])
            check(pr["stale"] == (pe < co), f"03: probe {pr['period_end']} stale flag")
            check((pe - co).days == pr["age_offset_days"], "03: probe offset days")


def verify_op_proxy():
    for dec_ in OPFX["decisions"]:
        d = DECISIONS[dec_["decision"]]
        op = dec_["op_proxy"]
        check(op["label"] == OP_LABEL and OPFX["label_rules"]["op_proxy_label"] == OP_LABEL, "01: OP label")
        check(OPFX["label_rules"]["gross_profitability_never_labeled"] if False else OPFX["label_rules"]["gross_profitability_never_labelled"] == "operating profitability", "01: GP never-label")
        for rec in op["selected"]:
            k = rec["entity"]
            e = expect_op(k, d)
            check(e["status"] == "selected", f"01 {k} {dec_['decision']}: oracle says excluded ({e.get('detail')})")
            if e["status"] != "selected":
                continue
            check(rec["label"] == OP_LABEL, f"01 {k}: label must be OP proxy")
            check(rec["period"] == e["period"], f"01 {k}: period")
            check_num(rec["revenue"], e["rev"], f"01 {k}: revenue")
            check_num(rec["cost_of_revenue"], e["cogs"], f"01 {k}: cogs")
            check_num(rec["selling_general_administrative"], e["sga"], f"01 {k}: sga")
            check_num(rec["interest_expense_net"], e["inte"], f"01 {k}: interest")
            check_num(rec["numerator"], e["numer"], f"01 {k}: numerator")
            check_num(rec["book_equity"], e["eq"], f"01 {k}: book equity")
            check_num(rec["signal"], e["signal"], f"01 {k}: signal")
            check(rec["exclude_from_PIT_claim"] is True and rec["vintage_status"] == "restated_unknown_vintage", f"01 {k}: flags")
            check(rec["limited_label"] == LIMITED_LABEL, f"01 {k}: limited label")
            for cc, raw in (("cost_of_revenue", e["cogs"]), ("selling_general_administrative", e["sga"]), ("interest_expense_net", e["inte"])):
                sn = rec["sign_normalization"][cc]
                check_num(sn["vendor_value"], raw, f"01 {k}: {cc} vendor value")
                check_num(sn["normalized_value"], -raw, f"01 {k}: {cc} normalized")
                check(sn["normalization_changed_direction"] == (raw > 0), f"01 {k}: {cc} direction flag")
                check(sn["direction_as_usual_expense"] == (raw < 0), f"01 {k}: {cc} usual-expense flag")
        got = sorted(r["entity"] for r in op["selected"])
        exp = sorted(k for k in GENERAL if expect_op(k, d)["status"] == "selected")
        check(got == exp, f"01 {dec_['decision']}: OP selected set")
        # excluded
        for rec in op["excluded"]:
            k = rec["entity"]
            e = expect_op(k, d)
            check(e["status"] == "excluded", f"01 {k}: oracle says selected")
            if e["status"] != "excluded":
                continue
            check(rec["reason_code"] == e["reason_code"] and rec["detail"] == e["detail"], f"01 {k}: exclusion code/detail")
            if e["detail"] == "NON_POSITIVE_BOOK_EQUITY":
                check_num(rec["total_equity"], e["total_equity"], f"01 {k}: negative equity value")
            if e["detail"] == "vendor_blank":
                m = rec["mutation_zero_substitution"]
                zero_num = e["rev"] if False else None
                rev = VALUES[(HOLDER[k], "revenue", e["period"])]
                cogs = VALUES[(HOLDER[k], "cost_of_revenue", e["period"])]
                inte = VALUES[(HOLDER[k], "interest_expense_net", e["period"])]
                te = VALUES[(HOLDER[k], "total_equity", e["period"])]
                znum = rev - (-cogs) - F(0) - (-inte)
                check_num(m["numerator"], znum, f"01 {k}: zero-substitution numerator")
                check_num(m["denominator"], te, f"01 {k}: zero-substitution denominator")
                check_num(m["wrong_signal"], znum / te, f"01 {k}: zero-substitution signal")
                check(rec.get("missing_concept") == "selling_general_administrative", f"01 {k}: missing concept name")
        gp = dec_["gross_profitability_optional"]
        check(gp["label"] == "gross_profitability_optional" and gp["never_label"] == "operating profitability", "01: GP label")
        gset = sorted(r["entity"] for r in gp["selected"])
        gexp = sorted(k for k in GENERAL if expect_gp(k, d)["status"] == "selected")
        check(gset == gexp, f"01 {dec_['decision']}: GP selected set")
        for rec in gp["selected"]:
            k = rec["entity"]
            e = expect_gp(k, d)
            check_num(rec["revenue"], e["rev"], f"01 {k}: GP revenue")
            check_num(rec["cost_of_revenue"], e["cogs"], f"01 {k}: GP cogs")
            check_num(rec["total_assets"], e["ta"], f"01 {k}: GP assets")
            check_num(rec["numerator"], e["numer"], f"01 {k}: GP numerator")
            check_num(rec["signal"], e["signal"], f"01 {k}: GP signal")
            check(rec["label"] == "gross_profitability_optional", f"01 {k}: GP label value")
        for rec in gp["excluded"]:
            k = rec["entity"]
            e = expect_gp(k, d)
            check(e["status"] != "selected", f"01 {k}: GP oracle says selected")
            if e["status"] == "excluded":
                check(rec["reason_code"] == e["reason_code"] and rec["detail"] == e["detail"], f"01 {k}: GP exclusion")
        check(op["eligible_count"] == len(exp) and op["excluded_count"] == len(GENERAL) - len(exp), "01: OP counts")
        check(gp["eligible_count"] == len(gexp) and gp["excluded_count"] == len(GENERAL) - len(gexp), "01: GP counts")
        check_num(op["fraction_excluded"], F(len(GENERAL) - len(exp), len(GENERAL)), "01: OP fraction excluded")
        check_num(gp["fraction_excluded"], F(len(GENERAL) - len(gexp), len(GENERAL)), "01: GP fraction excluded")
        check(op["exclusions_by_reason"] == excl_table({k: expect_op(k, d) for k in GENERAL}), "01: OP exclusions-by-reason table")
        check(gp["exclusions_by_reason"] == excl_table({k: expect_gp(k, d) for k in GENERAL}), "01: GP exclusions-by-reason table")


def verify_investment():
    for dec_ in INVFX["decisions"]:
        d = DECISIONS[dec_["decision"]]
        exp = {k: expect_investment(k, d) for k in GENERAL}
        sel = {r["entity"]: r for r in dec_["selected"]}
        exc = {r["entity"]: r for r in dec_["excluded"]}
        exp_sel = {k for k, e in exp.items() if e["status"] == "selected"}
        check(set(sel) == exp_sel, f"02 {dec_['decision']}: selected set")
        check(set(exc) == set(GENERAL) - exp_sel, f"02 {dec_['decision']}: excluded set")
        for k, rec in sel.items():
            e = exp[k]
            check(rec["assets_y_minus_1"]["period"] == e["period_y1"] and rec["assets_y_minus_2"]["period"] == e["period_y2"], f"02 {k}: periods")
            check_num(rec["assets_y_minus_1"]["value"], e["a1"], f"02 {k}: assets y-1")
            check_num(rec["assets_y_minus_2"]["value"], e["a2"], f"02 {k}: assets y-2")
            check_num(rec["signal"], e["signal"], f"02 {k}: growth")
            r1 = next(r for r in by_holder(k, "total_assets") if r["period_end"] == e["period_y1"])
            r2 = next(r for r in by_holder(k, "total_assets") if r["period_end"] == e["period_y2"])
            m1 = months_between(dt.date.fromisoformat(r1["period_start"]), dt.date.fromisoformat(r1["period_end"]))
            m2 = months_between(dt.date.fromisoformat(r2["period_start"]), dt.date.fromisoformat(r2["period_end"]))
            check(rec["assets_y_minus_1"]["duration_months"] == m1, f"02 {k}: duration y-1")
            check(rec["assets_y_minus_2"]["duration_months"] == m2, f"02 {k}: duration y-2")
            check(rec["durations_comparable"] == (m1 == m2), f"02 {k}: comparable flag")
            check_num(rec["signal"], F(int(rec["assets_y_minus_1"]["value"]["fraction"]), int(rec["assets_y_minus_2"]["value"]["fraction"])) - 1, f"02 {k}: growth identity")
        for k, rec in exc.items():
            e = exp[k]
            check(e["status"] == "excluded", f"02 {k}: oracle says selected")
            if e["status"] != "excluded":
                continue
            check(rec["reason_code"] == e["reason_code"] and rec["detail"] == e["detail"], f"02 {k}: exclusion")
            if e["detail"] == "NOT_COMPARABLE_FISCAL_DURATION":
                check(rec["transition_entity_years"] == e["transition_entity_years"] and rec["flagged_for_review"] is True, f"02 {k}: transition flags")
                if "would_be_growth" in e:
                    check_num(rec["would_be_growth_not_emitted"], e["would_be_growth"], f"02 {k}: would-be growth")
                    check(rec["would_be_pair"]["assets_y_minus_1"]["period"] == e["pair"][0] and rec["would_be_pair"]["assets_y_minus_2"]["period"] == e["pair"][1], f"02 {k}: would-be pair")
        check(dec_["eligible_count"] == len(exp_sel), "02: eligible count")
        check_num(dec_["fraction_excluded"], F(len(GENERAL) - len(exp_sel), len(GENERAL)), "02: fraction excluded")
        check(dec_["exclusions_by_reason"] == excl_table(exp), "02: exclusions-by-reason table")
        # direction check: low growth long
        asc = sorted(exp_sel, key=lambda k: (exp[k]["signal"], k))
        dc = dec_["direction_check"]
        check(dc["ascending_growth_order"] == asc, "02: ascending order")
        check(dc["descending_growth_order"] == sorted(exp_sel, key=lambda k: (exp[k]["signal"], k), reverse=True), "02: descending order")
        check(dc["long_candidate_lowest_growth"] == asc[0] and dc["short_candidate_highest_growth"] == sorted(exp_sel, key=lambda k: (exp[k]["signal"], k), reverse=True)[0], "02: direction candidates")
        # review extremes: |growth| descending, ties by entity; transition pair listed review-only
        review = []
        for k in exp_sel:
            review.append((abs(exp[k]["signal"]), k, "selected_pair"))
        for k, e in exp.items():
            if e["status"] == "excluded" and e["detail"] == "NOT_COMPARABLE_FISCAL_DURATION" and "would_be_growth" in e:
                review.append((abs(e["would_be_growth"]), k, "excluded_pair_review_only"))
        review.sort(key=lambda t: (t[0], t[1]), reverse=True)
        got = [(x["entity"], F(x["abs_growth"]["fraction"]), x["label"]) for x in dec_["review_extremes"]["ranking"]]
        check(got == [(k, g, lab) for g, k, lab in review], "02: review extremes ranking")


def verify_value_refusal():
    check(VALFX["refusal_contract"]["refusal_wording"] == REFUSAL_WORDING, "04: refusal wording")
    check(VALFX["refusal_contract"]["status"] == "UNRESOLVED" and VALFX["refusal_contract"]["reason_code"] == "market_equity_unvalidated", "04: refusal status")
    check(VALFX["refusal_contract"]["ratio_emitted"] is False, "04: ratio_emitted false")
    check(VALFX["refusal_contract"]["free_data_boundary_result_strings"] == SEALED_STRINGS, "04: sealed [G p.11] strings")
    check(VALFX["refusal_contract"]["limited_label"] == LIMITED_LABEL, "04: LIMITED label")
    # the raw candidate row must be in bars.csv and used in no signal
    cands = [b for b in BARS if b["row_purpose"] == "december_market_equity_candidate_raw_only"]
    check(len(cands) == 1, "04: exactly one raw December ME candidate row")
    check(cands[0]["security_id"] == "OPA1" and cands[0]["date"] == "2023-12-29", "04: candidate identity")
    for dec_ in VALFX["decisions"]:
        d = DECISIONS[dec_["decision"]]
        v = dec_["value"]
        check(v["status"] == "UNRESOLVED" and v["reason_code"] == "market_equity_unvalidated", "04: per-decision refusal")
        check(v["refusal_wording"] == REFUSAL_WORDING and v["limited_label"] == LIMITED_LABEL, "04: per-decision wording/label")
        check(v["ratio_emitted"] is False, "04: per-decision ratio flag")
        check(v["december_market_equity_date"] == INPUTS["calendar"]["december_sessions"][str(d["y"] - 1)], "04: December session")
        leg = {r["entity"]: r for r in v["numerator_leg"]["entities"]}
        exp = {k: expect_value_leg(k, d) for k in GENERAL}
        exp_leg = {k for k, e in exp.items() if e["status"] == "numerator_leg"}
        check(set(leg) == exp_leg, f"04 {dec_['decision']}: numerator leg set")
        for k, rec in leg.items():
            check(rec["period"] == exp[k]["period"], f"04 {k}: numerator period")
            check_num(rec["total_equity"], exp[k]["total_equity"], f"04 {k}: total equity")
            check(rec["positive_book_equity"] is True, f"04 {k}: positive flag")
        check(v["numerator_leg_count"] == len(exp_leg), "04: leg count")
        exc = {r["entity"]: r for r in v["excluded_from_numerator_leg"]}
        check(set(exc) == set(GENERAL) - exp_leg, "04: excluded set")
        for k, rec in exc.items():
            e = exp[k]
            check(rec["reason_code"] == e["reason_code"] and rec["detail"] == e["detail"], f"04 {k}: exclusion")
            if e["detail"] == "NON_POSITIVE_BOOK_EQUITY":
                check_num(rec["total_equity"], e["total_equity"], f"04 {k}: equity value")
        if dec_["decision"] == "D1":
            c = v["december_market_equity_candidate"]
            check(c["status"] == "raw_input_only_not_market_equity" and c["used_in_any_signal"] is False, "04: candidate not used")
            check(c["close"] == cands[0]["close"] and str(c["shares_outstanding"]) == cands[0]["shares_outstanding"], "04: candidate matches bars.csv")
        else:
            check(v["december_market_equity_candidate"]["candidate_present_in_this_fixture"] is False, "04: D2 candidate note")


def verify_panels_and_labels():
    lab = PANFX["labels"]
    check(lab["calibration_fundamental_data_status"] == "LIMITED", "05: LIMITED label")
    check(lab["accounting_evidence_label"] == LIMITED_LABEL, "05: accounting evidence label")
    check(lab["free_data_boundary_result_strings"] == SEALED_STRINGS, "05: sealed [G p.11] strings")
    ep = PANFX["exploratory_panel"]
    check(ep["row_flags"]["total_statement_rows"] == len(ROWS), "05: row count")
    check(ep["row_flags"]["restated_unknown_vintage"] == len(ROWS), "05: vintage rows")
    mix = {}
    for r in ROWS:
        mix[r["availability_basis"]] = mix.get(r["availability_basis"], 0) + 1
    check(ep["row_flags"]["availability_basis_mix"] == mix, "05: availability basis mix")
    rep = ep["representative_restated_only_row"]
    rr = next(r for r in BY_KEY[(760014, "revenue")] if r["period_end"] == "2024-12-31")
    check(rep["available_at"] == rr["available_at"] and rep["availability_basis"] == rr["availability_basis"], "05: representative clocks")
    check(rep["vintage_status"] == "restated_unknown_vintage" and rep["exclude_from_PIT_claim"] is True, "05: representative flags")
    check(rep["label"] == LIMITED_LABEL and rep["decision"] == "D2", "05: representative label")
    ex = PANFX["financial_exclusions"]
    check([e["entity"] for e in ex["entities"]] == ["BANK", "INSU"], "05: financial entity list")
    check(ex["entities"][0]["exclusion_code"] == "financial_statement_meaning_bank" and ex["entities"][1]["exclusion_code"] == "financial_statement_meaning_insurer", "05: financial codes")
    al = PANFX["identifier_reconciliation"]["alias_group"]
    check(al["kept"]["simfin_id"] == 760018 and al["excluded"]["simfin_id"] == 760017 and al["excluded"]["alias_of"] == 760018, "05: alias group")
    # every statement row of the alias holder is attributed to the kept id: the recipes of ALKD use them
    d = DECISIONS["D1"]
    e = expect_op("ALKD", d)
    check(e["status"] == "selected" and e["signal"] == F(150, 500), "05: alias statements drive the kept id's OP proxy")
    rows617 = sorted({r["period_end"] for r in ROWS if int(r["simfin_id"]) == 760017})
    rows618 = [r for r in ROWS if int(r["simfin_id"]) == 760018]
    check(rows618 == [] and len(rows617) == 3, "05: the kept id holds no statement rows itself")
    check(ep["pit_claim_refused"] is True, "05: PIT claim refused")


def verify_bars():
    for b in BARS:
        check(b["row_purpose"] in ("formation_close", "december_market_equity_candidate_raw_only"), "bars: purpose")
        dec = Decimal(b["close"])
        check(dec > 0, "bars: close positive")
    for d in DECISIONS.values():
        for sid in ("OPA1", "OPB2", "SGAB", "NEGE", "INVL", "INVH", "JUNE", "JANU", "STAL", "BND0", "BND1", "TRNS", "DLAY", "RSTD", "BNK1", "INS1", "ALKD"):
            hit = [b for b in BARS if b["security_id"] == sid and b["date"] == d["date"].isoformat()]
            check(len(hit) == 1, f"bars {sid} {d['id']}: one formation close")
    # the bank and the insurer keep price rows (price-only diagnostics, D59)
    for sid in ("BNK1", "INS1"):
        check(len([b for b in BARS if b["security_id"] == sid]) == 2, f"bars {sid}: price-only rows")


def verify_structure():
    for name, obj in (("00", INPUTS), ("01", OPFX), ("02", INVFX), ("03", FORMFX), ("04", VALFX), ("05", PANFX)):
        check_derivations(obj, name)
        check_no_float(obj, name)
        check_vocab(obj, name, frozenset({"market_equity_unvalidated"}))
    # the mandated labels and strings appear exactly where they must
    check(OPFX["label_rules"]["serialization_without_label_raises"] == "OP_PROXY_LABEL_REQUIRED", "labels: serialization error")
    check(VALFX["refusal_contract"]["serialization_of_a_value_ratio_raises"] == "VALUE_UNRESOLVED_E3", "labels: value error")


def verify_manifest():
    with open(os.path.join(HERE, "MANIFEST.sha256"), encoding="utf-8") as fh:
        entries = {}
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            h, n = line.split("  ", 1)
            entries[n] = h
    files = sorted(n for n in os.listdir(HERE) if os.path.isfile(os.path.join(HERE, n)) and n != "MANIFEST.sha256")
    check(sorted(entries) == files, f"manifest: file set differs: {set(entries) ^ set(files)}")
    for n in files:
        with open(os.path.join(HERE, n), "rb") as fh:
            h = hashlib.sha256(fh.read()).hexdigest()
        check(entries.get(n) == h, f"manifest: hash mismatch for {n}")


def verify_hand_worked():
    hw = {h["entity"]: h for h in FORMFX["hand_worked_formation"]}
    # OP01 at D1: the statement rows stated in the file (all of them, with their clocks)
    o = hw["OP01"]
    got = {v["period_end"]: v["available_at"] for v in o["visible_rows"]}
    exp = {r["period_end"]: r["available_at"] for r in by_holder("OP01", "revenue")}
    check(got == exp, "hand-worked OP01 rows")
    check(o["selected_period"] == "2023-12-31", "hand-worked OP01 selected period")
    # JAN at D2: the wrong vendor-label selection value
    j = hw["JAN"]
    te = VALUES[(HOLDER["JAN"], "total_equity", "2025-01-31")]
    numer = (VALUES[(HOLDER["JAN"], "revenue", "2025-01-31")] + VALUES[(HOLDER["JAN"], "cost_of_revenue", "2025-01-31")]
             + VALUES[(HOLDER["JAN"], "selling_general_administrative", "2025-01-31")] + VALUES[(HOLDER["JAN"], "interest_expense_net", "2025-01-31")])
    check(str(F(numer, te)) == "11/68", "hand-worked JAN wrong-label OP is 11/68")
    check("55/340" in j["wrong_vendor_label_selection"]["note"], "hand-worked JAN note carries the unreduced 55/340")
    # DLAY: the fallback value is not applied
    dl = hw["DLAY"]
    check_num(dl["fallback_value_not_emitted"], F(180, 450), "hand-worked DLAY fallback value")
    check(dl["selected_period"] is None, "hand-worked DLAY selected period is null")


def verify_notes():
    """Anchors of the design stated as independent literals (not derived from the builder's output)."""
    check(len(ROWS) == 203, f"anchor: 203 statement rows (found {len(ROWS)})")
    check(len(BARS) == 2 * 17 + 1, f"anchor: bars rows (found {len(BARS)})")
    check(OPFX["decisions"][0]["op_proxy"]["eligible_count"] == 5, "anchor: D1 OP = 5")
    check(OPFX["decisions"][1]["op_proxy"]["eligible_count"] == 8, "anchor: D2 OP = 8")
    check(INVFX["decisions"][0]["eligible_count"] == 9 and INVFX["decisions"][1]["eligible_count"] == 10, "anchor: investment 9 / 10")
    check(VALFX["decisions"][0]["value"]["numerator_leg_count"] == 8 and VALFX["decisions"][1]["value"]["numerator_leg_count"] == 10, "anchor: value leg 8 / 10")
    check(FORMFX["decisions"][0]["counts"]["entities_with_any_y_minus_1_period_available"] == 10, "anchor: D1 available 10")
    check(FORMFX["decisions"][1]["counts"]["entities_with_any_y_minus_1_period_available"] == 11, "anchor: D2 available 11")


def main() -> int:
    sections = [("calendar", verify_calendar), ("inputs", verify_input_parameters), ("rows", verify_rows),
                ("formation", verify_formation), ("op_proxy", verify_op_proxy), ("investment", verify_investment),
                ("value_refusal", verify_value_refusal), ("panels_and_labels", verify_panels_and_labels),
                ("bars", verify_bars), ("structure", verify_structure), ("hand_worked", verify_hand_worked),
                ("anchors", verify_notes), ("manifest", verify_manifest)]
    for name, fn in sections:
        try:
            fn()
        except Exception as exc:  # a crash on inconsistent input is itself a disagreement, reported not raised
            FAILURES.append(f"{name}: verifier aborted with {type(exc).__name__}: {exc}")
    print(f"checks run: {CHECKS}")
    if FAILURES:
        print(f"DIFFER: {len(FAILURES)} of {CHECKS} checks disagree")
        for m in FAILURES[:80]:
            print("  -", m)
        return 1
    print("ALL WP11 ORACLE CHECKS AGREE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
