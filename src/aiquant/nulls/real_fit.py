"""The C5 REAL FIT: the PD45 measured panel and the fitted zero-edge generator vector.

Design: ``specs/c5_fit_design.md`` (written before this module; every reading it records binds
here). The fit is a **non-selecting, discovery-region-only** read of the frozen PB2/PB5 releases
(``docs/plan_phase0c.md`` §1 rule 3):

* the **measured column** is computed from the PB2 gate's own per-(decision, instrument) ledger
  (``eligible``, ``median_daily_quote_volume_usd``) and the per-instrument daily closes/quote
  volumes derived from the raw monthly archive klines (PD2/PD23) — the panel's instruments over
  the locked discovery region's decision days;
* the **fitted column** is the realized moment set of the declared W-ZE construction (the
  fixture's authority, ``aiquant.nulls.generator``) instantiated at the fitted parameters (the
  fitted variance scale, the fitted factor-loading scale, the measured per-instrument scale vector
  and the declared factor-channel sign) — a pure function of the published artifact;
* the **tolerance** per moment is the estimator's standard error at the measured sample size,
  computed from the measured value (design §7; a recorded proposed default).

No clock, no randomness, no network, no float: every published number is an exact ``Fraction``, a
declared-precision ``Decimal`` (``ROUND_HALF_EVEN``) or a count. This module writes nothing;
``real_fit_spec`` owns the artifact write and the FROZEN_v4 flip.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import zipfile
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from enum import StrEnum
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

from aiquant.adapters.binance_archive import Feed, parse_kline_csv
from aiquant.crypto.universe_audit import _raw_file_for_snapshot, daily_bars_for_rows
from aiquant.nulls.generator import ZeroEdgeParameters, zero_edge_parameters

__all__ = [
    "BOUNDED_AGGREGATION_PRECISION",
    "DAILY_BAR_HOURS",
    "MIN_PAIR_OVERLAP_DAYS",
    "MOMENT_ORDER",
    "RETURN_SIGNIFICANT_DIGITS",
    "ROOT_SIGNIFICANT_DIGITS",
    "SHAPE_PERIOD_DAYS",
    "SOLVER_ITERATIONS",
    "ZERO_CONDITIONAL_MEAN_REASON",
    "FitError",
    "FitRefusal",
    "FittedVector",
    "InstrumentBars",
    "KlinesEntry",
    "MembershipLedger",
    "Observation",
    "PanelMeasurement",
    "PanelMoments",
    "ar1_of_squared_returns",
    "canonical_json",
    "construction_series",
    "fit_vector",
    "fitted_measurement",
    "mean_pairwise_correlation",
    "measure_moments",
    "measure_panel",
    "pooled_moments",
    "read_klines_manifest",
    "read_membership_log",
    "read_panel_bars",
    "render_significant",
    "scale_dispersion",
    "sha256_file",
    "sqrt_decimal",
    "tolerance_of",
    "vector_sha256",
    "within_tolerance",
    "zero_mean_residual",
]

#: The measured discovery-region moments, in PD45's order (the fixture's row order).
MOMENT_ORDER: Final = (
    "daily_return_sd",
    "skew",
    "kurtosis",
    "ar1_of_squared_returns",
    "average_pairwise_correlation",
    "cross_sectional_dispersion",
    "eligible_count_path",
    "entry_exit_rate",
    "liquidity_dispersion",
    "zero_conditional_mean",
)

#: A usable derived daily bar carries all 24 hourly slots (PD2/PD23).
DAILY_BAR_HOURS: Final = 24
#: The declared per-observation return precision (a rendered input, never silent: design §6).
RETURN_SIGNIFICANT_DIGITS: Final = 30
#: Working precision of the moment algebra (above the published 25 digits).
WORKING_PRECISION: Final = 50
#: Published significant digits of a root (the class-7 convention, ``runs.numbers``).
ROOT_SIGNIFICANT_DIGITS: Final = 25
#: The fixture's declared shape window (``zero_edge_parameters`` channel length).
SHAPE_PERIOD_DAYS: Final = 8
#: Design §6: the D137 threshold above which an aggregate accumulates in ``Decimal``.
BOUNDED_AGGREGATION_PRECISION: Final = 30
#: Design §7 E2: the pairwise-correlation row's minimum common eligible days (proposed default).
MIN_PAIR_OVERLAP_DAYS: Final = 30
#: The declared standardized quantile levels (the published diagnostics; design §19.1).
QUANTILE_LEVELS: Final[tuple[str, ...]] = (
    "0.001",
    "0.01",
    "0.05",
    "0.25",
    "0.5",
    "0.75",
    "0.95",
    "0.99",
    "0.999",
)
#: The block bootstrap's declared protocol (design §19.1; PD37's smallest block length).
BOOTSTRAP_BLOCK_DAYS: Final = 7
BOOTSTRAP_REPETITIONS: Final = 100
BOOTSTRAP_SEED: Final = 20261015
#: The fit's declared grid (design §19.2, narrowed and extended by §21.2).
FIT_AMPLITUDES: Final[tuple[str, ...]] = ("5", "6")
FIT_OCCUPANCIES: Final[tuple[str, ...]] = ("0.02",)
FIT_RUN_DAYS: Final[tuple[int, ...]] = (3,)
FIT_PHASES: Final[tuple[int, ...]] = (6, 7)
#: The E8 sign-mix fractions (design §21): the share of active days whose row is sign-flipped.
FIT_SIGN_MIXES: Final[tuple[str, ...]] = ("0", "0.05", "0.10", "0.15", "0.20", "0.25", "0.30")
#: The fit solver's iteration bound and relative bracket tolerance (design §8.1).
SOLVER_ITERATIONS: Final = 200
SOLVER_TOLERANCE: Final = Decimal("1e-30")

_WORKING: Final = Context(prec=WORKING_PRECISION, rounding=ROUND_HALF_EVEN)
#: The published precision of a tolerance/band cell (wider than 25 so the root renderings bind).
_CELL_DIGITS: Final = 30

ZERO_CONDITIONAL_MEAN_REASON: Final = (
    "not_a_panel_statistic_zero_conditional_mean_is_enforced_by_construction"
)


class FitRefusal(StrEnum):
    """The named C5-fit refusals (one per boundary of ``specs/c5_fit_design.md`` section 14)."""

    SPEC_MISSING = "SPEC_MISSING"
    SPEC_NOT_FROZEN_OR_LOCKED = "SPEC_NOT_FROZEN_OR_LOCKED"
    LOG_MISSING = "LOG_MISSING"
    LOG_SCHEMA_UNSUPPORTED = "LOG_SCHEMA_UNSUPPORTED"
    LOG_DIGEST_MISMATCH = "LOG_DIGEST_MISMATCH"
    MANIFEST_MISSING = "MANIFEST_MISSING"
    MANIFEST_DIGEST_MISMATCH = "MANIFEST_DIGEST_MISMATCH"
    MANIFEST_SCHEMA_UNSUPPORTED = "MANIFEST_SCHEMA_UNSUPPORTED"
    ARCHIVE_MISSING = "ARCHIVE_MISSING"
    ARCHIVE_DIGEST_MISMATCH = "ARCHIVE_DIGEST_MISMATCH"
    ARCHIVE_SCHEMA_UNSUPPORTED = "ARCHIVE_SCHEMA_UNSUPPORTED"
    PANEL_EMPTY = "PANEL_EMPTY"
    DAY_COUNT_MISMATCH = "DAY_COUNT_MISMATCH"
    SAMPLE_TOO_SMALL = "SAMPLE_TOO_SMALL"
    SOLVER_DID_NOT_CONVERGE = "SOLVER_DID_NOT_CONVERGE"
    VECTOR_LENGTH_MISMATCH = "VECTOR_LENGTH_MISMATCH"
    NEGATIVE_VARIANCE = "NEGATIVE_VARIANCE"
    UNKNOWN_MOMENT = "UNKNOWN_MOMENT"
    FITTED_VECTOR_INCOMPLETE = "FITTED_VECTOR_INCOMPLETE"
    HEADER_SHAPE_UNSUPPORTED = "HEADER_SHAPE_UNSUPPORTED"
    HEADER_MARKER_NOT_UNIQUE = "HEADER_MARKER_NOT_UNIQUE"
    STAGED_SPEC_INVALID = "STAGED_SPEC_INVALID"
    FROZEN_SPEC_ALREADY_V4 = "FROZEN_SPEC_ALREADY_V4"


class FitError(ValueError):
    """A C5-fit failure, carrying the named boundary it refused at."""

    def __init__(self, code: FitRefusal, message: str) -> None:
        super().__init__(f"{code.value}: {message}")
        self.code = code


def canonical_json(value: Any) -> str:
    """Sorted keys, no whitespace, ASCII: the exact bytes a digest is taken over."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_file(path: Path) -> str:
    """The SHA-256 (hex) of a file's bytes, read in chunks (no whole-file load)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def vector_sha256(items: Sequence[str | int]) -> str:
    """The digest of a published vector: the SHA-256 of its canonical JSON array."""
    return hashlib.sha256(canonical_json(list(items)).encode("ascii")).hexdigest()


def _sig_decimal(value: Fraction | Decimal, *, sig: int) -> Decimal:
    """A value at ``sig`` significant digits (``ROUND_HALF_EVEN``; never through a float)."""
    with localcontext(_WORKING):
        exact = (
            Decimal(value.numerator) / Decimal(value.denominator)
            if isinstance(value, Fraction)
            else value
        )
        if exact == 0:
            return Decimal(0)
        return +Context(prec=sig, rounding=ROUND_HALF_EVEN).create_decimal(exact)


def _decimal_sqrt(value: Decimal) -> Decimal:
    """A square root at the working precision (zero stays zero; a negative refuses)."""
    if value < 0:
        raise FitError(FitRefusal.NEGATIVE_VARIANCE, f"a square root of {value} is undefined")
    if value == 0:
        return Decimal(0)
    with localcontext(_WORKING):
        return value.sqrt()


def sqrt_decimal(value: Decimal) -> Decimal:
    """The public root helper (the report's cells share this working precision)."""
    return _decimal_sqrt(value)


def within_tolerance(fitted: Decimal, measured: Decimal, tolerance: Decimal) -> bool:
    """``|fitted - measured| <= tolerance`` at the working precision (design §7)."""
    with localcontext(_WORKING):
        return abs(fitted - measured) <= tolerance


def _sum(values: Iterable[Decimal]) -> Decimal:
    with localcontext(_WORKING):
        total = Decimal(0)
        for value in values:
            total += value
        return +total


def _population_sd(values: Sequence[Decimal]) -> Decimal:
    """The population standard deviation of a Decimal sample (zero for a constant sample)."""
    if len(values) < 2:
        return Decimal(0)
    mean = _sum(values) / len(values)
    variance = _sum((value - mean) ** 2 for value in values) / len(values)
    return _decimal_sqrt(variance)


def _median(values: Sequence[Decimal]) -> Decimal:
    """The median: the middle value, or the mean of the two middle values (PD4's rule)."""
    ordered = sorted(values)
    count = len(ordered)
    if count % 2 == 1:
        return ordered[count // 2]
    with localcontext(_WORKING):
        return (ordered[count // 2 - 1] + ordered[count // 2]) / 2


def render_significant(value: Decimal, digits: int) -> str:
    """A plain decimal string at ``digits`` significant digits (``ROUND_HALF_EVEN``)."""
    if value == 0:
        return "0"
    with localcontext(_WORKING):
        quantized = value.quantize(Decimal(1).scaleb(value.adjusted() - (digits - 1)))
    return format(quantized, "f")


# ------------------------------------------------------------------ the frozen inputs
@dataclass(frozen=True, slots=True)
class KlinesEntry:
    """One ``um_klines`` archive row from the PB5 klines manifest (monthly by default).

    ``period_kind`` is the manifest's own kind cell: ``"month"`` (the C5 fit's contract and the
    projection's default) or ``"day"`` (the venue's daily archive, which
    :func:`read_klines_manifest` returns only when a caller asks for it — the P2 site's union,
    ``specs/p2_design.md`` §17.2).
    """

    symbol: str
    period: str
    snapshot_id: str
    sha256: str
    byte_size: int
    row_count: int
    schema_label: str
    period_kind: str = "month"


def read_klines_manifest(
    path: Path, *, expected_sha256: str | None = None, include_daily: bool = False
) -> tuple[KlinesEntry, ...]:
    """Read the klines manifest and return its ``um_klines`` entries.

    The projection is **monthly by default** — the C5 fit's own contract, byte-identical to what
    every existing caller read. ``include_daily=True`` adds the ``period_kind == "day"`` entries
    (each carrying its own ``period_kind``), which is what the P2 site's bar builder needs to cover
    the instrument-days the monthly archives lack (``specs/p2_design.md`` §17.2): the venue
    publishes a daily file for a day its monthly file omits, and the merged manifest the PB1
    backfill produced carries both.

    Raises:
        FitRefusal: the file is missing, its digest disagrees with the pinned one, or an entry
            does not carry the documented shape.
    """
    if not path.is_file():
        raise FitError(FitRefusal.MANIFEST_MISSING, str(path))
    if expected_sha256 is not None:
        found = sha256_file(path)
        if found != expected_sha256:
            raise FitError(
                FitRefusal.MANIFEST_DIGEST_MISMATCH,
                f"{path}: sha256 {found} is not the pinned {expected_sha256}",
            )
    loaded = json.loads(path.read_text(encoding="utf-8"))
    entries = loaded.get("entries") if isinstance(loaded, dict) else None
    if not isinstance(entries, list):
        raise FitError(FitRefusal.MANIFEST_SCHEMA_UNSUPPORTED, f"{path}: no 'entries' list")
    wanted: frozenset[str] = frozenset({"month", "day"}) if include_daily else frozenset({"month"})
    out: list[KlinesEntry] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise FitError(FitRefusal.MANIFEST_SCHEMA_UNSUPPORTED, f"{path}: a non-mapping entry")
        if entry.get("feed") != "um_klines" or entry.get("period_kind") not in wanted:
            continue
        try:
            out.append(
                KlinesEntry(
                    symbol=str(entry["symbol"]),
                    period=str(entry["period"]),
                    snapshot_id=str(entry["snapshot_id"]),
                    sha256=str(entry["sha256"]),
                    byte_size=int(entry["byte_size"]),
                    row_count=int(entry["row_count"]),
                    schema_label=str(entry["schema_label"]),
                    period_kind=str(entry["period_kind"]),
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise FitError(
                FitRefusal.MANIFEST_SCHEMA_UNSUPPORTED, f"{path}: entry shape ({exc!r})"
            ) from None
    return tuple(out)


@dataclass(frozen=True, slots=True)
class MembershipLedger:
    """The PB2 gate's per-(decision, instrument) output, restricted to the locked region."""

    days: tuple[date, ...]
    eligible: Mapping[date, frozenset[str]]
    medians: Mapping[tuple[date, str], Decimal | None]
    rows_scanned: int
    rows_in_region: int
    eligible_rows: int
    not_computable_medians: int
    instruments: tuple[str, ...]

    def eligible_count_path(self) -> tuple[int, ...]:
        """The eligible count per panel day, in day order."""
        return tuple(len(self.eligible[day]) for day in self.days)

    def transitions(self) -> tuple[int, int]:
        """``(entries, exits)`` over the consecutive panel-day transitions."""
        entries = exits = 0
        previous = self.days[0]
        for day in self.days[1:]:
            before, after = self.eligible[previous], self.eligible[day]
            entries += len(after - before)
            exits += len(before - after)
            previous = day
        return entries, exits


def read_membership_log(
    path: Path,
    *,
    first_day: date,
    last_day: date,
    expected_sha256: str | None = None,
) -> MembershipLedger:
    """Read the PB2 membership log's locked region (one streaming gzip pass).

    Raises:
        FitRefusal: the file is missing, its digest disagrees, a row is not the documented shape,
            or the log carries no row inside the region.
    """
    if not path.is_file():
        raise FitError(FitRefusal.LOG_MISSING, str(path))
    if expected_sha256 is not None:
        found = sha256_file(path)
        if found != expected_sha256:
            raise FitError(
                FitRefusal.LOG_DIGEST_MISMATCH,
                f"{path}: sha256 {found} is not the pinned {expected_sha256}",
            )
    eligible: dict[date, set[str]] = {}
    medians: dict[tuple[date, str], Decimal | None] = {}
    rows_scanned = rows_in_region = eligible_rows = not_computable = 0
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            rows_scanned += 1
            row = json.loads(line)
            if not isinstance(row, dict):
                raise FitError(FitRefusal.LOG_SCHEMA_UNSUPPORTED, f"{path}: a non-mapping row")
            try:
                day = date.fromisoformat(str(row["decision_time_utc"])[:10])
                instrument = str(row["instrument_id"])
                is_eligible = bool(row["eligible"])
            except (KeyError, ValueError) as exc:
                raise FitError(
                    FitRefusal.LOG_SCHEMA_UNSUPPORTED, f"{path}: row shape ({exc!r})"
                ) from None
            if not (first_day <= day <= last_day):
                continue
            rows_in_region += 1
            if not is_eligible:
                continue
            eligible.setdefault(day, set()).add(instrument)
            eligible_rows += 1
            raw = row.get("median_daily_quote_volume_usd")
            if row.get("not_computable_median") is True or raw is None:
                medians[(day, instrument)] = None
                not_computable += 1
                continue
            if isinstance(raw, bool) or not isinstance(raw, (int, str)):
                raise FitError(
                    FitRefusal.LOG_SCHEMA_UNSUPPORTED,
                    f"{path}: {instrument} {day}: median_daily_quote_volume_usd {raw!r}",
                )
            medians[(day, instrument)] = _sig_decimal(
                Fraction(str(raw)), sig=RETURN_SIGNIFICANT_DIGITS
            )
    days = tuple(sorted(eligible))
    if not days:
        raise FitError(
            FitRefusal.PANEL_EMPTY, f"{path}: no decision row inside {first_day}..{last_day}"
        )
    frozen = {day: frozenset(ids) for day, ids in eligible.items()}
    return MembershipLedger(
        days=days,
        eligible=frozen,
        medians=medians,
        rows_scanned=rows_scanned,
        rows_in_region=rows_in_region,
        eligible_rows=eligible_rows,
        not_computable_medians=not_computable,
        instruments=tuple(sorted({i for ids in frozen.values() for i in ids})),
    )


@dataclass(frozen=True, slots=True)
class InstrumentBars:
    """One panel symbol's derived daily bars over the read window (exact closes/volumes)."""

    symbol: str
    closes: Mapping[date, Fraction]
    quote_volumes: Mapping[date, Fraction]
    unusable_days: Mapping[date, str]
    files_read: int
    hourly_rows: int

    def return_on(self, day: date) -> Fraction | None:
        """``close(day)/close(day-1) - 1`` when both bars are usable and calendar-consecutive."""
        today = self.closes.get(day)
        previous = self.closes.get(day - timedelta(days=1))
        if today is None or previous is None or previous == 0:
            return None
        return today / previous - 1

    def missing_reason(self, day: date) -> str:
        """The [G p.7] reason a day's return is absent (design §4)."""
        if not self.closes:
            return "pre_listing"
        first_usable = min(self.closes)
        yesterday = day - timedelta(days=1)
        if day <= first_usable or yesterday < first_usable:
            return "pre_listing"
        if yesterday in self.unusable_days:
            return self.unusable_days[yesterday]
        if yesterday not in self.closes:
            return "outage"
        if day in self.unusable_days:
            return self.unusable_days[day]
        return "unknown"


def read_panel_bars(
    entries: Sequence[KlinesEntry],
    *,
    raw_root: Path,
    provider: str = "binance",
    first_period: str,
    last_period: str,
    first_day: date,
    last_day: date,
    verify_digests: bool = True,
) -> Mapping[str, InstrumentBars]:
    """Derive every panel symbol's daily bars from the raw monthly archives (PD2/PD23).

    One archive at a time; each archive's bytes are re-hashed against the manifest's ``sha256``
    before it is parsed (design §13.8). A day is usable iff the derived bar carries 24/24 hours,
    a positive close and a positive quote volume; a 24-hour bar with zero quote volume is a
    ``no_trade`` day, an incomplete day is ``no_trade`` too (the bar did not finalize).

    Raises:
        FitRefusal: a selected archive is missing, its digest disagrees, or a symbol's archives
            parse to no bar inside the window.
    """
    selected = [entry for entry in entries if first_period <= entry.period <= last_period]
    by_symbol: dict[str, list[KlinesEntry]] = {}
    for entry in selected:
        by_symbol.setdefault(entry.symbol, []).append(entry)
    window_first = first_day - timedelta(days=1)
    out: dict[str, InstrumentBars] = {}
    for symbol, rows in sorted(by_symbol.items()):
        closes: dict[date, Fraction] = {}
        volumes: dict[date, Fraction] = {}
        unusable: dict[date, str] = {}
        files_read = hourly_rows = 0
        for entry in sorted(rows, key=lambda item: item.period):
            path = _raw_file_for_snapshot(raw_root, entry.snapshot_id, provider)
            if not path.is_file():
                raise FitError(FitRefusal.ARCHIVE_MISSING, str(path))
            if verify_digests:
                found = sha256_file(path)
                if found != entry.sha256:
                    raise FitError(
                        FitRefusal.ARCHIVE_DIGEST_MISMATCH,
                        f"{path}: sha256 {found} is not the manifest's {entry.sha256}",
                    )
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                if len(names) != 1:
                    raise FitError(
                        FitRefusal.ARCHIVE_SCHEMA_UNSUPPORTED, f"{path}: {len(names)} members"
                    )
                text = archive.read(names[0]).decode("utf-8")
            parsed = parse_kline_csv(Feed.UM_KLINES, text, path.name)
            files_read += 1
            hourly_rows += len(parsed.rows)
            for bar in daily_bars_for_rows(parsed.rows):
                if not (window_first <= bar.day <= last_day):
                    continue
                if bar.hours == DAILY_BAR_HOURS and bar.close > 0 and bar.quote_volume > 0:
                    closes[bar.day] = bar.close
                    volumes[bar.day] = bar.quote_volume
                else:
                    unusable[bar.day] = "no_trade"
        if not closes and not unusable:
            raise FitError(
                FitRefusal.ARCHIVE_SCHEMA_UNSUPPORTED,
                f"{symbol}: {len(rows)} archives parsed to no bar in the window",
            )
        out[symbol] = InstrumentBars(
            symbol=symbol,
            closes=closes,
            quote_volumes=volumes,
            unusable_days=unusable,
            files_read=files_read,
            hourly_rows=hourly_rows,
        )
    return out


# ------------------------------------------------------------------ the measured panel
@dataclass(frozen=True, slots=True)
class Observation:
    """One eligible instrument-day simple daily return, at the declared precision."""

    instrument: str
    day: date
    ret_decimal: Decimal


@dataclass(frozen=True, slots=True)
class PanelMeasurement:
    """The measured discovery-region panel: the sample, the ledger statistics and the counts."""

    days: tuple[date, ...]
    instruments: tuple[str, ...]
    observations: tuple[Observation, ...]
    eligible_rows: int
    instruments_with_returns: tuple[str, ...]
    missing_by_reason: Mapping[str, int]
    eligible_count_path: tuple[int, ...]
    entries: int
    exits: int
    transitions: int
    liquidity: tuple[Decimal, ...]
    liquidity_per_instrument: tuple[tuple[str, Decimal], ...]
    liquidity_per_day: tuple[Decimal, ...]
    liquidity_skipped: int
    rows_scanned: int
    rows_in_region: int
    archives_read: int
    hourly_rows: int
    not_computable_medians: int

    def series(self) -> Mapping[str, Mapping[date, Decimal]]:
        """The sample as ``instrument -> {day: return_decimal}`` (day-ordered by construction)."""
        out: dict[str, dict[date, Decimal]] = {}
        for observation in self.observations:
            out.setdefault(observation.instrument, {})[observation.day] = observation.ret_decimal
        return out


def measure_panel(
    ledger: MembershipLedger,
    bars: Mapping[str, InstrumentBars],
) -> PanelMeasurement:
    """Build the eligible instrument-day sample and the three ledger vectors (design §4/§5).

    Raises:
        FitRefusal: an eligible instrument has no bars at all, or no eligible observation carries
            a return.
    """
    symbol_of = {i: i.split(":", 1)[1] for i in ledger.instruments}
    observations: list[Observation] = []
    missing: Counter[str] = Counter()
    liquidity: list[Decimal] = []
    per_instrument: dict[str, list[Decimal]] = {}
    per_day: list[Decimal] = []
    liquidity_skipped = 0
    for day in ledger.days:
        day_values: list[Decimal] = []
        for instrument in sorted(ledger.eligible[day]):
            symbol = symbol_of[instrument]
            series = bars.get(symbol)
            if series is None:
                raise FitError(FitRefusal.ARCHIVE_MISSING, f"{instrument}: no bars read")
            raw = series.return_on(day)
            if raw is None:
                missing[series.missing_reason(day)] += 1
            else:
                observations.append(
                    Observation(
                        instrument=instrument,
                        day=day,
                        ret_decimal=_sig_decimal(raw, sig=RETURN_SIGNIFICANT_DIGITS),
                    )
                )
            median = ledger.medians.get((day, instrument))
            if median is None:
                liquidity_skipped += 1
                continue
            liquidity.append(median)
            day_values.append(median)
            per_instrument.setdefault(instrument, []).append(median)
        if day_values:
            per_day.append(_population_sd(day_values))
    if not observations:
        raise FitError(FitRefusal.PANEL_EMPTY, "no eligible instrument-day return in the region")
    entries, exits = ledger.transitions()
    return PanelMeasurement(
        days=ledger.days,
        instruments=ledger.instruments,
        observations=tuple(observations),
        eligible_rows=ledger.eligible_rows,
        instruments_with_returns=tuple(sorted({o.instrument for o in observations})),
        missing_by_reason=dict(sorted(missing.items())),
        eligible_count_path=ledger.eligible_count_path(),
        entries=entries,
        exits=exits,
        transitions=len(ledger.days) - 1,
        liquidity=tuple(liquidity),
        liquidity_per_instrument=tuple(
            (instrument, _median(values)) for instrument, values in sorted(per_instrument.items())
        ),
        liquidity_per_day=tuple(per_day),
        liquidity_skipped=liquidity_skipped,
        rows_scanned=ledger.rows_scanned,
        rows_in_region=ledger.rows_in_region,
        archives_read=sum(series.files_read for series in bars.values()),
        hourly_rows=sum(series.hourly_rows for series in bars.values()),
        not_computable_medians=ledger.not_computable_medians,
    )


# ------------------------------------------------------------------ the nine moments
@dataclass(frozen=True, slots=True)
class PanelMoments:
    """The measured (or realized) moment set of one panel (design §5)."""

    observation_count: int
    instrument_count: int
    mean_ret_decimal: Decimal
    variance_decimal: Decimal
    daily_return_sd_milli: Decimal
    skew: Decimal
    kurtosis: Decimal
    kurtosis_excess: Decimal
    ar1_of_squared_returns: Decimal
    consecutive_pairs: int
    average_pairwise_correlation: Decimal
    pair_count: int
    pairs_dropped: int
    cross_sectional_dispersion_milli: Decimal
    mean_dispersion_milli: Decimal
    liquidity_dispersion: Decimal
    liquidity_count: int


def pooled_moments(values: Sequence[Decimal]) -> tuple[int, Decimal, Decimal, Decimal, Decimal]:
    """``(n, mean, m2, m3, m4)`` — the pooled population central moments (divisor ``n``)."""
    if not values:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "the pooled moment sample is empty")
    count = len(values)
    mean = _sum(values) / count
    m2 = _sum((value - mean) ** 2 for value in values) / count
    m3 = _sum((value - mean) ** 3 for value in values) / count
    m4 = _sum((value - mean) ** 4 for value in values) / count
    return count, mean, m2, m3, m4


def ar1_of_squared_returns(
    series: Mapping[str, Mapping[date, Decimal]],
) -> tuple[Decimal, int]:
    """The observation-weighted pooled AR(1) of squared returns (design §5 item 4).

    Per instrument the squared returns are centred on their own mean; the pooled statistic is
    ``sum_i sum_d (y-mu_i)(y'-mu_i) / sum_i sum_d (y-mu_i)^2`` over calendar-consecutive pairs.
    """
    numerator = Decimal(0)
    denominator = Decimal(0)
    pairs = 0
    with localcontext(_WORKING):
        for values in series.values():
            days = sorted(values)
            if len(days) < 2:
                continue
            squares = {day: values[day] ** 2 for day in days}
            mean = _sum(squares.values()) / len(squares)
            for previous, current in pairwise(days):
                if (current - previous).days != 1:
                    continue
                numerator += (squares[previous] - mean) * (squares[current] - mean)
                denominator += (squares[previous] - mean) ** 2
                pairs += 1
        if denominator == 0:
            return Decimal(0), pairs
        return numerator / denominator, pairs


def mean_pairwise_correlation(
    series: Mapping[str, Mapping[date, Decimal]], *, min_overlap: int
) -> tuple[Decimal, int, int]:
    """The mean of the pairwise population correlations over pairs with enough common days.

    Returns ``(mean_correlation, counted_pairs, dropped_pairs)``.

    Raises:
        FitRefusal: no pair carries ``min_overlap`` common days with a defined correlation.
    """
    instruments = sorted(series)
    total = Decimal(0)
    counted = dropped = 0
    with localcontext(_WORKING):
        for index, first in enumerate(instruments):
            left = series[first]
            for second in instruments[index + 1 :]:
                right = series[second]
                common = sorted(set(left) & set(right))
                if len(common) < min_overlap:
                    dropped += 1
                    continue
                count = len(common)
                mean_left = _sum(left[day] for day in common) / count
                mean_right = _sum(right[day] for day in common) / count
                covariance = (
                    _sum((left[day] - mean_left) * (right[day] - mean_right) for day in common)
                    / count
                )
                variance_left = _sum((left[day] - mean_left) ** 2 for day in common) / count
                variance_right = _sum((right[day] - mean_right) ** 2 for day in common) / count
                if variance_left <= 0 or variance_right <= 0:
                    dropped += 1
                    continue
                total += covariance / (_decimal_sqrt(variance_left) * _decimal_sqrt(variance_right))
                counted += 1
    if counted == 0:
        raise FitError(
            FitRefusal.SAMPLE_TOO_SMALL,
            f"no instrument pair with {min_overlap} common eligible days",
        )
    return total / counted, counted, dropped


def scale_dispersion(
    series: Mapping[str, Mapping[date, Decimal]],
) -> tuple[Decimal, Decimal]:
    """``(dispersion_of_scales_milli, dispersion_of_means_milli)`` (design §5 item 6, R2)."""
    scales: list[Decimal] = []
    means: list[Decimal] = []
    with localcontext(_WORKING):
        for values in series.values():
            if len(values) < 2:
                continue
            ordered = list(values.values())
            mean = _sum(ordered) / len(ordered)
            variance = _sum((value - mean) ** 2 for value in ordered) / len(ordered)
            scales.append(_decimal_sqrt(variance) * 1000)
            means.append(mean * 1000)
    if len(scales) < 2:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "fewer than two instruments carry a scale")
    return _population_sd(scales), _population_sd(means)


def measure_moments(measurement: PanelMeasurement) -> PanelMoments:
    """The nine moments of one panel sample (the single implementation, design §13.4)."""
    values = [observation.ret_decimal for observation in measurement.observations]
    count, mean, m2, m3, m4 = pooled_moments(values)
    if m2 <= 0:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "the pooled variance is zero")
    series = measurement.series()
    if len(series) < 2:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "fewer than two instruments carry returns")
    with localcontext(_WORKING):
        sd_milli = _decimal_sqrt(m2) * 1000
        skew = m3 / (_decimal_sqrt(m2) ** 3)
        kurtosis = m4 / m2**2
    ar1, pairs = ar1_of_squared_returns(series)
    correlation, pair_count, dropped = mean_pairwise_correlation(
        series, min_overlap=MIN_PAIR_OVERLAP_DAYS
    )
    dispersion, mean_dispersion = scale_dispersion(series)
    if len(measurement.liquidity) < 2:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "fewer than two eligible liquidity readings")
    return PanelMoments(
        observation_count=count,
        instrument_count=len(series),
        mean_ret_decimal=mean,
        variance_decimal=m2,
        daily_return_sd_milli=sd_milli,
        skew=skew,
        kurtosis=kurtosis,
        kurtosis_excess=kurtosis - 3,
        ar1_of_squared_returns=ar1,
        consecutive_pairs=pairs,
        average_pairwise_correlation=correlation,
        pair_count=pair_count,
        pairs_dropped=dropped,
        cross_sectional_dispersion_milli=dispersion,
        mean_dispersion_milli=mean_dispersion,
        liquidity_dispersion=_population_sd(measurement.liquidity),
        liquidity_count=len(measurement.liquidity),
    )


def tolerance_of(moment: str, moments: PanelMoments) -> Decimal:
    """The per-moment tolerance (design §7; a recorded proposed default).

    Raises:
        FitRefusal: the moment is not one of PD45's, or a denominator is undefined.
    """
    with localcontext(_WORKING):
        count = Decimal(moments.observation_count)
        if moment == "daily_return_sd":
            return moments.daily_return_sd_milli / _decimal_sqrt(2 * count)
        if moment == "skew":
            return _skew_se(count)
        if moment == "kurtosis":
            kurtosis_se = _decimal_sqrt((count * count - 1) / ((count - 3) * (count + 5)))
            return 2 * _skew_se(count) * kurtosis_se
        if moment == "ar1_of_squared_returns":
            if moments.consecutive_pairs < 2:
                raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "no consecutive pairs for the ar1 band")
            return Decimal(1) / _decimal_sqrt(Decimal(moments.consecutive_pairs))
        if moment == "average_pairwise_correlation":
            squared = (1 - moments.average_pairwise_correlation**2) ** 2
            return _decimal_sqrt(squared / Decimal(max(moments.pair_count, 1)))
        if moment == "cross_sectional_dispersion":
            return moments.cross_sectional_dispersion_milli / _decimal_sqrt(
                2 * Decimal(moments.instrument_count)
            )
        if moment == "liquidity_dispersion":
            return moments.liquidity_dispersion / _decimal_sqrt(
                2 * Decimal(moments.liquidity_count)
            )
    raise FitError(FitRefusal.UNKNOWN_MOMENT, moment)


