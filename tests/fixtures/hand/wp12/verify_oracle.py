#!/usr/bin/env python3
"""INDEPENDENT re-derivation of the WP12 hand fixtures (stdlib + PyYAML + fractions/decimal only;
imports no project code and nothing from the generator).

It re-derives, from the fixture INPUTS and the rules of the WP12 brief / [G p.9, p.12]:

* the number encoding (every rational is checked as a reduced fraction, every square root against its
  exact square and its 25-significant-digit decimal) and that every number sits under a derivation;
* the common-date alignment: overlapping labelled months only, the missing-months table with reasons,
  the flat/unlabelled report, the counts;
* the metric functions by a SECOND route (normal-equation/Cramer form of OLS: beta = (n*Sxy - Sx*Sy)/
  (n*Sxx - Sx**2), correlation and sample sd from the same raw aggregates), on the main series, the
  boundary cases (exact 0.7 / 0.5 / 2.0, refusals at a zero benchmark mean and a zero benchmark sd,
  a single overlap, no overlap) and the triage flags;
* the rolling window mechanics (36 overlapping-pair observations, obs-indexed, no point on a shorter
  tail) by re-slicing the overlap list read from 00_inputs.yaml;
* the bootstrap CI algorithm twice: the exhaustive 49-resample enumeration (each resample re-derived
  from its block starts) and the fixed-seed 10000-resample run (the frozen RNG semantics are a recorded
  input; all statistics, counts and quantile indices are recomputed here);
* both portfolio conventions, the constituent Jaccard cases, and the single percent->decimal conversion;
* a list of literal hand values (mean ratio -2/5, total spread -7/50, the top-10 order, the exactly-0.7
  case, the enumerated CI bounds 31/32 and 37/11, the fixed-seed degenerate count 781, ...).

Exit code 0 only if everything agrees.  Usage: python3 verify_oracle.py [fixture_dir]
"""
from __future__ import annotations

import os
import random
import sys
from decimal import Decimal, localcontext, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
FAILURES: list[tuple[str, str]] = []
CHECKS = 0
COUNTS: dict[str, int] = {}
CURRENT = ""
PHRASE = "proposed default — frozen by controller, user review pending"


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    COUNTS[CURRENT] = COUNTS.get(CURRENT, 0) + 1
    if not cond:
        FAILURES.append((CURRENT, msg))


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def fstr(v: F) -> str:
    v = F(v)
    return str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator}"


def _div_dec(n, d, prec):
    with localcontext() as ctx:
        ctx.prec = prec
        ctx.rounding = ROUND_HALF_EVEN
        return Decimal(n) / Decimal(d)


def is_number_rec(d):
    return isinstance(d, dict) and ("fraction" in d or "exact_square" in d)


def rat(d) -> F:
    return F(d["fraction"])


def eq_rat(tag, d, expected: F):
    if not isinstance(d, dict) or "fraction" not in d:
        check(False, f"{tag}: expected a rational record, got {d!r}")
        return
    check(rat(d) == F(expected), f"{tag}: fraction {d['fraction']} != expected {fstr(F(expected))}")
    v = rat(d)
    dec = Decimal(str(d["decimal"]))
    if d["decimal_is_exact"]:
        check(dec == Decimal(v.numerator) / Decimal(v.denominator),
              f"{tag}: decimal {d['decimal']} marked exact but is not equal to {fstr(v)}")
    else:
        ref = _div_dec(v.numerator, v.denominator, 15)
        check(dec == ref, f"{tag}: decimal {d['decimal']} != 15-significant-digit form {ref}")


def eq_sq(tag, d, expected_sq: F, sign: int = 1):
    sq = F(expected_sq)
    if not isinstance(d, dict) or "exact_square" not in d or "fraction" in d:
        from math import isqrt
        rn, rd = isqrt(sq.numerator), isqrt(sq.denominator)
        if rn * rn == sq.numerator and rd * rd == sq.denominator:
            eq_rat(tag, d, sign * F(rn, rd))
            return
        check(False, f"{tag}: expected a square-root record for {sq}")
        return
    check(F(d["exact_square"]) == sq, f"{tag}: exact_square {d['exact_square']} != {sq}")
    sgn = d.get("sign", "positive")
    check(sgn == ("negative" if sign < 0 else "positive"), f"{tag}: sign {sgn} != {sign}")
    correct = sqrt_exact(sq) * (1 if sign > 0 else -1)
    check(abs(Decimal(str(d["decimal"])) - correct) <= abs(correct) * Decimal("1e-24") + Decimal("1e-40"),
          f"{tag}: decimal {d['decimal']} does not match sqrt({sq}) to 25 significant digits")


def sqrt_exact(sq: F) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        return _div_dec(sq.numerator, sq.denominator, 60).sqrt()


def eq_value(tag, d, sq: F, sign: int = 1):
    """Expected value = sign*sqrt(sq): root record, or rational record when sq is a perfect square."""
    from math import isqrt
    rn, rd = isqrt(sq.numerator), isqrt(sq.denominator)
    if sq == 0 or (rn * rn == sq.numerator and rd * rd == sq.denominator):
        eq_rat(tag, d, sign * F(rn, rd))
    else:
        eq_sq(tag, d, sq, sign)


def is_nc(d, code):
    return isinstance(d, dict) and d.get("status") == "not_computable" and d.get("code") == code


