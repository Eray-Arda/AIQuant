"""WP9 momentum signal and diagnostic portfolio against the hand fixtures (independent oracle).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything
   else runs (the fixtures are owned by the independent fixture author, [G p.8]).
2. Fixture 01: the eleven returns, the product, the signal and the TR-ratio identity of every
   security at both formation dates, compared on the exact fraction; the month-end sessions
   (weekend, Good Friday, early close); the TR builder reproduces the fixture TR levels from
   split-adjusted closes plus dividends.
3. Fixture 02: every exclusion with its reason code and detail code, the invalid return months,
   the valid return count, eligible names, counts.
4. Fixture 03: ranking with ties, legs, weights, leg returns, spread, funded return, and the next
   open execution of the frozen targets in the WP3 engine.
5. Fixture 04: minimum counts, unavailable encoding, no back-fill, allocation table.
6. Fixture 05: two formation dates, full rankings, named probes, legs.
7. Every mutation reference value of the fixtures is reproduced by a deliberately wrong test
   helper (so the comparison is shown to be sensitive) and asserted NOT to be what the
   implementation produces.
8. The float64 STATISTICS path agrees with the exact signal values within 1e-10 ([G p.12]); it never
   forms a portfolio (D53).

The implementation never reads ``expected``; only this test does.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import PORTFOLIO_LABELS, parse_scenario
from aiquant.engine.vector_engine import run_vector
from aiquant.equity.returns import RAW_PRICE_BASIS
from aiquant.factors.errors import FactorError, FactorErrorCode
from aiquant.factors.momentum import (
    MissingMonth,
    MonthEndObservation,
    PriceBasis,
    SignalResult,
    build_month_end_tr_index,
    compute_signal,
    compute_universe_signals,
    form_momentum_portfolio,
    signal_window,
)
from aiquant.factors.months import (
    formation_session,
    month_end_session,
    month_label,
    month_ordinal,
)
from aiquant.factors.portfolios import (
    LegName,
    PortfolioLabel,
    ReturnPath,
    StaleMark,
    UnavailableMonth,
    Wp8Gate,
    academic_holding_result,
    form_rebalance,
    freeze_targets,
    holding_period_returns,
    leg_size,
    rank_signals,
)
from aiquant.storage.reasons import MissingReason

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "hand" / "wp9"
MANIFEST = FIXTURE_DIR / "MANIFEST.sha256"
#: Absolute tolerance for the float64 path, [G p.12] (small Float64 fixtures).
FLOAT_TOLERANCE_ABS = 1e-10
#: Month ordinal of fixture month m = 1 (2023-01); fixture month m has ordinal ``BASE + m - 1``.
BASE = month_ordinal(2023, 1)
EXPECTED_FILES = (
    "01_signal_identity.yaml",
    "02_missing_month.yaml",
    "03_ranking_and_legs.yaml",
    "04_min_count.yaml",
    "05_two_dates_manual.yaml",
    "SCHEMA.md",
    "verify_oracle.py",
)


# --------------------------------------------------------------------------- manifest guard


def _manifest_entries() -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            entries[name.strip().lstrip("*")] = digest
    return entries


def _manifest_problems() -> list[str]:
    """Equivalent of ``sha256sum -c MANIFEST.sha256`` plus a check that no file is unlisted."""
    entries = _manifest_entries()
    problems: list[str] = []
    for name, digest in sorted(entries.items()):
        path = FIXTURE_DIR / name
        if not path.is_file():
            problems.append(f"{name}: listed in the manifest but missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: SHA-256 differs from MANIFEST.sha256 (fixture modified)")
    on_disk = {p.name for p in FIXTURE_DIR.iterdir() if p.name != MANIFEST.name}
    problems.extend(
        f"{n}: file not listed in MANIFEST.sha256" for n in sorted(on_disk - set(entries))
    )
    return problems


@pytest.fixture(scope="module", autouse=True)
def _manifest_guard() -> None:
    problems = _manifest_problems()
    if problems:
        pytest.fail("FIXTURE MANIFEST VIOLATED: " + "; ".join(problems), pytrace=False)


def test_manifest_intact() -> None:
    assert sorted(_manifest_entries()) == sorted(EXPECTED_FILES)
    assert _manifest_problems() == []


# --------------------------------------------------------------------------- loading helpers


def _load(name: str) -> dict[str, Any]:
    loaded = yaml.safe_load((FIXTURE_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def frac(node: Mapping[str, Any]) -> Fraction:
    """The exact value of a ``{fraction, decimal, decimal_is_exact}`` node."""
    return Fraction(str(node["fraction"]))


def ordinal(m: int) -> int:
    """Month ordinal of fixture month ``m`` (1 = 2023-01)."""
    return BASE + m - 1


def history(security: Mapping[str, Any], *, kind: str = "exact") -> dict[int, Any]:
    """TR history of a fixture security: exact ``Fraction`` or ``float`` levels, missing marked."""
    reasons: Mapping[str, str] = security.get("missing_reasons", {})
    out: dict[int, Any] = {}
    for position, value in enumerate(security["tr"]):
        m = position + 1
        if value is None:
            out[ordinal(m)] = MissingMonth(MissingReason(reasons[f"m{m}"]))
        else:
            out[ordinal(m)] = Fraction(value) if kind == "exact" else float(value)
    return out


def ranked_ids(signals: Mapping[str, Fraction]) -> list[str]:
    """Order by (signal descending, id ascending): the D33 rule, written independently."""
    return [name for name, _ in sorted(signals.items(), key=lambda kv: (-kv[1], kv[0]))]


def _ratio(tr: list[int], numerator_month: int, denominator_month: int) -> Fraction:
    return Fraction(tr[numerator_month - 1], tr[denominator_month - 1]) - 1


def mutated_signals(tr: list[int], t: int) -> dict[str, Fraction | None]:
    """What an off-by-one implementation returns (conventions M03), in fixture month indices."""
    lagged = _ratio(tr, t - 3, t - 14) if t - 14 >= 1 else None
    return {
        "wrong_window_t_minus_11_to_t_minus_1": _ratio(tr, t - 1, t - 12),
        "wrong_twelve_returns_t_minus_12_to_t_minus_1": _ratio(tr, t - 1, t - 13),
        "wrong_window_t_minus_13_to_t_minus_3": lagged,
    }


FORMATION_MONTH = {"A": ordinal(13), "B": ordinal(14)}


# =========================================================================== fixture 01


@pytest.fixture(scope="module")
def fx01() -> dict[str, Any]:
    return _load("01_signal_identity.yaml")


def test_01_month_end_sessions_are_last_nyse_sessions(fx01: dict[str, Any]) -> None:
    for entry in fx01["month_ends"]:
        o = ordinal(entry["m"])
        assert month_label(o) == entry["calendar_month"]
        assert month_end_session(o).isoformat() == entry["month_end_session"]
    for entry in fx01["month_end_edge_cases"]:
        year, month = (int(p) for p in str(entry["calendar_month"]).split("-"))
        assert (
            month_end_session(month_ordinal(year, month)).isoformat()
            == (entry["month_end_session"])
        )


def test_01_formation_dates_and_window_indices(fx01: dict[str, Any]) -> None:
    for formation in fx01["formations"]:
        f = FORMATION_MONTH[formation["id"]]
        assert formation_session(f).isoformat() == formation["formation_session"]
        window = signal_window(f)
        idx = formation["index_map"]
        assert window.holding_month == ordinal(idx["t"])
        assert window.formation_month == window.skipped_month == ordinal(idx["t_minus_1"])
        assert window.return_months[0] == ordinal(idx["t_minus_12"])
        assert window.return_months[-1] == ordinal(idx["t_minus_2"])
        assert window.tr_months[0] == ordinal(idx["t_minus_13"])
        assert len(window.return_months) == 11
        assert len(window.tr_months) == 12


def test_01_signal_identity_every_security_both_dates(fx01: dict[str, Any]) -> None:
    securities = {s["id"]: s for s in fx01["securities"]}
    for formation in fx01["formations"]:
        f = FORMATION_MONTH[formation["id"]]
        for exp in formation["expected"]:
            result = compute_signal(exp["security"], history(securities[exp["security"]]), f)
            assert exp["validity_rule"] == result.validity_rule.value
            assert exp["eligible"] is True
            assert result.eligible
            assert result.status.value == "selected"  # fixture 01 lists eligible only
            assert result.window_returns is not None
            assert result.signal is not None
            assert len(exp["window_returns"]) == len(result.window_returns) == 11
            for row, value in zip(exp["window_returns"], result.window_returns, strict=True):
                assert frac(row["r"]) == value
            product = Fraction(1)
            for value in result.window_returns:
                product *= 1 + value
            assert frac(exp["product_of_one_plus_r"]) == product
            assert frac(exp["signal_product_minus_one"]) == product - 1 == result.signal
            assert frac(exp["signal_tr_ratio_identity"]) == result.identity_ratio
            assert frac(exp["signal"]) == result.signal
            assert result.signal == result.identity_ratio  # the [G p.10] identity, exactly
            assert result.valid_return_count == 11
            assert result.missing_month_ends == ()
            assert result.invalid_return_months == ()


def test_01_fixture_mutations_are_reproduced_and_not_produced(fx01: dict[str, Any]) -> None:
    securities = {s["id"]: s for s in fx01["securities"]}
    for formation in fx01["formations"]:
        f = FORMATION_MONTH[formation["id"]]
        t = formation["index_map"]["t"]
        for exp in formation["expected"]:
            tr = securities[exp["security"]]["tr"]
            result = compute_signal(exp["security"], history(securities[exp["security"]]), f)
            wrong = mutated_signals(tr, t)
            for name, reference in exp["mutations"].items():
                if name in wrong:
                    if reference["value"] is None:
                        assert wrong[name] is None  # needs a month 0 that the fixture lacks
                        continue
                    # the wrong helper reproduces the fixture's wrong value ...
                    assert wrong[name] == frac(reference["value"])
                # ... and the implementation does not produce it
                if reference["value"] is not None:
                    assert result.signal != frac(reference["value"]), (exp["security"], name)
                    assert result.identity_ratio != frac(reference["value"])


def test_01_formation_b_lagged_window_equals_formation_a_signal(fx01: dict[str, Any]) -> None:
    """The lagged-window mutation at B is exactly A's signal: a convenient cross-check."""
    securities = {s["id"]: s for s in fx01["securities"]}
    for sid, security in securities.items():
        a = compute_signal(sid, history(security), FORMATION_MONTH["A"])
        b = compute_signal(sid, history(security), FORMATION_MONTH["B"])
        lagged = _ratio(security["tr"], 12, 1)
        assert a.signal == lagged
        assert b.signal != lagged


