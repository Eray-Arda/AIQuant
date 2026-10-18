"""E-P2-9 at the phase-1 entry: the declared rounds, the printed plan, one request per round.

Design: ``specs/p2_design.md`` §14 and ``specs/p2_rounds_design.md`` (this package's own design).
The entry-level runs are the fixture-scale path every P2 test uses — the ``drawn_site`` zero-edge
realization with the in-process fake provider, no ``data/`` read, no live call, no registry unless
the test opens one. At that scale the scripted candidates stop at the feasibility screen, so every
family is stopped after round 1 and the model's identical draw can only be refused: the campaign's
own reason is the family stop, measured, not assumed.

The certified default is pinned here too: ``campaign_rounds`` defaults to 1, and a one-round
campaign's record is the certified (pre-loop) record — the loop's ``rounds`` block exists exactly
when the campaign declared more than one round.

Two declarations travel with those scenarios since §16.1 and §16.4: a campaign that asks for three
rounds of twelve proposals **declares a ceiling that can pay for them** (the frozen 20 cannot — the
ceiling is hard now), and every run that asserts a record's byte identity passes a **declared stub
clock** (the runtime/cost actuals are measurements, so two runs agree because their inputs do).
"""

from __future__ import annotations

from decimal import Decimal
from inspect import signature
from pathlib import Path
from typing import Any

import pytest
from p2_support import short_span_spec, stub_clock

from aiquant.campaigns.phases import drawn_site
from aiquant.campaigns.rounds import (
    FIXED_BUDGET_REACHED,
    NO_PROGRESS_ROUNDS_K,
    ROUNDS_EXHAUSTED,
    STOPPED_FAMILY_ALL_VARIANTS_FAILED,
)
from aiquant.campaigns.runner import CampaignSettings
from aiquant.phase1.campaign import P2CampaignConfig, register_campaign, run_p2_campaign
from aiquant.phase1.cli import DEFAULT_ROUNDS, EXIT_OK, EXIT_REFUSED, build_parser, main
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import counts as registry_counts
from aiquant.search.dsl import load_limits
from aiquant.search.proposer.cli import fixture_scale_summary
from aiquant.search.proposer.critic import CRITIQUE_SCHEMA_VERSION
from aiquant.search.proposer.prompt import ProposalLimits
from aiquant.search.proposer.providers import FakeProvider
from aiquant.search.spec import SearchSpec
from aiquant.search.stats.spec import load_c4_parameters

FrozenSpec = tuple[SearchSpec, Path]
CODE_COMMIT = "0" * 39 + "a"
DESIGN = "zero_edge"
SEED = 20261016
#: The fixture-scale campaign's own arithmetic (measured): twelve proposals, twelve evaluations, no
#: survivor past the feasibility screen. Under the funding panel (D174) all twelve declared variants
#: are executable, so evaluations and unique evaluations are both 12 (the pre-panel values were 9).
FIXTURE_PROPOSALS = 12
FIXTURE_EVALUATED = 12
FIXTURE_UNIQUE = 12
#: The calls one round bills with the fake provider: one propose plus one review per proposal.
CALLS_PER_ROUND = FIXTURE_PROPOSALS + 1


def _settings(spec_path: Path, spec: SearchSpec) -> CampaignSettings:
    """The frozen settings of the short-span fixture spec (the P2 suite's own construction)."""
    return CampaignSettings.from_spec(
        spec,
        spec_path=str(spec_path),
        code_commit=CODE_COMMIT,
        limits=load_limits(spec_path),
        parameters=load_c4_parameters(spec_path),
        scale="fixture",
    )


def _site(tmp_path: Path, *, tag: str) -> Any:
    """One declared fixture-scale world (a C5 zero-edge realization of one seed)."""
    site = drawn_site(DESIGN, seed=SEED, out_dir=tmp_path / tag, root_name="campaign-world")
    site.write()
    return site


