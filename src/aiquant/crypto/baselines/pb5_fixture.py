"""The pb5 fixture world loader: its **inputs only**, never an expected value.

The ``tests/fixtures/hand/pb5/`` directory (accepted, D109) holds one synthetic world with a
declared eligible set per decision. This loader reads ``00_inputs.yaml`` (the timeline, the declared
eligible universes, the roles) and the four input CSVs; files ``01`` to ``05`` belong to the
integration test and are never read by production code (the ``ledger/pb4_report.py`` precedent).

The eligible set per decision is an **input** of the fixture (R-1: the PB2 ledger's output). Two of
the benchmark's comparison instants need days the file does not declare (the days *before* the
declared decisions); the caller passes them through ``extra_eligibility`` so the loader invents
nothing.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import yaml

from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    InstrumentTerms,
    TargetPrecision,
    index_by_instrument,
    load_daily_bars_csv,
    load_funding_csv,
    load_hourly_bars_csv,
    load_instruments_yaml,
)
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.spec import CryptoSpec

__all__ = [
    "DEFAULT_PB5_FIXTURE_DIR",
    "load_pb5_fixture",
    "pb5_calendar_decisions",
    "pb5_carry_decision_days",
]

#: The pb5 fixture directory (the CLI's ``--fixture pb5`` default).
DEFAULT_PB5_FIXTURE_DIR: Final = Path("tests/fixtures/hand/pb5")


def load_pb5_fixture(
    directory: Path | str = DEFAULT_PB5_FIXTURE_DIR,
    *,
    spec: CryptoSpec,
    spec_path: Path | str,
    precision: TargetPrecision | None = None,
    extra_eligibility: Mapping[date, Sequence[str]] | None = None,
) -> BaselineInputs:
    """Build the fixture world's :class:`BaselineInputs` (inputs only).

    Args:
        directory: The pb5 fixture directory.
        spec: The frozen crypto spec the parameters are read from.
        spec_path: The spec's path (the loader records it).
        precision: The D113(b) precision; the fixture path passes
            :meth:`~aiquant.crypto.baselines.panels.TargetPrecision.exact`.
        extra_eligibility: Extra declared eligible sets (the benchmark's comparison instants need
            days the fixture declares only through its membership lists).

    Raises:
        InputError: a required fixture file or row is missing or inconsistent.
    """
    root = Path(directory)
    inputs_doc = _read_yaml(root / "00_inputs.yaml")
    first_day = _first_day(inputs_doc)
    decisions = _decisions(inputs_doc, first_day)
    eligibility: dict[date, tuple[str, ...]] = {}
    for entry in _require_sequence(inputs_doc, "universe", "eligible_ids_at"):
        if not isinstance(entry, Mapping):
            raise InputError(f"{root}/00_inputs.yaml: every eligible_ids_at entry is a mapping")
        name = str(entry["decision"])
        if name not in decisions:
            raise InputError(f"{root}/00_inputs.yaml: unknown decision name {name!r}")
        ids = entry.get("ids")
        if not isinstance(ids, list) or not ids:
            raise InputError(f"{root}/00_inputs.yaml: {name} declares no eligible ids")
        eligibility[decisions[name]] = tuple(str(value) for value in ids)
    if extra_eligibility:
        for day, ids in extra_eligibility.items():
            if not ids:
                raise InputError(f"{day.isoformat()}: an extra eligible set cannot be empty")
            eligibility[day] = tuple(str(value) for value in ids)
    parameters = BaselineParameters.from_spec(spec, spec_path=spec_path, precision=precision)
    daily = load_daily_bars_csv(root / "bars_daily.csv")
    hourly = load_hourly_bars_csv(root / "hourly_fill_bars.csv")
    # the world's tape is split by the fixture's own ``kind`` tag: the trend execution day's rows
    # are the PD20 FILL bars; the carry window's rows are the price series itself and serve as both
    # the fill tape and the mark tape (its SCHEMA R-6: the marks equal the trade closes)
    marks = tuple(bar for bar in hourly if bar.kind.startswith("carry"))
    funding = load_funding_csv(root / "funding.csv")
    terms = load_instruments_yaml(root / "instruments.yaml")
    instruments = _instrument_ids(daily)
    _check_terms_cover(terms, instruments, root)
    return BaselineInputs(
        daily_bars=index_by_instrument(daily),
        hourly_bars=index_by_instrument(hourly),
        mark_bars=index_by_instrument(marks),
        funding=index_by_instrument(funding),
        terms=MappingProxyType({row.instrument_id: row for row in terms}),
        eligibility=MappingProxyType(dict(sorted(eligibility.items()))),
        parameters=parameters,
        mark_source="daily",
    )


def pb5_calendar_decisions(
    directory: Path | str = DEFAULT_PB5_FIXTURE_DIR,
) -> Mapping[str, date]:
    """The fixture's declared decision instants (``name -> day``), in the file's order.

    The carry condition days (CD1..CD3) are declared on the calendar but not in the eligible set
    block, so this reader exposes them without inventing an eligible set for them.
    """
    root = Path(directory)
    document = _read_yaml(root / "00_inputs.yaml")
    return MappingProxyType(dict(_decisions(document, _first_day(document))))


def pb5_carry_decision_days(
    directory: Path | str = DEFAULT_PB5_FIXTURE_DIR,
) -> tuple[date, ...]:
    """The fixture's declared **carry** condition days (CD1..CD3), from the calendar's purposes.

    The world declares the purpose of every decision instant; the carry's condition days are the
    ones whose purpose says so. A minimal fixture world does not carry the hourly bars of its other
    decisions, so the carry walk is driven by its own declared days rather than by every decision.
    """
    root = Path(directory)
    document = _read_yaml(root / "00_inputs.yaml")
    first = _first_day(document)
    calendar = document.get("calendar")
    if not isinstance(calendar, Mapping):
        raise InputError("00_inputs.yaml: no calendar block")
    entries = calendar.get("decisions")
    if not isinstance(entries, list):
        raise InputError("00_inputs.yaml: no decisions list")
    out: list[date] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise InputError("00_inputs.yaml: every decision entry is a mapping")
        purpose = str(entry.get("purpose", ""))
        if "carry" in purpose:
            out.append(first + timedelta(days=int(entry["day"])))
    return tuple(sorted(out))


def _read_yaml(path: Path) -> Mapping[str, Any]:
    document: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, Mapping):
        raise InputError(f"{path}: the document must be a mapping")
    return document


def _first_day(inputs_doc: Mapping[str, Any]) -> date:
    calendar = inputs_doc.get("calendar")
    if not isinstance(calendar, Mapping):
        raise InputError("00_inputs.yaml: no calendar block")
    text = str(calendar["first_day"])
    return date.fromisoformat(text[:10])


def _decisions(inputs_doc: Mapping[str, Any], first_day: date) -> Mapping[str, date]:
    calendar = inputs_doc.get("calendar")
    if not isinstance(calendar, Mapping):
        raise InputError("00_inputs.yaml: no calendar block")
    entries = calendar.get("decisions")
    if not isinstance(entries, list):
        raise InputError("00_inputs.yaml: no decisions list")
    out: dict[str, date] = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise InputError("00_inputs.yaml: every decision entry is a mapping")
        out[str(entry["name"])] = first_day + timedelta(days=int(entry["day"]))
    return MappingProxyType(out)


def _require_sequence(document: Mapping[str, Any], block: str, key: str) -> Sequence[Any]:
    section = document.get(block)
    if not isinstance(section, Mapping):
        raise InputError(f"00_inputs.yaml: no {block} block")
    value = section.get(key)
    if not isinstance(value, list):
        raise InputError(f"00_inputs.yaml: {block}.{key} must be a list")
    return value


def _instrument_ids(rows: Sequence[DailyBar]) -> tuple[str, ...]:
    return tuple(sorted({row.instrument_id for row in rows}))


def _check_terms_cover(
    terms: Sequence[InstrumentTerms], instruments: Sequence[str], root: Path
) -> None:
    declared = {row.instrument_id for row in terms}
    missing = sorted(set(instruments) - declared)
    if missing:
        raise InputError(f"{root}/instruments.yaml: no metadata for {missing}")
