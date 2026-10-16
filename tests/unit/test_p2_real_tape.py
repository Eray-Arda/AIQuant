"""The real tape's daily archives: the P1-REAL-0008 blocker's fix, verified on this checkout.

Authority: `specs/p2_design.md` §17 (the daily-archive integration). The search could promote
nothing because every evaluated candidate of P1-REAL-0006/0007/0008 died on the declared
feasibility screen `unresolved_terminal_positions`, whose measured cause was this: the panel's
`bars_daily` carried **no row at all** for 38 eligible instrument-days — 18 on 2022-02-26 and 20 on
2022-04-01 — because the venue's `um_klines` **monthly** archives for 2022-02 (ends 02-25) and
2022-04 (starts 04-03) omit days the venue itself publishes as **daily** files, which the PB1
backfill downloaded into the merged manifest. `site.build_bar_tables` now merges the two per
instrument-hour (the monthly archive wins; a daily entry fills only what it lacks).

This module is the real-tape proof. It lives **outside** `tests/unit/phase1/` on purpose: that
package is scanned by its own `test_no_phase1_test_names_a_data_path`, which forbids any P2 test
from naming the gitignored data zone. Like the WP5 French rows' snapshot layer, it is
**presence-conditional**: when this checkout does not carry the gitignored artifacts the test
skips — an environment condition, never a weakened assertion. Nothing here writes, and no live
call is made.

What it pins, on the tape itself (both the manifest and the PB2 log are immutable snapshots):

* the merged manifest is the staged backfill artifact (`b466046c…`), and the PB5 inputs manifest
  the chain read (`4bc5cee3…`) is untouched beside it;
* the PB2 log's digest is the one the campaign receipt pinned (`e3fbe2a2…`): the eligibility sets
  are a separate source that this package does **not** rebuild;
* the two days' eligible sets are the log's own (50 names each), and the instrument-days the
  monthly coverage lacks are exactly the pinned 18 and 20;
* the monthly-only read prices **none** of those 38 instrument-days (the pre-fix world's own
  shape), and the union read prices **all** of them as usable 24/24 bars.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from datetime import date
from pathlib import Path

import pytest

from aiquant.nulls.real_fit import KlinesEntry, read_klines_manifest
from aiquant.nulls.tables import render_bool
from aiquant.phase1.site import ArchiveReader, BarTables, build_bar_tables, span_days

#: The repository root the gitignored tape is read from. `AIQUANT_REPO_ROOT` declares it
#: explicitly — the tape is not committed, so a test running from a git worktree (whose own
#: checkout carries no `data/`) can be pointed at the checkout that does; nothing else reads it.
REPO = Path(os.environ.get("AIQUANT_REPO_ROOT", Path(__file__).resolve().parents[2]))
MERGED_MANIFEST = (
    REPO
    / "data"
    / "reports"
    / "pb1"
    / "census"
    / "staged"
    / "pb5_inputs_klines_manifest_with_backfill.json"
)
LIVE_MANIFEST = REPO / "data" / "reports" / "pb5" / "inputs" / "klines_manifest.json"
MEMBERSHIP_LOG = REPO / "data" / "reports" / "pb2" / "membership_log.jsonl.gz"
RAW_ROOT = REPO / "data" / "raw"
PROVIDER = "binance"

#: The merged PB1 artifact the site now reads (the backfill's hole-filling days included).
MERGED_MANIFEST_SHA256 = "b466046c4a660414c818aae4830e08e6517025d83c0241578f64b76fd6972a5d"
#: The PB5 inputs manifest the campaigns up to P1-REAL-0008 read (restored byte-for-byte, D155);
#: this package does not move it: it is the staged artifact that becomes the live input.
LIVE_MANIFEST_SHA256 = "4bc5cee3136b917129a328802715c7739376eb0a08c1d907cb63486c9b78464c"
#: The PB2 membership log's digest — the record's own `source_membership_log` pin (unchanged: the
#: eligibility sets are not rebuilt by the tape fix).
MEMBERSHIP_LOG_SHA256 = "e3fbe2a26791efd21127338db66696cb16ac24251b341b983e45524bd52d034a"

#: The two decision days the monthly archives left unpriced (the measured 0008 defect).
DEFECT_DAYS: tuple[str, ...] = ("2022-02-26", "2022-04-01")
#: The monthly archives' own periods that carry (or omit) those days.
DEFECT_MONTHS: tuple[str, ...] = ("2022-02", "2022-04")
#: Every eligible name of each day, exactly as the PB2 log published it (50 each).
ELIGIBLE_ON: dict[str, tuple[str, ...]] = {
    "2022-02-26": (
        "1000SHIBUSDT",
        "AAVEUSDT",
        "ADAUSDT",
        "ALGOUSDT",
        "ALICEUSDT",
        "ARUSDT",
        "ATOMUSDT",
        "AVAXUSDT",
        "AXSUSDT",
        "BCHUSDT",
        "BLZUSDT",
        "BNBUSDT",
        "BTCUSDT",
        "CELRUSDT",
        "CHRUSDT",
        "CHZUSDT",
        "CRVUSDT",
        "DOGEUSDT",
        "DOTUSDT",
        "DYDXUSDT",
        "EGLDUSDT",
        "ENJUSDT",
        "EOSUSDT",
        "ETCUSDT",
        "ETHUSDT",
        "FILUSDT",
        "FTMUSDT",
        "GALAUSDT",
        "ICPUSDT",
        "KNCUSDT",
        "LINKUSDT",
        "LRCUSDT",
        "LTCUSDT",
        "LUNAUSDT",
        "MANAUSDT",
        "MATICUSDT",
        "NEARUSDT",
        "ONEUSDT",
        "SANDUSDT",
        "SOLUSDT",
        "SUSHIUSDT",
        "THETAUSDT",
        "TRXUSDT",
        "UNIUSDT",
        "VETUSDT",
        "WAVESUSDT",
        "XLMUSDT",
        "XRPUSDT",
        "XTZUSDT",
        "ZECUSDT",
    ),
    "2022-04-01": (
        "1000SHIBUSDT",
        "AAVEUSDT",
        "ADAUSDT",
        "ALGOUSDT",
        "ALICEUSDT",
        "ARUSDT",
        "ATOMUSDT",
        "AVAXUSDT",
        "AXSUSDT",
        "BCHUSDT",
        "BNBUSDT",
        "BTCUSDT",
        "CHZUSDT",
        "CRVUSDT",
        "DOGEUSDT",
        "DOTUSDT",
        "DYDXUSDT",
        "EGLDUSDT",
        "ENSUSDT",
        "EOSUSDT",
        "ETCUSDT",
        "ETHUSDT",
        "FILUSDT",
        "FTMUSDT",
        "GALAUSDT",
        "GRTUSDT",
        "ICPUSDT",
        "KNCUSDT",
        "LINKUSDT",
        "LRCUSDT",
        "LTCUSDT",
        "LUNAUSDT",
        "MANAUSDT",
        "MATICUSDT",
        "NEARUSDT",
        "OGNUSDT",
        "ONEUSDT",
        "PEOPLEUSDT",
        "RUNEUSDT",
        "SANDUSDT",
        "SOLUSDT",
        "SUSHIUSDT",
        "THETAUSDT",
        "TRXUSDT",
        "UNIUSDT",
        "VETUSDT",
        "WAVESUSDT",
        "XRPUSDT",
        "XTZUSDT",
        "ZECUSDT",
    ),
}
#: The eligible instrument-days the monthly coverage lacked: the 38 the union must price.
UNPRICED_ON: dict[str, tuple[str, ...]] = {
    "2022-02-26": (
        "FILUSDT",
        "FTMUSDT",
        "KNCUSDT",
        "LRCUSDT",
        "LTCUSDT",
        "LUNAUSDT",
        "MANAUSDT",
        "NEARUSDT",
        "ONEUSDT",
        "SANDUSDT",
        "SOLUSDT",
        "SUSHIUSDT",
        "TRXUSDT",
        "VETUSDT",
        "WAVESUSDT",
        "XLMUSDT",
        "XRPUSDT",
        "ZECUSDT",
    ),
    "2022-04-01": (
        "FILUSDT",
        "FTMUSDT",
        "GRTUSDT",
        "KNCUSDT",
        "LRCUSDT",
        "LTCUSDT",
        "LUNAUSDT",
        "MANAUSDT",
        "NEARUSDT",
        "OGNUSDT",
        "ONEUSDT",
        "PEOPLEUSDT",
        "SANDUSDT",
        "SOLUSDT",
        "SUSHIUSDT",
        "TRXUSDT",
        "VETUSDT",
        "WAVESUSDT",
        "XRPUSDT",
        "ZECUSDT",
    ),
}


def _sha256_of(path: Path) -> str:
    """One file's whole-file SHA-256."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_tape() -> None:
    """Skip when the gitignored tape is absent (an environment condition, not a weak assertion)."""
    missing = [
        str(path) for path in (MERGED_MANIFEST, MEMBERSHIP_LOG, RAW_ROOT) if not path.exists()
    ]
    if missing:
        pytest.skip(f"the gitignored real tape is not in this checkout: {missing}")


