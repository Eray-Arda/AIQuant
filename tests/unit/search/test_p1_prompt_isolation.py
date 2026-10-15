"""The prompt is discovery-only by construction: no validation/holdout content can reach it.

PD55 (``docs/plan_phase1.md``) and [G p.21] ("It receives no validation ranking or holdout
metrics"): the proposer sees only discovery-region summaries and the campaign's recorded feedback
payload. The isolation is asserted at three levels, so it is not a matter of convention:

1. **type level** - the prompt builder takes exactly one envelope whose content fields are C1's
   redacted :class:`~aiquant.holdout.seal.ProposerContext` and the recorded
   :class:`~aiquant.campaigns.interfaces.FeedbackPayload`; the introspection here fails if a field
   is added or its type widened;
2. **runtime level** - a raw mapping (or any object that is not a redacted context) is refused with
   ``PROMPT_CONTEXT_NOT_REDACTED`` before a prompt exists, both in the envelope constructor and in
   the proposer's summary source;
3. **C1 level** - the typed redaction itself refuses a payload that names validation or holdout
   information, which is what makes point 1 meaningful: the only way to build the summary is
   through :func:`aiquant.holdout.seal.build_proposer_context`.

The rendered prompt is then checked field by field: its discovery block is the redacted summary's
own projection, and its feedback block is the recorded payload verbatim.
"""

from __future__ import annotations

import json
from typing import Any, get_type_hints

import pytest
from proposer_support import (
    SEED,
    discovery_summary,
    feedback_payload,
    propose_for_campaign,
    proposer_request,
)

from aiquant.campaigns.interfaces import FeedbackPayload, ProposerRequest
from aiquant.holdout.seal import (
    ALLOWED_PROPOSER_HOLDOUT_KEY,
    FORBIDDEN_PROPOSER_KEY_PREFIXES,
    ProposerContext,
    SealedAccessError,
    build_proposer_context,
)
from aiquant.registry.codes import RefusalCode
from aiquant.search.proposer import (
    FakeProvider,
    LlmProposer,
    PromptEnvelope,
    ProposalLimits,
    build_prompt,
)
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.prompt import (
    CARD_FIELDS,
    REQUEST_CLOSE,
    REQUEST_OPEN,
    redacted_feedback,
)


def _block(prompt_text: str) -> dict[str, Any]:
    """The canonical request block of a rendered prompt, decoded."""
    start = prompt_text.find(REQUEST_OPEN)
    end = prompt_text.find(REQUEST_CLOSE)
    assert start != -1
    assert end > start
    decoded = json.loads(prompt_text[start + len(REQUEST_OPEN) : end].strip())
    assert isinstance(decoded, dict)
    return decoded


def _forbidden_names(value: object, *, depth: int = 0) -> list[str]:
    """Every key at any depth whose name is validation/holdout/sealed (C1's own prefix rule).

    The one permitted slot is C1's typed status key at the top level of the summary; anything else
    with a forbidden prefix is a leak.
    """
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            name = str(key)
            allowed = depth == 0 and name.lower() == ALLOWED_PROPOSER_HOLDOUT_KEY
            if not allowed and any(
                name.lower().startswith(prefix) for prefix in FORBIDDEN_PROPOSER_KEY_PREFIXES
            ):
                found.append(name)
            found.extend(_forbidden_names(child, depth=depth + 1))
    elif isinstance(value, (list, tuple)):
        for child in value:
            found.extend(_forbidden_names(child, depth=depth + 1))
    return found


def test_the_prompt_builder_takes_only_the_typed_envelope() -> None:
    """Type-level isolation: one parameter, and content fields with the redacted types."""
    hints = get_type_hints(build_prompt)
    assert sorted(hints) == ["envelope", "return"]
    assert hints["envelope"] is PromptEnvelope
    assert hints["return"].__name__ == "Prompt"
    envelope_hints = get_type_hints(PromptEnvelope)
    assert envelope_hints["summary"] is ProposerContext
    assert envelope_hints["feedback"] == (FeedbackPayload | None)
    assert set(envelope_hints) == {
        "campaign_id",
        "world_id",
        "seed",
        "limits",
        "summary",
        "feedback",
        "schema_version",
    }


