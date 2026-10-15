"""P2 acceptance (E-P2-1 ruled): the real world's declared row and the exclusions around it.

``specs/p2_design.md`` §13.1's acceptance is a distinction, so these tests pin both directions:

* the real discovery panel (``W-RD`` / ``real_panel`` / ``real_discovery``) is **declared and
  runnable** — the campaign start's binding accepts it and a campaign runs and records under it;
* the scenario and the [G p.25] bound keep their refusals — the friction world still cannot start a
  campaign, and the bound machinery (``require_campaign_error_set``,
  ``campaigns.bound.require_principal_design_set`` / ``decide_per_design``, the certification's
  ``principal_design_set``) never sees the real row.

Nothing here reads ``data/``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aiquant.campaigns.bound import decide_per_design, require_principal_design_set
from aiquant.campaigns.budget import InMemoryBudget
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.phases import drawn_site, require_principal_design
from aiquant.campaigns.proposer import ScriptedProposer
from aiquant.campaigns.runner import CampaignSettings, require_campaign_design, run_campaign
from aiquant.nulls.manifest import (
    DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET,
    PRINCIPAL_DESIGN_IDS,
    WORLD_IDS,
    CampaignErrorSetError,
    DesignRole,
    WorldIndexRow,
    WorldManifest,
    design_index,
    make_manifest,
    principal_design_set,
    require_campaign_error_set,
    world_index,
)
from aiquant.nulls.worlds.friction import friction_world
from aiquant.search.dsl import load_limits
from aiquant.search.spec import SearchSpec
from aiquant.search.stats.spec import load_c4_parameters

FrozenSpec = tuple[SearchSpec, Path]
SEED = 20261016
CODE_COMMIT = "0" * 39 + "a"


def _real_manifest(*, tables_hash: str = "0" * 64) -> WorldManifest:
    """The real panel's manifest, built from its declared index row (no tables read)."""
    return make_manifest(
        "W-RD",
        tables_hash=tables_hash,
        generator_parameters={"world_kind": "real_panel"},
        moment_vector={"instrument_count_fitted": "209"},
    )


# ------------------------------------------------------------------- the row is declared (ruled)
def test_the_real_world_row_is_declared_with_the_rulings_shape() -> None:
    """W-RD / real_panel / real_discovery: runnable, non-counting, undrawn, no world holdout."""
    row = world_index("W-RD")
    assert row.world_id == "W-RD"
    assert row.guide_name == "real_panel"
    assert row.design_role is DesignRole.REAL_DISCOVERY
    assert row.counts_toward_campaign_error is False
    assert row.base_tape == "pb2_pb5_pb1_locked_region"
    assert row.seed is None
    assert row.seed_null_reason == "the_real_panel_is_not_drawn"
    assert row.holdout_days is None
    assert row.holdout_null_reason == (
        "the_real_holdout_is_the_C1_sealed_region_never_a_world_holdout"
    )
    # the canonical name, the world id and the guide name resolve to the same row
    assert design_index("real_panel") is row
    assert design_index("W-RD") is row
    assert world_index("W-RD") is row
    assert "W-RD" in WORLD_IDS
    # the four PD38 principal designs are untouched by the addition
    assert PRINCIPAL_DESIGN_IDS == ("W-ZE", "W-BL", "W-XS", "W-FN")
    assert [r.world_id for r in principal_design_set()] == list(PRINCIPAL_DESIGN_IDS)
    # and the manifest built from the row carries the row's own declarations
    manifest = _real_manifest()
    assert manifest.world_id == "W-RD"
    assert manifest.design_role is DesignRole.REAL_DISCOVERY
    assert manifest.counts_toward_campaign_error is False
    assert manifest.seed is None
    assert manifest.seed_null_reason == "the_real_panel_is_not_drawn"
    assert manifest.holdout_days is None
    assert manifest.holdout_null_reason is not None


