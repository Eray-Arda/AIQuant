"""C5: the two-row family declaration, the per-campaign world draw and the pre-campaign gate.

The single-row family's exact-0 tolerance is the published detection claim
(``tests/unit/nulls/test_c5_coherence.py``); this module pins what the review of C5/C6 found
missing: the **two-row family** is enumerated too (270,950,400 arrangements, 174 passing, 168 of
them undetected *alternatives*), the per-campaign draw is an enumerated, reproducible family, and
a campaign refuses to start on a world that is not coherent, not an enumerated realization, or not
detected (``specs/c5_design.md`` section 5.3).
"""

from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction

import pytest

from aiquant.nulls import generator as gen
from aiquant.nulls.gates import (
    SHUFFLE_DETECTION_FAILED,
    WORLD_NOT_COHERENT,
    WORLD_VARIANT_NOT_ENUMERATED,
    WorldGateError,
    require_campaign_world,
    world_gate_report,
)
from aiquant.nulls.worlds.broken_link import broken_link_world
from aiquant.nulls.worlds.cross_sectional import cross_sectional_null
from aiquant.nulls.worlds.funding import funding_null_world
from aiquant.nulls.worlds.zero_edge import drawn_zero_edge_world, zero_edge_world

SEEDS = tuple(range(200_000, 200_100))


def _tape_of(tape: gen.ZeroEdgeTape, rows: Sequence[Sequence[Fraction]]) -> gen.ZeroEdgeTape:
    """The tape with the given rows (a candidate world for the gate)."""
    return gen.ZeroEdgeTape(
        instrument_symbols=tape.instrument_symbols,
        parameters=tape.parameters,
        tape=tuple(tuple(row) for row in rows),
    )


def _a_passing_two_row_alternative() -> gen.ZeroEdgeTape:
    """The first non-identity two-row arrangement of the W-ZE tape that passes all four gates.

    The search is the complement construction the family enumeration uses (G2 fixes the pair's
    day-sum vector), so it is exhaustive-per-pair and deterministic; the existence of such an
    alternative is the published two-row count (168), not an assumption.
    """
    tape = gen.zero_edge_tape()
    path = tape.parameters.declared_factor_path()
    rows = [tuple(row) for row in tape.tape]
    for i in range(4):
        for j in range(i + 1, 4):
            target = tuple(rows[i][d] + rows[j][d] for d in range(tape.days))
            for candidate in gen.distinct_arrangements(rows[i]):
                complement = tuple(target[d] - candidate[d] for d in range(tape.days))
                if sorted(complement) != sorted(rows[j]):
                    continue
                if candidate == rows[i] and complement == rows[j]:
                    continue
                matrix = [list(row) for row in rows]
                matrix[i] = list(candidate)
                matrix[j] = list(complement)
                alternative = _tape_of(tape, matrix)
                if gen.coherence_gates(alternative, path).coherent:
                    return alternative
    raise AssertionError("no passing two-row alternative found")  # pragma: no cover


# ------------------------------------------------------------------- the two-row declaration
def test_the_two_row_family_is_enumerated_and_published() -> None:
    """C5 §5.3: 6 x 6720^2 arrangements; 174 pass, 6 are the identities, 168 are alternatives.

    This is the corrected scope of the fixture's ``total_undetected_alternatives: 0``: the exact-0
    tolerance covers the single-row family, while the two-row family carries 168 undetected
    non-identity arrangements and is published as outside that tolerance (the fixture note that
    "G2's argument extends to any permutation pair" does not hold: a pair can exchange values
    between the two rows on one day and compensate on another, keeping every day sum fixed).
    """
    tape = gen.zero_edge_tape()
    path = tape.parameters.declared_factor_path()
    family = gen.enumerate_two_row_shuffles(tape, path)
    assert family.pairs_enumerated == 6
    assert family.arrangements_per_pair == 6720
    assert family.total_arrangements == 6 * 6720 * 6720 == 270_950_400
    assert family.total_passing == 174
    assert family.passing_identities == 6
    assert family.total_undetected_alternatives == 168
    assert family.total_detected == 270_950_400 - 174
    assert family.tolerance == 0
    assert family.detection_failed is True  # the family does NOT meet the exact-0 tolerance


def test_the_single_row_tolerance_and_the_two_row_scope_do_not_contradict() -> None:
    """The single-row verdict stays the published tolerance (0 of 26,880); the pair is separate."""
    tape = gen.zero_edge_tape()
    path = tape.parameters.declared_factor_path()
    single = gen.enumerate_single_row_shuffles(tape, path)
    assert single.total_arrangements == 26_880
    assert single.total_undetected_alternatives == 0
    assert single.detection_failed is False
    assert gen.enumerate_two_row_shuffles(tape, path).detection_failed is True


