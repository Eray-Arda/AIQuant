#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""Generator of the RUNNER ACCOUNT-PATH hand fixtures (runner phase 2b: the WP3 v1.3 NEXT_OPEN_EXECUTION account).

Writes bars.csv, 00_inputs.yaml, 01_targets.yaml, 02_accounts.yaml, 03_flat_periods.yaml, 04_terminal_variants.yaml,
05_cost_scenarios.yaml and 06_boundary_attribution.yaml.  Every expected value is computed here by brute force with exact
Fractions from the generated bars; verify_oracle.py is the INDEPENDENT second derivation (it reads bars.csv and
00_inputs.yaml only and imports nothing from this file).

Run:  python3 build_fixture.py     (deterministic; no clock, no RNG)
No project code is imported (fixture-author rule, [G p.8, p.34]).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import math
import os
import sys
from decimal import Decimal, getcontext
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
getcontext().prec = 80

START = "2023-02-01"          # first session of the world
END = "2024-06-28"            # last session of the world
ACCOUNT_FIRST = "2024-02-29"  # first listed account session (the D1 decision close)

DECISION_DATES = ["2024-02-29", "2024-03-28", "2024-04-30", "2024-05-31"]
DECISION_IDS = ["D1", "D2", "D3", "D4"]
SEGMENT_OF_DECISION = {  # D69 / C24 segment tag carried by each decision's target
    "D1": "FUNDED_RESEARCH_PORTFOLIO",
    "D2": "FUNDED_RESEARCH_PORTFOLIO",
    "D3": "FLAT_UNAVAILABLE",
    "D4": "FUNDED_RESEARCH_PORTFOLIO",
}
STARTING_CASH = F(1_000_000)
COST_BP_1X = F(1, 1000)                 # D49: 10 bp per side at 1x
BORROW_PER_SESSION = F(25, 10000) / 252  # D49: 0.0025/252 per NYSE session on actual short notional
PORTFOLIO_LABEL = "FUNDED_RESEARCH_PORTFOLIO"
MIN_TOTAL, MIN_LEG = 100, 20
PRICE_MIN = F(5)
BAND_HALF = F(5, 1000)

# ----------------------------------------------------------------------------------------------------------------
# calendar from rules (2023..2024 NYSE full-day closures, asserted against the published lists)
# ----------------------------------------------------------------------------------------------------------------
HOLIDAYS = {
    "2023-01-02", "2023-01-16", "2023-02-20", "2023-04-07", "2023-05-29", "2023-06-19",
    "2023-07-04", "2023-09-04", "2023-11-23", "2023-12-25",
    "2024-01-01", "2024-01-15", "2024-02-19", "2024-03-29", "2024-05-27", "2024-06-19",
    "2024-07-04", "2024-09-02", "2024-11-28", "2024-12-25",
}


def iso(d: dt.date) -> str:
    return d.isoformat()


def sessions_between(a: str, b: str) -> list:
    d0, d1 = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    out, d = [], d0
    while d <= d1:
        if d.weekday() < 5 and iso(d) not in HOLIDAYS:
            out.append(iso(d))
        d += dt.timedelta(days=1)
    return out


SESSIONS = sessions_between(START, END)
SJ = {s: i for i, s in enumerate(SESSIONS)}


def next_session(s: str) -> str:
    return SESSIONS[SJ[s] + 1]


def month_of(s: str) -> str:
    return s[:7]


def cal_index(s: str) -> int:
    """k = 1 for 2023-02 ... k = 17 for 2024-06 (the month index of the session's calendar month)."""
    y, m = int(s[:4]), int(s[5:7])
    return (y - 2023) * 12 + m - 1


MONTH_ENDS = {}          # 'YYYY-MM' -> last session of that month in the world
for s in SESSIONS:
    MONTH_ENDS[month_of(s)] = s


def month_end(month: str) -> str:
    return MONTH_ENDS[month]


# ----------------------------------------------------------------------------------------------------------------
# number formatting: every computed number is {fraction, decimal, decimal_is_exact, derivation}
# ----------------------------------------------------------------------------------------------------------------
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
        return format(d.normalize(), "f"), True
    q = d.quantize(Decimal(1).scaleb(d.adjusted() - sig + 1))
    return format(q, "f"), False


def num(x: F, derivation: str) -> dict:
    x = F(x)
    s = fstr(x)
    d, ex = dec_of(x)
    if len(s) <= 200:
        return {"fraction": s, "decimal": d, "decimal_is_exact": ex, "derivation": derivation}
    return {"decimal": d, "decimal_is_exact": False, "fraction_digest": "sha256:" + hashlib.sha256(s.encode()).hexdigest(),
            "fraction_chars": len(s), "derivation": derivation}


def sv(x) -> str:
    """The display string of a value inside a derivation: exact when short, else the 15-significant-digit decimal."""
    x = F(x)
    s = fstr(x)
    if len(s) <= 24:
        return s
    d, ex = dec_of(x)
    return ("~" if not ex else "") + d


def summ(x: F, parts, derivation: str) -> dict:
    """A number whose derivation shows the sum of the given (Fraction, label) parts."""
    body = " + ".join(f"{fstr(F(v))} [{lb}]" for v, lb in parts)
    return num(x, f"{body} = {fstr(F(x))} ({derivation})" if derivation else f"{body} = {fstr(F(x))}")


DASH = "-"


def prod(x: F, parts, derivation: str = "") -> dict:
    body = " x ".join(f"{fstr(F(v))} [{lb}]" for v, lb in parts)
    return num(x, f"{body} = {fstr(F(x))}" + (f" ({derivation})" if derivation else ""))


def rate(x: F, parts, derivation: str) -> dict:
    body = " x ".join(f"{fstr(F(v))} [{lb}]" for v, lb in parts)
    return num(x, f"{body} = {fstr(F(x))} ({derivation})")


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


# ----------------------------------------------------------------------------------------------------------------
# the world: 101 securities, momentum-only, every price derivable from the family formulas
#   close(s) = x_k + b_j/100 dollars,  x_k = P0 + s*k (integer dollars), b_j = (me(k) - j) mod 2
#   open(s)  = close(s) - d/100 dollars (a constant per-security intraday offset, so both legs of a session are live)
#   month-end close is exactly x_k (no divisor), so momentum is a ratio of two integers
# ----------------------------------------------------------------------------------------------------------------
class Sec:
    def __init__(self, sid, role, P0, s, d, vol_lo, vol_hi, note="", **kw):
        self.id = sid
        self.role = role
        self.P0 = P0
        self.s = s
        self.d = d                 # open offset in cents
        self.vol_lo, self.vol_hi = vol_lo, vol_hi
        self.note = note
        self.overrides = kw.get("overrides", {})       # session -> close (dollars, exact decimal string)
        self.zero_ohlc = kw.get("zero_ohlc", {})       # session -> volume (0 => missing no_trade, >0 => unknown)
        self.absent = kw.get("absent", [])
        self.stale = kw.get("stale", [])
        self.dividends = kw.get("dividends", {})
        self.first_row = kw.get("first_row", START)
        self.last_row = kw.get("last_row", END)
        self.split = kw.get("split")                   # (effective_date, ratio) declared accepted split
        self.split_vol = kw.get("split_vol")           # (pre_even, pre_odd, post_even, post_odd)

    def x(self, k: int) -> F:
        return F(self.P0 + self.s * k)

    def close(self, s: str) -> F | None:
        if s < self.first_row or s > self.last_row:
            return None
        if s in self.absent:
            return None
        if s in self.zero_ohlc:
            return F(0)
        if s in self.overrides:
            return F(self.overrides[s])
        k = cal_index(s)
        me = month_end(month_of(s))
        b = (SJ[me] - SJ[s]) % 2
        return self.x(k) + F(b, 100)

    def open(self, s: str) -> F | None:
        c = self.close(s)
        if c is None or c == 0:
            return None
        return c - F(self.d, 100)

    def volume(self, s: str) -> int:
        j = SJ[s]
        if self.split_vol is not None:
            eff = self.split[0]
            if s < eff:
                lo, hi = self.split_vol[0], self.split_vol[1]
            else:
                lo, hi = self.split_vol[2], self.split_vol[3]
            return lo if j % 2 == 0 else hi
        return self.vol_lo if j % 2 == 0 else self.vol_hi


def vol_pair(min_dollars, min_close):
    """A volume pair whose dollar volume clears min_dollars for a name whose close never falls below min_close."""
    base = int(math.ceil(min_dollars / float(min_close))) + 1
    if base % 2 == 0:
        base += 1
    return base, base + 2


def build_specs():
    out = []
    # ---- always-winners (s = 5): DV1 (dividend payer) and W01..W18 (W01 carries the accepted 2-for-1 split) ----
    out.append(Sec("DV1", "DIVIDEND_WINNER", 95, 5, 20, *vol_pair(1_200_000, 95 + 5), dividends={"2024-03-14": "1.00"}, note="winner at every date; sole dividend 1.00 ex 2024-03-14 inside the D1 holding month (a D1 winner: the cash is credited on the ex-date); the dividend month k14 lies inside the D3 and D4 momentum windows and outside k1..k12 (D1) and k2..k13 (D2)"))
    out.append(Sec("W01", "SPLIT_WINNER", 100, 5, 20, 300002, 300006, split=("2024-03-20", F(2)), split_vol=(300002, 300006, 300001, 300003), note="winner at every date; accepted 2-for-1 split effective 2024-03-20 inside the D1 holding month (share count x2, equity unchanged)"))
    for i in range(2, 19):
        if i == 15:
            out.append(Sec("W15", "STALE_MARK_WINNER", 100 + i, 5, 20, *vol_pair(1_200_000, 100 + i + 5),
                           zero_ohlc={"2024-04-08": 0, "2024-04-09": 0},
                           note="winner at every date; zero-OHLC rows (volume 0 -> no_trade) on 2024-04-08 and 2024-04-09, INSIDE the D2 holding month (April 2024) and inside segment 1's closes: the held position is marked at its last valid close, flagged stale, with no trade (no execution session) and no price p&l; it quotes again 2024-04-10. The two missing sessions make its D3 and D4 dollar-volume windows incomplete (it is excluded at D3 and D4)"))
        else:
            out.append(Sec(f"W{i:02d}", "WINNER_CORE", 100 + i, 5, 20, *vol_pair(1_200_000, 100 + i + 5), note="plain s=+5 winner-grade name"))
    # ---- the crossing pair: XR_OUT (in at D1, out at D2) and XR_IN (out at D1, in at D2) ----
    out.append(Sec("XR_OUT", "CROSS_OUT", 119, 5, 20, *vol_pair(1_200_000, 119 + 5), note="winner at D1/D4, out of the winner leg at D2 (position 21): exits at the 2024-04-01 open (ordinary exit, [G p.9])"))
    out.append(Sec("XR_IN", "CROSS_IN", 120, 5, 20, *vol_pair(1_200_000, 120 + 5), overrides={"2024-02-29": "186.00"}, note="out at D1 (position 21), winner from D2 (position 20, XR_OUT moving to 21): the 2024-02-29 close is overridden to 186.00 (family value 185.00, +1.00); the k13 close is the D2 numerator and the D1 skipped month, so only the D2 signal moves"))
    # ---- always-losers (s = -5): SPL1 (k1 override, out at D1), TRM1 (terminal event), L01..L17, STL1 (blocked exit) ----
    out.append(Sec("SPL1", "LOSER_SPLIT_K1", 100, -5, 20, *vol_pair(1_200_000, 15), overrides={"2023-02-28": "60.00"}, note="loser from D2 on, out of the D1 loser leg; the 2023-02-28 close is overridden to 60.00 (family value 95.00), which weakens its D1 signal only (k1 is the D1 denominator and lies in no later window)"))
    out.append(Sec("TRM1", "TERMINAL_LOSER", 101, -5, 20, *vol_pair(1_200_000, 16), last_row="2024-06-12", note="loser at every date; last row 2024-06-12, terminal event effective 2024-06-13 in the D4 holding month (D76, three recovery variants)"))
    for i in range(1, 18):
        out.append(Sec(f"L{i:02d}", "LOSER_CORE", 101 + i, -5, 20, *vol_pair(1_200_000, 16), note="plain s=-5 loser-grade name"))
    out.append(Sec("STL1", "BLOCKED_EXIT_SHORT", 119, -5, 20, *vol_pair(1_200_000, 16), zero_ohlc={"2024-05-01": 0}, note="loser at every date; zero-OHLC row (volume 0 -> no_trade) on 2024-05-01, the flat exit session: the D72 blocked exit; quotes again 2024-05-02 (the retry). The missing session makes its D4 dollar-volume window incomplete (it is excluded at D4)"))
    out.append(Sec("XTRA", "LOSER_D1_ONLY", 120, -5, 20, *vol_pair(1_200_000, 16), note="loser at D1 only: with 21 s=-5 names the bottom 20 are the most negative, so the least negative (XTRA) is out at D2/D3/D4 and in at D1"))
    # ---- the three D3 price-screen names: straddle 5.00 exactly on the D3 decision session ----
    out.append(Sec("PX01", "PRICE_STRADDLE_D3", 6, 0, 20, *vol_pair(1_200_000, 5), overrides={"2024-04-30": "5.00"}, note="flat 6.00; the 2024-04-30 close is overridden to 5.00 so the D41/D45 band [4.995, 5.005] straddles $5: excluded price_band_straddles_5usd at D3 only (D58)"))
    out.append(Sec("PX02", "PRICE_STRADDLE_D3", 7, 0, 20, *vol_pair(1_200_000, 6), overrides={"2024-04-30": "5.00"}, note="flat 7.00; the 2024-04-30 close is overridden to 5.00: a D3-only screen exclusion"))
    out.append(Sec("PX03", "PRICE_STRADDLE_D3", 8, 0, 20, *vol_pair(1_200_000, 7), overrides={"2024-04-30": "5.00"}, note="flat 8.00; the 2024-04-30 close is overridden to 5.00: the third D3-only screen exclusion"))
    # ---- middle names ----
    for i in range(1, 58):
        s = 1 if i % 2 else -1
        P0 = 300 + i
        out.append(Sec(f"M{i:02d}", "MIDDLE", P0, s, 20, *vol_pair(1_200_000, P0 - 2), note="middle name (|signal| < 0.05), never in a leg"))
    return out


