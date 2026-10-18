"""The shared, immutable decision panel and the day-chunked evaluation plan.

Design: ``specs/shared_eval_design.md`` and ``specs/p2_design.md`` §25. Authority: [G p.32]
("Measure memory on a representative slice and **cap concurrent workers**"; "Cache shared
primitives by versioned keys"), [G p.25] ("Publish runtime and cost alongside error/power
estimates") and the user directive recorded as D210.

**Why.** The campaign's fork pool inherited the Python panel (1,461 rows x 209 instruments of
``Fraction``/``bool``/``Missing`` objects). CPython's reference counting dirties a page on every
read, so copy-on-write does not hold: four workers pushed ~20 GB into swap on a 16 GB host. This
module publishes the panel **once**, as raw exact buffers in ``multiprocessing.shared_memory``,
and lets workers attach read-only. No Python-object panel heap is inherited (a spawned worker has
no parent heap at all), so a worker's private memory is its interpreter plus its chunk's working
arrays.

**What is exact.** A rational cell is an ``int64`` numerator/denominator pair, a Boolean cell one
byte, and a missing cell a presence bit plus a reason byte (the declared ``MissingReason`` table).
Every value is normalised before it is written (``Fraction`` is), so a decoded ``Fraction(n, d)``
is the same exact rational. :func:`scan_int64_fit` refuses the whole panel (never approximates) if
any numerator or denominator does not fit the representation.

**What is distributed.** One evaluation's compiled expressions are evaluated over contiguous,
equal-sized day chunks; each worker reads its lookback window from the real panel before its
chunk starts and returns only its own rows. The engine is per-cell pure given those rows, so the
concatenation in chunk order is equal, element for element, to the serial ``score_rows`` array.
The account walk is path-dependent in ``holdings``/``equity`` and **stays in the parent**, in
decision order, exactly as before; that and the lookback window are the complete list of cross-day
state.
"""

from __future__ import annotations

import contextlib
import multiprocessing
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from multiprocessing import shared_memory
from typing import Final

from aiquant.search.dsl import (
    Expr,
    Missing,
    MissingReason,
    Panel,
    derive_returns,
    evaluate_all,
)
from aiquant.search.dsl.library import Value
from aiquant.search.eval.features import PanelBuild

__all__ = [
    "BOOL_KIND",
    "RATIONAL_KIND",
    "REASON_CODES",
    "ColumnFitSummary",
    "ColumnLayout",
    "DayChunk",
    "Int64FitReport",
    "PanelNotShareableError",
    "ScoreChunk",
    "ScoreChunkTask",
    "SharedPanel",
    "SharedPanelRef",
    "SharedPanelView",
    "attach_view",
    "chunked_score_rows",
    "plan_chunks",
    "scan_int64_fit",
]

#: The exact-integer representation's own bounds (signed 64-bit).
_INT64_MIN: Final[int] = -(2**63)
_INT64_MAX: Final[int] = 2**63 - 1

#: The declared reason table: the [G p.7] codes in enum order. A panel cell always carries one of
#: these (the engine's two markers belong to scored output, never to a panel input).
REASON_CODES: Final[tuple[str, ...]] = tuple(str(reason) for reason in MissingReason)
_REASON_INDEX: Final[Mapping[str, int]] = {
    code: index + 1 for index, code in enumerate(REASON_CODES)
}

#: A column is a Boolean column or a rational column (its declared kind).
BOOL_KIND: Final = "bool"
RATIONAL_KIND: Final = "rational"


class PanelNotShareableError(RuntimeError):
    """The panel cannot be represented exactly in shared, unboxed buffers (never approximated)."""


