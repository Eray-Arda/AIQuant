"""Shared helpers for the P1 tests: the fixture spec, the providers and small request builders.

The **frozen fixture spec** is the C6 test support's own builder
(``tests/unit/campaigns/support.py``), loaded here by file path because ``pytest`` runs with
``--import-mode=importlib`` and a sibling directory's helper is not importable by name. Loading it
(never copying it) keeps one implementation of the fixture spec: if the C6 override list changes,
these tests follow it or refuse with the same loader.

Everything in this module is offline: the fake provider makes no call, and the stub provider is a
script the test writes. No test in this suite needs an API key, and none may set one.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from aiquant.campaigns.interfaces import (
    FeedbackPayload,
    Proposal,
    ProposerProvenance,
    ProposerRequest,
)
from aiquant.holdout.seal import ProposerContext, build_proposer_context
from aiquant.search.eval.features import PANEL_FIELDS
from aiquant.search.proposer.prompt import ProposalLimits
from aiquant.search.proposer.providers import (
    Completion,
    CompletionRequest,
    CompletionUsage,
    ModelIdentity,
)

#: The stub provider's declared default usage (a module-level singleton: no call in a default).
_DEFAULT_USAGE = CompletionUsage(prompt_tokens=10, completion_tokens=20)

REPO = Path(__file__).resolve().parents[3]

#: The fixed seed every P1 test declares (never drawn at run time).
SEED = 20261012


def _load_c6_support() -> Any:
    """``tests/unit/campaigns/support.py``, loaded by path (the fixture spec's one builder)."""
    path = REPO / "tests" / "unit" / "campaigns" / "support.py"
    spec = importlib.util.spec_from_file_location("p1_c6_support", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["p1_c6_support"] = module
    spec.loader.exec_module(module)
    return module


c6_support = _load_c6_support()

frozen_fixture_spec = c6_support.frozen_fixture_spec
frozen_spec_file = c6_support.frozen_spec_file
limits_for = c6_support.limits_for

FIXTURE_SPEC_PATH = "specs/search_spec.yaml"

#: The published readable-field vocabulary (prompt schema v2): the evaluator's own decision-panel
#: columns, which the pipeline's availability check accepts (``campaigns.pipeline.READABLE_FIELDS``
#: is the same set, pinned by ``test_p1_request_vocabularies.py``).
READABLE_FIELDS = PANEL_FIELDS

#: The fixture spec's frozen window grid: the same ``dsl_limits.window_grid_days`` leaf the C2
#: compiler reads through ``limits_for``.
WINDOW_GRID_DAYS = limits_for(frozen_fixture_spec()).window_grid_days


def proposal_limits(**overrides: object) -> ProposalLimits:
    """A declared limits object (the fixture spec's own values unless a test overrides one)."""
    values: dict[str, object] = {
        "max_hypotheses": 20,
        "max_variants_per_hypothesis": 5,
        "unique_evaluations_max": 1000,
        "readable_fields": READABLE_FIELDS,
        "window_grid_days": WINDOW_GRID_DAYS,
    }
    values.update(overrides)
    return ProposalLimits(**values)  # type: ignore[arg-type]


def limits_from_spec() -> ProposalLimits:
    """The limits read from the frozen fixture spec (the production reader)."""
    return ProposalLimits.from_spec(frozen_fixture_spec())


def discovery_summary(
    *,
    missingness: Mapping[str, object] | None = None,
    exposure: Mapping[str, object] | None = None,
    costs: Mapping[str, object] | None = None,
    scorecard: Mapping[str, object] | None = None,
    rejection_reasons: Sequence[str] = (),
) -> ProposerContext:
    """A discovery-only summary built through C1's typed redaction (the only accepted input)."""
    payload: dict[str, object] = {
        "missingness": dict(missingness or {"declared_source": "P1 test summary"}),
        "exposure": dict(exposure or {"portfolio": "top_bottom_quintile"}),
        "costs": dict(costs or {"decision_scenario": "1x"}),
        "scorecard": dict(scorecard or {"pass_rate_gates": ["feasibility_screen"]}),
        "rejection_reasons": tuple(rejection_reasons),
    }
    return build_proposer_context(payload)


def feedback_payload() -> FeedbackPayload:
    """The recorded feedback payload the campaign path builds (the P1 tests' own copy)."""
    return FeedbackPayload(
        frequency="once per campaign, after the campaign budget is exhausted",
        content=(
            "discovery-only summaries: missingness, exposure, costs, the fixed scorecard, "
            "rejection reasons",
        ),
        validation_feedback_to_proposer="forbidden",
    )


def proposal_response(*, family: str = "trend") -> str:
    """A minimal valid model response: one hypothesis, one declared variant, a complete card."""
    import json

    from aiquant.search.proposer import CARD_FIELDS

    card = {field: {"value": f"{field} is stated", "null_reason": None} for field in CARD_FIELDS}
    return json.dumps(
        {
            "hypotheses": [
                {
                    "family": family,
                    "card": card,
                    "variants": [
                        {
                            "name": f"{family}_w2",
                            "source": "rank(momentum(close, days=2d))",
                            "declared_windows_days": [2],
                            "declared_parameters": [],
                        }
                    ],
                }
            ]
        },
        sort_keys=True,
    )


def proposer_request(
    *,
    campaign_id: str = "P1-TEST-0001",
    world_id: str = "W-ZE",
    seed: int = SEED,
    limits: ProposalLimits | None = None,
    feedback: FeedbackPayload | None = ...,
) -> ProposerRequest:
    """One [G p.28] request, with the fixture spec's declared ceilings unless overridden."""
    resolved = limits if limits is not None else proposal_limits()
    resolved_feedback = feedback_payload() if feedback is ... else feedback
    return ProposerRequest(
        campaign_id=campaign_id,
        world_id=world_id,
        seed=seed,
        max_hypotheses=resolved.max_hypotheses,
        max_variants_per_hypothesis=resolved.max_variants_per_hypothesis,
        feedback=resolved_feedback,
    )


class StubProvider:
    """A provider whose answers are the test's own script (a canned text, or a raised error).

    It exists so a test can state exactly what the model "said" - a response that omits a card
    field, a verdict missing a check, a usage-less response - without a fake that would repair or
    normalise it first.
    """

    def __init__(
        self,
        responses: Sequence[str | Exception],
        *,
        usage: CompletionUsage | None = _DEFAULT_USAGE,
        provider_name: str = "stub",
        model_id: str = "stub-model-v1",
        seeds_supported: bool = True,
        seed_capability_note: str | None = None,
    ) -> None:
        self._responses = list(responses)
        self._usage = usage
        self._identity = ModelIdentity(
            provider=provider_name,
            model_id=model_id,
            seeds_supported=seeds_supported,
            seed_capability_note=seed_capability_note,
        )
        self.calls: list[CompletionRequest] = []

    @property
    def identity(self) -> ModelIdentity:
        """The declared stub identity."""
        return self._identity

    @property
    def remaining(self) -> int:
        """How many scripted answers are left (a test asserts the model was called once, or not)."""
        return len(self._responses)

    def complete(self, request: CompletionRequest) -> Completion:
        """The next scripted answer; a scripted exception is raised as it stands."""
        self.calls.append(request)
        if not self._responses:
            raise AssertionError("the stub provider was called more times than the test scripted")
        answer = self._responses.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Completion(text=answer, model_id=self._identity.model_id, usage=self._usage)


def run_fixture_campaign(
    tmp_path: Path,
    proposer: Any,
    *,
    campaign_id: str = "P1-CAMP-0001",
    seed: int = 200000,
    critic_version: str | None = None,
    critic: Any = None,
    critic_evidence: Any | None = None,
) -> Any:
    """Run one fixture-scale campaign through the C6 runner (the planted world promotes a plant).

    The declared inputs are the C6 runner test's own (``tests/unit/campaigns/test_c6_runner.py``):
    the planted W-PE world at 1x MERNE, the frozen fixture spec, the fixture seed manifest and an
    in-memory 1,000-evaluation budget. Nothing here is real crypto data and no evaluation leaves the
    fixture world. ``critic`` is the optional [G p.28] propose-stage filter (reading C6-R15); the
    default runs no filter, which is what the PD54 tests need. ``critic_evidence`` is the filter's
    own recorded verdicts for the campaign (PD54's evidence-derived ``critic_version``).
    """
    from fractions import Fraction

    from aiquant.campaigns.budget import InMemoryBudget
    from aiquant.campaigns.phases import planted_site
    from aiquant.campaigns.runner import CampaignSettings, run_campaign
    from aiquant.campaigns.seeds import CERTIFICATION, ManifestShape, draw_manifest
    from aiquant.search.stats.spec import C4Parameters

    spec = frozen_fixture_spec()
    settings = CampaignSettings.from_spec(
        spec,
        spec_path=FIXTURE_SPEC_PATH,
        code_commit="0" * 40,
        limits=limits_for(spec),
        parameters=C4Parameters.from_search_spec(spec),
        scale="fixture_scale",
    )
    site = planted_site(
        multiplier_text="1",
        merne=Fraction(1, 100),
        horizon_days=1,
        out_dir=tmp_path / campaign_id,
    )
    site.write()
    manifest = draw_manifest(
        spec,
        ManifestShape(
            designs=("planted_edge",),
            certification_campaigns_per_design=100,
            calibration_campaigns_per_design=20,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id=f"SEED-{campaign_id}",
    )
    return run_campaign(
        settings=settings,
        campaign_id=campaign_id,
        seed=seed,
        expected_block=CERTIFICATION,
        design="planted_edge",
        world=site.world(),
        manifest=site.manifest,
        world_root=site.root,
        decisions=site.decisions,
        return_days=site.return_days,
        proposer=proposer,
        budget=InMemoryBudget(ceiling=1000),
        seed_manifest=manifest,
        critic_version=critic_version,
        critic=critic,
        critic_evidence=critic_evidence,
    )


def propose_for_campaign(proposer: Any, request: ProposerRequest) -> tuple[Proposal, ...]:
    """Open the campaign's recording scope (when the proposer records) and propose.

    The same two steps ``run_campaign`` takes: a recording proposer refuses to propose outside a
    scope, so this helper keeps the tests honest about the campaign the calls belong to.
    """
    if isinstance(proposer, ProposerProvenance):
        proposer.start_campaign(request.campaign_id)
    return proposer.propose(request)


def bare_variant_proposal(
    *, attempt_id: str = "P1-TEST-0001-A0001", family: str = "trend"
) -> Proposal:
    """A proposal whose variant source is a bare expression (the scripted checks accept it).

    The scripted critic's unavailable-input check reads the variant source's *references* through
    the frozen DSL parser, so both shapes here are accepted: a bare expression names only declared
    primitives, and the campaign-shaped block (``block_variant_proposal``) declares its block keys.
    """
    from aiquant.campaigns.proposer import hypothesis_card

    return Proposal(
        attempt_id=attempt_id,
        family=family,
        variant=_variant(family=family, source="rank(momentum(close, days=2d))"),
        card=hypothesis_card(family),
    )


def block_variant_proposal(
    *, attempt_id: str = "P1-TEST-0001-A0001", family: str = "trend"
) -> Proposal:
    """A proposal with the scripted proposer's own block source (the campaign-shaped text)."""
    from aiquant.campaigns.proposer import declared_variants, hypothesis_card

    return Proposal(
        attempt_id=attempt_id,
        family=family,
        variant=declared_variants(family)[0],
        card=hypothesis_card(family),
    )


def declared_parameter_proposal(
    *, attempt_id: str = "P1-TEST-0001-A0001", family: str = "trend"
) -> Proposal:
    """A proposal whose source uses a **declared** tunable parameter (R20; [G p.27]'s ``cap``).

    The critic's unavailable-input check must treat the declared symbol as a declaration (the
    controller's ruling of 2026-10-12), and the Phase-1 mirror must do the same: its prompt carries
    ``declared_parameters`` and the fake rebuilds the proposal from the request block, so this
    proposal is what proves the two implementations agree *with a parameter in play*.
    """
    from fractions import Fraction

    from aiquant.campaigns.interfaces import Variant
    from aiquant.campaigns.proposer import hypothesis_card

    source = (
        f"strategy: {family}_v1\n"
        "score: rank(momentum(close, days=2d))\n"
        "mask: eligible AND past_funding_sum(days=7d) < cap\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n"
    )
    return Proposal(
        attempt_id=attempt_id,
        family=family,
        variant=Variant(
            family=family,
            name=f"{family}_cap",
            source=source,
            declared_windows_days=(2,),
            declared_parameters=(("cap", Fraction(1, 100)),),
        ),
        card=hypothesis_card(family),
    )


def _variant(*, family: str, source: str) -> Any:
    from aiquant.campaigns.interfaces import Variant

    return Variant(family=family, name=f"{family}_bare", source=source, declared_windows_days=(2,))
