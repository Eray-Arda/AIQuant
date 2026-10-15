"""The hypothesis card contract and the recorded per-call fields.

Two [G p.28]/[G p.25] rules are asserted here, both of them "missing is never a silent default":

* **the card.** Every one of the seven frozen fields must be *present* in a response. A field may be
  null only with a non-empty reason; an omitted field is a typed refusal
  (``CARD_FIELD_MISSING``), never a default, and the frozen ceilings on hypotheses and variants are
  refusals rather than truncations.
* **the recording.** Each completed call records the canonical ``prompt_hash`` (which must
  regenerate from the same inputs), the declared model id and the model string that answered, the
  ``proposer_seed`` (or the reason none was sent), the reported token counts and a cost estimate
  computed as exact ``Decimal`` arithmetic over the declared price table. A call that did not
  return records nothing.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from proposer_support import (
    SEED,
    StubProvider,
    discovery_summary,
    proposal_limits,
    proposer_request,
)

from aiquant.search.proposer import (
    CARD_FIELDS,
    PRICE_TABLE,
    CallRecord,
    FakeProvider,
    LlmProposer,
    ModelPrice,
    PromptEnvelope,
    ProposalLimits,
    build_prompt,
    canonical_prompt_hash,
    cost_estimate,
)
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.llm import (
    COST_REASON_NO_PRICE,
    COST_REASON_NO_USAGE,
    NO_SEED_REASON_PROVIDER_UNSUPPORTED,
    TOKENS_REASON_NOT_REPORTED,
)
from aiquant.search.proposer.providers import CompletionUsage

LIMITS = ProposalLimits(
    max_hypotheses=20, max_variants_per_hypothesis=5, unique_evaluations_max=1000
)


def card(**overrides: object) -> dict[str, object]:
    """A complete seven-field card, with declared overrides."""
    rows: dict[str, object] = {
        field: {"value": f"{field} is stated", "null_reason": None} for field in CARD_FIELDS
    }
    rows.update(overrides)
    return rows


def variant(
    *,
    name: str = "trend_w1",
    source: str = "rank(momentum(close, days=2d))",
    windows: tuple[int, ...] = (2,),
    parameters: tuple[tuple[str, str], ...] = (),
) -> dict[str, object]:
    """One declared variant in the response form."""
    return {
        "name": name,
        "source": source,
        "declared_windows_days": list(windows),
        "declared_parameters": [[key, value] for key, value in parameters],
    }


def body(*hypotheses: dict[str, object]) -> str:
    """A response body carrying the declared hypotheses."""
    rows = hypotheses or ({"family": "trend", "card": card(), "variants": [variant()]},)
    return json.dumps({"hypotheses": list(rows)}, sort_keys=True)


def proposer(provider: StubProvider, limits: ProposalLimits = LIMITS) -> LlmProposer:
    """An LLM proposer over the stub provider and the fixture summary."""
    return LlmProposer(provider, limits, seed=SEED, summary=discovery_summary())


# --------------------------------------------------------------------------------- the card
@pytest.mark.parametrize("field", CARD_FIELDS)
def test_an_omitted_card_field_is_a_typed_refusal(field: str) -> None:
    """Dropping one field of the seven refuses the whole response: never a silent default."""
    incomplete = {key: value for key, value in card().items() if key != field}
    provider = StubProvider(
        [body({"family": "trend", "card": incomplete, "variants": [variant()]})]
    )
    with pytest.raises(ProposerError) as excinfo:
        proposer(provider).propose(proposer_request(limits=LIMITS))
    assert excinfo.value.code is ProposerRefusal.CARD_FIELD_MISSING
    assert field in str(excinfo.value)


def test_a_null_card_field_without_a_reason_is_refused() -> None:
    """A null says why: null with no reason is refused, not recorded as an empty rationale."""
    provider = StubProvider(
        [
            body(
                {
                    "family": "trend",
                    "card": card(why_it_survives_costs={"value": None, "null_reason": None}),
                    "variants": [variant()],
                }
            )
        ]
    )
    with pytest.raises(ProposerError) as excinfo:
        proposer(provider).propose(proposer_request(limits=LIMITS))
    assert excinfo.value.code is ProposerRefusal.CARD_NULL_WITHOUT_REASON


def test_a_null_card_field_with_a_reason_is_recorded_verbatim() -> None:
    """The nullable-with-reason branch: the value is None and the reason is the model's own."""
    reason = "the fixture declares no funding regime change inside the window"
    provider = StubProvider(
        [
            body(
                {
                    "family": "trend",
                    "card": card(why_it_survives_costs={"value": None, "null_reason": reason}),
                    "variants": [variant()],
                }
            )
        ]
    )
    proposal = proposer(provider).propose(proposer_request(limits=LIMITS))[0]
    assert proposal.card.value("why_it_survives_costs") is None
    assert proposal.card.reason("why_it_survives_costs") == reason
    assert proposal.card.as_mapping()["why_it_survives_costs"] == {
        "value": None,
        "null_reason": reason,
    }


