"""WP3 v1.3 (segment tags, one continuous account): validation, plan, U23 and D74 errors.

Every C25 code and its check order, the segment plan, each U23 rejection and each of the four D74
(U26) run-time errors are exercised here, in the exact reference simulator, the decimal34 mode and
the float64 vector engine (same typed error, same session). Fixtures 15-18 are covered by
``tests/integration/test_wp3_fixtures.py``.

U23 (D123): the zero-position case is recorded and economically inert and the decision-to-fill
interior case is attributed to the old segment's pre-open leg (fixtures 19/19b); the stale-residual
half, the terminal-event half and ``U23_UNRESOLVED_TERMINAL_IN_SEGMENTED_RUN`` still reject.
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest

from aiquant.engine.errors import (
    ScenarioError,
    ScenarioSchemaError,
    SchemaCode,
    UnsupportedCode,
    UnsupportedScenarioError,
)
from aiquant.engine.ledger import FIXTURE_TOLERANCE
from aiquant.engine.ref_simulator import SimulationResult, simulate
from aiquant.engine.scenario import Scenario, parse_scenario
from aiquant.engine.vector_engine import VectorResult, run_vector

FUNDED = "FUNDED_RESEARCH_PORTFOLIO"
SPREAD = "ECONOMIC_FACTOR_SPREAD"
FLAT = "FLAT_UNAVAILABLE"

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
A_PX = (("100", "104"), ("105", "110"), ("111", "108"), ("107", "112"), ("113", "115"))
B_PX = (("50", "49"), ("48", "52"), ("51", "50"), ("49", "47"), ("46", "48"))


def num(text: str) -> Decimal:
    return Decimal(text)


def target(
    day: str,
    tag: str | None,
    wa: str,
    wb: str,
    *,
    label: str | None = None,
    label_key: bool = False,
) -> dict[str, Any]:
    """One target; ``tag=None`` leaves out the ``segment`` key."""
    out: dict[str, Any] = {"decision_date": day, "weights": {"A": num(wa), "B": num(wb)}}
    if tag is not None:
        out["segment"] = tag
    if label is not None or label_key:
        out["portfolio_label"] = label
    return out


def funded(day: str) -> dict[str, Any]:
    return target(day, FUNDED, "0.5", "-0.5")


def flat(day: str) -> dict[str, Any]:
    return target(day, FLAT, "0", "0")


def make_doc(
    targets: list[dict[str, Any]],
    *,
    n_sessions: int = 8,
    missing: tuple[tuple[int, str], ...] = (),
    overrides: tuple[tuple[int, str], ...] = (),
    dividends: tuple[tuple[int, str], ...] = (),
    splits: tuple[tuple[int, str], ...] = (),
    terminals: tuple[tuple[int, str, str | None], ...] = (),
    provenance: str | None = None,
) -> dict[str, Any]:
    """Two assets, ``n_sessions`` sessions, a 10 bp cost and a 4 bp borrow rate per session."""
    sessions: list[dict[str, Any]] = []
    for i in range(n_sessions):
        a_open, a_close = A_PX[i % len(A_PX)]
        b_open, b_close = B_PX[i % len(B_PX)]
        quotes: dict[str, Any] = {
            "A": {"open": num(a_open), "close": num(a_close)},
            "B": {"open": num(b_open), "close": num(b_close)},
        }
        for index, asset in missing:
            if index == i:
                quotes[asset] = {"open": None, "close": None, "missing_reason": "no_trade"}
        for index, asset, _proceeds in terminals:
            if i >= index and asset in quotes:
                quotes[asset] = {"open": None, "close": None, "missing_reason": "terminated"}
        sessions.append({"date": DATES[i], "quotes": quotes})
    inputs: dict[str, Any] = {
        "currency": "USD",
        "starting_cash": num("1000"),
        "cost_rate": {
            "fee": num("0.0005"),
            "half_spread": num("0.0002"),
            "slippage": num("0.0003"),
            "total": num("0.001"),
        },
        "borrow_rate_daily": num("0.0004"),
        "cash_rate_daily": num("0"),
        "assets": [{"id": "A", "price_basis": "raw"}, {"id": "B", "price_basis": "raw"}],
        "sessions": sessions,
        "dividends": [
            {"asset": a, "ex_date": DATES[i], "amount_per_share": num("0.5")} for i, a in dividends
        ],
        "splits": [
            {"asset": a, "effective_date": DATES[i], "ratio_new_shares_per_old": num("2")}
            for i, a in splits
        ],
        "terminal_events": [
            {
                "asset": a,
                "effective_date": DATES[i],
                "proceeds_per_share": None if p is None else num(p),
                "recovery_scenarios": [num("0.0"), num("0.5")] if p is None else [],
            }
            for i, a, p in terminals
        ],
        "targets": targets,
        "fill_overrides": [
            {"session": DATES[i], "asset": a, "status": "unfilled", "reason_code": "no_trade"}
            for i, a in overrides
        ],
    }
    if provenance is not None:
        inputs["borrow_data_provenance"] = provenance
    return {"schema_version": num("1"), "scenario": "t", "inputs": inputs}


def standard_targets() -> list[dict[str, Any]]:
    """FUNDED (decision 0), FLAT (decision 2, exit executes at session 3), FUNDED (decision 4)."""
    return [funded(DATES[0]), flat(DATES[2]), funded(DATES[4])]


def reject_code(doc: dict[str, Any]) -> tuple[str, str]:
    """The (code, message) of the whole-run rejection of ``doc``."""
    with pytest.raises(ScenarioError) as excinfo:
        parse_scenario(doc)
    return excinfo.value.code, str(excinfo.value)


# ------------------------------------------------------------------------------ C25 validation


def test_a_valid_segmented_scenario_loads_and_runs() -> None:
    scenario = parse_scenario(make_doc(standard_targets()))
    assert scenario.segmented
    result = simulate(scenario)
    assert [s["tag"] for s in result.segments] == [FUNDED, FLAT, FUNDED]
    assert result.labels == ("cost_scenario",)  # D73 U20: account level, never a portfolio label


def test_rule1_a_target_without_a_tag_in_a_segmented_scenario() -> None:
    targets = [funded(DATES[0]), target(DATES[2], None, "0.5", "-0.5")]
    code, message = reject_code(make_doc(targets))
    assert code == "SEGMENT_TAG_MISSING"
    assert DATES[2] in message


def test_rule2_an_unknown_tag() -> None:
    targets = [funded(DATES[0]), target(DATES[2], "FUNDED", "0.5", "-0.5")]
    code, message = reject_code(make_doc(targets))
    assert code == "SEGMENT_TAG_UNKNOWN"
    assert "'FUNDED'" in message


def test_rule3_a_flat_target_carrying_a_label() -> None:
    targets = [funded(DATES[0]), target(DATES[2], FLAT, "0", "0", label=FUNDED)]
    code, message = reject_code(make_doc(targets))
    assert code == "FLAT_SEGMENT_CARRIES_LABEL"
    assert DATES[2] in message
    assert "label" in message


def test_rule3_a_null_label_on_a_flat_target_is_not_a_label() -> None:
    targets = [funded(DATES[0]), target(DATES[2], FLAT, "0", "0", label_key=True)]
    assert parse_scenario(make_doc(targets)).segmented  # present but null: allowed (C24)


def test_rule4_a_flat_target_with_a_non_zero_weight() -> None:
    targets = [funded(DATES[0]), target(DATES[2], FLAT, "0.1", "0")]
    code, message = reject_code(make_doc(targets))
    assert code == "FLAT_SEGMENT_NONZERO_TARGET"
    assert "A" in message
    assert FLAT in message


def test_rule5_a_label_that_differs_from_the_tag() -> None:
    targets = [funded(DATES[0]), target(DATES[2], FUNDED, "0.5", "-0.5", label=SPREAD)]
    code, message = reject_code(make_doc(targets))
    assert code == "SEGMENT_LABEL_CONFLICT"
    assert DATES[2] in message


def test_rule5_the_same_label_as_the_tag_is_redundant_and_allowed() -> None:
    targets = [funded(DATES[0]), target(DATES[2], FUNDED, "0.5", "-0.5", label=FUNDED)]
    assert parse_scenario(make_doc(targets)).segmented


@pytest.mark.parametrize(
    ("tag", "wa", "wb", "word"),
    [
        (FUNDED, "0.6", "-0.4", "net"),  # gross 1, net 0.2 (fixture 16a)
        (FUNDED, "0.5", "-0.6", "gross"),  # gross 1.1
        (FUNDED, "0.3", "-0.3", "gross"),
        (SPREAD, "1", "-0.5", "gross"),
        (SPREAD, "1.2", "-0.8", "net"),  # gross 2, net 0.4: the D52 net check for the spread
        (SPREAD, "0.5", "-0.5", "gross"),  # a funded book tagged spread
        (FUNDED, "0", "0", "gross"),  # all-zero tagged with a portfolio label: a flat exit
    ],
)
def test_rule6_labelled_target_exposure_is_strict_at_every_target(
    tag: str, wa: str, wb: str, word: str
) -> None:
    ok = funded(DATES[0]) if tag == FUNDED else target(DATES[0], SPREAD, "1", "-1")
    bad = target(DATES[2], tag, wa, wb)
    code, message = reject_code(make_doc([ok, flat(DATES[1]), bad]))
    assert code == "PORTFOLIO_LABEL_EXPOSURE_MISMATCH"
    assert DATES[2] in message
    assert word in message


def test_rule6_applies_to_the_first_target_too() -> None:
    code, _ = reject_code(make_doc([target(DATES[0], FUNDED, "0.7", "-0.7")]))
    assert code == "PORTFOLIO_LABEL_EXPOSURE_MISMATCH"


def test_rule7_two_different_portfolio_labels_in_one_account() -> None:
    targets = [funded(DATES[0]), flat(DATES[2]), target(DATES[4], SPREAD, "1", "-1")]
    code, message = reject_code(make_doc(targets))
    assert code == "SEGMENT_LABEL_MIXED"
    assert FUNDED in message
    assert SPREAD in message


def test_scenario_level_label_is_forbidden_in_a_segmented_run() -> None:
    doc = make_doc(standard_targets())
    doc["inputs"]["portfolio_label"] = FUNDED
    code, message = reject_code(doc)
    assert code == "SCENARIO_LABEL_IN_SEGMENTED_RUN"
    assert "U15" in message


def test_check_order_first_violating_target_in_input_order_wins() -> None:
    targets = [
        funded(DATES[0]),
        target(DATES[1], FLAT, "0.1", "0"),  # rule 4
        target(DATES[2], None, "0.5", "-0.5"),  # rule 1, later
    ]
    assert reject_code(make_doc(targets))[0] == "FLAT_SEGMENT_NONZERO_TARGET"
    reordered = [targets[0], targets[2], targets[1]]  # the first violation is now rule 1
    assert reject_code(make_doc(reordered))[0] == "SEGMENT_TAG_MISSING"


def test_check_order_within_one_flat_target_label_before_nonzero() -> None:
    targets = [funded(DATES[0]), target(DATES[2], FLAT, "0.1", "0", label=FUNDED)]
    assert reject_code(make_doc(targets))[0] == "FLAT_SEGMENT_CARRIES_LABEL"


def test_check_order_within_one_labelled_target_conflict_before_exposure() -> None:
    targets = [funded(DATES[0]), target(DATES[2], FUNDED, "0.6", "-0.4", label=SPREAD)]
    assert reject_code(make_doc(targets))[0] == "SEGMENT_LABEL_CONFLICT"


def test_check_order_per_target_rules_come_before_the_mixed_label_rule() -> None:
    targets = [funded(DATES[0]), target(DATES[2], SPREAD, "1", "-0.5")]  # mixed AND bad exposure
    assert reject_code(make_doc(targets))[0] == "PORTFOLIO_LABEL_EXPOSURE_MISMATCH"


def test_check_order_scenario_level_label_is_checked_first() -> None:
    doc = make_doc([target(DATES[0], FUNDED, "0.7", "-0.7")])
    doc["inputs"]["portfolio_label"] = FUNDED
    assert reject_code(doc)[0] == "SCENARIO_LABEL_IN_SEGMENTED_RUN"


def test_a_non_string_segment_is_a_type_error() -> None:
    doc = make_doc([funded(DATES[0])])
    doc["inputs"]["targets"][0]["segment"] = None
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.WRONG_TYPE


def test_a_non_string_target_label_is_a_type_error() -> None:
    doc = make_doc([funded(DATES[0])])
    doc["inputs"]["targets"][0]["portfolio_label"] = 5
    with pytest.raises(ScenarioSchemaError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == SchemaCode.WRONG_TYPE


def test_every_c25_code_is_a_whole_run_rejection_with_no_engine_run() -> None:
    """A rejected scenario never reaches an engine: there is no Scenario object to simulate."""
    for targets in (
        [target(DATES[0], None, "0.5", "-0.5"), funded(DATES[2])],
        [target(DATES[0], "X", "0.5", "-0.5")],
    ):
        with pytest.raises(ScenarioSchemaError):
            parse_scenario(make_doc(targets))


# ------------------------------------------------------------------- unsegmented is unchanged


def test_unsegmented_target_level_portfolio_label_is_still_an_unknown_key() -> None:
    doc = make_doc([target(DATES[0], None, "0.5", "-0.5", label=FUNDED)])
    code, message = reject_code(doc)
    assert code == "UNKNOWN_KEY"
    assert "portfolio_label" in message


def test_unsegmented_labelled_scenario_keeps_the_v12_checks() -> None:
    doc = make_doc([target(DATES[0], None, "0.5", "-0.5"), target(DATES[2], None, "0", "0")])
    doc["inputs"]["portfolio_label"] = FUNDED
    code, message = reject_code(doc)
    assert code == "PORTFOLIO_LABEL_EXPOSURE_MISMATCH"
    assert "flat target" in message  # D52: no flat exit inside a labelled (unsegmented) scenario


def test_unsegmented_flat_target_without_a_label_has_no_segment_report() -> None:
    doc = make_doc([target(DATES[0], None, "0.5", "-0.5"), target(DATES[2], None, "0", "0")])
    scenario = parse_scenario(doc)
    assert not scenario.segmented
    result = simulate(scenario)
    assert result.segments == ()
    assert result.account_continuity is None
    assert all("segment_series" not in e for e in result.events)


# ---------------------------------------------------------------------------------- the plan


def test_segment_plan_merges_consecutive_equal_tags_and_sorts_by_decision_date() -> None:
    targets = [flat(DATES[4]), funded(DATES[1]), funded(DATES[0]), funded(DATES[2])]
    plan = parse_scenario(make_doc(targets)).segment_plan()
    assert [(s.segment_id, s.tag) for s in plan.segments] == [(1, FUNDED), (2, FLAT)]
    first = plan.segments[0]
    assert first.decision_dates == (DATES[0], DATES[1], DATES[2])
    assert first.opened_by_decision_date == DATES[0]
    assert first.opened_at_session == DATES[1]  # the next listed session after the decision
    assert first.closed_at_session == DATES[5]  # execution session of the flat target
    assert plan.segments[1].closed_at_session is None
    assert plan.segment_id_by_decision_date[DATES[2]] == 1
    assert plan.spec(2).is_flat
    assert not plan.spec(1).is_flat


def test_segment_plan_needs_a_segmented_scenario() -> None:
    scenario = parse_scenario(make_doc([target(DATES[0], None, "0.5", "-0.5")]))
    with pytest.raises(ValueError, match="segmented"):
        scenario.segment_plan()


def test_same_label_after_a_flat_period_is_a_new_segment() -> None:
    plan = parse_scenario(make_doc(standard_targets())).segment_plan()
    assert [s.tag for s in plan.segments] == [FUNDED, FLAT, FUNDED]
    assert [s.segment_id for s in plan.segments] == [1, 2, 3]


# ------------------------------------------------------------------------------- U23 (D123)


def test_u23_a_zero_position_dividend_is_recorded_and_the_series_is_unchanged() -> None:
    """D123(a), fixture 19: a dividend inside the flat window on a ZERO position is RECORDED (a
    genuine exact zero, never skipped) and leaves the account series identical to the twin run
    without the event - the real raise of D77 must not fire."""
    doc = make_doc(standard_targets(), dividends=((4, "B"),))  # inside the flat period
    run = simulate(parse_scenario(doc))
    twin = simulate(parse_scenario(make_doc(standard_targets())))
    action = [
        e for e in run.events if e["type"] == "corporate_action" and e["subtype"] == "dividend"
    ]
    assert len(action) == 1  # recorded, never silently skipped
    assert action[0]["entitled_shares"] == 0
    assert action[0]["cash_flow"] == 0  # an exact zero from a zero quantity, no reason code
    closes = [e for e in run.events if e["type"] == "close"]
    twin_closes = [e for e in twin.events if e["type"] == "close"]
    assert [(e["session"], e["equity"], e["period_return"]) for e in closes] == [
        (e["session"], e["equity"], e["period_return"]) for e in twin_closes
    ]
    dispositions = run.corporate_action_dispositions
    assert [(d["session"], d["asset"], d["disposition"]) for d in dispositions] == [
        (DATES[4], "B", "recorded_inert_zero_position")
    ]
    vec = run_vector(parse_scenario(doc), tolerance=FIXTURE_TOLERANCE)
    assert vec.corporate_action_dispositions == (
        (DATES[4], "B", "dividend", "recorded_inert_zero_position"),
    )


def test_u23_a_zero_position_split_still_reports_the_mark_rebase() -> None:
    """D123(a): a split on a zero position moves no account quantity but still restates the mark
    (C09: V / ratio), and the event is recorded like fixture 04's held split."""
    doc = make_doc(standard_targets(), splits=((4, "B"),))
    run = simulate(parse_scenario(doc))
    action = [e for e in run.events if e["type"] == "corporate_action" and e["subtype"] == "split"]
    assert len(action) == 1
    assert action[0]["shares_before"] == 0
    assert action[0]["shares_after"] == 0
    assert action[0]["valuation_price_after"] == action[0]["valuation_price_before"] / 2
    assert run.corporate_action_dispositions[0]["disposition"] == "recorded_inert_zero_position"
    twin = simulate(parse_scenario(make_doc(standard_targets())))
    assert [e["equity"] for e in run.events if e["type"] == "close"] == [
        e["equity"] for e in twin.events if e["type"] == "close"
    ]


