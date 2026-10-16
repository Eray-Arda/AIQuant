"""P2 acceptance: the real site's tables, its ledger mapping, its accounting and its region gate.

Every test here runs against a **generated real-shaped** input set (a gzipped PB2 ledger, PB1-shaped
manifests and zipped headerless kline / headered funding CSVs) under ``tmp_path``: the code path is
the real one, the data is not. No test of this package reads ``data/``.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import zipfile
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest
from p2_support import (
    CRYPTO_SPEC,
    FIXTURE_FIRST_DAY,
    FIXTURE_LAST_DAY,
    FIXTURE_SYMBOLS,
    synthetic_panel,
)

from aiquant.crypto.spec import load_frozen_crypto_spec
from aiquant.holdout.seal import SealedAccessError, Store, require_in_region
from aiquant.nulls.real_fit import read_klines_manifest
from aiquant.nulls.tables import M2_HEADERS, TableSet, render_bool, validate_pb2_ledger
from aiquant.phase1.site import (
    ACCOUNTING_FILE,
    M2_TABLE_FILES,
    SYNTHETIC_WARMUP_DAYS,
    P2Error,
    P2Refusal,
    PanelSources,
    PanelTables,
    SyntheticFixture,
    build_panel_tables,
    discovery_context,
    median_daily_quote_volume_min_from_crypto_spec,
    read_ledger,
    real_site,
    region_calendar,
    span_days,
    synthetic_sources,
)
from aiquant.search.eval.world import load_world_tables
from aiquant.search.spec import SearchSpec

Synthetic = tuple[PanelTables, SyntheticFixture, Path]
FrozenSpec = tuple[SearchSpec, Path]


def test_the_synthetic_panel_builds_the_five_m2_tables(synthetic: Synthetic) -> None:
    """The real builder emits the five M2 tables with the fixture's own counts."""
    panel, _fixture, _root = synthetic
    for name, file_name in M2_TABLE_FILES:
        assert panel.tables.header(name) == M2_HEADERS[name], file_name
    days = len(
        span_days(date.fromisoformat(FIXTURE_FIRST_DAY), date.fromisoformat(FIXTURE_LAST_DAY))
    )
    decisions = days - SYNTHETIC_WARMUP_DAYS  # the ledger's first decision sits after the warm-up
    ranked = len(FIXTURE_SYMBOLS) + 1  # the eligible names plus the ranked-but-cut instrument
    accounting = panel.accounting
    assert accounting.decisions == decisions
    assert accounting.span_first == FIXTURE_FIRST_DAY
    assert accounting.span_last == FIXTURE_LAST_DAY
    assert (
        accounting.decision_first
        == (
            date.fromisoformat(FIXTURE_FIRST_DAY) + timedelta(days=SYNTHETIC_WARMUP_DAYS)
        ).isoformat()
    )
    assert accounting.decision_last == FIXTURE_LAST_DAY
    assert accounting.instruments_ranked == ranked
    assert accounting.instruments_eligible == len(FIXTURE_SYMBOLS)
    assert len(panel.tables.rows("bars_daily")) == ranked * days
    # one fill bar per decision day plus one signal bar per decision day and its preceding day
    assert len(panel.tables.rows("bars_hourly")) == ranked * (2 * decisions + 1)
    # the funding/mark stream covers the ranked (tradeable) union, E-P2-5's ruling: three
    # settlements per instrument and day, for every ranked instrument (the cut name included)
    assert len(panel.tables.rows("funding")) == ranked * days * 3
    assert len(panel.tables.rows("hourly_mark_bars")) == len(panel.tables.rows("funding"))
    assert len(panel.tables.rows("universe_member")) == ranked * decisions
    assert accounting.bars_usable_days == ranked * days
    assert accounting.bars_nonpositive_close_days == 0
    assert accounting.holes_without_mark == 0
    assert len(accounting.world_hash) == 64


