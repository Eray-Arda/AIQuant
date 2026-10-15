"""The Phase-1 LLM critic: the scripted critic's interface, with the verdicts recorded as evidence.

Authority: [G p.28] ("The critic checks whether the mechanism is coherent, already represented or
dependent on unavailable information"; a proposal "writes a falsifiable hypothesis") and PD54
(``docs/plan_phase1.md``): "**the critic is an LLM mirror** of the scripted critic. Its verdicts are
recorded evidence; the frozen decision function (screens, freeze rule, primary test) remains the
only thing that promotes [G p.35]. A critic veto cannot override a frozen-rule promotion, and a
critic approval cannot promote."

**The non-override property is structural, not a promise.** :class:`LlmCritic` implements
:class:`aiquant.campaigns.interfaces.Critic` and returns
:class:`aiquant.campaigns.interfaces.CritiqueOutcome` - a value no stage of the frozen decision
function consumes: the pipeline takes no critic argument, and promotion is computed from the
registry's evaluated candidates. A review can only ever *add* a recorded row. The test suite asserts
both halves: a critic rejecting every proposal changes no promotion field of a campaign's record,
and a critic accepting every proposal promotes nothing.

The four check names are the frozen ``proposer.critic_checks`` list, in order. A response that omits
one is a typed refusal (``CRITIC_CHECK_MISSING``): a partial review is never recorded as a complete
one. The critic sees the proposal and the campaign's declared selection history only - never
performance, never a holdout value (PD55), which is exactly what the scripted critic reads.

**The bounded re-ask policy** (2026-10-16) lives in :meth:`LlmCritic.review`, mirroring the
proposer's: a completed review whose response the parser refuses with
:data:`CRITIC_REASK_REFUSALS` (``RESPONSE_MALFORMED``/``CRITIC_CHECK_MISSING``) is re-asked - same
prompt, same seed - up to :data:`MAX_CRITIC_ATTEMPTS` calls, each attempt its own recorded call in
the ledger. A *verdict* is never re-asked: a well-formed review stands, accepting or rejecting.
When every attempt is refused the last refusal is re-raised and no verdict is recorded.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Final, cast

from aiquant.campaigns.interfaces import CritiqueOutcome, Proposal
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.llm import (
    COST_REASON_NO_PRICE,
    COST_REASON_NO_USAGE,
    CURRENCY,
    NO_SEED_REASON_PROVIDER_UNSUPPORTED,
    PRICE_TABLE,
    TOKENS_REASON_NOT_REPORTED,
    CallRecord,
    cost_estimate,
)
from aiquant.search.proposer.prompt import (
    CRITIC_CHECKS_DECLARED,
    REQUEST_CLOSE,
    REQUEST_OPEN,
    Prompt,
    canonical_prompt_hash,
)
from aiquant.search.proposer.providers import (
    Completion,
    CompletionRequest,
    ModelIdentity,
    Provider,
)
from aiquant.search.spec import canonical_json

__all__ = [
    "CRITIC_REASK_REFUSALS",
    "CRITIC_REJECTED_CODE",
    "CRITIC_SYSTEM_PROMPT",
    "LLM_CRITIC_VERSION",
    "MAX_CRITIC_ATTEMPTS",
    "CampaignCritique",
    "CriticLedger",
    "LlmCritic",
]

#: The critic's version, recorded in the campaign record in place of the scripted critic's.
#: **It stays v1 when the bounded re-ask is added (2026-10-16).** PD53's version rule is
#: prompt-driven ("a prompt change is a new ``proposer_policy_version``, never a silent edit"), and
#: this policy adds no prompt change: the reviewer's system prompt, its four checks and its inputs
#: are identical - the re-ask is behavior around an unchanged question. (The proposer's bump to
#: ``llm-p1-proposer-v2`` was owed to its *prompt* change; its re-ask rode along because the
#: version changed anyway.) The attempt structure is still visible under v1: every call this
#: version records carries its ``attempt_index`` and its refusal code, so the evidence is
#: self-describing rather than merely versioned.
LLM_CRITIC_VERSION: Final = "llm-p1-critic-v1"

#: The critic's cap in the same bounded re-ask policy as the proposer's
#: (:data:`aiquant.search.proposer.llm.MAX_PROPOSER_ATTEMPTS`): **one first review plus two
#: re-asks**. Declared here, in the critic's own module, so each role's cap is named where it
#: applies; the test suite pins the two equal, so neither role's policy can drift from the
#: other's silently. It is not a CLI flag, not a constructor argument and not a spec leaf.
MAX_CRITIC_ATTEMPTS: Final = 3

#: The refusals a completed review is re-asked after: the response did not parse
#: (``RESPONSE_MALFORMED``) or omitted one of the frozen checks (``CRITIC_CHECK_MISSING``) - the
#: reviewer's answer broke the declared contract and could honour it on a fresh draw. A **verdict**
#: is never re-asked: a well-formed review stands, accepting or rejecting (PD54 - a verdict is
#: recorded evidence, not a shape error). ``CRITIC_CHECK_UNKNOWN`` (a requested check outside the
#: frozen four: a request/configuration boundary) and every ``PROVIDER_*`` failure propagate on
#: their first occurrence.
CRITIC_REASK_REFUSALS: Final[frozenset[ProposerRefusal]] = frozenset(
    {
        ProposerRefusal.RESPONSE_MALFORMED,
        ProposerRefusal.CRITIC_CHECK_MISSING,
    }
)

#: The code a rejected review carries (the scripted critic's own code, so a reader sees one name).
CRITIC_REJECTED_CODE: Final = "CRITIC_REJECTED"

#: The detail a fully passing review carries (the scripted critic's own sentence).
CRITIC_DETAIL_ACCEPTED: Final = "every check passed"

#: The critic's fixed, versioned policy text (part of every critic prompt hash).
CRITIC_SYSTEM_PROMPT: Final = (
    "You are the hypothesis critic of a preregistered quantitative research protocol ([G p.28]). "
    "You review ONE proposal and answer the four frozen checks, in order:\n"
    "  mechanism_coherence - is the stated mechanism coherent, and is a prediction stated for a "
    "declared family?\n"
    "  already_represented - is the family already represented in the declared selection history?\n"
    "  dependent_on_unavailable_inputs - does the proposal name any field or operator outside the "
    "declared available set?\n"
    "  falsifiability - does the card state what would refute the hypothesis?\n"
    "You see the proposal and the campaign's declared selection history only. No performance "
    "number exists in your input, and a reviewer must not invent one.\n"
    "Your verdict is RECORDED EVIDENCE: it can neither promote nor demote a candidate. The frozen "
    "decision function alone promotes.\n"
    "Answer with one JSON object and nothing else:\n"
    '{"checks": {"<check name>": {"passed": bool, "reason": str}, ...}}'
)


@dataclass(slots=True)
class CriticLedger:
    """The critic's recorded evidence: every completed call and every verdict row, in order.

    A campaign may construct several :class:`LlmCritic` copies (one per accepted variant, as the
    scripted critic's ``accept`` does); they share one ledger, so the evidence stays in one place.
    Every call row carries its ``attempt_index`` (a re-ask is a numbered attempt of its review),
    so :attr:`reattempts` - the reviews that needed more than one call - is derived, never
    assumed: the re-ask is visible in the critic's evidence exactly as it is in the proposer's.
    """

    calls: list[CallRecord] = field(default_factory=list)
    verdicts: list[dict[str, object]] = field(default_factory=list)

    @property
    def reattempts(self) -> int:
        """How many of the critic's calls were attempts after a first one (the re-ask count)."""
        return sum(1 for call in self.calls if call.attempt_index > 1)

    @property
    def prompt_hash(self) -> str | None:
        """SHA-256 over the ordered call hashes (the critic-side campaign ``prompt_hash``)."""
        if not self.calls:
            return None
        if len(self.calls) == 1:
            return self.calls[0].prompt_hash
        carries = {"call_prompt_hashes": [call.prompt_hash for call in self.calls]}
        return hashlib.sha256(canonical_json(carries).encode("ascii")).hexdigest()

    @property
    def cost_estimate(self) -> Decimal | None:
        """The critic's model cost, or ``None`` with :attr:`cost_reason`."""
        costs = [call.cost_estimate for call in self.calls]
        if not costs or any(cost is None for cost in costs):
            return None
        return sum((cost for cost in costs if cost is not None), Decimal(0))

    @property
    def cost_reason(self) -> str | None:
        """Why the critic's cost is null, or ``None`` when it is estimated."""
        if not self.calls:
            return "no_llm_call_recorded"
        if all(call.cost_reason is None for call in self.calls):
            return None
        if any(call.tokens_reason is not None for call in self.calls):
            return COST_REASON_NO_USAGE
        return COST_REASON_NO_PRICE

    def to_mapping(self) -> dict[str, object]:
        """The evidence as the block a Phase-1 record or the dry run publishes."""
        return {
            "prompt_hash": self.prompt_hash,
            "call_count": len(self.calls),
            "calls": [call.to_mapping() for call in self.calls],
            "verdicts": [dict(verdict) for verdict in self.verdicts],
            "model_cost_per_campaign": (
                None if self.cost_estimate is None else str(self.cost_estimate)
            ),
            "cost_reason": self.cost_reason,
            "currency": CURRENCY,
            "reattempts": self.reattempts,
        }


@dataclass(frozen=True, slots=True)
class CampaignCritique:
    """One campaign's recorded critique: the version that reviewed, its verdicts and its cost.

    This is the object a campaign record derives its ``critic_version`` from, so the field names a
    critic whose verdicts exist in the same artefact - never a version assembled separately from
    the review it claims (PD54: the verdicts are recorded evidence).
    """

    campaign_id: str
    version: str
    verdicts: tuple[Mapping[str, object], ...]
    model_cost: Decimal | None = None
    cost_reason: str | None = None

    def __post_init__(self) -> None:
        if not self.verdicts:
            raise ProposerError(
                "a campaign critique with no verdicts is not evidence",
                ProposerRefusal.CRITIC_CHECK_MISSING,
            )

    @property
    def verdict_count(self) -> int:
        """How many proposals this campaign's critique covers."""
        return len(self.verdicts)

    @property
    def accepted_count(self) -> int:
        """How many of the reviewed proposals the critic accepted."""
        return sum(1 for row in self.verdicts if row.get("accepted") is True)


@dataclass(frozen=True, slots=True)
class LlmCritic:
    """The [G p.28] critic answered by an LLM, mirroring the scripted critic's interface.

    The selection-history fields mirror ``aiquant.campaigns.critic.ScriptedCritic``
    (``represented_families``, ``accepted_variants``); :meth:`accept` returns a copy exactly as the
    scripted ``accept`` does, and every copy appends to the same :class:`CriticLedger`.
    """

    provider: Provider
    checks: tuple[str, ...] = CRITIC_CHECKS_DECLARED
    represented_families: frozenset[str] = frozenset()
    accepted_variants: frozenset[str] = frozenset()
    ledger: CriticLedger = field(default_factory=CriticLedger)
    version: str = LLM_CRITIC_VERSION
    seed: int = 0
    max_output_tokens: int = 2048

    @property
    def proposer_seed(self) -> int | None:
        """The seed sent to the reviewer model, or ``None`` with :attr:`proposer_seed_reason`."""
        return self.seed if self.provider.identity.seeds_supported else None

    @property
    def proposer_seed_reason(self) -> str | None:
        """Why no seed is recorded, or ``None`` when one is."""
        if self.provider.identity.seeds_supported:
            return None
        return NO_SEED_REASON_PROVIDER_UNSUPPORTED

    def accept(self, proposal: Proposal) -> LlmCritic:
        """A copy of this critic with the proposal accepted: its variant and its family remembered.

        The runner's propose-stage filter advances the critic with this after every accepted
        proposal (reading C6-R15), exactly as the scripted critic does, so the two implementations
        carry the same campaign state and a later round sees the family as represented. The copy
        shares :attr:`ledger`, so the evidence of both critics stays in one ordered list.
        """
        return replace(
            self,
            accepted_variants=self.accepted_variants | {proposal.variant.name},
            represented_families=self.represented_families | {proposal.family},
        )

    def build_prompt(self, proposal: Proposal) -> str:
        """The user message of one review: the proposal plus the declared selection history.

        Nothing else is reachable from here - the proposal and the two declared sets, which are
        exactly the fields the scripted critic reads.
        """
        request: dict[str, object] = {
            "schema_version": "p1-critique-request-v1",
            "checks": list(self.checks),
            "proposal": {
                "attempt_id": proposal.attempt_id,
                "family": proposal.family,
                "variant": {
                    "name": proposal.variant.name,
                    "source": proposal.variant.source,
                    "declared_windows_days": list(proposal.variant.declared_windows_days),
                    "declared_parameters": [
                        [name, str(value)] for name, value in proposal.variant.declared_parameters
                    ],
                },
                "card": proposal.card.as_mapping(),
            },
            "selection_history": {
                "represented_families": sorted(self.represented_families),
                "accepted_variants": sorted(self.accepted_variants),
            },
        }
        return (
            "One proposal review follows.\n"
            f"{REQUEST_OPEN}\n{canonical_json(request)}\n{REQUEST_CLOSE}\n"
        )

    def review(self, proposal: Proposal) -> CritiqueOutcome:
        """Review one proposal; returns one row per frozen check plus the decision.

        The returned value is recorded evidence: the frozen decision function never consumes it
        (PD54), so a rejection cannot demote and an acceptance cannot promote.

        **The bounded re-ask policy** (mirroring the proposer's, 2026-10-16): a call that completed
        but whose response the parser refused with :data:`CRITIC_REASK_REFUSALS`
        (``RESPONSE_MALFORMED``/``CRITIC_CHECK_MISSING``) is re-asked with the *same* prompt and
        the *same* seed, up to :data:`MAX_CRITIC_ATTEMPTS` calls per review; each attempt is its
        own recorded call, with its ``attempt_index`` and its refusal code ([G p.25]: nothing is
        overwritten, and a retry links to its predecessor). A **verdict** is never re-asked: an
        answer that parses stands, accepting or rejecting. Every other refusal propagates on its
        first occurrence. When all attempts are refused, the last refusal is re-raised and no
        verdict row is recorded.

        A **billed review whose verdict is refused** is still recorded (tokens, cost, the refusal
        code) before it is re-asked or re-raised: the reviewer ran and the money was spent, so the
        cost evidence is complete rather than a lower bound. Only a call that never returned - a
        transport failure or a timeout - records nothing, and it is never re-asked.

        Raises:
            ProposerError: a provider failure (``PROVIDER_*``, nothing recorded, no re-ask), or a
                response that omits a frozen check (``CRITIC_CHECK_MISSING``) or states a
                malformed verdict (``RESPONSE_MALFORMED``) - recorded, then re-asked up to the cap
                and re-raised.
        """
        user = self.build_prompt(proposal)
        prompt_hash = canonical_prompt_hash(Prompt(system=CRITIC_SYSTEM_PROMPT, user=user))
        identity = self.provider.identity
        attempt_index = 1
        while True:
            completion = self.provider.complete(
                CompletionRequest(
                    system=CRITIC_SYSTEM_PROMPT,
                    user=user,
                    seed=self.proposer_seed,
                    max_output_tokens=self.max_output_tokens,
                )
            )
            try:
                verdicts = _verdicts(completion.text, checks=self.checks)
            except ProposerError as refusal:
                self._record_call(
                    proposal=proposal,
                    completion=completion,
                    prompt_hash=prompt_hash,
                    identity=identity,
                    refusal_code=str(refusal.code),
                    attempt_index=attempt_index,
                )
                if (
                    refusal.code not in CRITIC_REASK_REFUSALS
                    or attempt_index == MAX_CRITIC_ATTEMPTS
                ):
                    raise
                attempt_index += 1
                continue
            self._record_call(
                proposal=proposal,
                completion=completion,
                prompt_hash=prompt_hash,
                identity=identity,
                refusal_code=None,
                attempt_index=attempt_index,
            )
            break
        checks = tuple((name, passed) for name, (passed, _) in verdicts)
        accepted = all(passed for _, passed in checks)
        failures = [reason for _, (passed, reason) in verdicts if not passed]
        outcome = CritiqueOutcome(
            proposal_id=proposal.attempt_id,
            checks=checks,
            accepted=accepted,
            code=None if accepted else CRITIC_REJECTED_CODE,
            detail=CRITIC_DETAIL_ACCEPTED if accepted else "; ".join(failures),
        )
        self.ledger.verdicts.append(
            {
                "proposal_id": proposal.attempt_id,
                "version": self.version,
                "checks": dict(checks),
                "accepted": accepted,
                "code": outcome.code,
                "detail": outcome.detail,
                "prompt_hash": prompt_hash,
                "overrides_promotion": False,
            }
        )
        return outcome

    def _record_call(
        self,
        *,
        proposal: Proposal,
        completion: Completion,
        prompt_hash: str,
        identity: ModelIdentity,
        refusal_code: str | None,
        attempt_index: int,
    ) -> None:
        """Append one completed review to the shared ledger (the call was billed either way)."""
        self.ledger.calls.append(
            _call_record(
                proposal=proposal,
                completion=completion,
                prompt_hash=prompt_hash,
                identity=identity,
                call_index=len(self.ledger.calls) + 1,
                seed=self.proposer_seed,
                seed_reason=self.proposer_seed_reason,
                refusal_code=refusal_code,
                attempt_index=attempt_index,
            )
        )

    @property
    def evidence(self) -> tuple[Mapping[str, object], ...]:
        """The recorded verdict rows, in review order."""
        return tuple(dict(verdict) for verdict in self.ledger.verdicts)

    def campaign_evidence(self, campaign_id: str) -> CampaignCritique:
        """This critic's verdicts for one campaign, as the evidence a record derives from.

        The campaign record's ``critic_version`` must name the critic that *actually* reviewed the
        campaign, so the version travels with the verdicts it produced rather than being asserted
        independently. Reviewing nothing is not evidence: an empty critique refuses.

        Raises:
            ProposerError: no verdict carries this campaign id (the critic reviewed nothing here).
        """
        rows = tuple(
            dict(verdict)
            for verdict in self.ledger.verdicts
            if str(verdict["proposal_id"]).startswith(f"{campaign_id}-")
        )
        if not rows:
            raise ProposerError(
                f"this critic recorded no verdict for the campaign {campaign_id!r}, so it cannot "
                "supply its evidence: an unrecorded version is a declaration, never provenance",
                ProposerRefusal.CRITIC_CHECK_MISSING,
            )
        return CampaignCritique(
            campaign_id=campaign_id,
            version=self.version,
            verdicts=rows,
            model_cost=self.ledger.cost_estimate,
            cost_reason=self.ledger.cost_reason,
        )


def _verdicts(text: str, *, checks: tuple[str, ...]) -> tuple[tuple[str, tuple[bool, str]], ...]:
    """Parse the reviewer's verdicts, in the frozen check order.

    Raises:
        ProposerError: the response carries no JSON object (``RESPONSE_MALFORMED``), omits one of
            the frozen checks (``CRITIC_CHECK_MISSING``), or states a verdict whose ``passed`` is
            not a boolean or whose ``reason`` is empty (``RESPONSE_MALFORMED``).
    """
    start = text.find("{")
    end = text.rfind("}")
    candidates = [text] if start == -1 or end <= start else [text, text[start : end + 1]]
    decoded: Mapping[str, object] | None = None
    for candidate in candidates:
        try:
            parsed: object = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, Mapping):
            decoded = cast(Mapping[str, object], parsed)
            break
    if decoded is None:
        raise ProposerError(
            "the critic's response carries no JSON object",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    raw = decoded.get("checks")
    if not isinstance(raw, Mapping):
        raise ProposerError(
            "the critic's response carries no `checks` object",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    check_rows = cast(Mapping[str, object], raw)
    rows: list[tuple[str, tuple[bool, str]]] = []
    for name in checks:
        if name not in check_rows:
            raise ProposerError(
                f"the critic's response omits the frozen check {name!r}; a partial review is never "
                "recorded as a complete one",
                ProposerRefusal.CRITIC_CHECK_MISSING,
            )
        entry = check_rows[name]
        if not isinstance(entry, Mapping):
            raise ProposerError(
                f"the critic's verdict for {name!r} is not an object",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        entry_map = cast(Mapping[str, object], entry)
        passed = entry_map.get("passed")
        reason = entry_map.get("reason")
        if not isinstance(passed, bool):
            raise ProposerError(
                f"the critic's verdict for {name!r} carries {passed!r}, not a boolean",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        if not isinstance(reason, str) or not reason.strip():
            raise ProposerError(
                f"the critic's verdict for {name!r} states no reason; a verdict without a reason "
                "is not recorded evidence",
                ProposerRefusal.RESPONSE_MALFORMED,
            )
        rows.append((name, (passed, reason.strip())))
    extra = sorted(str(name) for name in check_rows if name not in checks)
    if extra:
        raise ProposerError(
            f"the critic's response carries checks outside the frozen list: {extra}",
            ProposerRefusal.RESPONSE_MALFORMED,
        )
    return tuple(rows)


def _call_record(
    *,
    proposal: Proposal,
    completion: Completion,
    prompt_hash: str,
    identity: ModelIdentity,
    call_index: int,
    seed: int | None,
    seed_reason: str | None,
    refusal_code: str | None,
    attempt_index: int,
) -> CallRecord:
    """The record of one completed critic call (usage and cost null-with-reason when missing).

    ``attempt_index`` is the call's 1-based attempt within its review, the link [G p.25] requires
    of a retry: the first call of a review is attempt 1, a re-ask after a
    ``RESPONSE_MALFORMED``/``CRITIC_CHECK_MISSING`` refusal is attempt 2 (or 3), and the record
    shows it on the row rather than only in the review's outcome.
    """
    usage = completion.usage
    price = PRICE_TABLE.get(identity.model_id)
    estimated: Decimal | None = None
    cost_reason: str | None = None
    if usage is None:
        cost_reason = COST_REASON_NO_USAGE
    elif price is None:
        cost_reason = COST_REASON_NO_PRICE
    else:
        estimated = cost_estimate(usage, price)
    return CallRecord(
        call_index=call_index,
        attempt_index=attempt_index,
        subject_id=proposal.attempt_id,
        prompt_hash=prompt_hash,
        response_sha256=hashlib.sha256(completion.text.encode("utf-8")).hexdigest(),
        provider=identity.provider,
        model_id=identity.model_id,
        model_version=completion.model_id,
        proposer_seed=seed,
        proposer_seed_reason=seed_reason,
        prompt_tokens=None if usage is None else usage.prompt_tokens,
        completion_tokens=None if usage is None else usage.completion_tokens,
        tokens_reason=None if usage is not None else TOKENS_REASON_NOT_REPORTED,
        cost_estimate=estimated,
        cost_reason=cost_reason,
        refusal_code=refusal_code,
        seed_capability_note=identity.seed_capability_note,
    )
