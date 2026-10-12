"""The world-coherence suite, the shuffle detection and the cross-sectional permutation.

The fixtures' values are reproduced in ``tests/integration/test_c5_fixtures.py``; this module tests
the *properties* the acceptance clause names: a shuffle test would fail (removing the common factor
or shuffling cells independently must be detected as a different world), the generated
cross-sectional dependence and the zero conditional mean hold within the declared tolerance, the
cross-sectional permutation preserves eligibility and destroys ranking power, and the planted-edge
family is monotone in the planted strength.
"""

from __future__ import annotations

import itertools
from fractions import Fraction

from aiquant.nulls import generator as gen
from aiquant.nulls.manifest import world_index
from aiquant.nulls.worlds.broken_link import broken_link_world
from aiquant.nulls.worlds.cross_sectional import cross_sectional_null, rank_ic_of
from aiquant.nulls.worlds.planted import (
    POWER_GRID_MULTIPLIERS,
    break_even_multiplier,
    daily_net_units_of_c,
    delta_for,
    planted_edge_world,
)
from aiquant.nulls.worlds.zero_edge import zero_edge_world


def _mutated(row: tuple[Fraction, ...], index: int, delta: Fraction) -> tuple[Fraction, ...]:
    cells = list(row)
    cells[index] += delta
    return tuple(cells)


def test_a_single_cell_mutation_is_detected_as_a_different_world() -> None:
    """One changed tape cell fails a gate: the coherence suite has teeth."""
    tape = gen.zero_edge_tape()
    verdict = gen.coherence_gates(tape, tape.parameters.declared_factor_path())
    assert verdict.coherent
    mutated = gen.ZeroEdgeTape(
        instrument_symbols=tape.instrument_symbols,
        parameters=tape.parameters,
        tape=(_mutated(tape.row(0), 0, Fraction(1)), *tape.tape[1:]),
    )
    mutated_verdict = gen.coherence_gates(mutated, tape.parameters.declared_factor_path())
    assert not mutated_verdict.coherent
    assert {"G1_zero_mean", "G2_factor_path"} <= set(mutated_verdict.failed_gates())


def test_removing_the_common_factor_is_detected() -> None:
    """The zero-factor witness keeps the same channels and loses the declared factor path."""
    tape = gen.zero_edge_tape()
    witness = gen.zero_factor_witness()
    verdict = gen.coherence_gates(witness, tape.parameters.declared_factor_path())
    assert witness.row_sums() == tape.row_sums()
    assert not verdict.g2_factor_path
    assert not verdict.g4_risk_structure
    assert verdict.gates_passed == 1


def test_every_non_identity_single_row_arrangement_fails_a_gate() -> None:
    """The enumeration's own argument, checked: a row permutation changes the declared path.

    ``G2`` requires ``sum_i r_{i,d}`` to equal the declared factor path at every ``d``; permuting
    one row sends day ``d``'s sum by ``r_sigma(d) - r_d``, so only the identity can pass. The test
    walks the whole family of one row (6,720 arrangements) and asserts each alternative is
    detected, which is what makes the enumeration's count a consequence rather than a coincidence.
    """
    tape = gen.zero_edge_tape()
    path = tape.parameters.declared_factor_path()
    non_identity = 0
    for candidate in gen.distinct_arrangements(tape.row(0)):
        if candidate == tape.row(0):
            continue
        non_identity += 1
        shuffled = gen.ZeroEdgeTape(
            instrument_symbols=tape.instrument_symbols,
            parameters=tape.parameters,
            tape=(tuple(candidate), *tape.tape[1:]),
        )
        verdict = gen.coherence_gates(shuffled, path)
        assert not verdict.coherent
        assert verdict.g1_zero_mean  # a row permutation never changes its own sum
    assert non_identity == 6719


def test_the_shuffle_family_is_enumerated_exhaustively() -> None:
    """Each row's family has 8!/3! = 6720 distinct members, exactly one of which passes."""
    tape = gen.zero_edge_tape()
    for index in range(tape.instruments):
        members = list(gen.distinct_arrangements(tape.row(index)))
        assert len(members) == 6720
        assert len({tuple(member) for member in members}) == 6720
        assert tape.row(index) in members
    enumeration = gen.enumerate_single_row_shuffles(tape, tape.parameters.declared_factor_path())
    assert enumeration.total_arrangements == 4 * 6720
    assert enumeration.total_detected == 4 * 6719
    assert enumeration.total_undetected_alternatives == 0
    assert enumeration.tolerance == 0
    assert enumeration.detection_failed is False