def _skew_se(count: Decimal) -> Decimal:
    """The classic standard error of skewness at ``count`` observations."""
    with localcontext(_WORKING):
        return _decimal_sqrt(6 * count * (count - 1) / ((count - 2) * (count + 1) * (count + 3)))


# ------------------------------------------- the shape/clustering statistics (design §19.1)
@dataclass(frozen=True, slots=True)
class ShapeStatistics:
    """The refined shape/clustering statistic set (measured or realized, one implementation)."""

    standardized_kurtosis: Decimal
    standardized_skew: Decimal
    pooled_ar1_raw: Decimal
    per_instrument_ar1_median: Decimal
    quantiles: tuple[tuple[str, Decimal], ...]
    raw_kurtosis: Decimal
    standardized_count: int
    pooled_ar1_pairs: int
    instrument_ar1_count: int


@dataclass(frozen=True, slots=True)
class ShapeBands:
    """The block-resampled SDs of the shape/clustering statistics (design §19.1)."""

    standardized_kurtosis: Decimal
    standardized_skew: Decimal
    pooled_ar1_raw: Decimal
    quantiles: tuple[tuple[str, Decimal], ...]
    repetitions: int
    block_days: int
    seed: int
    raw_kurtosis: Decimal


@dataclass(frozen=True, slots=True)
class CrisisAnalysis:
    """The raw pooled kurtosis' small-sample evidence (design §19.1)."""

    raw_kurtosis: Decimal
    excluded_ladder: tuple[tuple[int, Decimal], ...]
    top_day: str
    top_day_share: Decimal
    top_shares: tuple[tuple[int, Decimal], ...]


