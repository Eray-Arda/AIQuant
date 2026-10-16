"""Shared support for the P2 tests: a short-span frozen spec and the synthetic real-shaped panel.

The P2 site reads the **locked partition** of whatever spec it is given, and its synthetic
real-shaped input set must cover that partition's every day (a span day without bars is a typed
refusal). A four-year fixture would be a slow test, so this module writes the repository's own
FROZEN_v4 fixture spec (``tests/unit/campaigns/support.py``) with the two partition dates replaced
by a **declared fixture-scale span** — the same override pattern the C6 suite uses, through the real
loader (``parse_search_spec``), never a silently patched object.

Nothing here reads ``data/``.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml
from tests.unit.campaigns.support import frozen_fixture_spec

from aiquant.holdout.seal import AccessContext
from aiquant.nulls.manifest import WorldManifest, make_manifest
from aiquant.phase1.site import (
    P2Site,
    PanelTables,
    SyntheticFixture,
    build_panel_tables,
    discovery_context,
    median_daily_quote_volume_min_from_crypto_spec,
    region_calendar,
    synthetic_sources,
)
from aiquant.search.spec import SearchSpec, parse_search_spec

REPO = Path(__file__).resolve().parents[3]
CRYPTO_SPEC = REPO / "specs" / "crypto_spec.yaml"

#: The synthetic fixture's declared span: one month of the locked region's own calendar.
FIXTURE_FIRST_DAY = "2020-01-01"
FIXTURE_LAST_DAY = "2020-01-30"
#: The fixture's instruments (five eligible names: the frozen portfolio's leg rule needs five).
FIXTURE_SYMBOLS = ("AAAUSDT", "BBBUSDT", "CCCUSDT", "EEEUSDT", "FFFUSDT")
#: The fixture site's declared world (a certified design: the fixture-scale path of the entry).
FIXTURE_WORLD_ID = "W-ZE"
FIXTURE_DESIGN = "zero_edge"


def short_span_spec(
    tmp_path: Path,
    *,
    last_day: str = FIXTURE_LAST_DAY,
    first_day: str = FIXTURE_FIRST_DAY,
    max_hypotheses: int | None = None,
) -> tuple[SearchSpec, Path]:
    """The FROZEN fixture spec with a short locked span, written to ``tmp_path``.

    ``max_hypotheses`` overrides the declared hypothesis ceiling when a scenario wants more admitted
    proposals than the frozen 20 (§16.1: the ceiling is hard, so a campaign that proposes 12 per
    round must declare room for the rounds it asks to run). ``None`` keeps the frozen leaf.

    Returns:
        ``(spec, path)`` — the validated spec object and the file the CLI reads it from.
    """
    base = frozen_fixture_spec()
    tree: dict[str, Any] = deepcopy(dict(base.tree))
    overrides: list[tuple[str, object]] = [
        ("partition.first_discovery_date", first_day),
        ("partition.discovery_end", last_day),
    ]
    if max_hypotheses is not None:
        overrides.append(("search.hypotheses_max", max_hypotheses))
    for dotted, value in overrides:
        node: Any = tree
        parts = dotted.split(".")
        for part in parts[:-1]:
            node = node[part]
        node[parts[-1]] = {
            "value": value,
            "source": "PD30; [G p.21]",
            "note": "fixture override (tests only): the synthetic panel's own span",
        }
    path = tmp_path / "search_spec_short_span.yaml"
    path.write_text(yaml.safe_dump(tree, sort_keys=True, allow_unicode=True), encoding="utf-8")
    return parse_search_spec(path.read_text(encoding="utf-8")), path


def stub_clock() -> Callable[[], float]:
    """A deterministic **declared** clock: one whole second per read (a test's own time).

    ``run_p2_campaign`` measures its runtime/cost actuals with the clock it is given (§16.4), so a
    test that asserts a record's byte identity between two runs passes this one: the same run shape
    reads the clock the same number of times, so every interval is exactly one second and the
    measured block is identical. The counter is a fresh iterator per run, so the two runs agree by
    construction rather than by timing luck.
    """
    ticks = itertools.count()
    return lambda: float(next(ticks))


def fitted_vector_of(spec: SearchSpec) -> dict[str, str]:
    """The fixture spec's ``generator.fitted_vector`` as a ``key=value`` mapping."""
    items = spec.value("generator.fitted_vector")
    listed = items if isinstance(items, list) else [items]
    out: dict[str, str] = {}
    for item in listed:
        key, _, value = str(item).partition("=")
        out[key] = value
    return out


def synthetic_site(
    tmp_path: Path,
    *,
    spec: SearchSpec,
    spec_path: Path,
    campaign_id: str = "P2-TEST-SYNTH-0001",
    symbols: tuple[str, ...] = FIXTURE_SYMBOLS,
    fixture: SyntheticFixture | None = None,
) -> tuple[P2Site, PanelTables, SyntheticFixture, Path]:
    """A declared fixture site over the synthetic real-shaped panel (the entry's own object).

    The site is built exactly as :func:`aiquant.phase1.site.real_site` builds one — the panel
    through the real builder, the manifest from a declared index row, the discovery context — with
    the generated input set standing in for the frozen releases. Returns ``(site, panel, fixture,
    root)`` with the panel already written under ``root``.

    ``fixture`` builds the panel over an **already generated** input set instead of generating one:
    the archives are written as zip files, whose entries carry a write timestamp, so two generations
    of the same span are not byte-identical — a test that needs two sites over one tape (two
    campaigns of the same world, §15's reuse guard) generates it once and builds both panels from
    it. The default regenerates, exactly as before.
    """
    panel, fixture, root = synthetic_panel(
        tmp_path, spec=spec, spec_path=spec_path, symbols=symbols, fixture=fixture
    )
    manifest: WorldManifest = make_manifest(
        FIXTURE_WORLD_ID,
        tables_hash=panel.tables.world_hash(),
        generator_parameters=panel.accounting.manifest_parameters(),
        moment_vector=fitted_vector_of(spec),
        moment_vector_null_reason=None,
    )
    context: AccessContext = discovery_context(region_calendar(spec))
    return (
        P2Site(
            campaign_id=campaign_id,
            world_id=FIXTURE_WORLD_ID,
            design=FIXTURE_DESIGN,
            panel=panel,
            manifest=manifest,
            context=context,
            root=root,
        ),
        panel,
        fixture,
        root,
    )


def synthetic_panel(
    tmp_path: Path,
    *,
    spec: SearchSpec,
    spec_path: Path,
    symbols: tuple[str, ...] = FIXTURE_SYMBOLS,
    fixture: SyntheticFixture | None = None,
) -> tuple[PanelTables, SyntheticFixture, Path]:
    """Generate the fixture's input set (unless one is given) and build the panel.

    Returns:
        ``(panel, fixture, panel_root)`` with the panel already written under ``panel_root``.
    """
    if fixture is None:
        fixture = synthetic_sources(
            tmp_path / "inputs",
            first_day=date_from(spec, "partition.first_discovery_date"),
            last_day=date_from(spec, "partition.discovery_end"),
            symbols=symbols,
        )
    panel = build_panel_tables(
        spec=spec,
        spec_path=spec_path,
        sources=fixture.sources,
        median_daily_quote_volume_min=median_daily_quote_volume_min_from_crypto_spec(CRYPTO_SPEC),
    )
    root = tmp_path / "world"
    panel.tables.write(root)
    return panel, fixture, root


def date_from(spec: SearchSpec, dotted: str) -> Any:
    """One partition date leaf as a ``date``."""
    from datetime import date

    return date.fromisoformat(str(spec.value(dotted)))
