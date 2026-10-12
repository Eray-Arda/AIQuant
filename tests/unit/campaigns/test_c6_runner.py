"""C6 acceptance: the runner's refusals, the one-code-path contract, the budget ceiling and a
whole campaign over a fixture world.

The AST test proves the plan's own acceptance bullet ("the runner's import graph and the phase-1
pipeline are proven identical except for the proposer"): the pipeline takes the proposals as an
argument and imports neither the scripted proposer nor the critic, while the runner is the module
that couples a proposer to it. The budget test drives evaluation 1,001 - here at a declared ceiling
of two - through **C1's own ledger** and asserts the refusal.
"""

from __future__ import annotations

import ast
import sys
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import frozen_fixture_spec, limits_for

from aiquant.campaigns import pipeline, proposer
from aiquant.campaigns.budget import RegistryBudget
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.phases import (
    CERTIFICATION_PHASE,
    PhaseConfig,
    planted_site,
    principal_sites,
    run_phase,
)
from aiquant.campaigns.runner import CampaignSettings, require_locked_partition, run_campaign
from aiquant.campaigns.seeds import (
    CERTIFICATION,
    ManifestShape,
    SeedManifest,
    draw_manifest,
)
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import record_campaign
from aiquant.search.spec import SearchSpec, parse_search_spec
from aiquant.search.stats.spec import C4Parameters

COMMIT = "0" * 40
SRC = Path(__file__).resolve().parents[3] / "src" / "aiquant" / "campaigns"


# ------------------------------------------------------------------ the one-code-path contract
def _imports(module_name: str) -> set[str]:
    """Every module a package module imports (AST, static: no import side effects)."""
    path = SRC / f"{module_name}.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_the_pipeline_import_graph_excludes_the_proposer_only() -> None:
    """The plan's acceptance: the pipeline is proposer-agnostic; only the runner couples one in."""
    pipeline_imports = _imports("pipeline")
    assert not [name for name in pipeline_imports if name.endswith(".proposer")]
    assert not [name for name in pipeline_imports if name.endswith(".critic")]
    assert "aiquant.campaigns.proposer" in _imports("phases")
    # the pipeline is reached through exactly one public entry and the runner couples the proposer
    # in by argument, not by import (so Phase 1's LLM proposer needs no pipeline change)
    assert "aiquant.campaigns.proposer" not in _imports("runner")
    for module in (
        "screen",
        "record",
        "bound",
        "seeds",
        "power",
        "calibration",
        "runtime",
        "baseline",
        "pipeline",
    ):
        assert not [name for name in _imports(module) if name.endswith((".proposer", ".critic"))], (
            module
        )
    # the runner is one propose (swappable) + one execute_campaign (the shared pipeline)
    runner_source = (SRC / "runner.py").read_text(encoding="utf-8")
    assert runner_source.count("execute_campaign(") == 1
    assert "proposer.propose(" in runner_source


def test_the_pipeline_offers_exactly_one_campaign_entry() -> None:
    """One entry point: a second implementation would be a second code path (plan §1 rule 5)."""
    tree = ast.parse((SRC / "pipeline.py").read_text(encoding="utf-8"))
    functions = [
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")
    ]
    assert functions == ["execute_campaign"]
    assert pipeline.execute_campaign.__doc__ is not None


# ------------------------------------------------------------------------------- the refusals
def test_a_draft_spec_is_refused_and_the_real_spec_is_still_a_draft() -> None:
    """The runner refuses a non-FROZEN spec (plan C6): today's real spec is DRAFT_v1."""
    from aiquant.search.spec import load_search_spec

    draft = load_search_spec()
    settings = CampaignSettings.from_spec(
        draft,
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(draft),
        parameters=C4Parameters.from_search_spec(draft),
    )
    with pytest.raises(CampaignError) as excinfo:
        settings.require_frozen()
    assert excinfo.value.code == CampaignRefusal.SPEC_NOT_FROZEN
    assert draft.value("metadata.status") == "DRAFT_v1"


def test_an_unlocked_partition_is_refused() -> None:
    """PD30/C0b: the three C0B-MEASURED leaves must carry values before a campaign runs."""
    from aiquant.search.spec import load_search_spec

    draft = load_search_spec()
    with pytest.raises(CampaignError) as excinfo:
        require_locked_partition(draft)
    assert excinfo.value.code == CampaignRefusal.PARTITION_NOT_LOCKED
    require_locked_partition(frozen_fixture_spec())