@dataclass(frozen=True, slots=True)
class ColumnFitSummary:
    """One column's measured int64 fit (the evidence a reader can reproduce)."""

    name: str
    kind: str
    cells: int
    missing: int
    #: The largest absolute numerator / largest denominator over the column's rational cells
    #: (``None`` for a Boolean column or a column with no rational cells).
    max_numerator_abs: int | None
    max_denominator: int | None

    def as_mapping(self) -> dict[str, object]:
        """The summary as plain JSON-ready values."""
        return {
            "name": self.name,
            "kind": self.kind,
            "cells": self.cells,
            "missing": self.missing,
            "max_numerator_abs": self.max_numerator_abs,
            "max_denominator": self.max_denominator,
        }


@dataclass(frozen=True, slots=True)
class Int64FitReport:
    """The whole panel's int64-fit scan (all columns, all cells)."""

    row_count: int
    asset_count: int
    columns: tuple[ColumnFitSummary, ...]

    @property
    def fits(self) -> bool:
        """Whether every rational cell fits the declared representation (the scan raises if not).

        A numerator fits when its magnitude is at most ``2**63`` (the one value at that magnitude
        is ``-2**63``, the signed minimum); a denominator fits when it is positive and at most
        ``2**63 - 1``.
        """
        return all(
            column.max_numerator_abs is None
            or (
                column.max_numerator_abs <= 2**63
                and column.max_denominator is not None
                and 0 < column.max_denominator <= _INT64_MAX
            )
            for column in self.columns
        )

    def as_mapping(self) -> dict[str, object]:
        """The report as plain JSON-ready values (the gate's published evidence)."""
        return {
            "row_count": self.row_count,
            "asset_count": self.asset_count,
            "fits_int64": self.fits,
            "columns": [column.as_mapping() for column in self.columns],
        }


@dataclass(frozen=True, slots=True)
class ColumnLayout:
    """One column's byte offsets in the shared block (computed by the same rule everywhere)."""

    name: str
    kind: str
    present_offset: int
    reason_offset: int
    value_offset: int
    #: The denominator array's byte offset; ``-1`` for a Boolean column.
    denominator_offset: int


@dataclass(frozen=True, slots=True)
class SharedPanelRef:
    """Everything a worker needs to attach and read one shared panel (picklable, no handles)."""

    name: str
    size: int
    decisions: tuple[str, ...]
    days: tuple[str, ...]
    assets: tuple[str, ...]
    layout: tuple[ColumnLayout, ...]
    reason_codes: tuple[str, ...]
    row_count: int
    asset_count: int

    def column(self, name: str) -> ColumnLayout:
        """One column's layout.

        Raises:
            KeyError: the panel does not carry the column.
        """
        for column in self.layout:
            if column.name == name:
                return column
        raise KeyError(name)


def _align8(offset: int) -> int:
    """Round a byte offset up to the next multiple of eight (the int64 arrays' alignment)."""
    return (offset + 7) & ~7


def _layout(
    columns: Sequence[tuple[str, str]], row_count: int, asset_count: int
) -> tuple[tuple[ColumnLayout, ...], int]:
    """The block layout: ``(layouts, total_size)``, a pure function of the shapes and kinds."""
    cells = row_count * asset_count
    offset = 0
    layouts: list[ColumnLayout] = []
    for name, kind in columns:
        present_offset = offset
        offset += cells
        reason_offset = offset
        offset += cells
        offset = _align8(offset)
        value_offset = offset
        if kind == BOOL_KIND:
            offset += cells
            denominator_offset = -1
        elif kind == RATIONAL_KIND:
            offset += cells * 8
            offset = _align8(offset)
            denominator_offset = offset
            offset += cells * 8
        else:  # pragma: no cover - the kinds are derived here, never caller-supplied
            raise PanelNotShareableError(f"unknown column kind {kind!r}")
        offset = _align8(offset)
        layouts.append(
            ColumnLayout(
                name=name,
                kind=kind,
                present_offset=present_offset,
                reason_offset=reason_offset,
                value_offset=value_offset,
                denominator_offset=denominator_offset,
            )
        )
    return tuple(layouts), _align8(offset)


