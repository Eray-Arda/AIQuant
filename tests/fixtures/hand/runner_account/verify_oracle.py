#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""INDEPENDENT self-check of the RUNNER ACCOUNT-PATH hand fixtures (stdlib + PyYAML + fractions + decimal only; imports no
project code and nothing from build_fixture.py).

It reads bars.csv and 00_inputs.yaml and re-derives EVERYTHING the other files claim, in a deliberately different style
from the generator: integer cents for every price, per-security arrays indexed by the session index, rankings by the
position-counting formula, and a strict walk of every published number (exact fraction, or the digest of the exact
fraction when it is longer than 200 characters).  It also re-checks the structural laws: the C19 ledger identity at every
close, the C27 continuity of the leg chain and the segment chain, the cost partition over the segments, the D79
inertness of the world, missing-is-never-zero, and the manifest.

Exit code 0 only if everything agrees.   Usage: python3 verify_oracle.py
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import os
import sys
from decimal import Decimal, getcontext
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES: list = []
CHECKS = 0
getcontext().prec = 90
SKIP_TEXT_KEYS = {"note", "derivation", "why", "story", "assertion", "source", "reading", "labels_note", "c27_leg",
                  "d52_statement", "unresolved", "rule", "rules", "purpose", "design_note", "raw_close_rule",
                  "momentum_return_months", "momentum_required_month_ends", "month_index_rule", "unowned_pre_open_leg_note",
                  "executions_note", "headline_note", "end_of_sample_note", "terminal_events", "flat_exit_input",
                  "recovery_fractions", "cost_charged_on", "borrow_accrual_base", "net_result_label", "label",
                  "gross_reported_separately", "gross_counterfactual_key", "case", "case_inputs", "expected_error_code",
                  "quotes", "trades", "open_to_close", "prior_close_to_open", "leg_chain_check", "open_to_close_note"}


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


def dec_of(x):
    x = F(x)
    den = x.denominator
    for p in (2, 5):
        while den % p == 0:
            den //= p
    exact = den == 1
    d = Decimal(x.numerator) / Decimal(x.denominator)
    if exact:
        return format(d.normalize(), "f"), True
    q = d.quantize(Decimal(1).scaleb(d.adjusted() - 15 + 1))
    return format(q, "f"), False


# ----------------------------------------------------------------------------------------------------------------
# A. calendar from rules (nth weekday, Easter, observance) -- independent of the fixture's own list
# ----------------------------------------------------------------------------------------------------------------
def _nth_weekday(y, m, wd, n):
    d = dt.date(y, m, 1)
    d += dt.timedelta(days=(wd - d.weekday()) % 7 + 7 * (n - 1))
    return d


def _last_weekday(y, m, wd):
    d = dt.date(y, m + 1, 1) if m < 12 else dt.date(y + 1, 1, 1)
    d -= dt.timedelta(days=1)
    while d.weekday() != wd:
        d -= dt.timedelta(days=1)
    return d


def _easter(y):
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    ll = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ll) // 451
    mo = (h + ll - 7 * m + 114) // 31
    da = ((h + ll - 7 * m + 114) % 31) + 1
    return dt.date(y, mo, da)


def _observed(d, new_year=False):
    if d.weekday() == 5:
        return d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


def rule_holidays(y):
    out = set()
    out.add(_observed(dt.date(y, 1, 1)))
    out.add(_nth_weekday(y, 1, 0, 3))            # MLK (from 1998)
    out.add(_nth_weekday(y, 2, 0, 3))            # Presidents
    out.add(_easter(y) - dt.timedelta(days=2))   # Good Friday
    out.add(_observed(dt.date(y, 6, 19)))        # Juneteenth (NYSE closure since 2022)
    out.add(_last_weekday(y, 5, 0))              # Memorial
    out.add(_observed(dt.date(y, 7, 4)))         # Independence
    out.add(_nth_weekday(y, 9, 0, 1))            # Labor
    out.add(_nth_weekday(y, 11, 3, 4))           # Thanksgiving
    out.add(_observed(dt.date(y, 12, 25)))       # Christmas
    return out


def rule_sessions(a, b):
    d0, d1 = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    hol = rule_holidays(2023) | rule_holidays(2024)
    out, d = [], d0
    while d <= d1:
        if d.weekday() < 5 and d not in hol:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


# ----------------------------------------------------------------------------------------------------------------
# B. the world regenerated from 00_inputs.yaml in integer cents
# ----------------------------------------------------------------------------------------------------------------
class World:
    def __init__(self, meta):
        self.meta = meta
        self.sessions = rule_sessions(meta["calendar"]["first_session"], meta["calendar"]["last_session"])
        self.sj = {s: i for i, s in enumerate(self.sessions)}
        self.month_end = {}
        for s in self.sessions:
            self.month_end[s[:7]] = s
        self.secs = {r["id"]: r for r in meta["securities"]}
        self.splits = {r["asset"]: (r["effective_date"], F(r["ratio"])) for r in meta["split_events_accepted"]}
        self.bars = {}          # id -> {session: (ocents, ccents, vol, div)}  div in cents or None
        self.build_bars()
        self.factor = {}        # (id, session) -> the cumulative factor of that security's own later splits
        for sid in self.secs:
            for s in self.sessions:
                f = F(1)
                if sid in self.splits and self.splits[sid][0] > s:
                    f *= self.splits[sid][1]
                self.factor[(sid, s)] = f

    # -- the family formulas, in cents ---------------------------------------------------------------
    def _close_cents(self, r, s):
        if s < r["first_row"] or s > r["last_row"]:
            return None
        if s in (r.get("absent_rows") or []):
            return None
        z = r.get("zero_ohlc_rows") or {}
        if s in z:
            return 0
        ov = r.get("close_overrides") or {}
        if s in ov:
            return int(Decimal(str(ov[s])) * 100)
        k = (int(s[:4]) - 2023) * 12 + int(s[5:7]) - 1
        x = r["family"]["P0"] + r["family"]["s"] * k
        b = (self.sj[self.month_end[s[:7]]] - self.sj[s]) % 2
        return 100 * x + b

    def _open_cents(self, r, s):
        c = self._close_cents(r, s)
        if c is None or c == 0:
            return None
        return c - r["open_offset_cents"]

    def _volume(self, r, s):
        j = self.sj[s]
        v = r["volume"]
        if v["kind"] == "split":
            eff = self.splits[r["id"]][0]
            lo, hi = (v["pre_even"], v["pre_odd"]) if s < eff else (v["post_even"], v["post_odd"])
            return lo if j % 2 == 0 else hi
        return v["even_j"] if j % 2 == 0 else v["odd_j"]

    def build_bars(self):
        for sid, r in self.secs.items():
            rows = {}
            divs = r.get("dividends") or {}
            for s in self.sessions:
                c = self._close_cents(r, s)
                if c is None:
                    continue
                o = self._open_cents(r, s)
                rows[s] = (o, c, self._volume(r, s), (int(Decimal(str(divs[s])) * 100) if s in divs else None))
            self.bars[sid] = rows

    def raw(self, sid, s, which="close"):
        row = self.bars[sid].get(s)
        if row is None:
            return None
        cents = row[0] if which == "open" else row[1]
        if cents is None or cents == 0:
            return None
        return F(cents * self.factor[(sid, s)], 100)

    def usable(self, sid, s, which="close"):
        return self.raw(sid, s, which) is not None


def verify_bars(world, csv_rows):
    """Every bar of bars.csv must equal the family formulas (string equality on the 2-decimal prices)."""
    seen = 0
    for sid, s, o, c, v, dv in csv_rows:
        r = world.secs[sid]
        mine = world.bars[sid].get(s)
        check(mine is not None, f"bars.csv has a row for {sid} {s} that the formulas do not create")
        if mine is None:
            continue
        mo, mc, mv, md = mine
        if mc == 0:
            check(o == "0.00" and c == "0.00", f"zero-OHLC row {sid} {s}: {o}/{c}")
        else:
            check(int(Decimal(o) * 100) == mo, f"open {sid} {s}: {o} vs {mo}")
            check(int(Decimal(c) * 100) == mc, f"close {sid} {s}: {c} vs {mc}")
        check(int(v) == mv, f"volume {sid} {s}: {v} vs {mv}")
        check((None if dv == "" else int(Decimal(dv) * 100)) == md, f"dividend {sid} {s}: {dv} vs {md}")
        seen += 1
    total = sum(len(v) for v in world.bars.values())
    check(seen == total, f"bars.csv has {seen} rows, the formulas produce {total}")


