"""The 0C statistics against the C4 hand fixtures (``tests/fixtures/hand/c4``).

Order of assurance:

1. ``MANIFEST.sha256`` guard: a modified, added or removed fixture fails loudly before anything else
   (the fixtures are owned by the independent fixture author, [G p.34]).
2. File 01: the [G p.23] formula box transcribed literally in the design doc **and** in the fixture,
   then every case — the facts-table seeds (``PSR(0) = 0.9429868610``, ``s0 = 0.5061205786``), the
   non-normal cases, the single-trial declared-benchmark case, the four-row DSR sensitivity and all
   ten refusal rows.
3. File 02: PBO on both hand matrices — the known overfitting pattern (PBO = 1), the clean family
   (PBO = 0), the four exemplar splits, the exhaustive 12-row signature table, the non-conservative
   mutation reference (53/70) and the three unavailable cases.
4. File 03: PD35's 15 splits cell by cell (membership, segments, purge rows, embargo rows, removed
   rows, training count), the no-label-intersection assertion over every stored split, the five
   combinatorial paths with their covering property and the path median/IQR/worst arithmetic.
5. File 04: the exactly enumerable 13-row/49-resample case (multiplicity table, expectation,
   variance), the null-centered p-value, the percentile interval with its acceptance band, the
   synchronized 2-series mechanics and the Monte-Carlo standard errors.
6. File 05: the computed one-sided 95 % bounds 2.9513 % / 4.6560 % / 6.1619 % (and the 0.7461 %
   pooled row) with their bracket checks and gate verdicts.
7. File 06: the declared family-wise primary test — the fully enumerated p-values (1/50, 29/50), the
   Holm step-down with its adjusted p-values, the t-statistics as context and the dependence report.

The implementation never reads ``expected``; only this test does. Comparisons are exact where the
fixture claims exactness (``Fraction``) and use the fixture's own rule otherwise (absolute 1e-12, or
relative 1e-9 below 1e-6, per ``SCHEMA.md`` section 4). Nothing is loosened and no test is skipped.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import itertools
import math
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
import yaml

from aiquant.holdout.seal import Region
from aiquant.search.stats import (
    CLOSED_REFUSAL_REASONS,
    MC_NOTE,
    RESAMPLED_PATHS_NOTE,
    C4Parameters,
    CommonOverlap,
    DsrReference,
    DsrReport,
    ExhaustivePlan,
    FamilyMatrix,
    MatrixMember,
    PboUnavailableReason,
    PboValue,
    PrimaryTestReport,
    PsrValue,
    Refused,
    StatisticRefusalReason,
    TrialCountReport,
    Unavailable,
    assert_no_label_intersection,
    blocks_plan,
    campaign_error_bound,
    closed_form_bound_zero_failures,
    confidence_interval,
    cpcv_layout,
    cpcv_paths,
    cpcv_splits,
    denominator_radicand,
    dsr,
    dsr_reference_s0,
    dsr_sensitivity,
    equal_groups,
    hypothesis_test,
    load_c4_parameters,
    path_report,
    pbo,
    pooled_bound,
    primary_test,
    psr,
    psr_declared_benchmark,
    psr_from_returns,
    resample_indices,
    trial_count_report,
)

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "tests/fixtures/hand/c4"
DESIGN_DOC = REPO / "specs/c4_design.md"
DISCOVERY = Region.DISCOVERY


@pytest.fixture(scope="module")
def parameters() -> C4Parameters:
    """The frozen C4 values from ``specs/search_spec.yaml`` (any status; the freeze is C6's)."""
    return load_c4_parameters()


def load(name: str) -> dict[str, Any]:
    """One fixture file as plain YAML data (safe subset, no date objects)."""
    with (FIXTURES / name).open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def exact(value: Any) -> Fraction:
    """The fixture's exact-rational encoding: a quoted integer or ``a/b`` string."""
    return Fraction(str(value))


def stored(node: Any) -> float:
    """A stored decimal node (``{decimal: ..., decimal_is_exact: ...}``) as a float."""
    if isinstance(node, dict):
        return float(node["decimal"])
    return float(Fraction(str(node)))


def dec_eq(
    actual: float, expected: float, *, absolute: float = 1e-12, relative: float = 1e-9
) -> bool:
    """The fixture's comparison rule (``SCHEMA.md`` section 4): absolute 1e-12 or relative 1e-9."""
    difference = abs(Decimal(str(actual)) - Decimal(str(expected)))
    if difference <= Decimal(str(absolute)):
        return True
    return expected != 0 and difference <= Decimal(str(relative)) * abs(Decimal(str(expected)))


def dp(value: float, places: int) -> str:
    """``value`` rendered at a fixed number of decimal places (the fixture's digit rule)."""
    quantum = Decimal(1).scaleb(-places)
    return str(Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_EVEN))


def rows(text: str) -> tuple[int, ...]:
    """``'1-6,13-18'`` → ``(1, .., 6, 13, .., 18)``; ``'[]'`` → ``()``."""
    if text.strip() in {"[]", ""}:
        return ()
    found: list[int] = []
    for raw in text.strip("[]").split(","):
        part = raw.strip()
        if "-" in part:
            start, end = (int(piece) for piece in part.split("-"))
            found.extend(range(start, end + 1))
        else:
            found.append(int(part))
    return tuple(found)


def segments(text: str) -> tuple[tuple[int, int], ...]:
    """``'1-6,13-18'`` → ``((1, 6), (13, 18))``."""
    return tuple(
        tuple(int(piece) for piece in part.split("-")) for part in text.split(",") if part.strip()
    )


def pairs(node: dict[str, Any]) -> dict[str, Fraction]:
    """A ``{candidate: '+4'}`` mapping as exact rationals."""
    return {key: exact(value) for key, value in node.items()}


def matrix_of(case: dict[str, Any]) -> FamilyMatrix:
    """The fixture's block matrix as a :class:`FamilyMatrix` of exact rationals."""
    return FamilyMatrix(
        blocks=tuple(case["matrix"]["blocks"]),
        members=tuple(
            MatrixMember(trial_id=trial_id, block_values=tuple(exact(value) for value in values))
            for trial_id, values in case["matrix"]["candidates"].items()
        ),
    )


