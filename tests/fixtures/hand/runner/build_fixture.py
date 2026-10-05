#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""Generator of the RUNNER hand fixtures (stdlib + PyYAML; imports no project code).

Writes bars.csv, 00_inputs.yaml, 01_counts_and_distributions.yaml, 02_wp8_gate.yaml, 03_momentum.yaml, 04_lowvol.yaml,
05_academic_returns.yaml, 06_prefix_vs_full.yaml.  It computes the expected values by brute force from the generated bars with
exact Fractions.  verify_oracle.py is the INDEPENDENT second derivation (it reads bars.csv and 00_inputs.yaml only and imports
nothing from this file); the two must agree on every number.  Run:  python3 build_fixture.py   (deterministic; no clock, no RNG).
"""
from __future__ import annotations

import datetime as dt
import math
import os
import sys
from decimal import Decimal, getcontext
from fractions import Fraction as F
from math import gcd

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))


# ----------------------------------------------------------------------------------------------------------------
# calendar from rules (asserted against the published closure lists)
# ----------------------------------------------------------------------------------------------------------------
def nth_weekday(y, m, wd, n):
    d = dt.date(y, m, 1)
    d += dt.timedelta(days=(wd - d.weekday()) % 7)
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
    if y >= 2022:
        hs.add(observed(dt.date(y, 6, 19)))
    hs.discard(None)
    return hs


PUBLISHED = {
    2023: ["2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29", "2023-06-19", "2023-07-04", "2023-09-04", "2023-11-23", "2023-12-25"],
    2024: ["2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25"],
}
HOL: set = set()
for _y in (2023, 2024):
    HOL |= rule_holidays(_y)
    assert sorted(h.isoformat() for h in HOL if h.year == _y) == PUBLISHED[_y], _y

SESS: list = []
_d = dt.date(2023, 1, 30)
while _d <= dt.date(2024, 5, 31):
    if _d.weekday() < 5 and _d not in HOL:
        SESS.append(_d)
    _d += dt.timedelta(days=1)
DATES = [s.isoformat() for s in SESS]
J = {s: i for i, s in enumerate(DATES)}
NSESS = len(SESS)
MK = [(s.year - 2023) * 12 + s.month for s in SESS]  # month index k: 2023-01 = 1 ... 2024-05 = 17
ME_J: dict = {}
for _j, _k in enumerate(MK):
    ME_J[_k] = _j
MONTH_LABEL = {k: f"{2023 + (k - 1) // 12}-{(k - 1) % 12 + 1:02d}" for k in range(1, 18)}
DECISIONS = ["2024-01-31", "2024-02-29", "2024-03-28", "2024-04-30"]
for _dd in DECISIONS:  # decision dates are month-end sessions
    assert ME_J[MK[J[_dd]]] == J[_dd]
DEC_LABEL = {"2024-01-31": "D1", "2024-02-29": "D2", "2024-03-28": "D3", "2024-04-30": "D4"}

MIN_DV = F(1_000_000)
FIVE = F(5)
HALF_CENT = F(5, 1000)
MIN_TOTAL, MIN_LEG = 100, 20
MAX_GAP = 5
MIN_VALID = 240
WINDOW = 252


def sess_on_or_after(iso: str) -> str:
    for d in DATES:
        if d >= iso:
            return d
    raise ValueError(iso)


# ----------------------------------------------------------------------------------------------------------------
# security specification
# ----------------------------------------------------------------------------------------------------------------
class Sec:
    def __init__(self, id, group, note, kind="OSC", c=1, P0=None, s=None, cents=None, vol=None, stype="ordinary_common", fin=None,
                 first=None, last=None, zero=None, absent=None, stale=None, div=None, split=None):
        self.id, self.group, self.note, self.kind = id, group, note, kind
        self.c, self.P0, self.s, self.cents = c, P0, s, cents
        self.vol = vol  # ('alt', v_even, v_odd) or ('split', ...)
        self.stype, self.fin = stype, fin
        self.first = first or DATES[0]
        self.last = last or DATES[-1]
        self.zero = dict(zero or {})  # date -> volume of a zero-OHLC row
        self.absent = set(absent or [])
        self.stale = set(stale or [])
        self.div = dict(div or {})  # date -> cents
        self.split = split  # dict(effective_date, factor, pre=(v_even, v_odd), post=(v_even, v_odd))


def S_LIST():
    return [-5, -4, -3, -2, -1, 1, 2, 3, 4, 5]


def core_params(n, used):
    s = S_LIST()[(n * 7) % 10]
    p0 = 110 + (n * 17) % 43
    while gcd(p0, abs(s)) != 1 or (s, p0) in used:
        p0 += 1
    used.add((s, p0))
    return s, p0


def core_vol(n):
    v0 = 80000 + 100 * (n % 13)
    return ("alt", v0, v0 + 1)


def ex_dates_monthly_15th():
    out = []
    for k in range(2, 18):
        y, m = 2023 + (k - 1) // 12, (k - 1) % 12 + 1
        out.append(sess_on_or_after(f"{y}-{m:02d}-15"))
    return out


# Parameters of the tie-clone groups are found by search_clones() (see report mode) and frozen here.
QT_PARAMS = (151, 1)
QU_PARAMS = (116, 3)
N_CORE = 70


def build_specs(qt=None, qu=None, n_core=N_CORE):
    qt = qt or QT_PARAMS
    qu = qu or QU_PARAMS
    used = {(5, 106), (5, 107), (-5, 107), (-5, 108), (1, 160), (2, 121), (-4, 113), (4, 115)}
    specs = []
    for n in range(1, n_core + 1):
        s, p0 = core_params(n, used)
        specs.append(Sec(f"K{n:03d}", "CORE", "plain OSC family, no events", P0=p0, s=s, vol=core_vol(n)))
    # bank and insurer: ordinary names flagged for the accounting recipes (W06)
    for idx, (sid, fin) in enumerate([("BANK", "bank"), ("INSU", "insurer")]):
        s, p0 = core_params(n_core + 1 + idx, used)
        specs.append(Sec(sid, "FINANCIAL_FLAG", f"{fin}: stays in U, N and every price screen; accounting recipes excluded", P0=p0, s=s,
                         vol=core_vol(n_core + 1 + idx), fin=fin))
    specs.append(Sec("ETF1", "BASE_TYPE_ETF", "declared etf: outside U (B1) at every date", P0=130, s=1, vol=core_vol(1), stype="etf"))
    # flat (constant close) names
    specs.append(Sec("FL01", "FLAT_ZERO_VOL", "constant 50.00: all 252 returns genuinely 0, vol exactly 0, momentum 0", kind="FLAT", cents=5000, vol=("alt", 60000, 60001)))
    specs.append(Sec("FL02", "FLAT_ZERO_VOL", "constant 80.00: exact tie with FL01 at vol 0 and signal 0", kind="FLAT", cents=8000, vol=("alt", 40000, 40001)))
    # tie clones: same (P0, s), different price scale c -> identical returns -> exact ties in both factors
    for i, c in enumerate([1, 2, 3, 4], start=1):
        specs.append(Sec(f"QT{i:02d}", "TIE_CLONES_QT", f"clone scale c={c} of OSC(P0={qt[0]}, s={qt[1]}): exact tie with the other QT names",
                         c=c, P0=qt[0], s=qt[1], vol=core_vol(7)))
    for i, c in enumerate([1, 2, 3], start=1):
        specs.append(Sec(f"QU{i:02d}", "TIE_CLONES_QU", f"clone scale c={c} of OSC(P0={qu[0]}, s={qu[1]}): exact tie with the other QU names",
                         c=c, P0=qu[0], s=qu[1], vol=core_vol(11)))
    # dividend payers
    div01 = {d: 100 for d in ["2023-03-09", "2023-06-08", "2023-09-14", "2023-12-14", "2024-03-14"]}
    div02 = {d: 250 for d in ["2023-05-11", "2023-11-09", "2024-02-08"]}
    div03 = {d: 50 for d in ex_dates_monthly_15th()}
    specs.append(Sec("DV01", "DIVIDEND", "quarterly dividend 1.00", P0=121, s=2, vol=core_vol(3), div=div01))
    specs.append(Sec("DV02", "DIVIDEND", "dividend 2.50 on 2023-05-11, 2023-11-09, 2024-02-08 (holding month of D1)", P0=113, s=-4, vol=core_vol(5), div=div02))
    specs.append(Sec("DV03", "DIVIDEND", "monthly dividend 0.50 (first session on or after the 15th)", P0=115, s=4, vol=core_vol(9), div=div03))
    # low-volatility validity boundary names (D64 stale = usable bar with Volume 0)
    six = ["2023-06-14", "2023-08-09", "2023-10-11", "2023-12-14", "2024-01-10", "2024-01-24"]
    specs.append(Sec("B240", "LV_BOUNDARY", "six isolated stale sessions: 12 invalid slots, exactly 240 valid, longest gap 2: eligible", P0=125, s=-2, vol=core_vol(2), stale=six))
    specs.append(Sec("B239", "LV_BOUNDARY", "B240 plus a stale (Volume 0) first bar 2023-01-30: 239 valid at D1 (excluded), 240 from D2 (eligible)", P0=127, s=3,
                     vol=core_vol(4), stale=six + ["2023-01-30"]))
    specs.append(Sec("G005", "LV_BOUNDARY", "four consecutive stale sessions 2023-09-12..15: 5 invalid slots, gap 5: eligible (equality allowed)", P0=129, s=2,
                     vol=core_vol(6), stale=["2023-09-12", "2023-09-13", "2023-09-14", "2023-09-15"]))
    specs.append(Sec("G006", "LV_BOUNDARY", "five consecutive stale sessions 2023-09-12..18: 6 invalid slots, gap 6: excluded MAX_GAP_EXCEEDED", P0=131, s=-3,
                     vol=core_vol(8), stale=["2023-09-12", "2023-09-13", "2023-09-14", "2023-09-15", "2023-09-18"]))
    specs.append(Sec("B2XX", "LV_BOUNDARY", "twelve consecutive stale sessions 2023-09-05..20: 13 invalid, 239 valid: BELOW_MIN_VALID_OBSERVATIONS and MAX_GAP_EXCEEDED", P0=133, s=1,
                     vol=core_vol(10),
                     stale=["2023-09-05", "2023-09-06", "2023-09-07", "2023-09-08", "2023-09-11", "2023-09-12", "2023-09-13", "2023-09-14", "2023-09-15", "2023-09-18", "2023-09-19", "2023-09-20"]))
    march = ["2024-03-05", "2024-03-06", "2024-03-07", "2024-03-08", "2024-03-11"]
    specs.append(Sec("X301", "LV_GAP_FROM_D3", "five consecutive stale sessions 2024-03-05..11: gap 6 inside the D3 and D4 windows only", P0=135, s=-1, vol=core_vol(12), stale=march))
    specs.append(Sec("X302", "LV_GAP_FROM_D3", "same stale run as X301", P0=137, s=2, vol=core_vol(13), stale=march))
    # dollar-volume boundary names (flat close 10.00)
    specs.append(Sec("VOLA", "WP8_DV_BOUNDARY", "median 999,995: fails dollar_volume_below_min (lower middle 999,990, upper middle 1,000,000)", kind="FLAT", cents=1000, vol=("alt", 99999, 100000)))
    specs.append(Sec("VOLB", "WP8_DV_BOUNDARY", "median exactly 1,000,000 = (x30 999,990 + x31 1,000,010)/2: passes (equality passes; neither middle value alone equals it)", kind="FLAT", cents=1000, vol=("alt", 99999, 100001)))
    specs.append(Sec("VOLC", "WP8_DV_BOUNDARY", "median 1,000,005: passes", kind="FLAT", cents=1000, vol=("alt", 100000, 100001)))
    # price boundary names (flat, high volume)
    specs.append(Sec("PX499", "WP8_PRICE", "raw close 4.99: band [4.985, 4.995] below 5: price_below_min", kind="FLAT", cents=499, vol=("alt", 300000, 300001)))
    specs.append(Sec("PX500", "WP8_PRICE", "raw close 5.00: band [4.995, 5.005] straddles 5: price_band_straddles_5usd (D58)", kind="FLAT", cents=500, vol=("alt", 300000, 300001)))
    specs.append(Sec("PX501", "WP8_PRICE", "raw close 5.01: band low 5.005 >= 5: passes", kind="FLAT", cents=501, vol=("alt", 300000, 300001)))
    # D41 later split names
    specs.append(Sec("SPL1", "WP8_SPLIT", "adjusted 4.00 at D1, 2-for-1 effective 2024-02-22 (15 sessions after D1): raw 8.00 -> eligible at D1; from D2 raw = 4.00 -> price_below_min",
                     c=1, P0=4, s=0, split=dict(effective_date="2024-02-22", factor=2, pre=(300002, 300006), post=(300001, 300003))))
    specs.append(Sec("SPL2", "WP8_SPLIT", "adjusted 6.00 at D1, 2-for-1 effective 2024-02-05 (3 sessions after D1, inside the 10-row uncertainty window): price_split_date_uncertain at D1; eligible from D2",
                     c=1, P0=6, s=0, split=dict(effective_date="2024-02-05", factor=2, pre=(200002, 200006), post=(200001, 200003))))
    # multiple failures
    specs.append(Sec("MF01", "WP8_MULTI_FAIL", "flat 4.00, volume ~20,000: price_below_min AND dollar_volume_below_min", kind="FLAT", cents=400, vol=("alt", 20000, 20001)))
    specs.append(Sec("MF02", "WP8_MULTI_FAIL", "flat 3.00 with a zero-OHLC row 2023-12-12: price_below_min AND dollar_volume_window_incomplete", kind="FLAT", cents=300, vol=("alt", 20000, 20001),
                     zero={"2023-12-12": 0}))
    # dollar-volume window incomplete
    specs.append(Sec("INC1", "WP8_DV_WINDOW", "zero-OHLC row (volume 0) on 2023-12-12: window incomplete at D1 and D2, complete from D3", P0=139, s=3, vol=core_vol(14), zero={"2023-12-12": 0}))
    specs.append(Sec("INC2", "WP8_DV_WINDOW", "no row on 2023-12-13: window incomplete at D1 and D2 (interior absent row, reason unknown), complete from D3", P0=141, s=-3,
                     vol=core_vol(15), absent=["2023-12-13"]))
    # halts and terminations
    specs.append(Sec("HLT1", "HOLDING_EVENT", "winner at D1; zero-OHLC (volume 0) 2024-02-27..03-01 covers the holding month-end; later quote exists: D68 stale mark; dividend 0.50 on 2024-02-15",
                     P0=106, s=5, vol=core_vol(16), zero={d: 0 for d in ["2024-02-27", "2024-02-28", "2024-02-29", "2024-03-01"]}, div={"2024-02-15": 50}))
    specs.append(Sec("HLT2", "HOLDING_EVENT", "winner at D3; zero-OHLC (volume 0) 2024-04-26..05-01 covers the holding month-end; later quote exists: D68 stale mark",
                     P0=107, s=5, vol=core_vol(17), zero={d: 0 for d in ["2024-04-26", "2024-04-29", "2024-04-30", "2024-05-01"]}))
    specs.append(Sec("HLT3", "HOLDING_EVENT", "low-volatility long leg at D2; zero-OHLC (volume 0) 2024-03-27, 03-28, 04-01 covers the holding month-end; later quote exists: D68 stale mark",
                     P0=160, s=1, vol=core_vol(18), zero={d: 0 for d in ["2024-03-27", "2024-03-28", "2024-04-01"]}))
    specs.append(Sec("HLTD", "BASE_NO_QUOTE", "zero-OHLC (volume 0) exactly on the D1 decision session: outside U at D1 (no_trade); month-end k=13 missing for momentum from D2 on",
                     P0=143, s=-1, vol=core_vol(19), zero={"2024-01-31": 0}))
    specs.append(Sec("TRM1", "HOLDING_EVENT", "loser / high volatility at D1; last row 2024-02-16, no later quote: D55 terminal event in the D1 holding month; outside U from D2 (terminated)",
                     P0=107, s=-5, vol=core_vol(20), last="2024-02-16"))
    specs.append(Sec("TRM2", "HOLDING_EVENT", "loser / high volatility at D4; last row 2024-05-17, no later quote: D55 terminal event in the D4 holding month",
                     P0=108, s=-5, vol=core_vol(21), last="2024-05-17"))
    # missing month-ends for momentum (P2 no carry-forward, P6 earliest missing month gives the reason)
    specs.append(Sec("MM01", "MOM_MISSING_MONTH", "k=1 (2023-01-31) zero-OHLC volume 0 -> no_trade; momentum-eligible from D2", P0=145, s=1, vol=core_vol(22), zero={"2023-01-31": 0}))
    specs.append(Sec("MM02", "MOM_MISSING_MONTH", "k=2 (2023-02-28) row absent -> unknown; momentum-eligible from D3", P0=147, s=-1, vol=core_vol(23), absent=["2023-02-28"]))
    specs.append(Sec("MM03", "MOM_MISSING_MONTH", "k=3 (2023-03-31) zero-OHLC with volume 5,000 -> unknown (zero_ohlc_with_positive_volume); momentum-eligible from D4", P0=149, s=2,
                     vol=core_vol(24), zero={"2023-03-31": 5000}))
    specs.append(Sec("MM04", "MOM_MISSING_MONTH", "k=4 (2023-04-28) zero-OHLC volume 0 and k=9 (2023-09-29) absent: earliest missing month k=4 decides: no_trade; excluded at every date", P0=151, s=-2,
                     vol=core_vol(25), zero={"2023-04-28": 0}, absent=["2023-09-29"]))
    # late-listed
    for i in (1, 2, 3):
        specs.append(Sec(f"PLS{i}", "LATE_LISTED", "first row 2023-10-02: passes WP8 at D1 (60 usable sessions), no momentum history (pre_listing) and a leading low-vol gap", P0=110 + 7 * i, s=(1 if i % 2 else -1),
                         vol=core_vol(26 + i), first="2023-10-02"))
    specs.append(Sec("LTE1", "LATE_LISTED", "first row 2024-01-02: dollar_volume_window_incomplete at D1 and D2 (leading absent rows pre_listing), passes WP8 from D3", P0=153, s=1, vol=core_vol(30), first="2024-01-02"))
    for i in (1, 2):
        specs.append(Sec(f"LTA{i}", "LATE_LISTED", "first row 2024-02-01 (after D1): outside U at D1 (pre_listing), never back-filled; incomplete at D2 and D3", P0=154 + i, s=(-1 if i % 2 else 1),
                         vol=core_vol(31 + i), first="2024-02-01"))
    for i in (1, 2, 3):
        specs.append(Sec(f"E4{i:02d}", "LATE_LISTED", "first row 2023-04-27: first month-end 2023-04-28 (k=4): enters momentum and low-vol at D4 only", P0=156 + i, s=(1 if i != 2 else -1),
                         vol=core_vol(33 + i), first="2023-04-27"))
    return specs


# ----------------------------------------------------------------------------------------------------------------
# bars from the family formulas
# ----------------------------------------------------------------------------------------------------------------
def osc_close_cents(sec, j):
    k = MK[j]
    x = sec.P0 + sec.s * k  # dollars
    nb = ME_J[k] - j
    return sec.c * x * (100 + (nb % 2))


def make_bars(specs):
    bars = {}
    for sp in specs:
        fj, lj = J[sp.first], J[sp.last]
        rows = {}
        prev_close = None
        for j in range(fj, lj + 1):
            d = DATES[j]
            if d in sp.absent:
                continue
            if d in sp.zero:
                rows[j] = [0, sp.zero[d], None]
                continue
            if sp.kind == "FLAT":
                cents = sp.cents
            else:
                cents = osc_close_cents(sp, j)
            if sp.vol is not None and sp.vol[0] == "alt":
                vol = sp.vol[1] if j % 2 == 0 else sp.vol[2]
            else:
                vol = None
            if sp.split:
                e = J[sp.split["effective_date"]]
                v = sp.split["pre"] if j < e else sp.split["post"]
                vol = v[0] if j % 2 == 0 else v[1]
            if d in sp.stale:
                vol = 0
                if prev_close is not None:
                    cents = prev_close
            div = sp.div.get(d)
            rows[j] = [cents, vol, div]
            prev_close = cents
        bars[sp.id] = rows
    return bars


def write_bars_csv(path, specs, bars):
    lines = ["id,session,close,volume,dividend"]
    for sp in sorted(specs, key=lambda s: s.id):
        for j in sorted(bars[sp.id]):
            c, v, dv = bars[sp.id][j]
            lines.append(f"{sp.id},{DATES[j]},{c // 100}.{c % 100:02d},{v},{'' if dv is None else f'{dv // 100}.{dv % 100:02d}'}")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")


# ----------------------------------------------------------------------------------------------------------------
# helpers on bars
# ----------------------------------------------------------------------------------------------------------------
def usable(bars, sid, j):
    r = bars[sid].get(j)
    return r is not None and r[0] > 0


def missing_info(bars, sid, j):
    """(reason_code, detail) of a session without a usable quote."""
    r = bars[sid].get(j)
    if r is not None:
        assert r[0] == 0
        if r[1] == 0:
            return "no_trade", "zero_ohlc_zero_volume"
        return "unknown", "zero_ohlc_with_positive_volume"
    js = sorted(bars[sid])
    if j < js[0]:
        return "pre_listing", "before_first_row"
    if j > js[-1]:
        return "terminated", None  # no detail string is specified for this reason (wp8_design 4.3: terminated, unverified)
    return "unknown", "row_absent_interior"


def price(bars, sid, j):
    return F(bars[sid][j][0], 100)


def div_dollars(bars, sid, j):
    r = bars[sid].get(j)
    if r is None or r[2] is None:
        return F(0)
    return F(r[2], 100)


# ----------------------------------------------------------------------------------------------------------------
# WP8 gate
# ----------------------------------------------------------------------------------------------------------------
def uncertainty_rows(n):
    r = 0
    p = 1
    while p < 1000:  # smallest r with n**r >= 1000 = ceil(ln(1/0.001)/ln n)
        p *= n
        r += 1
    return r


def wp8_at(specs, bars, d):
    jd = J[d]
    out = {}
    for sp in specs:
        rec = {"id": sp.id, "group": sp.group}
        if sp.stype != "ordinary_common":
            rec.update(in_U=False, base_reason="security_type_etf", base_data_reason=None, base_all_failing=["security_type_etf"])
            out[sp.id] = rec
            continue
        if not usable(bars, sp.id, jd):
            rc, det = missing_info(bars, sp.id, jd)
            rec.update(in_U=False, base_reason="no_quote_on_formation_session", base_data_reason={"reason_code": rc, "detail": det},
                       base_all_failing=["no_quote_on_formation_session"])
            out[sp.id] = rec
            continue
        rec.update(in_U=True, base_reason=None, base_data_reason=None, base_all_failing=[])
        # price screen
        close = price(bars, sp.id, jd)
        factor = 1
        uncertain = False
        applied = []
        if sp.split:
            e = J[sp.split["effective_date"]]
            if e > jd:
                factor = sp.split["factor"]
                applied.append(sp.split["effective_date"])
                if jd >= e - uncertainty_rows(sp.split["factor"]):
                    uncertain = True
        raw = close * factor
        band = HALF_CENT * factor
        lo, hi = raw - band, raw + band
        if uncertain:
            pstat, pcode = "uncertain", "price_split_date_uncertain"
        elif lo >= FIVE:
            pstat, pcode = "pass", None
        elif hi < FIVE:
            pstat, pcode = "fail", "price_below_min"
        else:
            pstat, pcode = "straddles", "price_band_straddles_5usd"
        rec["price"] = dict(close=close, factor=factor, raw=raw, band=band, lo=lo, hi=hi, status=pstat, code=pcode, applied_splits=applied)
        # dollar volume
        win = list(range(jd - 59, jd + 1))
        dvs, missing = [], []
        for j in win:
            if usable(bars, sp.id, j):
                dvs.append(price(bars, sp.id, j) * bars[sp.id][j][1])
            else:
                rc, det = missing_info(bars, sp.id, j)
                missing.append({"session": DATES[j], "reason_code": rc, "detail": det})
        dv = dict(n_usable=len(dvs), n_missing=len(missing), missing_sessions=missing)
        failing = []
        if pcode:
            failing.append(pcode)
        if len(dvs) < 60:
            dv["status"] = "unavailable"
            failing.append("dollar_volume_window_incomplete")
        else:
            s = sorted(dvs)
            x30, x31 = s[29], s[30]
            med = (x30 + x31) / 2
            dv.update(status="available", x30=x30, x31=x31, median=med, passes=med >= MIN_DV, n_zero_sessions=sum(1 for v in dvs if v == 0))
            if med < MIN_DV:
                failing.append("dollar_volume_below_min")
        rec["dv"] = dv
        rec["failing"] = failing
        rec["primary"] = failing[0] if failing else None
        rec["eligible"] = not failing
        out[sp.id] = rec
    return out


# ----------------------------------------------------------------------------------------------------------------
# momentum
# ----------------------------------------------------------------------------------------------------------------
def momentum_at(specs, bars, d, wp8):
    jd = J[d]
    f = MK[jd]
    res = {}
    for sp in specs:
        w = wp8[sp.id]
        if not w["in_U"] or not w["eligible"]:
            continue
        sid = sp.id
        months = list(range(f - 12, f))  # f-12 .. f-1: twelve month-ends
        missing = []
        for k in months:
            j = ME_J[k]
            if not usable(bars, sid, j):
                rc, det = missing_info(bars, sid, j)
                missing.append({"month": MONTH_LABEL[k], "session": DATES[j], "reason_code": rc, "detail": det})
        if missing:
            ret_months = list(range(f - 11, f))
            invalid = []
            miss_set = {m["month"] for m in missing}
            for k in ret_months:
                if MONTH_LABEL[k] in miss_set or MONTH_LABEL[k - 1] in miss_set:
                    invalid.append(MONTH_LABEL[k])
            res[sid] = dict(status="excluded", reason_code=missing[0]["reason_code"], detail="MISSING_RETURN_IN_WINDOW", missing_month_ends=missing,
                            invalid_return_months=invalid, valid_return_count=11 - len(invalid), reason_detail=missing[0]["detail"])
            continue
        closes = {k: price(bars, sid, ME_J[k]) for k in months}
        divs = {}
        rets = {}
        for k in range(f - 11, f):
            dsum = F(0)
            for j in range(ME_J[k - 1] + 1, ME_J[k] + 1):
                dsum += div_dollars(bars, sid, j)
            divs[k] = dsum
            rets[k] = (closes[k] + dsum) / closes[k - 1] - 1
        prod = F(1)
        for k in rets:
            prod *= 1 + rets[k]
        res[sid] = dict(status="selected", signal=prod - 1, closes=closes, divs=divs, rets=rets, months=months,
                        endpoints_ratio=closes[f - 1] / closes[f - 12] - 1)
    return res


def rank(signals):
    return sorted(signals.items(), key=lambda kv: (-kv[1], kv[0]))


# ----------------------------------------------------------------------------------------------------------------
# low volatility
# ----------------------------------------------------------------------------------------------------------------
def close_class(bars, sid, j):
    """('valid', None) / ('invalid', reason) for one close: stale = usable bar with Volume 0 (D64), missing = no usable quote."""
    r = bars[sid].get(j)
    if r is not None and r[0] > 0:
        if r[1] == 0:
            return "invalid", "no_trade"
        return "valid", None
    rc, _ = missing_info(bars, sid, j)
    return "invalid", rc


def lowvol_at(specs, bars, d, wp8):
    jd = J[d]
    res = {}
    for sp in specs:
        w = wp8[sp.id]
        if not w["in_U"] or not w["eligible"]:
            continue
        sid = sp.id
        slots = list(range(jd - WINDOW + 1, jd + 1))
        vals = []  # valid returns
        invalid = []  # (index within window, session, reason)
        for i, j in enumerate(slots):
            a, ra = close_class(bars, sid, j - 1)
            b, rb = close_class(bars, sid, j)
            if a == "valid" and b == "valid":
                vals.append((price(bars, sid, j) + div_dollars(bars, sid, j)) / price(bars, sid, j - 1) - 1)
            else:
                invalid.append((i, DATES[j], ra if a == "invalid" else rb))
        # gap runs
        runs = []
        for (i, ds, rc) in invalid:
            if runs and runs[-1][1] == i - 1:
                runs[-1][1] = i
                runs[-1][3] = DATES[slots[i]]
            else:
                runs.append([i, i, DATES[slots[i]], DATES[slots[i]]])
        gap_runs = [{"first_session": r[2], "last_session": r[3], "length": r[1] - r[0] + 1} for r in runs]
        longest = max((g["length"] for g in gap_runs), default=0)
        n = len(vals)
        details = []
        if n < MIN_VALID:
            details.append("BELOW_MIN_VALID_OBSERVATIONS")
        if longest > MAX_GAP:
            details.append("MAX_GAP_EXCEEDED")
        base = dict(n_valid=n, n_invalid=len(invalid), longest_gap=longest, gap_runs=gap_runs, invalid=invalid)
        if details:
            res[sid] = dict(status="excluded", reason_code=invalid[0][2], details=sorted(details), **base)
            continue
        s1 = sum(vals, F(0))
        s2 = sum((v * v for v in vals), F(0))
        mean = s1 / n
        ssd = s2 - s1 * s1 / n
        var = ssd / (n - 1)
        hist = {}
        for v in vals:
            hist[v] = hist.get(v, 0) + 1
        res[sid] = dict(status="eligible", reason_code=None, details=[], mean=mean, ssd=ssd, var=var, ann_var=252 * var, hist=hist, s1=s1, s2=s2, **base)
    return res


def legs_from(order, n):
    k = n // 5
    avail = (n >= MIN_TOTAL and k >= MIN_LEG)
    return k, avail


# ----------------------------------------------------------------------------------------------------------------
# holding-month returns
# ----------------------------------------------------------------------------------------------------------------
RECOVERY = [("1.0", F(1)), ("0.7", F(7, 10)), ("0.0", F(0))]


def holding_return(bars, sid, d):
    jd = J[d]
    kh = MK[jd] + 1
    je = ME_J[kh]
    p_start = price(bars, sid, jd)
    out = dict(id=sid, start_close=p_start, month=MONTH_LABEL[kh], month_end_session=DATES[je])
    if usable(bars, sid, je):
        dsum = sum((div_dollars(bars, sid, j) for j in range(jd + 1, je + 1)), F(0))
        p_end = price(bars, sid, je)
        out.update(kind="regular", end_close=p_end, dividends=dsum, r=(p_end + dsum) / p_start - 1)
        return out
    rc, det = missing_info(bars, sid, je)
    later = any(usable(bars, sid, j) for j in range(je + 1, NSESS))
    jl = max(j for j in range(jd, je + 1) if usable(bars, sid, j))
    dsum = sum((div_dollars(bars, sid, j) for j in range(jd + 1, jl + 1)), F(0))
    p_last = price(bars, sid, jl)
    out.update(last_valid_session=DATES[jl], last_valid_close=p_last, dividends=dsum, missing_reason_at_month_end=rc, missing_detail=det)
    if later:
        out.update(kind="stale_mark", r=(p_last + dsum) / p_start - 1)
    else:
        out.update(kind="terminal", scenarios={lab: (rho * p_last + dsum) / p_start - 1 for lab, rho in RECOVERY})
    return out


# ----------------------------------------------------------------------------------------------------------------
# formatting helpers
# ----------------------------------------------------------------------------------------------------------------
getcontext().prec = 80


def fstr(x: F) -> str:
    return str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}"


def dec_of(x: F, sig=15):
    n, dn = x.numerator, x.denominator
    den = dn
    for p in (2, 5):
        while den % p == 0:
            den //= p
    exact = den == 1
    d = Decimal(n) / Decimal(dn)
    if exact:
        s = format(d.normalize(), "f")
        return s, True
    q = d.quantize(Decimal(1).scaleb(d.adjusted() - sig + 1))
    return format(q, "f"), False


def num(x: F):
    d, ex = dec_of(F(x))
    return {"fraction": fstr(F(x)), "decimal": d, "decimal_is_exact": ex}


def money(x: F) -> str:
    # exact decimal string of a rational that is a multiple of 1/1000 or coarser (closes, bands)
    d = Decimal(x.numerator) / Decimal(x.denominator)
    return format(d.normalize(), "f")


def sqrt_dec(x: F, sig=25) -> str:
    d = (Decimal(x.numerator) / Decimal(x.denominator)).sqrt()
    if d == 0:
        return "0"
    q = d.quantize(Decimal(1).scaleb(d.adjusted() - sig + 1))
    return format(q, "f")


def sqrt_num(x: F, sign=1):
    r = math.isqrt(x.numerator), math.isqrt(x.denominator)
    if r[0] * r[0] == x.numerator and r[1] * r[1] == x.denominator:
        v = F(r[0], r[1]) * sign
        return num(v)
    dtext = sqrt_dec(x)
    return {"exact_square": fstr(x), "decimal": ("-" if sign < 0 else "") + dtext, "decimal_is_exact": False, "decimal_significant_digits": 25,
            **({"sign": "negative"} if sign < 0 else {})}


# ----------------------------------------------------------------------------------------------------------------
# per-date computation bundle
# ----------------------------------------------------------------------------------------------------------------
def factor_block(signals):
    n = len(signals)
    k = n // 5
    avail = n >= MIN_TOTAL and k >= MIN_LEG
    order = rank(signals)
    pos = {i: p + 1 for p, (i, _) in enumerate(order)}
    winners = [i for i, _ in order[:k]] if avail else None
    losers = [i for i, _ in order[n - k:]] if avail else None
    return dict(N=n, k=k, avail=avail, order=order, pos=pos, winners=winners, losers=losers)


def compute_all(specs, bars):
    R = {}
    for d in DECISIONS:
        w = wp8_at(specs, bars, d)
        m = momentum_at(specs, bars, d, w)
        l = lowvol_at(specs, bars, d, w)
        msig = {i: r["signal"] for i, r in m.items() if r["status"] == "selected"}
        lsig = {i: -r["var"] for i, r in l.items() if r["status"] == "eligible"}
        mb, lb = factor_block(msig), factor_block(lsig)
        hold = {}
        for fac, blk in (("momentum", mb), ("lowvol", lb)):
            if blk["avail"]:
                for i in blk["winners"] + blk["losers"]:
                    if i not in hold:
                        hold[i] = holding_return(bars, i, d)
        R[d] = dict(wp8=w, mom=m, lv=l, mb=mb, lb=lb, hold=hold)
    return R


def median_exact(vals):
    s = sorted(vals)
    n = len(s)
    if n % 2:
        return s[n // 2], None
    return (s[n // 2 - 1] + s[n // 2]) / 2, (s[n // 2 - 1], s[n // 2])


# ----------------------------------------------------------------------------------------------------------------
# YAML output
# ----------------------------------------------------------------------------------------------------------------
class Flow(dict):
    pass


class FlowList(list):
    pass


def _rep_flow(dumper, data):
    return dumper.represent_mapping("tag:yaml.org,2002:map", dict(data), flow_style=True)


def _rep_flowlist(dumper, data):
    return dumper.represent_sequence("tag:yaml.org,2002:seq", list(data), flow_style=True)


yaml.SafeDumper.add_representer(Flow, _rep_flow)
yaml.SafeDumper.add_representer(FlowList, _rep_flowlist)
yaml.SafeDumper.ignore_aliases = lambda self, data: True


def write_yaml(name, header, data):
    text = "".join("# " + ln + "\n" for ln in header.strip().splitlines())
    text += yaml.dump(data, Dumper=yaml.SafeDumper, sort_keys=False, width=10 ** 7, allow_unicode=True, default_flow_style=False)
    with open(os.path.join(HERE, name), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


COMMON_HEADER = """Runner end-to-end hand fixture (real-data factor runner, synthetic securities on the REAL NYSE calendar).
Independent oracle: written by the fixture author from [G] and specs/ only (no src/). Fictional securities, synthetic prices.
Do not edit values by hand: a fixture changes only through a documented re-derivation. Schema and the UNRESOLVED list: tests/fixtures/hand/runner/SCHEMA.md.
Every computed number is {fraction, decimal, decimal_is_exact} (square roots: {exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25}); compare on the exact fraction / exact square.
Generated by build_fixture.py; re-derived independently by verify_oracle.py."""


def money_s(x: F) -> str:
    return money(F(x))


def hist_str(hist):
    parts = []
    for v in sorted(hist):
        parts.append(f"({fstr(v)})x{hist[v]}")
    return ", ".join(parts)


def sci(x: F, sig=18):
    d = Decimal(x.numerator) / Decimal(x.denominator)
    if d == 0:
        return "0"
    return format(d.quantize(Decimal(1).scaleb(d.adjusted() - sig + 1)), "f")


# ----------------------------------------------------------------------------------------------------------------
# emitters
# ----------------------------------------------------------------------------------------------------------------
def ids_of(items):
    return FlowList(items)


def split_events_expected(specs):
    out = []
    for sp in specs:
        if sp.split:
            e = J[sp.split["effective_date"]]
            n = sp.split["factor"]
            r = uncertainty_rows(n)
            out.append(Flow(
                id=sp.id, effective_date=sp.split["effective_date"], factor=n, status="accepted", kind="forward_split", date_uncertainty_rows=r,
                uncertain_from_date=DATES[e - r],
                derivation=(f"pre-split adjusted volumes are 2 x odd ({sp.split['pre'][0]}, {sp.split['pre'][1]}; gcd 2); the first post-split row {sp.split['effective_date']} has odd volumes "
                            f"({sp.split['post'][0]}, {sp.split['post'][1]}; gcd 1) so the divisibility by 2 breaks there; uncertainty rows = smallest r with {n}^r >= 1000 = {r} "
                            f"(= ceil(ln(1/0.001)/ln {n})); uncertain_from = the session {r} rows before the effective date = {DATES[e - r]}; post rows through 2024-05-31 = {NSESS - e} >= 60")))
    return out


def emit_inputs(specs, bars):
    secs = []
    for sp in sorted(specs, key=lambda s: s.id):
        fam = ({"kind": "OSC", "c": sp.c, "P0": sp.P0, "s": sp.s} if sp.kind == "OSC" else {"kind": "FLAT", "close": f"{sp.cents // 100}.{sp.cents % 100:02d}"})
        if sp.split:
            vol = Flow(kind="split", effective_date=sp.split["effective_date"], pre_even_j=sp.split["pre"][0], pre_odd_j=sp.split["pre"][1],
                       post_even_j=sp.split["post"][0], post_odd_j=sp.split["post"][1])
        else:
            vol = Flow(kind="alt", even_j=sp.vol[1], odd_j=sp.vol[2])
        secs.append(Flow(
            id=sp.id, group=sp.group, security_type=sp.stype, financial_class=sp.fin, family=Flow(fam), volume=vol, first_row=sp.first, last_row=sp.last,
            zero_ohlc_rows=Flow(sp.zero), absent_rows=FlowList(sorted(sp.absent)), stale_sessions=FlowList(sorted(sp.stale)),
            dividends=Flow({d: f"{c // 100}.{c % 100:02d}" for d, c in sp.div.items()}), note=sp.note))
    month_ends = {MONTH_LABEL[k]: DATES[ME_J[k]] for k in range(1, 18)}
    dec = []
    for d in DECISIONS:
        jd = J[d]
        f = MK[jd]
        dec.append(Flow(id=DEC_LABEL[d], decision_date=d, formation_month=MONTH_LABEL[f], holding_month=MONTH_LABEL[f + 1], holding_month_end_session=DATES[ME_J[f + 1]],
                        next_session=DATES[jd + 1], index_j=jd, dv_window_first_session=DATES[jd - 59], lowvol_anchor_session=DATES[jd - 252],
                        lowvol_first_return_session=DATES[jd - 251], momentum_required_month_ends=f"{MONTH_LABEL[f - 12]}..{MONTH_LABEL[f - 1]} (k={f - 12}..{f - 1})",
                        momentum_return_months=f"{MONTH_LABEL[f - 11]}..{MONTH_LABEL[f - 1]} (k={f - 11}..{f - 1}, eleven returns)", skipped_month=MONTH_LABEL[f]))
    data = {
        "schema_version": 1,
        "fixture": "runner/00_inputs",
        "guide_refs": ["G p.7", "G p.8", "G p.9", "G p.10", "G p.12", "G p.27"],
        "conventions_used": ["specs/wp8_conventions.md W01-W15", "specs/wp9_conventions.md M01-M10, P1, P2, P6, P7, P9", "specs/wp10_conventions.md L01-L11",
                             "D31-D33, D37, D38, D41, D45, D47, D48, D53-D56, D58-D59, D61, D63-D65, D68, D70, D75"],
        "calibration_values_used": Flow(
            max_gap_sessions=5, min_valid_observations=240, window_return_slots=252, closes_required=253, annualisation_sessions=252, price_minimum_usd="5", band_half_width_usd_per_unit_factor="0.005",
            dollar_volume_minimum_usd=1000000, dollar_volume_window_sessions=60, dollar_volume_required_usable_sessions=60, min_total_names=100, min_names_per_leg=20, leg_rule="floor(0.2 * N)",
            recovery_fractions=FlowList(["1.0", "0.7", "0.0"]), date_uncertainty_alpha="0.001", source="specs/calibration_spec.yaml (FROZEN_v1, D66); every value is a frozen entry of that file"),
        "calendar": {
            "rule": "NYSE full-day closures regenerated from rules (nth weekday, Easter, Saturday to Friday and Sunday to Monday observance) and asserted equal to the published lists",
            "holidays_2023": FlowList(PUBLISHED[2023]), "holidays_2024": FlowList(PUBLISHED[2024]),
            "early_closes_in_range": FlowList(["2023-07-03", "2023-11-24"]), "early_close_note": "early-close sessions are ordinary completed sessions",
            "first_session": DATES[0], "last_session": DATES[-1], "session_count": NSESS,
            "session_index_rule": "index j = 0 is 2023-01-30; j increases by one per session; the parity of j drives the volume pattern of every security",
            "month_index_rule": "k = 1 is 2023-01 ... k = 17 is 2024-05; the month-end of month k is the last session of that calendar month",
            "month_end_sessions": Flow(month_ends),
            "good_friday_month_end": "2024-03-28 (Good Friday 2024-03-29 is closed)",
            "decision_dates": dec,
            "sessions": FlowList(DATES),
        },
        "bars_file": {
            "path": "bars.csv", "columns": ["id", "session", "close", "volume", "dividend"],
            "rules": ["one row per security and session on which the security has a row; a session without a row has NO row (absent)",
                      "close: split-adjusted close in dollars with two decimals (a decimal STRING; load with Fraction/Decimal, never float); Open = High = Low = Close for a usable row",
                      "a zero-OHLC row has Open = High = Low = Close = 0.00 and the stated volume (a MISSING quote, never a price)",
                      "volume: integer shares on the adjusted basis; a USABLE row with volume 0 is a stale bar (D64)",
                      "dividend: cash dividend per share in dollars, split-adjusted, on the ex-date session; empty = no dividend event (null, not zero)"],
            "row_count": sum(len(v) for v in bars.values()),
        },
        "families": {
            "OSC": ("close_cents(j) = c * x_k * (100 + b_j) with k = month index of session j, x_k = P0 + s * k (integer dollars), b_j = (me(k) - j) mod 2 where me(k) is the session index of the "
                    "last session of month k (b = 0 on the month-end session itself); so the close alternates 100 / 101 (in units of c * x_k cents) counting backwards from the month-end, and the "
                    "month-end close is exactly c * x_k dollars. Within-month daily returns are only +1/100 and -1/101; a month boundary return is x_(k+1) (100 + b_first) / (100 x_k) - 1."),
            "FLAT": "close_cents(j) = constant for every session",
            "volume_alt": "volume(j) = even_j if j is even else odd_j (consecutive rows differ so no 60-row window has a common divisor above 1: no false split signature)",
            "stale_session": "close := the previous session's close (carried) and volume := 0 (a usable bar with Volume 0)",
            "zero_ohlc_session": "close := 0.00 and volume := the stated volume (a missing quote)",
        },
        "securities": secs,
        "split_events_expected": split_events_expected(specs),
        "security_count": len(specs),
    }
    write_yaml("00_inputs.yaml", COMMON_HEADER + "\nFile 00: inputs (parameters, calendar, securities and the family formulas that generate bars.csv).", data)


def fmt_close(c):
    return f"{c // 100}.{c % 100:02d}"


def wp8_derivation(sp, w, d, jd):
    if not w["in_U"]:
        if w["base_reason"] == "security_type_etf":
            return "declared security_type etf: fails B1 (security_type_etf); outside U; not counted in fraction_excluded (D59)"
        r = w["base_data_reason"]
        why = r["detail"] if r["detail"] else "no row on the decision session after the security's last row"
        return (f"no usable quote on the decision session {d} ({why}): fails B3 -> no_quote_on_formation_session with data-level reason {r['reason_code']}; outside U; "
                f"not counted in fraction_excluded (D59)")
    p, v = w["price"], w["dv"]
    parts = [f"close_d = {money_s(p['close'])}; "]
    if p["applied_splits"]:
        parts.append(f"accepted split effective {p['applied_splits'][0]} is after d: F = {p['factor']}; ")
    else:
        parts.append("no accepted split after d: F = 1; ")
    parts.append(f"raw = {money_s(p['close'])} x {p['factor']} = {money_s(p['raw'])}; band = 0.005 x {p['factor']} = {money_s(p['band'])}; [low, high] = [{money_s(p['lo'])}, {money_s(p['hi'])}]: "
                 f"{p['status']}" + (f" ({p['code']})" if p["code"] else "") + ". ")
    if v["status"] == "unavailable":
        parts.append(f"window {DATES[jd - 59]}..{d}: {v['n_usable']} of 60 usable, {v['n_missing']} missing -> unavailable (dollar_volume_window_incomplete); median not evaluated.")
    else:
        parts.append(f"window {DATES[jd - 59]}..{d}: 60 of 60 usable ({v['n_zero_sessions']} sessions with genuine dollar volume 0); x30 = {money_s(v['x30'])}, x31 = {money_s(v['x31'])}, "
                     f"median = (x30 + x31)/2 = {money_s(v['median'])} {'>=' if v['passes'] else '<'} 1,000,000: {'pass' if v['passes'] else 'dollar_volume_below_min'}.")
    return "".join(parts)


def emit_wp8(specs, bars, R):
    by_id = {sp.id: sp for sp in specs}
    months = []
    for d in DECISIONS:
        jd = J[d]
        w = R[d]["wp8"]
        recs = []
        for sp in sorted(specs, key=lambda s: s.id):
            r = w[sp.id]
            rec = {"id": sp.id, "in_U": r["in_U"], "base_exclusion": r["base_reason"], "base_data_reason": (Flow(r["base_data_reason"]) if r["base_data_reason"] else None)}
            if r["in_U"]:
                p, v = r["price"], r["dv"]
                rec["price"] = Flow(close=money_s(p["close"]), cumulative_factor=p["factor"], raw_close=num(p["raw"]), band=num(p["band"]), band_low=num(p["lo"]), band_high=num(p["hi"]),
                                    status=p["status"], code=p["code"], applied_splits=FlowList(p["applied_splits"]))
                dv = Flow(status=v["status"], n_usable=v["n_usable"], n_missing=v["n_missing"])
                if v["status"] == "available":
                    dv.update(x30=num(v["x30"]), x31=num(v["x31"]), median=num(v["median"]), passes=v["passes"], n_zero_volume_sessions=v["n_zero_sessions"])
                else:
                    dv.update(missing_sessions=[Flow(m) for m in v["missing_sessions"]])
                rec["dollar_volume"] = dv
                rec["failing_reasons"] = FlowList(r["failing"])
                rec["primary_reason"] = r["primary"]
                rec["eligible"] = r["eligible"]
            else:
                rec["all_failing_base_conditions"] = FlowList(r["base_all_failing"])
                rec["eligible"] = False
            rec["derivation"] = wp8_derivation(sp, r, d, jd)
            recs.append(Flow(rec))
        U = [i for i in sorted(w) if w[i]["in_U"]]
        pre = {i: Flow(primary_reason=w[i]["primary"], failing_reasons=FlowList(w[i]["failing"])) for i in U if not w[i]["eligible"]}
        months.append({
            "id": DEC_LABEL[d], "decision_date": d,
            "gate": {"decision_date": d, "universe_ids": ids_of(U), "pre_exclusions": pre,
                     "note": "this is the typed Wp8Gate the runner must hand to the factor code: U = universe_ids, pre_exclusions = screen failures (counted in U, never ranked); base exclusions are outside U and are not injected"},
            "post_screen_eligible_ids": ids_of([i for i in U if w[i]["eligible"]]),
            "records": recs,
        })
    data = {"schema_version": 1, "fixture": "runner/02_wp8_gate", "guide_refs": ["G p.8", "G p.9"],
            "conventions_used": ["W01-W15", "D41", "D45", "D47", "D48", "D53", "D54", "D58", "D59", "D65", "D70"], "months": months}
    write_yaml("02_wp8_gate.yaml", COMMON_HEADER + "\nFile 02: the WP8 universe and screens per decision date (gate inputs and per-security records).", data)


def leg_label(blk, i):
    if not blk["avail"]:
        return None
    p = blk["pos"][i]
    if p <= blk["k"]:
        return "winner"
    if p > blk["N"] - blk["k"]:
        return "loser"
    return "middle"


def tie_groups(order, key_fn):
    groups = []
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and key_fn(order[j + 1][1]) == key_fn(order[i][1]):
            j += 1
        if j > i:
            groups.append((i + 1, j + 1, [order[t][0] for t in range(i, j + 1)], order[i][1]))
        i = j + 1
    return groups


def weights_block(blk):
    k = blk["k"]
    return {"economic_factor_spread": Flow(winner_weight=num(F(1, k)), loser_weight=num(F(-1, k)), gross_exposure=num(F(2)), net_exposure=num(F(0))),
            "funded_research_portfolio": Flow(winner_weight=num(F(1, 2 * k)), loser_weight=num(F(-1, 2 * k)), gross_exposure=num(F(1)), net_exposure=num(F(0))),
            "derivation": f"k = {k}: economic +-1/k = +-1/{k} (gross 2k x 1/k = 2); funded +-1/(2k) = +-1/{2 * k} (gross 2k x 1/(2k) = 1)"}


def unavailable_block(blk):
    n, k = blk["N"], blk["k"]
    details = []
    if k < MIN_LEG:
        details.append("BELOW_MIN_LEG_NAMES")
    if n < MIN_TOTAL:
        details.append("BELOW_MIN_TOTAL_NAMES")
    return details


def mom_derivation(r, f):
    ks = list(range(f - 11, f))
    facs = [(r["closes"][k] + r["divs"][k]) / r["closes"][k - 1] for k in ks]
    closes = ", ".join(money_s(r["closes"][k]) for k in range(f - 12, f))
    divs = {MONTH_LABEL[k]: money_s(r["divs"][k]) for k in ks if r["divs"][k] != 0}
    s = (f"month-end closes k={f - 12}..{f - 1} ({MONTH_LABEL[f - 12]}..{MONTH_LABEL[f - 1]}) = [{closes}]; dividends summed by month (P1): {divs if divs else 'none'}; "
         f"(1+r_k) = (P_k + D_k)/P_(k-1) for k={f - 11}..{f - 1}: [{', '.join(fstr(x) for x in facs)}]; ")
    if not divs:
        s += f"no dividends so the product telescopes to P_{f - 1}/P_{f - 12} = {money_s(r['closes'][f - 1])}/{money_s(r['closes'][f - 12])} = {fstr(r['closes'][f - 1] / r['closes'][f - 12])}; signal = that - 1 = {fstr(r['signal'])}"
    else:
        prod = F(1)
        for x in facs:
            prod *= x
        s += f"product of the eleven factors = {fstr(prod)}; signal = product - 1 = {fstr(r['signal'])}"
    return s


def emit_momentum(specs, bars, R):
    months = []
    for d in DECISIONS:
        jd = J[d]
        f = MK[jd]
        m, blk = R[d]["mom"], R[d]["mb"]
        rows = []
        for sid in sorted(m):
            r = m[sid]
            if r["status"] != "selected":
                continue
            rows.append(Flow(pos=(blk["pos"][sid] if blk["avail"] else None), id=sid, signal=num(r["signal"]), leg=leg_label(blk, sid),
                             tr_identity_endpoint_ratio=(num(r["endpoints_ratio"]) if all(v == 0 for v in r["divs"].values()) else None),
                             derivation=mom_derivation(r, f)))
        if blk["avail"]:
            rows.sort(key=lambda x: x["pos"])
        excl = []
        for sid in sorted(m):
            r = m[sid]
            if r["status"] == "excluded":
                excl.append(Flow(id=sid, status="excluded", reason_code=r["reason_code"], detail=r["detail"], reason_detail=r["reason_detail"],
                                 missing_month_ends=[Flow(x) for x in r["missing_month_ends"]], invalid_return_months=FlowList(r["invalid_return_months"]),
                                 valid_return_count=r["valid_return_count"],
                                 derivation=(f"required month-ends k={f - 12}..{f - 1}: missing {[x['month'] for x in r['missing_month_ends']]}; earliest missing {r['missing_month_ends'][0]['month']} "
                                             f"gives reason {r['reason_code']} (P6); each missing month-end invalidates its own return and the next, valid returns = 11 - {len(r['invalid_return_months'])} = {r['valid_return_count']} < 11: excluded, "
                                             f"no signal, never zero (D31)")))
        tg = []
        for (a, b, ids, key) in tie_groups(blk["order"], lambda v: v):
            tg.append(Flow(positions=f"{a}..{b}", ids=FlowList(ids), signal=num(key),
                           straddles_winner_boundary=bool(blk["avail"] and a <= blk["k"] < b),
                           straddles_loser_boundary=bool(blk["avail"] and a <= blk["N"] - blk["k"] < b),
                           derivation=f"exactly equal signals; order by id ascending (D33); positions {a}..{b}"))
        entry = {
            "id": DEC_LABEL[d], "decision_date": d, "formation_month": MONTH_LABEL[f], "holding_month": MONTH_LABEL[f + 1],
            "eligible_count": blk["N"], "leg_size_floor_0_2_N": blk["k"],
            "rebalance": Flow(status="available" if blk["avail"] else "unavailable", reason_code=None if blk["avail"] else "unknown",
                              details=FlowList([] if blk["avail"] else unavailable_block(blk))),
            "rebalance_derivation": (f"N = {blk['N']}, k = floor(0.2 N) = {blk['k']}; available iff N >= 100 and k >= 20: " + ("yes" if blk["avail"] else
                                     f"no (details {unavailable_block(blk)}); no legs, no weights, no targets; the academic month is MISSING (D63)")),
            "signals": rows,
            "excluded": excl,
            "tie_groups": tg,
        }
        if blk["avail"]:
            entry["winners"] = ids_of(blk["winners"])
            entry["losers"] = ids_of(blk["losers"])
            entry["middle_count"] = blk["N"] - 2 * blk["k"]
            entry["weights"] = weights_block(blk)
        months.append(entry)
    data = {"schema_version": 1, "fixture": "runner/03_momentum", "guide_refs": ["G p.8", "G p.9", "G p.10"],
            "conventions_used": ["M01-M10", "P1", "P2", "P3 (D31)", "P4 (D32)", "P5 (D33)", "P6", "P7", "D53", "D54", "D59 U10", "D75"],
            "note": "signals/ranking cover only names that are in U and pass every WP8 screen (screen failures are pre-exclusions and are never read); `pos` and `leg` are null when the rebalance is unavailable (no ranking is published, P7)",
            "months": months}
    write_yaml("03_momentum.yaml", COMMON_HEADER + "\nFile 03: momentum formation (D31-D33, D53, D54) per decision date.", data)


def lv_derivation(r):
    gaps = [f"{g['first_session']}..{g['last_session']} ({g['length']})" for g in r["gap_runs"]]
    inv = f"{r['n_invalid']} invalid slots (gap runs: {gaps if gaps else 'none'})"
    if r["status"] == "excluded":
        tests = []
        if r["n_valid"] < MIN_VALID:
            tests.append(f"n_valid = 252 - {r['n_invalid']} = {r['n_valid']} < 240")
        if r["longest_gap"] > MAX_GAP:
            tests.append(f"longest gap {r['longest_gap']} > 5")
        return (f"{inv}; n_valid = 252 - {r['n_invalid']} = {r['n_valid']}; tests: {'; '.join(tests)} -> excluded; reason_code = reason of the earliest invalid slot ({r['reason_code']}, P-L7); no vol, never zero")
    return (f"n_valid = 252 - {r['n_invalid']} = {r['n_valid']} (>= 240); {inv}, longest gap {r['longest_gap']} <= 5; valid daily total returns r = (P_s + D_s)/P_(s-1) - 1 as value x count: "
            f"{hist_str(r['hist'])}; S1 = sum r = {sci(r['s1'])}; S2 = sum r^2 = {sci(r['s2'])}; mean = S1/n = {sci(r['mean'])}; SSD = S2 - S1^2/n = {sci(r['ssd'])}; "
            f"variance = SSD/(n-1) = {sci(r['var'])}; annualised variance = 252 x variance = {sci(r['ann_var'])}; vol = sqrt(annualised variance); signal = -vol (ranking key: exact -variance)")


def emit_lowvol(specs, bars, R):
    months = []
    for d in DECISIONS:
        jd = J[d]
        f = MK[jd]
        l, blk = R[d]["lv"], R[d]["lb"]
        rows = []
        for sid in sorted(l):
            r = l[sid]
            if r["status"] != "eligible":
                continue
            rows.append(Flow(pos=(blk["pos"][sid] if blk["avail"] else None), id=sid, variance_sample=num(r["var"]), annualised_variance=num(r["ann_var"]),
                             vol=sqrt_num(r["ann_var"]), signal_negative_vol=sqrt_num(r["ann_var"], -1), n_valid=r["n_valid"], n_invalid=r["n_invalid"], longest_gap=r["longest_gap"],
                             leg=leg_label(blk, sid), derivation=lv_derivation(r)))
        if blk["avail"]:
            rows.sort(key=lambda x: x["pos"])
        excl = []
        for sid in sorted(l):
            r = l[sid]
            if r["status"] == "excluded":
                excl.append(Flow(id=sid, status="excluded", reason_code=r["reason_code"], details=FlowList(r["details"]), n_valid=r["n_valid"], n_invalid=r["n_invalid"],
                                 longest_gap=r["longest_gap"], gap_runs=[Flow(g) for g in r["gap_runs"]], derivation=lv_derivation(r)))
        tg = []
        for (a, b, ids, key) in tie_groups(blk["order"], lambda v: v):
            tg.append(Flow(positions=f"{a}..{b}", ids=FlowList(ids), annualised_variance=num(-key * 252),
                           straddles_long_boundary=bool(blk["avail"] and a <= blk["k"] < b), straddles_short_boundary=bool(blk["avail"] and a <= blk["N"] - blk["k"] < b),
                           derivation=f"exactly equal exact variances (equal return multisets); order by id ascending (D33, D61 P-L11); positions {a}..{b}"))
        entry = {
            "id": DEC_LABEL[d], "decision_date": d, "formation_month": MONTH_LABEL[f], "holding_month": MONTH_LABEL[f + 1],
            "window": Flow(anchor_session=DATES[jd - 252], first_return_session=DATES[jd - 251], last_return_session=d, return_slots=252, closes_required=253),
            "max_gap_sessions": 5, "eligible_count": blk["N"], "leg_size_floor_0_2_N": blk["k"],
            "rebalance": Flow(status="available" if blk["avail"] else "unavailable", reason_code=None if blk["avail"] else "unknown",
                              details=FlowList([] if blk["avail"] else unavailable_block(blk))),
            "rebalance_derivation": (f"N = {blk['N']}, k = floor(0.2 N) = {blk['k']}; available iff N >= 100 and k >= 20: " + ("yes" if blk["avail"] else
                                     f"no (details {unavailable_block(blk)}); no legs, no weights, no targets; the academic month is MISSING (D63)")),
            "signals": rows,
            "excluded": excl,
            "tie_groups": tg,
            "ranking_note": "position = vol ascending (signal -vol descending), ties by id ascending; long leg = positions 1..k (lowest vol), short leg = the last k positions",
        }
        if blk["avail"]:
            entry["winners_long_low_vol"] = ids_of(blk["winners"])
            entry["losers_short_high_vol"] = ids_of(blk["losers"])
            entry["middle_count"] = blk["N"] - 2 * blk["k"]
            entry["weights"] = weights_block(blk)
        months.append(entry)
    data = {"schema_version": 1, "fixture": "runner/04_lowvol", "guide_refs": ["G p.8", "G p.9", "G p.10"],
            "conventions_used": ["L01-L11", "P-L1..P-L11 (D61)", "D32", "D33", "D37 (max_gap_sessions = 5)", "D38", "D53", "D54", "D59 U10", "D64", "D75"],
            "note": "vol is reported as {exact_square, decimal 25 significant digits}; ranking uses the exact variance (D61 P-L11). `pos` and `leg` are null when the rebalance is unavailable.",
            "months": months}
    write_yaml("04_lowvol.yaml", COMMON_HEADER + "\nFile 04: low-volatility formation (D37, D38, D61, D64) per decision date.", data)


def member_record(h, d, leg):
    sid = h["id"]
    base = dict(id=sid, leg=leg, kind=h["kind"], start_close=money_s(h["start_close"]))
    if h["kind"] == "regular":
        base.update(end_close=money_s(h["end_close"]), dividends=money_s(h["dividends"]), r=num(h["r"]),
                    derivation=(f"P_start = {money_s(h['start_close'])} (close of {d}); P_end = {money_s(h['end_close'])} (close of {h['month_end_session']}); dividends ex-dated in ({d}, {h['month_end_session']}] = "
                                f"{money_s(h['dividends'])}; r = (P_end + D)/P_start - 1 = ({money_s(h['end_close'])} + {money_s(h['dividends'])})/{money_s(h['start_close'])} - 1 = {fstr(h['r'])}"))
    elif h["kind"] == "stale_mark":
        base.update(last_valid_session=h["last_valid_session"], last_valid_close=money_s(h["last_valid_close"]), dividends_before=money_s(h["dividends"]),
                    missing_reason_at_month_end=h["missing_reason_at_month_end"], stale=True, r=num(h["r"]),
                    derivation=(f"no usable close on the holding month-end {h['month_end_session']} ({h['missing_detail'] or 'no row'}, reason {h['missing_reason_at_month_end']}); a later usable quote exists, so this is a halt / vendor gap, "
                                f"not a terminal event (D68): marked at the last valid close {money_s(h['last_valid_close'])} on {h['last_valid_session']}, flagged stale; dividends ex-dated in ({d}, {h['last_valid_session']}] = "
                                f"{money_s(h['dividends'])}; r = (P_last + D)/P_start - 1 = ({money_s(h['last_valid_close'])} + {money_s(h['dividends'])})/{money_s(h['start_close'])} - 1 = {fstr(h['r'])}"))
    else:
        sc = [Flow(recovery_fraction=k, recovery_fraction_exact=fstr(dict(RECOVERY)[k]), r=num(v)) for k, v in h["scenarios"].items()]
        base.update(last_valid_session=h["last_valid_session"], last_valid_close=money_s(h["last_valid_close"]), dividends_before_termination=money_s(h["dividends"]),
                    missing_reason_at_month_end=h["missing_reason_at_month_end"], scenarios=sc,
                    derivation=(f"no usable close on the holding month-end {h['month_end_session']} ({h['missing_detail'] or 'no row after the last row'}, reason {h['missing_reason_at_month_end']}) and NO later quote: terminal event (D55); proceeds cannot be reconstructed: three recovery "
                                f"scenarios as fractions of the last valid close {money_s(h['last_valid_close'])} ({h['last_valid_session']}); dividends before termination {money_s(h['dividends'])}; "
                                f"r(rho) = (rho x {money_s(h['last_valid_close'])} + {money_s(h['dividends'])})/{money_s(h['start_close'])} - 1 for rho = 1.0, 0.7, 0.0: "
                                f"{', '.join(fstr(v) for v in h['scenarios'].values())}"))
    return Flow(base)


def emit_academic(specs, bars, R):
    series = []
    for d in DECISIONS:
        jd = J[d]
        f = MK[jd]
        for fac, key in (("momentum", "mb"), ("lowvol", "lb")):
            blk = R[d][key]
            ent = {"factor": fac, "decision_date": d, "formation_month": MONTH_LABEL[f], "holding_month": MONTH_LABEL[f + 1], "path": "ACADEMIC_CLOSE_TO_CLOSE_GROSS"}
            if not blk["avail"]:
                ent.update(status="MISSING", reason_code="unknown", details=FlowList(unavailable_block(blk)), economic_factor_spread=None, funded_research_portfolio=None,
                           derivation=(f"{fac} eligible count N = {blk['N']} (k = {blk['k']}) fails the 100 / 20 rule: the rebalance is unavailable, so the factor return of {MONTH_LABEL[f + 1]} is MISSING "
                                       f"(never zero, never carried forward; comparisons skip it; D63)"))
                series.append(ent)
                continue
            k = blk["k"]
            hold = R[d]["hold"]
            wm = [member_record(hold[i], d, "winner") for i in blk["winners"]]
            lm = [member_record(hold[i], d, "loser") for i in blk["losers"]]
            terminal = [i for i in blk["winners"] + blk["losers"] if hold[i]["kind"] == "terminal"]
            stale = [i for i in blk["winners"] + blk["losers"] if hold[i]["kind"] == "stale_mark"]
            ent.update(status="available", leg_size=k, winners=ids_of(blk["winners"]), losers=ids_of(blk["losers"]), winner_members=wm, loser_members=lm,
                       stale_mark_count=len(stale), stale_mark_ids=ids_of(stale), terminal_event_count=len(terminal), terminal_event_ids=ids_of(terminal))
            if fac == "lowvol":
                ent["leg_naming"] = "winners = long leg = lowest volatility; losers = short leg = highest volatility"

            def agg(rfun):
                rh = sum((rfun(i) for i in blk["winners"]), F(0)) / k
                rl = sum((rfun(i) for i in blk["losers"]), F(0)) / k
                return rh, rl, rh - rl, (rh - rl) / 2

            if not terminal:
                rh, rl, ec, fu = agg(lambda i: hold[i]["r"])
                ent["headline_available"] = True
                ent["R_high"], ent["R_low"] = num(rh), num(rl)
                ent["economic_factor_spread"], ent["funded_research_portfolio"] = num(ec), num(fu)
                ent["derivation"] = (f"R_high = (sum of the {k} winner returns)/{k} = {fstr(rh)}; R_low = (sum of the {k} loser returns)/{k} = {fstr(rl)}; economic spread = R_high - R_low = {fstr(ec)}; "
                                     f"funded = 0.5 (R_high - R_low) = {fstr(fu)}; stale marks counted: {len(stale)}")
            else:
                ent["headline_available"] = False
                ent["headline_note"] = "unresolved terminal exposure in a leg: no headline value selects a scenario (D55); the three scenarios are reported side by side; a material unresolved terminal exposure blocks any investment-grade performance claim"
                scen = []
                for lab, rho in RECOVERY:
                    def rfun(i, lab=lab):
                        h = hold[i]
                        return h["scenarios"][lab] if h["kind"] == "terminal" else h["r"]
                    rh, rl, ec, fu = agg(rfun)
                    scen.append(Flow(recovery_fraction=lab, recovery_fraction_exact=fstr(rho), R_high=num(rh), R_low=num(rl), economic_factor_spread=num(ec), funded_research_portfolio=num(fu)))
                ent["scenarios"] = scen
                ent["affected_weights"] = [Flow(id=i, leg=("winner" if i in blk["winners"] else "loser"),
                                                economic_weight=num(F(1, k) if i in blk["winners"] else F(-1, k)),
                                                funded_weight=num(F(1, 2 * k) if i in blk["winners"] else F(-1, 2 * k))) for i in terminal]
                ent["derivation"] = (f"each scenario replaces the terminal name's return by r(rho) and recomputes R_high, R_low as leg means over {k} names; economic = R_high - R_low; funded = half; "
                                     f"stale marks counted: {len(stale)}; no scenario is a headline")
            series.append(ent)
    data = {"schema_version": 1, "fixture": "runner/05_academic_returns", "guide_refs": ["G p.8", "G p.9", "G p.10"],
            "conventions_used": ["M08", "M09 (P9)", "P1", "D55", "D56", "D63", "D68", "D75"],
            "note": ("ACADEMIC_CLOSE_TO_CLOSE_GROSS: the holding return of name i is (P_end + D)/P_start - 1 from the formation close to the close of the last session of the holding month, "
                     "no costs, no execution lag, no borrow. These numbers are published only AFTER the counts of file 01. The funded series is exactly half the economic spread."),
            "series": series}
    write_yaml("05_academic_returns.yaml", COMMON_HEADER + "\nFile 05: academic gross holding-month returns (economic spread and funded) per factor and decision date.", data)


def dist_momentum(blk):
    vals = [v for _, v in blk["order"]]
    med, mid = median_exact(vals)
    return Flow(count=len(vals), min=num(min(vals)), max=num(max(vals)), median=num(med),
                median_rule=("odd count: the middle value" if mid is None else "even count: the mean of the two middle ordered values (exact)"),
                middle_values=(FlowList([fstr(mid[0]), fstr(mid[1])]) if mid else None),
                derivation=f"{len(vals)} exact signals; min = smallest, max = largest, median from the sorted list (positions {len(vals) // 2} and {len(vals) // 2 + 1} when even)")


def dist_lowvol(blk, l):
    sq = sorted(r["ann_var"] for r in l.values() if r["status"] == "eligible")
    n = len(sq)
    d = {"count": n, "statistic": "signal = -vol = -sqrt(252 x variance); order statistics of the signal are the negated order statistics of the exact annualised variance",
         "signal_min": sqrt_num(sq[-1], -1), "signal_max": sqrt_num(sq[0], -1)}
    if n % 2:
        d["signal_median"] = sqrt_num(sq[n // 2], -1)
        d["median_rule"] = "odd count: the middle value (exact square given)"
    else:
        a, b = sq[n // 2 - 1], sq[n // 2]
        va, vb = Decimal(a.numerator) / Decimal(a.denominator), Decimal(b.numerator) / Decimal(b.denominator)
        mean = (va.sqrt() + vb.sqrt()) / 2
        q = mean.quantize(Decimal(1).scaleb(mean.adjusted() - 25 + 1)) if mean != 0 else Decimal(0)
        d["signal_median_middle_values"] = [sqrt_num(a, -1), sqrt_num(b, -1)]
        d["signal_median_decimal"] = "-" + format(q, "f") if mean != 0 else "0"
        d["median_rule"] = "even count: the mean of the two middle ordered signals (the two exact squares are given; the mean of two square roots is irrational in general, so the median is a 25-significant-digit decimal, not an exact fraction)"
    med_v, mid_v = median_exact(sq)
    d["annualised_variance_distribution"] = Flow(
        count=n, min=num(sq[0]), max=num(sq[-1]), median=num(med_v),
        median_rule=("odd count: the middle value" if mid_v is None else "even count: the mean of the two middle ordered values (exact)"),
        derivation=f"{n} exact annualised variances 252 x variance_i (the exact ranking statistic); vol is the square root and orders identically; min/max/median of the exact values")
    d["derivation"] = f"{n} eligible names; vol_i = sqrt(252 x variance_i); signal = -vol; min signal = -sqrt(largest annualised variance), max signal = -sqrt(smallest)"
    return Flow(d)


def emit_counts(specs, bars, R):
    months = []
    table = []
    nspec = len(specs)
    for d in DECISIONS:
        jd = J[d]
        f = MK[jd]
        w, m, l = R[d]["wp8"], R[d]["mom"], R[d]["lv"]
        U = [i for i in sorted(w) if w[i]["in_U"]]
        base = [i for i in sorted(w) if not w[i]["in_U"]]
        N8 = [i for i in U if w[i]["eligible"]]
        screen_fail = [i for i in U if not w[i]["eligible"]]
        prim, inc = {}, {}
        for i in screen_fail:
            prim[w[i]["primary"]] = prim.get(w[i]["primary"], 0) + 1
            for rc in w[i]["failing"]:
                inc[rc] = inc.get(rc, 0) + 1
        base_by = {}
        for i in base:
            base_by[w[i]["base_reason"]] = base_by.get(w[i]["base_reason"], 0) + 1
        fin = {sp.id: sp.fin for sp in specs if sp.fin}
        entry = {
            "id": DEC_LABEL[d], "decision_date": d, "formation_month": MONTH_LABEL[f], "holding_month": MONTH_LABEL[f + 1],
            "securities_in_file": nspec,
            "U": Flow(count=len(U), derivation=f"{nspec} securities - {len(base)} outside U (base exclusions below) = {len(U)}"),
            "base_exclusions_outside_U": Flow(count=len(base), by_reason=Flow(sorted(base_by.items())),
                                              ids=[Flow(id=i, reason_code=w[i]["base_reason"], data_level_reason=(w[i]["base_data_reason"]["reason_code"] if w[i]["base_data_reason"] else None),
                                                        detail=(w[i]["base_data_reason"]["detail"] if w[i]["base_data_reason"] else None)) for i in base],
                                              note="outside U and NOT counted in fraction_excluded (D59 U9)"),
            "wp8_screens": Flow(
                post_screen_count=len(N8), screen_failures=len(screen_fail),
                fraction_excluded_post_screen=num(F(len(screen_fail), len(U))),
                primary_reason_breakdown=Flow(sorted(prim.items())), incidence_by_reason=Flow(sorted(inc.items())),
                failing=[Flow(id=i, primary_reason=w[i]["primary"], failing_reasons=FlowList(w[i]["failing"])) for i in screen_fail],
                derivation=f"post-screen count = {len(U)} - {len(screen_fail)} = {len(N8)}; fraction_excluded_post_screen = {len(screen_fail)}/{len(U)}; primary breakdown sums to {len(screen_fail)}"),
            "financial_flags": Flow(in_U=Flow(bank=sum(1 for i in U if fin.get(i) == "bank"), insurer=sum(1 for i in U if fin.get(i) == "insurer")),
                                    in_post_screen_N=Flow(bank=sum(1 for i in N8 if fin.get(i) == "bank"), insurer=sum(1 for i in N8 if fin.get(i) == "insurer")),
                                    note="flag accounting_recipes: excluded (financial_statement_meaning_bank|insurer); they stay in U, in every price screen and in N (W06)"),
        }
        for fac, key, res in (("momentum", "mb", m), ("lowvol", "lb", l)):
            blk = R[d][key]
            sig_ex = {i: r for i, r in res.items() if r["status"] == "excluded"}
            by_code, by_detail = {}, {}
            for i, r in sig_ex.items():
                by_code[r["reason_code"]] = by_code.get(r["reason_code"], 0) + 1
                dets = [r["detail"]] if fac == "momentum" else r["details"]
                for x in dets:
                    by_detail[x] = by_detail.get(x, 0) + 1
            hold = R[d]["hold"]
            if blk["avail"]:
                members = blk["winners"] + blk["losers"]
                st = [i for i in members if hold[i]["kind"] == "stale_mark"]
                te = [i for i in members if hold[i]["kind"] == "terminal"]
                events = Flow(stale_mark_count=len(st), stale_mark_ids=ids_of(st), terminal_event_count=len(te), terminal_event_ids=ids_of(te),
                              note="counts of leg names with a missing holding-month month-end close: stale marks (D68, later quote exists) and terminal events (D55, no later quote)")
            else:
                events = Flow(stale_mark_count=0, stale_mark_ids=FlowList([]), terminal_event_count=0, terminal_event_ids=FlowList([]),
                              note="rebalance unavailable: no legs, so no holding-month positions and nothing to count (academic month MISSING)")
            nn = blk["N"]
            entry[fac] = Flow(
                eligible_count=nn, leg_size_floor_0_2_N=blk["k"],
                rebalance=Flow(status="available" if blk["avail"] else "unavailable", reason_code=None if blk["avail"] else "unknown", details=FlowList([] if blk["avail"] else unavailable_block(blk))),
                fraction_excluded=num(F(len(U) - nn, len(U))),
                signal_exclusions=Flow(count=len(sig_ex), by_reason_code=Flow(sorted(by_code.items())), by_detail=Flow(sorted(by_detail.items())), ids=ids_of(sorted(sig_ex))),
                exclusion_sum_check=f"U - N = {len(U)} - {nn} = {len(U) - nn} = screen failures {len(screen_fail)} + signal exclusions {len(sig_ex)}",
                holding_month_events=events,
                open_cases_no_valid_formation_close=Flow(count=0, derivation="every member of U has a usable quote on the formation session (B3), hence a valid formation close and a start close: the WP9 U4 open case (D75) cannot arise in this fixture and is counted as 0"),
                signal_distribution=(dist_momentum(blk) if fac == "momentum" else dist_lowvol(blk, l)),
                derivation=(f"{fac}: N = {len(N8)} post-screen names - {len(sig_ex)} signal exclusions = {nn}; fraction_excluded = (U - N)/U = ({len(U)} - {nn})/{len(U)}"),
            )
        months.append(entry)
        table.append(Flow(decision_date=d, U=len(U), post_screen_N=len(N8), momentum_N=R[d]["mb"]["N"], momentum_available=R[d]["mb"]["avail"], lowvol_N=R[d]["lb"]["N"], lowvol_available=R[d]["lb"]["avail"],
                          momentum_k=R[d]["mb"]["k"], lowvol_k=R[d]["lb"]["k"]))
    data = {"schema_version": 1, "fixture": "runner/01_counts_and_distributions", "guide_refs": ["G p.9", "G p.10"],
            "conventions_used": ["W14", "W15", "D32", "D54", "D59 U9 U10", "D55", "D68", "D75"],
            "note": "PUBLISHED BEFORE ANY PERFORMANCE FIGURE ([G p.10]: plot signal distributions and eligible counts before performance). Per month: U, post-screen N, per-factor eligible N, exclusion breakdowns, signal distribution summaries, stale-mark and terminal counts.",
            "count_table": table, "months": months}
    write_yaml("01_counts_and_distributions.yaml", COMMON_HEADER + "\nFile 01: per-month counts and signal distribution summaries (before any performance figure).", data)


def emit_prefix(specs):
    data = {
        "schema_version": 1, "fixture": "runner/06_prefix_vs_full", "guide_refs": ["G p.27"], "conventions_used": ["G p.27 prefix-vs-full", "D9", "D11", "D41", "D45"],
        "assertion": ("For each decision date d in `decision_dates`: run the runner on bars.csv truncated to the rows with session <= d (all later rows deleted, no later split evidence, no later event) and run it on the full "
                      "bars.csv. The formation-time outputs at d MUST be identical: the typed WP8 gate (universe_ids, pre_exclusions with codes and failing reasons), the base exclusions with data-level reasons, U, post-screen N, "
                      "per-factor eligible N, signal exclusions with reason codes and details, every momentum signal and every low-vol exact variance, ranks, ties, legs, weights, availability, the counts and the "
                      "signal distribution summaries (files 01 to 04). Holding-month returns are NOT part of this assertion (they need later data by definition)."),
        "decision_dates": FlowList(DECISIONS),
        "outputs_compared": FlowList(["02_wp8_gate.yaml (gate, records)", "03_momentum.yaml (signals, excluded, legs, weights, rebalance)", "04_lowvol.yaml (signals, excluded, legs, weights, rebalance)",
                                      "01_counts_and_distributions.yaml (everything except holding_month_events)"]),
        "exception_split_evidence": {
            "names": FlowList(["SPL1", "SPL2"]), "dates": FlowList(["2024-01-31"]),
            "why": ("at D1 the price screen of SPL1 and SPL2 depends on a split dated AFTER d (D41: raw close = adjusted close x the factor of splits effective strictly after d). The split evidence is learned from rows after d "
                    "(the adjusted-volume divisibility break, then 60 post-split rows). That is information about the split, not look-ahead into returns or ranks, but it means the prefix file does not contain it."),
            "full_file_expected": "SPL1 eligible at D1 (raw 8.00, F = 2); SPL2 price_split_date_uncertain at D1 (see 02_wp8_gate.yaml)",
            "prefix_variant_a_split_table_injected": "if the runner test passes the split events of 00_inputs.yaml `split_events_expected` into the truncated run, the outputs are IDENTICAL to the full run (assert equality for all names)",
            "prefix_variant_b_detection_on_truncated_bars": ("if detection is re-run on the truncated bars the result is detector-dependent (UNRESOLVED, SCHEMA.md U-R1): the adjusted volumes of SPL1 and SPL2 stay even to the "
                                                               "end of the truncated file (a level above 1 at the end of the file reads as an UNDATED post-export factor of 2 under D41), so SPL1 would again be raw 8.00 "
                                                               "but SPL2 would be raw 12.00 and pass, NOT price_split_date_uncertain. The test must then assert equality for every name except SPL1 and SPL2 at D1 and must not assert the SPL2 outcome"),
            "prefix_variant_c_no_split_evidence": ("if the truncated run simply has no split evidence (factor 1), SPL1 is raw 4.00 (price_below_min, differs from the full run) and SPL2 is raw 6.00 "
                                                   "(pass, differs from price_split_date_uncertain); in this reading, and in variant b, every OTHER name and every other output is still identical "
                                                   "(verify_oracle.py checks exactly that: only SPL1 and SPL2 differ at D1)"),
            "other_dates": "at D2, D3, D4 both splits are effective on or before d: the factor is 1 in the full run and in the prefix run (fewer than 60 post-split rows are visible in the prefix: insufficient window, supported on the post-event basis), so equality holds for all names",
        },
        "extra_trap_each_date": "a later-listed name is absent from the prefix at d and from the universe at d in the full run (LTA1, LTA2 at D1: outside U with pre_listing; no back-fill); deleting later rows must not change any rank",
        "perturbation_assertion": ("also assert: replacing every close, volume and dividend after d by an extreme value (for example close 1000000.00) leaves the formation outputs at d unchanged "
                                   "(same split exception)"),
    }
    write_yaml("06_prefix_vs_full.yaml", COMMON_HEADER + "\nFile 06: prefix-versus-full assertion for the runner test.", data)


def main():
    specs = build_specs()
    bars = make_bars(specs)
    write_bars_csv(os.path.join(HERE, "bars.csv"), specs, bars)
    R = compute_all(specs, bars)
    emit_inputs(specs, bars)
    emit_counts(specs, bars, R)
    emit_wp8(specs, bars, R)
    emit_momentum(specs, bars, R)
    emit_lowvol(specs, bars, R)
    emit_academic(specs, bars, R)
    emit_prefix(specs)
    print("written", len(specs), "securities", sum(len(v) for v in bars.values()), "bar rows")


if __name__ == "__main__":
    main()
