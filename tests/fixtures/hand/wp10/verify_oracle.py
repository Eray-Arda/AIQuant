#!/usr/bin/env python3
"""Independent self-check of the WP10 hand fixtures (stdlib + PyYAML + fractions/decimal only; imports no project code).

It re-derives, from the fixture INPUTS (closes, flags, dividends, terminal events, or given vols) and from the rules of
specs/wp10_conventions.md, everything the fixtures claim:

* the NYSE 2023-2024 holiday list and session calendar from RULES (nth weekday, Easter, Saturday/Sunday observance), the
  session dates of every fixture, the 252-session window (anchor, first, last session) of each formation date and the fact
  that each formation close is the last session of its calendar month;
* bar consistency (flags `.`/`S`/`M` vs closes and missing reasons), valid return observations (both closes genuine),
  invalid slots, gap runs, longest gap, observation count, terminal-event rule, exclusion reason codes and sorted detail codes;
* mean, sum of squared deviations (and the second route n*sum(x^2) - (sum x)^2), sample variance (divisor n-1), daily sd,
  annualised variance (x252) and vol = sqrt(annualised variance), exact as fractions; irrational values via an exact square
  and a decimal string re-computed at precision 60 and rounded to 25 significant digits (cross-checked with integer sqrt);
* every mutation reference (population sd, sqrt 365, no annualisation, x252, zero-mean RMS, 251-return window, dividend traps,
  stale-as-zero, zero-dropped, window ending at t-1, window shifted onto the future, sign flip, id-descending ties, separately
  ranked short leg, missing-as-zero) and that each differs from the correct value unless the fixture says it cannot be detected;
* fixture 05 ranking (one global order by -vol descending / id ascending), tie groups, legs of floor(0.2 N), availability rule,
  and the construction rule of the input vols.

Every number record is {fraction, decimal, decimal_is_exact} or {exact_square, decimal, ...}; it also checks that every number
sits under a record carrying a `derivation`.  Exit code 0 only if everything agrees.
Usage: python3 verify_oracle.py [fixture_dir]     (default: the directory of this file)
"""
from __future__ import annotations