def shape_statistics(measurement: PanelMeasurement) -> ShapeStatistics:
    """The standardized shape, the raw pooled ar1 and the per-instrument/quantile profile.

    The standardization uses each instrument's own population mean and sd over its observations
    (the same sample the moments row reads); instruments without a measurable scale are excluded,
    exactly as the construction excludes them (never zero-filled).
    """
    series = measurement.series()
    with localcontext(_WORKING):
        z_pool: list[Decimal] = []
        ar1_values: list[Decimal] = []
        for instrument in measurement.instruments_with_returns:
            values = list(series[instrument].values())
            if len(values) < 2:
                continue
            count = len(values)
            mean = _sum(values) / count
            variance = _sum((value - mean) ** 2 for value in values) / count
            if variance <= 0:
                continue
            sd = _decimal_sqrt(variance)
            z_pool.extend((value - mean) / sd for value in values)
            ar1, _pairs = ar1_of_squared_returns({instrument: series[instrument]})
            ar1_values.append(ar1)
        if len(z_pool) < 2:
            raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "no standardized observation pool")
        mean_z = _sum(z_pool) / len(z_pool)
        m2 = _sum((value - mean_z) ** 2 for value in z_pool) / len(z_pool)
        if m2 <= 0:
            raise FitError(
                FitRefusal.SAMPLE_TOO_SMALL,
                "a bootstrap resample carries a zero standardized variance (undefined)",
            )
        m3 = _sum((value - mean_z) ** 3 for value in z_pool) / len(z_pool)
        m4 = _sum((value - mean_z) ** 4 for value in z_pool) / len(z_pool)
        ordered = sorted(z_pool)
        quantiles = tuple(
            (level, ordered[int(Decimal(level) * (len(ordered) - 1))]) for level in QUANTILE_LEVELS
        )
        ar1_values.sort()
        raw_ar1, pairs = ar1_of_squared_returns(series)
    return ShapeStatistics(
        standardized_kurtosis=m4 / (m2 * m2),
        standardized_skew=m3 / (m2 * _decimal_sqrt(m2)),
        pooled_ar1_raw=raw_ar1,
        per_instrument_ar1_median=ar1_values[len(ar1_values) // 2],
        quantiles=quantiles,
        raw_kurtosis=measure_moments(measurement).kurtosis,
        standardized_count=len(z_pool),
        pooled_ar1_pairs=pairs,
        instrument_ar1_count=len(ar1_values),
    )


def crisis_analysis(measurement: PanelMeasurement) -> CrisisAnalysis:
    """The raw pooled kurtosis' crisis attribution and the top-k-excluded ladder (design §19.1)."""
    observations = list(measurement.observations)
    values = [observation.ret_decimal for observation in observations]
    with localcontext(_WORKING):
        mean = _sum(values) / len(values)
        m2 = _sum((v - mean) ** 2 for v in values) / len(values)
        m4 = _sum((v - mean) ** 4 for v in values) / len(values)
        per_day: dict[date, Decimal] = {}
        for observation in observations:
            per_day[observation.day] = (
                per_day.get(observation.day, Decimal(0)) + (observation.ret_decimal - mean) ** 4
            )
        total = _sum(per_day.values())
        ranked = sorted(per_day.items(), key=lambda item: (-item[1], item[0]))
        top_day = ranked[0][0].isoformat()
        top_day_share = ranked[0][1] / total
        top_shares = tuple(
            (k, _sum(value for _, value in ranked[:k]) / total) for k in (1, 5, 10, 20, 50)
        )
        ordered = sorted(values, key=abs)
        ladder = []
        ladder_keys = tuple(k for k in (0, 1, 5, 10, 20, 50, 100, 200, 500) if k < len(ordered))
        for k in ladder_keys:
            kept = ordered[: len(ordered) - k] if k else ordered
            kept_mean = _sum(kept) / len(kept)
            kept_m2 = _sum((v - kept_mean) ** 2 for v in kept) / len(kept)
            kept_m4 = _sum((v - kept_mean) ** 4 for v in kept) / len(kept)
            ladder.append((k, kept_m4 / (kept_m2 * kept_m2)))
    return CrisisAnalysis(
        raw_kurtosis=m4 / (m2 * m2),
        excluded_ladder=tuple(ladder),
        top_day=top_day,
        top_day_share=top_day_share,
        top_shares=top_shares,
    )


def block_bootstrap_bands(
    measurement: PanelMeasurement,
    *,
    block_days: int = BOOTSTRAP_BLOCK_DAYS,
    repetitions: int = BOOTSTRAP_REPETITIONS,
    seed: int = BOOTSTRAP_SEED,
) -> ShapeBands:
    """The block-resampled SDs of the scored shape/clustering statistics (design §19.1).

    Synchronized calendar blocks of ``block_days`` decision days (the frozen spec's declared
    minimum bootstrap length), ``repetitions`` resamples, an explicit seed; every statistic is
    recomputed on each resample by the same code the measured column uses (its conventions, not an
    approximation).
    """
    days = list(measurement.days)
    by_day: dict[date, list[tuple[str, Decimal]]] = {}
    for observation in measurement.observations:
        by_day.setdefault(observation.day, []).append(
            (observation.instrument, observation.ret_decimal)
        )
    day_values = [by_day.get(day, []) for day in days]
    block_count = len(days) // block_days
    if block_count < 2:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "fewer than two blocks for the bootstrap band")
    rng = random.Random(seed)  # noqa: S311 - a declared deterministic resampling stream, not security
    samples: dict[str, list[Decimal]] = {
        "standardized_kurtosis": [],
        "standardized_skew": [],
        "pooled_ar1_raw": [],
        "raw_kurtosis": [],
        **{f"q{level}": [] for level in QUANTILE_LEVELS},
    }
    for _ in range(repetitions):
        resampled: list[tuple[date, list[tuple[str, Decimal]]]] = []
        while len(resampled) < len(days):
            block = rng.randrange(block_count)
            for offset in range(block_days):
                index = block * block_days + offset
                resampled.append((days[index], day_values[index]))
        statistics = _resample_statistics(resampled[: len(days)])
        for key, value in statistics.items():
            samples[key].append(value)
    with localcontext(_WORKING):
        return ShapeBands(
            standardized_kurtosis=_sd(samples["standardized_kurtosis"]),
            standardized_skew=_sd(samples["standardized_skew"]),
            pooled_ar1_raw=_sd(samples["pooled_ar1_raw"]),
            quantiles=tuple((level, _sd(samples[f"q{level}"])) for level in QUANTILE_LEVELS),
            repetitions=repetitions,
            block_days=block_days,
            seed=seed,
            raw_kurtosis=_sd(samples["raw_kurtosis"]),
        )


