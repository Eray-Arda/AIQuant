#!/usr/bin/env python3
"""Independent self-check of the C6 hand fixtures (stdlib + PyYAML + fractions/decimal only).

It re-derives, from the fixture INPUTS and the rules of tests/fixtures/hand/c6/SCHEMA.md, everything the
C6 fixtures claim.  It imports no project code and reads no production module:

* the per-campaign stage arithmetic (proposals -> attempts -> distinct specs -> evaluations -> screens ->
  primary test -> freeze -> shortlist), the promotion event I_b, the candidate-level pass rates with
  their zero-denominator nulls, and the FDP/FDR construction of [G p.25];
* the seed blocks (arithmetic progressions), the disjointness identity, the reused-seed invalidation and
  the canonical JSON + SHA-256 of the small declared seed manifest;
* every Clopper-Pearson bound from scratch: bisection on the exact integer-coefficient binomial tail at
  50-digit Decimal precision, for the certification rows, the pooled rows, the calibration rows and the
  power cells' confidence intervals, plus every bracket check the fixtures quote;
* the PD50 power-cell boundary arithmetic (the passing counts at n = 100, and the CI floor's slack);
* the Gate C record exemplar: the required field set, the [G p.34] consts, the per-design decisions, the
  power cells, the sign-off convention, the S1..S33 evidence set, and the canonical hashes of the two
  declared stand-in objects;
* the runtime/cost extrapolation arithmetic and the [G p.32] memory figure's own consistency.

Exit code 0 only if everything agrees.  Usage: python3 verify_oracle.py [fixture_dir]
"""
from __future__ import annotations

import decimal
import hashlib
import json
import math
import os
import sys
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
FAILURES: list[str] = []
CHECKS = 0
CTX = decimal.Context(prec=50, rounding=ROUND_HALF_EVEN)
TARGET = Decimal("0.05")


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


def dec_eq(stored, actual, tol="1e-12"):
    s = Decimal(str(stored))
    a = Decimal(str(actual))
    return abs(s - a) <= Decimal(tol)


def frac_eq(stored, frac, tol="1e-9"):
    """The fixtures store hours as 10-decimal strings; compare against the exact fraction with a band."""
    return abs(Decimal(str(stored)) - Decimal(frac.numerator) / Decimal(frac.denominator)) <= Decimal(tol)


# ----------------------------------------------------------------------------------------------------
# Clopper-Pearson, from scratch: exact integer binomial coefficients, 50-digit bisection.
# ----------------------------------------------------------------------------------------------------
def pmf(k: int, n: int, p: Decimal) -> Decimal:
    coeff = Decimal(math.comb(n, k))
    return coeff * (p**k) * ((1 - p) ** (n - k))


def tail_le(k: int, n: int, p: Decimal) -> Decimal:
    """P(X <= k; n, p): DECREASING in p."""
    return sum((pmf(j, n, p) for j in range(0, k + 1)), Decimal(0))


def tail_ge(k: int, n: int, p: Decimal) -> Decimal:
    """P(X >= k; n, p): INCREASING in p."""
    return sum((pmf(j, n, p) for j in range(k, n + 1)), Decimal(0))


def cp_upper(k: int, n: int, target: Decimal = TARGET) -> Decimal:
    """One-sided 95% upper bound: the p solving P(X <= k; n, p) = target."""
    with decimal.localcontext(CTX):
        lo, hi = Decimal("1e-30"), Decimal(1) - Decimal("1e-30")
        for _ in range(400):
            mid = (lo + hi) / 2
            if tail_le(k, n, mid) > target:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2


def cp_lower(k: int, n: int, target: Decimal = TARGET) -> Decimal:
    """One-sided 95% lower bound: the p solving P(X >= k; n, p) = target (0 when k = 0)."""
    if k <= 0:
        return Decimal(0)
    with decimal.localcontext(CTX):
        lo, hi = Decimal("1e-30"), Decimal(1) - Decimal("1e-30")
        for _ in range(400):
            mid = (lo + hi) / 2
            if tail_ge(k, n, mid) < target:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2


def bound_row(row, where):
    """Re-solve a fixture row that carries k, n and a stored bound (plus an optional bracket_check)."""
    k, n = int(row["k"]), int(row["n"])
    got = cp_upper(k, n)
    check(dec_eq(row["bound"], got), f"{where}: bound k={k} n={n} stored {row['bound']} vs {got}")
    pct = Decimal(str(row["percent"]))
    check(dec_eq(pct, got * 100, tol="1e-3"), f"{where}: percent k={k} n={n} {pct} vs {got * 100}")
    bc = row.get("bracket_check")
    if bc:
        lo_p, hi_p = Decimal(str(bc["lower"]["p"])), Decimal(str(bc["upper"]["p"]))
        with decimal.localcontext(CTX):
            lo_v, hi_v = tail_le(k, n, lo_p), tail_le(k, n, hi_p)
        check(dec_eq(bc["lower"]["P_le"], lo_v), f"{where}: bracket lower k={k} n={n}")
        check(dec_eq(bc["upper"]["P_le"], hi_v), f"{where}: bracket upper k={k} n={n}")
        check(lo_v > TARGET > hi_v, f"{where}: bracket does not straddle 0.05 k={k} n={n}")
        check(lo_p < got < hi_p, f"{where}: root not inside its bracket k={k} n={n}")


def canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def no_nan(node, where):
    if isinstance(node, float):
        check(not math.isnan(node), f"{where}: NaN present")
    elif isinstance(node, dict):
        for k, v in node.items():
            no_nan(v, f"{where}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            no_nan(v, f"{where}[{i}]")


def derivations_complete(node, where):
    """House rule (the c4/c5 pattern): every expected value carries a derivation.

    Rule A: a mapping with a `values` MAPPING must have a sibling `derivations` mapping whose key set is
    exactly the values' key set.
    Rule B: a mapping with a `rows` LIST and a sibling `derivations` mapping must declare a non-empty
    derivation for every key that mapping names.
    Rule C: a row dict's own `derivation`/`gate_derivation` strings, when present, are non-empty.
    """
    if isinstance(node, dict):
        if isinstance(node.get("values"), dict):
            dv = node.get("derivations")
            check(isinstance(dv, dict), f"{where}: values without a derivations mapping")
            if isinstance(dv, dict):
                missing = set(node["values"]) - set(dv)
                extra = set(dv) - set(node["values"])
                check(not missing, f"{where}: values without a derivation: {sorted(missing)}")
                check(not extra, f"{where}: derivation without a value: {sorted(extra)}")
                for k, v in dv.items():
                    check(isinstance(v, str) and v.strip(), f"{where}.derivations.{k}: empty")
        if isinstance(node.get("rows"), list) and isinstance(node.get("derivations"), dict):
            for k, v in node["derivations"].items():
                check(isinstance(v, str) and v.strip(), f"{where}.derivations.{k}: empty")
        if isinstance(node.get("steps"), list) and isinstance(node.get("derivations"), dict):
            for k, v in node["derivations"].items():
                check(isinstance(v, str) and v.strip(), f"{where}.derivations.{k}: empty")
        for k, v in node.items():
            derivations_complete(v, f"{where}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            if isinstance(v, dict):
                for dk in ("derivation", "gate_derivation", "derivation_count", "derivation_rows"):
                    if dk in v:
                        check(isinstance(v[dk], str) and v[dk].strip(), f"{where}[{i}].{dk}: empty")
            derivations_complete(v, f"{where}[{i}]")


# ----------------------------------------------------------------------------------------------------
# 00 -- the per-campaign record
# ----------------------------------------------------------------------------------------------------
def file_00():
    d = load("00_campaign_record.yaml")
    no_nan(d, "00")
    check(d["fixture"] == "c6/00_campaign_record", "00: fixture id")
    for key in ("campaign_error", "candidate_pass_rates", "fdr", "seeds_and_randomness", "budget_g28"):
        check(bool(d["guide_transcription"]["quotes"].get(key)), f"00: quote {key} present")
    rows = d["record_field_list"]["rows"]
    check(len(rows) == 18, f"00: record field rows 18, got {len(rows)}")
    for r in rows:
        check(bool(r.get("field")) and bool(r.get("source")) and bool(r.get("discharged_by")),
              f"00: field row complete {r.get('field')}")

    c1, c2 = d["campaigns"]
    check(len(d["campaigns"]) == 2, "00: two campaigns")
    check(c1["campaign_id"] == "C6-CAMP-0001" and c2["campaign_id"] == "C6-CAMP-0002", "00: campaign ids")
    check(c1["world"] == "W-ZE" and c1["design"] == "zero_edge", "00: campaign 1 world/design")
    check(c2["world"] == "W-XS" and c2["design"] == "cross_sectional", "00: campaign 2 world/design")
    check(c1["campaign_seed"] == 200000 and c2["campaign_seed"] == 202000, "00: campaign seeds")
    check(c1["prompt_hash"] is None and c1["prompt_hash_reason"] == "no_llm_in_0c", "00: prompt_hash reason")
    check(c2["proposer_seed"] is None and c2["proposer_seed_reason"] == "deterministic_scripted_proposer_no_rng",
          "00: proposer seed null + reason")

    for camp, proposals, dup, failed in ((c1, 12, 2, 1), (c2, 9, 0, 0)):
        fam = camp["hypothesis_families"]
        check(fam["count"] == len(fam["structure"]), f"00 {camp['campaign_id']}: family count vs structure")
        for f in fam["structure"]:
            check(f["declared_variants"] <= 5 and f["declared_variants"] == fam["declared_variants_per_family"],
                  f"00 {camp['campaign_id']}: declared variants <= 5")
        check(fam["count"] * fam["declared_variants_per_family"] == proposals,
              f"00 {camp['campaign_id']}: families x variants = proposals")
        b = camp["budget"]
        check(b["hypothesis_proposals"] == proposals, f"00 {camp['campaign_id']}: proposals")
        check(b["hypothesis_proposals"] <= b["hypothesis_proposals_max"] == 20,
              f"00 {camp['campaign_id']}: proposals <= [G p.35] 20")
        check(b["unique_evaluations_max"] == 1000 and b["unique_evaluations_used"] <= 1000,
              f"00 {camp['campaign_id']}: evaluations within the [G p.35] ceiling")

    # campaign 1: the full chain
    st = {s["name"]: s for s in c1["stages"]}
    check(st["admission"]["reaching"] == st["admission"]["passed_to_next"] == 12, "00 c1: admission 12")
    check(st["dedup"]["attempts_logged"] == 12 and st["dedup"]["duplicate_attempts"] == 2
          and st["dedup"]["distinct_specifications"] == 10 == 12 - 2, "00 c1: dedup arithmetic")
    check(st["evaluation"]["evaluations_attempted"] == 10
          and st["evaluation"]["evaluations_completed"] == 9 == 10 - st["evaluation"]["evaluations_failed"],
          "00 c1: evaluation arithmetic")
    check(st["feasibility_screen"]["reaching"] == 9 and st["feasibility_screen"]["rejected"] == 5
          and st["feasibility_screen"]["passed"] == 4 == 9 - 5, "00 c1: feasibility arithmetic")
    check(st["cost_screen"]["reaching"] == 4 and st["cost_screen"]["rejected"] == 3
          and st["cost_screen"]["passed"] == 1 == 4 - 3, "00 c1: cost arithmetic")
    nb = st["neighborhood_study"]
    check(nb["reaching"] == 1 and nb["passed"] == 1, "00 c1: neighborhood in/out")
    check(nb["neighborhood_variant_slots"] == 2 + 2 + 2 + 1 == 7, "00 c1: PD52 variant slots arithmetic")
    check(nb["neighborhood_variant_slots"] <= 8, "00 c1: slots <= PD52 cap 8")
    check(nb["neighborhood_evaluations"] == 3 + 2 + 1 == 6, "00 c1: distinct neighborhood evaluations")
    check(nb["neighborhood_evaluations"] == nb["neighborhood_variant_slots"] - 1,
          "00 c1: exactly one duplicate slot (window 10)")
    pt = st["primary_test"]
    check(pt["reaching"] == pt["family_size_m"] == 1, "00 c1: family size m = 1")
    check(R(pt["one_sided_alpha"]) == F(1, 20), "00 c1: alpha = 1/20")
    check(R(pt["holm_threshold_step_1"]) == R(pt["one_sided_alpha"]) / pt["family_size_m"],
          "00 c1: Holm step-1 threshold = alpha/m")
    check(R(pt["candidate_p"]) == F(1, 25), "00 c1: candidate p = 1/25")
    check(R(pt["holm_adjusted_p"]) == min(F(1), pt["family_size_m"] * R(pt["candidate_p"])),
          "00 c1: adjusted p = min(1, m*p)")
    check(R(pt["holm_adjusted_p"]) <= R(pt["one_sided_alpha"]), "00 c1: adjusted p passes alpha")
    check(st["freeze_rule"]["frozen_for_validation"] == 1, "00 c1: freeze count")
    check(st["shortlist_cap"]["frozen_families"] == 1
          and st["shortlist_cap"]["held_for_shortlist_cap"] == 0
          and st["shortlist_cap"]["frozen_families"] <= st["shortlist_cap"]["cap"] == 3,
          "00 c1: shortlist cap arithmetic")
    check(c1["budget"]["unique_evaluations_used"] == 10 + 6 == 16, "00 c1: unique evaluations used")

    ma = c1["margin_arithmetic"]["values"]
    check(R(ma["margin"]) == R(ma["threshold"]) - R(ma["p"]) == F(1, 100), "00 c1: margin arithmetic")
    check(R(ma["threshold"]) == R(ma["alpha"]) / ma["family_size_m"] == F(1, 20), "00 c1: threshold = alpha/m")
    check(R(ma["threshold_if_m_were_2"]) == R(ma["alpha"]) / 2 == F(1, 40), "00 c1: m=2 threshold")
    check(R(ma["p"]) > R(ma["threshold_if_m_were_2"]) and ma["promoted_if_m_were_2"] is False,
          "00 c1: m=2 would not promote")

    rates = {r["gate"]: r for r in c1["candidate_level_pass_rates"]["rows"]}
    for gate, num, den in (("feasibility_screen", 4, 9), ("cost_screen", 1, 4),
                           ("neighborhood_study", 1, 1), ("primary_test", 1, 1),
                           ("overall_promotion", 1, 10)):
        check(rates[gate]["reached"] == den and rates[gate]["passed"] == num, f"00 c1: rate {gate} counts")
        check(R(rates[gate]["rate"]) == F(num, den), f"00 c1: rate {gate} value")
    check(c1["promotion"]["R_b"] == 1 and c1["promotion"]["I_b"] == 1, "00 c1: R_b/I_b")
    check(c1["promotion"]["final_decision"] is None, "00 c1: final_decision null")
    check(c1["promotion"]["final_decision_reason"] == "final_decision_is_phase_1_only", "00 c1: reason")
    check(c1["reached_primary_test"] is True, "00 c1: reached primary test")

    # campaign 2: the empty-stage nulls
    st2 = {s["name"]: s for s in c2["stages"]}
    check(st2["admission"]["reaching"] == 9, "00 c2: admission 9")
    check(st2["dedup"]["distinct_specifications"] == 9 - st2["dedup"]["duplicate_attempts"] == 9,
          "00 c2: dedup")
    check(st2["evaluation"]["evaluations_failed"] == 0
          and st2["evaluation"]["failure_reason"] is None
          and st2["evaluation"]["failure_reason_reason"] == "no_failure_in_this_campaign",
          "00 c2: no failure, reason code null with a reason")
    check(st2["feasibility_screen"]["rejected"] == 7 and st2["feasibility_screen"]["passed"] == 2 == 9 - 7,
          "00 c2: feasibility arithmetic")
    check(st2["cost_screen"]["rejected"] == 2 and st2["cost_screen"]["passed"] == 0, "00 c2: cost arithmetic")
    for name, key in (("neighborhood_study", "neighborhood_variant_slots"), ("primary_test", "candidate_p")):
        check(st2[name][key] is None, f"00 c2: {name}.{key} null")
        check(st2[name]["null_reasons"][key] == "no_candidate_reached_the_stage",
              f"00 c2: {name}.{key} reason")
    check(st2["primary_test"]["family_size_m"] == 0, "00 c2: m = 0")
    check(st2["freeze_rule"]["frozen_for_validation"] == 0, "00 c2: no freeze")
    check(c2["promotion"]["R_b"] == 0 and c2["promotion"]["I_b"] == 0, "00 c2: R_b = I_b = 0")
    r2 = {r["gate"]: r for r in c2["candidate_level_pass_rates"]["rows"]}
    check(R(r2["feasibility_screen"]["rate"]) == F(2, 9), "00 c2: feasibility rate 2/9")
    check(R(r2["cost_screen"]["rate"]) == F(0, 2) == 0, "00 c2: cost rate 0/2 = 0")
    for gate in ("neighborhood_study", "primary_test"):
        check(r2[gate]["rate"] is None and r2[gate]["null_reason"] == "no_candidate_reached_the_stage",
              f"00 c2: {gate} rate null with reason")
        check(r2[gate]["reached"] == 0, f"00 c2: {gate} reached 0")
    check(R(r2["overall_promotion"]["rate"]) == F(0, 9), "00 c2: overall rate 0/9")
    check(c2["reached_primary_test"] is False, "00 c2: did not reach the primary test")

    agg = d["campaign_aggregate"]["values"]
    check(agg["campaigns"] == 2, "00 agg: campaigns")
    check(agg["campaigns_reaching_primary_test"] == int(c1["reached_primary_test"])
          + int(c2["reached_primary_test"]) == 1, "00 agg: campaigns reaching the primary test")
    check(agg["promotions_R"] == c1["promotion"]["R_b"] + c2["promotion"]["R_b"] == 1, "00 agg: R sum")
    check(agg["campaign_error_events_I"] == c1["promotion"]["I_b"] + c2["promotion"]["I_b"] == 1, "00 agg: I sum")
    check(R(agg["mean_I"]) == F(1, 2), "00 agg: mean I_b = 1/2")

    cn = d["fdp_fdr"]["complete_null_case"]["values"]
    check(R(cn["fdp_C6-CAMP-0001"]) == R(cn["V_C6-CAMP-0001"]) / max(R(cn["R_C6-CAMP-0001"]), 1) == 1,
          "00 fdp: campaign 1 FDP")
    check(R(cn["fdp_C6-CAMP-0002"]) == R(cn["V_C6-CAMP-0002"]) / max(R(cn["R_C6-CAMP-0002"]), 1) == 0,
          "00 fdp: campaign 2 FDP is 0, not 0/0")
    check(R(cn["fdr_average_of_fdp"]) == (R(cn["fdp_C6-CAMP-0001"]) + R(cn["fdp_C6-CAMP-0002"])) / 2 == F(1, 2),
          "00 fdp: [G p.25] average")
    check(R(cn["pooled_V_over_max_R_1"]) == F(1, 1) == 1 and R(cn["fdr_average_of_fdp"]) != R(cn["pooled_V_over_max_R_1"]),
          "00 fdp: pooled ratio differs from the average")

    mx = d["fdp_fdr"]["mixed_truth_example"]
    rows = {r["campaign"]: r for r in mx["campaigns"]}
    check(len(rows) == 3 and mx["truth_vector_is_a_fixture_input"] is True, "00 fdp: mixed example declared")
    for name, r in rows.items():
        check(R(r["fdp"]) == R(r["V"]) / max(R(r["R"]), 1), f"00 fdp: {name} fdp")
        check(R(r["T"]) + R(r["V"]) == R(r["R"]), f"00 fdp: {name} T + V = R")
    v = mx["values"]
    check(R(v["fdr_average_of_fdp"]) == sum(R(r["fdp"]) for r in rows.values()) / 3 == F(1, 3),
          "00 fdp: mixed average 1/3")
    tot_v = sum(R(r["V"]) for r in rows.values())
    tot_r = sum(R(r["R"]) for r in rows.values())
    check(R(v["pooled_V_over_max_R_1"]) == tot_v / max(tot_r, 1) == F(1, 4), "00 fdp: mixed pooled 1/4")
    check(R(v["fdr_average_of_fdp"]) != R(v["pooled_V_over_max_R_1"]), "00 fdp: mixed average != pooled")
    check(v["recovered_true_promotions"] == sum(R(r["T"]) for r in rows.values()) == 3,
          "00 fdp: recovered true promotions")
    check(R(v["power_recovery"]) == F(v["recovered_true_promotions"], v["eligible_planted_signals"]) == F(1, 2),
          "00 fdp: power recovery")

    for r in d["runtime_cost_field_types"]["rows"]:
        check(r["value"] is None and bool(r.get("reason")), f"00 runtime: {r['field']} null + reason")
    check(len(d["runtime_cost_field_types"]["rows"]) == 4, "00 runtime: four field types")
    check(d["runtime_cost_field_types"]["rows"][3]["reason"] == "measured_only_no_campaign_run_exists_in_0c",
          "00 runtime: per-campaign cost reason")


# ----------------------------------------------------------------------------------------------------
# 01 -- seed blocks, calibration margin, power cells
# ----------------------------------------------------------------------------------------------------
def file_01():
    d = load("01_seeds_calibration_power.yaml")
    no_nan(d, "01")
    sb = d["seed_blocks_full_shape"]
    v = sb["values"]
    check(v["calibration_campaigns_per_design"] == 20, "01: 20 calibration per design (PD39)")
    check(v["certification_campaigns_per_design"] == 100, "01: 100 certification per design")
    check(v["designs"] == 4 and v["calibration_seeds_total"] == 4 * 20 == 80, "01: 80 calibration seeds")
    check(v["certification_seeds_total"] == 4 * 100 == 400, "01: 400 certification seeds")
    check(v["campaigns_total"] == 80 + 400 == 480, "01: 480 campaigns")
    blocks = sb["blocks"]
    check(len(blocks) == 8, "01: 8 blocks")
    cal, cert = [], []
    for b in blocks:
        check(b["last"] == b["first"] + (b["count"] - 1) * b["step"], f"01: block last {b['design']} {b['block']}")
        check(b["count"] == (20 if b["block"] == "calibration" else 100), f"01: block count {b['design']}")
        (cal if b["block"] == "calibration" else cert).append(b)
    dj = sb["disjointness"]
    vals = dj["values"]
    check(vals["calibration_min"] == min(b["first"] for b in cal) == 100000, "01: calibration min")
    check(vals["calibration_max"] == max(b["last"] for b in cal) == 103019, "01: calibration max")
    check(vals["certification_min"] == min(b["first"] for b in cert) == 200000, "01: certification min")
    check(vals["certification_max"] == max(b["last"] for b in cert) == 203099, "01: certification max")
    check(vals["blocks_are_disjoint"] is True and vals["calibration_max"] < vals["certification_min"],
          "01: blocks disjoint by the ordering")
    check(vals["union_size"] == 80 + 400 == 480, "01: union size = |cal| + |cert|")

    ri = d["reused_seed_invalidation"]
    rv = ri["values"]
    check(rv["mutated_certification_count"] == 99 + 1 == 100, "01: mutated count still 100")
    check(rv["intersection_element"] == 103007
          and 103000 <= rv["intersection_element"] <= 103019, "01: shared seed inside the calibration block")
    check(rv["intersection_size"] == 1, "01: intersection 1")
    check(rv["union_size"] == 80 + 400 - 1 == 479 < 480, "01: union falls to 479")
    check(rv["detection"] == "refused" and rv["scope"] == "the whole certification, not the one campaign",
          "01: refusal scope")

    sm = d["small_hand_built_manifest"]
    rebuilt = canon(sm["manifest"])
    check(rebuilt == sm["values"]["canonical_json"], "01: canonical JSON rebuild")
    check(len(rebuilt.encode()) == sm["values"]["canonical_bytes"] == 394, "01: canonical byte count")
    digest = hashlib.sha256(rebuilt.encode()).hexdigest()
    check(digest == sm["values"]["manifest_sha256"],
          f"01: manifest sha256 {digest} vs {sm['values']['manifest_sha256']}")

    mg = d["pd49_calibration_margin"]
    cr = mg["calibration_runs"]["values"]
    check(cr["per_design"] == 20 and cr["designs"] == 4 and cr["campaigns"] == 4 * 20 == 80,
          "01 margin: calibration campaigns")
    check(cr["promotions_observed"] == 0 and R(cr["mean_I_b"]) == F(0, 20) == 0, "01 margin: zero promotions")
    expected_rows = {
        "0 failures in 20 campaigns (per design)": (0, 20),
        "0 failures in 80 campaigns (whole calibration block, pooled)": (0, 80),
        "0 failures in 400 campaigns (the pooled certification block)": (0, 400),
        "0 failures in 100 campaigns (one design, certification)": (0, 100),
        "1 failure in 100 campaigns": (1, 100),
        "2 failures in 100 campaigns": (2, 100),
    }
    rows = mg["bound_candidates"]["rows"]
    check(len(rows) == 6, "01 margin: six bound rows")
    for row in rows:
        check(row["row"] in expected_rows, f"01 margin: unknown row label {row['row']}")
        k, n = expected_rows[row["row"]]
        got = cp_upper(k, n)
        check(dec_eq(row["bound"], got), f"01 margin: bound {row['row']}")
        check(dec_eq(row["percent"], got * 100, tol="1e-3"), f"01 margin: percent {row['row']}")
    ma = mg["margin_arithmetic"]["values"]
    b0_100 = cp_upper(0, 100)
    check(R(ma["ceiling"]) == F(1, 20), "01 margin: ceiling 0.05")
    check(dec_eq(ma["bound_at_0_of_100"], b0_100), "01 margin: 0/100 bound")
    check(dec_eq(ma["bound_at_1_of_100"], cp_upper(1, 100)), "01 margin: 1/100 bound")
    m0 = (Decimal("0.05") - b0_100) * 100
    check(dec_eq(ma["margin_at_0_of_100_pp"], m0, tol="1e-3"),
          f"01 margin: 0/100 margin {ma['margin_at_0_of_100_pp']} vs {m0}")
    m1 = (Decimal("0.05") - cp_upper(1, 100)) * 100
    check(dec_eq(ma["margin_at_1_of_100_pp"], m1, tol="1e-3"), "01 margin: 1/100 margin")
    check(ma["largest_failing_count_that_still_passes_in_100"] == 1, "01 margin: passing band")
    check(ma["first_failing_count_in_100"] == 2, "01 margin: first failing count")
    check(dec_eq(ma["bound_at_0_of_20"], cp_upper(0, 20)), "01 margin: 0/20 bound")
    check(ma["calibration_block_bound_exceeds_the_ceiling"] is True
          and cp_upper(0, 20) > Decimal("0.05"), "01 margin: 0/20 exceeds the ceiling")

    pc = d["power_cells"]
    sh = pc["shape"]["values"]
    check(len(sh["multipliers"]) * len(sh["horizons_days"]) == sh["cells"] == 10, "01 power: 10 cells")
    check(sh["runs_per_cell"] == 100 and sh["cells"] * sh["runs_per_cell"] == sh["planted_runs_total"] == 1000,
          "01 power: 1,000 planted runs")
    check(sh["recovery_measured"] is None
          and pc["shape"]["null_reasons"]["recovery_measured"] == "no_certification_runs_exist_while_0c_builds",
          "01 power: recovery is null with a reason")
    pr = pc["pass_rule"]
    check(R(pr["point_recovery_min"]) == F(4, 5) and R(pr["ci_lower_bound_min"]) == F(13, 20),
          "01 power: 0.80 / 0.65")
    grid = pc["cell_grid"]["rows"]
    check(len(grid) == 10, "01 power: 10 grid rows")
    seen = set()
    for r in grid:
        key = (r["multiplier"], r["horizon_days"])
        check(key not in seen, f"01 power: duplicate cell {key}")
        seen.add(key)
        am = R(r["multiplier"])
        kdrag = F(1) if r["horizon_days"] == "1" else F(1, 5)
        check(R(r["daily_net_coefficient_of_c"]) == 2 * am - kdrag,
              f"01 power: cell {r['cell']} coefficient (2Am - k)c")
        check(r["pass_rule_applies"] == (am == 1), f"01 power: pass rule applies only at 1x ({r['cell']})")
    check(seen == {(m, h) for m in ("0", "1/2", "1", "2", "4") for h in ("1", "5")},
          "01 power: the full 5x2 grid")

    b = pc["recovery_decision_boundary_at_n_100"]["values"]
    lb80, lb74, lb73, lb72 = cp_lower(80, 100), cp_lower(74, 100), cp_lower(73, 100), cp_lower(72, 100)
    check(b["point_rule_min_k"] == 80, "01 power boundary: min k")
    check(dec_eq(b["lb_at_80"], lb80), "01 power boundary: LB(80)")
    check(dec_eq(b["lb_at_79"], cp_lower(79, 100)), "01 power boundary: LB(79)")
    check(b["smallest_k_with_lb_at_least_0_65"] == 74 and lb74 >= Decimal("0.65") > lb73,
          "01 power boundary: smallest k with LB >= 0.65")
    check(dec_eq(b["lb_at_74"], lb74) and dec_eq(b["lb_at_73"], lb73) and dec_eq(b["lb_at_72"], lb72),
          "01 power boundary: LB(74)/LB(73)/LB(72)")
    check(b["ci_floor_is_slack_at_n_100"] is True and lb80 > Decimal("0.65"),
          "01 power boundary: the floor is slack")
    check(b["passing_counts"] == "k in {80, ..., 100}" and 100 - 80 + 1 == 21,
          "01 power boundary: passing counts")

    we = pc["worked_ci_exemplar"]
    wv = we["values"]
    check(wv["runs"] == 100 and wv["recovered_k"] == 84, "01 exemplar: 84 of 100")
    check(R(wv["recovery"]) == F(84, 100) == F(21, 25), "01 exemplar: recovery 0.84")
    check(dec_eq(wv["ci_lower"], cp_lower(84, 100)), "01 exemplar: CI lower")
    check(dec_eq(wv["ci_upper"], cp_upper(84, 100)), "01 exemplar: CI upper")
    check(R(wv["recovery"]) >= R(pr["point_recovery_min"]), "01 exemplar: point rule passes")
    check(Decimal(str(wv["ci_lower"])) >= Decimal(str(pr["ci_lower_bound_min"])), "01 exemplar: floor passes")
    check(wv["pass_cell"] is True and wv["recovery_value_status"] == "exemplar_declared_input_not_a_measurement",
          "01 exemplar: labelled as an input")
    for r in pc["power_measurement_fields"]["rows"]:
        if r["field"] != "sample_size_supporting_recovery":
            check(r["value"] is None and bool(r.get("reason")), f"01 power field {r['field']} null + reason")
    ids = [r["id"] for r in d["open_readings"]]
    check("C6-A1" in ids and "C6-A2" in ids and "C6-A3" in ids, "01: escalations present")


# ----------------------------------------------------------------------------------------------------
# 02 -- the bound per design
# ----------------------------------------------------------------------------------------------------
def file_02():
    d = load("02_bound_per_design.yaml")
    no_nan(d, "02")
    for row in d["per_design_reference_rows"]["rows"]:
        k, n = row["k"], row["n"]
        got = cp_upper(k, n)
        check(dec_eq(row["bound"], got), f"02 ref: bound {k}/{n} stored {row['bound']} vs {got}")
        check(dec_eq(row["percent"], got * 100, tol="1e-3"), f"02 ref: percent {k}/{n}")
        check(row["passes"] == (got <= Decimal("0.05")), f"02 ref: decision {k}/{n}")
    check(len(d["per_design_reference_rows"]["rows"]) == 3, "02 ref: three rows")
    for row in d["extended_rows"]["rows"]:
        if "k" in row and "n" in row:
            bound_row(row, f"02 ext {row.get('k')}/{row.get('n')}")
    check(len(d["extended_rows"]["rows"]) == 8, "02 ext: eight rows")

    pv = d["passing_counts_in_100"]["values"]
    check(pv["largest_passing_k"] == 1 and pv["first_failing_k"] == 2, "02: passing band")
    check(cp_upper(1, 100) <= Decimal("0.05") < cp_upper(2, 100), "02: band arithmetic")
    check(pv["passing_set"] == "{0, 1}" and pv["failing_set"] == "{2, ..., 100}", "02: sets")
    check(dec_eq(pv["margin_at_k_0_pp"], (Decimal("0.05") - cp_upper(0, 100)) * 100, tol="1e-3"),
          "02: margin k=0")
    check(dec_eq(pv["margin_at_k_1_pp"], (Decimal("0.05") - cp_upper(1, 100)) * 100, tol="1e-3"),
          "02: margin k=1")

    for case in ("two_design_case", "four_design_analogue"):
        c = d["per_design_vs_pooled_worked_example"][case]
        for dr in c["designs"]:
            got = cp_upper(dr["failures"], dr["campaigns"])
            check(dec_eq(dr["bound"], got), f"02 {case}: design bound {dr['design']}")
            check(dr["passes"] == (got <= Decimal("0.05")), f"02 {case}: design decision {dr['design']}")
        pl = c["pooled"]
        got = cp_upper(pl["failures"], pl["campaigns"])
        check(dec_eq(pl["bound"], got), f"02 {case}: pooled bound")
        check(pl["passes"] == (got <= Decimal("0.05")), f"02 {case}: pooled decision")
        check(pl["failures"] == sum(x["failures"] for x in c["designs"]), f"02 {case}: failures add")
        check(pl["campaigns"] == sum(x["campaigns"] for x in c["designs"]), f"02 {case}: campaigns add")
        check(any(not x["passes"] for x in c["designs"]), f"02 {case}: a design fails")
        check(pl["passes"] is True, f"02 {case}: the pool would pass (the pool-only case)")
        check(c["per_design_decision"].startswith("FAIL"), f"02 {case}: decision is FAIL")
    four = d["per_design_vs_pooled_worked_example"]["four_design_analogue"]
    check(len(four["designs"]) == 4 and four["pooled"]["campaigns"] == 400, "02 four: four designs x 100")
    check(dec_eq(four["pooled"]["bound"], cp_upper(2, 400)), "02 four: 2/400 bound = PD38's sentence")
    two = d["per_design_vs_pooled_worked_example"]["two_design_case"]
    check(dec_eq(two["pooled"]["bound"], cp_upper(2, 200)), "02 two: 2/200 bound")

    st = d["on_failure_path"]["statement"]
    check("freeze real search" in st and "untouched seeds" in st, "02: on-failure statement is [G p.25]")
    for r in d["record_binding"]["rows"]:
        check(bool(r["record_path"]) and bool(r["source"]), "02: record binding row complete")


# ----------------------------------------------------------------------------------------------------
# 03 -- the Gate C record
# ----------------------------------------------------------------------------------------------------
REQUIRED_RECORD_FIELDS = [
    "schema_version", "record_type", "status", "spec", "code_commit", "seed_manifest_sha256",
    "partition_lock", "gates", "certification", "campaigns_reaching_primary_test", "power",
    "accounting_fixtures_verdict", "structural_traps_verdict", "runtime_and_cost", "certified_budget",
    "exceptions", "sign_offs", "limitations", "s_item_evidence", "determinism", "enduring_rule",
]
G34_ROLES = ["data_reviewer", "implementation_reviewer", "statistical_reviewer", "final_reviewer"]


def file_03():
    d = load("03_gate_c_record.yaml")
    no_nan(d, "03")
    rec = d["record_exemplar"]
    for f in REQUIRED_RECORD_FIELDS:
        check(f in rec, f"03: required field present: {f}")
    check(rec["schema_version"] == 1 and rec["record_type"] == "gate_c", "03: version and type")
    check(rec["status"] in ("proceed_to_phase_1_at_certified_budget", "repair_and_recertify"),
          "03: status enum")
    check(rec["spec"]["path"] == "specs/search_spec.yaml" and rec["spec"]["status"] == "FROZEN_v1",
          "03: spec block")
    check(len(rec["code_commit"]) == 40, "03: code_commit 40 chars")
    check(len(rec["seed_manifest_sha256"]) == 64, "03: seed manifest digest 64 chars")

    g = rec["gates"]
    check(g["c1"]["required_evidence"] == "Forbidden operators and sealed-path access fail safely",
          "03: C1 required evidence verbatim")
    check(g["c1"]["decision_if_missing"] == "Block all real search.", "03: C1 decision verbatim")
    check(g["c2"]["required_evidence"] == "Fresh-seed campaign bounds, planted-signal recovery",
          "03: C2 required evidence verbatim")
    check(g["c2"]["decision_if_missing"] == "Repair or retain a smaller certified budget.",
          "03: C2 decision verbatim")
    for k in ("c1", "c2"):
        check(g[k]["verdict"] in ("pass", "fail", "missing") and len(g[k]["evidence"]) > 0,
              f"03: gate {k} verdict/evidence")

    cert = rec["certification"]
    check(cert["decided_per_design"] is True and cert["pooled_reported_for_information_only"] is True,
          "03: per-design flags")
    check(len(cert["designs"]) == 4, "03: four designs")
    check({x["design"] for x in cert["designs"]} == {"zero_edge", "broken_link", "cross_sectional", "funding"},
          "03: the four PD38 design names")
    for x in cert["designs"]:
        check(x["campaigns"] == 100, f"03: {x['design']} campaigns = 100")
        got = cp_upper(x["failures"], x["campaigns"])
        check(dec_eq(x["bound_upper_95"], got), f"03: {x['design']} bound")
        check(x["passes"] == (got <= Decimal("0.05")), f"03: {x['design']} decision")
        check(x["bound_method"] == "exact_one_sided_95_clopper_pearson", f"03: {x['design']} method")
        check(x["bound_upper_95"].startswith("0."), f"03: {x['design']} bound string form")
    pl = cert["pooled"]
    check(pl["campaigns"] == 400 and pl["failures"] == sum(x["failures"] for x in cert["designs"]),
          "03: pooled counts add")
    check(dec_eq(pl["bound_upper_95"], cp_upper(pl["failures"], pl["campaigns"])), "03: pooled bound")

    check(rec["campaigns_reaching_primary_test"] == 41 + 33 + 36 + 27 == 137,
          "03: campaigns reaching the primary test")
    pw = rec["power"]
    check(pw["runs_per_cell"] == 100 and pw["ci_method"] == "clopper_pearson", "03: power header")
    check(len(pw["cells"]) == 10, "03: ten power cells")
    pass_cells = []
    for c in pw["cells"]:
        k = round(float(c["recovery"]) * 100)
        check(dec_eq(c["recovery"], Decimal(k) / 100), f"03: recovery {c['planted_multiple_of_merne']}/{c['horizon_days']}")
        check(dec_eq(c["ci_lower"], cp_lower(k, 100)), f"03: ci_lower k={k}")
        check(dec_eq(c["ci_upper"], cp_upper(k, 100)), f"03: ci_upper k={k}")
        check(c["runs"] == 100, "03: runs per cell")
        check(c["pass_rule_applies"] == (c["planted_multiple_of_merne"] == "1"), "03: pass rule scope")
        if c["pass_rule_applies"]:
            pass_cells.append(c)
            ok = Decimal(str(c["recovery"])) >= Decimal("0.80") and Decimal(str(c["ci_lower"])) >= Decimal("0.65")
            check(ok, "03: the 1x MERNE cell meets the pass rule")
    check(len(pass_cells) == 2 and pw["pass_at_1x_merne"] is True, "03: pass_at_1x_merne")
    check({(c["planted_multiple_of_merne"], c["horizon_days"]) for c in pw["cells"]}
          == {(m, h) for m in ("0", "0.5", "1", "2", "4") for h in (1, 5)}, "03: the full power grid")

    check(rec["accounting_fixtures_verdict"] == "pass" and rec["structural_traps_verdict"] == "pass",
          "03: structural verdicts")
    rt = d["record_exemplar"]["runtime_and_cost"]
    f04 = load("04_runtime_and_cost.yaml")
    total_hours = R(f04["extrapolation_discipline"]["extrapolation"]["steps"][-1]["hours"])
    check(R(rt["runtime_hours"]) == total_hours, "03: runtime hours equal 04's total")
    cb = rec["certified_budget"]
    check(1 <= cb["unique_evaluations_max"] <= 1000, "03: certified budget within the schema bounds")
    check(cb["hypothesis_family_count"] >= 1 and cb["neighborhood_size"] >= 1, "03: budget counts")
    check(cb["phase_1_relation"] == "real_search_budget_must_match_null", "03: phase-1 relation const")

    check(rec["exceptions"] == [], "03: no open exception in the exemplar")
    er = d["exceptions_rule"]
    for f in ("id", "missing_evidence", "claim_prevented", "work_still_permitted", "fallback",
              "closure_condition", "on_page_one"):
        check(f in er["fields"], f"03: narrow-form field named: {f}")
    for f in ("missing_evidence", "claim_prevented", "work_still_permitted", "fallback", "closure_condition"):
        check(f in er["worked_shape_example"]["row"], f"03: worked row carries: {f}")
    check(er["worked_shape_example"]["row"]["on_page_one"] is True, "03: on_page_one const")
    check(er["count_in_exemplar"] == 0, "03: exception count")

    so = {s["role"]: s for s in rec["sign_offs"]}
    check(set(so) == set(G34_ROLES), "03: four [G p.34] roles")
    for role, s in so.items():
        check(s["signature_status"] == "CONTROLLER-SIGNOFF-REQUIRED", f"03: {role} marker")
        check(s["name"] is None and s["date"] is None, f"03: {role} unsigned")
        check(bool(s["checklist"]), f"03: {role} checklist")
    check(d["record_status"]["marker"] == "CONTROLLER-SIGNOFF-REQUIRED", "03: record marker")
    check(d["record_status"]["value"] == "awaiting_controller_signature", "03: record status")

    lim = rec["limitations"]
    check(lim["sealed_historical_test_statement"]
          == "a sealed historical test controls project access but cannot establish that the model had no prior knowledge",
          "03: limitation verbatim")
    check(lim["independent_review_claimed"] is False, "03: independent review not claimed")
    check(rec["enduring_rule"]
          == "every reported return must connect to a known data version, a permitted decision, "
             "an actual simulated holding and a recorded selection history", "03: enduring rule verbatim")

    srows = rec["s_item_evidence"]["rows"]
    expected_s = {f"S{i}" for i in range(1, 34)}
    check(set(srows) == expected_s, f"03: S-item rows exactly S1..S33, got {len(srows)}")
    for k, r in srows.items():
        check(r["status"] in ("satisfied", "partially_satisfied_with_exception", "not_applicable"),
              f"03: {k} status enum")
        check(bool(r["pointer"]), f"03: {k} pointer")
    check(int(d["record_exemplar"]["certified_budget"]["hypothesis_family_count"]) == 4, "03: family count")

    det = rec["determinism"]
    dep = d["dependency_manifest_exemplar"]
    cd = canon(dep["manifest"])
    check(cd == dep["canonical_json"], "03: dependency manifest canonical JSON")
    check(len(cd.encode()) == dep["canonical_bytes"] == 209, "03: dependency manifest bytes")
    check(hashlib.sha256(cd.encode()).hexdigest() == dep["manifest_sha256"] == det["manifest_sha256"],
          "03: dependency manifest sha256")
    body = d["record_body_exemplar"]
    cb2 = canon(body["body"])
    check(cb2 == body["canonical_json"], "03: record body canonical JSON")
    check(len(cb2.encode()) == body["canonical_bytes"] == 93, "03: record body bytes")
    check(hashlib.sha256(cb2.encode()).hexdigest() == body["regeneration_hash"] == det["regeneration_hash"],
          "03: record body sha256")
    check(det["bit_identical"] is True and det["content_assertions_passed"] is True,
          "03: bit-identity is not the whole acceptance")

    ids = [a["id"] for a in d["content_assertions"]["rows"]]
    check(ids == [f"A{i}" for i in range(1, 13)], "03: content assertions A1..A12")
    check("Page 25 makes that measurable" in d["g3_correction_discharge"]["quote"], "03: [G p.3] quote")
    check(len(d["g3_correction_discharge"]["discharge"]) == 3, "03: three discharge bullets")
    check("T168" in d["g3_correction_discharge"]["register_row"], "03: traceability row")
    for f in d["schema_findings"]["findings"]:
        check(f["id"].startswith("C6-A") and bool(f["resolution_needed"]), f"03: finding {f['id']}")


# ----------------------------------------------------------------------------------------------------
# 04 -- runtime and cost
# ----------------------------------------------------------------------------------------------------
def file_04():
    d = load("04_runtime_and_cost.yaml")
    no_nan(d, "04")
    for r in d["fields_to_publish"]["rows"]:
        check(r["value"] is None and bool(r.get("reason")), f"04: field {r['field']} null + reason")
    check(len(d["fields_to_publish"]["rows"]) == 8, "04: eight fields")
    mem = d["g32_memory_reference"]["values"]
    check(int(mem["instrument_bars"]) * int(mem["dense_float64_fields"]) * int(mem["bytes_per_float64"])
          == int(mem["bytes_total"]) == 336640000, "04: [G p.32] memory bytes")
    check(dec_eq(mem["megabytes_decimal"], Decimal(336640000) / 1000000, tol="1e-9"), "04: MB")
    check(abs(Decimal(336640000) / 1000000 - Decimal(str(mem["g32_stated_megabytes"]))) < 1,
          "04: [G p.32] 337 MB rounds from 336.64 MB")

    sl = d["extrapolation_discipline"]["declared_slice_measurement"]["values"]
    check(sl["evaluations_in_the_campaign"] == 16, "04: slice evaluations = the realized budget")
    check(R(sl["seconds_per_evaluation"]) == F(sl["wall_clock_seconds"], sl["evaluations_in_the_campaign"]) == 3,
          "04: seconds per evaluation")
    cc = d["extrapolation_discipline"]["campaign_counts"]["values"]
    check(cc["certification_campaigns"] == 4 * 100 == 400, "04: 400 certification campaigns")
    check(cc["calibration_campaigns"] == 4 * 20 == 80, "04: 80 calibration campaigns")
    check(cc["power_runs"] == 10 * 100 == 1000, "04: 1,000 power runs")
    check(cc["total_units"] == 400 + 80 + 1000 == 1480, "04: 1,480 units")

    steps = {s["stage"]: s for s in d["extrapolation_discipline"]["extrapolation"]["steps"]}
    unit_key = {"certification": "certification_campaigns", "calibration": "calibration_campaigns",
                "power": "power_runs"}
    total_evals = 0
    total_secs = 0
    for stage, key in unit_key.items():
        s = steps[stage]
        check(s["units"] == cc[key], f"04: {stage} units")
        check(s["evaluations"] == s["units"] * 16, f"04: {stage} evaluations")
        check(s["seconds"] == s["evaluations"] * 3, f"04: {stage} seconds")
        check(frac_eq(s["hours"], F(s["seconds"], 3600)), f"04: {stage} hours")
        total_evals += s["evaluations"]
        total_secs += s["seconds"]
    t = steps["total"]
    check(t["units"] == cc["total_units"] and t["evaluations"] == total_evals == 23680, "04: total evaluations")
    check(t["seconds"] == total_secs == 71040, "04: total seconds")
    check(frac_eq(t["hours"], F(71040, 3600)) and F(71040, 3600) == F(296, 15),
          "04: total hours = 19.733333...")

    we = d["extrapolation_discipline"]["the_wrong_estimate"]["values"]
    check(we["units"] == 100 and we["evaluations"] == 100 * 16 == 1600, "04: wrong estimate evaluations")
    check(we["seconds"] == 1600 * 3 == 4800 and frac_eq(we["hours"], F(4800, 3600)),
          "04: wrong estimate hours")
    check(R(we["understatement_factor"]) == F(total_evals, we["evaluations"]) == F(74, 5),
          "04: understatement factor 14.8")
    check(R(we["understatement_factor"]) == F(cc["total_units"], we["units"]),
          "04: the factor depends only on the campaign counts")
    ce = d["extrapolation_discipline"]["ceiling_case"]["values"]
    check(int(ce["evaluations"]) == 400 * 1000 == 400000, "04: ceiling evaluations")
    check(int(ce["seconds"]) == 400000 * 3 and frac_eq(ce["hours"], F(1200000, 3600)),
          "04: ceiling hours")
    gb = d["gate_c_record_binding"]
    check(R(gb["runtime_hours"]["value"]) == R(t["hours"]), "04: gate_c runtime binding")
    check(len(d["extrapolation_discipline"]["rules"]) == 5, "04: five extrapolation rules")


def main():
    files = [
        ("00_campaign_record.yaml", file_00),
        ("01_seeds_calibration_power.yaml", file_01),
        ("02_bound_per_design.yaml", file_02),
        ("03_gate_c_record.yaml", file_03),
        ("04_runtime_and_cost.yaml", file_04),
    ]
    for name, fn in files:
        start = CHECKS
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - report and fail
            FAILURES.append(f"{name}: raised {type(exc).__name__}: {exc}")
        try:
            derivations_complete(load(name), name)
        except Exception as exc:  # noqa: BLE001 - report and fail
            FAILURES.append(f"{name}: derivation walker raised {type(exc).__name__}: {exc}")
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
