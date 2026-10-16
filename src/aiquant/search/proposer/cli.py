"""``--dry-run``: one propose -> critique cycle on the **fixture-scale** world, offline.

Authority: [G p.32] ("Null testing needs the actual search skeleton, so implement a minimal
proposer/compiler loop before null certification, **without exposing it to real discovery
performance**") and plan P1 (``docs/plan_phase1.md``). This entry point exists so the Phase-1 roles
can be exercised end to end - prompt built, response parsed, fields recorded, cost estimated -
without a campaign, without real crypto data and without a network call:

* the world is the nulls generator's own fixture-scale zero-edge world (the same
  :func:`aiquant.campaigns.phases.principal_sites` construction the C6 tests use), built under a
  temporary directory and **never written to the repository**;
* the providers ``openai``/``deepseek`` are refused here unless ``--allow-live-call`` is given
  *and* their key is present in the environment; the live path is for the manual smoke procedure
  only (``docs/phase1_llm_proposer.md``), and it is never exercised by the test suite;
* the spec is read through the campaign-path gate (:func:`aiquant.search.spec.require_frozen`), so a
  dry run on a DRAFT spec is refused exactly like a campaign - no Phase-1 artifact is produced from
  a spec that is not frozen.

The run prints, in order: the request (the canonical envelope the proposer receives), the response
text the provider returned, the proposals with their attempt ids and cards, the critic's recorded
verdicts, the recorded fields (prompt hash, model id/version, seed, token counts) and the cost line
([G p.32]: ``model_cost_per_campaign``, published through the C6 runtime module's own row).

Exit codes follow the campaign CLI (``aiquant.campaigns.cli``): 0 ok, 2 input missing, 3 refused.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from aiquant.campaigns.interfaces import FeedbackPayload, ProposerRequest
from aiquant.campaigns.phases import CampaignSite, principal_sites
from aiquant.campaigns.record import PASS_RATE_GATES
from aiquant.campaigns.runner import declared_feedback
from aiquant.campaigns.runtime import measurement_field_rows
from aiquant.campaigns.screen import FEASIBILITY_REJECTIONS
from aiquant.holdout.seal import ProposerContext, SealedAccessError, build_proposer_context
from aiquant.search.eval import frozen_portfolio_specification
from aiquant.search.proposer.critic import LlmCritic
from aiquant.search.proposer.errors import ProposerError, ProposerRefusal
from aiquant.search.proposer.llm import CURRENCY, LlmProposer
from aiquant.search.proposer.prompt import PromptEnvelope, ProposalLimits, build_prompt
from aiquant.search.proposer.providers import (
    DEEPSEEK_ENDPOINT,
    OPENAI_ENDPOINT,
    Endpoint,
    FakeProvider,
    Provider,
    ProviderKey,
    deepseek_provider,
    openai_provider,
)
from aiquant.search.spec import (
    DEFAULT_SPEC_PATH,
    SearchSpec,
    SearchSpecError,
    canonical_json,
    load_search_spec,
    require_frozen,
)

__all__ = ["EXIT_INPUT_MISSING", "EXIT_OK", "EXIT_REFUSED", "build_parser", "main"]

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_INPUT_MISSING: Final = 2
EXIT_REFUSED: Final = 3

#: The design whose fixture-scale world a dry run uses (a principal null design; PD38).
DRY_RUN_DESIGN: Final = "zero_edge"
#: The dry run's campaign identity (never a real campaign id: a dry run is not a campaign).
DRY_RUN_CAMPAIGN_ID: Final = "P1-DRY-RUN-0001"
#: The declared dry-run seed (recorded; the fake provider is deterministic in it).
DRY_RUN_SEED: Final = 20261012

#: The providers this CLI can build, and whether each is a live vendor.
PROVIDERS: Final[tuple[str, ...]] = ("fake", "openai", "deepseek")


def build_parser() -> argparse.ArgumentParser:
    """The dry-run parser (the campaign CLI's flat shape: no subcommands, explicit flags)."""
    parser = argparse.ArgumentParser(
        prog="python -m aiquant.search.proposer.cli",
        description=(
            "One propose -> critique cycle with the Phase-1 LLM roles on the fixture-scale world. "
            "No campaign runs, no real crypto data is read and no live call is made unless "
            "--allow-live-call is given. [G p.32]: no real discovery performance is viewed here."
        ),
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="run the one-cycle dry run (required)"
    )
    parser.add_argument("--provider", default="fake", choices=PROVIDERS)
    parser.add_argument("--spec", default=str(DEFAULT_SPEC_PATH), help="the search spec path")
    parser.add_argument("--seed", type=int, default=DRY_RUN_SEED, help="the recorded proposer seed")
    parser.add_argument("--design", default=DRY_RUN_DESIGN, help="the fixture-scale null design")
    parser.add_argument(
        "--out-dir",
        default=None,
        help=(
            "where the fixture-scale world would be written; the dry run only reads the site's "
            "declared grid, so the default is a temporary directory that is never written"
        ),
    )
    parser.add_argument(
        "--allow-live-call",
        action="store_true",
        help=(
            "permit a real provider call (the manual smoke procedure); refused without it, and "
            "still limited to one propose -> critique cycle"
        ),
    )
    return parser


def fixture_scale_summary(
    site: CampaignSite, spec: SearchSpec, limits: ProposalLimits
) -> ProposerContext:
    """The discovery-only summary of the dry run, built through C1's typed redaction.

    Every value is a **declared** one - the fixture world's decision grid, the C3 frozen portfolio
    specification, the frozen cost block and the C6 record's own pass-rate gates. A dry run
    evaluates nothing, so it has no missingness, exposure or score to report; the block says so
    instead of inventing a number, and ``rejection_reasons`` is empty because no rejection has
    occurred (the vocabulary lives beside it).

    Raises:
        SealedAccessError: a value names validation/holdout information (C1 refuses it).
    """
    portfolio = frozen_portfolio_specification()
    scenarios = [str(item) for item in spec.value("costs.all_scenarios_reported")]
    payload: dict[str, object] = {
        "missingness": {
            "declared_source": (
                "the fixture-scale null world's own decision grid; a dry run reads no priced panel"
            ),
            "declared_decision_days": len(site.decisions),
        },
        "exposure": {
            "declared_source": "the C3 frozen portfolio specification (a declared value)",
            "portfolio": portfolio.portfolio,
            "leg_rule": portfolio.leg_rule,
            "gross_limit": str(portfolio.gross_limit),
        },
        "costs": {
            "declared_source": "specs/search_spec.yaml costs.*",
            "decision_scenario": str(spec.value("costs.decision_scenario")),
            "scenarios_reported": scenarios,
        },
        "scorecard": {
            "declared_source": (
                "the C6 record's gate list and the frozen budget leaves [G p.25, 28]"
            ),
            "pass_rate_gates": list(PASS_RATE_GATES),
            "feasibility_rejection_vocabulary": list(FEASIBILITY_REJECTIONS),
            "hypotheses_max": limits.max_hypotheses,
            "unique_evaluations_max": limits.unique_evaluations_max,
        },
        "rejection_reasons": (),
    }
    return build_proposer_context(payload)


def dry_run_request(
    *, site: CampaignSite, spec: SearchSpec, limits: ProposalLimits, seed: int
) -> ProposerRequest:
    """The one [G p.28] request a dry run makes (the campaign's own recorded feedback payload)."""
    recorded = declared_feedback(spec)
    raw_content = recorded["content"]
    content = tuple(str(item) for item in raw_content) if isinstance(raw_content, Sequence) else ()
    return ProposerRequest(
        campaign_id=DRY_RUN_CAMPAIGN_ID,
        world_id=site.manifest.world_id,
        seed=seed,
        max_hypotheses=limits.max_hypotheses,
        max_variants_per_hypothesis=limits.max_variants_per_hypothesis,
        feedback=FeedbackPayload(
            frequency=str(recorded["frequency"]),
            content=content,
            validation_feedback_to_proposer=str(recorded["validation_feedback_to_proposer"]),
        ),
    )


def build_provider(name: str, *, allow_live_call: bool) -> Provider:
    """The provider the dry run uses, or a typed refusal.

    ``fake`` is the in-process provider (no network, no key). A live provider needs
    ``--allow-live-call`` and its key in the environment.

    Raises:
        ProposerError: a live provider was requested without ``--allow-live-call``
            (``DRY_RUN_LIVE_PROVIDER_REFUSED``) or its key is absent (``PROVIDER_KEY_MISSING``).
    """
    if name == "fake":
        return FakeProvider()
    if not allow_live_call:
        raise ProposerError(
            f"the {name} provider needs --allow-live-call (the manual smoke procedure in "
            "docs/phase1_llm_proposer.md); a dry run makes no live call by default",
            ProposerRefusal.DRY_RUN_LIVE_PROVIDER_REFUSED,
        )
    endpoint: Endpoint = OPENAI_ENDPOINT if name == "openai" else DEEPSEEK_ENDPOINT
    key = ProviderKey.from_env(endpoint.key_env)
    return openai_provider(key=key) if name == "openai" else deepseek_provider(key=key)


def _write(out: Any, line: str) -> None:
    out.write(f"{line}\n")


def run_dry_run(args: argparse.Namespace, *, out: Any = None) -> int:
    """One propose -> critique cycle, printed in full; returns the process exit code."""
    stream = sys.stdout if out is None else out
    spec = load_search_spec(Path(args.spec))
    require_frozen(spec)
    limits = ProposalLimits.from_spec(spec)
    provider = build_provider(args.provider, allow_live_call=bool(args.allow_live_call))
    out_dir = Path(args.out_dir) if args.out_dir else Path(tempfile.mkdtemp(prefix="p1-dry-run-"))
    site = principal_sites((args.design,), out_dir=out_dir)[0]
    request = dry_run_request(site=site, spec=spec, limits=limits, seed=args.seed)
    summary = fixture_scale_summary(site, spec, limits)
    envelope = PromptEnvelope.for_request(request, limits=limits, summary=summary)
    prompt = build_prompt(envelope)

    proposer = LlmProposer(provider, limits, seed=args.seed, summary=summary)
    proposer.start_campaign(request.campaign_id)
    proposals = proposer.propose(request)
    # the same declared vocabularies the proposer's request publishes (critique request schema v2):
    # the smoke procedure of docs/phase1_llm_proposer.md section 5 runs through this path, so the
    # reviewer here must see the declared set exactly as a campaign's reviewer does
    critic = LlmCritic(
        provider,
        checks=limits.critic_checks,
        seed=args.seed,
        readable_fields=limits.readable_fields,
        window_grid_days=limits.window_grid_days,
    )
    outcomes = [critic.review(proposal) for proposal in proposals]

    _write(
        stream,
        f"dry_run: provider={provider.identity.provider} "
        f"model={provider.identity.model_id} seed={args.seed} scale=fixture_scale",
    )
    _write(
        stream,
        "[G p.32] no real discovery performance is viewed: one propose -> critique "
        "cycle on the fixture-scale world only, no campaign and no live data",
    )
    _write(stream, f"spec: {args.spec} status={spec.value('metadata.status')}")
    _write(
        stream,
        f"world: {site.manifest.world_id} design={args.design} "
        f"decisions={len(site.decisions)} out_dir={out_dir}",
    )
    _write(stream, f"request: {canonical_json(envelope.as_mapping())}")
    _write(stream, f"prompt: system_bytes={len(prompt.system)} user_bytes={len(prompt.user)}")
    _write(stream, "response (the provider's own text):")
    _write(stream, proposer.last_response or "<none>")
    _write(
        stream, f"proposals: {len(proposals)} from {len({p.family for p in proposals})} families"
    )
    for proposal in proposals:
        card = proposal.card.as_mapping()
        filled = sum(
            1
            for entry in card.values()
            if isinstance(entry, Mapping) and entry["value"] is not None
        )
        _write(
            stream,
            f"  {proposal.attempt_id} family={proposal.family} "
            f"variant={proposal.variant.name} "
            f"windows={list(proposal.variant.declared_windows_days)} "
            f"card_filled={filled}/{len(card)}",
        )
    _write(
        stream,
        "critique (recorded evidence; it never promotes or demotes - the frozen decision "
        "function alone promotes, PD54):",
    )
    for outcome in outcomes:
        failed = ",".join(outcome.failed_checks) if outcome.failed_checks else "-"
        detail = "" if outcome.accepted else f" detail={outcome.detail[:120]}"
        _write(
            stream,
            f"  {outcome.proposal_id} accepted={outcome.accepted} "
            f"code={outcome.code} failed_checks={failed}{detail}",
        )
    recording = proposer.last_recording
    _write(stream, "recorded fields:")
    _write(stream, f"  proposer: {json.dumps(_recording_row(proposer), sort_keys=True)}")
    _write(stream, f"  critic: {json.dumps(_critic_row(critic), sort_keys=True)}")
    _write(
        stream,
        "record (the C6 campaign record's live fields): "
        f"prompt_hash={None if recording is None else recording.prompt_hash} "
        f"prompt_hash_reason={proposer.prompt_hash_reason} "
        f"critic_version={critic.version}",
    )
    proposer_cost = proposer.last_recording.cost_estimate if proposer.last_recording else None
    critic_cost = critic.ledger.cost_estimate
    total = _total_cost(proposer_cost, critic_cost)
    _write(
        stream,
        f"cost line: model_cost_per_campaign={total} USD "
        f"(proposer={proposer_cost} critic={critic_cost}; declared price table)",
    )
    rows = measurement_field_rows(model_cost_per_campaign=total)
    row = next(item for item in rows if item["field"] == "model_cost_per_campaign")
    _write(
        stream,
        f"runtime row: field={row['field']} value={row['value']} reason={row['reason']} "
        f"unit={row['unit']}",
    )
    return EXIT_OK


def _critic_row(critic: LlmCritic) -> Mapping[str, object]:
    """The critic's recorded evidence as a summary (the verdict rows are printed above).

    ``reattempts`` is the reviewer's own re-ask count, exactly as the proposer row's is: the same
    bounded policy applies to both roles (docs/phase1_llm_proposer.md section 8).
    """
    ledger = critic.ledger
    return {
        "version": critic.version,
        "prompt_hash": ledger.prompt_hash,
        "call_count": len(ledger.calls),
        "model_id": ledger.calls[0].model_id if ledger.calls else None,
        "proposer_seed": ledger.calls[0].proposer_seed if ledger.calls else None,
        "model_cost_per_campaign": (
            None if ledger.cost_estimate is None else str(ledger.cost_estimate)
        ),
        "cost_reason": ledger.cost_reason,
        "currency": CURRENCY,
        "reattempts": ledger.reattempts,
    }


def _recording_row(proposer: LlmProposer) -> Mapping[str, object]:
    """The proposer's recorded provenance (the live ``prompt_hash`` the campaign record carries).

    ``policy_version`` and ``reattempts`` are the session's re-ask evidence: which policy billed
    the cycle and how many extra calls it needed (docs/phase1_llm_proposer.md section 8).
    """
    recording = proposer.last_recording
    if recording is None:
        return {"prompt_hash": proposer.prompt_hash, "prompt_hash_reason": None}
    return {
        "policy_version": proposer.policy_version,
        "prompt_hash": recording.prompt_hash,
        "model_id": recording.model_id,
        "model_version": recording.model_version,
        "proposer_seed": recording.proposer_seed,
        "proposer_seed_reason": recording.proposer_seed_reason,
        "prompt_tokens": recording.prompt_tokens,
        "completion_tokens": recording.completion_tokens,
        "tokens_reason": recording.tokens_reason,
        "model_cost_per_campaign": (
            None if recording.cost_estimate is None else str(recording.cost_estimate)
        ),
        "cost_reason": recording.cost_reason,
        "reattempts": recording.reattempts,
    }


def _total_cost(proposer: Decimal | None, critic: Decimal | None) -> Decimal | None:
    """The campaign's model cost: both roles, or ``None`` when either is unknown."""
    if proposer is None or critic is None:
        return None
    return proposer + critic


def main(argv: Sequence[str] | None = None) -> int:
    """The ``--dry-run`` entry point (``python -m aiquant.search.proposer.cli``)."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.dry_run:
        sys.stderr.write(
            "REFUSED: pass --dry-run: this CLI performs one propose -> critique "
            "cycle and never runs a campaign\n"
        )
        return EXIT_REFUSED
    try:
        return run_dry_run(args)
    except (ProposerError, SearchSpecError, SealedAccessError) as exc:
        sys.stderr.write(f"REFUSED: {exc}\n")
        return EXIT_REFUSED
    except OSError as exc:
        sys.stderr.write(f"INPUT MISSING: {exc}\n")
        return EXIT_INPUT_MISSING


if __name__ == "__main__":  # pragma: no cover - the module entry point
    raise SystemExit(main())
