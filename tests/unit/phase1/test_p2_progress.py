"""The evaluation batches' progress lines: evidence for the operator, never a record field.

Authority: ``specs/p2_design.md`` §19.4. A real campaign's round is minutes to hours of walking with
no line between its reviews and its round summary — the measured P1-REAL-0009 round was killed after
three hours with no visible progress — so every evaluation batch now reports one line through the
sink the caller already passes (the CLI's own stdout): the stage it belongs to, its size, the mode
and worker count it **actually** ran with and its measured wall seconds.

The two properties this module pins are the ones that make it safe:

* the line is a *complete* description of what ran — the stage (``evaluation`` / ``cost_scenario`` /
  ``neighborhood_slot``), the batch size, the real mode and the measured seconds, or ``unmeasured``
  when the campaign declared no clock (never a zero, [G p.7]);
* it is **not** part of any artefact: the same campaign with and without a sink writes the
  byte-identical record, which is why the certified digests are untouched by this change.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from p2_support import short_span_spec, stub_clock, synthetic_site

from aiquant.campaigns.runner import CampaignSettings
from aiquant.phase1.campaign import P2CampaignConfig, discovery_summary, run_p2_campaign
from aiquant.search.dsl import load_limits
from aiquant.search.proposer.prompt import ProposalLimits
from aiquant.search.proposer.providers import FakeProvider
from aiquant.search.spec import SearchSpec
from aiquant.search.stats.spec import load_c4_parameters

CODE_COMMIT = "0" * 39 + "a"
SEED = 20261016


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


def _setup(tmp_path: Path) -> tuple[SearchSpec, Path, Any, Any]:
    """The declared fixture scenario this module's campaigns run on (built once per test).

    The span is the one the neighborhood suite uses: candidates pass the feasibility screen, so the
    campaign runs its PD42 cost scenarios and its PD52 neighborhood slots — the three stages whose
    batches must each report a line. The site, the spec and the summary are built once and shared by
    every run of a test, so two runs differ **only** in the sink they are given (the record's own
    bytes carry the world root and the spec path, so two separate sites would not be comparable).
    """
    spec, spec_path = short_span_spec(tmp_path, first_day="2020-03-01", last_day="2020-04-20")
    site, panel, _fixture, _root = synthetic_site(tmp_path, spec=spec, spec_path=spec_path)
    summary = discovery_summary(
        spec=spec,
        accounting=panel.accounting,
        world_id=site.world_id,
        limits=ProposalLimits.from_spec(spec),
    )
    return spec, spec_path, site, summary


def _run(
    spec: SearchSpec,
    spec_path: Path,
    site: Any,
    summary: Any,
    *,
    cost_log: Any = None,
    campaign_id: str = "P2-TEST-PROGRESS-0001",
    workers: int = 1,
) -> Any:
    """One fixture-scale campaign through the entry (the tests' single call site)."""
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
        clock=stub_clock(),
        workers=workers,
    )


def _fields(line: str) -> dict[str, str]:
    """One progress line as its ``key=value`` mapping (its own shape, asserted here)."""
    prefix = "progress: "
    assert line.startswith(prefix), line
    fields: dict[str, str] = {}
    for token in line[len(prefix) :].split(" "):
        key, _, value = token.partition("=")
        assert key, line
        assert value, line
        fields[key] = value
    return fields


def test_every_stage_reports_one_progress_line_per_batch(tmp_path: Path) -> None:
    """A campaign that runs all three stages reports all three, with the mode it really used."""
    spec, spec_path, site, summary = _setup(tmp_path)
    lines: list[str] = []
    result = _run(spec, spec_path, site, summary, cost_log=lines.append)
    progress = [line for line in lines if line.startswith("progress: ")]
    assert progress, "a campaign with a log sink reports its batches"
    parsed = [_fields(line) for line in progress]
    stages = [fields["stage"] for fields in parsed]
    assert set(stages) == {"evaluation", "cost_scenario", "neighborhood_slot"}, stages
    assert stages.count("evaluation") >= 1
    assert stages.count("cost_scenario") == 1, "the PD42 scenarios are one batch"
    assert stages.count("neighborhood_slot") >= 1
    for fields in parsed:
        assert int(fields["batch"]) >= 1, "an empty batch is not a batch of evaluations"
        assert fields["mode"] in {"serial", "fork_pool"}
        assert int(fields["workers"]) >= 1
        # the real mode: the fixture-scale runs declare no workers, so the serial path's own reason
        # travels with the line (never a requested parallelism dressed up as an exercised one)
        if fields["mode"] == "serial":
            assert fields["reason"] == "worker_cap_is_one"
            assert fields["workers"] == "1"
        # the declared stub clock makes the measurement a declared input, and it is a measurement
        assert float(fields["seconds"]) >= 0
    # the batch sizes describe the work that ran: the PD42 cost stage walks two scenarios for every
    # screen-passing candidate, and the 1x batches are the specifications this round walked
    cost = next(fields for fields in parsed if fields["stage"] == "cost_scenario")
    assert int(cost["batch"]) % 2 == 0
    execution = result.outcome.execution
    passing = [c for c in execution.candidates if c.feasibility and c.feasibility.passed]
    assert int(cost["batch"]) == 2 * len(passing)
    evaluation = [fields for fields in parsed if fields["stage"] == "evaluation"]
    evaluated = [
        c for c in execution.candidates if c.evaluation is not None and c.duplicate_of is None
    ]
    assert sum(int(fields["batch"]) for fields in evaluation) == (
        len(evaluated) + execution.counts.evaluations_failed
    )