def test_u23_the_zero_position_rule_covers_a_flat_first_target_from_its_execution_session() -> None:
    """The real-data shape: the account's FIRST segment is flat, so nothing is ever held before
    its execution session - a dividend there is a recorded zero, not a raise (D123(a); file 19's
    pre-first-execution dividend)."""
    doc = make_doc([flat(DATES[0]), funded(DATES[2])], dividends=((1, "A"),))
    run = simulate(parse_scenario(doc))
    action = next(e for e in run.events if e["type"] == "corporate_action")
    assert (action["session"], action["entitled_shares"], action["cash_flow"]) == (DATES[1], 0, 0)


def test_u23_the_last_flat_segment_runs_to_the_end_of_the_sample() -> None:
    """D77's window reaches the end of the sample for the last flat segment; a later zero-position
    action is still only a recorded inert event."""
    targets = [funded(DATES[0]), flat(DATES[2])]  # flat executes at session 3, to the end
    run = simulate(parse_scenario(make_doc(targets, dividends=((7, "A"),))))
    action = next(e for e in run.events if e["type"] == "corporate_action")
    assert (action["session"], action["cash_flow"]) == (DATES[7], 0)
    assert run.corporate_action_dispositions[0]["session"] == DATES[7]


def test_u23_the_interior_case_pays_the_dividend_in_the_old_segments_pre_open_leg() -> None:
    """D123(b), fixture 19b: at the flat segment's execution session the account is flat only BY
    THE CLOSE, so the entitlement is judged at the previous close and paid in full; the flow lands
    in the OLD labelled segment's ``prior_close_to_open`` leg, and the flat segment's own return is
    its exit cost only."""
    doc = make_doc(standard_targets(), dividends=((3, "A"),))  # the flat exit session
    run = simulate(parse_scenario(doc))
    dividend = next(e for e in run.events if e["type"] == "corporate_action")
    assert dividend["entitled_shares"] != 0
    assert dividend["cash_flow"] == dividend["entitled_shares"] * dividend["amount_per_share"]
    close = next(e for e in run.events if e["type"] == "close" and e["session"] == DATES[3])
    legs = close["segment_series"]["observations"]
    assert [(o["segment_id"], o["leg"]) for o in legs] == [
        (1, "prior_close_to_open"),
        (2, "open_to_close"),
    ]
    pre_open, flat_leg = legs
    twin_close = next(
        e
        for e in simulate(parse_scenario(make_doc(standard_targets()))).events
        if e["type"] == "close" and e["session"] == DATES[3]
    )
    twin_pre = twin_close["segment_series"]["observations"][0]
    # the whole difference from the no-dividend twin is the entitlement, and it sits in the OLD leg
    assert pre_open["end_equity"] - twin_pre["end_equity"] == dividend["cash_flow"]
    assert flat_leg["start_equity"] == pre_open["end_equity"]
    # the flat segment's own return is the exit cost only (its target is all-zero)
    assert flat_leg["end_equity"] == flat_leg["start_equity"] - flat_leg["costs_charged_at_open"]
    assert run.corporate_action_dispositions == ()  # a held action is not an inert zero one


