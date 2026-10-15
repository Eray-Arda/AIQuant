"""C6 acceptance: the seed manifest, the computed bound and the C6-A1 calibration margin.

Every expected value is read from ``tests/fixtures/hand/c6/01_seeds_calibration_power.yaml`` and
``02_bound_per_design.yaml`` (the checked artefacts; the independent ``verify_oracle.py`` re-derives
them) and reproduced by the real code path: the block arithmetic, the disjointness identity, the
canonical manifest digest, the reuse invalidation, the seven (k, n) bounds, the passing band and the
per-design-vs-pooled decision (2/100 fails while the pooled 2/400 passes).
"""

from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest
from support import draft_spec, frozen_fixture_spec

from aiquant.campaigns.bound import design_bound, pooled_row, render_bound
from aiquant.campaigns.calibration import calibration_margin
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.seeds import (
    CALIBRATION,
    CERTIFICATION,
    FROZEN_MANIFEST_PATHS,
    ManifestShape,
    SeedBlock,
    SeedManifest,
    draw_manifest,
    from_mapping,
    frozen_manifest_identity,
    require_manifest_identity,
    unused_seed_probe,
)
from aiquant.search.stats.bounds import campaign_error_bound
from aiquant.search.stats.spec import C4Parameters


def _parameters() -> C4Parameters:
    return C4Parameters.from_search_spec(frozen_fixture_spec())


# ---------------------------------------------------------------------------- the block shape
def test_the_fixture_blocks_reproduce_and_are_disjoint(c6: dict[str, Any]) -> None:
    """PD39's block shape: first/count/step/last, the disjointness identity and the union size."""
    shape = c6["01_seeds_calibration_power"]["seed_blocks_full_shape"]
    values = shape["values"]
    assert values["calibration_campaigns_per_design"] == 20
    assert values["certification_campaigns_per_design"] == 100
    assert values["calibration_seeds_total"] == 80
    assert values["certification_seeds_total"] == 400
    assert values["campaigns_total"] == 480
    blocks = [
        SeedBlock(
            block=row["block"],
            design=row["design"],
            first=row["first"],
            count=row["count"],
            step=row["step"],
        )
        for row in shape["blocks"]
    ]
    for block, row in zip(blocks, shape["blocks"], strict=True):
        assert block.last == row["last"], row
        assert block.seeds[0] == row["first"]
        assert block.seeds[-1] == row["last"]
        assert len(block.seeds) == row["count"]
    manifest = SeedManifest(
        manifest_id="SEED-C6-0001",
        frozen_at="2026-10-12T00:00:00Z",
        blocks={
            CALIBRATION: {
                block.design: block.seeds for block in blocks if block.block == CALIBRATION
            },
            CERTIFICATION: {
                block.design: block.seeds for block in blocks if block.block == CERTIFICATION
            },
        },
        campaigns_per_design=100,
        calibration_campaigns_per_design=20,
        designs=("zero_edge", "broken_link", "cross_sectional", "funding"),
    )
    disjointness = manifest.disjointness()
    expected = shape["disjointness"]["values"]
    assert disjointness == (
        expected["calibration_min"],
        expected["calibration_max"],
        expected["certification_min"],
        expected["certification_max"],
        expected["union_size"],
    )
    assert unused_seed_probe(manifest, 200000, expects=CERTIFICATION) == "certification/zero_edge"
    assert unused_seed_probe(manifest, 103019, expects=CALIBRATION) == "calibration/funding"


def test_the_toy_manifest_reproduces_the_canonical_digest(c6: dict[str, Any]) -> None:
    """The canonical-JSON procedure: the fixture's toy manifest rebuilds to its pinned digest."""
    toy = c6["01_seeds_calibration_power"]["small_hand_built_manifest"]
    manifest = from_mapping(toy["manifest"])
    assert manifest.canonical_json() == toy["values"]["canonical_json"]
    assert len(manifest.canonical_json().encode("utf-8")) == toy["values"]["canonical_bytes"]
    assert manifest.sha256() == toy["values"]["manifest_sha256"]