def test_a_seed_outside_the_frozen_block_is_refused(tmp_path: Path) -> None:
    """Plan C6: a campaign manifest must be seeded from the frozen seed block."""
    settings = _settings()
    manifest = _manifest()
    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=tmp_path
    )
    site.write()
    world = site.world()
    with pytest.raises(CampaignError) as excinfo:
        run_campaign(
            settings=settings,
            campaign_id="C6-CAMP-9001",
            seed=1,
            expected_block=CERTIFICATION,
            design="planted_edge",
            world=world,
            manifest=site.manifest,
            world_root=site.root,
            decisions=site.decisions,
            return_days=site.return_days,
            proposer=proposer.ScriptedProposer(),
            budget=_budget(),
            seed_manifest=manifest,
        )
    assert excinfo.value.code == CampaignRefusal.SEED_MANIFEST_MISMATCH


# --------------------------------------------------------------------------- the budget ceiling
def test_the_budget_ceiling_refuses_evaluation_at_the_ceiling(
    tmp_path: Path, registry: Registry
) -> None:
    """[G p.28]: the scheduler refuses beyond the ceiling - enforced by C1's ledger."""
    settings = _settings_with_ceiling(2)
    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=tmp_path
    )
    site.write()
    record_campaign(registry, campaign_id="C6-CAMP-1001", code_commit=COMMIT)
    ledger = RegistryBudget.open(registry, "C6-CAMP-1001", settings.spec)
    assert ledger.ceiling == 2
    with pytest.raises(CampaignError) as excinfo:
        run_campaign(
            settings=settings,
            campaign_id="C6-CAMP-1001",
            seed=200000,
            expected_block=CERTIFICATION,
            design="planted_edge",
            world=site.world(),
            manifest=site.manifest,
            world_root=site.root,
            decisions=site.decisions,
            return_days=site.return_days,
            proposer=proposer.ScriptedProposer(),
            budget=ledger,
            seed_manifest=_manifest(),
        )
    assert excinfo.value.code == CampaignRefusal.BUDGET_CEILING_REACHED
    assert ledger.authorized == 2  # exactly the ceiling, then the third refused


def test_the_ceiling_is_a_spec_value_and_never_a_runtime_argument(registry: Registry) -> None:
    """Plan C1: ``BudgetLedger`` reads the ceiling from the spec, so no caller can raise it."""
    settings = _settings_with_ceiling(2)
    ledger = RegistryBudget.open(registry, "C6-CAMP-1002", settings.spec)
    assert ledger.ceiling == settings.unique_evaluations_max == 2
    assert ledger.as_decision().ceiling == 2


# ------------------------------------------------------------------- a whole campaign, end to end
def test_a_campaign_reaches_the_primary_test_and_promotes_a_plant(tmp_path: Path) -> None:
    """A W-PE campaign at 1x MERNE: the counts add up and the plant is promoted (PD49)."""
    settings = _settings()
    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=tmp_path
    )
    site.write()
    outcome = run_campaign(
        settings=settings,
        campaign_id="C6-CAMP-0001",
        seed=200000,
        expected_block=CERTIFICATION,
        design="planted_edge",
        world=site.world(),
        manifest=site.manifest,
        world_root=site.root,
        decisions=site.decisions,
        return_days=site.return_days,
        proposer=proposer.ScriptedProposer(),
        budget=_budget(),
        seed_manifest=_manifest(),
    )
    record = outcome.record
    counts = outcome.execution.counts
    stages = {stage["name"]: stage for stage in record["stages"]}
    assert counts.proposals == 12
    assert stages["admission"]["reaching"] == 12
    assert stages["dedup"]["distinct_specifications"] == counts.distinct_specifications
    assert (
        stages["feasibility_screen"]["reaching"] - stages["feasibility_screen"]["rejected"]
        == stages["cost_screen"]["reaching"]
    )
    assert record["reached_primary_test"] is True
    assert record["promotion"]["R_b"] >= 1
    assert record["promotion"]["I_b"] == 1
    assert record["promotion"]["final_decision"] is None
    assert record["promotion"]["final_decision_reason"] == "final_decision_is_phase_1_only"
    assert record["prompt_hash"] is None
    assert record["prompt_hash_reason"] == "no_llm_in_0c"
    assert record["proposer_seed"] is None
    assert record["proposer_seed_reason"] == "deterministic_scripted_proposer_no_rng"
    assert record["spec_sha256"] == frozen_fixture_spec().sha256
    assert record["scale"] == "fixture_scale"
    assert record["budget"]["unique_evaluations_used"] <= record["budget"]["unique_evaluations_max"]
    rates = {row["gate"]: row for row in record["candidate_level_pass_rates"]}
    primary_row = rates["primary_test"]
    assert primary_row["rate"] == f"{primary_row['passed']}/{primary_row['reached']}"
    assert primary_row["passed"] == record["promotion"]["R_b"]
    assert rates["overall_promotion"]["reached"] == counts.distinct_specifications
    assert rates["overall_promotion"] is not None


