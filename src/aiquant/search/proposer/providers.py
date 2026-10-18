"""The provider layer of the Phase-1 proposer: OpenAI, DeepSeek and the in-process fake.

Authority: [G p.25] ("Record model randomness, data-generator parameters and prompts as part of each
campaign so repeated runs can be assessed") and [G p.28] for the roles. PD53
(``docs/plan_phase1.md``) requires the model **id** to be recorded per campaign and a prompt change
to be a new ``proposer_policy_version``; so each provider here declares one explicit model id (no
"latest" alias) and the response's reported model is recorded beside it.

Three capabilities, one shape:

* :class:`ChatCompletionsProvider` - the OpenAI-compatible chat-completions transport. OpenAI and
  DeepSeek both speak it (DeepSeek's API is documented as OpenAI-compatible), so one implementation
  serves both with a declared :class:`Endpoint` each: base URL, explicit model id, the environment
  variable that holds its key, and whether the vendor honours a ``seed`` parameter.
* :class:`HttpJsonClient` - the shared minimal POST client: one injected ``httpx`` transport (so
  every test runs offline), a per-request timeout, a response-size cap, no redirect following, and
  no logging of headers, bodies or URLs. A key is a :class:`ProviderKey`: redacted ``repr``/``str``,
  reachable only through :meth:`ProviderKey.reveal`, which exactly one header builder calls.
* :class:`FakeProvider` - the deterministic in-process provider. ALL tests and the ``--dry-run`` CLI
  use it; it makes no network call. It stands in for the model by echoing the [G p.28] start-list
  templates the scripted proposer declares, with the card's model-produced fields **filled** (that
  is the Phase-1 delta the plan's P1 gate names: "the card fields non-null").

A provider failure is typed and total: every transport, timeout, status or schema failure raises
:class:`aiquant.search.proposer.errors.ProposerError` with its ``PROVIDER_*`` code, and the caller
records nothing for a call that did not return.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol, cast, runtime_checkable

import httpx

from aiquant.campaigns.critic import (
    already_represented,
    depends_on_unavailable_inputs,
    falsifiable,
    mechanism_coherent,
)
from aiquant.campaigns.interfaces import Proposal
from aiquant.campaigns.proposer import declared_variants, hypothesis_card
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.prompt import (
    REQUEST_CLOSE,
    REQUEST_OPEN,
    card_from_mapping,
    variant_from_mapping,
)

__all__ = [
    "DEEPSEEK_ENDPOINT",
    "FAKE_MODEL_ID",
    "FAKE_PROVIDER_NAME",
    "OPENAI_ENDPOINT",
    "ChatCompletionsProvider",
    "Completion",
    "CompletionRequest",
    "CompletionUsage",
    "Endpoint",
    "FakeProvider",
    "HttpConfig",
    "HttpJsonClient",
    "ModelIdentity",
    "ModelPrice",
    "ProviderKey",
    "deepseek_provider",
    "openai_provider",
]

#: The provider names (also the ``--provider`` CLI choices).
FAKE_PROVIDER_NAME: Final = "fake"
#: The fake model id: a declared identity, so a recording made with the fake is never mistaken for
#: one made with a vendor model.
FAKE_MODEL_ID: Final = "fake-deterministic-v1"

#: The explicit OpenAI model id sent as ``model`` (a dated snapshot, never a floating alias; PD53).
#: **Changed 2026-10-17 (the user's directive): ``gpt-4.1-mini-2025-04-14`` -> ``gpt-6.1-sol``**
#: (released 2026-09-29; the model identity is recorded per call as ``model_id``/``model_version``,
#: so every campaign record states which model proposed and critiqued it).
OPENAI_MODEL_ID: Final = "gpt-6.1-sol"
#: The explicit DeepSeek model id.
DEEPSEEK_MODEL_ID: Final = "deepseek-chat"

#: The maximum size of one model response body (a runaway response is refused, not buffered).
_MAX_RESPONSE_BYTES: Final = 4 * 1024 * 1024


class ProviderKey:
    """A vendor credential that cannot be printed by accident (the adapters' own pattern).

    ``repr``/``str`` are redacted, the value is reachable only through :meth:`reveal`, and exactly
    one method (:meth:`authorization_header`) calls it. The value is never logged, recorded or
    written to a record: only the *name* of the environment variable is ever named.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str) or not value.strip():
            raise ProposerError("the provider key is empty", ProposerRefusal.PROVIDER_KEY_MISSING)
        if value != value.strip() or not value.isprintable() or any(c.isspace() for c in value):
            raise ProposerError(
                "the provider key contains whitespace or non-printable characters",
                ProposerRefusal.PROVIDER_KEY_MISSING,
            )
        self._value = value

    @classmethod
    def from_env(cls, variable: str, environ: Mapping[str, str] | None = None) -> ProviderKey:
        """Read ``variable`` from the environment (never from an argument, a file or the repo).

        The repo's own convention (``aiquant.adapters.simfin.ApiKey.from_env``): the operator
        exports the key or keeps it in the gitignored ``.env``, which the Makefile reads for the
        live smoke procedure only. Tests run with no keys present.

        Raises:
            ProposerError: the variable is unset or empty (``PROVIDER_KEY_MISSING``); the message
                names the variable only, never a value.
        """
        source = os.environ if environ is None else environ
        value = source.get(variable)
        if value is None or not value.strip():
            raise ProposerError(
                f"environment variable {variable} is not set; a live model call is never attempted "
                "without it (the manual smoke procedure in docs/phase1_llm_proposer.md)",
                ProposerRefusal.PROVIDER_KEY_MISSING,
            )
        return cls(value.strip())

    def reveal(self) -> str:
        """The secret value. Only :meth:`authorization_header` may call this."""
        return self._value

    def authorization_header(self) -> dict[str, str]:
        """The one request header that carries the credential."""
        return {"Authorization": f"Bearer {self._value}"}

    def __repr__(self) -> str:
        return "ProviderKey(<redacted>)"

    __str__ = __repr__