def test_a_payload_that_names_validation_or_holdout_information_cannot_build_a_summary() -> None:
    """The C1 gate the typed input relies on: it refuses the leak, at any depth."""
    with pytest.raises(SealedAccessError) as excinfo:
        build_proposer_context({"scorecard": {"holdout_net_sharpe": "1.9"}})
    assert excinfo.value.code is RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED
    with pytest.raises(SealedAccessError):
        build_proposer_context({"missingness": {"note": "validation ranking = 0.3"}})
    with pytest.raises(SealedAccessError):
        build_proposer_context({"exposure": [{"sealed_results": 1}]})


def test_an_unredacted_mapping_is_refused_where_a_context_is_required() -> None:
    """Runtime isolation: the type alone is not the guard - the constructor re-checks it."""
    with pytest.raises(ProposerError) as excinfo:
        PromptEnvelope(
            campaign_id="P1-TEST-0001",
            world_id="W-ZE",
            seed=SEED,
            limits=ProposalLimits(
                max_hypotheses=20, max_variants_per_hypothesis=5, unique_evaluations_max=1000
            ),
            summary={"missingness": {"holdout_performance": 1}},  # type: ignore[arg-type]
        )
    assert excinfo.value.code is ProposerRefusal.PROMPT_CONTEXT_NOT_REDACTED


def test_a_non_redacted_summary_source_is_refused_before_any_call() -> None:
    """The proposer refuses a builder that returns something other than a redacted context."""
    limits = ProposalLimits(
        max_hypotheses=20, max_variants_per_hypothesis=5, unique_evaluations_max=1000
    )
    provider = FakeProvider()
    proposer = LlmProposer(
        provider,
        limits,
        seed=SEED,
        summary=lambda request: {"missingness": {}},  # type: ignore[arg-type,return-value]
    )
    with pytest.raises(ProposerError) as excinfo:
        propose_for_campaign(proposer, proposer_request(limits=limits))
    assert excinfo.value.code is ProposerRefusal.PROMPT_CONTEXT_NOT_REDACTED
    assert provider.calls == [], "no prompt was sent: the refusal precedes the call"
    assert proposer.last_recording is None


def test_the_prompt_summary_is_exactly_the_redacted_context() -> None:
    """The rendered discovery block is the redacted summary's projection, and nothing else."""
    limits = ProposalLimits(
        max_hypotheses=20, max_variants_per_hypothesis=5, unique_evaluations_max=1000
    )
    summary = discovery_summary(
        missingness={"declared_source": "P1 test", "declared_decision_days": 2},
        rejection_reasons=("insufficient_valid_history",),
    )
    request = proposer_request(limits=limits)
    envelope = PromptEnvelope.for_request(request, limits=limits, summary=summary)
    block = _block(build_prompt(envelope).user)
    rendered = block["discovery_summary"]
    assert rendered["missingness"] == summary.missingness
    assert rendered["exposure"] == summary.exposure
    assert rendered["costs"] == summary.costs
    assert rendered["scorecard"] == summary.scorecard
    assert rendered["rejection_reasons"] == list(summary.rejection_reasons)
    assert rendered["holdout_access_status"] is None
    assert _forbidden_names(rendered) == []
    assert set(rendered) == {
        "missingness",
        "exposure",
        "costs",
        "scorecard",
        "rejection_reasons",
        "holdout_access_status",
    }


def test_the_prompt_feedback_block_is_the_recorded_payload() -> None:
    """The feedback the model sees is the campaign's recorded payload, field for field."""
    limits = ProposalLimits(
        max_hypotheses=20, max_variants_per_hypothesis=5, unique_evaluations_max=1000
    )
    feedback = feedback_payload()
    request = proposer_request(limits=limits, feedback=feedback)
    block = _block(
        build_prompt(
            PromptEnvelope.for_request(request, limits=limits, summary=discovery_summary())
        ).user
    )
    assert block["feedback"] == {
        "frequency": feedback.frequency,
        "content": list(feedback.content),
        "validation_feedback_to_proposer": feedback.validation_feedback_to_proposer,
    }
    assert block["campaign"] == {
        "campaign_id": request.campaign_id,
        "world_id": request.world_id,
        "seed": request.seed,
    }
    assert block["limits"]["card_fields"] == list(CARD_FIELDS)
    assert _forbidden_names(block["discovery_summary"]) == []