def test_a_campaign_that_reaches_nothing_publishes_the_emptiness(tmp_path: Path) -> None:
    """The fixture's C6-CAMP-0002 shape: a 4-name world forms no book, and the record says so."""
    settings = _settings()
    sites = principal_sites(("zero_edge",), out_dir=tmp_path)
    site = sites[0]
    site.write()
    outcome = run_campaign(
        settings=settings,
        campaign_id="C6-CAMP-0002",
        seed=200000,
        expected_block=CERTIFICATION,
        design="zero_edge",
        world=site.world(),
        manifest=site.manifest,
        world_root=site.root,
        decisions=site.decisions,
        return_days=site.return_days,
        proposer=proposer.ScriptedProposer(),
        budget=_budget(),
        seed_manifest=_manifest(designs=("zero_edge",)),
    )
    record = outcome.record
    assert record["reached_primary_test"] is False
    assert record["promotion"]["I_b"] == 0
    assert record["promotion"]["R_b"] == 0
    stages = {stage["name"]: stage for stage in record["stages"]}
    assert stages["neighborhood_study"]["reaching"] == 0
    assert stages["neighborhood_study"]["neighborhood_variant_slots"] is None
    assert stages["neighborhood_study"]["null_reasons"]["neighborhood_variant_slots"] == (
        "no_candidate_reached_the_stage"
    )
    rates = {row["gate"]: row for row in record["candidate_level_pass_rates"]}
    assert rates["neighborhood_study"]["rate"] is None
    assert rates["neighborhood_study"]["null_reason"] == "no_candidate_reached_the_stage"
    assert rates["cost_screen"]["rate"] is None
    assert record["budget"]["scheduler_ceiling_respected"] is True


# ------------------------------------------------------------------- the phase driver + workers
def test_the_phase_runs_serially_and_through_the_pool_with_identical_records(
    tmp_path: Path,
) -> None:
    """The parallelism contract: the fork pool's records are byte-identical to the serial run."""
    serial = run_phase(_phase_config(tmp_path, workers=1))
    parallel = run_phase(_phase_config(tmp_path, workers=2))
    assert serial.digest() == parallel.digest()
    assert serial.workers == 1
    assert parallel.workers == 2
    assert serial.campaigns_per_design == parallel.campaigns_per_design == 2
    assert len(serial.records) == 2


def test_the_certification_phase_bounds_its_designs(tmp_path: Path) -> None:
    """The per-design bound is computed from the campaigns' own ``I_b`` counts (PD49/PD38)."""
    result = run_phase(_phase_config(tmp_path / "cert", workers=1))
    assert result.decision is not None
    assert result.decision.decided_per_design is True
    assert result.decision.pooled_reported_for_information_only is True
    assert set(result.decision.failure_counts) == {"zero_edge"}
    design_row = result.decision.designs[0]
    assert design_row.campaigns == 2
    assert design_row.failures == result.failures_per_design["zero_edge"]
    assert result.campaigns_reaching_primary_test == sum(
        1 for record in result.records if record["reached_primary_test"]
    )


