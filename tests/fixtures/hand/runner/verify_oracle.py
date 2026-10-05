#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""Independent self-check of the RUNNER hand fixtures (stdlib + PyYAML + fractions + decimal only; imports no project code
and nothing from build_fixture.py).

It reads bars.csv and 00_inputs.yaml (security metadata and the declared split events) and re-derives EVERYTHING the other
files claim, with its own code and in a deliberately different style from the generator (positions by the counting formula,
variance by the sum of squared deviations, strict read-guard against any access beyond the decision date):

  A  the NYSE closures 2023-2024 from RULES, asserted equal to the published lists; the 337 sessions, month-ends, decision dates
  B  bars.csv invariants and a regeneration of every bar from the family formulas of 00_inputs.yaml (OSC / FLAT / volume
     patterns / stale / zero-OHLC / absent / dividends / splits): the file must equal the formulas exactly
  C  WP8 per date and security: base universe (type, quote on the decision session, data-level reason), rebuilt raw close
     (D41 factor of accepted splits effective strictly after d, band 0.005 x F, D65/D70 date-uncertain code), price status, the
     60-session all-usable coverage (D48), the median (x30 + x31)/2 and the 1,000,000 threshold (equality passes), failing reasons
     in the P-W4 order, primary reason, the typed gate (U, pre-exclusions)                                  -> files 01, 02
  D  momentum (D31-D33, D53): month-end TR from split-adjusted close plus dividends (P1, P2), eleven returns, product = endpoint
     ratio identity, earliest missing month-end gives the reason (P6), ranking by the position formula, legs floor(0.2 N), the
     100 / 20 rule, weights, ties                                                                       -> files 01, 03
  E  low volatility (D37, D38, D61, D64): 252 slots / 253 closes, stale = usable bar with Volume 0 (D64), slot validity (P-L3),
     gap runs (edge runs count), exact sample variance by sum of squared deviations, exclusion reasons and details, exact ranking,
     legs                                                                                               -> files 01, 04
  F  holding months (D55, D63, D68): regular returns, stale marks (later quote exists), terminal events (no later quote: three
     recovery scenarios, no headline), leg means, economic spread, funded = half, MISSING months     -> file 05
  G  counts (U, post-screen N, per-factor N, breakdowns, signal distributions: count, min, max, median) -> file 01
  H  prefix-versus-full (the oracle recomputes every formation output with a read guard that raises on any access after d and
     compares to the full run), later-data perturbation, and input-order permutation                    -> file 06
  I  structure: every number mapping sits under a derivation, decimals match fractions, reason codes are in the vocabulary,
     missing is never zero, anchors of the design (planned counts) as independent literals

Exit code 0 only if everything agrees.   Usage: python3 verify_oracle.py   (run from anywhere)
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import os
import random
import sys
from decimal import Decimal, getcontext
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES: list = []
CHECKS = 0
getcontext().prec = 80


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


# ----------------------------------------------------------------------------------------------------------------
# A  calendar from rules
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
    mo, da = divmod(h + el - 7 * m + 114, 31)
    return dt.date(y, mo, da + 1)


def observed(d, new_year=False):
    if d.weekday() == 5:
        return None if new_year else d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def rule_holidays(y):
    hs = {observed(dt.date(y, 1, 1), True), nth_weekday(y, 1, 0, 3), nth_weekday(y, 2, 0, 3), easter(y) - dt.timedelta(days=2), last_weekday(y, 5, 0),
          observed(dt.date(y, 7, 4)), nth_weekday(y, 9, 0, 1), nth_weekday(y, 11, 3, 4), observed(dt.date(y, 12, 25))}
    if y >= 2022:
        hs.add(observed(dt.date(y, 6, 19)))
    hs.discard(None)
    return hs


PUBLISHED = {
    2023: ["2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29", "2023-06-19", "2023-07-04", "2023-09-04", "2023-11-23", "2023-12-25"],
    2024: ["2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19", "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25"],
}
HOL = set()
for _y in (2023, 2024):
    rh = rule_holidays(_y)
    HOL |= rh
    check(sorted(h.isoformat() for h in rh) == PUBLISHED[_y], f"A: rule-generated closures {_y} differ from the published list")

SESS = []
_d = dt.date(2023, 1, 30)
while _d <= dt.date(2024, 5, 31):
    if _d.weekday() < 5 and _d not in HOL:
        SESS.append(_d.isoformat())
    _d += dt.timedelta(days=1)
JX = {s: i for i, s in enumerate(SESS)}
NS = len(SESS)
MONTH = [(int(s[:4]) - 2023) * 12 + int(s[5:7]) for s in SESS]  # k
ME = {}
for _i, _k in enumerate(MONTH):
    ME[_k] = _i
LABEL = {k: f"{2023 + (k - 1) // 12}-{(k - 1) % 12 + 1:02d}" for k in range(1, 18)}
DECISIONS = ["2024-01-31", "2024-02-29", "2024-03-28", "2024-04-30"]
TAG = {"2024-01-31": "D1", "2024-02-29": "D2", "2024-03-28": "D3", "2024-04-30": "D4"}
check(NS == 337, f"A: expected 337 sessions, got {NS}")
check(SESS[0] == "2023-01-30" and SESS[-1] == "2024-05-31", "A: session range")
# independent literal anchors of the real calendar
check("2024-03-29" not in JX and "2024-03-28" in JX and ME[15] == JX["2024-03-28"], "A: Good Friday 2024-03-29 is closed, the March month-end is 2024-03-28")
check(ME[13] == JX["2024-01-31"] and ME[14] == JX["2024-02-29"] and ME[16] == JX["2024-04-30"], "A: month-ends of the decision dates")
check(all(ME[MONTH[JX[d]]] == JX[d] for d in DECISIONS), "A: every decision date is the last session of its month")
# month lengths (hand check: Feb 2023 19 sessions after the 2023-01-30 start, Feb 2024 20, Mar 2024 20)
LEN = {k: sum(1 for m in MONTH if m == k) for k in range(1, 18)}
check(LEN[2] == 19 and LEN[14] == 20 and LEN[15] == 20 and LEN[16] == 22 and LEN[17] == 22 and LEN[1] == 2, f"A: month lengths {LEN}")

# ----------------------------------------------------------------------------------------------------------------
# B  load inputs and bars
# ----------------------------------------------------------------------------------------------------------------
INP = load("00_inputs.yaml")
META = {s["id"]: s for s in INP["securities"]}
check(len(META) == INP["security_count"] == 123, "B: security count")
check(INP["calendar"]["sessions"] == SESS, "B: the sessions listed in 00_inputs equal the rule-generated calendar")
check(INP["calendar"]["session_count"] == NS, "B: session_count")

RAW = {}
with open(os.path.join(HERE, "bars.csv"), encoding="utf-8", newline="") as fh:
    rd = csv.reader(fh)
    header = next(rd)
    check(header == ["id", "session", "close", "volume", "dividend"], "B: bars.csv header")
    prev_key = None
    for row in rd:
        sid, ses, close, vol, div = row
        key = (sid, ses)
        check(prev_key is None or key > prev_key, f"B: bars.csv not strictly sorted at {key}")
        prev_key = key
        check(ses in JX, f"B: {key} is not an NYSE session")
        check(len(close.split(".")) == 2 and len(close.split(".")[1]) == 2, f"B: close {close} of {key} must have two decimals")
        check(vol.isdigit(), f"B: volume {vol} of {key}")
        RAW.setdefault(sid, {})[JX[ses]] = (F(close), int(vol), (F(div) if div != "" else None))
check(sorted(RAW) == sorted(META), "B: ids in bars.csv equal ids in 00_inputs.yaml")
check(sum(len(v) for v in RAW.values()) == INP["bars_file"]["row_count"], "B: row_count")


def regenerate(meta):
    """Rebuild one security's rows from the family formulas of 00_inputs.yaml (independent re-implementation)."""
    fam, vol = meta["family"], meta["volume"]
    first, last = JX[meta["first_row"]], JX[meta["last_row"]]
    rows = {}
    carry = None
    for j in range(first, last + 1):
        ds = SESS[j]
        if ds in meta["absent_rows"]:
            continue
        if ds in meta["zero_ohlc_rows"]:
            rows[j] = (F(0), meta["zero_ohlc_rows"][ds], None)
            continue
        if fam["kind"] == "FLAT":
            cents = F(fam["close"]) * 100
        else:
            k = MONTH[j]
            x = fam["P0"] + fam["s"] * k
            b = (ME[k] - j) % 2
            cents = F(fam["c"] * x * (100 + b))
        if vol["kind"] == "alt":
            v = vol["even_j"] if j % 2 == 0 else vol["odd_j"]
        else:
            e = JX[vol["effective_date"]]
            v = (vol["pre_even_j"], vol["pre_odd_j"]) if j < e else (vol["post_even_j"], vol["post_odd_j"])
            v = v[0] if j % 2 == 0 else v[1]
        if ds in meta["stale_sessions"]:
            v = 0
            if carry is not None:
                cents = carry
        carry = cents
        dv = meta["dividends"].get(ds)
        rows[j] = (cents / 100, v, (F(dv) if dv is not None else None))
    return rows


