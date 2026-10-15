"""C6 acceptance: the per-campaign record (fixture ``00``), the FDR blocks and the runtime/cost
extrapolation (fixture ``04``).

The two worked campaigns of ``00_campaign_record.yaml`` are declared registry states ("illustrative
data; the arithmetic is exact"): their stage counts are fed to the **real** record builder and every
derived value the fixture pins is asserted - the pass rates with their empty-denominator nulls, the
promotion event, the hypothesis-family structure, the FDR constructions and the budget arithmetic -
so the record path is proved to compute the fixture's own numbers.
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from typing import Any

from support import REPO, frozen_fixture_spec

from aiquant.campaigns.record import (
    StageCounts,
    campaign_aggregate,
    campaign_record,
    complete_null_fdp,
    mixed_truth_fdp,
    rate_or_null,
)
from aiquant.campaigns.runtime import SliceMeasurement, extrapolate
from aiquant.campaigns.seeds import CALIBRATION
from aiquant.nulls.manifest import runtime_sizing, world_index
from aiquant.nulls.worlds.zero_edge import zero_edge_world
from aiquant.search.stats.primary import holm_correction


def _campaign_one() -> StageCounts:
    """The declared stage state of ``C6-CAMP-0001`` (fixture ``00``; declared inputs)."""
    return StageCounts(
        proposals=12,
        attempts_logged=12,
        duplicate_attempts=2,
        distinct_specifications=10,
        evaluations_attempted=10,
        evaluations_completed=9,
        evaluations_failed=1,
        failure_reasons=("results_unreadable",),
        feasibility_reaching=9,
        feasibility_rejected=5,
        cost_reaching=4,
        cost_rejected=3,
        neighborhood_reaching=1,
        neighborhood_variant_slots=7,
        neighborhood_evaluations=6,
        neighborhood_rejected=0,
        primary_reaching=1,
        primary_family_size=1,
        primary_not_rejected=0,
        frozen_for_validation=1,
        shortlist_reaching=1,
        frozen_families=1,
        held_for_shortlist_cap=0,
        unique_evaluations_used=16,
        hypothesis_families=4,
        declared_variants_per_family=3,
    )


def _campaign_two() -> StageCounts:
    """The declared stage state of ``C6-CAMP-0002`` (the campaign that reaches nothing)."""
    return StageCounts(
        proposals=9,
        attempts_logged=9,
        duplicate_attempts=0,
        distinct_specifications=9,
        evaluations_attempted=9,
        evaluations_completed=9,
        evaluations_failed=0,
        failure_reasons=(),
        feasibility_reaching=9,
        feasibility_rejected=7,
        cost_reaching=2,
        cost_rejected=2,
        neighborhood_reaching=0,
        neighborhood_variant_slots=None,
        neighborhood_evaluations=0,
        neighborhood_rejected=None,
        primary_reaching=0,
        primary_family_size=0,
        primary_not_rejected=None,
        frozen_for_validation=0,
        shortlist_reaching=0,
        frozen_families=0,
        held_for_shortlist_cap=0,
        unique_evaluations_used=9,
        hypothesis_families=3,
        declared_variants_per_family=3,
        failures_reason="no_failure_in_this_campaign",
    )


def _record(counts: StageCounts, *, campaign_id: str, seed: int) -> Any:
    """Build one record through the real builder (the world block comes from the C5 manifest)."""
    from aiquant.campaigns.interfaces import ProposerRequest
    from aiquant.campaigns.proposer import ScriptedProposer

    proposals = ScriptedProposer().propose(
        ProposerRequest(
            campaign_id=campaign_id,
            world_id="W-ZE",
            seed=seed,
            max_hypotheses=20,
            max_variants_per_hypothesis=5,
        )
    )
    return campaign_record(
        campaign_id=campaign_id,
        world=zero_edge_world().manifest(),
        row=world_index("W-ZE"),
        design="zero_edge",
        seed=seed,
        proposals=proposals,
        counts=counts,
        spec_path="specs/search_spec.yaml",
        spec_status_required="FROZEN_v1",
        spec_sha256=frozen_fixture_spec().sha256,
        code_commit="0" * 40,
        proposer_policy_version="scripted-pd40-v1",
        proposer_seed=None,
        proposer_seed_reason="deterministic_scripted_proposer_no_rng",
        critic_version="scripted-critic-pd40-v1",
        feedback={
            "frequency": "once per campaign, after the campaign budget is exhausted",
            "content": ["discovery-only summaries"],
            "validation_feedback_to_proposer": "forbidden",
        },
        scale="fixture_scale",
    )


def test_the_worked_campaign_reproduces_every_fixture_value(c6: dict[str, Any]) -> None:
    """Fixture ``00`` ``C6-CAMP-0001``: stages, rates, promotion event and the budget block."""
    record = _record(_campaign_one(), campaign_id="C6-CAMP-0001", seed=200000)
    fixture = c6["00_campaign_record"]["campaigns"][0]
    stages = {stage["name"]: stage for stage in record["stages"]}
    fixture_stages = {stage["name"]: stage for stage in fixture["stages"]}
    assert stages["admission"]["reaching"] == fixture_stages["admission"]["reaching"] == 12
    assert stages["dedup"]["attempts_logged"] == fixture_stages["dedup"]["attempts_logged"]
    assert stages["dedup"]["duplicate_attempts"] == fixture_stages["dedup"]["duplicate_attempts"]
    assert (
        stages["dedup"]["distinct_specifications"]
        == fixture_stages["dedup"]["distinct_specifications"]
    )
    evaluation = stages["evaluation"]
    assert evaluation["evaluations_attempted"] == 10
    assert evaluation["evaluations_completed"] == 9
    assert evaluation["evaluations_failed"] == 1
    assert evaluation["failure_reason"] == "results_unreadable"
    for name in ("feasibility_screen", "cost_screen", "primary_test"):
        for field in ("reaching", "rejected", "passed"):
            if field in fixture_stages[name]:
                assert stages[name][field] == fixture_stages[name][field], (name, field)
    assert stages["neighborhood_study"]["neighborhood_variant_slots"] == 7
    assert stages["neighborhood_study"]["neighborhood_evaluations"] == 6
    assert stages["freeze_rule"]["frozen_for_validation"] == 1
    assert stages["shortlist_cap"]["frozen_families"] == 1
    assert stages["shortlist_cap"]["held_for_shortlist_cap"] == 0
    assert record["promotion"]["R_b"] == 1
    assert record["promotion"]["I_b"] == 1
    assert (
        record["promotion"]["final_decision_reason"]
        == fixture["promotion"]["final_decision_reason"]
    )
    rates = [
        (row["gate"], row["reached"], row["passed"], row["rate"])
        for row in record["candidate_level_pass_rates"]
    ]
    fixture_rates = [
        (row["gate"], row["reached"], row["passed"], row["rate"])
        for row in fixture["candidate_level_pass_rates"]["rows"]
    ]
    assert rates == fixture_rates
    assert record["hypothesis_families"]["count"] == fixture["hypothesis_families"]["count"]
    assert record["reached_primary_test"] is True
    assert record["budget"]["unique_evaluations_used"] == 16


def test_the_campaign_that_reaches_nothing_publishes_nulls_never_zeros(c6: dict[str, Any]) -> None:
    """Fixture ``00`` ``C6-CAMP-0002``: ``0`` where a count exists, ``null`` + reason where not."""
    record = _record(_campaign_two(), campaign_id="C6-CAMP-0002", seed=202000)
    fixture = c6["00_campaign_record"]["campaigns"][1]
    stages = {stage["name"]: stage for stage in record["stages"]}
    fixture_stages = {stage["name"]: stage for stage in fixture["stages"]}
    assert stages["neighborhood_study"]["neighborhood_variant_slots"] is None
    assert stages["neighborhood_study"]["neighborhood_evaluations"] == 0
    assert stages["neighborhood_study"]["rejected"] is None
    assert stages["primary_test"]["family_size_m"] == 0
    assert record["promotion"]["R_b"] == 0
    assert record["promotion"]["I_b"] == 0
    assert record["reached_primary_test"] is False
    rates = {row["gate"]: row for row in record["candidate_level_pass_rates"]}
    fixture_rates = {row["gate"]: row for row in fixture["candidate_level_pass_rates"]["rows"]}
    assert rates["cost_screen"]["rate"] == fixture_rates["cost_screen"]["rate"] == "0/2"
    assert rates["neighborhood_study"]["rate"] is None
    assert rates["neighborhood_study"]["null_reason"] == "no_candidate_reached_the_stage"
    assert rates["overall_promotion"]["rate"] == fixture_rates["overall_promotion"]["rate"] == "0/9"
    assert fixture_stages["primary_test"]["null_reasons"]["candidate_p"] == (
        "no_candidate_reached_the_stage"
    )
    assert rate_or_null(0, 0) == (None, "no_candidate_reached_the_stage")


def test_the_aggregate_and_the_margin_arithmetic(c6: dict[str, Any]) -> None:
    """The aggregate of the two campaigns, and the Holm margin whose sign flips with ``m``."""
    aggregate = campaign_aggregate(
        [
            _record(_campaign_one(), campaign_id="C6-CAMP-0001", seed=200000),
            _record(_campaign_two(), campaign_id="C6-CAMP-0002", seed=202000),
        ]
    )
    fixture = c6["00_campaign_record"]["campaign_aggregate"]["values"]
    assert aggregate["campaigns"] == fixture["campaigns"] == 2
    assert (
        aggregate["campaigns_reaching_primary_test"]
        == fixture["campaigns_reaching_primary_test"]
        == 1
    )
    assert aggregate["promotions_R"] == fixture["promotions_R"] == 1
    assert aggregate["campaign_error_events_I"] == fixture["campaign_error_events_I"] == 1
    assert aggregate["mean_I"] == fixture["mean_I"] == "1/2"
    margin = c6["00_campaign_record"]["campaigns"][0]["margin_arithmetic"]["values"]
    one = holm_correction({"candidate": Fraction(1, 25)}, alpha=Fraction(1, 20))
    assert one[0].threshold == Fraction(margin["threshold"].replace(" ", ""))
    assert one[0].adjusted == Fraction(1, 25)
    assert one[0].decision == "rejected"
    dominated = Fraction(margin["p"].replace(" ", ""))
    two = holm_correction({"a": dominated, "b": dominated}, alpha=Fraction(1, 20))
    assert two[0].threshold == Fraction(margin["threshold_if_m_were_2"].replace(" ", ""))
    assert all(outcome.decision == "not_rejected" for outcome in two)
    assert margin["promoted_if_m_were_2"] is False
    assert Fraction(margin["margin"].replace(" ", "")) == Fraction(1, 100)


def test_the_complete_null_fdr_is_the_average_not_the_pooled_ratio(c6: dict[str, Any]) -> None:
    """[G p.25]: the estimator averages the per-campaign FDP; the pooled ratio is different."""
    fixture = c6["00_campaign_record"]["fdp_fdr"]["complete_null_case"]["values"]
    block = complete_null_fdp([1, 0])
    assert block["per_campaign_fdp"] == [fixture["fdp_C6-CAMP-0001"], fixture["fdp_C6-CAMP-0002"]]
    assert block["fdr_average_of_fdp"] == fixture["fdr_average_of_fdp"] == "1/2"
    assert block["pooled_V_over_max_R_1"] == fixture["pooled_V_over_max_R_1"] == "1/1"
    assert block["fdr_average_of_fdp"] != block["pooled_V_over_max_R_1"]


def test_the_mixed_truth_fdr_uses_a_declared_truth_vector(c6: dict[str, Any]) -> None:
    """Reading C6-R2: the mixed-world FDP needs a per-candidate truth label, declared here."""
    fixture = c6["00_campaign_record"]["fdp_fdr"]["mixed_truth_example"]
    campaigns = fixture["campaigns"]
    block = mixed_truth_fdp(campaigns)
    assert block["fdr_average_of_fdp"] == fixture["values"]["fdr_average_of_fdp"] == "1/3"
    assert block["pooled_V_over_max_R_1"] == fixture["values"]["pooled_V_over_max_R_1"] == "1/4"
    assert block["recovered_true_promotions"] == fixture["values"]["recovered_true_promotions"] == 3
    eligible = fixture["values"]["eligible_planted_signals"]
    assert Fraction(block["recovered_true_promotions"], eligible) == Fraction(1, 2)
    assert fixture["truth_vector_is_a_fixture_input"] is True


def test_the_runtime_cost_fields_are_measured_only(c6: dict[str, Any]) -> None:
    """[G p.32]: every measured field is ``None`` with a reason while no campaign run exists."""
    from aiquant.campaigns.runtime import measurement_field_rows

    fixture = c6["04_runtime_and_cost"]["fields_to_publish"]["rows"]
    rows = {row["field"]: row for row in measurement_field_rows()}
    for expected in fixture:
        assert expected["value"] is None
        assert rows[expected["field"]]["value"] is None
        assert rows[expected["field"]]["reason"] == expected["reason"]
    assert rows["model_cost_per_campaign"]["reason"] == "no_llm_in_0c"
    assert rows["failed_job_rate"]["denominator"].startswith(
        "failed evaluations / attempted evaluations"
    )


def test_the_extrapolation_covers_the_whole_committed_exercise(c6: dict[str, Any]) -> None:
    """[G p.33] + plan section 9: 1,480 units, 23,680 evaluations and the 14.8x literal gap."""
    fixture = c6["04_runtime_and_cost"]
    slice_fixture = fixture["extrapolation_discipline"]["declared_slice_measurement"]["values"]
    measurement = SliceMeasurement(
        campaigns_measured=slice_fixture["campaigns_measured"],
        evaluations_in_the_campaign=slice_fixture["evaluations_in_the_campaign"],
        wall_clock_seconds=Decimal(slice_fixture["wall_clock_seconds"]),
    )
    assert str(measurement.seconds_per_evaluation) == slice_fixture["seconds_per_evaluation"]
    spec = frozen_fixture_spec()
    sizing = runtime_sizing(spec, wze_cells=32, wpe_cells=30)
    result = extrapolate(sizing, measurement, unique_evaluations_max=1000)
    expected_total = fixture["extrapolation_discipline"]["extrapolation"]["steps"][-1]
    assert result.total.units == expected_total["units"] == 1480
    assert result.total.evaluations == expected_total["evaluations"] == 23680
    assert result.total.seconds == Decimal(expected_total["seconds"]) == Decimal(71040)
    assert result.total.hours == expected_total["hours"] == "19.7333333333"
    wrong = fixture["extrapolation_discipline"]["the_wrong_estimate"]["values"]
    assert result.literal_100_campaign_estimate.units == wrong["units"] == 100
    assert result.literal_100_campaign_estimate.evaluations == wrong["evaluations"] == 1600
    assert result.literal_100_campaign_estimate.hours == wrong["hours"] == "1.3333333333"
    assert result.understatement_factor == wrong["understatement_factor"] == "14.8"
    ceiling = fixture["extrapolation_discipline"]["ceiling_case"]["values"]
    assert result.ceiling_evaluations == int(ceiling["evaluations"]) == 400_000
    assert result.ceiling_hours == ceiling["hours"] == "333.3333333333"
    assert len(result.rules) == len(fixture["extrapolation_discipline"]["rules"]) == 5
    # the published note, pinned exactly: the number it travels with is labelled as the [G p.33]
    # DECLARED estimate, the measured wall is pointed at out of the record, and the exclusion of a
    # measured duration is stated (the pre-fix note ended at the `no_llm_in_0c` clause and read as
    # if `runtime_hours` were a measurement)
    assert result.cost_note() == (
        "the total covers the 400 certification campaigns + the 80 calibration campaigns + the "
        "1000 planted power runs; compute only, because the model cost is null with reason "
        "no_llm_in_0c; runtime_hours is the [G p.33] Days-9-10 declared estimate extrapolated to "
        "the certified counts, not a measured wall; the measured wall of the certification runs "
        "is published in docs/verification_log.md (2026-10-15 row: the phases ran in 4 m 36 s per "
        "full pass), and a measured duration is deliberately excluded from this byte-reproducible "
        "record"
    )
    # the note cites a published row: the number it names is READ from the log, never invented
    row = next(
        line
        for line in (REPO / "docs" / "verification_log.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("| 2026-10-15 | **THE 0C CERTIFICATION**")
    )
    assert "4 m 36 s" in row


def test_the_g32_sizing_reference_is_reproduced_from_its_own_inputs(c6: dict[str, Any]) -> None:
    """[G p.32]'s own 337 MB figure, checked arithmetically (a reference, not a measurement)."""
    from aiquant.campaigns.runtime import worst_case_memory_bytes

    reference = c6["04_runtime_and_cost"]["g32_memory_reference"]["values"]
    total = worst_case_memory_bytes(
        int(reference["instrument_bars"]), int(reference["dense_float64_fields"])
    )
    assert total == int(reference["bytes_total"])
    assert round(total / 1_000_000, 2) == float(reference["megabytes_decimal"]) == 336.64
    assert round(total / 1_000_000) == 337


def test_the_calibration_block_is_never_counted() -> None:
    """PD39: ``calibration_seeds_never_counted`` - the record block says so, and the phase does."""
    spec = frozen_fixture_spec()
    assert spec.value("seeds.calibration_seeds_never_counted") is True
    assert CALIBRATION == "calibration"