@dataclass(frozen=True, slots=True)
class ModelIdentity:
    """Which model answers: the declared provider name, the explicit model id, and the seed claim.

    ``seed_capability_note`` is the **declared** evidence behind ``seeds_supported`` (an empty note
    means the capability is verified by construction, as for the in-process fake). A vendor's seed
    parameter is an assumption until the operator checks it, and an ignored seed would overstate
    reproducibility, so the note is recorded with every call it applies to
    (``docs/phase1_llm_proposer.md`` carries the verification step).
    """

    provider: str
    model_id: str
    seeds_supported: bool = True
    seed_capability_note: str | None = None


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """Declared list prices, US dollars per million tokens, with their source label.

    Prices are **declared inputs**, not measurements: this table is operator-maintained and must be
    checked before the manual smoke procedure (``docs/phase1_llm_proposer.md``). The cost estimate
    is arithmetic over the recorded token counts and this table - never a fetched or guessed number.
    """

    prompt_usd_per_million: str
    completion_usd_per_million: str
    source: str


@dataclass(frozen=True, slots=True)
class CompletionRequest:
    """One model call: the two messages, the declared decoding parameters and nothing else."""

    system: str
    user: str
    seed: int | None
    max_output_tokens: int = 4096
    temperature: float = 0.0


@dataclass(frozen=True, slots=True)
class CompletionUsage:
    """The token counts a provider reported for one call."""

    prompt_tokens: int
    completion_tokens: int


@dataclass(frozen=True, slots=True)
class Completion:
    """One model response: its text, the model the provider reported, and its usage.

    A provider that reports no usage yields ``usage=None``: the recording then carries the token
    counts as null with a reason (missing is never zero).
    """

    text: str
    model_id: str
    usage: CompletionUsage | None = None


@runtime_checkable
class Provider(Protocol):
    """A model provider: an identity and one completion call."""

    @property
    def identity(self) -> ModelIdentity:
        """The declared provider and model id this instance calls."""
        ...

    def complete(self, request: CompletionRequest) -> Completion:
        """One completion, or a typed :class:`ProposerError`."""
        ...


