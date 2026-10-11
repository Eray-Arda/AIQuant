#!/usr/bin/env python3
"""WP12 hand-fixture generator (reconciliation packet, Gate A3 [G p.12]).

Writes 00_inputs.yaml .. 07_units.yaml.  Usage: python3 build_fixture.py [outdir]
(default: the directory of this file).  Deterministic: two runs give byte-identical files.
Nothing under src/ is imported or read; all data is fictional and all numbers are exact
Fractions (or the exact square of a rational).

The frozen readings are the controller-frozen defaults of the WP12 brief; each carries the
label "proposed default -- frozen by controller, user review pending".
"""

from __future__ import annotations

import os
import random
import sys
from decimal import ROUND_HALF_EVEN, Decimal
from fractions import Fraction

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else HERE
PHRASE = "proposed default — frozen by controller, user review pending"
REASONS = [
    "pre_listing",
    "no_trade",
    "outage",
    "late_publication",
    "schema_error",
    "terminated",
    "unknown",
]


# ---------------------------------------------------------------- number encoding
def _perfect_square(v: Fraction):
    from math import isqrt

    n, d = v.numerator, v.denominator
    rn, rd = isqrt(n), isqrt(d)
    if rn * rn == n and rd * rd == d:
        return Fraction(rn, rd)
    return None


def _div_dec(n, d, prec):
    from decimal import localcontext

    with localcontext() as ctx:
        ctx.prec = prec
        ctx.rounding = ROUND_HALF_EVEN
        return Decimal(n) / Decimal(d)


def num(v: Fraction) -> dict:
    """Exact rational record {fraction, decimal, decimal_is_exact}."""
    v = Fraction(v)
    n, d = v.numerator, v.denominator
    k = d
    for p in (2, 5):
        while k % p == 0:
            k //= p
    if k == 1:
        prec = max(len(str(abs(n))), len(str(d))) + 10
        dec = _div_dec(n, d, prec)
        s = format(dec, "f")
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        return {"fraction": str(v), "decimal": s or "0", "decimal_is_exact": True}
    return {"fraction": str(v), "decimal": str(_div_dec(n, d, 15)), "decimal_is_exact": False}


def root(sq: Fraction, sign: int = 1) -> dict:
    """Value sign*sqrt(sq); rational form when sq is a perfect square of a rational."""
    from decimal import localcontext

    sq = Fraction(sq)
    assert sq >= 0
    exact = _perfect_square(sq)
    if exact is not None:
        return num(sign * exact)
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        d = (_div_dec(sq.numerator, sq.denominator, 60)).sqrt()
        s = str(d.quantize(Decimal(1).scaleb(d.adjusted() - 24)))
    if sign < 0:
        s = "-" + s
    return {
        "exact_square": str(sq),
        "decimal": s,
        "decimal_is_exact": False,
        "decimal_significant_digits": 25,
        "sign": "negative" if sign < 0 else "positive",
    }


def mm(y: int, mo: int) -> str:
    return f"{y:04d}-{mo:02d}"


def ols(xs, ys):
    """Plain OLS of y on x; returns (beta, alpha, sxx, syy, sxy, mx, my) or None if sxx == 0."""
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((v - mx) ** 2 for v in xs)
    syy = sum((v - my) ** 2 for v in ys)
    sxy = sum((a - mx) * (b - my) for a, b in zip(xs, ys, strict=True))
    if sxx == 0:
        return None
    beta = sxy / sxx
    return beta, my - beta * mx, sxx, syy, sxy, mx, my


def sd_sample(vs):
    n = len(vs)
    if n < 2:
        return None, None
    m = sum(vs) / n
    ssd = sum((v - m) ** 2 for v in vs)
    return ssd / (n - 1), m


# ---------------------------------------------------------------- frozen readings (12)
FR = [
    (
        "FR1",
        "Frequency: monthly decimal returns; all comparisons on the OVERLAPPING months of both "
        "series only.",
        "monthly decimal returns; overlapping months only",
    ),
    (
        "FR2",
        "U21 reading: comparisons are computed on LABELLED segments only; a month where either "
        "series is "
        "undefined is SKIPPED and recorded in a missing-months table (never filled); "
        "flat/unlabelled months "
        "are reported separately and never enter a metric.",
        "labelled months only; missing months skipped and recorded; flat/unlabelled reported "
        "separately",
    ),
    (
        "FR3",
        "Rolling correlation: trailing window of the last 36 overlapping-pair monthly "
        "observations; all 36 "
        "required; obs-indexed (not calendar-locked); a shorter tail produces no point and is "
        "recorded as such.",
        "window = 36 overlapping-pair observations, all required, obs-indexed",
    ),
    (
        "FR4",
        "Point estimates: plain OLS alpha/beta of the candidate series on the benchmark, monthly; "
        "no "
        "Newey-West in the point estimate.",
        "plain OLS, beta = Sxy/Sxx, alpha = mean_y - beta*mean_x",
    ),
    (
        "FR5",
        "Uncertainty: moving-block bootstrap, block length 6 months, 10000 resamples, seeded (the "
        "seed is a "
        "recorded input).",
        "block length 6; B = 10000; seed = 20261012 (recorded input)",
    ),
    (
        "FR6",
        "Ratios: mean ratio = candidate mean / benchmark mean (undefined if the benchmark mean is "
        "0); "
        "volatility ratio uses the sample (n-1) standard deviation (house convention, e.g. D79).",
        "sample (n-1) sd; mean ratio undefined at a zero benchmark mean",
    ),
    (
        "FR7",
        "Cumulative spread: ARITHMETIC cumulative sum of the monthly differences (candidate - "
        "benchmark) in "
        "decimal return space; a compounded variant is a diagnostic only.",
        "arithmetic running sum of candidate minus benchmark",
    ),
    (
        "FR8",
        "Top-10 disagreement months: rank by |difference| descending, deterministic tie-break by "
        "earlier "
        "date first; a tie case is included.",
        "|diff| descending, earlier month first on ties",
    ),
    (
        "FR9",
        "Constituent overlap: Jaccard of held-name sets per overlapping month where both sides "
        "publish "
        "constituents; one side missing => not computable, never 0.",
        "Jaccard; missing side is not computable",
    ),
    (
        "FR10",
        "Triage alerts: correlation < 0.7 and volatility ratio outside [0.5, 2.0] are "
        "investigation "
        "triggers flagged in the output, never acceptance gates.",
        "triggers: corr < 0.7; vol ratio outside [0.5, 2.0]; not gates",
    ),
    (
        "FR11",
        "Unit discipline: inputs are decimals; a percent-form input is converted to decimal "
        "exactly once.",
        "one percent->decimal conversion, exactly once",
    ),
    (
        "FR12",
        "Both portfolio conventions appear labelled separately: ECONOMIC_FACTOR_SPREAD (gross 2) "
        "and "
        "FUNDED_RESEARCH_PORTFOLIO (gross 1, consistent denominator per [G p.9]); a case shows "
        "the two "
        "conventions giving different numbers from the same legs.",
        "ECONOMIC_FACTOR_SPREAD gross 2; FUNDED_RESEARCH_PORTFOLIO gross 1; labelled separately",
    ),
]

