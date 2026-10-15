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
    assert len(panel.tables.rows("funding")) == len(FIXTURE_SYMBOLS) * days * 3
    assert len(panel.tables.rows("hourly_mark_bars")) == len(panel.tables.rows("funding"))
    assert len(panel.tables.rows("universe_member")) == ranked * decisions
    assert accounting.bars_usable_days == ranked * days
    assert accounting.bars_nonpositive_close_days == 0
    assert accounting.holes_without_mark == 0
    assert len(accounting.world_hash) == 64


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
    assert len(settlements) == len(FIXTURE_SYMBOLS) * 3  # three settlements per day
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


def test_an_archive_digest_mismatch_refuses(tmp_path: Path, frozen_short_span: FrozenSpec) -> None:
    """A raw archive whose bytes moved is refused before it is parsed (never best-effort)."""
    spec, spec_path = frozen_short_span
    _panel, fixture, _root = synthetic_panel(tmp_path, spec=spec, spec_path=spec_path)
    archive = next(fixture.sources.raw_root.rglob("*.zip"))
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


def test_the_real_site_refuses_an_undeclared_world_before_reading_anything(
    frozen_short_span: FrozenSpec, tmp_path: Path
) -> None:
    """E-P2-1: a real-panel world has no declared index row, so the site refuses before any read."""
    spec, spec_path = frozen_short_span
    missing = tmp_path / "absent"
    sources = PanelSources(
        membership_log=missing / "log.jsonl.gz",
        klines_manifest=missing / "klines.json",
        funding_manifest=missing / "funding.json",
        mark_manifest=missing / "mark.json",
        raw_root=missing / "raw",
    )
    with pytest.raises(P2Error) as refusal:
        real_site(
            spec=spec,
            spec_path=spec_path,
            sources=sources,
            crypto_spec_path=CRYPTO_SPEC,
            campaign_id="P2-TEST-0001",
            world_id="W-RD",
            design="real_panel",
            out_dir=tmp_path / "out",
        )
    assert refusal.value.code is P2Refusal.WORLD_NOT_DECLARED
    assert "declared real-world index row" in str(refusal.value)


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