def test_the_funding_and_mark_tables_cover_every_tradeable_instrument(
    synthetic: Synthetic,
) -> None:
    """E-P2-5: a rankable or holdable instrument always carries its funding and mark data.

    The fixture's own panel is the case in point: ``AAA...CUT`` is **ranked** (the gate publishes
    its rank) and never eligible, so a mask that does not consult ``eligible`` can include it and
    the account walk charges whatever the funding table carries. The tradeable set is therefore the
    ledger's ranked union, and the two settlement tables cover exactly it — an instrument outside
    them would be charged a silent zero (``execution.day_funding_charges``).
    """
    panel, _fixture, _root = synthetic
    cut = f"binance_usdm:{FIXTURE_SYMBOLS[0]}CUT"
    tradeable = {row[2] for row in panel.tables.rows("universe_member")}
    eligible = {
        row[2] for row in panel.tables.rows("universe_member") if row[3] == render_bool(True)
    }
    assert cut in tradeable
    assert cut not in eligible
    assert tradeable - eligible
    assert panel.accounting.instruments_without_archive == ()
    for table in ("funding", "hourly_mark_bars"):
        instruments = {row[0] for row in panel.tables.rows(table)}
        assert instruments == tradeable, table


def test_unranked_ledger_rows_are_dropped_with_their_reasons(synthetic: Synthetic) -> None:
    """A row with no computable median stays out of the table and is counted."""
    panel, _fixture, _root = synthetic
    names = {row[2] for row in panel.tables.rows("universe_member")}
    assert not any(name.endswith("DDDUSDT") for name in names)
    assert panel.accounting.ledger_rows_dropped == panel.accounting.decisions
    assert dict(panel.accounting.ledger_dropped_by_reason) == {
        "below_min_observed_days": panel.accounting.decisions
    }
    assert panel.accounting.ledger_rows_in_region == (
        panel.accounting.ledger_rows_published + panel.accounting.ledger_rows_dropped
    )


def test_the_ledger_satisfies_the_frozen_pb2_rule(synthetic: Synthetic) -> None:
    """The published ledger passes the project's own PB2 validator (ranks, reasons, threshold)."""
    panel, _fixture, _root = synthetic
    threshold = load_frozen_crypto_spec(str(CRYPTO_SPEC)).value(
        "eligibility.median_daily_quote_volume_min"
    )
    validate_pb2_ledger(
        panel.tables.rows("universe_member"),
        median_daily_quote_volume_min=Fraction(threshold),
    )


def test_the_built_tables_load_through_load_world_tables(
    synthetic: Synthetic, frozen_short_span: FrozenSpec
) -> None:
    """The frozen evaluator's loader accepts the site's tables and its region-named reads work."""
    panel, _fixture, root = synthetic
    spec, _spec_path = frozen_short_span
    world = load_world_tables(root, context=discovery_context(region_calendar(spec)))
    assert len(world.day_dates) == 30
    instrument = "binance_usdm:AAAUSDT"
    decision = f"{panel.accounting.decision_first}T00:00:00.000Z"
    member = world.member(instrument, decision)
    assert member is not None
    assert member.eligible
    assert world.daily_day(panel.accounting.decision_first)
    bar = world.fill_bar(instrument, decision)
    assert bar.kind == "fill_bar"
    assert bar.open_time_iso == f"{panel.accounting.decision_first}T01:00:00.000Z"
    settlements = world.funding_day(panel.accounting.decision_first)
    assert len(settlements) == (len(FIXTURE_SYMBOLS) + 1) * 3  # three per ranked instrument
    for row in settlements:
        world.assert_settlement_mark(row)
    assert world.close_reason(instrument, decision) is None


