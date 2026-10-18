"""The provider adapters: offline, typed failures, and a credential that cannot be printed.

Every test here binds an injected ``httpx.MockTransport`` (the repo's adapter-test pattern), so the
suite makes **no network call and needs no key**: the one key in this file is a declared test string
that never leaves the process. The properties asserted are the ones the live smoke procedure depends
on: the request body carries only the declared parameters (the key travels in one header and in
nothing else), each transport failure maps to its typed ``PROVIDER_*`` refusal, a redirect is never
followed, and a refusal leaves the proposer's recording empty.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from proposer_support import (
    SEED,
    StubProvider,
    discovery_summary,
    proposal_limits,
    proposal_response,
    propose_for_campaign,
    proposer_request,
)

from aiquant.search.proposer import (
    DEEPSEEK_ENDPOINT,
    FAKE_MODEL_ID,
    OPENAI_ENDPOINT,
    OPENAI_MODEL_ID,
    PRICE_TABLE,
    ChatCompletionsProvider,
    CompletionRequest,
    Endpoint,
    FakeProvider,
    HttpConfig,
    HttpJsonClient,
    LlmProposer,
    ProviderKey,
    deepseek_provider,
    openai_provider,
)
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal

#: A declared test credential. It is not a vendor key, it is never used for a call, and the tests
#: assert it cannot leak into a body, an error message or a ``repr``.
KEY = "sk-test-not-a-real-key"

OPENAI_MODEL_REPORTED = OPENAI_ENDPOINT.model_id


def provider_with(handler: Any, endpoint: Endpoint = OPENAI_ENDPOINT) -> ChatCompletionsProvider:
    """A provider over an injected transport (offline by construction)."""
    return ChatCompletionsProvider(
        endpoint, key=ProviderKey(KEY), transport=httpx.MockTransport(handler)
    )


def ok_body(*, content: str = "{}", usage: dict[str, int] | None = None) -> dict[str, Any]:
    """A well-formed chat-completions response."""
    body: dict[str, Any] = {
        "model": OPENAI_MODEL_REPORTED,
        "choices": [{"message": {"content": content}}],
    }
    if usage is not None:
        body["usage"] = usage
    return body


def request() -> CompletionRequest:
    """One declared completion request."""
    return CompletionRequest(
        system="system policy", user="user content", seed=SEED, max_output_tokens=16
    )


def test_the_request_body_carries_the_messages_and_the_declared_parameters_only() -> None:
    """The body is the declared shape; the credential is only in the header, never in the body."""
    seen: dict[str, Any] = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(incoming.content.decode("utf-8"))
        seen["text"] = incoming.content.decode("utf-8")
        seen["authorization"] = incoming.headers.get("authorization")
        seen["url"] = str(incoming.url)
        return httpx.Response(200, json=ok_body(usage={"prompt_tokens": 3, "completion_tokens": 4}))

    completion = provider_with(handler).complete(request())
    # The real OpenAI endpoint measured seeds_supported=False (2026-10-16): no seed is sent; the
    # model change to gpt-6.1-sol (2026-10-17) moved the cap to `max_completion_tokens` (the wire
    # parameter includes reasoning tokens) and omits `temperature` (only the default 1 is accepted).
    assert set(seen["body"]) == {
        "model",
        "messages",
        "max_completion_tokens",
        "response_format",
        "reasoning_effort",
    }
    assert seen["body"]["reasoning_effort"] == "high"
    assert "seed" not in seen["body"]
    assert "temperature" not in seen["body"]
    assert "max_tokens" not in seen["body"]
    assert seen["body"]["messages"] == [
        {"role": "system", "content": "system policy"},
        {"role": "user", "content": "user content"},
    ]
    # ... and a DECLARING endpoint does send it (the seed-support path stays covered).
    declared = Endpoint(
        provider="declared",
        base_url="https://example.invalid/v1",
        model_id=OPENAI_MODEL_ID,
        key_env="X_API_KEY",
        seeds_note="declared: a test endpoint's seed claim and the evidence behind it",
    )
    declared_seen: dict[str, Any] = {}

    def declared_handler(incoming: httpx.Request) -> httpx.Response:
        declared_seen["body"] = json.loads(incoming.content.decode("utf-8"))
        return httpx.Response(200, json=ok_body(usage={"prompt_tokens": 3, "completion_tokens": 4}))

    provider_with(declared_handler, endpoint=declared).complete(request())
    assert declared_seen["body"]["seed"] == SEED
    # An endpoint that declares the classic shape still sends temperature and `max_tokens`.
    assert declared_seen["body"]["temperature"] == 0.0
    assert declared_seen["body"]["max_tokens"] == 16
    # An endpoint that declares no reasoning effort sends no such parameter.
    assert "reasoning_effort" not in declared_seen["body"]
    assert seen["body"]["model"] == OPENAI_ENDPOINT.model_id
    assert KEY not in seen["text"], "the credential never appears in a request body"
    assert seen["authorization"] == f"Bearer {KEY}"
    assert seen["url"] == OPENAI_ENDPOINT.completion_url()
    assert completion.model_id == OPENAI_MODEL_REPORTED
    assert completion.usage is not None
    assert (completion.usage.prompt_tokens, completion.usage.completion_tokens) == (3, 4)


def test_a_deepseek_call_uses_the_deepseek_endpoint_and_model() -> None:
    """The second adapter is the same code with its own declared endpoint and model id."""
    seen: dict[str, Any] = {}

    def handler(incoming: httpx.Request) -> httpx.Response:
        seen["url"] = str(incoming.url)
        seen["body"] = json.loads(incoming.content.decode("utf-8"))
        return httpx.Response(200, json=ok_body())

    provider = provider_with(handler, DEEPSEEK_ENDPOINT)
    provider.complete(request())
    assert seen["url"] == DEEPSEEK_ENDPOINT.completion_url()
    assert seen["body"]["model"] == DEEPSEEK_ENDPOINT.model_id
    assert provider.identity.provider == "deepseek"


def test_a_timeout_is_a_typed_refusal_that_names_no_credential() -> None:
    """A timeout maps to ``PROVIDER_TIMEOUT`` and its message carries no key material."""

    def handler(incoming: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("the test transport timed out")

    with pytest.raises(ProposerError) as excinfo:
        provider_with(handler).complete(request())
    assert excinfo.value.code is ProposerRefusal.PROVIDER_TIMEOUT
    assert "timed out" in str(excinfo.value)
    assert KEY not in str(excinfo.value)


def test_transport_failures_and_http_statuses_are_typed_refusals() -> None:
    """Each failure mode has its own code: a status, a transport error, a redirect."""

    def server_error(incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream failure")

    with pytest.raises(ProposerError) as excinfo:
        provider_with(server_error).complete(request())
    assert excinfo.value.code is ProposerRefusal.PROVIDER_HTTP_ERROR
    assert "500" in str(excinfo.value)
    assert KEY not in str(excinfo.value)

    def broken_transport(incoming: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("the test transport refused")

    with pytest.raises(ProposerError) as excinfo:
        provider_with(broken_transport).complete(request())
    assert excinfo.value.code is ProposerRefusal.PROVIDER_TRANSPORT_ERROR

    def redirect(incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://example.invalid/elsewhere"})

    with pytest.raises(ProposerError) as excinfo:
        provider_with(redirect).complete(request())
    assert excinfo.value.code is ProposerRefusal.PROVIDER_HTTP_ERROR
    assert "302" in str(excinfo.value), "a redirect is reported, never silently followed"


def test_a_body_that_is_not_the_declared_shape_is_refused() -> None:
    """Non-JSON, non-object, no choices, no content: four refusals, one code."""

    def non_json(incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json at all")

    def empty_choices(incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    def no_content(incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {}}]})

    for handler in (non_json, empty_choices, no_content):
        with pytest.raises(ProposerError) as excinfo:
            provider_with(handler).complete(request())
        assert excinfo.value.code is ProposerRefusal.PROVIDER_RESPONSE_INVALID


def test_a_response_over_the_size_cap_is_refused() -> None:
    """The shared client caps a response instead of buffering an unbounded body."""

    def big(incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{" + b"a" * 500 + b"}")

    client = HttpJsonClient(
        HttpConfig(timeout_s=5.0, max_response_bytes=16), transport=httpx.MockTransport(big)
    )
    with pytest.raises(ProposerError) as excinfo:
        client.post_json(
            OPENAI_ENDPOINT.completion_url(),
            headers={"Content-Type": "application/json"},
            payload={"model": "x"},
            provider="openai",
        )
    assert excinfo.value.code is ProposerRefusal.PROVIDER_RESPONSE_INVALID
    assert "abandoned" in str(excinfo.value), (
        "the over-cap body is abandoned as it streams, not buffered and then refused"
    )


def test_a_provider_that_reports_no_usage_yields_none_not_zero() -> None:
    """Missing is never zero: an absent usage block is recorded as null with a reason later."""

    def handler(incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=ok_body())

    completion = provider_with(handler).complete(request())
    assert completion.usage is None


def test_a_call_that_fails_records_nothing_in_the_proposer() -> None:
    """The end-to-end failure path: typed refusal, and the recording stays empty."""

    def handler(incoming: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("the test transport timed out")

    limits = proposal_limits()
    proposer = LlmProposer(provider_with(handler), limits, seed=SEED, summary=discovery_summary())
    with pytest.raises(ProposerError) as excinfo:
        propose_for_campaign(proposer, proposer_request(limits=limits))
    assert excinfo.value.code is ProposerRefusal.PROVIDER_TIMEOUT
    assert proposer.last_recording is None
    assert proposer.prompt_hash is None
    assert proposer.prompt_hash_reason == "no_llm_call_recorded"


def test_the_key_is_read_from_the_environment_only_and_cannot_be_printed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``from_env`` reads the variable, never a file or an argument; ``repr`` is redacted.

    The vendor variables are removed for the test, so it asserts the same thing on a host whose
    shell happens to export them: the suite itself runs with **no keys present**.
    """
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ProposerError) as excinfo:
        ProviderKey.from_env("OPENAI_API_KEY", environ={})
    assert excinfo.value.code is ProposerRefusal.PROVIDER_KEY_MISSING
    assert "OPENAI_API_KEY" in str(excinfo.value)
    key = ProviderKey.from_env("OPENAI_API_KEY", environ={"OPENAI_API_KEY": f"  {KEY}  "})
    assert key.reveal() == KEY
    assert KEY not in repr(key)
    assert KEY not in str(key)
    assert repr(key) == "ProviderKey(<redacted>)"
    with pytest.raises(ProposerError):
        ProviderKey.from_env("OPENAI_API_KEY", environ={"OPENAI_API_KEY": "  "})
    with pytest.raises(ProposerError):
        openai_provider(transport=httpx.MockTransport(lambda incoming: httpx.Response(200)))
    with pytest.raises(ProposerError):
        deepseek_provider(transport=httpx.MockTransport(lambda incoming: httpx.Response(200)))


