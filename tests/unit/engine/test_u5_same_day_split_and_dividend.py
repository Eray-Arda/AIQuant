"""U5 resolved (controller decision D112, conventions v1.4): split and dividend on one ex-date.

The split applies FIRST (share count x F, valuation price / F) and the same-day dividend, stored by
the vendor on the post-split basis (D45, D56), is paid per POST-SPLIT share on the post-split count.
The event-day total return is taken on the adjusted basis, ``(P_end + D_post)/(P_pre/F) - 1``.
Fixture 19 (``tests/fixtures/hand/wp3/19_same_day_split_and_dividend.yaml``) is the frozen
expectation; the integration test drives it through both engines and both precisions. This unit
file pins the order directly and proves that the other U5/U9 limbs still raise, so resolving U5
did not swallow a neighbouring unspecified case.
"""

from __future__ import annotations

import copy
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest

from aiquant.engine.errors import UnsupportedCode, UnsupportedScenarioError
from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import Scenario, parse_scenario
from aiquant.engine.vector_engine import run_vector

#: One long asset; the decision of the 2024-06-13 close executes at the 2024-06-14 open with 30
#: shares, the 2024-06-18 session is the 2-for-1 split AND the 1.00 ex-date with no execution, and
#: the raw post-split quotes run 104 -> 52 (split restatement) -> 51 (close). Same numbers as the
#: SEC_A long leg of fixture 19, kept small enough to assert by hand.
EVENT_DAY = "2024-06-18"


def _number(text: str) -> Decimal:
    return Decimal(text)


def u5_doc() -> dict[str, Any]:
    """A valid same-day split+dividend scenario document (mutable copy for the negative cases)."""
    sessions = [
        ("2024-06-13", "100", "100"),
        ("2024-06-14", "100", "102"),
        ("2024-06-17", "102", "104"),
        ("2024-06-18", "52", "51"),
        ("2024-06-20", "50", "52"),
    ]
    return {
        "schema_version": _number("1"),
        "scenario": "u5_same_day",
        "inputs": {
            "currency": "USD",
            "starting_cash": _number("10000"),
            "cost_rate": {
                "fee": _number("0.0005"),
                "half_spread": _number("0.0002"),
                "slippage": _number("0.0003"),
                "total": _number("0.001"),
            },
            "borrow_rate_daily": _number("0"),
            "cash_rate_daily": _number("0"),
            "assets": [{"id": "A", "price_basis": "raw"}],
            "sessions": [
                {
                    "date": day,
                    "quotes": {"A": {"open": _number(open_px), "close": _number(close_px)}},
                }
                for day, open_px, close_px in sessions
            ],
            "dividends": [{"asset": "A", "ex_date": EVENT_DAY, "amount_per_share": _number("1")}],
            "splits": [
                {
                    "asset": "A",
                    "effective_date": EVENT_DAY,
                    "ratio_new_shares_per_old": _number("2"),
                }
            ],
            "terminal_events": [],
            "targets": [{"decision_date": "2024-06-13", "weights": {"A": _number("0.3")}}],
            "fill_overrides": [],
        },
    }


def _scenario(doc: dict[str, Any]) -> Scenario:
    return parse_scenario(doc)


def _action(result_events: list[dict[str, Any]], subtype: str) -> dict[str, Any]:
    matches = [
        e for e in result_events if e["type"] == "corporate_action" and e["subtype"] == subtype
    ]
    assert len(matches) == 1
    return matches[0]


def test_split_applies_before_the_dividend_on_the_post_split_count() -> None:
    result = simulate(_scenario(u5_doc()))
    split = _action(result.events, "split")
    dividend = _action(result.events, "dividend")
    # D112 order: the split is an earlier event of the same session; the entitlement is the
    # post-split count and the cash flow is that count x the post-split amount.
    assert split["session"] == dividend["session"] == EVENT_DAY
    assert result.events.index(split) < result.events.index(dividend)
    assert (split["shares_before"], split["shares_after"]) == (Fraction(30), Fraction(60))
    assert split["valuation_price_after"] == Fraction(52)  # 104 / 2
    assert split["equity_change_vs_prior_close"] == 0  # a split never moves equity
    assert dividend["amount_per_share"] == Fraction(1)
    assert dividend["entitled_shares"] == Fraction(60)  # POST-split, not the 30 pre-split shares
    assert dividend["cash_flow"] == Fraction(60)
    assert dividend["positions"]["A"]["shares"] == Fraction(60)
    assert dividend["positions"]["A"]["valuation_price"] == Fraction(52)