for sid, meta in META.items():
    check(regenerate(meta) == RAW[sid], f"B: bars.csv rows of {sid} differ from the family formulas")
    # stale bars carry the previous close and have volume 0; zero-OHLC rows have close 0
    for ds in meta["stale_sessions"]:
        j = JX[ds]
        check(RAW[sid][j][1] == 0 and RAW[sid][j][0] > 0, f"B: stale session {sid} {ds} must be a usable bar with Volume 0")
        if j > JX[meta["first_row"]]:
            check(RAW[sid][j][0] == RAW[sid][j - 1][0], f"B: stale close of {sid} {ds} must equal the previous close")
# volume patterns never share a divisor over a run of 60 positive-volume rows (no false split signature), except the declared splits
for sid, rows in RAW.items():
    pos = [rows[j][1] for j in sorted(rows) if rows[j][1] > 0]
    if META[sid]["volume"]["kind"] == "alt":
        for i in range(0, len(pos) - 59, 20):
            g = 0
            for v in pos[i:i + 60]:
                g = math.gcd(g, v)
            check(g == 1, f"B: volumes of {sid} share the divisor {g} in a 60-row window (false split signature)")
# the declared split events: first post-split row has odd volume, all earlier rows even
for ev in INP["split_events_expected"]:
    rows = RAW[ev["id"]]
    e = JX[ev["effective_date"]]
    check(all(rows[j][1] % 2 == 0 for j in rows if j < e) and all(rows[j][1] % 2 == 1 for j in rows if j >= e), f"B: split divisibility pattern of {ev['id']}")
    r = 0
    while ev["factor"] ** r < 1000:
        r += 1
    check(ev["date_uncertainty_rows"] == r and ev["uncertain_from_date"] == SESS[e - r], f"B: uncertainty rows of {ev['id']}")
    check(NS - e >= 60, f"B: at least 60 post-split rows for {ev['id']}")
SPLITS = {ev["id"]: ev for ev in INP["split_events_expected"]}


# ----------------------------------------------------------------------------------------------------------------
# data access with a read guard
# ----------------------------------------------------------------------------------------------------------------
class Guard(Exception):
    pass


class Data:
    def __init__(self, rows_by_id, limit=None, ids_order=None):
        self.rows, self.limit = rows_by_id, limit
        self.ids = list(ids_order) if ids_order else sorted(rows_by_id)

    def row(self, sid, j):
        if self.limit is not None and j > self.limit:
            raise Guard(f"read of {sid} at session index {j} beyond the limit {self.limit}")
        return self.rows[sid].get(j)

    def first_row_j(self, sid, upto):
        for j in range(0, upto + 1):
            if self.row(sid, j) is not None:
                return j
        return None


def usable(data, sid, j):
    r = data.row(sid, j)
    return r is not None and r[0] > 0


def missing_reason(data, sid, j, d_j):
    """reason of a session with no usable quote, using only rows at or before the decision session d_j."""
    r = data.row(sid, j)
    if r is not None:
        return ("no_trade", "zero_ohlc_zero_volume") if r[1] == 0 else ("unknown", "zero_ohlc_with_positive_volume")
    fj = data.first_row_j(sid, d_j)
    if fj is None or j < fj:
        return "pre_listing", "before_first_row"
    return "unknown", "row_absent_interior"


# ----------------------------------------------------------------------------------------------------------------
# C  WP8
# ----------------------------------------------------------------------------------------------------------------
def uncertainty_rows(n):
    r = 0
    while n ** r < 1000:
        r += 1
    return r


def wp8_one(data, sid, d, splits):
    dj = JX[d]
    out = {"id": sid}
    if META[sid]["security_type"] != "ordinary_common":
        out.update(in_U=False, base="security_type_etf", base_data=None)
        return out
    if not usable(data, sid, dj):
        r = data.row(sid, dj)
        if r is not None:
            rc = ("no_trade", "zero_ohlc_zero_volume") if r[1] == 0 else ("unknown", "zero_ohlc_with_positive_volume")
        else:
            fj = data.first_row_j(sid, dj)
            rc = ("pre_listing", "before_first_row") if fj is None else ("terminated", None)
        out.update(in_U=False, base="no_quote_on_formation_session", base_data=rc)
        return out
    out.update(in_U=True, base=None, base_data=None)
    close = data.row(sid, dj)[0]
    factor, uncertain, applied = 1, False, []
    ev = splits.get(sid)
    if ev is not None and ev["status"] == "accepted" and JX[ev["effective_date"]] > dj:
        factor = ev["factor"]
        applied.append(ev["effective_date"])
        if dj >= JX[ev["effective_date"]] - uncertainty_rows(ev["factor"]):
            uncertain = True
    raw, band = close * factor, F(5, 1000) * factor
    lo, hi = raw - band, raw + band
    if uncertain:
        status, code = "uncertain", "price_split_date_uncertain"
    elif lo >= 5:
        status, code = "pass", None
    elif hi < 5:
        status, code = "fail", "price_below_min"
    else:
        status, code = "straddles", "price_band_straddles_5usd"
    out["price"] = dict(close=close, factor=factor, raw=raw, band=band, lo=lo, hi=hi, status=status, code=code, applied=applied)
    dvs, miss = [], []
    for j in range(dj - 59, dj + 1):
        if usable(data, sid, j):
            dvs.append(data.row(sid, j)[0] * data.row(sid, j)[1])
        else:
            rc = missing_reason(data, sid, j, dj)
            miss.append((SESS[j], rc[0], rc[1]))
    dv = dict(n_usable=len(dvs), n_missing=len(miss), missing=miss)
    failing = [code] if code else []
    if len(dvs) < 60:
        dv["status"] = "unavailable"
        failing.append("dollar_volume_window_incomplete")
    else:
        srt = sorted(dvs)
        x30, x31 = srt[29], srt[30]
        med = (x30 + x31) / 2
        dv.update(status="available", x30=x30, x31=x31, median=med, passes=med >= 1_000_000, zeros=sum(1 for v in dvs if v == 0))
        if med < 1_000_000:
            failing.append("dollar_volume_below_min")
    out["dv"] = dv
    out["failing"], out["primary"], out["eligible"] = failing, (failing[0] if failing else None), not failing
    return out


def wp8_all(data, d, splits):
    return {sid: wp8_one(data, sid, d, splits) for sid in data.ids}


# ----------------------------------------------------------------------------------------------------------------
# D  momentum
# ----------------------------------------------------------------------------------------------------------------
def month_end_close(data, sid, k):
    return data.row(sid, ME[k]) if usable(data, sid, ME[k]) else None


def momentum_one(data, sid, d):
    dj = JX[d]
    f = MONTH[dj]
    need = list(range(f - 12, f))
    miss = []
    for k in need:
        if not usable(data, sid, ME[k]):
            rc = missing_reason(data, sid, ME[k], dj)
            miss.append(dict(month=LABEL[k], session=SESS[ME[k]], reason_code=rc[0], detail=rc[1]))
    if miss:
        bad = {m["month"] for m in miss}
        invalid = [LABEL[k] for k in range(f - 11, f) if LABEL[k] in bad or LABEL[k - 1] in bad]
        return dict(status="excluded", reason=miss[0]["reason_code"], reason_detail=miss[0]["detail"], miss=miss, invalid=invalid, valid_count=11 - len(invalid))
    P = {k: data.row(sid, ME[k])[0] for k in need}
    D = {}
    for k in range(f - 11, f):
        tot = F(0)
        for j in range(ME[k - 1] + 1, ME[k] + 1):
            r = data.row(sid, j)
            if r is not None and r[2] is not None:
                tot += r[2]
        D[k] = tot
    prod = F(1)
    for k in range(f - 11, f):
        prod *= (P[k] + D[k]) / P[k - 1]  # = 1 + r_k
    sig = prod - 1
    if all(v == 0 for v in D.values()):
        check(sig == P[f - 1] / P[f - 12] - 1, f"D: eleven-return identity failed for {sid} {d}")
    return dict(status="selected", signal=sig, P=P, D=D)


def positions(signals):
    """position = 1 + #(larger signal) + #(equal signal with smaller id)   (WP9 SCHEMA formula; D33)."""
    ids = list(signals)
    pos = {}
    for i in ids:
        pos[i] = 1 + sum(1 for j in ids if signals[j] > signals[i] or (signals[j] == signals[i] and j < i))
    return pos


def legs_of(signals):
    n = len(signals)
    k = n // 5
    avail = n >= 100 and k >= 20
    pos = positions(signals)
    if sorted(pos.values()) != list(range(1, n + 1)):
        FAILURES.append("D: positions are not a permutation")
    byp = {p: i for i, p in pos.items()}
    win = [byp[p] for p in range(1, k + 1)] if avail else None
    los = [byp[p] for p in range(n - k + 1, n + 1)] if avail else None
    return dict(n=n, k=k, avail=avail, pos=pos, win=win, los=los, byp=byp)


# ----------------------------------------------------------------------------------------------------------------
# E  low volatility
# ----------------------------------------------------------------------------------------------------------------
def close_state(data, sid, j, dj):
    r = data.row(sid, j)
    if r is not None and r[0] > 0:
        return (False, "no_trade") if r[1] == 0 else (True, None)  # stale bar: not genuine (D64)
    return False, missing_reason(data, sid, j, dj)[0]


