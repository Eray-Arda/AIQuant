"""The measured partition lock (C0b; PD30; [G p.21]).

[G p.21]: "Lock the market-data cutoff and determine the first date meeting the coverage rules."
PD30 ties that lock to **measured** coverage: "the market-data cutoff = the last date meeting
PB1's coverage rules (target 2026-09-30); the first discovery date is the first date meeting the
coverage rules; if the measured panel cannot support the partition, the controller re-locks before
any search and records the deviation". This module measures that lock from the committed PB1
**source-by-instrument matrix** (``reports/pb1/source_by_instrument.json``;
``pb1_source_by_instrument_v1``, one row per ``(feed, symbol, kind)`` with
``first_period``/``last_period``/``missing_periods``) and
produces the three spec-leaf values C0b fills: ``partition.first_discovery_date``,
``partition.market_data_cutoff`` and ``partition.coverage_digest``.

The reading of "PB1's coverage rules" (recorded in ``specs/c0b_design.md`` C0b-2, because neither
[G] nor the plan defines the phrase): the lock is measured on the three required daily-bar feeds
``um_klines`` (bars), ``um_mark_price_klines`` (marks) and ``um_funding_rate`` (funding) — the
feeds PB2's PD26 coverage flags and PB5's bars/marks/settlements consume; ``spot_klines`` is the
[G p.13] carry-leg slice, not a panel feed. The matrix's own granularity is the month: a feed
covers a month iff a monthly row has that month inside ``[first_period, last_period]`` and not in
``missing_periods``; a month is a **panel month** iff every required feed covers it and at least
one instrument is covered by all three feeds in it. A date meets the coverage rules iff its month
is a panel month — the unclosed trailing month's daily slice never extends the cutoff.

Nothing here reads a clock, a network or a random source: the evidence digest is the matrix file's
own SHA-256, the projection digest is a pure function of the measured facts, and the refusals name
the input or the measured fact they refuse on.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

from aiquant.search.spec import SearchSpec

__all__ = [
    "DEFAULT_MATRIX_PATH",
    "MATRIX_SCHEMA",
    "MIN_HOLDOUT_RESERVE_MONTHS",
    "REQUIRED_FEEDS",
    "MatrixEvidence",
    "MatrixRow",
    "MonthCoverage",
    "PartitionLock",
    "PartitionLockError",
    "PartitionLockRefusal",
    "PartitionRequest",
    "RegionCoverage",
    "measure_partition_lock",
    "month_end",
    "month_key",
    "month_range",
    "month_start",
    "partition_request_from_spec",
]

DEFAULT_MATRIX_PATH: Final = Path("reports/pb1/source_by_instrument.json")
#: The matrix schema this reader understands (the adapter's own label).
MATRIX_SCHEMA: Final = "pb1_source_by_instrument_v1"
#: The three required daily-bar feeds (C0b-2; PB2 PD26; PB5 bars/marks/settlements).
REQUIRED_FEEDS: Final[tuple[str, ...]] = ("um_klines", "um_mark_price_klines", "um_funding_rate")
#: [G p.21]'s "final 12-18 months or more as historical holdout" reserve floor (S5).
MIN_HOLDOUT_RESERVE_MONTHS: Final = 12
_MONTH_RE: Final = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class PartitionLockRefusal(StrEnum):
    """The named refusals of the partition lock (``specs/c0b_design.md`` §5)."""

    MATRIX_MISSING = "MATRIX_MISSING"
    MATRIX_SCHEMA_UNSUPPORTED = "MATRIX_SCHEMA_UNSUPPORTED"
    REQUIRED_FEED_MISSING = "REQUIRED_FEED_MISSING"
    NO_PANEL_MONTH = "NO_PANEL_MONTH"
    PARTITION_REQUEST_INVALID = "PARTITION_REQUEST_INVALID"
    DISCOVERY_REGION_EMPTY = "DISCOVERY_REGION_EMPTY"
    PANEL_GAP_IN_PARTITION = "PANEL_GAP_IN_PARTITION"
    CUTOFF_BEFORE_PARTITION_END = "CUTOFF_BEFORE_PARTITION_END"
    DISCOVERY_BLOCKS_INSUFFICIENT = "DISCOVERY_BLOCKS_INSUFFICIENT"
    PARTITION_SPEC_UNRESOLVED = "PARTITION_SPEC_UNRESOLVED"


class PartitionLockError(ValueError):
    """A partition-lock refusal, carrying the code that names the boundary it refused at."""

    def __init__(self, message: str, code: PartitionLockRefusal) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


# --------------------------------------------------------------------------------------- months
def month_key(day: date) -> str:
    """The ``YYYY-MM`` key of a date."""
    return f"{day.year:04d}-{day.month:02d}"


def month_start(month: str) -> date:
    """The first day of a ``YYYY-MM`` month.

    Raises:
        PartitionLockError: the text is not a ``YYYY-MM`` month.
    """
    _require_month(month)
    year, _, number = month.partition("-")
    return date(int(year), int(number), 1)


def month_end(month: str) -> date:
    """The last day of a ``YYYY-MM`` month."""
    return month_start(_next_month(month)) - timedelta(days=1)


def month_range(first: str, last: str) -> tuple[str, ...]:
    """Every month from ``first`` to ``last`` inclusive, in order.

    Raises:
        PartitionLockError: either endpoint is not a month, or ``first > last``.
    """
    _require_month(first)
    _require_month(last)
    if first > last:
        raise PartitionLockError(
            f"the month range {first}..{last} is empty: the last month precedes the first",
            PartitionLockRefusal.PARTITION_REQUEST_INVALID,
        )
    months: list[str] = []
    current = first
    while True:
        months.append(current)
        if current == last:
            return tuple(months)
        current = _next_month(current)


def _next_month(month: str) -> str:
    _require_month(month)
    year, _, number = month.partition("-")
    month_number = int(number)
    if month_number == 12:
        return f"{int(year) + 1:04d}-01"
    return f"{int(year):04d}-{month_number + 1:02d}"


def _require_month(month: str) -> None:
    """Refuse a non-month; the code names the *request* path — no matrix is in play here.

    The matrix reader pre-validates every period with ``_MONTH_RE`` itself, so this helper's
    callers are the request/math paths (a date argument is request-shaped input); a failure here
    is a partition-request defect, never a matrix-schema one.
    """
    if not isinstance(month, str) or _MONTH_RE.fullmatch(month) is None:
        raise PartitionLockError(
            f"{month!r} is not a YYYY-MM month",
            PartitionLockRefusal.PARTITION_REQUEST_INVALID,
        )


def _month_count(first: str, last: str) -> int:
    """The number of months in ``first..last`` inclusive (endpoints validated by the caller)."""
    return (int(last[:4]) - int(first[:4])) * 12 + int(last[5:]) - int(first[5:]) + 1


# --------------------------------------------------------------------------------- the request
@dataclass(frozen=True, slots=True)
class PartitionRequest:
    """The frozen partition the lock is measured against (PD30 dates; PD32's block rule).

    The dates are the [G p.21] illustrative partition as frozen by PD30 (controller-frozen, user
    review pending). The lock never changes them: it measures whether the panel supports them, and
    PD30's remedy for a panel that cannot is a controller re-lock *before any search*, never a
    silent holdout shrink.
    """

    discovery_end: date
    validation_start: date
    validation_end: date
    holdout_start: date
    holdout_end: date
    min_blocks: int
    block_months: int

    def check(self) -> None:
        """Refuse an unordered/empty request or a holdout reserve below the [G p.21] floor.

        Raises:
            PartitionLockError: ``PARTITION_REQUEST_INVALID``.
        """
        pairs = (
            ("discovery_end", self.discovery_end),
            ("validation_start", self.validation_start),
            ("validation_end", self.validation_end),
            ("holdout_start", self.holdout_start),
            ("holdout_end", self.holdout_end),
        )
        for (earlier_name, earlier), (later_name, later) in pairwise(pairs):
            if later <= earlier:
                raise PartitionLockError(
                    f"the frozen partition is not ordered: {later_name} ({later.isoformat()}) is "
                    f"not after {earlier_name} ({earlier.isoformat()})",
                    PartitionLockRefusal.PARTITION_REQUEST_INVALID,
                )
        if self.min_blocks < 1 or self.block_months < 1:
            raise PartitionLockError(
                f"the walk-forward rule needs positive counts, got min_blocks={self.min_blocks} "
                f"block_months={self.block_months} (walk_forward.*; PD32)",
                PartitionLockRefusal.PARTITION_REQUEST_INVALID,
            )
        reserve = _month_count(month_key(self.holdout_start), month_key(self.holdout_end))
        if reserve < MIN_HOLDOUT_RESERVE_MONTHS:
            raise PartitionLockError(
                f"the frozen holdout {self.holdout_start.isoformat()}.."
                f"{self.holdout_end.isoformat()} reserves {reserve} months, below the "
                f"[G p.21] 12-18-month reserve floor "
                f"({MIN_HOLDOUT_RESERVE_MONTHS} months; S5)",
                PartitionLockRefusal.PARTITION_REQUEST_INVALID,
            )


_SPEC_REQUEST_PATHS: Final[tuple[tuple[str, str], ...]] = (
    ("discovery_end", "partition.discovery_end"),
    ("validation_start", "partition.validation_start"),
    ("validation_end", "partition.validation_end"),
    ("holdout_start", "partition.holdout_start"),
    ("holdout_end", "partition.holdout_end"),
)


def _spec_date(spec: SearchSpec, path: str) -> date:
    try:
        raw = spec.value(path)
    except KeyError:
        raise PartitionLockError(
            f"{path} carries no value: the lock is measured against the frozen partition dates "
            f"(PD30; [G p.21]) and never against an invented one",
            PartitionLockRefusal.PARTITION_SPEC_UNRESOLVED,
        ) from None
    try:
        return date.fromisoformat(str(raw))
    except ValueError:
        raise PartitionLockError(
            f"{path} is {raw!r}, not an ISO date",
            PartitionLockRefusal.PARTITION_SPEC_UNRESOLVED,
        ) from None


def partition_request_from_spec(spec: SearchSpec) -> PartitionRequest:
    """The frozen partition request read from the spec's leaves (PD30, PD32).

    Reads ``partition.discovery_end|validation_start|validation_end|holdout_start|holdout_end`` and
    ``walk_forward.min_non_overlapping_test_blocks|test_block_months``; every leaf is required (a
    campaign-read spec never guesses a boundary).

    Raises:
        PartitionLockError: ``PARTITION_SPEC_UNRESOLVED`` when a leaf is missing or unresolved.
    """
    fields = {name: _spec_date(spec, path) for name, path in _SPEC_REQUEST_PATHS}
    blocks: dict[str, int] = {}
    for name, path in (
        ("min_blocks", "walk_forward.min_non_overlapping_test_blocks"),
        ("block_months", "walk_forward.test_block_months"),
    ):
        try:
            raw = spec.value(path)
        except KeyError:
            raise PartitionLockError(
                f"{path} carries no value: the discovery-region block rule is read from the spec "
                f"([G p.22]; PD32)",
                PartitionLockRefusal.PARTITION_SPEC_UNRESOLVED,
            ) from None
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise PartitionLockError(
                f"{path} is {raw!r}, not an int: the discovery-region block rule is read from the "
                "spec ([G p.22]; PD32)",
                PartitionLockRefusal.PARTITION_SPEC_UNRESOLVED,
            )
        blocks[name] = raw
    request = PartitionRequest(
        discovery_end=fields["discovery_end"],
        validation_start=fields["validation_start"],
        validation_end=fields["validation_end"],
        holdout_start=fields["holdout_start"],
        holdout_end=fields["holdout_end"],
        min_blocks=blocks["min_blocks"],
        block_months=blocks["block_months"],
    )
    request.check()
    return request


# --------------------------------------------------------------------------------- the evidence
@dataclass(frozen=True, slots=True)
class MatrixRow:
    """One matrix instrument row (the fields the coverage rules read)."""

    feed: str
    symbol: str
    kind: str
    first_period: str | None
    last_period: str | None
    missing_periods: frozenset[str]
    files: int


@dataclass(frozen=True, slots=True)
class MatrixEvidence:
    """The validated matrix: its rows, its path and its file digest."""

    path: str
    sha256: str
    rows: tuple[MatrixRow, ...]
    daily_rows: tuple[Mapping[str, Any], ...]


def file_sha256(path: Path | str) -> str:
    """SHA-256 (hex) of a file's bytes."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _is_month(text: object) -> bool:
    return isinstance(text, str) and _MONTH_RE.fullmatch(text) is not None


def read_matrix(path: Path | str = DEFAULT_MATRIX_PATH) -> MatrixEvidence:
    """Read and validate the PB1 source-by-instrument matrix.

    Raises:
        PartitionLockError: ``MATRIX_MISSING`` (absent/unreadable/not JSON),
            ``MATRIX_SCHEMA_UNSUPPORTED`` (wrong schema label, malformed row, duplicate row).
    """
    target = Path(path)
    if not target.is_file():
        raise PartitionLockError(
            f"{target}: the PB1 source-by-instrument matrix is missing; the partition lock is "
            "measured from it and never from a guess (PD30; [G p.21])",
            PartitionLockRefusal.MATRIX_MISSING,
        )
    try:
        document: Any = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PartitionLockError(
            f"{target}: the PB1 matrix is unreadable ({exc})",
            PartitionLockRefusal.MATRIX_MISSING,
        ) from None
    if not isinstance(document, Mapping) or document.get("schema") != MATRIX_SCHEMA:
        raise PartitionLockError(
            f"{target}: the document is not a {MATRIX_SCHEMA} matrix (schema "
            f"{document.get('schema') if isinstance(document, Mapping) else type(document)!r})",
            PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
        )
    instruments = document.get("instruments")
    if not isinstance(instruments, list) or not instruments:
        raise PartitionLockError(
            f"{target}: the matrix carries no instruments list",
            PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
        )
    rows: list[MatrixRow] = []
    daily: list[Mapping[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in instruments:
        if not isinstance(raw, Mapping):
            raise PartitionLockError(
                f"{target}: an instrument row is {type(raw).__name__}, not a mapping",
                PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
            )
        feed = raw.get("feed")
        symbol = raw.get("symbol")
        kind = raw.get("kind")
        if not (isinstance(feed, str) and isinstance(symbol, str) and isinstance(kind, str)):
            raise PartitionLockError(
                f"{target}: an instrument row lacks feed/symbol/kind ({raw!r})",
                PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
            )
        key = (feed, symbol, kind)
        if key in seen:
            raise PartitionLockError(
                f"{target}: duplicate matrix row {key}",
                PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
            )
        seen.add(key)
        if kind != "monthly":
            daily.append(raw)
            continue
        first_period = raw.get("first_period")
        last_period = raw.get("last_period")
        missing = raw.get("missing_periods") or []
        if not (isinstance(missing, list) and all(_is_month(item) for item in missing)):
            raise PartitionLockError(
                f"{target}: {feed}/{symbol} missing_periods is not a list of YYYY-MM months",
                PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
            )
        if first_period is not None and not _is_month(first_period):
            raise PartitionLockError(
                f"{target}: {feed}/{symbol} first_period {first_period!r} is not a YYYY-MM month",
                PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
            )
        if last_period is not None and not _is_month(last_period):
            raise PartitionLockError(
                f"{target}: {feed}/{symbol} last_period {last_period!r} is not a YYYY-MM month",
                PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
            )
        raw_files = raw.get("files")
        if raw_files is None:
            files = 0
        elif isinstance(raw_files, bool) or not isinstance(raw_files, int):
            raise PartitionLockError(
                f"{target}: {feed}/{symbol} files={raw_files!r} is not an int",
                PartitionLockRefusal.MATRIX_SCHEMA_UNSUPPORTED,
            )
        else:
            files = raw_files
        rows.append(
            MatrixRow(
                feed=feed,
                symbol=symbol,
                kind=kind,
                first_period=first_period,
                last_period=last_period,
                missing_periods=frozenset(missing),
                files=files,
            )
        )
    return MatrixEvidence(
        path=str(target), sha256=file_sha256(target), rows=tuple(rows), daily_rows=tuple(daily)
    )


def _feed_symbol_months(row: MatrixRow) -> tuple[str, ...]:
    """The months a monthly row covers (inside its span, minus its declared missing months)."""
    if row.first_period is None or row.last_period is None:
        return ()
    return tuple(
        month
        for month in month_range(row.first_period, row.last_period)
        if month not in row.missing_periods
    )


def month_coverage(rows: Sequence[MatrixRow]) -> tuple[MonthCoverage, ...]:
    """The per-month panel coverage measured from the matrix rows (C0b-2)."""
    by_feed: dict[str, dict[str, set[str]]] = {feed: {} for feed in REQUIRED_FEEDS}
    for row in rows:
        if row.feed not in by_feed:
            continue
        for month in _feed_symbol_months(row):
            by_feed[row.feed].setdefault(month, set()).add(row.symbol)
    months = sorted({month for symbols in by_feed.values() for month in symbols})
    coverage: list[MonthCoverage] = []
    for month in months:
        counts = {feed: len(by_feed[feed].get(month, ())) for feed in REQUIRED_FEEDS}
        if all(counts[feed] > 0 for feed in REQUIRED_FEEDS):
            joint = set.intersection(*(by_feed[feed].get(month, set()) for feed in REQUIRED_FEEDS))
        else:
            joint = set()
        coverage.append(
            MonthCoverage(month=month, instruments_by_feed=counts, jointly_covered=len(joint))
        )
    return tuple(coverage)


@dataclass(frozen=True, slots=True)
class MonthCoverage:
    """One month's measured coverage: per-feed instrument counts and the joint count."""

    month: str
    instruments_by_feed: Mapping[str, int]
    jointly_covered: int

    @property
    def is_panel_month(self) -> bool:
        """A panel month: every required feed covers it and a joint instrument exists (C0b-2)."""
        return all(self.instruments_by_feed.get(feed, 0) > 0 for feed in REQUIRED_FEEDS) and (
            self.jointly_covered > 0
        )

    def as_mapping(self) -> Mapping[str, object]:
        """The JSON-safe evidence row (deterministic key order)."""
        return {
            "month": self.month,
            "jointly_covered": self.jointly_covered,
            "instruments_by_feed": {
                feed: self.instruments_by_feed.get(feed, 0) for feed in REQUIRED_FEEDS
            },
        }


@dataclass(frozen=True, slots=True)
class RegionCoverage:
    """The measured coverage facts of one frozen region (discovery/validation/holdout)."""

    name: str
    start: date
    end: date
    days: int
    months: int
    panel_months: int
    min_joint: int
    median_joint: str
    max_joint: int

    def as_mapping(self) -> Mapping[str, object]:
        """The JSON-safe region facts."""
        return {
            "name": self.name,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "days": self.days,
            "months": self.months,
            "panel_months": self.panel_months,
            "joint_instruments": {
                "min": self.min_joint,
                "median": self.median_joint,
                "max": self.max_joint,
            },
        }


def _median_text(values: Sequence[int]) -> str:
    """The exact median of integers as a string (``a/b`` when the count is even; never a float)."""
    ordered = sorted(values)
    if not ordered:
        return "none"
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return str(ordered[middle])
    total = ordered[middle - 1] + ordered[middle]
    if total % 2 == 0:
        return str(total // 2)
    return f"{total}/2"


def _region_coverage(
    name: str,
    start: date,
    end: date,
    by_month: Mapping[str, MonthCoverage],
) -> RegionCoverage:
    months = month_range(month_key(start), month_key(end))
    panel = [
        by_month[month] for month in months if month in by_month and by_month[month].is_panel_month
    ]
    joints = [row.jointly_covered for row in panel]
    return RegionCoverage(
        name=name,
        start=start,
        end=end,
        days=(end - start).days + 1,
        months=len(months),
        panel_months=len(panel),
        min_joint=min(joints) if joints else 0,
        median_joint=_median_text(joints),
        max_joint=max(joints) if joints else 0,
    )


def _projection(
    evidence: MatrixEvidence, coverage: Sequence[MonthCoverage], request: PartitionRequest
) -> Mapping[str, object]:
    """The partition-evidence projection the lock's secondary digest covers (C0b-4)."""
    return {
        "schema": "c0b_partition_evidence_projection_v1",
        "matrix": {"path": evidence.path, "sha256": evidence.sha256},
        "required_feeds": list(REQUIRED_FEEDS),
        "frozen_partition": {
            "discovery_end": request.discovery_end.isoformat(),
            "validation_start": request.validation_start.isoformat(),
            "validation_end": request.validation_end.isoformat(),
            "holdout_start": request.holdout_start.isoformat(),
            "holdout_end": request.holdout_end.isoformat(),
        },
        "months": [row.as_mapping() for row in coverage],
    }


def _canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


@dataclass(frozen=True, slots=True)
class PartitionLock:
    """The measured partition lock: the three dates' facts, the regions and the coverage evidence.

    ``fills()`` returns exactly the three spec-leaf values C0b writes (C0b-1).
    """

    first_discovery_date: date
    market_data_cutoff: date
    regions: tuple[RegionCoverage, ...]
    matrix_path: str
    matrix_sha256: str
    evidence_projection_sha256: str
    panel_months: int
    discovery_blocks: int
    months: tuple[MonthCoverage, ...]
    unclosed_month_slice: Mapping[str, object] | None

    def region(self, name: str) -> RegionCoverage:
        """One region's facts.

        Raises:
            KeyError: no such region.
        """
        for row in self.regions:
            if row.name == name:
                return row
        raise KeyError(name)

    def fills(self) -> Mapping[str, str]:
        """The three partition leaf values (C0b-1): ISO dates and the matrix file digest."""
        return {
            "partition.first_discovery_date": self.first_discovery_date.isoformat(),
            "partition.market_data_cutoff": self.market_data_cutoff.isoformat(),
            "partition.coverage_digest": self.matrix_sha256,
        }

    def as_mapping(self) -> Mapping[str, object]:
        """The measured lock as the artifact body (deterministic)."""
        return {
            "schema": "c0b_partition_lock_v1",
            "method": (
                "PD30 coverage rules as read in specs/c0b_design.md C0b-2: a date meets the rules "
                "iff its month is covered by every required daily-bar feed (um_klines, "
                "um_mark_price_klines, um_funding_rate) and at least one instrument is jointly "
                "covered in it; non-monthly rows (the unclosed trailing month's daily slice) never "
                "extend the cutoff"
            ),
            "first_discovery_date": self.first_discovery_date.isoformat(),
            "market_data_cutoff": self.market_data_cutoff.isoformat(),
            "panel_months": self.panel_months,
            "discovery_blocks": self.discovery_blocks,
            "regions": [row.as_mapping() for row in self.regions],
            "coverage_evidence": {
                "matrix_path": self.matrix_path,
                "matrix_sha256": self.matrix_sha256,
                "projection_schema": "c0b_partition_evidence_projection_v1",
                "evidence_projection_sha256": self.evidence_projection_sha256,
            },
            "unclosed_month_slice": dict(self.unclosed_month_slice)
            if self.unclosed_month_slice is not None
            else None,
            "months": [row.as_mapping() for row in self.months],
        }


def measure_lock(evidence: MatrixEvidence, *, request: PartitionRequest) -> PartitionLock:
    """Measure the lock from validated matrix evidence (pure; no file read).

    Raises:
        PartitionLockError: one of the refused conditions of C0b-3.
    """
    request.check()
    coverage = month_coverage(evidence.rows)
    by_month = {row.month: row for row in coverage}
    present_feeds = {row.feed for row in evidence.rows}
    for feed in REQUIRED_FEEDS:
        if feed not in present_feeds:
            raise PartitionLockError(
                f"{evidence.path}: the required feed {feed!r} carries no monthly row; the lock "
                "covers bars, marks and funding (C0b-2)",
                PartitionLockRefusal.REQUIRED_FEED_MISSING,
            )
    panel_months = [row.month for row in coverage if row.is_panel_month]
    if not panel_months:
        raise PartitionLockError(
            f"{evidence.path}: no month is jointly covered by {', '.join(REQUIRED_FEEDS)}; the "
            "panel has no measured coverage at all (PD30)",
            PartitionLockRefusal.NO_PANEL_MONTH,
        )
    first_month, last_month = panel_months[0], panel_months[-1]
    first_discovery = month_start(first_month)
    cutoff = month_end(last_month)
    if first_discovery > request.discovery_end:
        raise PartitionLockError(
            f"the panel's first covered date {first_discovery.isoformat()} falls after the frozen "
            f"discovery end {request.discovery_end.isoformat()}: there is no discovery region to "
            "lock (PD30)",
            PartitionLockRefusal.DISCOVERY_REGION_EMPTY,
        )
    if cutoff < request.holdout_end:
        raise PartitionLockError(
            f"the measured market-data cutoff {cutoff.isoformat()} precedes the frozen holdout "
            f"end {request.holdout_end.isoformat()}: the panel cannot support the frozen "
            "partition; the controller re-locks before any search and records the deviation "
            "(PD30), never a silent holdout shrink",
            PartitionLockRefusal.CUTOFF_BEFORE_PARTITION_END,
        )
    partition_months = month_range(first_month, month_key(request.holdout_end))
    holes = [
        month
        for month in partition_months
        if month not in by_month or not by_month[month].is_panel_month
    ]
    if holes:
        raise PartitionLockError(
            f"{len(holes)} month(s) inside the frozen partition are not panel months "
            f"(first: {holes[0]}): the panel cannot support the partition without a hole and PD30 "
            "re-locks before any search, recorded, never patched",
            PartitionLockRefusal.PANEL_GAP_IN_PARTITION,
        )
    blocks = (
        _month_count(month_key(first_discovery), month_key(request.discovery_end))
        // request.block_months
    )
    if blocks < request.min_blocks:
        raise PartitionLockError(
            f"the discovery region {first_discovery.isoformat()}.."
            f"{request.discovery_end.isoformat()} supports {blocks} non-overlapping "
            f"{request.block_months}-month test blocks, below the "
            f"frozen floor {request.min_blocks} ([G p.22]; PD32: the claim is reduced, never "
            "overlapping folds manufactured)",
            PartitionLockRefusal.DISCOVERY_BLOCKS_INSUFFICIENT,
        )
    regions = (
        _region_coverage("discovery", first_discovery, request.discovery_end, by_month),
        _region_coverage("validation", request.validation_start, request.validation_end, by_month),
        _region_coverage("holdout", request.holdout_start, request.holdout_end, by_month),
    )
    slice_span = _daily_slice(evidence.daily_rows)
    return PartitionLock(
        first_discovery_date=first_discovery,
        market_data_cutoff=cutoff,
        regions=regions,
        matrix_path=evidence.path,
        matrix_sha256=evidence.sha256,
        evidence_projection_sha256=hashlib.sha256(
            _canonical_json(_projection(evidence, coverage, request)).encode("ascii")
        ).hexdigest(),
        panel_months=len(panel_months),
        discovery_blocks=blocks,
        months=coverage,
        unclosed_month_slice=slice_span,
    )


def _daily_slice(daily_rows: Sequence[Mapping[str, Any]]) -> Mapping[str, object] | None:
    """The measured facts of the non-monthly (unclosed-month) rows, when the matrix carries any."""
    if not daily_rows:
        return None
    spans = [
        (str(row.get("first_period")), str(row.get("last_period")))
        for row in daily_rows
        if row.get("first_period") and row.get("last_period")
    ]
    if not spans:
        return None
    feeds = sorted({str(row.get("feed")) for row in daily_rows})
    return {
        "feeds": feeds,
        "rows": len(daily_rows),
        "first_day": min(span[0] for span in spans),
        "last_day": max(span[1] for span in spans),
        "note": (
            "the unclosed trailing month's daily slice: it never extends the market-data cutoff "
            "(a month is covered only when its archived month is, C0b-2)"
        ),
    }


def measure_partition_lock(
    matrix_path: Path | str = DEFAULT_MATRIX_PATH, *, request: PartitionRequest
) -> PartitionLock:
    """Read the matrix and measure the lock (the C0b entry point of this module).

    Raises:
        PartitionLockError: ``MATRIX_MISSING``/``MATRIX_SCHEMA_UNSUPPORTED`` or one of the
            measured refusals of C0b-3.
    """
    return measure_lock(read_matrix(matrix_path), request=request)
