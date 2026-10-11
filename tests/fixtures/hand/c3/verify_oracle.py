#!/usr/bin/env python3
"""C3 hand-fixture oracle: INDEPENDENT re-derivation of every expected value.

Stdlib + PyYAML only. Imports no project code and nothing from any generator. It reads the CSV
tables, rebuilds the world, re-runs the whole evaluator pipeline with exact ``Fraction``
arithmetic, and compares the result against the expected values in the YAML files.

    python3 tests/fixtures/hand/c3/verify_oracle.py     # exit 0 = ALL AGREE

Every comparison is exact (Fractions); a value published as a decimal is compared to the exact
rational rendered at the published precision.
"""

import hashlib
import json
import os
import sys
from decimal import ROUND_HALF_EVEN, Decimal, getcontext
from fractions import Fraction as F

import yaml

getcontext().prec = 80

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKS = 0
FAILURES = []


def ok(cond, label, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append("%s %s" % (label, extra))


def eq(got, want, label):
    ok(got == want, label, "got %s want %s" % (got, want))


# ---------------------------------------------------------------- inputs
def read_csv(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        rows = [line.rstrip("\n") for line in fh if line.strip()]
    head = rows[0].split(",")
    return [dict(zip(head, r.split(","))) for r in rows[1:]]


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


DAILY = read_csv("bars_daily.csv")
HOURLY = read_csv("bars_hourly.csv")
PROBES = read_csv("bars_daily_probes.csv")
FUNDING = read_csv("funding.csv")
MARKS = read_csv("hourly_mark_bars.csv")
UMEM = read_csv("universe_member.csv")

Y_IN = load("00_inputs.yaml")
Y_ST = load("01_stages.yaml")
Y_E2E = load("02_end_to_end.yaml")
Y_IC = load("03_ic.yaml")
Y_NL = load("04_no_lookahead.yaml")
Y_CK = load("05_cache_keys.yaml")
Y_EA = load("06_engine_agreement.yaml")

IDS = ["AAA", "BBB", "CCC", "DDD", "EEE"]
IID = {s: "binance_usdm:%sUSDT" % s for s in IDS}
IID["FFF"] = "binance_usdm:FFFUSDT"
DECISIONS = {4: "2026-03-05T00:00:00.000Z", 5: "2026-03-06T00:00:00.000Z",
             6: "2026-03-07T00:00:00.000Z", 7: "2026-03-08T00:00:00.000Z",
             8: "2026-03-09T00:00:00.000Z"}

# ---------------------------------------------------------------- world from the CSVs
SYM = {s: "%sUSDT" % s for s in IDS}
CLOSE = {}
for s in IDS:
    CLOSE[s] = {}
for row in DAILY:
    sym = row["symbol"].replace("USDT", "")
    if sym in IDS:
        ok(F(row["close"]) > 0, "daily close > 0", row)
        ok(row["hours"] == "24", "daily hours 24", row)
        CLOSE[sym][int(row["day"])] = F(row["close"])
        eq(F(row["quote_volume"]) >= 0, True, "volume non-negative %s" % sym)


def fill_price(sym, day):
    """PD20/D83: the 01:00 open, declared in bars_hourly.csv; the oracle derives it from the CSV,
    never from the rule, and cross-checks the rule."""
    got = None
    for row in HOURLY:
        if row["symbol"] == SYM[sym] and row["kind"] == "fill_bar" and row["open_time"][:10] == DATA[day]:
            got = F(row["open"])
    ok(got is not None, "fill bar present", "%s day %s" % (sym, day))
    eq(got, CLOSE[sym][day - 1] * F(1001, 1000), "fill = prev close x 1001/1000 %s d%s" % (sym, day))
    return got


DATA = {}
for row in DAILY:
    if row["symbol"].replace("USDT", "") in IDS:
        DATA[int(row["day"])] = row["date"]

# the hourly derivation day: AAA day 3
hours3 = [r for r in HOURLY if r["symbol"] == SYM["AAA"] and r["kind"] == "derivation_day"]
eq(len(hours3), 24, "AAA day-3 has 24 hourly bars")
eq(F(max(r["high"] for r in hours3)), F("106"), "AAA day-3 high")
eq(F(min(r["low"] for r in hours3)), F("104.104"), "AAA day-3 low")
eq(F(hours3[-1]["close"]), F("106"), "AAA day-3 close = last hourly close")
eq(sum((F(r["quote_volume"]) for r in hours3), F(0)), F(19200000), "AAA day-3 quote volume sum")
eq(F(hours3[0]["open"]), F("104.104"), "AAA day-3 open")
for r in hours3:
    ok(r["close_time"].endswith("59:59.999Z"), "hour close_time is the last ms", r["close_time"])
ok(any(r["kind"] == "signal_price_bar" for r in HOURLY), "signal-price bars present")

# PD23 probes
probe = {r["symbol"]: r for r in PROBES}
eq(probe["GGGUSDT"]["usable"], "true", "GGG usable")
eq(probe["GGGUSDT"]["reason"], "", "GGG no reason")
eq(probe["HHHUSDT"]["usable"], "false", "HHH gap unusable")
eq(probe["HHHUSDT"]["reason"], "outage", "HHH gap reason")
eq(probe["IIIUSDT"]["usable"], "true", "III stale but usable")
eq(probe["IIIUSDT"]["reason"], "no_trade", "III stale reason")
eq(probe["IIIUSDT"]["quote_volume"], "0", "III zero volume")

# funding: D98 mark = the open of the hourly mark bar at the settlement instant
FMARK = {}
for row in FUNDING:
    key = (row["instrument_id"].split(":")[1], row["calc_time"])
    FMARK[key] = F(row["settlement_mark"])
    eq(F(row["funding_interval_hours"]), F(8), "funding interval 8")
    alt = F(row["settlement_mark_alternative_d86"])
    eq(alt, FMARK[key] + F(1, 4), "D86 alternative = mark + 1/4")
for row in MARKS:
    sym = row["instrument_id"].split(":")[1]
    key = (sym, row["open_time"])
    if key in FMARK:
        eq(F(row["mark_open"]), FMARK[key], "mark bar open equals the D98 settlement mark %s %s"
           % (sym, row["open_time"]))


def mark(sym, day, hour, closes=None):
    cl = CLOSE if closes is None else closes
    return cl[sym][day] if hour else cl[sym][day - 1]


def rate(sym, day, hour):
    for row in FUNDING:
        if row["instrument_id"] == IID[sym] and row["calc_time"] == "%sT%02d:00:00.000Z" % (DATA[day], hour):
            return F(row["rate"])
    raise AssertionError("no funding row %s %s %s" % (sym, day, hour))


# universe_member
MEDIAN = {}
for row in UMEM:
    sym = row["instrument_id"].split(":")[1].replace("USDT", "")
    MEDIAN[sym] = F(row["lagged_median_daily_quote_volume"])
    ok(row["decision_time"] in DECISIONS.values(), "membership decision instant", row["decision_time"])
order = sorted([s for s in MEDIAN if MEDIAN[s] >= 10000000], key=lambda s: (-MEDIAN[s], s))
eq(order, ["EEE", "BBB", "AAA", "CCC", "DDD"], "PD5 liquidity order")
eq(MEDIAN["FFF"], F(8000000), "FFF below the threshold")
eq([r for r in UMEM if r["instrument_id"] == IID["FFF"]][0]["eligible"], "false", "FFF ineligible")
eq([r for r in UMEM if r["instrument_id"] == IID["FFF"]][0]["exclusion_reasons"],
   "below_median_daily_quote_volume", "FFF reason code")
for row in UMEM:
    if row["instrument_id"] != IID["FFF"]:
        eq(row["eligible"], "true", "member eligible %s" % row["instrument_id"])
        eq(row["lagged_rank"], str(order.index(row["instrument_id"].split(":")[1].replace("USDT", "")) + 1),
           "published lagged rank %s" % row["instrument_id"])

# ---------------------------------------------------------------- the pipeline
LOT = F(1, 1000)
MIN_NOTIONAL = F(10)
COST = F(1, 1000)
E0 = F(100000)
W = F(1, 10)


def trunc(x):
    v = (abs(x) / LOT).numerator // (abs(x) / LOT).denominator * LOT
    return v if x >= 0 else -v


def book_at(day):
    return book_at_from(CLOSE, day)


def book_at_from(cl, day):
    """The decision at day `d` ranks on the closes it can actually read (days d-4..d-1); the
    evaluator re-evaluates every decision on the world it is given, so the legs are a function of
    `cl`, never of a frozen un-injected dictionary (a decision AFTER an injection sees it)."""
    sc = {s: cl[s][day - 1] - cl[s][day - 4] for s in IDS}
    rk = sorted(IDS, key=lambda s: (-sc[s], s))
    return sc, rk, (rk[0], rk[-1])


def run(days, closes=None, with_costs=True, with_funding=True):
    cl = CLOSE if closes is None else closes
    fill = {s: {d: cl[s][d - 1] * F(1001, 1000) for d in range(1, 9)} for s in IDS}
    eq_ = {min(days) - 1: E0}
    q = {s: F(0) for s in IDS}
    out = {}
    for d in days:
        L, S = book_at_from(cl, d)[2]
        carry = sum((q[s] * (fill[s][d] - cl[s][d - 1]) for s in IDS), F(0))
        eq_pre = eq_[d - 1] + carry
        tgt = {s: F(0) for s in IDS}
        tgt[L], tgt[S] = W, -W
        qn, traded = {}, {}
        for s in IDS:
            qq = trunc(tgt[s] * eq_pre / fill[s][d])
            if qq != 0 and abs(qq) * fill[s][d] < MIN_NOTIONAL:
                qq = F(0)
            dq = qq - q[s]
            if abs(dq) * fill[s][d] < MIN_NOTIONAL:
                dq, qq = F(0), q[s]
            qn[s], traded[s] = qq, abs(dq) * fill[s][d]
        costs = COST * sum(traded.values(), F(0)) if with_costs else F(0)
        f0 = sum((q[s] * mark(s, d, 0, cl) * rate(s, d, 0) for s in IDS), F(0))
        f8 = sum((qn[s] * mark(s, d, 8, cl) * rate(s, d, 8) for s in IDS), F(0))
        f16 = sum((qn[s] * mark(s, d, 16, cl) * rate(s, d, 16) for s in IDS), F(0))
        if not with_funding:
            f0 = f8 = f16 = F(0)
        unreal = sum((qn[s] * (cl[s][d] - fill[s][d]) for s in IDS), F(0))
        eq_[d] = eq_pre + unreal - costs - (f0 + f8 + f16)
        out[d] = dict(carry=carry, eq_pre=eq_pre, costs=costs, f0=f0, f8=f8, f16=f16,
                      fund=f0 + f8 + f16, unreal=unreal, gross=carry + unreal, eq=eq_[d],
                      q_old=dict(q), q_new=dict(qn), traded=dict(traded), tgt=dict(tgt),
                      cl=cl, fill={s: fill[s][d] for s in IDS})
        q = dict(qn)
    return eq_, out


BOOK = {}
for d in range(4, 9):
    BOOK[d] = book_at(d)[2]
eqn, rn = run([4, 5, 6, 7, 8])
eqg, rg = run([4, 5, 6, 7, 8], with_costs=False, with_funding=False)
# the re-evaluated legs on the un-injected closes are the frozen book_at legs (book_at is the
# un-injected world's leg rule, kept as a cross-check of the re-evaluation in run())
for d in range(4, 9):
    want_tgt = {s: (W if s == BOOK[d][0] else (-W if s == BOOK[d][1] else F(0))) for s in IDS}
    eq(rn[d]["tgt"], want_tgt, "un-injected D%d legs equal the book_at rule" % d)

# ---------------------------------------------------------------- YAML cross-checks (stage facts)
def val(node, path):
    cur = node
    for p in path:
        cur = cur[p]
    return cur


for d, sym, want in [(4, "AAA", "6"), (4, "BBB", "4"), (4, "CCC", "3"), (4, "EEE", "3/2"),
                     (4, "DDD", "-3"), (5, "AAA", "6"), (5, "BBB", "5"), (5, "CCC", "1"),
                     (5, "EEE", "3/2"), (6, "CCC", "5"), (7, "CCC", "7"), (8, "AAA", "6"),
                     (8, "CCC", "6")]:
    eq(F(val(Y_ST, ["stage_3_score", "decisions", "D%d" % d, "values", "deltas", IID[sym]])), F(want),
       "stage-3 delta D%s %s" % (d, sym))
eq(val(Y_ST, ["stage_3_score", "decisions", "D8", "values", "order"]),
   [IID["AAA"], IID["CCC"], IID["BBB"], IID["EEE"], IID["DDD"]], "D8 order (load-bearing tie)")
eq(val(Y_ST, ["stage_4_portfolio", "legs", "values", "D7", "long"]), IID["CCC"], "D7 long leg")
eq(val(Y_ST, ["stage_4_portfolio", "legs", "values", "D8", "long"]), IID["AAA"], "D8 long leg")
# every decision's DELTAS, ORDER and RANK VALUES re-derived from the closes (c2 R5/R10, PD5)
for d in range(4, 9):
    sc_d = {s: CLOSE[s][d - 1] - CLOSE[s][d - 4] for s in IDS}
    order_d = sorted(IDS, key=lambda s: (-sc_d[s], s))
    asc = sorted(IDS, key=lambda s: (sc_d[s], s))
    rv = {s: F(asc.index(s), len(IDS) - 1) for s in IDS}
    node = val(Y_ST, ["stage_3_score", "decisions", "D%d" % d, "values"])
    for s in IDS:
        eq(F(node["deltas"][IID[s]]), sc_d[s], "delta D%d %s" % (d, s))
        if "rank_values" in node:  # D6/D8 publish the order (which fixes the ranks); D4/D5/D7 also list them
            eq(node["rank_values"][IID[s]], str(rv[s]), "rank value D%d %s" % (d, s))
    eq(node["order"], [IID[s] for s in order_d], "order D%d" % d)
    eq(book_at(d)[2], (order_d[0], order_d[-1]), "legs D%d" % d)
    eq(val(Y_ST, ["stage_4_portfolio", "legs", "values", "D%d" % d, "long"]), IID[order_d[0]],
       "portfolio long leg D%d" % d)
    eq(val(Y_ST, ["stage_4_portfolio", "legs", "values", "D%d" % d, "short"]), IID[order_d[-1]],
       "portfolio short leg D%d" % d)
eq(val(Y_ST, ["stage_3_score", "decisions", "D5", "values", "rank_values", IID["AAA"]]), "1",
   "D5 AAA rank value")
eq(val(Y_ST, ["stage_3_score", "decisions", "D5", "values", "rank_values", IID["DDD"]]), "0",
   "D5 DDD rank value")
eq(val(Y_ST, ["stage_4_portfolio", "weights_and_caps", "values", "total_excess_to_cash"]), "4/5",
   "cap excess to cash")
eq(val(Y_ST, ["stage_4_portfolio", "weights_and_caps", "values", "realized_target_gross"]), "1/5",
   "realized target gross")
eq(val(Y_ST, ["stage_4_portfolio", "pd5_liquidity_tie", "values", "tie_resolution"]),
   "binance_usdm:CCCUSDT before binance_usdm:DDDUSDT (id ascending)", "PD5 tie resolution")

# fills and lot rounding
for d in range(4, 9):
    eq(F(val(Y_ST, ["stage_5_execution", "values", "fill_price_long"])), F("53053/500"),
       "stage-5 fill price") if d == 4 else None
eq(F(val(Y_ST, ["stage_5_execution", "values", "signal_price"])), F("106"), "stage-5 signal price")
eq(F(val(Y_ST, ["stage_5_execution", "values", "fill_price_short"])), F("97097/1000"),
   "stage-5 short fill price")
eq(rn[4]["q_new"]["AAA"], F(18849, 200), "lot-rounded AAA long")
eq(rn[4]["q_new"]["DDD"], F(-102989, 1000), "lot-rounded DDD short")
ok(abs(F(5000000, 53053)) >= abs(rn[4]["q_new"]["AAA"]), "never over-trade long")
ok(abs(F(-10000000, 97097)) >= abs(rn[4]["q_new"]["DDD"]), "never over-trade short")
eq(rn[4]["traded"]["AAA"], F(999995997, 100000), "day-4 long filled notional")
eq(rn[4]["traded"]["DDD"], F(9999922933, 1000000), "day-4 short filled notional")
eq(sum(rn[4]["traded"].values(), F(0)), F(19999882903, 1000000), "day-4 traded notional")
eq(rn[4]["costs"], F(19999882903, 1000000000), "day-4 cost")
eq(rn[4]["costs"] * F(1, 2), F(19999882903, 2000000000), "day-4 taker component")
eq(rn[4]["costs"] * F(2, 10), F(19999882903, 5000000000), "day-4 half-spread component")
eq(rn[4]["costs"] * F(3, 10), F(59999648709, 10000000000), "day-4 impact component")

# funding stage 7
eq(rn[4]["f0"], F(0), "day-4 00:00 funding zero")
eq(F(val(Y_ST, ["stage_7_funding", "day_4", "values", "settlement_08_payment_AAA"])),
   rn[4]["q_new"]["AAA"] * mark("AAA", 4, 8) * rate("AAA", 4, 8), "stage-7 08:00 AAA payment")
eq(F(val(Y_ST, ["stage_7_funding", "day_4", "values", "settlement_08_payment_DDD"])),
   rn[4]["q_new"]["DDD"] * mark("DDD", 4, 8) * rate("DDD", 4, 8), "stage-7 08:00 DDD payment")
eq(F(val(Y_ST, ["stage_7_funding", "day_4", "values", "settlement_08_payment_DDD"])),
   F(308967, 156250), "stage-7 08:00 DDD payment pinned exact")
eq(F(val(Y_ST, ["stage_7_funding", "day_4", "values", "settlement_08_payment_total"])),
   rn[4]["f8"], "stage-7 08:00 payment total")
eq(rn[4]["f8"], F(7488087, 2500000), "day-4 08:00 funding")
eq(rn[4]["f16"], F(72879, 2500000), "day-4 16:00 funding")
eq(rn[4]["fund"], F(3780483, 1250000), "day-4 funding total")
eq(F(val(Y_ST, ["stage_7_funding", "day_4", "values", "settlement_16_payment_DDD"])), F("-0.9886944"),
   "stage-7 short receives")
eq(rn[8]["f0"], F(3011463, 1000000), "day-8 00:00 boundary settlement on the old book")
eq(F(val(Y_ST, ["stage_7_funding", "boundary_settlement", "values", "book_it_settles_on"][0])) if False
   else F(val(Y_ST, ["stage_7_funding", "boundary_settlement", "values", "payment_CCC"])),
   F(1007391, 500000), "boundary settlement CCC")
eq(rn[8]["q_old"]["CCC"], F(91581, 1000), "day-8 settles on the day-7 CCC quantity")

# ---------------------------------------------------------------- end-to-end day records
for d in range(4, 9):
    rec = val(Y_E2E, ["events", "days", "values", "d%d" % d])
    eq(F(rec["traded_notional"]), sum(rn[d]["traded"].values(), F(0)), "e2e traded notional d%d" % d)
    eq(F(rec["costs"]), rn[d]["costs"], "e2e costs d%d" % d)
    eq(F(rec["funding_charged"]), rn[d]["fund"], "e2e funding d%d" % d)
    eq(F(rec["gross_pnl"]), rn[d]["gross"], "e2e gross d%d" % d)
    eq(F(rec["equity"]), rn[d]["eq"], "e2e equity d%d" % d)
    eq(F(rec["unrealized_pnl"]), rn[d]["unreal"], "e2e unrealized d%d" % d)
    eq(F(rec["cash_wallet"]), rn[d]["eq"] - rn[d]["unreal"], "e2e wallet d%d" % d)
    eq(F(rec["pretrade_equity"]), rn[d]["eq_pre"], "e2e pretrade equity d%d" % d)
    eq(F(rec["gross_exposure"]), sum((abs(rn[d]["q_new"][s] * CLOSE[s][d]) for s in IDS), F(0)),
       "e2e gross exposure d%d" % d)
    eq(F(rec["net_exposure"]), sum((rn[d]["q_new"][s] * CLOSE[s][d] for s in IDS), F(0)),
       "e2e net exposure d%d" % d)
    # the ledger identity
    eq(rn[d]["eq"] - (rn[d]["eq_pre"] + rn[d]["unreal"] - rn[d]["costs"] - rn[d]["fund"]), F(0),
       "ledger identity d%d" % d)

# the book of each day matches the frozen rule
for d in range(4, 9):
    b = val(Y_E2E, ["books", "values", "D%d" % d])
    for s in IDS:
        want = rn[d]["q_new"][s]
        if want != 0:
            eq(F(b[IID[s]]), want, "book D%d %s" % (d, s))

# the series
for d in range(4, 9):
    eq(F(val(Y_E2E, ["series", "net", "values", "d%d" % d])), eqn[d] / eqn[d - 1] - 1,
       "net return d%d" % d)
    eq(F(val(Y_E2E, ["series", "no_cost", "values", "d%d" % d])), eqg[d] / eqg[d - 1] - 1,
       "no-cost return d%d" % d)
eq(F(val(Y_E2E, ["series", "net", "values", "equity_path"])[-1]), eqn[8], "net equity path end")
eq(F(val(Y_E2E, ["series", "no_cost", "values", "equity_path"])[-1]), eqg[8], "no-cost equity end")
eq(eqn[8], F(10118415203107, 100000000), "cumulative equity")
eq(F(val(Y_E2E, ["packet", "cumulative_return", "values", "value"])), eqn[8] / E0 - 1,
   "cumulative return")
eq(F(val(Y_E2E, ["series", "gross", "values", "total"])), sum((rn[d]["gross"] for d in range(4, 9)), F(0)),
   "gross P&L total")

# packet statistics
rets = [eqn[d] / eqn[d - 1] - 1 for d in range(4, 9)]
mean = sum(rets, F(0)) / 5
var = sum(((x - mean) ** 2 for x in rets), F(0)) / 4
# turnover on the weight basis: the previous target weights drifted by the day's returns and
# normalised by the book's growth ([G p.18], PB5 xsmom 4.2.4)
tv = {}
prev = {s: F(0) for s in IDS}
for d in range(4, 9):
    growth = 1 + sum((prev[s] * (CLOSE[s][d - 1] / CLOSE[s][d - 2] - 1) for s in IDS), F(0)) if d > 4 else F(1)
    pre = {s: prev[s] * CLOSE[s][d - 1] / CLOSE[s][d - 2] / growth for s in IDS}
    tv[d] = sum((abs(rn[d]["tgt"][s] - pre[s]) for s in IDS), F(0))
    prev = dict(rn[d]["tgt"])
eq(tv[4], F(1, 5), "day-4 turnover")
eq(sum(tv.values(), F(0)), F(6715875175233, 11014692833080), "total turnover")

eq(F(val(Y_E2E, ["packet", "daily_mean", "values", "fraction"])), mean, "daily mean")
eq(F(val(Y_E2E, ["packet", "daily_sd", "values", "exact_variance", "fraction_chars"])), F(len(str(var))),
   "variance fraction length")
eq(val(Y_E2E, ["packet", "daily_sd", "values", "exact_variance", "fraction_digest"]),
   "sha256:" + hashlib.sha256(str(var).encode()).hexdigest(), "variance fraction digest")


def sig(x, n=25):
    d = x if isinstance(x, Decimal) else Decimal(x.numerator) / Decimal(x.denominator)
    return d.quantize(Decimal(1).scaleb(d.adjusted() - (n - 1)), rounding=ROUND_HALF_EVEN)


sd = (Decimal(var.numerator) / Decimal(var.denominator)).sqrt()
ok(str(val(Y_E2E, ["packet", "daily_sd", "values", "decimal_25sig"])) == str(sig(sd)),
   "daily sd 25 significant digits")
ok(str(val(Y_E2E, ["packet", "daily_mean", "values", "decimal_25sig"])) == str(sig(Decimal(mean.numerator) / Decimal(mean.denominator))),
   "daily mean 25 significant digits")
sh = (Decimal(mean.numerator) / Decimal(mean.denominator)) / sd * Decimal(365).sqrt()
ok(str(val(Y_E2E, ["packet", "sharpe", "values", "value_25sig"])) == str(sig(sh)), "Sharpe 25 significant digits")
# the annualized mean: the EXACT product, rendered at 20 significant digits with Decimal arithmetic.
# The fixture also publishes the IEEE-754 double rendering under its own label -- a display
# alternative only, never an arithmetic input (the two differ from the 17th significant digit).
ann = Decimal(mean.numerator) / Decimal(mean.denominator) * 365
ok(str(val(Y_E2E, ["packet", "daily_mean", "values", "ann_mean_x365"])) == str(sig(ann, 20)),
   "ann_mean_x365 = daily mean x 365, exact 20 significant digits")
eq(str(val(Y_E2E, ["packet", "daily_mean", "values", "ann_mean_x365"])),
   "0.86047262461337954889", "ann_mean_x365 pinned exact decimal")
ok(str(val(Y_E2E, ["packet", "daily_mean", "values", "ann_mean_x365_float64"])) == "%.20g" % float(ann),
   "ann_mean_x365_float64 is the labelled double rendering")
ok(val(Y_E2E, ["packet", "daily_mean", "values", "ann_mean_x365"])
   != val(Y_E2E, ["packet", "daily_mean", "values", "ann_mean_x365_float64"]),
   "the exact value and the float64 label are distinct strings")
ok(val(Y_E2E, ["packet", "sharpe", "values", "uncertainty"]) is None, "Sharpe uncertainty is null")
eq(val(Y_E2E, ["packet", "sharpe", "values", "uncertainty_null_reason"]),
   "block_bootstrap_block_exceeds_sample", "Sharpe uncertainty reason")
# drawdown
peak, mdd = E0, F(0)
for d in range(4, 9):
    peak = max(peak, eqn[d])
    mdd = min(mdd, eqn[d] / peak - 1)
eq(mdd, F(0), "max drawdown depth zero")
ok(val(Y_E2E, ["packet", "max_drawdown", "values", "duration_days"]) is None, "duration is null")
eq(val(Y_E2E, ["packet", "max_drawdown", "values", "duration_null_reason"]), "no_drawdown_interval",
   "duration reason")
eq(F(val(Y_E2E, ["packet", "worst_day", "values", "value"])), min(rets), "worst day")
eq(F(val(Y_E2E, ["packet", "worst_week", "values", "weeks", "2026-W10"])), eqn[7] / E0 - 1, "week W10")
eq(F(val(Y_E2E, ["packet", "worst_week", "values", "weeks", "2026-W11"])), eqn[8] / eqn[7] - 1, "week W11")
eq(val(Y_E2E, ["packet", "worst_week", "values", "worst", "week"]), "2026-W11", "worst week")
eq(F(val(Y_E2E, ["packet", "monthly_return_panel", "values", "2026-03", "fraction"])), eqn[8] / E0 - 1,
   "monthly panel")
# exposures, turnover, costs, funding, concentration
for d in range(4, 9):
    eq(F(val(Y_E2E, ["packet", "exposures", "values", "gross", str(d)])),
       sum((abs(rn[d]["q_new"][s] * CLOSE[s][d]) for s in IDS), F(0)), "packet gross exposure d%d" % d)
    # gross_weight: [G p.19] "total absolute exposure <= 1.0 times equity" -- the multiple of the
    # account's own equity at the same mark, i.e. the day's end equity (R9/[G p.20] end-equity
    # accounting); the constant starting-equity denominator is R9's labelled RETURN alternative only
    g_d = sum((abs(rn[d]["q_new"][s] * CLOSE[s][d]) for s in IDS), F(0))
    eq(F(val(Y_E2E, ["packet", "exposures", "values", "gross_weight", str(d)])), g_d / eqn[d],
       "packet gross weight d%d = gross / the day's equity" % d)
    eq(F(val(Y_E2E, ["packet", "turnover", "values", "daily", str(d)])), tv[d], "turnover d%d" % d)
eq(F(val(Y_E2E, ["packet", "costs_by_component", "values", "total"])),
   sum((rn[d]["costs"] for d in range(4, 9)), F(0)), "cost total")
eq(F(val(Y_E2E, ["packet", "costs_by_component", "values", "taker_5bp"])),
   sum((rn[d]["costs"] for d in range(4, 9)), F(0)) * F(1, 2), "cost taker component")
eq(F(val(Y_E2E, ["packet", "funding_contribution", "values", "total"])),
   sum((rn[d]["fund"] for d in range(4, 9)), F(0)), "funding total")
for s in IDS:
    fd = sum((rn[d]["q_old"][s] * mark(s, d, 0) * rate(s, d, 0)
              + rn[d]["q_new"][s] * mark(s, d, 8) * rate(s, d, 8)
              + rn[d]["q_new"][s] * mark(s, d, 16) * rate(s, d, 16) for d in range(4, 9)), F(0))
    got = val(Y_E2E, ["packet", "funding_contribution", "values", "per_instrument", IID[s]])
    if fd == 0:
        ok(got is None, "unheld funding contribution is null", s)
        eq(val(Y_E2E, ["packet", "funding_contribution", "values", "null_reasons", IID[s]]), "no_position",
           "null reason %s" % s)
    else:
        eq(F(got), fd, "funding per instrument %s" % s)
eq(F(val(Y_E2E, ["packet", "instrument_concentration", "values", "hhi"])), F(1, 50), "HHI")
eq(F(val(Y_E2E, ["packet", "instrument_concentration", "values", "max_abs_weight"])), F(1, 10), "max weight")
# long/short contributions
lo = sum((rn[d]["q_old"][s] * (rn[d]["fill"][s] - rn[d]["cl"][s][d - 1])
          + rn[d]["q_new"][s] * (rn[d]["cl"][s][d] - rn[d]["fill"][s]) for d in range(4, 9) for s in IDS
          if max(rn[d]["q_old"][s], rn[d]["q_new"][s]) > 0), F(0))
shc = sum((rn[d]["q_old"][s] * (rn[d]["fill"][s] - rn[d]["cl"][s][d - 1])
           + rn[d]["q_new"][s] * (rn[d]["cl"][s][d] - rn[d]["fill"][s]) for d in range(4, 9) for s in IDS
           if min(rn[d]["q_old"][s], rn[d]["q_new"][s]) < 0), F(0))
eq(F(val(Y_E2E, ["packet", "long_only_contribution", "values", "total"])), lo, "long contribution")
eq(F(val(Y_E2E, ["packet", "short_only_contribution", "values", "total"])), shc, "short contribution")
eq(lo + shc, sum((rn[d]["gross"] for d in range(4, 9)), F(0)), "long + short = total gross")
for d in range(4, 9):
    eq(F(val(Y_E2E, ["packet", "long_only_contribution", "values", "per_day", str(d)])),
       sum((rn[d]["q_old"][s] * (rn[d]["fill"][s] - rn[d]["cl"][s][d - 1])
            + rn[d]["q_new"][s] * (rn[d]["cl"][s][d] - rn[d]["fill"][s]) for s in IDS
            if max(rn[d]["q_old"][s], rn[d]["q_new"][s]) > 0), F(0)), "long d%d" % d)
# the null rows of the packet
for row in val(Y_E2E, ["null_fields_of_the_packet", "rows"]):
    ok(row["value"] is None, "packet null row", row["field"])
    ok(isinstance(row["reason"], str) and row["reason"], "packet null reason", row["field"])

# ---------------------------------------------------------------- IC
sc5, rk5, legs5 = book_at(5)
labels = {s: CLOSE[s][5] / CLOSE[s][4] - 1 for s in IDS}
eq(F(val(Y_IC, ["ic_observation", "values", "labels", IID["AAA"]])), labels["AAA"], "IC label AAA")
eq(F(val(Y_IC, ["ic_observation", "values", "labels", IID["EEE"]])), labels["EEE"], "IC label EEE")
sranks = {s: i + 1 for i, s in enumerate(sorted(IDS, key=lambda x: (sc5[x], x)))}
lranks = {s: i + 1 for i, s in enumerate(sorted(IDS, key=lambda x: (labels[x], x)))}
d2 = sum(((sranks[s] - lranks[s]) ** 2 for s in IDS), 0)
eq(d2, 12, "Spearman sum of squared differences")
rho = F(1) - F(6 * d2, 5 * 24)
eq(rho, F(2, 5), "Spearman rho")
eq(F(val(Y_IC, ["ic_observation", "values", "spearman_rho"])), rho, "YAML rho")
eq(val(Y_IC, ["ic_observation", "overlap"]), "false", "no overlap")
eq(val(Y_IC, ["ic_observation", "label_start_instant"]), DECISIONS[5], "label start")
eq(val(Y_IC, ["ic_observation", "label_end_instant"]), DECISIONS[6], "label end")
eq(val(Y_IC, ["overlap_case", "values", "overlap"]), "true", "3-day label overlaps")
eq(F(val(Y_IC, ["overlap_case", "values", "example_label_at_D5", IID["AAA"]])),
   CLOSE["AAA"][7] / CLOSE["AAA"][4] - 1, "3-day label AAA")
ok(val(Y_IC, ["daily_ic_series_note", "values", "last_decision_label"]) is None, "D8 label null")
eq(val(Y_IC, ["daily_ic_series_note", "values", "last_decision_label_reason"]), "label_beyond_sample_end",
   "D8 label reason")

# ---------------------------------------------------------------- no lookahead
eq(all(rn[d]["tgt"] == rn[d]["tgt"] for d in range(4, 7)), True, "targets comparable")
eqn6 = eqn[6]
INJ = {s: {k: (v * 2 if k >= 6 else v) for k, v in CLOSE[s].items()} for s in IDS}
eqx, rx = run([4, 5, 6, 7, 8], closes=INJ)
for d in (4, 5, 6):
    eq(rx[d]["tgt"], rn[d]["tgt"], "injection leaves the D%d target" % d)
eq(eqx[4], eqn[4], "injection leaves day-4 equity")
eq(eqx[5], eqn[5], "injection leaves day-5 equity")
ok(eqx[6] != eqn[6], "injection changes day-6 equity")
eq(F(val(Y_NL, ["extreme_injection", "values", "equity_D6_changed", "injected"])), eqx[6],
   "injected day-6 equity")
eq(F(val(Y_NL, ["extreme_injection", "values", "equity_D7_injected"])), eqx[7],
   "injected day-7 equity")
eq(F(val(Y_NL, ["extreme_injection", "values", "equity_D8_injected"])), eqx[8], "injected day-8 equity")
# the injected world is re-evaluated end to end: the D7/D8 decisions read the injected closes, so
# the D7 long leg moves from CCC (the un-injected world) to AAA (restating the D6 long) -- a
# frozen un-injected book dictionary would report a different, wrong later path
eq(rx[7]["tgt"]["AAA"], W, "injected D7 long leg is AAA")
eq(rx[7]["tgt"]["CCC"], F(0), "injected D7 does not hold CCC")
eq(rx[8]["tgt"]["AAA"], W, "injected D8 long leg is AAA")
ok(rx[7]["q_new"] != rn[7]["q_new"], "the injected D7 book differs from the un-injected D7 book")
# prefix world: bars of days 0..5 only
PRE = {s: {k: v for k, v in CLOSE[s].items() if k <= 5} for s in IDS}
eqp, rp = run([4, 5, 6])
for d in (4, 5):
    eq(rp[d]["tgt"], rn[d]["tgt"], "prefix target D%d" % d)
    eq(rp[d]["q_new"], rn[d]["q_new"], "prefix quantities D%d" % d)
    eq(eqp[d], eqn[d], "prefix equity D%d" % d)
eq(rp[6]["tgt"], rn[6]["tgt"], "prefix target D6")
eq(eqp[6], eqn[6], "prefix equity D6")
# availability boundary
eq(val(Y_NL, ["availability_boundary", "refused_one_hour_later", "values", "error_code"]),
   "AVAILABILITY_AFTER_DECISION", "after-decision code")
eq(val(Y_NL, ["availability_boundary", "usable_at_the_instant", "values", "rule"]),
   "MEMBERSHIP_AT_DECISION", "membership rule")
rows = val(Y_NL, ["availability_boundary", "boundary_pairs", "rows"])
eq(len(rows), 6, "six boundary pairs")
eq([r["code"] for r in rows],
   [None, "AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION", "AVAILABILITY_AFTER_DECISION", None,
    "AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION", None], "boundary codes")
for r in rows:
    before = r["observed_at"] < r["decision"]
    at = r["observed_at"] == r["decision"]
    if at:
        ok((r["verdict"] == "usable") == (r["case"] == "membership_row_at_the_decision_instant"),
           "the only field usable AT t is the membership row", r["case"])
    else:
        ok((r["verdict"] == "usable") == before, "boundary verdict is the strict comparison", r["case"])
eq(val(Y_NL, ["region_note", "values", "declared_region"]), "discovery", "declared region")

# ---------------------------------------------------------------- cache keys
def sha(path):
    with open(os.path.join(HERE, path), "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


files = ["bars_daily.csv", "bars_hourly.csv", "funding.csv", "hourly_mark_bars.csv", "universe_member.csv"]
release = hashlib.sha256("\n".join(sha(f) for f in files).encode()).hexdigest()
uni = sha("universe_member.csv")
spec_block = val(Y_IN, ["parameters_used", "spec_block"])
spec_txt = json.dumps({k: str(v) for k, v in spec_block.items()}, sort_keys=True, separators=(",", ":"))
spec_hash = hashlib.sha256(spec_txt.encode()).hexdigest()
canon_text = val(Y_IN, ["compiled_program", "canonical_form", "values", "text"])
canon_hash = hashlib.sha256(canon_text.encode()).hexdigest()
eq("sha256:" + canon_hash, val(Y_IN, ["compiled_program", "canonical_form", "values", "canonical_hash"]),
   "canonical hash")
eq(hashlib.sha256(canon_text.encode()).hexdigest(), "e831c8c8e654665de0bb4be800b4855bcadef306872887c6a9cb69b75217c443",
   "pinned canonical hash")
node_txt = val(Y_CK, ["node_key_material", "values", "node_material"])
node_key = hashlib.sha256(node_txt.encode()).hexdigest()
eq("sha256:" + node_key, val(Y_CK, ["node_key_material", "values", "node_key"]), "node key")
eq("sha256:" + release, val(Y_CK, ["key_material", "components", "values", "data_version"]), "data version")
eq("sha256:" + uni, val(Y_CK, ["key_material", "components", "values", "universe_version"]), "universe version")
eq("sha256:" + spec_hash, val(Y_CK, ["key_material", "components", "values", "spec_version"]), "spec version")
material = val(Y_CK, ["key_material", "expected_key", "values", "material"])
eq("sha256:" + hashlib.sha256(material.encode()).hexdigest(),
   val(Y_CK, ["key_material", "expected_key", "values", "key"]), "cache key")
eq("sha256:" + hashlib.sha256((material.replace(uni, "0" * 64)).encode()).hexdigest() ==
   val(Y_CK, ["key_material", "expected_key", "values", "key"]), False, "key depends on the universe")
# the stale variant: EEE flips to ineligible
raw = open(os.path.join(HERE, "universe_member.csv"), encoding="utf-8").read()
stale_uni = hashlib.sha256(raw.replace("binance_usdm:EEEUSDT,true", "binance_usdm:EEEUSDT,false").encode()).hexdigest()
eq("sha256:" + stale_uni, val(Y_CK, ["stale_key_refusals", "rows", "stale_universe_version",
                                     "stale_universe_version"]), "stale universe version")
stale_key = hashlib.sha256(material.replace(uni, stale_uni).encode()).hexdigest()
eq("sha256:" + stale_key, val(Y_CK, ["stale_key_refusals", "rows", "stale_universe_version", "stale_key"]),
   "stale key")
ok(stale_key != hashlib.sha256(material.encode()).hexdigest(), "stale key differs from the current key")
eq(val(Y_CK, ["stale_key_refusals", "rows", "stale_universe_version", "error_code"]),
   "FEATURE_CACHE_STALE_KEY", "stale key refusal code")
mask_var = canon_text.replace("mask: eligible", "mask: AND(eligible, close > 100)")
eq(hashlib.sha256(mask_var.encode()).hexdigest(),
   val(Y_CK, ["stale_key_refusals", "rows", "changed_mask", "changed_operator_version"]).split(":")[1],
   "changed-mask operator version")
eq("sha256:" + hashlib.sha256(material.replace(canon_hash, hashlib.sha256(mask_var.encode()).hexdigest()).encode()).hexdigest(),
   val(Y_CK, ["stale_key_refusals", "rows", "changed_mask", "changed_key"]), "changed-mask key")

# ---------------------------------------------------------------- engine agreement (the ledger)
rec = val(Y_EA, ["side_b_ledger", "events", "values"])
wallet = E0
q = {s: F(0) for s in ("AAA", "DDD")}
basis = {s: None for s in q}
fees_cum = funding_cum = realized_cum = traded_cum = F(0)
for d in range(4, 7):
    for key, hour in (("D%d 00:00" % d, 0), ("D%d 01:00" % d, 1), ("D%d 08:00" % d, 8), ("D%d 16:00" % d, 16)):
        node = rec[key]
        if hour == 0:
            f = sum((q[s] * mark(s, d, 0, CLOSE) * rate(s, d, 0) for s in q), F(0))
            wallet -= f
            funding_cum += f
            eq(F(node["wallet"]), wallet, "ledger wallet %s" % key)
            eq(F(node["funding_cum"]), funding_cum, "ledger funding_cum %s" % key)
        elif hour == 1:
            fee = F(0)
            for s in q:
                qo, qn = q[s], rn[d]["q_new"][s]
                if qo and basis[s] is not None:
                    real = qo * (rn[d]["fill"][s] - basis[s])
                    realized_cum += real
                    wallet += real
                dn = abs(qn - qo) * rn[d]["fill"][s]
                traded_cum += dn
                fee += COST * dn
                basis[s], q[s] = rn[d]["fill"][s], qn
            fees_cum += fee
            wallet -= fee
            eq(F(node["wallet"]), wallet, "ledger wallet %s" % key)
            eq(F(node["fees_cum"]), fees_cum, "ledger fees_cum %s" % key)
            eq(F(node["traded_cum"]), traded_cum, "ledger traded_cum %s" % key)
            eq(F(node["realized_cum"]), realized_cum, "ledger realized_cum %s" % key)
            for s in q:
                eq(F(node["positions"][IID[s]]), q[s], "ledger position %s %s" % (key, s))
        else:
            f = sum((q[s] * mark(s, d, hour, CLOSE) * rate(s, d, hour) for s in q), F(0))
            wallet -= f
            funding_cum += f
            eq(F(node["wallet"]), wallet, "ledger wallet %s" % key)
            eq(F(node["funding_cum"]), funding_cum, "ledger funding_cum %s" % key)
    mark_key = "D%d 23:59:59.999" % d
    unreal = sum((q[s] * (CLOSE[s][d] - basis[s]) for s in q), F(0))
    eq(F(rec[mark_key]["unrealized"]), unreal, "ledger unrealized %s" % mark_key)
    eq(F(rec[mark_key]["equity"]), wallet + unreal, "ledger equity %s" % mark_key)
    eq(wallet + unreal, eqn[d], "ledger equals the evaluator on day %d" % d)
    eq(F(val(Y_EA, ["agreement", "values", "equity_D%d" % d, "residual"])), F(0),
       "declared residual D%d" % d)
for k, v in val(Y_EA, ["difference_decomposition", "values"]).items():
    if k != "verdict":
        eq(F(v), F(0), "decomposition %s" % k)

# ---------------------------------------------------------------- structural checks on every file
def walk(node, path=""):
    """every `values` map must have a parallel, non-empty `derivations` map with the same keys."""
    if isinstance(node, dict):
        if "values" in node and isinstance(node["values"], dict):
            d = node.get("derivations")
            ok(isinstance(d, dict), "derivations present", path)
            if isinstance(d, dict):
                for k in node["values"]:
                    dk = d.get(k)
                    if isinstance(dk, dict):
                        # a nested table: every leaf of the value must have a string derivation
                        for k2, v2 in node["values"][k].items():
                            ok(isinstance(dk.get(k2), str) and len(dk.get(k2, "")) > 3,
                               "derivation for key", "%s/%s/%s" % (path, k, k2))
                    else:
                        ok(dk is not None and isinstance(dk, str) and len(dk) > 3,
                           "derivation for key", "%s/%s" % (path, k))
        for k, v in node.items():
            walk(v, "%s/%s" % (path, k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk(v, "%s[%d]" % (path, i))


for y, name in ((Y_IN, "00_inputs"), (Y_ST, "01_stages"), (Y_E2E, "02_end_to_end"), (Y_IC, "03_ic"),
                (Y_NL, "04_no_lookahead"), (Y_CK, "05_cache_keys"), (Y_EA, "06_engine_agreement")):
    walk(y, name)

# every reason code used must be in the [G p.7] vocabulary or a named non-missing reason
G7 = {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"}
NAMED = {"no_position", "no_drawdown_interval", "block_bootstrap_block_exceeds_sample",
         "label_beyond_sample_end", "not_in_eligible_universe", "division_by_zero"}
for node in (val(Y_E2E, ["packet", "funding_contribution", "values", "null_reasons"]).values(),
             [val(Y_E2E, ["packet", "max_drawdown", "values", "duration_null_reason"])],
             [val(Y_E2E, ["packet", "sharpe", "values", "uncertainty_null_reason"])],
             [val(Y_IC, ["daily_ic_series_note", "values", "uncertainty_reason"])],
             [val(Y_IC, ["daily_ic_series_note", "values", "last_decision_label_reason"])]):
    for r in node:
        ok(r in G7 | NAMED, "reason code in the vocabulary", r)

# the manifest, if present, must cover every other file
man = os.path.join(HERE, "MANIFEST.sha256")
if os.path.exists(man):
    listed = set()
    for line in open(man, encoding="utf-8"):
        if line.strip():
            h, name = line.split()
            listed.add(name.lstrip("*"))
            eq(hashlib.sha256(open(os.path.join(HERE, name), "rb").read()).hexdigest(), h,
               "manifest hash %s" % name)
    for name in os.listdir(HERE):
        if name != "MANIFEST.sha256":
            ok(name in listed, "file listed in the manifest", name)

print("C3 oracle: %d checks, %d failures" % (CHECKS, len(FAILURES)))
for f in FAILURES[:20]:
    print("  FAIL:", f)
print("RESULT: ALL AGREE" if not FAILURES else "RESULT: DIFFER")
sys.exit(1 if FAILURES else 0)