def test_u23_a_stale_residual_inside_the_flat_period_still_raises() -> None:
    """D123(d): a blocked flat exit leaves a residual position, and a corporate action on it while
    the flat period continues is U23's other half - every engine mode raises, at that session."""
    # A cannot be sold at the flat execution session, so it is still held when the dividend pays
    scenario = parse_scenario(
        make_doc(standard_targets(), missing=((3, "A"),), dividends=((4, "A"),))
    )
    for run in both_engines(scenario):
        with pytest.raises(UnsupportedScenarioError) as excinfo:
            run()
        assert excinfo.value.code == UnsupportedCode.U23_CORPORATE_ACTION_IN_FLAT_SEGMENT
        assert excinfo.value.location == DATES[4]
        assert "U23" in str(excinfo.value)


def test_u23_a_held_action_the_flat_exit_cannot_clear_still_raises() -> None:
    """D123(b) resolves the interior case only when the SAME session's exit takes the position to
    zero; a blocked exit that leaves it held is the stale-residual half (D123(d)) and raises."""
    scenario = parse_scenario(
        make_doc(standard_targets(), missing=((3, "A"),), dividends=((3, "A"),))
    )
    for run in both_engines(scenario):
        with pytest.raises(UnsupportedScenarioError) as excinfo:
            run()
        assert excinfo.value.code == UnsupportedCode.U23_CORPORATE_ACTION_IN_FLAT_SEGMENT
        assert excinfo.value.location == DATES[3]


