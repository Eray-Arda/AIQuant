"""Normalized SimFin bars to the WP10 ``CloseObservation`` inputs (decision D64, WP10 U-L3).

``aiquant.factors.lowvol`` takes one :class:`~aiquant.factors.lowvol.CloseObservation` per security
and session and never infers staleness from equal prices (P-L4): the DATA LAYER supplies the flag.
This module is that data layer for the SimFin export (it lives in ``equity/``; ``factors/`` is not
touched). For every NYSE session of a requested range it builds one observation:

* a usable bar (``quote_status == "ok"``): the close is the exact decimal the vendor wrote
  (:func:`aiquant.factors.exact.exact_from_vendor_float`, D53), on the split-adjusted, NOT
  dividend-adjusted, basis (``Close``, never ``Adj. Close``);
* D64: a usable bar with reported ``Volume == 0`` is STALE with reason ``no_trade`` (the vendor
  volume is the evidence, never equality of prices, so a genuine unchanged price with trades stays a
  valid zero return, P-L4). P-L3 then invalidates that return slot and the next. A usable bar whose
  volume is missing (null) is NOT flagged stale: there is no evidence either way;
* the dividend is the vendor ``Dividend`` as reported (null: no dividend event; a reported 0.0 is
  the vendor's cent rounding of a tiny split-adjusted dividend and stays 0): the WP8 dividend-basis
  audit verdict is ``same_basis_verified`` (``reports/wp8/dividend_basis_audit.json``: the file's
  ``Dividend`` is on the ``Close`` basis, no event on the raw basis), so it is passed unchanged;
* a missing bar (zero-OHLC row, ``quote_status == "missing"``) has NO close and carries the reason
  of the WP4 normalizer (``no_trade`` for a zero volume, ``unknown`` for a positive volume): missing
  is never zero ([G p.7]);
* a session without any row carries ``pre_listing`` before the security's first row (``unknown``
  before the first date of the export, left-censored, D65), otherwise ``unknown``: the SimFin FREE
  export cannot tell a delisting or an outage from an absent row (a terminal event is a separate
  input of the signal);
* a usable close of ``0.00`` (a sub-cent price rounded by the vendor) is passed on as the usable
  quote it is; the low-volatility rule itself treats a non-positive close as invalid
  (``schema_error``, B2 of ``lowvol``), never as a price.

Rows on dates that are not in ``sessions`` are ignored. Duplicate ``(SimFinId, Date)`` keys, an
unknown ``quote_status``, an unknown missing reason or an ``ok`` row with a reason are input
errors, never guessed.

Pure and deterministic: no I/O, results do not depend on row order.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date

import polars as pl

from aiquant.equity.universe import absent_session_reason
from aiquant.factors.lowvol import CloseObservation, exact_close_observation
from aiquant.storage.reasons import MissingReason

__all__ = [
    "REQUIRED_COLUMNS",
    "close_observations_from_bars",
    "close_observations_from_rows",
]

#: Columns of the normalized ``simfin_equity_bar`` table that are read.
REQUIRED_COLUMNS: tuple[str, ...] = (
    "SimFinId",
    "Date",
    "Close",
    "Volume",
    "Dividend",
    "quote_status",
    "missing_reason",
)
_QUOTE_OK = "ok"
_QUOTE_MISSING = "missing"

# one raw row: (date, close, volume, dividend, quote_status, missing_reason)
_Row = tuple[date, float | None, int | None, float | None, str, str | None]


def _observation(row: _Row) -> CloseObservation:
    day, close, volume, dividend, status, reason = row
    if status == _QUOTE_OK:
        if reason is not None:
            raise ValueError(f"{day}: an ok quote must not carry missing_reason {reason!r}")
        if close is None:
            # an ok quote without a close is a malformed vendor row: missing, never zero
            return exact_close_observation(
                day, None, missing_reason=MissingReason.SCHEMA_ERROR, dividend=dividend
            )
        if volume is not None and volume < 0:
            raise ValueError(f"{day}: negative volume {volume}")
        # D64: reported Volume == 0 is stale (no_trade); the code never compares prices
        return exact_close_observation(day, close, stale=volume == 0, dividend=dividend)
    if status == _QUOTE_MISSING:
        # the WP4 normalizer always gives a [G p.7] reason; a null one is "unknown", not zero
        missing = MissingReason(reason) if reason is not None else MissingReason.UNKNOWN
        return exact_close_observation(day, None, missing_reason=missing, dividend=dividend)
    raise ValueError(f"{day}: unknown quote_status {status!r}")


def close_observations_from_rows(
    rows: Iterable[_Row],
    sessions: Sequence[date],
    *,
    history_start_session: date | None = None,
) -> dict[date, CloseObservation]:
    """One security: session -> observation for every session of ``sessions`` (D64).

    Args:
        rows: ``(date, close, volume, dividend, quote_status, missing_reason)`` of the vendor rows
            of ONE security (any order; rows outside ``sessions`` are ignored for the output, but
            the earliest row date, even outside ``sessions``, decides ``pre_listing``).
        sessions: the NYSE sessions to cover (the low-volatility window and its anchor session).
        history_start_session: first date of the export; absent sessions before it are
            ``unknown`` (left-censored), not ``pre_listing`` (D65).

    Raises:
        ValueError: a duplicate date, an unknown ``quote_status`` or missing reason, an ``ok`` row
            with a reason, a negative volume.
    """
    by_day: dict[date, _Row] = {}
    for item in rows:
        if item[0] in by_day:
            raise ValueError(f"duplicate row for {item[0]}")
        by_day[item[0]] = item
    first_row = min(by_day, default=None)
    out: dict[date, CloseObservation] = {}
    for session in sessions:
        row = by_day.get(session)
        if row is not None:
            out[session] = _observation(row)
            continue
        reason = absent_session_reason(session, first_row, history_start_session)
        out[session] = exact_close_observation(
            session, None, missing_reason=MissingReason(reason.reason_code)
        )
    return out


def close_observations_from_bars(
    bars: pl.DataFrame,
    sessions: Sequence[date],
    *,
    history_start_session: date | None = None,
) -> dict[int, dict[date, CloseObservation]]:
    """Every security of a normalized ``simfin_equity_bar`` frame: id -> session -> observation.

    A security with no row in ``bars`` is absent from the result (the caller decides what an
    unknown id means; this function never invents one). See the module docstring for the rules
    and :func:`close_observations_from_rows` for the arguments.

    Raises:
        ValueError: a required column is missing, or as in :func:`close_observations_from_rows`.
    """
    missing_columns = [c for c in REQUIRED_COLUMNS if c not in bars.columns]
    if missing_columns:
        raise ValueError(f"the bar table lacks columns {missing_columns}")
    selected = bars.select(REQUIRED_COLUMNS)
    grouped: dict[int, list[_Row]] = {}
    for sid, day, close, volume, dividend, status, reason in selected.iter_rows():
        grouped.setdefault(int(sid), []).append((day, close, volume, dividend, status, reason))
    return {
        sid: close_observations_from_rows(
            rows, sessions, history_start_session=history_start_session
        )
        for sid, rows in sorted(grouped.items())
    }
