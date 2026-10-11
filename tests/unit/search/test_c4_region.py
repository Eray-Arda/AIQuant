"""C4 §PD51: **no family-statistic code path reads a post-discovery artefact** (the named test).

Four layers, all in this module:

1. **Static.** Every module of ``src/aiquant/search/stats/`` is parsed: no file read (``open``,
   ``Path.read_*``, ``read_text``/``read_bytes``), no import of a region-reachability helper
   (``SealedReader``, ``require_in_region``, ``RegionCalendar``, ``AccessContext``, the receipt
   machinery) and no import of a store driver (``sqlite3``, ``duckdb``, ``polars``, ``pyarrow``).
   ``stats/spec.py`` is the one file allowed to read anything — the frozen search spec — and it is
   pinned by name, together with the only import it may use for that.
2. **Classification.** The public functions of the sub-package split into exactly two sets: the
   **region-gated** entry points (they consume a data series, a matrix or a calendar) and the
   **pure aggregators** (they consume an already-gated result). A new public function fails this
   test until it is classified.
3. **Interface.** Every region-gated entry point carries a **required keyword-only** ``region``
   parameter, so no call compiles without naming a region.
4. **Behaviour.** Each of them refuses ``validation``, ``holdout`` and ``prospective`` with the C1
   seal's ``SealedAccessError`` (``REGION_OUT_OF_SCOPE``) before any arithmetic.
"""

from __future__ import annotations

import ast
import inspect
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import pytest

import aiquant.search.stats as stats
from aiquant.holdout.seal import Region, SealedAccessError
from aiquant.registry.codes import RefusalCode

REPO = Path(__file__).resolve().parents[3]
STATS = REPO / "src/aiquant/search/stats"
DISCOVERY = Region.DISCOVERY
OTHER_REGIONS = (Region.VALIDATION, Region.HOLDOUT, Region.PROSPECTIVE)

#: The only file of the sub-package allowed to read an artefact, and which artefact it reads.
READING_MODULE = "spec.py"
FORBIDDEN_IMPORTS = (
    "SealedReader",
    "require_in_region",
    "RegionCalendar",
    "AccessContext",
    "sealed_root_is_outside_repo",
    "build_receipt_manifest",
    "ReceiptStore",
    "sqlite3",
    "duckdb",
    "polars",
    "pyarrow",
)
FORBIDDEN_CALLS = ("open", "read_text", "read_bytes", "readlines", "glob", "rglob", "iterdir")

#: The entry points that consume data (a series, a matrix, a calendar, counts) and therefore
#: name the region they compute on. ``count_sensitivity`` re-states the region of the report it is
#: handed; ``dsr_sensitivity`` names the region of the grid it builds.
REGION_GATED = (
    "confidence_interval",
    "count_sensitivity",
    "cpcv_splits",
    "dsr",
    "dsr_reference_s0",
    "dsr_sensitivity",
    "hypothesis_test",
    "pbo",
    "primary_test",
    "psr",
    "psr_declared_benchmark",
    "psr_from_returns",
    "synchronized_hypothesis_test",
    "trial_count_report",
)

#: The functions that consume an already-gated result (or plain numbers) and read nothing at all.
PURE_AGGREGATORS = (
    "assert_no_label_intersection",
    "block_length_for_holding_horizon",
    "blocks_plan",
    "calendar_groups",
    "campaign_error_bound",
    "closed_form_bound_zero_failures",
    "cpcv_layout",
    "cpcv_paths",
    "daily_net_excess",
    "default_block_spec",
    "equal_groups",
    "feature_lookback_days",
    "holm_correction",
    "label_intersection_violations",
    "load_c4_parameters",
    "mean_statistic",
    "members_without_vectors",
    "path_report",
    "pooled_bound",
    "resample_indices",
    "zero_variance_columns",
)

#: Not statistics at all: the normal-CDF pair, the exact-quantile helper and the region gate itself.
PRIMITIVES = (
    "Phi",
    "PhiInv",
    "denominator_radicand",
    "percentile_index",
    "quantile",
    "require_discovery_region",
)


