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
one. The critic sees the proposal, the campaign's declared selection history and the request's
declared available-input vocabulary only - never performance, never a holdout value (PD55). The
proposal and the history are exactly what the scripted critic reads; the vocabulary is what lets
this critic judge ``dependent_on_unavailable_inputs`` against a *declared* set instead of a guess.

**The checks are stated as PASS conditions** (2026-10-16; the live smoke's defect). Until v2 the
fixed text posed the four checks as questions ("``already_represented`` - is the family already
represented in the declared selection history?") while the response schema demands
``{"passed": bool, ...}``: the live reviewer answered the question literally - "the declared
selection history shows no accepted variants or represented families, so the 'trend' family is not
yet represented" - and recorded ``passed: false``, the **inverse** of the scripted critic's
polarity (``ScriptedCritic.already_represented`` is true exactly when the family is absent), so the
proposals the protocol wanted accepted were refused as duplicates. The same ambiguity cut the other
way for ``dependent_on_unavailable_inputs`` (the review request published no vocabulary to judge
against, so a proposal scoring ``past_funding_sum`` - a field the real panel cannot provide - was
accepted). Both halves are fixed in the fixed text and the request block: every check is one
explicit PASS condition under one stated ``passed`` convention, and the request's
``available_inputs`` section publishes the declared vocabularies, or says they are not declared -
never an invented one. This is the prompt change that moves :data:`LLM_CRITIC_VERSION` to v2
(``docs/phase1_llm_proposer.md`` section 12; ``specs/lpr_design.md`` section 11).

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
from aiquant.search.dsl import field_spec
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
    "CRITIQUE_SCHEMA_VERSION",
    "LLM_CRITIC_VERSION",
    "MAX_CRITIC_ATTEMPTS",
    "CampaignCritique",
    "CriticLedger",
    "LlmCritic",
]

#: The critic's version, recorded in the campaign record in place of the scripted critic's.
#: **v1 -> v2 (2026-10-16): the check-polarity and vocabulary fix.** PD53's version rule is
#: prompt-driven ("a prompt change is a new ``proposer_policy_version``, never a silent edit"), and
#: this change is exactly a prompt change, input included: the fixed text now states the four checks
#: as explicit PASS conditions under one stated ``passed`` convention (v1 asked them as questions,
#: and the live reviewer answered them as questions - "the family is not yet represented" recorded
#: as ``passed: false``, the scripted critic's polarity inverted), and the review request gains the
#: declared available-input vocabulary (``available_inputs``; :data:`CRITIQUE_SCHEMA_VERSION` v2),
#: without which ``dependent_on_unavailable_inputs`` cannot be judged. The bounded re-ask policy
#: (2026-10-16) rode under v1 because it changed no prompt, check or input; it rides under v2
#: unchanged.
LLM_CRITIC_VERSION: Final = "llm-p1-critic-v3"

#: The critique request block's schema version: the wire shape of the review request (and therefore
#: of every critic prompt hash). **v2 (2026-10-16)** adds the top-level ``available_inputs``
#: section (the declared readable-field vocabulary and the frozen window grid); v1 was the initial
#: P1 critique request. A schema change versions the *shape*; a change to the reviewer's fixed text
#: is a new :data:`LLM_CRITIC_VERSION` - the two move independently, as they do on the proposer's
#: side.
CRITIQUE_SCHEMA_VERSION: Final = "p1-critique-request-v2"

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

#: The critic's fixed, versioned policy text (part of every critic prompt hash). The 2026-10-16
#: polarity fix (v2, :data:`LLM_CRITIC_VERSION`): the four checks are **PASS conditions** under one
#: stated ``passed`` convention, not questions - a live reviewer answered the v1 questions
#: literally and recorded the scripted critic's polarity inverted (module docstring) - and the text
#: names the request's ``available_inputs`` block as the closed set
#: ``dependent_on_unavailable_inputs`` judges against, with the declared-not-declared rule stated.
#: The [G p.28] citation, the RECORDED EVIDENCE sentences and the JSON shape are byte-for-byte the
#: v1 text's.
CRITIC_SYSTEM_PROMPT: Final = (
    "You are the hypothesis critic of a preregistered quantitative research protocol ([G p.28]). "
    "You review ONE proposal and answer the four frozen checks, in order. `passed` is true "
    "exactly when the check's PASS condition holds:\n"
    "  mechanism_coherence - PASS when a coherent mechanism is stated and a prediction is given "
    "for a declared family.\n"
    "  already_represented - PASS when the family is NOT already represented in the declared "
    "selection history (this check exists to stop duplicates; a new family passes).\n"
    "  dependent_on_unavailable_inputs - PASS when the proposal names no data field or window "
    "outside the declared available set (the DSL's frozen operator set is not part of this "
    "check).\n"
    "  falsifiability - PASS when the card states what would refute the hypothesis.\n"
    "You see the proposal, the campaign's declared selection history and the request's declared "
    "available-input vocabulary only. No performance number exists in your input, and a reviewer "
    "must not invent one. The request's `available_inputs` block declares the closed set this "
    "campaign can read - the readable fields and the frozen window grid. The DSL's operator set "
    "(`lag`, `trailing_mean`, `trailing_sd`, `delta`/`momentum`, `rank`, `zscore`, `sign`, `clip`, "
    "the arithmetic and comparison operators, `AND`/`OR`/`NOT`) is fixed by the protocol and is "
    "not part of `available_inputs`: a source that uses those operators does not fail "
    "`dependent_on_unavailable_inputs`; only a data field or window outside the declared set does. "
    "A vocabulary the request does not declare is not declared: never invent one.\n"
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

    ``readable_fields`` and ``window_grid_days`` are the **declared available-input vocabulary**
    (critique request schema v2): the fields a proposal's source may read and the frozen window
    grid - ``ProposalLimits.readable_fields`` / ``ProposalLimits.window_grid_days`` at the two
    production call sites (``aiquant.phase1.campaign`` and the dry run's
    ``aiquant.search.proposer.cli``). They are optional because a bare critic (the conformance
    tests, a hand-built review) may be constructed without them, and the empty tuple means **not
    declared**: the rendered prompt says so in words and never substitutes an invented - or empty -
    set (module docstring; ``missing is never zero``).
    """

    provider: Provider
    checks: tuple[str, ...] = CRITIC_CHECKS_DECLARED
    represented_families: frozenset[str] = frozenset()
    accepted_variants: frozenset[str] = frozenset()
    #: The declared readable-field vocabulary (empty = not declared; :meth:`__post_init__` refuses
    #: a malformed non-empty one exactly as ``ProposalLimits`` refuses its own).
    readable_fields: tuple[str, ...] = ()
    #: The declared frozen window grid in days (empty = not declared).
    window_grid_days: tuple[int, ...] = ()
    ledger: CriticLedger = field(default_factory=CriticLedger)
    version: str = LLM_CRITIC_VERSION
    seed: int = 0
    #: The critic's declared response ceiling. **16384 since the 2026-10-17 model change**: the
    #: wire cap (``max_completion_tokens``) includes gpt-6.1-sol's reasoning tokens, so the older
    #: 2048 could be consumed before the verdicts; the cap is priced, not predicted.
    max_output_tokens: int = 16384

    def __post_init__(self) -> None:
        """Validate a declared vocabulary the same way :class:`ProposalLimits` validates its own.

        A non-empty vocabulary is canonical or it is refused: a blank or duplicate field name, a
        name the frozen DSL grammar does not declare, a grid entry that is not a positive whole
        day count and a grid that is not strictly ascending are all ``SPEC_MISMATCH`` (the code
        ``ProposalLimits`` uses, so a caller sees one name for one mistake). The **empty** tuple
        is the one legitimate exception: it is the declared "not declared" state, rendered as such
        by :meth:`_available_inputs_note`, never as an empty set to judge against.
        """
        if self.readable_fields:
            if any(not name.strip() for name in self.readable_fields):
                raise ProposerError(
                    "the critic's readable-field vocabulary carries a blank name: "
                    f"{self.readable_fields!r}",
                    ProposerRefusal.SPEC_MISMATCH,
                )
            if len(set(self.readable_fields)) != len(self.readable_fields):
                raise ProposerError(
                    f"the critic's readable-field vocabulary {self.readable_fields!r} names a "
                    "field twice",
                    ProposerRefusal.SPEC_MISMATCH,
                )
            undeclared = sorted(name for name in self.readable_fields if field_spec(name) is None)
            if undeclared:
                raise ProposerError(
                    f"the critic's readable fields {undeclared} are not declared by the frozen "
                    "DSL grammar; publishing them would tell the reviewer a name the parser "
                    "refuses is available",
                    ProposerRefusal.SPEC_MISMATCH,
                )
        if self.window_grid_days:
            if any(
                isinstance(day, bool) or not isinstance(day, int) or day < 1
                for day in self.window_grid_days
            ):
                raise ProposerError(
                    "the critic's window grid must be positive whole day counts, got "
                    f"{self.window_grid_days!r}",
                    ProposerRefusal.SPEC_MISMATCH,
                )
            if list(self.window_grid_days) != sorted(set(self.window_grid_days)):
                raise ProposerError(
                    f"the critic's window grid {self.window_grid_days!r} is not strictly "
                    "ascending: the published grid is a canonical block, never a reordered copy",
                    ProposerRefusal.SPEC_MISMATCH,
                )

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
        """The user message of one review: the proposal, the declared selection history and the
        declared available-input vocabularies.

        Nothing else is reachable from here - the proposal and the two declared sets (exactly the
        fields the scripted critic reads), plus the two declared vocabularies in the request
        block's ``available_inputs`` section (schema v2). A vocabulary that was not declared is
        rendered ``null`` and :meth:`_available_inputs_note` says so in words: an undeclared set is
        never rendered as an empty one to judge against (``missing is never zero``).
        """
        request: dict[str, object] = {
            "schema_version": CRITIQUE_SCHEMA_VERSION,
            "checks": list(self.checks),
            "available_inputs": {
                "readable_fields": list(self.readable_fields) if self.readable_fields else None,
                "window_grid_days": list(self.window_grid_days) if self.window_grid_days else None,
            },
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
            f"{self._available_inputs_note()}\n"
            f"{REQUEST_OPEN}\n{canonical_json(request)}\n{REQUEST_CLOSE}\n"
        )

    def _available_inputs_note(self) -> str:
        """The one sentence stating which vocabularies this review declares, or that none is.

        The closed-set rule itself is fixed policy (:data:`CRITIC_SYSTEM_PROMPT`); this sentence is
        the per-review status it refers to, so the rendered prompt *says* what is declared instead
        of leaving a ``null`` to be interpreted. An undeclared vocabulary is stated as "not
        declared" - never as an empty list (which would read as "nothing is available" and turn
        every name into a violation) and never as a guessed one.
        """
        missing: list[str] = []
        if not self.readable_fields:
            missing.append("the readable-field vocabulary")
        if not self.window_grid_days:
            missing.append("the window grid")
        if not missing:
            return (
                "The request declares its available-input vocabulary: the readable fields and the "
                "frozen window grid are closed sets."
            )
        if len(missing) == 2:
            return (
                "The available-input vocabulary is not declared: the request declares no readable "
                "fields and no window grid, and a reviewer must never invent one."
            )
        declared = (
            "the window grid"
            if missing[0].endswith("vocabulary")
            else "the readable-field vocabulary"
        )
        return (
            f"{missing[0].capitalize()} is not declared in this request (only {declared} is "
            "declared), and a reviewer must never invent one."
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