def _sd(values: Sequence[Decimal]) -> Decimal:
    """The sample standard deviation of a Decimal sample (1 if it is constant and non-empty)."""
    if len(values) < 2:
        return Decimal(0)
    mean = _sum(values) / len(values)
    return _decimal_sqrt(_sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def _resample_statistics(
    resampled: Sequence[tuple[date, Sequence[tuple[str, Decimal]]]],
) -> Mapping[str, Decimal]:
    """The shape/clustering statistics of one resample (the measured column's own conventions)."""
    per_instrument: dict[str, list[tuple[date, Decimal]]] = {}
    raw: list[Decimal] = []
    for day, rows in resampled:
        for instrument, value in rows:
            per_instrument.setdefault(instrument, []).append((day, value))
            raw.append(value)
    with localcontext(_WORKING):
        z_pool: list[Decimal] = []
        series: dict[str, dict[date, Decimal]] = {}
        for instrument, instrument_rows in per_instrument.items():
            instrument_rows.sort()
            values = [value for _, value in instrument_rows]
            if len(values) < 2:
                continue
            count = len(values)
            mean = _sum(values) / count
            variance = _sum((value - mean) ** 2 for value in values) / count
            if variance <= 0:
                continue
            sd = _decimal_sqrt(variance)
            z_pool.extend((value - mean) / sd for value in values)
            series[instrument] = dict(instrument_rows)
        if len(z_pool) < 2:
            raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "an empty bootstrap resample")
        mean_z = _sum(z_pool) / len(z_pool)
        m2 = _sum((value - mean_z) ** 2 for value in z_pool) / len(z_pool)
        m3 = _sum((value - mean_z) ** 3 for value in z_pool) / len(z_pool)
        m4 = _sum((value - mean_z) ** 4 for value in z_pool) / len(z_pool)
        ordered = sorted(z_pool)
        raw_ar1, _pairs = ar1_of_squared_returns(series)
        mean_raw = _sum(raw) / len(raw)
        raw_m2 = _sum((value - mean_raw) ** 2 for value in raw) / len(raw)
        raw_m4 = _sum((value - mean_raw) ** 4 for value in raw) / len(raw)
        out: dict[str, Decimal] = {
            "standardized_kurtosis": m4 / (m2 * m2),
            "standardized_skew": m3 / (m2 * _decimal_sqrt(m2)),
            "pooled_ar1_raw": raw_ar1,
            "raw_kurtosis": raw_m4 / (raw_m2 * raw_m2),
        }
        for level in QUANTILE_LEVELS:
            out[f"q{level}"] = ordered[int(Decimal(level) * (len(ordered) - 1))]
        return out


