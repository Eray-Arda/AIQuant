"""§22: the per-round registry writes — a refused campaign keeps every completed round's attempts.

Design: ``specs/p2_design.md`` §22. The measured defect (P1-REAL-0014): round 1 completed four
candidate evaluations, six cost-scenario evaluations and nine neighborhood-slot walks, then round 2
refused the proposer response (``RESPONSE_MALFORMED: hypotheses[3] declares no variants``) — and
``trial_attempt`` held **zero** rows for the campaign, because ``record_campaign_trials`` ran once,
after the whole multi-round loop. [G p.26]: "Exact duplicates can reuse a cached evaluation, but
every attempt remains in the log." A completed round's evaluations are attempts that ran; a later
round's refusal cannot un-attempt them, so each round is written to the registry as it closes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from p2_support import short_span_spec, stub_clock, synthetic_site

from aiquant.campaigns.proposer import declared_variants
from aiquant.campaigns.runner import CampaignSettings
from aiquant.phase1.campaign import (
    P2CampaignConfig,
    campaign_receipt,
    discovery_summary,
    open_registry,
    record_campaign_trials,
    register_campaign,
    run_p2_campaign,
    write_campaign_receipt,
)
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import counts as registry_counts
from aiquant.search.dsl import load_limits
from aiquant.search.proposer import CARD_FIELDS, CRITIC_CHECKS_DECLARED
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.llm import FAKE_MODEL_ID
from aiquant.search.proposer.prompt import ProposalLimits
from aiquant.search.proposer.providers import (
    Completion,
    CompletionRequest,
    CompletionUsage,
    FakeProvider,
    ModelIdentity,
    _request_block,
)
from aiquant.search.spec import SearchSpec
from aiquant.search.stats.spec import load_c4_parameters

#: The repository root, resolved from this file (the committed lock file the receipt pins).
REPO = Path(__file__).resolve().parents[3]

CODE_COMMIT = "0" * 39 + "a"
SEED = 20261016
CAMPAIGN_ID = "P2-PERR-REFUSED"


def _settings(spec: SearchSpec, spec_path: Path) -> CampaignSettings:
    """The frozen settings of the short-span fixture spec (the P2 suite's own construction)."""
    return CampaignSettings.from_spec(
        spec,
        spec_path=str(spec_path),
        code_commit=CODE_COMMIT,
        limits=load_limits(spec_path),
        parameters=load_c4_parameters(spec_path),
        scale="fixture",
    )


def _critique_body() -> str:
    """A well-formed review: every frozen check passes (the critic accepts the proposal)."""
    return json.dumps(
        {
            "checks": {
                name: {"passed": True, "reason": f"{name} holds"} for name in CRITIC_CHECKS_DECLARED
            }
        },
        sort_keys=True,
    )


def _no_variants_response(*, family: str = "trend") -> str:
    """The production refusal's own shape: a hypothesis with an empty ``variants`` list.

    P1-REAL-0014's round 2 answered ``hypotheses[3] declares no variants``; the parser refuses it
    with ``RESPONSE_MALFORMED`` (``aiquant.search.proposer.prompt``), the proposer re-asks it up to
    ``MAX_PROPOSER_ATTEMPTS`` and then re-raises. The stub answers the same shape every time, so the
    re-ask cap is reached and the campaign refuses in round 2.
    """
    card = {field: {"value": f"{field} is stated", "null_reason": None} for field in CARD_FIELDS}
    return json.dumps(
        {"hypotheses": [{"family": family, "card": card, "variants": []}]}, sort_keys=True
    )


class _SecondRoundMalformedProvider:
    """The fake provider for every call except round 2's proposal, which is the live refusal.

    Round 1 is answered exactly as the certified fixture campaign is (``FakeProvider``'s own
    proposal set and mirrored reviews), so the round's evaluations, neighborhood walks and arrays
    are the real fixture arithmetic. The second **proposal** request - and every re-ask of it - is
    answered with the production malformed shape, so the refusal happens inside round 2's proposer,
    after round 1 has completed and (after the fix) been recorded.
    """

    def __init__(self) -> None:
        self._fake = FakeProvider()
        self.calls = self._fake.calls
        self.proposal_requests = 0

    @property
    def identity(self) -> Any:
        """The fake provider's declared identity."""
        return self._fake.identity

    def complete(self, request: CompletionRequest) -> Completion:
        """Delegate to the fake, except for round 2's proposal requests."""
        envelope = _request_block(request.user)
        if "proposal" not in envelope:
            self.proposal_requests += 1
            if self.proposal_requests > 1:
                self.calls.append(request)
                return Completion(
                    text=_no_variants_response(),
                    model_id=self._fake.model_id,
                    usage=CompletionUsage(prompt_tokens=1024, completion_tokens=2048),
                )
        return self._fake.complete(request)


def _proposal_response(*, family: str, source: str, name: str, days: list[int]) -> str:
    """One valid hypothesis response carrying the declared variant row."""
    card = {field: {"value": f"{field} is stated", "null_reason": None} for field in CARD_FIELDS}
    return json.dumps(
        {
            "hypotheses": [
                {
                    "family": family,
                    "card": card,
                    "variants": [
                        {
                            "name": name,
                            "source": source,
                            "declared_windows_days": days,
                            "declared_parameters": [],
                        }
                    ],
                }
            ]
        },
        sort_keys=True,
    )


class _TwoRoundScriptedProvider:
    """Round 1 proposes a spec the decision panel cannot execute; round 2 one it can.

    Round 1's ``past_funding_interaction`` source is edited to read ``dollar_volume`` — the one
    declared grammar field the panel does not carry (the funding panel made ``past_funding_sum``
    readable, D174, so the old control now evaluates) — and is compiled and reviewed (all checks
    pass) but the pipeline refuses it before any evaluation
    (``reliance_on_an_unavailable_input``), so the round writes one ``invalid`` attempt row and
    stops no family the campaign still needs. Round 2 proposes a ``trend`` variant the same panel
    executes, so the second round adds evaluated candidates, neighborhood slots and arrays. Both
    rounds therefore contribute registry rows — the shape the success-path identity test needs.
    """

    def __init__(self) -> None:
        self.calls: list[CompletionRequest] = []
        self.proposal_requests = 0

    @property
    def identity(self) -> ModelIdentity:
        """The declared stub identity (priced, so the cost plan has its declared price)."""
        return ModelIdentity(provider="stub", model_id=FAKE_MODEL_ID, seeds_supported=True)

    def complete(self, request: CompletionRequest) -> Completion:
        """Answer a review with all checks passing and a proposal with the round's own spec."""
        self.calls.append(request)
        envelope = _request_block(request.user)
        if "proposal" in envelope:
            text = _critique_body()
        else:
            self.proposal_requests += 1
            family = "past_funding_interaction" if self.proposal_requests == 1 else "trend"
            variant = declared_variants(family)[0]
            source = variant.source
            if self.proposal_requests == 1:
                # the unavailable input: past_funding_sum is readable since D174, dollar_volume is
                # the one declared field the panel does not carry
                source = source.replace("rank(past_funding_sum(days=1d))", "dollar_volume")
            text = _proposal_response(
                family=family,
                source=source,
                name=f"{family}_w1",
                days=[1],
            )
        return Completion(
            text=text,
            model_id=FAKE_MODEL_ID,
            usage=CompletionUsage(prompt_tokens=1024, completion_tokens=2048),
        )


def _summary(spec: SearchSpec, site: Any) -> Any:
    """The discovery-only summary the proposer is given (the entry's own builder)."""
    return discovery_summary(
        spec=spec,
        accounting=site.panel.accounting,
        world_id=site.world_id,
        limits=ProposalLimits.from_spec(spec),
    )


def _run(
    *,
    registry: Registry,
    site: Any,
    spec: SearchSpec,
    spec_path: Path,
    provider: Any,
    rounds: int,
    campaign_id: str = CAMPAIGN_ID,
    arrays_root: Path,
    reuse: bool = False,
) -> Any:
    """One recorded fixture campaign through the phase-1 entry over the test's provider."""
    return run_p2_campaign(
        settings=_settings(spec, spec_path),
        site=site,
        config=P2CampaignConfig(
            campaign_id=campaign_id,
            seed=SEED,
            expected_block="phase1",
            calendar_version="fixture-scale",
        ),
        provider=provider,
        summary=_summary(spec, site),
        registry=registry,
        arrays_root=arrays_root,
        campaign_rounds=rounds,
        reuse_prior_evaluations=reuse,
        clock=stub_clock(),
    )


def _attempt_rows(registry: Registry, campaign_id: str) -> list[dict[str, Any]]:
    """One campaign's attempt rows, with the wall-clock column projected out."""
    return [
        dict(row)
        for row in registry._conn.execute(
            "SELECT attempt_id, trial_id, hypothesis_id, canonical_hash, "
            "canonical_hash_reason_code, outcome, return_vector, evaluation_reused, "
            "reuses_evaluation_of FROM trial_attempt WHERE campaign_id = ? ORDER BY attempt_id",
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


def test_a_refused_second_round_keeps_the_first_rounds_rows_and_arrays(tmp_path: Path) -> None:
    """The measured defect: round 1's attempts survive a round-2 proposer refusal.

    Round 1 is the fixture campaign's full draw (twelve proposals, all twelve evaluated under the
    funding panel, D174, their neighborhood slots and arrays); round 2's proposer answers the
    production malformed shape three times, so the campaign stops inside the proposer with
    ``RESPONSE_MALFORMED``. Before the fix the registry held zero attempt rows and zero arrays; the
    test pins what the completed round must leave behind.
    """
    spec, spec_path = short_span_spec(tmp_path)
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id=CAMPAIGN_ID
    )
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id=CAMPAIGN_ID, code_commit=CODE_COMMIT)
        with pytest.raises(ProposerError) as refused:
            _run(
                registry=registry,
                site=site,
                spec=spec,
                spec_path=spec_path,
                provider=_SecondRoundMalformedProvider(),
                rounds=2,
                arrays_root=tmp_path / "arrays",
            )
        assert refused.value.code is ProposerRefusal.RESPONSE_MALFORMED
        assert "declares no variants" in str(refused.value)
        # the campaign row was registered before the run and survives the refusal
        campaign_rows = registry._conn.execute(
            "SELECT count(*) FROM event WHERE entity_type = 'campaign' AND entity_id = ?",
            (CAMPAIGN_ID,),
        ).fetchone()[0]
        assert campaign_rows >= 1
        # the completed round's attempts are in the log, with their lifecycle events
        rows = _attempt_rows(registry, CAMPAIGN_ID)
        assert rows, "the completed round's attempts must remain in the log ([G p.26])"
        # the exact rows round 1 wrote: the fixture campaign's measured arithmetic under the funding
        # panel (twelve proposals -- all twelve executable (D174; the pre-panel run had nine and
        # refused the three funding variants before evaluation) -- and the seven neighborhood slots
        # the survivors ran). The canonical hashes are the specifications' own, so they do not
        # depend on the clock or the campaign id.
        expected_rows = (
            (
                "A0001",
                "1dbf370e5a4e54205d5b9d6915032dd5cde98b13a7434f86c3754cf732d419ea",
                "frozen_for_validation",
                1,
            ),
            (
                "A0001-N01",
                "f2a2e09ade38c5f10f6bf7301380324f48d23113ada50fb710058dc67ff09260",
                "screened",
                1,
            ),
            (
                "A0002",
                "61184efcbcc90eb11a8a08eee431b6a0374c5d6933860ba8ee619ee7047c7073",
                "frozen_for_validation",
                1,
            ),
            (
                "A0002-N02",
                "68d281ed88c2af3a100f45ab1aef36ee7218e4fb21dd071710453cf3ef92cab9",
                "screened",
                1,
            ),
            (
                "A0003",
                "1e0ca34a4bcc3bb24d849334a5e07904511ae50bb97070705c9d995f381b2d67",
                "rejected",
                1,
            ),
            (
                "A0004",
                "1d30382531a4b8284e6ca71a89ac7eb9c726f26d45b2a1fbf88de71e44981cc9",
                "frozen_for_validation",
                1,
            ),
            (
                "A0004-N00",
                "92796f3ab859f1592fcda8529cee1d79e9c7188a27220ef8b04056a418b24d7a",
                "screened",
                1,
            ),
            (
                "A0004-N01",
                "6b3463a0f5c9246191626d268fe424d8e87b00cfc7b337a10d4556b7b904ea17",
                "screened",
                1,
            ),
            (
                "A0005",
                "4dbe44c1198d6964b5fe5bba58d7fcb84822ff05516ab22ab0eef70a2c851308",
                "frozen_for_validation",
                1,
            ),
            (
                "A0005-N02",
                "0ad1fae91cacc32ce236ddd199f6237b9cb00b546f332f29ee36fb97f9083e4a",
                "screened",
                1,
            ),
            (
                "A0006",
                "23beb735e22c82b6e6e6452aa8327d1c9e131e579b906736ab4ba76335749037",
                "rejected",
                1,
            ),
            (
                "A0007",
                "cadc38cc93a8c0ce55ded4ebc71c376b20e9b1390b7f62da4427694bd56d85d4",
                "frozen_for_validation",
                1,
            ),
            (
                "A0007-N01",
                "da3abb275c0efe94a70d9aa7fc005eaffca5fb7631efe68a554f0355dec96f8f",
                "screened",
                1,
            ),
            (
                "A0008",
                "065b137db15980e1f3231bebb83a5914465ec537d0abe2bb4f80a46ea395b485",
                "frozen_for_validation",
                1,
            ),
            (
                "A0008-N02",
                "21e6ebb0a912ee079ae8d21f8cf0582b05e4651fb70df1369d09c57ff30f83aa",
                "screened",
                1,
            ),
            (
                "A0009",
                "970550e0a50b542993d7dbb9c8233dd5201631f22b2305f7ef9ab604ecdaeebc",
                "rejected",
                1,
            ),
            (
                "A0010",
                "1361cec73f2e8d6f5817d0404b24fa764080fcac69dc51fbf726c8a053c6f035",
                "rejected",
                1,
            ),
            (
                "A0011",
                "3ebc22ca19daca425820de1ac3a3711c663cd94467a747aea73b78bebb323bc3",
                "rejected",
                1,
            ),
            (
                "A0012",
                "83e08f275d61e5e75fd06404c3f9946b7e2ff9c9a0dd6c8213fc16678cd08b68",
                "rejected",
                1,
            ),
        )
        assert [
            (
                str(row["attempt_id"]).removeprefix(f"{CAMPAIGN_ID}-"),
                row["canonical_hash"],
                row["outcome"],
                row["return_vector"],
            )
            for row in rows
        ] == list(expected_rows)
        for row in rows:
            assert row["canonical_hash_reason_code"] is None
            assert row["trial_id"] == f"TR-{str(row['canonical_hash'])[:16]}"
            assert row["evaluation_reused"] == 0
        by_id = {str(row["attempt_id"]): row for row in rows}
        candidate = by_id[f"{CAMPAIGN_ID}-A0001"]
        assert candidate["hypothesis_id"] == "HYP-trend"
        assert candidate["return_vector"] == 1
        assert _states(registry, candidate["attempt_id"])[:4] == (
            "proposed",
            "queued",
            "running",
            "completed",
        )
        # every neighborhood slot the round ran is a row of its own, with its own return array
        neighborhood = [row for row in rows if "-N" in str(row["attempt_id"])]
        assert neighborhood, "the round's neighborhood-slot walks are attempts too"
        for row in neighborhood:
            assert row["return_vector"] == 1
            assert row["trial_id"] == f"TR-{str(row['canonical_hash'])[:16]}"
        # the arrays: two pointer rows per evaluated attempt, their files on disk with the bytes
        # the pointer's digest names
        pointer_rows = registry._conn.execute(
            "SELECT attempt_id, trial_id, column_name, path, sha256, byte_count, row_count "
            "FROM result_array WHERE trial_id IN "
            "(SELECT trial_id FROM trial_attempt WHERE campaign_id = ?) "
            "ORDER BY attempt_id, column_name",
            (CAMPAIGN_ID,),
        ).fetchall()
        assert len(pointer_rows) == 2 * sum(row["return_vector"] == 1 for row in rows)
        for pointer in pointer_rows:
            path = Path(str(pointer["path"]))
            assert path.is_file()
            assert hashlib.sha256(path.read_bytes()).hexdigest() == str(pointer["sha256"])
            assert path.stat().st_size == int(pointer["byte_count"])
        # the registry's own counts are the round's attempts and its evaluated specifications
        published = registry_counts(registry, CAMPAIGN_ID)
        assert published.attempts == len(rows)
        assert published.unique_evaluated_specifications == sum(
            row["return_vector"] == 1 for row in rows
        )
    finally:
        registry.close()


def _registry_identity(
    registry: Registry, campaign_id: str, *, arrays_root: Path, global_event_order: bool
) -> dict[str, Any]:
    """Every meaningful registry row for one campaign, in a canonical order.

    Wall-clock columns and the arrays' absolute root are projected out (two runs write at different
    times and under different temporary roots); everything else is compared: the attempt rows, the
    specification rows, the array pointers (their digest and counts, and their path **relative to
    the arrays root**), every attempt's lifecycle events, and the four published counts. The
    campaign-scoped governance events are the budget authority's (unchanged code): the recorded run
    is asserted to carry them separately, and they are absent from the reconstructed baseline only
    because that baseline was run unrecorded — they are not part of the recording split.
    ``global_event_order`` compares the attempt events by insertion order (the single-round path
    writes in the same order it always did); a multi-round campaign is compared per attempt,
    because its rounds' events now interleave in round order by construction — the fix's contract.
    """
    connection = registry._conn
    attempts = [
        tuple(row)
        for row in connection.execute(
            "SELECT attempt_id, trial_id, hypothesis_id, campaign_id, canonical_hash, "
            "canonical_hash_reason_code, outcome, return_vector, evaluation_reused, "
            "reuses_evaluation_of, retry_of, predecessor_state, inputs_changed, "
            "predecessor_canonical_hash, code_commit FROM trial_attempt WHERE campaign_id = ? "
            "ORDER BY attempt_id",
            (campaign_id,),
        )
    ]
    if global_event_order:
        event_sql = (
            "SELECT entity_type, entity_id, from_state, to_state, payload_json, code_commit "
            "FROM event WHERE entity_type = 'attempt' AND entity_id IN "
            "(SELECT attempt_id FROM trial_attempt WHERE campaign_id = ?) "
            "ORDER BY event_id"
        )
    else:
        event_sql = (
            "SELECT entity_type, entity_id, from_state, to_state, payload_json, code_commit "
            "FROM event WHERE entity_type = 'attempt' AND entity_id IN "
            "(SELECT attempt_id FROM trial_attempt WHERE campaign_id = ?) "
            "ORDER BY entity_id, event_id"
        )
    events = [tuple(row) for row in connection.execute(event_sql, (campaign_id,))]
    specifications = [
        tuple(row)
        for row in connection.execute(
            "SELECT attempt_id, trial_id, campaign_id, canonical_hash, row_json, "
            "null_reasons_json, code_commit FROM trial_specification WHERE campaign_id = ? "
            "ORDER BY attempt_id",
            (campaign_id,),
        )
    ]
    arrays = []
    for row in connection.execute(
        "SELECT attempt_id, trial_id, column_name, path, sha256, byte_count, row_count, "
        "calendar_version, code_commit FROM result_array WHERE trial_id IN "
        "(SELECT trial_id FROM trial_attempt WHERE campaign_id = ?) "
        "ORDER BY attempt_id, column_name",
        (campaign_id,),
    ):
        relative = Path(str(row["path"])).relative_to(arrays_root)
        arrays.append(
            (
                row["attempt_id"],
                row["trial_id"],
                row["column_name"],
                str(relative),
                row["sha256"],
                row["byte_count"],
                row["row_count"],
                row["calendar_version"],
                row["code_commit"],
            )
        )
    published = registry_counts(registry, campaign_id)
    return {
        "attempts": attempts,
        "events": events,
        "specifications": specifications,
        "arrays": arrays,
        "counts": published.published_separately,
        "runs": published.evaluation_runs,
    }


def _assert_governance_stream(registry: Registry, campaign_id: str, *, result: Any) -> None:
    """The campaign-scoped events are the unchanged budget authority's own stream.

    One ``recorded`` creation event, then one ``evaluation_authorized`` per distinct hash the run
    authorized (a hash is authorized once, at its first evaluation; the budget's decision of 0 for
    an exact duplicate appends nothing). The recording split changes none of this — the events are
    written by ``RegistryBudget`` during the run, before and between the rounds' attempt writes.
    """
    stream = [
        (str(row[0]), str(row[1]))
        for row in registry._conn.execute(
            "SELECT to_state, payload_json FROM event WHERE entity_type = 'campaign' "
            "AND entity_id = ? ORDER BY event_id",
            (campaign_id,),
        )
    ]
    assert stream[0] == ("recorded", "{}")
    assert [state for state, _payload in stream[1:]] == [
        "evaluation_authorized"
    ] * result.budget_authorized
    authorized = {str(json.loads(payload)["canonical_hash"]) for _state, payload in stream[1:]}
    assert authorized == set(result.outcome.execution.evaluated_hashes)
    assert result.budget_authorized == (result.outcome.execution.counts.unique_evaluations_used)


def test_a_successful_two_round_campaign_records_the_single_shot_registry(tmp_path: Path) -> None:
    """The success path's registry is today's, row for row and field for field.

    The same two-round campaign is run twice against the same declared site: recorded through the
    entry's per-round writes, and unrecorded. The unrecorded run's aggregate execution — exactly the
    object today's code handed to ``record_campaign_trials`` once, after the loop — is then written
    by that same function into a second registry: today's single-shot registry. The two registries
    must agree in every attempt/array/specification row and in the campaign's counts. The attempt
    events are compared **per entity** (a multi-round campaign's rounds now interleave in round
    order; each attempt's lifecycle is identical), and the per-round executions the aggregate
    carries are the aggregate's own parts in round order. The campaign-scoped governance events are
    the budget authority's unchanged stream; they are asserted separately because the reconstructed
    baseline is an unrecorded run, which has no authorizations to compare.
    """
    spec, spec_path = short_span_spec(tmp_path)
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id="P2-PERR-SUCCESS"
    )
    settings = _settings(spec, spec_path)
    recorded_registry = open_registry(tmp_path / "recorded.sqlite")
    old_registry = open_registry(tmp_path / "single-shot.sqlite")
    try:
        register_campaign(recorded_registry, campaign_id="P2-PERR-SUCCESS", code_commit=CODE_COMMIT)
        recorded = _run(
            registry=recorded_registry,
            site=site,
            spec=spec,
            spec_path=spec_path,
            provider=_TwoRoundScriptedProvider(),
            rounds=2,
            campaign_id="P2-PERR-SUCCESS",
            arrays_root=tmp_path / "arrays-recorded",
        )
        # the aggregate carries the rounds the recorder wrote, in round order, and the aggregate's
        # own parts are exactly their concatenation (the per-round split loses nothing)
        execution = recorded.outcome.execution
        assert len(execution.round_executions) == 2
        # both rounds contribute rows: round 1's spec is refused before any evaluation, round 2's
        # is walked (so the split is exercised on a campaign whose rows span two rounds)
        assert [len(round_.candidates) for round_ in execution.round_executions] == [1, 1]
        assert execution.round_executions[0].candidates[0].evaluation is None
        assert execution.round_executions[1].candidates[0].evaluation is not None
        assert (
            tuple(
                candidate
                for round_ in execution.round_executions
                for candidate in round_.candidates
            )
            == execution.candidates
        )
        assert (
            tuple(
                trial
                for round_ in execution.round_executions
                for trial in round_.neighborhood_trials
            )
            == execution.neighborhood_trials
        )
        assert recorded.registry is not None
        assert recorded.registry.attempt_rows == len(execution.candidates) + len(
            execution.neighborhood_trials
        )
        evaluated_candidates = sum(
            1
            for candidate in execution.candidates
            if candidate.evaluation is not None and candidate.duplicate_of is None
        )
        evaluated_slots = sum(
            1 for trial in execution.neighborhood_trials if trial.evaluation is not None
        )
        # today's pointer arithmetic: two arrays per evaluated attempt — the candidates (duplicates
        # and pre-evaluation refusals carry none) and the neighborhood slots
        assert recorded.registry.array_pointers == 2 * (evaluated_candidates + evaluated_slots)
        assert recorded.registry.counts == registry_counts(recorded_registry, "P2-PERR-SUCCESS")
        _assert_governance_stream(recorded_registry, "P2-PERR-SUCCESS", result=recorded)
        # the same campaign, unrecorded: the runner's aggregate is what today's code recorded
        unrecorded = _run(
            registry=None,
            site=site,
            spec=spec,
            spec_path=spec_path,
            provider=_TwoRoundScriptedProvider(),
            rounds=2,
            campaign_id="P2-PERR-SUCCESS",
            arrays_root=None,
        )
        assert unrecorded.outcome.execution.counts == execution.counts
        assert unrecorded.registry is None
        # today's single-shot write, invoked directly on the aggregate the loop produced
        register_campaign(old_registry, campaign_id="P2-PERR-SUCCESS", code_commit=CODE_COMMIT)
        single_shot = record_campaign_trials(
            registry=old_registry,
            execution=unrecorded.outcome.execution,
            context=site.world().context,
            settings=settings,
            arrays_root=tmp_path / "arrays-single-shot",
            calendar_version="fixture-scale",
        )
        assert single_shot.attempt_rows == recorded.registry.attempt_rows
        assert single_shot.array_pointers == recorded.registry.array_pointers
        assert single_shot.counts == recorded.registry.counts
        assert _registry_identity(
            recorded_registry,
            "P2-PERR-SUCCESS",
            arrays_root=tmp_path / "arrays-recorded",
            global_event_order=False,
        ) == _registry_identity(
            old_registry,
            "P2-PERR-SUCCESS",
            arrays_root=tmp_path / "arrays-single-shot",
            global_event_order=False,
        )
    finally:
        recorded_registry.close()
        old_registry.close()


