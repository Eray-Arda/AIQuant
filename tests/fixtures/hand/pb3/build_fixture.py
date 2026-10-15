#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""GENERATOR of the PB3 hand fixtures (tests/fixtures/hand/pb3/).

Independent fixture author for AI Quant Phase 0B work package PB3 (the crypto perpetual ledger,
[G p.17, p.19]): the expected values below were derived BY HAND-STYLE ARITHMETIC (exact Fractions)
from [G] = docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf pages 8, 9, 16, 17,
18, 19 and from docs/plan_phase0b.md (PD9, PD10, PD13 v2, PD16 v2, PD20, PD21, PD24, PD27),
docs/decision_log.md D83-D88 and specs/crypto_spec.yaml (authored against DRAFT_v1; now FROZEN_v3 --
the cited leaves are unchanged by the D105 freeze and the v2 + v3 additive amendments), BEFORE any PB3
production code exists ([G p.8] "Calculate the answers by hand and store them independently of the
production implementation").  No file under src/ was read; no project code is imported.  Fictional
instruments, synthetic prices, the REAL UTC calendar (24/7).

This script is the GENERATOR.  tests/fixtures/hand/pb3/verify_oracle.py is a SEPARATE implementation
that re-derives every published number from the raw CSV/YAML inputs; the two share no code.

Run:  python3 build_fixture.py    (writes bars.csv, marks.csv, spot_bars.csv, funding.csv,
                                   instruments.yaml, 00-07*.yaml)
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
from decimal import Decimal, getcontext, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
getcontext().prec = 120

# ---------------------------------------------------------------------------------------------------
# A. world timeline (REAL UTC days; 24/7; Binance convention close_time = last millisecond, D86)
# ---------------------------------------------------------------------------------------------------
START_MS = 1785456000000            # 2026-07-31T00:00:00.000Z (verified epoch ms)
HOUR_MS = 3600000
N_DAYS = 31                         # 2026-07-31 .. 2026-08-30 inclusive (744 hourly bars)
N_HOURS = N_DAYS * 24               # 744
WORLD_END_MS = START_MS + N_HOURS * HOUR_MS - 1     # 2026-08-30T23:59:59.999Z

# The 30-completed-day (720-hour) participation window (PD27) ending at the 2026-08-30T00:00Z
# decision instant is complete: hours 0..719 = 2026-07-31T00:00 .. 2026-08-29T23:00.
WINDOW_DECISION_HOUR = 24 * 30      # h720 = 2026-08-30T00:00:00.000Z
PARTICIPATION_WINDOW_HOURS = 24 * 30


def hour_open_ms(h: int) -> int:
    return START_MS + h * HOUR_MS


def close_time_ms(h: int) -> int:
    return hour_open_ms(h) + HOUR_MS - 1


def iso(ms: int) -> str:
    # deterministic UTC ISO-8601 with milliseconds, no external clock
    sec, msec = divmod(ms, 1000)
    days, rem = divmod(sec, 86400)
    y, mo, d = epoch_days_to_ymd(days)
    hh, rem = divmod(rem, 3600)
    mm, ss = divmod(rem, 60)
    return f"{y:04d}-{mo:02d}-{d:02d}T{hh:02d}:{mm:02d}:{ss:02d}.{msec:03d}Z"


def epoch_days_to_ymd(days: int):
    # civil-from-days (Howard Hinnant's algorithm), no datetime library needed for determinism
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


def day_of(h: int) -> int:
    return h // 24


def date_of_day(d: int) -> str:
    return iso(hour_open_ms(24 * d))[:10]


# ---------------------------------------------------------------------------------------------------
# B. instruments (metadata; multiplier 1, linear stablecoin-margined perpetual, PB2 table contract)
# ---------------------------------------------------------------------------------------------------
# trade/mark price paths: list of (hour_index, price_string); the price holds from that hour on.
INSTRUMENTS = [
    dict(id="AAAUSDT", base="AAA", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="0.001", tick_size="0.1",
         min_notional="100.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=2500, role="8h-funding workhorse: fixed-quantity books, funding signs, dislocation day",
         trade=[(0, "42000.00"), (24, "41600.00"), (48, "42000.00"), (192, "41000.00"),
                (216, "42000.00"), (480, "42310.00"), (648, "41500.00"), (696, "42000.00")],
         mark=[(0, "42000.00"), (24, "41600.00"), (48, "42000.00"), (192, "42500.00"),
               (216, "42000.00"), (480, "42310.00"), (648, "41500.00"), (696, "42000.00"),
               (719, "42310.00")],
         ),
    dict(id="BBBUSDT", base="BBB", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="0.01", tick_size="0.01",
         min_notional="50.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=30000, role="fixed-quantity short book; negative funding rate; min-notional drop; "
                            "class-(ii) venue-vs-alternative settlement-mark step at 2026-08-03T16:00",
         trade=[(0, "1800.00"), (72, "1850.00"), (84, "1800.00"), (96, "1820.00"), (216, "1800.00")],
         mark=[(0, "1800.00"), (72, "1850.00"), (84, "1800.00"), (88, "1810.00"), (96, "1820.00"),
               (216, "1800.00")],
         ),
    dict(id="CCCUSDT", base="CCC", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="0.1", tick_size="0.01",
         min_notional="20.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=200000, role="flat price; participation-capped partial fill (the cap binds)",
         trade=[(0, "120.00")], mark=[(0, "120.00")],
         ),
    dict(id="DDDUSDT", base="DDD", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="1", tick_size="0.001",
         min_notional="10.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=50000000, role="cheap coin: lot-rounding remainder, untradeable window (day 9)",
         trade=[(0, "2.00")], mark=[(0, "2.00")],
         ),
    dict(id="EEEUSDT", base="EEE", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="0.001", tick_size="0.0001",
         min_notional="5.00", funding_interval_hours=4, onboard="2026-01-01T00:00:00.000Z",
         volume=40000000, role="4h funding interval; PD13 $0.01 tolerance branch; parity ledger",
         trade=[(0, "2.5000"), (192, "2.6000")], mark=[(0, "2.5000"), (192, "2.6000")],
         ),
    dict(id="FFFUSDC", base="FFF", quote="USDC", settle="USDC", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="1", tick_size="0.0001",
         min_notional="10.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=20000000, role="USDC-margined variant (PD28: ranked at par, convention disclosed)",
         trade=[(0, "5.0000")], mark=[(0, "5.0000")],
         ),
]
SPOT = dict(id="AAAUSDT_SPOT", base="AAA", quote="USDT", settle="USDT", venue="binance_spot",
            contract_type="SPOT", multiplier=1, lot_step="0.001", tick_size="0.1",
            min_notional="10.00", funding_interval_hours=None, onboard="2026-01-01T00:00:00.000Z",
            volume=2000, role="spot leg of the carry book; marked at its own last trade close",
            trade=[(0, "42000.00"), (732, "42050.00")],
            )
PERP_IDS = [i["id"] for i in INSTRUMENTS]

# zero-volume (untradeable) base window: DDDUSDT, day 9 = 2026-08-09, hours 00:00..05:59
BASE_ZERO_VOLUME_WINDOWS = {"DDDUSDT": [24 * 9 + k for k in range(6)]}

# ---------------------------------------------------------------------------------------------------
# C. funding schedule and rates (8h: 00/08/16; 4h: 00/04/08/12/16/20; actual settlement events)
# ---------------------------------------------------------------------------------------------------
FUNDING_BASE_RATE = {"AAAUSDT": "0.0001", "BBBUSDT": "0.0002", "CCCUSDT": "-0.0001",
                     "DDDUSDT": "0.0003", "EEEUSDT": "0.00005", "FFFUSDC": "0.0001"}
# overrides keyed by (instrument, hour index of the settlement)
FUNDING_OVERRIDES = {
    ("AAAUSDT", 16): "-0.0002",
    ("AAAUSDT", 32): "-0.0002",
    ("AAAUSDT", 128): "0.0004",
    ("AAAUSDT", 136): "-0.00025",
    ("AAAUSDT", 216): "0.0002",
    ("AAAUSDT", 728): "0.0002",
    ("AAAUSDT", 736): "0.0001",
    ("BBBUSDT", 88): "-0.00015",
    ("DDDUSDT", 224): "0.0002",
    ("EEEUSDT", 204): "-0.0001",
}
# the venue's archived fundingTime values can sit 1 ms off the hour; the settlement instant is the
# FLOORED hour (PB1 slice verification 2026-10-11; coordinator correction, D98 pending).  One row in
# this world carries the artefact so both scripts must floor it.
FUNDING_MS_OFFSETS = {("DDDUSDT", 224): 1}


def funding_calc_hours(inst) -> list:
    """Hours h whose OPEN instant is a settlement instant (the period [h-8,h) or [h-4,h))."""
    step = inst["funding_interval_hours"]
    out = []
    for h in range(0, N_HOURS + 1, step):
        if h == 0:
            continue
        out.append(h)
    return out


# ---------------------------------------------------------------------------------------------------
# D. exact-number helpers (the house encoding of tests/fixtures/hand/runner*)
# ---------------------------------------------------------------------------------------------------
class Num(dict):
    """{fraction, decimal, decimal_is_exact, derivation}; flow style in YAML."""


def frac_str(x: F) -> str:
    x = F(x)
    return str(x.numerator) if x.denominator == 1 else f"{x.numerator}/{x.denominator}"


def decimal_display(x: F):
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


def N(value, derivation: str) -> Num:
    x = F(value)
    fs = frac_str(x)
    if len(fs) > 200:
        digest = hashlib.sha256(fs.encode()).hexdigest()
        dec, exact = decimal_display(x)
        return Num(decimal=dec, decimal_is_exact=False, fraction_digest="sha256:" + digest,
                   fraction_chars=len(fs), derivation=derivation)
    dec, exact = decimal_display(x)
    return Num(fraction=fs, decimal=dec, decimal_is_exact=exact, derivation=derivation)


def S(text: str) -> str:
    """A price carried from a CSV / instrument metadata is a plain decimal string."""
    return str(text)


# ---------------------------------------------------------------------------------------------------
# E. world tables (bars, marks, spot bars, funding)
# ---------------------------------------------------------------------------------------------------
def segments_value(segments, h: int):
    val = None
    for start, p in segments:
        if h >= start:
            val = p
    return val


class World:
    def __init__(self, zero_volume_windows=None, close_time_shift=None):
        self.zero = dict(BASE_ZERO_VOLUME_WINDOWS)
        for inst, hours in (zero_volume_windows or {}).items():
            self.zero.setdefault(inst, [])
            self.zero[inst] = sorted(set(self.zero[inst]) | set(hours))
        # close_time_shift: {instrument: {hour: delta_ms}} -- the D86 one-millisecond probe
        self.shift = close_time_shift or {}
        self.bars = {}      # id -> list over hours of dict
        self.marks = {}
        self.spot = {}
        self._build()

    def _build(self):
        for inst in INSTRUMENTS:
            iid = inst["id"]
            rows = []
            for h in range(N_HOURS):
                price = F(Decimal(segments_value(inst["trade"], h)))
                ct = close_time_ms(h) + self.shift.get(iid, {}).get(h, 0)
                zero = h in self.zero.get(iid, [])
                vol = 0 if zero else inst["volume"]
                qv = price * vol
                rows.append(dict(h=h, open_time=hour_open_ms(h), close_time=ct, price=price,
                                 volume=vol, quote_volume=qv, zero_volume=zero))
            self.bars[iid] = rows
            self.marks[iid] = [F(Decimal(segments_value(inst["mark"], h))) for h in range(N_HOURS)]
        inst = SPOT
        rows = []
        for h in range(N_HOURS):
            price = F(Decimal(segments_value(inst["trade"], h)))
            rows.append(dict(h=h, open_time=hour_open_ms(h), close_time=close_time_ms(h),
                             price=price, volume=inst["volume"], quote_volume=price * inst["volume"]))
        self.spot[inst["id"]] = rows
        self.bars[inst["id"]] = rows
        # funding rows
        self.funding = {}
        for inst in INSTRUMENTS:
            iid = inst["id"]
            rows = []
            for h in funding_calc_hours(inst):
                offset = FUNDING_MS_OFFSETS.get((iid, h), 0)
                rate = FUNDING_OVERRIDES.get((iid, h), FUNDING_BASE_RATE[iid])
                rows.append(dict(h=h, calc_time=hour_open_ms(h) + offset,
                                 calc_time_iso=iso(hour_open_ms(h) + offset),
                                 interval=inst["funding_interval_hours"],
                                 rate=F(Decimal(rate)), ms_offset=offset))
            self.funding[iid] = rows

    # -- lookups used by the ledger (availability rule of D86: close_time strictly before the instant)
    def bar(self, iid, h):
        return self.bars[iid][h]

    def mark_open(self, iid, h):
        """The mark in force at instant open(h) = the OPEN of the hourly mark bar starting at open(h)
        (in this world every hourly mark bar is flat, so open = close = the hour's value).  This is the
        VENUE convention for the funding settlement mark (PB1 slice verification 2026-10-11)."""
        return self.marks[iid][min(h, N_HOURS - 1)]

    def mark_prev_close(self, iid, h):
        """The ALTERNATIVE reading (the D86 sentence, superseded by the PB1 verification): the close
        of the mark bar ending at the settlement instant; None at the world start."""
        if h <= 0:
            return None
        return self.marks[iid][h - 1]

    def spot_close_before(self, iid, h):
        if h <= 0:
            return None
        return self.spot[iid][h - 1]["price"]

    def median_hourly_quote_volume(self, iid, end_hour, hours=PARTICIPATION_WINDOW_HOURS):
        """Median of the quote volume of the `hours` bars ending at (not including) open(end_hour)."""
        assert end_hour - hours >= 0, "participation window incomplete in this world"
        vals = sorted(self.bars[iid][h]["quote_volume"] for h in range(end_hour - hours, end_hour))
        n = len(vals)
        assert n % 2 == 0
        return (vals[n // 2 - 1] + vals[n // 2]) / 2

    def funding_rate_at(self, iid, h):
        for row in self.funding[iid]:
            if row["h"] == h:
                return row
        raise KeyError((iid, h))


# ---------------------------------------------------------------------------------------------------
# F. the ledger (futures/margin convention: equity = collateral wallet + unrealized P&L, so the
#    [G p.17] identity dEquity = sum(cash flows) + d(unrealized P&L) holds literally)
# ---------------------------------------------------------------------------------------------------
class Book:
    """One continuous account.  Positions are unfunded derivative contracts; the wallet is the
    collateral.  A FILL books realized P&L to the wallet (closing part) and updates the volume
    weighted entry price; a FUNDING settlement debits q*M*f; a MARK revalues."""

    def __init__(self, world: World, book_id: str, starting_wallet, cost_rate, currency="USDT"):
        self.w = world
        self.id = book_id
        self.wallet = F(starting_wallet)
        self.starting_wallet = F(starting_wallet)
        self.cost_rate = F(cost_rate)
        self.currency = currency
        self.q = {}      # iid -> Fraction (signed base quantity)
        self.entry = {}  # iid -> Fraction (volume weighted entry price)
        self.realized = F(0)
        self.fees = F(0)
        self.funding = F(0)      # cumulative funding CHARGED (positive = paid away)
        self.traded = F(0)       # cumulative |filled notional|
        self.events = []
        self.last_equity = self.wallet
        self.last_realized = F(0)
        self.last_unrealized = F(0)
        self.last_fees = F(0)
        self.last_funding = F(0)

    # -- state -------------------------------------------------------------------------------------
    def q_of(self, iid):
        return self.q.get(iid, F(0))

    def unrealized(self, marks):
        tot = F(0)
        for iid, q in self.q.items():
            if q != 0:
                tot += q * (marks[iid] - self.entry[iid])
        return tot

    def equity(self, marks):
        return self.wallet + self.unrealized(marks)

    # -- events ------------------------------------------------------------------------------------
    def fill(self, iid, dq, price, t, hour, note="", mark_hour=None):
        dq = F(dq)
        price = F(price)
        mark_hour = hour if mark_hour is None else mark_hour
        q0 = self.q_of(iid)
        e0 = self.entry.get(iid, F(0))
        realized_delta = F(0)
        if dq == 0:
            raise ValueError("zero fill")
        if q0 == 0:
            entry_new = price
        elif (q0 > 0) == (dq > 0):
            entry_new = (q0 * e0 + dq * price) / (q0 + dq)
        else:
            closed = min(abs(q0), abs(dq))
            signed_closed = closed if q0 > 0 else -closed
            realized_delta = (price - e0) * signed_closed
            rest = abs(dq) - closed
            if rest == 0:
                entry_new = e0 if (q0 + dq) != 0 else price
            else:
                entry_new = price
        q1 = q0 + dq
        fee = abs(dq) * price * self.cost_rate
        self.wallet += realized_delta - fee
        self.q[iid] = q1
        self.entry[iid] = entry_new
        self.realized += realized_delta
        self.fees += fee
        self.traded += abs(dq) * price
        marks = self.marks_at(mark_hour)
        self._snap(t, hour, "fill", iid, marks,
                   extra=dict(qty=frac_str(dq), fill_price=str(price), filled_notional=abs(dq) * price,
                              realized_delta=realized_delta, fee=fee, note=note, mark_hour=mark_hour))
        return dict(qty=dq, fee=fee, realized_delta=realized_delta)

    def funding_settle(self, iid, h, t, settlement_mark=None, mark_hour=None, note=""):
        row = self.w.funding_rate_at(iid, h)
        venue = self.w.mark_open(iid, h) if settlement_mark is None else settlement_mark
        alternative = self.w.mark_prev_close(iid, h)
        mark_hour = h if mark_hour is None else mark_hour
        q = self.q_of(iid)
        charged = q * venue * row["rate"]
        charged_alt = None if alternative is None else q * alternative * row["rate"]
        self.wallet -= charged
        self.funding += charged
        marks = self.marks_at(mark_hour)
        self._snap(t, h, "funding", iid, marks,
                   extra=dict(rate=row["rate"], funding_interval_hours=row["interval"],
                              settlement_mark=venue, settlement_mark_alternative_prev_bar_close=alternative,
                              funding_charged=charged,
                              funding_charged_alternative=charged_alt,
                              q_at_settlement=q, mark_hour=mark_hour, note=note,
                              raw_calc_time_ms=row["calc_time"], ms_offset=row["ms_offset"]))
        return charged

    def mark(self, t, hour, note="", mark_hour=None):
        mark_hour = hour if mark_hour is None else mark_hour
        marks = self.marks_at(mark_hour)
        self._snap(t, hour, "mark", None, marks, extra=dict(note=note, mark_hour=mark_hour))

    def blocked_order(self, iid, dq, t, hour, reason, note=""):
        marks = self.marks_at(hour)
        self._snap(t, hour, "order_blocked", iid, marks,
                   extra=dict(qty_requested=F(dq), reason_code=reason, note=note))

    # -- snapshot ----------------------------------------------------------------------------------
    def marks_at(self, hour):
        return {iid: self.w.mark_open(iid, hour) for iid in PERP_IDS}

    def _snap(self, t, hour, kind, iid, marks, extra=None):
        unreal = self.unrealized(marks)
        eq = self.wallet + unreal
        ev = dict(index=len(self.events), time=(t if isinstance(t, str) else iso(t)), hour=hour,
                  kind=kind,
                  instrument=iid, wallet=self.wallet, equity=eq,
                  realized_cum=self.realized, unrealized=unreal,
                  fees_cum=self.fees, funding_cum=self.funding, traded_cum=self.traded,
                  positions={k: v for k, v in self.q.items() if v != 0},
                  entries={k: self.entry[k] for k in self.q if self.q[k] != 0},
                  marks={k: marks[k] for k in marks if marks[k] is not None})
        ev["d_equity"] = eq - self.last_equity
        ev["d_unrealized"] = unreal - self.last_unrealized
        ev["d_realized"] = self.realized - self.last_realized
        ev["d_fees"] = self.fees - self.last_fees
        ev["d_funding"] = self.funding - self.last_funding
        ev["price_pnl"] = ev["d_realized"] + ev["d_unrealized"]
        ev["identity_residual"] = ev["d_equity"] - (ev["price_pnl"] - ev["d_fees"] - ev["d_funding"])
        ev["extra"] = extra or {}
        self.events.append(ev)
        self.last_equity = eq
        self.last_unrealized = unreal
        self.last_realized = self.realized
        self.last_fees = self.fees
        self.last_funding = self.funding
        return ev


class SpotBook:
    """The carry spot leg (equity convention: cash buys the base asset; no funding, no marks)."""

    def __init__(self, world: World, book_id: str, starting_cash, cost_rate, currency="USDT"):
        self.w = world
        self.id = book_id
        self.cash = F(starting_cash)
        self.starting_cash = F(starting_cash)
        self.cost_rate = F(cost_rate)
        self.currency = currency
        self.q = F(0)
        self.entry = F(0)
        self.fees = F(0)
        self.traded = F(0)
        self.realized = F(0)
        self.events = []
        self.last_equity = self.cash
        self.last_fees = F(0)
        self.last_realized = F(0)

    def last_close_before(self, h):
        return self.w.spot_close_before(SPOT["id"], h)

    def equity(self, mark):
        return self.cash + self.q * mark

    def fill(self, dq, price, t, hour, note=""):
        dq = F(dq)
        price = F(price)
        fee = abs(dq) * price * self.cost_rate
        realized = F(0)
        if self.q != 0 and (self.q > 0) != (dq > 0):
            closed = min(abs(self.q), abs(dq))
            signed_closed = closed if self.q > 0 else -closed
            realized = (price - self.entry) * signed_closed
        self.cash -= dq * price + fee
        self.q += dq
        if self.q == 0:
            self.entry = price
        elif (dq > 0 and self.q > 0) or (dq < 0 and self.q < 0):
            if abs(self.q) > abs(self.q - dq):  # increased
                self.entry = ((self.q - dq) * self.entry + dq * price) / self.q
        self.fees += fee
        self.realized += realized
        self.traded += abs(dq) * price
        mark = self.last_close_before(hour)
        self._snap(t, hour, "spot_fill", mark, extra=dict(qty=dq, fill_price=price, fee=fee,
                                                          realized_delta=realized, note=note))
        return dict(fee=fee, realized_delta=realized)

    def mark(self, t, hour, note=""):
        mark = self.last_close_before(hour)
        self._snap(t, hour, "spot_mark", mark, extra=dict(note=note))

    def _snap(self, t, hour, kind, mark, extra=None):
        eq = self.cash + self.q * mark if mark is not None else self.cash
        ev = dict(index=len(self.events), time=(t if isinstance(t, str) else iso(t)), hour=hour,
                  kind=kind, instrument=SPOT["id"],
                  cash=self.cash, qty=self.q, entry_price=self.entry, mark=mark,
                  equity=eq, fees_cum=self.fees, realized_cum=self.realized, traded_cum=self.traded,
                  d_equity=eq - self.last_equity, d_fees=self.fees - self.last_fees)
        ev["extra"] = extra or {}
        self.events.append(ev)
        self.last_equity = eq
        self.last_fees = self.fees
        return ev


# ---------------------------------------------------------------------------------------------------
# G. sizing (PD9 rounding, PD9 min notional, PD24/pb4 participation cap, PD21 sizing base)
# ---------------------------------------------------------------------------------------------------
def lot_round_toward_zero(x: F, step: F) -> F:
    if step == 0:
        return x
    n = (abs(x) / step).numerator // (abs(x) / step).denominator
    return F(n) * step * (1 if x >= 0 else -1)


def size_order(inst, target_weight, equity, reference_price, lot_step, cost_rate,
               participation_median, q_now=0, median_units="quote"):
    """desired dq = (w*E - q_now*P)/P  (R-4: the reference price is the PD20 fill-bar open);
    cap: |dq|*P <= 0.001*median_hourly_quote_volume (PD24 + [G p.18]); lot-round toward zero
    (PD9); min-notional tested AFTER rounding (PD9); fees on the FILLED notional only."""
    w = F(target_weight)
    E = F(equity)
    P = F(reference_price)
    q0 = F(q_now)
    notional_desired = w * E - q0 * P
    dq_raw = notional_desired / P
    cap_notional = F(0)
    if median_units == "quote":
        cap_notional = F(1, 1000) * F(participation_median)
    dq_capped = dq_raw
    capped = False
    if cap_notional != 0 and abs(dq_raw) * P > cap_notional:
        dq_capped = cap_notional / P * (1 if dq_raw >= 0 else -1)
        capped = True
    dq_lot = lot_round_toward_zero(dq_capped, F(lot_step))
    rounded = dq_lot != dq_capped
    notional = abs(dq_lot) * P
    dropped = notional < F(inst["min_notional"]) or dq_lot == 0
    return dict(target_weight=w, equity=E, reference_price=P, q_now=q0,
                desired_notional=notional_desired, dq_raw=dq_raw, cap_notional=cap_notional,
                capped=capped, dq_capped=dq_capped, dq_lot=dq_lot, rounded=rounded,
                filled_notional=(F(0) if dropped else notional), dropped=dropped,
                min_notional=F(inst["min_notional"]))


# ---------------------------------------------------------------------------------------------------
# H. scenario programs (the event streams a second implementation must reproduce)
# ---------------------------------------------------------------------------------------------------
PROGRAMS = {}


def program(pid, description, **kw):
    p = dict(id=pid, description=description)
    p.update(kw)
    PROGRAMS[pid] = p
    return p


# ---------------------------------------------------------------------------------------------------
# I. publication helpers
# ---------------------------------------------------------------------------------------------------
def _dec(x):
    return decimal_display(x)[0]


def pub_event(ev, deriv_extra=""):
    """Publish one ledger event with every demanded number (holdings, cash/collateral, realized P&L,
    unrealized P&L, fees, funding, equity, traded notional) and the [G p.17] identity."""
    wallet_loc = "wallet" if "wallet" in ev else "cash"
    w = ev[wallet_loc]
    out = dict(index=ev["index"], time=ev["time"], hour=ev["hour"], kind=ev["kind"],
               instrument=ev["instrument"])
    if "qty" in ev and "positions" not in ev:      # spot book
        out["qty"] = N(ev["qty"], f"signed base quantity after the event = {frac_str(ev['qty'])}")
        out["mark"] = S(_dec(ev["mark"]))
        out["entry_price"] = N(ev["entry_price"], f"cash-weighted entry price = {_dec(ev['entry_price'])} ({frac_str(ev['entry_price'])})")
    else:
        out["positions"] = {k: N(v, f"signed base quantity held after the event = {frac_str(v)}")
                            for k, v in sorted(ev["positions"].items())}
        out["entries"] = {k: N(v, f"volume-weighted entry price = {_dec(v)} ({frac_str(v)})")
                          for k, v in sorted(ev["entries"].items())}
        out["marks"] = {k: S(_dec(v)) for k, v in sorted(ev["marks"].items())}
    out["collateral_" + wallet_loc] = N(w, f"{wallet_loc} after the event = {_dec(w)} ({frac_str(w)})")
    if "unrealized" in ev:
        out["equity"] = N(ev["equity"], f"equity = {wallet_loc} + unrealized = {_dec(w)} + "
                                        f"{_dec(ev['unrealized'])} = {_dec(ev['equity'])}")
        out["unrealized_pnl"] = N(ev["unrealized"],
                                  "unrealized P&L = sum over held contracts of q x (mark - entry) = "
                                  + _dec(ev["unrealized"]))
    else:
        out["equity"] = N(ev["equity"], f"equity = cash + q x mark = {_dec(ev['cash'])} + "
                                        f"{frac_str(ev['qty'])} x {_dec(ev['mark'])} = {_dec(ev['equity'])}")
    out["realized_pnl_cum"] = N(ev.get("realized_cum", F(0)),
                                f"cumulative realized P&L credited to the wallet = {_dec(ev.get('realized_cum', F(0)))}")
    out["fees_cum"] = N(ev["fees_cum"], f"cumulative fees = {_dec(ev['fees_cum'])} (10 bp of the filled notional, PD10)")
    out["funding_charged_cum"] = N(ev.get("funding_cum", F(0)),
                                   f"cumulative funding charged (positive = paid away) = {_dec(ev.get('funding_cum', F(0)))}")
    out["traded_notional_cum"] = N(ev["traded_cum"], f"cumulative traded notional = {_dec(ev['traded_cum'])}")
    if "identity_residual" in ev:
        out["identity"] = dict(
            d_equity=N(ev["d_equity"], f"d(equity) = {_dec(ev['equity'])} - {_dec(ev['equity'] - ev['d_equity'])} = {_dec(ev['d_equity'])}"),
            d_unrealized=N(ev["d_unrealized"], f"d(unrealized P&L) = {_dec(ev['d_unrealized'])}"),
            d_realized=N(ev["d_realized"], f"d(realized P&L credited) = {_dec(ev['d_realized'])}"),
            fees_since_prev=N(ev["d_fees"], f"fees charged since the previous event = {_dec(ev['d_fees'])}"),
            funding_since_prev=N(ev["d_funding"], f"funding charged since the previous event = {_dec(ev['d_funding'])}"),
            equation="d(equity) = [d(realized) + d(unrealized)] - fees - funding = "
                     f"[{_dec(ev['d_realized'])} + {_dec(ev['d_unrealized'])}] - {_dec(ev['d_fees'])} - "
                     f"{_dec(ev['d_funding'])} = {_dec(ev['d_equity'])}",
            residual=N(ev["identity_residual"],
                       "residual = d(equity) - ([d(realized) + d(unrealized)] - fees - funding) = 0 exactly"))
        out["price_pnl_since_prev"] = N(ev["price_pnl"],
                                        "price P&L since the previous event = d(realized) + d(unrealized) = "
                                        + _dec(ev["price_pnl"]))
    ex = dict(ev.get("extra", {}))
    extra = {}
    for k, v in ex.items():
        if isinstance(v, F):
            extra[k] = N(v, f"{k} = {_dec(v)} ({frac_str(v)})")
        else:
            extra[k] = v
    out["extra"] = extra
    if deriv_extra:
        out["derivation"] = deriv_extra
    return out


# ---------------------------------------------------------------------------------------------------
# J. S1/S2/S3 -- fixed-quantity books, the funding-sign book
# ---------------------------------------------------------------------------------------------------
def run_fixed_quantity(w):
    """(1) long book, (2) short book, (9) PD20 vs the zero-latency alternative."""
    c = F(1, 1000)
    sections = {}

    # ---- S1: long 0.5 AAAUSDT from the 2026-08-01T01:00 open --------------------------------
    book = Book(w, "fixed_long_AAAUSDT", 100000, c)
    d_h, f_h, end_h = 24, 25, 120
    signal_price = w.bar("AAAUSDT", d_h - 1)["price"]
    fill_price = w.bar("AAAUSDT", f_h)["price"]
    book.mark(iso(hour_open_ms(d_h)), d_h, note="account opened; no position")
    book.fill("AAAUSDT", "1/2", fill_price, hour_open_ms(f_h), f_h,
              note="PD20 baseline fill")
    last = w.mark_open("AAAUSDT", f_h)
    for h in range(f_h + 1, end_h + 1):
        if h % 8 == 0:
            book.funding_settle("AAAUSDT", h, hour_open_ms(h))
        elif w.mark_open("AAAUSDT", h) != last:
            book.mark(iso(hour_open_ms(h)), h, note="mark changed")
        last = w.mark_open("AAAUSDT", h)
    events = [pub_event(e) for e in book.events]
    zl = Book(w, "fixed_long_zero_latency", 100000, c)
    zl.mark(iso(hour_open_ms(d_h)), d_h, note="account opened; no position")
    zl.fill("AAAUSDT", "1/2", signal_price, hour_open_ms(d_h), d_h,
            note="ZERO-LATENCY ALTERNATIVE (PD20 forbids a fill at the signal price)")
    sections["s1_long"] = dict(
        program="s1_long",
        decision_instant=iso(hour_open_ms(d_h)),
        signal_price=S(_dec(signal_price)),
        baseline_fill_instant=iso(hour_open_ms(f_h)),
        baseline_fill_price=S(_dec(fill_price)),
        qty=N(F(1, 2), "fixed base quantity q = +0.5 AAAUSDT (fixture input)"),
        baseline_fill=dict(fill_price=S(_dec(fill_price)),
                           notional=N(F(1, 2) * fill_price, f"|q| x P = 0.5 x {_dec(fill_price)} = {_dec(F(1,2)*fill_price)}"),
                           fee=N(F(1, 2) * fill_price * c, f"fee = notional x 10 bp = {_dec(F(1,2)*fill_price)} x 0.001 = {_dec(F(1,2)*fill_price*c)}"),
                           derivation=f"PD20 (D83): the first hourly bar opening one hour after the "
                                      f"{iso(hour_open_ms(d_h))} decision opens at "
                                      f"{iso(hour_open_ms(f_h))}; its open price is {_dec(fill_price)} "
                                      f"(bars.csv AAAUSDT row). The signal price "
                                      f"(close of the {iso(hour_open_ms(d_h - 1))} bar) is {_dec(signal_price)}."),
        zero_latency_alternative=dict(fill_price=S(_dec(signal_price)),
                                      notional=N(F(1, 2) * signal_price, f"0.5 x {_dec(signal_price)} = {_dec(F(1,2)*signal_price)}"),
                                      fee=N(F(1, 2) * signal_price * c, f"{_dec(F(1,2)*signal_price)} x 0.001 = {_dec(F(1,2)*signal_price*c)}"),
                                      equity_after=N(zl.events[-1]["equity"], f"equity = 100000 - {_dec(F(1,2)*signal_price*c)} = {_dec(zl.events[-1]['equity'])}"),
                                      notional_difference_vs_baseline=N(F(1, 2) * (signal_price - fill_price),
                                                                        f"0.5 x ({_dec(signal_price)} - {_dec(fill_price)}) = {_dec(F(1,2)*(signal_price-fill_price))}"),
                                      derivation="computed ONLY to show the difference PD20 exists to prevent: "
                                                 "a fill at the signal price is forbidden (no_fill_at_the_signal_price)"),
        baseline_equity_after_fill=N(book.events[1]["equity"], f"100000.00 - fee {_dec(F(1,2)*fill_price*c)} = {_dec(book.events[1]['equity'])}"),
        events=events,
        program_record=program("s1_long", "fixed-quantity long book, AAAUSDT (8h funding)",
                               instrument="AAAUSDT", qty="0.5", starting_wallet="100000",
                               cost_rate="1/1000",
                               decision_time=iso(hour_open_ms(d_h)), fill_time=iso(hour_open_ms(f_h)),
                               funding_times=[iso(hour_open_ms(h)) for h in range(f_h + 1, end_h + 1) if h % 8 == 0],
                               mark_times=[iso(hour_open_ms(h)) for h in range(f_h + 1, end_h + 1)
                                           if h % 8 != 0 and w.mark_open("AAAUSDT", h) != w.mark_open("AAAUSDT", h - 1)],
                               end_hour=end_h),
    )

    # ---- S2: short 50 BBBUSDT from the 2026-08-03T01:00 open --------------------------------
    book2 = Book(w, "fixed_short_BBBUSDT", 100000, c)
    d2_h, f2_h, end2_h = 72, 73, 120
    sig2 = w.bar("BBBUSDT", d2_h - 1)["price"]
    p2 = w.bar("BBBUSDT", f2_h)["price"]
    book2.mark(iso(hour_open_ms(d2_h)), d2_h, note="account opened; no position")
    book2.fill("BBBUSDT", F(-50), p2, hour_open_ms(f2_h), f2_h, note="PD20 baseline fill (short)")
    last = w.mark_open("BBBUSDT", f2_h)
    for h in range(f2_h + 1, end2_h + 1):
        if h % 8 == 0:
            book2.funding_settle("BBBUSDT", h, hour_open_ms(h))
        elif w.mark_open("BBBUSDT", h) != last:
            book2.mark(iso(hour_open_ms(h)), h, note="mark changed")
        last = w.mark_open("BBBUSDT", h)
    sections["s2_short"] = dict(
        program="s2_short",
        decision_instant=iso(hour_open_ms(d2_h)),
        signal_price=S(_dec(sig2)),
        fill_instant=iso(hour_open_ms(f2_h)),
        qty=N(F(-50), "fixed base quantity q = -50 BBBUSDT (fixture input)"),
        fill=dict(fill_price=S(_dec(p2)),
                  notional=N(F(50) * p2, f"|q| x P = 50 x {_dec(p2)} = {_dec(F(50)*p2)}"),
                  fee=N(F(50) * p2 * c, f"{_dec(F(50)*p2)} x 0.001 = {_dec(F(50)*p2*c)}")),
        events=[pub_event(e) for e in book2.events],
        program_record=program("s2_short", "fixed-quantity short book, BBBUSDT (8h funding)",
                               instrument="BBBUSDT", qty="-50", starting_wallet="100000",
                               cost_rate="1/1000", decision_time=iso(hour_open_ms(d2_h)),
                               fill_time=iso(hour_open_ms(f2_h)),
                               funding_times=[iso(hour_open_ms(h)) for h in range(f2_h + 1, end2_h + 1) if h % 8 == 0],
                               mark_times=[iso(hour_open_ms(h)) for h in range(f2_h + 1, end2_h + 1)
                                           if h % 8 != 0 and w.mark_open("BBBUSDT", h) != w.mark_open("BBBUSDT", h - 1)],
                               end_hour=end2_h),
    )

    # ---- S3: [G p.16] always-short fixed-quantity funding-sign book ---------------------------
    book3 = Book(w, "funding_signs_short_AAAUSDT", 100000, c)
    d3_h, f3_h, end3_h = 96, 97, 216
    book3.mark(iso(hour_open_ms(d3_h)), d3_h, note="account opened; no position")
    book3.fill("AAAUSDT", F(-1, 4), w.bar("AAAUSDT", f3_h)["price"], hour_open_ms(f3_h), f3_h,
               note="always-short fixed quantity (the [G p.16] funding-sign fixture)")
    last = w.mark_open("AAAUSDT", f3_h)
    for h in range(f3_h + 1, end3_h + 1):
        if h % 8 == 0:
            book3.funding_settle("AAAUSDT", h, hour_open_ms(h))
        elif w.mark_open("AAAUSDT", h) != last:
            book3.mark(iso(hour_open_ms(h)), h, note="mark changed")
        last = w.mark_open("AAAUSDT", h)
    sections["s3_funding_signs"] = dict(
        program="s3_short",
        decision_instant=iso(hour_open_ms(d3_h)),
        fill_instant=iso(hour_open_ms(f3_h)),
        qty=N(F(-1, 4), "always-short fixed base quantity q = -0.25 AAAUSDT (fixture input, [G p.16])"),
        events=[pub_event(e) for e in book3.events],
        program_record=program("s3_short", "always-short fixed-quantity funding-sign book, AAAUSDT",
                               instrument="AAAUSDT", qty="-0.25", starting_wallet="100000",
                               cost_rate="1/1000", decision_time=iso(hour_open_ms(d3_h)),
                               fill_time=iso(hour_open_ms(f3_h)),
                               funding_times=[iso(hour_open_ms(h)) for h in range(f3_h + 1, end3_h + 1) if h % 8 == 0],
                               mark_times=[iso(hour_open_ms(h)) for h in range(f3_h + 1, end3_h + 1)
                                           if h % 8 != 0 and w.mark_open("AAAUSDT", h) != w.mark_open("AAAUSDT", h - 1)],
                               end_hour=end3_h),
    )
    return sections


# ---------------------------------------------------------------------------------------------------
# L. S4/S5 -- the rebalance day: lot rounding, min-notional drop, participation cap (PD9, PD24)
# ---------------------------------------------------------------------------------------------------
TARGET_WEIGHTS = [("CCCUSDT", "0.5"), ("DDDUSDT", "0.33333"), ("EEEUSDT", "0.104"),
                  ("BBBUSDT", "0.0003"), ("FFFUSDC", "0.02")]
REBALANCE_DECISION_H = 720          # 2026-08-30T00:00Z (the 30-day participation window is complete)
REBALANCE_FILL_H = 721              # PD20: the first hourly bar opening one hour after the decision


def inst_of(iid):
    return next(i for i in INSTRUMENTS if i["id"] == iid)


def run_rebalance(w, cost_rate, label="rebalance_day"):
    book = Book(w, label, 100000, cost_rate)
    book.mark(iso(hour_open_ms(REBALANCE_DECISION_H)), REBALANCE_DECISION_H,
              note="account opened; no positions; daily decision instant")
    equity = book.equity(book.marks_at(REBALANCE_FILL_H))
    sizes = {}
    for iid, weight in TARGET_WEIGHTS:
        inst = inst_of(iid)
        price = w.bar(iid, REBALANCE_FILL_H)["price"]
        med = w.median_hourly_quote_volume(iid, REBALANCE_DECISION_H)
        s = size_order(inst, weight, equity, price, inst["lot_step"], cost_rate, med)
        sizes[iid] = dict(s=s, price=price, median=med)
        if not s["dropped"]:
            book.fill(iid, s["dq_lot"], price, hour_open_ms(REBALANCE_FILL_H), REBALANCE_FILL_H,
                      note=f"rebalance fill at target weight {weight}")
    for h in (728, 736):
        for iid, _w in TARGET_WEIGHTS:
            if book.q_of(iid) != 0:
                book.funding_settle(iid, h, hour_open_ms(h))
    book.mark(iso(hour_open_ms(N_HOURS)), N_HOURS,
              note="final mark at the world-end instant 2026-08-31T00:00:00.000Z")
    return book, sizes, equity


def publish_sizing(s, iid, price, median):
    return dict(
        instrument=iid,
        target_weight=N(s["target_weight"], f"target weight w = {_dec(s['target_weight'])} (fixture input; "
                                            f"gross of all targets <= 0.98, PD21)"),
        equity_at_fill_instant=N(s["equity"], f"equity at the fill instant, before trading = {_dec(s['equity'])}"),
        reference_price=S(_dec(price)),
        desired_notional=N(s["desired_notional"],
                           f"desired notional = w x E = {_dec(s['target_weight'])} x {_dec(s['equity'])} = {_dec(s['desired_notional'])}"),
        dq_raw=N(s["dq_raw"], f"desired quantity = desired notional / reference price = {_dec(s['desired_notional'])} / {_dec(price)} = {_dec(s['dq_raw'])}"),
        participation_median_hourly_quote_volume=N(median,
                                                   "trailing 30-day (720-hour) median hourly quote volume, PD27"),
        cap_notional=N(s["cap_notional"], f"participation cap = 0.001 x median = 0.001 x {_dec(median)} = {_dec(s['cap_notional'])}"),
        capped=s["capped"],
        dq_after_cap=N(s["dq_capped"], f"quantity after the cap = {_dec(s['dq_capped'])}"),
        lot_step=S(inst_of(iid)["lot_step"]),
        dq_after_lot_rounding=N(s["dq_lot"], f"rounded toward zero to the lot step {inst_of(iid)['lot_step']}: {_dec(s['dq_lot'])}"),
        rounding_remainder_notional=N(abs(s["dq_capped"]) * price - abs(s["dq_lot"]) * price,
                                      f"|dq_capped| x P - |dq_lot| x P = {_dec(abs(s['dq_capped'])*price)} - {_dec(abs(s['dq_lot'])*price)} = {_dec(abs(s['dq_capped'])*price - abs(s['dq_lot'])*price)}"),
        min_notional=S(inst_of(iid)["min_notional"]),
        filled_notional=N(s["filled_notional"], f"filled notional = {_dec(s['filled_notional'])}"),
        dropped=s["dropped"],
        dropped_because=("min_notional_after_rounding" if s["dropped"] and s["dq_lot"] != 0 else
                         ("zero_after_lot_rounding" if s["dropped"] else None)),
    )


def run_file03(w):
    book, sizes, equity = run_rebalance(w, F(1, 1000))
    events = [pub_event(e) for e in book.events]
    sizing = {iid: publish_sizing(s["s"], iid, s["price"], s["median"])
              for iid, s in sizes.items()}
    # 2x / 3x cost variants of the same day
    variants = {}
    for mult in (2, 3):
        b2, s2, _ = run_rebalance(w, F(mult, 1000), label=f"rebalance_day_{mult}x")
        variants[f"{mult}x"] = dict(
            cost_bp_per_side=10 * mult,
            fee_total=N(b2.fees, f"sum of 10 bp x {mult} of every filled notional = {_dec(b2.fees)}"),
            final_equity=N(b2.events[-1]["equity"], f"final equity = {_dec(b2.events[-1]['equity'])}"),
            fees_by_fill={iid: N(b2.events[1 + k]["extra"]["fee"],
                                 f"fee on the filled notional {_dec(b2.events[1+k]['extra']['filled_notional'])}: "
                                 f"x {mult*10} bp = {_dec(b2.events[1+k]['extra']['fee'])}")
                          for k, iid in enumerate([i for i, _ in TARGET_WEIGHTS
                                                   if not s2[i]["s"]["dropped"]])},
        )
    # the cancelled remainder pays no fee (PD9: fees on FILLED notional only)
    ccc = sizes["CCCUSDT"]
    ccc_intended_fee = abs(ccc["s"]["dq_raw"]) * ccc["price"] * F(1, 1000)
    ccc_filled_fee = ccc["s"]["filled_notional"] * F(1, 1000)
    # illustrative next rebalance from REALIZED holdings (PD24: no renormalization, no auto-retry)
    final_marks = book.marks_at(N_HOURS)
    eq_final = book.events[-1]["equity"]
    nxt = {}
    for iid, weight in TARGET_WEIGHTS:
        inst = inst_of(iid)
        price = final_marks[iid]
        med = w.median_hourly_quote_volume(iid, N_HOURS - 24)   # the last complete 30-day window
        s = size_order(inst, weight, eq_final, price, inst["lot_step"], F(1, 1000), med,
                       q_now=book.q_of(iid))
        nxt[iid] = dict(target_weight=weight, reference_price=S(_dec(price)),
                        q_now=N(book.q_of(iid), f"realized holding after the capped/rounded fills = {_dec(book.q_of(iid))}"),
                        desired_notional_next=N(s["desired_notional"],
                                                f"w x E_final - q_now x P = {_dec(F(weight)*eq_final)} - "
                                                f"{_dec(book.q_of(iid)*price)} = {_dec(s['desired_notional'])}"),
                        dq_raw=N(s["dq_raw"], f"{_dec(s['desired_notional'])} / {_dec(price)} = {_dec(s['dq_raw'])}"),
                        note="ILLUSTRATIVE ONLY: the next daily decision (2026-08-31T00:00Z) lies beyond the "
                             "world's bars; no fill is simulated. It shows that the next calculation starts "
                             "from REALIZED holdings, never from the intended weights (PD24, [G p.17]).")
    # the untradeable-asset case (declared order inside the zero-volume window)
    b_u = Book(w, "untradeable_window", 100000, F(1, 1000))
    b_u.mark(iso(hour_open_ms(192)), 192, note="account opened at 2026-08-08T00:00Z")
    b_u.fill("DDDUSDT", F(1000), w.bar("DDDUSDT", 193)["price"], hour_open_ms(193), 193,
             note="DDDUSDT entry before the untradeable window")
    b_u.mark(iso(hour_open_ms(216)), 216, note="the untradeable window opens (2026-08-09T00:00Z)")
    b_u.blocked_order("DDDUSDT", F(500), hour_open_ms(217), 217, "no_trade",
                      note="DECLARED order of +500 DDDUSDT at the 2026-08-09T01:00Z open: the bar has volume 0, "
                           "so no executable price exists (stale valuation is never forward-filled into an "
                           "executable price or nonzero capacity, [G p.14]); the order is cancelled for this "
                           "execution (PD24 no auto-retry) and the position stands")
    b_u.funding_settle("DDDUSDT", 224, w.funding_rate_at("DDDUSDT", 224)["calc_time"])
    b_u.mark(iso(hour_open_ms(240)), 240, note="2026-08-10T00:00Z")
    program("s4_rebalance", "the rebalance day: sizing, cap, lot rounding, min-notional drop, fills, funding",
            decision_time=iso(hour_open_ms(REBALANCE_DECISION_H)),
            fill_time=iso(hour_open_ms(REBALANCE_FILL_H)),
            target_weights={iid: w_ for iid, w_ in TARGET_WEIGHTS},
            starting_wallet="100000", cost_rate="1/1000",
            funding_times=[iso(hour_open_ms(728)), iso(hour_open_ms(736))],
            final_mark_time=iso(hour_open_ms(N_HOURS)),
            rule=["desired dq = (w x E - q_now x P)/P  (R-4 reading: reference price = the PD20 fill-bar open)",
                  "cap: |dq| x P <= 0.001 x trailing 720-hour median hourly quote volume (PD24, [G p.18])",
                  "lot rounding toward zero (PD9)", "min notional after rounding (PD9)",
                  "unfilled remainder cancelled; no retry (PD24)"])
    program("s4_untradeable", "a held asset inside the untradeable window: the order cannot fill",
            instrument="DDDUSDT", starting_wallet="100000", cost_rate="1/1000",
            start_time=iso(hour_open_ms(192)),
            entry_time=iso(hour_open_ms(193)), entry_qty="1000",
            declared_order_time=iso(hour_open_ms(217)), declared_order_qty="500",
            funding_times=[iso(w.funding_rate_at("DDDUSDT", 224)["calc_time"])],
            funding_time_note="this is the world's 1 ms fundingTime artefact: the archived value is "
                              "2026-08-09T08:00:00.001Z; the settlement instant is the FLOORED hour and the "
                              "lookup floors the timestamp (PB1 slice verification 2026-10-11)",
            final_mark_time=iso(hour_open_ms(240)))
    return dict(
        program="s4_rebalance",
        decision_instant=iso(hour_open_ms(REBALANCE_DECISION_H)),
        fill_instant=iso(hour_open_ms(REBALANCE_FILL_H)),
        equity_at_fill_instant=N(equity, f"equity at the fill instant before trading = {_dec(equity)}"),
        sizing=sizing,
        events=events,
        fees_on_filled_notional_only=dict(
            ccc_intended_notional=N(abs(ccc["s"]["dq_raw"]) * ccc["price"],
                                    f"intended |dq_raw| x P = {_dec(abs(ccc['s']['dq_raw']))} x {_dec(ccc['price'])} = {_dec(abs(ccc['s']['dq_raw'])*ccc['price'])}"),
            ccc_filled_notional=N(ccc["s"]["filled_notional"], f"filled notional = {_dec(ccc['s']['filled_notional'])}"),
            ccc_intended_fee_if_fully_filled=N(ccc_intended_fee,
                                               f"counterfactual fee on the intended notional = {_dec(abs(ccc['s']['dq_raw'])*ccc['price'])} x 0.001 = {_dec(ccc_intended_fee)}"),
            ccc_fee_charged=N(ccc_filled_fee,
                              f"fee actually charged on the FILLED notional = {_dec(ccc['s']['filled_notional'])} x 0.001 = {_dec(ccc_filled_fee)}"),
            ccc_fee_not_charged=N(ccc_intended_fee - ccc_filled_fee,
                                  f"the cancelled remainder pays nothing: {_dec(ccc_intended_fee)} - {_dec(ccc_filled_fee)} = {_dec(ccc_intended_fee-ccc_filled_fee)}"),
            derivation="PD9 + [G p.17]: fees on FILLED notional only; the unfilled remainder is cancelled (PD24)"),
        cost_scenarios=variants,
        illustrative_next_rebalance_from_realized_holdings=nxt,
        untradeable_window_case=dict(
            program="s4_untradeable",
            events=[pub_event(e) for e in b_u.events],
            zero_volume_hours={iid: [iso(hour_open_ms(h)) for h in hours]
                               for iid, hours in w.zero.items()},
            reading="capacity of a stale/untradeable valuation is zero: the order does not fill, no fee is "
                    "charged, the position is marked at the mark series (which continues) and stands (PD24, [G p.14])"))


# ---------------------------------------------------------------------------------------------------
# M. S6 -- within-timestamp ordering (the class-(i) and class-(ii) sensitivity fixtures)
# ---------------------------------------------------------------------------------------------------
def run_file04(w):
    c = F(1, 1000)
    # ---- class (i): a funding settlement and a scheduled execution in the same hour -------------
    # The engine-level event program: decision at 07:00, PD20 fill at the 08:00 open; AAAUSDT settles
    # at 08:00.  The fixture isolates the ORDER question from the daily schedule (R-7).
    d_h, f_h = 703, 704
    mark0 = w.mark_open("AAAUSDT", f_h)
    opening_wallet = F(100000) - F(1, 2) * F(42000) * c
    size_order_ok = F(1, 2)
    cases = {}
    for tag, order in (("A_settle_then_trade", "settle_then_trade"),
                       ("B_trade_then_settle", "trade_then_settle")):
        b = Book(w, f"ordering_i_{tag}", opening_wallet, c)
        b.q["AAAUSDT"] = F(1, 2)
        b.entry["AAAUSDT"] = F(42000)
        b.events = []
        b.last_equity = b.equity(b.marks_at(d_h))
        b.last_unrealized = b.unrealized(b.marks_at(d_h))
        b.last_realized = F(0)
        b.last_fees = F(0)
        b.last_funding = F(0)
        b.mark(iso(hour_open_ms(d_h)), d_h, note="opening state declared: q = +0.5 AAAUSDT at entry 42,000.00")
        if order == "settle_then_trade":
            b.funding_settle("AAAUSDT", f_h, hour_open_ms(f_h))
            b.fill("AAAUSDT", size_order_ok, w.bar("AAAUSDT", f_h)["price"], hour_open_ms(f_h), f_h,
                   note="the execution follows the settlement (crypto_spec accounting.event_order)")
        else:
            b.fill("AAAUSDT", size_order_ok, w.bar("AAAUSDT", f_h)["price"], hour_open_ms(f_h), f_h,
                   note="the execution precedes the settlement")
            b.funding_settle("AAAUSDT", f_h, hour_open_ms(f_h))
        cases[tag] = dict(events=[pub_event(e) for e in b.events],
                          final_equity=N(b.events[-1]["equity"], f"equity after both events = {_dec(b.events[-1]['equity'])}"),
                          funding_charged=N(b.funding, f"funding charged in this ordering = {_dec(b.funding)}"))
    eq_a = F(cases["A_settle_then_trade"]["final_equity"]["fraction"])
    eq_b = F(cases["B_trade_then_settle"]["final_equity"]["fraction"])
    # ---- class (i) property: opening the position AT the settlement instant --------------------
    cases_flat = {}
    for tag, order in (("A_settle_then_trade", "settle_then_trade"),
                       ("B_trade_then_settle", "trade_then_settle")):
        b = Book(w, f"ordering_i_flat_{tag}", 100000, c)
        b.mark(iso(hour_open_ms(d_h)), d_h, note="account opened flat; decision at 07:00")
        if order == "settle_then_trade":
            b.funding_settle("AAAUSDT", f_h, hour_open_ms(f_h))
            b.fill("AAAUSDT", F(1, 2), w.bar("AAAUSDT", f_h)["price"], hour_open_ms(f_h), f_h,
                   note="opened AT the settlement instant (settle-then-trade)")
        else:
            b.fill("AAAUSDT", F(1, 2), w.bar("AAAUSDT", f_h)["price"], hour_open_ms(f_h), f_h,
                   note="opened AT the settlement instant (trade-then-settle)")
            b.funding_settle("AAAUSDT", f_h, hour_open_ms(f_h))
        cases_flat[tag] = dict(events=[pub_event(e) for e in b.events],
                               final_equity=N(b.events[-1]["equity"], f"equity = {_dec(b.events[-1]['equity'])}"))
    # ---- class (ii): a funding settlement and a mark update in the same hour --------------------
    h2 = 88
    opening_wallet2 = F(100000) - F(50) * F(1850) * c
    cases2 = {}
    m_new = w.mark_open("BBBUSDT", h2)          # the mark in force at the instant (venue convention)
    m_old = w.mark_open("BBBUSDT", h2 - 1)      # the previous bar's close (the D86-sentence reading)
    for tag, order in (("A_venue_mark_at_the_instant", "mark_then_fund"),
                       ("B_previous_bar_close", "fund_then_mark")):
        b = Book(w, f"ordering_ii_{tag}", opening_wallet2, c)
        b.q["BBBUSDT"] = F(-50)
        b.entry["BBBUSDT"] = F(1850)
        b.events = []
        b.last_equity = b.equity(b.marks_at(84))
        b.last_unrealized = b.unrealized(b.marks_at(84))
        b.last_realized = F(0)
        b.last_fees = F(0)
        b.last_funding = F(0)
        b.mark(iso(hour_open_ms(84)), 84, note="opening state declared: q = -50 BBBUSDT at entry 1,850.00")
        if order == "mark_then_fund":
            b.mark(iso(hour_open_ms(h2)), h2, note="the mark update at the instant (the bar opening at it)")
            b.funding_settle("BBBUSDT", h2, hour_open_ms(h2), settlement_mark=m_new)
        else:
            b.funding_settle("BBBUSDT", h2, hour_open_ms(h2), settlement_mark=m_old,
                             note="the settlement uses the PREVIOUS bar's close (the superseded reading), "
                                  "then the mark update lands")
            b.mark(iso(hour_open_ms(h2)), h2, note="the mark update after the settlement")
        cases2[tag] = dict(events=[pub_event(e) for e in b.events],
                           settlement_mark=S(_dec(m_new if order == "mark_then_fund" else m_old)),
                           final_equity=N(b.events[-1]["equity"], f"equity = {_dec(b.events[-1]['equity'])}"),
                           funding_charged=N(b.funding, f"funding charged = {_dec(b.funding)}"))
    eq2a = F(cases2["A_venue_mark_at_the_instant"]["final_equity"]["fraction"])
    eq2b = F(cases2["B_previous_bar_close"]["final_equity"]["fraction"])
    program("o1_same_hour_funding_and_fill",
            "class (i): an AAAUSDT funding settlement and a scheduled execution at the same timestamp "
            "(2026-08-29T08:00:00.000Z); both plausible orderings computed",
            instrument="AAAUSDT", opening_state=dict(qty="0.5", entry_price="42000.00",
                                                     wallet=frac_str(opening_wallet),
                                                     origin="opened earlier at 42,000.00; wallet = 100,000 - 0.5 x 42,000 x 0.001"),
            decision_time=iso(hour_open_ms(d_h)), fill_time=iso(hour_open_ms(f_h)),
            order_qty="0.5", cost_rate="1/1000", settlement_time=iso(hour_open_ms(f_h)))
    program("o2_same_hour_funding_and_mark",
            "class (ii): a BBBUSDT funding settlement and a mark update at the same timestamp, "
            "2026-08-03T16:00:00.000Z",
            instrument="BBBUSDT", opening_state=dict(qty="-50", entry_price="1850.00",
                                                     wallet=frac_str(opening_wallet2),
                                                     origin="opened earlier at 1,850.00; wallet = 100,000 - 50 x 1,850 x 0.001"),
            settlement_time=iso(hour_open_ms(h2)), cost_rate="1/1000",
            venue_settlement_mark="the open of the mark bar whose open_time equals the settlement time",
            alternative_settlement_mark="the close of the mark bar ending at the settlement time")
    return dict(
        class_i=dict(
            program="o1_same_hour_funding_and_fill",
            timestamp=iso(hour_open_ms(f_h)),
            question="does the settlement see the position held BEFORE or AFTER the execution?",
            settlement_mark=S(_dec(mark0)),
            funding_rate=S(_dec(w.funding_rate_at("AAAUSDT", f_h)["rate"])),
            q_before=N(F(1, 2), "position held before the execution = +0.5 AAAUSDT"),
            q_after=N(F(1), "position held after the execution = +1.0 AAAUSDT"),
            orderings=cases,
            sensitivity_equity_difference=N(eq_a - eq_b,
                                            f"equity(A settle-then-trade) - equity(B trade-then-settle) = {_dec(eq_a)} - {_dec(eq_b)} = {_dec(eq_a-eq_b)} "
                                            f"= |dq| x M x f = 0.5 x {_dec(mark0)} x 0.0001 = {_dec(F(1,2)*mark0*F(1,10000))} "
                                            f"(A charges funding on the 0.5 held before the fill, B on the 1.0 held after it)"),
            sensitivity_reading="the plan REQUIRES both orderings computed and the equity difference reported "
                                "(PB3 acceptance; [G p.17] 'compute both plausible orderings and report the "
                                "sensitivity'); crypto_spec accounting.event_order puts 'settle due events on "
                                "existing positions' BEFORE the fills, so ordering A is the event-order reading "
                                "and B is the alternative",
            opening_at_the_settlement_instant=dict(
                cases=cases_flat,
                property=("[G p.17] no costless pre-funding open: under ordering A a position opened AT the "
                          "settlement instant pays nothing, under B it pays one period; PD20's one-hour delay "
                          "means a decision AT the settlement instant fills one hour LATER, so a baseline "
                          "order cannot be opened at the settlement instant at all"),
                sensitivity_equity_difference=N(
                    F(cases_flat["A_settle_then_trade"]["final_equity"]["fraction"]) -
                    F(cases_flat["B_trade_then_settle"]["final_equity"]["fraction"]),
                    "equity(A) - equity(B) = 99,979.00 - 99,976.90 = +2.10: under A the position opened at "
                    "the settlement instant pays nothing; under B it pays 0.5 x 42,000.00 x 0.0001 = 2.10"))),
        class_ii=dict(
            program="o2_same_hour_funding_and_mark",
            timestamp=iso(hour_open_ms(h2)),
            question="does the settlement use the mark in force at the instant or the previous bar's close?",
            mark_in_force_venue=S(_dec(m_new)),
            previous_bar_close_alternative=S(_dec(m_old)),
            funding_rate=S(_dec(w.funding_rate_at("BBBUSDT", h2)["rate"])),
            q=N(F(-50), "held position = -50 BBBUSDT"),
            orderings=cases2,
            sensitivity_equity_difference=N(eq2a - eq2b,
                                            f"equity(A venue mark) - equity(B previous bar close) = {_dec(eq2a)} - {_dec(eq2b)} = {_dec(eq2a-eq2b)}: "
                                            f"the funding charged differs by q x (M_venue - M_prev) x f = (-50) x ({_dec(m_new)} - {_dec(m_old)}) x (-0.00015) = "
                                            f"{_dec(F(-50)*(m_new-m_old)*F(-15,100000))}, which A pays in addition (charged_A - charged_B = "
                                            f"{_dec(F(cases2['A_venue_mark_at_the_instant']['funding_charged']['fraction']) - F(cases2['B_previous_bar_close']['funding_charged']['fraction']))}); "
                                            f"a negative rate makes a short pay, and a higher settlement mark raises the payment"),
            settlement_mark_convention="VENUE convention (PB1 slice verification 2026-10-11; coordinator "
                                       "correction, D98 pending): the settlement mark = the OPEN of the "
                                       "hourly markPriceKlines bar whose open_time equals the funding "
                                       "settlement time floored to the hour (real exact-match counts "
                                       "75/93 and 77/93; the D86 'close of the previous bar' sentence "
                                       "matched only 14/93 and 22/93 and is published as the labelled "
                                       "alternative). A here is the venue convention",
        ),
        class_iii=dict(
            status="NOT FIXTURED (escalation)",
            reason="class (iii) (a same-hour liquidation check on a position whose target changes) needs the "
                   "margin and liquidation model owned by PB4 (crypto/ledger/risk.py) and PD8's 'conservative "
                   "buffers'; specs/crypto_spec.yaml carries no numeric margin rule (true under DRAFT_v1 and "
                   "unchanged by v2 + v3: no risk row changed and no margin number was added), so no number "
                   "could be computed without inventing one. Raised as an escalation in SCHEMA.md rather than "
                   "guessed."))


# ---------------------------------------------------------------------------------------------------
# N. S8 -- the two-leg carry day (spot + perpetual short, PD16 v2 / D84)
# ---------------------------------------------------------------------------------------------------
CARRY_E = 100000
CARRY_SPOT_BUDGET = F(CARRY_E) / 2          # 0.5E
CARRY_COLLATERAL = F(CARRY_E) * 65 / 100    # 0.65E
CARRY_COMMITTED = F(CARRY_E) * 115 / 100    # 1.15E


def carry_match_qty(price, lot_step, cost_rate):
    budget_after_cost = CARRY_SPOT_BUDGET / (1 + cost_rate)
    raw = budget_after_cost / price
    return lot_round_toward_zero(raw, F(lot_step))


def run_file05(w):
    c = F(1, 1000)
    entry_h, exit_h = 721, 743
    spot_price_entry = w.bar(SPOT["id"], entry_h)["price"]
    perp_price_entry = w.bar("AAAUSDT", entry_h)["price"]
    q_spot_raw = carry_match_qty(spot_price_entry, SPOT["lot_step"], c)
    q_perp_raw = carry_match_qty(perp_price_entry, inst_of("AAAUSDT")["lot_step"], c)
    q_match = min(q_spot_raw, q_perp_raw)
    variants = {}
    for tag, patch in (("A_both_legs", None),
                       ("B_perp_close_blocked", {"AAAUSDT": [743]}),
                       ("C_perp_entry_blocked", {"AAAUSDT": [721]})):
        ww = World(zero_volume_windows=patch) if patch else w
        spot = SpotBook(ww, f"carry_spot_{tag}", CARRY_SPOT_BUDGET, c)
        perp = Book(ww, f"carry_perp_{tag}", CARRY_COLLATERAL, c)
        spot.mark(iso(hour_open_ms(entry_h - 1)), entry_h - 1, note="0.5E spot budget, no position")
        perp.mark(iso(hour_open_ms(entry_h - 1)), entry_h - 1, note="0.65E derivative collateral, no position")
        perp_entry_blocked = patch is not None and entry_h in patch.get("AAAUSDT", [])
        perp_close_blocked = patch is not None and exit_h in patch.get("AAAUSDT", [])
        spot.fill(q_match, ww.bar(SPOT["id"], entry_h)["price"], hour_open_ms(entry_h), entry_h,
                  note="spot leg: matched base quantity")
        if perp_entry_blocked:
            perp.blocked_order("AAAUSDT", -q_match, hour_open_ms(entry_h), entry_h, "no_trade",
                               note="the hedge leg cannot open (volume 0): the failed hedge remains a naked "
                                    "long spot position with NO transfer from the spot account (PD16/D84)")
        else:
            perp.fill("AAAUSDT", -q_match, ww.bar("AAAUSDT", entry_h)["price"], hour_open_ms(entry_h),
                      entry_h, note="perpetual short leg: matched base quantity")
        if perp.q_of("AAAUSDT") != 0:
            perp.funding_settle("AAAUSDT", 728, hour_open_ms(728))
        spot.mark(iso(hour_open_ms(732)), 732, note="the basis change: the spot price steps to 42,050.00")
        perp.mark(iso(hour_open_ms(732)), 732, note="the perp mark is unchanged at 42,000.00")
        if perp.q_of("AAAUSDT") != 0:
            perp.funding_settle("AAAUSDT", 736, hour_open_ms(736))
        # exit at the last bar open of the world (2026-08-30T23:00Z)
        spot.fill(-q_match, ww.bar(SPOT["id"], exit_h)["price"], hour_open_ms(exit_h), exit_h,
                  note="closing the spot leg at the last bar open")
        if perp_entry_blocked:
            pass   # the hedge never opened: there is no position and no exit order for the perp account
        elif perp_close_blocked:
            perp.blocked_order("AAAUSDT", q_match, hour_open_ms(exit_h), exit_h, "no_trade",
                               note="closing the hedge leg is blocked (volume 0 at the last hour): the residual "
                                    "short stands at the mark, reported as residual exposure; PD24: no retry")
        else:
            perp.fill("AAAUSDT", q_match, ww.bar("AAAUSDT", exit_h)["price"], hour_open_ms(exit_h), exit_h,
                      note="closing the perp short at the last bar open")
        perp.mark(iso(hour_open_ms(N_HOURS)), N_HOURS, note="final mark at the world-end instant")
        eq_spot = spot.events[-1]["equity"]
        eq_perp = perp.events[-1]["equity"]
        variants[tag] = dict(
            spot_events=[pub_event(e) for e in spot.events],
            perp_events=[pub_event(e) for e in perp.events],
            final_spot_equity=N(eq_spot, f"spot account equity at the world end = {_dec(eq_spot)}"),
            final_perp_equity=N(eq_perp, f"derivative account equity at the world end = collateral + unrealized = {_dec(eq_perp)}"),
            total_equity=N(eq_spot + eq_perp, f"{_dec(eq_spot)} + {_dec(eq_perp)} = {_dec(eq_spot+eq_perp)}"),
            committed_capital=N(CARRY_COMMITTED, "PD16 v2 / D84: 0.5E spot + 0.65E collateral = 1.15E = 115,000.00; "
                                                 "NO borrowed capital and NO netting between the accounts"),
            return_on_committed_capital=N((eq_spot + eq_perp) / CARRY_COMMITTED - 1,
                                          f"({_dec(eq_spot)} + {_dec(eq_perp)}) / 115,000.00 - 1 = {_dec((eq_spot+eq_perp)/CARRY_COMMITTED-1)}"),
            netting="NONE: the spot account and the derivative collateral are separate balance sheets "
                    "(PD16/D84, [G p.19]); the perp account never draws on the spot cash",
            residual_perp_position=N(perp.q_of("AAAUSDT"), f"perp position still open at the world end = {_dec(perp.q_of('AAAUSDT'))}")
            if perp_close_blocked else N(perp.q_of("AAAUSDT"),
                                         f"perp position at the world end = {_dec(perp.q_of('AAAUSDT'))} "
                                         f"({'the hedge never opened' if perp_entry_blocked else 'closed flat'})"),
        )
    # the 30% adverse-move check on the short leg (PD16/D84 + [G p.19]; PB4 owns the full margin model)
    adverse_price = perp_price_entry * F(13, 10)
    loss = -q_match * (adverse_price - perp_price_entry)      # signed P&L of the short leg
    collateral_left = CARRY_COLLATERAL + loss
    program("s5_carry", "two-leg carry day: matched long-spot / short-perpetual, 1.15E committed, no netting",
            entry_time=iso(hour_open_ms(entry_h)), exit_time=iso(hour_open_ms(exit_h)),
            instrument_spot=SPOT["id"], instrument_perp="AAAUSDT",
            spot_budget="50000", collateral="65000", committed_capital="115000",
            matched_qty=frac_str(q_match), cost_rate="1/1000",
            funding_times=[iso(hour_open_ms(728)), iso(hour_open_ms(736))],
            variants={k: ("base world" if v is None else v) for k, v in
                      (("A_both_legs", None), ("B_perp_close_blocked", {"AAAUSDT": [743]}),
                       ("C_perp_entry_blocked", {"AAAUSDT": [721]}))})
    return dict(
        program="s5_carry",
        committed_capital=dict(
            spot_budget=N(CARRY_SPOT_BUDGET, "spot leg budget = 0.5 x E = 0.5 x 100,000 = 50,000.00 (PD16 v2)"),
            derivative_collateral=N(CARRY_COLLATERAL, "derivative collateral = 1.3 x the short leg notional = 0.65E = 65,000.00 (PD16 v2)"),
            total=N(CARRY_COMMITTED, "committed capital = 0.5E + 0.65E = 1.15E = 115,000.00; no borrowed capital (D84)"),
            denominator="every return below uses 1.15E, stated once (PD16 v2: one denominator, [G p.9])"),
        matched_quantity=dict(
            spot_price_at_entry=S(_dec(spot_price_entry)),
            perp_price_at_entry=S(_dec(perp_price_entry)),
            basis_at_entry=N(perp_price_entry - spot_price_entry,
                             f"basis (perp - spot) at the entry instant = {_dec(perp_price_entry)} - {_dec(spot_price_entry)} = {_dec(perp_price_entry-spot_price_entry)}"),
            qty_if_held_to_0_5E=dict(spot=N(q_spot_raw, f"floor_to_lot(0.5E / (1+c) / P) = floor(50,000.00/1.001/{_dec(spot_price_entry)}) = {_dec(q_spot_raw)}"),
                                     perp=N(q_perp_raw, f"floor_to_lot(0.5E / (1+c) / P) = floor(50,000.00/1.001/{_dec(perp_price_entry)}) = {_dec(q_perp_raw)}")),
            matched=N(q_match, "matched base quantity = the smaller of the two lot-rounded leg quantities "
                               "([G p.16] 'Match base-asset quantities'; the cost reserve makes the spot budget "
                               "cover its own fee)"),
            reading="R-5: each leg is sized from 0.5E with the 10 bp cost reserve, lot-rounded toward zero, "
                    "then matched at the smaller quantity; PD16's 'each leg = 50% of starting equity' and "
                    "[G p.16]'s matched quantities cannot both hold to the cent when spot and perp prices "
                    "differ - raised as an escalation in SCHEMA.md, resolved here by matching"),
        variants=variants,
        adverse_move_stress=dict(
            scenario="+30% adverse move in the perp price (a project stress scenario, [G p.19], not a frequency claim)",
            adverse_price=S(_dec(adverse_price)),
            price_move=N(adverse_price - perp_price_entry, f"{_dec(adverse_price)} - {_dec(perp_price_entry)} = {_dec(adverse_price-perp_price_entry)}"),
            short_leg_loss=N(loss, f"signed P&L of the short leg = -q x (P_adv - P) = {_dec(q_match)} x {_dec(adverse_price-perp_price_entry)} with the short sign = {_dec(loss)}"),
            collateral_after=N(collateral_left, f"65,000.00 + ({_dec(loss)}) = {_dec(collateral_left)}"),
            survives=collateral_left > 0,
            transfers_from_spot_account="NONE (PD16 v2: the short leg must survive with no transfers from the "
                                        "spot account); the full margin/liquidation model is PB4's (risk.py)"))


# ---------------------------------------------------------------------------------------------------
# P. S10/S11 -- the D86 decision-instant boundary and the prefix-versus-full probe
# ---------------------------------------------------------------------------------------------------
def boundary_read(w, decision_h):
    """The deterministic 'decision read' at the instant open(decision_h): only bars whose
    close_time is STRICTLY before the instant exist (D86); a derived UTC daily bar (PD2) needs a
    COMPLETE 24/24-hour set and carries its last hourly bar's close_time."""
    iid = "AAAUSDT"
    instant = hour_open_ms(decision_h)
    avail = [h for h in range(N_HOURS) if w.bars[iid][h]["close_time"] < instant]
    last_bar = max(avail)
    # the last COMPLETE UTC day: all 24 hourly bars available (close_time < the instant)
    complete_days = [d for d in range(N_DAYS)
                     if all((24 * d + k) in avail for k in range(24))]
    day = max(complete_days)
    last_day_bar = 24 * day + 23
    derived_close = w.bars[iid][last_day_bar]["price"]
    derived_close_time = w.bars[iid][last_day_bar]["close_time"]
    day_complete = all((24 * day + k) in avail for k in range(24))
    day_available_hours = sum(1 for k in range(24) if (24 * day + k) in avail)
    settlement_mark = None
    settlement_mark_alt = None
    funding_rows = [r for r in w.funding[iid] if r["calc_time"] < instant]
    settle_row = next((r for r in w.funding[iid]
                       if r["calc_time"] // HOUR_MS * HOUR_MS == instant), None)
    if settle_row is not None:
        # VENUE convention: the settlement mark = the open of the mark bar whose open_time equals the
        # settlement time floored to the hour (PB1 slice verification 2026-10-11; D98 pending)
        settlement_mark = w.marks[iid][min(decision_h, N_HOURS - 1)]
        # the superseded D86-sentence reading: the close of the bar ending at the instant, i.e. the
        # close of the LAST BAR AVAILABLE at the instant (close_time < instant)
        settlement_mark_alt = w.marks[iid][last_bar]
    med = w.median_hourly_quote_volume(iid, decision_h)
    return dict(last_available_bar_hour=last_bar,
                last_available_bar_close_time=iso(w.bars[iid][last_bar]["close_time"]),
                derived_daily_date=date_of_day(day),
                derived_daily_complete_24_of_24=day_complete,
                derived_daily_available_hours=day_available_hours,
                derived_daily_close=S(_dec(derived_close)),
                derived_daily_close_time=iso(derived_close_time),
                settlement_mark=(S(_dec(settlement_mark)) if settlement_mark is not None else None),
                settlement_mark_alternative_prev_bar_close=(S(_dec(settlement_mark_alt))
                                                            if settlement_mark_alt is not None else None),
                funding_rows_before=len(funding_rows),
                median_hourly_quote_volume=N(med, f"median over the 720 completed hours ending at "
                                                  f"{iso(instant)} = {_dec(med)}"),
                funding_at_the_instant=(S(_dec(settle_row["rate"])) if settle_row is not None else None))


def run_file06(w):
    d = 720
    case_a = boundary_read(w, d)
    w_shift = World(close_time_shift={"AAAUSDT": {719: 1}})
    case_b = boundary_read(w_shift, d)
    probe = boundary_read(w, d)
    program("s6_boundary_prefix",
            "D86 boundary pair (base world vs one-millisecond close_time shift) and the prefix probe",
            decision_instant=iso(hour_open_ms(d)),
            case_a="base world: the 2026-08-29 23:00-24:00 bar closes at 23:59:59.999 < the decision instant",
            case_b="patch close_time_shift {AAAUSDT: {719: +1 ms}}: the same bar closes AT the decision "
                   "instant and is NOT available (D86 equal-to-instant rule); the value does not occur with "
                   "the venue convention and the inequality is asserted anyway",
            probe_instant=iso(hour_open_ms(d)),
            probe_variants=["full inputs", "inputs truncated so that no bar/funding row with a time at or "
                                           "after the instant exists",
                            "full inputs with every bar after the instant replaced by extreme values "
                            "(price x 100, volume x 1000, mark x 100)"])
    return dict(
        program="s6_boundary_prefix",
        decision_instant=iso(hour_open_ms(d)),
        rule="D86 / PD6: a bar is available at instant t iff close_time < t; a derived UTC daily bar "
             "carries its last hourly bar's close_time; an equal-to-t close_time is NOT available",
        case_a_base_world=dict(
            **case_a,
            reading="available: 2026-08-29T23:59:59.999 < 2026-08-30T00:00:00.000; the derived daily bar of "
                    "2026-08-29 is usable at the decision; the 2026-08-30T00:00:00.000Z funding settlement "
                    "mark is the VENUE value (the open of the mark bar whose open_time equals the settlement "
                    "time floored to the hour, PB1 slice verification 2026-10-11 / D98 pending) = 42,310.00, "
                    "and the superseded close-of-previous-bar reading gives 42,310.00 too here"),
        case_b_one_millisecond_shift=dict(
            **case_b,
            reading="NOT available: the bar's close_time equals the decision instant (D86); the newest complete "
                    "UTC day silently drops to 2026-08-28 and the close-of-previous-bar settlement-mark reading "
                    "falls back one bar (42,000.00) - this is the boundary risk D86 exists to pin.  The VENUE "
                    "settlement mark is UNAFFECTED (42,310.00): it reads the bar OPENING at the floored "
                    "settlement time, so a 1 ms artefact in the archived fundingTime cannot move it"),
        difference=dict(
            derived_daily_date=dict(base=case_a["derived_daily_date"], shifted=case_b["derived_daily_date"]),
            derived_daily_close=dict(base=case_a["derived_daily_close"], shifted=case_b["derived_daily_close"]),
            settlement_mark=dict(base=case_a["settlement_mark"], shifted=case_b["settlement_mark"]),
            settlement_mark_alternative=dict(base=case_a["settlement_mark_alternative_prev_bar_close"],
                                             shifted=case_b["settlement_mark_alternative_prev_bar_close"]),
            funding_for_q_plus_1=dict(
                venue_base=N(F(1) * F(case_a["settlement_mark"]) * F(case_a["funding_at_the_instant"]),
                             f"charged = q x M x f = 1 x {case_a['settlement_mark']} x {case_a['funding_at_the_instant']} = "
                             f"{_dec(F(1)*F(case_a['settlement_mark'])*F(case_a['funding_at_the_instant']))} (a long pays on a positive rate); "
                             f"the venue mark is identical in the shifted case"),
                alternative_base=N(F(1) * F(case_a["settlement_mark_alternative_prev_bar_close"]) * F(case_a["funding_at_the_instant"]),
                                   f"close-of-previous-bar reading: 1 x {case_a['settlement_mark_alternative_prev_bar_close']} x "
                                   f"{case_a['funding_at_the_instant']} = "
                                   f"{_dec(F(1)*F(case_a['settlement_mark_alternative_prev_bar_close'])*F(case_a['funding_at_the_instant']))}"),
                alternative_shifted=N(F(1) * F(case_b["settlement_mark_alternative_prev_bar_close"]) * F(case_b["funding_at_the_instant"]),
                                      f"under the one-millisecond shift the alternative falls back to "
                                      f"{case_b['settlement_mark_alternative_prev_bar_close']}: 1 x "
                                      f"{case_b['settlement_mark_alternative_prev_bar_close']} x "
                                      f"{case_b['funding_at_the_instant']} = "
                                      f"{_dec(F(1)*F(case_b['settlement_mark_alternative_prev_bar_close'])*F(case_b['funding_at_the_instant']))}"),
                alternative_difference=N(F(1) * F(case_a["settlement_mark_alternative_prev_bar_close"]) * F(case_a["funding_at_the_instant"]) -
                                         F(1) * F(case_b["settlement_mark_alternative_prev_bar_close"]) * F(case_b["funding_at_the_instant"]),
                                         "the one-millisecond difference moves ONLY the superseded reading; "
                                         "the venue reading is robust (that is why the floor-to-the-hour lookup exists)"))),
        prefix_probe=dict(
            instant=iso(hour_open_ms(d)), values=probe,
            assertion="verify_oracle.py executes the probe: the same read on (ii) the truncated inputs and "
                      "(iii) the perturbed inputs must be IDENTICAL to the values published here; a read that "
                      "changes when later data is appended is a look-ahead defect [G p.27]",
            note="the read is deliberately formed from completed bars only (the availability rule of D86)"))


# ---------------------------------------------------------------------------------------------------
# Q. the parity-shaped fixture (one instrument, two days, one rebalance, one funding event)
# ---------------------------------------------------------------------------------------------------
def run_file07(w):
    c = F(1, 1000)
    iid = "EEEUSDT"
    inst = inst_of(iid)
    d_h, f_h, fund_h, end_h = 720, 721, 728, N_HOURS   # 2026-08-30T00:00 .. 2026-08-31T00:00
    book = Book(w, "parity_ledger", 100000, c)
    book.mark(iso(hour_open_ms(d_h)), d_h, note="account opened; no positions; daily decision instant")
    equity = book.equity(book.marks_at(f_h))
    price = w.bar(iid, f_h)["price"]
    med = w.median_hourly_quote_volume(iid, d_h)
    s = size_order(inst, "0.2", equity, price, inst["lot_step"], c, med)
    book.fill(iid, s["dq_lot"], price, hour_open_ms(f_h), f_h, note="the single rebalance of the ledger")
    book.funding_settle(iid, fund_h, hour_open_ms(fund_h))
    book.mark(iso(hour_open_ms(end_h)), end_h, note="final mark of the ledger (two days)")
    events = [pub_event(e) for e in book.events]
    eqs = [ev["equity"] for ev in book.events]
    mean_equity = sum(eqs) / len(eqs)
    bounds = []
    per_event = []
    for ev in book.events:
        price_at = ev["marks"].get(iid) or price
        b = max(F(1, 100), F(2) * F(inst["lot_step"]) * F(price_at))
        bounds.append(b)
        per_event.append(dict(index=ev["index"], time=ev["time"],
                              lot_step_notional_2x=N(F(2) * F(inst["lot_step"]) * F(price_at),
                                                     f"2 x lot step x price = 2 x {inst['lot_step']} x {_dec(F(price_at))} = {_dec(F(2)*F(inst['lot_step'])*F(price_at))}"),
                              bound=N(b, f"max($0.01, {_dec(F(2)*F(inst['lot_step'])*F(price_at))}) = {_dec(b)}")))
    total_bounds = sum(bounds)
    cap = F(1, 10000) * mean_equity
    applied = min(total_bounds, cap)
    regime = {}
    for other in INSTRUMENTS + [SPOT]:
        p = w.bar(other["id"], d_h)["price"]
        two = F(2) * F(other["lot_step"]) * p
        regime[other["id"]] = dict(lot_step=other["lot_step"], price_at_decision=S(_dec(p)),
                                   two_lot_step_notional=N(two, f"2 x {other['lot_step']} x {_dec(p)} = {_dec(two)}"),
                                   per_event_bound=N(max(F(1, 100), two),
                                                     f"max($0.01, {_dec(two)}) = {_dec(max(F(1,100), two))}"))
    program("p7_parity", "the parity-shaped ledger: one instrument (EEEUSDT), two days, one rebalance, one "
                         "funding settlement",
            decision_time=iso(hour_open_ms(d_h)), fill_time=iso(hour_open_ms(f_h)),
            funding_time=iso(hour_open_ms(fund_h)), final_mark_time=iso(hour_open_ms(end_h)),
            target_weight="0.2", starting_wallet="100000", cost_rate="1/1000", instrument=iid)
    return dict(
        program="p7_parity",
        instrument=iid,
        events=events,
        sizing=publish_sizing(s, iid, price, med),
        small_fixture_tolerance="[G p.19]: for a small fixture use $0.01 cash tolerance",
        pd13_v2_tolerance=dict(
            formula="per-event bound = max($0.01, 2 x lot-step notional at that event's price); total = the sum "
                    "of the per-event bounds, additionally capped at 1 bp x mean account equity; the largest "
                    "single-event residual and the total are published (PD13 v2 / D85)",
            per_event=per_event,
            total_of_per_event_bounds=N(total_bounds, f"sum of the {len(bounds)} bounds = {_dec(total_bounds)}"),
            mean_account_equity=N(mean_equity, f"mean of the per-event equities = {_dec(mean_equity)}"),
            materiality_cap=N(cap, f"1 bp x mean equity = 0.0001 x {_dec(mean_equity)} = {_dec(cap)}"),
            applied_total_tolerance=N(applied, f"min({_dec(total_bounds)}, {_dec(cap)}) = {_dec(applied)}"),
            largest_single_event_residual="published by the record; this fixture's residuals are exactly 0 "
                                          "(exact arithmetic), so the bound is a budget, not an observed residual"),
        tolerance_regime_by_instrument=regime,
        second_implementation_note="a second implementation given the same bars/marks/funding and the "
                                   "program p7_parity must reproduce these four events exactly: position, "
                                   "collateral wallet, realized and unrealized P&L, fees, funding, equity and "
                                   "traded notional at every event; declared rounding differences are the only "
                                   "permitted differences, measured against the tolerance block above ([G p.19])")


# ---------------------------------------------------------------------------------------------------
# R. the [G p.16]/[G p.33] funding-sign file: the always-short book, both intervals, the reference row
# ---------------------------------------------------------------------------------------------------
def run_file02(w, s3):
    c = F(1, 1000)
    iid, d_h, f_h, end_h = "EEEUSDT", 192, 193, 224
    book = Book(w, "funding_signs_short_EEEUSDT", 100000, c)
    book.mark(iso(hour_open_ms(d_h)), d_h, note="account opened; no position")
    book.fill(iid, F(-4000), w.bar(iid, f_h)["price"], hour_open_ms(f_h), f_h,
              note="always-short fixed quantity on the 4h-funding instrument")
    last = w.mark_open(iid, f_h)
    for h in range(f_h + 1, end_h + 1):
        if h % 4 == 0:
            book.funding_settle(iid, h, hour_open_ms(h))
        elif w.mark_open(iid, h) != last:
            book.mark(iso(hour_open_ms(h)), h, note="mark changed")
        last = w.mark_open(iid, h)
    program("s3b_short_4h", "always-short fixed-quantity funding-sign book, EEEUSDT (4h interval)",
            instrument=iid, qty="-4000", starting_wallet="100000", cost_rate="1/1000",
            decision_time=iso(hour_open_ms(d_h)), fill_time=iso(hour_open_ms(f_h)),
            funding_times=[iso(hour_open_ms(h)) for h in range(f_h + 1, end_h + 1) if h % 4 == 0],
            end_hour=end_h)
    # the controller's published real-world check (docs/status.md line 111), RELABELLED after the PB1
    # slice verification of 2026-10-11: the venue's settlement mark is the OPEN of the mark bar whose
    # open_time equals the settlement time floored to the hour; 42,310.00 is the close-of-previous-bar
    # reading.  Both are published, clearly labelled.
    ref_rate = F(37409, 100000000)
    venue_mark = F(4231390, 100)        # BTCUSDT 2024-01-01T00:00Z settlement mark (venue, real)
    old_mark = F(42310)                 # the close-of-previous-bar reading
    reference = dict(
        source="docs/status.md: 'Controller's independent funding hand-check done (BTCUSDT 2024-01-01: "
               "M=42,310.00, f=0.00037409 -> q=1 long pays $15.827748) - compare with PB1's slice and PB3's "
               "fixture'; RELABELLED per the PB1 slice verification (2026-10-11, coordinator correction; "
               "D98 pending): 42,310.00 is the close-of-previous-bar reading, the VENUE value is 42,313.90",
        funding_rate=S(_dec(ref_rate)),
        q=N(F(1), "q = +1 (a long)"),
        venue_reading=dict(
            settlement_mark=S(_dec(venue_mark)),
            rule="the OPEN of the hourly markPriceKlines bar whose open_time equals the funding settlement "
                 "time floored to the hour (real exact-match counts on 186 settlements: 75/93 and 77/93)",
            cash_flow=N(-F(1) * venue_mark * ref_rate,
                        f"-q x M x f = -1 x 42,313.90 x 0.00037409 = {_dec(-F(1)*venue_mark*ref_rate)}"),
            paid_by_the_long=N(F(1) * venue_mark * ref_rate,
                               "42,313.90 x 0.00037409 = 15.8292068510 exactly (4,231,390 x 37,409 = "
                               "158,292,068,510; / 10^10); the coordinator's figure is 15.8292068510"),
            reference_sentence="short q = -1 receives +15.8292068510 at this settlement",
        ),
        alternative_close_of_previous_bar_reading=dict(
            settlement_mark=S(_dec(old_mark)),
            rule="the close of the mark bar ending at the settlement instant (the D86 sentence, superseded "
                 "by the PB1 verification; kept as the labelled alternative and used in the class-(ii) "
                 "sensitivity fixture)",
            cash_flow=N(-F(1) * old_mark * ref_rate,
                        f"-1 x 42,310.00 x 0.00037409 = {_dec(-F(1)*old_mark*ref_rate)}"),
            paid_by_the_long=N(F(1) * old_mark * ref_rate,
                               "42,310.00 x 0.00037409 = 15.82774790; the controller's published $15.827748 "
                               "is this number rounded to 6 decimals"),
            derivation="42,310 x 37409 / 10^8 = 1,582,774,790 / 10^8 = 15.82774790 exactly",
        ),
        other_verified_real_settlements=[
            dict(instrument="BTCUSDT", settlement_time="2024-01-01T08:00:00.000Z", funding_rate="0.00027213",
                 venue_settlement_mark="42525.11019858",
                 short_q_minus_1_receives=N(F(1) * F(Decimal("42525.11019858")) * F(Decimal("0.00027213")),
                                            "42525.11019858 x 0.00027213 = 11.5723582383 (the coordinator's "
                                            "figure; exact decimal product of the two decimal strings)")),
            dict(instrument="ETHUSDT", settlement_time="2024-01-01T08:00:00.000Z", funding_rate="0.00031096",
                 venue_settlement_mark="2286.35660167",
                 short_q_minus_1_receives=N(F(1) * F(Decimal("2286.35660167")) * F(Decimal("0.00031096")),
                                            "2286.35660167 x 0.00031096 = 0.7109654489 (the coordinator's "
                                            "figure; exact decimal product)")),
        ],
        one_millisecond_artifact=dict(
            rule="some archived fundingTime values sit 1 ms off the hour (e.g. 1704412800001); the settlement "
                 "instant is the value FLOORED to the hour before the mark-bar lookup - that is what the "
                 "venue does (PB1 slice verification 2026-10-11)",
            example_raw_calc_time_ms="1704412800001",
            example_floored=N(F(1704412800000), "1704412800001 // 3,600,000 x 3,600,000 = 1,704,412,800,000"),
            world_case="funding.csv DDDUSDT 2026-08-09T08:00:00.001Z (hour 224): the world's one artefact row, "
                       "exercised by 03_rebalance_rounding.yaml's untradeable-window program",
        ),
    )
    # the settlement-mark convention in THIS world (venue primary + the labelled alternative)
    h00 = 8
    venue_m = w.mark_open("AAAUSDT", h00)
    alt_m = w.mark_prev_close("AAAUSDT", h00)
    conv = dict(
        settlement_time=iso(hour_open_ms(h00)),
        venue_mark_bar="the mark bar whose open_time equals the settlement time floored to the hour: "
                       f"open_time {iso(hour_open_ms(h00))}",
        venue_settlement_mark=S(_dec(venue_m)),
        alternative_mark_bar=f"the bar ending at the instant: open_time {iso(hour_open_ms(h00 - 1))} .. "
                             f"close {iso(close_time_ms(h00 - 1))}",
        alternative_settlement_mark=S(_dec(alt_m)),
        rule="VENUE convention (PB1 slice verification 2026-10-11; coordinator correction, D98 pending): the "
             "settlement mark = the OPEN of the hourly markPriceKlines bar whose open_time equals the funding "
             "settlement time floored to the hour (real exact-match counts 75/93 and 77/93 against the "
             "venue's published mark; the D86 close-of-previous-bar sentence matched only 14/93 and 22/93 and "
             "is published here as the labelled ALTERNATIVE). In this world every hourly mark bar is flat, so "
             "the venue value is the settlement hour's mark",
        charged_for_unit_long_venue=N(F(-1) * venue_m * w.funding_rate_at("AAAUSDT", h00)["rate"],
                                      f"-1 x {_dec(venue_m)} x 0.0001 = {_dec(F(-1)*venue_m*F(1,10000))}"),
        charged_for_unit_long_alternative=N(F(-1) * alt_m * w.funding_rate_at("AAAUSDT", h00)["rate"],
                                            f"-1 x {_dec(alt_m)} x 0.0001 = {_dec(F(-1)*alt_m*F(1,10000))}"),
        same_value_here="at this settlement the two readings agree (the AAAUSDT mark does not step at this "
                        "boundary); they differ at 2026-08-08T00:00Z and 2026-08-09T00:00Z where the "
                        "mark/trade dislocation steps (see the always-short book above)")
    return dict(
        program="s3_short",
        interval_8h=s3,
        interval_4h=dict(program="s3b_short_4h", instrument=iid,
                         qty=N(F(-4000), "always-short fixed base quantity q = -4,000 EEEUSDT"),
                         events=[pub_event(e) for e in book.events],
                         program_record=PROGRAMS["s3b_short_4h"]),
        settlement_mark_convention=conv,
        controller_reference_row=reference,
        funding_direction=dict(
            rule="[G p.17]: cash flow = -q x M x f, charged on the position actually held at settlement, not "
                 "the next target; positive f means longs pay; [G p.16]: positive funding normally credits "
                 "the short",
            positive_rate_on_a_short=f"the always-short books above RECEIVE on positive rates (the funding "
                                     f"column is negative = paid away)",
            negative_rate_on_a_short=f"they PAY on negative rates (2026-08-05T16:00:00.000Z: f = -0.00025 "
                                     f"on AAAUSDT)"))


# ---------------------------------------------------------------------------------------------------
# O. writers
# ---------------------------------------------------------------------------------------------------
class MyDumper(yaml.SafeDumper):
    pass


def _num_repr(dumper, data):
    return dumper.represent_mapping("tag:yaml.org,2002:map", dict(data), flow_style=True)


MyDumper.add_representer(Num, _num_repr)
MyDumper.add_representer(F, lambda d, x: d.represent_str(frac_str(x)))
HEADER = """PB3 crypto-perpetual-ledger hand fixture (independent oracle; synthetic world on the REAL UTC
calendar 2026-07-31 .. 2026-08-30, 24/7).  Written by the fixture author from [G] pages 8, 9, 16, 17,
18, 19 and docs/plan_phase0b.md (PD9, PD10, PD13 v2, PD16 v2, PD20, PD21, PD24, PD27), D83-D88 and
specs/crypto_spec.yaml (authored against DRAFT_v1; now FROZEN_v3 -- the cited leaves are unchanged by
the D105 freeze and the v2 + v3 additive amendments) BEFORE any PB3 production code exists ([G p.8]);
no file under src/ was read.  Every computed number is {fraction, decimal, decimal_is_exact,
derivation}; compare on the exact fraction (the >200-character rule writes {decimal, fraction_digest,
fraction_chars}).  Schema, readings and the UNRESOLVED list: tests/fixtures/hand/pb3/SCHEMA.md.
Generated by build_fixture.py; re-derived independently by verify_oracle.py."""


def dump_yaml(path, doc, header=None):
    with open(path, "w", encoding="utf-8") as fh:
        for line in (header or HEADER).strip("\n").split("\n"):
            fh.write(("# " + line).rstrip() + "\n")
        yaml.dump(doc, fh, Dumper=MyDumper, sort_keys=False, default_flow_style=False,
                  width=100000, allow_unicode=True)


def write_csvs(w: World):
    with open("bars.csv", "w", newline="") as fh:
        wr = csv.writer(fh, lineterminator="\n")   # LF, like the other hand fixtures
        wr.writerow(["instrument", "open_time", "close_time", "open", "high", "low", "close",
                     "volume", "quote_volume"])
        for iid in PERP_IDS:
            for b in w.bars[iid]:
                p = _dec(b["price"])
                wr.writerow([iid, b["open_time"], b["close_time"], p, p, p, p, b["volume"],
                             _dec(b["quote_volume"])])
    with open("marks.csv", "w", newline="") as fh:
        wr = csv.writer(fh, lineterminator="\n")   # LF, like the other hand fixtures
        wr.writerow(["instrument", "open_time", "close_time", "mark_open", "mark_close"])
        for iid in PERP_IDS:
            for h, m in enumerate(w.marks[iid]):
                wr.writerow([iid, hour_open_ms(h), close_time_ms(h), _dec(m), _dec(m)])
    with open("spot_bars.csv", "w", newline="") as fh:
        wr = csv.writer(fh, lineterminator="\n")   # LF, like the other hand fixtures
        wr.writerow(["instrument", "open_time", "close_time", "open", "close", "volume",
                     "quote_volume"])
        for b in w.spot[SPOT["id"]]:
            p = _dec(b["price"])
            wr.writerow([SPOT["id"], b["open_time"], b["close_time"], p, p, b["volume"],
                         _dec(b["quote_volume"])])
    with open("funding.csv", "w", newline="") as fh:
        wr = csv.writer(fh, lineterminator="\n")   # LF, like the other hand fixtures
        wr.writerow(["instrument", "calc_time", "funding_interval_hours", "rate"])
        for iid in PERP_IDS:
            for row in w.funding[iid]:
                wr.writerow([iid, row["calc_time"], row["interval"], _dec(row["rate"])])


def write_instruments():
    rows = []
    for inst in INSTRUMENTS + [SPOT]:
        iid = (f"binance_usdm:{inst['id']}" if inst["venue"] == "binance_usdm"
               else f"binance_spot:{inst['id']}")
        rows.append(dict(instrument_id=iid, symbol=inst["id"], base_asset=inst["base"],
                         quote_asset=inst["quote"], settlement_currency=inst["settle"],
                         venue=inst["venue"], contract_type=inst["contract_type"],
                         multiplier=inst["multiplier"], lot_step=inst["lot_step"],
                         tick_size=inst["tick_size"], min_notional=inst["min_notional"],
                         onboard_time=inst["onboard"],
                         funding_interval_hours=inst["funding_interval_hours"], role=inst["role"],
                         metadata_basis="synthetic fixture metadata (PD8 current_spec_applied_to_history "
                                        "is not exercised: the world declares ONE specification)"))
    dump_yaml("instruments.yaml",
              dict(schema_version=1, fixture="pb3/instruments",
                   note="instrument_id = <venue>:<SYMBOL> (PD5 scheme); multiplier 1 for every contract; "
                        "quantity rounding is toward zero to the lot step (PD9); min_notional is tested "
                        "AFTER rounding (PD9). These rows are fixture INPUTS, not [G] parameters.",
                   instruments=rows))


def window_multiset(w, iid, end_hour, hours=PARTICIPATION_WINDOW_HOURS):
    vals = [w.bar(iid, h)["quote_volume"] for h in range(end_hour - hours, end_hour)]
    counts = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    out = []
    run = 0
    for v in sorted(counts):
        run += counts[v]
        out.append(dict(quote_volume=S(_dec(v)), hours=counts[v], positions=f"{run - counts[v] + 1}..{run}"))
    return out


def main():
    w = World()
    write_csvs(w)
    write_instruments()
    s = run_fixed_quantity(w)
    f02 = run_file02(w, s["s3_funding_signs"])
    f03 = run_file03(w)
    f04 = run_file04(w)
    f05 = run_file05(w)
    f06 = run_file06(w)
    f07 = run_file07(w)
    dump_yaml("01_fixed_quantity.yaml", dict(
        schema_version=1, fixture="pb3/01_fixed_quantity",
        purposes=["(1) fixed-quantity long book: price P&L = q x (P_new - P_old) between marks",
                  "(2) fixed-quantity short book: the same reversed, plus funding direction",
                  "(9) the PD20 fill instant against the zero-latency alternative"],
        guide_refs=["G p.8", "G p.17", "G p.18"], conventions_used=["PD9", "PD10", "PD20/D83",
                                                                    "PD21", "D86"],
        sections=dict(s1_long=s["s1_long"], s2_short=s["s2_short"])))
    dump_yaml("02_funding_signs.yaml", dict(
        schema_version=1, fixture="pb3/02_funding_signs",
        purposes=["(3) the [G p.16] always-short funding-sign fixture with a positive and a negative rate",
                  "the settlement-mark convention: VENUE (the open of the mark bar whose open_time equals "
                  "the settlement time floored to the hour) as the primary value, the superseded D86 "
                  "close-of-previous-bar value as the labelled alternative",
                  "the controller's published real-world funding check as a reference row (venue and "
                  "alternative readings side by side)",
                  "the 8h and the 4h funding intervals exercised"],
        guide_refs=["G p.16", "G p.17", "G p.33"],
        conventions_used=["PB1 slice settlement-mark verification 2026-10-11 (D98 pending)", "D86 (bar "
                          "availability and the labelled alternative)", "PD10"],
        **f02))
    dump_yaml("03_rebalance_rounding.yaml", dict(
        schema_version=1, fixture="pb3/03_rebalance_rounding",
        purposes=["(4) a rebalance with lot rounding, a min-notional drop and a participation cap; the "
                  "unfilled remainder is cancelled and stands (PD24)",
                  "(5) a partial fill (participation-capped): fees on FILLED notional only",
                  "the 1x/2x/3x cost scenarios (PD10) on the rebalance day",
                  "a held asset inside the untradeable window: the order cannot fill"],
        guide_refs=["G p.17", "G p.18"], conventions_used=["PD9", "PD10", "PD21", "PD24", "PD27"],
        target_weights={iid: w_ for iid, w_ in TARGET_WEIGHTS},
        **f03))
    dump_yaml("04_orderings.yaml", dict(
        schema_version=1, fixture="pb3/04_orderings",
        purposes=["(6) a funding settlement in the same hour as a fill: BOTH plausible orderings computed "
                  "with DIFFERENT equity, both published (the class-(i) sensitivity fixture)",
                  "class (ii): a funding settlement and a mark update in the same hour",
                  "class (iii) is NOT fixtured (escalation: no numeric margin model exists in "
                  "specs/crypto_spec.yaml -- DRAFT_v1 through FROZEN_v3)"],
        guide_refs=["G p.17", "G p.19"], conventions_used=["D86", "crypto_spec accounting.event_order",
                                                           "crypto_spec accounting.within_timestamp_ordering"],
        **f04))
    dump_yaml("05_carry.yaml", dict(
        schema_version=1, fixture="pb3/05_carry",
        purposes=["(8) a two-leg carry day: spot + perpetual short, matched base quantities, 1.15E committed "
                  "capital (PD16 v2 / D84), no netting, a basis change and a failed hedge through the ledger",
                  "the 30% adverse-move stress on the short leg (PB4 owns the full margin model)"],
        guide_refs=["G p.16", "G p.19", "G p.3"], conventions_used=["PD16/D84", "PD10", "PD14", "D86"],
        **f05))
    dump_yaml("06_boundary_prefix.yaml", dict(
        schema_version=1, fixture="pb3/06_boundary_prefix",
        purposes=["(10) the D86 boundary: a bar whose close_time equals the decision instant is invisible "
                  "(a pair of nested cases differing by one millisecond)",
                  "(11) the prefix-versus-full probe the verifier executes"],
        guide_refs=["G p.6", "G p.17", "G p.27"], conventions_used=["D86", "PD6"],
        **f06))
    dump_yaml("07_parity_ledger.yaml", dict(
        schema_version=1, fixture="pb3/07_parity_ledger",
        purposes=["a tiny parity-shaped ledger (one instrument, two days, one rebalance, one funding "
                  "settlement): the exact event stream a second implementation must reproduce",
                  "the PD13 v2 (D85) per-event bound, the 1 bp materiality cap and the applied tolerance"],
        guide_refs=["G p.19", "G p.34"], conventions_used=["PD13/D85", "PD9", "PD10", "PD20"],
        **f07))
    # ---- 00_inputs -----------------------------------------------------------------------------
    zero_windows = {iid: [iso(hour_open_ms(h)) for h in hours] for iid, hours in w.zero.items()}
    instruments_doc = []
    for inst in INSTRUMENTS + [SPOT]:
        instruments_doc.append(dict(symbol=inst["id"], venue=inst["venue"],
                                    base=inst["base"], quote=inst["quote"], settle=inst["settle"],
                                    multiplier=inst["multiplier"], lot_step=inst["lot_step"],
                                    tick_size=inst["tick_size"], min_notional=inst["min_notional"],
                                    funding_interval_hours=inst["funding_interval_hours"],
                                    hourly_volume_units=inst["volume"], role=inst["role"]))
    dump_yaml("00_inputs.yaml", dict(
        schema_version=1, fixture="pb3/00_inputs",
        purpose="world description and anchors of the PB3 synthetic crypto world: a small but complete "
                "perpetual ledger world on the REAL UTC calendar (24/7, no exchange sessions)",
        guide_refs=["G p.7", "G p.8", "G p.9", "G p.16", "G p.17", "G p.18", "G p.19", "G p.33"],
        plan_refs=["docs/plan_phase0b.md PB3, PB4, PD9, PD10, PD13, PD16, PD20, PD21, PD24, PD27",
                   "docs/decision_log.md D82-D88",
                   "specs/crypto_spec.yaml (authored against DRAFT_v1; now FROZEN_v3 -- the cited leaves are "
                   "unchanged by the D105 freeze and the v2 + v3 additive amendments)"],
        calendar=dict(kind="REAL UTC days and hours, 24/7 (no NYSE, no exchange sessions)",
                      first_instant=iso(START_MS), last_instant=iso(WORLD_END_MS),
                      hourly_bars_per_instrument=N_HOURS, days=N_DAYS,
                      window_rule="the 30-completed-day (720-hour) participation window (PD27) ending at "
                                  "the 2026-08-30T00:00:00.000Z decision is complete: hours 0..719; the "
                                  "31st day exists so that the decision has a full window AND a fill day",
                      bar_convention="bar h = [open(h), open(h) + 3,600,000 ms); close_time = open(h) + "
                                     "3,599,999 ms = the LAST millisecond of the hour (D86; real Binance "
                                     "convention, verified in the plan's facts table)",
                      availability="a bar is available at instant t iff close_time < t (D86/PD6); an "
                                   "equal-to-t close_time is NOT available and does not occur with this "
                                   "convention; a derived UTC daily bar carries its last hourly close_time"),
        instruments=instruments_doc,
        price_paths={inst["id"]: [dict(from_hour=h, from_instant=iso(hour_open_ms(h)), price=p)
                                  for h, p in inst["trade"]] for inst in INSTRUMENTS + [SPOT]},
        mark_paths={inst["id"]: [dict(from_hour=h, from_instant=iso(hour_open_ms(h)), mark_close=p)
                                 for h, p in inst["mark"]] for inst in INSTRUMENTS},
        mark_series_note="marks are a SEPARATE hourly series (markPriceKlines, [G p.13, 17]) so mark and "
                         "trade prices can differ: AAAUSDT on 2026-08-08 trades at 41,000.00 while its mark "
                         "closes at 42,500.00 (the mark/trade dislocation of [G p.19]); a settlement uses "
                         "the mark close of the bar ending at the settlement instant (D86)",
        hourly_quote_volume={"rule": "quote_volume = price x hourly base volume (the fixture's bars are "
                                     "flat within the hour, so a per-hour representative price is exact); "
                                     "the participation cap uses the trailing 720-hour MEDIAN (PD27)",
                             "medians_at_the_2026_08_30T00_00Z_decision": {
                                 iid: dict(median=N(w.median_hourly_quote_volume(iid, WINDOW_DECISION_HOUR),
                                                    f"median of {PARTICIPATION_WINDOW_HOURS} hourly quote "
                                                    f"volumes (the value at positions 360/361 of the "
                                                    f"ordered multiset) = {_dec(w.median_hourly_quote_volume(iid, WINDOW_DECISION_HOUR))}"),
                                           cap_notional=N(w.median_hourly_quote_volume(iid, WINDOW_DECISION_HOUR) / 1000,
                                                          "0.001 x median ([G p.18] participation cap)"),
                                           multiset=window_multiset(w, iid, WINDOW_DECISION_HOUR))
                                 for iid in PERP_IDS},
                             "spot_AAAUSDT_SPOT": dict(
                                 median=N(w.median_hourly_quote_volume(SPOT["id"], WINDOW_DECISION_HOUR),
                                          f"= {_dec(w.median_hourly_quote_volume(SPOT['id'], WINDOW_DECISION_HOUR))}"),
                                 cap_notional=N(w.median_hourly_quote_volume(SPOT["id"], WINDOW_DECISION_HOUR) / 1000,
                                                "0.001 x median"))},
        funding=dict(
            schedule={"8h_instruments": [i["id"] for i in INSTRUMENTS if i["funding_interval_hours"] == 8],
                      "4h_instruments": [i["id"] for i in INSTRUMENTS if i["funding_interval_hours"] == 4],
                      "rule": "actual settlement events at 00:00/08:00/16:00 (8h) and "
                              "00:00/04:00/08:00/12:00/16:00/20:00 (4h) UTC, one row per event in "
                              "funding.csv; several settlements in a day are added with their actual rates "
                              "and notionals, never on an imposed schedule ([G p.18])"},
            settlement_mark_convention="VENUE convention (PB1 slice verification 2026-10-11; coordinator "
                                       "correction, D98 pending): the settlement mark = the OPEN of the hourly "
                                       "markPriceKlines bar whose open_time equals the funding settlement time "
                                       "floored to the hour (75/93 and 77/93 exact matches on 186 real "
                                       "settlements); the archived fundingTime can sit 1 ms off the hour and "
                                       "is floored before the lookup. The D86 'close of the previous bar' "
                                       "sentence is published as a labelled ALTERNATIVE in every funding event.",
            base_rate={k: S(v) for k, v in FUNDING_BASE_RATE.items()},
            overrides=[dict(instrument=k[0], hour=k[1], calc_time=iso(hour_open_ms(k[1])), rate=S(v))
                       for k, v in sorted(FUNDING_OVERRIDES.items())],
            milliseconds_artifacts=[dict(instrument=k[0], hour=k[1], calc_time=iso(hour_open_ms(k[1]) + v),
                                         raw_calc_time_ms=str(hour_open_ms(k[1]) + v), ms_offset=v)
                                    for k, v in sorted(FUNDING_MS_OFFSETS.items())],
            sign_convention="[G p.17]: cash flow = -q x M x f; positive f means longs pay; the position "
                            "actually held at settlement pays, not the next target",
            unit_conversion="funding.csv rates are DECIMALS (0.0001 = 1 bp); a percent source is converted "
                            "exactly once ([G p.13, 33])"),
        zero_volume_windows=zero_windows,
        other_stress_elements=dict(
            mark_trade_dislocation="AAAUSDT 2026-08-08 (day 8): trade 41,000.00, mark close 42,500.00, and "
                                   "the 2026-08-09T00:00:00.000Z settlement mark is 42,500.00 (D86)",
            untradeable_asset_window="DDDUSDT 2026-08-09T00:00:00.000Z .. 2026-08-09T05:59:59.999Z: volume 0 "
                                     "in six hourly bars; capacity is zero ([G p.14])",
            adverse_move_stress="05_carry.yaml adverse_move_stress (+30% perp move)"),
        parameters_used=[
            dict(path="costs.total_bp_per_side", value=10, detail="5 bp taker fee + 2 bp half-spread + "
                 "3 bp slippage/impact, fractions of FILLED notional", source="PD10; [G p.18] worked decomposition"),
            dict(path="costs.cost_scenario_multipliers", value=[1, 2, 3], source="PD10; [G p.18] stress at 1x/2x/3x"),
            dict(path="capacity.hourly_volume_participation_max", value="0.001", source="[G p.35, p.18]"),
            dict(path="capacity.participation_window_days", value=30, source="PD27"),
            dict(path="risk.starting_equity_usd", value=100000, source="PD21"),
            dict(path="risk.cash_buffer_fraction", value="0.02", source="PD21"),
            dict(path="risk.target_gross_exposure_max", value="0.98", source="PD21 (the rebalance's gross is 0.93763 <= 0.98)"),
            dict(path="accounting.baseline_fill_instant", value="open of the first hourly bar opening one "
                 "hour after the decision instant", source="PD20/D83"),
            dict(path="accounting.stress_fill_instant", value="open of the hourly bar opening two hours "
                 "after the decision instant", source="PD20/D83 (not used by a fill here)"),
            dict(path="accounting.round_toward_zero_to_the_lot_step", value=True, source="PD9"),
            dict(path="accounting.minimum_notional_tested_after_rounding", value=True, source="PD9"),
            dict(path="accounting.fees_charged_on", value="filled_notional_only", source="PD9; [G p.17]"),
            dict(path="accounting.funding_cash_flow", value="-q x M x f, charged on the position held at "
                 "settlement", source="[G p.17]"),
            dict(path="accounting.settlement_mark", value="the OPEN of the hourly markPriceKlines bar whose "
                 "open_time equals the settlement time floored to the hour (venue convention)",
                 source="PB1 slice verification 2026-10-11 (75/93, 77/93 exact matches); coordinator "
                        "correction, D98 pending; the D86 close-of-previous-bar sentence is the labelled "
                        "alternative and is still used by the class-(ii) fixture's B ordering"),
            dict(path="accounting.no_auto_retry", value=True, source="PD24"),
            dict(path="accounting.within_timestamp_ordering", value="both plausible orderings computed and "
                 "the sensitivity reported", source="[G p.17] PB3 acceptance"),
            dict(path="risk.carry_total_committed_capital", value="1.15E (0.5E spot + 0.65E collateral)",
                 source="PD16 v2 / D84"),
            dict(path="risk.quote_currency_convention", value="USDC-margined and USDT-margined perps both "
                 "eligible, ranked at par 1 USDC = 1 USDT, convention disclosed", source="PD28"),
            dict(path="tolerance.parity_per_event_bound", value="max($0.01, 2 x lot-step notional at that "
                 "event's price); total = sum of bounds capped at 1 bp x mean equity", source="PD13 v2 / D85; [G p.19]"),
            dict(path="tolerance.small_fixture_cash_abs_usd", value="0.01", source="[G p.19]"),
            dict(path="missing_data.reason_codes", value=["pre_listing", "no_trade", "outage",
                 "late_publication", "schema_error", "terminated", "unknown"], source="[G p.7]"),
            dict(path="decision.decision", value="daily_00_UTC", source="[G p.35]"),
            dict(path="decision.decision_cutoff", value="close_time strictly before the decision instant",
                 source="PD6; D86"),
            dict(path="engine_independence", value="the fast engine must not import or share state with the "
                 "slow event reference", source="docs/plan_phase0b.md PB3; [G p.19]"),
        ],
        ledger_conventions=dict(
            position="signed base quantity after applying the contract multiplier ([G p.17]; multiplier 1 here)",
            collateral="the futures/margin wallet convention: entering a perpetual does not move the wallet; "
                       "realized P&L, fees and funding DO; equity = wallet + unrealized P&L, which makes the "
                       "[G p.17] identity dEquity = sum(cash flows) + d(unrealized P&L) hold literally (reading R-1)",
            unrealized="sum over held contracts of q x (mark - entry)",
            realized="(fill price - entry price) x signed quantity closed by the trade, credited to the wallet",
            marks="mark_close of the hourly mark bar immediately before the event instant (D86 availability)",
            spot_leg="the carry spot leg uses the spot convention: cash pays the notional; equity = cash + q x mark",
        ),
        scenario_programs=PROGRAMS,
        readings=[
            dict(id="R-1", text="the perpetual ledger uses the futures/margin wallet convention (collateral "
                 "wallet + unrealized P&L); the equity engine's convention (0A WP3 C16) credits sale proceeds "
                 "to cash, but a perpetual is an unfunded derivative contract and [G p.17] states the identity "
                 "as 'mark-to-market account change = the sum of all cash flows plus the change in unrealized "
                 "P&L', which this convention satisfies literally"),
            dict(id="R-2", text="the opening state of the ordering fixtures is a declared input (q, entry, "
                 "wallet) with its derivation from the entry fee; the fixture isolates the ORDER question"),
            dict(id="R-3", text="marks are flat within the hour (a per-hour series); fills happen at the "
                 "bar open, marks at the bar close; marks.csv and bars.csv are independent series"),
            dict(id="R-4", text="rebalance sizing uses the PD20 fill-bar open as the reference price and the "
                 "equity at the fill instant ([G p.17] 'desired quantities from current equity, target "
                 "weights, reference prices and multipliers' does not fix the reference price); the "
                 "alternative (sizing at the signal price) changes only the DDD order's remainder, not any "
                 "filled quantity, and is noted in SCHEMA.md"),
            dict(id="R-5", text="carry leg sizing: 0.5E/(1+c)/P lot-rounded toward zero, matched at the "
                 "smaller quantity; see the escalation note in SCHEMA.md (PD16 '50% each' vs [G p.16] "
                 "'matched base quantities')"),
            dict(id="R-6", text="the rebalance's sizes are computed with the trailing 720-hour median quote "
                 "volume at the decision instant; medians and their multisets are published in this file"),
            dict(id="R-7", text="the ordering fixtures supply the event timestamps directly (a 07:00 decision "
                 "filling at 08:00) to force a same-timestamp collision; baseline decisions are daily 00:00 "
                 "UTC (crypto_spec decision.daily_00_UTC) and under PD20 cannot collide with 00:00/08:00/16:00 "
                 "settlements, so this exercises the engine's within-timestamp rule, not a baseline schedule"),
            dict(id="R-8", text="pre_listing/no_trade/outage/terminated are not exercised: the world starts "
                 "with every instrument live; the untradeable window is the only no-capacity case"),
            dict(id="R-9", text="the settlement mark follows the VENUE convention verified by the PB1 slice "
                 "(the OPEN of the mark bar whose open_time equals the settlement time floored to the hour; "
                 "a 1 ms fundingTime artefact is floored first).  The superseded D86 close-of-previous-bar "
                 "reading is published as a labelled alternative on every funding event and is the B "
                 "ordering of the class-(ii) fixture; where the two differ the fixture shows both numbers"),
            dict(id="R-10", text="every hourly mark bar of this world is flat (mark_open = mark_close = the "
                 "hour's mark), so the venue settlement mark equals the settlement hour's mark; a stepped "
                 "mark series is still exercised (the 2026-08-08 dislocation) because the steps sit at "
                 "bar boundaries"),
        ],
        design_intent=dict(
            AAAUSDT="8h-funding workhorse: fixed-quantity long and short books, the funding-sign book, the "
                    "mark/trade dislocation day (2026-08-08) and the 42,310.00 reference mark",
            BBBUSDT="8h-funding short book, the negative rate -0.00015 and the class-(ii) mark-vs-fund step",
            CCCUSDT="flat price: the participation-capped partial fill (the cap binds: 24,000.00 of a "
                    "desired 50,000.00)",
            DDDUSDT="cheap coin: the lot-rounding remainder, the min-notional drop and the untradeable window",
            EEEUSDT="4h funding interval; the PD13 v2 $0.01 tolerance branch; the parity ledger",
            FFFUSDC="USDC-margined variant: the quote-currency convention at par (PD28)",
            AAAUSDT_SPOT="the spot leg of the carry book",
        ),
        unresolved_pointer="the UNRESOLVED list and the escalations live in tests/fixtures/hand/pb3/SCHEMA.md "
                           "section 6; nothing there is decided by this fixture",
    ))


if __name__ == "__main__":
    main()
