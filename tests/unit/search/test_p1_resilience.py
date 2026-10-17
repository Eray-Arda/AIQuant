"""The live-proposer resilience package: the bounded re-ask policy and the prompt clarification.

The first live smoke call (2026-10-16, DeepSeek) was refused with ``RESPONSE_MALFORMED`` on
``hypotheses[0].variants[0].declared_parameters.portfolio`` - the block key ``portfolio`` declared
where a tunable symbol with an exact numeric value belongs - and that single refusal would have
killed a campaign, because no re-ask policy existed. The **critic's live path** had the identical
gap (``runner.py``'s ``review`` unguarded), so the same bounded policy is mirrored there. Design:
``docs/phase1_llm_proposer.md`` sections 8.1 and 8.5, ``specs/lpr_design.md``.

What is asserted here, all offline through the scripted stub provider and the in-process fake:

* a completed call whose response the parser refuses (``RESPONSE_MALFORMED``/``CARD_*`` for the
  proposer, ``RESPONSE_MALFORMED``/``CRITIC_CHECK_MISSING`` for the critic) is re-asked with the
  same prompt and the same seed, and **both attempts are recorded**;
* all attempts malformed ⇒ the role still refuses at the cap, with every attempt recorded;
* the two malformed shapes the live call exposed (a dict-form ``declared_parameters`` and a list
  pair with a non-numeric value) refuse with the existing typed code;
* cost accounting sums over the attempts (the spend is not a lower bound);
* the policy versions and the attempt counts appear in the recorded, session and campaign evidence
  (the pins read the **current** policy version - v13 since the 2026-10-18 gross-limit literal
  delta, ``docs/phase1_llm_proposer.md`` section 20, after the rolling-signature sentence of
  section 19, the windowed-field and operator-set paragraph of section 18, the declared-symbol
  converse rule of section 17, the at-least-one-variant rule of section 16, the expressibility
  sentence of section 15, the negation sentence of section 14, the card either-or rule of
  section 13, the width nudge of section 10 and the scale-aware example of section 11 - so a
  prompt change fails here until the pins move);
* the caps are declared constants: no constructor knob, no CLI knob;
* a refusal outside the policy (a ceiling breach, an unknown requested check, a provider failure)
  is never re-asked, a well-formed response is never re-asked, and a **verdict** - accepting or
  rejecting - is never re-asked.

No test here makes a live call or sets an API key.
"""

from __future__ import annotations

import inspect
import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest
from proposer_support import (
    READABLE_FIELDS,
    SEED,
    WINDOW_GRID_DAYS,
    StubProvider,
    bare_variant_proposal,
    discovery_summary,
    frozen_fixture_spec,
    frozen_spec_file,
    limits_for,
    limits_from_spec,
    proposal_limits,
    proposal_response,
    propose_for_campaign,
    proposer_request,
    run_fixture_campaign,
)

from aiquant.search.dsl import compile_source
from aiquant.search.proposer import (
    CARD_FIELDS,
    CRITIC_CHECKS_DECLARED,
    CRITIC_REASK_REFUSALS,
    CRITIC_SYSTEM_PROMPT,
    FAKE_MODEL_ID,
    LLM_CRITIC_VERSION,
    LLM_PROPOSER_POLICY_VERSION,
    MAX_CRITIC_ATTEMPTS,
    MAX_PROPOSER_ATTEMPTS,
    REASK_REFUSALS,
    CallRecord,
    FakeProvider,
    LlmCritic,
    LlmProposer,
    ProposalLimits,
    Provider,
    parse_response,
)
from aiquant.search.proposer.cli import EXIT_OK, build_parser, main
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.prompt import SYSTEM_PROMPT, variant_from_mapping
from aiquant.search.proposer.providers import CompletionUsage

LIMITS = ProposalLimits(
    max_hypotheses=20,
    max_variants_per_hypothesis=5,
    unique_evaluations_max=1000,
    readable_fields=READABLE_FIELDS,
    window_grid_days=WINDOW_GRID_DAYS,
)


