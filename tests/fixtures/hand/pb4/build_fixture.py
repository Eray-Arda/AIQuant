#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""GENERATOR of the PB4 hand fixtures (tests/fixtures/hand/pb4/).

Independent fixture author for AI Quant Phase 0B work package PB4 (crypto cost model, risk
constraints and stress fixtures, [G p.18, 19]).  Expected values were derived BY HAND-STYLE
ARITHMETIC (exact Fractions; irrational roots kept symbolic with exact radicands) from [G] =
docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf pages 18 and 19 (read in
full), docs/plan_phase0b.md (PD10, PD13 v2, PD16 v2, PD20, PD21, PD24, PD27, PD28; PB4 section),
docs/decision_log.md D82-D88, D98, D99 and specs/crypto_spec.yaml (authored against DRAFT_v1; now
FROZEN_v3 -- the cited leaves are unchanged by the D105 freeze and the v2 + v3 additive amendments),
BEFORE any PB4 production code exists ([G p.8]).  No file under src/ was read; no project code is imported.
Fictional instruments, synthetic prices, the REAL UTC calendar (24/7).  PB4's fixtures start
where the PB3 ledger's accounting ends and do NOT duplicate the PB3 set.

verify_oracle.py is a SEPARATE implementation that re-derives every published number from the raw
CSV/YAML inputs; the two share no code.

Run:  python3 build_fixture.py   (writes bars.csv, marks.csv, spot_bars.csv, funding.csv,
                                  instruments.yaml, 00_inputs.yaml and 01-07*.yaml)
