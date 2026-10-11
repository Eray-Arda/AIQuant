"""Load a pb3/pb4-shaped hand-fixture world into the typed inputs (inputs only, never expected).

The PB3 hand fixtures (`tests/fixtures/hand/pb3/`) describe a complete synthetic perpetual world on
the real UTC calendar: `instruments.yaml`, `bars.csv`, `marks.csv`, `spot_bars.csv`, `funding.csv`
and the declared **scenario programs** of `00_inputs.yaml`. This module reads exactly those inputs
and builds a :class:`~aiquant.crypto.ledger.inputs.MarketWorld` plus one
:class:`~aiquant.crypto.ledger.inputs.Program` per declared program. **No expected value is read**:
files 01-07 belong to the tests alone (the 0A ``runs/synthetic`` precedent).

The loader also provides the fixture-manifest guard (``sha256sum -c`` plus "no unlisted file"), so a
modified fixture fails loudly before anything else runs: the fixtures are the independent oracle
([G p.34], D46).
"""

from __future__ import annotations

import csv
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from aiquant.crypto.ledger.errors import InputError, ProgramError
from aiquant.crypto.ledger.inputs import (
    Bar,
    FixedQuantityFill,
    FundingEvent,
    InstrumentTerms,
    LedgerConvention,
    LedgerParameters,
    MarkBar,
    MarketWorld,
    Program,
    Rebalance,
    parse_instant,
)
from aiquant.crypto.spec import load_frozen_crypto_spec
from aiquant.storage.reasons import MissingReason

__all__ = [
    "DEFAULT_FIXTURE_DIR",
    "FixtureWorld",
    "load_fixture_world",
    "load_ledger_parameters",
    "manifest_problems",
]

DEFAULT_FIXTURE_DIR = Path("tests/fixtures/hand/pb3")


@dataclass(frozen=True)
class FixtureWorld:
    """A loaded fixture world: the observations, the declared programs and the raw inputs."""

    directory: Path
    world: MarketWorld
    programs: Mapping[str, Program]
    cost_rate: Fraction
    inputs: Mapping[str, Any]

    def program(self, program_id: str) -> Program:
        """One declared program.

        Raises:
            ProgramError: the fixture does not declare it.
        """
        try:
            return self.programs[program_id]
        except KeyError:
            raise ProgramError(
                f"{self.directory}: no program {program_id!r}; declared: {sorted(self.programs)}"
            ) from None

    def anchors(self) -> Mapping[str, Any]:
        """The world-description anchors of ``00_inputs.yaml`` (medians, schedules, readings)."""
        return self.inputs


def load_ledger_parameters(spec_path: Path | str | None = None) -> LedgerParameters:
    """The frozen crypto spec's ledger parameters (refuses any status but ``FROZEN_v1``)."""
    spec = load_frozen_crypto_spec() if spec_path is None else load_frozen_crypto_spec(spec_path)
    return LedgerParameters.from_spec(spec)


def manifest_problems(directory: Path) -> list[str]:
    """``sha256sum -c MANIFEST.sha256`` plus "no file on disk is unlisted"."""
    manifest = directory / "MANIFEST.sha256"
    if not manifest.is_file():
        return [f"{manifest}: missing"]
    entries: dict[str, str] = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, name = line.split(maxsplit=1)
        # the pb3 manifest lists bare names; the pb4 manifest prefixes them with "./" and the
        # binary-mode marker `*` is possible: both spellings name the same file.
        entries[name.strip().lstrip("*").removeprefix("./")] = digest
    problems: list[str] = []
    for name, digest in sorted(entries.items()):
        path = directory / name
        if not path.is_file():
            problems.append(f"{name}: listed in the manifest but missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: SHA-256 differs from MANIFEST.sha256 (fixture modified)")
    on_disk = {p.name for p in directory.iterdir() if p.name != manifest.name}
    problems.extend(
        f"{name}: file not listed in MANIFEST.sha256" for name in sorted(on_disk - set(entries))
    )
    return problems


# ------------------------------------------------------------------------------------ CSV helpers
def _fraction(text: str, *, what: str) -> Fraction:
    try:
        return Fraction(Decimal(text))
    except (ArithmeticError, ValueError) as exc:
        raise InputError(f"{what}: {text!r} is not a decimal number") from exc


