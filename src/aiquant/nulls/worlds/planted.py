"""W-PE: the planted-edge world — [G p.24]'s controlled signal contribution and PD46's grid.

Design: ``specs/c5_design.md`` section 5.6. [G p.24]: "Add a controlled signal contribution to
returns **before constructing the dataset**" — the plant enters the return path, so every price,
bar, feature and score is regenerated from the planted path and no cell is shuffled.

The fixture's exact arithmetic (``02_planted_edge.yaml``): with the c3 frozen portfolio
specification on ``N = 5`` instruments, ``floor(5/5) = 1`` name per leg and a binding 10 %
instrument cap, the realized weights are ±0.10 and the book earns ``0.10*delta + (-0.10)*(-delta)
= 0.20*delta``; therefore ``delta = A*m*M / 0.20 = 5*A*m*M`` with ``M`` = MERNE (C0b-measured,
carried here as a symbol) and ``c = M/2`` the measured daily cost drag (PD46). The daily net:

* horizon 1: ``A*m*M - c = (2*A*m - 1)*c``      -> coefficients ``[-1, 0, 1, 3, 7]``
* horizon 5: ``A*m*M - c/5 = (2*A*m - 1/5)*c``  -> coefficients ``[-1/5, 4/5, 9/5, 19/5, 39/5]``

The break-even multipliers are ``A*m = 1/(2h)`` (exactly 1/2 at one day, 1/10 at five days) and the
pinned cell (1x MERNE, 1 day) earns exactly ``+c = M/2`` net. The plant shift ``delta`` is an
**explicit declared world input** (the fixture's own ``rate_f`` pattern): the module never invents
MERNE.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Final

from aiquant.nulls.manifest import WorldManifest, make_manifest
from aiquant.nulls.tables import TableSet, validate_pb2_ledger
from aiquant.nulls.worlds.common import (
    TAPE_GAP,
    LedgerEntry,
    SyntheticTape,
    decimal_of_fraction,
    instrument_id_of,
    tables_of,
)

__all__ = [
    "BOOK_WEIGHT_SUM_ABS",
    "DELTA_COEFFICIENT",
    "PE_DAY_DATES",
    "PE_DECISION_DAY_INDICES",
    "PE_SYMBOLS",
    "PLANTED_DAY_INDICES",
    "PLANTED_HOLDOUT_DAYS",
    "PLANT_LONG_SYMBOL",
    "PLANT_SHORT_SYMBOL",
    "POWER_GRID_MULTIPLIERS",
    "POWER_HORIZONS_DAYS",
    "PlantedEdgeWorld",
    "break_even_multiplier",
    "daily_net_units_of_c",
    "delta_for",
    "planted_edge_world",
]

#: The planted world's seven day rows: 2026-07-01..2026-07-07 (fixture ``calendar.pe_days``).
PE_DAY_DATES: Final[tuple[str, ...]] = (
    "2026-07-01",
    "2026-07-02",
    "2026-07-03",
    "2026-07-04",
    "2026-07-05",
    "2026-07-06",
    "2026-07-07",
)

#: The six planted days (fixture: "5 instruments x 6 planted days").
PLANTED_DAY_INDICES: Final[tuple[int, ...]] = (1, 2, 3, 4, 5, 6)

#: The declared decision grid: 00:00 on days 2..6 (the trap's D4/D5/D6 are inside it).
PE_DECISION_DAY_INDICES: Final[tuple[int, ...]] = (2, 3, 4, 5, 6)

#: The world's synthetic holdout: tape days 5..6 (fixture ``holds.rows.W-PE``).
PLANTED_HOLDOUT_DAYS: Final[tuple[str, str]] = ("2026-07-06", "2026-07-07")

PE_SYMBOLS: Final[tuple[str, ...]] = ("P1", "P2", "P3", "P4", "P5")

#: The designated rank names of the plant (fixture: "the designated long-rank instrument").
PLANT_LONG_SYMBOL: Final = "P1"
PLANT_SHORT_SYMBOL: Final = "P5"

#: PD46's grid (``specs/search_spec.yaml`` ``merne.power_grid_multipliers``,
#: ``merne.power_horizons_days``).
POWER_GRID_MULTIPLIERS: Final[tuple[Fraction, ...]] = (
    Fraction(0),
    Fraction(1, 2),
    Fraction(1),
    Fraction(2),
    Fraction(4),
)
POWER_HORIZONS_DAYS: Final[tuple[int, ...]] = (1, 5)

#: The realized book weight of the frozen portfolio specification on N = 5 (fixture section W_PE).
BOOK_WEIGHT_SUM_ABS: Final = Fraction(2, 10)
#: ``delta = A*m*M / 0.20`` (fixture ``delta_coefficient``).
DELTA_COEFFICIENT: Final = Fraction(5)

#: The declared per-day quote volumes of the five names (all at or above the PB2 threshold).
_QUOTE_VOLUMES: Final[dict[str, Fraction]] = {
    "P1USDT": Fraction(25_000_000),
    "P2USDT": Fraction(24_000_000),
    "P3USDT": Fraction(23_000_000),
    "P4USDT": Fraction(22_000_000),
    "P5USDT": Fraction(21_000_000),
}


def delta_for(multiplier: Fraction, merne: Fraction) -> Fraction:
    """``delta = 5 * (A*m) * MERNE`` — the plant shift that makes the book earn ``A*m*M``."""
    return DELTA_COEFFICIENT * multiplier * merne


def daily_net_units_of_c(multiplier: Fraction, horizon_days: int) -> Fraction:
    """The fixture's daily net at one horizon, in units of the measured cost drag ``c``.

    ``A*m*M - c/h = (2*A*m - 1/h)*c`` with ``M = 2c`` (PD46).
    """
    if horizon_days < 1:
        raise ValueError("a holding horizon is at least one day")
    return 2 * multiplier - Fraction(1, horizon_days)


def break_even_multiplier(horizon_days: int) -> Fraction:
    """The multiplier at which the daily net is exactly zero: ``A*m = 1/(2h)``."""
    if horizon_days < 1:
        raise ValueError("a holding horizon is at least one day")
    return Fraction(1, 2 * horizon_days)


def _planted_ledger() -> tuple[LedgerEntry, ...]:
    entries: list[LedgerEntry] = []
    for day_index in PE_DECISION_DAY_INDICES:
        for rank, symbol in enumerate(PE_SYMBOLS, start=1):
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
class PlantedEdgeWorld:
    """The W-PE world: the planted price levels and the emitted M2 tables."""

    plant_delta_per_day: Fraction
    synthetic: SyntheticTape
    level_fractions: Mapping[str, tuple[Fraction, ...]]
    multiplier: Fraction | None = None
    merne: Fraction | None = None
    plant_horizon_days: int = 1

    @property
    def world_id(self) -> str:
        """``W-PE``."""
        return "W-PE"

    def tables(self) -> TableSet:
        """The five M2 tables (zero-rate funding; all five names eligible)."""
        return tables_of(self.synthetic, rate_of=Fraction(0))

    def manifest(self) -> WorldManifest:
        """The world's manifest: the plant parameters, the declared delta and the grid cell."""
        parameters = {
            "plant_long_symbol": PLANT_LONG_SYMBOL,
            "plant_short_symbol": PLANT_SHORT_SYMBOL,
            "plant_delta_per_day": str(self.plant_delta_per_day),
            "plant_days": ",".join(str(day) for day in PLANTED_DAY_INDICES),
            "book_weight_sum_abs": str(BOOK_WEIGHT_SUM_ABS),
            "delta_coefficient": str(DELTA_COEFFICIENT),
            "horizon_days": str(self.plant_horizon_days),
            "merne": str(self.merne) if self.merne is not None else "C0B_MEASURED_not_available",
            "seed": "20261013",
        }
        return make_manifest(
            "W-PE",
            tables_hash=self.tables().world_hash(),
            generator_parameters=parameters,
            moment_vector={},
            moment_vector_null_reason="C0B_MEASURED_not_available",
        )

    def daily_net_units_of_c(self) -> Fraction:
        """The declared daily net of this world's cell, in units of ``c``.

        Raises:
            ValueError: the world does not name its grid multiplier.
        """
        if self.multiplier is None:
            raise ValueError("this world does not name its PD46 multiplier")
        return daily_net_units_of_c(self.multiplier, self.plant_horizon_days)

    def gross_plant_per_day(self) -> Fraction:
        """``0.20 * delta`` — the gap-free book return the plant adds (the fixture's algebra)."""
        return BOOK_WEIGHT_SUM_ABS * self.plant_delta_per_day

    def ideal_gross_per_day(self) -> Fraction:
        """The realized book return a perfect fill would produce: ``0.20 * delta / 1.001``.

        The world declares the c3 +10 bp tape gap (the fill opens at ``close(d-1) * 1001/1000``), so
        the long and the short leg's gap terms cancel and the book earns the fixture's ``0.20 *
        delta`` scaled by ``1000/1001`` (published, not hidden).
        """
        return self.gross_plant_per_day() * Fraction(1000, 1001)

    def lot_rounding_band(self) -> Fraction:
        """The exact worst-case lot-rounding deviation of one day's realized book return.

        A quantity is ``truncate_toward_zero(w * equity / price, lot_step)``, so a name's realized
        weight differs from its target by less than ``lot_step * |close - fill| / equity``. The band
        is the sum of those bounds over the two held names (the frozen construction holds one name
        per leg at the instrument cap), at the widest planted day: the pipeline test asserts
        ``ideal - band <= measured <= ideal``, so no tolerance is invented.
        """
        equity: Final[Fraction] = Fraction(100_000)
        lot_step: Final[Fraction] = Fraction(1, 1000)
        worst = Fraction(0)
        for day in PLANTED_DAY_INDICES:
            for symbol in (PLANT_LONG_SYMBOL, PLANT_SHORT_SYMBOL):
                path = self.level_fractions[instrument_id_of(symbol + "USDT")]
                fill = path[day - 1] * TAPE_GAP
                worst += lot_step * abs(path[day] - fill) / equity
        return worst

    def validate(self) -> None:
        """Assert the world's own structures (called by the builder and by ``make nulls``)."""
        if self.plant_delta_per_day < 0:
            raise ValueError(
                "a plant shift is non-negative: the PD46 grid's zero cell is the no-plant cell"
            )
        validate_pb2_ledger(
            self.tables().rows("universe_member"),
            median_daily_quote_volume_min=Fraction(10_000_000),
        )


