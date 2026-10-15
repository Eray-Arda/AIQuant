"""P2 acceptance: the real site's tables, its ledger mapping, its accounting and its region gate.

Every test here runs against a **generated real-shaped** input set (a gzipped PB2 ledger, PB1-shaped
manifests and zipped headerless kline / headered funding CSVs) under ``tmp_path``: the code path is
the real one, the data is not. No test of this package reads ``data/``.
"""

from __future__ import annotations

import gzip
import json
import zipfile
from datetime import date, timedelta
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
