"""The [G p.12] fixed-order attribution and the matched-input slow-reference diagnostic.

The plan's test is "the attribution order is enforced". It is enforced structurally: the fold reads
:data:`aiquant.recon.attribution.ATTRIBUTION_ORDER`, stops at the first claiming step, and offers no
way to reorder — so a month attributed at step *i* provably never consulted step *j > i*.
"""

from __future__ import annotations

from fractions import Fraction

import pytest

from aiquant.engine.scenario import (
    Asset,
    CostRate,
    Quote,
    Scenario,
    Session,
    Target,
)
from aiquant.recon import attribution as attr

#: [G p.12]'s own words, in its own order, one phrase per step of the enforced tuple.
GUIDE_PHRASES = (
    "data availability",
    "universe membership",
    "corporate action or terminal return",
    "signal value",
    "rank/breakpoint",
    "weight",
    "execution date",
    "cost",
)


def test_the_order_is_the_guide_order() -> None:
    """The eight steps are [G p.12]'s, in its order, and nothing else is in the tuple."""
    assert attr.ATTRIBUTION_ORDER == (
        attr.DATA_AVAILABILITY,
        attr.UNIVERSE_MEMBERSHIP,
        attr.CORPORATE_ACTION_OR_TERMINAL_RETURN,
        attr.SIGNAL,
        attr.RANK_OR_BREAKPOINT,
        attr.WEIGHT,
        attr.EXECUTION_DATE,
        attr.COST,
    )
    assert len(GUIDE_PHRASES) == len(attr.ATTRIBUTION_ORDER) == 8
    for step, phrase in zip(attr.ATTRIBUTION_ORDER, GUIDE_PHRASES, strict=True):
        assert step == phrase.upper().replace(" VALUE", "").replace("/", "_OR_").replace(" ", "_")


def test_the_order_cannot_be_reordered_by_a_caller() -> None:
    """``attribute_month`` takes an evidence record only: there is no order parameter."""
    import inspect

    signature = inspect.signature(attr.attribute_month)
    assert list(signature.parameters) == ["evidence"]
    assert tuple(attr._STEP_RULES) == attr.ATTRIBUTION_ORDER


def test_a_clean_month_is_claimed_by_no_step() -> None:
    """A month with no recorded anomaly is not attributed, and every step is consulted."""
    evidence = attr.MonthEvidence(month="2024-01", factor="momentum", candidate_status="available")
    result = attr.attribute_month(evidence)
    assert result.dominant_cause is None
    assert result.is_attributed is False
    assert result.steps_evaluated == 8
    assert all(outcome.status == "abstained" for outcome in result.steps)


def test_a_missing_month_is_claimed_at_step_one() -> None:
    """Data availability is step 1 and it stops the fold there."""
    evidence = attr.MonthEvidence(
        month="2024-01",
        factor="momentum",
        candidate_status="MISSING",
        candidate_reason_code="unknown",
        candidate_details=("BELOW_MIN_LEG_NAMES",),
        terminal_event_count=3,
    )
    result = attr.attribute_month(evidence)
    assert result.dominant_cause == attr.DATA_AVAILABILITY
    assert result.steps_evaluated == 1
    assert result.consulted(attr.DATA_AVAILABILITY)
    assert not result.consulted(attr.UNIVERSE_MEMBERSHIP)
    assert not result.consulted(attr.CORPORATE_ACTION_OR_TERMINAL_RETURN)


def test_a_month_cannot_be_attributed_out_of_order() -> None:
    """A month that is BOTH missing and terminal-exposed is attributed to step 1, never to step 3.

    This is the plan's enforcement test: the later step would also claim the month, and the fold
    must never reach it.
    """
    evidence = attr.MonthEvidence(
        month="2024-02",
        factor="lowvol",
        candidate_status="MISSING",
        candidate_reason_code="outage",
        terminal_event_count=7,
        terminal_event_ids=("simfin:1", "simfin:2"),
        recovery_spread=Fraction(1, 100),
        stale_mark_count=2,
    )
    result = attr.attribute_month(evidence)
    assert result.dominant_cause == attr.DATA_AVAILABILITY
    assert result.steps_evaluated == 1
    assert [outcome.step for outcome in result.steps] == [attr.DATA_AVAILABILITY]
    # The terminal and stale evidence is still recorded, but it did not decide the month.
    assert attr.CORPORATE_ACTION_OR_TERMINAL_RETURN not in {
        outcome.step for outcome in result.steps
    }


@pytest.mark.parametrize(
    ("evidence_kwargs", "expected"),
    [
        ({"candidate_details": ("BELOW_MIN_TOTAL_NAMES",)}, attr.UNIVERSE_MEMBERSHIP),
        ({"eligible_count": 0}, attr.UNIVERSE_MEMBERSHIP),
        ({"leg_size": 0}, attr.UNIVERSE_MEMBERSHIP),
        ({"terminal_event_count": 2}, attr.CORPORATE_ACTION_OR_TERMINAL_RETURN),
        ({"stale_mark_count": 1}, attr.SIGNAL),
        ({"holding_flag": "price_discontinuity_in_holding"}, attr.SIGNAL),
        ({"affected_weight_count": 3}, attr.WEIGHT),
        ({"account_segment_tag": "FLAT_UNAVAILABLE"}, attr.EXECUTION_DATE),
        ({"execution_cost": Fraction(1, 1000)}, attr.COST),
    ],
)
def test_each_step_claims_the_evidence_it_is_responsible_for(
    evidence_kwargs: dict[str, object], expected: str
) -> None:
    """Every step of the order has its own trigger and claims it, with its evidence recorded."""
    evidence = attr.MonthEvidence(month="2024-03", factor="momentum", **evidence_kwargs)  # type: ignore[arg-type]
    result = attr.attribute_month(evidence)
    assert result.dominant_cause == expected
    last = result.steps[-1]
    assert last.step == expected
    assert last.status == "claimed"
    assert last.evidence, "a claiming step must publish the evidence it read"
    assert last.evidence["step"] == expected


