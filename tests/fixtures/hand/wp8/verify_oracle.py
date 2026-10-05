#!/usr/bin/env python3
"""Independent self-check of the WP8 hand fixtures (stdlib + PyYAML + fractions only; imports no project code).

It re-derives, from the fixture INPUTS and from the rules of specs/wp8_conventions.md, everything the fixtures claim:

* the NYSE closures 2021-2025 from RULES (nth weekday, Easter by the anonymous Gregorian algorithm, Saturday/Sunday observance) and
  asserts equality with the PUBLISHED closure lists (two independent sources); month-end sessions, next sessions and the 60-session
  windows of fixture 04;
* fixture 02: raw close = adjusted Close x cumulative factor of accepted splits dated strictly after the decision date (and undated
  post-export factors), band 0.005 x factor, pass / fail / straddles, unsupported raw closes, quote-less decision sessions, every
  mutation reference (adjusted level only, all splits, later splits ignored, split on the decision date);
* fixture 03: per-session dollar volume, usable / missing sessions and their reason codes, all-60 coverage, median = (x30 + x31)/2
  (exact), threshold >= 1,000,000, the lower / upper middle alternatives and every mutation reference (59-session median,
  zero-as-missing, next-session window, window without the decision session, raw close x adjusted volume);
* fixture 01: type exclusions, identifier exclusions from pair evidence (alias with the 60-date minimum and the primary choice,
  multi_class_unresolved, overlapping_cik_mapping, successor, shared_isin precedence), quote on the formation session, banks and
  insurers, base-exclusion counts;
* fixtures 05 and 06: the whole universe pipeline for every security and month (base universe U, price screen, coverage, median),
  the primary-reason breakdown, incidence, the fraction excluded, financial flags, the 100-total / 20-per-leg availability, the
  straddle sensitivity, the no-back-fill scenarios and their mutation references.

Every number in a fixture is {fraction, decimal, decimal_is_exact}; the fraction is compared EXACTLY (Fraction equality). The decimal
display is checked against the exact fraction. It also checks that every number sits under a record carrying a `derivation`.
Exit code 0 only if everything agrees.   Usage: python3 verify_oracle.py   (run from anywhere)
"""
from __future__ import annotations

import datetime as dt
import os
import sys
from collections import Counter
from decimal import Decimal
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES: list[str] = []
CHECKS = 0
FIVE = F(5)
HALF_CENT = F(5, 1000)
MIN_DV = F(1_000_000)


def check(cond: bool, msg: str) -> None:
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load(name: str):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# ----------------------------------------------------------------------------------------------------------------------
# rule-based NYSE calendar 2021-2025, cross-checked against the published closures
# ----------------------------------------------------------------------------------------------------------------------
def nth_weekday(year, month, weekday, n):
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(weekday - d.weekday()) % 7)
    return d + dt.timedelta(weeks=n - 1)


def last_weekday(year, month, weekday):
    d = dt.date(year + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - weekday) % 7)


def easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    return dt.date(y, (h + el - 7 * m + 114) // 31, (h + el - 7 * m + 114) % 31 + 1)


def observed(d, new_year=False):
    if d.weekday() == 5:
        return None if new_year else d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def rule_holidays(y):
    hs = {
        observed(dt.date(y, 1, 1), new_year=True),
        nth_weekday(y, 1, 0, 3),
        nth_weekday(y, 2, 0, 3),
        easter(y) - dt.timedelta(days=2),
        last_weekday(y, 5, 0),
        observed(dt.date(y, 7, 4)),
        nth_weekday(y, 9, 0, 1),
        nth_weekday(y, 11, 3, 4),
        observed(dt.date(y, 12, 25)),
    }
    if y >= 2022:  # Juneteenth became an NYSE closure in 2022
        hs.add(observed(dt.date(y, 6, 19)))
    hs.discard(None)
    return hs


PUBLISHED = {
    2021: ["2021-01-01", "2021-01-18", "2021-02-15", "2021-04-02", "2021-05-31", "2021-07-05", "2021-09-06", "2021-11-25", "2021-12-24"],
    2022: ["2022-01-17", "2022-02-21", "2022-04-15", "2022-05-30", "2022-06-20", "2022-07-04", "2022-09-05", "2022-11-24", "2022-12-26"],
    2023: ["2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29", "2023-06-19", "2023-07-04", "2023-09-04", "2023-11-23", "2023-12-25"],
    2024: ["2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25"],
}
HOL: set = set()
for _y in range(2021, 2026):
    HOL |= rule_holidays(_y)
for _y, _lst in PUBLISHED.items():
    check(sorted(h.isoformat() for h in HOL if h.year == _y) == _lst, f"calendar: rule-generated closures {_y} differ from the published list")

SESSIONS: list[dt.date] = []
_d = dt.date(2021, 1, 1)
while _d <= dt.date(2025, 2, 28):
    if _d.weekday() < 5 and _d not in HOL:
        SESSIONS.append(_d)
    _d += dt.timedelta(days=1)
POS = {s: i for i, s in enumerate(SESSIONS)}


def ymd(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def window60(d: str) -> list[str]:
    i = POS[ymd(d)]
    return [s.isoformat() for s in SESSIONS[i - 59:i + 1]]


def next_session(d: str) -> str:
    return SESSIONS[POS[ymd(d)] + 1].isoformat()


def prev_session(d: str) -> str:
    return SESSIONS[POS[ymd(d)] - 1].isoformat()


def month_end(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    first_next = dt.date(y + (m == 12), m % 12 + 1, 1)
    cands = [s for s in SESSIONS if s < first_next and s.year == y and s.month == m]
    return max(cands).isoformat()


# ----------------------------------------------------------------------------------------------------------------------
# number helpers
# ----------------------------------------------------------------------------------------------------------------------
def check_num(n, expected, label: str) -> None:
    expected = F(expected)
    check(isinstance(n, dict) and "fraction" in n, f"{label}: not a number mapping")
    if not (isinstance(n, dict) and "fraction" in n):
        return
    got = F(n["fraction"])
    check(got == expected, f"{label}: fraction {got} != re-derived {expected}")
    dec = Decimal(n["decimal"])
    if n["decimal_is_exact"]:
        check(F(dec) == expected, f"{label}: exact decimal {n['decimal']} != {expected}")
    else:
        check(abs(F(dec) - expected) <= F(1, 10 ** 14), f"{label}: rounded decimal {n['decimal']} too far from {expected}")
        den = expected.denominator
        for p in (2, 5):
            while den % p == 0:
                den //= p
        check(den != 1, f"{label}: marked inexact but fraction {expected} terminates")


def check_derivations(node, path="", has=False):
    global CHECKS
    if isinstance(node, dict):
        here = has or any("derivation" in str(k) for k in node)
        if "fraction" in node and "decimal" in node:
            CHECKS += 1
            if not here:
                FAILURES.append(f"{path}: number without a derivation on any ancestor record")
            return
        for k, v in node.items():
            check_derivations(v, f"{path}/{k}", here)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            check_derivations(v, f"{path}[{i}]", has)


def check_derivation_strings(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            if "derivation" in str(k):
                check(isinstance(v, str) and len(v) > 10, f"{path}/{k}: derivation missing or empty")
            check_derivation_strings(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            check_derivation_strings(v, f"{path}[{i}]")


def has_number_map(node) -> bool:
    if isinstance(node, dict):
        return ("fraction" in node and "decimal" in node) or any(has_number_map(v) for v in node.values())
    if isinstance(node, list):
        return any(has_number_map(v) for v in node)
    return False


# ----------------------------------------------------------------------------------------------------------------------
# core rules (re-implemented here, independent of any project code)
# ----------------------------------------------------------------------------------------------------------------------
def median_of(values):
    s = sorted(values)
    n = len(s)
    if n % 2:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2


def raw_close_interval(adj: F, events, d: str):
    """returns None if unsupported (caller decides); else (factor, raw, band, lo, hi, applied_dates)."""
    factor = F(1)
    for e in events:
        if e["status"] == "accepted" and (e["effective_date"] is None or e["effective_date"] > d):
            factor *= e["factor"]
    raw = adj * factor
    band = HALF_CENT * factor
    return factor, raw, band, raw - band, raw + band


def unsupported_at(events, d: str, not_assessable: bool) -> bool:
    if not_assessable:
        return True
    for e in events:
        if e["status"] != "accepted" and (e["effective_date"] is None or e["effective_date"] > d):
            return True
    return False


def band_status(lo: F, hi: F) -> str:
    if lo >= FIVE:
        return "pass"
    if hi < FIVE:
        return "fail"
    return "straddles"


def availability(n: int) -> dict:
    k = n // 5  # floor(0.2 N)
    details = []
    if k < 20:
        details.append("BELOW_MIN_LEG_NAMES")
    if n < 100:
        details.append("BELOW_MIN_TOTAL_NAMES")
    if details:
        return {"status": "unavailable", "reason_code": "unknown", "details": sorted(details), "k": k}
    return {"status": "available", "reason_code": None, "details": [], "k": k}


# ----------------------------------------------------------------------------------------------------------------------
# fixture 04
# ----------------------------------------------------------------------------------------------------------------------
def verify_04():
    fx = load("04_month_end_dates.yaml")
    check_derivation_strings(fx)
    cal = fx["calendar"]
    for y, lst in cal["holidays_excluded"].items():
        check(sorted(h.isoformat() for h in HOL if h.year == int(y)) == lst, f"04 calendar {y}")
    check(cal["early_close_sessions"] == ["2022-11-25", "2023-07-03", "2023-11-24", "2024-07-03", "2024-11-29", "2024-12-24"], "04 early closes")
    for e in cal["early_close_sessions"]:
        check(ymd(e) in POS, f"04 early close {e} must be a session")
    rows = fx["month_ends"]
    check(len(rows) == 24, "04 24 month-ends")
    for i, r in enumerate(rows):
        y, m = 2023 + i // 12, i % 12 + 1
        ym = f"{y:04d}-{m:02d}"
        check(r["calendar_month"] == ym, f"04 grid {ym}")
        d = month_end(ym)
        check(r["month_end_session"] == d, f"04 {ym}: {r['month_end_session']} != {d}")
        check(d in r["derivation"], f"04 {ym}: derivation does not name the month-end")
        check(r["next_session_for_reference"] == next_session(d), f"04 {ym} next session")
        w = window60(d)
        wb = r["window_60"]
        check(wb["first_session"] == w[0], f"04 {ym}: window first {wb['first_session']} != {w[0]}")
        # weekday / closure arithmetic
        x, wk, hol = ymd(w[0]), 0, []
        while x <= ymd(d):
            if x.weekday() < 5:
                wk += 1
                if x in HOL:
                    hol.append(x.isoformat())
            x += dt.timedelta(days=1)
        check(wb["weekdays_in_range"] == wk and wb["closures_in_range"] == hol and wb["sessions"] == 60 and wk - len(hol) == 60, f"04 {ym}: window arithmetic")
        check(len(w) == 60 and all(ymd(s) in POS for s in w), f"04 {ym}: 60 sessions")
    # explicit hand-known month-ends (independent of the generator)
    known = {"2023-04": "2023-04-28", "2023-09": "2023-09-29", "2023-12": "2023-12-29", "2024-03": "2024-03-28", "2024-06": "2024-06-28",
             "2024-08": "2024-08-30", "2024-11": "2024-11-29", "2024-12": "2024-12-31", "2023-07": "2023-07-31"}
    got = {r["calendar_month"]: r["month_end_session"] for r in rows}
    for k, v in known.items():
        check(got[k] == v, f"04 hand-known month-end {k}: {got[k]} != {v}")
    check(ymd("2024-03-29").weekday() == 4 and ymd("2024-03-29") in HOL and ymd("2024-03-28") in POS, "04 Good Friday 2024-03-29 closed, 2024-03-28 session")
    for p in fx["probes"]:
        check(p["month_end_session"] == month_end(p["calendar_month"]), f"04 probe {p['calendar_month']}")
    pm = {p["calendar_month"]: p["month_end_session"] for p in fx["probes"]}
    check(pm == {"2021-05": "2021-05-28", "2021-12": "2021-12-31", "2022-12": "2022-12-30", "2024-03": "2024-03-28", "2024-11": "2024-11-29"}, "04 probe values")
    print("fixture 04: month-ends and windows verified")


# ----------------------------------------------------------------------------------------------------------------------
# fixture 02
# ----------------------------------------------------------------------------------------------------------------------
def verify_02():
    fx = load("02_price_screen.yaml")
    check_derivation_strings(fx)
    check_derivations(fx)
    n_checked = 0
    for c in fx["cases"]:
        cid, d, ex = c["id"], c["decision_date"], c["expected"]
        events = c["splits"]
        check(d == "2024-01-31" and ymd(d) in POS and month_end("2024-01") == d, f"02 {cid}: decision date")
        for e in events:  # every dated split at least 14 sessions from the decision date unless it is the "before"/"on" probe
            if e["effective_date"]:
                check(e["effective_date"] in (x.isoformat() for x in [ymd(e["effective_date"])]), f"02 {cid}: date format")
        if "quote_at_decision_session" in c:
            check(ex["in_base_universe"] is False and ex["base_exclusion_reason"] == "no_quote_on_formation_session", f"02 {cid}: no-quote case")
            check(c["quote_at_decision_session"]["status"] == "missing" and c["quote_at_decision_session"]["volume"] == 0
                  and ex["base_exclusion_data_reason"]["reason_code"] == "no_trade", f"02 {cid}: zero OHLC with zero volume is no_trade")
            n_checked += 1
            continue
        adj = F(c["adjusted_close"])
        check(adj > 0 and adj.denominator in (1, 2, 4, 5, 10, 20, 25, 50, 100), f"02 {cid}: adjusted close in cents")
        if unsupported_at(events, d, c["splits_not_assessable"]):
            check(ex["raw_close_status"] == "unsupported" and ex["price_screen_status"] == "missing", f"02 {cid}: status unsupported/missing")
            check(ex["raw_close"] is None and ex["band"] is None and ex["cumulative_factor"] is None, f"02 {cid}: no raw close when unsupported")
            check(ex["screen_outcome"] == "excluded" and ex["exclusion_reason"] == "price_unsupported_raw_close", f"02 {cid}: D47 exclusion")
            check(ex["raw_close_missing"]["reason_code"] == "unknown", f"02 {cid}: missing reason unknown")
            check(ex["raw_close_missing"]["detail"] == ("splits_not_assessable" if c["splits_not_assessable"] else "unsupported_split_pattern"), f"02 {cid}: missing detail")
            n_checked += 1
        else:
            factor, raw, band, lo, hi = raw_close_interval(adj, events, d)
            check(ex["raw_close_status"] == "ok", f"02 {cid}: status ok")
            check_num(ex["cumulative_factor"], factor, f"02 {cid} factor")
            check_num(ex["raw_close"], raw, f"02 {cid} raw")
            check_num(ex["band"], band, f"02 {cid} band")
            check_num(ex["band_low"], lo, f"02 {cid} low")
            check_num(ex["band_high"], hi, f"02 {cid} high")
            check(band == HALF_CENT * factor and lo == factor * (adj - HALF_CENT) and hi == factor * (adj + HALF_CENT), f"02 {cid}: band algebra")
            st = band_status(lo, hi)
            check(ex["price_screen_status"] == st, f"02 {cid}: status {ex['price_screen_status']} != {st}")
            if st == "pass":
                check(ex["screen_outcome"] == "eligible" and ex["exclusion_reason"] is None and ex["flags"] == [], f"02 {cid}: pass outcome")
            elif st == "fail":
                check(ex["screen_outcome"] == "excluded" and ex["exclusion_reason"] == "price_below_min" and ex["flags"] == [], f"02 {cid}: fail outcome")
            else:
                check(ex["screen_outcome"] == "undecided" and ex["flags"] == ["price_band_straddles_5usd"], f"02 {cid}: straddle outcome")
                check(ex["outcome_if_straddle_excluded"] == {"screen_outcome": "excluded", "exclusion_reason": "price_band_straddles_5usd"}, f"02 {cid}: straddle excluded alt")
                check(ex["outcome_if_straddle_included"] == {"screen_outcome": "eligible", "exclusion_reason": None}, f"02 {cid}: straddle included alt")
            # splits actually not applied
            not_applied = sorted(e["effective_date"] for e in events if e["status"] == "accepted" and e["effective_date"] is not None and e["effective_date"] <= d)
            check(sorted(ex.get("splits_not_applied", [])) == not_applied, f"02 {cid}: splits_not_applied list")
            # distance rule (W07/U8): later accepted dated splits are at least 14 sessions after d
            for e in events:
                if e["status"] == "accepted" and e["effective_date"] and e["effective_date"] > d:
                    gap = sum(1 for s in SESSIONS if ymd(d) < s <= ymd(e["effective_date"]))
                    check(gap >= 14, f"02 {cid}: split {e['effective_date']} only {gap} sessions after the decision date (U8)")
            # mutation references
            correct_outcome = ex["screen_outcome"]
            all_acc = F(1)
            for e in events:
                if e["status"] == "accepted":
                    all_acc *= e["factor"]
            muts = c.get("mutation_references", {})
            for name, m in muts.items():
                if name == "adjusted_level_only":
                    f2 = F(1)
                elif name == "all_splits_applied":
                    f2 = all_acc
                elif name == "later_splits_ignored":
                    f2 = F(1)
                elif name == "split_on_decision_date_applied":
                    f2 = factor * next(e["factor"] for e in events if e["effective_date"] == d)
                else:
                    f2 = None
                    check(False, f"02 {cid}: unknown mutation {name}")
                if f2 is not None:
                    r2 = adj * f2
                    st2 = band_status(r2 - HALF_CENT * f2, r2 + HALF_CENT * f2)
                    if "raw_close" in m:
                        check_num(m["raw_close"], r2, f"02 {cid} mut {name} raw")
                    if "value" in m:
                        check_num(m["value"], r2, f"02 {cid} mut {name} value")
                    check(m["status_if_applied"] == st2, f"02 {cid} mut {name}: status_if_applied {m['status_if_applied']} != {st2}")
                    wrong = {"pass": "eligible", "fail": "excluded"}[st2]
                    if m.get("outcome_unchanged"):
                        check(wrong == correct_outcome and "wrong_screen_outcome" not in m, f"02 {cid} mut {name}: outcome_unchanged flag")
                    else:
                        check(wrong != correct_outcome, f"02 {cid} mut {name}: mutation does not change the outcome")
                    if "wrong_screen_outcome" in m:
                        check(m["wrong_screen_outcome"] == wrong, f"02 {cid} mut {name}: wrong outcome label")
            n_checked += 1
        if c.get("mutation_references") and ex["raw_close_status"] == "unsupported":
            for name, m in c["mutation_references"].items():
                check(name == "adjusted_level_fallback", f"02 {cid}: unknown mutation {name}")
                check_num(m["value"], adj, f"02 {cid} mut value")
                st2 = band_status(adj - HALF_CENT, adj + HALF_CENT)
                check(m["status_if_applied"] == st2 == "pass" and m["wrong_screen_outcome"] == "eligible", f"02 {cid}: adjusted fallback mutation")
    # the named boundary cases, re-derived by hand
    byid = {c["id"]: c for c in fx["cases"]}
    check(byid["P06"]["expected"]["band_low"]["fraction"] == "5" and byid["P06"]["expected"]["price_screen_status"] == "pass", "02 P06 band low exactly 5 passes")
    check(byid["P07"]["expected"]["band_high"]["fraction"] == "5" and byid["P07"]["expected"]["price_screen_status"] == "straddles", "02 P07 band high exactly 5 straddles")
    check(F(byid["P09"]["expected"]["raw_close"]["fraction"]) >= 5 and byid["P09"]["expected"]["price_screen_status"] == "straddles", "02 P09 point estimate above 5 but straddles")
    check(F(byid["P11"]["adjusted_close"]) < 5 and byid["P11"]["expected"]["screen_outcome"] == "eligible", "02 P11 adjusted below 5 but eligible")
    check(byid["P16"]["expected"]["screen_outcome"] == "excluded" and F(byid["P16"]["adjusted_close"]) >= 5, "02 P16 unsupported excluded although adjusted >= 5")
    print(f"fixture 02: {n_checked} cases verified")


# ----------------------------------------------------------------------------------------------------------------------
# fixture 03
# ----------------------------------------------------------------------------------------------------------------------
def verify_03():
    fx = load("03_dollar_volume.yaml")
    check_derivation_strings(fx)
    check_derivations(fx)
    d = fx["parameters"]["decision_date"]
    W = window60(d)
    check(fx["window"]["sessions"] == W and fx["window"]["first_session"] == W[0] == "2023-11-03" and fx["window"]["last_session"] == d, "03 window sessions")
    check(fx["window"]["session_before_window"] == prev_session(W[0]) and fx["window"]["session_after_decision"] == next_session(d), "03 outside sessions")
    check("2023-11-24" in W and "2023-11-23" not in W and "2023-12-25" not in W and "2024-01-15" not in W and "2024-01-01" not in W, "03 holidays/early close handling")
    check(fx["parameters"]["min_median_dollar_volume_usd"] == "1000000" and fx["parameters"]["window_sessions"] == 60, "03 parameters")
    n = 0
    for c in fx["cases"]:
        cid, ex = c["id"], c["expected"]
        close, vol, flags = c["series"]["close"], c["series"]["volume"], c["series"]["flags"]
        check(len(close) == len(vol) == len(flags) == 60 and c["decision_date"] == d, f"03 {cid}: shape")
        dvs, miss = [], []
        first_row = c.get("first_row_session")
        for i, s in enumerate(W):
            f = flags[i]
            if f == ".":
                check(close[i] is not None and F(close[i]) > 0 and isinstance(vol[i], int) and vol[i] >= 0, f"03 {cid}: usable row {s}")
                dvs.append(F(close[i]) * vol[i])
            elif f == "Z":
                check(F(close[i]) == 0, f"03 {cid}: zero-OHLC row has close 0.00")
                dvs.append(None)
                miss.append({"session": s, "reason_code": "no_trade" if vol[i] == 0 else "unknown",
                             "detail": "zero_ohlc_zero_volume" if vol[i] == 0 else "zero_ohlc_with_positive_volume"})
            elif f == "A":
                check(close[i] is None and vol[i] is None, f"03 {cid}: absent row has null values")
                dvs.append(None)
                lead = first_row is not None and s < first_row
                miss.append({"session": s, "reason_code": "pre_listing" if lead else "unknown", "detail": "before_first_row" if lead else "row_absent_interior"})
            else:
                check(False, f"03 {cid}: bad flag {f}")
        got_dv = [None if x is None else (str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}") for x in dvs]
        check(ex["dollar_volume_by_session"] == got_dv, f"03 {cid}: dollar volume by session")
        usable = [x for x in dvs if x is not None]
        check(ex["n_usable"] == len(usable) and ex["n_missing"] == 60 - len(usable), f"03 {cid}: counts")
        if len(usable) == 60:
            s = sorted(usable)
            x30, x31 = s[29], s[30]
            med = (x30 + x31) / 2
            check(med == median_of(usable), f"03 {cid}: median helper")
            check(ex["status"] == "available", f"03 {cid}: status")
            check_num(ex["x30"], x30, f"03 {cid} x30")
            check_num(ex["x31"], x31, f"03 {cid} x31")
            check_num(ex["median"], med, f"03 {cid} median")
            ok = med >= MIN_DV
            check(ex["passes"] is ok and ex["screen_outcome"] == ("eligible" if ok else "excluded") and ex["exclusion_reason"] == (None if ok else "dollar_volume_below_min"), f"03 {cid}: pass/fail")
            alt = ex["alternative_middle_values"]
            check(alt == {"lower_x30_passes": x30 >= MIN_DV, "upper_x31_passes": x31 >= MIN_DV, "mean_passes": ok}, f"03 {cid}: alternative middle values")
        else:
            check(ex["status"] == "unavailable" and ex["median"] is None and ex["passes"] is None, f"03 {cid}: unavailable")
            check(ex["screen_outcome"] == "excluded" and ex["exclusion_reason"] == "dollar_volume_window_incomplete", f"03 {cid}: unavailable outcome")
            check(ex["missing_sessions"] == miss, f"03 {cid}: missing sessions {ex['missing_sessions']} != {miss}")
        # mutation references
        correct = ex["screen_outcome"]
        for name, m in c.get("mutation_references", {}).items():
            if name == "upper_middle_only":
                v2 = sorted(usable)[30]
            elif name == "lower_middle_only":
                v2 = sorted(usable)[29]
            elif name == "zero_volume_sessions_dropped":
                keep = [x for x in usable if x != 0]
                v2 = median_of(keep)
                check(m["n_values"] == len(keep), f"03 {cid} mut {name}: n_values")
            elif name == "median_of_59_usable":
                v2 = median_of(usable)
                check(m["n_values"] == len(usable) == 59, f"03 {cid} mut {name}: n_values")
            elif name == "zero_ohlc_counted_as_zero_dollar_volume":
                v2 = median_of([x if x is not None else F(0) for x in dvs])
            elif name == "window_ends_at_next_session":
                extra = [r for r in c["extra_rows_outside_window"] if r["session"] == next_session(d)][0]
                v2 = median_of(dvs[1:] + [F(extra["close"]) * extra["volume"]])
            elif name == "window_excludes_decision_session":
                extra = [r for r in c["extra_rows_outside_window"] if r["session"] == prev_session(W[0])][0]
                v2 = median_of(dvs[:59] + [F(extra["close"]) * extra["volume"]])
            elif name == "raw_close_times_adjusted_volume":
                rb = c["raw_basis_cross_check"]
                v2 = median_of([F(rc) * vol[i] for i, rc in enumerate(rb["raw_basis_close"])])
            else:
                v2 = None
                check(False, f"03 {cid}: unknown mutation {name}")
            if v2 is not None:
                key = "median" if "median" in m else "value"
                check_num(m[key], v2, f"03 {cid} mut {name}")
                st2 = "pass" if v2 >= MIN_DV else "fail"
                if "status_if_applied" in m:
                    check(m["status_if_applied"] == st2, f"03 {cid} mut {name}: status_if_applied")
                    wrong = "eligible" if st2 == "pass" else "excluded"
                    check(wrong != correct, f"03 {cid} mut {name}: mutation does not change the outcome")
                    if "wrong_screen_outcome" in m:
                        check(m["wrong_screen_outcome"] == wrong, f"03 {cid} mut {name}: wrong_screen_outcome")
        if "extra_rows_outside_window" in c:
            for r in c["extra_rows_outside_window"]:
                check(r["session"] not in W and r["session"] in (prev_session(W[0]), next_session(d)), f"03 {cid}: extra row must lie outside the window")
        if "raw_basis_cross_check" in c:
            rb = c["raw_basis_cross_check"]
            for i in range(60):
                check(F(rb["raw_basis_close"][i]) * rb["raw_basis_volume"][i] == F(close[i]) * vol[i], f"03 {cid}: raw-basis dollar volume equals adjusted at session {i}")
            check(rb["split"]["effective_session"] == W[31] and rb["split"]["factor"] == 2, f"03 {cid}: split session")
            check(all(F(rb["raw_basis_close"][i]) == F(close[i]) * 2 for i in range(31)) and all(rb["raw_basis_volume"][i] * 2 == vol[i] for i in range(31)), f"03 {cid}: pre-split raw = adjusted x 2 / volume / 2")
        n += 1
    byid = {c["id"]: c for c in fx["cases"]}
    check(F(byid["DV03"]["expected"]["median"]["fraction"]) == 1_000_000 and byid["DV03"]["expected"]["passes"] is True, "03 DV03 exact boundary passes")
    check(F(byid["DV04"]["expected"]["median"]["fraction"]) == 1_000_000 and F(byid["DV04"]["expected"]["x30"]["fraction"]) != 1_000_000, "03 DV04 mean lands exactly on the threshold")
    check(byid["DV12"]["expected"]["n_usable"] == 59 and byid["DV12"]["expected"]["status"] == "unavailable", "03 DV12 59 usable")
    print(f"fixture 03: {n} cases verified")


# ----------------------------------------------------------------------------------------------------------------------
# universe pipeline (fixtures 01, 05, 06)
# ----------------------------------------------------------------------------------------------------------------------
TYPE_CODE = {"etf": "security_type_etf", "preferred": "security_type_preferred", "fund": "security_type_fund", "unknown": "security_type_unresolved"}


def identifier_exclusions(attrs: dict, pairs: list) -> dict:
    """attrs: id -> {cik, isin, price_rows, first, last}; pairs: same-CIK pair evidence. Returns id -> reason."""
    out: dict = {}
    by_cik: dict = {}
    for i, a in attrs.items():
        if a.get("cik") is not None:
            by_cik.setdefault(a["cik"], []).append(i)
    ev = {(p["a"], p["b"]): p for p in pairs}
    for cik, members in by_cik.items():
        members = sorted(members)
        if len(members) < 2:
            continue
        for ia in range(len(members)):
            for ib in range(ia + 1, len(members)):
                a, b = members[ia], members[ib]
                p = ev[(a, b)]
                check(p["cik"] == cik, f"pair evidence cik {a},{b}")
                if p["common_usable_dates"] > 0 and not p["ohlc_identical_on_all_common_dates"]:
                    for x in (a, b):
                        out.setdefault(x, "multi_class_unresolved")
                elif p["common_usable_dates"] >= 60:
                    ra, rb = attrs[a]["price_rows"], attrs[b]["price_rows"]
                    # primary: more rows, tie -> lower id (ids compared as strings, fixed width)
                    primary = a if (ra > rb or (ra == rb and a < b)) else b
                    out.setdefault(b if primary == a else a, "alias_of_other_simfin_id")
                else:
                    overlap = attrs[a]["first"] <= attrs[b]["last"] and attrs[b]["first"] <= attrs[a]["last"]
                    if overlap:
                        for x in (a, b):
                            out.setdefault(x, "overlapping_cik_mapping")
    by_isin: dict = {}
    for i, a in attrs.items():
        if a.get("isin"):
            by_isin.setdefault(a["isin"], []).append(i)
    for isin, members in by_isin.items():
        if len(members) > 1:
            for x in members:
                out.setdefault(x, "shared_isin")
    return out


# ---- fixture 01 --------------------------------------------------------------------------------------------------------
def verify_01():
    fx = load("01_security_types.yaml")
    check_derivation_strings(fx)
    d = fx["parameters"]["decision_date"]
    check(d == "2024-01-31" and month_end("2024-01") == d and fx["parameters"]["min_alias_common_dates"] == 60, "01 parameters")
    secs = {s["id"]: s for s in fx["securities"]}
    attrs = {}
    for s in fx["securities"]:
        attrs[s["id"]] = {"cik": s["cik"], "isin": s["isin"], "price_rows": s["price_rows"], "first": s["first_quote"], "last": s["last_quote"]}
    ident = identifier_exclusions(attrs, fx["same_cik_pair_evidence"])
    expected = {e["id"]: e for e in fx["expected"]}
    check(set(expected) == set(secs), "01 expected ids")
    members, base_counts = [], Counter()
    for sid, s in secs.items():
        e = expected[sid]
        fails = []
        if s["security_type"] != "ordinary_common":
            fails.append(TYPE_CODE[s["security_type"]])
            check(e["type_exclusion_reason"] == TYPE_CODE[s["security_type"]], f"01 {sid}: type reason")
        else:
            check(e["type_exclusion_reason"] is None, f"01 {sid}: no type reason")
        if sid in ident:
            fails.append(ident[sid])
        check(e["identifier_status"] == ("excluded" if sid in ident else "included") and e["identifier_exclusion_reason"] == ident.get(sid), f"01 {sid}: identifier {e['identifier_status']} {e['identifier_exclusion_reason']} != {ident.get(sid)}")
        q = s["quote_at_decision"]
        # the quote status must be consistent with the interval and rule of W03/W10
        if s["first_quote"] > d:
            check(q == {"status": "missing", "reason_code": "pre_listing"}, f"01 {sid}: pre_listing quote")
        elif s["last_quote"] < d:
            check(q == {"status": "missing", "reason_code": "terminated"}, f"01 {sid}: terminated quote")
        if q["status"] != "ok":
            fails.append("no_quote_on_formation_session")
        check(e["all_failing_base_conditions"] == fails, f"01 {sid}: failing conditions {e['all_failing_base_conditions']} != {fails}")
        in_u = not fails
        check(e["in_base_universe"] is in_u, f"01 {sid}: membership")
        check(e["base_exclusion_reason"] == (fails[0] if fails else None), f"01 {sid}: primary base reason")
        if fails and fails[0] == "no_quote_on_formation_session":
            check(e["base_exclusion_data_reason"]["reason_code"] == q["reason_code"], f"01 {sid}: data reason")
        else:
            check(e["base_exclusion_data_reason"] is None, f"01 {sid}: no data reason")
        if in_u:
            members.append(sid)
            fc = s["financial_class"]
            want = ({"status": "excluded", "reason": "financial_statement_meaning_" + fc} if fc else {"status": "not_flagged", "reason": None})
            check(e["accounting_recipes"] == want, f"01 {sid}: accounting flag")
        else:
            check(e["accounting_recipes"] is None, f"01 {sid}: no accounting flag outside U")
            base_counts[fails[0]] += 1
    sm = fx["summary"]
    check(sm["in_base_universe_ids"] == members and sm["n_in_base_universe"] == len(members), "01 summary members")
    check(sm["n_base_exclusions"] == len(secs) - len(members) and sm["base_exclusions_by_reason"] == dict(sorted(base_counts.items())), "01 summary base exclusions")
    check(sm["financial_flags_among_members"] == {"bank": [m for m in members if secs[m]["financial_class"] == "bank"], "insurer": [m for m in members if secs[m]["financial_class"] == "insurer"]}, "01 financial flags")
    # hand-known facts
    check(ident["Y09"] == "alias_of_other_simfin_id" and "Y08" not in ident, "01 alias primary kept")
    check("Y22" not in ident and ident["Y23"] == "alias_of_other_simfin_id", "01 alias tie goes to the lowest id")
    check("Y14" not in ident and "Y15" not in ident, "01 successor pair not excluded")
    check(ident["Y12"] == ident["Y13"] == "overlapping_cik_mapping", "01 overlapping")
    check(ident["Y18"] == "multi_class_unresolved", "01 multi-class keeps its reason over shared_isin")
    check(ident["Y24"] == ident["Y25"] == "shared_isin", "01 ISIN partner of an ETF is excluded")
    print(f"fixture 01: {len(secs)} securities verified ({len(members)} members)")


# ---- engine for 05 and 06 ----------------------------------------------------------------------------------------------
def expand(groups):
    specs = []
    for g in groups:
        for n, sid in enumerate(g["members"], start=1):
            sp = {"id": sid, "group": g["name"], "type": g.get("security_type", "ordinary_common"), "fin": g.get("financial_class_by_id", {}).get(sid),
                  "first": g.get("first_quote"), "last": g.get("last_quote"), "zero": {z["session"]: z["volume"] for z in g.get("zero_ohlc_rows", [])},
                  "events": g.get("events", []), "not_assessable": g.get("splits_not_assessable", False)}
            if "per_id_rule" in g:
                r = g["per_id_rule"]
                sp["closes"] = [(None, F(r["close_base_usd"] + n % r["close_mod"]))]
                sp["vols"] = [(None, r["volume_base"] + r["volume_step"] * n)]
            else:
                sp["closes"] = [(x["from"], F(x["close"])) for x in g["close_regimes"]]
                sp["vols"] = [(x["from"], x["volume"]) for x in g["volume_regimes"]]
            specs.append(sp)
    return specs


def at(regs, s):
    cur = None
    for frm, val in regs:
        if frm is None or frm <= s:
            cur = val
    return cur


def row(sp, s):
    """('ok', close, volume) | ('zero', None, volume) | ('absent', reason, None)"""
    if sp["first"] is not None and s < sp["first"]:
        return ("absent", "pre_listing", None)
    if sp["last"] is not None and s > sp["last"]:
        return ("absent", "terminated", None)
    if s in sp["zero"]:
        return ("zero", None, sp["zero"][s])
    return ("ok", at(sp["closes"], s), at(sp["vols"], s))


def screen_month(specs, d, attrs, pairs, straddle="excluded"):
    ident = identifier_exclusions(attrs, pairs)
    W = window60(d)
    members, outside, base_ex = [], [], {}
    for sp in specs:
        fails = []
        if sp["type"] != "ordinary_common":
            fails.append(TYPE_CODE[sp["type"]])
        if sp["id"] in ident:
            fails.append(ident[sp["id"]])
        r = row(sp, d)
        if r[0] != "ok":
            fails.append("no_quote_on_formation_session")
        if fails:
            base_ex[sp["id"]] = fails
            if fails[0] == "no_quote_on_formation_session":
                outside.append({"id": sp["id"], "data_reason": r[1] if r[0] == "absent" else ("no_trade" if r[2] == 0 else "unknown")})
        else:
            members.append(sp)
    res = {}
    for sp in members:
        adj = row(sp, d)[1]
        reasons = []
        info = {}
        if unsupported_at(sp["events"], d, sp["not_assessable"]):
            reasons.append("price_unsupported_raw_close")
            info["price"] = "missing"
        else:
            factor, raw, band, lo, hi = raw_close_interval(adj, sp["events"], d)
            st = band_status(lo, hi)
            info["price"] = st
            info.update({"factor": factor, "raw": raw, "lo": lo, "hi": hi, "adj": adj})
            if st == "fail":
                reasons.append("price_below_min")
            elif st == "straddles" and straddle == "excluded":
                reasons.append("price_band_straddles_5usd")
        vals = []
        for s in W:
            rr = row(sp, s)
            if rr[0] == "ok":
                vals.append(rr[1] * rr[2])
        info["n_usable"] = len(vals)
        if len(vals) < 60:
            reasons.append("dollar_volume_window_incomplete")
            info["dv"] = "unavailable"
        else:
            srt = sorted(vals)
            med = (srt[29] + srt[30]) / 2
            info["dv"] = "ok"
            info["x30"], info["x31"], info["median"] = srt[29], srt[30], med
            if not med >= MIN_DV:
                reasons.append("dollar_volume_below_min")
        res[sp["id"]] = (reasons, info)
    eligible = [sp["id"] for sp in members if not res[sp["id"]][0]]
    excluded = [{"id": sp["id"], "primary_reason": res[sp["id"]][0][0], "failing_reasons": res[sp["id"]][0]} for sp in members if res[sp["id"]][0]]
    return {"U": len(members), "N": len(eligible), "eligible": eligible, "excluded": excluded, "members": members, "res": res, "outside": outside, "base_ex": base_ex}


def check_month_block(blk, R, specs, d, label):
    U, N = R["U"], R["N"]
    check(blk["decision_date"] == d, f"{label}: decision date")
    check(blk["window_first_session"] == window60(d)[0], f"{label}: window first session")
    check(blk["U_base_universe_count"] == U and blk["N_eligible_count"] == N and blk["excluded_count"] == U - N, f"{label}: counts U={U} N={N}")
    check_num(blk["fraction_excluded"], F(U - N, U), f"{label} fraction_excluded")
    prim = Counter(e["primary_reason"] for e in R["excluded"])
    inc = Counter(r for e in R["excluded"] for r in e["failing_reasons"])
    check(blk["primary_reason_breakdown"] == dict(sorted(prim.items())) and sum(prim.values()) == U - N, f"{label}: primary breakdown {blk['primary_reason_breakdown']} != {dict(prim)}")
    check(blk["incidence_by_reason"] == dict(sorted(inc.items())), f"{label}: incidence")
    base = {k: v for k, v in R["base_ex"].items() if v[0] != "no_quote_on_formation_session"}
    be = Counter(v[0] for v in base.values())
    check(blk["base_exclusions_by_reason"] == dict(sorted(be.items())), f"{label}: base exclusions by reason")
    ids_by = {}
    for k, v in base.items():
        ids_by.setdefault(v[0], []).append(k)
    check(blk["base_exclusion_ids"] == {k: sorted(v, key=lambda x: [s["id"] for s in specs].index(x)) for k, v in sorted(ids_by.items())}, f"{label}: base exclusion ids")
    check(blk["outside_U_no_quote_on_formation_session"] == R["outside"], f"{label}: outside U")
    fin = {s["id"]: s["fin"] for s in specs}
    for key, idl in (("financial_flags_in_U", [s["id"] for s in R["members"]]), ("financial_flags_in_N", R["eligible"])):
        check(blk[key] == {"bank": [i for i in idl if fin[i] == "bank"], "insurer": [i for i in idl if fin[i] == "insurer"]}, f"{label}: {key}")
    av = availability(N)
    ra = blk["rebalance_availability"]
    check(ra["status"] == av["status"] and ra["reason_code"] == av["reason_code"] and ra["details"] == av["details"] and ra["k_floor_0_2_N"] == av["k"], f"{label}: availability")
    check(blk["eligible_ids"] == R["eligible"], f"{label}: eligible ids")
    check(blk["excluded"] == R["excluded"], f"{label}: excluded records")
    # internal consistency of the partition U = N + excluded
    check(N + len(R["excluded"]) == U, f"{label}: partition")


# ---- fixture 05 --------------------------------------------------------------------------------------------------------
def verify_05():
    fx = load("05_monthly_counts.yaml")
    check_derivation_strings(fx)
    check_derivations(fx)
    months = fx["parameters"]["months"]
    check(months == {"A": "2024-02-29", "B": "2024-03-28"} and month_end("2024-02") == months["A"] and month_end("2024-03") == months["B"], "05 months are month-ends")
    check(fx["parameters"]["min_total_names"] == 100 and fx["parameters"]["min_leg_names"] == 20, "05 parameters")
    for k in ("A", "B"):
        w = window60(months[k])
        check(fx["windows"][k]["first_session"] == w[0] and fx["windows"][k]["last_session"] == months[k], f"05 window {k}")
    check(len(set(window60(months["A"])) & set(window60(months["B"]))) == 40, "05 windows share 40 sessions")
    specs = expand(fx["groups"])
    check(len({s["id"] for s in specs}) == len(specs), "05 unique ids")
    attrs = fx["identifier_attributes"]
    pairs = fx["same_cik_pair_evidence"]
    # every split date must be >= 14 sessions after the decision date it affects (U8)
    for sp in specs:
        for e in sp["events"]:
            if e["effective_date"] and e["status"] == "accepted":
                for k, dd in months.items():
                    if e["effective_date"] > dd:
                        gap = sum(1 for s in SESSIONS if ymd(dd) < s <= ymd(e["effective_date"]))
                        check(gap >= 14, f"05 {sp['id']}: accepted split {e['effective_date']} only {gap} sessions after {dd} (U8)")
    R = {k: screen_month(specs, months[k], attrs, pairs) for k in ("A", "B")}
    for k in ("A", "B"):
        check_month_block(fx["expected"][k], R[k], specs, months[k], f"05 month {k}")
    # headline numbers re-derived by hand in the design: A U=124 N=100 (6/31, available); B U=124 N=99 (25/124, unavailable)
    check((R["A"]["U"], R["A"]["N"], R["B"]["U"], R["B"]["N"]) == (124, 100, 124, 99), f"05 headline counts {(R['A']['U'], R['A']['N'], R['B']['U'], R['B']['N'])}")
    check(fx["expected"]["A"]["fraction_excluded"]["fraction"] == "6/31" and fx["expected"]["B"]["fraction_excluded"]["fraction"] == "25/124", "05 headline fractions")
    check(fx["expected"]["A"]["rebalance_availability"]["status"] == "available" and fx["expected"]["B"]["rebalance_availability"]["status"] == "unavailable", "05 headline availability")
    # per-security rows and per-group expectations
    def outcome(Rm, sid):
        if sid in Rm["base_ex"]:
            f0 = Rm["base_ex"][sid][0]
            if f0 == "no_quote_on_formation_session":
                dr = [o["data_reason"] for o in Rm["outside"] if o["id"] == sid][0]
                return f"not_in_U:no_quote_on_formation_session({dr})"
            return f"base_excluded:{f0}"
        reasons = Rm["res"][sid][0]
        return "eligible" if not reasons else "excluded:" + "+".join(reasons)
    rows = {r["id"]: r for r in fx["security_rows"]}
    check(set(rows) == {s["id"] for s in specs}, "05 security rows cover every id")
    for sp in specs:
        r = rows[sp["id"]]
        check(r["group"] == sp["group"] and r["A"] == outcome(R["A"], sp["id"]) and r["B"] == outcome(R["B"], sp["id"]), f"05 row {sp['id']}: {r['A']}/{r['B']} != {outcome(R['A'], sp['id'])}/{outcome(R['B'], sp['id'])}")
    for g in fx["group_expectations"]:
        for k in ("A", "B"):
            outs = {outcome(R[k], m) for m in g["ids"]}
            check(outs == {g[k]}, f"05 group {g['group']} month {k}: {outs} != {g[k]}")
    # G1 dollar volume lower bound and the specific facts quoted in the derivations
    g1 = [s for s in specs if s["group"] == "G1_PASS_STABLE"]
    for k in ("A", "B"):
        check(min(R[k]["res"][s["id"]][1]["median"] for s in g1) == 1_570_000, f"05 G1 minimum dollar volume {k}")
    wa, wb = window60(months["A"]), window60(months["B"])
    check(sum(1 for s in wa if s >= "2024-02-14") == 11 and sum(1 for s in wb if s >= "2024-02-14") == 31, "05 flip groups: 11 and 31 sessions from 2024-02-14")
    check(sum(1 for s in wa if s < "2024-01-03") == 20 and sum(1 for s in wb if s >= "2024-01-04") == 59, "05 listing boundary session counts")
    # financial flags among the checked data
    check(sorted(s["id"] for s in specs if s["fin"] == "bank") == ["Z003", "Z017", "Z052", "Z097"] and sorted(s["id"] for s in specs if s["fin"] == "insurer") == ["Z024", "Z077"], "05 financial ids")
    # straddle sensitivity (U3): both treatments
    sens = fx["straddle_sensitivity"]
    gs = expand([sens["added_group"]])
    for mode, key in (("excluded", "STRADDLE_EXCLUDED"), ("included", "STRADDLE_INCLUDED")):
        Rm = screen_month(specs + gs, months["A"], attrs, pairs, straddle=mode)
        blk = sens[key]
        check(blk["U_base_universe_count"] == Rm["U"] and blk["N_eligible_count"] == Rm["N"], f"05 {key}: counts {Rm['U']}/{Rm['N']}")
        check_num(blk["fraction_excluded"], F(Rm["U"] - Rm["N"], Rm["U"]), f"05 {key} fraction")
        check(blk["primary_reason_breakdown"] == dict(sorted(Counter(e["primary_reason"] for e in Rm["excluded"]).items())), f"05 {key}: breakdown")
        av = availability(Rm["N"])
        check(blk["rebalance_availability"] == {"status": av["status"], "details": av["details"], "k_floor_0_2_N": av["k"]}, f"05 {key}: availability")
    check((sens["STRADDLE_EXCLUDED"]["N_eligible_count"], sens["STRADDLE_INCLUDED"]["N_eligible_count"]) == (100, 102), "05 straddle N 100 vs 102")
    check(all(res[1]["price"] == "straddles" for sid, res in screen_month(specs + gs, months["A"], attrs, pairs, "included")["res"].items() if sid in ("Z301", "Z302")), "05 Z301/Z302 straddle")
    print(f"fixture 05: {len(specs)} securities x 2 months verified; A U={R['A']['U']} N={R['A']['N']}, B U={R['B']['U']} N={R['B']['N']}")


# ---- fixture 06 --------------------------------------------------------------------------------------------------------
def verify_06():
    fx = load("06_no_backfill.yaml")
    check_derivation_strings(fx)
    check_derivations(fx)
    specs = {s["id"]: s for s in expand(fx["groups"])}
    for sc in fx["scenarios"]:
        sid, d, ex = sc["id"], sc["decision_date"], sc["expected"]
        check(d in (month_end("2024-02"), month_end("2024-03")), f"06 {sid}: month-end")
        sl = [specs[i] for i in sc["security_ids_explicit"]]
        R = screen_month(sl, d, {}, [])
        check(ex["U_base_universe_count"] == R["U"] and ex["N_eligible_count"] == R["N"] and ex["eligible_count_check"] == R["N"], f"06 {sid}: U/N {R['U']}/{R['N']}")
        check_num(ex["fraction_excluded"], F(R["U"] - R["N"], R["U"]), f"06 {sid} fraction")
        check(ex["primary_reason_breakdown"] == dict(sorted(Counter(e["primary_reason"] for e in R["excluded"]).items())), f"06 {sid}: breakdown")
        check(ex["outside_U_no_quote_on_formation_session"] == R["outside"], f"06 {sid}: outside U")
        av = availability(R["N"])
        check(ex["rebalance_availability"] == {"status": av["status"], "reason_code": av["reason_code"], "details": av["details"], "k_floor_0_2_N": av["k"]}, f"06 {sid}: availability")
        check(ex["later_listed_names_in_eligible_set"] == [i for i in R["eligible"] if i in ("Z101", "Z102", "Z103")] == [], f"06 {sid}: later-listed names never eligible")
        z = "Z100" in sc["security_ids_explicit"]
        member = "Z100" in [m["id"] for m in R["members"]]
        want = "outside_U" if not member else ("eligible" if "Z100" in R["eligible"] else "excluded")
        check(ex["terminated_later_name_status"] == want or not z, f"06 {sid}: Z100 status {ex['terminated_later_name_status']} != {want}")
        # mutation references
        for name, m in sc["mutation_references"].items():
            if name == "drop_names_that_terminate_later":
                n2 = R["N"] - (1 if "Z100" in R["eligible"] else 0)
            elif name == "backfill_with_later_listed_names":
                n2 = R["N"] + 3
            else:
                n2 = None
                check(False, f"06 {sid}: unknown mutation {name}")
            if n2 is not None:
                a2 = availability(n2)
                check(m["N"] == n2 and m["status_if_applied"] == a2["status"] and m["status_if_applied"] != av["status"], f"06 {sid} mut {name}")
                if "k" in m:
                    check(m["k"] == a2["k"], f"06 {sid} mut {name}: k")
        if sid == "SC3":
            for i, n_exp in ex["incomplete_sessions"].items():
                check(R["res"][i][1]["n_usable"] == n_exp, f"06 {sid}: usable sessions of {i}")
    by = {s["id"]: s for s in fx["scenarios"]}
    check((by["SC1"]["expected"]["N_eligible_count"], by["SC2"]["expected"]["N_eligible_count"], by["SC3"]["expected"]["N_eligible_count"]) == (100, 99, 99), "06 headline N")
    check([by[k]["expected"]["rebalance_availability"]["status"] for k in ("SC1", "SC2", "SC3")] == ["available", "unavailable", "unavailable"], "06 headline availability")
    print("fixture 06: 3 scenarios verified")


def main():
    verify_04()
    verify_02()
    verify_03()
    verify_01()
    verify_05()
    verify_06()
    print(f"{CHECKS} checks")
    if FAILURES:
        print(f"FAILED: {len(FAILURES)}")
        for f in FAILURES[:80]:
            print("  -", f)
        sys.exit(1)
    print("ALL WP8 FIXTURES AGREE")


if __name__ == "__main__":
    main()