def test_u23_a_zero_position_resolved_terminal_event_is_recorded_and_inert() -> None:
    """D123(a) read for the third corporate-action kind: at ZERO shares a RESOLVED terminal event
    moves nothing (C11 proceeds = 0 x proceeds = 0), so it is recorded and the series is the twin's
    - the case the real account path meets at its flat segment's end."""
    doc = make_doc([funded(DATES[0]), flat(DATES[2])], terminals=((4, "A", "90"),))
    run = simulate(parse_scenario(doc))
    event = next(e for e in run.events if e["type"] == "corporate_action")
    assert event["subtype"] == "terminal_resolved"
    assert event["shares_before"] == 0
    assert event["proceeds"] == 0
    assert run.corporate_action_dispositions[0]["disposition"] == "recorded_inert_zero_position"
    twin = simulate(parse_scenario(make_doc([funded(DATES[0]), flat(DATES[2])])))
    assert [e["equity"] for e in run.events if e["type"] == "close"] == [
        e["equity"] for e in twin.events if e["type"] == "close"
    ]


def test_u23_a_held_resolved_terminal_event_in_the_flat_window_still_raises() -> None:
    """No fixture reads a terminal event on a HELD position inside a flat window (not the
    dividends/splits of 19/19b, not the stale-residual half of D123(d)): every engine mode raises
    at run time, naming the session and the U23 family."""
    scenario = parse_scenario(make_doc(standard_targets(), terminals=((3, "A", "90"),)))
    for run in both_engines(scenario):
        with pytest.raises(UnsupportedScenarioError) as excinfo:
            run()
        assert excinfo.value.code == UnsupportedCode.U23_CORPORATE_ACTION_IN_FLAT_SEGMENT
        assert excinfo.value.location == DATES[3]
        assert "U23" in str(excinfo.value)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"dividends": ((2, "A"),)},  # last session of the first labelled segment, before the exit
        {"dividends": ((1, "A"),)},
        {"dividends": ((6, "A"),)},  # inside the second labelled segment
        {"splits": ((6, "B"),)},
    ],
)
def test_u23_corporate_actions_in_labelled_segments_are_ordinary_ledger_events(
    kwargs: dict[str, Any],
) -> None:
    scenario = parse_scenario(make_doc(standard_targets(), **kwargs))
    result = simulate(scenario)
    assert any(e["type"] == "corporate_action" for e in result.events)
    assert result.corporate_action_dispositions == ()  # outside every flat window
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    assert vec.segments is not None


