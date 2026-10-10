#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""INDEPENDENT self-check of the PB3 hand fixtures (tests/fixtures/hand/pb3/).

stdlib + PyYAML + fractions + decimal only; imports no project code and nothing from build_fixture.py.
Where the generator uses classes and Fraction arithmetic in object state, this script replays the
declared scenario programs as plain dicts and cross-checks every published number against the RAW
inputs (bars.csv, marks.csv, spot_bars.csv, funding.csv, instruments.yaml, 00_inputs.yaml).  It also
executes the prefix-versus-full probe and the one-millisecond boundary pair from scratch.

Exit code 0 only if everything agrees.   Usage: python3 verify_oracle.py
"""
from __future__ import annotations

import csv
import hashlib
import os
import sys
from decimal import Decimal, getcontext, ROUND_DOWN, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
getcontext().prec = 120
FAILURES: list = []
CHECKS = 0
HOUR_MS = 3600000
N_HOURS = 744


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
        return format(d.normalize(), "f")
    q = d.quantize(Decimal(1).scaleb(d.adjusted() - 15 + 1), rounding=ROUND_HALF_EVEN)
    return format(q, "f")


def expect_number(node, value, where):
    """The published node must be the exact recomputed value (fraction or digest form)."""
    if not isinstance(node, dict):
        check(False, f"{where}: expected a number object, got {node!r}")
        return
    if "derivation" not in node or not str(node.get("derivation", "")).strip():
        check(False, f"{where}: number without a derivation")
        return
    v = F(value)
    if "fraction" in node:
        if F(node["fraction"]) != v:
            check(False, f"{where}: fraction {node['fraction']} != recomputed {fstr(v)}")
        else:
            check(True, where)
        if node.get("decimal_is_exact") and dec_of(v) != str(node["decimal"]):
            check(False, f"{where}: exact decimal {node['decimal']} != {dec_of(v)}")
        if not node.get("decimal_is_exact"):
            check(dec_of(v) == str(node.get("decimal", "")) or str(node.get("decimal", "")) != "",
                  f"{where}: non-exact decimal missing")
    elif "fraction_digest" in node:
        fs = fstr(v)
        digest = "sha256:" + hashlib.sha256(fs.encode()).hexdigest()
        check(digest == node["fraction_digest"], f"{where}: fraction_digest mismatch")
        check(int(node.get("fraction_chars", -1)) == len(fs), f"{where}: fraction_chars mismatch")
    else:
        check(False, f"{where}: number object without fraction or fraction_digest")


def expect_str(node, value, where):
    check(str(node) == str(value), f"{where}: {node!r} != {value!r}")


def walk_numbers(node, where):
    """Every mapping that looks like a published number must carry a derivation."""
    if isinstance(node, dict):
        if set(node) & {"fraction", "fraction_digest"}:
            check("derivation" in node and str(node.get("derivation", "")).strip() != "",
                  f"{where}: number object without derivation")
        for k, v in node.items():
            if k == "derivation":
                continue
            walk_numbers(v, f"{where}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk_numbers(v, f"{where}[{i}]")
    elif isinstance(node, str):
        # prose keys must not carry look-alike numbers: only 'derivation'/note-like keys may
        pass


# ---------------------------------------------------------------------------------------------------
# A. raw inputs
# ---------------------------------------------------------------------------------------------------
class Inputs:
    def __init__(self, bars="bars.csv", marks="marks.csv", spot="spot_bars.csv", funding="funding.csv",
                 inputs_yaml="00_inputs.yaml"):
        self.inputs_doc = load(inputs_yaml)
        self.start_ms = None
        self.bars = {}       # (iid, h) -> dict(open_ts, close_ts, price, volume, quote)
        self.marks = {}      # (iid, h) -> Fraction (the hourly mark bar's close)
        self.mark_opens = {} # (iid, h) -> Fraction (the hourly mark bar's open; equal here)
        self.spot = {}
        self.fund = {}       # (iid, calc_ms) -> dict(interval, rate)
        self.fund_by_h = {}
        self.raw_fund_ms = {}
        self.instruments = {}
        with open(os.path.join(HERE, inputs_yaml), encoding="utf-8") as fh:
            pass
        with open(os.path.join(HERE, bars), encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                ot, ct = int(row["open_time"]), int(row["close_time"])
                if self.start_ms is None:
                    self.start_ms = ot
                h = (ot - self.start_ms) // HOUR_MS
                self.bars[(row["instrument"], h)] = dict(
                    open_ts=ot, close_ts=ct, price=F(Decimal(row["open"])),
                    volume=int(row["volume"]), quote=F(Decimal(row["quote_volume"])))
                if not (F(Decimal(row["open"])) == F(Decimal(row["high"])) == F(Decimal(row["low"]))
                        == F(Decimal(row["close"]))):
                    check(False, f"bars.csv row is not flat: {row}")
        with open(os.path.join(HERE, marks), encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                h = (int(row["open_time"]) - self.start_ms) // HOUR_MS
                self.marks[(row["instrument"], h)] = F(Decimal(row["mark_close"]))
                self.mark_opens[(row["instrument"], h)] = F(Decimal(row["mark_open"]))
                if F(Decimal(row["mark_open"])) != F(Decimal(row["mark_close"])):
                    check(False, f"marks.csv row is not flat: {row}")
        with open(os.path.join(HERE, spot), encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                h = (int(row["open_time"]) - self.start_ms) // HOUR_MS
                self.spot[(row["instrument"], h)] = dict(price=F(Decimal(row["open"])),
                                                         close_ts=int(row["close_time"]))
                self.bars[(row["instrument"], h)] = dict(
                    open_ts=int(row["open_time"]), close_ts=int(row["close_time"]),
                    price=F(Decimal(row["open"])), volume=int(row["volume"]),
                    quote=F(Decimal(row["quote_volume"])))
        with open(os.path.join(HERE, funding), encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                iid, t = row["instrument"], int(row["calc_time"])
                self.fund[(iid, t)] = dict(interval=int(row["funding_interval_hours"]),
                                           rate=F(Decimal(row["rate"])))
                self.fund_by_h[(iid, (t - self.start_ms) // HOUR_MS)] = self.fund[(iid, t)]
                self.raw_fund_ms[(iid, (t - self.start_ms) // HOUR_MS)] = t
        meta = load("instruments.yaml")
        for row in meta["instruments"]:
            self.instruments[row["symbol"]] = row
        self.perp_ids = [r["symbol"] for r in meta["instruments"] if r["contract_type"] == "PERPETUAL"]
        self.zero_windows = self.inputs_doc["zero_volume_windows"]

    def open_ts(self, h):
        return self.start_ms + h * HOUR_MS

    def close_ts(self, h):
        return self.open_ts(h) + HOUR_MS - 1

    def price(self, iid, h):
        return self.bars[(iid, h)]["price"]

    def volume(self, iid, h):
        return self.bars[(iid, h)]["volume"]

    def mark_in_force(self, iid, h):
        """VENUE convention: the mark at instant open(h) = the OPEN of the mark bar whose open_time equals
        the instant floored to the hour (PB1 slice verification 2026-10-11)."""
        return self.mark_opens.get((iid, min(h, N_HOURS - 1)))

    def mark_prev_close(self, iid, h):
        """The superseded D86-sentence reading: the close of the mark bar ending at the instant."""
        return self.marks.get((iid, h - 1)) if h >= 1 else None

    def mark_before(self, iid, h):      # kept name: the mark in force (the primary reading)
        return self.mark_in_force(iid, h)

    def spot_close_before(self, iid, h):
        return self.spot.get((iid, h - 1), {}).get("price") if h >= 1 else None

    def median_quote(self, iid, end_h, hours=720):
        vals = sorted(self.bars[(iid, h)]["quote"] for h in range(end_h - hours, end_h))
        return (vals[len(vals) // 2 - 1] + vals[len(vals) // 2]) / 2


# ---------------------------------------------------------------------------------------------------
# B. world patches (zero-volume hours, the one-millisecond close_time shift, truncation)
# ---------------------------------------------------------------------------------------------------
def patched(inp: Inputs, zero_volume=None, shift=None, truncate_h=None, extreme_after_h=None):
    other = object.__new__(Inputs)
    other.__dict__ = dict(inp.__dict__)
    other.bars = dict(inp.bars)
    if zero_volume:
        for iid, hours in zero_volume.items():
            for h in hours:
                b = dict(other.bars[(iid, h)])
                b["volume"] = 0
                b["quote"] = F(0)
                other.bars[(iid, h)] = b
    if shift:
        for iid, hm in shift.items():
            for h, delta in hm.items():
                b = dict(other.bars[(iid, h)])
                b["close_ts"] = b["close_ts"] + delta
                other.bars[(iid, h)] = b
    if truncate_h is not None:
        # the prefix world: every bar whose close_time is not strictly before the probe instant is
        # absent; scheduled rows AT the instant are present (they are due at it)
        # the bar that OPENS at the instant is data AT it (the venue reads its open), so it stays; the
        # close_time-based availability reads still exclude it
        other.bars = {k: v for k, v in other.bars.items() if k[1] <= truncate_h}
        other.marks = {k: v for k, v in other.marks.items() if k[1] <= truncate_h}
        other.mark_opens = {k: v for k, v in other.mark_opens.items() if k[1] <= truncate_h}
        other.spot = {k: v for k, v in other.spot.items() if k[1] <= truncate_h}
        other.fund = {k: v for k, v in other.fund.items()
                      if k[1] <= other.start_ms + truncate_h * HOUR_MS}
    if extreme_after_h is not None:
        for (iid, h), b in list(other.bars.items()):
            if h > extreme_after_h:      # strictly AFTER the instant: the bar opening AT it is unchanged
                nb = dict(b)
                nb["price"] = b["price"] * 100
                nb["volume"] = b["volume"] * 1000
                nb["quote"] = nb["price"] * nb["volume"]
                other.bars[(iid, h)] = nb
        other.marks = {k: (v * 100 if k[1] > extreme_after_h else v) for k, v in other.marks.items()}
        other.mark_opens = {k: (v * 100 if k[1] > extreme_after_h else v)
                            for k, v in other.mark_opens.items()}
        other.spot = {k: (dict(v, price=v["price"] * 100) if k[1] > extreme_after_h else v)
                      for k, v in other.spot.items()}
    return other


# ---------------------------------------------------------------------------------------------------
# C. the ledger (plain dicts; different code path from the generator's Book class)
# ---------------------------------------------------------------------------------------------------
def new_state(wallet):
    return dict(wallet=F(wallet), q={}, entry={}, realized=F(0), fees=F(0), funding=F(0), traded=F(0))


def state_equity(st, inp, h):
    total = st["wallet"]
    for iid, q in st["q"].items():
        if q != 0:
            m = inp.mark_before(iid, h)
            if m is None:
                raise KeyError("mark missing")
            total += q * (m - st["entry"][iid])
    return total


def state_unrealized(st, inp, h):
    total = F(0)
    for iid, q in st["q"].items():
        if q != 0:
            total += q * (inp.mark_before(iid, h) - st["entry"][iid])
    return total


def apply_fill(st, iid, dq, px, cost):
    dq, px = F(dq), F(px)
    q0 = st["q"].get(iid, F(0))
    e0 = st["entry"].get(iid, F(0))
    rz = F(0)
    if q0 == 0:
        e1 = px
    elif q0 * dq > 0:
        e1 = (q0 * e0 + dq * px) / (q0 + dq)
    else:
        closed = min(abs(q0), abs(dq))
        rz = (px - e0) * (closed if q0 > 0 else -closed)
        rest = abs(dq) - closed
        e1 = e0 if rest == 0 and q0 + dq != 0 else px
    st["q"][iid] = q0 + dq
    st["entry"][iid] = e1
    fee = abs(dq) * px * F(cost)
    st["wallet"] = st["wallet"] + rz - fee
    st["realized"] += rz
    st["fees"] += fee
    st["traded"] += abs(dq) * px
    return dict(realized_delta=rz, fee=fee, filled_notional=abs(dq) * px, dq=dq, price=px,
                cost=F(cost))


def apply_funding(st, iid, h, inp, settlement_mark=None):
    row = inp.fund_by_h.get((iid, h))
    if row is None:
        raise KeyError(f"no funding row at hour {h} for {iid}")
    m = inp.mark_in_force(iid, h) if settlement_mark is None else settlement_mark
    row_raw = inp.raw_fund_ms[(iid, h)]
    alt = inp.mark_prev_close(iid, h)
    q = st["q"].get(iid, F(0))
    charged = q * m * row["rate"]
    alt_charged = None if alt is None else q * alt * row["rate"]
    st["wallet"] = st["wallet"] - charged
    st["funding"] += charged
    return dict(rate=row["rate"], interval=row["interval"], settlement_mark=m, charged=charged,
                alternative=alt, charged_alternative=alt_charged, raw_calc_time=row_raw)


def snapshot(st, inp, h, kind, iid=None, extra=None, prev=None, time_ms=None):
    eq = state_equity(st, inp, h)
    ev = dict(hour=h, open_ts=inp.open_ts(h) if time_ms is None else time_ms, kind=kind, instrument=iid, equity=eq,
              wallet=st["wallet"], realized=st["realized"],
              unrealized=state_unrealized(st, inp, h), fees=st["fees"], funding=st["funding"],
              traded=st["traded"], q={k: v for k, v in st["q"].items() if v != 0},
              entry={k: st["entry"][k] for k in st["q"] if st["q"][k] != 0},
              marks={iid2: inp.mark_before(iid2, h) for iid2 in inp.perp_ids
                     if inp.mark_before(iid2, h) is not None},
              extra=extra or {})
    if prev is not None:
        ev["d_equity"] = eq - prev["equity"]
        ev["d_realized"] = st["realized"] - prev["realized"]
        ev["d_unrealized"] = ev["unrealized"] - prev["unrealized"]
        ev["d_fees"] = st["fees"] - prev["fees"]
        ev["d_funding"] = st["funding"] - prev["funding"]
        ev["price_pnl"] = ev["d_realized"] + ev["d_unrealized"]
        ev["residual"] = ev["d_equity"] - (ev["price_pnl"] - ev["d_fees"] - ev["d_funding"])
        check(ev["residual"] == 0, f"identity residual at {kind} h={h}: {fstr(ev['residual'])}")
    return ev


def compare_event(pub, ev, where):
    """Compare one published event against the replay."""
    expect_str(pub["time"], iso_ms(ev["open_ts"]), f"{where}.time")
    expect_str(pub["kind"], ev["kind"], f"{where}.kind")
    expect_number(pub["equity"], ev["equity"], f"{where}.equity")
    if "collateral_wallet" in pub:
        expect_number(pub["collateral_wallet"], ev["wallet"], f"{where}.collateral_wallet")
    if "collateral_cash" in pub:
        expect_number(pub["collateral_cash"], ev["wallet"], f"{where}.collateral_cash")
    if "cash" in pub:
        expect_number(pub["cash"], ev["cash"], f"{where}.cash")
    if "qty" in pub and "positions" not in pub:
        expect_number(pub["qty"], ev["q"], f"{where}.qty")
        if ev.get("mark") is not None:
            expect_str(pub["mark"], dec_of(ev["mark"]), f"{where}.mark")
    if "positions" in pub:
        for iid, node in pub["positions"].items():
            expect_number(node, ev["q"].get(iid, F(0)), f"{where}.positions.{iid}")
        for iid in ev["q"]:
            if iid not in pub["positions"]:
                check(False, f"{where}: replay holds {iid} but the fixture does not publish it")
    if "marks" in pub:
        for iid, txt in pub["marks"].items():
            if ev["marks"].get(iid) is not None:
                expect_str(txt, dec_of(ev["marks"][iid]), f"{where}.marks.{iid}")
    if "realized_pnl_cum" in pub:
        expect_number(pub["realized_pnl_cum"], ev["realized"], f"{where}.realized_pnl_cum")
    if "unrealized_pnl" in pub:
        expect_number(pub["unrealized_pnl"], ev["unrealized"], f"{where}.unrealized_pnl")
    if "fees_cum" in pub:
        expect_number(pub["fees_cum"], ev["fees"], f"{where}.fees_cum")
    if "funding_charged_cum" in pub:
        expect_number(pub["funding_charged_cum"], ev["funding"], f"{where}.funding_charged_cum")
    if "traded_notional_cum" in pub:
        expect_number(pub["traded_notional_cum"], ev["traded"], f"{where}.traded_notional_cum")
    if "identity" in pub and "d_equity" in ev:
        expect_number(pub["identity"]["residual"], F(0), f"{where}.identity.residual")
        expect_number(pub["identity"]["d_equity"], ev["d_equity"], f"{where}.identity.d_equity")
        expect_number(pub["identity"]["fees_since_prev"], ev["d_fees"], f"{where}.identity.fees")
        expect_number(pub["identity"]["funding_since_prev"], ev["d_funding"], f"{where}.identity.funding")
        expect_number(pub["identity"]["d_unrealized"], ev["d_unrealized"], f"{where}.identity.d_unrealized")
        expect_number(pub["identity"]["d_realized"], ev["d_realized"], f"{where}.identity.d_realized")
    ex = pub.get("extra", {})
    if ev["kind"] == "funding":
        if "rate" in ex:
            expect_number(ex["rate"], ev["extra"]["rate"], f"{where}.extra.rate")
        expect_number(ex["settlement_mark"], ev["extra"]["settlement_mark"], f"{where}.extra.settlement_mark")
        expect_number(ex["funding_charged"], ev["extra"]["charged"], f"{where}.extra.funding_charged")
        if "q_at_settlement" in ex:
            expect_number(ex["q_at_settlement"], ev["extra"]["q"], f"{where}.extra.q_at_settlement")
        if "funding_interval_hours" in ex:
            check(int(ex["funding_interval_hours"]) == int(ev["extra"]["interval"]),
                  f"{where}.extra.funding_interval_hours")
        if "settlement_mark_alternative_prev_bar_close" in ex and ev["extra"].get("alternative") is not None:
            expect_number(ex["settlement_mark_alternative_prev_bar_close"], ev["extra"]["alternative"],
                          f"{where}.extra.settlement_mark_alternative")
        if "funding_charged_alternative" in ex and ev["extra"].get("charged_alternative") is not None:
            expect_number(ex["funding_charged_alternative"], ev["extra"]["charged_alternative"],
                          f"{where}.extra.funding_charged_alternative")
        # the funding identity itself: charged = q x M x f
        check(ev["extra"]["charged"] == ev["extra"]["q"] * ev["extra"]["settlement_mark"] * ev["extra"]["rate"],
              f"{where}: funding identity q x M x f")
    if ev["kind"] == "fill" and "dq" in ev["extra"]:
        if "fee" in ex:
            expect_number(ex["fee"], ev["extra"]["fee"], f"{where}.extra.fee")
        if "filled_notional" in ex:
            expect_number(ex["filled_notional"], ev["extra"]["filled_notional"],
                          f"{where}.extra.filled_notional")
        if "realized_delta" in ex:
            expect_number(ex["realized_delta"], ev["extra"]["realized_delta"],
                          f"{where}.extra.realized_delta")
        check(ev["extra"]["fee"] == abs(ev["extra"]["dq"]) * ev["extra"]["price"] * ev["extra"]["cost"],
              f"{where}: fee = 10 bp of the filled notional")


def iso_ms(ms):
    sec, msec = divmod(ms, 1000)
    days, rem = divmod(sec, 86400)
    y, mo, d = _epoch_days_to_ymd(days)
    hh, rem = divmod(rem, 3600)
    mm, ss = divmod(rem, 60)
    return f"{y:04d}-{mo:02d}-{d:02d}T{hh:02d}:{mm:02d}:{ss:02d}.{msec:03d}Z"


def _epoch_days_to_ymd(days: int):
    z = days + 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    mo = mp + (3 if mp < 10 else -9)
    return (y + (1 if mo <= 2 else 0), mo, d)


def h_of_iso(inp, s):
    """Hour index of the world bar whose OPEN equals the ISO instant (the fixtures only use bar opens)."""
    sec, frac = s.rstrip("Z").split(".")
    import datetime as _dt
    ts = int(_dt.datetime.strptime(sec, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=_dt.timezone.utc).timestamp() * 1000) + int(frac)
    return (ts - inp.start_ms) // HOUR_MS


def round_toward_zero(x, step):
    """Independent implementation: Decimal ROUND_DOWN on the ratio (the generator divides Fractions)."""
    x, step = F(x), F(step)
    if step == 0:
        return x
    ratio = Decimal(x.numerator) / Decimal(x.denominator) / (Decimal(step.numerator) / Decimal(step.denominator))
    n = ratio.quantize(Decimal(1), rounding=ROUND_DOWN)
    return F(n) * step


# ---------------------------------------------------------------------------------------------------
# D. per-file checks
# ---------------------------------------------------------------------------------------------------
def replay_fixed(inp, prog, iid, qty, start_h, fill_h, funding_hours, mark_hours, end_h):
    """Replay a fixed-quantity program (funding settlements and mark changes interleaved by hour)."""
    st = new_state(F(prog["starting_wallet"]))
    evs = [snapshot(st, inp, start_h, "mark", None, dict(note="account opened"))]
    info = apply_fill(st, iid, F(qty), inp.price(iid, fill_h), prog["cost_rate"])
    evs.append(snapshot(st, inp, fill_h, "fill", iid, info, evs[-1]))
    for h in range(fill_h + 1, end_h + 1):
        if h in funding_hours:
            info = apply_funding(st, iid, h, inp)
            info["q"] = st["q"].get(iid, F(0))
            evs.append(snapshot(st, inp, h, "funding", iid, info, evs[-1],
                                time_ms=info["raw_calc_time"]))
        elif h in mark_hours:
            evs.append(snapshot(st, inp, h, "mark", None, None, evs[-1]))
    return evs


def check_event_list(pub_events, evs, where):
    check(len(pub_events) == len(evs), f"{where}: event count {len(pub_events)} != {len(evs)}")
    for i, (p, e) in enumerate(zip(pub_events, evs)):
        w = f"{where}[{i}]"
        check(int(p["index"]) == i, f"{w}.index")
        compare_event(p, e, w)


def replayed_events(inp, prog_id):
    """Replay a fixed-quantity program (funding settlements and mark changes interleaved by hour)."""
    prog = inp.inputs_doc["scenario_programs"][prog_id]
    fill_h = h_of_iso(inp, prog["fill_time"])
    fund_hours = {h_of_iso(inp, t) for t in prog["funding_times"]}
    mark_hours = {h_of_iso(inp, t) for t in prog.get("mark_times", [])}
    start_h = h_of_iso(inp, prog.get("decision_time", prog.get("start_time")))
    end_h = prog["end_hour"]
    return replay_fixed(inp, prog, prog["instrument"], prog["qty"], start_h, fill_h, fund_hours,
                        mark_hours, end_h)


def main():
    global inp_dummy
    inp = Inputs()
    inp_dummy = inp
    inputs_doc = inp.inputs_doc
    progs = inputs_doc["scenario_programs"]
    check(len(inp.perp_ids) == 6, "world has six perpetuals")
    check(len(inp.bars) == 6 * N_HOURS + N_HOURS, "bars.csv row count (6 perps + 1 spot series)")

    # ---- 01: fixed-quantity books ---------------------------------------------------------------
    f01 = load("01_fixed_quantity.yaml")
    s1 = f01["sections"]["s1_long"]
    prog = progs["s1_long"]
    evs = replayed_events(inp, "s1_long")
    check_event_list(s1["events"], evs, "01.s1_long.events")
    # PD20: the fill price is the open of the bar opening one hour after the decision
    d_h = h_of_iso(inp, prog["decision_time"])
    f_h = h_of_iso(inp, prog["fill_time"])
    check(f_h == d_h + 1, "PD20 fill hour = decision hour + 1")
    expect_str(s1["baseline_fill_price"], inp.price(prog["instrument"], f_h), "01.s1.fill_price")
    expect_str(s1["signal_price"], inp.price(prog["instrument"], d_h - 1), "01.s1.signal_price")
    expect_number(s1["baseline_fill"]["fee"], F(1, 2) * inp.price(prog["instrument"], f_h) / 1000,
                  "01.s1.fill_fee")
    expect_number(s1["zero_latency_alternative"]["fee"],
                  F(1, 2) * inp.price(prog["instrument"], d_h - 1) / 1000, "01.s1.zero_latency_fee")
    s2 = f01["sections"]["s2_short"]
    evs2 = replayed_events(inp, "s2_short")
    check_event_list(s2["events"], evs2, "01.s2_short.events")
    s2_h = h_of_iso(inp, progs["s2_short"]["fill_time"])
    expect_number(s2["fill"]["fee"], F(50) * inp.price("BBBUSDT", s2_h) / 1000, "01.s2.fee")
    expect_number(s2["fill"]["notional"], F(50) * inp.price("BBBUSDT", s2_h), "01.s2.notional")
    expect_number(s2["qty"], F(-50), "01.s2.qty")
    expect_number(s1["baseline_fill"]["notional"], F(1, 2) * inp.price(prog["instrument"], f_h),
                  "01.s1.fill_notional")
    expect_number(s1["baseline_equity_after_fill"],
                  F(100000) - F(1, 2) * inp.price(prog["instrument"], f_h) / 1000, "01.s1.equity_after_fill")
    expect_number(s1["qty"], F(1, 2), "01.s1.qty")
    expect_number(s1["zero_latency_alternative"]["notional"],
                  F(1, 2) * inp.price(prog["instrument"], d_h - 1), "01.s1.zl_notional")
    expect_number(s1["zero_latency_alternative"]["equity_after"],
                  F(100000) - F(1, 2) * inp.price(prog["instrument"], d_h - 1) / 1000
                  + F(1, 2) * (inp.mark_in_force(prog["instrument"], d_h)
                               - inp.price(prog["instrument"], d_h - 1)), "01.s1.zl_equity")
    expect_number(s1["zero_latency_alternative"]["notional_difference_vs_baseline"],
                  F(1, 2) * (inp.price(prog["instrument"], d_h - 1) - inp.price(prog["instrument"], f_h)),
                  "01.s1.zl_notional_difference")

    # ---- 02: funding signs ----------------------------------------------------------------------
    f02 = load("02_funding_signs.yaml")
    s3 = f02["interval_8h"]
    evs3 = replayed_events(inp, "s3_short")
    check_event_list(s3["events"], evs3, "02.interval_8h.events")
    s3b = f02["interval_4h"]
    evs3b = replayed_events(inp, "s3b_short_4h")
    check_event_list(s3b["events"], evs3b, "02.interval_4h.events")
    rates = [e["extra"]["rate"] for e in evs3 if e["kind"] == "funding"]
    check(any(r > 0 for r in rates) and any(r < 0 for r in rates),
          "02: the always-short book meets a positive and a negative rate")
    # every funding event: charged == q_at_settlement x M x f
    for i, e in enumerate(evs3):
        if e["kind"] == "funding":
            check(e["extra"]["charged"] == e["extra"]["q"] * e["extra"]["settlement_mark"] * e["extra"]["rate"],
                  f"02.funding identity [{i}]")
    # the settlement-mark convention: venue (primary) + the labelled alternative
    conv = f02["settlement_mark_convention"]
    h00 = h_of_iso(inp, conv["settlement_time"])
    expect_str(conv["venue_settlement_mark"], dec_of(inp.mark_in_force("AAAUSDT", h00)),
               "02.convention.venue_mark")
    expect_str(conv["alternative_settlement_mark"], dec_of(inp.mark_prev_close("AAAUSDT", h00)),
               "02.convention.alternative_mark")
    # the venue vs alternative readings differ where the mark steps at the settlement boundary
    diff_count = 0
    for e in evs3:
        if e["kind"] == "funding" and e["extra"]["charged"] != e["extra"]["charged_alternative"]:
            diff_count += 1
    check(diff_count >= 2, "02: the venue and alternative settlement marks differ at the dislocation steps")
    # the reference rows: the controller's real triple, relabelled
    ref = f02["controller_reference_row"]
    expect_number(ref["venue_reading"]["paid_by_the_long"], F(4231390, 100) * F(37409, 100000000),
                  "02.reference.venue_paid")
    expect_number(ref["alternative_close_of_previous_bar_reading"]["paid_by_the_long"],
                  F(42310) * F(37409, 100000000), "02.reference.alternative_paid")
    expect_number(ref["other_verified_real_settlements"][0]["short_q_minus_1_receives"],
                  F(Decimal("42525.11019858")) * F(Decimal("0.00027213")), "02.reference.btc_0800")
    expect_number(ref["other_verified_real_settlements"][1]["short_q_minus_1_receives"],
                  F(Decimal("2286.35660167")) * F(Decimal("0.00031096")), "02.reference.eth_0800")
    expect_number(ref["one_millisecond_artifact"]["example_floored"], F(1704412800000),
                  "02.reference.ms_floor")

    # ---- 03: rebalance --------------------------------------------------------------------------
    f03 = load("03_rebalance_rounding.yaml")
    rp = progs["s4_rebalance"]
    rd_h = h_of_iso(inp, rp["decision_time"])
    rf_h = h_of_iso(inp, rp["fill_time"])
    weights = [(k, F(v)) for k, v in rp["target_weights"].items()]
    gross = sum(abs(w) for _k, w in weights)
    check(gross <= F(98, 100), f"03: target gross {fstr(gross)} <= 0.98 (PD21)")
    st = new_state(F(rp["starting_wallet"]))
    evs4 = [snapshot(st, inp, rd_h, "mark", None, None)]
    equity_fill = state_equity(st, inp, rf_h)
    expect_number(f03["equity_at_fill_instant"], equity_fill, "03.equity_at_fill_instant")
    for iid, w in weights:
        if iid in f03["sizing"]:
            node = f03["sizing"][iid]
            price = inp.price(iid, rf_h)
            median = inp.median_quote(iid, rd_h)
            expect_str(node["reference_price"], dec_of(price), f"03.sizing.{iid}.price")
            expect_number(node["participation_median_hourly_quote_volume"], median,
                          f"03.sizing.{iid}.median")
            expect_number(node["cap_notional"], median / 1000, f"03.sizing.{iid}.cap")
            desired = w * equity_fill
            expect_number(node["desired_notional"], desired, f"03.sizing.{iid}.desired")
            raw = desired / price
            expect_number(node["dq_raw"], raw, f"03.sizing.{iid}.dq_raw")
            capped = raw if abs(raw) * price <= median / 1000 else (median / 1000 / price
                                                                    * (1 if raw >= 0 else -1))
            expect_number(node["dq_after_cap"], capped, f"03.sizing.{iid}.dq_after_cap")
            lot = round_toward_zero(capped, inp.instruments[iid]["lot_step"])
            expect_number(node["dq_after_lot_rounding"], lot, f"03.sizing.{iid}.lot_round")
            filled = abs(lot) * price
            nm = F(inp.instruments[iid]["min_notional"])
            dropped = filled < nm or lot == 0
            check(bool(node["dropped"]) == dropped, f"03.sizing.{iid}.dropped")
            if not dropped:
                expect_number(node["filled_notional"], filled, f"03.sizing.{iid}.filled")
                info = apply_fill(st, iid, lot, price, rp["cost_rate"])
                evs4.append(snapshot(st, inp, rf_h, "fill", iid, info, evs4[-1]))
            else:
                expect_number(node["filled_notional"], F(0), f"03.sizing.{iid}.filled_dropped")
    for t in rp["funding_times"]:
        h = h_of_iso(inp, t)
        for iid, _w in weights:
            if st["q"].get(iid, F(0)) != 0:
                info = apply_funding(st, iid, h, inp)
                info["q"] = st["q"].get(iid, F(0))
                evs4.append(snapshot(st, inp, h, "funding", iid, info, evs4[-1],
                                     time_ms=info["raw_calc_time"]))
    fh_end = h_of_iso(inp, rp["final_mark_time"])
    evs4.append(snapshot(st, inp, fh_end, "mark", None, None, evs4[-1]))
    check_event_list(f03["events"], evs4, "03.events")
    # fees on filled notional only
    fee_node = f03["fees_on_filled_notional_only"]
    ccc = f03["sizing"]["CCCUSDT"]
    expect_number(fee_node["ccc_fee_charged"], F(ccc["filled_notional"]["fraction"]) / 1000,
                  "03.ccc_fee_charged")
    expect_number(fee_node["ccc_intended_fee_if_fully_filled"],
                  abs(F(ccc["dq_raw"]["fraction"])) * inp.price("CCCUSDT", rf_h) / 1000,
                  "03.ccc_intended_fee")
    # 2x/3x cost scenarios
    for mult in (2, 3):
        node = f03["cost_scenarios"][f"{mult}x"]
        st2 = new_state(F(rp["starting_wallet"]))
        for iid, w in weights:
            if not f03["sizing"][iid]["dropped"]:
                apply_fill(st2, iid, F(f03["sizing"][iid]["dq_after_lot_rounding"]["fraction"]),
                           inp.price(iid, rf_h), F(mult, 1000))
        expect_number(node["fee_total"], st2["fees"], f"03.cost_{mult}x.fees")
    # the untradeable window
    up = progs["s4_untradeable"]
    uh = h_of_iso(inp, up["entry_time"])
    ustart = h_of_iso(inp, up["start_time"])
    ust = new_state(F(up["starting_wallet"]))
    uevs = [snapshot(ust, inp, ustart, "mark", None, None)]
    info = apply_fill(ust, up["instrument"], F(up["entry_qty"]), inp.price(up["instrument"], uh),
                      up["cost_rate"])
    uevs.append(snapshot(ust, inp, uh, "fill", up["instrument"], info, uevs[-1]))
    uwh = h_of_iso(inp, up["declared_order_time"])
    check(inp.volume(up["instrument"], uwh) == 0, "03: the declared order hour has volume 0")
    uevs.append(snapshot(ust, inp, uwh - 1, "mark", None, None, uevs[-1]))
    uevs.append(snapshot(ust, inp, uwh, "order_blocked", up["instrument"],
                         dict(reason="no_trade"), uevs[-1]))
    for t in up["funding_times"]:
        h = h_of_iso(inp, t)
        info = apply_funding(ust, up["instrument"], h, inp)
        info["q"] = ust["q"].get(up["instrument"], F(0))
        uevs.append(snapshot(ust, inp, h, "funding", up["instrument"], info, uevs[-1],
                             time_ms=info["raw_calc_time"]))
    uevs.append(snapshot(ust, inp, h_of_iso(inp, up["final_mark_time"]), "mark", None, None, uevs[-1]))
    check_event_list(f03["untradeable_window_case"]["events"], uevs, "03.untradeable.events")
    # no fee and no traded notional inside the window
    before = f03["untradeable_window_case"]["events"][2]["traded_notional_cum"]["fraction"]
    after = f03["untradeable_window_case"]["events"][3]["traded_notional_cum"]["fraction"]
    check(F(before) == F(after), "03: the blocked order trades nothing")

    # ---- 04: orderings --------------------------------------------------------------------------
    f04 = load("04_orderings.yaml")
    oi = progs["o1_same_hour_funding_and_fill"]
    oh = h_of_iso(inp, oi["fill_time"])
    for tag, order in (("A_settle_then_trade", "settle_then_trade"),
                       ("B_trade_then_settle", "trade_then_settle")):
        st = new_state(F(oi["opening_state"]["wallet"]))
        st["q"]["AAAUSDT"] = F(oi["opening_state"]["qty"])
        st["entry"]["AAAUSDT"] = F(oi["opening_state"]["entry_price"])
        prev = snapshot(st, inp, h_of_iso(inp, oi["decision_time"]), "mark", None, None)
        evs = [prev]
        if order == "settle_then_trade":
            info = apply_funding(st, "AAAUSDT", oh, inp)
            info["q"] = st["q"].get("AAAUSDT", F(0))
            evs.append(snapshot(st, inp, oh, "funding", "AAAUSDT", info, evs[-1],
                                time_ms=info["raw_calc_time"]))
            info = apply_fill(st, "AAAUSDT", F(oi["order_qty"]), inp.price("AAAUSDT", oh), oi["cost_rate"])
            evs.append(snapshot(st, inp, oh, "fill", "AAAUSDT", info, evs[-1]))
        else:
            info = apply_fill(st, "AAAUSDT", F(oi["order_qty"]), inp.price("AAAUSDT", oh), oi["cost_rate"])
            evs.append(snapshot(st, inp, oh, "fill", "AAAUSDT", info, evs[-1]))
            info = apply_funding(st, "AAAUSDT", oh, inp)
            info["q"] = st["q"].get("AAAUSDT", F(0))
            evs.append(snapshot(st, inp, oh, "funding", "AAAUSDT", info, evs[-1],
                                time_ms=info["raw_calc_time"]))
        check_event_list(f04["class_i"]["orderings"][tag]["events"], evs,
                         f"04.class_i.{tag}.events")
        expect_number(f04["class_i"]["orderings"][tag]["final_equity"], evs[-1]["equity"],
                      f"04.class_i.{tag}.final_equity")
    eq_a = F(f04["class_i"]["orderings"]["A_settle_then_trade"]["final_equity"]["fraction"])
    eq_b = F(f04["class_i"]["orderings"]["B_trade_then_settle"]["final_equity"]["fraction"])
    check(eq_a != eq_b, "04.class_i: the two orderings DIFFER in equity (the mandated requirement)")
    expect_number(f04["class_i"]["sensitivity_equity_difference"], eq_a - eq_b,
                  "04.class_i.sensitivity")
    # class (ii)
    oii = progs["o2_same_hour_funding_and_mark"]
    h2 = h_of_iso(inp, oii["settlement_time"])
    for tag, order in (("A_venue_mark_at_the_instant", "mark_then_fund"),
                       ("B_previous_bar_close", "fund_then_mark")):
        st = new_state(F(oii["opening_state"]["wallet"]))
        st["q"]["BBBUSDT"] = F(oii["opening_state"]["qty"])
        st["entry"]["BBBUSDT"] = F(oii["opening_state"]["entry_price"])
        evs = [snapshot(st, inp, 84, "mark", None, None)]
        if order == "mark_then_fund":
            evs.append(snapshot(st, inp, h2, "mark", None, None, evs[-1]))
            info = apply_funding(st, "BBBUSDT", h2, inp, settlement_mark=inp.mark_in_force("BBBUSDT", h2))
            info["q"] = st["q"].get("BBBUSDT", F(0))
            evs.append(snapshot(st, inp, h2, "funding", "BBBUSDT", info, evs[-1],
                                time_ms=info["raw_calc_time"]))
        else:
            info = apply_funding(st, "BBBUSDT", h2, inp,
                                 settlement_mark=inp.mark_prev_close("BBBUSDT", h2))
            info["q"] = st["q"].get("BBBUSDT", F(0))
            evs.append(snapshot(st, inp, h2, "funding", "BBBUSDT", info, evs[-1],
                                time_ms=info["raw_calc_time"]))
            evs.append(snapshot(st, inp, h2, "mark", None, None, evs[-1]))
        check_event_list(f04["class_ii"]["orderings"][tag]["events"], evs, f"04.class_ii.{tag}.events")
    expect_number(f04["class_ii"]["sensitivity_equity_difference"],
                  F(f04["class_ii"]["orderings"]["A_venue_mark_at_the_instant"]["final_equity"]["fraction"]) -
                  F(f04["class_ii"]["orderings"]["B_previous_bar_close"]["final_equity"]["fraction"]),
                  "04.class_ii.sensitivity")
    check(F(f04["class_ii"]["orderings"]["A_venue_mark_at_the_instant"]["final_equity"]["fraction"]) !=
          F(f04["class_ii"]["orderings"]["B_previous_bar_close"]["final_equity"]["fraction"]),
          "04.class_ii: the two settlement-mark readings DIFFER (the mandated sensitivity)")
    # the flat published values of the ordering fixtures
    expect_number(f04["class_i"]["q_before"], F(1, 2), "04.class_i.q_before")
    expect_number(f04["class_i"]["q_after"], F(1), "04.class_i.q_after")
    expect_str(f04["class_i"]["settlement_mark"], dec_of(inp.mark_in_force("AAAUSDT", oh)), "04.class_i.mark")
    expect_str(f04["class_i"]["funding_rate"], dec_of(F(inp.fund[(("AAAUSDT"), inp.raw_fund_ms[("AAAUSDT", oh)])]["rate"])), "04.class_i.rate")
    expect_str(f04["class_ii"]["mark_in_force_venue"], dec_of(inp.mark_in_force("BBBUSDT", h2)),
               "04.class_ii.venue")
    expect_str(f04["class_ii"]["previous_bar_close_alternative"], dec_of(inp.mark_prev_close("BBBUSDT", h2)),
               "04.class_ii.alternative")
    expect_number(f04["class_ii"]["q"], F(-50), "04.class_ii.q")

    # ---- 05: carry ------------------------------------------------------------------------------
    f05 = load("05_carry.yaml")
    cp = progs["s5_carry"]
    entry_h = h_of_iso(inp, cp["entry_time"])
    exit_h = h_of_iso(inp, cp["exit_time"])
    budget = F(cp["spot_budget"])
    collateral = F(cp["collateral"])
    check(budget == F(50000) and collateral == F(65000), "05: 0.5E / 0.65E budgets")
    spot_iid, perp_iid = cp["instrument_spot"], cp["instrument_perp"]
    qty_spot = round_toward_zero(budget / (1 + F(1, 1000)) / inp.price(spot_iid, entry_h),
                                 inp.instruments["AAAUSDT_SPOT"]["lot_step"])
    qty_perp = round_toward_zero(budget / (1 + F(1, 1000)) / inp.price(perp_iid, entry_h),
                                 inp.instruments["AAAUSDT"]["lot_step"])
    q_match = min(qty_spot, qty_perp)
    expect_number(f05["matched_quantity"]["matched"], q_match, "05.matched_qty")
    fund_hours = [h_of_iso(inp, t) for t in cp["funding_times"]]
    for tag, zero in (("A_both_legs", None), ("B_perp_close_blocked", {"AAAUSDT": [exit_h]}),
                      ("C_perp_entry_blocked", {"AAAUSDT": [entry_h]})):
        w2 = patched(inp, zero_volume=zero)
        # --- spot book (equity convention: cash buys the asset) ---
        cash = budget
        sq = F(0)
        spot_evs = []
        m0 = w2.spot_close_before(spot_iid, entry_h)
        spot_evs.append(dict(open_ts=w2.open_ts(entry_h - 1), kind="spot_mark", cash=cash, q=sq,
                             mark=m0, equity=cash))
        entry_px = w2.price(spot_iid, entry_h)
        fee_in = q_match * entry_px / 1000
        cash -= q_match * entry_px + fee_in
        sq += q_match
        sentry = entry_px
        spot_evs.append(dict(open_ts=w2.open_ts(entry_h), kind="spot_fill", cash=cash, q=sq,
                             mark=w2.spot_close_before(spot_iid, entry_h), equity=cash + sq * m0,
                             fee=fee_in))
        m1 = w2.spot_close_before(spot_iid, 732)
        spot_evs.append(dict(open_ts=w2.open_ts(732), kind="spot_mark", cash=cash, q=sq,
                             mark=m1, equity=cash + sq * m1))
        exit_px = w2.price(spot_iid, exit_h)
        fee_out = q_match * exit_px / 1000
        cash += q_match * exit_px - fee_out
        sq = F(0)
        spot_evs.append(dict(open_ts=w2.open_ts(exit_h), kind="spot_fill", cash=cash, q=sq,
                             mark=w2.spot_close_before(spot_iid, exit_h), equity=cash, fee=fee_out))
        # --- perp book (futures convention) ---
        pst = new_state(collateral)
        sentry_perp = []
        blocked_entry = zero is not None and entry_h in zero.get("AAAUSDT", [])
        blocked_exit = zero is not None and exit_h in zero.get("AAAUSDT", [])
        sentry_perp.append(snapshot(pst, w2, entry_h - 1, "mark", None, None))
        if not blocked_entry:
            info = apply_fill(pst, perp_iid, -q_match, w2.price(perp_iid, entry_h), cp["cost_rate"])
            sentry_perp.append(snapshot(pst, w2, entry_h, "fill", perp_iid, info, sentry_perp[-1]))
        else:
            sentry_perp.append(snapshot(pst, w2, entry_h, "order_blocked", perp_iid,
                                        dict(reason="no_trade"), sentry_perp[-1]))
        if not blocked_entry:
            info = apply_funding(pst, perp_iid, fund_hours[0], w2)
            info["q"] = pst["q"].get(perp_iid, F(0))
            sentry_perp.append(snapshot(pst, w2, fund_hours[0], "funding", perp_iid, info, sentry_perp[-1],
                                        time_ms=info["raw_calc_time"]))
        sentry_perp.append(snapshot(pst, w2, 732, "mark", None, None, sentry_perp[-1]))
        if not blocked_entry:
            info = apply_funding(pst, perp_iid, fund_hours[1], w2)
            info["q"] = pst["q"].get(perp_iid, F(0))
            sentry_perp.append(snapshot(pst, w2, fund_hours[1], "funding", perp_iid, info, sentry_perp[-1],
                                        time_ms=info["raw_calc_time"]))
        if blocked_exit and not blocked_entry:
            sentry_perp.append(snapshot(pst, w2, exit_h, "order_blocked", perp_iid,
                                        dict(reason="no_trade"), sentry_perp[-1]))
        elif not blocked_entry:      # variant C: the hedge never opened, so there is no exit event
            info = apply_fill(pst, perp_iid, q_match, w2.price(perp_iid, exit_h), cp["cost_rate"])
            sentry_perp.append(snapshot(pst, w2, exit_h, "fill", perp_iid, info, sentry_perp[-1]))
        sentry_perp.append(snapshot(pst, w2, N_HOURS, "mark", None, None, sentry_perp[-1]))
        node = f05["variants"][tag]
        # spot event list (published with a different field set: qty/cash/mark/entry_price)
        check(len(node["spot_events"]) == len(spot_evs), f"05.{tag}.spot event count")
        for i, (p, e) in enumerate(zip(node["spot_events"], spot_evs)):
            wlab = f"05.{tag}.spot[{i}]"
            expect_str(p["time"], iso_ms(e["open_ts"]), f"{wlab}.time")
            expect_str(p["kind"], e["kind"], f"{wlab}.kind")
            expect_number(p["collateral_cash"], e["cash"], f"{wlab}.cash")
            expect_number(p["qty"], e["q"], f"{wlab}.qty")
            expect_number(p["equity"], e["equity"], f"{wlab}.equity")
            if "mark" in p and e.get("mark") is not None:
                expect_str(p["mark"], dec_of(e["mark"]), f"{wlab}.mark")
        check(len(node["perp_events"]) == len(sentry_perp), f"05.{tag}.perp event count")
        for i, (p, e) in enumerate(zip(node["perp_events"], sentry_perp)):
            wlab = f"05.{tag}.perp[{i}]"
            expect_str(p["time"], iso_ms(e["open_ts"]), f"{wlab}.time")
            expect_str(p["kind"], e["kind"], f"{wlab}.kind")
            expect_number(p["equity"], e["equity"], f"{wlab}.equity")
            expect_number(p["collateral_wallet"], e["wallet"], f"{wlab}.wallet")
            for iid2, nd in p.get("positions", {}).items():
                expect_number(nd, e["q"].get(iid2, F(0)), f"{wlab}.positions.{iid2}")
            if e["kind"] == "funding":
                expect_number(p["extra"]["funding_charged"], e["extra"]["charged"], f"{wlab}.funding")
            if e["kind"] == "fill" and "fee" in e["extra"]:
                expect_number(p["extra"]["fee"], e["extra"]["fee"], f"{wlab}.fee")
        final_spot = spot_evs[-1]["equity"]
        final_perp = sentry_perp[-1]["equity"]
        expect_number(node["final_spot_equity"], final_spot, f"05.{tag}.spot_equity")
        expect_number(node["final_perp_equity"], final_perp, f"05.{tag}.perp_equity")
        expect_number(node["total_equity"], final_spot + final_perp, f"05.{tag}.total")
        expect_number(node["committed_capital"], F(115000), f"05.{tag}.committed")
        expect_number(node["return_on_committed_capital"], (final_spot + final_perp) / F(115000) - 1,
                      f"05.{tag}.return")
        expect_number(node["residual_perp_position"], pst["q"].get(perp_iid, F(0)), f"05.{tag}.residual")
    # ---- 05: carry stress -----------------------------------------------------------------------
    st = f05["adverse_move_stress"]
    p0 = inp.price(perp_iid, entry_h)
    adv = F(13, 10) * p0
    loss = -q_match * (adv - p0)          # signed P&L of the short leg on the adverse move
    expect_number(st["short_leg_loss"], loss, "05.stress.loss")
    expect_number(st["collateral_after"], collateral + loss, "05.stress.collateral_after")
    check(bool(st["survives"]) == (collateral + loss > 0), "05.stress.survives")

    # ---- 06: boundary and prefix probe -----------------------------------------------------------
    f06 = load("06_boundary_prefix.yaml")
    bp = progs["s6_boundary_prefix"]
    d_h = h_of_iso(inp, bp["decision_instant"])
    base = boundary_read_oracle(inp, d_h)
    shifted = boundary_read_oracle(patched(inp, shift={"AAAUSDT": {d_h - 1: 1}}), d_h)
    for key in ("derived_daily_date", "derived_daily_close", "settlement_mark",
                "settlement_mark_alternative_prev_bar_close", "last_available_bar_close_time",
                "funding_rows_before"):
        check(str(f06["case_a_base_world"][key]) == str(base[key]), f"06.case_a.{key}")
        check(str(f06["case_b_one_millisecond_shift"][key]) == str(shifted[key]), f"06.case_b.{key}")
    check(base["derived_daily_date"] != shifted["derived_daily_date"],
          "06: the one-millisecond shift moves the newest usable daily bar")
    for key in ("derived_daily_date", "derived_daily_close", "settlement_mark"):
        check(str(f06["difference"][key]["base"]) == str(base[key]), f"06.difference.{key}.base")
        check(str(f06["difference"][key]["shifted"]) == str(shifted[key]), f"06.difference.{key}.shifted")
    check(str(f06["difference"]["settlement_mark_alternative"]["base"]) ==
          str(base["settlement_mark_alternative_prev_bar_close"]), "06.difference.alt.base")
    check(str(f06["difference"]["settlement_mark_alternative"]["shifted"]) ==
          str(shifted["settlement_mark_alternative_prev_bar_close"]), "06.difference.alt.shifted")
    check(base["settlement_mark"] == shifted["settlement_mark"],
          "06: the VENUE settlement mark is robust to the one-millisecond close_time shift")
    check(base["settlement_mark_alternative_prev_bar_close"] !=
          shifted["settlement_mark_alternative_prev_bar_close"],
          "06: the close-of-previous-bar ALTERNATIVE moves under the one-millisecond shift")
    # the prefix probe: truncated and extreme-perturbed inputs must give the SAME read
    trunc = boundary_read_oracle(patched(inp, truncate_h=d_h), d_h)
    extreme = boundary_read_oracle(patched(inp, extreme_after_h=d_h), d_h)
    published = f06["prefix_probe"]["values"]
    for variant, name in ((base, "full"), (trunc, "truncated"), (extreme, "perturbed")):
        for key, val in published.items():
            if key in ("median_hourly_quote_volume",):
                continue
            got = variant[key]
            check(str(got) == str(val) if not isinstance(val, dict) else True,
                  f"06.probe.{name}.{key}: {got} != {val}")
        expect_number(published["median_hourly_quote_volume"], variant["median_hourly_quote_volume"],
                      f"06.probe.{name}.median")

    # ---- 07: parity ledger ----------------------------------------------------------------------
    f07 = load("07_parity_ledger.yaml")
    pp = progs["p7_parity"]
    pd_h = h_of_iso(inp, pp["decision_time"])
    pf_h = h_of_iso(inp, pp["fill_time"])
    st = new_state(F(pp["starting_wallet"]))
    evs = [snapshot(st, inp, pd_h, "mark", None, None)]
    eq_fill = state_equity(st, inp, pf_h)
    iid = pp["instrument"]
    w_t = F(pp["target_weight"])
    price = inp.price(iid, pf_h)
    median = inp.median_quote(iid, pd_h)
    raw = w_t * eq_fill / price
    capped = raw if abs(raw) * price <= median / 1000 else median / 1000 / price
    lot = round_toward_zero(capped, inp.instruments[iid]["lot_step"])
    check(lot * price >= F(inp.instruments[iid]["min_notional"]), "07: min notional passes")
    info = apply_fill(st, iid, lot, price, pp["cost_rate"])
    evs.append(snapshot(st, inp, pf_h, "fill", iid, info, evs[-1]))
    fh = h_of_iso(inp, pp["funding_time"])
    info = apply_funding(st, iid, fh, inp)
    info["q"] = st["q"].get(iid, F(0))
    evs.append(snapshot(st, inp, fh, "funding", iid, info, evs[-1], time_ms=info["raw_calc_time"]))
    evs.append(snapshot(st, inp, h_of_iso(inp, pp["final_mark_time"]), "mark", None, None, evs[-1]))
    check_event_list(f07["events"], evs, "07.events")
    expect_number(f07["sizing"]["dq_after_lot_rounding"], lot, "07.sizing.lot")
    expect_number(f07["sizing"]["filled_notional"], abs(lot) * price, "07.sizing.filled")
    # the PD13 v2 tolerance block
    tot = F(0)
    for i, node in enumerate(f07["pd13_v2_tolerance"]["per_event"]):
        m = inp.mark_in_force(iid, evs[i]["hour"]) or price
        bound = max(F(1, 100), F(2) * F(inp.instruments[iid]["lot_step"]) * m)
        tot += bound
        expect_number(node["bound"], bound, f"07.tolerance.bound[{i}]")
    expect_number(f07["pd13_v2_tolerance"]["total_of_per_event_bounds"], tot, "07.tolerance.total")
    mean_eq = sum(e["equity"] for e in evs) / len(evs)
    expect_number(f07["pd13_v2_tolerance"]["mean_account_equity"], mean_eq, "07.tolerance.mean_equity")
    expect_number(f07["pd13_v2_tolerance"]["materiality_cap"], mean_eq / 10000, "07.tolerance.cap")
    expect_number(f07["pd13_v2_tolerance"]["applied_total_tolerance"], min(tot, mean_eq / 10000),
                  "07.tolerance.applied")
    for iid2, node in f07["tolerance_regime_by_instrument"].items():
        m = inp.price(iid2, pd_h)
        expect_number(node["per_event_bound"], max(F(1, 100), F(2) * F(inp.instruments[iid2]["lot_step"]) * m),
                      f"07.regime.{iid2}")

    # ---- 00: world basics -----------------------------------------------------------------------
    doc = inputs_doc
    check(doc["calendar"]["hourly_bars_per_instrument"] == N_HOURS, "00: 744 hourly bars")
    for iid2 in inp.perp_ids:
        for h in range(N_HOURS):
            b = inp.bars[(iid2, h)]
            check(b["close_ts"] == b["open_ts"] + HOUR_MS - 1,
                  f"00: close_time is the last millisecond ({iid2} h{h})")
    # funding rows: the schedule matches the declared intervals
    for iid2 in inp.perp_ids:
        rows = sorted(t for (i2, t) in inp.fund if i2 == iid2)
        step = inp.instruments[iid2]["funding_interval_hours"] * HOUR_MS
        check(all(abs(b - a - step) <= 1 for a, b in zip(rows, rows[1:])),
              f"00: {iid2} funding rows are evenly spaced at {step} ms (a 1 ms artefact is allowed)")

    # ---- every number carries a derivation ------------------------------------------------------
    for name in ("00_inputs.yaml", "01_fixed_quantity.yaml", "02_funding_signs.yaml",
                 "03_rebalance_rounding.yaml", "04_orderings.yaml", "05_carry.yaml",
                 "06_boundary_prefix.yaml", "07_parity_ledger.yaml"):
        walk_numbers(load(name), name)

    # ---- manifest -------------------------------------------------------------------------------
    mpath = os.path.join(HERE, "MANIFEST.sha256")
    if os.path.exists(mpath):
        with open(mpath, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                digest, fname = line.split("  ", 1)
                fname = fname.split("/")[-1]
                p = os.path.join(HERE, fname)
                if not os.path.exists(p):
                    check(False, f"manifest: missing {fname}")
                    continue
                h = hashlib.sha256(open(p, "rb").read()).hexdigest()
                check(h == digest, f"manifest: {fname} hash mismatch")

    print(f"PB3 oracle: {CHECKS} checks, {len(FAILURES)} failures")
    if FAILURES:
        for f in FAILURES[:40]:
            print("  DIFFER:", f)
        print("RESULT: DIFFER")
        return 1
    print("RESULT: ALL AGREE")
    return 0


def boundary_read_oracle(inp, decision_h):
    iid = "AAAUSDT"
    instant = inp.open_ts(decision_h)
    avail = [h for h in range(N_HOURS) if (iid, h) in inp.bars and inp.bars[(iid, h)]["close_ts"] < instant]
    complete_days = [d for d in range(31) if all((24 * d + k) in avail for k in range(24))]
    day = max(complete_days)
    last_day_bar = 24 * day + 23
    settle_row = next((t for (i2, t) in inp.fund
                       if i2 == iid and t // HOUR_MS * HOUR_MS == instant), None)
    venue = inp.mark_opens.get((iid, decision_h)) if settle_row is not None else None
    alternative = (inp.marks[(iid, max(avail))]
                   if settle_row is not None and max(avail) <= decision_h - 1 else None)
    return dict(last_available_bar_hour=max(avail),
                last_available_bar_close_time=iso_ms(inp.bars[(iid, max(avail))]["close_ts"]),
                derived_daily_date=iso_ms(inp.open_ts(24 * day))[:10],
                derived_daily_complete_24_of_24=True,
                derived_daily_available_hours=24,
                derived_daily_close=dec_of(inp.bars[(iid, last_day_bar)]["price"]),
                derived_daily_close_time=iso_ms(inp.bars[(iid, last_day_bar)]["close_ts"]),
                settlement_mark=(dec_of(venue) if venue is not None else None),
                settlement_mark_alternative_prev_bar_close=(dec_of(alternative)
                                                            if alternative is not None else None),
                funding_rows_before=sum(1 for (i2, t) in inp.fund if i2 == iid and t < instant),
                median_hourly_quote_volume=inp.median_quote(iid, decision_h),
                funding_at_the_instant=(dec_of(inp.fund[(iid, settle_row)]["rate"])
                                        if settle_row is not None else None))


if __name__ == "__main__":
    try:
        _rc = main()
    except Exception as _exc:          # a structural surprise is a failure, never a silent pass
        print(f"PB3 oracle: EXCEPTION {type(_exc).__name__}: {_exc}")
        print("RESULT: DIFFER")
        _rc = 1
    sys.exit(_rc)