def _instant_from_ms(text: str, *, what: str) -> datetime:
    """An observation instant: epoch milliseconds, or the ``YYYY-MM-DDTHH:MM:SS.mmmZ`` text form.

    The pb3 fixture writes integer epoch milliseconds in every CSV; the pb4 fixture writes epoch
    milliseconds for bars and marks but ISO instants for its funding rows. Both are the venue's own
    forms (D86: milliseconds are the archive's unit), so both are accepted rather than rewriting a
    manifest-locked file.

    Raises:
        InputError: neither form parses.
    """
    try:
        milliseconds = int(text)
    except ValueError:
        try:
            return parse_instant(text)
        except InputError as exc:
            raise InputError(
                f"{what}: {text!r} is neither epoch milliseconds nor a UTC instant"
            ) from exc
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=milliseconds)


def _column(row: Mapping[str, Any], *names: str) -> Any:
    """The first present spelling of an instrument column.

    The pb3 fixture spells ``base_asset``/``quote_asset``/``onboard_time``; the pb4 fixture spells
    ``base``/``quote``/``onboard``. Both are inputs of an independent fixture author, so the loader
    accepts either rather than rewriting a manifest-locked file.

    Raises:
        InputError: none of the spellings is present.
    """
    for name in names:
        if name in row:
            return row[name]
    raise InputError(f"an instrument row has none of the columns {list(names)}")