def test_u23_does_not_apply_to_unsegmented_flat_targets() -> None:
    doc = make_doc([target(DATES[0], None, "0.5", "-0.5"), target(DATES[2], None, "0", "0")])
    doc["inputs"]["dividends"] = [{"asset": "A", "ex_date": DATES[4], "amount_per_share": num("1")}]
    assert not parse_scenario(doc).segmented


def test_an_unresolved_terminal_event_in_a_segmented_run_raises() -> None:
    targets = [funded(DATES[0])]
    doc = make_doc(targets, terminals=((5, "B", None),))
    with pytest.raises(UnsupportedScenarioError) as excinfo:
        parse_scenario(doc)
    assert excinfo.value.code == UnsupportedCode.U23_UNRESOLVED_TERMINAL_IN_SEGMENTED_RUN


def test_a_resolved_terminal_event_in_a_labelled_segment_is_accepted() -> None:
    doc = make_doc([funded(DATES[0])], terminals=((5, "B", "40"),), n_sessions=8)
    scenario = parse_scenario(doc)
    result = simulate(scenario)
    assert any(e.get("subtype") == "terminal_resolved" for e in result.events)


# ------------------------------------------------------------------------------- D74 (U26)


def both_engines(scenario: Scenario) -> list[Callable[[], object]]:
    return [
        lambda: simulate(scenario),
        lambda: simulate(scenario, precision="decimal34"),
        lambda: run_vector(scenario, tolerance=FIXTURE_TOLERANCE),
    ]


