"""W-FR: the economic-friction stress world — deterministic positive carry, a scenario only.

Design: ``specs/c5_design.md`` sections 3.4 and 5.7. [G p.24]: "A dataset with deterministic
positive carry contains an exploitable structure and is not a clean no-edge test. Keep a separate
economic-friction stress world for that case."

Construction (fixture ``03_funding_friction.yaml``): a flat tape whose settlement mark is declared
100 at every settlement of every instrument, and a constant funding rate ``f = 1/10000`` (1 bp) at
all three settlements of every day. At the 10 % instrument cap on 100,000 equity a name is held at
10,000 USDT notional (``q = 100`` contracts), so a long pays ``1`` USDT per settlement and a short
receives it: 3 bp of notional per day, 12 bp over the four-day holding window, against a 20 bp
round trip at PD10's 10 bp per side — **-8 bp net**. The carry does not clear a single round trip,
which is the second reason it is not a clean no-edge test.

The world never enters the campaign error estimate: its manifest declares
``counts_toward_campaign_error = false`` and :func:`require_campaign_error_set` refuses any design
set containing it.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from aiquant.nulls.manifest import (
    WorldManifest,
    make_manifest,
    require_campaign_error_set,
)
from aiquant.nulls.tables import TableSet, validate_pb2_ledger
from aiquant.nulls.worlds.common import (
    SETTLEMENT_HOURS,
    LedgerEntry,
    SyntheticTape,
    decimal_of_fraction,
    instrument_id_of,
    tables_of,
)

__all__ = [
    "COST_PER_SIDE_BP",
    "FRICTION_DAY_DATES",
    "FRICTION_DECISION_DAY_INDICES",
    "FRICTION_EQUITY_START",
    "FRICTION_HOLDING_DAYS",
    "FRICTION_INSTRUMENT_CAP",
    "FRICTION_MARK",
    "FRICTION_RATE_F",
    "FRICTION_SYMBOLS",
    "FrictionWorld",
    "carry_net_bp",
    "friction_world",
    "round_trip_cost_bp",
]

#: The declared constant rate: 1/10000 = 1 bp (fixture ``rate_f``).
FRICTION_RATE_F: Final = Fraction(1, 10_000)
#: The fixture's starting equity level (PD21/c3; a level only).
FRICTION_EQUITY_START: Final = Fraction(100_000)
#: The settlement mark of the flat tape, declared at every settlement (fixture ``mark_M``).
FRICTION_MARK: Final = Fraction(100)
#: The 10 % instrument cap: one name held at 0.10 of equity (c3 SCHEMA section 6).
FRICTION_INSTRUMENT_CAP: Final = Fraction(1, 10)
#: PD10's cost: 10 bp per side charged on the filled notional ([G p.18]).
COST_PER_SIDE_BP: Final = Fraction(10)
#: The holding window: the first decision is tape day 5 and the tape ends at day 8 (4 days).
FRICTION_HOLDING_DAYS: Final = 4

#: The friction world's own tape: nine days, four instruments, flat at the declared mark.
FRICTION_DAY_DATES: Final[tuple[str, ...]] = (
    "2026-09-01",
    "2026-09-02",
    "2026-09-03",
    "2026-09-04",
    "2026-09-05",
    "2026-09-06",
    "2026-09-07",
    "2026-09-08",
    "2026-09-09",
)
FRICTION_DECISION_DAY_INDICES: Final[tuple[int, ...]] = (5, 6, 7, 8)
FRICTION_SYMBOLS: Final[tuple[str, ...]] = ("F1", "F2", "F3", "F4")
_QUOTE_VOLUMES: Final[dict[str, Fraction]] = {
    "F1USDT": Fraction(20_000_000),
    "F2USDT": Fraction(19_000_000),
    "F3USDT": Fraction(18_000_000),
    "F4USDT": Fraction(17_000_000),
}


def round_trip_cost_bp() -> Fraction:
    """One entry and one exit at PD10's per-side cost: ``2 * 10`` bp of the traded notional."""
    return 2 * COST_PER_SIDE_BP


def carry_net_bp() -> Fraction:
    """The fixture's holding-window net: ``carry minus the round trip`` (12 - 20 = -8 bp)."""
    return holding_window_carry_bp() - round_trip_cost_bp()


def holding_window_carry_bp() -> Fraction:
    """``holding days * settlements per day * rate`` in bp of notional (4 * 3 * 1 = 12 bp)."""
    days = FRICTION_HOLDING_DAYS
    return Fraction(days * len(SETTLEMENT_HOURS)) * FRICTION_RATE_F * 10_000


