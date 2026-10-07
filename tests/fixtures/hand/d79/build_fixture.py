#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""GENERATOR of the D79 (price discontinuity) hand fixtures.  Stdlib + PyYAML only; imports no project code.

It writes bars.csv, probes_bars.csv and the YAML files 00-07 with exact Fraction arithmetic.  The independent re-derivation
(`verify_oracle.py`, a SEPARATE implementation written in a different style) reads only bars.csv, probes_bars.csv and
00_inputs.yaml and must agree with every number written here.  Kept for re-derivation; not a test dependency.

Usage:  python3 build_fixture.py            (writes the files next to this script)
        python3 build_fixture.py --explore  (prints diagnostics only)
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import os
import sys
from decimal import Decimal, getcontext, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
getcontext().prec = 80

# ----------------------------------------------------------------------------------------------------------------------
# calendar (NYSE full-day closures regenerated from rules)
# ----------------------------------------------------------------------------------------------------------------------

def nth_weekday(y, m, wd, n):
    d = dt.date(y, m, 1)
    d += dt.timedelta(days=(wd - d.weekday()) % 7)
    return d + dt.timedelta(days=7 * (n - 1))


def last_weekday(y, m, wd):
    d = dt.date(y + (m == 12), (m % 12) + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - wd) % 7)


def easter(y):
    a = y % 19; b, c = divmod(y, 100); d, e = divmod(b, 4); f = (b + 8) // 25; g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30; i, k = divmod(c, 4); l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451; mo = (h + l - 7 * m + 114) // 31; da = (h + l - 7 * m + 114) % 31 + 1
    return dt.date(y, mo, da)


def observed(d):
    if d.weekday() == 5:
        return d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def closures(y):
    out = set()
    ny = dt.date(y, 1, 1)
    if ny.weekday() != 5:          # a Saturday 1 January does not close the Friday before
        out.add(observed(ny))
    out |= {nth_weekday(y, 1, 0, 3), nth_weekday(y, 2, 0, 3), easter(y) - dt.timedelta(days=2),
            last_weekday(y, 5, 0), observed(dt.date(y, 6, 19)), observed(dt.date(y, 7, 4)),
            nth_weekday(y, 9, 0, 1), nth_weekday(y, 11, 3, 4), observed(dt.date(y, 12, 25))}
    return out


PUBLISHED = {2023: ['2023-01-02', '2023-01-16', '2023-02-20', '2023-04-07', '2023-05-29', '2023-06-19', '2023-07-04', '2023-09-04', '2023-11-23', '2023-12-25'],
             2024: ['2024-01-01', '2024-01-15', '2024-02-19', '2024-03-29', '2024-05-27', '2024-06-19', '2024-07-04', '2024-09-02', '2024-11-28', '2024-12-25']}
HOL = {y: sorted(closures(y)) for y in (2023, 2024)}
for y in (2023, 2024):
    assert [d.isoformat() for d in HOL[y]] == PUBLISHED[y], y
ALLHOL = set(HOL[2023]) | set(HOL[2024])

START, END = dt.date(2023, 1, 30), dt.date(2024, 5, 31)
SESS = []
_d = START
while _d <= END:
    if _d.weekday() < 5 and _d not in ALLHOL:
        SESS.append(_d)
    _d += dt.timedelta(days=1)
JOF = {d: j for j, d in enumerate(SESS)}
assert len(SESS) == 337


def iso(d):
    return d.isoformat()


def D(s):
    return dt.date.fromisoformat(s)


def mon_idx(d):
    return (d.year - 2023) * 12 + d.month          # 2023-01 -> 1


ME = {}                                             # month index -> month-end session index j
for _j, _d in enumerate(SESS):
    ME[mon_idx(_d)] = _j                            # last overwrite = last session of the month
DEC = [('D1', D('2024-01-31')), ('D2', D('2024-02-29')), ('D3', D('2024-03-28')), ('D4', D('2024-04-30'))]
for _n, _d in DEC:
    assert ME[mon_idx(_d)] == JOF[_d]               # each decision date is the last session of its month


def sess_before(d, n):
    return SESS[JOF[d] - n]


# ----------------------------------------------------------------------------------------------------------------------
# the synthetic world
# ----------------------------------------------------------------------------------------------------------------------
SECS = []        # main world
PROBES = []      # probe world (function-level only, never ranked)
SPLITS = []      # accepted split events (injected, runner U-R2)


def add(lst, id, group, kind, note, vol_even, **kw):
    s = dict(id=id, group=group, kind=kind, note=note, vol_even=vol_even, shifts=[], first_row=iso(START), zero_rows={}, absent_rows=[], P0=None, s=None, flat_cents=None, roles={})
    s.update(kw)
    lst.append(s)
    return s


def add_split(sec_id, eff, factor, u):
    eff_d = D(eff)
    SPLITS.append(dict(id=sec_id, effective_date=eff, factor=factor, kind='forward_split', status='accepted', date_uncertainty_rows=u,
                       uncertain_from_date=iso(sess_before(eff_d, u))))


# ---- core: STEP names (month-constant close x_m = P0 + s m dollars, m = 1 for 2023-01) ----
_core_s = [-5, -4, -3, -2, -1, 1, 2, 3, 4, 5]
_n = 0
for _s in _core_s:
    for _i in range(11):
        _n += 1
        add(SECS, 'C%03d' % _n, 'CORE', 'STEP', 'plain STEP name, no event', 200000 + 100 * _n, P0=115 + 4 * _i + (abs(_s) % 3), s=_s)
SECS.pop()          # 109 core names C001..C109 (keeps floor(0.2 N) = 23 under every reading combination)

# ---- boundary cases (flat, one level shift on 2023-09-13) ----
JD = '2023-09-13'
add(SECS, 'BND_R10', 'BOUNDARY', 'FLAT', 'ratio exactly 10 (20.00 -> 200.00): excluded', 300000, flat_cents=2000, shifts=[(JD, F(10))])
add(SECS, 'BND_R999', 'BOUNDARY', 'FLAT', 'ratio 9.99 (20.00 -> 199.80): kept', 300100, flat_cents=2000, shifts=[(JD, F(999, 100))])
add(SECS, 'BND_M10', 'BOUNDARY', 'FLAT', 'ratio exactly 1/10 (200.00 -> 20.00): excluded', 300200, flat_cents=20000, shifts=[(JD, F(1, 10))])
add(SECS, 'BND_M1001', 'BOUNDARY', 'FLAT', 'ratio 0.1001 (200.00 -> 20.02): kept', 300300, flat_cents=20000, shifts=[(JD, F(1001, 10000))])
add(SECS, 'BND_FT10', 'BOUNDARY', 'FLAT', 'float trap: 200.10/20.01 is exactly 10 but 9.999999999999998 in float64: excluded', 300400, flat_cents=2001, shifts=[(JD, F(10))])
add(SECS, 'BND_FTM10', 'BOUNDARY', 'FLAT', 'float trap: 20.17/201.70 is exactly 1/10 but 0.10000000000000002 in float64: excluded', 300500, flat_cents=20170, shifts=[(JD, F(1, 10))])

# ---- accepted splits (injected events; the adjusted close keeps the inverse-factor step: see SCHEMA U-D79-5) ----
SPL_E = '2023-07-12'
add(SECS, 'SPL_10', 'SPLIT', 'FLAT', 'accepted 10-for-1 on 2023-07-12, step 100.00 -> 10.00 on the effective date: explained, kept', 400000, flat_cents=10000, shifts=[(SPL_E, F(1, 10))])
add(SECS, 'SPL_2X', 'SPLIT', 'FLAT', 'accepted 2-for-1 on 2023-07-12, step 100.00 -> 10.00 (ratio 1/10, not 1/2): not explained, excluded', 400100, flat_cents=10000, shifts=[(SPL_E, F(1, 10))])
add(SECS, 'SPL_UP', 'SPLIT', 'FLAT', 'accepted 10-for-1 on 2023-07-12, step 10.00 -> 100.00 (ratio 10 upward): a forward split never explains a rise: excluded', 400200, flat_cents=1000, shifts=[(SPL_E, F(10))])
add_split('SPL_10', SPL_E, 10, 3)
add_split('SPL_2X', SPL_E, 2, 10)
add_split('SPL_UP', SPL_E, 10, 3)

# ---- timing cases (flat 20.00 -> 200.00, ratio exactly 10, on the stated later session) ----
def tim(id, date, note, vol):
    add(SECS, id, 'TIMING', 'FLAT', note, vol, flat_cents=2000, shifts=[(date, F(10))])

tim('TIM_LEAVE', '2023-02-14', 'jump 2023-02-14: inside every D1 window, outside every D2 window (leaves)', 310000)
tim('TIM_E0228', '2023-02-28', 'jump on the D2 low-vol anchor / first momentum month-end session 2023-02-28: pair (02-27, 02-28) is outside the D2 windows', 310100)
tim('TIM_E0301', '2023-03-01', 'jump 2023-03-01: first low-vol slot of D2, first momentum pair of D2; outside the D3 windows', 310200)
tim('TIM_E0329', '2023-03-29', 'jump 2023-03-29: first low-vol slot of D3 but BEFORE the D3 momentum month-end 2023-03-31: low-vol excluded, momentum kept at D3', 310300)
tim('TIM_D1END', '2024-01-31', 'jump ON the D1 decision session 2024-01-31 (later session = d)', 310400)
tim('TIM_AFTER', '2024-02-01', 'jump on the first session after D1 (2024-02-01): not read at D1; in the D1 holding month', 310500)

# ---- gap: 2 missing sessions between two usable closes whose ratio is 12.5 ----
add(SECS, 'GAP_J', 'GAP', 'FLAT', 'closes 20.00 to 2023-09-11; 2023-09-12 zero-OHLC row (volume 0, missing quote), 2023-09-13 no row; 2023-09-14 close 250.00 (ratio 12.5 across a 2-session gap)', 320000,
    flat_cents=2000, shifts=[('2023-09-14', F(25, 2))], zero_rows={'2023-09-12': 0}, absent_rows=['2023-09-13'])

# ---- holding-month cases (STEP names with a level shift after the decision date) ----
add(SECS, 'HLD_WIN', 'HOLDING', 'STEP', 'D1 momentum winner and low-vol short-leg name; x10 on 2024-02-13 (D1 holding month)', 330000, P0=111, s=5, shifts=[('2024-02-13', F(10))])
add(SECS, 'HLD_MID', 'HOLDING', 'STEP', 'D1 middle name in both factors; x1/10 on 2024-02-14 (D1 holding month)', 330100, P0=153, s=3, shifts=[('2024-02-14', F(1, 10))])
add(SECS, 'HLD_LOS', 'HOLDING', 'STEP', 'D3 momentum loser and low-vol short-leg name; x1/10 on 2024-04-09 (D3 holding month)', 330200, P0=111, s=-5, shifts=[('2024-04-09', F(1, 10))])

