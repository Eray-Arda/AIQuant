"""§15: cross-campaign evaluation reuse — the option, the guard, the record, the certified default.

Design: ``specs/p2_design.md`` §15. The measured defect this package closes is in the real Phase-1
chain: ``P1-REAL-0006-A0001`` and ``P1-REAL-0007-A0001`` share the canonical hash ``73dd25ad654d…``,
both carry a return vector, both recorded ``evaluation_reused = 0``, and their two campaigns'
receipts carry identical snapshot ids, release ids, spec digest, ``world_id`` and ``world_hash`` —
the same compiled specification, re-walked in a second campaign at the same inputs, buying the
deterministic same outcome again ([G p.26] "Exact duplicates can reuse a cached evaluation, but
every attempt remains in the log"; [G p.28] "Reopening the family is a new campaign with inherited
selection history"; PD36's like-for-like counting, whose headline N is unique evaluated
specifications).

The scenarios below are the measured fixture arithmetic, never an assumption about it: the fixture's
proposer set is the four [G p.28] start-list families x their declared windows, nine of the twelve
variants are executable by the evaluator's decision panel (the ``past_funding_interaction`` family
reads ``past_funding_sum``, outside the panel's fields, and is refused before any evaluation), and a
12-proposal campaign therefore evaluates nine candidates plus its survivors' neighborhood slots.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from p2_support import stub_clock

from aiquant.campaigns import pipeline as pipeline_module
from aiquant.campaigns.budget import RegistryBudget
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.pipeline import READABLE_FIELDS, CandidateOutcome
from aiquant.campaigns.proposer import FAMILY_NAMES, declared_variants
from aiquant.campaigns.runner import NO_PRIOR_EVALUATION_MATCHED, CampaignSettings, run_campaign
from aiquant.phase1.campaign import (
    P2CampaignConfig,
    P2CampaignResult,
    campaign_identity,
    campaign_receipt,
    discovery_summary,
    open_registry,
    register_campaign,
    run_p2_campaign,
    write_campaign_receipt,
)
from aiquant.phase1.cli import EXIT_OK, EXIT_REFUSED, build_parser, main
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import counts as registry_counts
from aiquant.search.dsl import compile_source, load_limits
from aiquant.search.proposer.prompt import ProposalLimits
from aiquant.search.proposer.providers import FakeProvider
from aiquant.search.spec import SearchSpec
from aiquant.search.stats.spec import load_c4_parameters

#: The repository root, resolved from this file (the committed lock file the receipt pins).
REPO = Path(__file__).resolve().parents[3]
CODE_COMMIT = "0" * 39 + "a"
SEED = 20261016
FIRST_DAY = "2020-01-01"
LAST_DAY = "2020-01-10"
#: The measured fixture counts (the same arithmetic the C6 fixture campaign's own tests pin): a
#: 12-proposal round, **all twelve** proposals executable by the decision panel (the funding panel
#: made the three ``past_funding_sum`` variants readable, D174; the pre-panel count was 9).
FIXTURE_PROPOSALS = 12
FIXTURE_EXECUTABLE = 12


def _settings(spec: SearchSpec, spec_path: Path) -> CampaignSettings:
    """The frozen settings of the fixture spec (the package's own construction, never a stub)."""
    return CampaignSettings.from_spec(
        spec,
        spec_path=str(spec_path),
        code_commit=CODE_COMMIT,
        limits=load_limits(spec_path),
        parameters=load_c4_parameters(spec_path),
        scale="fixture",
    )


def _site(tmp: Path, spec: SearchSpec, spec_path: Path, *, campaign_id: str, fixture: Any) -> Any:
    """A declared fixture site over the synthetic panel built from a given input set.

    The input set is generated **once per fixture tape** and shared by every site over it: the
    generator writes zip archives, whose entries carry a write timestamp, so regenerating the same
    span produces different bytes — and this package's whole subject is two campaigns over one tape
    (their identity is the *content* the receipts pin: the same files, the same tables).
    """
    from p2_support import synthetic_site

    tmp.mkdir(parents=True, exist_ok=True)
    site, panel, _fixture, _root = synthetic_site(
        tmp, spec=spec, spec_path=spec_path, campaign_id=campaign_id, fixture=fixture
    )
    return site, panel


def _tape(work: Path, spec: SearchSpec, *, symbols: tuple[str, ...] | None = None) -> Any:
    """The fixture's generated input set (one tape: PB2-shaped ledger + PB1-shaped manifests)."""
    from p2_support import FIXTURE_SYMBOLS, synthetic_sources

    return synthetic_sources(
        work / "inputs",
        first_day=date.fromisoformat(str(spec.value("partition.first_discovery_date"))),
        last_day=date.fromisoformat(str(spec.value("partition.discovery_end"))),
        symbols=FIXTURE_SYMBOLS if symbols is None else symbols,
    )


def _summary(spec: SearchSpec, panel: Any, site: Any) -> Any:
    """The discovery-only summary the proposer is given (the entry's own builder)."""
    return discovery_summary(
        spec=spec,
        accounting=panel.accounting,
        world_id=site.world_id,
        limits=ProposalLimits.from_spec(spec),
    )


def _campaign(
    registry: Registry,
    site: Any,
    settings: CampaignSettings,
    summary: Any,
    tmp: Path,
    *,
    campaign_id: str,
    reuse: bool,
    workers: int = 1,
    rounds: int = 1,
    clock: Any = None,
) -> P2CampaignResult:
    """One recorded fixture campaign through the phase-1 entry, **with its receipt**.

    The receipt is the caller's half of the [G p.26] record — the CLI writes it after the campaign
    (``run_p2_campaign`` deliberately does not: the entry is driven by callers that own the lock
    file and the calendar label) — and it is also the artefact the reuse guard reads: a prior
    campaign without one proves no input identity, so it is not a reuse target. A fixture that
    wants a reuse target must therefore write it, exactly as the command does.
    """
    result = run_p2_campaign(
        settings=settings,
        site=site,
        config=P2CampaignConfig(
            campaign_id=campaign_id,
            seed=SEED,
            expected_block="phase1",
            calendar_version="fixture-scale",
        ),
        provider=FakeProvider(),
        summary=summary,
        registry=registry,
        arrays_root=tmp / f"arrays-{campaign_id}",
        workers=workers,
        campaign_rounds=rounds,
        reuse_prior_evaluations=reuse,
        **({} if clock is None else {"clock": clock}),
    )
    receipt = campaign_receipt(
        campaign_id=campaign_id,
        site=site,
        spec=settings.spec,
        spec_path=settings.spec_path,
        code_commit=settings.code_commit,
        uv_lock_path=REPO / "uv.lock",
        calendar_version="fixture-scale",
    )
    write_campaign_receipt(registry, receipt, code_commit=settings.code_commit)
    return result


def _executable_declared_digests(spec: SearchSpec, spec_path: Path) -> tuple[str, ...]:
    """The canonical hashes of the declared start-list variants this evaluator can execute.

    The fake provider's proposals are the declared variants of the [G p.28] start-list families
    (``aiquant.campaigns.proposer.declared_variants``: one variant per declared window), so a
    campaign's proposal set is exactly these sources. The variants whose dependency graph reads a
    field outside the decision panel are the ones the C6-R10 check refuses before any evaluation;
    the rest are the specifications a campaign of this fixture really draws. Compiled with the
    campaign's own limits, so this set is the pipeline's own, never a restatement of it.
    """
    limits = load_limits(spec_path)
    digests: list[str] = []
    for family in FAMILY_NAMES:
        for variant in declared_variants(family):
            program = compile_source(variant.source, limits=limits)
            if not set(program.dependency_graph.field_ids) - READABLE_FIELDS:
                digests.append(program.canonical_hash)
    return tuple(sorted(digests))


def _rows(registry: Registry, campaign_id: str) -> list[dict[str, Any]]:
    """One campaign's attempt rows, with the wall-clock column projected out."""
    return [
        dict(row)
        for row in registry._conn.execute(
            "SELECT attempt_id, trial_id, canonical_hash, outcome, return_vector, "
            "evaluation_reused, reuses_evaluation_of, inputs_changed, predecessor_canonical_hash "
            "FROM trial_attempt WHERE campaign_id = ? ORDER BY attempt_id",
            (campaign_id,),
        )
    ]


def _states(registry: Registry, attempt_id: str) -> tuple[str, ...]:
    """One attempt's lifecycle, in the order the parent wrote it."""
    return tuple(
        str(row[0])
        for row in registry._conn.execute(
            "SELECT to_state FROM event WHERE entity_type = 'attempt' AND entity_id = ? "
            "ORDER BY event_id",
            (attempt_id,),
        )
    )


def _bare(canonical_hash: str) -> str:
    """The 64-hex form C1's columns store (the pipeline writes ``sha256:`` in its own objects)."""
    return canonical_hash.removeprefix("sha256:")


def _counting_evaluate(monkeypatch: pytest.MonkeyPatch, calls: list[str]) -> None:
    """Patch the evaluator with a counting wrapper (proves a walk did or did not happen)."""
    real = pipeline_module._evaluate

    def counting(
        request: Any,
        program: Any,
        *,
        multiplier: int,
        cost_model: Any,
        declared_parameters: object = (),
        shared_panel: object = None,
        day_chunks: int = 1,
    ) -> Any:
        calls.append(program.canonical_hash)
        return real(
            request,
            program,
            multiplier=multiplier,
            cost_model=cost_model,
            declared_parameters=declared_parameters,
            shared_panel=shared_panel,
            day_chunks=day_chunks,
        )

    monkeypatch.setattr(pipeline_module, "_evaluate", counting)


def _failing_evaluate(monkeypatch: pytest.MonkeyPatch, digest: str) -> None:
    """Patch the evaluator to raise for one specification's 1x walk (a genuine failed attempt).

    The refusal is keyed on the **compiled program's** canonical hash, never on a call counter: a
    call counter is parent-local, and under the fork pool every worker would see its own first
    call — so a counter-based patch would make the serial and the pool campaign different
    experiments (and this package must not introduce that).
    """
    real = pipeline_module._evaluate

    def failing(
        request: Any,
        program: Any,
        *,
        multiplier: int,
        cost_model: Any,
        declared_parameters: object = (),
        shared_panel: object = None,
        day_chunks: int = 1,
    ) -> Any:
        if program.canonical_hash == digest and multiplier == 1:
            raise KeyError("binance_usdm:DASHUSDT")
        return real(
            request,
            program,
            multiplier=multiplier,
            cost_model=cost_model,
            declared_parameters=declared_parameters,
            shared_panel=shared_panel,
            day_chunks=day_chunks,
        )

    monkeypatch.setattr(pipeline_module, "_evaluate", failing)


def _fixture(tmp_path: Path, *, last_day: str = LAST_DAY) -> tuple[Any, ...]:
    """One fixture tape: the short-span spec, its file and the generated input set under it."""
    from p2_support import short_span_spec

    work = tmp_path / "tape"
    work.mkdir(parents=True, exist_ok=True)
    spec, spec_path = short_span_spec(work, first_day=FIRST_DAY, last_day=last_day)
    return spec, spec_path, _tape(work, spec)


def _site_on(
    tape: Any,
    tmp: Path,
    spec: SearchSpec,
    spec_path: Path,
    *,
    campaign_id: str,
) -> tuple[Any, Any]:
    """One campaign's own site (its own world directory) over the fixture's one tape."""
    return _site(tmp / "site", spec, spec_path, campaign_id=campaign_id, fixture=tape)


# --------------------------------------------------------------- the historical case (the defect)
def test_a_prior_campaigns_evaluation_is_reused_and_never_walked_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second campaign records ``duplicate``/``evaluation_reused = 1`` and calls no evaluator.

    This is P1-REAL-0006/0007 as a fixture: two campaigns over one registry, the same compiled
    specifications, one shared input identity — two distinct sites (their own world directories),
    both built from one generated tape, because the identity is the inputs' **content** and not a
    directory. The first campaign declares the option with nothing prior (the block says so with
    its reason); the second reuses all nine specifications its evaluator can execute — the same
    nine the first campaign evaluated — and the patched evaluator records **zero** calls.
    """
    spec, spec_path, tape = _fixture(tmp_path)
    site_a, panel_a = _site_on(tape, tmp_path / "a", spec, spec_path, campaign_id="P2-REUSE-A")
    site_b, panel_b = _site_on(tape, tmp_path / "b", spec, spec_path, campaign_id="P2-REUSE-B")
    identity_a = campaign_identity(site=site_a, spec=spec, spec_path=str(spec_path))
    identity_b = campaign_identity(site=site_b, spec=spec, spec_path=str(spec_path))
    assert identity_b.matches(identity_a), "the two campaigns must share their inputs"
    executable = _executable_declared_digests(spec, spec_path)
    assert len(executable) == FIXTURE_EXECUTABLE
    # the same nine in C1's stored form (the registry columns are the bare 64-hex digest)
    declared = {_bare(digest) for digest in executable}
    settings = _settings(spec, spec_path)
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-REUSE-A", code_commit=CODE_COMMIT)
        first = _campaign(
            registry,
            site_a,
            settings,
            _summary(spec, panel_a, site_a),
            tmp_path,
            campaign_id="P2-REUSE-A",
            reuse=True,
        )
        # the first campaign's rows: the nine executable variants all own a return vector (whatever
        # the screens later decided about each of them — the reuse memory's own predicate)
        rows_a = _rows(registry, "P2-REUSE-A")
        evaluated_a = {
            _bare(str(row["canonical_hash"])) for row in rows_a if row["return_vector"] == 1
        }
        assert declared <= evaluated_a
        # nothing matched: the declaration's block carries the count AND its reason
        assert first.outcome.record["reuse"]["evaluations_reused"] == 0
        assert first.outcome.record["reuse"]["reason"] == NO_PRIOR_EVALUATION_MATCHED
        assert first.outcome.record["reuse"]["reused"] == []
        # ... and with nothing prior to resolve against, the option evaluates exactly as the
        # certified path does: the nine executable candidates completed, each charged to the budget
        assert first.outcome.execution.counts.evaluations_completed == FIXTURE_EXECUTABLE
        assert first.outcome.execution.counts.evaluations_failed == 0
        assert first.unique_evaluations_used > FIXTURE_EXECUTABLE  # plus its neighborhoods
        assert first.budget_authorized == first.unique_evaluations_used

        register_campaign(registry, campaign_id="P2-REUSE-B", code_commit=CODE_COMMIT)
        calls: list[str] = []
        _counting_evaluate(monkeypatch, calls)
        second = _campaign(
            registry,
            site_b,
            settings,
            _summary(spec, panel_b, site_b),
            tmp_path,
            campaign_id="P2-REUSE-B",
            reuse=True,
        )
        rows_b = _rows(registry, "P2-REUSE-B")
        published_b = registry_counts(registry, "P2-REUSE-B")
        ledger_b = RegistryBudget.open(registry, "P2-REUSE-B", spec)
        # the budget authority's own counters and every duplicate's lifecycle, read while the
        # registry is open ([G p.26]: no run is claimed, nothing is charged)
        counters_b = (
            ledger_b.ledger.used,
            ledger_b.ledger.authorized,
            ledger_b.ledger.pending,
            ledger_b.ledger.remaining,
        )
        ceiling_b = ledger_b.ledger.ceiling
        states_b = {
            str(row["attempt_id"]): _states(registry, str(row["attempt_id"])) for row in rows_b
        }
        # the first campaign's ledger is untouched (append-only, and nothing rewrote it)
        assert _rows(registry, "P2-REUSE-A") == rows_a
    finally:
        registry.close()

    # the evaluator was never called for the second campaign: no walk at all
    assert calls == []
    duplicates = [row for row in rows_b if row["outcome"] == "duplicate"]
    assert len(duplicates) == FIXTURE_EXECUTABLE
    assert {_bare(str(row["canonical_hash"])) for row in duplicates} == declared
    prior_trial_ids = {
        _bare(str(row["canonical_hash"])): str(row["trial_id"])
        for row in rows_a
        if row["trial_id"] is not None
    }
    for row in duplicates:
        digest = _bare(str(row["canonical_hash"]))
        assert row["evaluation_reused"] == 1
        assert row["return_vector"] == 0, "a reused evaluation is not this attempt's own vector"
        # [G p.26]'s identity link: the reuse names the prior evaluated attempt's own trial id
        assert row["reuses_evaluation_of"] == prior_trial_ids[digest]
        assert row["reuses_evaluation_of"] == f"TR-{digest[:16]}"
        assert row["inputs_changed"] is None
        assert row["predecessor_canonical_hash"] is None
        # [G p.26]'s state vocabulary: a duplicate never claims a run
        assert states_b[str(row["attempt_id"])] == ("proposed", "duplicate")
    # the campaign bought nothing: no unique evaluation, no authorization, no array, no survivor
    counts = second.outcome.execution.counts
    assert counts.proposals == FIXTURE_PROPOSALS
    assert counts.attempts_logged == FIXTURE_PROPOSALS
    assert counts.duplicate_attempts == FIXTURE_EXECUTABLE
    assert counts.distinct_specifications == FIXTURE_PROPOSALS - FIXTURE_EXECUTABLE
    assert counts.evaluations_attempted == 0
    assert counts.evaluations_completed == 0
    assert counts.evaluations_failed == 0
    assert counts.unique_evaluations_used == 0
    assert second.unique_evaluations_used == 0
    assert second.budget_authorized == 0
    assert second.registry is not None
    assert second.registry.array_pointers == 0
    assert second.exits["duplicate:reused_an_evaluated_specification"] == FIXTURE_EXECUTABLE
    assert second.outcome.execution.frozen_candidates == ()
    # C1's budget authority's own counters: the reservation log and the run set both say zero, and
    # the whole ceiling is still releasable (a reuse buys nothing, so it charges nothing)
    assert counters_b == (0, 0, 0, ceiling_b)
    assert ceiling_b > 0
    # PD36's like-for-like accounting: the registry's own count is the runner's zero
    assert published_b.unique_evaluated_specifications == 0
    assert published_b.evaluation_runs == 0
    assert published_b.attempts == FIXTURE_PROPOSALS
    # the record's declared block names every reuse and the campaign it came from
    block = second.outcome.record["reuse"]
    assert block["declared"] is True
    assert block["evaluations_reused"] == FIXTURE_EXECUTABLE
    assert block["reason"] is None
    assert {row["trial_id"] for row in block["reused"]} == {
        prior_trial_ids[digest] for digest in declared
    }
    assert {row["prior_campaign_id"] for row in block["reused"]} == {"P2-REUSE-A"}
    assert {str(row["prior_attempt_id"]) for row in block["reused"]} <= {
        str(row["attempt_id"]) for row in rows_a
    }


def test_the_option_with_nothing_prior_changes_nothing_in_a_multi_round_campaign(
    tmp_path: Path,
) -> None:
    """The option is inert without prior evaluations: a two-round campaign is the same campaign.

    Two registries (one per declaration), the same tape, the same campaign id and the same declared
    two rounds: the records differ in exactly one key — the declared ``reuse`` block, which reports
    zero reuses with its reason and the resolver's own miss breakdown (§16.5) — and the counts, the
    per-round rows and the registry's own ledger are identical. Cross-campaign seeding must not
    touch the within-campaign path. Both runs pass a declared stub clock, so the measured
    runtime/cost block is identical too (§16.4).
    """
    spec, spec_path, tape = _fixture(tmp_path)
    site_off, panel_off = _site_on(tape, tmp_path / "off", spec, spec_path, campaign_id="P2-MR")
    site_on, panel_on = _site_on(tape, tmp_path / "on", spec, spec_path, campaign_id="P2-MR")
    settings = _settings(spec, spec_path)
    outcomes: dict[str, Any] = {}
    views: dict[str, Any] = {}
    for label, site, panel, reuse in (
        ("off", site_off, panel_off, False),
        ("on", site_on, panel_on, True),
    ):
        registry = open_registry(tmp_path / f"{label}.sqlite")
        try:
            register_campaign(registry, campaign_id="P2-MR", code_commit=CODE_COMMIT)
            outcomes[label] = _campaign(
                registry,
                site,
                settings,
                _summary(spec, panel, site),
                tmp_path,
                campaign_id="P2-MR",
                reuse=reuse,
                rounds=2,
                clock=stub_clock(),
            )
            views[label] = _registry_view(registry, "P2-MR")
        finally:
            registry.close()
    record_off = dict(outcomes["off"].outcome.record)
    record_on = dict(outcomes["on"].outcome.record)
    assert "reuse" not in record_off
    del record_on["reuse"]
    record_off.pop("world_root")
    record_on.pop("world_root")
    assert json.dumps(record_off, sort_keys=True) == json.dumps(record_on, sort_keys=True)
    assert outcomes["off"].outcome.execution.counts == outcomes["on"].outcome.execution.counts
    assert outcomes["on"].outcome.record["reuse"] == {
        "declared": True,
        "evaluations_reused": 0,
        "reused": [],
        "reason": NO_PRIOR_EVALUATION_MATCHED,
        # §16.5: every resolution missed for the same reason — a new specification. Twelve
        # resolutions, not twenty-four: round 2's proposals were refused by the family stop before
        # the pipeline, so they never reached the resolver (the count is per resolution, and the
        # pipeline's own ledger answers a within-round repeat without consulting the memory)
        "misses": {
            "resolutions": 12,
            "reused": 0,
            "no_prior_attempt_of_this_specification": 12,
            "prior_attempt_at_other_inputs": 0,
            "prior_attempt_not_successfully_evaluated": 0,
        },
    }
    assert views["off"] == views["on"]
    assert outcomes["off"].outcome.execution.counts.unique_evaluations_used > 0


# --------------------------------------------------------------- the input-identity guard (§15)
def test_a_changed_input_identity_evaluates_fresh_and_leaves_the_retry_columns_null(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same specifications, different inputs: no reuse, a fresh walk, and no invented retry link.

    The second campaign is drawn on a **different tape** and the same spec file: the pinned sources
    and the five tables' digests differ (one instrument is renamed), while the spec's canonical hash
    — and so every proposal's canonical hash — is identical. The prior attempts are therefore not
    evidence for this campaign: every drawn specification is evaluated again, the block reports zero
    reuse with its reason, and the budget is charged in full.

    The ``inputs_changed``/``predecessor_canonical_hash`` columns stay **NULL**. That is the frozen
    C1 semantics, measured, not a choice made here: ``AttemptRecord`` refuses ``inputs_changed``
    without a retry predecessor, ``validate_retry`` requires the predecessor to be in ``failed``
    (ours is evaluated), and even against a genuinely failed predecessor the declaration must equal
    ``canonical_hash(retry) != canonical_hash(predecessor)`` — while this case is *the same
    specification* re-drawn at different inputs, so the hash comparison says "unchanged" and the
    declaration would be refused as a contradiction. The controller ruled: leave them NULL and
    escalate rather than invent a semantics (see the package report).
    """
    spec, spec_path, tape_a = _fixture(tmp_path)
    # the second tape renames one instrument: the pinned sources and the five tables' digests all
    # change while the spec **file** (and so its canonical hash) is the same one — the purest form
    # of "same specifications, different inputs", which is the case the guard exists to refuse
    tape_c = _tape(
        tmp_path / "c",
        spec,
        symbols=("AAAUSDT", "BBBUSDT", "CCCUSDT", "EEEUSDT", "GGGUSDT"),
    )
    site_a, panel_a = _site_on(tape_a, tmp_path / "a", spec, spec_path, campaign_id="P2-IDENT-A")
    site_c, panel_c = _site_on(tape_c, tmp_path / "c", spec, spec_path, campaign_id="P2-IDENT-C")
    executable = _executable_declared_digests(spec, spec_path)
    declared = {_bare(digest) for digest in executable}
    identity_a = campaign_identity(site=site_a, spec=spec, spec_path=str(spec_path))
    identity_c = campaign_identity(site=site_c, spec=spec, spec_path=str(spec_path))
    assert identity_c.spec_sha256 == identity_a.spec_sha256  # one specification, one spec file
    assert identity_c.snapshot_ids != identity_a.snapshot_ids, "a different tape"
    assert identity_c.release_ids != identity_a.release_ids, "different release digests"
    assert not identity_c.matches(identity_a), "the guard must have something to refuse"
    settings = _settings(spec, spec_path)
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-IDENT-A", code_commit=CODE_COMMIT)
        _campaign(
            registry,
            site_a,
            settings,
            _summary(spec, panel_a, site_a),
            tmp_path,
            campaign_id="P2-IDENT-A",
            reuse=True,
        )
        prior = {
            _bare(str(row["canonical_hash"]))
            for row in _rows(registry, "P2-IDENT-A")
            if row["return_vector"] == 1
        }
        assert declared <= prior
        register_campaign(registry, campaign_id="P2-IDENT-C", code_commit=CODE_COMMIT)
        calls: list[str] = []
        _counting_evaluate(monkeypatch, calls)
        result = _campaign(
            registry,
            site_c,
            settings,
            _summary(spec, panel_c, site_c),
            tmp_path,
            campaign_id="P2-IDENT-C",
            reuse=True,
        )
        rows_c = _rows(registry, "P2-IDENT-C")
    finally:
        registry.close()
    # the same nine specifications were re-drawn (their proposal rows, never a neighborhood one:
    # the neighborhood attempt ids carry the owner's plus ``-N<slot>``), and every one was walked
    fresh = [
        row
        for row in rows_c
        if _bare(str(row["canonical_hash"])) in declared and "-N" not in str(row["attempt_id"])
    ]
    assert len(fresh) == FIXTURE_EXECUTABLE
    assert all(row["evaluation_reused"] == 0 for row in fresh)
    assert all(row["return_vector"] == 1 for row in fresh)
    assert calls, "a fresh evaluation of a re-drawn specification must walk"
    assert result.outcome.execution.counts.evaluations_completed >= FIXTURE_EXECUTABLE
    # the retry columns stay NULL (the frozen C1 semantics cannot express this case; escalated)
    for row in rows_c:
        assert row["inputs_changed"] is None, row["attempt_id"]
        assert row["predecessor_canonical_hash"] is None, row["attempt_id"]
    # and the reuse block reports the miss with its reason, not a zero without one
    assert result.outcome.record["reuse"]["evaluations_reused"] == 0
    assert result.outcome.record["reuse"]["reason"] == NO_PRIOR_EVALUATION_MATCHED
    # §16.5: the breakdown names the fact the single reason could not — every drawn specification
    # HAS a prior attempt, and every one of them ran at other inputs (the renamed instrument)
    assert result.outcome.record["reuse"]["misses"] == {
        # twelve resolutions, not nine: every drawn specification is asked about before the
        # pre-evaluation field check, so the panel's three inexecutable ones are asked too
        "resolutions": FIXTURE_PROPOSALS,
        "reused": 0,
        "no_prior_attempt_of_this_specification": 0,
        "prior_attempt_at_other_inputs": FIXTURE_PROPOSALS,
        "prior_attempt_not_successfully_evaluated": 0,
    }
    # the budget was charged in full: every walked specification consumed its authorization
    assert result.budget_authorized == result.unique_evaluations_used > 0


def test_a_prior_failed_attempt_does_not_block_the_redraw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only an evaluated attempt seeds a reuse: a prior ``failed`` row is re-drawn and walked.

    The first campaign's first two candidate walks raise (a recorded ``failed`` attempt with no
    return vector — P1-REAL-0005's class-7 shape); the second campaign reuses the **ten** that
    completed (twelve executable variants under the funding panel, D174, minus the two failures; the
    pre-panel count was seven of nine) and evaluates the two that failed again, so an infrastructure
    failure stays re-tryable and the pre-failed specification is never treated as bought evidence.
    """
    spec, spec_path, tape = _fixture(tmp_path)
    site_a, panel_a = _site_on(tape, tmp_path / "a", spec, spec_path, campaign_id="P2-FAIL-A")
    site_b, panel_b = _site_on(tape, tmp_path / "b", spec, spec_path, campaign_id="P2-FAIL-B")
    executable = _executable_declared_digests(spec, spec_path)
    failing = executable[:2]  # deterministic: the two smallest declared hashes
    # both forms: the pipeline's own (``sha256:``, what the evaluator sees) and C1's (the bare hex)
    declared = {_bare(digest) for digest in executable}
    bare_failing = {_bare(digest) for digest in failing}
    settings = _settings(spec, spec_path)
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-FAIL-A", code_commit=CODE_COMMIT)
        for digest in failing:
            _failing_evaluate(monkeypatch, digest)
        first = _campaign(
            registry,
            site_a,
            settings,
            _summary(spec, panel_a, site_a),
            tmp_path,
            campaign_id="P2-FAIL-A",
            reuse=True,
        )
        rows_a = _rows(registry, "P2-FAIL-A")
        failed_a = {
            _bare(str(row["canonical_hash"])) for row in rows_a if row["outcome"] == "failed"
        }
        evaluated_a = {
            _bare(str(row["canonical_hash"])) for row in rows_a if row["return_vector"] == 1
        }
        assert bare_failing <= failed_a
        assert bare_failing.isdisjoint(evaluated_a)
        assert first.outcome.execution.counts.evaluations_failed >= len(failing)
        # the infrastructure defect is over: the same walk now completes (the whole point of the
        # redraw), so the second campaign runs without the patch the first one had
        monkeypatch.undo()
        register_campaign(registry, campaign_id="P2-FAIL-B", code_commit=CODE_COMMIT)
        second = _campaign(
            registry,
            site_b,
            settings,
            _summary(spec, panel_b, site_b),
            tmp_path,
            campaign_id="P2-FAIL-B",
            reuse=True,
        )
        rows_b = _rows(registry, "P2-FAIL-B")
        states_b = {
            str(row["attempt_id"]): _states(registry, str(row["attempt_id"])) for row in rows_b
        }
    finally:
        registry.close()
    # the second campaign's **proposal** rows of the declared set (a neighborhood row can carry a
    # declared digest too: PD52's slots are window-shifted variants of the same families, so the
    # attempt id is what says which construct a row belongs to)
    candidate_b = {
        _bare(str(row["canonical_hash"])): row
        for row in rows_b
        if _bare(str(row["canonical_hash"])) in declared and "-N" not in str(row["attempt_id"])
    }
    assert set(candidate_b) == declared
    # the ten with a completed prior evaluation are reused, one duplicate row each
    reused = {digest for digest, row in candidate_b.items() if row["evaluation_reused"] == 1}
    assert reused == declared - bare_failing
    for digest in sorted(reused):
        row = candidate_b[digest]
        assert row["outcome"] == "duplicate"
        assert row["return_vector"] == 0
        assert states_b[str(row["attempt_id"])] == ("proposed", "duplicate")
    # the two that failed before are WALKED again — the redraw is allowed, and it ran
    for digest in sorted(bare_failing):
        row = candidate_b[digest]
        assert row["evaluation_reused"] == 0
        assert row["return_vector"] == 1
        assert "running" in states_b[str(row["attempt_id"])]
    assert second.outcome.record["reuse"]["evaluations_reused"] == len(declared - bare_failing)
    # §16.5: the ten reusable specifications are the reuses; the two that failed are the
    # re-tryable misses (under the funding panel every declared variant is executable, D174, so no
    # prior ``invalid`` row remains to add to the misses; the pre-panel count was 5 = 2 + 3)
    misses = second.outcome.record["reuse"]["misses"]
    assert misses["reused"] == len(declared - bare_failing) == 10
    assert misses["prior_attempt_not_successfully_evaluated"] == 2
    assert misses["no_prior_attempt_of_this_specification"] == 0
    assert misses["prior_attempt_at_other_inputs"] == 0
    assert (
        misses["resolutions"]
        == misses["reused"] + misses["prior_attempt_not_successfully_evaluated"]
    ), "the resolver's own reconciliation"
    # the second campaign's own accounting: the re-drawn walks consumed budget and the reused ones
    # did not (authorizations and runs agree, and both include the redrawn walks)
    assert len(bare_failing) <= second.unique_evaluations_used
    assert second.budget_authorized == second.unique_evaluations_used
    assert bare_failing <= {
        _bare(str(digest)) for digest in second.outcome.execution.evaluated_hashes
    }
    # the option's declared scope is the campaign's **proposals**: PD52's neighborhood slots are
    # the survivors' own study (its screen needs the slots' means in-process), so a slot is walked
    # and recorded as a neighborhood trial — never as a duplicate
    assert all(row["evaluation_reused"] == 0 for row in rows_b if "-N" in str(row["attempt_id"]))


# ------------------------------------------------------------------ serial == pool with reuse
def _registry_view(registry: Registry, campaign_id: str) -> dict[str, Any]:
    """A campaign's registry content, wall-clock columns projected out (the pool tests' view)."""
    events = [
        tuple(row)
        for row in registry._conn.execute(
            "SELECT entity_type, entity_id, from_state, to_state, payload_json FROM event "
            "WHERE entity_id IN (SELECT attempt_id FROM trial_attempt WHERE campaign_id = ?) "
            "OR (entity_type = 'campaign' AND entity_id = ?) ORDER BY event_id",
            (campaign_id, campaign_id),
        )
    ]
    arrays = [
        # the pointer rows carry a wall-clock column and an absolute path: compare the identity,
        # the column, the digest and the counts, not where the bytes happened to land
        tuple(row)
        for row in registry._conn.execute(
            "SELECT attempt_id, trial_id, column_name, sha256, row_count FROM result_array "
            "WHERE trial_id IN (SELECT trial_id FROM trial_attempt WHERE campaign_id = ?) "
            "ORDER BY attempt_id, column_name",
            (campaign_id,),
        )
    ]
    return {
        "rows": _rows(registry, campaign_id),
        "events": events,
        "arrays": arrays,
        "counts": registry_counts(registry, campaign_id).published_separately,
        "runs": registry_counts(registry, campaign_id).evaluation_runs,
    }


def test_the_parallel_path_and_the_serial_path_agree_with_reuse_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§15 with the option on: the parallel campaign equals the serial one, byte for byte.

    Each label runs the same two campaigns (a prior one with two failed walks, then a
    reuse-enabled one that walks those two and reuses the rest) against its own registry: the
    registry rows, the lifecycle events, the counts and the record's canonical bytes must be
    identical, so the reuse resolution provably happens in the parent — before dispatch — on both
    paths. The prior campaign's failure is keyed on the compiled hash, never on a call counter, so
    the spawned day-chunk pool runs the identical experiment.
    """
    spec, spec_path, tape = _fixture(tmp_path)
    site_a, panel_a = _site_on(tape, tmp_path / "a", spec, spec_path, campaign_id="P2-POOL-A")
    site_b, panel_b = _site_on(tape, tmp_path / "b", spec, spec_path, campaign_id="P2-POOL-B")
    executable = _executable_declared_digests(spec, spec_path)
    failing = executable[:2]
    bare_failing = {_bare(digest) for digest in failing}
    settings = _settings(spec, spec_path)
    views: dict[str, Any] = {}
    blocks: dict[str, Any] = {}
    record_bytes: dict[str, str] = {}
    for label, workers in (("serial", 1), ("pool", 4)):
        registry = open_registry(tmp_path / f"{label}.sqlite")
        try:
            register_campaign(registry, campaign_id="P2-POOL-A", code_commit=CODE_COMMIT)
            for digest in failing:
                _failing_evaluate(monkeypatch, digest)
            _campaign(
                registry,
                site_a,
                settings,
                _summary(spec, panel_a, site_a),
                tmp_path,
                campaign_id="P2-POOL-A",
                reuse=True,
            )
            # the defect is over: the redraw (and its pool batch) runs clean, the same way in both
            # labels — the patch is keyed on the compiled hash, so both paths ran the same prior
            # campaign, and both run the same second one
            monkeypatch.undo()
            register_campaign(registry, campaign_id="P2-POOL-B", code_commit=CODE_COMMIT)
            result = _campaign(
                registry,
                site_b,
                settings,
                _summary(spec, panel_b, site_b),
                tmp_path,
                campaign_id="P2-POOL-B",
                reuse=True,
                workers=workers,
                # the declared clock makes the measured runtime/cost block comparable: same inputs,
                # same bytes (§16.4)
                clock=stub_clock(),
            )
            views[label] = _registry_view(registry, "P2-POOL-B")
            blocks[label] = result.outcome.record["reuse"]
            assert result.record_path is not None
            record_bytes[label] = result.record_path.read_text(encoding="ascii")
        finally:
            registry.close()
    # both paths resolved the same reuses, before their own dispatches
    assert blocks["serial"] == blocks["pool"]
    assert blocks["serial"]["evaluations_reused"] == len(executable) - len(failing)
    assert views["serial"] == views["pool"]
    # ... and the pool really ran, on the batch the reuse left behind (the two re-drawn walks)
    pool_rows = views["pool"]["rows"]
    walked = [
        row
        for row in pool_rows
        if _bare(str(row["canonical_hash"])) in bare_failing
        and row["return_vector"] == 1
        and "-N" not in str(row["attempt_id"])
    ]
    assert len(walked) == len(failing)
    serial_doc = json.loads(record_bytes["serial"])
    pool_doc = json.loads(record_bytes["pool"])
    workers_serial = serial_doc.pop("workers")
    workers_pool = pool_doc.pop("workers")
    # the runtime/cost actuals carry the same workers sub-block; with exactly that projected out
    # (the block must report how each path actually ran), the two documents are byte-identical
    runtime_serial = dict(serial_doc.pop("runtime_cost"))
    runtime_pool = dict(pool_doc.pop("runtime_cost"))
    assert runtime_serial.pop("workers") == workers_serial
    assert runtime_pool.pop("workers") == workers_pool
    assert json.dumps(runtime_serial, sort_keys=True) == json.dumps(runtime_pool, sort_keys=True)
    assert json.dumps(serial_doc, sort_keys=True) == json.dumps(pool_doc, sort_keys=True)
    assert workers_serial["mode"] == "serial"
    assert workers_pool["mode"] == "shared_panel_day_chunks"
    assert workers_pool["workers"] == 4
    assert workers_pool["reason"] is None


