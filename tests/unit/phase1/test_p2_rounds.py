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
"""

from __future__ import annotations

from inspect import signature
from pathlib import Path
from typing import Any

import pytest

from aiquant.campaigns.phases import drawn_site
from aiquant.campaigns.rounds import (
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
#: The fixture-scale campaign's own arithmetic (measured): twelve proposals, nine evaluations, no
#: survivor past the feasibility screen.
FIXTURE_PROPOSALS = 12
FIXTURE_EVALUATED = 9
FIXTURE_UNIQUE = 9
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
) -> Any:
    """One fixture-scale P2 campaign through the entry (the tests' single call site)."""
    limits = ProposalLimits.from_spec(spec)
    summary = fixture_scale_summary(site, spec, limits)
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
    )


# ------------------------------------------------------------------ the loop at the entry's surface
def test_the_entry_runs_the_declared_rounds_and_names_the_family_stop(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """Three declared rounds: the loop runs them, the critic threads, the reason names the rule.

    At fixture scale round 1's twelve candidates all fail the feasibility screen, so every family is
    stopped and no later round can progress on the model's identical draw: the campaign's reason is
    the **family stop**, the rounds that ran are recorded one by one, and the campaign's totals stay
    round 1's (12 proposals, 9 unique evaluations) — a multi-round campaign is one campaign.
    """
    spec, spec_path = frozen_short_span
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
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """One registry row, one campaign's attempts, and PD36's like-for-like count across rounds.

    The registry's headline N is the count of **distinct** canonical hashes that ran (PD36,
    [G p.26]): three rounds must reconcile exactly as one did, with the round-2/3 refusals leaving
    no attempt row of their own and no new evaluation (the family stop refuses before the pipeline,
    and the critic's refusal never reaches it).
    """
    spec, spec_path = frozen_short_span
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
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """[G p.28]/PD55: no mid-campaign feedback — every round's proposer call sends the same request.

    The three proposer calls of a three-round campaign carry byte-identical prompts and the same
    declared seed, so the round-to-round variation can only be the model's own sampling (D150: both
    measured endpoints are seed-non-reproducible, which is why each call is recorded). The critic's
    calls, by contrast, carry the selection history the round starts with — the state that makes a
    later round's re-proposal a refusal.
    """
    spec, spec_path = frozen_short_span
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
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """§14/[G p.29]: the priced plan of a round is printed **before** that round's proposer call.

    Three rounds, three plan blocks, each naming its round and what the budget authority has
    authorized before it — so an operator watching a multi-hour run sees the licence to spend before
    it is spent, and the round's own bound (the proposer's attempt cap and the round's reviews) is
    the printed one rather than a whole-campaign estimate.
    """
    spec, spec_path = frozen_short_span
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
    assert markers[1].startswith("round 2 of 3: authorized=9/1000")
    assert markers[2].startswith("round 3 of 3: authorized=9/1000")
    # every plan prices the proposer's attempt cap and the round's reviews, and the critic's line
    # carries the reviews a round can make (the hypothesis ceiling times its re-ask cap) with its
    # prompt bytes unknown until the proposals exist: a bound, never a sentence it cannot stand
    from tests.unit.campaigns.support import frozen_fixture_spec

    from aiquant.phase1.campaign import CRITIC_ATTEMPTS, PROPOSER_ATTEMPTS

    ceiling = int(frozen_fixture_spec().value("search.hypotheses_max"))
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
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """[G p.32]'s parallelism contract holds for a multi-round campaign: the same records.

    The fork pool takes the rounds' evaluation batches while every ledger, budget and critic write
    stays in the parent, in declared order; the two runs' records differ only in the workers block
    that must report how each actually ran (a requested parallelism is never reported as used).
    """
    spec, spec_path = frozen_short_span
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
        )
        records[label] = dict(result.outcome.record)
        executions[label] = result.outcome.execution
    pooled = executions["pool"]
    serial = executions["serial"]
    assert pooled.workers == 2
    assert pooled.workers_mode == "fork_pool"
    assert pooled.workers_reason is None
    assert serial.workers == 1
    assert serial.workers_mode == "serial"
    assert serial.workers_reason == "worker_cap_is_one"
    assert records["serial"]["workers"] != records["pool"]["workers"]
    left = {key: value for key, value in records["serial"].items() if key != "workers"}
    right = {key: value for key, value in records["pool"].items() if key != "workers"}
    assert left == right
    assert left["rounds"]["count"] == 3


def test_the_default_rounds_is_one_and_the_record_is_the_certified_one(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """The entry's own default: ``campaign_rounds=1``, and its record carries no ``rounds`` block.

    §14's scope guarantee and the entry's contract: the caller declares the campaign's shape, so a
    fixture-scale campaign that declares nothing runs the certified one-round path — the same record
    the pre-loop entry wrote, and the same call count one round always cost.
    """
    spec, spec_path = frozen_short_span
    assert signature(run_p2_campaign).parameters["campaign_rounds"].default == 1
    assert DEFAULT_ROUNDS == 1
    assert build_parser().parse_args([]).rounds == DEFAULT_ROUNDS
    site = _site(tmp_path, tag="site-default")
    default = _run(site, spec, spec_path, campaign_id="P2-TEST-DEFAULT")
    digest = default.record_sha256
    explicit = _run(site, spec, spec_path, campaign_id="P2-TEST-DEFAULT", campaign_rounds=1)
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
    one-round record instead of printing an empty block.
    """
    _spec, spec_path = frozen_short_span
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