# ---- attribution (P-W4) ----
add(SECS, 'ATT_P5', 'ATTRIBUTION', 'FLAT', 'close 0.40 -> 4.00 (ratio exactly 10) on 2023-06-14: fails the $5 screen (4.00) and has a discontinuity; volume 400,000 so the dollar-volume median 1.6M passes', 400000,
    flat_cents=40, shifts=[('2023-06-14', F(10))])
add(SECS, 'ATT_P5DV', 'ATTRIBUTION', 'FLAT', 'as ATT_P5 with volume 100,000: also fails the dollar-volume median (400,000)', 100000, flat_cents=40, shifts=[('2023-06-14', F(10))])
add(SECS, 'ATT_LTD', 'ATTRIBUTION', 'FLAT', 'first row 2023-06-01 (no momentum history, leading low-vol gap) and a ratio-10 jump on 2023-09-13', 300000, flat_cents=2000, first_row='2023-06-01', shifts=[(JD, F(10))])

# ---- probe world (function-level only; reading-dependent) ----
add(PROBES, 'PRB_SPL_E1', 'PROBE', 'FLAT', 'accepted 10-for-1 effective 2023-07-12; the 100.00 -> 10.00 step is on 2023-07-11 (one session BEFORE the effective date, inside the 3-row uncertainty window)', 500000,
    flat_cents=10000, shifts=[('2023-07-11', F(1, 10))])
add(PROBES, 'PRB_SPL_BAND', 'PROBE', 'FLAT', 'accepted 10-for-1 effective 2023-07-12; step 100.05 -> 10.00 on 2023-07-12: |10 x 10.00 - 100.05| = 0.05 = 0.005 x 10 exactly (band edge)', 500100,
    flat_cents=10005, shifts=[('2023-07-12', F(1000, 10005))])
add(PROBES, 'PRB_SPL_TOL', 'PROBE', 'FLAT', 'accepted 10-for-1 effective 2023-07-12; step 100.00 -> 9.99 on 2023-07-12 (ratio 0.0999, deviation 0.10 from 1/10)', 500200,
    flat_cents=10000, shifts=[('2023-07-12', F(999, 10000))])
add(PROBES, 'PRB_GRAD', 'PROBE', 'FLAT', 'three consecutive sessions x2.2 (2023-09-13, 14, 15): no single-session ratio >= 10, cumulative 10.648', 500300,
    flat_cents=2000, shifts=[('2023-09-13', F(11, 5)), ('2023-09-14', F(11, 5)), ('2023-09-15', F(11, 5))])
add(PROBES, 'PRB_EDGEGAP', 'PROBE', 'FLAT', 'the D2 anchor close 2023-02-28 is a zero-OHLC (missing) row; 2023-02-27 close 20.00, 2023-03-01 close 200.00: the pair (02-27, 03-01) has its later close inside the D2 windows and its earlier close outside', 500400,
    flat_cents=2000, shifts=[('2023-03-01', F(10))], zero_rows={'2023-02-28': 0})
add_split('PRB_SPL_E1', SPL_E, 10, 3)
add_split('PRB_SPL_BAND', SPL_E, 10, 3)
add_split('PRB_SPL_TOL', SPL_E, 10, 3)
PROBE_SPLITS = [s for s in SPLITS if s['id'].startswith('PRB_')]
SPLITS_MAIN = [s for s in SPLITS if not s['id'].startswith('PRB_')]


# ----------------------------------------------------------------------------------------------------------------------
# bars
# ----------------------------------------------------------------------------------------------------------------------

def base_cents(sec, d):
    if sec['kind'] == 'FLAT':
        return sec['flat_cents']
    return 100 * (sec['P0'] + sec['s'] * mon_idx(d))


def build_bars(sec_list):
    """-> {id: {j: (cents, volume)}}  (absent session = no key; zero-OHLC row = cents 0)"""
    out = {}
    for sec in sec_list:
        rows = {}
        first = D(sec['first_row'])
        for j, d in enumerate(SESS):
            if d < first or iso(d) in sec['absent_rows']:
                continue
            if iso(d) in sec['zero_rows']:
                rows[j] = (0, sec['zero_rows'][iso(d)])
                continue
            mult = F(1)
            for sd, r in sec['shifts']:
                if d >= D(sd):
                    mult *= r
            c = base_cents(sec, d) * mult
            assert c.denominator == 1 and c > 0, (sec['id'], d, c)
            vol = sec['vol_even'] if j % 2 == 0 else sec['vol_even'] + 1
            rows[j] = (int(c), vol)
        out[sec['id']] = rows
    return out


