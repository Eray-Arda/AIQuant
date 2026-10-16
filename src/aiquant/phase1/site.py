"""The P2 real-data site: the locked panel's M2 tables, its manifest and its region context.

Design: ``specs/p2_design.md`` sections 4, 8, 10 and 12. Authority: ``docs/plan_phase1.md`` P2
(FROZEN, D147); PD51 (region discipline); PD30 (the locked partition); PD2/PD23 (the derived daily
bar); PD45 ("eligibility is routed through the PB2 gate and published, never re-decided"); the C3
world contract (``aiquant.search.eval.world``, ``aiquant.nulls.tables``) and the C5 fit's own
readers (``aiquant.nulls.real_fit``).

The evaluator reads exactly five release tables (``RELEASE_FILES``) carrying the M2 headers of
``aiquant.nulls.tables``. This module builds **those five files from the frozen 0B releases**:
the
PB2 gate's published ledger, the PB5 klines manifest with its raw ``um_klines`` archives, the PB1
funding and mark manifests with their archives — over the **locked discovery region** only, and it
records what it read:

* the bars read the venue's **monthly archives and the daily entries that cover days the monthly
  archives omit** (`specs/p2_design.md` §17): the two kinds' hourly rows are merged per instrument
  by the row's own ``open_time``, the monthly archive winning every hour it carries and a daily
  entry filling only what it lacks;
* every archive's bytes are re-hashed against its manifest ``sha256`` before it is parsed (the C5
  fit's rule; a mismatch is a typed refusal, never a best-effort parse);
* every value is exact: vendor decimal literals become ``Fraction`` once
  (``universe_audit.exact_from_float``, D53), prices are published at 12 significant digits
  (``render_12_significant``) and volumes/rates as exact rationals (``render_fraction``), the same
  rendering rules the certified C5 worlds use;
* missing is never zero: a ledger row with no computable median is dropped from the table **with its
  reason counted**, an unusable day carries its own ``[G p.7]`` reason code, and a settlement whose
  mark the venue's tape does not carry is skipped **and recorded** (the class-13 decision), never
  valued at a guess;
* the tables' day grid is the region's **calendar**, so the evaluator's carried-book
  valuation always resolves; a span day with no bar at all is a typed refusal rather
  than a silent gap.

The synthetic real-shaped mode (:func:`synthetic_sources`) generates a tiny input set in the
**real file shapes** (gzipped PB2 ledger lines, PB1-shaped manifests, zipped headerless kline
CSVs and headered funding CSVs) under a caller-given directory and builds it through the *same*
:func:`build_panel_tables`: the tests exercise the real reader without reading ``data/``, and
``--mode dry-run`` exercises it without touching the real panel.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from enum import StrEnum
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from aiquant.adapters.binance_archive import (
    Feed,
    KlineRow,
    parse_funding_csv,
    parse_kline_csv,
)
from aiquant.adapters.binance_archive import (
    FundingRow as ArchivedFundingRow,
)
from aiquant.crypto.eligibility import CryptoBar
from aiquant.crypto.spec import load_frozen_crypto_spec
from aiquant.crypto.universe_audit import (
    _raw_file_for_snapshot,
    daily_bars_for_rows,
    exact_from_float,
)
from aiquant.holdout.seal import AccessContext, Region, RegionCalendar, Store, require_in_region
from aiquant.nulls.manifest import (
    DesignRole,
    WorldManifest,
    design_index,
    make_manifest,
    world_index,
)
from aiquant.nulls.real_fit import (
    read_klines_manifest,
    read_membership_log,
    sha256_file,
)
from aiquant.nulls.tables import (
    TableSet,
    render_12_significant,
    render_bool,
    render_fraction,
    render_instant_text,
    validate_pb2_ledger,
)
from aiquant.nulls.worlds.common import decimal_of_fraction
from aiquant.search.eval.world import WorldTables, load_world_tables
from aiquant.search.spec import SearchSpec

__all__ = [
    "DEFAULT_PROVIDER",
    "END_OF_DAY",
    "FILL_HOUR",
    "GAP_OUTAGE",
    "M2_TABLE_FILES",
    "SCHEMA_ERROR",
    "SIGNAL_HOUR",
    "STALE_NO_TRADE",
    "SYNTHETIC_WARMUP_DAYS",
    "ArchiveEntry",
    "ArchiveReader",
    "LedgerRead",
    "P2Error",
    "P2Refusal",
    "P2Site",
    "PanelAccounting",
    "PanelSources",
    "PanelTables",
    "SyntheticFixture",
    "build_panel_tables",
    "discovery_context",
    "region_calendar",
    "span_days",
    "span_from_spec",
    "synthetic_sources",
]

#: The raw zone's provider segment of every PB1 snapshot (``raw/<provider>/<snapshot_id>``).
DEFAULT_PROVIDER: Final = "binance"
#: The PD20/D83 fill hour: the bar opening one hour after the 00:00 decision instant.
FILL_HOUR: Final = 1
#: The published signal-price bar: the 23:00 bar of the day before a decision.
SIGNAL_HOUR: Final = 23
#: A derived daily bar's D86 close: the last millisecond of its UTC day.
END_OF_DAY: Final = dtime(23, 59, 59, 999000)
#: PD23's stale-but-usable day: a complete 24/24 day whose quote volume is zero.
STALE_NO_TRADE: Final = "no_trade"
#: A day that did not finalize (1..23 hours present): a gap, never a zero.
GAP_OUTAGE: Final = "outage"
#: A price the venue's contract forbids (a non-positive close): recorded, never used.
SCHEMA_ERROR: Final = "schema_error"
#: The M2 tables and the file each is written to (``aiquant.nulls.tables.M2_FILE_ORDER``).
M2_TABLE_FILES: Final[tuple[tuple[str, str], ...]] = (
    ("bars_daily", "bars_daily.csv"),
    ("bars_hourly", "bars_hourly.csv"),
    ("funding", "funding.csv"),
    ("hourly_mark_bars", "hourly_mark_bars.csv"),
    ("universe_member", "universe_member.csv"),
)
#: The accounting file written beside the five tables (the site's provenance record).
ACCOUNTING_FILE: Final = "accounting.json"


class P2Refusal(StrEnum):
    """The named P2-site refusals (one per boundary of ``specs/p2_design.md`` section 8)."""

    SPEC_NOT_FROZEN = "SPEC_NOT_FROZEN"
    SOURCE_MISSING = "SOURCE_MISSING"
    MANIFEST_SCHEMA_UNSUPPORTED = "MANIFEST_SCHEMA_UNSUPPORTED"
    ARCHIVE_DIGEST_MISMATCH = "ARCHIVE_DIGEST_MISMATCH"
    ARCHIVE_SCHEMA_UNSUPPORTED = "ARCHIVE_SCHEMA_UNSUPPORTED"
    LEDGER_SCHEMA_UNSUPPORTED = "LEDGER_SCHEMA_UNSUPPORTED"
    LEDGER_RULE_VIOLATED = "LEDGER_RULE_VIOLATED"
    LEDGER_DECISION_MISMATCH = "LEDGER_DECISION_MISMATCH"
    PANEL_EMPTY = "PANEL_EMPTY"
    NO_DECISIONS = "NO_DECISIONS"
    SPAN_DAY_WITHOUT_BARS = "SPAN_DAY_WITHOUT_BARS"
    WORLD_NOT_DECLARED = "WORLD_NOT_DECLARED"
    REAL_PANEL_WORLD_MISMATCH = "REAL_PANEL_WORLD_MISMATCH"
    SYNTHETIC_INPUT_UNSUPPORTED = "SYNTHETIC_INPUT_UNSUPPORTED"
    BENCHMARK_UNREADABLE = "BENCHMARK_UNREADABLE"
    BENCHMARK_SERIES_MISSING = "BENCHMARK_SERIES_MISSING"
    BENCHMARK_IDENTITY_MISMATCH = "BENCHMARK_IDENTITY_MISMATCH"
    BENCHMARK_GRID_MISMATCH = "BENCHMARK_GRID_MISMATCH"


class P2Error(ValueError):
    """A P2-site failure, carrying one named boundary of ``specs/p2_design.md`` section 8."""

    def __init__(self, code: P2Refusal, message: str) -> None:
        super().__init__(f"{code.value}: {message}")
        self.code = code


# ------------------------------------------------------------------------------------- region
def region_calendar(spec: SearchSpec) -> RegionCalendar:
    """The frozen partition as a region calendar (PD30; ``search_spec.yaml`` ``partition.*``)."""
    return RegionCalendar.from_search_spec(spec)


def discovery_context(calendar: RegionCalendar) -> AccessContext:
    """The evaluator's discovery context: every read is region-named and fails closed."""
    return AccessContext.for_evaluator(calendar, declared_region=Region.DISCOVERY)