def assert_u26(scenario: Scenario, code: UnsupportedCode, session: str) -> None:
    """All three engine modes raise the same typed error at the same session, naming U26."""
    for run in both_engines(scenario):
        with pytest.raises(UnsupportedScenarioError) as excinfo:
            run()
        assert excinfo.value.code == code
        assert excinfo.value.location == session
        assert "U26" in str(excinfo.value)


def retry_targets() -> list[dict[str, Any]]:
    """FUNDED, then a flat decision at session 2 whose exit executes at session 3."""
    return [funded(DATES[0]), flat(DATES[2])]


def test_d72_happy_path_blocked_exit_is_retried_at_the_next_open_in_every_engine() -> None:
    doc = make_doc([*retry_targets(), funded(DATES[4])], missing=((3, "B"),))
    scenario = parse_scenario(doc)
    result = simulate(scenario)
    executions = [e for e in result.events if e["type"] == "execution"]
    assert [(e["session"], e["execution_kind"]) for e in executions] == [
        (DATES[1], "decision"),
        (DATES[3], "decision"),
        (DATES[4], "retry"),
        (DATES[5], "decision"),
    ]
    first_exit, retry = executions[1], executions[2]
    assert first_exit["orders"]["B"]["fill_status"] == "blocked"
    assert first_exit["flat_exit"] == {
        "complete": False,
        "blocked_assets": ["B"],
        "retry_at_next_session_open": True,
    }
    assert retry["retry_of_execution_session"] == DATES[3]
    assert retry["decision_date"] == first_exit["decision_date"] == DATES[2]
    assert retry["decision_info_cutoff"] == f"close of {DATES[2]}"
    assert retry["flat_exit"]["complete"] is True
    # the stale short is carried, never zero, and the flat close reports the residual exposure
    close = next(e for e in result.events if e["type"] == "close" and e["session"] == DATES[3])
    assert close["positions"]["B"]["stale"] is True
    assert close["positions"]["B"]["price_used"] == Fraction(50)  # last valid close of session 2
    assert close["flat_period_status"]["not_fully_flat"] is True
    flat_record = result.segments[1]
    assert flat_record["not_fully_flat"] is True
    assert flat_record["residual_exposure_closes"] == [DATES[3]]
    assert flat_record["labels"] == ["cost_scenario"]  # a stale short is held at a flat close
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    assert vec.segments is not None
    assert list(vec.execution_kind[:6]) == [0, 1, 0, 1, 2, 1]