def test_cross_sectional_null_preserves_eligibility_and_zeroes_the_expected_ic() -> None:
    """W-XS: the ledger is unchanged, the expected IC is exactly 0, the panel stays W-ZE."""
    zero_edge = zero_edge_world()
    world = cross_sectional_null(zero_edge)
    assert world.preserves_eligibility()
    assert world.tables().world_hash() == zero_edge.tables().world_hash()
    assert world.manifest().signal_transform == "within_date_cross_sectional_permutation"
    assert world.permutation_is_non_trivial()
    for day in world.signal_day_indices():
        assert world.expected_aligned_ic(day) == 0
        assert isinstance(world.expected_aligned_ic(day), Fraction)
    original = world.original_ics()
    realized = world.realized_ics()
    mean_original = sum(abs(value) for value in original.values()) / len(original)
    mean_realized = sum(abs(value) for value in realized.values()) / len(realized)
    assert mean_original > 0
    assert mean_realized < mean_original
    assert (
        rank_ic_of((Fraction(1), Fraction(2), Fraction(3)), (Fraction(3), Fraction(2), Fraction(1)))
        == -1
    )


def test_cross_sectional_permutation_is_deterministic_and_seeded() -> None:
    """The declared permutation is a pure function of the seed (two builds agree)."""
    first = cross_sectional_null(zero_edge_world())
    second = cross_sectional_null(zero_edge_world())
    assert first.realized_ics() == second.realized_ics()
    assert first.permutation_for(3) == second.permutation_for(3)
    other = cross_sectional_null(zero_edge_world(), seed=20261013)
    assert other.permutation_for(3) != first.permutation_for(3) or other.seed != first.seed


def test_broken_link_alignment_is_the_world_ze_tape() -> None:
    """W-BL reuses the W-ZE tape; the shift lies beyond the declared horizon and is invisible."""
    zero_edge = zero_edge_world()
    world = broken_link_world(zero_edge)
    assert world.tables().world_hash() == zero_edge.tables().world_hash()
    assert world.beyond_horizon() is True
    assert world.shift_days - world.dependence_horizon_days == 1
    assert world.pair_products(forward=True) == world.pair_products(forward=False)
    assert world.label_availability(5) == "after_the_decision_instant"
    assert all(value != 0 for value in world.aligned_ic_table().values())
    # the shift changes the pairing: the K = 0 and K = 2 tables are not the same dependence
    assert world.ic_sum(shift=0) != world.ic_sum(shift=2)
    assert world.ic_table(shift=2) != world.ic_table(shift=1)


def test_planted_edge_grid_is_monotone_and_its_breaks_even_are_exact() -> None:
    """The PD46 family: strictly increasing in the planted strength, exact break-evens."""
    for horizon in (1, 5):
        nets = [daily_net_units_of_c(multiplier, horizon) for multiplier in POWER_GRID_MULTIPLIERS]
        assert all(later > earlier for earlier, later in itertools.pairwise(nets))
        if horizon in (1, 5):
            even = break_even_multiplier(horizon)
            assert daily_net_units_of_c(even, horizon) == 0
    assert break_even_multiplier(1) == Fraction(1, 2)
    assert break_even_multiplier(5) == Fraction(1, 10)
    assert daily_net_units_of_c(Fraction(1), 1) == 1  # the pinned cell earns +c = M/2


def test_planted_world_refuses_a_delta_that_contradicts_the_algebra() -> None:
    """A declared plant shift must satisfy ``delta = 5 * multiplier * merne`` (never re-sized)."""
    import pytest

    with pytest.raises(ValueError, match="is not the fixture's algebra") as error:
        planted_edge_world(Fraction(1, 100), multiplier=Fraction(1), merne=Fraction(1, 100))
    assert "5 * 1 * 1/100" in str(error.value)
    world = planted_edge_world(
        delta_for(Fraction(2), Fraction(1, 50)), multiplier=Fraction(2), merne=Fraction(1, 50)
    )
    assert world.gross_plant_per_day() == Fraction(2, 10) * Fraction(5) * Fraction(2) * Fraction(
        1, 50
    )


def test_score_designations_and_world_ids() -> None:
    """The world ids of the coherence suite's subjects are the fixture's own."""
    assert zero_edge_world().world_id == "W-ZE"
    assert cross_sectional_null(zero_edge_world()).world_id == "W-XS"
    assert broken_link_world(zero_edge_world()).world_id == "W-BL"
    assert world_index("W-ZE").counts_toward_campaign_error is True