def span_from_spec(spec: SearchSpec) -> tuple[date, date]:
    """The locked discovery region ``(first_day, last_day)`` (the C5 fit's own reading).

    Raises:
        P2Error: a partition leaf is unresolved (``SPEC_NOT_FROZEN``: the partition lock is C0b's).
    """
    try:
        first = date.fromisoformat(str(spec.value("partition.first_discovery_date")))
        last = date.fromisoformat(str(spec.value("partition.discovery_end")))
    except (KeyError, ValueError) as exc:
        raise P2Error(
            P2Refusal.SPEC_NOT_FROZEN,
            f"the partition lock is not resolved ({exc!r}); the site reads the locked discovery "
            "region only (PD30/C0b)",
        ) from None
    if last < first:
        raise P2Error(P2Refusal.SPEC_NOT_FROZEN, f"the region ends {last} before it starts {first}")
    return first, last


def span_days(first_day: date, last_day: date) -> tuple[date, ...]:
    """Every calendar day of the locked span, in order (the world's own day index grid)."""
    return tuple(
        first_day + timedelta(days=offset) for offset in range((last_day - first_day).days + 1)
    )


# ----------------------------------------------------------------------------------- sources
@dataclass(frozen=True, slots=True)
class PanelSources:
    """The declared real-data roots (every path explicit; no working-directory magic)."""

    membership_log: Path
    klines_manifest: Path
    funding_manifest: Path
    mark_manifest: Path
    raw_root: Path
    provider: str = DEFAULT_PROVIDER
    verify_digests: bool = True


@dataclass(frozen=True, slots=True)
class ArchiveEntry:
    """One monthly archive entry of a PB1 manifest (the fields the reader consumes)."""

    symbol: str
    period: str
    snapshot_id: str
    sha256: str
    byte_size: int
    feed: str