# ------------------------------------------------------------------------------- the refusals
def test_a_declared_reuse_without_its_memory_refuses(tmp_path: Path) -> None:
    """§15: the option is explicit — a declaration with nothing to resolve against refuses.

    The entry refuses before a registry is built (the memory *is* C1's ledger), and the runner
    refuses a declaration without a memory and a memory without a declaration: the option is never
    silently honoured and never silently dropped.
    """
    spec, spec_path, tape = _fixture(tmp_path)
    site, panel = _site_on(tape, tmp_path / "a", spec, spec_path, campaign_id="P2-REFUSE")
    settings = _settings(spec, spec_path)
    with pytest.raises(CampaignError) as entry_refusal:
        run_p2_campaign(
            settings=settings,
            site=site,
            config=P2CampaignConfig(
                campaign_id="P2-REFUSE",
                seed=SEED,
                expected_block="phase1",
                calendar_version="fixture-scale",
            ),
            provider=FakeProvider(),
            summary=_summary(spec, panel, site),
            reuse_prior_evaluations=True,
        )
    assert entry_refusal.value.code is CampaignRefusal.REUSE_PRIOR_EVALUATIONS_MISSING
    assert "needs the registry" in str(entry_refusal.value)

    class _StubMemory:
        """A memory that would resolve nothing (the refusal must fire before it is consulted)."""

        def resolve(self, canonical_hash: str) -> None:
            """Never called: the declaration is missing."""
            raise AssertionError("the memory must not be consulted without its declaration")

    with pytest.raises(CampaignError) as runner_refusal:
        run_campaign(
            settings=settings,
            campaign_id="P2-REFUSE",
            seed=SEED,
            expected_block="phase1",
            design="zero_edge",
            world=None,  # type: ignore[arg-type] - the refusal fires at the head, before any world
            manifest=None,  # type: ignore[arg-type]
            world_root=tmp_path,
            decisions=(),
            return_days=(),
            proposer=None,  # type: ignore[arg-type]
            budget=None,  # type: ignore[arg-type]
            prior_evaluations=_StubMemory(),
        )
    assert runner_refusal.value.code is CampaignRefusal.REUSE_PRIOR_EVALUATIONS_MISSING
    assert "never used implicitly" in str(runner_refusal.value)

    with pytest.raises(CampaignError) as missing_memory:
        run_campaign(
            settings=settings,
            campaign_id="P2-REFUSE",
            seed=SEED,
            expected_block="phase1",
            design="zero_edge",
            world=None,  # type: ignore[arg-type]
            manifest=None,  # type: ignore[arg-type]
            world_root=tmp_path,
            decisions=(),
            return_days=(),
            proposer=None,  # type: ignore[arg-type]
            budget=None,  # type: ignore[arg-type]
            reuse_prior_evaluations=True,
        )
    assert missing_memory.value.code is CampaignRefusal.REUSE_PRIOR_EVALUATIONS_MISSING
    assert "nothing to resolve against" in str(missing_memory.value)