def _eligible_names(day_iso: str) -> set[str]:
    """The PB2 log's own eligible instrument ids for one decision day (a streaming scan)."""
    needle = f'"decision_time_utc": "{day_iso}T'.encode()
    found: set[str] = set()
    with gzip.open(MEMBERSHIP_LOG, "rb") as handle:
        for line in handle:
            if needle not in line:
                continue
            row = json.loads(line)
            if row.get("eligible") is True:
                found.add(str(row["instrument_id"]))
    return found


def _selected_entries(*, include_daily: bool) -> tuple[KlinesEntry, ...]:
    """Every panel symbol's kline entry of the two defect months (plus the daily files)."""
    symbols = {symbol for names in UNPRICED_ON.values() for symbol in names}
    entries = read_klines_manifest(MERGED_MANIFEST, include_daily=include_daily)
    return tuple(
        entry
        for entry in entries
        if entry.symbol in symbols
        and (
            (entry.period_kind == "month" and entry.period in DEFECT_MONTHS)
            or (entry.period_kind == "day" and entry.period in DEFECT_DAYS)
        )
    )


def _bars(*, include_daily: bool) -> BarTables:
    """The site's own bar builder over the two defect days' real archives."""
    instruments = tuple(
        sorted(
            f"{PROVIDER}_usdm:{symbol}"
            for symbol in {symbol for names in UNPRICED_ON.values() for symbol in names}
        )
    )
    return build_bar_tables(
        entries=_selected_entries(include_daily=include_daily),
        reader=ArchiveReader(raw_root=RAW_ROOT, provider=PROVIDER),
        instruments=instruments,
        span_first=date(2022, 2, 26),
        span_last=date(2022, 4, 1),
        decisions=DEFECT_DAYS,
    )