def _run(
    site: Any,
    spec: SearchSpec,
    spec_path: Path,
    *,
    campaign_id: str,
    campaign_rounds: int = 1,
    cost_log: Any = None,
    registry: Registry | None = None,
    arrays_root: Path | None = None,
    workers: int = 1,
    clock: Any = None,
) -> Any:
    """One fixture-scale P2 campaign through the entry (the tests' single call site)."""
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)
    extra: dict[str, Any] = {} if clock is None else {"clock": clock}
    return run_p2_campaign(
        settings=_settings(spec_path, spec),
        site=site,
        config=P2CampaignConfig(
            campaign_id=campaign_id,
            seed=SEED,
            expected_block="phase1",
            calendar_version="fixture-scale",
        ),
        provider=FakeProvider(),
        summary=summary,
        cost_log=cost_log,
        registry=registry,
        arrays_root=arrays_root,
        workers=workers,
        campaign_rounds=campaign_rounds,
        **extra,
    )


# ------------------------------------------------------------------ the loop at the entry's surface
def test_the_entry_runs_the_declared_rounds_and_names_the_family_stop(
    frozen_short_span_with_room: FrozenSpec, tmp_path: Path
) -> None:
    """Three declared rounds: the loop runs them, the critic threads, the reason names the rule.

    At fixture scale round 1's twelve candidates all fail the feasibility screen, so every family is
    stopped and no later round can progress on the model's identical draw: the campaign's reason is
    the **family stop**, the rounds that ran are recorded one by one, and the campaign's totals stay
    round 1's (12 proposals, 12 unique evaluations under the funding panel, D174; the pre-panel
    value was 9) — a multi-round campaign is one campaign.
    """
    spec, spec_path = frozen_short_span_with_room
    campaign_id = "P2-TEST-ROUNDS"
    result = _run(
        _site(tmp_path, tag="site"), spec, spec_path, campaign_id=campaign_id, campaign_rounds=3
    )
    record = result.outcome.record
    block = record["rounds"]
    assert block["count"] == 3
    assert block["stop_reason"] == STOPPED_FAMILY_ALL_VARIANTS_FAILED
    rows = block["per_round"]
    assert [row["index"] for row in rows] == [1, 2, 3]
    assert [row["proposed"] for row in rows] == [FIXTURE_PROPOSALS] * 3
    assert [row["accepted"] for row in rows] == [FIXTURE_PROPOSALS, 0, 0]
    assert [row["refused"] for row in rows] == [0, FIXTURE_PROPOSALS, FIXTURE_PROPOSALS]
    assert [row["evaluated"] for row in rows] == [FIXTURE_EVALUATED, 0, 0]
    assert [row["screened"] for row in rows] == [FIXTURE_PROPOSALS, 0, 0]
    assert [row["rejected_per_check"] for row in rows][1:] == [
        {"already_represented": FIXTURE_PROPOSALS},
        {"already_represented": FIXTURE_PROPOSALS},
    ]
    counts = result.outcome.execution.counts
    assert counts.proposals == FIXTURE_PROPOSALS
    assert counts.unique_evaluations_used == FIXTURE_UNIQUE
    assert result.unique_evaluations_used == FIXTURE_UNIQUE
    assert record["budget"]["unique_evaluations_used"] == FIXTURE_UNIQUE
    # the critic's evidence is the whole campaign's, and the campaign is one campaign
    assert record["critic"]["reviewed"] == FIXTURE_PROPOSALS * 3
    assert record["critic"]["accepted"] == FIXTURE_PROPOSALS
    assert record["critic"]["refused"] == FIXTURE_PROPOSALS * 2
    assert record["campaign_id"] == campaign_id
    assert result.record_path is not None
    assert result.record_path.exists()