def test_01_rankings_correct_and_wrong_window_differ(fx01: dict[str, Any]) -> None:
    securities = {s["id"]: s for s in fx01["securities"]}
    for formation in fx01["formations"]:
        f = FORMATION_MONTH[formation["id"]]
        t = formation["index_map"]["t"]
        signals: dict[str, Fraction] = {}
        wrong_signals: dict[str, Fraction] = {}
        for sid, security in securities.items():
            result = compute_signal(sid, history(security), f)
            assert result.signal is not None
            signals[sid] = result.signal
            wrong = mutated_signals(security["tr"], t)["wrong_window_t_minus_11_to_t_minus_1"]
            assert wrong is not None
            wrong_signals[sid] = wrong
        impl_order = [r.id for r in rank_signals(signals, 0)]
        assert impl_order == formation["ranking_descending_signal_correct"]["order"]
        wrong = formation["ranking_with_wrong_window_t_minus_11_to_t_minus_1"]
        assert wrong["differs_from_correct"] is True
        assert ranked_ids(wrong_signals) == wrong["order"]  # the wrong helper reproduces it
        assert impl_order != wrong["order"]  # the implementation does not produce it


def _observations_from_prices(
    start_month: int,
    closes: list[Fraction],
    dividends: Mapping[int, tuple[Fraction, ...]] | None = None,
) -> list[MonthEndObservation[Fraction]]:
    dividends = dividends or {}
    return [
        MonthEndObservation(
            month=ordinal(start_month + i),
            session=month_end_session(ordinal(start_month + i)),
            close_split_adjusted=close,
            missing_reason=None,
            dividends_split_adjusted=dividends.get(start_month + i, ()),
        )
        for i, close in enumerate(closes)
    ]


def _check(fx01: dict[str, Any], check_id: str) -> dict[str, Any]:
    (check,) = (c for c in fx01["corporate_action_checks"] if c["id"] == check_id)
    return check  # type: ignore[no-any-return]


def test_01_split_month_builder_matches_fixture_and_trap_differs(fx01: dict[str, Any]) -> None:
    check = _check(fx01, "split_S002_m6")
    s002 = next(s for s in fx01["securities"] if s["id"] == "S002")
    tr = s002["tr"]
    # Split-adjusted closes on the post-split basis: raw 100 before the split is 50 adjusted and the
    # month-end close of month 6 is 55 (fixture inputs); every other month is TR / 4 (no dividend).
    closes = [Fraction(v, 4) for v in tr]
    assert closes[4] == 50
    assert closes[5] == 55
    index = build_month_end_tr_index(
        "S002",
        _observations_from_prices(1, closes),
        price_basis=PriceBasis.SPLIT_ADJUSTED,
        base_level=Fraction(tr[0]),
    )
    assert [index[ordinal(m)] for m in range(1, 15)] == [Fraction(v) for v in tr]
    monthly = Fraction(tr[5], tr[4]) - 1
    assert monthly == frac(check["expected_monthly_return"])
    assert index[ordinal(6)] / index[ordinal(5)] - 1 == frac(check["expected_monthly_return"])
    # The trap: raw closes mixed across the split (pre-split 100 vs post-split 55).
    trap_closes = [c * 2 if i < 5 else c for i, c in enumerate(closes)]
    trapped = build_month_end_tr_index(
        "S002",
        _observations_from_prices(1, trap_closes),
        price_basis=PriceBasis.SPLIT_ADJUSTED,
        base_level=Fraction(tr[0]),
    )
    trap_return = trapped[ordinal(6)] / trapped[ordinal(5)] - 1
    assert trap_return == frac(check["trap_unadjusted_return"])
    assert trap_return != index[ordinal(6)] / index[ordinal(5)] - 1
    # Its signal is the fixture's split_ignored mutation value, and the correct pipeline differs.
    formation_a = next(f for f in fx01["formations"] if f["id"] == "A")
    s002_a = next(e for e in formation_a["expected"] if e["security"] == "S002")
    mutation = frac(s002_a["mutations"]["split_ignored_signal"]["value"])
    wrong = compute_signal("S002", trapped, FORMATION_MONTH["A"])
    right = compute_signal("S002", index, FORMATION_MONTH["A"])
    assert wrong.signal == mutation
    assert right.signal == frac(s002_a["signal"]) != mutation


