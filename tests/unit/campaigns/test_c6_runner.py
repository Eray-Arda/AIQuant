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
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import draft_spec, frozen_fixture_spec, limits_for

from aiquant.campaigns import pipeline, proposer
from aiquant.campaigns.budget import RegistryBudget
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.interfaces import Proposal, Variant
from aiquant.campaigns.phases import (
    CERTIFICATION_PHASE,
    PhaseConfig,
    planted_site,
    principal_sites,
    run_phase,
)
from aiquant.campaigns.proposer import hypothesis_card
from aiquant.campaigns.runner import CampaignSettings, require_locked_partition, run_campaign
from aiquant.campaigns.seeds import (
    CERTIFICATION,
    ManifestShape,
    SeedManifest,
    draw_manifest,
)
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import record_campaign
from aiquant.search.eval.errors import EvaluationInputError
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
def test_a_draft_spec_is_refused_and_the_real_spec_is_now_frozen() -> None:
    """The runner refuses a non-FROZEN spec (plan C6); the real spec is FROZEN since C0b."""
    from aiquant.search.spec import FROZEN_STATUS, load_search_spec

    draft = draft_spec()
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
    # the real spec is the C0b flip's result: the status gate accepts it
    real = load_search_spec()
    assert real.value("metadata.status") == FROZEN_STATUS
    real_settings = CampaignSettings.from_spec(
        real,
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(real),
        parameters=C4Parameters.from_search_spec(real),
    )
    assert real_settings.require_frozen() is None


def test_an_unlocked_partition_is_refused() -> None:
    """PD30/C0b: the three C0B-MEASURED leaves must carry values before a campaign runs."""
    from aiquant.search.spec import load_search_spec

    draft = draft_spec()
    with pytest.raises(CampaignError) as excinfo:
        require_locked_partition(draft)
    assert excinfo.value.code == CampaignRefusal.PARTITION_NOT_LOCKED
    # the fixture and the real (C0b-flipped) spec both carry the lock
    require_locked_partition(frozen_fixture_spec())
    require_locked_partition(load_search_spec())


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


@pytest.mark.parametrize(
    ("error", "marker"),
    [
        (EvaluationInputError, "neighborhood:"),
        (KeyError, "unexpected:neighborhood:"),
    ],
    ids=["a_typed_refusal", "an_unexpected_crash"],
)
def test_a_failed_neighborhood_evaluation_is_counted_by_the_ledger_and_the_runner(
    tmp_path: Path, registry: Registry, monkeypatch: Any, error: Any, marker: str
) -> None:
    """C6-R3: a failed neighborhood evaluation is attempted-and-failed and consumes its slot.

    One accounting: the ledger and the runner agree on every authorized-and-attempted hash
    (the review's probe read 14 authorizations against a runner count of 13, so the ceiling check
    could read True above the ledger's own count). The failed evaluation is also attempted in the
    evaluation counts, never dropped. Both shapes are pinned — the typed ``EvaluationError`` the
    engine raises, and an **unexpected** crash, which is the same candidate-level outcome with the
    exception's own name as its code (§13.12 of ``specs/p2_design.md``).
    """
    from aiquant.campaigns import pipeline

    settings = _settings()
    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=tmp_path
    )
    site.write()

    def run(campaign_id: str, budget: Any) -> Any:
        return run_campaign(
            settings=settings,
            campaign_id=campaign_id,
            seed=200000,
            expected_block=CERTIFICATION,
            design="planted_edge",
            world=site.world(),
            manifest=site.manifest,
            world_root=site.root,
            decisions=site.decisions,
            return_days=site.return_days,
            proposer=proposer.ScriptedProposer(),
            budget=budget,
            seed_manifest=_manifest(),
        )

    baseline = run("C6-CAMP-4000", _budget()).execution.counts
    proposal_stage_evaluations = baseline.evaluations_completed
    assert baseline.evaluations_failed == 0
    assert baseline.evaluations_attempted == proposal_stage_evaluations

    record_campaign(registry, campaign_id="C6-CAMP-4001", code_commit=COMMIT)
    ledger = RegistryBudget.open(registry, "C6-CAMP-4001", settings.spec)
    real_evaluate = pipeline._evaluate
    seen = {"multiplier_one": 0}

    def failing_one_evaluate(
        request: Any,
        program: Any,
        *,
        multiplier: int,
        cost_model: Any,
        declared_parameters: Any = (),
    ) -> Any:
        if multiplier == 1:
            seen["multiplier_one"] += 1
            if seen["multiplier_one"] == proposal_stage_evaluations + 1:
                raise error("a declared test failure in one neighborhood evaluation")
        return real_evaluate(
            request,
            program,
            multiplier=multiplier,
            cost_model=cost_model,
            declared_parameters=declared_parameters,
        )

    monkeypatch.setattr(pipeline, "_evaluate", failing_one_evaluate)
    outcome = run("C6-CAMP-4001", ledger)
    counts = outcome.execution.counts
    assert f"{marker}{error.__name__}" in counts.failure_reasons
    assert counts.evaluations_failed == 1
    assert counts.evaluations_completed == proposal_stage_evaluations
    assert counts.evaluations_attempted == counts.evaluations_completed + counts.evaluations_failed
    assert counts.evaluations_attempted == baseline.evaluations_attempted + 1
    # the one accounting: the ledger authorized exactly the runner's unique evaluations (14), and
    # the failed slot is one of them; dropping it (the pre-fix behaviour) would read 13 against 14
    assert ledger.authorized == baseline.unique_evaluations_used
    assert counts.unique_evaluations_used == ledger.authorized
    assert counts.unique_evaluations_used - counts.evaluations_failed == ledger.authorized - 1
    assert outcome.record["budget"]["unique_evaluations_used"] == ledger.authorized
    assert outcome.record["budget"]["scheduler_ceiling_respected"] is True


