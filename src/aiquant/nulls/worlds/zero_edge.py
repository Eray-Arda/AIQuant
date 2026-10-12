"""W-ZE: the zero-edge world — the fixture's tape emitted as the c3 (M2) table contract.

Design: ``specs/c5_design.md`` section 5.2. Authority: ``tests/fixtures/hand/c5/01_zero_edge.yaml``
and the c3 table shapes (fixture SCHEMA section 4). The world's price path, daily bars, hourly fill
and signal-price bars, funding settlements and PB2 membership ledger are all regenerated from the
tape — one source of truth, no cell shuffled.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise
from typing import Final

from aiquant.nulls.gates import (
    WorldGateReport,
    require_campaign_world,
    world_gate_report,
)
from aiquant.nulls.generator import (
    DAY_PERMUTATION_DRAW,
    DECLARED_CONSTRUCTION_DRAW,
    CoherenceVerdict,
    MomentFitRow,
    ShuffleEnumeration,
    TapeMoments,
    WorldDraw,
    ZeroEdgeParameters,
    ZeroEdgeTape,
    coherence_gates,
    coherent_day_orders,
    day_order_of,
    draw_day_order,
    enumerate_single_row_shuffles,
    implied_simple_returns,
    mean_adjustment_identity,
    moment_fit_report,
    moments_of,
    pairwise_structure,
    price_path,
    zero_edge_parameters,
    zero_edge_tape,
)
from aiquant.nulls.manifest import WorldManifest, make_manifest
from aiquant.nulls.tables import TableSet, validate_pb2_ledger
from aiquant.nulls.worlds.common import LedgerEntry, SyntheticTape, instrument_id_of, tables_of

__all__ = [
    "DECISION_DAY_INDICES",
    "ZERO_EDGE_DAY_DATES",
    "ZERO_EDGE_HOLDOUT_DAYS",
    "ZERO_EDGE_QUOTE_VOLUMES",
    "ZERO_EDGE_SYMBOLS",
    "ZeroEdgeWorld",
    "drawn_zero_edge_world",
    "require_world_gate_of",
    "world_gate_of",
    "zero_edge_world",
]


def world_gate_of(world_id: str, zero_edge: ZeroEdgeWorld) -> WorldGateReport:
    """The pre-campaign gate report of a world that runs on a (possibly drawn) W-ZE tape.

    The declared base is the fixture's own construction (:func:`zero_edge_tape`), so the gate
    checks the realization against the enumerated family of the declared world, not against the
    realization it was drawn from.
    """
    return world_gate_report(
        world_id,
        zero_edge.tape,
        zero_edge.tape.parameters.declared_factor_path(),
        base_tape=zero_edge_tape(),
    )


def require_world_gate_of(world_id: str, zero_edge: ZeroEdgeWorld) -> WorldGateReport:
    """The hard pre-campaign gate of a world that runs on a (possibly drawn) W-ZE tape.

    Raises:
        WorldGateError: the world is not coherent, not an enumerated realization, or not detected.
    """
    return require_campaign_world(
        world_id,
        zero_edge.tape,
        zero_edge.tape.parameters.declared_factor_path(),
        base_tape=zero_edge_tape(),
    )


#: The world's nine day rows: a baseline day plus the eight innovation days (fixture calendar).
ZERO_EDGE_DAY_DATES: Final[tuple[str, ...]] = (
    "2026-06-01",
    "2026-06-02",
    "2026-06-03",
    "2026-06-04",
    "2026-06-05",
    "2026-06-06",
    "2026-06-07",
    "2026-06-08",
    "2026-06-09",
)

#: The declared decision grid: 00:00 UTC on tape days 5..8 (fixture ``calendar.decisions_ze``).
DECISION_DAY_INDICES: Final[tuple[int, ...]] = (5, 6, 7, 8)

#: The declared daily quote volumes (fixture ``ze_bars_daily.csv`` / ``ze_universe_member.csv``).
ZERO_EDGE_QUOTE_VOLUMES: Final[dict[str, Fraction]] = {
    "AAAUSDT": Fraction(21_600_000),
    "BBBUSDT": Fraction(18_000_000),
    "CCCUSDT": Fraction(14_400_000),
    "DDDUSDT": Fraction(7_200_000),
}

ZERO_EDGE_SYMBOLS: Final[tuple[str, ...]] = ("AAA", "BBB", "CCC", "DDD")

#: The world's synthetic holdout: tape days 7..8 (fixture ``holds.rows.W-ZE``).
ZERO_EDGE_HOLDOUT_DAYS: Final[tuple[str, str]] = ("2026-06-08", "2026-06-09")

_BASE_PRICE: Final = Decimal(100)


def zero_edge_ledger() -> tuple[LedgerEntry, ...]:
    """The PB2 membership ledger of the fixture (published as an input in every decision)."""
    entries: list[LedgerEntry] = []
    ranks = {"AAAUSDT": 1, "BBBUSDT": 2, "CCCUSDT": 3, "DDDUSDT": 4}
    for day_index in DECISION_DAY_INDICES:
        for symbol in ZERO_EDGE_SYMBOLS:
            instrument_id = instrument_id_of(symbol + "USDT")
            eligible = symbol != "DDD"
            entries.append(
                LedgerEntry(
                    day_index=day_index,
                    instrument_id=instrument_id,
                    eligible=eligible,
                    lagged_rank=ranks[symbol + "USDT"],
                    lagged_median_daily_quote_volume=ZERO_EDGE_QUOTE_VOLUMES[symbol + "USDT"],
                    exclusion_reasons="" if eligible else "below_median_daily_quote_volume",
                )
            )
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class ZeroEdgeWorld:
    """The W-ZE world: the tape, its declared ledger and the emitted M2 tables."""

    tape: ZeroEdgeTape
    synthetic: SyntheticTape

    @property
    def world_id(self) -> str:
        """``W-ZE``."""
        return "W-ZE"

    def tables(self) -> TableSet:
        """The five M2 tables (zero-rate funding; the fixture's ledger)."""
        return tables_of(self.synthetic, rate_of=Fraction(0))

    def manifest(self) -> WorldManifest:
        """The world's manifest ([G p.25]: generator parameters, seed, moment vector)."""
        reports = self.fit_report()
        return make_manifest(
            "W-ZE",
            tables_hash=self.tables().world_hash(),
            generator_parameters=self.parameter_block(),
            moment_vector={row.moment: row.fitted for row in reports},
        )

    def draw(self) -> WorldDraw:
        """This realization's declared draw: the family member its tape realizes (PD45).

        The undeclared default construction is named as such rather than given an invented seed.
        """
        order = day_order_of(zero_edge_tape(), self.tape)
        if order is None:
            return WorldDraw(
                seed=self.tape.parameters.seed,
                kind="undeclared_construction",
                index=0,
                family_size=0,
                day_order=tuple(range(self.tape.days)),
            )
        family = coherent_day_orders()
        if order in family:
            return WorldDraw(
                seed=self.tape.parameters.seed,
                kind=DAY_PERMUTATION_DRAW,
                index=family.index(order),
                family_size=len(family),
                day_order=order,
            )
        return WorldDraw(
            seed=self.tape.parameters.seed,
            kind=DECLARED_CONSTRUCTION_DRAW,
            index=0,
            family_size=len(family),
            day_order=order,
        )

    def parameter_block(self) -> dict[str, str]:
        """The generator parameters, canonicalised for the campaign manifest (PD45).

        The per-campaign draw is recorded here ([G p.25] "data-generator parameters ... as part of
        each campaign so repeated runs can be assessed"): the draw seed, the declared draw
        construction and the joint day order the seed selected.
        """
        params = self.tape.parameters
        draw = self.draw()
        return {
            "factor_channel_u": ",".join(str(v) for v in params.factor_channel_u),
            "channel_b": ",".join(str(v) for v in params.channel_b),
            "channel_e": ",".join(str(v) for v in params.channel_e),
            "loading_a": ",".join(str(v) for v in params.loading_a),
            "loading_c": ",".join(str(v) for v in params.loading_c),
            "lambda_loadings": ",".join(str(v) for v in params.lambda_loadings),
            "seed": str(params.seed),
            "draw_seed": str(draw.seed),
            "draw_kind": draw.kind,
            "day_order": ",".join(str(day) for day in draw.day_order),
        }

    def campaign_base_tape(self) -> ZeroEdgeTape:
        """The declared construction this realization is drawn from (the family's base)."""
        return zero_edge_tape()

    def campaign_gate(self) -> WorldGateReport:
        """The pre-campaign coherence/detection gate report of this realization (C5 §5.3)."""
        return world_gate_of("W-ZE", self)

    def require_campaign_gate(self) -> WorldGateReport:
        """The hard pre-campaign gate: refuse a world that is not the declared, enumerated one.

        Raises:
            WorldGateError: the four gates fail, the realization is outside the enumerated family,
                or a single-row alternative is undetected (``specs/c5_design.md`` section 5.3).
        """
        return require_world_gate_of("W-ZE", self)

    def price_levels(self, symbol: str) -> tuple[Decimal, ...]:
        """The exact price levels of one symbol (the fixture's 25-digit values)."""
        return price_path(self.tape, self.tape.instrument_symbols.index(symbol))

    def implied_simple_returns(self, symbol: str) -> tuple[Decimal, ...]:
        """The implied simple returns of one symbol (milli)."""
        return implied_simple_returns(self.tape, self.tape.instrument_symbols.index(symbol))

    def moments(self, symbol: str) -> TapeMoments:
        """The exact moments of one instrument's tape row."""
        return moments_of(self.tape.row_of(symbol), with_ar1=True)

    def pairwise(self) -> Mapping[tuple[int, int], tuple[Fraction, Fraction, Decimal]]:
        """The exact pairwise covariance / correlation structure of the tape."""
        return pairwise_structure(self.tape)

    def verdict(self) -> CoherenceVerdict:
        """The four coherence gates against the declared factor path."""
        return coherence_gates(self.tape, self.tape.parameters.declared_factor_path())

    def shuffle_enumeration(self) -> ShuffleEnumeration:
        """The exhaustive single-row shuffle enumeration (26,880 arrangements)."""
        return enumerate_single_row_shuffles(self.tape, self.tape.parameters.declared_factor_path())

    def fit_report(self) -> tuple[MomentFitRow, ...]:
        """PD45's moment-fit report (measured null + reasons until C0b; the fitted values here)."""
        return moment_fit_report(
            self.tape,
            instrument_symbol="AAA",
            eligible_count_path=self.eligible_count_path(),
            entry_exit_rate=self.entry_exit_rate(),
            liquidity_dispersion=self.liquidity_dispersion(),
        )

    def eligible_count_path(self) -> tuple[int, ...]:
        """Eligible instruments per decision, from the world's own ledger."""
        return tuple(
            sum(
                1
                for entry in self.synthetic.ledger
                if entry.day_index == day_index and entry.eligible
            )
            for day_index in DECISION_DAY_INDICES
        )

    def entry_exit_rate(self) -> Fraction:
        """Entries + exits over the eligible-set transitions of the ledger."""
        sets: list[frozenset[str]] = [
            frozenset(
                entry.instrument_id
                for entry in self.synthetic.ledger
                if entry.day_index == day_index and entry.eligible
            )
            for day_index in DECISION_DAY_INDICES
        ]
        transitions = len(sets) - 1
        if transitions <= 0:
            return Fraction(0)
        changes = sum(1 for previous, current in pairwise(sets) if previous != current)
        return Fraction(changes, transitions)

    def liquidity_dispersion(self) -> tuple[Fraction, ...]:
        """The lagged median daily quote volume of the eligible set (from the ledger)."""
        return tuple(
            entry.lagged_median_daily_quote_volume
            for entry in self.synthetic.ledger
            if entry.day_index == DECISION_DAY_INDICES[0] and entry.eligible
        )

    def mean_adjustment(self, symbol: str) -> dict[str, object]:
        """The mean-adjustment identity block of one symbol (prices, simple returns, drift)."""
        return dict(mean_adjustment_identity(self.tape, self.tape.instrument_symbols.index(symbol)))

    def validate(self) -> None:
        """Assert the world's own structures (called by the builder and by ``make nulls``)."""
        verdict = self.verdict()
        if not verdict.coherent:
            raise ValueError(
                f"W-ZE is not coherent with its generator record; failed: {verdict.failed_gates()}"
            )
        if not all(sum(row) == 0 for row in self.tape.tape):
            raise ValueError("W-ZE: every instrument's tape must sum to exactly 0")
        validate_pb2_ledger(
            self.tables().rows("universe_member"),
            median_daily_quote_volume_min=Fraction(10_000_000),
        )


def zero_edge_world(parameters: ZeroEdgeParameters | None = None) -> ZeroEdgeWorld:
    """Build the W-ZE world from the fixture's declared parameters (the default)."""
    tape = zero_edge_tape(zero_edge_parameters() if parameters is None else parameters)
    levels = {
        instrument_id_of(symbol + "USDT"): price_path(tape, index)
        for index, symbol in enumerate(tape.instrument_symbols)
    }
    quote_volumes = {
        instrument_id_of(symbol + "USDT"): ZERO_EDGE_QUOTE_VOLUMES[symbol + "USDT"]
        for symbol in ZERO_EDGE_SYMBOLS
    }
    synthetic = SyntheticTape(
        universe_id="starter_universe",
        day_dates=ZERO_EDGE_DAY_DATES,
        levels=levels,
        quote_volumes=quote_volumes,
        decision_days=DECISION_DAY_INDICES,
        ledger=zero_edge_ledger(),
        hourly_days=tuple(range(1, len(ZERO_EDGE_DAY_DATES))),
    )
    for instrument_id, path in levels.items():
        if path[0] != _BASE_PRICE:
            raise ValueError(f"W-ZE: {instrument_id} does not start at the declared level 100")
    world = ZeroEdgeWorld(tape=tape, synthetic=synthetic)
    world.validate()
    return world


def drawn_zero_edge_world(seed: int, parameters: ZeroEdgeParameters | None = None) -> ZeroEdgeWorld:
    """One campaign's W-ZE world realization: the family member the campaign seed selects.

    [G p.25] ("100 independent certification campaigns per principal null design ... so repeated
    runs can be assessed"; PD45: "the fitted vector and the per-campaign draw seed are recorded in
    every campaign manifest"): each campaign regenerates its own realization deterministically
    from ``(world_id, campaign_seed)``, and the draw is reproducible from the recorded seed alone.
    """
    drawn, _ = draw_day_order(seed, parameters)
    return zero_edge_world(drawn)