def test_01_dividend_month_builder_matches_fixture_and_traps_differ(fx01: dict[str, Any]) -> None:
    check = _check(fx01, "dividend_S003_m9")
    s003 = next(s for s in fx01["securities"] if s["id"] == "S003")
    tr = s003["tr"]
    # Closes: TR/3 up to month 8 (raw 50 at month 8), 51 at month 9 with a dividend of 1, then the
    # close follows the TR growth (no further dividend).
    closes = [Fraction(v, 3) for v in tr[:8]]
    assert closes[7] == 50
    closes.append(Fraction(51))
    for m in range(10, 15):
        closes.append(closes[-1] * Fraction(tr[m - 1], tr[m - 2]))
    index = build_month_end_tr_index(
        "S003",
        _observations_from_prices(1, closes, {9: (Fraction(1),)}),
        price_basis=PriceBasis.SPLIT_ADJUSTED,
        base_level=Fraction(tr[0]),
    )
    assert [index[ordinal(m)] for m in range(1, 15)] == [Fraction(v) for v in tr]
    assert index[ordinal(9)] / index[ordinal(8)] - 1 == frac(check["expected_monthly_return"])
    # Trap: dividend dropped.
    dropped = build_month_end_tr_index(
        "S003",
        _observations_from_prices(1, closes),
        price_basis=PriceBasis.SPLIT_ADJUSTED,
        base_level=Fraction(tr[0]),
    )
    assert dropped[ordinal(9)] / dropped[ordinal(8)] - 1 == frac(check["trap_price_only_return"])
    formation_a = next(f for f in fx01["formations"] if f["id"] == "A")
    s003_a = next(e for e in formation_a["expected"] if e["security"] == "S003")
    mutation = frac(s003_a["mutations"]["dividend_dropped_signal"]["value"])
    assert compute_signal("S003", dropped, FORMATION_MONTH["A"]).signal == mutation
    assert compute_signal("S003", index, FORMATION_MONTH["A"]).signal == frac(s003_a["signal"])
    assert frac(s003_a["signal"]) != mutation


# =========================================================================== fixture 02


@pytest.fixture(scope="module")
def fx02() -> dict[str, Any]:
    return _load("02_missing_month.yaml")


def _month_of(entry: Mapping[str, Any]) -> int:
    return ordinal(int(entry["m"]))


def test_02_exclusions_reasons_and_signals(fx02: dict[str, Any]) -> None:
    securities = {s["id"]: s for s in fx02["securities"]}
    for formation in fx02["formations"]:
        f = FORMATION_MONTH[formation["id"]]
        for exp in formation["expected"]:
            sid = exp["security"]
            result = compute_signal(sid, history(securities[sid]), f)
            assert exp["eligible"] is result.eligible
            assert exp["status"] == result.status.value
            if exp["status"] == "selected":
                assert result.signal == frac(exp["signal"])
                assert result.signal == result.identity_ratio
                assert result.reason is None
                assert result.detail is None
                # B6: the fixture also lists missing months after the formation close (month m14
                # for formation A); those are information the formation does not have.
                expected_outside = [
                    (_month_of(e), MissingReason(e["reason_code"]))
                    for e in exp["missing_month_ends_outside_window"]
                ]
                known = [(m, r) for m, r in expected_outside if m <= f]
                later = [(m, r) for m, r in expected_outside if m > f]
                assert [(e.month, e.reason) for e in result.missing_outside_window] == known
                assert all(m > f for m, _ in later)
                continue
            assert exp["signal"] is None
            assert result.signal is None
            assert result.window_returns is None
            assert result.identity_ratio is None
            assert result.reason is not None
            assert result.reason.value == exp["reason_code"]
            assert result.detail is not None
            assert result.detail.value == exp["detail"]
            assert [(e.month, e.reason.value) for e in result.missing_month_ends] == [
                (_month_of(e), e["reason_code"])
                for e in exp["missing_month_ends_in_required_range"]
            ]
            assert list(result.invalid_return_months) == [
                ordinal(int(e["k"])) for e in exp["invalid_return_months"]
            ]
            assert result.valid_return_count == exp["valid_return_count"]
            assert result.validity_rule.value == formation["expected"][0].get(
                "validity_rule", "ALL_11_RETURNS_VALID"
            )


def test_02_missing_as_zero_and_other_rules_are_not_produced(fx02: dict[str, Any]) -> None:
    securities = {s["id"]: s for s in fx02["securities"]}
    for formation in fx02["formations"]:
        f = FORMATION_MONTH[formation["id"]]
        t = formation["index_map"]["t"]
        for exp in formation["expected"]:
            if exp["status"] != "excluded":
                continue
            sid = exp["security"]
            result = compute_signal(sid, history(securities[sid]), f)
            zero_value = frac(exp["mutation_missing_returns_treated_as_zero"]["value"])
            assert result.signal is None  # there is no signal that could equal the wrong one
            assert result.signal != zero_value
            # The informational ENDPOINTS_ONLY output is not adopted (D31): no signal here,
            # although the fixture shows what that other reading would return.
            alt = exp["informational_alternative_rules"]["ENDPOINTS_ONLY"]
            if alt["status"] == "selected":
                tr = securities[sid]["tr"]
                assert Fraction(tr[t - 3], tr[t - 14]) - 1 == frac(alt["signal"])
                assert result.signal is None
            else:
                assert alt["signal"] is None


def test_02_eligible_sets_and_counts(fx02: dict[str, Any]) -> None:
    securities = {s["id"]: s for s in fx02["securities"]}
    histories = {sid: history(s) for sid, s in securities.items()}
    for formation in fx02["formations"]:
        f = FORMATION_MONTH[formation["id"]]
        result = form_momentum_portfolio(histories, sorted(securities), f, synthetic=True)
        assert [s.security_id for s in result.signals if s.eligible] == formation["eligible_ids"]
        assert result.eligible_count == formation["eligible_count"]
        assert result.universe_count == formation["universe_count"]
        assert not result.rebalance.available  # 3 names: below the minimum
        assert result.formation_session.isoformat() == formation_session(f).isoformat()
        assert len(result.exclusions) == formation["universe_count"] - formation["eligible_count"]


def test_02_same_security_eligible_at_one_date_and_excluded_at_the_next(
    fx02: dict[str, Any],
) -> None:
    securities = {s["id"]: s for s in fx02["securities"]}
    s003 = history(securities["S003"])
    assert compute_signal("S003", s003, FORMATION_MONTH["A"]).eligible
    assert not compute_signal("S003", s003, FORMATION_MONTH["B"]).eligible
    s005 = history(securities["S005"])
    assert not compute_signal("S005", s005, FORMATION_MONTH["A"]).eligible
    assert compute_signal("S005", s005, FORMATION_MONTH["B"]).eligible


# =========================================================================== fixture 03


@pytest.fixture(scope="module")
def fx03() -> dict[str, Any]:
    return _load("03_ranking_and_legs.yaml")


def _signals03(fx03: dict[str, Any]) -> dict[str, Fraction]:
    return {n["id"]: frac(n["signal"]) for n in fx03["names"]}


def _returns03(fx03: dict[str, Any]) -> dict[str, Fraction]:
    return {n["id"]: frac(n["next_month_return"]) for n in fx03["names"]}


def test_03_allocation_and_availability(fx03: dict[str, Any]) -> None:
    allocation = fx03["allocation"]
    assert leg_size(allocation["N"]) == allocation["k_floor"]["value"] == allocation["k_used"]
    outcome = form_rebalance(_signals03(fx03), universe_count=100, synthetic=True)
    assert outcome.status.value == fx03["availability"]["status"]
    assert outcome.leg_size == allocation["k_used"]


