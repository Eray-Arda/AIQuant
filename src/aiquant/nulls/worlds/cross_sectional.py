"""W-XS: the cross-sectional null — permutation within date and comparable groups.

Design: ``specs/c5_design.md`` section 5.5. [G p.24] prescribes "Permutation within date and
comparable liquidity/risk groups, preserving eligibility" and, on the same page, forbids shuffling
the return panel ("Independently shuffling every cell destroys cross-sectional dependence and gives
unrealistically easy statistical tests"). The world therefore keeps the W-ZE **tables
byte-identical**
— the return panel, the funding and the PB2 eligibility ledger stay coherent — and permutes the
**signal**: each decision's score vector is permuted within the eligible group, independently per
date, from an explicit seed. The distinction between the worlds is the declared
``signal_transform``,
never a silently different panel.

Ranking power is destroyed in an exact, checkable sense: over the uniform family of within-group
permutations of one date the expected aligned rank IC against the next day's return is **exactly 0**
(enumerated, not asserted), while the un-permuted world's IC is non-zero: the spurious
alignment of
the coherent tape. Eligibility is preserved as a structural identity: the ledger cells and the
eligible set of every decision are equal to W-ZE's.
"""

from __future__ import annotations

import itertools
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from aiquant.nulls.gates import WorldGateReport
from aiquant.nulls.manifest import WorldManifest, make_manifest
from aiquant.nulls.tables import TableSet
from aiquant.nulls.worlds.zero_edge import (
    ZeroEdgeWorld,
    require_world_gate_of,
    world_gate_of,
    zero_edge_world,
)

__all__ = [
    "SIGNAL_TRANSFORM",
    "CrossSectionalNull",
    "cross_sectional_null",
    "rank_ic_of",
]

#: The declared signal transform of the world (recorded in its manifest).
SIGNAL_TRANSFORM: Final = "within_date_cross_sectional_permutation"


def _ranks(values: Sequence[Fraction]) -> tuple[Fraction, ...]:
    """Ranks 1..N ascending, ties by position (the eligible group's own listing order; PD5)."""
    order = sorted(range(len(values)), key=lambda index: (values[index], index))
    ranks = [Fraction(0)] * len(values)
    for position, index in enumerate(order):
        ranks[index] = Fraction(position + 1)
    return tuple(ranks)


def rank_ic_of(signal: Sequence[Fraction], label: Sequence[Fraction]) -> Fraction:
    """The centered-rank correlation over an eligible cross-section of ``n`` names.

    The denominator is ``sum (r - mean_rank)^2`` over the cross-section (``n(n^2-1)/12``), so the
    statistic is the Spearman correlation and its mean under a uniform permutation is exactly zero.
    """
    n = len(signal)
    if n < 2:
        raise ValueError("a cross-sectional rank correlation needs at least two names")
    mean_rank = Fraction(n + 1, 2)
    rx = _ranks(signal)
    ry = _ranks(label)
    denominator = sum(((rank - mean_rank) ** 2 for rank in ry), Fraction(0))
    if denominator == 0:  # pragma: no cover - the ranks are 1..n, so this cannot happen
        raise ValueError("the rank denominator is zero")
    return sum((a - mean_rank) * (b - mean_rank) for a, b in zip(rx, ry, strict=True)) / denominator