# ------------------------------------------------------------------ the fitted construction
@dataclass(frozen=True, slots=True)
class FittedVector:
    """The fitted parameter block of the declared W-ZE construction (design §8; §19 v3)."""

    instrument_count: int
    window_days: int
    return_variance_milli2: Decimal
    return_scale_milli: Decimal
    factor_load_scale: Decimal
    idio_load_scale: Decimal
    factor_channel_sign: str
    shape_period_days: int
    #: The fitted volatility-scale process (design §19.2): the amplitude applied on the active
    #: days, the fraction of days active, the run length and the 8-day shape phase they start at.
    scale_amplitude: Decimal
    scale_occupancy: Decimal
    scale_run_days: int
    scale_phase: int
    #: The E8 sign-mix: the share of active days whose whole-row contribution is sign-flipped.
    scale_sign_mix: Decimal
    per_instrument_scale_milli: tuple[tuple[str, Decimal], ...]
    per_instrument_scale_sha256: str
    eligible_count_path_sha256: str
    liquidity_dispersion_sha256: str
    entry_exit_rate: Fraction


def scale_profile(
    days: int, *, amplitude: Decimal, occupancy: Decimal, run_days: int, phase: int
) -> tuple[Decimal, ...]:
    """The fitted day-scale process ``S_d`` (design §19.2): ``amplitude`` on the active days.

    The active days are the first ``run_days`` days of every ``stride``-th 8-day block at phase
    ``phase``, exactly aligned to the declared shape's 8-day period; the block count follows the
    occupancy. Deterministic, exact and a pure function of the four parameters.
    """
    if days < SHAPE_PERIOD_DAYS:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, f"{days} days is shorter than one shape period")
    if not 0 <= phase < SHAPE_PERIOD_DAYS:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, f"phase {phase} is outside 0..7")
    if not 1 <= run_days <= SHAPE_PERIOD_DAYS:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, f"run length {run_days} is outside 1..8")
    profile = [Decimal(1)] * days
    active_target = int(occupancy * days)
    if active_target < 1:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, f"occupancy {occupancy} activates no day")
    block_count = days // SHAPE_PERIOD_DAYS
    stride = max(1, block_count // max(1, active_target // run_days))
    placed = 0
    block = 0
    while placed < active_target and block < block_count:
        base = block * SHAPE_PERIOD_DAYS
        for offset in range(run_days):
            index = base + (phase + offset) % SHAPE_PERIOD_DAYS
            if index < days:
                profile[index] = amplitude
        placed += run_days
        block += stride
    return tuple(profile)


@dataclass(frozen=True, slots=True)
class _Shape:
    """The declared construction's centred channels and its per-instrument class table."""

    days: int
    u: tuple[Decimal, ...]
    b: tuple[Decimal, ...]
    e: tuple[Decimal, ...]
    #: The instrument classes as the declared (lambda, a, c) loadings. ``lambda`` carries halves
    #: (the fixture's ``lambda_loadings`` are (1, 1, 1/2, 1/2)), so the loadings stay exact
    #: ``Fraction``s and are converted to ``Decimal`` only at the arithmetic boundary.
    classes: tuple[tuple[Fraction, Fraction, Fraction], ...]


def _tiled_centred(values: Sequence[int], days: int) -> tuple[Decimal, ...]:
    """The declared integer shape tiled to ``days`` and centred per channel (sums to 0 exactly)."""
    tiled = [Decimal(values[index % len(values)]) for index in range(days)]
    mean = _sum(tiled) / days
    with localcontext(_WORKING):
        return tuple(value - mean for value in tiled)


def _loadings_decimal(
    loadings: tuple[Fraction, Fraction, Fraction],
) -> tuple[Decimal, Decimal, Decimal]:
    """The declared loadings as ``Decimal`` at the working precision (never through a float)."""
    with localcontext(_WORKING):
        return (
            _sig_decimal(loadings[0], sig=WORKING_PRECISION),
            _sig_decimal(loadings[1], sig=WORKING_PRECISION),
            _sig_decimal(loadings[2], sig=WORKING_PRECISION),
        )


def _declared_shape(instrument_count: int, days: int) -> _Shape:
    """The declared W-ZE shape: the fixture's channels tiled to ``(instrument_count, days)``."""
    parameters: ZeroEdgeParameters = zero_edge_parameters()
    lambdas = list(parameters.lambda_loadings)
    a_loadings = list(parameters.loading_a)
    c_loadings = list(parameters.loading_c)
    return _Shape(
        days=days,
        u=_tiled_centred([int(value) for value in parameters.factor_channel_u], days),
        b=_tiled_centred([int(value) for value in parameters.channel_b], days),
        e=_tiled_centred([int(value) for value in parameters.channel_e], days),
        classes=tuple(
            (
                lambdas[index % len(lambdas)],
                a_loadings[index % len(a_loadings)],
                c_loadings[index % len(c_loadings)],
            )
            for index in range(instrument_count)
        ),
    )


def construction_series(
    vector: FittedVector,
    days: Sequence[date],
    instruments: Sequence[str],
) -> Mapping[str, Mapping[date, Decimal]]:
    """The fitted construction's tapes: a pure function of the published vector (design §8.1).

    The fitted scale is published in **milli** (the generator's declared unit); the tapes are
    decimals (the measured panel's unit), so the scale enters divided by ``1000`` — the one place
    the unit conversion happens, and the reason the realized column is computed by the very same
    moment functions as the measured column. Each row is normalized by its own population standard
    deviation first, so the fitted per-instrument scales ARE the measured ones (design §8.1), and
    the fitted volatility-scale process ``S_d`` (design §19.2) multiplies the whole row before the
    per-row recentring (which keeps the zero conditional mean exact).
    """
    shape = _declared_shape(len(instruments), len(days))
    profile = scale_profile(
        len(days),
        amplitude=_sig_decimal(vector.scale_amplitude, sig=ROOT_SIGNIFICANT_DIGITS),
        occupancy=_sig_decimal(vector.scale_occupancy, sig=ROOT_SIGNIFICANT_DIGITS),
        run_days=vector.scale_run_days,
        phase=vector.scale_phase,
    )
    flips = sign_flips(profile, _sig_decimal(vector.scale_sign_mix, sig=ROOT_SIGNIFICANT_DIGITS))
    sign = Decimal(-1) if vector.factor_channel_sign == "negative" else Decimal(1)
    scales = dict(vector.per_instrument_scale_milli)
    with localcontext(_WORKING):
        millis = [
            _sig_decimal(scales[instrument], sig=ROOT_SIGNIFICANT_DIGITS) / 1000
            for instrument in instruments
        ]
        mean_multiplier = _sum(millis) / len(millis)
        # the published `return_scale_milli` already carries the multiplier quadratic mean
        # (`target_sd_milli / sqrt(mean(m^2))`), so the pooled variance of the tape below is the
        # measured pooled variance by construction
        scale = vector.return_scale_milli / 1000
        out: dict[str, Mapping[date, Decimal]] = {}
        for index, instrument in enumerate(instruments):
            lam, a, c = _loadings_decimal(shape.classes[index])
            factor = vector.factor_load_scale * sign
            idio = vector.idio_load_scale
            base = [
                flips[day_index]
                * profile[day_index]
                * (
                    lam * factor * shape.u[day_index]
                    + idio * (a * shape.b[day_index] + c * shape.e[day_index])
                )
                for day_index in range(len(days))
            ]
            row_mean = _sum(base) / len(base)
            row = [value - row_mean for value in base]
            row_variance = _sum(value * value for value in row) / len(row)
            normalizer = _decimal_sqrt(row_variance)
            if normalizer == 0:
                raise FitError(
                    FitRefusal.SAMPLE_TOO_SMALL,
                    f"{instrument}: the construction's base row has zero variance",
                )
            multiplier = scale * (millis[index] / mean_multiplier) / normalizer
            out[instrument] = {
                day: row[day_index] * multiplier for day_index, day in enumerate(days)
            }
    return out


def fitted_measurement(measurement: PanelMeasurement, vector: FittedVector) -> PanelMeasurement:
    """A ``PanelMeasurement`` over the fitted construction's tape, on the same days/instruments.

    The construction carries the instruments with a measurable scale (``fitted_instrument_ids``);
    the three ledger fields (eligible-count path, entries/exits/transitions, liquidity) are the PB2
    gate's own — the world consumes the gate's ledger verbatim (design R3): eligibility is never
    re-decided. This is the sample the report's ``fitted`` column is measured on, by the very same
    moment functions as the measured column (design §13.4).
    """
    instruments = tuple(instrument for instrument, _ in vector.per_instrument_scale_milli)
    series = construction_series(vector, measurement.days, instruments)
    observations = tuple(
        Observation(instrument=instrument, day=day, ret_decimal=series[instrument][day])
        for instrument in instruments
        for day in measurement.days
    )
    return PanelMeasurement(
        days=measurement.days,
        instruments=measurement.instruments,
        observations=observations,
        eligible_rows=measurement.eligible_rows,
        instruments_with_returns=instruments,
        missing_by_reason={},
        eligible_count_path=measurement.eligible_count_path,
        entries=measurement.entries,
        exits=measurement.exits,
        transitions=measurement.transitions,
        liquidity=measurement.liquidity,
        liquidity_per_instrument=measurement.liquidity_per_instrument,
        liquidity_per_day=measurement.liquidity_per_day,
        liquidity_skipped=measurement.liquidity_skipped,
        rows_scanned=measurement.rows_scanned,
        rows_in_region=measurement.rows_in_region,
        archives_read=measurement.archives_read,
        hourly_rows=measurement.hourly_rows,
        not_computable_medians=measurement.not_computable_medians,
    )


def sign_flips(profile: Sequence[Decimal], mix: Decimal) -> tuple[Decimal, ...]:
    """The deterministic sign flips of the sign-mix (design section 21.1).

    The first ``round(mix * active_count)`` active days in day order are flipped (a declared rule,
    no randomness, no seed); every other day is +1. The flips are common across instruments, so
    they leave the pairwise correlations untouched and move only the third moment.
    """
    active = [index for index, value in enumerate(profile) if value != 1]
    if mix < 0 or mix > 1:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, f"sign mix {mix} is outside [0, 1]")
    flipped_count = int((mix * len(active)).to_integral_value(rounding=ROUND_HALF_EVEN))
    flipped = set(active[:flipped_count])
    return tuple(Decimal(-1) if index in flipped else Decimal(1) for index in range(len(profile)))