def _daily_row(bars: BarTables, instrument: str, day_iso: str) -> tuple[str, ...] | None:
    """One instrument-day's ``bars_daily`` row, or ``None`` when none was built."""
    for row in bars.daily_rows:
        if row[0] == instrument and row[3] == day_iso:
            return row
    return None


def test_the_merged_manifest_is_the_staged_backfill_and_the_pb5_inputs_manifest_is_untouched() -> (
    None
):
    """The tape the fix reads is the backfill's merged artifact; the old input keeps its bytes.

    `specs/p2_design.md` §17.3: the manifest is a **path argument**, not a code constant — the site
    records the digest it read (the receipt's `klines_manifest` pin). This pins the two facts the
    campaign identity will state: the merged file's digest (`b466046c…`) and that the PB5 inputs
    manifest the chain read is byte-for-byte what it was (`4bc5cee3…`, D155's restored pin).
    """
    _require_tape()
    assert _sha256_of(MERGED_MANIFEST) == MERGED_MANIFEST_SHA256
    assert _sha256_of(LIVE_MANIFEST) == LIVE_MANIFEST_SHA256
    assert _sha256_of(MEMBERSHIP_LOG) == MEMBERSHIP_LOG_SHA256
    document = json.loads(MERGED_MANIFEST.read_text(encoding="utf-8"))
    daily = [
        entry
        for entry in document["entries"]
        if entry.get("feed") == "um_klines" and entry.get("period_kind") == "day"
    ]
    months = {
        entry.get("period")
        for entry in document["entries"]
        if entry.get("feed") == "um_klines" and entry.get("period_kind") == "month"
    }
    assert DEFECT_MONTHS[0] in months
    assert DEFECT_MONTHS[1] in months
    for day_iso in DEFECT_DAYS:
        covered = {str(entry["symbol"]) for entry in daily if entry.get("period") == day_iso}
        assert set(UNPRICED_ON[day_iso]) <= covered, day_iso


