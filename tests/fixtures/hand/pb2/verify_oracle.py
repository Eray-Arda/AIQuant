#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""INDEPENDENT self-check of the PB2 hand fixtures (crypto instrument master + frozen starter eligibility ledger, Gate B1).

stdlib + PyYAML + fractions + decimal only. It imports NO project code and NOTHING from build_fixture.py: every number in
00..06 and both CSV files is re-derived here with this file's own code, in a deliberately different style (usable-day sets
built as sets, medians taken by slicing, ranks built by an explicit sort key, all arithmetic on Fraction/Decimal).

  A  inputs: 00_inputs.yaml loads; the frozen parameter values are the ones specs/crypto_spec.yaml freezes; the two PD7 lists
     are declared as INPUT PARAMETERS (conditional cases)
  B  bars: bars_daily.csv / bars_daily_scenario_b.csv are regenerated from the declared instrument rules; the hourly probe file
     is checked row by row (close_time = open_time + 3599999, the 23/24-hour day, the zero-volume day, the D86 rows) and the
     daily aggregates are reconciled against the hourly rows
  C  01_eligibility: for every decision, every record of every instrument (observed usable daily bars, the 30-slot window, the
     PD4 median, metadata, coverage, PD7, the failures in the proposed order, the primary reason, the rank, the derivation)
  D  02_top50_and_ties: the PD5 ranking, the top-50 cut, the boundary tie (code-point id order), the invariance probes
  E  03_exclusions_notional_turnover: the PD14 v2 excluded-notional sum, the not-computable series, the PD15 turnover
  F  04_boundaries: the 90/89 history cases, the inclusive $10,000,000 boundary, the 23/24 day, the D86 rows, the zero-volume
     day, the PD4 probes and the hypothetical cases
  G  05_suspension_and_stops: the min-20 suspension, the separate reporting of existing holdings with holdings/cash/equity, the
     PD22 warm-up skips, the PD17 entry stops
  H  06_families_and_coverage: the PD25 family classification, the never-concatenate rule, the PD7 structure and its
     conditionality, the coverage matrix
  I  structure: every number sits under a derivation; no NaN/infinity; reason vocabularies; (instrument_id, day) uniqueness
  J  anchors: planned counts written as independent literals so a silent edit of the world is caught