def _ledger() -> tuple[LedgerEntry, ...]:
    entries: list[LedgerEntry] = []
    for day_index in FRICTION_DECISION_DAY_INDICES:
        for rank, symbol in enumerate(FRICTION_SYMBOLS, start=1):
            entries.append(
                LedgerEntry(
                    day_index=day_index,
                    instrument_id=instrument_id_of(symbol + "USDT"),
                    eligible=True,
                    lagged_rank=rank,
                    lagged_median_daily_quote_volume=_QUOTE_VOLUMES[symbol + "USDT"],
                    exclusion_reasons="",
                )
            )
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class FrictionWorld:
    """The W-FR scenario world: a flat tape with a deterministic positive carry."""

    synthetic: SyntheticTape

    @property
    def world_id(self) -> str:
        """``W-FR``."""
        return "W-FR"

    def tables(self) -> TableSet:
        """The five M2 tables (the funding table carries the constant 1 bp rate)."""
        return tables_of(self.synthetic, rate_of=FRICTION_RATE_F)

    def manifest(self) -> WorldManifest:
        """The world's manifest: ``scenario_only`` and never in the campaign error estimate."""
        return make_manifest(
            "W-FR",
            tables_hash=self.tables().world_hash(),
            generator_parameters={
                "rate_f": str(FRICTION_RATE_F),
                "settlements_per_day": str(len(SETTLEMENT_HOURS)),
                "mark_M": str(FRICTION_MARK),
                "equity_start": str(FRICTION_EQUITY_START),
                "instrument_cap_weight": str(FRICTION_INSTRUMENT_CAP),
                "holding_days_from_first_decision": str(FRICTION_HOLDING_DAYS),
                "seed": "20261014",
            },
            moment_vector={},
            moment_vector_null_reason="C0B_MEASURED_not_available",
        )

    def contracts_per_name(self) -> Fraction:
        """``q = notional / (multiplier * mark)`` = 10,000 / 100 = 100 (fixture ``contracts_q``)."""
        return FRICTION_INSTRUMENT_CAP * FRICTION_EQUITY_START / FRICTION_MARK

    def settlement_cash_flow(self, *, short: bool) -> Fraction:
        """The per-settlement cash flow of a held name: ``-1`` long, ``+1`` short in this world."""
        contracts = self.contracts_per_name()
        if short:
            contracts = -contracts
        return -contracts * FRICTION_MARK * FRICTION_RATE_F

    def daily_carry_bp_of_notional(self) -> Fraction:
        """``settlements per day * rate`` in bp of the position's notional (3 bp)."""
        return Fraction(len(SETTLEMENT_HOURS)) * FRICTION_RATE_F * 10_000

    def validate(self) -> None:
        """Assert the world's own structures (called by the builder and by ``make nulls``)."""
        rows = self.tables().rows("funding")
        for row in rows:
            if Fraction(row[3]) != FRICTION_RATE_F:
                raise ValueError(
                    "W-FR: the deterministic carry rate must be constant at every settlement"
                )
            if Fraction(row[4]) != FRICTION_MARK:
                raise ValueError("W-FR: the declared settlement mark is 100 at every settlement")
        if carry_net_bp() >= 0:
            raise ValueError(
                "W-FR: the fixture's holding-window net is negative (the carry does not clear a "
                "round trip)"
            )
        validate_pb2_ledger(
            self.tables().rows("universe_member"),
            median_daily_quote_volume_min=Fraction(10_000_000),
        )


def friction_world() -> FrictionWorld:
    """Build the W-FR scenario world (a flat tape at the declared mark with a 1 bp carry)."""
    synthetic = SyntheticTape(
        universe_id="starter_universe",
        day_dates=FRICTION_DAY_DATES,
        levels={
            instrument_id_of(symbol + "USDT"): tuple(
                decimal_of_fraction(FRICTION_MARK) for _ in FRICTION_DAY_DATES
            )
            for symbol in FRICTION_SYMBOLS
        },
        quote_volumes={
            instrument_id_of(symbol + "USDT"): _QUOTE_VOLUMES[symbol + "USDT"]
            for symbol in FRICTION_SYMBOLS
        },
        decision_days=FRICTION_DECISION_DAY_INDICES,
        ledger=_ledger(),
        hourly_days=tuple(range(1, len(FRICTION_DAY_DATES))),
    )
    world = FrictionWorld(synthetic=synthetic)
    world.validate()
    return world


def require_friction_excluded(manifests: tuple[WorldManifest, ...]) -> None:
    """Assert the exclusion: a design set containing the friction world is refused.

    Raises:
        CampaignErrorSetError: the set contains a row that does not count toward the campaign error.
    """
    require_campaign_error_set(manifests)