def fitted_instrument_ids(measurement: PanelMeasurement) -> tuple[str, ...]:
    """The instruments the fitted construction carries: those with a *measurable* scale.

    An instrument with fewer than two eligible returns has no measurable daily-return scale (its
    dispersion contribution is undefined, the same PD4/PD22 warm-up rule the eligibility gate
    applies) and is excluded from the construction; the count is published in the report's counts
    and stated in its limits. A *zero* scale (a flat series) is kept: the instrument is real, and
    its pairwise correlations are dropped by the zero-variance rule, never invented.
    """
    return tuple(instrument for instrument, _ in _per_instrument_scales(measurement))


def _bisect(
    function: Callable[[Decimal], Decimal],
    *,
    target: Decimal,
    low: Decimal,
    high: Decimal,
) -> tuple[Decimal, bool]:
    """A deterministic bisection (bounded iterations); returns ``(value, bracketed)``.

    ``bracketed`` is False when the target lies outside the bracket: the returned value is then
    the boundary the function's range is closest to, and the caller publishes the gap honestly
    (design §8.1 item 5) - a tolerance is never bent.
    """
    with localcontext(_WORKING):
        f_low, f_high = function(low), function(high)
        if (f_low - target) * (f_high - target) > 0:
            return (low if abs(f_low - target) <= abs(f_high - target) else high), False
        for _ in range(SOLVER_ITERATIONS):
            middle = (low + high) / 2
            value = function(middle)
            if (value - target) * (f_high - target) <= 0:
                low, f_low = middle, value
            else:
                high, f_high = middle, value
            if middle == 0 or (high - low) / max(abs(middle), Decimal(1)) < SOLVER_TOLERANCE:
                break
        return (low + high) / 2, True


