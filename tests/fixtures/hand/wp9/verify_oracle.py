#!/usr/bin/env python3
"""Independent self-check of the WP9 hand fixtures (stdlib + PyYAML + fractions only; imports no project code).

It re-derives, from the fixture INPUTS and from the rules of specs/wp9_conventions.md, everything the fixtures claim:

* month-end sessions (last NYSE session of each calendar month) from a RULE-BASED NYSE holiday generator for 2023-2024
  (nth weekday rules, Easter by the anonymous Gregorian algorithm, Saturday/Sunday observance), not from a stored list;
* monthly returns r_k = TR_k / TR_(k-1) - 1, the eleven-return product, the identity TR_(t-2)/TR_(t-13) - 1, the mutation
  references (skip month included; window lagged), the split and dividend month steps (fixture 01);
* validity, exclusions, reason codes and invalid-return months under ALL_11_RETURNS_VALID and the informational alternatives (02);
* the signal design, ranking (descending signal, ascending id), legs of floor(0.2 N), tie resolution, equal-weight leg returns, the
  ECONOMIC FACTOR SPREAD and FUNDED RESEARCH PORTFOLIO numbers and the mutation references (03);
* the minimum-count rule, floor/round/ceil comparison table, the impossibility claim (brute force N = 100..20000) (04);
* TR -> signal -> ranking -> legs for two formation dates on N = 100 (05).

Every number in a fixture is {fraction, decimal, decimal_is_exact}; the fraction is compared EXACTLY (Fraction equality). The
decimal display is checked against the exact fraction (exact when flagged, otherwise within 1e-14 of the 15-digit rounding).
It also checks that every number sits under a record carrying a `derivation`.
Exit code 0 only if everything agrees.   Usage: python3 verify_oracle.py   (run from anywhere)
"""
from __future__ import annotations

import datetime as dt
import os
import sys
from decimal import Decimal
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES: list[str] = []
CHECKS = 0


def check(cond: bool, msg: str) -> None:
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load(name: str):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# ----------------------------------------------------------------------------------------------------------------------
# rule-based NYSE calendar (2023-2024 only)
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
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return dt.date(y, month, day)


def observed(d, new_year=False):
    if d.weekday() == 5:  # Saturday -> Friday before (NYSE does not shift New Year's Day)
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


HOL = holidays(2023) | holidays(2024)


def is_session(d):
    return d.weekday() < 5 and d not in HOL