def _rows(path: Path) -> Sequence[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


# ------------------------------------------------------------------------------------------ loader
def load_fixture_world(directory: Path | str = DEFAULT_FIXTURE_DIR) -> FixtureWorld:
    """Read a fixture directory's inputs and build the world and its declared programs.

    Raises:
        InputError: an unreadable or inconsistent fixture input.
        ProgramError: a declared program does not match the world.
    """
    root = Path(directory)
    instruments_doc = yaml.safe_load((root / "instruments.yaml").read_text(encoding="utf-8"))
    inputs_doc = yaml.safe_load((root / "00_inputs.yaml").read_text(encoding="utf-8"))
    if not isinstance(instruments_doc, Mapping) or not isinstance(inputs_doc, Mapping):
        raise InputError(f"{root}: the fixture YAML files must be mappings")
    terms: dict[str, InstrumentTerms] = {}
    for row in instruments_doc.get("instruments", []):
        instrument_id = str(row["instrument_id"])
        interval = row.get("funding_interval_hours")
        terms[instrument_id] = InstrumentTerms(
            instrument_id=instrument_id,
            symbol=str(row["symbol"]),
            venue=str(row["venue"]),
            base_asset=str(_column(row, "base_asset", "base")),
            quote_asset=str(_column(row, "quote_asset", "quote")),
            settlement_currency=str(row["settlement_currency"]),
            multiplier=int(row["multiplier"]),
            lot_step=_fraction(str(row["lot_step"]), what=f"{instrument_id} lot_step"),
            tick_size=_fraction(str(row["tick_size"]), what=f"{instrument_id} tick_size"),
            min_notional=_fraction(str(row["min_notional"]), what=f"{instrument_id} min_notional"),
            funding_interval_hours=None if interval is None else int(interval),
            is_spot=interval is None,
        )
    by_symbol = {term.symbol: term.instrument_id for term in terms.values()}

    def identifier(symbol: str) -> str:
        try:
            return by_symbol[symbol]
        except KeyError:
            raise InputError(f"{symbol}: an observation without instrument terms") from None

    bars: dict[str, list[Bar]] = {}
    for row in _rows(root / "bars.csv"):
        instrument_id = identifier(row["instrument"])
        bars.setdefault(instrument_id, []).append(
            Bar(
                instrument_id=instrument_id,
                open_time_utc=_instant_from_ms(row["open_time"], what="bar open_time"),
                close_time_utc=_instant_from_ms(row["close_time"], what="bar close_time"),
                open=_fraction(row["open"], what="bar open"),
                high=_fraction(row["high"], what="bar high"),
                low=_fraction(row["low"], what="bar low"),
                close=_fraction(row["close"], what="bar close"),
                volume=_fraction(row["volume"], what="bar volume"),
                quote_volume=_fraction(row["quote_volume"], what="bar quote_volume"),
            )
        )
    for row in _rows(root / "spot_bars.csv"):
        instrument_id = identifier(row["instrument"])
        open_price = _fraction(row["open"], what="spot open")
        close_price = _fraction(row["close"], what="spot close")
        bars.setdefault(instrument_id, []).append(
            Bar(
                instrument_id=instrument_id,
                open_time_utc=_instant_from_ms(row["open_time"], what="spot open_time"),
                close_time_utc=_instant_from_ms(row["close_time"], what="spot close_time"),
                open=open_price,
                high=max(open_price, close_price),
                low=min(open_price, close_price),
                close=close_price,
                volume=_fraction(row["volume"], what="spot volume"),
                quote_volume=_fraction(row["quote_volume"], what="spot quote_volume"),
            )
        )
    marks: dict[str, list[MarkBar]] = {}
    for row in _rows(root / "marks.csv"):
        instrument_id = identifier(row["instrument"])
        marks.setdefault(instrument_id, []).append(
            MarkBar(
                instrument_id=instrument_id,
                open_time_utc=_instant_from_ms(row["open_time"], what="mark open_time"),
                close_time_utc=_instant_from_ms(row["close_time"], what="mark close_time"),
                mark_open=_fraction(row["mark_open"], what="mark open"),
                mark_close=_fraction(row["mark_close"], what="mark close"),
            )
        )
    funding: dict[str, list[FundingEvent]] = {}
    for row in _rows(root / "funding.csv"):
        instrument_id = identifier(row["instrument"])
        funding.setdefault(instrument_id, []).append(
            FundingEvent(
                instrument_id=instrument_id,
                calc_time_utc=_instant_from_ms(row["calc_time"], what="funding calc_time"),
                funding_interval_hours=int(row["funding_interval_hours"]),
                rate_decimal=_fraction(row["rate"], what="funding rate"),
            )
        )
    world = MarketWorld(instruments=terms, bars=bars, marks=marks, funding=funding)
    programs = _build_programs(inputs_doc, world)
    cost_rate = Fraction(1, 1000)
    for raw in inputs_doc.get("scenario_programs", {}).values():
        declared = Fraction(str(raw["cost_rate"])) if "cost_rate" in raw else None
        if declared is not None:
            cost_rate = declared
    return FixtureWorld(
        directory=root,
        world=world,
        programs=MappingProxyType(programs),
        cost_rate=cost_rate,
        inputs=MappingProxyType(dict(inputs_doc)),
    )


def _build_programs(inputs_doc: Mapping[str, Any], world: MarketWorld) -> dict[str, Program]:
    """Build one :class:`Program` per declared fixture program (inputs only)."""
    programs: dict[str, Program] = {}
    declared = inputs_doc.get("scenario_programs", {})
    if not isinstance(declared, Mapping):
        raise InputError("00_inputs.yaml: scenario_programs must be a mapping")
    for program_id, raw in declared.items():
        if not isinstance(raw, Mapping):
            raise InputError(f"{program_id}: a scenario program must be a mapping")
        if program_id == "s5_carry":
            programs.update(_carry_programs(raw, world))
            continue
        if program_id == "s6_boundary_prefix":
            # a read-probe program: it declares no account, so it is exercised directly against
            # MarketWorld's availability reads (the D86 boundary pair and the prefix probe).
            continue
        programs[program_id] = _single_program(program_id, raw, world)
    return programs


def _instants(raw: Mapping[str, Any], key: str) -> tuple[datetime, ...]:
    values = raw.get(key) or []
    if not isinstance(values, Sequence):
        raise InputError(f"{key} must be a list of instants")
    return tuple(parse_instant(str(value)) for value in values)


def _single_program(program_id: str, raw: Mapping[str, Any], world: MarketWorld) -> Program:
    """One program of the fixture's form (fixed-quantity fills, a rebalance, declared blocks).

    The declared instant keys of ``00_inputs.yaml`` map as follows (all inputs): ``decision_time`` /
    ``start_time`` -> the first instant; ``fill_time`` with ``qty`` or ``order_qty`` -> a declared
    execution; ``entry_time``/``entry_qty`` -> a declared entry; ``declared_order_time`` /
    ``declared_order_qty`` -> a declared order that fills only if the world has an executable price;
    ``funding_times`` or a single ``settlement_time`` -> the funding instants; ``mark_times`` ->
    extra mark instants; ``final_mark_time`` -> the closing mark; ``target_weights`` or a single
    ``target_weight`` -> a scheduled rebalance.
    """
    fills: list[FixedQuantityFill] = []
    rebalances: list[Rebalance] = []
    initial_positions: dict[str, Fraction] = {}
    initial_entries: dict[str, Fraction] = {}
    convention = LedgerConvention.PERPETUAL
    instrument_id = _instrument_id(world, str(raw["instrument"])) if raw.get("instrument") else None
    if instrument_id is not None and world.terms[instrument_id].is_spot:
        convention = LedgerConvention.SPOT
    opening = raw.get("opening_state")
    if isinstance(opening, Mapping):
        if instrument_id is None:
            raise InputError(f"{program_id}: an opening state needs an instrument")
        initial_positions[instrument_id] = Fraction(str(opening["qty"]))
        initial_entries[instrument_id] = Fraction(str(opening["entry_price"]))
        starting_wallet = Fraction(str(opening["wallet"]))
    else:
        starting_wallet = Fraction(str(raw["starting_wallet"]))
    weights_raw = raw.get("target_weights")
    if weights_raw:
        target_weights = {
            _instrument_id(world, str(name)): Fraction(str(weight))
            for name, weight in weights_raw.items()
        }
        rebalances.append(
            Rebalance(
                decision_time_utc=parse_instant(str(raw["decision_time"])),
                fill_time_utc=parse_instant(str(raw["fill_time"])),
                target_weights=MappingProxyType(target_weights),
                note=str(raw.get("description", "")),
            )
        )
    if raw.get("target_weight"):
        rebalances.append(
            Rebalance(
                decision_time_utc=parse_instant(str(raw["decision_time"])),
                fill_time_utc=parse_instant(str(raw["fill_time"])),
                target_weights=MappingProxyType(
                    {_require(instrument_id): Fraction(str(raw["target_weight"]))}
                ),
                note=str(raw.get("description", "")),
            )
        )
    if raw.get("entry_time") and raw.get("entry_qty"):
        fills.append(
            FixedQuantityFill(
                instrument_id=_require(instrument_id),
                instant_utc=parse_instant(str(raw["entry_time"])),
                quantity=Fraction(str(raw["entry_qty"])),
                note="declared entry",
            )
        )
    if raw.get("declared_order_time") and raw.get("declared_order_qty"):
        fills.append(
            FixedQuantityFill(
                instrument_id=_require(instrument_id),
                instant_utc=parse_instant(str(raw["declared_order_time"])),
                quantity=Fraction(str(raw["declared_order_qty"])),
                note="a declared order: it fills only if the world has an executable price",
            )
        )
    order_quantity = raw.get("qty") or raw.get("order_qty")
    if raw.get("fill_time") and order_quantity:
        fills.append(
            FixedQuantityFill(
                instrument_id=_require(instrument_id),
                instant_utc=parse_instant(str(raw["fill_time"])),
                quantity=Fraction(str(order_quantity)),
                note=str(raw.get("description", "")),
            )
        )
    # [G p.14]: an untradeable window must be observable in the record. The world declares its
    # zero-volume hours in bars.csv; the first hour of every zero-volume run of the program's
    # instrument inside the span becomes a mark instant, so the outage is a dated event rather than
    # an absence (nothing is zero-filled and no executable price is ever created).
    declared_mark_times = list(_instants(raw, "mark_times"))
    if instrument_id is not None:
        declared_mark_times.extend(_zero_volume_run_starts(world, instrument_id))
    funding = _instants(raw, "funding_times")
    for key in ("funding_time", "settlement_time"):
        if raw.get(key):
            funding = (*funding, parse_instant(str(raw[key])))
    mark_times = tuple(declared_mark_times)
    first_text = next(
        (
            raw.get(key)
            for key in ("decision_time", "start_time", "settlement_time")
            if raw.get(key)
        ),
        None,
    )
    if first_text is None:
        raise InputError(f"{program_id}: no start instant is declared")
    start = parse_instant(str(first_text))
    candidates: list[datetime] = [start, *funding, *mark_times]
    candidates.extend(fill.instant_utc for fill in fills)
    candidates.extend(rebalance.fill_time_utc for rebalance in rebalances)
    if raw.get("final_mark_time"):
        candidates.append(parse_instant(str(raw["final_mark_time"])))
    end = max(candidates)
    final_mark = raw.get("final_mark_time")
    return Program(
        program_id=program_id,
        start_time_utc=start,
        end_time_utc=end,
        starting_wallet=starting_wallet,
        convention=convention,
        fills=tuple(fills),
        rebalances=tuple(rebalances),
        funding_instants=funding,
        mark_times=mark_times,
        final_mark_time_utc=None if final_mark is None else parse_instant(str(final_mark)),
        initial_positions=MappingProxyType(initial_positions),
        initial_entries=MappingProxyType(initial_entries),
        note=str(raw.get("description", "")),
    )


def _zero_volume_run_starts(world: MarketWorld, instrument_id: str) -> tuple[datetime, ...]:
    """The first instant of every zero-volume run of one instrument (an untradeable hour).

    A run is a maximal consecutive sequence of bars whose volume is zero; its first instant is the
    moment the window opens. The read is data-driven (``bars.csv``), never a declared flag.
    """
    starts: list[datetime] = []
    previous_was_zero = False
    for bar in world.bars_of(instrument_id):
        zero = bar.volume == 0
        if zero and not previous_was_zero:
            starts.append(bar.open_time_utc)
        previous_was_zero = zero
    return tuple(starts)


def _require(instrument_id: str | None) -> str:
    """The instrument id of a program, refusing a program without one."""
    if instrument_id is None:
        raise InputError("the program declares no instrument")
    return instrument_id


def _carry_programs(raw: Mapping[str, Any], world: MarketWorld) -> dict[str, Program]:
    """The carry day is two accounts: the perp book and the spot book ([G p.16], PD16 v2).

    The declared variants (``A_both_legs``, ``B_perp_close_blocked``, ``C_perp_entry_blocked``) name
    the world hours at which an execution is impossible; the perp leg's fill at that hour is
    declared blocked with the [G p.7] reason code, never silently skipped.
    """
    spot_id = _instrument_id(world, str(raw["instrument_spot"]))
    perp_id = _instrument_id(world, str(raw["instrument_perp"]))
    quantity = Fraction(str(raw["matched_qty"]))
    entry_time = parse_instant(str(raw["entry_time"]))
    exit_time = parse_instant(str(raw["exit_time"]))
    funding = _instants(raw, "funding_times")
    start = entry_time - timedelta(hours=1)
    perp_end = max(exit_time + timedelta(hours=1), *funding)
    spot_end = max(exit_time, *funding)
    variants = raw.get("variants", {})
    blocked_hours: dict[str, set[int]] = {}
    if isinstance(variants, Mapping):
        for name, value in variants.items():
            if isinstance(value, Mapping):
                hours: set[int] = set()
                for declared in value.values():
                    hours.update(int(hour) for hour in declared)
                blocked_hours[str(name)] = hours
    entry_hour = world.hour_of(entry_time)
    exit_hour = world.hour_of(exit_time)
    programs: dict[str, Program] = {}
    variant_keys = (
        ("A_both_legs", "A"),
        ("B_perp_close_blocked", "B"),
        ("C_perp_entry_blocked", "C"),
    )
    for name, letter in variant_keys:
        hours = blocked_hours.get(name, set())
        entry_blocked = entry_hour in hours
        exit_blocked = exit_hour in hours
        perp_fills: tuple[FixedQuantityFill, ...] = (
            FixedQuantityFill(
                instrument_id=perp_id,
                instant_utc=entry_time,
                quantity=-quantity,
                blocked_reason=MissingReason.NO_TRADE if entry_blocked else None,
                note="carry: short perp leg",
            ),
        )
        if not entry_blocked:
            # a blocked entry means the hedge never opened, so there is nothing to close later
            # (the fixture's C variant: the perp position stays flat).
            perp_fills = (
                *perp_fills,
                FixedQuantityFill(
                    instrument_id=perp_id,
                    instant_utc=exit_time,
                    quantity=quantity,
                    blocked_reason=MissingReason.NO_TRADE if exit_blocked else None,
                    note="carry: close the short perp leg",
                ),
            )
        perp = Program(
            program_id=f"s5_carry_perp_{letter}",
            start_time_utc=start,
            end_time_utc=perp_end,
            starting_wallet=Fraction("65000"),
            convention=LedgerConvention.PERPETUAL,
            fills=perp_fills,
            funding_instants=funding,
            mark_times=(start + timedelta(hours=12),),
            final_mark_time_utc=exit_time + timedelta(hours=1),
            note=f"a matched long-spot / short-perpetual carry day, variant {name}",
        )
        spot = Program(
            program_id=f"s5_carry_spot_{letter}",
            start_time_utc=start,
            end_time_utc=spot_end,
            starting_wallet=Fraction("50000"),
            convention=LedgerConvention.SPOT,
            fills=(
                FixedQuantityFill(
                    instrument_id=spot_id,
                    instant_utc=entry_time,
                    quantity=quantity,
                    note="carry: funded spot leg",
                ),
                FixedQuantityFill(
                    instrument_id=spot_id,
                    instant_utc=exit_time,
                    quantity=-quantity,
                    note="carry: sell the spot leg",
                ),
            ),
            mark_times=(start + timedelta(hours=12),),
            note=f"the spot account of the carry day, variant {name}",
        )
        programs[f"s5_carry_perp_{letter}"] = perp
        programs[f"s5_carry_spot_{letter}"] = spot
    return programs


def _instrument_id(world: MarketWorld, symbol: str) -> str:
    """The PD5 ``<venue>:<SYMBOL>`` id of a fixture symbol.

    Raises:
        ProgramError: the world has no instrument with that symbol.
    """
    for instrument_id, term in world.terms.items():
        if term.symbol == symbol:
            return instrument_id
    raise ProgramError(f"{symbol} is not an instrument of this world")