def test_the_retry_attributes_costs_and_both_legs_to_the_flat_segment() -> None:
    doc = make_doc([*retry_targets(), funded(DATES[4])], missing=((3, "B"),))
    result = simulate(parse_scenario(doc))
    retry_close = next(
        e for e in result.events if e["type"] == "close" and e["session"] == DATES[4]
    )
    legs = retry_close["segment_series"]["observations"]
    assert [(o["segment_id"], o["leg"]) for o in legs] == [
        (2, "prior_close_to_open"),
        (2, "open_to_close"),
    ]
    flat_record = result.segments[1]
    exit_costs = [
        e["costs"]
        for e in result.events
        if e["type"] == "execution" and e["decision_date"] == DATES[2]
    ]
    assert flat_record["costs_total"] == sum(exit_costs)
    assert len(exit_costs) == 2  # the first attempt and the retry both charge costs


def test_d74_a_new_decision_at_the_pending_retry_open_raises() -> None:
    # the flat exit (decision 2) is blocked at session 3; a decision at session 3 executes at 4
    targets = [*retry_targets(), funded(DATES[3])]
    scenario = parse_scenario(make_doc(targets, missing=((3, "B"),)))
    assert_u26(scenario, UnsupportedCode.U26_NEW_DECISION_AT_PENDING_RETRY, DATES[4])


def test_d74_an_asset_still_blocked_at_the_retry_open_raises() -> None:
    scenario = parse_scenario(make_doc(retry_targets(), missing=((3, "B"), (4, "B"))))
    assert_u26(scenario, UnsupportedCode.U26_EXIT_STILL_BLOCKED_AT_RETRY, DATES[4])


def test_d74_a_retry_after_an_unfilled_override_raises() -> None:
    scenario = parse_scenario(make_doc(retry_targets(), overrides=((3, "A"),)))
    assert_u26(scenario, UnsupportedCode.U26_RETRY_AFTER_UNFILLED_OVERRIDE, DATES[3])


def test_d74_an_override_alone_without_a_missing_quote_also_raises_on_the_exit() -> None:
    # B is quoted and filled; only A is overridden: still an incomplete exit after an override
    scenario = parse_scenario(make_doc([funded(DATES[0]), flat(DATES[2])], overrides=((3, "B"),)))
    assert_u26(scenario, UnsupportedCode.U26_RETRY_AFTER_UNFILLED_OVERRIDE, DATES[3])


def test_d74_a_position_stale_until_the_end_of_the_sample_raises() -> None:
    # the flat exit executes at the last listed session and B has no quote there
    last = len(DATES) - 1
    targets = [funded(DATES[0]), flat(DATES[last - 1])]
    scenario = parse_scenario(make_doc(targets, missing=((last, "B"),)))
    assert_u26(scenario, UnsupportedCode.U26_STALE_UNTIL_END_OF_SAMPLE, DATES[last])


def test_a_blocked_order_of_a_labelled_target_is_not_retried() -> None:
    """C13 is unchanged: only a FLAT_UNAVAILABLE exit has a retry."""
    targets = [funded(DATES[0]), target(DATES[2], FUNDED, "-0.5", "0.5")]
    scenario = parse_scenario(make_doc(targets, missing=((3, "B"),)))
    result = simulate(scenario)
    sessions = [e["session"] for e in result.events if e["type"] == "execution"]
    assert sessions == [DATES[1], DATES[3]]
    assert all("execution_kind" not in e for e in result.events)
    blocked = next(
        e for e in result.events if e["type"] == "execution" and e["session"] == DATES[3]
    )
    assert blocked["orders"]["B"]["fill_status"] == "blocked"


def test_a_complete_flat_exit_schedules_no_retry() -> None:
    scenario = parse_scenario(make_doc(standard_targets()))
    result = simulate(scenario)
    assert [e["session"] for e in result.events if e["type"] == "execution"] == [
        DATES[1],
        DATES[3],
        DATES[5],
    ]
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    assert list(vec.execution_kind) == [0, 1, 0, 1, 0, 1, 0, 0]


def test_a_flat_first_target_exits_nothing_and_opens_a_flat_segment() -> None:
    """D73 U19: a flat first target is allowed; zero traded, zero cost; no segment before it."""
    scenario = parse_scenario(make_doc([flat(DATES[1]), funded(DATES[3])]))
    result = simulate(scenario)
    first_exec = next(e for e in result.events if e["type"] == "execution")
    assert first_exec["traded_notional"] == 0
    assert first_exec["costs"] == 0
    assert [s["tag"] for s in result.segments] == [FLAT, FUNDED]
    assert result.segments[0]["labels"] == []
    closes = [e for e in result.events if e["type"] == "close"]
    assert closes[0]["segment_series"] is None
    assert closes[0]["segment_series_reason"] == "pre_first_execution"
    assert closes[1]["segment_series"] is None  # the decision close itself starts no segment
    assert closes[2]["unowned_pre_open_leg"]["return"] == 0
    assert closes[2]["segment_series"]["observations"][0]["tag"] == FLAT
    vec = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    assert vec.segments is not None
    assert list(vec.segments.tags) == [FLAT, FUNDED]