# ------------------------------------------------------------------ independent statistics (second route)
def agg(xs, ys):
    """Raw aggregates: n*Sxx - Sx^2 etc. (normal-equation / Cramer form)."""
    n = len(xs)
    sx, sy = sum(xs), sum(ys)
    sxx = sum(x * x for x in xs)
    syy = sum(y * y for y in ys)
    sxy = sum(x * y for x, y in zip(xs, ys))
    return {"n": n, "sx": sx, "sy": sy, "xx": n * sxx - sx * sx, "yy": n * syy - sy * sy,
            "xy": n * sxy - sx * sy}


def metrics_ind(xs, ys):
    """Independent metric block on (benchmark, candidate)."""
    n = len(xs)
    out = {"n": n}
    if n == 0:
        out["all_refused"] = True
        return out
    a = agg(xs, ys)
    out["mean_x"] = F(a["sx"], n)
    out["mean_y"] = F(a["sy"], n)
    if out["mean_x"] == 0:
        out["mean_ratio_refused"] = "MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO"
    else:
        out["mean_ratio"] = out["mean_y"] / out["mean_x"]
    if n < 2:
        out["sd_refused"] = True
        return out
    out["var_x"] = F(a["xx"], n * (n - 1))          # a["xx"] = n * SSD, so variance = n*SSD/(n(n-1))
    out["var_y"] = F(a["yy"], n * (n - 1))
    if out["var_x"] == 0:
        out["vol_ratio_refused"] = "VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO"
    else:
        out["vol_ratio_sq"] = out["var_y"] / out["var_x"]
    if out["var_x"] == 0 or out["var_y"] == 0:
        out["corr_refused"] = "ZERO_VARIANCE"
    else:
        out["corr_sq"] = F(a["xy"] * a["xy"], a["xx"] * a["yy"])
        out["corr_sign"] = 1 if a["xy"] > 0 else (-1 if a["xy"] < 0 else 1)
    if a["xx"] == 0:
        out["ols_refused"] = "OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO"
    else:
        out["beta"] = F(a["xy"], a["xx"])
        out["alpha"] = F(a["sy"], n) - out["beta"] * F(a["sx"], n)
    return out


def flag_state(m):
    c = None
    if "corr_sq" in m:
        c = (m["corr_sign"] < 0) or (m["corr_sq"] < F(49, 100))
    v = None
    if "vol_ratio_sq" in m:
        v = m["vol_ratio_sq"] < F(1, 4) or m["vol_ratio_sq"] > F(4)
    elif "vol_ratio" in m:
        v = m["vol_ratio"] < F(1, 2) or m["vol_ratio"] > F(2)
    return c, v


# ------------------------------------------------------------------ file checks
def walk(node, has_derivation, path, fname):
    if isinstance(node, dict):
        if is_number_rec(node):
            check(has_derivation, f"{fname}: number at {path} has no enclosing derivation")
            if "fraction" in node:
                check(rat(node) * 1 == rat(node), f"{path}: unparsable fraction")
            else:
                check(F(node["exact_square"]) >= 0, f"{path}: bad exact_square")
            return
        here = has_derivation or any("derivation" in k for k in node)
        for k, v in node.items():
            walk(v, here, f"{path}/{k}", fname)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk(v, has_derivation, f"{path}[{i}]", fname)


def series_months(block):
    return {m: (None if rec["value"] is None else rat(rec["value"]), rec.get("reason"), rec.get("label"))
            for m, rec in block["months"].items()}