def test_a_campaign_count_above_the_frozen_manifest_refuses(tmp_path: Path) -> None:
    """The manifest supplies the seeds: asking for more than it holds refuses, never repeats."""
    spec = frozen_fixture_spec()
    short = draw_manifest(
        spec,
        ManifestShape(
            designs=("zero_edge",),
            certification_campaigns_per_design=3,
            calibration_campaigns_per_design=2,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id="SEED-C6-SHORT-0001",
    )
    config = PhaseConfig(
        settings=_settings(),
        phase=CERTIFICATION_PHASE,
        seed_manifest=short,
        designs=("zero_edge",),
        out_dir=tmp_path / "over",
        campaigns_per_design=5,
        power_runs_per_cell=1,
        workers=1,
        scale="fixture_scale",
    )
    with pytest.raises(CampaignError) as excinfo:
        run_phase(config)
    assert excinfo.value.code == CampaignRefusal.SEED_MANIFEST_MISSING


def test_an_unknown_phase_refuses(tmp_path: Path) -> None:
    """The three phases are the frozen set; anything else refuses (never a silent no-op)."""
    config = _phase_config(tmp_path / "unknown", workers=1)
    with pytest.raises(CampaignError) as excinfo:
        run_phase(
            PhaseConfig(
                settings=config.settings,
                phase="calibrate-everything",
                seed_manifest=config.seed_manifest,
                designs=config.designs,
                out_dir=config.out_dir,
                campaigns_per_design=1,
                power_runs_per_cell=1,
            )
        )
    assert excinfo.value.code == CampaignRefusal.UNKNOWN_PHASE


def test_the_worker_cap_clamps_and_the_serial_path_is_the_default() -> None:
    """[G p.32] "cap concurrent workers": the cap is host-local, and one worker means serial."""
    from aiquant.campaigns.parallel import MAX_WORKERS, map_declared, worker_cap

    assert worker_cap(1) == 1
    assert worker_cap(MAX_WORKERS + 5) == MAX_WORKERS
    with pytest.raises(ValueError, match="at least one"):
        worker_cap(0)
    run = map_declared(abs, (-1, -2), workers=1)
    assert run.mode == "serial"
    assert run.results == (1, 2)
    assert run.workers == 1


# ------------------------------------------------------------------------------------- helpers
def _settings() -> CampaignSettings:
    spec = frozen_fixture_spec()
    return CampaignSettings.from_spec(
        spec,
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(spec),
        parameters=C4Parameters.from_search_spec(spec),
        scale="fixture_scale",
    )


def _settings_with_ceiling(ceiling: int) -> CampaignSettings:
    """The fixture spec with the [G p.35] ceiling replaced by a declared test value."""
    spec: SearchSpec = _spec_with_ceiling(ceiling)
    return CampaignSettings.from_spec(
        spec,
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(spec),
        parameters=C4Parameters.from_search_spec(spec),
        scale="fixture_scale",
    )


def _spec_with_ceiling(ceiling: int) -> SearchSpec:
    """Rebuild the fixture spec with a smaller ceiling (the loader re-validates the override)."""
    import yaml

    spec = frozen_fixture_spec()
    tree = deepcopy(dict(spec.tree))
    tree["search"]["unique_evaluations_max"] = {
        "value": ceiling,
        "source": "[G p.35]",
        "note": "declared test ceiling (the ceiling is a spec value, never a runtime argument)",
    }
    text = yaml.safe_dump(tree, sort_keys=True, allow_unicode=True)
    assert "unique_evaluations_max" in text
    return parse_search_spec(text)


def _manifest(designs: tuple[str, ...] = ("planted_edge",)) -> SeedManifest:
    spec = frozen_fixture_spec()
    return draw_manifest(
        spec,
        ManifestShape(
            designs=designs,
            certification_campaigns_per_design=100,
            calibration_campaigns_per_design=20,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id="SEED-C6-RUNNER-0001",
    )


def _budget() -> Any:
    from aiquant.campaigns.budget import InMemoryBudget

    return InMemoryBudget(ceiling=1000)


def _phase_config(out_dir: Path, *, workers: int, campaigns_per_design: int = 2) -> PhaseConfig:
    return PhaseConfig(
        settings=_settings(),
        phase=CERTIFICATION_PHASE,
        seed_manifest=_manifest(designs=("zero_edge",)),
        designs=("zero_edge",),
        out_dir=out_dir,
        campaigns_per_design=campaigns_per_design,
        power_runs_per_cell=1,
        workers=workers,
        scale="fixture_scale",
    )