def test_every_campaign_runs_on_its_own_world_realization(tmp_path: Path) -> None:
    """[G p.25]/PD45: 100 independent campaigns are 100 world realizations, not one world reused.

    Each campaign's world is drawn from its own frozen seed; the manifests are distinct and every
    one is reproducible from the seed its record carries (``generator_parameters.draw_seed``).
    """
    from aiquant.campaigns.phases import drawn_site

    config = _phase_config(tmp_path / "worlds", workers=1, campaigns_per_design=3)
    result = run_phase(config)
    assert len(result.records) == 3
    hashes = [record["generator_parameters"]["manifest_sha256"] for record in result.records]
    assert len(set(hashes)) == 3
    seeds = [
        int(record["generator_parameters"]["values"]["draw_seed"]) for record in result.records
    ]
    assert len(set(seeds)) == 3
    for record, seed in zip(result.records, seeds, strict=True):
        redrawn = drawn_site(
            "zero_edge", seed=seed, out_dir=tmp_path / "redrawn", root_name=f"seed-{seed}"
        )
        assert redrawn.manifest.sha256() == record["generator_parameters"]["manifest_sha256"]
        assert redrawn.seed == seed
        assert redrawn.gate is not None
        assert redrawn.gate.passed
    # the drawn worlds are the frozen seeds' worlds: two runs draw the same worlds again
    again = run_phase(_phase_config(tmp_path / "again", workers=1, campaigns_per_design=3))
    assert [record["generator_parameters"]["manifest_sha256"] for record in again.records] == hashes