def test_every_declared_endpoint_is_https_with_an_explicit_priced_model_id() -> None:
    """A key only ever travels over https, and every declared model can be costed."""
    for endpoint in (OPENAI_ENDPOINT, DEEPSEEK_ENDPOINT):
        assert endpoint.base_url.startswith("https://")
        assert endpoint.key_env.endswith("_API_KEY")
        assert endpoint.model_id in PRICE_TABLE
        assert "latest" not in endpoint.model_id
        assert endpoint.completion_url().startswith("https://")
    assert FAKE_MODEL_ID in PRICE_TABLE
    with pytest.raises(ProposerError):
        Endpoint(
            provider="insecure",
            base_url="http://example.invalid/v1",
            model_id="m",
            key_env="X_API_KEY",
        )


def test_the_fake_provider_is_deterministic_and_priced() -> None:
    """The fake the dry run and every test use: same request, same text, no I/O."""
    limits = proposal_limits()
    proposer = LlmProposer(FakeProvider(), limits, seed=SEED, summary=discovery_summary())
    request_row = proposer_request(limits=limits)
    first = propose_for_campaign(proposer, request_row)
    second = propose_for_campaign(proposer, request_row)
    assert [proposal.variant.source for proposal in first] == [
        proposal.variant.source for proposal in second
    ]
    assert FAKE_MODEL_ID in PRICE_TABLE
    assert proposer.provider.identity.provider == "fake"


