#!/usr/bin/env python3
"""Independent self-check of the C4 hand fixtures (stdlib + PyYAML + fractions/decimal only).

It re-derives, from the fixture INPUTS and the rules of tests/fixtures/hand/c4/SCHEMA.md, everything
the fixtures claim.  It imports no project code and reads no production module:

* its own normal CDF (math.erf based) and its own inverse (bisection to 1e-15), so PSR/DSR values are
  re-derived from s, T, g3, g4, s0 / sd, N, gamma rather than read back;
* an exhaustive enumeration of all 70 PBO half-splits on the fixture matrices, with the conservative
  average-rank tie rule and its optimistic mutation reference;
* the 15-split CPCV table rebuilt from the calendar (group ranges, maximal test segments, purge rows,
  embargo rows, removed rows, training counts) plus the five paths and the path-metric reporting;
* the full 49-resample moving-block bootstrap enumeration (n = 13, L = 7) for the multiplicity table,
  the null-centered p-value, the percentile CI, and the synchronized 2-series 16-resample table;
* the binomial bounds re-solved from scratch by 50-digit bisection on their reduced polynomials;
* the Holm step-down and adjusted p-values on the primary-test family.

Exit code 0 only if everything agrees.  Usage: python3 verify_oracle.py [fixture_dir]
"""
from __future__ import annotations

import datetime as dt
import decimal
import itertools
import math
import os
import re
import sys
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
FAILURES: list[str] = []
CHECKS = 0
CTX = decimal.Context(prec=50, rounding=ROUND_HALF_EVEN)
ZERO = F(0)


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def R(v):
    """Exact value from a YAML scalar (integral string, fraction string, decimal string or int)."""
    return F(str(v))