def month_end_session(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    days = []
    d = dt.date(y, m, 1)
    while d.month == m:
        if is_session(d):
            days.append(d)
        d += dt.timedelta(days=1)
    return max(days).isoformat()


# ----------------------------------------------------------------------------------------------------------------------
# number helpers
# ----------------------------------------------------------------------------------------------------------------------
def fnum(n) -> F:
    return F(n["fraction"])


def check_num(n, expected: F, label: str) -> None:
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
        # the denominator must really be non-terminating
        d = expected.denominator
        for p in (2, 5):
            while d % p == 0:
                d //= p
        check(d != 1, f"{label}: marked inexact but fraction {expected} terminates")


def check_derivations(node, path="", has=False):
    """Every number mapping must sit (at some ancestor level) under a mapping that carries a derivation."""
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


# ----------------------------------------------------------------------------------------------------------------------
# core definitions (re-implemented here, independent of any project code)
# ----------------------------------------------------------------------------------------------------------------------
def tr_of(sec):
    return {i + 1: (None if v is None else F(v)) for i, v in enumerate(sec["tr"])}


def monthly_return(tr, k):
    if tr[k] is None or tr[k - 1] is None:
        return None
    return tr[k] / tr[k - 1] - 1


def signal_product(tr, t):
    prod = F(1)
    for k in range(t - 12, t - 1):  # t-12 .. t-2
        r = monthly_return(tr, k)
        if r is None:
            return None
        prod *= 1 + r
    return prod - 1


def rank_order(sig: dict):
    return sorted(sig, key=lambda s: (-sig[s], s))


def k_floor(n):
    return n // 5


def k_round(n):
    x = F(n, 5)
    fl = x.numerator // x.denominator
    return fl + (1 if x - fl > F(1, 2) else 0)


def k_ceil(n):
    return -(-n // 5)


def check_month_ends(rows, label):
    for r in rows:
        check(r["month_end_session"] == month_end_session(r["calendar_month"]),
              f"{label}: month end {r['calendar_month']} {r['month_end_session']} != {month_end_session(r['calendar_month'])}")
    # grid shape: consecutive months starting 2023-01
    for i, r in enumerate(rows):
        y, m = 2023 + i // 12, i % 12 + 1
        check(r["m"] == i + 1 and r["calendar_month"] == f"{y:04d}-{m:02d}", f"{label}: month grid broken at {i + 1}")


# ----------------------------------------------------------------------------------------------------------------------
# fixture 01
# ----------------------------------------------------------------------------------------------------------------------
def verify_01():
    fx = load("01_signal_identity.yaml")
    check_month_ends(fx["month_ends"], "01")
    for e in fx["month_end_edge_cases"]:
        check(e["month_end_session"] == month_end_session(e["calendar_month"]), f"01 edge {e['calendar_month']}")
    cm = {r["m"]: r["calendar_month"] for r in fx["month_ends"]}
    TR = {s["id"]: tr_of(s) for s in fx["securities"]}
    for sid, tr in TR.items():
        check(all(v is not None and v > 0 for v in tr.values()), f"01 {sid} TR must be complete and positive")

    # corporate actions
    for c in fx["corporate_action_checks"]:
        s, m = c["security"], c["month_index"]
        tr = TR[s]
        r = tr[m] / tr[m - 1] - 1
        inp = c["inputs"]
        if c["type"] == "split":
            adj_end = F(inp["raw_close_month_end"]) * inp["split_ratio_new_per_old"]
            r_calc = adj_end / F(inp["raw_close_prev_month_end"]) - 1
            trap = F(inp["raw_close_month_end"]) / F(inp["raw_close_prev_month_end"]) - 1
            check_num(c["trap_unadjusted_return"], trap, f"01 {c['id']} trap")
        else:
            r_calc = (F(inp["raw_close_month_end"]) + F(inp["cash_dividend_per_share"])) / F(inp["raw_close_prev_month_end"]) - 1
            trap = F(inp["raw_close_month_end"]) / F(inp["raw_close_prev_month_end"]) - 1
            check_num(c["trap_price_only_return"], trap, f"01 {c['id']} trap")
        check(r_calc == r, f"01 {c['id']}: price/dividend/split derivation {r_calc} != TR step {r}")
        check_num(c["expected_monthly_return"], r_calc, f"01 {c['id']} return")
        check(F(c["expected_tr_step"]["tr_prev"]) == tr[m - 1] and F(c["expected_tr_step"]["tr_this"]) == tr[m], f"01 {c['id']} tr step values")
        check_num(c["expected_tr_step"]["factor"], 1 + r_calc, f"01 {c['id']} factor")
        check(tr[m - 1] * (1 + r_calc) == tr[m], f"01 {c['id']} TR chain")

    for form in fx["formations"]:
        f = int([r for r in fx["month_ends"] if r["month_end_session"] == form["formation_session"]][0]["m"])
        t = f + 1
        check(form["index_map"] == {"t": t, "t_minus_1": t - 1, "t_minus_2": t - 2, "t_minus_12": t - 12, "t_minus_13": t - 13}, f"01 {form['id']} index map")
        sigs, wrong1 = {}, {}
        for rec in form["expected"]:
            s = rec["security"]
            tr = TR[s]
            label = f"01 {form['id']} {s}"
            prod = F(1)
            check(len(rec["window_returns"]) == 11, f"{label}: 11 returns")
            offs = [w["offset"] for w in rec["window_returns"]]
            check(offs == list(range(-12, -1)), f"{label}: offsets {offs}")
            for w in rec["window_returns"]:
                k = t + w["offset"]
                check(w["month_index"] == k and w["calendar_month"] == cm[k], f"{label}: window month {k}")
                rk = tr[k] / tr[k - 1] - 1
                check_num(w["r"], rk, f"{label} r_{k}")
                prod *= 1 + rk
            check(all(t + w["offset"] != t - 1 for w in rec["window_returns"]), f"{label}: skipped month t-1 present in window")
            sig = prod - 1
            ratio = tr[t - 2] / tr[t - 13] - 1
            check(sig == ratio, f"{label}: product != ratio")
            check_num(rec["product_of_one_plus_r"], prod, f"{label} product")
            check_num(rec["signal_product_minus_one"], sig, f"{label} signal product")
            check_num(rec["signal_tr_ratio_identity"], ratio, f"{label} signal ratio")
            check_num(rec["signal"], sig, f"{label} signal")
            sigs[s] = sig
            m = rec["mutations"]
            w1 = tr[t - 1] / tr[t - 12] - 1
            wrong1[s] = w1
            check_num(m["wrong_window_t_minus_11_to_t_minus_1"]["value"], w1, f"{label} mut t-11..t-1")
            check_num(m["wrong_twelve_returns_t_minus_12_to_t_minus_1"]["value"], tr[t - 1] / tr[t - 13] - 1, f"{label} mut 12 returns")
            check(w1 != sig, f"{label}: mutation t-11..t-1 must differ from the signal")
            lag = m["wrong_window_t_minus_13_to_t_minus_3"]
            if t - 14 >= 1:
                w2 = tr[t - 3] / tr[t - 14] - 1
                check_num(lag["value"], w2, f"{label} mut lagged")
                check(w2 != sig, f"{label}: lagged mutation must differ")
            else:
                check(lag["value"] is None, f"{label}: lagged mutation must be null (needs month 0)")
            if s == "S002":
                half = lambda i: tr[i] * (F(1, 2) if i >= 6 else 1)
                check_num(m["split_ignored_signal"]["value"], half(t - 2) / half(t - 13) - 1, f"{label} split ignored")
            if s == "S003":
                sc = lambda i: tr[i] * (F(51, 52) if i >= 9 else 1)
                check_num(m["dividend_dropped_signal"]["value"], sc(t - 2) / sc(t - 13) - 1, f"{label} dividend dropped")
        check(form["ranking_descending_signal_correct"]["order"] == rank_order(sigs), f"01 {form['id']} ranking")
        check(form["ranking_with_wrong_window_t_minus_11_to_t_minus_1"]["order"] == rank_order(wrong1), f"01 {form['id']} wrong ranking")
        check(form["ranking_with_wrong_window_t_minus_11_to_t_minus_1"]["differs_from_correct"] is True, f"01 {form['id']} wrong ranking must differ")
        check(rank_order(sigs) != rank_order(wrong1), f"01 {form['id']} mutation must flip the ranking")
        # same signal for the two formation dates differs (dates A and B are distinct)
    check(len(fx["formations"]) == 2, "01 two formation dates")
    check_derivations(fx, "01")
    check_derivation_strings(fx, "01")


# ----------------------------------------------------------------------------------------------------------------------
# fixture 02
# ----------------------------------------------------------------------------------------------------------------------
def verify_02():
    fx = load("02_missing_month.yaml")
    check_month_ends(fx["month_ends"], "02")
    cm = {r["m"]: r["calendar_month"] for r in fx["month_ends"]}
    secs = {s["id"]: s for s in fx["securities"]}
    TR = {sid: tr_of(s) for sid, s in secs.items()}
    # every missing TR has a reason code from [G p.7]
    allowed = {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"}
    for sid, s in secs.items():
        miss = {f"m{i}" for i, v in TR[sid].items() if v is None}
        check(miss == set(s["missing_reasons"]), f"02 {sid}: missing reasons keys {miss} vs {set(s['missing_reasons'])}")
        check(all(r in allowed for r in s["missing_reasons"].values()), f"02 {sid}: reason code not in [G p.7] list")
    for form in fx["formations"]:
        f = int([r for r in fx["month_ends"] if r["month_end_session"] == form["formation_session"]][0]["m"])
        t = f + 1
        elig = []
        for rec in form["expected"]:
            s = rec["security"]
            tr = TR[s]
            label = f"02 {form['id']} {s}"
            need = list(range(t - 13, t - 1))
            missing = [i for i in need if tr[i] is None]
            invalid = [k for k in range(t - 12, t - 1) if monthly_return(tr, k) is None]
            if not missing:
                check(rec["eligible"] is True and rec["status"] == "selected", f"{label}: should be eligible")
                check_num(rec["signal"], signal_product(tr, t), f"{label} signal")
                check(signal_product(tr, t) == tr[t - 2] / tr[t - 13] - 1, f"{label}: identity")
                outside = [i for i in range(1, 15) if tr[i] is None and i not in need]
                check([x["m"] for x in rec["missing_month_ends_outside_window"]] == outside, f"{label}: outside-window list")
                elig.append(s)
            else:
                check(rec["eligible"] is False and rec["status"] == "excluded" and rec["signal"] is None, f"{label}: should be excluded with null signal")
                reasons = secs[s]["missing_reasons"]
                check(rec["reason_code"] == reasons[f"m{missing[0]}"], f"{label}: reason code")
                check(rec["detail"] == "MISSING_RETURN_IN_WINDOW", f"{label}: detail")
                check([x["m"] for x in rec["missing_month_ends_in_required_range"]] == missing, f"{label}: missing list")
                check([x["k"] for x in rec["invalid_return_months"]] == invalid, f"{label}: invalid return months")
                check(rec["valid_return_count"] == 11 - len(invalid) and rec["valid_return_count"] < 11, f"{label}: valid count")
                alt = rec["informational_alternative_rules"]["ENDPOINTS_ONLY"]
                if tr[t - 2] is not None and tr[t - 13] is not None:
                    check(alt["status"] == "selected", f"{label}: endpoints-only status")
                    check_num(alt["signal"], tr[t - 2] / tr[t - 13] - 1, f"{label} endpoints-only signal")
                else:
                    check(alt["status"] == "excluded" and alt["signal"] is None, f"{label}: endpoints-only should exclude")
                if invalid:
                    prod = F(1)
                    for k in range(t - 12, t - 1):
                        if k not in invalid:
                            prod *= tr[k] / tr[k - 1]
                    check_num(rec["mutation_missing_returns_treated_as_zero"]["value"], prod - 1, f"{label} zero mutation")
                    check(prod - 1 != (tr[t - 2] / tr[t - 13] - 1 if tr[t - 2] and tr[t - 13] else None), f"{label}: zero mutation coincides with endpoints")
        check(form["eligible_ids"] == elig and form["eligible_count"] == len(elig), f"02 {form['id']} eligible set {elig}")
        check(form["universe_count"] == len(secs), "02 universe count")
    # the specific edge probes
    A = {r["security"]: r for r in fx["formations"][0]["expected"]}
    B = {r["security"]: r for r in fx["formations"][1]["expected"]}
    check(A["S003"]["eligible"] and not B["S003"]["eligible"], "02 S003: missing m13 only: eligible at A, excluded at B")
    check(not A["S005"]["eligible"] and B["S005"]["eligible"], "02 S005: missing m1 only: excluded at A, eligible at B")
    check(A["S006"]["eligible"] and B["S006"]["eligible"], "02 S006: missing m14 only: eligible at both")
    check(not A["S007"]["eligible"] and not B["S007"]["eligible"], "02 S007: missing m12: excluded at both")
    check(not A["S002"]["eligible"] and not B["S002"]["eligible"], "02 S002: interior gap excluded at both")
    check(A["S004"]["reason_code"] == "pre_listing", "02 S004 pre_listing")
    check_derivations(fx, "02")
    check_derivation_strings(fx, "02")


# ----------------------------------------------------------------------------------------------------------------------
# fixture 03
# ----------------------------------------------------------------------------------------------------------------------
def verify_03():
    fx = load("03_ranking_and_legs.yaml")
    N = 100
    sig = {}
    rnext = {}
    for e in fx["names"]:
        n = int(e["id"][1:])
        sig[e["id"]] = fnum(e["signal"])
        rnext[e["id"]] = fnum(e["next_month_return"])
        check_num(e["next_month_return"], F((n % 7) - 2, 100), f"03 {e['id']} next-month return")
    check(sorted(sig) == [f"S{n:03d}" for n in range(1, 101)], "03 ids S001..S100")
    # design rule
    bvals = {n: (37 * n) % 101 for n in range(1, 101)}
    check(sorted(bvals.values()) == list(range(1, 101)), "03 b is a permutation of 1..100")
    base = {f"S{n:03d}": F(bvals[n] - 50, 100) for n in range(1, 101)}
    changed = {s for s in sig if sig[s] != base[s]}
    # overrides
    inv = {v: k for k, v in bvals.items()}
    expect_over = {f"S{inv[80]:03d}": base[f"S{inv[81]:03d}"], f"S{inv[22]:03d}": base[f"S{inv[20]:03d}"],
                   f"S{inv[21]:03d}": base[f"S{inv[20]:03d}"], f"S{inv[78]:03d}": base[f"S{inv[79]:03d}"]}
    check(changed == set(expect_over) and all(sig[s] == v for s, v in expect_over.items()), "03 overrides T1..T3 exactly as designed")
    for o in fx["tie_overrides"]:
        for nme in o["names"]:
            check_num(o["signal"], sig[nme], f"03 {o['tie']} {nme}")
    # ranking
    order = rank_order(sig)
    check([r["id"] for r in fx["expected"]["ranking"]] == order, "03 ranking order")
    k = N // 5
    check(k == 20 and k == k_round(N) == k_ceil(N), "03 k rules agree at N=100")
    a = fx["allocation"]
    check(a["k_floor"]["value"] == k_floor(N) and a["k_round"]["value"] == k_round(N) and a["k_ceil"]["value"] == k_ceil(N), "03 allocation values")
    for i, r in enumerate(fx["expected"]["ranking"]):
        pos = i + 1
        s = r["id"]
        gt = sum(1 for u in sig if sig[u] > sig[s])
        eq = sum(1 for u in sig if sig[u] == sig[s] and u < s)
        check(r["pos"] == pos == 1 + gt + eq, f"03 pos of {s}")
        check_num(r["signal"], sig[s], f"03 ranking signal {s}")
        check(r["leg"] == ("winner" if pos <= k else "loser" if pos > N - k else "middle"), f"03 leg of {s}")
    winners, losers = order[:k], order[-k:]
    check(fx["expected"]["winners"] == winners and fx["expected"]["losers"] == losers, "03 legs")
    check(len(set(winners)) == 20 and len(set(losers)) == 20 and not set(winners) & set(losers), "03 legs sizes/disjoint")
    # ties: three groups, boundary behaviour
    pos = {s: i + 1 for i, s in enumerate(order)}
    t1 = [o for o in fx["tie_overrides"] if o["tie"] == "T1"][0]["names"]
    t2 = [o for o in fx["tie_overrides"] if o["tie"] == "T2"][0]["names"]
    t3 = [o for o in fx["tie_overrides"] if o["tie"] == "T3"][0]["names"]
    check(sorted(pos[s] for s in t1) == [20, 21], f"03 T1 positions {[pos[s] for s in t1]}")
    check(sorted(pos[s] for s in t2) == [79, 80, 81], f"03 T2 positions {[pos[s] for s in t2]}")
    check(sorted(pos[s] for s in t3) == [22, 23], f"03 T3 positions {[pos[s] for s in t3]}")
    check(len({sig[s] for s in t1}) == 1 and len({sig[s] for s in t2}) == 1 and len({sig[s] for s in t3}) == 1, "03 ties are exact")
    tr = {x["tie"]: x for x in fx["expected"]["tie_resolution"]}
    check(tr["T1"]["in_winner_leg"] == [min(t1)] and tr["T1"]["out_of_winner_leg"] == [max(t1)], "03 T1 resolution")
    check(set(t1) & set(winners) == {min(t1)}, "03 T1 winner membership")
    check(tr["T2"]["in_loser_leg"] == [max(t2)] and set(t2) & set(losers) == {max(t2)}, "03 T2 resolution")
    check(not (set(t3) & set(winners)), "03 T3 outside winners")
    # weights
    w = fx["expected"]["weights"]
    check_num(w["economic_factor_spread"]["winner_weight"], F(1, 20), "03 econ w+")
    check_num(w["economic_factor_spread"]["loser_weight"], F(-1, 20), "03 econ w-")
    check_num(w["funded_research_portfolio"]["winner_weight"], F(1, 40), "03 funded w+")
    check_num(w["funded_research_portfolio"]["loser_weight"], F(-1, 40), "03 funded w-")
    check(20 * F(1, 20) + 20 * F(1, 20) == w["economic_factor_spread"]["gross_exposure"] == 2, "03 econ gross 2")
    check(20 * F(1, 40) + 20 * F(1, 40) == w["funded_research_portfolio"]["gross_exposure"] == 1, "03 funded gross 1")
    # returns
    h = fx["expected"]["holding_month_returns"]
    ws, ls = sum((rnext[s] for s in winners), F(0)), sum((rnext[s] for s in losers), F(0))
    Rh, Rl = ws / k, ls / k
    check_num(h["winners_return_sum"]["value"], ws, "03 winners sum")
    check_num(h["losers_return_sum"]["value"], ls, "03 losers sum")
    check_num(h["R_high"]["value"], Rh, "03 R_high")
    check_num(h["R_low"]["value"], Rl, "03 R_low")
    check_num(h["economic_spread"]["value"], Rh - Rl, "03 economic spread")
    check_num(h["funded_return"]["value"], F(1, 2) * (Rh - Rl), "03 funded return")
    check(h["funded_return"]["value"] and fnum(h["funded_return"]["value"]) * 2 == fnum(h["economic_spread"]["value"]), "03 funded = half economic")
    # alternative accounting of the same funded portfolio: sum of weights x returns
    funded_direct = sum((F(1, 40) * rnext[s] for s in winners), F(0)) + sum((F(-1, 40) * rnext[s] for s in losers), F(0))
    econ_direct = sum((F(1, 20) * rnext[s] for s in winners), F(0)) + sum((F(-1, 20) * rnext[s] for s in losers), F(0))
    check(funded_direct == F(1, 2) * (Rh - Rl) and econ_direct == Rh - Rl, "03 weights x returns equals spread formulas")
    # mutations
    mu = fx["mutations"]
    o2 = sorted(sig, key=lambda s: (-sig[s], _neg_id(s)))
    w2, l2 = o2[:k], o2[-k:]
    t = mu["tie_break_id_descending"]
    check(t["winners"] == w2 and t["losers"] == l2, "03 mutation id-descending legs")
    check(t["winners_differ_from_expected"] == sorted(set(w2) ^ set(winners)) and t["losers_differ_from_expected"] == sorted(set(l2) ^ set(losers)), "03 mutation diff lists")
    check(set(w2) != set(winners) and set(l2) != set(losers), "03 mutation must change membership")
    check_num(t["R_high"]["value"], sum((rnext[s] for s in w2), F(0)) / k, "03 mutation R_high")
    check_num(t["R_low"]["value"], sum((rnext[s] for s in l2), F(0)) / k, "03 mutation R_low")
    check(fnum(t["R_high"]["value"]) != Rh and fnum(t["R_low"]["value"]) != Rl, "03 mutation leg returns differ")
    o3 = sorted(sig, key=lambda s: (sig[s], s))
    l3 = o3[:k]
    b = mu["bottom_leg_ranked_separately_ascending_signal_ties_ascending_id"]
    check(b["losers"] == l3 and set(l3) != set(losers), "03 alt bottom ranking membership")
    check_num(b["R_low"]["value"], sum((rnext[s] for s in l3), F(0)) / k, "03 alt R_low")
    check(fnum(b["R_low"]["value"]) != Rl, "03 alt R_low differs")
    check_num(mu["legs_swapped_spread"]["value"], Rl - Rh, "03 swapped spread")
    check_num(mu["leg_return_divided_by_N"]["R_high"], ws / N, "03 /N mutation")
    check_derivations(fx, "03")
    check_derivation_strings(fx, "03")


def _neg_id(s):
    # descending id order key for strings of equal width
    return tuple(-ord(c) for c in s)


# ----------------------------------------------------------------------------------------------------------------------
# fixture 04
# ----------------------------------------------------------------------------------------------------------------------
def availability(N, k):
    det = []
    if N < 100:
        det.append("BELOW_MIN_TOTAL_NAMES")
    if k < 20:
        det.append("BELOW_MIN_LEG_NAMES")
    return sorted(det)


def verify_04():
    fx = load("04_min_count.yaml")
    for c in fx["cases"]:
        label = f"04 {c['id']}"
        N = c["eligible_count"]
        kb = c["k_by_rule"]
        check(kb["floor"] == k_floor(N) and kb["round"] == k_round(N) and kb["ceil"] == k_ceil(N), f"{label}: k by rule")
        check_num(kb["exact_N_over_5"], F(N, 5), f"{label} N/5")
        U = c["universe_count"]
        check_num(c["fraction_excluded"], F(U - N, U), f"{label} fraction excluded")
        if "universe_ids" in c:
            check(len(c["universe_ids"]) == U and len(set(c["universe_ids"])) == U, f"{label}: universe ids")
            ex = {e["id"] for e in c["excluded"]}
            check(U - len(ex) == N, f"{label}: eligible = universe - excluded")
            check(all(e["reason_code"] in {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"} for e in c["excluded"]), f"{label}: reason codes")
        if "eligible_ids" in c:
            check(len(c["eligible_ids"]) == N, f"{label}: eligible ids count")
        e = c["expected"]
        k = k_floor(N)
        det = availability(N, k)
        if det:
            check(e["status"] == "unavailable" and e["details"] == det, f"{label}: unavailable details {det} vs {e.get('details')}")
            check(e["winners"] is None and e["losers"] is None and e["weights"] is None, f"{label}: no legs when unavailable")
            check(e["reason_code"] == "unknown", f"{label}: reason code unknown")
        else:
            check(e["status"] == "available" and e["details"] == [], f"{label}: should be available")
            if "winners" in e:
                ids = c["eligible_ids"]
                # signal(S0nn) = nn/100: ranking descending
                order = sorted(ids, key=lambda s: (-F(int(s[1:]), 100), s))
                check(e["winners"] == order[:k] and e["losers"] == order[-k:], f"{label}: legs")
                check_num(e["weights"]["economic_factor_spread"]["winner_weight"], F(1, k), f"{label} econ w")
                check_num(e["weights"]["economic_factor_spread"]["loser_weight"], F(-1, k), f"{label} econ w-")
                check_num(e["weights"]["funded_research_portfolio"]["winner_weight"], F(1, 2 * k), f"{label} funded w")
                check_num(e["weights"]["funded_research_portfolio"]["loser_weight"], F(-1, 2 * k), f"{label} funded w-")
                check(k * F(1, 2 * k) * 2 == 1 and k * F(1, k) * 2 == 2, f"{label}: gross exposures")
                if "unassigned_middle_count" in e:
                    check(e["unassigned_middle_count"] == N - 2 * k, f"{label}: middle count")
            else:
                check(e["leg_size"] == k, f"{label}: leg size")
        if c["id"] == "N99_unavailable":
            alt = c["expected_under_alternative_rules"]
            check(availability(N, k_round(N)) == ["BELOW_MIN_TOTAL_NAMES"] == alt["round"]["details"], f"{label}: round alt")
            check(availability(N, k_ceil(N)) == ["BELOW_MIN_TOTAL_NAMES"] == alt["ceil"]["details"], f"{label}: ceil alt")
        if c["id"] == "N101_rules_differ_available":
            check(c["rules_agree"] is False and len({kb["floor"], kb["round"], kb["ceil"]}) > 1, f"{label}: rules must differ")
            ids = c["eligible_ids"]
            order = sorted(ids, key=lambda s: (-F(int(s[1:]), 100), s))
            ce = c["expected_under_alternative_rules"]["ceil"]
            check(ce["k"] == 21 and ce["winners"] == order[:21] and ce["losers"] == order[-21:], f"{label}: ceil alt legs")
    # table
    flagged = []
    for r in fx["allocation_table"]:
        N = r["N"]
        check(r["floor"] == k_floor(N) and r["round"] == k_round(N) and r["ceil"] == k_ceil(N), f"04 table N={N}")
        check_num(r["N_over_5"], F(N, 5), f"04 table N/5 {N}")
        check(r["rules_agree"] == (r["floor"] == r["round"] == r["ceil"]), f"04 table agree flag {N}")
        for rule, kk in (("floor", r["floor"]), ("round", r["round"]), ("ceil", r["ceil"])):
            check(r[f"status_{rule}"] == ("available" if not availability(N, kk) else "unavailable"), f"04 table status {rule} {N}")
        if not r["rules_agree"]:
            flagged.append(N)
        check(F(N, 5).denominator in (1, 5), "04 N/5 never a half")
    check(fx["rules_disagree_for_N"] == flagged, "04 disagreement list")
    # brute force impossibility
    ok = True
    for N in range(100, 20001):
        if min(k_floor(N), k_round(N), k_ceil(N)) < 20:
            ok = False
            break
    check(ok, "04 impossibility: N >= 100 always gives >= 20 per leg under floor/round/ceil")
    check(all((k_floor(N) >= 20) == (N >= 100) for N in range(0, 20001)), "04 floor: leg test iff N >= 100 (tests coincide)")
    check(min(N for N in range(0, 200) if k_round(N) >= 20) == 98 and min(N for N in range(0, 200) if k_ceil(N) >= 20) == 96, "04 round/ceil thresholds 98/96")
    check_derivations(fx, "04")
    check_derivation_strings(fx, "04")


# ----------------------------------------------------------------------------------------------------------------------
# fixture 05
# ----------------------------------------------------------------------------------------------------------------------
def verify_05():
    fx = load("05_two_dates_manual.yaml")
    check_month_ends(fx["month_ends"], "05")
    TR = {s["id"]: tr_of(s) for s in fx["securities"]}
    check(sorted(TR) == [f"S{n:03d}" for n in range(1, 101)], "05 ids")
    check(all(v is not None and v > 0 for tr in TR.values() for v in tr.values()), "05 all TR complete and positive")
    # filler rule
    for j in range(1, 93):
        sid = f"S{8 + j:03d}"
        check([int(x) for x in fx["securities"][8 + j - 1]["tr"]] == [200] * 11 + [154 + j, 247 - j, 247 - j], f"05 filler {sid} TR")
    N = 100
    k = N // 5
    check(k == k_round(N) == k_ceil(N) == 20, "05 k rules agree")
    prev_sig = {}
    for form in fx["formations"]:
        f = int([r for r in fx["month_ends"] if r["month_end_session"] == form["formation_session"]][0]["m"])
        t = f + 1
        check(form["index_map"] == {"t": t, "t_minus_1": t - 1, "t_minus_2": t - 2, "t_minus_12": t - 12, "t_minus_13": t - 13}, f"05 {form['id']} index map")
        sig = {}
        for s, tr in TR.items():
            v = signal_product(tr, t)
            check(v == tr[t - 2] / tr[t - 13] - 1, f"05 {form['id']} {s} identity")
            sig[s] = v
        # filler closed forms
        for j in range(1, 93):
            sid = f"S{8 + j:03d}"
            check(sig[sid] == (F(j - 46, 200) if form["id"] == "A" else F(47 - j, 200)), f"05 {form['id']} {sid} closed form")
        order = rank_order(sig)
        check([r["id"] for r in form["ranking"]] == order, f"05 {form['id']} ranking order")
        for r in form["ranking"]:
            s = r["id"]
            gt = sum(1 for u in sig if sig[u] > sig[s])
            eq = sum(1 for u in sig if sig[u] == sig[s] and u < s)
            check(r["pos"] == 1 + gt + eq, f"05 {form['id']} pos {s}")
            check_num(r["signal"], sig[s], f"05 {form['id']} signal {s}")
            check(r["leg"] == ("winner" if r["pos"] <= k else "loser" if r["pos"] > N - k else "middle"), f"05 {form['id']} leg {s}")
        winners, losers = order[:k], order[-k:]
        check(form["winners"] == winners and form["losers"] == losers and form["k"] == k, f"05 {form['id']} legs")
        check(form["status"] == "available" and form["eligible_count"] == 100 and form["universe_count"] == 100, f"05 {form['id']} availability")
        check_num(form["fraction_excluded"], F(0), f"05 {form['id']} fraction excluded")
        for nm in form["named_signals"]:
            s = nm["id"]
            check_num(nm["signal"], sig[s], f"05 {form['id']} named {s}")
            check(nm["position"] == order.index(s) + 1, f"05 {form['id']} named pos {s}")
            check_num(nm["wrong_window_t_minus_11_to_t_minus_1_signal"], TR[s][t - 1] / TR[s][t - 12] - 1, f"05 {form['id']} named wrong {s}")
        # mutation: shifted window
        sw = {s: TR[s][t - 1] / TR[s][t - 12] - 1 for s in TR}
        ow = rank_order(sw)
        ww, lw = ow[:k], ow[-k:]
        m = form["mutation_wrong_window_t_minus_11_to_t_minus_1"]
        check(m["winners_not_in_expected"] == sorted(set(ww) - set(winners)) and m["winners_missing_vs_expected"] == sorted(set(winners) - set(ww)), f"05 {form['id']} mut winners")
        check(m["losers_not_in_expected"] == sorted(set(lw) - set(losers)) and m["losers_missing_vs_expected"] == sorted(set(losers) - set(lw)), f"05 {form['id']} mut losers")
        if "mutation_lagged_window_t_minus_13_to_t_minus_3" in form:
            ml = form["mutation_lagged_window_t_minus_13_to_t_minus_3"]
            sl = {s: TR[s][t - 3] / TR[s][t - 14] - 1 for s in TR}
            ol = rank_order(sl)
            check(ml["winners"] == ol[:k] and ml["losers"] == ol[-k:], f"05 {form['id']} lag mutation legs")
            check(set(ol[:k]) != set(winners), f"05 {form['id']} lag mutation must change winners")
        prev_sig[form["id"]] = (sig, winners, losers)
    # the two formation dates must differ in membership (rankings are genuinely different)
    check(prev_sig["A"][1] != prev_sig["B"][1] and prev_sig["A"][2] != prev_sig["B"][2], "05 A and B legs differ")
    # specific hand checks
    sa, sb = prev_sig["A"][0], prev_sig["B"][0]
    check(sa["S002"] == 0 and sb["S002"] == F(1, 2), "05 S002 skipped month: A 0, B 1/2")
    check(sa["S005"] == 0 and sb["S005"] == F(-3, 5), "05 S005 skipped month: A 0, B -3/5")
    check(sa["S003"] == F(1, 2) and sb["S003"] == 0, "05 S003 drops out of the window")
    check(sb["S004"] == F(-9, 19), "05 S004 B = -9/19")
    check(sa["S007"] == sa["S100"] == F(23, 100) and sb["S007"] == sb["S035"] == F(1, 10), "05 S007 ties")
    check(sa["S008"] == sa["S024"] == F(-3, 20) and sb["S008"] == sb["S095"] == F(-1, 5), "05 S008 ties")
    check_derivations(fx, "05")
    check_derivation_strings(fx, "05")


def main() -> int:
    for fn in (verify_01, verify_02, verify_03, verify_04, verify_05):
        fn()
    # calendar self-check against facts stated in specs/wp9_conventions.md
    expected_hol = {dt.date.fromisoformat(s) for s in [
        "2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29", "2023-06-19", "2023-07-04", "2023-09-04", "2023-11-23", "2023-12-25",
        "2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25"]}
    check(HOL == expected_hol, f"rule-based holiday set differs from the published 2023/2024 NYSE list: {sorted(HOL ^ expected_hol)}")
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} of {CHECKS} checks")
        for m in FAILURES[:60]:
            print("  -", m)
        return 1
    print(f"OK: all {CHECKS} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