def module_paths() -> list[Path]:
    """Every Python module of the sub-package."""
    return sorted(STATS.glob("*.py"))


def public_functions() -> dict[str, Callable[..., object]]:
    """Every public function of the sub-package, by name."""
    return {
        name: getattr(stats, name)
        for name in stats.__all__
        if inspect.isfunction(getattr(stats, name))
    }


def test_no_family_statistic_code_path_reads_a_post_discovery_artefact() -> None:
    """The static half: no store, no path read, no seal reachability inside the statistics."""
    assert module_paths(), "the sub-package has no modules?"
    for path in module_paths():
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.update(alias.name for alias in node.names)
                if node.module:
                    names.add(node.module)
        for forbidden in FORBIDDEN_IMPORTS:
            assert not any(
                name == forbidden or name.endswith(f".{forbidden}") or forbidden in name.split(".")
                for name in names
            ), f"{path.name} imports {forbidden}"
        calls = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        calls |= {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        if path.name != READING_MODULE:
            for forbidden in FORBIDDEN_CALLS:
                assert forbidden not in calls, f"{path.name} calls {forbidden}"
        # no string literal (a docstring is prose, not a path) addresses the gitignored data
        # zone or a sealed artefact
        docstrings = {
            id(statement.value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            for statement in node.body[:1]
            if isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        }
        literals = {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        }
        for literal in literals:
            assert not literal.startswith("data/"), f"{path.name}: {literal!r}"
            assert "sealed" not in literal.lower(), f"{path.name}: {literal!r}"


def test_the_only_reading_module_is_the_spec_reader() -> None:
    """``spec.py`` is the single reader, and it reads exactly the frozen search spec."""
    readers = [
        path.name
        for path in module_paths()
        if "load_search_spec" in path.read_text(encoding="utf-8")
        or "DEFAULT_SPEC_PATH" in path.read_text(encoding="utf-8")
    ]
    assert readers == [READING_MODULE], readers
    text = (STATS / READING_MODULE).read_text(encoding="utf-8")
    assert "from aiquant.search.spec import DEFAULT_SPEC_PATH, SearchSpec, load_search_spec" in text


def test_the_public_functions_split_into_gated_and_pure() -> None:
    """The classification is complete: a new public function must declare which side it is on."""
    names = set(public_functions())
    assert names == set(REGION_GATED) | set(PURE_AGGREGATORS) | set(PRIMITIVES), sorted(names)
    assert not set(REGION_GATED) & set(PURE_AGGREGATORS)


def test_every_region_gated_entry_point_requires_a_named_region() -> None:
    """The interface half: ``region`` is required, keyword-only and never defaulted."""
    functions = public_functions()
    for name in REGION_GATED:
        parameters = inspect.signature(functions[name]).parameters
        assert "region" in parameters, name
        region = parameters["region"]
        assert region.kind is inspect.Parameter.KEYWORD_ONLY, name
        assert region.default is inspect.Parameter.empty, name
    for name in PURE_AGGREGATORS:
        assert "region" not in inspect.signature(functions[name]).parameters, name


def _calls(region: Region) -> dict[str, Callable[[], object]]:
    """One callable per region-gated entry point, in the pinned order."""
    parameters = stats.load_c4_parameters()
    series = (Fraction(3),) * 7 + (Fraction(0),) * 6
    family = {"aaa": series, "bbb": tuple(Fraction(value) for value in [1, -1] * 6 + [0])}
    groups = stats.equal_groups(36, groups=6, group_ids=("G1", "G2", "G3", "G4", "G5", "G6"))
    layout = stats.cpcv_layout(parameters=parameters)
    plan = stats.blocks_plan(60, parameters=parameters)
    matrix = stats.FamilyMatrix(
        blocks=tuple(f"blk_{index}" for index in range(1, 9)),
        members=tuple(
            stats.MatrixMember(trial_id=name, block_values=(Fraction(1),) * 8)
            for name in ("aaa", "bbb")
        ),
    )
    splits = stats.cpcv_splits(
        groups,
        layout=layout,
        label_horizon_days=1,
        embargo_fraction=Fraction(1, 100),
        embargo_floor_days=1,
        region=DISCOVERY,
    )
    report = stats.trial_count_report(
        _Counts(), family_count=2, series=family, thresholds=(Fraction(9, 10),), region=DISCOVERY
    )
    return {
        "confidence_interval": lambda: stats.confidence_interval(
            series, block_length=7, plan=stats.ExhaustivePlan(), region=region
        ),
        "count_sensitivity": lambda: stats.count_sensitivity(
            report, sd_trial_sharpes=Fraction(1, 5), region=region
        ),
        "cpcv_splits": lambda: stats.cpcv_splits(
            groups,
            layout=layout,
            label_horizon_days=1,
            embargo_fraction=Fraction(1, 100),
            embargo_floor_days=1,
            region=region,
        ),
        "dsr": lambda: stats.dsr(
            Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(1, 5), 100, region=region
        ),
        "dsr_reference_s0": lambda: stats.dsr_reference_s0(Fraction(1, 5), 100, region=region),
        "dsr_sensitivity": lambda: stats.dsr_sensitivity(
            sd_trial_sharpes=Fraction(1, 5), trial_counts=[10, 100], region=region
        ),
        "hypothesis_test": lambda: stats.hypothesis_test(
            series, block_length=7, plan=stats.ExhaustivePlan(), region=region
        ),
        "pbo": lambda: stats.pbo(
            matrix,
            plan=plan,
            overlap=stats.CommonOverlap(planned_rows_per_block=6, observed_rows_per_block=6),
            region=region,
        ),
        "primary_test": lambda: stats.primary_test(
            family,
            block_length=7,
            plan=stats.ExhaustivePlan(),
            parameters=parameters,
            region=region,
        ),
        "psr": lambda: stats.psr(
            Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(0), region=region
        ),
        "psr_declared_benchmark": lambda: stats.psr_declared_benchmark(
            Fraction(1, 10), 252, Fraction(0), Fraction(3), Fraction(1, 20), region=region
        ),
        "psr_from_returns": lambda: stats.psr_from_returns(series, s0=Fraction(0), region=region),
        "synchronized_hypothesis_test": lambda: stats.synchronized_hypothesis_test(
            family, block_length=7, plan=stats.ExhaustivePlan(), region=region
        ),
        "trial_count_report": lambda: stats.trial_count_report(
            _Counts(), family_count=2, series=family, thresholds=(Fraction(9, 10),), region=region
        ),
    } | {"_splits": lambda: splits, "_layout": lambda: layout}


def test_every_region_gated_entry_point_refuses_a_post_discovery_region() -> None:
    """The behavioural half: each entry point fails closed before any arithmetic happens."""
    discovery = _calls(DISCOVERY)
    assert set(map(str, discovery)) - {"_splits", "_layout"} == set(REGION_GATED)
    for region in OTHER_REGIONS:
        calls = _calls(region)
        for name in REGION_GATED:
            with pytest.raises(SealedAccessError) as caught:
                calls[name]()
            assert caught.value.code is RefusalCode.REGION_OUT_OF_SCOPE, (region, name)
    # and the same calls with discovery compute (they are not refusing for another reason)
    assert discovery["psr"]() is not None
    assert discovery["hypothesis_test"]() is not None


def test_the_discovery_region_is_the_only_one_that_computes() -> None:
    """The same call with ``discovery`` computes; a forged value refuses rather than defaulting."""
    assert stats.require_discovery_region(DISCOVERY, what="a probe") is DISCOVERY
    with pytest.raises(SealedAccessError):
        stats.require_discovery_region(Region.VALIDATION, what="a probe")
    with pytest.raises(SealedAccessError):
        stats.require_discovery_region("validation", what="a probe")  # type: ignore[arg-type]
    with pytest.raises(SealedAccessError):
        stats.require_discovery_region(None, what="a probe")  # type: ignore[arg-type]
    assert stats.FAMILY_STATISTIC_ROLE == "evaluator"


class _Counts:
    """A stand-in for C1's ``registry.Counts``."""

    attempts = 4
    unique_evaluated_specifications = 3
    statistically_analyzable_trials = 2