def lowvol_one(data, sid, d):
    dj = JX[d]
    returns, bad = [], []
    for i in range(252):
        j = dj - 251 + i
        ok_prev, why_prev = close_state(data, sid, j - 1, dj)
        ok_cur, why_cur = close_state(data, sid, j, dj)
        if ok_prev and ok_cur:
            pj, cj = data.row(sid, j - 1), data.row(sid, j)
            returns.append((cj[0] + (cj[2] or F(0))) / pj[0] - 1)
        else:
            bad.append((i, SESS[j], why_prev if not ok_prev else why_cur))
    runs, cur = [], None
    for (i, ds, why) in bad:
        if cur is not None and cur[1] == i - 1:
            cur[1], cur[3] = i, ds
        else:
            cur = [i, i, ds, ds]
            runs.append(cur)
    gaps = [dict(first_session=r[2], last_session=r[3], length=r[1] - r[0] + 1) for r in runs]
    longest = max([g["length"] for g in gaps], default=0)
    n = len(returns)
    details = (["BELOW_MIN_VALID_OBSERVATIONS"] if n < 240 else []) + (["MAX_GAP_EXCEEDED"] if longest > 5 else [])
    base = dict(n=n, n_invalid=len(bad), longest=longest, gaps=gaps, bad=bad)
    if details:
        return dict(status="excluded", reason=bad[0][2], details=sorted(details), **base)
    mean = sum(returns, F(0)) / n
    ssd = sum(((x - mean) ** 2 for x in returns), F(0))  # sum of squared deviations (a different formula from S2 - S1^2/n)
    var = ssd / (n - 1)
    return dict(status="eligible", var=var, ann=252 * var, mean=mean, ssd=ssd, returns=returns, **base)


# ----------------------------------------------------------------------------------------------------------------
# F  holding month
# ----------------------------------------------------------------------------------------------------------------
def holding_one(data_full, sid, d):
    dj = JX[d]
    k = MONTH[dj] + 1
    je = ME[k]
    ps = data_full.row(sid, dj)[0]
    if usable(data_full, sid, je):
        dsum = sum(((data_full.row(sid, j)[2] or F(0)) for j in range(dj + 1, je + 1) if data_full.row(sid, j) is not None), F(0))
        pe = data_full.row(sid, je)[0]
        return dict(kind="regular", r=(pe + dsum) / ps - 1, end=pe, div=dsum, start=ps)
    later = any(usable(data_full, sid, j) for j in range(je + 1, NS))
    jl = max(j for j in range(dj, je + 1) if usable(data_full, sid, j))
    dsum = sum(((data_full.row(sid, j)[2] or F(0)) for j in range(dj + 1, jl + 1) if data_full.row(sid, j) is not None), F(0))
    pl = data_full.row(sid, jl)[0]
    rc = missing_reason(data_full, sid, je, NS - 1)
    # the month-end session lies after the last row of a terminated name: the reason of the absent session after the last row is `terminated`
    rcode = rc[0]
    if data_full.row(sid, je) is None and not later:
        rcode = "terminated"
    if later:
        return dict(kind="stale_mark", r=(pl + dsum) / ps - 1, last=SESS[jl], last_close=pl, div=dsum, start=ps, reason=rcode)
    return dict(kind="terminal", scen={rho: (F(rho) * pl + dsum) / ps - 1 for rho in ("1", "7/10", "0")}, last=SESS[jl], last_close=pl, div=dsum, start=ps, reason=rcode)


# ----------------------------------------------------------------------------------------------------------------
# full formation at one date (all outputs that the prefix assertion covers)
# ----------------------------------------------------------------------------------------------------------------
def formation(data, d, splits):
    w = wp8_all(data, d, splits)
    mom, lv = {}, {}
    for sid in data.ids:
        if w[sid]["in_U"] and w[sid]["eligible"]:
            mom[sid] = momentum_one(data, sid, d)
            lv[sid] = lowvol_one(data, sid, d)
    msig = {i: r["signal"] for i, r in mom.items() if r["status"] == "selected"}
    lsig = {i: -r["var"] for i, r in lv.items() if r["status"] == "eligible"}
    return dict(w=w, mom=mom, lv=lv, mb=legs_of(msig), lb=legs_of(lsig), msig=msig, lsig=lsig)


def canon(form):
    """canonical comparable view of a formation (no floats)."""
    out = {"U": sorted(i for i, r in form["w"].items() if r["in_U"]), "w": {}, "mom": {}, "lv": {}}
    for i, r in sorted(form["w"].items()):
        out["w"][i] = (r["in_U"], r["base"], r["base_data"], r.get("failing"), r.get("primary"), r.get("eligible"),
                       (r["price"]["raw"], r["price"]["status"]) if "price" in r else None, (r["dv"].get("median"), r["dv"]["status"]) if "dv" in r else None)
    for i, r in sorted(form["mom"].items()):
        out["mom"][i] = (r["status"], r.get("signal"), r.get("reason"), tuple(m["month"] for m in r.get("miss", [])))
    for i, r in sorted(form["lv"].items()):
        out["lv"][i] = (r["status"], r.get("var"), r.get("reason"), tuple(r.get("details", [])), r["n"], r["longest"])
    for key in ("mb", "lb"):
        b = form[key]
        out[key] = (b["n"], b["k"], b["avail"], tuple(b["win"] or ()), tuple(b["los"] or ()))
    return out


# ----------------------------------------------------------------------------------------------------------------
# number helpers for comparing with the YAML
# ----------------------------------------------------------------------------------------------------------------
def fnum(x):
    return F(x)


def check_num(m, expected, label):
    expected = F(expected)
    ok = isinstance(m, dict) and "fraction" in m
    check(ok, f"{label}: not a number mapping")
    if not ok:
        return
    check(F(m["fraction"]) == expected, f"{label}: fraction {m['fraction']} != re-derived {expected}")
    dec = Decimal(str(m["decimal"]))
    if m["decimal_is_exact"]:
        check(F(dec) == expected, f"{label}: exact decimal {m['decimal']} != {expected}")
    else:
        check(abs(F(dec) - expected) <= F(1, 10 ** 13) * max(1, abs(expected)), f"{label}: decimal {m['decimal']} too far from {float(expected)}")
        den = expected.denominator
        for p in (2, 5):
            while den % p == 0:
                den //= p
        check(den != 1, f"{label}: marked inexact but terminates")