def test_event_day_return_is_taken_on_the_post_split_adjusted_basis() -> None:
    result = simulate(_scenario(u5_doc()))
    closes = {e["session"]: e for e in result.events if e["type"] == "close"}
    prior_close, event_close = closes["2024-06-17"], closes[EVENT_DAY]
    assert prior_close["equity"] == Fraction(10117)  # 6997 cash + 30 x 104
    event = event_close
    assert event["previous_equity"] == Fraction(10117)
    # Split (equity unchanged) plus 60.00 dividend plus the -60 price move from 52 to 51:
    # (P_end + D_post)/(P_pre/F) - 1 = (51 + 1)/52 - 1 = 0 is exactly the account's day return.
    assert event["period_return"] == Fraction(0)
    assert event["ledger_identity"]["dividends"] == Fraction(60)
    assert event["ledger_identity"]["price_pnl"] == Fraction(-60)
    assert event["ledger_identity"]["residual"] == 0
    assert event["positions"]["A"]["shares"] == Fraction(60)
    assert event["positions"]["A"]["close_price"] == Fraction(51)
    # the holding-period formula agrees in pre-split units: (2 x 51 + 2 x 1)/104 - 1 = 0
    assert (2 * 51 + 2 * 1) / 104 - 1 == 0

    # decimal34 computes the same D112 numbers (decision D21)
    thirtyfour = simulate(_scenario(u5_doc()), precision="decimal34")
    split34 = _action(thirtyfour.events, "split")
    dividend34 = _action(thirtyfour.events, "dividend")
    assert Fraction(split34["shares_after"]) == 60
    assert Fraction(dividend34["entitled_shares"]) == 60
    assert Fraction(dividend34["cash_flow"]) == 60


def test_the_vector_engine_applies_the_same_order_to_its_arrays() -> None:
    scenario = _scenario(u5_doc())
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    t = scenario.session_dates.index(EVENT_DAY)
    assert vec.shares[t, 0] == 60  # post-split count carried into the close
    assert vec.dividends[t] == 60  # 60 post-split shares x 1.00
    assert vec.equity[t] == float(10117)


NEGATIVE_CASES: list[tuple[str, dict[str, Any], UnsupportedCode]] = [
    (
        "U9_reverse_split_on_the_same_day",
        {
            "splits": [
                {
                    "asset": "A",
                    "effective_date": EVENT_DAY,
                    "ratio_new_shares_per_old": _number("0.5"),
                }
            ]
        },
        UnsupportedCode.U9_REVERSE_OR_FRACTIONAL_SPLIT,
    ),
    (
        "U5_pay_date_dividend_on_the_same_day",
        {
            "dividends": [
                {
                    "asset": "A",
                    "ex_date": EVENT_DAY,
                    "amount_per_share": _number("1"),
                    "pay_date": "2024-06-20",
                }
            ]
        },
        UnsupportedCode.U5_DIVIDEND_VARIANT,
    ),
]


@pytest.mark.parametrize(
    ("name", "change", "code"), NEGATIVE_CASES, ids=[c[0] for c in NEGATIVE_CASES]
)
def test_the_unspecified_same_day_limbs_still_raise(
    name: str, change: dict[str, Any], code: UnsupportedCode
) -> None:
    """Resolving U5 did not swallow the neighbouring U9 / dividend-variant cases (D112)."""
    doc = copy.deepcopy(u5_doc())
    doc["inputs"].update(change)
    with pytest.raises(UnsupportedScenarioError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == code.value, name
