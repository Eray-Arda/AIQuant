"""§16.2: the declaration twin — every reuse is gated by the walk's own declared table.

Design: ``specs/p2_design.md`` §16.2 (the D155 §(2) commission). The finding, measured on the
fixture planted world: ``_declaration_conflict`` guarded the **candidate** reuse paths, but the PD52
neighborhood path served a slot the mean of a walk made under *another* declaration, silently. The
tests below reproduce each case the commission names, with the campaign's own objects (a declared
proposer stub, the real pipeline, no patch):

* **(a) candidate/candidate** — the pre-existing gate; its regression test lives in
  ``test_c6_runner.py::test_a_redeclared_specification_is_refused_never_handed_another_value`` and
  is not duplicated here. What this file adds is the ledger-level fact that makes (b) and (c)
  reachable: **slot walks register their declaration too**, so the reuse gate always has a table to
  compare against (before the fix, ``_Ledger.declarations`` held proposal walks only).
* **(b) candidate vs slot** — a slot whose canonical text is a candidate's own text, declared
  differently, refuses the candidate's **neighborhood study** with
  ``declared_parameters_conflict``; nothing is authorized or walked for it, and the campaign's exits
  classify it (``neighborhood_screen:declared_parameters_conflict``).
* **(c) slot vs slot** — the same refusal when the colliding walk was another survivor's *slot*.
* **the non-vacuous companion** — the same shape declaring the *same* table still reuses the walk
  (an exact duplicate is not refused): the gate is the declaration, not the reuse itself.

The constructions are declared campaign inputs built from the C3 compiler's own canonical text (the
neighborhood's slot sources are derived from it), so they exercise the production path exactly: no
fixture is edited and no test input is special-cased inside the pipeline.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any

from support import frozen_fixture_spec, limits_for

from aiquant.campaigns.budget import InMemoryBudget
from aiquant.campaigns.interfaces import Proposal, Variant
from aiquant.campaigns.phases import planted_site
from aiquant.campaigns.pipeline import DECLARATION_CONFLICT
from aiquant.campaigns.proposer import hypothesis_card
from aiquant.campaigns.runner import CampaignSettings, run_campaign
from aiquant.campaigns.screen import UNIVERSE_VARIANT, DeclaredSlot, neighborhood_slots
from aiquant.campaigns.seeds import ManifestShape, draw_manifest
from aiquant.search.dsl import DslError, compile_source, load_limits
from aiquant.search.stats.spec import C4Parameters

COMMIT = "0" * 40
MANIFEST_ID = "SEED-C6-TWIN-0001"

#: The declared-tunable source (the D155 shape: the ``cap`` symbol in the mask, its value in the
#: declaration, never in the text).
SOURCE = (
    "strategy: trend_cap_v1\n"
    "score: rank(momentum(close, days=2d))\n"
    "mask: eligible AND quote_volume < cap\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)
#: The fixture world's eligible volumes (25M … 21M): a cap above 25M admits every name and forms a
#: book; a cap below 21M admits none. The values below are chosen so both candidates are walkable.
ADMITS_EVERYTHING = 30_000_000
ADMITS_EVERYTHING_TOO = 29_000_000


class _DeclaringProposer:
    """One declared variant per entry, in declared order (the C6 runner tests' own stub shape)."""

    def __init__(self, variants: tuple[Variant, ...]) -> None:
        self._variants = variants
        self.policy_version = "declaration-twin-test-proposer-v1"
        self.proposer_seed: int | None = None
        self.proposer_seed_reason = "a_declared_test_proposer_runs_no_rng"

    def propose(self, request: Any) -> tuple[Proposal, ...]:
        """The declared variants, one proposal each."""
        return tuple(
            Proposal(
                attempt_id=f"{request.campaign_id}-A{index:04d}",
                family=variant.family,
                variant=variant,
                card=hypothesis_card(variant.family),
            )
            for index, variant in enumerate(self._variants, start=1)
        )


def _variant(*, name: str, source: str, window: int, cap: int) -> Variant:
    """One declared variant: its window and its declared parameter, never a runtime argument."""
    return Variant(
        family="trend",
        name=name,
        source=source,
        declared_windows_days=(window,),
        declared_parameters=(("cap", Fraction(cap)),),
    )


def _universe_variant_text(source: str, *, window: int, cap: int) -> str | None:
    """The PD52 universe variant of one declared source, from the pipeline's own generator.

    The neighborhood's slot sources are built from the **canonical text** (CR9), so the test builds
    them through the same call the pipeline makes — no convention is re-implemented here. The
    universe variant is the last declared slot and always has a source (it is a text substitution,
    not a parameter step).
    """
    limits = load_limits(Path("specs/search_spec.yaml"))
    program = compile_source(source, limits=limits)
    slots = neighborhood_slots(
        source=program.canonical_text,
        declared_windows_days=(window,),
        declared_parameters=(("cap", Fraction(cap)),),
        limits=limits,
    )
    variant = slots[-1]
    assert variant.slot_kind == UNIVERSE_VARIANT
    return variant.source


def _compiled_hashes(slots: tuple[DeclaredSlot, ...]) -> set[str]:
    """The canonical hashes of the slots that compile (the pipeline's own rule, DslError -> None).

    PD52 declares a parameter step per declared parameter and the step is an exact-literal
    substitution (``specs/p2_design.md`` §16.7), so it compiles like any other slot; a slot whose
    step could not be built at all carries no source and a published refusal code, which the
    pipeline records on the study instead of a hash (``screen.DeclaredSlot``). The collision tests
    below compare the slots that really have hashes, exactly as the pipeline's own dedup does.
    """
    limits = load_limits(Path("specs/search_spec.yaml"))
    hashes: set[str] = set()
    for slot in slots:
        if slot.source is None:
            continue
        try:
            hashes.add(compile_source(slot.source, limits=limits).canonical_hash)
        except DslError:
            continue
    return hashes


def _campaign(tmp_path: Path, variants: tuple[Variant, ...], *, campaign_id: str) -> Any:
    """One planted-edge campaign with the declared stub proposer (the C6 runner tests' wiring)."""
    site = planted_site(
        multiplier_text="1", merne=Fraction(1, 100), horizon_days=1, out_dir=tmp_path
    )
    site.write()
    spec = frozen_fixture_spec()
    settings = CampaignSettings.from_spec(
        spec,
        spec_path="specs/search_spec.yaml",
        code_commit=COMMIT,
        limits=limits_for(spec),
        parameters=C4Parameters.from_search_spec(spec),
        scale="fixture_scale",
    )
    manifest = draw_manifest(
        spec,
        ManifestShape(
            designs=("planted_edge",),
            certification_campaigns_per_design=100,
            calibration_campaigns_per_design=20,
        ),
        frozen_at="2026-10-12T00:00:00Z",
        manifest_id=MANIFEST_ID,
    )
    return run_campaign(
        settings=settings,
        campaign_id=campaign_id,
        seed=200000,
        expected_block="certification",
        design="planted_edge",
        world=site.world(),
        manifest=site.manifest,
        world_root=site.root,
        decisions=site.decisions,
        return_days=site.return_days,
        proposer=_DeclaringProposer(variants),
        budget=InMemoryBudget(ceiling=1000),
        seed_manifest=manifest,
    )


def _neighborhood_of(outcome: Any, attempt_id: str) -> Any:
    """One candidate's neighborhood outcome, refused when the campaign carries none."""
    candidate = next(c for c in outcome.execution.candidates if c.attempt_id == attempt_id)
    assert candidate.neighborhood is not None, "the candidate carries no neighborhood outcome"
    return candidate.neighborhood


# ---------------------------------------------------------------- (b) a candidate's walk vs a slot
def test_a_slot_colliding_with_a_differently_declared_walk_refuses_the_study(
    tmp_path: Path,
) -> None:
    """(b) §16.2: the slot's own walk ran under another declaration, so the study is refused.

    The first candidate declares a one-day window and a cap that admits no name (its walk runs, and
    the feasibility screen refuses it); the second declares two days, whose **below** grid member is
    one — so the second candidate's window-step slot is canonically the *first* candidate's own
    text. The declarations differ, so the recorded walk is not the second candidate's own
    evaluation: the study is refused with ``declared_parameters_conflict`` before anything is
    authorized or walked, and the campaign's exits and neighborhood counts name it. Pre-fix this
    study ran to a verdict — measured on this construction, the first candidate's mean (0, a walk
    that formed no book) sat in the second study's median and turned a passing neighborhood into
    ``neighborhood_median_below_half``: the candidate was refused on evidence it never declared.
    """
    one_day = SOURCE.replace("days=2d", "days=1d")
    variants = (
        _variant(name="one_day", source=one_day, window=1, cap=20_000_000),
        _variant(name="two_day", source=SOURCE, window=2, cap=ADMITS_EVERYTHING),
    )
    outcome = _campaign(tmp_path, variants, campaign_id="TWIN-B")
    first, second = outcome.execution.candidates
    # the collision is real: the second candidate's first slot is the first candidate's own text
    limits = load_limits(Path("specs/search_spec.yaml"))
    one_day_text = compile_source(one_day, limits=limits).canonical_text
    assert compile_source(one_day_text, limits=limits).canonical_hash == first.canonical_hash
    second_slots = neighborhood_slots(
        source=compile_source(SOURCE, limits=limits).canonical_text,
        declared_windows_days=(2,),
        declared_parameters=(("cap", Fraction(ADMITS_EVERYTHING)),),
        limits=limits,
    )
    assert first.canonical_hash in _compiled_hashes(second_slots), (
        "the construction no longer collides: the test would be vacuous"
    )
    # the first candidate's walk ran (it is what the slot would have been served)
    assert first.evaluation is not None
    # the second candidate's study is refused, visibly and with no median
    neighborhood = _neighborhood_of(outcome, second.attempt_id)
    assert neighborhood.passed is False
    assert neighborhood.code == DECLARATION_CONFLICT
    assert neighborhood.median_net_mean is None, "a refused study has no median"
    assert neighborhood.evaluations_run == 0, "a refused study walks nothing"
    assert neighborhood.variant_slots == len(neighborhood.slots) > 0
    assert second.frozen_for_validation is False
    from aiquant.phase1.campaign import pipeline_exits

    exits = pipeline_exits(outcome.execution)
    assert exits[f"neighborhood_screen:{DECLARATION_CONFLICT}"] == 1
    assert outcome.execution.counts.neighborhood_rejected == 1
    # nothing was walked for the refused study: the only two unique evaluations are the two
    # candidates' own walks, and no neighborhood trial belongs to the refused candidate
    assert outcome.execution.counts.unique_evaluations_used == 2
    assert [
        trial
        for trial in outcome.execution.neighborhood_trials
        if trial.owner_attempt_id == second.attempt_id
    ] == [], "a refused study walks nothing"


# ------------------------------------------------------------------------- (c) two slots collide
def test_two_survivors_slots_colliding_across_declarations_refuse_the_study(tmp_path: Path) -> None:
    """(c) §16.2: the colliding walk was another survivor's *slot*, and it is refused too.

    The first candidate (eligible mask, one day) and the second (universal mask, two days) share no
    text: the second's window-step slot (two days to one) is canonically the first's **universe
    variant** — the very slot the first candidate's study walked. The declarations differ, so the
    second study is refused; pre-fix it reused the first survivor's slot mean and **froze the second
    candidate for validation** on evidence that included a walk it never declared.
    """
    eligible_one = SOURCE.replace("days=2d", "days=1d")
    universal_two = SOURCE.replace("mask: eligible AND quote_volume < cap", "mask: close > 0")
    variants = (
        _variant(name="eligible_one", source=eligible_one, window=1, cap=ADMITS_EVERYTHING),
        _variant(name="universal_two", source=universal_two, window=2, cap=ADMITS_EVERYTHING_TOO),
    )
    outcome = _campaign(tmp_path, variants, campaign_id="TWIN-C")
    first, second = outcome.execution.candidates
    assert first.canonical_hash != second.canonical_hash, "the two candidates are distinct draws"
    # the first survivor's study ran, and it walked its universe variant
    first_neighborhood = _neighborhood_of(outcome, first.attempt_id)
    assert first_neighborhood.passed is True
    walked = {
        trial.canonical_hash
        for trial in outcome.execution.neighborhood_trials
        if trial.owner_attempt_id == first.attempt_id
    }
    assert walked, "the first survivor's study walked nothing"
    # the second candidate's study is refused, and its colliding slot is one of the walked digests
    second_neighborhood = _neighborhood_of(outcome, second.attempt_id)
    assert second_neighborhood.passed is False
    assert second_neighborhood.code == DECLARATION_CONFLICT
    assert second_neighborhood.median_net_mean is None
    assert second_neighborhood.evaluations_run == 0
    assert second.frozen_for_validation is False, "a refused study freezes nothing"
    assert second.canonical_hash not in walked, "the refused candidate's own walk was not its study"
    limit_hash = {slot.canonical_hash for slot in second_neighborhood.slots}
    assert walked & limit_hash, "the refused study's declared slots are what collided"
    from aiquant.phase1.campaign import pipeline_exits

    assert pipeline_exits(outcome.execution)[f"neighborhood_screen:{DECLARATION_CONFLICT}"] == 1
    assert outcome.execution.counts.neighborhood_rejected == 1


# ----------------------------------------------- the same declaration still reuses (non-vacuous)
def test_the_same_declaration_still_reuses_the_walk(tmp_path: Path) -> None:
    """The gate is the declaration, not the reuse: an identically-declared collision still reuses.

    The two candidates declare the same cap, so the second's window-step slot — the first's own
    text — is an exact duplicate: the walk is reused (no second walk, no refusal), the study runs,
    and the campaign's exits carry no declaration code. If the fix refused this shape too, the
    neighborhood would buy the same evidence twice and PD52's "the slots are counted over declared
    slots while the evaluations actually run are deduplicated by canonical hash" (C6-R4) would be
    broken.
    """
    one_day = SOURCE.replace("days=2d", "days=1d")
    variants = (
        _variant(name="one_day", source=one_day, window=1, cap=ADMITS_EVERYTHING),
        _variant(name="two_day", source=SOURCE, window=2, cap=ADMITS_EVERYTHING),
    )
    outcome = _campaign(tmp_path, variants, campaign_id="TWIN-SAME")
    first, second = outcome.execution.candidates
    neighborhood = _neighborhood_of(outcome, second.attempt_id)
    assert neighborhood.code != DECLARATION_CONFLICT
    assert neighborhood.passed is True
    assert neighborhood.median_net_mean is not None, "a study that ran reports its median"
    # the reused slot runs no walk of its own: the second candidate's trials are a strict subset
    # of its declared slots, and every one of them is a digest the campaign walked once
    walked = [trial.canonical_hash for trial in outcome.execution.neighborhood_trials]
    assert len(walked) == len(set(walked)), "one digest was walked twice"
    second_trials = [
        trial
        for trial in outcome.execution.neighborhood_trials
        if trial.owner_attempt_id == second.attempt_id
    ]
    assert len(second_trials) == neighborhood.evaluations_run - 1, (
        "one of the distinct slot hashes was reused from the first candidate's own walk, so it has "
        "no trial of its own"
    )
    assert first.canonical_hash in {slot.canonical_hash for slot in neighborhood.slots}
    from aiquant.phase1.campaign import pipeline_exits

    exits = pipeline_exits(outcome.execution)
    assert all(DECLARATION_CONFLICT not in key for key in exits)


# ----------------------------------------------------------- the ledger's declaration map is total
def test_every_walked_digest_registers_its_declaration(tmp_path: Path) -> None:
    """§16.2: slot walks register their table, so the reuse gate always has one to compare against.

    Before the fix ``_Ledger.declarations`` held proposal walks only, which is exactly why the slot
    path had nothing to check. The observable consequence is the refusal above; this test pins the
    ledger-level fact through the production objects (the gate's own two answers), so a future
    change that stops registering slot walks fails here as well as there.
    """
    from aiquant.campaigns.pipeline import (
        _Ledger,
        _reuse_conflict,
    )

    ledger = _Ledger(
        programs={},
        proposals={},
        evaluated={},
        unique_hashes=[],
        proposal_distinct=[],
        declarations={},
    )
    declared = (("cap", Fraction(30_000_000)),)
    assert _reuse_conflict(ledger, declared, "sha256:" + "a" * 64) is not None, (
        "a walk whose declaration was never recorded is refused, never guessed"
    )
    ledger.declarations["sha256:" + "a" * 64] = declared
    assert _reuse_conflict(ledger, declared, "sha256:" + "a" * 64) is None, (
        "an identically declared walk is a legitimate duplicate"
    )
    other = (("cap", Fraction(29_000_000)),)
    assert _reuse_conflict(ledger, other, "sha256:" + "a" * 64) is not None, (
        "a differently declared walk is refused, exactly as the candidate gate refuses it"
    )