def test_an_empty_value_or_a_reason_beside_a_value_is_refused() -> None:
    """Two more card boundaries: an empty string is not a rationale, and a value is not null."""
    empty = StubProvider(
        [
            body(
                {
                    "family": "trend",
                    "card": card(what_is_predicted={"value": "   ", "null_reason": "why"}),
                    "variants": [variant()],
                }
            )
        ]
    )
    with pytest.raises(ProposerError) as excinfo:
        proposer(empty).propose(proposer_request(limits=LIMITS))
    assert excinfo.value.code in {
        ProposerRefusal.CARD_FIELD_EMPTY,
        ProposerRefusal.CARD_REASON_WITHOUT_NULL,
    }
    both = StubProvider(
        [
            body(
                {
                    "family": "trend",
                    "card": card(what_is_predicted={"value": "stated", "null_reason": "why"}),
                    "variants": [variant()],
                }
            )
        ]
    )
    with pytest.raises(ProposerError) as excinfo:
        proposer(both).propose(proposer_request(limits=LIMITS))
    assert excinfo.value.code is ProposerRefusal.CARD_REASON_WITHOUT_NULL


def test_a_field_outside_the_frozen_card_is_refused() -> None:
    """The card is closed: an extra field is refused rather than carried into a record."""
    extra = card(extra_rationale={"value": "something else", "null_reason": None})
    provider = StubProvider([body({"family": "trend", "card": extra, "variants": [variant()]})])
    with pytest.raises(ProposerError) as excinfo:
        proposer(provider).propose(proposer_request(limits=LIMITS))
    assert excinfo.value.code is ProposerRefusal.RESPONSE_MALFORMED


def test_the_frozen_ceilings_are_refusals_never_truncations() -> None:
    """More hypotheses or variants than the request allows refuses the response."""
    two_families = [
        {"family": "trend", "card": card(), "variants": [variant()]},
        {
            "family": "cross_sectional_momentum",
            "card": card(),
            "variants": [variant(name="cross_sectional_momentum_w1")],
        },
    ]
    tight_limits = proposal_limits(max_hypotheses=1)
    with pytest.raises(ProposerError) as excinfo:
        proposer(StubProvider([body(*two_families)]), tight_limits).propose(
            proposer_request(limits=tight_limits)
        )
    assert excinfo.value.code is ProposerRefusal.PROPOSAL_LIMIT_EXCEEDED

    one_variant = proposal_limits(max_variants_per_hypothesis=1)
    two_variants = {
        "family": "trend",
        "card": card(),
        "variants": [variant(), variant(name="trend_w2", windows=(3,))],
    }
    with pytest.raises(ProposerError) as excinfo:
        proposer(StubProvider([body(two_variants)]), one_variant).propose(
            proposer_request(limits=one_variant)
        )
    assert excinfo.value.code is ProposerRefusal.VARIANT_LIMIT_EXCEEDED


def test_a_response_that_is_not_the_declared_contract_is_refused() -> None:
    """No JSON, no hypotheses, or an empty set: a refusal each time, never an empty proposal set."""
    for text in ("I cannot help with that.", '{"hypotheses": []}', '{"proposals": []}'):
        with pytest.raises(ProposerError) as excinfo:
            proposer(StubProvider([text])).propose(proposer_request(limits=LIMITS))
        assert excinfo.value.code is ProposerRefusal.RESPONSE_MALFORMED


def test_a_fenced_json_response_is_accepted() -> None:
    """A model that wraps its JSON in prose is read, not refused: the outermost object is parsed."""
    text = f"Here is the answer.\n```json\n{body()}\n```\n"
    proposals = proposer(StubProvider([text])).propose(proposer_request(limits=LIMITS))
    assert len(proposals) == 1
    assert proposals[0].attempt_id == "P1-TEST-0001-A0001"