def test_a_campaign_that_runs_its_rounds_is_still_one_recorded_campaign(
    frozen_short_span_with_room: FrozenSpec, tmp_path: Path
) -> None:
    """One registry row, one campaign's attempts, and PD36's like-for-like count across rounds.

    The registry's headline N is the count of **distinct** canonical hashes that ran (PD36,
    [G p.26]): three rounds must reconcile exactly as one did, with the round-2/3 refusals leaving
    no attempt row of their own and no new evaluation (the family stop refuses before the pipeline,
    and the critic's refusal never reaches it).
    """
    spec, spec_path = frozen_short_span_with_room
    campaign_id = "P2-TEST-ROUNDS-REG"
    registry = Registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id=campaign_id, code_commit=CODE_COMMIT)
        result = _run(
            _site(tmp_path, tag="site-reg"),
            spec,
            spec_path,
            campaign_id=campaign_id,
            campaign_rounds=3,
            registry=registry,
            arrays_root=tmp_path / "arrays",
        )
        published = registry_counts(registry, campaign_id)
        recording = result.registry
        assert recording is not None
        assert published.campaigns == 1
        assert published.unique_evaluated_specifications == result.unique_evaluations_used
        assert recording.counts.unique_evaluated_specifications == FIXTURE_UNIQUE
        assert result.budget_authorized == FIXTURE_UNIQUE
        assert recording.attempt_rows == FIXTURE_PROPOSALS
        assert recording.counts.attempts == FIXTURE_PROPOSALS
        assert result.outcome.record["rounds"]["count"] == 3
    finally:
        registry.close()


def test_every_round_carries_the_same_request(
    frozen_short_span_with_room: FrozenSpec, tmp_path: Path
) -> None:
    """[G p.28]/PD55: no mid-campaign feedback — every round's proposer call sends the same request.

    The three proposer calls of a three-round campaign carry byte-identical prompts and the same
    declared seed, so the round-to-round variation can only be the model's own sampling (D150: both
    measured endpoints are seed-non-reproducible, which is why each call is recorded). The critic's
    calls, by contrast, carry the selection history the round starts with — the state that makes a
    later round's re-proposal a refusal.
    """
    spec, spec_path = frozen_short_span_with_room
    limits = ProposalLimits.from_spec(spec)
    site = _site(tmp_path, tag="site-prompts")
    summary = fixture_scale_summary(site, spec, limits)
    provider = FakeProvider()
    run_p2_campaign(
        settings=_settings(spec_path, spec),
        site=site,
        config=P2CampaignConfig(
            campaign_id="P2-TEST-PROMPTS",
            seed=SEED,
            expected_block="phase1",
            calendar_version="fixture-scale",
        ),
        provider=provider,
        summary=summary,
        campaign_rounds=3,
    )
    # the fake provider records every request it answered; a critique request names its own schema
    # (the constant, so the filter follows the revision the critic module declares)
    proposer_calls = [c for c in provider.calls if CRITIQUE_SCHEMA_VERSION not in c.user]
    critique_calls = [c for c in provider.calls if CRITIQUE_SCHEMA_VERSION in c.user]
    assert len(proposer_calls) == 3, "one proposer call per round"
    assert len(critique_calls) == FIXTURE_PROPOSALS * 3
    prompts = {(call.system, call.user) for call in proposer_calls}
    assert len(prompts) == 1, "the request drifted between rounds"
    assert {call.seed for call in proposer_calls} == {SEED}
    # the critic's prompt is the round's own: round 1 reviews with an empty selection history, round
    # 2 and 3 with the families round 1 accepted (which is why their verdicts are refusals)
    empty_history = '"represented_families":[]'
    round_one = [call for call in critique_calls if empty_history in call.user]
    later = [call for call in critique_calls if empty_history not in call.user]
    assert len(round_one) == FIXTURE_PROPOSALS
    assert len(later) == FIXTURE_PROPOSALS * 2
    assert len(provider.calls) == FIXTURE_PROPOSALS * 3 + 3