def read_archive_manifest(path: Path, *, feed: str) -> Mapping[str, tuple[ArchiveEntry, ...]]:
    """One PB1 manifest's monthly entries of one feed, grouped by symbol and period-sorted.

    The PB5 inputs manifest is read by the C5 fit's own reader
    (:func:`~aiquant.nulls.real_fit.read_klines_manifest`, its ``KlinesEntry`` projection); the
    funding and mark manifests are PB1 files, read here with the same strictness: a missing
    ``entries`` list, a non-mapping entry, a missing field or a non-``month`` period is a typed
    refusal (never a best-effort parse).

    Raises:
        P2Error: the file is missing, or an entry is not the documented shape.
    """
    if not path.is_file():
        raise P2Error(P2Refusal.SOURCE_MISSING, str(path))
    loaded = json.loads(path.read_text(encoding="utf-8"))
    entries = loaded.get("entries") if isinstance(loaded, dict) else None
    if not isinstance(entries, list):
        raise P2Error(P2Refusal.MANIFEST_SCHEMA_UNSUPPORTED, f"{path}: no 'entries' list")
    grouped: dict[str, list[ArchiveEntry]] = {}
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise P2Error(P2Refusal.MANIFEST_SCHEMA_UNSUPPORTED, f"{path}: a non-mapping entry")
        if str(entry.get("feed")) != feed or str(entry.get("period_kind")) != "month":
            continue
        try:
            parsed = ArchiveEntry(
                symbol=str(entry["symbol"]),
                period=str(entry["period"]),
                snapshot_id=str(entry["snapshot_id"]),
                sha256=str(entry["sha256"]),
                byte_size=int(entry["byte_size"]),
                feed=feed,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise P2Error(
                P2Refusal.MANIFEST_SCHEMA_UNSUPPORTED, f"{path}: entry shape ({exc!r})"
            ) from None
        grouped.setdefault(parsed.symbol, []).append(parsed)
    return {
        symbol: tuple(sorted(rows, key=lambda item: item.period))
        for symbol, rows in grouped.items()
    }


@dataclass(frozen=True, slots=True)
class ArchiveReader:
    """Reads one archive's single CSV member, re-hashing its bytes against the manifest first."""

    raw_root: Path
    provider: str
    verify_digests: bool = True

    def text(self, entry: ArchiveEntry) -> str:
        """The archive member's UTF-8 text (its bytes verified against the manifest ``sha256``).

        Raises:
            P2Error: the archive is missing (``SOURCE_MISSING``), its digest disagrees
                (``ARCHIVE_DIGEST_MISMATCH``), or it does not carry exactly one member
                (``ARCHIVE_SCHEMA_UNSUPPORTED``).
        """
        try:
            path = _raw_file_for_snapshot(self.raw_root, entry.snapshot_id, self.provider)
        except Exception as exc:  # the raw-zone layout refuses a missing or ambiguous snapshot
            raise P2Error(
                P2Refusal.SOURCE_MISSING, f"{entry.symbol} {entry.period}: {exc}"
            ) from None
        if not path.is_file():
            raise P2Error(P2Refusal.SOURCE_MISSING, f"{path} ({entry.symbol} {entry.period})")
        if self.verify_digests:
            found = sha256_file(path)
            if found != entry.sha256:
                raise P2Error(
                    P2Refusal.ARCHIVE_DIGEST_MISMATCH,
                    f"{path}: sha256 {found} is not the manifest's {entry.sha256}",
                )
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != 1:
                raise P2Error(P2Refusal.ARCHIVE_SCHEMA_UNSUPPORTED, f"{path}: {len(names)} members")
            return archive.read(names[0]).decode("utf-8")


# ------------------------------------------------------------------------------------ ledger
@dataclass(frozen=True, slots=True)
class LedgerRead:
    """The PB2 gate's published ledger, mapped to the ``universe_member`` cells."""

    rows: tuple[tuple[str, ...], ...]
    decisions: tuple[str, ...]
    eligible_by_decision: Mapping[str, frozenset[str]]
    ranked_instruments: tuple[str, ...]
    eligible_instruments: tuple[str, ...]
    universe_id: str
    rows_scanned: int
    rows_in_region: int
    rows_dropped: int
    dropped_by_reason: tuple[tuple[str, int], ...]


def _ledger_row_text(row: Mapping[str, Any], instrument_id: str) -> str:
    """One M2 ``exclusion_reasons`` cell: the gate's failing reasons, ``;``-joined."""
    raw = row.get("failing_reasons")
    if raw is None:
        return ""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise P2Error(
            P2Refusal.LEDGER_SCHEMA_UNSUPPORTED, f"{instrument_id}: failing_reasons is not a list"
        )
    return ";".join(str(reason) for reason in raw)


def _ledger_decision_text(row: Mapping[str, Any], *, where: str) -> datetime:
    """One M2 ``decision_time`` cell: the venue's millisecond instant of the decision."""
    raw = row.get("decision_time_utc")
    if not isinstance(raw, str):
        raise P2Error(P2Refusal.LEDGER_SCHEMA_UNSUPPORTED, f"{where}: decision_time_utc {raw!r}")
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError as exc:
        raise P2Error(P2Refusal.LEDGER_SCHEMA_UNSUPPORTED, f"{where}: {raw!r} ({exc!r})") from None


def read_ledger(path: Path, *, first_day: date, last_day: date) -> LedgerRead:
    """Read the PB2 membership log's locked region into the five tables' ledger rows.

    Only **ranked** ledger rows become M2 rows: the M2 contract requires a rank and a median in
    every row (``WorldTables`` refuses an empty cell), and an unranked row carries ``null`` for both
    with the gate's own ``not_computable_reason``. Dropping such a row from the table is the honest
    mapping — filling it would publish a zero that reads as a value — and every drop is counted by
    its primary reason in :attr:`LedgerRead.dropped_by_reason`.

    Raises:
        P2Error: the log is missing (``SOURCE_MISSING``), a row is not the PB2 shape
            (``LEDGER_SCHEMA_UNSUPPORTED``), or the region carries no ranked row (``PANEL_EMPTY``).
    """
    if not path.is_file():
        raise P2Error(P2Refusal.SOURCE_MISSING, str(path))
    rows: list[tuple[str, ...]] = []
    eligible: dict[str, set[str]] = {}
    universes: set[str] = set()
    dropped: dict[str, int] = {}
    scanned = in_region = 0
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            scanned += 1
            raw = json.loads(line)
            if not isinstance(raw, Mapping) or "instrument_id" not in raw:
                raise P2Error(
                    P2Refusal.LEDGER_SCHEMA_UNSUPPORTED, f"{path}: a row is not a universe_member"
                )
            instrument_id = str(raw["instrument_id"])
            decision = _ledger_decision_text(raw, where=instrument_id)
            decision_day = decision.date()
            if not (first_day <= decision_day <= last_day):
                continue
            in_region += 1
            rank = raw.get("lagged_liquidity_rank")
            median = raw.get("median_daily_quote_volume_usd")
            if raw.get("not_computable_median") is True or rank is None or median is None:
                reason = str(
                    raw.get("primary_reason") or raw.get("not_computable_reason") or "unknown"
                )
                dropped[reason] = dropped.get(reason, 0) + 1
                continue
            if isinstance(median, bool) or isinstance(rank, bool) or not isinstance(rank, int):
                raise P2Error(
                    P2Refusal.LEDGER_SCHEMA_UNSUPPORTED, f"{instrument_id}: rank {rank!r}"
                )
            if not isinstance(median, (int, str)):
                raise P2Error(
                    P2Refusal.LEDGER_SCHEMA_UNSUPPORTED, f"{instrument_id}: median {median!r}"
                )
            universe_id = str(raw.get("universe_id") or "")
            universes.add(universe_id)
            decision_text = render_instant_text(decision)
            rows.append(
                (
                    universe_id,
                    decision_text,
                    instrument_id,
                    render_bool(bool(raw.get("eligible"))),
                    str(rank),
                    render_fraction(Fraction(str(median))),
                    _ledger_row_text(raw, instrument_id),
                    f"{raw['information_cutoff_day']}T23:59:59.999Z",
                )
            )
            if raw.get("eligible"):
                eligible.setdefault(decision_text[:10], set()).add(instrument_id)
    if not rows:
        raise P2Error(
            P2Refusal.PANEL_EMPTY, f"{path}: no ranked row inside {first_day}..{last_day}"
        )
    return LedgerRead(
        rows=tuple(sorted(rows, key=lambda row: (row[1], int(row[4])))),
        decisions=tuple(sorted(eligible)),
        eligible_by_decision={day: frozenset(ids) for day, ids in sorted(eligible.items())},
        ranked_instruments=tuple(sorted({row[2] for row in rows})),
        eligible_instruments=tuple(sorted({i for ids in eligible.values() for i in ids})),
        universe_id=sorted(universes)[0] if universes else "",
        rows_scanned=scanned,
        rows_in_region=in_region,
        rows_dropped=in_region - len(rows),
        dropped_by_reason=tuple(sorted(dropped.items())),
    )


# -------------------------------------------------------------------------------------- bars
@dataclass(frozen=True, slots=True)
class BarAccounting:
    """The daily-bar accounting: how many days of each kind the build produced."""

    usable_days: int
    stale_no_trade_days: int
    incomplete_outage_days: int
    nonpositive_close_days: int
    files_read: int
    hourly_rows_read: int


@dataclass(frozen=True, slots=True)
class BarTables:
    """The two bar tables, their rows and their accounting."""

    daily_rows: tuple[tuple[str, ...], ...]
    hourly_rows: tuple[tuple[str, ...], ...]
    instruments: tuple[str, ...]
    accounting: BarAccounting


def price_cell(value: Fraction) -> str:
    """One published price cell: 12 significant digits, ``ROUND_HALF_EVEN`` (the M2 rule)."""
    return render_12_significant(decimal_of_fraction(value))


def _close_time_text(day: date) -> str:
    """The D86 close instant of a derived UTC daily bar (the last millisecond of its day)."""
    return render_instant_text(datetime.combine(day, END_OF_DAY, tzinfo=UTC))


def daily_bar_row(
    *, instrument_id: str, symbol: str, day_index: int, bar: CryptoBar
) -> tuple[str, ...]:
    """One ``bars_daily`` row: PD23's usability, its stale reason and its own gap code."""
    if bar.is_usable:
        usable, reason = True, (STALE_NO_TRADE if bar.quote_volume == 0 else "")
    elif bar.close <= 0:
        usable, reason = False, SCHEMA_ERROR
    else:
        usable, reason = False, GAP_OUTAGE
    return (
        instrument_id,
        symbol,
        str(day_index),
        bar.day.isoformat(),
        render_fraction(bar.close),
        render_fraction(bar.quote_volume),
        str(bar.hours),
        _close_time_text(bar.day),
        render_bool(usable),
        reason,
    )


def _hourly_row(*, instrument_id: str, symbol: str, row: KlineRow, kind: str) -> tuple[str, ...]:
    """One ``bars_hourly`` row from the archived hourly kline (verbatim OHLCV, exact values)."""
    opened = datetime.fromtimestamp(row.open_time_ms / 1000, tz=UTC)
    closed = datetime.fromtimestamp(row.close_time_ms / 1000, tz=UTC)
    return (
        instrument_id,
        symbol,
        render_instant_text(opened),
        render_instant_text(closed),
        price_cell(exact_from_float(row.open)),
        price_cell(exact_from_float(row.high)),
        price_cell(exact_from_float(row.low)),
        price_cell(exact_from_float(row.close)),
        render_fraction(exact_from_float(row.volume)),
        render_fraction(exact_from_float(row.quote_volume)),
        kind,
    )


def build_bar_tables(
    *,
    entries: Sequence[Any],
    reader: ArchiveReader,
    instruments: Sequence[str],
    span_first: date,
    span_last: date,
    decisions: Sequence[str],
) -> BarTables:
    """Build ``bars_daily`` and ``bars_hourly`` from the ``um_klines`` archives (monthly + daily).

    One archive at a time, per instrument: the daily bars come from the project's own PD2/PD23
    derivation (``aiquant.crypto.universe_audit.daily_bars_for_rows``), and the hourly table
    carries the two declared bar kinds per decision day (the 23:00 signal-price bar of the
    preceding day and the 01:00 PD20/D83 fill bar).

    The entries may carry **both kinds** the venue publishes (``specs/p2_design.md`` §17.2): the
    monthly archives and the daily ones. Their hourly rows are merged per instrument **by the
    row's own ``open_time``**, with the monthly archive winning every hour it carries and a daily
    entry filling only the hours the monthly coverage lacks — the venue's own daily file for a day
    its monthly file omits. The merge is deterministic and independent of the manifest's file
    order: the entries are sorted (monthly first, then by period and snapshot id) and merged with
    ``setdefault``, so the same entries in any order produce the same rows, the same bars and the
    same tables. Nothing is fabricated: a day no entry covers keeps producing no bar (the
    span-day refusal of §8 is unchanged).

    Args:
        entries: the selected ``KlinesEntry`` rows (``aiquant.nulls.real_fit``'s projection).
        reader: the digest-checking archive reader.
        instruments: the panel instruments (``binance_usdm:<SYMBOL>``), sorted.
        span_first: the first day of the locked span.
        span_last: the last day of the locked span.
        decisions: the decision days (``YYYY-MM-DD``), sorted.

    Raises:
        P2Error: an archive is missing or its digest disagrees, or a decision day carries no hourly
            row (``ARCHIVE_SCHEMA_UNSUPPORTED``: the fill cannot be simulated without its bar).
    """
    decision_set = set(decisions)
    previous_days = {(date.fromisoformat(day) - timedelta(days=1)).isoformat() for day in decisions}
    wanted_days = decision_set | previous_days
    daily_rows: list[tuple[str, ...]] = []
    hourly_rows: list[tuple[str, ...]] = []
    counts = {"usable": 0, "stale": 0, "incomplete": 0, "nonpositive": 0}
    files_read = hourly_read = 0
    span_index = {
        day.isoformat(): index for index, day in enumerate(span_days(span_first, span_last))
    }
    for instrument_id in sorted(instruments):
        symbol = instrument_id.split(":")[-1]
        selected = [entry for entry in entries if entry.symbol == symbol]
        if not selected:
            raise P2Error(
                P2Refusal.SOURCE_MISSING,
                f"{instrument_id}: no um_klines entry (monthly or daily) in the manifest",
            )
        # the union's declared order (§17.2): the monthly entries first, then the daily ones, each
        # group by period and snapshot id, so the merge below never depends on the file order
        ordered = sorted(
            selected,
            key=lambda entry: (
                0 if getattr(entry, "period_kind", "month") == "month" else 1,
                str(entry.period),
                str(entry.snapshot_id),
            ),
        )
        merged: dict[int, KlineRow] = {}
        for entry in ordered:
            text = reader.text(_to_archive_entry(entry))
            parsed = parse_kline_csv(Feed.UM_KLINES, text, entry.snapshot_id)
            files_read += 1
            hourly_read += len(parsed.rows)
            # the monthly archive wins every hour it carries; a daily entry fills exactly the
            # instrument-hours the monthly coverage lacks (never overwrites one of its rows)
            for row in parsed.rows:
                merged.setdefault(row.open_time_ms, row)
        by_hour: dict[tuple[str, int], KlineRow] = {}
        for row in merged.values():
            opened = datetime.fromtimestamp(row.open_time_ms / 1000, tz=UTC)
            day_iso = opened.date().isoformat()
            if day_iso in wanted_days and opened.hour in (FILL_HOUR, SIGNAL_HOUR):
                by_hour[(day_iso, opened.hour)] = row
        bars: dict[date, CryptoBar] = {}
        for bar in daily_bars_for_rows(tuple(merged.values())):
            if span_first <= bar.day <= span_last:
                bars[bar.day] = bar
        for day in sorted(bars):
            bar = bars[day]
            if bar.hours == 24 and bar.close > 0:
                counts["stale" if bar.quote_volume == 0 else "usable"] += 1
            elif bar.close <= 0:
                counts["nonpositive"] += 1
            else:
                counts["incomplete"] += 1
            daily_rows.append(
                daily_bar_row(
                    instrument_id=instrument_id,
                    symbol=symbol,
                    day_index=span_index[day.isoformat()],
                    bar=bar,
                )
            )
        for day_iso in sorted(wanted_days):
            day = date.fromisoformat(day_iso)
            if day < span_first or day > span_last:
                continue
            if day_iso in decision_set:
                fill = by_hour.get((day_iso, FILL_HOUR))
                if fill is None:
                    continue  # no 01:00 bar: the order is UNFILLED (no_trade), never a refusal
                hourly_rows.append(
                    _hourly_row(
                        instrument_id=instrument_id, symbol=symbol, row=fill, kind="fill_bar"
                    )
                )
            signal = by_hour.get((day_iso, SIGNAL_HOUR))
            if signal is not None:
                hourly_rows.append(
                    _hourly_row(
                        instrument_id=instrument_id,
                        symbol=symbol,
                        row=signal,
                        kind="signal_price_bar",
                    )
                )
    return BarTables(
        daily_rows=tuple(daily_rows),
        hourly_rows=tuple(hourly_rows),
        instruments=tuple(sorted(instruments)),
        accounting=BarAccounting(
            usable_days=counts["usable"],
            stale_no_trade_days=counts["stale"],
            incomplete_outage_days=counts["incomplete"],
            nonpositive_close_days=counts["nonpositive"],
            files_read=files_read,
            hourly_rows_read=hourly_read,
        ),
    )


def _to_archive_entry(entry: Any) -> ArchiveEntry:
    """The generic archive entry of a ``read_klines_manifest`` row (the C5 fit's projection)."""
    return ArchiveEntry(
        symbol=str(entry.symbol),
        period=str(entry.period),
        snapshot_id=str(entry.snapshot_id),
        sha256=str(entry.sha256),
        byte_size=int(entry.byte_size),
        feed=Feed.UM_KLINES.value,
    )


# --------------------------------------------------------------------------- funding and marks
@dataclass(frozen=True, slots=True)
class SettlementAccounting:
    """The funding/mark accounting: settlements published, marks read, holes recorded."""

    settlements: int
    mark_bars: int
    holes_without_mark: int
    hole_rows: tuple[tuple[str, str], ...]
    instruments_without_archive: tuple[str, ...]
    funding_files_read: int
    mark_files_read: int


@dataclass(frozen=True, slots=True)
class SettlementTables:
    """The two settlement tables, their rows and their accounting."""

    funding_rows: tuple[tuple[str, ...], ...]
    mark_rows: tuple[tuple[str, ...], ...]
    accounting: SettlementAccounting


def settlement_mark_cells(
    *, settlement_mark: Fraction, previous_close_mark: Fraction
) -> tuple[str, str]:
    """The D98 mark cell and the labelled D86 alternative cell (both 12-significant prices)."""
    return price_cell(settlement_mark), price_cell(previous_close_mark)


def build_settlement_tables(
    *,
    funding_entries: Mapping[str, tuple[ArchiveEntry, ...]],
    mark_entries: Mapping[str, tuple[ArchiveEntry, ...]],
    reader: ArchiveReader,
    instruments: Sequence[str],
    span_first: date,
    span_last: date,
) -> SettlementTables:
    """Build ``funding`` and ``hourly_mark_bars`` from the realized settlements and mark tape.

    The settlement stream is the venue's own: one row per archived settlement inside the locked
    span, whose D98 mark is the **open** of the hourly mark bar at the settlement instant and whose
    D86 alternative is the **close** of the bar ending at that instant (falling back to the D98
    bar's own open when the venue carries no previous hour — ``panels.settlement_mark_read``'s own
    declared fallback). A settlement whose mark hour the venue's tape does not carry is **skipped
    and recorded** (the class-13 decision: the hole is published, the settlement is never valued at
    a guessed mark).

    ``instruments`` is the **tradeable** set: the ranked union the evaluator's panel is built over
    (a mask need not consult ``eligible``, so a ranked-but-never-eligible instrument can be held and
    must carry its settlements — E-P2-5, ``specs/p2_design.md`` §13.4).

    Raises:
        P2Error: an archive is missing or its digest disagrees (``SOURCE_MISSING`` /
            ``ARCHIVE_DIGEST_MISMATCH``).
    """
    settlements: dict[str, list[tuple[datetime, int, Fraction]]] = {}
    needed: dict[str, set[datetime]] = {}
    funding_files_read = 0
    for instrument_id in sorted(instruments):
        symbol = instrument_id.split(":")[-1]
        rows: list[tuple[datetime, int, Fraction]] = []
        for entry in funding_entries.get(symbol, ()):
            text = reader.text(entry)
            parsed = parse_funding_csv(text, entry.snapshot_id)
            funding_files_read += 1
            for row in parsed.rows:
                instant = _floor_hour(row)
                if not (span_first <= instant.date() <= span_last):
                    continue
                rows.append(
                    (
                        instant,
                        int(row.funding_interval_hours),
                        exact_from_float(row.last_funding_rate_decimal),
                    )
                )
        if rows:
            settlements[instrument_id] = sorted(rows)
            wanted: set[datetime] = set()
            for instant, _, _ in rows:
                wanted.add(instant)
                wanted.add(instant - timedelta(hours=1))
            needed[instrument_id] = wanted
    marks: dict[tuple[str, datetime], tuple[Fraction, Fraction]] = {}
    mark_files_read = 0
    for instrument_id in sorted(needed):
        symbol = instrument_id.split(":")[-1]
        wanted = needed[instrument_id]
        for entry in mark_entries.get(symbol, ()):
            text = reader.text(entry)
            mark_parsed = parse_kline_csv(Feed.UM_MARK_PRICE_KLINES, text, entry.snapshot_id)
            mark_files_read += 1
            for mark_row in mark_parsed.rows:
                opened = datetime.fromtimestamp(mark_row.open_time_ms / 1000, tz=UTC)
                if opened in wanted:
                    marks[(instrument_id, opened)] = (
                        exact_from_float(mark_row.open),
                        exact_from_float(mark_row.close),
                    )
    funding_rows: list[tuple[str, ...]] = []
    mark_rows: list[tuple[str, ...]] = []
    holes: list[tuple[str, str]] = []
    for instrument_id in sorted(settlements):
        for instant, interval_hours, rate in settlements[instrument_id]:
            bar = marks.get((instrument_id, instant))
            if bar is None:
                holes.append((instrument_id, render_instant_text(instant)))
                continue
            previous = marks.get((instrument_id, instant - timedelta(hours=1)))
            settlement_mark, alternative = settlement_mark_cells(
                settlement_mark=bar[0],
                previous_close_mark=bar[0] if previous is None else previous[1],
            )
            funding_rows.append(
                (
                    instrument_id,
                    render_instant_text(instant),
                    str(interval_hours),
                    render_fraction(rate),
                    settlement_mark,
                    alternative,
                )
            )
            mark_rows.append(
                (
                    instrument_id,
                    render_instant_text(instant),
                    render_instant_text(instant + timedelta(hours=1) - timedelta(milliseconds=1)),
                    price_cell(bar[0]),
                    price_cell(bar[1]),
                )
            )
    absent = tuple(
        instrument_id
        for instrument_id in sorted(instruments)
        if not funding_entries.get(instrument_id.split(":")[-1])
    )
    return SettlementTables(
        funding_rows=tuple(funding_rows),
        mark_rows=tuple(mark_rows),
        accounting=SettlementAccounting(
            settlements=len(funding_rows),
            mark_bars=len(mark_rows),
            holes_without_mark=len(holes),
            hole_rows=tuple(sorted(holes)),
            instruments_without_archive=absent,
            funding_files_read=funding_files_read,
            mark_files_read=mark_files_read,
        ),
    )


def _floor_hour(row: ArchivedFundingRow) -> datetime:
    """The settlement instant floored to the hour (the 0B convention; PB1 rows carry stray ms)."""
    moment = datetime.fromtimestamp(row.calc_time_ms / 1000, tz=UTC)
    return moment.replace(minute=0, second=0, microsecond=0)


# ----------------------------------------------------------------------------------- assembly
@dataclass(frozen=True, slots=True)
class PanelAccounting:
    """The site's provenance record: what was read, what was dropped, what was written."""

    spec_path: str
    spec_status: str
    spec_sha256: str
    first_discovery_date: str
    discovery_end: str
    coverage_digest: str
    source_digests: tuple[tuple[str, str], ...]
    raw_root: str
    provider: str
    decisions: int
    decision_first: str
    decision_last: str
    instruments_ranked: int
    instruments_eligible: int
    instruments_bars: int
    span_first: str
    span_last: str
    ledger_rows_scanned: int
    ledger_rows_in_region: int
    ledger_rows_published: int
    ledger_rows_dropped: int
    ledger_dropped_by_reason: tuple[tuple[str, int], ...]
    table_rows: tuple[tuple[str, int], ...]
    table_sha256: tuple[tuple[str, str], ...]
    world_hash: str
    bars_usable_days: int
    bars_stale_no_trade_days: int
    bars_incomplete_outage_days: int
    bars_nonpositive_close_days: int
    bars_files_read: int
    hourly_rows_read: int
    settlements: int
    mark_bars: int
    holes_without_mark: int
    hole_rows: tuple[tuple[str, str], ...]
    instruments_without_archive: tuple[str, ...]
    funding_files_read: int
    mark_files_read: int

    def to_mapping(self) -> dict[str, object]:
        """The accounting as the JSON mapping written beside the tables."""
        payload: dict[str, object] = {}
        for declared in fields(self):
            value = getattr(self, declared.name)
            if isinstance(value, tuple):
                value = [list(item) if isinstance(item, tuple) else item for item in value]
            payload[declared.name] = value
        return payload

    def manifest_parameters(self) -> Mapping[str, str]:
        """The manifest's ``generator_parameters``: the real world's own provenance facts.

        [G p.25]: "Record model randomness, data-generator parameters and prompts as part of each
        campaign". A real panel has no drawn generator, so the block names the **measured** facts
        the world is a function of: the lock dates and coverage digest, the source digests, the
        panel shape and the tables' hash.
        """
        return {
            "world_kind": "real_panel",
            "first_discovery_date": self.first_discovery_date,
            "discovery_end": self.discovery_end,
            "coverage_digest": self.coverage_digest,
            "decision_days": str(self.decisions),
            "instruments_ranked": str(self.instruments_ranked),
            "instruments_eligible": str(self.instruments_eligible),
            "ledger_rows_published": str(self.ledger_rows_published),
            "tables_world_hash": self.world_hash,
            **{f"source_{name}": digest for name, digest in self.source_digests},
        }


@dataclass(frozen=True, slots=True)
class PanelTables:
    """The built site: the five M2 tables, the decision grid and the accounting."""

    tables: TableSet
    decisions: tuple[str, ...]
    return_days: tuple[str, ...]
    day_dates: tuple[str, ...]
    accounting: PanelAccounting

    def table_rows(self, name: str) -> tuple[tuple[str, ...], ...]:
        """One table's rows (the M2 header is ``aiquant.nulls.tables.M2_HEADERS``)."""
        return self.tables.rows(name)


def build_panel_tables(
    *,
    spec: SearchSpec,
    spec_path: Path,
    sources: PanelSources,
    median_daily_quote_volume_min: Fraction,
) -> PanelTables:
    """Build the locked region's five M2 tables from the frozen releases.

    The decision grid is the C5 fit's own reading of the PB2 log
    (:func:`aiquant.nulls.real_fit.read_membership_log`), and the row-level ledger built here is
    **checked against it** (every decision's eligible set must agree), so the campaign's grid is the
    fit's panel grid by construction.

    Raises:
        P2Error: any boundary of ``specs/p2_design.md`` section 8 (a missing source,
            a digest mismatch, a ledger the frozen PB2 rule refuses, an empty panel,
            a span day without bars).
    """
    first_day, last_day = span_from_spec(spec)
    ledger_read = read_ledger(sources.membership_log, first_day=first_day, last_day=last_day)
    panel = read_membership_log(sources.membership_log, first_day=first_day, last_day=last_day)
    fitted_grid = tuple(day.isoformat() for day in panel.days)
    if fitted_grid != ledger_read.decisions:
        raise P2Error(
            P2Refusal.LEDGER_DECISION_MISMATCH,
            f"the C5 fit's ledger reading carries {len(fitted_grid)} decisions and the row-level "
            f"ledger {len(ledger_read.decisions)}; the site's grid must be the fit's grid",
        )
    for day in ledger_read.decisions:
        published = {row[2] for row in ledger_read.rows if row[1][:10] == day and row[3] == "true"}
        if published != set(panel.eligible[date.fromisoformat(day)]):
            raise P2Error(
                P2Refusal.LEDGER_DECISION_MISMATCH,
                f"{day}: the row-level ledger's eligible set differs from the fit's reading",
            )
    if not ledger_read.decisions:
        raise P2Error(
            P2Refusal.NO_DECISIONS, f"{sources.membership_log}: no decision in the region"
        )
    validate_pb2_ledger(
        ledger_read.rows, median_daily_quote_volume_min=median_daily_quote_volume_min
    )
    reader = ArchiveReader(
        raw_root=sources.raw_root, provider=sources.provider, verify_digests=sources.verify_digests
    )
    # the merged manifest's own projection (§17.2): the monthly archives **and** the daily entries
    # that cover days the monthly archives omit (the venue's own truth; the PB1 backfill's
    # hole-filling days). The monthly archive wins every hour it carries; the daily entries fill the
    # rest. The membership log is a separate source and is not rebuilt here: the eligibility sets
    # are the PB2 gate's own.
    klines = read_klines_manifest(sources.klines_manifest, include_daily=True)
    symbols = {instrument.split(":", 1)[1] for instrument in ledger_read.ranked_instruments}
    selected = tuple(entry for entry in klines if entry.symbol in symbols)
    if not selected:
        raise P2Error(
            P2Refusal.SOURCE_MISSING,
            f"{sources.klines_manifest}: no um_klines entry (monthly or daily) for the panel's "
            "instruments",
        )
    bars = build_bar_tables(
        entries=selected,
        reader=reader,
        instruments=ledger_read.ranked_instruments,
        span_first=first_day,
        span_last=last_day,
        decisions=ledger_read.decisions,
    )
    covered = {row[3] for row in bars.daily_rows}
    missing_days = [
        day.isoformat() for day in span_days(first_day, last_day) if day.isoformat() not in covered
    ]
    if missing_days:
        raise P2Error(
            P2Refusal.SPAN_DAY_WITHOUT_BARS,
            f"the locked span's day(s) {missing_days[:5]} carry no daily bar at all: the world's "
            "carried-book valuation would have no previous day (a span day is never silent)",
        )
    # The funding/mark span is the **ranked** union (the evaluator's own panel instruments), not the
    # eligible one: the panel is built over every instrument the world declares and a proposal's
    # mask need not consult `eligible`, so a ranked-but-never-eligible instrument is rankable and
    # holdable - and `execution.day_funding_charges` charges only what the funding table carries, so
    # an instrument outside its span would be charged a silent zero (E-P2-5; specs/p2_design.md
    # section 13.4: the measured cost of the extension is +17.7 % archives, +17.2 % bytes).
    settlements = build_settlement_tables(
        funding_entries=read_archive_manifest(sources.funding_manifest, feed="um_funding_rate"),
        mark_entries=read_archive_manifest(sources.mark_manifest, feed="um_mark_price_klines"),
        reader=reader,
        instruments=ledger_read.ranked_instruments,
        span_first=first_day,
        span_last=last_day,
    )
    tables = TableSet(
        tables={
            "bars_daily": bars.daily_rows,
            "bars_hourly": bars.hourly_rows,
            "funding": settlements.funding_rows,
            "hourly_mark_bars": settlements.mark_rows,
            "universe_member": ledger_read.rows,
        }
    )
    accounting = PanelAccounting(
        spec_path=str(spec_path),
        spec_status=str(spec.value("metadata.status")),
        spec_sha256=spec.sha256,
        first_discovery_date=first_day.isoformat(),
        discovery_end=last_day.isoformat(),
        coverage_digest=str(spec.value("partition.coverage_digest")),
        source_digests=(
            ("membership_log", sha256_file(sources.membership_log)),
            ("klines_manifest", sha256_file(sources.klines_manifest)),
            ("funding_manifest", sha256_file(sources.funding_manifest)),
            ("mark_manifest", sha256_file(sources.mark_manifest)),
        ),
        raw_root=str(sources.raw_root),
        provider=sources.provider,
        decisions=len(ledger_read.decisions),
        decision_first=ledger_read.decisions[0],
        decision_last=ledger_read.decisions[-1],
        instruments_ranked=len(ledger_read.ranked_instruments),
        instruments_eligible=len(ledger_read.eligible_instruments),
        instruments_bars=len(bars.instruments),
        span_first=first_day.isoformat(),
        span_last=last_day.isoformat(),
        ledger_rows_scanned=ledger_read.rows_scanned,
        ledger_rows_in_region=ledger_read.rows_in_region,
        ledger_rows_published=len(ledger_read.rows),
        ledger_rows_dropped=ledger_read.rows_dropped,
        ledger_dropped_by_reason=ledger_read.dropped_by_reason,
        table_rows=tuple((name, len(tables.rows(name))) for name, _ in M2_TABLE_FILES),
        table_sha256=tuple((name, tables.table_sha256(name)) for name, _ in M2_TABLE_FILES),
        world_hash=tables.world_hash(),
        bars_usable_days=bars.accounting.usable_days,
        bars_stale_no_trade_days=bars.accounting.stale_no_trade_days,
        bars_incomplete_outage_days=bars.accounting.incomplete_outage_days,
        bars_nonpositive_close_days=bars.accounting.nonpositive_close_days,
        bars_files_read=bars.accounting.files_read,
        hourly_rows_read=bars.accounting.hourly_rows_read,
        settlements=settlements.accounting.settlements,
        mark_bars=settlements.accounting.mark_bars,
        holes_without_mark=settlements.accounting.holes_without_mark,
        hole_rows=settlements.accounting.hole_rows,
        instruments_without_archive=settlements.accounting.instruments_without_archive,
        funding_files_read=settlements.accounting.funding_files_read,
        mark_files_read=settlements.accounting.mark_files_read,
    )
    return PanelTables(
        tables=tables,
        decisions=ledger_read.decisions,
        return_days=ledger_read.decisions,
        day_dates=tuple(day.isoformat() for day in span_days(first_day, last_day)),
        accounting=accounting,
    )


# -------------------------------------------------------------------------------------- site
@dataclass(frozen=True, slots=True)
class P2Site:
    """One campaign's real-panel site: its tables, its manifest, its context and its root."""

    campaign_id: str
    world_id: str
    design: str
    panel: PanelTables
    manifest: WorldManifest
    context: AccessContext
    root: Path
    seed: int | None = None

    @property
    def decisions(self) -> tuple[str, ...]:
        """The decision days of the locked region (the C5 fit's own panel grid)."""
        return self.panel.decisions

    @property
    def return_days(self) -> tuple[str, ...]:
        """The return days, aligned with the decisions (the certified convention)."""
        return self.panel.return_days

    def write(self) -> tuple[Path, ...]:
        """Write the five M2 tables and the accounting beside them (once, before any read)."""
        written = list(self.panel.tables.write(self.root))
        accounting = self.root / ACCOUNTING_FILE
        accounting.write_text(
            json.dumps(self.panel.accounting.to_mapping(), indent=1, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        written.append(accounting)
        return tuple(written)

    def world(self) -> WorldTables:
        """Load the written tables through the region-gated reader (read-only)."""
        return load_world_tables(self.root, context=self.context)


def real_site(
    *,
    spec: SearchSpec,
    spec_path: Path,
    sources: PanelSources,
    crypto_spec_path: Path,
    campaign_id: str,
    world_id: str,
    design: str,
    out_dir: Path,
    seed: int | None = None,
) -> P2Site:
    """The real-panel site of one campaign: build the tables, then the manifest and the context.

    The world and the design must resolve to the **real discovery panel's** declared index row
    (``W-RD`` / ``real_panel``, the E-P2-1 ruling, §13.1): the site is the one component that knows
    its tables are real, so it refuses to label them with a synthetic world — a real-data campaign
    recorded as a principal null design is exactly the pooling the [G p.25] bound machinery must
    never see. The check runs before any archive is read.

    Raises:
        P2Error: ``WORLD_NOT_DECLARED`` when the world id has no declared index row (a synthetic
            world id is declared but is not this site's: ``REAL_PANEL_WORLD_MISMATCH``, which the
            design argument must resolve to the same row); the refusal fires **before** any archive
            is read.
    """
    declared = {row.world_id for row in _declared_rows()}
    if world_id not in declared:
        raise P2Error(
            P2Refusal.WORLD_NOT_DECLARED,
            f"{world_id!r} is not a declared world (the world index carries {sorted(declared)}): a "
            "real-panel campaign runs under the declared real-panel row (specs/p2_design.md "
            "section 13.1); nothing was read and nothing written",
        )
    try:
        design_row = design_index(design)
    except KeyError as exc:
        raise P2Error(P2Refusal.WORLD_NOT_DECLARED, str(exc)) from None
    if design_row.world_id != world_id or design_row.design_role is not DesignRole.REAL_DISCOVERY:
        raise P2Error(
            P2Refusal.REAL_PANEL_WORLD_MISMATCH,
            f"the real panel's site cannot carry the world {world_id!r} / design {design!r}: the "
            f"design resolves to {design_row.world_id} ({design_row.design_role}), and the real "
            "panel's own row is the only world a real-data campaign may be recorded under (a "
            "real-data run under a synthetic id would enter the [G p.25] campaign-error estimate: "
            "specs/p2_design.md section 13.1); nothing was read and nothing written",
        )
    panel = build_panel_tables(
        spec=spec,
        spec_path=spec_path,
        sources=sources,
        median_daily_quote_volume_min=median_daily_quote_volume_min_from_crypto_spec(
            crypto_spec_path
        ),
    )
    manifest = make_manifest(
        world_id,
        tables_hash=panel.tables.world_hash(),
        generator_parameters=panel.accounting.manifest_parameters(),
        moment_vector=_fitted_vector_of(spec),
        moment_vector_null_reason=None,
    )
    return P2Site(
        campaign_id=campaign_id,
        world_id=world_id,
        design=design,
        panel=panel,
        manifest=manifest,
        context=discovery_context(region_calendar(spec)),
        root=out_dir / campaign_id / "world",
        seed=seed,
    )


def _declared_rows() -> tuple[Any, ...]:
    """Every declared world index row (read-only: the C5 index is its owner's file)."""
    from aiquant.nulls.manifest import WORLD_IDS

    return tuple(world_index(world_id) for world_id in WORLD_IDS)


def _fitted_vector_of(spec: SearchSpec) -> Mapping[str, str]:
    """The frozen spec's fitted vector as a ``key=value`` mapping (the panel the fit measured)."""
    items = spec.value("generator.fitted_vector")
    listed = items if isinstance(items, list) else [items]
    out: dict[str, str] = {}
    for item in listed:
        text = str(item)
        if "=" not in text:
            raise P2Error(
                P2Refusal.SPEC_NOT_FROZEN,
                f"generator.fitted_vector carries {text!r}, not a key=value string",
            )
        key, _, value = text.partition("=")
        out[key] = value
    return out


def median_daily_quote_volume_min_from_crypto_spec(path: Path) -> Fraction:
    """The PB2 liquidity threshold, read from the frozen crypto spec (never invented).

    Raises:
        P2Error: the crypto spec is not frozen or carries no threshold.
    """
    try:
        value = load_frozen_crypto_spec(path).value("eligibility.median_daily_quote_volume_min")
    except Exception as exc:  # the crypto spec's own loaders raise their own typed errors
        raise P2Error(
            P2Refusal.SPEC_NOT_FROZEN,
            f"{path}: the PB2 liquidity threshold is unreadable ({exc!r})",
        ) from None
    return Fraction(value if isinstance(value, int) else str(value))


def require_region_read(context: AccessContext, *, store: Store, day_iso: str) -> None:
    """Name a region and a row's day through the seal (the gate every table row passes).

    Raises:
        SealedAccessError: the row's region is not the context's declared region (fails closed).
    """
    require_in_region(context, store=store, day_iso=day_iso)


# ------------------------------------------------------- the synthetic real-shaped source set
@dataclass(frozen=True, slots=True)
class SyntheticFixture:
    """A generated real-shaped input set: its sources, its root and its declared grid."""

    sources: PanelSources
    root: Path
    symbols: tuple[str, ...]
    days: tuple[str, ...]
    snapshot_ids: tuple[str, ...]


_SYNTHETIC_SYMBOLS: Final[tuple[str, ...]] = ("AAAUSDT", "BBBUSDT", "CCCUSDT")
#: The synthetic ledger's warm-up: its first decision sits this many days after the span's first
#: day, exactly as the real PB2 gate's first ranked decision sits inside the locked region (the
#: baseline and every trailing window need priced days before the first decision).
SYNTHETIC_WARMUP_DAYS: Final = 2
_SYNTHETIC_DROPPED: Final = "DDDUSDT"


def synthetic_sources(
    root: Path,
    *,
    first_day: date,
    last_day: date,
    symbols: Sequence[str] = _SYNTHETIC_SYMBOLS,
) -> SyntheticFixture:
    """Generate a tiny **real-shaped** input set under ``root`` and return its sources.

    The span is the caller's declared region (``span_from_spec``): the fixture must cover every day
    of the locked span, so a ``SearchSpec`` with a shortened partition is what makes a *small*
    fixture possible — the generator never silently under-covers a region.

    The shapes are the frozen releases' own: a gzipped PB2 ledger (one row per decision and
    instrument, with one unranked row per decision), PB1-shaped manifests for the three feeds, and
    archives under ``raw/binance/<snapshot_id>/`` holding the venue's headerless 12-column hourly
    kline CSV and headered 3-column funding CSV. Each entry's ``sha256`` and ``byte_size`` are the
    **zip file's** own (the real manifests' convention, re-verified by the reader), and each
    snapshot directory holds exactly one archive (the raw zone's layout). The generator writes into
    ``root`` only; the builder that consumes it is the same code path the real panel takes.

    Raises:
        P2Error: a symbol list that collides with the dropped-row instrument (the fixture's layout
            is fixed), or an empty span.
    """
    if _SYNTHETIC_DROPPED in symbols:
        raise P2Error(
            P2Refusal.SYNTHETIC_INPUT_UNSUPPORTED,
            f"the symbol list carries the unranked instrument {_SYNTHETIC_DROPPED}",
        )
    if last_day < first_day or not symbols:
        raise P2Error(P2Refusal.SYNTHETIC_INPUT_UNSUPPORTED, f"the span {first_day}..{last_day}")
    grid = [first_day + timedelta(days=offset) for offset in range((last_day - first_day).days + 1)]
    raw_root = root / "raw"
    (raw_root / DEFAULT_PROVIDER).mkdir(parents=True, exist_ok=True)
    log_path = root / "membership_log.jsonl.gz"
    cut_symbol = f"{symbols[0]}CUT"
    _write_synthetic_ledger(
        log_path, grid=grid[SYNTHETIC_WARMUP_DAYS:], symbols=tuple(symbols), cut_symbol=cut_symbol
    )
    snapshots: list[str] = []
    manifests: dict[str, Path] = {}
    for feed, writer, stem, manifest_name in (
        (Feed.UM_KLINES.value, _kline_csv, "1h", "klines_manifest.json"),
        (Feed.UM_FUNDING_RATE.value, _funding_csv, "fundingRate", "funding_manifest.json"),
        (Feed.UM_MARK_PRICE_KLINES.value, _mark_csv, "1h", "mark_manifest.json"),
    ):
        entries: list[dict[str, Any]] = []
        for symbol in (*symbols, cut_symbol):
            period = grid[0].strftime("%Y-%m")
            text, rows = writer(symbol, grid)
            name = f"{symbol}-{stem}-{period}"
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(f"{name}.csv", text)
            payload = buffer.getvalue()
            digest = hashlib.sha256(payload).hexdigest()
            snapshot_id = f"{DEFAULT_PROVIDER}-{digest[:16]}"
            snapshots.append(snapshot_id)
            directory = raw_root / DEFAULT_PROVIDER / snapshot_id
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"{name}.zip").write_bytes(payload)
            entries.append(
                {
                    "byte_size": len(payload),
                    "checksum_verified": True,
                    "feed": feed,
                    "first_open_time_utc": None,
                    "last_close_time_utc": None,
                    "period": period,
                    "period_kind": "month",
                    "row_count": rows,
                    "row_count_basis": "generated",
                    "schema_label": f"synthetic-{feed}-v1",
                    "sha256": digest,
                    "snapshot_id": snapshot_id,
                    "symbol": symbol,
                    "url": f"synthetic://{snapshot_id}/{name}.zip",
                }
            )
        path = root / manifest_name
        path.write_text(
            json.dumps(
                {"entries": entries, "provider": DEFAULT_PROVIDER, "schema": "synthetic-v1"},
                indent=1,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        manifests[feed] = path
    return SyntheticFixture(
        sources=PanelSources(
            membership_log=log_path,
            klines_manifest=manifests[Feed.UM_KLINES.value],
            funding_manifest=manifests[Feed.UM_FUNDING_RATE.value],
            mark_manifest=manifests[Feed.UM_MARK_PRICE_KLINES.value],
            raw_root=raw_root,
            verify_digests=True,
        ),
        root=root,
        symbols=tuple(symbols),
        days=tuple(day.isoformat() for day in grid),
        snapshot_ids=tuple(snapshots),
    )


def _write_synthetic_ledger(
    path: Path, *, grid: Sequence[date], symbols: Sequence[str], cut_symbol: str
) -> None:
    """Write the fixture's gzipped PB2 ledger: ranked rows, one cut row and one unranked row."""
    medians = {symbol: 20_000_000 - 1_000_000 * index for index, symbol in enumerate(symbols)}
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for day in grid:
            decision = f"{day.isoformat()}T00:00:00.000000Z"
            cutoff = (day - timedelta(days=1)).isoformat()
            for rank, symbol in enumerate(symbols, start=1):
                handle.write(
                    json.dumps(
                        {
                            "decision_time_utc": decision,
                            "eligible": True,
                            "failing_reasons": [],
                            "information_cutoff_day": cutoff,
                            "instrument_id": f"{DEFAULT_PROVIDER}_usdm:{symbol}",
                            "lagged_liquidity_rank": rank,
                            "median_daily_quote_volume_usd": str(medians[symbol]),
                            "not_computable_median": False,
                            "not_computable_reason": None,
                            "observed_usable_daily_bars": 120,
                            "order_sensitive": False,
                            "primary_reason": None,
                            "universe_id": "synthetic_usdm_starter_v1",
                        },
                        sort_keys=True,
                    )
                    + "\n"
                )
            handle.write(
                json.dumps(
                    {
                        "decision_time_utc": decision,
                        "eligible": False,
                        "failing_reasons": ["below_median_daily_quote_volume"],
                        "information_cutoff_day": cutoff,
                        "instrument_id": f"{DEFAULT_PROVIDER}_usdm:{cut_symbol}",
                        "lagged_liquidity_rank": len(symbols) + 1,
                        "median_daily_quote_volume_usd": "1000000",
                        "not_computable_median": False,
                        "not_computable_reason": None,
                        "observed_usable_daily_bars": 120,
                        "order_sensitive": False,
                        "primary_reason": "below_median_daily_quote_volume",
                        "universe_id": "synthetic_usdm_starter_v1",
                    },
                    sort_keys=True,
                )
                + "\n"
            )
            handle.write(
                json.dumps(
                    {
                        "decision_time_utc": decision,
                        "eligible": False,
                        "failing_reasons": ["below_min_observed_days"],
                        "information_cutoff_day": cutoff,
                        "instrument_id": f"{DEFAULT_PROVIDER}_usdm:{_SYNTHETIC_DROPPED}",
                        "lagged_liquidity_rank": None,
                        "median_daily_quote_volume_usd": None,
                        "not_computable_median": True,
                        "not_computable_reason": "pre_listing_or_incomplete_window",
                        "observed_usable_daily_bars": 0,
                        "order_sensitive": False,
                        "primary_reason": "below_min_observed_days",
                        "universe_id": "synthetic_usdm_starter_v1",
                    },
                    sort_keys=True,
                )
                + "\n"
            )


def _symbol_offset(symbol: str) -> int:
    """A per-symbol integer offset (0..6): the fixture's instruments carry distinct tapes.

    The offset is a pure function of the symbol, so two generator runs write identical
    bytes (the fixture is deterministic) while two instruments never share a snapshot
    directory - the raw zone's one-file-per-snapshot layout is the real one.
    """
    return sum(ord(character) for character in symbol) % 7


def _kline_csv(symbol: str, grid: Sequence[date]) -> tuple[str, int]:
    """A headerless 12-column hourly kline CSV for one symbol over the fixture's days."""
    offset = _symbol_offset(symbol)
    lines: list[str] = []
    for day in grid:
        midnight = int(datetime.combine(day, dtime(0, 0), tzinfo=UTC).timestamp() * 1000)
        for hour in range(24):
            opened = midnight + hour * 3_600_000
            close = opened + 3_600_000 - 1
            base = 100 + 10 * offset + hour
            lines.append(
                f"{opened},{base}.00,{base + 1}.00,{base - 1}.00,{base}.50,"
                f"10.0,{close},1000.00,10,5.0,500.00,0"
            )
    return "\n".join(lines) + "\n", len(lines)


def _funding_csv(symbol: str, grid: Sequence[date]) -> tuple[str, int]:
    """A headered 3-column funding CSV: three realized settlements per fixture day."""
    rate = f"0.0001{_symbol_offset(symbol):02d}"
    lines = ["calc_time,funding_interval_hours,last_funding_rate"]
    for day in grid:
        midnight = int(datetime.combine(day, dtime(0, 0), tzinfo=UTC).timestamp() * 1000)
        lines.extend(f"{midnight + hour * 3_600_000},8,{rate}" for hour in (0, 8, 16))
    return "\n".join(lines) + "\n", len(lines) - 1


def _mark_csv(symbol: str, grid: Sequence[date]) -> tuple[str, int]:
    """A headerless 12-column hourly mark-price CSV (all 24 hours of every fixture day)."""
    offset = _symbol_offset(symbol)
    lines: list[str] = []
    for day in grid:
        midnight = int(datetime.combine(day, dtime(0, 0), tzinfo=UTC).timestamp() * 1000)
        for hour in range(24):
            opened = midnight + hour * 3_600_000
            close = opened + 3_600_000 - 1
            base = 100 + 10 * offset + hour
            lines.append(
                f"{opened},{base}.10,{base + 1}.10,{base - 1}.10,{base}.10,"
                f"0.0,{close},0.00,0,0.0,0.00,0"
            )
    return "\n".join(lines) + "\n", len(lines)
