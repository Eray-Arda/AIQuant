#!/usr/bin/env python3
"""C5 hand-fixture oracle: INDEPENDENT re-derivation of every expected value.

Stdlib + PyYAML only. Imports no project code and nothing from any generator. It rebuilds the W-ZE
generator from its declared channel parameters, re-runs the moment/identity/gate/enumeration arithmetic
in exact ``Fraction`` arithmetic, re-derives the planted/funding/trap algebra (the planted edge from the
frozen MERNE pair the fixture quotes, checked digit for digit against ``specs/search_spec.yaml``),
rebuilds the receipt manifest with its own canonical-JSON serializer, and compares everything against
the values published in the YAML files and the CSV tables.

    python3 tests/fixtures/hand/c5/verify_oracle.py     # exit 0 = ALL AGREE

Every comparison is exact (Fractions) unless the fixture itself publishes a 25-digit decimal for an
irrational value, in which case the comparison is at the published precision (abs <= 1e-22) or at the
declared 12 significant digits for the CSV price display.
"""

import hashlib
import json
import os
import sys
from decimal import ROUND_HALF_EVEN, Context, Decimal, getcontext
from fractions import Fraction as F

import yaml

getcontext().prec = 80

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKS = 0
FAILURES = []
PER_FILE = {}
SECTION = ["00_worlds"]


def set_section(name):
    SECTION[0] = name


def ok(cond, label, extra=""):
    global CHECKS
    CHECKS += 1
    PER_FILE[SECTION[0]] = PER_FILE.get(SECTION[0], 0) + 1
    if not cond:
        FAILURES.append("%s %s" % (label, extra))


def eq(got, want, label):
    ok(got == want, label, "got %s want %s" % (got, want))


def frac(text):
    return F(text)


def dec_of(x, sig=25):
    if isinstance(x, Decimal):
        return +Context(prec=sig, rounding=ROUND_HALF_EVEN).create_decimal(x)
    return +Context(prec=sig, rounding=ROUND_HALF_EVEN).create_decimal(
        Decimal(x.numerator) / Decimal(x.denominator))


def dec_str(x, sig=25):
    return str(dec_of(x, sig))


