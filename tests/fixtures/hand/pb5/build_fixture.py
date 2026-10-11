#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""GENERATOR of the PB5 hand fixtures (tests/fixtures/hand/pb5/).

Independent fixture author for AI Quant Phase 0B work package PB5 (three fixed crypto baselines + the
venue return benchmark + the baseline report, [G p.16]).  Every expected value is derived BY
HAND-STYLE ARITHMETIC (exact Fractions; irrational roots kept symbolic with exact radicands) from [G] =
docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf pages 15, 16 and 19 read in full
(plus pp.8, 13, 14, 17, 20, 34), docs/plan_phase0b.md (frozen, D82) PB5 + PD5, PD11, PD16, PD18, PD19,
PD20, PD21, PD22, PD23, PD27, PD29, docs/decision_log.md D82-D88, D98, D99, D102, D105 (plus the
controller's D119 re-adoption of PB3's R-5 carry-leg cost reserve, recorded in SCHEMA.md section 7) and
specs/crypto_spec.yaml (FROZEN_v1, D105) BEFORE any PB5 production code exists ([G p.8]).  No file
under src/ was read; no project code is imported.  Fictional instruments, synthetic prices, REAL UTC
calendar (24/7).  PB5's fixtures cover the BASELINE RULES and TARGET CONSTRUCTION on top of PB3
(ledger accounting) and PB4 (cost/risk/caps law); the ledger identity and the per-fill cost arithmetic
are NOT re-derived here — they are referenced to tests/fixtures/hand/pb3 and pb4.

Run:  python3 build_fixture.py
"""
from __future__ import annotations

import csv
import hashlib
import os
from decimal import Decimal, getcontext, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
getcontext().prec = 200

# ==================================================================================================
# A. timeline
# ==================================================================================================
DAY0_MS = 1777593600000          # 2026-05-01T00:00:00.000Z
HOUR_MS = 3600000
N_DAYS = 120                     # days 0..119 -> 2026-05-01 .. 2026-08-28


def day_open_ms(d):
    return DAY0_MS + d * 86400000


def day_close_ms(d):
    return day_open_ms(d) + 86400000 - 1


def hour_open_ms(d, h):
    return day_open_ms(d) + h * HOUR_MS


def hour_close_ms(d, h):
    return hour_open_ms(d, h) + HOUR_MS - 1


def _ymd(days):
    z = days + 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    dd = doy - (153 * mp + 2) // 5 + 1
    mo = mp + (3 if mp < 10 else -9)
    return (y + (1 if mo <= 2 else 0), mo, dd)


def iso(ms):
    sec, msec = divmod(ms, 1000)
    days, rem = divmod(sec, 86400)
    y, mo, dd = _ymd(days)
    hh, rem = divmod(rem, 3600)
    mm, ss = divmod(rem, 60)
    return f"{y:04d}-{mo:02d}-{dd:02d}T{hh:02d}:{mm:02d}:{ss:02d}.{msec:03d}Z"


def day_iso(d):
    return iso(day_open_ms(d))


def date_iso(d):
    return day_iso(d)[:10]


TD_DAY = 100                     # 2026-08-09 trend decision, execution day of the trend book
HOLD_DAYS = (100, 101, 102)
XD1, XD2, XD3 = 110, 111, 112    # 2026-08-19 / 08-20 / 08-21 xsmom decisions
VB1, VB2 = 110, 111              # venue-benchmark comparison instants
CD1, CD2, CD3 = 112, 113, 114    # 2026-08-21 / 08-22 / 08-23 carry decisions
T_DAYS = {"T1": 72, "T2": 78, "T3": 86, "T4": 94}
X_DAYS = {"X0": 101, "X0b": 102, "X1": 104, "X2": 107, "X3": 109, "X4": 110, "D111": 111}
FILL_HOUR = 1
FUNDING_HOURS = (0, 8, 16)

# ==================================================================================================
# B. the world
# ==================================================================================================
A = {"e": F(1, 80), "v1": F(1, 40), "v2": F(1, 20), "v3": F(3, 40), "v4": F(1, 10), "v5": F(1, 8)}

ROSTER = [
    dict(id="AAAUSDT", base="AAA", a=A["v4"], td=("T3", "T4"), s=-1,
         steps=(("X3", F(-1, 10)),), pre=((20, F(-3, 10)),), first=0),
    dict(id="BBBUSDT", base="BBB", a=A["v3"], td=("T3", "T4"), s=-1,
         steps=(), pre=((20, F(-2, 5)),), first=0),
    dict(id="CCCUSDT", base="CCC", a=A["v5"], td=("T3", "T4"), s=+1,
         steps=(), pre=((20, F(1, 2)),), first=0),
    dict(id="DDDUSDT", base="DDD", a=F(0), td=(), s=0,
         steps=(), pre=(), first=0),
    dict(id="EEEUSDT", base="EEE", a=A["e"], td=("T1", "T2"), s=+1,
         steps=(("X0", F(1, 40)), ("X3", F(-1, 8))), pre=((35, F(3, 20)),), first=0),
    dict(id="FFFUSDT", base="FFF", a=A["v2"], td=("T3", "T4"), s=-1,
         steps=(("X0b", F(1, 40)),), pre=((35, F(-9, 20)),), first=0),
    dict(id="GGGUSDT", base="GGG", a=A["v3"], td=("T1", "T2"), s=-1,
         steps=(("X2", F(1, 40)), ("X0b", F(-1, 40)), ("X3", F(-1, 10))),
         pre=((35, F(-7, 20)),), first=10),
    dict(id="HHHUSDT", base="HHH", a=A["v2"], td=("T1", "T2"), s=-1,
         steps=(("X0", F(-1, 20)), ("D111", F(1, 100))), pre=((35, F(-3, 10)),), first=0, gap_days=(95,)),
    dict(id="IIIUSDT", base="III", a=A["v1"], td=("T1", "T2"), s=+1,
         steps=(("X0", F(3, 40)), ("X2", F(1, 10))), pre=((35, F(1, 2)),), first=0),
    dict(id="JJJUSDT", base="JJJ", a=A["v3"], td=("T3", "T4"), s=+1,
         steps=(), pre=((35, F(-1, 4)),), first=0),
    dict(id="KKKUSDT", base="KKK", a=A["v2"], td=("T3", "T4"), s=+1,
         steps=(), pre=((35, F(9, 20)),), first=0),
    dict(id="LLLUSDT", base="LLL", a=A["v4"], td=("T1", "T2"), s=+1,
         steps=(("X0", F(1, 40)), ("X2", F(1, 20)), ("X4", F(1, 5))),
         pre=((35, F(2, 5)),), first=0),
    dict(id="MMMUSDT", base="MMM", a=A["v1"], td=("T3", "T4"), s=+1,
         steps=(), pre=((35, F(7, 20)),), first=0),
    dict(id="NNNUSDT", base="NNN", a=A["v3"], td=("T1", "T2"), s=+1,
         steps=(("X0", F(3, 40)), ("X1", F(3, 40))), pre=((35, F(9, 20)),), first=0),
    dict(id="OOOUSDT", base="OOO", a=A["v4"], td=("T1", "T2"), s=+1,
         steps=(("X1", F(1, 20)), ("X3", F(3, 40))), pre=((35, F(3, 10)),), first=0),
    dict(id="PPPUSDT", base="PPP", a=A["v1"], td=("T1", "T2"), s=-1,
         steps=(("X0", F(1, 40)), ("X1", F(-1, 40))), pre=((35, F(-11, 50)),), first=0),
    dict(id="QQQUSDT", base="QQQ", a=A["v4"], td=("T3", "T4"), s=+1,
         steps=(("D111", F(2, 100)),), pre=((35, F(1, 2)),), first=0),
    dict(id="RRRUSDT", base="RRR", a=A["v4"], td=("T1", "T3"), s=+1,
         steps=(), pre=((35, F(3, 25)),), first=80),
    dict(id="SSSUSDT", base="SSS", a=A["v1"], td=("T3", "T4"), s=+1,
         steps=(), pre=((35, F(1, 4)),), first=0),
    dict(id="TTTUSDT", base="TTT", a=A["v3"], td=("T1", "T2"), s=-1,
         steps=(("X3", F(1, 40)), ("D111", F(4, 100))), pre=((35, F(1, 5)),), first=0),
    dict(id="BTCUSDT", base="BTC", a=A["v2"], td=("T1", "T2"), s=-1,
         steps=(("X1", F(1, 40)), ("X2", F(-1, 8)), ("D111", F(2, 100))), pre=(), first=0),
    dict(id="ETHUSDT", base="ETH", a=A["v5"], td=("T3", "T4"), s=-1,
         steps=(("X4", F(1, 5)), ("D111", F(-3, 100))), pre=(), first=0),
    dict(id="WWWUSDT", base="WWW", a=F(0), td=(), s=0,
         steps=(("D111", F(3, 100)),), pre=(), first=0),
]
SPOT_IDS = ("BTCUSDT_SPOT", "ETHUSDT_SPOT")
ALL_IDS = [r["id"] for r in ROSTER]
SKIPPED_TREND = ("GGGUSDT", "HHHUSDT", "RRRUSDT")
BASELINE_IDS = [r["id"] for r in ROSTER if r["id"] != "WWWUSDT"]   # WWWUSDT is benchmark-membership only
XD3_IDS = ("AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT", "FFFUSDT", "IIIUSDT",
           "JJJUSDT", "KKKUSDT", "LLLUSDT", "MMMUSDT", "NNNUSDT", "OOOUSDT", "PPPUSDT", "QQQUSDT")
ROLE = {
    "WWWUSDT": "the benchmark-membership instrument: eligible at the day-109 decision and ineligible at the day-110 decision (a declared input), so the equal-weight benchmark's LAGGED membership differs between VB1 and VB2 (PPPUSDT enters, WWWUSDT leaves) with the size unchanged at 22",

    "AAAUSDT": "trend short (pre-step -30%), high-vol T-amplitude 1/10, xsmom bottom leg at XD1",
    "BBBUSDT": "trend short, T-amplitude 3/40",
    "CCCUSDT": "trend long with the largest xsmom 30-day wins (+50% pre-step, T3/T4 +12.5% x2); rank 1 at XD1, drops out of the top leg at XD2 (a -20% day-110 move)",
    "DDDUSDT": "the FLAT instrument: every return is exactly zero over the whole world, so the 90-day cumulative is exactly 0 -> the trend signal is FLAT ([G p.16]); its 30-day vol is exactly 0",
    "EEEUSDT": "the low-vol instrument (T-amplitude 1/80): the largest inverse-vol weight, so the 10% instrument cap binds after scaling; xsmom bottom-leg entry at XD2",
    "FFFUSDT": "trend short, T-amplitude 1/20",
    "GGGUSDT": "the PD22 warm-up skip: exactly 90 usable closes at TD (needs 91 for 90 returns) -- skipped, never ineligible",
    "HHHUSDT": "the incomplete-window skip: one declared outage day (day 95) inside the trailing 31 closes",
    "IIIUSDT": "trend long, T-amplitude 1/40 (a large inverse-vol weight), xsmom top leg at both decisions",
    "JJJUSDT": "trend short (the 90-day cumulative is -13.3% while its T-steps are UP: the pre-step dominates); the xsmom rank-4/5 tie member that WINS the PD5 tie-break",
    "KKKUSDT": "trend long, T-amplitude 1/20",
    "LLLUSDT": "the xsmom top-leg ENTRANT at XD2 (a +20% day-110 move lifts it from rank 8 to rank 1)",
    "MMMUSDT": "trend long, T-amplitude 1/40",
    "NNNUSDT": "the xsmom rank-4/5 tie member that LOSES the PD5 tie-break (id ascending)",
    "OOOUSDT": "trend long, T-amplitude 1/10",
    "PPPUSDT": "trend short; declared ineligible at XD2 (input reason) so it leaves the ranking",
    "QQQUSDT": "trend long, T-amplitude 1/10, xsmom top leg at both decisions",
    "RRRUSDT": "the late-listing instrument: first archived bar day 80, so its 31-close window is complete only at XD2 (it ENTERS the ranking there) and it skips the trend",
    "SSSUSDT": "trend long, T-amplitude 1/40",
    "TTTUSDT": "trend long with a SMALL 90-day cumulative (+2.67% compounded / +5.00% arithmetic): the two readings of 'cumulative return' stay sign-identical",
    "BTCUSDT": "the carry perpetual; xsmom bottom-leg ENTRANT at XD2 (the day-110 move)",
    "ETHUSDT": "the carry arm that never opens (its trailing 168-hour funding sum is negative at CD1); xsmom bottom-leg EXIT at XD2",
}
READINGS = [
    ("R-1", "the eligible universe per decision is an INPUT of this fixture (the PB2 ledger's output); the baselines only skip PD22 window failures and never re-decide eligibility (plan section 2 fixture scope, PB2 fixtures own the rule)"),
    ("R-2", "'cumulative return' is read as the compounded product minus 1 (the primary reading, matching the equity 0A convention); the arithmetic sum of the same returns is published beside it as a labelled ALTERNATIVE and the world is DESIGNED so both readings give the same sign / the same ranking (asserted in the oracle)"),
    ("R-3", "the PD20 fill price at the 01:00 open is a declared thin-tape dip of 1% inside the execution day (the hourly bars show hours 0 at the day-99 close, hours 1..11 at the fill level, hours 12..23 at the day's close); without it the zero-latency price and the fill price would coincide on a gapless 24/7 tape and the delay rule could not be observed"),
    ("R-4", "the trend sizing and the vol-target covariance use the SAME window (the trailing 30 completed daily returns through the preceding UTC day, PD11 + PD22) with the population (n=30) estimator and the sqrt(365) annualization frozen by D102; the n-1 and sqrt(252) alternatives are not published but the exact return series is, so either is a two-line recompute"),
    ("R-5", "the book is normalized to gross 0.98 and THEN scaled by the vol-target scalar k, then the instrument cap is applied AFTER scaling (excess to cash, never redistributed) -- the PB4 SCHEMA section 4 pipeline (R-caps-order, R-scalar), applied here at the baseline layer and not re-argued"),
    ("R-6", "the marks equal the trade closes everywhere except BTC's carry window, where the perp mark steps +1% at the 08:00 bar of day 112 so the D98 settlement mark differs from the D86 alternative (published per settlement); the mark/trade dislocation stress is PB4's"),
    ("R-7", "the funding condition at a carry decision uses the trailing 168-hour sum of the RATES (the primary reading, sign-relevant for the short leg and computable before any position exists); the mark-weighted sum (sum of M*f) is published beside it as a labelled ALTERNATIVE and the world is designed so both readings agree in sign (asserted in the oracle)"),
    ("R-8", "the fixture's funding payments are the cash flows of the position actually held ([G p.17]); the ledger identity, the lot rounding of the pair and the per-fill cost arithmetic are NOT re-derived here (tests/fixtures/hand/pb3 section 6 R-1/R-5 and 05_carry.yaml own them)"),
    ("R-9", "the trend book's daily net account return is the day's equity change divided by the 1.0 starting equity denominator (PD16/PD22's 'trend book on 1.0 with the PD21 buffer disclosed'), held constant across the three days"),
    ("R-10", "the world is synthetic and event-driven: each instrument's daily path is a handful of declared one-day steps, so most days are genuine zero returns (not missing bars: every daily bar has 24/24 hours and a positive close); the PD23 zero-volume stale case and the gap classifications are PB2/PB3's"),
]
LOT_STEP = F(1, 1000)
TICK_SIZE = F(1, 100)
MIN_NOTIONAL = F(10)
HOURLY_VOLUME = {r["id"]: F(40000000) for r in ROSTER}
HOURLY_VOLUME["BTCUSDT"] = F(9000000)
HOURLY_VOLUME["ETHUSDT"] = F(7000000)
HOURLY_VOLUME.update({"BTCUSDT_SPOT": F(9000000), "ETHUSDT_SPOT": F(7000000)})
STARTING_EQUITY = F(100000)
TREND_RATE = F(1, 10000)
COST_RATE = F(10, 10000)        # PD10: taker 5 bp + half-spread 2 bp + impact 3 bp = 10 bp per side of
                                # fill notional = 0.001 at 1x (the 2x/3x scenarios are exact multiples)
BASE_PRICE = F(1000)

# BTC / ETH carry-window prices (days <= 111 flat, so the trend/xsmom windows are unaffected)
BTC_PRE = F(50000)
BTC_SPOT_STEPS = {112: F(1, 500), 113: F(1, 500)}     # +0.2%/day
BTC_PERP_STEP = (112, 8, F(101, 100))                 # +1% at the 08:00 bar of day 112
ETH_PRE = F(3000)


def _btc_rates():
    """The carry condition's rate design (see 03_carry_condition.yaml and SCHEMA.md R-11):
    S1 = days 105..111  = +6/10000   (CD1: positive -> OPEN)
    S2 = days 106..112  = -8/10000   (CD2: negative -> CLOSE)
    S3 = days 107..113  = 0 EXACTLY  (CD3: exactly zero -> NOT positive, so no position)
    and the settlement at the CD1 instant (day 112 00:00) is -20/10000, so wrongly including it
    turns S1 into -14/10000: the PD19 leakage trap FLIPS the CD1 decision."""
    return {
        (105, 0): F(-5, 10000), (105, 8): F(-3, 10000), (105, 16): F(-2, 10000),
        (106, 0): F(-6, 10000), (106, 8): F(-2, 10000), (106, 16): F(-2, 10000),
        (107, 0): F(18, 10000), (107, 8): F(2, 10000), (107, 16): F(2, 10000),
        (108, 0): F(4, 10000), (108, 8): F(-1, 10000), (108, 16): F(-3, 10000),
        (109, 0): F(2, 10000), (109, 8): F(-1, 10000), (109, 16): F(-1, 10000),
        (110, 0): F(6, 10000), (110, 8): F(-2, 10000), (110, 16): F(-2, 10000),
        (111, 0): F(6, 10000), (111, 8): F(-2, 10000), (111, 16): F(-2, 10000),
        (112, 0): F(-20, 10000), (112, 8): F(-2, 10000), (112, 16): F(-2, 10000),
        (113, 0): F(-1, 10000), (113, 8): F(-1, 10000), (113, 16): F(0),
    }


BTC_RATES = _btc_rates()
ETH_RATES = {(d, h): F(-1, 10000) for d in range(105, 115) for h in FUNDING_HOURS}


def is_perp(iid):
    return not iid.endswith("_SPOT")


def base_price_of(iid):
    if iid in ("BTCUSDT", "BTCUSDT_SPOT"):
        return BTC_PRE
    if iid in ("ETHUSDT", "ETHUSDT_SPOT"):
        return ETH_PRE
    return BASE_PRICE


def price_of(iid, day):
    """Exact close of `day`: the product of EVERY declared one-day return through that day (the world's
    step table), so the CSV bars and the fixture's return arithmetic can never disagree."""
    base_id = iid.replace("_SPOT", "") if iid.endswith("_SPOT") else iid
    p = base_price_of(iid)
    row = next(r for r in ROSTER if r["id"] == base_id)
    for d, amp in row["pre"]:
        if day >= d:
            p *= 1 + amp
    for k in row["td"]:
        if day >= T_DAYS[k]:
            p *= 1 + F(row["s"]) * row["a"]
    for k, amp in row["steps"]:
        if day >= X_DAYS[k]:
            p *= 1 + amp
    if iid in ("BTCUSDT", "BTCUSDT_SPOT"):
        for d in sorted(BTC_SPOT_STEPS):
            if day >= d:
                p *= 1 + BTC_SPOT_STEPS[d]
        if iid == "BTCUSDT" and day > BTC_PERP_STEP[0]:
            p *= BTC_PERP_STEP[2]
    return p