def test_a_single_round_campaigns_registry_is_byte_identical_to_the_single_shot_write(
    tmp_path: Path,
) -> None:
    """The certified one-round shape: the same rows **in the same global order** as today.

    One round is the certified path. Its per-round recording fires right after the round closes,
    which for one round is after every authorization the run makes and before any record write — the
    same sequence the single-shot write had — so every attempt event in the whole append-only log
    (not only each entity's own transitions, but the global insertion order) and every row agree
    with a direct single-shot recording of the same unrecorded aggregate. The campaign-scoped
    authorizations are the unchanged budget's stream (the unrecorded baseline has none, so they are
    asserted on the recorded run separately).
    """
    spec, spec_path = short_span_spec(tmp_path)
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id="P2-PERR-ONE"
    )
    settings = _settings(spec, spec_path)
    recorded_registry = open_registry(tmp_path / "recorded.sqlite")
    old_registry = open_registry(tmp_path / "single-shot.sqlite")
    try:
        register_campaign(recorded_registry, campaign_id="P2-PERR-ONE", code_commit=CODE_COMMIT)
        recorded = _run(
            registry=recorded_registry,
            site=site,
            spec=spec,
            spec_path=spec_path,
            provider=FakeProvider(),
            rounds=1,
            campaign_id="P2-PERR-ONE",
            arrays_root=tmp_path / "arrays-recorded",
        )
        assert recorded.outcome.execution.round_executions == ()
        _assert_governance_stream(recorded_registry, "P2-PERR-ONE", result=recorded)
        unrecorded = _run(
            registry=None,
            site=site,
            spec=spec,
            spec_path=spec_path,
            provider=FakeProvider(),
            rounds=1,
            campaign_id="P2-PERR-ONE",
            arrays_root=None,
        )
        register_campaign(old_registry, campaign_id="P2-PERR-ONE", code_commit=CODE_COMMIT)
        record_campaign_trials(
            registry=old_registry,
            execution=unrecorded.outcome.execution,
            context=site.world().context,
            settings=settings,
            arrays_root=tmp_path / "arrays-single-shot",
            calendar_version="fixture-scale",
        )
        assert _registry_identity(
            recorded_registry,
            "P2-PERR-ONE",
            arrays_root=tmp_path / "arrays-recorded",
            global_event_order=True,
        ) == _registry_identity(
            old_registry,
            "P2-PERR-ONE",
            arrays_root=tmp_path / "arrays-single-shot",
            global_event_order=True,
        )
        # the recording the entry returns is the shared object's arithmetic, unchanged
        assert recorded.registry is not None
        assert recorded.registry.counts == registry_counts(recorded_registry, "P2-PERR-ONE")
        assert recorded.registry.as_mapping()["unique_evaluated_specifications"] == (
            recorded.unique_evaluations_used
        )
    finally:
        recorded_registry.close()
        old_registry.close()


