"""Independent cross-check blocks of the fixture schema, computed from an event log.

``SCHEMA.md`` lists six optional blocks that restate an account result through an *analytic*
route: exposure ratios, the drifted-weight formula ``w_i (1 + r_i) / sum`` [G p.8], the funded
research identity ``0.5 (R_high - R_low)`` and the economic spread ``R_high - R_low`` [G p.9], the
dividend total return ``(P_end + D)/P_start - 1`` [G p.8], and the "constant target still trades"
flag. They are not accounting steps, so the simulators do not emit them. Each function here takes
the reference simulator's event log (and the scenario for labels and targets), recomputes the
block from first principles with exact fractions, and returns it in the schema's field names, so
that a test can compare it with the fixture's own derivation.

All functions raise ``ValueError`` when the log does not have the shape the block presumes (for
example a research identity needs exactly one long and one short asset in the entry execution).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from fractions import Fraction
from typing import Any

from aiquant.engine.scenario import Scenario
from aiquant.equity.returns import total_return

Event = dict[str, Any]
ZERO = Fraction(0)
#: Funded research portfolio: +0.5 / -0.5 of starting equity, gross 1 [G p.9] (traceability H14).
FUNDED_LEG_WEIGHT = Fraction(1, 2)


def _previous_close(events: Sequence[Event], index: int) -> Event:
    for j in range(index - 1, -1, -1):
        if events[j]["type"] == "close":
            return events[j]
    raise ValueError("no earlier close event")


def exposure(scenario: Scenario, events: Sequence[Event], index: int) -> Event:
    """Gross and net exposure of the post-trade book over pre-trade equity (C14, C15)."""
    del scenario
    event = events[index]
    if event["type"] != "execution":
        raise ValueError("exposure is defined on an execution event")
    pre_equity: Fraction = event["pre_trade"]["equity"]
    values = [p["market_value"] for p in event["post_trade"]["positions"].values()]
    return {
        "gross": sum((abs(v) for v in values), ZERO) / pre_equity,
        "net": sum(values, ZERO) / pre_equity,
    }


def drift_formula_check(scenario: Scenario, events: Sequence[Event], index: int) -> Event:
    """Recompute the pre-trade weights as ``w_i (1 + r_i) / (sum_j w_j (1 + r_j) + w_cash)``.

    ``w`` are the weights at the previous close, ``r_i`` the return from the previous close mark
    to the execution open ([G p.8], C06).
    """
    event = events[index]
    if event["type"] != "execution":
        raise ValueError("drift_formula_check is defined on an execution event")
    previous = _previous_close(events, index)
    session = next(s for s in scenario.sessions if s.date == event["session"])
    prior_equity: Fraction = previous["equity"]
    weights: dict[str, Fraction] = {}
    returns: dict[str, Fraction] = {}
    grown: dict[str, Fraction] = {}
    for asset, position in previous["positions"].items():
        quote_open = session.quotes[asset].open
        price_used = position["price_used"]
        if quote_open is None or price_used is None:
            raise ValueError(f"{asset} has no open or no previous close; the formula needs both")
        weights[asset] = position["market_value"] / prior_equity
        returns[asset] = quote_open / price_used - 1
        grown[asset] = weights[asset] * (1 + returns[asset])
    cash_weight = previous["cash"] / prior_equity
    factor = sum(grown.values(), ZERO) + cash_weight
    return {
        "weights_at_prior_close": weights,
        "return_prior_close_to_open": returns,
        "grown_weights": grown,
        "pretrade_weights": {a: grown[a] / factor for a in grown},
        "weight_cash_at_prior_close": cash_weight,
        "updated_equity_factor": factor,
        "pretrade_weight_cash": cash_weight / factor,
    }


def target_unchanged_since_previous_decision(
    scenario: Scenario, events: Sequence[Event], index: int
) -> bool:
    """True if this execution's target equals the previous decision's yet shares were traded."""
    event = events[index]
    if event["type"] != "execution":
        raise ValueError("flag is defined on an execution event")
    ordered = sorted(scenario.targets, key=lambda t: t.decision_date)
    position = next(i for i, t in enumerate(ordered) if t.decision_date == event["decision_date"])
    if position == 0:
        return False
    current, earlier = ordered[position].weights, ordered[position - 1].weights
    unchanged = all(current.get(a, ZERO) == earlier.get(a, ZERO) for a in scenario.asset_ids)
    return unchanged and event["traded_notional"] > 0


def _entry_legs(events: Sequence[Event], index: int) -> tuple[Event, Event, Fraction, Fraction]:
    """Return (execution, close, R_high, R_low) for the close following an execution."""
    close = events[index]
    if close["type"] != "close" or events[index - 1]["type"] != "execution":
        raise ValueError("expected a close event directly after its execution event")
    execution = events[index - 1]
    longs = [a for a, o in execution["orders"].items() if o["target_weight"] > 0]
    shorts = [a for a, o in execution["orders"].items() if o["target_weight"] < 0]
    if len(longs) != 1 or len(shorts) != 1:
        raise ValueError("need exactly one long and one short asset in the entry execution")

    def leg_return(asset: str) -> Fraction:
        fill_price: Fraction = execution["orders"][asset]["fill_price"]
        close_price: Fraction = close["positions"][asset]["close_price"]
        return close_price / fill_price - 1

    return execution, close, leg_return(longs[0]), leg_return(shorts[0])


def research_identity(scenario: Scenario, events: Sequence[Event], index: int) -> Event:
    """FUNDED RESEARCH PORTFOLIO: ``0.5 (R_high - R_low)`` equals the ledger return before costs."""
    if scenario.portfolio_label != "FUNDED_RESEARCH_PORTFOLIO":
        raise ValueError("research_identity needs portfolio_label FUNDED_RESEARCH_PORTFOLIO")
    execution, close, r_high, r_low = _entry_legs(events, index)
    return {
        "label": scenario.portfolio_label,
        "R_high": r_high,
        "R_low": r_low,
        "funded_return_before_costs": FUNDED_LEG_WEIGHT * (r_high - r_low),
        "ledger_return_before_costs": close["period_return"]
        + execution["costs"] / close["previous_equity"],
    }


def economic_spread_identity(scenario: Scenario, events: Sequence[Event], index: int) -> Event:
    """ECONOMIC FACTOR SPREAD identity: ``R_high - R_low`` equals the account return, 2x funded."""
    if scenario.portfolio_label != "ECONOMIC_FACTOR_SPREAD":
        raise ValueError("economic_spread_identity needs portfolio_label ECONOMIC_FACTOR_SPREAD")
    _execution, close, r_high, r_low = _entry_legs(events, index)
    spread = r_high - r_low
    funded = FUNDED_LEG_WEIGHT * (r_high - r_low)
    return {
        "label": scenario.portfolio_label,
        "R_high": r_high,
        "R_low": r_low,
        "spread_return": spread,
        "spread_equals_period_return": spread == close["period_return"],
        "same_market_funded_return_before_costs_09": funded,
        "spread_over_funded_ratio": spread / funded,
    }


def dividend_total_return_check(scenario: Scenario, events: Sequence[Event], index: int) -> Event:
    """Account return equals ``weight at prior close x ((P_end + D)/P_start - 1)`` (C07).

    Valid when the rest of the account is cash and nothing trades in the session.
    """
    del scenario
    close = events[index]
    if close["type"] != "close":
        raise ValueError("dividend_total_return_check is defined on a close event")
    dividends = [
        e
        for e in events[:index]
        if e["type"] == "corporate_action"
        and e["subtype"] == "dividend"
        and e["session"] == close["session"]
        and e["entitled_shares"] != 0
    ]
    if len(dividends) != 1:
        raise ValueError("need exactly one dividend with entitled shares in the session")
    dividend = dividends[0]
    asset: str = dividend["asset"]
    price_start: Fraction = dividend["positions"][asset]["valuation_price"]
    price_end: Fraction = close["positions"][asset]["close_price"]
    asset_return = total_return(price_start, price_end, dividend["amount_per_share"])
    weight = dividend["positions"][asset]["market_value"] / close["previous_equity"]
    contribution = weight * asset_return
    return {
        "asset": asset,
        "price_start": price_start,
        "price_end": price_end,
        "dividend_per_share": dividend["amount_per_share"],
        "asset_total_return": asset_return,
        "weight_at_prior_close": weight,
        "contribution_to_period_return": contribution,
        "contribution_equals_period_return": contribution == close["period_return"],
    }


#: Optional fixture blocks, by key, each computed from ``(scenario, events, index)``.
DIAGNOSTICS: dict[str, Callable[[Scenario, Sequence[Event], int], Any]] = {
    "exposure": exposure,
    "drift_formula_check": drift_formula_check,
    "target_unchanged_since_previous_decision": target_unchanged_since_previous_decision,
    "research_identity": research_identity,
    "economic_spread_identity": economic_spread_identity,
    "dividend_total_return_check": dividend_total_return_check,
}
