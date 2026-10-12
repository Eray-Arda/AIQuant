"""Shared helpers for the C6 tests: the frozen fixture spec, the registry and the phase wiring.

The **fixture spec** is built from the real ``specs/search_spec.yaml`` tree with declared overrides
(status, the two C0B-MEASURED blocks, MERNE, the C6-A3 draw procedure), re-validated through the
real loader, and hashed with the real canonical procedure. Nothing here edits the real spec file:
C0b owns it, and a campaign refuses a DRAFT spec - which is the correct behaviour today and is
tested.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

from aiquant.search.dsl import DslLimits
from aiquant.search.spec import SearchSpec, load_search_spec, parse_search_spec, spec_hash

REPO = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO / "specs" / "search_spec.yaml"
C6_FIXTURES = REPO / "tests" / "fixtures" / "hand" / "c6"

#: The declared overrides that turn the real DRAFT tree into a FROZEN fixture spec.
FROZEN_OVERRIDES: tuple[tuple[str, object], ...] = (
    ("metadata.status", "FROZEN_v1"),
    ("partition.market_data_cutoff", "2026-09-30"),
    ("partition.first_discovery_date", "2020-01-01"),
    ("partition.coverage_digest", "b" * 64),
    ("merne.measured_daily_cost_drag", "1/200"),
    ("merne.merne_value", "1/100"),
    ("generator.fitted_vector", "fixture-scale declared vector (tests only)"),
    (
        "seeds.certification_draw_procedure",
        "declared fixture draw: disjoint arithmetic progressions per design, separated by 100000, "
        "drawn after the procedure freeze (C6-A3)",
    ),
)


def _set_value(tree: dict[str, Any], dotted: str, value: object) -> None:
    """Replace one leaf (resolved or unresolved) with a frozen parameter carrying ``value``."""
    node: Any = tree
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node[part]
    leaf = parts[-1] if parts[-1] in node else None
    if leaf is None:
        node[parts[-1]] = {"value": value, "source": "[G p.21, 35]; PD30"}
        return
    source = node[leaf].get("source", "[G p.21, 35]; PD30")
    node[leaf] = {"value": value, "source": source, "note": "fixture override (tests only)"}


def frozen_fixture_spec_text() -> str:
    """The FROZEN fixture spec as YAML text (the real tree with the declared overrides)."""
    spec = load_search_spec(SPEC_PATH)
    tree: dict[str, Any] = deepcopy(dict(spec.tree))
    for dotted, value in FROZEN_OVERRIDES:
        _set_value(tree, dotted, value)
    return yaml.safe_dump(tree, sort_keys=True, allow_unicode=True)


def frozen_fixture_spec() -> SearchSpec:
    """The FROZEN fixture spec, validated through the real loader (a bad override refuses here)."""
    return parse_search_spec(frozen_fixture_spec_text())


def frozen_spec_file(tmp_path: Path) -> Path:
    """Write the FROZEN fixture spec to a file (the CLI reads a path)."""
    path = tmp_path / "search_spec_fixture.yaml"
    path.write_text(frozen_fixture_spec_text(), encoding="utf-8")
    return path


def drifted_spec_hash() -> str:
    """A hash that is deliberately not the fixture spec's (for a mismatch assertion)."""
    return spec_hash({"not": "the spec"})


def limits_for(spec: SearchSpec) -> DslLimits:
    """The DSL limits of a spec object (the loader's own fields, read from the same tree)."""
    value = spec.value
    grid = tuple(int(day) for day in value("dsl_limits.window_grid_days"))
    return DslLimits(
        window_grid_days=grid,
        expression_depth_max=int(value("search.expression_depth_max")),
        tunable_parameters_max=int(value("search.tunable_parameters_max")),
        window_grid_source="fixture spec (tests only)",
        depth_source="fixture spec (tests only)",
        parameters_source="fixture spec (tests only)",
        spec_sha256=spec.sha256,
        spec_path=str(SPEC_PATH),
    )


def fixtures() -> Mapping[str, dict[str, Any]]:
    """Every C6 fixture document, keyed by base name (the checked artefacts, never re-derived)."""
    out: dict[str, dict[str, Any]] = {}
    for name in (
        "00_campaign_record",
        "01_seeds_calibration_power",
        "02_bound_per_design",
        "03_gate_c_record",
        "04_runtime_and_cost",
    ):
        loaded = yaml.safe_load((C6_FIXTURES / f"{name}.yaml").read_text(encoding="utf-8"))
        assert isinstance(loaded, dict)
        out[name] = loaded
    return out