def complete_card() -> dict[str, object]:
    """A complete seven-field card (the response's required shape)."""
    return {field: {"value": f"{field} is stated", "null_reason": None} for field in CARD_FIELDS}


def valid_variant_row(*, name: str = "trend_w2") -> dict[str, object]:
    """One well-formed variant row (parses; the proposer tests do not compile it)."""
    return {
        "name": name,
        "source": "rank(momentum(close, days=2d))",
        "declared_windows_days": [2],
        "declared_parameters": [],
    }


def response_with_variant(
    variant_row: dict[str, object], *, card: dict[str, object] | None = None
) -> str:
    """A one-hypothesis response carrying the declared variant row."""
    row: dict[str, object] = {
        "family": "trend",
        "card": complete_card() if card is None else card,
        "variants": [variant_row],
    }
    return json.dumps({"hypotheses": [row]}, sort_keys=True)


def live_malformed_response() -> str:
    """The first live call's own refusal shape: the block key declared with its category value.

    The live refusal was ``RESPONSE_MALFORMED`` on
    ``hypotheses[0].variants[0].declared_parameters.portfolio is not an exact number: Invalid
    literal for Fraction: 'top_bottom_quintile'`` - the model took ``portfolio`` from the request's
    discovery summary / the [G p.27] block and declared it as a tunable parameter.
    """
    return response_with_variant(
        {
            "name": "trend_w2",
            "source": "rank(momentum(close, days=2d))",
            "declared_windows_days": [2],
            "declared_parameters": [["portfolio", "top_bottom_quintile"]],
        }
    )


def dict_form_malformed_response() -> str:
    """The adjacent shape: ``declared_parameters`` as an object instead of the required list."""
    return response_with_variant(
        {
            "name": "trend_w2",
            "source": "rank(momentum(close, days=2d))",
            "declared_windows_days": [2],
            "declared_parameters": {"portfolio": "top_bottom_quintile"},
        }
    )


def card_missing_response() -> str:
    """A response that omits one of the seven card fields (``CARD_FIELD_MISSING``)."""
    incomplete = {
        field: entry for field, entry in complete_card().items() if field != "what_is_predicted"
    }
    return response_with_variant(valid_variant_row(), card=incomplete)


def proposer(provider: Provider, limits: ProposalLimits = LIMITS) -> LlmProposer:
    """An LLM proposer over the declared provider and the fixture summary."""
    return LlmProposer(provider, limits, seed=SEED, summary=discovery_summary())


# ------------------------------------------------------------------------- the bounded re-ask
@pytest.mark.parametrize(
    ("malformed", "code"),
    [
        (live_malformed_response(), "RESPONSE_MALFORMED"),
        (card_missing_response(), "CARD_FIELD_MISSING"),
    ],
    ids=["response_malformed", "card_field_missing"],
)
def test_a_malformed_first_attempt_is_reasked_and_the_recording_shows_both(
    malformed: str, code: str
) -> None:
    """Malformed-then-good recovers; the record shows attempt 1 refused and attempt 2 parsed."""
    provider = StubProvider([malformed, proposal_response()])
    llm = proposer(provider)
    limits = proposal_limits()
    proposals = propose_for_campaign(llm, proposer_request(limits=limits))
    assert len(proposals) == 1, "the re-ask's proposals are what the caller receives"
    recording = llm.last_recording
    assert recording is not None
    assert len(recording.calls) == 2
    first, second = recording.calls
    assert first.attempt_index == 1
    assert first.refusal_code == code
    assert second.attempt_index == 2
    assert second.refusal_code is None
    assert first.prompt_hash == second.prompt_hash, "the re-ask sends the same prompt"
    assert first.response_sha256 != second.response_sha256, "the model answered differently"
    assert provider.calls[0] == provider.calls[1], "same prompt, same seed, same decoding"
    assert recording.reattempts == 1
    assert recording.refused_calls == 1
    assert recording.prompt_hash != first.prompt_hash, (
        "the campaign's hash covers both attempts (the multi-call recipe)"
    )


