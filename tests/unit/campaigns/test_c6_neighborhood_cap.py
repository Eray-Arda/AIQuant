"""PD52's slot cap is enforced at admission: an over-cap candidate refuses alone, not the campaign.

Design: ``specs/p2_design.md`` section 24. The measured defect (P1-REAL-0035, 2026-10-18): a
candidate whose declared windows and parameters construct **9** PD52 slots ran the whole campaign —
its evaluation, the cost screen and every other survivor's neighborhood batches — and only then,
inside the survivor loop, raised ``CAMPAIGN_COUNT_MISMATCH`` and discarded the campaign: zero
registry rows, no record, ~75 minutes and ~$0.2 lost. [G p.29] chooses neighborhoods **before**
evaluating them, so the cap is an admission rule, not a post-hoc check.

The tests pin:

* (a) the admission refusal: the over-cap candidate is recorded as
  ``admission:neighborhood_size_exceeded`` with its exact deterministic detail, claims no
  evaluation authorization, and the campaign carries on to evaluate and study the other candidate
  and produce a record;
* (b) the 8-slot boundary is admitted and studied;
* (c) the survivor loop's late check still refuses the campaign if admission is bypassed (defence in
  depth), and the reconstruction it reads is the same ``neighborhood_slots`` construction;
* (d) the registry reconciles — one attempt row per candidate, the refused one ``proposed ->
  invalid`` with its canonical hash and no run, and the registry's counts equal the pipeline's.

Every construction is a declared campaign input built through the real compiler; no fixture is
edited and the pipeline is not special-cased for a test input.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from support import frozen_fixture_spec, limits_for

from aiquant.campaigns.budget import InMemoryBudget
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.interfaces import Proposal, Variant
from aiquant.campaigns.phases import planted_site
from aiquant.campaigns.pipeline import (
    NEIGHBORHOOD_SIZE_EXCEEDED,
    _declared_neighborhood_slots,
)
from aiquant.campaigns.proposer import hypothesis_card
from aiquant.campaigns.runner import CampaignSettings, run_campaign
from aiquant.campaigns.seeds import ManifestShape, draw_manifest
from aiquant.phase1.campaign import (
    feasibility_refusals,
    pipeline_exits,
    record_campaign_trials,
    register_campaign,
)
from aiquant.registry.sqlite_events import Registry
from aiquant.registry.trials import counts as registry_counts
from aiquant.search.dsl import compile_source
from aiquant.search.stats.spec import C4Parameters

COMMIT = "0" * 40

#: The planted world's eligible names carry 21M-25M of quote volume, so a floor of 20M and a cap of
#: 100M admit every name and the frozen leg rule still forms a book: the candidate's own walk and
#: its study's walks complete.
FLOOR = Fraction(20_000_000)
CAP = Fraction(100_000_000)

#: One block shape; the two tunables are the mask's comparisons, both read by the compiler (the
#: certified ``tunable_parameters_max`` is two), and the declared window is one day so the planted
#: world's two days of history suffice.
_BLOCK = (
    "strategy: {strategy}\n"
    "score: rank(momentum(close, days=1d))\n"
    "mask: {mask}\n"
    "portfolio: top_bottom_quintile\n"
    "gross_limit: 0.98\n"
    "decision: daily_00_UTC\n"
    "execution: next_hour_with_delay_costs\n"
)

REGULAR_SOURCE = _BLOCK.format(
    strategy="neighborhood_cap_regular_v1", mask="eligible AND quote_volume > 20000000"
)
TUNABLE_SOURCE = _BLOCK.format(
    strategy="neighborhood_cap_tunable_v1",
    mask="eligible AND quote_volume > floor AND quote_volume < cap",
)

#: 2 interior declared windows (2 -> 1/3, 3 -> 2/5) x 2 + 2 declared parameters x 2 + 1 universe
#: variant = 9 slots: one above PD52's cap of 8 (the measured P1-REAL-0035 declaration shape).
OVERSIZED = Variant(
    family="trend",
    name="nine_slots",
    source=TUNABLE_SOURCE,
    declared_windows_days=(2, 3),
    declared_parameters=(("floor", FLOOR), ("cap", CAP)),
)

#: 8 slots = the boundary: window 1 sits at the grid's lower edge (one step, above), window 2 has
#: two interior neighbours, 2 parameters x 2 + the universe variant.
BOUNDARY = Variant(
    family="trend",
    name="eight_slots",
    source=TUNABLE_SOURCE,
    declared_windows_days=(1, 2),
    declared_parameters=(("floor", FLOOR), ("cap", CAP)),
)

#: 1 window step (window 1 at the grid's edge) + the universe variant = 2 slots.
REGULAR = Variant(
    family="trend",
    name="two_slots",
    source=REGULAR_SOURCE,
    declared_windows_days=(1,),
)

#: The exact deterministic detail the admission refusal publishes: the declared windows, the
#: declared parameters (exact rationals, as Python renders them elsewhere in refusal details), the
#: constructed count and the cap. No timestamp and no run identity.
EXPECTED_DETAIL = (
    "the variant declares windows [2, 3] and parameters "
    "[('floor', Fraction(20000000, 1)), ('cap', Fraction(100000000, 1))], whose PD52 "
    "neighborhood constructs 9 slots, above the cap 8"
)


def _proposal(attempt_id: str, variant: Variant) -> Proposal:
    """One proposal for a declared variant (one attempt id per declared proposal)."""
    return Proposal(
        attempt_id=attempt_id,
        family=variant.family,
        variant=variant,
        card=hypothesis_card(variant.family),
    )


class _DeclaringProposer:
    """One declared variant per entry, in declared order (the C6 runner tests' own stub shape)."""

    policy_version = "neighborhood-cap-test-proposer-v1"
    proposer_seed: int | None = None
    proposer_seed_reason = "a_declared_test_proposer_runs_no_rng"

    def __init__(self, variants: tuple[Variant, ...]) -> None:
        self._variants = variants

    def propose(self, request: Any) -> tuple[Proposal, ...]:
        """The declared variants, one proposal each, in declared order."""
        return tuple(
            _proposal(f"{request.campaign_id}-A{index:04d}", variant)
            for index, variant in enumerate(self._variants, start=1)
        )


def _campaign(
    tmp_path: Path, variants: tuple[Variant, ...], *, campaign_id: str
) -> tuple[Any, CampaignSettings, Any]:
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
        manifest_id="SEED-C6-NEIGHBORHOOD-CAP-0001",
    )
    outcome = run_campaign(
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
    return outcome, settings, site


def _candidate(execution: Any, attempt_id: str) -> Any:
    """One candidate's outcome, refused when the campaign carries none."""
    return next(
        candidate for candidate in execution.candidates if candidate.attempt_id == attempt_id
    )


# ------------------------------------------------ (a) the refusal and the campaign carrying on
def test_an_over_cap_candidate_is_refused_at_admission_and_the_campaign_continues(
    tmp_path: Path,
) -> None:
    """P1-REAL-0035: a 9-slot declaration refuses THAT candidate before any evaluation.

    Pre-fix the campaign evaluated every candidate, ran the neighborhood batches of the others and
    raised ``CAMPAIGN_COUNT_MISMATCH`` inside the survivor loop, discarding everything. Now the
    over-cap candidate is a pre-evaluation refusal with its canonical hash (``proposed -> invalid``,
    no ``running`` transition, no authorization) and the campaign finishes for the rest.
    """
    outcome, _settings, _site = _campaign(tmp_path, (OVERSIZED, REGULAR), campaign_id="NCAP-A")
    execution = outcome.execution
    oversized = _candidate(execution, "NCAP-A-A0001")
    regular = _candidate(execution, "NCAP-A-A0002")

    # the refusal: typed, compiled, with its canonical hash and the exact deterministic detail
    assert oversized.compiled is True
    assert oversized.canonical_hash is not None
    assert oversized.evaluation is None
    assert oversized.refused_code == NEIGHBORHOOD_SIZE_EXCEEDED
    assert oversized.feasibility is not None
    assert oversized.feasibility.passed is False
    assert oversized.feasibility.code == NEIGHBORHOOD_SIZE_EXCEEDED
    assert oversized.feasibility.detail == EXPECTED_DETAIL
    # no evaluation authorization was consumed: the hash never entered the ledger's ran set
    assert oversized.canonical_hash not in execution.evaluated_hashes

    # the campaign carried on: the other candidate evaluated and completed its neighborhood study
    assert regular.evaluation is not None
    assert regular.neighborhood is not None
    assert regular.neighborhood.variant_slots == 2
    assert regular.canonical_hash in execution.evaluated_hashes

    # every proposal exits exactly once, the refused one classified at the admission stage
    exits = pipeline_exits(execution)
    assert exits["admission:neighborhood_size_exceeded"] == 1
    assert sum(exits.values()) == execution.counts.proposals == 2
    assert execution.counts.attempts_logged == 2
    assert execution.counts.unique_evaluations_used == len(set(execution.evaluated_hashes))

    # a record was produced (the whole-campaign refusal the defect raised is gone)
    assert outcome.record["campaign_id"] == "NCAP-A"
    assert outcome.record["budget"]["hypothesis_proposals"] == 2

    # the record's pre-evaluation evidence list carries the declaration and the arithmetic
    evidence = {row["attempt_id"]: row for row in feasibility_refusals(execution)}
    assert evidence["NCAP-A-A0001"]["code"] == NEIGHBORHOOD_SIZE_EXCEEDED
    assert evidence["NCAP-A-A0001"]["detail"] == EXPECTED_DETAIL


# ---------------------------------------------------------------- (b) the 8-slot boundary
def test_the_eight_slot_boundary_is_admitted_and_studied(tmp_path: Path) -> None:
    """Exactly PD52's cap (8) is admitted: the check refuses ``> max_slots``, never ``>=``."""
    outcome, _settings, _site = _campaign(tmp_path, (BOUNDARY,), campaign_id="NCAP-B")
    execution = outcome.execution
    candidate = _candidate(execution, "NCAP-B-A0001")

    assert candidate.refused_code is None
    assert candidate.evaluation is not None
    assert candidate.feasibility is not None
    assert candidate.feasibility.passed is True
    assert candidate.neighborhood is not None
    assert candidate.neighborhood.variant_slots == 8
    assert "admission:neighborhood_size_exceeded" not in pipeline_exits(execution)

    # the construction the admission check counted is the study's own declared count
    limits = limits_for(frozen_fixture_spec())
    program = compile_source(BOUNDARY.source, limits=limits)
    declared_slots = _declared_neighborhood_slots(
        program, _proposal("NCAP-B-A0001", BOUNDARY), limits=limits
    )
    assert len(declared_slots) == 8


# ------------------------------------------------- (c) the late check's defence-in-depth backstop
def test_the_late_backstop_still_refuses_a_campaign_when_admission_is_bypassed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If an over-cap candidate ever slips past admission, the survivor loop still refuses.

    The admission guard is bypassed here (the same technique the crash-path tests use for
    ``_evaluate``); everything else is the production pipeline. The survivor loop's reconstruction
    of the declared slots must still see 9 and raise ``CAMPAIGN_COUNT_MISMATCH`` — never run a
    study above PD52's cap nor silently drop the over-cap declaration.
    """
    from aiquant.campaigns import pipeline as pipeline_module

    # the reconstruction the survivor loop reads: the same `neighborhood_slots` construction
    limits = limits_for(frozen_fixture_spec())
    program = compile_source(OVERSIZED.source, limits=limits)
    slots = _declared_neighborhood_slots(
        program, _proposal("NCAP-C-A0001", OVERSIZED), limits=limits
    )
    assert len(slots) == 9

    monkeypatch.setattr(pipeline_module, "_admission_refusal", lambda *_args, **_kwargs: None)
    with pytest.raises(CampaignError) as excinfo:
        _campaign(tmp_path, (OVERSIZED,), campaign_id="NCAP-C")
    assert excinfo.value.code is CampaignRefusal.CAMPAIGN_COUNT_MISMATCH
    assert str(excinfo.value) == (
        "CAMPAIGN_COUNT_MISMATCH: the neighborhood declares 9 slots, above PD52's cap 8"
    )


# ------------------------------------------------------ (d) the registry reconciliation
def test_the_registry_reconciles_and_the_refused_candidate_never_ran(tmp_path: Path) -> None:
    """Attempt rows = candidates + the slots that ran; the refused candidate claims no run."""
    outcome, settings, site = _campaign(tmp_path, (OVERSIZED, REGULAR), campaign_id="NCAP-D")
    execution = outcome.execution
    oversized = _candidate(execution, "NCAP-D-A0001")
    registry = Registry(tmp_path / "registry.sqlite3")
    try:
        register_campaign(registry, campaign_id="NCAP-D", code_commit=COMMIT)
        recording = record_campaign_trials(
            registry=registry,
            execution=execution,
            context=site.world().context,
            settings=settings,
            arrays_root=tmp_path / "arrays",
            calendar_version="fixture-scale",
        )
        rows = [
            dict(row)
            for row in registry._conn.execute(
                "SELECT attempt_id, outcome, canonical_hash, return_vector FROM trial_attempt "
                "WHERE campaign_id = ? ORDER BY attempt_id",
                ("NCAP-D",),
            )
        ]
        candidate_ids = {candidate.attempt_id for candidate in execution.candidates}
        candidate_rows = [row for row in rows if row["attempt_id"] in candidate_ids]
        # every admitted proposal has exactly one attempt row, and every slot that ran has its own
        assert len(candidate_rows) == execution.counts.proposals == 2
        assert len(rows) == len(execution.candidates) + len(execution.neighborhood_trials)
        assert recording.attempt_rows == len(rows)

        refused_row = next(row for row in rows if row["attempt_id"] == "NCAP-D-A0001")
        assert refused_row["outcome"] == "invalid"
        assert refused_row["canonical_hash"] == (oversized.canonical_hash.removeprefix("sha256:"))
        assert refused_row["return_vector"] == 0
        states = tuple(
            str(row[0])
            for row in registry._conn.execute(
                "SELECT to_state FROM event WHERE entity_type = 'attempt' AND entity_id = ? "
                "ORDER BY event_id",
                ("NCAP-D-A0001",),
            )
        )
        # the pre-evaluation mapping: proposed -> invalid, never a `running` transition
        assert states == ("proposed", "invalid")

        counts = registry_counts(registry, "NCAP-D")
        assert counts.attempts == len(rows)
        assert counts.unique_evaluated_specifications == (execution.counts.unique_evaluations_used)
        assert counts.evaluation_runs == len(execution.evaluated_hashes)
        assert oversized.evaluation is None
        assert oversized.canonical_hash not in execution.evaluated_hashes
    finally:
        registry.close()