def cents_str(c):
    return '%d.%02d' % (c // 100, c % 100)


def write_bars(path, bars, sec_list):
    n = 0
    with open(path, 'w', newline='') as fh:
        w = csv.writer(fh, lineterminator='\n')
        w.writerow(['id', 'session', 'close', 'volume', 'dividend'])
        for sec in sorted(sec_list, key=lambda s: s['id']):
            for j in sorted(bars[sec['id']]):
                c, v = bars[sec['id']][j]
                w.writerow([sec['id'], iso(SESS[j]), cents_str(c), v, ''])
                n += 1
    return n


BARS = build_bars(SECS)
PBARS = build_bars(PROBES)
SPLIT_OF = {}
for _e in SPLITS:
    SPLIT_OF.setdefault(_e['id'], []).append(_e)


# ----------------------------------------------------------------------------------------------------------------------
# the rule (generator version): pairs, windows, explanation, WP8, signals
# ----------------------------------------------------------------------------------------------------------------------
UP, DOWN = F(10), F(1, 10)


def usable(bars_id):
    return sorted((j, c) for j, (c, v) in bars_id.items() if c > 0)


def win_lowvol(dj):
    return dj - 252, dj


def win_mom(dj, f, mw):
    lo = ME[f - 12]
    hi = ME[f - 1] if mw == 'A' else dj
    return lo, hi


def explained(sid, jprev, cprev, j, c, splits, exd, band):
    """True iff an accepted split (E, F) explains the step: step session in [uncertain_from, E] (exd W) or == E (exd X), and
    |c x F - c_prev| <= band(F) in cents (band 'd1': 0.005 F dollars = F/2 cents; 'd2': 0.005 (F+1))."""
    for e in splits.get(sid, []):
        Ej = JOF[D(e['effective_date'])]
        lo = JOF[D(e['uncertain_from_date'])] if exd == 'W' else Ej
        if not (lo <= j <= Ej):
            continue
        Fc = e['factor']
        dev = abs(c * Fc - cprev)                         # cents
        tol = F(Fc, 2) if band in ('d1', 'd1s') else F(Fc + 1, 2)
        ok = dev < tol if band == 'd1s' else dev <= tol
        if ok:
            return True
    return False


def disc_pairs(bars_id, sid, lo, hi, gp='U', edge='both', splits=None, exd='X', band='d1'):
    """all pairs of consecutive USABLE closes with ratio >= 10 or <= 1/10 that lie in the window [lo, hi] of sessions.
    gp U: consecutive usable closes; Ad: only adjacent sessions.  edge both: both closes in the window; later: only the later close."""
    splits = splits if splits is not None else {}
    u = usable(bars_id)
    out = []
    for (jp, cp), (j, c) in zip(u, u[1:]):
        if gp == 'Ad' and j - jp != 1:
            continue
        if edge == 'both':
            if not (lo <= jp and j <= hi):
                continue
        else:
            if not (lo <= j <= hi):
                continue
        r = F(c, cp)
        if r >= UP or r <= DOWN:
            out.append(dict(jprev=jp, j=j, cprev=cp, c=c, ratio=r, explained=explained(sid, jp, cp, j, c, splits, exd, band)))
    return out


def unexplained(pairs):
    return [p for p in pairs if not p['explained']]


def missing_reason(bars_id, first_row_j, j):
    """data-level reason of a session without a usable close (WP8 W10, P-W7, D64)"""
    if j < first_row_j:
        return 'pre_listing', None
    if j in bars_id:
        c, v = bars_id[j]
        if c == 0:
            return ('no_trade', None) if v == 0 else ('unknown', 'zero_ohlc_with_positive_volume')
    return 'unknown', 'row_absent_interior'


def first_row_j(bars_id):
    return min(bars_id)


# ---- WP8 ----
def wp8_record(sid, bars_id, dj, splits):
    rec = dict(id=sid, in_U=True, base_exclusion=None)
    c_d = bars_id.get(dj, (0, 0))[0]
    if c_d <= 0:
        rec['in_U'] = False
        rec['base_exclusion'] = 'no_quote_on_formation_session'
        return rec
    # price: factor of accepted splits whose effective date is strictly after d
    Fc = 1
    for e in splits.get(sid, []):
        if JOF[D(e['effective_date'])] > dj:
            Fc *= e['factor']
    raw = F(c_d, 100) * Fc
    band = F(5, 1000) * Fc
    low, high = raw - band, raw + band
    price_status = 'pass' if low >= 5 else ('fail' if high < 5 else 'straddles')
    rec.update(close=F(c_d, 100), cumulative_factor=Fc, raw_close=raw, band=band, band_low=low, band_high=high, price_status=price_status)
    # dollar volume: 60 sessions ending at d, all must be usable (D48)
    window = list(range(dj - 59, dj + 1))
    dv, missing = [], []
    for j in window:
        c, v = bars_id.get(j, (0, 0))
        if c > 0:
            dv.append(F(c, 100) * v)
        else:
            missing.append(j)
    rec['dv_n_usable'] = len(dv)
    if missing:
        rec['dv_status'] = 'unavailable'
        rec['dv_median'] = None
    else:
        s = sorted(dv)
        med = (s[29] + s[30]) / 2
        rec.update(dv_status='available', dv_x30=s[29], dv_x31=s[30], dv_median=med)
    failing = []
    if price_status == 'fail':
        failing.append('price_below_min')
    elif price_status == 'straddles':
        failing.append('price_band_straddles_5usd')
    if rec['dv_status'] == 'unavailable':
        failing.append('dollar_volume_window_incomplete')
    elif rec['dv_median'] < 1000000:
        failing.append('dollar_volume_below_min')
    rec['failing_reasons'] = failing
    rec['primary_reason'] = failing[0] if failing else None
    rec['eligible'] = not failing
    return rec


# ---- momentum validity / signal ----
def mom_history(bars_id, f):
    """-> (valid, missing list [(m, j, reason, detail)], closes list or None)"""
    frj = first_row_j(bars_id)
    miss, closes = [], []
    for m in range(f - 12, f):
        j = ME[m]
        c = bars_id.get(j, (0, 0))[0]
        if c > 0:
            closes.append(c)
        else:
            r, dd = missing_reason(bars_id, frj, j)
            miss.append((m, j, r, dd))
    return (not miss), miss, closes


def lv_history(bars_id, dj):
    """-> dict(valid slots, invalid, gaps, longest, reason_of_earliest_invalid, tests failed)"""
    frj = first_row_j(bars_id)
    def good(j):
        c, v = bars_id.get(j, (0, 0))
        return c > 0 and v > 0
    slots = []
    for j in range(dj - 251, dj + 1):
        valid = good(j) and good(j - 1)
        slots.append((j, valid))
    n_valid = sum(1 for _, v in slots if v)
    runs, cur = [], []
    for j, v in slots:
        if not v:
            cur.append(j)
        elif cur:
            runs.append((cur[0], cur[-1])); cur = []
    if cur:
        runs.append((cur[0], cur[-1]))
    longest = max([b - a + 1 for a, b in runs], default=0)
    reason = None
    for j, v in slots:
        if not v:
            # earlier invalid close among {j-1, j}
            jj = j - 1 if not good(j - 1) else j
            c, vv = bars_id.get(jj, (0, 0))
            if c > 0 and vv == 0:
                reason = ('no_trade', 'stale_bar')
            else:
                reason = missing_reason(bars_id, frj, jj)
            break
    tests = []
    if n_valid < 240:
        tests.append('BELOW_MIN_VALID_OBSERVATIONS')
    if longest > 5:
        tests.append('MAX_GAP_EXCEEDED')
    return dict(slots=slots, n_valid=n_valid, n_invalid=252 - n_valid, runs=runs, longest=longest, reason=reason, tests=tests)


def lv_returns(bars_id, slots):
    return [F(bars_id[j][0], bars_id[j - 1][0]) - 1 for j, v in slots if v]


def sample_var(xs):
    n = len(xs)
    mean = sum(xs) / n
    return sum((x - mean) ** 2 for x in xs) / (n - 1)


# ---- the per-date, per-factor evaluation for one reading combination ----
def evaluate(world_bars, splits, dname, d, mw='B', gp='U', exd='X', band='d1', edge='both', ids=None):
    dj = JOF[d]
    f = mon_idx(d)
    ids = ids or sorted(world_bars)
    res = dict(date=d, dj=dj, f=f, wp8={}, mom={}, lv={})
    for sid in ids:
        b = world_bars[sid]
        w = wp8_record(sid, b, dj, splits)
        res['wp8'][sid] = w
        if not w['in_U'] or not w['eligible']:
            continue
        # momentum
        valid, miss, closes = mom_history(b, f)
        lo, hi = win_mom(dj, f, mw)
        dp = disc_pairs(b, sid, lo, hi, gp, edge, splits, exd, band)
        flagged = unexplained(dp)
        rec = dict(history_valid=valid, missing=miss, pairs=dp, flagged=flagged, closes=closes)
        tests = []
        if not valid:
            tests.append('MISSING_RETURN_IN_WINDOW')
        if flagged:
            tests.append('price_discontinuity_unverified')
        rec['tests'] = tests
        res['mom'][sid] = rec
        # low-vol
        h = lv_history(b, dj)
        lo2, hi2 = win_lowvol(dj)
        dp2 = disc_pairs(b, sid, lo2, hi2, gp, edge, splits, exd, band)
        flagged2 = unexplained(dp2)
        rec2 = dict(h=h, pairs=dp2, flagged=flagged2)
        tests2 = list(h['tests'])
        if flagged2:
            tests2.append('price_discontinuity_unverified')
        rec2['tests'] = tests2
        res['lv'][sid] = rec2
    # signals and rankings
    for fac in ('mom', 'lv'):
        elig = []
        for sid, rec in res[fac].items():
            if rec['tests']:
                continue
            b = world_bars[sid]
            if fac == 'mom':
                closes = rec['closes']
                rec['signal'] = F(closes[-1], closes[0]) - 1
                rec['key'] = rec['signal']
            else:
                rets = lv_returns(b, rec['h']['slots'])
                var = sample_var(rets)
                rec['rets'] = rets
                rec['variance'] = var
                rec['annvar'] = 252 * var
                rec['key'] = -rec['annvar']            # signal = -vol: larger is better; order by annualised variance (monotone)
            elig.append(sid)
        # position: 1 + #(larger key) + #(equal key, smaller id)
        order = sorted(elig, key=lambda s: (-res[fac][s]['key'], s))
        N = len(order)
        k = N // 5                                      # floor(0.2 N) in exact integer arithmetic
        avail = N >= 100 and k >= 20
        for p, sid in enumerate(order, 1):
            res[fac][sid]['pos'] = p
            res[fac][sid]['leg'] = None
            if avail:
                res[fac][sid]['leg'] = 'winner' if p <= k else ('loser' if p > N - k else 'middle')
        res[fac + '_order'] = order
        res[fac + '_N'] = N
        res[fac + '_k'] = k
        res[fac + '_avail'] = avail
    return res




# ======================================================================================================================
# output helpers
# ======================================================================================================================
class Flow(dict):
    pass


class NoAliasDumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


NoAliasDumper.add_representer(Flow, lambda d, data: d.represent_mapping('tag:yaml.org,2002:map', dict(data), flow_style=True))
NoAliasDumper.add_representer(F, lambda d, data: d.represent_str(str(data)))


def sig_round(x, n):
    """Decimal x rounded half-even to n significant digits"""
    if x == 0:
        return Decimal(0)
    e = x.adjusted()
    q = Decimal(1).scaleb(e - n + 1)
    return x.quantize(q, rounding=ROUND_HALF_EVEN)


def fstr(fr):
    return str(fr.numerator) if fr.denominator == 1 else '%d/%d' % (fr.numerator, fr.denominator)


def exact_decimal(fr):
    d = fr.denominator
    for p in (2, 5):
        while d % p == 0:
            d //= p
    return d == 1


def dec_text(fr, digits=15):
    if fr == 0:
        return '0'
    x = Decimal(fr.numerator) / Decimal(fr.denominator)
    if exact_decimal(fr):
        s = format(x.normalize(), 'f')
        return s
    r = sig_round(x, digits)
    s = format(r, 'f')
    return s


def num(fr, flow=True):
    fr = F(fr)
    m = dict(fraction=fstr(fr), decimal=dec_text(fr), decimal_is_exact=exact_decimal(fr))
    return Flow(m) if flow else m


def sqrt_num(sq):
    """vol = sqrt(sq), sq an exact rational (the annualised variance); perfect squares are given as rationals"""
    sq = F(sq)
    n, d = sq.numerator, sq.denominator
    rn, rd = math.isqrt(n), math.isqrt(d)
    if rn * rn == n and rd * rd == d:
        return num(F(rn, rd))
    x = (Decimal(n) / Decimal(d)).sqrt()
    return Flow(exact_square=fstr(sq), decimal=format(sig_round(x, 25), 'f'), decimal_is_exact=False, decimal_significant_digits=25)


def dollars(c):
    return cents_str(c)


def dump(name, doc, header):
    path = os.path.join(HERE, name)
    with open(path, 'w') as fh:
        for line in header:
            fh.write('# ' + line + '\n')
        yaml.dump(doc, fh, Dumper=NoAliasDumper, sort_keys=False, default_flow_style=False, width=100000, allow_unicode=True)


HEADER = [
    'D79 price-discontinuity hand fixture (synthetic securities on the REAL NYSE calendar, 2023-01-30 .. 2024-05-31).',
    'Independent oracle: written by the fixture author from [G] and specs/ only (no src/). Fictional securities, synthetic prices.',
    'Do not edit values by hand: a fixture changes only through a documented re-derivation. Schema and the UNRESOLVED list: tests/fixtures/hand/d79/SCHEMA.md and specs/d79_conventions.md.',
    'Every computed number is {fraction, decimal, decimal_is_exact} (square roots: {exact_square, decimal, decimal_is_exact: false, decimal_significant_digits: 25}); compare on the exact fraction / exact square.',
    'Every expected value sits under a `derivation:` string (the arithmetic step by step). Generated by build_fixture.py; re-derived independently by verify_oracle.py.',
    'EVERY EXPECTED VALUE IS CONDITIONAL on the PROPOSED readings named in the file (specs/d79_conventions.md is a DRAFT; items marked UNRESOLVED are not decided).',
]

COMBOS = [('B', 'U'), ('A', 'U'), ('B', 'Ad'), ('A', 'Ad')]
HEAD = ('B', 'U')


def ck(c):
    return '%s_%s' % c


SPLITS_BY = {}
for _e in SPLITS_MAIN:
    SPLITS_BY.setdefault(_e['id'], []).append(_e)
PSPLITS_BY = {}
for _e in PROBE_SPLITS:
    PSPLITS_BY.setdefault(_e['id'], []).append(_e)

R = {}
for dn, d in DEC:
    for c in COMBOS:
        R[(dn, c)] = evaluate(BARS, SPLITS_BY, dn, d, mw=c[0], gp=c[1])

MAIN_IDS = sorted(BARS)
CORE_IDS = [s['id'] for s in SECS if s['group'] == 'CORE']
SPEC_IDS = [s['id'] for s in SECS if s['group'] != 'CORE']
SEC_BY = {s['id']: s for s in SECS}
FAC_LABEL = {'mom': 'momentum', 'lv': 'lowvol'}
LEGNAME = {'mom': ('winner', 'loser'), 'lv': ('long', 'short')}


def leg_label(fac, leg):
    if leg is None or leg == 'middle':
        return leg
    return LEGNAME[fac][0] if leg == 'winner' else LEGNAME[fac][1]


def pair_text(sid, bars_id, p):
    return ('%s -> %s: close %s (%s) -> %s (%s)' % (iso(SESS[p['jprev']]), iso(SESS[p['j']]), dollars(p['cprev']), iso(SESS[p['jprev']]), dollars(p['c']), iso(SESS[p['j']])))


def pair_rec(sid, p):
    r = p['ratio']
    cprev, c = p['cprev'], p['c']
    ge = c >= 10 * cprev
    le = 10 * c <= cprev
    return Flow(prev_session=iso(SESS[p['jprev']]), session=iso(SESS[p['j']]), adjacent_sessions=(p['j'] - p['jprev'] == 1),
                prev_close=dollars(cprev), close=dollars(c), ratio=num(r), ge_10=ge, le_one_tenth=le, flagged_raw=(ge or le),
                explained_by_accepted_split=p['explained'])


def pair_derivation(p, who=None):
    cprev, c = p['cprev'], p['c']
    r = p['ratio']
    ge = c >= 10 * cprev
    le = 10 * c <= cprev
    s = ('close %s on %s, previous usable close %s on %s; ratio = %s/%s = %d/%d = %s%s; '
         '>= 10 test in integer cents: %d >= 10 x %d = %d is %s; <= 1/10 test: 10 x %d = %d <= %d is %s'
         % (dollars(c), iso(SESS[p['j']]), dollars(cprev), iso(SESS[p['jprev']]), dollars(c), dollars(cprev), c, cprev, fstr(r),
            '' if exact_decimal(r) else ' (about %s)' % dec_text(r), c, cprev, 10 * cprev, str(ge).lower(), c, 10 * c, cprev, str(le).lower()))
    return s


def jump_pairs(sid, bars_id, sec, splits_by, exd='X', band='d1'):
    """for every declared level shift: the pair (previous usable close, first usable close on/after the shift date)"""
    u = usable(bars_id)
    out = []
    for sd, ratio in sec['shifts']:
        sj = JOF[D(sd)]
        later = [(j, c) for j, c in u if j >= sj]
        j, c = later[0]
        prev = [(jj, cc) for jj, cc in u if jj < j][-1]
        r = F(c, prev[1])
        out.append(dict(jprev=prev[0], j=j, cprev=prev[1], c=c, ratio=r, explained=explained(sid, prev[0], prev[1], j, c, splits_by, exd, band), shift_date=sd))
    return out


# ======================================================================================================================
# file 00: inputs
# ======================================================================================================================
EXPECTED_TABLE = {   # hand-written design intent, headline reading (momentum window B, usable-consecutive pairs); mom/lv per date.  x = excluded by the
                     # discontinuity rule only, . = eligible, W = excluded by a WP8 screen, hx = history failure AND discontinuity
    'BND_R10': ['x/x', 'x/x', 'x/x', 'x/x'], 'BND_R999': ['./.', './.', './.', './.'], 'BND_M10': ['x/x', 'x/x', 'x/x', 'x/x'], 'BND_M1001': ['./.', './.', './.', './.'],
    'BND_FT10': ['x/x', 'x/x', 'x/x', 'x/x'], 'BND_FTM10': ['x/x', 'x/x', 'x/x', 'x/x'],
    'SPL_10': ['./.', './.', './.', './.'], 'SPL_2X': ['x/x', 'x/x', 'x/x', 'x/x'], 'SPL_UP': ['x/x', 'x/x', 'x/x', 'x/x'],
    'TIM_LEAVE': ['x/x', './.', './.', './.'], 'TIM_E0228': ['x/x', './.', './.', './.'], 'TIM_E0301': ['x/x', 'x/x', './.', './.'],
    'TIM_E0329': ['x/x', 'x/x', './x', './.'], 'TIM_D1END': ['x/x', 'x/x', 'x/x', 'x/x'], 'TIM_AFTER': ['./.', 'x/x', 'x/x', 'x/x'],
    'GAP_J': ['x/x', 'x/x', 'x/x', 'x/x'],
    'HLD_WIN': ['./.', 'x/x', 'x/x', 'x/x'], 'HLD_MID': ['./.', 'x/x', 'x/x', 'x/x'], 'HLD_LOS': ['./.', './.', './.', 'W/W'],
    'ATT_P5': ['W/W'] * 4, 'ATT_P5DV': ['W/W'] * 4, 'ATT_LTD': ['hx/hx'] * 4,
}
EXPECTED_ROLES = [   # (date, factor, id, leg) headline reading
    ('D1', 'momentum', 'BND_R999', 'winner'), ('D1', 'momentum', 'HLD_WIN', 'winner'), ('D1', 'momentum', 'HLD_MID', 'middle'), ('D1', 'momentum', 'TIM_AFTER', 'middle'),
    ('D1', 'momentum', 'BND_M1001', 'loser'), ('D1', 'momentum', 'SPL_10', 'loser'),
    ('D1', 'lowvol', 'TIM_AFTER', 'long'), ('D1', 'lowvol', 'HLD_MID', 'middle'), ('D1', 'lowvol', 'HLD_WIN', 'short'),
    ('D3', 'momentum', 'HLD_LOS', 'loser'), ('D3', 'lowvol', 'HLD_LOS', 'short'),
]


def f00():
    doc = dict(schema_version=1, fixture='d79/00_inputs',
               guide_refs=['G p.5', 'G p.7', 'G p.9', 'G p.10'],
               conventions_used=['specs/d79_conventions.md (DRAFT: readings R1..R12, UNRESOLVED list)', 'specs/wp8_conventions.md W07-W13 (P-W4 order)', 'specs/wp9_conventions.md M01-M08', 'specs/wp10_conventions.md L01-L10',
                                 'D31-D33, D37, D38, D41, D42, D45, D47, D48, D53, D54, D55, D64, D68, D70, D75, D78, D79'])
    doc['rule'] = dict(
        statement='D79 (a): a name is excluded at formation, code price_discontinuity_unverified, if its signal window contains a pair of consecutive usable closes whose split-adjusted ratio c/c_prev satisfies c/c_prev >= 10 or c/c_prev <= 1/10 (equality counts) and the pair is not explained by an accepted split.  D79 (b): the same test applied to the pairs of the HOLDING month of a leg name keeps the computed return and flags the month price_discontinuity_in_holding.',
        ratio_upper={'value': '10', 'comparison': '>=', 'source': 'D79 (new frozen value of calibration_spec v2)'},
        ratio_lower={'value': '1/10', 'comparison': '<=', 'source': 'D79'},
        exact_test_in_integer_cents='flagged iff c >= 10 x c_prev  or  10 x c <= c_prev  (c, c_prev positive integers in cents; no float division)',
        float_trap='a float64 ratio is NOT safe: 200.10/20.01 = 9.999999999999998 (exact ratio 10) and 20.17/201.70 = 0.10000000000000002 (exact ratio 1/10); vendor floats are converted with Fraction(Decimal(repr(x))) (D53) and compared exactly',
        usable_close='a row with Close > 0 (a zero-OHLC row is a missing quote, never a price; wp4_design 3.3); a usable bar with Volume 0 is a usable close (stale for the low-vol return slot, D64)')
    doc['frozen_values_used'] = dict(price_minimum_usd='5', band_half_width_usd_per_unit_factor='0.005', dollar_volume_minimum_usd=1000000, dollar_volume_window_sessions=60,
                                     dollar_volume_required_usable_sessions=60, lowvol_window_return_slots=252, lowvol_closes_required=253, lowvol_min_valid_observations=240,
                                     lowvol_max_gap_sessions=5, annualisation_sessions=252, min_total_names=100, min_names_per_leg=20, leg_rule='floor(0.2 * N)',
                                     source='specs/calibration_spec.yaml (FROZEN_v1, D66) for every value except the D79 ratio, which is the new value of v2')
    cal = dict(rule='NYSE full-day closures regenerated from rules (nth weekday, Easter, Saturday to Friday and Sunday to Monday observance), asserted equal to the published lists of specs/wp8_conventions.md W02',
               holidays_2023=[iso(d) for d in HOL[2023]], holidays_2024=[iso(d) for d in HOL[2024]], first_session=iso(SESS[0]), last_session=iso(SESS[-1]), session_count=len(SESS),
               session_index_rule='j = 0 is 2023-01-30; j increases by one per session',
               month_index_rule='m = 1 is 2023-01 ... m = 17 is 2024-05; the month-end of month m is its last session',
               month_end_sessions={'%04d-%02d' % (2023 + (m - 1) // 12, (m - 1) % 12 + 1): iso(SESS[ME[m]]) for m in sorted(ME)},
               sessions=[iso(d) for d in SESS])
    doc['calendar'] = cal
    dds = []
    for dn, d in DEC:
        dj = JOF[d]
        f = mon_idx(d)
        hm = f + 1
        dds.append(dict(
            id=dn, decision_date=iso(d), index_j=dj, formation_month='%04d-%02d' % (2023 + (f - 1) // 12, (f - 1) % 12 + 1),
            holding_month='%04d-%02d' % (2023 + (hm - 1) // 12, (hm - 1) % 12 + 1), holding_month_end_session=iso(SESS[ME[hm]]), next_session=iso(SESS[dj + 1]),
            lowvol_window=dict(first_close_session=iso(SESS[dj - 252]), last_close_session=iso(SESS[dj]), closes=253, pairs=252,
                               derivation='253 closes = the formation close and the 252 sessions before it: j = %d..%d' % (dj - 252, dj)),
            momentum_window_A=dict(first_close_session=iso(SESS[ME[f - 12]]), last_close_session=iso(SESS[ME[f - 1]]),
                                   derivation='month-end sessions of t-13 = %d to t-2 = %d (formation month f = %d, t = f+1): the sessions whose closes feed TR_(t-13)..TR_(t-2) and everything between them' % (f - 12, f - 1, f)),
            momentum_window_B=dict(first_close_session=iso(SESS[ME[f - 12]]), last_close_session=iso(d),
                                   derivation='month-end session of t-13 = %d through the formation close (the session of month-end t-1 = %d = the decision session, i.e. including the skipped month)' % (f - 12, f)),
            holding_window=dict(after_session=iso(d), through_session=iso(SESS[ME[hm]]), derivation='pairs whose later session is in (d, month-end of holding month t]; the first pair starts from the formation close')))
    doc['decision_dates'] = dds
    doc['readings'] = dict(
        axes={'MW': 'momentum signal window: A = month-end t-13 .. month-end t-2 (the sessions that feed the eleven monthly returns); B = month-end t-13 .. the formation close (month-end t-1 included)',
              'GP': 'which pairs count: U = consecutive USABLE closes (a pair may span missing sessions); Ad = only closes on adjacent sessions',
              'EDGE': 'window membership of a pair: both = both closes inside the window (headline); later = only the later close inside (probes only)',
              'EXD': 'date test of an explaining split: X = the step session equals the effective date; W = the step session lies in [uncertain_from_date, effective_date] (probes only)',
              'BAND': 'tolerance of the explaining split in cents: d1 = 0.005 x F dollars inclusive (headline); d1s strict; d2 = 0.005 x (F+1) dollars (probes only)'},
        headline='MW=B, GP=U, EDGE=both, EXD=X, BAND=d1 (the reading of the task wording; NOT decided: specs/d79_conventions.md)',
        combos_in_main_world=[ck(c) for c in COMBOS],
        note='the main world (bars.csv) is built so that only MW and GP change any outcome; floor(0.2 N) = 23 under all four combinations at all four dates; EDGE, EXD, BAND readings are exercised by the probe world (probes_bars.csv, file 07)')
    doc['split_events_accepted'] = [dict(e, derivation='date_uncertainty_rows = ceil(ln(1/0.001)/ln N) = %d for N = %d (D42); uncertain_from_date = %d sessions before the effective date' % (e['date_uncertainty_rows'], e['factor'], e['date_uncertainty_rows'])) for e in SPLITS_MAIN]
    doc['probe_split_events_accepted'] = [dict(e) for e in PROBE_SPLITS]
    doc['bars_files'] = dict(main=dict(path='bars.csv', rows=sum(len(v) for v in BARS.values()), securities=len(BARS)),
                             probes=dict(path='probes_bars.csv', rows=sum(len(v) for v in PBARS.values()), securities=len(PBARS)),
                             columns=['id', 'session', 'close', 'volume', 'dividend'],
                             rules=['one row per security and session on which the security has a row; a session without a row has NO line (absent)',
                                    'close: split-adjusted close in dollars with two decimals (a decimal STRING; load with Fraction/Decimal, never float); Open = High = Low = Close for a usable row',
                                    'a zero-OHLC row has close 0.00 and the stated volume (a MISSING quote, never a price)',
                                    'volume: integer shares; consecutive sessions differ so that no 60-row window has a common divisor above 1',
                                    'dividend: always empty (null) in this fixture'])
    doc['families'] = dict(
        STEP='close_cents(session) = 100 x (P0 + s x m) x mult(session) with m = month index of the session (2023-01 = 1): constant within a calendar month, steps on the first session of each month',
        FLAT='close_cents(session) = flat_cents x mult(session)',
        mult='product of the ratios of every shift whose date is on or before the session (a persistent level shift on that session)',
        volume='volume(j) = vol_even if j is even else vol_even + 1',
        integrality='every close must be an integer number of cents (the generator and the verifier assert it)')
    secs = []
    for s in SECS:
        e = dict(id=s['id'], group=s['group'], family=(Flow(kind='STEP', P0=s['P0'], s=s['s']) if s['kind'] == 'STEP' else Flow(kind='FLAT', flat_cents=s['flat_cents'])),
                 vol_even=s['vol_even'], first_row=s['first_row'])
        if s['shifts']:
            e['shifts'] = [Flow(date=sd, ratio=fstr(r)) for sd, r in s['shifts']]
        if s['zero_rows']:
            e['zero_ohlc_rows'] = dict(s['zero_rows'])
        if s['absent_rows']:
            e['absent_rows'] = list(s['absent_rows'])
        e['note'] = s['note']
        secs.append(Flow(e) if s['group'] == 'CORE' else e)
    doc['securities'] = secs
    doc['probe_securities'] = [dict(id=s['id'], group=s['group'], family=Flow(kind='FLAT', flat_cents=s['flat_cents']), vol_even=s['vol_even'], first_row=s['first_row'],
                                    shifts=[Flow(date=sd, ratio=fstr(r)) for sd, r in s['shifts']], zero_ohlc_rows=dict(s['zero_rows']), absent_rows=list(s['absent_rows']), note=s['note']) for s in PROBES]
    doc['security_type'] = dict(all='ordinary_common (declared; the SEC classification is not exercised here)', financial_class='none')
    doc['expected_exclusion_table_headline'] = dict(
        legend='per date D1..D4 "momentum/lowvol": . eligible, x excluded by the discontinuity rule only, W excluded by a WP8 screen, hx history failure AND discontinuity; hand-written design intent (a literal anchor for verify_oracle.py), headline reading',
        rows={k: list(v) for k, v in EXPECTED_TABLE.items()},
        core_names='C001..C109: eligible in both factors at every date under every reading, no pair ratio outside (1/10, 10)')
    doc['expected_roles_headline'] = [Flow(date=a, factor=b, id=c, leg=d) for a, b, c, d in EXPECTED_ROLES]
    dump('00_inputs.yaml', doc, HEADER + ['File 00: inputs (calendar, windows, readings, the families and events that generate bars.csv and probes_bars.csv, the design-intent anchors).'])


# ======================================================================================================================
# file 01: pair evaluations
# ======================================================================================================================
def split_explanation(sid, p, splits_by):
    out = []
    for e in splits_by.get(sid, []):
        Ej = JOF[D(e['effective_date'])]
        Fc = e['factor']
        dev = abs(p['c'] * Fc - p['cprev'])
        out.append(dict(
            split=Flow(effective_date=e['effective_date'], factor=Fc, status=e['status']),
            step_session_equals_effective_date=(p['j'] == Ej),
            deviation_cents=num(dev), tolerance_cents_d1=num(F(Fc, 2)),
            explained_exd_X_band_d1=(p['j'] == Ej and dev <= F(Fc, 2)),
            derivation='|c x F - c_prev| = |%d x %d - %d| = %s cents; tolerance 0.005 x F dollars = %s cents; step session %s the effective date %s (must be equal for reading EXD=X); explained = %s'
                       % (p['c'], Fc, p['cprev'], fstr(dev), fstr(F(Fc, 2)), 'equals' if p['j'] == Ej else 'differs from', e['effective_date'],
                          str(p['j'] == Ej and dev <= F(Fc, 2)).lower())))
    return out


def f01():
    doc = dict(schema_version=1, fixture='d79/01_pair_evaluations', guide_refs=['G p.9', 'G p.10', 'G p.7'],
               conventions_used=['D79 (a)', 'D45 (cent band)', 'D53 (exact comparison)', 'specs/d79_conventions.md R1, R2, R3, R6'])
    doc['note'] = 'Pair-level evaluation of every non-core security of the main world, independent of any window. `jump_pairs` is the pair around each declared level shift; `flagged_pairs_full_series_*` is every pair of the whole series with ratio >= 10 or <= 1/10 (before / after the split explanation).'
    cases = []
    for sid in SPEC_IDS:
        sec, b = SEC_BY[sid], BARS[sid]
        recs = []
        for p in jump_pairs(sid, b, sec, SPLITS_BY):
            rec = dict(pair_rec(sid, p))
            fl = float(dollars(p['c'])) / float(dollars(p['cprev']))
            rec['float64_ratio'] = repr(fl)
            rec['float64_ge_10'] = bool(fl >= 10.0)
            rec['float64_le_0_1'] = bool(fl <= 0.1)
            rec['float64_agrees_with_exact'] = bool((fl >= 10.0 or fl <= 0.1) == (p['c'] >= 10 * p['cprev'] or 10 * p['c'] <= p['cprev']))
            rec['declared_shift_date'] = p['shift_date']
            rec['derivation'] = pair_derivation(p)
            if sid in SPLITS_BY:
                rec['split_explanation'] = split_explanation(sid, p, SPLITS_BY)
            recs.append(rec)
        allU = disc_pairs(b, sid, 0, len(SESS) - 1, 'U', 'both', SPLITS_BY, 'X', 'd1')
        allA = disc_pairs(b, sid, 0, len(SESS) - 1, 'Ad', 'both', SPLITS_BY, 'X', 'd1')
        fU = [p for p in allU if not p['explained']]
        fA = [p for p in allA if not p['explained']]
        case = dict(id=sid, group=sec['group'], note=sec['note'], jump_pairs=recs,
                    flagged_pairs_full_series_usable_consecutive=dict(raw_count=len(allU), unexplained=[Flow(prev_session=iso(SESS[p['jprev']]), session=iso(SESS[p['j']]), ratio=num(p['ratio'])) for p in fU]),
                    flagged_pairs_full_series_adjacent_only=dict(raw_count=len(allA), unexplained=[Flow(prev_session=iso(SESS[p['jprev']]), session=iso(SESS[p['j']]), ratio=num(p['ratio'])) for p in fA]),
                    derivation='flagged iff c >= 10 c_prev or 10 c <= c_prev for consecutive usable closes; raw flagged pairs = %d (usable-consecutive), %d (adjacent-only); unexplained = %d, %d'
                               % (len(allU), len(allA), len(fU), len(fA)))
        cases.append(case)
    doc['cases'] = cases
    # core names: the largest and smallest pair ratio of the whole series
    lo_r, hi_r, lo_id, hi_id, npairs = None, None, None, None, 0
    for sid in CORE_IDS:
        u = usable(BARS[sid])
        for (jp, cp), (j, c) in zip(u, u[1:]):
            r = F(c, cp)
            npairs += 1
            if lo_r is None or r < lo_r:
                lo_r, lo_id = r, sid
            if hi_r is None or r > hi_r:
                hi_r, hi_id = r, sid
    doc['core_names'] = dict(count=len(CORE_IDS), pairs_examined=npairs,
                             smallest_pair_ratio=dict(id=lo_id, ratio=num(lo_r)), largest_pair_ratio=dict(id=hi_id, ratio=num(hi_r)),
                             flagged_pairs=0,
                             derivation='STEP names change level only on the first session of a month: ratio = x_(m+1)/x_m = (P0 + s (m+1))/(P0 + s m); over %d names x %d consecutive pairs the smallest is %s (%s) and the largest %s (%s): all strictly inside (1/10, 10)'
                                        % (len(CORE_IDS), npairs // len(CORE_IDS), fstr(lo_r), lo_id, fstr(hi_r), hi_id))
    dump('01_pair_evaluations.yaml', doc, HEADER + ['File 01: the pair test (ratio >= 10 or <= 1/10, exact), the split explanation, float traps, per security of the main world.'])


# ======================================================================================================================
# file 02: formation outcomes
# ======================================================================================================================
def window_of(fac, dj, f, mw):
    return win_lowvol(dj) if fac == 'lv' else win_mom(dj, f, mw)


def state_of(res, sid, fac):
    w = res['wp8'][sid]
    if not w['in_U']:
        return 'O'
    if not w['eligible']:
        return 'W'
    rec = res[fac][sid]
    t = rec['tests']
    hist = [x for x in t if x != 'price_discontinuity_unverified']
    disc = 'price_discontinuity_unverified' in t
    if hist and disc:
        return 'hx'
    if hist:
        return 'h'
    if disc:
        return 'x'
    return '.'


def raw_pairs_in(res, sid, fac, bars_id, splits_by, mw, gp):
    dj, f = res['dj'], res['f']
    lo, hi = window_of(fac, dj, f, mw)
    # every flagged pair of the series (consecutive usable closes), with its window membership under the reading
    u = usable(bars_id)
    out = []
    for (jp, cp), (j, c) in zip(u, u[1:]):
        r = F(c, cp)
        if not (r >= UP or r <= DOWN):
            continue
        adj = (j - jp == 1)
        counted_gp = (gp == 'U') or adj
        inwin = (lo <= jp and j <= hi)
        out.append(Flow(prev_session=iso(SESS[jp]), session=iso(SESS[j]), ratio=num(r), adjacent_sessions=adj, in_window=bool(inwin), counted_under_gp=bool(counted_gp),
                        explained=bool(explained(sid, jp, cp, j, c, splits_by, 'X', 'd1')), decisive=bool(inwin and counted_gp and not explained(sid, jp, cp, j, c, splits_by, 'X', 'd1'))))
    return out


def name_derivation(res, sid, fac, mw, gp, bars_id, splits_by):
    dj, f = res['dj'], res['f']
    lo, hi = window_of(fac, dj, f, mw)
    raw = raw_pairs_in(res, sid, fac, bars_id, splits_by, mw, gp)
    st = state_of(res, sid, fac)
    s = 'window of closes %s .. %s' % (iso(SESS[lo]), iso(SESS[hi]))
    if not raw:
        s += '; no pair of the series has ratio >= 10 or <= 1/10'
    for p in raw:
        s += ('; pair %s -> %s ratio %s: %s' % (p['prev_session'], p['session'], p['ratio']['fraction'],
              'both closes in the window' if p['in_window'] else 'not both closes in the window (not read)')
              + ('' if p['counted_under_gp'] else '; not adjacent sessions, not a pair under GP=Ad')
              + ('; explained by an accepted split' if p['explained'] else ''))
    s += '; state %s' % {'.': 'eligible', 'x': 'excluded price_discontinuity_unverified', 'W': 'excluded by a WP8 screen (not evaluated at signal stage)',
                        'h': 'excluded by the history test', 'hx': 'excluded by the history test and by the discontinuity test', 'O': 'outside U'}[st]
    return s


def counts_block(res, U):
    out = {}
    for fac in ('mom', 'lv'):
        N, k, av = res[fac + '_N'], res[fac + '_k'], res[fac + '_avail']
        out[FAC_LABEL[fac]] = Flow(eligible_N=N, k=k, available=av, fraction_excluded=num(F(U - N, U)))
    return out


def f02():
    doc = dict(schema_version=1, fixture='d79/02_formation_outcomes', guide_refs=['G p.7', 'G p.9', 'G p.10'],
               conventions_used=['D79 (a)', 'D54', 'D59 U10', 'D32', 'specs/d79_conventions.md R1, R2, R4, R5, R7', 'headline reading MW=B GP=U (not decided)'])
    doc['note'] = ('Per decision date: the WP8 level, then per reading combination the per-factor counts, then per NON-CORE name the state per factor under every reading combination, and the full derivation under the headline reading. '
                   'States: . eligible; x excluded by the discontinuity rule only; W excluded by a WP8 screen (never reaches the signal stage); h history test only; hx history test and discontinuity. '
                   'Core names C001..C109 are eligible in both factors at every date under every combination (asserted by the verifier).')
    months = []
    for dn, d in DEC:
        base = R[(dn, HEAD)]
        dj = JOF[d]
        U = sum(1 for sid in MAIN_IDS if base['wp8'][sid]['in_U'])
        pre = {sid: dict(primary_reason=w['primary_reason'], failing_reasons=list(w['failing_reasons'])) for sid, w in sorted(base['wp8'].items()) if w['in_U'] and not w['eligible']}
        post_N = U - len(pre)
        m = dict(id=dn, decision_date=iso(d),
                 wp8=dict(universe_size_U=U, universe_ids=[sid for sid in MAIN_IDS if base['wp8'][sid]['in_U']], pre_exclusions=pre, post_screen_N=post_N,
                          fraction_excluded_post_screen=num(F(U - post_N, U)),
                          derivation='U = names with a usable close on %s = %d; WP8 screen failures = %d (%s); post-screen N = %d - %d = %d' % (iso(d), U, len(pre), ', '.join(sorted(pre)) or 'none', U, len(pre), post_N)))
        m['counts_by_reading'] = {ck(c): counts_block(R[(dn, c)], U) for c in COMBOS}
        m['counts_derivation'] = ('eligible N = post-screen N minus the names excluded at the signal stage of that factor under that reading; k = floor(0.2 N) = N // 5; available iff N >= 100 and k >= 20; '
                                  'fraction_excluded = (U - N)/U (D54). Under the headline reading: momentum N = %d, low-vol N = %d.' % (base['mom_N'], base['lv_N']))
        outs = []
        for sid in SPEC_IDS:
            o = dict(id=sid, states_by_reading={ck(c): '%s/%s' % (state_of(R[(dn, c)], sid, 'mom'), state_of(R[(dn, c)], sid, 'lv')) for c in COMBOS})
            for fac in ('mom', 'lv'):
                res = R[(dn, HEAD)]
                st = state_of(res, sid, fac)
                rec = dict(state=st, window=Flow(first=iso(SESS[window_of(fac, dj, res['f'], 'B')[0]]), last=iso(SESS[window_of(fac, dj, res['f'], 'B')[1]])),
                           raw_flagged_pairs=raw_pairs_in(res, sid, fac, BARS[sid], SPLITS_BY, 'B', 'U'))
                if st not in ('W', 'O') and sid in res[fac]:
                    rec['tests_failed'] = list(res[fac][sid]['tests'])
                rec['derivation'] = name_derivation(res, sid, fac, 'B', 'U', BARS[sid], SPLITS_BY)
                o[FAC_LABEL[fac]] = rec
            outs.append(o)
        m['non_core_names'] = outs
        # signal-stage exclusion tallies (headline)
        tal = {}
        for fac in ('mom', 'lv'):
            st = [state_of(base, sid, fac) for sid in MAIN_IDS if base['wp8'][sid]['eligible']]
            tal[FAC_LABEL[fac]] = dict(eligible=st.count('.'), discontinuity_only=st.count('x'), history_only=st.count('h'), history_and_discontinuity=st.count('hx'),
                                       derivation='post-screen N %d = eligible %d + discontinuity only %d + history only %d + both %d' % (post_N, st.count('.'), st.count('x'), st.count('h'), st.count('hx')))
        m['signal_stage_tally_headline'] = tal
        months.append(m)
    doc['months'] = months
    dump('02_formation_outcomes.yaml', doc, HEADER + ['File 02: formation-time outcomes of the D79 rule (a), counts, states under every reading combination.'])


# ======================================================================================================================
# file 03: rankings and legs
# ======================================================================================================================
def legs_of(res, fac):
    order = res[fac + '_order']
    k = res[fac + '_k']
    N = res[fac + '_N']
    if not res[fac + '_avail']:
        return None, None
    return order[:k], order[N - k:]


def mom_row(res, sid, bars_id):
    rec = res['mom'][sid]
    cl = rec['closes']
    gross = [F(cl[i], cl[i - 1]) for i in range(1, 12)]
    prod = F(1)
    for g in gross:
        prod *= g
    assert prod == F(cl[-1], cl[0])
    return dict(pos=rec['pos'], id=sid, signal=num(rec['signal']), leg=leg_label('mom', rec['leg']),
                tr_identity_product_equals_endpoint_ratio=True,
                derivation='month-end closes ME(t-13)..ME(t-2) (12 values) = [%s]; no dividends, so TR_k = close_k / close_(t-13) and (1+r_k) = close_k/close_(k-1): [%s]; product of the eleven (1+r_k) = %s = TR_(t-2)/TR_(t-13) = %d/%d; signal = %s - 1 = %s'
                           % (', '.join(dollars(c) for c in cl), ', '.join(fstr(g) for g in gross), fstr(prod), cl[-1], cl[0], fstr(prod), fstr(rec['signal'])))


def lv_row(res, sid, bars_id):
    rec = res['lv'][sid]
    rets = rec['rets']
    h = rec['h']
    nz = [r for r in rets if r != 0]
    n = len(rets)
    S1 = sum(rets)
    S2 = sum(r * r for r in rets)
    var = (S2 - S1 * S1 / n) / (n - 1)
    assert var == rec['variance']
    return dict(pos=rec['pos'], id=sid, annualised_variance=num(rec['annvar']), vol=sqrt_num(rec['annvar']), signal_is_negative_vol=True, n_valid=h['n_valid'], n_invalid=h['n_invalid'],
                longest_gap=h['longest'], leg=leg_label('lv', rec['leg']),
                derivation='%d valid daily returns (%d nonzero: [%s]; %d genuine zeros); S1 = sum = %s; S2 = sum of squares = %s; SSD = S2 - S1^2/n = %s; sample variance = SSD/(n-1) = %s; annualised variance = 252 x variance = %s; vol = sqrt(%s)'
                           % (n, len(nz), ', '.join(fstr(r) for r in nz), n - len(nz), fstr(S1), fstr(S2), fstr(S2 - S1 * S1 / n), fstr(var), fstr(rec['annvar']), fstr(rec['annvar'])))


def f03():
    doc = dict(schema_version=1, fixture='d79/03_rankings_and_legs', guide_refs=['G p.9', 'G p.10'],
               conventions_used=['D31-D33', 'D53', 'D54', 'D61 P-L11', 'specs/wp9_conventions.md M03-M08', 'specs/wp10_conventions.md L07, L10', 'D79 (a)'])
    doc['note'] = ('Headline reading (MW=B, GP=U): the full ranking of every eligible name after the WP8 screens and the signal-stage tests including the D79 exclusion, in position order, with legs and weights. '
                   'Low-vol positions are by ascending exact annualised variance, ties by id (signal = -vol, D61 P-L11); `long` = lowest-volatility names (positive leg). '
                   'For the other three reading combinations only N, k and the leg member lists are given (the names that move are listed).')
    months = []
    for dn, d in DEC:
        base = R[(dn, HEAD)]
        m = dict(id=dn, decision_date=iso(d))
        for fac in ('mom', 'lv'):
            order = base[fac + '_order']
            N, k, av = base[fac + '_N'], base[fac + '_k'], base[fac + '_avail']
            blk = dict(eligible_N=N, leg_size_floor_0_2_N=k, rebalance=Flow(status='available' if av else 'unavailable', reason_code=None if av else 'unknown', details=[] if av else ['BELOW_MIN_LEG_NAMES', 'BELOW_MIN_TOTAL_NAMES']),
                       rebalance_derivation='N = %d, k = floor(0.2 x %d) = %d; available iff N >= 100 and k >= 20: %s' % (N, N, k, 'yes' if av else 'no'))
            assert av
            rows = [(mom_row if fac == 'mom' else lv_row)(base, sid, BARS[sid]) for sid in order]
            blk['ranking'] = [Flow(r) for r in rows]
            win, los = legs_of(base, fac)
            blk['legs'] = dict(positive_leg=win, negative_leg=los, positive_leg_name=LEGNAME[fac][0], negative_leg_name=LEGNAME[fac][1])
            blk['weights'] = dict(economic_factor_spread=dict(per_positive_name=num(F(1, k)), per_negative_name=num(F(-1, k)), gross=2),
                                  funded_research_portfolio=dict(per_positive_name=num(F(1, 2 * k)), per_negative_name=num(F(-1, 2 * k)), gross=1),
                                  derivation='economic +-1/k = +-1/%d; funded +-1/(2k) = +-1/%d (D32, [G p.9])' % (k, 2 * k))
            alt = {}
            hw, hl = set(win), set(los)
            for c in COMBOS:
                if c == HEAD:
                    continue
                r2 = R[(dn, c)]
                w2, l2 = legs_of(r2, fac)
                alt[ck(c)] = dict(eligible_N=r2[fac + '_N'], leg_size=r2[fac + '_k'], available=r2[fac + '_avail'], positive_leg=w2, negative_leg=l2,
                                  names_entering_legs=sorted((set(w2) | set(l2)) - (hw | hl)), names_leaving_legs=sorted((hw | hl) - (set(w2) | set(l2))),
                                  derivation='same rule recomputed with the reading %s' % ck(c))
            blk['alternate_readings'] = alt
            m[FAC_LABEL[fac]] = blk
        months.append(m)
    doc['months'] = months
    dump('03_rankings_and_legs.yaml', doc, HEADER + ['File 03: full rankings and legs under the headline reading; legs under the other readings.'])


# ======================================================================================================================
# file 04: holding months and the flagged-case list
# ======================================================================================================================
def holding_pairs(sid, bars_id, dj, hend, gp, splits_by):
    return disc_pairs(bars_id, sid, dj, hend, gp, 'both', splits_by, 'X', 'd1')


def holding_block(res, fac, dn, d, combo):
    dj, f = res['dj'], res['f']
    hend = ME[f + 1]
    mw, gp = combo
    win, los = legs_of(res, fac)
    out = dict(legs={}, flagged=[])
    def leg_recs(names, legname):
        recs, rets = [], []
        for sid in names:
            b = BARS[sid]
            c0, c1 = b[dj][0], b[hend][0]
            r = F(c1, c0) - 1
            pairs = holding_pairs(sid, b, dj, hend, gp, SPLITS_BY)
            fl = [p for p in pairs if not p['explained']]
            rec = dict(id=sid, start_close=dollars(c0), end_close=dollars(c1), holding_return=num(r), flagged=bool(fl),
                       flagged_pairs=[Flow(prev_session=iso(SESS[p['jprev']]), session=iso(SESS[p['j']]), ratio=num(p['ratio'])) for p in fl],
                       derivation='r = (P_end + D)/P_start - 1 with D = 0: close %s on %s over close %s on %s = %d/%d - 1 = %s%s'
                                  % (dollars(c1), iso(SESS[hend]), dollars(c0), iso(SESS[dj]), c1, c0, fstr(r),
                                     ('; a pair %s -> %s of ratio %s lies in the holding month: return KEPT, name flagged' % (iso(SESS[fl[0]['jprev']]), iso(SESS[fl[0]['j']]), fstr(fl[0]['ratio']))) if fl else '; no discontinuity pair in the holding month'))
            recs.append(Flow(rec))
            rets.append(r)
            if fl:
                out['flagged'].append((sid, legname, fl[0]))
        return recs, rets
    wr, wrets = leg_recs(win, LEGNAME[fac][0])
    lr, lrets = leg_recs(los, LEGNAME[fac][1])
    k = len(win)
    Rh, Rl = sum(wrets) / k, sum(lrets) / k
    out['legs'] = dict(positive_leg=wr, negative_leg=lr, R_high=Rh, R_low=Rl, economic=Rh - Rl, funded=(Rh - Rl) / 2, k=k)
    return out


def f04():
    doc = dict(schema_version=1, fixture='d79/04_holding_months', guide_refs=['G p.8', 'G p.9', 'G p.10'],
               conventions_used=['D79 (b), (c)', 'D68', 'D55', 'specs/wp9_conventions.md M08, M09', 'specs/d79_conventions.md R8, R9, R10, R12'])
    doc['note'] = ('Academic gross close-to-close holding return (ACADEMIC_CLOSE_TO_CLOSE_GROSS) of the headline legs, no dividends in this world.  A leg name whose holding month contains an UNEXPLAINED pair '
                   '(ratio >= 10 or <= 1/10; pairs with a later session in (d, month-end of the holding month]) keeps its computed return and the month is flagged price_discontinuity_in_holding. '
                   'A middle name or a name excluded at formation is not held, so nothing is flagged for it.')
    months = []
    flagged_hold, flagged_form = [], []
    for dn, d in DEC:
        base = R[(dn, HEAD)]
        dj, f = base['dj'], base['f']
        hend = ME[f + 1]
        m = dict(id=dn, decision_date=iso(d), holding_month_end_session=iso(SESS[hend]), path_label='ACADEMIC_CLOSE_TO_CLOSE_GROSS')
        for fac in ('mom', 'lv'):
            h = holding_block(base, fac, dn, d, HEAD)
            L = h['legs']
            blk = dict(positive_leg_name=LEGNAME[fac][0], negative_leg_name=LEGNAME[fac][1], k=L['k'],
                       positive_leg=L['positive_leg'], negative_leg=L['negative_leg'],
                       R_high=num(L['R_high']), R_low=num(L['R_low']), economic_factor_spread=num(L['economic']), funded_research_portfolio=num(L['funded']),
                       month_flag='price_discontinuity_in_holding' if h['flagged'] else None,
                       flagged_names=[Flow(id=a, leg=b, prev_session=iso(SESS[p['jprev']]), session=iso(SESS[p['j']]), ratio=num(p['ratio'])) for a, b, p in h['flagged']],
                       derivation='R_high = mean of the %d positive-leg returns = %s; R_low = mean of the %d negative-leg returns = %s; economic spread = R_high - R_low = %s; funded = spread/2 = %s'
                                  % (L['k'], fstr(L['R_high']), L['k'], fstr(L['R_low']), fstr(L['economic']), fstr(L['funded'])))
            # names outside the legs with an unexplained pair in the holding month
            legset = set(base[fac + '_order'][:L['k']]) | set(base[fac + '_order'][-L['k']:])
            nl = []
            for sid in MAIN_IDS:
                if sid in legset:
                    continue
                fl = [p for p in holding_pairs(sid, BARS[sid], dj, hend, 'U', SPLITS_BY) if not p['explained']]
                if fl:
                    stt = state_of(base, sid, fac)
                    where = 'middle' if (sid in base[fac] and base[fac][sid].get('leg') == 'middle') else ('excluded at formation (state %s)' % stt)
                    nl.append(Flow(id=sid, status=where, prev_session=iso(SESS[fl[0]['jprev']]), session=iso(SESS[fl[0]['j']]), ratio=num(fl[0]['ratio']), flagged=False,
                                   derivation='unexplained pair in the holding month but the name is not held (%s): no flag, no effect on any leg' % where))
            blk['non_leg_names_with_unexplained_holding_pair'] = nl
            blk['flagged_by_reading'] = {}
            for c in COMBOS:
                hc = holding_block(R[(dn, c)], fac, dn, d, c)
                blk['flagged_by_reading'][ck(c)] = Flow(month_flag=bool(hc['flagged']), names=sorted(a for a, b, p in hc['flagged']))
            m[FAC_LABEL[fac]] = blk
            for a, b, p in h['flagged']:
                flagged_hold.append(Flow(kind='holding_flag', decision_date=iso(d), factor=FAC_LABEL[fac], id=a, leg=b, code='price_discontinuity_in_holding',
                                         prev_session=iso(SESS[p['jprev']]), session=iso(SESS[p['j']]), ratio=num(p['ratio'])))
            for sid in MAIN_IDS:
                stt = state_of(base, sid, fac)
                if stt in ('x', 'hx'):
                    fl = base[fac][sid]['flagged']
                    flagged_form.append(Flow(kind='formation_exclusion', decision_date=iso(d), factor=FAC_LABEL[fac], id=sid, code='price_discontinuity_unverified',
                                             first_pair=Flow(prev_session=iso(SESS[fl[0]['jprev']]), session=iso(SESS[fl[0]['j']]), ratio=num(fl[0]['ratio'])), pair_count=len(fl)))
        months.append(m)
    doc['months'] = months
    doc['flagged_case_list'] = dict(
        note='D79 (c): every flagged case is listed.  Whether the formation exclusions belong to this list or only the holding flags is UNRESOLVED (specs/d79_conventions.md R12); both are given, sorted by (decision date, factor, id).',
        holding_flags=flagged_hold, formation_exclusions=flagged_form,
        counts=dict(holding_flags=len(flagged_hold), formation_exclusions=len(flagged_form)),
        derivation='holding flags: leg names with an unexplained pair in the holding month (%d); formation exclusions: names in state x or hx at the signal stage under the headline reading (%d)' % (len(flagged_hold), len(flagged_form)))
    dump('04_holding_months.yaml', doc, HEADER + ['File 04: holding months of the headline legs (returns kept, month flags), flagged-case list.'])


# ======================================================================================================================
# file 05: attribution (P-W4 order) and interplay
# ======================================================================================================================
ATT_CASES = [('ATT_P5', 'ALL'), ('ATT_P5DV', 'ALL'), ('ATT_LTD', 'ALL'), ('HLD_LOS', 'D4')]


def would_flag(sid, bars_id, dj, f, fac, mw, gp='U'):
    lo, hi = window_of(fac, dj, f, mw)
    return bool([p for p in disc_pairs(bars_id, sid, lo, hi, gp, 'both', SPLITS_BY, 'X', 'd1') if not p['explained']])


def f05():
    doc = dict(schema_version=1, fixture='d79/05_attribution', guide_refs=['G p.7', 'G p.9'],
               conventions_used=['specs/wp8_conventions.md W13 (P-W4: type, identifier, listing, price, coverage, median; all failures listed, first is primary)', 'D54', 'D59', 'D70', 'D79',
                                 'specs/d79_conventions.md R5, R11'])
    doc['note'] = ('Interplay of the new code price_discontinuity_unverified with the P-W4 attribution order.  READING-INDEPENDENT facts: the WP8 failing reasons and the WP8 primary reason (price_below_min comes before every later stage); '
                   'the discontinuity of the series is present in the windows.  READING-DEPENDENT (UNRESOLVED R5, R11): whether the signal-stage code is also LISTED for a name that failed a WP8 screen (S1: no, the factor stage never evaluates a pre-excluded name; '
                   'S2: yes, appended after the WP8 reasons, requested reading; S3: the WP8 gate itself carries it after dollar_volume_below_min using the union of the two windows), '
                   'and which code is primary when a name fails both the history test and the discontinuity test of one factor.')
    cases = []
    for sid, dsel in ATT_CASES:
        recs = []
        for dn, d in DEC:
            if dsel != 'ALL' and dn != dsel:
                continue
            res = R[(dn, HEAD)]
            dj, f = res['dj'], res['f']
            w = res['wp8'][sid]
            b = BARS[sid]
            e = dict(date=iso(d), decision_id=dn,
                     wp8=dict(raw_close=num(w['raw_close']), band=num(w['band']), price_status=w['price_status'], dollar_volume_median=(num(w['dv_median']) if w['dv_median'] is not None else None),
                              failing_reasons=list(w['failing_reasons']), primary_reason=w['primary_reason'], eligible=w['eligible'],
                              derivation='raw close = %s x factor %d = %s, band %s: low %s, high %s, status %s; 60-session dollar-volume median %s (>= 1,000,000 passes); failing reasons in the P-W4 order: %s'
                                         % (dollars(int(w['close'] * 100)), w['cumulative_factor'], fstr(w['raw_close']), fstr(w['band']), fstr(w['band_low']), fstr(w['band_high']), w['price_status'],
                                            fstr(w['dv_median']) if w['dv_median'] is not None else 'unavailable', w['failing_reasons'])))
            fac_out = {}
            for fac in ('mom', 'lv'):
                fa = would_flag(sid, b, dj, f, fac, 'B')
                faA = would_flag(sid, b, dj, f, fac, 'A')
                wf = list(w['failing_reasons'])
                x = dict(discontinuity_in_window_MW_B=fa, discontinuity_in_window_MW_A=faA)
                if w['in_U'] and not w['eligible']:
                    x['failing_reasons_by_stage_reading'] = dict(
                        S1_signal_stage_never_evaluates_a_pre_excluded_name=wf,
                        S2_appended_after_the_wp8_reasons_MW_B=wf + (['price_discontinuity_unverified'] if fa else []),
                        S2_appended_after_the_wp8_reasons_MW_A=wf + (['price_discontinuity_unverified'] if faA else []))
                    x['primary_reason_every_reading'] = w['primary_reason']
                else:
                    rec = res[fac][sid]
                    tests = list(rec['tests'])
                    hist = [t for t in tests if t != 'price_discontinuity_unverified']
                    first_hist = (hist[0] if hist else None)
                    x['tests_failed'] = tests
                    x['data_level_reason_of_history_failure'] = (None if not hist else ((res[fac][sid]['missing'][0][2]) if fac == 'mom' else rec['h']['reason'][0]))
                    x['primary_by_ordering_reading'] = dict(history_test_first=first_hist, discontinuity_first='price_discontinuity_unverified' if 'price_discontinuity_unverified' in tests else first_hist)
                fac_out[FAC_LABEL[fac]] = x
            e.update(fac_out)
            recs.append(e)
        s3 = None
        cases.append(dict(id=sid, note=SEC_BY[sid]['note'], per_date=recs))
    doc['cases'] = cases
    doc['union_window_reading_S3'] = dict(
        note='Under S3 (a factor-independent WP8-level screen) the discontinuity would have to be evaluated on one window: the union of the momentum and low-vol windows is the only conservative candidate. The main world has exactly one name whose factors disagree at a date (TIM_E0329 at D3: momentum kept, low-vol excluded); under a union rule it would also leave the momentum set at D3. Not asserted (UNRESOLVED R5).',
        disagreeing_names=[Flow(id='TIM_E0329', decision_id='D3', momentum_state=state_of(R[('D3', HEAD)], 'TIM_E0329', 'mom'), lowvol_state=state_of(R[('D3', HEAD)], 'TIM_E0329', 'lv'))])
    dump('05_attribution.yaml', doc, HEADER + ['File 05: the new code against the P-W4 attribution order.'])


# ======================================================================================================================
# file 06: prefix versus full
# ======================================================================================================================
def f06():
    doc = dict(schema_version=1, fixture='d79/06_prefix_vs_full', guide_refs=['G p.6', 'G p.27', 'G p.10'],
               conventions_used=['D79 (a): only data up to the decision session are read', 'D78 U-R1 variant (a): the dated split table is the same in both runs'])
    doc['assertion'] = ('For each decision date d: run the runner on bars.csv truncated to the sessions <= d and on the full file (same dated split table). The formation-time outputs must be IDENTICAL: the WP8 gate, '
                        'every state of file 02, every ranking row and leg of file 03 (including which names are excluded by price_discontinuity_unverified). Holding-month outputs (file 04) are excluded: they need later data by definition. '
                        'Also identical after replacing every close and volume after d by an extreme value (close 99999.99, volume 1) and under three input row orders (ascending, descending, fixed shuffle).')
    doc['decision_dates'] = [iso(d) for _, d in DEC]
    doc['why_it_matters'] = [
        'TIM_AFTER (jump on 2024-02-01) and HLD_WIN / HLD_MID (jumps on 2024-02-13/14) are eligible at D1: the jump lies after d and is never read; the same names are excluded at D2 (low-vol and momentum window B).',
        'TIM_D1END (jump ON d = 2024-01-31): inside the low-vol window and momentum window B at D1, so excluded even though the formation close is the jump close (a prefix file ends exactly there).',
        'HLD_LOS (jump 2024-04-09) is a D3 leg name; the jump is invisible at D3 and flagged only in the holding month.']
    dump('06_prefix_vs_full.yaml', doc, HEADER + ['File 06: prefix-versus-full assertion for the D79 rule.'])


# ======================================================================================================================
# file 07: probes (function level, reading-dependent, NOT part of the ranked world)
# ======================================================================================================================
def probe_excluded(sid, dn, d, fac, mw='B', gp='U', edge='both', exd='X', band='d1'):
    dj, f = JOF[d], mon_idx(d)
    lo, hi = window_of(fac, dj, f, mw)
    return bool([p for p in disc_pairs(PBARS[sid], sid, lo, hi, gp, edge, PSPLITS_BY, exd, band) if not p['explained']])


def month_end_level_flag(sid, d):
    f = mon_idx(d)
    cl = [PBARS[sid][ME[m]][0] for m in range(f - 12, f)]
    return any(F(b, a) >= UP or F(b, a) <= DOWN for a, b in zip(cl, cl[1:])), cl


def f07():
    doc = dict(schema_version=1, fixture='d79/07_probes', guide_refs=['G p.10', 'G p.9'],
               conventions_used=['specs/d79_conventions.md R3 (EDGE), R6 (explanation date and band), R2 (daily versus month-end levels)', 'D42 (date uncertainty), D45 (cent band)'])
    doc['note'] = ('Probe world (probes_bars.csv, evaluated by the rule function only, never ranked): every outcome here depends on a reading that is UNRESOLVED. The tables give the outcome under EACH reading so that '
                   'whichever reading the orchestrator freezes can be asserted. Nothing here is a headline expectation. The same outcome holds at all four decision dates and in both factors unless a `by_date` table says otherwise.')
    probes = []
    # accepted-split probes
    for sid in ('PRB_SPL_E1', 'PRB_SPL_BAND', 'PRB_SPL_TOL'):
        sec = next(s for s in PROBES if s['id'] == sid)
        jp = jump_pairs(sid, PBARS[sid], sec, PSPLITS_BY)[0]
        tab = {}
        for exd in ('X', 'W'):
            for band in ('d1', 'd1s', 'd2'):
                vals = set()
                for dn, d in DEC:
                    for fac in ('mom', 'lv'):
                        vals.add(probe_excluded(sid, dn, d, fac, exd=exd, band=band))
                assert len(vals) == 1
                tab['EXD_%s_BAND_%s' % (exd, band)] = 'excluded' if vals.pop() else 'kept'
        Fc = PSPLITS_BY[sid][0]['factor']
        dev = abs(jp['c'] * Fc - jp['cprev'])
        probes.append(dict(id=sid, note=sec['note'], pair=pair_rec(sid, jp) | {}, ratio_flagged_raw=(jp['c'] >= 10 * jp['cprev'] or 10 * jp['c'] <= jp['cprev']),
                           deviation_cents=num(dev), band_d1_cents=num(F(Fc, 2)), band_d2_cents=num(F(Fc + 1, 2)),
                           step_session=iso(SESS[jp['j']]), split_effective_date=PSPLITS_BY[sid][0]['effective_date'], uncertain_from_date=PSPLITS_BY[sid][0]['uncertain_from_date'],
                           outcome_by_reading=tab,
                           derivation='step %s -> %s on %s; |c x F - c_prev| = |%d x %d - %d| = %s cents; band d1 = %s cents (inclusive: explained iff deviation <= band; d1s strict), d2 = %s cents; date test X: step session == %s (%s); date test W: %s <= step session <= %s (%s). '
                                      'An unexplained flagged pair excludes the name.'
                                      % (dollars(jp['cprev']), dollars(jp['c']), iso(SESS[jp['j']]), jp['c'], Fc, jp['cprev'], fstr(dev), fstr(F(Fc, 2)), fstr(F(Fc + 1, 2)), PSPLITS_BY[sid][0]['effective_date'],
                                         'yes' if iso(SESS[jp['j']]) == PSPLITS_BY[sid][0]['effective_date'] else 'no', PSPLITS_BY[sid][0]['uncertain_from_date'], PSPLITS_BY[sid][0]['effective_date'],
                                         'inside' if JOF[D(PSPLITS_BY[sid][0]['uncertain_from_date'])] <= jp['j'] <= JOF[D(PSPLITS_BY[sid][0]['effective_date'])] else 'outside')))
    # gradual rise: daily versus month-end levels
    sid = 'PRB_GRAD'
    allp = disc_pairs(PBARS[sid], sid, 0, len(SESS) - 1, 'U', 'both', PSPLITS_BY, 'X', 'd1')
    lvl = {}
    for dn, d in DEC:
        flag, cl = month_end_level_flag(sid, d)
        lvl[dn] = Flow(momentum_month_end_levels_flagged=flag, month_end_closes=[dollars(c) for c in cl])
    probes.append(dict(id=sid, note=next(s for s in PROBES if s['id'] == sid)['note'],
                       daily_pairs_flagged=len(allp), daily_reading_outcome='kept (momentum and low-vol, every date)',
                       month_end_levels_reading_outcome={dn: ('excluded' if lvl[dn]['momentum_month_end_levels_flagged'] else 'kept') for dn, _ in DEC},
                       month_end_levels_detail=lvl,
                       closes=[Flow(session=iso(SESS[j]), close=dollars(c)) for j, c in usable(PBARS[sid]) if JOF[D('2023-09-12')] <= j <= JOF[D('2023-09-18')]],
                       derivation='daily ratios 2.2, 2.2, 2.2 (each < 10: no single-session pair is flagged); 20.00 -> 44.00 -> 96.80 -> 212.96 = 20.00 x 2.2^3 = 20.00 x 10.648; consecutive month-end closes 2023-08-31 = 20.00 and 2023-09-29 = 212.96: ratio 10.648 >= 10, flagged only if the test is applied to month-end levels (a reading D79 "single-session" argues against)'))
    # window edge with a gap
    sid = 'PRB_EDGEGAP'
    by_date = {}
    for dn, d in DEC:
        by_date[dn] = Flow(**{'EDGE_both': 'excluded' if probe_excluded(sid, dn, d, 'lv', edge='both') else 'kept',
                              'EDGE_later': 'excluded' if probe_excluded(sid, dn, d, 'lv', edge='later') else 'kept'})
        for fac in ('mom',):
            for edge in ('both', 'later'):
                assert probe_excluded(sid, dn, d, fac, edge=edge) == probe_excluded(sid, dn, d, 'lv', edge=edge)
    probes.append(dict(id=sid, note=next(s for s in PROBES if s['id'] == sid)['note'], by_date=by_date,
                       derivation='usable closes 2023-02-27 (20.00) and 2023-03-01 (200.00), ratio 10 (2023-02-28 is a zero-OHLC row, volume 0, a missing quote). D1 windows start before 2023-02-27: the pair is inside; D2 windows start on 2023-02-28 '
                                  '(low-vol anchor, momentum month-end t-13): the later close 2023-03-01 is inside, the earlier close 2023-02-27 is outside; D3, D4 windows start after 2023-03-01. EDGE_both counts a pair only if both closes are inside; EDGE_later if the later close is inside'))
    doc['probes'] = probes
    dump('07_probes.yaml', doc, HEADER + ['File 07: reading-dependent probes at function level (explanation date and band, daily versus month-end levels, window edge with a gap).'])


# ======================================================================================================================
def main():
    n1 = write_bars(os.path.join(HERE, 'bars.csv'), BARS, SECS)
    n2 = write_bars(os.path.join(HERE, 'probes_bars.csv'), PBARS, PROBES)
    f00(); f01(); f02(); f03(); f04(); f05(); f06(); f07()
    print('wrote bars.csv rows', n1, 'probes_bars.csv rows', n2)


if __name__ == '__main__':
    if '--explore' in sys.argv:
        for dn, d in DEC:
            r = R[(dn, HEAD)]
            print(dn, 'mom N', r['mom_N'], 'lv N', r['lv_N'])
    else:
        main()