def test_all_attempts_malformed_refuses_with_the_cap_reached_and_every_attempt_recorded() -> None:
    """The cap is reached and the refusal stands: nothing is fabricated, everything is recorded."""
    provider = StubProvider([live_malformed_response()] * MAX_PROPOSER_ATTEMPTS)
    llm = proposer(provider)
    with pytest.raises(ProposerError) as excinfo:
        propose_for_campaign(llm, proposer_request(limits=proposal_limits()))
    assert excinfo.value.code is ProposerRefusal.RESPONSE_MALFORMED
    assert provider.remaining == 0, "the cap is reached, not exceeded"
    assert len(provider.calls) == MAX_PROPOSER_ATTEMPTS
    recording = llm.last_recording
    assert recording is not None
    assert [call.attempt_index for call in recording.calls] == [1, 2, MAX_PROPOSER_ATTEMPTS]
    assert [call.refusal_code for call in recording.calls] == ["RESPONSE_MALFORMED"] * len(
        recording.calls
    )
    assert recording.reattempts == MAX_PROPOSER_ATTEMPTS - 1
    assert recording.refused_calls == MAX_PROPOSER_ATTEMPTS
    assert len({call.prompt_hash for call in recording.calls}) == 1, (
        "every attempt carried the same prompt"
    )


@pytest.mark.parametrize(
    ("malformed", "markers"),
    [
        (live_malformed_response(), ("is not an exact number", "top_bottom_quintile")),
        (dict_form_malformed_response(), ("must be a list of [name, value] pairs",)),
    ],
    ids=["non_numeric_pair", "dict_form"],
)
def test_the_live_malformed_declared_parameters_shapes_refuse_with_response_malformed(
    malformed: str, markers: tuple[str, ...]
) -> None:
    """The parser still refuses both live shapes with its existing typed code, never repairing."""
    limits = proposal_limits()
    request = proposer_request(limits=limits)
    with pytest.raises(ProposerError) as excinfo:
        parse_response(malformed, request=request, limits=limits)
    assert excinfo.value.code is ProposerRefusal.RESPONSE_MALFORMED
    assert "declared_parameters" in str(excinfo.value)
    for marker in markers:
        assert marker in str(excinfo.value)


def test_a_ceiling_breach_is_not_reasked() -> None:
    """A frozen-ceiling breach propagates on its first refusal (it is not a shape error)."""
    limits = proposal_limits(max_hypotheses=1)
    two_hypotheses = json.dumps(
        {
            "hypotheses": [
                {"family": "trend", "card": complete_card(), "variants": [valid_variant_row()]},
                {
                    "family": "cross_sectional_momentum",
                    "card": complete_card(),
                    "variants": [valid_variant_row(name="cross_sectional_momentum_w2")],
                },
            ]
        },
        sort_keys=True,
    )
    provider = StubProvider([two_hypotheses, proposal_response()])
    llm = proposer(provider)
    with pytest.raises(ProposerError) as excinfo:
        propose_for_campaign(llm, proposer_request(limits=limits))
    assert excinfo.value.code is ProposerRefusal.PROPOSAL_LIMIT_EXCEEDED
    assert len(provider.calls) == 1, "one call: a ceiling breach is refused immediately"
    recording = llm.last_recording
    assert recording is not None
    assert len(recording.calls) == 1
    assert recording.calls[0].refusal_code == "PROPOSAL_LIMIT_EXCEEDED"
    assert recording.calls[0].attempt_index == 1
    assert recording.reattempts == 0