def _column_kind(name: str, rows: Sequence[Sequence[Value]]) -> str:
    """The declared kind of one column, or a refusal (no cell is coerced).

    Raises:
        PanelNotShareableError: a cell is neither a Boolean nor a rational nor ``Missing``, or a
            column mixes the two value kinds.
    """
    kinds: set[str] = set()
    for row_index, row in enumerate(rows):
        for asset_index, value in enumerate(row):
            if isinstance(value, Missing):
                continue
            if isinstance(value, bool):
                kinds.add(BOOL_KIND)
                continue
            if isinstance(value, Fraction):
                kinds.add(RATIONAL_KIND)
                continue
            raise PanelNotShareableError(
                f"the panel column {name!r} carries {type(value).__name__} at row {row_index}, "
                f"asset {asset_index}: a shared cell is a bool, an exact rational or a Missing; "
                "the value is refused, never approximated"
            )
    if len(kinds) > 1:
        raise PanelNotShareableError(
            f"the panel column {name!r} mixes Boolean and rational cells; a shared column has one "
            "declared kind"
        )
    return kinds.pop() if kinds else BOOL_KIND


def scan_int64_fit(build: PanelBuild) -> Int64FitReport:
    """Measure every column's int64 fit; never approximates.

    Raises:
        PanelNotShareableError: a column's shape disagrees with the panel, a cell is not exact, a
            marker (not a [G p.7] reason) is carried, or a rational does not fit signed 64-bit.
    """
    panel = build.panel
    row_count = len(build.days)
    asset_count = len(panel.assets)
    if row_count < 1 or asset_count < 1:
        raise PanelNotShareableError("a shared panel needs at least one row and one asset")
    summaries: list[ColumnFitSummary] = []
    for name, rows in panel.columns:
        if len(rows) != row_count:
            raise PanelNotShareableError(
                f"the panel column {name!r} carries {len(rows)} rows; the panel's day grid has "
                f"{row_count}"
            )
        kind = _column_kind(name, rows)
        cells = 0
        missing = 0
        max_numerator = 0
        max_denominator = 0
        for row_index, row in enumerate(rows):
            if len(row) != asset_count:
                raise PanelNotShareableError(
                    f"the panel column {name!r} row {row_index} carries {len(row)} assets; the "
                    f"panel declares {asset_count}"
                )
            for asset_index, value in enumerate(row):
                cells += 1
                if isinstance(value, Missing):
                    missing += 1
                    reason = value.reason
                    if not isinstance(reason, MissingReason):
                        raise PanelNotShareableError(
                            f"the panel column {name!r} at row {row_index}, asset {asset_index} "
                            f"carries the marker {reason!r}; a panel input cell carries one of the "
                            "[G p.7] reason codes"
                        )
                    continue
                if isinstance(value, Fraction):
                    numerator = value.numerator
                    denominator = value.denominator
                    if not (_INT64_MIN <= numerator <= _INT64_MAX):
                        raise PanelNotShareableError(
                            f"the panel column {name!r} at row {row_index}, asset {asset_index} "
                            f"has numerator {numerator}, outside signed 64-bit "
                            f"[{_INT64_MIN}, {_INT64_MAX}]; the shared representation cannot carry "
                            "it exactly and no approximation is made"
                        )
                    if not (0 < denominator <= _INT64_MAX):
                        raise PanelNotShareableError(
                            f"the panel column {name!r} at row {row_index}, asset {asset_index} "
                            f"has denominator {denominator}, outside (0, {_INT64_MAX}]; the shared "
                            "representation cannot carry it exactly and no approximation is made"
                        )
                    max_numerator = max(max_numerator, abs(numerator))
                    max_denominator = max(max_denominator, denominator)
        summaries.append(
            ColumnFitSummary(
                name=name,
                kind=kind,
                cells=cells,
                missing=missing,
                max_numerator_abs=None if kind == BOOL_KIND else max_numerator,
                max_denominator=None if kind == BOOL_KIND else max_denominator,
            )
        )
    report = Int64FitReport(row_count=row_count, asset_count=asset_count, columns=tuple(summaries))
    if not report.fits:  # pragma: no cover - every out-of-range cell already raised above
        raise PanelNotShareableError(
            "a panel value does not fit the shared int64 representation; the panel is refused, "
            "never approximated"
        )
    return report