def test_the_reuse_guard_resolves_a_refused_campaigns_round_one_evaluation(
    tmp_path: Path,
) -> None:
    """A refused campaign's completed evaluations are now visible to the reuse guard.

    The refused campaign's round 1 evaluated the fixture's twelve executable specifications under
    the funding panel (D174; the pre-panel count was nine); before the fix none of those rows
    existed, so a later campaign on the same tape could not resolve them ([G p.26]: the evaluation
    is cacheable, the attempt stays in the log). The receipt is written after the refusal exactly as
    a caller can write it (the receipt is the guard's input-identity proof, and the entry
    deliberately does not write it); the second campaign then reuses all twelve and walks nothing.
    """
    spec, spec_path = short_span_spec(tmp_path)
    site, _panel, _fixture, _root = synthetic_site(
        tmp_path, spec=spec, spec_path=spec_path, campaign_id="P2-PERR-REFUSED"
    )
    registry = open_registry(tmp_path / "registry.sqlite")
    try:
        register_campaign(registry, campaign_id="P2-PERR-REFUSED", code_commit=CODE_COMMIT)
        with pytest.raises(ProposerError):
            _run(
                registry=registry,
                site=site,
                spec=spec,
                spec_path=spec_path,
                provider=_SecondRoundMalformedProvider(),
                rounds=2,
                arrays_root=tmp_path / "arrays-refused",
            )
        prior_rows = _attempt_rows(registry, "P2-PERR-REFUSED")
        prior_evaluated = [
            row
            for row in prior_rows
            if row["return_vector"] == 1 and "-N" not in str(row["attempt_id"])
        ]
        assert len(prior_evaluated) == 12
        # the receipt proves what the prior attempts ran at (the refused campaign never reached
        # the CLI's receipt write; a caller may write it, and the guard reads nothing else)
        write_campaign_receipt(
            registry,
            campaign_receipt(
                campaign_id="P2-PERR-REFUSED",
                site=site,
                spec=spec,
                spec_path=spec_path,
                code_commit=CODE_COMMIT,
                uv_lock_path=REPO / "uv.lock",
                calendar_version="fixture-scale",
            ),
            code_commit=CODE_COMMIT,
        )
        register_campaign(registry, campaign_id="P2-PERR-REUSE", code_commit=CODE_COMMIT)
        second = _run(
            registry=registry,
            site=site,
            spec=spec,
            spec_path=spec_path,
            provider=FakeProvider(),
            rounds=1,
            campaign_id="P2-PERR-REUSE",
            arrays_root=tmp_path / "arrays-reuse",
            reuse=True,
        )
        assert second.outcome.execution.counts.evaluations_attempted == 0
        assert second.outcome.execution.counts.unique_evaluations_used == 0
        assert second.outcome.record["reuse"]["evaluations_reused"] == 12
        duplicates = [
            row for row in _attempt_rows(registry, "P2-PERR-REUSE") if row["outcome"] == "duplicate"
        ]
        assert len(duplicates) == 12
        prior_trials = {str(row["trial_id"]) for row in prior_evaluated}
        assert {str(row["reuses_evaluation_of"]) for row in duplicates} == prior_trials
        assert all(row["return_vector"] == 0 for row in duplicates)
    finally:
        registry.close()