def test_the_printed_plan_precedes_each_rounds_call(
    frozen_short_span_with_room: FrozenSpec, tmp_path: Path
) -> None:
    """§14/[G p.29]: the priced plan of a round is printed **before** that round's proposer call.

    Three rounds, three plan blocks, each naming its round and what the budget authority has
    authorized before it — so an operator watching a multi-hour run sees the licence to spend before
    it is spent, and the round's own bound (the proposer's attempt cap and the round's reviews) is
    the printed one rather than a whole-campaign estimate.
    """
    spec, spec_path = frozen_short_span_with_room
    lines: list[str] = []
    _run(
        _site(tmp_path, tag="site-plan"),
        spec,
        spec_path,
        campaign_id="P2-TEST-PLAN",
        campaign_rounds=3,
        cost_log=lines.append,
    )
    plans = [line for line in lines if line.startswith("cost plan")]
    assert len(plans) == 3, "one plan per round"
    markers = [
        row.strip()
        for plan in plans
        for row in plan.splitlines()
        if row.strip().startswith("round ")
    ]
    assert markers[0].startswith("round 1 of 3: authorized=0/1000")
    # the authorized count after round 1 is the campaign's own unique evaluations (12 under the
    # funding panel, D174; the pre-panel value was 9)
    assert markers[1].startswith("round 2 of 3: authorized=12/1000")
    assert markers[2].startswith("round 3 of 3: authorized=12/1000")
    # every plan prices the proposer's attempt cap and the round's reviews, and the critic's line
    # carries the reviews a round can make (the **declared** hypothesis ceiling — the spec under
    # test's own, read from it — times its re-ask cap) with its prompt bytes unknown until the
    # proposals exist: a bound, never a sentence it cannot stand
    from aiquant.phase1.campaign import CRITIC_ATTEMPTS, PROPOSER_ATTEMPTS

    ceiling = int(spec.value("search.hypotheses_max"))
    assert ceiling == 60, "the scenario declares its own ceiling; the printed bound must be it"
    for plan in plans:
        assert f"proposer: calls={PROPOSER_ATTEMPTS}" in plan
        assert f"critic: calls={ceiling * CRITIC_ATTEMPTS}" in plan
        assert "upper_bound=" in plan
    # each round's reviews follow that round's plan (the critic's per-review bound line)
    starts = [lines.index(plan) for plan in plans]
    review_lines = [index for index, line in enumerate(lines) if line.strip().startswith("critic:")]
    assert len(review_lines) == FIXTURE_PROPOSALS * 3, "one bound per review"
    for start, end in zip(starts, [*starts[1:], len(lines)], strict=True):
        assert any(start < index < end for index in review_lines)


def test_serial_and_parallel_runs_agree_across_rounds(
    frozen_short_span_with_room: FrozenSpec, tmp_path: Path
) -> None:
    """[G p.32]'s parallelism contract holds for a multi-round campaign: the same records.

    The shared-panel day chunks take the rounds' evaluations while every ledger, budget and critic
    write stays in the parent, in declared order; the two runs' records differ only in the workers
    block that must report how each actually ran (a requested parallelism is never reported as
    used). Both runs pass the **same declared clock** (their own fresh stub), so the measured
    runtime/cost block is identical too — the run shape reads it the same number of times.
    """
    spec, spec_path = frozen_short_span_with_room
    site = _site(tmp_path, tag="site-workers")
    records: dict[str, dict[str, Any]] = {}
    executions: dict[str, Any] = {}
    for label, workers in (("serial", 1), ("pool", 2)):
        result = _run(
            site,
            spec,
            spec_path,
            campaign_id="P2-TEST-ROUNDS-WORKERS",
            campaign_rounds=3,
            workers=workers,
            clock=stub_clock(),
        )
        records[label] = dict(result.outcome.record)
        executions[label] = result.outcome.execution
    pooled = executions["pool"]
    serial = executions["serial"]
    assert pooled.workers == 2
    assert pooled.workers_mode == "shared_panel_day_chunks"
    assert pooled.workers_reason is None
    assert serial.workers == 1
    assert serial.workers_mode == "serial"
    assert serial.workers_reason == "worker_cap_is_one"
    assert records["serial"]["workers"] != records["pool"]["workers"]
    left = {key: value for key, value in records["serial"].items() if key != "workers"}
    right = {key: value for key, value in records["pool"].items() if key != "workers"}
    # the runtime/cost actuals carry the same workers sub-block (they read it from the run's own
    # object), so the two documents differ exactly in the two blocks that must report how each run
    # actually ran — and nowhere else
    runtime_serial = dict(left.pop("runtime_cost"))
    runtime_pool = dict(right.pop("runtime_cost"))
    without_workers = ["workers"]
    assert {key: value for key, value in runtime_serial.items() if key not in without_workers} == {
        key: value for key, value in runtime_pool.items() if key not in without_workers
    }, "the measured runtime/cost block agrees field for field"
    assert runtime_serial["workers"] == records["serial"]["workers"]
    assert runtime_pool["workers"] == records["pool"]["workers"]
    # the per-round intervals are differences of the declared clock's **readings** (§16.4): with
    # the stub's one-second reads they are all positive, and the campaign's elapsed seconds is their
    # sum plus exactly one read (the pre-loop one, before the first round's proposer call)
    intervals = [Decimal(value) for value in runtime_serial["per_round_seconds"]]
    assert len(intervals) == 3, "one interval per round that ran"
    assert all(value > 0 for value in intervals), "an interval is never negative"
    assert sum(intervals) + 1 == Decimal(str(runtime_serial["campaign_seconds"]))
    assert left == right
    assert left["rounds"]["count"] == 3