# ------------------------------------------------------------------------------ the recording
def test_the_prompt_hash_is_stable_and_regenerates() -> None:
    """Two runs on identical inputs record the same hash, and a rebuilt prompt reproduces it."""
    request = proposer_request(limits=LIMITS)
    first = proposer(FakeProvider())
    second = proposer(FakeProvider())
    first.propose(request)
    second.propose(request)
    assert first.prompt_hash == second.prompt_hash
    assert first.prompt_hash is not None
    rebuilt = canonical_prompt_hash(
        build_prompt(
            PromptEnvelope.for_request(request, limits=LIMITS, summary=discovery_summary())
        )
    )
    assert first.prompt_hash == rebuilt
    assert first.prompt_hash_reason is None
    assert len(first.prompt_hash) == 64


def test_a_prompt_that_changes_records_a_different_hash() -> None:
    """The hash tracks the prompt: a different summary is a different recorded hash."""
    request = proposer_request(limits=LIMITS)
    plain = proposer(FakeProvider())
    plain.propose(request)
    other = LlmProposer(
        FakeProvider(),
        LIMITS,
        seed=SEED,
        summary=discovery_summary(missingness={"declared_source": "a different summary"}),
    )
    other.propose(request)
    assert plain.prompt_hash != other.prompt_hash


def test_the_seed_reaches_the_provider_and_the_record() -> None:
    """[G p.25] model randomness: the declared seed is sent and recorded."""
    provider = FakeProvider()
    llm = proposer(provider)
    llm.propose(proposer_request(limits=LIMITS, seed=SEED))
    assert provider.calls[0].seed == SEED
    recording = llm.last_recording
    assert recording is not None
    assert recording.proposer_seed == SEED
    assert recording.proposer_seed_reason is None
    assert llm.proposer_seed == SEED


def test_a_provider_that_accepts_no_seed_records_null_with_a_reason() -> None:
    """No seed was sent, so no seed is recorded - the reason stands in its place."""
    provider = StubProvider([body()], seeds_supported=False)
    llm = proposer(provider)
    llm.propose(proposer_request(limits=LIMITS))
    assert provider.calls[0].seed is None
    assert llm.proposer_seed is None
    assert llm.proposer_seed_reason == NO_SEED_REASON_PROVIDER_UNSUPPORTED
    recording = llm.last_recording
    assert recording is not None
    assert recording.proposer_seed is None
    assert recording.proposer_seed_reason == NO_SEED_REASON_PROVIDER_UNSUPPORTED


@pytest.mark.parametrize(
    ("prompt_tokens", "completion_tokens", "price", "expected"),
    [
        (1024, 2048, PRICE_TABLE["fake-deterministic-v1"], Decimal("0.000922")),
        (1_000_000, 0, ModelPrice("0.10", "0.40", "declared test price"), Decimal("0.100000")),
        (0, 1_000_000, ModelPrice("0.10", "0.40", "declared test price"), Decimal("0.400000")),
        (5, 0, ModelPrice("0.10", "0.40", "declared test price"), Decimal("0.000000")),
        (15, 0, ModelPrice("0.10", "0.40", "declared test price"), Decimal("0.000002")),
    ],
)
def test_the_cost_estimate_is_exact_arithmetic(
    prompt_tokens: int, completion_tokens: int, price: ModelPrice, expected: Decimal
) -> None:
    """The estimate is tokens x declared price / 1e6, quantized half-even to six places."""
    usage = CompletionUsage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
    assert cost_estimate(usage, price) == expected


def test_the_recorded_cost_matches_the_price_table_and_the_token_counts() -> None:
    """The round trip: the fake's declared usage priced by the declared table, recorded verbatim."""
    llm = proposer(FakeProvider())
    llm.propose(proposer_request(limits=LIMITS))
    recording = llm.last_recording
    assert recording is not None
    assert recording.prompt_tokens == 1024
    assert recording.completion_tokens == 2048
    assert recording.tokens_reason is None
    assert recording.cost_estimate == Decimal("0.000922")
    assert recording.model_cost_per_campaign == Decimal("0.000922")
    row = recording.to_mapping()
    assert row["cost_reason"] is None
    assert row["currency"] == "USD"
    assert row["model_id"] == "fake-deterministic-v1"
    assert row["model_version"] == "fake-deterministic-v1"
    assert row["proposer_seed"] == SEED
    assert row["prompt_hash"] == llm.prompt_hash
    assert row["call_count"] == 1