# ------------------------------------------------------------------- reporting identities


def check_identities(result: SimulationResult) -> None:
    """Exact legs, segment chain, costs and borrow partitions (C27)."""
    events = result.events
    closes = [e for e in events if e["type"] == "close"]
    for close in closes:
        series = close["segment_series"]
        if series is None:
            continue
        factor = 1
        for obs in series["observations"]:
            factor = factor * (1 + obs["return"])
        assert factor == 1 + close["period_return"]
    continuity = result.account_continuity
    assert continuity is not None
    assert (
        continuity["account_return_from_equities"]
        == (continuity["account_return_from_segment_chain"])
    )
    costs = sum((e["costs"] for e in events if e["type"] == "execution"), 0)
    borrow = sum((c["borrow_accrual"] for c in closes if c["segment_series"] is not None), 0)
    assert sum((s["costs_total"] for s in result.segments), 0) == costs
    assert sum((s["borrow_total"] for s in result.segments), 0) == borrow
    for segment in result.segments:
        if segment["tag"] != FLAT:
            continue
        for close in closes:
            if close["session"] not in segment["close_sessions"]:
                continue
            holds = any(p["shares"] != 0 for p in close["positions"].values())
            if not holds:
                assert close["borrow_accrual"] == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"missing": ((3, "B"),)},
        {"provenance": "FEED"},
        {"dividends": ((1, "A"),), "splits": ((6, "B"),)},
    ],
    ids=["plain", "blocked-exit", "provenance", "ca-in-labelled"],
)
def test_reporting_identities_hold_exactly(kwargs: dict[str, Any]) -> None:
    targets = standard_targets()
    scenario = parse_scenario(make_doc(targets, **kwargs))
    check_identities(simulate(scenario))
    decimal = simulate(scenario, precision="decimal34")
    assert decimal.account_continuity is not None
    chain = decimal.account_continuity["account_return_from_segment_chain"]
    equities = decimal.account_continuity["account_return_from_equities"]
    assert abs(chain - equities) < Decimal("1e-25")


def test_provenance_removes_cost_scenario_from_segment_and_account_labels() -> None:
    with_feed = simulate(parse_scenario(make_doc(standard_targets(), provenance="FEED")))
    assert with_feed.labels == ()
    assert [s["labels"] for s in with_feed.segments] == [[FUNDED], [], [FUNDED]]
    without = simulate(parse_scenario(make_doc(standard_targets())))
    assert [s["labels"] for s in without.segments] == [
        [FUNDED, "cost_scenario"],
        [],
        [FUNDED, "cost_scenario"],
    ]


def test_exit_costs_belong_to_the_flat_segment_and_entry_costs_to_the_new_one() -> None:
    result = simulate(parse_scenario(make_doc(standard_targets())))
    executions = [e for e in result.events if e["type"] == "execution"]
    costs = [e["costs"] for e in executions]
    assert [s["costs_total"] for s in result.segments] == [costs[0], costs[1], costs[2]]
    exit_close = next(e for e in result.events if e["type"] == "close" and e["session"] == DATES[3])
    first, second = exit_close["segment_series"]["observations"]
    assert (first["segment_id"], first["leg"]) == (1, "prior_close_to_open")
    assert "costs_charged_at_open" not in first
    assert (second["segment_id"], second["leg"]) == (2, "open_to_close")
    assert second["costs_charged_at_open"] == costs[1]
    assert second["return"] == -costs[1] / executions[1]["pre_trade"]["equity"]


def test_vector_overlay_agrees_with_the_reference_on_a_blocked_exit() -> None:
    scenario = parse_scenario(make_doc([*retry_targets(), funded(DATES[4])], missing=((3, "B"),)))
    result = simulate(scenario)
    vec: VectorResult = run_vector(scenario, tolerance=FIXTURE_TOLERANCE)
    assert vec.segments is not None
    for i, rec in enumerate(result.segments):
        assert list(vec.segments.labels[i]) == rec["labels"]
        assert float(rec["return"]) == pytest.approx(vec.segments.segment_return[i], abs=1e-10)
        assert float(rec["costs_total"]) == pytest.approx(vec.segments.costs_total[i], abs=1e-10)
        assert bool(vec.segments.not_fully_flat[i]) is rec.get("not_fully_flat", False)
    assert vec.segments.account_return_from_equities == pytest.approx(
        vec.segments.account_return_from_segment_chain, abs=1e-12
    )


def test_segment_plan_refuses_an_untagged_target_instead_of_guessing() -> None:
    """Defensive: validation guarantees a tag on every target; the plan never invents one."""
    import dataclasses

    scenario = parse_scenario(make_doc(standard_targets()))
    broken = dataclasses.replace(
        scenario,
        targets=(*scenario.targets[:2], dataclasses.replace(scenario.targets[2], segment=None)),
    )
    with pytest.raises(ValueError, match="no segment tag"):
        broken.segment_plan()