def test_a_provider_failure_is_not_reasked_and_records_nothing() -> None:
    """A call that never returned was never answered: no re-ask, no record."""
    failure = ProposerError("the provider timed out", ProposerRefusal.PROVIDER_TIMEOUT)
    provider = StubProvider([failure, proposal_response()])
    llm = proposer(provider)
    with pytest.raises(ProposerError) as excinfo:
        propose_for_campaign(llm, proposer_request(limits=proposal_limits()))
    assert excinfo.value.code is ProposerRefusal.PROVIDER_TIMEOUT
    assert len(provider.calls) == 1
    assert provider.remaining == 1
    assert llm.last_recording is None


def test_a_well_formed_response_is_never_reasked() -> None:
    """The healthy path costs one call: the policy only ever re-asks a refused response."""
    provider = FakeProvider()
    llm = proposer(provider)
    propose_for_campaign(llm, proposer_request(limits=proposal_limits()))
    assert len(provider.calls) == 1
    recording = llm.last_recording
    assert recording is not None
    assert recording.reattempts == 0
    assert recording.refused_calls == 0


def test_the_recorded_cost_sums_every_attempt_not_just_the_last() -> None:
    """Each attempt is billed and priced: the campaign's cost is the sum, never a lower bound."""
    per_attempt = Decimal("0.000922")
    provider = StubProvider(
        [live_malformed_response(), proposal_response()],
        usage=CompletionUsage(prompt_tokens=1024, completion_tokens=2048),
        model_id=FAKE_MODEL_ID,
    )
    llm = proposer(provider)
    propose_for_campaign(llm, proposer_request(limits=proposal_limits()))
    recording = llm.last_recording
    assert recording is not None
    assert [call.cost_estimate for call in recording.calls] == [per_attempt, per_attempt]
    assert recording.prompt_tokens == 2048
    assert recording.completion_tokens == 4096
    assert recording.cost_estimate == per_attempt * 2
    assert recording.to_mapping()["model_cost_per_campaign"] == str(per_attempt * 2)
    assert recording.to_mapping()["reattempts"] == 1


# --------------------------------------------------------------------- the recorded evidence
def test_the_recording_names_the_reask_policy_version() -> None:
    """PD53: the recording names the policy that billed it - v13, never a silent edit."""
    llm = proposer(StubProvider([proposal_response()]))
    propose_for_campaign(llm, proposer_request(limits=proposal_limits()))
    assert LLM_PROPOSER_POLICY_VERSION == "llm-p1-proposer-v13"
    assert llm.policy_version == "llm-p1-proposer-v13"
    recording = llm.last_recording
    assert recording is not None
    assert recording.policy_version == "llm-p1-proposer-v13"
    assert recording.to_mapping()["policy_version"] == "llm-p1-proposer-v13"


def test_the_campaign_record_carries_the_bumped_policy_version(tmp_path: Path) -> None:
    """The version reaches the C6 record through the existing field (no record-shape change)."""
    llm = LlmProposer(FakeProvider(), limits_from_spec(), seed=SEED, summary=discovery_summary())
    outcome = run_fixture_campaign(tmp_path, llm, campaign_id="P1-LPR-CAMP")
    record = outcome.record
    assert record["proposer_policy_version"] == "llm-p1-proposer-v13"
    assert record["proposer_policy_version"] == llm.policy_version
    assert record["prompt_hash"] == llm.prompt_hash
    assert record["prompt_hash_reason"] is None


def test_the_dry_run_session_evidence_names_the_policy_and_the_attempts(
    tmp_path: Path, capsys: object
) -> None:
    """The dry run's printed session evidence carries both re-ask fields."""
    spec = frozen_spec_file(tmp_path)
    code = main(
        [
            "--dry-run",
            "--provider",
            "fake",
            "--spec",
            str(spec),
            "--out-dir",
            str(tmp_path / "world"),
            "--seed",
            "20261012",
        ]
    )
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert code == EXIT_OK
    assert '"policy_version": "llm-p1-proposer-v13"' in captured.out
    assert '"reattempts": 0' in captured.out