def test_a_reused_seed_invalidates_the_certification(c6: dict[str, Any]) -> None:
    """PD39: a seed shared across the blocks invalidates the certification."""
    mutation = c6["01_seeds_calibration_power"]["reused_seed_invalidation"]
    values = mutation["values"]
    manifest = SeedManifest(
        manifest_id="SEED-C6-MUT",
        frozen_at="2026-10-12T00:00:00Z",
        blocks={
            CALIBRATION: {"funding": tuple(range(103000, 103020))},
            CERTIFICATION: {
                "funding": (*tuple(range(203000, 203100 - 1)), 103007),
            },
        },
        campaigns_per_design=values["mutated_certification_count"],
        calibration_campaigns_per_design=20,
        designs=("funding",),
    )
    assert len(manifest.seeds(CERTIFICATION, "funding")) == values["mutated_certification_count"]
    with pytest.raises(CampaignError) as excinfo:
        manifest.disjointness()
    assert excinfo.value.code == CampaignRefusal.SEED_REUSED_ACROSS_BLOCKS
    assert values["detection"] == "refused"
    assert values["scope"].startswith("the whole certification")


def test_the_draw_procedure_is_read_from_the_spec_and_refused_when_absent() -> None:
    """C6-A3: the procedure is a FROZEN_v1 spec leaf; a spec without one is refused."""
    draft = draft_spec()
    with pytest.raises(CampaignError) as excinfo:
        draw_manifest(
            draft,
            ManifestShape(
                designs=("zero_edge", "broken_link"),
                certification_campaigns_per_design=100,
                calibration_campaigns_per_design=20,
            ),
            frozen_at="2026-10-12T00:00:00Z",
            manifest_id="SEED-C6-X",
        )
    assert excinfo.value.code == CampaignRefusal.DRAW_PROCEDURE_MISSING
    drawn = draw_manifest(
        frozen_fixture_spec(),
        ManifestShape(
            designs=("zero_edge", "broken_link", "cross_sectional", "funding", "planted_edge"),
            certification_campaigns_per_design=100,
            calibration_campaigns_per_design=20,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id="SEED-C6-FIXTURE-0001",
    )
    assert drawn.disjointness()[4] == 5 * (20 + 100)
    assert "disjoint" in drawn.construction


def test_the_frozen_manifest_identity_is_read_from_the_spec_and_enforced() -> None:
    """Plan C6/PD39: the spec pins the manifest's id, freeze instant and canonical digest.

    Absence is a refusal (``MANIFEST_NOT_FROZEN``; C0b fills the leaves at ``FROZEN_v1``), a drawn
    manifest that differs in any of the three is a refusal (``SEED_MANIFEST_MISMATCH``), and the
    matching case returns the manifest unchanged.
    """
    from support import frozen_fixture_spec, pinned_manifest_identity

    spec = frozen_fixture_spec()
    identity = frozen_manifest_identity(spec)
    pin = pinned_manifest_identity(spec)
    assert identity.manifest_id == pin["manifest_id"]
    assert identity.frozen_at == pin["frozen_at"]
    assert identity.sha256 == pin["sha256"]
    shape = ManifestShape(
        designs=("zero_edge", "broken_link", "cross_sectional", "funding", "planted_edge"),
        certification_campaigns_per_design=100,
        calibration_campaigns_per_design=20,
    )
    drawn = draw_manifest(
        spec, shape, frozen_at=identity.frozen_at, manifest_id=identity.manifest_id
    )
    assert drawn.sha256() == identity.sha256
    assert require_manifest_identity(drawn, identity) is drawn
    other = draw_manifest(
        spec, shape, frozen_at="2026-10-13T00:00:00Z", manifest_id=identity.manifest_id
    )
    with pytest.raises(CampaignError) as excinfo:
        require_manifest_identity(other, identity)
    assert excinfo.value.code == CampaignRefusal.SEED_MANIFEST_MISMATCH
    assert "frozen_at" in str(excinfo.value)


def test_an_unpinned_spec_refuses_the_manifest_identity() -> None:
    """C6-A3's pattern: a spec without C0b's pinned leaves refuses (never a CLI default)."""
    unpinned = frozen_fixture_spec(pin_manifest=False)
    # the leaves are absent from the tree, not present with a defaulted value
    for _field, dotted in FROZEN_MANIFEST_PATHS:
        node: Any = unpinned.tree
        for part in dotted.split(".")[:-1]:
            node = node[part]
        assert dotted.split(".")[-1] not in node, dotted
    with pytest.raises(CampaignError) as excinfo:
        frozen_manifest_identity(unpinned)
    assert excinfo.value.code == CampaignRefusal.MANIFEST_NOT_FROZEN
    assert "certification_manifest" in str(excinfo.value)
    # and the recorded pre-flip DRAFT spec refuses the same way
    with pytest.raises(CampaignError) as excinfo:
        frozen_manifest_identity(draft_spec())
    assert excinfo.value.code == CampaignRefusal.MANIFEST_NOT_FROZEN


# --------------------------------------------------------------------------------- the bound
def test_the_reference_rows_reproduce_the_fixture_values(c6: dict[str, Any]) -> None:
    """The c4 rows and every extended row, to the fixture strings (2.9513/4.6560/6.1619)."""
    parameters = _parameters()
    rows: list[dict[str, Any]] = []
    rows.extend(
        {
            "k": row["k"],
            "n": row["n"],
            "bound": row["bound"],
            "percent": row["percent"],
        }
        for row in c6["02_bound_per_design"]["per_design_reference_rows"]["rows"]
    )
    rows.extend(
        {
            "k": row["k"],
            "n": row["n"],
            "bound": row["bound"],
            "percent": row["percent"],
        }
        for row in c6["02_bound_per_design"]["extended_rows"]["rows"]
    )
    for row in rows:
        computed = campaign_error_bound(row["k"], row["n"], parameters=parameters)
        assert render_bound(computed.bound) == row["bound"], row
        assert Decimal(computed.percent_text) == Decimal(row["percent"]), row
    assert render_bound(campaign_error_bound(0, 100, parameters=parameters).bound) == (
        "0.0295130496070399"
    )
    assert render_bound(campaign_error_bound(1, 100, parameters=parameters).bound) == (
        "0.0465598114535389"
    )
    assert render_bound(campaign_error_bound(2, 100, parameters=parameters).bound) == (
        "0.0616192003960407"
    )


def test_the_passing_band_and_the_pooled_direction(c6: dict[str, Any]) -> None:
    """The band read off the rule: k <= 1 passes in 100; the pooled bound is smaller (more data)."""
    parameters = _parameters()
    band = c6["02_bound_per_design"]["passing_counts_in_100"]["values"]
    assert design_bound("zero_edge", band["largest_passing_k"], 100, parameters=parameters).passes
    assert not design_bound("zero_edge", band["first_failing_k"], 100, parameters=parameters).passes
    assert band["passing_set"] == "{0, 1}"
    assert Decimal(str(pooled_row(0, 400, parameters=parameters)["bound_upper_95"])) < Decimal(
        design_bound("zero_edge", 0, 100, parameters=parameters).bound_upper_95
    )
    margin_0 = (
        Decimal("0.05")
        - Decimal(design_bound("zero_edge", 0, 100, parameters=parameters).bound_upper_95)
    ) * 100
    margin_1 = (
        Decimal("0.05")
        - Decimal(design_bound("zero_edge", 1, 100, parameters=parameters).bound_upper_95)
    ) * 100
    assert str(margin_0.quantize(Decimal("0.0001"))) == band["margin_at_k_0_pp"]
    assert str(margin_1.quantize(Decimal("0.0001"))) == band["margin_at_k_1_pp"]


def test_the_per_design_decision_survives_a_pooled_pass(c6: dict[str, Any]) -> None:
    """PD38: 2 failures in 100 fails while the pooled 2 in 400 passes."""
    from aiquant.campaigns.bound import decide_per_design

    parameters = _parameters()
    example = c6["02_bound_per_design"]["per_design_vs_pooled_worked_example"]["two_design_case"]
    decision = decide_per_design(
        {row["design"]: row["failures"] for row in example["designs"]}, 100, parameters=parameters
    )
    pooled = example["pooled"]
    assert decision.pooled["failures"] == pooled["failures"]
    assert decision.pooled["campaigns"] == pooled["campaigns"]
    assert decision.pooled["bound_upper_95"] == pooled["bound"]
    assert decision.passes is False
    assert decision.failing_designs == ("zero_edge",)
    assert example["per_design_decision"].startswith("FAIL")
    assert decision.decided_per_design is True
    assert decision.pooled_reported_for_information_only is True
    # the four-design analogue of the plan's own sentence
    analogue = c6["02_bound_per_design"]["per_design_vs_pooled_worked_example"][
        "four_design_analogue"
    ]
    four = decide_per_design(
        {row["design"]: row["failures"] for row in analogue["designs"]}, 100, parameters=parameters
    )
    assert four.pooled["bound_upper_95"] == analogue["pooled"]["bound"]
    assert four.passes is False
    assert "zero_edge" in four.failing_designs


def test_the_on_failure_path_is_stated_and_not_automatic(c6: dict[str, Any]) -> None:
    """[G p.25]: an observed failure is neither an automatic pass nor an automatic fail."""
    from aiquant.campaigns.bound import on_failure_path

    path = on_failure_path(("zero_edge",))
    fixture = c6["02_bound_per_design"]["on_failure_path"]
    assert path["triggered"] is True
    assert len(path["steps"]) == len(fixture["steps"])
    assert path["not_automatic"].startswith("an observed failure is neither an automatic pass")
    assert on_failure_path(())["triggered"] is False


# ------------------------------------------------------------------ the C6-A1 calibration margin
def test_the_calibration_margin_is_the_declared_size_headroom(c6: dict[str, Any]) -> None:
    """C6-A1: the acceptance is zero promotions; the margin is the n=100 headroom, recorded."""
    parameters = _parameters()
    margin = calibration_margin(
        designs=("zero_edge", "broken_link", "cross_sectional", "funding"),
        calibration_campaigns_per_design=20,
        promotions_observed=0,
        declared_size=100,
        parameters=parameters,
        pooled_calibration_size=80,
    )
    fixture = c6["01_seeds_calibration_power"]["pd49_calibration_margin"]
    expected = fixture["margin_arithmetic"]["values"]
    assert margin.zero_promotions is True
    assert margin.mean_i_b == Fraction(0)
    assert margin.declared_certification_size == 100
    assert margin.margin_bound_upper_95 == expected["bound_at_0_of_100"]
    assert margin.margin == "0.0204869503929601"
    assert margin.margin_pp == expected["margin_at_0_of_100_pp"]
    assert margin.margin_meets_the_ceiling is True
    assert margin.passes is True
    sizes = dict(margin.informational_sizes)
    rows = {
        int(row["row"].split("in ")[1].split(" ")[0]): row["bound"]
        for row in fixture["bound_candidates"]["rows"]
        if row["row"].startswith("0 failures in")
    }
    assert sizes[20] == rows[20] == "0.1391083406682652"
    assert sizes[80] == rows[80] == "0.0367541977799823"
    assert sizes[100] == rows[100] == "0.0295130496070399"
    assert expected["calibration_block_bound_exceeds_the_ceiling"] is True
    assert Decimal(sizes[20]) > Decimal("0.05")


def test_a_calibration_promotion_fails_the_process_integrity_check() -> None:
    """PD49: zero promotions on calibration seeds; one promotion breaks the acceptance."""
    parameters = _parameters()
    margin = calibration_margin(
        designs=("zero_edge", "broken_link", "cross_sectional", "funding"),
        calibration_campaigns_per_design=20,
        promotions_observed=1,
        declared_size=100,
        parameters=parameters,
    )
    assert margin.zero_promotions is False
    assert margin.passes is False
    assert margin.mean_i_b == Fraction(1, 80)