"""
from __future__ import annotations

import csv
import hashlib
import os
from decimal import Decimal, getcontext, ROUND_HALF_EVEN
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
getcontext().prec = 160

# ---------------------------------------------------------------------------------------------------
# A. world timeline (REAL UTC, 24/7; close_time = last millisecond of the hour, D86)
# ---------------------------------------------------------------------------------------------------
START_MS = 1785456000000            # 2026-07-31T00:00:00.000Z (same verified base epoch as pb3)
HOUR_MS = 3600000
N_DAYS = 31
N_HOURS = N_DAYS * 24               # 744 hourly bars, 2026-07-31 .. 2026-08-30
WINDOW_DECISION_HOUR = 720          # 2026-08-30T00:00:00.000Z decision; PD27 window = hours 0..719


def hour_open_ms(h: int) -> int:
    return START_MS + h * HOUR_MS


def close_time_ms(h: int) -> int:
    return hour_open_ms(h) + HOUR_MS - 1


def epoch_days_to_ymd(days: int):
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


def iso(ms: int) -> str:
    sec, msec = divmod(ms, 1000)
    days, rem = divmod(sec, 86400)
    y, mo, d = epoch_days_to_ymd(days)
    hh, rem = divmod(rem, 3600)
    mm, ss = divmod(rem, 60)
    return f"{y:04d}-{mo:02d}-{d:02d}T{hh:02d}:{mm:02d}:{ss:02d}.{msec:03d}Z"


def date_of_hour(h: int) -> str:
    return iso(hour_open_ms(h))[:10]


# ---------------------------------------------------------------------------------------------------
# B. instruments (linear stablecoin-margined perpetuals, multiplier 1; PB2 table contract)
# ---------------------------------------------------------------------------------------------------
# price paths: list of (hour_index, price_string); the value holds from that hour on.
INSTRUMENTS = [
    dict(id="AAAUSDT", base="AAA", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="0.001", tick_size="0.1",
         min_notional="100.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=2500, rate="0.0001",
         role="workhorse: the 30% one-day adverse move (2026-08-30T00:00Z, 30000.00 -> 39000.00), "
              "the trade/mark dislocation (2026-08-08T00:00Z: trade 29000.00 vs mark 32000.00), "
              "covariance asset A, the big-lot tolerance events",
         trade=[(0, "30000.00"), (24, "28000.00"), (48, "30000.00"), (192, "29000.00"),
                (216, "30000.00"), (480, "31000.00"), (648, "28000.00"), (696, "30000.00"),
                (720, "39000.00")],
         mark=[(0, "30000.00"), (24, "28000.00"), (48, "30000.00"), (192, "32000.00"),
               (216, "30000.00"), (480, "31000.00"), (648, "28000.00"), (696, "30000.00"),
               (720, "39000.00")],
         ),
    dict(id="BBBUSDT", base="BBB", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="0.01", tick_size="0.01",
         min_notional="50.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=30000, rate="0.0002",
         role="second price asset (turnover cases, the short side of the 50/50 book); covariance asset B",
         trade=[(0, "1800.00"), (24, "1980.00"), (48, "1620.00")],
         mark=[(0, "1800.00"), (24, "1980.00"), (48, "1620.00")],
         ),
    dict(id="CCCUSDT", base="CCC", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="0.1", tick_size="0.01",
         min_notional="20.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=100000, rate="-0.0001",
         role="flat 120.00 then 126.00 from 2026-08-30T02:00Z: the participation-capped partial "
              "fill, the delay/volume stress and the untradeable held asset "
              "(zero volume 2026-08-28T01:00..06:59.999Z)",
         trade=[(0, "120.00"), (722, "126.00")],
         mark=[(0, "120.00"), (722, "126.00")],
         ),
    dict(id="DDDUSDT", base="DDD", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="1", tick_size="0.001",
         min_notional="10.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=5000000, rate="0.0003",
         role="cheap coin, lot step 1: the funding spike (only override: 2026-08-30T00:00Z, "
              "rate -0.003 = 10x the typical magnitude, signed) and the mid-lot tolerance events",
         trade=[(0, "2.00")], mark=[(0, "2.00")],
         ),
    dict(id="EEEUSDT", base="EEE", quote="USDT", settle="USDT", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="0.001", tick_size="0.0001",
         min_notional="5.00", funding_interval_hours=4, onboard="2026-01-01T00:00:00.000Z",
         volume=40000000, rate="0.00005",
         role="price 2.5000 -> 2.4000 at 2026-08-09T04:00Z: the class-(iii) same-hour "
              "liquidation-check ordering; the $0.01-branch tolerance events",
         trade=[(0, "2.5000"), (220, "2.4000")], mark=[(0, "2.5000"), (220, "2.4000")],
         ),
    dict(id="FFFUSDC", base="FFF", quote="USDC", settle="USDC", venue="binance_usdm",
         contract_type="PERPETUAL", multiplier=1, lot_step="1", tick_size="0.0001",
         min_notional="10.00", funding_interval_hours=8, onboard="2026-01-01T00:00:00.000Z",
         volume=20000000, rate="0.0001",
         role="USDC-margined (PD28 at par): the collateral-depeg stress (PD12 currency limitation)",
         trade=[(0, "5.0000")], mark=[(0, "5.0000")],
         ),
]
SPOT = dict(id="AAAUSDT_SPOT", base="AAA", quote="USDT", settle="USDT", venue="binance_spot",
            contract_type="SPOT", multiplier=1, lot_step="0.001", tick_size="0.1",
            min_notional="10.00", funding_interval_hours=None, onboard="2026-01-01T00:00:00.000Z",
            volume=2000, rate=None,
            role="spot leg of the carry book: 30000.00 -> 39000.00 with the perp",
            trade=[(0, "30000.00"), (720, "39000.00")])

# volume overrides: CCC ran hotter in the last four days of the window; CCC untradeable window
CCC_HOT_HOURS = range(624, 720)                 # 96 hours at 200000
CCC_ZERO_HOURS = range(673, 679)                # 2026-08-28T01:00..06:59.999Z, six zero-volume hours
DDD_SPIKE_HOUR = 720                            # 2026-08-30T00:00Z settlement, rate -0.003
DDD_SPIKE_RATE = "-0.003"


def volume_of(iid: str, h: int) -> int:
    if iid == "CCCUSDT":
        if h in CCC_ZERO_HOURS:
            return 0
        if h in CCC_HOT_HOURS:
            return 200000
        return 100000
    for inst in INSTRUMENTS + [SPOT]:
        if inst["id"] == iid:
            return inst["volume"]
    raise KeyError(iid)


def segments_value(segments, h: int):
    val = None
    for start, p in segments:
        if h >= start:
            val = p
    return val


def funding_hours(iid: str):
    step = next(i["funding_interval_hours"] for i in INSTRUMENTS if i["id"] == iid)
    return list(range(step, N_HOURS, step))


def funding_rate(iid: str, h: int) -> str:
    if iid == "DDDUSDT" and h == DDD_SPIKE_HOUR:
        return DDD_SPIKE_RATE
    return next(i["rate"] for i in INSTRUMENTS if i["id"] == iid)


# ---------------------------------------------------------------------------------------------------
# C. exact-number helpers (the house encoding of pb2/pb3 + the PB4 radical form)
# ---------------------------------------------------------------------------------------------------
class Num(dict):
    """{fraction, decimal, decimal_is_exact, derivation}; flow style in YAML."""


class Rad(dict):
    """{radical: {coefficient, radicand}, decimal, decimal_is_exact, derivation}; flow style."""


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


def sig25(d: Decimal) -> str:
    if d == 0:
        return "0"
    q = d.quantize(Decimal(1).scaleb(d.adjusted() - 25 + 1), rounding=ROUND_HALF_EVEN)
    return format(q, "f")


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


def R(coeff, radicand, derivation: str) -> Rad:
    c = F(coeff)
    r = F(radicand)
    assert r > 0, "radicand must be positive"
    v = (Decimal(c.numerator) / Decimal(c.denominator)) * (
        (Decimal(r.numerator) / Decimal(r.denominator)).sqrt())
    return Rad(radical=dict(coefficient=frac_str(c), radicand=frac_str(r)),
               decimal=sig25(v), decimal_is_exact=False, derivation=derivation)


def S(text) -> str:
    return str(text)


class MyDumper(yaml.SafeDumper):
    pass


def _num_repr(dumper, data):
    return dumper.represent_mapping("tag:yaml.org,2002:map", dict(data), flow_style=True)


MyDumper.add_representer(Num, _num_repr)
MyDumper.add_representer(Rad, _num_repr)
MyDumper.add_representer(F, lambda d, x: d.represent_str(frac_str(x)))

HEADER = ("# PB4 crypto cost-model / risk / stress hand fixture (independent oracle; synthetic world on\n"
          "# the REAL UTC calendar 2026-07-31 .. 2026-08-30, 24/7).  Written by the fixture author from\n"
          "# [G] pages 18 and 19 (read in full) and docs/plan_phase0b.md (PD10, PD13 v2, PD16 v2, PD20,\n"
          "# PD21, PD24, PD27, PD28; PB4), D82-D88, D98, D99, specs/crypto_spec.yaml (authored against\n"
          "# DRAFT_v1; now FROZEN_v3 -- the cited leaves are unchanged by the D105 freeze and the v2 + v3\n"
          "# additive amendments) BEFORE any PB4 production code exists ([G p.8]); no file under src/ was\n"
          "# read.  Every computed number is\n"
          "# {fraction, decimal, decimal_is_exact, derivation}; irrational roots use the radical form\n"
          "# {radical: {coefficient, radicand}, decimal (25 digits), decimal_is_exact: false, derivation}.\n"
          "# Schema, readings and the escalation list: tests/fixtures/hand/pb4/SCHEMA.md.  Generated by\n"
          "# build_fixture.py; re-derived independently by verify_oracle.py.\n")


def write_yaml(name: str, doc: dict):
    with open(os.path.join(HERE, name), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(HEADER)
        yaml.dump(doc, fh, Dumper=MyDumper, sort_keys=False, default_flow_style=False,
                  width=200, allow_unicode=True)


def write_csvs():
    with open(os.path.join(HERE, "bars.csv"), "w", encoding="utf-8", newline="") as fh:
        wr = csv.writer(fh, lineterminator="\n")
        wr.writerow(["instrument", "open_time", "close_time", "open", "high", "low", "close",
                     "volume", "quote_volume"])
        for inst in INSTRUMENTS:
            iid = inst["id"]
            for h in range(N_HOURS):
                p = F(Decimal(segments_value(inst["trade"], h)))
                vol = volume_of(iid, h)
                qv = p * vol
                wr.writerow([iid, hour_open_ms(h), close_time_ms(h), fmt_price(p), fmt_price(p),
                             fmt_price(p), fmt_price(p), vol, fmt_price(qv)])
    with open(os.path.join(HERE, "marks.csv"), "w", encoding="utf-8", newline="") as fh:
        wr = csv.writer(fh, lineterminator="\n")
        wr.writerow(["instrument", "open_time", "close_time", "mark_open", "mark_close"])
        for inst in INSTRUMENTS:
            iid = inst["id"]
            for h in range(N_HOURS):
                p = fmt_price(F(Decimal(segments_value(inst["mark"], h))))
                wr.writerow([iid, hour_open_ms(h), close_time_ms(h), p, p])
    with open(os.path.join(HERE, "spot_bars.csv"), "w", encoding="utf-8", newline="") as fh:
        wr = csv.writer(fh, lineterminator="\n")
        wr.writerow(["instrument", "open_time", "close_time", "open", "high", "low", "close",
                     "volume", "quote_volume"])
        for h in range(N_HOURS):
            p = F(Decimal(segments_value(SPOT["trade"], h)))
            vol = SPOT["volume"]
            wr.writerow([SPOT["id"], hour_open_ms(h), close_time_ms(h), fmt_price(p), fmt_price(p),
                         fmt_price(p), fmt_price(p), vol, fmt_price(p * vol)])
    with open(os.path.join(HERE, "funding.csv"), "w", encoding="utf-8", newline="") as fh:
        wr = csv.writer(fh, lineterminator="\n")
        wr.writerow(["instrument", "calc_time", "funding_interval_hours", "rate"])
        for inst in INSTRUMENTS:
            iid = inst["id"]
            for h in funding_hours(iid):
                wr.writerow([iid, iso(hour_open_ms(h)), inst["funding_interval_hours"],
                             funding_rate(iid, h)])
    doc = dict(schema_version=1, fixture="pb4/instruments",
               note="instrument metadata rows (all fictional; multiplier 1; PB2 table contract shape)",
               instruments=[dict(  # instrument_id = <venue>:<SYMBOL> (PD5)
                   instrument_id=f"{i['venue']}:{i['id']}", symbol=i["id"], venue=i["venue"],
                   base=i["base"], quote=i["quote"], settlement_currency=i["settle"],
                   contract_type=i["contract_type"], multiplier=i["multiplier"],
                   lot_step=i["lot_step"], tick_size=i["tick_size"], min_notional=i["min_notional"],
                   funding_interval_hours=i["funding_interval_hours"], onboard=i["onboard"],
                   role=i["role"]) for i in INSTRUMENTS + [SPOT]])
    with open(os.path.join(HERE, "instruments.yaml"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(HEADER)
        yaml.dump(doc, fh, Dumper=MyDumper, sort_keys=False, default_flow_style=False, width=200)


def fmt_price(x: F) -> str:
    d, exact = decimal_display(x)
    assert exact
    return d


def gross(w) -> F:
    return sum(abs(F(v)) for v in w.values())


def net(w) -> F:
    return sum(F(v) for v in w.values())


def sqrt_parts(x):
    """sqrt(x) = (s/d) * sqrt(r) with s, r from factoring x = n/d (r squarefree)."""
    x = F(x)
    m = x.numerator * x.denominator
    s, r, i = 1, m, 2
    while i * i <= r:
        while r % (i * i) == 0:
            r //= i * i
            s *= i
        i += 1
    return F(s, x.denominator), F(r)


def sqrt_exact(x):
    """Exact rational square root; raises unless x is a perfect rational square."""
    s, r = sqrt_parts(x)
    assert r == 1, f"not a perfect square: {x}"
    return F(s)


# ---------------------------------------------------------------------------------------------------
# D. 00_inputs.yaml (world description; static inputs, no computed numbers)
# ---------------------------------------------------------------------------------------------------
def file00():
    med_hours = [h for h in range(WINDOW_DECISION_HOUR)]
    multiset = {}
    for h in med_hours:
        multiset[volume_of("CCCUSDT", h)] = multiset.get(volume_of("CCCUSDT", h), 0) + 1
    ms = sorted(multiset.items())
    counts = [c for _, c in ms]
    vals = [v for v, _ in ms]
    n = sum(counts)
    pos = counts[0]
    med_pair = []
    for v, c in ms:
        lo, hi = pos + 1, pos + c
        if lo <= n // 2 <= hi:
            med_pair.append(v)
        if lo <= n // 2 + 1 <= hi:
            med_pair.append(v)
        pos += c
    assert med_pair == [100000, 100000]
    doc = dict(schema_version=1, fixture="pb4/00_inputs",
               purpose="world description and anchors of the PB4 risk/stress fixture set: PB4's "
                       "fixtures start where the PB3 ledger's accounting ends (risk layer and stress "
                       "set), reusing the pb3 world style",
               guide_refs=["G p.8", "G p.17", "G p.18", "G p.19"],
               plan_refs=["docs/plan_phase0b.md PB4, PD10, PD13 v2, PD16 v2, PD20, PD21, PD24, PD27, PD28",
                          "docs/decision_log.md D82-D88, D98, D99",
                          "specs/crypto_spec.yaml (authored against DRAFT_v1; now FROZEN_v3 -- the cited "
                          "leaves are unchanged by the D105 freeze and the v2 + v3 additive amendments)"],
               calendar=dict(kind="REAL UTC days and hours, 24/7 (no sessions)",
                             first_instant=iso(hour_open_ms(0)), last_instant=iso(close_time_ms(N_HOURS - 1)),
                             hourly_bars_per_instrument=N_HOURS, days=N_DAYS,
                             window_rule="the PD27 30-completed-day (720-hour) participation window "
                                         "ending at the 2026-08-30T00:00:00.000Z decision covers hours "
                                         "0..719; the extra day gives that decision a fill day",
                             bar_convention="close_time = open + 3,599,999 ms (D86); bar available at t "
                                            "iff close_time < t (PD6)"),
               instruments=[dict(symbol=i["id"], venue=i["venue"], base=i["base"], quote=i["quote"],
                                 lot_step=i["lot_step"], tick_size=i["tick_size"],
                                 min_notional=i["min_notional"],
                                 funding_interval_hours=i["funding_interval_hours"],
                                 base_hourly_volume_units=S(i["volume"]), role=i["role"])
                            for i in INSTRUMENTS + [SPOT]],
               price_paths={i["id"]: [dict(from_hour=h, from_instant=iso(hour_open_ms(h)), price=p)
                                      for h, p in i["trade"]] for i in INSTRUMENTS + [SPOT]},
               mark_paths={i["id"]: [dict(from_hour=h, from_instant=iso(hour_open_ms(h)), mark=p)
                                     for h, p in i["mark"]] for i in INSTRUMENTS},
               volume_series=dict(
                   note="hourly BASE-token volume; quote_volume in bars.csv = price x volume",
                   ccc_special=["hours 624..719: 200000 (venue ran hotter)",
                                "hours 673..678: 0 (the untradeable window; no_trade, never a "
                                "zero-filled capacity)"],
                   ccc_window_multiset=[dict(volume=S(v), hours=S(c)) for v, c in ms],
                   ccc_median_volume=S(100000),
                   ccc_median_quote_volume=S(120 * 100000),
                   ccc_participation_cap_usd=S("12000.00"),
                   derivation="PD4 median of the 720-hour window (positions 360/361) = 100000; "
                              "quote median = 120.00 x 100000 = 12000000; cap = 0.001 x 12000000 = "
                              "12000.00 (policy.capacity.hourly_volume_participation_max, [G p.18, 35])"),
               funding=dict(schedule="8h at 00/08/16 UTC for all perpetuals except EEEUSDT (4h at "
                                     "00/04/08/12/16/20); settlement events only, actual archived rates",
                            typical_rates={i["id"]: i["rate"] for i in INSTRUMENTS if i["rate"]},
                            override=dict(instrument="DDDUSDT", instant=iso(hour_open_ms(DDD_SPIKE_HOUR)),
                                          rate=DDD_SPIKE_RATE,
                                          note="the funding spike: magnitude 10x the typical 0.0003, "
                                               "sign flipped for a receiver; a separate adverse "
                                               "scenario, never the signed funding multiplied by two "
                                               "[G p.18] (PB4 file 04 s3)"),
                            settlement_mark="the venue convention (D98): the open of the hourly "
                                            "markPriceKlines bar whose open_time equals the settlement "
                                            "time floored to the hour; this world's mark bars are "
                                            "flat, so the settlement mark is the settlement hour's mark"),
               zero_volume_windows=dict(CCCUSDT=["2026-08-28T01:00:00.000Z .. 2026-08-28T06:59:59.999Z "
                                                 "(hours 673..678, no_trade)"]),
               input_parameters=[
                   dict(id="R-cost", value="taker 5 bp + half-spread 2 bp + slippage 3 bp = 10 bp per side at 1x/2x/3x",
                        source="specs/crypto_spec.yaml costs.* (PD10); [G p.18]",
                        alternatives="declared scenario only unless an archived fee schedule is recorded"),
                   dict(id="R-gross", value="PD21 target gross <= 0.98 with a 2% cash buffer; [G p.19] outer cap 1.0",
                        source="specs/crypto_spec.yaml risk.target_gross_exposure_max / cash_buffer_fraction (PD21)",
                        alternatives="a candidate above 0.98 is scaled multiplicatively to exactly 0.98"),
                   dict(id="R-caps-order", value="(a) inverse-vol raw -> (b) vol scalar -> (c) leg cap 0.5 -> (d) instrument cap 0.10 -> (e) final gross scale; capped excess stays cash",
                        source="[G p.19] 'apply exposure and concentration caps after scaling'; 'unallocated weight remains cash'",
                        alternatives="instrument cap before leg cap; redistribution of capped excess (not the fixture reading)"),
                   dict(id="R-scalar", value="k = 0.10 / (sigma_daily(w) * sqrt(365)); sigma_daily(w) = sqrt(w' Sigma w); population n=30 estimator; trailing 30 completed daily returns, one-day lag",
                        source="specs/crypto_spec.yaml risk.trend_volatility_target_annualized / trend_volatility_covariance_window_days (PD11); baselines.baseline_annualization",
                        alternatives="n-1 estimator; sqrt(252) or sqrt(365) annualization"),
                   dict(id="R-median", value="PD27 window = 30 completed days; median = mean of the two middle values (PD4); participation cap on the quote-volume median",
                        source="specs/crypto_spec.yaml capacity.participation_window_days / participation_measure / order_cap",
                        alternatives="none frozen differently"),
                   dict(id="R-impact", value="impact fraction = Y * daily_vol * sqrt(order_notional/daily_volume); fixture case order 8000000 USD vs daily volume 1000000000 USD, daily vol 3%",
                        source="[G p.18]; specs/crypto_spec.yaml capacity.impact_model / impact_scenario_coefficients_Y",
                        alternatives="Y in {0.5, 1, 2} are scenario coefficients, not estimates"),
                   dict(id="R-margin", value="mm = 1/80 = 0.0125 of notional at the hour's mark; liquidation closes to flat at the hour's mark plus the standard 10 bp cost; check equity < mm x |q| x mark",
                        source="[G p.19] 'conservative buffers' + label 'liquidation realism limited'; PD8; D99 E-1",
                        alternatives="mm 0.05 / 0.005; partial liquidation; no forced-close cost"),
                   dict(id="R-carry-stress", value="spot 0.5E + perp short 0.5E matched at the smaller lot-rounded quantity; collateral 0.65E separate, never netted; 30% adverse move must survive with no spot transfers",
                        source="PD16 v2 / D84; [G p.16, 19]",
                        alternatives="unmatched residual up to one lot (PB3 E-2)"),
                   dict(id="R-delay", value="baseline fill = open of the bar opening 1h after the decision; stress = 2h after",
                        source="specs/crypto_spec.yaml accounting.baseline_fill_instant / stress_fill_instant (PD20/D83)",
                        alternatives="none"),
                   dict(id="R-depeg", value="stablecoin collateral marked at 0.95 of par in the stress; both figures reported; currency limitation stated; no FX series acquired",
                        source="PD12/PD28; [G p.19]; specs/crypto_spec.yaml risk.stablecoin_denominated_reporting",
                        alternatives="0.99 / 0.90 factors; a reliable conversion series (not available in 0B)"),
                   dict(id="R-tolerance", value="per-event bound max(0.01, 2 x lot_step x price); Sigma bounds capped at 1 bp x mean equity; unexplained residual blocks; rounding_event = a fill event",
                        source="PD13 v2 / D85; [G p.19]",
                        alternatives="the small-fixture flat $0.01 applies to PB3's ledger only"),
               ],
               scenario_index=[
                   dict(file="01_turnover.yaml", brief="A: turnover and the cost penalty"),
                   dict(file="02_risk_limits.yaml", brief="B: risk-limit application in the frozen order + the covariance case"),
                   dict(file="03_capacity_impact.yaml", brief="C: participation cap, impact sensitivity, shortfall"),
                   dict(file="04_stress.yaml", brief="D: the five [G p.19] stress scenarios"),
                   dict(file="05_delay_volume.yaml", brief="E: PD20 +1-bar delay and halved volume"),
                   dict(file="06_ordering_iii.yaml", brief="F: class-(iii) same-hour ordering (D99 E-1)"),
                   dict(file="07_tolerance_application.yaml", brief="G: PD13 v2 larger-ledger tolerance application"),
               ],
               readings="the full readings/escalation list is tests/fixtures/hand/pb4/SCHEMA.md section 4 "
                        "(R-cost, R-gross, R-caps-order, R-scalar, R-median, R-impact, R-margin, "
                        "R-carry-stress, R-delay, R-depeg, R-tolerance); nothing there is decided by "
                        "this fixture",
               )
    write_yaml("00_inputs.yaml", doc)


# ---------------------------------------------------------------------------------------------------
# E. 01_turnover.yaml -- turnover = sum |target - pretrade| and the implied cost penalty
# ---------------------------------------------------------------------------------------------------
def file01():
    E = F(100000)
    c = F(1, 1000)
    mults = (1, 2, 3)

    def case(pid, pretrade, target, label):
        keys = sorted(set(pretrade) | set(target))
        deltas = {}
        for k in keys:
            d = F(target.get(k, "0")) - F(pretrade.get(k, "0"))
            deltas[k] = N(abs(d), f"|target - pretrade| on {k} = |{frac_str(target.get(k, '0'))} - "
                                  f"{frac_str(pretrade.get(k, '0'))}| = {frac_str(abs(d))}")
        tv = sum(abs(F(target.get(k, "0")) - F(pretrade.get(k, "0"))) for k in keys)
        costs = {}
        for m in mults:
            costs[f"{m}x"] = N(tv * E * c * m,
                               f"cost penalty at {m}x = turnover x equity x 10 bp x {m} = "
                               f"{frac_str(tv)} x 100000 x 0.001 x {m} = {frac_str(tv * E * c * m)}")
        return dict(
            label=label,
            pretrade={k: N(pretrade.get(k, "0"), f"input pretrade weight {k} = {frac_str(F(pretrade.get(k, '0')))}") for k in keys},
            target={k: N(target.get(k, "0"), f"input target weight {k} = {frac_str(F(target.get(k, '0')))}") for k in keys},
            per_asset_abs_delta=deltas,
            turnover=N(tv, "turnover = sum over assets of |target - pretrade| = "
                           + " + ".join(frac_str(abs(F(target.get(k, '0')) - F(pretrade.get(k, '0')))) for k in keys)
                           + f" = {frac_str(tv)}"),
            cost_penalty_usd=costs,
            cost_penalty_derivation="fraction of fill notional per side at 1x/2x/3x ([G p.18]); the "
                                    "turnover cost penalty applies the 10 bp to the full turnover "
                                    "(entries and exits); funding is a separate realized cash flow",
            pretrade_gross=N(gross({k: F(pretrade.get(k, '0')) for k in keys}),
                             "gross = sum |pretrade weights|"),
            target_gross=N(gross({k: F(target.get(k, '0')) for k in keys}),
                           "gross = sum |target weights|"),
            unallocated_stays_cash=True,
        )

    s1 = case("s1_two_asset_plus10_to_minus10",
              {"AAA": "0.10", "BBB": "0.10"}, {"AAA": "-0.10", "BBB": "-0.10"},
              "the [G p.18] turnover example: each asset moves from +10% to -10%, so each move is "
              "20% of equity; two assets -> turnover 0.40")
    s2 = case("s2_entrant_and_exit",
              {"AAA": "0.12", "BBB": "0.10", "CCC": "0"},
              {"AAA": "0", "BBB": "0.10", "CCC": "0.08"},
              "turnover includes entrants and exits: a 12% exit and an 8% entrant, the continuing "
              "asset unchanged")
    s3 = case("s3_exit_only_flat_month",
              {"AAA": "0.05", "BBB": "-0.05"}, {"AAA": "0", "BBB": "-0.05"},
              "a flat month whose ONLY trade is the exit; the exit still enters turnover")
    s4 = case("s4_no_trade_day",
              {"AAA": "0.20", "BBB": "-0.20"}, {"AAA": "0.20", "BBB": "-0.20"},
              "a no-trade day: every target equals its pretrade weight, turnover 0 and cost penalty "
              "0; a zero-turnover DECISION, not a missing value (no reason code applies)")

    doc = dict(schema_version=1, fixture="pb4/01_turnover",
               purposes=["(A) turnover definition sum |target - pretrade| [G p.18]",
                         "the implied cost penalty at the declared 1x/2x/3x cost scenarios (PD10)",
                         "entrants/exits included; a flat month; a no-trade day"],
               guide_refs=["G p.8", "G p.18"], plan_refs=["PD10", "PD21", "PB4"],
               equity=N(E, "starting equity $100,000 (PD21; specs/crypto_spec.yaml risk.starting_equity_usd)"),
               cost_rate=N(c, "10 bp per side = 5 + 2 + 3 (PD10; costs.total_bp_per_side)"),
               sections={k: v for k, v in [("s1", s1), ("s2", s2), ("s3", s3), ("s4", s4)]},
               notes=["PB3 owns the per-fill 5+2+3 arithmetic, the lot rounding and the min-notional "
                      "drop; PB4 applies the cost penalty at the turnover/portfolio layer only",
                      "the cost is a declared conservative scenario, never a venue fee quote [G p.18]"],
               )
    write_yaml("01_turnover.yaml", doc)


# ---------------------------------------------------------------------------------------------------
# F. 02_risk_limits.yaml -- the frozen order: PD21 gross, instrument cap, leg cap, trend book
# ---------------------------------------------------------------------------------------------------
def file02():
    def wnum(w, deriv):
        return {k: N(v, f"{deriv} {k} = {frac_str(F(v))}") for k, v in w.items()}

    def book(w, deriv):
        g = gross(w)
        nn = net(w)
        return dict(weights=wnum(w, deriv),
                    gross=N(g, f"gross = sum |w| = {frac_str(g)}"),
                    net=N(nn, f"net = sum w = {frac_str(nn)}"),
                    unallocated_weight=N(1 - g, f"unallocated = 1 - gross = 1 - {frac_str(g)} = {frac_str(1 - g)} (stays cash, [G p.19])"))

    b0 = dict(label="starting book at gross 1.0, 50/50 long-short (the brief's starting state)",
              **book({"AAA": "0.50", "BBB": "-0.50"}, "starting weight"),
              flags=dict(within_g_page19_cap="gross 1.00 <= 1.0 ([G p.19] total absolute exposure <= 1.0)",
                         breaches_pd21_buffer="gross 1.00 > 0.98: the starting book exceeds the PD21 "
                                              "target gross; candidate books are scaled down (b1)"))
    # b1: candidate gross 1.10 -> scale to 0.98
    cand1 = {"AAA": F(3, 5), "BBB": F(-1, 2)}
    scale1 = F(98, 100) / gross(cand1)
    b1 = dict(label="(i) candidate gross 1.10 breaches the 1.0 cap -> scaled to the PD21 target 0.98",
              candidate=book(cand1, "candidate weight"),
              scale_factor=N(scale1, f"scale = 0.98 / 1.10 = {frac_str(scale1)} (PD21 target gross / candidate gross)"),
              scaled=book({k: v * scale1 for k, v in cand1.items()}, f"scaled weight = candidate x {frac_str(scale1)}, "),
              note="multiplicative scale keeps the long/short shape; unallocated 0.02 = the PD21 cash buffer")
    # b2: instrument cap 12% -> 10%
    cand2 = {"AAA": F(12, 100), "CCC": F(8, 100), "BBB": F(-1, 10)}

    def cap_instrument(w):
        out = {}
        for k, v in w.items():
            v = F(v)
            out[k] = min(v, F(1, 10)) if v > 0 else max(v, F(-1, 10))
        return out

    capped2 = cap_instrument(cand2)
    b2 = dict(label="(ii) one instrument at 12% -> capped to 10% of equity; the 2% excess stays cash",
              candidate=book(cand2, "candidate weight"),
              cap=N(F(1, 10), "instrument cap = 10% of equity (specs/crypto_spec.yaml "
                              "risk.instrument_weight_max; [G p.19])"),
              capped=book(capped2, "capped weight"),
              excess_to_cash=N(F(12, 100) - F(1, 10), "AAA excess = 0.12 - 0.10 = 0.02 -> cash; not "
                                                     "redistributed ([G p.19] unallocated weight remains cash)"),
              note="the candidate gross 0.30 was already <= 0.98, so no gross scale precedes the cap; "
                   "the other instruments are already within the cap; caps apply after scaling ([G p.19])")
    # b3: leg at 0.60 -> 0.50, then the PD21 gross scale
    cand3 = {"AAA": F(35, 100), "CCC": F(25, 100), "BBB": F(-1, 2)}
    legscale = F(1, 2) / F(60, 100)
    afterleg = {k: (v * legscale if F(v) > 0 else v) for k, v in cand3.items()}
    grossscale = F(98, 100) / gross(afterleg)
    aftergross = {k: v * grossscale for k, v in afterleg.items()}
    b3 = dict(label="(iii) long leg at 0.60 -> scaled to the 0.50/side cross-sectional target; then "
                    "the PD21 gross scale to 0.98",
              candidate=book(cand3, "candidate weight"),
              long_leg_before=N(F(60, 100), "long leg = 0.35 + 0.25 = 0.60 ([G p.19] target each side "
                                            "at 0.5)"),
              leg_scale=N(legscale, f"leg scale = 0.50 / 0.60 = {frac_str(legscale)} (applies to the "
                                    "long leg only; the short leg 0.50 is already at target)"),
              after_leg_cap=book(afterleg, f"leg-capped weight = candidate x {frac_str(legscale)} for "
                                           "the long leg, "),
              gross_scale=N(grossscale, f"gross scale = 0.98 / 1.00 = {frac_str(grossscale)} (after the "
                                        "leg cap the gross is exactly 1.00, above PD21's 0.98)"),
              final=book(aftergross, f"final weight = leg-capped x {frac_str(grossscale)}, "),
              note="order applied: leg cap then gross scale (reading R-caps-order; alternatives in "
                   "SCHEMA.md section 4). This section ISOLATES the leg rule: its candidate weights "
                   "exceed the 10% instrument cap on purpose (that cap is fixtured separately in b2); "
                   "the combined pipeline order is R-caps-order in SCHEMA.md section 4")
    # b4: trend book with the hand covariance case
    retA = [F(2, 100)] * 15 + [F(-2, 100)] * 15
    retB = [F(1, 100)] * 10 + [F(-1, 100)] * 5 + [F(1, 100)] * 5 + [F(-1, 100)] * 10
    n = F(len(retA))
    mA = sum(retA) / n
    mB = sum(retB) / n
    varA = sum((r - mA) ** 2 for r in retA) / n
    varB = sum((r - mB) ** 2 for r in retB) / n
    cov = sum((a - mA) * (b - mB) for a, b in zip(retA, retB)) / n
    volA = sqrt_exact(varA)
    volB = sqrt_exact(varB)
    corr = cov / (volA * volB)
    signA, signB = F(1), F(-1)
    raw = {"AAA": signA / volA, "BBB": signB / volB}
    wnorm = {k: v / gross(raw) * F(98, 100) for k, v in raw.items()}
    qterms = {
        "AAA_sq_term": wnorm["AAA"] ** 2 * varA,
        "BBB_sq_term": wnorm["BBB"] ** 2 * varB,
        "cross_term": 2 * wnorm["AAA"] * wnorm["BBB"] * cov,
    }
    qform = sum(qterms.values())
    sd_c, sd_r = sqrt_parts(qform)
    sann_q = qform * 365
    sann_c, sann_r = sqrt_parts(sann_q)
    kc, kr = sqrt_parts(F(1, 100) / sann_q)
    scaled = {k: (wnorm[k] * kc, kr) for k in wnorm}

    def cap_comparison(k):
        coeff, rad = scaled[k]
        return coeff ** 2 * rad > F(1, 100)          # |coeff|.sqrt(rad) > 0.10, exact

    def capped_node(k):
        coeff, rad = scaled[k]
        if cap_comparison(k):
            v = F(1, 10) if coeff > 0 else F(-1, 10)
            return N(v, f"capped weight {k} = sign x 0.10: the cap binds because "
                        f"|scaled|^2 x radicand = {frac_str(coeff ** 2 * rad)} > 0.01 exactly")
        return R(coeff, rad, f"capped weight {k} = the scaled weight (cap does not bind)")

    wreal = {k: (F(1, 10) if scaled[k][0] > 0 else F(-1, 10)) for k in scaled}
    qform_real = wreal["AAA"] ** 2 * varA + wreal["BBB"] ** 2 * varB + 2 * wreal["AAA"] * wreal["BBB"] * cov
    r_c, r_r = sqrt_parts(qform_real * 365)
    b4 = dict(
        label="(iv) trend book: inverse-30d-vol raw weights -> 10% annualized lagged-covariance scalar "
              "-> caps AFTER scaling -> realized exposure",
        inputs=dict(
            returns_window="30 completed daily returns, ending the UTC day before the decision "
                           "(PD11: trailing 30, one-day lag)",
            returns_AAA=dict(values=[S(fmt_price(r)) for r in retA], mean=N(mA, "mean of the 30 returns (population)"),
                             variance=N(varA, "population variance = sum (r - mean)^2 / 30"),
                             vol=N(volA, "daily vol = sqrt(variance) = sqrt(1/2500) = 1/50 exactly")),
            returns_BBB=dict(values=[S(fmt_price(r)) for r in retB], mean=N(mB, "mean of the 30 returns (population)"),
                             variance=N(varB, "population variance = sum (r - mean)^2 / 30"),
                             vol=N(volB, "daily vol = sqrt(variance) = sqrt(1/10000) = 1/100 exactly")),
            sign_AAA=N(signA, "trend sign from the declared cumulative 90-day return (+12% -> +1)"),
            sign_BBB=N(signB, "trend sign from the declared cumulative 90-day return (-8% -> -1)"),
        ),
        covariance_2x2=dict(
            var_AAA=N(varA, "sigma_AAA^2 = sum (r - mean)^2 / 30 = (15 x 0.0004 + 15 x 0.0004)/30 = 0.0004 = 1/2500 (exact)"),
            var_BBB=N(varB, "sigma_BBB^2 = (30 x 0.0001)/30 = 0.0001 = 1/10000 (exact)"),
            cov_AAA_BBB=N(cov, "cov = sum (rA - meanA)(rB - meanB) / 30: products +0.0002 on 10 days, "
                               "-0.0002 on 5, -0.0002 on 5, +0.0002 on 10 -> sum 0.002 -> /30 = 1/15000 (exact)"),
            correlation=N(corr, "rho = cov / (sigma_A sigma_B) = (1/15000)/(0.02 x 0.01) = 1/3 (exact)"),
        ),
        raw_weights={k: N(v, f"raw weight {k} = sign / daily vol = {frac_str(v)}") for k, v in raw.items()},
        normalized=dict(
            gross_before=N(gross(raw), "sum |raw| = 50 + 100 = 150"),
            weights={k: N(v, f"normalized weight {k} = raw x 0.98 / 150 = {frac_str(v)} (scale to gross 0.98, PD22)") for k, v in wnorm.items()},
        ),
        quadratic_form=dict(
            terms={k: N(v, f"term = {frac_str(v)}") for k, v in qterms.items()},
            wT_Sigma_w=N(qform, "w' Sigma w = wA^2 varA + wB^2 varB + 2 wA wB cov = "
                                f"{frac_str(qterms['AAA_sq_term'])} + {frac_str(qterms['BBB_sq_term'])} + "
                                f"{frac_str(qterms['cross_term'])} = {frac_str(qform)} (exact; "
                                "LCM 337500000)"),
            exactness="all Fraction steps exact; the next step (sqrt) is irrational",
        ),
        scalar=dict(
            sigma_daily=R(sd_c, sd_r, f"sigma_daily = sqrt({frac_str(qform)}) = {frac_str(sd_c)} x sqrt({frac_str(sd_r)}); "
                                      "SQRT STEP: irrational (exact radicand published, 25-digit decimal)"),
            sigma_annualized=R(sann_c, sann_r, f"sigma_ann = sigma_daily x sqrt(365) = {frac_str(sann_c)} x "
                                               f"sqrt({frac_str(sann_r)}) (3 x 365 = 1095 kept under the "
                                               "root; reading R-scalar)"),
            k=R(kc, kr, f"k = 0.10 / sigma_ann = {frac_str(kc)} x sqrt({frac_str(kr)}); irrational; target "
                        "10% annualized (PD11)"),
        ),
        scaled_weights={k: R(scaled[k][0], scaled[k][1], f"scaled weight {k} = normalized x k = "
                                                         f"{frac_str(scaled[k][0])} x sqrt({frac_str(scaled[k][1])}) (still irrational)") for k in scaled},
        caps=dict(
            rule="instrument cap 0.10 applied AFTER scaling ([G p.19]); binding decided by the exact "
                 "comparison |coeff|^2 x radicand > 1/100 (no float)",
            cap_binds_AAA=cap_comparison("AAA"), cap_binds_BBB=cap_comparison("BBB"),
            capped_weights={k: capped_node(k) for k in sorted(scaled)},
        ),
        realized=dict(
            final_weights={k: N(v, f"final weight {k} = {frac_str(v)}") for k, v in wreal.items()},
            gross=N(gross(wreal), "realized gross = 0.10 + 0.10 = 0.20"),
            net=N(net(wreal), "realized net = 0.10 - 0.10 = 0.00"),
            unallocated=N(1 - gross(wreal), "unallocated = 1 - 0.20 = 0.80 stays cash"),
            realized_annualized_vol=R(r_c, r_r, "realized sigma_ann(w_final) = sqrt(w_final' Sigma "
                                                f"w_final x 365): {frac_str(qform_real)} x 365 under the root"),
            note="the 10% volatility target is a convention, not a promise ([G p.19]); with the 10% "
                 "instrument cap binding on both assets the realized exposure sits below the target "
                 "and the target is not reachable by a 2-asset capped book (the reason caps apply "
                 "AFTER scaling and realized exposure is reported)",
        ),
    )
    doc = dict(schema_version=1, fixture="pb4/02_risk_limits",
               purposes=["(B) risk-limit application in the frozen order",
                         "b0 starting book; b1 gross breach -> 0.98; b2 instrument 12% -> 10%; "
                         "b3 leg 0.6 -> 0.5 (+ gross scale); b4 trend book + the 2x2 covariance case"],
               guide_refs=["G p.8", "G p.19"], plan_refs=["PD11", "PD21", "PD22", "PB4"],
               sections=dict(b0_starting_book=b0, b1_gross_breach=b1, b2_instrument_cap=b2,
                             b3_leg_cap=b3, b4_trend_book_covariance=b4),
               notes=["caps apply after scaling and the realized exposure is reported ([G p.19])",
                      "dollar neutrality is not beta neutrality ([G p.19]); no label here claims beta "
                      "neutrality"],
               )
    write_yaml("02_risk_limits.yaml", doc)


# ---------------------------------------------------------------------------------------------------
# G. 03_capacity_impact.yaml -- participation cap (PD27), impact sensitivity, shortfall
# ---------------------------------------------------------------------------------------------------
def file03():
    E = F(100000)
    c = F(1, 1000)
    win = list(range(WINDOW_DECISION_HOUR))          # hours 0..719 = the PD27 30-completed-day window
    vols = [volume_of("CCCUSDT", h) for h in win]
    multiset = {}
    for v in vols:
        multiset[v] = multiset.get(v, 0) + 1
    vs = sorted(vols)
    med_vol = F(vs[359] + vs[360], 2)                # PD4: mean of positions 360/361 (1-based)
    px = F(120)                                      # CCC price over the window (step comes at h722)
    quote_med = med_vol * px
    cap_notional = c * quote_med
    target_w = F(20, 100)
    target_notional = target_w * E
    q_des_raw = target_notional / px
    lot = F(1, 10)
    q_des = (q_des_raw / lot).__floor__() * lot
    q_cap = cap_notional / px
    q_fill = min(q_des, q_cap)
    filled_notional = q_fill * px
    fee = filled_notional * F(1, 1000)
    q_short_vs_target = q_des - q_fill
    c1 = dict(
        label="(C) participation cap: each order <= 0.1% of the trailing median hourly quote volume "
              "(PD27 30-day window; [G p.18, 35])",
        decision_instant=iso(hour_open_ms(WINDOW_DECISION_HOUR)),
        fill_instant=iso(hour_open_ms(WINDOW_DECISION_HOUR + 1)),
        window_hours=S(WINDOW_DECISION_HOUR),
        window_multiset=[dict(volume=S(v), hours=S(multiset[v])) for v in sorted(multiset)],
        median_volume=N(med_vol, f"PD4 median of the {WINDOW_DECISION_HOUR}-hour base volume window: "
                                 f"positions 360/361 = {vs[359]}/{vs[360]} -> mean {frac_str(med_vol)}"),
        median_quote_volume=N(quote_med, f"quote volume median = {frac_str(med_vol)} x 120.00 "
                                         f"(price flat over the window) = {frac_str(quote_med)}"),
        cap_fraction=N(c, "hourly_volume_participation_max = 0.001 ([G p.35]; PD27 window)"),
        cap_notional=N(cap_notional, f"cap = 0.001 x {frac_str(quote_med)} = {frac_str(cap_notional)} "
                                     "(USD per order)"),
        target_weight=N(target_w, "target weight input = 20% of equity"),
        target_notional=N(target_notional, f"target notional = 0.20 x 100000 = {frac_str(target_notional)}"),
        desired_qty_before_rounding=N(q_des_raw, f"desired q = {frac_str(target_notional)} / 120.00 = {frac_str(q_des_raw)}"),
        desired_qty=N(q_des, f"lot-rounded toward zero to step 0.1: floor(166.666../0.1) x 0.1 = 166.6 (PD9)"),
        cap_qty=N(q_cap, f"cap q = {frac_str(cap_notional)} / 120.00 = {frac_str(q_cap)}"),
        filled_qty=N(q_fill, "order q = min(target 166.6, cap 100.0) = 100.0 (PD24: sized to "
                             "min(target, participation cap), lot-rounded)"),
        filled_notional=N(filled_notional, f"filled notional = 100.0 x 120.00 = {frac_str(filled_notional)}"),
        fee=N(fee, f"fee = {frac_str(filled_notional)} x 10 bp = {frac_str(fee)} (fees on filled notional only)"),
        shortfall_vs_target_qty=N(q_short_vs_target, f"unfilled remainder vs the lot-rounded target = "
                                                     f"166.6 - 100.0 = {frac_str(q_short_vs_target)} lots, "
                                                     "CANCELLED for this execution (PD24; no auto-retry)"),
        shortfall_vs_target_notional=N(q_short_vs_target * px, f"x 120.00 = {frac_str(q_short_vs_target * px)} USD"),
        shortfall_vs_intended_notional=N(target_notional - filled_notional,
                                         "intended 20000.00 - filled 12000.00 = 8000.00 USD (before the "
                                         "166.6-lot rounding the gap is 8000.00)"),
        realized_weight=N(filled_notional / (E - fee), "realized weight = filled notional / equity after "
                                                       f"the fee = {frac_str(filled_notional)} / {frac_str(E - fee)}"),
        no_renormalization=True,
    )
    order, dvol, dvolat = F(8000000), F(1000000000), F(3, 100)
    ratio = order / dvol
    sc, sr = sqrt_parts(ratio)
    impacts = {}
    for Y in ("1/2", "1", "2"):
        y = F(Y)
        coeff = y * dvolat * sc
        impacts[Y] = dict(
            impact_fraction=R(coeff, sr, f"Y={Y}: impact = Y x daily_vol x sqrt(order_notional/daily_volume) "
                                         f"= {Y} x 0.03 x {frac_str(sc)}.sqrt({frac_str(sr)}) = "
                                         f"{frac_str(coeff)}.sqrt({frac_str(sr)})"),
            impact_bp=R(coeff * 10000, sr, f"in bp: {frac_str(coeff)}.sqrt({frac_str(sr)}) x 10000"),
        )
    c2 = dict(
        label="(C) impact sensitivity ([G p.18]): scenario coefficients Y in {0.5, 1, 2}, not estimates",
        units="order_notional USD; daily_volume USD; daily_vol a fraction (dimensionless); the result "
              "is a fraction of fill notional (reported in bp)",
        order_notional=N(order, "declared large order as the scenario exercise: 8,000,000 USD"),
        daily_volume=N(dvol, "declared daily volume: 1,000,000,000 USD"),
        daily_vol=N(dvolat, "declared 30-day daily volatility (PD27 window): 3%"),
        ratio=N(ratio, "order_notional / daily_volume = 8000000/1000000000 = 1/125"),
        sqrt_ratio=R(sc, sr, f"SQRT STEP: sqrt(1/125) = {frac_str(sc)}.sqrt({frac_str(sr)}) - irrational "
                             "(exact radicand published, 25-digit decimal); all earlier steps exact"),
        impacts=impacts,
        derivation="impact fraction = Y x daily_vol x sqrt(ratio); the square root is the only "
                   "irrational step; Y values are scenario coefficients ([G p.18])",
    )
    doc = dict(schema_version=1, fixture="pb4/03_capacity_impact",
               purposes=["(C) participation cap vs the PD27 trailing median hourly quote volume",
                         "the [G p.18] impact sensitivity with exact radicands",
                         "the liquidity-capped partial fill and the shortfall vs target"],
               guide_refs=["G p.8", "G p.18", "G p.35"], plan_refs=["PD9", "PD24", "PD27", "PB4"],
               sections=dict(c1_participation_cap=c1, c2_impact_sensitivity=c2),
               )
    write_yaml("03_capacity_impact.yaml", doc)


# ---------------------------------------------------------------------------------------------------
# H. 04_stress.yaml -- the five [G p.19] stress scenarios (project scenarios, never frequency claims)
# ---------------------------------------------------------------------------------------------------
PROJECT_SCENARIO = ("project stress scenario [G p.19], never a historical frequency claim; losses and "
                    "failed executions stay inside equity and never disappear from the record")


def floor_lot(x, lot):
    return F(int((F(x) / F(lot)).__floor__())) * F(lot)


def stress1():
    E, c, lot = F(100000), F(1, 1000), F(1, 1000)
    entry_px, mark1 = F(30000), F(39000)
    leg = E / 2
    q = floor_lot(leg / (1 + c) / entry_px, lot)
    fee = q * entry_px * c
    collateral = F(65, 100) * E
    wallet0 = collateral - fee
    spot_cash = leg - q * entry_px - fee
    unreal1 = q * (mark1 - entry_px) * F(-1)          # short: q_short = -q
    perp_eq1 = wallet0 + unreal1
    spot_eq1 = spot_cash + q * mark1
    mm = F(1, 80)
    threshold = mm * q * mark1
    surplus = perp_eq1 - threshold
    return dict(
        label="(D1) 30% one-day adverse move on a short book: the perp short leg 0.5E marked from "
              "30000.00 to 39000.00 (+30%); PD16 v2 collateral 0.65E held separately; no transfer "
              "from the spot account; " + PROJECT_SCENARIO,
        inputs=dict(
            equity_base=N(E, "PD21 starting equity 100,000 (a level only; PD16 carries the carry "
                             "capital as 1.15E = 115,000)"),
            leg_notional=N(leg, "each carry leg = 0.5E = 50,000 (PD16 v2/D84)"),
            cost_rate=N(c, "10 bp per side (PD10)"),
            matched_qty=N(q, f"matched base quantity = floor((50000/(1+0.001))/30000 to lot 0.001) = "
                             f"{frac_str(q)} on BOTH legs ([G p.16]; PB3 R-5)"),
            entry_fee_each_leg=N(fee, f"entry fee per leg = {frac_str(q)} x 30000 x 0.001 = {frac_str(fee)}"),
            collateral=N(collateral, "derivative collateral = 1.3 x short notional = 0.65 x 100000 = 65000, "
                                     "held separately and never netted (PD16 v2/D84)"),
            spot_account=N(leg, "spot account funded with 0.5E = 50,000 (funded spot purchase)"),
            maintenance_fraction=N(mm, "R-margin input: mm = 1/80 = 0.0125 of notional at the hour's "
                                       "mark (PD8 conservative buffer; alternatives in SCHEMA.md)"),
        ),
        events=[
            dict(index=0, time=iso(hour_open_ms(696)), kind="both_legs_fill",
                 note="entry at the 2026-08-29T00:00Z fill bar open 30000.00 (a declared event "
                      "program; PB3 owns the fill rule itself)",
                 perp_position=N(-q, "short q = -1.665"),
                 perp_collateral_wallet=N(wallet0, f"wallet = 65000 - {frac_str(fee)} = {frac_str(wallet0)}"),
                 perp_unrealized=N(0, "entry at the mark: unrealized 0"),
                 perp_equity=N(wallet0, f"perp equity = {frac_str(wallet0)}"),
                 spot_position=N(q, "spot q = +1.665 (matched)"),
                 spot_cash=N(spot_cash, f"spot cash = 50000 - {frac_str(q * entry_px)} - {frac_str(fee)} = {frac_str(spot_cash)}"),
                 spot_equity=N(spot_cash + q * entry_px, f"spot equity = cash + {frac_str(q)} x 30000 = {frac_str(spot_cash + q * entry_px)}"),
                 combined_equity=N(wallet0 + spot_cash + q * entry_px,
                                   f"combined = {frac_str(wallet0 + spot_cash + q * entry_px)} = 115000 - two "
                                   f"fees ({frac_str(2 * fee)}) = {frac_str(F(115000) - 2 * fee)}"),
                 fees_cum=N(2 * fee, "both legs charged [G p.16]")),
            dict(index=1, time=iso(hour_open_ms(720)), kind="mark_event_adverse",
                 note="the 30% move (+30% hurts the short): mark 39000.00",
                 perp_position=N(-q, "short unchanged"),
                 perp_collateral_wallet=N(wallet0, "no cash flow at a mark event"),
                 perp_unrealized=N(unreal1, f"unrealized = -q x (39000 - 30000) = {frac_str(unreal1)}"),
                 perp_equity=N(perp_eq1, f"perp equity = {frac_str(wallet0)} + ({frac_str(unreal1)}) = {frac_str(perp_eq1)}"),
                 loss_inside_equity=N(-unreal1, f"the loss {frac_str(-unreal1)} sits in perp equity (never "
                                                "removed from the record)"),
                 survival_check=dict(
                     threshold=N(threshold, f"mm x |q| x mark = 0.0125 x {frac_str(q * mark1)} = {frac_str(threshold)}"),
                     margin_surplus=N(surplus, f"surplus = {frac_str(perp_eq1)} - {frac_str(threshold)} = "
                                               f"{frac_str(surplus)} > 0: the collateral SURVIVES"),
                     initial_ratio_requirement=N(F(13, 10) * q * mark1, "information only: PD16's 1.3 x "
                         "current notional = 84,415.50 would require a top-up of "
                         "34,450.45; the scenario asserts survival on the maintenance rule with NO "
                         "transfer - the 1.3x rule is the INITIAL collateral, not a maintenance call"),
                 ),
                 spot_position=N(q, "spot leg unchanged"),
                 spot_cash=N(spot_cash, "spot cash unchanged"),
                 spot_equity=N(spot_eq1, f"spot equity = {frac_str(spot_cash)} + {frac_str(q)} x 39000 = {frac_str(spot_eq1)} - the derivative loss did NOT touch it (no transfer)"),
                 transfer_from_spot=N(0, "NO transfer from the spot account (PD16 v2/D84 requirement)"),
                 combined_equity=N(perp_eq1 + spot_eq1, f"combined = {frac_str(perp_eq1 + spot_eq1)}: the "
                     "hedge offsets the price move; only the two entry fees are lost"),
                 fees_cum=N(2 * fee, "unchanged")),
        ],
        assertions=["the short leg's collateral survives with a positive margin surplus and NONE of it "
                    "comes from the spot account", "the loss flows into equity",
                    "label: liquidation realism limited (R-margin input)"],
    )


def stress2():
    q, entry = F(2, 10), F(30000)
    fee = q * entry * F(1, 1000)
    wallet = F(100000) - fee
    mark, trade = F(32000), F(29000)
    eq_mark = wallet + q * (mark - entry)
    eq_trade = wallet + q * (trade - entry)
    return dict(
        label="(D2) mark/trade-price dislocation day (2026-08-08T00:00Z: trade close 29000.00, mark "
              "32000.00) and the marking sensitivity; " + PROJECT_SCENARIO,
        inputs=dict(position=N(q, "declared held long +0.2 AAAUSDT (entry 30000.00)"),
                    entry_fee=N(fee, f"entry fee = {frac_str(q)} x 30000 x 0.001 = {frac_str(fee)}"),
                    wallet=N(wallet, f"collateral wallet = 100000 - {frac_str(fee)}")),
        events=[dict(index=0, time=iso(hour_open_ms(192)), kind="mark_vs_trade",
                     trade_close=S("29000.00"), mark=S("32000.00"),
                     equity_marked=N(eq_mark, f"equity at the MARK = {frac_str(wallet)} + {frac_str(q)} x "
                                              f"(32000 - 30000) = {frac_str(eq_mark)} (marks mark positions, [G p.17])"),
                     equity_at_trade_close=N(eq_trade, f"equity at the trade close = {frac_str(wallet)} + "
                                                       f"{frac_str(q)} x (29000 - 30000) = {frac_str(eq_trade)} "
                                                       "(labelled alternative, not the marking input)"),
                     marking_sensitivity=N(eq_mark - eq_trade, f"sensitivity = q x (mark - trade) = {frac_str(q)} "
                                                                f"x 3000 = {frac_str(eq_mark - eq_trade)}"),
                     instrument_weight_marked=N(q * mark / eq_mark, f"|q| x mark / equity = {frac_str(q * mark)} / "
                                                                    f"{frac_str(eq_mark)}"),
                     instrument_weight_trade=N(q * trade / eq_trade, f"|q| x trade / equity = {frac_str(q * trade)} / {frac_str(eq_trade)}"),
                     note="the dislocation is the [G p.19] mark/trade stress: the reported equity depends "
                          "on which price marks the book; both are published and the difference is the "
                          "marking sensitivity")],
    )


def stress3():
    q = F(-10000)
    mark = F(2)
    entry_fee = F(10000) * mark * F(1, 1000)
    wallet0 = F(100000) - entry_fee
    evs = []
    w = wallet0
    cum = F(0)
    for i, h in enumerate([696, 704, 712, 720]):
        rate = F(3, 10000) if h != 720 else F(-3, 1000)
        charged = q * mark * rate
        cum += charged
        w += charged
        evs.append(dict(index=i + 1, time=iso(hour_open_ms(h)), kind="funding",
                        rate=S(f"0.0003" if h != 720 else "-0.003"),
                        charged=N(charged, f"charged = q x M x f = {frac_str(q)} x 2.00 x {frac_str(rate)} = "
                                           f"{frac_str(charged)} (positive = paid away; [G p.17] with the D98 "
                                           "settlement mark)"),
                        wallet_after=N(w, f"wallet = {frac_str(w - charged)} + ({frac_str(charged) if charged < 0 else frac_str(charged)}) = {frac_str(w)}"),
                        equity=N(w, "mark = entry 2.00: equity = wallet"),
                        cumulative_charged=N(cum, f"cumulative funding charged = {frac_str(cum)}")))
    return dict(
        label="(D3) negative funding spike: a settlement rate 10x the typical magnitude with the sign "
              "flipped for the receiver, charged on the position actually held; " + PROJECT_SCENARIO,
        inputs=dict(short_qty=N(q, "declared short -10,000 DDDUSDT"),
                    entry=S("2.00"), entry_fee=N(entry_fee, "entry fee = 10000 x 2.00 x 0.001 = 20.00"),
                    wallet0=N(wallet0, f"wallet after entry = 100000 - 20.00 = {frac_str(wallet0)}"),
                    typical_rate=S("0.0003"),
                    spike_rate=S("-0.003"),
                    spike_derivation="spike magnitude = 10 x 0.0003 = 0.003; for a SHORT the negative "
                                     "spike flips the cash flow from a receipt to a payment; the rate is "
                                     "never the signed funding multiplied by two [G p.18]"),
        events=evs,
        counterfactual_refused=dict(label="REFUSED reading (asserted against)",
                                    text="multiplying the signed typical receipt by two would give "
                                         "-6 -> -12 (still a receipt, a LARGER P&L): [G p.18] forbids "
                                         "it; the adverse scenario is the separate rate -0.003 at the "
                                         "same position"),
        assertions=["the short pays 60.00 at the spike = 10x the 6.00 receipt per typical settlement",
                    "several settlements are added with their ACTUAL rates, no imposed 8h schedule "
                    "([G p.18])", "loss inside equity"],
    )


def stress4():
    q = F(50)
    px = F(120)
    entry_fee = q * px * F(1, 1000)
    wallet = F(100000) - entry_fee
    return dict(
        label="(D4) untradeable held asset through a rebalance: the CCCUSDT fill bar sits in the "
              "zero-volume window (2026-08-28T01:00..06:59.999Z); the order is REFUSED, the position is "
              "carried with the stale flag, and the re-entry instant is listed; " + PROJECT_SCENARIO,
        inputs=dict(held_qty=N(q, "declared held +50.0 CCCUSDT (entered at 120.00)"),
                    entry_fee=N(entry_fee, f"original entry fee = {frac_str(q)} x 120 x 0.001 = {frac_str(entry_fee)}"),
                    wallet=N(wallet, f"wallet = 100000 - {frac_str(entry_fee)}"),
                    decision_instant=iso(hour_open_ms(672)),
                    fill_instant=iso(hour_open_ms(673)),
                    zero_volume_window="2026-08-28T01:00:00.000Z .. 2026-08-28T06:59:59.999Z (hours "
                                       "673..678; reason no_trade; missing is never zero [G p.7])"),
        events=[
            dict(index=0, time=iso(hour_open_ms(672)), kind="decision_target_change",
                 target_weight=N(0, "target 0: full exit of the held 50.0 CCCUSDT"),
                 order_qty=N(-q, "order = sell 50.0 CCCUSDT"),
                 order_notional=N(q * px, "notional = 50.0 x 120.00 = 6000.00"),
                 note="scheduled decision; PD20 baseline fill bar = the 01:00 open"),
            dict(index=1, time=iso(hour_open_ms(673)), kind="fill_attempt_refused",
                 capacity=N(0, "fill-bar volume 0 -> participation capacity 0 (0.001 x 0)"),
                 reason_code="no_trade",
                 filled_qty=N(0, "REFUSED: nothing filled"),
                 fee=N(0, "fees on filled notional only: a refused order pays nothing"),
                 position=N(q, "position carried unchanged"),
                 stale_flag=True,
                 equity=N(wallet, f"equity = {frac_str(wallet)} + 50 x (120 - 120) = {frac_str(wallet)}"),
                 note="holdings change only on fills; intended weights are never substituted ([G p.17])"),
            dict(index=2, time=iso(hour_open_ms(678)), kind="stale_carry",
                 position=N(q, "carried"),
                 stale_flag=True,
                 equity=N(wallet, "valuation carried with the stale flag; never forward-filled into an "
                                  "executable price or nonzero capacity [G p.14]")),
            dict(index=3, time=iso(hour_open_ms(679)), kind="re_entry_listed",
                 first_capacity_hour=S(iso(hour_open_ms(679))),
                 executed_qty=N(0, "NOT executed: PD24 - no automatic retry within or across bars; the "
                                   "unfilled remainder is cancelled until the next scheduled decision"),
                 note="the re-entry instant is listed for the record; the next scheduled decision "
                      "(2026-08-29T00:00Z) re-targets from realized positions"),
            dict(index=4, time=iso(hour_open_ms(696)), kind="next_decision",
                 target_weight=N(0, "the exit is re-decided from the realized holding 50.0"),
                 order_qty=N(-q, "sell 50.0 again")),
            dict(index=5, time=iso(hour_open_ms(697)), kind="fill",
                 fill_price=S("120.00"),
                 filled_qty=N(-q, "filled 50.0"),
                 filled_notional=N(q * px, f"notional = {frac_str(q * px)}"),
                 fee=N(entry_fee, f"fee = {frac_str(q * px)} x 0.001 = {frac_str(entry_fee)}"),
                 position=N(0, "flat"),
                 wallet_after=N(wallet - entry_fee, f"wallet = {frac_str(wallet)} - {frac_str(entry_fee)} = {frac_str(wallet - entry_fee)}"),
                 equity=N(wallet - entry_fee, "equity = wallet (flat)")),
        ],
        assertions=["a refused order changes nothing (no fee, no position change, holdings stay real)",
                    "the carried valuation is flagged, never re-priced from no trade",
                    "the re-entry is listed while no auto-retry happens (PD24)"],
    )


def stress5():
    collateral, spot_leg, factor = F(65000), F(50000), F(19, 20)
    par_total = collateral + spot_leg
    depegged_collateral = collateral * factor
    depegged_total = depegged_collateral + spot_leg
    loss = par_total - depegged_total
    return dict(
        label="(D5) collateral depeg: the USDC-margined collateral marked down; BOTH figures reported "
              "with the currency limitation (PD28/PD12); " + PROJECT_SCENARIO,
        inputs=dict(usdc_collateral_native=S("65000 USDC (PD16 v2 collateral 0.65E)"),
                    spot_leg_native=S("50000 USDT (0.5E carry spot leg)"),
                    depeg_factor=N(factor, "declared scenario input 1 USDC = 0.95 USD (alternatives 0.99, "
                                           "0.90 listed in 00_inputs)"),
                    note="PD28 ranks USDC and USDT quote volumes at par for liquidity; this stress covers "
                         "the deviation; no reliable conversion series is acquired in 0B, so the currency "
                         "limitation is stated instead of converting returns (PD12)"),
        figures=dict(
            at_par=dict(collateral_usd=N(collateral, "65,000 USDC at par = 65,000 USD"),
                        total_committed_usd=N(par_total, "65,000 + 50,000 = 115,000 USD (the PD16 1.15E)")),
            depegged=dict(collateral_usd=N(depegged_collateral, f"65,000 x 0.95 = {frac_str(depegged_collateral)} USD"),
                          total_committed_usd=N(depegged_total, f"{frac_str(depegged_collateral)} + 50,000 = {frac_str(depegged_total)} USD"),
                          loss=N(loss, f"loss inside equity = 115000 - {frac_str(depegged_total)} = {frac_str(loss)} USD"),
                          loss_fraction=N(loss / par_total, f"loss / committed = {frac_str(loss)}/115000 = {frac_str(loss / par_total)}")),
        ),
        currency_limitation="a stablecoin-denominated return is not automatically a USD return during a "
                            "depeg ([G p.19]); the reporting states the limitation, reports both figures "
                            "and acquires no FX series (PD12)",
        assertions=["both figures are published (PD12 'report both ... or state the currency "
                    "limitation')", "the loss flows into equity", "native-unit exposure unchanged",
                    "the depeg factor is a project scenario, not a frequency claim"],
    )


def file04():
    doc = dict(schema_version=1, fixture="pb4/04_stress",
               purposes=["(D) the five [G p.19] stress fixtures, each a project scenario (never a "
                         "historical frequency claim), each with the expected equity path at every event "
                         "and losses inside equity"],
               guide_refs=["G p.8", "G p.14", "G p.17", "G p.18", "G p.19"],
               plan_refs=["PD8", "PD10", "PD12", "PD16 v2", "PD20", "PD24", "PD28", "PB4"],
               sections=dict(s1_carry_short_30pct=stress1(), s2_dislocation=stress2(),
                             s3_funding_spike=stress3(), s4_untradeable_held=stress4(),
                             s5_collateral_depeg=stress5()),
               labels=["project stress scenarios; equity paths published at every event",
                       "liquidation realism limited (R-margin input; PD8)",
                       "signed funding never multiplied mechanically by two [G p.18]"],
               )
    write_yaml("04_stress.yaml", doc)


# ---------------------------------------------------------------------------------------------------
# I. 05_delay_volume.yaml -- PD20 +1-bar delay and halved volume, recomputed
# ---------------------------------------------------------------------------------------------------
def cap_at(vol_mult):
    win = [volume_of("CCCUSDT", h) for h in range(WINDOW_DECISION_HOUR)]
    vs = sorted(int(v * vol_mult) for v in win)
    med = F(vs[359] + vs[360], 2)
    quote_med = med * F(120)
    return med, quote_med, F(1, 1000) * quote_med


def order_at(px, cap, lot=F(1, 10), E=F(100000), target_w=F(20, 100)):
    target_notional = target_w * E
    q_des_raw = target_notional / px
    q_des = floor_lot(q_des_raw, lot)
    q_cap = cap / px
    q_fill = floor_lot(min(q_des, q_cap), lot)
    notional = q_fill * px
    return dict(px=px, target_notional=target_notional, q_des_raw=q_des_raw, q_des=q_des,
                q_cap=q_cap, q_fill=q_fill, notional=notional, fee=notional * F(1, 1000),
                short_q=q_des - q_fill)


def file05():
    E = F(100000)
    med12, quote12, cap12 = cap_at(1)
    med6, quote6, cap6 = cap_at(F(1, 2))
    base = order_at(F(120), cap12)
    dela = order_at(F(126), cap12)
    half = order_at(F(120), cap6)
    d1 = dict(
        label="(E) PD20 +1-bar delay variant on the pb4 rebalance: the same CCCUSDT order fills one "
              "hour later (02:00 open instead of the 01:00 open) at a moved price; all expected numbers "
              "recomputed (D83 stress fill instant)",
        decision_instant=iso(hour_open_ms(WINDOW_DECISION_HOUR)),
        baseline_fill_instant=iso(hour_open_ms(WINDOW_DECISION_HOUR + 1)),
        stress_fill_instant=iso(hour_open_ms(WINDOW_DECISION_HOUR + 2)),
        cap_notional=N(cap12, "participation cap from the PD27 window (file 03): 0.001 x 12000000 = 12000.00"),
        baseline=dict(
            fill_price=S("120.00"),
            desired_qty_raw=N(base["q_des_raw"], f"20000/120 = {frac_str(base['q_des_raw'])}"),
            desired_qty=N(base["q_des"], "lot-rounded toward zero: 166.6"),
            cap_qty=N(base["q_cap"], f"12000/120 = {frac_str(base['q_cap'])}"),
            filled_qty=N(base["q_fill"], "min(target, cap) lot-rounded = 100.0"),
            filled_notional=N(base["notional"], f"100.0 x 120 = {frac_str(base['notional'])}"),
            fee=N(base["fee"], f"fee = {frac_str(base['notional'])} x 0.001 = {frac_str(base['fee'])}"),
            equity_after=N(E - base["fee"], f"equity = 100000 - {frac_str(base['fee'])} = {frac_str(E - base['fee'])}"),
            shortfall_vs_target=N(base["short_q"] * F(120), f"66.6 lots x 120 = {frac_str(base['short_q'] * 120)}"),
        ),
        stress_delay=dict(
            fill_price=S("126.00"),
            desired_qty_raw=N(dela["q_des_raw"], f"20000/126 = {frac_str(dela['q_des_raw'])}"),
            desired_qty=N(dela["q_des"], "lot-rounded toward zero: 158.7"),
            cap_qty=N(dela["q_cap"], f"12000/126 = {frac_str(dela['q_cap'])}"),
            filled_qty=N(dela["q_fill"], "min(target, cap) lot-rounded = 95.2"),
            filled_notional=N(dela["notional"], f"95.2 x 126 = {frac_str(dela['notional'])}"),
            fee=N(dela["fee"], f"fee = {frac_str(dela['notional'])} x 0.001 = {frac_str(dela['fee'])}"),
            equity_after=N(E - dela["fee"], f"equity = 100000 - {frac_str(dela['fee'])} = {frac_str(E - dela['fee'])}"),
            shortfall_vs_target=N(dela["short_q"] * F(126), f"63.5 lots x 126 = {frac_str(dela['short_q'] * 126)}"),
            price_move_cost_info=N(F(1, 10) * 6, "information: each lot at 126 costs 6.00 more than at 120; "
                                                 "at 95.2 lots the delay's price move is 571.20 extra on the "
                                                 "same quantity"),
        ),
        note="the delay changes the fill bar, the fill price, the cap-bound quantity and every derived "
             "number; no fill occurs at the signal price (PD20)",
    )
    d2 = dict(
        label="(E) halved-volume capacity case: the available hourly volume is cut in half; the median, "
              "the quote median and the participation cap all halve and the fill shrinks",
        halved_multiset=[dict(volume=S(v), hours=S(ch)) for v, ch in [(0, 6), (50000, 624), (100000, 90)]],
        median_volume=N(med6, "PD4 median of the halved window = 50000"),
        median_quote_volume=N(quote6, f"50000 x 120 = {frac_str(quote6)}"),
        cap_notional=N(cap6, f"cap = 0.001 x {frac_str(quote6)} = {frac_str(cap6)}"),
        fill=dict(
            fill_price=S("120.00"),
            desired_qty=N(half["q_des"], "166.6 as before (price unchanged at the 01:00 fill bar)"),
            cap_qty=N(half["q_cap"], f"6000/120 = {frac_str(half['q_cap'])}"),
            filled_qty=N(half["q_fill"], "min(166.6, 50.0) = 50.0"),
            filled_notional=N(half["notional"], f"50.0 x 120 = {frac_str(half['notional'])}"),
            fee=N(half["fee"], f"fee = {frac_str(half['fee'])}"),
            shortfall_vs_target=N(half["short_q"] * F(120), f"116.6 lots x 120 = {frac_str(half['short_q'] * 120)}"),
            shortfall_vs_intended=N(F(20000) - half["notional"], f"20000 - 6000 = {frac_str(F(20000) - half['notional'])}"),
        ),
        note="capacity uses the PD27 trailing median; halving the available volume halves the cap "
             "linearly (0.1% of a halved median)",
    )
    doc = dict(schema_version=1, fixture="pb4/05_delay_volume",
               purposes=["(E) the PD20 +1-bar delay stress applied to a pb4 rebalance (D83)",
                         "the halved-volume capacity stress (cut available volume [G p.18])"],
               guide_refs=["G p.8", "G p.18"], plan_refs=["PD20/D83", "PD24", "PD27", "PB4"],
               sections=dict(d1_delay_plus_one_bar=d1, d2_halved_volume=d2),
               )
    write_yaml("05_delay_volume.yaml", doc)


# ---------------------------------------------------------------------------------------------------
# J. 06_ordering_iii.yaml -- class-(iii) within-timestamp ordering (D99 E-1)
# ---------------------------------------------------------------------------------------------------
def file06():
    mm = F(1, 80)
    q0, entry, wallet0 = F(10000), F(5, 2), F(1200)
    mark = F(24, 10)                                  # 2.40 at the same hour
    target = F(5000)
    eq_pre = wallet0 + q0 * (mark - entry)            # 200
    thr_full = mm * q0 * mark                         # 300
    liq_cost = q0 * mark * F(1, 1000)                 # 24.00
    realized_liq = q0 * (mark - entry)                # -1000
    wallet_a1 = wallet0 + realized_liq - liq_cost     # 176
    fee_a = target * mark * F(1, 1000)                # 12
    wallet_a2 = wallet_a1 - fee_a                     # 164
    close_q = q0 - target                             # 5000
    realized_b = close_q * (mark - entry)             # -500
    fee_b = close_q * mark * F(1, 1000)               # 12
    wallet_b1 = wallet0 + realized_b - fee_b          # 688
    eq_b = wallet_b1 + target * (mark - entry)        # 188
    thr_reduced = mm * target * mark                  # 150
    diff = eq_b - wallet_a2
    doc = dict(
        schema_version=1, fixture="pb4/06_ordering_iii",
        purposes=["(F) the class-(iii) same-hour liquidation-check vs target-change ordering (D99 E-1; "
                  "[G p.17] requires both plausible orderings computed and the sensitivity reported, "
                  "with at least one case where equity DIFFERS)",
                  "the buffer rule is a stated INPUT parameter; label: liquidation realism limited"],
        guide_refs=["G p.8", "G p.17", "G p.19"],
        plan_refs=["PD8", "PD10", "PB4", "D99 E-1"],
        input_parameters=dict(
            maintenance_fraction=N(mm, "R-margin input: mm = 1/80 = 0.0125 of the position notional at "
                                       "the hour's mark (PD8 'conservative buffers' has no number; "
                                       "alternatives 0.05 / 0.005 in SCHEMA.md section 4)"),
            liquidation_rule="close the WHOLE position to flat at the hour's mark, paying the standard "
                             "10 bp cost (alternatives: partial liquidation to the maintenance level; "
                             "no forced-close cost)",
            check_rule="liquidate iff equity < mm x |q| x mark, evaluated on the position held at the "
                       "check instant",
            label="liquidation realism limited (PD8; [G p.19])",
        ),
        opening_state=dict(position=N(q0, "declared opening long +10,000 EEEUSDT (entry 2.50)"),
                           entry=S("2.5000"),
                           wallet=N(wallet0, "declared isolated margin wallet 1,200.00 (chosen so the "
                                             "2.40 step crosses the buffer)")),
        collision=dict(decision_instant=iso(hour_open_ms(219)),
                       same_hour=iso(hour_open_ms(220)),
                       mark_step="2.5000 -> 2.4000 at 2026-08-09T04:00Z (mark = trade = the fill bar "
                                 "open, stated so the ordering question is isolated from price slippage)",
                       target_change="reduce +10,000 -> +5,000 (fill at the 04:00 open, 2.40)"),
        ordering_A_check_then_target=dict(
            label="A: liquidation check FIRST, then the target change",
            events=[
                dict(index=0, time=iso(hour_open_ms(219)), kind="mark",
                     equity=N(wallet0, "equity at mark 2.50 = wallet + 10,000 x (2.50 - 2.50) = 1200.00"),
                     threshold=N(mm * q0 * F(5, 2), "threshold = 0.0125 x 10000 x 2.50 = 312.50"),
                     check="passes (1200 >= 312.50)"),
                dict(index=1, time=iso(hour_open_ms(220)), kind="mark_update",
                     mark=S("2.4000"),
                     equity=N(eq_pre, f"equity = 1200 + 10000 x (2.40 - 2.50) = {frac_str(eq_pre)}"),
                     threshold=N(thr_full, f"threshold = 0.0125 x 10000 x 2.40 = {frac_str(thr_full)}"),
                     check="FIRES: equity 200 < threshold 300"),
                dict(index=2, time=iso(hour_open_ms(220)), kind="liquidation",
                     closed_qty=N(q0, "whole position closed to flat at the mark 2.40"),
                     realized=N(realized_liq, f"realized = 10000 x (2.40 - 2.50) = {frac_str(realized_liq)}"),
                     cost=N(liq_cost, f"forced-close cost = 10000 x 2.40 x 0.001 = {frac_str(liq_cost)}"),
                     wallet=N(wallet_a1, f"wallet = 1200 + ({frac_str(realized_liq)}) - {frac_str(liq_cost)} = {frac_str(wallet_a1)}"),
                     position=N(0, "flat"),
                     equity=N(wallet_a1, f"equity = {frac_str(wallet_a1)}")),
                dict(index=3, time=iso(hour_open_ms(220)), kind="target_fill",
                     filled_qty=N(target, "buy 5,000 to reach the target"),
                     fee=N(fee_a, f"fee = 5000 x 2.40 x 0.001 = {frac_str(fee_a)}"),
                     wallet=N(wallet_a2, f"wallet = {frac_str(wallet_a1)} - {frac_str(fee_a)} = {frac_str(wallet_a2)}"),
                     position=N(target, "long +5,000 at entry 2.40"),
                     equity=N(wallet_a2, f"final equity A = {frac_str(wallet_a2)}")),
            ],
        ),
        ordering_B_target_then_check=dict(
            label="B: target change FIRST, then the liquidation check",
            events=[
                dict(index=0, time=iso(hour_open_ms(219)), kind="mark",
                     equity=N(wallet0, "equity at mark 2.50 = 1200.00"),
                     threshold=N(mm * q0 * F(5, 2), "threshold = 312.50"),
                     check="passes"),
                dict(index=1, time=iso(hour_open_ms(220)), kind="target_fill",
                     filled_qty=N(-close_q, "sell 5,000 at 2.40 (the target reduction)"),
                     realized=N(realized_b, f"realized = 5000 x (2.40 - 2.50) = {frac_str(realized_b)}"),
                     fee=N(fee_b, f"fee = 5000 x 2.40 x 0.001 = {frac_str(fee_b)}"),
                     wallet=N(wallet_b1, f"wallet = 1200 + ({frac_str(realized_b)}) - {frac_str(fee_b)} = {frac_str(wallet_b1)}"),
                     position=N(target, "long +5,000 at entry 2.50")),
                dict(index=2, time=iso(hour_open_ms(220)), kind="mark_update_and_check",
                     mark=S("2.4000"),
                     equity=N(eq_b, f"equity = {frac_str(wallet_b1)} + 5000 x (2.40 - 2.50) = {frac_str(eq_b)}"),
                     threshold=N(thr_reduced, f"threshold = 0.0125 x 5000 x 2.40 = {frac_str(thr_reduced)}"),
                     check="PASSES: equity 188 >= threshold 150 -> NO liquidation",
                     equity_final=N(eq_b, f"final equity B = {frac_str(eq_b)}")),
            ],
        ),
        sensitivity=dict(
            equity_A=N(wallet_a2, f"ordering A final equity = {frac_str(wallet_a2)}"),
            equity_B=N(eq_b, f"ordering B final equity = {frac_str(eq_b)}"),
            difference_B_minus_A=N(diff, f"sensitivity = {frac_str(eq_b)} - {frac_str(wallet_a2)} = {frac_str(diff)}"),
            identity=f"the difference equals the forced-close cost A pays and B avoids: 0.001 x 10000 x 2.40 "
                     f"= {frac_str(liq_cost)}; the case's equity DIFFERS (nonzero sensitivity, [G p.17])",
        ),
        assertions=["both orderings are computed and both equity paths published at every event",
                    "the equity difference is nonzero and exactly explained by the forced-close cost",
                    "the buffer rule is an input parameter (R-margin), not spec law; label "
                    "'liquidation realism limited'",
                    "this is the class-(iii) case D99 E-1 delegated from PB3 to PB4"],
    )
    write_yaml("06_ordering_iii.yaml", doc)


# ---------------------------------------------------------------------------------------------------
# K. 07_tolerance_application.yaml -- PD13 v2 larger-ledger tolerance application
# ---------------------------------------------------------------------------------------------------
def file07():
    ev_rows = [
        (1, "AAAUSDT", "31000.00", F(100000), True),
        (2, "DDDUSDT", "2.00", F(100000), True),
        (3, "EEEUSDT", "2.40", F(100000), False),
        (4, "AAAUSDT", "30000.00", F(100000), True),
        (5, "DDDUSDT", "2.00", F(100000), True),
        (6, "EEEUSDT", "2.50", F(100000), False),
        (7, "AAAUSDT", "39000.00", F(100000), True),
        (8, "DDDUSDT", "2.00", F(100000), True),
        (9, "EEEUSDT", "2.40", F(100000), False),
        (10, "AAAUSDT", "29000.00", F(100000), True),
        (11, "DDDUSDT", "2.00", F(99000), True),
        (12, "EEEUSDT", "2.40", F(99000), False),
    ]
    lot_of = {"AAAUSDT": F(1, 1000), "DDDUSDT": F(1), "EEEUSDT": F(1, 1000)}
    rows = []
    for i, iid, px, eq, rnd in ev_rows:
        bound = max(F(1, 100), 2 * lot_of[iid] * F(px))
        rows.append(dict(index=i, instrument=iid, price=S(px),
                         equity=N(eq, f"event {i} equity (ledger input)"),
                         rounding_event=rnd,
                         per_event_bound=N(bound, f"max(0.01, 2 x lot_step x price) = max(0.01, 2 x "
                                                  f"{frac_str(lot_of[iid])} x {px}) = {frac_str(bound)}")))
    sum_bounds = sum(max(F(1, 100), 2 * lot_of[iid] * F(px)) for _, iid, px, _, _ in ev_rows)
    mean_eq = sum(eq for *_, eq, _ in ev_rows) / F(len(ev_rows))
    cap = mean_eq * F(1, 10000)
    applied = min(sum_bounds, cap)

    def stream(name, resid, verdict_expected, note):
        tot = sum(F(r) for r in resid)
        largest = max(range(len(resid)), key=lambda j: abs(F(resid[j])))
        within = all(F(r) >= 0 for r in resid) and all(
            (F(r) == 0 or rows[j]["rounding_event"]) and F(r) <= F(rows[j]["per_event_bound"]["fraction"])
            for j, r in enumerate(resid))
        unexplained = [rows[j]["index"] for j, r in enumerate(resid)
                       if F(r) != 0 and not rows[j]["rounding_event"]]
        cap_ok = tot <= applied
        if unexplained:
            verdict = "BLOCK"
        elif not within or not cap_ok:
            verdict = "FAIL"
        else:
            verdict = "PASS"
        return dict(name=name, residuals=resid,
                    total=N(tot, f"total residual = sum = {frac_str(tot)}"),
                    largest=N(F(resid[largest]), f"largest single-event residual = {resid[largest]} at "
                                                 f"event {rows[largest]['index']}"),
                    largest_event=S(rows[largest]["index"]),
                    per_event_bounds_satisfied=within,
                    unexplained_events=unexplained,
                    cap_exceeded=not cap_ok,
                    verdict=verdict, verdict_expected=verdict_expected, note=note)

    doc = dict(
        schema_version=1, fixture="pb4/07_tolerance_application",
        purposes=["(G) PD13 v2 applied to a larger ledger: per-event bound max($0.01, 2 x lot-step "
                  "notional), total cap 1 bp x mean equity, largest residual published",
                  "one residual stream that passes, one that fails the cap, and one unexplained "
                  "residual that blocks promotion regardless of totals"],
        guide_refs=["G p.8", "G p.19"], plan_refs=["PD13 v2/D85", "PB4", "PB6"],
        lot_steps={k: S(frac_str(v)) for k, v in lot_of.items()},
        events=rows,
        sum_of_bounds=N(sum_bounds, "Sigma per-event bounds (exact)"),
        mean_equity=N(mean_eq, "mean equity over the 12 events = 1198000/12 = 299500/3"),
        materiality_cap=N(cap, "cap = 1 bp x mean equity = 0.0001 x 299500/3 = 599/60"),
        applied_tolerance=N(applied, "applied = min(Sigma bounds, cap) = min(274.04, 599/60) = 599/60"),
        streams=[
            stream("s1_pass",
                   ["0.50", "0.25", "0", "0.75", "0.50", "0", "1.00", "0.50", "0", "0.75", "0.50", "0"],
                   "PASS", "every nonzero residual sits at a rounding event, all within per-event bounds, "
                           "total 4.75 <= 9.983333..."),
            stream("s2_fail_cap",
                   ["4.00", "3.50", "0", "3.00", "3.50", "0", "4.00", "3.50", "0", "3.00", "3.50", "0"],
                   "FAIL", "each residual within its per-event bound and every nonzero is at a rounding "
                           "event, but the total 28.00 exceeds the materiality cap 599/60: the cap fails "
                           "the stream (D85 review finding: an unbounded Sigma can exceed the ledger)"),
            stream("s3_unexplained",
                   ["0.50", "0.25", "0", "0.75", "0.50", "0", "1.00", "0.50", "0", "0.75", "0.50", "2.00"],
                   "BLOCK", "totals 6.75 <= cap, but event 12 is NOT a rounding event and carries a "
                            "residual: an unexplained residual blocks promotion regardless of totals "
                            "(PD13 v2/D85; [G p.19])"),
        ],
        rule_notes=["rounding_event = a fill event at which re-rounding can legitimately leave a "
                    "residual; the flag must be published by the parity record (escalation E-1 of this "
                    "set)",
                    "small fixtures use the flat $0.01 tolerance (PB3's ledger); this file is the "
                    "larger-ledger application"],
    )
    write_yaml("07_tolerance_application.yaml", doc)


def main():
    write_csvs()
    file00()
    file01()
    file02()
    file03()
    file04()
    file05()
    file06()
    file07()
    print("pb4 fixtures written: bars.csv marks.csv spot_bars.csv funding.csv instruments.yaml 00-07")


if __name__ == "__main__":
    main()
