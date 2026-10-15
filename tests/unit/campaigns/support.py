"""Shared helpers for the C6 tests: the frozen fixture spec, the registry and the phase wiring.

The **fixture spec** is built from the real ``specs/search_spec.yaml`` tree with declared overrides
(status, the two C0B-MEASURED blocks, MERNE, the C6-A3 draw procedure), re-validated through the
real loader, and hashed with the real canonical procedure. Nothing here edits the real spec file.

Since C5's re-issues the real spec is **frozen** (today ``FROZEN_v4``: C0b's measured blocks,
then C5's filled ``generator.fitted_vector``, the refreshed header, the volatility-scale process
and the sign-mix), so the C6 refusal paths that need an earlier spec read a recorded snapshot
instead: the not-yet-C0b case reads the **recorded pre-flip
DRAFT** text (:data:`DRAFT_SPEC_SNAPSHOT` — the C0b flip's input of record, whose raw and
canonical hashes are asserted against ``reports/gate_c/c0b/manifest.json`` by the C0b suite), and
the *unfitted-generator* case is built by deleting the fitted vector from the fixture tree
(:func:`fixture_spec_file_without`).
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

from aiquant.campaigns.seeds import (
    FROZEN_MANIFEST_PATHS,
    ManifestShape,
    draw_manifest,
    seed_blocks_from_spec,
)
from aiquant.search.dsl import DslLimits
from aiquant.search.spec import SearchSpec, load_search_spec, parse_search_spec, spec_hash

REPO = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO / "specs" / "search_spec.yaml"
C6_FIXTURES = REPO / "tests" / "fixtures" / "hand" / "c6"

#: The C0b flip's input of record: the pre-flip DRAFT text of ``specs/search_spec.yaml`` (no C0b
#: leaves: unresolved partition/MERNE, no draw procedure, no pinned identity).
DRAFT_SPEC_SNAPSHOT = REPO / "tests" / "unit" / "search" / "c0b_spec_draft_v1.yaml"

#: The frozen fixture-scale manifest identity the fixture spec pins (C6's read-and-refuse leaf).
FIXTURE_MANIFEST_ID = "SEED-C6-FIXTURE-0001"
FIXTURE_MANIFEST_FROZEN_AT = "2026-10-12T00:00:00Z"

#: The fixture's declared generator vector: the same ``key=value`` block shape the real spec's
#: ``generator.fitted_vector`` carries (C5 filled it at FROZEN_v2), at fixture scale. The campaign
#: entry's ``require_fitted_generator`` reads this block's shape, so the fixture must carry it.
FIXTURE_FITTED_VECTOR: tuple[str, ...] = (
    "instrument_count_fitted=4",
    "window_days_fitted=9",
    "return_variance_milli2=25",
    "return_scale_milli=5",
    "factor_load_scale=1",
    "idio_load_scale=1",
    "factor_channel_sign=positive",
    "shape_period_days=8",
    "per_instrument_scale_milli_sha256=" + "c" * 64,
    "eligible_count_path_sha256=" + "d" * 64,
    "liquidity_dispersion_sha256=" + "e" * 64,
    "entry_exit_rate=0",
    "zero_conditional_mean=enforced_exactly",
    "fit_report_sha256=" + "f" * 64,
)

#: The declared overrides that turn the real FROZEN_v4 tree into the fixture's frozen spec.
FROZEN_OVERRIDES: tuple[tuple[str, object], ...] = (
    ("metadata.status", "FROZEN_v4"),
    ("partition.market_data_cutoff", "2026-09-30"),
    ("partition.first_discovery_date", "2020-01-01"),
    ("partition.coverage_digest", "b" * 64),
    ("merne.measured_daily_cost_drag", "1/200"),
    ("merne.merne_value", "1/100"),
    ("generator.fitted_vector", list(FIXTURE_FITTED_VECTOR)),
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


def _remove_value(tree: dict[str, Any], dotted: str) -> None:
    """Delete one leaf if the tree carries it (the leaf is then simply absent, never defaulted)."""
    node: Any = tree
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node[part]
    node.pop(parts[-1], None)


def _fixture_scale_designs(spec: SearchSpec) -> tuple[str, ...]:
    """The manifest shape a fixture-scale CLI run draws without ``--worlds`` (the CLI's rule)."""
    designs = tuple(spec.value("nulls.principal_designs"))
    return designs if "planted_edge" in designs else (*designs, "planted_edge")


def pinned_manifest_identity(spec: SearchSpec) -> dict[str, str]:
    """The identity of the manifest this spec's declared fixture-scale shape draws.

    The pin is what ``seeds.certification_manifest_{id,frozen_at,sha256}`` carries: the id and the
    freeze instant declared by the fixture spec, and the canonical digest of the block shape the
    spec's own counts and designs produce (computed by the production ``draw_manifest``, so the
    pin and the drawn manifest cannot drift apart silently).
    """
    shape = seed_blocks_from_spec(spec)
    manifest = draw_manifest(
        spec,
        ManifestShape(
            designs=_fixture_scale_designs(spec),
            certification_campaigns_per_design=shape.certification_campaigns_per_design,
            calibration_campaigns_per_design=shape.calibration_campaigns_per_design,
            first_seed=shape.first_seed,
        ),
        frozen_at=FIXTURE_MANIFEST_FROZEN_AT,
        manifest_id=FIXTURE_MANIFEST_ID,
    )
    return {
        "manifest_id": manifest.manifest_id,
        "frozen_at": manifest.frozen_at,
        "sha256": manifest.sha256(),
    }


def frozen_fixture_spec_text(
    *,
    pin_manifest: bool = True,
    calibration_campaigns_per_design: int | None = None,
    certification_campaigns_per_design: int | None = None,
) -> str:
    """The FROZEN fixture spec as YAML text (the real tree with the declared overrides).

    ``pin_manifest`` gives the spec the C6 frozen-manifest identity leaves (``seeds.certification_
    manifest_{id,frozen_at,sha256}``); ``pin_manifest=False`` builds the spec a campaign path must
    refuse with ``MANIFEST_NOT_FROZEN`` (no identity is ever invented at the call site). Since
    C0b's flip the real tree already carries its own pins, so the unpinned variant **removes** them
    rather than merely declining to add the fixture's own.

    ``calibration_campaigns_per_design`` / ``certification_campaigns_per_design`` declare a
    fixture-scale shape: the CLI carries **one** ``--campaigns-per-design`` value for whichever
    phase runs, so the two declared counts are the only way a fixture-scale composition can carry
    the real spec's 20-vs-100 inequality at a runnable size. The manifest identity pin is computed
    from the declared shape, so the C6-R13 check holds at the declared counts too.
    """
    spec = load_search_spec(SPEC_PATH)
    tree: dict[str, Any] = deepcopy(dict(spec.tree))
    for dotted, value in FROZEN_OVERRIDES:
        _set_value(tree, dotted, value)
    declared_counts = (
        ("nulls.campaigns_per_design", certification_campaigns_per_design),
        ("seeds.certification_campaigns_per_design", certification_campaigns_per_design),
        ("seeds.calibration_campaigns_per_design", calibration_campaigns_per_design),
    )
    for dotted, declared in declared_counts:
        if declared is not None:
            _set_value(tree, dotted, declared)
    provisional = parse_search_spec(yaml.safe_dump(tree, sort_keys=True, allow_unicode=True))
    if pin_manifest:
        pin = pinned_manifest_identity(provisional)
        for field, dotted in FROZEN_MANIFEST_PATHS:
            _set_value(tree, dotted, pin[field])
    else:
        for _field, dotted in FROZEN_MANIFEST_PATHS:
            _remove_value(tree, dotted)
    return yaml.safe_dump(tree, sort_keys=True, allow_unicode=True)


def frozen_fixture_spec(
    *,
    pin_manifest: bool = True,
    calibration_campaigns_per_design: int | None = None,
    certification_campaigns_per_design: int | None = None,
) -> SearchSpec:
    """The FROZEN fixture spec, validated through the real loader (a bad override refuses here)."""
    return parse_search_spec(
        frozen_fixture_spec_text(
            pin_manifest=pin_manifest,
            calibration_campaigns_per_design=calibration_campaigns_per_design,
            certification_campaigns_per_design=certification_campaigns_per_design,
        )
    )


def frozen_spec_file(
    tmp_path: Path,
    *,
    pin_manifest: bool = True,
    calibration_campaigns_per_design: int | None = None,
    certification_campaigns_per_design: int | None = None,
) -> Path:
    """Write the FROZEN fixture spec to a file (the CLI reads a path)."""
    path = tmp_path / "search_spec_fixture.yaml"
    path.write_text(
        frozen_fixture_spec_text(
            pin_manifest=pin_manifest,
            calibration_campaigns_per_design=calibration_campaigns_per_design,
            certification_campaigns_per_design=certification_campaigns_per_design,
        ),
        encoding="utf-8",
    )
    return path


def draft_spec() -> SearchSpec:
    """The recorded pre-flip DRAFT spec: no partition lock, no MERNE, no procedure, no pins.

    This is the C0b flip's input of record (the real spec before phase 2 froze it), parsed through
    the real loader. It is the specimen the C6 refusal paths use now that
    ``specs/search_spec.yaml`` itself is ``FROZEN_v1``.
    """
    return parse_search_spec(DRAFT_SPEC_SNAPSHOT.read_text(encoding="utf-8"))


def draft_spec_file(tmp_path: Path) -> Path:
    """Write the recorded DRAFT spec to a file (the CLI reads a path; those are the bytes)."""
    path = tmp_path / "search_spec_draft.yaml"
    path.write_text(DRAFT_SPEC_SNAPSHOT.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def fixture_spec_file_without(tmp_path: Path, *dotted_paths: str) -> Path:
    """The FROZEN fixture spec with the named leaves **deleted** (a missing-leaf refusal).

    The deletion is re-validated through the real loader, and the resulting document is otherwise
    the pinned fixture: the refusal the test asserts is the missing leaf's, never a bad shape.
    """
    tree: dict[str, Any] = deepcopy(dict(frozen_fixture_spec().tree))
    for dotted in dotted_paths:
        _remove_value(tree, dotted)
    text = yaml.safe_dump(tree, sort_keys=True, allow_unicode=True)
    parse_search_spec(text)
    path = tmp_path / "search_spec_missing_leaf.yaml"
    path.write_text(text, encoding="utf-8")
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
