"""The paper adapter's real-tape input layer: read-only, windowed, identity-pinned.

Design: ``specs/paper_trading_design.md`` §3-§4. The module reads the **complete tape**
(``data/reports/pb1/census/staged/pb5_inputs_klines_manifest_with_backfill.json``, the D160 world)
and feeds the paper run's span through the existing PB5 loader. The complete manifest's daily
entries are interleaved with its monthly entries; the PB5 loader streams monthly entries and
requires strictly chronological rows, so the run feeds it a **projection** of the complete tape
(the monthly entries of both feeds inside the loaded span; no daily entry). The projection is
measured against the PB5 inputs manifest in the same span: the paper run never assumes the two are
the same.

Everything here is read-only over ``data/**``. No network, no keys. The holdout is never read: the
projection admits no entry at or after the holdout month, and the loader scans every loaded daily,
hourly, mark and funding row, counts any row at or after ``holdout_start`` and refuses. The module
never names the sealed store (C1's static guard).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    HourlyBar,
)
from aiquant.crypto.baselines_cli import RealData, load_real_inputs
from aiquant.crypto.ledger.inputs import InstrumentTerms
from aiquant.crypto.spec import CryptoSpec, load_frozen_crypto_spec
from aiquant.search.spec import SearchSpec

__all__ = [
    "DEFAULT_COMPLETE_MANIFEST",
    "DEFAULT_DATA_ROOT",
    "DEFAULT_EXCHANGE_INFO",
    "DEFAULT_FUNDING_MANIFEST",
    "DEFAULT_MARK_MANIFEST",
    "DEFAULT_MEMBERSHIP_LOG",
    "DEFAULT_PB5_MANIFEST",
    "DEFAULT_SPEC",
    "DEFAULT_SPOT_EXCHANGE_INFO",
    "DEFAULT_UNIVERSE_REPORT",
    "HOLDOUT_START",
    "LEDGER_FIRST_MONTH",
    "LEDGER_LAST_MONTH",
    "PROJECTED_LAST_DAY",
    "PaperTape",
    "PaperTapeError",
    "PaperWindow",
    "TapeIdentity",
    "load_paper_tape",
    "paper_window",
    "project_manifest_entries",
    "sha256_file",
]

#: The repository root, resolved from this file (the committed spec lives beside it).
REPO: Final = Path(__file__).resolve().parents[3]
DEFAULT_DATA_ROOT: Final = REPO / "data"
DEFAULT_SPEC: Final = REPO / "specs" / "search_spec.yaml"
DEFAULT_COMPLETE_MANIFEST: Final = (
    REPO / "data/reports/pb1/census/staged/pb5_inputs_klines_manifest_with_backfill.json"
)
DEFAULT_PB5_MANIFEST: Final = REPO / "data/reports/pb5/inputs/klines_manifest.json"
DEFAULT_FUNDING_MANIFEST: Final = REPO / "data/reports/pb1/funding/archive_manifest.json"
DEFAULT_MARK_MANIFEST: Final = REPO / "data/reports/pb1/mark/archive_manifest.json"
DEFAULT_MEMBERSHIP_LOG: Final = REPO / "data/reports/pb2/membership_log.jsonl.gz"
DEFAULT_EXCHANGE_INFO: Final = REPO / "data/raw/binance/binance-920ed47417d1094b/exchangeInfo.json"
DEFAULT_SPOT_EXCHANGE_INFO: Final = (
    REPO / "data/raw/binance/binance-bcf36a7a19a29e4f/spotExchangeInfo.json"
)
DEFAULT_UNIVERSE_REPORT: Final = REPO / "reports/pb2/universe.json"

#: The persisted partition leaf (PD30). The window is read from the frozen spec at run time; this
#: is the value the design note cites and the tests assert against, never a run-time default.
HOLDOUT_START: Final = date(2025, 4, 1)

#: The first monthly period loaded for the rule warm-up (90 daily returns + covariance windows).
LEDGER_FIRST_MONTH: Final = "2023-06"
#: The last loaded month (the window ends 2025-03-31).
LEDGER_LAST_MONTH: Final = "2025-03"
#: The funding/mark tape's first loaded month: the PD19 168-hour condition window at the start.
FUNDING_FIRST_MONTH: Final = "2023-05"
#: The last day the paper run may read (strictly before the holdout start).
PROJECTED_LAST_DAY: Final = date(2025, 3, 31)


class PaperTapeError(ValueError):
    """The tape is missing, inconsistent, or violates the window/holdout boundary."""


# ------------------------------------------------------------------------------------ the window
@dataclass(frozen=True)
class PaperWindow:
    """The paper run's window and its proof leaves (all read from the frozen search spec)."""

    start: date
    end: date
    validation_start: date
    validation_end: date
    holdout_start: date
    decision_days: tuple[date, ...]

    @property
    def days(self) -> int:
        """The number of decision days."""
        return len(self.decision_days)

    def assert_inside(self) -> None:
        """Refuse a window outside the validation region or reaching the holdout."""
        if not (self.validation_start <= self.start <= self.end <= self.validation_end):
            raise PaperTapeError(
                f"the paper window {self.start}..{self.end} is not inside the validation region "
                f"{self.validation_start}..{self.validation_end}"
            )
        if not self.end < self.holdout_start:
            raise PaperTapeError(
                f"the paper window ends {self.end}, not strictly before the holdout "
                f"{self.holdout_start}"
            )
        for day in self.decision_days:
            if day < self.start or day > self.end:
                raise PaperTapeError(f"decision day {day} lies outside the window")
            if day >= self.holdout_start:
                raise PaperTapeError(
                    f"decision day {day} is at or after the holdout start {self.holdout_start}"
                )


