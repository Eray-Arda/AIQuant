#!/usr/bin/env python3
# ruff: noqa
# fmt: off
"""Generator for the PB2 hand fixtures (crypto instrument master + frozen starter eligibility ledger, Gate B1).

Written by the independent fixture author from docs/ and specs/ only (no src/, no project import).
It writes: bars_daily.csv, bars_daily_scenario_b.csv, bars_hourly_probe.csv and the expected-value files
00_inputs.yaml, 01_eligibility.yaml, 02_top50_and_ties.yaml, 03_exclusions_notional_turnover.yaml,
04_boundaries.yaml, 05_suspension_and_stops.yaml, 06_families_and_coverage.yaml.

Every computed number is {fraction, decimal, decimal_is_exact} and carries a derivation string. Arithmetic is exact
(fractions.Fraction) throughout; floats are never used. The schema, the conditionality of the PD7 lists and the
UNRESOLVED list are in SCHEMA.md. verify_oracle.py re-derives everything independently.

Run:  python3 tests/fixtures/hand/pb2/build_fixture.py      (from anywhere)
"""
from __future__ import annotations

import csv
import datetime as dt
import os
import re
from decimal import Decimal, localcontext
from fractions import Fraction as F

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))

# --------------------------------------------------------------------------------------------------------------------
# number helpers
# --------------------------------------------------------------------------------------------------------------------
D = dt.date.fromisoformat


def is_terminating(fr: F) -> bool:
    d = fr.denominator
    while d % 2 == 0:
        d //= 2
    while d % 5 == 0:
        d //= 5
    return d == 1


def dec_str(fr: F) -> str:
    fr = F(fr)
    if fr.denominator == 1:
        return str(fr.numerator)
    if is_terminating(fr):
        with localcontext() as ctx:
            ctx.prec = 60
            s = format(Decimal(fr.numerator) / Decimal(fr.denominator), 'f')
        if '.' in s:
            s = s.rstrip('0').rstrip('.')
        return s or '0'
    with localcontext() as ctx:
        ctx.prec = 15
        return format(Decimal(fr.numerator) / Decimal(fr.denominator), 'f')


def num(fr) -> dict:
    fr = F(fr)
    return {
        "fraction": str(fr.numerator) if fr.denominator == 1 else f"{fr.numerator}/{fr.denominator}",
        "decimal": dec_str(fr),
        "decimal_is_exact": is_terminating(fr),
    }


# --------------------------------------------------------------------------------------------------------------------
# the frozen parameters (every one cites [G] or specs/crypto_spec.yaml)
# --------------------------------------------------------------------------------------------------------------------
SPEC = {
    "min_observed_days": F(90),                             # specs/crypto_spec.yaml eligibility.min_observed_days = 90 ([G p.35])
    "liquidity_window_days": F(30),                         # eligibility.liquidity_window_days = 30 ([G p.35])
    "median_daily_quote_volume_min": F(10000000),           # eligibility.median_daily_quote_volume_min = 10000000 ([G p.35])
    "liquidity_threshold_boundary": "inclusive_greater_than_or_equal",   # eligibility.liquidity_threshold_boundary (plan ambiguity 2)
    "max_contracts": F(50),                                 # eligibility.max_contracts = 50 ([G p.35])
    "min_qualifying_contracts": F(20),                      # eligibility.min_qualifying_contracts = 20 ([G p.14])
    "median_rule": "mean_of_the_two_middle_ordered_values",  # eligibility.median_rule (PD4)
    "instrument_id_scheme": "binance_usdm:<SYMBOL>",         # eligibility.instrument_id_scheme (PD5)
    "trend_warmup_closes": F(91),                           # baselines.trend_warmup: 90 returns require 91 closes (PD22)
    "xsmom_warmup_closes": F(31),                           # baselines.xsmom_lookback_days 30 completed days -> 31 closes
}

# Attribution order: the order in which docs/plan_phase0b.md PB2 / [G p.14] LIST the conditions.  PB2 has not frozen an
# attribution order; this is the fixture's PROPOSED_PLAN_TEXT_ORDER (SCHEMA.md U-B2-1).  First failure = primary reason,
# every failure is listed, and `failing_reasons_set` carries the order-independent set.
ORDER = [
    ("archive_family",      "not_perpetual_dated_delivery"),        # PD25
    ("observed_history",    "below_min_observed_days"),             # [G p.14] >= 90 days of observed history
    ("liquidity_median",    "below_median_daily_quote_volume"),     # [G p.14] 30-day median >= $10M
    ("feature_window",      "incomplete_feature_window"),           # PD3
    ("instrument_metadata", "invalid_or_missing_metadata"),         # [G p.14] valid instrument metadata
    ("coverage",            "mark_or_funding_coverage_missing"),    # PD26
    ("stablecoin",          "stablecoin_underlying"),               # PD7
    ("leveraged_token",     "leveraged_token"),                     # PD7
    ("top_50_cut",          "outside_top_50"),                      # PD5
]
ORDER_NAMES = [s for s, _ in ORDER]

# PD25 second code (the family stage can emit either of two codes)
SETTLED_CODE = "archive_settled_artifact"

# PD7 lists: INPUT PARAMETERS, not decisions of this fixture (specs/crypto_spec.yaml `unresolved.stablecoin_underlying_list`
# and `unresolved.leveraged_token_pattern_list`: "finalised in PB2").  The conditional cases in 06 bind only once PB2 freezes them.
PD7_INPUTS = {
    "status": "input_parameter_not_decided_by_this_fixture",
    "source": "specs/crypto_spec.yaml unresolved.stablecoin_underlying_list / unresolved.leveraged_token_pattern_list (PD7); docs/plan_phase0b.md PB2",
    "default_stablecoin_underlying_list": ["USDT", "USDC", "BUSD", "DAI", "TUSD", "FDUSD", "USDP"],
    "default_leveraged_token_name_pattern_list": ["*UPUSDT", "*DOWNUSDT", "*BULLUSDT", "*BEARUSDT"],
    "thousand_x_prefix_rule": "a leading 1000 in the base asset is denomination scaling (contract multiplier), never a leveraged token",
    "note": "The two lists are UNRESOLVED in specs/crypto_spec.yaml and PB2 finalises them with per-instrument evidence. Cases marked binding=conditional bind only once the frozen list contains the name / matches the pattern.",
}

CAL_A_FIRST, CAL_A_LAST = "2023-11-01", "2024-02-01"
CAL_B_FIRST, CAL_B_LAST = "2024-02-01", "2024-05-15"
DEC_A = ["2024-01-31", "2024-02-01", "2024-02-02"]
DEC_B = ["2024-05-15", "2024-05-16"]
DAY_MS = 86400000


