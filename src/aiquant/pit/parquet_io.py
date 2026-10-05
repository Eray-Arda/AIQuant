"""Parquet encoding of ``statement_version`` rows (WP7, D35).

The as-of join reads a persistent WP1 release (``normalized/<table>/<version>/*.parquet``), so
the row <-> Parquet mapping lives here. Column names are the :class:`StatementVersion` field
names plus the flattened fiscal period (``fiscal_period_type``, ``period_start``,
``period_end``), which is also the layout of the WP4 ``simfin_statement_version`` table; extra
columns are ignored on read.

Exactness: ``value`` is written as the decimal text of the :class:`~decimal.Decimal` (no binary
float anywhere, no precision limit); instants are ``timestamp[us, UTC]`` (the resolution of
``datetime``); a ``float`` column is rejected on read, never converted. Rows are written sorted
by key so the same dataset always yields the same bytes.

Reading is strict and order independent: every row is validated; all invalid rows are reported
in one :class:`StatementVersionSchemaError` sorted by ``row_id``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Final

import pyarrow as pa
import pyarrow.parquet as pq

from aiquant.pit.model import (
    FiscalPeriod,
    PublishedAtPrecision,
    StatementVersion,
    StatementVersionSchemaError,
    VintageStatus,
    validate_dataset,
)
from aiquant.storage.reasons import MissingReason

__all__ = [
    "REQUIRED_COLUMNS",
    "STATEMENT_VERSION_SCHEMA",
    "read_statement_version_parquet_bytes",
    "rows_from_table",
    "statement_versions_to_table",
    "write_statement_version_parquet",
]

_TS: Final = pa.timestamp("us", tz="UTC")

STATEMENT_VERSION_SCHEMA: Final = pa.schema(
    [
        pa.field("row_id", pa.string(), nullable=False),
        pa.field("entity", pa.string(), nullable=False),
        pa.field("concept", pa.string(), nullable=False),
        pa.field("period", pa.string(), nullable=False),
        pa.field("version", pa.int64(), nullable=False),
        pa.field("value", pa.string(), nullable=False),
        pa.field("units", pa.string(), nullable=False),
        pa.field("form", pa.string(), nullable=True),
        pa.field("form_missing_reason", pa.string(), nullable=True),
        pa.field("accession", pa.string(), nullable=True),
        pa.field("accession_missing_reason", pa.string(), nullable=True),
        pa.field("fiscal_period_type", pa.string(), nullable=False),
        pa.field("period_start", pa.date32(), nullable=False),
        pa.field("period_end", pa.date32(), nullable=False),
        pa.field("vintage_status", pa.string(), nullable=False),
        pa.field("event_time", _TS, nullable=False),
        pa.field("published_at", _TS, nullable=False),
        pa.field("published_at_precision", pa.string(), nullable=False),
        pa.field("available_at", _TS, nullable=False),
        pa.field("ingested_at", _TS, nullable=False),
    ]
)
"""Schema written by :func:`statement_versions_to_table`."""

REQUIRED_COLUMNS: Final = frozenset(
    set(STATEMENT_VERSION_SCHEMA.names)
    - {"period", "form_missing_reason", "accession_missing_reason"}
)
"""Columns a file must have to be readable. ``period`` is derived (P1) when absent; a missing
reason column means "no reason" (only valid when the value is present)."""


def _utc_micro(value: datetime) -> datetime:
    return value.astimezone(UTC)


def statement_versions_to_table(rows: Iterable[StatementVersion]) -> pa.Table:
    """Encode a validated dataset (unique keys and row ids) as a table, sorted by key.

    Raises:
        StatementVersionSchemaError: if the dataset is invalid (:func:`validate_dataset`).
    """
    ordered = sorted(validate_dataset(rows), key=lambda r: r.key)
    columns: dict[str, list[Any]] = {name: [] for name in STATEMENT_VERSION_SCHEMA.names}
    for row in ordered:
        columns["row_id"].append(row.row_id)
        columns["entity"].append(row.entity)
        columns["concept"].append(row.concept)
        columns["period"].append(row.period)
        columns["version"].append(row.version)
        columns["value"].append(str(row.value))
        columns["units"].append(row.units)
        columns["form"].append(row.form)
        columns["form_missing_reason"].append(
            None if row.form_missing_reason is None else str(row.form_missing_reason)
        )
        columns["accession"].append(row.accession)
        columns["accession_missing_reason"].append(
            None if row.accession_missing_reason is None else str(row.accession_missing_reason)
        )
        columns["fiscal_period_type"].append(row.fiscal_period.type)
        columns["period_start"].append(row.fiscal_period.period_start)
        columns["period_end"].append(row.fiscal_period.period_end)
        columns["vintage_status"].append(str(row.vintage_status))
        columns["event_time"].append(_utc_micro(row.event_time))
        columns["published_at"].append(_utc_micro(row.published_at))
        columns["published_at_precision"].append(str(row.published_at_precision))
        columns["available_at"].append(_utc_micro(row.available_at))
        columns["ingested_at"].append(_utc_micro(row.ingested_at))
    return pa.table(columns, schema=STATEMENT_VERSION_SCHEMA)


def write_statement_version_parquet(rows: Iterable[StatementVersion], path: Path) -> None:
    """Write a validated dataset to one Parquet file (publish it with ``publish_release``).

    Raises:
        StatementVersionSchemaError: if the dataset is invalid.
    """
    pq.write_table(statement_versions_to_table(rows), path, compression="zstd")


def _decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, str):
        try:
            return Decimal(value)
        except InvalidOperation as exc:
            raise StatementVersionSchemaError(f"value {value!r} is not a decimal literal") from exc
    raise StatementVersionSchemaError(
        f"value must be decimal text or a decimal column, got {type(value).__name__} "
        "(binary floats are rejected, never converted)"
    )


def _reason(value: object) -> MissingReason | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise StatementVersionSchemaError(f"missing-reason must be text, got {value!r}")
    try:
        return MissingReason(value)
    except ValueError as exc:
        raise StatementVersionSchemaError(f"unknown missing-reason {value!r}") from exc


def _instant(value: object, name: str) -> datetime:
    if not isinstance(value, datetime):
        raise StatementVersionSchemaError(f"{name} must be a timestamp, got {value!r}")
    if value.tzinfo is None:
        raise StatementVersionSchemaError(f"{name} must be timezone-aware UTC (naive timestamp)")
    return value.astimezone(UTC)


def _day(value: object, name: str) -> date:
    if isinstance(value, datetime) or not isinstance(value, date):
        raise StatementVersionSchemaError(f"{name} must be a date, got {value!r}")
    return value


def _row_from_record(rec: Mapping[str, Any]) -> StatementVersion:
    fiscal = FiscalPeriod(
        rec["fiscal_period_type"],
        _day(rec["period_start"], "period_start"),
        _day(rec["period_end"], "period_end"),
    )
    period = rec["period"] if "period" in rec else f"{fiscal.type}:{fiscal.period_end.isoformat()}"
    try:
        vintage = VintageStatus(rec["vintage_status"])
        precision = PublishedAtPrecision(rec["published_at_precision"])
    except ValueError as exc:
        raise StatementVersionSchemaError(str(exc)) from exc
    return StatementVersion(
        row_id=rec["row_id"],
        entity=rec["entity"],
        concept=rec["concept"],
        period=period,
        version=rec["version"],
        value=_decimal(rec["value"]),
        units=rec["units"],
        form=rec["form"],
        accession=rec["accession"],
        fiscal_period=fiscal,
        vintage_status=vintage,
        event_time=_instant(rec["event_time"], "event_time"),
        published_at=_instant(rec["published_at"], "published_at"),
        published_at_precision=precision,
        available_at=_instant(rec["available_at"], "available_at"),
        ingested_at=_instant(rec["ingested_at"], "ingested_at"),
        form_missing_reason=_reason(rec.get("form_missing_reason")),
        accession_missing_reason=_reason(rec.get("accession_missing_reason")),
    )


def rows_from_table(table: pa.Table) -> tuple[StatementVersion, ...]:
    """Decode a table into rows (every row validated, dataset-level rules not applied here).

    Raises:
        StatementVersionSchemaError: a required column is missing, a column is binary floating
            point, or any row is invalid. All invalid rows are named in one message, sorted by
            ``row_id``, so the outcome does not depend on the row order.
    """
    missing = sorted(REQUIRED_COLUMNS - set(table.column_names))
    if missing:
        raise StatementVersionSchemaError(f"statement_version columns missing: {missing}")
    if pa.types.is_floating(table.schema.field("value").type):
        raise StatementVersionSchemaError(
            "column 'value' is binary floating point; use decimal text or a decimal column"
        )
    failures: list[tuple[str, str]] = []
    rows: list[StatementVersion] = []
    for rec in table.to_pylist():
        try:
            rows.append(_row_from_record(rec))
        except (StatementVersionSchemaError, TypeError, ValueError, KeyError) as exc:
            failures.append((str(rec.get("row_id")), f"{type(exc).__name__}: {exc}"))
    if failures:
        detail = "; ".join(f"row {row_id!r}: {msg}" for row_id, msg in sorted(failures))
        raise StatementVersionSchemaError(f"{len(failures)} invalid row(s): {detail}")
    return tuple(rows)


def read_statement_version_parquet_bytes(data: bytes) -> tuple[StatementVersion, ...]:
    """Decode the bytes of one Parquet file.

    Raises:
        StatementVersionSchemaError: the bytes are not readable Parquet, or see
            :func:`rows_from_table`.
    """
    try:
        table = pq.read_table(pa.BufferReader(data))
    except (pa.ArrowException, OSError) as exc:
        raise StatementVersionSchemaError(
            f"statement_version Parquet is unreadable: {type(exc).__name__}"
        ) from exc
    return rows_from_table(table)