# --------------------------------------------------------------------------- the cap's shape
def test_the_cap_is_a_declared_constant_with_no_constructor_or_cli_knob() -> None:
    """The policy is fixed in code: one attempt plus two re-asks, for every caller."""
    assert MAX_PROPOSER_ATTEMPTS == 3
    assert (
        frozenset(
            {
                ProposerRefusal.RESPONSE_MALFORMED,
                ProposerRefusal.CARD_FIELD_MISSING,
                ProposerRefusal.CARD_FIELD_EMPTY,
                ProposerRefusal.CARD_NULL_WITHOUT_REASON,
                ProposerRefusal.CARD_REASON_WITHOUT_NULL,
            }
        )
        == REASK_REFUSALS
    )
    parameters = set(inspect.signature(LlmProposer.__init__).parameters)
    assert parameters == {
        "self",
        "provider",
        "limits",
        "seed",
        "summary",
        "policy_version",
        "max_output_tokens",
    }, "no attempt/retry knob on the constructor"
    help_text = build_parser().format_help().lower()
    for word in ("attempt", "retry", "re-ask", "reask"):
        assert word not in help_text, f"the CLI exposes no {word!r} knob"


def test_an_attempt_index_below_one_is_refused_and_the_field_is_required() -> None:
    """The record shape's new invariant: an attempt index counts from 1 and is never defaulted."""
    kwargs: dict[str, object] = {
        "call_index": 1,
        "attempt_index": 1,
        "subject_id": "P1-TEST-0001",
        "prompt_hash": "a" * 64,
        "response_sha256": "b" * 64,
        "provider": "stub",
        "model_id": "stub-model-v1",
        "model_version": "stub-model-v1",
        "proposer_seed": SEED,
        "proposer_seed_reason": None,
        "prompt_tokens": 1,
        "completion_tokens": 1,
        "tokens_reason": None,
        "cost_estimate": Decimal("0.000001"),
        "cost_reason": None,
    }
    record = CallRecord(**kwargs)  # type: ignore[arg-type]
    assert record.attempt_index == 1
    assert record.to_mapping()["attempt_index"] == 1
    missing = {key: value for key, value in kwargs.items() if key != "attempt_index"}
    with pytest.raises(TypeError):
        CallRecord(**missing)  # type: ignore[arg-type]
    with pytest.raises(ProposerError) as excinfo:
        CallRecord(**{**kwargs, "attempt_index": 0})  # type: ignore[arg-type]
    assert excinfo.value.code is ProposerRefusal.RESPONSE_MALFORMED
    assert "counts from 1" in str(excinfo.value)


# ---------------------------------------------------------------------------- the prompt fix
def test_the_prompt_states_the_declared_parameter_semantics_and_a_well_formed_example() -> None:
    """The clarification is in the prompt, and its example variant passes the parser and compiler.

    The example is extracted from the prompt text itself and fed through the real
    ``variant_from_mapping`` and ``compile_source``: the shape the prompt teaches is the shape the
    pipeline accepts (the live model's block-key/category confusion cannot be taught by it).
    """
    assert "[symbol, value]" in SYSTEM_PROMPT
    assert "[[str, number]]" in SYSTEM_PROMPT
    for block_key in ("strategy", "score", "mask", "portfolio", "gross_limit"):
        assert block_key in SYSTEM_PROMPT
    marker = "Example variant:\n"
    start = SYSTEM_PROMPT.index(marker) + len(marker)
    end = SYSTEM_PROMPT.index("\n", start)
    example = json.loads(SYSTEM_PROMPT[start:end])
    assert isinstance(example, dict)
    variant = variant_from_mapping(example, family="trend", where="the prompt example")
    assert variant.declared_parameters == (("floor", Fraction(1_000_000)),), (
        "the example's one declared parameter is the tunable symbol with its exact value "
        "(policy v5: the scale-plausible liquidity floor)"
    )
    assert variant.declared_windows_days == (2,), (
        "the corrected example's only window is the score line's days=2d"
    )
    compiled = compile_source(variant.source, limits=limits_for(frozen_fixture_spec()))
    assert compiled.canonical_hash