@dataclass(frozen=True, slots=True)
class Endpoint:
    """One OpenAI-compatible vendor endpoint, with its explicit model id and key variable.

    ``seeds_note`` is required whenever ``seeds_supported`` is true: a vendor's seed parameter is a
    **declared assumption to verify**, never a fact this repo has established by running the vendor.
    The note travels into every recorded call, so a reader of a Phase-1 record can see that the
    seed's reproducibility is claimed on the vendor's documentation rather than measured here.
    """

    provider: str
    base_url: str
    model_id: str
    key_env: str
    seeds_supported: bool = True
    seeds_note: str = ""
    timeout_s: float = 60.0
    #: The chat-completions parameter that caps the response length. OpenAI's newer models
    #: (gpt-6.1-sol, measured 2026-10-17) reject ``max_tokens`` and require
    #: ``max_completion_tokens``; the declaration keeps the wire shape explicit per endpoint.
    max_tokens_parameter: str = "max_tokens"
    #: Whether the endpoint accepts a ``temperature`` parameter. gpt-6.1-sol accepts only its
    #: default (1) - a temperature of 0.0 is refused (measured 2026-10-17) - so the parameter is
    #: omitted for it; the request's declared temperature stays in the recorded request either way.
    temperature_supported: bool = True
    #: The declared reasoning effort sent as the Chat Completions ``reasoning_effort`` parameter
    #: (the user's directive, 2026-10-18: high). None means the parameter is not sent; the value is
    #: recorded on every call, so a reader sees the effort the call was billed under. The Responses
    #: API's nested ``reasoning={"effort": ...}`` is the same setting in a different wire shape;
    #: this adapter is Chat Completions, so the flat parameter is the correct spelling.
    reasoning_effort: str | None = None

    def __post_init__(self) -> None:
        if not self.base_url.startswith("https://"):
            raise ProposerError(
                f"the endpoint {self.base_url!r} is not https; a key never travels in clear text",
                ProposerRefusal.PROVIDER_HTTP_ERROR,
            )
        if self.timeout_s <= 0:
            raise ProposerError(
                "a provider endpoint declares a positive timeout",
                ProposerRefusal.PROVIDER_TIMEOUT,
            )
        if self.seeds_supported and not self.seeds_note.strip():
            raise ProposerError(
                f"the {self.provider} endpoint claims seed support with no declared evidence; state"
                " the assumption (and the check in docs/phase1_llm_proposer.md) or set "
                "seeds_supported=False, because an ignored seed would overstate reproducibility",
                ProposerRefusal.SPEC_MISMATCH,
            )

    def completion_url(self) -> str:
        """The chat-completions URL of this endpoint."""
        return f"{self.base_url.rstrip('/')}/chat/completions"


#: OpenAI's declared endpoint (explicit model id; ``OPENAI_API_KEY``).
OPENAI_ENDPOINT: Final = Endpoint(
    provider="openai",
    base_url="https://api.openai.com/v1",
    model_id=OPENAI_MODEL_ID,
    key_env="OPENAI_API_KEY",
    seeds_supported=False,
    max_tokens_parameter="max_completion_tokens",
    temperature_supported=False,
    reasoning_effort="high",
    #: gpt-6.1-sol is a reasoning model: at the default effort one call exceeded 60 s (2026-10-17),
    #: and at the user-directed HIGH effort (2026-10-18) one call exceeded 300 s. The declared
    #: timeout is 900 s for this endpoint - the measured need, not a guess.
    timeout_s=900.0,
    seeds_note=(
        "MEASURED 2026-10-16 on the PREVIOUS snapshot (gpt-4.1-mini-2025-04-14): two same-seed "
        "(20261012) dry-run cycles returned DIFFERENT responses (2 vs 6 proposals); one earlier "
        "pair happened to match and was not reproduced. The API documents `seed` as best-effort "
        "determinism; the measurement shows it is not honoured reproducibly, so the seed is not "
        "sent and the records carry no seed rather than a seed that was not honoured (doc section "
        "5 step 3b). The current model (gpt-6.1-sol, adopted 2026-10-17) has NOT been seed-tested; "
        "seeds_supported stays False, the seed is still not sent, and a call's reproducibility "
        "rests on its recorded prompt_hash + response_sha256 + model id/version."
    ),
)