# ----------------------------------------------------------------------------------------------------------------
# C. the WP8 month and the momentum formation (position counting, no sorting shortcuts)
# ----------------------------------------------------------------------------------------------------------------
def price_screen(world, sid, d):
    rc = world.raw(sid, d)
    f = world.factor[(sid, d)]
    band = F(5, 1000) * f
    low, high = rc - band, rc + band
    if high < 5:
        return "price_below_min", rc
    if low < 5:
        return "price_band_straddles_5usd", rc
    return None, rc


def dv_screen(world, sid, d):
    i = world.sj[d]
    win = world.sessions[i - 59:i + 1]
    vals = []
    for s in win:
        row = world.bars[sid].get(s)
        if row is None or row[1] == 0:
            return "dollar_volume_window_incomplete", None
        vals.append(F(row[1], 100) * row[2])      # the split-adjusted close x the adjusted volume (D45)
    vals.sort()
    med = (vals[29] + vals[30]) / 2
    if med < 1_000_000:
        return "dollar_volume_below_min", med
    return None, med


def months_for(d):
    y, m = int(d[:4]), int(d[5:7])
    out = []
    for back in range(12, 0, -1):
        mm, yy = m - back, y
        while mm < 1:
            mm, yy = mm + 12, yy - 1
        out.append(f"{yy:04d}-{mm:02d}")
    return out


def momentum(world, sid, d):
    """The eleven-return product from the month-end closes, with the earliest missing month as the reason."""
    months = months_for(d)
    obs, miss = {}, None
    for mb in months:
        s = world.month_end[mb]
        r = world.secs[sid]
        row = world.bars[sid].get(s)
        c = F(row[1], 100) if (row is not None and row[1] != 0) else None
        if c is None:
            if s < r["first_row"]:
                reason = "pre_listing"
            elif s > r["last_row"]:
                reason = "terminated"
            elif s in (r.get("absent_rows") or []):
                reason = "unknown"
            else:
                reason = "no_trade"
            if miss is None:
                miss = {"month": mb, "reason_code": reason}
            obs[mb] = None
        else:
            div = F(0)
            for k, v in (r.get("dividends") or {}).items():
                if k[:7] == mb:
                    div += F(str(v))
            obs[mb] = (c, div)
    if miss is not None:
        return None, miss
    p = F(1)
    for i in range(1, len(months)):
        p0, _ = obs[months[i - 1]]
        p1, dv = obs[months[i]]
        p *= (p1 + dv) / p0
    return p - 1, None


def formation(world, d):
    u, pre, signals, excl = [], {}, {}, {}
    for sid in sorted(world.secs):
        r = world.secs[sid]
        if world.raw(sid, d) is None:
            continue
        u.append(sid)
        fails = []
        code, _ = price_screen(world, sid, d)
        if code:
            fails.append(code)
        code, _ = dv_screen(world, sid, d)
        if code:
            fails.append(code)
        if fails:
            pre[sid] = fails
            continue
        sig, miss = momentum(world, sid, d)
        if sig is None:
            excl[sid] = miss
        else:
            signals[sid] = sig
    order = sorted(signals, key=lambda i: (-signals[i], i))
    n = len(order)
    k = n // 5
    avail = n >= 100 and k >= 20
    return {"u": u, "pre": pre, "signals": signals, "excl": excl, "order": order, "n": n, "k": k,
            "avail": avail, "winners": order[:k] if avail else [], "losers": order[n - k:] if avail else []}


# ----------------------------------------------------------------------------------------------------------------
# D. the continuous account, re-derived independently (per-session arrays, integer cents, explicit orders)
# ----------------------------------------------------------------------------------------------------------------
COST_1X = F(1, 1000)
BORROW_PER_SESSION = F(25, 10000) / 252
START_CASH = F(1_000_000)


def my_targets(meta, forms):
    out = {}
    for dec in meta["calendar"]["decision_dates"]:
        d = dec["decision_date"]
        x = forms[d]
        if x["avail"]:
            w = {sid: F(1, 2 * x["k"]) for sid in x["winners"]}
            w.update({sid: -F(1, 2 * x["k"]) for sid in x["losers"]})
        else:
            w = {}
        out[d] = {"tag": dec["segment_tag"], "w": w, "k": x["k"], "avail": x["avail"]}
    return out