# ---------------------------------------------------------------- data
# main series: 15 calendar months 2023-01 .. 2024-03
MAIN_C = {  # candidate (account) decimal returns; None = missing with reason
    mm(2023, 1): Fraction(0),
    mm(2023, 2): Fraction(2, 100),
    mm(2023, 3): Fraction(-3, 100),
    mm(2023, 4): Fraction(5, 100),
    mm(2023, 5): Fraction(-1, 100),
    mm(2023, 6): Fraction(4, 100),
    mm(2023, 7): Fraction(0),
    mm(2023, 8): Fraction(-2, 100),
    mm(2023, 9): Fraction(3, 100),
    mm(2023, 10): None,
    mm(2023, 11): Fraction(-5, 100),
    mm(2023, 12): Fraction(1, 100),
    mm(2024, 1): Fraction(6, 100),
    mm(2024, 2): Fraction(-4, 100),
    mm(2024, 3): Fraction(-4, 100),
}
MAIN_C_MISSING = {
    mm(2023, 1): ("unlabelled", "no_segment_before_first_execution"),
    mm(2023, 7): ("flat", "FLAT_UNAVAILABLE"),
    mm(2023, 10): ("missing", "late_publication"),
}
MAIN_B = {
    mm(2023, 1): Fraction(0),
    mm(2023, 2): Fraction(3, 100),
    mm(2023, 3): Fraction(1, 100),
    mm(2023, 4): Fraction(4, 100),
    mm(2023, 5): Fraction(-2, 100),
    mm(2023, 6): Fraction(2, 100),
    mm(2023, 7): Fraction(1, 100),
    mm(2023, 8): Fraction(-3, 100),
    mm(2023, 9): Fraction(6, 100),
    mm(2023, 10): Fraction(2, 100),
    mm(2023, 11): Fraction(-1, 100),
    mm(2023, 12): Fraction(1, 100),
    mm(2024, 1): None,
    mm(2024, 2): Fraction(5, 100),
    mm(2024, 3): Fraction(-6, 100),
}
MAIN_B_MISSING = {mm(2024, 1): ("missing", "outage")}
MAIN_C_LABEL = {
    m: (
        "momentum_account"
        if m not in (mm(2023, 1), mm(2023, 7))
        else (None if m == mm(2023, 1) else "FLAT_UNAVAILABLE")
    )
    for m in MAIN_C
}
MAIN_B_LABEL = dict.fromkeys(MAIN_B, "benchmark_momentum")