#: DeepSeek's declared endpoint (OpenAI-compatible API; explicit model id; ``DEEPSEEK_API_KEY``).
DEEPSEEK_ENDPOINT: Final = Endpoint(
    provider="deepseek",
    base_url="https://api.deepseek.com/v1",
    model_id=DEEPSEEK_MODEL_ID,
    key_env="DEEPSEEK_API_KEY",
    seeds_supported=False,
    seeds_note=(
        "MEASURED 2026-10-16 (the doc section-5 two-call check, run against the frozen spec): two "
        "same-seed (20261012) dry-run cycles returned different responses (deepseek-chat, "
        "reported as deepseek-flash; same proposal count, different tokens/costs/text). The "
        "vendor's `seed` claim was UNVERIFIED before the run; the measurement fails it, so the "
        "seed is not sent and the records carry no seed rather than a seed that was not honoured "
        "(doc section 5 step 3b). Reproducibility of a call rests on its recorded prompt_hash + "
        "response_sha256 + model id/version."
    ),
)


@dataclass(frozen=True, slots=True)
class HttpConfig:
    """The shared client's limits: a per-request timeout and a response-size cap."""

    timeout_s: float = 60.0
    max_response_bytes: int = _MAX_RESPONSE_BYTES

    def __post_init__(self) -> None:
        if self.timeout_s <= 0:
            raise ProposerError(
                "a positive HTTP timeout is required",
                ProposerRefusal.PROVIDER_TIMEOUT,
            )
        if self.max_response_bytes < 1:
            raise ProposerError(
                "a positive response-size cap is required",
                ProposerRefusal.PROVIDER_RESPONSE_INVALID,
            )