def test_03_ranking_legs_ties_and_weights(fx03: dict[str, Any]) -> None:
    outcome = form_rebalance(_signals03(fx03), universe_count=100, synthetic=True)
    expected = fx03["expected"]
    assert len(outcome.ranking) == len(expected["ranking"]) == 100
    for row, ranked in zip(expected["ranking"], outcome.ranking, strict=True):
        assert (row["pos"], row["id"], row["leg"]) == (ranked.position, ranked.id, ranked.leg.value)
        assert frac(row["signal"]) == ranked.signal
    assert list(outcome.winners or ()) == expected["winners"]
    assert list(outcome.losers or ()) == expected["losers"]
    by_id = {r.id: r for r in outcome.ranking}
    for tie in expected["tie_resolution"]:
        for sid in tie.get("in_winner_leg", []):
            assert by_id[sid].leg is LegName.WINNER
        for sid in tie.get("out_of_winner_leg", []):
            assert by_id[sid].leg is not LegName.WINNER
        for sid in tie.get("in_loser_leg", []):
            assert by_id[sid].leg is LegName.LOSER
        for sid in tie.get("out_of_loser_leg", []):
            assert by_id[sid].leg is not LegName.LOSER
    weights = expected["weights"]
    for key, label in (
        ("economic_factor_spread", PortfolioLabel.ECONOMIC_FACTOR_SPREAD),
        ("funded_research_portfolio", PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO),
    ):
        chosen = outcome.weights_for(label)
        assert weights[key]["label"] == chosen.label.value
        assert weights[key]["gross_exposure"] == chosen.gross_exposure
        assert frac(weights[key]["winner_weight"]) == chosen.winner_weight
        assert frac(weights[key]["loser_weight"]) == chosen.loser_weight
        assert set(chosen.weights) == set(expected["winners"]) | set(expected["losers"])
        assert sum(chosen.weights.values()) == 0
        assert sum(abs(w) for w in chosen.weights.values()) == chosen.gross_exposure
    assert PortfolioLabel.ECONOMIC_FACTOR_SPREAD.value in PORTFOLIO_LABELS
    assert PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO.value in PORTFOLIO_LABELS


def test_03_holding_month_returns_and_labels(fx03: dict[str, Any]) -> None:
    outcome = form_rebalance(_signals03(fx03), universe_count=100, synthetic=True)
    returns = _returns03(fx03)
    result = holding_period_returns(outcome, returns)  # type: ignore[arg-type]
    expected = fx03["expected"]["holding_month_returns"]
    assert result.path.value == expected["path_label"] == "ACADEMIC_CLOSE_TO_CLOSE_GROSS"
    assert sum(returns[w] for w in outcome.winners or ()) == frac(
        expected["winners_return_sum"]["value"]
    )
    assert sum(returns[w] for w in outcome.losers or ()) == frac(
        expected["losers_return_sum"]["value"]
    )
    assert result.r_high == frac(expected["R_high"]["value"])
    assert result.r_low == frac(expected["R_low"]["value"])
    assert result.economic_spread == frac(expected["economic_spread"]["value"])
    assert expected["economic_spread"]["label"] == "ECONOMIC_FACTOR_SPREAD"
    assert result.funded_return == frac(expected["funded_return"]["value"])
    assert expected["funded_return"]["label"] == "FUNDED_RESEARCH_PORTFOLIO"
    assert expected["funded_equals_half_economic"]["value"] is True
    assert result.funded_return * 2 == result.economic_spread


def test_03_a_stale_mark_reproduces_the_fixture_and_a_lower_mark_moves_r_high_by_hand(
    fx03: dict[str, Any],
) -> None:
    """D68 on fixture 03. The first winner's return r_w is replaced by a stale mark with start close
    100 and no dividend: last valid close 100 (1 + r_w) gives back exactly r_w, so every fixture
    value is reproduced (and one stale mark is counted). A last valid close 5 lower gives
    r_w - 5/100 = r_w - 1/20, so by hand R_high falls by (1/20)/20 = 1/400, the spread by 1/400 and
    the funded return by 1/800."""
    outcome = form_rebalance(_signals03(fx03), universe_count=100, synthetic=True)
    returns: dict[str, Any] = dict(_returns03(fx03))
    plain = holding_period_returns(outcome, returns)
    first = (outcome.winners or ())[0]
    r_w = returns[first]
    returns[first] = MissingMonth(MissingReason.NO_TRADE)
    session = date(
        2024, 2, 14
    )  # a session inside the holding month 2024-02; fixture months are 2023-2024
    month = FORMATION_MONTH["A"] + 1
    same = StaleMark(session, 100 * (1 + r_w), Fraction(100), Fraction(0))
    result = holding_period_returns(
        outcome, returns, holding_month=month, stale_marks={first: same}
    )
    assert (result.r_high, result.r_low) == (plain.r_high, plain.r_low)
    assert result.economic_spread == plain.economic_spread
    assert result.funded_return == plain.funded_return
    assert result.stale_mark_count == 1
    lower = StaleMark(session, 100 * (1 + r_w) - 5, Fraction(100), Fraction(0))
    moved = holding_period_returns(
        outcome, returns, holding_month=month, stale_marks={first: lower}
    )
    assert moved.r_high == plain.r_high - Fraction(1, 400)
    assert moved.economic_spread == plain.economic_spread - Fraction(1, 400)
    assert moved.funded_return == plain.funded_return - Fraction(1, 800)
    assert moved.r_low == plain.r_low


def test_03_mutations_are_reproduced_and_not_produced(fx03: dict[str, Any]) -> None:
    signals = _signals03(fx03)
    returns = _returns03(fx03)
    outcome = form_rebalance(signals, universe_count=100, synthetic=True)
    impl = holding_period_returns(outcome, returns)  # type: ignore[arg-type]
    assert outcome.winners is not None
    assert outcome.losers is not None
    mutations = fx03["mutations"]

    def mean(names: list[str]) -> Fraction:
        return sum((returns[n] for n in names), Fraction(0)) / len(names)

    # tie break by DESCENDING id inside the global descending-signal order
    def id_descending(item: tuple[str, Fraction]) -> tuple[Fraction, tuple[int, ...]]:
        return (-item[1], tuple(-ord(c) for c in item[0]))

    order = [n for n, _ in sorted(signals.items(), key=id_descending)]
    tie = mutations["tie_break_id_descending"]
    assert order[:20] == tie["winners"]
    assert order[-20:] == tie["losers"]
    assert mean(order[:20]) == frac(tie["R_high"]["value"])
    assert mean(order[-20:]) == frac(tie["R_low"]["value"])
    assert list(outcome.winners) != tie["winners"]
    assert set(outcome.winners) != set(tie["winners"])
    assert list(outcome.losers) != tie["losers"]
    assert set(outcome.losers) != set(tie["losers"])
    assert impl.r_high != frac(tie["R_high"]["value"])
    assert impl.r_low != frac(tie["R_low"]["value"])
    assert set(tie["winners_differ_from_expected"]) == set(outcome.winners) ^ set(tie["winners"])
    assert set(tie["losers_differ_from_expected"]) == set(outcome.losers) ^ set(tie["losers"])

    # loser leg ranked separately (ascending signal, ties ascending id)
    separate = mutations["bottom_leg_ranked_separately_ascending_signal_ties_ascending_id"]
    ascending = [n for n, _ in sorted(signals.items(), key=lambda kv: (kv[1], kv[0]))][:20]
    assert ascending == separate["losers"]  # reproduced
    assert mean(ascending) == frac(separate["R_low"]["value"])
    assert set(outcome.losers) != set(separate["losers"])
    assert impl.r_low != frac(separate["R_low"]["value"])
    assert set(separate["losers_differ_from_expected"]) == set(outcome.losers) ^ set(
        separate["losers"]
    )

    # legs swapped: losers long
    swapped = mean(list(outcome.losers)) - mean(list(outcome.winners))
    assert swapped == frac(mutations["legs_swapped_spread"]["value"])
    assert impl.economic_spread != swapped

    # divided by N instead of k
    by_n = sum((returns[n] for n in outcome.winners), Fraction(0)) / 100
    assert by_n == frac(mutations["leg_return_divided_by_N"]["R_high"])
    assert impl.r_high != by_n


