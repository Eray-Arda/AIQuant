"""The 0C DSL against the C2 hand fixtures (``tests/fixtures/hand/c2``).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything
   else (the fixtures are owned by the independent fixture author, [G p.34]).
2. File 01: the panel re-derivation (``ret_1d`` from ``close``) and all 19 reference expressions
   plus the worked strategy block, compared cell by cell -- values, [G p.7] reason codes, exact
   rationals and the exact surd cells (``exact_square``, ``sign`` and the stored decimal string).
3. File 02: the [G p.27] example verbatim, its canonical form, the pinned hash, the commutative
   demonstration, the round trip, two compilations byte-identical and the validation report.
4. File 03: every rejection row with its exact code, the boundary counterparts and the coverage map.
5. File 04: prefix equality, later-listed-asset invariance, injected extremes after the decision and
   the learned-scaler fold obligation.
6. File 05: the six-type set and all 21 ordered pairs (pass case type, refusal case code).
7. File 06: every field's availability rule and history window, the panel availability table and
   both availability refusals.

The implementation never reads ``expected``; only this test does. Comparisons are exact
(``Fraction``, exact roots, booleans, ``Missing`` with its reason); nothing is loosened and no test
is skipped.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.search.dsl import (
    FIELDS,
    FROZEN_OPERATORS,
    MISSING_MARKERS,
    NODE_TYPES,
    REASON_CODES,
    Availability,
    ExactRoot,
    FoldBinding,
    Missing,
    MissingMarker,
    MissingReason,
    Panel,
    Refusal,
    RefusalCode,
    RefusalStage,
    canonical_expression,
    classify_availability,
    compile_source,
    derive_returns,
    evaluate_all,
    field_spec,
    load_limits,
    newest_input_instant,
    parse_expression,
    refuse_non_strict,
    resolve_alias,
    try_compile_source,
    validate_field_table,
)

REPO = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO / "tests" / "fixtures" / "hand" / "c2"
SPEC_PATH = REPO / "specs" / "search_spec.yaml"
ASSETS = ("A", "B", "C")
#: The closed refusal-code list of fixture SCHEMA section 5 (18 codes).
CLOSED_CODES = frozenset(str(code) for code in RefusalCode)
#: The files the manifest must cover (every fixture file except the manifest itself).
MANIFEST_FILES = (
    "01_reference_library.yaml",
    "02_example_dsl.yaml",
    "03_rejections.yaml",
    "04_future_dependence.yaml",
    "05_typing.yaml",
    "06_availability.yaml",
    "SCHEMA.md",
    "verify_oracle.py",
)


# --------------------------------------------------------------------------- helpers
def load_fixture(name: str) -> dict[str, Any]:
    """Load one fixture file (UTF-8 YAML, safe subset; no loader builds dates)."""
    with (FIXTURE_DIR / name).open(encoding="utf-8") as handle:
        document = yaml.safe_load(handle)
    assert isinstance(document, dict)
    return document


@pytest.fixture(scope="module")
def limits() -> Any:
    """The DSL limits read from ``specs/search_spec.yaml`` (the only file read)."""
    return load_limits(SPEC_PATH)


def _cell(value: Any, *, boolean: bool = False) -> Fraction | Missing | bool:
    if value is None:
        raise AssertionError("use the declared columns, not nulls")
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value) if boolean else Fraction(value)
    if isinstance(value, str):
        return bool(int(value)) if boolean else Fraction(value)
    raise AssertionError(f"unsupported fixture input {value!r}")


def reference_panel(document: dict[str, Any] | None = None, *, extended: bool = False) -> Panel:
    """Build the 01 panel (optionally extended with 04 case B's later-listed asset D)."""
    if document is None:
        document = load_fixture("01_reference_library.yaml")
    fields = document["panel"]["fields"]
    columns: list[tuple[str, tuple[tuple[Any, ...], ...]]] = []
    for field_id in ("close", "quote_volume", "funding_rate", "eligible"):
        rows = tuple(
            tuple(_cell(cell, boolean=field_id == "eligible") for cell in row)
            for row in fields[field_id]["values"]
        )
        columns.append((field_id, rows))
    assets = ASSETS
    if extended:
        added = load_fixture("04_future_dependence.yaml")["case_B_later_listed_asset_invariance"][
            "added_asset"
        ]
        first_valid = int(added["first_valid_decision_index"])
        closes = {str(key): Fraction(str(value)) for key, value in added["closes"].items()}
        extended_rows = []
        for index in range(5):
            row = list(columns[0][1][index])
            if index >= first_valid:
                row.append(closes[f"t{index}"])
            else:
                row.append(Missing(MissingReason.PRE_LISTING))
            extended_rows.append(tuple(row))
        columns[0] = ("close", tuple(extended_rows))
        eligibility_rows = []
        for index in range(5):
            row = list(columns[3][1][index])
            row.append(index >= first_valid)
            eligibility_rows.append(tuple(row))
        columns[3] = ("eligible", tuple(eligibility_rows))
        assets = (*ASSETS, "D")
    decisions = tuple(str(day) for day in document["panel"]["decision_days"])
    return Panel(decisions=decisions, assets=assets, columns=tuple(columns))


def matches(expected: Any, got: Any) -> bool:
    """Exact comparison of one expected cell against the engine's value."""
    if expected is None:
        return isinstance(got, Missing)
    if isinstance(expected, bool):
        return got is expected
    if isinstance(expected, str):
        return isinstance(got, Fraction) and str(got) == expected
    if isinstance(expected, dict):
        if not isinstance(got, ExactRoot):
            return False
        if str(got.radicand) != expected["exact_square"]:
            return False
        if "sign" in expected and got.negative != (expected["sign"] == "negative"):
            return False
        if "decimal" in expected and got.decimal_string() != expected["decimal"]:
            return False
        return expected.get("decimal_is_exact") is False
    raise AssertionError(f"unhandled expectation {expected!r}")


def compare_array(
    expected_values: Sequence[Sequence[Any]],
    expected_reasons: Sequence[Sequence[Any]] | None,
    got: Sequence[Sequence[Any]],
    label: str,
    derivations: Sequence[Sequence[Any]] | None = None,
) -> None:
    """Compare a whole array cell by cell, including the reason codes and derivations."""
    for row_index, expected_row in enumerate(expected_values):
        for column_index, expected in enumerate(expected_row):
            tag = f"{label} t{row_index} asset{column_index}"
            cell = got[row_index][column_index]
            assert matches(expected, cell), f"{tag}: expected {expected!r}, got {cell!r}"
            if expected_reasons is not None:
                reason = expected_reasons[row_index][column_index]
                if reason is None:
                    assert not isinstance(cell, Missing), f"{tag}: unexpected {cell!r}"
                else:
                    assert isinstance(cell, Missing), f"{tag}: expected missing, got {cell!r}"
                    assert str(cell.reason) == reason, f"{tag}: {cell.reason} != {reason}"
            if derivations is not None:
                assert derivations[row_index][column_index], f"{tag}: no derivation"


def semantic_projection(program: Any) -> tuple[Any, ...]:
    """The canonical-form-invariant projection of a compiled program.

    Everything a caller can act on: the canonical text and hash, the block declarations, the
    canonical rendering of each expression, the typed nodes, the dependency graph, the lookback,
    the parameter table and the validation report (with the resolved fields sorted, since the
    report's list order is presentation). Source spellings and the source-specific identifier notes
    are excluded by construction.
    """
    report = program.validation_report
    return (
        program.canonical_text,
        program.canonical_hash,
        program.is_strategy_block,
        program.block,
        tuple(canonical_expression(expr) for _, expr in program.expressions),
        program.nodes,
        program.dependency_graph,
        program.max_lookback_days,
        program.parameter_count,
        program.parameters,
        program.folds,
        program.limits,
        report.depth,
        report.maximum_lookback,
        report.parameter_count,
        report.windows_used,
        tuple(sorted(report.fields_resolved, key=lambda field: field.field)),
        report.cross_sectional_resolution,
        report.verdict,
    )


def refusal_of(text: str, limits: Any) -> Refusal:
    """Compile and require a refusal, returning its envelope."""
    outcome = try_compile_source(text, limits=limits)
    assert isinstance(outcome, Refusal), f"{text!r} was accepted, expected a refusal"
    return outcome


# --------------------------------------------------------------------------- 0. manifest
def test_c2_manifest_matches_every_fixture_file() -> None:
    """``MANIFEST.sha256`` covers every fixture file and every digest matches (D46)."""
    manifest = (FIXTURE_DIR / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines()
    declared = {line.split()[1]: line.split()[0] for line in manifest if line.strip()}
    assert sorted(declared) == sorted(MANIFEST_FILES)
    for name, digest in declared.items():
        actual = hashlib.sha256((FIXTURE_DIR / name).read_bytes()).hexdigest()
        assert actual == digest, f"{name} digest mismatch"


# --------------------------------------------------------------------------- 1. library
def test_c2_01_panel_declared_returns_are_re_derived_from_close() -> None:
    """The panel's declared ``ret_1d`` column equals the column derived from ``close`` (R1/R3)."""
    document = load_fixture("01_reference_library.yaml")
    panel = reference_panel(document)
    declared = document["panel"]["fields"]["ret_1d"]["values"]
    reasons = document["panel"]["fields"]["ret_1d"]["expected_reason_codes"]
    compare_array(declared, reasons, derive_returns(panel.close_rows()), "01 ret_1d")


def test_c2_01_reference_library_re_derives_every_array(limits: Any) -> None:
    """Every stored array of the 19 reference expressions is re-derived exactly."""
    document = load_fixture("01_reference_library.yaml")
    panel = reference_panel(document)
    seen: set[str] = set()
    for block in document["expressions"]:
        seen.add(block["id"])
        program = compile_source(block["source"], limits=limits)
        root = program.node(program.dependency_graph.roots[0])
        assert root is not None
        assert str(root.node_type) == block["output_type"], block["id"]
        got = evaluate_all(parse_expression(block["source"]), panel)
        compare_array(
            block["expected_values"],
            block["expected_reason_codes"],
            got,
            f"01 {block['id']} {block['source']}",
            block["derivations"],
        )
    assert len(seen) == 19


def test_c2_01_strategy_block_worked(limits: Any) -> None:
    """The worked strategy block: every key, the score and mask arrays, the Kleene derivation."""
    document = load_fixture("01_reference_library.yaml")["strategy_block_worked"]
    panel = reference_panel()
    keys = document["keys"]
    assert sorted(keys) == sorted(
        ["strategy", "score", "mask", "portfolio", "gross_limit", "decision", "execution"]
    )
    for key in ("score", "mask"):
        block = keys[key]
        program = compile_source(f"{key}: {block['source']}", limits=limits)
        root = program.node(program.dependency_graph.roots[0])
        assert root is not None
        assert str(root.node_type) == block["output_type"]
        got = evaluate_all(parse_expression(block["source"]), panel)
        compare_array(block["expected_values"], None, got, f"01 block.{key}", block["derivations"])


# --------------------------------------------------------------------------- 2. example
def test_c2_02_example_dsl_verbatim_and_canonical(limits: Any) -> None:
    """The [G p.27] example: verbatim transcription, canonical form, pinned hash, round trip."""
    document = load_fixture("02_example_dsl.yaml")
    verbatim = document["verbatim_transcription"]
    text = verbatim["text"]
    assert "\n".join(verbatim["lines"]) == text
    assert verbatim["character_count"] == len(text)
    assert verbatim["line_count"] == len(verbatim["lines"])
    assert "\t" not in text
    assert "  " not in text
    assert text == text.strip()

    canonical = document["canonical_form"]
    program = compile_source(text, limits=limits)
    assert program.canonical_text == canonical["text"]
    assert program.canonical_hash == canonical["canonical_hash"]
    assert program.canonical_hash == (
        "sha256:" + hashlib.sha256(canonical["text"].encode("utf-8")).hexdigest()
    )
    assert canonical["two_compilations_byte_identical"] is True
    assert program.canonical_text.encode("utf-8") == compile_source(
        text, limits=limits
    ).canonical_text.encode("utf-8")

    round_trip = compile_source(canonical["text"], limits=limits)
    assert round_trip.canonical_text == canonical["text"]
    assert round_trip.canonical_hash == canonical["canonical_hash"]
    # The pinned property is "the same text and the same hash" (the canonical form is a fixed
    # point of the canonicaliser). The source spelling lives on in two source-specific places: the
    # alias note (``momentum`` resolved to ``delta``) and each node's source text, so the round trip
    # is asserted on the canonical-form-invariant projection.
    assert semantic_projection(round_trip) == semantic_projection(program)

    demonstration = document["commutative_normalisation_demonstration"]
    shown = compile_source(demonstration["source"], limits=limits)
    assert shown.canonical_text.splitlines() == [demonstration["canonical"]]


def test_c2_02_example_dsl_validation_report(limits: Any) -> None:
    """Depth 3, maximum lookback 30 completed days, one tunable parameter, both windows on grid."""
    document = load_fixture("02_example_dsl.yaml")
    expected = document["validation_report"]
    program = compile_source(document["verbatim_transcription"]["text"], limits=limits)
    report = program.validation_report

    assert report.depth.value == expected["depth"]["value"] == 3
    assert report.depth.limit == expected["depth"]["limit"] == limits.expression_depth_max == 4
    assert report.depth.verdict == expected["depth"]["verdict"]
    assert report.maximum_lookback.value_days == expected["maximum_lookback"]["value_days"] == 30
    assert report.maximum_lookback.verdict == expected["maximum_lookback"]["verdict"]
    assert (
        report.maximum_lookback.execution_delay_hours
        == (expected["maximum_lookback"]["execution_delay_reported_separately"]["value_hours"])
        == 1
    )
    assert (
        "lookback" in expected["maximum_lookback"]["execution_delay_reported_separately"]["source"]
    )
    assert report.parameter_count.value == expected["parameter_count"]["value"] == 1
    assert report.parameter_count.limit == expected["parameter_count"]["limit"] == 2
    assert [name for name, _ in report.parameter_count.declared] == [
        item["name"] for item in expected["parameter_count"]["declared"]
    ]
    declared_cap = dict(report.parameter_count.declared)["cap"]
    assert str(declared_cap) == expected["parameter_count"]["declared"][0]["type"] == "rate"
    assert report.verdict == expected["verdict"] == "ACCEPTED"
    assert program.max_lookback_days == 30
    assert program.parameter_count == 1

    arguments = [use.argument for use in report.windows_used]
    assert arguments == [use["argument"] for use in expected["windows_used"]]
    assert all(use.on_pd43_grid for use in report.windows_used)
    # The fixture's own oracle compares the resolved fields as a set (``names = {f["field"] ...}``);
    # the report's list order is this implementation's presentation.
    assert (
        {field.field for field in report.fields_resolved}
        == {field["field"] for field in expected["fields_resolved"]}
        == {"close", "past_funding_sum", "eligible"}
    )
    for resolved in report.fields_resolved:
        assert resolved.available_at
        assert resolved.exact_time_window
        assert resolved.source_table
    assert (
        report.cross_sectional_resolution.resolved_universe
        == (expected["cross_sectional_resolution"]["resolved_universe"])
        == "eligible"
    )
    assert "universe=eligible" in program.canonical_text
    notes = {note.source_identifier for note in report.identifier_notes}
    assert {"momentum", "past_funding_sum", "cap"} <= notes
    assert (
        str(declared_cap)
        in json.loads(json.dumps(report.as_dict()))["parameter_count"]["declared"][0]["type"]
    )


# --------------------------------------------------------------------------- 3. rejections
def test_c2_03_rejections_every_row_refused_with_its_code(limits: Any) -> None:
    """All 13 rows, each refused with exactly one code from the closed list and its envelope."""
    document = load_fixture("03_rejections.yaml")
    rows = document["classes"]
    codes: list[str] = []
    for row in rows:
        refusal = refusal_of(row["src"], limits)
        codes.append(str(refusal.code))
        assert str(refusal.code) == row["code"], row["id"]
        assert str(refusal.code) in CLOSED_CODES
        assert refinement_class(row["code"]) == refusal.refusal_class
        assert refusal.detail
        assert refusal.node
        assert str(refusal.refused_at) in {"parse", "type_check", "limit_check"}
    assert document["row_count"] == len(rows) == 13
    assert document["class_count"] == len(set(codes)) == 12
    assert sorted(set(codes)) == document["class_codes"]
    assert len({row["cls"] for row in rows}) >= 11


def refinement_class(code: str) -> str:
    """The fixture's class string for a code (SCHEMA section 5)."""
    from aiquant.search.dsl import RefusalCode as Code
    from aiquant.search.dsl.errors import refusal_class as klass

    return klass(Code(code))


def test_c2_03_rejection_boundaries_and_counterparts(limits: Any) -> None:
    """The accepted boundaries straddle each limit; the accepted counterparts compile."""
    document = load_fixture("03_rejections.yaml")
    rows = {row["id"]: row for row in document["classes"]}

    depth_five = rows["R07"]
    assert refusal_of(depth_five["src"], limits).code is RefusalCode.EXPRESSION_DEPTH_EXCEEDED
    boundary = compile_source(depth_five["accepted_counterpart"]["source"], limits=limits)
    assert boundary.validation_report.depth.value == 4

    grid = rows["R08"]
    assert refusal_of(grid["src"], limits).code is RefusalCode.WINDOW_NOT_ON_GRID
    for case in grid["boundary_cases"]:
        outcome = try_compile_source(
            f"score: trailing_mean(close, days={case['days']})", limits=limits
        )
        assert (not isinstance(outcome, Refusal)) is case["on_grid"]

    parameters = rows["R09"]
    assert refusal_of(parameters["src"], limits).code is RefusalCode.TOO_MANY_TUNABLE_PARAMETERS
    assert (
        compile_source(parameters["accepted_counterpart"]["source"], limits=limits).parameter_count
        == 2
    )

    arithmetic = rows["R01"]
    assert (
        refusal_of(arithmetic["src"], limits).code is RefusalCode.INVALID_ARITHMETIC_UNIT_MISMATCH
    )
    counterpart = compile_source(arithmetic["accepted_counterpart"]["source"], limits=limits)
    root = counterpart.node(counterpart.dependency_graph.roots[0])
    assert root is not None
    assert str(root.node_type) == arithmetic["accepted_counterpart"]["result_type"]

    unit = rows["R12"]
    assert refusal_of(unit["src"], limits).code is RefusalCode.WINDOW_UNIT_NOT_EXPLICIT
    assert compile_source(unit["accepted_counterpart"]["source"], limits=limits) is not None
    assert refusal_of(rows["R10"]["src"], limits).code is (
        RefusalCode.MISSING_CROSS_SECTIONAL_UNIVERSE
    )
    assert refusal_of(rows["R11"]["src"], limits).code is (
        RefusalCode.CROSS_SECTIONAL_UNIVERSE_NOT_ELIGIBLE
    )


def test_c2_03_bare_fragment_refuses_while_the_block_compiles(limits: Any) -> None:
    """R11: ``rank(...)`` without a universe refuses bare and resolves inside a block."""
    fragment = "rank(delta(close, days=30))"
    assert refusal_of(fragment, limits).code is RefusalCode.MISSING_CROSS_SECTIONAL_UNIVERSE
    block = compile_source(
        "strategy: c2_bare_fragment_v1\n"
        "score: rank(delta(close, days=30))\n"
        "portfolio: top_bottom_quintile\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs",
        limits=limits,
    )
    assert "rank(delta(close, days=30d), universe=eligible)" in block.canonical_text
    assert block.validation_report.cross_sectional_resolution.resolved_universe == "eligible"


def test_c2_03_coverage_map_names_every_guide_sentence(limits: Any) -> None:
    """The coverage map's five entries map onto rows that refuse with the codes they claim."""
    document = load_fixture("03_rejections.yaml")
    coverage = document["coverage_check"]
    assert len(coverage) == 5
    by_id = {row["id"]: row for row in document["classes"]}
    assert (
        refusal_of(by_id["R01"]["src"], limits).code is RefusalCode.INVALID_ARITHMETIC_UNIT_MISMATCH
    )
    for identifier, code in (
        ("R02", RefusalCode.NEGATIVE_SHIFT),
        ("R03", RefusalCode.CENTERED_ROLLING_WINDOW),
        ("R04", RefusalCode.UNRESTRICTED_CODE_EXECUTION),
        ("R05a", RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS),
        ("R05b", RefusalCode.FILESYSTEM_OR_NETWORK_ACCESS),
        ("R06", RefusalCode.FUTURE_DEPENDENT_JOIN),
    ):
        assert refusal_of(by_id[identifier]["src"], limits).code is code


# --------------------------------------------------------------------------- 4. dependence
def test_c2_04_prefix_equals_full(limits: Any) -> None:
    """Case A: every row at or before the cut is identical on the prefix and the full panel."""
    document = load_fixture("04_future_dependence.yaml")["case_A_prefix_equality"]
    panel = reference_panel()
    cut = int(document["prefix_cut_decision_index"])
    expression = parse_expression(document["expression"])
    assert compile_source(document["expression"], limits=limits) is not None
    full = evaluate_all(expression, panel)
    prefix_panel = Panel(
        decisions=panel.decisions[: cut + 1],
        assets=panel.assets,
        columns=tuple((name, rows[: cut + 1]) for name, rows in panel.columns),
    )
    prefix = evaluate_all(expression, prefix_panel)
    for index in range(cut + 1):
        for asset in range(len(panel.assets)):
            assert prefix[index][asset] == full[index][asset], f"t{index} asset{asset}"
    assert list(document["rows_compared"]) == list(range(cut + 1))
    assert all(document["rows_equal"])
    compare_array(document["full_panel_values"], None, full, "04 A full")
    compare_array(
        document["prefix_panel_values"][: cut + 1], None, prefix[: cut + 1], "04 A prefix"
    )
    assert len(prefix) == cut + 1
    assert len(document["prefix_panel_values"]) - cut - 1 == len(document["rows_beyond_the_cut"])


def test_c2_04_later_listed_asset_invariance(limits: Any) -> None:
    """Case B: ranks at t0/t1 are identical with and without a later-listed asset D."""
    document = load_fixture("04_future_dependence.yaml")["case_B_later_listed_asset_invariance"]
    assert compile_source(document["expression"], limits=limits) is not None
    base_panel = reference_panel()
    extended = reference_panel(extended=True)
    base = evaluate_all(parse_expression(document["expression"]), base_panel)
    four = evaluate_all(parse_expression(document["expression"]), extended)
    compare_array(document["base_ranks_three_assets"], None, base, "04 B base")
    compare_array(document["extended_ranks_four_assets"], None, four, "04 B extended")
    for index in document["rows_compared"]:
        for asset in range(len(base_panel.assets)):
            assert four[index][asset] == base[index][asset], f"adding D changed t{index}"
    assert document["rows_equal"] == [True, True]
    eligible_rows = extended.field_values("eligible")
    in_universe = [index for index, row in enumerate(eligible_rows) if bool(row[len(ASSETS)])]
    assert in_universe == list(document["rows_where_D_is_in_the_universe"])
    first_valid = int(document["added_asset"]["first_valid_decision_index"])
    for index in range(first_valid):
        cell = extended.field_values("close")[index][len(ASSETS)]
        assert isinstance(cell, Missing)
        assert str(cell.reason) == document["added_asset"]["reason_code_before_it"]


def test_c2_04_extreme_injection_changes_no_earlier_row(limits: Any) -> None:
    """Case C: an extreme close injected at t4 leaves every earlier row untouched."""
    document = load_fixture("04_future_dependence.yaml")[
        "case_C_injected_extreme_after_the_decision"
    ]
    cut = int(document["cut_decision_index"])
    panel = reference_panel()
    assert panel.field_values("close")[4][2] == Fraction(66)
    injected_rows = [list(row) for row in panel.field_values("close")]
    injected_rows[4][2] = Fraction(1000000)
    injected = Panel(
        decisions=panel.decisions,
        assets=panel.assets,
        columns=tuple(
            ("close", tuple(tuple(row) for row in injected_rows))
            if name == "close"
            else (name, rows)
            for name, rows in panel.columns
        ),
    )
    for entry in document["expressions"]:
        assert compile_source(entry["source"], limits=limits) is not None
        expression = parse_expression(entry["source"])
        base = evaluate_all(expression, panel)
        variant = evaluate_all(expression, injected)
        for index in range(cut + 1):
            for asset in range(len(panel.assets)):
                assert variant[index][asset] == base[index][asset], f"t{index} asset{asset}"
        assert variant[4] != base[4]
        assert all(entry["rows_equal"])
        compare_array(entry["variant_values"][: cut + 1], None, variant[: cut + 1], "04 C prefix")
        compare_array(entry["variant_values"], None, variant, "04 C variant")


def test_c2_04_fold_obligation_is_carried(limits: Any) -> None:
    """Case D: the compiled object carries the per-fold scaler obligation; empty in 0C."""
    program = compile_source("strategy: c2_fold_v1\nscore: delta(close, days=30)\n", limits=limits)
    assert program.folds == ()
    binding = FoldBinding(
        fold_id="train-0",
        training_start_utc="2024-01-01T00:00:00.000Z",
        training_end_utc="2024-06-30T00:00:00.000Z",
        fitted_parameters=(("mean", "1"),),
    )
    assert binding.training_start_utc < binding.training_end_utc
    assert not any(
        name in FROZEN_OPERATORS
        for name in ("scaler", "zscore_fit", "standardize", "standardise", "fit")
    )
    document = load_fixture("04_future_dependence.yaml")["case_D_learned_scaler_fold"]
    assert document["status"].startswith("NOT fixtured")


# --------------------------------------------------------------------------- 5. typing
def test_c2_05_typing_pairs(limits: Any) -> None:
    """All 21 ordered pairs: the refusal code and the pass case's result type."""
    document = load_fixture("05_typing.yaml")
    assert set(document["type_set"]) == {str(node_type) for node_type in NODE_TYPES}
    rows = document["pair_matrix"]["rows"]
    assert len(rows) == document["pair_matrix"]["row_count"] == 21
    pairs: set[tuple[str, str]] = set()
    codes: set[str] = set()
    for row in rows:
        pairs.add(tuple(sorted((row["left_type"], row["right_type"]))))
        refuse = row["refuse_case"]
        refusal = refusal_of(refuse["expression"], limits)
        assert str(refusal.code) == refuse["error_code"], row["pair_id"]
        codes.add(str(refusal.code))
        if row["pass_case"] is not None:
            pass_case = row["pass_case"]
            program = compile_source(pass_case["expression"], limits=limits)
            root = program.node(program.dependency_graph.roots[0])
            assert root is not None
            assert str(root.node_type) == pass_case["result_type"], row["pair_id"]
            assert pass_case["derivation"]
    assert len(pairs) == 21
    counts = document["counts"]
    assert counts["rows"] == 21
    assert counts["rows_with_a_refusal_case"] == 21
    assert counts["rows_with_a_pass_case"] == sum(1 for row in rows if row["pass_case"] is not None)
    assert counts["mixed_pairs"] == 15
    assert counts["same_type_pairs"] == 6
    assert counts["distinct_refusal_codes"] == len(codes) == len(document["error_codes"])
    assert set(document["error_codes"]) == codes


def test_c2_05_typing_rules_are_the_closed_set() -> None:
    """T1: the six-type closed set of [G p.27] and the typed refusal codes it produces."""
    assert {str(node_type) for node_type in NODE_TYPES} == {
        "price",
        "return",
        "volume",
        "rate",
        "boolean_mask",
        "dimensionless_score",
    }
    typed_codes = {str(code) for code in RefusalCode if str(code).startswith("TYPE_")}
    assert typed_codes == {
        "TYPE_INCOMPATIBLE_ADDITIVE",
        "TYPE_INCOMPATIBLE_COMPARISON",
        "TYPE_SQUARED_UNIT_NOT_IN_SET",
        "TYPE_REQUIRES_BOOLEAN_MASK",
    }


# --------------------------------------------------------------------------- 6. availability
def _instant(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=dt.UTC)


def test_c2_06_field_rows_availability_and_history() -> None:
    """Every field row: type, availability rule, history window and the newest input instant."""
    document = load_fixture("06_availability.yaml")
    decision = _instant(document["decision_instant"])
    settlements = [_instant("2024-01-07T16:00:00.000Z"), decision]
    names = [row["field"] for row in document["fields"]]
    assert names == ["ret_1d", "volatility", "quote_volume", "past_funding_sum", "eligible"]
    at_instant = 0
    for row in document["fields"]:
        spec = field_spec(row["field"])
        assert spec is not None
        assert spec.source_table == row["source_table"]
        assert spec.available_at
        assert row["required_history_window"]
        observed = newest_input_instant(spec, decision, settlement_times_utc=settlements)
        assert observed == _instant(row["newest_input_instant"]), row["field"]
        availability = classify_availability(observed, decision)
        assert (availability is not Availability.AFTER) is row["available_at_or_before_decision"]
        if availability is Availability.AT_INSTANT:
            at_instant += 1
    assert at_instant == 1
    eligible = field_spec("eligible")
    assert eligible is not None
    assert newest_input_instant(eligible, decision) == decision
    validate_field_table(FIELDS)


def test_c2_06_panel_availability_table() -> None:
    """At a 00:00 UTC decision the newest available derived daily bar is the previous UTC day."""
    document = load_fixture("06_availability.yaml")["panel_availability_table"]
    for row in document["rows"]:
        decision = _instant(row["decision_instant"])
        bar_day = dt.date.fromisoformat(row["newest_available_bar_day"])
        assert bar_day == decision.date() - dt.timedelta(days=1)
        assert _instant(row["newest_bar_close_time"]) < decision
        assert row["strictly_before"] is True
        spec = field_spec("close")
        assert spec is not None
        assert newest_input_instant(spec, decision) == _instant(row["newest_bar_close_time"])


def test_c2_06_both_availability_refusals() -> None:
    """FA01 (after the instant) and FA02 (exactly at it) refuse with their exact codes."""
    document = load_fixture("06_availability.yaml")
    decision = _instant(document["decision_instant"])
    codes: set[str] = set()
    for row in document["refusals"]:
        observed = _instant(row["observable_at"])
        refusal = refuse_non_strict(observed, decision, node=row["field"])
        assert refusal is not None
        assert str(refusal.code) == row["error_code"]
        assert str(refusal.code) in CLOSED_CODES
        assert str(refusal.refused_at) == "type_check"
        assert row["strictly_before_decision"] is False
        assert row["available_at_or_before_decision"] is False
        assert row["derivation"]
        codes.add(str(refusal.code))
    assert codes == {"AVAILABILITY_AFTER_DECISION", "AVAILABILITY_NOT_STRICTLY_BEFORE_DECISION"}
    boundary = next(row for row in document["refusals"] if row["id"] == "FA02")
    assert _instant(boundary["observable_at"]) == decision
    assert boundary["boundary_contrast"]
    earlier = _instant("2024-01-07T16:00:00.000Z")
    assert refuse_non_strict(earlier, decision, node="funding_rate") is None


def test_c2_06_field_rules_reach_the_validation_report(limits: Any) -> None:
    """A compiled block reports every field's availability rule and exact time window."""
    program = compile_source(
        "strategy: c2_availability_v1\n"
        "score: ret_1d\n"
        "mask: eligible AND past_funding_sum(days=7) < cap\n",
        limits=limits,
    )
    resolved = {field.field: field for field in program.validation_report.fields_resolved}
    assert set(resolved) == {"ret_1d", "eligible", "past_funding_sum"}
    assert "close_time" in resolved["ret_1d"].available_at
    assert "settlement" in resolved["past_funding_sum"].available_at
    assert "7" in resolved["past_funding_sum"].exact_time_window
    assert "decision instant" in resolved["eligible"].available_at


def test_c2_reason_codes_and_markers_are_the_closed_vocabulary() -> None:
    """Missing carries a [G p.7] reason code or one of the two named markers (never a zero)."""
    assert REASON_CODES == (
        "pre_listing",
        "no_trade",
        "outage",
        "late_publication",
        "schema_error",
        "terminated",
        "unknown",
    )
    assert MISSING_MARKERS == ("not_in_eligible_universe", "division_by_zero")
    assert str(Missing(MissingReason.PRE_LISTING).reason) == "pre_listing"
    assert str(Missing(MissingMarker.DIVISION_BY_ZERO).reason) == "division_by_zero"


def test_c2_aliases_are_exactly_the_ratified_two(limits: Any) -> None:
    """R12/R13: the alias table is complete; both entries expand exactly and no third exists."""
    assert resolve_alias("momentum") == "delta"
    assert resolve_alias("delta") == "delta"
    assert resolve_alias("past_funding_sum") == "past_funding_sum"
    aliased = compile_source(
        "strategy: c2_alias_v1\nscore: momentum(close, days=30)\n", limits=limits
    )
    assert "delta(close, days=30d)" in aliased.canonical_text
    assert "momentum" not in aliased.canonical_text
    assert {note.source_identifier for note in aliased.validation_report.identifier_notes} == {
        "momentum"
    }
    field_with_window = compile_source(
        "strategy: c2_alias_v1\nmask: eligible AND past_funding_sum(days=7) < cap\n",
        limits=limits,
    )
    node = field_with_window.node("past_funding_sum(days=7d)")
    assert node is not None
    assert node.field_id == "past_funding_sum"
    assert node.operator is None
    assert node.window_days == 7


def test_c2_refusal_stages_are_the_fixture_vocabulary() -> None:
    """The envelope's ``refused_at`` values are exactly the fixture's three stages."""
    assert {str(stage) for stage in RefusalStage} == {"parse", "type_check", "limit_check"}