def mark_of(iid, day, hour):
    """The venue mark at (day, hour): the trade close, except the BTC perp, whose mark steps +1% at
    the 08:00 bar of day 112 (so the D98 settlement mark differs from the D86 close-of-previous-bar
    alternative in the carry window).  R-6."""
    p = price_of(iid, day)
    if iid == "BTCUSDT" and day == 112 and hour >= 8:
        p = p * BTC_PERP_STEP[2]
    return p


def funding_rate(iid, day, hour):
    """The realized settlement rate.  Every trend-book instrument (BTC and ETH included) pays the
    declared 1 bp on the holding days; the carry window's rates live in BTC_RATES / ETH_RATES."""
    if iid in ("BTCUSDT", "BTCUSDT_SPOT"):
        r = BTC_RATES.get((day, hour))
        if r is not None:
            return r
    if iid in ("ETHUSDT", "ETHUSDT_SPOT"):
        r = ETH_RATES.get((day, hour))
        if r is not None:
            return r
    if day in HOLD_DAYS and hour in FUNDING_HOURS:
        return TREND_RATE
    return F(0)


def lot_round_down(x, step):
    n = F(x) / step
    return F(n.numerator // n.denominator) * step


def dstr(x):
    """The EXACT decimal string of a rational whose denominator is 2^a*5^b (the world's prices are
    products of such fractions): the CSV carries the exact value, never a rounded one."""
    x = F(x)
    den, a, b = x.denominator, 0, 0
    while den % 2 == 0:
        den //= 2
        a += 1
    while den % 5 == 0:
        den //= 5
        b += 1
    assert den == 1, f"not an exact decimal: {x}"
    k = max(a, b)
    scaled = x * (10 ** k)
    assert scaled.denominator == 1
    n = scaled.numerator
    sign = "-" if n < 0 else ""
    s = str(abs(n)).rjust(k + 1, "0")
    return sign + (s[:-k] + "." + s[-k:] if k else s)


def dfrac(x):
    x = F(x)
    return Decimal(x.numerator) / Decimal(x.denominator)


def frac_str(x):
    x = F(x)
    return str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}"


def decimal_display(x):
    x = F(x)
    den = x.denominator
    for p in (2, 5):
        while den % p == 0:
            den //= p
    exact = den == 1
    d = Decimal(x.numerator) / Decimal(x.denominator)
    if exact:
        return format(d.normalize(), "f"), True
    q = d.quantize(Decimal(1).scaleb(d.adjusted() - 15 + 1), rounding=ROUND_HALF_EVEN)
    return format(q, "f"), False


def sig25(d):
    if d == 0:
        return "0"
    return format(d.quantize(Decimal(1).scaleb(d.adjusted() - 25 + 1), rounding=ROUND_HALF_EVEN), "f")


def N(value, derivation):
    x = F(value)
    fs = frac_str(x)
    dec, exact = decimal_display(x)
    if len(fs) > 200:
        return dict(decimal=dec, decimal_is_exact=False,
                    fraction_digest="sha256:" + hashlib.sha256(fs.encode()).hexdigest(),
                    fraction_chars=len(fs), derivation=derivation)
    return dict(fraction=fs, decimal=dec, decimal_is_exact=exact, derivation=derivation)


def sqfree(x):
    """sqrt(x) = coeff*sqrt(rad), rad squarefree (x > 0 exact)."""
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


def RAD(coeff, rad, derivation):
    c, r = F(coeff), F(rad)
    v = dfrac(c) * dfrac(r).sqrt()
    return dict(radical=dict(coefficient=frac_str(c), radicand=frac_str(r)),
                decimal=sig25(v), decimal_is_exact=False, derivation=derivation)


class Num(dict):
    pass


class Rad(dict):
    pass


class MyDumper(yaml.SafeDumper):
    pass


def _num_rep(dumper, data):
    return dumper.represent_mapping("tag:yaml.org,2002:map", dict(data), flow_style=True)


MyDumper.add_representer(Num, _num_rep)
MyDumper.add_representer(Rad, _num_rep)
MyDumper.add_representer(F, lambda d, x: d.represent_str(frac_str(x)))


def n_num(value, derivation):
    return Num(N(value, derivation))


def n_rad(coeff, rad, derivation):
    return Rad(RAD(coeff, rad, derivation))


HEADER = (
    "# PB5 crypto-baselines hand fixture (independent oracle; synthetic world on the REAL UTC\n"
    "# calendar 2026-05-01 .. 2026-08-28, 24/7).  Written by the fixture author from [G] pages 15, 16\n"
    "# and 19 (read in full) plus pp.8, 13, 14, 17, 20, 34; docs/plan_phase0b.md (frozen, D82) PB5 and\n"
    "# PD5, PD11, PD16, PD18, PD19, PD20, PD21, PD22, PD23, PD27, PD29; docs/decision_log.md D82-D88,\n"
    "# D98, D99, D102, D105; specs/crypto_spec.yaml (FROZEN_v1, D105) -- BEFORE any PB5 production code\n"
    "# exists ([G p.8]); no file under src/ was read.  Every computed number is\n"
    "# {fraction, decimal, decimal_is_exact, derivation}; irrational roots use the radical form\n"
    "# {radical: {coefficient, radicand}, decimal (25 digits), decimal_is_exact: false, derivation}.\n"
    "# Schema, readings and the escalation list: tests/fixtures/hand/pb5/SCHEMA.md.  Generated by\n"
    "# build_fixture.py; re-derived independently by verify_oracle.py.\n")