@pytest.mark.parametrize("seed", [0, 1, 2, 3, 4, 5, 6, 7])
def test_03_permutation_invariance(fx03: dict[str, Any], seed: int) -> None:
    signals = _signals03(fx03)
    baseline = form_rebalance(signals, universe_count=100, synthetic=True)
    items = list(signals.items())
    random.Random(seed).shuffle(items)  # noqa: S311 - explicit seed, not cryptography
    assert form_rebalance(dict(items), universe_count=100, synthetic=True) == baseline


def _run_frozen_targets(
    fx03: dict[str, Any], label: PortfolioLabel, second_open: Decimal
) -> tuple[Any, Any, Any]:
    """Run the frozen targets of fixture 03 through the WP3 engines; returns (scenario, exact, vec).

    The first session opens and closes at 100. The second session opens at ``second_open`` for every
    name and closes at ``100 (1 + r_next)``.
    """
    returns = _returns03(fx03)
    outcome = form_rebalance(_signals03(fx03), universe_count=100, synthetic=True)
    f = ordinal(13)  # formation close 2024-01-31; the next listed session is 2024-02-01
    frozen = freeze_targets(outcome, formation_month=f, label=label, synthetic=True)
    assert frozen.decision_date.isoformat() == "2024-01-31"
    assert frozen.path is ReturnPath.NEXT_OPEN_EXECUTION
    assert frozen.holding_month == ordinal(14)
    ids = sorted(returns)
    first, second = "2024-01-31", "2024-02-01"
    zero = Decimal(0)
    inputs: dict[str, Any] = {
        "currency": "USD",
        "starting_cash": Decimal(1000),
        "cost_rate": {"fee": zero, "half_spread": zero, "slippage": zero, "total": zero},
        "borrow_rate_daily": zero,
        "cash_rate_daily": zero,
        "assets": [{"id": sid, "price_basis": RAW_PRICE_BASIS} for sid in ids],
        "sessions": [
            {
                "date": first,
                "quotes": {sid: {"open": Decimal(100), "close": Decimal(100)} for sid in ids},
            },
            {
                "date": second,
                "quotes": {
                    sid: {
                        "open": second_open,
                        "close": Decimal(int(100 * (1 + returns[sid]))),
                    }
                    for sid in ids
                },
            },
        ],
        "dividends": [],
        "splits": [],
        "terminal_events": [],
        "fill_overrides": [],
        **frozen.wp3_inputs_fragment(synthetic=True),
    }
    scenario = parse_scenario({"schema_version": 1, "scenario": "wp9_03", "inputs": inputs})
    assert scenario.targets[0].decision_date == "2024-01-31"
    assert dict(scenario.targets[0].weights) == dict(frozen.wp3_target(synthetic=True).weights)
    exact = simulate(scenario, precision="exact")
    vector = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    return scenario, exact, vector


def _entry_session_return(exact: Any, second: str) -> Fraction:
    close_events = [e for e in exact.events if e["type"] == "close"]
    assert close_events[-1]["session"] == second
    value = close_events[-1]["period_return"]
    assert isinstance(value, Fraction)
    return value


@pytest.mark.parametrize("label", list(PortfolioLabel))
def test_03_frozen_targets_run_through_the_wp3_engine(
    fx03: dict[str, Any], label: PortfolioLabel
) -> None:
    """Next-open execution (separate account path, [G p.8, p.33]) from the frozen targets.

    Both sessions open at 100; the second session closes at 100 (1 + r_next). With zero costs the
    account return of the entry session is ``0.5 (R_high - R_low)`` (funded) or
    ``R_high - R_low`` on unit legs (economic), the fixture's own holding-month values.
    """
    _, exact, vector = _run_frozen_targets(fx03, label, Decimal(100))
    expected_return = _fixture03_return(fx03, label)
    assert _entry_session_return(exact, "2024-02-01") == expected_return
    assert exact.labels == tuple(sorted([label.value, "cost_scenario"]))
    assert abs(vector.period_return[1] - float(expected_return)) <= FLOAT_TOLERANCE_ABS
    assert vector.labels == exact.labels


@pytest.mark.parametrize("label", list(PortfolioLabel))
def test_03_gap_open_makes_the_next_open_path_differ_from_the_academic_path(
    fx03: dict[str, Any], label: PortfolioLabel
) -> None:
    """Review MINOR 4: the two paths are never the same number once the open gaps.

    Every name opens the second session at 102 (a +2 percent gap over the formation close 100) and
    closes at 100 (1 + r). Targets are sized at the open (C02, C03): shares q_i = 1000 w_i / 102 and
    the entry-session return is sum_i w_i (C_i/102 - 1). The weights sum to zero, so this equals
    (1/102) sum_i w_i C_i, while the academic close-to-close return is (1/100) sum_i w_i C_i:

        next-open return = academic return x 100/102 = academic x 50/51.

    The fixture's funded return is 1/1000 and its economic spread 1/500, so the next-open values
    are 1/1000 x 50/51 = 1/1020 and 1/500 x 50/51 = 1/510: different numbers.
    """
    _, exact, vector = _run_frozen_targets(fx03, label, Decimal(102))
    academic = _fixture03_return(fx03, label)
    next_open = _entry_session_return(exact, "2024-02-01")
    expected = academic * Fraction(50, 51)
    assert next_open == expected
    assert (
        next_open
        == {
            PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO: Fraction(1, 1020),
            PortfolioLabel.ECONOMIC_FACTOR_SPREAD: Fraction(1, 510),
        }[label]
    )
    assert next_open != academic  # the two return paths differ and are labelled apart
    assert abs(vector.period_return[1] - float(expected)) <= FLOAT_TOLERANCE_ABS
    assert exact.labels == tuple(sorted([label.value, "cost_scenario"]))
    assert ReturnPath.NEXT_OPEN_EXECUTION is not ReturnPath.ACADEMIC_CLOSE_TO_CLOSE_GROSS


def _fixture03_return(fx03: dict[str, Any], label: PortfolioLabel) -> Fraction:
    holding = fx03["expected"]["holding_month_returns"]
    key = (
        "funded_return" if label is PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO else "economic_spread"
    )
    return frac(holding[key]["value"])


# =========================================================================== fixture 04


@pytest.fixture(scope="module")
def fx04() -> dict[str, Any]:
    return _load("04_min_count.yaml")


def _signals04(case: Mapping[str, Any]) -> dict[str, Fraction]:
    if "eligible_ids" in case:
        return {sid: Fraction(int(sid[1:]), 100) for sid in case["eligible_ids"]}
    n = int(case["eligible_count"])  # the N = 200 case lists counts only
    return {f"S{i:03d}": Fraction(i, 1000) for i in range(1, n + 1)}


