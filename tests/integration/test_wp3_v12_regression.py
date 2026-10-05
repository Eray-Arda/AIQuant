"""v1.3 must not move any v1.2 result: random UNSEGMENTED scenarios pinned against v1.2.

The pins below were produced by running the same generator through the v1.2 reference simulator
(the engine at commit fdfb10c, taken with ``git archive``, before conventions v1.3 and the
segment overlay were implemented) and recording ``events_hash`` plus the labels, or the named
rejection. This test re-runs the generator through the current engines and requires
byte-identical hashes and labels and the same rejection codes: "an unsegmented scenario with equal
inputs gives identical results to v1.2" (D69, fixture 17 at random). The generator uses
``random.Random(seed)`` only (no hypothesis, no clock): every seed is a fixed scenario. The
float64 engine is checked against the exact one within 1e-9 (its bytes are not pinned: they are
platform arithmetic, not a contract).

Regenerating the pins is a decision: it means the accounting of unsegmented scenarios changed.
"""

from __future__ import annotations

import hashlib
import math
import random
from decimal import Decimal
from typing import Any

import pytest

from aiquant.engine.canonical import events_hash
from aiquant.engine.errors import ScenarioError
from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import parse_scenario
from aiquant.engine.vector_engine import run_vector

IDS = ("A", "B", "C")
DATES = (
    "2024-02-01",
    "2024-02-02",
    "2024-02-05",
    "2024-02-06",
    "2024-02-07",
    "2024-02-08",
    "2024-02-09",
    "2024-02-12",
)
N_CASES = 120


def _dec(cents: int) -> Decimal:
    return Decimal(cents).scaleb(-2)