# ------------------------------------------------------------- the critic's mirror of the policy
def critique_body(*, accepted: bool = True) -> str:
    """A well-formed review: the four frozen checks, each with a boolean and a reason."""
    return json.dumps(
        {
            "checks": {
                name: {"passed": accepted, "reason": f"{name} holds or fails"}
                for name in CRITIC_CHECKS_DECLARED
            }
        },
        sort_keys=True,
    )


def partial_critique_body() -> str:
    """A review that omits one frozen check (``CRITIC_CHECK_MISSING``)."""
    full = {name: {"passed": True, "reason": f"{name} holds"} for name in CRITIC_CHECKS_DECLARED}
    partial = {name: entry for name, entry in full.items() if name != "falsifiability"}
    return json.dumps({"checks": partial}, sort_keys=True)


@pytest.mark.parametrize(
    ("malformed", "code"),
    [
        (partial_critique_body(), "CRITIC_CHECK_MISSING"),
        ("not JSON at all", "RESPONSE_MALFORMED"),
    ],
    ids=["critic_check_missing", "response_malformed"],
)
def test_a_malformed_critique_is_reasked_and_the_ledger_shows_both(
    malformed: str, code: str
) -> None:
    """Malformed-then-good recovers; the ledger shows attempt 1 refused and attempt 2 parsed."""
    provider = StubProvider([malformed, critique_body()])
    critic = LlmCritic(provider, seed=SEED)
    outcome = critic.review(bare_variant_proposal())
    assert outcome.accepted is True
    assert len(provider.calls) == 2
    assert provider.calls[0] == provider.calls[1], "same prompt, same seed, same decoding"
    calls = critic.ledger.calls
    assert len(calls) == 2
    assert [call.attempt_index for call in calls] == [1, 2]
    assert calls[0].refusal_code == code
    assert calls[1].refusal_code is None
    assert calls[0].prompt_hash == calls[1].prompt_hash, "the re-ask sends the same prompt"
    assert calls[0].response_sha256 != calls[1].response_sha256, "the model answered differently"
    assert critic.ledger.reattempts == 1
    assert len(critic.ledger.verdicts) == 1, "the recovered review records exactly one verdict"


def test_all_critique_attempts_malformed_refuses_at_the_cap_with_every_attempt_recorded() -> None:
    """The cap is reached and the refusal stands: no verdict is recorded, every attempt is."""
    provider = StubProvider([partial_critique_body()] * MAX_CRITIC_ATTEMPTS)
    critic = LlmCritic(provider, seed=SEED)
    with pytest.raises(ProposerError) as excinfo:
        critic.review(bare_variant_proposal())
    assert excinfo.value.code is ProposerRefusal.CRITIC_CHECK_MISSING
    assert provider.remaining == 0, "the cap is reached, not exceeded"
    assert len(provider.calls) == MAX_CRITIC_ATTEMPTS
    calls = critic.ledger.calls
    assert [call.attempt_index for call in calls] == [1, 2, MAX_CRITIC_ATTEMPTS]
    assert all(call.refusal_code == "CRITIC_CHECK_MISSING" for call in calls)
    assert critic.ledger.reattempts == MAX_CRITIC_ATTEMPTS - 1
    assert critic.ledger.verdicts == [], "a refused review records no verdict"


def test_the_ledger_cost_sums_every_critique_attempt() -> None:
    """Each attempt is billed and priced: the reviewer's cost is the sum, never a lower bound."""
    per_attempt = Decimal("0.000922")
    provider = StubProvider(
        [partial_critique_body(), critique_body()],
        usage=CompletionUsage(prompt_tokens=1024, completion_tokens=2048),
        model_id=FAKE_MODEL_ID,
    )
    critic = LlmCritic(provider, seed=SEED)
    assert critic.review(bare_variant_proposal()).accepted is True
    assert [call.cost_estimate for call in critic.ledger.calls] == [per_attempt, per_attempt]
    assert critic.ledger.cost_estimate == per_attempt * 2
    assert critic.ledger.to_mapping()["model_cost_per_campaign"] == str(per_attempt * 2)
    assert critic.ledger.to_mapping()["reattempts"] == 1