def _round_half_even(value: Fraction) -> int:
    return round(value)


def _ceil(value: Fraction) -> int:
    return -((-value.numerator) // value.denominator)


def test_04_cases(fx04: dict[str, Any]) -> None:
    for case in fx04["cases"]:
        if case["id"] == "universe101_two_invalid_unavailable":
            continue  # full pipeline below
        signals = _signals04(case)
        outcome = form_rebalance(
            signals,
            universe_count=case["universe_count"],
            synthetic=True,
        )
        expected = case["expected"]
        n = case["eligible_count"]
        assert outcome.eligible_count == n == len(signals)
        assert outcome.fraction_excluded == frac(case["fraction_excluded"])
        k_rules = case["k_by_rule"]
        assert outcome.leg_size == leg_size(n) == k_rules["floor"]
        # the fixture's own round / ceil columns, recomputed (checks the oracle, not the code)
        assert _round_half_even(Fraction(n, 5)) == k_rules["round"]
        assert _ceil(Fraction(n, 5)) == k_rules["ceil"]
        assert outcome.status.value == expected["status"]
        if expected["status"] == "unavailable":
            assert outcome.reason_code is not None
            assert outcome.reason_code.value == expected["reason_code"] == "unknown"
            assert [d.value for d in outcome.details] == expected["details"]
            assert [d.value for d in outcome.details] == sorted(expected["details"])
            assert outcome.winners is None
            assert expected["winners"] is None
            assert outcome.losers is None
            assert expected["losers"] is None
            assert outcome.economic is None
            assert outcome.funded is None
            assert outcome.ranking == ()
            with pytest.raises(FactorError) as caught:
                freeze_targets(
                    outcome,
                    formation_month=ordinal(13),
                    label=PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO,
                    synthetic=True,
                )
            assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE
            for alternative in case.get("expected_under_alternative_rules", {}).values():
                assert alternative["status"] == "unavailable"  # unavailable under every rule
            continue
        assert outcome.reason_code is None
        assert outcome.details == ()
        if "winners" in expected:
            assert list(outcome.winners or ()) == expected["winners"]
            assert list(outcome.losers or ()) == expected["losers"]
            economic = outcome.weights_for(PortfolioLabel.ECONOMIC_FACTOR_SPREAD)
            funded = outcome.weights_for(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)
            assert economic.winner_weight == frac(
                expected["weights"]["economic_factor_spread"]["winner_weight"]
            )
            assert economic.loser_weight == frac(
                expected["weights"]["economic_factor_spread"]["loser_weight"]
            )
            assert funded.winner_weight == frac(
                expected["weights"]["funded_research_portfolio"]["winner_weight"]
            )
            assert funded.loser_weight == frac(
                expected["weights"]["funded_research_portfolio"]["loser_weight"]
            )
            assert (
                economic.gross_exposure
                == expected["weights"]["economic_factor_spread"]["gross_exposure"]
            )
            assert (
                funded.gross_exposure
                == expected["weights"]["funded_research_portfolio"]["gross_exposure"]
            )
            if "unassigned_middle_count" in expected:
                unassigned = n - len(economic.weights)
                assert unassigned == expected["unassigned_middle_count"]
        else:
            assert outcome.leg_size == expected["leg_size"]
        # the NOT PROPOSED ceil alternative is never what is produced when it differs
        ceil_alt = case.get("expected_under_alternative_rules", {}).get("ceil")
        if ceil_alt is not None and ceil_alt.get("status") == "available":
            assert list(outcome.winners or ()) != ceil_alt["winners"]
            assert list(outcome.losers or ()) != ceil_alt["losers"]
            assert outcome.leg_size != ceil_alt["k"]


def test_04_universe_with_two_invalid_names_is_unavailable_and_never_back_filled(
    fx04: dict[str, Any],
) -> None:
    (case,) = (c for c in fx04["cases"] if c["id"] == "universe101_two_invalid_unavailable")
    f = FORMATION_MONTH["A"]
    window = signal_window(f)
    histories: dict[str, dict[int, Any]] = {}
    excluded = {e["id"]: e for e in case["excluded"]}
    for sid in case["universe_ids"]:
        n = int(sid[1:])
        # TR_(t-13) = 1000, TR_(t-2) = 1000 + n, flat in between: signal = n/1000, distinct
        series: dict[int, Any] = {m: Fraction(1000) for m in window.tr_months}
        series[window.tr_months[-1]] = Fraction(1000 + n)
        if sid in excluded:
            if excluded[sid]["reason_code"] == "no_trade":
                series[window.tr_months[5]] = MissingMonth(MissingReason.NO_TRADE)
            else:  # pre_listing: no TR before the listing month, the later-listed name
                for m in window.tr_months[:3]:
                    series[m] = MissingMonth(MissingReason.PRE_LISTING)
        histories[sid] = series
    formation = form_momentum_portfolio(histories, case["universe_ids"], f, synthetic=True)
    assert formation.universe_count == case["universe_count"] == 101
    assert formation.eligible_count == case["eligible_count"] == 99
    assert formation.fraction_excluded == frac(case["fraction_excluded"])
    assert {e.security_id: e for e in formation.exclusions}.keys() == excluded.keys()
    for result in formation.exclusions:
        want = excluded[result.security_id]
        assert result.reason is not None
        assert result.reason.value == want["reason_code"]
        assert result.detail is not None
        assert result.detail.value == want["detail"]
    assert not formation.rebalance.available
    assert [d.value for d in formation.rebalance.details] == case["expected"]["details"]
    assert formation.rebalance.reason_code is MissingReason.UNKNOWN
    assert formation.rebalance.winners is None
    assert formation.rebalance.losers is None
    # no back-fill: neither the later-listed name nor any substitute appears anywhere
    assert "S101" not in {s.security_id for s in formation.signals if s.eligible}
    assert len(formation.rebalance.ranking) == 0


def test_04_an_unavailable_rebalance_is_a_missing_month_of_the_academic_series(
    fx04: dict[str, Any],
) -> None:
    """D63 on fixture 04: N = 99 is unavailable under every rule; the academic series records the
    month as MISSING (an UnavailableMonth with reason unknown and the fixture's detail codes),
    never as 0 and never carried; the direct call keeps raising."""
    case = next(c for c in fx04["cases"] if c["id"] == "N99_unavailable")
    signals = {f"S{i:04d}": Fraction(i) for i in range(1, 100)}
    outcome = form_rebalance(signals, universe_count=99, synthetic=True)
    month = FORMATION_MONTH["A"]
    result = academic_holding_result(outcome, {}, formation_month=month)
    assert isinstance(result, UnavailableMonth)
    assert result.reason_code.value == case["expected"]["reason_code"] == "unknown"
    assert [d.value for d in result.details] == case["expected"]["details"]
    assert (result.formation_month, result.holding_month) == (month, month + 1)
    with pytest.raises(FactorError) as caught:
        holding_period_returns(outcome, {})
    assert caught.value.code is FactorErrorCode.REBALANCE_UNAVAILABLE


def test_04_allocation_table(fx04: dict[str, Any]) -> None:
    disagree: list[int] = []
    for row in fx04["allocation_table"]:
        n = row["N"]
        assert leg_size(n) == row["floor"]
        assert _round_half_even(Fraction(n, 5)) == row["round"]
        assert _ceil(Fraction(n, 5)) == row["ceil"]
        signals = {f"S{i:04d}": Fraction(i) for i in range(1, n + 1)}
        outcome = form_rebalance(signals, universe_count=n, synthetic=True)
        assert outcome.status.value == row["status_floor"]
        assert (outcome.status.value == "available") == (n >= 100 and row["floor"] >= 20)
        if len({row["floor"], row["round"], row["ceil"]}) > 1:
            disagree.append(n)
        assert row["rules_agree"] is (len({row["floor"], row["round"], row["ceil"]}) == 1)
    assert disagree == fx04["rules_disagree_for_N"]


def test_04_impossibility_claim_brute_force() -> None:
    """N >= 100 with a leg below 20 is impossible under floor; the total test alone binds below."""
    for n in range(100, 20001):
        k = leg_size(n)
        assert k >= 20
        assert 2 * k <= n
    for n in range(0, 100):
        assert leg_size(n) < 20 or n >= 100  # floor: k >= 20 iff N >= 100
        assert (leg_size(n) >= 20) == (n >= 100)


# =========================================================================== fixture 05


@pytest.fixture(scope="module")
def fx05() -> dict[str, Any]:
    return _load("05_two_dates_manual.yaml")


def _formation05(fx05: dict[str, Any], kind: str = "exact") -> dict[str, Any]:
    histories = {s["id"]: history(s, kind=kind) for s in fx05["securities"]}
    return {"histories": histories, "ids": sorted(histories)}


@pytest.mark.parametrize("which", ["A", "B"])
def test_05_rankings_legs_and_counts(fx05: dict[str, Any], which: str) -> None:
    data = _formation05(fx05)
    (formation,) = (f for f in fx05["formations"] if f["id"] == which)
    f = FORMATION_MONTH[which]
    result = form_momentum_portfolio(data["histories"], data["ids"], f, synthetic=True)
    assert result.formation_session.isoformat() == formation["formation_session"]
    assert result.universe_count == formation["universe_count"] == 100
    assert result.eligible_count == formation["eligible_count"] == 100
    assert result.fraction_excluded == frac(formation["fraction_excluded"]) == 0
    rebalance = result.rebalance
    assert rebalance.status.value == formation["status"] == "available"
    assert rebalance.leg_size == formation["k"] == 20
    assert len(rebalance.ranking) == len(formation["ranking"]) == 100
    for row, ranked in zip(formation["ranking"], rebalance.ranking, strict=True):
        assert (row["pos"], row["id"], row["leg"]) == (ranked.position, ranked.id, ranked.leg.value)
        assert frac(row["signal"]) == ranked.signal
    assert list(rebalance.winners or ()) == formation["winners"]
    assert list(rebalance.losers or ()) == formation["losers"]
    by_id = {r.id: r for r in rebalance.ranking}
    for named in formation["named_signals"]:
        ranked = by_id[named["id"]]
        assert frac(named["signal"]) == ranked.signal
        assert (named["position"], named["leg"]) == (ranked.position, ranked.leg.value)
    for signal in result.signals:  # the identity holds for every one of the 100 names
        assert signal.signal == signal.identity_ratio
        assert signal.valid_return_count == 11


@pytest.mark.parametrize("which", ["A", "B"])
def test_05_a_wp8_gate_changes_nothing_but_the_record(fx05: dict[str, Any], which: str) -> None:
    """D54 (review M1): the production gate (here an empty one: the screens were applied and
    nothing failed) gives the legs of the fixture, records the spec hash, and a gate of another
    date or universe is refused. The synthetic formation is the same except for the record."""
    data = _formation05(fx05)
    f = FORMATION_MONTH[which]
    spec_hash = hashlib.sha256(b"calibration spec stand-in for the WP9 fixture tests").hexdigest()
    gate = Wp8Gate(formation_session(f), tuple(data["ids"]), {}, spec_hash)
    gated = form_momentum_portfolio(data["histories"], data["ids"], f, gate=gate)
    synthetic = form_momentum_portfolio(data["histories"], data["ids"], f, synthetic=True)
    assert gated.rebalance.ranking == synthetic.rebalance.ranking
    assert gated.rebalance.winners == synthetic.rebalance.winners
    assert gated.rebalance.losers == synthetic.rebalance.losers
    assert (gated.wp8_screens_applied, gated.calibration_spec_sha256) == (True, spec_hash)
    assert (synthetic.wp8_screens_applied, synthetic.calibration_spec_sha256) == (False, None)
    frozen = gated.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO)  # no synthetic flag needed
    assert (
        frozen.wp3_target().weights
        == synthetic.freeze(PortfolioLabel.FUNDED_RESEARCH_PORTFOLIO, synthetic=True)
        .wp3_target(synthetic=True)
        .weights
    )
    assert frozen.calibration_spec_sha256 == spec_hash
    other_month = Wp8Gate(formation_session(f + 1), tuple(data["ids"]), {}, spec_hash)
    with pytest.raises(FactorError) as caught:
        form_momentum_portfolio(data["histories"], data["ids"], f, gate=other_month)
    assert caught.value.code is FactorErrorCode.WP8_GATE_DATE_MISMATCH