def test_a_validation_region_row_is_refused_at_load(
    synthetic: Synthetic, frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """A row outside the declared region fails closed (the seal is a property of the row)."""
    panel, _fixture, _root = synthetic
    spec, _spec_path = frozen_short_span
    context = discovery_context(region_calendar(spec))
    validation_day = str(spec.value("partition.validation_start"))
    with pytest.raises(SealedAccessError):
        require_in_region(context, store=Store.DERIVED_DAILY_BARS, day_iso=validation_day)
    extra = (
        "binance_usdm:AAAUSDT",
        "AAAUSDT",
        "10000",
        validation_day,
        "100",
        "1000",
        "24",
        f"{validation_day}T23:59:59.999Z",
        render_bool(True),
        "",
    )
    injected = TableSet(
        tables={
            name: panel.tables.rows(name) + ((extra,) if name == "bars_daily" else ())
            for name, _ in M2_TABLE_FILES
        }
    )
    injected_path = tmp_path / "injected"
    injected.write(injected_path)
    with pytest.raises(SealedAccessError):
        load_world_tables(injected_path, context=context)


def _manifest_archive_of(
    fixture: SyntheticFixture, *, attribute: str, feed: str, symbol: str
) -> Path:
    """One archive a build reads, **chosen** from its manifest rather than picked by ``rglob``.

    The fixture writes eighteen archives under hash-named snapshot directories, and ``rglob``
    returns them in no stable order across processes, so a tamper must land on a file the builder
    certainly reads: the declared manifest entry of an eligible (hence ranked) symbol is read by
    every build, and its snapshot directory holds exactly one archive (the raw zone's own layout).
    An unread archive would make the tamper invisible — the flaky ``DID NOT RAISE`` — so the pick
    is the manifest's own, never the directory listing's.
    """
    manifest: Path = getattr(fixture.sources, attribute)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    entries = [
        entry
        for entry in document["entries"]
        if str(entry["feed"]) == feed and str(entry["symbol"]) == symbol
    ]
    assert len(entries) == 1, f"{symbol}/{feed}: {entries}"
    directory = fixture.sources.raw_root / fixture.sources.provider / str(entries[0]["snapshot_id"])
    archives = sorted(directory.glob("*.zip"))
    assert len(archives) == 1, archives
    return archives[0]


def test_an_archive_digest_mismatch_refuses(tmp_path: Path, frozen_short_span: FrozenSpec) -> None:
    """A raw archive whose bytes moved is refused before it is parsed (never best-effort)."""
    spec, spec_path = frozen_short_span
    _panel, fixture, _root = synthetic_panel(tmp_path, spec=spec, spec_path=spec_path)
    archive = _manifest_archive_of(
        fixture, attribute="klines_manifest", feed="um_klines", symbol=FIXTURE_SYMBOLS[0]
    )
    with zipfile.ZipFile(archive, "a") as handle:
        handle.writestr("extra.txt", "tampered\n")
    with pytest.raises(P2Error) as refusal:
        build_panel_tables(
            spec=spec,
            spec_path=spec_path,
            sources=fixture.sources,
            median_daily_quote_volume_min=median_daily_quote_volume_min_from_crypto_spec(
                CRYPTO_SPEC
            ),
        )
    assert refusal.value.code is P2Refusal.ARCHIVE_DIGEST_MISMATCH


def test_every_feed_of_the_input_set_is_read_by_the_builder(
    tmp_path: Path, frozen_short_span: FrozenSpec
) -> None:
    """Each of the fixture's three feeds is read: a tamper in any of them refuses, typed.

    The digest-mismatch test pins the kline path; these two cases pin the funding and the mark
    paths (E-P2-5's ruling feeds the settlement tables the ranked union, so a tampered settlement
    archive must refuse there too). Each archive is **chosen from its manifest** — never picked by
    directory order — so a case cannot silently land on a file the builder never reads.
    """
    spec, spec_path = frozen_short_span
    threshold = median_daily_quote_volume_min_from_crypto_spec(CRYPTO_SPEC)
    for attribute, feed, stem in (
        ("funding_manifest", "um_funding_rate", "fundingRate"),
        ("mark_manifest", "um_mark_price_klines", "1h"),
    ):
        panel, fixture, _root = synthetic_panel(
            tmp_path / attribute, spec=spec, spec_path=spec_path
        )
        assert panel.accounting.decisions  # the clean build of this input set is the control
        path = _manifest_archive_of(
            fixture, attribute=attribute, feed=feed, symbol=FIXTURE_SYMBOLS[0]
        )
        assert stem in path.name
        with zipfile.ZipFile(path, "a") as handle:
            handle.writestr("extra.txt", "tampered\n")
        with pytest.raises(P2Error) as refusal:
            build_panel_tables(
                spec=spec,
                spec_path=spec_path,
                sources=fixture.sources,
                median_daily_quote_volume_min=threshold,
            )
        assert refusal.value.code is P2Refusal.ARCHIVE_DIGEST_MISMATCH, feed


def _absent_sources(missing: Path) -> PanelSources:
    """A declared source set under a path that does not exist (nothing is read from the test)."""
    return PanelSources(
        membership_log=missing / "log.jsonl.gz",
        klines_manifest=missing / "klines.json",
        funding_manifest=missing / "funding.json",
        mark_manifest=missing / "mark.json",
        raw_root=missing / "raw",
    )


def test_the_real_site_accepts_the_declared_real_world_and_reads_its_sources(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """E-P2-1 ruled: W-RD is declared, so the real site proceeds to its declared sources."""
    spec, spec_path = frozen_short_span
    missing = tmp_path / "absent"
    with pytest.raises(P2Error) as refusal:
        real_site(
            spec=spec,
            spec_path=spec_path,
            sources=_absent_sources(missing),
            crypto_spec_path=CRYPTO_SPEC,
            campaign_id="P2-TEST-0001",
            world_id="W-RD",
            design="real_panel",
            out_dir=tmp_path / "out",
        )
    # the declaration boundary no longer refuses: the refusal is the missing source, and the
    # build wrote nothing (the site is written only after it is built)
    assert refusal.value.code is P2Refusal.SOURCE_MISSING
    assert P2Refusal.WORLD_NOT_DECLARED.value not in str(refusal.value)
    assert not (tmp_path / "out").exists()


def test_the_real_site_refuses_an_undeclared_world_before_reading_anything(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """An id no index row declares refuses before any read (the boundary keeps its teeth)."""
    spec, spec_path = frozen_short_span
    missing = tmp_path / "absent"
    with pytest.raises(P2Error) as refusal:
        real_site(
            spec=spec,
            spec_path=spec_path,
            sources=_absent_sources(missing),
            crypto_spec_path=CRYPTO_SPEC,
            campaign_id="P2-TEST-0002",
            world_id="W-XX",
            design="real_panel",
            out_dir=tmp_path / "out",
        )
    assert refusal.value.code is P2Refusal.WORLD_NOT_DECLARED
    assert "W-RD" in str(refusal.value)
    assert not (tmp_path / "out").exists()


def test_the_real_site_refuses_a_real_panel_under_a_synthetic_world_id(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """A real-data campaign is never labelled a synthetic world (the [G p.25] bound stays clean)."""
    spec, spec_path = frozen_short_span
    missing = tmp_path / "absent"
    for world_id, design in (("W-ZE", "zero_edge"), ("W-ZE", "real_panel"), ("W-RD", "zero_edge")):
        with pytest.raises(P2Error) as refusal:
            real_site(
                spec=spec,
                spec_path=spec_path,
                sources=_absent_sources(missing),
                crypto_spec_path=CRYPTO_SPEC,
                campaign_id="P2-TEST-0003",
                world_id=world_id,
                design=design,
                out_dir=tmp_path / "out",
            )
        assert refusal.value.code is P2Refusal.REAL_PANEL_WORLD_MISMATCH, (world_id, design)
        assert "section 13.1" in str(refusal.value)
    assert not (tmp_path / "out").exists()


def test_the_accounting_mapping_is_json_and_matches_the_tables(
    synthetic: Synthetic, tmp_path: Path
) -> None:
    """The accounting block is JSON-safe and its table counts equal the written rows."""
    panel, _fixture, _root = synthetic
    mapping = panel.accounting.to_mapping()
    round_tripped = json.loads(json.dumps(mapping, sort_keys=True))
    assert dict(round_tripped["table_rows"]) == {
        name: len(panel.tables.rows(name)) for name, _ in M2_TABLE_FILES
    }
    assert round_tripped["world_hash"] == panel.tables.world_hash()
    assert round_tripped["spec_sha256"] == mapping["spec_sha256"]
    written = panel.tables.write(tmp_path / "written")
    assert {path.name for path in written} == {file_name for _, file_name in M2_TABLE_FILES}
    assert ACCOUNTING_FILE not in {path.name for path in written}


def test_the_ledger_reader_refuses_a_non_pb2_row(tmp_path: Path) -> None:
    """A ledger row that is not the PB2 shape refuses typed (a refusal, not an empty panel)."""
    path = tmp_path / "log.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(json.dumps({"not_a": "universe_member"}) + "\n")
    with pytest.raises(P2Error) as refusal:
        read_ledger(path, first_day=date(2020, 1, 1), last_day=date(2020, 1, 2))
    assert refusal.value.code is P2Refusal.LEDGER_SCHEMA_UNSUPPORTED


# ------------------------------------------- the monthly + daily union (`specs/p2_design.md` §17)
#: The feed the union's entries carry (the um_klines archive family).
KLINES_FEED = "um_klines"


def _kline_text_of(fixture: SyntheticFixture, snapshot_id: str) -> str:
    """One raw kline archive's CSV text (the raw zone's own layout: one file per snapshot)."""
    directory = fixture.sources.raw_root / fixture.sources.provider / snapshot_id
    archives = sorted(directory.glob("*.zip"))
    assert len(archives) == 1, archives
    with zipfile.ZipFile(archives[0]) as archive:
        names = archive.namelist()
        assert len(names) == 1, names
        return archive.read(names[0]).decode("utf-8")


def _write_zip(raw_root: Path, provider: str, name: str, text: str) -> tuple[str, str, int]:
    """Write one archive into the raw zone and return ``(snapshot_id, sha256, byte_size)``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{name}.csv", text)
    payload = buffer.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    snapshot_id = f"{provider}-{digest[:16]}"
    directory = raw_root / provider / snapshot_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name}.zip").write_bytes(payload)
    return snapshot_id, digest, len(payload)


def _monthly_entry(fixture: SyntheticFixture, *, symbol: str) -> dict[str, object]:
    """One symbol's monthly ``um_klines`` manifest entry."""
    document = json.loads(fixture.sources.klines_manifest.read_text(encoding="utf-8"))
    monthly = [
        entry
        for entry in document["entries"]
        if entry["feed"] == KLINES_FEED
        and entry["period_kind"] == "month"
        and entry["symbol"] == symbol
    ]
    assert len(monthly) == 1, monthly
    return monthly[0]


def _day_lines_of(text: str, day_iso: str) -> tuple[list[str], list[str]]:
    """The venue's own 24 hourly rows of one day, and the archive's other rows."""
    midnight = int(
        datetime.combine(date.fromisoformat(day_iso), dtime(0, 0), tzinfo=UTC).timestamp() * 1000
    )
    day_lines: list[str] = []
    other: list[str] = []
    for line in text.splitlines():
        opened = int(line.split(",", 1)[0])
        (day_lines if midnight <= opened < midnight + 86_400_000 else other).append(line)
    assert len(day_lines) == 24, day_lines
    return day_lines, other


def _split_klines_day(
    fixture: SyntheticFixture,
    *,
    symbol: str,
    day_iso: str,
    month_text: str,
    day_lines: list[str],
    monthly_hours: frozenset[int],
    daily_deltas: tuple[str, ...] = ("0.25",),
    include_daily: bool = True,
) -> None:
    """Rewrite one symbol's klines into the real defect's shape (§17.1).

    ``month_text``/``day_lines`` are the venue's pristine rows (read once, before any rewrite). The
    monthly archive keeps ``day_iso``'s rows of ``monthly_hours`` only (the venue's truncated
    month); a daily archive carries the day's full 24 hours with its close column shifted by each
    ``daily_deltas`` entry (inside the row's own high/low, so the venue's own parser accepts it and
    a test can tell the two tapes apart). ``include_daily=False`` writes the same monthly archive
    and leaves the manifest without a daily entry: the control, exactly the read the pre-package
    build made.
    """
    manifest_path = fixture.sources.klines_manifest
    document = json.loads(manifest_path.read_text(encoding="utf-8"))
    kept = [
        line
        for line in month_text.splitlines()
        if line not in set(day_lines) or _hour_of(line, day_iso) in monthly_hours
    ]
    assert len(kept) == len(month_text.splitlines()) - (24 - len(monthly_hours))
    entries = [
        entry
        for entry in document["entries"]
        if not (
            entry["feed"] == KLINES_FEED
            and entry["symbol"] == symbol
            and entry["period_kind"] == "day"
            and entry["period"] == day_iso
        )
    ]
    document["entries"] = entries
    entry = next(
        entry
        for entry in entries
        if entry["feed"] == KLINES_FEED
        and entry["period_kind"] == "month"
        and entry["symbol"] == symbol
    )
    snapshot_id, digest, size = _write_zip(
        fixture.sources.raw_root,
        fixture.sources.provider,
        f"{symbol}-1h-{entry['period']}",
        "\n".join(kept) + "\n",
    )
    entry.update(
        {
            "sha256": digest,
            "byte_size": size,
            "snapshot_id": snapshot_id,
            "row_count": len(kept),
            "first_open_time_utc": "2020-01-01T00:00:00.000000Z",
            "last_close_time_utc": f"{day_iso}T23:59:59.999000Z",
        }
    )
    daily = [
        {
            **entry,
            "period": day_iso,
            "period_kind": "day",
            "row_count": len(day_lines),
            "url": f"synthetic://daily/{symbol}-1h-{day_iso}-{index}.zip",
            **_daily_archive(fixture, symbol, day_iso, index, delta, day_lines),
        }
        for index, delta in enumerate(daily_deltas)
    ]
    if include_daily:
        entries.extend(daily)
    manifest_path.write_text(
        json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )


def _hour_of(line: str, day_iso: str) -> int:
    """One hourly row's UTC hour within its own day (the row's open time is its first field)."""
    midnight = int(
        datetime.combine(date.fromisoformat(day_iso), dtime(0, 0), tzinfo=UTC).timestamp() * 1000
    )
    return (int(line.split(",", 1)[0]) - midnight) // 3_600_000


def _daily_archive(
    fixture: SyntheticFixture,
    symbol: str,
    day_iso: str,
    index: int,
    delta: str,
    day_lines: list[str],
) -> dict[str, object]:
    """One daily archive's manifest cells (its closes shifted by ``delta``, inside high/low)."""
    modified = [
        ",".join(
            [
                *line.split(",")[:4],
                str(Decimal(line.split(",")[4]) + Decimal(delta)),
                *line.split(",")[5:],
            ]
        )
        for line in day_lines
    ]
    name = f"{symbol}-1h-{day_iso}" if index == 0 else f"{symbol}-1h-{day_iso}-{index}"
    snapshot_id, digest, size = _write_zip(
        fixture.sources.raw_root, fixture.sources.provider, name, "\n".join(modified) + "\n"
    )
    return {"sha256": digest, "byte_size": size, "snapshot_id": snapshot_id}


def _build(spec: SearchSpec, spec_path: Path, fixture: SyntheticFixture) -> PanelTables:
    """The real builder over the fixture's (possibly rewritten) sources."""
    return build_panel_tables(
        spec=spec,
        spec_path=spec_path,
        sources=fixture.sources,
        median_daily_quote_volume_min=median_daily_quote_volume_min_from_crypto_spec(CRYPTO_SPEC),
    )


def _daily_row(panel: PanelTables, instrument: str, day_iso: str) -> tuple[str, ...] | None:
    """One instrument-day's ``bars_daily`` row, or ``None`` when the table carries no row."""
    for row in panel.tables.rows("bars_daily"):
        if row[0] == instrument and row[3] == day_iso:
            return row
    return None


def _hourly_rows(panel: PanelTables, instrument: str, day_iso: str) -> tuple[tuple[str, ...], ...]:
    """One instrument-decision's ``bars_hourly`` rows, in table order."""
    return tuple(
        row
        for row in panel.tables.rows("bars_hourly")
        if row[0] == instrument and row[2].startswith(day_iso)
    )


def _defect_tape(tmp_path: Path) -> tuple[SyntheticFixture, list[str], str]:
    """A generated input set plus the venue's own rows of the last fixture day.

    Returns ``(fixture, day_lines, month_text)``: the synthetic real-shaped input set, the 24
    hourly rows of ``FIXTURE_LAST_DAY`` for the first eligible symbol, and that symbol's monthly
    CSV text — both read **before** any rewrite, so a test can rebuild the defect and its control
    from the same pristine tape (the helper rewrites the archive in place).
    """
    fixture = synthetic_sources(
        tmp_path / "inputs",
        first_day=date.fromisoformat(FIXTURE_FIRST_DAY),
        last_day=date.fromisoformat(FIXTURE_LAST_DAY),
    )
    entry = _monthly_entry(fixture, symbol=FIXTURE_SYMBOLS[0])
    month_text = _kline_text_of(fixture, str(entry["snapshot_id"]))
    day_lines, _other = _day_lines_of(month_text, FIXTURE_LAST_DAY)
    return fixture, day_lines, month_text


def test_the_union_reads_a_day_the_monthly_archive_lacks(
    tmp_path: Path, frozen_short_span: FrozenSpec
) -> None:
    """The 0008 blocker's shape: a day the monthly archive omits is priced by its daily entry.

    The monthly archive ends the day before the last decision day (the venue's truncated month, the
    real 2022-02/2022-04 shape); the venue's daily file for that day carries all 24 hours. The
    union prices the day as a usable 24/24 bar; the control — the same monthly archive with no
    daily entry, exactly the read the pre-package build made — carries **no row at all** for that
    instrument-day, which is what made the feasibility screen refuse it (§17.1).
    """
    spec, spec_path = frozen_short_span
    day_iso = FIXTURE_LAST_DAY
    instrument = f"binance_usdm:{FIXTURE_SYMBOLS[0]}"
    fixture, day_lines, month_text = _defect_tape(tmp_path)
    # the control first: the monthly archive without the day at all (the truncated month)
    _split_klines_day(
        fixture,
        symbol=FIXTURE_SYMBOLS[0],
        day_iso=day_iso,
        month_text=month_text,
        day_lines=day_lines,
        monthly_hours=frozenset(),
        include_daily=False,
    )
    control = _build(spec, spec_path, fixture)
    assert _daily_row(control, instrument, day_iso) is None
    # ... and the union: the same monthly archive, plus the venue's daily entry for the day
    _split_klines_day(
        fixture,
        symbol=FIXTURE_SYMBOLS[0],
        day_iso=day_iso,
        month_text=month_text,
        day_lines=day_lines,
        monthly_hours=frozenset(),
    )
    priced = _build(spec, spec_path, fixture)
    row = _daily_row(priced, instrument, day_iso)
    assert row is not None
    assert row[6] == "24", row
    assert row[8] == render_bool(True), row
    assert row[9] == "", row
    # the day's close is the daily tape's own last hour, shifted by the marker delta (1/4)
    pristine_close = Decimal(day_lines[-1].split(",")[4])
    assert row[4] == str(Fraction(pristine_close + Decimal("0.25"))), row
    # the eligibility sets are the membership log's own source, untouched by the union: the two
    # builds publish the same ledger rows (the site never re-decides eligibility)
    assert control.tables.rows("universe_member") == priced.tables.rows("universe_member")
    assert priced.accounting.instruments_eligible == control.accounting.instruments_eligible
    assert priced.accounting.bars_usable_days > control.accounting.bars_usable_days


def test_the_union_prefers_the_monthly_archive_hour_for_hour(
    tmp_path: Path, frozen_short_span: FrozenSpec
) -> None:
    """Hour for hour the monthly archive wins: a daily entry fills only what the month lacks."""
    spec, spec_path = frozen_short_span
    day_iso = FIXTURE_LAST_DAY
    instrument = f"binance_usdm:{FIXTURE_SYMBOLS[0]}"
    fixture, day_lines, month_text = _defect_tape(tmp_path)
    complete = _build(spec, spec_path, fixture)
    # the monthly keeps hours 00..12 (the fill bar 01:00 included); the daily carries all 24 hours
    # with every close shifted by the marker delta
    _split_klines_day(
        fixture,
        symbol=FIXTURE_SYMBOLS[0],
        day_iso=day_iso,
        month_text=month_text,
        day_lines=day_lines,
        monthly_hours=frozenset(range(13)),
    )
    union = _build(spec, spec_path, fixture)
    # the shared hours keep the monthly tape's values (the daily's shifted closes never appear):
    # the fill bar (01:00, which the monthly archive carries) is byte-identical to the pristine
    # build's, while the day's 23:00 bar — an hour only the daily carries — is the daily's own
    union_rows = _hourly_rows(union, instrument, day_iso)
    complete_rows = _hourly_rows(complete, instrument, day_iso)
    union_fill = [row for row in union_rows if row[10] == "fill_bar"]
    union_signal = [row for row in union_rows if row[10] == "signal_price_bar"]
    complete_fill = [row for row in complete_rows if row[10] == "fill_bar"]
    complete_signal = [row for row in complete_rows if row[10] == "signal_price_bar"]
    assert union_fill
    assert union_fill == complete_fill
    assert len(union_signal) == len(complete_signal) == 1
    assert Fraction(union_signal[0][7]) == Fraction(complete_signal[0][7]) + Fraction(1, 4)
    # the day is completed by the hours only the daily carries, and its close is the daily's own
    # last hour: the pristine month's close for hour 23 plus the marker delta
    union_row = _daily_row(union, instrument, day_iso)
    complete_row = _daily_row(complete, instrument, day_iso)
    assert union_row is not None
    assert complete_row is not None
    assert union_row[6] == complete_row[6] == "24"
    assert union_row[4] == str(Fraction(complete_row[4]) + Fraction(1, 4)), union_row
    # the control (the monthly only) is the same day, incomplete: hours 13..23 are the month's gap
    _split_klines_day(
        fixture,
        symbol=FIXTURE_SYMBOLS[0],
        day_iso=day_iso,
        month_text=month_text,
        day_lines=day_lines,
        monthly_hours=frozenset(range(13)),
        include_daily=False,
    )
    control = _build(spec, spec_path, fixture)
    control_row = _daily_row(control, instrument, day_iso)
    assert control_row is not None
    assert control_row[6] != "24"
    assert control_row[8] == render_bool(False), control_row


def test_the_union_is_independent_of_manifest_order(
    tmp_path: Path, frozen_short_span: FrozenSpec
) -> None:
    """The same entries in any order (and a repeated daily entry) build the same world."""
    spec, spec_path = frozen_short_span
    day_iso = FIXTURE_LAST_DAY
    fixture, day_lines, month_text = _defect_tape(tmp_path)
    # two daily files for the same day: the merge must settle which is used by its own declared
    # order (kind, period, snapshot id), never by the manifest's file order
    _split_klines_day(
        fixture,
        symbol=FIXTURE_SYMBOLS[0],
        day_iso=day_iso,
        month_text=month_text,
        day_lines=day_lines,
        monthly_hours=frozenset(),
        daily_deltas=("0.25", "0.5"),
    )
    canonical = _build(spec, spec_path, fixture)
    document = json.loads(fixture.sources.klines_manifest.read_text(encoding="utf-8"))
    document["entries"] = list(reversed(document["entries"]))
    fixture.sources.klines_manifest.write_text(
        json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    shuffled = _build(spec, spec_path, fixture)
    assert shuffled.tables.world_hash() == canonical.tables.world_hash()
    assert shuffled.tables.rows("bars_daily") == canonical.tables.rows("bars_daily")
    assert shuffled.tables.rows("bars_hourly") == canonical.tables.rows("bars_hourly")


def test_the_klines_projection_carries_the_period_kind_and_is_monthly_by_default(
    tmp_path: Path, frozen_short_span: FrozenSpec
) -> None:
    """C5's contract is the default; the union's daily entries appear only when asked for."""
    _spec, _spec_path = frozen_short_span
    day_iso = FIXTURE_LAST_DAY
    fixture, day_lines, month_text = _defect_tape(tmp_path)
    _split_klines_day(
        fixture,
        symbol=FIXTURE_SYMBOLS[0],
        day_iso=day_iso,
        month_text=month_text,
        day_lines=day_lines,
        monthly_hours=frozenset(),
    )
    monthly = read_klines_manifest(fixture.sources.klines_manifest)
    both = read_klines_manifest(fixture.sources.klines_manifest, include_daily=True)
    assert monthly
    assert all(entry.period_kind == "month" for entry in monthly)
    assert len(both) == len(monthly) + 1
    assert {entry.period_kind for entry in both} == {"month", "day"}
    day = next(entry for entry in both if entry.period_kind == "day")
    assert day.symbol == FIXTURE_SYMBOLS[0]
    assert day.period == day_iso
    assert day.row_count == 24
    # the default projection is exactly what the pre-package reader returned: same rows, same order
    assert monthly == tuple(entry for entry in both if entry.period_kind == "month")