def my_account(world, meta, forms, cost_mult=1, recovery=F(1), borrow_mult=1, assets=None):
    decisions = [dec["decision_date"] for dec in meta["calendar"]["decision_dates"]]
    exec_of = {d: world.sessions[world.sj[d] + 1] for d in decisions}
    tg = my_targets(meta, forms)
    if assets is None:
        assets = sorted({a for d in decisions for a in forms[d]["winners"] + forms[d]["losers"]})
    rate = COST_1X * cost_mult
    bps = BORROW_PER_SESSION * borrow_mult
    # the segment plan: maximal runs of equal tags
    plan = []
    for d in decisions:
        if plan and plan[-1]["tag"] == tg[d]["tag"]:
            plan[-1]["decisions"].append(d)
        else:
            plan.append({"sid": len(plan) + 1, "tag": tg[d]["tag"], "decisions": [d], "open": exec_of[d]})
    seg_of = {d: p["sid"] for p in plan for d in p["decisions"]}
    seg_open = {p["sid"]: p["open"] for p in plan}
    tag_of = {p["sid"]: p["tag"] for p in plan}
    first_sess = meta["account_sessions_first"]
    sess = [s for s in world.sessions if s >= first_sess]
    cash = START_CASH
    q = {a: F(0) for a in assets}
    ref = {}                      # the last usable raw close
    vprev = {}
    prev_eq = START_CASH
    evs = []
    pending = None
    epre_of, cost_of, traded_of, borrow_of = {}, {}, {}, {}
    seg_costs = {p["sid"]: F(0) for p in plan}
    seg_borrow = {p["sid"]: F(0) for p in plan}
    seg_short = {p["sid"]: None for p in plan}
    seg_first_short = {}
    evs.append({"seq": 0, "type": "initial", "cash": cash, "equity": cash, "shares": dict(q), "previous_equity": None})
    for s in sess:
        corp = []
        for sid, (eff, ratio) in world.splits.items():
            if eff == s and sid in q:
                before = q[sid]
                q[sid] = before * ratio
                if sid in ref:
                    ref[sid] = ref[sid] / ratio
                if sid in vprev:
                    vprev[sid] = vprev[sid] / ratio
                corp.append({"kind": "split", "asset": sid, "ratio": ratio, "shares_before": before,
                             "shares_after": q[sid], "valuation_reference_after": ref[sid]})
        for a in assets:
            dv = world.bars[a].get(s, (None, None, None, None))[3]
            if dv is not None:
                amt = F(dv, 100)
                ent = q[a]
                cash += ent * amt
                corp.append({"kind": "dividend", "asset": a, "ex_date": s, "amount_per_share": amt,
                             "entitled_shares_previous_close": ent, "cash_flow": ent * amt})
        term = None
        if s == meta["terminal_events"][0]["effective_date"]:
            a = meta["terminal_events"][0]["asset"]
            shares_c = q[a]
            last_c = ref[a]
            proceeds = recovery * last_c
            cash += shares_c * proceeds
            q[a] = F(0)
            last_sess = max(k for k in world.bars[a] if k <= s and world.raw(a, k) is not None)
            term = {"asset": a, "effective_date": s, "resolution": "RESOLVED", "recovery_fraction": recovery,
                    "shares_closed": shares_c, "last_valid_session": last_sess, "last_valid_close": last_c,
                    "proceeds_per_share": proceeds, "cash_flow": shares_c * proceeds}
            corp.append({"kind": "terminal", "asset": a, "effective_date": s, "recovery_fraction": recovery,
                         "shares_closed": shares_c, "proceeds_per_share": proceeds, "cash_flow": shares_c * proceeds})
        exec_d = exec_kind = retry_of = None
        if s in exec_of.values():
            exec_d = [d for d in decisions if exec_of[d] == s][0]
            exec_kind = "decision"
        elif pending is not None:
            exec_d, retry_of = pending[0], pending[1]
            exec_kind = "retry"
        exe = None
        orders = {}
        if exec_d is not None:
            tag = tg[exec_d]["tag"]
            seg = seg_of[exec_d]
            pre = {}
            epre = cash
            for a in assets:
                p = world.raw(a, s, "open")
                if p is None:
                    p = ref.get(a)
                mv = q[a] * p
                epre += mv
                pre[a] = {"shares": q[a], "market_value": mv, "price_used": p, "stale": world.raw(a, s, "open") is None}
            traded = F(0)
            filled = []
            blocked = []
            noord = []
            names = sorted({a for a in assets if q[a] != 0 or tg[exec_d]["w"].get(a, F(0)) != 0})
            for a in names:
                w = tg[exec_d]["w"].get(a, F(0))
                tn = w * epre
                o = world.raw(a, s, "open")
                ts = tn / o if o is not None else None
                delta = (ts - q[a]) if o is not None else None
                if o is None:
                    status, reason, fd = "blocked", "no_trade", F(0)
                    blocked.append(a)
                elif delta == 0:
                    status, reason, fd = "no_order", None, F(0)
                    noord.append(a)
                else:
                    status, reason, fd = "filled", None, delta
                    filled.append((a, fd, o))
                fn = fd * o if o is not None else F(0)
                traded += abs(fn)
                orders[a] = {"target_weight": w, "target_notional": tn, "target_shares": ts, "intended_shares_delta": delta,
                             "fill_price": o, "fill_status": status, "reason_code": reason, "filled_shares_delta": fd,
                             "filled_signed_notional": fn}
            costs = rate * traded
            cash_pre = cash
            cash = cash - sum((fd * o for _, fd, o in filled), F(0)) - costs
            for a, fd, o in filled:
                q[a] = q[a] + fd
            post = {}
            epost = cash
            for a in assets:
                p = world.raw(a, s, "open")
                if p is None:
                    p = ref.get(a)
                post[a] = {"shares": q[a], "market_value": q[a] * p}
                epost += q[a] * p
            seg_costs[seg] += costs
            epre_of[s] = epre
            cost_of[s] = costs
            traded_of[s] = traded
            exe = {"execution_kind": exec_kind, "session": s, "decision_date": exec_d, "segment_id": seg,
                   "segment_tag_of_target": tag, "retry_of_execution_session": retry_of,
                   "pre_trade_cash": cash_pre, "epre": epre, "pre_trade_positions": pre, "orders": orders,
                   "traded_notional": traded, "costs": costs, "post_trade_cash": cash, "post_trade_equity": epost,
                   "post_trade_positions": post, "blocked_assets": sorted(blocked), "no_order_assets": sorted(noord),
                   "target_gross": sum((abs(v) for v in tg[exec_d]["w"].values()), F(0)),
                   "target_net": sum(tg[exec_d]["w"].values(), F(0))}
            pending = (exec_d, s) if blocked else None
        close, pnl_by = {}, {}
        nmv = gmv = F(0)
        for a in assets:
            c = world.raw(a, s)
            stale = c is None
            if not stale:
                ref[a] = c
            p = c if not stale else ref.get(a)
            mv = q[a] * p
            if mv != 0:
                nmv += mv
                gmv += abs(mv)
            close[a] = {"shares": q[a], "price_used": p, "stale": stale, "market_value": mv}
            if vprev.get(a) is None:
                vprev[a] = p
            if term is not None and a == term["asset"]:
                pnl = term["shares_closed"] * (term["proceeds_per_share"] - vprev[a])
            elif exec_d is not None and a in orders and orders[a]["fill_status"] in ("filled", "no_order"):
                o = orders[a]["fill_price"]
                pnl = pre[a]["shares"] * (o - vprev[a]) + close[a]["shares"] * (p - o)
            else:
                pnl = close[a]["shares"] * (p - vprev[a])
            if pnl != 0:
                pnl_by[a] = pnl
        pnl_tot = sum(pnl_by.values(), F(0))
        short_notional = sum((abs(close[a]["market_value"]) for a in assets if close[a]["shares"] < 0), F(0))
        borrow = bps * short_notional
        cash -= borrow
        borrow_of[s] = borrow
        seg_now = exe["segment_id"] if exe else max((p["sid"] for p in plan if seg_open[p["sid"]] <= s), default=None)
        if seg_now is not None:
            seg_borrow[seg_now] += borrow
            if any(close[a]["shares"] < 0 for a in assets):
                if seg_short[seg_now] is None:
                    seg_short[seg_now] = s
        eq = cash + nmv
        evs.append({"seq": len(evs), "type": "close", "session": s, "segment_id": seg_now, "execution": exe,
                    "corporate_actions": corp, "terminal_event": term, "cash": cash, "net_market_value": nmv,
                    "gross_market_value": gmv, "equity": eq, "short_notional": short_notional, "borrow_accrued": borrow,
                    "previous_equity": prev_eq, "period_return": eq / prev_eq - 1, "positions": close,
                    "ledger": {"equity_change": eq - prev_eq,
                               "dividends": sum((c["cash_flow"] for c in corp if c["kind"] == "dividend"), F(0)),
                               "costs": cost_of.get(s, F(0)), "borrow": borrow, "price_pnl": pnl_tot,
                               "price_pnl_by_asset": pnl_by}})
        prev_eq = eq
        for a in assets:
            vprev[a] = close[a]["price_used"]
    segs = []
    for p in plan:
        sid = p["sid"]
        start = epre_of[seg_open[sid]]
        idx = [x["sid"] for x in plan].index(sid)
        end = epre_of[seg_open[plan[idx + 1]["sid"]]] if idx + 1 < len(plan) else prev_eq
        closes = [s for s in sess if seg_open[sid] <= s <= (world.sessions[world.sj[seg_open[plan[idx + 1]["sid"]]] - 1] if idx + 1 < len(plan) else sess[-1])]
        labels = ([] if p["tag"] == "FLAT_UNAVAILABLE" else ["FUNDED_RESEARCH_PORTFOLIO"]) + (["cost_scenario"] if seg_short[sid] else [])
        segs.append({"segment_id": sid, "tag": p["tag"], "labels": sorted(labels), "decisions": p["decisions"],
                     "opened_at_open_of_session": seg_open[sid], "closed_at_open_of_session": (seg_open[plan[idx + 1]["sid"]] if idx + 1 < len(plan) else None),
                     "close_sessions": closes, "start_equity": start, "end_equity": end, "return": end / start - 1,
                     "costs_total": seg_costs[sid], "borrow_total": seg_borrow[sid], "short_held_at_a_close": seg_short[sid] is not None,
                     "short_held_at_a_close_session": seg_short[sid],
                     "not_fully_flat": (p["tag"] == "FLAT_UNAVAILABLE"),
                     "residual_exposure_closes": (["2024-05-01"] if p["tag"] == "FLAT_UNAVAILABLE" else None)})
    obs = []
    for ev in evs:
        if ev["type"] != "close":
            continue
        if ev["execution"] is not None:
            before = [x["sid"] for x in plan if seg_open[x["sid"]] < ev["session"]]
            chain = []
            if not before:
                chain.append({"segment_id": None, "leg": "unowned_pre_open_leg", "start_equity": ev["previous_equity"],
                              "end_equity": ev["execution"]["epre"], "return": F(0), "costs": F(0), "borrow": F(0)})
            else:
                chain.append({"segment_id": before[-1], "leg": "prior_close_to_open", "start_equity": ev["previous_equity"],
                              "end_equity": ev["execution"]["epre"], "return": ev["execution"]["epre"] / ev["previous_equity"] - 1,
                              "costs": F(0), "borrow": F(0)})
            chain.append({"segment_id": ev["segment_id"], "leg": "open_to_close", "start_equity": ev["execution"]["epre"],
                          "end_equity": ev["equity"], "return": ev["equity"] / ev["execution"]["epre"] - 1,
                          "costs": ev["execution"]["costs"], "borrow": ev["borrow_accrued"]})
        else:
            prev = [x for x in evs if x["seq"] == ev["seq"] - 1][0]
            chain = [{"segment_id": ev["segment_id"], "leg": "prior_close_to_close", "start_equity": prev["equity"],
                      "end_equity": ev["equity"], "return": ev["equity"] / prev["equity"] - 1, "costs": F(0),
                      "borrow": ev["borrow_accrued"]}]
        obs.append(None if ev["segment_id"] is None else {"session": ev["session"], "chain": chain})
    return {"events": evs, "segments": segs, "obs": obs, "rate": rate, "recovery": recovery,
            "epre_of": epre_of, "cost_of": cost_of, "traded_of": traded_of, "borrow_of": borrow_of,
            "seg_start": {p["sid"]: epre_of[seg_open[p["sid"]]] for p in plan},
            "final_equity": prev_eq, "final_cash": cash, "assets": assets,
            "account_labels": (["cost_scenario"] if any(x["type"] == "close" and any(x["positions"][a]["shares"] < 0 for a in assets) for x in evs) else [])}


# ----------------------------------------------------------------------------------------------------------------
# E. comparison: every published number against the independent re-derivation
# ----------------------------------------------------------------------------------------------------------------
SKIP_PROSE = {"note", "derivation", "why", "story", "assertion", "source", "reading", "labels_note", "c27_leg",
              "d52_statement", "unresolved", "rule", "rules", "purpose", "design_note", "raw_close_rule",
              "momentum_return_months", "momentum_required_month_ends", "month_index_rule", "unowned_pre_open_leg_note",
              "executions_note", "headline_note", "end_of_sample_note", "reason", "median_rule", "key", "keys",
              "gross_counterfactual_key", "net_label_value", "case", "why_not", "schema", "columns"}