SPECS = build_specs()
BYID = {s.id: s for s in SPECS}


def bars_rows():
    rows = []
    for sp in SPECS:
        for s in SESSIONS:
            c = sp.close(s)
            if c is None:
                continue
            o = sp.open(s)
            if o is None:
                rows.append((sp.id, s, "0.00", "0.00", sp.volume(s), sp.dividends.get(s, "")))
            else:
                rows.append((sp.id, s, f"{Decimal(o.numerator) / Decimal(o.denominator):.2f}",
                             f"{Decimal(c.numerator) / Decimal(c.denominator):.2f}", sp.volume(s), sp.dividends.get(s, "")))
    return rows


def write_bars(rows):
    with open(os.path.join(HERE, "bars.csv"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("id,session,open,close,volume,dividend\n")
        for r in rows:
            fh.write(",".join(str(x) for x in r) + "\n")


# split factors: accepted splits effective strictly after a session (D41/D45 raw-close rule)
SPLITS = [(sp.id, sp.split[0], sp.split[1]) for sp in SPECS if sp.split]


def cum_factor(sid: str, s: str) -> F:
    """The cumulative ratio of the security's OWN accepted splits effective strictly after the session (D41/D45)."""
    f = F(1)
    for a, eff, ratio in SPLITS:
        if a == sid and eff > s:
            f *= ratio
    return f


def raw_open(sid: str, s: str) -> F | None:
    o = BYID[sid].open(s)
    return None if o is None else o * cum_factor(sid, s)


def raw_close(sid: str, s: str) -> F | None:
    c = BYID[sid].close(s)
    if c is None or c == 0:
        return None
    return c * cum_factor(sid, s)


# ----------------------------------------------------------------------------------------------------------------
# WP8 month (only the parts this world exercises) and the momentum formation
# ----------------------------------------------------------------------------------------------------------------
def usable_close(sid: str, s: str) -> bool:
    if s not in SJ:
        return False
    c = BYID[sid].close(s)
    return c is not None and c != 0


def dv_window(d: str) -> list:
    return SESSIONS[SJ[d] - 59: SJ[d] + 1]


def wp8_month(d: str) -> dict:
    """Per security: in_U, the price-screen outcome (rebuilt raw close and its band), the 60-session dollar volume."""
    rec = {}
    for sp in SPECS:
        sid = sp.id
        in_u = usable_close(sid, d)
        row = {"in_U": in_u, "base_exclusion": None, "price": None, "dv": None, "failing": []}
        if in_u:
            rc = raw_close(sid, d)
            f = cum_factor(sid, d)
            band = BAND_HALF * f
            low, high = rc - band, rc + band
            if high < PRICE_MIN:
                row["failing"].append("price_below_min")          # the whole band is below $5
            elif low < PRICE_MIN:
                row["failing"].append("price_band_straddles_5usd")  # low < 5 <= high: cannot be shown >= $5 (D58)
            row["price"] = {"raw_close": rc, "factor": f, "band": band, "band_low": low, "band_high": high}
            dvs, complete = [], True
            for w in dv_window(d):
                c = BYID[sid].close(w)
                if c is None or c == 0:
                    complete = False
                    break
                dvs.append(c * BYID[sid].volume(w))
            if not complete:
                row["failing"].append("dollar_volume_window_incomplete")
            else:
                dvs.sort()
                med = (dvs[29] + dvs[30]) / 2
                row["dv"] = {"n_usable": 60, "x30": dvs[29], "x31": dvs[30], "median": med, "passes": med >= 1_000_000}
                if med < 1_000_000:
                    row["failing"].append("dollar_volume_below_min")
        rec[sid] = row
    return rec


def month_end_obs(sid: str, month: str):
    """(split-adjusted month-end close, dividends ex-dated in that month) or (None, dividends) when it is missing."""
    sp = BYID[sid]
    s = month_end(month)
    c = sp.close(s) if (sp.first_row <= s <= sp.last_row and s not in sp.absent) else None
    if c == 0:
        c = None
    div = F(0)
    for ds, dv in sp.dividends.items():
        if month_of(ds) == month:
            div += F(dv)
    return c, div


def required_months(t1: str) -> list:
    """The twelve required month-ends t-13 .. t-2 for formation month t-1 = t1."""
    y, m = int(t1[:4]), int(t1[5:7])
    out = []
    for back in range(12, 0, -1):
        mm, yy = m - back, y
        while mm < 1:
            mm, yy = mm + 12, yy - 1
        out.append(f"{yy:04d}-{mm:02d}")
    return out


def momentum_signal(sid: str, d: str) -> dict:
    """S = prod_(k=t-12..t-2)(1+r_k) = TR_(t-2)/TR_(t-13) - 1 with the validity rule (all 12 month-ends present)."""
    months = required_months(month_of(d))
    vals, missing = {}, None
    for mb in months:
        c, div = month_end_obs(sid, mb)
        vals[mb] = None if c is None else (c, div)
        if c is None and missing is None:
            missing = {"month": mb, "reason_code": reason_of_missing_month_end(sid, mb)}
    if missing is not None:
        return {"status": "excluded", "detail": "MISSING_RETURN_IN_WINDOW", **missing}
    rets = []
    for i in range(1, len(months)):
        p0, _ = vals[months[i - 1]]
        p1, d1 = vals[months[i]]
        rets.append((p1 + d1) / p0 - 1)
    tr = F(1)
    for r in rets:
        tr *= 1 + r
    sig = tr - 1
    ident = vals[months[-1]][0] / vals[months[0]][0] - 1
    div_in_window = any(vals[mb][1] != 0 for mb in months[1:])
    assert div_in_window or sig == ident, (sid, d, sig, ident)
    return {"status": "selected", "signal": sig, "returns": rets, "months": months, "vals": vals}


def reason_of_missing_month_end(sid: str, mb: str) -> str:
    sp = BYID[sid]
    s = month_end(mb)
    if s < sp.first_row:
        return "pre_listing"
    if s > sp.last_row:
        return "terminated"
    if s in sp.absent:
        return "unknown"
    return "no_trade"


def formation(d: str):
    """Ranked eligible names, the legs and the rebalance status at one decision date."""
    wp8 = wp8_month(d)
    sig, excl = {}, []
    for sid in sorted(wp8):
        if not wp8[sid]["in_U"] or wp8[sid]["failing"]:
            continue                       # a WP8 screen failure is a pre-exclusion: counted in U, never ranked (D54)
        m = momentum_signal(sid, d)
        if m["status"] != "selected":
            excl.append((sid, m))
            continue
        sig[sid] = m["signal"]
    order = sorted(sig, key=lambda i: (-sig[i], i))
    n = len(order)
    k = n // 5
    available = n >= MIN_TOTAL and k >= MIN_LEG
    winners = order[:k] if available else []
    losers = order[n - k:] if available else []
    pre = [(sid, wp8[sid]["failing"]) for sid in sorted(wp8) if wp8[sid]["in_U"] and wp8[sid]["failing"]]
    return {"d": d, "wp8": wp8, "signals": sig, "order": order, "n": n, "k": k, "available": available,
            "winners": winners, "losers": losers, "pre_exclusions": pre, "signal_exclusions": excl,
            "in_u": [sid for sid in sorted(wp8) if wp8[sid]["in_U"]]}


FORMATIONS = {d: formation(d) for d in DECISION_DATES}
EXEC_OF_DECISION = {d: next_session(d) for d in DECISION_DATES}
for d in DECISION_DATES:
    x = FORMATIONS[d]
    print(d, "U", len(x["in_u"]), "pre", len(x["pre_exclusions"]), "N", x["n"], "k", x["k"], "avail", x["available"])
    print("   winners", x["winners"])
    print("   losers", x["losers"])
ASSETS = sorted({i for d in DECISION_DATES for i in FORMATIONS[d]["winners"] + FORMATIONS[d]["losers"]})
print("account assets", len(ASSETS), ASSETS)

# ----------------------------------------------------------------------------------------------------------------
# the WP3 v1.3 continuous account (C01-C28) on the raw price series, exact Fractions
# ----------------------------------------------------------------------------------------------------------------
ACCOUNT_SESSIONS = [s for s in SESSIONS if s >= ACCOUNT_FIRST]
TERMINAL_ASSET = "TRM1"
TERMINAL_LAST_ROW = "2024-06-12"
TERMINAL_EFFECTIVE = next_session(TERMINAL_LAST_ROW)          # 2024-06-13
RECOVERY_FRACTIONS = [F(1), F(7, 10), F(0)]
COST_MULTIPLIERS = [1, 2, 3]
FILL_OVERRIDES = []                                            # no input overrides in this world (D74 (c) is out of scope)


def targets_by_decision():
    t = {}
    for d in DECISION_DATES:
        x = FORMATIONS[d]
        if x["available"]:
            w = {sid: F(1, 2 * x["k"]) for sid in x["winners"]}
            w.update({sid: -F(1, 2 * x["k"]) for sid in x["losers"]})
            t[d] = {"segment": PORTFOLIO_LABEL, "weights": w, "k": x["k"], "available": True}
        else:
            t[d] = {"segment": "FLAT_UNAVAILABLE", "weights": {sid: F(0) for sid in ASSETS}, "k": 0, "available": False}
    return t


TARGETS = targets_by_decision()

# the segment plan: maximal runs of consecutive targets with the same tag (C27 rule 1)
SEG_PLAN = []
for d in DECISION_DATES:
    if SEG_PLAN and SEG_PLAN[-1]["tag"] == TARGETS[d]["segment"]:
        SEG_PLAN[-1]["decisions"].append(d)
    else:
        SEG_PLAN.append({"segment_id": len(SEG_PLAN) + 1, "tag": TARGETS[d]["segment"], "decisions": [d],
                         "opened_at_open_of_session": EXEC_OF_DECISION[d]})
SEG_OF_DECISION = {d: sp["segment_id"] for sp in SEG_PLAN for d in sp["decisions"]}
SEG_OPEN = {sp["segment_id"]: sp["opened_at_open_of_session"] for sp in SEG_PLAN}
SEG_TAG = {sp["segment_id"]: sp["tag"] for sp in SEG_PLAN}


def seg_closes(sid):
    """The close sessions of a segment (C27 rule 7): from its opening execution session through the session
    before the next segment's opening execution session; the last segment runs to the final close."""
    idx = [sp["segment_id"] for sp in SEG_PLAN].index(sid)
    first = SEG_OPEN[sid]
    if idx + 1 < len(SEG_PLAN):
        last = SESSIONS[SJ[SEG_OPEN[SEG_PLAN[idx + 1]["segment_id"]]] - 1]
    else:
        last = ACCOUNT_SESSIONS[-1]
    return [s for s in ACCOUNT_SESSIONS if first <= s <= last]


def run_account(cost_mult=1, recovery=F(1), with_terminal=True, borrow_mult=1):
    """The continuous account of D69/C26: one ledger; segment tags change only validation and reporting."""
    cost_rate = COST_BP_1X * cost_mult
    cash = STARTING_CASH
    shares = {a: F(0) for a in ASSETS}
    vlast = {}                        # asset -> (valuation reference price, last usable session)
    prev_equity = STARTING_CASH
    vprev = {a: None for a in ASSETS}
    events = []
    exec_cost_of_session = {}
    traded_of_session = {}
    borrow_of_session = {}
    epre_of_session = {}
    owner_of_exec = {}
    pending_retry = None
    retry_sessions = []
    flat_exits = {}
    segment_costs = {sp["segment_id"]: F(0) for sp in SEG_PLAN}
    segment_borrow = {sp["segment_id"]: F(0) for sp in SEG_PLAN}
    segment_short = {sp["segment_id"]: False for sp in SEG_PLAN}
    segment_first_short_close = {sp["segment_id"]: None for sp in SEG_PLAN}

    def open_or_stale(a, s):
        p = raw_open(a, s)
        if p is not None:
            return p, "open", False
        return (vlast[a][0], "last_valid_close_stale", True) if a in vlast else (None, None, True)

    def close_or_stale(a, s):
        p = raw_close(a, s)
        if p is not None:
            return p, False
        return (vlast[a][0], True) if a in vlast else (None, True)

    events.append({"seq": 0, "type": "initial", "cash": cash, "shares": {a: F(0) for a in ASSETS},
                   "equity": cash, "previous_equity": None})

    for s in ACCOUNT_SESSIONS:
        corp = []
        # ---- 1. corporate actions at the start of the session (C01: splits, then dividends, then terminal) ----
        for sid, eff, ratio in SPLITS:
            if eff == s:
                before = shares[sid]
                shares[sid] = before * ratio
                if sid in vlast:
                    vlast[sid] = (vlast[sid][0] / ratio, vlast[sid][1])
                if vprev.get(sid) is not None:
                    vprev[sid] = vprev[sid] / ratio
                corp.append({"kind": "split", "asset": sid, "ratio": ratio, "shares_before": before,
                             "shares_after": shares[sid], "valuation_reference_after": vlast[sid][0]})
        for sp in SPECS:
            if sp.dividends.get(s) is not None:
                amt = F(sp.dividends[s])
                entitled = shares[sp.id]
                flow = entitled * amt
                cash += flow
                corp.append({"kind": "dividend", "asset": sp.id, "ex_date": s, "amount_per_share": amt,
                             "entitled_shares_previous_close": entitled, "cash_flow": flow})
        terminal_here = None
        if with_terminal and s == TERMINAL_EFFECTIVE:
            q = shares[TERMINAL_ASSET]
            last_close, last_session = vlast[TERMINAL_ASSET]
            proceeds = recovery * last_close
            flow = q * proceeds
            cash += flow
            shares[TERMINAL_ASSET] = F(0)
            terminal_here = {"asset": TERMINAL_ASSET, "effective_date": s, "resolution": "RESOLVED",
                             "recovery_fraction": recovery, "shares_closed": q,
                             "last_valid_session": last_session, "last_valid_close": last_close,
                             "proceeds_per_share": proceeds, "cash_flow": flow}
            corp.append({"kind": "terminal", "asset": TERMINAL_ASSET, "effective_date": s, "recovery_fraction": recovery,
                         "shares_closed": q, "proceeds_per_share": proceeds, "cash_flow": flow})
        # ---- 2. execution (a decision's target, or a pending flat-exit retry) ----
        exec_d = exec_kind = retry_of = None
        if s in EXEC_OF_DECISION.values():
            exec_d = [d for d in DECISION_DATES if EXEC_OF_DECISION[d] == s][0]
            exec_kind = "decision"
        elif pending_retry is not None:
            exec_d, retry_of = pending_retry[0], pending_retry[1]
            exec_kind = "retry"
            retry_sessions.append(s)
        execution = None
        pre_rows = {}
        if exec_d is not None:
            tgt = TARGETS[exec_d]
            seg = SEG_OF_DECISION[exec_d]
            owner_of_exec[s] = seg
            epre = cash
            for a in ASSETS:
                p, src, stale = open_or_stale(a, s)
                mv = shares[a] * p
                epre += mv
                pre_rows[a] = {"shares": shares[a], "market_value": mv, "valuation_price": p,
                               "price_source": src, "stale": stale}
            orders, traded, filled_rows, blocked, noorder = {}, F(0), [], [], []
            held_or_targeted = sorted({a for a in ASSETS if shares[a] != 0 or tgt["weights"].get(a, F(0)) != 0})
            for a in held_or_targeted:
                w = tgt["weights"].get(a, F(0))
                tn = w * epre
                o = raw_open(a, s)
                can = o is not None
                p, src, stale = open_or_stale(a, s)
                ts = delta = None
                if can:
                    ts = tn / o
                    delta = ts - shares[a]
                if not can:
                    status, reason, fd = "blocked", missing_reason_of(a, s), F(0)
                    blocked.append(a)
                elif delta == 0:
                    status, reason, fd = "no_order", None, F(0)
                    noorder.append(a)
                else:
                    status, reason, fd = "filled", None, delta
                    filled_rows.append((a, fd, o))
                fn = fd * o if o is not None else F(0)
                traded += abs(fn)
                orders[a] = {"target_weight": w, "target_notional": tn, "target_shares": ts,
                             "intended_shares_delta": delta, "fill_price": o, "fill_status": status,
                             "reason_code": reason, "filled_shares_delta": fd, "filled_signed_notional": fn}
            cash_before = cash
            costs = cost_rate * traded
            cash = cash - sum((fd * o for _, fd, o in filled_rows), F(0)) - costs
            for a, fd, o in filled_rows:
                shares[a] = shares[a] + fd
            post_rows, epost = {}, cash
            for a in ASSETS:
                p, src, stale = open_or_stale(a, s)
                mv = shares[a] * p
                epost += mv
                post_rows[a] = {"shares": shares[a], "market_value": mv}
            segment_costs[seg] = segment_costs[seg] + costs
            exec_cost_of_session[s] = costs
            traded_of_session[s] = traded
            epre_of_session[s] = epre
            execution = {"execution_kind": exec_kind, "session": s, "decision_date": exec_d, "segment_id": seg,
                         "segment_tag_of_target": tgt["segment"], "retry_of_execution_session": retry_of,
                         "pre_trade_cash": cash_before,
                         "epre": epre, "pre_trade_positions": pre_rows, "orders": orders, "traded_notional": traded,
                         "costs": costs, "post_trade_cash": cash, "post_trade_equity": epost,
                         "post_trade_positions": post_rows, "blocked_assets": sorted(blocked),
                         "no_order_assets": sorted(noorder),
                         "target_gross": sum((abs(w) for w in tgt["weights"].values()), F(0)),
                         "target_net": sum(tgt["weights"].values(), F(0))}
            if tgt["segment"] == "FLAT_UNAVAILABLE":
                flat_exits[s] = {"decision_date": exec_d, "complete": not blocked,
                                 "blocked_assets": sorted(blocked), "retry_at_next_session_open": bool(blocked)}
            pending_retry = (exec_d, s) if blocked else None
        # ---- 3. close ----
        close_rows, pnl_rows = {}, {}
        net_mv = gross_mv = F(0)
        for a in ASSETS:
            p, stale = close_or_stale(a, s)
            if not stale:
                vlast[a] = (p, s)
            q = shares[a]
            mv = q * p
            net_mv += mv
            gross_mv += abs(mv)
            close_rows[a] = {"shares": q, "price_used": p, "stale": stale, "market_value": mv}
            if vprev[a] is None:
                vprev[a] = p                # the reference price of a position never marked before
            if terminal_here is not None and a == terminal_here["asset"]:
                pnl = terminal_here["shares_closed"] * (terminal_here["proceeds_per_share"] - vprev[a])
            elif exec_d is not None and a in orders and orders[a]["fill_status"] in ("filled", "no_order"):
                o = orders[a]["fill_price"]
                pnl = pre_rows[a]["shares"] * (o - vprev[a]) + close_rows[a]["shares"] * (p - o)
            else:
                pnl = close_rows[a]["shares"] * (p - vprev[a])
            pnl_rows[a] = pnl
        pnl_total = sum(pnl_rows.values(), F(0))
        cost_today = execution["costs"] if execution else F(0)
        div_today = sum((c["cash_flow"] for c in corp if c["kind"] == "dividend"), F(0))
        short_notional = sum((abs(close_rows[a]["market_value"]) for a in ASSETS if close_rows[a]["shares"] < 0), F(0))
        borrow = BORROW_PER_SESSION * borrow_mult * short_notional
        cash -= borrow
        borrow_of_session[s] = borrow
        seg_now = owner_of_exec.get(s)
        if seg_now is None:
            seg_now = max((sp["segment_id"] for sp in SEG_PLAN if SEG_OPEN[sp["segment_id"]] <= s), default=None)
        if seg_now is not None:
            segment_borrow[seg_now] = segment_borrow[seg_now] + borrow
            if any(close_rows[a]["shares"] < 0 for a in ASSETS):
                segment_short[seg_now] = True
                if segment_first_short_close[seg_now] is None:
                    segment_first_short_close[seg_now] = s
        equity = cash + net_mv
        period_return = equity / prev_equity - 1
        events.append({"seq": len(events), "type": "close", "session": s, "cash": cash, "net_market_value": net_mv,
                       "gross_market_value": gross_mv, "equity": equity, "short_notional": short_notional,
                       "borrow_accrued": borrow, "previous_equity": prev_equity, "period_return": period_return,
                       "positions": close_rows, "corporate_actions": corp, "terminal_event": terminal_here,
                       "execution": execution, "segment_id": seg_now,
                       "ledger": {"equity_change": equity - prev_equity, "dividends": div_today, "costs": cost_today,
                                  "borrow": borrow, "price_pnl": pnl_total, "price_pnl_by_asset": pnl_rows}})
        prev_equity = equity
        for a in ASSETS:
            vprev[a] = close_rows[a]["price_used"]
    # ---- segment records and the leg overlay (C27 rules 3-7) ----
    segments = []
    for sp in SEG_PLAN:
        sid = sp["segment_id"]
        start = epre_of_session[SEG_OPEN[sid]]
        idx = [q["segment_id"] for q in SEG_PLAN].index(sid)
        if idx + 1 < len(SEG_PLAN):
            nxt = SEG_OPEN[SEG_PLAN[idx + 1]["segment_id"]]
            end = epre_of_session[nxt]
            closed_at = nxt
        else:
            end = prev_equity
            closed_at = None
        labels = []
        if sp["tag"] != "FLAT_UNAVAILABLE":
            labels.append(PORTFOLIO_LABEL)
        if segment_short[sid]:
            labels.append("cost_scenario")
        labels.sort()
        segments.append({"segment_id": sid, "tag": sp["tag"], "labels": labels, "decisions": sp["decisions"],
                         "opened_at_session_open": SEG_OPEN[sid], "closed_at_open_of_session": closed_at,
                         "close_sessions": seg_closes(sid), "start_equity": start, "end_equity": end,
                         "return": end / start - 1, "costs_total": segment_costs[sid], "borrow_total": segment_borrow[sid],
                         "short_held_at_a_close": segment_short[sid],
                         "short_held_at_a_close_session": segment_first_short_close[sid]})
    observations = []
    for ev in events:
        if ev["type"] != "close":
            continue
        s = ev["session"]
        if ev["segment_id"] is None:
            observations.append(None)
            continue
        if ev["execution"] is not None:
            nxt = SEG_OPEN[ev["segment_id"]]
            prev_ids = [sp["segment_id"] for sp in SEG_PLAN if SEG_OPEN[sp["segment_id"]] < s]
            before = prev_ids[-1] if prev_ids else None
            chain = []
            if before is None:
                chain.append({"segment_id": None, "tag": None, "leg": "unowned_pre_open_leg", "start_equity": ev["previous_equity"],
                              "end_equity": ev["execution"]["epre"], "return": F(0), "costs_charged_at_open": F(0),
                              "borrow_accrued_at_close": F(0)})
            else:
                chain.append({"segment_id": before, "tag": SEG_TAG[before], "leg": "prior_close_to_open",
                              "start_equity": ev["previous_equity"], "end_equity": ev["execution"]["epre"],
                              "return": ev["execution"]["epre"] / ev["previous_equity"] - 1,
                              "costs_charged_at_open": F(0), "borrow_accrued_at_close": F(0)})
            chain.append({"segment_id": ev["segment_id"], "tag": SEG_TAG[ev["segment_id"]], "leg": "open_to_close",
                          "start_equity": ev["execution"]["epre"], "end_equity": ev["equity"],
                          "return": ev["equity"] / ev["execution"]["epre"] - 1,
                          "costs_charged_at_open": ev["execution"]["costs"],
                          "borrow_accrued_at_close": ev["borrow_accrued"]})
        else:
            start = events[ev["seq"] - 1]["equity"]
            chain = [{"segment_id": ev["segment_id"], "tag": SEG_TAG[ev["segment_id"]], "leg": "prior_close_to_close",
                      "start_equity": start, "end_equity": ev["equity"], "return": ev["equity"] / start - 1,
                      "costs_charged_at_open": F(0), "borrow_accrued_at_close": ev["borrow_accrued"]}]
        observations.append({"session": s, "observations": chain})
    account_labels = []
    if any(a in segment_short and segment_short[a] for a in segment_short):
        account_labels.append("cost_scenario")
    all_short = any(ev["type"] == "close" and any(ev["positions"][a]["shares"] < 0 for a in ASSETS) for ev in events)
    account_labels = ["cost_scenario"] if all_short else []
    first_exec = SEG_OPEN[1]
    continuity = {"first_start": epre_of_session[first_exec], "final_equity": prev_equity,
                  "return_from_equities": prev_equity / epre_of_session[first_exec] - 1,
                  "return_from_chain": _chain_product(segments)}
    return {"events": events, "segments": segments, "observations": observations, "labels": account_labels,
            "continuity": continuity, "segment_costs": segment_costs, "segment_borrow": segment_borrow,
            "flat_exits": flat_exits, "retry_sessions": retry_sessions, "retry_happened": bool(retry_sessions),
            "cost_rate": cost_rate, "recovery": recovery, "exec_cost_of_session": exec_cost_of_session,
            "traded_of_session": traded_of_session,
            "borrow_of_session": borrow_of_session, "epre_of_session": epre_of_session}


def _chain_product(segments):
    p = F(1)
    for sp in segments:
        p *= 1 + sp["return"]
    return p - 1


def missing_reason_of(a, s):
    sp = BYID[a]
    if s in sp.zero_ohlc:
        return "no_trade" if sp.zero_ohlc[s] == 0 else "unknown"
    if s in sp.absent:
        return "unknown"
    return "unknown"


RUN_1X = run_account(1, F(1))

# ----------------------------------------------------------------------------------------------------------------
# YAML emitters
# ----------------------------------------------------------------------------------------------------------------
COMMON_HEADER = """Runner ACCOUNT-PATH hand fixture (runner phase 2b: the WP3 v1.3 NEXT_OPEN_EXECUTION account on the
real NYSE calendar).  Independent oracle: written by the fixture author from [G] and specs/ only (no src/).  Fictional
securities, synthetic prices.  Do not edit values by hand: a fixture changes only through a documented re-derivation.
Schema, readings and the UNRESOLVED list: tests/fixtures/hand/runner_account/SCHEMA.md.
Every computed number is {fraction, decimal, decimal_is_exact, derivation}; compare on the exact fraction.
Prices carried from bars.csv are plain decimal strings (inputs, not computed numbers).  Generated by build_fixture.py;
re-derived independently by verify_oracle.py."""


def N(x, derivation) -> dict:
    return num(F(x), derivation)


def price_s(x) -> str:
    if x is None:
        return None
    d = Decimal(x.numerator) / Decimal(x.denominator)
    return format(d.normalize(), "f")


def shares_block(positions: dict, only_nonzero=True):
    out = Flow()
    for a in sorted(positions):
        q = positions[a]["shares"]
        if only_nonzero and q == 0:
            continue
        rec = Flow({"shares": N(q, f"{'q'}[{a}] = {sv(q)}")})
        if "price_used" in positions[a]:
            rec["price_used"] = price_s(positions[a]["price_used"])
            if positions[a].get("stale"):
                rec["stale"] = True
        out[a] = rec
    return out


def ledger_block(ev):
    L = ev["ledger"]
    pnl_parts = [(L["price_pnl_by_asset"][a], a) for a in sorted(L["price_pnl_by_asset"]) if L["price_pnl_by_asset"][a] != 0]
    out = Flow()
    out["equity_change"] = N(L["equity_change"], f"{sv(ev['equity'])} [equity] - {sv(ev['previous_equity'])} [previous_equity] = {sv(L['equity_change'])}")
    out["dividends"] = N(L["dividends"], f"sum of the dividend cash flows of the session = {sv(L['dividends'])}")
    out["costs"] = N(L["costs"], f"the session's execution costs = {sv(L['costs'])}")
    out["borrow"] = N(L["borrow"], f"borrow accrued at this close = {sv(L['borrow'])}")
    out["price_pnl"] = N(L["price_pnl"], (" + ".join(f"{sv(v)} [{a}]" for v, a in pnl_parts) if pnl_parts else "0") + f" = {sv(L['price_pnl'])}")
    out["residual"] = N(L["equity_change"] - (L["dividends"] - L["costs"] - L["borrow"] + L["price_pnl"]),
                        "equity_change - (dividends - costs - borrow + price_pnl) = 0 (C19)")
    if pnl_parts:
        out["price_pnl_by_asset"] = Flow({a: N(v, f"q x price change = {sv(v)}") for v, a in pnl_parts})
    return out


def exec_block(e):
    out = Flow()
    out["execution_kind"] = e["execution_kind"]
    out["decision_date"] = e["decision_date"]
    if e["retry_of_execution_session"]:
        out["retry_of_execution_session"] = e["retry_of_execution_session"]
    out["segment_tag_of_target"] = e["segment_tag_of_target"]
    out["pre_trade"] = Flow({
        "cash": N(e["pre_trade_cash"], f"cash carried into the open = {sv(e['pre_trade_cash'])}"),
        "positions": shares_block({a: {"shares": e["pre_trade_positions"][a]["shares"],
                                       "price_used": e["pre_trade_positions"][a]["valuation_price"],
                                       "stale": e["pre_trade_positions"][a]["stale"]} for a in ASSETS}),
        "equity": N(e["epre"], "cash + the pre-trade market values at the open (or the last valid close if stale) = E_pre"),
    })
    orders = Flow()
    for a in sorted(e["orders"]):
        o = e["orders"][a]
        rec = Flow({"target_weight": sv(o["target_weight"]),
                    "target_notional": N(o["target_notional"], f"{sv(o['target_weight'])} [w] x {sv(e['epre'])} [E_pre] = {sv(o['target_notional'])}")})
        if o["target_shares"] is not None:
            rec["target_shares"] = N(o["target_shares"], f"{sv(o['target_notional'])} [notional] / {price_s(o['fill_price'])} [open] = {sv(o['target_shares'])}")
            rec["intended_shares_delta"] = N(o["intended_shares_delta"], f"{sv(o['target_shares'])} [target] - {sv(e['pre_trade_positions'][a]['shares'])} [pre-trade] = {sv(o['intended_shares_delta'])}")
        else:
            rec["target_shares"] = None
            rec["intended_shares_delta"] = None
        rec["fill_price"] = price_s(o["fill_price"])
        rec["fill_status"] = o["fill_status"]
        rec["reason_code"] = o["reason_code"]
        rec["filled_shares_delta"] = N(o["filled_shares_delta"], f"{sv(o['filled_shares_delta'])} filled shares")
        rec["filled_signed_notional"] = N(o["filled_signed_notional"], f"{sv(o['filled_shares_delta'])} x {price_s(o['fill_price']) or 'null'} = {sv(o['filled_signed_notional'])}")
        orders[a] = rec
    out["orders"] = orders
    out["traded_notional"] = N(e["traded_notional"], "sum of |filled signed notional| = " + sv(e["traded_notional"]))
    out["costs"] = N(e["costs"], f"{sv(e['costs'] / e['traded_notional']) if e['traded_notional'] else '0'} [cost rate] x {sv(e['traded_notional'])} [traded notional] = {sv(e['costs'])}")
    out["post_trade"] = Flow({
        "cash": N(e["post_trade_cash"], f"cash after the fills and the costs = {sv(e['post_trade_cash'])}"),
        "positions": shares_block({a: {"shares": e["post_trade_positions"][a]["shares"]} for a in ASSETS}),
        "equity": N(e["post_trade_equity"], "cash + the post-trade market values at the open = E_pre - costs"),
    })
    out["target_exposure_check"] = Flow({
        "tag": e["segment_tag_of_target"],
        "required_gross": 1 if e["segment_tag_of_target"] == PORTFOLIO_LABEL else None,
        "required_net": 0,
        "target_gross": N(e["target_gross"], f"sum of |weights| = {sv(e['target_gross'])}"),
        "target_net": N(e["target_net"], f"sum of weights = {sv(e['target_net'])}"),
    })
    if e["segment_tag_of_target"] == "FLAT_UNAVAILABLE":
        out["flat_exit"] = Flow({"complete": not e["blocked_assets"], "blocked_assets": e["blocked_assets"],
                                 "retry_at_next_session_open": bool(e["blocked_assets"])})
    return out


def emit_00():
    data = Flow()
    data["schema_version"] = 1
    data["fixture"] = "runner_account/00_inputs"
    data["purpose"] = ("Inputs of the runner account-path world: synthetic securities, real NYSE sessions, a momentum "
                       "diagnostic universe and the D69/C26 continuous account (D49 cost scenarios, D63/D69 flat "
                       "(unavailable) period, D71 boundary attribution, D72 unfilled flat exit, D76 terminal variants).")
    data["guide_refs"] = ["G p.7", "G p.8", "G p.9", "G p.10", "G p.12", "G p.33"]
    data["conventions_used"] = ["specs/wp3_conventions.md C01-C28 (v1.3, P25-P31)", "specs/wp9_conventions.md M01-M12 (P1, P3-P7, P9)",
                                "specs/wp10_conventions.md L01-L11 (account path consumes the same legs)", "specs/wp8_conventions.md W01-W15 (screens)",
                                "D18-D22, D31-D33, D41-D45, D49, D51, D52, D55, D56, D63, D68, D69, D71-D74, D76-D78",
                                "specs/wp3_design.md 11.4 (retry state machine, U23/U26 error codes)", "specs/d79_conventions.md (inert here)"]
    data["calibration_values_used"] = {
        "cost_bp_per_side_1x": 10, "cost_scenario_multipliers": [1, 2, 3],
        "borrow_rate_per_year": "0.0025", "borrow_rate_per_session": "0.0025/252", "rebate": "none",
        "min_total_names": MIN_TOTAL, "min_names_per_leg": MIN_LEG, "leg_rule": "floor(0.2 * N)",
        "price_minimum_usd": "5", "band_half_width": "0.005", "dollar_volume_minimum_usd": 1000000,
        "dollar_volume_window_sessions": 60, "dollar_volume_required_usable_sessions": 60,
        "recovery_fractions": ["1.0", "0.7", "0.0"], "portfolio_label": PORTFOLIO_LABEL, "starting_cash": "1000000",
        "source": "specs/calibration_spec.yaml (FROZEN, D66) and D49; the fixture restates them for convenience only"}
    cal = Flow()
    hol = sorted({h for h in HOLIDAYS if START <= h <= END})
    cal["rule"] = "weekdays minus the published NYSE full-day closures; regenerated from the list below by verify_oracle.py"
    cal["first_session"] = SESSIONS[0]
    cal["last_session"] = SESSIONS[-1]
    cal["session_count"] = len(SESSIONS)
    cal["closures_in_range"] = hol
    cal["month_index_rule"] = "k = 1 for 2023-02 ... k = 17 for 2024-06; x_k = P0 + s*k"
    cal["month_end_sessions"] = Flow({m: MONTH_ENDS[m] for m in sorted(MONTH_ENDS)})
    dec = []
    for i, d in enumerate(DECISION_DATES):
        x = FORMATIONS[d]
        dec.append(Flow({
            "id": DECISION_IDS[i], "decision_date": d, "formation_month": month_of(d),
            "holding_month": month_of(next_session(d)), "next_session": EXEC_OF_DECISION[d],
            "momentum_required_month_ends": f"{required_months(month_of(d))[0]}..{required_months(month_of(d))[-1]} (12 month-ends)",
            "momentum_return_months": "the eleven months t-12..t-2", "skipped_month": month_of(d),
            "segment_tag": TARGETS[d]["segment"], "rebalance_available": x["available"],
        }))
    cal["decision_dates"] = dec
    data["calendar"] = cal
    data["bars_file"] = Flow({
        "path": "bars.csv",
        "columns": ["id", "session", "open", "close", "volume", "dividend"],
        "rules": ["one row per security and session on which the security has a row; a session without a row is absent",
                  "open/close: the SPLIT-ADJUSTED price in dollars with two decimals (a decimal STRING; load with Fraction/Decimal, never float)",
                  "a zero-OHLC row has open = close = 0.00 and the stated volume: a MISSING quote, never a price",
                  "volume: integer shares on the adjusted basis",
                  "dividend: cash dividend per share in dollars, split-adjusted, on the ex-date session; empty = no event"],
        "row_count": len(bars_rows()),
    })
    data["families"] = {
        "OSC": "close(s) = x_k + b_j/100 dollars with k = the calendar-month index of s, x_k = P0 + s*k (integer dollars) and b_j = (me(k) - j) mod 2 (me(k) = the session index of the last session of the month, j that of s); the month-end close is exactly x_k. open(s) = close(s) - d/100 dollars (the per-security intraday offset d in cents).",
        "volume_alt": "volume(j) = even_j if j is even else odd_j; consecutive rows differ, so no 60-row window has a common divisor above 1 (no false split signature)",
        "volume_split": "pre-split rows take (pre_even, pre_odd) (both even, gcd 2), rows from the effective date take (post_even, post_odd) (odd, gcd 1): the documented D41 signature",
        "overrides": "an explicit close on the listed session replaces the family value (the open stays close - d/100)",
        "zero_ohlc_row": "open = close = 0.00 and the stated volume (a missing quote): volume 0 -> reason no_trade, volume > 0 -> reason unknown",
        "absent_row": "no row for that session (an interior absent row); a session after last_row has no row",
    }
    secs = []
    for sp in sorted(SPECS, key=lambda z: z.id):
        rec = Flow({"id": sp.id, "role": sp.role, "family": {"kind": "OSC", "P0": sp.P0, "s": sp.s}, "open_offset_cents": sp.d,
                    "volume": ({"kind": "split", "pre_even": sp.split_vol[0], "pre_odd": sp.split_vol[1],
                                "post_even": sp.split_vol[2], "post_odd": sp.split_vol[3]} if sp.split_vol else
                               {"kind": "alt", "even_j": sp.vol_lo, "odd_j": sp.vol_hi}),
                    "first_row": sp.first_row, "last_row": sp.last_row,
                    "close_overrides": Flow({k: v for k, v in sorted(sp.overrides.items())}),
                    "zero_ohlc_rows": Flow({k: v for k, v in sorted(sp.zero_ohlc.items())}),
                    "absent_rows": sp.absent, "dividends": Flow({k: v for k, v in sorted(sp.dividends.items())}),
                    "note": sp.note})
        if sp.split:
            rec["split"] = {"effective_date": sp.split[0], "ratio": sv(sp.split[1]), "accepted": True, "direction": "forward_split"}
        secs.append(rec)
    data["securities"] = secs
    data["split_events_accepted"] = FlowList([Flow({"asset": sid, "effective_date": eff, "ratio": sv(r)}) for sid, eff, r in SPLITS])
    data["raw_close_rule"] = ("The account ledger uses contemporaneous RAW prices (WP3 C02): raw = the split-adjusted bar "
                              "times the cumulative factor of accepted splits effective STRICTLY after the session (D41/D45). "
                              "A split multiplies the share count by its ratio at the start of its effective session (C09) so "
                              "that equity is unchanged.")
    data["terminal_events"] = FlowList([Flow({"asset": TERMINAL_ASSET, "last_row": TERMINAL_LAST_ROW, "effective_date": TERMINAL_EFFECTIVE,
                                              "resolution": "RESOLVED (the runner supplies the event, D76)",
                                              "proceeds_rule": "proceeds per share = recovery_fraction x the last valid raw close",
                                              "recovery_fractions": ["1.0", "0.7", "0.0"],
                                              "reported": "three account variants side by side, no headline selects one (D55, D76)"})])
    data["flat_exit_input"] = {"asset": "STL1", "no_usable_quote_at": EXEC_OF_DECISION["2024-04-30"],
                               "retry_at": next_session(EXEC_OF_DECISION["2024-04-30"]),
                               "rule": "D72: the position is carried stale inside the flat period, the flat period is marked not_fully_flat with the residual exposure, the exit is retried at the next session open"}
    data["account_sessions_first"] = ACCOUNT_FIRST
    data["cost_scenarios"] = FlowList([Flow({"multiplier": m, "cost_bp_per_side": 10 * m, "cost_rate": sv(COST_BP_1X * m),
                                             "borrow_rate_per_session": sv(BORROW_PER_SESSION), "label": "cost scenario"}) for m in COST_MULTIPLIERS] +
                                      [Flow({"multiplier": 0, "cost_bp_per_side": 0, "cost_rate": "0", "borrow_rate_per_session": "0",
                                             "label": "gross_reference_zero_costs (fixture counterfactual, NOT a D49 scenario and NOT the academic path)"})])
    data["d79_note"] = ("Every consecutive usable close ratio of every security is strictly between 1/10 and 10, so the D79 "
                        "rule is INERT in this world (asserted by build_fixture.py and verify_oracle.py); D79 behaviour is "
                        "fixtured in tests/fixtures/hand/d79/ and is not repeated here.")
    data["exclusion_tables"] = Flow({
        "per_decision": FlowList([Flow({"id": DECISION_IDS[i], "decision_date": d, "in_universe_U": len(FORMATIONS[d]["in_u"]),
                                        "pre_exclusions": Flow({sid: fl for sid, fl in FORMATIONS[d]["pre_exclusions"]}),
                                        "signal_exclusions": Flow({sid: {"reason_code": m["reason_code"], "month": m["month"],
                                                                         "detail": m["detail"]} for sid, m in FORMATIONS[d]["signal_exclusions"]}),
                                        "N": FORMATIONS[d]["n"], "k": FORMATIONS[d]["k"],
                                        "fraction_excluded": sv(F(len(FORMATIONS[d]["in_u"]) - FORMATIONS[d]["n"], len(FORMATIONS[d]["in_u"]))),
                                        "rebalance": ({"status": "available", "leg_size": FORMATIONS[d]["k"]} if FORMATIONS[d]["available"] else
                                                      {"status": "unavailable", "reason_code": "unknown",
                                                       "details": (["BELOW_MIN_LEG_NAMES"] if FORMATIONS[d]["k"] < MIN_LEG else []) +
                                                                  (["BELOW_MIN_TOTAL_NAMES"] if FORMATIONS[d]["n"] < MIN_TOTAL else []),
                                                       "no_legs": True})}) for i, d in enumerate(DECISION_DATES)]),
        "reason_vocabulary": ["price_below_min", "price_band_straddles_5usd", "dollar_volume_window_incomplete",
                              "dollar_volume_below_min", "MISSING_RETURN_IN_WINDOW", "pre_listing", "no_trade", "terminated", "unknown"],
    })
    data["design_note"] = ("101 securities: the [G p.9] minimum of 100 names total and 20 per leg is what makes a rebalance "
                           "available, so an available month needs at least 100 eligible names and the middle month needs "
                           "fewer: 101 eligible at D1/D2, 99 at D3 (two D3-only price-band straddles), 100 at D4 (one dollar-"
                           "volume window made incomplete by the D72 missing quote).  See SCHEMA.md section 2.")
    write_yaml("00_inputs.yaml", COMMON_HEADER, data)
    return data


def emit_01():
    data = Flow()
    data["schema_version"] = 1
    data["fixture"] = "runner_account/01_targets"
    data["guide_refs"] = ["G p.8", "G p.9", "G p.10"]
    data["conventions_used"] = ["WP9 M01-M09 (P1, P3-P9)", "D31-D33, D41, D45, D53, D54, D56", "D63, D69 (segment tags)"]
    data["note"] = ("The momentum diagnostic portfolio of each decision date: the exact signal of every leg name, the "
                    "ranking positions, the legs, the target weights and the D69 segment tag.  The account path of "
                    "02_accounts.yaml consumes these targets.  The signals are the eleven-return product (M03); the "
                    "identity TR_(t-2)/TR_(t-13) - 1 is checked on every name.")
    ds = []
    for i, d in enumerate(DECISION_DATES):
        x = FORMATIONS[d]
        rec = Flow({"id": DECISION_IDS[i], "decision_date": d, "formation_month": month_of(d),
                    "holding_month": month_of(next_session(d)), "execution_session": EXEC_OF_DECISION[d],
                    "segment_tag": TARGETS[d]["segment"], "universe_count_U": len(x["in_u"]), "eligible_count_N": x["n"],
                    "leg_size_k": x["k"], "available": x["available"]})
        if x["available"]:
            rows = []
            for sid in x["order"]:
                pos = x["order"].index(sid) + 1
                leg = "winner" if sid in x["winners"] else ("loser" if sid in x["losers"] else "middle")
                rows.append(Flow({"id": sid, "position": pos, "leg": leg,
                                  "signal": N(x["signals"][sid], momentum_deriv(sid, d))}))
            rec["ranking"] = FlowList(rows)
            rec["winners"] = x["winners"]
            rec["losers"] = x["losers"]
            rec["weights"] = Flow({sid: N(TARGETS[d]["weights"][sid],
                                         f"1/(2k) with k = {x['k']} (FUNDED_RESEARCH_PORTFOLIO, M08): each winner +1/(2k) = {'+' if TARGETS[d]['weights'][sid] > 0 else '-'}1/{2 * x['k']}")
                                   for sid in sorted(TARGETS[d]["weights"])})
        else:
            rec["ranking"] = None
            rec["winners"] = []
            rec["losers"] = []
            rec["weights"] = Flow({sid: "0" for sid in sorted(TARGETS[d]["weights"])})
            rec["unavailable"] = Flow({"reason_code": "unknown",
                                       "details": (["BELOW_MIN_LEG_NAMES"] if x["k"] < MIN_LEG else []) + (["BELOW_MIN_TOTAL_NAMES"] if x["n"] < MIN_TOTAL else []),
                                       "note": "N < 100 and k < 20; no legs, no weights, no targets (P7); the account exits to cash at the next open (D63)"})
        rec["pre_exclusions"] = Flow({sid: Flow({"failing_reasons": fl, "primary_reason": fl[0]}) for sid, fl in x["pre_exclusions"]})
        rec["signal_exclusions"] = Flow({sid: Flow({"reason_code": m["reason_code"], "detail": m["detail"], "month": m["month"]})
                                         for sid, m in x["signal_exclusions"]})
        rec["fraction_excluded"] = N(F(len(x["in_u"]) - x["n"], len(x["in_u"])),
                                     f"(U - N)/U = ({len(x['in_u'])} - {x['n']})/{len(x['in_u'])}")
        ds.append(rec)
    data["decisions"] = ds
    write_yaml("01_targets.yaml", COMMON_HEADER, data)


def momentum_deriv(sid, d):
    months = required_months(month_of(d))
    sp = BYID[sid]
    v = []
    for mb in months:
        c, div = month_end_obs(sid, mb)
        v.append(f"{mb}: {sv(c)}{(' + ' + sv(div) + ' dividend') if div else ''}")
    return "split-adjusted month-end closes (" + "; ".join(v) + f") -> the eleven monthly returns -> S = {sv(FORMATIONS[d]['signals'][sid])}"

def seg_series_block(obs, r):
    if obs is None:
        return None, "pre_first_execution"
    out = FlowList()
    for o in obs["observations"]:
        sid = o["segment_id"]
        tags = SEG_TAG.get(sid) if sid else None
        labels = None
        if sid is not None:
            labels = [sp["labels"] for sp in r["segments"] if sp["segment_id"] == sid][0]
        rec = Flow({"segment_id": sid, "tag": tags, "labels": labels, "leg": o["leg"]})
        if o["leg"] == "unowned_pre_open_leg":
            rec["labels"] = []
        rec["start_equity"] = N(o["start_equity"], f"start equity of the leg = {sv(o['start_equity'])}")
        rec["end_equity"] = N(o["end_equity"], f"end equity of the leg = {sv(o['end_equity'])}")
        rec["return"] = N(o["return"], f"{sv(o['end_equity'])} / {sv(o['start_equity'])} - 1 = {sv(o['return'])}")
        if sid is not None:
            start_seg = r["epre_of_session"][SEG_OPEN[sid]]
            rec["cumulative_return_in_segment"] = N(o["end_equity"] / start_seg - 1,
                                                    f"{sv(o['end_equity'])} / {sv(start_seg)} [segment start E_pre] - 1")
        rec["costs_charged_at_open"] = N(o["costs_charged_at_open"], f"the execution costs charged to this leg = {sv(o['costs_charged_at_open'])}")
        rec["borrow_accrued_at_close"] = N(o["borrow_accrued_at_close"], f"the close's borrow charged to this leg = {sv(o['borrow_accrued_at_close'])}")
        out.append(rec)
    return Flow({"observations": out}), None


def emit_02():
    r = RUN_1X
    data = Flow()
    data["schema_version"] = 1
    data["fixture"] = "runner_account/02_accounts"
    data["guide_refs"] = ["G p.7", "G p.8", "G p.9", "G p.12"]
    data["conventions_used"] = ["C01-C28", "P25-P31", "D49", "D51", "D52", "D55", "D63", "D68", "D69", "D71", "D72", "D74", "D76", "D77"]
    data["path"] = "NEXT_OPEN_EXECUTION"
    data["note"] = ("ONE continuous account (D69) over the listed sessions: every session carries its closes and, when a "
                    "target executes there, the embedded execution record.  Segment tags change only validation and "
                    "reporting (C26).  Costs are the D49 1x scenario (10 bp per side), borrow 0.0025/252 per listed session "
                    "on the actual short notional at the close.  The end-of-sample liquidation is NOT part of this series "
                    "(D52: reported separately; see 06_boundary_attribution.yaml).")
    acc = Flow()
    acc["starting_cash"] = N(STARTING_CASH, "the declared starting cash = 1000000")
    acc["cost_scenario"] = Flow({"label": "cost scenario", "multiplier": 1, "cost_rate": sv(COST_BP_1X),
                                 "borrow_rate_per_session": sv(BORROW_PER_SESSION), "borrow_rate_per_year": "0.0025",
                                 "rebate": "none", "borrow_data_provenance": None})
    acc["labels"] = r["labels"]
    acc["session_list"] = [e["session"] for e in r["events"] if e["type"] == "close"]
    acc["sessions_count"] = len([e for e in r["events"] if e["type"] == "close"])
    acc["segment_plan"] = FlowList([Flow({"segment_id": sp["segment_id"], "tag": sp["tag"], "decisions": sp["decisions"],
                                          "opened_at_session_open": sp["opened_at_open_of_session"]}) for sp in SEG_PLAN])
    acc["unowned_pre_open_leg_note"] = ("the prior_close_to_open leg of the first execution belongs to no segment "
                                        "(D73 U19): cash only, return exactly 0")
    evs = []
    obs_iter = iter(r["observations"])
    for ev in r["events"]:
        rec = Flow()
        rec["seq"] = ev["seq"]
        if ev["type"] == "initial":
            rec["type"] = "initial"
            rec["cash"] = N(ev["cash"], "the declared starting cash = 1000000")
            rec["equity"] = N(ev["equity"], "cash + no positions = 1000000")
            rec["positions"] = Flow()
            evs.append(rec)
            continue
        rec["type"] = "close"
        rec["session"] = ev["session"]
        rec["segment_id"] = ev["segment_id"]
        rec["corporate_actions"] = FlowList([corp_block(c) for c in ev["corporate_actions"]])
        if ev["terminal_event"]:
            rec["terminal_event"] = terminal_block(ev["terminal_event"])
        if ev["execution"]:
            rec["execution"] = exec_block(ev["execution"])
        obs = next(obs_iter)
        ss, reason = seg_series_block(obs, r)
        rec["segment_series"] = ss
        if reason:
            rec["segment_series_reason"] = reason
        rec["cash"] = N(ev["cash"], f"cash after the close's borrow accrual = {sv(ev['cash'])}")
        rec["net_market_value"] = N(ev["net_market_value"], "sum over positions of shares x price_used = " + sv(ev["net_market_value"]))
        rec["gross_market_value"] = N(ev["gross_market_value"], "sum over positions of |shares x price_used| = " + sv(ev["gross_market_value"]))
        rec["equity"] = N(ev["equity"], f"{sv(ev['cash'])} [cash] + {sv(ev['net_market_value'])} [net MV] = {sv(ev['equity'])}")
        rec["short_notional"] = N(ev["short_notional"], "sum over short positions of |shares| x price_used = " + sv(ev["short_notional"]))
        rec["borrow_accrued"] = N(ev["borrow_accrued"], f"{sv(BORROW_PER_SESSION)} [rate per session] x {sv(ev['short_notional'])} [short notional] = {sv(ev['borrow_accrued'])}")
        rec["previous_equity"] = N(ev["previous_equity"], f"the previous close's equity = {sv(ev['previous_equity'])}")
        rec["period_return"] = N(ev["period_return"], f"{sv(ev['equity'])} / {sv(ev['previous_equity'])} - 1 = {sv(ev['period_return'])}")
        rec["positions"] = shares_block(ev["positions"])
        rec["ledger_identity"] = ledger_block(ev)
        evs.append(rec)
    acc["events"] = evs
    segs = []
    for sp in r["segments"]:
        segs.append(Flow({"segment_id": sp["segment_id"], "tag": sp["tag"], "labels": sp["labels"],
                          "opened_by_decision_date": sp["decisions"][0], "opened_at_session_open": sp["opened_at_session_open"],
                          "closed_at_open_of_session": sp["closed_at_open_of_session"],
                          "close_sessions": sp["close_sessions"], "start_equity": N(sp["start_equity"], "E_pre of the opening execution"),
                          "end_equity": N(sp["end_equity"], "E_pre of the next segment's opening execution (the last segment: the final close)"),
                          "return": N(sp["return"], f"{sv(sp['end_equity'])} / {sv(sp['start_equity'])} - 1"),
                          "costs_total": N(sp["costs_total"], "sum of the execution costs of this segment's targets"),
                          "borrow_total": N(sp["borrow_total"], "sum of the borrow of this segment's close sessions"),
                          "short_held_at_a_close": sp["short_held_at_a_close"],
                          **({"short_held_at_a_close_session": sp["short_held_at_a_close_session"]} if sp["short_held_at_a_close"] else {}),
                          **({"not_fully_flat": True, "residual_exposure_closes": [EXEC_OF_DECISION["2024-04-30"]]} if sp["tag"] == "FLAT_UNAVAILABLE" else {})}))
    acc["segments"] = segs
    acc["account_continuity"] = Flow({"first_start_equity": N(r["continuity"]["first_start"], "E_pre of the first execution"),
                                      "final_equity": N(r["continuity"]["final_equity"], "the last close's equity"),
                                      "return_from_equities": N(r["continuity"]["return_from_equities"], "final / first start - 1"),
                                      "return_from_chain": N(r["continuity"]["return_from_chain"], "prod(1 + segment return) - 1 (C27 rule 3)"),
                                      "agrees": r["continuity"]["return_from_equities"] == r["continuity"]["return_from_chain"]})
    data["account"] = acc
    write_yaml("02_accounts.yaml", COMMON_HEADER, data)


def corp_block(c):
    if c["kind"] == "split":
        return Flow({"kind": "split", "asset": c["asset"], "ratio": sv(c["ratio"]),
                     "shares_before": N(c["shares_before"], "the share count at the previous close"),
                     "shares_after": N(c["shares_after"], f"{sv(c['shares_before'])} x {sv(c['ratio'])} = {sv(c['shares_after'])}"),
                     "valuation_reference_after": N(c["valuation_reference_after"], "the reference price divided by the ratio (C09): q x V is unchanged"),
                     "equity_effect": N(F(0), "a split changes the share count, not equity (C09)")})
    if c["kind"] == "dividend":
        return Flow({"kind": "dividend", "asset": c["asset"], "ex_date": c["ex_date"],
                     "amount_per_share": N(c["amount_per_share"], "the declared dividend per share"),
                     "entitled_shares_previous_close": N(c["entitled_shares_previous_close"], "the shares held at the previous close (C07)"),
                     "cash_flow": N(c["cash_flow"], f"{sv(c['entitled_shares_previous_close'])} x {sv(c['amount_per_share'])} = {sv(c['cash_flow'])} (credited to cash at the session start)")})
    return Flow({"kind": "terminal", "asset": c["asset"], "effective_date": c["effective_date"],
                 "recovery_fraction": sv(c["recovery_fraction"]),
                 "shares_closed": N(c["shares_closed"], "the shares held at the previous close"),
                 "proceeds_per_share": N(c["proceeds_per_share"], "recovery fraction x the last valid raw close"),
                 "cash_flow": N(c["cash_flow"], f"{sv(c['shares_closed'])} x {sv(c['proceeds_per_share'])} = {sv(c['cash_flow'])} (credited at the session start, no cost)")})


def terminal_block(t):
    return Flow({"asset": t["asset"], "effective_date": t["effective_date"], "resolution": t["resolution"],
                 "recovery_fraction": sv(t["recovery_fraction"]),
                 "last_valid_session": t["last_valid_session"],
                 "last_valid_close": N(t["last_valid_close"], "the raw close of the last usable quote"),
                 "shares_closed": N(t["shares_closed"], "the shares held at the previous close"),
                 "proceeds_per_share": N(t["proceeds_per_share"], f"{sv(t['recovery_fraction'])} x {sv(t['last_valid_close'])} = {sv(t['proceeds_per_share'])}"),
                 "cash_flow": N(t["cash_flow"], f"{sv(t['shares_closed'])} x {sv(t['proceeds_per_share'])} = {sv(t['cash_flow'])}")})


def emit_03():
    r = RUN_1X
    flat_exec = EXEC_OF_DECISION["2024-04-30"]
    retry = next_session(flat_exec)
    data = Flow()
    data["schema_version"] = 1
    data["fixture"] = "runner_account/03_flat_periods"
    data["guide_refs"] = ["G p.7", "G p.8", "G p.9", "G p.12"]
    data["conventions_used"] = ["C10", "C13", "C17", "C26", "C27 rule 7", "C28", "D63", "D68", "D69", "D72", "D73", "D74", "D77"]
    data["note"] = ("The D63/D69 flat (unavailable) period of the D3 rebalance (N = 98 < 100) and the D72 unfilled flat "
                    "exit: the flat target executes at the 2024-05-01 open, STL1 has no usable quote there, its exit order is "
                    "blocked, the position is carried stale inside the flat period, the flat period is marked not_fully_flat "
                    "with the residual exposure, and the exit is retried at the 2024-05-02 open.  A flat period is never "
                    "relabelled (D69).")
    dec = Flow({"decision_date": "2024-04-30", "rebalance_status": "unavailable", "reason_code": "unknown",
                "details": ["BELOW_MIN_LEG_NAMES", "BELOW_MIN_TOTAL_NAMES"],
                "eligible_count_N": FORMATIONS["2024-04-30"]["n"], "leg_size_k": FORMATIONS["2024-04-30"]["k"],
                "segment_tag": "FLAT_UNAVAILABLE",
                "execution_session": flat_exec, "flat_period_end_open_of_session": EXEC_OF_DECISION["2024-05-31"],
                "flat_period_closes": seg_closes(2), "weights": Flow({a: "0" for a in ASSETS})})
    data["flat_decision"] = dec
    blocks = []
    for ev in r["events"]:
        if ev["type"] != "close":
            continue
        if ev["session"] == flat_exec:
            e = ev["execution"]
            blocks.append(Flow({"session": ev["session"], "role": "flat_exit_execution",
                                "execution_kind": e["execution_kind"], "decision_date": e["decision_date"],
                                "pre_trade_equity": N(e["epre"], "E_pre at the 2024-05-01 open"),
                                "orders_count": len(e["orders"]),
                                "traded_notional": N(e["traded_notional"], "sum of |filled notional| (the blocked order fills nothing)"),
                                "costs": N(e["costs"], f"{sv(COST_BP_1X)} x {sv(e['traded_notional'])} = {sv(e['costs'])}"),
                                "blocked_assets": e["blocked_assets"],
                                "blocked_order": Flow({a: Flow({"fill_status": e["orders"][a]["fill_status"],
                                                                "reason_code": e["orders"][a]["reason_code"],
                                                                "filled_shares_delta": N(F(0), "a blocked order fills nothing (C13)"),
                                                                "shares_unchanged": N(e["pre_trade_positions"][a]["shares"], "the shares do not change (C13)")}) for a in e["blocked_assets"]}),
                                "flat_exit": Flow({"complete": False, "blocked_assets": e["blocked_assets"], "retry_at_next_session_open": True}),
                                "post_trade_cash": N(e["post_trade_cash"], "cash after the filled exits and the costs")}))
            core = ev
        if ev["session"] == retry:
            e = ev["execution"]
            blocks.append(Flow({"session": ev["session"], "role": "retry",
                                "execution_kind": e["execution_kind"], "retry_of_execution_session": e["retry_of_execution_session"],
                                "decision_date": e["decision_date"], "decision_info_cutoff": "close of 2024-04-30 (no new information)",
                                "pre_trade_equity": N(e["epre"], "E_pre at the 2024-05-02 open"),
                                "orders_count": len(e["orders"]), "orders_detail": Flow({a: Flow({"fill_status": e["orders"][a]["fill_status"], "fill_price": price_s(e["orders"][a]["fill_price"])}) for a in sorted(e["orders"])}),
                                "traded_notional": N(e["traded_notional"], "the retry closes the carried position"),
                                "costs": N(e["costs"], f"{sv(COST_BP_1X)} x {sv(e['traded_notional'])} = {sv(e['costs'])}"),
                                "flat_exit": Flow({"complete": True, "blocked_assets": [], "retry_at_next_session_open": False}),
                                "post_trade_cash": N(e["post_trade_cash"], "cash after the retry's fill and costs")}))
    not_flat = [ev for ev in r["events"] if ev["type"] == "close" and ev["session"] == flat_exec][0]
    res = not_flat["positions"]["STL1"]
    eq = not_flat["equity"]
    data["flat_period_status"] = Flow({
        "session": flat_exec, "not_fully_flat": True,
        "residual_exposure": Flow({
            "positions": Flow({"STL1": Flow({"shares": N(res["shares"], "the carried shares (unchanged by the blocked order)"),
                                             "price_used": N(res["price_used"], "the last valid raw close (stale carry, C10)"),
                                             "stale": True,
                                             "market_value": N(res["market_value"], f"{sv(res['shares'])} x {sv(res['price_used'])} = {sv(res['market_value'])}")})}),
            "gross": N(abs(res["market_value"]), "|market value| of the residual position"),
            "net": N(res["market_value"], "the signed market value of the residual position"),
            "gross_over_equity": N(abs(res["market_value"]) / eq, f"{sv(abs(res['market_value']))} / {sv(eq)} [close equity]"),
            "net_over_equity": N(res["market_value"] / eq, f"{sv(res['market_value'])} / {sv(eq)} [close equity]"),
        }),
        "stale_missing_reason": "no_trade",
        "stale_last_valid_session": "2024-04-30",
        "borrow_on_the_stale_short": N(not_flat["borrow_accrued"], f"{sv(BORROW_PER_SESSION)} x {sv(not_flat['short_notional'])} [stale short notional] = {sv(not_flat['borrow_accrued'])}"),
        "flat_close_return": N(not_flat["period_return"], "the flat segment's open_to_close leg: -costs / E_pre (a genuine number, not a missing value)"),
    })
    data["flat_period_events"] = FlowList(blocks)
    flat_seg = [sp for sp in r["segments"] if sp["tag"] == "FLAT_UNAVAILABLE"][0]
    data["flat_segment_record"] = Flow({"segment_id": flat_seg["segment_id"], "tag": flat_seg["tag"], "labels": flat_seg["labels"],
                                        "not_fully_flat": True, "residual_exposure_closes": [flat_exec],
                                        "start_equity": N(flat_seg["start_equity"], "E_pre at the flat exit open"),
                                        "end_equity": N(flat_seg["end_equity"], "E_pre at the re-entry open"),
                                        "return": N(flat_seg["return"], "end / start - 1"),
                                        "costs_total": N(flat_seg["costs_total"], "the exit costs plus the retry's costs (both belong to the flat segment, D71)"),
                                        "borrow_total": N(flat_seg["borrow_total"], "the borrow of the stale short at the 2024-05-01 close"),
                                        "short_held_at_a_close": flat_seg["short_held_at_a_close"],
                                        "labels_note": "a stale short is held at a flat close and no provenance is declared: the segment carries cost_scenario by the unchanged C17 rule, never a portfolio label"})
    data["d77_key_group"] = Flow({"emitted": True,
                                  "reason": "the run contains at least one flat-exit retry (D77/B30): execution_kind, flat_exit, flat_period_status, not_fully_flat, residual_exposure_closes",
                                  "keys": ["execution_kind", "flat_exit", "flat_period_status", "not_fully_flat", "residual_exposure_closes"]})
    data["raise_case_u26_a"] = raise_case_u26_a()
    write_yaml("03_flat_periods.yaml", COMMON_HEADER, data)


def raise_case_u26_a():
    """A tiny separate case asserting exactly one D74 situation raises: (a) a new decision whose execution open coincides
    with a pending flat-exit retry.  The error name is the one fixed by specs/wp3_design.md 11.4/11.6."""
    return Flow({
        "case": "U26_NEW_DECISION_AT_PENDING_RETRY (D74 a)",
        "why": ("the main world keeps every D74/U26 situation out of the account: no decision executes at the retry "
                "session (2024-05-02), STL1 quotes again there, no fill_overrides entry exists and no position stays "
                "stale to the end of the sample"),
        "expected_error_code": "U26_NEW_DECISION_AT_PENDING_RETRY",
        "source": "specs/wp3_design.md 11.4 and 11.6 (the code fixed there; D74 fixes the behaviour: raise, never resolve silently)",
        "assertion": "the engine raises U26_NEW_DECISION_AT_PENDING_RETRY and produces no event",
        "case_inputs": Flow({
            "segments": ["FUNDED_RESEARCH_PORTFOLIO (2024-01-31)", "FLAT_UNAVAILABLE (2024-02-01)", "FUNDED_RESEARCH_PORTFOLIO (2024-02-02)"],
            "sessions": ["2024-01-31", "2024-02-01", "2024-02-02", "2024-02-05"],
            "assets": ["SEC_A (a usable quote everywhere)", "SEC_B (no usable quote on 2024-02-01 and 2024-02-02)"],
            "story": ("the flat target decided 2024-02-01 executes at the 2024-02-02 open; the SEC_B order is blocked, so a "
                      "retry is pending at the 2024-02-05 open; the decision of 2024-02-02 also executes at the 2024-02-05 "
                      "open, i.e. a NEW decision whose execution open coincides with the pending retry"),
            "weights": {"2024-01-31": {"SEC_A": "1/2", "SEC_B": "-1/2"}, "2024-02-01": {"SEC_A": "0", "SEC_B": "0"},
                        "2024-02-02": {"SEC_A": "1/2", "SEC_B": "-1/2"}},
            "quotes": {"2024-01-31": {"SEC_A": "100", "SEC_B": "50"}, "2024-02-01": {"SEC_A": "100", "SEC_B": "50"},
                       "2024-02-02": {"SEC_A": "110", "SEC_B": None}, "2024-02-05": {"SEC_A": "120", "SEC_B": "45"}},
        }),
        "note": ("this case is NOT part of the account series of this world; it is stated as an explicit raise-assertion "
                 "because spec law requires the engine to raise rather than choose (D74, specs/wp3_design.md 11.4)"),
    })


def emit_04():
    data = Flow()
    data["schema_version"] = 1
    data["fixture"] = "runner_account/04_terminal_variants"
    data["guide_refs"] = ["G p.7", "G p.8", "G p.9"]
    data["conventions_used"] = ["C11", "C19", "C27", "D55", "D68", "D76", "D77"]
    data["note"] = ("The D76 terminal-event variants: the runner supplies the RESOLVED event with proceeds = fraction x the "
                    "last valid close and runs one account per recovery fraction (1.0, 0.7, 0.0).  The three series are "
                    "reported side by side; NO HEADLINE SELECTS ONE (D55).  The account path through the close of "
                    "2024-06-12 is identical in the three variants (the event has not happened yet) and is published once "
                    "in 02_accounts.yaml; the divergent tails are below.")
    runs = {rho: run_account(1, rho) for rho in RECOVERY_FRACTIONS}
    base = runs[F(1)]
    event_ev = [ev for ev in base["events"] if ev["type"] == "close" and ev["session"] == TERMINAL_EFFECTIVE][0]
    data["terminal_event"] = Flow({"asset": TERMINAL_ASSET, "effective_date": TERMINAL_EFFECTIVE,
                                   "last_valid_session": event_ev["terminal_event"]["last_valid_session"],
                                   "last_valid_close": N(event_ev["terminal_event"]["last_valid_close"], "the raw close of 2024-06-12"),
                                   "shares_closed": N(event_ev["terminal_event"]["shares_closed"], "the shares held at the previous close (a funded short leg: -1/(2k) of E_pre at the re-entry, compounded)"),
                                   "c27_leg": "open_to_close of segment 3 (the event precedes the open, so its cash flow lands in the session's close observation)",
                                   "affected_weights": Flow({"economic_factor_spread": "-1/20", "funded_research_portfolio": "-1/40",
                                                             "note": "the portfolio weight of the affected name at the D4 target (a loser leg member)"})})
    tails = []
    for rho in RECOVERY_FRACTIONS:
        r = runs[rho]
        ev0 = [ev for ev in r["events"] if ev["type"] == "close" and ev["session"] == TERMINAL_EFFECTIVE][0]
        rows = []
        for ev in r["events"]:
            if ev["type"] != "close" or ev["session"] < TERMINAL_EFFECTIVE:
                continue
            rows.append(Flow({"session": ev["session"],
                              "cash": N(ev["cash"], "cash after the close's borrow accrual (no execution happens after the event)"),
                              "net_market_value": N(ev["net_market_value"], "sum of shares x price_used"),
                              "equity": N(ev["equity"], f"{sv(ev['cash'])} + {sv(ev['net_market_value'])} = {sv(ev['equity'])}"),
                              "short_notional": N(ev["short_notional"], "sum over shorts of |shares| x price_used"),
                              "borrow_accrued": N(ev["borrow_accrued"], f"{sv(BORROW_PER_SESSION)} x {sv(ev['short_notional'])}"),
                              "positions": shares_block(ev["positions"])}))
        tails.append(Flow({"recovery_fraction": sv(rho),
                           "recovery_fraction_exact": sv(rho),
                           "terminal_cash_flow": N(ev0["terminal_event"]["cash_flow"], f"{sv(rho)} x {sv(ev0['terminal_event']['last_valid_close'])} x {sv(ev0['terminal_event']['shares_closed'])}"),
                           "proceeds_per_share": N(ev0["terminal_event"]["proceeds_per_share"], f"{sv(rho)} x the last valid close"),
                           "equity_at_the_event_close": N(ev0["equity"], "cash + net MV at the 2024-06-13 close"),
                           "final_equity": N(r["events"][-1]["equity"], "the 2024-06-28 close equity"),
                           "final_cash": N(r["events"][-1]["cash"], "the 2024-06-28 close cash"),
                           "total_return_from_the_sample_start": N(r["continuity"]["return_from_equities"], "final / the first execution's E_pre - 1"),
                           "tail": FlowList(rows),
                           "headline": False}))
    data["variants"] = FlowList(tails)
    data["headline_available"] = False
    data["headline_note"] = ("no headline value selects one of the three series (D55/D76); a material unresolved terminal "
                             "exposure blocks an investment-grade performance claim")
    data["end_of_sample_note"] = ("all three variants hold the remaining positions at the 2024-06-28 close; the end-of-sample "
                                  "liquidation is reported separately in 06_boundary_attribution.yaml and is never folded into "
                                  "segment 3 (D52)")
    write_yaml("04_terminal_variants.yaml", COMMON_HEADER, data)


BASE_TAIL_EQ = None


def emit_05():
    data = Flow()
    data["schema_version"] = 1
    data["fixture"] = "runner_account/05_cost_scenarios"
    data["guide_refs"] = ["G p.8", "G p.12", "G p.18"]
    data["conventions_used"] = ["C05", "C17", "C26", "D49", "D51"]
    data["note"] = ("The D49 cost scenarios of the SAME account and the same targets: 1x (the main series of "
                    "02_accounts.yaml), 2x and 3x.  The multiplier scales the EXECUTION cost (10 / 20 / 30 bp per side of "
                    "traded notional at the next session's open); the borrow rate stays 0.0025/252 per session in every "
                    "scenario (D49 gives one borrow rate; only the execution cost is evaluated at 1x/2x/3x).  Every net "
                    "result is labelled 'cost scenario' (no historical borrow availability or fees, [G p.8]).  The last "
                    "row is a fixture counterfactual: the identical trades with ZERO execution cost and ZERO borrow, "
                    "offered as the gross counterpart of the net series; it is NOT a D49 scenario and NOT the academic "
                    "close-to-close path (that path is fixtured in tests/fixtures/hand/runner/05).")
    labels = Flow({"net_scenarios": ["cost_scenario"], "net_label_value": "cost scenario",
                   "gross_reported_separately": True,
                   "gross_counterfactual_key": "gross_reference_zero_costs_and_zero_borrow",
                   "reading": "D49's multipliers scale the execution cost only; the borrow rate is the single D49 value in every scenario"})
    data["labels"] = labels
    scen = []
    for m in COST_MULTIPLIERS + [0]:
        r = run_account(m, F(1), borrow_mult=0 if m == 0 else 1)
        rows = []
        tot_costs = F(0)
        tot_borrow = F(0)
        tot_traded = F(0)
        for ev in r["events"]:
            if ev["type"] != "close":
                continue
            e = ev["execution"]
            tot_costs += e["costs"] if e else F(0)
            tot_borrow += ev["borrow_accrued"]
            tot_traded += e["traded_notional"] if e else F(0)
            rows.append(Flow({"seq": ev["seq"], "session": ev["session"],
                              "execution_kind": (e["execution_kind"] if e else None),
                              "cash": N(ev["cash"], "cash at the close"),
                              "equity": N(ev["equity"], "cash + net MV at the close"),
                              "traded_notional": N(e["traded_notional"] if e else F(0), "sum of |filled notional| of the session (0 on a session with no execution)"),
                              "costs": N(e["costs"] if e else F(0), f"{sv(COST_BP_1X * m)} x traded notional"),
                              "borrow": N(ev["borrow_accrued"], f"{sv(BORROW_PER_SESSION * (0 if m == 0 else 1))} x the short notional at the close")}))
        scen.append(Flow({"multiplier": m, "cost_rate": sv(COST_BP_1X * m), "label": ("cost scenario" if m else "gross_reference_zero_costs_and_zero_borrow"),
                          "total_costs": N(tot_costs, "sum of every execution's costs over the run"),
                          "total_borrow": N(tot_borrow, "sum of every close's borrow over the run"),
                          "total_traded_notional": N(tot_traded, "sum of every execution's traded notional over the run"),
                          "final_cash": N(r["events"][-1]["cash"], "the 2024-06-28 close cash"),
                          "final_equity": N(r["events"][-1]["equity"], "the 2024-06-28 close equity"),
                          "realised_return": N(r["continuity"]["return_from_equities"], "final / the first execution's E_pre - 1"),
                          "events": FlowList(rows)}))
    data["scenarios"] = FlowList(scen)
    data["executions_note"] = ("the first execution (2024-03-01) trades exactly E_pre and is the cleanest single-date "
                               "comparison of the multipliers: 1x costs 1000, 2x 2000, 3x 3000 on the same traded notional; "
                               "the later executions differ slightly across scenarios because costs change the equity the "
                               "next target is sized on")
    iso = []
    for m in COST_MULTIPLIERS + [0]:
        rr = run_account(m, F(1), borrow_mult=0 if m == 0 else 1)
        iso.append(Flow({"multiplier": m, "epre": N(rr["epre_of_session"]["2024-03-01"], "E_pre at the first execution"),
                         "traded_notional": N(rr["traded_of_session"]["2024-03-01"], "the first execution trades a fixed set of entries from cash: traded notional = the target gross 1 x E_pre"),
                         "costs": N(rr["exec_cost_of_session"]["2024-03-01"], f"{sv(COST_BP_1X * m)} x traded notional")}))
    data["scenario_isolation"] = Flow({"2024-03-01": FlowList(iso)})
    write_yaml("05_cost_scenarios.yaml", COMMON_HEADER, data)


def emit_06():
    r = RUN_1X
    data = Flow()
    data["schema_version"] = 1
    data["fixture"] = "runner_account/06_boundary_attribution"
    data["guide_refs"] = ["G p.8", "G p.9", "G p.12"]
    data["conventions_used"] = ["C27 rules 2-7", "D52", "D69", "D71", "D73", "D23"]
    data["note"] = ("The D71 segment-boundary attribution (U17/U18) at both switches of the account and the D52 "
                    "end-of-sample report.  Attribution only: cash and equity are unchanged by the split.")
    bounds = []
    for ev in r["events"]:
        if ev["type"] != "close" or not ev["execution"]:
            continue
        s = ev["session"]
        prev_ids = [sp["segment_id"] for sp in SEG_PLAN if SEG_OPEN[sp["segment_id"]] < s]
        before = prev_ids[-1] if prev_ids else None
        switch = before is not None and before != ev["segment_id"]
        bounds.append(Flow({
            "session": s, "execution_kind": ev["execution"]["execution_kind"], "decision_date": ev["execution"]["decision_date"],
            "old_segment_id": before, "new_segment_id": ev["segment_id"], "is_a_segment_switch": switch,
            "prior_close_to_open": Flow({"owner": (before if before is not None else "none (unowned_pre_open_leg)"),
                                         "start_equity": N(ev["previous_equity"], "the previous close's equity"),
                                         "end_equity": N(ev["execution"]["epre"], "E_pre at the open, before costs"),
                                         "return": N(ev["execution"]["epre"] / ev["previous_equity"] - 1, "E_pre / previous close equity - 1"),
                                         "costs_charged": N(F(0), "NO costs belong to this leg (D71): the price move from the prior close to the open is the OLD segment's")}),
            "open_to_close": Flow({"owner": ev["segment_id"], "tag": ev["execution"]["segment_tag_of_target"],
                                   "start_equity": N(ev["execution"]["epre"], "E_pre (before costs)"),
                                   "end_equity": N(ev["equity"], "the close equity"),
                                   "return": N(ev["equity"] / ev["execution"]["epre"] - 1, "close equity / E_pre - 1 (net of costs and borrow)"),
                                   "costs_charged": N(ev["execution"]["costs"], "this execution's costs belong to the segment whose target is executed (D71)"),
                                   "borrow_charged": N(ev["borrow_accrued"], "the close's borrow belongs to the same leg"),
                                   "executed_orders": len(ev["execution"]["orders"]),
                                   "note": "the open-to-close leg plus this execution's costs belong to the NEW segment" if switch else "no segment switch at this session: both legs belong to segment " + str(ev["segment_id"])}),
        }))
    data["boundaries"] = FlowList(bounds)
    chain_fail = 0
    chain_checked = 0
    for ev, obs in zip([e for e in r["events"] if e["type"] == "close"], r["observations"]):
        if obs is None:
            continue
        chain_checked += 1
        pr = F(1)
        for o in obs["observations"]:
            pr *= 1 + o["return"]
        if pr - 1 != ev["period_return"]:
            chain_fail += 1
    data["leg_chain_check"] = Flow({"rule": "for every session the product of (1 + observation return) equals 1 + period_return (C27 rule 3)",
                                    "checked": chain_checked,
                                    "failed": chain_fail,
                                    "note": "verify_oracle.py re-checks every session independently"})
    last = r["events"][-1]
    last_s = last["session"]
    open_gross = sum((abs(last["positions"][a]["shares"]) * raw_open(a, last_s) for a in ASSETS if last["positions"][a]["shares"] != 0), F(0))
    open_net = sum((last["positions"][a]["shares"] * raw_open(a, last_s) for a in ASSETS if last["positions"][a]["shares"] != 0), F(0))
    close_gross = sum((abs(last["positions"][a]["shares"]) * last["positions"][a]["price_used"] for a in ASSETS if last["positions"][a]["shares"] != 0), F(0))
    close_net = sum((last["positions"][a]["shares"] * last["positions"][a]["price_used"] for a in ASSETS if last["positions"][a]["shares"] != 0), F(0))
    data["end_of_sample"] = Flow({
        "last_session": last["session"], "last_close_equity": N(last["equity"], "the final close equity"),
        "open_positions_at_the_last_close": shares_block(last["positions"]),
        "liquidation_target": None,
        "d52_statement": ("an end-of-sample liquidation is reported separately, never relabelled: the fixture does NOT fold "
                          "any liquidation into segment 3's return and supplies no liquidation target"),
        "unresolved": ("U23 (conventions v1.3, D73) leaves the interaction of an end-of-sample liquidation with segments "
                       "UNRESOLVED; until it is decided the engine must raise on that combination rather than choose "
                       "(specs/wp3_design.md 11.4/11.6 raises on the U23 family).  Candidate readings for the liquidation, "
                       "offered for the orchestrator, none selected: (i) close every position at the last session's OPEN "
                       "with the ordinary 10 bp costs, reported as a separate unlabelled `end_of_sample_liquidation` event "
                       "and appended to no segment; (ii) the same at the last session's CLOSE; (iii) no trade: keep the "
                       "positions and report the liquidation as a separate valuation note at the last close."),
        "candidate_readings": FlowList([
            Flow({"reading": "i_close_at_the_last_open_with_costs", "gross_proceeds": N(open_gross, "sum over positions of |shares| x the 2024-06-28 raw open"),
                  "net_proceeds": N(open_net, "sum over positions of shares x the 2024-06-28 raw open"),
                  "costs": N(COST_BP_1X * open_gross, f"{sv(COST_BP_1X)} x the gross proceeds"),
                  "final_equity": N(last["cash"] + open_net - COST_BP_1X * open_gross, "cash + net proceeds - costs")}),
            Flow({"reading": "ii_close_at_the_last_close_with_costs", "gross_proceeds": N(close_gross, "sum over positions of |shares| x price_used"),
                  "net_proceeds": N(close_net, "sum over positions of shares x price_used"),
                  "costs": N(COST_BP_1X * close_gross, f"{sv(COST_BP_1X)} x the gross proceeds"),
                  "final_equity": N(last["cash"] + close_net - COST_BP_1X * close_gross, "cash + net proceeds - costs")}),
            Flow({"reading": "iii_no_trade", "final_equity": N(last["equity"], "the last close equity (the series of 02_accounts.yaml ends here)")})])})
    data["account_continuity"] = Flow({"first_start_equity": N(r["continuity"]["first_start"], "E_pre of the first execution"),
                                       "final_equity": N(r["continuity"]["final_equity"], "the last close equity"),
                                       "return_from_equities": N(r["continuity"]["return_from_equities"], "final / first start - 1"),
                                       "return_from_chain": N(r["continuity"]["return_from_chain"], "prod(1 + segment return) - 1"),
                                       "agrees": True})
    data["raise_case_u26_a"] = raise_case_u26_a()
    write_yaml("06_boundary_attribution.yaml", COMMON_HEADER, data)


def write_manifest():
    names = ["SCHEMA.md", "00_inputs.yaml", "01_targets.yaml", "02_accounts.yaml", "03_flat_periods.yaml",
             "04_terminal_variants.yaml", "05_cost_scenarios.yaml", "06_boundary_attribution.yaml",
             "bars.csv", "build_fixture.py", "verify_oracle.py"]
    lines = []
    for n in names:
        p = os.path.join(HERE, n)
        if not os.path.exists(p):
            continue
        h = hashlib.sha256(open(p, "rb").read()).hexdigest()
        lines.append(f"{h}  {n}\n")
    with open(os.path.join(HERE, "MANIFEST.sha256"), "w", encoding="utf-8", newline="\n") as fh:
        fh.writelines(lines)


def main():
    write_bars(bars_rows())
    emit_00()
    emit_01()
    emit_02()
    emit_03()
    emit_04()
    emit_05()
    emit_06()
    write_manifest()
    print("fixtures written")


if __name__ == "__main__":
    main()