def test_the_campaign_start_refuses_a_world_that_fails_the_pre_campaign_gate(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """The C5 gate is wired into C6's campaign start, with the C5 code preserved (C5 §5.3)."""
    from aiquant.campaigns import phases
    from aiquant.nulls.gates import WORLD_VARIANT_NOT_ENUMERATED, WorldGateError
    from aiquant.nulls.worlds import zero_edge as zero_edge_module

    def refuse(world_id: str, zero_edge: Any) -> Any:
        raise WorldGateError(
            f"{world_id}: the realization is not an enumerated draw (a test stub)",
            WORLD_VARIANT_NOT_ENUMERATED,
        )

    monkeypatch.setattr(zero_edge_module, "require_world_gate_of", refuse)
    with pytest.raises(CampaignError) as excinfo:
        run_phase(_phase_config(tmp_path / "gated", workers=1, campaigns_per_design=1))
    assert excinfo.value.code == CampaignRefusal.WORLD_VARIANT_NOT_ENUMERATED
    # the site builder is the campaign start: a refused world never becomes a site
    from aiquant.campaigns.phases import drawn_site

    with pytest.raises(CampaignError) as excinfo:
        drawn_site("zero_edge", seed=200000, out_dir=tmp_path / "gated2", root_name="gated2")
    assert excinfo.value.code == CampaignRefusal.WORLD_VARIANT_NOT_ENUMERATED
    assert phases is not None


def test_a_non_principal_design_is_refused_at_the_campaign_start(
    tmp_path: Path,
) -> None:
    """PD38/[G p.25]: the friction scenario and the structural suites never enter a campaign.

    The refusal is typed and arrives at the phase start (not only in the nulls CLI): pooling the
    friction world's zero failures in would *lower* the published bound (0/200 = 1.4806 % against
    0/100 = 2.9513 %), which is exactly the dilution PD38 forbids.
    """
    config = PhaseConfig(
        settings=_settings(),
        phase=CERTIFICATION_PHASE,
        seed_manifest=_manifest(designs=("zero_edge", "economic_friction")),
        designs=("zero_edge", "economic_friction"),
        out_dir=tmp_path / "friction",
        campaigns_per_design=1,
        power_runs_per_cell=1,
        workers=1,
        scale="fixture_scale",
    )
    with pytest.raises(CampaignError) as excinfo:
        run_phase(config)
    assert excinfo.value.code == CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET
    # the arithmetic the refusal prevents: pooling halves the bound
    parameters = C4Parameters.from_search_spec(frozen_fixture_spec())
    from aiquant.campaigns.bound import design_bound, pooled_row

    diluted = Decimal(str(pooled_row(0, 200, parameters=parameters)["bound_upper_95"]))
    per_design = Decimal(design_bound("zero_edge", 0, 100, parameters=parameters).bound_upper_95)
    assert diluted < per_design


def test_the_runner_refuses_the_scenario_world(tmp_path: Path) -> None:
    """The friction world is refused at the runner level, with the typed code."""
    from aiquant.nulls.worlds.friction import friction_world

    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=tmp_path
    )
    site.write()
    with pytest.raises(CampaignError) as excinfo:
        run_campaign(
            settings=_settings(),
            campaign_id="C6-CAMP-9100",
            seed=200000,
            expected_block=CERTIFICATION,
            design="economic_friction",
            world=site.world(),
            manifest=friction_world().manifest(),
            world_root=site.root,
            decisions=site.decisions,
            return_days=site.return_days,
            proposer=proposer.ScriptedProposer(),
            budget=_budget(),
            seed_manifest=_manifest(),
        )
    assert excinfo.value.code == CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET


def test_the_runner_refuses_a_design_that_names_another_world(tmp_path: Path) -> None:
    """A campaign record is never mislabelled: the design must name the manifest's own world."""
    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=tmp_path
    )
    site.write()
    with pytest.raises(CampaignError) as excinfo:
        run_campaign(
            settings=_settings(),
            campaign_id="C6-CAMP-9101",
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
            seed_manifest=_manifest(),
        )
    assert excinfo.value.code == CampaignRefusal.DESIGN_NOT_IN_THE_CAMPAIGN_ERROR_SET


def test_a_phase_with_a_registry_reports_the_serial_mode_it_actually_used(
    tmp_path: Path,
) -> None:
    """A phase never reports a requested parallelism it did not use (C6 §8)."""
    config = PhaseConfig(
        settings=_settings(),
        phase=CERTIFICATION_PHASE,
        seed_manifest=_manifest(designs=("zero_edge",)),
        designs=("zero_edge",),
        out_dir=tmp_path / "serial",
        campaigns_per_design=1,
        power_runs_per_cell=1,
        workers=2,  # requested; the open registry forces the serial path
        scale="fixture_scale",
        registry_path=tmp_path / "phase.sqlite3",
    )
    result = run_phase(config)
    assert result.workers == 1
    assert result.workers_reason == "registry_open_no_worker_touches_the_registry"
    assert result.execution_mode == "serial"
    assert result.to_mapping()["workers_mode"] == "serial"
    assert result.to_mapping()["workers_reason"] == result.workers_reason
    assert len(result.records) == 1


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