SKIP_SUBTREES = {"raise_case_u26_a", "d77_key_group", "exclusion_tables", "bars_file", "families", "securities",
                 "split_events_accepted", "calibration_values_used", "terminal_events", "flat_exit_input", "d79_note",
                 "cost_scenarios", "account_sessions_first", "guide_refs", "conventions_used", "labels", "note",
                 "purpose", "design_note", "raw_close_rule", "median_rule", "case_inputs", "reason_vocabulary",
                 "skipped_month", "holding_month", "formation_month", "data_level_reason", "limitations"}
COMPARED = {}


def is_number(y):
    return isinstance(y, dict) and ("fraction" in y or "fraction_digest" in y)


def has_any_number(node):
    if is_number(node):
        return True
    if isinstance(node, dict):
        return any(has_any_number(v) for v in node.values())
    if isinstance(node, list):
        return any(has_any_number(v) for v in node)
    return False


def deep(y, m, path, fname):
    if is_number(y):
        if not isinstance(m, F):
            check(False, f"{fname}: {path} expected a fraction, the re-derivation has {type(m).__name__}")
            return
        COMPARED[fname] = COMPARED.get(fname, 0) + 1
        s = fstr(m)
        if "fraction" in y:
            check(F(y["fraction"]) == m, f"{fname}: {path} fraction {y['fraction']} != {s}")
        else:
            check(y["fraction_digest"] == "sha256:" + hashlib.sha256(s.encode()).hexdigest() and y["fraction_chars"] == len(s),
                  f"{fname}: {path} digest mismatch ({y.get('fraction_chars')} vs {len(s)} chars)")
        d, ex = dec_of(m)
        check(y["decimal"] == d, f"{fname}: {path} decimal {y['decimal']} != {d}")
        check(bool(y["decimal_is_exact"]) == ex, f"{fname}: {path} decimal_is_exact {y['decimal_is_exact']} != {ex}")
        check(isinstance(y.get("derivation"), str) and y["derivation"] != "", f"{fname}: {path} has no derivation")
        return
    if isinstance(y, dict):
        for k in list(y.keys()):
            if k in SKIP_SUBTREES:
                if has_any_number(y[k]):
                    check(False, f"{fname}: skipped subtree {path}.{k} contains numbers")
                continue
            if k in SKIP_PROSE:
                check(isinstance(y[k], str), f"{fname}: {path}.{k} must be prose")
                check(not has_any_number(y[k]), f"{fname}: prose {path}.{k} carries a number")
                continue
            if m is None or not isinstance(m, dict) or k not in m:
                check(False, f"{fname}: no independent value for {path}.{k}")
                continue
            deep(y[k], m[k], f"{path}.{k}", fname)
        return
    if isinstance(y, list):
        if not isinstance(m, list):
            check(False, f"{fname}: {path} expected a list, the re-derivation has {type(m).__name__}")
            return
        if len(y) != len(m):
            check(False, f"{fname}: {path} has {len(y)} entries, the re-derivation has {len(m)}")
            return
        for i, v in enumerate(y):
            deep(v, m[i], f"{path}[{i}]", fname)
        return
    if is_number(y):
        if not isinstance(m, F):
            check(False, f"{fname}: {path} expected a fraction, the re-derivation has {type(m).__name__}")
            return
        COMPARED[fname] = COMPARED.get(fname, 0) + 1
        s = fstr(m)
        if "fraction" in y:
            check(F(y["fraction"]) == m, f"{fname}: {path} fraction {y['fraction']} != {s}")
        else:
            check(y["fraction_digest"] == "sha256:" + hashlib.sha256(s.encode()).hexdigest() and y["fraction_chars"] == len(s),
                  f"{fname}: {path} digest mismatch ({y.get('fraction_chars')} vs {len(s)} chars)")
        d, ex = dec_of(m)
        check(y["decimal"] == d, f"{fname}: {path} decimal {y['decimal']} != {d}")
        check(bool(y["decimal_is_exact"]) == ex, f"{fname}: {path} decimal_is_exact {y['decimal_is_exact']} != {ex}")
        check(isinstance(y.get("derivation"), str) and y["derivation"] != "", f"{fname}: {path} has no derivation")
        return
    # a plain scalar
    if isinstance(m, F) and not isinstance(y, str):
        check(False, f"{fname}: {path} is the scalar {y!r} but the re-derivation has {fstr(m)}")
        return
    check(y == m, f"{fname}: {path} value {y!r} != {m!r}")


def pstr(x):
    if x is None:
        return None
    d = Decimal(x.numerator) / Decimal(x.denominator)
    return format(d.normalize(), "f")


def mirror_positions(positions, with_price):
    out = {}
    for a, rec in positions.items():
        q = rec["shares"]
        if q == 0:
            continue
        e = {"shares": q}
        if with_price:
            e["price_used"] = pstr(rec["price_used"])
            if rec.get("stale"):
                e["stale"] = True
        out[a] = e
    return out


def mirror_corp(c):
    if c["kind"] == "split":
        return {"kind": "split", "asset": c["asset"], "ratio": fstr(c["ratio"]), "shares_before": c["shares_before"],
                "shares_after": c["shares_after"], "valuation_reference_after": c["valuation_reference_after"],
                "equity_effect": F(0)}
    if c["kind"] == "dividend":
        return {"kind": "dividend", "asset": c["asset"], "ex_date": c["ex_date"], "amount_per_share": c["amount_per_share"],
                "entitled_shares_previous_close": c["entitled_shares_previous_close"], "cash_flow": c["cash_flow"]}
    return {"kind": "terminal", "asset": c["asset"], "effective_date": c["effective_date"],
            "recovery_fraction": fstr(c["recovery_fraction"]), "shares_closed": c["shares_closed"],
            "proceeds_per_share": c["proceeds_per_share"], "cash_flow": c["cash_flow"]}


def mirror_terminal(t):
    return {"asset": t["asset"], "effective_date": t["effective_date"], "resolution": t["resolution"],
            "recovery_fraction": fstr(t["recovery_fraction"]), "last_valid_session": t["last_valid_session"],
            "last_valid_close": t["last_valid_close"], "shares_closed": t["shares_closed"],
            "proceeds_per_share": t["proceeds_per_share"], "cash_flow": t["cash_flow"]}


def mirror_exec(e):
    out = {"execution_kind": e["execution_kind"], "decision_date": e["decision_date"],
           "segment_tag_of_target": e["segment_tag_of_target"],
           "pre_trade": {"cash": e["pre_trade_cash"], "positions": mirror_positions(e["pre_trade_positions"], True),
                         "equity": e["epre"]},
           "traded_notional": e["traded_notional"], "costs": e["costs"],
           "post_trade": {"cash": e["post_trade_cash"], "positions": mirror_positions(e["post_trade_positions"], False),
                          "equity": e["post_trade_equity"]},
           "target_exposure_check": {"tag": e["segment_tag_of_target"],
                                     "required_gross": 1 if e["segment_tag_of_target"] == "FUNDED_RESEARCH_PORTFOLIO" else None,
                                     "required_net": 0, "target_gross": e["target_gross"], "target_net": e["target_net"]}}
    if e["retry_of_execution_session"]:
        out["retry_of_execution_session"] = e["retry_of_execution_session"]
    if e["segment_tag_of_target"] == "FLAT_UNAVAILABLE":
        out["flat_exit"] = {"complete": not e["blocked_assets"], "blocked_assets": e["blocked_assets"],
                            "retry_at_next_session_open": bool(e["blocked_assets"])}
    out["orders"] = {}
    for a, o in e["orders"].items():
        out["orders"][a] = {"target_weight": fstr(o["target_weight"]), "target_notional": o["target_notional"],
                            "target_shares": o["target_shares"], "intended_shares_delta": o["intended_shares_delta"],
                            "fill_price": pstr(o["fill_price"]), "fill_status": o["fill_status"],
                            "reason_code": o["reason_code"], "filled_shares_delta": o["filled_shares_delta"],
                            "filled_signed_notional": o["filled_signed_notional"]}
    return out