# long series for the rolling window: 42 calendar months 2019-01 .. 2022-06
LONG_MONTHS = [mm(2019 + (i - 1) // 12, (i - 1) % 12 + 1) for i in range(1, 43)]
LONG_MISSING = {mm(2019, 10): ("candidate", "no_trade"), mm(2021, 1): ("benchmark", "outage")}
LONG_CYCLE_X = [
    Fraction(1, 100),
    Fraction(2, 100),
    Fraction(-1, 100),
    Fraction(-2, 100),
    Fraction(0),
]
LONG_CYCLE_Y = [
    Fraction(2, 100),
    Fraction(-1, 100),
    Fraction(-2, 100),
    Fraction(1, 100),
    Fraction(0),
]


def long_series():
    """Exact five-value cycles assigned by CALENDAR month index; a month missing on one side keeps
    the other side's value (the pair month is skipped by the alignment, not by the series)."""
    xs, ys = {}, {}
    for i, m in enumerate(LONG_MONTHS, start=1):
        t = (i - 1) % 5
        if not (m in LONG_MISSING and LONG_MISSING[m][0] == "candidate"):
            xs[m] = LONG_CYCLE_X[t]
        if not (m in LONG_MISSING and LONG_MISSING[m][0] == "benchmark"):
            ys[m] = LONG_CYCLE_Y[t]
    ov = [m for m in LONG_MONTHS if m in xs and m in ys]
    return ov, xs, ys


# tiny 12-observation case shared by the enumerated and the seeded bootstrap
BOOT_MONTHS = [mm(2020, i) for i in range(1, 13)]
BOOT_X = [Fraction(1, 100)] * 7 + [
    Fraction(2, 100),
    Fraction(0),
    Fraction(1, 100),
    Fraction(3, 100),
    Fraction(1, 100),
]
BOOT_Y = [
    Fraction(2, 100),
    Fraction(0),
    Fraction(1, 100),
    Fraction(3, 100),
    Fraction(1, 100),
    Fraction(2, 100),
    Fraction(2, 100),
    Fraction(5, 100),
    Fraction(-1, 100),
    Fraction(4, 100),
    Fraction(2, 100),
    Fraction(3, 100),
]

BOOT = {"block_length": 6, "n_resamples": 10000, "seed": 20261012}

# unit-discipline case
UNIT_PERCENT = [
    Fraction(25, 10),
    Fraction(-1),
    Fraction(5, 10),
    Fraction(1),
    Fraction(125, 1000),
]  # percent form, per month
UNIT_MONTHS = [mm(2022, i) for i in range(1, 6)]
UNIT_BENCH = [Fraction(2, 100), Fraction(1, 100), Fraction(0), Fraction(-1, 100), Fraction(1, 100)]

# portfolio-convention case: legs of three months
LEG_MONTHS = [mm(2024, i) for i in range(1, 4)]
LEG_HIGH = [Fraction(6, 100), Fraction(-3, 100), Fraction(3, 100)]
LEG_LOW = [Fraction(0), Fraction(0), Fraction(0)]

# constituent-overlap case
CONST_MONTHS = [mm(2024, i) for i in range(1, 8)]
CONST_C = [{1, 2, 3}, {1, 2}, {1, 2, 3}, {1, 2}, set(), set(), {1}]
CONST_B = [{2, 3, 4}, {3, 4}, {1, 2, 3}, None, {1}, set(), set()]
CONST_REASON = {mm(2024, 4): "outage"}

# boundary / refusal cases (all exact)
BOUNDARY = [
    (
        "CORR_AT_0.7",
        "correlation exactly 0.7 (equality is NOT flagged: the trigger is corr < 0.7)",
        [Fraction(-2), Fraction(-1), Fraction(0), Fraction(1), Fraction(2)],
        [Fraction(-2), Fraction(-1), Fraction(1), Fraction(2), Fraction(0)],
    ),
    (
        "CORR_AT_MINUS_0.7",
        "correlation exactly -0.7 (flagged: -0.7 < 0.7)",
        [Fraction(-2), Fraction(-1), Fraction(0), Fraction(1), Fraction(2)],
        [Fraction(2), Fraction(1), Fraction(-1), Fraction(-2), Fraction(0)],
    ),
    (
        "VOL_RATIO_AT_0.5",
        "sample sd ratio exactly 0.5 (equality is NOT flagged: outside means < 0.5 or > 2.0)",
        [Fraction(0), Fraction(1, 4), Fraction(1, 2)],
        [Fraction(0), Fraction(1, 8), Fraction(1, 4)],
    ),
    (
        "VOL_RATIO_BELOW",
        "sample sd ratio 0.4999 (flagged)",
        [Fraction(0), Fraction(1, 4), Fraction(1, 2)],
        [Fraction(0), Fraction(24995, 200000), Fraction(24995, 100000)],
    ),
    (
        "VOL_RATIO_AT_2.0",
        "sample sd ratio exactly 2.0 (equality is NOT flagged)",
        [Fraction(0), Fraction(1, 4), Fraction(1, 2)],
        [Fraction(0), Fraction(1, 2), Fraction(1)],
    ),
    (
        "VOL_RATIO_ABOVE",
        "sample sd ratio 2.0004 (flagged)",
        [Fraction(0), Fraction(1, 4), Fraction(1, 2)],
        [Fraction(0), Fraction(5001, 10000), Fraction(5001, 5000)],
    ),
    (
        "TRIAGE_POSITIVE",
        "both triggers fire: corr = 1/sqrt(5) < 0.7 and sd ratio = sqrt(5) > 2.0",
        [Fraction(2, 100), Fraction(2, 100), Fraction(0), Fraction(0)],
        [Fraction(7, 100), Fraction(3, 100), Fraction(5, 100), Fraction(1, 100)],
    ),
    (
        "MEAN_RATIO_BENCHMARK_MEAN_ZERO",
        "benchmark mean exactly 0: mean ratio refused, vol ratio and correlation defined",
        [Fraction(1, 100), Fraction(-1, 100), Fraction(0)],
        [Fraction(2, 100), Fraction(0), Fraction(1, 100)],
    ),
    (
        "VOL_RATIO_BENCHMARK_SD_ZERO",
        "benchmark sd exactly 0: vol ratio refused, mean ratio defined",
        [Fraction(1, 10), Fraction(1, 10), Fraction(1, 10)],
        [Fraction(0), Fraction(1, 20), Fraction(1, 10)],
    ),
]
SINGLE_OVERLAP = (
    "SINGLE_OVERLAP",
    "one overlapping month: mean ratio 1/2; vol ratio, correlation, beta and alpha refused",
    [Fraction(4, 100)],
    [Fraction(2, 100)],
)
NO_OVERLAP_C = {
    mm(2020, 1): Fraction(1, 100),
    mm(2020, 2): Fraction(2, 100),
    mm(2020, 3): Fraction(3, 100),
}
NO_OVERLAP_B = {
    mm(2020, 7): Fraction(2, 100),
    mm(2020, 8): Fraction(1, 100),
    mm(2020, 9): Fraction(4, 100),
}


# ---------------------------------------------------------------- shared derivation
def fstr(v: Fraction) -> str:
    v = Fraction(v)
    return str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator}"


def not_computable(code: str) -> dict:
    return {
        "status": "not_computable",
        "code": code,
        "derivation": f"refused: {code}; never 0 and never filled",
    }


def corr_block(sxx: Fraction, syy: Fraction, sxy: Fraction) -> dict:
    if sxx == 0 or syy == 0:
        return not_computable("CORRELATION_UNDEFINED_ZERO_VARIANCE")
    v = value_of(sxy * sxy / (sxx * syy), 1 if sxy > 0 else (-1 if sxy < 0 else 1))
    v["derivation"] = (
        f"r = Sxy/sqrt(Sxx*Syy) = ({fstr(sxy)})/sqrt(({fstr(sxx)})*({fstr(syy)})) = "
        f"sign*sqrt({fstr(sxy * sxy / (sxx * syy))})"
    )
    return v


def value_of(sq: Fraction, sign: int) -> dict:
    if sq == 0:
        return num(Fraction(0))
    return root(sq, sign)


def metric_block(xs, ys) -> dict:
    """Generic per-pair metric block: xs = benchmark, ys = candidate (overlap order)."""
    n = len(xs)
    out = {"n_overlap_months": n, "months_ordered": None}
    if n == 0:
        out["refusal"] = "NO_OVERLAPPING_MONTHS"
        for k in (
            "mean_candidate",
            "mean_benchmark",
            "mean_ratio",
            "sd_candidate",
            "sd_benchmark",
            "vol_ratio",
            "correlation",
            "beta",
            "alpha",
        ):
            out[k] = not_computable("NO_OVERLAPPING_MONTHS")
        out["triage"] = {
            "corr_below_0.7": None,
            "vol_ratio_outside_0.5_2.0": None,
            "flag_status": "not_computable",
            "is_acceptance_gate": False,
            "derivation": "triage flags are investigation triggers, never acceptance gates; no "
            "overlap => no flag",
        }
        return out
    mx = sum(xs) / n
    my = sum(ys) / n
    out["mean_candidate"] = num(my)
    out["mean_benchmark"] = num(mx)
    if mx == 0:
        out["mean_ratio"] = not_computable("MEAN_RATIO_UNDEFINED_BENCHMARK_MEAN_ZERO")
    else:
        v = num(my / mx)
        v["derivation"] = (
            f"mean_ratio = mean(candidate)/mean(benchmark) = ({fstr(my)})/({fstr(mx)}) = "
            f"{fstr(my / mx)}"
        )
        out["mean_ratio"] = v
    var_y, _ = sd_sample(ys)  # sd_sample returns the SAMPLE VARIANCE (divisor n-1) and the mean
    var_x, _ = sd_sample(xs)
    if n < 2:
        out["sd_candidate"] = not_computable("SAMPLE_SD_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS")
        out["sd_benchmark"] = not_computable("SAMPLE_SD_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS")
        out["vol_ratio"] = not_computable("VOL_RATIO_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS")
    else:
        out["sd_candidate"] = root(var_y)
        out["sd_benchmark"] = root(var_x)
        if var_x == 0:
            out["vol_ratio"] = not_computable("VOL_RATIO_UNDEFINED_BENCHMARK_SD_ZERO")
        else:
            out["vol_ratio"] = root(var_y / var_x)
    if n < 2 or var_x == 0 or var_y == 0:
        out["correlation"] = not_computable(
            "CORRELATION_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS"
            if n < 2
            else "CORRELATION_UNDEFINED_ZERO_VARIANCE"
        )
    else:
        st = ols(xs, ys)
        out["correlation"] = corr_block(st[2], st[3], st[4])
    if n < 2:
        out["beta"] = not_computable("OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS")
        out["alpha"] = not_computable("OLS_UNDEFINED_FEWER_THAN_TWO_OBSERVATIONS")
    else:
        st = ols(xs, ys)
        if st is None:
            out["beta"] = not_computable("OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO")
            out["alpha"] = not_computable("OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO")
        else:
            beta, alpha = st[0], st[1]
            out["beta"] = num(beta)
            out["beta"]["derivation"] = (
                f"beta = Sxy/Sxx = ({fstr(st[4])})/({fstr(st[2])}) = {fstr(beta)}"
            )
            out["alpha"] = num(alpha)
            out["alpha"]["derivation"] = (
                f"alpha = mean(candidate) - beta*mean(benchmark) = {fstr(my)} - "
                f"{fstr(beta)}*{fstr(mx)} = {fstr(alpha)}"
            )
    c_ok = (isinstance(out["correlation"], dict) and "fraction" in out["correlation"]) or (
        isinstance(out["correlation"], dict) and "exact_square" in out["correlation"]
    )
    c_flag = None
    if c_ok:
        cfrac = (
            Fraction(out["correlation"].get("fraction", "nan"))
            if "fraction" in out["correlation"]
            else None
        )
        if cfrac is not None:
            c_flag = cfrac < Fraction(7, 10)
        else:
            sq = Fraction(out["correlation"]["exact_square"])
            neg = out["correlation"].get("sign") == "negative"
            c_flag = True if neg else (sq < Fraction(49, 100))
            if not neg and sq == Fraction(49, 100):
                c_flag = False
    v_ok = "exact_square" in out.get("vol_ratio", {}) or "fraction" in out.get("vol_ratio", {})
    v_flag = None
    if v_ok:
        vr = out["vol_ratio"]
        if "fraction" in vr:
            v = Fraction(vr["fraction"])
            v_flag = v < Fraction(1, 2) or v > Fraction(2)
        else:
            sq = Fraction(vr["exact_square"])
            v_flag = sq < Fraction(1, 4) or sq > Fraction(4)
    out["triage"] = {
        "corr_below_0.7": c_flag,
        "vol_ratio_outside_0.5_2.0": v_flag,
        "flag_status": "computed"
        if (c_flag is not None or v_flag is not None)
        else "not_computable",
        "is_acceptance_gate": False,
        "derivation": "investigation triggers, not acceptance gates [G p.12]: corr < 0.7, vol "
        "ratio outside [0.5, 2.0]; "
        "equality at a bound is NOT flagged",
    }
    return out


# ---------------------------------------------------------------- 00 inputs
def build_00():
    _, xl, yl = long_series()
    doc = {
        "schema_version": 1,
        "fixture": "wp12/00_inputs",
        "guide_refs": ["G p.9", "G p.12", "G p.34"],
        "plan_refs": ["docs/plan_phase0a.md WP12", "docs/plan_phase0a.md WP13 (consumer)"],
        "conditional_on": [f[0] for f in FR],
        "description": (
            "WP12 equity reconciliation packet inputs (Gate A3 [G p.12]): synthetic monthly "
            "decimal "
            "returns, labelled segments, missing/null months, constituent sets, legs and the "
            "frozen "
            "readings. All values fictional; no vendor data, no src/."
        ),
        "frozen_readings": [
            {"id": fid, "text": text, "value": value, "derivation": f"{PHRASE}. {text}"}
            for fid, text, value in FR
        ],
        "constants": {
            "overlap_rule": "comparisons are computed on the OVERLAPPING months of both series "
            "only; a month where "
            "either series is undefined is skipped and recorded, never filled",
            "rolling": {
                "window_obs": 36,
                "requires_all_obs": True,
                "indexing": "trailing window of the last 36 overlapping-pair monthly observations, "
                "obs-indexed, not calendar-locked",
                "short_tail": "no point is produced and the month is recorded with no_point status",
            },
            "ols": {
                "method": "plain OLS of the candidate on the benchmark, monthly",
                "beta": "Sxy/Sxx",
                "alpha": "mean(candidate) - beta*mean(benchmark)",
                "newey_west_in_point_estimate": False,
            },
            "bootstrap": {
                "method": "moving-block bootstrap",
                "block_length": BOOT["block_length"],
                "n_resamples": BOOT["n_resamples"],
                "seed": BOOT["seed"],
                "rng": "stdlib random.Random (Mersenne Twister); one rng.randrange(K) call per "
                "block draw, "
                "draws in resample order (b = 1..B) then block order; K = n - block_length + 1",
                "ci": {
                    "level": 0.95,
                    "method": "percentile",
                    "index_rule": "idx = floor(q * n_valid) on the 0-based ascending sorted list "
                    "of "
                    "VALID resample statistics",
                    "lower_q": 0.025,
                    "upper_q": 0.975,
                },
                "degenerate_resample": "a resample whose OLS is undefined (constant benchmark "
                "block pair) "
                "is excluded and counted, never zero-filled",
                "block_layout": "n_blocks = ceil(n / block_length); the final block is truncated "
                "to n "
                "observations",
            },
            "mean_ratio": "mean(candidate)/mean(benchmark); refused when the benchmark mean is 0",
            "vol_ratio": "sample (n-1) sd(candidate)/sample (n-1) sd(benchmark); refused when the "
            "benchmark sd is 0 "
            "(house convention, e.g. D79 L06)",
            "cumulative_spread": "ARITHMETIC cumulative sum of the monthly (candidate - "
            "benchmark) decimal differences",
            "top10": "rank by |difference| descending; deterministic tie-break by earlier month "
            "first",
            "constituent_overlap": "Jaccard of held-name sets per overlapping month where both "
            "sides publish "
            "constituents; a missing or both-empty pair is not computable, never 0",
            "triage": {
                "corr_below": 0.7,
                "vol_ratio_outside": [0.5, 2.0],
                "acceptance_gate": False,
                "note": "investigation triggers, not acceptance thresholds [G p.12]",
            },
            "unit_rule": "inputs are decimals; a percent-form input is converted to decimal "
            "exactly once",
            "portfolio_conventions": {
                "ECONOMIC_FACTOR_SPREAD": "unit long minus unit short, gross exposure 2",
                "FUNDED_RESEARCH_PORTFOLIO": "half each leg, gross exposure 1, denominator "
                "consistent across ratios [G p.9]",
            },
            "derivation": f"{PHRASE}. All twelve readings are recorded inputs of this fixture.",
        },
    }
    doc["main_series"] = {
        "months": "2023-01 .. 2024-03 (15 calendar months)",
        "candidate": {
            "label_rule": "momentum_account; 2023-01 unlabelled (no segment before the first "
            "execution); "
            "2023-07 FLAT_UNAVAILABLE",
            "months": {
                m: {
                    "value": None if MAIN_C[m] is None else num(MAIN_C[m]),
                    "reason": MAIN_C_MISSING[m][1]
                    if m in MAIN_C_MISSING and MAIN_C_MISSING[m][0] == "missing"
                    else None,
                    "state": MAIN_C_MISSING[m][0] if m in MAIN_C_MISSING else "labelled_defined",
                    "label": MAIN_C_LABEL[m],
                }
                for m in sorted(MAIN_C)
            },
            "derivation": "synthetic decimal monthly returns (hundredths); missing months carry a "
            "reason "
            "code and null, never 0",
        },
        "benchmark": {
            "label_rule": "benchmark_momentum (always labelled)",
            "months": {
                m: {
                    "value": None if MAIN_B[m] is None else num(MAIN_B[m]),
                    "reason": MAIN_B_MISSING[m][1] if m in MAIN_B_MISSING else None,
                    "state": "missing" if m in MAIN_B_MISSING else "labelled_defined",
                    "label": MAIN_B_LABEL[m],
                }
                for m in sorted(MAIN_B)
            },
            "derivation": "synthetic benchmark decimal monthly returns (hundredths)",
        },
        "derivation": "candidate 2023-10 late_publication and 2024-03 no_trade; benchmark "
        "2024-01 outage",
    }
    doc["long_series"] = {
        "months": "2019-01 .. 2022-06 (42 calendar months)",
        "candidate": {
            "months": {
                m: {
                    "value": None
                    if m in LONG_MISSING and LONG_MISSING[m][0] == "candidate"
                    else num(xl[m]),
                    "reason": LONG_MISSING[m][1]
                    if m in LONG_MISSING and LONG_MISSING[m][0] == "candidate"
                    else None,
                    "label": "lowvol_account",
                }
                for m in LONG_MONTHS
            },
            "derivation": "cycle of five exact hundredth returns [1/100, 2/100, -1/100, -2/100, "
            "0] assigned "
            "by CALENDAR month index; the missing month keeps no candidate value",
        },
        "benchmark": {
            "months": {
                m: {
                    "value": None
                    if m in LONG_MISSING and LONG_MISSING[m][0] == "benchmark"
                    else num(yl[m]),
                    "reason": LONG_MISSING[m][1]
                    if m in LONG_MISSING and LONG_MISSING[m][0] == "benchmark"
                    else None,
                    "label": "benchmark_lowvol",
                }
                for m in LONG_MONTHS
            },
            "derivation": "cycle of five exact hundredth returns [2/100, -1/100, -2/100, 1/100, "
            "0] assigned "
            "by CALENDAR month index; the missing month keeps no benchmark value",
        },
        "missing_months": [
            {"month": m, "series": LONG_MISSING[m][0], "reason": LONG_MISSING[m][1]}
            for m in sorted(LONG_MISSING)
        ],
        "derivation": "two missing months force the 36-observation window to end later than the "
        "36th calendar month",
    }
    doc["no_overlap_case"] = {
        "candidate_months": {
            m: {"value": num(v), "label": "momentum_account"} for m, v in NO_OVERLAP_C.items()
        },
        "benchmark_months": {
            m: {"value": num(v), "label": "benchmark_momentum"} for m, v in NO_OVERLAP_B.items()
        },
        "derivation": "disjoint month sets: zero overlapping months; every metric is refused, "
        "never 0",
    }
    doc["bootstrap_case"] = {
        "months": BOOT_MONTHS,
        "benchmark": [num(v) for v in BOOT_X],
        "candidate": [num(v) for v in BOOT_Y],
        "derivation": "12 monthly observations; benchmark months 1..7 are constant 1/100 so the "
        "blocks starting at "
        "overlap positions 0 and 1 make the resample OLS undefined (a pinned degenerate case)",
    }
    doc["unit_case"] = {
        "months": UNIT_MONTHS,
        "percent_form": {"unit": "percent", "values": [num(v) for v in UNIT_PERCENT]},
        "decimal_twin": {"unit": "decimal", "values": [num(v / 100) for v in UNIT_PERCENT]},
        "benchmark": {"unit": "decimal", "values": [num(v) for v in UNIT_BENCH]},
        "derivation": "the percent series is the twin multiplied by 100; one conversion divides "
        "by 100 exactly once",
    }
    doc["legs_case"] = {
        "months": LEG_MONTHS,
        "R_high": [num(v) for v in LEG_HIGH],
        "R_low": [num(v) for v in LEG_LOW],
        "derivation": "unit long and unit short leg returns; ECONOMIC_FACTOR_SPREAD keeps the "
        "1:-1 exposure (gross 2, "
        "G p.9), FUNDED_RESEARCH_PORTFOLIO allocates +0.5/-0.5 (gross 1) and its return is "
        "0.5*(R_high - R_low)",
    }
    doc["constituents_case"] = {
        "months": {
            m: {
                "candidate": None
                if CONST_C[i] is None
                else sorted(f"S{x:02d}" for x in CONST_C[i]),
                "benchmark": None
                if CONST_B[i] is None
                else sorted(f"S{x:02d}" for x in CONST_B[i]),
                "benchmark_missing_reason": CONST_REASON.get(m),
            }
            for i, m in enumerate(CONST_MONTHS)
        },
        "derivation": "fictional held-name sets; 2024-04 benchmark constituents unavailable "
        "(outage); 2024-06 both "
        "sides empty (Jaccard 0/0)",
    }
    doc["boundary_cases"] = [
        {
            "id": bid,
            "case": text,
            "benchmark": [num(v) for v in bx],
            "candidate": [num(v) for v in by],
            "derivation": text,
        }
        for bid, text, bx, by in BOUNDARY
    ]
    doc["boundary_cases"].append(
        {
            "id": SINGLE_OVERLAP[0],
            "case": SINGLE_OVERLAP[1],
            "benchmark": [num(v) for v in SINGLE_OVERLAP[2]],
            "candidate": [num(v) for v in SINGLE_OVERLAP[3]],
            "derivation": SINGLE_OVERLAP[1],
        }
    )
    return doc


# ---------------------------------------------------------------- 01 alignment
def series_state(value, label, missing_reason):
    if value is None:
        return "missing"
    if label == "FLAT_UNAVAILABLE":
        return "flat"
    if label is None:
        return "unlabelled"
    return "labelled_defined"


def main_alignment():
    months = sorted(set(MAIN_C) | set(MAIN_B))
    rows, overlap, missing, separate = [], [], [], []
    for m in months:
        cv, bv = MAIN_C.get(m), MAIN_B.get(m)
        cl = MAIN_C_LABEL.get(m)
        bl = MAIN_B_LABEL.get(m)
        cs = series_state(cv, cl, None)
        bs = series_state(bv, bl, None)
        rows.append(
            {
                "month": m,
                "candidate": {"value": None if cv is None else num(cv), "label": cl, "state": cs},
                "benchmark": {"value": None if bv is None else num(bv), "label": bl, "state": bs},
                "in_overlap": cs == "labelled_defined" and bs == "labelled_defined",
            }
        )
        if cs == "labelled_defined" and bs == "labelled_defined":
            overlap.append(m)
        if cs == "missing":
            missing.append({"month": m, "series": "candidate", "reason": MAIN_C_MISSING[m][1]})
        if bs == "missing":
            missing.append({"month": m, "series": "benchmark", "reason": MAIN_B_MISSING[m][1]})
        if cs in ("flat", "unlabelled"):
            separate.append(
                {
                    "month": m,
                    "series": "candidate",
                    "label": cl,
                    "state": cs,
                    "value": num(cv),
                    "note": "reported separately; never enters a metric",
                }
            )
        if bs in ("flat", "unlabelled"):
            separate.append(
                {
                    "month": m,
                    "series": "benchmark",
                    "label": bl,
                    "state": bs,
                    "value": num(bv),
                    "note": "reported separately; never enters a metric",
                }
            )
    return rows, overlap, missing, separate


def build_01():
    rows, overlap, missing, separate = main_alignment()
    ov, _, _ = long_series()
    doc = {
        "schema_version": 1,
        "fixture": "wp12/01_alignment",
        "guide_refs": ["G p.9", "G p.12"],
        "conditional_on": ["FR1", "FR2", "FR3"],
        "description": "common-date alignment, the missing-months table and the flat/unlabelled "
        "report",
        "main_alignment": {
            "months": rows,
            "overlapping_months": overlap,
            "missing_months": missing,
            "flat_or_unlabelled_months": separate,
            "counts": {
                "calendar_months": len(rows),
                "overlapping_months": len(overlap),
                "missing_months": len(missing),
                "flat_or_unlabelled_months": len(separate),
            },
            "derivation": "a month enters the comparison iff BOTH series are labelled and "
            "defined; missing months "
            "keep a reason code and null (never 0); flat/unlabelled months keep their value and "
            "are "
            "reported separately",
        },
        "long_alignment": {
            "calendar_months": 42,
            "overlapping_months": len(ov),
            "first_overlap_month": ov[0],
            "last_overlap_month": ov[-1],
            "overlap_index_map": [
                {"overlap_index": i, "month": m} for i, m in enumerate(ov, start=1)
            ],
            "missing_months": [
                {"month": m, "series": LONG_MISSING[m][0], "reason": LONG_MISSING[m][1]}
                for m in sorted(LONG_MISSING)
            ],
            "thirty_sixth_overlap_month": ov[35],
            "derivation": f"42 calendar months minus {len(LONG_MISSING)} missing months = "
            f"{len(ov)} overlapping "
            "months; the 36-observation window is obs-indexed, so the first point can only be "
            "formed "
            f"at the 36th overlap = {ov[35]}",
        },
        "no_overlap_case": {
            "overlapping_months": [],
            "status": "NO_OVERLAPPING_MONTHS",
            "derivation": "the two series share no month; comparisons are refused, never 0",
        },
    }
    return doc


# ---------------------------------------------------------------- 02 metrics
def build_02():
    _, overlap, _, _ = main_alignment()
    xs = [MAIN_B[m] for m in overlap]
    ys = [MAIN_C[m] for m in overlap]
    mb = metric_block(xs, ys)
    diffs = [
        {
            "month": m,
            "candidate": num(MAIN_C[m]),
            "benchmark": num(MAIN_B[m]),
            "difference": num(MAIN_C[m] - MAIN_B[m]),
            "derivation": f"{fstr(MAIN_C[m])} - {fstr(MAIN_B[m])} = {fstr(MAIN_C[m] - MAIN_B[m])}",
        }
        for m in overlap
    ]
    run, total = [], Fraction(0)
    for d in diffs:
        total += MAIN_C[d["month"]] - MAIN_B[d["month"]]
        run.append(
            {
                "month": d["month"],
                "cumulative_spread": num(total),
                "derivation": "arithmetic running sum: + "
                f"{fstr(MAIN_C[d['month']] - MAIN_B[d['month']])} "
                f"= {fstr(total)}",
            }
        )
    ranked = sorted(
        ((m, MAIN_C[m] - MAIN_B[m]) for m in overlap), key=lambda md: (-abs(md[1]), md[0])
    )
    top10 = [
        {
            "rank": i + 1,
            "month": m,
            "difference": num(d),
            "absolute_difference": num(abs(d)),
            "derivation": f"|{fstr(d)}| = {fstr(abs(d))}; rank {i + 1} by |diff| descending, ties "
            "by earlier month",
        }
        for i, (m, d) in enumerate(ranked[:10])
    ]
    outside = [
        {
            "month": m,
            "absolute_difference": num(abs(d)),
            "derivation": f"11th and later: |{fstr(d)}| = {fstr(abs(d))}",
        }
        for m, d in ranked[10:]
    ]
    prod_c, prod_b = Fraction(1), Fraction(1)
    for m in overlap:
        prod_c *= 1 + MAIN_C[m]
        prod_b *= 1 + MAIN_B[m]
    doc = {
        "schema_version": 1,
        "fixture": "wp12/02_metrics",
        "guide_refs": ["G p.9", "G p.12"],
        "conditional_on": ["FR1", "FR2", "FR4", "FR6", "FR7", "FR8", "FR10"],
        "description": "metric functions against hand values on the overlapping labelled months",
        "main_metrics": dict(
            mb,
            **{
                "months_ordered": overlap,
                "cumulative_spread": {
                    "method": "ARITHMETIC running sum of the monthly differences (candidate - "
                    "benchmark)",
                    "monthly": run,
                    "total": num(total),
                    "total_derivation": f"arithmetic cumulative sum over {len(overlap)} months = "
                    f"{fstr(total)}",
                },
                "top10_disagreement_months": top10,
                "months_outside_top10": outside,
                "compounded_spread_probe": {
                    "asserted": False,
                    "value": num(prod_c - prod_b),
                    "derivation": "diagnostic only: prod(1+candidate) - prod(1+benchmark) = "
                    f"{fstr(prod_c)} - {fstr(prod_b)} = {fstr(prod_c - prod_b)}; the fixture pins "
                    "the "
                    "ARITHMETIC cumulative spread, this probe is not asserted",
                },
                "derivation": "all metrics on the "
                + str(len(overlap))
                + " overlapping labelled months only; "
                "missing/flat/unlabelled months never enter (see 01)",
            },
        ),
        "boundary_and_refusal_cases": [],
        "no_overlap_metrics": metric_block([], []),
    }
    for bid, text, bx, by in BOUNDARY:
        blk = metric_block(bx, by)
        blk["id"] = bid
        blk["case"] = text
        blk["derivation"] = text
        doc["boundary_and_refusal_cases"].append(blk)
    blk = metric_block(SINGLE_OVERLAP[2], SINGLE_OVERLAP[3])
    blk["id"] = SINGLE_OVERLAP[0]
    blk["case"] = SINGLE_OVERLAP[1]
    blk["derivation"] = SINGLE_OVERLAP[1]
    doc["boundary_and_refusal_cases"].append(blk)
    return doc


# ---------------------------------------------------------------- 03 rolling
def build_03():
    ov, xl, yl = long_series()
    window_obs = 36
    points = []
    for p in range(1, len(ov) - window_obs + 2):
        win = ov[p - 1 : p - 1 + window_obs]
        xs = [yl[m] for m in win]  # benchmark
        ys = [xl[m] for m in win]  # candidate
        st = ols(xs, ys)
        pts = {
            "point_index": len(points) + 1,
            "overlap_start": p,
            "overlap_end": p + window_obs - 1,
            "first_month": win[0],
            "last_month": win[-1],
            "window_obs": window_obs,
            "mean_benchmark": num(st[5]),
            "mean_candidate": num(st[6]),
            "Sxx": num(st[2]),
            "Syy": num(st[3]),
            "Sxy": num(st[4]),
            "correlation": corr_block(st[2], st[3], st[4]),
            "derivation": f"trailing window of the last {window_obs} overlapping-pair observations "
            "(obs-indexed): overlap "
            f"indices {p}..{p + window_obs - 1} = calendar months {win[0]}..{win[-1]}",
        }
        points.append(pts)
    no_points = [
        {
            "overlap_index": p,
            "window_obs_available": p,
            "status": "no_point",
            "reason": "INSUFFICIENT_OVERLAP_WINDOW_36",
            "last_month": ov[p - 1],
            "derivation": f"only {p} overlapping observations available (36 required): no point is "
            "produced and "
            f"the month is recorded with no_point status",
        }
        for p in range(1, window_obs)
    ]
    cal_window = [m for m in ov if mm(2022, 2) >= m >= mm(2019, 3)]
    doc = {
        "schema_version": 1,
        "fixture": "wp12/03_rolling",
        "guide_refs": ["G p.12"],
        "conditional_on": ["FR1", "FR2", "FR3"],
        "description": "rolling correlation window mechanics: 36 overlapping-pair observations, "
        "all required, "
        "obs-indexed",
        "parameters": {
            "window_obs": window_obs,
            "requires_all_obs": True,
            "indexing": "obs-indexed trailing window",
            "derivation": f"{PHRASE}. 36 overlapping-pair monthly observations, all 36 required",
        },
        "points": points,
        "no_point_records": no_points,
        "first_point_derivation": f"the 36th overlap falls in calendar month {ov[35]}; every "
        "earlier overlap month has "
        f"fewer than 36 observations and is recorded as no_point",
        "mutation_reference_calendar_locked": {
            "point_index": 1,
            "calendar_locked_window": f"{mm(2019, 3)}..{mm(2022, 2)}",
            "calendar_months": 36,
            "overlaps_in_window": len(cal_window),
            "status": "no_point",
            "reason": "INSUFFICIENT_OVERLAP_WINDOW_36",
            "derivation": "a calendar-locked window of the same 36 calendar months holds only "
            f"{len(cal_window)} "
            f"overlapping observations (2 months are missing), so it cannot form the point; the "
            f"obs-indexed window gives 36 observations",
        },
    }
    return doc


# ---------------------------------------------------------------- 04 bootstrap
def _boot_one(idx):
    return ols([BOOT_X[i] for i in idx], [BOOT_Y[i] for i in idx])


def build_04():
    n = len(BOOT_X)
    block_length = BOOT["block_length"]
    n_block_starts = n - block_length + 1
    n_resamples = BOOT["n_resamples"]
    seed = BOOT["seed"]
    resamples = []
    for s1 in range(n_block_starts):
        for s2 in range(n_block_starts):
            st = _boot_one(list(range(s1, s1 + block_length)) + list(range(s2, s2 + block_length)))
            rec = {
                "resample": len(resamples) + 1,
                "blocks_zero_based": [s1, s2],
                "status": "valid" if st else "degenerate",
                "derivation": f"blocks of length {block_length} starting at obs {s1} and {s2}, "
                f"concatenated (n = {n})",
            }
            if st:
                rec["beta"] = num(st[0])
                rec["alpha"] = num(st[1])
            else:
                rec["refusal"] = "OLS_UNDEFINED_BENCHMARK_VARIANCE_ZERO"
            resamples.append(rec)
    betas = sorted(Fraction(r["beta"]["fraction"]) for r in resamples if r["status"] == "valid")
    alphas = sorted(Fraction(r["alpha"]["fraction"]) for r in resamples if r["status"] == "valid")
    nv = len(betas)
    i_lo, i_med, i_hi = int(0.025 * nv), int(0.5 * nv), int(0.975 * nv)
    enumerated = {
        "resamples": resamples,
        "n_resamples": len(resamples),
        "n_valid": nv,
        "n_degenerate": len(resamples) - nv,
        "sorted_beta": [num(v) for v in betas],
        "sorted_alpha": [num(v) for v in alphas],
        "index_low": i_lo,
        "index_median": i_med,
        "index_high": i_hi,
        "ci_beta": {"low": num(betas[i_lo]), "high": num(betas[i_hi])},
        "ci_alpha": {"low": num(alphas[i_lo]), "high": num(alphas[i_hi])},
        "median_beta": num(betas[i_med]),
        "median_alpha": num(alphas[i_med]),
        "derivation": f"exhaustive enumeration of all {n_block_starts}x{n_block_starts} = "
        f"{len(resamples)} ordered "
        f"block pairs (all resamples written out so a human can re-enumerate); "
        f"{len(resamples) - nv} degenerate resamples (both blocks constant in the benchmark) are "
        f"excluded and counted; quantile indices on the {nv} VALID statistics: "
        f"floor(0.025*{nv}) = {i_lo}, floor(0.5*{nv}) = {i_med}, floor(0.975*{nv}) = {i_hi}",
    }
    # Deterministic, non-cryptographic fixture RNG: the seeded Mersenne Twister stream is a recorded
    # input (seed + draw order are documented in the fixture) and must reproduce byte-identically.
    rng = random.Random(seed)  # noqa: S311
    draws, betas2, alphas2, deg = [], [], [], 0
    for _b in range(n_resamples):
        idx = []
        for _j in range(2):
            s = rng.randrange(n_block_starts)
            draws.append(s)
            idx += list(range(s, s + block_length))
        st = _boot_one(idx)
        if st is None:
            deg += 1
        else:
            betas2.append(st[0])
            alphas2.append(st[1])
    betas2.sort()
    alphas2.sort()
    nv2 = len(betas2)
    qs = [0.025, 0.05, 0.25, 0.5, 0.75, 0.95, 0.975]
    quantiles = [
        {
            "q": str(q),
            "index": int(q * nv2),
            "beta": num(betas2[int(q * nv2)]),
            "alpha": num(alphas2[int(q * nv2)]),
            "derivation": f"floor({q}*{nv2}) = {int(q * nv2)}",
        }
        for q in qs
    ]
    fixed = {
        "seed": seed,
        "n_resamples": n_resamples,
        "n_valid": nv2,
        "n_degenerate": deg,
        "rng_semantics": "stdlib random.Random(seed); one rng.randrange(K) per block draw, "
        "resample order then block "
        "order; K = " + str(n_block_starts),
        "first_10_block_start_draws": draws[:10],
        "quantiles": quantiles,
        "ci_beta": {"low": num(betas2[int(0.025 * nv2)]), "high": num(betas2[int(0.975 * nv2)])},
        "ci_alpha": {"low": num(alphas2[int(0.025 * nv2)]), "high": num(alphas2[int(0.975 * nv2)])},
        "min_beta": num(betas2[0]),
        "max_beta": num(betas2[-1]),
        "min_alpha": num(alphas2[0]),
        "max_alpha": num(alphas2[-1]),
        "derivation": f"fixed-seed case: seed {seed}, B = {n_resamples}; {deg} degenerate "
        "resamples excluded and "
        f"counted; quantile indices on the {nv2} valid statistics; the first 10 block-start draws "
        f"are recorded so the frozen RNG stream can be checked",
    }
    geom = []
    for nn in (n, n - 1):
        nb = -(-nn // block_length)
        geom.append(
            {
                "n_observations": nn,
                "block_length": block_length,
                "n_blocks": nb,
                "last_block_obs": nn - block_length * (nb - 1),
                "derivation": f"ceil({nn}/{block_length}) = {nb} blocks; the last block keeps "
                f"{nn - block_length * (nb - 1)} observations after truncation to n = {nn}",
            }
        )
    doc = {
        "schema_version": 1,
        "fixture": "wp12/04_bootstrap",
        "guide_refs": ["G p.12"],
        "conditional_on": ["FR4", "FR5"],
        "description": "the exact block-bootstrap CI algorithm pinned two ways: an exhaustive "
        "small case (all "
        "resamples written out) and a fixed-seed 10000-resample case with recorded outputs",
        "frozen_inputs": {
            "block_length": block_length,
            "n_resamples": n_resamples,
            "seed": seed,
            "rng": "stdlib random.Random (Mersenne Twister)",
            "ci": {
                "level": 0.95,
                "method": "percentile",
                "lower_q": 0.025,
                "upper_q": 0.975,
                "index_rule": "idx = floor(q * n_valid), 0-based, ascending sorted valid "
                "statistics",
            },
            "derivation": f"{PHRASE}. block length 6 months, 10000 resamples, seeded",
        },
        "data": {
            "months": BOOT_MONTHS,
            "benchmark": [num(v) for v in BOOT_X],
            "candidate": [num(v) for v in BOOT_Y],
            "derivation": "12 monthly observations; benchmark obs 1..7 constant at 1/100",
        },
        "point_estimates": {
            "beta": num(_boot_one(list(range(n)))[0]),
            "alpha": num(_boot_one(list(range(n)))[1]),
            "derivation": "plain OLS on the 12 observations (no Newey-West in the point estimate)",
        },
        "enumerated_case": enumerated,
        "fixed_seed_case": fixed,
        "geometry": geom,
    }
    return doc


# ---------------------------------------------------------------- 05 portfolio conventions
def _series_block(values, months):
    ssd, m = sd_sample(values)
    tot = sum(values)
    return {
        "months": months,
        "returns": [num(v) for v in values],
        "mean": num(m),
        "mean_derivation": f"sum({fstr(tot)})/3 = {fstr(m)}",
        "sd_sample_n_minus_1": root(ssd)
        if ssd is not None
        else not_computable("SAMPLE_SD_UNDEFINED"),
        "cumulative_arithmetic_sum": num(tot),
    }


def build_05():
    econ = [h - lo for h, lo in zip(LEG_HIGH, LEG_LOW, strict=True)]
    fund = [x / 2 for x in econ]
    block_e = _series_block(econ, LEG_MONTHS)
    block_f = _series_block(fund, LEG_MONTHS)
    rat_e_sq = Fraction(block_e["mean"]["fraction"]) ** 2 / Fraction(
        block_e["sd_sample_n_minus_1"]["exact_square"]
    )
    rat_f_sq = Fraction(block_f["mean"]["fraction"]) ** 2 / Fraction(
        block_f["sd_sample_n_minus_1"]["exact_square"]
    )
    block_e["return_to_volatility_ratio"] = {
        "value": root(rat_e_sq),
        "derivation": "mean/sd from the SAME series (the economic one)",
    }
    block_f["return_to_volatility_ratio"] = {
        "value": root(rat_f_sq),
        "derivation": "mean/sd from the SAME series (the funded one)",
    }
    mut = root(
        Fraction(block_f["mean"]["fraction"]) ** 2
        / Fraction(block_e["sd_sample_n_minus_1"]["exact_square"])
    )
    doc = {
        "schema_version": 1,
        "fixture": "wp12/05_portfolio_conventions",
        "guide_refs": ["G p.9", "G p.12"],
        "conditional_on": ["FR12"],
        "description": "ECONOMIC_FACTOR_SPREAD (gross 2) and FUNDED_RESEARCH_PORTFOLIO (gross 1) "
        "from the same legs, "
        "labelled separately; a case where the two conventions give different numbers",
        "legs": {
            "months": LEG_MONTHS,
            "R_high": [num(v) for v in LEG_HIGH],
            "R_low": [num(v) for v in LEG_LOW],
            "derivation": "unit long and unit short leg returns [G p.9]",
        },
        "conventions": {
            "ECONOMIC_FACTOR_SPREAD": dict(
                block_e,
                **{
                    "label": "ECONOMIC_FACTOR_SPREAD",
                    "gross_exposure": 2,
                    "definition": "unit long minus unit short; return R_high - R_low [G p.9]; a "
                    "published-factor "
                    "comparison series, not a deployable account return",
                },
            ),
            "FUNDED_RESEARCH_PORTFOLIO": dict(
                block_f,
                **{
                    "label": "FUNDED_RESEARCH_PORTFOLIO",
                    "gross_exposure": 1,
                    "definition": "allocate +0.5 and -0.5 of starting equity; return 0.5*(R_high "
                    "- R_low) [G p.9]; the "
                    "denominator must stay consistent across Sharpe, drawdown and turnover reports",
                },
            ),
        },
        "convention_difference_case": {
            "monthly_levels_differ": True,
            "example_month": LEG_MONTHS[0],
            "economic_return": num(econ[0]),
            "funded_return": num(fund[0]),
            "derivation": f"{fstr(LEG_HIGH[0])} - {fstr(LEG_LOW[0])} = {fstr(econ[0])} vs half of "
            f"it = {fstr(fund[0])}",
        },
        "denominator_consistency": {
            "ratio_equal_under_leverage": block_e["return_to_volatility_ratio"]["value"][
                "exact_square"
            ]
            == block_f["return_to_volatility_ratio"]["value"]["exact_square"],
            "funded_mean_over_economic_sd_mutation": mut,
            "derivation": "the ratio's denominator is the SAME series' sd; funding halves both "
            "the mean and the sd, so "
            "the ratio is invariant, while mixing the funded mean with the economic sd (the "
            "mutation) "
            "would inflate it by 2x; both conventions are kept under separate labels",
        },
    }
    return doc


# ---------------------------------------------------------------- 06 constituents
def build_06():
    cases = []
    for i, m in enumerate(CONST_MONTHS):
        cs = CONST_C[i]
        bs = CONST_B[i]
        rec = {
            "month": m,
            "candidate": sorted(f"S{x:02d}" for x in cs) if cs is not None else None,
            "benchmark": sorted(f"S{x:02d}" for x in bs) if bs is not None else None,
            "benchmark_missing_reason": CONST_REASON.get(m),
        }
        if bs is None:
            rec["status"] = "not_computable"
            rec["code"] = "CONSTITUENT_OVERLAP_NOT_COMPUTABLE_MISSING_SIDE"
            rec["derivation"] = (
                "the benchmark does not publish constituents this month (outage): not computable, "
                "never 0"
            )
        elif len(cs) == 0 and len(bs) == 0:
            rec["status"] = "not_computable"
            rec["code"] = "CONSTITUENT_OVERLAP_NOT_COMPUTABLE_EMPTY_BOTH_SIDES"
            rec["derivation"] = (
                "both held-name sets are empty: Jaccard is 0/0, not computable, never 0"
            )
        else:
            inter = len(cs & bs)
            union = len(cs | bs)
            rec["status"] = "computed"
            rec["intersection"] = inter
            rec["union"] = union
            rec["jaccard"] = num(Fraction(inter, union))
            rec["derivation"] = (
                f"|A and B| = {inter}, |A or B| = {union}, Jaccard = {inter}/{union} = "
                f"{fstr(Fraction(inter, union))}"
            )
        cases.append(rec)
    doc = {
        "schema_version": 1,
        "fixture": "wp12/06_constituents",
        "guide_refs": ["G p.12"],
        "conditional_on": ["FR9"],
        "description": "constituent overlap (Jaccard of held-name sets) where both sides publish; "
        "a missing side is "
        "not computable, never 0",
        "cases": cases,
        "contrast_note": "2024-02 has disjoint sets and a DEFINED Jaccard of 0; 2024-04 has a "
        "missing side and is NOT "
        "COMPUTABLE; the two must not be conflated",
    }
    return doc


# ---------------------------------------------------------------- 07 units
def build_07():
    conv = [p / 100 for p in UNIT_PERCENT]
    twin = list(conv)
    dbl = [p / 10000 for p in UNIT_PERCENT]
    m_ok = metric_block(UNIT_BENCH, conv)
    m_ok["derivation"] = (
        "metrics computed from the percent-form input after its single conversion to decimal"
    )
    m_tw = metric_block(UNIT_BENCH, twin)
    m_tw["derivation"] = "metrics of the decimal twin (no conversion) -- must be identical"
    m_dbl = metric_block(UNIT_BENCH, dbl)
    m_dbl["derivation"] = "metrics of the double-converted mutation -- must differ"
    doc = {
        "schema_version": 1,
        "fixture": "wp12/07_units",
        "guide_refs": ["G p.9", "G p.12"],
        "conditional_on": ["FR11"],
        "description": "percent -> decimal converted exactly once; metrics from a percent-form "
        "input equal those "
        "from the decimal twin; a double-converted series would differ",
        "percent_input": {
            "unit": "percent",
            "values": [num(v) for v in UNIT_PERCENT],
            "conversion": "divide by 100 exactly once",
            "derivation": "each percent value is converted with /100; the conversion is recorded "
            "on the "
            "series (conversions_applied = 1) and never repeated downstream",
        },
        "converted_decimal": {
            "unit": "decimal",
            "conversions_applied": 1,
            "values": [num(v) for v in conv],
            "derivation": "2.5 -> 0.025, -1 -> -0.01, 0.5 -> 0.005, 1 -> 0.01, 0.125 -> 0.00125",
        },
        "decimal_twin": {
            "unit": "decimal",
            "conversions_applied": 0,
            "values": [num(v) for v in twin],
            "derivation": "the same decimal values supplied directly",
        },
        "metrics_from_percent_input": m_ok,
        "metrics_from_decimal_twin": m_tw,
        "single_conversion_proof": {
            "metrics_equal": all(
                m_ok[k] == m_tw[k]
                for k in ("mean_candidate", "mean_benchmark", "mean_ratio", "beta", "alpha")
            ),
            "derivation": "identical metric values from the percent input and the decimal twin "
            "prove the conversion "
            "happened exactly once",
        },
        "double_conversion_mutation": {
            "unit": "decimal (percent divided twice)",
            "values": [num(v) for v in dbl],
            "metrics": {
                "mean_candidate": m_dbl["mean_candidate"],
                "mean_ratio": m_dbl["mean_ratio"],
                "beta": m_dbl["beta"],
            },
            "derivation": "dividing twice gives a different mean (100x smaller) and a different "
            "beta: a silent double "
            "conversion is detectable",
            "differs_from_single_conversion": m_dbl["mean_candidate"] != m_ok["mean_candidate"],
        },
    }
    return doc


FILES = [
    ("00_inputs.yaml", build_00),
    ("01_alignment.yaml", build_01),
    ("02_metrics.yaml", build_02),
    ("03_rolling.yaml", build_03),
    ("04_bootstrap.yaml", build_04),
    ("05_portfolio_conventions.yaml", build_05),
    ("06_constituents.yaml", build_06),
    ("07_units.yaml", build_07),
]


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, fn in FILES:
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as fh:
            yaml.safe_dump(
                fn(), fh, sort_keys=False, default_flow_style=False, width=118, allow_unicode=True
            )
        sys.stdout.write(f"wrote {os.path.join(OUT, name)}\n")


if __name__ == "__main__":
    main()