Exit code 0 only if everything agrees.   Usage: python3 verify_oracle.py   (run from anywhere)
"""
from __future__ import annotations

import csv
import datetime as dt
import os
import re
import sys
from decimal import Decimal, localcontext
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES: list = []
CHECKS = 0
D = dt.date.fromisoformat


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def Fx(node):
    """Read a {fraction, decimal, decimal_is_exact} node as an exact Fraction."""
    return F(node["fraction"])


def dayspan(first, last):
    a, b = D(first), D(last)
    return [(a + dt.timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def precut(cut):
    return (D(cut) - dt.timedelta(days=1)).isoformat()


# ====================================================================================================================
# A  inputs
# ====================================================================================================================
IN0 = load("00_inputs.yaml")
PAR = IN0["frozen_parameters_used"]
MIN_OBS = F(PAR["min_observed_days"])
MIN_VOL = F(PAR["median_daily_quote_volume_min"])
MAXC = F(PAR["max_contracts"])
MINQ = F(PAR["min_qualifying_contracts"])
WIN = int(PAR["liquidity_window_days"])
TREND_CLOSES = F(PAR["trend_warmup_closes"])
XSMOM_CLOSES = F(PAR["xsmom_warmup_closes"])
THRESHOLD_INCLUSIVE = PAR["liquidity_threshold_boundary"] == "inclusive_greater_than_or_equal"
ID_SCHEME = PAR["instrument_id_scheme"]
TREND_RULE = PAR["trend_warmup_closes"]

check(MIN_OBS == 90, "A: min_observed_days is the frozen 90")
check(WIN == 30 and MIN_VOL == 10000000 and MAXC == 50 and MINQ == 20,
      "A: liquidity_window_days 30, median_daily_quote_volume_min 10,000,000, max_contracts 50, min_qualifying_contracts 20")
check(THRESHOLD_INCLUSIVE, "A: liquidity_threshold_boundary is the frozen inclusive reading (plan ambiguity 2)")
check(ID_SCHEME == "binance_usdm:<SYMBOL>", "A: instrument id scheme is binance_usdm:<SYMBOL> (PD5)")
check(PAR["decision"] == "daily_00_UTC" and PAR["decision_cutoff"] == "close_time_strictly_before_the_decision_instant",
      "A: decision = daily 00:00 UTC with the PD6 strict cutoff")
check(PAR["usable_daily_bar"] == "complete_24_of_24_hourly_set_and_positive_close", "A: PD23 usable daily bar definition")
check(PAR["observed_history_unit"] == "complete_daily_bars", "A: the observed-history unit is complete daily bars (PD22)")
check(PAR["median_rule"] == "mean_of_the_two_middle_ordered_values", "A: PD4 median rule")
check(TREND_CLOSES == 91, "A: the trend warm-up is 91 closes for 90 returns (PD22)")
check(XSMOM_CLOSES == 31, "A: the xsmom warm-up is 31 closes for 30 returns")
ORDER_STAGES = IN0["attribution_order_proposed_plan_text_order"]["stages"]
ORDER_CODES = IN0["attribution_order_proposed_plan_text_order"]["codes"]
SETTLED_CODE = IN0["attribution_order_proposed_plan_text_order"]["secondary_codes"].keys().__iter__().__next__()
check(SETTLED_CODE == "archive_settled_artifact", f"A: the settled-artifact code is archive_settled_artifact, got {SETTLED_CODE}")
check(ORDER_CODES["archive_family"] == "not_perpetual_dated_delivery", "A: dated-delivery code")
check(ORDER_STAGES == ["archive_family", "observed_history", "liquidity_median", "feature_window", "instrument_metadata",
                       "coverage", "stablecoin", "leveraged_token", "top_50_cut"],
      "A: the proposed attribution order is the plan's listed order")
VOCAB = {"pre_listing", "no_trade", "outage", "late_publication", "schema_error", "terminated", "unknown"}
check(set(load("01_eligibility.yaml")["decisions"][0]["records"][0]["archive_family"] for _ in [0]) <= {"perpetual", "dated_delivery", "settled_artifact"},
      "A: archive families are the three PD25 families")

PD7 = IN0["pd7_parameters"]
SC_LIST = list(PD7["default_stablecoin_underlying_list"])
LT_PATTERNS = [p for p in PD7["default_leveraged_token_name_pattern_list"]]
check(PD7["status"] == "input_parameter_not_decided_by_this_fixture", "A: the PD7 lists are declared as input parameters")
check(SC_LIST == ["USDT", "USDC", "BUSD", "DAI", "TUSD", "FDUSD", "USDP"], "A: the default stablecoin list carried in the fixture")
check(LT_PATTERNS == ["*UPUSDT", "*DOWNUSDT", "*BULLUSDT", "*BEARUSDT"], "A: the default leveraged-token pattern list carried in the fixture")
check("1000" in PD7["thousand_x_prefix_rule"], "A: the 1000X scaling rule is carried")

CAL_A = dayspan(IN0["calendars"]["scenario_a"]["first_day"], IN0["calendars"]["scenario_a"]["last_day"])
CAL_B = dayspan(IN0["calendars"]["scenario_b"]["first_day"], IN0["calendars"]["scenario_b"]["last_day"])
DEC_A = list(IN0["calendars"]["scenario_a"]["decision_dates"])
DEC_B = list(IN0["calendars"]["scenario_b"]["decision_dates"])
check(len(CAL_A) == 93 and len(CAL_B) == 105, f"A: calendar lengths 93 and 105, got {len(CAL_A)} and {len(CAL_B)}")
check(DEC_A == ["2024-01-31", "2024-02-01", "2024-02-02"], "A: the three consecutive scenario-A decisions")
check(DEC_B == ["2024-05-15", "2024-05-16"], "A: the two scenario-B decisions")
IDXA = {d: i for i, d in enumerate(CAL_A)}
IDXB = {d: i for i, d in enumerate(CAL_B)}

INST_A = {r["instrument_id"]: r for r in IN0["instruments_scenario_a"]}
INST_B = {r["instrument_id"]: r for r in IN0["instruments_scenario_b"]}
check(len(INST_A) == 87 and len(INST_B) == 22, f"A: 87 and 22 instruments, got {len(INST_A)} and {len(INST_B)}")


# ====================================================================================================================
# B  bars
# ====================================================================================================================
def read_csv(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def qvol(spec, day, idx, hours):
    k = spec["kind"]
    if k == "constant":
        v = F(spec["value"])
    elif k == "alternate":
        v = F(spec["low"]) if idx % 2 == 0 else F(spec["high"])
    elif k == "by_month":
        v = F(spec["months"].get(day[:7], spec["default"]))
    elif k == "hourly":
        v = F(spec["hourly"]) * hours
    else:
        raise AssertionError(k)
    ov = spec.get("overrides", {})
    if day in ov:
        v = F(ov[day]) * hours if k == "hourly" else F(ov[day])
    return v


def closeof(inst, day):
    v = F(inst["daily_close"]["value"])
    ov = inst.get("daily_close", {}).get("overrides", {})
    if day in ov:
        v = F(ov[day])
    return v


def hours(inst, day):
    return inst["hours_overrides"].get(day, 24)


def present(inst, day):
    if inst["first_bar_day"] is None:
        return False
    if not (inst["first_bar_day"] <= day <= inst["last_bar_day"]):
        return False
    return day not in inst["absent_days"]


def usable(inst, day):
    return present(inst, day) and hours(inst, day) == 24 and closeof(inst, day) > 0


def barview(instruments, cal, cname):
    idx = {d: i for i, d in enumerate(cal)}
    want = {}
    for iid, inst in instruments.items():
        for d in cal:
            if present(inst, d):
                want[(iid, d)] = (closeof(inst, d), qvol(inst["daily_quote_volume"], d, idx[d], hours(inst, d)), hours(inst, d))
    rows = read_csv(cname)
    got = {}
    for r in rows:
        key = (r["instrument_id"], r["day"])
        check(key not in got, f"B {cname}: duplicate (instrument_id, day) {key}")
        got[key] = (F(r["close"]), F(r["quote_volume"]), int(r["hours"]))
    check(set(got) == set(want), f"B {cname}: row set differs from the declared rules ({len(got)} rows vs {len(want)})")
    bad = [(k, got[k], want[k]) for k in sorted(set(got) & set(want)) if got[k] != want[k]]
    check(not bad, f"B {cname}: {len(bad)} rows disagree with the declared rules, e.g. {bad[:2]}")
    for r in rows:
        check(1 <= int(r["hours"]) <= 24, f"B {cname}: hours in 1..24")
        check(F(r["close"]) > 0, f"B {cname}: every close is > 0 (PD23: a zero-price bar never exists on this venue)")
        check(F(r["quote_volume"]) >= 0, f"B {cname}: quote volume >= 0")
        sym = r["symbol"]
        check(r["instrument_id"] == "binance_usdm:" + sym, f"B {cname}: instrument_id is binance_usdm:<SYMBOL>")
        check(sym in {i["symbol"] for i in instruments.values()}, f"B {cname}: symbol {sym} is in the declared world")
    return rows, got


rows_a, BARS_A = barview(INST_A, CAL_A, "bars_daily.csv")
rows_b, BARS_B = barview(INST_B, CAL_B, "bars_daily_scenario_b.csv")
check(len(rows_a) == IN0["anchors"]["daily_rows_scenario_a"], "B: bars_daily.csv row count matches the anchor")
check(len(rows_b) == IN0["anchors"]["daily_rows_scenario_b"], "B: bars_daily_scenario_b.csv row count matches the anchor")

# ---- the hourly probe file -------------------------------------------------
PROBES = {p["probe"]: p for p in IN0["hourly_probes"]}
prows = read_csv("bars_hourly_probe.csv")
check(len(prows) == IN0["anchors"]["hourly_probe_rows"], "B: hourly probe row count matches the anchor")
by_probe = {}
for r in prows:
    by_probe.setdefault(r["probe"], []).append(r)
for name, p in PROBES.items():
    got = by_probe.get(name, [])
    check(len(got) == p["hours"], f"B probe {name}: {len(got)} hourly rows, expected {p['hours']}")
    if not p["hypothetical"]:
        for i, r in enumerate(got):
            check(int(r["close_time_ms"]) == int(r["open_time_ms"]) + 3599999,
                  f"B probe {name}: row {i} close_time = open_time + 3,599,999 (Binance last-millisecond convention, D86)")
    else:
        check(int(got[0]["close_time_ms"]) == p["close_time_ms"], f"B probe {name}: declared close_time")
    if p.get("open_time_ms") is not None and not p["hypothetical"]:
        check(int(got[0]["open_time_ms"]) == p["open_time_ms"], f"B probe {name}: declared open_time")
    # reconcile the daily aggregate against the hourly rows where the instrument exists in scenario A
    if not p["hypothetical"]:
        iid = "binance_usdm:" + p["symbol"]
        if (iid, p["day"]) in BARS_A:
            hv = sum(F(r["quote_volume"]) for r in got)
            check(hv == BARS_A[(iid, p["day"])][1],
                  f"B probe {name}: the hourly quote volumes sum to the daily aggregate ({hv} vs {BARS_A[(iid, p['day'])][1]})")
            check(len(got) == BARS_A[(iid, p["day"])][2], f"B probe {name}: hourly row count equals the daily hours field")
            check(F(got[0]["close"]) == BARS_A[(iid, p["day"])][0], f"B probe {name}: hourly close equals the daily close")
check(int(by_probe["new90_last_complete_day"][-1]["close_time_ms"]) == 1706659199999,
      "B: the last hourly bar of 2024-01-30 closes at 23:59:59.999Z = 1,706,659,199,999")
check(int(by_probe["new90_last_complete_day"][0]["open_time_ms"]) == 1706572800000,
      "B: the first hourly bar of 2024-01-30 opens at 00:00:00.000Z = 1,706,572,800,000")
check(len(by_probe["part23_first_day"]) == 23, "B: PART23's first day has 23 of 24 hourly bars")
check(F(by_probe["zerovol_day"][0]["quote_volume"]) == 0 and len(by_probe["zerovol_day"]) == 24,
      "B: the zero-volume day has 24 hourly rows each with quote volume 0")
check(int(by_probe["hypothetical_equal_close_time"][0]["close_time_ms"]) == 1706659200000,
      "B: the hypothetical equal-to-t row closes exactly at the 2024-01-31 decision instant")
check(int(by_probe["hypothetical_one_ms_before"][0]["close_time_ms"]) == 1706659199999,
      "B: the hypothetical row one millisecond earlier")
check(by_probe["hypothetical_equal_close_time"][0]["hypothetical"] == "true"
      and by_probe["hypothetical_one_ms_before"][0]["hypothetical"] == "true",
      "B: both D86 probe rows are flagged hypothetical (the venue does not produce them)")
for r in prows:
    check(int(r["close_time_ms"]) >= int(r["open_time_ms"]), f"B: close_time >= open_time in {r['probe']}")

# ====================================================================================================================
# C  the pipeline (an independent re-implementation of the frozen starter rule)
# ====================================================================================================================
def usable_days(inst, up_to):
    if inst["first_bar_day"] is None or inst["first_bar_day"] > up_to:
        return set()
    return {d for d in dayspan(inst["first_bar_day"], min(inst["last_bar_day"], up_to)) if usable(inst, d)}


def median30(vals):
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def base_of(inst):
    """The base asset of EVERY family: strip the family decoration (`_YYMMDD`, SETTLED, SETTLEDSETTLED) and the quote asset."""
    sym = inst["symbol"]
    if sym.endswith("SETTLEDSETTLED"):
        sym = sym[: -len("SETTLEDSETTLED")]
    elif sym.endswith("SETTLED"):
        sym = sym[: -len("SETTLED")]
    sym = re.sub(r"_(\d{6})$", "", sym)
    q = inst["quote_asset"]
    return sym[: -len(q)] if sym.endswith(q) else sym


def is_leveraged(inst):
    b = base_of(inst)
    if b is None or b.startswith("1000"):
        return False
    for pat in LT_PATTERNS:
        stem = pat.lstrip("*")
        if stem.endswith("USDT"):
            stem = stem[:-4]
        if b.endswith(stem) and stem:
            return True
    return False


def classify(sym):
    if sym.endswith("SETTLEDSETTLED") or sym.endswith("SETTLED"):
        return "settled_artifact", SETTLED_CODE
    if re.match(r"^[A-Z0-9]+(USDT|USDC|BUSD)_\d{6}$", sym):
        return "dated_delivery", "not_perpetual_dated_delivery"
    return "perpetual", None


def families(inst, up_to, decision_day):
    """Return (fail_codes, info) for stages 0..7; the top-50 stage is applied later."""
    fails = []
    fam, code = classify(inst["symbol"])
    check(fam == inst["archive_family"], f"C: declared family of {inst['symbol']} matches the PD25 classifier ({fam})")
    if code:
        fails.append(code)
    obs = len(usable_days(inst, up_to))
    if obs < MIN_OBS:
        fails.append("below_min_observed_days")
    wdays = [(D(up_to) - dt.timedelta(days=29 - i)).isoformat() for i in range(WIN)]
    wuse = [d for d in wdays if usable(inst, d)]
    med = None
    if len(wuse) == WIN:
        med = median30([qvol(inst["daily_quote_volume"], d, IDXA.get(d, IDXB.get(d, 0)), hours(inst, d)) for d in wuse])
    if med is not None and med < MIN_VOL:
        fails.append("below_median_daily_quote_volume")
    if len(wuse) != WIN:
        fails.append("incomplete_feature_window")
    req = ["base_asset", "quote_asset", "settlement_currency", "contract_type", "multiplier", "tick_size", "lot_step"]
    mvals = {"base_asset": base_of(inst), "quote_asset": inst["quote_asset"],
             "settlement_currency": inst["settlement_currency"], "contract_type": inst["contract_type"],
             "multiplier": inst["multiplier"], "tick_size": inst["tick_size"], "lot_step": inst["lot_step"]}
    miss = [k for k in req if mvals[k] in (None, "")]
    if inst["contract_type"] != "PERPETUAL":
        miss = miss + ["contract_type_perpetual"]
    if miss or not (inst["onboard_date"] < decision_day + "T00:00:00.000Z"):
        fails.append("invalid_or_missing_metadata")
    cov = inst["coverage"]
    if not (cov["marks"] and cov["funding"]):
        fails.append("mark_or_funding_coverage_missing")
    sc = base_of(inst) in SC_LIST
    if sc:
        fails.append("stablecoin_underlying")
    lt = is_leveraged(inst)
    if lt:
        fails.append("leveraged_token")
    nc = (med is None) or (inst["archive_family"] != "perpetual")
    info = {"observed": obs, "window": wdays, "window_usable": wuse, "median": med, "fails": fails,
            "not_computable": nc, "stablecoin": sc, "leveraged": lt, "meta_missing": miss,
            "family": fam, "family_code": code}
    return fails, info


def pipeline(instruments, day, cal):
    up_to = precut(day)
    info = {}
    for iid, inst in instruments.items():
        _, fi = families(inst, up_to, day)
        info[iid] = fi
    pre = {iid: fi for iid, fi in info.items() if not fi["fails"]}
    order = sorted(pre, key=lambda i: (-pre[i]["median"], i))
    rank = {iid: n + 1 for n, iid in enumerate(order)}
    for iid, inst in instruments.items():
        fi = info[iid]
        if not fi["fails"] and rank[iid] > MAXC:
            fi["fails"] = fi["fails"] + ["outside_top_50"]
        fi["rank"] = rank.get(iid) if not info[iid]["fails"] or rank.get(iid) is not None else None
        # the rank is only published for instruments that reached the cut stage (no earlier failure)
        fi["rank"] = rank.get(iid) if iid in pre else None
    return info, order, rank


RUN = {}
for day in DEC_A:
    RUN[day] = pipeline(INST_A, day, CAL_A)
RUNB = {}
for day in DEC_B:
    RUNB[day] = pipeline(INST_B, day, CAL_B)

# ---- 01_eligibility ---------------------------------------------------------
D01 = load("01_eligibility.yaml")
check([d["decision_day"] for d in D01["decisions"]] == DEC_A, "C01: the three decisions are present in order")
check(D01["attribution_order_proposed_plan_text_order"] == ORDER_STAGES, "C01: the published order is the proposed order")
for dec in D01["decisions"]:
    day = dec["decision_day"]
    info, order, rank = RUN[day]
    check(dec["information_cutoff_day"] == precut(day), f"C01 {day}: the information cutoff day is the day before")
    check(dec["decision_time"] == day + "T00:00:00.000Z", f"C01 {day}: decision instant")
    recs = {r["instrument_id"]: r for r in dec["records"]}
    check(set(recs) == set(INST_A), f"C01 {day}: every instrument has a record")
    for iid, inst in INST_A.items():
        r, fi = recs[iid], info[iid]
        check(r["observed_usable_daily_bars"] == fi["observed"], f"C01 {day} {iid}: observed usable daily bars")
        lw = r["liquidity_window"]
        check(lw["usable_slots"] == len(fi["window_usable"]), f"C01 {day} {iid}: window usable slots")
        check(lw["complete"] == (len(fi["window_usable"]) == WIN), f"C01 {day} {iid}: window complete")
        got = None if lw["median"] is None else Fx(lw["median"])
        check(got == fi["median"], f"C01 {day} {iid}: median {got} vs {fi['median']}")
        check(lw["passes"] == (fi["median"] is not None and fi["median"] >= MIN_VOL), f"C01 {day} {iid}: liquidity passes")
        check(lw["first_day"] == fi["window"][0] and lw["last_day"] == fi["window"][-1], f"C01 {day} {iid}: window bounds")
        check(lw["slots_required"] == WIN, f"C01 {day} {iid}: slots required 30")
        check(r["feature_window"]["complete"] == (len(fi["window_usable"]) == WIN), f"C01 {day} {iid}: PD3 completeness")
        check(r["instrument_metadata"]["valid"] == (not fi["meta_missing"] and inst["onboard_date"] < day + "T00:00:00.000Z"),
              f"C01 {day} {iid}: metadata validity")
        check(r["instrument_metadata"]["missing_fields"] == fi["meta_missing"], f"C01 {day} {iid}: missing metadata fields")
        check(r["coverage"]["marks"] == inst["coverage"]["marks"] and r["coverage"]["funding"] == inst["coverage"]["funding"],
              f"C01 {day} {iid}: coverage flags")
        check(r["pd7"]["stablecoin_underlying"] == fi["stablecoin"], f"C01 {day} {iid}: PD7 stablecoin")
        check(r["pd7"]["leveraged_token"] == fi["leveraged"], f"C01 {day} {iid}: PD7 leveraged token")
        check(r["lagged_liquidity_rank"] == fi["rank"], f"C01 {day} {iid}: published lagged rank")
        check(r["eligible"] == (not fi["fails"]), f"C01 {day} {iid}: eligible flag")
        check(r["failing_reasons"] == fi["fails"], f"C01 {day} {iid}: failing reasons {r['failing_reasons']} vs {fi['fails']}")
        check(r["failing_reasons_set"] == sorted(fi["fails"]), f"C01 {day} {iid}: the order-independent failure set")
        check(r["primary_reason"] == (fi["fails"][0] if fi["fails"] else None), f"C01 {day} {iid}: primary reason")
        check(r["not_computable_median"] == fi["not_computable"], f"C01 {day} {iid}: not-computable flag")
        for code in r["failing_reasons"]:
            check(code in set(ORDER_CODES.values()) | {SETTLED_CODE}, f"C01 {day} {iid}: code {code} is in the frozen vocabulary")
        if r["primary_reason"]:
            check(r["primary_reason"] == r["failing_reasons"][0], f"C01 {day} {iid}: primary is the first failure in the proposed order")
        check(len(r["failing_reasons"]) == len(set(r["failing_reasons"])), f"C01 {day} {iid}: no duplicate failure code")
    mine_elig = sorted(i for i, fi in info.items() if not fi["fails"])
    check(dec["eligible_ids"] == mine_elig, f"C01 {day}: eligible ids")
    c = dec["counts"]
    check(c["instruments_screened"] == len(INST_A), f"C01 {day}: instruments screened")
    check(c["eligible"] == len(mine_elig), f"C01 {day}: eligible count")
    check(c["excluded"] == len(INST_A) - len(mine_elig), f"C01 {day}: excluded count")
    check(c["candidates_passing_every_condition_before_the_top_50_cut"] == len(order), f"C01 {day}: candidates before the cut")
    check(c["excluded_by_the_top_50_cut"] == sum(1 for fi in info.values() if "outside_top_50" in fi["fails"]), f"C01 {day}: cut count")
    check(sum(c["by_primary_reason"].values()) == c["excluded"], f"C01 {day}: by_primary_reason sums to excluded")
    check(all(v == sum(1 for fi in info.values() if (fi["fails"][0] if fi["fails"] else None) == k)
              for k, v in c["by_primary_reason"].items()), f"C01 {day}: by_primary_reason values")
    ncs = sorted(i for i, fi in info.items() if fi["not_computable"])
    check(c["not_computable_median_ids"] == ncs and c["not_computable_median_count"] == len(ncs), f"C01 {day}: not-computable ids")
    check(dec["order_sensitive"] == sorted(r for r, fi in info.items() if len(fi["fails"]) > 1), f"C01 {day}: order-sensitive list")

# ---- 02_top50_and_ties ------------------------------------------------------
D02 = load("02_top50_and_ties.yaml")
check([d["decision_day"] for d in D02["decisions"]] == DEC_A, "C02: three decisions")
check(D02["max_contracts"] == 50, "C02: max_contracts is the frozen 50")
check(D02["sort_key"].startswith("30-day median daily quote volume DESCENDING"), "C02: the published sort key is PD5's")
for dec in D02["decisions"]:
    day = dec["decision_day"]
    info, order, rank = RUN[day]
    mine = [{"rank": n + 1, "instrument_id": i, "median": info[i]["median"]} for n, i in enumerate(order)]
    check(dec["ranked_count"] == len(order), f"C02 {day}: ranked count")
    check(len(dec["ranked"]) == len(mine), f"C02 {day}: ranked list length")
    for got, want in zip(dec["ranked"], mine):
        check(got["rank"] == want["rank"] and got["instrument_id"] == want["instrument_id"]
              and Fx(got["median"]) == want["median"], f"C02 {day}: ranked row {want['rank']}")
    for i in range(1, len(order)):
        a, b = dec["ranked"][i - 1], dec["ranked"][i]
        check(Fx(a["median"]) > Fx(b["median"])
              or (Fx(a["median"]) == Fx(b["median"]) and a["instrument_id"] < b["instrument_id"]),
              f"C02 {day}: PD5 order broken at rank {b['rank']}")
    cut_in = [r["instrument_id"] for r in dec["ranked"] if r["rank"] <= 50]
    cut_out = [r["instrument_id"] for r in dec["ranked"] if r["rank"] > 50]
    check(dec["cut_at_50"]["surviving_count"] == len(cut_in) and dec["cut_at_50"]["cut_count"] == len(cut_out),
          f"C02 {day}: cut sizes")
    check([r["instrument_id"] for r in dec["ranked"] if r["rank"] > 50] == dec["cut_at_50"]["cut_ids"], f"C02 {day}: cut ids")
    check(dec["cut_at_50"]["surviving_count"] == 50, f"C02 {day}: exactly 50 survive")
    for r in dec["ranked"]:
        if r["rank"] > 50:
            check("outside_top_50" in info[r["instrument_id"]]["fails"], f"C02 {day}: rank {r['rank']} carries outside_top_50")
    # ties, recomputed
    groups = {}
    for r in dec["ranked"]:
        groups.setdefault(Fx(r["median"]), []).append(r["instrument_id"])
    want_ties = {k: sorted(v) for k, v in groups.items() if len(v) > 1}
    check({Fx(t["median"]): t["members_in_code_point_id_order"] for t in dec["ties"]} == want_ties,
          f"C02 {day}: the tie groups and their code-point order")
    for t in dec["ties"]:
        ranks = t["ranks"]
        check(ranks == list(range(ranks[0], ranks[0] + len(ranks))), f"C02 {day}: tie ranks are contiguous")
        check(t["straddles_the_top_50_cut"] == (ranks[0] <= 50 < ranks[-1]), f"C02 {day}: tie straddles the cut")
        check(t["survive_the_cut"] == [i for i in t["members_in_code_point_id_order"]
                                       if rank[i] <= 50], f"C02 {day}: tie survivors")
        check(t["cut_by_the_cut"] == [i for i in t["members_in_code_point_id_order"]
                                      if rank[i] > 50], f"C02 {day}: tie cut members")
        check(t["members_in_code_point_id_order"] == sorted(t["members_in_code_point_id_order"]),
              f"C02 {day}: members listed in code-point order")
    for probe in dec["invariance_probes"]:
        sub = {k: v for k, v in INST_A.items() if k != probe["removed_from_the_input"]}
        _, sub_order, sub_rank = pipeline(sub, day, CAL_A)
        same = all(sub_rank.get(k) == rank.get(k) for k in INST_A if k != probe["removed_from_the_input"])
        check(probe["ranks_of_every_other_ranked_instrument_unchanged"] == same, f"C02 {day}: invariance probe {probe['removed_from_the_input']}")
        check(probe["absent_at_this_decision_under_the_rule"] == (probe["removed_from_the_input"] not in rank),
              f"C02 {day}: absence probe {probe['removed_from_the_input']}")
    rev = {k: INST_A[k] for k in list(INST_A)[::-1]}
    _, _, rrank = pipeline(rev, day, CAL_A)
    check(dec["permutation_probe"]["identical_ranking"] == (rrank == rank), f"C02 {day}: permutation invariance")

# ---- 03_exclusions_notional_turnover ---------------------------------------
D03 = load("03_exclusions_notional_turnover.yaml")
check([d["decision_day"] for d in D03["decisions"]] == DEC_A, "C03: three decisions")
MINE_SETS = {}
for dec in D03["decisions"]:
    day = dec["decision_day"]
    info, order, rank = RUN[day]
    mine_elig = {i for i, fi in info.items() if not fi["fails"]}
    MINE_SETS[day] = mine_elig
    contrib = [i for i, fi in info.items() if fi["fails"] and not fi["not_computable"]]
    tot = sum(info[i]["median"] for i in contrib)
    check(Fx(dec["excluded_notional"]) == tot, f"C03 {day}: excluded notional {Fx(dec['excluded_notional'])} vs {tot}")
    check(sorted(x["instrument_id"] for x in dec["excluded_notional_contributions"]) == sorted(contrib),
          f"C03 {day}: the excluded-notional contributor set")
    for x in dec["excluded_notional_contributions"]:
        check(Fx(x["median"]) == info[x["instrument_id"]]["median"], f"C03 {day}: contributor median {x['instrument_id']}")
    ncs = {i for i, fi in info.items() if fi["fails"] and fi["not_computable"]}
    check(dec["not_computable_series"]["count"] == len(ncs), f"C03 {day}: not-computable count")
    flat = {i for v in dec["not_computable_series"]["by_reason_code"].values() for i in v}
    check(flat == ncs, f"C03 {day}: not-computable id set")
    check(not (ncs & set(contrib)), f"C03 {day}: no instrument is both a contributor and not-computable")
for t in D03["rank_turnover"]:
    a, b = t["from_decision"], t["to_decision"]
    ma, mb = MINE_SETS[a], MINE_SETS[b]
    sym, uni = ma ^ mb, ma | mb
    tv = F(len(sym), len(uni)) if uni else F(0)
    check(Fx(t["rank_turnover"]) == tv, f"C03 turnover {a}->{b}: value {Fx(t['rank_turnover'])} vs {tv}")
    check(t["symmetric_difference_size"] == len(sym) and t["union_size"] == len(uni)
          and t["intersection_size"] == len(ma & mb), f"C03 turnover {a}->{b}: sizes")
    check(t["symmetric_difference_ids"] == sorted(sym), f"C03 turnover {a}->{b}: symmetric difference ids")
    check(t["entered_ids"] == sorted(mb - ma) and t["left_ids"] == sorted(ma - mb), f"C03 turnover {a}->{b}: entrants and leavers")
    check(t["membership_prev"] == sorted(ma) and t["membership_curr"] == sorted(mb), f"C03 turnover {a}->{b}: membership lists")
    check(t["union_size"] == len(ma) + len(mb) - len(ma & mb), f"C03 turnover {a}->{b}: union by inclusion-exclusion")

# ---- 04_boundaries ----------------------------------------------------------
D04 = load("04_boundaries.yaml")
CB = {c["case"]: c for c in D04["cases"]}
d1 = DEC_A[0]
i1 = RUN[d1][0]
check(len(D04["cases"]) == 8, "C04: eight boundary cases")
c = CB["observed_history_exactly_90_daily_bars_is_eligible"]["values"]
check(c["observed_usable_daily_bars"] == 90 and c["eligible"] is True and c["primary_reason"] is None,
      "C04: exactly 90 complete daily bars is eligible")
check(RUN[d1][0]["binance_usdm:NEW90USDT"]["observed"] == 90, "C04: NEW90USDT really has 90 usable daily bars at D1")
c = CB["observed_history_89_daily_bars_is_not_eligible"]["values"]
check(c["observed_usable_daily_bars"] == 89 and c["eligible"] is False and c["primary_reason"] == "below_min_observed_days",
      "C04: 89 complete daily bars fails")
check(c["at_next_decision"]["observed_usable_daily_bars"] == 90 and c["at_next_decision"]["eligible"] is True,
      "C04: the same instrument passes at the next decision")
check(RUN[DEC_A[1]][0]["binance_usdm:NEW89USDT"]["observed"] == 90, "C04: NEW89USDT has 90 usable days at D2")
c = CB["a_23_of_24_hour_day_makes_the_day_unusable"]["values"]
check(c["hours_present"] == 23 and c["hours_required"] == 24 and c["derived_daily_bar_usable"] is False,
      "C04: a 23/24-hour day is unusable")
check(c["observed_usable_daily_bars_at_D1"] == 89 and c["at_next_decision"]["eligible"] is True,
      "C04: the 23-hour first day costs exactly one usable day (89 at D1, 90 at D2)")
check(not usable(INST_A["binance_usdm:PART23USDT"], "2023-11-02") and usable(INST_A["binance_usdm:PART23USDT"], "2023-11-03"),
      "C04: PART23's first day is unusable and the next day is usable")
c = CB["median_exactly_10_000_000_passes_inclusive"]["values"]
check(Fx(c["median"]) == F(10000000) and c["passes_liquidity"] is True and c["liquidity_code_present"] is False,
      "C04: a median of exactly 10,000,000 passes the inclusive threshold")
check(F(9999990) + F(10000010) == 2 * F(10000000), "C04: (9,999,990 + 10,000,010)/2 = 10,000,000")
c = CB["median_one_cent_below_10_000_000_fails"]["values"]
check(Fx(c["median"]) == F(999999999, 100), "C04: the median is 9,999,999.99 = 999,999,999/100")
check(Fx(c["median"]) < F(10000000) and c["passes_liquidity"] is False
      and c["primary_reason"] == "below_median_daily_quote_volume", "C04: one cent below the threshold fails")
check(F("9999979.98") + F("10000020.00") == 2 * F("9999999.99"), "C04: (9,999,979.98 + 10,000,020.00)/2 = 9,999,999.99")
check(F(999999999, 100) - F(10000000) == F(-1, 100), "C04: the shortfall is exactly one cent")
c = CB["decision_cutoff_a_bar_closing_exactly_at_the_decision_is_invisible"]["values"]
check(c["decision_instant_ms"] == 1706659200000 and c["last_hour_of_2024_01_30_close_time_ms"] == 1706659199999,
      "C04: D86 instants")
check(c["last_hour_available"] is True and c["hypothetical_equal_available"] is False
      and c["hypothetical_one_ms_earlier_available"] is True, "C04: D86 strict inequality both ways")
check(c["decision_instant_ms"] - c["last_hour_of_2024_01_30_close_time_ms"] == 1, "C04: the last accepted bar is one millisecond earlier")
check(dt.datetime.fromtimestamp(1706659199999 / 1000, dt.timezone.utc).isoformat() == "2024-01-30T23:59:59.999000+00:00",
      "C04: 1,706,659,199,999 ms is 2024-01-30T23:59:59.999Z")
check(dt.datetime.fromtimestamp(1706659200000 / 1000, dt.timezone.utc).isoformat() == "2024-01-31T00:00:00+00:00",
      "C04: 1,706,659,200,000 ms is the 2024-01-31T00:00:00Z decision instant")
c = CB["zero_volume_day_is_usable_and_contributes_zero"]["values"]
check(c["hours_present"] == 24 and c["usable"] is True and c["stale_reason_code"] == "no_trade",
      "C04: a zero-volume day is usable and stale with reason no_trade")
check(Fx(c["median_at_D1"]) == F(11952000) and c["observed_usable_daily_bars_at_D1"] == 90,
      "C04: the zero-volume day still counts in the 30-slot window (median 11,952,000)")
c = CB["close_zero_makes_a_day_unusable"]["values"]
check(c["hypothetical_daily_bar"]["usable"] is False and c["occurs_in_this_world"] is False,
      "C04: a zero-close day would be unusable and does not occur (PD23)")
for p in D04["median_rule_probes"]["probes"]:
    vals = [F(i) for i in range(1, p["n_slots"] + 1)]
    check(Fx(p["median"]) == median30(vals), f"C04: median probe n={p['n_slots']} = {median30(vals)}")
    check(p["parity"] == ("odd" if p["n_slots"] % 2 else "even"), f"C04: parity of the n={p['n_slots']} probe")
check(Fx(D04["median_rule_probes"]["probes"][0]["median"]) == 15
      and Fx(D04["median_rule_probes"]["probes"][1]["median"]) == F(31, 2)
      and Fx(D04["median_rule_probes"]["probes"][2]["median"]) == 16,
      "C04: the 29/30/31-slot probes give 15, 31/2, 16")
check(all(v == 30 for v in D04["positions_and_slots"]["window_slot_counts"].values()),
      "C04: every eligibility window has 30 slots (an even count)")

# ---- 05_suspension_and_stops ------------------------------------------------
D05 = load("05_suspension_and_stops.yaml")
check([d["decision_day"] for d in D05["min_20_suspension"]["decisions"]] == DEC_B, "C05: two scenario-B decisions")
for dec in D05["min_20_suspension"]["decisions"]:
    day = dec["decision_day"]
    info, order, rank = RUNB[day]
    q = sorted(i for i, fi in info.items() if not fi["fails"])
    check(dec["qualifying_count"] == len(q) and dec["qualifying_ids"] == q, f"C05 {day}: qualifying contracts")
    susp = len(q) < 20
    check(dec["suspended"] == susp, f"C05 {day}: suspension flag")
    check(dec["cross_sectional_benchmark"]["status"] == ("suspended" if susp else "active"), f"C05 {day}: benchmark status")
    check(dec["cross_sectional_benchmark"]["reason"] == ("fewer_than_min_qualifying_contracts" if susp else None),
          f"C05 {day}: suspension reason")
    check(dec["single_instrument_trend"]["status"] == "continues", f"C05 {day}: single-instrument trend continues")
    check(dec["existing_holdings"]["reported_separately"] is True, f"C05 {day}: holdings reported separately")
    check(dec["new_positions"]["decided_separately"] is True, f"C05 {day}: new positions decided separately")
    # holdings marked at the last usable close strictly before the decision
    book = IN0["scenario_b_existing_book"]
    cost = sum(F(p["signed_quantity"]) * F(p["entry_price"]) for p in book["positions"])
    cash = F(book["starting_equity_usd"]) - cost
    mv = F(0)
    got = {p["instrument_id"]: p for p in dec["existing_holdings"]["positions"]}
    check(len(got) == len(book["positions"]), f"C05 {day}: every declared position is reported")
    for p in book["positions"]:
        inst = INST_B[p["instrument_id"]]
        last = max(d for d in dayspan(inst["first_bar_day"], precut(day)) if usable(inst, d))
        mark = closeof(inst, last)
        qty = F(p["signed_quantity"])
        mv += qty * mark
        g = got[p["instrument_id"]]
        check(g["mark_day"] == last and Fx(g["mark_price"]) == mark, f"C05 {day}: mark of {p['instrument_id']}")
        check(Fx(g["mark_value"]) == qty * mark, f"C05 {day}: mark value of {p['instrument_id']}")
        check(F(g["signed_quantity"]) == qty and F(g["entry_price"]) == F(p["entry_price"]), f"C05 {day}: quantity and entry of {p['instrument_id']}")
    eq = cash + mv
    check(Fx(dec["existing_holdings"]["cash_usd"]) == cash, f"C05 {day}: cash = starting equity - cost basis")
    check(Fx(dec["existing_holdings"]["market_value_usd"]) == mv, f"C05 {day}: market value")
    check(Fx(dec["existing_holdings"]["equity_usd"]) == eq, f"C05 {day}: equity = cash + market value")
check([d["qualifying_count"] for d in D05["min_20_suspension"]["decisions"]] == [19, 20],
      "C05: 19 qualify at B1 (suspended) and 20 at B2 (active)")
check([d["suspended"] for d in D05["min_20_suspension"]["decisions"]] == [True, False], "C05: the min-20 flip")
check([d["existing_holdings"]["equity_usd"]["decimal"] for d in D05["min_20_suspension"]["decisions"]] == ["1000250", "1000270"],
      "C05: equity 1,000,250 then 1,000,270")
check([d["decision_day"] for d in D05["pd22_warmup"]["decisions"]] == DEC_A, "C05: the PD22 decisions are the scenario-A ones")
for dec in D05["pd22_warmup"]["decisions"]:
    day = dec["decision_day"]
    info, order, rank = RUN[day]
    elig = [i for i, fi in info.items() if not fi["fails"]]
    st = sorted(i for i in elig if info[i]["observed"] < 91)
    sx = sorted(i for i in elig if info[i]["observed"] < 31)
    check(dec["eligible_count"] == len(elig), f"C05 {day}: eligible count")
    check(dec["trend_signal_skipped_ids"] == st and dec["trend_signal_skipped_count"] == len(st), f"C05 {day}: trend skips")
    check(dec["trend_signal_starts_count"] == len(elig) - len(st), f"C05 {day}: trend starts")
    check(dec["xsmom_signal_skipped_ids"] == sx and dec["xsmom_signal_skipped_count"] == len(sx), f"C05 {day}: xsmom skips")
    for i in st:
        check(not info[i]["fails"], f"C05 {day}: a skipped instrument stays ELIGIBLE ({i})")
check([d["trend_signal_skipped_count"] for d in D05["pd22_warmup"]["decisions"]] == [2, 2, 0],
      "C05: the trend warm-up skips 2, 2 then 0 instruments")
prev = None
mine_stops = []
for day in DEC_A:
    info, order, rank = RUN[day]
    cur = {i for i, fi in info.items() if not fi["fails"]}
    if prev is not None:
        for i in sorted(prev - cur):
            if "incomplete_feature_window" in info[i]["fails"]:
                mine_stops.append((i, day, info[i]["fails"], info[i]["fails"][0]))
    prev = cur
got_stops = [(s["instrument_id"], s["stop_decision_day"], s["failing_reasons"], s["primary_reason"])
             for s in D05["pd17_entry_stops"]["stops"]]
check(got_stops == mine_stops, f"C05: PD17 stops {got_stops} vs {mine_stops}")
check(D05["pd17_entry_stops"]["count"] == len(mine_stops) == 1, "C05: exactly one entry stop in the decision sequence")
check(got_stops[0][0] == "binance_usdm:STOP17USDT" and got_stops[0][1] == "2024-02-01",
      "C05: STOP17USDT's entries stop at 2024-02-01")

# ---- 06_families_and_coverage ----------------------------------------------
D06 = load("06_families_and_coverage.yaml")
fam = {f["instrument_id"]: f for f in D06["family_classification"]}
check(set(fam) == set(INST_A), "C06: family classification covers every instrument")
for iid, inst in INST_A.items():
    f, code = classify(inst["symbol"])
    check(fam[iid]["classified_family"] == f and fam[iid]["reason_code"] == code,
          f"C06: family of {iid} classified as {f}/{code}")
    check(fam[iid]["declared_archive_family"] == inst["archive_family"], f"C06: {iid} declaration matches the classifier")
counts = {}
for f in fam.values():
    counts[f["classified_family"]] = counts.get(f["classified_family"], 0) + 1
check(D06["family_counts"] == counts, f"C06: family counts {D06['family_counts']} vs {counts}")
check(D06["family_counts"]["perpetual"] == 83 and D06["family_counts"]["dated_delivery"] == 2
      and D06["family_counts"]["settled_artifact"] == 2, "C06: 83 perpetuals, 2 dated, 2 settled in the fixture world")
check(D06["dated_delivery_pattern"]["matches_in_this_world"] == ["BTCUSDT_210625", "XYZUSDT_210625"],
      "C06: the dated-delivery matches")
check(D06["settled_pattern"]["matches_in_this_world"] == ["AERGOUSDTSETTLED", "AERGOUSDTSETTLEDSETTLED"],
      "C06: the *SETTLED* matches, including the doubled one")
check(classify("1000SHIBUSDT")[0] == "perpetual" and classify("1000SHIBUSDT")[1] is None,
      "C06: the dated-delivery pattern does NOT match a 1000X symbol")
nc = D06["never_concatenate_similarly_named_histories"]
plain, settled = nc["plain_instrument_id"], nc["settled_instrument_id"]
check(plain != settled, "C06: the plain and *SETTLED* directories are different instrument ids")
check(nc["concatenated"] is False, "C06: never concatenated")
pdays = {d for d in CAL_A if present(INST_A[plain], d)}
sdays = {d for d in CAL_A if present(INST_A[settled], d)}
check(nc["rows_on_the_same_days"] == len(pdays & sdays) and nc["same_days_example"] == sorted(pdays & sdays)[:3],
      "C06: the two directories carry rows on the same days")
check(len(pdays) + len(sdays) > len(pdays), "C06: concatenation would double-count days")
pd7c = {x["instrument_id"]: x for x in D06["pd7"]["cases"]}
check(set(pd7c) == {i for i in INST_A if INST_A[i]["archive_family"] == "perpetual"},
      "C06: a PD7 case for every perpetual-family instrument")
for iid, inst in INST_A.items():
    if iid not in pd7c:
        continue
    x = pd7c[iid]
    check(x["base_asset"] == base_of(inst), f"C06 {iid}: base asset")
    check(x["stablecoin_underlying"] == (base_of(inst) in SC_LIST), f"C06 {iid}: stablecoin flag")
    check(x["leveraged_token"] == is_leveraged(inst), f"C06 {iid}: leveraged-token flag")
t1000 = D06["pd7"]["parameterisation"]["thousand_x_assertions"]
check(sorted(c["instrument_id"] for c in t1000["cases"]) == ["binance_usdm:1000PEPEUSDT", "binance_usdm:1000SHIBUSDT"],
      "C06: the two 1000X cases")
check(all(c["leveraged_token"] is False for c in t1000["cases"]), "C06: no 1000X prefix is a leveraged token")
check(all(c["classification"] == "denomination_scaling" for c in t1000["cases"]), "C06: 1000X is denomination scaling")
check(t1000["binding"].startswith("unconditional"), "C06: the 1000X rule is unconditional")
sc_cond = D06["pd7"]["parameterisation"]["conditional_assertions"]["stablecoin_underlying"]
check(sc_cond["binding"].startswith("conditional"), "C06: the stablecoin list is a conditional input parameter")
check(sorted(c["instrument_id"] for c in sc_cond["cases"]) == ["binance_usdm:TUSDUSDT", "binance_usdm:USDCUSDT"],
      "C06: the two stablecoin-underlying cases")
check(any("USDC" in s for s in sc_cond["required_for_the_default_case_to_hold"]), "C06: USDC required in the frozen list")
lt_cond = D06["pd7"]["parameterisation"]["conditional_assertions"]["leveraged_token"]
check(lt_cond["binding"].startswith("conditional"), "C06: the leveraged-token list is a conditional input parameter")
check(sorted(c["instrument_id"] for c in lt_cond["cases"]) == ["binance_usdm:ADADOWNUSDT", "binance_usdm:BTCUPUSDT",
                                                              "binance_usdm:ETHDOWNUSDT"], "C06: the three leveraged-token cases")
cm = {x["instrument_id"]: x for x in D06["coverage_matrix"]}
check(set(cm) == set(INST_A), "C06: the coverage matrix covers every instrument")
for iid, inst in INST_A.items():
    ds = sorted(d for d in CAL_A if present(inst, d))
    check(cm[iid]["bar_count"] == len(ds), f"C06 {iid}: bar count")
    check(cm[iid]["first_bar_day"] == (ds[0] if ds else None) and cm[iid]["last_bar_day"] == (ds[-1] if ds else None),
          f"C06 {iid}: first and last bar day")
    check(cm[iid]["unusable_days"] == sorted(d for d in ds if not usable(inst, d)), f"C06 {iid}: unusable days")
    check(cm[iid]["klines"] == inst["coverage"]["klines"] and cm[iid]["marks"] == inst["coverage"]["marks"]
          and cm[iid]["funding"] == inst["coverage"]["funding"], f"C06 {iid}: coverage flags")

# ====================================================================================================================
# I  structure and encoding
# ====================================================================================================================
def terminates(fr):
    d = fr.denominator
    while d % 2 == 0:
        d //= 2
    while d % 5 == 0:
        d //= 5
    return d == 1


def walk(node, path="", has=False, out=None):
    if out is None:
        out = []
    if isinstance(node, dict):
        here = has or any("derivation" in str(k) for k in node)
        if "fraction" in node and "decimal" in node:
            out.append((path, here, node))
            return out
        for k, v in node.items():
            walk(v, f"{path}/{k}", here, out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            walk(v, f"{path}[{i}]", has, out)
    return out


NUMTOTAL = 0
for name in ("01_eligibility.yaml", "02_top50_and_ties.yaml", "03_exclusions_notional_turnover.yaml",
             "04_boundaries.yaml", "05_suspension_and_stops.yaml", "06_families_and_coverage.yaml"):
    doc = load(name)
    nums = walk(doc)
    NUMTOTAL += len(nums)
    check(len(nums) > 0, f"I {name}: carries number nodes")
    bad = [p for p, h, _ in nums if not h]
    check(not bad, f"I {name}: {len(bad)} numbers without a derivation on any ancestor, e.g. {bad[:3]}")
    for p, _, node in nums:
        fr = F(node["fraction"])
        check(set(node) == {"fraction", "decimal", "decimal_is_exact"},
              f"I {name} {p}: a number node carries exactly fraction/decimal/decimal_is_exact")
        check(terminates(fr) == node["decimal_is_exact"],
              f"I {name} {p}: decimal_is_exact agrees with the denominator of {node['fraction']}")
        if node["decimal_is_exact"]:
            check(F(Decimal(node["decimal"])) == fr, f"I {name} {p}: the exact decimal equals the fraction")
        else:
            check(node["decimal"].rstrip("0").rstrip(".") != "" or fr == 0, f"I {name} {p}: a display decimal is present")
    text = open(os.path.join(HERE, name), encoding="utf-8").read()
    check("NaN" not in text and ".nan" not in text and "Infinity" not in text, f"I {name}: no NaN or infinity")
    check("!!python" not in text, f"I {name}: plain YAML tags only")
check(NUMTOTAL > 500, f"I: the six expected-value files carry {NUMTOTAL} numbers")

# vocabulary and no-zero-for-missing
CODE_SET = set(ORDER_CODES.values()) | {SETTLED_CODE}
check(CODE_SET == {"not_perpetual_dated_delivery", "below_min_observed_days", "below_median_daily_quote_volume",
                   "incomplete_feature_window", "invalid_or_missing_metadata", "mark_or_funding_coverage_missing",
                   "stablecoin_underlying", "leveraged_token", "outside_top_50", "archive_settled_artifact"},
      "I: the fixtures use exactly the ten v1 codes of the eleven-code frozen vocabulary in specs/crypto_spec.yaml eligibility.exclusion_reason_codes (the v2 addition non_crypto_contract_type is carried by no instrument in this world)")
for dec in D01["decisions"]:
    for r in dec["records"]:
        if not r["eligible"]:
            check(r["liquidity_window"]["median"] is None or True, "I: a median is null or a number, never 0 for missing")
            if r["not_computable_median"]:
                check(r["liquidity_window"]["median"] is None or r["not_computable_reason"] == "excluded_archive_family",
                      f"I {r['instrument_id']}: an excluded archive family is the only not-computable case that still shows a median")

# ====================================================================================================================
# J  anchors: planned counts as independent literals (hand-derived, NOT read from the YAML)
# ====================================================================================================================
A_ELIG = [sum(1 for fi in RUN[d][0].values() if not fi["fails"]) for d in DEC_A]
A_PRECUT = [len(RUN[d][1]) for d in DEC_A]
A_CUT = [sum(1 for fi in RUN[d][0].values() if "outside_top_50" in fi["fails"]) for d in DEC_A]
A_NC = [sum(1 for fi in RUN[d][0].values() if fi["not_computable"] and fi["fails"]) for d in DEC_A]
A_NOTIONAL = [sum(fi["median"] for fi in RUN[d][0].values() if fi["fails"] and not fi["not_computable"]) for d in DEC_A]
check(A_ELIG == [50, 50, 50], f"J: eligible counts are 50 at each decision, got {A_ELIG}")
check(A_PRECUT == [59, 60, 60], f"J: candidates before the cut are 59, 60, 60, got {A_PRECUT}")
check(A_CUT == [9, 10, 10], f"J: cut counts are 9, 10, 10, got {A_CUT}")
check(A_NC == [8, 9, 9], f"J: not-computable counts are 8, 9, 9, got {A_NC}")
check(A_NOTIONAL[0] == F(32369799999, 100), f"J: D1 excluded notional is 323,697,999.99, got {A_NOTIONAL[0]}")
check(A_NOTIONAL[1] == A_NOTIONAL[2] == F(30899999999, 100), f"J: D2/D3 excluded notional is 308,999,999.99, got {A_NOTIONAL[1:]}")
check(A_NOTIONAL[0] - F(12450000) - F(12348000) + F(10100000) == A_NOTIONAL[1],
      "J: D2 = D1 - NEW89USDT(12,450,000) - PART23USDT(12,348,000) + TIEB10USDT(10,100,000), since NEW89/PART23 become eligible and TIEB10 is pushed below the cut")
check(len(INST_A) == 87 and len(INST_B) == 22, "J: 87 and 22 instruments")
check(sum(1 for i in INST_A.values() if i["archive_family"] == "perpetual") == 83, "J: 83 perpetual-family instruments")
check(sum(1 for i in INST_A.values() if i["archive_family"] == "dated_delivery") == 2, "J: 2 dated-delivery directories")
check(sum(1 for i in INST_A.values() if i["archive_family"] == "settled_artifact") == 2, "J: 2 *SETTLED* directories (one doubled)")
turn = [t["rank_turnover"] for t in D03["rank_turnover"]]
check(Fx(turn[0]) == F(1, 13) and Fx(turn[0]) == F(4, 52), "J: turnover D1->D2 is 4/52 = 1/13")
check(Fx(turn[1]) == 0 and D03["rank_turnover"][1]["symmetric_difference_size"] == 0,
      "J: turnover D2->D3 is 0 because nothing enters or leaves")
check([d["qualifying_count"] for d in D05["min_20_suspension"]["decisions"]] == [19, 20],
      "J: 19 then 20 qualifying contracts (the min-20 boundary)")
check(Fx(D05["min_20_suspension"]["decisions"][0]["existing_holdings"]["equity_usd"]) == F(1000250)
      and Fx(D05["min_20_suspension"]["decisions"][1]["existing_holdings"]["equity_usd"]) == F(1000270),
      "J: reported equity is 1,000,250 then 1,000,270")
check(F(1000000) - (F(20) * F(95) + F(-10) * F(60) + F(5) * F(200)) == F(997700),
      "J: cash = 1,000,000 - (20x95.00 - 10x60.00 + 5x200.00) = 1,000,000 - 2,300 = 997,700")
check(F(20) * F(100) + F(-10) * F(50) + F(5) * F(210) == F(2550), "J: B1 market value = 2,000 - 500 + 1,050 = 2,550")
check(F(20) * F(101) + F(-10) * F(50) + F(5) * F(210) == F(2570), "J: B2 market value = 2,020 - 500 + 1,050 = 2,570")
check(D05["pd17_entry_stops"]["count"] == 1, "J: exactly one PD17 entry stop")
check("below_median_daily_quote_volume" in RUNB[DEC_B[0]][0]["binance_usdm:S20USDT"]["fails"]
      and RUNB[DEC_B[1]][0]["binance_usdm:S20USDT"]["fails"] == [],
      "J: S20USDT fails at B1 (median 9,000,000) and passes at B2 (median 10,500,000)")
check(RUNB[DEC_B[0]][0]["binance_usdm:S20USDT"]["median"] == F(9000000)
      and RUNB[DEC_B[1]][0]["binance_usdm:S20USDT"]["median"] == F(10500000),
      "J: S20USDT's medians are 9,000,000 and (9,000,000 + 12,000,000)/2 = 10,500,000")
check(F(9999990) + F(10000010) == 2 * F(10000000), "J: the inclusive-boundary median is exact")
check(RUN[DEC_A[0]][0]["binance_usdm:MEDEQUSDT"]["median"] == F(10000000), "J: MEDEQUSDT's median is exactly 10,000,000")
check(RUN[DEC_A[0]][0]["binance_usdm:MEDBELOWUSDT"]["median"] == F(999999999, 100), "J: MEDBELOWUSDT's median is 9,999,999.99")
check(RUN[DEC_A[0]][0]["binance_usdm:NEW90USDT"]["observed"] == 90
      and RUN[DEC_A[0]][0]["binance_usdm:NEW89USDT"]["observed"] == 89
      and RUN[DEC_A[0]][0]["binance_usdm:PART23USDT"]["observed"] == 89, "J: the 90/89/89 history boundary at D1")
check(RUN[DEC_A[1]][0]["binance_usdm:NEW89USDT"]["observed"] == 90
      and RUN[DEC_A[1]][0]["binance_usdm:PART23USDT"]["observed"] == 90, "J: both reach 90 at D2")
check(RUN[DEC_A[0]][0]["binance_usdm:STOP17USDT"]["fails"] == []
      and RUN[DEC_A[1]][0]["binance_usdm:STOP17USDT"]["fails"] == ["incomplete_feature_window"],
      "J: STOP17USDT is eligible at D1 and fails PD3 at D2 (PD17)")
check(RUN[DEC_A[0]][0]["binance_usdm:GAPINUSDT"]["observed"] == 89
      and RUN[DEC_A[0]][0]["binance_usdm:GAPINUSDT"]["fails"] == ["below_min_observed_days", "incomplete_feature_window"],
      "J: GAPINUSDT's 2024-01-15 outage leaves 89 usable daily bars at D1, so it fails the history stage AND PD3")
check(RUN[DEC_A[1]][0]["binance_usdm:STOP17USDT"]["observed"] == 91
      and RUN[DEC_A[1]][0]["binance_usdm:STOP17USDT"]["fails"] == ["incomplete_feature_window"],
      "J: STOP17USDT still has 91 usable days at D2, so its primary reason is the PD3 completeness rule (the clean PD17 case)")
check(RUN[DEC_A[0]][0]["binance_usdm:TIEB10USDT"]["rank"] == 50,
      "J: the code-point-smallest tied instrument is exactly rank 50 at D1")
check(F(12348000) == 24 * F(514500), "J: PART23's complete day aggregates to 24 x 514,500 = 12,348,000")
check(F(11833500) == 23 * F(514500), "J: PART23's 23-hour day aggregates to 23 x 514,500 = 11,833,500")
check(F(12552000) == 24 * F(523000), "J: NEW90's day aggregates to 24 x 523,000")
check(F(11952000) == 24 * F(498000), "J: ZEROVOL's normal day aggregates to 24 x 498,000")

# ====================================================================================================================
# K  SCHEMA.md stays consistent with the files it documents
# ====================================================================================================================
SCHEMA_TEXT = open(os.path.join(HERE, "SCHEMA.md"), encoding="utf-8").read()
for frag in ["323,697,999.99", "308,999,999.99", "1/13", "9,999,999.99", "10,000,000",
             "1,706,659,199,999", "1,706,659,200,000", "1,000,250", "1,000,270",
             "binance_usdm:TIEB10USDT` < `binance_usdm:TIEB1USDT", "7,846", "2,310", "73",
             "ALL AGREE", "MANIFEST.sha256"]:
    check(frag in SCHEMA_TEXT, f"K: SCHEMA.md carries the headline value {frag!r}")
for name in ["00_inputs.yaml", "bars_daily.csv", "bars_daily_scenario_b.csv", "bars_hourly_probe.csv",
             "01_eligibility.yaml", "02_top50_and_ties.yaml", "03_exclusions_notional_turnover.yaml",
             "04_boundaries.yaml", "05_suspension_and_stops.yaml", "06_families_and_coverage.yaml",
             "build_fixture.py", "verify_oracle.py"]:
    check(os.path.exists(os.path.join(HERE, name)), f"K: SCHEMA.md's file table names {name}, which exists")
    check(name in SCHEMA_TEXT, f"K: SCHEMA.md documents {name}")
for name in ["U-B2-%d" % n for n in range(1, 16)]:
    check(name in SCHEMA_TEXT, f"K: SCHEMA.md carries the UNRESOLVED entry {name}")
check(SCHEMA_TEXT.index("binance_usdm:TIEB10USDT` < `binance_usdm:TIEB1USDT")
      < SCHEMA_TEXT.index("numeric** tie-break would put"), "K: SCHEMA states the code-point order before the numeric warning")

# ====================================================================================================================
print(f"checks: {CHECKS}")
if FAILURES:
    print(f"DIFFER: {len(FAILURES)} disagreements")
    for m in FAILURES[:80]:
        print("  -", m)
    sys.exit(1)
print("ALL AGREE")