class SharedPanel:
    """The parent's shared panel: one block, its ref, and its lifetime.

    Create it once per campaign (or once per direct pipeline call) and pass its :attr:`ref` to the
    evaluator. Close it in a ``finally``; closing unlinks the block.
    """

    def __init__(self, block: shared_memory.SharedMemory, ref: SharedPanelRef) -> None:
        self._block = block
        self._ref = ref
        self._closed = False

    @property
    def ref(self) -> SharedPanelRef:
        """The picklable reference a worker attaches by."""
        return self._ref

    @classmethod
    def from_build(cls, build: PanelBuild, *, report: Int64FitReport | None = None) -> SharedPanel:
        """Publish one built panel exactly (the builder remains the only producer).

        Args:
            build: the panel the serial path would evaluate (``build_decision_panel`` or its
                versioned cache).
            report: an already-taken fit scan (the campaign's own evidence); ``None`` scans here.

        Raises:
            PanelNotShareableError: a cell cannot be represented exactly (see
                :func:`scan_int64_fit`).
        """
        measured = report if report is not None else scan_int64_fit(build)
        panel = build.panel
        columns = tuple((summary.name, summary.kind) for summary in measured.columns)
        declared = tuple(name for name, _rows in panel.columns)
        if tuple(summary.name for summary in measured.columns) != declared:
            raise PanelNotShareableError(
                f"the fit scan names {tuple(summary.name for summary in measured.columns)}, the "
                f"panel declares {declared}"
            )
        layouts, size = _layout(columns, len(build.days), len(panel.assets))
        block = shared_memory.SharedMemory(create=True, size=size)
        ref = SharedPanelRef(
            name=block.name,
            size=size,
            decisions=tuple(panel.decisions),
            days=tuple(build.days),
            assets=tuple(panel.assets),
            layout=layouts,
            reason_codes=REASON_CODES,
            row_count=len(build.days),
            asset_count=len(panel.assets),
        )
        try:
            _encode(block, ref, panel.columns)
        except BaseException:
            block.close()
            block.unlink()
            raise
        return cls(block, ref)

    def close(self) -> None:
        """Close and unlink the block (idempotent)."""
        if self._closed:
            return
        self._closed = True
        self._block.close()
        # the resource tracker may already have unlinked the block at interpreter exit
        with contextlib.suppress(FileNotFoundError):
            self._block.unlink()

    def __enter__(self) -> SharedPanel:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def _buffer(block: shared_memory.SharedMemory) -> memoryview:
    """The block's buffer, refused rather than assumed.

    Raises:
        PanelNotShareableError: the block exposes no buffer (a closed or foreign block).
    """
    buffer = block.buf
    if buffer is None:  # pragma: no cover - a created block always exposes one
        raise PanelNotShareableError("the shared panel block exposes no buffer")
    return buffer


