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

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml
from tests.unit.campaigns.support import frozen_fixture_spec

from aiquant.phase1.site import (
    PanelTables,
    SyntheticFixture,
    build_panel_tables,
    median_daily_quote_volume_min_from_crypto_spec,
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


def short_span_spec(tmp_path: Path, *, last_day: str = FIXTURE_LAST_DAY) -> tuple[SearchSpec, Path]:
    """The FROZEN fixture spec with a short locked span, written to ``tmp_path``.

    Returns:
        ``(spec, path)`` — the validated spec object and the file the CLI reads it from.
    """
    base = frozen_fixture_spec()
    tree: dict[str, Any] = deepcopy(dict(base.tree))
    for dotted, value in (
        ("partition.first_discovery_date", FIXTURE_FIRST_DAY),
        ("partition.discovery_end", last_day),
    ):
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


def synthetic_panel(
    tmp_path: Path,
    *,
    spec: SearchSpec,
    spec_path: Path,
    symbols: tuple[str, ...] = FIXTURE_SYMBOLS,
) -> tuple[PanelTables, SyntheticFixture, Path]:
    """Generate the fixture's input set and build the panel through the real builder.

    Returns:
        ``(panel, fixture, panel_root)`` with the panel already written under ``panel_root``.
    """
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