def isqrt_digits(x, sig=25):
    """sig significant digits of sqrt(x) by integer arithmetic (floor), independent of Decimal."""
    if x == 0:
        return "0"
    e = 0
    # find e with 10**e <= sqrt(x) < 10**(e+1)
    while F(10) ** (2 * (e + 1)) <= x:
        e += 1
    while F(10) ** (2 * e) > x:
        e -= 1
    shift = sig - 1 - e
    scaled = x * F(10) ** (2 * shift)
    t = math.isqrt(scaled.numerator // scaled.denominator)
    return str(t)


def check_sqrt(m, square, sign, label):
    square = F(square)
    r = math.isqrt(square.numerator), math.isqrt(square.denominator)
    if r[0] ** 2 == square.numerator and r[1] ** 2 == square.denominator:
        check_num(m, F(r[0], r[1]) * sign, label)
        return
    check("exact_square" in m and F(m["exact_square"]) == square, f"{label}: exact_square")
    check(m.get("decimal_is_exact") is False and m.get("decimal_significant_digits") == 25, f"{label}: decimal flags")
    check((m.get("sign") == "negative") == (sign < 0), f"{label}: sign flag")
    txt = m["decimal"].lstrip("-")
    check(m["decimal"].startswith("-") == (sign < 0), f"{label}: sign of the decimal")
    digits = txt.replace(".", "").lstrip("0")
    check(len(digits) == 25, f"{label}: decimal must have 25 significant digits ({m['decimal']})")
    want = isqrt_digits(square, 25)
    check(digits[:22] == want[:22], f"{label}: first 22 digits {digits[:22]} != integer sqrt {want[:22]}")
    d = Decimal(square.numerator) / Decimal(square.denominator)
    dd = d.sqrt()
    q = dd.quantize(Decimal(1).scaleb(dd.adjusted() - 24))
    check(format(q, "f") == txt, f"{label}: decimal {txt} != Decimal sqrt rounded {format(q, 'f')}")


# ----------------------------------------------------------------------------------------------------------------
# run the oracle on the full file
# ----------------------------------------------------------------------------------------------------------------
FULL = Data(RAW)
FORM = {d: formation(FULL, d, SPLITS) for d in DECISIONS}
HOLD = {}
for d in DECISIONS:
    for key in ("mb", "lb"):
        b = FORM[d][key]
        if b["avail"]:
            for i in b["win"] + b["los"]:
                HOLD.setdefault((d, i), holding_one(FULL, i, d))

# ---- I: design anchors (independent literals from the hand design) ----
ANCHOR = {"2024-01-31": (119, 110, 100, True, 101, True), "2024-02-29": (120, 108, 99, False, 100, True),
          "2024-03-28": (120, 110, 101, True, 99, False), "2024-04-30": (120, 112, 104, True, 102, True)}
for d, (u, n8, nm, am, nl, al) in ANCHOR.items():
    F_ = FORM[d]
    nU = sum(1 for r in F_["w"].values() if r["in_U"])
    n8_ = sum(1 for r in F_["w"].values() if r["in_U"] and r["eligible"])
    check((nU, n8_, F_["mb"]["n"], F_["mb"]["avail"], F_["lb"]["n"], F_["lb"]["avail"]) == (u, n8, nm, am, nl, al), f"I: design anchor counts at {d}: got {(nU, n8_, F_['mb']['n'], F_['mb']['avail'], F_['lb']['n'], F_['lb']['avail'])}")
check(FORM["2024-01-31"]["mb"]["k"] == 20 and FORM["2024-02-29"]["mb"]["k"] == 19 and FORM["2024-04-30"]["mb"]["k"] == 20, "I: k anchors (floor(0.2 N): 104 -> 20, not 21)")

# ---- C: files 01 (counts) and 02 (gate/records) ----
W8 = load("02_wp8_gate.yaml")
check([m["decision_date"] for m in W8["months"]] == DECISIONS, "C: months of file 02")
RC = {"price_below_min", "price_unsupported_raw_close", "price_band_straddles_5usd", "price_split_date_uncertain", "dollar_volume_window_incomplete", "dollar_volume_below_min"}
for mo in W8["months"]:
    d = mo["decision_date"]
    fm = FORM[d]
    U = sorted(i for i, r in fm["w"].items() if r["in_U"])
    check(mo["gate"]["decision_date"] == d and mo["gate"]["universe_ids"] == U, f"C {d}: gate universe")
    pre = {i: (r["primary"], r["failing"]) for i, r in fm["w"].items() if r["in_U"] and not r["eligible"]}
    got = {i: (v["primary_reason"], v["failing_reasons"]) for i, v in mo["gate"]["pre_exclusions"].items()}
    check(got == pre, f"C {d}: gate pre_exclusions")
    check(mo["post_screen_eligible_ids"] == [i for i in U if fm["w"][i]["eligible"]], f"C {d}: post-screen ids")
    recs = {r["id"]: r for r in mo["records"]}
    check(sorted(recs) == sorted(META), f"C {d}: one record per security")
    for sid, rec in recs.items():
        r = fm["w"][sid]
        check(rec["in_U"] == r["in_U"], f"C {d} {sid}: in_U")
        check(rec["base_exclusion"] == r["base"], f"C {d} {sid}: base_exclusion {rec['base_exclusion']} != {r['base']}")
        if r["base_data"]:
            check(rec["base_data_reason"] == {"reason_code": r["base_data"][0], "detail": r["base_data"][1]}, f"C {d} {sid}: base data reason")
        else:
            check(rec["base_data_reason"] is None, f"C {d} {sid}: base data reason null")
        check(isinstance(rec.get("derivation"), str) and len(rec["derivation"]) > 20, f"C {d} {sid}: derivation")
        if not r["in_U"]:
            check("price" not in rec and rec["eligible"] is False, f"C {d} {sid}: outside U carries no screen")
            continue
        p = rec["price"]
        check(F(p["close"]) == r["price"]["close"], f"C {d} {sid}: close")
        check(p["cumulative_factor"] == r["price"]["factor"], f"C {d} {sid}: factor")
        check_num(p["raw_close"], r["price"]["raw"], f"C {d} {sid} raw")
        check_num(p["band"], r["price"]["band"], f"C {d} {sid} band")
        check_num(p["band_low"], r["price"]["lo"], f"C {d} {sid} band_low")
        check_num(p["band_high"], r["price"]["hi"], f"C {d} {sid} band_high")
        check(p["status"] == r["price"]["status"] and p["code"] == r["price"]["code"] and p["applied_splits"] == r["price"]["applied"], f"C {d} {sid}: price status")
        dv = rec["dollar_volume"]
        check(dv["status"] == r["dv"]["status"] and dv["n_usable"] == r["dv"]["n_usable"] and dv["n_missing"] == r["dv"]["n_missing"], f"C {d} {sid}: dv counts")
        if dv["status"] == "available":
            check_num(dv["x30"], r["dv"]["x30"], f"C {d} {sid} x30")
            check_num(dv["x31"], r["dv"]["x31"], f"C {d} {sid} x31")
            check_num(dv["median"], r["dv"]["median"], f"C {d} {sid} median")
            check(dv["passes"] == r["dv"]["passes"] and dv["n_zero_volume_sessions"] == r["dv"]["zeros"], f"C {d} {sid}: dv pass/zeros")
        else:
            got_m = [(x["session"], x["reason_code"], x["detail"]) for x in dv["missing_sessions"]]
            check(got_m == r["dv"]["missing"], f"C {d} {sid}: missing sessions")
            check(all(x[1] in {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"} for x in got_m), f"C {d} {sid}: reason vocabulary")
        check(rec["failing_reasons"] == r["failing"] and rec["primary_reason"] == r["primary"] and rec["eligible"] == r["eligible"], f"C {d} {sid}: failing reasons")
        check(all(x in RC for x in r["failing"]), f"C {d} {sid}: code vocabulary")
        # order of failing reasons: price, coverage, median
        order = ["price_below_min", "price_unsupported_raw_close", "price_band_straddles_5usd", "price_split_date_uncertain", "dollar_volume_window_incomplete", "dollar_volume_below_min"]
        check([order.index(x) for x in r["failing"]] == sorted(order.index(x) for x in r["failing"]), f"C {d} {sid}: failing order")
        # a median is never computed when the window is incomplete
        check(not (r["dv"]["status"] == "unavailable" and "median" in dv), f"C {d} {sid}: no median when incomplete")

# ---- D: file 03 momentum ----
MOMF = load("03_momentum.yaml")
for mo in MOMF["months"]:
    d = mo["decision_date"]
    fm = FORM[d]
    b = fm["mb"]
    check(mo["eligible_count"] == b["n"] and mo["leg_size_floor_0_2_N"] == b["k"], f"D {d}: N and k")
    reb = mo["rebalance"]
    if b["avail"]:
        check(reb == {"status": "available", "reason_code": None, "details": []}, f"D {d}: rebalance available")
        check(mo["winners"] == b["win"] and mo["losers"] == b["los"], f"D {d}: legs")
        check(mo["middle_count"] == b["n"] - 2 * b["k"], f"D {d}: middle count")
        check(not (set(b["win"]) & set(b["los"])), f"D {d}: legs disjoint")
        wb = mo["weights"]
        k = b["k"]
        check_num(wb["economic_factor_spread"]["winner_weight"], F(1, k), f"D {d} econ w")
        check_num(wb["economic_factor_spread"]["loser_weight"], F(-1, k), f"D {d} econ l")
        check_num(wb["economic_factor_spread"]["gross_exposure"], 2, f"D {d} econ gross")
        check_num(wb["funded_research_portfolio"]["winner_weight"], F(1, 2 * k), f"D {d} funded w")
        check_num(wb["funded_research_portfolio"]["loser_weight"], F(-1, 2 * k), f"D {d} funded l")
        check_num(wb["funded_research_portfolio"]["gross_exposure"], 1, f"D {d} funded gross")
        check(wb["funded_research_portfolio"]["winner_weight"]["fraction"] == str(F(1, 2 * k)) and F(wb["funded_research_portfolio"]["winner_weight"]["fraction"]) * 2 == F(wb["economic_factor_spread"]["winner_weight"]["fraction"]), f"D {d}: funded = economic / 2")
    else:
        dets = (["BELOW_MIN_LEG_NAMES"] if b["k"] < 20 else []) + (["BELOW_MIN_TOTAL_NAMES"] if b["n"] < 100 else [])
        check(reb == {"status": "unavailable", "reason_code": "unknown", "details": sorted(dets)}, f"D {d}: rebalance unavailable encoding")
        check("winners" not in mo and "losers" not in mo and "weights" not in mo, f"D {d}: unavailable has no legs or weights")
    rows = {r["id"]: r for r in mo["signals"]}
    check(sorted(rows) == sorted(fm["msig"]), f"D {d}: signal ids")
    for i, r in rows.items():
        check_num(r["signal"], fm["msig"][i], f"D {d} {i} signal")
        check(r["pos"] == (b["pos"][i] if b["avail"] else None), f"D {d} {i}: position")
        lab = None
        if b["avail"]:
            lab = "winner" if b["pos"][i] <= b["k"] else ("loser" if b["pos"][i] > b["n"] - b["k"] else "middle")
        check(r["leg"] == lab, f"D {d} {i}: leg label")
        check(isinstance(r["derivation"], str) and "signal" in r["derivation"], f"D {d} {i}: derivation")
        if r["tr_identity_endpoint_ratio"] is not None:
            check_num(r["tr_identity_endpoint_ratio"], fm["msig"][i], f"D {d} {i} identity")
    if b["avail"]:
        check([r["id"] for r in mo["signals"]] == [b["byp"][p] for p in range(1, b["n"] + 1)], f"D {d}: signals listed in position order")
    ex = {r["id"]: r for r in mo["excluded"]}
    exp_ex = {i: r for i, r in fm["mom"].items() if r["status"] == "excluded"}
    check(sorted(ex) == sorted(exp_ex), f"D {d}: excluded ids")
    for i, r in exp_ex.items():
        e = ex[i]
        check(e["reason_code"] == r["reason"] and e["detail"] == "MISSING_RETURN_IN_WINDOW" and e["reason_detail"] == r["reason_detail"], f"D {d} {i}: exclusion reason")
        check([m["month"] for m in e["missing_month_ends"]] == [m["month"] for m in r["miss"]], f"D {d} {i}: missing months")
        check(e["invalid_return_months"] == r["invalid"] and e["valid_return_count"] == r["valid_count"], f"D {d} {i}: invalid returns")
        check("signal" not in e, f"D {d} {i}: excluded name has no signal (missing is never zero)")
    # tie groups
    tg = {tuple(t["ids"]): t for t in mo["tie_groups"]}
    exp_tg = {}
    sig = fm["msig"]
    by_val = {}
    for i, v in sig.items():
        by_val.setdefault(v, []).append(i)
    for v, ids in by_val.items():
        if len(ids) > 1:
            exp_tg[tuple(sorted(ids))] = v
    check(set(tg) == set(exp_tg), f"D {d}: tie groups {sorted(tg)} vs {sorted(exp_tg)}")
    for ids, v in exp_tg.items():
        t = tg[ids]
        check_num(t["signal"], v, f"D {d} tie {ids}")
        ps = sorted(b["pos"][i] for i in ids)
        check(t["positions"] == f"{ps[0]}..{ps[-1]}" and ps == list(range(ps[0], ps[-1] + 1)), f"D {d} tie {ids}: positions")
        if b["avail"]:
            check(t["straddles_winner_boundary"] == (ps[0] <= b["k"] < ps[-1]), f"D {d} tie {ids}: winner boundary flag")
            check(t["straddles_loser_boundary"] == (ps[0] <= b["n"] - b["k"] < ps[-1]), f"D {d} tie {ids}: loser boundary flag")
        # id ascending inside a tie
        check([b["byp"][p] for p in ps] == sorted(ids), f"D {d} tie {ids}: ascending id order")

# ---- E: file 04 low volatility ----
LVF = load("04_lowvol.yaml")
for mo in LVF["months"]:
    d = mo["decision_date"]
    fm = FORM[d]
    b = fm["lb"]
    dj = JX[d]
    check(mo["window"] == {"anchor_session": SESS[dj - 252], "first_return_session": SESS[dj - 251], "last_return_session": d, "return_slots": 252, "closes_required": 253}, f"E {d}: window")
    check(mo["max_gap_sessions"] == 5 and mo["eligible_count"] == b["n"] and mo["leg_size_floor_0_2_N"] == b["k"], f"E {d}: params")
    reb = mo["rebalance"]
    if b["avail"]:
        check(reb == {"status": "available", "reason_code": None, "details": []}, f"E {d}: rebalance")
        check(mo["winners_long_low_vol"] == b["win"] and mo["losers_short_high_vol"] == b["los"], f"E {d}: legs")
        check(mo["middle_count"] == b["n"] - 2 * b["k"], f"E {d}: middle")
        k = b["k"]
        wb = mo["weights"]
        check_num(wb["economic_factor_spread"]["winner_weight"], F(1, k), f"E {d} econ w")
        check_num(wb["funded_research_portfolio"]["loser_weight"], F(-1, 2 * k), f"E {d} funded l")
    else:
        dets = (["BELOW_MIN_LEG_NAMES"] if b["k"] < 20 else []) + (["BELOW_MIN_TOTAL_NAMES"] if b["n"] < 100 else [])
        check(reb == {"status": "unavailable", "reason_code": "unknown", "details": sorted(dets)}, f"E {d}: unavailable encoding")
        check("winners_long_low_vol" not in mo and "weights" not in mo, f"E {d}: no legs/weights when unavailable")
    rows = {r["id"]: r for r in mo["signals"]}
    check(sorted(rows) == sorted(fm["lsig"]), f"E {d}: signal ids")
    for i, r in rows.items():
        res = fm["lv"][i]
        check_num(r["variance_sample"], res["var"], f"E {d} {i} variance")
        check_num(r["annualised_variance"], res["ann"], f"E {d} {i} annualised variance")
        check_sqrt(r["vol"], res["ann"], 1, f"E {d} {i} vol")
        check_sqrt(r["signal_negative_vol"], res["ann"], -1, f"E {d} {i} signal")
        check(r["n_valid"] == res["n"] and r["n_invalid"] == res["n_invalid"] and r["longest_gap"] == res["longest"], f"E {d} {i}: counts")
        check(res["n"] >= 240 and res["longest"] <= 5, f"E {d} {i}: eligible validity")
        check(r["pos"] == (b["pos"][i] if b["avail"] else None), f"E {d} {i}: position")
        check(isinstance(r["derivation"], str) and "variance" in r["derivation"], f"E {d} {i}: derivation")
        check(res["mean"] > -1, f"E {d} {i}: mean above -1")
    ex = {r["id"]: r for r in mo["excluded"]}
    exp_ex = {i: r for i, r in fm["lv"].items() if r["status"] == "excluded"}
    check(sorted(ex) == sorted(exp_ex), f"E {d}: excluded ids")
    for i, r in exp_ex.items():
        e = ex[i]
        check(e["reason_code"] == r["reason"] and e["details"] == r["details"], f"E {d} {i}: exclusion reason/details {e['reason_code']} {e['details']} vs {r['reason']} {r['details']}")
        check(e["n_valid"] == r["n"] and e["n_invalid"] == r["n_invalid"] and e["longest_gap"] == r["longest"], f"E {d} {i}: excluded counts")
        check(e["gap_runs"] == r["gaps"], f"E {d} {i}: gap runs")
        check(not any(k in e for k in ("variance_sample", "vol", "signal_negative_vol")), f"E {d} {i}: excluded name carries no vol (missing is never zero)")
        check(e["reason_code"] in {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"}, f"E {d} {i}: reason vocabulary")
    by_val = {}
    for i, r in ((i, r) for i, r in fm["lv"].items() if r["status"] == "eligible"):
        by_val.setdefault(r["var"], []).append(i)
    exp_tg = {tuple(sorted(ids)): v for v, ids in by_val.items() if len(ids) > 1}
    tg = {tuple(t["ids"]): t for t in mo["tie_groups"]}
    check(set(tg) == set(exp_tg), f"E {d}: tie groups {sorted(tg)} vs {sorted(exp_tg)}")
    for ids, v in exp_tg.items():
        t = tg[ids]
        ps = sorted(b["pos"][i] for i in ids)
        check_num(t["annualised_variance"], 252 * v, f"E {d} tie {ids} variance")
        check(t["positions"] == f"{ps[0]}..{ps[-1]}", f"E {d} tie {ids}: positions")
        if b["avail"]:
            check(t["straddles_long_boundary"] == (ps[0] <= b["k"] < ps[-1]) and t["straddles_short_boundary"] == (ps[0] <= b["n"] - b["k"] < ps[-1]), f"E {d} tie {ids}: boundary flags")
        check([b["byp"][p] for p in ps] == sorted(ids), f"E {d} tie {ids}: ascending id order")

# analytic cross-checks of the families (hand formulas, independent of the brute force above)
for d in DECISIONS:
    fm = FORM[d]
    dj = JX[d]
    f = MONTH[dj]
    for sid, meta in META.items():
        fam = meta["family"]
        if fam["kind"] == "OSC" and not meta["dividends"] and not meta["zero_ohlc_rows"] and not meta["absent_rows"] and meta["first_row"] == "2023-01-30" and meta["last_row"] == "2024-05-31" \
                and sid in fm["msig"] and meta["group"] in ("CORE", "FINANCIAL_FLAG", "TIE_CLONES_QT", "TIE_CLONES_QU", "LV_BOUNDARY", "LV_GAP_FROM_D3", "WP8_SPLIT"):
            P0, s = fam["P0"], fam["s"]
            analytic = F(P0 + s * (f - 1), P0 + s * (f - 12)) - 1
            check(fm["msig"][sid] == analytic, f"D analytic: momentum signal of {sid} at {d}: {fm['msig'][sid]} vs (P0+s(f-1))/(P0+s(f-12))-1 = {analytic}")
# analytic variance of a plain OSC name: within-month returns are +1/100 and -1/101; boundary returns x_(k+1)(100+b)/(100 x_k) - 1
for d in ("2024-01-31", "2024-02-29"):
    dj = JX[d]
    for sid in ("K001", "K002", "K003", "QT01", "QT03"):
        meta = META[sid]
        fam = meta["family"]
        rets = []
        for j in range(dj - 251, dj + 1):
            k, kp = MONTH[j], MONTH[j - 1]
            b, bp = (ME[k] - j) % 2, (ME[kp] - (j - 1)) % 2
            xk, xp = fam["P0"] + fam["s"] * k, fam["P0"] + fam["s"] * kp
            rets.append(F(xk * (100 + b), xp * (100 + bp)) - 1)
        n = len(rets)
        mean = sum(rets, F(0)) / n
        var = sum(((x - mean) ** 2 for x in rets), F(0)) / (n - 1)
        check(FORM[d]["lv"][sid]["var"] == var, f"E analytic: variance of {sid} at {d}")
        same_month = [r for r in rets if r in (F(1, 100), F(-1, 101))]
        check(len(same_month) > 200, f"E analytic: {sid} has mostly the two within-month return values ({len(same_month)} of 252)")

# ---- F: file 05 academic returns ----
ACAD = load("05_academic_returns.yaml")
check(len(ACAD["series"]) == 8, "F: eight series entries (four dates, two factors)")
for ent in ACAD["series"]:
    d, fac = ent["decision_date"], ent["factor"]
    fm = FORM[d]
    b = fm["mb"] if fac == "momentum" else fm["lb"]
    check(ent["path"] == "ACADEMIC_CLOSE_TO_CLOSE_GROSS" and ent["holding_month"] == LABEL[MONTH[JX[d]] + 1], f"F {fac} {d}: path / month")
    check(isinstance(ent["derivation"], str) and len(ent["derivation"]) > 20, f"F {fac} {d}: derivation")
    if not b["avail"]:
        dets = (["BELOW_MIN_LEG_NAMES"] if b["k"] < 20 else []) + (["BELOW_MIN_TOTAL_NAMES"] if b["n"] < 100 else [])
        check(ent["status"] == "MISSING" and ent["reason_code"] == "unknown" and ent["details"] == sorted(dets), f"F {fac} {d}: MISSING month encoding")
        check(ent["economic_factor_spread"] is None and ent["funded_research_portfolio"] is None, f"F {fac} {d}: a missing month carries no number (never zero)")
        continue
    k = b["k"]
    check(ent["status"] == "available" and ent["winners"] == b["win"] and ent["losers"] == b["los"] and ent["leg_size"] == k, f"F {fac} {d}: legs")
    members = {m["id"]: m for m in ent["winner_members"] + ent["loser_members"]}
    check(sorted(members) == sorted(b["win"] + b["los"]), f"F {fac} {d}: member ids")
    terminal, stale = [], []
    for i in b["win"] + b["los"]:
        h = HOLD[(d, i)]
        m = members[i]
        check(m["kind"] == h["kind"], f"F {fac} {d} {i}: kind {m['kind']} vs {h['kind']}")
        check(F(m["start_close"]) == h["start"], f"F {fac} {d} {i}: start close")
        check(isinstance(m["derivation"], str) and len(m["derivation"]) > 20, f"F {fac} {d} {i}: member derivation")
        if h["kind"] == "regular":
            check_num(m["r"], h["r"], f"F {fac} {d} {i} r")
            check(F(m["end_close"]) == h["end"] and F(m["dividends"]) == h["div"], f"F {fac} {d} {i}: end close / dividends")
        elif h["kind"] == "stale_mark":
            stale.append(i)
            check_num(m["r"], h["r"], f"F {fac} {d} {i} stale r")
            check(m["stale"] is True and m["last_valid_session"] == h["last"] and F(m["last_valid_close"]) == h["last_close"] and F(m["dividends_before"]) == h["div"], f"F {fac} {d} {i}: stale mark fields")
            check(m["missing_reason_at_month_end"] == h["reason"] and h["reason"] in ("no_trade", "unknown"), f"F {fac} {d} {i}: stale reason")
        else:
            terminal.append(i)
            check([s["recovery_fraction"] for s in m["scenarios"]] == ["1.0", "0.7", "0.0"] and [s["recovery_fraction_exact"] for s in m["scenarios"]] == ["1", "7/10", "0"], f"F {fac} {d} {i}: scenario labels")
            for sc, rho in zip(m["scenarios"], ("1", "7/10", "0")):
                check_num(sc["r"], h["scen"][rho], f"F {fac} {d} {i} scenario {rho}")
            check(m["last_valid_session"] == h["last"] and F(m["last_valid_close"]) == h["last_close"] and m["missing_reason_at_month_end"] == "terminated" == h["reason"], f"F {fac} {d} {i}: terminal fields")
    check(ent["stale_mark_ids"] == stale and ent["stale_mark_count"] == len(stale), f"F {fac} {d}: stale mark counts")
    check(ent["terminal_event_ids"] == terminal and ent["terminal_event_count"] == len(terminal), f"F {fac} {d}: terminal counts")
    if not terminal:
        rh = sum((HOLD[(d, i)]["r"] for i in b["win"]), F(0)) / k
        rl = sum((HOLD[(d, i)]["r"] for i in b["los"]), F(0)) / k
        check(ent["headline_available"] is True, f"F {fac} {d}: headline available")
        check_num(ent["R_high"], rh, f"F {fac} {d} R_high")
        check_num(ent["R_low"], rl, f"F {fac} {d} R_low")
        check_num(ent["economic_factor_spread"], rh - rl, f"F {fac} {d} economic")
        check_num(ent["funded_research_portfolio"], (rh - rl) / 2, f"F {fac} {d} funded")
        check(F(ent["funded_research_portfolio"]["fraction"]) * 2 == F(ent["economic_factor_spread"]["fraction"]), f"F {fac} {d}: funded = economic / 2")
        check("scenarios" not in ent, f"F {fac} {d}: no scenarios without a terminal event")
    else:
        check(ent["headline_available"] is False and "R_high" not in ent and "economic_factor_spread" not in ent, f"F {fac} {d}: NO headline when a terminal exposure is unresolved (D55)")
        check([s["recovery_fraction"] for s in ent["scenarios"]] == ["1.0", "0.7", "0.0"] and [s["recovery_fraction_exact"] for s in ent["scenarios"]] == ["1", "7/10", "0"], f"F {fac} {d}: scenario list")
        for sc, rho in zip(ent["scenarios"], ("1", "7/10", "0")):
            def rr(i, rho=rho):
                h = HOLD[(d, i)]
                return h["scen"][rho] if h["kind"] == "terminal" else h["r"]
            rh = sum((rr(i) for i in b["win"]), F(0)) / k
            rl = sum((rr(i) for i in b["los"]), F(0)) / k
            check_num(sc["R_high"], rh, f"F {fac} {d} {rho} R_high")
            check_num(sc["R_low"], rl, f"F {fac} {d} {rho} R_low")
            check_num(sc["economic_factor_spread"], rh - rl, f"F {fac} {d} {rho} economic")
            check_num(sc["funded_research_portfolio"], (rh - rl) / 2, f"F {fac} {d} {rho} funded")
        for aw in ent["affected_weights"]:
            sgn = 1 if aw["id"] in b["win"] else -1
            check_num(aw["economic_weight"], F(sgn, k), f"F {fac} {d} {aw['id']} econ weight")
            check_num(aw["funded_weight"], F(sgn, 2 * k), f"F {fac} {d} {aw['id']} funded weight")
        check([a["id"] for a in ent["affected_weights"]] == terminal, f"F {fac} {d}: affected weights ids")
# the scenarios are monotone in the recovery fraction (a sanity check of the exposure)
for ent in ACAD["series"]:
    if ent.get("scenarios"):
        ec = [F(s["economic_factor_spread"]["fraction"]) for s in ent["scenarios"]]
        check(ec[0] < ec[1] < ec[2] or ec[0] > ec[1] > ec[2], f"F {ent['factor']} {ent['decision_date']}: scenario spreads monotone")

# ---- G: file 01 counts and distributions ----
CNT = load("01_counts_and_distributions.yaml")
for mo in CNT["months"]:
    d = mo["decision_date"]
    fm = FORM[d]
    U = [i for i, r in fm["w"].items() if r["in_U"]]
    base = {i: r for i, r in fm["w"].items() if not r["in_U"]}
    n8 = [i for i in U if fm["w"][i]["eligible"]]
    check(mo["U"]["count"] == len(U) and mo["securities_in_file"] == len(META), f"G {d}: U")
    check(mo["base_exclusions_outside_U"]["count"] == len(base), f"G {d}: base exclusion count")
    by = {}
    for r in base.values():
        by[r["base"]] = by.get(r["base"], 0) + 1
    check(mo["base_exclusions_outside_U"]["by_reason"] == dict(sorted(by.items())), f"G {d}: base by reason")
    got = {x["id"]: (x["reason_code"], x["data_level_reason"], x["detail"]) for x in mo["base_exclusions_outside_U"]["ids"]}
    check(got == {i: (r["base"], r["base_data"][0] if r["base_data"] else None, r["base_data"][1] if r["base_data"] else None) for i, r in base.items()}, f"G {d}: base ids")
    s8 = mo["wp8_screens"]
    sf = [i for i in U if not fm["w"][i]["eligible"]]
    check(s8["post_screen_count"] == len(n8) and s8["screen_failures"] == len(sf), f"G {d}: post-screen count")
    check_num(s8["fraction_excluded_post_screen"], F(len(sf), len(U)), f"G {d} post-screen fraction")
    prim, inc = {}, {}
    for i in sf:
        prim[fm["w"][i]["primary"]] = prim.get(fm["w"][i]["primary"], 0) + 1
        for c in fm["w"][i]["failing"]:
            inc[c] = inc.get(c, 0) + 1
    check(s8["primary_reason_breakdown"] == dict(sorted(prim.items())) and sum(prim.values()) == len(sf), f"G {d}: primary breakdown")
    check(s8["incidence_by_reason"] == dict(sorted(inc.items())), f"G {d}: incidence")
    fin_bank = sum(1 for i in U if META[i]["financial_class"] == "bank")
    fin_ins = sum(1 for i in U if META[i]["financial_class"] == "insurer")
    check(mo["financial_flags"]["in_U"] == {"bank": fin_bank, "insurer": fin_ins}, f"G {d}: financial flags in U")
    check(mo["financial_flags"]["in_post_screen_N"] == {"bank": sum(1 for i in n8 if META[i]["financial_class"] == "bank"), "insurer": sum(1 for i in n8 if META[i]["financial_class"] == "insurer")}, f"G {d}: financial flags in N")
    for fac, key, res in (("momentum", "mb", fm["mom"]), ("lowvol", "lb", fm["lv"])):
        blk = fm[key]
        c = mo[fac]
        check(c["eligible_count"] == blk["n"] and c["leg_size_floor_0_2_N"] == blk["k"], f"G {d} {fac}: N and k")
        check_num(c["fraction_excluded"], F(len(U) - blk["n"], len(U)), f"G {d} {fac} fraction_excluded")
        sig_ex = {i: r for i, r in res.items() if r["status"] == "excluded"}
        check(c["signal_exclusions"]["count"] == len(sig_ex) and c["signal_exclusions"]["ids"] == sorted(sig_ex), f"G {d} {fac}: signal exclusions")
        codes = {}
        for r in sig_ex.values():
            codes[r["reason"]] = codes.get(r["reason"], 0) + 1
        check(c["signal_exclusions"]["by_reason_code"] == dict(sorted(codes.items())), f"G {d} {fac}: by reason")
        det = {}
        for r in sig_ex.values():
            for x in ([ "MISSING_RETURN_IN_WINDOW"] if fac == "momentum" else r["details"]):
                det[x] = det.get(x, 0) + 1
        check(c["signal_exclusions"]["by_detail"] == dict(sorted(det.items())), f"G {d} {fac}: by detail")
        check(len(U) - blk["n"] == len(sf) + len(sig_ex), f"G {d} {fac}: U - N = screen failures + signal exclusions")
        # holding-month event counts
        he = c["holding_month_events"]
        if blk["avail"]:
            st = [i for i in blk["win"] + blk["los"] if HOLD[(d, i)]["kind"] == "stale_mark"]
            te = [i for i in blk["win"] + blk["los"] if HOLD[(d, i)]["kind"] == "terminal"]
        else:
            st, te = [], []
        check(he["stale_mark_ids"] == st and he["stale_mark_count"] == len(st) and he["terminal_event_ids"] == te and he["terminal_event_count"] == len(te), f"G {d} {fac}: event counts")
        # distribution
        sd = c["signal_distribution"]
        if fac == "momentum":
            vals = sorted(fm["msig"].values())
            n = len(vals)
            med = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
            check(sd["count"] == n, f"G {d} momentum: distribution count")
            check_num(sd["min"], vals[0], f"G {d} momentum min")
            check_num(sd["max"], vals[-1], f"G {d} momentum max")
            check_num(sd["median"], med, f"G {d} momentum median")
        else:
            sq = sorted(r["ann"] for r in fm["lv"].values() if r["status"] == "eligible")
            n = len(sq)
            check(sd["count"] == n, f"G {d} lowvol: distribution count")
            check_sqrt(sd["signal_min"], sq[-1], -1, f"G {d} lowvol signal_min")
            check_sqrt(sd["signal_max"], sq[0], -1, f"G {d} lowvol signal_max")
            if n % 2:
                check_sqrt(sd["signal_median"], sq[n // 2], -1, f"G {d} lowvol median")
            av = sd["annualised_variance_distribution"]
            check(av["count"] == n, f"G {d} lowvol: variance distribution count")
            check_num(av["min"], sq[0], f"G {d} lowvol variance min")
            check_num(av["max"], sq[-1], f"G {d} lowvol variance max")
            check_num(av["median"], sq[n // 2] if n % 2 else (sq[n // 2 - 1] + sq[n // 2]) / 2, f"G {d} lowvol variance median")
            if n % 2 == 0:
                check_sqrt(sd["signal_median_middle_values"][0], sq[n // 2 - 1], -1, f"G {d} lowvol median a")
                check_sqrt(sd["signal_median_middle_values"][1], sq[n // 2], -1, f"G {d} lowvol median b")
                mean = (Decimal(sq[n // 2 - 1].numerator) / Decimal(sq[n // 2 - 1].denominator)).sqrt() + (Decimal(sq[n // 2].numerator) / Decimal(sq[n // 2].denominator)).sqrt()
                mean /= 2
                got = Decimal(sd["signal_median_decimal"])
                check(abs(got + mean) <= Decimal(10) ** (mean.adjusted() - 23), f"G {d} lowvol median decimal")
        check(isinstance(sd["derivation"], str), f"G {d} {fac}: distribution derivation")
        check(c["open_cases_no_valid_formation_close"]["count"] == 0 and all(usable(FULL, i, JX[d]) for i in U), f"G {d} {fac}: no open case without a formation close")
tab = {t["decision_date"]: t for t in CNT["count_table"]}
for d in DECISIONS:
    fm = FORM[d]
    t = tab[d]
    check(t["U"] == sum(1 for r in fm["w"].values() if r["in_U"]) and t["momentum_N"] == fm["mb"]["n"] and t["lowvol_N"] == fm["lb"]["n"]
          and t["momentum_available"] == fm["mb"]["avail"] and t["lowvol_available"] == fm["lb"]["avail"], f"G {d}: count table")

# ---- H: prefix-versus-full, perturbation, permutation ----
PRE = load("06_prefix_vs_full.yaml")
check(PRE["decision_dates"] == DECISIONS, "H: decision dates listed in file 06")
for d in DECISIONS:
    dj = JX[d]
    trunc = {sid: {j: r for j, r in rows.items() if j <= dj} for sid, rows in RAW.items()}
    # variant a: the split table of the full file is supplied
    pre_form = formation(Data(trunc, limit=dj), d, SPLITS)  # the guard raises on any read beyond d
    check(canon(pre_form) == canon(FORM[d]), f"H {d}: prefix run differs from the full run (variant a)")
    # extreme later values do not change anything
    pert = {}
    for sid, rows in RAW.items():
        nr = dict(rows)
        for j in range(dj + 1, NS):
            nr[j] = (F(1000000), 1, None)
        pert[sid] = nr
    check(canon(formation(Data(pert, limit=dj), d, SPLITS)) == canon(FORM[d]), f"H {d}: perturbation of later data changed the formation")
    # permutation invariance (shuffled and reversed id order)
    rnd = random.Random(20261005)
    ids = sorted(RAW)
    rev = list(reversed(ids))
    shuf = ids[:]
    rnd.shuffle(shuf)
    for order in (rev, shuf):
        check(canon(formation(Data(RAW, ids_order=order), d, SPLITS)) == canon(FORM[d]), f"H {d}: input order changed the formation")
# variant b: no split table (what a truncated file without the later evidence would give at D1); only SPL1 / SPL2 may differ and only at D1
nosplit = formation(Data({sid: {j: r for j, r in rows.items() if j <= JX["2024-01-31"]} for sid, rows in RAW.items()}, limit=JX["2024-01-31"]), "2024-01-31", {})
diff = [i for i in META if canon(nosplit)["w"][i] != canon(FORM["2024-01-31"])["w"][i]]
check(sorted(diff) == ["SPL1", "SPL2"], f"H: without split evidence only SPL1 and SPL2 differ at D1, got {diff}")
for d in DECISIONS[1:]:
    dj = JX[d]
    nos = formation(Data({sid: {j: r for j, r in rows.items() if j <= dj} for sid, rows in RAW.items()}, limit=dj), d, {})
    check(canon(nos) == canon(FORM[d]), f"H {d}: with every split already effective, the run without split evidence is identical")
check(PRE["exception_split_evidence"]["names"] == ["SPL1", "SPL2"] and PRE["exception_split_evidence"]["dates"] == ["2024-01-31"], "H: file 06 exception")

# ---- I: structure ----
def walk(node, path="", has=False, out=None):
    if out is None:
        out = []
    if isinstance(node, dict):
        here = has or any("derivation" in str(k) for k in node)
        if ("fraction" in node and "decimal" in node) or ("exact_square" in node and "decimal" in node):
            out.append((path, here))
            return out
        for k, v in node.items():
            walk(v, f"{path}/{k}", here, out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk(v, f"{path}[{i}]", has, out)
    return out


for name in ("01_counts_and_distributions.yaml", "02_wp8_gate.yaml", "03_momentum.yaml", "04_lowvol.yaml", "05_academic_returns.yaml"):
    doc = load(name)
    nums = walk(doc)
    check(len(nums) > 0, f"I {name}: carries numbers")
    bad = [p for p, h in nums if not h]
    check(not bad, f"I {name}: {len(bad)} numbers without a derivation on any ancestor, e.g. {bad[:3]}")
    text = open(os.path.join(HERE, name), encoding="utf-8").read()
    check("NaN" not in text and ".nan" not in text and "Infinity" not in text, f"I {name}: no NaN or infinity")
VOCAB = {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"}
for d in DECISIONS:
    for r in FORM[d]["mom"].values():
        if r["status"] == "excluded":
            check(r["reason"] in VOCAB, "I: momentum reason vocabulary")
    for r in FORM[d]["lv"].values():
        if r["status"] == "excluded":
            check(r["reason"] in VOCAB, "I: low-vol reason vocabulary")
# worked examples (calculator values; printed in SCHEMA.md section 6)
we = []
D1_, D2_, D3_, D4_ = DECISIONS
w1 = FORM[D1_]["w"]["SPL1"]["price"]
we.append(("SPL1 D1 raw 8.00 band 0.01 [7.99, 8.01] pass", (w1["raw"], w1["band"], w1["lo"], w1["hi"], w1["status"]) == (F(8), F(1, 100), F(799, 100), F(801, 100), "pass")))
w2 = FORM[D2_]["w"]["SPL1"]["price"]
we.append(("SPL1 D2 raw 4.00 band 0.005 fail", (w2["raw"], w2["band"], w2["status"]) == (F(4), F(1, 200), "fail")))
we.append(("SPL2 D1: effective 2024-02-05 is 3 sessions after D1, uncertain from 2024-01-22", JX["2024-02-05"] - JX[D1_] == 3 and SPLITS["SPL2"]["uncertain_from_date"] == "2024-01-22" and SPLITS["SPL2"]["date_uncertainty_rows"] == 10))
we.append(("VOLA/VOLB/VOLC middle values", [(FORM[D1_]["w"][i]["dv"]["x30"], FORM[D1_]["w"][i]["dv"]["x31"], FORM[D1_]["w"][i]["dv"]["median"]) for i in ("VOLA", "VOLB", "VOLC")]
                                      == [(F(999990), F(1000000), F(999995)), (F(999990), F(1000010), F(1000000)), (F(1000000), F(1000010), F(1000005))]))
we.append(("K001 (P0 127, s 3): signal D1 = 139... (127+36)/(127+3)-1 = 33/130, D2 = 33/133", META["K001"]["family"] == {"kind": "OSC", "c": 1, "P0": 127, "s": 3}
           and FORM[D1_]["msig"]["K001"] == F(33, 130) and FORM[D2_]["msig"]["K001"] == F(33, 133)))
h1 = HOLD[(D1_, "HLT1")]
we.append(("HLT1 D1: start 171.00, last valid 2024-02-26 close 177.76, dividend 0.50, r = 7.26/171 = 121/2850",
           (h1["start"], h1["last"], h1["last_close"], h1["div"], h1["r"]) == (F(171), "2024-02-26", F(4444, 25), F(1, 2), F(121, 2850))))
t1 = HOLD[(D1_, "TRM1")]
we.append(("TRM1 D1: start 42.00, last valid 2024-02-16 close 37.00, scenarios -5/42, -23/60, -1",
           (t1["start"], t1["last"], t1["last_close"], t1["scen"]["1"], t1["scen"]["7/10"], t1["scen"]["0"]) == (F(42), "2024-02-16", F(37), F(-5, 42), F(-23, 60), F(-1))))
we.append(("FL01 and FL02 vol exactly 0 at every date, momentum 0", all(FORM[d]["lv"][i]["var"] == 0 and FORM[d]["msig"][i] == 0 for d in DECISIONS for i in ("FL01", "FL02"))))
we.append(("QT clones: identical exact variance and momentum at every date", all(len({FORM[d]["lv"][f"QT0{n}"]["var"] for n in (1, 2, 3, 4)}) == 1 and len({FORM[d]["msig"][f"QT0{n}"] for n in (1, 2, 3, 4)}) == 1 for d in DECISIONS)))
we.append(("D4: N = 104 gives k = floor(20.8) = 20 (round and ceil would give 21)", FORM[D4_]["mb"]["n"] == 104 and FORM[D4_]["mb"]["k"] == 20 and 104 // 5 == 20))
# closed-form extremes of the momentum distribution (hand derivation: (P0 + s (f-1))/(P0 + s (f-12)) - 1 for the extreme OSC names)
HAND_EXT = {D1_: (F(-55, 102), F(55, 111)), D2_: (F(-55, 98), F(55, 117)), D3_: (F(-55, 93), F(55, 122))}
for d, (lo_, hi_) in HAND_EXT.items():
    vals = sorted(FORM[d]["msig"].values())
    we.append((f"momentum distribution min/max at {d} equal the hand closed forms {lo_} and {hi_}", (vals[0], vals[-1]) == (lo_, hi_)))
we.append(("momentum minimum at D4 is TRM2 (108, -5): (108 - 75)/(108 - 20) - 1 = -55/88", min(FORM[D4_]["msig"].values()) == F(-55, 88) and FORM[D4_]["mb"]["byp"][104] == "TRM2"))
for label, ok in we:
    check(ok, f"I: worked example failed: {label}")

# coverage of the required scenarios (so that a future edit cannot silently drop one)
need = []
f1, f2, f3, f4 = (FORM[d] for d in DECISIONS)
need.append(("momentum available at D1 and unavailable (N<100) at D2", f1["mb"]["avail"] and not f2["mb"]["avail"] and f2["mb"]["n"] == 99))
need.append(("low-vol unavailable (N=99) at D3 while momentum is available", f3["mb"]["avail"] and not f3["lb"]["avail"] and f3["lb"]["n"] == 99))
need.append(("price below 5 on the raw close (PX499)", "price_below_min" in f1["w"]["PX499"]["failing"]))
need.append(("later split makes an adjusted-below-5 name eligible at D1 (SPL1)", f1["w"]["SPL1"]["eligible"] and f1["w"]["SPL1"]["price"]["raw"] == 8 and f2["w"]["SPL1"]["primary"] == "price_below_min"))
need.append(("date-uncertain split (SPL2)", f1["w"]["SPL2"]["primary"] == "price_split_date_uncertain"))
need.append(("dollar-volume window incomplete (INC1, INC2)", f1["w"]["INC1"]["primary"] == "dollar_volume_window_incomplete" and f1["w"]["INC2"]["primary"] == "dollar_volume_window_incomplete" and f3["w"]["INC1"]["eligible"]))
need.append(("median 999,995 fails, 1,000,000 passes", f1["w"]["VOLA"]["primary"] == "dollar_volume_below_min" and f1["w"]["VOLA"]["dv"]["median"] == 999995 and f1["w"]["VOLB"]["eligible"] and f1["w"]["VOLB"]["dv"]["median"] == 1000000))
need.append(("stale mark on a D1 momentum winner (HLT1) and terminal event on a loser (TRM1)", HOLD[("2024-01-31", "HLT1")]["kind"] == "stale_mark" and HOLD[("2024-01-31", "TRM1")]["kind"] == "terminal" and "HLT1" in f1["mb"]["win"] and "TRM1" in f1["mb"]["los"]))
need.append(("240-observation boundary (B240 eligible, B239 excluded at D1 and eligible at D2)", f1["lv"]["B240"]["n"] == 240 and f1["lv"]["B239"]["status"] == "excluded" and f1["lv"]["B239"]["n"] == 239 and f2["lv"]["B239"]["n"] == 240))
need.append(("gap 6 excluded, gap 5 eligible", f1["lv"]["G006"]["longest"] == 6 and f1["lv"]["G006"]["status"] == "excluded" and f1["lv"]["G005"]["longest"] == 5 and f1["lv"]["G005"]["status"] == "eligible"))
need.append(("exact variance tie broken by id across the long boundary (QT01/QT02 in, QT03/QT04 out)", {"QT01", "QT02"} <= set(f1["lb"]["win"]) and not ({"QT03", "QT04"} & set(f1["lb"]["win"])) and f1["lv"]["QT01"]["var"] == f1["lv"]["QT04"]["var"]))
need.append(("zero-variance exact ties FL01 FL02 PX501 VOLB VOLC occupy positions 1..5", [f1["lb"]["byp"][p] for p in range(1, 6)] == ["FL01", "FL02", "PX501", "VOLB", "VOLC"]))
need.append(("momentum tie across the winner boundary (QU01 in, QU02/QU03 out)", "QU01" in f1["mb"]["win"] and not ({"QU02", "QU03"} & set(f1["mb"]["win"]))))
need.append(("terminal in D4 momentum and low-vol legs (TRM2)", HOLD[("2024-04-30", "TRM2")]["kind"] == "terminal"))
for label, ok in need:
    check(ok, f"I: required scenario missing: {label}")

# ----------------------------------------------------------------------------------------------------------------
print(f"verify_oracle (runner): {CHECKS} checks")
if FAILURES:
    print(f"FAILED: {len(FAILURES)} failures")
    for m in FAILURES[:60]:
        print("  -", m)
    sys.exit(1)
print("OK: every expected value, count, ranking, leg, return and the prefix / perturbation / permutation checks agree with the independent re-derivation")