@pytest.mark.parametrize("which", ["A", "B"])
def test_05_mutations_are_reproduced_and_not_produced(fx05: dict[str, Any], which: str) -> None:
    data = _formation05(fx05)
    (formation,) = (f for f in fx05["formations"] if f["id"] == which)
    f = FORMATION_MONTH[which]
    t = formation["index_map"]["t"]
    result = form_momentum_portfolio(data["histories"], data["ids"], f, synthetic=True)
    by_id = {s.security_id: s for s in result.signals}
    tr_by_id = {s["id"]: s["tr"] for s in fx05["securities"]}
    # named signals under the wrong (unskipped, shifted) window
    for named in formation["named_signals"]:
        wrong = mutated_signals(tr_by_id[named["id"]], t)["wrong_window_t_minus_11_to_t_minus_1"]
        assert wrong == frac(named["wrong_window_t_minus_11_to_t_minus_1_signal"])  # reproduced
        # at B the shift can coincide with the right value for S002/S003/S005; compare the cases
        # where the fixture says they differ
        if frac(named["signal"]) != wrong:
            assert by_id[named["id"]].signal != wrong
    # membership under the wrong window: names listed as entering are not in the implementation's
    # legs, names listed as leaving are
    mutation = formation["mutation_wrong_window_t_minus_11_to_t_minus_1"]
    assert not set(mutation["winners_not_in_expected"]) & set(result.rebalance.winners or ())
    assert set(mutation["winners_missing_vs_expected"]) <= set(result.rebalance.winners or ())
    assert not set(mutation["losers_not_in_expected"]) & set(result.rebalance.losers or ())
    assert set(mutation["losers_missing_vs_expected"]) <= set(result.rebalance.losers or ())
    # recompute the wrong-window legs with the independent ordering and compare with the fixture
    wrong_signals = {
        sid: mutated_signals(tr, t)["wrong_window_t_minus_11_to_t_minus_1"]
        for sid, tr in tr_by_id.items()
    }
    order = ranked_ids({sid: v for sid, v in wrong_signals.items() if v is not None})
    wrong_winners, wrong_losers = set(order[:20]), set(order[-20:])
    expected_winners = set(formation["winners"])
    expected_losers = set(formation["losers"])
    assert wrong_winners - expected_winners == set(mutation["winners_not_in_expected"])
    assert expected_winners - wrong_winners == set(mutation["winners_missing_vs_expected"])
    assert wrong_losers - expected_losers == set(mutation["losers_not_in_expected"])
    assert expected_losers - wrong_losers == set(mutation["losers_missing_vs_expected"])
    if which == "B":
        lagged = formation["mutation_lagged_window_t_minus_13_to_t_minus_3"]
        lag_signals = {
            sid: mutated_signals(tr, t)["wrong_window_t_minus_13_to_t_minus_3"]
            for sid, tr in tr_by_id.items()
        }
        lag_order = ranked_ids({sid: v for sid, v in lag_signals.items() if v is not None})
        assert lag_order[:20] == lagged["winners"]  # reproduced
        assert lag_order[-20:] == lagged["losers"]
        assert list(result.rebalance.winners or ()) != lagged["winners"]
        assert list(result.rebalance.losers or ()) != lagged["losers"]
        assert set(result.rebalance.winners or ()) != set(lagged["winners"])
        assert set(result.rebalance.losers or ()) != set(lagged["losers"])
        # the lagged window at B is exactly formation A's legs
        formation_a = next(x for x in fx05["formations"] if x["id"] == "A")
        assert lagged["winners"] == formation_a["winners"]
        assert lagged["losers"] == formation_a["losers"]