def _construction_rows(
    shape: _Shape,
    profile: Sequence[Decimal],
    factor_scale: Decimal,
    idio_scale: Decimal,
    flips: Sequence[Decimal] | None = None,
) -> Mapping[tuple[Fraction, Fraction, Fraction], tuple[Decimal, ...]]:
    """One centred, unit-sd row per instrument class (the scale process and sign-mix per day)."""
    signs = tuple(Decimal(1) for _ in range(shape.days)) if flips is None else tuple(flips)
    out: dict[tuple[Fraction, Fraction, Fraction], tuple[Decimal, ...]] = {}
    for loadings in sorted(set(shape.classes)):
        lam, a, c = _loadings_decimal(loadings)
        raw = [
            signs[index]
            * profile[index]
            * (
                lam * factor_scale * shape.u[index]
                + idio_scale * (a * shape.b[index] + c * shape.e[index])
            )
            for index in range(shape.days)
        ]
        mean = _sum(raw) / len(raw)
        row = [value - mean for value in raw]
        variance = _sum(value * value for value in row) / len(row)
        if variance <= 0:
            raise FitError(
                FitRefusal.SAMPLE_TOO_SMALL, f"{loadings}: a construction row has zero variance"
            )
        sd = _decimal_sqrt(variance)
        out[loadings] = tuple(value / sd for value in row)
    return out


def _class_counts(shape: _Shape) -> Mapping[tuple[Fraction, Fraction, Fraction], int]:
    counts: dict[tuple[Fraction, Fraction, Fraction], int] = {}
    for loadings in shape.classes:
        counts[loadings] = counts.get(loadings, 0) + 1
    return counts


def _analytic_shape_statistics(
    shape: _Shape,
    normalized: Sequence[Decimal],
    profile: Sequence[Decimal],
    factor_scale: Decimal,
    flips: Sequence[Decimal] | None = None,
) -> tuple[Decimal, Decimal, Decimal]:
    """``(standardized_kurtosis, standardized_skew, pooled_ar1_raw)`` by class factorization.

    The fitted multipliers cancel in the standardized statistics (each row is standardized by its
    own sd) and appear in the pooled ar1 only through ``sum_i multiplier_i**4`` per class, so the
    evaluator is exact and cheap -- the fit grid's inner loop (design §19.2).
    """
    rows = _construction_rows(shape, profile, factor_scale, Decimal(1), flips)
    counts = _class_counts(shape)
    with localcontext(_WORKING):
        fourth: dict[tuple[Fraction, Fraction, Fraction], Decimal] = {}
        for loadings, multiplier in zip(shape.classes, normalized, strict=True):
            fourth[loadings] = fourth.get(loadings, Decimal(0)) + multiplier**4
        z2 = z3 = z4 = Decimal(0)
        pooled_num = pooled_den = Decimal(0)
        for loadings, row in rows.items():
            count = counts[loadings]
            z2 += count * _sum(value * value for value in row)
            z3 += count * _sum(value**3 for value in row)
            z4 += count * _sum(value**4 for value in row)
            squares = [value * value for value in row]
            mean = _sum(squares) / len(squares)
            num = _sum(
                (squares[index] - mean) * (squares[index + 1] - mean)
                for index in range(len(squares) - 1)
            )
            den = _sum((squares[index] - mean) ** 2 for index in range(len(squares) - 1))
            pooled_num += fourth[loadings] * num
            pooled_den += fourth[loadings] * den
        n = len(shape.classes) * shape.days
        m2 = z2 / n
        m3 = z3 / n
        m4 = z4 / n
        ar1 = pooled_num / pooled_den if pooled_den else Decimal(0)
        return m4 / (m2 * m2), m3 / (m2 * _decimal_sqrt(m2)), ar1


def _profile_rho_bar(
    shape: _Shape,
    profile: Sequence[Decimal],
    factor_scale: Decimal,
    flips: Sequence[Decimal] | None = None,
) -> Decimal:
    """The pair-count-weighted mean pairwise correlation with the scale process applied.

    The sign-mix enters here too (design §21.1): the flips are applied *before* the per-row
    recentring, so they move each row's mean and the correlations are **not** exactly invariant --
    the factor scale is therefore re-solved for every ``(member, mix)`` pair.
    """
    rows = _construction_rows(shape, profile, factor_scale, Decimal(1), flips)
    counts = _class_counts(shape)
    with localcontext(_WORKING):
        classes = sorted(rows)
        total = Decimal(0)
        weight = 0
        for index, first in enumerate(classes):
            first_row = rows[first]
            for second in classes[index:]:
                pair_count = (
                    counts[first] * (counts[first] - 1) // 2
                    if first == second
                    else counts[first] * counts[second]
                )
                if pair_count == 0:
                    continue
                second_row = rows[second]
                # the rows are centred and normalized, so the mean product IS the correlation
                total += pair_count * (
                    _sum(x * y for x, y in zip(first_row, second_row, strict=True)) / shape.days
                )
                weight += pair_count
        if weight == 0:
            return Decimal(0)
        return total / weight


@dataclass(frozen=True, slots=True)
class GridMember:
    """One evaluated member of the declared fit grid (design §19.2's evidence)."""

    amplitude: Decimal
    occupancy: Decimal
    run_days: int
    phase: int
    sign_mix: Decimal
    factor_load_scale: Decimal
    standardized_kurtosis: Decimal
    standardized_skew: Decimal
    pooled_ar1_raw: Decimal
    score: Decimal


@dataclass(frozen=True, slots=True)
class FitTargets:
    """The refined scored targets and their bands (design §19.1)."""

    standardized_kurtosis: Decimal
    standardized_skew: Decimal
    pooled_ar1_raw: Decimal
    kurtosis_band: Decimal
    skew_band: Decimal
    ar1_band: Decimal