def test_a_campaign_with_no_clock_says_unmeasured_and_never_a_zero(tmp_path: Path) -> None:
    """Without a declared clock the line is honest: ``unmeasured``, not a measured zero."""
    from aiquant.campaigns.pipeline import _report_batch

    lines: list[str] = []
    _report_batch(
        lines.append,
        stage="evaluation",
        size=3,
        workers=1,
        reason="worker_cap_is_one",
        seconds=None,
    )
    assert lines == [
        "progress: stage=evaluation batch=3 mode=serial workers=1 seconds=unmeasured "
        "reason=worker_cap_is_one"
    ]
    # nothing to report is not a line: no sink, and no empty batch
    silence: list[str] = []
    _report_batch(None, stage="evaluation", size=2, workers=1, reason=None, seconds=1.0)
    _report_batch(silence.append, stage="evaluation", size=0, workers=1, reason=None, seconds=1.0)
    _report_batch(silence.append, stage="evaluation", size=2, workers=4, reason=None, seconds=2.5)
    assert silence == ["progress: stage=evaluation batch=2 mode=fork_pool workers=4 seconds=2.500"]


def test_the_shared_panel_path_names_itself_in_every_stage(tmp_path: Path) -> None:
    """The 1x, cost-scenario and neighborhood-slot batches all report the shared-panel mode.

    The campaign actually uses the memory-safe path (one shared block, day chunks in spawned
    workers) for every evaluation the pipeline runs, not only the first stage. The lines are
    evidence of what ran: mode ``shared_panel_day_chunks``, the actual chunk count, no reason.
    """
    spec, spec_path, site, summary = _setup(tmp_path)
    lines: list[str] = []
    result = _run(spec, spec_path, site, summary, cost_log=lines.append, workers=2)
    progress = [_fields(line) for line in lines if line.startswith("progress: ")]
    stages = {fields["stage"] for fields in progress}
    assert stages == {"evaluation", "cost_scenario", "neighborhood_slot"}, stages
    for fields in progress:
        assert fields["mode"] == "shared_panel_day_chunks"
        assert fields["workers"] == "2"
        assert "reason" not in fields
    execution = result.outcome.execution
    assert execution.workers_mode == "shared_panel_day_chunks"
    assert execution.workers_reason is None


def test_the_progress_sink_does_not_move_a_single_record_byte(tmp_path: Path) -> None:
    """The sink is evidence, not state: the record's digest is the same with it and without it.

    Both runs pass the same declared clock (the runtime/cost actuals are measurements, so two runs
    agree because their inputs do), so the comparison is the record's own bytes — the property the
    pinned certified digests depend on.
    """
    spec, spec_path, site, summary = _setup(tmp_path)
    logged_lines: list[str] = []
    silent = _run(spec, spec_path, site, summary)
    logged = _run(spec, spec_path, site, summary, cost_log=logged_lines.append)
    assert [line for line in logged_lines if line.startswith("progress: ")]
    assert silent.record_sha256 is not None
    assert logged.record_sha256 == silent.record_sha256
    assert logged.outcome.execution.counts == silent.outcome.execution.counts
    assert (
        logged.outcome.execution.evaluation_seconds == silent.outcome.execution.evaluation_seconds
    )


@pytest.mark.parametrize("stage", ["evaluation", "cost_scenario", "neighborhood_slot"])
def test_the_line_names_the_stage_the_batch_belongs_to(stage: str) -> None:
    """Each stage's own name travels with its batch (the operator's map of a long campaign)."""
    from aiquant.campaigns.pipeline import _report_batch

    lines: list[str] = []
    _report_batch(lines.append, stage=stage, size=9, workers=4, reason=None, seconds=12.5)
    fields = _fields(lines[0])
    assert fields["stage"] == stage
    assert fields["batch"] == "9"
    assert fields["mode"] == "fork_pool"
    assert fields["workers"] == "4"
    assert fields["seconds"] == "12.500"
    assert "reason" not in fields