def mirror_account_events(r):
    out = []
    for ev in r["events"]:
        if ev["type"] == "initial":
            out.append({"seq": ev["seq"], "type": "initial", "cash": ev["cash"], "equity": ev["equity"], "positions": {}})
            continue
        rec = {"seq": ev["seq"], "type": "close", "session": ev["session"], "segment_id": ev["segment_id"],
               "corporate_actions": [mirror_corp(c) for c in ev["corporate_actions"]],
               "terminal_event": mirror_terminal(ev["terminal_event"]) if ev["terminal_event"] else None,
               "cash": ev["cash"], "net_market_value": ev["net_market_value"], "gross_market_value": ev["gross_market_value"],
               "equity": ev["equity"], "short_notional": ev["short_notional"], "borrow_accrued": ev["borrow_accrued"],
               "previous_equity": ev["previous_equity"], "period_return": ev["period_return"],
               "positions": mirror_positions(ev["positions"], True),
               "ledger_identity": {"equity_change": ev["ledger"]["equity_change"], "dividends": ev["ledger"]["dividends"],
                                   "costs": ev["ledger"]["costs"], "borrow": ev["ledger"]["borrow"],
                                   "price_pnl": ev["ledger"]["price_pnl"], "residual": F(0),
                                   "price_pnl_by_asset": dict(ev["ledger"]["price_pnl_by_asset"])}}
        if ev["execution"]:
            rec["execution"] = mirror_exec(ev["execution"])
        out.append(rec)
    return out


def mirror_seg_series(r, obs):
    if obs is None:
        return {"segment_series": None, "segment_series_reason": "pre_first_execution"}
    entries = []
    for o in obs["chain"]:
        sid = o["segment_id"]
        e = {"segment_id": sid, "tag": (r_tag(r, sid) if sid else None),
             "labels": (r_labels(r, sid) if sid else []), "leg": o["leg"], "start_equity": o["start_equity"],
             "end_equity": o["end_equity"], "return": o["return"],
             "costs_charged_at_open": o["costs"], "borrow_accrued_at_close": o["borrow"]}
        if sid is not None:
            e["cumulative_return_in_segment"] = o["end_equity"] / r["seg_start"][sid] - 1
        entries.append(e)
    return {"segment_series": {"observations": entries}}


def r_tag(r, sid):
    for s in r["segments"]:
        if s["segment_id"] == sid:
            return s["tag"]


def r_labels(r, sid):
    for s in r["segments"]:
        if s["segment_id"] == sid:
            return s["labels"]


def mirror_segments(r):
    out = []
    for s in r["segments"]:
        e = {"segment_id": s["segment_id"], "tag": s["tag"], "labels": s["labels"],
             "opened_by_decision_date": s["decisions"][0], "opened_at_session_open": s["opened_at_open_of_session"],
             "closed_at_open_of_session": s["closed_at_open_of_session"], "close_sessions": s["close_sessions"],
             "start_equity": s["start_equity"], "end_equity": s["end_equity"], "return": s["return"],
             "costs_total": s["costs_total"], "borrow_total": s["borrow_total"],
             "short_held_at_a_close": s["short_held_at_a_close"]}
        if s["short_held_at_a_close"]:
            e["short_held_at_a_close_session"] = s["short_held_at_a_close_session"]
        if s["tag"] == "FLAT_UNAVAILABLE":
            e["not_fully_flat"] = True
            e["residual_exposure_closes"] = s["residual_exposure_closes"]
        out.append(e)
    return out


# ----------------------------------------------------------------------------------------------------------------
# F. the file checks
# ----------------------------------------------------------------------------------------------------------------
def mirror_01(world, meta, forms, assets):
    out = []
    for dec in meta["calendar"]["decision_dates"]:
        d = dec["decision_date"]
        x = forms[d]
        rec = {"id": dec["id"], "decision_date": d, "execution_session": world.sessions[world.sj[d] + 1],
               "segment_tag": dec["segment_tag"], "universe_count_U": len(x["u"]), "eligible_count_N": x["n"],
               "leg_size_k": x["k"], "available": x["avail"],
               "pre_exclusions": {sid: {"failing_reasons": fl, "primary_reason": fl[0]} for sid, fl in x["pre"].items()},
               "signal_exclusions": {sid: {"reason_code": m["reason_code"], "detail": "MISSING_RETURN_IN_WINDOW", "month": m["month"]}
                                     for sid, m in x["excl"].items()},
               "fraction_excluded": F(len(x["u"]) - x["n"], len(x["u"]))}
        if x["avail"]:
            rec["ranking"] = [{"id": sid, "position": i + 1,
                               "leg": ("winner" if sid in x["winners"] else ("loser" if sid in x["losers"] else "middle")),
                               "signal": x["signals"][sid]} for i, sid in enumerate(x["order"])]
            rec["winners"] = x["winners"]
            rec["losers"] = x["losers"]
            rec["weights"] = {sid: F(1, 2 * x["k"]) if sid in x["winners"] else -F(1, 2 * x["k"])
                              for sid in sorted(set(x["winners"]) | set(x["losers"]))}
        else:
            rec["ranking"] = None
            rec["winners"] = []
            rec["losers"] = []
            rec["weights"] = {a: "0" for a in assets}
            rec["unavailable"] = {"reason_code": "unknown",
                                  "details": (["BELOW_MIN_LEG_NAMES"] if x["k"] < 20 else []) + (["BELOW_MIN_TOTAL_NAMES"] if x["n"] < 100 else []),
                                  "note": None}
        out.append(rec)
    return {"schema_version": 1, "fixture": "runner_account/01_targets", "decisions": out}


def mirror_02(r):
    out = []
    obs = {o["session"]: o for o in r["obs"] if o}
    for ev in mirror_account_events(r):
        if ev["type"] == "close":
            if ev["segment_id"] is None:
                ev["segment_series"] = None
                ev["segment_series_reason"] = "pre_first_execution"
            else:
                ev.update(mirror_seg_series(r, obs.get(ev["session"])))
        if ev.get("terminal_event") is None:
            ev.pop("terminal_event", None)
        out.append(ev)
    segs = mirror_segments(r)
    cont = {"first_start_equity": r["seg_start"][1], "final_equity": r["final_equity"],
            "return_from_equities": r["final_equity"] / r["seg_start"][1] - 1}
    prod = F(1)
    for s in r["segments"]:
        prod *= 1 + s["return"]
    cont["return_from_chain"] = prod - 1
    cont["agrees"] = True
    return {"schema_version": 1, "fixture": "runner_account/02_accounts", "path": "NEXT_OPEN_EXECUTION",
            "account": {"starting_cash": START_CASH, "labels": r["account_labels"],
                        "cost_scenario": {"label": "cost scenario", "multiplier": 1, "cost_rate": fstr(COST_1X),
                                          "borrow_rate_per_session": fstr(BORROW_PER_SESSION), "borrow_rate_per_year": "0.0025",
                                          "rebate": "none", "borrow_data_provenance": None},
                        "session_list": [e["session"] for e in r["events"] if e["type"] == "close"],
                        "sessions_count": len([e for e in r["events"] if e["type"] == "close"]),
                        "segment_plan": [{"segment_id": s["segment_id"], "tag": s["tag"], "decisions": s["decisions"],
                                          "opened_at_session_open": s["opened_at_open_of_session"]} for s in r["segments"]],
                        "events": out, "segments": segs, "account_continuity": cont}}