def test_a_rejecting_verdict_is_never_reasked() -> None:
    """A well-formed review stands as its judgment: the policy re-asks shape errors, not verdicts.

    The fake mirrors the scripted checks, so a selection history that already represents the
    proposal's family makes it reject - and the rejection costs exactly one call, recorded once.
    """
    provider = FakeProvider()
    critic = LlmCritic(provider, represented_families=frozenset({"trend"}), seed=SEED)
    outcome = critic.review(bare_variant_proposal())
    assert outcome.accepted is False
    assert outcome.failed_checks == ("already_represented",)
    assert len(provider.calls) == 1, "a verdict is never a reason to re-ask"
    assert len(critic.ledger.calls) == 1
    assert critic.ledger.reattempts == 0
    assert critic.ledger.verdicts[0]["accepted"] is False


def test_an_unknown_requested_check_is_not_reasked_and_records_nothing() -> None:
    """The request-side boundary: a check outside the frozen four is refused, never re-asked."""
    provider = FakeProvider()
    critic = LlmCritic(provider, checks=("mechanism_coherence", "invented_check"), seed=SEED)
    with pytest.raises(ProposerError) as excinfo:
        critic.review(bare_variant_proposal())
    assert excinfo.value.code is ProposerRefusal.CRITIC_CHECK_UNKNOWN
    assert len(provider.calls) == 1, "asked once: the refusal is a boundary, not a malformed answer"
    assert critic.ledger.calls == []
    assert critic.ledger.verdicts == []


def test_the_critic_policy_identity_moved_to_v2_and_the_two_caps_agree() -> None:
    """PD53's version rule is prompt-driven: the critic's prompt changed, so v2 stands.

    Section 12's polarity fix changed the reviewer's fixed text and its request block (the four
    checks are PASS conditions under one `passed` convention; the block publishes the
    available-input vocabulary), so `LLM_CRITIC_VERSION` moved v1 -> v2 - the same rule that left
    the version at v1 under the re-ask, which changed no prompt, check or input. The paired caps
    are pinned equal so neither role's policy can drift from the other's silently, and the re-ask
    structure rides under v2 exactly as it did under v1.
    """
    assert LLM_CRITIC_VERSION == "llm-p1-critic-v3"
    assert MAX_CRITIC_ATTEMPTS == MAX_PROPOSER_ATTEMPTS == 3
    assert (
        frozenset({ProposerRefusal.RESPONSE_MALFORMED, ProposerRefusal.CRITIC_CHECK_MISSING})
        == CRITIC_REASK_REFUSALS
    )
    critic = LlmCritic(StubProvider([critique_body()]), seed=SEED)
    critic.review(bare_variant_proposal())
    assert critic.ledger.verdicts[0]["version"] == LLM_CRITIC_VERSION, (
        "the verdict row names the version that produced it"
    )
    assert critic.ledger.calls[0].attempt_index == 1