@dataclass(frozen=True, slots=True)
class CrossSectionalNull:
    """The W-XS world: the W-ZE panel with a declared within-date signal permutation."""

    zero_edge: ZeroEdgeWorld
    seed: int = 20261012
    eligible_symbols: tuple[str, ...] = ("AAA", "BBB", "CCC")

    @property
    def world_id(self) -> str:
        """``W-XS``."""
        return "W-XS"

    def tables(self) -> TableSet:
        """The five M2 tables: the W-ZE tables, unchanged (the panel stays coherent)."""
        return self.zero_edge.tables()

    def manifest(self) -> WorldManifest:
        """The world's manifest, carrying the declared signal transform and its seed."""
        return make_manifest(
            "W-XS",
            tables_hash=self.tables().world_hash(),
            generator_parameters={
                **self.zero_edge.parameter_block(),
                "signal_transform": SIGNAL_TRANSFORM,
                "signal_transform_seed": str(self.seed),
                "eligible_group": ",".join(self.eligible_symbols),
            },
            moment_vector={row.moment: row.fitted for row in self.zero_edge.fit_report()},
            signal_transform=SIGNAL_TRANSFORM,
        )

    def campaign_gate(self) -> WorldGateReport:
        """The pre-campaign gate of this world's W-ZE realization (C5 §5.3).

        The world's tables are the W-ZE tables by construction (the permutation applies to the
        signal, not the panel), so the gate is the panel's.
        """
        return world_gate_of("W-XS", self.zero_edge)

    def require_campaign_gate(self) -> WorldGateReport:
        """The hard pre-campaign gate of this world's W-ZE realization (C5 §5.3).

        Raises:
            WorldGateError: the realization is not the declared, enumerated, detected one.
        """
        return require_world_gate_of("W-XS", self.zero_edge)

    def group_indices(self) -> tuple[int, ...]:
        """The tape indices of the eligible group (the permuted names)."""
        return tuple(
            self.zero_edge.tape.instrument_symbols.index(symbol) for symbol in self.eligible_symbols
        )

    def permutations(self) -> tuple[tuple[int, ...], ...]:
        """The uniform family of the group's permutations (3! = 6 members)."""
        return tuple(itertools.permutations(range(len(self.eligible_symbols))))

    def permutation_for(self, signal_day_index: int) -> tuple[int, ...]:
        """The declared permutation of one signal day (deterministic from the seed)."""
        # a declared, seeded Python RNG: the permutation is a deterministic fixture draw, never a
        # security primitive (S311 is about cryptography, which is not involved here)
        rng = random.Random(f"{self.seed}:{signal_day_index}")  # noqa: S311
        permutations = self.permutations()
        return permutations[rng.randrange(len(permutations))]

    def permuted_scores(
        self, signal_day_index: int, scores: Sequence[Fraction]
    ) -> tuple[Fraction, ...]:
        """The permuted score vector of one signal day (only the eligible group moves)."""
        permutation = self.permutation_for(signal_day_index)
        out = list(scores)
        indices = self.group_indices()
        for position, source in enumerate(permutation):
            out[indices[position]] = scores[indices[source]]
        return tuple(out)

    def score_vector(self, signal_day_index: int) -> tuple[Fraction, ...]:
        """The un-permuted signal: the signal day's innovation per instrument."""
        return tuple(self.zero_edge.tape.tape[i][signal_day_index] for i in range(4))

    def label_vector(self, signal_day_index: int) -> tuple[Fraction, ...]:
        """The outcome: the next day's innovation per instrument (the label after the signal)."""
        return tuple(self.zero_edge.tape.tape[i][signal_day_index + 1] for i in range(4))

    def _eligible(self, values: Sequence[Fraction]) -> tuple[Fraction, ...]:
        return tuple(values[index] for index in self.group_indices())

    def original_aligned_ic(self, signal_day_index: int) -> Fraction:
        """The un-permuted aligned IC of one signal day (the spurious dependence)."""
        return rank_ic_of(
            self._eligible(self.score_vector(signal_day_index)),
            self._eligible(self.label_vector(signal_day_index)),
        )

    def realized_aligned_ic(self, signal_day_index: int) -> Fraction:
        """The realized (seeded) permutation's aligned IC of one signal day."""
        permuted = self.permuted_scores(signal_day_index, self.score_vector(signal_day_index))
        return rank_ic_of(
            self._eligible(permuted), self._eligible(self.label_vector(signal_day_index))
        )

    def expected_aligned_ic(self, signal_day_index: int) -> Fraction:
        """The expectation over the uniform permutation family: exactly 0 by symmetry.

        Enumerated (the family has 3! members and the arithmetic is exact): under a uniform
        permutation each position's expected rank is the group's mean rank, so the centered
        statistic's expectation vanishes exactly.
        """
        label = self._eligible(self.label_vector(signal_day_index))
        scores = self.score_vector(signal_day_index)
        indices = self.group_indices()
        total = Fraction(0)
        for permutation in self.permutations():
            permuted = list(scores)
            for position, source in enumerate(permutation):
                permuted[indices[position]] = scores[indices[source]]
            total += rank_ic_of(self._eligible(tuple(permuted)), label)
        return total / len(self.permutations())

    def signal_day_indices(self) -> tuple[int, ...]:
        """The signal days of the aligned pairing: every day with a next day (the fixture's 7)."""
        return tuple(range(self.zero_edge.tape.days - 1))

    def realized_ics(self) -> Mapping[int, Fraction]:
        """The realized aligned IC per signal day under the declared permutation."""
        return {day: self.realized_aligned_ic(day) for day in self.signal_day_indices()}

    def original_ics(self) -> Mapping[int, Fraction]:
        """The un-permuted aligned IC per signal day."""
        return {day: self.original_aligned_ic(day) for day in self.signal_day_indices()}

    def preserves_eligibility(self) -> bool:
        """Whether the ledger is the W-ZE ledger, cell for cell (the structural identity)."""
        return self.tables().rows("universe_member") == self.zero_edge.tables().rows(
            "universe_member"
        )

    def permutation_is_non_trivial(self) -> bool:
        """Whether the declared permutation moves at least one signal day's cross-section."""
        return any(
            self.permutation_for(day) != tuple(range(len(self.eligible_symbols)))
            for day in self.signal_day_indices()
        )

    def validate(self) -> None:
        """Assert the world's own structures (called by the builder and by ``make nulls``)."""
        if not self.preserves_eligibility():
            raise ValueError("W-XS: the permutation must preserve the eligibility ledger exactly")
        for day in self.signal_day_indices():
            if self.expected_aligned_ic(day) != 0:
                raise ValueError(
                    f"W-XS: the expected aligned IC at signal day {day} is not exactly 0"
                )
        if not self.permutation_is_non_trivial():
            raise ValueError("W-XS: the declared permutation is the identity on every decision")
        original = self.original_ics()
        if not any(value != 0 for value in original.values()):
            raise ValueError("W-XS: the un-permuted panel must show a non-zero aligned IC")


def cross_sectional_null(
    zero_edge: ZeroEdgeWorld | None = None, *, seed: int = 20261012
) -> CrossSectionalNull:
    """Build the W-XS world on the W-ZE tape (fixture: ``base_tape: W-ZE``)."""
    world = CrossSectionalNull(
        zero_edge=zero_edge if zero_edge is not None else zero_edge_world(), seed=seed
    )
    world.validate()
    return world
