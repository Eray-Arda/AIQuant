#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""Independent self-check of the D79 (price discontinuity) hand fixtures.  stdlib + PyYAML + fractions + decimal only;
imports no project code and nothing from build_fixture.py.

It reads bars.csv, probes_bars.csv and 00_inputs.yaml (formulas, split events, windows) and re-derives, with its own code and in a
deliberately different style from the generator (arrays indexed by session, integer-cent comparisons, a position-counting rank,
variance by the sum of squared deviations from the mean, a read guard that raises on any access after the decision session),
everything the other files claim:

  A  the NYSE closures 2023-2024 from RULES (scan of every day), asserted equal to the published lists; the 337 sessions, month-ends
  B  bars.csv / probes_bars.csv invariants and a regeneration of every bar from the family formulas of 00_inputs.yaml
  C  the pair rule (c >= 10 c_prev or 10 c <= c_prev in integer cents), windows (low-vol 253 closes; momentum A and B), the split
     explanation, usable-consecutive versus adjacent-only pairs
  D  WP8 screens per date (raw close band, 60-session all-usable dollar volume, median of 60), signal-stage tests (history, discontinuity),
     momentum signal and the TR identity, exact low-vol variance, ranking by the counting formula, legs floor(0.2 N), availability
  E  holding months: returns kept, flags, month flag, R_high, R_low, spread, funded, non-leg names, the flagged-case list
  F  attribution (P-W4) facts, probes (explanation date and band, daily vs month-end levels, window edge with a gap)
  G  prefix-versus-full (read guard), perturbation after d, input-order permutations
  H  structure: every number mapping sits under a derivation, decimals agree with fractions, reason codes in the vocabulary
  I  literal anchors computed by hand (independent of every formula above)