def test_missing_usage_or_a_missing_price_records_null_with_a_reason() -> None:
    """Missing is never zero: no usage and no declared price each yield null plus its reason."""
    no_usage = proposer(StubProvider([body()], usage=None))
    no_usage.propose(proposer_request(limits=LIMITS))
    recording = no_usage.last_recording
    assert recording is not None
    assert recording.prompt_tokens is None
    assert recording.completion_tokens is None
    assert recording.tokens_reason == TOKENS_REASON_NOT_REPORTED
    assert recording.cost_estimate is None
    assert recording.cost_reason == COST_REASON_NO_USAGE

    unpriced = proposer(StubProvider([body()], model_id="a-model-with-no-declared-price"))
    unpriced.propose(proposer_request(limits=LIMITS))
    recording = unpriced.last_recording
    assert recording is not None
    assert recording.prompt_tokens == 10, "the usage itself is still recorded"
    assert recording.cost_estimate is None
    assert recording.cost_reason == COST_REASON_NO_PRICE


def test_a_call_record_refuses_a_half_record() -> None:
    """The record's own invariants: an id, a hash, and a seed-or-reason / cost-or-reason pair."""
    kwargs: dict[str, object] = {
        "call_index": 1,
        "subject_id": "P1-TEST-0001",
        "prompt_hash": "a" * 64,
        "response_sha256": "b" * 64,
        "provider": "stub",
        "model_id": "stub-model-v1",
        "model_version": "stub-model-v1",
        "proposer_seed": None,
        "proposer_seed_reason": None,
        "prompt_tokens": 1,
        "completion_tokens": 1,
        "tokens_reason": None,
        "cost_estimate": Decimal("0.000001"),
        "cost_reason": None,
    }
    with pytest.raises(ProposerError) as excinfo:
        CallRecord(**kwargs)  # type: ignore[arg-type]
    assert excinfo.value.code is ProposerRefusal.RESPONSE_MALFORMED
    kwargs["proposer_seed"] = SEED
    kwargs["proposer_seed_reason"] = NO_SEED_REASON_PROVIDER_UNSUPPORTED
    with pytest.raises(ProposerError):
        CallRecord(**kwargs)  # type: ignore[arg-type]
    kwargs["proposer_seed_reason"] = None
    kwargs["cost_reason"] = COST_REASON_NO_USAGE
    with pytest.raises(ProposerError):
        CallRecord(**kwargs)  # type: ignore[arg-type]
    kwargs["cost_reason"] = None
    record = CallRecord(**kwargs)  # type: ignore[arg-type]
    assert record.proposer_seed == SEED
    assert record.to_mapping()["cost_estimate"] == "0.000001"


def test_a_failed_call_records_nothing_and_a_successful_one_records_exactly_one_row() -> None:
    """The recording is per *completed* call: a refusal in the middle leaves no partial row."""
    from aiquant.search.proposer.errors import ProposerError as Error

    failure = Error("the provider refused", ProposerRefusal.PROVIDER_HTTP_ERROR)
    provider = StubProvider([body(), failure, body()])
    llm = proposer(provider)
    llm.propose(proposer_request(limits=LIMITS))
    assert llm.last_recording is not None
    assert len(llm.last_recording.calls) == 1
    with pytest.raises(Error):
        llm.propose(proposer_request(campaign_id="P1-TEST-0002", limits=LIMITS))
    assert llm.last_recording is not None
    assert len(llm.last_recording.calls) == 1, "the failed call added no row"
    assert llm.last_recording.calls[0].call_index == 1
    third = llm.propose(proposer_request(campaign_id="P1-TEST-0003", limits=LIMITS))
    assert len(third) == 1
    assert len(llm.last_recording.calls) == 2
    assert [row.call_index for row in llm.last_recording.calls] == [1, 2]
    assert [row.subject_id for row in llm.last_recording.calls] == [
        "P1-TEST-0001",
        "P1-TEST-0003",
    ]


def test_a_card_refusal_also_records_nothing() -> None:
    """A response that breaks the card contract is refused before anything is recorded."""
    incomplete = {key: value for key, value in card().items() if key != "what_is_predicted"}
    provider = StubProvider(
        [body({"family": "trend", "card": incomplete, "variants": [variant()]})]
    )
    llm = proposer(provider)
    with pytest.raises(ProposerError):
        llm.propose(proposer_request(limits=LIMITS))
    assert llm.last_recording is None
    assert llm.prompt_hash is None
    assert llm.prompt_hash_reason == "no_llm_call_recorded"