def _encode(
    block: shared_memory.SharedMemory,
    ref: SharedPanelRef,
    columns: Sequence[tuple[str, Sequence[Sequence[Value]]]],
) -> None:
    """Write every cell into the block under the declared layout (exact values only)."""
    raw = _buffer(block)
    u8 = raw.cast("B")
    q = raw.cast("q")
    asset_count = ref.asset_count
    for name, rows in columns:
        layout = ref.column(name)
        for row_index, row in enumerate(rows):
            base = row_index * asset_count
            for asset_index, value in enumerate(row):
                index = base + asset_index
                if isinstance(value, Missing):
                    reason = value.reason
                    if not isinstance(reason, MissingReason):  # pragma: no cover - scanned above
                        raise PanelNotShareableError(
                            f"{name!r} carries the marker {reason!r}, not a reason code"
                        )
                    u8[layout.present_offset + index] = 0
                    u8[layout.reason_offset + index] = _REASON_INDEX[str(reason)]
                    continue
                u8[layout.present_offset + index] = 1
                u8[layout.reason_offset + index] = 0
                if isinstance(value, bool):
                    u8[layout.value_offset + index] = 1 if value else 0
                    continue
                if not isinstance(value, Fraction):  # pragma: no cover - scanned above
                    raise PanelNotShareableError(
                        f"{name!r} carries {type(value).__name__}; never coerced"
                    )
                if layout.denominator_offset < 0:  # pragma: no cover - the kind scan agrees
                    raise PanelNotShareableError(
                        f"{name!r} is a Boolean column carrying a rational"
                    )
                q[layout.value_offset // 8 + index] = value.numerator
                q[layout.denominator_offset // 8 + index] = value.denominator


class SharedPanelView(Panel):
    """A read-only slice of a shared panel, accepted by the reference engine as a ``Panel``.

    Rows ``[first_row, last_row)`` of the parent panel are exposed; every read materialises the
    exact value the parent held. ``ret_1d`` is derived from ``close`` on demand, exactly as
    ``dsl.library.Panel.field_values`` does (the stored column is never read by the engine). The
    slice must start at least one row before the earliest row any expression can read (the
    parent's chunk plan guarantees it), so the derived return at every read row has its previous
    close inside the slice.
    """

    #: Materialised column rows for this slice, by field id (``ret_1d`` is derived, not stored).
    _slice_values: dict[str, tuple[tuple[Value, ...], ...]]
    _block: shared_memory.SharedMemory
    _ref: SharedPanelRef
    _first_row: int
    _last_row: int
    _u8: memoryview
    _q: memoryview

    def __init__(self, ref: SharedPanelRef, *, first_row: int, last_row: int) -> None:
        if not (0 <= first_row < last_row <= ref.row_count):
            raise ValueError(
                f"a shared view needs 0 <= first_row < last_row <= {ref.row_count}, got "
                f"[{first_row}, {last_row})"
            )
        block = shared_memory.SharedMemory(name=ref.name)
        buffer = _buffer(block)
        object.__setattr__(self, "_block", block)
        object.__setattr__(self, "_ref", ref)
        object.__setattr__(self, "_first_row", first_row)
        object.__setattr__(self, "_last_row", last_row)
        object.__setattr__(self, "_u8", buffer.cast("B"))
        object.__setattr__(self, "_q", buffer.cast("q"))
        object.__setattr__(self, "_slice_values", {})
        object.__setattr__(self, "decisions", tuple(ref.decisions[first_row:last_row]))
        object.__setattr__(self, "assets", tuple(ref.assets))
        # ``dsl.library.table_of`` reads the raw ``columns`` table rather than ``field_values``;
        # the only field the engine asks it for is ``eligible`` (the cross-sectional universe), so
        # the view exposes that one column and serves every other field lazily through
        # ``field_values``. Materialising the whole panel here would defeat the memory model.
        if any(column.name == "eligible" for column in ref.layout):
            object.__setattr__(self, "columns", (("eligible", self.field_values("eligible")),))
        else:
            object.__setattr__(self, "columns", ())
        object.__setattr__(self, "_derived", {})
        object.__setattr__(self, "_windows", {})

    @property
    def row_count(self) -> int:
        """The number of rows this slice exposes."""
        return self._last_row - self._first_row

    def _cell(self, layout: ColumnLayout, local_row: int, asset_index: int) -> Value:
        """One cell at a local row and asset index (the global row is ``first_row + local_row``)."""
        ref = self._ref
        index = (self._first_row + local_row) * ref.asset_count + asset_index
        if self._u8[layout.present_offset + index] == 0:
            reason_index = int(self._u8[layout.reason_offset + index])
            if reason_index == 0 or reason_index > len(ref.reason_codes):
                raise ValueError(
                    f"the shared panel carries reason index {reason_index} for the column "
                    f"{layout.name!r}; the declared table has {len(ref.reason_codes)} codes"
                )
            return Missing(MissingReason(ref.reason_codes[reason_index - 1]))
        if layout.kind == BOOL_KIND:
            return int(self._u8[layout.value_offset + index]) != 0
        numerator = int(self._q[layout.value_offset // 8 + index])
        denominator = int(self._q[layout.denominator_offset // 8 + index])
        return Fraction(numerator, denominator)

    def column(self, field_id: str, decision_index: int) -> tuple[Value, ...]:
        """One column of one local row (see :meth:`Panel.column`)."""
        if decision_index < 0 or decision_index >= self.n_decisions:
            raise IndexError(decision_index)
        return self.field_values(field_id)[decision_index]

    def field_values(self, field_id: str) -> tuple[tuple[Value, ...], ...]:
        """A field's rows over this slice (``ret_1d`` derived from ``close``, as the panel does)."""
        if field_id == "ret_1d":
            derived = self._derived.get("ret_1d")
            if derived is None:
                derived = derive_returns(self.close_rows())
                self._derived["ret_1d"] = derived
            return derived
        cached = self._slice_values.get(field_id)
        if cached is not None:
            return cached
        layout = self._ref.column(field_id)
        rows = tuple(
            tuple(
                self._cell(layout, row_index, asset_index)
                for asset_index in range(len(self.assets))
            )
            for row_index in range(self.row_count)
        )
        self._slice_values[field_id] = rows
        return rows

    def close_rows(self) -> tuple[tuple[Value, ...], ...]:
        """The ``close`` rows of this slice (see :meth:`Panel.close_rows`)."""
        return self.field_values("close")

    def close(self) -> None:
        """Release the memoryviews and close this process's attachment (not the block)."""
        self._u8.release()
        self._q.release()
        self._block.close()

    def __enter__(self) -> SharedPanelView:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


@dataclass(frozen=True, slots=True)
class DayChunk:
    """One contiguous panel-row chunk: rows ``[start, stop)`` read from ``[read_start, stop)``."""

    index: int
    start: int
    stop: int
    read_start: int

    @property
    def warmup_rows(self) -> int:
        """The rows evaluated before ``start`` and discarded (the lookback window)."""
        return self.start - self.read_start


def plan_chunks(row_count: int, chunks: int, lookback_days: int) -> tuple[DayChunk, ...]:
    """Split ``row_count`` panel rows into ``min(chunks, row_count)`` contiguous chunks.

    The split is the declared rule: ``base = row_count // count`` and the first
    ``row_count % count`` chunks carry one extra row. Every chunk reads ``lookback_days + 1`` rows
    before its start (clipped at row 0); the extra row is the derived-return guard: the earliest
    row an expression can read is ``start - lookback_days``, whose ``ret_1d`` needs its previous
    close.

    Raises:
        ValueError: fewer than one row, fewer than one chunk, or a negative lookback.
    """
    if row_count < 1:
        raise ValueError("a chunk plan needs at least one row")
    if chunks < 1:
        raise ValueError("a chunk plan needs at least one chunk")
    if lookback_days < 0:
        raise ValueError("a lookback is never negative")
    count = min(chunks, row_count)
    base, remainder = divmod(row_count, count)
    plan: list[DayChunk] = []
    start = 0
    warmup = lookback_days + 1
    for index in range(count):
        stop = start + base + (1 if index < remainder else 0)
        read_start = max(0, start - warmup)
        plan.append(DayChunk(index=index, start=start, stop=stop, read_start=read_start))
        start = stop
    return tuple(plan)


@dataclass(frozen=True, slots=True)
class ScoreChunkTask:
    """One worker's task: the panel ref, the expressions, the declared values and one chunk."""

    ref: SharedPanelRef
    chunk: DayChunk
    score: Expr | None
    mask: Expr | None
    operand: Expr | None
    parameters: tuple[tuple[str, Fraction], ...]


@dataclass(frozen=True, slots=True)
class ScoreChunk:
    """One worker's result: rows ``[chunk.start, chunk.stop)`` of each evaluated array."""

    score: tuple[tuple[Value, ...], ...] | None
    mask: tuple[tuple[Value, ...], ...] | None
    operand: tuple[tuple[Value, ...], ...] | None


def _evaluate_chunk(task: ScoreChunkTask) -> ScoreChunk:
    """Evaluate one chunk's expressions against the shared panel and return its own rows."""
    parameters: Mapping[str, Fraction] = dict(task.parameters)
    view = SharedPanelView(task.ref, first_row=task.chunk.read_start, last_row=task.chunk.stop)
    try:
        warmup = task.chunk.warmup_rows
        score = (
            None if task.score is None else evaluate_all(task.score, view, parameters=parameters)
        )
        mask = None if task.mask is None else evaluate_all(task.mask, view, parameters=parameters)
        operand = (
            None
            if task.operand is None
            else evaluate_all(task.operand, view, parameters=parameters)
        )
        return ScoreChunk(
            score=None if score is None else score[warmup:],
            mask=None if mask is None else mask[warmup:],
            operand=None if operand is None else operand[warmup:],
        )
    finally:
        view.close()


def chunked_score_rows(
    *,
    ref: SharedPanelRef,
    chunks: int,
    lookback_days: int,
    score: Expr | None,
    mask: Expr | None,
    operand: Expr | None,
    parameters: Mapping[str, Fraction] | None,
) -> ScoreChunk:
    """Evaluate one chunked array set and concatenate the workers' rows in chunk order.

    ``chunks == 1`` runs in this process (the caller should use the serial ``score_rows`` there);
    ``chunks >= 2`` uses a spawned pool with one task per chunk, so no Python-object panel heap is
    inherited. Values, per-row operation order and concatenation order are those of the serial
    engine.

    Raises:
        ValueError: the panel geometry and the chunk count disagree, or the chunk plan is invalid.
    """
    plan = plan_chunks(ref.row_count, chunks, lookback_days)
    pair_items = () if parameters is None else tuple(parameters.items())
    tasks = tuple(
        ScoreChunkTask(
            ref=ref,
            chunk=chunk,
            score=score,
            mask=mask,
            operand=operand,
            parameters=pair_items,
        )
        for chunk in plan
    )
    results: tuple[ScoreChunk, ...]
    if len(tasks) == 1:
        results = (_evaluate_chunk(tasks[0]),)
    else:
        context = multiprocessing.get_context("spawn")
        with context.Pool(processes=len(tasks)) as pool:
            results = tuple(pool.map(_evaluate_chunk, tasks, chunksize=1))
    return ScoreChunk(
        score=_concatenate(tuple(result.score for result in results)),
        mask=_concatenate(tuple(result.mask for result in results)),
        operand=_concatenate(tuple(result.operand for result in results)),
    )


def _concatenate(
    arrays: Sequence[tuple[tuple[Value, ...], ...] | None],
) -> tuple[tuple[Value, ...], ...] | None:
    """Concatenate chunk arrays in order; ``None`` when every chunk produced none."""
    rows: list[tuple[Value, ...]] = []
    present = False
    for array in arrays:
        if array is None:
            continue
        present = True
        rows.extend(array)
    return tuple(rows) if present else None


def attach_view(ref: SharedPanelRef, *, first_row: int, last_row: int) -> SharedPanelView:
    """Attach a view (a named helper for callers that only hold the ref)."""
    return SharedPanelView(ref, first_row=first_row, last_row=last_row)