def verify_00(d, raw, docs=None):
    check(d["schema_version"] == 1, "schema_version")
    check(d["fixture"] == "wp12/00_inputs", "fixture name")
    check("conditional_on" in d and d["conditional_on"], "conditional_on present")
    fr = d["frozen_readings"]
    check(len(fr) == 12, f"expected 12 frozen readings, got {len(fr)}")
    check([r["id"] for r in fr] == [f"FR{i}" for i in range(1, 13)], "frozen reading ids FR1..FR12")
    for r in fr:
        check(PHRASE in r["derivation"], f"{r['id']}: derivation lacks the controller-frozen phrase")
    con = d["constants"]
    check(con["bootstrap"]["block_length"] == 6 and con["bootstrap"]["n_resamples"] == 10000,
          "bootstrap block length 6 / B 10000")
    check(con["bootstrap"]["seed"] == 20261012, "recorded seed 20261012")
    check(con["bootstrap"]["ci"]["level"] == 0.95 and con["bootstrap"]["ci"]["lower_q"] == 0.025
          and con["bootstrap"]["ci"]["upper_q"] == 0.975, "CI level/quantiles")
    check(con["rolling"]["window_obs"] == 36 and con["rolling"]["requires_all_obs"] is True, "rolling 36 all required")
    check(con["triage"]["corr_below"] == "0.7" or con["triage"]["corr_below"] == 0.7, "corr trigger 0.7")
    check(con["triage"]["vol_ratio_outside"] == [0.5, 2.0], "vol ratio band [0.5, 2.0]")
    check(con["triage"]["acceptance_gate"] is False, "triage is not an acceptance gate")
    check(con["portfolio_conventions"] and "ECONOMIC_FACTOR_SPREAD" in con["portfolio_conventions"], "conventions")
    cm = d["main_series"]["candidate"]["months"]
    bm = d["main_series"]["benchmark"]["months"]
    check(len(cm) == 15 and len(bm) == 15, "main series 15 months each")
    check(sum(1 for r in cm.values() if r["value"] is None) == 1, "one missing candidate month")
    check(sum(1 for r in bm.values() if r["value"] is None) == 1, "one missing benchmark month")
    allowed = {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"}
    for m, r in list(cm.items()) + list(bm.items()):
        if r["value"] is None:
            check(r["reason"] in allowed - {"pre_listing"} or r["reason"] in allowed, f"{m}: reason {r['reason']}")
    lc = d["long_series"]["candidate"]["months"]
    check(len(lc) == 42, "long series 42 months")
    check(sum(1 for r in lc.values() if r["value"] is None) == 1, "one missing long candidate month")
    check(len(d["bootstrap_case"]["benchmark"]) == 12 and len(d["bootstrap_case"]["candidate"]) == 12, "bootstrap 12 obs")
    check(len(d["boundary_cases"]) == 10, f"10 boundary cases, got {len(d['boundary_cases'])}")
    check(len(d["constituents_case"]["months"]) == 7, "7 constituent months")
    # literals derived by hand from the raw inputs
    cmv = series_months(d["main_series"]["candidate"])
    bmv = series_months(d["main_series"]["benchmark"])
    check(cmv["2023-10"][0] is None and cmv["2023-10"][1] == "late_publication", "candidate 2023-10 late_publication")
    check(bmv["2024-01"][0] is None and bmv["2024-01"][1] == "outage", "benchmark 2024-01 outage")
    check(cmv["2023-01"][2] is None, "2023-01 candidate unlabelled")
    check(cmv["2023-07"][2] == "FLAT_UNAVAILABLE", "2023-07 flat month")


def main_overlap_ind(d):
    cm = series_months(d["main_series"]["candidate"])
    bm = series_months(d["main_series"]["benchmark"])
    ov = []
    for m in sorted(set(cm) | set(bm)):
        cv, _, cl = cm[m]
        bv, _, bl = bm[m]
        if cv is not None and bv is not None and cl not in (None, "FLAT_UNAVAILABLE") \
                and bl not in (None, "FLAT_UNAVAILABLE"):
            ov.append(m)
    return ov, cm, bm


def verify_01(d, d00, raw):
    ov, cm, bm = main_overlap_ind(d00)
    a = d["main_alignment"]
    check(a["overlapping_months"] == ov, f"overlapping months {a['overlapping_months']} != {ov}")
    check(a["overlapping_months"] == ["2023-02", "2023-03", "2023-04", "2023-05", "2023-06", "2023-08",
                                      "2023-09", "2023-11", "2023-12", "2024-02", "2024-03"],
          "literal overlap list")
    check(a["counts"] == {"calendar_months": 15, "overlapping_months": 11, "missing_months": 2,
                          "flat_or_unlabelled_months": 2}, f"counts {a['counts']}")
    miss = [(r["month"], r["series"], r["reason"]) for r in a["missing_months"]]
    check(miss == [("2023-10", "candidate", "late_publication"), ("2024-01", "benchmark", "outage")],
          f"missing table {miss}")
    sep = [(r["month"], r["state"]) for r in a["flat_or_unlabelled_months"]]
    check(sep == [("2023-01", "unlabelled"), ("2023-07", "flat")], f"flat/unlabelled table {sep}")
    check(all("never enters a metric" in r["note"] for r in a["flat_or_unlabelled_months"]), "separate note")
    for row in a["months"]:
        m = row["month"]
        cv = cm[m][0]
        check((row["candidate"]["value"] is None) == (cv is None), f"{m}: candidate nullity")
    lg = d["long_alignment"]
    lc = series_months(d00["long_series"]["candidate"])
    lb = series_months(d00["long_series"]["benchmark"])
    lov = [m for m in sorted(lc) if lc[m][0] is not None and lb[m][0] is not None]
    check(lg["overlapping_months"] == len(lov) == 40, f"long overlaps {lg['overlapping_months']}")
    check(lg["overlap_index_map"][35]["month"] == "2022-02" and lg["thirty_sixth_overlap_month"] == "2022-02",
          "36th overlap month 2022-02")
    check(lg["first_overlap_month"] == "2019-01" and lg["last_overlap_month"] == "2022-06", "long first/last overlap")
    lm = [(r["month"], r["series"], r["reason"]) for r in lg["missing_months"]]
    check(lm == [("2019-10", "candidate", "no_trade"), ("2021-01", "benchmark", "outage")], f"long missing {lm}")
    check(d["no_overlap_case"]["status"] == "NO_OVERLAPPING_MONTHS" and
          d["no_overlap_case"]["overlapping_months"] == [], "no-overlap case")


def verify_02(d, d00, raw):
    ov, cm, bm = main_overlap_ind(d00)
    xs = [bm[m][0] for m in ov]
    ys = [cm[m][0] for m in ov]
    m = metrics_ind(xs, ys)
    mm = d["main_metrics"]
    check(mm["n_overlap_months"] == 11, "n overlap 11")
    eq_rat("mean_candidate", mm["mean_candidate"], m["mean_y"])
    eq_rat("mean_benchmark", mm["mean_benchmark"], m["mean_x"])
    eq_rat("mean_ratio", mm["mean_ratio"], m["mean_ratio"])
    check(m["mean_ratio"] == F(-2, 5), "literal mean ratio -2/5")
    eq_value("sd_candidate", mm["sd_candidate"], m["var_y"])
    eq_value("sd_benchmark", mm["sd_benchmark"], m["var_x"])
    eq_value("vol_ratio", mm["vol_ratio"], m["vol_ratio_sq"])
    eq_value("correlation", mm["correlation"], m["corr_sq"], m["corr_sign"])
    eq_rat("beta", mm["beta"], m["beta"])
    eq_rat("alpha", mm["alpha"], m["alpha"])
    cflag, vflag = flag_state(m)
    check(mm["triage"]["corr_below_0.7"] == cflag and mm["triage"]["vol_ratio_outside_0.5_2.0"] == vflag,
          "main triage flags")
    check(mm["triage"]["is_acceptance_gate"] is False, "triage not a gate")
    # cumulative arithmetic spread, per month and total
    run, total = [], F(0)
    for i, mo in enumerate(ov):
        total += ys[i] - xs[i]
        eq_rat(f"cumulative[{mo}]", mm["cumulative_spread"]["monthly"][i]["cumulative_spread"], total)
    eq_rat("cumulative total", mm["cumulative_spread"]["total"], total)
    check(total == F(-7, 50), "literal total arithmetic spread -7/50")
    # top-10 order, ties by earlier month
    ranked = sorted(((mo, ys[i] - xs[i]) for i, mo in enumerate(ov)), key=lambda md: (-abs(md[1]), md[0]))
    got = [(r["month"], rat(r["difference"])) for r in mm["top10_disagreement_months"]]
    check(got == [(mo, dd) for mo, dd in ranked[:10]], f"top-10 order {got}")
    check(got[:3] == [("2024-02", F(-9, 100)), ("2023-03", F(-1, 25)), ("2023-11", F(-1, 25))],
          "literal top-10 head with the 0.04 tie")
    check([(r["month"], rat(r["absolute_difference"])) for r in mm["months_outside_top10"]] ==
          [("2023-12", F(0))], "11th month outside top-10")
    # compounded probe is a labelled diagnostic, not asserted
    check(mm["compounded_spread_probe"]["asserted"] is False, "compounded probe unasserted")
    # boundary / refusal cases
    for case, d00case in zip(d["boundary_and_refusal_cases"], d00["boundary_cases"]):
        check(case["id"] == d00case["id"], f"boundary id {case['id']}")
        bx = [rat(v) for v in d00case["benchmark"]]
        by = [rat(v) for v in d00case["candidate"]]
        mi = metrics_ind(bx, by)
        tag = case["id"]
        if mi["n"] == 0:
            continue
        if isinstance(mi.get("mean_ratio_refused"), str):
            check(is_nc(case["mean_ratio"], mi["mean_ratio_refused"]), f"{tag}: mean ratio refusal")
        else:
            eq_rat(f"{tag}.mean_ratio", case["mean_ratio"], mi["mean_ratio"])
        if mi.get("sd_refused"):
            check(is_nc(case["vol_ratio"], "VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS")
                  or isinstance(case["vol_ratio"], dict) and case["vol_ratio"].get("status") == "not_computable",
                  f"{tag}: vol ratio refused at n<2")
        elif isinstance(mi.get("vol_ratio_refused"), str):
            check(is_nc(case["vol_ratio"], mi["vol_ratio_refused"]), f"{tag}: vol ratio refusal")
        else:
            eq_value(f"{tag}.vol_ratio", case["vol_ratio"], mi["vol_ratio_sq"])
        if isinstance(mi.get("corr_refused"), str) or mi.get("sd_refused"):
            check(case["correlation"].get("status") == "not_computable", f"{tag}: correlation refused")
        else:
            eq_value(f"{tag}.correlation", case["correlation"], mi["corr_sq"], mi["corr_sign"])
        cf, vf = flag_state(mi)
        check(case["triage"]["corr_below_0.7"] == cf, f"{tag}: corr flag {case['triage']['corr_below_0.7']} != {cf}")
        check(case["triage"]["vol_ratio_outside_0.5_2.0"] == vf, f"{tag}: vol flag")
    # literals for the boundary cases
    by_id = {c["id"]: c for c in d["boundary_and_refusal_cases"]}
    eq_rat("corr 0.7 case", by_id["CORR_AT_0.7"]["correlation"], F(7, 10))
    check(by_id["CORR_AT_0.7"]["triage"]["corr_below_0.7"] is False, "corr exactly 0.7 is NOT flagged")
    eq_rat("corr -0.7 case", by_id["CORR_AT_MINUS_0.7"]["correlation"], F(-7, 10))
    check(by_id["CORR_AT_MINUS_0.7"]["triage"]["corr_below_0.7"] is True, "corr exactly -0.7 IS flagged")
    eq_rat("vol 0.5 case", by_id["VOL_RATIO_AT_0.5"]["vol_ratio"], F(1, 2))
    check(by_id["VOL_RATIO_AT_0.5"]["triage"]["vol_ratio_outside_0.5_2.0"] is False,
          "vol ratio exactly 0.5 is NOT flagged")
    eq_rat("vol 0.4999 case", by_id["VOL_RATIO_BELOW"]["vol_ratio"], F(4999, 10000))
    check(by_id["VOL_RATIO_BELOW"]["triage"]["vol_ratio_outside_0.5_2.0"] is True, "0.4999 IS flagged")
    eq_rat("vol 2.0 case", by_id["VOL_RATIO_AT_2.0"]["vol_ratio"], F(2))
    check(by_id["VOL_RATIO_AT_2.0"]["triage"]["vol_ratio_outside_0.5_2.0"] is False,
          "vol ratio exactly 2.0 is NOT flagged")
    eq_rat("vol 2.0004 case", by_id["VOL_RATIO_ABOVE"]["vol_ratio"], F(5001, 2500))
    check(by_id["VOL_RATIO_ABOVE"]["triage"]["vol_ratio_outside_0.5_2.0"] is True, "2.0004 IS flagged")
    eq_value("triage positive corr", by_id["TRIAGE_POSITIVE"]["correlation"], F(1, 5))
    eq_value("triage positive vol", by_id["TRIAGE_POSITIVE"]["vol_ratio"], F(5))
    check(by_id["TRIAGE_POSITIVE"]["triage"]["corr_below_0.7"] is True
          and by_id["TRIAGE_POSITIVE"]["triage"]["vol_ratio_outside_0.5_2.0"] is True,
          "triage positive case flags both")
    eq_rat("single overlap mean ratio", by_id["SINGLE_OVERLAP"]["mean_ratio"], F(1, 2))
    check(is_nc(by_id["SINGLE_OVERLAP"]["beta"], "OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS"),
          "single overlap beta refused")
    check(is_nc(by_id["MEAN_RATIO_BENCHMARK_MEAN_ZERO"]["mean_ratio"],
                "MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO"), "zero-mean refusal code")
    eq_rat("zero-mean case vol ratio", by_id["MEAN_RATIO_BENCHMARK_MEAN_ZERO"]["vol_ratio"], F(1))
    check(is_nc(by_id["VOL_RATIO_BENCHMARK_SD_ZERO"]["vol_ratio"],
                "VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO"), "zero-sd refusal code")
    eq_rat("zero-sd case mean ratio", by_id["VOL_RATIO_BENCHMARK_SD_ZERO"]["mean_ratio"], F(1, 2))
    no = d["no_overlap_metrics"]
    check(no["refusal"] == "NO_OVERLAPPING_MONTHS" and is_nc(no["mean_ratio"], "NO_OVERLAPPING_MONTHS")
          and is_nc(no["beta"], "NO_OVERLAPPING_MONTHS"), "no-overlap metrics refused")


# ------------------------------------------------------------------ rolling
def verify_03(d, d00, raw):
    lc = series_months(d00["long_series"]["candidate"])
    lb = series_months(d00["long_series"]["benchmark"])
    lov = [m for m in sorted(lc) if lc[m][0] is not None and lb[m][0] is not None]
    W = 36
    check(len(lov) == 40, f"40 long overlaps, got {len(lov)}")
    check(d["parameters"]["window_obs"] == 36, "window 36")
    pts = d["points"]
    check(len(pts) == len(lov) - W + 1 == 5, f"5 rolling points, got {len(pts)}")
    for p, rec in enumerate(pts, start=1):
        win = lov[p - 1:p - 1 + W]
        xs = [lb[m][0] for m in win]
        ys = [lc[m][0] for m in win]
        a = agg(xs, ys)
        check(rec["overlap_start"] == p and rec["overlap_end"] == p + W - 1, f"point {p}: overlap indices")
        check(rec["first_month"] == win[0] and rec["last_month"] == win[-1], f"point {p}: month span")
        check(rec["window_obs"] == W, f"point {p}: window size")
        eq_rat(f"point {p} mean_benchmark", rec["mean_benchmark"], F(a["sx"], W))
        eq_rat(f"point {p} mean_candidate", rec["mean_candidate"], F(a["sy"], W))
        eq_rat(f"point {p} Sxx", rec["Sxx"], F(a["xx"], W))
        eq_rat(f"point {p} Syy", rec["Syy"], F(a["yy"], W))
        eq_rat(f"point {p} Sxy", rec["Sxy"], F(a["xy"], W))
        eq_value(f"point {p} correlation", rec["correlation"], F(a["xy"] * a["xy"], a["xx"] * a["yy"]),
                 1 if a["xy"] > 0 else -1)
    # literals: window mechanics
    eq_rat("point 1 Sxx", pts[0]["Sxx"], F(2843, 360000))
    eq_rat("point 1 Syy", pts[0]["Syy"], F(683, 90000))
    eq_rat("point 1 Sxy", pts[0]["Sxy"], F(37, 180000))
    eq_value("point 1 r2", pts[0]["correlation"], F(1369, 1941769))
    eq_value("point 5 r2", pts[4]["correlation"], F(1, 807001), -1)
    check(pts[0]["first_month"] == "2019-01" and pts[0]["last_month"] == "2022-02", "point 1 spans 2019-01..2022-02")
    check(pts[4]["last_month"] == "2022-06", "point 5 ends at the last overlap")
    # no point on a shorter tail, and the first point month
    np_ = d["no_point_records"]
    check(len(np_) == 35 and [r["overlap_index"] for r in np_] == list(range(1, 36)), "35 no-point records")
    check(all(r["status"] == "no_point" and r["reason"] == "INSUFFICIENT_OVERLAP_WINDOW_36" for r in np_),
          "no-point reason/status")
    check("2022-02" in d["first_point_derivation"], "first point derivation names 2022-02")
    mut = d["mutation_reference_calendar_locked"]
    cal = [m for m in lov if "2019-03" <= m <= "2022-02"]
    check(len(cal) == 34 and mut["overlaps_in_window"] == 34, f"calendar-locked overlaps {len(cal)}")
    check(mut["status"] == "no_point", "calendar-locked window produces no point")


# ------------------------------------------------------------------ bootstrap
def boot_inputs(d00):
    b = d00["bootstrap_case"]
    return [rat(v) for v in b["benchmark"]], [rat(v) for v in b["candidate"]]


def verify_04(d, d00, raw):
    xs, ys = boot_inputs(d00)
    n, L = 12, 6
    K = n - L + 1
    e = d["enumerated_case"]
    check(e["n_resamples"] == K * K == 49, "49 enumerated resamples")
    check(len(e["resamples"]) == 49, "49 resample records")
    betas, alphas, deg = [], [], 0
    k = 0
    for s1 in range(K):
        for s2 in range(K):
            rec = e["resamples"][k]
            k += 1
            check(rec["resample"] == k and rec["blocks_zero_based"] == [s1, s2],
                  f"resample {k}: enumeration order/blocks {rec['blocks_zero_based']}")
            idx = list(range(s1, s1 + L)) + list(range(s2, s2 + L))
            mi = metrics_ind([xs[i] for i in idx], [ys[i] for i in idx])
            if mi.get("ols_refused"):
                deg += 1
                check(rec["status"] == "degenerate", f"resample {rec['resample']}: degenerate status")
            else:
                check(rec["status"] == "valid", f"resample {rec['resample']}: valid status")
                eq_rat(f"resample {rec['resample']} beta", rec["beta"], mi["beta"])
                eq_rat(f"resample {rec['resample']} alpha", rec["alpha"], mi["alpha"])
                betas.append(mi["beta"])
                alphas.append(mi["alpha"])
    check(deg == 4 and e["n_degenerate"] == 4, f"4 degenerate resamples, oracle got {deg}")
    check(e["n_valid"] == 45 and len(betas) == 45, "45 valid")
    betas.sort()
    alphas.sort()
    check([rat(v) for v in e["sorted_beta"]] == betas, "sorted beta list")
    check([rat(v) for v in e["sorted_alpha"]] == alphas, "sorted alpha list")
    check(e["index_low"] == int(0.025 * 45) == 1 and e["index_high"] == int(0.975 * 45) == 43
          and e["index_median"] == int(0.5 * 45) == 22, "enumerated quantile indices")
    eq_rat("enumerated ci_beta low", e["ci_beta"]["low"], betas[1])
    eq_rat("enumerated ci_beta high", e["ci_beta"]["high"], betas[43])
    eq_rat("enumerated ci_alpha low", e["ci_alpha"]["low"], alphas[1])
    eq_rat("enumerated ci_alpha high", e["ci_alpha"]["high"], alphas[43])
    eq_rat("enumerated median beta", e["median_beta"], betas[22])
    eq_rat("enumerated median alpha", e["median_alpha"], alphas[22])
    # literals
    eq_rat("literal ci_beta low", e["ci_beta"]["low"], F(31, 32))
    eq_rat("literal ci_beta high", e["ci_beta"]["high"], F(37, 11))
    eq_rat("literal ci_alpha low", e["ci_alpha"]["low"], F(-19, 1100))
    eq_rat("literal ci_alpha high", e["ci_alpha"]["high"], F(9, 800))
    eq_rat("literal median beta", e["median_beta"], F(35, 23))
    eq_rat("literal median alpha", e["median_alpha"], F(9, 2300))
    # point estimate on the full sample
    full = metrics_ind(xs, ys)
    eq_rat("bootstrap point beta", d["point_estimates"]["beta"], F(18, 17))
    eq_rat("bootstrap point alpha", d["point_estimates"]["alpha"], F(13, 1700))
    check(full["beta"] == F(18, 17) and full["alpha"] == F(13, 1700), "oracle full-sample OLS")
    # fixed-seed run (the RNG semantics are a recorded input; statistics and indices are recomputed here)
    f = d["fixed_seed_case"]
    check(f["seed"] == 20261012 and f["n_resamples"] == 10000, "seed and B")
    rng = random.Random(20261012)
    draws, betas2, alphas2, deg2 = [], [], [], 0
    for _ in range(10000):
        idx = []
        for _j in range(2):
            s = rng.randrange(K)
            draws.append(s)
            idx += list(range(s, s + L))
        mi = metrics_ind([xs[i] for i in idx], [ys[i] for i in idx])
        if mi.get("ols_refused"):
            deg2 += 1
        else:
            betas2.append(mi["beta"])
            alphas2.append(mi["alpha"])
    betas2.sort()
    alphas2.sort()
    nv = len(betas2)
    check(deg2 == f["n_degenerate"] == 781, f"fixed-seed degenerate count {f['n_degenerate']} != {deg2}")
    check(nv == f["n_valid"] == 9219, f"fixed-seed valid count {f['n_valid']} != {nv}")
    check(f["first_10_block_start_draws"] == draws[:10] == [3, 0, 6, 0, 0, 0, 4, 6, 6, 4], "fixed-seed draw ledger")
    for q in f["quantiles"]:
        qv = F(q["q"])
        i = int(qv * nv)
        check(q["index"] == i, f"quantile {q['q']}: index {q['index']} != {i}")
        eq_rat(f"quantile {q['q']} beta", q["beta"], betas2[i])
        eq_rat(f"quantile {q['q']} alpha", q["alpha"], alphas2[i])
    eq_rat("fixed-seed ci_beta low", f["ci_beta"]["low"], betas2[int(0.025 * nv)])
    eq_rat("fixed-seed ci_beta high", f["ci_beta"]["high"], betas2[int(0.975 * nv)])
    eq_rat("fixed-seed ci_alpha low", f["ci_alpha"]["low"], alphas2[int(0.025 * nv)])
    eq_rat("fixed-seed ci_alpha high", f["ci_alpha"]["high"], alphas2[int(0.975 * nv)])
    eq_rat("fixed-seed min beta", f["min_beta"], betas2[0])
    eq_rat("fixed-seed max beta", f["max_beta"], betas2[-1])
    q25 = [q for q in f["quantiles"] if q["q"] == "0.25"][0]
    q50 = [q for q in f["quantiles"] if q["q"] == "0.5"][0]
    q75 = [q for q in f["quantiles"] if q["q"] == "0.75"][0]
    check((q25["index"], F(q25["beta"]["fraction"])) == (2304, F(37, 34)), "literal q25 beta 37/34 at index 2304")
    check((q50["index"], F(q50["beta"]["fraction"]), F(q50["alpha"]["fraction"])) ==
          (4609, F(35, 23), F(9, 2300)), "literal median")
    check((q75["index"], F(q75["beta"]["fraction"])) == (6914, F(3)), "literal q75 beta 3 at index 6914")
    check(f["ci_beta"]["low"]["fraction"] == "31/32" and f["ci_beta"]["high"]["fraction"] == "37/11",
          "seeded CI beta bounds coincide with the enumerated case (finite support)")
    # geometry of the block layout
    for g in d["geometry"]:
        nb = -(-g["n_observations"] // L)
        check(g["n_blocks"] == nb, f"geometry n={g['n_observations']}: blocks {g['n_blocks']} != {nb}")
        check(g["last_block_obs"] == g["n_observations"] - L * (nb - 1), "geometry last block size")


# ------------------------------------------------------------------ portfolio conventions
def verify_05(d, d00, raw):
    legs = d00["legs_case"]
    hi = [rat(v) for v in legs["R_high"]]
    lo = [rat(v) for v in legs["R_low"]]
    econ = [h - l for h, l in zip(hi, lo)]
    fund = [e / 2 for e in econ]
    conv = d["conventions"]
    checks = {"ECONOMIC_FACTOR_SPREAD": (econ, 2), "FUNDED_RESEARCH_PORTFOLIO": (fund, 1)}
    for name, (vals, gross) in checks.items():
        c = conv[name]
        check(c["label"] == name and c["gross_exposure"] == gross, f"{name}: label/gross")
        check([rat(v) for v in c["returns"]] == vals, f"{name}: returns")
        mean = sum(vals) / 3
        eq_rat(f"{name} mean", c["mean"], mean)
        a = agg(vals, vals)
        var = F(a["xx"], 3 * 2)
        eq_value(f"{name} sd", c["sd_sample_n_minus_1"], var)
        eq_value(f"{name} ratio", c["return_to_volatility_ratio"]["value"], mean * mean / var)
        eq_rat(f"{name} cumulative", c["cumulative_arithmetic_sum"], sum(vals))
    eq_rat("economic mean literal", conv["ECONOMIC_FACTOR_SPREAD"]["mean"], F(1, 50))
    eq_rat("funded mean literal", conv["FUNDED_RESEARCH_PORTFOLIO"]["mean"], F(1, 100))
    eq_value("economic ratio literal", conv["ECONOMIC_FACTOR_SPREAD"]["return_to_volatility_ratio"]["value"], F(4, 21))
    dcon = d["denominator_consistency"]
    check(dcon["ratio_equal_under_leverage"] is True, "ratio invariant under funding")
    check(conv["ECONOMIC_FACTOR_SPREAD"]["return_to_volatility_ratio"]["value"]["exact_square"] ==
          conv["FUNDED_RESEARCH_PORTFOLIO"]["return_to_volatility_ratio"]["value"]["exact_square"] == "4/21",
          "both ratios squared are 4/21")
    var_e = F(agg(econ, econ)["xx"], 3 * 2)
    mut_sq = F(conv["FUNDED_RESEARCH_PORTFOLIO"]["mean"]["fraction"]) ** 2 / var_e
    eq_value("mutation funded_mean/economic_sd", dcon["funded_mean_over_economic_sd_mutation"], mut_sq)
    eq_value("mutation literal", dcon["funded_mean_over_economic_sd_mutation"], F(1, 21))
    diff = d["convention_difference_case"]
    check(diff["monthly_levels_differ"] is True, "levels differ")
    eq_rat("difference case economic", diff["economic_return"], econ[0])
    eq_rat("difference case funded", diff["funded_return"], fund[0])
    check(econ[0] != fund[0], "the two conventions give different numbers")


# ------------------------------------------------------------------ constituents
def verify_06(d, d00, raw):
    cases = d["cases"]
    check(len(cases) == 7, "7 constituent months")
    by_month = {c["month"]: c for c in cases}
    for c in cases:
        cs = c["candidate"]
        bs = c["benchmark"]
        if bs is None:
            check(c["status"] == "not_computable" and c["code"] == "CONSTITUENT_OVERLAP_NOT_COMPUTABLE_MISSING_SIDE",
                  f"{c['month']}: missing side not computable")
            continue
        A, B = set(cs), set(bs)
        if not A and not B:
            check(c["status"] == "not_computable" and c["code"] == "CONSTITUENT_OVERLAP_NOT_COMPUTABLE_EMPTY_BOTH_SIDES",
                  f"{c['month']}: empty both sides not computable")
            continue
        inter, union = len(A & B), len(A | B)
        eq_rat(f"{c['month']} jaccard", c["jaccard"], F(inter, union))
        check(c["intersection"] == inter and c["union"] == union, f"{c['month']}: set sizes")
        check(c["status"] == "computed", f"{c['month']}: status")
    eq_rat("2024-01 jaccard literal", by_month["2024-01"]["jaccard"], F(1, 2))
    eq_rat("2024-02 jaccard literal", by_month["2024-02"]["jaccard"], F(0))
    eq_rat("2024-03 jaccard literal", by_month["2024-03"]["jaccard"], F(1))
    eq_rat("2024-05 jaccard literal", by_month["2024-05"]["jaccard"], F(0))
    check(by_month["2024-02"]["status"] == "computed"
          and by_month["2024-04"]["status"] == "not_computable", "0 and not-computable are distinguished")
    for m, sets in d00["constituents_case"]["months"].items():
        check(by_month[m]["candidate"] == sets["candidate"] and by_month[m]["benchmark"] == sets["benchmark"],
              f"{m}: sets echoed from inputs")


# ------------------------------------------------------------------ units
def verify_07(d, d00, raw):
    uc = d00["unit_case"]
    pct = [rat(v) for v in uc["percent_form"]["values"]]
    conv = [p / 100 for p in pct]
    check([rat(v) for v in d["converted_decimal"]["values"]] == conv, "percent converted once")
    check([rat(v) for v in d["decimal_twin"]["values"]] == conv, "twin series")
    check(d["converted_decimal"]["conversions_applied"] == 1, "conversions_applied = 1")
    check(conv == [F(1, 40), F(-1, 100), F(1, 200), F(1, 100), F(1, 800)], "literal converted series")
    bench = [rat(v) for v in uc["benchmark"]["values"]]
    m1 = metrics_ind(bench, conv)
    m2 = metrics_ind(bench, [v / 10000 for v in pct])
    mp = d["metrics_from_percent_input"]
    eq_rat("units mean_ratio", mp["mean_ratio"], m1["mean_ratio"])
    eq_rat("units beta", mp["beta"], m1["beta"])
    check(m1["mean_ratio"] == F(25, 24) and m1["beta"] == F(25, 104), "literal 25/24 and 25/104")
    check(d["single_conversion_proof"]["metrics_equal"] is True, "single conversion proof")
    dbl = d["double_conversion_mutation"]["metrics"]
    check(F(dbl["beta"]["fraction"]) == m2["beta"] == F(1, 416), "double-converted beta 1/416")
    check(dbl["mean_candidate"] != mp["mean_candidate"], "double conversion yields a different mean")
    check(d["double_conversion_mutation"]["differs_from_single_conversion"] is True, "mutation detectable")


# ------------------------------------------------------------------ main
FILES = ["00_inputs.yaml", "01_alignment.yaml", "02_metrics.yaml", "03_rolling.yaml", "04_bootstrap.yaml",
         "05_portfolio_conventions.yaml", "06_constituents.yaml", "07_units.yaml"]
VERIFIERS = {"00_inputs.yaml": verify_00, "01_alignment.yaml": verify_01, "02_metrics.yaml": verify_02,
             "03_rolling.yaml": verify_03, "04_bootstrap.yaml": verify_04,
             "05_portfolio_conventions.yaml": verify_05, "06_constituents.yaml": verify_06,
             "07_units.yaml": verify_07}


def main():
    global CURRENT
    docs = {}
    for name in FILES:
        docs[name] = load(name)
    d00 = docs["00_inputs.yaml"]
    for name in FILES:
        CURRENT = name
        fn = VERIFIERS[name]
        if name == "00_inputs.yaml":
            fn(docs[name], docs[name], docs)
        else:
            fn(docs[name], d00, docs)
        walk(docs[name], False, "", name)
        check(docs[name]["schema_version"] == 1, f"{name}: schema_version")
        check(docs[name]["fixture"] == "wp12/" + name[:-5], f"{name}: fixture name")
        check("conditional_on" in docs[name] and docs[name]["conditional_on"], f"{name}: conditional_on")
        n = COUNTS.get(name, 0)
        bad = sum(1 for f, _ in FAILURES if f == name)
        print(f"{name}: {'AGREE' if bad == 0 else 'FAIL'} (checks: {n})")
    print(f"checks run: {CHECKS}")
    if FAILURES:
        print(f"FAILURES: {len(FAILURES)}")
        for f, m in FAILURES[:80]:
            print("  -", f, "|", m)
        return 1
    print("ALL WP12 ORACLE CHECKS AGREE")
    return 0


if __name__ == "__main__":
    sys.exit(main())