def days(first: str, last: str) -> list:
    a, b = D(first), D(last)
    return [(a + dt.timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


CAL_A = days(CAL_A_FIRST, CAL_A_LAST)
CAL_B = days(CAL_B_FIRST, CAL_B_LAST)
DAY_INDEX_A = {d: i for i, d in enumerate(CAL_A)}
DAY_INDEX_B = {d: i for i, d in enumerate(CAL_B)}


def epoch_ms(day: str) -> int:
    return int(dt.datetime.fromisoformat(day + "T00:00:00+00:00").timestamp() * 1000)


# --------------------------------------------------------------------------------------------------------------------
# instrument table
# --------------------------------------------------------------------------------------------------------------------
def rank_vol(k: int) -> str:
    """PERP01..PERP43: 10,100,000 + (44-k) x 300,000 (a 300,000 grid, all strictly above the tie value)."""
    return str(10000000 + (44 - k) * 300000)


def iid(symbol: str) -> str:
    return "binance_usdm:" + symbol


def mk(symbol, group, **kw):
    rec = {
        "symbol": symbol,
        "instrument_id": iid(symbol),
        "group": group,
        "contract_type": kw.pop("contract_type", "PERPETUAL"),
        "margin": "linear",
        "quote_asset": kw.pop("quote", "USDT"),
        "settlement_currency": kw.pop("quote", "USDT"),
        "multiplier": kw.pop("multiplier", 1),
        "tick_size": kw.pop("tick_size", "0.01"),
        "lot_step": kw.pop("lot_step", "1"),
        "onboard_date": kw.pop("onboard", "2023-10-25T00:00:00.000Z"),
        "first_bar_day": kw.pop("first_bar", "2023-11-01"),
        "last_bar_day": kw.pop("last_bar", CAL_A_LAST),
        "daily_close": kw.pop("close", {"kind": "constant", "value": "10.00"}),
        "daily_quote_volume": kw.pop("qvol", {"kind": "constant", "value": "1"}),
        "hours_overrides": kw.pop("hours", {}),
        "absent_days": kw.pop("absent", {}),
        "coverage": kw.pop("coverage", {"klines": True, "marks": True, "funding": True}),
        "archive_family": kw.pop("family", "perpetual"),
        "status": kw.pop("status", "TRADING"),
        "linear_or_inverse": "linear",
        "metadata_confidence": {
            "first_archived_bar_is_observed_history_not_listing_time": True,   # [G p.14]
            "last_archived_bar_is_not_an_announced_delisting": True,
            "current_spec_applied_to_history": True,                            # PD8
        },
        "note": kw.pop("note", ""),
    }
    assert not kw, kw
    rec["effective_interval"] = {"from": rec["onboard_date"], "to": None,
                                 "note": "effective-dated mapping; mappings never overlap [G p.14]"}
    rec["evidence_pointer"] = (f"archive directory listing for {rec['symbol']} (PB1 snapshot; no rows are read here) plus the "
                               f"exchangeInfo snapshot row carrying identity, status and precision, flagged current_only (PD8)")
    return rec


def rank_instruments() -> list:
    out = []
    for k in range(1, 44):
        out.append(mk(f"PERP{k:02d}USDT", "RANK", close={"kind": "constant", "value": f"{100 + k}.00"},
                      qvol={"kind": "constant", "value": rank_vol(k)},
                      note="plain USDT-margined linear perpetual, constant daily quote volume, gap-free history"))
    below_cut = [("PERP44USDT", "10050000"), ("PERP45USDT", "10040000"), ("PERP46USDT", "10030000"),
                 ("PERP47USDT", "10020000"), ("PERP48USDT", "10010000")]
    for sym, v in below_cut:
        out.append(mk(sym, "RANK_BELOW_TIE", close={"kind": "constant", "value": "10.00"},
                      qvol={"kind": "constant", "value": v},
                      note="passes the $10M median test but ranks below the 4-way tie group: cut by the top-50 rule"))
    for sym, v in [("PERP49USDT", "9900000"), ("PERP50USDT", "9500000"), ("PERP51USDT", "9000000"),
                   ("PERP52USDT", "8000000"), ("PERP53USDT", "5000000")]:
        out.append(mk(sym, "RANK_LOW", close={"kind": "constant", "value": "10.00"},
                      qvol={"kind": "constant", "value": v},
                      note="median below $10,000,000: below_median_daily_quote_volume"))
    # the 4-way exact tie at 10,100,000: code-point id order is TIEB10USDT < TIEB1USDT < TIEB2USDT < TIEB3USDT
    for sym in ["TIEB10USDT", "TIEB1USDT", "TIEB2USDT", "TIEB3USDT"]:
        out.append(mk(sym, "TIE", close={"kind": "constant", "value": "10.00"},
                      qvol={"kind": "constant", "value": "10100000"},
                      note="exact 4-way tie on the 30-day median; the PD5 tie-break (instrument id ascending, code point) decides which two survive the top-50 cut"))
    return out


def special_instruments() -> list:
    S = []
    A = lambda *a, **k: S.append(mk(*a, **k))
    A("ETHUSDC", "USDC_MARGIN", quote="USDC", close={"kind": "constant", "value": "2000.00"},
      qvol={"kind": "constant", "value": "14950000"}, first_bar="2023-11-01",
      note="USDC-margined linear perpetual: both quote currencies are eligible and ranked at par (PD28)")
    A("SOLUSDC", "USDC_MARGIN", quote="USDC", close={"kind": "constant", "value": "100.00"},
      qvol={"kind": "constant", "value": "9750000"}, first_bar="2023-11-02",
      note="USDC-margined; 30-day median 9,750,000 < $10M -> below_median_daily_quote_volume")
    A("AERGOUSDT", "PLAIN_OF_SETTLED_PAIR", close={"kind": "constant", "value": "0.50"},
      qvol={"kind": "constant", "value": "11000000"}, first_bar="2023-11-01",
      note="plain symbol of the *SETTLED* archive pair; its history is NEVER concatenated with the *SETTLED* directory (PD25)")
    A("XYZUSDT_210625", "DATED", close={"kind": "constant", "value": "30.00"}, contract_type="CURRENT_QUARTER",
      status="CLOSED",
      qvol={"kind": "constant", "value": "30000000"}, first_bar="2023-11-01", family="dated_delivery",
      note="dated delivery contract BASEQUOTE_YYMMDD -> not_perpetual_dated_delivery (PD25); the current-specification snapshot gives contractType CURRENT_QUARTER, so it also fails the metadata condition (stage 4)")
    A("BTCUSDT_210625", "DATED", close={"kind": "constant", "value": "60000.00"}, contract_type="CURRENT_QUARTER",
      status="CLOSED",
      qvol={"kind": "constant", "value": "25000000"}, first_bar="2023-11-01", family="dated_delivery",
      note="dated delivery contract BASEQUOTE_YYMMDD -> not_perpetual_dated_delivery (PD25); contractType CURRENT_QUARTER")
    A("AERGOUSDTSETTLED", "SETTLED", close={"kind": "constant", "value": "0.50"}, contract_type=None, status="UNKNOWN",
      qvol={"kind": "constant", "value": "12000000"}, first_bar="2023-11-01", family="settled_artifact",
      note="archive *SETTLED* artifact -> archive_settled_artifact (PD25); an archive artifact has no exchangeInfo entry, so contract type is unknown -> it also fails the metadata condition (stage 4)")
    A("AERGOUSDTSETTLEDSETTLED", "SETTLED", close={"kind": "constant", "value": "0.50"}, contract_type=None, status="UNKNOWN",
      qvol={"kind": "constant", "value": "12000000"}, first_bar="2023-11-01", family="settled_artifact",
      note="doubled *SETTLEDSETTLED* artifact -> archive_settled_artifact (PD25; the real archive contains AERGOUSDTSETTLEDSETTLED)")
    A("哈基米USDT", "NON_ASCII", close={"kind": "constant", "value": "0.02"},
      qvol={"kind": "constant", "value": "11000000"}, first_bar="2023-11-01",
      coverage={"klines": True, "marks": False, "funding": True},
      note="non-ASCII symbol with klines but no mark files: mark_or_funding_coverage_missing (PD26)")
    A("USDCUSDT", "STABLECOIN", close={"kind": "constant", "value": "1.00"},
      qvol={"kind": "constant", "value": "20000000"}, first_bar="2023-11-01",
      note="stablecoin-underlying product -> stablecoin_underlying (PD7; conditional on the frozen list containing USDC)")
    A("TUSDUSDT", "STABLECOIN", close={"kind": "constant", "value": "1.00"},
      qvol={"kind": "constant", "value": "18000000"}, first_bar="2023-11-01",
      note="stablecoin-underlying product -> stablecoin_underlying (PD7; conditional on the frozen list containing TUSD)")
    A("BTCUPUSDT", "LEVERAGED_TOKEN", close={"kind": "constant", "value": "30000.00"},
      qvol={"kind": "constant", "value": "16000000"}, first_bar="2023-11-01",
      note="leveraged-token symbol family -> leveraged_token (PD7; conditional on the frozen pattern list)")
    A("ETHDOWNUSDT", "LEVERAGED_TOKEN", close={"kind": "constant", "value": "1500.00"},
      qvol={"kind": "constant", "value": "14000000"}, first_bar="2023-11-01",
      note="leveraged-token symbol family -> leveraged_token (PD7; conditional on the frozen pattern list)")
    A("ADADOWNUSDT", "LEVERAGED_TOKEN", close={"kind": "constant", "value": "5.00"},
      qvol={"kind": "constant", "value": "7000000"}, first_bar="2023-11-01",
      note="multiply failing and ORDER-SENSITIVE: below_median_daily_quote_volume (stage 3) precedes leveraged_token (stage 8) under PROPOSED_PLAN_TEXT_ORDER; under a PD7-stage-first order the primary reason would be leveraged_token")
    A("1000SHIBUSDT", "SCALED_1000", close={"kind": "constant", "value": "0.02"}, multiplier=1000,
      qvol={"kind": "constant", "value": "13450000"}, first_bar="2023-11-01",
      note="1000X denomination scaling (multiplier 1000), NOT a leveraged token (PD7); eligible")
    A("1000PEPEUSDT", "SCALED_1000", close={"kind": "constant", "value": "0.10"}, multiplier=1000,
      qvol={"kind": "constant", "value": "9800000"}, first_bar="2023-11-02",
      note="1000X denomination scaling (multiplier 1000), NOT a leveraged token (PD7); median 9,800,000 -> below_median_daily_quote_volume")
    A("NOMARKUSDT", "COVERAGE", close={"kind": "constant", "value": "1.00"},
      qvol={"kind": "constant", "value": "17000000"}, first_bar="2023-11-01",
      coverage={"klines": True, "marks": False, "funding": True},
      note="klines but no mark files: mark_or_funding_coverage_missing (PD26)")
    A("NOFUNDUSDT", "COVERAGE", close={"kind": "constant", "value": "2.00"},
      qvol={"kind": "constant", "value": "16500000"}, first_bar="2023-11-01",
      coverage={"klines": True, "marks": True, "funding": False},
      note="klines and marks but no funding coverage: mark_or_funding_coverage_missing (PD26)")
    A("NOKLINEUSDT", "COVERAGE", close={"kind": "constant", "value": "3.00"}, first_bar=None, last_bar=None,
      coverage={"klines": False, "marks": True, "funding": True},
      note="mark files but no kline directory (the plan's GAIBUSDT case): 0 usable daily bars -> below_min_observed_days + incomplete_feature_window; not computable for PD14")
    A("NEW90USDT", "HISTORY", close={"kind": "constant", "value": "7.00"},
      qvol={"kind": "hourly", "hourly": "523000"}, first_bar="2023-11-02", onboard="2023-11-01T00:00:00.000Z",
      note="exactly 90 complete daily bars at D1 (first bar 2023-11-02, 24/24 hours): ELIGIBLE, and skipped for the trend signal (needs 91 closes, PD22)")
    A("NEW89USDT", "HISTORY", close={"kind": "constant", "value": "8.00"},
      qvol={"kind": "constant", "value": "12450000"}, first_bar="2023-11-03", onboard="2023-11-02T00:00:00.000Z",
      note="89 complete daily bars at D1 -> below_min_observed_days; 90 at D2 -> eligible")
    A("PART23USDT", "HISTORY", close={"kind": "constant", "value": "9.00"},
      qvol={"kind": "hourly", "hourly": "514500"}, first_bar="2023-11-02", onboard="2023-11-01T00:00:00.000Z",
      hours={"2023-11-02": 23},
      note="first day 2023-11-02 has 23 of 24 hourly bars -> the derived daily bar is unusable (PD23): 89 usable days at D1, 90 at D2")
    A("GAPINUSDT", "GAP", close={"kind": "constant", "value": "11.00"},
      qvol={"kind": "constant", "value": "19050000"}, first_bar="2023-11-02", absent={"2024-01-15": "outage"},
      note="no bar 2024-01-15 (venue outage): the 30-day window holds 29 usable slots -> incomplete_feature_window at D1, D2, D3")
    A("STOP17USDT", "GAP", close={"kind": "constant", "value": "12.00"},
      qvol={"kind": "constant", "value": "18550000"}, first_bar="2023-11-01", absent={"2024-01-31": "outage"},
      note="no bar 2024-01-31: eligible at D1 (the gap is not yet in the window), incomplete_feature_window from D2 -> PD17 entries stop at D2")
    A("MEDEQUSDT", "LIQUIDITY", close={"kind": "constant", "value": "13.00"},
      qvol={"kind": "alternate", "low": "9999990", "high": "10000010"}, first_bar="2023-11-02",
      note="alternating quote volume: the 30 ordered slots are 15 x 9999990 and 15 x 10000010, middle values 9999990 and 10000010 -> median exactly 10,000,000: passes the inclusive >= threshold, then cut by the top-50 rule")
    A("MEDBELOWUSDT", "LIQUIDITY", close={"kind": "constant", "value": "14.00"},
      qvol={"kind": "alternate", "low": "9999979.98", "high": "10000020.00"}, first_bar="2023-11-02",
      note="median (9,999,979.98 + 10,000,020.00)/2 = 9,999,999.99, one cent below the threshold -> below_median_daily_quote_volume")
    A("ZEROVOLUSDT", "LIQUIDITY", close={"kind": "constant", "value": "15.00"},
      qvol={"kind": "hourly", "hourly": "498000", "overrides": {"2024-01-20": "0"}}, first_bar="2023-11-02",
      note="2024-01-20 has 24/24 hours, close 15.00 > 0 and quote volume 0: USABLE stale bar with reason no_trade (PD23), it counts as a window slot and contributes 0 to the median")
    A("LATEUSDT", "HISTORY", close={"kind": "constant", "value": "16.00"},
      qvol={"kind": "constant", "value": "21050000"}, first_bar="2024-01-10", onboard="2024-01-09T00:00:00.000Z",
      note="first archived bar 2024-01-10: days before it are pre_listing, not a gap; 21 usable daily bars at D1 -> below_min_observed_days and an incomplete 30-slot window")
    A("MULTIUSDT", "MULTI", close={"kind": "constant", "value": "17.00"},
      qvol={"kind": "constant", "value": "9000000"}, first_bar="2024-01-10", onboard="2024-01-09T00:00:00.000Z",
      coverage={"klines": True, "marks": False, "funding": True},
      note="three failures at once: below_min_observed_days, incomplete_feature_window, mark_or_funding_coverage_missing; primary = the first of the PROPOSED order")
    A("MULTI2USDT", "MULTI", close={"kind": "constant", "value": "18.00"},
      qvol={"kind": "constant", "value": "9000000"}, first_bar="2023-11-01",
      coverage={"klines": True, "marks": False, "funding": True},
      note="two failures with a computable median: below_median_daily_quote_volume + mark_or_funding_coverage_missing")
    A("META1USDT", "MULTI", close={"kind": "constant", "value": "19.00"}, lot_step=None,
      qvol={"kind": "constant", "value": "9000000"}, first_bar="2023-11-01",
      note="lot step missing from the current-specification snapshot: invalid_or_missing_metadata (never defaulted); order-sensitive against below_median_daily_quote_volume")
    return S


def scenario_b_instruments() -> list:
    vols = {"S01USDT": "30000000", "S02USDT": "28000000", "S03USDT": "26000000", "S04USDT": "24000000",
            "S05USDT": "22000000", "S06USDT": "20000000", "S07USDT": "19000000", "S08USDT": "18000000",
            "S09USDT": "17000000", "S10USDT": "16000000", "S11USDT": "15000000", "S12USDT": "14000000",
            "S13USDT": "13500000", "S14USDT": "13000000", "S15USDT": "12500000", "S16USDT": "12000000",
            "S17USDT": "11500000", "S18USDT": "11000000", "S19USDT": "10500000"}
    closes = {"S01USDT": "100.00", "S02USDT": "40.00", "S03USDT": "60.00", "S04USDT": "80.00",
              "S05USDT": "50.00", "S06USDT": "20.00", "S07USDT": "120.00", "S08USDT": "30.00",
              "S09USDT": "70.00", "S10USDT": "90.00", "S11USDT": "15.00", "S12USDT": "210.00",
              "S13USDT": "25.00", "S14USDT": "35.00", "S15USDT": "45.00", "S16USDT": "55.00",
              "S17USDT": "65.00", "S18USDT": "75.00", "S19USDT": "85.00"}
    out = []
    for sym, v in vols.items():
        close = closes[sym]
        if sym == "S01USDT":
            close = {"kind": "constant", "value": close, "overrides": {"2024-05-15": "101.00"}}
        else:
            close = {"kind": "constant", "value": close}
        out.append(mk(sym, "B_QUALIFY", **{"close": close, "qvol": {"kind": "constant", "value": v},
                                           "first_bar": CAL_B_FIRST, "last_bar": CAL_B_LAST}))
    out.append(mk("S20USDT", "B_BOUNDARY", close={"kind": "constant", "value": "95.00"},
                  qvol={"kind": "by_month", "default": "12000000", "months": {"2024-04": "9000000"}},
                  first_bar=CAL_B_FIRST, last_bar=CAL_B_LAST,
                  note="April 2024 quote volume 9,000,000, other months 12,000,000: the B1 window (16 April days + 14 May days) has median 9,000,000 (fails); the B2 window (15 + 15) has median (9,000,000 + 12,000,000)/2 = 10,500,000 (passes) -> the qualifying count goes 19 -> 20"))
    out.append(mk("S21USDT", "B_LOW", close={"kind": "constant", "value": "8.00"},
                  qvol={"kind": "constant", "value": "9500000"}, first_bar=CAL_B_FIRST, last_bar=CAL_B_LAST))
    out.append(mk("S22USDT", "B_LOW", close={"kind": "constant", "value": "6.00"},
                  qvol={"kind": "constant", "value": "5000000"}, first_bar=CAL_B_FIRST, last_bar=CAL_B_LAST))
    return out


A_INSTRUMENTS = rank_instruments() + special_instruments()
B_INSTRUMENTS = scenario_b_instruments()
A_BY_ID = {r["instrument_id"]: r for r in A_INSTRUMENTS}
B_BY_ID = {r["instrument_id"]: r for r in B_INSTRUMENTS}

# --------------------------------------------------------------------------------------------------------------------
# bar materialisation (the rules that generate bars_daily*.csv)
# --------------------------------------------------------------------------------------------------------------------
def qvol_spec(schedule, day: str, idx: int, hours: int = 24) -> F:
    """Daily quote volume.  `hourly` = hours_present x the declared hourly quote volume (so the hourly probe file and the
    daily aggregate agree exactly, including on a 23/24-hour day); `alternate` alternates by calendar-day index parity."""
    kind = schedule["kind"]
    if kind == "constant":
        v = F(schedule["value"])
    elif kind == "alternate":
        v = F(schedule["low"]) if idx % 2 == 0 else F(schedule["high"])
    elif kind == "by_month":
        v = F(schedule["months"].get(day[:7], schedule["default"]))
    elif kind == "hourly":
        v = F(schedule["hourly"]) * hours
    else:
        raise ValueError(kind)
    for d, ov in schedule.get("overrides", {}).items():
        if d == day:
            v = F(ov) * hours if kind == "hourly" else F(ov)
    return v


def close_spec(spec, day: str) -> F:
    v = F(spec["value"])
    for d, ov in spec.get("overrides", {}).items():
        if d == day:
            v = F(ov)
    return v


def has_row(inst, day: str) -> bool:
    if inst["first_bar_day"] is None:
        return False
    if not (inst["first_bar_day"] <= day <= inst["last_bar_day"]):
        return False
    return day not in inst["absent_days"]


def hours_of(inst, day: str) -> int:
    return inst["hours_overrides"].get(day, 24)


def money(fr) -> str:
    """A quote-currency amount as a decimal STRING with exactly two decimals (the reference-fixture convention)."""
    fr = F(fr)
    with localcontext() as ctx:
        ctx.prec = 60
        d = Decimal(fr.numerator) / Decimal(fr.denominator)
    return format(d.quantize(Decimal('0.01')), 'f')


def bar_row(inst, day: str, idx: int) -> dict:
    return {
        "instrument_id": inst["instrument_id"],
        "symbol": inst["symbol"],
        "day": day,
        "close": money(close_spec(inst["daily_close"], day)),
        "quote_volume": money(qvol_spec(inst["daily_quote_volume"], day, idx, hours_of(inst, day))),
        "hours": hours_of(inst, day),
    }


def all_bars(instruments, cal) -> list:
    idx = {d: i for i, d in enumerate(cal)}
    out = []
    for inst in instruments:
        for day in cal:
            if has_row(inst, day):
                out.append(bar_row(inst, day, idx[day]))
    return out


def usable(inst, day: str) -> bool:
    if not has_row(inst, day):
        return False
    return hours_of(inst, day) == 24 and close_spec(inst["daily_close"], day) > 0


def observed_usable(inst, cutoff: str) -> int:
    if inst["first_bar_day"] is None or inst["first_bar_day"] > cutoff:
        return 0
    return sum(1 for d in days(inst["first_bar_day"], min(inst["last_bar_day"], cutoff)) if usable(inst, d))


def window_days(cutoff: str) -> list:
    c = D(cutoff)
    return [(c - dt.timedelta(days=29 - i)).isoformat() for i in range(30)]


def median_of(vals: list):
    """PD4: even count -> mean of the two middle ordered values; odd count -> the middle value."""
    s = sorted(vals)
    n = len(s)
    if n == 0:
        return None
    if n % 2 == 1:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2


def median_derivation(vals: list) -> str:
    s = sorted(vals)
    n = len(s)
    distinct = sorted(set(s))
    if len(distinct) <= 3:
        head = "ordered slots = " + " + ".join(
            (f"{dec_str(v)} x{sum(1 for x in s if x == v)}" if sum(1 for x in s if x == v) > 1 else dec_str(v))
            for v in distinct)
    else:
        head = f"ordered slots: min {dec_str(s[0])}, max {dec_str(s[-1])}"
    if n % 2 == 1:
        return (f"{head}; n = {n} (odd) -> PD4 takes the middle value, position {n // 2 + 1} = {dec_str(s[n // 2])}; "
                f"median = {dec_str(s[n // 2])}")
    return (f"{head}; n = {n} (even) -> PD4 takes positions {n // 2} and {n // 2 + 1} = {dec_str(s[n // 2 - 1])} and "
            f"{dec_str(s[n // 2])}; median = ({dec_str(s[n // 2 - 1])} + {dec_str(s[n // 2])})/2 = {dec_str(median_of(s))}")


# --------------------------------------------------------------------------------------------------------------------
# PD7 classification (structure only; the two lists are INPUT PARAMETERS, see PD7_INPUTS)
# --------------------------------------------------------------------------------------------------------------------
def base_asset(inst) -> str:
    """base = symbol minus the family decoration (`_YYMMDD`, `SETTLED`, `SETTLEDSETTLED`) minus the quote asset.
    Derived for EVERY family: a dated-delivery or *SETTLED* directory still has a base asset, it is simply not a perpetual."""
    sym = inst["symbol"]
    for suf in ("SETTLEDSETTLED", "SETTLED"):
        if sym.endswith(suf):
            sym = sym[: -len(suf)]
            break
    sym = re.sub(r"_(\d{6})$", "", sym)
    q = inst["quote_asset"]
    return sym[: -len(q)] if sym.endswith(q) else sym


def leveraged_token_by_pattern(inst) -> bool:
    base = base_asset(inst)
    if base is None:
        return False
    if "SCALED_1000" in inst["group"] or base.startswith("1000"):
        return False                                     # PD7: 1000X is denomination scaling, never a leveraged token
    for pat in PD7_INPUTS["default_leveraged_token_name_pattern_list"]:
        core = pat[1:] if pat.startswith("*") else pat
        core = core[: -len("USDT")] if core.endswith("USDT") else core
        if base.endswith(core):
            return True
    return False


def stablecoin_underlying(inst) -> bool:
    b = base_asset(inst)
    return b is not None and b in PD7_INPUTS["default_stablecoin_underlying_list"]


def contract_type_ok(inst) -> bool:
    """specs/crypto_spec.yaml eligibility.valid_instrument_metadata_fields requires contract_type_perpetual."""
    return inst["contract_type"] == "PERPETUAL"


# --------------------------------------------------------------------------------------------------------------------
# the frozen starter eligibility rule (one decision)
# --------------------------------------------------------------------------------------------------------------------
def evaluate(inst, decision_day: str, rank: int):
    cutoff = (D(decision_day) - dt.timedelta(days=1)).isoformat()
    rec = {"instrument_id": inst["instrument_id"], "symbol": inst["symbol"],
           "archive_family": inst["archive_family"], "group": inst["group"]}
    fail = []
    # stage 0: symbol family (PD25)
    if inst["archive_family"] == "dated_delivery":
        fail.append("not_perpetual_dated_delivery")
    elif inst["archive_family"] == "settled_artifact":
        fail.append(SETTLED_CODE)
    rec["archive_family_exclusion"] = fail[0] if fail else None
    # stage 1: observed history in complete daily bars (PD22/PD23)
    obs = observed_usable(inst, cutoff)
    rec["observed_usable_daily_bars"] = obs
    if obs < SPEC["min_observed_days"]:
        fail.append("below_min_observed_days")
    # stage 2: 30-day trailing median daily quote volume (PD4, PD6, ambiguity 2)
    win = window_days(cutoff)
    win_usable = [d for d in win if usable(inst, d)]
    idx = {d: i for i, d in enumerate(CAL_A if decision_day in DEC_A else CAL_B)}
    med = median_of([qvol_spec(inst["daily_quote_volume"], d, idx[d], hours_of(inst, d)) for d in win_usable]) if len(win_usable) == 30 else None
    rec["liquidity_window"] = {
        "first_day": win[0], "last_day": win[-1], "slots_required": 30,
        "usable_slots": len(win_usable), "complete": len(win_usable) == 30,
        "median": num(med) if med is not None else None,
        "passes": (med is not None and med >= SPEC["median_daily_quote_volume_min"]),
        "derivation": (
            f"cutoff = {cutoff} (bars whose close_time < {decision_day}T00:00:00.000Z, PD6/D86); window = the 30 UTC days "
            f"{win[0]}..{win[-1]}; " + (
                f"all 30 slots usable (24/24 hours and close > 0, PD23); " + median_derivation(
                    [qvol_spec(inst["daily_quote_volume"], d, idx[d], hours_of(inst, d)) for d in win_usable]) +
                f"; threshold {dec_str(SPEC['median_daily_quote_volume_min'])} inclusive (>=): passes = "
                f"{str(med >= SPEC['median_daily_quote_volume_min']).lower()}"
                if len(win_usable) == 30 else
                f"only {len(win_usable)} of 30 slots usable -> the median is NOT computable (missing is never zero, "
                f"[G p.7]); passes = false and this instrument is counted in the PD14 v2 not-computable series")),
    }
    if med is not None and med < SPEC["median_daily_quote_volume_min"]:
        fail.append("below_median_daily_quote_volume")
    # stage 3: complete feature windows (PD3)
    win_complete = len(win_usable) == 30
    rec["feature_window"] = {
        "complete": win_complete,
        "derivation": (f"PD3: every one of the 30 liquidity-window slots and every observed-history day present and "
                       f"usable; window {win[0]}..{win[-1]} has {len(win_usable)}/30 usable slots; observed history "
                       f"{obs} usable daily bars; any gap makes the instrument ineligible at this decision"),
    }
    if not win_complete:
        fail.append("incomplete_feature_window")
    # stage 4: valid instrument metadata (current specs, PD8)
    required = ["base_asset", "quote_asset", "settlement_currency", "contract_type", "multiplier", "tick_size", "lot_step"]
    meta_missing = [k for k in required if meta_value(inst, k) in (None, "")]
    if not contract_type_ok(inst):
        meta_missing.append("contract_type_perpetual")
    onboard_ok = inst["onboard_date"] < decision_day
    rec["instrument_metadata"] = {
        "base": base_asset(inst), "quote": inst["quote_asset"], "settlement_currency": inst["settlement_currency"],
        "contract_type": inst["contract_type"], "multiplier": inst["multiplier"], "tick_size": inst["tick_size"],
        "lot_step": inst["lot_step"], "onboard_date": inst["onboard_date"], "onboard_before_decision": onboard_ok,
        "missing_fields": meta_missing, "valid": (not meta_missing) and onboard_ok,
        "current_spec_applied_to_history": True,
        "derivation": (f"metadata recoverable from the current-specification snapshot (flagged current_spec_applied_to_history, "
                       f"PD8): base {base_asset(inst)}, quote {inst['quote_asset']}, settlement "
                       f"{inst['settlement_currency']}, contract type {inst['contract_type']}, multiplier "
                       f"{inst['multiplier']}, tick size {inst['tick_size']}, lot step {inst['lot_step']}; onboard "
                       f"{inst['onboard_date']} < decision {decision_day}T00:00:00.000Z; missing fields {meta_missing or 'none'}; "
                       f"a missing field excludes with a reason code, never a default"),
    }
    if meta_missing or not onboard_ok:
        fail.append("invalid_or_missing_metadata")
    # stage 5: mark and funding coverage (PD26)
    cov = inst["coverage"]
    rec["coverage"] = {"klines": cov["klines"], "marks": cov["marks"], "funding": cov["funding"],
                       "derivation": (f"source-by-instrument matrix (PD26): klines {cov['klines']}, markPriceKlines "
                                      f"{cov['marks']}, fundingRate {cov['funding']}; both marks and funding are required "
                                      f"over the decision and holding window")}
    if not (cov["marks"] and cov["funding"]):
        fail.append("mark_or_funding_coverage_missing")
    # stage 6: stablecoin-underlying (PD7)
    sc = stablecoin_underlying(inst)
    rec["pd7"] = {"stablecoin_underlying": sc, "leveraged_token": None, "base_asset": base_asset(inst),
                  "derivation": (f"PD7 classification of base asset {base_asset(inst)}: stablecoin underlyings are excluded "
                                 f"once the frozen list contains the base asset; a leading 1000 is denomination scaling "
                                 f"(multiplier {inst['multiplier']}), never a leveraged token")}
    if sc:
        fail.append("stablecoin_underlying")
    # stage 7: leveraged-token products (PD7)
    lt = leveraged_token_by_pattern(inst)
    rec["pd7"]["leveraged_token"] = lt
    if lt:
        fail.append("leveraged_token")
    # stage 8: the top-50 cut (PD5), only for instruments that pass every earlier stage
    rec["lagged_liquidity_rank"] = rank if not fail else None
    if not fail and rank is not None and rank > SPEC["max_contracts"]:
        fail.append("outside_top_50")
    rec["eligible"] = not fail
    rec["primary_reason"] = fail[0] if fail else None
    rec["failing_reasons"] = fail
    rec["failing_reasons_set"] = sorted(fail)
    # PD14 v2: the not-computable series covers the three causes the plan enumerates -- pre-listing, an incomplete 30-slot
    # window, and an excluded archive family.  A *SETTLED* / dated-delivery directory is not a perpetual-universe instrument,
    # so the universe quantity "30-day median daily quote volume" does not exist for it and is NOT zero-filled.
    rec["not_computable_median"] = (med is None) or (inst["archive_family"] != "perpetual")
    rec["not_computable_reason"] = (
        "excluded_archive_family" if inst["archive_family"] != "perpetual"
        else ("pre_listing_or_incomplete_window" if med is None else None))
    rec["derivation"] = (
        f"{inst['symbol']} at {decision_day}T00:00:00.000Z with data strictly before it (PD6/D86, cutoff day {cutoff}): "
        f"PROPOSED_PLAN_TEXT_ORDER {' -> '.join(ORDER_NAMES)}; observed usable daily bars {obs} (>= 90 required), "
        f"30-day median {'null (not computable)' if med is None else dec_str(med)} (>= 10,000,000 required, inclusive), "
        f"window complete {str(win_complete).lower()}, metadata valid "
        f"{str(rec['instrument_metadata']['valid']).lower()}, marks {cov['marks']}, funding {cov['funding']}, "
        f"stablecoin underlying {str(sc).lower()}, leveraged token {str(lt).lower()}, lagged rank "
        f"{rec['lagged_liquidity_rank']}; failing reasons {fail or 'none'}; primary {fail[0] if fail else 'none'}")
    return rec


def meta_value(inst, key):
    m = {"base_asset": base_asset(inst), "quote_asset": inst["quote_asset"],
         "settlement_currency": inst["settlement_currency"], "contract_type": inst["contract_type"],
         "multiplier": inst["multiplier"], "tick_size": inst["tick_size"], "lot_step": inst["lot_step"]}
    return m.get(key)


def ranking(instruments, decision_day: str):
    """LaggED liquidity ranking (PD5): 30-day median daily quote volume descending, then instrument id ascending (code point)."""
    rows = []
    for inst in instruments:
        r = evaluate(inst, decision_day, None)
        if r["failing_reasons"]:
            continue
        rows.append((r["liquidity_window"]["median"]["fraction"], inst["instrument_id"]))
    def key(t):
        fr = F(t[0])
        return (-fr, t[1])
    rows.sort(key=key)
    return {iid_: i + 1 for i, (_, iid_) in enumerate(rows)}, rows


def evaluate_all(instruments, decision_day: str):
    rk, rows = ranking(instruments, decision_day)
    return [evaluate(inst, decision_day, rk.get(inst["instrument_id"])) for inst in instruments], rk, rows


# --------------------------------------------------------------------------------------------------------------------
# hourly probe file: real hourly rows for the days whose hourly structure is asserted, plus two HYPOTHETICAL rows
# --------------------------------------------------------------------------------------------------------------------
PROBES = [
    {"probe": "new90_last_complete_day", "symbol": "NEW90USDT", "day": "2024-01-30", "hours": 24,
     "close": "7.00", "hourly_quote_volume": "523000", "hypothetical": False,
     "asserts": "24/24 hours and close 7.00 > 0 -> the derived daily bar is USABLE; its close_time is the last hourly bar's 2024-01-30T23:59:59.999Z = 1706659199999, strictly before 2024-01-31T00:00:00.000Z = 1706659200000 (D86)"},
    {"probe": "part23_first_day", "symbol": "PART23USDT", "day": "2023-11-02", "hours": 23,
     "close": "9.00", "hourly_quote_volume": "514500", "hypothetical": False,
     "asserts": "only 23 hourly bars -> the derived daily bar is UNUSABLE (PD23), so this instrument has 89 usable daily bars at D1 and 90 at D2"},
    {"probe": "zerovol_day", "symbol": "ZEROVOLUSDT", "day": "2024-01-20", "hours": 24,
     "close": "15.00", "hourly_quote_volume": "0", "hypothetical": False,
     "asserts": "24/24 hours, close 15.00 > 0, every hourly quote volume 0 -> USABLE stale bar with reason no_trade (PD23); it counts as a window slot and contributes 0 to the median"},
    {"probe": "hypothetical_equal_close_time", "symbol": "PROBEEQ_HYPOTHETICAL", "day": "2024-01-30", "hours": 1,
     "close": "1.00", "hourly_quote_volume": "1", "hypothetical": True, "open_time_ms": 1706655600000,
     "close_time_ms": 1706659200000,
     "asserts": "HYPOTHETICAL row with close_time exactly equal to the decision instant 2024-01-31T00:00:00.000Z: NOT available (D86 asserts the strict inequality; the row does not occur with the venue's last-millisecond convention)"},
    {"probe": "hypothetical_one_ms_before", "symbol": "PROBELATE_HYPOTHETICAL", "day": "2024-01-30", "hours": 1,
     "close": "1.00", "hourly_quote_volume": "1", "hypothetical": True, "open_time_ms": 1706655600000,
     "close_time_ms": 1706659199999,
     "asserts": "HYPOTHETICAL row one millisecond before the decision instant: available at 2024-01-31T00:00:00.000Z"},
]


def probe_rows() -> list:
    out = []
    for p in PROBES:
        open0 = p.get("open_time_ms", epoch_ms(p["day"]))
        for h in range(p["hours"]):
            ot = open0 + h * 3600000
            ct = p.get("close_time_ms", ot + 3599999)
            out.append({"probe": p["probe"], "instrument_id": iid(p["symbol"]), "open_time_ms": ot,
                        "close_time_ms": ct, "close": p["close"], "quote_volume": p["hourly_quote_volume"],
                        "hypothetical": "true" if p["hypothetical"] else "false"})
    return out


# --------------------------------------------------------------------------------------------------------------------
# writers
# --------------------------------------------------------------------------------------------------------------------
def write_csv(name, rows, cols):
    # lineterminator "\n": the repository normalises text files to LF (`.gitattributes`), so a CRLF file would be
    # rewritten on the next checkout and MANIFEST.sha256 would stop matching. LF keeps the committed blob and the
    # working copy byte-identical.
    with open(os.path.join(HERE, name), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow(r)


HDR = """# PB2 hand fixture (crypto instrument master + frozen starter eligibility ledger, Gate B1).
# Independent oracle: written by the fixture author from [G] = docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf
# (pp.13, 14, 27, 34, 35), docs/plan_phase0b.md (frozen, D82-D88),
# specs/crypto_spec.yaml (authored against DRAFT_v1; now FROZEN_v3 -- the D105 freeze and the v2 + v3
# additive amendments changed no value this fixture quotes) and docs/decision_log.md
# (D86, D87, D88) only -- no src/ was read. The world is SYNTHETIC; the archive facts (52 dated-delivery directories,
# 17 *SETTLED* artifacts, the non-ASCII symbols, 1000X scaling) are real [G p.14] / plan facts-table facts reproduced here as a world.
# Do not edit values by hand: a fixture changes only through a documented re-derivation.
# Schema, the conditionality of the PD7 lists and the UNRESOLVED list: tests/fixtures/hand/pb2/SCHEMA.md.
# Every computed number is {fraction, decimal, decimal_is_exact} (exact reduced fraction; compare on the fraction).
# Generated by build_fixture.py; re-derived independently by verify_oracle.py.
"""


def write_yaml(name, title, data):
    body = yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=True, width=100000)
    with open(os.path.join(HERE, name), "w", encoding="utf-8") as fh:
        fh.write(HDR)
        fh.write(f"# File {name}: {title}\n")
        fh.write(body)


# --------------------------------------------------------------------------------------------------------------------
# 01_eligibility.yaml
# --------------------------------------------------------------------------------------------------------------------
def buildup_01():
    out = {"schema_version": 1, "fixture": "pb2/01_eligibility",
           "guide_refs": ["G p.7", "G p.14", "G p.34"],
           "conventions_used": ["PD3", "PD5", "PD6", "PD7", "PD8", "PD14", "PD17", "PD22", "PD23", "PD25", "PD26",
                                "D86", "D87",
                                "docs/plan_phase0b.md PB2 (frozen starter eligibility rule)",
                                "specs/crypto_spec.yaml eligibility.*"],
           "attribution_order_proposed_plan_text_order": ORDER_NAMES,
           "attribution_order_warning": ("PB2 has not frozen an attribution order. This fixture applies the conditions in the "
                                         "order docs/plan_phase0b.md PB2 and [G p.14] LIST them (SCHEMA.md U-B2-1). The first "
                                         "failure is the primary reason; every failure is listed in this order; "
                                         "`failing_reasons_set` is the same set sorted, so a test that freezes a different "
                                         "order can still assert the set. Only the instruments listed in `order_sensitive` "
                                         "change their `primary_reason` under a different order."),
           "decisions": []}
    for day in DEC_A:
        recs, rk, rows = evaluate_all(A_INSTRUMENTS, day)
        cutoff = (D(day) - dt.timedelta(days=1)).isoformat()
        by_primary = {}
        incidence = {}
        for r in recs:
            if r["primary_reason"]:
                by_primary[r["primary_reason"]] = by_primary.get(r["primary_reason"], 0) + 1
            for code in r["failing_reasons"]:
                incidence[code] = incidence.get(code, 0) + 1
        elig = sorted(r["instrument_id"] for r in recs if r["eligible"])
        not_comp = [r["instrument_id"] for r in recs if r["not_computable_median"]]
        order_sensitive = sorted(r["instrument_id"] for r in recs if len(r["failing_reasons"]) > 1)
        out["decisions"].append({
            "decision_time": f"{day}T00:00:00.000Z",
            "decision_day": day,
            "information_cutoff_day": cutoff,
            "information_cutoff_derivation": (f"the 00:00 UTC decision on {day} uses only bars whose close_time is strictly "
                                              f"before {day}T00:00:00.000Z (PD6); a derived UTC daily bar carries its last "
                                              f"hourly bar's close_time, so the {cutoff} bar closes at "
                                              f"{cutoff}T23:59:59.999Z = {epoch_ms(cutoff) + 86399999} < "
                                              f"{day}T00:00:00.000Z = {epoch_ms(day)} (D86)"),
            "counts": {
                "instruments_screened": len(recs),
                "eligible": len(elig),
                "excluded": len(recs) - len(elig),
                "candidates_passing_every_condition_before_the_top_50_cut": len(rows),
                "excluded_by_the_top_50_cut": sum(1 for r in recs if r["primary_reason"] == "outside_top_50"),
                "not_computable_median_count": len(not_comp),
                "not_computable_median_ids": sorted(not_comp),
                "by_primary_reason": dict(sorted(by_primary.items())),
                "failing_reason_incidence": dict(sorted(incidence.items())),
                "derivation": (f"instruments_screened = {len(recs)}; eligible = records flagged eligible = {len(elig)}; "
                               f"excluded = {len(recs)} - {len(elig)} = {len(recs) - len(elig)}; by_primary_reason sums to "
                               f"{sum(by_primary.values())} = excluded; failing_reason_incidence sums to "
                               f"{sum(incidence.values())} = the number of (instrument, failing condition) pairs, which is "
                               f">= excluded because multiply-failing instruments appear once per condition"),
                "by_primary_reason_derivation": "; ".join(f"{k}: {v}" for k, v in sorted(by_primary.items())),
            },
            "eligible_ids": elig,
            "eligible_count_derivation": f"the eligible set has {len(elig)} members, listed in ascending instrument-id (code-point) order",
            "order_sensitive": order_sensitive,
            "order_sensitive_derivation": (f"these {len(order_sensitive)} instruments fail more than one condition, so their "
                                           f"primary_reason depends on the attribution order (SCHEMA.md U-B2-1); the set is "
                                           f"order-independent"),
            "records": recs,
        })
    return out


# --------------------------------------------------------------------------------------------------------------------
# 02_top50_and_ties.yaml
# --------------------------------------------------------------------------------------------------------------------
def ranking_from(subset, day):
    rk, rows = ranking(subset, day)
    return rk, rows


def buildup_02():
    out = {"schema_version": 1, "fixture": "pb2/02_top50_and_ties",
           "guide_refs": ["G p.14", "G p.16", "G p.27"],
           "conventions_used": ["PD5", "PD4", "PD6", "D33 (the 0A analogue of the tie-break rule)",
                                "specs/crypto_spec.yaml eligibility.liquidity_sort, eligibility.instrument_id_scheme"],
           "max_contracts": 50,
           "sort_key": "30-day median daily quote volume DESCENDING, then instrument id (`binance_usdm:<SYMBOL>`) ASCENDING by code point; the cut is applied AFTER the tie-break (PD5)",
           "decisions": []}
    for day in DEC_A:
        rk, rows = ranking_from(A_INSTRUMENTS, day)
        ranked = [{"rank": i + 1, "instrument_id": iid_, "median": num(F(m))} for i, (m, iid_) in enumerate(rows)]
        cut_in = [r for r in ranked if r["rank"] <= 50]
        cut_out = [r for r in ranked if r["rank"] > 50]
        # the tie group: every median value shared by 2 or more ranked instruments
        counts = {}
        for r in ranked:
            counts[r["median"]["fraction"]] = counts.get(r["median"]["fraction"], 0) + 1
        tie_values = sorted([f for f, c in counts.items() if c > 1], key=lambda f: -F(f))
        ties = []
        for tv in tie_values:
            grp = [r for r in ranked if r["median"]["fraction"] == tv]
            ties.append({
                "median": num(F(tv)),
                "members_in_code_point_id_order": [r["instrument_id"] for r in grp],
                "ranks": [r["rank"] for r in grp],
                "straddles_the_top_50_cut": bool(grp[0]["rank"] <= 50 < grp[-1]["rank"]),
                "survive_the_cut": [r["instrument_id"] for r in grp if r["rank"] <= 50],
                "cut_by_the_cut": [r["instrument_id"] for r in grp if r["rank"] > 50],
                "derivation": (f"all {len(grp)} instruments have median {F(tv)}; PD5 breaks the tie by instrument id "
                               f"ascending by CODE POINT, giving "
                               + " < ".join(r["instrument_id"] for r in grp)
                               + f"; they therefore occupy ranks {grp[0]['rank']}..{grp[-1]['rank']} and the top-50 cut "
                                 f"keeps {[r['instrument_id'] for r in grp if r['rank'] <= 50]} while cutting "
                                 f"{[r['instrument_id'] for r in grp if r['rank'] > 50]}"),
            })
        # invariance probes
        probes = []
        for absent in ["binance_usdm:NEW89USDT", "binance_usdm:LATEUSDT", "binance_usdm:NOKLINEUSDT"]:
            sub = [x for x in A_INSTRUMENTS if x["instrument_id"] != absent]
            rk2, _ = ranking_from(sub, day)
            same = all(rk2[k] == v for k, v in rk.items() if k != absent)
            probes.append({
                "removed_from_the_input": absent,
                "ranks_of_every_other_ranked_instrument_unchanged": same,
                "absent_at_this_decision_under_the_rule": absent not in rk,
                "derivation": (f"[G p.27]: re-ranking the world without {absent} leaves the rank of every other instrument "
                               f"unchanged ({str(same).lower()}); {absent} is "
                               f"{'absent from' if absent not in rk else 'present in'} the ranking at {day} under the rule "
                               f"(no back-fill, no survivor substitution [G p.13, 14])"),
            })
        rev = list(reversed(A_INSTRUMENTS))
        rk3, _ = ranking_from(rev, day)
        perm_same = rk3 == rk
        out["decisions"].append({
            "decision_day": day,
            "ranked_count": len(ranked),
            "ranked_count_derivation": (f"the ranking covers every instrument that passes the archive-family, observed-history, "
                                        f"liquidity, feature-window, metadata, coverage and PD7 conditions (the cut is the "
                                        f"LAST stage), = {len(ranked)} instruments; {len(ranked)} - 50 = "
                                        f"{len(ranked) - 50} are cut"),
            "cut_at_50": {
                "surviving_count": len(cut_in),
                "cut_count": len(cut_out),
                "cut_ids": [r["instrument_id"] for r in cut_out],
                "derivation": (f"max_contracts = 50 ([G p.35]); ranks 1..50 survive ({len(cut_in)} instruments) and ranks "
                               f"51..{len(ranked)} are excluded with reason outside_top_50 ({len(cut_out)} instruments, "
                               f"PD14: their 30-day median quote volume is NOT zero and IS counted in the excluded-notional "
                               f"series, file 03)"),
            },
            "ties": ties,
            "invariance_probes": probes,
            "permutation_probe": {
                "input_order": "reversed instrument order",
                "identical_ranking": perm_same,
                "derivation": ("PD5's sort key is (median descending, instrument id ascending) and depends on no input order; "
                               "re-running with the instrument list reversed gives the identical rank map "
                               f"({str(perm_same).lower()})"),
            },
            "ranked": ranked,
        })
    return out


# --------------------------------------------------------------------------------------------------------------------
# 03_exclusions_notional_turnover.yaml
# --------------------------------------------------------------------------------------------------------------------
def buildup_03():
    out = {"schema_version": 1, "fixture": "pb2/03_exclusions_notional_turnover",
           "guide_refs": ["G p.7", "G p.14"],
           "conventions_used": ["PD14 v2", "PD15", "PD3", "PD25", "PD26", "specs/crypto_spec.yaml missing_data.excluded_notional, missing_data.rank_turnover"],
           "excluded_notional_definition": ("PD14 v2: per decision, excluded notional = the SUM over instruments failing the starter rule of "
                                            "their 30-day median daily quote volume in USD; an instrument whose median is not computable "
                                            "(pre-listing, incomplete 30-slot window, excluded archive family, no klines) is NOT zero-filled "
                                            "and is reported separately, reason-coded, in the not-computable series"),
           "decisions": []}
    sets = {}
    for day in DEC_A:
        recs, rk, rows = evaluate_all(A_INSTRUMENTS, day)
        elig = sorted(r["instrument_id"] for r in recs if r["eligible"])
        sets[day] = set(elig)
        contrib = []
        total = F(0)
        for r in sorted(recs, key=lambda x: x["instrument_id"]):
            if r["eligible"] or r["not_computable_median"]:
                continue
            m = F(r["liquidity_window"]["median"]["fraction"])
            total += m
            contrib.append({"instrument_id": r["instrument_id"], "primary_reason": r["primary_reason"],
                            "failing_reasons": r["failing_reasons"], "median": r["liquidity_window"]["median"],
                            "derivation": f"contributes its 30-day median {dec_str(m)} (PD14 v2); running total {dec_str(total)}"})
        nc = {}
        for r in recs:
            if r["not_computable_median"] and not r["eligible"]:
                nc.setdefault(r["primary_reason"], []).append(r["instrument_id"])
        nc_reason_kind = {}
        for r in recs:
            if r["not_computable_median"] and not r["eligible"]:
                nc_reason_kind.setdefault(r["not_computable_reason"], []).append(r["instrument_id"])
        out["decisions"].append({
            "decision_day": day,
            "excluded_notional": num(total),
            "excluded_notional_derivation": ("sum of the 30-day median daily quote volumes of the "
                                             f"{len(contrib)} rule-failing instruments with a computable median: "
                                             + " + ".join(dec_str(F(c["median"]["fraction"])) for c in contrib)
                                             + f" = {dec_str(total)}"),
            "excluded_notional_contributions": contrib,
            "not_computable_series": {
                "count": sum(len(v) for v in nc.values()),
                "by_reason_code": {k: sorted(v) for k, v in sorted(nc.items())},
                "by_cause": {k: sorted(v) for k, v in sorted(nc_reason_kind.items())},
                "derivation": ("PD14 v2 / [G p.7]: a median that cannot be computed is NOT zero. "
                               + "; ".join(f"{k}: {len(v)} ({', '.join(sorted(v))})" for k, v in sorted(nc.items()))
                               + f"; total {sum(len(v) for v in nc.values())} instruments, reported separately from the "
                                 f"{len(contrib)}-instrument excluded-notional sum"),
            },
        })
    # PD15 rank turnover between consecutive decisions
    turn = []
    for a, b in zip(DEC_A, DEC_A[1:]):
        ma, mb = sets[a], sets[b]
        sym = sorted(ma ^ mb)
        uni = ma | mb
        tv = F(len(sym), len(uni)) if uni else F(0)
        entered = sorted(mb - ma)
        left = sorted(ma - mb)
        turn.append({
            "from_decision": a, "to_decision": b,
            "membership_prev": sorted(ma), "membership_curr": sorted(mb),
            "symmetric_difference_ids": sym, "entered_ids": entered, "left_ids": left,
            "symmetric_difference_size": len(sym), "union_size": len(uni), "intersection_size": len(ma & mb),
            "rank_turnover": num(tv),
            "derivation": (f"PD15: |M_{b} △ M_{a}| / |M_{b} ∪ M_{a}|. Entering at {b}: {entered or 'none'}; leaving: "
                           f"{left or 'none'}; symmetric difference = {len(sym)}; union = |M_prev| + |M_curr| - "
                           f"|M_prev ∩ M_curr| = {len(ma)} + {len(mb)} - {len(ma & mb)} = {len(uni)}; turnover = "
                           f"{len(sym)}/{len(uni)} = {dec_str(tv)}"),
        })
    out["rank_turnover"] = turn
    return out


# --------------------------------------------------------------------------------------------------------------------
# 04_boundaries.yaml
# --------------------------------------------------------------------------------------------------------------------
def boundary_case(name, claim, values, derivation, status="asserted"):
    return {"case": name, "claim": claim, "status": status, "values": values, "derivation": derivation}


def buildup_04():
    d1, d2, d3 = DEC_A
    r1 = {r["instrument_id"]: r for r in evaluate_all(A_INSTRUMENTS, d1)[0]}
    r2 = {r["instrument_id"]: r for r in evaluate_all(A_INSTRUMENTS, d2)[0]}
    out = {"schema_version": 1, "fixture": "pb2/04_boundaries", "guide_refs": ["G p.14", "G p.35", "G p.17"],
           "conventions_used": ["PD3", "PD4", "PD6", "PD22", "PD23", "D86",
                                "specs/crypto_spec.yaml eligibility.min_observed_days,"
                                " eligibility.median_daily_quote_volume_min, eligibility.liquidity_threshold_boundary,"
                                " bars.usable_daily_bar, bars.zero_volume_day, decision.decision_cutoff"],
           "cases": []}
    C = out["cases"]
    C.append(boundary_case(
        "observed_history_exactly_90_daily_bars_is_eligible",
        "an instrument with exactly 90 complete daily bars at the decision passes the >= 90 rule",
        {"instrument_id": iid("NEW90USDT"), "decision_day": d1, "observed_usable_daily_bars": r1[iid("NEW90USDT")]["observed_usable_daily_bars"],
         "eligible": r1[iid("NEW90USDT")]["eligible"], "primary_reason": r1[iid("NEW90USDT")]["primary_reason"]},
        "first archived bar 2023-11-02, every day 24/24 hours with close 7.00 > 0; days 2023-11-02..2024-01-30 = "
        "(2023-11-02..2023-11-30 = 29) + (2023-12 = 31) + (2024-01-01..2024-01-30 = 30) = 29 + 31 + 30 = 90 >= 90: passes"))
    C.append(boundary_case(
        "observed_history_89_daily_bars_is_not_eligible",
        "89 complete daily bars fails the >= 90 rule; the same instrument passes the next day",
        {"instrument_id": iid("NEW89USDT"), "decision_day": d1, "observed_usable_daily_bars": r1[iid("NEW89USDT")]["observed_usable_daily_bars"],
         "eligible": r1[iid("NEW89USDT")]["eligible"], "primary_reason": r1[iid("NEW89USDT")]["primary_reason"],
         "at_next_decision": {"decision_day": d2, "observed_usable_daily_bars": r2[iid("NEW89USDT")]["observed_usable_daily_bars"],
                              "eligible": r2[iid("NEW89USDT")]["eligible"]}},
        "first archived bar 2023-11-03: at D1 days 2023-11-03..2024-01-30 = 28 + 31 + 30 = 89 < 90 -> below_min_observed_days; "
        "at D2 days 2023-11-03..2024-01-31 = 28 + 31 + 31 = 90 >= 90 -> eligible"))
    C.append(boundary_case(
        "a_23_of_24_hour_day_makes_the_day_unusable",
        "the first day of PART23USDT has 23 hourly bars, so its derived daily bar is unusable (PD23) and the instrument has 89 usable days at D1",
        {"instrument_id": iid("PART23USDT"), "day": "2023-11-02", "hours_present": 23, "hours_required": 24,
         "derived_daily_bar_usable": False, "observed_usable_daily_bars_at_D1": r1[iid("PART23USDT")]["observed_usable_daily_bars"],
         "primary_reason_at_D1": r1[iid("PART23USDT")]["primary_reason"],
         "at_next_decision": {"decision_day": d2, "observed_usable_daily_bars": r2[iid("PART23USDT")]["observed_usable_daily_bars"],
                              "eligible": r2[iid("PART23USDT")]["eligible"]}},
        "PD23: a derived daily bar is usable iff it has a complete 24/24 hourly set and close > 0. 2023-11-02 has hourly "
        "bars 00:00..22:00 only (23 rows, last close_time 2023-11-02T22:59:59.999Z = 1698965999999); days 2023-11-02..2024-01-30 "
        "contain 90 calendar days but only 89 usable daily bars -> below_min_observed_days (+ incomplete_feature_window under the "
        "PD23 'a missing hour is a gap handled by PD3' reading, SCHEMA.md U-B2-3); 2023-11-02..2024-01-31 = 90 usable -> eligible at D2"))
    C.append(boundary_case(
        "median_exactly_10_000_000_passes_inclusive",
        "the inclusive reading (docs/plan_phase0b.md spec ambiguity 2): a 30-day median of exactly $10,000,000 passes; it is then cut by the top-50 rule",
        {"instrument_id": iid("MEDEQUSDT"), "decision_day": d1, "window_first_day": r1[iid("MEDEQUSDT")]["liquidity_window"]["first_day"],
         "window_last_day": r1[iid("MEDEQUSDT")]["liquidity_window"]["last_day"], "usable_slots": 30,
         "fifteenth": num(F(9999990)), "sixteenth": num(F(10000010)), "median": r1[iid("MEDEQUSDT")]["liquidity_window"]["median"],
         "passes_liquidity": r1[iid("MEDEQUSDT")]["liquidity_window"]["passes"],
         "liquidity_code_present": "below_median_daily_quote_volume" in r1[iid("MEDEQUSDT")]["failing_reasons"],
         "primary_reason": r1[iid("MEDEQUSDT")]["primary_reason"]},
        "quote volume alternates 9,999,990 (even calendar-day index) and 10,000,010: the 30 ordered slots are 15 x 9,999,990 and "
        "15 x 10,000,010, so the 15th and 16th values are 9,999,990 and 10,000,010 and the PD4 median = "
        "(9,999,990 + 10,000,010)/2 = 10,000,000 >= 10,000,000 -> passes. 'Above $10 million' in [G p.14] versus the manifest "
        "field `median_daily_quote_volume_min` is spec ambiguity 2; the working choice in specs/crypto_spec.yaml "
        "(`liquidity_threshold_boundary: inclusive_greater_than_or_equal`) is >=. Under an exclusive reading this ONE comparison "
        "flips and MEDEQUSDT would carry below_median_daily_quote_volume instead of outside_top_50"))
    C.append(boundary_case(
        "median_one_cent_below_10_000_000_fails",
        "9,999,999.99 is below the threshold",
        {"instrument_id": iid("MEDBELOWUSDT"), "decision_day": d1,
         "fifteenth": num(F("9999979.98")), "sixteenth": num(F("10000020.00")),
         "median": r1[iid("MEDBELOWUSDT")]["liquidity_window"]["median"], "passes_liquidity": False,
         "primary_reason": r1[iid("MEDBELOWUSDT")]["primary_reason"]},
        "alternating 9,999,979.98 / 10,000,020.00 -> 15 each; PD4 median = (9,999,979.98 + 10,000,020.00)/2 = 19,999,999.98/2 = "
        "9,999,999.99 < 10,000,000 -> below_median_daily_quote_volume"))
    C.append(boundary_case(
        "decision_cutoff_a_bar_closing_exactly_at_the_decision_is_invisible",
        "D86 / PD6: a bar is available at instant t iff close_time < t strictly; an equal close_time is NOT available, one millisecond earlier is",
        {"decision_instant_ms": 1706659200000,
         "last_hour_of_2024_01_30_close_time_ms": 1706659199999,
         "last_hour_available": 1706659199999 < 1706659200000,
         "hypothetical_equal_close_time_ms": 1706659200000,
         "hypothetical_equal_available": 1706659200000 < 1706659200000,
         "hypothetical_one_ms_earlier_available": 1706659199999 < 1706659200000,
         "derived_daily_bar_close_time_2024_01_30_ms": 1706659199999},
        "Binance close_time is the LAST MILLISECOND of the bar (verified: 1h bar closes at :59:59.999). The 2024-01-30 daily bar "
        "derived from hourly bars carries its last hourly bar's close_time 2024-01-30T23:59:59.999Z = 1706659199999, which is "
        "1706659200000 - 1, and 1706659199999 < 1706659200000 so the day is visible at the 2024-01-31T00:00:00.000Z decision. "
        "The equal-to-t case is asserted with a HYPOTHETICAL row (hypothetical_equal_close_time): 1706659200000 < 1706659200000 is "
        "false, so it would be invisible; with this venue's convention such a row does not occur (D86)"))
    C.append(boundary_case(
        "zero_volume_day_is_usable_and_contributes_zero",
        "PD23: a day with 24/24 hourly bars, close > 0 and total quote volume 0 is USABLE, stale with reason no_trade, and its 0 enters the median",
        {"instrument_id": iid("ZEROVOLUSDT"), "day": "2024-01-20", "hours_present": 24, "close": "15.00",
         "daily_quote_volume": "0", "usable": usable(A_BY_ID[iid("ZEROVOLUSDT")], "2024-01-20"),
         "stale_reason_code": "no_trade", "observed_usable_daily_bars_at_D1": r1[iid("ZEROVOLUSDT")]["observed_usable_daily_bars"],
         "median_at_D1": r1[iid("ZEROVOLUSDT")]["liquidity_window"]["median"], "eligible_at_D1": r1[iid("ZEROVOLUSDT")]["eligible"]},
        "the day is a usable slot (24/24 hours, close 15.00 > 0) so the window still has 30 usable slots; the ordered slots are "
        "0 once and 11,952,000 twenty-nine times, so the 15th and 16th values are both 11,952,000 and the median is "
        "(11,952,000 + 11,952,000)/2 = 11,952,000. Missing is never zero [G p.7], but a traded zero volume IS a zero"))
    C.append(boundary_case(
        "close_zero_makes_a_day_unusable",
        "PD23's second clause: close > 0 is required; a zero-price daily bar would be unusable",
        {"hypothetical_daily_bar": {"hours_present": 24, "close": "0.00", "usable": False},
         "occurs_in_this_world": False},
        "PD23 also records `zero_price_bar: never_exists_on_this_venue`; this fixture contains no zero-close day (asserted in "
        "verify_oracle.py), so the clause is exercised by this declared HYPOTHETICAL case only: hours == 24 and close > 0 are "
        "BOTH required, and 0.00 > 0 is false", status="hypothetical"))
    probes = []
    for n in (29, 30, 31):
        vals = [F(i) for i in range(1, n + 1)]
        probes.append({"n_slots": n, "values": "1.." + str(n), "parity": "odd" if n % 2 else "even",
                       "median": num(median_of(vals)), "derivation": median_derivation(vals)})
    out["median_rule_probes"] = {
        "rule": "specs/crypto_spec.yaml eligibility.median_rule (PD4): mean of the two middle ordered values",
        "scope_warning": ("the eligibility liquidity window is FIXED at 30 slots, so it is always an EVEN count and PD4 always takes "
                          "positions 15 and 16 (asserted by the MEDEQUSDT / MEDBELOWUSDT cases above). The 29- and 31-slot probes below "
                          "exercise the odd-count branch of the same rule; they are probes of the median function, NOT eligibility windows "
                          "(SCHEMA.md U-B2-4)"),
        "probes": probes,
    }
    out["positions_and_slots"] = {
        "window_slot_counts": {"2024-01-31": 30, "2024-02-01": 30, "2024-02-02": 30},
        "derivation": ("PD3/PD6: the window at decision t is the 30 UTC days ending at t-1 (the last day whose derived daily bar has "
                       "close_time < t). At D1 2024-01-31 that is 2024-01-01..2024-01-30; at D2 2024-02-01 it is 2024-01-02..2024-01-31; "
                       "at D3 2024-02-02 it is 2024-01-03..2024-02-01. Each window is 30 consecutive days, hence an even count"),
    }
    return out


# --------------------------------------------------------------------------------------------------------------------
# 05_suspension_and_stops.yaml
# --------------------------------------------------------------------------------------------------------------------
BOOK = [
    {"instrument_id": iid("S01USDT"), "signed_quantity": "20", "entry_price": "95.00"},
    {"instrument_id": iid("S05USDT"), "signed_quantity": "-10", "entry_price": "60.00"},
    {"instrument_id": iid("S12USDT"), "signed_quantity": "5", "entry_price": "200.00"},
]
STARTING_EQUITY = F(1000000)


def markup(book, instruments, day):
    rows = []
    by = {r["instrument_id"]: r for r in instruments}
    for pos in book:
        inst = by[pos["instrument_id"]]
        mark = None
        for d in sorted([x for x in CAL_B if x < day], reverse=True):
            if usable(inst, d):
                mark = close_spec(inst["daily_close"], d)
                mark_day = d
                break
        q = F(pos["signed_quantity"])
        rows.append({"instrument_id": pos["instrument_id"], "signed_quantity": pos["signed_quantity"],
                     "entry_price": pos["entry_price"], "mark_day": mark_day, "mark_price": num(mark),
                     "mark_value": num(q * mark),
                     "derivation": f"{pos['signed_quantity']} x {dec_str(mark)} = {dec_str(q * mark)}; mark is the close of the "
                                   f"last usable daily bar with close_time < {day}T00:00:00.000Z, i.e. {mark_day}"})
    return rows


def buildup_05():
    out = {"schema_version": 1, "fixture": "pb2/05_suspension_and_stops",
           "guide_refs": ["G p.8", "G p.14"],
           "conventions_used": ["[G p.14] fewer than 20 qualifying contracts", "PD17", "PD22", "PD3", "PD6",
                                "specs/crypto_spec.yaml eligibility.min_qualifying_contracts,"
                                " eligibility.below_min_qualifying_action, baselines.trend_warmup,"
                                " baselines.incomplete_signal_window_action"],
           "min_20_suspension": {
               "rule": "[G p.14]: if fewer than 20 contracts qualify, suspend the cross-sectional benchmark for that decision; "
                       "single-instrument trend tests may continue; define what happens to existing holdings separately from whether "
                       "new positions can be opened",
               "min_qualifying_contracts": 20,
               "decisions": []},
           "pd22_warmup": {"rule": "PD22: a baseline's signal window that is not fully present leaves the instrument SKIPPED for that "
                                   "decision, not ineligible; it stays in the eligible universe and in the benchmark",
                           "trend_warmup": "90 returns require 91 closes in complete daily bars",
                           "xsmom_warmup": "30 returns require 31 closes",
                           "decisions": []},
           "pd17_entry_stops": {"rule": "PD17: with no delisting-notice feed, new entries stop at the first decision where the instrument "
                                        "fails the PD3 completeness rule (the earliest observable point); conservative and disclosed",
                                "stops": []},
           }
    # --- scenario B: the min-20 suspension
    for day in DEC_B:
        recs, rk, rows = evaluate_all(B_INSTRUMENTS, day)
        qualifying = [r["instrument_id"] for r in recs if r["eligible"]]
        suspended = len(qualifying) < 20
        marks = markup(BOOK, B_INSTRUMENTS, day)
        cost_basis = sum(F(p["signed_quantity"]) * F(p["entry_price"]) for p in BOOK)
        cash = STARTING_EQUITY - cost_basis
        mv = sum(F(m["mark_value"]["fraction"]) for m in marks)
        equity = cash + mv
        out["min_20_suspension"]["decisions"].append({
            "decision_day": day,
            "qualifying_count": len(qualifying),
            "qualifying_ids": sorted(qualifying),
            "suspended": suspended,
            "cross_sectional_benchmark": {
                "status": "suspended" if suspended else "active",
                "reason": ("fewer_than_min_qualifying_contracts" if suspended else None),
                "derivation": (f"min_qualifying_contracts = 20 ([G p.14]); {len(qualifying)} contracts qualify at {day}; "
                               f"{len(qualifying)} < 20 is {str(suspended).lower()} -> the cross-sectional benchmark is "
                               f"{'SUSPENDED for this decision' if suspended else 'available'}"),
            },
            "single_instrument_trend": {
                "status": "continues",
                "derivation": "[G p.14]: 'single-instrument trend tests may continue'; the suspension is scoped to the "
                              "cross-sectional benchmark only. Whether the trend book runs is NOT decided by this fixture "
                              "(SCHEMA.md U-B2-5)",
            },
            "existing_holdings": {
                "reported_separately": True,
                "unchanged_by_the_suspension": True,
                "positions": marks,
                "cash_usd": num(cash),
                "market_value_usd": num(mv),
                "equity_usd": num(equity),
                "derivation": ("[G p.14]: 'Define what happens to existing holdings separately from whether new positions can be "
                               "opened'. The fixture asserts only the SEPARATION and that the suspension does not alter the "
                               "reported book: cost basis = 20 x 95.00 + (-10) x 60.00 + 5 x 200.00 = 1,900 - 600 + 1,000 = 2,300; "
                               f"cash = 1,000,000 - 2,300 = {dec_str(cash)}; market value = "
                               + " + ".join(f"{m['mark_value']['decimal']}" for m in marks)
                               + f" = {dec_str(mv)}; equity = cash + market value = {dec_str(cash)} + {dec_str(mv)} = {dec_str(equity)}; "
                                 "unrealized = market value - cost basis = "
                               f"{dec_str(mv - cost_basis)} and equity - starting equity = {dec_str(equity - STARTING_EQUITY)} agree"),
            },
            "new_positions": {
                "decided_separately": True,
                "status": "not_decided_by_this_fixture",
                "derivation": "[G p.14] requires the two questions to be answered separately; this fixture does not invent the policy "
                              "(SCHEMA.md U-B2-5)",
            },
            "records": recs,
        })
    # --- PD22 warm-up / skip counts, scenario A
    for day in DEC_A:
        recs = evaluate_all(A_INSTRUMENTS, day)[0]
        elig = [r for r in recs if r["eligible"]]
        skipped_trend = sorted(r["instrument_id"] for r in elig if r["observed_usable_daily_bars"] < 91)
        skipped_xsmom = sorted(r["instrument_id"] for r in elig if r["observed_usable_daily_bars"] < 31)
        out["pd22_warmup"]["decisions"].append({
            "decision_day": day,
            "eligible_count": len(elig),
            "trend_signal_skipped_count": len(skipped_trend),
            "trend_signal_skipped_ids": skipped_trend,
            "trend_signal_starts_count": len(elig) - len(skipped_trend),
            "xsmom_signal_skipped_count": len(skipped_xsmom),
            "xsmom_signal_skipped_ids": skipped_xsmom,
            "derivation": (f"PD22: 90 returns need 91 closes, so an eligible instrument with fewer than 91 complete daily bars is "
                           f"SKIPPED for that trend decision, not excluded; at {day} the eligible set has {len(elig)} members and "
                           f"{len(skipped_trend)} have fewer than 91 usable daily bars ({skipped_trend or 'none'}); they stay in the "
                           f"eligible universe and in the [G p.15] benchmark membership (PD18 lags one decision). xsmom needs 31 closes: "
                           f"{len(skipped_xsmom)} skipped ({skipped_xsmom or 'none'})"),
        })
    # --- PD17 entry stops
    prev = None
    stop_count = 0
    for day in DEC_A:
        recs = {r["instrument_id"]: r for r in evaluate_all(A_INSTRUMENTS, day)[0]}
        if prev is not None:
            for iid_ in sorted(set(prev) - set(k for k, v in recs.items() if v["eligible"])):
                if "incomplete_feature_window" in recs[iid_]["failing_reasons"]:
                    stop_count += 1
                    out["pd17_entry_stops"]["stops"].append({
                        "instrument_id": iid_,
                        "stop_decision_day": day,
                        "eligible_at_previous_decision": True,
                        "failing_reasons": recs[iid_]["failing_reasons"],
                        "primary_reason": recs[iid_]["primary_reason"],
                        "derivation": (f"{iid_} passes every condition at the previous decision and fails the PD3 completeness rule "
                                       f"at {day}; PD17 therefore stops new entries for it at {day} (the earliest observable point; a "
                                       f"notice-based rule could have stopped them no earlier)"),
                    })
        prev = [k for k, v in recs.items() if v["eligible"]]
    out["pd17_entry_stops"]["count"] = stop_count
    out["pd17_entry_stops"]["count_derivation"] = (f"number of (instrument, decision) pairs whose entries stop at the first PD3 failure "
                                                   f"inside the fixture's decision sequence = {stop_count}")
    return out


# --------------------------------------------------------------------------------------------------------------------
# 06_families_and_coverage.yaml
# --------------------------------------------------------------------------------------------------------------------
DATED_RE = re.compile(r"^(?P<base>[A-Z0-9]+)(?P<quote>USDT|USDC|BUSD)_(?P<yymmdd>\d{6})$")


def classify_family(symbol: str) -> dict:
    m = DATED_RE.match(symbol)
    if symbol.endswith("SETTLEDSETTLED"):
        return {"family": "settled_artifact", "code": SETTLED_CODE, "evidence": "the symbol ends in SETTLEDSETTLED"}
    if symbol.endswith("SETTLED"):
        return {"family": "settled_artifact", "code": SETTLED_CODE, "evidence": "the symbol ends in SETTLED"}
    if m:
        return {"family": "dated_delivery", "code": "not_perpetual_dated_delivery",
                "evidence": f"matches BASEQUOTE_YYMMDD: base {m.group('base')}, quote {m.group('quote')}, delivery date 20{m.group('yymmdd')[:2]}-{m.group('yymmdd')[2:4]}-{m.group('yymmdd')[4:]}"}
    return {"family": "perpetual", "code": None, "evidence": "plain symbol: neither a dated-delivery pattern nor a *SETTLED* artifact"}


def buildup_06():
    fam = []
    for inst in A_INSTRUMENTS:
        c = classify_family(inst["symbol"])
        assert c["family"] == inst["archive_family"], (inst["symbol"], c, inst["archive_family"])
        first = None
        last = None
        if inst["first_bar_day"]:
            ds = [d for d in CAL_A if has_row(inst, d)]
            first, last = (ds[0], ds[-1]) if ds else (None, None)
        fam.append({"instrument_id": inst["instrument_id"], "symbol": inst["symbol"],
                    "declared_archive_family": inst["archive_family"],
                    "classified_family": c["family"], "reason_code": c["code"], "evidence": c["evidence"],
                    "first_archived_bar_day": first, "last_archived_bar_day": last,
                    "derivation": (f"PD25 classifies the archive directory {inst['symbol']}: {c['evidence']} -> family "
                                   f"{c['family']}"
                                   + (f", reason code {c['code']}" if c["code"] else " (eligible for the perpetual universe) ")),
                    })
    counts = {}
    for f in fam:
        counts[f["classified_family"]] = counts.get(f["classified_family"], 0) + 1
    # the continuity rule
    plain = iid("AERGOUSDT")
    settled = iid("AERGOUSDTSETTLED")
    p_rows = {d for d in CAL_A if has_row(A_BY_ID[plain], d)}
    s_rows = {d for d in CAL_A if has_row(A_BY_ID[settled], d)}
    overlap = sorted(p_rows & s_rows)
    continuity = {
        "rule": ("PD25 / [G p.14]: the plain-symbol directory and any *SETTLED* directory of the same instrument are NEVER "
                 "concatenated; token renames, symbol reuse and migrations create a new economic instrument and require proven "
                 "continuity and a quantity adjustment before any merge"),
        "plain_instrument_id": plain,
        "settled_instrument_id": settled,
        "doubled_instrument_id": iid("AERGOUSDTSETTLEDSETTLED"),
        "rows_on_the_same_days": len(overlap),
        "plain_directory_days": num(F(len(p_rows))),
        "settled_directory_days": num(F(len(s_rows))),
        "shared_days": num(F(len(overlap))),
        "same_days_example": overlap[:3],
        "distinct_instrument_ids": plain != settled,
        "concatenated": False,
        "derivation": (f"both directories carry rows on the same {len(overlap)} days of the fixture calendar (for example "
                       f"{overlap[:3]}), so concatenating them would double-count every one of those days and produce a single "
                       f"instrument with {len(p_rows)} + {len(s_rows)} bars where {len(p_rows)} exist; the two are separate "
                       f"instrument ids ({plain}, {settled}) and the *SETTLEDSETTLED* artifact is a third"),
    }
    # PD7: structural assertions + the conditional list cases
    pd7_cases = []
    for inst in A_INSTRUMENTS:
        if inst["archive_family"] != "perpetual":
            continue
        base = base_asset(inst)
        lt_pattern = leveraged_token_by_pattern(inst)
        thousand = base.startswith("1000")
        sc = stablecoin_underlying(inst)
        binding = "unconditional"
        if thousand:
            binding = "unconditional (PD7 `thousand_x_prefix_rule` is frozen in specs/crypto_spec.yaml)"
        elif lt_pattern:
            binding = "conditional: binds only once the frozen leveraged-token pattern list matches this name"
        elif sc:
            binding = "conditional: binds only once the frozen stablecoin-underlying list contains this base asset"
        pd7_cases.append({
            "instrument_id": inst["instrument_id"], "base_asset": base, "quote_asset": inst["quote_asset"],
            "contract_multiplier": inst["multiplier"],
            "stablecoin_underlying": sc, "leveraged_token": lt_pattern,
            "thousand_x_prefix": thousand,
            "classification": ("denomination_scaling" if thousand else
                               ("leveraged_token" if lt_pattern else ("stablecoin_underlying" if sc else "ordinary_perpetual"))),
            "binding": binding,
            "derivation": (f"base asset {base}: leading-1000 rule -> denomination scaling with multiplier {inst['multiplier']}, "
                           f"stablecoin-underlying match -> {str(sc).lower()}, frozen leveraged-token pattern match -> "
                           f"{str(lt_pattern).lower()}"),
        })
    thousand_cases = [c for c in pd7_cases if c["thousand_x_prefix"]]
    conditional = {
        "input_parameter_status": PD7_INPUTS,
        "instances_using_the_default_lists": {
            "stablecoin_underlying_list": PD7_INPUTS["default_stablecoin_underlying_list"],
            "leveraged_token_name_pattern_list": PD7_INPUTS["default_leveraged_token_name_pattern_list"],
        },
        "thousand_x_assertions": {
            "rule": PD7_INPUTS["thousand_x_prefix_rule"],
            "binding": "unconditional",
            "cases": [{"instrument_id": c["instrument_id"], "base_asset": c["base_asset"],
                       "leveraged_token": c["leveraged_token"], "classification": c["classification"],
                       "derivation": c["derivation"]} for c in thousand_cases],
            "assertion": ("a 1000X-prefixed symbol is NEVER classified as a leveraged token: "
                          + ", ".join(f"{c['instrument_id']} -> leveraged_token = {str(c['leveraged_token']).lower()}"
                                      for c in thousand_cases)),
        },
        "conditional_assertions": {
            "stablecoin_underlying": {
                "binding": "conditional on specs/crypto_spec.yaml unresolved.stablecoin_underlying_list",
                "required_for_the_default_case_to_hold": [f"{c['base_asset']} in the frozen list"
                                                          for c in pd7_cases if c["stablecoin_underlying"]],
                "cases": [c for c in pd7_cases if c["stablecoin_underlying"]],
                "if_the_list_omits_a_base_asset": ("that instrument stops carrying code stablecoin_underlying; it then continues "
                                                   "through the remaining stages of the PROPOSED_PLAN_TEXT_ORDER and its outcome is "
                                                   "whatever those stages give (USDCUSDT and TUSDUSDT would both be ELIGIBLE in the "
                                                   "world of this fixture, since both otherwise pass every condition)"),
            },
            "leveraged_token": {
                "binding": "conditional on specs/crypto_spec.yaml unresolved.leveraged_token_pattern_list",
                "required_for_the_default_case_to_hold": sorted({c["base_asset"] + "USDT" for c in pd7_cases if c["leveraged_token"]}),
                "cases": [c for c in pd7_cases if c["leveraged_token"]],
                "if_the_list_omits_a_name": ("that instrument stops carrying code leveraged_token; BTCUPUSDT, ETHDOWNUSDT and "
                                             "ADADOWNUSDT then continue through the remaining stages: BTCUPUSDT and ETHDOWNUSDT would "
                                             "be ELIGIBLE, ADADOWNUSDT would keep below_median_daily_quote_volume"),
            },
        },
    }
    coverage = []
    for inst in A_INSTRUMENTS:
        ds = [d for d in CAL_A if has_row(inst, d)]
        bad = [d for d in ds if not usable(inst, d)]
        coverage.append({"instrument_id": inst["instrument_id"],
                         "klines": inst["coverage"]["klines"], "marks": inst["coverage"]["marks"],
                         "funding": inst["coverage"]["funding"],
                         "first_bar_day": ds[0] if ds else None, "last_bar_day": ds[-1] if ds else None,
                         "bar_count": len(ds), "unusable_days": bad,
                         "declared_absent_days": sorted(inst["absent_days"]),
                         "derivation": (f"source-by-instrument matrix [G p.13]: klines {inst['coverage']['klines']} "
                                        f"({len(ds)} daily rows), markPriceKlines {inst['coverage']['marks']}, fundingRate "
                                        f"{inst['coverage']['funding']}; unusable days {bad or 'none'}"),
                         })
    return {
        "schema_version": 1, "fixture": "pb2/06_families_and_coverage",
        "guide_refs": ["G p.13", "G p.14"],
        "conventions_used": ["PD7", "PD23", "PD25", "PD26", "D87", "specs/crypto_spec.yaml eligibility.symbol_family_classification,"
                             " eligibility.stablecoin_underlying_exclusion, eligibility.leveraged_token_exclusion,"
                             " eligibility.thousand_x_prefix_rule, eligibility.archive_settled_artifact_reason,"
                             " eligibility.not_perpetual_dated_delivery_reason, missing_data.reason_codes"],
        "world_counts_note": ("the REAL archive holds 52 dated-delivery directories and 17 *SETTLED* artifacts (one doubled), verified "
                              "2026-10-11 (plan facts table, D87). This synthetic world contains a REDUCED set: it is built to exercise "
                              "the classification, not to reproduce the real archive counts. The published counts below are asserted "
                              "against the fixture world only."),
        "family_classification": fam,
        "family_counts": dict(sorted(counts.items())),
        "family_counts_derivation": "; ".join(f"{k}: {v}" for k, v in sorted(counts.items()))
                                    + f"; total {sum(counts.values())} = the number of instruments in scenario A",
        "dated_delivery_pattern": {"regex": r"^(?P<base>[A-Z0-9]+)(?P<quote>USDT|USDC|BUSD)_(?P<yymmdd>\d{6})$",
                                   "source": "PD25 / D87: BASEQUOTE_YYMMDD",
                                   "matches_in_this_world": sorted(i["symbol"] for i in A_INSTRUMENTS
                                                                   if classify_family(i["symbol"])["family"] == "dated_delivery")},
        "settled_pattern": {"rule": "the directory symbol ends in SETTLED or SETTLEDSETTLED",
                            "source": "PD25 / D87",
                            "matches_in_this_world": sorted(i["symbol"] for i in A_INSTRUMENTS
                                                            if classify_family(i["symbol"])["family"] == "settled_artifact")},
        "never_concatenate_similarly_named_histories": continuity,
        "pd7": {"rule": ("PD7: frozen base-asset list of stablecoins excluded as underlyings; leveraged-token products detected from "
                         "the venue's leveraged-token symbol family plus a frozen name-pattern list; a 1000X-style prefix is "
                         "denomination scaling (multiplier), never a leveraged token"),
                "parameterisation": conditional,
                "cases": pd7_cases},
        "coverage_matrix": coverage,
    }


# --------------------------------------------------------------------------------------------------------------------
# 00_inputs.yaml
# --------------------------------------------------------------------------------------------------------------------
CSV_COLS_A = ["instrument_id", "symbol", "day", "close", "quote_volume", "hours"]
CSV_COLS_PROBE = ["probe", "instrument_id", "open_time_ms", "close_time_ms", "close", "quote_volume", "hypothetical"]


def buildup_00():
    return {
        "schema_version": 1,
        "fixture": "pb2/00_inputs",
        "guide_refs": ["G p.7", "G p.8", "G p.13", "G p.14", "G p.27", "G p.34", "G p.35"],
        "conventions_used": (
            ["PD1", "PD2", "PD3", "PD4", "PD5", "PD6", "PD7", "PD8", "PD14", "PD15", "PD17", "PD22", "PD23", "PD25", "PD26", "PD28",
             "D86", "D87", "D88",
             "docs/plan_phase0b.md PB2 (instrument master, symbol-family classification, valid instrument metadata, the frozen starter"
             " eligibility rule, table contracts, no retroactive exclusion, fewer than 20 qualifying contracts, gaps/outages/disappearing"
             " contracts, universe audit output)"]
            + [f"specs/crypto_spec.yaml {p}" for p in [
                "metadata.status", "venue.contract_family_in_scope", "venue.inverse_contracts",
                "acquisition.per_file_schema_detection", "acquisition.timestamp_unit_detection",
                "bars.bar_semantics", "bars.close_time_convention", "bars.derived_daily_bar",
                "bars.usable_daily_bar", "bars.zero_volume_day", "bars.zero_price_bar",
                "decision.decision", "decision.decision_cutoff", "decision.funding_settlement_mark_bar",
                "eligibility.min_observed_days", "eligibility.observed_history_unit",
                "eligibility.liquidity_window_days", "eligibility.median_daily_quote_volume_min",
                "eligibility.liquidity_threshold_boundary", "eligibility.max_contracts",
                "eligibility.min_qualifying_contracts", "eligibility.below_min_qualifying_action",
                "eligibility.complete_feature_windows", "eligibility.median_rule", "eligibility.liquidity_sort",
                "eligibility.instrument_id_scheme", "eligibility.stablecoin_underlying_exclusion",
                "eligibility.leveraged_token_exclusion", "eligibility.thousand_x_prefix_rule",
                "eligibility.symbol_family_classification", "eligibility.not_perpetual_dated_delivery_reason",
                "eligibility.archive_settled_artifact_reason", "eligibility.never_concatenate_similarly_named_histories",
                "eligibility.mark_and_funding_coverage_condition", "eligibility.coverage_missing_reason",
                "eligibility.current_specs_applied_to_history_flag", "eligibility.valid_instrument_metadata_fields",
                "eligibility.missing_metadata_field_action", "eligibility.no_retroactive_exclusion",
                "eligibility.delisting_entry_stop", "eligibility.exclusion_reason_codes",
                "eligibility.membership_log", "risk.quote_currency_convention",
                "missing_data.reason_codes", "missing_data.missing_is_zero", "missing_data.excluded_notional",
                "missing_data.rank_turnover", "missing_data.bias_diagnostic",
                "baselines.trend_warmup", "baselines.xsmom_lookback_days", "baselines.incomplete_signal_window_action",
                "comparators.venue_benchmark_membership"]]),
        "spec_status_at_authoring": {
            "path": "specs/crypto_spec.yaml",
            "status": "DRAFT_v1",
            "note": ("the spec's status at authoring, kept as the historical record -- the value stays DRAFT_v1 "
                     "(the E7 convention: authoring-time records stay historically true). The spec froze later the "
                     "same day as FROZEN_v1 (D105) and became FROZEN_v3 with the v2 + v3 additive amendments, which "
                     "changed no value this fixture quotes; a real-data run refuses any status other than FROZEN_v3. "
                     "The values this fixture needs are frozen rows (PD-frozen or [G]); of the four rows that were "
                     "`unresolved` at authoring and touch this fixture, dates.sample_* and the two PD7 lists now "
                     "carry values in the spec (D105, v2) and unresolved.spot_fallback_decision is still unresolved "
                     "-- see SCHEMA.md U-B2-2."),
            "unresolved_rows_that_touch_this_fixture": ["unresolved.stablecoin_underlying_list",
                                                        "unresolved.leveraged_token_pattern_list",
                                                        "dates.sample_start_utc", "dates.sample_end_utc",
                                                        "dates.coverage_summary_dates"],
        },
        "frozen_parameters_used": {
            "min_observed_days": int(SPEC["min_observed_days"]),
            "observed_history_unit": "complete_daily_bars",
            "liquidity_window_days": int(SPEC["liquidity_window_days"]),
            "median_daily_quote_volume_min": int(SPEC["median_daily_quote_volume_min"]),
            "liquidity_threshold_boundary": SPEC["liquidity_threshold_boundary"],
            "max_contracts": int(SPEC["max_contracts"]),
            "min_qualifying_contracts": int(SPEC["min_qualifying_contracts"]),
            "median_rule": SPEC["median_rule"],
            "instrument_id_scheme": SPEC["instrument_id_scheme"],
            "decision": "daily_00_UTC",
            "decision_cutoff": "close_time_strictly_before_the_decision_instant",
            "usable_daily_bar": "complete_24_of_24_hourly_set_and_positive_close",
            "zero_volume_day": "stale_with_reason_no_trade_its_return_counts_as_a_genuine_zero_in_the_signal",
            "trend_warmup_closes": int(SPEC["trend_warmup_closes"]),
            "xsmom_warmup_closes": int(SPEC["xsmom_warmup_closes"]),
            "source": "specs/crypto_spec.yaml (every value is a frozen or [G]-cited row of that file); restated here for convenience only",
        },
        "attribution_order_proposed_plan_text_order": {
            "stages": ORDER_NAMES,
            "codes": {name: code for name, code in ORDER},
            "secondary_codes": {SETTLED_CODE: "emitted by the archive_family stage for *SETTLED* directories"},
            "status": "PROPOSED_BY_THIS_FIXTURE (SCHEMA.md U-B2-1)",
            "source": ("the order in which docs/plan_phase0b.md PB2 and [G p.14] LIST the conditions: PD25 family, [G p.14] '>= 90 days "
                       "of observed history', '30-day trailing median daily quote volume above $10 million', 'complete required "
                       "feature windows', 'valid instrument metadata', PD26 coverage, PD7 stablecoin / leveraged-token, then the "
                       "top-50 cut AFTER the PD5 tie-break"),
            "rule": "the FIRST failing condition in this order is the primary reason; EVERY failing condition is listed",
        },
        "pd7_parameters": PD7_INPUTS,
        "calendars": {
            "scenario_a": {
                "first_day": CAL_A_FIRST, "last_day": CAL_A_LAST, "day_count": len(CAL_A),
                "decision_dates": DEC_A,
                "decision_times": [d + "T00:00:00.000Z" for d in DEC_A],
                "information_cutoff_days": [(D(d) - dt.timedelta(days=1)).isoformat() for d in DEC_A],
                "liquidity_windows": [{"decision_day": d, "first_day": window_days((D(d) - dt.timedelta(days=1)).isoformat())[0],
                                       "last_day": window_days((D(d) - dt.timedelta(days=1)).isoformat())[-1], "slots": 30}
                                      for d in DEC_A],
                "day_kind": "every day is a UTC daily decision at 00:00; there are no exchange holidays on this venue (crypto trades 7 days a week)",
            },
            "scenario_b": {
                "first_day": CAL_B_FIRST, "last_day": CAL_B_LAST, "day_count": len(CAL_B),
                "decision_dates": DEC_B,
                "decision_times": [d + "T00:00:00.000Z" for d in DEC_B],
                "information_cutoff_days": [(D(d) - dt.timedelta(days=1)).isoformat() for d in DEC_B],
                "liquidity_windows": [{"decision_day": d, "first_day": window_days((D(d) - dt.timedelta(days=1)).isoformat())[0],
                                       "last_day": window_days((D(d) - dt.timedelta(days=1)).isoformat())[-1], "slots": 30}
                                      for d in DEC_B],
            },
        },
        "bars_daily_file": {
            "path": "bars_daily.csv",
            "scenario": "scenario_a",
            "columns": CSV_COLS_A,
            "row_count": None,   # filled in main()
            "rules": [
                "one row per instrument and UTC day on which the instrument has at least one hourly bar; a day with no bar has NO row",
                "close: the derived daily close in quote-currency units, a decimal STRING (load with Fraction/Decimal, never float)",
                "quote_volume: the derived daily quote volume in quote-currency units, a decimal STRING; it is the sum of the day's hourly quote volumes, so a 23-hour day carries 23 hours' worth",
                "hours: the number of hourly bars present in that UTC day, 1..24; the derived daily bar is USABLE iff hours == 24 and close > 0 (PD23)",
                "days before an instrument's first_bar_day are pre_listing, not a gap; days listed in absent_days have no row and carry the declared reason code",
                "quote volumes are compared at par across USDT- and USDC-margined contracts (PD28): 1 USDC = 1 USDT, convention disclosed",
            ],
        },
        "bars_daily_scenario_b_file": {
            "path": "bars_daily_scenario_b.csv", "scenario": "scenario_b", "columns": CSV_COLS_A,
            "row_count": None,
            "rules": ["same rules as bars_daily.csv, for the second scenario world (the min-20 suspension)"],
        },
        "bars_hourly_probe_file": {
            "path": "bars_hourly_probe.csv",
            "columns": CSV_COLS_PROBE,
            "row_count": None,
            "rules": [
                "real hourly rows are provided ONLY for the days whose hourly structure is asserted (the 24/24 rule, the D86 boundary, the zero-volume day); minutes are not needed and are not provided",
                "open_time_ms / close_time_ms are integer milliseconds since the Unix epoch; close_time is the LAST millisecond of the hour (D86), i.e. open_time + 3,599,999",
                "hypothetical = true marks a row the venue does not produce; it exists only to assert the strict inequality of D86",
                "a 1h bar covers [open_time, close_time] with close_time = open_time + 3599999; a bar is available at instant t iff close_time < t",
            ],
        },
        "hourly_probes": PROBES,
        "instruments_scenario_a": A_INSTRUMENTS,
        "instruments_scenario_b": B_INSTRUMENTS,
        "scenario_b_existing_book": {
            "starting_equity_usd": "1000000",
            "positions": BOOK,
            "note": ("the book that exists when the cross-sectional benchmark is suspended; [G p.14] requires what happens to existing "
                     "holdings to be defined separately from whether new positions can be opened"),
        },
        "instrument_families": {
            "perpetual": "plain symbol, no `_YYMMDD` suffix, no SETTLED suffix (PD25)",
            "dated_delivery": "BASEQUOTE_YYMMDD (PD25, D87)",
            "settled_artifact": "directory symbol ends in SETTLED or SETTLEDSETTLED (PD25, D87; the real archive contains AERGOUSDTSETTLEDSETTLED)",
        },
        "anchors": {
            "note": ("planned counts written as independent literals so a silent edit of the world is caught; all are re-derived in "
                     "verify_oracle.py from the instrument table, not read from the expected-value files"),
            "instruments_scenario_a": len(A_INSTRUMENTS),
            "instruments_scenario_b": len(B_INSTRUMENTS),
            "daily_rows_scenario_a": None,
            "daily_rows_scenario_b": None,
            "hourly_probe_rows": None,
        },
    }


# --------------------------------------------------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------------------------------------------------
def main():
    rows_a = all_bars(A_INSTRUMENTS, CAL_A)
    rows_b = all_bars(B_INSTRUMENTS, CAL_B)
    rows_p = probe_rows()
    write_csv("bars_daily.csv", rows_a, CSV_COLS_A)
    write_csv("bars_daily_scenario_b.csv", rows_b, CSV_COLS_A)
    write_csv("bars_hourly_probe.csv", rows_p, CSV_COLS_PROBE)

    i00 = buildup_00()
    i00["bars_daily_file"]["row_count"] = len(rows_a)
    i00["bars_daily_scenario_b_file"]["row_count"] = len(rows_b)
    i00["bars_hourly_probe_file"]["row_count"] = len(rows_p)
    i00["anchors"]["daily_rows_scenario_a"] = len(rows_a)
    i00["anchors"]["daily_rows_scenario_b"] = len(rows_b)
    i00["anchors"]["hourly_probe_rows"] = len(rows_p)
    write_yaml("00_inputs.yaml", "the world, the frozen parameters used and the PD7 input parameters", i00)

    d01 = buildup_01()
    write_yaml("01_eligibility.yaml", "per decision: the eligibility set, every record with the primary reason and ALL failing reasons", d01)
    d02 = buildup_02()
    write_yaml("02_top50_and_ties.yaml", "the lagged-liquidity ranking, the top-50 cut, the boundary tie and the invariance probes", d02)
    d03 = buildup_03()
    write_yaml("03_exclusions_notional_turnover.yaml", "excluded notional, the not-computable series and rank turnover", d03)
    d04 = buildup_04()
    write_yaml("04_boundaries.yaml", "the boundary cases as their own file", d04)
    d05 = buildup_05()
    write_yaml("05_suspension_and_stops.yaml", "the min-20 suspension, the PD22 warm-up skips and the PD17 entry stops", d05)
    d06 = buildup_06()
    write_yaml("06_families_and_coverage.yaml", "symbol families, the PD7 structure and the coverage matrix", d06)

    print(f"bars_daily.csv rows: {len(rows_a)}   bars_daily_scenario_b.csv rows: {len(rows_b)}   bars_hourly_probe.csv rows: {len(rows_p)}")
    for dec in d01["decisions"]:
        c = dec["counts"]
        print(f"  {dec['decision_day']}: eligible {c['eligible']}/{c['instruments_screened']}  "
              f"ranked-before-cut {c['candidates_passing_every_condition_before_the_top_50_cut']}  "
              f"cut {c['excluded_by_the_top_50_cut']}  not-computable {c['not_computable_median_count']}")
    for dec in d03["decisions"]:
        print(f"  {dec['decision_day']}: excluded notional {dec['excluded_notional']['decimal']}")
    for t in d03["rank_turnover"]:
        print(f"  turnover {t['from_decision']} -> {t['to_decision']}: {t['rank_turnover']['decimal']} "
              f"({t['symmetric_difference_size']}/{t['union_size']})")
    for dec in d05["min_20_suspension"]["decisions"]:
        print(f"  {dec['decision_day']}: qualifying {dec['qualifying_count']} suspended {dec['suspended']} "
              f"equity {dec['existing_holdings']['equity_usd']['decimal']}")
    for dec in d05["pd22_warmup"]["decisions"]:
        print(f"  {dec['decision_day']}: trend skipped {dec['trend_signal_skipped_count']} "
              f"({dec['trend_signal_skipped_ids']})")
    print(f"  pd17 entry stops: {d05['pd17_entry_stops']['count']}")
    print("written: 00..06, bars_daily.csv, bars_daily_scenario_b.csv, bars_hourly_probe.csv")


if __name__ == "__main__":
    main()