class HttpJsonClient:
    """The minimal shared HTTP client: one POST, a timeout, a size cap, no redirects, no logs.

    The transport is injected, so every offline test binds a ``httpx.MockTransport``; the client
    itself never writes a log line (a request header carries a credential and a URL can carry a
    query string).
    """

    def __init__(
        self,
        config: HttpConfig | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._config = config if config is not None else HttpConfig()
        self._client = httpx.Client(
            timeout=httpx.Timeout(self._config.timeout_s),
            follow_redirects=False,
            transport=transport,
        )

    @property
    def config(self) -> HttpConfig:
        """The declared client limits."""
        return self._config

    def close(self) -> None:
        """Close the underlying connection pool."""
        self._client.close()

    def __enter__(self) -> HttpJsonClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _read_capped(self, response: httpx.Response, *, provider: str) -> bytes:
        """Read a streamed response, refusing as soon as it exceeds the declared cap.

        The loop stops at ``max_response_bytes + 1`` bytes: the over-cap response is never fully
        buffered, which is what makes the cap a resource bound rather than a post-hoc check.
        """
        cap = self._config.max_response_bytes
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_bytes():
            total += len(chunk)
            if total > cap:
                raise ProposerError(
                    f"the {provider} response exceeds the {cap}-byte cap; the stream was abandoned "
                    f"after {total} bytes rather than buffered",
                    ProposerRefusal.PROVIDER_RESPONSE_INVALID,
                )
            chunks.append(chunk)
        return b"".join(chunks)

    def post_json(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        payload: Mapping[str, object],
        provider: str,
    ) -> Mapping[str, object]:
        """POST ``payload`` as JSON and return the decoded JSON object.

        The body is read **incrementally** and the size cap is enforced *while* it arrives: the
        client abandons the response as soon as it exceeds
        :attr:`HttpConfig.max_response_bytes`, so the cap bounds what is buffered rather than what
        is checked afterwards.

        Raises:
            ProposerError: ``PROVIDER_TIMEOUT`` (the request exceeded its timeout),
                ``PROVIDER_HTTP_ERROR`` (a non-2xx status or a redirect, which this client never
                follows), ``PROVIDER_TRANSPORT_ERROR`` (any other transport failure) or
                ``PROVIDER_RESPONSE_INVALID`` (the body is not a JSON object, or exceeds the cap).
        """
        if not url.startswith("https://"):
            raise ProposerError(
                f"the {provider} endpoint {url!r} is not https",
                ProposerRefusal.PROVIDER_HTTP_ERROR,
            )
        try:
            with self._client.stream(
                "POST", url, headers=dict(headers), json=dict(payload)
            ) as response:
                status = response.status_code
                body = self._read_capped(response, provider=provider)
        except httpx.TimeoutException as exc:
            raise ProposerError(
                f"the {provider} request timed out after {self._config.timeout_s}s: "
                f"{type(exc).__name__}; nothing was recorded",
                ProposerRefusal.PROVIDER_TIMEOUT,
            ) from None
        except httpx.HTTPError as exc:
            raise ProposerError(
                f"the {provider} request failed in transport: {type(exc).__name__}; nothing was "
                "recorded",
                ProposerRefusal.PROVIDER_TRANSPORT_ERROR,
            ) from None
        if status >= 300:
            excerpt = body.decode("utf-8", errors="replace")[:200]
            raise ProposerError(
                f"the {provider} endpoint answered HTTP {status}: {excerpt!r} "
                "(the credential travels only in the request header, never in a response body)",
                ProposerRefusal.PROVIDER_HTTP_ERROR,
            )
        try:
            decoded: object = json.loads(body)
        except json.JSONDecodeError:
            raise ProposerError(
                f"the {provider} response is not JSON",
                ProposerRefusal.PROVIDER_RESPONSE_INVALID,
            ) from None
        if not isinstance(decoded, Mapping):
            raise ProposerError(
                f"the {provider} response is not a JSON object",
                ProposerRefusal.PROVIDER_RESPONSE_INVALID,
            )
        return cast(Mapping[str, object], decoded)


class ChatCompletionsProvider:
    """The OpenAI-compatible chat-completions provider (OpenAI and DeepSeek endpoints).

    Only ``model``, ``messages``, the declared decoding parameters and (when the endpoint supports
    it) the recorded seed are sent: the prompt envelope is *inside* the user message, and no local
    path, region name or campaign identifier travels beside it.
    """

    def __init__(
        self,
        endpoint: Endpoint,
        *,
        key: ProviderKey,
        transport: httpx.BaseTransport | None = None,
        client: HttpJsonClient | None = None,
    ) -> None:
        self._endpoint = endpoint
        self._key = key
        self._client = (
            client
            if client is not None
            else HttpJsonClient(HttpConfig(timeout_s=endpoint.timeout_s), transport=transport)
        )

    @property
    def identity(self) -> ModelIdentity:
        """The declared identity of this provider, with its seed claim and its declared evidence."""
        return ModelIdentity(
            provider=self._endpoint.provider,
            model_id=self._endpoint.model_id,
            seeds_supported=self._endpoint.seeds_supported,
            seed_capability_note=(
                self._endpoint.seeds_note.strip() if self._endpoint.seeds_supported else None
            ),
        )

    @property
    def reasoning_effort(self) -> str | None:
        """The declared reasoning effort this provider sends (None: no parameter is sent)."""
        return self._endpoint.reasoning_effort

    def request_body(self, request: CompletionRequest) -> dict[str, object]:
        """The exact JSON body one call sends (inspectable in tests; no secret is in it)."""
        body: dict[str, object] = {
            "model": self._endpoint.model_id,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            self._endpoint.max_tokens_parameter: request.max_output_tokens,
            "response_format": {"type": "json_object"},
        }
        if self._endpoint.temperature_supported:
            body["temperature"] = request.temperature
        if self._endpoint.reasoning_effort is not None:
            body["reasoning_effort"] = self._endpoint.reasoning_effort
        if request.seed is not None and self._endpoint.seeds_supported:
            body["seed"] = request.seed
        return body

    def complete(self, request: CompletionRequest) -> Completion:
        """One completion through the endpoint.

        Raises:
            ProposerError: any typed provider refusal (see
                :meth:`HttpJsonClient.post_json`), or ``PROVIDER_RESPONSE_INVALID`` when the
                response carries no message content.
        """
        decoded = self._client.post_json(
            self._endpoint.completion_url(),
            headers={"Content-Type": "application/json", **self._key.authorization_header()},
            payload=self.request_body(request),
            provider=self._endpoint.provider,
        )
        choices = decoded.get("choices")
        if not isinstance(choices, Sequence) or isinstance(choices, (str, bytes)) or not choices:
            raise ProposerError(
                f"the {self._endpoint.provider} response carries no choices",
                ProposerRefusal.PROVIDER_RESPONSE_INVALID,
            )
        first = choices[0]
        if not isinstance(first, Mapping):
            raise ProposerError(
                f"the {self._endpoint.provider} response's first choice is not an object",
                ProposerRefusal.PROVIDER_RESPONSE_INVALID,
            )
        message = cast(Mapping[str, object], first).get("message")
        if not isinstance(message, Mapping):
            raise ProposerError(
                f"the {self._endpoint.provider} response's first choice carries no message",
                ProposerRefusal.PROVIDER_RESPONSE_INVALID,
            )
        content = cast(Mapping[str, object], message).get("content")
        if not isinstance(content, str) or not content.strip():
            raise ProposerError(
                f"the {self._endpoint.provider} response carries no message content",
                ProposerRefusal.PROVIDER_RESPONSE_INVALID,
            )
        reported = decoded.get("model")
        model_id = reported if isinstance(reported, str) and reported else self._endpoint.model_id
        return Completion(text=content, model_id=model_id, usage=_usage(decoded.get("usage")))


def _usage(raw: object) -> CompletionUsage | None:
    """The reported usage, or ``None``: a provider that reports none is recorded as null+reason."""
    if not isinstance(raw, Mapping):
        return None
    usage = cast(Mapping[str, object], raw)
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    if not _is_count(prompt_tokens) or not _is_count(completion_tokens):
        return None
    return CompletionUsage(
        prompt_tokens=cast(int, prompt_tokens), completion_tokens=cast(int, completion_tokens)
    )


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def openai_provider(
    *, key: ProviderKey | None = None, transport: httpx.BaseTransport | None = None
) -> ChatCompletionsProvider:
    """The OpenAI provider; the key comes from ``OPENAI_API_KEY`` unless one is injected."""
    resolved = key if key is not None else ProviderKey.from_env(OPENAI_ENDPOINT.key_env)
    return ChatCompletionsProvider(OPENAI_ENDPOINT, key=resolved, transport=transport)


def deepseek_provider(
    *, key: ProviderKey | None = None, transport: httpx.BaseTransport | None = None
) -> ChatCompletionsProvider:
    """The DeepSeek provider; the key comes from ``DEEPSEEK_API_KEY`` unless one is injected."""
    resolved = key if key is not None else ProviderKey.from_env(DEEPSEEK_ENDPOINT.key_env)
    return ChatCompletionsProvider(DEEPSEEK_ENDPOINT, key=resolved, transport=transport)


# --------------------------------------------------------------------------------------------
# The in-process fake
# --------------------------------------------------------------------------------------------

#: The three card fields a script cannot know and the model fills ([G p.28] hypothesis card). The
#: fake fills them deterministically; a real model is free to say anything, which is why the card
#: is the recorded rationale rather than a computed value.
_FAKE_CARD_FILLS: Final[dict[str, tuple[str, str, str]]] = {
    "trend": (
        "slow information diffusion means recent relative strength keeps predicting the next day's "
        "cross-section",
        "a one-day holding period turns over once a day, so the edge must exceed one round trip of "
        "the declared 1x taker cost",
        "a size or liquidity sort could explain part of the spread if the winners are "
        "systematically more liquid",
    ),
    "cross_sectional_momentum": (
        "temporary inventory imbalances persist into the next decision when the cross-section is "
        "ranked against itself",
        "the added one-day term is a short-horizon signal, so its contribution is measured net of "
        "the same declared costs as the longer window",
        "a market-beta difference between the top and bottom quintiles",
    ),
    "reversal_with_cost_limit": (
        "liquidity provision after a one-day move: the losers rebound because the sellers were "
        "impatient, not informed",
        "the rebound is small, so the family is only proposed at windows whose measured reversal "
        "clears the 1x cost screen",
        "a bid-ask bounce in the daily close, which the cost screen is declared to absorb",
    ),
    "past_funding_interaction": (
        "funding settlements are the price of crowded positioning, so the most-funded names "
        "carry a negative carry that shows up in the next day's return",
        "funding is settled separately from the taker cost of the 1x scenario, so both legs of the "
        "declared cost are visible",
        "the venue's own funding regime change, which a window-robustness check would expose",
    ),
}


def _fake_windows(family: str, *, seed: int, count: int) -> tuple[str, ...]:
    """The family's declared variant names, rotated deterministically by the seed."""
    names = tuple(variant.name for variant in declared_variants(family))
    start = seed % len(names)
    return tuple(names[(start + offset) % len(names)] for offset in range(count))


@dataclass(frozen=True, slots=True)
class FakeProvider:
    """The deterministic in-process provider: no network, no key, byte-identical across runs.

    It reads the canonical request block out of the user message (the same block a vendor model
    would read), echoes the [G p.28] start-list templates with the declared windows rotated by the
    request seed, and fills the card's model-produced fields. Two calls with the same messages and
    the same seed return the same text, which is what lets the tests assert prompt-hash stability
    without a vendor.
    """

    provider_name: str = FAKE_PROVIDER_NAME
    model_id: str = FAKE_MODEL_ID
    seeds_supported: bool = True
    #: Declared per-call token counts (the fake reports usage exactly like a vendor does), and a
    #: declared completion length, so the cost arithmetic has real inputs.
    prompt_tokens: int = 1024
    completion_tokens: int = 2048
    #: The requests this provider answered, in order: the test hook for "what was sent" (the
    #: messages only; a key is never part of a request). The list is appended to in place, which a
    #: frozen dataclass permits (the attribute is never rebound).
    calls: list[CompletionRequest] = field(default_factory=list)

    @property
    def identity(self) -> ModelIdentity:
        """The declared fake identity (it is never mistaken for a vendor model)."""
        return ModelIdentity(
            provider=self.provider_name,
            model_id=self.model_id,
            seeds_supported=self.seeds_supported,
        )

    def complete(self, request: CompletionRequest) -> Completion:
        """The deterministic response for one request (no I/O at all)."""
        self.calls.append(request)
        envelope = _request_block(request.user)
        response = self._respond(envelope)
        return Completion(
            text=response,
            model_id=self.model_id,
            usage=CompletionUsage(
                prompt_tokens=self.prompt_tokens, completion_tokens=self.completion_tokens
            ),
        )

    def _respond(self, envelope: Mapping[str, object]) -> str:
        """Dispatch on the request block: a proposal request, or a critique request."""
        if "proposal" in envelope:
            return self._critique(envelope)
        return self._proposals(envelope)

    def _critique(self, envelope: Mapping[str, object]) -> str:
        """A deterministic review that mirrors the scripted critic's own four checks.

        The fake is a stand-in, not a second opinion: it rebuilds the proposal from the block and
        runs the public scripted checks, so a test that wants a *disagreeing* reviewer declares one
        by construction (for example a critic whose selection history already holds every family).
        The mirror calls the scripted functions themselves - including the reference-based
        unavailable-input check - so the two implementations cannot drift: a change to a scripted
        check reaches the fake in the same commit (the conformance suite cross-checks the pair).
        """
        checks = [str(check) for check in cast(Sequence[object], _block_value(envelope, "checks"))]
        proposal_row = _block_value(envelope, "proposal")
        if not isinstance(proposal_row, Mapping):
            raise ProposerError(
                "the critique request's `proposal` is not an object",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        proposal_map = cast(Mapping[str, object], proposal_row)
        family = str(_block_value(proposal_map, "family"))
        attempt_id = str(_block_value(proposal_map, "attempt_id"))
        variant_row = _block_value(proposal_map, "variant")
        card_row = _block_value(proposal_map, "card")
        proposal = Proposal(
            attempt_id=attempt_id,
            family=family,
            variant=variant_from_mapping(variant_row, family=family, where="the critique request"),
            card=card_from_mapping(card_row, where="the critique request's card"),
        )
        history = envelope.get("selection_history")
        history_map = cast(Mapping[str, object], history) if isinstance(history, Mapping) else {}
        represented = frozenset(
            str(name)
            for name in cast(Sequence[object], history_map.get("represented_families", ()))
        )
        accepted = frozenset(
            str(name) for name in cast(Sequence[object], history_map.get("accepted_variants", ()))
        )
        results: dict[str, tuple[bool, str]] = {
            "mechanism_coherence": mechanism_coherent(proposal),
            "already_represented": already_represented(proposal, history=represented),
            "dependent_on_unavailable_inputs": depends_on_unavailable_inputs(proposal),
            "falsifiability": falsifiable(proposal),
        }
        if proposal.variant.name in accepted:
            results["already_represented"] = (
                False,
                "the declared variant was already accepted in this campaign",
            )
        body: dict[str, object] = {}
        for name in checks:
            if name not in results:
                raise ProposerError(
                    f"the requested check {name!r} is not one of the frozen four "
                    f"{sorted(results)}; a spec that names an unknown check is refused rather than "
                    "answered with a guess",
                    ProposerRefusal.CRITIC_CHECK_UNKNOWN,
                )
            passed, reason = results[name]
            body[name] = {"passed": passed, "reason": reason}
        return json.dumps({"checks": body}, sort_keys=True)

    def _proposals(self, envelope: Mapping[str, object]) -> str:
        """The deterministic proposal response (the [G p.28] start list, cards filled)."""
        limits = envelope.get("limits")
        campaign = envelope.get("campaign")
        if not isinstance(limits, Mapping) or not isinstance(campaign, Mapping):
            raise ProposerError(
                "the request block carries no limits/campaign section; the fake provider refuses "
                "a prompt it cannot read (it stands in for the model, not for the parser)",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        limits_map = cast(Mapping[str, object], limits)
        campaign_map = cast(Mapping[str, object], campaign)
        families = [
            str(family)
            for family in cast(Sequence[object], _block_value(limits_map, "start_list_families"))
        ]
        max_hypotheses = _block_int(limits_map, "max_hypotheses")
        max_variants = _block_int(limits_map, "max_variants_per_hypothesis")
        seed = _block_int(campaign_map, "seed")
        hypotheses: list[dict[str, object]] = []
        for family in families[:max_hypotheses]:
            variants = _fake_windows(family, seed=seed, count=min(3, max_variants))
            declared = {variant.name: variant for variant in declared_variants(family)}
            card = hypothesis_card(family)
            filled = _FAKE_CARD_FILLS[family]
            card_rows: dict[str, object] = {}
            for field_name, value in card.fields:
                if value is not None:
                    card_rows[field_name] = {"value": value, "null_reason": None}
            for field_name, value in zip(
                (
                    "why_the_effect_might_exist",
                    "why_it_survives_costs",
                    "which_known_factor_could_explain_it",
                ),
                filled,
                strict=True,
            ):
                card_rows[field_name] = {"value": value, "null_reason": None}
            hypotheses.append(
                {
                    "family": family,
                    "card": card_rows,
                    "variants": [
                        {
                            "name": name,
                            "source": declared[name].source,
                            "declared_windows_days": list(declared[name].declared_windows_days),
                            "declared_parameters": [
                                [parameter, str(value)]
                                for parameter, value in declared[name].declared_parameters
                            ],
                        }
                        for name in variants
                    ],
                }
            )
        return json.dumps({"hypotheses": hypotheses}, sort_keys=True)


def _block_value(block: Mapping[str, object], key: str) -> object:
    """One required key of the request block, as a typed refusal when it is absent."""
    if key not in block:
        raise ProposerError(
            f"the request block omits {key!r}; the fake provider refuses a prompt it cannot read",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    return block[key]


def _block_int(block: Mapping[str, object], key: str) -> int:
    """One required integer key of the request block."""
    value = _block_value(block, key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProposerError(
            f"the request block's {key!r} is {value!r}, not an integer",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    return value


def _request_block(user: str) -> Mapping[str, object]:
    """The canonical request block the prompt embeds (the fake's only input)."""
    start = user.find(REQUEST_OPEN)
    end = user.find(REQUEST_CLOSE)
    if start == -1 or end <= start:
        raise ProposerError(
            f"the user message carries no request block between {REQUEST_OPEN} and {REQUEST_CLOSE}",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    raw = user[start + len(REQUEST_OPEN) : end].strip()
    try:
        decoded: object = json.loads(raw)
    except json.JSONDecodeError:
        raise ProposerError(
            "the request block is not valid JSON; the fake provider refuses it rather than "
            "guessing",
            ProposerRefusal.RESPONSE_MALFORMED,
        ) from None
    if not isinstance(decoded, Mapping):
        raise ProposerError(
            "the request block is not a JSON object",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    return cast(Mapping[str, object], decoded)