# ------------------------------------------------- the declared tunable parameter (P1-REAL-0007)
#: The planted site's eligible-name volumes as the world declares them (the campaign world these
#: tests run on; pinned below against the world's own daily bars, so a moved world cannot make the
#: expectations silently wrong): five eligible names, so ``floor(N/5) = 1`` name per leg and a mask
#: that admits five, three or none of them is a visibly different book.
_SITE_VOLUMES: dict[str, Fraction] = {
    "P1USDT": Fraction(25_000_000),
    "P2USDT": Fraction(24_000_000),
    "P3USDT": Fraction(23_000_000),
    "P4USDT": Fraction(22_000_000),
    "P5USDT": Fraction(21_000_000),
}

_CAP_MASK_SOURCE = (
    "strategy: trend_cap_v1\n"
    "score: rank(momentum(close, days=2d))\n"
    "mask: eligible AND quote_volume < cap\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)


class _DeclaringProposer:
    """A declared proposer stub: one variant per entry, its own family card, no model call.

    The runner reads ``policy_version``/``proposer_seed``/``proposer_seed_reason`` off the proposer
    (the record's search-provenance row), so the stub declares them; the proposals carry the
    variant's own attempt id from the request's campaign id ([G p.26]).
    """

    def __init__(self, variants: tuple[Variant, ...]) -> None:
        self._variants = variants
        self.policy_version = "declared-tunable-test-proposer-v1"
        self.proposer_seed: int | None = None
        self.proposer_seed_reason = "a_declared_test_proposer_runs_no_rng"

    def propose(self, request: Any) -> tuple[Proposal, ...]:
        """The declared variants, one proposal each, in declared order."""
        return tuple(
            Proposal(
                attempt_id=f"{request.campaign_id}-A{index:04d}",
                family=variant.family,
                variant=variant,
                card=hypothesis_card(variant.family),
            )
            for index, variant in enumerate(self._variants, start=1)
        )


def _cap_variant(cap: Fraction, *, name: str = "trend_cap") -> Variant:
    """The declared variant: the ``cap`` symbol in the mask, its value in the declaration."""
    return Variant(
        family="trend",
        name=name,
        source=_CAP_MASK_SOURCE,
        declared_windows_days=(2,),
        declared_parameters=(("cap", cap),),
    )


def _declaring_run(
    site: Any, variants: tuple[Variant, ...], *, campaign_id: str, budget: Any | None = None
) -> Any:
    """One campaign whose proposer is the declared stub (the runner's own wiring)."""
    return run_campaign(
        settings=_settings(),
        campaign_id=campaign_id,
        seed=200000,
        expected_block=CERTIFICATION,
        design="planted_edge",
        world=site.world(),
        manifest=site.manifest,
        world_root=site.root,
        decisions=site.decisions,
        return_days=site.return_days,
        proposer=_DeclaringProposer(variants),
        budget=_budget() if budget is None else budget,
        seed_manifest=_manifest(),
    )


@pytest.mark.parametrize(
    "cap",
    [Fraction(30_000_000), Fraction(23_500_000), Fraction(20_000_000)],
    ids=["every_name", "three_names", "no_name"],
)
def test_the_campaign_binds_the_proposals_declared_parameter(tmp_path: Path, cap: Fraction) -> None:
    """P1-REAL-0007's defect, end to end: the walk uses the proposal's own declared value.

    The declared ``cap`` is a *declared input of the walk* ([G p.27]: "The funding cap has to be
    declared before evaluation"), so the campaign's evaluation must bind it: the same source under
    three declarations admits five, three or none of the world's eligible names, and the admitted
    count is derived here from the world's own declared volumes. Pre-fix every one of these walks
    died with ``evaluation_failed:ValueError: panel cannot provide the parameter 'cap'``.
    """
    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=tmp_path
    )
    site.write()
    world = site.world()
    volumes = {bar.instrument_id.split(":")[-1]: bar.quote_volume for bar in world.daily}
    assert {name: volumes[name] for name in _SITE_VOLUMES} == _SITE_VOLUMES, (
        "the planted world's declared volumes moved; the expectations below would be stale"
    )
    admitted = sum(1 for volume in _SITE_VOLUMES.values() if volume < cap)
    outcome = _declaring_run(site, (_cap_variant(cap),), campaign_id=f"C6-CAMP-{int(cap)}")
    (candidate,) = outcome.execution.candidates
    assert candidate.evaluation is not None, candidate.refused_code
    assert candidate.refused_code is None
    assert outcome.execution.counts.evaluations_failed == 0
    # the declared value's signature: the ranked cross-section the mask admits. The world's first
    # decision ranks nothing (its warm-up), so the steady-state count is the maximum, and a
    # three-name cross-section forms no book at ``floor(N/5) = 0`` names per leg (the leg rule's own
    # reading) while a five-name one does.
    counts = [leg.ranked_count for leg in candidate.evaluation.legs]
    assert counts[0] == 0, "the fixture world's first decision ranks nothing"
    assert max(counts) == admitted
    # the final decision is the steady state: it ranks exactly the admitted count, and it forms a
    # book only when every name is admitted (``floor(N/5)`` per leg, the frozen leg rule)
    final = candidate.evaluation.legs[-1]
    assert final.ranked_count == admitted
    assert final.available is (admitted == len(_SITE_VOLUMES))


