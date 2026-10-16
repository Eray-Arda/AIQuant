"""§16.7: the parameter step is an exact-literal perturbation, and every slot publishes its reason.

Design: ``specs/p2_design.md`` §16.7 (the controller's ruling on this package; it completes the
declaration twin of §16.2 and leaves the C6-R17 identity question where D155 §(2) left it). The
finding, reproduced on the fixture planted world: ``screen._with_parameter`` declared a parameter
step by **appending** ``# parameter <name> = <value>`` to the owner's canonical text, and the frozen
grammar has no production for a comment line — ``parse_unit`` reads it as a block line with the
empty key and refuses the whole unit (``unknown block key ''``). Every parameter step was therefore
recorded with ``canonical_hash = ""`` and **no reason**: a declared slot with no evaluation and no
published explanation, excluded from the study's median while ``neighborhood_variant_slots`` counted
it. PD52's grid is part of the frozen decision function (PD57: identically constructed everywhere),
so a parameterized candidate's study silently ran without its parameter steps.

The tests below pin the ruling with the campaign's own objects (a declared proposer stub, the real
pipeline, no patch):

* the parameterized study's two parameter steps **compile and walk**, and the study's median is
  computed over the means the campaign's own trials publish (theirs included);
* a stepped value that really changes the book is walked as its own evaluation, and the world's own
  answer comes back (a mask on the boundary admits four names and forms no book);
* the stepped literal is the declared value ± the step **exactly** — an integer case and a decimal
  case, each checked against the compiler's own canonical rendering of the hand-written literal
  (the same program, byte for byte);
* a value with no exact literal is a **slot-level refusal with a published code**, and the study
  still runs with its remaining slots (a study-level refusal code stays the §16.2 declaration
  conflict); the campaign path refuses such a value even earlier, at the walk;
* the study's slot accounting **reconciles**: declared slots = distinct evaluations + within-study
  duplicates + refusals with a reason, in the parameterized, the deduplicated and the refused shape;
* a study refused **before it ran** (§16.2) still reports every declared slot, and a candidate that
  declares **no parameter** is exactly today's study (no new keys, the same texts, the same
  readings). The certified digests re-verify: ``test_c6_rounds.py``'s two pins run beside this file.

The constructions are declared campaign inputs built from the C3 compiler's own canonical text, so
they exercise the production path exactly: no fixture is edited and no test input is special-cased
inside the pipeline.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any, cast

import pytest
from support import frozen_fixture_spec, limits_for

from aiquant.campaigns.budget import InMemoryBudget
from aiquant.campaigns.interfaces import Proposal, Variant
from aiquant.campaigns.phases import planted_site
from aiquant.campaigns.pipeline import DECLARATION_CONFLICT
from aiquant.campaigns.proposer import hypothesis_card
from aiquant.campaigns.runner import CampaignSettings, run_campaign
from aiquant.campaigns.screen import (
    PARAMETER_STEP,
    PARAMETER_VALUE_NOT_EXACT,
    PARAMETER_VALUE_STEP,
    UNIVERSE_VARIANT,
    WINDOW_STEP,
    DeclaredSlot,
    _median,
    neighborhood_screen,
    neighborhood_slots,
    universe_variant_source,
)
from aiquant.campaigns.seeds import ManifestShape, draw_manifest
from aiquant.search.dsl import DslLimits, compile_source, load_limits
from aiquant.search.stats.spec import C4Parameters

COMMIT = "0" * 40

#: The v5 prompt's own worked shape: the mask's tunable is a liquidity **floor** on the panel's
#: scale (``mask: eligible AND quote_volume > floor``, ``declared_parameters: [["floor",
#: 1000000]]``), so this file's source is the shape the real proposer is taught to write.
SOURCE = (
    "strategy: trend_floor_v1\n"
    "score: rank(momentum(close, days={window}d))\n"
    "mask: eligible AND quote_volume > floor\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)
#: The same block with the tunable written out (a variant that declares no parameter at all - the
#: scripted families' shape, ``campaigns/proposer.py``).
FIXED_SOURCE = SOURCE.format(window=2).replace("quote_volume > floor", "quote_volume > 20000000")
#: The planted world's eligible instruments carry 25M, 24M, 23M, 22M and 21M of quote volume
#: (``nulls.worlds.planted._QUOTE_VOLUMES``), so a floor below 21M admits the whole eligible set and
#: the frozen portfolio rule still forms a book (``floor(N/5) = 1`` per leg at N = 5). That is why
#: the stepped *values* below are chosen around the world's own figures rather than by taste: below
#: 21M every step admits the same names, and exactly at 21M a step drops one and no book forms.
ADMITS_EVERYTHING = Fraction(20_000_000)
#: The floor one unit below the world's cheapest eligible name: its up-step is exactly ``21M``,
#: which excludes that name (the mask is a strict ``>``) and leaves four names - fewer than the
#: five the frozen leg rule needs.
ON_THE_BOUNDARY = Fraction(20_999_999)


class _DeclaringProposer:
    """One declared variant per entry, in declared order (the C6 runner tests' own stub shape)."""

    def __init__(self, variants: tuple[Variant, ...]) -> None:
        self._variants = variants
        self.policy_version = "parameter-step-test-proposer-v1"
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


def _variant(
    *,
    name: str,
    window: int,
    floor: Fraction,
    windows: tuple[int, ...] | None = None,
) -> Variant:
    """One declared variant: its window(s) and its declared parameter, never a runtime argument."""
    return Variant(
        family="trend",
        name=name,
        source=SOURCE.format(window=window),
        declared_windows_days=(window,) if windows is None else windows,
        declared_parameters=(("floor", floor),),
    )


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
        manifest_id="SEED-C6-PARAMETER-STEP-0001",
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


def _candidate(outcome: Any, attempt_id: str) -> Any:
    """One candidate's outcome, refused when the campaign carries none."""
    return next(c for c in outcome.execution.candidates if c.attempt_id == attempt_id)


def _neighborhood_of(outcome: Any, attempt_id: str) -> Any:
    """One candidate's neighborhood outcome, refused when the campaign carries none."""
    candidate = _candidate(outcome, attempt_id)
    assert candidate.neighborhood is not None, "the candidate carries no neighborhood outcome"
    return candidate.neighborhood


def _slot_hashes(declared: tuple[DeclaredSlot, ...], *, kind: str, limits: DslLimits) -> list[str]:
    """The canonical hashes of the declared slots of one kind, in declared order.

    The pipeline's own rule (a slot with no source carries a refusal reason, not a hash), so the
    construction is read exactly as the campaign read it.
    """
    hashes: list[str] = []
    for slot in declared:
        if slot.slot_kind != kind:
            continue
        assert slot.source is not None, f"a declared {kind} slot carries no source"
        hashes.append(compile_source(slot.source, limits=limits).canonical_hash)
    return hashes


def _slot_means(outcome: Any, attempt_id: str) -> dict[str, Fraction]:
    """The mean each of one candidate's own neighborhood trials produced, by canonical hash."""
    return {
        trial.canonical_hash: trial.evaluation.summary.daily_mean
        for trial in outcome.execution.neighborhood_trials
        if trial.owner_attempt_id == attempt_id and trial.evaluation is not None
    }


def _declared_parameter_steps(
    *, window: int, floor: Fraction, limits: DslLimits
) -> tuple[DeclaredSlot, ...]:
    """One variant's declared slots, from the compiler's own canonical text (the C6 pattern)."""
    owner = compile_source(SOURCE.format(window=window), limits=limits)
    return neighborhood_slots(
        source=owner.canonical_text,
        declared_windows_days=(window,),
        declared_parameters=(("floor", floor),),
        limits=limits,
    )


def _literal_text(value: Fraction) -> str:
    """The compiler's own rendering of one numeric literal (``grammar.literal_text``'s rule)."""
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def _literal_source(value: Fraction) -> str:
    """The owner's block with the literal ``value`` hand-written where the symbol stood."""
    return SOURCE.format(window=2).replace(
        "quote_volume > floor", f"quote_volume > {_literal_text(value)}"
    )


def _threshold_of(canonical_text: str) -> Fraction:
    """The exact value a compiled mask's threshold carries (the last token of the mask line)."""
    line = next(line for line in canonical_text.splitlines() if line.startswith("mask: "))
    return Fraction(line.rsplit(" ", 1)[1].rstrip(")"))


# ------------------------------------------------------- the parameterized study's own evaluations
def test_a_declared_parameter_steps_compile_walk_and_enter_the_median(tmp_path: Path) -> None:
    """§16.7: a parameter's ±1 steps are walked, and their means are the median's own.

    Pre-fix (reproduced): the study declared its slots, recorded no evaluation for either parameter
    step, and carried ``canonical_hash = ""`` with no reason — the median was computed without them.
    Now every declared slot compiles, each walk is its own distinct evaluation, and the median is
    the module's own rule (:func:`~aiquant.campaigns.screen._median`) over the means the campaign's
    own trials publish. The median the pre-fix study would have reported (the same rule over the
    non-parameter slots' means) is computed beside it: it differs, because the parameter steps' own
    means are in the multiset the median is taken over.
    """
    limits = load_limits(Path("specs/search_spec.yaml"))
    outcome = _campaign(
        tmp_path,
        (_variant(name="floor", window=1, floor=ADMITS_EVERYTHING),),
        campaign_id="PSTEP-A",
    )
    candidate = _candidate(outcome, "PSTEP-A-A0001")
    neighborhood = _neighborhood_of(outcome, "PSTEP-A-A0001")

    # both parameter steps are declared, and their canonical texts are distinct from the owner's
    declared = _declared_parameter_steps(window=1, floor=ADMITS_EVERYTHING, limits=limits)
    parameter_hashes = _slot_hashes(declared, kind=PARAMETER_STEP, limits=limits)
    assert len(parameter_hashes) == 2, "PD52 declares one below and one above step per parameter"
    assert len(set(parameter_hashes)) == 2, "the two steps are two specifications"
    assert candidate.canonical_hash not in parameter_hashes

    # both walked: each is its own distinct evaluation of the study, with a trial of its own. The
    # window group declares one step here (the grid has no member below the owner's window).
    assert neighborhood.variant_slots == 4, "1 window step + 2 parameter steps + 1 universe variant"
    assert neighborhood.evaluations_run == 4
    assert (neighborhood.deduplicated_slots, neighborhood.refused_slots) == (0, 0)
    means = _slot_means(outcome, "PSTEP-A-A0001")
    recorded = {slot.canonical_hash for slot in neighborhood.slots}
    assert set(parameter_hashes) <= recorded, "a declared parameter step is not in the study"
    assert set(parameter_hashes) <= set(means), "a declared parameter step was not walked"

    # the median is the module's rule over every walked slot's mean, the parameter steps included
    assert neighborhood.median_net_mean == _median(sorted(means.values()))
    without_parameters = [
        means[slot.canonical_hash]
        for slot in neighborhood.slots
        if slot.slot_kind != PARAMETER_STEP and slot.canonical_hash in means
    ]
    assert len(without_parameters) == 2
    assert neighborhood.median_net_mean != _median(sorted(without_parameters)), (
        "the parameter steps do not change the median: this study would be vacuous"
    )
    # and the guard that makes the assertion above structural rather than a coincidence: the window
    # step's walk is a different book from the owner's, so the two values the pre-fix median
    # averaged are not the two the fixed median averages.
    window_mean = means[
        next(slot.canonical_hash for slot in neighborhood.slots if slot.slot_kind == WINDOW_STEP)
    ]
    assert window_mean != candidate.net_mean_1x, "the window step must differ: the case is vacuous"
    assert neighborhood.passed is True
    assert neighborhood.code is None


def test_a_step_that_changes_the_book_is_walked_as_its_own_evaluation(tmp_path: Path) -> None:
    """§16.7: the step is a real evaluation — the world's own answer comes back for it.

    The construction's floor is one unit below the world's cheapest eligible name, so the **up**
    step (``ON_THE_BOUNDARY + PARAMETER_VALUE_STEP``, exactly 21,000,000) excludes that name while
    the **down** step admits exactly the owner's names. The two steps are therefore a real
    perturbation and an inert one, and the campaign's own means say so: the up step's walk admits
    four names, the frozen leg rule ``floor(N/5)`` forms no book for them, and the walk's published
    mean is ``0``; the down step's mean is the owner's own (the same admitted set, the same
    program). Pre-fix neither existed: both slots were uncompiled and unexplained.
    """
    limits = load_limits(Path("specs/search_spec.yaml"))
    outcome = _campaign(
        tmp_path,
        (_variant(name="knife", window=1, floor=ON_THE_BOUNDARY),),
        campaign_id="PSTEP-KNIFE",
    )
    candidate = _candidate(outcome, "PSTEP-KNIFE-A0001")
    neighborhood = _neighborhood_of(outcome, "PSTEP-KNIFE-A0001")
    declared = _declared_parameter_steps(window=1, floor=ON_THE_BOUNDARY, limits=limits)
    parameter_hashes = _slot_hashes(declared, kind=PARAMETER_STEP, limits=limits)
    down, up = parameter_hashes
    assert ON_THE_BOUNDARY + PARAMETER_VALUE_STEP == 21_000_000, (
        "the up-step must land exactly on the world's cheapest eligible name's volume"
    )
    means = _slot_means(outcome, "PSTEP-KNIFE-A0001")
    assert set(parameter_hashes) <= set(means), "both parameter steps have a walk of their own"
    assert means[up] == 0, "a four-name cross-section forms no book: the walk's own mean is 0"
    assert means[down] == candidate.net_mean_1x, "the down step admits the owner's own names"
    assert neighborhood.variant_slots == 4
    assert neighborhood.evaluations_run == 4
    assert neighborhood.reconciles is True
    assert neighborhood.median_net_mean == _median(sorted(means.values()))


# ------------------------------------------------------------------ the literal is the value ±1
def test_the_stepped_literal_is_the_declared_value_plus_or_minus_the_step() -> None:
    """§16.7: the step's source is the owner's text with the symbol replaced by the exact literal.

    The step's definition is the module's own :data:`~aiquant.campaigns.screen.PARAMETER_VALUE_STEP`
    (PD52's "±1 step on each declared parameter"), so every expectation below is derived from it —
    never from a number written into this test. The decisive check is the compiler's own: the step's
    canonical hash equals the hash of the same block with the literal **hand-written** where the
    symbol stood, so the step's program is that program byte for byte. Both an integer declaration
    (20,000,000) and a decimal one (0.5, the exact rational 1/2) are put through it.
    """
    limits = load_limits(Path("specs/search_spec.yaml"))
    step = PARAMETER_VALUE_STEP
    assert step == Fraction(1), "PD52's declared parameter step is one unit of the declared value"

    for declared_value in (Fraction(20_000_000), Fraction("0.5")):
        declared = _declared_parameter_steps(window=2, floor=declared_value, limits=limits)
        steps = [slot for slot in declared if slot.slot_kind == PARAMETER_STEP]
        values: list[Fraction] = []
        canonical_hashes: list[str] = []
        for slot in steps:
            assert slot.source is not None
            assert slot.refused_code is None
            compiled = compile_source(slot.source, limits=limits)
            values.append(_threshold_of(compiled.canonical_text))
            canonical_hashes.append(compiled.canonical_hash)
        assert values == [declared_value - step, declared_value + step], (
            "the steps are not the declared value minus/plus the step, in declared order"
        )
        for value, hashed in zip(values, canonical_hashes, strict=True):
            hand_written = compile_source(_literal_source(value), limits=limits)
            assert hashed == hand_written.canonical_hash, (
                f"the stepped program is not the value {value} written as a literal"
            )
            assert _threshold_of(hand_written.canonical_text) == value

    # the two cases really are two: an integer step and a fractional one
    assert _literal_text(Fraction(20_000_000) + step) == "20000001"
    assert _literal_text(Fraction("0.5") + step) == "3/2"


# ------------------------------------------------------------------------- the refusal, with a code
def test_a_value_without_an_exact_literal_is_refused_and_the_study_still_runs() -> None:
    """§16.7: no exact literal → the step carries ``parameter_value_not_exact``, never a guess.

    The refusal is **slot-level**: the study still runs with its remaining slots (a study-level
    refusal code stays the §16.2 declaration conflict, and ``median_net_mean`` is ``None`` exactly
    for that one). The construction passes a value the caller is not allowed to pass
    (``Variant.declared_parameters`` is annotated ``Fraction``), and the campaign path refuses such
    a value even earlier, at the walk itself:
    ``test_an_inexact_declared_value_dies_at_the_walk_never_at_a_step`` pins that, so this branch is
    the builder's own guarantee to its callers rather than a path a campaign can reach.
    """
    limits = load_limits(Path("specs/search_spec.yaml"))
    owner = compile_source(SOURCE.format(window=2), limits=limits)
    inexact = cast(Fraction, 0.5)
    declared = neighborhood_slots(
        source=owner.canonical_text,
        declared_windows_days=(2,),
        declared_parameters=(("floor", inexact),),
        limits=limits,
    )
    refused = [slot for slot in declared if slot.slot_kind == PARAMETER_STEP]
    assert len(refused) == 2
    for slot in refused:
        assert slot.source is None, "an unrenderable value is never turned into a source"
        assert slot.refused_code == PARAMETER_VALUE_NOT_EXACT
        assert slot.refused_detail, "a refusal carries its own explanation, never a bare code"
    built = [slot for slot in declared if slot.slot_kind != PARAMETER_STEP]
    assert [slot.slot_kind for slot in built] == [WINDOW_STEP, WINDOW_STEP, UNIVERSE_VARIANT]
    assert all(slot.refused_code is None for slot in built)

    # the study still runs with the remaining slots: the two refusals are recorded, never dropped
    window_hashes = _slot_hashes(declared, kind=WINDOW_STEP, limits=limits)
    universe_hashes = _slot_hashes(declared, kind=UNIVERSE_VARIANT, limits=limits)
    means = {
        hashed: Fraction(index + 1)
        for index, hashed in enumerate([*window_hashes, *universe_hashes])
    }
    study = neighborhood_screen(
        candidate=owner.canonical_hash,
        slots=declared,
        canonical_hashes=[*window_hashes, None, None, *universe_hashes],
        selected_net_mean=Fraction(1),
        slot_net_means=means,
        max_slots=8,
    )
    assert (study.variant_slots, study.evaluations_run) == (5, 3)
    assert (study.deduplicated_slots, study.refused_slots) == (0, 2)
    assert study.reconciles is True
    assert study.median_net_mean == _median(sorted(means.values()))
    assert [slot.refused_code for slot in study.slots if slot.canonical_hash == ""] == [
        PARAMETER_VALUE_NOT_EXACT,
        PARAMETER_VALUE_NOT_EXACT,
    ]
    assert all(slot.refused_detail for slot in study.slots if slot.canonical_hash == "")


def test_a_slot_without_a_reason_is_refused_never_silently_dropped() -> None:
    """§16.7's fail-closed guard: a ``None`` hash with no recorded reason is a caller's bug.

    The screen never records a declared slot as an unexplained gap: a caller that hands it a slot
    with no program and no reason is refused here, exactly as the pipeline's own pass always
    supplies one with the hash.
    """
    limits = load_limits(Path("specs/search_spec.yaml"))
    declared = _declared_parameter_steps(window=2, floor=ADMITS_EVERYTHING, limits=limits)
    with pytest.raises(ValueError, match="no refusal reason"):
        neighborhood_screen(
            candidate="sha256:" + "0" * 64,
            slots=declared,
            canonical_hashes=[None] * len(declared),
            selected_net_mean=Fraction(1),
            slot_net_means={},
            max_slots=8,
        )


def test_an_inexact_declared_value_dies_at_the_walk_never_at_a_step(tmp_path: Path) -> None:
    """The reachability of the exactness refusal: the campaign path refuses the value even earlier.

    ``Variant.declared_parameters`` is annotated ``Fraction``; a caller that violates it (a float)
    dies at the evaluation — R20's declaration rule refuses a non-rational value rather than
    approximating it (``eval.evaluate._declared_parameters_of``) — so no survivor ever carries one
    and no neighborhood is built for it. The builder's refusal (the test above) is therefore a
    guarantee on the builder's own contract, and no inexact value ever becomes a step.
    """
    from aiquant.phase1.campaign import pipeline_exits

    outcome = _campaign(
        tmp_path,
        (_variant(name="float_floor", window=2, floor=cast(Fraction, 20_000_000.5)),),
        campaign_id="PSTEP-FLOAT",
    )
    candidate = _candidate(outcome, "PSTEP-FLOAT-A0001")
    assert candidate.compiled is True
    assert candidate.refused_code == "EvaluationInputError"
    assert candidate.evaluation is None
    assert candidate.neighborhood is None, "no candidate that never walked has a study"
    assert dict(pipeline_exits(outcome.execution)) == {"evaluation_failed:EvaluationInputError": 1}


# ---------------------------------------------------------------- the study's slot accounting
def test_the_slot_accounting_reconciles_in_every_declared_shape(tmp_path: Path) -> None:
    """§16.7: declared slots = distinct evaluations + within-study duplicates + refusals.

    Two declared shapes here, one identity: 4 slots with one window step and two parameter steps
    (4 = 4 + 0 + 0) and 7 slots with the same window declared twice (7 = 5 + 2 + 0 — C6-R4's dedup,
    one evaluation serving both, so the repeat carries no walk of its own and no trial). The refused
    shape (5 = 3 + 0 + 2) is the test above. Every slot of a study that ran is therefore one of
    exactly three things, and ``neighborhood_variant_slots > neighborhood_evaluations`` is their own
    arithmetic.
    """
    parameterized_outcome = _campaign(
        tmp_path,
        (_variant(name="floor", window=1, floor=ADMITS_EVERYTHING),),
        campaign_id="PSTEP-RECON-A",
    )
    parameterized = _neighborhood_of(parameterized_outcome, "PSTEP-RECON-A-A0001")
    assert (parameterized.variant_slots, parameterized.evaluations_run) == (4, 4)
    assert (parameterized.deduplicated_slots, parameterized.refused_slots) == (0, 0)
    assert parameterized.reconciles is True

    twice_outcome = _campaign(
        tmp_path,
        (_variant(name="twice", window=2, floor=ADMITS_EVERYTHING, windows=(2, 2)),),
        campaign_id="PSTEP-RECON-B",
    )
    twice = _neighborhood_of(twice_outcome, "PSTEP-RECON-B-A0001")
    assert (twice.variant_slots, twice.evaluations_run) == (7, 5)
    assert (twice.deduplicated_slots, twice.refused_slots) == (2, 0)
    assert twice.reconciles is True
    first_occurrences = [slot.canonical_hash for slot in twice.slots if slot.canonical_hash != ""][
        :2
    ]
    assert [
        slot.duplicate_of for slot in twice.slots if slot.duplicate_of is not None
    ] == first_occurrences, "each repeat points at the first occurrence's own hash"
    # one walk per distinct evaluation: the pipeline does not walk the repeat a second time
    assert len(_slot_means(twice_outcome, "PSTEP-RECON-B-A0001")) == twice.evaluations_run


# --------------------------------------------------------- a study rejected before it ran (§16.2)
def test_a_refused_study_still_reports_its_slots_and_their_reasons(tmp_path: Path) -> None:
    """§16.2 unchanged: a declaration conflict refuses the study, with no median, every slot named.

    The colliding shape is the declaration twin's own: the second candidate's below-window slot is
    the first candidate's canonical text, walked under a **different** declared floor, so the reuse
    gate refuses the study before anything is authorized. The refusal is at the **study** level
    ([G p.29]'s study cannot be completed at the candidate's own declaration), so the slots carry no
    per-slot refusal (every declared step is a real program here) and the parameter steps this
    package fixed are among them, with their own hashes.
    """
    limits = load_limits(Path("specs/search_spec.yaml"))
    first = _variant(name="one_day", window=1, floor=ADMITS_EVERYTHING)
    second = _variant(name="two_day", window=2, floor=ADMITS_EVERYTHING + 1)
    outcome = _campaign(tmp_path, (first, second), campaign_id="PSTEP-CONFLICT")
    neighborhood = _neighborhood_of(outcome, "PSTEP-CONFLICT-A0002")
    assert neighborhood.code == DECLARATION_CONFLICT
    assert neighborhood.passed is False
    assert neighborhood.median_net_mean is None, "a refused study has no median"
    assert neighborhood.evaluations_run == 0, "a refused study walks nothing"
    assert neighborhood.variant_slots == 5
    assert [slot.slot_kind for slot in neighborhood.slots] == [
        WINDOW_STEP,
        WINDOW_STEP,
        PARAMETER_STEP,
        PARAMETER_STEP,
        UNIVERSE_VARIANT,
    ]
    assert all(slot.refused_code is None for slot in neighborhood.slots)
    declared = _declared_parameter_steps(window=2, floor=ADMITS_EVERYTHING + 1, limits=limits)
    assert [slot.canonical_hash for slot in neighborhood.slots] == [
        compile_source(slot.source, limits=limits).canonical_hash
        for slot in declared
        if slot.source is not None
    ], "a refused study reports the declared slots' own hashes"
    assert [
        trial
        for trial in outcome.execution.neighborhood_trials
        if trial.owner_attempt_id == "PSTEP-CONFLICT-A0002"
    ] == [], "a refused study walks nothing"


# --------------------------------------------------- no declared parameter: exactly today's study
def test_a_candidate_without_a_parameter_is_exactly_todays_study(tmp_path: Path) -> None:
    """§16.7's scope: a candidate that declares no parameter produces the pre-fix study exactly.

    The scripted families declare no parameter (``campaigns/proposer.py``:
    ``declared_parameters=()``), so no certified path reaches the parameter group at all. The
    declared texts are re-derived here with the construction the pre-fix generator used for the
    window and universe groups (a plain ``days=`` substitution and the mask-line replacement), so
    "exactly today's study" is checked against its own rule rather than asserted; and the record's
    ``neighborhood_study`` block carries exactly the key set it carried before this package.
    """
    limits = load_limits(Path("specs/search_spec.yaml"))
    owner = compile_source(FIXED_SOURCE, limits=limits)
    declared = neighborhood_slots(
        source=owner.canonical_text,
        declared_windows_days=(2,),
        declared_parameters=(),
        limits=limits,
    )
    below, above = limits.nearest_grid_members(2)
    assert below != 2, "the construction needs the below neighbour to differ"
    assert above != 2, "the construction needs the above neighbour to differ"
    assert [slot.source for slot in declared] == [
        owner.canonical_text.replace("days=2d", f"days={below}d"),
        owner.canonical_text.replace("days=2d", f"days={above}d"),
        universe_variant_source(owner.canonical_text),
    ], "the no-parameter construction is the pre-fix construction, text for text"
    assert [slot.slot_kind for slot in declared] == [WINDOW_STEP, WINDOW_STEP, UNIVERSE_VARIANT]
    assert all(slot.refused_code is None for slot in declared)

    no_parameter = Variant(
        family="trend",
        name="window_only",
        source=FIXED_SOURCE,
        declared_windows_days=(2,),
        declared_parameters=(),
    )
    outcome = _campaign(tmp_path, (no_parameter,), campaign_id="PSTEP-NONE")
    neighborhood = _neighborhood_of(outcome, "PSTEP-NONE-A0001")
    assert (neighborhood.variant_slots, neighborhood.evaluations_run) == (3, 3)
    assert neighborhood.reconciles is True
    assert [slot.slot_kind for slot in neighborhood.slots] == [
        WINDOW_STEP,
        WINDOW_STEP,
        UNIVERSE_VARIANT,
    ]
    assert [slot.canonical_hash for slot in neighborhood.slots] == [
        compile_source(slot.source, limits=limits).canonical_hash
        for slot in declared
        if slot.source is not None
    ]
    stages = {stage["name"]: stage for stage in outcome.record["stages"]}
    # the block's key set as this package found it (the stage row's own fields plus the runner's
    # null reasons): a new key here would move the certified record, and this package adds none
    assert set(stages["neighborhood_study"]) == {
        "stage",
        "name",
        "order",
        "reaching",
        "neighborhood_variant_slots",
        "neighborhood_evaluations",
        "rejected",
        "passed",
        "null_reasons",
    }
