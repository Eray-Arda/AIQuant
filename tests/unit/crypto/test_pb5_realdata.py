"""The real-data path's readers: the streaming loader, the PD27 window and the input identities.

The PB1 archive is not committed (``data/`` is gitignored), so these tests build a **synthetic
archive slice** with the WP1 raw-zone layout the loader documents (manifest -> provider ->
snapshot directory -> one zip -> one CSV), run :func:`aiquant.crypto.baselines_cli.load_real_inputs`
over it and assert the streaming properties the review asked for: only the PB2 universe is
materialised, the settlement marks are kept only at the hours a settlement read can touch, the PD27
medians come from the 720 completed hourly bars without storing them, and the peak memory stays
bounded (measured with :mod:`tracemalloc`).
"""

from __future__ import annotations

import gzip
import json
import sys
import tracemalloc
import zipfile
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType

import pytest

from aiquant.crypto.baselines import daily as daily_module
from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    FundingRow,
    HourlyBar,
    InstrumentTerms,
)
from aiquant.crypto.baselines_cli import (
    _exchange_info_identity,
    _manifest_identity,
    _median,
    _membership_log_identity,
    _ParticipationWindow,
    load_real_inputs,
)
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.spec import load_crypto_spec

REPO_ROOT = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO_ROOT / "specs" / "crypto_spec.yaml"
PROVIDER = "binance-um-test"

_HOUR_MS = 3_600_000
#: The first archived hour (a Sunday midnight, so every UTC day has a full 24/24 set).
FIRST_HOUR = datetime(2026, 2, 1, tzinfo=UTC)