# ------------------------------------------------------------------------------------ the command
def test_the_reuse_line_is_written_exactly_when_the_flag_was_declared() -> None:
    """The operator's line follows the record's block: nothing when off, the block when on, refuse
    when the declaration did not reach the runner (a run that reads as if nothing was requested is
    never reported as a success)."""
    from aiquant.phase1.cli import _reuse_line

    block = {"declared": True, "evaluations_reused": 2, "reused": [], "reason": None}
    assert _reuse_line({"reuse": block}, declared=False) is None
    assert _reuse_line({}, declared=False) is None
    line = _reuse_line({"reuse": block}, declared=True)
    assert line is not None
    assert line.startswith("reuse (prior evaluations): ")
    assert '"evaluations_reused": 2' in line
    with pytest.raises(CampaignError) as refusal:
        _reuse_line({}, declared=True)
    assert "did not reach the runner" in str(refusal.value)


def test_the_cli_declares_the_flag_and_the_dry_run_refuses_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--reuse-prior-evaluations`` is off by default, and the dry run refuses it."""
    parser = build_parser()
    assert parser.parse_args([]).reuse_prior_evaluations is False
    assert parser.parse_args(["--reuse-prior-evaluations"]).reuse_prior_evaluations is True
    assert (
        main(
            [
                "--mode",
                "dry-run",
                "--reuse-prior-evaluations",
                "--spec",
                str(tmp_path / "unused-spec.yaml"),
                "--out-dir",
                str(tmp_path / "out"),
                "--allow-dirty",
            ]
        )
        == EXIT_REFUSED
    )
    captured = capsys.readouterr()
    assert "REFUSED" in captured.out
    assert "opens none" in captured.out


def _cli_argv(
    tmp_path: Path, spec_path: Path, inputs: Any, *, campaign_id: str, reuse: bool
) -> list[str]:
    """A ``--mode campaign`` argv over one fixture tape (never a real data path).

    ``inputs`` is passed in, not generated here: the CLI must read the **same** input files in both
    runs, or the two campaigns' receipts pin different sources and the identity guard refuses the
    reuse (correctly — the guard's whole job is to notice that).
    """
    from p2_support import CRYPTO_SPEC

    argv = [
        "--mode",
        "campaign",
        "--spec",
        str(spec_path),
        "--crypto-spec",
        str(CRYPTO_SPEC),
        "--campaign-id",
        campaign_id,
        "--seed",
        str(SEED),
        "--expected-block",
        "phase1",
        "--world-id",
        "W-RD",
        "--design",
        "real_panel",
        "--provider",
        "fake",
        "--membership-log",
        str(inputs.sources.membership_log),
        "--klines-manifest",
        str(inputs.sources.klines_manifest),
        "--funding-manifest",
        str(inputs.sources.funding_manifest),
        "--mark-manifest",
        str(inputs.sources.mark_manifest),
        "--raw-root",
        str(inputs.sources.raw_root),
        "--out-dir",
        str(tmp_path / "out"),
        "--registry",
        str(tmp_path / "registry.sqlite"),
        "--allow-dirty",
    ]
    if reuse:
        argv.append("--reuse-prior-evaluations")
    return argv


def test_the_cli_flag_reaches_the_campaign_and_the_record_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two CLI campaigns over one registry: the flag reuses, and a default-off record has no block.

    The first run declares nothing (the certified default): its record carries **no** ``reuse`` key
    and the printed surface carries no reuse line. The second declares the flag: every specification
    the first run evaluated is recorded as a duplicate reusing it, the record gains its ``reuse``
    block (with the block's own attempt ids and prior campaign), and the operator's line prints it.
    """
    from p2_support import short_span_spec

    work = tmp_path / "cli"
    work.mkdir(parents=True, exist_ok=True)
    _spec, spec_path = short_span_spec(work, first_day="2020-03-01", last_day="2020-04-20")
    # one tape for both runs: the identity the guard compares is the files' content, so a second
    # generation of the same span (the archives carry a write timestamp) would be a different tape
    inputs = _tape(work, _spec)
    out_dir = work / "out"
    assert main(_cli_argv(work, spec_path, inputs, campaign_id="P2-CLI-A", reuse=False)) == EXIT_OK
    first_out = capsys.readouterr().out
    assert "reuse (prior evaluations):" not in first_out
    record_a = json.loads((out_dir / "P2-CLI-A" / "record.json").read_text(encoding="ascii"))
    assert "reuse" not in record_a, "the default-off record's key set is unchanged"
    # the first run's evaluated specifications, read back from the registry it wrote
    registry = open_registry(work / "registry.sqlite")
    try:
        candidates = [
            row
            for row in _rows(registry, "P2-CLI-A")
            if row["return_vector"] == 1 and "-N" not in str(row["attempt_id"])
        ]
        assert len(candidates) == FIXTURE_EXECUTABLE
        assert (
            main(_cli_argv(work, spec_path, inputs, campaign_id="P2-CLI-B", reuse=True)) == EXIT_OK
        )
        second_out = capsys.readouterr().out
        record_b = json.loads((out_dir / "P2-CLI-B" / "record.json").read_text(encoding="ascii"))
        rows_b = _rows(registry, "P2-CLI-B")
        published_b = registry_counts(registry, "P2-CLI-B")
    finally:
        registry.close()
    assert "reuse (prior evaluations):" in second_out
    assert '"declared": true' in second_out
    # the block's own numbers, and the registry's: the re-drawn candidate set was reused in full
    block = record_b["reuse"]
    assert block["evaluations_reused"] == len(candidates) == FIXTURE_EXECUTABLE
    assert block["reason"] is None
    assert {row["prior_campaign_id"] for row in block["reused"]} == {"P2-CLI-A"}
    duplicates = [row for row in rows_b if row["outcome"] == "duplicate"]
    assert len(duplicates) == len(candidates)
    assert {row["reuses_evaluation_of"] for row in duplicates} == {
        row["trial_id"] for row in block["reused"]
    }
    # nothing ran in the second campaign: no unique evaluation, no array, no failure record
    assert published_b.unique_evaluated_specifications == 0
    assert published_b.evaluation_runs == 0
    assert record_b["budget"]["unique_evaluations_used"] == 0
    assert record_b["evaluation_failures"] == []
    # all twelve declared variants are executable under the funding panel (D174), so the second
    # campaign carries no pre-evaluation-refusal key at all: a key absent means that refusal never
    # fired (§18.1's presence rule; the pre-panel record carried the key with a count of 3)
    assert record_b["pipeline_exits"] == {
        "duplicate:reused_an_evaluated_specification": len(duplicates),
    }
    # the record's canonical bytes are the sha the branch printed, and the block is part of them
    assert "reuse" in record_b
    assert record_b["reuse"] == block


def test_a_reused_candidate_is_not_published_as_an_evaluation_failure() -> None:
    """The evidence surface stays honest: a duplicate ran nothing, so it has no failure to report.

    ``evaluation_failures`` publishes the *evidence* of a failed evaluation (its instrument and
    day, P1-REAL-0003). A cross-campaign reuse candidate carries no evaluation of its own, and
    before this package's fix the block listed it with ``code = None``/``detail = None`` — a row
    claiming a failure that never happened, under a code that does not exist. A candidate that
    failed to compile is the same class of mislabel (its code is the compiler's, and the exits
    already classify it as ``compile_refused``).
    """
    from aiquant.phase1.campaign import evaluation_failures

    def candidate(**changes: Any) -> CandidateOutcome:
        base: dict[str, Any] = {
            "attempt_id": "C-A0001",
            "canonical_hash": "sha256:" + "a" * 64,
            "compiled": True,
            "refused_code": None,
            "evaluation": None,
            "net_mean_1x": None,
            "net_mean_2x": None,
            "net_mean_3x": None,
            "feasibility": None,
            "cost": None,
            "neighborhood": None,
            "adjusted_p": None,
            "frozen_for_validation": False,
        }
        base.update(changes)
        return CandidateOutcome(**base)

    class _Execution:
        """The only input :func:`evaluation_failures` reads: the campaign's candidates."""

        def __init__(self, candidates: tuple[CandidateOutcome, ...]) -> None:
            self.candidates = candidates

    rows = evaluation_failures(
        _Execution(  # type: ignore[arg-type]  # a stand-in carrying the function's own input
            (
                # a duplicate whose evaluation is not in this process (the reuse candidate's own
                # shape): it ran nothing here, so it has no failure evidence to publish
                candidate(duplicate_of="sha256:" + "a" * 64, reused_prior=None),
                candidate(
                    attempt_id="C-A0002",
                    refused_code="MissingObservationError",
                    refused_detail="binance_usdm:DASHUSDT: held on 2022-02-26",
                ),
                candidate(attempt_id="C-A0003", compiled=False, refused_code="DslSyntaxError"),
            )
        )
    )
    assert [str(row["attempt_id"]) for row in rows] == ["C-A0002"]
    assert rows[0]["code"] == "MissingObservationError"
