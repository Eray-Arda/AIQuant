"""Synthetic-input entry point: the runner on the hand fixture ``tests/fixtures/hand/runner/``.

``load_fixture_inputs`` reads ``00_inputs.yaml`` (securities with their DECLARED security type and
financial class, the declared split events, the decision dates) and ``bars.csv`` (decimal strings:
``Fraction``/``float`` conversion happens in the month builder like for the vendor file). Nothing
from ``01``-``06`` is read: expected values belong to the tests alone. ``synthetic_world`` turns
them into the ``RunnerWorld`` that the real run also consumes:

* the declared split events are INJECTED (D78 U-R2: detection is tested in WP4) through
  ``reconstruct_raw_close``; a prefix run receives the same dated table (variant a, D78 U-R1);
* the security type and the financial class are INJECTED (U-R3: the SEC paths are tested in WP8);
* a zero-OHLC row (close ``0.00``) is a MISSING quote with the WP4 reason (``no_trade`` for a zero
  volume, ``unknown`` with detail ``zero_ohlc_with_positive_volume`` otherwise), a usable row with
  volume 0 is a stale bar (D64) decided later by the data layer.

Tests derive truncated, perturbed or permuted bar lists and pass them to ``synthetic_world``; the
loader sorts by ``(SimFinId, Date)``, so the result never depends on the row order.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from aiquant.equity.corporate_actions import reconstruct_raw_close
from aiquant.equity.security_types import (
    TYPE_ETF,
    TYPE_FUND,
    TYPE_PREFERRED,
    TYPE_UNRESOLVED,
)
from aiquant.runs.errors import RunnerError
from aiquant.runs.world import (
    DeclaredSplit,
    RunnerWorld,
    accepted_split_events_by_name,
    accepted_splits_by_name,
    declared_split_detection,
    first_row_dates,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "BarRecord",
    "FixtureInputs",
    "FixtureSecurity",
    "load_fixture_inputs",
    "synthetic_bar_frame",
    "synthetic_world",
]

_TYPE_CODES: dict[str, str | None] = {
    "ordinary_common": None,
    "etf": TYPE_ETF,
    "preferred": TYPE_PREFERRED,
    "fund": TYPE_FUND,
    "unknown": TYPE_UNRESOLVED,
}
_FINANCIAL: frozenset[str | None] = frozenset({None, "bank", "insurer"})


@dataclass(frozen=True)
class FixtureSecurity:
    """A declared security: id, security type and financial class (injected, U-R3)."""

    security_id: str
    security_type: str
    financial_class: str | None


@dataclass(frozen=True)
class BarRecord:
    """One row of ``bars.csv``: decimal strings as written, an integer volume."""

    security_id: str
    session: date
    close: str
    volume: int
    dividend: str | None


@dataclass(frozen=True)
class FixtureInputs:
    """The parsed inputs of the fixture directory (no expected value)."""

    securities: tuple[FixtureSecurity, ...]
    bars: tuple[BarRecord, ...]
    declared_splits: tuple[DeclaredSplit, ...]
    decision_dates: tuple[date, ...]


def _date(text: object) -> date:
    return date.fromisoformat(str(text))


def load_fixture_inputs(directory: Path) -> FixtureInputs:
    """Parse ``00_inputs.yaml`` and ``bars.csv`` of a runner fixture directory.

    The runner fixture declares a security type and a financial class per security and its split
    events under ``split_events_expected``; the D79 fixture declares ``ordinary_common`` for all
    securities once (``security_type.all`` / ``financial_class``) and its events under
    ``split_events_accepted``, with the decision dates at the top level. Both schemas load here:
    a missing ``security_type`` means ``ordinary_common`` and a missing financial class means none.

    Raises:
        RunnerError: an unknown security type or financial class, a split that is not accepted, no
            split event list or no decision dates.
    """
    loaded: Any = yaml.safe_load((directory / "00_inputs.yaml").read_text(encoding="utf-8"))
    securities: list[FixtureSecurity] = []
    # the D79 fixture writes its one declared type as "ordinary_common (declared; ...)": the
    # type code is the first token
    declared_type = str(loaded.get("security_type", {}).get("all", "ordinary_common")).split()[0]
    declared_class = loaded.get("security_type", {}).get("financial_class")
    if declared_class == "none":
        declared_class = None
    for entry in loaded["securities"]:
        security_type = str(entry.get("security_type", declared_type))
        financial = entry.get("financial_class", declared_class)
        if security_type not in _TYPE_CODES:
            raise RunnerError(f"{entry['id']}: unknown declared security type {security_type!r}")
        if financial not in _FINANCIAL:
            raise RunnerError(f"{entry['id']}: unknown declared financial class {financial!r}")
        securities.append(FixtureSecurity(str(entry["id"]), security_type, financial))
    events = loaded.get("split_events_expected", loaded.get("split_events_accepted"))
    if events is None:
        raise RunnerError(f"{directory}: no declared split event list (00_inputs.yaml)")
    splits: list[DeclaredSplit] = []
    for event in events:
        if event["status"] != "accepted":
            raise RunnerError(f"{event['id']}: only accepted declared splits are injected")
        splits.append(
            DeclaredSplit(
                security_id=str(event["id"]),
                effective_date=_date(event["effective_date"]),
                factor=int(event["factor"]),
                uncertain_from_date=_date(event["uncertain_from_date"])
                if event.get("uncertain_from_date") is not None
                else None,
                date_uncertainty_rows=int(event["date_uncertainty_rows"])
                if event.get("date_uncertainty_rows") is not None
                else None,
                kind=str(event["kind"]),
            )
        )
    decision_entries = loaded.get("calendar", {}).get("decision_dates")
    if decision_entries is None:
        decision_entries = loaded.get("decision_dates")
    if decision_entries is None:
        raise RunnerError(f"{directory}: no decision dates in 00_inputs.yaml")
    dates = tuple(_date(item["decision_date"]) for item in decision_entries)
    bars: list[BarRecord] = []
    with (directory / "bars.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            dividend = row["dividend"].strip()
            bars.append(
                BarRecord(
                    security_id=row["id"],
                    session=_date(row["session"]),
                    close=row["close"],
                    volume=int(row["volume"]),
                    dividend=dividend if dividend else None,
                )
            )
    return FixtureInputs(
        securities=tuple(securities),
        bars=tuple(bars),
        declared_splits=tuple(splits),
        decision_dates=dates,
    )


def synthetic_bar_frame(bars: Sequence[BarRecord], key_of: Mapping[str, int]) -> pl.DataFrame:
    """The bar frame of the runner from fixture rows (sorted by ``(SimFinId, Date)``).

    A close of ``0`` is a zero-OHLC row: a missing quote (``no_trade`` for volume 0, else
    ``unknown`` with detail ``zero_ohlc_with_positive_volume``); every other row is usable.
    """
    rows: list[dict[str, Any]] = []
    for bar in bars:
        if bar.security_id not in key_of:
            raise RunnerError(f"bar of undeclared security {bar.security_id!r}")
        close = Decimal(bar.close)
        usable = close != 0
        if usable:
            reason: str | None = None
            detail: str | None = None
        elif bar.volume == 0:
            reason, detail = MissingReason.NO_TRADE.value, "zero_ohlc_zero_volume"
        else:
            reason, detail = MissingReason.UNKNOWN.value, "zero_ohlc_with_positive_volume"
        rows.append(
            {
                "SimFinId": key_of[bar.security_id],
                "security_id": bar.security_id,
                "Date": bar.session,
                "Close": float(close),
                "Volume": bar.volume,
                "Dividend": None if bar.dividend is None else float(Decimal(bar.dividend)),
                "quote_status": "ok" if usable else "missing",
                "missing_reason": reason,
                "missing_detail": detail,
            }
        )
    frame = pl.DataFrame(
        rows,
        schema={
            "SimFinId": pl.Int64,
            "security_id": pl.Utf8,
            "Date": pl.Date,
            "Close": pl.Float64,
            "Volume": pl.Int64,
            "Dividend": pl.Float64,
            "quote_status": pl.Utf8,
            "missing_reason": pl.Utf8,
            "missing_detail": pl.Utf8,
        },
    )
    return frame.sort(["SimFinId", "Date"])


def synthetic_world(inputs: FixtureInputs, bars: Sequence[BarRecord] | None = None) -> RunnerWorld:
    """The ``RunnerWorld`` of the fixture, with declared splits, types and classes injected.

    ``bars`` replaces the fixture rows (a truncated, perturbed or permuted list); the securities and
    the declared split table are always those of ``inputs`` (variant a).

    Raises:
        RunnerError: no bars, or a bar of an undeclared security.
    """
    rows = inputs.bars if bars is None else tuple(bars)
    if not rows:
        raise RunnerError("a synthetic world needs at least one bar")
    ids = sorted(s.security_id for s in inputs.securities)
    key_of = {name: index + 1 for index, name in enumerate(ids)}
    name_of = {key: name for name, key in key_of.items()}
    declared = {s.security_id: s for s in inputs.securities}
    frame = synthetic_bar_frame(rows, key_of)
    detection = declared_split_detection(key_of, inputs.declared_splits)
    raw_close = reconstruct_raw_close(frame, detection)
    type_by_key = {key_of[n]: _TYPE_CODES[s.security_type] for n, s in declared.items()}
    financial_by_key = {key_of[n]: s.financial_class for n, s in declared.items()}

    def type_decision(key: int, _day: date) -> tuple[str | None, str | None]:
        return type_by_key[key], None

    def financial_class(key: int, _day: date) -> str | None:
        return financial_by_key[key]

    return RunnerWorld(
        bars=frame,
        raw_close=raw_close,
        keys=tuple(sorted(name_of)),
        name_of=name_of,
        type_decision=type_decision,
        identifier_exclusion=dict.fromkeys(name_of),
        financial_class=financial_class,
        export_first_date=min(b.session for b in rows),
        export_last_date=max(b.session for b in rows),
        first_row_date=first_row_dates(frame),
        accepted_splits=accepted_splits_by_name(detection, name_of),
        accepted_split_events=accepted_split_events_by_name(detection, name_of),
    )