def test_the_real_world_row_runs_the_binding_path(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """The campaign start accepts the real row, and a campaign runs and records under it."""
    spec, spec_path = frozen_short_span
    manifest = _real_manifest()
    row = require_campaign_design("real_panel", manifest)
    assert row is world_index("W-RD")
    settings = CampaignSettings.from_spec(
        spec,
        spec_path=str(spec_path),
        code_commit=CODE_COMMIT,
        limits=load_limits(spec_path),
        parameters=load_c4_parameters(spec_path),
        scale="fixture",
    )
    site = drawn_site("zero_edge", seed=SEED, out_dir=tmp_path / "site", root_name="campaign-world")
    site.write()
    world = site.world()
    manifest = make_manifest(
        "W-RD",
        tables_hash=site.tables.world_hash(),
        generator_parameters={"world_kind": "fixture_scale_real_panel"},
        moment_vector={"instrument_count_fitted": "4"},
    )
    outcome = run_campaign(
        settings=settings,
        campaign_id="P2-TEST-REAL-ROW",
        seed=SEED,
        expected_block="calibration",
        design="real_panel",
        world=world,
        manifest=manifest,
        world_root=site.root,
        decisions=site.decisions,
        return_days=site.return_days,
        proposer=ScriptedProposer(),
        budget=InMemoryBudget(ceiling=settings.unique_evaluations_max),
    )
    record = outcome.record
    assert record["world"] == "W-RD"
    assert record["design"] == "real_panel"
    assert record["design_role"] == "real_discovery"
    assert record["generator_parameters"]["tables_hash"] == manifest.tables_hash
    assert outcome.execution.counts.proposals == 12
    assert outcome.execution.counts.unique_evaluations_used >= 1
    assert record["baseline"]["declared"] is None  # the fixture-scale in-world path, unchanged


def test_a_synthetic_world_id_still_binds_to_its_own_design() -> None:
    """The added row does not loosen the existing bindings: each world keeps its own design."""
    zero_edge = require_campaign_design("zero_edge", zero_edge_manifest())
    assert zero_edge.world_id == "W-ZE"
    with pytest.raises(CampaignError) as mismatched:
        require_campaign_design("real_panel", zero_edge_manifest())
    assert mismatched.value.code is CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET
    with pytest.raises(CampaignError) as undeclared:
        require_campaign_design("not_a_design", _real_manifest())
    assert undeclared.value.code is CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET


def zero_edge_manifest() -> WorldManifest:
    """A W-ZE manifest built from its declared row (no world is generated)."""
    return make_manifest(
        "W-ZE",
        tables_hash="1" * 64,
        generator_parameters={"seed": "20261012"},
        moment_vector={"instrument_count_fitted": "8"},
    )


# ------------------------------------------------- the scenario refusal is unchanged (fixture)
def test_the_friction_world_still_refuses_at_the_campaign_start() -> None:
    """[G p.24]: the economic-friction stress world never starts a campaign, under any spelling."""
    manifest = friction_world().manifest()
    for spelling in ("economic_friction", "W-FR", "economic_friction_stress_world"):
        with pytest.raises(CampaignError) as refusal:
            require_campaign_design(spelling, manifest)
        assert refusal.value.code is CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET
        assert "scenario" in str(refusal.value)
    with pytest.raises(CampaignError) as wrong_world:
        require_campaign_design("real_panel", manifest)
    assert wrong_world.value.code is CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET
    assert "W-FR" in str(wrong_world.value)


def test_the_principal_design_reader_refuses_the_real_row() -> None:
    """The calibration/certification entry refuses a non-principal design (the bound's own list)."""
    with pytest.raises(CampaignError) as refusal:
        require_principal_design("real_panel")
    assert refusal.value.code is CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET
    assert "W-RD" in str(refusal.value)
    for design in ("zero_edge", "broken_link", "cross_sectional", "funding"):
        assert require_principal_design(design) == design


# ------------------------------------------- the [G p.25] bound never sees the real row
def test_the_campaign_error_bound_never_sees_the_real_row(frozen_short_span: FrozenSpec) -> None:
    """The bound reader refuses W-RD: the real panel is not a certification design."""
    assert world_index("W-RD").counts_toward_campaign_error is False
    with pytest.raises(CampaignErrorSetError) as refusal:
        require_campaign_error_set((world_index("W-RD"),))
    assert DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET in str(refusal.value)
    assert "W-RD" in str(refusal.value)
    with pytest.raises(CampaignErrorSetError):
        require_campaign_error_set((*principal_design_set(), world_index("W-RD")))
    with pytest.raises(CampaignErrorSetError):
        require_principal_design_set({"real_panel": 0, "zero_edge": 0})
    _spec, spec_path = frozen_short_span
    parameters = load_c4_parameters(spec_path)
    with pytest.raises(CampaignErrorSetError) as decision:
        decide_per_design({"real_panel": 0}, 100, parameters=parameters)
    assert "W-RD" in str(decision.value)
    # the positive control: the four principal designs still decide, and the friction row does not
    decided = decide_per_design(dict.fromkeys(PRINCIPAL_DESIGN_IDS, 0), 100, parameters=parameters)
    assert [row.design for row in decided.designs] == list(PRINCIPAL_DESIGN_IDS)
    assert decided.passes is True
    with pytest.raises(CampaignErrorSetError):
        decide_per_design({"economic_friction": 0}, 100, parameters=parameters)


def test_the_real_row_is_not_a_cv_or_power_world() -> None:
    """The role is its own: not a null design, not a suite, not a power curve, not a scenario.

    The other eight rows keep the fixture's twelve-cell contract (a role from the fixture's four),
    so the real row is the only ``real_discovery`` and the only runnable non-counting world.
    """
    row = world_index("W-RD")
    assert row.design_role is DesignRole.REAL_DISCOVERY
    assert [r.world_id for r in _index_rows() if r.design_role is DesignRole.REAL_DISCOVERY] == [
        "W-RD"
    ]
    for other in ("W-ACC", "W-ZE", "W-BL", "W-XS", "W-PE", "W-LK", "W-FN", "W-FR"):
        assert world_index(other).design_role is not DesignRole.REAL_DISCOVERY
    # among the non-counting rows, W-RD is the only one a campaign may start (the runner refuses
    # only the scenario role, so the accounting/leakage/power rows are bounded by the bound reader)
    runnable_non_counting = [
        r.world_id
        for r in _index_rows()
        if not r.counts_toward_campaign_error and r.design_role is not DesignRole.SCENARIO_ONLY
    ]
    assert runnable_non_counting == ["W-ACC", "W-PE", "W-LK", "W-RD"]


def _index_rows() -> tuple[WorldIndexRow, ...]:
    """Every declared index row, in the index's own order (the real row last)."""
    return tuple(world_index(world_id) for world_id in WORLD_IDS)