def mirror_03(world, meta, forms, r, assets):
    d3 = "2024-04-30"
    exec_s = world.sessions[world.sj[d3] + 1]
    retry_s = world.sessions[world.sj[exec_s] + 1]
    ev_exec = [e for e in r["events"] if e["type"] == "close" and e["session"] == exec_s][0]
    ev_retry = [e for e in r["events"] if e["type"] == "close" and e["session"] == retry_s][0]
    e, e2 = ev_exec["execution"], ev_retry["execution"]
    flat_closes = [s for s in [x["session"] for x in r["events"] if x["type"] == "close"]
                   if s >= exec_s and s <= world.sessions[world.sj[world.sessions[world.sj["2024-05-31"] + 1]] - 1]]
    dec = {"decision_date": d3, "rebalance_status": "unavailable", "reason_code": "unknown",
           "details": ["BELOW_MIN_LEG_NAMES", "BELOW_MIN_TOTAL_NAMES"], "eligible_count_N": forms[d3]["n"],
           "leg_size_k": forms[d3]["k"], "segment_tag": "FLAT_UNAVAILABLE", "execution_session": exec_s,
           "flat_period_end_open_of_session": world.sessions[world.sj["2024-05-31"] + 1], "flat_period_closes": flat_closes,
           "weights": {a: "0" for a in assets}}
    pos = ev_exec["positions"]["STL1"]
    eq = ev_exec["equity"]
    status = {"session": exec_s, "not_fully_flat": True,
              "residual_exposure": {"positions": {"STL1": {"shares": pos["shares"], "price_used": pos["price_used"],
                                                           "stale": True, "market_value": pos["market_value"]}},
                                    "gross": abs(pos["market_value"]), "net": pos["market_value"],
                                    "gross_over_equity": abs(pos["market_value"]) / eq,
                                    "net_over_equity": pos["market_value"] / eq},
              "stale_missing_reason": "no_trade", "stale_last_valid_session": "2024-04-30",
              "borrow_on_the_stale_short": ev_exec["borrow_accrued"], "flat_close_return": ev_exec["period_return"]}
    blocks = [{"session": exec_s, "role": "flat_exit_execution", "execution_kind": e["execution_kind"],
               "decision_date": e["decision_date"], "pre_trade_equity": e["epre"], "orders_count": len(e["orders"]),
               "traded_notional": e["traded_notional"], "costs": e["costs"], "blocked_assets": e["blocked_assets"],
               "blocked_order": {a: {"fill_status": e["orders"][a]["fill_status"], "reason_code": e["orders"][a]["reason_code"],
                                     "filled_shares_delta": F(0), "shares_unchanged": e["pre_trade_positions"][a]["shares"]}
                                 for a in e["blocked_assets"]},
               "flat_exit": {"complete": False, "blocked_assets": e["blocked_assets"], "retry_at_next_session_open": True},
               "post_trade_cash": e["post_trade_cash"]},
              {"session": retry_s, "role": "retry", "execution_kind": e2["execution_kind"],
               "retry_of_execution_session": e2["retry_of_execution_session"], "decision_date": e2["decision_date"],
               "decision_info_cutoff": "close of 2024-04-30 (no new information)", "pre_trade_equity": e2["epre"],
               "orders_count": len(e2["orders"]),
               "orders_detail": {a: {"fill_status": e2["orders"][a]["fill_status"], "fill_price": pstr(e2["orders"][a]["fill_price"])}
                                 for a in sorted(e2["orders"])},
               "traded_notional": e2["traded_notional"], "costs": e2["costs"],
               "flat_exit": {"complete": True, "blocked_assets": [], "retry_at_next_session_open": False},
               "post_trade_cash": e2["post_trade_cash"]}]
    fseg = [s for s in r["segments"] if s["tag"] == "FLAT_UNAVAILABLE"][0]
    rec = {"segment_id": fseg["segment_id"], "tag": fseg["tag"], "labels": fseg["labels"], "not_fully_flat": True,
           "residual_exposure_closes": [exec_s], "start_equity": fseg["start_equity"], "end_equity": fseg["end_equity"],
           "return": fseg["return"], "costs_total": fseg["costs_total"], "borrow_total": fseg["borrow_total"],
           "short_held_at_a_close": fseg["short_held_at_a_close"],
           "labels_note": ""}
    return {"schema_version": 1, "fixture": "runner_account/03_flat_periods", "flat_decision": dec,
            "flat_period_status": status, "flat_period_events": blocks, "flat_segment_record": rec}


def mirror_04(world, meta, forms, runs, assets):
    base = runs[F(1)]
    ev = [e for e in base["events"] if e["type"] == "close" and e["session"] == meta["terminal_events"][0]["effective_date"]][0]
    t = ev["terminal_event"]
    out = {"schema_version": 1, "fixture": "runner_account/04_terminal_variants", "terminal_event": {"asset": t["asset"], "effective_date": t["effective_date"], "last_valid_session": t["last_valid_session"],
                              "last_valid_close": t["last_valid_close"], "shares_closed": t["shares_closed"],
                              "c27_leg": None,
                              "affected_weights": {"economic_factor_spread": "-1/20", "funded_research_portfolio": "-1/40", "note": None}},
           "headline_available": False,
           "variants": []}
    for rho in (F(1), F(7, 10), F(0)):
        r = runs[rho]
        ev0 = [e for e in r["events"] if e["type"] == "close" and e["session"] == t["effective_date"]][0]
        tail = []
        for e in r["events"]:
            if e["type"] != "close" or e["session"] < t["effective_date"]:
                continue
            tail.append({"session": e["session"], "cash": e["cash"], "net_market_value": e["net_market_value"],
                         "equity": e["equity"], "short_notional": e["short_notional"],
                         "borrow_accrued": e["borrow_accrued"], "positions": mirror_positions(e["positions"], True)})
        out["variants"].append({"recovery_fraction": fstr(rho), "recovery_fraction_exact": fstr(rho),
                                "terminal_cash_flow": ev0["terminal_event"]["cash_flow"],
                                "proceeds_per_share": ev0["terminal_event"]["proceeds_per_share"],
                                "equity_at_the_event_close": ev0["equity"], "final_equity": r["final_equity"],
                                "final_cash": r["final_cash"],
                                "total_return_from_the_sample_start": r["final_equity"] / r["seg_start"][1] - 1,
                                "tail": tail, "headline": False})
    return out


def mirror_05(world, meta, forms, runs):
    out = {"schema_version": 1, "fixture": "runner_account/05_cost_scenarios",
           "labels": {"net_scenarios": ["cost_scenario"], "net_label_value": "cost scenario",
                      "gross_reported_separately": True,
                      "gross_counterfactual_key": "gross_reference_zero_costs_and_zero_borrow", "reading": None},
           "scenarios": [], "scenario_isolation": {}}
    for m in (1, 2, 3, 0):
        r = runs[m]
        rows, tc, tb, tt = [], F(0), F(0), F(0)
        for e in r["events"]:
            if e["type"] != "close":
                continue
            ex = e["execution"]
            tc += ex["costs"] if ex else F(0)
            tb += e["borrow_accrued"]
            tt += ex["traded_notional"] if ex else F(0)
            rows.append({"seq": e["seq"], "session": e["session"], "execution_kind": (ex["execution_kind"] if ex else None),
                         "cash": e["cash"], "equity": e["equity"], "traded_notional": (ex["traded_notional"] if ex else F(0)),
                         "costs": (ex["costs"] if ex else F(0)), "borrow": e["borrow_accrued"]})
        out["scenarios"].append({"multiplier": m, "cost_rate": fstr(COST_1X * m),
                                 "label": ("cost scenario" if m else "gross_reference_zero_costs_and_zero_borrow"),
                                 "total_costs": tc, "total_borrow": tb, "total_traded_notional": tt,
                                 "final_cash": r["final_cash"], "final_equity": r["final_equity"],
                                 "realised_return": r["final_equity"] / r["seg_start"][1] - 1, "events": rows})
    iso = []
    for m in (1, 2, 3, 0):
        r = runs[m]
        iso.append({"multiplier": m, "epre": r["epre_of"]["2024-03-01"],
                    "traded_notional": r["traded_of"]["2024-03-01"], "costs": r["cost_of"]["2024-03-01"]})
    out["scenario_isolation"] = {"2024-03-01": iso}
    return out


def mirror_06(world, meta, forms, r, assets):
    out = {"schema_version": 1, "fixture": "runner_account/06_boundary_attribution", "boundaries": [], "account_continuity": {"first_start_equity": r["seg_start"][1], "final_equity": r["final_equity"],
                                                     "return_from_equities": r["final_equity"] / r["seg_start"][1] - 1,
                                                     "agrees": True},
           "end_of_sample": {}, "leg_chain_check": {}}
    prod = F(1)
    for s in r["segments"]:
        prod *= 1 + s["return"]
    out["account_continuity"]["return_from_chain"] = prod - 1
    plan = [{"sid": s["segment_id"], "open": s["opened_at_open_of_session"]} for s in r["segments"]]
    for e in r["events"]:
        if e["type"] != "close" or not e["execution"]:
            continue
        s = e["session"]
        before = [p["sid"] for p in plan if p["open"] < s]
        old = before[-1] if before else None
        ex = e["execution"]
        out["boundaries"].append({"session": s, "execution_kind": ex["execution_kind"], "decision_date": ex["decision_date"],
                                  "old_segment_id": old, "new_segment_id": e["segment_id"],
                                  "is_a_segment_switch": old is not None and old != e["segment_id"],
                                  "prior_close_to_open": {"owner": (old if old is not None else "none (unowned_pre_open_leg)"),
                                                          "start_equity": e["previous_equity"], "end_equity": ex["epre"],
                                                          "return": ex["epre"] / e["previous_equity"] - 1, "costs_charged": F(0)},
                                  "open_to_close": {"owner": e["segment_id"], "tag": ex["segment_tag_of_target"],
                                                    "start_equity": ex["epre"], "end_equity": e["equity"],
                                                    "return": e["equity"] / ex["epre"] - 1, "costs_charged": ex["costs"],
                                                    "borrow_charged": e["borrow_accrued"], "executed_orders": len(ex["orders"]),
                                                    "note": None}})
    last = r["events"][-1]
    og = sum((abs(last["positions"][a]["shares"]) * world.raw(a, last["session"], "open") for a in assets if last["positions"][a]["shares"] != 0), F(0))
    on = sum((last["positions"][a]["shares"] * world.raw(a, last["session"], "open") for a in assets if last["positions"][a]["shares"] != 0), F(0))
    cg = sum((abs(last["positions"][a]["shares"]) * last["positions"][a]["price_used"] for a in assets if last["positions"][a]["shares"] != 0), F(0))
    cn = sum((last["positions"][a]["shares"] * last["positions"][a]["price_used"] for a in assets if last["positions"][a]["shares"] != 0), F(0))
    out["end_of_sample"] = {"last_session": last["session"], "last_close_equity": last["equity"],
                            "open_positions_at_the_last_close": mirror_positions(last["positions"], True),
                            "liquidation_target": None,
                            "candidate_readings": [
                                {"reading": None, "gross_proceeds": og, "net_proceeds": on, "costs": COST_1X * og,
                                 "final_equity": last["cash"] + on - COST_1X * og},
                                {"reading": None, "gross_proceeds": cg, "net_proceeds": cn, "costs": COST_1X * cg,
                                 "final_equity": last["cash"] + cn - COST_1X * cg},
                                {"reading": None, "final_equity": last["equity"]}]}
    chain_fail = 0
    for e, o in zip([x for x in r["events"] if x["type"] == "close"], r["obs"]):
        if o is None:
            continue
        pr = F(1)
        for c in o["chain"]:
            pr *= 1 + c["return"]
        if pr - 1 != e["period_return"]:
            chain_fail += 1
    out["leg_chain_check"] = {"checked": len([o for o in r["obs"] if o]), "failed": chain_fail}
    return out