def case_doc(seed: int) -> dict[str, Any]:
    """A deterministic random unsegmented scenario (flat targets, holes, overrides, actions)."""
    rng = random.Random(seed)  # noqa: S311 (a fixed, reproducible scenario generator, no secrets)
    n_assets = rng.randint(1, 3)
    ids = IDS[:n_assets]
    n = rng.randint(4, len(DATES))
    dates = DATES[:n]
    quotes: list[dict[str, Any]] = [{} for _ in dates]
    for asset in ids:
        close = rng.randint(2000, 20000)
        for t in range(n):
            open_px = max(100, close * rng.randint(88, 114) // 100)
            close = max(100, open_px * rng.randint(88, 114) // 100)
            if rng.random() < 0.15:
                quotes[t][asset] = {"open": None, "close": None, "missing_reason": "no_trade"}
            else:
                quotes[t][asset] = {"open": _dec(open_px), "close": _dec(close)}
    labelled = rng.random() < 0.3
    decisions = sorted(rng.sample(range(n - 1), rng.randint(1, min(3, n - 1))))
    targets: list[dict[str, Any]] = []
    for t in decisions:
        if labelled:
            sign = rng.choice([1, -1])
            weights = {a: Decimal(0) for a in ids}
            if n_assets >= 2:
                weights[ids[0]], weights[ids[1]] = Decimal("0.5") * sign, Decimal("-0.5") * sign
        else:
            weights = {
                a: Decimal(rng.choice(["-0.2", "-0.1", "0", "0", "0.1", "0.2", "0.3"])) for a in ids
            }
        targets.append({"decision_date": dates[t], "weights": weights})
    dividends: list[dict[str, Any]] = []
    splits: list[dict[str, Any]] = []
    taken: set[tuple[str, int]] = set()
    for _ in range(rng.randint(0, 3)):
        asset, t = rng.choice(ids), rng.randrange(n)
        if (asset, t) not in taken:
            taken.add((asset, t))
            dividends.append(
                {
                    "asset": asset,
                    "ex_date": dates[t],
                    "amount_per_share": _dec(rng.randint(10, 400)),
                }
            )
    for _ in range(rng.randint(0, 2)):
        asset, t = rng.choice(ids), rng.randrange(n)
        if (asset, t) not in taken:
            taken.add((asset, t))
            splits.append(
                {
                    "asset": asset,
                    "effective_date": dates[t],
                    "ratio_new_shares_per_old": Decimal(rng.randint(2, 4)),
                }
            )
    terminals: list[dict[str, Any]] = []
    if rng.random() < 0.3 and n >= 3:
        asset, t = rng.choice(ids), rng.randint(1, n - 1)
        for s in range(t, n):
            quotes[s][asset] = {"open": None, "close": None, "missing_reason": "terminated"}
        dividends = [d for d in dividends if not (d["asset"] == asset and d["ex_date"] >= dates[t])]
        splits = [
            x for x in splits if not (x["asset"] == asset and x["effective_date"] >= dates[t])
        ]
        mode = rng.choice(["known", "unresolved", "none"])
        if mode == "known":
            terminals.append(
                {
                    "asset": asset,
                    "effective_date": dates[t],
                    "proceeds_per_share": _dec(rng.randint(0, 15000)),
                    "recovery_scenarios": [],
                }
            )
        elif mode == "unresolved":
            targets = [x for x in targets if dates.index(x["decision_date"]) + 1 < t]
            dividends = [d for d in dividends if d["ex_date"] <= dates[t]]
            splits = [x for x in splits if x["effective_date"] <= dates[t]]
            terminals.append(
                {
                    "asset": asset,
                    "effective_date": dates[t],
                    "proceeds_per_share": None,
                    "recovery_scenarios": [Decimal("0.0"), Decimal("0.5")],
                }
            )
    exec_sessions = {dates[dates.index(x["decision_date"]) + 1] for x in targets}
    overrides = [
        {"session": day, "asset": a, "status": "unfilled", "reason_code": "no_trade"}
        for day in sorted(exec_sessions)
        for a in ids
        if rng.random() < 0.2 and quotes[dates.index(day)][a]["open"] is not None
    ]
    inputs: dict[str, Any] = {
        "currency": "USD",
        "starting_cash": Decimal(rng.randint(500, 5000)),
        "cost_rate": {
            "fee": Decimal("0.0005"),
            "half_spread": Decimal("0.0002"),
            "slippage": Decimal("0.0003"),
            "total": Decimal("0.001"),
        },
        "borrow_rate_daily": Decimal(rng.choice(["0", "0.0001", "0.0004"])),
        "cash_rate_daily": Decimal(0),
        "assets": [{"id": a, "price_basis": "raw"} for a in ids],
        "sessions": [{"date": d, "quotes": q} for d, q in zip(dates, quotes, strict=True)],
        "dividends": dividends,
        "splits": splits,
        "terminal_events": terminals,
        "targets": targets,
        "fill_overrides": overrides,
    }
    if labelled:
        inputs["portfolio_label"] = "FUNDED_RESEARCH_PORTFOLIO"
    provenance = rng.choice([None, "absent", "FEED"])
    if provenance == "FEED":
        inputs["borrow_data_provenance"] = "FEED"
    elif provenance is None:
        inputs["borrow_data_provenance"] = None
    return {"schema_version": Decimal(1), "scenario": "random", "inputs": inputs}


def case_digest(seed: int) -> str:
    """``<events hash>|<labels>`` of the exact engine, or ``ERR:<code>`` for a rejection."""
    try:
        scenario = parse_scenario(case_doc(seed))
        result = simulate(scenario)
    except ScenarioError as error:
        return f"ERR:{error.code}"
    return f"{events_hash(result.events)[:16]}|{','.join(result.labels)}"


def overall_digest() -> str:
    """One hash over all cases (a quick fingerprint to compare generator runs)."""
    text = "\n".join(f"{seed}:{case_digest(seed)}" for seed in range(N_CASES))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


#: seed -> digest produced by the v1.2 engine (see the module docstring); filled in below.
V12_PINS: dict[int, str] = {
    0: "8fd6014d86701c06|cost_scenario",
    1: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    2: "7e771b616980f461|",
    3: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    4: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    5: "d9d3c7b242364694|FUNDED_RESEARCH_PORTFOLIO",
    6: "4ff139f3ef7a7353|",
    7: "61a6e7b73c822209|",
    8: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    9: "ERR:TERMINATED_WITHOUT_EVENT",
    10: "ERR:TERMINATED_WITHOUT_EVENT",
    11: "ERR:TERMINATED_WITHOUT_EVENT",
    12: "73277be7b32846ed|cost_scenario",
    13: "7cd92be2b2a7db69|",
    14: "7a1a4fefc49545be|",
    15: "002250b6c1c64065|",
    16: "6ff4f659738b9062|",
    17: "f004776cb479ae48|cost_scenario",
    18: "69a0ff340500d307|",
    19: "74c0e1b782e50f28|cost_scenario",
    20: "ERR:TERMINATED_WITHOUT_EVENT",
    21: "2fb6f6a65f5419e0|cost_scenario",
    22: "ERR:TERMINATED_WITHOUT_EVENT",
    23: "c92557802c9c712f|FUNDED_RESEARCH_PORTFOLIO",
    24: "9513f2648733f74b|",
    25: "d4945a9169418ffa|",
    26: "6c06c952044a9375|cost_scenario",
    27: "7e8578c3026ef0e5|",
    28: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    29: "4238c4d43f702f2e|",
    30: "bee586dba26e301a|",
    31: "c630813910dd47fd|",
    32: "1b496267a56c5dd5|",
    33: "d2ac681d93255223|",
    34: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    35: "76f793f6367846b4|",
    36: "134cdf1742d58758|",
    37: "23c4e45300b8d2a4|cost_scenario",
    38: "2b59673725ac20f9|FUNDED_RESEARCH_PORTFOLIO,cost_scenario",
    39: "ERR:TERMINATED_WITHOUT_EVENT",
    40: "3422c4aa8aa35751|",
    41: "96b9ac9e988d4329|FUNDED_RESEARCH_PORTFOLIO",
    42: "c7a5453883955e61|",
    43: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    44: "34b65bf404a13525|",
    45: "db82c36e685d970b|cost_scenario",
    46: "986930dcc1bb2b67|",
    47: "92786829cf7451de|",
    48: "420a667d019c299c|FUNDED_RESEARCH_PORTFOLIO,cost_scenario",
    49: "37f74c3bc1cac16f|",
    50: "9ceabece049a4aff|FUNDED_RESEARCH_PORTFOLIO",
    51: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    52: "acc0921e02b401f4|FUNDED_RESEARCH_PORTFOLIO,cost_scenario",
    53: "3dc0eba27fee3883|cost_scenario",
    54: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    55: "ERR:TERMINATED_WITHOUT_EVENT",
    56: "47cfa0e749621485|cost_scenario",
    57: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    58: "6efc609132eb78bd|",
    59: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    60: "bb131ee9ec007345|",
    61: "d51373421b32f78c|",
    62: "3ad28a7b3b76e448|cost_scenario",
    63: "e049f61eb9446a92|",
    64: "ffe89c116f234073|",
    65: "8c5ff8d2c9379dbe|",
    66: "603f5c72ede0ace4|",
    67: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    68: "38b6b0fe3e061f40|FUNDED_RESEARCH_PORTFOLIO",
    69: "d5189ea5139e00b2|",
    70: "d1d9172868c73303|cost_scenario",
    71: "7f16529d817d67b8|FUNDED_RESEARCH_PORTFOLIO",
    72: "f3392e157d1ae5d3|",
    73: "ERR:TERMINATED_WITHOUT_EVENT",
    74: "78b7791da3fb13c8|FUNDED_RESEARCH_PORTFOLIO",
    75: "ea3c35ff918a4545|",
    76: "4c9c9d97da6486ab|FUNDED_RESEARCH_PORTFOLIO,cost_scenario",
    77: "ec0c405b5daed77d|",
    78: "bbcbe2125da04e63|",
    79: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    80: "4a205d4704a63fa7|cost_scenario",
    81: "f372a00fcebe78fb|",
    82: "2d0f19dc1ee433a5|cost_scenario",
    83: "a29ea8762238ca9b|",
    84: "a4ffa2768de2ee9d|",
    85: "ERR:TERMINATED_WITHOUT_EVENT",
    86: "c5e0082be86de372|",
    87: "6cbc1a984b10be70|",
    88: "2c73ba6dc3b73fdb|",
    89: "de31725bda451303|",
    90: "cbb981701495e764|",
    91: "8bf432323b21e639|",
    92: "1addf5c223cad5ce|",
    93: "7b8a207a7cbcd50c|",
    94: "6eba91bca7e4396a|FUNDED_RESEARCH_PORTFOLIO,cost_scenario",
    95: "816d168d246ec5cb|",
    96: "060d24e37c219c2f|FUNDED_RESEARCH_PORTFOLIO,cost_scenario",
    97: "ERR:TERMINATED_WITHOUT_EVENT",
    98: "b50d0927f0eba6ad|",
    99: "f8bba9304ec40fa1|",
    100: "d4d9c19bf3be95ee|",
    101: "b2b0019c63405e0b|cost_scenario",
    102: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    103: "bfbe1a114aeeec97|",
    104: "255362782f8818dd|",
    105: "25c0b0f49e6fdd3e|",
    106: "09a70a08715fcade|cost_scenario",
    107: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    108: "99e45e732596afa4|",
    109: "c7366924ad7afaea|",
    110: "ERR:TERMINATED_WITHOUT_EVENT",
    111: "7e0f02bf493c846f|",
    112: "cb899d7f1044c8a6|",
    113: "ERR:PORTFOLIO_LABEL_EXPOSURE_MISMATCH",
    114: "204ba810facaea83|",
    115: "fdc708367164b5fb|cost_scenario",
    116: "5526e9327336301c|",
    117: "4ed5c9cff364b82d|",
    118: "f167db30615fc909|FUNDED_RESEARCH_PORTFOLIO",
    119: "0bf5c6d0ab376341|",
}
V12_OVERALL = "cd4cc2ac07a0b4b06c49d6e52fb4ef94458101af6bae3f91ddac075eb18e2033"


def test_the_pins_cover_every_case() -> None:
    assert set(V12_PINS) == set(range(N_CASES))
    outcomes = list(V12_PINS.values())
    assert sum(1 for v in outcomes if not v.startswith("ERR:")) >= N_CASES // 2
    assert any(v.startswith("ERR:") for v in outcomes)  # rejections are pinned too
    assert any("FUNDED_RESEARCH_PORTFOLIO" in v for v in outcomes)
    assert any(v.endswith("|cost_scenario") for v in outcomes)


@pytest.mark.parametrize("seed", range(N_CASES))
def test_unsegmented_results_are_identical_to_v12(seed: int) -> None:
    assert case_digest(seed) == V12_PINS[seed]


def test_the_v12_fingerprint_of_all_cases() -> None:
    assert overall_digest() == V12_OVERALL


@pytest.mark.parametrize("seed", range(0, N_CASES, 4))
def test_the_float_engine_follows_the_exact_one_on_the_pinned_cases(seed: int) -> None:
    try:
        scenario = parse_scenario(case_doc(seed))
        result = simulate(scenario)
    except ScenarioError:
        return
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    assert vec.labels == result.labels
    assert vec.segments is None
    for event in result.events:
        if event["type"] == "close" and event.get("status") != "UNRESOLVED_TERMINAL":
            t = scenario.session_dates.index(event["session"])
            assert math.isclose(float(event["equity"]), vec.equity[t], rel_tol=1e-9, abs_tol=1e-9)