def test_the_two_days_eligible_sets_are_the_logs_own_and_unchanged() -> None:
    """The membership log is a separate source: this package reads it and does not rebuild it."""
    _require_tape()
    assert _sha256_of(MEMBERSHIP_LOG) == MEMBERSHIP_LOG_SHA256
    for day_iso in DEFECT_DAYS:
        assert _eligible_names(day_iso) == {
            f"{PROVIDER}_usdm:{symbol}" for symbol in ELIGIBLE_ON[day_iso]
        }


def test_the_monthly_only_read_leaves_the_38_instrument_days_unpriced() -> None:
    """The pre-fix world's own shape: no row at all for those instrument-days (the screen's None).

    `screen.feasibility_screen` refuses a held position whose `world.daily_bar(...)` is `None`;
    this is that `None`, on the real archives, for exactly the 38 measured instrument-days.
    """
    _require_tape()
    bars = _bars(include_daily=False)
    for day_iso, symbols in UNPRICED_ON.items():
        for symbol in symbols:
            assert _daily_row(bars, f"{PROVIDER}_usdm:{symbol}", day_iso) is None, (symbol, day_iso)


def test_the_union_prices_every_one_of_the_38_instrument_days() -> None:
    """The fix, on the real tape: every one of the 38 is a usable 24/24 bar.

    The union is the site's own builder over the merged manifest's monthly **and** daily entries;
    the day indexes are the locked span's own, so the rows are what the rebuilt world will carry.
    """
    _require_tape()
    bars = _bars(include_daily=True)
    grid = {
        day.isoformat(): index
        for index, day in enumerate(span_days(date(2022, 2, 26), date(2022, 4, 1)))
    }
    priced = 0
    for day_iso, symbols in UNPRICED_ON.items():
        for symbol in symbols:
            instrument = f"{PROVIDER}_usdm:{symbol}"
            row = _daily_row(bars, instrument, day_iso)
            assert row is not None, (instrument, day_iso)
            assert row[6] == "24", row
            assert row[8] == render_bool(True), row
            assert row[9] == "", row
            assert row[2] == str(grid[day_iso]), row
            priced += 1
    assert priced == 38
    # ... and the eligible sets are untouched by the rebuild: the union's own price rows add
    # instrument-days, they never remove or re-decide a member
    for day_iso in DEFECT_DAYS:
        assert _eligible_names(day_iso) == {
            f"{PROVIDER}_usdm:{symbol}" for symbol in ELIGIBLE_ON[day_iso]
        }