def fit_vector(
    measurement: PanelMeasurement,
    moments: PanelMoments,
    shape_statistics_value: ShapeStatistics,
    bands: ShapeBands,
) -> FittedVector:
    """Fit the construction's parameters (design §8.1 and §19.2).

    Two v2 parameters are re-solved on the extended construction (the overall scale matches the
    measured pooled variance; the factor-load scale matches the measured average pairwise
    correlation to the published digits) and four new ones -- the volatility-scale process's
    amplitude, occupancy, run length and shape phase -- are chosen by the **declared enumerated
    grid** over the three scored shape/clustering targets, scored by the maximum normalized
    absolute deviation and tie-broken deterministically (smallest amplitude, occupancy, run
    length, phase).

    Raises:
        FitError: fewer than two instruments, a non-positive mean scale, or an empty grid.
    """
    instruments = fitted_instrument_ids(measurement)
    if len(instruments) < 2:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "fewer than two instruments to fit")
    scales = dict(_per_instrument_scales(measurement))
    if any(scale < 0 for scale in scales.values()):
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "an instrument carries a negative scale")
    mean_scale = _sum(scales[instrument] for instrument in instruments) / len(instruments)
    if mean_scale <= 0:
        raise FitError(FitRefusal.SAMPLE_TOO_SMALL, "the panel's mean scale is zero")
    normalized = tuple(scales[instrument] / mean_scale for instrument in instruments)
    shape = _declared_shape(len(instruments), len(measurement.days))
    targets = FitTargets(
        standardized_kurtosis=shape_statistics_value.standardized_kurtosis,
        standardized_skew=shape_statistics_value.standardized_skew,
        pooled_ar1_raw=shape_statistics_value.pooled_ar1_raw,
        kurtosis_band=bands.standardized_kurtosis,
        skew_band=bands.standardized_skew,
        ar1_band=bands.pooled_ar1_raw,
    )
    sign = "negative" if moments.skew < -tolerance_of("skew", moments) else "positive"
    members = fit_grid(measurement, moments, shape, normalized, targets)
    if not members:
        raise FitError(FitRefusal.SOLVER_DID_NOT_CONVERGE, "the fit grid is empty")
    best = members[0]
    factor_scale = best.factor_load_scale
    mean_square = _sum(value * value for value in normalized) / len(normalized)
    target_variance = moments.variance_decimal * 1000 * 1000
    with localcontext(_WORKING):
        target_sd_milli = _decimal_sqrt(target_variance)
        return_scale = target_sd_milli / _decimal_sqrt(mean_square)
    per_instrument = tuple((instrument, scales[instrument]) for instrument in instruments)
    return FittedVector(
        instrument_count=len(instruments),
        window_days=len(measurement.days),
        return_variance_milli2=_sig_decimal(target_variance, sig=ROOT_SIGNIFICANT_DIGITS),
        return_scale_milli=_sig_decimal(return_scale, sig=ROOT_SIGNIFICANT_DIGITS),
        factor_load_scale=_sig_decimal(factor_scale, sig=ROOT_SIGNIFICANT_DIGITS),
        idio_load_scale=Decimal(1),
        factor_channel_sign=sign,
        shape_period_days=SHAPE_PERIOD_DAYS,
        scale_amplitude=_sig_decimal(best.amplitude, sig=ROOT_SIGNIFICANT_DIGITS),
        scale_occupancy=_sig_decimal(best.occupancy, sig=ROOT_SIGNIFICANT_DIGITS),
        scale_run_days=best.run_days,
        scale_phase=best.phase,
        scale_sign_mix=_sig_decimal(best.sign_mix, sig=ROOT_SIGNIFICANT_DIGITS),
        per_instrument_scale_milli=per_instrument,
        per_instrument_scale_sha256=vector_sha256(
            [render_significant(scale, ROOT_SIGNIFICANT_DIGITS) for _, scale in per_instrument]
        ),
        eligible_count_path_sha256=vector_sha256(list(measurement.eligible_count_path)),
        liquidity_dispersion_sha256=vector_sha256(
            [
                render_significant(value, ROOT_SIGNIFICANT_DIGITS)
                for _, value in measurement.liquidity_per_instrument
            ]
        ),
        entry_exit_rate=Fraction(measurement.entries + measurement.exits, measurement.transitions),
    )


def fit_targets(shape: ShapeStatistics, bands: ShapeBands) -> FitTargets:
    """The refined scored targets and their bands (design §19.1)."""
    return FitTargets(
        standardized_kurtosis=shape.standardized_kurtosis,
        standardized_skew=shape.standardized_skew,
        pooled_ar1_raw=shape.pooled_ar1_raw,
        kurtosis_band=bands.standardized_kurtosis,
        skew_band=bands.standardized_skew,
        ar1_band=bands.pooled_ar1_raw,
    )


def zero_mean_residual(series: Mapping[str, Mapping[date, Decimal]]) -> Decimal:
    """The largest realized ``|row sum|`` of a construction (design §21.4).

    The rows are recentred in the declared 50-digit working precision, so a row's sum is zero *to
    that precision* rather than bit-exactly zero; the artifact publishes this bound beside the
    zero-conditional-mean row instead of asserting exactness.
    """
    worst = Decimal(0)
    with localcontext(_WORKING):
        for values in series.values():
            total = abs(_sum(values.values()))
            worst = max(worst, total)
    return worst


def normalized_scales(measurement: PanelMeasurement) -> tuple[Decimal, ...]:
    """The fitted instruments' multipliers normalized by their mean (the grid's own input)."""
    instruments = fitted_instrument_ids(measurement)
    scales = dict(_per_instrument_scales(measurement))
    mean = _sum(scales[instrument] for instrument in instruments) / len(instruments)
    with localcontext(_WORKING):
        return tuple(scales[instrument] / mean for instrument in instruments)


def fit_grid(
    measurement: PanelMeasurement,
    moments: PanelMoments,
    shape: _Shape,
    normalized: Sequence[Decimal],
    targets: FitTargets,
) -> tuple[GridMember, ...]:
    """The declared fit grid's members, best (lowest score) first (design §19.2 and §21.2).

    The score is the maximum normalized absolute deviation over the three scored targets. Each
    ``(member, mix)`` pair re-solves its own factor-load scale against the measured average
    pairwise correlation (the sign flips precede the per-row recentring, so rho-bar is not exactly
    invariant under the mix -- design §21.5). The sort's tie-break is the declared deterministic
    one (smallest amplitude, occupancy, run length, phase, then sign-mix). The returned tuple is
    the achievable-range evidence: the report publishes its head, so a target outside every member
    is visible in the artifact itself.
    """
    members: list[GridMember] = []
    for amplitude_text in FIT_AMPLITUDES:
        amplitude = Decimal(amplitude_text)
        for occupancy_text in FIT_OCCUPANCIES:
            occupancy = Decimal(occupancy_text)
            for run_days in FIT_RUN_DAYS:
                for phase in FIT_PHASES:
                    profile = scale_profile(
                        len(measurement.days),
                        amplitude=amplitude,
                        occupancy=occupancy,
                        run_days=run_days,
                        phase=phase,
                    )

                    for mix_text in FIT_SIGN_MIXES:
                        mix = Decimal(mix_text)
                        flips = sign_flips(profile, mix)

                        def rho_of(
                            factor_scale: Decimal,
                            _profile: Sequence[Decimal] = profile,
                            _flips: Sequence[Decimal] = flips,
                        ) -> Decimal:
                            # the flips are applied before the per-row recentring, so rho-bar is
                            # NOT exactly invariant under the mix: each mix re-solves its own
                            # factor scale (design §21.1's correction)
                            return _profile_rho_bar(shape, _profile, factor_scale, _flips)

                        factor_scale, _bracketed = _bisect(
                            rho_of,
                            target=moments.average_pairwise_correlation,
                            low=Decimal("1e-6"),
                            high=Decimal("1e6"),
                        )
                        kurtosis, skew, ar1 = _analytic_shape_statistics(
                            shape, normalized, profile, factor_scale, flips
                        )
                        score = max(
                            abs(kurtosis - targets.standardized_kurtosis)
                            / (targets.kurtosis_band or Decimal(1)),
                            abs(skew - targets.standardized_skew)
                            / (targets.skew_band or Decimal(1)),
                            abs(ar1 - targets.pooled_ar1_raw) / (targets.ar1_band or Decimal(1)),
                        )
                        members.append(
                            GridMember(
                                amplitude=amplitude,
                                occupancy=occupancy,
                                run_days=run_days,
                                phase=phase,
                                sign_mix=mix,
                                factor_load_scale=factor_scale,
                                standardized_kurtosis=kurtosis,
                                standardized_skew=skew,
                                pooled_ar1_raw=ar1,
                                score=score,
                            )
                        )
    members.sort(
        key=lambda member: (
            member.score,
            member.amplitude,
            member.occupancy,
            member.run_days,
            member.phase,
            member.sign_mix,
        )
    )
    return tuple(members)


def _per_instrument_scales(
    measurement: PanelMeasurement,
) -> tuple[tuple[str, Decimal], ...]:
    """Each instrument's own daily-return sd in milli (the fitted scale cross-section)."""
    series = measurement.series()
    out: list[tuple[str, Decimal]] = []
    with localcontext(_WORKING):
        for instrument in measurement.instruments_with_returns:
            values = list(series[instrument].values())
            if len(values) < 2:
                continue
            mean = _sum(values) / len(values)
            variance = _sum((value - mean) ** 2 for value in values) / len(values)
            out.append((instrument, _decimal_sqrt(variance) * 1000))
    return tuple(out)