# ----------------------------------------------------------------------------------------------------------------
# G. structural laws checked directly on the published numbers
# ----------------------------------------------------------------------------------------------------------------
def structural_account(acc, fname="02_accounts.yaml"):
    evs = acc["account"]["events"]
    closes = [e for e in evs if e["type"] == "close"]
    n = 0
    for e in closes:
        L = e["ledger_identity"]
        chg = F(L["equity_change"]["fraction"]) if "fraction" in L["equity_change"] else None
        if chg is None:
            continue
        div = F(L["dividends"]["fraction"]) if "fraction" in L["dividends"] else None
        cost = F(L["costs"]["fraction"]) if "fraction" in L["costs"] else None
        bor = F(L["borrow"]["fraction"]) if "fraction" in L["borrow"] else None
        pnl = F(L["price_pnl"]["fraction"]) if "fraction" in L["price_pnl"] else None
        if None in (div, cost, bor, pnl):
            continue
        n += 1
        check(F(L["residual"]["fraction"]) == 0, f"{fname}: residual not exactly 0 at {e['session']}")
        check(chg == div - cost - bor + pnl, f"{fname}: ledger identity fails at {e['session']}")
    check(n > 0, f"{fname}: no close had short-number fields; the identity check did not run")
    # equity = cash + net market value at every close; the leg chain multiplies to the period return
    for e in closes:
        if "fraction" in e["equity"]:
            check(F(e["equity"]["fraction"]) == F(e["cash"]["fraction"]) + F(e["net_market_value"]["fraction"]),
                  f"{fname}: equity != cash + net MV at {e['session']}")
    prod_fail = 0
    for e in closes:
        ss = e.get("segment_series")
        if not ss:
            continue
        p = F(1)
        for o in ss["observations"]:
            p *= 1 + F(o["return"]["fraction"]) if "fraction" in o["return"] else 1
        if "fraction" in e["period_return"] and p - 1 != F(e["period_return"]["fraction"]):
            prod_fail += 1
    check(prod_fail == 0, f"{fname}: the leg chain does not multiply to the period return at {prod_fail} sessions")
    # the costs partition over the segments
    segs = acc["account"]["segments"]
    tot = F(0)
    for s in segs:
        tot += F(s["costs_total"]["fraction"]) if "fraction" in s["costs_total"] else F(0)
    ex = F(0)
    for e in closes:
        if e.get("execution"):
            ex += F(e["execution"]["costs"]["fraction"]) if "fraction" in e["execution"]["costs"] else F(0)
    if "fraction" in segs[0]["costs_total"] and ex != 0:
        check(tot == ex, f"{fname}: segment costs {fstr(tot)} != execution costs {fstr(ex)}")
    cont = acc["account"]["account_continuity"]
    check(F(cont["return_from_chain"]["fraction"]) == F(cont["return_from_equities"]["fraction"]) if "fraction" in cont["return_from_chain"] else True,
          f"{fname}: the segment chain does not equal the equity return")


def structural_world(world, meta):
    # D79 inertness: every consecutive usable split-adjusted close ratio is strictly inside (1/10, 10)
    worst = F(0)
    for sid, r in world.secs.items():
        prev = None
        for s in world.sessions:
            c = world.raw(sid, s)
            if c is None:
                continue
            if prev is not None:
                ratio = c / prev
                check(F(1, 10) < ratio < 10, f"D79: {sid} {s} ratio {fstr(ratio)} leaves (1/10, 10)")
                if ratio > 1:
                    worst = max(worst, ratio)
                else:
                    worst = max(worst, 1 / ratio)
            prev = c
    check(worst < 10, f"D79: worst ratio {fstr(worst)}")
    # the twelve required month-ends exist for every security that is ever ranked
    for dec in meta["calendar"]["decision_dates"]:
        d = dec["decision_date"]
        for sid in sorted(world.secs):
            if world.raw(sid, d) is None:
                continue
            for mb in months_for(d):
                s = world.month_end[mb]
                if s in world.bars[sid]:
                    continue
                check(False, f"missing month-end {sid} {mb}")
    # no quote is ever reported as a price: a zero-OHLC row is a missing quote
    for sid, r in world.secs.items():
        for s in (r.get("zero_ohlc_rows") or {}):
            check(world.raw(sid, s) is None, f"zero-OHLC row {sid} {s} must be a missing quote")


def check_manifest():
    path = os.path.join(HERE, "MANIFEST.sha256")
    if not os.path.exists(path):
        check(False, "MANIFEST.sha256 missing")
        return
    listed = set()
    for line in open(path, encoding="utf-8"):
        if not line.strip():
            continue
        h, name = line.rstrip("\n").split("  ", 1)
        listed.add(name)
        p = os.path.join(HERE, name)
        check(os.path.exists(p), f"manifest lists {name} which does not exist")
        if os.path.exists(p):
            check(hashlib.sha256(open(p, "rb").read()).hexdigest() == h, f"manifest digest mismatch for {name}")
    for name in ["SCHEMA.md", "00_inputs.yaml", "01_targets.yaml", "02_accounts.yaml", "03_flat_periods.yaml",
                 "04_terminal_variants.yaml", "05_cost_scenarios.yaml", "06_boundary_attribution.yaml", "bars.csv",
                 "build_fixture.py", "verify_oracle.py"]:
        check(name in listed, f"manifest does not list {name}")


def read_bars():
    rows = []
    with open(os.path.join(HERE, "bars.csv"), encoding="utf-8") as fh:
        rd = csv.reader(fh)
        head = next(rd)
        check(head == ["id", "session", "open", "close", "volume", "dividend"], "bars.csv header")
        for r in rd:
            rows.append(tuple(r))
    return rows


def check_exclusion_tables(meta, world, forms):
    for dec in meta["calendar"]["decision_dates"]:
        d = dec["decision_date"]
        x = forms[d]
        check(dec["rebalance_available"] == x["avail"], f"00: {dec['id']} availability")
        check(dec["segment_tag"] == ("FUNDED_RESEARCH_PORTFOLIO" if x["avail"] and dec["id"] != "D3" else dec["segment_tag"]),
              f"00: {dec['id']} segment tag")
    for tbl in meta["exclusion_tables"]["per_decision"]:
        d = tbl["decision_date"]
        x = forms[d]
        check(tbl["in_universe_U"] == len(x["u"]), f"00: U at {d}")
        check(tbl["N"] == x["n"] and tbl["k"] == x["k"], f"00: N/k at {d}")
        check(set(tbl["pre_exclusions"]) == set(x["pre"]), f"00: pre-exclusion ids at {d}")
        for sid, fl in x["pre"].items():
            check(list(tbl["pre_exclusions"][sid]) == fl, f"00: failing reasons of {sid} at {d}")
        check(set(tbl["signal_exclusions"]) == set(x["excl"]), f"00: signal-exclusion ids at {d}")
        check(tbl["fraction_excluded"] == fstr(F(len(x["u"]) - x["n"], len(x["u"]))), f"00: fraction_excluded at {d}")
        rb = tbl["rebalance"]
        check(rb["status"] == ("available" if x["avail"] else "unavailable"), f"00: rebalance status at {d}")
        if x["avail"]:
            check(rb["leg_size"] == x["k"], f"00: leg size at {d}")
        else:
            check(rb["reason_code"] == "unknown", f"00: unavailable reason at {d}")