def test_the_breakpoint_step_compares_against_floor_0_2_n() -> None:
    """A leg size equal to the strict breakpoint abstains; a deviation claims it."""
    aligned = attr.MonthEvidence(
        month="2024-04", factor="momentum", eligible_count=1000, leg_size=200
    )
    assert attr.attribute_month(aligned).dominant_cause is None
    deviant = attr.MonthEvidence(
        month="2024-04", factor="momentum", eligible_count=1000, leg_size=199
    )
    assert attr.attribute_month(deviant).dominant_cause == attr.RANK_OR_BREAKPOINT


def test_the_account_unavailability_is_a_data_availability_matter() -> None:
    """An unavailable account path is claimed as absent data, with its recorded raise code."""
    evidence = attr.MonthEvidence(
        month="2024-05",
        factor="lowvol",
        account_present=True,
        account_available=False,
        account_reason_code="unknown",
        account_raise_codes=("U23_CORPORATE_ACTION_IN_FLAT_SEGMENT",),
    )
    result = attr.attribute_month(evidence)
    assert result.dominant_cause == attr.DATA_AVAILABILITY
    assert "U23_CORPORATE_ACTION_IN_FLAT_SEGMENT" in result.steps[0].evidence["account_raise_codes"]


def test_the_review_ranking_is_deterministic_and_by_the_unresolved_spread() -> None:
    """Equal spreads fall back to the earlier month and then the factor: a total order."""
    evidences = [
        attr.MonthEvidence(month="2024-02", factor="momentum", recovery_spread=Fraction(1, 100)),
        attr.MonthEvidence(month="2024-01", factor="lowvol", recovery_spread=Fraction(1, 100)),
        attr.MonthEvidence(month="2024-01", factor="momentum", recovery_spread=Fraction(1, 100)),
        attr.MonthEvidence(month="2024-03", factor="momentum", recovery_spread=None),
    ]
    ranked = attr.rank_review_months(evidences, count=4)
    assert [(item.month, item.factor) for item in ranked] == [
        ("2024-01", "lowvol"),
        ("2024-01", "momentum"),
        ("2024-02", "momentum"),
        ("2024-03", "momentum"),
    ]
    assert attr.rank_review_months(evidences, count=2) == ranked[:2]


def _small_scenario() -> Scenario:
    """A matched-input two-asset, three-session world for the slow-reference diagnostic."""
    return Scenario(
        name="wp12_matched_small_universe",
        currency="USD",
        starting_cash=Fraction(1000),
        cost_rate=CostRate(
            fee=Fraction(0), half_spread=Fraction(0), slippage=Fraction(0), total=Fraction(0)
        ),
        borrow_rate_daily=Fraction(0),
        borrow_data_provenance="fixture",
        cash_rate_daily=Fraction(0),
        portfolio_label="ECONOMIC_FACTOR_SPREAD",
        assets=(Asset(id="A", price_basis="close"), Asset(id="B", price_basis="close")),
        sessions=(
            Session(
                date="2024-01-02",
                quotes={
                    "A": Quote(open=Fraction(10), close=Fraction(10), missing_reason=None),
                    "B": Quote(open=Fraction(20), close=Fraction(20), missing_reason=None),
                },
            ),
            Session(
                date="2024-01-03",
                quotes={
                    "A": Quote(open=Fraction(10), close=Fraction(11), missing_reason=None),
                    "B": Quote(open=Fraction(20), close=Fraction(19), missing_reason=None),
                },
            ),
            Session(
                date="2024-01-04",
                quotes={
                    "A": Quote(open=Fraction(11), close=Fraction(12), missing_reason=None),
                    "B": Quote(open=Fraction(19), close=Fraction(18), missing_reason=None),
                },
            ),
        ),
        dividends=(),
        splits=(),
        terminal_events=(),
        targets=(
            Target(
                decision_date="2024-01-02",
                weights={"A": Fraction(1, 2), "B": Fraction(-1, 2)},
                portfolio_label="ECONOMIC_FACTOR_SPREAD",
            ),
        ),
        fill_overrides=(),
    )


def test_the_matched_input_diagnostic_runs_the_slow_reference_once() -> None:
    """With matched inputs the diagnostic runs the WP3 reference and reports its own ledger."""
    diagnostic = attr.small_universe_diagnostic(_small_scenario())
    assert diagnostic.status == "computed"
    assert diagnostic.code is None
    assert diagnostic.asset_count == 2
    assert diagnostic.session_count == 3
    assert diagnostic.final_equity is not None
    assert diagnostic.max_abs_ledger_residual == 0, "the exact engine reconciles to zero"
    assert _small_scenario().name == "wp12_matched_small_universe"


def test_the_matched_input_diagnostic_refuses_without_inputs() -> None:
    """Without matched inputs it refuses; it never invents a universe (a diagnostic, not a loop)."""
    diagnostic = attr.small_universe_diagnostic(None)
    assert diagnostic.status == "not_computable"
    assert diagnostic.code == attr.MATCHED_INPUTS_UNAVAILABLE
    assert diagnostic.final_equity is None
    assert diagnostic.asset_count is None