def test_no_request_type_can_carry_validation_or_holdout_performance() -> None:
    """The request the proposer receives has no performance slot, and its one named rule is a rule.

    ``FeedbackPayload.validation_feedback_to_proposer`` is the frozen ``[G p.35]`` **rule** leaf
    (its value is ``forbidden``), recorded so the payload is auditable; it is not validation data,
    and no other field of either type names a validation or holdout quantity.
    """
    request_fields = set(ProposerRequest.__dataclass_fields__)
    assert request_fields == {
        "campaign_id",
        "world_id",
        "seed",
        "max_hypotheses",
        "max_variants_per_hypothesis",
        "feedback",
    }
    payload_fields = set(FeedbackPayload.__dataclass_fields__)
    assert payload_fields == {"frequency", "content", "validation_feedback_to_proposer"}
    assert feedback_payload().validation_feedback_to_proposer == "forbidden"
    for name in request_fields | payload_fields:
        if name == "validation_feedback_to_proposer":
            continue
        assert not any(
            name.lower().startswith(prefix) for prefix in FORBIDDEN_PROPOSER_KEY_PREFIXES
        ), name


def test_the_prompt_is_deterministic_and_the_hash_regenerates() -> None:
    """The same inputs render the same prompt and the same recorded hash (plan P1's gate)."""
    from aiquant.search.proposer.prompt import canonical_prompt_hash

    limits = ProposalLimits(
        max_hypotheses=20, max_variants_per_hypothesis=5, unique_evaluations_max=1000
    )
    envelope = PromptEnvelope.for_request(
        proposer_request(limits=limits), limits=limits, summary=discovery_summary()
    )
    first = build_prompt(envelope)
    second = build_prompt(envelope)
    assert first == second
    assert canonical_prompt_hash(first) == canonical_prompt_hash(second)
    assert canonical_prompt_hash(first) != canonical_prompt_hash(
        build_prompt(
            PromptEnvelope.for_request(
                proposer_request(limits=limits, seed=SEED + 1),
                limits=limits,
                summary=discovery_summary(),
            )
        )
    )


def test_a_feedback_payload_that_names_validation_or_holdout_information_is_refused() -> None:
    """The feedback channel is a free-text channel, so it is redacted by C1's own machinery.

    The reviewer's probe: a payload carrying ``"holdout_net_sharpe = 1.94"`` reached a rendered
    prompt. It cannot any more - the payload is scanned with C1's recursive rule (text, mappings,
    sequences, at every depth) before an envelope exists, so "not a convention the caller is
    trusted to keep" holds for both prompt inputs, not only for the summary.
    """
    leaked = FeedbackPayload(
        frequency="once per campaign, after the campaign budget is exhausted",
        content=("holdout_net_sharpe = 1.94",),
        validation_feedback_to_proposer="forbidden",
    )
    limits = ProposalLimits(
        max_hypotheses=20, max_variants_per_hypothesis=5, unique_evaluations_max=1000
    )
    with pytest.raises(ProposerError) as excinfo:
        PromptEnvelope.for_request(
            proposer_request(limits=limits, feedback=leaked),
            limits=limits,
            summary=discovery_summary(),
        )
    assert excinfo.value.code is ProposerRefusal.PROMPT_FEEDBACK_NOT_REDACTED
    assert isinstance(excinfo.value.__cause__, SealedAccessError)
    assert excinfo.value.__cause__.code is RefusalCode.PROPOSER_HOLDOUT_PERFORMANCE_REFUSED
    assert "recorded_feedback_content[0]" in str(excinfo.value.__cause__), (
        "the refusal names the exact path the leak would have travelled"
    )


def test_the_recorded_feedback_payload_passes_the_redaction_and_is_returned_unchanged() -> None:
    """Non-vacuity: the campaign path's own payload passes, and the helper returns it as given."""
    payload = feedback_payload()
    assert redacted_feedback(payload) is payload
    limits = ProposalLimits(
        max_hypotheses=20, max_variants_per_hypothesis=5, unique_evaluations_max=1000
    )
    envelope = PromptEnvelope.for_request(
        proposer_request(limits=limits, feedback=payload),
        limits=limits,
        summary=discovery_summary(),
    )
    assert _block(build_prompt(envelope).user)["feedback"]["content"] == list(payload.content)