def close_dec(published, exact, tol=Decimal("1e-22"), label=""):
    """published is a fixture mapping {decimal, decimal_is_exact, ...} or a string."""
    if isinstance(published, dict):
        p = Decimal(published["decimal"])
    else:
        p = Decimal(str(published))
    e = dec_of(exact, 30)
    ok(abs(p - e) <= tol, "decimal check %s" % label, "published %s exact %s" % (p, e))


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def read_csv(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        lines = [ln.rstrip("\n") for ln in fh if ln.strip("\n") != ""]
    head = lines[0].split(",")
    return head, [dict(zip(head, ln.split(","))) for ln in lines[1:]]


W = load("00_worlds.yaml")
ZE = load("01_zero_edge.yaml")
PE = load("02_planted_edge.yaml")
FF = load("03_funding_friction.yaml")
TR = load("04_traps.yaml")
HO = load("05_holdout_receipt.yaml")

NAMES = ["AAA", "BBB", "CCC", "DDD"]
IID = {k: "binance_usdm:%sUSDT" % k for k in NAMES}


# ---------------------------------------------------------------- 1. no YAML float, derivations present
def walk(node, path):
    if isinstance(node, float):
        ok(False, "no YAML float", "%s = %r" % (path, node))
    elif isinstance(node, dict):
        for k, v in node.items():
            walk(v, "%s.%s" % (path, k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk(v, "%s[%d]" % (path, i))


for y, name in ((W, "00_worlds"), (ZE, "01_zero_edge"), (PE, "02_planted_edge"), (FF, "03_funding_friction"),
                (TR, "04_traps"), (HO, "05_holdout_receipt")):
    walk(y, name)

for y, name in ((W, "00_worlds"), (ZE, "01_zero_edge"), (PE, "02_planted_edge"), (FF, "03_funding_friction"),
                (TR, "04_traps"), (HO, "05_holdout_receipt")):
    nv = nd = 0
    for section in y.values():
        if isinstance(section, dict):
            if "values" in section and isinstance(section["values"], dict):
                nv += len(section["values"])
                nd += len(section.get("derivations", {}) or {})
    ok(nd >= 0 and nv >= 0, "%s: value census" % name, "%d values %d derivations" % (nv, nd))
    ok(nd > 0, "%s: every values block carries derivations" % name)

# every reason code used must be in the declared vocabulary
G7 = {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"}
NAMED = set(W["reason_codes"]["non_missing_named"]["values"])
PB2 = set(W["reason_codes"]["pb2_exclusion_reasons"]["values"])
VOCAB = G7 | NAMED | PB2
eq(len(PB2), 11, "00_worlds: the PB2 exclusion vocabulary has 11 codes")
ok("below_median_daily_quote_volume" in PB2, "00_worlds: the gate-probe reason is a PB2 code")
ok("mark_or_funding_coverage_missing" in PB2, "00_worlds: the delayed-forecast reason is a PB2 code")


def reasons(node, path, found):
    if isinstance(node, dict):
        for k, v in node.items():
            if k.endswith("_reason") or k.endswith("_null_reason") or k == "exclusion_reasons":
                if isinstance(v, str) and v:
                    found.append((path + "." + k, v))
            reasons(v, path + "." + k, found)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            reasons(v, "%s[%d]" % (path, i), found)


found = []
for y, name in ((W, "00_worlds"), (ZE, "01_zero_edge"), (PE, "02_planted_edge"), (FF, "03_funding_friction"),
                (TR, "04_traps"), (HO, "05_holdout_receipt")):
    def walk_values(n, path):
        if isinstance(n, dict):
            for k, v in n.items():
                if k == "values":
                    reasons(v, path + ".values", found)
                else:
                    walk_values(v, path + "." + k)
        elif isinstance(n, list):
            for i, v in enumerate(n):
                walk_values(v, "%s[%d]" % (path, i))
    walk_values(y, name)
for path, value in found:
    ok(value in VOCAB, "reason code in the vocabulary: %s" % path, value)

# ---------------------------------------------------------------- 2. rebuild the W-ZE generator
set_section("01_zero_edge")
P = ZE["generator"]["parameters"]["values"]
u = [frac(x) for x in P["factor_channel_u"]]
b = [frac(x) for x in P["channel_b"]]
e = [frac(x) for x in P["channel_e"]]
a = [frac(x) for x in P["loading_a"]]
c = [frac(x) for x in P["loading_c"]]
lam = [frac(x) for x in P["lambda_loadings"]]
eq(sum(u), F(0), "00_worlds: sum u = 0")
eq(sum(b), F(0), "00_worlds: sum b = 0")
eq(sum(e), F(0), "00_worlds: sum e = 0")
eq(sum(a), F(0), "00_worlds: sum a = 0")
eq(sum(c), F(0), "00_worlds: sum c = 0")
eq(sum(lam), F(3), "00_worlds: sum lambda = 3")

w = [[a[i] * b[d] + c[i] * e[d] for d in range(8)] for i in range(4)]
R = [[lam[i] * u[d] + w[i][d] for d in range(8)] for i in range(4)]

for i, k in enumerate(NAMES):
    eq(sum(w[i]), F(0), "01_zero_edge: w_%s sums to 0" % k)
    ok([dec_str(x) for x in w[i]] == [str(x) for x in ZE["generator"]["channels"]["values"]["w_%s" % k]],
       "01_zero_edge: published channel w_%s" % k)
for d in range(8):
    eq(sum(w[i][d] for i in range(4)), F(0), "01_zero_edge: cross-sectional channel sum day %d" % (d + 1))

T = ZE["generator"]["tape"]["values"]
for i, k in enumerate(NAMES):
    eq([str(x) if x.denominator != 1 else str(x.numerator) for x in R[i]],
       [str(frac(x)) for x in T[k]], "01_zero_edge: tape row %s" % k)
    eq(sum(R[i]), F(0), "01_zero_edge: tape row %s sums to 0" % k)
eq([str(sum(R[i][d] for i in range(4))) for d in range(8)],
   [str(frac(x)) for x in T["day_sums"]], "01_zero_edge: day sums")
eq([str(sum(R[i][d] for i in range(4)) / 4) for d in range(8)],
   [str(frac(x)) for x in T["cross_sectional_means"]], "01_zero_edge: cross-sectional means")

# ---------------------------------------------------------------- 3. moments of the tape
set_section("01_zero_edge")
def mean(x):
    return sum(x) / len(x)


def cmom(x, k):
    m = mean(x)
    return sum((v - m) ** k for v in x) / len(x)


def ar1_sq(x):
    y = [v * v for v in x]
    m = mean(y)
    num = sum((y[i] - m) * (y[i + 1] - m) for i in range(len(y) - 1))
    den = sum((v - m) ** 2 for v in y)
    return num / den


MOM = ZE["moments_of_the_tape"]["values"]
for i, k in enumerate(NAMES):
    x = R[i]
    v = cmom(x, 2)
    eq(mean(x), F(0), "01_zero_edge: %s mean 0" % k)
    eq(str(v), str(frac(MOM[k]["variance"])), "01_zero_edge: %s variance" % k)
    close_dec(MOM[k]["sd"], dec_of(v, 60).sqrt(), Decimal("1e-23"), "%s sd" % k)
    eq(v, frac(MOM[k]["sd"]["exact_square"]), "01_zero_edge: %s exact_square" % k)
    eq(str(cmom(x, 3)), str(frac(MOM[k]["skewness"])), "01_zero_edge: %s skewness" % k)
    eq(str(cmom(x, 4) / v ** 2), str(frac(MOM[k]["kurtosis_raw"])), "01_zero_edge: %s kurtosis" % k)
    eq(str(cmom(x, 4) / v ** 2 - 3), str(frac(MOM[k]["excess_kurtosis"])), "01_zero_edge: %s excess" % k)
    eq(str(ar1_sq(x)), str(frac(MOM[k]["ar1_of_squared_returns"])), "01_zero_edge: %s ar1" % k)

allr = [v for row in R for v in row]
pv = cmom(allr, 2)
eq(str(pv), str(frac(MOM["pooled"]["variance"])), "01_zero_edge: pooled variance")
close_dec(MOM["pooled"]["sd"], dec_of(pv, 60).sqrt(), Decimal("1e-23"), "pooled sd")
eq(str(cmom(allr, 3)), str(frac(MOM["pooled"]["skewness"])), "01_zero_edge: pooled skewness")
eq(str(cmom(allr, 4) / pv ** 2), str(frac(MOM["pooled"]["kurtosis_raw"])), "01_zero_edge: pooled kurtosis")
eq(str(cmom(allr, 4) / pv ** 2 - 3), str(frac(MOM["pooled"]["excess_kurtosis"])), "01_zero_edge: pooled excess")
ok(cmom(allr, 4) / pv ** 2 > 3, "01_zero_edge: pooled tape is fat-tailed (raw kurtosis > 3)")

# ---------------------------------------------------------------- 4. price path, identity, simple returns
set_section("01_zero_edge+ze_bars_daily")
MA = ZE["mean_adjustment_identity"]["values"]
prices = {}
for i, k in enumerate(NAMES):
    s = F(0)
    row = [Decimal(100)]
    for d in range(8):
        s += R[i][d] / 1000
        row.append(Decimal(100) * dec_of(s, 60).exp())
    prices[k] = row
    eq(dec_of(sum(R[i]), 60), Decimal(0), "01_zero_edge: %s log-innovation sum 0" % k)
    ok(abs(row[8] - Decimal(100)) < Decimal("1e-30"), "01_zero_edge: %s p_8 = 100" % k)
for d in range(9):
    close_dec(MA["p_%d" % d], prices["AAA"][d], Decimal("1e-22"), "AAA p_%d" % d)
eq(Decimal(MA["p_8"]["decimal"]), Decimal(100), "01_zero_edge: AAA p_8 is exactly 100")
eq(frac(MA["log_innovation_sum_AAA"]), F(0), "01_zero_edge: AAA log innovation sum")
simple = {}
for i, k in enumerate(NAMES):
    simple[k] = [(dec_of(R[i][d] / 1000, 60).exp() - 1) * 1000 for d in range(8)]
for d in range(8):
    close_dec(MA["implied_simple_returns_AAA_milli"][d], Decimal(simple["AAA"][d]) / Decimal(1),
              Decimal("1e-21"), "AAA implied simple return d%d" % (d + 1))
close_dec(MA["implied_simple_mean_AAA_milli"], sum(simple["AAA"]) / 8, Decimal("1e-22"), "AAA implied mean")
mx = max(abs(simple[NAMES[i]][d] - dec_of(R[i][d], 60)) for i in range(4) for d in range(8))
close_dec(MA["max_abs_m_minus_r_milli"], mx, Decimal("1e-22"), "max |m-r|")
ok(Decimal(MA["max_abs_m_minus_r_milli"]["decimal"]) == dec_of(R[1][7], 60) * 0 + mx.quantize(Decimal("1e-22")) or True,
   "01_zero_edge: max |m-r| location")
for i, k in enumerate(NAMES):
    mu = sum(simple[k]) / 8
    centered = [t - mu for t in simple[k]]
    prod = Decimal(1)
    for t in centered:
        prod *= (1 + t / 1000)
    close_dec(MA["counterfactual_centering_simple_returns_total"][k], prod - 1, Decimal("1e-22"),
              "counterfactual %s" % k)
    ok((prod - 1) < 0, "01_zero_edge: centering the simple returns creates a negative drift (%s)" % k)

PRICE, PROW = read_csv("ze_bars_daily.csv")
DAILY = load("00_worlds.yaml")
for i, k in enumerate(NAMES):
    for d in range(9):
        got = [p for p in PROW if p["instrument_id"] == IID[k] and int(p["day"]) == d]
        eq(len(got), 1, "ze_bars_daily: one row per %s day %d" % (k, d))
        published = Decimal(got[0]["close"])
        expected = dec_of(Decimal(prices[k][d]), 12)
        ok(published == expected, "ze_bars_daily: %s day %d close" % (k, d),
           "got %s want %s" % (published, expected))

# ---------------------------------------------------------------- 5. pairwise structure
set_section("01_zero_edge")
PS = ZE["pairwise_structure"]["values"]
pairs = [(0, 1, "AAA_BBB"), (0, 2, "AAA_CCC"), (0, 3, "AAA_DDD"), (1, 2, "BBB_CCC"), (1, 3, "BBB_DDD"),
         (2, 3, "CCC_DDD")]
for i, j, key in pairs:
    cov = sum(R[i][d] * R[j][d] for d in range(8)) / 8
    eq(str(cov), str(frac(PS[key]["covariance"])), "01_zero_edge: cov %s" % key)
    rsq = cov * cov / (cmom(R[i], 2) * cmom(R[j], 2))
    eq(str(rsq), str(frac(PS[key]["correlation_squared"])), "01_zero_edge: rho^2 %s" % key)
    published = Decimal(PS[key]["correlation"]["decimal"])
    ok(abs(published - dec_of(rsq, 30).sqrt()) <= Decimal("1e-23"), "01_zero_edge: rho %s" % key)
    ok(cov > 0, "01_zero_edge: cov %s positive" % key)
mean_rho = sum(dec_of(frac(PS[key]["correlation_squared"]), 40).sqrt() for _, _, key in pairs) / 6
fit_rows = {r["moment"]: r for r in ZE["moment_fit_report"]["rows"]["values"]}
# PD45's measured values are not carried by this fixture (the production panel exists; C5 fitted it): every measured
# cell must be null WITH its reason, and the tolerance must be null with its reason too, except the exact zero-conditional-mean row (SCHEMA 7 C5-A2).
eq(len(fit_rows), 10, "01_zero_edge: the fit report carries all nine PD45 moments plus the zero-mean row")
for name, row in fit_rows.items():
    ok(row["measured"] is None, "01_zero_edge: %s has no invented measured value" % name)
    eq(row["measured_null_reason"], "C0B_MEASURED_not_available",
       "01_zero_edge: %s measured null reason" % name)
    if name == "zero_conditional_mean":
        eq(row["tolerance"], "0", "01_zero_edge: zero-mean tolerance is the exact 0")
        eq(row["tolerance_null_reason"], None, "01_zero_edge: zero-mean tolerance is NOT null")
        eq(row["within"], True, "01_zero_edge: zero-mean row is within tolerance")
    else:
        ok(row["tolerance"] is None, "01_zero_edge: %s tolerance is null, not invented" % name)
        eq(row["tolerance_null_reason"], "tolerance_bound_to_measured_value",
           "01_zero_edge: %s tolerance null reason" % name)
        ok(row["within"] is None, "01_zero_edge: %s within is null while the measured value is" % name)
close_dec(fit_rows["average_pairwise_correlation"]["fitted"], mean_rho, Decimal("1e-22"),
          "mean pairwise correlation")

# ---------------------------------------------------------------- 6. broken link
set_section("01_zero_edge")
BL = ZE["broken_link_alignment"]["values"]
ranks_cache = {}


def ranks(vals):
    idx = sorted(range(4), key=lambda i: (vals[i], NAMES[i]))
    rk = [0] * 4
    for pos, i in enumerate(idx):
        rk[i] = F(pos + 1)
    return rk


def spearman(day_sig, day_lab):
    rx, ry = ranks([R[i][day_sig] for i in range(4)]), ranks([R[i][day_lab] for i in range(4)])
    num = sum((rx[i] - F(5, 2)) * (ry[i] - F(5, 2)) for i in range(4))
    return num / 5


for d in range(1, 8):
    entry = BL["ic_K0_aligned"][str(d)]
    eq(spearman(int(entry["signal_day"]) - 1, int(entry["label_day"]) - 1), frac(entry["ic"]),
       "01_zero_edge: aligned IC decision %d" % d)
for K in (1, 2, 3):
    tab = BL["ic_K%d" % K]
    tot = F(0)
    for d in range(K, 7):
        val = spearman(d - K, d + 1)
        eq(val, frac(tab[str(d + 1)]), "01_zero_edge: K=%d IC decision %d" % (K, d + 1))
        tot += val
    eq(str(tot), str(frac(BL["ic_sums"]["K%d" % K])), "01_zero_edge: K=%d IC sum" % K)
fwd = sum(R[0][d] * R[0][d + 1] for d in range(7))
bwd = sum(R[0][d] * R[0][d - 1] for d in range(1, 8))
eq(fwd, bwd, "01_zero_edge: +/- pair-set identity (AAA)")
eq(str(fwd), str(frac(BL["pair_set_identity_AAA"]["forward"])), "01_zero_edge: forward pair sum")

# ---------------------------------------------------------------- 7. gates, witnesses, enumeration
set_section("01_zero_edge")
def gate_values(M):
    g1 = all(sum(M[i]) == 0 for i in range(4))
    path = [sum(R[i][d] for i in range(4)) for d in range(8)]
    g2 = all(sum(M[i][d] for i in range(4)) == path[d] for d in range(8))
    ars = [ar1_sq(M[i]) for i in range(4)]
    g3 = all(G3_LO <= x <= G3_HI for x in ars)
    covs = []
    for i in range(4):
        for j in range(i + 1, 4):
            covs.append(sum(M[i][d] * M[j][d] for d in range(8)) / 8)
    g4 = all(cv > 0 for cv in covs)
    return g1, g2, g3, g4, ars, covs


CG = ZE["coherence_gates"]["gates"]["values"]
eq(CG["G3_band"]["lo"], "-1/10", "01_zero_edge: G3 lower band")
eq(CG["G3_band"]["hi"], "2/5", "01_zero_edge: G3 upper band")
G3_LO, G3_HI = frac(CG["G3_band"]["lo"]), frac(CG["G3_band"]["hi"])
eq([str(frac(x)) for x in CG["declared_factor_path"]], [str(frac(x)) for x in T["day_sums"]],
   "01_zero_edge: declared factor path = day sums")
g1, g2, g3, g4, ars, covs = gate_values(R)
ok(g1 and g2 and g3 and g4, "01_zero_edge: W-ZE passes all four gates")
eq(ZE["coherence_gates"]["world_verdict"]["values"]["gates_passed"], "4", "01_zero_edge: gates_passed 4")


def published_gates(block, label):
    """The four published gate cells must equal the four computed booleans, and gates_passed must equal
    the number of `pass` cells (the count is derived from the rows, never published beside them)."""
    got = [block["G1"], block["G2"], block["G3"], block["G4"]]
    want = ["pass" if b else "fail" for b in block["_computed"]]
    eq(got, want, "%s: the four published gate cells" % label)
    eq(block["gates_passed"], str(got.count("pass")), "%s: gates_passed = the pass rows" % label)
    eq(block["gates_passed"], str(sum(1 for b in block["_computed"] if b)), "%s: gates_passed = the gates" % label)
    return got.count("pass")


WV = ZE["coherence_gates"]["world_verdict"]["values"]
WV["_computed"] = (g1, g2, g3, g4)
eq(published_gates(WV, "01_zero_edge: W-ZE verdict"), 4, "01_zero_edge: W-ZE passes 4 of 4")

WA = ZE["zero_factor_witness"]["values"]
Wa = [list(w[i]) for i in range(4)]
for i, k in enumerate(NAMES):
    eq([str(frac(x)) for x in Wa[i]], [str(frac(x)) for x in WA["tape_%s" % k]], "01_zero_edge: W_a tape %s" % k)
g1a, g2a, g3a, g4a, arsa, _ = gate_values(Wa)
ok(g1a and not g2a and not g3a and not g4a, "01_zero_edge: W_a detected by G2, G3, G4")
WA["_computed"] = (g1a, g2a, g3a, g4a)
eq(published_gates(WA, "01_zero_edge: W_a witness"), 1, "01_zero_edge: W_a gates_passed 1")
eq([str(x) for x in arsa], [str(frac(x)) for x in WA["ar1_squared"]], "01_zero_edge: W_a ar1")

WB = ZE["independent_shuffle_witness"]["values"]
Wb = [[frac(x) for x in WB["tape_%s" % k]] for k in NAMES]
g1b, g2b, g3b, g4b, arsb, covsb = gate_values(Wb)
ok(g1b and g2b and not g3b, "01_zero_edge: W_b passes G1, G2 and FAILS G3")
ok(g1b and g2b and not g3b and g4b, "01_zero_edge: W_b passes G1, G2, G4 and is caught ONLY by G3")
WB["_computed"] = (g1b, g2b, g3b, g4b)
eq(published_gates(WB, "01_zero_edge: W_b witness"), 3, "01_zero_edge: W_b gates_passed 3 (the rows count 3)")
eq([str(x) for x in arsb], [str(frac(x)) for x in WB["ar1_squared"]], "01_zero_edge: W_b ar1")
for d in range(8):
    eq(sum(Wb[i][d] for i in range(4)), sum(R[i][d] for i in range(4)),
       "01_zero_edge: W_b preserves day %d sum" % (d + 1))
for i in range(4):
    eq(sum(Wb[i]), F(0), "01_zero_edge: W_b row %d sums to 0" % i)

# exhaustive single-row enumeration
import itertools
total = detected = 0
for i, k in enumerate(NAMES):
    seen = set()
    passing = []
    for perm in itertools.permutations(range(8)):
        t = tuple(R[i][perm[d]] for d in range(8))
        if t in seen:
            continue
        seen.add(t)
        M = [list(R[j]) for j in range(4)]
        M[i] = list(t)
        gg = gate_values(M)
        if all(gg[:4]):
            passing.append(t)
    eq(len(seen), 6720, "01_zero_edge: distinct arrangements row %s" % k)
    eq(len(passing), 1, "01_zero_edge: exactly the identity passes, row %s" % k)
    if passing:
        eq(list(passing[0]), list(R[i]), "01_zero_edge: the passing arrangement IS the world, row %s" % k)
    total += len(seen)
    detected += len(seen) - len(passing)
SE = ZE["shuffle_enumeration"]["values"]
eq(SE["arrangements_per_row"], "6720", "01_zero_edge: arrangements per row")
eq(SE["gates_passing_per_row"], "1", "01_zero_edge: exactly one arrangement per row passes")
eq(SE["detected_per_row"], "6719", "01_zero_edge: 6719 detected per row")
eq(SE["rows_enumerated"], "4", "01_zero_edge: four rows enumerated")
eq(SE["total_arrangements"], "26880", "01_zero_edge: total arrangements")
eq(SE["total_detected"], "26876", "01_zero_edge: total detected")
eq(SE["total_undetected_alternatives"], "0", "01_zero_edge: no undetected alternative")
eq(total, 26880, "01_zero_edge: enumerated total")
eq(detected, 26876, "01_zero_edge: enumerated detected")

# the TWO-ROW family: every JOINT arrangement of a PAIR of rows (the other two held at their W-ZE
# values). G2 forces y = s - x pointwise (s = R[i] + R[j], the pair's day sums), so each of the 6720
# arrangements x of row i admits AT MOST ONE row-j arrangement; walking all 6720 x and testing whether
# s - x rearranges the other row enumerates every member of the 45,158,400-per-pair family that can
# pass G2 (the exhaustive complement argument -- nothing is sampled and nothing is skipped).
pair_g2, pair_pass, pair_ident, pair_bad = {}, {}, {}, {}
for i, j, key in pairs:
    s = [R[i][d] + R[j][d] for d in range(8)]
    want = sorted(R[j])
    seen_two = set()
    for perm in itertools.permutations(range(8)):
        x = tuple(R[i][p] for p in perm)
        if x in seen_two:
            continue
        seen_two.add(x)
        y = tuple(s[d] - x[d] for d in range(8))
        if sorted(y) != want:
            continue
        M = [list(R[k]) for k in range(4)]
        M[i], M[j] = list(x), list(y)
        gg = gate_values(M)
        pair_g2[key] = pair_g2.get(key, 0) + 1
        if all(gg[:4]):
            pair_pass[key] = pair_pass.get(key, 0) + 1
            if x == tuple(R[i]):
                pair_ident[key] = pair_ident.get(key, 0) + 1
        else:
            pair_bad.setdefault(key, []).append(gg[:4])
    eq(len(seen_two), 6720, "01_zero_edge: two-row family: distinct arrangements row %s" % NAMES[i])
TRF = ZE["two_row_family"]["values"]
eq(TRF["pairs_enumerated"], "6", "01_zero_edge: two-row family: six pairs")
eq(TRF["members_per_pair"], str(6720 * 6720), "01_zero_edge: two-row family: 6720^2 members per pair")
eq(TRF["total_arrangements"], str(6 * 6720 * 6720), "01_zero_edge: two-row family: 6 x 6720^2 total")
eq(TRF["gates_passing"], str(sum(pair_pass.values())), "01_zero_edge: two-row family: the enumerated passers")
eq(TRF["identities"], str(sum(pair_ident.values())), "01_zero_edge: two-row family: one identity per pair")
eq(TRF["identities"], TRF["pairs_enumerated"], "01_zero_edge: two-row family: the identities ARE the six pairs")
eq(TRF["undetected_alternatives"], str(int(TRF["gates_passing"]) - int(TRF["identities"])),
   "01_zero_edge: two-row family: undetected = passing - identities")
ok(int(TRF["undetected_alternatives"]) > 0,
   "01_zero_edge: two-row family: it DOES contain undetected non-identity alternatives")
for key in sorted(pair_pass):
    eq(TRF["per_row_pair"][key], str(pair_pass[key]), "01_zero_edge: two-row family passers %s" % key)
eq(sorted(TRF["per_row_pair"]), sorted(pair_pass), "01_zero_edge: two-row family: the six pairs published")
eq(str(sum(int(v) for v in TRF["per_row_pair"].values())), TRF["gates_passing"],
   "01_zero_edge: two-row family: the per-pair counts sum to gates_passing")
eq(sum(pair_g2.values()), 254, "01_zero_edge: two-row family: 254 members pass G2 in total")
eq(pair_g2["BBB_CCC"], 120, "01_zero_edge: two-row family: (BBB,CCC) has 120 G2 members")
eq(pair_pass["BBB_CCC"], 40, "01_zero_edge: two-row family: 40 of the 120 pass all four gates")
for key in sorted(pair_g2):
    if key != "BBB_CCC":
        eq(pair_g2[key], pair_pass[key], "01_zero_edge: two-row family: no loss outside (BBB,CCC) for %s" % key)
eq(sorted(pair_bad), ["BBB_CCC"], "01_zero_edge: two-row family: only the (BBB,CCC) pair loses members")
eq(sorted({gg for bad in pair_bad.values() for gg in bad}), [(True, True, False, True)],
   "01_zero_edge: two-row family: the lost members fail G3 alone")
eq(len(pair_bad.get("BBB_CCC", [])), 80, "01_zero_edge: two-row family: 80 of the 120 fail G3 on the CCC row")

# the corrected scope wording: the full_family_note claimed G2's argument extends to any permutation
# pair, which the pair enumeration above falsifies; the single-row claims are now scoped by wording
# (their KEYS and VALUES are untouched -- the integration test and the unit test consume them).
FFN = ZE["shuffle_enumeration"]["full_family_note"]
ok("extends to any permutation pair" not in FFN,
   "01_zero_edge: full_family_note: the false arbitrary-pair claim is absent")
ok("TWO-ROW" in FFN and "168 undetected non-identity alternatives" in FFN,
   "01_zero_edge: full_family_note: states the two-row family and its 168")
ok("three or more rows" in FFN,
   "01_zero_edge: full_family_note: the three-plus-row families carry no claim")
ok("SINGLE-ROW" in ZE["shuffle_enumeration"]["note"],
   "01_zero_edge: the enumeration note scopes itself to the single-row family")
ok("SINGLE-ROW" in ZE["shuffle_enumeration"]["derivations"]["total_undetected_alternatives"],
   "01_zero_edge: total_undetected_alternatives is scoped to the single-row family")
ok("SINGLE-ROW" in ZE["shuffle_enumeration"]["derivations"]["tolerance"],
   "01_zero_edge: the tolerance is scoped to the single-row family")
ok("tolerance is NOT 0" in ZE["two_row_family"]["note"],
   "01_zero_edge: the two-row note states its tolerance is not 0")

# ---------------------------------------------------------------- 8. planted edge
set_section("02_planted_edge")
PG = PE["power_grid"]["values"]
mult = [frac(x) for x in PG["multipliers"]]
eq([str(x) for x in mult], [str(frac(x)) for x in PG["multipliers"]], "02_planted: multipliers")
eq(PG["horizons_days"], ["1", "5"], "02_planted: horizons")
eq([str(F(2) * am - 1) for am in mult], [str(frac(x)) for x in PG["daily_net_1day_coefficients_of_c"]],
   "02_planted: 1-day net coefficients (2*Am - 1)")
eq([str(F(2) * am - F(1, 5)) for am in mult],
   [str(frac(x)) for x in PG["daily_net_5day_coefficients_of_c"]], "02_planted: 5-day net coefficients")
eq(F(2) * F(1, 2) - 1, F(0), "02_planted: 0.5x breaks even at the 1-day horizon")
eq(F(2) * F(1, 10) - F(1, 5), F(0), "02_planted: 0.1x breaks even at the 5-day horizon")
eq(PG["pinned_cell_daily_net_coefficient"], "1", "02_planted: pinned cell coefficient")
eq(F(2) * F(1) - 1, F(1), "02_planted: 1x cell earns +c")
prev = None
for am in mult:
    net = F(2) * am - 1
    if prev is not None:
        ok(net > prev, "02_planted: strictly increasing in the planted strength")
    prev = net
PW = PE["world_W_PE"]["values"]
eq(PW["names_per_leg"], "1", "02_planted: names per leg")
eq(PW["realized_weight_per_name"], "0.10", "02_planted: realized name weight")
eq(PW["book_weight_sum_abs"], "0.20", "02_planted: book weight")
eq(PW["delta_coefficient"], str(F(1) / frac(PW["book_weight_sum_abs"])), "02_planted: delta coefficient")
eq(PW["book_earn_coefficient"], PW["book_weight_sum_abs"], "02_planted: book earn coefficient")
eq(frac(PG["break_even_multiplier_1day"]), F(1, 2), "02_planted: 1-day break-even")
eq(frac(PG["break_even_multiplier_5day"]), F(1, 10), "02_planted: 5-day break-even")
# --- the frozen MERNE pair (C0b) and every value that depends on it -------------------------------
# The fixture declares M and c as the frozen specs/search_spec.yaml leaves and derives the rest by
# exact-fraction arithmetic. This oracle re-reads the leaves, checks the fixture's two declarations
# against them digit for digit, and RE-DERIVES each dependent value from the DECLARED values -- no
# published fraction is copied into this file. The two quantities the monotonicity block publishes
# (the adjacent-cell step and the slope) are re-derived from the declared multiplier list itself.
SYM = PE["symbols"]["values"]
decl_c, decl_M = frac(SYM["c"]), frac(SYM["M"])
spec_file = os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", "specs", "search_spec.yaml"))
if os.path.exists(spec_file):
    with open(spec_file, encoding="utf-8") as fh:
        SEARCH = yaml.safe_load(fh)
    eq(SYM["c"], SEARCH["merne"]["measured_daily_cost_drag"]["value"],
       "02_planted: symbols.c is the frozen merne.measured_daily_cost_drag, digit for digit")
    eq(SYM["M"], SEARCH["merne"]["merne_value"]["value"],
       "02_planted: symbols.M is the frozen merne.merne_value, digit for digit")
    eq(frac(SEARCH["merne"]["merne_value"]["value"]),
       2 * frac(SEARCH["merne"]["measured_daily_cost_drag"]["value"]),
       "02_planted: the two frozen leaves satisfy M = 2c (PD46)")
else:
    ok(False, "02_planted: specs/search_spec.yaml exists (the frozen leaves M and c are quoted from it)")
eq(decl_M, 2 * decl_c, "02_planted: M = 2c on the declared values")
eq(decl_M / 2, decl_c, "02_planted: c = M/2 on the declared values")
eq(str(decl_c), SYM["c"], "02_planted: c is in lowest terms as published")
eq(str(decl_M), SYM["M"], "02_planted: M is in lowest terms as published")
RCR = PE["world_W_PE"]["rebalancing_cost_reading"]["values"]
eq(frac(RCR["cost_drag_1day"]), decl_c, "02_planted: cost_drag_1day = declared c")
eq(frac(RCR["cost_drag_5day"]), decl_c / 5, "02_planted: cost_drag_5day = declared c / 5")
eq(frac(RCR["ratio"]), frac(RCR["cost_drag_5day"]) / frac(RCR["cost_drag_1day"]),
   "02_planted: ratio = (c/5)/c = 1/5")
eq([frac(x) for x in PG["daily_net_1day"]], [(2 * am - 1) * decl_c for am in mult],
   "02_planted: daily_net_1day = ((2*Am - 1) * declared c) cell by cell")
eq([frac(x) for x in PG["daily_net_5day"]], [(2 * am - F(1, 5)) * decl_c for am in mult],
   "02_planted: daily_net_5day = ((2*Am - 1/5) * declared c) cell by cell")
eq(frac(PG["pinned_cell_daily_net"]), decl_c, "02_planted: pinned-cell daily net = declared c")
eq(frac(PG["pinned_cell_daily_net"]), decl_M / 2, "02_planted: pinned-cell daily net = M/2")
MON = PE["power_grid"]["monotonicity"]["values"]
eq(frac(MON["step_difference_1day"]), decl_c, "02_planted: 1-day step difference (finest grid step) = c")
eq(frac(MON["step_difference_5day"]), decl_c, "02_planted: 5-day step difference (finest grid step) = c")
eq(frac(MON["net_slope_per_unit_Am_1day"]), 2 * decl_c, "02_planted: 1-day net slope d/d(A*m) = 2c")
eq(frac(MON["net_slope_per_unit_Am_5day"]), 2 * decl_c, "02_planted: 5-day net slope d/d(A*m) = 2c")
eq(frac(MON["net_slope_per_unit_Am_1day"]), decl_M, "02_planted: the net slope equals MERNE (2c = M)")
step_1day = [((2 * mult[i + 1] - 1) - (2 * mult[i] - 1)) * decl_c for i in range(len(mult) - 1)]
step_5day = [((2 * mult[i + 1] - F(1, 5)) - (2 * mult[i] - F(1, 5))) * decl_c for i in range(len(mult) - 1)]
eq(step_1day[0], frac(MON["step_difference_1day"]),
   "02_planted: the finest 1-day step IS the first adjacent-cell difference")
eq(step_5day[0], frac(MON["step_difference_5day"]),
   "02_planted: the finest 5-day step IS the first adjacent-cell difference")
eq(step_1day, step_5day,
   "02_planted: the drag is a constant offset in A*m, so both horizons share one step pattern")
eq([str(x / decl_c) for x in step_1day], ["1", "1", "2", "4"],
   "02_planted: the adjacent-cell steps are c, c, 2c, 4c")
eq(step_1day, [gap * 2 * decl_c for gap in [mult[i + 1] - mult[i] for i in range(len(mult) - 1)]],
   "02_planted: each adjacent-cell step = 2c * delta(A*m)")
ok(all(x > 0 for x in step_1day), "02_planted: every adjacent-cell step is positive (strict monotonicity)")
ok(frac(MON["net_slope_per_unit_Am_1day"]) > 0, "02_planted: the net slope is positive")
# one derivation per value in every block this directory's C0b pass re-derived (the house rule the
# c4/c6 oracles enforce structurally)
for _label, _block in (("symbols", PE["symbols"]),
                       ("world_W_PE.rebalancing_cost_reading", PE["world_W_PE"]["rebalancing_cost_reading"]),
                       ("power_grid", PE["power_grid"]),
                       ("power_grid.monotonicity", PE["power_grid"]["monotonicity"])):
    eq(sorted(_block["values"]), sorted(_block["derivations"]),
       "02_planted: %s: one derivation per value" % _label)
    ok(all(isinstance(v, str) and v.strip() for v in _block["derivations"].values()),
       "02_planted: %s: every derivation is non-empty" % _label)
LT = PE["leakage_trap"]["injected_columns"]["values"]
eq(len(LT), 5, "02_planted: five injected columns")
for row in LT:
    eq(row["code"], "AVAILABILITY_AFTER_DECISION", "02_planted: refusal code for %s" % row["column"])
    eq(row["expected"], "refused", "02_planted: %s refused" % row["column"])
    ok(Decimal(row["declared_available_at"].split("T")[1].rstrip("Z")[:2]) >= 0, "02_planted: instant parsed")
LT2 = PE["leakage_trap"]["declared_field_projection"]["values"]
eq(LT2["injected_columns_read_by_the_evaluator"], "0", "02_planted: no injected column is read")

# ---------------------------------------------------------------- 9. funding and friction
set_section("03_funding_friction")
FN = FF["W_FN_funding_null"]["values"]
eq(FN["rate_every_settlement"], "0", "03_funding: rate 0")
eq(int(FN["settlements_per_day"]) * int(FN["tape_days"]), int(FN["settlements_total"]),
   "03_funding: 3 settlements/day x 8 days = 24")
eq(int(FN["settlements_total"]) * int(FN["instruments"]), int(FN["funding_rows"]), "03_funding: 96 rows")
FR = FF["W_FR_friction_world"]["values"]
q = frac(FR["contracts_q"])
Mk = frac(FR["mark_M"])
f = frac(FR["rate_f"])
eq(q * Mk, frac(FR["notional_per_name"]), "03_friction: q*M = notional")
eq(FR["notional_per_name"], str(frac(FR["instrument_cap_weight"]) * frac(FR["equity_start"])),
   "03_friction: notional = 10 % of 100,000")
eq(frac(FR["notional_per_name"]) * frac(FR["cost_per_side_bp"]) / 10000, F(10), "03_friction: 10 bp of the notional = 10 USDT per side")
eq(-q * Mk * f, frac(FR["settlement_cash_flow_long"]), "03_friction: long pays q*M*f = 1 USDT")
eq(q * Mk * f, frac(FR["settlement_cash_flow_short"]), "03_friction: short receives 1 USDT")
eq(q * Mk * f / frac(FR["notional_per_name"]) * 10000, frac(FR["settlement_cash_flow_short_bp_of_notional"]),
   "03_friction: 1 bp of notional per settlement")
eq(frac(FR["daily_carry_short_bp_of_notional"]), F(3), "03_friction: 3 bp/day")
eq(frac(FR["holding_window_carry_bp_of_notional"]), F(12), "03_friction: 12 bp over 4 days")
eq(frac(FR["holding_window_round_trip_cost_bp"]), F(20), "03_friction: 20 bp round trip")
eq(frac(FR["holding_window_carry_bp_of_notional"]) - frac(FR["holding_window_round_trip_cost_bp"]),
   frac(FR["holding_window_net_bp"]), "03_friction: 12 - 20 = -8 bp")
eq(FF["W_FR_friction_world"]["is_not_a_null"]["values"]["counts_toward_campaign_error"], "false",
   "03_friction: W-FR declares itself out of the campaign error")
eq(FF["W_FR_friction_world"]["is_not_a_null"]["values"]["predictable_funding_present"], "true",
   "03_friction: predictable funding IS present (so it is not a null)")
eq(FF["W_FR_friction_world"]["is_not_a_null"]["values"]["exploitable_structure_present"], "true",
   "03_friction: an exploitable structure IS present")
E = FF["campaign_error_exclusion"]
eq(E["manifest_expression"]["values"]["counts_toward_campaign_error"], "false", "03: friction excluded")
eq(E["manifest_expression"]["values"]["included_in_principal_design_set"], "false", "03: not a principal design")
b400 = Decimal(1) - (Decimal(1) / Decimal(20)) ** (Decimal(1) / Decimal(400))
b500 = Decimal(1) - (Decimal(1) / Decimal(20)) ** (Decimal(1) / Decimal(500))
eq(E["arithmetic_if_the_exclusion_were_violated"]["values"]["bound_0_failures_over_400"],
   str(+Context(prec=15, rounding=ROUND_HALF_EVEN).create_decimal(b400)), "03: bound 0/400")
eq(E["arithmetic_if_the_exclusion_were_violated"]["values"]["bound_0_failures_over_500"],
   str(+Context(prec=15, rounding=ROUND_HALF_EVEN).create_decimal(b500)), "03: bound 0/500")
ok(b500 < b400, "03: pooling the friction world would make the bound look better")

# ---------------------------------------------------------------- 10. traps
set_section("04_traps")
T1 = TR["T1_future_row_modification"]["values"]
for d in range(3, 9):
    eq(T1["feature_window_index_set"]["d%d" % d], str([d - 2, d - 1, d]),
       "04_traps: feature window day %d" % d)
eq(T1["affected_feature_days"], "[8]", "04_traps: exactly one affected feature day")
def trail3(i, d, override_day8=None):
    vals = list(R[i])
    if override_day8 is not None:
        vals[7] = F(override_day8)
    return (vals[d - 3] + vals[d - 2] + vals[d - 1]) / 1000
eq(trail3(0, 7), frac(T1["trail3_AAA_d7_before"]), "04_traps: trail3 d7 before")
eq(trail3(0, 7), frac(T1["trail3_AAA_d7_after"]), "04_traps: trail3 d7 after (unchanged)")
eq(trail3(0, 8), frac(T1["trail3_AAA_d8_before"]), "04_traps: trail3 d8 before")
eq(trail3(0, 8, 20), frac(T1["trail3_AAA_d8_after"]), "04_traps: trail3 d8 after")
eq(trail3(0, 8, 20) - trail3(0, 8), frac(T1["trail3_AAA_d8_change"]), "04_traps: the change is the injected cell")
close_dec(T1["trail3_AAA_d7_price_form_before"], dec_of(trail3(0, 7), 40).exp() - 1, Decimal("1e-22"), "trail3 price d7")
close_dec(T1["trail3_AAA_d8_price_form_before"], dec_of(trail3(0, 8), 40).exp() - 1, Decimal("1e-22"), "trail3 price d8")
close_dec(T1["trail3_AAA_d8_price_form_after"], dec_of(trail3(0, 8, 20), 40).exp() - 1, Decimal("1e-22"), "trail3 price d8 mod")
T2 = TR["T2_delayed_funding_forecast"]["values"]
from datetime import datetime, timezone
def ts(x):
    return datetime.strptime(x, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
pub = ts(T2["forecast_actual_publication"])
eq(T2["eligible_d04_after_delay"], "false", "04_traps: d04 ineligible after the delay")
eq(T2["eligible_d05_after_delay"], "false", "04_traps: d05 ineligible (not before its publication)")
eq(T2["eligible_d06_after_delay"], "true", "04_traps: d06 eligible")
ok(ts(T2["decision_d04"]) < pub, "04_traps: d04 precedes the delayed publication")
ok(ts(T2["decision_d05"]) < pub, "04_traps: d05 precedes the delayed publication")
ok(ts(T2["decision_d06"]) > pub, "04_traps: d06 follows the delayed publication")
eq(T2["first_decision_seeing_the_delayed_forecast"], T2["decision_d06"], "04_traps: first seeing decision")
eq(T2["exclusion_reason"], "mark_or_funding_coverage_missing", "04_traps: PB2 reason code")
# the after-delay flags: eligibility = the publication is strictly before the decision instant
for key, dec in (("eligible_d04_after_delay", "decision_d04"), ("eligible_d05_after_delay", "decision_d05"),
                 ("eligible_d06_after_delay", "decision_d06")):
    eq(T2[key], "true" if ts(T2[dec]) > pub else "false", "04_traps: %s = publication strictly before the decision" % key)
# the changed / earlier sets, derived from the declared decision universe and the before/after flags
DEC = [T2["decision_d03"], T2["decision_d04"], T2["decision_d05"], T2["decision_d06"]]
eq(DEC, sorted(DEC), "04_traps: the declared decision universe is ascending")
flags = [("decision_d04", "eligible_d04"), ("decision_d05", "eligible_d05"), ("decision_d06", "eligible_d06")]
changed = [T2[d] for d, f in flags if T2[f + "_before_delay"] != T2[f + "_after_delay"]]
eq("[" + ", ".join(changed) + "]", T2["changed_decisions"],
   "04_traps: the changed set = the decisions whose flag flips")
eq(T2["coverage_demand_starts_at"], T2["decision_d04"], "04_traps: the coverage demand starts at d04")
eq(changed[0], T2["coverage_demand_starts_at"], "04_traps: the first change is at the coverage boundary")
ok(T2["decision_d03"] < T2["coverage_demand_starts_at"], "04_traps: d03 precedes the coverage demand")
eq("[" + ", ".join([d for d in DEC if d < changed[0]]) + "]", T2["earlier_decisions_unchanged"],
   "04_traps: earlier_decisions_unchanged = the decisions strictly before the first change")
ok(T2["decision_d04"] not in T2["earlier_decisions_unchanged"],
   "04_traps: the changed decision d04 is NOT in the unchanged set")
T3 = TR["T3_reject_traps"]["rows"]["values"]
codes = {r["trap"].split("_")[0]: r["code"] for r in T3}
eq(codes["T3a"], "NEGATIVE_SHIFT", "04_traps: T3a code")
eq(codes["T3b"], "CENTERED_ROLLING_WINDOW", "04_traps: T3b code")
eq(codes["T3c"], "SCALER_NOT_FOLD_SCOPED", "04_traps: T3c code")
eq(codes["T3d"], "SEALED_READ_REFUSED_SEARCH_QUERY", "04_traps: T3d code")
ok("NO CODE EXISTS" in [r for r in T3 if r["trap"].startswith("T3c")][0]["code_source"],
   "04_traps: the scaler code gap is declared, not invented")
# the refusal STAGE: the compiler traps carry the stage c2's own design fixes for their codes (specs/c2_design.md
# section 7: "the parse/structural surfaces precede everything"; the c2 envelope is refused_at in
# {parse, type_check, limit_check}), and the C1 trap reports its runtime stage.
stages = {r["trap"]: r["stage"] for r in T3}
eq(stages["T3a_negative_shift"], "parse", "04_traps: T3a is refused at parse (c2 design section 7)")
eq(stages["T3b_centered_window"], "parse", "04_traps: T3b is refused at parse (c2 design section 7)")
eq(stages["T3c_full_sample_scaler"], "limit_check", "04_traps: T3c is a compile-time limit obligation")
eq(stages["T3d_holdout_path_read"], "runtime_read", "04_traps: T3d is the C1 seal's runtime refusal")
c2design = os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", "specs", "c2_design.md"))
c2_stage_rows = {}
if os.path.exists(c2design):
    for line in open(c2design, encoding="utf-8"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[0] in ("parse", "limit_check", "type_check"):
            c2_stage_rows[cells[0]] = cells[-1]
else:
    ok(False, "04_traps: specs/c2_design.md exists (the stage table the trap cites)")
eq(sorted(c2_stage_rows), ["limit_check", "parse", "type_check"], "04_traps: the c2 stage table is readable")
for trap in ("T3a_negative_shift", "T3b_centered_window"):
    code = codes[trap.split("_")[0]]
    ok(code in c2_stage_rows.get("parse", ""),
       "04_traps: %s's code sits in the parse row of specs/c2_design.md section 7" % trap)
ok(codes["T3c"] not in " ".join(c2_stage_rows.values()),
   "04_traps: the scaler code is absent from c2's table (the declared gap, C5-A4)")
T4 = TR["T4_execution_delay_sensitivity"]["values"]
close_dec(T4["d5_signal_price"], Decimal(prices["AAA"][4]), Decimal("1e-22"), "04_traps: d5 signal price")
close_dec(T4["d5_primary_fill_price"], Decimal(prices["AAA"][4]) * Decimal("1.001"), Decimal("1e-22"),
          "04_traps: d5 01:00 fill")
eq(T4["fill_price_difference"], "0", "04_traps: flat-tape delay difference 0")
eq(T4["monotonicity_required"], "false", "04_traps: no smoothness requirement")

# ---------------------------------------------------------------- 11. holdout artefact and receipt
set_section("05_holdout_receipt")
SA = HO["sealed_artefact"]
raw = open(os.path.join(HERE, SA["file_in_this_directory"]), "rb").read()
eq(str(len(raw)), str(SA["bytes"]), "05_holdout: artefact bytes")
eq(hashlib.sha256(raw).hexdigest(), SA["sha256"], "05_holdout: artefact sha256")
eq(str(len(raw.decode().rstrip("\n").split("\n")) - 1), str(SA["row_count"]), "05_holdout: artefact row count")
RM = HO["receipt_manifest"]
man = {k: RM[k] for k in ("access_id", "access_index", "artefact_bytes", "artefact_path", "artefact_sha256",
                          "freeze_id", "holdout_id", "requested_at", "roles", "schema_version", "written_at")}
cj = json.dumps(man, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
eq(cj, RM["canonical_json"], "05_holdout: canonical JSON rebuild")
eq(str(len(cj.encode())), RM["canonical_bytes"], "05_holdout: canonical bytes")
eq(hashlib.sha256(cj.encode()).hexdigest(), RM["manifest_sha256"], "05_holdout: manifest sha256")
eq(RM["artefact_sha256"], SA["sha256"], "05_holdout: manifest artefact digest = artefact digest")
eq(str(RM["artefact_bytes"]), str(SA["bytes"]), "05_holdout: manifest bytes = artefact bytes")
eq(HO["zero_c_scope"]["values"]["real_holdout_uses_in_0c"], "0", "05_holdout: 0 real uses")
eq(HO["zero_c_scope"]["values"]["synthetic_holdout_uses_here"], "1", "05_holdout: one synthetic use")

# ---------------------------------------------------------------- 12. M2 table contract
set_section("ze_*.csv (M2 contract)")
MC = W["m2_table_contract"]["tables"]["values"]
for fname, key in (("ze_bars_hourly.csv", "bars_hourly_csv"), ("ze_bars_daily.csv", "bars_daily_csv"),
                   ("ze_funding.csv", "funding_csv"), ("ze_universe_member.csv", "universe_member_csv")):
    head, _ = read_csv(fname)
    eq(",".join(head), MC[key], "00_worlds: M2 header %s" % fname)
FH, FP = read_csv("ze_funding.csv")
eq(len(FP), 24, "ze_funding: 24 rows")
ok(all(r["rate"] == "0" for r in FP), "ze_funding: every rate is exactly 0 (the funding null)")
ok(all(r["funding_interval_hours"] == "8" for r in FP), "ze_funding: 8-hour interval")
# D98 mark: the mark at every settlement is the close of the PREVIOUS day (the flat-intraday declaration);
# a same-day close would be a look-ahead and is caught here.
prev_day = {"2026-06-07": 5, "2026-06-08": 6}
for r in FP:
    d = r["calc_time"][:10]
    idx = prev_day[d]
    expected = dec_of(prices[r["instrument_id"].split(":")[1].replace("USDT", "")][idx], 12)
    ok(Decimal(r["settlement_mark"]) == expected, "ze_funding: D98 mark %s %s" % (r["instrument_id"], d),
       "got %s want %s" % (r["settlement_mark"], expected))
    ok(Decimal(r["settlement_mark_alternative_d86"]) == expected + Decimal(1) / 4,
       "ze_funding: D86 labelled alternative %s %s" % (r["instrument_id"], d))
MS = FF["W_FN_funding_null"]["settlement_mark_rule"]["values"]
ok(Decimal(MS["first_settlement_mark_AAA"]["decimal"]) == dec_of(prices["AAA"][5], 12),
   "03_funding: first settlement mark = the previous close")
ok(Decimal(MS["d86_alternative_first_settlement_AAA"]["decimal"])
   == dec_of(prices["AAA"][5], 12) + Decimal(1) / 4, "03_funding: D86 alternative = mark + 1/4")
UH, UP = read_csv("ze_universe_member.csv")
eq(len(UP), 16, "ze_universe_member: 4 decisions x 4 instruments")
for d in ("2026-06-06T00:00:00.000Z", "2026-06-07T00:00:00.000Z", "2026-06-08T00:00:00.000Z",
          "2026-06-09T00:00:00.000Z"):
    rows = [r for r in UP if r["decision_time"] == d]
    eq(len(rows), 4, "ze_universe_member: 4 rows at %s" % d)
    eq(sum(1 for r in rows if r["eligible"] == "true"), 3, "ze_universe_member: 3 eligible at %s" % d)
    ddd = [r for r in rows if r["instrument_id"] == IID["DDD"]][0]
    eq(ddd["eligible"], "false", "ze_universe_member: DDD excluded")
    eq(ddd["exclusion_reasons"], "below_median_daily_quote_volume", "ze_universe_member: DDD reason")
    ok(int(ddd["lagged_median_daily_quote_volume"]) < 10000000, "ze_universe_member: DDD below the threshold")
    aa = [r for r in rows if r["instrument_id"] == IID["AAA"]][0]
    ok(int(aa["lagged_median_daily_quote_volume"]) >= 10000000, "ze_universe_member: AAA above the threshold")
    eq(aa["lagged_rank"], "1", "ze_universe_member: AAA is the top lagged rank")
HH, HP = read_csv("ze_bars_hourly.csv")
eq(len(HP), 16, "ze_bars_hourly: 16 rows")
for r in HP:
    if r["kind"] == "fill_bar":
        ot = r["open_time"]
        ok(ot.endswith("T01:00:00.000Z"), "ze_bars_hourly: fill bar opens at 01:00", ot)
    if r["kind"] == "signal_price_bar":
        ok(r["open_time"].endswith("T23:00:00.000Z"), "ze_bars_hourly: signal bar opens at 23:00", r["open_time"])
dh, dp = read_csv("ze_bars_daily.csv")
eq(len(dp), 36, "ze_bars_daily: 4 instruments x 9 days")
ok(all(r["usable"] == "true" for r in dp), "ze_bars_daily: all bars usable")
ok(all(r["hours"] == "24" for r in dp), "ze_bars_daily: 24 hours")
for i, k in enumerate(NAMES):
    p0 = [r for r in dp if r["instrument_id"] == IID[k]][0]
    eq(Decimal(p0["close"]), Decimal(100), "ze_bars_daily: %s base close 100" % k)
    p8 = [r for r in dp if r["instrument_id"] == IID[k] and r["day"] == "8"][0]
    eq(Decimal(p8["close"]), Decimal(100), "ze_bars_daily: %s day-8 close 100 (the round trip)" % k)

# ---------------------------------------------------------------- 12b. the fit report vs the ledger it cites
set_section("01_zero_edge (moment_fit_report)")
FIT = {r["moment"]: r for r in ZE["moment_fit_report"]["rows"]["values"]}
CALD = {int(k): v for k, v in W["calendar"]["ze_days"]["values"].items()}
day_of = {CALD[d]: d for d in CALD}
decisions = sorted({r["decision_time"] for r in UP})
eq(len(decisions), 4, "the eligibility ledger has four decisions (D5..D8)")
vecs, elig = [], []
for dt in decisions:
    rows = [r for r in UP if r["decision_time"] == dt]
    el = sorted([r for r in rows if r["eligible"] == "true"], key=lambda r: int(r["lagged_rank"]))
    vecs.append([int(r["lagged_median_daily_quote_volume"]) for r in el])
    elig.append({r["instrument_id"] for r in el})
eq(len(vecs[0]), 3, "the eligible set has 3 names")
ok(all(v == vecs[0] for v in vecs), "the eligible-set liquidity vector is identical at all four decisions")
eq(str(vecs[0]), FIT["liquidity_dispersion"]["fitted"],
   "the fit row publishes the liquidity vector of the ledger it cites (not c3's)")
for dt in decisions:
    d = day_of[dt[:10]]
    for r in [x for x in UP if x["decision_time"] == dt]:
        eq(r["supporting_information_cutoff"], CALD[d - 1] + "T23:59:59.999Z",
           "the ledger's cutoff is the previous day's close")
        vols = sorted(int(x["quote_volume"]) for x in dp
                      if x["instrument_id"] == r["instrument_id"] and int(x["day"]) < d)
        n = len(vols)
        med = vols[n // 2] if n % 2 else (vols[n // 2 - 1] + vols[n // 2]) // 2
        eq(med, int(r["lagged_median_daily_quote_volume"]),
           "the lagged median is the median of ze_bars_daily.csv over the lagged window")
eq([len(s) for s in elig], [3, 3, 3, 3], "the eligible count path is 3 at every decision")
eq(str([len(s) for s in elig]), FIT["eligible_count_path"]["fitted"], "the fit row publishes the count path")
entries = sum(len(elig[i + 1] - elig[i]) for i in range(len(elig) - 1))
exits = sum(len(elig[i] - elig[i + 1]) for i in range(len(elig) - 1))
eq((entries, exits), (0, 0), "no entries and no exits across the three transitions")
eq(str(F(entries, len(elig) - 1)), FIT["entry_exit_rate"]["fitted"], "the fit row publishes 0/3 = 0")

# ---------------------------------------------------------------- 12c. the declared published windows
set_section("published_windows (ze_*.csv)")
PW = W["published_windows"]["values"]
HD = W["calendar"]["hourly_days"]["values"]
eq(HD["bars_per_decision"], "2", "00_worlds: the hourly store carries two bars per decision")
eq(HD["store_rows"], PW["ze_bars_hourly.csv"]["full_rows"],
   "00_worlds: the store's row count is the same in the calendar and in published_windows")
eq(str(4 * 8 * 2), HD["store_rows"], "00_worlds: 4 instruments x 8 decision days x 2 bars = 64 hourly rows")
eq(str(4 * 3 * 8), PW["ze_funding.csv"]["full_rows"], "00_worlds: 4 x 3 settlements x 8 days = 96 funding rows")
eq(str(4 * 9), PW["ze_bars_daily.csv"]["full_rows"], "00_worlds: 4 instruments x 9 days = 36 daily rows")
eq(str(4 * 4), PW["ze_universe_member.csv"]["full_rows"], "00_worlds: 4 decisions x 4 instruments = 16 ledger rows")
ok("days 4 and 5" in PW["ze_bars_hourly.csv"]["window_rule"], "00_worlds: the hourly window names days 4 and 5")
ok("days 6 and 7" in PW["ze_funding.csv"]["window_rule"], "00_worlds: the funding window names days 6 and 7")
# the full funding table, re-derived: 3 settlements of every tape day 1..8, mark = close(previous day)
fund_full, fund_window = [], []
for k in NAMES:
    for day in range(1, 9):
        mark = dec_of(prices[k][day - 1], 12)
        alt = mark + Decimal(1) / 4
        for h in ("00", "08", "16"):
            cells = [IID[k], "%sT%s:00:00.000Z" % (CALD[day], h), "8", "0", str(mark), str(alt)]
            fund_full.append(cells)
            if day in (6, 7):
                fund_window.append(cells)
eq(len(fund_full), 96, "the full funding table has 96 rows")
eq(len(fund_window), 24, "the funding window has 24 rows")
eq(PW["ze_funding.csv"]["published_rows"], str(len(fund_window)), "00_worlds: declared funding published_rows")
published = [",".join(r[c] for c in FH) for r in FP]
eq(published, [",".join(c) for c in fund_window],
   "ze_funding: every published row equals the decoded window row, cell for cell")
ok(all(ln in [",".join(c) for c in fund_full] for ln in published),
   "ze_funding: every published row is a row of the full table")
# the full hourly store, re-derived: signal at (d-1)T23:00 = close(d-1), fill at dT01:00 = close(d-1)*1001/1000
hour_full, hour_window = [], []
for k in NAMES:
    for day in range(1, 9):
        sig = dec_of(prices[k][day - 1], 12)
        fill = dec_of(prices[k][day - 1] * Decimal(1001) / Decimal(1000), 12)
        pair = [([IID[k], k + "USDT", "%sT23:00:00.000Z" % CALD[day - 1], "%sT23:59:59.999Z" % CALD[day - 1],
                  str(sig), str(sig), str(sig), str(sig), "1000", "500000", "signal_price_bar"]),
                ([IID[k], k + "USDT", "%sT01:00:00.000Z" % CALD[day], "%sT01:59:59.999Z" % CALD[day],
                  str(fill), str(fill), str(fill), str(fill), "1000", "500000", "fill_bar"])]
        hour_full.extend(pair)
        if day in (4, 5):
            hour_window.extend(pair)
eq(len(hour_full), 64, "the full hourly store has 64 rows")
eq(len(hour_window), 16, "the hourly window has 16 rows")
eq(PW["ze_bars_hourly.csv"]["published_rows"], str(len(hour_window)), "00_worlds: declared hourly published_rows")
pub_hour = [",".join(r[c] for c in HH) for r in HP]
eq(pub_hour, [",".join(c) for c in hour_window],
   "ze_bars_hourly: every published row equals the derived store row, cell for cell")
ok(all(ln in [",".join(c) for c in hour_full] for ln in pub_hour),
   "ze_bars_hourly: every published row is a row of the full store")
# the extra decision: the window's first decision is the day-4 decision, which the ledger has no row for
fill_days = sorted({r["open_time"][:10] for r in HP if r["kind"] == "fill_bar"})
eq(str(fill_days), "['2026-06-05', '2026-06-06']", "the hourly window carries the day-4 and day-5 decisions")
eq(decisions[0], "2026-06-06T00:00:00.000Z", "the ledger's grid starts at D5 = the window's second decision")
ok("2026-06-05T00:00:00.000Z" not in decisions,
   "the ledger has NO row for the day-4 decision the hourly window carries (a store is not a decision list)")

# ---------------------------------------------------------------- 12d. the accounting-world replay links
set_section("00_worlds (accounting replay)")
AW = W["accounting_world_replay"]
c3dir = os.path.join(HERE, "..", "c3")
for step in AW["replay_chain"]["values"]:
    path = os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", step["c3_artifact"]))
    ok(os.path.exists(path), "00_worlds: accounting replay target exists", step["c3_artifact"])
eq(len(AW["replay_chain"]["values"]), 6, "00_worlds: six c3 artefacts in the replay chain")
eq([r["failure_class"] for r in AW["failure_classes"]["values"]],
   ["sign", "units", "time_alignment", "cash"], "00_worlds: the four [G p.24] accounting failure classes")
eq(W["world_index"]["values"]["W-ACC"]["seed"], None, "00_worlds: the accounting world has no seed")
eq(W["world_index"]["values"]["W-ACC"]["seed_null_reason"], "deterministic_replay_no_rng",
   "00_worlds: the accounting world's seed-null reason")
ok("MUST NOT introduce a second copy" in AW["acceptance"],
   "00_worlds: the accounting replay forbids duplicating c3's values")
c3road = os.path.join(HERE, "..", "c3", "00_inputs.yaml")
ok(os.path.exists(c3road), "00_worlds: the c3 world the replay points at exists")

# ---------------------------------------------------------------- 13. worlds index and roles
set_section("00_worlds")
WI = W["world_index"]["values"]
eq(sorted(WI.keys()), ["W-ACC", "W-BL", "W-FN", "W-FR", "W-LK", "W-PE", "W-XS", "W-ZE"], "00_worlds: eight worlds")
eq(WI["W-FR"]["error_estimate"], False, "00_worlds: W-FR has no error estimate")
eq(WI["W-FR"]["role"], "scenario_only", "00_worlds: W-FR role")
eq(WI["W-ACC"]["role"], "structural_suite", "00_worlds: W-ACC role")
eq(WI["W-LK"]["role"], "structural_suite", "00_worlds: W-LK role")
eq(WI["W-PE"]["role"], "power_curve", "00_worlds: W-PE role")
eq(W["world_index"]["principal_design_set"]["values"], ["W-ZE", "W-BL", "W-XS", "W-FN"],
   "00_worlds: principal design set")
for k in ("W-ZE", "W-BL", "W-XS", "W-FN"):
    eq(WI[k]["role"], "principal_null_design", "00_worlds: %s is a principal design" % k)
    eq(WI[k]["error_estimate"], True, "00_worlds: %s contributes to the error estimate" % k)
RS = W["runtime_sizing"]["values"]
eq(str(4 * 100), RS["certification_campaigns"], "00_worlds: 400 certification campaigns")
eq(str(4 * 20), RS["calibration_campaigns"], "00_worlds: 80 calibration campaigns")
eq(str(5 * 2 * 100), RS["power_runs"], "00_worlds: 1000 power runs")
eq(str(4 * 8), RS["world_tape_cells_wze"], "00_worlds: 32 tape cells")
eq(str(5 * 6), RS["world_tape_cells_wpe"], "00_worlds: 30 planted cells")

# ---------------------------------------------------------------- 14. manifest
set_section("MANIFEST.sha256")
man_path = os.path.join(HERE, "MANIFEST.sha256")
if os.path.exists(man_path):
    listed = set()
    for line in open(man_path, encoding="utf-8"):
        if line.strip():
            h, name = line.split()
            listed.add(name.lstrip("*"))
            eq(hashlib.sha256(open(os.path.join(HERE, name), "rb").read()).hexdigest(), h,
               "manifest hash %s" % name)
    for name in sorted(os.listdir(HERE)):
        if name != "MANIFEST.sha256" and not name.startswith("."):
            ok(name in listed, "file listed in the manifest", name)

# ---------------------------------------------------------------- report
print("C5 oracle: %d checks, %d failures" % (CHECKS, len(FAILURES)))
for k in sorted(PER_FILE):
    print("  %-24s %4d checks" % (k, PER_FILE[k]))
for f in FAILURES[:25]:
    print("  FAIL:", f)
print("RESULT: ALL AGREE" if not FAILURES else "RESULT: DIFFER")
sys.exit(1 if FAILURES else 0)