def _kline_csv(
    *,
    start_hour: datetime,
    hours: int,
    base: int,
    volume: Fraction,
    steps: tuple[int, ...] = (),
) -> str:
    """Headerless 1h kline rows (open_time ms, OHLC, volume, close_time ms, quote_volume, ...).

    The default tape alternates ``base`` and ``base x (1 + 1/25)`` on consecutive UTC days (a +/-4 %
    two-step day return, exactly the tiny-world pattern), so every derived return is a small exact
    fraction and the ledger's radical arithmetic stays on its fast path - but its 90-day cumulative
    return is exactly zero at every decision, so no trend book can be built from it.

    ``steps`` instead takes a +1/8 step on each named day (a clean decimal: 100, 112.5, 126.5625):
    the returns stay exactly ``1/8`` and ``0`` - the fixture's two-equal-steps window, whose vol
    surd has the shared radicand 14 the risk layer needs - while the 90-day cumulative return is
    positive wherever a step is inside the window, so the trend book builds and trades.
    """
    lines: list[str] = []
    steps = tuple(sorted(steps))
    for offset in range(hours):
        opened = start_hour + timedelta(hours=offset)
        open_ms = int(opened.timestamp() * 1000)
        close_ms = open_ms + _HOUR_MS - 1
        day_index = offset // 24
        taken = sum(1 for step in steps if step <= day_index)
        if steps:
            price = Fraction(base) * Fraction(9, 8) ** taken
            text = (
                str(price.numerator)
                if price.denominator == 1
                else f"{float(price):.4f}".rstrip("0").rstrip(".")
            )
        else:
            text = str(base if day_index % 2 == 0 else base * 26 // 25)
        lines.append(f"{open_ms},{text},{text},{text},{text},1,{close_ms},{volume},1,0,0,0")
    return "\n".join(lines) + "\n"


def _write_snapshot(root: Path, snapshot_id: str, name: str, text: str) -> None:
    directory = root / PROVIDER / snapshot_id
    directory.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(directory / f"{name}.zip", "w") as archive:
        archive.writestr(f"{name}.csv", text)


def _drop_hours(text: str, *, day: date, hours: tuple[int, ...]) -> str:
    """The same hourly CSV with ``hours`` of ``day`` removed: a venue hole, as the real tape has."""
    kept: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        opened = datetime.fromtimestamp(int(line.split(",")[0]) / 1000, tz=UTC)
        if opened.date() == day and opened.hour in hours:
            continue
        kept.append(line)
    return "\n".join(kept) + "\n"


def _write_manifest(path: Path, entries: list[dict[str, object]]) -> None:
    path.write_text(
        json.dumps({"provider": PROVIDER, "entries": entries}, sort_keys=True),
        encoding="utf-8",
    )


def _write_membership_log(path: Path, decisions: dict[date, tuple[str, ...]]) -> None:
    with (
        path.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as handle,
    ):
        for day, ids in decisions.items():
            for instrument_id in (*ids, "binance_usdm:CCCUSDT"):
                row = {
                    "universe_id": "binance_usdm_starter_v1",
                    "decision_time_utc": f"{day.isoformat()}T00:00:00.000Z",
                    "instrument_id": instrument_id,
                    "eligible": instrument_id in ids,
                }
                handle.write((json.dumps(row, sort_keys=True) + "\n").encode("utf-8"))


def _write_exchange_info(path: Path) -> None:
    symbols = [
        {
            "symbol": symbol,
            "contractType": "PERPETUAL",
            "filters": [
                {"filterType": "LOT_SIZE", "stepSize": "0.001"},
                {"filterType": "MIN_NOTIONAL", "notional": "10"},
            ],
        }
        for symbol in ("AAAUSDT", "BTCUSDT", "CCCUSDT")
    ]
    path.write_text(json.dumps({"symbols": symbols}), encoding="utf-8")


def _write_spot_exchange_info(path: Path) -> None:
    """The venue's spot snapshot: spot rows carry no ``contractType`` (a spot payload)."""
    symbols = [
        {
            "symbol": "BTCUSDT",
            "status": "TRADING",
            "filters": [
                {"filterType": "LOT_SIZE", "stepSize": "0.00001"},
                {"filterType": "NOTIONAL", "minNotional": "5"},
            ],
        }
    ]
    path.write_text(json.dumps({"symbols": symbols}), encoding="utf-8")


def _archive(
    tmp_path: Path,
    *,
    hours: int = 24 * 97,
    spot_hole: tuple[date, tuple[int, ...]] | None = None,
    warmup_first: bool = False,
) -> dict[str, Path]:
    """A synthetic archive slice: 32 days of hourly klines for three symbols, funding and marks.

    ``spot_hole`` punches the documented spot-klines holes (D106) into the spot tape.
    ``warmup_first`` reproduces the real run's geometry defect: the klines start at ``FIRST_HOUR``
    (day 0) while the membership's first decision is day 90, whose 90-return window needs the close
    of day -1 - the first decision is a recorded warm-up skip (and the tapes are the 7-day
    ``shift`` ones, so the days after it build a real book and trade).
    """
    raw_root = tmp_path / "raw"
    klines_manifest = tmp_path / "klines.json"
    funding_manifest = tmp_path / "funding.json"
    mark_manifest = tmp_path / "marks.json"
    membership_log = tmp_path / "membership_log.jsonl.gz"
    exchange_info = tmp_path / "exchangeInfo.json"
    spot_exchange_info = tmp_path / "spotExchangeInfo.json"
    ids = ("binance_usdm:AAAUSDT", "binance_usdm:BTCUSDT")
    first_decision = 90 if warmup_first else 95
    last_decision = 100 if warmup_first else 96
    decision_days = {
        FIRST_HOUR.date() + timedelta(days=offset): ids
        for offset in range(first_decision, last_decision + 1)
    }
    _write_membership_log(membership_log, decision_days)
    _write_exchange_info(exchange_info)
    _write_spot_exchange_info(spot_exchange_info)
    kline_entries: list[dict[str, object]] = []
    for symbol, volume in (("AAAUSDT", 1000), ("BTCUSDT", 5000), ("CCCUSDT", 7)):
        snapshot_id = f"{PROVIDER}-{symbol}-202602"
        kline_entries.append(
            {
                "symbol": symbol,
                "snapshot_id": snapshot_id,
                # the real PB1 manifest's own declared period ("YYYY-MM"); the loader derives the
                # archive's declared coverage from it (the class-9 disambiguation)
                "period": FIRST_HOUR.strftime("%Y-%m"),
            }
        )
        _write_snapshot(
            raw_root,
            snapshot_id,
            f"{symbol}-1h",
            _kline_csv(
                start_hour=FIRST_HOUR,
                hours=hours,
                base=100 if symbol != "BTCUSDT" else 1000,
                volume=Fraction(volume),
                steps=(80, 90) if warmup_first else (),
            ),
        )
    # the carry leg's spot tape ([G p.13]: BTC/ETH spot klines only): one snapshot on the
    # ``spot_klines`` feed, parsed with the spot feed's own schema detector
    spot_snapshot = f"{PROVIDER}-BTCUSDT-spot-202602"
    kline_entries.append({"symbol": "BTCUSDT", "snapshot_id": spot_snapshot, "feed": "spot_klines"})
    spot_csv = _kline_csv(start_hour=FIRST_HOUR, hours=hours, base=1000, volume=Fraction(5000))
    if spot_hole is not None:
        spot_csv = _drop_hours(spot_csv, day=spot_hole[0], hours=spot_hole[1])
    _write_snapshot(raw_root, spot_snapshot, "BTCUSDT-1h", spot_csv)
    _write_manifest(klines_manifest, kline_entries)
    # a settlement per day at 08:00 and one at 16:00 for the eligible instrument only
    funding_rows: list[str] = []
    for offset in range(hours // 24):
        day = FIRST_HOUR + timedelta(days=offset)
        for hour in (8, 16):
            opened = day.replace(hour=hour)
            funding_rows.append(f"{int(opened.timestamp() * 1000)},8,0.0001")
    funding_snapshot = f"{PROVIDER}-AAAUSDT-funding-202602"
    _write_snapshot(
        raw_root, funding_snapshot, "AAAUSDT-fundingRate", "\n".join(funding_rows) + "\n"
    )
    _write_manifest(funding_manifest, [{"symbol": "AAAUSDT", "snapshot_id": funding_snapshot}])
    # one mark bar per settlement hour and its predecessor (the D86 alternative's read)
    mark_rows: list[str] = [
        f"{stamp},200,201,199,200,1,{stamp + _HOUR_MS - 1},1,1,0,0,0"
        for row in funding_rows
        for stamp in (int(row.split(",")[0]) - _HOUR_MS, int(row.split(",")[0]))
    ]
    mark_snapshot = f"{PROVIDER}-AAAUSDT-marks-202602"
    _write_snapshot(raw_root, mark_snapshot, "AAAUSDT-markPriceKlines", "\n".join(mark_rows) + "\n")
    _write_manifest(mark_manifest, [{"symbol": "AAAUSDT", "snapshot_id": mark_snapshot}])
    return {
        "raw_root": raw_root,
        "klines_manifest": klines_manifest,
        "funding_manifest": funding_manifest,
        "mark_manifest": mark_manifest,
        "membership_log": membership_log,
        "exchange_info": exchange_info,
        "spot_exchange_info": spot_exchange_info,
    }


def _load(tmp_path: Path, **overrides: object) -> object:
    paths = _archive(tmp_path)
    paths.update(overrides)  # type: ignore[arg-type]
    return load_real_inputs(
        spec=load_crypto_spec(SPEC_PATH),
        spec_path=SPEC_PATH,
        membership_log=paths["membership_log"],
        klines_manifest=paths["klines_manifest"],
        funding_manifest=paths["funding_manifest"],
        mark_manifest=paths["mark_manifest"],
        exchange_info=paths["exchange_info"],
        raw_root=paths["raw_root"],
        spot_exchange_info=paths["spot_exchange_info"],
    )


def test_load_real_inputs_streams_the_universe_and_the_marks(tmp_path: Path) -> None:
    """Only the PB2 universe is materialised; marks exist only at the settlement hours."""
    real = _load(tmp_path)
    inputs = real.inputs  # type: ignore[attr-defined]
    assert set(inputs.daily_bars) == {
        "binance_usdm:AAAUSDT",
        "binance_usdm:BTCUSDT",
        "binance_spot:BTCUSDT_SPOT",
    }
    assert "binance_usdm:CCCUSDT" not in inputs.daily_bars, "a non-universe symbol is never loaded"
    assert set(inputs.funding) == {"binance_usdm:AAAUSDT"}
    assert set(inputs.mark_bars) == {"binance_usdm:AAAUSDT"}
    needed = {row.calc_time_utc for row in inputs.funding_rows("binance_usdm:AAAUSDT")} | {
        row.calc_time_utc - timedelta(hours=1)
        for row in inputs.funding_rows("binance_usdm:AAAUSDT")
    }
    loaded = {bar.open_time_utc for bar in inputs.mark_bars["binance_usdm:AAAUSDT"]}
    assert loaded == needed, "the mark tape is filtered to the settlement hours it is read at"
    assert real.mark_bars_loaded == len(needed)  # type: ignore[attr-defined]
    # the daily bars are the universe's own history
    assert len(inputs.daily_bars["binance_usdm:AAAUSDT"]) >= 96
    # the archive's DECLARED coverage is a real-path property: the class-9 no-trade/acquisition
    # disambiguation reads it, and an EMPTY mapping turns every missing day into a refusal - the
    # real 2026-10-12 pair died on LENDUSDT 2020-11-11 because a merge dropped this wiring
    assert (FIRST_HOUR.year, FIRST_HOUR.month) in inputs.archive_periods["binance_usdm:AAAUSDT"]
    # the carry leg's spot tape is materialised from the spot_klines feed (the arm's own bars),
    # and its terms come from the spot exchangeInfo snapshot ([G p.13], [G p.16])
    spot_id = "binance_spot:BTCUSDT_SPOT"
    assert len(inputs.daily_bars[spot_id]) >= 96
    spot_terms = inputs.terms_of(spot_id)
    assert spot_terms.is_spot is True
    assert spot_terms.lot_step == Fraction("0.00001")
    assert spot_terms.min_notional_usd == 5
    # ... so the world declares the [G p.16] carry arm for the real run
    from aiquant.crypto.baselines.daily import declared_carry_arms

    assert declared_carry_arms(inputs) == {"binance_usdm:BTCUSDT": "binance_spot:BTCUSDT_SPOT"}


def test_daily_rows_give_an_unusable_real_day_its_reason_code() -> None:
    """An unusable bar keeps a [G p.7] code: the real spot tape's holes are ``no_trade``.

    The BTCUSDT spot archive's 2018-06 (snapshot ``binance-20894cb34d1049cb``) omits the hours the
    venue did not trade - 2018-06-26 carries 14 hourly bars - and ``CryptoBar.stale_reason`` is
    None for an incomplete day, so the loader used to refuse the whole run with "an unusable daily
    bar needs a [G p.7] reason code". The day is recorded as unusable with ``no_trade`` (the
    [G p.14] classification ``universe_audit`` applies to untraded hours), never dropped and never
    filled with a zero.
    """
    from aiquant.crypto.baselines_cli import _daily_rows
    from aiquant.crypto.eligibility import CryptoBar

    holed = CryptoBar(
        day=date(2018, 6, 26),
        close=Fraction(303539, 50),
        quote_volume=Fraction(5983827778224703, 50_000_000),
        hours=14,
    )
    (row,) = tuple(_daily_rows("binance_spot:BTCUSDT_SPOT", [holed]))
    assert row.usable is False
    assert row.hours_present == 14
    assert row.reason == "no_trade"
    # a complete 24/24 day is usable even at zero volume (PD23: the return is a genuine zero)
    stale = CryptoBar(
        day=date(2018, 6, 25), close=Fraction(6000), quote_volume=Fraction(0), hours=24
    )
    (stale_row,) = tuple(_daily_rows("binance_spot:BTCUSDT_SPOT", [stale]))
    assert stale_row.usable is True
    assert stale_row.reason is None
    # a complete day whose close is not positive is unusable too, and still names a code
    zero_close = CryptoBar(
        day=date(2018, 6, 24), close=Fraction(0), quote_volume=Fraction(1), hours=24
    )
    (zero_row,) = tuple(_daily_rows("binance_spot:BTCUSDT_SPOT", [zero_close]))
    assert zero_row.usable is False
    assert zero_row.reason == "no_trade"


def test_load_real_inputs_keeps_a_holed_spot_day_as_an_unusable_bar(tmp_path: Path) -> None:
    """The loader tolerates a venue hole in the carry leg's spot tape (the real archive has them).

    A 10-hour hole is carved out of the synthetic spot day; the load still completes for the whole
    world (the arm is built, the day is unusable with ``no_trade`` and the neighbouring days are
    untouched), instead of the whole run refusing on one venue omission.
    """
    hole_day = FIRST_HOUR.date() + timedelta(days=5)
    paths = _archive(tmp_path, spot_hole=(hole_day, tuple(range(2, 12))))
    real = load_real_inputs(
        spec=load_crypto_spec(SPEC_PATH),
        spec_path=SPEC_PATH,
        membership_log=paths["membership_log"],
        klines_manifest=paths["klines_manifest"],
        funding_manifest=paths["funding_manifest"],
        mark_manifest=paths["mark_manifest"],
        exchange_info=paths["exchange_info"],
        raw_root=paths["raw_root"],
        spot_exchange_info=paths["spot_exchange_info"],
    )
    spot_id = "binance_spot:BTCUSDT_SPOT"
    by_day = {bar.day_utc: bar for bar in real.inputs.daily_bars[spot_id]}  # type: ignore[attr-defined]
    assert by_day[hole_day].usable is False
    assert by_day[hole_day].hours_present == 14
    assert by_day[hole_day].reason == "no_trade"
    assert by_day[hole_day - timedelta(days=1)].usable is True
    assert by_day[hole_day + timedelta(days=1)].usable is True
    from aiquant.crypto.baselines.daily import declared_carry_arms

    assert declared_carry_arms(real.inputs) == {  # type: ignore[attr-defined]
        "binance_usdm:BTCUSDT": "binance_spot:BTCUSDT_SPOT"
    }


def test_an_arm_without_its_spot_leg_refuses_never_omits(tmp_path: Path) -> None:
    """A UM-only archive refuses the run: the carry is never silently dropped ([G p.16]).

    The perpetual universe declares the BTCUSDT arm; without the archive's spot entries and the
    spot exchangeInfo snapshot its spot leg cannot be built, and the loader refuses loudly rather
    than shipping a three-baseline report whose denominators still name the carry.
    """
    paths = _archive(tmp_path)
    payload = json.loads(paths["klines_manifest"].read_text(encoding="utf-8"))
    payload["entries"] = [entry for entry in payload["entries"] if "feed" not in entry]
    paths["klines_manifest"].write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    with pytest.raises(InputError, match="carry arm binance_usdm:BTCUSDT cannot be built"):
        load_real_inputs(
            spec=load_crypto_spec(SPEC_PATH),
            spec_path=SPEC_PATH,
            membership_log=paths["membership_log"],
            klines_manifest=paths["klines_manifest"],
            funding_manifest=paths["funding_manifest"],
            mark_manifest=paths["mark_manifest"],
            exchange_info=paths["exchange_info"],
            raw_root=paths["raw_root"],
            spot_exchange_info=paths["spot_exchange_info"],
        )
    # the spot metadata is a venue number: without the spot snapshot it is never invented
    paths = _archive(tmp_path)
    with pytest.raises(InputError, match="no spot instrument terms for BTCUSDT"):
        load_real_inputs(
            spec=load_crypto_spec(SPEC_PATH),
            spec_path=SPEC_PATH,
            membership_log=paths["membership_log"],
            klines_manifest=paths["klines_manifest"],
            funding_manifest=paths["funding_manifest"],
            mark_manifest=paths["mark_manifest"],
            exchange_info=paths["exchange_info"],
            raw_root=paths["raw_root"],
        )


def test_load_real_inputs_computes_the_pd27_medians(tmp_path: Path) -> None:
    """The PD27 medians are the 720 completed hourly quote volumes ending at the decision."""
    real = _load(tmp_path)
    medians = real.participation_medians  # type: ignore[attr-defined]
    decision_days = sorted(real.inputs.eligibility)  # type: ignore[attr-defined]
    assert decision_days, "the synthetic log declares decisions"
    for day in decision_days:
        assert "binance_usdm:AAAUSDT" in medians[day], day
        # the world's quote volume is constant (1000), so the median is exactly it
        assert medians[day]["binance_usdm:AAAUSDT"] == 1000, day
    # a decision before the 30-day window is full has no median (the order is refused, not capped)
    window = _ParticipationWindow(720)
    window.extend([(FIRST_HOUR + timedelta(hours=offset), Fraction(1000)) for offset in range(720)])
    early = FIRST_HOUR + timedelta(hours=400)
    assert window.medians_at([early]) == {}
    full_window_at = FIRST_HOUR + timedelta(hours=720)
    assert window.medians_at([full_window_at]) == {full_window_at.date(): Fraction(1000)}


def test_participation_window_reads_only_completed_hours() -> None:
    """A bar that opens at the decision instant is NOT in the window ([G p.18] completed hours)."""
    window = _ParticipationWindow(3)
    start = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
    window.extend([(start + timedelta(hours=offset), Fraction(offset)) for offset in range(5)])
    decision = start + timedelta(hours=4)  # the bars at 01, 02, 03 are completed by 04:00
    assert window.medians_at([decision]) == {decision.date(): Fraction(2)}


def test_participation_window_refuses_unordered_rows() -> None:
    """The window refuses rows that are not strictly chronological (never a mis-window)."""
    window = _ParticipationWindow(2)
    start = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
    window.extend([(start, Fraction(1)), (start + timedelta(hours=1), Fraction(2))])
    with pytest.raises(InputError):
        window.extend([(start, Fraction(3))])
    with pytest.raises(InputError):
        _ParticipationWindow(0)


def test_median_is_exact_and_even_lengths_average_the_middles() -> None:
    """The median of an even window is the exact mean of the two middles (never a float)."""
    assert _median([Fraction(1), Fraction(2), Fraction(9)]) == 2
    assert _median([Fraction(1), Fraction(2), Fraction(3), Fraction(10)]) == Fraction(5, 2)


def test_load_real_inputs_peak_memory_stays_bounded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The measured peak of the streaming load (the review's memory bound, finding 14).

    The superseded loader materialised every mark bar of the archive (~18M rows venue-wide) in
    memory; the streaming reader keeps only the universe, the settlement hours and a 720-value
    rolling window per instrument. The measured peak over this slice is asserted against a bound
    so a regression to a materialising reader fails loudly.
    """
    tracemalloc.start()
    real = _load(tmp_path)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    with capsys.disabled():
        print(  # noqa: T201 - the measured bound is the test's own record
            f"\nPB5 real-data slice: peak {peak / 1024 / 1024:.2f} MiB "
            f"(daily {real.daily_bars_loaded}, fill {real.hourly_fill_bars_loaded}, "  # type: ignore[attr-defined]
            f"marks {real.mark_bars_loaded}, funding {real.funding_rows_loaded})"  # type: ignore[attr-defined]
        )
    assert peak < 24 * 1024 * 1024, f"the streaming load peaked at {peak} bytes"


def _drop_symbol_from_snapshot(paths: dict[str, Path], symbol: str) -> None:
    """Remove one symbol from the synthetic exchangeInfo: the live snapshot no longer lists it."""
    payload = json.loads(paths["exchange_info"].read_text(encoding="utf-8"))
    payload["symbols"] = [row for row in payload["symbols"] if row["symbol"] != symbol]
    paths["exchange_info"].write_text(json.dumps(payload), encoding="utf-8")


def _write_universe_report(path: Path, rows: list[dict[str, object]]) -> None:
    """A miniature PB2 universe report: the published per-instrument metadata rows only."""
    path.write_text(json.dumps({"instruments": rows}), encoding="utf-8")


def _load_paths(paths: dict[str, Path], **overrides: object) -> object:
    """Load one already-built synthetic archive (never rebuilding it, so edits survive)."""
    merged: dict[str, object] = dict(paths)
    merged.update(overrides)
    return load_real_inputs(
        spec=load_crypto_spec(SPEC_PATH),
        spec_path=SPEC_PATH,
        membership_log=merged["membership_log"],  # type: ignore[arg-type]
        klines_manifest=merged["klines_manifest"],  # type: ignore[arg-type]
        funding_manifest=merged["funding_manifest"],  # type: ignore[arg-type]
        mark_manifest=merged["mark_manifest"],  # type: ignore[arg-type]
        exchange_info=merged["exchange_info"],  # type: ignore[arg-type]
        raw_root=merged["raw_root"],  # type: ignore[arg-type]
        spot_exchange_info=merged["spot_exchange_info"],  # type: ignore[arg-type]
        universe_report=merged.get("universe_report"),  # type: ignore[arg-type]
    )


def test_a_delisted_eligible_instrument_takes_the_universe_reports_published_terms(
    tmp_path: Path,
) -> None:
    """D110's archive-derived tier: the ledger's own row supplies the terms, with its sha256.

    The live snapshot no longer lists the symbol; the eligible universe retains it ([G p.14] forbids
    excluding a delisted contract retrospectively), so the run's header records the tier and the
    exact published lot step / minimum notional - never a substituted venue number.
    """
    import hashlib

    paths = _archive(tmp_path)
    _drop_symbol_from_snapshot(paths, "BTCUSDT")
    report = tmp_path / "universe.json"
    _write_universe_report(
        report,
        [
            {
                "instrument_id": "binance_usdm:BTCUSDT",
                "symbol": "BTCUSDT",
                "lot_step": "0.25",
                "min_notional": "33",
                "metadata_source": "archive_derived",
                "derived_spec_defaults": True,
                "contract_family": "crypto_perpetual",
                "effective_from_utc": "2020-01-01T00:00:00Z",
                "effective_to_utc": None,
            }
        ],
    )
    real = _load_paths(paths, universe_report=report)
    terms = real.inputs.terms_of("binance_usdm:BTCUSDT")  # type: ignore[attr-defined]
    assert terms.lot_step == Fraction("0.25")
    assert terms.min_notional_usd == Fraction(33)
    tiers = real.terms_sources  # type: ignore[attr-defined]
    assert tiers["unsourced"] == []
    archive_derived = tiers["archive_derived"]
    assert archive_derived["sha256"] == hashlib.sha256(report.read_bytes()).hexdigest()
    assert archive_derived["instruments"] == [
        {
            "instrument_id": "binance_usdm:BTCUSDT",
            "metadata_source": "archive_derived",
            "derived_spec_defaults": True,
            "contract_family": "crypto_perpetual",
            "effective_from_utc": "2020-01-01T00:00:00Z",
            "effective_to_utc": None,
        }
    ]
    # the snapshot's own row still wins for the symbols it carries
    assert real.inputs.terms_of("binance_usdm:AAAUSDT").lot_step == Fraction("0.001")  # type: ignore[attr-defined]


def test_a_symbol_in_neither_source_is_recorded_unsourced_and_refuses_typed(
    tmp_path: Path,
) -> None:
    """Neither the snapshot nor the report carries the symbol: no terms, a typed refusal."""
    paths = _archive(tmp_path)
    _drop_symbol_from_snapshot(paths, "BTCUSDT")
    report = tmp_path / "universe.json"
    _write_universe_report(report, [])  # the ledger publishes nothing for this symbol
    real = _load_paths(paths, universe_report=report)
    assert real.terms_sources["unsourced"] == ["binance_usdm:BTCUSDT"]  # type: ignore[attr-defined]
    assert real.terms_sources["archive_derived"]["instruments"] == []  # type: ignore[attr-defined]
    with pytest.raises(InputError, match="no instrument terms declared"):
        real.inputs.terms_of("binance_usdm:BTCUSDT")  # type: ignore[attr-defined]


def test_the_universe_report_is_consulted_only_when_a_symbol_needs_it(tmp_path: Path) -> None:
    """No eligible symbol missing: the report is not read, so a bogus path changes nothing."""
    real = _load(tmp_path, universe_report=tmp_path / "absent.json")
    assert real.terms_sources["archive_derived"]["sha256"] is None  # type: ignore[attr-defined]
    assert real.terms_sources["unsourced"] == []  # type: ignore[attr-defined]
    # an explicitly declared report that is MISSING, with a symbol needing it, refuses typed
    second = tmp_path / "missing"
    second.mkdir()
    paths = _archive(second)
    _drop_symbol_from_snapshot(paths, "BTCUSDT")
    with pytest.raises(InputError, match="universe report is missing"):
        _load_paths(paths, universe_report=tmp_path / "absent.json")


def test_the_default_universe_report_path_is_used_when_present(tmp_path: Path) -> None:
    """``universe_report=None`` resolves to the committed report (the real run's own default)."""
    import hashlib

    committed = REPO_ROOT / "reports" / "pb2" / "universe.json"
    assert committed.is_file(), "the PB2 universe report is a committed artifact"
    paths = _archive(tmp_path)
    _drop_symbol_from_snapshot(paths, "BTCUSDT")
    real = _load_paths(paths)  # universe_report not given: the committed report resolves
    row = next(
        item
        for item in json.loads(committed.read_text(encoding="utf-8"))["instruments"]
        if item["symbol"] == "BTCUSDT"
    )
    terms = real.inputs.terms_of("binance_usdm:BTCUSDT")  # type: ignore[attr-defined]
    assert terms.lot_step == Fraction(str(row["lot_step"]))
    assert terms.min_notional_usd == Fraction(str(row["min_notional"]))
    assert real.terms_sources["unsourced"] == []  # type: ignore[attr-defined]
    assert (  # type: ignore[attr-defined]
        real.terms_sources["archive_derived"]["sha256"]
        == hashlib.sha256(committed.read_bytes()).hexdigest()
    )


#: The first decision day of the fork tests' world (``FIRST_FORK_DAY + d``).
FIRST_FORK_DAY = date(2026, 6, 1)


def test_the_real_geometry_first_decisions_are_recorded_warmup_then_trade(tmp_path: Path) -> None:
    """The real run's first decision (klines from D, membership from D+90) is a recorded warm-up.

    The first attempted real pair refused on its first decision ("2020-03-31: no eligible
    instrument carries a complete 90-return window") because the window needs the close of the day
    before the archive starts. Design section 4.1.2 skips such an instrument for that decision
    (PD22), so with no book ever built the decision is a RECORDED warm-up skip (the xsmom min-4
    suspension's precedent, design section 4.2.4) and the run continues - the strategy starts at
    the first buildable decision and TRADES there.
    """
    from aiquant.crypto.baselines_cli import _run_daily

    paths = _archive(tmp_path, hours=24 * 120, warmup_first=True)
    real = load_real_inputs(
        spec=load_crypto_spec(SPEC_PATH),
        spec_path=SPEC_PATH,
        membership_log=paths["membership_log"],
        klines_manifest=paths["klines_manifest"],
        funding_manifest=paths["funding_manifest"],
        mark_manifest=paths["mark_manifest"],
        exchange_info=paths["exchange_info"],
        raw_root=paths["raw_root"],
        spot_exchange_info=paths["spot_exchange_info"],
    )
    spec = load_crypto_spec(SPEC_PATH)
    run = _run_daily(real.inputs, spec, SPEC_PATH, workers=1)  # type: ignore[attr-defined]
    trend = run.report.sources["trend"]
    assert len(trend.days) == 11  # days 90..100, every decision, nothing refused
    warm = trend.days[0]
    assert trend.contributions[warm] == {}
    assert trend.trading_costs_usd[0] == 0
    # the recording is per instrument and per decision-level flag
    rows = [row for row in trend.missing_data if row.day == warm]
    assert {row.instrument_id for row in rows} >= {
        "binance_usdm:AAAUSDT",
        "binance_usdm:BTCUSDT",
    }
    assert any(row.instrument_id == "" and row.reason_code == "unknown" for row in rows)
    # and the days after the build-up trade a real book
    assert any(cost > 0 for cost in trend.trading_costs_usd[1:])
    assert (
        any(row.day != warm and row.instrument_id == "" for row in trend.missing_data) is False
    )  # no further warm-up flags


def _fork_world(
    parameters: BaselineParameters, *, days: int = 130, decisions: int = 5
) -> BaselineInputs:
    """A small, exact world on which all four books run (the fork tests' input).

    Tapes are deliberately tame so every derived value stays a small exact fraction: AAAUSDT steps
    +1/100 every second day (a positive trend signal with a non-zero 30-day volatility), while
    BBBUSDT and BTCUSDT round-trip between 100 and 101 every two days (a non-zero volatility with
    an exactly zero 90-day cumulative - so they stay in the book with weight 0 and the AAAUSDT
    sign carries the covariance). BTCUSDT also carries the carry's matched spot leg, so the carry
    opens on the positive funding plan.
    """
    daily: dict[str, tuple[DailyBar, ...]] = {}
    hourly: dict[str, tuple[HourlyBar, ...]] = {}
    funding: dict[str, tuple[FundingRow, ...]] = {}
    terms: dict[str, InstrumentTerms] = {}
    for symbol in ("AAAUSDT", "BBBUSDT", "BTCUSDT"):
        bars: list[DailyBar] = []
        hours: list[HourlyBar] = []
        for offset in range(days):
            if symbol == "AAAUSDT":
                # +1/100 every second day (a permanent drift, so the 90-day cumulative return is
                # positive), with the return values exactly {1/100, 0} - the two-value pattern the
                # volatility arithmetic stays on its fast path with
                close = Fraction(100) * Fraction(101, 100) ** (offset // 2)
            else:
                close = Fraction(101) if offset % 2 else Fraction(100)  # a round trip
            instrument_id = f"binance_usdm:{symbol}"
            bars.append(
                DailyBar(
                    instrument_id,
                    FIRST_FORK_DAY + timedelta(days=offset),
                    close,
                    Fraction(1_000_000),
                    24,
                    True,
                )
            )
            hours.append(
                HourlyBar(
                    instrument_id,
                    datetime.combine(FIRST_FORK_DAY + timedelta(days=offset), time(1), tzinfo=UTC),
                    datetime.combine(
                        FIRST_FORK_DAY + timedelta(days=offset), time(1, 59, 59), tzinfo=UTC
                    ),
                    open_usd=close,
                    close_usd=close,
                    quote_volume_usd=Fraction(1_000_000),
                )
            )
        daily[instrument_id] = tuple(bars)
        hourly[instrument_id] = tuple(hours)
        funding[instrument_id] = tuple(
            FundingRow(
                instrument_id,
                datetime.combine(FIRST_FORK_DAY + timedelta(days=offset), time(8), tzinfo=UTC),
                8,
                Fraction(1, 10_000),
            )
            for offset in range(days)
        )
        terms[instrument_id] = InstrumentTerms(
            instrument_id, symbol, Fraction(1, 1000), Fraction(10), funding_interval_hours=8
        )
    spot_id = "binance_spot:BTCUSDT_SPOT"
    daily[spot_id] = daily["binance_usdm:BTCUSDT"]
    hourly[spot_id] = tuple(
        HourlyBar(
            spot_id,
            bar.open_time_utc,
            bar.close_time_utc,
            bar.open_usd,
            bar.close_usd,
            bar.quote_volume_usd,
        )
        for bar in hourly["binance_usdm:BTCUSDT"]
    )
    terms[spot_id] = InstrumentTerms(
        spot_id, "BTCUSDT_SPOT", Fraction(1, 1000), Fraction(10), is_spot=True
    )
    ids = ("binance_usdm:AAAUSDT", "binance_usdm:BBBUSDT", "binance_usdm:BTCUSDT")
    eligibility = {FIRST_FORK_DAY + timedelta(days=offset): ids for offset in range(1, days)}
    world = BaselineInputs(
        daily_bars=MappingProxyType(daily),
        hourly_bars=MappingProxyType(hourly),
        funding=MappingProxyType(funding),
        terms=MappingProxyType(terms),
        eligibility=MappingProxyType(eligibility),
        parameters=parameters,
        mark_source="daily",
    )
    # the real path's decisions come from the PB2 membership log, which starts after the trend's
    # warm-up; a synthetic world starts at day one, so the unwarm decisions are dropped here
    from dataclasses import replace

    from aiquant.crypto.baselines import trend as trend_module

    warm = []
    for day in sorted(eligibility):
        try:
            trend_module.trend_book(world, day)
        except InputError:
            continue
        warm.append(day)
    assert warm, "the fork world must carry at least one buildable trend decision"
    # a handful of decisions: the report's exact-Fraction metrics sum per-instrument weights whose
    # denominators grow with the tape, and CPython bounds integer -> str at 4300 digits; the
    # identity gate is about the bytes, not the workload (the timing probe uses the full window)
    # ... but the warm-up decisions BEFORE the first buildable one stay in the sample, so the fork
    # gate covers the recorded-skip days and the trading days in one run
    chosen = [day for day in sorted(eligibility) if day <= warm[decisions - 1]]
    return replace(world, eligibility=MappingProxyType({day: eligibility[day] for day in chosen}))


def test_fork_parallel_books_are_byte_identical_to_the_serial_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fork pool (``--workers N``) changes no byte: serial and parallel agree on every output.

    The gate the controller set for the real path's parallelism: the same inputs through
    ``_run_daily`` with ``workers=1`` (today's serial path) and ``workers=4`` (the fork pool over
    the shared, copy-on-write loaded inputs) must produce identical report digests, identical
    per-book hashes and identical files (``baselines.json``/``baselines.md`` plus the detail rows).
    The world is the tiny synthetic one - all four books actually run on it (the trend trades, the
    xsmom rebalances, the benchmark compares, the carry opens) - and the fork machinery is
    input-agnostic: it never rebuilds or pickles the loaded inputs.
    """
    from aiquant.crypto.baselines.report import write_report
    from aiquant.crypto.baselines_cli import _run_daily, _write_detail

    spec = load_crypto_spec(SPEC_PATH)
    parameters = BaselineParameters.from_spec(spec, spec_path=SPEC_PATH)
    inputs = _fork_world(parameters)
    # the full session may have imported polars for an unrelated suite; that only disables the
    # pool (the guard) - the PB5 path itself imports none, so the gate forces it off here
    monkeypatch.delitem(sys.modules, "polars", raising=False)
    serial = _run_daily(inputs, spec, SPEC_PATH, workers=1)
    assert "book workers=" not in capsys.readouterr().err  # the serial path forks nothing
    parallel = _run_daily(inputs, spec, SPEC_PATH, workers=4)
    assert "book workers=4 in" in capsys.readouterr().err  # the pool really ran
    assert set(parallel.report.sources) == {"trend", "xsmom", "carry", "venue_benchmark"}
    assert dict(parallel.baseline_hashes) == dict(serial.baseline_hashes)
    assert parallel.digest == serial.digest
    assert dict(parallel.report.as_mapping()) == dict(serial.report.as_mapping())
    serial_json, serial_md = write_report(serial.report, tmp_path / "serial")
    parallel_json, parallel_md = write_report(parallel.report, tmp_path / "parallel")
    assert (serial_json, serial_md) == (parallel_json, parallel_md)
    for name in ("baselines.json", "baselines.md"):
        assert (tmp_path / "serial" / name).read_bytes() == (
            tmp_path / "parallel" / name
        ).read_bytes(), name
    assert _write_detail(serial, tmp_path / "serial-detail") == _write_detail(
        parallel, tmp_path / "parallel-detail"
    )
    assert (tmp_path / "serial-detail" / "baselines_detail.jsonl.gz").read_bytes() == (
        tmp_path / "parallel-detail" / "baselines_detail.jsonl.gz"
    ).read_bytes()
    # more workers than books is harmless: the pool is bounded by the book count
    capped = _run_daily(inputs, spec, SPEC_PATH, workers=8)
    assert capped.digest == serial.digest


def test_a_failing_book_aborts_the_forked_run_with_its_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A book that fails in a worker refuses the run with its own traceback, never silently.

    The forked child inherits the monkeypatch (fork shares the process image), so this exercises
    the parent's failure path: it must not hang, must reap the other workers and must re-raise the
    book's error text.
    """
    from aiquant.crypto.baselines_cli import _run_daily

    spec = load_crypto_spec(SPEC_PATH)
    parameters = BaselineParameters.from_spec(spec, spec_path=SPEC_PATH)
    inputs = _fork_world(parameters)

    def explode(*args: object, **kwargs: object) -> object:
        raise InputError("the xsmom book exploded on purpose")

    monkeypatch.delitem(sys.modules, "polars", raising=False)  # the guard is not what is tested
    monkeypatch.setattr(daily_module, "run_xsmom", explode)
    with pytest.raises(InputError, match="xsmom book failed in its worker process"):
        _run_daily(inputs, spec, SPEC_PATH, workers=4)


def test_worker_count_is_bounded() -> None:
    """``--workers`` is bounded: 0, a negative value or an absurd one refuses before any work."""
    from aiquant.crypto.baselines_cli import DEFAULT_WORKERS
    from aiquant.crypto.baselines_cli import main as cli_main

    assert DEFAULT_WORKERS == 3  # conservative on a 16 GB host (see the module's workers note)
    for value in ("0", "-1", "999"):
        with pytest.raises(SystemExit, match="--workers must lie in 1"):
            cli_main(["--fixture", "pb5", "--workers", value])


def test_the_fork_pool_falls_back_when_polars_is_initialised(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fork-hostile import (polars) disables the pool instead of deadlocking the children.

    polars 1.44 cannot re-initialise its thread pool in a forked child (measured on the account
    path: the child hangs uninterruptibly); the PB5 CLI imports no polars, and this guard keeps a
    future import from turning the pool into a deadlock: the books run serially and say so.
    """
    from aiquant.crypto.baselines_cli import _fork_safe, _run_daily

    spec = load_crypto_spec(SPEC_PATH)
    parameters = BaselineParameters.from_spec(spec, spec_path=SPEC_PATH)
    inputs = _fork_world(parameters)
    assert "polars" not in daily_module.__dict__  # the PB5 path never imports it
    monkeypatch.setitem(sys.modules, "polars", object())
    assert _fork_safe() is False
    run = _run_daily(inputs, spec, SPEC_PATH, workers=4)
    assert "the fork pool is skipped" in capsys.readouterr().err
    assert set(run.report.sources) == {"trend", "xsmom", "carry", "venue_benchmark"}
    assert run.digest == _run_daily(inputs, spec, SPEC_PATH, workers=1).digest


def test_input_identities_record_the_snapshots_and_the_log(tmp_path: Path) -> None:
    """The header/freeze identities: manifest sha256 + snapshot ids, log sha256, exchangeInfo."""
    paths = _archive(tmp_path)
    klines = _manifest_identity(paths["klines_manifest"])
    assert set(klines["snapshot_ids"]) == {
        f"{PROVIDER}-AAAUSDT-202602",
        f"{PROVIDER}-BTCUSDT-202602",
        f"{PROVIDER}-BTCUSDT-spot-202602",
        f"{PROVIDER}-CCCUSDT-202602",
    }
    assert len(str(klines["sha256"])) == 64
    log = _membership_log_identity(paths["membership_log"])
    assert log["rows"] == 6  # two decisions x (two eligible + the ineligible universe member)
    assert log["decision_days"] == 2
    assert len(str(log["sha256"])) == 64
    exchange = _exchange_info_identity(paths["exchange_info"])
    assert exchange["symbols"] == 3
    assert exchange["snapshot_id"] == tmp_path.name
    with pytest.raises(InputError):
        _exchange_info_identity(_write_empty(tmp_path))


def _write_empty(tmp_path: Path) -> Path:
    path = tmp_path / "empty-exchangeInfo.json"
    path.write_text(json.dumps({"symbols": []}), encoding="utf-8")
    return path


def test_medians_reach_the_driver_and_a_missing_day_refuses(tmp_path: Path) -> None:
    """The loader's medians are keyed so the driver resolves them; a missing day refuses orders.

    The driver's PD27 behaviour itself is covered by the tiny-world branch tests; here the loader's
    contract is pinned: every decision day the loader answered is resolvable by
    ``daily._medians_for_day``, and a day it could not answer (no full 720-hour window) resolves to
    the empty mapping, which refuses every order of that day rather than filling uncapped.
    """
    from aiquant.crypto.baselines import daily as daily_module

    real = _load(tmp_path)
    medians = real.participation_medians  # type: ignore[attr-defined]
    inputs = real.inputs  # type: ignore[attr-defined]
    days = daily_module.consecutive_days(sorted(inputs.eligibility))
    for day in days:
        resolved = daily_module._medians_for_day(medians, day)
        assert resolved is not None, day
        assert resolved, day
        assert resolved["binance_usdm:AAAUSDT"] == 1000, day
    unanswered = days[0] - timedelta(days=1)
    assert daily_module._medians_for_day(medians, unanswered) == {}
    # a world without a volume series (the fixture path) resolves to None: no cap is applied
    assert daily_module._medians_for_day(None, days[0]) is None


def test_the_decision_span_excludes_days_the_archive_cannot_serve() -> None:
    """Class 11: the effective span keeps only days whose full cycle the archive can serve.

    The boundary is read from the loaded bars themselves: a trailing decision day past the
    archive's last bar is excluded (its whole day is an acquisition hole) and recorded in the
    header; the same rule trims a leading day a log might carry before the archive starts. A run
    with nothing to exclude adds NO header key at all - that is what keeps the fixture's bytes
    frozen.
    """
    from tests.unit.crypto.pb5_world import tiny_world

    from aiquant.crypto.baselines_cli import _header, _served_days

    spec = load_crypto_spec(SPEC_PATH)
    parameters = BaselineParameters.from_spec(spec, spec_path=SPEC_PATH)
    world = tiny_world(parameters, days=40, symbols=("AAAUSDT", "BBBUSDT"))
    log_days = (
        date(2025, 12, 31),
        *sorted(world.eligibility),
        date(2026, 2, 10),
        date(2026, 2, 11),
    )
    served, leading, trailing = _served_days(world, log_days)
    assert served == tuple(sorted(world.eligibility))
    assert leading == (date(2025, 12, 31),)
    assert trailing == (date(2026, 2, 10), date(2026, 2, 11))
    # a world the archive serves end to end excludes nothing
    clean, no_leading, no_trailing = _served_days(world, sorted(world.eligibility))
    assert clean == tuple(sorted(world.eligibility))
    assert not no_leading
    assert not no_trailing
    # the header carries the note only when a day was actually excluded
    plain = _header(spec, SPEC_PATH, world, sorted(world.eligibility))
    assert "decision_span" not in plain
    noted = _header(
        spec,
        SPEC_PATH,
        world,
        served,
        span_note={
            "first_served_decision_day": served[0].isoformat(),
            "last_served_decision_day": served[-1].isoformat(),
            "excluded_leading_days": [day.isoformat() for day in leading],
            "excluded_trailing_days": [day.isoformat() for day in trailing],
            "reason": "the klines archive ends before the trailing day(s)",
        },
    )
    assert noted["decision_span"]["last_served_decision_day"] == "2026-02-09"
    assert noted["decision_span"]["excluded_trailing_days"] == ["2026-02-10", "2026-02-11"]
    assert "archive" in noted["decision_span"]["reason"]


def test_the_mark_provenance_sidecar_is_deterministic_and_fixture_free(
    tmp_path: Path,
) -> None:
    """Class 12: the provenance audit trail is a gitignored SIDECAR, never a frozen artifact key.

    One row per record with a non-default held-position mark; the same payload written twice is
    byte-identical (deterministic gzip); a fixture run never writes it, so the pinned report and
    detail bytes cannot move.
    """
    from types import SimpleNamespace

    from aiquant.crypto.baselines_cli import (
        MarkProvenanceRecord,
        _records_provenance,
        _write_provenance,
    )
    from aiquant.crypto.baselines_cli import main as cli_main

    records = (
        SimpleNamespace(day=date(2026, 2, 3), mark_provenance={}, settlement_holes=()),
        SimpleNamespace(
            day=date(2026, 2, 4),
            mark_provenance={"binance_usdm:AAAUSDT": "venue_no_trade_day(prior_mark=2026-02-03)"},
            settlement_holes=(),
        ),
        SimpleNamespace(
            day=date(2026, 2, 5),
            mark_provenance={"binance_usdm:AAAUSDT": "terminated(2026-02-04)"},
            settlement_holes=(("binance_usdm:AAAUSDT", "2026-02-05T08:00:00Z", "outage"),),
        ),
        SimpleNamespace(day=date(2026, 2, 6), mark_provenance={}, settlement_holes=()),
    )
    rows = _records_provenance("trend", records)
    assert [row.day for row in rows] == [date(2026, 2, 4), date(2026, 2, 5)]
    first = tmp_path / "first.jsonl.gz"
    second = tmp_path / "second.jsonl.gz"
    digest, count = _write_provenance(rows, first)
    again, same_count = _write_provenance(rows, second)
    assert (digest, count) == (again, same_count) == (again, 2)
    assert first.read_bytes() == second.read_bytes()
    with gzip.open(first, "rt", encoding="utf-8") as handle:
        lines = [json.loads(line) for line in handle]
    assert lines[0] == {
        "baseline": "trend",
        "day": "2026-02-04",
        "mark_provenance": {"binance_usdm:AAAUSDT": "venue_no_trade_day(prior_mark=2026-02-03)"},
        "settlement_holes": [],
    }
    assert lines[1]["mark_provenance"]["binance_usdm:AAAUSDT"] == "terminated(2026-02-04)"
    # class 13: a settlement the venue's tape does not carry rides in the same sidecar row
    assert lines[1]["settlement_holes"] == [
        {
            "instrument_id": "binance_usdm:AAAUSDT",
            "instant_utc": "2026-02-05T08:00:00Z",
            "reason_code": "outage",
        }
    ]
    assert isinstance(rows[0], MarkProvenanceRecord)
    # the fixture CLI never writes the sidecar, even when the flag is passed explicitly
    sidecar = tmp_path / "prov.jsonl.gz"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("sys.argv", ["baselines"])
        code = cli_main(
            [
                "--fixture",
                "pb5",
                "--publish-provenance",
                "--provenance-out",
                str(sidecar),
                "--out-dir",
                str(tmp_path / "out"),
                "--detail-dir",
                str(tmp_path / "detail"),
                "--freeze-out",
                str(tmp_path / "freeze.json"),
            ]
        )
    assert code == 0
    assert not sidecar.exists()
    assert not (tmp_path / "detail" / "mark_provenance.jsonl.gz").exists()


def test_the_header_publishes_funding_coverage_only_when_a_hole_exists() -> None:
    """Class 13: the funding coverage (rows found / expected) is a conditional header key.

    A run with no documented hole adds NO key - the fixture's bytes cannot move - while a hole
    publishes the per-baseline coverage so a freeze carries the limitation.
    """
    from tests.unit.crypto.pb5_world import tiny_world

    from aiquant.crypto.baselines_cli import FundingCoverage, _header

    spec = load_crypto_spec(SPEC_PATH)
    parameters = BaselineParameters.from_spec(spec, spec_path=SPEC_PATH)
    world = tiny_world(parameters, days=40, symbols=("AAAUSDT", "BBBUSDT"))
    days = sorted(world.eligibility)
    clean = _header(spec, SPEC_PATH, world, days)
    assert "funding_coverage" not in clean
    covered = _header(
        spec,
        SPEC_PATH,
        world,
        days,
        funding_coverage=(
            FundingCoverage("trend", days[0], settlements_found=7, settlement_holes=0),
            FundingCoverage("trend", days[1], settlements_found=5, settlement_holes=2),
            FundingCoverage("carry", days[1], settlements_found=1, settlement_holes=0),
        ),
    )
    totals = covered["funding_coverage"]["baselines"]
    assert totals["trend"]["settlements_found"] == 12
    assert totals["trend"]["settlements_missing"] == 2
    assert totals["trend"]["settlements_expected"] == 14
    assert totals["trend"]["coverage"] == "12/14"
    assert totals["carry"]["coverage"] == "1/1"
    assert "sidecar" in totals["trend"]["holes_listed_in"]