import datetime as dt
import functools
import math
import os
import sys
from decimal import Context, Decimal, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
FAILURES: list[str] = []
CHECKS = 0
C15 = Context(prec=15, rounding=ROUND_HALF_EVEN)
C25 = Context(prec=25, rounding=ROUND_HALF_EVEN)
C60 = Context(prec=60, rounding=ROUND_HALF_EVEN)
REASONS = {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"}
ILLUSTRATIVE = [2, 5]


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def fr(x) -> F:
    return F(str(x))


def fstr(f: F) -> str:
    return str(f.numerator) if f.denominator == 1 else f"{f.numerator}/{f.denominator}"


# ------------------------------------------------------------------ rule-based NYSE calendar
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
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return dt.date(y, month, day)


def observed(d, saturday_shifts=True):
    if d.weekday() == 5:
        return d - dt.timedelta(days=1) if saturday_shifts else None
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def holidays(y):
    hs = []
    ny = observed(dt.date(y, 1, 1), saturday_shifts=False)  # a Saturday 1 January is not observed on 31 December
    if ny:
        hs.append(ny)
    hs.append(nth_weekday(y, 1, 0, 3))                      # Martin Luther King Jr. Day
    hs.append(nth_weekday(y, 2, 0, 3))                      # Washington's Birthday
    hs.append(easter(y) - dt.timedelta(days=2))             # Good Friday
    hs.append(last_weekday(y, 5, 0))                        # Memorial Day
    hs.append(observed(dt.date(y, 6, 19)))                  # Juneteenth
    hs.append(observed(dt.date(y, 7, 4)))                   # Independence Day
    hs.append(nth_weekday(y, 9, 0, 1))                      # Labor Day
    hs.append(nth_weekday(y, 11, 3, 4))                     # Thanksgiving
    hs.append(observed(dt.date(y, 12, 25)))                 # Christmas
    return sorted(hs)


HOL = {y: holidays(y) for y in (2023, 2024)}
HOLSET = {d for v in HOL.values() for d in v}
CAL = []
_d = dt.date(2023, 1, 1)
while _d <= dt.date(2024, 4, 30):
    if _d.weekday() < 5 and _d not in HOLSET:
        CAL.append(_d)
    _d += dt.timedelta(1)
CALIDX = {d.isoformat(): i for i, d in enumerate(CAL)}
IDX_F1 = CALIDX["2024-01-31"]            # index j = 252 of the fixtures
J_OF = lambda j: CAL[IDX_F1 - 252 + j].isoformat()


def check_calendar(fx, name):
    cal = fx["calendar"]
    check([d.isoformat() for d in HOL[2023]] == cal["holidays_excluded_2023"], f"{name}: 2023 holiday list differs from rules")
    check([d.isoformat() for d in HOL[2024]] == cal["holidays_excluded_2024"], f"{name}: 2024 holiday list differs from rules")
    s = fx["sessions"]
    for k, dstr in enumerate(s["dates"]):
        check(dstr == J_OF(s["first_index_j"] + k), f"{name}: session j={s['first_index_j'] + k} is {dstr}, rules give {J_OF(s['first_index_j'] + k)}")
    check(len(s["dates"]) == s["last_index_j"] - s["first_index_j"] + 1, f"{name}: sessions length")
    for w in fx["formations"]:
        t = w["last_index_j"]
        check(w["last_session"] == w["formation_close"] == J_OF(t), f"{name}: {w['id']} last session")
        check(w["first_session"] == J_OF(t - 251) and w["anchor_session"] == J_OF(t - 252), f"{name}: {w['id']} window start/anchor")
        check(w["session_count"] == 252 and w["return_observation_slots"] == 252, f"{name}: {w['id']} counts")
        check(w["first_index_j"] == t - 251 and w["anchor_index_j"] == t - 252, f"{name}: {w['id']} indices")
        i = CALIDX[w["formation_close"]]
        check(i - 251 >= 0 and CAL[i - 251].isoformat() == w["first_session"], f"{name}: {w['id']} 252 sessions back")
        # formation close is the last session of its month
        check(CAL[i + 1].month != CAL[i].month, f"{name}: {w['id']} formation close is not a month-end session")


# ------------------------------------------------------------------ numbers
def isq(f: F) -> bool:
    return math.isqrt(f.numerator) ** 2 == f.numerator and math.isqrt(f.denominator) ** 2 == f.denominator


def vol_decimal(sq: F) -> str:
    x = C60.divide(Decimal(sq.numerator), Decimal(sq.denominator))
    return format(C25.plus(C60.sqrt(x)), "f")


def check_decimal_display(rec, exact: F, where):
    d = Decimal(rec["decimal"])
    if rec["decimal_is_exact"]:
        check(F(d) == exact, f"{where}: decimal flagged exact but {rec['decimal']} != {fstr(exact)}")
    else:
        check(d == C15.divide(Decimal(exact.numerator), Decimal(exact.denominator)), f"{where}: 15-digit decimal display differs")


def check_num(rec, exact: F, where):
    """rec: {fraction, decimal, decimal_is_exact}"""
    check(isinstance(rec, dict) and "fraction" in rec, f"{where}: not a number record: {rec!r}")
    if not (isinstance(rec, dict) and "fraction" in rec):
        return
    check(fr(rec["fraction"]) == exact, f"{where}: fraction {rec['fraction']} != exact {fstr(exact)}")
    check(rec["fraction"] == fstr(exact), f"{where}: fraction not reduced / canonical")
    check_decimal_display(rec, exact, where)


def check_vol(rec, sq: F, where, negative=False):
    """rec encodes sqrt(sq) (or its negative)"""
    if isq(sq):
        v = F(math.isqrt(sq.numerator), math.isqrt(sq.denominator))
        check_num(rec, -v if negative else v, where)
        return
    check("exact_square" in rec, f"{where}: irrational value needs exact_square")
    if "exact_square" not in rec:
        return
    check(fr(rec["exact_square"]) == sq, f"{where}: exact_square {rec['exact_square']} != {fstr(sq)}")
    dec = vol_decimal(sq)
    want = ("-" + dec) if negative else dec
    check(rec["decimal"] == want, f"{where}: decimal {rec['decimal']} != recomputed {want}")
    check(rec.get("decimal_is_exact") is False and rec.get("decimal_significant_digits") == 25, f"{where}: precision flags")
    # independent integer-sqrt cross-check of the first 30 decimals
    scaled = math.isqrt(sq.numerator * 10 ** 80 // sq.denominator)
    approx = F(scaled, 10 ** 40)
    check(abs(approx - F(Decimal(dec))) < F(1, 10 ** 22), f"{where}: integer-sqrt cross-check of decimal failed")
    if negative:
        check(rec.get("sign") == "negative", f"{where}: sign flag")


def stats(xs):
    n = len(xs)
    s = sum(xs, F(0))
    q = sum((x * x for x in xs), F(0))
    m = s / n
    ssd = sum(((x - m) ** 2 for x in xs), F(0))
    ssd_alt = (n * q - s * s) / n          # second route: n*sum(x^2) - (sum x)^2 over n
    assert ssd == ssd_alt, "SSD routes disagree"
    var = ssd / (n - 1)
    return {"n": n, "sum": s, "sumsq": q, "mean": m, "ssd": ssd, "var": var, "avar": 252 * var}


# ------------------------------------------------------------------ securities
class Bars:
    def __init__(self, rec, sess_dates, sess_first, name):
        self.id = rec["id"]
        self.jmin = rec["first_index_j"]
        self.closes = {self.jmin + k: c for k, c in enumerate(rec["closes"])}
        fl = rec["flags"]
        check(len(fl) == len(rec["closes"]), f"{name}/{self.id}: flags length != closes length")
        self.flags = {self.jmin + k: ch for k, ch in enumerate(fl)}
        self.date_of = lambda j: sess_dates[j - sess_first]
        self.reasons = {}
        date_to_j = {sess_dates[j - sess_first]: j for j in range(sess_first, sess_first + len(sess_dates))}
        for ds, rs in rec["missing_reasons"].items():
            self.reasons[date_to_j[ds]] = rs
            check(rs in REASONS, f"{name}/{self.id}: reason {rs} not in the [G p.7] list")
        self.divs = {date_to_j[ds]: F(v) for ds, v in rec["dividends_per_share_split_adjusted"].items()}
        self.events = []
        for e in rec["terminal_events"]:
            self.events.append({"j": date_to_j[e["effective_date"]], "status": e["status"], "proceeds": e["proceeds_per_share"]})
            check(e["effective_j"] == date_to_j[e["effective_date"]], f"{name}/{self.id}: effective_j mismatch")
            check((e["status"] == "unresolved") == (e["proceeds_per_share"] is None), f"{name}/{self.id}: proceeds vs status")
        self.date_to_j = date_to_j
        # bar consistency
        for j, ch in self.flags.items():
            c = self.closes[j]
            if ch == ".":
                check(isinstance(c, int) and c > 0, f"{name}/{self.id}: genuine bar j={j} needs a positive close")
                check(j not in self.reasons, f"{name}/{self.id}: genuine bar j={j} has a reason")
            elif ch == "S":
                check(c is not None and j - 1 in self.closes and c == self.closes[j - 1], f"{name}/{self.id}: stale bar j={j} must carry the previous close")
                check(j not in self.reasons, f"{name}/{self.id}: stale bar j={j} must not carry an explicit reason (implicitly no_trade)")
            elif ch == "M":
                check(c is None and j in self.reasons, f"{name}/{self.id}: missing bar j={j} needs null close and a reason")
            else:
                check(False, f"{name}/{self.id}: unknown flag {ch!r}")
        for j in self.reasons:
            check(self.flags[j] == "M", f"{name}/{self.id}: reason given for non-missing bar j={j}")

    def genuine(self, j):
        return self.flags[j] == "."

    def slot(self, j, use_div=True):
        """(valid, return, reason)"""
        for jj in (j - 1, j):
            if not self.genuine(jj):
                return False, None, ("no_trade" if self.flags[jj] == "S" else self.reasons[jj])
        d = self.divs.get(j, F(0)) if use_div else F(0)
        return True, (F(self.closes[j]) + d) / F(self.closes[j - 1]) - 1, None

    def evaluate(self, t, G):
        xs, inv = [], []
        for j in range(t - 251, t + 1):
            ok, v, rs = self.slot(j)
            if ok:
                xs.append(v)
            else:
                inv.append((j, rs))
        runs = []
        run_start = prev = None
        for j, _ in inv:
            if prev is not None and j == prev + 1:
                prev = j
            else:
                if run_start is not None:
                    runs.append((run_start, prev))
                run_start = prev = j
        if run_start is not None:
            runs.append((run_start, prev))
        longest = max((b - a + 1 for a, b in runs), default=0)
        unresolved = any(e["j"] <= t and e["status"] == "unresolved" for e in self.events)
        details = []
        if len(xs) < 240:
            details.append("BELOW_MIN_VALID_OBSERVATIONS")
        if G is not None and longest > G:
            details.append("MAX_GAP_EXCEEDED")
        if unresolved:
            details.append("UNRESOLVED_TERMINAL_EVENT")
        reason = "terminated" if unresolved else (inv[0][1] if details else None)
        return {"xs": xs, "inv": inv, "runs": runs, "longest": longest, "details": sorted(details), "reason": reason, "eligible": not details}


def check_block(blk, ev, G, t, bars, where):
    check(blk["status"] == ("eligible" if ev["eligible"] else "excluded"), f"{where}: status")
    check(blk["reason_code"] == ev["reason"], f"{where}: reason_code {blk['reason_code']} vs {ev['reason']}")
    check(blk["details"] == ev["details"], f"{where}: details {blk['details']} vs {ev['details']}")
    check(blk["valid_observation_count"] == len(ev["xs"]), f"{where}: valid count")
    check(blk["invalid_return_count"] == len(ev["inv"]), f"{where}: invalid count")
    check(blk["longest_gap_sessions"] == ev["longest"], f"{where}: longest gap")
    runs = [{"first_session": bars.date_of(a), "last_session": bars.date_of(b), "length": b - a + 1} for a, b in ev["runs"]]
    check(blk["gap_runs"] == runs, f"{where}: gap runs")
    check("derivation" in blk, f"{where}: derivation missing")
    if ev["eligible"]:
        st = stats(ev["xs"])
        check_num(blk["mean"], st["mean"], f"{where}: mean")
        check_num(blk["sum_squared_deviations"], st["ssd"], f"{where}: SSD")
        check_num(blk["variance_sample_n_minus_1"], st["var"], f"{where}: variance")
        check_vol(blk["daily_sd"], st["var"], f"{where}: daily sd")
        check_num(blk["annualised_variance"], st["avar"], f"{where}: annualised variance")
        check_vol(blk["vol"], st["avar"], f"{where}: vol")
        check_vol(blk["signal_negative_vol"], st["avar"], f"{where}: signal = -vol", negative=True)
    else:
        check("vol" not in blk and "signal_negative_vol" not in blk, f"{where}: excluded name must carry no vol")


def make_bars(fx, rec, name):
    s = fx["sessions"]
    return Bars(rec, s["dates"], s["first_index_j"], name)


def wrong_vol_sq(kind, xs, st):
    n = st["n"]
    if kind == "population_sd_divisor_n":
        return 252 * st["ssd"] / n
    if kind == "annualise_with_sqrt_365":
        return 365 * st["var"]
    if kind == "no_annualisation_daily_sd":
        return st["var"]
    if kind == "multiply_by_252_instead_of_sqrt_252":
        return 252 * 252 * st["var"]
    if kind == "zero_mean_rms_denominator_n_minus_1":
        return 252 * st["sumsq"] / (n - 1)
    if kind == "window_of_251_returns_oldest_dropped":
        return stats(xs[1:])["avar"]
    raise KeyError(kind)


# ------------------------------------------------------------------ fixture 01
def verify_01():
    nm = "01"
    fx = load("01_vol_definition.yaml")
    check_calendar(fx, nm)
    sec = {}
    for rec in fx["securities"]:
        b = make_bars(fx, rec, nm)
        sec[b.id] = b
        t = 252
        check(all(ch == "." for ch in b.flags.values()), f"{nm}/{b.id}: all bars must be genuine")
        ev = b.evaluate(t, 5)
        e = rec["expected"]
        check(e["status"] == "eligible" and e["details"] == [] and e["reason_code"] is None, f"{nm}/{b.id}: status")
        check(e["valid_observation_count"] == 252 == len(ev["xs"]), f"{nm}/{b.id}: count")
        st = stats(ev["xs"])
        check_num(e["mean"], st["mean"], f"{nm}/{b.id} mean")
        check_num(e["sum_squared_deviations"], st["ssd"], f"{nm}/{b.id} SSD")
        check_num(e["variance_sample_n_minus_1"], st["var"], f"{nm}/{b.id} variance")
        check_vol(e["daily_sd"], st["var"], f"{nm}/{b.id} daily sd")
        check_num(e["annualised_variance"], st["avar"], f"{nm}/{b.id} annualised variance")
        check_vol(e["vol"], st["avar"], f"{nm}/{b.id} vol")
        check_vol(e["signal_negative_vol"], st["avar"], f"{nm}/{b.id} signal", negative=True)
        # hand-tractable structure
        if b.id == "S001":
            check(st["mean"] == F(1, 220) and st["ssd"] == F(27783, 12100) and st["var"] == F(27783, 3037100), "01: S001 hand values")
            check(all(x in (F(1, 10), F(-1, 11)) for x in ev["xs"]) and ev["xs"].count(F(1, 10)) == 126, "01: S001 pattern")
        if b.id == "S002":
            check(st["mean"] == F(1, 48), "01: S002 mean 1/48")
            cnt = {v: ev["xs"].count(v) for v in set(ev["xs"])}
            check(cnt == {F(1, 5): 63, F(-1, 6): 63, F(-1, 5): 63, F(1, 4): 63}, "01: S002 pattern counts")
        # wrong values
        distinct = {w["name"] for w in rec["wrong_values_mutation_references"]}
        for w in rec["wrong_values_mutation_references"]:
            where = f"{nm}/{b.id} wrong {w['name']}"
            check("derivation" in w, where + ": derivation")
            if w["name"] == "dividend_dropped_price_only_return":
                xs2 = [b.slot(j, use_div=False)[1] for j in range(1, 253)]
                sq = stats(xs2)["avar"]
            elif w["name"] == "dividend_counted_twice":
                xs2 = [b.slot(j)[1] for j in range(1, 253)]
                j0 = 100
                xs2[j0 - 1] = (F(b.closes[j0]) + 2 * b.divs[j0]) / F(b.closes[j0 - 1]) - 1
                sq = stats(xs2)["avar"]
            else:
                sq = wrong_vol_sq(w["name"], ev["xs"], st)
            check_vol(w["wrong_vol"], sq, where)
            if w["name"] != "dividend_dropped_price_only_return" or b.id != "S001":
                check(sq != st["avar"], where + ": mutation value equals the correct value (undetectable)")
        for nd in rec.get("mutation_not_distinguishable_on_this_series", []):
            sq = wrong_vol_sq(nd["name"], ev["xs"], st)
            check(sq == st["avar"], f"{nm}/{b.id}: claimed undetectable mutation {nd['name']} actually differs")
            check(nd["name"] not in distinct, f"{nm}/{b.id}: undetectable mutation also listed as a wrong value")
        for needed in ("population_sd_divisor_n", "annualise_with_sqrt_365", "no_annualisation_daily_sd", "multiply_by_252_instead_of_sqrt_252"):
            check(needed in distinct, f"{nm}/{b.id}: missing mutation {needed}")
    # dividend security: return at the ex-date
    c = sec["S003"]
    check(c.divs == {100: F(1)} and c.slot(100)[1] == F(-9, 110), "01: S003 dividend return -9/110")
    check(c.closes[99] == 110 and c.closes[100] == 100, "01: S003 closes around the ex-date")
    check(fx["securities"][2]["description"].find(c.date_of(100)) >= 0, "01: S003 description names the ex-date")
    # daily total return definition cases
    cases = {c_["id"]: c_ for c_ in fx["daily_total_return_definition_cases"]}
    check_num(cases["DR1_plain"]["expected_return"], F(51 + 0, 50) - 1, "01 DR1")
    check_num(cases["DR2_dividend_on_ex_date"]["expected_return"], F(51 + 1, 50) - 1, "01 DR2")
    check_num(cases["DR2_dividend_on_ex_date"]["price_only_trap_return"], F(51, 50) - 1, "01 DR2 trap")
    check_num(cases["DR3_two_for_one_split"]["expected_return"], F(55) / (F(100) / 2) - 1, "01 DR3")
    check_num(cases["DR3_two_for_one_split"]["split_ignored_trap_return"], F(55, 100) - 1, "01 DR3 trap")
    check_num(cases["DR4_vendor_adjusted_series_used_alone"]["expected_return"], F(52, 50) - 1, "01 DR4")
    c5 = cases["DR5_adjusted_series_plus_dividend_rejected"]
    check(c5["expected_rejection"] == {"error_code": "DOUBLE_COUNTED_DIVIDEND", "events": []}, "01 DR5 rejection")
    check_num(c5["wrong_value_if_not_rejected"], F(52 + 1, 50) - 1, "01 DR5 trap")
    return fx


# ------------------------------------------------------------------ fixture 02
def verify_02():
    nm = "02"
    fx = load("02_obs_boundary.yaml")
    check_calendar(fx, nm)
    secs = {}
    for rec in fx["securities"]:
        b = make_bars(fx, rec, nm)
        secs[b.id] = b
        got = [e["max_gap_sessions"] for e in rec["expected_by_max_gap_sessions"]]
        check(got == ILLUSTRATIVE, f"{nm}/{b.id}: illustrative values")
        for e in rec["expected_by_max_gap_sessions"]:
            check("NOT a project default" in e["max_gap_sessions_status"], f"{nm}/{b.id}: label")
            ev = b.evaluate(252, e["max_gap_sessions"])
            check_block(e, ev, e["max_gap_sessions"], 252, b, f"{nm}/{b.id} G={e['max_gap_sessions']}")
    # boundary claims
    def valid(s, G=5):
        return len(secs[s].evaluate(252, G)["xs"])
    check(valid("S001") == 240 and valid("S002") == 239, "02: 240/239 boundary")
    for G in ILLUSTRATIVE:
        check(secs["S001"].evaluate(252, G)["eligible"], "02: exactly 240 must be eligible")
        e2 = secs["S002"].evaluate(252, G)
        check((not e2["eligible"]) and e2["details"] == ["BELOW_MIN_VALID_OBSERVATIONS"], "02: 239 excluded by count only")
        check(e2["longest"] <= 2, "02: boundary securities isolate the count test")
    lg = {s: secs[s].evaluate(252, 5)["longest"] for s in secs}
    check([lg[s] for s in ("S003", "S004", "S005", "S006", "S007", "S008")] == [2, 3, 5, 6, 3, 3], f"02: longest gaps {lg}")
    # the parameter changes the outcome for S004, S005, S007, S008, not for S003 and S006
    outcome = {s: [secs[s].evaluate(252, G)["eligible"] for G in ILLUSTRATIVE] for s in secs}
    check(outcome["S003"] == [True, True] and outcome["S006"] == [False, False], "02: parameter-insensitive cases")
    for s in ("S004", "S005", "S007", "S008"):
        check(outcome[s] == [False, True], f"02: {s} must flip between the illustrative values")
    # alternative-rule informational block
    for a in fx["informational_alternative_rules"]:
        b = secs[a["security"]]
        ev = b.evaluate(252, None)
        interior = [(x, y) for x, y in ev["runs"] if x > 252 - 251 and y < 252]
        li = max((y - x + 1 for x, y in interior), default=0)
        check(a["longest_interior_gap"] == li, "02: interior gap")
        for o in a["outcome_by_max_gap_sessions"]:
            check(o["status"] == ("eligible" if len(ev["xs"]) >= 240 and li <= o["max_gap_sessions"] else "excluded"), "02: alt outcome")
    pa = fx["parameter_absent_rejection"]
    check(pa["expected"]["error_code"] == "MAX_GAP_SESSIONS_NOT_SPECIFIED" and pa["input"]["max_gap_sessions"] is None and pa["expected"]["signals"] == [], "02: absent parameter rejection")
    return fx


# ------------------------------------------------------------------ fixture 03
def verify_03():
    nm = "03"
    fx = load("03_zero_and_stale.yaml")
    check_calendar(fx, nm)
    secs = {}
    for rec in fx["securities"]:
        b = make_bars(fx, rec, nm)
        secs[b.id] = b
        for e in rec["expected_by_max_gap_sessions"]:
            ev = b.evaluate(252, e["max_gap_sessions"])
            check_block(e, ev, e["max_gap_sessions"], 252, b, f"{nm}/{b.id} G={e['max_gap_sessions']}")
        # mutations
        raw = [F(b.closes[j]) / F(b.closes[j - 1]) - 1 for j in range(1, 253)]
        for m in rec["mutation_references"]:
            where = f"{nm}/{b.id} mut {m['name']}"
            check("derivation" in m, where + ": derivation")
            if m["name"] == "stale_or_carried_bars_counted_as_valid_zero_returns":
                st = stats(raw)
                check(m["wrong_valid_observation_count"] == 252, where + ": count")
                check_vol(m["wrong_vol"], st["avar"], where)
                check(any(ch == "S" for ch in b.flags.values()), where + ": only for series with stale bars")
                check(not all(b.evaluate(252, G)["eligible"] for G in ILLUSTRATIVE), where + ": the correct rules exclude this series under at least one illustrative maximum gap")
            elif m["name"] == "genuine_zero_returns_dropped_as_if_missing":
                nz = [x for x in raw if x != 0]
                check(m["wrong_valid_observation_count"] == len(nz), where + ": count")
                if nz:
                    st = stats(nz)
                    check_vol(m["wrong_vol"], st["avar"], where)
                    check(st["avar"] != stats(raw)["avar"], where + ": must differ from the correct value")
                else:
                    check(len(nz) < 240, where + ": all-zero series would be excluded")
            else:
                check(False, where + ": unknown mutation")
    # structural claims
    zs = {s: [secs[s].closes[j] for j in range(253)] for s in secs}
    check(zs["S001"] == zs["S002"] and zs["S003"] == zs["S004"], "03: genuine/stale pairs must have identical close lists")
    check(secs["S001"].evaluate(252, 2)["xs"] == [F(0)] * 252, "03: S001 252 zero returns")
    e = secs["S001"].evaluate(252, 2)
    check(stats(e["xs"])["avar"] == 0 and e["eligible"], "03: ZALL vol 0 eligible")
    z10 = secs["S003"].evaluate(252, 2)
    check(z10["eligible"] and z10["xs"].count(F(0)) == 10 and len(z10["xs"]) == 252, "03: Z10 has 10 valid zero returns")
    st10 = secs["S004"].evaluate(252, 5)
    check(len(st10["xs"]) == 241 and st10["longest"] == 11 and not st10["eligible"], "03: S10 241 valid, gap 11")
    s3 = {G: secs["S005"].evaluate(252, G)["eligible"] for G in ILLUSTRATIVE}
    check(s3 == {2: False, 5: True}, "03: S3 flips between the illustrative values")
    return fx


# ------------------------------------------------------------------ fixture 04
def verify_04():
    nm = "04"
    fx = load("04_forward_leakage_trap.yaml")
    check_calendar(fx, nm)
    vs = {}
    for rec in fx["variants"]:
        b = make_bars(fx, rec, nm)
        vs[len(vs)] = b
        check(all(ch == "." for ch in b.flags.values()), f"{nm}: all bars genuine")
    calm, wild = vs[0], vs[1]
    check(all(calm.closes[j] == wild.closes[j] for j in range(-1, 253)), "04: variants must agree up to the formation close")
    check(any(calm.closes[j] != wild.closes[j] for j in range(253, 273)), "04: variants must differ afterwards")
    check(calm.date_of(252) == "2024-01-31" and calm.date_of(253) == fx["variant_difference"]["first_changed_session"], "04: change point")
    ev1c, ev1w = calm.evaluate(252, 5), wild.evaluate(252, 5)
    check(ev1c["xs"] == ev1w["xs"], "04: F1 return series must be identical")
    s1 = stats(ev1c["xs"])
    for key, ev in (("calm", ev1c), ("wild", ev1w)):
        blk = fx["expected"]["F1"][key]
        check_vol(blk["vol"], s1["avar"], f"04 F1 {key} vol")
        check_vol(blk["signal_negative_vol"], s1["avar"], f"04 F1 {key} signal", negative=True)
        check_num(blk["variance_sample_n_minus_1"], s1["var"], f"04 F1 {key} var")
        check_num(blk["annualised_variance"], s1["avar"], f"04 F1 {key} avar")
        check(blk["valid_observation_count"] == 252 and blk["status"] == "eligible", "04 F1 status")
    check(fx["expected"]["F1"]["calm_equals_wild"] is True, "04: flag")
    # hand structure of the F1 value
    from collections import Counter
    cnt = Counter(ev1c["xs"])
    check(cnt == Counter({F(1, 10): 126, F(-1, 11): 125, F(4, 11): 1}), "04: F1 multiset")
    ev2c, ev2w = calm.evaluate(272, 5), wild.evaluate(272, 5)
    s2c, s2w = stats(ev2c["xs"]), stats(ev2w["xs"])
    for key, st in (("calm", s2c), ("wild", s2w)):
        blk = fx["expected"]["F2"][key]
        check_vol(blk["vol"], st["avar"], f"04 F2 {key} vol")
        check_num(blk["variance_sample_n_minus_1"], st["var"], f"04 F2 {key} var")
        check_vol(blk["signal_negative_vol"], st["avar"], f"04 F2 {key} signal", negative=True)
    check(s2c["avar"] != s2w["avar"] and s2c["avar"] != s1["avar"] and s2w["avar"] != s1["avar"], "04: F2 values must differ")
    # mutations
    mm = fx["mutation_references"]
    xs_t1 = [calm.slot(j)[1] for j in range(0, 252)]            # window ending at t-1
    xs_t1w = [wild.slot(j)[1] for j in range(0, 252)]
    check(xs_t1 == xs_t1w, "04: t-1 window identical for both variants")
    st = stats(xs_t1)
    blk = mm["window_ending_at_t_minus_1_formation_close_excluded"]
    check_vol(blk["vol"], st["avar"], "04 mutation t-1 vol")
    check_vol(blk["signal_negative_vol"], st["avar"], "04 mutation t-1 signal", negative=True)
    check(st["avar"] != s1["avar"] and blk["differs_from_correct"] is True, "04: t-1 mutation must differ from the correct value")
    fw = mm["window_shifted_forward_onto_future"]
    xs_fc = [calm.slot(j)[1] for j in range(21, 273)]
    xs_fw = [wild.slot(j)[1] for j in range(21, 273)]
    check(xs_fc == ev2c["xs"] and xs_fw == ev2w["xs"], "04: shifted window = F2 window")
    check_vol(fw["calm"]["vol"], stats(xs_fc)["avar"], "04 forward calm")
    check_vol(fw["wild"]["vol"], stats(xs_fw)["avar"], "04 forward wild")
    check(stats(xs_fc)["avar"] != stats(xs_fw)["avar"], "04: forward mutation shows a calm/wild difference at F1")
    return fx


# ------------------------------------------------------------------ fixture 05
def cmp_rank(vols, vol_desc=False, id_desc=False):
    def cmp(a, b):
        va, vb = vols[a], vols[b]
        if va != vb:
            return (-1 if va > vb else 1) if vol_desc else (-1 if va < vb else 1)
        ia, ib = int(a[1:]), int(b[1:])
        if ia == ib:
            return 0
        return (-1 if ia > ib else 1) if id_desc else (-1 if ia < ib else 1)
    return sorted(vols, key=functools.cmp_to_key(cmp))


def availability(N):
    k = N // 5   # floor(0.2 N) for integer N
    det = []
    if k < 20:
        det.append("BELOW_MIN_LEG_NAMES")
    if N < 100:
        det.append("BELOW_MIN_TOTAL_NAMES")
    return k, sorted(det)


def verify_05():
    nm = "05"
    fx = load("05_ranking.yaml")
    # reconstruct vols by the stated rule
    base = {n: (37 * n) % 101 for n in range(1, 101)}
    check(sorted(base.values()) == list(range(1, 101)), "05: base values are a permutation of 1..100")
    inv = {v: n for n, v in base.items()}
    pct = {n: base[n] + 10 for n in range(1, 101)}
    for grp, mid in (([19, 20, 21], 20), ([80, 81, 82], 81), ([50, 51], 50), ([5, 6], 5)):
        for v in grp:
            pct[inv[v]] = mid + 10
    vols = {f"S{n:03d}": F(pct[n], 100) for n in range(1, 101)}
    rows = fx["eligible"]
    check([r["id"] for r in rows] == [r["id"] for r in sorted(rows, key=lambda r: r["pos"])], "05: rows in position order")
    check(len(rows) == 100 and {r["id"] for r in rows} == set(vols), "05: 100 distinct eligible ids")
    order = cmp_rank(vols)
    for p, r in enumerate(rows, 1):
        i = r["id"]
        where = f"05 row {i}"
        check(r["pos"] == p and order[p - 1] == i, f"{where}: position")
        check_num(r["vol"], vols[i], where + " vol")
        check_num(r["signal_negative_vol"], -vols[i], where + " signal")
        smaller = sum(1 for j in vols if vols[j] < vols[i])
        eq_lower = sum(1 for j in vols if vols[j] == vols[i] and j < i)
        check(p == 1 + smaller + eq_lower, f"{where}: counting rule")
        leg = "long_low_vol" if p <= 20 else ("short_high_vol" if p >= 81 else "middle")
        check(r["leg"] == leg, f"{where}: leg")
        check(f"= 1 + {smaller} + {eq_lower} = {p}" in r["derivation"], f"{where}: derivation text")
    # signal order: descending signal (= -vol), id ascending, equals vol ascending / id ascending
    sig = {i: -v for i, v in vols.items()}
    order2 = sorted(sig, key=lambda i: (-sig[i], i))
    check(order2 == order, "05: signal-descending order equals vol-ascending order")
    exp = fx["expected"]
    check(exp["k"] == 20 == 100 // 5 and exp["middle_count"] == 60, "05: k")
    check(exp["long_low_vol_in_ranking_order"] == order[:20], "05: long leg")
    check(exp["short_high_vol_in_ranking_order"] == order[80:], "05: short leg")
    check(max(vols[i] for i in order[:20]) <= min(vols[i] for i in order[20:]) and max(vols[i] for i in order[:80]) <= min(vols[i] for i in order[80:]), "05: legs are low / high vol")
    for wk, k in (("economic_factor_spread", 20), ("funded_research_portfolio", 40)):
        w = exp["weights"][wk]
        check_num(w["long_weight"], F(1, k), f"05 {wk} long")
        check_num(w["short_weight"], F(-1, k), f"05 {wk} short")
    check(exp["weights"]["economic_factor_spread"]["gross_exposure"] == 2 and exp["weights"]["funded_research_portfolio"]["gross_exposure"] == 1, "05: gross exposure")
    check(20 * F(1, 20) * 2 == 2 and 20 * F(1, 40) * 2 == 1, "05: gross arithmetic")
    # ties
    groups = {}
    for i, v in vols.items():
        groups.setdefault(v, []).append(i)
    ties = {tuple(sorted(g)): v for v, g in groups.items() if len(g) > 1}
    fxties = {tuple(t["ids"]): fr(t["vol"]["fraction"]) for t in fx["tie_groups"]}
    check(ties == fxties, "05: tie groups")
    for t in fx["tie_groups"]:
        pos = sorted(order.index(i) + 1 for i in t["ids"])
        check(pos == t["positions"] and pos == list(range(pos[0], pos[-1] + 1)), "05: tie positions consecutive")
        check({i: order.index(i) + 1 for i in t["ids"]} == t["assignment"], "05: tie assignment")
        check(all(order.index(a) < order.index(b) for a, b in zip(sorted(t["ids"]), sorted(t["ids"])[1:])), "05: ids ascending within a tie")
        check(t["straddles_long_boundary"] == (pos[0] <= 20 < pos[-1]) and t["straddles_short_boundary"] == (pos[0] <= 80 < pos[-1]), "05: straddle flags")
    tr = fx["tie_resolution"]
    g1 = tr["long_boundary_group_ids"]
    g2 = tr["short_boundary_group_ids"]
    check(tr["in_long_leg"] == [i for i in g1 if i in order[:20]] and tr["out_of_long_leg"] == [i for i in g1 if i not in order[:20]] and len(tr["out_of_long_leg"]) == 1, "05: long boundary tie resolution")
    check(tr["in_short_leg"] == [i for i in g2 if i in order[80:]] and tr["out_of_short_leg"] == [i for i in g2 if i not in order[80:]] and len(tr["in_short_leg"]) == 2, "05: short boundary tie resolution")
    check(tr["out_of_long_leg"] == [max(g1)] and tr["out_of_short_leg"] == [min(g2)], "05: largest id leaves the long leg, smallest id stays out of the short leg")
    # counts
    check(fx["universe_count"] == 103 and fx["eligible_count"] == 100, "05: counts")
    check_num(fx["fraction_excluded"], F(103 - 100, 103), "05 fraction_excluded")
    check([e["id"] for e in fx["excluded"]] == ["S101", "S102", "S103"] and all(e["vol"] is None and e["reason_code"] in REASONS for e in fx["excluded"]), "05: excluded names")
    # availability
    for c in fx["availability_cases"]:
        N = c["eligible_count"]
        k, det = availability(N)
        check(c["k_floor_0_2_N"] == k, f"05 {c['id']}: k")
        check_num(c["fraction_excluded"], F(c["universe_count"] - N, c["universe_count"]), f"05 {c['id']} fraction_excluded")
        if det:
            check(c["expected"]["status"] == "unavailable" and c["expected"]["reason_code"] == "unknown" and c["expected"]["details"] == det
                  and c["expected"]["long_low_vol"] is None and c["expected"]["weights"] is None, f"05 {c['id']}: unavailable encoding")
        else:
            check(c["expected"]["status"] == "available" and c["expected"]["details"] == [] and c["expected"]["long_low_vol"] == order[:20] and c["expected"]["short_high_vol"] == order[80:], f"05 {c['id']}: available")
        check("derivation" in c, f"05 {c['id']}: derivation")
    # N>=100 implies k>=20 (so the leg test never binds), brute force
    check(all(availability(N)[0] >= 20 for N in range(100, 5001)) and all(availability(N)[1] for N in range(1, 100)), "05: availability brute force")
    # mutations
    mm = fx["mutation_references"]
    neg = {i: -v for i, v in vols.items()}
    flipped = cmp_rank(neg)
    check(mm["sign_flipped_rank_plus_vol"]["long_leg_in_ranking_order"] == flipped[:20] and mm["sign_flipped_rank_plus_vol"]["short_leg_in_ranking_order"] == flipped[80:], "05: sign flipped")
    check(set(flipped[:20]) & set(order[:20]) == set(), "05: flipped long leg has no common name with the correct long leg")
    idd = cmp_rank(vols, id_desc=True)
    check(mm["ties_by_id_descending"]["long_leg_in_ranking_order"] == idd[:20] and mm["ties_by_id_descending"]["short_leg_in_ranking_order"] == idd[80:], "05: ids descending")
    check(set(idd[:20]) != set(order[:20]) and set(idd[80:]) != set(order[80:]), "05: id-descending mutation changes both legs")
    sep = cmp_rank(vols, vol_desc=True)[:20]
    check(mm["short_leg_ranked_separately_from_the_bottom"]["short_leg"] == sep and set(sep) != set(order[80:]), "05: separately ranked short leg differs")
    v0 = dict(vols)
    v0.update({"S101": F(0), "S102": F(0), "S103": F(0)})
    o0 = cmp_rank(v0)
    k0 = 103 // 5
    z = mm["missing_vol_treated_as_zero"]
    check(z["k"] == k0 and z["long_leg_in_ranking_order"] == o0[:k0] and z["short_leg_in_ranking_order"] == o0[103 - k0:], "05: missing as zero")
    check(o0[:3] == ["S101", "S102", "S103"] and set(o0[:k0]) != set(order[:20]), "05: missing-as-zero would enter the long leg")
    check_num(z["fraction_excluded_reported"], F(0), "05 zero mutation fraction")
    return fx


# ------------------------------------------------------------------ fixture 06
def verify_06():
    nm = "06"
    fx = load("06_terminal_event.yaml")
    check_calendar(fx, nm)
    secs = {}
    for rec in fx["securities"]:
        b = make_bars(fx, rec, nm)
        secs[b.id] = b
        for e in rec["expected"]:
            t = 252 if e["formation"] == "F1" else 272
            ev = b.evaluate(t, e["max_gap_sessions"])
            check_block(e, ev, e["max_gap_sessions"], t, b, f"{nm}/{b.id} {e['formation']} G={e['max_gap_sessions']}")
    ctrl = secs["S001"].evaluate(252, 5)
    for sid in ("S004",):
        check(secs[sid].evaluate(252, 5)["xs"] == ctrl["xs"], "06: S004 at F1 equals the control return series")
    check(stats(ctrl["xs"])["avar"] == F(1750329, 759275), "06: control vol^2 equals fixture 01 S001")
    # precedence of the terminal rule and independence from count and gap
    for G in ILLUSTRATIVE:
        e = secs["S002"].evaluate(252, G)
        check(e["reason"] == "terminated" and "UNRESOLVED_TERMINAL_EVENT" in e["details"] and len(e["xs"]) == 248, "06: S002")
        e = secs["S003"].evaluate(252, G)
        check(e["details"] == ["UNRESOLVED_TERMINAL_EVENT"] and len(e["xs"]) == 251 and e["longest"] == 1, "06: S003 excluded by the terminal rule alone")
    check(secs["S002"].evaluate(252, 5)["details"] == ["UNRESOLVED_TERMINAL_EVENT"], "06: S002 at G=5 excluded by terminal rule alone")
    check(secs["S004"].events[0]["j"] == 255 and secs["S004"].date_of(255) == "2024-02-05", "06: S004 event date")
    # unspecified probe
    pr = fx["unspecified_probe"]
    b = make_bars(fx, pr, nm)
    ev = b.evaluate(252, None)
    check(pr["expected"]["status"] == "UNSPECIFIED_NOT_ASSERTED", "06: probe flagged")
    check(pr["expected"]["literal_rule_diagnostics"]["valid_observation_count"] == len(ev["xs"]) and pr["expected"]["literal_rule_diagnostics"]["longest_gap_sessions"] == ev["longest"], "06: probe diagnostics")
    check(b.events[0]["status"] == "resolved" and b.events[0]["proceeds"] == 108, "06: probe event")
    return fx


# ------------------------------------------------------------------ structural: derivations
def is_number_rec(d):
    return isinstance(d, dict) and (("fraction" in d and "decimal" in d) or "exact_square" in d)


def walk(node, has_derivation, path, fname):
    if isinstance(node, dict):
        if is_number_rec(node):
            check(has_derivation, f"{fname}: number at {path} has no enclosing derivation")
            return
        here = has_derivation or any("derivation" in k for k in node)
        for k, v in node.items():
            walk(v, here, f"{path}/{k}", fname)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk(v, has_derivation, f"{path}[{i}]", fname)


def main():
    out = {}
    out["01"] = verify_01()
    out["02"] = verify_02()
    out["03"] = verify_03()
    out["04"] = verify_04()
    out["05"] = verify_05()
    out["06"] = verify_06()
    names = {"01": "01_vol_definition.yaml", "02": "02_obs_boundary.yaml", "03": "03_zero_and_stale.yaml",
             "04": "04_forward_leakage_trap.yaml", "05": "05_ranking.yaml", "06": "06_terminal_event.yaml"}
    for k, fx in out.items():
        walk(fx, False, "", names[k])
        check(fx["schema_version"] == 1 and "conditional_on" in fx and fx["conditional_on"], f"{names[k]}: schema_version / conditional_on")
        check(fx["fixture"] == "wp10/" + names[k][:-5], f"{names[k]}: fixture name")
    print(f"checks run: {CHECKS}")
    if FAILURES:
        print(f"FAILURES: {len(FAILURES)}")
        for f in FAILURES[:60]:
            print("  -", f)
        return 1
    print("ALL WP10 ORACLE CHECKS AGREE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
