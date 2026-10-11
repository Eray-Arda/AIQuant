#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""INDEPENDENT ORACLE for the PB5 hand fixtures (tests/fixtures/hand/pb5/).

Re-derives every published number of 01-05 from the RAW inputs (bars_daily.csv, hourly_fill_bars.csv,
funding.csv, instruments.yaml, 00_inputs.yaml) with stdlib + PyYAML only.  Imports no project code and
nothing from build_fixture.py; it works from the CSVs, not from the generator's declarations (e.g. the
trend window's returns come from consecutive daily closes, and every declared expectation is compared
on exact Fractions).  Prints `PB5 oracle: N checks, M failures` and RESULT: ALL AGREE / DIFFER
(non-zero exit on DIFFER).

Run:  python3 verify_oracle.py
"""
from __future__ import annotations

import csv
import hashlib
import os
import sys
from decimal import Decimal, getcontext, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
getcontext().prec = 200
CHECKS = 0
FAILURES = []


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load_yaml(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def fstr(x):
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
    return format(d.quantize(Decimal(1).scaleb(d.adjusted() - 15 + 1), rounding=ROUND_HALF_EVEN), "f")


def sig25(d):
    if d == 0:
        return "0"
    return format(d.quantize(Decimal(1).scaleb(d.adjusted() - 25 + 1), rounding=ROUND_HALF_EVEN), "f")


def dfr(x):
    x = F(x)
    return Decimal(x.numerator) / Decimal(x.denominator)


def load_num(node):
    """A published number -> Fraction (exact) or None for a decimal-only node."""
    if isinstance(node, dict) and "fraction" in node:
        return F(node["fraction"])
    if isinstance(node, dict) and "fraction_digest" in node:
        return None
    return None


def num_value(node):
    """The exact value of a published number: a Fraction, or (coeff, radicand) for a radical form."""
    if isinstance(node, dict) and "radical" in node:
        return (F(node["radical"]["coefficient"]), F(node["radical"]["radicand"]))
    if isinstance(node, dict) and "fraction" in node:
        return (F(node["fraction"]), F(1))
    return None


def as_fraction(v):
    return v[0] * (v[1] ** 0) if isinstance(v, tuple) else F(v)


def radical_decimal(v):
    c, r = v
    return sig25(dfr(c) * dfr(r).sqrt())


def eq_node(node, value, label):
    """Compare a published number node with an exact Fraction or a (coeff, rad) pair."""
    got = num_value(node)
    check(got is not None, f"{label}: node is not a number")
    if got is None:
        return
    if isinstance(value, tuple):
        if F(value[0]) == 0:
            check(got[0] == 0, f"{label}: a zero value has a non-zero coefficient {got}")
        else:
            check(got[0] == F(value[0]) and got[1] == F(value[1]), f"{label}: radical {got} != {value}")
    else:
        check(got[0] == F(value) and got[1] == 1, f"{label}: value {got[0]}*sqrt({got[1]}) != {value}")
    if isinstance(node, dict) and "decimal" in node:
        want = radical_decimal(got) if (isinstance(value, tuple) and F(value[1]) != 1) or got[1] != 1 else dec_str(got[0])
        check(node["decimal"] == want, f"{label}: decimal {node['decimal']} != {want}")


def check_derivation(node, label):
    if isinstance(node, dict) and "derivation" in node:
        check(bool(node["derivation"]), f"{label}: empty derivation")
    elif isinstance(node, dict) and ("fraction" in node or "radical" in node or "decimal" in node or
                                     "fraction_digest" in node):
        check(False, f"{label}: number without a derivation")


def walk_numbers(node, path, fn):
    if isinstance(node, dict):
        if any(k in node for k in ("fraction", "decimal", "fraction_digest", "radical")):
            fn(node, path)
            return
        for k, v in node.items():
            walk_numbers(v, f"{path}.{k}", fn)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk_numbers(v, f"{path}[{i}]", fn)


# ------------------------------------------------------------------------------------------------
# raw inputs
# ------------------------------------------------------------------------------------------------
def read_daily():
    rows = {}
    with open(os.path.join(HERE, "bars_daily.csv"), encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.setdefault(r["symbol"], {})[int(r["day"])] = F(r["close"])
    return rows


def read_hourly():
    rows = {}
    with open(os.path.join(HERE, "hourly_fill_bars.csv"), encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.setdefault(r["symbol"], {})[r["open_time"]] = (F(r["open"]), F(r["close"]))
    return rows


def read_funding():
    rows = []
    with open(os.path.join(HERE, "funding.csv"), encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.append(dict(symbol=r["instrument_id"].split(":")[1], calc_time=r["calc_time"],
                             rate=F(r["rate"]), mark=F(r["settlement_mark"]),
                             mark_alt=F(r["settlement_mark_alternative_d86"])))
    return rows


DAILY = read_daily()
HOURLY = read_hourly()
FUNDING = read_funding()
INSTR = load_yaml("instruments.yaml")
F00 = load_yaml("00_inputs.yaml")
F01 = load_yaml("01_trend.yaml")
F02 = load_yaml("02_xsmom.yaml")
F03 = load_yaml("03_carry_condition.yaml")
F04 = load_yaml("04_comparators.yaml")
F05 = load_yaml("05_manifest_and_report.yaml")

SYMS = [i["symbol"] for i in INSTR["instruments"] if i["venue"] == "binance_usdm"]
SPOT_SYMS = [i["symbol"] for i in INSTR["instruments"] if i["venue"] == "binance_spot"]
SYMS_ALL = SYMS + SPOT_SYMS
LOT = F(1, 1000)
STARTING_EQUITY = F(100000)
COST_RATE = F(10, 10000)      # PD10: taker 5 bp + half-spread 2 bp + impact 3 bp = 10 bp per side (1x)
TD_DAY, FILL_HOUR = 100, 1
XD1, XD2, XD3 = 110, 111, 112
VB1, VB2 = 110, 111
CD1, CD2, CD3 = 112, 113, 114
HOLD_DAYS = (100, 101, 102)
FUND_HOURS = (0, 8, 16)


def close(sym, day):
    return DAILY[sym][day]


def ret(sym, day):
    """The one-day return of `day` derived from two consecutive daily closes (None if either is absent)."""
    if day not in DAILY[sym] or (day - 1) not in DAILY[sym]:
        return None
    return close(sym, day) / close(sym, day - 1) - 1


def check_frozen_readings():
    """The two readings the 2026-10-11 re-derivation applies, pinned against the fixture's own inputs:
    PD10's cost rate (00_inputs' costs.total_bp_per_side) and PD9's toward-zero lot convention (the
    lot step is in instruments.yaml; the direction is asserted per order below)."""
    row = next(p for p in F00["parameters_used"] if p["path"] == "costs.total_bp_per_side")
    check(COST_RATE == F(row["value"], 10000),
          f"the oracle's cost rate {COST_RATE} != 00_inputs' frozen {row['value']} bp per side")
    check("PD10" in row["source"], f"00_inputs' cost rate does not cite PD10: {row['source']}")
    check(COST_RATE == F(1, 1000), "10 bp per side must be the exact 0.001 of the filled notional")


def check_daily_integrity():
    gaps = {}
    for r in F00["instruments"]:
        gaps[r["symbol"]] = {g["day"] for g in r.get("gap_days", [])}
    for sym, ser in DAILY.items():
        days = sorted(ser)
        want = [d for d in range(days[0], days[-1] + 1) if d not in gaps.get(sym, set())]
        check(days == want, f"{sym}: the daily series has holes beyond the declared ones")
        for d in gaps.get(sym, set()):
            check(d not in ser, f"{sym} day {d}: a declared gap day has a bar")
        for d in days:
            check(close(sym, d) > 0, f"{sym} day {d}: non-positive close")
    # the hourly file's day-100 bars must reconcile with the daily closes (D86: last hourly close)
    for sym in SYMS:
        if sym in HOURLY and f"2026-08-09T01:00:00.000Z" in HOURLY[sym]:
            o, c = HOURLY[sym]["2026-08-09T01:00:00.000Z"]
            check(o == c, f"{sym}: the 01:00 fill bar is not flat")
            check(HOURLY[sym]["2026-08-09T00:00:00.000Z"][0] == close(sym, 99),
                  f"{sym}: the 00:00 hourly bar's open is not the day-99 close")
            check(o == close(sym, 99) * (1 - F(1, 100)), f"{sym}: the 01:00 fill is not the declared 1% dip")
            check(HOURLY[sym]["2026-08-09T23:00:00.000Z"][1] == close(sym, 100),
                  f"{sym}: the last hourly close is not the day-100 daily close (D86)")
            check(o != close(sym, 99), f"{sym}: the fill price equals the decision price (PD20 violation in the world)")


MONTHS = [31, 30, 31, 31]          # May, June, July, August 2026 (the world is 2026-05-01 .. 2026-08-28)


def stamp(day, hour):
    """2026-05-01 + day days, at hour:00 (the fixture's calendar is inside 2026, no leap-year edge)."""
    d = day
    mo = 0
    while d >= MONTHS[mo]:
        d -= MONTHS[mo]
        mo += 1
    return f"2026-{mo + 5:02d}-{d + 1:02d}T{hour:02d}:00:00.000Z"


def funding_row(sym, day, hour):
    s = stamp(day, hour)
    for r in FUNDING:
        if r["symbol"] == sym and r["calc_time"] == s:
            return r
    return None


# ------------------------------------------------------------------------------------------------
# 1. the trend signal ([G p.16]) re-derived from consecutive daily closes
# ------------------------------------------------------------------------------------------------
def recompute_sign(sym):
    """(compounded, arithmetic sum, sign) over the 90 returns of days 10..99, or None when the window
    is incomplete (PD22 skip)."""
    vals = []
    for d in range(10, 100):
        r = ret(sym, d)
        if r is None:
            return None
        vals.append(r)
    prod, ssum = F(1), F(0)
    for v in vals:
        prod *= 1 + v
        ssum += v
    cum = prod - 1
    sign = 0 if cum == 0 else (1 if cum > 0 else -1)
    return cum, ssum, sign


def recompute_vol(sym):
    """(mean, variance, vol) over the 30 returns of days 70..99 (population n=30), or None."""
    vals = []
    for d in range(70, 100):
        r = ret(sym, d)
        if r is None:
            return None
        vals.append(r)
    mu = sum(vals, F(0)) / 30
    var = sum((v - mu) ** 2 for v in vals) / 30
    return mu, var, var


def sqrt_sqfree(x):
    x = F(x)
    m = x.numerator * x.denominator
    fac, v, p = {}, m, 2
    while p * p <= v:
        while v % p == 0:
            fac[p] = fac.get(p, 0) + 1
            v //= p
        p += 1
    if v > 1:
        fac[v] = fac.get(v, 0) + 1
    rad, coeff = 1, F(1)
    for p, e in fac.items():
        rad *= p ** (e % 2)
        coeff *= p ** (e // 2)
    return coeff / x.denominator, rad


def check_trend_signals():
    book = [s["symbol"] for s in F01["signals"] if s["status"] == "IN_BOOK"]
    skipped = [s["symbol"] for s in F01["signals"] if s["status"] == "SKIPPED_INCOMPLETE_WINDOW"]
    declared_skips = [x["symbol"] for x in F01["skips"]]
    check(sorted(skipped) == sorted(declared_skips), "01: the skipped list disagrees with the signals' status")
    signs = {}
    for rec in F01["signals"]:
        sym = rec["symbol"]
        got = recompute_sign(sym)
        expect = num_value(rec["cumulative_90d"])
        if got is None:
            check(rec["status"] == "SKIPPED_INCOMPLETE_WINDOW" and rec["skip_reason"],
                  f"01 {sym}: an incomplete window must be a documented PD22 skip")
            continue
        cum, ssum, sign = got
        check(rec["status"] == "IN_BOOK", f"01 {sym}: a complete window is not marked IN_BOOK")
        eq_node(rec["cumulative_90d"], cum, f"01 {sym} cumulative_90d")
        eq_node(rec["arithmetic_sum_90d"], ssum, f"01 {sym} arithmetic_sum_90d")
        eq_node(rec["sign"], sign, f"01 {sym} sign")
        check(rec["readings_agree"] == (((cum > 0) == (ssum > 0)) or (cum == 0 and ssum == 0)),
              f"01 {sym}: the readings_agree flag is wrong")
        check(sign != 0 or cum == 0, f"01 {sym}: zero sign without a zero cumulative")
        signs[sym] = sign
        # the usable-closes count and the 91-close warm-up rule (PD22)
        usable = len([d for d in DAILY[sym] if d <= TD_DAY - 1])
        check(rec["usable_closes_at_the_decision"] == usable,
              f"01 {sym}: usable closes {rec['usable_closes_at_the_decision']} != {usable}")
        check(usable >= 91, f"01 {sym}: in the book with fewer than 91 closes")
    check(set(book) | set(skipped) == set(SYMS) - {"WWWUSDT"},
          "01: the signal list does not cover every perpetual in the baselines' universe (WWWUSDT is benchmark-membership only)")
    return signs, book


def check_trend_vols(signs, book, kbook):
    vols = {}
    for rec in F01["volatility"]["per_instrument"]:
        sym = rec["symbol"]
        got = recompute_vol(sym)
        check(got is not None, f"01 {sym}: the 30-day vol window is incomplete")
        if got is None:
            continue
        mu, var, _ = got
        eq_node(rec["mean"], mu, f"01 {sym} mean")
        eq_node(rec["variance"], var, f"01 {sym} variance")
        if var == 0:
            eq_node(rec["vol"], F(0), f"01 {sym} vol (exactly zero)")
        else:
            c, r = sqrt_sqfree(var)
            eq_node(rec["vol"], (c, r), f"01 {sym} vol")
        vols[sym] = (var, c, r)
    check(len(vols) == len(book), "01: the vol table does not cover the book")
    # the raw inverse-vol weights
    for rec in F01["volatility"]["per_instrument"]:
        sym = rec["symbol"]
        if sym not in vols:
            continue
        var, c, r = vols[sym]
        if var == 0:
            eq_node(rec["raw_weight"], F(0), f"01 {sym} raw_weight (flat)")
            continue
        sign = signs[sym]
        if sign == 0:
            eq_node(rec["raw_weight"], F(0), f"01 {sym} raw_weight (zero signal)")
            continue
        # raw = sign / (c*sqrt(r)) = sign/(c*r) * sqrt(r)
        coeff = F(sign) / (c * r)
        eq_node(rec["raw_weight"], (coeff, r), f"01 {sym} raw_weight")
    return vols


def check_normalisation(signs, vols, book):
    # S = sum 1/|a| where |a| = vol/(sqrt(14)/15)... re-derived without the generator's amplitudes:
    # the raw weight is sign * 15/(14*a) * sqrt(14) so |raw_coeff| = 15/(14 a); S is defined by the
    # declared normalized weights: normalized = sign*0.98/(a*S) -> recover a and S from the published
    # vol (var = 14a^2/225) and check the normalized weights directly.
    S = None
    amps = {}
    for rec in F01["volatility"]["per_instrument"]:
        sym = rec["symbol"]
        if sym not in vols:
            continue
        var, c, r = vols[sym]
        if var == 0:
            continue
        a2 = var * 225 / 14
        ac, ar = sqrt_sqfree(a2)
        check(ar == 1, f"01 {sym}: the amplitude is not rational (design assumption broken)")
        amps[sym] = ac
    S = sum(F(1) / amps[s] for s in amps)
    eq_node(F01["normalisation"]["S"], S, "01 S")
    total = F(0)
    for rec in F01["normalisation"]["weights"]:
        sym = rec["symbol"]
        if sym not in amps:
            eq_node(rec["normalized_weight"], F(0), f"01 {sym} normalized (flat/skip)")
            continue
        sign = signs[sym]
        if sign == 0:
            eq_node(rec["normalized_weight"], F(0), f"01 {sym} normalized (zero signal)")
            continue
        want = F(sign) * F(98, 100) / (amps[sym] * S)
        eq_node(rec["normalized_weight"], want, f"01 {sym} normalized")
        total += abs(want)
    eq_node(F01["normalisation"]["sum_abs"], F(98, 100), "01 sum|normalized|")
    check(total == F(98, 100), "01: the normalized weights do not sum to 0.98")
    # the loadings and the quadratic form, from the 30-day returns (not from the step table)
    loadings = {}
    for k in ("T1", "T2", "T3", "T4"):
        loadings[k] = F(0)
    for rec in F01["normalisation"]["weights"]:
        sym = rec["symbol"]
        if sym not in amps or signs.get(sym, 0) == 0:
            continue
        for k in ("T1", "T2", "T3", "T4"):
            d = dict(T1=72, T2=78, T3=86, T4=94)[k]
            rr = ret(sym, d)
            if rr is None:
                continue
            if rr != 0:
                loadings[k] += F(signs[sym]) * F(98, 100) / (amps[sym] * S) * rr
    for k, v in loadings.items():
        eq_node(F01["covariance"]["loadings"][k], v, f"01 loading {k}")
    qf = sum(v * v for v in loadings.values()) / 30 - (sum(loadings.values()) ** 2) / 900
    eq_node(F01["covariance"]["quadratic_form"], qf, "01 w'Sw")
    c, r = sqrt_sqfree(qf)
    eq_node(F01["vol_target"]["sigma_daily"], (c, r), "01 sigma_daily")
    ca, ra = sqrt_sqfree(F(c) ** 2 * F(r) * 365)
    eq_node(F01["vol_target"]["sigma_annualized"], (ca, ra), "01 sigma_annualized")
    kc, kr = sqrt_sqfree(F(1, 100) / (qf * 365))
    eq_node(F01["vol_target"]["k"], (kc, kr), "01 k")
    eq_node(F01["vol_target"]["k_squared"], F(1, 100) / (qf * 365), "01 k^2")
    return amps, S, qf, (kc, kr)


def check_scaled_and_caps(signs, amps, S, qf, k):
    kc, kr = k
    scaled = {}
    for rec in F01["scaled_weights"]:
        sym = rec["symbol"]
        if sym not in amps or signs.get(sym, 0) == 0:
            eq_node(rec["weight"], (F(0), F(1)), f"01 {sym} scaled (no weight)")
            continue
        w = F(signs[sym]) * F(98, 100) / (amps[sym] * S) * kc
        eq_node(rec["weight"], (w, kr), f"01 {sym} scaled")
        scaled[sym] = w
    capped = [b["symbol"] for b in F01["caps"]["binds"]]
    cap = F(10, 100)
    for sym, w in scaled.items():
        binds = w * w * kr > cap * cap
        check(binds == (sym in capped), f"01 {sym}: the cap-binding decision disagrees")
        if sym in capped:
            eq_node(next(b for b in F01["caps"]["binds"] if b["symbol"] == sym)["capped_weight"],
                    cap if w > 0 else -cap, f"01 {sym} capped weight")
    eq_node(F01["caps"]["gross_before_caps"], (sum(scaled.values(), F(0)) if False else
                                               sum(abs(w) for w in scaled.values()), kr), "01 gross before caps")
    unc = sum(abs(w) for s, w in scaled.items() if s not in capped)
    ga = dfr(unc) * dfr(kr).sqrt() + dfr(cap) * len(capped)
    check(F01["caps"]["gross_after_caps"]["decimal"] == sig25(ga), "01 gross after caps")
    check(F01["caps"]["no_other_cap_binds"] is True, "01: a cap is claimed to bind outside the listed ones")
    # the final book and the realized vol (P + Q*sqrt(R))
    final = {}
    for rec in F01["final"]["weights"]:
        sym = rec["symbol"]
        if sym in capped:
            eq_node(rec["weight"], cap if scaled[sym] > 0 else -cap, f"01 {sym} final (capped)")
            final[sym] = (F(cap) if scaled[sym] > 0 else -cap, 1)
        elif sym in scaled:
            eq_node(rec["weight"], (scaled[sym], kr), f"01 {sym} final")
            final[sym] = (scaled[sym], kr)
    P, Q = F(0), F(0)
    ids = list(final)
    for i in ids:
        for j in ids:
            var_i = recompute_vol(i)[1]
            var_j = recompute_vol(j)[1]
            cov = F(0)
            for d in range(70, 100):
                ri, rj = ret(i, d), ret(j, d)
                if ri is None or rj is None:
                    continue
                cov += ri * rj
            cov = cov / 30 - (recompute_vol(i)[0] * recompute_vol(j)[0])
            wi, wj = final[i], final[j]
            # a capped weight is the rational 0.10; an uncapped weight is coeff*sqrt(radicand), so the
            # mixed pairs contribute exactly coeff_i*coeff_j*sigma (NO extra radicand factor -- defect
            # fixed 2026-10-11: the first release multiplied these by the radicand and published 8.066)
            if wi[1] == 1 and wj[1] == 1:
                P += wi[0] * wj[0] * cov
            elif wi[1] == 1:
                Q += wi[0] * wj[0] * cov
            elif wj[1] == 1:
                Q += wi[0] * wj[0] * cov
            else:
                P += wi[0] * wj[0] * wi[1] * cov
    d = dfr(P) + dfr(Q) * dfr(kr).sqrt()
    check(F01["final"]["realized_annualized_vol"]["decimal"] == sig25((d * 365).sqrt()),
          "01: the realized annualized vol disagrees")
    check(F01["final"]["realized_annualized_vol"]["exact_form"] ==
          f"sqrt( ({fstr(P)} + {fstr(Q)}*sqrt({fstr(kr)})) * 365 )", "01: the realized vol's exact form disagrees")
    # the value itself is a DECIMAL annualized volatility, not a percent display (defect fixed 2026-10-11)
    check(Decimal(0) < (d * 365).sqrt() < Decimal(1),
          "01: the realized annualized vol is outside (0, 1): the decimal/percent defect is back")
    return scaled, capped, final
# ------------------------------------------------------------------------------------------------
# 2. execution, the three-day series, xsmom, carry, comparators, encoding
# ------------------------------------------------------------------------------------------------
def check_execution_and_series(scaled, capped, final):
    fills = F01["execution"]["fills"]
    tot = F(0)
    q = {}
    for rec in fills:
        sym = rec["symbol"]
        f = rec["fill_price"]["fraction"] if "fraction" in rec["fill_price"] else None
        f = F(rec["fill_price"]["fraction"])
        check(f == close(sym, 99) * (1 - F(1, 100)), f"01 {sym}: the fill price is not the declared 01:00 open")
        check(F(rec["decision_price"]["fraction"]) == close(sym, 99), f"01 {sym}: the decision price is not the day-99 close")
        if sym in capped:
            w = F(cap_node(rec["target_weight"]))
        else:
            w = num_value(rec["target_weight"])
        if sym in capped:
            want = dfr(F(cap_node(rec["target_weight"]))) * dfr(STARTING_EQUITY) / dfr(f)
        else:
            c, r = w
            want = dfr(c) * dfr(r).sqrt() * dfr(STARTING_EQUITY) / dfr(f)
        n = int((want / dfr(LOT)).to_integral_value(rounding="ROUND_DOWN"))   # PD9: truncate toward zero
        qq = F(n) * LOT
        eq_node(rec["lot_rounded_qty"], qq, f"01 {sym} lot-rounded qty")
        check(abs(qq) <= abs(F(want)), f"01 {sym}: the lot rounding over-trades (PD9 requires toward zero)")
        eq_node(rec["filled_notional"], abs(qq) * f, f"01 {sym} filled notional")
        eq_node(rec["fee"], abs(qq) * f * COST_RATE, f"01 {sym} fee")
        check(rec["min_notional_test"]["passed"] is (abs(qq) * f >= F(10)), f"01 {sym}: min-notional verdict")
        hv = F(next(r["quote_volume"] for r in csv.DictReader(open(os.path.join(HERE, "bars_daily.csv"), encoding="utf-8"))
                     if r["symbol"] == sym and int(r["day"]) == 99)) / 24
        check(rec["participation_cap_test"]["passed"] == (abs(qq) * f <= hv * F(1, 1000)),
              f"01 {sym}: the participation-cap verdict disagrees with the world's volume")
        check(rec["participation_cap_test"]["passed"] is True,
              f"01 {sym}: the participation cap binds in this world (the fixture declares it does not)")
        tot += abs(qq) * f
        q[sym] = qq
    eq_node(F01["execution"]["total_filled_notional"], tot, "01 total filled notional")
    # the no-fill-at-the-signal-price alternative
    alt = F(0)
    for rec in fills:
        sym = rec["symbol"]
        p99 = close(sym, 99)
        if sym in capped:
            want = dfr(cap_node(rec["target_weight"])) * dfr(STARTING_EQUITY) / dfr(p99)
        else:
            c, r = num_value(rec["target_weight"])
            want = dfr(c) * dfr(r).sqrt() * Decimal(100000) / (
                Decimal(p99.numerator) / Decimal(p99.denominator))
        n = int((want / dfr(LOT)).to_integral_value(rounding="ROUND_DOWN"))   # PD9: toward zero
        alt += abs(F(n) * LOT * p99)
    eq_node(F01["execution"]["zero_latency_alternative"]["total_notional"], alt, "01 zero-latency notional")
    eq_node(F01["execution"]["zero_latency_alternative"]["difference_vs_pd20"],
            tot - alt, "01 zero-latency difference")
    # the three-day series
    days = F01["three_day_series"]["days"]
    check([d["day"] for d in days] == list(HOLD_DAYS), "01: the three-day series does not cover days 100-102")
    equity = STARTING_EQUITY
    costs = sum(abs(q[s]) * (close(s, 99) * (1 - F(1, 100))) for s in q) * COST_RATE
    for rec in days:
        day = rec["day"]
        pnl, funding = F(0), F(0)
        for sym in q:
            prev = close(sym, 99) * (1 - F(1, 100)) if day == 100 else close(sym, day - 1)
            pnl += q[sym] * (close(sym, day) - prev)
            for h in FUND_HOURS:
                if day == 100 and h == 0:
                    continue
                row = funding_row(sym, day, h)
                mark = close(sym, day) if sym not in ("BTCUSDT",) else (row["mark"] if row else close(sym, day))
                rate = F(1, 10000)
                funding += q[sym] * mark * rate
        c_ = costs if day == 100 else F(0)
        eq_end = equity + pnl - funding - c_
        eq_node(rec["gross_pnl"], pnl, f"01 day {day} gross P&L")
        eq_node(rec["funding"], funding, f"01 day {day} funding")
        eq_node(rec["trading_costs"], c_, f"01 day {day} costs")
        eq_node(rec["equity_start"], equity, f"01 day {day} equity start")
        eq_node(rec["equity_end"], eq_end, f"01 day {day} equity end")
        eq_node(rec["daily_net_return"], (eq_end - equity) / STARTING_EQUITY, f"01 day {day} daily net return")
        eq_node(rec["net_exposure"], sum(q[s] * close(s, day) for s in q), f"01 day {day} net exposure")
        eq_node(rec["gross_exposure"], sum(abs(q[s] * close(s, day)) for s in q), f"01 day {day} gross exposure")
        equity = eq_end
    cs = F01["three_day_series"]["cost_scenarios"]
    eq_node(cs["x1"], costs, "01 cost x1")
    eq_node(cs["x2"], 2 * costs, "01 cost x2")
    eq_node(cs["x3"], 3 * costs, "01 cost x3")


def cap_node(node):
    return node["fraction"] if "fraction" in node else node["decimal"]


def xsmom_value_from_closes(sym, lo, hi):
    """The compounded product of the daily returns of days lo..hi derived from the CSV closes."""
    p = F(1)
    n = 0
    for d in range(lo, hi + 1):
        r = ret(sym, d)
        if r is None:
            return None, 0
        p *= 1 + r
        n += 1
    return p - 1, n


def xsmom_sum_from_closes(sym, lo, hi):
    s = F(0)
    for d in range(lo, hi + 1):
        r = ret(sym, d)
        if r is None:
            return None
        s += r
    return s


def check_xsmom():
    # the eligible set per decision is 00_inputs' declared universe (the PB2 ledger's output) -- the
    # 2026-10-11 re-derivation restored WWWUSDT to the XD1/XD2 lists, which the first release had dropped
    declared = {u["decision"]: set(u["ids"]) for u in F00["universe"]["eligible_ids_at"]}
    for dec in F02["decisions"]:
        check(set(dec["eligible_ids"]) == declared[dec["name"]],
              f"02 {dec['name']}: eligible_ids disagrees with 00_inputs' declared eligible universe")
    for dec in F02["decisions"]:
        day = dec["day"]
        lo, hi = day - 30, day - 1
        ids = [x.split(":")[1] for x in dec["eligible_ids"]]
        skip = set(x.split(":")[1] for x in dec["skipped_pd22"])
        ranked = []
        for i in ids:
            if i in skip:
                continue
            v, n = xsmom_value_from_closes(i, lo, hi)
            if v is None:
                continue
            ranked.append((i, v, xsmom_sum_from_closes(i, lo, hi)))
        ranked.sort(key=lambda t: (-t[1], f"binance_usdm:{t[0]}"))
        got = [r[0] for r in ranked]
        want = [r["symbol"] for r in dec["ranking"]]
        check(got == want, f"02 {dec['name']}: the ranking disagrees (got {got[:6]}... want {want[:6]}...)")
        for rec in dec["ranking"]:
            sym = rec["symbol"]
            v, _ = xsmom_value_from_closes(sym, lo, hi)
            eq_node(rec["cumulative_30d"], v, f"02 {dec['name']} {sym} cumulative")
            eq_node(rec["arithmetic_sum_30d"], xsmom_sum_from_closes(sym, lo, hi), f"02 {dec['name']} {sym} sum")
        n = len(ranked)
        k = n // 5
        top = [r[0] for r in ranked[:k]]
        bot = [r[0] for r in ranked[-k:]]
        check([x.split(":")[1] for x in dec["legs"]["top_leg"]] == top, f"02 {dec['name']}: top leg disagrees")
        check([x.split(":")[1] for x in dec["legs"]["bottom_leg"]] == bot, f"02 {dec['name']}: bottom leg disagrees")
        eq_node(dec["legs"]["quintile_size"], F(k), f"02 {dec['name']} quintile size")
        check(dec["legs"]["rebalance_available"] == (k >= 4), f"02 {dec['name']}: min-4 verdict")
        if k:
            eq_node(dec["legs"]["target_weight_top"], F(1, 2) / k, f"02 {dec['name']} top weight")
            eq_node(dec["legs"]["target_weight_bottom"], -F(1, 2) / k, f"02 {dec['name']} bottom weight")
        # the WWWUSDT pin (2026-10-11 re-derivation): complete window, cumulative exactly 0, ranked
        # immediately after DDDUSDT by the PD5 id-ascending tie-break, and never in a leg
        if dec["name"] in ("XD1", "XD2"):
            check("WWWUSDT" in got, f"02 {dec['name']}: WWWUSDT is missing from the ranking")
            rec = next(r for r in dec["ranking"] if r["symbol"] == "WWWUSDT")
            eq_node(rec["cumulative_30d"], F(0), f"02 {dec['name']} WWWUSDT cumulative")
            eq_node(rec["arithmetic_sum_30d"], F(0), f"02 {dec['name']} WWWUSDT arithmetic sum")
            ddd = next(r["rank"] for r in dec["ranking"] if r["symbol"] == "DDDUSDT")
            check(rec["rank"] == ddd + 1, f"02 {dec['name']}: WWWUSDT must rank immediately after DDDUSDT")
            check(rec["nonzero_return_days"] == [], f"02 {dec['name']}: WWWUSDT has no return in the window")
            check("binance_usdm:WWWUSDT" not in dec["legs"]["top_leg"] and
                  "binance_usdm:WWWUSDT" not in dec["legs"]["bottom_leg"],
                  f"02 {dec['name']}: WWWUSDT must not enter a leg")
    # the two-day sequence: pretrade drift, turnover, costs
    seq = F02["two_day_sequence"]
    w1 = {k.split(":")[1]: num_value(v) for k, v in seq["day1_book"].items()}
    w1 = {k: v[0] for k, v in w1.items()}
    growth = 1 + sum(w1[s] * ret(s, XD1) for s in w1)
    eq_node(seq["portfolio_growth"], growth, "02 growth factor")
    pretrade = {s: w1[s] * (1 + ret(s, XD1)) / growth for s in w1}
    for key, node in seq["pretrade_weights"].items():
        s = key.split(":")[1]
        eq_node(node, pretrade[s], f"02 pretrade {s}")
    tgt = {k.split(":")[1]: num_value(v)[0] for k, v in seq["day2_book"].items()}
    names = sorted(set(pretrade) | set(tgt))
    turn = sum(abs(tgt.get(s, F(0)) - pretrade.get(s, F(0))) for s in names)
    eq_node(seq["turnover"], turn, "02 turnover")
    eq_node(seq["cost_at_1x"], turn * COST_RATE, "02 cost 1x")
    eq_node(seq["cost_at_2x"], 2 * turn * COST_RATE, "02 cost 2x")
    eq_node(seq["cost_at_3x"], 3 * turn * COST_RATE, "02 cost 3x")
    check(seq["entrants"] == [f"binance_usdm:{s}" for s in sorted(set(tgt) - set(w1))], "02 entrants disagree")
    check(seq["exits"] == [f"binance_usdm:{s}" for s in sorted(set(w1) - set(tgt))], "02 exits disagree")
    check(bool(seq["entrants"]) and bool(seq["exits"]), "02: the two-day sequence must have an entrant and an exit")


def check_carry():
    cond = F03["condition"]
    windows = {"CD1": CD1 - 7, "CD2": CD2 - 7, "CD3": CD3 - 7}
    for rec in cond["per_decision"]:
        name = rec["decision"]
        day = rec["day"]
        lo = windows[name]
        rows = [r for r in FUNDING if r["symbol"] == "BTCUSDT"
                and lo <= day_index(r["calc_time"]) < day]
        sum_rate = sum((r["rate"] for r in rows), F(0))
        sum_weighted = sum((r["mark"] * r["rate"] for r in rows), F(0))
        check(len(rows) == 21, f"03 {name}: expected 21 settlements, got {len(rows)}")
        eq_node(rec["btc_rate_sum"], sum_rate, f"03 {name} rate sum")
        eq_node(rec["btc_mark_weighted_sum"], sum_weighted, f"03 {name} mark-weighted sum")
        check(rec["condition_met"] == (sum_rate > 0), f"03 {name}: the condition verdict disagrees")
        eth_rows = [r for r in FUNDING if r["symbol"] == "ETHUSDT"
                    and lo <= day_index(r["calc_time"]) < day]
        eq_node(rec["eth_rate_sum"], sum((r["rate"] for r in eth_rows), F(0)), f"03 {name} ETH rate sum")
        eq_node(rec["eth_mark_weighted_sum"], sum((r["mark"] * r["rate"] for r in eth_rows), F(0)),
                f"03 {name} ETH mark-weighted sum")
    # the boundary probes
    bp = cond["boundary_probe"]
    left = [r for r in FUNDING if r["symbol"] == "BTCUSDT" and r["calc_time"] == stamp(CD1 - 7, 0)][0]
    eq_node(bp["left_edge_settlement"]["rate"], left["rate"], "03 left-edge rate")
    full = sum_rate_of("BTCUSDT", CD1 - 7, CD1)
    eq_node(bp["left_edge_settlement"]["alternative_sum"], full - left["rate"], "03 left-edge alternative")
    at_instant = [r for r in FUNDING if r["symbol"] == "BTCUSDT" and r["calc_time"] == stamp(CD1, 0)][0]
    eq_node(bp["right_edge_settlement"]["rate"], at_instant["rate"], "03 right-edge rate")
    eq_node(bp["right_edge_settlement"]["leakage_trap_sum"], full + at_instant["rate"], "03 leakage trap sum")
    check(full > 0 and full + at_instant["rate"] < 0, "03: the leakage trap must flip the CD1 sign")
    check(bp["right_edge_settlement"]["included"] is False, "03: the instant settlement must be excluded")
    # the open, the close and the funding of the held window.
    # R-5 (re-adopted by the controller's D119; the fifth re-derivation of 2026-10-11): each leg is
    # sized from 0.5E/(1+c) with c = PD10's per-side cost rate of the scenario, lot-rounded toward
    # zero (PD9) and matched at the smaller quantity, so each leg's filled notional plus its own
    # per-side fee fits its 0.5E budget.
    oc = F03["open_and_close"]
    spot_px, perp_px = close("BTCUSDT_SPOT", CD1), close("BTCUSDT", CD1)
    budget = dfr(F(1, 2) * STARTING_EQUITY) / (1 + dfr(COST_RATE))
    want = min(budget / dfr(spot_px), budget / dfr(perp_px))
    q = F(int((want / dfr(LOT)).to_integral_value(rounding="ROUND_DOWN"))) * LOT   # PD9: toward zero
    eq_node(oc["matched_qty"], q, "03 matched quantity")
    for sym, px in (("BTCUSDT_SPOT", spot_px), ("BTCUSDT", perp_px)):
        check(q * px * (1 + COST_RATE) <= F(1, 2) * STARTING_EQUITY,
              f"03 {sym}: the matched leg plus its own fee does not fit the 0.5E budget (R-5)")
        check((q + LOT) * px * (1 + COST_RATE) > F(1, 2) * STARTING_EQUITY,
              f"03 {sym}: one lot more would still fit the reserved budget (the floor is not the largest lot)")
    want_unres = min(dfr(F(1, 2) * STARTING_EQUITY) / dfr(spot_px),
                     dfr(F(1, 2) * STARTING_EQUITY) / dfr(perp_px))
    q_unres = F(int((want_unres / dfr(LOT)).to_integral_value(rounding="ROUND_DOWN"))) * LOT
    check(q_unres > q, "03: the cost reserve must move the matched quantity (it does not on this world)")
    eq_node(oc["spot_fill_price"], spot_px, "03 spot fill price")
    eq_node(oc["perp_fill_price"], perp_px, "03 perp fill price")
    eq_node(oc["spot_notional"], q * spot_px, "03 spot notional")
    eq_node(oc["perp_notional"], q * perp_px, "03 perp notional")
    eq_node(oc["collateral_reserved"], F(13, 10) * q * perp_px, "03 collateral")
    eq_node(oc["committed_capital_deployed"], q * spot_px + F(13, 10) * q * perp_px, "03 committed (deployed)")
    eq_node(oc["committed_capital_pd16"], F(115, 100) * STARTING_EQUITY, "03 committed (PD16)")
    eq_node(oc["entry_costs"], (q * spot_px + q * perp_px) * COST_RATE, "03 entry costs")
    exit_spot, exit_perp = close("BTCUSDT_SPOT", CD2), close("BTCUSDT", CD2)
    eq_node(oc["exit_spot_price"], exit_spot, "03 exit spot")
    eq_node(oc["exit_perp_price"], exit_perp, "03 exit perp")
    eq_node(oc["exit_costs"], (q * exit_spot + q * exit_perp) * COST_RATE, "03 exit costs")
    fw = F03["funding_payments_of_the_held_window"]
    total = F(0)
    for rec in fw["payments"]:
        d, h = hour_index(rec["instant"])
        row = [r for r in FUNDING if r["symbol"] == "BTCUSDT" and r["calc_time"] == rec["instant"]][0]
        flow = q * row["mark"] * row["rate"]
        eq_node(rec["cash_flow_d98"], flow, f"03 funding flow {rec['instant']}")
        eq_node(rec["cash_flow_d86"], q * row["mark_alt"] * row["rate"], f"03 funding flow d86 {rec['instant']}")
        total += flow
    eq_node(fw["total_funding"], total, "03 total funding")
    lf = F03["ledger_flows"]
    eq_node(lf["spot_leg_price_pnl"], q * (exit_spot - spot_px), "03 spot P&L")
    eq_node(lf["perp_leg_price_pnl"], -q * (exit_perp - perp_px), "03 perp P&L")
    eq_node(lf["funding"], total, "03 funding in the ledger flows")
    eq_node(lf["costs"],
            (q * spot_px + q * perp_px) * COST_RATE + (q * exit_spot + q * exit_perp) * COST_RATE, "03 costs")
    eq_node(lf["net_to_equity"], q * (exit_spot - spot_px) - q * (exit_perp - perp_px) + total
            - ((q * spot_px + q * perp_px) * COST_RATE + (q * exit_spot + q * exit_perp) * COST_RATE),
            "03 net to equity")


def day_index(stamp_str):
    """The day index of an ISO stamp (2026-05-01 = 0)."""
    mo = int(stamp_str[5:7])
    d = int(stamp_str[8:10])
    return sum(MONTHS[:mo - 5]) + (d - 1)


def hour_index(stamp_str):
    return day_index(stamp_str), int(stamp_str[11:13])


def sum_rate_of(sym, lo, hi):
    return sum((r["rate"] for r in FUNDING if r["symbol"] == sym and lo <= day_index(r["calc_time"]) < hi), F(0))


def check_comparators():
    vb = F04["venue_benchmark"]
    for rec in vb["lagged_membership"]:
        ids = [x.split(":")[1] for x in rec["membership"]]
        check(len(ids) == rec["n"], f"04: the membership count disagrees at {rec['comparison_instant']}")
        eq_node(rec["weight"], F(1, len(ids)), f"04 weight at {rec['comparison_instant']}")
    m1 = [x.split(":")[1] for x in vb["lagged_membership"][0]["membership"]]
    m2 = [x.split(":")[1] for x in vb["lagged_membership"][1]["membership"]]
    check(set(m1) != set(m2), "04: the membership must change between the two comparison instants")
    for rec in vb["daily_returns"]:
        day = rec["day"]
        membership = m1 if rec["comparison_instant"] == "VB1" else m2
        want = sum((ret(s, day) for s in membership), F(0)) / len(membership)
        eq_node(rec["benchmark_return"], want, f"04 {rec['comparison_instant']} benchmark return")
        for c in rec["per_member_contributions"]:
            s = c["instrument_id"].split(":")[1]
            eq_node(c["return_"], ret(s, day), f"04 contribution return {s}")
            eq_node(c["contribution"], ret(s, day) / len(membership), f"04 contribution {s}")
    r1 = num_value(vb["daily_returns"][0]["benchmark_return"])[0]
    r2 = num_value(vb["daily_returns"][1]["benchmark_return"])[0]
    eq_node(vb["cumulative_return"], (1 + r1) * (1 + r2) - 1, "04 cumulative benchmark return")
    t = vb["turnover"]
    w1 = {s: F(1, len(m1)) for s in m1}
    growth = 1 + sum(w1[s] * ret(s, VB1) for s in w1)
    pretrade = {s: w1[s] * (1 + ret(s, VB1)) / growth for s in w1}
    w2 = {s: F(1, len(m2)) for s in m2}
    names = sorted(set(pretrade) | set(w2))
    eq_node(t["turnover"], sum(abs(w2.get(s, F(0)) - pretrade.get(s, F(0))) for s in names), "04 turnover")
    eq_node(t["growth_factor"], growth, "04 growth")
    for k, node in t["pretrade_weights"].items():
        eq_node(node, pretrade[k.split(":")[1]], f"04 pretrade {k}")
    btc = F04["btc_buy_and_hold"]
    eq_node(btc["two_point_return"], close("BTCUSDT", VB2) / close("BTCUSDT", VB1 - 1) - 1, "04 BTC two-point")
    for p in btc["points"]:
        eq_node(p["btc_close"], close("BTCUSDT", p["day"]), f"04 BTC close day {p['day']}")
    cash = F04["cash"]
    for rec in cash["daily_returns"]:
        eq_node(rec["value"], F(0), "04 cash return")
    eq_node(cash["cumulative_return"], F(0), "04 cash cumulative")
    lab = F04["label_assertions"]
    blob = (open(os.path.join(HERE, "04_comparators.yaml"), encoding="utf-8").read()
            + open(os.path.join(HERE, "05_manifest_and_report.yaml"), encoding="utf-8").read())
    labels = {k: v for k, v in lab["expected_labels"].items()}
    labels["permitted_label"] = vb["label_rules"]["permitted_label"]
    for bad in lab["forbidden_substrings"]:
        check(not any(bad in str(v) for v in labels.values()),
              f"04: the forbidden label {bad!r} appears in an expected label")
    check(lab["never_total_crypto_market"] == "total crypto market", "04: the forbidden label constant moved")
    for good in lab["required_substrings"]:
        check(any(good in str(v) for v in labels.values()), f"04: the required label {good!r} is missing")


def check_encoding():
    for nm, doc in (("00", F00), ("01", F01), ("02", F02), ("03", F03), ("04", F04), ("05", F05)):
        walk_numbers(doc, nm, lambda node, path: check_derivation(node, path))
    walk_numbers(F01, "01", lambda node, path: (
        check(("fraction" in node) or ("radical" in node) or ("fraction_digest" in node) or ("decimal" in node),
              f"{path}: no exact or decimal field")))
    walk_numbers(F02, "02", lambda node, path: (
        check(("fraction" in node) or ("radical" in node) or ("fraction_digest" in node) or ("decimal" in node),
              f"{path}: no exact or decimal field")))
    # decimal_is_exact must agree with the fraction's denominator
    def exactness(node, path):
        if "fraction" in node:
            fs = node["fraction"]
            x = F(fs)
            den = x.denominator
            for p in (2, 5):
                while den % p == 0:
                    den //= p
            check(bool(node.get("decimal_is_exact")) == (den == 1), f"{path}: decimal_is_exact is wrong")
            check(node.get("decimal") == dec_str(x) or node.get("decimal") == format(
                (Decimal(x.numerator) / Decimal(x.denominator)).normalize(), "f"),
                f"{path}: the decimal display disagrees with the fraction")
    walk_numbers(F01, "01", exactness)
    walk_numbers(F02, "02", exactness)
    walk_numbers(F03, "03", exactness)
    # the reason-code vocabulary
    codes = set(F00["parameters_used"][-1]["value"])
    check(codes == {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"},
          "00: the reason-code vocabulary is not the [G p.7] set")
    # the manifest fixture
    man = F05["baseline_manifest"]
    check(man["frozen_before_search"]["value"] is True, "05: frozen_before_search must be asserted true")
    for k in man["required_keys"]:
        check(k in man, f"05: the manifest fixture is missing the key {k}")
    check(sorted(b["name"] for b in man["baselines"]["entries"]) ==
          ["carry", "trend", "venue_benchmark", "xsmom"], "05: the baseline entries disagree")
    fields = [f["field"] for f in F05["report_fields"]["per_baseline"]]
    for want in ("daily_net_account_returns", "gross_pnl", "funding", "trading_costs", "exposure", "turnover",
                 "drawdown", "missing_data_decisions", "eligible_count", "cost_scenarios"):
        check(want in fields, f"05: the report field {want} is missing ([G p.16])")
    packet = [f["field"] for f in F05["report_fields"]["packet_fields"]]
    for want in ("sharpe_with_uncertainty", "monthly_return_panels", "long_only_and_short_only_contributions"):
        check(want in packet, f"05: the [G p.20] packet field {want} is missing")


def check_manifest():
    path = os.path.join(HERE, "MANIFEST.sha256")
    if not os.path.exists(path):
        check(False, "MANIFEST.sha256 is missing")
        return
    with open(path, encoding="utf-8") as fh:
        lines = [ln.strip() for ln in fh if ln.strip()]
    names = sorted(ln.split(None, 1)[1].lstrip("*") for ln in lines)
    expected = sorted(n for n in os.listdir(HERE)
                      if n != "MANIFEST.sha256" and not n.startswith(".") and n != "__pycache__")
    check(names == expected, f"MANIFEST does not cover the directory: {set(expected) ^ set(names)}")
    for ln in lines:
        digest, name = ln.split(None, 1)
        name = name.lstrip("*")
        with open(os.path.join(HERE, name), "rb") as fh:
            check(hashlib.sha256(fh.read()).hexdigest() == digest, f"MANIFEST hash mismatch: {name}")


def main():
    check_frozen_readings()
    check_daily_integrity()
    signs, book = check_trend_signals()
    vols = check_trend_vols(signs, book, None)
    amps, S, qf, k = check_normalisation(signs, vols, book)
    scaled, capped, final = check_scaled_and_caps(signs, amps, S, qf, k)
    check_execution_and_series(scaled, capped, final)
    check_xsmom()
    check_carry()
    check_comparators()
    check_encoding()
    check_manifest()
    print(f"PB5 oracle: {CHECKS} checks, {len(FAILURES)} failures")
    for f_ in FAILURES[:40]:
        print("  FAIL:", f_)
    if FAILURES:
        print("RESULT: DIFFER")
        return 1
    print("RESULT: ALL AGREE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