def test_the_default_rounds_is_one_and_the_record_is_the_certified_one(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """The entry's own default: ``campaign_rounds=1``, and its record carries no ``rounds`` block.

    §14's scope guarantee and the entry's contract: the caller declares the campaign's shape, so a
    fixture-scale campaign that declares nothing runs the certified one-round path — the same record
    the pre-loop entry wrote, and the same call count one round always cost. The two runs pass the
    same declared clock, which is what makes their records comparable byte for byte now that the
    runtime/cost actuals are measured (§16.4: same inputs, same bytes — the clock is an input).
    """
    spec, spec_path = frozen_short_span
    assert signature(run_p2_campaign).parameters["campaign_rounds"].default == 1
    assert DEFAULT_ROUNDS == 1
    assert build_parser().parse_args([]).rounds == DEFAULT_ROUNDS
    from time import monotonic

    assert signature(run_p2_campaign).parameters["clock"].default is monotonic, (
        "the declared clock defaults to the real one (a declared input, not a hidden global)"
    )
    site = _site(tmp_path, tag="site-default")
    default = _run(site, spec, spec_path, campaign_id="P2-TEST-DEFAULT", clock=stub_clock())
    digest = default.record_sha256
    explicit = _run(
        site,
        spec,
        spec_path,
        campaign_id="P2-TEST-DEFAULT",
        campaign_rounds=1,
        clock=stub_clock(),
    )
    assert "rounds" not in default.outcome.record
    assert "rounds" not in explicit.outcome.record
    assert digest is not None
    assert explicit.record_sha256 == digest, "the declared one-round path is the default's own"
    assert default.outcome.execution.counts == explicit.outcome.execution.counts


def test_the_cli_rounds_flag_reaches_the_entry(
    frozen_short_span: FrozenSpec, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--rounds`` is the operator's declaration, and the dry run honours it and prints the block.

    The dry run is the fixture-scale smoke of the very path the real campaign takes, so it is where
    the flag is exercised end to end: with ``--rounds 3`` the output names the three rounds that ran
    and the rule that stopped the campaign; with the default it says the record is the certified
    one-round record instead of printing an empty block. The spec it reads declares a ceiling that
    can pay for three rounds (§16.1: the ceiling is a spec value, and it is hard).
    """
    _spec, spec_path = short_span_spec(tmp_path, max_hypotheses=60)
    argv = [
        "--mode",
        "dry-run",
        "--provider",
        "fake",
        "--spec",
        str(spec_path),
        "--out-dir",
        str(tmp_path / "out"),
        "--rounds",
        "3",
        "--allow-dirty",
    ]
    assert main(argv) == EXIT_OK
    captured = capsys.readouterr().out
    assert "rounds: declared=3 count=3 stop_reason=stopped_family_all_variants_failed" in captured
    assert '"index": 1' in captured
    assert '"index": 3' in captured
    # the plan is printed before the campaign's own numbers, once per round
    assert captured.count("cost plan") == 3
    assert captured.index("round 1 of 3") < captured.index("campaign: proposals=")

    default_argv = [item for item in argv if item not in ("--rounds", "3")]
    assert main(default_argv) == EXIT_OK
    captured = capsys.readouterr().out
    assert "rounds: declared=1 (the one-round path" in captured
    assert captured.count("cost plan") == 1

    # a round count below one is the runner's refusal, surfaced by the CLI as a typed refusal
    refused = [item if item != "3" else "0" for item in argv]
    assert main(refused) == EXIT_REFUSED
    assert "CAMPAIGN_ROUNDS_INVALID" in capsys.readouterr().err
    assert NO_PROGRESS_ROUNDS_K == 2, "the ratified default is stated once, in rounds.py"
    assert ROUNDS_EXHAUSTED == "requested_rounds_completed"


# ------------------------------------------------------- the declared hypothesis ceiling (§16.1)
def test_a_rounds_one_campaign_never_exceeds_the_declared_ceiling(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """§16.1's ruling at the entry, on the certified ``rounds=1`` shape: 6 admitted, 6 refused.

    The scripted proposer's draw is twelve proposals per round; the spec under test declares
    ``search.hypotheses_max = 6``. The round therefore admits the **first six** in the model's
    declared order and refuses the tail: the six refused ones are never reviewed, never evaluated
    and never authorized, the record publishes both numbers with their exact reconciliation
    (``drawn = 6 admitted + 6 refused``), and the campaign's exits classify the refused tail once.
    A ``rounds=1`` campaign carries no ``rounds`` block (the certified record's own discipline), so
    the budget block and the exits are the whole record of the ceiling here.
    """
    spec, spec_path = short_span_spec(tmp_path, max_hypotheses=6)
    result = _run(
        _site(tmp_path, tag="site-ceiling-one"), spec, spec_path, campaign_id="P2-TEST-CEIL-1"
    )
    record = result.outcome.record
    budget = record["budget"]
    assert "rounds" not in record, "a one-round campaign's record is the certified one"
    assert budget["hypothesis_proposals_max"] == 6
    assert budget["hypothesis_proposals_drawn"] == FIXTURE_PROPOSALS == 12
    assert budget["hypothesis_proposals_admitted"] == 6
    assert budget["hypothesis_proposals_refused_by_ceiling"] == 6
    assert (
        budget["hypothesis_proposals_admitted"] + budget["hypothesis_proposals_refused_by_ceiling"]
        == budget["hypothesis_proposals_drawn"]
    ), "the ruling's exact reconciliation"
    assert budget["hypothesis_proposals"] <= 6, "the pipeline's own count can never exceed it"
    exits = record["pipeline_exits"]
    assert exits["hypothesis_ceiling_refused:hypothesis_ceiling_reached"] == 6
    assert sum(exits.values()) == FIXTURE_PROPOSALS, (
        "every drawn proposal is classified exactly once: the admitted ones by the pipeline, the "
        "refused ones by the ceiling"
    )
    # the refused tail was never reviewed: the critic's evidence covers the admitted six only
    assert record["critic"]["reviewed"] == 6
    assert result.outcome.execution.counts.proposals == 6


def test_a_multi_round_campaign_stops_when_its_ceiling_is_full(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """§16.1: the pre-round guard reads the **admitted** totals, so the ceiling is never exceeded.

    Three declared rounds of twelve proposals against a ceiling of 20: round 1 admits 12, round 2
    admits the remaining 8 and refuses 4, and the campaign is then full — so the guard refuses a
    third round (``fixed_budget_reached``) rather than making a proposer call whose admission
    capacity is spent. The per-round rows carry the ruling's numbers and their reconciliation.
    """
    spec, spec_path = short_span_spec(tmp_path, max_hypotheses=20)
    result = _run(
        _site(tmp_path, tag="site-ceiling-many"),
        spec,
        spec_path,
        campaign_id="P2-TEST-CEIL-3",
        campaign_rounds=3,
    )
    record = result.outcome.record
    block = record["rounds"]
    assert block["count"] == 2, "the third round is not authorized: the campaign is full"
    assert block["stop_reason"] == FIXED_BUDGET_REACHED
    rows = block["per_round"]
    assert [row["drawn"] for row in rows] == [12, 12]
    assert [row["admitted"] for row in rows] == [12, 8]
    assert [row["refused_by_ceiling"] for row in rows] == [0, 4]
    assert [row["proposed"] for row in rows] == [row["drawn"] for row in rows]
    for row in rows:
        assert row["drawn"] == row["admitted"] + row["refused_by_ceiling"]
    assert (block["drawn"], block["admitted"], block["refused_by_ceiling"]) == (24, 20, 4)
    assert rows[1]["rejected_per_check"] == {
        "already_represented": 8,
        "hypothesis_ceiling_reached": 4,
    }, (
        "the round's refusals by code: the critic refused all eight admitted proposals (this "
        "fixture scale has no live family left), and the ceiling refused the four it never admitted"
    )
    assert rows[1]["reviewed"] == 8 == rows[1]["admitted"], "the critic reviews the admitted set"
    assert rows[1]["refused"] == 8 == rows[1]["refused_by_ceiling"] + 4, (
        "the two counts are different things: the critic's refusals are within the admitted set"
    )
    budget = record["budget"]
    assert budget["hypothesis_proposals_admitted"] == budget["hypothesis_proposals_max"] == 20
    assert budget["hypothesis_proposals_refused_by_ceiling"] == 4
    assert record["pipeline_exits"]["hypothesis_ceiling_refused:hypothesis_ceiling_reached"] == 4
    # the ceiling was reached by admission, not by evaluation: this fixture campaign evaluates 9
    assert budget["unique_evaluations_used"] < budget["unique_evaluations_max"]
    assert budget["scheduler_ceiling_respected"] is True


def test_the_evaluation_ceiling_is_the_budget_authoritys_own(tmp_path: Path) -> None:
    """§16.1: the 1,000-evaluation ceiling is **not** duplicated here — the authority is hard.

    The declared hypothesis ceiling is a driver rule (it admits and refuses proposals); the
    evaluation ceiling is the budget authority's reservation rule ([G p.28]: "The scheduler refuses
    further evaluations when the budget is exhausted"), and this package adds no second check for
    it. The evidence is the authority itself: with a ceiling of two distinct specifications the
    third authorization refuses with ``BUDGET_CEILING_REACHED``, a duplicate is free, and C1's
    ledger over a real registry reports the spec's own ceiling.
    """
    from aiquant.campaigns.budget import InMemoryBudget, RegistryBudget
    from aiquant.campaigns.errors import CampaignError, CampaignRefusal
    from aiquant.registry.trials import record_campaign
    from aiquant.search.spec import load_search_spec

    memory = InMemoryBudget(ceiling=2)
    memory.authorize("sha256:" + "a" * 64, code_commit=CODE_COMMIT)
    memory.authorize("sha256:" + "a" * 64, code_commit=CODE_COMMIT)  # a duplicate is free
    memory.authorize("sha256:" + "b" * 64, code_commit=CODE_COMMIT)
    with pytest.raises(CampaignError) as refusal:
        memory.authorize("sha256:" + "c" * 64, code_commit=CODE_COMMIT)
    assert refusal.value.code is CampaignRefusal.BUDGET_CEILING_REACHED
    assert "above the ceiling 2" in str(refusal.value)

    _spec, spec_path = short_span_spec(tmp_path, max_hypotheses=20)
    registry = Registry(tmp_path / "budget.sqlite")
    try:
        record_campaign(registry, campaign_id="P2-TEST-BUDGET", code_commit=CODE_COMMIT)
        ledger = RegistryBudget.open(registry, "P2-TEST-BUDGET", load_search_spec(spec_path))
        assert ledger.ceiling == 1000, "the ceiling is the spec's own value, never an argument"
        ledger.authorize("sha256:" + "a" * 64, code_commit=CODE_COMMIT)
        assert ledger.authorized == 1
    finally:
        registry.close()