def write_yaml(name, doc):
    with open(os.path.join(HERE, name), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(HEADER)
        yaml.dump(doc, fh, Dumper=MyDumper, sort_keys=False, default_flow_style=False,
                  width=200, allow_unicode=True)


def write_csvs():
    with open(os.path.join(HERE, "bars_daily.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["instrument_id", "symbol", "day", "date", "close", "quote_volume", "hours"])
        for iid in list(ALL_IDS) + list(SPOT_IDS):
            first = 0
            gap = ()
            for r in ROSTER:
                if r["id"] == iid:
                    first = r["first"]
                    gap = r.get("gap_days", ())
            for d in range(N_DAYS):
                if d < first or d in gap:
                    continue
                p = price_of(iid, d)
                venue = "binance_spot" if iid.endswith("_SPOT") else "binance_usdm"
                w.writerow([f"{venue}:{iid}", iid, d, date_iso(d), dstr(p),
                            f"{float(HOURLY_VOLUME[iid] * 24):.2f}", 24])
    with open(os.path.join(HERE, "hourly_fill_bars.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["instrument_id", "symbol", "open_time", "close_time", "open", "high", "low",
                    "close", "volume", "quote_volume", "kind"])
        for iid in ALL_IDS:
            if iid in SKIPPED_TREND:
                continue
            o, f_, c = price_of(iid, 99), fill_price_of(iid), price_of(iid, 100)
            for h in range(24):
                lvl = o if h == 0 else (f_ if h < 12 else c)
                w.writerow([f"binance_usdm:{iid}", iid, iso(hour_open_ms(100, h)),
                            iso(hour_close_ms(100, h)), dstr(lvl), dstr(lvl),
                            dstr(lvl), dstr(lvl),
                            f"{float(HOURLY_VOLUME[iid] / lvl):.6f}",
                            f"{float(HOURLY_VOLUME[iid]):.2f}",
                            "trend_execution_day" if h == 1 else "trend_execution_day_other_hours"])
        for iid in ("BTCUSDT", "BTCUSDT_SPOT", "ETHUSDT", "ETHUSDT_SPOT"):
            venue = "binance_spot" if iid.endswith("_SPOT") else "binance_usdm"
            for d in (112, 113, 114):
                for h in range(24):
                    if iid == "BTCUSDT":
                        lvl = mark_of(iid, d, h)
                    else:
                        lvl = price_of(iid, d)
                    w.writerow([f"{venue}:{iid}", iid, iso(hour_open_ms(d, h)),
                                iso(hour_close_ms(d, h)), dstr(lvl), dstr(lvl),
                                dstr(lvl), dstr(lvl),
                                f"{float(HOURLY_VOLUME[iid] / lvl):.6f}",
                                f"{float(HOURLY_VOLUME[iid]):.2f}",
                                "carry_fill_or_settlement_hour"])
    with open(os.path.join(HERE, "funding.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["instrument_id", "calc_time", "funding_interval_hours", "rate",
                    "settlement_mark", "settlement_mark_alternative_d86"])
        for iid in ALL_IDS:
            for d in HOLD_DAYS:
                for h in FUNDING_HOURS:
                    rate = funding_rate(iid, d, h)
                    m = mark_of(iid, d, h)
                    w.writerow([f"binance_usdm:{iid}", iso(hour_open_ms(d, h)), 8, frac_str(rate),
                                dstr(m), dstr(m)])
        for iid in ("BTCUSDT", "ETHUSDT"):
            for d in range(105, 115):
                for h in FUNDING_HOURS:
                    rate = funding_rate(iid, d, h)
                    m = mark_of(iid, d, h)
                    prev = mark_of(iid, d, h) if h > 0 else mark_of(iid, d - 1, 23)
                    alt = mark_of(iid, d, h - 1) if h > 0 else mark_of(iid, d - 1, 23)
                    w.writerow([f"binance_usdm:{iid}", iso(hour_open_ms(d, h)), 8, frac_str(rate),
                                dstr(m), dstr(alt)])


def write_instruments():
    doc = {
        "schema_version": 1,
        "fixture": "pb5/instruments",
        "note": ("metadata rows (PD5 instrument_id scheme; PB2 table contract).  Fictional instruments, "
                 "multiplier 1, linear stablecoin-margined perpetuals (PD28) plus the two carry spot "
                 "legs.  PB3/PB4 fixtures carry the same conventions."),
        "instruments": [],
    }
    for r in ROSTER:
        doc["instruments"].append(dict(
            instrument_id=f"binance_usdm:{r['id']}", symbol=r["id"], venue="binance_usdm",
            base=r["base"], quote="USDT", settle="USDT", contract_type="PERPETUAL", multiplier=1,
            lot_step=frac_str(LOT_STEP), tick_size=frac_str(TICK_SIZE),
            min_notional=frac_str(MIN_NOTIONAL), funding_interval_hours=8,
            first_archived_bar_day=r["first"], role="perpetual"))
    for s in SPOT_IDS:
        doc["instruments"].append(dict(
            instrument_id=f"binance_spot:{s}", symbol=s, venue="binance_spot",
            base=s.split("USDT")[0], quote="USDT", settle="USDT", contract_type="SPOT", multiplier=1,
            lot_step=frac_str(LOT_STEP), tick_size=frac_str(TICK_SIZE),
            min_notional=frac_str(MIN_NOTIONAL), funding_interval_hours=None,
            first_archived_bar_day=0,
            role="carry spot leg ([G p.16] matched long-spot/short-perpetual; [G p.13] BTC/ETH only)"))
    write_yaml("instruments.yaml", doc)


def fill_price_of(iid):
    """PD20 fill price = the open of the hourly bar that opens one hour after the 00:00 decision.
    The fixture declares a thin-tape dip of 1% inside the 01:00 bar (reading R-3), so the fill price
    differs from both the 00:00 decision price and the day's close."""
    return price_of(iid, 99) * (1 - F(1, 100))


# ==================================================================================================
# C. analysis (exact)
# ==================================================================================================
def usable_closes(iid, through_day):
    """Number of usable daily bars at the 00:00 decision of `through_day`+1 (PD6/D86: the bars of
    days 0..through_day; the PD23 usable rule: 24/24 hours and a positive close)."""
    row = next(r for r in ROSTER if r["id"] == iid)
    first = row["first"]
    gap = set(row.get("gap_days", ()))
    if through_day < first:
        return 0
    return len([d for d in range(first, through_day + 1) if d not in gap])


def sign_window_returns(iid):
    """The 90 completed daily close-to-close returns through the day before the TD_DAY decision
    (days 10..99) as {day: return} (unlisted days are exactly 0)."""
    row = next(r for r in ROSTER if r["id"] == iid)
    r = {}
    for d, amp in row["pre"]:
        if 10 <= d <= 99:
            r[d] = F(amp)
    for k in row["td"]:
        if 10 <= T_DAYS[k] <= 99:
            r[T_DAYS[k]] = F(row["s"]) * row["a"]
    return r


def vol_window_returns(iid):
    """The 30 completed daily returns over days 70..99."""
    row = next(r for r in ROSTER if r["id"] == iid)
    r = {T_DAYS[k]: F(row["s"]) * row["a"] for k in row["td"]}
    for d, amp in row["pre"]:
        if 70 <= d <= 99:
            r[d] = F(amp)
    for k, amp in row["steps"]:
        if 70 <= X_DAYS[k] <= 99:
            r[X_DAYS[k]] = F(amp)
    return {d: v for d, v in r.items() if v != 0}


def trend_sign(iid):
    """The [G p.16] sign: +1 when the cumulative trailing-90-return is positive, -1 when negative,
    0 at exactly zero.  Both plausible readings of "cumulative return" are computed."""
    r = sign_window_returns(iid)
    prod, ssum = F(1), F(0)
    for d in range(10, 100):
        v = r.get(d, F(0))
        prod *= 1 + v
        ssum += v
    cumulative = prod - 1
    if cumulative == 0:
        sign = 0
    else:
        sign = 1 if cumulative > 0 else -1
    return dict(returns=r, cumulative=cumulative, arithmetic_sum=ssum, sign=sign,
                agree=(cumulative == 0 and ssum == 0) or ((cumulative > 0) == (ssum > 0)))


def vol30(iid):
    r = vol_window_returns(iid)
    vals = [r.get(d, F(0)) for d in range(70, 100)]
    mu = sum(vals, F(0)) / 30
    var = sum((v - mu) ** 2 for v in vals) / 30
    return dict(returns=r, mu=mu, var=var, vals=vals)


def book_members():
    """The trend book at the TD_DAY decision: every eligible instrument except the PD22 skips.
    WWWUSDT is benchmark-membership only (it is not in the baselines' universe -- see 04)."""
    return [r["id"] for r in ROSTER if r["id"] not in SKIPPED_TREND and r["id"] != "WWWUSDT"]


def trend_book():
    mem = book_members()
    signs = {i: trend_sign(i) for i in mem}
    vols = {i: vol30(i) for i in mem}
    S = sum(F(1) / next(r for r in ROSTER if r["id"] == i)["a"] for i in mem
            if next(r for r in ROSTER if r["id"] == i)["a"] != 0)
    norm = {}
    for i in mem:
        row = next(r for r in ROSTER if r["id"] == i)
        if row["a"] == 0 or signs[i]["sign"] == 0:
            norm[i] = F(0)
            continue
        norm[i] = F(signs[i]["sign"]) * F(98, 100) / (row["a"] * S)
    n = {}
    for i in mem:
        row = next(r for r in ROSTER if r["id"] == i)
        if row["a"] == 0 or signs[i]["sign"] == 0:
            continue
        for k in row["td"]:
            n[k] = n.get(k, F(0)) + norm[i] * F(row["s"]) * row["a"]
    qf = sum(v * v for v in n.values()) / 30 - (sum(n.values()) ** 2) / 900
    sd, rad = sqfree(qf)                      # sigma_daily = sd*sqrt(rad)
    return dict(mem=mem, signs=signs, vols=vols, S=S, norm=norm, loadings=n, qform=qf,
                sigma_daily=(sd, rad))


def scaled_book(tb):
    """k = 0.10 / (sigma_daily * sqrt(365)) as coeff*sqrt(rad); the scaled weights share the radicand."""
    sd, rad = tb["sigma_daily"]
    # k = 0.10/(sd*sqrt(rad)*sqrt(365)) = (0.1/(sd*sqrt(rad*365))) = (0.1*rad)/(sd*rad*sqrt(rad*365))
    k2 = (F(10, 100) ** 2) / (tb["qform"] * 365)
    c, r = sqfree(k2)
    return dict(k_coeff=c, k_rad=r, k2=k2)


def cap_binds(coeff, rad, cap=F(10, 100)):
    """|coeff*sqrt(rad)| > cap decided exactly (no float)."""
    return F(coeff) ** 2 * F(rad) > F(cap) ** 2


def qform_of(weights, tb):
    """w' Sigma w for weights given as {id: (coeff, rad)} (all sharing one radicand) or plain
    Fractions; returns (rational_coeff, rad) with the value = rat_coeff * rad... exact Fractions."""
    ids = list(weights)
    total = F(0)
    for i in ids:
        for j in ids:
            row_i = next(r for r in ROSTER if r["id"] == i)
            row_j = next(r for r in ROSTER if r["id"] == j)
            a_i, a_j = row_i["a"], row_j["a"]
            s_i = F(row_i["s"]) if row_i["a"] != 0 else F(0)
            s_j = F(row_j["s"]) if row_j["a"] != 0 else F(0)
            shared = len(set(row_i["td"]) & set(row_j["td"]))
            if a_i == 0 or a_j == 0:
                sigma_ij = F(0)
            else:
                sigma_ij = s_i * a_i * s_j * a_j * (15 * shared - 2) / 450
            wi = weights[i]
            wj = weights[j]
            wi_r = F(wi[0]) * F(wi[1]) if isinstance(wi, tuple) else F(wi)
            wj_r = F(wj[0]) * F(wj[1]) if isinstance(wj, tuple) else F(wj)
            total += wi_r * wj_r * sigma_ij
    return total


def trend_final(tb, sb):
    """Scale, then apply the instrument cap AFTER scaling (PD22 + [G p.19] + PB4 R-caps-order),
    keeping every value exact.  Uncapped weights are (coeff, rad): value = coeff*sqrt(rad); a capped
    weight is the rational +-0.10 (excess to cash, never redistributed)."""
    kc, kr = sb["k_coeff"], sb["k_rad"]
    scaled = {i: F(v) * kc for i, v in tb["norm"].items()}
    capped_ids, final = [], {}
    for i, c in scaled.items():
        if c != 0 and cap_binds(abs(c), kr):
            capped_ids.append(i)
            final[i] = ("cap", F(10, 100) if c > 0 else F(-10, 100))
        else:
            final[i] = ("rad", (c, kr))
    gb = sum(abs(c) for c in scaled.values())                # gross before caps = gb*sqrt(kr)
    # gross after caps = (sum|c| over uncapped)*sqrt(kr) + 0.10*len(capped_ids): a two-term surd
    unc = sum(abs(c) for i, c in scaled.items() if i not in capped_ids)
    ga = (unc, kr, F(10, 100) * len(capped_ids))
    return dict(scaled=scaled, capped_ids=capped_ids, gross_before=(gb, kr), gross_after=ga,
                final=final)


def surd_decimal(*terms):
    """value = sum over terms of coeff*sqrt(rad) (each term a (coeff, rad) pair); display decimal."""
    v = Decimal(0)
    for coeff, rad in terms:
        v += dfrac(coeff) * dfrac(rad).sqrt()
    return sig25(v)


def write_file00():
    tb = trend_book()
    instr_rows = []
    for r in ROSTER:
        steps = []
        for d, amp in r["pre"]:
            steps.append(dict(kind="pre", day=d, date=date_iso(d), day_index=d, return_=frac_str(amp)))
        for k in r["td"]:
            steps.append(dict(kind="T", day=T_DAYS[k], date=date_iso(T_DAYS[k]),
                              return_=frac_str(F(r["s"]) * r["a"]), label=k))
        for k, amp in r["steps"]:
            steps.append(dict(kind="X", day=X_DAYS[k], date=date_iso(X_DAYS[k]),
                              return_=frac_str(amp), label=k))
        instr_rows.append(dict(
            instrument_id=f"binance_usdm:{r['id']}", symbol=r["id"], base=r["base"],
            first_archived_bar_day=r["first"],
            first_archived_bar=(None if r["first"] is None else day_iso(r["first"])),
            vol_amplitude_a=n_num(r["a"], f"the trend 30-day vol window's two T-step amplitude: "
                                          f"a = {frac_str(r['a'])}"),
            t_days=[dict(label=k, day=T_DAYS[k], date=date_iso(T_DAYS[k])) for k in r["td"]],
            t_direction=n_num(F(r["s"]), f"both T-steps have the sign s = {r['s']:+d}"),
            step_days=steps,
            gap_days=[dict(day=d, date=date_iso(d), reason=("outage")) for d in r.get("gap_days", ())],
            close_day_99=n_num(price_of(r["id"], 99), f"close of day 99 (2026-08-08) = {frac_str(price_of(r['id'], 99))}"),
            close_day_100=n_num(price_of(r["id"], 100), f"close of day 100 (2026-08-09) = {frac_str(price_of(r['id'], 100))}"),
            close_day_101=n_num(price_of(r["id"], 101), f"close of day 101 = {frac_str(price_of(r['id'], 101))}"),
            close_day_102=n_num(price_of(r["id"], 102), f"close of day 102 = {frac_str(price_of(r['id'], 102))}"),
            role=ROLE[r["id"]]))
    doc = dict(
        schema_version=1, fixture="pb5/00_inputs",
        purpose=("world description and anchors of the PB5 synthetic crypto world: a small but complete "
                 "world for the three fixed baselines and the venue benchmark ([G p.16]) on the REAL "
                 "UTC calendar (24/7, no exchange sessions)"),
        guide_refs=["G p.13", "G p.14", "G p.15", "G p.16", "G p.17", "G p.19", "G p.20", "G p.8"],
        plan_refs=["docs/plan_phase0b.md PB5, PD5, PD11, PD16, PD18, PD19, PD20, PD21, PD22, PD23, PD27, PD29",
                   "docs/decision_log.md D82-D88, D98, D99, D102, D105",
                   "specs/crypto_spec.yaml (FROZEN_v1, D105)"],
        calendar=dict(
            kind="REAL UTC days and hours, 24/7 (no exchange sessions)",
            first_day=day_iso(0), last_day=date_iso(N_DAYS - 1),
            daily_bars_per_instrument=N_DAYS,
            day_definition="a daily bar of day d covers [d 00:00, d+1 00:00) and carries its last hourly bar's close_time (D86); the 00:00 UTC decision on day k sees days 0..k-1 (PD6)",
            hourly_bar_rule="bar h of day d covers [d h:00, d h:00+1h); close_time = the last millisecond (D86)",
            decisions=[
                dict(name="TD", day=TD_DAY, instant=day_iso(TD_DAY), purpose="trend baseline decision + the trend book's execution day"),
                dict(name="XD1", day=XD1, instant=day_iso(XD1), purpose="cross-sectional decision 1 (and the venue benchmark's comparison instant 1)"),
                dict(name="XD2", day=XD2, instant=day_iso(XD2), purpose="cross-sectional decision 2 (and the venue benchmark's comparison instant 2)"),
                dict(name="XD3", day=XD3, instant=day_iso(XD3), purpose="cross-sectional decision 3: the min-4-per-leg suspension case"),
                dict(name="CD1", day=CD1, instant=day_iso(CD1), purpose="carry condition decision 1: open the matched pair"),
                dict(name="CD2", day=CD2, instant=day_iso(CD2), purpose="carry condition decision 2: the condition turns negative -> close"),
                dict(name="CD3", day=CD3, instant=day_iso(CD3), purpose="carry condition decision 3: the trailing sum is EXACTLY zero -> no position"),
            ]),
        universe=dict(
            note=("the eligible set per decision is an INPUT of this fixture (the PB2 ledger's output); "
                  "PB5 fixtures do not re-decide eligibility (plan section 2 fixture scope)"),
            eligible_ids_at=[dict(decision="TD", ids=[f"binance_usdm:{i}" for i in ALL_IDS],
                                  skipped_pd22=[f"binance_usdm:{i}" for i in SKIPPED_TREND]),
                             dict(decision="XD1", ids=[f"binance_usdm:{i}" for i in ALL_IDS],
                                  skipped_pd22=["binance_usdm:HHHUSDT", "binance_usdm:RRRUSDT"]),
                             dict(decision="XD2", ids=[f"binance_usdm:{i}" for i in ALL_IDS if i != "PPPUSDT"],
                                  skipped_pd22=["binance_usdm:HHHUSDT"],
                                  reason_for_the_change="PPPUSDT is declared ineligible at XD2 (input reason below_median_daily_quote_volume); RRRUSDT's 31-close window is complete at XD2 (first archived bar day 80)"),
                             dict(decision="XD3", ids=[f"binance_usdm:{i}" for i in XD3_IDS],
                                  skipped_pd22=[], reason="a declared coverage event (input): only these 15 ids are eligible at XD3")]),
        instruments=instr_rows,
        spot_series=[
            dict(instrument_id="binance_spot:BTCUSDT_SPOT", symbol="BTCUSDT_SPOT", base="BTC",
                 price_rule="flat at 50,000.00 through day 111, then +0.2%/day on days 112 and 113 ([G p.16] matched spot leg)"),
            dict(instrument_id="binance_spot:ETHUSDT_SPOT", symbol="ETHUSDT_SPOT", base="ETH",
                 price_rule="flat at 3,000.00 (ETH's carry arm never opens: its trailing funding sum is negative)"),
        ],
        funding=dict(
            schedule="8h at 00:00/08:00/16:00 UTC; every settlement in funding.csv is a REALIZED event ([G p.13, 17])",
            trend_window_rates=f"1 bp per settlement (rate = {frac_str(TREND_RATE)}) for the trend book's instruments on days 100..102",
            settlement_mark_rule=("D98: the OPEN of the hourly mark bar whose open_time equals the settlement time "
                                  "(floored to the hour); the D86 close-of-previous-bar reading is published as a "
                                  "labelled ALTERNATIVE in funding.csv column settlement_mark_alternative_d86"),
            carry_rates="see funding.csv; the BTC windows are designed so the trailing 168-hour sums are +49/10000 (CD1), -11/10000 (CD2) and exactly 0 (CD3) -- see 03_carry_condition.yaml",
        ),
        parameters_used=[
            dict(path="eligibility.min_observed_days", value=90, source="[G p.35]"),
            dict(path="baselines.trend_lookback_days", value=90, source="[G p.16]"),
            dict(path="baselines.trend_signal", value="cumulative trailing 90 completed daily close-to-close returns; long when positive, short when negative, FLAT at exactly zero", source="[G p.16]"),
            dict(path="baselines.trend_warmup", value="90 returns require 91 closes in complete daily bars; an instrument with 90 closes skips that decision (never excluded)", source="PD22"),
            dict(path="baselines.trend_sizing", value="sign x inverse of the 30-day daily-return vol; the book is normalized to gross <= 0.98 and then scaled by the 10% annualized vol-target covariance scalar; caps apply AFTER scaling", source="[G p.16, 19]; PD22; PB4 SCHEMA section 4 R-caps-order"),
            dict(path="risk.trend_volatility_target_annualized", value="0.10", source="[G p.19]"),
            dict(path="risk.trend_volatility_covariance_window_days", value=30, source="PD11"),
            dict(path="risk.trend_volatility_covariance_lag", value="the trailing 30 completed daily returns through the preceding UTC day (the same window as the sizing vol)", source="PD11; PD22"),
            dict(path="risk.target_gross_exposure_max", value="0.98", source="PD21 (2% cash buffer)"),
            dict(path="risk.instrument_weight_max", value="0.10", source="[G p.35, p.19]"),
            dict(path="risk.starting_equity_usd", value=100000, source="PD21"),
            dict(path="accounting.baseline_fill_instant", value="the open of the hourly bar that opens one hour after the decision instant (a 00:00 decision fills at the 01:00 open)", source="PD20/D83"),
            dict(path="accounting.no_fill_at_the_signal_price", value=True, source="PD20"),
            dict(path="costs.total_bp_per_side", value=10, source="PD10 (5+2+3)"),
            dict(path="baselines.xsmom_lookback_days", value=30, source="[G p.16]"),
            dict(path="baselines.xsmom_leg_weights", value="+0.5 top quintile / -0.5 bottom quintile, equal within legs", source="[G p.16]"),
            dict(path="baselines.xsmom_min_instruments_per_leg", value=4, source="[G p.16]"),
            dict(path="eligibility.liquidity_sort", value="ties broken by instrument id ascending (code point), the cut applied after the tie-break", source="PD5"),
            dict(path="baselines.carry_condition_window_hours", value=168, source="PD19"),
            dict(path="baselines.carry_condition_boundary", value="only settlements with calc_time strictly before the decision instant count", source="PD19"),
            dict(path="risk.carry_spot_leg_notional", value="0.5E", source="PD16 v2 / D84"),
            dict(path="risk.carry_perpetual_short_notional", value="0.5E", source="PD16 v2 / D84"),
            dict(path="risk.carry_derivative_collateral", value="0.65E (1.3 x the short leg notional)", source="PD16 v2 / D84"),
            dict(path="risk.carry_total_committed_capital", value="1.15E", source="PD16 v2 / D84"),
            dict(path="comparators.venue_benchmark_membership", value="the eligible set as of the preceding daily decision (one-decision lag), equal weight within it", source="PD18"),
            dict(path="comparators.venue_benchmark_label", value="never called that other label ([G p.15]); the string is asserted absent in 04_comparators.yaml", source="[G p.15]"),
            dict(path="missing_data.reason_codes", value=["pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"], source="[G p.7]"),
        ],
        readings=[dict(id=r[0], text=r[1]) for r in READINGS],
        scenario_index=[
            dict(file="01_trend.yaml", content="the trend signal (90 returns, flat at exactly zero), the PD22 warm-up skip, the inverse-vol weights, the 10% vol-target scalar, the caps AFTER scaling and the realized book; the PD20 execution; the trend book's first three days"),
            dict(file="02_xsmom.yaml", content="the 30-day cumulative ranking, the PD5 tie-break, the quintile legs, the min-4-per-leg suspension, the two-day turnover sequence and the no-cost variant"),
            dict(file="03_carry_condition.yaml", content="the trailing 168-hour realized funding sums, the PD19 boundary, the leakage trap, the matched two-leg open and close, the D98 funding payments"),
            dict(file="04_comparators.yaml", content="the equal-weight venue benchmark with one-decision-lagged membership, BTC buy-and-hold, cash and the label assertions"),
            dict(file="05_manifest_and_report.yaml", content="the freeze manifest, the report field list and the 1x/2x/3x cost scenarios"),
        ],
    )
    write_yaml("00_inputs.yaml", doc)


def book_row(iid):
    return next(r for r in ROSTER if r["id"] == iid)


def write_file01(tb, sb, tf):
    kc, kr = sb["k_coeff"], sb["k_rad"]
    signals = []
    for iid in tb["mem"] + list(SKIPPED_TREND):
        s = tb["signs"][iid] if iid in tb["signs"] else trend_sign(iid)
        row = book_row(iid)
        nz = [dict(day=d, date=date_iso(d), return_=n_num(v, f"the declared one-day return of day {d}"))
              for d, v in sorted(s["returns"].items())]
        usable = usable_closes(iid, TD_DAY - 1)
        signals.append(dict(
            instrument_id=f"binance_usdm:{iid}", symbol=iid,
            usable_closes_at_the_decision=usable,
            trend_closes_required=91,
            nonzero_returns=nz,
            cumulative_90d=n_num(s["cumulative"],
                                 f"compounded: product over the 90 daily returns = {frac_str(s['cumulative'] + 1)} - 1; "
                                 f"the non-zero factors are " + ", ".join(f"(1{r' % +'}{frac_str(v)})"
                                                                           for _, v in sorted(s["returns"].items()))),
            arithmetic_sum_90d=n_num(s["arithmetic_sum"],
                                     f"arithmetic sum of the same 90 returns = {' + '.join(frac_str(v) for _, v in sorted(s['returns'].items())) or '0'}"),
            sign=n_num(F(s["sign"]), "+1 long, -1 short, 0 FLAT at exactly zero ([G p.16])"),
            readings_agree=s["agree"],
            status=("SKIPPED_INCOMPLETE_WINDOW" if iid in SKIPPED_TREND else "IN_BOOK"),
            skip_reason=(None if iid not in SKIPPED_TREND else
                         ("exactly 90 usable closes at the decision: 90 returns need 91 closes (PD22) -- skipped, NOT ineligible"
                          if iid == "GGGUSDT" else
                          "one declared outage day (day 95) inside the trailing window (PD22 skip; the PB2 PD3 reading of the same gap is declared in SCHEMA.md E-PB5-2)"
                          if iid == "HHHUSDT" else
                          "first archived bar day 80: 20 usable closes at the decision (PD22 skip); complete at XD2")),
        ))
    vols = []
    for iid in tb["mem"]:
        v = tb["vols"][iid]
        row = book_row(iid)
        a = row["a"]
        vols.append(dict(
            instrument_id=f"binance_usdm:{iid}", symbol=iid,
            nonzero_returns=[dict(day=d, date=date_iso(d), return_=n_num(rr, f"declared one-day return of day {d}"))
                             for d, rr in sorted(v["returns"].items())],
            mean=n_num(v["mu"], "population mean of the 30 daily returns (days 70..99)"),
            variance=n_num(v["var"], "population variance = sum((r - mean)^2)/30 (n=30, D102)"),
            vol=(n_rad(a / 15, 14, f"vol = sqrt(14*a^2/225) = a*sqrt(14)/15 with a = {frac_str(a)} (the two equal T-steps)")
                 if a != 0 else n_num(F(0), "the flat instrument: every return is 0, so the vol is exactly 0 (the inverse does not exist -- see SCHEMA.md E-PB5-1)")),
            raw_weight=(n_rad(F(sign_of(iid, tb)) * 15 / (14 * a), 14,
                              f"raw = sign/vol = {sign_of(iid, tb):+d}/(({frac_str(a)}/15)*sqrt(14)) = {frac_str(F(sign_of(iid, tb)) * 15 / (14 * a))}*sqrt(14)")
                        if a != 0 and sign_of(iid, tb) != 0 else n_num(F(0), "sign 0 -> flat: weight 0 ([G p.16])")),
        ))
    norm_rows = [dict(instrument_id=f"binance_usdm:{i}", symbol=i,
                      normalized_weight=n_num(tb["norm"][i],
                                              f"normalized = sign*0.98/(a*S) with a = {frac_str(book_row(i)['a'])} and S = {frac_str(tb['S'])}"))
                 for i in sorted(tb["mem"], key=lambda x: -abs(tb["norm"][x]))]
    loadings = {k: n_num(v, f"n_{k} = sum over the instruments stepping on {k} of (normalized weight x signed amplitude)")
                for k, v in tb["loadings"].items()}
    qf = tb["qform"]
    sd_c, sd_r = tb["sigma_daily"]
    k2 = sb["k2"]
    doc = dict(
        schema_version=1, fixture="pb5/01_trend",
        purpose=("[G p.16] Baseline 1: the trailing 90 completed daily close-to-close returns, long when "
                 "positive / short when negative / FLAT at exactly zero; the PD22 warm-up; the inverse-30-day-vol "
                 "weights; the 10% annualized vol-target covariance scalar (PD11, sqrt365, population n=30); "
                 "the caps AFTER scaling; the PD20 execution; the trend book's first three days"),
        guide_refs=["G p.8", "G p.16", "G p.19", "G p.20", "G p.35"],
        plan_refs=["docs/plan_phase0b.md PB5, PD5, PD11, PD21, PD22, PD23", "D83 (PD20)", "D102 (sqrt365, n=30, caps order)",
                   "tests/fixtures/hand/pb4/SCHEMA.md section 4 R-caps-order/R-scalar (the same rule one layer down)",
                   "tests/fixtures/hand/pb3/SCHEMA.md (ledger accounting, not re-derived here)"],
        decision=dict(day=TD_DAY, instant=day_iso(TD_DAY), cutoff="close_time strictly before the instant (PD6/D86)",
                      newest_visible_daily_bar=date_iso(TD_DAY - 1),
                      fill_instant=iso(hour_open_ms(TD_DAY, FILL_HOUR))),
        signal_window=dict(
            rule="90 completed daily close-to-close returns through the preceding UTC day ([G p.16]); with the 00:00 decision on day 100 the window is the returns of days 10..99",
            readings_note="both plausible readings of 'cumulative return' are published per instrument; the world is designed so they agree in sign (asserted by the oracle)",
        ),
        signals=signals,
        skips=[dict(instrument_id=f"binance_usdm:{i}", symbol=i, reason=next(s["skip_reason"] for s in signals if s["symbol"] == i))
               for i in SKIPPED_TREND],
        volatility=dict(window="the trailing 30 completed daily returns through the preceding UTC day: days 70..99 (PD11 + PD22, one window)",
                        note="each book member's window holds the two equal T-steps of +-a and nothing else, so var = 14a^2/225 exactly and vol = a*sqrt(14)/15",
                        per_instrument=vols),
        normalisation=dict(
            rule="normalize the raw sign/vol weights so sum|w| = 0.98 (PD21's 2% cash buffer); then scale by the vol-target scalar k; caps apply AFTER scaling",
            S=n_num(tb["S"], "S = sum over the book members of 1/a (the amplitude scale cancels: the raw weights are sign*15/(a*sqrt(14)), so sum|raw| = (15*sqrt(14)/14)*S)"),
            weights=norm_rows,
            sum_abs=n_num(sum(abs(v) for v in tb["norm"].values()), "sum |normalized| = 0.98 exactly"),
        ),
        covariance=dict(
            rule=("Sigma_ij = s_i*a_i*s_j*a_j*(15*k_ij - 2)/450 with k_ij = the number of shared T-step days "
                  "(the exact 30-day population covariance of this world's return windows); the book's quadratic "
                  "form then collapses to four per-day loadings"),
            loadings=loadings,
            quadratic_form=n_num(qf, "w' Sigma w = (sum_d n_d^2)/30 - (sum_d n_d)^2/900 with the four loadings above"),
        ),
        vol_target=dict(
            sigma_daily=n_rad(sd_c, sd_r, f"sigma_daily = sqrt(w' Sigma w) = sqrt({frac_str(qf)}) = {frac_str(sd_c)}*sqrt({sd_r})"),
            sigma_annualized=n_rad(*sqfree(F(1) * 0, ), derivation="") if False else
            n_rad(*_ann(sd_c, sd_r), derivation=f"sigma_annualized = sigma_daily*sqrt(365) (PD11/D102)"),
            k=n_rad(kc, kr, f"k = 0.10/sigma_annualized = {frac_str(kc)}*sqrt({frac_str(kr)}); the target is a convention, not a promise ([G p.19])"),
            k_squared=n_num(k2, "k^2 = 0.01/(w' Sigma w * 365) (exact check)"),
            target_reachable_note=("the scaled book's gross is 0.98*k < 0.98, so the PD21 buffer holds without a "
                                   "gross scale; the realized exposure and vol are reported below"),
        ),
        scaled_weights=[dict(instrument_id=f"binance_usdm:{i}", symbol=i,
                             weight=n_rad(tf["scaled"][i], kr, f"scaled = normalized * k = {frac_str(tf['scaled'][i])}*sqrt({frac_str(kr)})"))
                        for i in sorted(tf["scaled"], key=lambda x: -abs(tf["scaled"][x]))],
        caps=dict(
            rule="the instrument cap 0.10 of equity ([G p.19], risk.instrument_weight_max) is applied AFTER scaling; the excess stays cash and is never redistributed",
            exact_comparison="|scaled|^2 * radicand > 0.01 (no float)",
            binds=[dict(instrument_id=f"binance_usdm:{i}", symbol=i,
                        scaled_weight=n_rad(tf["scaled"][i], kr, "scaled weight before the cap"),
                        capped_weight=n_num(tf["final"][i][1], "capped at the sign's 0.10 (excess to cash)"))
                   for i in tf["capped_ids"]],
            no_other_cap_binds=all(abs(tf["scaled"][i]) ** 2 * kr <= F(10, 100) ** 2
                                   for i in tf["scaled"] if i not in tf["capped_ids"]),
            gross_before_caps=n_rad(tf["gross_before"][0], tf["gross_before"][1],
                                    "gross before the cap = sum|scaled| = (sum|c|)*sqrt(radicand)"),
            gross_after_caps=dict(decimal=surd_decimal((tf["gross_after"][0], tf["gross_after"][1]),
                                                       (tf["gross_after"][2], 1)),
                                  decimal_is_exact=False,
                                  exact_form=f"{frac_str(tf['gross_after'][0])}*sqrt({frac_str(tf['gross_after'][1])}) + {frac_str(tf['gross_after'][2])}",
                                  derivation="gross after caps = (sum |c| over the uncapped members)*sqrt(radicand) + 0.10*(the capped names); a two-term surd (SCHEMA.md E-PB5-3)"),
            excess_to_cash=dict(decimal=surd_decimal((sum(abs(tf["scaled"][i]) for i in tf["capped_ids"]), kr), (-F(10, 100) * len(tf["capped_ids"]), 1)),
                                decimal_is_exact=False,
                                exact_form=f"{frac_str(sum(abs(tf['scaled'][i]) for i in tf['capped_ids']))}*sqrt({frac_str(kr)}) - {frac_str(F(10,100)*len(tf['capped_ids']))}",
                                derivation="excess = sum over the capped names of (|scaled| - 0.10), kept in cash ([G p.19] unallocated weight remains cash)"),
        ),
        final=dict(
            weights=[dict(instrument_id=f"binance_usdm:{i}", symbol=i,
                          weight=(n_num(tf["final"][i][1], "capped final weight (rational)") if tf["final"][i][0] == "cap"
                                  else n_rad(tf["final"][i][1][0], tf["final"][i][1][1],
                                             f"final = scaled (no cap binds) = {frac_str(tf['final'][i][1][0])}*sqrt({frac_str(tf['final'][i][1][1])})")))
                     for i in sorted(tf["final"], key=lambda x: -abs(tf["scaled"][x]))],
            gross=dict(decimal=surd_decimal((tf["gross_after"][0], tf["gross_after"][1]), (tf["gross_after"][2], 1)),
                       decimal_is_exact=False,
                       exact_form=f"{frac_str(tf['gross_after'][0])}*sqrt({frac_str(tf['gross_after'][1])}) + {frac_str(tf['gross_after'][2])}",
                       derivation="realized gross = sum |final weight| (same two-term surd as above)"),
            target_gross=dict(fraction="49/50", decimal="0.98", decimal_is_exact=True,
                              derivation="PD21 target gross 0.98 with the 2% cash buffer; the realized gross is BELOW it, so no gross scale is applied and no cap is violated"),
            realized_annualized_vol=_realized_vol(tf, tb),
        ),
        two_asset_case=_two_asset_case(),
        execution=_execution_block(tf),
        three_day_series=_three_day_series(tf),
    )
    write_yaml("01_trend.yaml", doc)


def sign_of(iid, tb):
    if iid in tb["signs"]:
        return tb["signs"][iid]["sign"]
    return trend_sign(iid)["sign"]


def _ann(c, r):
    return sqfree(F(c) ** 2 * F(r) * 365)


def _two_asset_case():
    """pb4 b5-style 2-asset hand case on this world's amplitudes: two instruments, two equal T-steps
    each, DIFFERENT T-day pairs (so the book risk is non-zero), signs +1/-1."""
    a1, a2 = F(1, 50), F(1, 50)
    var = 14 * a1 ** 2 / 225
    cov = a1 * a2 * (15 * 0 - 2) / 450         # no shared T-days
    raw1, raw2 = 15 / (14 * a1), -15 / (14 * a2)     # coefficients of sqrt(14)
    S2 = 2 * 15 / 14 * F(1) / a1 * 0
    S = F(15, 14) * (F(1) / a1 + F(1) / a2)          # sum |raw| in units of sqrt(14)
    n1, n2 = (F(98, 100) / (a1 * S)), (-F(98, 100) / (a2 * S))
    qf = n1 * n1 * var + n2 * n2 * var + 2 * n1 * n2 * cov
    c, r = sqfree(qf)
    kc2, kr2 = sqfree(F(1, 100) / (qf * 365))
    return dict(
        note="the same rule as tests/fixtures/hand/pb4 02_risk_limits.yaml b5 (and b4), applied to this world's T-step structure; it isolates the arithmetic on a two-name book",
        instrument_a=dict(amplitude=frac_str(a1), t_days=["T1", "T2"], direction="+1"),
        instrument_b=dict(amplitude=frac_str(a2), t_days=["T3", "T4"], direction="-1"),
        var_each=n_num(var, "var = 14a^2/225 with a = 1/50"),
        cov_ab=n_num(cov, "cov = a1*a2*(15*0 - 2)/450 = -2/450*(1/2500) (no shared T-step day)"),
        raw_weights=dict(a=n_rad(F(15, 14) / a1, 14, f"raw_a = +15/(14*a) = {frac_str(F(15,14)/a1)}*sqrt(14)"),
                         b=n_rad(-F(15, 14) / a2, 14, f"raw_b = -15/(14*a) = {frac_str(-F(15,14)/a2)}*sqrt(14)")),
        normalized=dict(a=n_num(n1, "normalized_a = 0.98/(a*S) with S = (15/14)*(1/a1 + 1/a2)"),
                        b=n_num(n2, "normalized_b = -0.98/(a*S)")),
        quadratic_form=n_num(qf, "w' Sigma w = n1^2 var + n2^2 var + 2 n1 n2 cov"),
        sigma_daily=n_rad(c, r, f"sigma_daily = sqrt({frac_str(qf)})"),
        sigma_annualized=n_rad(*_ann(c, r), derivation="sigma_annualized = sigma_daily*sqrt(365)"),
        k=n_rad(kc2, kr2, f"k = 0.10/sigma_annualized"),
        scaled_weights=dict(a=n_rad(n1 * kc2, kr2, "scaled_a = normalized_a * k"),
                            b=n_rad(n2 * kc2, kr2, "scaled_b = normalized_b * k")),
    )


def order_qty(iid, kind, val):
    """The lot-rounded signed quantity of the trend book's order at the PD20 fill price.
    The target weight may be irrational, so the value is TRUNCATED TOWARD ZERO (PD9: never
    over-trade) from the exact value at 160-digit precision; the distance to the nearest lot
    boundary is published (never ambiguous here)."""
    f = fill_price_of(iid)
    if kind == "cap":
        w_exact = Decimal(F(val).numerator) / Decimal(F(val).denominator)
        w_form = frac_str(val)
    else:
        c, r = F(val[0]), F(val[1])
        w_exact = dfrac(c) * dfrac(r).sqrt()
        w_form = f"{frac_str(c)}*sqrt({frac_str(r)})"
    desired = w_exact * dfrac(STARTING_EQUITY) / dfrac(f)
    n = int((desired / Decimal(LOT_STEP.numerator) * Decimal(LOT_STEP.denominator)).to_integral_value(
        rounding="ROUND_DOWN"))     # ROUND_DOWN truncates toward zero (PD9's 'never over-trade')
    q = F(n) * LOT_STEP
    boundary = abs((desired * Decimal(LOT_STEP.denominator) / Decimal(LOT_STEP.numerator)) - Decimal(n))
    return dict(q=q, n=n, desired=desired, w_form=w_form, fill=f, boundary=boundary)


def _execution_block(tf):
    fills, tot = [], F(0)
    for i in sorted(tf["final"]):
        kind, val = tf["final"][i]
        o = order_qty(i, kind, val)
        f = o["fill"]
        notional = abs(o["q"]) * f
        tot += notional
        fills.append(dict(
            instrument_id=f"binance_usdm:{i}", symbol=i,
            target_weight=(n_num(val, "capped rational target weight") if kind == "cap"
                           else n_rad(val[0], val[1], "final target weight (radical form)")),
            decision_price=n_num(price_of(i, 99), "the day-99 close = the 00:00 decision price (the forbidden fill price, PD20)"),
            fill_price=n_num(f, "the 01:00 open of day 100: a declared 1% thin-tape dip (reading R-3)"),
            desired_qty=dict(decimal=sig25(o["desired"]), decimal_is_exact=False,
                             exact_form=f"({o['w_form']})*100000/{frac_str(f)}",
                             derivation="desired q = w*E/f (E = 100,000, PD21); w may be irrational, so the exact form is published"),
            lot_rounded_qty=n_num(o["q"], f"truncated toward zero of the desired quantity to the 0.001 lot step (PD9, never over-trade); the exact integer is {o['n']}"),
            lot_boundary_margin=dict(decimal=sig25(o["boundary"]), decimal_is_exact=False,
                                     exact_form=f"|desired/0.001 - {o['n']}|",
                                     derivation="distance from the exact desired quantity to the chosen lot multiple, at 160-digit precision (far from 0: the truncation is not ambiguous)"),
            filled_notional=n_num(notional, "filled notional = |lot-rounded q| * fill price"),
            fee=n_num(notional * COST_RATE,
                      f"10 bp per side of the filled notional = {frac_str(COST_RATE)} * {frac_str(notional)} "
                      f"(PD10 taker 5 bp + half-spread 2 bp + impact 3 bp; fees on filled notional only, PD9)"),
            min_notional_test=dict(passed=bool(notional >= MIN_NOTIONAL), minimum=frac_str(MIN_NOTIONAL),
                                   note="the minimum is tested AFTER rounding (PD9)"),
            participation_cap_test=dict(passed=bool(notional <= HOURLY_VOLUME[i] * F(1, 1000)),
                                        cap=n_num(HOURLY_VOLUME[i] * F(1, 1000), "0.001 x the trailing 30-day median hourly quote volume ([G p.18], PD27)"),
                                        note="the world's hourly volume is constant so the median equals it; the binding case is PB4 03_capacity_impact.yaml"),
        ))
    alt = F(0)
    for i in sorted(tf["final"]):
        kind, val = tf["final"][i]
        o = order_qty(i, kind, val)
        p99 = price_of(i, 99)
        desired = (o["desired"] * dfrac(o["fill"])) / dfrac(p99)
        n = int((desired / Decimal(LOT_STEP.numerator) * Decimal(LOT_STEP.denominator)).to_integral_value(
            rounding="ROUND_DOWN"))     # toward zero (PD9)
        alt += abs(F(n) * LOT_STEP * p99)
    return dict(
        rule="PD20/D83: the fill instant is the open of the first hourly bar that OPENS one hour after the decision instant; no fill may occur at the signal price",
        fill_instant=iso(hour_open_ms(TD_DAY, FILL_HOUR)),
        direction_note="long names buy, short names sell; the quantity is signed in the ledger (PB3 owns the booking and the ledger identity)",
        participation_cap_note="no order exceeds 0.1% of the trailing median hourly quote volume in this world; the binding case is PB4's",
        fills=fills,
        total_filled_notional=n_num(tot, "sum over the book of |lot-rounded q| * fill price (the day-100 traded notional)"),
        zero_latency_alternative=dict(
            note=("the FORBIDDEN alternative (a fill at the 00:00 decision price, PD20): the same target sized on each "
                  "name's day-99 close.  The notional is nearly price-invariant, so the delay's value sits in the "
                  "EXECUTED QUANTITY: the same target notional buys about 1% more units at the PD20 fill price, and "
                  "the per-name difference is published"),
            total_notional=n_num(alt, "sum over the book of |lot-rounded q(decision price)| * decision price"),
            quantity_effect=[dict(instrument_id=f"binance_usdm:{i}", symbol=i,
                                  q_at_the_decision_price=n_num(order_qty(i, tf["final"][i][0], tf["final"][i][1])["q"], "lot-rounded at the day-99 close"),
                                  note="the PD20 quantity is the lot-rounded quantity at the 01:00 open (see the fills above)")
                             for i in sorted(tf["final"])],
            difference_vs_pd20=n_num(tot - alt, "the PD20 fill notional minus the zero-latency notional (small: the target notional is nearly price-invariant)"),
        ),
    )


def _three_day_series(tf):
    q = {}
    for i in sorted(tf["final"]):
        kind, val = tf["final"][i]
        q[i] = order_qty(i, kind, val)["q"]
    entry_notional = sum(abs(q[i]) * fill_price_of(i) for i in q)
    costs_day100 = entry_notional * COST_RATE
    rows, equity = [], STARTING_EQUITY
    for day in HOLD_DAYS:
        pnl, funding = F(0), F(0)
        for i in q:
            prev = fill_price_of(i) if day == 100 else price_of(i, day - 1)
            pnl += q[i] * (price_of(i, day) - prev)
            for h in FUNDING_HOURS:
                if day == 100 and h == 0:
                    continue
                funding += q[i] * mark_of(i, day, h) * TREND_RATE
        costs = costs_day100 if day == 100 else F(0)
        eq_end = equity + pnl - funding - costs
        rows.append(dict(
            day=day, date=date_iso(day),
            price_basis=("fills at the 01:00 open of the day; marked at the day's close" if day == 100
                         else "the previous day's close to this day's close"),
            gross_pnl=n_num(pnl, "sum over the book of q_i*(P_t - P_{t-1}) with P = the daily trade closes ([G p.17])"),
            funding=n_num(funding, "sum over the day's settlement hours of q_i*M_i*f_i (positive = paid away; the mark is the day's close, R-6). The 00:00 settlement of day 100 precedes the fill and is EXCLUDED (the position did not exist)"),
            trading_costs=n_num(costs, f"the day-100 entry: 10 bp = {frac_str(COST_RATE)} = 0.001 per side x sum|q_i|*fill price = {frac_str(entry_notional)} at the 1x scenario (PD10); days 101/102 do not trade"),
            equity_start=n_num(equity, "the previous day's closing equity; day 100 starts at the PD21 starting equity 100,000"),
            equity_end=n_num(eq_end, "equity_start + gross_pnl - funding - trading_costs (the [G p.17] ledger identity on this book)"),
            daily_net_return=n_num((eq_end - equity) / STARTING_EQUITY,
                                   "[G p.16] daily net account return on the constant 1.0 starting-equity denominator (reading R-9)"),
            net_exposure=n_num(sum(q[i] * price_of(i, day) for i in q), "sum q_i*close_i at the day's close"),
            gross_exposure=n_num(sum(abs(q[i] * price_of(i, day)) for i in q), "sum |q_i*close_i| at the day's close ([G p.19] realized exposure reported)"),
        ))
        equity = eq_end
    return dict(
        note=("the trend book's first three days after the TD decision: the fill and the fees on day 100, funding "
              "on the real 8h schedule, and the daily net account return on the 1.0 denominator; the report's "
              "field shapes are in 05_manifest_and_report.yaml"),
        starting_equity=n_num(STARTING_EQUITY, "PD21 starting equity (a level only: every reported series is a return)"),
        quantities=[dict(instrument_id=f"binance_usdm:{i}", symbol=i,
                         lot_rounded_qty=n_num(q[i], "lot-rounded toward zero (truncated) to 0.001 (PD9, never over-trade)"),
                         fill_price=n_num(fill_price_of(i), "the 01:00 open of day 100 (PD20)"),
                         filled_notional=n_num(abs(q[i]) * fill_price_of(i), "|q|*fill price"),
                         side=("long" if q[i] > 0 else "short"))
                    for i in sorted(q)],
        days=rows,
        cost_scenarios=dict(
            note="[G p.16] the 1x/2x/3x execution-cost scenarios without selecting the most flattering window; the book does not re-trade, so only the entry cost scales",
            x1=n_num(costs_day100, f"1x: the day-100 entry cost = 10 bp per side x {frac_str(entry_notional)} of filled notional"),
            x2=n_num(2 * costs_day100, f"2x: the 1x entry cost doubled = 2 * {frac_str(costs_day100)} (PD10 scenario multiple)"),
            x3=n_num(3 * costs_day100, f"3x: the 1x entry cost tripled = 3 * {frac_str(costs_day100)} (PD10 scenario multiple)"),
        ),
    )


def _realized_vol(tf, tb):
    """realized sigma_ann of the FINAL (capped) book: a two-term surd P + Q*sqrt(R) -> 25-digit decimal."""
    ids = list(tf["final"])
    P, Q, R = F(0), F(0), None
    for i in ids:
        for j in ids:
            ri, rj = book_row(i), book_row(j)
            shared = len(set(ri["td"]) & set(rj["td"]))
            sigma = F(0) if (ri["a"] == 0 or rj["a"] == 0) else (
                F(ri["s"]) * ri["a"] * F(rj["s"]) * rj["a"] * (15 * shared - 2) / 450)
            ci, radi = (F(tf["final"][i][1]), None) if tf["final"][i][0] == "cap" else (
                F(tf["final"][i][1][0]), F(tf["final"][i][1][1]))
            cj, radj = (F(tf["final"][j][1]), None) if tf["final"][j][0] == "cap" else (
                F(tf["final"][j][1][0]), F(tf["final"][j][1][1]))
            if radi is None and radj is None:
                P += ci * cj * sigma
            elif radi is None:
                Q += ci * cj * sigma                     # (capped 0.10) * (c_j*sqrt(radj)) * sigma
                R = radj
            elif radj is None:
                Q += cj * ci * sigma                     # mirrored mixed pair
                R = radi
            else:
                P += ci * cj * radi * sigma
                R = radi
    d = dfrac(P) + dfrac(Q) * dfrac(R).sqrt()
    dec = sig25((d * 365).sqrt())
    return dict(decimal=dec, decimal_is_exact=False,
                exact_form=f"sqrt( ({frac_str(P)} + {frac_str(Q)}*sqrt({frac_str(R)})) * 365 )",
                derivation=(f"realized sigma_ann of the final book = sqrt(w_final' Sigma w_final * 365) with "
                            f"w_final' Sigma w_final = {frac_str(P)} + {frac_str(Q)}*sqrt({frac_str(R)}) (the capped "
                            f"EEEUSDT weight is rational while the rest carry sqrt({frac_str(R)}), so the quadratic "
                            f"form is a two-term surd, SCHEMA.md E-PB5-3); the annualized volatility is a DECIMAL "
                            f"(returns are decimals; D102's sqrt(365)): sqrt(({frac_str(P)} + "
                            f"{frac_str(Q)}*sqrt({frac_str(R)}))*365) = {dec}"))

# ==================================================================================================
# D. cross-sectional momentum ([G p.16]) and the carry condition ([G p.16], PD19)
# ==================================================================================================
def xsmom_steps(iid):
    row = book_row(iid)
    steps = [(T_DAYS[k], F(row["s"]) * row["a"]) for k in row["td"]]
    steps += [(X_DAYS[k], F(amp)) for k, amp in row["steps"]]
    return [(d, v) for d, v in steps if v != 0]


def xsmom_value(iid, lo, hi):
    p = F(1)
    for d, v in xsmom_steps(iid):
        if lo <= d <= hi:
            p *= 1 + v
    return p - 1


def xsmom_union_value(iid, lo, hi):
    s = sum(v for d, v in xsmom_steps(iid) if lo <= d <= hi)
    return s


UNIVERSES = {
    # the eligible set per decision is the 00_inputs universe (the PB2 ledger's output); WWWUSDT is
    # eligible at XD1/XD2 with a complete window, so it is RANKED (value 0, never in a leg) -- the
    # 2026-10-11 re-derivation added it back after the first release had dropped it here.
    "XD1": (XD1, [i for i in ALL_IDS], ("HHHUSDT", "RRRUSDT")),
    "XD2": (XD2, [i for i in ALL_IDS if i != "PPPUSDT"], ("HHHUSDT",)),
    "XD3": (XD3, [i for i in XD3_IDS], ()),
}


def xsmom_ranking(decision):
    day, ids, skips = UNIVERSES[decision]
    lo, hi = day - 30, day - 1          # the 30 completed UTC days ending the preceding day (days 80..109 for XD1)
    vals = {}
    for i in ids:
        if i in skips:
            continue
        if book_row(i)["first"] > lo:
            vals[i] = None
            continue
        vals[i] = (xsmom_value(i, lo, hi), xsmom_union_value(i, lo, hi))
    ranked = sorted([i for i in vals if vals[i] is not None],
                    key=lambda x: (-vals[x][0], f"binance_usdm:{x}"))
    return dict(day=day, ids=ids, skips=skips, window=(lo, hi), vals=vals, ranked=ranked)


def xsmom_rows(nm, rk):
    lo, hi = rk["window"]
    rows = []
    for pos, i in enumerate(rk["ranked"], 1):
        v, u = rk["vals"][i]
        factors = " * ".join(f"(1{'+' if x > 0 else '-'}{frac_str(abs(x))})"
                             for _, x in xsmom_steps(i) if lo <= _ <= hi)
        terms = " + ".join(frac_str(x) for _, x in xsmom_steps(i) if lo <= _ <= hi)
        rows.append(dict(rank=pos, instrument_id=f"binance_usdm:{i}", symbol=i,
                         cumulative_30d=n_num(v, (f"compounded: the product over the 30 returns of days {lo}..{hi} minus 1 = {factors}"
                                                  if factors else
                                                  f"compounded: every one of the 30 returns of days {lo}..{hi} is exactly 0, so the product is the empty product 1 and the cumulative return is exactly 0")),
                         arithmetic_sum_30d=n_num(u, f"arithmetic sum of the same 30 returns = " + (terms or "0")),
                         nonzero_return_days=[dict(day=d, date=date_iso(d),
                                                   return_=n_num(x, f"declared one-day return of day {d}"))
                                              for d, x in sorted(xsmom_steps(i)) if lo <= d <= hi]))
    return rows


def xsmom_legs(rk):
    n = len(rk["ranked"])
    k = n // 5
    top = rk["ranked"][:k]
    bot = rk["ranked"][-k:]
    return dict(n_ranked=n, quintile_size=k, top=top, bottom=bot,
                leg_ok=(k >= 4), weights_top=F(1, 2) / k if k else F(0), weights_bottom=-F(1, 2) / k if k else F(0))


def write_file02():
    rk1, rk2, rk3 = xsmom_ranking("XD1"), xsmom_ranking("XD2"), xsmom_ranking("XD3")
    lg1, lg2, lg3 = xsmom_legs(rk1), xsmom_legs(rk2), xsmom_legs(rk3)
    # pretrade weights at XD2: the XD1 book drifted over day 110 (the X4 steps are day-110 returns)
    w1 = {}
    for i in lg1["top"]:
        w1[i] = lg1["weights_top"]
    for i in lg1["bottom"]:
        w1[i] = lg1["weights_bottom"]
    r110 = {i: xsmom_value(i, XD1, XD1) for i in w1}
    growth = 1 + sum(w1[i] * r110[i] for i in w1)
    pretrade = {i: w1[i] * (1 + r110[i]) / growth for i in w1}
    tgt2 = {}
    for i in lg2["top"]:
        tgt2[i] = lg2["weights_top"]
    for i in lg2["bottom"]:
        tgt2[i] = lg2["weights_bottom"]
    names = sorted(set(pretrade) | set(tgt2))
    turnover = sum(abs(tgt2.get(i, F(0)) - pretrade.get(i, F(0))) for i in names)
    cost1x = turnover * COST_RATE
    tie_groups = []
    for rk in (rk1, rk2):
        seen = {}
        for i in rk["ranked"]:
            seen.setdefault(str(rk["vals"][i][0]), []).append(i)
        for val, members in seen.items():
            if len(members) > 1:
                members = sorted(members)
                tie_groups.append(dict(decision=("XD1" if rk is rk1 else "XD2"), value=n_num(F(val), "the exactly equal 30-day cumulative return"),
                                       members=[f"binance_usdm:{i}" for i in members],
                                       order_by_id=members,
                                       note="PD5: equal values are ordered by the instrument id ascending (code point); the first member takes the lower rank"))
    doc = dict(
        schema_version=1, fixture="pb5/02_xsmom",
        purpose=("[G p.16] Baseline 2: the cumulative return over the last 30 completed UTC days, the eligible "
                 "universe ranked, +0.5 to the top quintile and -0.5 to the bottom quintile equal within legs, "
                 "the PD5 deterministic tie-break, at least four instruments per leg (else the rebalance is "
                 "unavailable), once-daily rebalance, fees AND funding deducted, and a no-cost output retained"),
        guide_refs=["G p.14", "G p.16", "G p.19", "G p.35"],
        plan_refs=["docs/plan_phase0b.md PB5, PD5, PD18, PD22", "specs/crypto_spec.yaml baselines.xsmom_*",
                   "tests/fixtures/hand/pb2 (the eligibility ledger that produces the universe)"],
        window_rule=("the cumulative return over the last 30 completed UTC days: the returns of days (decision day - 30) "
                     ".. (decision day - 1), i.e. the closes of the 31 days from (day-31) to (day-1) (PD6/D86: the "
                     "day-(decision-1) bar closes 1 ms before the decision); an instrument whose 31-close window is "
                     "incomplete is SKIPPED for that decision, never excluded (PD22)"),
        universe_note=("the eligible set per decision is an INPUT (the PB2 ledger's output, plan section 2 fixture "
                       "scope); skipped members stay in the benchmark universe (PD22)"),
        decisions=[
            dict(name=nm, day=rk["day"], instant=day_iso(rk["day"]),
                 window=[date_iso(rk["window"][0]), date_iso(rk["window"][1])],
                 eligible_ids=[f"binance_usdm:{i}" for i in rk["ids"]],
                 skipped_pd22=[f"binance_usdm:{i}" for i in rk["skips"]]
                 + ([f"binance_usdm:{i}" for i in rk["ids"] if rk["vals"].get(i) is None and i not in rk["skips"]]),
                 ranking=xsmom_rows(nm, rk),
                 legs=dict(
                     rule="+0.5 to the top quintile, -0.5 to the bottom quintile, equal within legs ([G p.16])",
                     quintile_size=n_num(F(lg["quintile_size"]),
                                         f"a quintile is a fifth of the ranked set: floor({lg['n_ranked']}/5) = {lg['quintile_size']} "
                                         f"(the fixture's pinned floor reading, E-PB5-7"
                                         + (f"; ceil({lg['n_ranked']}/5) = {(lg['n_ranked'] + 4) // 5} would change the legs, so the floor is the "
                                            f"declared convention, not a coincidence" if lg["n_ranked"] % 5 else "") + ")"),
                     top_leg=[f"binance_usdm:{i}" for i in lg["top"]],
                     bottom_leg=[f"binance_usdm:{i}" for i in lg["bottom"]],
                     target_weight_top=n_num(lg["weights_top"], "0.5 / 4 (equal within the leg)"),
                     target_weight_bottom=n_num(lg["weights_bottom"], "-0.5 / 4 (equal within the leg)"),
                     min_instruments_per_leg=4,
                     rebalance_available=lg["leg_ok"],
                     net_weight=n_num(sum([lg["weights_top"]] * len(lg["top"]) + [lg["weights_bottom"]] * len(lg["bottom"])), "sum of the leg weights (near-zero net, never called beta neutrality, [G p.19])"),
                     gross_weight=n_num(sum([abs(lg["weights_top"])] * len(lg["top"]) + [abs(lg["weights_bottom"])] * len(lg["bottom"])), "sum |target| = 0.5 + 0.5 = 1.0 ([G p.19] each side 0.5)"),
                 )) for nm, rk, lg in (("XD1", rk1, lg1), ("XD2", rk2, lg2), ("XD3", rk3, lg3))],
        tie_break=dict(rule="PD5: equal values are ordered by the instrument id ascending (code point); the cut/ranking is applied AFTER the tie-break",
                       groups=tie_groups,
                       boundary_ties=[dict(decision="XD1", note="the rank-4/5 tie is load-bearing: JJJUSDT takes rank 4 (top leg, +0.125) and NNNUSDT rank 5 (no leg); the rank-17/18 tie decides the bottom-leg cut with N = 21: BTCUSDT takes rank 17 (no leg) and EEEUSDT rank 18 (bottom leg, -0.125) under the PD5 id-ascending tie-break"),
                                      dict(decision="XD2", note="JJJUSDT/NNNUSDT tie again at the rank-4/5 boundary: the candidate book follows the same rule")]),
        suspension_case=dict(
            decision="XD3", day=XD3, instant=day_iso(XD3),
            rule="[G p.16] 'Require at least four instruments per leg': when the ranked set gives fewer than four per leg the once-daily rebalance is UNAVAILABLE for that decision",
            eligible_count=len(rk3["ids"]), ranked_count=lg3["n_ranked"],
            quintile_size=n_num(F(lg3["quintile_size"]), "15/5 = 3 under floor/ceil/round: the same under every reading"),
            rebalance_available=lg3["leg_ok"],
            target_weights_note="no new target is produced for XD3; existing holdings and their marks are reported separately (PB2's min-20 suspension fixture owns the existing-holdings question, U-B2-5)",
        ),
        two_day_sequence=dict(
            note=("[G p.18]'s turnover definition at the second decision: sum |target - pretrade|, where the pretrade "
                  "weights are the first day's book DRIFTED by the day's returns ([G p.8] 'if yesterday's weights were w "
                  "and today's asset returns are r, pre-trade weights reflect the updated portfolio equity'; PB4's D102 "
                  "reading: the pre-trade equity denominator, 1.0 for this book)"),
            day1_book={f"binance_usdm:{i}": n_num(w1[i], "day-1 target weight: +-0.125 (0.5 or -0.5 within a 4-name leg)") for i in sorted(w1)},
            day1_returns=[dict(instrument_id=f"binance_usdm:{i}", symbol=i,
                               return_=n_num(r110[i], f"the day-{XD1} return of {i} (a declared one-day step; 0 for names without one)"),
                               contribution=n_num(w1[i] * r110[i], "w * r")) for i in sorted(r110) if r110[i] != 0],
            portfolio_growth=n_num(growth, "1 + sum(w_i * r_i) over the held names = the pre-trade equity factor"),
            pretrade_weights={f"binance_usdm:{i}": n_num(pretrade[i], "w_i*(1+r_i)/growth (the drifted pre-trade weight; an entrant has no pretrade weight, an exit drifts down but is not yet sold)")
                              for i in sorted(pretrade)},
            day2_book={f"binance_usdm:{i}": n_num(tgt2[i], "day-2 target weight") for i in sorted(tgt2)},
            entrants=[f"binance_usdm:{i}" for i in sorted(set(tgt2) - set(w1))],
            exits=[f"binance_usdm:{i}" for i in sorted(set(w1) - set(tgt2))],
            turnover=n_num(turnover, "sum over the union of the names of |target - pretrade| (entrants and exits included, [G p.15])"),
            cost_at_1x=n_num(cost1x, f"turnover * 10 bp per side = {frac_str(turnover)} * {frac_str(COST_RATE)} on the 1.0 starting-equity denominator (PD10, [G p.16] deducts fees AND funding; the funding booking is PB3's ledger)"),
            cost_at_2x=n_num(2 * cost1x, f"2x: the 1x cost doubled = 2 * {frac_str(cost1x)} (PD10 scenario multiple)"),
            cost_at_3x=n_num(3 * cost1x, f"3x: the 1x cost tripled = 3 * {frac_str(cost1x)} (PD10 scenario multiple)"),
            no_cost_variant=dict(note="[G p.16] 'retain a no-cost output for arithmetic comparison': the same book, turnover and returns WITHOUT the cost deduction",
                                 turnover=n_num(turnover, "the same turnover"),
                                 cost=n_num(F(0), "no cost: the arithmetic comparison output"),
                                 funding=n_num(F(0), "no funding either: the no-cost output is a pure arithmetic comparison (the net output deducts both, PD24/xsmom_deducts_fees_and_funding)"),
                                 net_weights={f"binance_usdm:{i}": n_num(tgt2[i], "the same target weights: the no-cost difference is in the account path, not the targets") for i in sorted(tgt2)}),
        ),
    )
    write_yaml("02_xsmom.yaml", doc)
    return rk1, rk2, rk3, lg1, lg2, lg3, turnover


def carry_window(day):
    """The 168 completed hours ending at the day's 00:00 decision: [day-7 00:00, day 00:00)."""
    lo = day - 7
    rows = []
    for d in range(lo, day):
        for h in FUNDING_HOURS:
            rows.append((d, h))
    return rows


def carry_sum(iid, day, weighted=False):
    tot = F(0)
    for d, h in carry_window(day):
        r = funding_rate(iid, d, h)
        if weighted:
            tot += mark_of(iid, d, h) * r
        else:
            tot += r
    return tot


def write_file03():
    btc_primary = {d: carry_sum("BTCUSDT", d) for d in (CD1, CD2, CD3)}
    btc_alt = {d: carry_sum("BTCUSDT", d, weighted=True) for d in (CD1, CD2, CD3)}
    eth_primary = {d: carry_sum("ETHUSDT", d) for d in (CD1, CD2, CD3)}
    eth_alt = {d: carry_sum("ETHUSDT", d, weighted=True) for d in (CD1, CD2, CD3)}
    events = []
    for d, h in carry_window(CD1):
        events.append(dict(day=d, date=date_iso(d), hour=f"{h:02d}:00", instant=iso(hour_open_ms(d, h)),
                           rate=n_num(funding_rate("BTCUSDT", d, h), "realized settlement rate (funding.csv)"),
                           mark=n_num(mark_of("BTCUSDT", d, h), "the venue settlement mark (D98: the open of the mark bar at the settlement hour)"),
                           in_cd1_window=True, in_cd2_window=(d >= CD2 - 7), in_cd3_window=(d >= CD3 - 7)))
    # boundary probes
    left = (CD1 - 7, 0)
    excl = (CD1, 0)
    incl_excl = btc_primary[CD1] + funding_rate("BTCUSDT", *excl)
    alt_left = btc_primary[CD1] - funding_rate("BTCUSDT", *left)
    # the open: the matched pair at the CD1 fill instant (the 01:00 open of day 112).
    # R-5 (PB3's accepted carry-leg sizing, re-adopted by the controller's D119): each leg is sized
    # from 0.5E/(1+c) with c = the PD10 per-side cost rate of the scenario (1x: 10 bp = 0.001),
    # lot-rounded toward zero and matched at the smaller quantity -- the cost reserve makes each
    # leg's 0.5E budget cover its own per-side fee.
    leg_budget = F(1, 2) * STARTING_EQUITY / (1 + COST_RATE)
    q_want = min(leg_budget / price_of("BTCUSDT", CD1),
                 leg_budget / price_of("BTCUSDT_SPOT", CD1))
    q = lot_round_down(q_want, LOT_STEP)
    spot_px, perp_px = price_of("BTCUSDT_SPOT", CD1), price_of("BTCUSDT", CD1)
    spot_notional, perp_notional = q * spot_px, q * perp_px
    committed_deployed = spot_notional + F(13, 10) * perp_notional
    exit_spot, exit_perp = price_of("BTCUSDT_SPOT", CD2), price_of("BTCUSDT", CD2)
    funding_flows = []
    total_funding = F(0)
    for d, h in ((CD1, 8), (CD1, 16), (CD2, 0)):
        r = funding_rate("BTCUSDT", d, h)
        m98 = mark_of("BTCUSDT", d, h)
        m86 = mark_of("BTCUSDT", d, h - 1) if h > 0 else mark_of("BTCUSDT", d - 1, 23)
        flow = -(-q) * m98 * r
        alt_flow = -(-q) * m86 * r
        total_funding += flow
        funding_flows.append(dict(instant=iso(hour_open_ms(d, h)), rate=n_num(r, "realized rate (funding.csv)"),
                                  settlement_mark_d98=n_num(m98, "D98: the open of the hourly mark bar at the settlement hour"),
                                  settlement_mark_d86=n_num(m86, "the superseded D86 close-of-previous-bar reading, published as a labelled alternative"),
                                  cash_flow_d98=n_num(flow, f"[G p.17] cash flow = -q*M*f on the position actually held (q = {frac_str(-q)} the short leg; positive = received)"),
                                  cash_flow_d86=n_num(alt_flow, "the same flow under the D86 mark"),
                                  difference=n_num(flow - alt_flow, "the mark-convention difference (PB3's class-(ii) fixture owns the rule)")))
    spot_pnl = q * (exit_spot - spot_px)
    perp_pnl = (-q) * (exit_perp - perp_px)
    cost_entry = (spot_notional + perp_notional) * COST_RATE
    cost_exit = (q * exit_spot + q * exit_perp) * COST_RATE
    net = spot_pnl + perp_pnl + total_funding - cost_entry - cost_exit
    doc = dict(
        schema_version=1, fixture="pb5/03_carry_condition",
        purpose=("[G p.16] Baseline 3: the trailing seven-day realized funding sum as an ENTRY CONDITION "
                 "(PD19: the 168 completed hours ending at the decision instant, settlements strictly before it), "
                 "the matched long-spot/short-perpetual pair (PD16 v2 committed capital; the D99 matched quantity "
                 "under PB3's R-5 cost reserve, re-adopted by D119), "
                 "one close when the condition turns negative, and the funding payments of the held window under "
                 "the D98 settlement mark.  The ledger booking itself is PB3's (05_carry.yaml)"),
        guide_refs=["G p.3", "G p.13", "G p.16", "G p.17", "G p.19"],
        plan_refs=["docs/plan_phase0b.md PB5, PD16, PD19, PD20, PD21", "D84 (PD16 v2)", "D98 (the settlement mark)",
                   "D99 (the matched quantity and the sizing reference price)",
                   "D119 (the R-5 cost reserve re-adopted for the carry sizing; SCHEMA.md section 7)",
                   "tests/fixtures/hand/pb3/05_carry.yaml"],
        condition=dict(
            rule="[G p.16]: open the two-leg only when the trailing seven-day realized funding sum is positive, using only settlements already observed; the condition forecasts nothing",
            window_hours=168,
            window_rule="PD19: the 168 completed hours ending at the decision instant = [day-7 00:00, day 00:00); only settlements with calc_time STRICTLY before the decision instant count",
            readings=dict(
                primary="the sum of the realized settlement RATES (sign-relevant for the short leg and computable before any position exists)",
                alternative="the mark-weighted sum (sum of M*f), published beside it; this world's marks are flat through day 111, so the two readings agree in sign at every decision (asserted by the oracle)",
            ),
            per_decision=[
                dict(decision="CD1", day=CD1, instant=day_iso(CD1), btc_rate_sum=n_num(btc_primary[CD1], "sum of the 21 realized rates in [day 105 00:00, day 112 00:00)"),
                     btc_mark_weighted_sum=n_num(btc_alt[CD1], "sum of M*f over the same 21 settlements"),
                     eth_rate_sum=n_num(eth_primary[CD1], "ETH: every rate in the window is -1 bp"),
                     eth_mark_weighted_sum=n_num(eth_alt[CD1], "ETH mark-weighted"),
                     condition_met=btc_primary[CD1] > 0, decision_note="BTC opens; ETH does NOT open (its sum is negative)"),
                dict(decision="CD2", day=CD2, instant=day_iso(CD2), btc_rate_sum=n_num(btc_primary[CD2], "sum of the 21 realized rates in [day 106 00:00, day 113 00:00)"),
                     btc_mark_weighted_sum=n_num(btc_alt[CD2], "sum of M*f over the same 21 settlements"),
                     eth_rate_sum=n_num(eth_primary[CD2], "ETH"), eth_mark_weighted_sum=n_num(eth_alt[CD2], "ETH mark-weighted"),
                     condition_met=btc_primary[CD2] > 0, decision_note="BTC closes (the condition turned negative); ETH still flat"),
                dict(decision="CD3", day=CD3, instant=day_iso(CD3), btc_rate_sum=n_num(btc_primary[CD3], "the 21 rates of [day 107 00:00, day 114 00:00) sum to EXACTLY zero by construction"),
                     btc_mark_weighted_sum=n_num(btc_alt[CD3], "sum of M*f over the same 21 settlements"),
                     eth_rate_sum=n_num(eth_primary[CD3], "ETH"), eth_mark_weighted_sum=n_num(eth_alt[CD3], "ETH mark-weighted"),
                     condition_met=btc_primary[CD3] > 0, decision_note="EXACTLY zero is NOT positive: no position is opened and none exists"),
            ],
            settlements_in_the_cd1_window=events,
            boundary_probe=dict(
                note="PD19's strict-before rule asserted on both edges",
                left_edge_settlement=dict(instant=iso(hour_open_ms(*left)), rate=n_num(funding_rate("BTCUSDT", *left), "the settlement at exactly t-168h"),
                                          included=True,
                                          reason="the window is [t-168h, t): the settlement at its opening instant counts",
                                          alternative_sum=n_num(alt_left, "if the left edge were read as exclusive the sum would be this; the sign is unchanged")),
                right_edge_settlement=dict(instant=iso(hour_open_ms(*excl)), rate=n_num(funding_rate("BTCUSDT", *excl), "the settlement exactly at the decision instant"),
                                           included=False,
                                           reason="PD19: only settlements with calc_time STRICTLY before the decision instant count",
                                           leakage_trap_sum=n_num(incl_excl, "if the settlement at the instant were wrongly included the CD1 sum would be this and the sign FLIPS: the position would not open (the [G p.13, 16] leakage trap)"),
                                           leakage_trap_verdict=("the trap is load-bearing on this world: including the settlement at exactly the decision instant turns "
                                                                 "+49/10000 into a negative sum, so the CD1 decision changes")),
                later_settlements_note=("the settlements of day 112 08:00/16:00 and later are in the world and are ignored by the CD1 decision; including the whole of day 112 would also flip the sign (published in the leakage trap above)"),
            ),
        ),
        open_and_close=dict(
            entry_instant=iso(hour_open_ms(CD1, FILL_HOUR)),
            size_rule=("PD16 v2/D84: each leg 0.5E of the starting equity, the derivative collateral 0.65E (1.3 x the short leg) held "
                       "separately and never netted; D99 (E-2) with PB3's R-5 cost reserve (re-adopted by D119): each leg's budget is "
                       "0.5E/(1+c) with c = the PD10 per-side cost rate of the scenario (1x: 10 bp = 0.001), lot-rounded toward zero to "
                       "the lot step and MATCHED at the smaller quantity, so a leg's filled notional plus its own per-side fee fits its "
                       "0.5E budget; the unallocated remainder stays cash, and the committed capital is the deployed q*spot_ref + 1.3*q*perp_ref"),
            sizing_reference_price="the PD20 fill-bar open (the price at which the order executes), D99 (E-4)",
            matched_qty=n_num(q, f"R-5/D119: floor toward zero to the lot step 0.001 (PD9) of min((0.5E/(1+c))/spot_open, (0.5E/(1+c))/perp_open), c = {frac_str(COST_RATE)}; the unrounded target is {frac_str(q_want)} = {decimal_display(q_want)[0]}, and one lot more ({decimal_display(q + LOT_STEP)[0]} = {frac_str(q + LOT_STEP)}) would need {frac_str((q + LOT_STEP) * price_of('BTCUSDT', CD1))} > the reserved budget {frac_str(leg_budget)} = {decimal_display(leg_budget)[0]}"),
            spot_fill_price=n_num(spot_px, "the 01:00 open of the BTC spot series on day 112"),
            perp_fill_price=n_num(perp_px, "the 01:00 open of the BTC perp series on day 112 (the mark steps only at 08:00, D98/R-6)"),
            spot_notional=n_num(spot_notional, f"q * spot open = {frac_str(q)} * {frac_str(spot_px)}"),
            perp_notional=n_num(perp_notional, f"q * perp open = {frac_str(q)} * {frac_str(perp_px)}"),
            collateral_reserved=n_num(F(13, 10) * perp_notional, f"1.3 x the perp short notional = {frac_str(F(13, 10))} * {frac_str(perp_notional)}, held separately and never netted (PD16 v2/D84)"),
            committed_capital_deployed=n_num(committed_deployed, f"D99: q*spot_ref + 1.3*q*perp_ref = {frac_str(spot_notional)} + {frac_str(F(13, 10) * perp_notional)} (the DEPLOYED figure)"),
            committed_capital_pd16=n_num(F(115, 100) * STARTING_EQUITY, "PD16 v2/D84: 0.5E + 0.65E = 1.15E = 115,000 (the design figure)"),
            committed_capital_difference=n_num(committed_deployed - F(115, 100) * STARTING_EQUITY,
                                               f"deployed - 1.15E = {frac_str(committed_deployed)} - {frac_str(F(115, 100) * STARTING_EQUITY)}; the return denominator is an ESCALATION (SCHEMA.md E-PB5-4): PD16 v2 fixes 1.15E, the PB3 fixture (D99 E-2) reports the deployed figure"),
            cash_left=n_num(STARTING_EQUITY - spot_notional - F(13, 10) * perp_notional, f"E - spot_notional - 1.3*perp_notional = {frac_str(STARTING_EQUITY)} - {frac_str(committed_deployed)}; the unallocated remainder stays cash (no borrowed capital)"),
            entry_costs=n_num(cost_entry, f"10 bp per side of EACH leg's entry notional = {frac_str(COST_RATE)} * {frac_str(spot_notional + perp_notional)} ([G p.16] charge both execution legs; PD10)"),
            exit_instant=iso(hour_open_ms(CD2, FILL_HOUR)),
            exit_spot_price=n_num(exit_spot, "the 01:00 open of the BTC spot series on day 113"),
            exit_perp_price=n_num(exit_perp, "the 01:00 open of the BTC perp series on day 113"),
            exit_costs=n_num(cost_exit, f"10 bp per side of each leg's exit notional = {frac_str(COST_RATE)} * {frac_str(q * exit_spot + q * exit_perp)}"),
        ),
        funding_payments_of_the_held_window=dict(
            holding_window=[iso(hour_open_ms(CD1, FILL_HOUR)), iso(hour_open_ms(CD2, FILL_HOUR))],
            note=("the settlements strictly inside the holding window, on the position actually held ([G p.17]); the short's cash flow is "
                  "-q*M*f with q negative, so a positive rate is RECEIVED and a negative rate is PAID; the sum is referenced to PB3's "
                  "carry law, not re-derived beyond these numbers"),
            payments=funding_flows,
            total_funding=n_num(total_funding, "sum of the three settlement flows (net received) = " +
                               " + ".join(r["cash_flow_d98"]["fraction"] for r in funding_flows)),
        ),
        ledger_flows=dict(
            spot_leg_price_pnl=n_num(spot_pnl, f"long spot: q*(exit - entry) = {frac_str(q)} * ({frac_str(exit_spot)} - {frac_str(spot_px)}) (the spot convention: cash pays the notional, PB3 R-1)"),
            perp_leg_price_pnl=n_num(perp_pnl, f"short perp: (-q)*(exit - entry) = {frac_str(-q)} * ({frac_str(exit_perp)} - {frac_str(perp_px)})"),
            basis_change=n_num((exit_perp - exit_spot) - (perp_px - spot_px), "the basis moved from 0.00 at entry to (perp - spot) at exit; [G p.16] basis changes flow through the ledger"),
            funding=n_num(total_funding, "the funding of the held window (above)"),
            costs=n_num(cost_entry + cost_exit, f"entry + exit execution costs = {frac_str(cost_entry)} + {frac_str(cost_exit)}"),
            net_to_equity=n_num(net, f"spot price P&L + perp price P&L + funding - costs = {frac_str(spot_pnl)} + {frac_str(perp_pnl)} + {frac_str(total_funding)} - {frac_str(cost_entry)} - {frac_str(cost_exit)}: [G p.16]'s research framing is financing and limits to arbitrage, NOT a constant yield, and this world's basis move makes the pair lose money"),
            research_framing_note=("[G p.16]: cash-and-carry is not a guaranteed funding yield ([G p.3]); the fixture reports the actual funding events and the capital committed to both legs"),
        ),
    )
    write_yaml("03_carry_condition.yaml", doc)
    return doc


def benchmark_membership():
    """PD18: the benchmark's membership at a comparison instant is the eligible set of the PRECEDING
    decision (one-decision lag), equal weight within it.  The declared sets:
      the day-109 decision: the 22 baseline ids + WWWUSDT (23); PPPUSDT is declared ineligible there;
      the day-110 decision : the 22 baseline ids (WWWUSDT out, PPPUSDT back in) -> 22.
    So the benchmark's membership has 22 names at both comparison instants, but a DIFFERENT set: an
    entrant (PPPUSDT) and an exit (WWWUSDT)."""
    v1 = [i for i in BASELINE_IDS if i != "PPPUSDT"] + ["WWWUSDT"]
    v2 = [i for i in BASELINE_IDS]
    return v1, v2


def day_return(iid, day):
    row = book_row(iid)
    r = {T_DAYS[k]: F(row["s"]) * row["a"] for k in row["td"]}
    r.update({X_DAYS[k]: F(amp) for k, amp in row["steps"]})
    return r.get(day, F(0))


def write_file04():
    v1, v2 = benchmark_membership()
    r110 = {i: day_return(i, VB1) for i in v1}
    ret1 = sum(r110.values(), F(0)) / len(v1)
    r111 = {i: day_return(i, VB2) for i in v2}
    ret2 = sum(r111.values(), F(0)) / len(v2)
    w1 = {i: F(1, len(v1)) for i in v1}
    growth = 1 + sum(w1[i] * r110[i] for i in v1)
    pretrade = {i: w1[i] * (1 + r110[i]) / growth for i in v1}
    w2 = {i: F(1, len(v2)) for i in v2}
    names = sorted(set(pretrade) | set(w2))
    turnover = sum(abs(w2.get(i, F(0)) - pretrade.get(i, F(0))) for i in names)
    doc = dict(
        schema_version=1, fixture="pb5/04_comparators",
        purpose=("[G p.15]'s comparators for the crypto baselines: an equal-weight VENUE return benchmark "
                 "with one-decision-lagged membership (PD18), BTC buy-and-hold and cash, plus the label "
                 "rules that make the comparison honest (never 'total crypto market return'; a "
                 "low-minus-high volume sort is a liquidity sort, not the LTW size factor)"),
        guide_refs=["G p.13", "G p.15", "G p.16", "G p.19"],
        plan_refs=["docs/plan_phase0b.md PB5, PD18, PD28", "specs/crypto_spec.yaml comparators.*, labels.*"],
        venue_benchmark=dict(
            rule=("[G p.15]: an equal-weight venue return benchmark across ELIGIBLE instruments with lagged membership, or "
                  "another declared implementable rule; PD18 fixes the lag: the membership is the eligible set as of the "
                  "PRECEDING 00:00 UTC decision, equal weight within it"),
            membership_is_not_a_universe=("the membership is the PB2 eligible set (an input of this fixture); an instrument that a "
                                          "baseline SKIPS for an incomplete signal window STAYS in this membership (PD22: skipped "
                                          "for a baseline is not ineligible)"),
            lagged_membership=[
                dict(comparison_instant="VB1", day=VB1, instant=day_iso(VB1),
                     membership_decision_day=VB1 - 1, membership_decision=day_iso(VB1 - 1),
                     membership=[f"binance_usdm:{i}" for i in sorted(v1)], n=len(v1),
                     weight=n_num(F(1, len(v1)), "equal weight 1/n within the lagged membership")),
                dict(comparison_instant="VB2", day=VB2, instant=day_iso(VB2),
                     membership_decision_day=VB2 - 1, membership_decision=day_iso(VB2 - 1),
                     membership=[f"binance_usdm:{i}" for i in sorted(v2)], n=len(v2),
                     weight=n_num(F(1, len(v2)), "equal weight 1/n within the lagged membership")),
            ],
            membership_change=dict(
                entrants=[f"binance_usdm:{i}" for i in sorted(set(v2) - set(v1))],
                exits=[f"binance_usdm:{i}" for i in sorted(set(v1) - set(v2))],
                reason=("declared inputs: WWWUSDT is eligible at the day-109 decision and ineligible at the day-110 decision; "
                        "PPPUSDT is ineligible at day 109 and eligible again at day 110.  The lag is one decision, so VB2's "
                        "membership reflects the day-110 set"),
            ),
            daily_returns=[
                dict(comparison_instant="VB1", day=VB1,
                     per_member_contributions=[dict(instrument_id=f"binance_usdm:{i}", return_=n_num(r110[i], f"the day-{VB1} one-day return of {i}"),
                                                     contribution=n_num(r110[i] / len(v1), "(1/n) x the day's return"))
                                               for i in sorted(v1) if r110[i] != 0],
                     benchmark_return=n_num(ret1, f"equal-weighted average of the members' day-{VB1} returns = (1/5 + 1/5)/23 = 2/115"),
                     note="a quiet interval for most members: only two names move on the day"),
                dict(comparison_instant="VB2", day=VB2,
                     per_member_contributions=[dict(instrument_id=f"binance_usdm:{i}", return_=n_num(r111[i], f"the day-{VB2} one-day return of {i}"),
                                                     contribution=n_num(r111[i] / len(v2), "(1/n) x the day's return"))
                                               for i in sorted(v2) if r111[i] != 0],
                     benchmark_return=n_num(ret2, "equal-weighted average = (4 + 1 + 2 + 2 - 3)/100/22 = 3/1100"),
                     note=("WWWUSDT's +3% move on this day is NOT in the membership (the lag excludes it): the one-decision lag "
                           "is load-bearing here"),
                     ),
            ],
            cumulative_return=n_num((1 + ret1) * (1 + ret2) - 1, "the two-day compounded benchmark return"),
            turnover=dict(
                rule="[G p.18]: sum |target - pretrade| with the pretrade weights drifted by the day's returns and the membership updated",
                pretrade_weights={f"binance_usdm:{i}": n_num(pretrade[i], "the VB1 book drifted over the day; an entering member has no pretrade weight and a leaving member is still held") for i in sorted(pretrade)},
                target_weights={f"binance_usdm:{i}": n_num(w2[i], "the VB2 equal-weight target") for i in sorted(w2)},
                turnover=n_num(turnover, "sum |target - pretrade| over the union (entrants and exits included, [G p.15])"),
                growth_factor=n_num(growth, "1 + sum(w_i*r_i) over the VB1 membership"),
            ),
            label_rules=dict(
                forbidden_label="total crypto market",
                forbidden_label_assertion="the string never appears in any expected label of this fixture or of the baselines' reports",
                permitted_label="equal-weight venue return benchmark with one-decision-lagged membership (venue, sample and spec version stated)",
                source="[G p.15]: 'It must not be called the total crypto market return unless its weighting inputs and coverage justify that label'",
            ),
        ),
        btc_buy_and_hold=dict(
            rule="[G p.15] BTC buy-and-hold kept as an additional simple comparator",
            points=[dict(name="information instant", day=VB1 - 1, instant=day_iso(VB1 - 1),
                         btc_close=n_num(price_of("BTCUSDT", VB1 - 1), "the BTC perp close of the day before the first comparison instant")),
                    dict(name="valuation instant", day=VB2, instant=day_iso(VB2),
                         btc_close=n_num(price_of("BTCUSDT", VB2), "the BTC perp close at the second comparison instant")),
                    dict(name="intermediate (day-110) close", day=VB1, instant=day_iso(VB1),
                         btc_close=n_num(price_of("BTCUSDT", VB1), "used for the two-point decomposition")),
                    ],
            two_point_return=n_num(price_of("BTCUSDT", VB2) / price_of("BTCUSDT", VB1 - 1) - 1,
                                   "close(VB2)/close(VB1-1) - 1: one multiplication, one division, one subtraction (a two-point hand computation)"),
            decomposition=dict(day_110=n_num(price_of("BTCUSDT", VB1) / price_of("BTCUSDT", VB1 - 1) - 1, "the day-110 step (q.v. the day-111 step)"),
                               day_111=n_num(price_of("BTCUSDT", VB2) / price_of("BTCUSDT", VB1) - 1, "the day-111 step"),
                               compounded=n_num((1 + (price_of("BTCUSDT", VB1) / price_of("BTCUSDT", VB1 - 1) - 1))
                                                * (1 + (price_of("BTCUSDT", VB2) / price_of("BTCUSDT", VB1) - 1)) - 1,
                                                "the two daily returns compounded")),
            no_cost_note="the comparator carries no costs, no funding and no max drawdown adjustment: it is a buy-and-hold price series ([G p.15])",
        ),
        cash=dict(
            rule="[G p.15] cash kept as an additional simple comparator; [G p.19] no Treasury yield on collateral by default",
            daily_returns=[dict(day=VB1, value=n_num(F(0), "cash earns no yield in this world (PD12/PD19: no Treasury yield by default)")),
                           dict(day=VB2, value=n_num(F(0), "cash"))],
            cumulative_return=n_num(F(0), "0 over the two comparison days"),
            collateral_note="the derivative collateral is held separately and never netted (PD16 v2); it earns nothing here",
        ),
        label_assertions=dict(
            never_total_crypto_market="total crypto market",
            expected_labels=dict(
                benchmark="equal-weight venue return benchmark (one-decision-lagged membership, PD18)",
                verdict="VENUE ADAPTATION (venue, sample and specification version stated, [G p.15])",
                volatility_target="a convention, not a promised risk outcome ([G p.19])",
                cost_scenario="declared conservative cost scenario (PD10)",
                liquidation="liquidation realism limited (PD8, [G p.19])",
                size_or_liquidity="a liquidity sort, never the LTW size factor; true size replication reported unavailable ([G p.15])",
            ),
            forbidden_substrings=["total crypto market"],
            required_substrings=["liquidity sort", "VENUE ADAPTATION"],
            ltw_status="exact LTW replication LIMITED ([G p.15]) -- the exception stays on the report's first page and in the appendix ([G p.34])",
        ),
        implementation_checks_independent_of_expected_alpha=dict(
            source="$/specs/crypto_spec.yaml comparators.implementation_checks_independent_of_expected_alpha; [G p.15]",
            cases=[
                dict(check="a one-contract long reproduces that contract's price P&L before fees and funding",
                     fixture="tests/fixtures/hand/pb3/01_fixed_quantity.yaml s1_long (referenced, not repeated)"),
                dict(check="a short reverses price P&L and funding direction subject to fees",
                     fixture="tests/fixtures/hand/pb3/01_fixed_quantity.yaml s2_short (referenced)"),
                dict(check="equal-weight contributions sum to the reported account change",
                     fixture="the venue benchmark's per-member contributions above sum to its daily return AND (times equity) to the account change"),
                dict(check="turnover includes entrants and exits",
                     fixture="this file's turnover union and 02_xsmom.yaml's two-day sequence"),
                dict(check="a quiet and a disrupted interval both exercise the ledger",
                     fixture="VB1 is quiet (two movers) and VB2 is disrupted (five movers); the trend book's three days in 01_trend.yaml carry a fill, fees and funding"),
            ],
        ),
    )
    write_yaml("04_comparators.yaml", doc)
    return doc


def write_file05():
    try:
        with open(os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", "specs", "crypto_spec.yaml")), "rb") as fh:
            spec_file_sha = hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        spec_file_sha = None
    doc = dict(
        schema_version=1, fixture="pb5/05_manifest_and_report",
        purpose=("the [G p.16] FREEZE as data (`all three baselines ... saved before agent search`) and the "
                 "[G p.16] baseline-report field list as an expected-keys fixture: keys and value shapes, not "
                 "numbers (the trend book's first three days of real numbers are in 01_trend.yaml)"),
        guide_refs=["G p.8", "G p.9", "G p.16", "G p.19", "G p.20", "G p.34", "G p.36"],
        plan_refs=["docs/plan_phase0b.md PB5 (Baseline report, Freeze, Storage and compute discipline)",
                   "specs/crypto_spec.yaml baselines.baseline_report_fields, baselines.baseline_report_packet_fields, "
                   "report.*, labels.*; records.manifest_form (the D79 manifest precedent)"],
        baseline_manifest=dict(
            note=("the EXPECTED SHAPE of the frozen-baseline manifest ([G p.16]: the three baselines frozen -- spec hash "
                  "plus code commit -- before any agent search; all later comparisons use their exact frozen versions).  "
                  "The fixture asserts the KEYS and the value SHAPES; the hashes themselves cannot exist before the code "
                  "does, and the fixture must never be edited to make a run pass"),
            required_keys=["spec_path", "spec_status", "spec_file_sha256", "spec_canonical_json_sha256",
                           "code_commit", "code_commit_short", "frozen_at_utc", "frozen_before_search",
                           "baselines", "cost_scenario_label", "annualization_convention", "denominators"],
            spec_path="$/specs/crypto_spec.yaml",
            spec_status="FROZEN_v1 (D105; the loader refuses any other status for a real-data run)",
            spec_file_sha256=dict(captured_at_authoring=spec_file_sha,
                                  note=("captured from specs/crypto_spec.yaml at fixture-authoring time as a RECORD, not an "
                                        "assertion: a later spec version changes this value and the run records the new one "
                                        "([G p.9] a change needs a new version and a written reason)")),
            spec_canonical_json_sha256=dict(value=None, shape="64 lowercase hex characters",
                                            note="the loader's canonical-JSON hash of the spec tree (PB0 format rule); the run stores it beside the path and status"),
            code_commit=dict(value=None, shape="40 lowercase hex characters",
                             note="the commit that froze the baselines ([G p.16]); the report header carries it"),
            code_commit_short=dict(value=None, shape="7-12 lowercase hex characters",
                                   note="the abbreviated commit the report header prints"),
            frozen_at_utc=dict(value=None, shape="a quoted UTC instant with milliseconds"),
            frozen_before_search=dict(value=True, note="[G p.16, p.3]: frozen BEFORE any agent search or candidate result; this boolean is the freeze's assertion"),
            baselines=dict(shape="one entry per baseline, each {module, canonical_hash}",
                           entries=[dict(name="trend", module="$/src/aiquant/crypto/baselines/trend.py",
                                         canonical_hash=dict(value=None, shape="64 lowercase hex characters",
                                                             note="the canonical hash of the frozen baseline's outputs on the fixture world")),
                                    dict(name="xsmom", module="$/src/aiquant/crypto/baselines/xsmom.py",
                                         canonical_hash=dict(value=None, shape="64 lowercase hex characters")),
                                    dict(name="carry", module="$/src/aiquant/crypto/baselines/carry.py",
                                         canonical_hash=dict(value=None, shape="64 lowercase hex characters")),
                                    dict(name="venue_benchmark", module="$/src/aiquant/crypto/baselines/venue_benchmark.py",
                                         canonical_hash=dict(value=None, shape="64 lowercase hex characters"))]),
            denominators=dict(carry="the committed capital (PD16 v2: 1.15E; D99 E-2 reports the deployed figure -- escalation E-PB5-4)",
                              xsmom="1.0 starting equity", trend="1.0 starting equity with the PD21 buffer disclosed",
                              rule="[G p.9]: one denominator per baseline, identical across Sharpe, drawdown and turnover"),
            cost_scenario_label="declared conservative cost scenario (PD10: taker 5 bp + half-spread 2 bp + impact 3 bp per side at 1x/2x/3x)",
            annualization_convention="daily mean x 365 ([G p.20], specs/crypto_spec.yaml baselines.baseline_annualization); the frequency convention and the sample length are reported beside every metric",
        ),
        report_fields=dict(
            note=("[G p.16] 'For each rule show daily net account returns, gross P&L, funding, trading costs, exposure, "
                  "turnover, drawdown, missing-data decisions and eligible count.  Evaluate 1x/2x/3x execution-cost "
                  "scenarios without selecting the most flattering window.'  Keys and shapes only"),
            per_baseline=[
                dict(field="daily_net_account_returns", shape="a series of one value per UTC day, each a signed decimal ratio",
                     source="[G p.16]", hand_series="01_trend.yaml three_day_series.days[*].daily_net_return"),
                dict(field="gross_pnl", shape="a per-day signed amount in the account currency", source="[G p.16]"),
                dict(field="funding", shape="a per-day signed amount (positive = paid away); several settlements in a day added with their actual rates and notionals", source="[G p.16, p.18]"),
                dict(field="trading_costs", shape="a per-day signed amount, decomposed by component (fee, half-spread, impact)", source="[G p.16, p.18]"),
                dict(field="exposure", shape="{gross, net} per day, each a ratio of equity, with the realized exposure reported", source="[G p.16, p.19]"),
                dict(field="turnover", shape="sum |target - pretrade| per rebalance plus a period aggregate", source="[G p.18]"),
                dict(field="drawdown", shape="{max_drawdown, max_drawdown_duration_days} over the sample", source="[G p.16, p.20]"),
                dict(field="missing_data_decisions", shape="a list of {day, instrument_id, reason_code} using the [G p.7] vocabulary; missing is never zero", source="[G p.16, p.7]"),
                dict(field="eligible_count", shape="an integer per decision (and the excluded-notional not-computable split, PD14)", source="[G p.16, p.14]"),
                dict(field="cost_scenarios", shape="{x1, x2, x3} daily return series, each computed end-to-end; no headline selects the most flattering window", source="[G p.16, p.18]"),
            ],
            packet_fields=[
                dict(field="cumulative_equity", shape="a series or {final} on the stated denominator", source="[G p.20]"),
                dict(field="maximum_drawdown_and_duration", shape="{max_drawdown, duration_days, start, end}", source="[G p.20]"),
                dict(field="worst_day_and_week", shape="{worst_day, worst_week}", source="[G p.20]"),
                dict(field="daily_mean_and_standard_deviation", shape="{mean, std} with the frequency convention stated", source="[G p.20]"),
                dict(field="sharpe_with_uncertainty", shape="{sharpe, stderr, n_days, annualization}", source="[G p.20] 'Sharpe with its uncertainty'"),
                dict(field="monthly_return_panels", shape="a table month -> return per baseline", source="[G p.20]"),
                dict(field="long_only_and_short_only_contributions", shape="{long, short} contribution series so a failing leg cannot hide behind market direction", source="[G p.20]"),
                dict(field="gross_and_net_exposure", shape="per-day {gross, net}", source="[G p.20]"),
                dict(field="costs_by_component", shape="{fee, half_spread, impact} totals", source="[G p.20]"),
                dict(field="funding_contribution", shape="a signed total and a per-day series", source="[G p.20]"),
                dict(field="instrument_concentration", shape="per instrument {days_held, mean_weight, contribution}", source="[G p.20]"),
            ],
            labels_reported_beside_every_metric=["spec_version", "venue", "sample_dates", "frequency_convention", "autocorrelation_note",
                                                 "denominator", "cost_scenario", "volatility_target_is_a_convention",
                                                 "liquidation_realism_limited", "exceptions_on_page_one_and_in_the_appendix"],
            enduring_rule=("[G p.36] verbatim: every reported return must connect to a known data version, a permitted decision, "
                           "an actual simulated holding and a recorded selection history"),
            no_selection_of_the_most_flattering_window=True,
            quiet_and_disrupted_intervals="VB1 is quiet and VB2 disrupted in 04_comparators.yaml; the trend book's three days in 01_trend.yaml carry a fill, fees and funding",
        ),
        escalations=[
            dict(id="E-PB5-1", title="the flat instrument's zero vol",
                 text=("[G p.16] gives the trend weight as sign x inverse of the 30-day vol.  DDDUSDT's path is exactly flat, so "
                       "its 30-day vol is exactly 0 and the inverse does not exist; its signal is exactly 0, so the product is "
                       "defined or not depending on the ORDER the implementation evaluates (0 x (1/0) vs (0 x sign) first).  The "
                       "fixture asserts: the flat instrument never receives a weight, its signal is exactly 0 (not a rounding "
                       "artefact), and it stays in the benchmark universe.  A builder must decide explicitly; a float "
                       "implementation dividing 1/0 raises")),
            dict(id="E-PB5-2", title="a gap inside a baseline window: PD22 skip vs PD3 eligibility",
                 text=("HHHUSDT has one declared outage day (day 95) inside the trailing window.  PD22 says an instrument whose "
                       "signal window is incomplete is SKIPPED for that decision, not ineligible, and it stays in the benchmark "
                       "universe; PD3 says any gap makes an instrument ineligible at that decision with a reason code.  This "
                       "fixture takes the universe per decision as an INPUT (the PB2 ledger's output) and encodes the PD22 "
                       "reading; under the strict PD3 reading HHHUSDT would be absent from the universe and from the benchmark "
                       "membership, changing the benchmark's n (23/22 -> 22/21) and its two daily returns.  The target books are "
                       "unaffected either way (HHHUSDT never receives a weight)")),
            dict(id="E-PB5-3", title="two-term surds after a binding cap",
                 text=("after the instrument cap binds the book mixes a rational weight with radical weights sharing one "
                       "radicand, so the gross and the realized vol are two-term surds (P + Q*sqrt(R)) and the exact fraction / "
                       "single-radical encodings do not apply.  The fixture publishes a 25-digit decimal with the exact form in "
                       "the derivation.  A schema addition for two-term surds is the controller's call; nothing else is affected")),
            dict(id="E-PB5-4", title="the carry return denominator: 1.15E (PD16 v2) vs the deployed capital (D99 E-2)",
                 text=("PD16 v2/D84 fixes the committed capital at 1.15E and requires the carry's returns/Sharpe/drawdown/turnover "
                       "on it, identical across all four; the PB3 fixture's accepted reading (D99 E-2) reports the DEPLOYED capital "
                       "q*spot_ref + 1.3*q*perp_ref, which is smaller (here 114,829.15 vs 115,000.00). "
                       "This fixture publishes both and does not choose; the report must state one denominator and keep it consistent")),
            dict(id="E-PB5-5", title="'cumulative return': compounded product or arithmetic sum",
                 text=("[G p.16] says 'cumulative return' without a formula.  This world is designed so both readings give the same "
                       "sign (trend) and the same ranking (xsmom) in every decision fixtured here, and the fixture publishes both "
                       "per instrument; the oracle asserts the agreement.  A user preference for the arithmetic sum changes no "
                       "number in this fixture")),
            dict(id="E-PB5-6", title="the funding-sum reading of the carry condition",
                 text=("[G p.16]/PD19 say 'trailing seven-day realized funding sum' without saying whether the summand is the rate f "
                       "or the cash amount M*f.  The fixture publishes the rate sum as the primary reading and the mark-weighted sum "
                       "as a labelled alternative, and designs the world so the DECISION agrees under both (CD1 open, CD2 close, CD3 "
                       "no position).  The two readings differ numerically (e.g. CD2: -0.0008 vs -40.2404)")),
            dict(id="E-PB5-7", title="the quintile size when N is not a multiple of five",
                 text=("the 2026-10-11 re-derivation added WWWUSDT to the XD1/XD2 rankings, so the ranked count is 21 there "
                       "(not 20): floor(21/5) = 4 per leg, while ceil(21/5) = 5 would change the legs and the costs.  The fixture "
                       "therefore PINS the floor reading floor(0.2N) (the builder's frozen reading) rather than relying on the "
                       "three readings agreeing; XD3 keeps N = 15 where floor/ceil/round all give 3.  A real run with another N "
                       "must freeze the same rule")),
        ],
    )
    write_yaml("05_manifest_and_report.yaml", doc)
    return doc


def main():
    write_csvs()
    write_instruments()
    write_file00()
    tb = trend_book()
    sb = scaled_book(tb)
    tf = trend_final(tb, sb)
    write_file01(tb, sb, tf)
    write_file02()
    write_file03()
    write_file04()
    write_file05()
    print("PB5 fixtures written (exact Fractions):")
    print("  bars_daily.csv, hourly_fill_bars.csv, funding.csv, instruments.yaml")
    print("  00_inputs.yaml, 01_trend.yaml, 02_xsmom.yaml, 03_carry_condition.yaml,")
    print("  04_comparators.yaml, 05_manifest_and_report.yaml")
    print(f"  trend book: {len(tb['mem'])} members, {len(tf['capped_ids'])} capped, S = {tb['S']}")
    print(f"  sigma_daily = {tb['sigma_daily'][0]}*sqrt({tb['sigma_daily'][1]}), k = {sb['k_coeff']}*sqrt({sb['k_rad']})")
    print("  02: ranked 21 at XD1/XD2 (WWWUSDT value 0 included), 15 at XD3 (the min-4 suspension)")
    print("  03: CD1 +6/10000 (open), CD2 -8/10000 (close), CD3 exactly 0 (no position)")


if __name__ == "__main__":
    main()