def main():
    meta = load("00_inputs.yaml")
    world = World(meta)
    csv_rows = read_bars()
    # A: the calendar from rules
    check(world.sessions[0] == meta["calendar"]["first_session"] and world.sessions[-1] == meta["calendar"]["last_session"],
          "calendar bounds")
    check(len(world.sessions) == meta["calendar"]["session_count"], f"session count {len(world.sessions)}")
    hol = set()
    for y in (2023, 2024):
        hol |= {h.isoformat() for h in rule_holidays(y)}
    check(sorted(h for h in hol if world.sessions[0] <= h <= world.sessions[-1]) == meta["calendar"]["closures_in_range"],
          "closed sessions in range")
    for m, s in meta["calendar"]["month_end_sessions"].items():
        check(world.month_end[m] == s, f"month end {m}: {world.month_end.get(m)} vs {s}")
    # B: every bar from the formulas
    verify_bars(world, csv_rows)
    # C: the formations
    forms = {dec["decision_date"]: formation(world, dec["decision_date"]) for dec in meta["calendar"]["decision_dates"]}
    check_exclusion_tables(meta, world, forms)
    assets = sorted({a for d in forms for a in forms[d]["winners"] + forms[d]["losers"]})
    check(len(assets) == 42, f"account assets {len(assets)}")
    # D: the account runs
    runs = {m: my_account(world, meta, forms, cost_mult=m, borrow_mult=0 if m == 0 else 1) for m in (1, 2, 3, 0)}
    rec_runs = {F(1): runs[1], F(7, 10): my_account(world, meta, forms, recovery=F(7, 10)),
                F(0): my_account(world, meta, forms, recovery=F(0))}
    one = runs[1]
    # E: every published number
    deep(load("01_targets.yaml"), mirror_01(world, meta, forms, assets), "01", "01_targets.yaml")
    deep(load("02_accounts.yaml"), mirror_02(one), "02", "02_accounts.yaml")
    deep(load("03_flat_periods.yaml"), mirror_03(world, meta, forms, one, assets), "03", "03_flat_periods.yaml")
    deep(load("04_terminal_variants.yaml"), mirror_04(world, meta, forms, rec_runs, assets), "04", "04_terminal_variants.yaml")
    deep(load("05_cost_scenarios.yaml"), mirror_05(world, meta, forms, runs), "05", "05_cost_scenarios.yaml")
    deep(load("06_boundary_attribution.yaml"), mirror_06(world, meta, forms, one, assets), "06", "06_boundary_attribution.yaml")
    # F: structural laws
    structural_account(load("02_accounts.yaml"))
    structural_world(world, meta)
    # design anchors
    check(forms["2024-04-30"]["n"] == 98 and not forms["2024-04-30"]["avail"], "D3 unavailable at N=98")
    check([forms[d]["n"] for d in ("2024-02-29", "2024-03-28", "2024-05-31")] == [102, 102, 100], "N at the available dates")
    for d in ("2024-02-29", "2024-03-28", "2024-05-31"):
        check(forms[d]["avail"] and forms[d]["k"] == 20, f"available at {d} with k=20")
    check("XR_OUT" in forms["2024-02-29"]["winners"] and "XR_OUT" not in forms["2024-03-28"]["winners"], "XR_OUT leaves the winner leg at D2")
    check("XR_IN" not in forms["2024-02-29"]["winners"] and "XR_IN" in forms["2024-03-28"]["winners"], "XR_IN enters at D2")
    check("XTRA" in forms["2024-02-29"]["losers"] and "XTRA" not in forms["2024-03-28"]["losers"], "XTRA leaves the loser leg at D2")
    check("SPL1" not in forms["2024-02-29"]["losers"] and "SPL1" in forms["2024-03-28"]["losers"], "SPL1 enters at D2")
    check("STL1" in forms["2024-03-28"]["losers"] and "STL1" not in forms["2024-05-31"]["losers"], "STL1 is held at D2 and screen-excluded at D4")
    check("TRM1" in forms["2024-05-31"]["losers"], "the terminal name is a D4 loser")
    check("W15" in forms["2024-03-28"]["winners"] and not forms["2024-05-31"]["avail"] is None and "W15" not in forms["2024-05-31"]["winners"],
          "the stale-mark name is held at D2 and screen-excluded at D4")
    check(forms["2024-04-30"]["pre"].get("PX01") == ["price_band_straddles_5usd"] and forms["2024-04-30"]["pre"].get("PX02") == ["price_band_straddles_5usd"]
          and forms["2024-04-30"]["pre"].get("PX03") == ["price_band_straddles_5usd"],
          "the three D3-only straddles")
    check(forms["2024-04-30"]["pre"].get("W15") == ["dollar_volume_window_incomplete"], "W15 DV window incomplete at D3")
    check(forms["2024-05-31"]["pre"].get("STL1") == ["dollar_volume_window_incomplete"], "STL1 DV window incomplete at D4")
    # the D68 stale mark inside a LABELLED segment: W15 is carried at its last valid close on its two missing sessions
    w15 = []
    for e in one["events"]:
        if e["type"] == "close" and e["session"] in ("2024-04-08", "2024-04-09"):
            pos = e["positions"]["W15"]
            w15.append((pos["stale"], pos["price_used"]))
    check(len(w15) == 2 and all(s for s, _ in w15) and w15[0][1] == w15[1][1], "W15 is stale at its last valid close on 2024-04-08 and 2024-04-09")
    ref = [e for e in one["events"] if e["type"] == "close" and e["session"] == "2024-04-05"][0]["positions"]["W15"]["price_used"]
    check(w15[0][1] == ref, "the W15 stale mark equals the last valid close (2024-04-05)")
    q1 = [e for e in one["events"] if e["type"] == "close" and e["session"] == "2024-04-09"][0]["positions"]["W15"]["shares"]
    q0 = [e for e in one["events"] if e["type"] == "close" and e["session"] == "2024-04-05"][0]["positions"]["W15"]["shares"]
    check(q1 == q0, "the W15 shares are unchanged by the stale sessions")
    check(not [e for e in one["events"] if e["type"] == "close" and e["session"] in ("2024-04-08", "2024-04-09") and e["execution"]],
          "no execution happens on the stale sessions (a stale mark is not a blocked order)")
    # the account laws
    check(one["account_labels"] == ["cost_scenario"], "account labels carry only cost_scenario (D73 U20)")
    check([s["tag"] for s in one["segments"]] == ["FUNDED_RESEARCH_PORTFOLIO", "FLAT_UNAVAILABLE", "FUNDED_RESEARCH_PORTFOLIO"],
          "the segment plan (D69)")
    check(one["segments"][1]["labels"] == ["cost_scenario"], "the flat segment carries cost_scenario (C27 rule 7)")
    flat_exec = "2024-05-01"
    fe = [e for e in one["events"] if e["type"] == "close" and e["session"] == flat_exec][0]["execution"]
    check(fe["blocked_assets"] == ["STL1"] and fe["orders"]["STL1"]["fill_status"] == "blocked", "the D72 blocked exit")
    retry = [e for e in one["events"] if e["type"] == "close" and e["session"] == "2024-05-02"][0]["execution"]
    check(retry["execution_kind"] == "retry" and retry["retry_of_execution_session"] == flat_exec, "the D72 retry")
    check(retry["blocked_assets"] == [], "the retry completes the flat exit")
    check(len(retry["orders"]) == 1 and retry["orders"]["STL1"]["fill_status"] == "filled", "only the carried position is traded at the retry")
    # the three terminal variants differ by the proceeds only
    d = {rho: rec_runs[rho]["final_equity"] for rho in rec_runs}
    # TRM1 is a SHORT leg member: a lower recovery credits less cash, so its equity is the HIGHEST at rho = 0
    check(d[F(0)] > d[F(7, 10)] > d[F(1)], "the recovery variants are ordered (a short: rho = 0 is the best case)")
    check(len(set(d.values())) == 3, "no two variants coincide")
    check(d[F(1)] == one["final_equity"], "the 1.0 variant is the run of 02_accounts.yaml")
    # the manifest
    check_manifest()

    print(f"verify_oracle (runner_account): {CHECKS} checks")
    for f in sorted(COMPARED):
        print(f"  numbers compared in {f}: {COMPARED[f]}")
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} failures")
        for m in FAILURES[:80]:
            print("  -", m)
        sys.exit(1)
    print("OK: calendar, every bar, every formation, every account event (holdings, cash, equity, traded notional, costs, "
          "borrow), the segment overlay, the flat period, the three terminal variants, the cost scenarios and the boundary "
          "attribution agree with the independent re-derivation")


if __name__ == "__main__":
    main()