def _spec_date(spec: SearchSpec, path: str) -> date:
    value = spec.value(path)
    if not isinstance(value, str):
        raise PaperTapeError(f"{path}: expected an ISO date string, got {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise PaperTapeError(f"{path}: {value!r} is not an ISO date ({exc})") from None


def paper_window(spec: SearchSpec) -> PaperWindow:
    """Build the window from the frozen partition leaves, and prove its placement.

    The window is the **validation region** itself (PD30): the run covers every decision day from
    ``validation_start`` through ``validation_end``. The returned object carries the leaves the
    record cites and has already asserted the strict-before-holdout ordering.
    """
    start = _spec_date(spec, "partition.validation_start")
    end = _spec_date(spec, "partition.validation_end")
    holdout = _spec_date(spec, "partition.holdout_start")
    days: list[date] = []
    cursor = start
    while cursor <= end:
        days.append(cursor)
        cursor += timedelta(days=1)
    window = PaperWindow(
        start=start,
        end=end,
        validation_start=start,
        validation_end=end,
        holdout_start=holdout,
        decision_days=tuple(days),
    )
    window.assert_inside()
    return window


# ---------------------------------------------------------------------------- manifest projection
def sha256_file(path: Path) -> str:
    """The SHA-256 of a file, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cite_path(path: Path, *, data_root: Path) -> str:
    """A repository-relative citation: ``data/...`` for the tape, otherwise the repo path."""
    resolved = path.resolve()
    root = data_root.resolve()
    if resolved.is_relative_to(root):
        return f"data/{(resolved.relative_to(root)).as_posix()}"
    repo = REPO.resolve()
    if resolved.is_relative_to(repo):
        return resolved.relative_to(repo).as_posix()
    return path.name


def cite_embedded_paths(value: object, *, data_root: Path) -> object:
    """Replace every embedded absolute-path string with its repository-relative citation.

    The PB5 loader records the universe report's own path in its terms tier; a committed record
    never carries an absolute path, so the tape boundary cites it (and any other embedded path)
    relative to the data/repo roots.
    """
    if isinstance(value, str) and value.startswith("/"):
        return cite_path(Path(value), data_root=data_root)
    if isinstance(value, Mapping):
        return {
            str(key): cite_embedded_paths(item, data_root=data_root) for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [cite_embedded_paths(item, data_root=data_root) for item in value]
    return value


def _payload(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise PaperTapeError(f"the manifest is missing: {path}")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict) or not isinstance(loaded.get("entries"), list):
        raise PaperTapeError(f"{path}: no entries list")
    return loaded


def _entry_period(entry: Mapping[str, Any]) -> str:
    return str(entry.get("period", ""))


def _entry_feed(entry: Mapping[str, Any]) -> str:
    return str(entry.get("feed", "um_klines"))


def _entry_kind(entry: Mapping[str, Any]) -> str:
    return str(entry.get("period_kind", "month"))


def project_manifest_entries(
    payload: Mapping[str, Any],
    *,
    feeds: Sequence[str],
    first_month: str,
    last_month: str,
    include_daily: Sequence[str] = (),
) -> list[Mapping[str, Any]]:
    """The entries of ``feeds`` inside ``first_month..last_month`` (a pure projection).

    A feed named in ``include_daily`` keeps both monthly and daily entries; the others keep the
    monthly entries only. The projection preserves every field of each selected entry.
    """
    wanted = set(feeds)
    daily_feeds = set(include_daily)
    out: list[Mapping[str, Any]] = []
    for raw in payload.get("entries", []):
        if not isinstance(raw, Mapping):
            raise PaperTapeError("a manifest entry is not a mapping")
        feed = _entry_feed(raw)
        if feed not in wanted:
            continue
        period = _entry_period(raw)
        if not (first_month <= period <= last_month):
            continue
        kind = _entry_kind(raw)
        if kind == "day" and feed not in daily_feeds:
            continue
        out.append(raw)
    return out


def _write_projected_manifest(
    source: Mapping[str, Any], entries: Sequence[Mapping[str, Any]], path: Path
) -> None:
    payload = {key: value for key, value in source.items() if key != "entries"}
    payload["entries"] = list(entries)
    path.write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")), encoding="utf-8")


def _entry_key(entry: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(entry.get("symbol", "")),
        _entry_period(entry),
        str(entry.get("snapshot_id", "")),
        str(entry.get("sha256", "")),
    )


# --------------------------------------------------------------------------------------- identity
@dataclass(frozen=True)
class TapeIdentity:
    """The tape's pins and the measured projection facts the record carries."""

    complete_manifest_path: str
    complete_manifest_sha256: str
    pb5_manifest_path: str
    pb5_manifest_sha256: str
    world_hash: str
    world_hash_source: str
    membership_log_path: str
    membership_log_sha256: str
    funding_manifest_path: str
    funding_manifest_sha256: str
    mark_manifest_path: str
    mark_manifest_sha256: str
    exchange_info_path: str
    exchange_info_sha256: str
    spot_exchange_info_path: str
    spot_exchange_info_sha256: str
    projected_entries_in_span: int
    daily_entries_in_span: int
    monthly_entries_compared: int
    monthly_entry_differences: tuple[str, ...]
    entries_at_or_after_holdout_excluded: int
    loaded_rows_at_or_after_holdout: int
    loaded: Mapping[str, int]
    terms_tiers: Mapping[str, Any]

    def as_mapping(self) -> Mapping[str, object]:
        """The JSON-safe identity block."""
        return MappingProxyType(
            {
                "complete_tape": {
                    "path": self.complete_manifest_path,
                    "sha256": self.complete_manifest_sha256,
                },
                "pb5_inputs_manifest": {
                    "path": self.pb5_manifest_path,
                    "sha256": self.pb5_manifest_sha256,
                },
                "world_hash": self.world_hash,
                "world_hash_source": self.world_hash_source,
                "membership_log": {
                    "path": self.membership_log_path,
                    "sha256": self.membership_log_sha256,
                },
                "funding_manifest": {
                    "path": self.funding_manifest_path,
                    "sha256": self.funding_manifest_sha256,
                },
                "mark_manifest": {
                    "path": self.mark_manifest_path,
                    "sha256": self.mark_manifest_sha256,
                },
                "exchange_info": {
                    "path": self.exchange_info_path,
                    "sha256": self.exchange_info_sha256,
                },
                "spot_exchange_info": {
                    "path": self.spot_exchange_info_path,
                    "sha256": self.spot_exchange_info_sha256,
                },
                "projection": {
                    "rule": (
                        f"um_klines and spot_klines monthly entries in "
                        f"{LEDGER_FIRST_MONTH}..{LEDGER_LAST_MONTH} (monthly only; no daily entry)"
                    ),
                    "projected_entries_in_span": self.projected_entries_in_span,
                    "daily_entries_in_span": self.daily_entries_in_span,
                    "monthly_entries_compared": self.monthly_entries_compared,
                    "monthly_entry_differences": list(self.monthly_entry_differences),
                    "entries_at_or_after_holdout_excluded": (
                        self.entries_at_or_after_holdout_excluded
                    ),
                    "loaded_rows_at_or_after_holdout": self.loaded_rows_at_or_after_holdout,
                },
                "loaded": dict(self.loaded),
                "terms_tiers": dict(self.terms_tiers),
            }
        )


# ------------------------------------------------------------------------------------------ tape
@dataclass(frozen=True)
class PaperTape:
    """Everything the paper replay reads: the rule inputs, the medians and the ledger terms."""

    window: PaperWindow
    inputs: BaselineInputs
    medians: Mapping[date, Mapping[str, Fraction]]
    ledger_terms: Mapping[str, InstrumentTerms]
    last_usable_day: Mapping[str, date]
    archive_periods: Mapping[str, frozenset[tuple[int, int]]]
    identity: TapeIdentity
    daily_close: Mapping[str, Mapping[date, Fraction]] = field(
        default_factory=lambda: MappingProxyType({})
    )

    def close_on(self, instrument_id: str, day: date) -> Fraction | None:
        """The instrument's usable close on ``day`` (``None`` = no usable bar; never zero)."""
        bars = self.inputs.daily_bars.get(instrument_id, ())
        for bar in bars:
            if bar.day_utc == day and bar.usable and bar.close_usd is not None:
                return bar.close_usd
            if bar.day_utc > day:
                break
        return None

    def last_close_at_or_before(
        self, instrument_id: str, day: date
    ) -> tuple[date, Fraction] | None:
        """The latest usable close on or before ``day`` and its day (a valuation observation)."""
        best: tuple[date, Fraction] | None = None
        for bar in self.inputs.daily_bars.get(instrument_id, ()):
            if bar.day_utc > day:
                break
            if bar.usable and bar.close_usd is not None:
                best = (bar.day_utc, bar.close_usd)
        return best

    def fill_bar(self, instrument_id: str, day: date) -> HourlyBar | None:
        """The PD20 fill bar of ``day`` (opens 01:00Z)."""
        return self.inputs.hourly_bar(instrument_id, datetime.combine(day, time(1, 0), tzinfo=UTC))

    def mark_bar(self, instrument_id: str, instant: datetime) -> HourlyBar | None:
        """The venue mark bar opening at ``instant`` (``markPriceKlines``), if it was loaded."""
        return self.inputs.hourly_bar(instrument_id, instant)


# ------------------------------------------------------------------------------ terms building
_QUOTE_ASSETS: Final = ("USDT", "USDC", "FDUSD", "TUSD", "BUSD", "TRY", "EUR", "BTC", "ETH", "BNB")


def _symbol_assets(symbol: str) -> tuple[str, str]:
    for quote in _QUOTE_ASSETS:
        if symbol.endswith(quote) and len(symbol) > len(quote):
            return symbol[: -len(quote)], quote
    raise PaperTapeError(f"{symbol}: no declared stablecoin quote suffix")


def _filter_value(row: Mapping[str, Any], family: str, key: str) -> Fraction | None:
    for item in row.get("filters", []):
        if isinstance(item, Mapping) and item.get("filterType") == family and key in item:
            return Fraction(str(item[key]))
    return None


def _multiplier_of(symbol: str) -> int:
    """PD7's denomination-scaling rule: a ``1000X`` name carries a 1000 multiplier."""
    return 1000 if symbol.startswith("1000") else 1


def _funding_interval(inputs: BaselineInputs, instrument_id: str) -> int | None:
    rows = inputs.funding.get(instrument_id, ())
    return rows[0].interval_hours if rows else None


def _exchange_rows(path: Path, *, spot: bool) -> dict[str, Mapping[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("symbols") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows:
        raise PaperTapeError(f"{path}: no symbols list")
    out: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        contract = row.get("contractType")
        if spot and contract not in (None, "SPOT"):
            continue
        if not spot and contract != "PERPETUAL":
            continue
        symbol = str(row.get("symbol", ""))
        if symbol:
            out[symbol] = row
    return out


def _build_ledger_terms(
    inputs: BaselineInputs,
    *,
    exchange_info: Path,
    spot_exchange_info: Path,
    universe_report: Path,
    keep: set[str],
) -> Mapping[str, InstrumentTerms]:
    """Map the panel terms onto the ledger's typed terms (venue numbers only).

    Current instruments take their tick size from the venue's own ``PRICE_FILTER``; a delisted
    contract absent from the snapshots takes the PB2 universe report's published lot step and
    minimum notional and the spec's conservative archive-tier tick (the coarsest tick among the
    current instruments sharing the quote). The multiplier is PD7's 1000X rule. Nothing is
    substituted silently: an instrument with no derivable terms refuses.
    """
    um_rows = _exchange_rows(exchange_info, spot=False)
    spot_rows = _exchange_rows(spot_exchange_info, spot=True)
    universe = json.loads(universe_report.read_text(encoding="utf-8"))
    published: dict[str, Mapping[str, Any]] = {}
    rows = universe.get("instruments") if isinstance(universe, dict) else None
    if not isinstance(rows, list):
        raise PaperTapeError(f"{universe_report}: no instruments list")
    for row in rows:
        if isinstance(row, Mapping) and isinstance(row.get("symbol"), str):
            published[str(row["symbol"])] = row
    # the spec's archive-tier tick: the coarsest tick among the current instruments of each quote
    coarsest: dict[str, Fraction] = {}
    for symbol, row in um_rows.items():
        tick = _filter_value(row, "PRICE_FILTER", "tickSize")
        if tick is None:
            continue
        try:
            _, quote = _symbol_assets(symbol)
        except PaperTapeError:
            continue
        coarsest[quote] = max(coarsest.get(quote, tick), tick)
    out: dict[str, InstrumentTerms] = {}
    for instrument_id in sorted(keep):
        panel = inputs.terms.get(instrument_id)
        if panel is None:
            raise PaperTapeError(f"{instrument_id}: no panel terms (the loader dropped it)")
        symbol = panel.symbol
        venue = instrument_id.split(":")[0]
        is_spot = panel.is_spot
        row = (spot_rows if is_spot else um_rows).get(symbol)
        if row is None and is_spot and symbol.endswith("_SPOT"):
            row = spot_rows.get(symbol.removesuffix("_SPOT"))
        if row is not None:
            base = str(row.get("baseAsset") or "")
            quote = str(row.get("quoteAsset") or "")
            tick = _filter_value(row, "PRICE_FILTER", "tickSize")
        else:
            if is_spot:
                raise PaperTapeError(f"{instrument_id}: a spot leg has no current venue row")
            bare = symbol
            try:
                base, quote = _symbol_assets(bare)
            except PaperTapeError as exc:
                raise PaperTapeError(f"{instrument_id}: {exc}") from exc
            tick = coarsest.get(quote)
            published_row = published.get(symbol)
            if published_row is None:
                raise PaperTapeError(
                    f"{instrument_id}: absent from both the exchangeInfo snapshot and the PB2 "
                    "universe report; its execution terms are not sourced"
                )
        if tick is None or tick <= 0:
            raise PaperTapeError(f"{instrument_id}: no venue tick size is sourced")
        if not base or not quote:
            raise PaperTapeError(f"{instrument_id}: the venue row names no base/quote asset")
        interval = _funding_interval(inputs, instrument_id)
        if not is_spot and interval is None:
            raise PaperTapeError(
                f"{instrument_id}: no realized funding row is loaded, so the perpetual's funding "
                "interval is not sourced"
            )
        out[instrument_id] = InstrumentTerms(
            instrument_id=instrument_id,
            symbol=symbol,
            venue=venue,
            base_asset=base,
            quote_asset=quote,
            settlement_currency=quote,
            multiplier=_multiplier_of(symbol),
            lot_step=panel.lot_step,
            tick_size=tick,
            min_notional=panel.min_notional_usd,
            funding_interval_hours=None if is_spot else interval,
            is_spot=is_spot,
        )
    return MappingProxyType(out)


# ------------------------------------------------------------------------------------------ load
def _filter_membership_log(source: Path, *, first_day: date, last_day: date, out_path: Path) -> int:
    """Write the eligible rows of the window (plus the lagged day) as a deterministic gzip."""
    kept = 0
    with (
        gzip.open(source, "rt", encoding="utf-8") as reader,
        out_path.open("wb") as raw_file,
        gzip.GzipFile(filename="", mode="wb", mtime=0, fileobj=raw_file) as raw,
    ):
        for line in reader:
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, Mapping) or "decision_time_utc" not in row:
                raise PaperTapeError(f"{source}: a row is not a universe_member record")
            day = datetime.fromisoformat(
                str(row["decision_time_utc"]).replace("Z", "+00:00")
            ).date()
            if not (first_day <= day <= last_day):
                continue
            if not row.get("eligible"):
                continue
            raw.write((json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode())
            kept += 1
    return kept


def _trim_inputs(inputs: BaselineInputs, window: PaperWindow, keep: set[str]) -> BaselineInputs:
    """Keep the rule inputs the window needs (the loader may have read a wider tape)."""
    first_hour = datetime.combine(window.start - timedelta(days=1), time(0, 0), tzinfo=UTC)
    last_hour = datetime.combine(window.end, time(23, 0), tzinfo=UTC)
    funding_first = datetime.combine(window.start - timedelta(days=8), time(0, 0), tzinfo=UTC)
    daily = {
        instrument_id: tuple(bar for bar in bars if date(2023, 6, 1) <= bar.day_utc <= window.end)
        for instrument_id, bars in inputs.daily_bars.items()
        if instrument_id in keep
    }
    hourly = {
        instrument_id: tuple(bar for bar in bars if first_hour <= bar.open_time_utc <= last_hour)
        for instrument_id, bars in inputs.hourly_bars.items()
        if instrument_id in keep
    }
    marks = {
        instrument_id: tuple(bar for bar in bars if funding_first <= bar.open_time_utc <= last_hour)
        for instrument_id, bars in inputs.mark_bars.items()
        if instrument_id in keep
    }
    funding = {
        instrument_id: tuple(row for row in rows if funding_first <= row.calc_time_utc <= last_hour)
        for instrument_id, rows in inputs.funding.items()
        if instrument_id in keep
    }
    eligibility = {
        day: ids
        for day, ids in inputs.eligibility.items()
        if window.start - timedelta(days=1) <= day <= window.end
    }
    if not eligibility:
        raise PaperTapeError("the membership log carries no eligible day inside the window")
    terms = {
        instrument_id: row for instrument_id, row in inputs.terms.items() if instrument_id in keep
    }
    return replace(
        inputs,
        daily_bars=MappingProxyType(daily),
        hourly_bars=MappingProxyType(hourly),
        mark_bars=MappingProxyType(marks),
        funding=MappingProxyType(funding),
        eligibility=MappingProxyType(eligibility),
        terms=MappingProxyType(terms),
    )


def _monthly_periods(
    payload: Mapping[str, Any], keep: set[str]
) -> Mapping[str, frozenset[tuple[int, int]]]:
    """Every monthly period the complete tape archives for each kept instrument."""
    periods: dict[str, set[tuple[int, int]]] = {}
    for raw in payload.get("entries", []):
        if not isinstance(raw, Mapping):
            continue
        if _entry_feed(raw) != "um_klines" or _entry_kind(raw) != "month":
            continue
        symbol = str(raw.get("symbol", ""))
        instrument_id = f"binance_usdm:{symbol}"
        if instrument_id not in keep:
            continue
        period = _entry_period(raw)
        if len(period) == 7 and period[4] == "-":
            periods.setdefault(instrument_id, set()).add((int(period[:4]), int(period[5:7])))
    return MappingProxyType(
        {instrument_id: frozenset(values) for instrument_id, values in periods.items()}
    )


def _terms_tiers_cited(terms: Mapping[str, Any], *, data_root: Path) -> Mapping[str, Any]:
    """The loader's terms-tier record with every embedded path cited repository-relatively."""
    cited = cite_embedded_paths(dict(terms), data_root=data_root)
    if not isinstance(cited, Mapping):
        raise PaperTapeError("the loader's terms tiers are not a mapping")
    return MappingProxyType({str(key): value for key, value in cited.items()})


def _phase1_data_version(record_path: Path) -> tuple[str, str]:
    """The complete tape's manifest and world pins, read from the Phase-1 record's group 2."""
    if not record_path.is_file():
        raise PaperTapeError(f"the Phase-1 record is missing: {record_path}")
    record = json.loads(record_path.read_text(encoding="utf-8"))
    groups = record.get("data_version", {}).get("groups")
    if not isinstance(groups, list) or len(groups) < 2:
        raise PaperTapeError(f"{record_path}: no data_version group for the complete tape")
    group = groups[1]
    if not isinstance(group, Mapping):
        raise PaperTapeError(f"{record_path}: data_version group is not a mapping")
    manifest = str(group.get("klines_manifest", ""))
    world = str(group.get("world_hash", ""))
    if len(manifest) != 64 or len(world) != 64:
        raise PaperTapeError(f"{record_path}: the complete-tape pins are not sha256 digests")
    return manifest, world


def load_paper_tape(
    *,
    window: PaperWindow,
    data_root: Path | str = DEFAULT_DATA_ROOT,
    complete_manifest: Path | str = DEFAULT_COMPLETE_MANIFEST,
    pb5_manifest: Path | str = DEFAULT_PB5_MANIFEST,
    funding_manifest: Path | str = DEFAULT_FUNDING_MANIFEST,
    mark_manifest: Path | str = DEFAULT_MARK_MANIFEST,
    membership_log: Path | str = DEFAULT_MEMBERSHIP_LOG,
    exchange_info: Path | str = DEFAULT_EXCHANGE_INFO,
    spot_exchange_info: Path | str = DEFAULT_SPOT_EXCHANGE_INFO,
    universe_report: Path | str = DEFAULT_UNIVERSE_REPORT,
    phase1_record: Path | str = REPO / "reports/phase1/phase1_record.json",
    crypto_spec: Path | str = REPO / "specs/crypto_spec.yaml",
) -> PaperTape:
    """Read the complete tape's window through the PB5 loader and pin every identity.

    Raises:
        PaperTapeError: a pin differs, the projection is not equivalent, or the window reaches
            the holdout.
    """
    window.assert_inside()
    data = Path(data_root)
    complete_path = Path(complete_manifest)
    pb5_path = Path(pb5_manifest)
    fund_path = Path(funding_manifest)
    mark_path = Path(mark_manifest)
    log_path = Path(membership_log)
    exchange_path = Path(exchange_info)
    spot_exchange_path = Path(spot_exchange_info)
    universe_path = Path(universe_report)
    crypto_spec_path = Path(crypto_spec)

    expected_complete, expected_world = _phase1_data_version(Path(phase1_record))
    complete_sha = sha256_file(complete_path)
    if complete_sha != expected_complete:
        raise PaperTapeError(
            f"{complete_path}: sha256 {complete_sha} is not the Phase-1 complete-tape pin "
            f"{expected_complete}"
        )
    pb5_sha = sha256_file(pb5_path)
    complete_payload = _payload(complete_path)
    pb5_payload = _payload(pb5_path)
    span_first = f"{LEDGER_FIRST_MONTH}"
    span_last = f"{LEDGER_LAST_MONTH}"
    projected_klines = project_manifest_entries(
        complete_payload,
        feeds=("um_klines", "spot_klines"),
        first_month=span_first,
        last_month=span_last,
        include_daily=(),
    )
    projected_pb5 = project_manifest_entries(
        pb5_payload,
        feeds=("um_klines", "spot_klines"),
        first_month=span_first,
        last_month=span_last,
        include_daily=(),
    )
    complete_monthly = {_entry_key(entry) for entry in projected_klines}
    pb5_monthly = {_entry_key(entry) for entry in projected_pb5}
    differences = tuple(
        sorted(
            f"{key[0]} {key[1]} {key[2]}"
            for key in complete_monthly.symmetric_difference(pb5_monthly)
        )
    )
    daily_in_span = tuple(
        entry
        for entry in complete_payload.get("entries", [])
        if isinstance(entry, Mapping)
        and _entry_feed(entry) in ("um_klines", "spot_klines")
        and _entry_kind(entry) == "day"
        and span_first <= _entry_period(entry) <= span_last
    )
    if differences:
        raise PaperTapeError(
            "the complete tape's projected monthly entries differ from the PB5 inputs manifest's: "
            + ", ".join(differences[:5])
        )
    if daily_in_span:
        raise PaperTapeError(
            "the complete tape carries daily entries inside the loaded span; the PB5 loader's "
            "monthly contract cannot merge them without a measured re-run of the frozen artefact"
        )

    spec: CryptoSpec = load_frozen_crypto_spec(crypto_spec_path)
    with tempfile.TemporaryDirectory(prefix="aiquant-paper-") as temporary:
        temp = Path(temporary)
        klines_projection = temp / "klines_manifest.json"
        _write_projected_manifest(complete_payload, projected_klines, klines_projection)
        funding_projected = project_manifest_entries(
            _payload(fund_path),
            feeds=("um_funding_rate",),
            first_month=FUNDING_FIRST_MONTH,
            last_month=span_last,
            include_daily=(),
        )
        mark_projected = project_manifest_entries(
            _payload(mark_path),
            feeds=("um_mark_price_klines",),
            first_month=FUNDING_FIRST_MONTH,
            last_month=span_last,
            include_daily=(),
        )
        funding_projection = temp / "funding_manifest.json"
        mark_projection = temp / "mark_manifest.json"
        _write_projected_manifest(_payload(fund_path), funding_projected, funding_projection)
        _write_projected_manifest(_payload(mark_path), mark_projected, mark_projection)
        membership_projection = temp / "membership.jsonl.gz"
        _filter_membership_log(
            log_path,
            first_day=window.start - timedelta(days=1),
            last_day=window.end,
            out_path=membership_projection,
        )
        real: RealData = load_real_inputs(
            spec=spec,
            spec_path=crypto_spec_path,
            membership_log=membership_projection,
            klines_manifest=klines_projection,
            funding_manifest=funding_projection,
            mark_manifest=mark_projection,
            exchange_info=exchange_path,
            raw_root=data / "raw",
            spot_exchange_info=spot_exchange_path,
            universe_report=universe_path,
            spot_klines_manifest=None,
        )
    inputs = real.inputs
    keep = (
        {instrument_id for ids in inputs.eligibility.values() for instrument_id in ids}
        | {"binance_usdm:BTCUSDT", "binance_usdm:ETHUSDT"}
        | {
            "binance_spot:BTCUSDT_SPOT",
            "binance_spot:ETHUSDT_SPOT",
        }
    )
    present = set(inputs.terms)
    keep &= present
    keep |= {
        instrument_id
        for instrument_id in present
        if instrument_id.endswith(":BTCUSDT_SPOT") or instrument_id.endswith(":ETHUSDT_SPOT")
    }
    trimmed = _trim_inputs(inputs, window, keep)
    ledger_terms = _build_ledger_terms(
        trimmed,
        exchange_info=exchange_path,
        spot_exchange_info=spot_exchange_path,
        universe_report=universe_path,
        keep=keep,
    )
    # the holdout boundary: no loaded row may reach it (measured over every loaded series)
    loaded_rows_at_or_after_holdout = (
        sum(
            1
            for bars in trimmed.daily_bars.values()
            for bar in bars
            if bar.day_utc >= window.holdout_start
        )
        + sum(
            1
            for bars in trimmed.hourly_bars.values()
            for bar in bars
            if bar.open_time_utc.date() >= window.holdout_start
        )
        + sum(
            1
            for bars in trimmed.mark_bars.values()
            for bar in bars
            if bar.open_time_utc.date() >= window.holdout_start
        )
        + sum(
            1
            for rows in trimmed.funding.values()
            for row in rows
            if row.calc_time_utc.date() >= window.holdout_start
        )
    )
    if loaded_rows_at_or_after_holdout:
        raise PaperTapeError(
            f"{loaded_rows_at_or_after_holdout} loaded rows are dated at or after the holdout "
            f"start {window.holdout_start}"
        )
    # the projection excludes every manifest entry at or after the holdout month (measured)
    holdout_month = window.holdout_start.strftime("%Y-%m")
    entries_at_or_after_holdout_excluded = sum(
        1
        for entry in complete_payload.get("entries", [])
        if isinstance(entry, Mapping)
        and _entry_feed(entry) in ("um_klines", "spot_klines")
        and _entry_period(entry) >= holdout_month
    )
    daily_close = MappingProxyType(
        {
            instrument_id: MappingProxyType(
                {
                    bar.day_utc: bar.close_usd
                    for bar in bars
                    if bar.usable and bar.close_usd is not None
                }
            )
            for instrument_id, bars in trimmed.daily_bars.items()
        }
    )
    last_usable = MappingProxyType({name: max(series) for name, series in daily_close.items()})
    archive_periods = _monthly_periods(complete_payload, present)
    medians = MappingProxyType(
        {
            day: MappingProxyType(dict(values))
            for day, values in real.participation_medians.items()
            if window.start <= day <= window.end
        }
    )
    identity = TapeIdentity(
        complete_manifest_path=cite_path(complete_path, data_root=data),
        complete_manifest_sha256=complete_sha,
        pb5_manifest_path=cite_path(pb5_path, data_root=data),
        pb5_manifest_sha256=pb5_sha,
        world_hash=expected_world,
        world_hash_source=(
            "reports/phase1/phase1_record.json data_version.groups[1] (D160's complete tape)"
        ),
        membership_log_path=cite_path(log_path, data_root=data),
        membership_log_sha256=sha256_file(log_path),
        funding_manifest_path=cite_path(fund_path, data_root=data),
        funding_manifest_sha256=sha256_file(fund_path),
        mark_manifest_path=cite_path(mark_path, data_root=data),
        mark_manifest_sha256=sha256_file(mark_path),
        exchange_info_path=cite_path(exchange_path, data_root=data),
        exchange_info_sha256=sha256_file(exchange_path),
        spot_exchange_info_path=cite_path(spot_exchange_path, data_root=data),
        spot_exchange_info_sha256=sha256_file(spot_exchange_path),
        projected_entries_in_span=len(projected_klines),
        daily_entries_in_span=len(daily_in_span),
        monthly_entries_compared=len(complete_monthly),
        monthly_entry_differences=differences,
        entries_at_or_after_holdout_excluded=entries_at_or_after_holdout_excluded,
        loaded_rows_at_or_after_holdout=loaded_rows_at_or_after_holdout,
        loaded=MappingProxyType(
            {
                "daily_bars": int(real.daily_bars_loaded),
                "hourly_fill_bars": int(real.hourly_fill_bars_loaded),
                "mark_bars": int(real.mark_bars_loaded),
                "funding_rows": int(real.funding_rows_loaded),
            }
        ),
        terms_tiers=_terms_tiers_cited(real.terms_sources, data_root=data),
    )
    return PaperTape(
        window=window,
        inputs=trimmed,
        medians=medians,
        ledger_terms=ledger_terms,
        last_usable_day=last_usable,
        archive_periods=archive_periods,
        identity=identity,
        daily_close=daily_close,
    )