# --------------------------------------------------------------------- the per-campaign draw
def test_the_draw_family_is_enumerated_coherent_and_reproducible() -> None:
    """The seed selects a member of an enumerated family of coherent realizations (PD45)."""
    family = gen.coherent_day_orders()
    assert len(family) == 686  # computed, never declared a priori
    assert len(set(family)) == len(family)
    assert tuple(range(8)) in family
    assert len(family) > 100  # room for the [G p.25] 100 campaigns per design
    base = gen.zero_edge_tape()
    tapes = set()
    for order in family:
        parameters = gen.permuted_parameters(gen.zero_edge_parameters(), order, seed=1)
        tape = gen.zero_edge_tape(parameters)
        assert gen.coherence_gates(tape, parameters.declared_factor_path()).coherent
        assert gen.day_order_of(base, tape) == order  # canonical membership round-trip
        tapes.add(tape.tape)
    assert len(tapes) == len(family)  # one member per distinct realization
    first, draw = gen.draw_day_order(200_000)
    again, same = gen.draw_day_order(200_000)
    assert first == again
    assert draw == same
    # the world's own declared seed (the index row's) takes part in the draw
    assert draw.index == (20261012 + 200_000) % len(family)
    assert draw.day_order in family
    assert draw.seed == 200_000


def test_a_block_of_campaign_seeds_draws_a_hundred_distinct_worlds() -> None:
    """[G p.25]: 100 independent campaigns are 100 distinct, reproducible world realizations."""
    manifests = {}
    for seed in SEEDS:
        world = drawn_zero_edge_world(seed)
        manifests[seed] = world.manifest().sha256()
        assert world.verdict().coherent
    assert len(set(manifests.values())) == len(SEEDS) == 100
    # each manifest is reproducible from its recorded seed alone
    for seed in (SEEDS[0], SEEDS[50], SEEDS[-1]):
        assert drawn_zero_edge_world(seed).manifest().sha256() == manifests[seed]
    # the drawn parameters carry the draw record (the seed, the construction and the day order)
    block = drawn_zero_edge_world(SEEDS[0]).parameter_block()
    assert block["draw_seed"] == str(SEEDS[0])
    assert block["draw_kind"] == gen.DAY_PERMUTATION_DRAW
    assert len(block["day_order"].split(",")) == 8


# ------------------------------------------------------------------ the pre-campaign gate
def test_the_declared_campaign_worlds_pass_the_gate() -> None:
    """Every world the campaign phases can start on is coherent, enumerated and detected."""
    zero_edge = zero_edge_world()
    for world_id, world in (
        ("W-ZE", zero_edge),
        ("W-BL", broken_link_world(zero_edge)),
        ("W-XS", cross_sectional_null(zero_edge)),
        ("W-FN", funding_null_world(zero_edge)),
    ):
        report = world.campaign_gate()
        assert report.world_id == world_id
        assert report.passed, report.to_mapping()
        assert report.single_row is not None
        assert report.two_row is not None
        assert report.single_row.total_undetected_alternatives == 0
        assert report.two_row.total_undetected_alternatives == 168
        world.require_campaign_gate()  # the hard form does not raise for a declared world


def test_a_drawn_world_passes_the_gate_and_an_unenumerated_variant_is_refused() -> None:
    """The gate's membership check: a declared draw passes, a pair shuffle is refused."""
    base = gen.zero_edge_tape()
    path = base.parameters.declared_factor_path()
    for seed in SEEDS[:5]:
        assert drawn_zero_edge_world(seed).require_campaign_gate().passed
    alternative = _a_passing_two_row_alternative()
    assert gen.coherence_gates(alternative, path).coherent  # an undetected alternative
    assert gen.day_order_of(base, alternative) is None
    with pytest.raises(WorldGateError) as excinfo:
        require_campaign_world("W-ZE", alternative, path, base_tape=base)
    assert excinfo.value.code == WORLD_VARIANT_NOT_ENUMERATED
    report = world_gate_report("W-ZE", alternative, path, base_tape=base)
    assert report.coherent
    assert not report.enumerated
    assert not report.passed


def test_an_incoherent_world_is_refused_before_anything_else() -> None:
    """G1-G4 against the world's own declared path: the zero-factor witness is refused."""
    base = gen.zero_edge_tape()
    witness = gen.zero_factor_witness()
    path = base.parameters.declared_factor_path()
    with pytest.raises(WorldGateError) as excinfo:
        require_campaign_world("W-ZE", witness, path, base_tape=base)
    assert excinfo.value.code == WORLD_NOT_COHERENT
    assert "G2_factor_path" in str(excinfo.value)


def test_a_detection_failure_is_refused_with_its_own_code(monkeypatch: pytest.MonkeyPatch) -> None:
    """A world whose single-row enumeration finds an undetected alternative is refused.

    The single-row argument (G2 forces the identity) makes this branch unreachable for a
    well-formed construction, so the enumeration is stubbed with the failing verdict: the refusal
    path is what is under test, not the arithmetic (which the family tests pin).
    """
    from aiquant.nulls import gates

    base = gen.zero_edge_tape()
    path = base.parameters.declared_factor_path()
    truthful = gen.enumerate_single_row_shuffles(base, path)
    failing = gen.ShuffleEnumeration(
        rows_enumerated=truthful.rows_enumerated,
        arrangements_per_row=truthful.arrangements_per_row,
        gates_passing_per_row=truthful.gates_passing_per_row + 1,
        detected_per_row=truthful.detected_per_row - 1,
        total_arrangements=truthful.total_arrangements,
        total_detected=truthful.total_detected - 1,
        total_undetected_alternatives=1,
        tolerance=Fraction(0),
    )
    monkeypatch.setattr(gates, "enumerate_single_row_shuffles", lambda *args, **kwargs: failing)
    with pytest.raises(WorldGateError) as excinfo:
        require_campaign_world("W-ZE", base, path, base_tape=base)
    assert excinfo.value.code == SHUFFLE_DETECTION_FAILED