def test_a_redeclared_specification_is_refused_never_handed_another_value(tmp_path: Path) -> None:
    """Two proposals, one canonical text, two declarations: the second is refused, visibly.

    The canonical hash carries the symbol and never the value (CR4), so the pipeline's dedup key
    cannot separate two caps by itself; handing the second candidate the first walk's evaluation
    would evaluate it under a value it did not declare. The reading implemented (recorded for
    ratification, ``specs/c6_design.md`` C6-R17) is the fail-closed one: the reuse happens only for
    a same-declaration duplicate, and a different declaration is a **pre-evaluation refusal** with
    its own code — the candidate's own declared value is never swapped for another's.

    The same source declared *identically* twice stays an exact duplicate (the certified
    behaviour, non-vacuously asserted below).
    """
    from aiquant.campaigns.pipeline import DECLARATION_CONFLICT

    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=tmp_path
    )
    site.write()
    conflicted = _declaring_run(
        site,
        (
            _cap_variant(Fraction(30_000_000), name="trend_cap_wide"),
            _cap_variant(Fraction(20_000_000), name="trend_cap_narrow"),
        ),
        campaign_id="C6-CAMP-5101",
    )
    counts = conflicted.execution.counts
    first, second = conflicted.execution.candidates
    assert first.evaluation is not None
    assert first.feasibility is not None
    assert first.duplicate_of is None
    assert second.evaluation is None
    assert second.duplicate_of is None
    assert second.refused_code == DECLARATION_CONFLICT
    assert second.feasibility is not None
    assert second.feasibility.code == DECLARATION_CONFLICT
    assert second.feasibility.passed is False
    assert "declared parameters" in second.feasibility.detail
    # the accounting: the refused repeat produced no walk and no distinct specification, so the
    # evaluation counts and the runner's distinct count describe the one walk that ran
    assert counts.evaluations_failed == 0, "nothing was evaluated for the refused candidate"
    assert counts.duplicate_attempts == 1, "the refused repeat is a repeated specification"
    assert counts.distinct_specifications == 1
    assert counts.unique_evaluations_used >= counts.distinct_specifications, (
        "the pinned relation (the neighborhood's own walks are the difference)"
    )
    assert counts.evaluations_attempted == 1
    assert counts.evaluations_attempted == counts.evaluations_completed + counts.evaluations_failed
    # the record's per-proposal exit map names the refusal (the C6-R17 label the design records)
    from aiquant.phase1.campaign import pipeline_exits

    exits = pipeline_exits(conflicted.execution)
    assert exits[f"pre_evaluation_refused:{DECLARATION_CONFLICT}"] == 1
    # the same source declared identically is still an exact duplicate: the gate is the
    # declaration, not the reuse itself
    identical = _declaring_run(
        site,
        (
            _cap_variant(Fraction(30_000_000), name="trend_cap_wide"),
            _cap_variant(Fraction(30_000_000), name="trend_cap_wide_again"),
        ),
        campaign_id="C6-CAMP-5102",
    )
    twin_counts = identical.execution.counts
    twin_first, twin_second = identical.execution.candidates
    assert twin_second.duplicate_of == twin_first.canonical_hash
    assert twin_second.evaluation is not None
    assert twin_counts.duplicate_attempts == 1
    assert twin_second.feasibility is None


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