def test_the_seed_capability_is_a_declared_assumption_not_a_verified_fact() -> None:
    """A vendor's seed parameter is claimed with its evidence, and the claim rides into the record.

    An ignored seed would overstate reproducibility, so an endpoint that claims seed support must
    state what the claim rests on, and every recorded call carries that statement. MEASURED
    2026-10-16 (the doc's two-call check): BOTH real endpoints FAILED it, so both now declare
    ``seeds_supported=False`` with the measurement in the note — the seed is not sent, and the
    records carry the reason instead of a seed that was not honoured. A claiming endpoint must
    still state its evidence (the constructor refuses one that does not).
    """
    for endpoint in (OPENAI_ENDPOINT, DEEPSEEK_ENDPOINT):
        assert not endpoint.seeds_supported
        assert "MEASURED 2026-10-16" in endpoint.seeds_note, endpoint.provider
    with pytest.raises(ProposerError) as excinfo:
        Endpoint(
            provider="seedy",
            base_url="https://example.invalid/v1",
            model_id="m",
            key_env="X_API_KEY",
        )
    assert "no declared evidence" in str(excinfo.value)
    limits = proposal_limits()
    declared_note = "declared: a test endpoint's seed claim and the evidence behind it"
    provider = StubProvider(
        [proposal_response()],
        provider_name="openai",
        model_id=OPENAI_MODEL_ID,
        seed_capability_note=declared_note,
    )
    llm = LlmProposer(provider, limits, seed=SEED, summary=discovery_summary())
    propose_for_campaign(llm, proposer_request(limits=limits))
    recording = llm.last_recording
    assert recording is not None
    assert recording.calls[0].seed_capability_note == declared_note
    assert recording.calls[0].proposer_seed == SEED
    assert recording.to_mapping()["calls"][0]["seed_capability_note"] == declared_note


def test_a_provider_whose_identity_declares_no_seed_records_the_reason_and_no_note() -> None:
    """A provider that accepts no seed records the reason, and no seed claim to qualify."""
    limits = proposal_limits()
    provider = StubProvider([proposal_response()], seeds_supported=False, seed_capability_note=None)
    llm = LlmProposer(provider, limits, seed=SEED, summary=discovery_summary())
    propose_for_campaign(llm, proposer_request(limits=limits))
    recording = llm.last_recording
    assert recording is not None
    assert recording.calls[0].proposer_seed is None
    assert recording.calls[0].proposer_seed_reason == "provider_accepts_no_seed_parameter"
    assert recording.calls[0].seed_capability_note is None