Exit code 0 only if everything agrees.   Usage: python3 verify_oracle.py   (run from anywhere)
"""
from __future__ import annotations

import csv
import datetime as dt
import itertools
import math
import os
import random
import sys
from decimal import Decimal, getcontext
from fractions import Fraction as Fr

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
getcontext().prec = 80
FAILURES = []
CHECKS = 0


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def loadyaml(name):
    with open(os.path.join(HERE, name)) as fh:
        return yaml.safe_load(fh)


def fnum(x):
    """a {fraction,...} mapping or a plain string/int -> Fraction"""
    if isinstance(x, dict):
        return Fr(x['fraction']) if 'fraction' in x else Fr(x['exact_square'])
    return Fr(x)


# ======================================================================================================================
# A  calendar from rules (scan every day of the year; a different method from the generator)
# ======================================================================================================================
def gregorian_easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return dt.date(y, month, day)


def closures_by_scan(y):
    out = set()
    easter = gregorian_easter(y)
    for ordinal in range(1, 367):
        try:
            d = dt.date(y, 1, 1) + dt.timedelta(days=ordinal - 1)
        except OverflowError:
            break
        if d.year != y:
            break
        wd, dom, mo = d.weekday(), d.day, d.month
        # New Year: Sunday 1 Jan -> Monday 2 Jan; a Saturday 1 Jan closes nothing
        if mo == 1 and ((dom == 1 and wd < 5) or (dom == 2 and wd == 0)):
            out.add(d)
        if mo == 1 and wd == 0 and 15 <= dom <= 21:
            out.add(d)                                            # third Monday of January
        if mo == 2 and wd == 0 and 15 <= dom <= 21:
            out.add(d)                                            # third Monday of February
        if d == easter - dt.timedelta(days=2):
            out.add(d)                                            # Good Friday
        if mo == 5 and wd == 0 and dom >= 25:
            out.add(d)                                            # last Monday of May
        # Juneteenth (19 June): Saturday -> Friday 18, Sunday -> Monday 20
        if mo == 6 and ((dom == 19 and wd < 5) or (dom == 18 and wd == 4) or (dom == 20 and wd == 0)):
            out.add(d)
        # Independence Day (4 July): Saturday -> Friday 3, Sunday -> Monday 5
        if mo == 7 and ((dom == 4 and wd < 5) or (dom == 3 and wd == 4) or (dom == 5 and wd == 0)):
            out.add(d)
        if mo == 9 and wd == 0 and dom <= 7:
            out.add(d)                                            # Labor Day
        if mo == 11 and wd == 3 and 22 <= dom <= 28:
            out.add(d)                                            # Thanksgiving
        # Christmas: Saturday -> Friday 24, Sunday -> Monday 26
        if mo == 12 and ((dom == 25 and wd < 5) or (dom == 24 and wd == 4) or (dom == 26 and wd == 0)):
            out.add(d)
    return out


PUBLISHED = {2023: ['2023-01-02', '2023-01-16', '2023-02-20', '2023-04-07', '2023-05-29', '2023-06-19', '2023-07-04', '2023-09-04', '2023-11-23', '2023-12-25'],
             2024: ['2024-01-01', '2024-01-15', '2024-02-19', '2024-03-29', '2024-05-27', '2024-06-19', '2024-07-04', '2024-09-02', '2024-11-28', '2024-12-25']}


def build_calendar():
    hol = set()
    for y in (2023, 2024):
        got = sorted(d.isoformat() for d in closures_by_scan(y))
        check(got == PUBLISHED[y], 'A: closures %d from rules differ from the published list: %s' % (y, got))
        hol |= {d.isoformat() for d in closures_by_scan(y)}
    sessions = []
    day = dt.date(2023, 1, 30)
    while day <= dt.date(2024, 5, 31):
        if day.weekday() < 5 and day.isoformat() not in hol:
            sessions.append(day.isoformat())
        day += dt.timedelta(days=1)
    return sessions


SESSIONS = build_calendar()
IDX = {s: i for i, s in enumerate(SESSIONS)}
check(len(SESSIONS) == 337, 'A: 337 sessions')
MONTH_LAST = {}
for _s in SESSIONS:
    MONTH_LAST[_s[:7]] = _s
MONTHS = sorted(MONTH_LAST)                                       # '2023-01'.. '2024-05'
ME_J = {i + 1: IDX[MONTH_LAST[m]] for i, m in enumerate(MONTHS)}  # month number 1..17 -> session index of its last session
DECISIONS = [('D1', '2024-01-31'), ('D2', '2024-02-29'), ('D3', '2024-03-28'), ('D4', '2024-04-30')]
for _n, _d in DECISIONS:
    check(MONTH_LAST[_d[:7]] == _d, 'A: %s is the last session of its month' % _d)


def month_number(session):
    y, m = int(session[:4]), int(session[5:7])
    return (y - 2023) * 12 + m


# ======================================================================================================================
# B  world: bars regenerated from the formulas of 00_inputs.yaml and compared with the CSV files
# ======================================================================================================================
INP = loadyaml('00_inputs.yaml')


def read_csv(name):
    rows = []
    with open(os.path.join(HERE, name), newline='') as fh:
        rd = csv.reader(fh)
        header = next(rd)
        check(header == ['id', 'session', 'close', 'volume', 'dividend'], 'B: %s header' % name)
        for r in rd:
            rows.append(r)
    return rows


def parse_cents(txt):
    whole, frac = txt.split('.')
    check(len(frac) == 2, 'B: close %s must have two decimals' % txt)
    return int(whole) * 100 + int(frac)


def csv_to_world(rows, ids_expected):
    px, vol = {}, {}
    last_key = None
    for sid, ses, close, v, div in rows:
        key = (sid, ses)
        check(last_key is None or key > last_key, 'B: rows sorted by (id, session) and unique: %s' % (key,))
        last_key = key
        check(div == '', 'B: dividend column empty')
        check(ses in IDX, 'B: session %s is an NYSE session of the range' % ses)
        px.setdefault(sid, [None] * len(SESSIONS))[IDX[ses]] = parse_cents(close)
        vol.setdefault(sid, [None] * len(SESSIONS))[IDX[ses]] = int(v)
    check(sorted(px) == sorted(ids_expected), 'B: security ids of the CSV equal the declared ids')
    return px, vol


def regenerate(sec):
    """expected (px, vol) arrays of one security from its declared formula"""
    px, vol = [None] * len(SESSIONS), [None] * len(SESSIONS)
    first = IDX[sec['first_row']] if sec['first_row'] in IDX else None
    fam = sec['family']
    for j, ses in enumerate(SESSIONS):
        if ses < sec['first_row'] or ses in sec.get('absent_rows', []):
            continue
        if ses in sec.get('zero_ohlc_rows', {}):
            px[j], vol[j] = 0, sec['zero_ohlc_rows'][ses]
            continue
        mult = Fr(1)
        for sh in sec.get('shifts', []):
            if ses >= sh['date']:
                mult *= Fr(sh['ratio'])
        if fam['kind'] == 'STEP':
            base = 100 * (fam['P0'] + fam['s'] * month_number(ses))
        else:
            base = fam['flat_cents']
        c = base * mult
        check(c.denominator == 1 and c > 0, 'B: integral positive cents for %s on %s' % (sec['id'], ses))
        px[j] = int(c)
        vol[j] = sec['vol_even'] if j % 2 == 0 else sec['vol_even'] + 1
    return px, vol


MAIN_SECS = INP['securities']
PROBE_SECS = INP['probe_securities']
PX, VOL = csv_to_world(read_csv('bars.csv'), [s['id'] for s in MAIN_SECS])
PPX, PVOL = csv_to_world(read_csv('probes_bars.csv'), [s['id'] for s in PROBE_SECS])
for _secs, _px, _vol, _nm in ((MAIN_SECS, PX, VOL, 'bars.csv'), (PROBE_SECS, PPX, PVOL, 'probes_bars.csv')):
    for _s in _secs:
        epx, evol = regenerate(_s)
        check(epx == _px[_s['id']] and evol == _vol[_s['id']], 'B: %s regenerates from the formula (%s)' % (_s['id'], _nm))
check(INP['bars_files']['main']['rows'] == sum(1 for v in PX.values() for x in v if x is not None), 'B: row count of bars.csv')
check(INP['bars_files']['probes']['rows'] == sum(1 for v in PPX.values() for x in v if x is not None), 'B: row count of probes_bars.csv')
check(INP['calendar']['sessions'] == SESSIONS, 'B: calendar sessions of 00_inputs equal the rule-generated sessions')
check(INP['calendar']['holidays_2023'] == PUBLISHED[2023] and INP['calendar']['holidays_2024'] == PUBLISHED[2024], 'B: holiday lists')
check(INP['calendar']['month_end_sessions'] == {m: MONTH_LAST[m] for m in MONTHS}, 'B: month-end sessions')

# no false split signature: no 60 consecutive usable positive-volume rows share a divisor above 1 (consecutive volumes differ by 1)
for _world, _v in ((PX, VOL), (PPX, PVOL)):
    for sid in _world:
        rows = [VOL_ for VOL_ in ((_v[sid][j]) for j in range(len(SESSIONS)) if _world[sid][j] not in (None, 0) and _v[sid][j])]
        for a in range(0, max(0, len(rows) - 59)):
            g = 0
            for x in rows[a:a + 60]:
                g = math.gcd(g, x)
                if g == 1:
                    break
            check(g == 1, 'B: %s has a 60-row window with a common volume divisor %d' % (sid, g))
            if g != 1:
                break

# ======================================================================================================================
# C/D  the rule engine (own implementation)
# ======================================================================================================================
SPLITS = {}
for e in INP['split_events_accepted']:
    SPLITS.setdefault(e['id'], []).append(e)
PSPLITS = {}
for e in INP['probe_split_events_accepted']:
    PSPLITS.setdefault(e['id'], []).append(e)


class Guard(Exception):
    pass


class View:
    """read-only access to the price arrays with a hard limit: any read after `limit` raises (look-ahead guard)"""

    def __init__(self, px, vol, limit=None):
        self.px, self.vol, self.limit = px, vol, limit

    def c(self, sid, j):
        if self.limit is not None and j > self.limit:
            raise Guard('read of %s at session index %d after the decision session %d' % (sid, j, self.limit))
        return self.px[sid][j]

    def v(self, sid, j):
        if self.limit is not None and j > self.limit:
            raise Guard('volume read of %s at session index %d after the decision session %d' % (sid, j, self.limit))
        return self.vol[sid][j]


def is_jump(cp, c):
    """exact test in integer cents; equality counts"""
    return c >= 10 * cp or 10 * c <= cp


def usable_js(view, sid, upto):
    return [j for j in range(0, upto + 1) if (view.c(sid, j) or 0) > 0]


def explained_by_split(splits, sid, jprev, j, cp, c, exd='X', band='d1'):
    for e in splits.get(sid, []):
        Ej = IDX[e['effective_date']]
        first = IDX[e['uncertain_from_date']] if exd == 'W' else Ej
        if not (first <= j <= Ej):
            continue
        Fc = e['factor']
        dev2 = abs(c * Fc - cp) * 2                  # twice the deviation in cents
        if band == 'd1' and dev2 <= Fc:
            return True
        if band == 'd1s' and dev2 < Fc:
            return True
        if band == 'd2' and dev2 <= Fc + 1:
            return True
    return False


def jump_pairs_in(view, sid, lo, hi, upto, splits, gp='U', edge='both', exd='X', band='d1', js=None):
    """unexplained flagged pairs of the window [lo, hi] (sessions indices); `upto` bounds every read"""
    if js is None:
        js = usable_js(view, sid, upto)
    found = []
    for a, b in zip(js, js[1:]):
        if gp == 'Ad' and b != a + 1:
            continue
        inside = (lo <= a and b <= hi) if edge == 'both' else (lo <= b <= hi)
        if not inside:
            continue
        cp, c = view.c(sid, a), view.c(sid, b)
        if is_jump(cp, c) and not explained_by_split(splits, sid, a, b, cp, c, exd, band):
            found.append((a, b, cp, c))
    return found


def window_lv(dj):
    return dj - 252, dj


def window_mom(dj, fmonth, mw):
    return ME_J[fmonth - 12], (ME_J[fmonth - 1] if mw == 'A' else dj)


def reason_of_missing(view, sid, j, dj):
    first = next(i for i in range(dj + 1) if view.c(sid, i) is not None)      # first row on or before the decision session (guarded reads)
    if j < first:
        return 'pre_listing'
    c = view.c(sid, j)
    if c == 0:
        return 'no_trade' if view.v(sid, j) == 0 else 'unknown'
    return 'unknown'


def wp8(view, sid, dj, splits):
    """-> dict(in_U, eligible, failing, price_status, raw, band, dv_median, ...)"""
    c = view.c(sid, dj)
    if not c:
        return dict(in_U=False, eligible=False, failing=['no_quote_on_formation_session'])
    cum = 1
    for e in splits.get(sid, []):
        if IDX[e['effective_date']] > dj:
            cum *= e['factor']
    raw = Fr(c, 100) * cum
    band = Fr(5, 1000) * cum
    if raw - band >= 5:
        status = 'pass'
    elif raw + band < 5:
        status = 'fail'
    else:
        status = 'straddles'
    dvs, complete = [], True
    for j in range(dj - 59, dj + 1):
        cc = view.c(sid, j)
        if cc:
            dvs.append(Fr(cc * view.v(sid, j), 100))
        else:
            complete = False
    med = None
    if complete:
        ordered = sorted(dvs)
        med = (ordered[29] + ordered[30]) / 2
    failing = []
    if status == 'fail':
        failing.append('price_below_min')
    if status == 'straddles':
        failing.append('price_band_straddles_5usd')
    if not complete:
        failing.append('dollar_volume_window_incomplete')
    elif med < 1000000:
        failing.append('dollar_volume_below_min')
    return dict(in_U=True, eligible=not failing, failing=failing, price_status=status, raw=raw, band=band, median=med, close=Fr(c, 100), cum=cum)


def momentum_part(view, sid, dj, fmonth, mw, gp, splits, js=None):
    closes = []
    missing = []
    for mnum in range(fmonth - 12, fmonth):
        j = ME_J[mnum]
        cc = view.c(sid, j)
        if cc:
            closes.append(cc)
        else:
            missing.append((mnum, reason_of_missing(view, sid, j, dj)))
    lo, hi = window_mom(dj, fmonth, mw)
    jumps = jump_pairs_in(view, sid, lo, hi, dj, splits, gp, js=js)
    tests = []
    if missing:
        tests.append('MISSING_RETURN_IN_WINDOW')
    if jumps:
        tests.append('price_discontinuity_unverified')
    return dict(closes=closes, missing=missing, jumps=jumps, tests=tests)


def lowvol_part(view, sid, dj, gp, splits, js=None):
    def good(j):
        c = view.c(sid, j)
        return bool(c) and bool(view.v(sid, j))
    slot_ok = {j: (good(j) and good(j - 1)) for j in range(dj - 251, dj + 1)}
    n_valid = sum(slot_ok.values())
    longest, run = 0, 0
    for j in range(dj - 251, dj + 1):
        run = 0 if slot_ok[j] else run + 1
        longest = max(longest, run)
    # earliest invalid slot -> reason
    reason = None
    for j in range(dj - 251, dj + 1):
        if not slot_ok[j]:
            bad = j - 1 if not good(j - 1) else j
            if view.c(sid, bad) and not view.v(sid, bad):
                reason = 'no_trade'
            else:
                reason = reason_of_missing(view, sid, bad, dj)
            break
    lo, hi = window_lv(dj)
    jumps = jump_pairs_in(view, sid, lo, hi, dj, splits, gp, js=js)
    tests = []
    if n_valid < 240:
        tests.append('BELOW_MIN_VALID_OBSERVATIONS')
    if longest > 5:
        tests.append('MAX_GAP_EXCEEDED')
    if jumps:
        tests.append('price_discontinuity_unverified')
    rets = [Fr(view.c(sid, j), view.c(sid, j - 1)) - 1 for j in range(dj - 251, dj + 1) if slot_ok[j]]
    return dict(n_valid=n_valid, n_invalid=252 - n_valid, longest=longest, reason=reason, jumps=jumps, tests=tests, rets=rets)


def exact_sample_variance(xs):
    n = len(xs)
    mean = sum(xs, Fr(0)) / n
    ssd = sum(((x - mean) * (x - mean) for x in xs), Fr(0))
    return ssd / (n - 1)


def formation(view, ids, dname, d, mw, gp, splits):
    """everything at one decision date for one reading; reads only sessions <= d (the view guard enforces it)"""
    dj, fm = IDX[d], month_number(d)
    out = dict(wp8={}, mom={}, lv={}, state={})
    for sid in ids:
        w = wp8(view, sid, dj, splits)
        out['wp8'][sid] = w
        if not w['in_U']:
            for fac in ('mom', 'lv'):
                out['state'][(sid, fac)] = 'O'
            continue
        if not w['eligible']:
            for fac in ('mom', 'lv'):
                out['state'][(sid, fac)] = 'W'
            continue
        js = usable_js(view, sid, dj)
        out['mom'][sid] = momentum_part(view, sid, dj, fm, mw, gp, splits, js)
        out['lv'][sid] = lowvol_part(view, sid, dj, gp, splits, js)
        for fac in ('mom', 'lv'):
            t = out[fac][sid]['tests']
            hist = any(x != 'price_discontinuity_unverified' for x in t)
            disc = 'price_discontinuity_unverified' in t
            out['state'][(sid, fac)] = 'hx' if hist and disc else ('h' if hist else ('x' if disc else '.'))
    for fac in ('mom', 'lv'):
        elig = [sid for sid in ids if out['state'].get((sid, fac)) == '.']
        key = {}
        for sid in elig:
            if fac == 'mom':
                cl = out['mom'][sid]['closes']
                key[sid] = Fr(cl[-1], cl[0]) - 1
            else:
                var = exact_sample_variance(out['lv'][sid]['rets'])
                out['lv'][sid]['variance'] = var
                out['lv'][sid]['annvar'] = 252 * var
                key[sid] = -252 * var
        N = len(elig)
        k = (N * 2) // 10                       # floor(0.2 N) with integers: floor(2N/10)
        avail = N >= 100 and k >= 20
        pos = {}
        for sid in elig:
            pos[sid] = 1 + sum(1 for o in elig if key[o] > key[sid]) + sum(1 for o in elig if key[o] == key[sid] and o < sid)
        out[fac + '_N'], out[fac + '_k'], out[fac + '_avail'] = N, k, avail
        out[fac + '_pos'], out[fac + '_key'] = pos, key
        out[fac + '_leg'] = {sid: (('top' if pos[sid] <= k else ('bottom' if pos[sid] > N - k else 'middle')) if avail else None) for sid in elig}
    return out


ALL_IDS = sorted(PX)
CORE = [s['id'] for s in MAIN_SECS if s['group'] == 'CORE']
NONCORE = [s['id'] for s in MAIN_SECS if s['group'] != 'CORE']
FULL = View(PX, VOL, None)
COMBOS = [('B', 'U'), ('A', 'U'), ('B', 'Ad'), ('A', 'Ad')]
HEAD = ('B', 'U')
RES = {}
for dn, d in DECISIONS:
    for c in COMBOS:
        RES[(dn, c)] = formation(View(PX, VOL, IDX[d]), ALL_IDS, dn, d, c[0], c[1], SPLITS)   # guarded: raises if anything after d is read

LEGWORD = {'mom': {'top': 'winner', 'bottom': 'loser'}, 'lv': {'top': 'long', 'bottom': 'short'}}
FACNAME = {'mom': 'momentum', 'lv': 'lowvol'}


def leglabel(fac, leg):
    return leg if leg in (None, 'middle') else LEGWORD[fac][leg]


def ranked(res, fac):
    return sorted(res[fac + '_pos'], key=lambda s: res[fac + '_pos'][s])


def legs(res, fac):
    order = ranked(res, fac)
    k, N = res[fac + '_k'], res[fac + '_N']
    return order[:k], order[N - k:]


def state(res, sid, fac):
    return res['state'][(sid, fac)]


# ======================================================================================================================
# number comparison helpers (own decimal logic)
# ======================================================================================================================
def num_ok(node, value, what):
    """node is {fraction, decimal, decimal_is_exact} (or {exact_square, ...}); value an exact Fraction"""
    if not isinstance(node, dict) or 'fraction' not in node:
        check(False, '%s: not a number mapping: %r' % (what, node))
        return
    check(Fr(node['fraction']) == value, '%s: fraction %s != %s' % (what, node['fraction'], value))
    dec = Decimal(node['decimal'])
    exact = Decimal(value.numerator) / Decimal(value.denominator)
    if node['decimal_is_exact']:
        check(dec == exact, '%s: decimal %s is not exact for %s' % (what, node['decimal'], value))
    else:
        # within half a unit of the 15th significant digit
        if value != 0:
            ulp = Decimal(1).scaleb(exact.adjusted() - 14)
            check(abs(dec - exact) <= ulp / 2 + Decimal(10) ** -60, '%s: decimal %s is not the 15-digit rounding of %s' % (what, node['decimal'], value))
        # an inexact flag must really be inexact
        d = value.denominator
        for p in (2, 5):
            while d % p == 0:
                d //= p
        check(d != 1, '%s: flagged inexact but the value %s is a terminating decimal' % (what, value))


def vol_ok(node, annvar, what):
    """vol = sqrt(annvar): rational if a perfect square, else {exact_square, decimal 25 digits}"""
    n, dd = annvar.numerator, annvar.denominator
    rn, rd = math.isqrt(n), math.isqrt(dd)
    if rn * rn == n and rd * rd == dd:
        num_ok(node, Fr(rn, rd), what + ' (perfect square vol)')
        return
    check('exact_square' in node and Fr(node['exact_square']) == annvar, '%s: exact_square' % what)
    check(node.get('decimal_is_exact') is False and node.get('decimal_significant_digits') == 25, '%s: sqrt flags' % what)
    # integer square root cross-check of the first 22 significant digits
    k = 40
    value_scaled = math.isqrt((n * 10 ** (2 * k)) // dd)       # floor(sqrt(n/dd) * 10^k)
    txt = str(value_scaled)
    given = node['decimal'].replace('.', '').lstrip('0')
    check(given[:22] == txt[:22], '%s: decimal %s vs integer sqrt %s' % (what, node['decimal'], txt[:22]))
    check(len(given.rstrip('0')) <= 25, '%s: at most 25 significant digits' % what)


# ======================================================================================================================
# structure check (H)
# ======================================================================================================================
VOCAB = {'pre_listing', 'no_trade', 'outage', 'late_publication', 'schema_error', 'terminated', 'unknown',
         'price_below_min', 'price_band_straddles_5usd', 'price_split_date_uncertain', 'dollar_volume_window_incomplete', 'dollar_volume_below_min',
         'price_discontinuity_unverified', 'price_discontinuity_in_holding', 'MISSING_RETURN_IN_WINDOW', 'BELOW_MIN_VALID_OBSERVATIONS', 'MAX_GAP_EXCEEDED',
         'BELOW_MIN_LEG_NAMES', 'BELOW_MIN_TOTAL_NAMES', 'no_quote_on_formation_session'}


def walk_numbers(node, under, where, report):
    if isinstance(node, dict):
        here = under or any('derivation' in str(k) for k in node)
        if ('fraction' in node and 'decimal' in node) or 'exact_square' in node:
            if not here:
                report.append(where)
        for k, v in node.items():
            walk_numbers(v, here, where + '/' + str(k), report)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk_numbers(v, under, where + '[%d]' % i, report)


def walk_codes(node, bad):
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ('reason_code', 'primary_reason', 'code') and isinstance(v, str) and v not in VOCAB:
                bad.append((k, v))
            walk_codes(v, bad)
    elif isinstance(node, list):
        for v in node:
            walk_codes(v, bad)


DOCS = {n: loadyaml(n) for n in ('00_inputs.yaml', '01_pair_evaluations.yaml', '02_formation_outcomes.yaml', '03_rankings_and_legs.yaml',
                                 '04_holding_months.yaml', '05_attribution.yaml', '06_prefix_vs_full.yaml', '07_probes.yaml')}
for _n, _doc in DOCS.items():
    _rep = []
    walk_numbers(_doc, False, _n, _rep)
    check(not _rep, 'H: numbers without a derivation in %s: %s' % (_n, _rep[:5]))
    _bad = []
    walk_codes(_doc, _bad)
    check(not _bad, 'H: codes outside the vocabulary in %s: %s' % (_n, _bad[:5]))
    check(_doc.get('schema_version') == 1, 'H: schema_version of %s' % _n)

# ======================================================================================================================
# file 01: pair evaluations
# ======================================================================================================================
D01 = DOCS['01_pair_evaluations.yaml']
sec_by_id = {s['id']: s for s in MAIN_SECS}
case_ids = [c['id'] for c in D01['cases']]
check(case_ids == NONCORE, '01: cases are the non-core securities in file order')
for case in D01['cases']:
    sid = case['id']
    sec = sec_by_id[sid]
    js = [j for j in range(len(SESSIONS)) if PX[sid][j]]
    # pair around every declared shift
    check(len(case['jump_pairs']) == len(sec.get('shifts', [])), '01 %s: one jump pair per shift' % sid)
    for rec, sh in zip(case['jump_pairs'], sec.get('shifts', [])):
        first_after = next(j for j in js if SESSIONS[j] >= sh['date'])
        prev = max(j for j in js if j < first_after)
        cp, c = PX[sid][prev], PX[sid][first_after]
        check(rec['prev_session'] == SESSIONS[prev] and rec['session'] == SESSIONS[first_after], '01 %s: pair sessions' % sid)
        check(rec['prev_close'] == '%d.%02d' % (cp // 100, cp % 100) and rec['close'] == '%d.%02d' % (c // 100, c % 100), '01 %s: pair closes' % sid)
        num_ok(rec['ratio'], Fr(c, cp), '01 %s ratio' % sid)
        check(rec['ge_10'] == (c >= 10 * cp) and rec['le_one_tenth'] == (10 * c <= cp) and rec['flagged_raw'] == is_jump(cp, c), '01 %s: exact tests' % sid)
        check(rec['adjacent_sessions'] == (first_after - prev == 1), '01 %s: adjacency' % sid)
        expl = explained_by_split(SPLITS, sid, prev, first_after, cp, c, 'X', 'd1')
        check(rec['explained_by_accepted_split'] == expl, '01 %s: explained flag' % sid)
        fl = float(Decimal(rec['close'])) / float(Decimal(rec['prev_close']))
        check(rec['float64_ratio'] == repr(fl), '01 %s: float64 ratio repr %s' % (sid, rec['float64_ratio']))
        check(rec['float64_ge_10'] == (fl >= 10.0) and rec['float64_le_0_1'] == (fl <= 0.1), '01 %s: float comparisons' % sid)
        check(rec['float64_agrees_with_exact'] == ((fl >= 10.0 or fl <= 0.1) == is_jump(cp, c)), '01 %s: float agreement flag' % sid)
        if sid in SPLITS:
            for ex, e in zip(rec['split_explanation'], SPLITS[sid]):
                dev2 = abs(c * e['factor'] - cp) * 2
                num_ok(ex['deviation_cents'], Fr(dev2, 2), '01 %s deviation' % sid)
                num_ok(ex['tolerance_cents_d1'], Fr(e['factor'], 2), '01 %s tolerance' % sid)
                check(ex['step_session_equals_effective_date'] == (SESSIONS[first_after] == e['effective_date']), '01 %s: step date test' % sid)
                check(ex['explained_exd_X_band_d1'] == (SESSIONS[first_after] == e['effective_date'] and dev2 <= e['factor']), '01 %s: explained (X, d1)' % sid)
    for key, gp in (('flagged_pairs_full_series_usable_consecutive', 'U'), ('flagged_pairs_full_series_adjacent_only', 'Ad')):
        raw = [(a, b) for a, b in zip(js, js[1:]) if (gp == 'U' or b == a + 1) and is_jump(PX[sid][a], PX[sid][b])]
        unexp = [(a, b) for a, b in raw if not explained_by_split(SPLITS, sid, a, b, PX[sid][a], PX[sid][b])]
        blk = case[key]
        check(blk['raw_count'] == len(raw), '01 %s %s raw count' % (sid, key))
        got = [(IDX[p['prev_session']], IDX[p['session']]) for p in blk['unexplained']]
        check(got == unexp, '01 %s %s unexplained pairs' % (sid, key))
        for p, (a, b) in zip(blk['unexplained'], unexp):
            num_ok(p['ratio'], Fr(PX[sid][b], PX[sid][a]), '01 %s %s ratio' % (sid, key))
# core names
lo_r = hi_r = None
n_pairs = 0
for sid in CORE:
    js = [j for j in range(len(SESSIONS)) if PX[sid][j]]
    for a, b in zip(js, js[1:]):
        r = Fr(PX[sid][b], PX[sid][a])
        n_pairs += 1
        check(not is_jump(PX[sid][a], PX[sid][b]), '01: core %s has a flagged pair' % sid)
        lo_r = r if lo_r is None or r < lo_r else lo_r
        hi_r = r if hi_r is None or r > hi_r else hi_r
cn = D01['core_names']
check(cn['count'] == len(CORE) == 109 and cn['pairs_examined'] == n_pairs and cn['flagged_pairs'] == 0, '01: core summary counts')
num_ok(cn['smallest_pair_ratio']['ratio'], lo_r, '01 core smallest')
num_ok(cn['largest_pair_ratio']['ratio'], hi_r, '01 core largest')

# ======================================================================================================================
# file 02: formation outcomes
# ======================================================================================================================
D02 = DOCS['02_formation_outcomes.yaml']
check([m['id'] for m in D02['months']] == [x[0] for x in DECISIONS], '02: months D1..D4')
for m, (dn, d) in zip(D02['months'], DECISIONS):
    dj = IDX[d]
    head = RES[(dn, HEAD)]
    check(m['decision_date'] == d, '02 %s: date' % dn)
    inU = [s for s in ALL_IDS if head['wp8'][s]['in_U']]
    check(m['wp8']['universe_ids'] == inU and m['wp8']['universe_size_U'] == len(inU), '02 %s: universe' % dn)
    pre = {s: head['wp8'][s]['failing'] for s in inU if not head['wp8'][s]['eligible']}
    check(set(m['wp8']['pre_exclusions']) == set(pre), '02 %s: pre-exclusion ids %s vs %s' % (dn, sorted(m['wp8']['pre_exclusions']), sorted(pre)))
    for s, v in m['wp8']['pre_exclusions'].items():
        check(v['failing_reasons'] == pre.get(s) and v['primary_reason'] == (pre.get(s) or [None])[0], '02 %s %s: failing reasons / primary' % (dn, s))
    check(m['wp8']['post_screen_N'] == len(inU) - len(pre), '02 %s: post-screen N' % dn)
    num_ok(m['wp8']['fraction_excluded_post_screen'], Fr(len(pre), len(inU)), '02 %s fraction post screen' % dn)
    U = len(inU)
    for c in COMBOS:
        res = RES[(dn, c)]
        blk = m['counts_by_reading']['%s_%s' % c]
        for fac in ('mom', 'lv'):
            b = blk[FACNAME[fac]]
            check(b['eligible_N'] == res[fac + '_N'] and b['k'] == res[fac + '_k'] and b['available'] == res[fac + '_avail'], '02 %s %s %s: counts' % (dn, c, fac))
            check(res[fac + '_k'] == 23 and res[fac + '_avail'], '02 %s %s %s: k = 23 and available under every reading' % (dn, c, fac))
            num_ok(b['fraction_excluded'], Fr(U - res[fac + '_N'], U), '02 %s %s %s fraction excluded' % (dn, c, fac))
    check([o['id'] for o in m['non_core_names']] == NONCORE, '02 %s: non-core names in order' % dn)
    for o in m['non_core_names']:
        sid = o['id']
        for c in COMBOS:
            res = RES[(dn, c)]
            check(o['states_by_reading']['%s_%s' % c] == '%s/%s' % (state(res, sid, 'mom'), state(res, sid, 'lv')), '02 %s %s %s: states' % (dn, sid, c))
        for fac in ('mom', 'lv'):
            rec = o[FACNAME[fac]]
            check(rec['state'] == state(head, sid, fac), '02 %s %s %s: headline state' % (dn, sid, fac))
            lo, hi = window_lv(dj) if fac == 'lv' else window_mom(dj, month_number(d), 'B')
            check(rec['window'] == {'first': SESSIONS[lo], 'last': SESSIONS[hi]}, '02 %s %s %s: window' % (dn, sid, fac))
            if state(head, sid, fac) not in ('W', 'O'):
                check(rec['tests_failed'] == head[fac][sid]['tests'], '02 %s %s %s: tests' % (dn, sid, fac))
            # raw flagged pairs of the whole series with window membership
            js = [j for j in range(len(SESSIONS)) if PX[sid][j]]
            exp = []
            for a, b in zip(js, js[1:]):
                if is_jump(PX[sid][a], PX[sid][b]):
                    inwin = lo <= a and b <= hi
                    expl = explained_by_split(SPLITS, sid, a, b, PX[sid][a], PX[sid][b])
                    exp.append((SESSIONS[a], SESSIONS[b], b == a + 1, inwin, expl, inwin and not expl))
            got = [(p['prev_session'], p['session'], p['adjacent_sessions'], p['in_window'], p['explained'], p['decisive']) for p in rec['raw_flagged_pairs']]
            check(got == exp, '02 %s %s %s: raw flagged pairs %s vs %s' % (dn, sid, fac, got, exp))
    for fac in ('mom', 'lv'):
        sts = [state(head, s, fac) for s in ALL_IDS if head['wp8'][s]['eligible']]
        t = m['signal_stage_tally_headline'][FACNAME[fac]]
        check((t['eligible'], t['discontinuity_only'], t['history_only'], t['history_and_discontinuity']) == (sts.count('.'), sts.count('x'), sts.count('h'), sts.count('hx')), '02 %s %s: tally' % (dn, fac))
        check(sts.count('.') == head[fac + '_N'], '02 %s %s: tally sums to N' % (dn, fac))

# every core name eligible under every reading
for (dn, c), res in RES.items():
    for sid in CORE:
        check(state(res, sid, 'mom') == '.' and state(res, sid, 'lv') == '.', 'D: core %s eligible at %s %s' % (sid, dn, c))

# ======================================================================================================================
# file 03: rankings and legs
# ======================================================================================================================
D03 = DOCS['03_rankings_and_legs.yaml']
for m, (dn, d) in zip(D03['months'], DECISIONS):
    head = RES[(dn, HEAD)]
    for fac in ('mom', 'lv'):
        blk = m[FACNAME[fac]]
        order = ranked(head, fac)
        N, k = head[fac + '_N'], head[fac + '_k']
        check(blk['eligible_N'] == N and blk['leg_size_floor_0_2_N'] == k, '03 %s %s: N, k' % (dn, fac))
        check(blk['rebalance']['status'] == 'available' and blk['rebalance']['reason_code'] is None and blk['rebalance']['details'] == [], '03 %s %s: rebalance' % (dn, fac))
        rows = blk['ranking']
        check([r['id'] for r in rows] == order and [r['pos'] for r in rows] == list(range(1, N + 1)), '03 %s %s: ranking order' % (dn, fac))
        for r in rows:
            sid = r['id']
            check(r['leg'] == leglabel(fac, head[fac + '_leg'][sid]), '03 %s %s %s: leg' % (dn, fac, sid))
            if fac == 'mom':
                cl = head['mom'][sid]['closes']
                sig = Fr(cl[-1], cl[0]) - 1
                num_ok(r['signal'], sig, '03 %s mom %s signal' % (dn, sid))
                check(r['tr_identity_product_equals_endpoint_ratio'] is True, '03: TR identity flag')
                gross = Fr(1)
                for a, b in zip(cl, cl[1:]):
                    gross *= Fr(b, a)
                check(gross == Fr(cl[-1], cl[0]), '03 %s mom %s: TR identity (product of eleven gross returns = endpoint ratio)' % (dn, sid))
                check(len(cl) == 12, '03: twelve month-end closes')
            else:
                lv = head['lv'][sid]
                num_ok(r['annualised_variance'], lv['annvar'], '03 %s lv %s annualised variance' % (dn, sid))
                vol_ok(r['vol'], lv['annvar'], '03 %s lv %s vol' % (dn, sid))
                check((r['n_valid'], r['n_invalid'], r['longest_gap']) == (lv['n_valid'], lv['n_invalid'], lv['longest']), '03 %s lv %s: counts' % (dn, sid))
                check(r['signal_is_negative_vol'] is True, '03: negative vol flag')
        win, los = legs(head, fac)
        check(blk['legs']['positive_leg'] == win and blk['legs']['negative_leg'] == los, '03 %s %s: legs' % (dn, fac))
        check(len(win) == len(los) == k, '03: leg sizes')
        w = blk['weights']
        num_ok(w['economic_factor_spread']['per_positive_name'], Fr(1, k), '03 weight')
        num_ok(w['economic_factor_spread']['per_negative_name'], Fr(-1, k), '03 weight')
        num_ok(w['funded_research_portfolio']['per_positive_name'], Fr(1, 2 * k), '03 weight')
        num_ok(w['funded_research_portfolio']['per_negative_name'], Fr(-1, 2 * k), '03 weight')
        hw, hl = set(win), set(los)
        for c in COMBOS:
            if c == HEAD:
                continue
            r2 = RES[(dn, c)]
            a = blk['alternate_readings']['%s_%s' % c]
            w2, l2 = legs(r2, fac)
            check((a['eligible_N'], a['leg_size'], a['available']) == (r2[fac + '_N'], r2[fac + '_k'], r2[fac + '_avail']), '03 %s %s %s: alt counts' % (dn, fac, c))
            check(a['positive_leg'] == w2 and a['negative_leg'] == l2, '03 %s %s %s: alt legs' % (dn, fac, c))
            check(a['names_entering_legs'] == sorted((set(w2) | set(l2)) - (hw | hl)) and a['names_leaving_legs'] == sorted((hw | hl) - (set(w2) | set(l2))), '03 %s %s %s: alt movers' % (dn, fac, c))

# ======================================================================================================================
# file 04: holding months
# ======================================================================================================================
D04 = DOCS['04_holding_months.yaml']


def holding_eval(res, fac, dn, d, gp):
    dj, fm = IDX[d], month_number(d)
    hend = ME_J[fm + 1]
    win, los = legs(res, fac)
    out = {}
    for who, names in (('positive', win), ('negative', los)):
        recs = []
        for sid in names:
            c0, c1 = PX[sid][dj], PX[sid][hend]
            r = Fr(c1, c0) - 1
            fl = jump_pairs_in(FULL, sid, dj, hend, hend, SPLITS, gp)
            recs.append((sid, c0, c1, r, fl))
        out[who] = recs
    return out, hend


flag_hold = set()
flag_form = set()
for m, (dn, d) in zip(D04['months'], DECISIONS):
    head = RES[(dn, HEAD)]
    dj, fm = IDX[d], month_number(d)
    for fac in ('mom', 'lv'):
        blk = m[FACNAME[fac]]
        ev, hend = holding_eval(head, fac, dn, d, 'U')
        check(m['holding_month_end_session'] == SESSIONS[hend] and m['path_label'] == 'ACADEMIC_CLOSE_TO_CLOSE_GROSS', '04 %s: holding month end' % dn)
        k = head[fac + '_k']
        for who, key in (('positive', 'positive_leg'), ('negative', 'negative_leg')):
            check([r['id'] for r in blk[key]] == [x[0] for x in ev[who]], '04 %s %s: %s members' % (dn, fac, key))
            for rec, (sid, c0, c1, r, fl) in zip(blk[key], ev[who]):
                check(rec['start_close'] == '%d.%02d' % (c0 // 100, c0 % 100) and rec['end_close'] == '%d.%02d' % (c1 // 100, c1 % 100), '04 %s %s %s: closes' % (dn, fac, sid))
                num_ok(rec['holding_return'], r, '04 %s %s %s: holding return (kept)' % (dn, fac, sid))
                check(rec['flagged'] == bool(fl), '04 %s %s %s: flagged' % (dn, fac, sid))
                check([(IDX[p['prev_session']], IDX[p['session']]) for p in rec['flagged_pairs']] == [(a, b) for a, b, _, _ in fl], '04 %s %s %s: flagged pairs' % (dn, fac, sid))
                if fl:
                    flag_hold.add((d, FACNAME[fac], sid, LEGWORD[fac]['top' if who == 'positive' else 'bottom']))
        Rh = sum((x[3] for x in ev['positive']), Fr(0)) / k
        Rl = sum((x[3] for x in ev['negative']), Fr(0)) / k
        num_ok(blk['R_high'], Rh, '04 %s %s R_high' % (dn, fac))
        num_ok(blk['R_low'], Rl, '04 %s %s R_low' % (dn, fac))
        num_ok(blk['economic_factor_spread'], Rh - Rl, '04 %s %s spread' % (dn, fac))
        num_ok(blk['funded_research_portfolio'], (Rh - Rl) / 2, '04 %s %s funded' % (dn, fac))
        flagged_names = sorted([x[0] for x in ev['positive'] + ev['negative'] if x[4]])
        check(sorted(f['id'] for f in blk['flagged_names']) == flagged_names, '04 %s %s: flagged names' % (dn, fac))
        check(blk['month_flag'] == ('price_discontinuity_in_holding' if flagged_names else None), '04 %s %s: month flag' % (dn, fac))
        # non-leg names with an unexplained pair in the holding month
        legset = set(x[0] for x in ev['positive'] + ev['negative'])
        nl = []
        for sid in ALL_IDS:
            if sid in legset:
                continue
            fl = jump_pairs_in(FULL, sid, dj, hend, hend, SPLITS, 'U')
            if fl:
                nl.append(sid)
        check([x['id'] for x in blk['non_leg_names_with_unexplained_holding_pair']] == nl, '04 %s %s: non-leg holding pairs %s' % (dn, fac, nl))
        for x in blk['non_leg_names_with_unexplained_holding_pair']:
            check(x['flagged'] is False, '04: a non-held name is never flagged')
            if x['id'] in head[fac] and head[fac][x['id']] is not None and head['state'][(x['id'], fac)] == '.':
                check(x['status'] == 'middle', '04 %s %s %s: status middle' % (dn, fac, x['id']))
        for c in COMBOS:
            r2 = RES[(dn, c)]
            ev2, _ = holding_eval(r2, fac, dn, d, c[1])
            names2 = sorted(x[0] for x in ev2['positive'] + ev2['negative'] if x[4])
            fb = blk['flagged_by_reading']['%s_%s' % c]
            check(fb['names'] == names2 and fb['month_flag'] == bool(names2), '04 %s %s %s: flags by reading' % (dn, fac, c))
        for sid in ALL_IDS:
            if state(head, sid, fac) in ('x', 'hx'):
                flag_form.add((d, FACNAME[fac], sid))
got_hold = {(x['decision_date'], x['factor'], x['id'], x['leg']) for x in D04['flagged_case_list']['holding_flags']}
got_form = {(x['decision_date'], x['factor'], x['id']) for x in D04['flagged_case_list']['formation_exclusions']}
check(got_hold == flag_hold and len(D04['flagged_case_list']['holding_flags']) == len(flag_hold), '04: flagged holding cases %s vs %s' % (sorted(got_hold), sorted(flag_hold)))
check(got_form == flag_form and len(D04['flagged_case_list']['formation_exclusions']) == len(flag_form), '04: flagged formation exclusions')
check(D04['flagged_case_list']['counts'] == {'holding_flags': len(flag_hold), 'formation_exclusions': len(flag_form)}, '04: counts')

# ======================================================================================================================
# file 05: attribution
# ======================================================================================================================
D05 = DOCS['05_attribution.yaml']
for case in D05['cases']:
    sid = case['id']
    for e in case['per_date']:
        dn = e['decision_id']
        d = dict(DECISIONS)[dn]
        dj, fm = IDX[d], month_number(d)
        w = wp8(FULL, sid, dj, SPLITS)
        check(e['wp8']['failing_reasons'] == w['failing'] and e['wp8']['primary_reason'] == (w['failing'] or [None])[0] and e['wp8']['eligible'] == w['eligible'], '05 %s %s: wp8 reasons' % (sid, dn))
        num_ok(e['wp8']['raw_close'], w['raw'], '05 %s %s raw close' % (sid, dn))
        num_ok(e['wp8']['band'], w['band'], '05 %s %s band' % (sid, dn))
        check(e['wp8']['price_status'] == w['price_status'], '05 %s %s: price status' % (sid, dn))
        if w['median'] is None:
            check(e['wp8']['dollar_volume_median'] is None, '05: median none')
        else:
            num_ok(e['wp8']['dollar_volume_median'], w['median'], '05 %s %s median' % (sid, dn))
        for fac in ('mom', 'lv'):
            x = e[FACNAME[fac]]
            for mw in ('A', 'B'):
                lo, hi = window_lv(dj) if fac == 'lv' else window_mom(dj, fm, mw)
                fl = bool(jump_pairs_in(FULL, sid, lo, hi, dj, SPLITS))
                check(x['discontinuity_in_window_MW_%s' % mw] == fl, '05 %s %s %s: discontinuity MW %s' % (sid, dn, fac, mw))
            if not w['eligible']:
                s = x['failing_reasons_by_stage_reading']
                check(s['S1_signal_stage_never_evaluates_a_pre_excluded_name'] == w['failing'], '05 %s %s %s: S1' % (sid, dn, fac))
                for mw in ('A', 'B'):
                    lo, hi = window_lv(dj) if fac == 'lv' else window_mom(dj, fm, mw)
                    fl = bool(jump_pairs_in(FULL, sid, lo, hi, dj, SPLITS))
                    check(s['S2_appended_after_the_wp8_reasons_MW_%s' % mw] == w['failing'] + (['price_discontinuity_unverified'] if fl else []), '05 %s %s %s: S2 MW %s' % (sid, dn, fac, mw))
                check(x['primary_reason_every_reading'] == w['failing'][0] == 'price_below_min', '05 %s %s %s: primary is the earlier stage' % (sid, dn, fac))
            else:
                part = RES[(dn, HEAD)][fac][sid]
                check(x['tests_failed'] == part['tests'], '05 %s %s %s: tests' % (sid, dn, fac))
                hist = [t for t in part['tests'] if t != 'price_discontinuity_unverified']
                check(x['primary_by_ordering_reading']['history_test_first'] == (hist[0] if hist else None), '05 %s %s %s: primary history first' % (sid, dn, fac))
                check(x['primary_by_ordering_reading']['discontinuity_first'] == 'price_discontinuity_unverified', '05 %s %s %s: primary discontinuity first' % (sid, dn, fac))
                rs = part['missing'][0][1] if fac == 'mom' else part['reason']
                check(x['data_level_reason_of_history_failure'] == rs == 'pre_listing', '05 %s %s %s: data-level reason pre_listing' % (sid, dn, fac))
dis = D05['union_window_reading_S3']['disagreeing_names']
exp_dis = []
for dn, d in DECISIONS:
    for sid in NONCORE:
        r = RES[(dn, HEAD)]
        if r['wp8'][sid]['eligible'] and state(r, sid, 'mom') != state(r, sid, 'lv') and (state(r, sid, 'mom') == 'x') != (state(r, sid, 'lv') == 'x'):
            exp_dis.append((sid, dn, state(r, sid, 'mom'), state(r, sid, 'lv')))
check([(x['id'], x['decision_id'], x['momentum_state'], x['lowvol_state']) for x in dis] == exp_dis, '05: names whose two factors disagree %s' % exp_dis)

# ======================================================================================================================
# file 06: prefix versus full (G), done by computation here
# ======================================================================================================================
D06 = DOCS['06_prefix_vs_full.yaml']
check(D06['decision_dates'] == [d for _, d in DECISIONS], '06: decision dates')


def signature(res):
    return (sorted(res['state'].items()), sorted(res['mom_pos'].items()), sorted(res['lv_pos'].items()), res['mom_N'], res['lv_N'],
            sorted((s, v) for s, v in res['mom_leg'].items()), sorted((s, v) for s, v in res['lv_leg'].items()),
            sorted((s, w['failing']) for s, w in res['wp8'].items()))


order_variants = {'ascending': ALL_IDS, 'descending': list(reversed(ALL_IDS)), 'shuffled': random.Random(20241031).sample(ALL_IDS, len(ALL_IDS))}
for dn, d in DECISIONS:
    dj = IDX[d]
    for c in COMBOS:
        full = RES[(dn, c)]                                                    # already computed under the read guard
        # truncated arrays: reading any later index would raise IndexError
        tpx = {s: PX[s][:dj + 1] for s in PX}
        tvol = {s: VOL[s][:dj + 1] for s in VOL}
        trunc = formation(View(tpx, tvol, None), ALL_IDS, dn, d, c[0], c[1], SPLITS)
        check(signature(trunc) == signature(full), '06 %s %s: truncated run differs from the full run' % (dn, c))
        if c != HEAD:
            continue                                  # perturbation and permutations are run on the headline reading (the code path is identical)
        # extreme values after d
        epx = {s: PX[s][:dj + 1] + [99999999 if PX[s][j] is not None else None for j in range(dj + 1, len(SESSIONS))] for s in PX}
        evol = {s: VOL[s][:dj + 1] + [1 if VOL[s][j] is not None else None for j in range(dj + 1, len(SESSIONS))] for s in VOL}
        pert = formation(View(epx, evol, None), ALL_IDS, dn, d, c[0], c[1], SPLITS)      # unguarded: a leak would show as a difference
        check(signature(pert) == signature(full), '06 %s %s: perturbation after d changes an output' % (dn, c))
        pert_g = formation(View(epx, evol, dj), ALL_IDS, dn, d, c[0], c[1], SPLITS)       # guarded: any read after d would raise
        check(signature(pert_g) == signature(full), '06 %s %s: guarded perturbation run differs' % (dn, c))
        for nm, ids in order_variants.items():
            alt = formation(View(PX, VOL, dj), ids, dn, d, c[0], c[1], SPLITS)
            check(signature(alt) == signature(full), '06 %s %s: input order %s changes an output' % (dn, c, nm))
# the guard really bites: a read after d must raise
try:
    View(PX, VOL, IDX['2024-01-31']).c('C001', IDX['2024-01-31'] + 1)
    check(False, '06: the read guard did not raise')
except Guard:
    check(True, '06: guard')

# ======================================================================================================================
# file 07: probes
# ======================================================================================================================
D07 = DOCS['07_probes.yaml']
PV = View(PPX, PVOL, None)
probe_by = {p['id']: p for p in D07['probes']}


def probe_excl(sid, dn, d, fac, **kw):
    dj, fm = IDX[d], month_number(d)
    lo, hi = window_lv(dj) if fac == 'lv' else window_mom(dj, fm, 'B')
    return bool(jump_pairs_in(PV, sid, lo, hi, dj, PSPLITS, **kw))


for sid in ('PRB_SPL_E1', 'PRB_SPL_BAND', 'PRB_SPL_TOL'):
    p = probe_by[sid]
    tab = {}
    for exd in ('X', 'W'):
        for band in ('d1', 'd1s', 'd2'):
            vals = {probe_excl(sid, dn, d, fac, exd=exd, band=band) for dn, d in DECISIONS for fac in ('mom', 'lv')}
            check(len(vals) == 1, '07 %s: outcome identical at every date and factor' % sid)
            tab['EXD_%s_BAND_%s' % (exd, band)] = 'excluded' if vals.pop() else 'kept'
    check(p['outcome_by_reading'] == tab, '07 %s: outcome table %s vs %s' % (sid, p['outcome_by_reading'], tab))
    js = [j for j in range(len(SESSIONS)) if PPX[sid][j]]
    pr = [(a, b) for a, b in zip(js, js[1:]) if is_jump(PPX[sid][a], PPX[sid][b])]
    check(len(pr) == 1 and p['ratio_flagged_raw'] is True, '07 %s: exactly one raw flagged pair' % sid)
    a, b = pr[0]
    Fc = PSPLITS[sid][0]['factor']
    num_ok(p['deviation_cents'], Fr(abs(PPX[sid][b] * Fc - PPX[sid][a]) * 2, 2), '07 %s deviation' % sid)
    check(p['step_session'] == SESSIONS[b], '07 %s: step session' % sid)
# literal expectations of the three probes (hand-derived)
check(probe_by['PRB_SPL_E1']['outcome_by_reading'] == {'EXD_X_BAND_d1': 'excluded', 'EXD_X_BAND_d1s': 'excluded', 'EXD_X_BAND_d2': 'excluded', 'EXD_W_BAND_d1': 'kept', 'EXD_W_BAND_d1s': 'kept', 'EXD_W_BAND_d2': 'kept'}, '07: E1 literal')
check(probe_by['PRB_SPL_BAND']['outcome_by_reading']['EXD_X_BAND_d1'] == 'kept' and probe_by['PRB_SPL_BAND']['outcome_by_reading']['EXD_X_BAND_d1s'] == 'excluded', '07: BAND literal (equality at the band edge)')
check(all(v == 'excluded' for v in probe_by['PRB_SPL_TOL']['outcome_by_reading'].values()), '07: TOL literal')
# PRB_GRAD
sid = 'PRB_GRAD'
js = [j for j in range(len(SESSIONS)) if PPX[sid][j]]
check(not any(is_jump(PPX[sid][a], PPX[sid][b]) for a, b in zip(js, js[1:])), '07 GRAD: no single-session pair is flagged')
check(probe_by[sid]['daily_pairs_flagged'] == 0, '07 GRAD: daily count')
for dn, d in DECISIONS:
    fm = month_number(d)
    cl = [PPX[sid][ME_J[m]] for m in range(fm - 12, fm)]
    flag = any(is_jump(a, b) for a, b in zip(cl, cl[1:]))
    check(probe_by[sid]['month_end_levels_reading_outcome'][dn] == ('excluded' if flag else 'kept') and flag, '07 GRAD %s: month-end level reading excludes' % dn)
    check(probe_by[sid]['month_end_levels_detail'][dn]['month_end_closes'] == ['%d.%02d' % (c // 100, c % 100) for c in cl], '07 GRAD %s: month-end closes' % dn)
# PRB_EDGEGAP
sid = 'PRB_EDGEGAP'
for dn, d in DECISIONS:
    for edge in ('both', 'later'):
        a = probe_excl(sid, dn, d, 'lv', edge=edge)
        b = probe_excl(sid, dn, d, 'mom', edge=edge)
        check(a == b, '07 EDGEGAP %s %s: both factors agree' % (dn, edge))
        check(probe_by[sid]['by_date'][dn]['EDGE_%s' % edge] == ('excluded' if a else 'kept'), '07 EDGEGAP %s %s' % (dn, edge))
check([probe_by[sid]['by_date'][dn] for dn, _ in DECISIONS] == [{'EDGE_both': 'excluded', 'EDGE_later': 'excluded'}, {'EDGE_both': 'kept', 'EDGE_later': 'excluded'}, {'EDGE_both': 'kept', 'EDGE_later': 'kept'}, {'EDGE_both': 'kept', 'EDGE_later': 'kept'}], '07 EDGEGAP: literal table')

# ======================================================================================================================
# 00: expected-table anchors (hand-written design intent) and roles
# ======================================================================================================================
EXP = INP['expected_exclusion_table_headline']['rows']
for sid, cols in EXP.items():
    for (dn, d), want in zip(DECISIONS, cols):
        r = RES[(dn, HEAD)]
        got = '%s/%s' % (state(r, sid, 'mom'), state(r, sid, 'lv'))
        check(got == want, '00 anchor: %s at %s expected %s got %s' % (sid, dn, want, got))
check(set(EXP) == set(NONCORE), '00 anchor: the table covers every non-core security')
for row in INP['expected_roles_headline']:
    fac = {'momentum': 'mom', 'lowvol': 'lv'}[row['factor']]
    r = RES[(row['date'], HEAD)]
    check(leglabel(fac, r[fac + '_leg'][row['id']]) == row['leg'], '00 roles: %s %s %s' % (row['date'], row['factor'], row['id']))
# windows of 00
for dd, (dn, d) in zip(INP['decision_dates'], DECISIONS):
    dj, fm = IDX[d], month_number(d)
    check(dd['decision_date'] == d and dd['index_j'] == dj, '00 %s: date and index' % dn)
    check((dd['lowvol_window']['first_close_session'], dd['lowvol_window']['last_close_session']) == (SESSIONS[dj - 252], d), '00 %s: low-vol window' % dn)
    check((dd['momentum_window_A']['first_close_session'], dd['momentum_window_A']['last_close_session']) == (SESSIONS[ME_J[fm - 12]], SESSIONS[ME_J[fm - 1]]), '00 %s: momentum window A' % dn)
    check((dd['momentum_window_B']['first_close_session'], dd['momentum_window_B']['last_close_session']) == (SESSIONS[ME_J[fm - 12]], d), '00 %s: momentum window B' % dn)
    check(dd['holding_month_end_session'] == SESSIONS[ME_J[fm + 1]] and dd['holding_window']['after_session'] == d and dd['next_session'] == SESSIONS[dj + 1], '00 %s: holding window' % dn)
for e in INP['split_events_accepted'] + INP['probe_split_events_accepted']:
    u = e['date_uncertainty_rows']
    check(e['uncertain_from_date'] == SESSIONS[IDX[e['effective_date']] - u], '00: uncertain_from_date of %s' % e['id'])
    check(u == min(x for x in range(1, 60) if e['factor'] ** x >= 1000), '00: date_uncertainty_rows = smallest u with N^u >= 1000 (= ceil(ln(1/0.001)/ln N)) for %s' % e['id'])

# ======================================================================================================================
# I  literal anchors computed by hand
# ======================================================================================================================
def prow(dn, fac, sid):
    d = dict(DECISIONS)[dn]
    blk = next(m for m in DOCS['03_rankings_and_legs.yaml']['months'] if m['id'] == dn)[FACNAME[fac]]
    return next(r for r in blk['ranking'] if r['id'] == sid)


# ratios of the four boundary names and the two float traps (hand arithmetic): 200.00/20.00 = 10; 199.80/20.00 = 9.99; 20.00/200.00 = 1/10; 20.02/200.00 = 0.1001
anch = {'BND_R10': Fr(10), 'BND_R999': Fr(999, 100), 'BND_M10': Fr(1, 10), 'BND_M1001': Fr(1001, 10000), 'BND_FT10': Fr(10), 'BND_FTM10': Fr(1, 10)}
for sid, ratio in anch.items():
    rec = next(c for c in D01['cases'] if c['id'] == sid)['jump_pairs'][0]
    check(Fr(rec['ratio']['fraction']) == ratio, 'I: ratio of %s' % sid)
    check(rec['flagged_raw'] == (ratio >= 10 or ratio <= Fr(1, 10)), 'I: flag of %s' % sid)
check(next(c for c in D01['cases'] if c['id'] == 'BND_FT10')['jump_pairs'][0]['float64_agrees_with_exact'] is False, 'I: 200.10/20.01 is a float trap')
check(next(c for c in D01['cases'] if c['id'] == 'BND_FTM10')['jump_pairs'][0]['float64_agrees_with_exact'] is False, 'I: 20.17/201.70 is a float trap')
check(float('200.10') / float('20.01') < 10.0 and float('20.17') / float('201.70') > 0.1, 'I: the two float traps behave as documented')
# momentum: kept names are extreme, hand values: 199.80/20.00 - 1 = 8.99; 20.02/200.00 - 1 = -0.8999; 10.00/100.00 - 1 = -0.9
for dn, _ in DECISIONS:
    num_ok(prow(dn, 'mom', 'BND_R999')['signal'], Fr(899, 100), 'I %s BND_R999 signal 8.99' % dn)
    num_ok(prow(dn, 'mom', 'BND_M1001')['signal'], Fr(-8999, 10000), 'I %s BND_M1001 signal -0.8999' % dn)
    num_ok(prow(dn, 'mom', 'SPL_10')['signal'], Fr(-9, 10), 'I %s SPL_10 signal -0.9' % dn)
    # low-vol: one nonzero return r among 252 slots gives annualised variance r^2 exactly: vol = |r|
    num_ok(prow(dn, 'lv', 'BND_R999')['vol'], Fr(899, 100), 'I %s BND_R999 vol 8.99' % dn)
    num_ok(prow(dn, 'lv', 'BND_M1001')['vol'], Fr(8999, 10000), 'I %s BND_M1001 vol 0.8999' % dn)
    num_ok(prow(dn, 'lv', 'SPL_10')['vol'], Fr(9, 10), 'I %s SPL_10 vol 0.9' % dn)
# core hand values: C001 is STEP(P0 = 117, s = -5): D1 signal = 11 s/(P0 + s (f-12)) with f = 13: -55/112; C060 is STEP(P0 = 135, s = 1... read from the file)
c001 = next(s for s in MAIN_SECS if s['id'] == 'C001')['family']
check((c001['P0'], c001['s']) == (117, -5), 'I: C001 parameters')
num_ok(prow('D1', 'mom', 'C001')['signal'], Fr(-55, 112), 'I D1 C001 signal -55/112')
num_ok(prow('D2', 'mom', 'C001')['signal'], Fr(-55, 107), 'I D2 C001 signal -55/(117-5*2)')
# holding returns by hand: HLD_WIN D1: 176.00 -> 1810.00 (x10 on 2024-02-13): 1810/176 - 1 = 817/88; HLD_LOS D3: 36.00 -> 3.10: 3.10/36.00 - 1 = -329/360; TIM_AFTER D1: 20.00 -> 200.00: 9
hm = {(m['id'], FACNAME[f]): m[FACNAME[f]] for m in D04['months'] for f in ('mom', 'lv')}
rec = next(r for r in hm[('D1', 'momentum')]['positive_leg'] if r['id'] == 'HLD_WIN')
num_ok(rec['holding_return'], Fr(817, 88), 'I HLD_WIN D1 return 817/88')
check(rec['flagged'] is True, 'I HLD_WIN flagged')
rec = next(r for r in hm[('D3', 'momentum')]['negative_leg'] if r['id'] == 'HLD_LOS')
num_ok(rec['holding_return'], Fr(-329, 360), 'I HLD_LOS D3 return -329/360')
rec = next(r for r in hm[('D1', 'lowvol')]['positive_leg'] if r['id'] == 'TIM_AFTER')
num_ok(rec['holding_return'], Fr(9), 'I TIM_AFTER D1 return 9')
check(rec['flagged'] is True and 'HLD_MID' not in [r['id'] for r in hm[('D1', 'momentum')]['positive_leg'] + hm[('D1', 'momentum')]['negative_leg']], 'I TIM_AFTER flagged, HLD_MID not held in momentum')
check('HLD_MID' not in [r['id'] for r in hm[('D1', 'lowvol')]['positive_leg'] + hm[('D1', 'lowvol')]['negative_leg']], 'I HLD_MID not held in low-vol')
# the headline months: flags
check([(m['id'], f, m[f]['month_flag']) for m in D04['months'] for f in ('momentum', 'lowvol')] ==
      [('D1', 'momentum', 'price_discontinuity_in_holding'), ('D1', 'lowvol', 'price_discontinuity_in_holding'), ('D2', 'momentum', None), ('D2', 'lowvol', None),
       ('D3', 'momentum', 'price_discontinuity_in_holding'), ('D3', 'lowvol', 'price_discontinuity_in_holding'), ('D4', 'momentum', None), ('D4', 'lowvol', None)], 'I: month flags')
# counts by hand: U = 109 core + 22 special = 131; WP8 failures ATT_P5, ATT_P5DV (+ HLD_LOS at D4: 3.10 < 5)
check(len(ALL_IDS) == 131, 'I: 131 securities')
for (dn, c), res in RES.items():
    npre = sum(1 for s in ALL_IDS if res['wp8'][s]['in_U'] and not res['wp8'][s]['eligible'])
    check(npre == (3 if dn == 'D4' else 2), 'I %s: WP8 failures' % dn)
    check(115 <= res['mom_N'] <= 119 and 115 <= res['lv_N'] <= 119, 'I %s %s: N in 115..119 so k = 23' % (dn, c))

# ======================================================================================================================
print('checks: %d' % CHECKS)
if FAILURES:
    print('FAILURES: %d' % len(FAILURES))
    for f in FAILURES[:60]:
        print(' -', f)
    sys.exit(1)
print('ALL AGREE')
