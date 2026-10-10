#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""INDEPENDENT ORACLE for the PB4 hand fixtures (tests/fixtures/hand/pb4/).

Re-derives every published number of 01-07 from the raw CSV/YAML inputs with stdlib + PyYAML only.
Imports no project code and nothing from build_fixture.py; the re-derivation below was written as a
separate implementation (plain dicts and functions against the generator's classes).  Prints
`PB4 oracle: N checks, M failures` and RESULT: ALL AGREE / DIFFER (non-zero exit on DIFFER).

Run:  python3 verify_oracle.py
"""
from __future__ import annotations

import csv
import hashlib
import os
from decimal import Decimal, getcontext, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
getcontext().prec = 160
CHECKS = 0
FAILURES = []
HOUR_MS = 3600000
N_HOURS = 744
WIN = 720


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def fstr(x) -> str:
    x = F(x)
    return str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}"


def dec_str(x):
    x = F(x)
    den = x.denominator
    for p in (2, 5):
        while den % p == 0:
            den //= p
    d = Decimal(x.numerator) / Decimal(x.denominator)
    if den == 1:
        return format(d.normalize(), "f")
    q = d.quantize(Decimal(1).scaleb(d.adjusted() - 15 + 1), rounding=ROUND_HALF_EVEN)
    return format(q, "f")


def sig25(d: Decimal) -> str:
    if d == 0:
        return "0"
    return format(d.quantize(Decimal(1).scaleb(d.adjusted() - 25 + 1), rounding=ROUND_HALF_EVEN), "f")


def rad_split(x):
    """sqrt(x) = coeff * sqrt(rad) using a prime-exponent decomposition of n*d."""
    x = F(x)
    m = x.numerator * x.denominator
    factors = {}
    v = m
    p = 2
    while p * p <= v:
        while v % p == 0:
            factors[p] = factors.get(p, 0) + 1
            v //= p
        p += 1
    if v > 1:
        factors[v] = factors.get(v, 0) + 1
    square, rest = 1, 1
    for p, e in factors.items():
        square *= p ** (e // 2)
        if e % 2:
            rest *= p
    return F(square, x.denominator), F(rest)


def rad_decimal(coeff: F, radicand: F) -> str:
    c = Decimal(coeff.numerator) / Decimal(coeff.denominator)
    r = (Decimal(radicand.numerator) / Decimal(radicand.denominator)).sqrt()
    return sig25(c * r)


def expect_number(node, value, where):
    if not isinstance(node, dict):
        check(False, f"{where}: expected a number object, got {node!r}")
        return
    if not str(node.get("derivation", "")).strip():
        check(False, f"{where}: number without a derivation")
        return
    v = F(value)
    if "fraction" in node:
        if F(node["fraction"]) != v:
            check(False, f"{where}: fraction {node['fraction']} != recomputed {fstr(v)}")
        else:
            check(True, where)
        if node.get("decimal_is_exact") and dec_str(v) != str(node["decimal"]):
            check(False, f"{where}: exact decimal {node['decimal']} != {dec_str(v)}")
    elif "radical" in node:
        coeff = F(node["radical"]["coefficient"])
        rad = F(node["radical"]["radicand"])
        if coeff ** 2 * rad != v * v:
            check(False, f"{where}: radical {node['radical']} squared != {fstr(v)}^2")
        else:
            check(True, where)
        if rad_decimal(coeff, rad) != str(node["decimal"]):
            check(False, f"{where}: radical decimal {node['decimal']} != {rad_decimal(coeff, rad)}")
    elif "fraction_digest" in node:
        fs = fstr(v)
        check("sha256:" + hashlib.sha256(fs.encode()).hexdigest() == node["fraction_digest"],
              f"{where}: fraction_digest mismatch")
    else:
        check(False, f"{where}: number object without fraction or radical")


def expect_rad(node, coeff, radicand, where):
    if not isinstance(node, dict) or "radical" not in node:
        check(False, f"{where}: expected a radical number")
        return
    check(F(node["radical"]["coefficient"]) == F(coeff) and F(node["radical"]["radicand"]) == F(radicand),
          f"{where}: radical {node['radical']} != {fstr(coeff)}.sqrt({fstr(radicand)})")
    check(str(node.get("decimal")) == rad_decimal(F(coeff), F(radicand)),
          f"{where}: radical decimal mismatch")


def walk_numbers(node, where):
    if isinstance(node, dict):
        if set(node) & {"fraction", "fraction_digest"}:
            check("derivation" in node and str(node.get("derivation", "")).strip() != "",
                  f"{where}: number object without derivation")
        if "radical" in node:
            check("derivation" in node and str(node.get("derivation", "")).strip() != "",
                  f"{where}: radical object without derivation")
        for k, v in node.items():
            if k == "derivation":
                continue
            walk_numbers(v, f"{where}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk_numbers(v, f"{where}[{i}]")


# ---------------------------------------------------------------------------------------------------
# raw inputs
# ---------------------------------------------------------------------------------------------------
def read_csv(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


BARS = {(r["instrument"], r["open_time"]): r for r in read_csv("bars.csv")}
MARKS = {(r["instrument"], r["open_time"]): r for r in read_csv("marks.csv")}
SPOT = {(r["instrument"], r["open_time"]): r for r in read_csv("spot_bars.csv")}
FUND = read_csv("funding.csv")
INST = {i["symbol"]: i for i in load("instruments.yaml")["instruments"]}
LOT = {k: F(v["lot_step"]) for k, v in INST.items()}
MS = 1785456000000


def hour_ms(h):
    return MS + h * HOUR_MS


def iso_str(h):
    import datetime
    return (datetime.datetime(1970, 1, 1) + datetime.timedelta(milliseconds=hour_ms(h))).strftime(
        "%Y-%m-%dT%H:%M:%S.") + f"{hour_ms(h) % 1000:03d}Z"


def bar(iid, h):
    return BARS[(iid, str(hour_ms(h)))]


def bar_price(iid, h):
    return F(bar(iid, h)["open"])


def mark(iid, h):
    return F(MARKS[(iid, str(hour_ms(h)))]["mark_open"])


def gross(w):
    return sum(abs(F(v)) for v in w.values())


def net(w):
    return sum(F(v) for v in w.values())


def floor_lot(x, lot):
    q = F(x) / F(lot)
    return F(int(q // 1)) * F(lot)


def check_world():
    # bars: close_time = open + 3,599,999 ms (integer epoch ms columns)
    a = BARS[("AAAUSDT", str(hour_ms(0)))]
    check(int(a["close_time"]) - int(a["open_time"]) == HOUR_MS - 1, "00: close_time is the last millisecond")
    check(iso_str(0) == "2026-07-31T00:00:00.000Z" and iso_str(720) == "2026-08-30T00:00:00.000Z",
          "00: epoch base maps to the declared instants")
    # CCC zero-volume window and hot hours from the CSV
    zero = [h for h in range(N_HOURS) if F(bar("CCCUSDT", h)["volume"]) == 0]
    check(zero == list(range(673, 679)), f"00: CCC zero-volume hours {zero} != 673..678")
    hot = [h for h in range(624, 720) if F(bar("CCCUSDT", h)["volume"]) == 200000]
    check(len(hot) == 90 and F(bar("CCCUSDT", 679)["volume"]) > 0, "00: CCC window volumes")
    # funding rows: spacing matches the declared interval
    for iid in ["AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT", "FFFUSDC"]:
        rows = [F(1) for r in FUND if r["instrument"] == iid]
        step = int(INST[iid]["funding_interval_hours"])
        hs = [r["calc_time"] for r in FUND if r["instrument"] == iid]
        check(len(hs) > 0 and len(hs) == len(set(hs)), f"00: {iid} funding rows unique")
        check(abs(len(hs) * step - N_HOURS) <= step + 1, f"00: {iid} funding row count ~ 744/{step}")
    spike = [r for r in FUND if r["instrument"] == "DDDUSDT" and r["calc_time"] == iso_str(720)]
    check(len(spike) == 1 and F(spike[0]["rate"]) == F(-3, 1000), "00: DDD spike rate -0.003 at h720")


# ---------------------------------------------------------------------------------------------------
# 01 turnover
# ---------------------------------------------------------------------------------------------------
def check_01(doc):
    for key in ["s1", "s2", "s3", "s4"]:
        sec = doc["sections"][key]
        keys = sorted(set(sec["pretrade"]) | set(sec["target"]))
        tv = F(0)
        for k in keys:
            pre = F(sec["pretrade"][k]["fraction"])
            tgt = F(sec["target"][k]["fraction"])
            expect_number(sec["per_asset_abs_delta"][k], abs(tgt - pre), f"01 {key} delta {k}")
            tv += abs(tgt - pre)
        expect_number(sec["turnover"], tv, f"01 {key} turnover")
        for m in (1, 2, 3):
            expect_number(sec["cost_penalty_usd"][f"{m}x"], tv * F(100000) * F(1, 1000) * m,
                          f"01 {key} cost {m}x")
        expect_number(sec["pretrade_gross"], gross({k: F(sec["pretrade"][k]["fraction"]) for k in keys}),
                      f"01 {key} pretrade gross")
        expect_number(sec["target_gross"], gross({k: F(sec["target"][k]["fraction"]) for k in keys}),
                      f"01 {key} target gross")
    check(F(doc["sections"]["s1"]["turnover"]["fraction"]) == F(2, 5), "01 s1 turnover = 0.40")
    check(F(doc["sections"]["s4"]["turnover"]["fraction"]) == 0, "01 s4 no-trade turnover = 0")


# ---------------------------------------------------------------------------------------------------
# 02 risk limits
# ---------------------------------------------------------------------------------------------------
def check_book(node, w, where):
    expect_number(node["gross"], gross(w), f"{where} gross")
    expect_number(node["net"], net(w), f"{where} net")
    expect_number(node["unallocated_weight"], 1 - gross(w), f"{where} unallocated")
    for k, v in w.items():
        expect_number(node["weights"][k], v, f"{where} weight {k}")


def check_02(doc):
    s = doc["sections"]
    b0 = s["b0_starting_book"]
    check_book(b0, {"AAA": F(1, 2), "BBB": F(-1, 2)}, "02 b0")
    b1 = s["b1_gross_breach"]
    cand = {k: F(v["fraction"]) for k, v in b1["candidate"]["weights"].items()}
    scale = F(98, 100) / gross(cand)
    expect_number(b1["scale_factor"], scale, "02 b1 scale")
    check_book(b1["scaled"], {k: v * scale for k, v in cand.items()}, "02 b1 scaled")
    b2 = s["b2_instrument_cap"]
    cand2 = {k: F(v["fraction"]) for k, v in b2["candidate"]["weights"].items()}
    capped2 = {k: min(v, F(1, 10)) if v > 0 else max(v, F(-1, 10)) for k, v in cand2.items()}
    check_book(b2["capped"], capped2, "02 b2 capped")
    b3 = s["b3_leg_cap"]
    cand3 = {k: F(v["fraction"]) for k, v in b3["candidate"]["weights"].items()}
    longs = {k: v for k, v in cand3.items() if v > 0}
    short_sum = sum(v for v in cand3.values() if v < 0)
    legscale = min(F(1), F(1, 2) / sum(longs.values()))
    afterleg = {k: (v * legscale if v > 0 else v) for k, v in cand3.items()}
    gscale = min(F(1), F(98, 100) / gross(afterleg))
    check_book(b3["after_leg_cap"], afterleg, "02 b3 after leg cap")
    check_book(b3["final"], {k: v * gscale for k, v in afterleg.items()}, "02 b3 final")
    # b4 covariance chain
    b4 = s["b4_trend_book_covariance"]
    retA = [F(v) for v in b4["inputs"]["returns_AAA"]["values"]]
    retB = [F(v) for v in b4["inputs"]["returns_BBB"]["values"]]
    n = F(30)
    check(len(retA) == 30 and len(retB) == 30, "02 b4 return windows are 30 values")
    mA, mB = sum(retA) / n, sum(retB) / n
    varA = sum((r - mA) ** 2 for r in retA) / n
    varB = sum((r - mB) ** 2 for r in retB) / n
    cov = sum((a - mA) * (b - mB) for a, b in zip(retA, retB)) / n
    expect_number(b4["inputs"]["returns_AAA"]["variance"], varA, "02 b4 varA")
    expect_number(b4["inputs"]["returns_BBB"]["variance"], varB, "02 b4 varB")
    expect_number(b4["covariance_2x2"]["cov_AAA_BBB"], cov, "02 b4 cov")
    check(varA == F(1, 2500) and varB == F(1, 10000) and cov == F(1, 15000), "02 b4 exact Sigma entries")
    _, rA = rad_split(varA)
    _, rB = rad_split(varB)
    check(rA == 1 and rB == 1, "02 b4 vols are exact rationals")
    volA, volB = rad_split(varA)[0] / 1, rad_split(varB)[0] / 1
    volA = F(1, 50)
    volB = F(1, 100)
    expect_number(b4["covariance_2x2"]["correlation"], cov / (volA * volB), "02 b4 rho")
    raw = {"AAA": F(1) / volA, "BBB": F(-1) / volB}
    expect_number(b4["raw_weights"]["AAA"], raw["AAA"], "02 b4 raw AAA")
    expect_number(b4["raw_weights"]["BBB"], raw["BBB"], "02 b4 raw BBB")
    wnorm = {k: v / gross(raw) * F(98, 100) for k, v in raw.items()}
    for k in wnorm:
        expect_number(b4["normalized"]["weights"][k], wnorm[k], f"02 b4 wnorm {k}")
    terms = {
        "AAA_sq_term": wnorm["AAA"] ** 2 * varA,
        "BBB_sq_term": wnorm["BBB"] ** 2 * varB,
        "cross_term": 2 * wnorm["AAA"] * wnorm["BBB"] * cov,
    }
    qform = sum(terms.values())
    for k, v in terms.items():
        expect_number(b4["quadratic_form"]["terms"][k], v, f"02 b4 term {k}")
    expect_number(b4["quadratic_form"]["wT_Sigma_w"], qform, "02 b4 wT Sigma w")
    check(qform == F(2401, 42187500), "02 b4 wT Sigma w = 2401/42187500")
    sc, sr = rad_split(qform)
    expect_rad(b4["scalar"]["sigma_daily"], sc, sr, "02 b4 sigma_daily")
    check(F(sr) == 3 and F(sc) == F(49, 11250), "02 b4 sigma_daily = 49/11250 sqrt(3)")
    ac, ar = rad_split(qform * 365)
    expect_rad(b4["scalar"]["sigma_annualized"], ac, ar, "02 b4 sigma_ann")
    kc, kr = rad_split(F(1, 100) / (qform * 365))
    expect_rad(b4["scalar"]["k"], kc, kr, "02 b4 k")
    check(F(kc) == F(75, 3577) and F(kr) == 1095, "02 b4 k = 75/3577 sqrt(1095)")
    for k in wnorm:
        expect_rad(b4["scaled_weights"][k], wnorm[k] * kc, kr, f"02 b4 scaled {k}")
    check(F(wnorm["AAA"] * kc) == F(1, 146), "02 b4 scaled AAA coeff 1/146")
    check(F(wnorm["BBB"] * kc) == F(-1, 73), "02 b4 scaled BBB coeff -1/73")
    bindsA = (wnorm["AAA"] * kc) ** 2 * kr > F(1, 100)
    bindsB = (wnorm["BBB"] * kc) ** 2 * kr > F(1, 100)
    check(bindsA and bindsB, "02 b4 caps bind on both legs")
    check(b4["caps"]["cap_binds_AAA"] is True and b4["caps"]["cap_binds_BBB"] is True, "02 b4 cap flags")
    expect_number(b4["caps"]["capped_weights"]["AAA"], F(1, 10), "02 b4 capped AAA")
    expect_number(b4["caps"]["capped_weights"]["BBB"], F(-1, 10), "02 b4 capped BBB")
    wreal = {"AAA": F(1, 10), "BBB": F(-1, 10)}
    check_book(dict(weights=b4["realized"]["final_weights"], gross=b4["realized"]["gross"],
                    net=b4["realized"]["net"], unallocated_weight=b4["realized"]["unallocated"]),
               wreal, "02 b4 realized")
    qreal = wreal["AAA"] ** 2 * varA + wreal["BBB"] ** 2 * varB + 2 * wreal["AAA"] * wreal["BBB"] * cov
    rc, rr = rad_split(qreal * 365)
    expect_rad(b4["realized"]["realized_annualized_vol"], rc, rr, "02 b4 realized vol")


# ---------------------------------------------------------------------------------------------------
# 03 capacity / impact
# ---------------------------------------------------------------------------------------------------
def window_median_quote(iid, mult=F(1)):
    qv = sorted(F(bar(iid, h)["quote_volume"]) * mult for h in range(WIN))
    return (qv[359] + qv[360]) / 2


def check_03(doc):
    c1 = doc["sections"]["c1_participation_cap"]
    qmed = window_median_quote("CCCUSDT")
    check(qmed == F(12000000), f"03 c1 quote median {fstr(qmed)} != 12000000")
    expect_number(c1["median_quote_volume"], qmed, "03 c1 quote median")
    med_vol = qmed / F(120)
    expect_number(c1["median_volume"], med_vol, "03 c1 volume median")
    cap = F(1, 1000) * qmed
    expect_number(c1["cap_notional"], cap, "03 c1 cap")
    px = F(120)
    tgt = F(20, 100) * F(100000)
    q_des = floor_lot(tgt / px, F(1, 10))
    q_cap = cap / px
    q_fill = floor_lot(min(q_des, q_cap), F(1, 10))
    expect_number(c1["desired_qty"], q_des, "03 c1 desired q")
    expect_number(c1["cap_qty"], q_cap, "03 c1 cap q")
    expect_number(c1["filled_qty"], q_fill, "03 c1 fill q")
    expect_number(c1["filled_notional"], q_fill * px, "03 c1 filled notional")
    fee = q_fill * px * F(1, 1000)
    expect_number(c1["fee"], fee, "03 c1 fee")
    expect_number(c1["shortfall_vs_target_qty"], q_des - q_fill, "03 c1 short q")
    expect_number(c1["shortfall_vs_target_notional"], (q_des - q_fill) * px, "03 c1 short notional")
    expect_number(c1["realized_weight"], q_fill * px / (F(100000) - fee), "03 c1 realized weight")
    # fill bar is h721 (the 01:00 open) and its volume is live
    check(iso_str(WIN + 1) == c1["fill_instant"], "03 c1 fill instant = 2026-08-30T01:00Z")
    c2 = doc["sections"]["c2_impact_sensitivity"]
    ratio = F(8000000) / F(1000000000)
    expect_number(c2["ratio"], ratio, "03 c2 ratio")
    sc, sr = rad_split(ratio)
    expect_rad(c2["sqrt_ratio"], sc, sr, "03 c2 sqrt ratio")
    check(F(sc) == F(1, 25) and F(sr) == 5, "03 c2 sqrt(1/125) = (1/25) sqrt(5)")
    for Y in ("1/2", "1", "2"):
        coeff = F(Y) * F(3, 100) * sc
        expect_rad(c2["impacts"][Y]["impact_fraction"], coeff, sr, f"03 c2 impact Y={Y}")
        expect_rad(c2["impacts"][Y]["impact_bp"], coeff * 10000, sr, f"03 c2 bp Y={Y}")


# ---------------------------------------------------------------------------------------------------
# 04 stress
# ---------------------------------------------------------------------------------------------------
def check_04(doc):
    s = doc["sections"]
    # s1: carry short, 30% adverse move
    e0, e1 = s["s1_carry_short_30pct"]["events"]
    entry = bar_price("AAAUSDT", 696)
    mark1 = mark("AAAUSDT", 720)
    check(entry == F(30000) and mark1 == F(39000), "04 s1 CSV prices: entry 30000, mark 39000 (+30%)")
    q = floor_lot(F(50000) / (1 + F(1, 1000)) / entry, F(1, 1000))
    fee = q * entry * F(1, 1000)
    wallet0 = F(65, 100) * 100000 - fee
    spot_cash = F(50000) - q * entry - fee
    expect_number(e0["perp_position"], -q, "04 s1 perp position")
    expect_number(e0["perp_collateral_wallet"], wallet0, "04 s1 wallet")
    expect_number(e0["spot_cash"], spot_cash, "04 s1 spot cash")
    check(F(s["s1_carry_short_30pct"]["inputs"]["matched_qty"]["fraction"]) == q,
          "04 s1 published q == recomputed q")
    unreal1 = -q * (mark1 - entry)
    perp_eq1 = wallet0 + unreal1
    spot_eq1 = spot_cash + q * mark1
    expect_number(e1["perp_unrealized"], unreal1, "04 s1 unrealized")
    expect_number(e1["perp_equity"], perp_eq1, "04 s1 perp equity")
    expect_number(e1["spot_equity"], spot_eq1, "04 s1 spot equity")
    expect_number(e1["combined_equity"], perp_eq1 + spot_eq1, "04 s1 combined equity")
    check(perp_eq1 + spot_eq1 == F(115000) - 2 * fee, "04 s1 combined = 1.15E - fees")
    mm = F(1, 80)
    threshold = mm * q * mark1
    surplus = perp_eq1 - threshold
    check(surplus > 0, "04 s1 margin surplus > 0 (survives)")
    expect_number(e1["survival_check"]["threshold"], threshold, "04 s1 threshold")
    expect_number(e1["survival_check"]["margin_surplus"], surplus, "04 s1 surplus")
    expect_number(e1["survival_check"]["initial_ratio_requirement"], F(13, 10) * q * mark1,
                  "04 s1 1.3x info figure")
    expect_number(e1["transfer_from_spot"], 0, "04 s1 no transfer")
    # s2: dislocation (assert the CSV values then the marking sensitivity)
    check(bar_price("AAAUSDT", 192) == F(29000) and mark("AAAUSDT", 192) == F(32000),
          "04 s2 CSV dislocation trade 29000 / mark 32000")
    s2 = s["s2_dislocation"]
    q2 = F(s2["inputs"]["position"]["fraction"])
    entry2 = F(30000)
    wallet2 = F(100000) - q2 * entry2 * F(1, 1000)
    eqm = wallet2 + q2 * (F(32000) - entry2)
    eqt = wallet2 + q2 * (F(29000) - entry2)
    ev = s2["events"][0]
    expect_number(ev["equity_marked"], eqm, "04 s2 equity at mark")
    expect_number(ev["equity_at_trade_close"], eqt, "04 s2 equity at trade close")
    expect_number(ev["marking_sensitivity"], eqm - eqt, "04 s2 sensitivity")
    expect_number(ev["instrument_weight_marked"], q2 * F(32000) / eqm, "04 s2 weight at mark")
    expect_number(ev["instrument_weight_trade"], q2 * F(29000) / eqt, "04 s2 weight at trade")
    # s3: funding spike - rates read from funding.csv
    s3 = s["s3_funding_spike"]
    q3 = F(s3["inputs"]["short_qty"]["fraction"])
    m3 = mark("DDDUSDT", 720)
    check(m3 == F(2), "04 s3 DDD settlement mark 2.00")
    w = F(100000) - F(10000) * m3 * F(1, 1000)
    cum = F(0)
    for j, h in enumerate([696, 704, 712, 720]):
        rate = F([r for r in FUND if r["instrument"] == "DDDUSDT"
                  and r["calc_time"] == iso_str(h)][0]["rate"])
        charged = q3 * m3 * rate
        cum += charged
        w += charged
        evj = s3["events"][j]
        expect_number(evj["charged"], charged, f"04 s3 charged h{h}")
        expect_number(evj["wallet_after"], w, f"04 s3 wallet h{h}")
        expect_number(evj["cumulative_charged"], cum, f"04 s3 cum h{h}")
    check(cum == F(42), "04 s3 cumulative = -18 + 60 = +42 charged")
    # s4: untradeable held asset
    s4 = s["s4_untradeable_held"]
    q4 = F(s4["inputs"]["held_qty"]["fraction"])
    fee4 = q4 * F(120) * F(1, 1000)
    wallet4 = F(100000) - fee4
    evs = s4["events"]
    check(iso_str(672) == evs[0]["time"] and iso_str(673) == evs[1]["time"], "04 s4 instants")
    check(all(F(bar("CCCUSDT", h)["volume"]) == 0 for h in range(673, 679))
          and F(bar("CCCUSDT", 679)["volume"]) > 0, "04 s4 CSV zero window 673..678")
    check(evs[1]["reason_code"] == "no_trade" and evs[1]["stale_flag"] is True, "04 s4 refused + stale")
    expect_number(evs[1]["filled_qty"], 0, "04 s4 refused fill 0")
    expect_number(evs[1]["fee"], 0, "04 s4 refused fee 0")
    expect_number(evs[1]["equity"], wallet4, "04 s4 equity carried")
    expect_number(evs[5]["fee"], fee4, "04 s4 re-entry fee")
    expect_number(evs[5]["wallet_after"], wallet4 - fee4, "04 s4 re-entry wallet")
    check(evs[3]["first_capacity_hour"] == iso_str(679), "04 s4 re-entry listed at h679")
    check(F(evs[3]["executed_qty"]["fraction"]) == 0, "04 s4 no auto-retry")
    # s5: depeg
    s5 = s["s5_collateral_depeg"]
    f = F(s5["inputs"]["depeg_factor"]["fraction"])
    check(f == F(19, 20), "04 s5 depeg factor 0.95")
    dep = F(65000) * f
    expect_number(s5["figures"]["at_par"]["total_committed_usd"], F(115000), "04 s5 at-par total")
    expect_number(s5["figures"]["depegged"]["collateral_usd"], dep, "04 s5 depegged collateral")
    expect_number(s5["figures"]["depegged"]["total_committed_usd"], dep + F(50000), "04 s5 depegged total")
    expect_number(s5["figures"]["depegged"]["loss"], F(115000) - dep - F(50000), "04 s5 loss")
    expect_number(s5["figures"]["depegged"]["loss_fraction"], (F(115000) - dep - F(50000)) / F(115000),
                  "04 s5 loss fraction")


# ---------------------------------------------------------------------------------------------------
# 05 delay / volume
# ---------------------------------------------------------------------------------------------------
def median_quote(iid, mult=F(1)):
    qv = sorted(F(bar(iid, h)["quote_volume"]) * mult for h in range(WIN))
    return (qv[359] + qv[360]) / 2


def order_recompute(px, cap):
    tgt = F(20, 100) * F(100000)
    q_des = floor_lot(tgt / px, F(1, 10))
    q_cap = cap / px
    q_fill = floor_lot(min(q_des, q_cap), F(1, 10))
    return tgt, q_des, q_cap, q_fill, q_fill * px


def check_05(doc):
    s = doc["sections"]
    cap12 = F(1, 1000) * median_quote("CCCUSDT")
    cap6 = F(1, 1000) * median_quote("CCCUSDT", F(1, 2))
    check(cap12 == F(12000) and cap6 == F(6000), "05 caps 12000 / 6000 from the CSV medians")
    d1 = s["d1_delay_plus_one_bar"]
    expect_number(d1["cap_notional"], cap12, "05 d1 cap")
    px_b = bar_price("CCCUSDT", WIN + 1)
    px_d = bar_price("CCCUSDT", WIN + 2)
    check(px_b == F(120) and px_d == F(126), "05 CSV fill prices 120 (h721) / 126 (h722)")
    for label, px, node in [("baseline", px_b, d1["baseline"]), ("stress_delay", px_d, d1["stress_delay"])]:
        tgt, q_des, q_cap, q_fill, notional = order_recompute(px, cap12)
        expect_number(node["desired_qty"], q_des, f"05 {label} q_des")
        expect_number(node["cap_qty"], q_cap, f"05 {label} q_cap")
        expect_number(node["filled_qty"], q_fill, f"05 {label} q_fill")
        expect_number(node["filled_notional"], notional, f"05 {label} notional")
        expect_number(node["fee"], notional * F(1, 1000), f"05 {label} fee")
        expect_number(node["equity_after"], F(100000) - notional * F(1, 1000), f"05 {label} equity")
        expect_number(node["shortfall_vs_target"], (q_des - q_fill) * px, f"05 {label} shortfall")
    d2 = s["d2_halved_volume"]
    expect_number(d2["median_quote_volume"], median_quote("CCCUSDT", F(1, 2)), "05 d2 halved median quote")
    expect_number(d2["cap_notional"], cap6, "05 d2 cap")
    tgt, q_des, q_cap, q_fill, notional = order_recompute(px_b, cap6)
    fnode = d2["fill"]
    expect_number(fnode["cap_qty"], q_cap, "05 d2 cap q")
    expect_number(fnode["filled_qty"], q_fill, "05 d2 fill")
    expect_number(fnode["filled_notional"], notional, "05 d2 notional")
    expect_number(fnode["fee"], notional * F(1, 1000), "05 d2 fee")
    expect_number(fnode["shortfall_vs_target"], (q_des - q_fill) * px_b, "05 d2 shortfall")
    expect_number(fnode["shortfall_vs_intended"], tgt - notional, "05 d2 shortfall intended")


# ---------------------------------------------------------------------------------------------------
# 06 class-(iii) ordering
# ---------------------------------------------------------------------------------------------------
def check_06(doc):
    mm = F(1, 80)
    q0, entry, w0 = F(10000), F(5, 2), F(1200)
    mk = mark("EEEUSDT", 220)
    check(entry == F(5, 2) and mk == F(24, 10), "06 CSV: EEE 2.50 -> 2.40 at h220")
    check(F(bar("EEEUSDT", 220)["open"]) == mk, "06 fill price = the hour's mark (stated input)")
    target = F(5000)
    eq_pre = w0 + q0 * (mk - entry)
    thr_full = mm * q0 * mk
    check(eq_pre < thr_full, "06 A fires: equity 200 < threshold 300")
    liq_cost = q0 * mk * F(1, 1000)
    wa1 = w0 + q0 * (mk - entry) - liq_cost
    fee_a = target * mk * F(1, 1000)
    wa2 = wa1 - fee_a
    wb1 = w0 + (q0 - target) * (mk - entry) - (q0 - target) * mk * F(1, 1000)
    eq_b = wb1 + target * (mk - entry)
    check(eq_b >= mm * target * mk, "06 B passes: 188 >= threshold 150")
    A = doc["ordering_A_check_then_target"]["events"]
    B = doc["ordering_B_target_then_check"]["events"]
    expect_number(A[0]["equity"], w0, "06 A e0 equity")
    expect_number(A[1]["equity"], eq_pre, "06 A e1 equity")
    expect_number(A[1]["threshold"], thr_full, "06 A e1 threshold")
    expect_number(A[2]["cost"], liq_cost, "06 A liquidation cost")
    expect_number(A[2]["wallet"], wa1, "06 A wallet after liquidation")
    expect_number(A[3]["wallet"], wa2, "06 A final wallet")
    expect_number(A[3]["equity"], wa2, "06 A final equity")
    expect_number(B[1]["wallet"], wb1, "06 B wallet after target fill")
    expect_number(B[2]["equity"], eq_b, "06 B final equity")
    expect_number(B[2]["threshold"], mm * target * mk, "06 B threshold")
    sens = doc["sensitivity"]
    expect_number(sens["equity_A"], wa2, "06 sensitivity A")
    expect_number(sens["equity_B"], eq_b, "06 sensitivity B")
    expect_number(sens["difference_B_minus_A"], eq_b - wa2, "06 sensitivity diff")
    check(eq_b - wa2 == liq_cost != 0, "06 difference = forced-close cost, nonzero")
    check(doc["input_parameters"]["label"].startswith("liquidation realism limited"), "06 label")


# ---------------------------------------------------------------------------------------------------
# 07 tolerance application
# ---------------------------------------------------------------------------------------------------
def check_07(doc):
    rows = doc["events"]
    sum_bounds = F(0)
    for r in rows:
        lot = LOT[r["instrument"]]
        bound = max(F(1, 100), 2 * lot * F(r["price"]))
        sum_bounds += bound
        expect_number(r["per_event_bound"], bound, f"07 bound event {r['index']}")
    expect_number(doc["sum_of_bounds"], sum_bounds, "07 sum of bounds")
    mean_eq = sum(F(r["equity"]["fraction"]) for r in rows) / F(len(rows))
    expect_number(doc["mean_equity"], mean_eq, "07 mean equity")
    cap = mean_eq * F(1, 10000)
    expect_number(doc["materiality_cap"], cap, "07 materiality cap")
    applied = min(sum_bounds, cap)
    expect_number(doc["applied_tolerance"], applied, "07 applied tolerance")
    for st in doc["streams"]:
        res = [F(x) for x in st["residuals"]]
        tot = sum(res)
        expect_number(st["total"], tot, f"07 {st['name']} total")
        largest = max(range(len(res)), key=lambda j: abs(res[j]))
        expect_number(st["largest"], res[largest], f"07 {st['name']} largest")
        unexplained = [rows[j]["index"] for j, x in enumerate(res) if x != 0 and not rows[j]["rounding_event"]]
        within = all(x >= 0 for x in res) and all(
            (x == 0 or rows[j]["rounding_event"]) and x <= F(rows[j]["per_event_bound"]["fraction"])
            for j, x in enumerate(res))
        verdict = "BLOCK" if unexplained else ("PASS" if within and tot <= applied else "FAIL")
        check(verdict == st["verdict"] == st["verdict_expected"], f"07 {st['name']} verdict {verdict}")
        check(int(st["largest_event"]) == rows[largest]["index"], f"07 {st['name']} largest index")
        check(st["unexplained_events"] == unexplained, f"07 {st['name']} unexplained list")
        check(st["cap_exceeded"] == (tot > applied), f"07 {st['name']} cap flag")
    check(F(doc["streams"][0]["total"]["fraction"]) == F(19, 4), "07 pass total 4.75")
    check(F(doc["streams"][1]["total"]["fraction"]) == F(28), "07 fail-cap total 28")
    check(F(doc["streams"][2]["total"]["fraction"]) == F(27, 4), "07 unexplained total 6.75")
    check(doc["streams"][1]["verdict"] == "FAIL" and doc["streams"][2]["verdict"] == "BLOCK",
          "07 fail and block verdicts")


# ---------------------------------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------------------------------
def main():
    names = ["00_inputs.yaml", "01_turnover.yaml", "02_risk_limits.yaml", "03_capacity_impact.yaml",
             "04_stress.yaml", "05_delay_volume.yaml", "06_ordering_iii.yaml",
             "07_tolerance_application.yaml"]
    docs = {n: load(n) for n in names}
    check_world()
    check_01(docs["01_turnover.yaml"])
    check_02(docs["02_risk_limits.yaml"])
    check_03(docs["03_capacity_impact.yaml"])
    check_04(docs["04_stress.yaml"])
    check_05(docs["05_delay_volume.yaml"])
    check_06(docs["06_ordering_iii.yaml"])
    check_07(docs["07_tolerance_application.yaml"])
    # 00 spot checks
    d00 = docs["00_inputs.yaml"]
    check(d00["volume_series"]["ccc_participation_cap_usd"] == "12000.00", "00 ccc cap anchor")
    check(d00["funding"]["override"]["rate"] == "-0.003", "00 spike anchor")
    check(len(d00["input_parameters"]) == 11, "00 input-parameter register has 11 rows")
    for n in names:
        walk_numbers(docs[n], n)
    mpath = os.path.join(HERE, "MANIFEST.sha256")
    if os.path.exists(mpath):
        with open(mpath, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                digest, fname = line.split("  ", 1)
                p = os.path.join(HERE, fname.split("/")[-1])
                if not os.path.exists(p):
                    check(False, f"manifest: missing {fname}")
                    continue
                check(hashlib.sha256(open(p, "rb").read()).hexdigest() == digest,
                      f"manifest: {fname} hash mismatch")
    print(f"PB4 oracle: {CHECKS} checks, {len(FAILURES)} failures")
    if FAILURES:
        for f in FAILURES[:40]:
            print("  DIFFER:", f)
        print("RESULT: DIFFER")
        return 1
    print("RESULT: ALL AGREE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