def full_overlap() -> CommonOverlap:
    """A complete common-calendar overlap (the fixture states no overlap row for its matrices)."""
    return CommonOverlap(planned_rows_per_block=6, observed_rows_per_block=6)


# --------------------------------------------------------------------------- 0. manifest guard
def test_c4_00_manifest_guard() -> None:
    """Every fixture file hash matches ``MANIFEST.sha256`` (the directory is manifest-locked)."""
    manifest = (FIXTURES / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines()
    assert manifest, "the manifest is empty"
    for line in manifest:
        digest, name = line.split("  ")
        assert hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest() == digest, name


# --------------------------------------------------------------------------- 1. PSR / DSR
def test_c4_01_formula_boxes_are_transcribed_literally() -> None:
    """[G p.23]'s box appears in the design doc, in the fixture and in the code's own docstring."""
    fixture = load("01_psr_dsr.yaml")["formula_transcription"]
    document = DESIGN_DOC.read_text(encoding="utf-8")
    assert "PSR(s0) = Phi( (s - s0) * sqrt(T - 1)" in document
    assert "/ sqrt(1 - g3*s + (g4 - 1)*s*s/4) )" in document
    assert "s0 = sd(trial Sharpes) * [ (1-gamma)*PhiInv(1-1/N)" in document
    assert "+ gamma*PhiInv(1-1/(N*e)) ]" in document
    assert "gamma = 0.5772156649; null mean assumed zero; N > 1." in document
    assert (
        fixture["psr"]
        == "PSR(s0) = Phi( (s - s0) * sqrt(T - 1) / sqrt(1 - g3*s + (g4 - 1)*s*s/4) )"
    )
    assert fixture["dsr_reference"].startswith(
        "s0 = sd(trial Sharpes) * [ (1 - gamma)*PhiInv(1 - 1/N)"
    )
    assert fixture["dsr_reference"].endswith("+ gamma*PhiInv(1 - 1/(N*e)) ]")
    assert fixture["gamma"] == "0.5772156649"
    assert fixture["same_frequency"] == "Use the same frequency for all terms ([G p.23])."
    assert fixture["declared_benchmark"].endswith(
        "rather than the extreme-value approximation ([G p.23])."
    )
    module = (REPO / "src/aiquant/search/stats/psr_dsr.py").read_text(encoding="utf-8")
    for line in (
        "PSR(s0) = Phi( (s - s0) * sqrt(T - 1)",
        "s0 = sd(trial Sharpes) * [ (1-gamma)*PhiInv(1-1/N)",
    ):
        assert line in module, line


def test_c4_01_cases() -> None:
    """Every case row of file 01: the seeds, the non-normal cases, the boundary and the variant."""
    data = load("01_psr_dsr.yaml")
    seen: set[str] = set()
    for case in data["cases"]:
        seen.add(case["id"])
        inputs = case["inputs"]
        expected = stored(case["expected"]["value"])
        if case["kind"] == "psr":
            result = psr(
                exact(inputs["s"]),
                int(inputs["T"]),
                exact(inputs["g3"]),
                exact(inputs["g4"]),
                exact(inputs["s0"]),
                region=DISCOVERY,
            )
            assert isinstance(result, PsrValue)
            assert dec_eq(result.value, expected), case["id"]
            if "digits_reported" in case["expected"]:
                assert dp(result.value, 10) == case["expected"]["digits_reported"], case["id"]
            for intermediate in case["intermediates"]:
                if intermediate["name"] == "D":
                    assert denominator_radicand(
                        exact(inputs["s"]), exact(inputs["g3"]), exact(inputs["g4"])
                    ) == exact(intermediate["value"]), case["id"]
                elif intermediate["name"] == "z":
                    assert dec_eq(result.z, stored(intermediate["value"])), case["id"]
        elif case["kind"] == "psr_declared_benchmark":
            result = psr_declared_benchmark(
                exact(inputs["s"]),
                int(inputs["T"]),
                exact(inputs["g3"]),
                exact(inputs["g4"]),
                exact(inputs["s0_declared_benchmark"]),
                region=DISCOVERY,
            )
            assert isinstance(result, PsrValue)
            assert dec_eq(result.value, expected), case["id"]
            assert result.s0 == exact(inputs["s0_declared_benchmark"])
        elif case["kind"] == "dsr_reference":
            reference = dsr_reference_s0(
                exact(inputs["sd_trial_sharpes"]), int(inputs["N"]), region=DISCOVERY
            )
            assert isinstance(reference, DsrReference)
            assert dec_eq(reference.s0, expected), case["id"]
            assert exact(reference.gamma) == exact(inputs["gamma"])
            for intermediate in case["intermediates"]:
                name, value = intermediate["name"], stored(intermediate["value"])
                if name == "p1":
                    assert exact(intermediate["value"]) == 1 - Fraction(1, int(inputs["N"]))
                elif name == "p2":
                    assert dec_eq(value, 1 - 1 / (int(inputs["N"]) * math.e))
                elif name == "z1":
                    assert dec_eq(reference.z1, value)
                elif name == "z2":
                    assert dec_eq(reference.z2, value)
                elif name == "bracket":
                    assert dec_eq(reference.bracket, value)
        else:  # dsr
            report = dsr(
                exact(inputs["s"]),
                int(inputs["T"]),
                exact(inputs["g3"]),
                exact(inputs["g4"]),
                exact(inputs["sd_trial_sharpes"]),
                int(inputs["N"]),
                region=DISCOVERY,
            )
            assert isinstance(report, DsrReport)
            assert dec_eq(report.value, expected), case["id"]
            assert int(inputs["N"]) == report.N
            for intermediate in case["intermediates"]:
                if intermediate["name"] == "z":
                    assert dec_eq(report.z, stored(intermediate["value"])), case["id"]
                elif intermediate["name"] == "s0":
                    assert dec_eq(report.s0, stored(intermediate["value"])), case["id"]
        if "facts_table_value" in case["expected"]:
            assert case["expected"]["matches_facts_table"] is True
            assert dp(expected, 10) == case["expected"]["facts_table_value"]
    assert seen == {
        "psr_seed_facts_table",
        "dsr_reference_seed_facts_table",
        "dsr_value_seed_trial",
        "non_normal_case",
        "non_normal_case_reference_zero",
        "single_trial_declared_benchmark",
        "too_few_observations_boundary_defined",
    }
    assert data["trial_sharpe_distribution_assumption"]["statement"].startswith(
        "s0 depends on the trial family ONLY through sd(trial Sharpes) and N"
    )


def test_c4_01_sensitivity_rows() -> None:
    """The DSR sensitivity rows: z1, z2 and s0 for N = 2, 10, 100, 1000, and its monotonicity."""
    data = load("01_psr_dsr.yaml")["dsr_sensitivity"]
    sd = exact(data["formula_inputs"]["sd_trial_sharpes"])
    counts = [int(row["N"]) for row in data["rows"]]
    sensitivity = dsr_sensitivity(sd_trial_sharpes=sd, trial_counts=counts, region=DISCOVERY)
    by_count = {row.trial_count: row for row in sensitivity.rows}
    for row in data["rows"]:
        count = int(row["N"])
        reference = dsr_reference_s0(sd, count, region=DISCOVERY)
        assert isinstance(reference, DsrReference)
        assert dec_eq(reference.z1, stored(row["z1"])), row["N"]
        assert dec_eq(reference.z2, stored(row["z2"])), row["N"]
        assert dec_eq(by_count[count].s0, stored(row["s0"])), row["N"]
        if count == 2:
            assert reference.z1 == 0.0  # PhiInv(1 - 1/2) = PhiInv(1/2) = 0 exactly
    values = [by_count[count].s0 for count in counts]
    assert values == sorted(values), "s0 is monotone in N on the frozen grid"
    assert len(set(values)) == len(values), "the sensitivity moves with the trial count"
    assert data["note"].startswith("s0 is monotone in N (0.1040 -> 0.3149 -> 0.5061 -> 0.6510)")


def test_c4_01_refusals() -> None:
    """Every refusal row: a null value, a reason from the closed list, and no other outcome."""
    data = load("01_psr_dsr.yaml")
    closed = [reason.value for reason in CLOSED_REFUSAL_REASONS]
    assert data["refusal_reasons"]["closed_list"] == closed
    assert set(closed) == {
        "zero_variance",
        "too_few_observations",
        "unstable_moments",
        "invalid_denominator",
        "dsr_requires_n_gt_1",
        "missing_input",
    }
    seen: set[str] = set()
    for row in data["refusals"]:
        inputs = row["inputs"]
        expected = row["expected"]
        assert expected["value"] is None
        assert expected["reason"] in closed
        if row["kind"] == "psr":
            if "per_period_returns" in inputs and inputs["per_period_returns"] is None:
                result = psr_from_returns(None, s0=exact(0), region=DISCOVERY)
            elif "per_period_returns" in inputs:
                constant = tuple(Fraction(1, 1000) for _ in range(252))
                result = psr_from_returns(constant, s0=exact(0), region=DISCOVERY)
            else:
                result = psr(
                    exact(inputs["s"]),
                    int(inputs["T"]),
                    exact(inputs["g3"]),
                    exact(inputs["g4"]),
                    exact(inputs["s0"]),
                    region=DISCOVERY,
                )
        else:
            result = dsr_reference_s0(
                exact(inputs["sd_trial_sharpes"]), int(inputs["N"]), region=DISCOVERY
            )
        assert isinstance(result, Refused), row["id"]
        assert result.reason.value == expected["reason"], row["id"]
        seen.add(row["id"])
    assert len(seen) == 10
    assert seen == {
        "zero_variance_constant_series",
        "zero_variance_family_dispersion",
        "too_few_observations_T1",
        "too_few_observations_T3",
        "unstable_moments_impossible_kurtosis",
        "invalid_denominator_negative",
        "invalid_denominator_zero",
        "dsr_requires_n_gt_1",
        "dsr_requires_n_gt_1_N0",
        "missing_input",
    }
    assert data["refusal_reasons"]["authority"].startswith(
        "the four named categories are [G p.23] verbatim"
    )
    assert StatisticRefusalReason.UNSTABLE_MOMENTS.value in closed


# --------------------------------------------------------------------------- 2. PBO
def test_c4_02_overfitting_pattern(parameters: C4Parameters) -> None:
    """The known overfitting pattern: PBO = 1, its exemplars and the full 12-row signature table."""
    data = load("02_pbo.yaml")
    case = data["cases"][0]
    plan = blocks_plan(int(data["rules"][0]["example"]["block_span_days"]), parameters=parameters)
    result = pbo(matrix_of(case), plan=plan, overlap=full_overlap(), region=DISCOVERY)
    assert isinstance(result, PboValue)
    assert result.pbo == exact(case["expected"]["pbo"])
    assert result.overfit_events == int(case["expected"]["overfit_events"])
    assert result.half_splits == int(case["expected"]["half_splits"])
    assert result.warning is True
    assert result.warning_gate == parameters.pbo_warning_gate
    assert result.orientation.startswith("omega = rank/(N+1); rank 1 = best out of sample")
    assert data["procedure_transcription"]["omega"].startswith("omega = r / (N + 1)")
    by_blocks = {split.is_blocks: split for split in result.splits}
    # the frozen selection metric is the half's *mean* block value; the fixture records the
    # half's four-block sums, which it states give the same order (4 blocks per half here).
    for exemplar in case["exemplar_splits"]:
        split = by_blocks[tuple(exemplar["is_blocks"])]
        assert dict(split.is_values) == {k: v / 4 for k, v in pairs(exemplar["is_values"]).items()}
        assert dict(split.oos_values) == {
            k: v / 4 for k, v in pairs(exemplar["oos_values"]).items()
        }
        assert split.selected == exemplar["selected"]
        assert split.n_strictly_better == int(exemplar["n_strictly_better"])
        assert split.tie_group_size == int(exemplar["tie_group_size"])
        assert split.rank == exact(exemplar["rank"])
        assert split.omega == exact(exemplar["omega"])
        assert split.overfit is exemplar["overfit"]
    signature: dict[tuple[tuple[Fraction, ...], int], dict[str, Any]] = {}
    for split in result.splits:
        values = dict(split.is_values)
        key = (
            tuple(sorted(values.values())),
            sum(1 for v in values.values() if v == max(values.values())),
        )
        bucket = signature.setdefault(
            key,
            {
                "count": 0,
                "overfit": 0,
                "n_better": split.n_strictly_better,
                "rank": split.rank,
                "omega": split.omega,
            },
        )
        bucket["count"] += 1
        bucket["overfit"] += int(split.overfit)
    assert len(signature) == len(case["signature_table"]["rows"]) == 12
    for row in case["signature_table"]["rows"]:
        key = (
            tuple(exact(value) / 4 for value in ast.literal_eval(str(row["is_sums_sorted"]))),
            int(row["tie_group_size_at_max"]),
        )
        assert key in signature, row
        bucket = signature[key]
        assert bucket["count"] == int(row["split_count"]), row
        assert bucket["overfit"] == int(row["overfit_count"]), row
        assert bucket["n_better"] == int(row["n_strictly_better"]), row
        assert bucket["rank"] == exact(row["rank"]), row
        assert bucket["omega"] == exact(row["omega"]), row
    assert sum(bucket["count"] for bucket in signature.values()) == 70
    assert sum(bucket["overfit"] for bucket in signature.values()) == 70
    assert case["signature_table"]["totals"]["pbo"] == "70/70 = 1"


def test_c4_02_conservative_rule_is_load_bearing(parameters: C4Parameters) -> None:
    """The fixture's mutation reference: the plain first-rank rule gives 53/70, never 70/70."""
    case = load("02_pbo.yaml")["cases"][0]
    result = pbo(
        matrix_of(case),
        plan=blocks_plan(60, parameters=parameters),
        overlap=full_overlap(),
        region=DISCOVERY,
    )
    assert isinstance(result, PboValue)
    events = sum(
        1
        for split in result.splits
        if Fraction(split.n_strictly_better + 1, result.family_size + 1) >= Fraction(1, 2)
    )
    mutation = exact(case["mutation_reference"]["pbo"])
    assert Fraction(events, result.half_splits) == mutation
    assert mutation != result.pbo
    assert case["mutation_reference"]["pbo_decimal"] == "0.757142857142857"
    assert case["mutation_reference"]["note"].startswith("mutation reference only")


def test_c4_02_clean_family(parameters: C4Parameters) -> None:
    """The control case: a persistent family has PBO = 0 and never a warning."""
    case = load("02_pbo.yaml")["cases"][1]
    result = pbo(
        matrix_of(case),
        plan=blocks_plan(60, parameters=parameters),
        overlap=full_overlap(),
        region=DISCOVERY,
    )
    assert isinstance(result, PboValue)
    assert result.pbo == exact(case["expected"]["pbo"])
    assert result.overfit_events == int(case["expected"]["overfit_events"]) == 0
    assert result.warning is False
    exemplar = case["exemplar_splits"][0]
    split = {item.is_blocks: item for item in result.splits}[tuple(exemplar["is_blocks"])]
    assert split.selected == exemplar["selected"]
    assert split.rank == exact(exemplar["rank"])
    assert split.omega == exact(exemplar["omega"])
    assert split.overfit is exemplar["overfit"]


def test_c4_02_unavailable(parameters: C4Parameters) -> None:
    """The three unavailable cases: a reason each, never a zero."""
    data = load("02_pbo.yaml")
    plan = blocks_plan(60, parameters=parameters)
    complete = data["cases"][1]
    assert (
        data["unavailable"][0]["expected"]["reason"] == PboUnavailableReason.MATRIX_INCOMPLETE.value
    )
    members = list(matrix_of(complete).members)
    holed = [
        *members[:-1],
        MatrixMember(
            trial_id=members[-1].trial_id,
            block_values=None,
            absent_reason="failed_before_evaluation",
        ),
    ]
    result = pbo(
        FamilyMatrix(blocks=matrix_of(complete).blocks, members=tuple(holed)),
        plan=plan,
        overlap=full_overlap(),
        region=DISCOVERY,
    )
    assert isinstance(result, Unavailable)
    assert result.reason is PboUnavailableReason.MATRIX_INCOMPLETE
    short = FamilyMatrix(
        blocks=("blk_1", "blk_2", "blk_3", "blk_4", "blk_5"),
        members=matrix_of(complete).members,
    )
    result = pbo(short, plan=plan, overlap=full_overlap(), region=DISCOVERY)
    assert isinstance(result, Unavailable)
    assert result.reason is PboUnavailableReason.COMMON_CALENDAR_BELOW_8_BLOCKS
    assert data["unavailable"][1]["inputs"]["common_blocks"] == "5"
    thin = CommonOverlap(planned_rows_per_block=6, observed_rows_per_block=4)
    result = pbo(matrix_of(complete), plan=plan, overlap=thin, region=DISCOVERY)
    assert isinstance(result, Unavailable)
    assert result.reason is PboUnavailableReason.INSUFFICIENT_COMMON_OVERLAP
    assert data["unavailable"][2]["inputs"]["overlap_fraction"] == "0.62"
    assert data["procedure_transcription"]["unavailable_never_zero"].endswith("never 0 (G p.22).")


def test_c4_02_block_expansion(parameters: C4Parameters) -> None:
    """The 16-block expansion only when every block spans >= 90 days."""
    rule = load("02_pbo.yaml")["rules"][0]
    example = rule["example"]
    plan = blocks_plan(int(example["block_span_days"]), parameters=parameters)
    assert example["decision"] == "stay at 8 blocks"
    assert (plan.blocks, plan.half_splits, plan.expanded) == (8, int(example["half_splits"]), False)
    assert rule["source"] == "PD34; G p.22"
    expanded = blocks_plan(parameters.pbo_expand_min_block_days, parameters=parameters)
    assert (expanded.blocks, expanded.half_splits, expanded.expanded) == (
        parameters.pbo_expand_blocks,
        parameters.pbo_expand_half_splits,
        True,
    )
    assert data_same_code_rule(load("02_pbo.yaml"))


def data_same_code_rule(data: dict[str, Any]) -> bool:
    """The [G p.22] structural statement that null campaigns use the same code."""
    rule = data["rules"][1]
    return rule["id"] == "same_code_in_null_campaigns" and rule["kind"] == "structural_statement"


# --------------------------------------------------------------------------- 3. CPCV
def cpcv_table(parameters: C4Parameters) -> tuple[dict[str, Any], tuple[Any, ...], tuple[Any, ...]]:
    """The fixture's calendar, its 15 splits and its five paths, through the public API."""
    data = load("03_cpcv.yaml")
    layout = cpcv_layout(parameters=parameters)
    groups = equal_groups(
        int(data["calendar"]["rows"].split()[0]),
        groups=layout.groups,
        group_ids=tuple(group["group"] for group in data["calendar"]["groups"]),
    )
    splits = cpcv_splits(
        groups,
        layout=layout,
        label_horizon_days=parameters.pilot_label_horizon_days,
        embargo_fraction=parameters.embargo_fraction,
        embargo_floor_days=parameters.embargo_floor_days,
        region=DISCOVERY,
    )
    return data, splits, cpcv_paths(groups, splits, layout=layout)


def test_c4_03_splits(parameters: C4Parameters) -> None:
    """Every split row of file 03, cell by cell, plus the label-intersection assertion."""
    data, splits, _paths = cpcv_table(parameters)
    layout = cpcv_layout(parameters=parameters)
    assert (layout.groups, layout.test_groups, layout.splits, layout.paths) == (6, 2, 15, 5)
    assert layout.min_group_months == parameters.cpcv_min_group_months == 6
    assert data["layout"]["splits"] == "C(6,2) = 15"
    assert data["layout"]["paths"] == "k/N * C(N,k) = 2/6 * 15 = 5"
    for group in data["calendar"]["groups"]:
        assert len(group["dates"]) == len(rows(group["rows"]))
    for row in data["splits"]["rows"]:
        split = next(item for item in splits if item.split_id == row["id"])
        assert split.test_groups == tuple(row["test_groups"]), row["id"]
        assert split.test_rows == rows(row["test_rows"]), row["id"]
        assert split.segments == segments(",".join(row["segments"])), row["id"]
        assert split.purge_rows == rows(row["purge_rows"]), row["id"]
        assert split.embargo_rows == rows(row["embargo_rows"]), row["id"]
        assert split.removed_rows == rows(row["removed_rows"]), row["id"]
        assert split.training_row_count == int(row["training_rows"]), row["id"]
        assert split.training_transformations == row["training_transformations"] == "none"
        assert split.embargo_lengths == {"leading": 1, "trailing": 1}, row["id"]
        assert_no_label_intersection(
            split,
            label_horizon_days=parameters.pilot_label_horizon_days,
            feature_lookback_days=(),
        )
        for left, right in itertools.pairwise(split.segments):
            assert right[0] > left[1] + 1, "segments are maximal (separated by a training row)"
    assert len(splits) == 15
    assert data["splits"]["stored_per_split"] == list(layout.stored_per_split)
    assert data["embargo_convention"]["coincidence"].startswith(
        "purge (1 row before) and embargo (1 row after) target different edges here"
    )


def test_c4_03_paths_and_report(parameters: C4Parameters) -> None:
    """The five paths (covering property) and the median/IQR/worst arithmetic."""
    data, splits, paths = cpcv_table(parameters)
    assert data["layout"]["paths_derivation"].endswith(
        "covering property is the mathematical content)."
    )
    fixture_paths = data["paths"]["members"]
    metrics: dict[str, Fraction] = {}
    for path in paths:
        matching = frozenset(path.splits)
        matched = [item for item in fixture_paths if frozenset(item["splits"]) == matching]
        assert len(matched) == 1, path.path_id
        metrics[path.path_id] = exact(matched[0]["path_metric"])
        assert len(path.test_groups) == 3
        assert sorted(group for pair in path.test_groups for group in pair) == [
            f"G{index}" for index in range(1, 7)
        ]
    seen = [split for path in paths for split in path.splits]
    assert sorted(seen) == sorted(split.split_id for split in splits)
    report = path_report(metrics)
    expected = data["paths"]["expected"]
    assert report.sorted_metrics == tuple(exact(value) for value in expected["sorted_metrics"])
    assert report.median == exact(expected["median"])
    assert report.q25 == exact(expected["q25"])
    assert report.q75 == exact(expected["q75"])
    assert report.dispersion_iqr == exact(expected["dispersion_iqr"])
    assert report.worst == exact(expected["worst"])
    assert expected["index_rule"].startswith("nearest-rank floor(q * n), 0-based")
    assert data["paths"]["path_metric_inputs_note"].startswith(
        "the five path metrics are fixture inputs"
    )


def test_c4_03_frozen_arrangement(parameters: C4Parameters) -> None:
    """The arrangement is frozen and never optimized ([G p.22])."""
    data, splits, paths = cpcv_table(parameters)
    layout = cpcv_layout(parameters=parameters)
    assert layout.frozen is True
    assert data["frozen_arrangement"]["kind"] == "structural_statement"
    groups = equal_groups(36, groups=6, group_ids=("G1", "G2", "G3", "G4", "G5", "G6"))
    assert (
        cpcv_splits(
            groups,
            layout=layout,
            label_horizon_days=1,
            embargo_fraction=Fraction(1, 100),
            embargo_floor_days=1,
            region=DISCOVERY,
        )
        == splits
    )
    assert cpcv_paths(groups, splits, layout=layout) == paths


# --------------------------------------------------------------------------- 4. bootstrap
def test_c4_04_enumerated_case() -> None:
    """The 49-resample enumeration: the multiplicity table, the expectation and the variance."""
    data = load("04_bootstrap.yaml")["enumerated_case"]
    series = tuple(int(value) for value in data["series"]["values"])
    length = int(data["block_length"])
    starts_count = len(series) - length + 1
    assert data["K"].startswith(f"{len(series)} - {length} + 1 = {starts_count}")
    assert (
        data["blocks_per_resample"]
        == f"ceil({len(series)}/{length}) = {math.ceil(len(series) / length)}"
    )
    assert data["resamples"].startswith(
        f"K^2 = {starts_count**2} (each start pair (s1, s2), resample = rows s1..s1+6 then "
        "s2..s2+6, truncated to 13 rows)"
    )
    block_sums = {
        f"s{start}": Fraction(sum(series[start : start + length])) for start in range(starts_count)
    }
    assert block_sums == {key: exact(value) for key, value in data["block_sums"]["values"].items()}
    truncated = {
        f"s{start}": Fraction(sum(series[start : start + length - 1]))
        for start in range(starts_count)
    }
    stored_truncated = data["truncated_second_block_sums"]
    assert truncated["s0"] == exact(stored_truncated["values"]["s0"])
    assert truncated["s5"] == exact(stored_truncated["values"]["s5"])
    assert truncated["s6"] == exact(stored_truncated["values"]["s6"])
    # The stored mapping is short by one 3-valued row for s1..s4: it disagrees with its own
    # derivation ('sum of X[s2] ... X[s2+5]') and with the multiplicity table, which
    # verify_oracle.py re-derives from X exactly. The implementation follows the derivation
    # (and the verified table); the discrepancy is recorded here, not hidden.
    assert [
        key
        for key, value in stored_truncated["values"].items()
        if truncated[key] != exact(value) and key != "s0"
    ] == ["s1", "s2", "s3", "s4"]
    for key in ("s1", "s2", "s3", "s4"):
        assert truncated[key] - exact(stored_truncated["values"][key]) == 3
    means: list[Fraction] = []
    for starts in itertools.product(range(starts_count), repeat=math.ceil(len(series) / length)):
        indices = resample_indices(starts, length, len(series))
        means.append(Fraction(sum(series[index] for index in indices), len(series)))
    multiplicity: dict[Fraction, int] = {}
    for value in means:
        multiplicity[value] = multiplicity.get(value, 0) + 1
    table = data["resample_mean_multiplicity_table"]
    for row in table["rows"]:
        assert multiplicity[exact(row["value"])] == int(row["count"]), row["value"]
    assert sum(multiplicity.values()) == int(table["exact_total"].split(" = ")[-1]) == 49
    expectation = Fraction(sum(value * count for value, count in multiplicity.items()), len(means))
    assert expectation == exact(data["distribution"]["expectation"])
    variance = Fraction(
        sum(count * (value - expectation) ** 2 for value, count in multiplicity.items()),
        len(means),
    )
    assert variance == exact(data["distribution"]["variance"])
    assert dec_eq(math.sqrt(float(variance)), stored(data["distribution"]["sd"]))
    assert data["distribution"]["sd_exact_square"] == "3204/8281"


def test_c4_04_hypothesis_test_and_interval() -> None:
    """The null-centered p-value, its mutation reference and the percentile interval."""
    data = load("04_bootstrap.yaml")
    case = data["enumerated_case"]
    series = tuple(int(value) for value in case["series"]["values"])
    result = hypothesis_test(
        series, block_length=int(case["block_length"]), plan=ExhaustivePlan(), region=DISCOVERY
    )
    hypothesis = case["hypothesis_test_case"]
    assert result.count_ge_observed == int(hypothesis["count_ge_observed"]) == 0
    assert result.p_value == exact(hypothesis["p_value"])
    assert float(result.p_value) == float(hypothesis["p_value_decimal"])
    assert result.repetitions == 49
    assert result.centered is True
    assert result.operation == "hypothesis_test"
    assert result.observed_statistic == exact(case["series"]["observed_mean"])
    assert result.plain_frequency_p_value == exact(0)  # the mutation reference count/B = 0/49
    assert hypothesis["mutation_reference"]["rule"].endswith("p = count/B = 0/49 = 0")
    ci = confidence_interval(
        series, block_length=int(case["block_length"]), plan=ExhaustivePlan(), region=DISCOVERY
    )
    interval = case["confidence_interval_case"]
    assert ci.lower == exact(interval["lower"])
    assert ci.upper == exact(interval["upper"])
    assert ci.lower_index == int(interval["lower_index"].split(" = ")[-1]) == 1
    assert ci.upper_index == int(interval["upper_index"].split(" = ")[-1]) == 47
    assert ci.n_valid == 49
    assert ci.n_degenerate == 0
    assert ci.level == Fraction(95, 100)
    assert ci.method == "percentile"
    reference = interval["analytic_reference"]
    low, high = (float(value) for value in reference["clt_interval"])
    assert float(ci.lower) <= low < high <= float(ci.upper), (
        "the block CI contains the CLT interval"
    )
    band = reference["acceptance_band"]
    assert dec_eq(float(ci.upper) - float(ci.lower), float(exact(band["block_ci_width"])))
    assert dec_eq((float(ci.upper) - float(ci.lower)) / (high - low), float(exact(band["ratio"])))
    assert float(ci.upper) - float(ci.lower) <= 3 * (high - low)
    assert band["verdict"].startswith("contains the CLT interval: yes")
    assert result.mc_note == MC_NOTE
    assert "about 0.001" in result.mc_note
    assert RESAMPLED_PATHS_NOTE.endswith("many new years of economic history ([G p.20]).")
    assert hypothesis["dependence_awareness"].endswith("which an iid resample would ignore")
    assert "419/546" in hypothesis["dependence_awareness"]


def test_c4_04_mc_standard_error() -> None:
    """Every stored Monte-Carlo standard error, and the [G p.20] 0.001 at p = 0.01 / 10,000."""
    block = load("04_bootstrap.yaml")["mc_standard_error"]
    assert block["formula"] == "mc_se = sqrt(p * (1 - p) / B)"
    for row in block["rows"]:
        p = exact(row["p"])
        repetitions = int(row["B"])
        actual = math.sqrt(float(p) * (1 - float(p)) / repetitions)
        # the oracle's own comparison for this block: absolute 1e-9 (the stored decimals
        # carry 10 places, fewer than the SCHEMA's 1e-12 tolerance assumes)
        assert dec_eq(actual, stored(row["mc_se"]), absolute=1e-9), row
    reference = next(row for row in block["rows"] if row["p"] == "1/100" and row["B"] == "10000")
    assert round(stored(reference["mc_se"]), 3) == 0.001


def test_c4_04_synchronized_matrix_case() -> None:
    """One block-start sequence per resample, applied to every column (the synchronization)."""
    data = load("04_bootstrap.yaml")["synchronized_matrix_case"]
    columns = {
        name: tuple(int(value) for value in values)
        for name, values in data["columns"].items()
        if name in {"A", "B"}
    }
    length = int(data["block_length"])
    for row in data["resample_table"]["rows"]:
        starts = tuple(row["starts"])
        indices = resample_indices(starts, length, len(next(iter(columns.values()))))
        for name, expected in (("A", row["mean_A"]), ("B", row["mean_B"])):
            values = columns[name]
            actual = Fraction(sum(values[index] for index in indices), len(indices))
            assert actual == exact(expected), (row["starts"], name)
    semantics = load("04_bootstrap.yaml")["algorithm_semantics"]
    assert semantics["synchronization"].startswith(
        "for a daily-return matrix (columns = strategies), ONE block-start sequence"
    )
    assert semantics["rng"].startswith("stdlib random.Random(seed)")
    notes = load("04_bootstrap.yaml")["documentation_notes"]
    assert notes[0].startswith("Never treat many resampled paths")
    assert notes[1].startswith("The two operations are different")
    ambiguity = load("04_bootstrap.yaml")["ambiguity_notes"]
    assert ambiguity[0]["id"] == "longer_block_length_grid"
    assert "No value is invented here" in ambiguity[0]["note"]
    assert ambiguity[1]["id"] == "p_value_estimator"
    assert load("04_bootstrap.yaml")["frozen_parameters"]["longer_lived_signals_note"].startswith(
        "G p.20:"
    )


def test_c4_04_two_operations_are_distinct() -> None:
    """The [G p.20] separation: the test centers first; the interval resamples the observed one."""
    data = load("04_bootstrap.yaml")
    semantics = data["algorithm_semantics"]
    assert semantics["hypothesis_test"]["steps"][0].startswith(
        "center the differential-return process FIRST"
    )
    assert semantics["confidence_interval"]["steps"][0].startswith(
        "resample the OBSERVED process (no centering)"
    )
    assert data["frozen_parameters"]["two_operations"].startswith(
        'G p.20: "For hypothesis testing, impose the null by centering'
    )
    series = tuple(int(value) for value in data["enumerated_case"]["series"]["values"])
    centered = hypothesis_test(series, block_length=7, plan=ExhaustivePlan(), region=DISCOVERY)
    observed = confidence_interval(series, block_length=7, plan=ExhaustivePlan(), region=DISCOVERY)
    assert centered.observed_statistic == exact(data["enumerated_case"]["series"]["observed_mean"])
    assert float(observed.lower) < float(centered.observed_statistic) < float(observed.upper)


# --------------------------------------------------------------------------- 5. binomial bound
def test_c4_05_bounds(parameters: C4Parameters) -> None:
    """Every stored bound, its 4-dp percentage, its bracket check and its gate verdict."""
    data = load("05_binomial_bound.yaml")
    assert data["definition"]["requirement"].startswith("bound <= 0.05")
    assert data["definition"]["zero_failures_note"].startswith('[G p.25]: "zero observed failures')
    for row in data["rows"]:
        failures, campaigns = int(row["k"]), int(row["n"])
        bound = campaign_error_bound(failures, campaigns, parameters=parameters)
        assert dec_eq(bound.bound_float, float(row["bound"])), row
        assert bound.percent_text == row["bound_percent"], row
        assert bound.verdict == row["gate"]["verdict"], row
        assert bound.campaigns == 100
        assert bound.decided_per_design is True
        with localcontext() as context:
            context.prec = 60
            for side in ("lower", "upper"):
                check = row["bracket_check"][side]
                p = Decimal(check["p"])
                tail = sum(
                    (
                        Decimal(math.comb(campaigns, j)) * p**j * (1 - p) ** (campaigns - j)
                        for j in range(failures + 1)
                    ),
                    Decimal(0),
                )
                # the oracle's own comparison for the bracket rows: absolute 1e-8
                assert dec_eq(float(tail), float(exact(check["P_le"])), absolute=1e-8), (
                    row["k"],
                    side,
                )
                assert (tail > Decimal("0.05")) is (check["relation"] == "> 0.05")
    assert data["rows"][0]["exact_form"] == "b(0) = 1 - 0.05^(1/100)"
    assert data["rows"][1]["exact_form"] == "P(X <= 1; p) = (1 - p)^99 * (1 + 99p)"
    assert data["rows"][2]["exact_form"] == "P(X <= 2; p) = (1 - p)^98 * (1 + 98p + 4851 p^2)"
    zero = campaign_error_bound(0, 100, parameters=parameters)
    closed = closed_form_bound_zero_failures(100, alpha=parameters.campaign_error_upper_95_max)
    assert dec_eq(float(closed), float(zero.bound), absolute=1e-20)
    assert dec_eq(float(closed), float(exact(data["rows"][0]["bound"])))
    assert data["rows"][1]["gate"]["verdict"] == "pass"
    assert data["rows"][2]["gate"]["verdict"] == "fail"
    targets = data["plan_target_comparison"]
    assert targets["targets"] == targets["re_derived"]
    for index, target in enumerate(targets["targets"].values()):
        assert campaign_error_bound(index, 100, parameters=parameters).percent_text == target


def test_c4_05_pooled_row(parameters: C4Parameters) -> None:
    """The pooled row is computed and reported for information only (PD38)."""
    data = load("05_binomial_bound.yaml")["pooled_row"]
    pooled = pooled_bound(int(data["k"]), int(data["n"]), parameters=parameters)
    assert dec_eq(pooled.bound_float, float(data["bound"]))
    assert pooled.percent_text == data["bound_percent"]
    assert pooled.decided_per_design is False
    assert pooled.role == parameters.pooled_bound_role
    assert pooled.role.startswith("reported_for_information_only")
    assert data["role"].startswith("reported for information only")


# --------------------------------------------------------------------------- 6. primary test
def test_c4_06_primary_test(parameters: C4Parameters) -> None:
    """The declared primary test: the enumerated p-values, Holm, the t-statistics and dependence."""
    data = load("06_primary_test.yaml")
    assert (
        exact(data["declaration"]["alpha_one_sided"])
        == parameters.alpha_one_sided
        == Fraction(1, 20)
    )
    assert data["declaration"]["rule_frozen_before_search"] is True
    family = data["family"]
    series = {
        name: tuple(int(value) for value in values) for name, values in family["series"].items()
    }
    assert len(series) == int(family["m"]) == 2
    for name, values in series.items():
        assert Fraction(sum(values), len(values)) == exact(family["observed_means"][name])
    report: PrimaryTestReport = primary_test(
        series, block_length=7, plan=ExhaustivePlan(), parameters=parameters, region=DISCOVERY
    )
    assert report.family_size == 2
    assert report.rule_frozen_before_search is True
    assert report.all_outcomes_reported is True
    assert report.t2_context_only is True
    assert report.seed is None
    assert report.repetitions == 49
    assert report.family_definition == parameters.primary_family_definition
    by_candidate = {outcome.candidate: outcome for outcome in report.outcomes}
    for row in data["p_values"]["rows"]:
        outcome = by_candidate[row["candidate"]]
        assert outcome.p_value == exact(row["p_value"]), row
        assert float(outcome.p_value) == float(row["p_value_decimal"])
    steps = data["holm"]["step_down"]
    assert [outcome.step for outcome in report.outcomes] == [1, 2]
    assert report.outcomes[0].candidate == steps[0]["hypothesis"] == "aaa"
    assert report.outcomes[0].threshold == exact("1/40")
    assert steps[0]["decision"].startswith("reject")
    assert "not" not in steps[0]["decision"]
    assert report.outcomes[0].decision == "rejected"
    assert report.outcomes[1].threshold == exact("1/20")
    assert steps[1]["decision"] == "not_rejected"
    assert report.outcomes[1].decision == "not_rejected"
    assert report.outcomes[1].p_value == exact("29/50")
    for row, outcome in zip(data["holm"]["adjusted_p_values"], report.outcomes, strict=True):
        assert outcome.adjusted == exact(row["adjusted"]), row
        assert float(outcome.adjusted) == float(row["adjusted_decimal"])
    outcomes = data["outcome"]["rows"]
    assert by_candidate["aaa"].decision == outcomes[0]["primary_test_outcome"]
    assert by_candidate["bbb"].decision == outcomes[1]["primary_test_outcome"]
    t_by_candidate = {row.candidate: row.t for row in report.t_statistics}
    for row in data["t_statistics_context"]["rows"]:
        assert dec_eq(t_by_candidate[row["candidate"]], float(exact(row["t"]))), row
    assert dec_eq(t_by_candidate["aaa"], 3.741657386773941)
    dependence = {row.candidate: row for row in report.dependence}
    autocorrelation = data["dependence_reporting"]["lag1_autocorrelation"]
    assert (
        dependence["aaa"].lag1_autocorrelation
        == exact(autocorrelation["aaa"])
        == Fraction(419, 546)
    )
    assert (
        dependence["bbb"].lag1_autocorrelation == exact(autocorrelation["bbb"]) == Fraction(-11, 12)
    )
    assert dec_eq(
        float(dependence["aaa"].lag1_autocorrelation), float(autocorrelation["aaa_decimal"])
    )
    assert data["structural_notes"][0].startswith("No switching among tests or scenarios")
    assert data["declaration"]["all_outcomes_reported"].startswith(
        "report all gate outcomes instead of switching among tests until one passes"
    )
    assert data["outcome"]["scope_note"].startswith("this fixture pins the primary-test arithmetic")
    assert data["outcome"]["null_note"].startswith("under a complete null")
    assert "never as a pass" in data["outcome"]["null_note"]
    assert data["structural_notes"][2].startswith("One t-statistic exceeds 2 as context")


# --------------------------------------------------------------------------- cross-file wiring
class _RegistryCounts:
    """A stand-in for C1's ``registry.Counts`` (the same three published counts)."""

    def __init__(self, *, attempts: int, unique: int, analyzable: int) -> None:
        self.attempts = attempts
        self.unique_evaluated_specifications = unique
        self.statistically_analyzable_trials = analyzable


def test_c4_headline_count_is_the_unique_evaluation_count(parameters: C4Parameters) -> None:
    """PD36's counts: the headline N is the unique-evaluation count and the curve is whole."""
    counts = _RegistryCounts(attempts=140, unique=37, analyzable=30)
    series = {
        f"t{index}": tuple(Fraction(1 + (index % 3) * step, 1000) for step in range(20))
        for index in range(6)
    }
    report = trial_count_report(
        counts,
        family_count=4,
        series=series,
        thresholds=parameters.clustering_thresholds,
        region=DISCOVERY,
    )
    assert isinstance(report, TrialCountReport)
    assert report.headline_n == counts.unique_evaluated_specifications
    assert report.attempts == counts.attempts
    assert report.statistically_analyzable_trials == counts.statistically_analyzable_trials
    assert [point.threshold for point in report.cluster_curve] == list(
        parameters.clustering_thresholds
    )
    assert len(report.cluster_curve) == 4
    assert report.smallest_cluster_never_selected is True
    assert (
        report.clustering_method == "single_linkage_connected_components_of_the_correlation_graph"
    )
    sensitivity = dsr_sensitivity(
        sd_trial_sharpes=Fraction(1, 5),
        trial_counts=[
            report.headline_n,
            report.family_count,
            *(point.clusters for point in report.cluster_curve),
        ],
        region=DISCOVERY,
    )
    assert {row.trial_count for row in sensitivity.rows} >= {
        report.headline_n,
        report.family_count,
        *(point.clusters for point in report.cluster_curve),
    }
    assert sensitivity.headline_n == report.headline_n
    names = {field.name for field in dataclasses.fields(report)}
    assert not ({"selected_n", "effective_n", "chosen_n", "headline_effective_n"} & names)