def Phi(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def PhiInv(p: float) -> float:
    lo, hi = -12.0, 12.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if Phi(mid) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def dec_eq(stored, actual, tol=1e-12, rel=1e-9):
    s = Decimal(str(stored))
    a = Decimal(str(actual))
    d = abs(s - a)
    return d <= Decimal(str(tol)) or (s != 0 and d <= Decimal(str(rel)) * abs(s))


def as_list(s):
    return [int(x) for x in re.findall(r"\d+", str(s))]


def starts_list(s):
    return [(int(a), int(b)) for a, b in re.findall(r"\((\d+),\s*(\d+)\)", str(s))]


def no_nan(node, where):
    if isinstance(node, float):
        check(not math.isnan(node), f"{where}: NaN value present")
    elif isinstance(node, dict):
        for k, v in node.items():
            no_nan(v, f"{where}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            no_nan(v, f"{where}[{i}]")


# --------------------------------------------------------------------------------------------------
# file 01 — PSR / DSR
# --------------------------------------------------------------------------------------------------
def file_01():
    d = load("01_psr_dsr.yaml")
    ft = d["formula_transcription"]
    check("PSR(s0) = Phi( (s - s0) * sqrt(T - 1) / sqrt(1 - g3*s + (g4 - 1)*s*s/4) )"
          == ft["psr"], "01: PSR formula transcribed literally")
    check("s0 = sd(trial Sharpes) * [ (1 - gamma)*PhiInv(1 - 1/N) + gamma*PhiInv(1 - 1/(N*e)) ]"
          == ft["dsr_reference"], "01: DSR reference transcribed literally")
    check(ft["gamma"] == "0.5772156649", "01: gamma literal")
    check("N > 1" in ft["constraints"], "01: N > 1 constraint present")

    cases = {c["id"]: c for c in d["cases"]}

    def D_of(s, g3, g4):
        return 1 - g3 * s + (g4 - 1) * s * s / 4

    c = cases["psr_seed_facts_table"]
    s, T, g3, g4, s0 = (R(c["inputs"][k]) for k in ("s", "T", "g3", "g4", "s0"))
    D = D_of(s, g3, g4)
    check(D == R("201/200") and R(c["intermediates"][0]["value"]) == D, "01: seed D = 201/200")
    z = float(s - s0) * math.sqrt(float(T - 1)) / math.sqrt(float(D))
    check(dec_eq(c["intermediates"][3]["value"]["decimal"], z), "01: seed z decimal")
    val = Phi(z)
    exp = c["expected"]
    check(dec_eq(exp["value"]["decimal"], val), "01: PSR(0) seed value")
    check(f"{val:.10f}" == exp["digits_reported"], "01: PSR(0) digits_reported")
    check(exp["digits_reported"] == exp["facts_table_value"], "01: facts-table value quoted")

    c = cases["dsr_reference_seed_facts_table"]
    sd, N, gamma = R(c["inputs"]["sd_trial_sharpes"]), R(c["inputs"]["N"]), float(c["inputs"]["gamma"])
    z1 = PhiInv(1.0 - 1.0 / float(N))
    z2 = PhiInv(1.0 - 1.0 / (float(N) * math.e))
    br = (1.0 - gamma) * z1 + gamma * z2
    s0v = float(sd) * br
    check(dec_eq(c["intermediates"][1]["value"]["decimal"], z1), "01: DSR z1")
    check(dec_eq(c["intermediates"][3]["value"]["decimal"], z2), "01: DSR z2")
    exp = c["expected"]
    check(dec_eq(exp["value"]["decimal"], s0v), "01: DSR s0 seed value")
    check(f"{s0v:.10f}" == exp["digits_reported"], "01: DSR s0 digits_reported")
    check(exp["digits_reported"] == exp["facts_table_value"], "01: DSR facts-table value quoted")

    c = cases["dsr_value_seed_trial"]
    s, T, g3, g4 = (R(c["inputs"][k]) for k in ("s", "T", "g3", "g4"))
    s0d = Decimal(c["intermediates"][0]["value"]["decimal"])
    D = D_of(s, g3, g4)
    z = (float(s) - float(s0d)) * math.sqrt(float(T - 1)) / math.sqrt(float(D))
    check(dec_eq(c["expected"]["value"]["decimal"], Phi(z), tol=1e-18, rel=1e-6),
          "01: DSR value seed trial")

    c = cases["non_normal_case"]
    s, T, g3, g4, s0 = (R(c["inputs"][k]) for k in ("s", "T", "g3", "g4", "s0"))
    D = D_of(s, g3, g4)
    check(D == R("17515/16000"), "01: non-normal D exact")
    z = float(s - s0) * math.sqrt(float(T - 1)) / math.sqrt(float(D))
    check(dec_eq(c["intermediates"][2]["value"]["decimal"], z), "01: non-normal z")
    check(dec_eq(c["expected"]["value"]["decimal"], Phi(z)), "01: non-normal PSR(1/5)")

    c = cases["non_normal_case_reference_zero"]
    check(dec_eq(c["expected"]["value"]["decimal"],
                 Phi(float(s) * math.sqrt(float(T - 1)) / math.sqrt(float(D)))),
          "01: non-normal PSR(0)")

    c = cases["single_trial_declared_benchmark"]
    s, T, g3, g4, s0 = (R(c["inputs"][k]) for k in ("s", "T", "g3", "g4", "s0_declared_benchmark"))
    z = float(s - s0) * math.sqrt(float(T - 1)) / math.sqrt(float(D_of(s, g3, g4)))
    check(dec_eq(c["intermediates"][1]["value"]["decimal"], z), "01: declared-benchmark z")
    check(dec_eq(c["expected"]["value"]["decimal"], Phi(z)), "01: declared-benchmark PSR")

    c = cases["too_few_observations_boundary_defined"]
    s, T, g3, g4 = (R(c["inputs"][k]) for k in ("s", "T", "g3", "g4"))
    z = float(s) * math.sqrt(float(T - 1)) / math.sqrt(float(D_of(s, g3, g4)))
    check(dec_eq(c["expected"]["value"]["decimal"], Phi(z)), "01: T=4 boundary defined row")

    sens = d["dsr_sensitivity"]
    for row in sens["rows"]:
        N = R(row["N"])
        z1 = PhiInv(1.0 - 1.0 / float(N))
        z2 = PhiInv(1.0 - 1.0 / (float(N) * math.e))
        s0v = 0.2 * (1.0 - gamma) * z1 + 0.2 * gamma * z2
        if N == 2:
            check(abs(z1) < 1e-12, "01: N=2 z1 = 0 exactly")
        check(dec_eq(row["z1"]["decimal"], z1, tol=1e-9), f"01: sensitivity z1 N={N}")
        check(dec_eq(row["z2"]["decimal"], z2, tol=1e-9), f"01: sensitivity z2 N={N}")
        check(dec_eq(row["s0"]["decimal"], s0v, tol=1e-9), f"01: sensitivity s0 N={N}")
    check(len(sens["rows"]) == 4, "01: four DSR sensitivity rows")

    closed = d["refusal_reasons"]["closed_list"]
    seen = []
    for row in d["refusals"]:
        exp = row["expected"]
        check(exp["value"] is None, f"01: refusal {row['id']} value is null")
        check(exp["reason"] in closed, f"01: refusal {row['id']} reason in closed list")
        check(bool(row.get("derivation")), f"01: refusal {row['id']} has a derivation")
        seen.append(exp["reason"])
    check("zero_variance" in seen and "too_few_observations" in seen and "unstable_moments" in seen
          and "invalid_denominator" in seen, "01: the four [G p.23] categories all appear")

    rr = {r["id"]: r for r in d["refusals"]}
    inp = rr["invalid_denominator_negative"]["inputs"]
    Dneg = D_of(R(inp["s"]), R(inp["g3"]), R(inp["g4"]))
    check(Dneg == R("-7/8") and Dneg < 0, "01: invalid_denominator_negative D = -7/8 < 0")
    inp = rr["invalid_denominator_zero"]["inputs"]
    Dz = D_of(R(inp["s"]), R(inp["g3"]), R(inp["g4"]))
    check(Dz == 0, "01: invalid_denominator_zero D = 0")
    inp = rr["unstable_moments_impossible_kurtosis"]["inputs"]
    check(R(inp["g4"]) < 1, "01: unstable_moments g4 < 1")
    check(R(rr["too_few_observations_T1"]["inputs"]["T"]) < 2, "01: T=1 below the boundary")
    check(R(rr["too_few_observations_T3"]["inputs"]["T"]) < 4, "01: T=3 below the boundary")
    check(R(rr["dsr_requires_n_gt_1"]["inputs"]["N"]) <= 1, "01: N=1 refused")
    check(R(rr["zero_variance_family_dispersion"]["inputs"]["sd_trial_sharpes"]) == 0,
          "01: sd=0 family refused")
    no_nan(d, "01")


# --------------------------------------------------------------------------------------------------
# file 02 — PBO
# --------------------------------------------------------------------------------------------------
def file_02():
    d = load("02_pbo.yaml")
    case = d["cases"][0]
    names = list(case["matrix"]["candidates"])
    pat = {n: [R(v) for v in case["matrix"]["candidates"][n]] for n in names}
    check(len(case["matrix"]["blocks"]) == 8, "02: 8 blocks")
    splits = list(itertools.combinations(range(8), 4))
    check(len(splits) == 70, "02: C(8,4) = 70 half-splits")
    over = 0
    signatures: dict[tuple, int] = {}
    detail = {}
    for H in splits:
        Hset = set(H)
        comp = [b for b in range(8) if b not in Hset]
        iss = {n: sum(pat[n][b] for b in H) for n in names}
        oos = {n: sum(pat[n][b] for b in comp) for n in names}
        m = max(iss.values())
        best = sorted(n for n in names if iss[n] == m)[0]
        nb = sum(1 for n in names if oos[n] > oos[best])
        t = sum(1 for n in names if oos[n] == oos[best])
        rank = F(nb) + F(t + 1, 2)
        omega = rank / (len(names) + 1)
        event = omega >= F(1, 2)
        over += 1 if event else 0
        sig = (tuple(sorted(iss.values())), t)
        signatures[sig] = signatures.get(sig, 0) + 1
        detail[tuple(sorted(H))] = (best, nb, t, rank, omega, event)
    exp = case["expected"]
    check(R(exp["half_splits"]) == 70, "02: expected half_splits")
    check(R(exp["overfit_events"]) == over, "02: overfit event count")
    check(R(exp["pbo"]) == F(over, 70), "02: PBO value")
    check(over == 70 and F(over, 70) == 1, "02: PBO of the overfitting matrix is exactly 1")

    for ex in case["exemplar_splits"]:
        key = tuple(sorted(int(re.sub(r"\D", "", b)) - 1 for b in ex["is_blocks"]))
        best, nb, t, rank, omega, event = detail[key]
        check(best == ex["selected"], f"02: exemplar {ex['is_blocks']} selected")
        check(R(ex["n_strictly_better"]) == nb, f"02: exemplar {ex['is_blocks']} n_better")
        check(R(ex["tie_group_size"]) == t, f"02: exemplar {ex['is_blocks']} tie size")
        check(R(ex["rank"]) == rank, f"02: exemplar {ex['is_blocks']} rank")
        check(R(ex["omega"]) == omega, f"02: exemplar {ex['is_blocks']} omega")
        check(bool(ex["overfit"]) == event, f"02: exemplar {ex['is_blocks']} overfit flag")
        for name in names:
            check(R(ex["is_values"][name]) == sum(pat[name][b] for b in key),
                  f"02: exemplar {ex['is_blocks']} IS value {name}")
            comp = [b for b in range(8) if b not in set(key)]
            check(R(ex["oos_values"][name]) == sum(pat[name][b] for b in comp),
                  f"02: exemplar {ex['is_blocks']} OOS value {name}")

    tab = case["signature_table"]
    check(len(tab["rows"]) == 12, "02: 12 signature rows")
    count_sum = 0
    for row in tab["rows"]:
        sig = (tuple(int(x) for x in re.findall(r"-?\d+", row["is_sums_sorted"])),
               int(row["tie_group_size_at_max"]))
        n = signatures.get((sig[0], sig[1]), 0)
        check(n == int(row["split_count"]), f"02: signature {row['is_sums_sorted']} count")
        count_sum += n
        nb = int(row["n_strictly_better"])
        rank = F(nb) + F(sig[1] + 1, 2)
        check(R(row["rank"]) == rank, f"02: signature {row['is_sums_sorted']} rank")
        check(R(row["omega"]) == rank / 5, f"02: signature {row['is_sums_sorted']} omega")
        check(R(row["overfit_count"]) == int(row["split_count"]),
              f"02: signature {row['is_sums_sorted']} overfit count")
    check(count_sum == 70, "02: signature counts sum to 70")

    mut = case["mutation_reference"]
    opt_over = 0
    for H in splits:
        Hset = set(H)
        comp = [b for b in range(8) if b not in Hset]
        iss = {n: sum(pat[n][b] for b in H) for n in names}
        oos = {n: sum(pat[n][b] for b in comp) for n in names}
        m = max(iss.values())
        best = sorted(n for n in names if iss[n] == m)[0]
        nb = sum(1 for n in names if oos[n] > oos[best])
        omega = F(nb + 1) / 5
        opt_over += 1 if omega >= F(1, 2) else 0
    check(R(mut["pbo"]) == F(opt_over, 70), "02: optimistic mutation reference count")
    check(opt_over == 53, "02: mutation reference = 53/70")

    clean = d["cases"][1]
    p2 = {n: [R(v) for v in clean["matrix"]["candidates"][n]] for n in clean["matrix"]["candidates"]}
    c_over = 0
    for H in splits:
        Hset = set(H)
        comp = [b for b in range(8) if b not in Hset]
        iss = {n: sum(p2[n][b] for b in H) for n in names}
        oos = {n: sum(p2[n][b] for b in comp) for n in names}
        m = max(iss.values())
        best = sorted(n for n in names if iss[n] == m)[0]
        nb = sum(1 for n in names if oos[n] > oos[best])
        t = sum(1 for n in names if oos[n] == oos[best])
        omega = (F(nb) + F(t + 1, 2)) / 5
        c_over += 1 if omega >= F(1, 2) else 0
    check(c_over == 0, "02: clean family overfit count 0")
    check(R(clean["expected"]["pbo"]) == 0, "02: clean family PBO = 0")

    for row in d["unavailable"]:
        check(row["expected"]["value"] is None, f"02: unavailable {row['id']} is null")
        check(bool(row["expected"]["reason"]), f"02: unavailable {row['id']} has a reason")

    exp_rule = d["rules"][0]
    check(R(exp_rule["example"]["block_span_days"]) < R("90"), "02: 60 < 90 expansion rule")
    check(exp_rule["example"]["decision"].startswith("stay"), "02: expansion refused")
    no_nan(d, "02")


# --------------------------------------------------------------------------------------------------
# file 03 — CPCV
# --------------------------------------------------------------------------------------------------
def is_business_day(date: dt.date) -> bool:
    return date.weekday() < 5


def file_03():
    d = load("03_cpcv.yaml")
    cal = d["calendar"]
    check(R(d["layout"]["groups"]) == 6 and R(d["layout"]["test_groups_per_split"]) == 2,
          "03: 6 groups, 2 test")
    check(str(d["layout"]["splits"]).endswith("= 15") and str(d["layout"]["paths"]).endswith("= 5"),
          "03: 15 splits, 5 paths")
    groups = {}
    all_dates = []
    for g in cal["groups"]:
        lo, hi = (int(x) for x in g["rows"].split("-"))
        groups[g["group"]] = (lo, hi)
        check(len(g["dates"]) == hi - lo + 1, f"03: {g['group']} row count matches dates")
        for s in g["dates"]:
            date = dt.date.fromisoformat(s)
            check(is_business_day(date), f"03: {s} is a business day")
            all_dates.append(date)
    check(all_dates == sorted(all_dates) and len(all_dates) == 36, "03: 36 sorted calendar dates")
    steps = [(all_dates[i + 1] - all_dates[i]).days for i in range(35)]
    check(all(s in (1, 3) for s in steps), "03: consecutive business days")

    def rows_of(g):
        lo, hi = groups[g]
        return set(range(lo, hi + 1))

    emb = math.ceil(0.01 * 6)
    check(max(1, emb) == 1, "03: embargo = max(1, ceil(0.01*6)) = 1 day")

    rows = d["splits"]["rows"]
    check(len(rows) == 15, "03: 15 split rows")
    seen_pairs = set()
    for row in rows:
        gi, gj = row["test_groups"]
        seen_pairs.add((gi, gj))
        test = rows_of(gi) | rows_of(gj)
        test_rs = [r for r in row["test_rows"].split(",")]
        lo_hi = [tuple(int(x) for x in s.split("-")) for s in test_rs]
        got_test = set()
        for lo, hi in lo_hi:
            got_test |= set(range(lo, hi + 1))
        check(got_test == test, f"03: {row['id']} test rows")
        segs = []
        r = 1
        while r <= 36:
            if r in test:
                a = r
                while r in test:
                    r += 1
                segs.append((a, r - 1))
            else:
                r += 1
        check(segs == [tuple(int(x) for x in s.split("-")) for s in row["segments"]],
              f"03: {row['id']} maximal segments")
        purge = [a - 1 for a, _ in segs if a - 1 >= 1 and (a - 1) not in test]
        embargo = [b + 1 for _, b in segs if b + 1 <= 36 and (b + 1) not in test]
        removed = sorted(set(purge) | set(embargo))
        check(as_list(row["purge_rows"]) == sorted(purge), f"03: {row['id']} purge rows")
        check(as_list(row["embargo_rows"]) == sorted(embargo), f"03: {row['id']} embargo rows")
        check(as_list(row["removed_rows"]) == removed, f"03: {row['id']} removed rows")
        check(int(row["training_rows"]) == 36 - len(test) - len(removed),
              f"03: {row['id']} training rows")
    check(seen_pairs == {(f"G{i}", f"G{j}") for i in range(1, 7) for j in range(i + 1, 7)},
          "03: exactly the 15 group pairs")

    paths = d["paths"]["members"]
    all_groups = {f"G{i}" for i in range(1, 7)}
    split_ids = {row["id"]: (row["test_groups"][0], row["test_groups"][1]) for row in rows}
    pair_to_id = {tuple(v): k for k, v in split_ids.items()}
    covered = set()
    for p in paths:
        used = []
        for sid in p["splits"]:
            used.extend(split_ids[sid])
            covered.add(sid)
        check(sorted(used) == sorted(all_groups), f"03: {p['path']} tests every group once")
    check(covered == set(split_ids), "03: every split in exactly one path")
    check(len(pair_to_id) == 15, "03: 15 split ids resolvable")

    metrics = sorted(R(p["path_metric"]) for p in paths)
    n = len(metrics)
    q25 = metrics[math.floor(0.25 * n)]
    med = metrics[n // 2]
    q75 = metrics[math.floor(0.75 * n)]
    exp = d["paths"]["expected"]
    check([str(m) for m in metrics] == [str(R(v)) for v in exp["sorted_metrics"]],
          "03: sorted path metrics")
    check(R(exp["median"]) == med, "03: median")
    check(R(exp["q25"]) == q25, "03: q25")
    check(R(exp["q75"]) == q75, "03: q75")
    check(R(exp["dispersion_iqr"]) == q75 - q25, "03: IQR")
    check(R(exp["worst"]) == min(metrics), "03: worst")
    no_nan(d, "03")


# --------------------------------------------------------------------------------------------------
# file 04 — block bootstrap
# --------------------------------------------------------------------------------------------------
N13, L7, K7 = 13, 7, 7


def resample_13(x, s1, s2):
    seq = (x[s1:s1 + L7] + x[s2:s2 + L7])[:N13]
    return sum(seq) / N13


def file_04():
    d = load("04_bootstrap.yaml")
    fp = d["frozen_parameters"]
    check([int(v) for v in fp["block_lengths_days"]] == [7, 14, 30], "04: block lengths 7/14/30")
    check(int(fp["diagnostic_repetitions"]) == 1000, "04: diagnostic 1000")
    check(int(fp["finalist_repetitions"]) == 10000, "04: finalist 10000")
    check(fp["seed_logged"] is True, "04: seed logged")
    sem = d["algorithm_semantics"]
    check("randrange" in sem["moving_block"], "04: randrange(K) semantics present")
    check("EVERY column" in sem["synchronization"], "04: synchronized columns semantics present")

    case = d["enumerated_case"]
    x = [R(v) for v in case["series"]["values"]]
    check(len(x) == N13, "04: 13 rows")
    mu = sum(x) / N13
    check(mu == R(case["series"]["observed_mean"]), "04: observed mean 21/13")
    # the two stored block-sum tables are pinned against the rule, not only against the multiplicity
    # table (the second block is truncated to 6 rows: X[s]..X[s+5]; ES-10's stored form was shifted
    # by one start row for s1..s4)
    for s in range(K7):
        check(R(case["block_sums"]["values"]["s%d" % s]) == sum(x[s:s + L7]),
              f"04: block sum s{s}")
        check(R(case["truncated_second_block_sums"]["values"]["s%d" % s]) == sum(x[s:s + 6]),
              f"04: truncated second-block sum s{s}")
    means = [resample_13(x, s1, s2) for s1 in range(K7) for s2 in range(K7)]
    check(len(means) == 49, "04: 49 resamples")
    by_val: dict[F, list] = {}
    for s1 in range(K7):
        for s2 in range(K7):
            by_val.setdefault(resample_13(x, s1, s2), []).append((s1, s2))
    tab = case["resample_mean_multiplicity_table"]
    total = 0
    for row in tab["rows"]:
        v = R(row["value"])
        got = by_val.get(v, [])
        check(len(got) == int(row["count"]), f"04: multiplicity count for {row['value']}")
        check(sorted(got) == sorted(starts_list(str(row["starts"]))),
              f"04: multiplicity starts for {row['value']}")
        total += int(row["count"])
    check(total == 49, "04: multiplicity counts sum to 49")
    E = sum(m * len(p) for m, p in by_val.items()) / 49
    var = sum((m - E) ** 2 * len(p) for m, p in by_val.items()) / 49
    check(R(case["distribution"]["expectation"]) == E and E == F(165, 91), "04: E = 165/91")
    check(R(case["distribution"]["variance"]) == var and var == F(3204, 8281), "04: var = 3204/8281")
    check(dec_eq(case["distribution"]["sd"]["decimal"], math.sqrt(float(var))), "04: sd decimal")

    ht = case["hypothesis_test_case"]
    zc = [v - mu for v in x]
    for s in range(K7):
        check(R(ht["centered_truncated_sums"]["values"]["s%d" % s]) == sum(zc[s:s + 6]),
              f"04: centered truncated sum s{s}")
    zmeans = [resample_13(zc, s1, s2) for s1 in range(K7) for s2 in range(K7)]
    cnt = sum(1 for m in zmeans if m >= mu)
    check(R(ht["count_ge_observed"]) == cnt and cnt == 0, "04: centered count = 0")
    check(max(zmeans) == R(ht["max_resample_mean"]) and max(zmeans) < mu, "04: max centered mean")
    p = F(1 + cnt, 50)
    check(R(ht["p_value"]) == p and p == F(1, 50), "04: p = 1/50")
    check(R(ht["p_value_decimal"]) == p, "04: p decimal 0.02")

    ci = case["confidence_interval_case"]
    ms = sorted(means)
    check("floor(0.025 * 49)" in ci["lower_index"] and "floor(0.975 * 49)" in ci["upper_index"],
          "04: index rule documented")
    check(math.floor(0.025 * 49) == 1 and math.floor(0.975 * 49) == 47, "04: index arithmetic")
    check(R(ci["lower"]) == ms[1], "04: CI lower = 9/13 (index 1)")
    check(R(ci["upper"]) == ms[47], "04: CI upper = 39/13 (index 47)")
    check(dec_eq(ci["lower_decimal"], float(ms[1])), "04: CI lower decimal")
    sd_s = math.sqrt(float(F(63, 26)))
    check(dec_eq(ci["analytic_reference"]["sample_sd"]["decimal"], sd_s), "04: sample sd decimal")
    hw = 1.96 * sd_s / math.sqrt(13)
    lo = float(mu) - hw
    hi = float(mu) + hw
    check(R(ci["analytic_reference"]["sample_sd_exact_square"]) == F(63, 26),
          "04: sample sd exact square")
    check(dec_eq(ci["analytic_reference"]["clt_interval"][0], lo, tol=1e-9), "04: CLT lower")
    check(dec_eq(ci["analytic_reference"]["clt_interval"][1], hi, tol=1e-9), "04: CLT upper")
    band = ci["analytic_reference"]["acceptance_band"]
    check(R(band["block_ci_width"]) == ms[47] - ms[1], "04: block CI width")
    check(dec_eq(band["clt_width"], 2 * hw, tol=1e-9), "04: CLT width")
    check(dec_eq(band["ratio"], float((ms[47] - ms[1]) / F(str(2 * hw))), tol=1e-6), "04: width ratio")
    check(ms[1] <= lo and hi <= ms[47], "04: block CI contains the iid CLT interval")

    for row in d["mc_standard_error"]["rows"]:
        pv = float(R(row["p"]))
        B = int(row["B"])
        se = math.sqrt(pv * (1 - pv) / B)
        check(dec_eq(row["mc_se"]["decimal"], se, tol=1e-9), f"04: MC SE p={row['p']} B={row['B']}")
    se01 = math.sqrt(0.01 * 0.99 / 10000)
    check(round(se01, 3) == 0.001, "04: MC SE at p=0.01, B=10000 is about 0.001 (G p.20)")

    sync = d["synchronized_matrix_case"]
    A = [R(v) for v in sync["columns"]["A"]]
    Bc = [R(v) for v in sync["columns"]["B"]]
    check(len(A) == 6 and len(Bc) == 6, "04: 6 rows per column")
    for row in sync["block_table"]["rows"]:
        s = int(row["start"])
        check([str(v) for v in row["rows"]] == [f"r{s}", f"r{s+1}", f"r{s+2}"],
              f"04: block start {s} rows")
    check(len(sync["resample_table"]["rows"]) == 16, "04: 16 synchronized resamples")
    for row in sync["resample_table"]["rows"]:
        s1, s2 = row["starts"]
        idx = ([s1, s1 + 1, s1 + 2] + [s2, s2 + 1, s2 + 2])[:6]
        check([str(v) for v in row["rows"]] == [f"r{i}" for i in idx], f"04: rows for starts {s1},{s2}")
        mA = sum(A[i] for i in idx) / 6
        mB = sum(Bc[i] for i in idx) / 6
        check(R(row["mean_A"]) == mA, f"04: mean_A for starts {s1},{s2}")
        check(R(row["mean_B"]) == mB, f"04: mean_B for starts {s1},{s2}")
    check(R(sync["columns"]["B"][0]) == 10 * R(sync["columns"]["A"][0]), "04: B = 10*A column")
    check(len(d["ambiguity_notes"]) == 2, "04: two ambiguity notes recorded")
    no_nan(d, "04")


# --------------------------------------------------------------------------------------------------
# file 05 — binomial bound
# --------------------------------------------------------------------------------------------------
def P_le(k, n, p: Decimal) -> Decimal:
    q = 1 - p
    return sum(Decimal(math.comb(n, i)) * p ** i * q ** (n - i) for i in range(k + 1))


def solve_bound(k, n, lo=Decimal("0.0"), hi=Decimal("0.5")):
    with decimal.localcontext(CTX):
        for _ in range(220):
            mid = (lo + hi) / 2
            if P_le(k, n, mid) > Decimal("0.05"):
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2


def file_05():
    d = load("05_binomial_bound.yaml")
    with decimal.localcontext(CTX):
        b0 = 1 - Decimal("0.05") ** (Decimal(1) / Decimal(100))
        b400 = 1 - Decimal("0.05") ** (Decimal(1) / Decimal(400))
    rows = {int(r["k"]): r for r in d["rows"]}
    check(set(rows) == {0, 1, 2}, "05: rows for k = 0, 1, 2")
    solves = {0: b0, 1: solve_bound(1, 100), 2: solve_bound(2, 100)}
    for k, row in rows.items():
        check(dec_eq(row["bound"], solves[k]), f"05: bound k={k}")
        pct = (Decimal(row["bound"]) * 100).quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)
        check(str(pct) == row["bound_percent"], f"05: percent k={k}")
        for side in ("lower", "upper"):
            b = row["bracket_check"][side]
            pv = Decimal(b["p"])
            got = P_le(k, 100, pv)
            check(dec_eq(b["P_le"], got, tol=1e-8), f"05: bracket {side} k={k} P_le")
            rel = b["relation"]
            check((">" if got > Decimal("0.05") else "<") == rel[0],
                  f"05: bracket {side} k={k} relation")
        check(abs(P_le(k, 100, Decimal(row["bound"])) - Decimal("0.05")) <= Decimal("1e-12"),
              f"05: bound solves P_le = 0.05 (k={k})")
    poly1 = lambda p: (1 - p) ** 99 * (1 + 99 * p)
    poly2 = lambda p: (1 - p) ** 98 * (1 + 98 * p + 4851 * p * p)
    with decimal.localcontext(CTX):
        check(abs(poly1(Decimal(rows[1]["bound"])) - Decimal("0.05")) <= Decimal("1e-12"),
              "05: k=1 reduced polynomial at the bound")
        check(abs(poly2(Decimal(rows[2]["bound"])) - Decimal("0.05")) <= Decimal("1e-12"),
              "05: k=2 reduced polynomial at the bound")
    cmp_ = d["plan_target_comparison"]
    for k, key in ((0, "k0"), (1, "k1"), (2, "k2")):
        check(rows[k]["bound_percent"] == cmp_["targets"][key] == cmp_["re_derived"][key],
              f"05: plan target {key}")
    check(rows[0]["gate"]["verdict"] == "pass" and rows[1]["gate"]["verdict"] == "pass"
          and rows[2]["gate"]["verdict"] == "fail", "05: gate verdicts")
    pooled = d["pooled_row"]
    check(dec_eq(pooled["bound"], b400), "05: pooled 400 bound")
    pct400 = (b400 * 100).quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)
    check(str(pct400) == pooled["bound_percent"], "05: pooled percent 0.7461")
    no_nan(d, "05")


# --------------------------------------------------------------------------------------------------
# file 06 — primary test
# --------------------------------------------------------------------------------------------------
def file_06():
    d = load("06_primary_test.yaml")
    fam = d["family"]
    x = [R(v) for v in fam["series"]["aaa"]]
    y = [R(v) for v in fam["series"]["bbb"]]
    check(R(fam["m"]) == 2 and fam["candidates"] == ["aaa", "bbb"], "06: family of 2")
    check(sum(x) / 13 == R(fam["observed_means"]["aaa"]) == F(21, 13), "06: aaa mean")
    check(sum(y) / 13 == R(fam["observed_means"]["bbb"]) == 0, "06: bbb mean")

    def count_p(xs):
        m = sum(xs) / len(xs)
        zc = [v - m for v in xs]
        return sum(1 for s1 in range(K7) for s2 in range(K7) if resample_13(zc, s1, s2) >= m)

    rows = {r["candidate"]: r for r in d["p_values"]["rows"]}
    cnt_a = count_p(x)
    check(R(rows["aaa"]["count_ge_observed"]) == cnt_a == 0, "06: aaa count 0")
    check(R(rows["aaa"]["p_value"]) == F(1 + cnt_a, 50) == F(1, 50), "06: aaa p = 1/50")
    cnt_b = count_p(y)
    check(R(rows["bbb"]["count_ge_observed"]) == cnt_b == 28, "06: bbb count 28")
    check(R(rows["bbb"]["p_value"]) == F(1 + cnt_b, 50) == F(29, 50), "06: bbb p = 29/50")

    def ac1(xs):
        m = sum(xs) / len(xs)
        num = sum((xs[i] - m) * (xs[i + 1] - m) for i in range(len(xs) - 1))
        den = sum((v - m) ** 2 for v in xs)
        return num / den

    dep = d["dependence_reporting"]["lag1_autocorrelation"]
    check(R(dep["aaa"]) == ac1(x) == F(419, 546), "06: aaa lag-1 autocorrelation")
    check(R(dep["bbb"]) == ac1(y) == F(-11, 12), "06: bbb lag-1 autocorrelation")

    ts = {r["candidate"]: R(r["t"]) for r in d["t_statistics_context"]["rows"]}
    t_a = float(F(21, 13)) / (math.sqrt(float(F(63, 26))) / math.sqrt(13))
    check(abs(float(ts["aaa"]) - t_a) <= 1e-9, "06: aaa t statistic (context)")
    check(ts["bbb"] == 0, "06: bbb t statistic 0")

    holm = d["holm"]
    alpha = R(holm["alpha"])
    check(alpha == F(1, 20), "06: alpha one-sided 1/20")
    ps = sorted(R(h["p"]) for h in holm["sorted_p_values"])
    check(ps == [F(1, 50), F(29, 50)], "06: sorted p-values")
    steps = holm["step_down"]
    thr1 = alpha / 2
    check(R(steps[0]["threshold"].split("=")[-1].strip()) == thr1, "06: step 1 threshold")
    check(steps[0]["decision"] == "reject" and ps[0] <= thr1, "06: step 1 rejects aaa")
    thr2 = alpha / 1
    check(R(steps[1]["threshold"].split("=")[-1].strip()) == thr2, "06: step 2 threshold")
    check(steps[1]["decision"] == "not_rejected" and ps[1] > thr2, "06: step 2 stops at bbb")
    adj = holm["adjusted_p_values"]
    adj1 = min(F(1), 2 * ps[0])
    adj2 = max(adj1, 1 * ps[1])
    check(R(adj[0]["adjusted"]) == adj1 == F(1, 25), "06: adjusted p aaa")
    check(R(adj[1]["adjusted"]) == adj2 == F(29, 50), "06: adjusted p bbb")
    out = {r["candidate"]: r["primary_test_outcome"] for r in d["outcome"]["rows"]}
    check(out["aaa"] == "rejected" and out["bbb"] == "not_rejected", "06: outcome rows")
    no_nan(d, "06")


def main():
    files = [("01_psr_dsr.yaml", file_01), ("02_pbo.yaml", file_02), ("03_cpcv.yaml", file_03),
             ("04_bootstrap.yaml", file_04), ("05_binomial_bound.yaml", file_05),
             ("06_primary_test.yaml", file_06)]
    for name, fn in files:
        start = CHECKS
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - report and fail
            FAILURES.append(f"{name}: raised {type(exc).__name__}: {exc}")
        status = "AGREE" if not any(f.startswith(name) for f in FAILURES) else "MISMATCH"
        print(f"== {name}: {CHECKS - start} checks {status}")
    print()
    if FAILURES:
        for f in FAILURES:
            print("FAIL:", f)
        print(f"TOTAL {CHECKS} checks, {len(FAILURES)} failures")
        return 1
    print(f"ALL AGREE ({CHECKS} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