def test_the_critic_text_states_every_check_as_a_pass_condition() -> None:
    """The section-12 fix, pinned on the fixed text itself: PASS conditions, one convention.

    The live smoke's defect: v1 posed the checks as questions ("is the family already represented
    in the declared selection history?") while the schema demands `{"passed": bool, ...}`, and a
    reviewer answering literally recorded the scripted critic's polarity inverted. The fixed text
    now states one convention and one PASS condition per check, so a literal reader cannot mistake
    "the family is NOT represented" for a failure of `already_represented`.
    """
    assert "`passed` is true exactly when the check's PASS condition holds" in CRITIC_SYSTEM_PROMPT
    # each of the four frozen checks is declared with its name and its PASS condition, in order
    check_lines = [line for line in CRITIC_SYSTEM_PROMPT.splitlines() if line.startswith("  ")]
    assert len(check_lines) == len(CRITIC_CHECKS_DECLARED)
    for line, name in zip(check_lines, CRITIC_CHECKS_DECLARED, strict=True):
        assert line.startswith(f"  {name} - PASS when "), line
    # the polarity that was live-broken: a new family passes the duplication check
    assert (
        "already_represented - PASS when the family is NOT already represented in the declared "
        "selection history (this check exists to stop duplicates; a new family passes)."
        in CRITIC_SYSTEM_PROMPT
    )
    # the closed-set rule for the unavailable-input check, and the never-invent rule
    assert "a source that uses those operators does not fail" in CRITIC_SYSTEM_PROMPT
    assert "only a data field or window outside the declared set does" in CRITIC_SYSTEM_PROMPT
    assert "never invent one" in CRITIC_SYSTEM_PROMPT
    # the question forms that produced the inversion are gone, and no check is posed as a question
    assert "?" not in CRITIC_SYSTEM_PROMPT
    # the [G p.28] citation and the recorded-evidence sentences are the v1 text's, verbatim
    assert "([G p.28])" in CRITIC_SYSTEM_PROMPT
    assert (
        "Your verdict is RECORDED EVIDENCE: it can neither promote nor demote a candidate. The "
        "frozen decision function alone promotes." in CRITIC_SYSTEM_PROMPT
    )
    # the JSON shape is unchanged
    assert (
        '{"checks": {"<check name>": {"passed": bool, "reason": str}, ...}}' in CRITIC_SYSTEM_PROMPT
    )


def test_the_literal_not_represented_answer_is_the_acceptance_it_states() -> None:
    """The polarity, end to end: what the model writes is what is recorded, both ways.

    A reviewer that answers "the family is not yet represented" with `passed: true` is recorded as
    an **acceptance** - the scripted critic's own polarity for the same proposal - and the same
    sentence with `passed: false` is recorded as a rejection. The recording is literal (PD54: a
    verdict is the reviewer's declared evidence); the fix is that the fixed text no longer invites
    the second reading of the first answer.
    """
    from aiquant.campaigns.critic import ScriptedCritic

    accepted_reason = (
        "the declared selection history shows no represented families, so the family is not yet "
        "represented"
    )
    rows = {name: {"passed": True, "reason": f"{name} holds"} for name in CRITIC_CHECKS_DECLARED}
    rows["already_represented"] = {"passed": True, "reason": accepted_reason}
    accepting = LlmCritic(StubProvider([json.dumps({"checks": rows}, sort_keys=True)]), seed=SEED)
    outcome = accepting.review(bare_variant_proposal())
    assert outcome.accepted is True
    assert outcome.code is None
    assert dict(outcome.checks)["already_represented"] is True
    assert accepting.ledger.verdicts[0]["accepted"] is True
    recorded_checks = accepting.ledger.verdicts[0]["checks"]
    assert isinstance(recorded_checks, dict)
    assert recorded_checks["already_represented"] is True
    assert accepting.evidence[0]["detail"] == "every check passed", (
        "an accepted review carries the scripted critic's own acceptance sentence"
    )
    # the reference semantics agree: the same proposal, same (empty) history
    assert ScriptedCritic().review(bare_variant_proposal()).accepted is True
    # the inverted literal answer records a rejection - the recording mirrors it, it does not fix it
    rows["already_represented"] = {"passed": False, "reason": accepted_reason}
    inverted = LlmCritic(StubProvider([json.dumps({"checks": rows}, sort_keys=True)]), seed=SEED)
    refused = inverted.review(bare_variant_proposal())
    assert refused.accepted is False
    assert refused.failed_checks == ("already_represented",)
    assert inverted.evidence[0]["detail"] == accepted_reason, (
        "a rejected review's recorded detail is the reviewer's own sentence, verbatim"
    )
    assert ScriptedCritic().review(bare_variant_proposal()).accepted is not refused.accepted, (
        "the inverted answer is exactly the smoke's disagreement with the reference critic"
    )