def planted_edge_world(
    plant_delta_per_day: Fraction,
    *,
    multiplier: Fraction | None = None,
    merne: Fraction | None = None,
    plant_horizon_days: int = 1,
) -> PlantedEdgeWorld:
    """Build the W-PE world from an explicit plant shift.

    ``plant_delta_per_day`` is a declared world input (a simple return per planted day); when the
    caller names the PD46 ``multiplier`` and the measured ``merne``, the shift must satisfy the
    fixture's algebra ``delta = 5 * multiplier * merne`` (a mismatch refuses — the world never
    silently re-sizes a declared plant).
    """
    if multiplier is not None and merne is not None:
        expected = delta_for(multiplier, merne)
        if plant_delta_per_day != expected:
            raise ValueError(
                f"the declared plant shift {plant_delta_per_day} is not the fixture's algebra "
                f"5 * {multiplier} * {merne} = {expected}"
            )
    levels: dict[str, tuple[Decimal, ...]] = {}
    level_fractions: dict[str, tuple[Fraction, ...]] = {}
    for symbol in PE_SYMBOLS:
        level = Fraction(100)
        path = [level]
        for day in range(1, len(PE_DAY_DATES)):
            if day in PLANTED_DAY_INDICES:
                if symbol == PLANT_LONG_SYMBOL:
                    level = level * (1 + plant_delta_per_day)
                elif symbol == PLANT_SHORT_SYMBOL:
                    level = level * (1 - plant_delta_per_day)
            path.append(level)
        instrument_id = instrument_id_of(symbol + "USDT")
        level_fractions[instrument_id] = tuple(path)
        levels[instrument_id] = tuple(decimal_of_fraction(value) for value in path)
    synthetic = SyntheticTape(
        universe_id="starter_universe",
        day_dates=PE_DAY_DATES,
        levels=levels,
        quote_volumes={
            instrument_id_of(symbol + "USDT"): _QUOTE_VOLUMES[symbol + "USDT"]
            for symbol in PE_SYMBOLS
        },
        decision_days=PE_DECISION_DAY_INDICES,
        ledger=_planted_ledger(),
    )
    world = PlantedEdgeWorld(
        plant_delta_per_day=plant_delta_per_day,
        synthetic=synthetic,
        level_fractions=level_fractions,
        multiplier=multiplier,
        merne=merne,
        plant_horizon_days=plant_horizon_days,
    )
    world.validate()
    return world