def test_05_skipped_month_probes(fx05: dict[str, Any]) -> None:
    """S002/S005 jump in m13: skipped at A (signal 0), inside the window at B; S003 drops out."""
    data = _formation05(fx05)
    a = {
        s.security_id: s
        for s in form_momentum_portfolio(
            data["histories"],
            data["ids"],
            FORMATION_MONTH["A"],
            synthetic=True,
        ).signals
    }
    b = {
        s.security_id: s
        for s in form_momentum_portfolio(
            data["histories"],
            data["ids"],
            FORMATION_MONTH["B"],
            synthetic=True,
        ).signals
    }
    assert a["S002"].signal == 0
    assert b["S002"].signal == Fraction(1, 2)
    assert a["S005"].signal == 0
    assert b["S005"].signal == Fraction(-3, 5)
    assert a["S003"].signal == Fraction(1, 2)
    assert b["S003"].signal == 0
    # exact ties are ordered by id (D33): S002, S005, S054 tie at 0 at A
    ranking_a = rank_signals({sid: r.signal for sid, r in a.items() if r.signal is not None}, 20)
    zero_positions = [(r.position, r.id) for r in ranking_a if r.signal == 0]
    assert [i for _, i in zero_positions] == sorted(i for _, i in zero_positions)
    assert {"S002", "S005", "S054"} <= {i for _, i in zero_positions}


def test_05_frozen_targets_of_both_dates(fx05: dict[str, Any]) -> None:
    data = _formation05(fx05)
    for which, session in (("A", "2024-01-31"), ("B", "2024-02-29")):
        result = form_momentum_portfolio(
            data["histories"],
            data["ids"],
            FORMATION_MONTH[which],
            synthetic=True,
        )
        for label in PortfolioLabel:
            frozen = freeze_targets(
                result.rebalance,
                formation_month=FORMATION_MONTH[which],
                label=label,
                synthetic=True,
            )
            assert frozen.decision_date.isoformat() == session
            assert frozen.holding_month == FORMATION_MONTH[which] + 1
            entry = frozen.wp3_target_entry(synthetic=True)
            assert entry["decision_date"] == session
            assert set(entry["weights"]) == set(result.rebalance.winners or ()) | set(
                result.rebalance.losers or ()
            )  # type: ignore[call-overload]


# =========================================================================== float64 path


def _float_result_matches(exact: SignalResult[Fraction], approx: SignalResult[float]) -> None:
    assert exact.status == approx.status
    assert exact.reason == approx.reason
    assert exact.detail == approx.detail
    assert exact.missing_month_ends == approx.missing_month_ends
    assert exact.invalid_return_months == approx.invalid_return_months
    assert exact.valid_return_count == approx.valid_return_count
    if exact.signal is None:
        assert approx.signal is None
    else:
        assert approx.signal is not None
        assert approx.identity_ratio is not None
        assert exact.identity_ratio is not None
        assert abs(approx.signal - float(exact.signal)) <= FLOAT_TOLERANCE_ABS
        assert abs(approx.identity_ratio - float(exact.identity_ratio)) <= FLOAT_TOLERANCE_ABS


@pytest.mark.parametrize(
    "name", ["01_signal_identity.yaml", "02_missing_month.yaml", "05_two_dates_manual.yaml"]
)
def test_float_statistics_path_agrees_with_exact_signal_values(name: str) -> None:
    """Statistics path only (D53): float64 signal VALUES agree with the exact ones within 1e-10.

    This says nothing about legs: float64 signals can never form a portfolio (the production entry
    points refuse them), because analytic ties can reorder by float rounding (review M1).
    """
    fixture = _load(name)
    for which in ("A", "B"):
        f = FORMATION_MONTH[which]
        exact_h = {s["id"]: history(s) for s in fixture["securities"]}
        float_h = {s["id"]: history(s, kind="float") for s in fixture["securities"]}
        ids = sorted(exact_h)
        exact = compute_universe_signals(exact_h, ids, f)
        approx = compute_universe_signals(float_h, ids, f, identity_abs_tol=FLOAT_TOLERANCE_ABS)
        for e, a in zip(exact, approx, strict=True):
            _float_result_matches(e, a)
        if name.startswith("05"):
            with pytest.raises(FactorError) as caught:
                form_momentum_portfolio(float_h, ids, f, synthetic=True)  # type: ignore[arg-type]
            assert caught.value.code is FactorErrorCode.EXACT_PATH_REQUIRED


def test_float_returns_over_the_exact_legs_agree_with_exact_for_fixture_03() -> None:
    """The legs come from the exact outcome (D53); float64 only averages the return values."""
    fx = _load("03_ranking_and_legs.yaml")
    exact = form_rebalance(_signals03(fx), universe_count=100, synthetic=True)
    with pytest.raises(FactorError) as caught:
        form_rebalance(
            {k: float(v) for k, v in _signals03(fx).items()},  # type: ignore[misc]
            universe_count=100,
            synthetic=True,
        )
    assert caught.value.code is FactorErrorCode.EXACT_PATH_REQUIRED
    returns = _returns03(fx)
    e = holding_period_returns(exact, returns)  # type: ignore[arg-type]
    a = holding_period_returns(exact, {k: float(v) for k, v in returns.items()})  # type: ignore[arg-type]
    assert abs(a.r_high - float(e.r_high)) <= FLOAT_TOLERANCE_ABS
    assert abs(a.r_low - float(e.r_low)) <= FLOAT_TOLERANCE_ABS
    assert abs(a.economic_spread - float(e.economic_spread)) <= FLOAT_TOLERANCE_ABS
    assert abs(a.funded_return - float(e.funded_return)) <= FLOAT_TOLERANCE_ABS


# =========================================================================== look-ahead on fixtures


def test_prefix_equality_on_fixtures_future_months_never_matter() -> None:
    """Truncating every history after the formation month leaves every result unchanged."""
    for name in ("01_signal_identity.yaml", "02_missing_month.yaml", "05_two_dates_manual.yaml"):
        fixture = _load(name)
        for which in ("A", "B"):
            f = FORMATION_MONTH[which]
            for security in fixture["securities"]:
                full = history(security)
                prefix = {m: v for m, v in full.items() if m <= f}
                assert compute_signal(security["id"], full, f) == compute_signal(
                    security["id"], prefix, f
                )


_UNUSED: Callable[..., Any] | None = None
