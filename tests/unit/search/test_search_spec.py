"""search_spec v1 (DRAFT_v1): format rules, the [G p.35] values verbatim, freeze discipline.

C0 acceptance (docs/plan_phase0c.md section 6 C0): the [G p.35] search/certification values diff
clean against the PDF once; every later-C parameter carries a [G] page or the frozen-default label;
the loader refuses a DRAFT spec for campaign use; the canonical hash is stable. The one-time diff
against PDF page 35 is recorded in `specs/c0_design.md` section 8; the literal comparisons below
are the regression guard.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from aiquant.search.spec import (
    DEFAULT_SPEC_PATH,
    DRAFT_STATUS,
    FROZEN_STATUS,
    SearchSpecError,
    SearchSpecNotFrozenError,
    canonical_json,
    iter_parameters,
    load_frozen_search_spec,
    load_search_spec,
    parse_search_spec,
    require_frozen,
    spec_hash,
)
from aiquant.search.spec_cli import EXIT_OK, EXIT_REFUSED, main

REPO = Path(__file__).resolve().parents[3]
SPEC = REPO / DEFAULT_SPEC_PATH

#: Every top-level section the loader requires, each with one valid leaf.
_MINIMAL_SECTIONS = (
    "metadata",
    "search",
    "certification",
    "partition",
    "purge_embargo",
    "walk_forward",
    "primary_test",
    "pbo",
    "cpcv",
    "dsr",
    "bootstrap",
    "nulls",
    "seeds",
    "proposer",
    "budget",
    "costs",
    "dsl_limits",
    "missing_score",
    "generator",
    "merne",
    "registry",
    "promotion",
    "power",
    "region_scoping",
    "neighborhood",
    "gates",
    "missing_data",
)
_MINIMAL_LEAF = '{a: {value: 1, source: "[G p.13]"}}'
MINIMAL = "".join(f"{section}: {_MINIMAL_LEAF}\n" for section in _MINIMAL_SECTIONS) + (
    "unresolved: {a: {unresolved: true, source: PD1, note: n}}\n"
)


def test_every_plan_section5_default_is_carried_or_documented() -> None:
    """Every PD30-PD52 default appears in the spec, except PD48, a register rule not a parameter.

    C0 acceptance: "every later-C parameter appears in the spec with a [G] page or the
    frozen-default label". PD48 fixes the register continuation (T140/H91/D115), which lives in
    ``docs/traceability.md`` and ``specs/c0_design.md`` (C0a-12) and has no spec leaf.
    """
    spec = load_search_spec(SPEC)
    cited: set[int] = set()
    for _, node in iter_parameters(spec.tree):
        cited |= {int(number) for number in re.findall(r"\bPD(\d+)\b", str(node["source"]))}
    missing = {number for number in range(30, 53) if number not in cited} - {48}
    assert not missing, f"plan section-5 defaults with no spec row: {sorted(missing)}"


def test_the_real_spec_loads_and_every_leaf_has_a_source() -> None:
    spec = load_search_spec(SPEC)
    leaves = list(iter_parameters(spec.tree))
    assert len(leaves) > 120
    for path, node in leaves:
        assert isinstance(node["source"], str), path
        assert node["source"].strip(), path
        assert re.search(r"\[G p\.\d+|\bPD\d+\b|\bD\d+\b|\bE\d+\b", node["source"]), path
        # a parameter always carries a value; an unresolved item never does
        assert ("value" in node) != ("unresolved" in node), path


def test_the_guide_p35_search_and_certification_blocks_are_verbatim() -> None:
    """[G p.35] starter manifest; the C0 acceptance requires these values diff clean once."""
    spec = load_search_spec(SPEC)
    assert spec.value("search.hypotheses_max") == 20
    assert spec.value("search.unique_evaluations_max") == 1000
    assert spec.value("search.expression_depth_max") == 4
    assert spec.value("search.tunable_parameters_max") == 2
    assert spec.value("search.validation_feedback_to_proposer") == "forbidden"
    assert spec.value("search.historical_holdout_uses") == 1
    assert spec.value("certification.fresh_null_campaigns_per_design") == 100
    assert spec.value("certification.campaign_error_upper_95_max") == "0.05"
    assert spec.value("certification.final_bootstrap_repetitions") == 10000
    assert spec.value("certification.real_search_budget_must_match_null") is True
    # the [G p.35] fields keep a [G p.35] source, not a PD label
    for path in (
        "search.hypotheses_max",
        "search.unique_evaluations_max",
        "search.expression_depth_max",
        "search.tunable_parameters_max",
        "search.validation_feedback_to_proposer",
        "search.historical_holdout_uses",
        "certification.fresh_null_campaigns_per_design",
        "certification.campaign_error_upper_95_max",
        "certification.final_bootstrap_repetitions",
        "certification.real_search_budget_must_match_null",
    ):
        node = spec.tree[path.split(".")[0]][path.split(".")[1]]
        assert "[G p.35]" in node["source"], path


def test_the_pd_defaults_carry_their_label_and_values() -> None:
    spec = load_search_spec(SPEC)
    for path, node in iter_parameters(spec.tree):
        if re.search(r"\bPD\d+\b", node["source"]):
            assert "frozen by the controller" in node["source"], path
            assert "user review pending" in node["source"], path
    # the plan section-5 defaults the later work packages consume
    assert spec.value("partition.discovery_end") == "2023-12-31"
    assert spec.value("partition.validation_start") == "2024-01-01"
    assert spec.value("partition.validation_end") == "2025-03-31"
    assert spec.value("partition.holdout_start") == "2025-04-01"
    assert spec.value("partition.holdout_end") == "2026-09-30"
    assert spec.value("purge_embargo.embargo_fraction") == "0.01"
    assert spec.value("purge_embargo.embargo_floor_days") == 1
    assert spec.value("walk_forward.min_non_overlapping_test_blocks") == 4
    assert spec.value("walk_forward.test_block_months") == 6
    assert spec.value("primary_test.alpha_one_sided") == "0.05"
    assert spec.value("primary_test.multiple_testing") == "holm_within_the_frozen_family"
    assert spec.value("pbo.blocks") == 8
    assert spec.value("pbo.half_splits") == 70
    assert spec.value("pbo.expand_blocks") == 16
    assert spec.value("pbo.expand_half_splits") == 12870
    assert spec.value("pbo.expand_only_if_min_block_days") == 90
    assert spec.value("pbo.warning_gate") == "0.20"
    assert spec.value("cpcv.groups") == 6
    assert spec.value("cpcv.test_groups") == 2
    assert spec.value("cpcv.splits") == 15
    assert spec.value("cpcv.paths") == 5
    assert spec.value("cpcv.min_group_months") == 6
    assert spec.value("dsr.clustering_thresholds") == ["0.99", "0.95", "0.90", "0.80"]
    assert spec.value("bootstrap.block_lengths_days") == [7, 14, 30]
    assert spec.value("bootstrap.diagnostic_repetitions") == 1000
    assert spec.value("bootstrap.finalist_repetitions") == 10000
    assert spec.value("nulls.principal_designs") == [
        "zero_edge",
        "broken_link",
        "cross_sectional",
        "funding",
    ]
    assert spec.value("seeds.calibration_campaigns_per_design") == 20
    assert spec.value("proposer.variants_per_hypothesis_max") == 5
    assert spec.value("proposer.hard_ceiling_unique_evaluations") == 1000
    assert spec.value("promotion.promotion_state") == "frozen_for_validation"
    assert spec.value("promotion.shortlist_cap_families") == 3
    assert spec.value("power.runs_per_cell") == 100
    assert spec.value("power.pass_point_recovery_min") == "0.80"
    assert spec.value("power.pass_ci_lower_bound_min") == "0.65"
    assert spec.value("neighborhood.variants_per_candidate_max") == 8
    assert spec.value("neighborhood.evaluations_per_campaign_max") == 200
    assert spec.value("neighborhood.screen").endswith(
        "half_the_selected_variants_positive_net_mean_under_identical_risk_normalization"
    )
    assert spec.value("merne.power_grid_multipliers") == ["0", "0.5", "1", "2", "4"]
    assert spec.value("merne.power_horizons_days") == [1, 5]
    assert spec.value("dsl_limits.window_grid_days") == [
        1,
        2,
        3,
        5,
        7,
        10,
        14,
        21,
        30,
        60,
        90,
        180,
        365,
    ]
    assert spec.value("registry.schema_version_from") == 2
    assert spec.value("registry.schema_version_to") == 3
    assert spec.value("missing_data.reason_codes") == [
        "pre_listing",
        "no_trade",
        "outage",
        "late_publication",
        "schema_error",
        "terminated",
        "unknown",
    ]
    assert spec.value("missing_data.missing_is_zero") is False


def test_the_c0b_measured_blocks_carry_no_value() -> None:
    """C0a attaches no value to the two measured blocks reserved for C0b."""
    spec = load_search_spec(SPEC)
    marked = {
        path
        for path, node in iter_parameters(spec.tree)
        if "C0B-MEASURED" in str(node.get("note", ""))
    }
    assert marked == {
        "partition.market_data_cutoff",
        "partition.first_discovery_date",
        "partition.coverage_digest",
        "merne.measured_daily_cost_drag",
        "merne.merne_value",
        "unresolved.c0b_measured_blocks",
    }
    # the marker never sits on a resolved leaf: an unfilled measured block has no value
    for path, node in iter_parameters(spec.tree):
        if "C0B-MEASURED" in str(node.get("note", "")):
            assert "unresolved" in node, path
    for path in marked:
        with pytest.raises(KeyError):
            spec.value(path)
    # the generator's fitted vector is C5's to fill, not C0b's, and is also unresolved
    with pytest.raises(KeyError):
        spec.value("generator.fitted_vector")
    assert "C0B-MEASURED" not in str(spec.tree["generator"]["fitted_vector"]["note"])
    # the C0a draft-scope row is a value that records what is still outstanding
    assert spec.value("metadata.c0a_draft_scope").startswith("C0a_complete")
    assert "C0B-MEASURED" in spec.value("metadata.c0a_draft_scope")


def test_the_p35_blocks_are_transcribed_verbatim_key_by_key() -> None:
    """The [G p.35] `search` and `certification` blocks, key for key (source: PDF page 35)."""
    spec = load_search_spec(SPEC)
    assert set(spec.tree["search"]) == {
        "hypotheses_max",
        "unique_evaluations_max",
        "expression_depth_max",
        "tunable_parameters_max",
        "validation_feedback_to_proposer",
        "historical_holdout_uses",
    }
    # certification carries the four [G p.35] keys plus the two C0a readings of [G p.25]
    assert {
        "fresh_null_campaigns_per_design",
        "campaign_error_upper_95_max",
        "final_bootstrap_repetitions",
        "real_search_budget_must_match_null",
    } <= set(spec.tree["certification"])
    assert set(spec.tree["certification"]) - {
        "fresh_null_campaigns_per_design",
        "campaign_error_upper_95_max",
        "final_bootstrap_repetitions",
        "real_search_budget_must_match_null",
    } == {"bound_method", "decided_per_design"}
    for section in ("search", "certification"):
        for key, node in spec.tree[section].items():
            assert "value" in node, f"{section}.{key}"


def test_the_family_definition_is_the_preregistered_reading() -> None:
    """Holm's family must be fixed before the correction, not read off its own outcome."""
    spec = load_search_spec(SPEC)
    value = spec.value("primary_test.family_definition_0c")
    assert value.startswith("the_campaigns_unique_evaluated_candidates_that_reach_the_primary_test")
    assert value.endswith("recorded_before_correction")
    assert "frozen_for_validation_set" not in value
    node = spec.tree["primary_test"]["family_definition_0c"]
    assert "[G p.23]" in node["source"]
    assert "user review pending" in node["source"]


def test_every_unresolved_item_is_one_of_the_named_placeholders() -> None:
    spec = load_search_spec(SPEC)
    unresolved = {path for path, node in iter_parameters(spec.tree) if "unresolved" in node}
    assert unresolved == {
        "partition.market_data_cutoff",
        "partition.first_discovery_date",
        "partition.coverage_digest",
        "generator.fitted_vector",
        "merne.measured_daily_cost_drag",
        "merne.merne_value",
        "unresolved.c0b_measured_blocks",
    }
    for path in unresolved:
        with pytest.raises(KeyError):
            spec.value(path)


def test_a_missing_parameter_path_raises() -> None:
    spec = load_search_spec(SPEC)
    with pytest.raises(KeyError):
        spec.value("search.no_such_parameter")
    with pytest.raises(KeyError):
        spec.value("search")  # a section is not a parameter
    with pytest.raises(KeyError):
        spec.value("no_such_section.value")


def test_hash_is_stable_and_independent_of_presentation() -> None:
    first = load_search_spec(SPEC)
    second = load_search_spec(SPEC)
    assert first.sha256 == second.sha256
    assert first.sha256 == hashlib.sha256(canonical_json(first.tree).encode("ascii")).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", first.sha256)
    text = SPEC.read_text(encoding="utf-8")
    # comments, CRLF line endings and trailing blank lines do not change the hash
    noisy = "# another comment\n" + text.replace("\n", "\r\n") + "\n\n# tail\n"
    assert parse_search_spec(noisy).sha256 == first.sha256


def test_hash_does_not_depend_on_key_order_or_quoting() -> None:
    a = parse_search_spec(MINIMAL)
    reordered = MINIMAL.replace(
        'metadata: {a: {value: 1, source: "[G p.13]"}}',
        'metadata: {a: {source: "[G p.13]", value: 1}}',
    ).replace("source: PD1", 'source: "PD1"')
    assert reordered != MINIMAL
    assert parse_search_spec(reordered).sha256 == a.sha256
    assert spec_hash(a.tree) == a.sha256


def test_a_value_change_changes_the_hash() -> None:
    text = SPEC.read_text(encoding="utf-8")
    changed = text.replace(
        "  unique_evaluations_max:\n    value: 1000", "  unique_evaluations_max:\n    value: 999"
    )
    assert changed != text
    assert parse_search_spec(changed).sha256 != load_search_spec(SPEC).sha256


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (lambda t: t.replace("value: 1,", "value: 1.5,"), "float"),
        (
            lambda t: t.replace('{value: 1, source: "[G p.13]"}', "{value: [1.5], source: PD1}"),
            "float",
        ),
        (lambda t: t.replace('{value: 1, source: "[G p.13]"}', "7"), "bare"),
        (lambda t: t.replace('{value: 1, source: "[G p.13]"}', "{value: 1}"), "source"),
        (lambda t: t.replace('source: "[G p.13]"}', 'source: "my own idea"}'), "cite"),
        (lambda t: t.replace('{value: 1, source: "[G p.13]"}', "{value: 1, source: X1}"), "cite"),
        (
            lambda t: t.replace(
                '{value: 1, source: "[G p.13]"}', "{value: 1, source: PD1, extra: 1}"
            ),
            "unexpected",
        ),
        (
            lambda t: t.replace("unresolved: true, source: PD1", "unresolved: false, source: PD1"),
            "true",
        ),
        (
            lambda t: t.replace(
                "unresolved: true, source: PD1", "unresolved: true, value: 1, source: PD1"
            ),
            "unexpected",
        ),
        (lambda t: t.replace("unresolved: {a:", "unknown_section: {a:"), "missing sections"),
        (lambda t: t + "\nextra_section: {a: {value: 1, source: PD1}}\n", "unknown sections"),
        (
            lambda t: t.replace(
                f"search: {_MINIMAL_LEAF}", "search: {a: {value: 1, source: PD1}, a: 2}"
            ),
            "duplicate",
        ),
        (lambda t: t.replace('costs: {a: {value: 1, source: "[G p.13]"}}', "costs: {}"), "empty"),
        (lambda t: "- a\n- b\n", "mapping"),
        (lambda t: "a: [unclosed", "YAML"),
    ],
)
def test_format_violations_are_rejected(edit, message: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SearchSpecError, match=message):
        parse_search_spec(edit(MINIMAL))


def test_minimal_document_is_valid() -> None:
    assert parse_search_spec(MINIMAL).value("metadata.a") == 1


# ------------------------------------------------- the freeze discipline (DRAFT_v1 -> FROZEN_v1)
def test_the_real_spec_is_draft_and_refused_for_campaign_use(tmp_path: Path) -> None:
    spec = load_search_spec(SPEC)
    assert spec.value("metadata.status") == DRAFT_STATUS == "DRAFT_v1"
    assert spec.value("metadata.spec_version") == 1
    assert spec.value("metadata.changes_need_new_version") is True
    assert "frozen_before_the_first_calibration_campaign" in spec.value("metadata.freeze_rule")
    with pytest.raises(SearchSpecNotFrozenError, match="DRAFT_v1"):
        require_frozen(spec)
    with pytest.raises(SearchSpecNotFrozenError, match="FROZEN_v1"):
        load_frozen_search_spec(SPEC)
    # a FROZEN_v1 copy (the state after C0b, Gate B and C5) loads frozen
    text = SPEC.read_text(encoding="utf-8")
    edited = text.replace('value: "DRAFT_v1"', f'value: "{FROZEN_STATUS}"', 1)
    assert edited != text
    path = tmp_path / "frozen.yaml"
    path.write_text(edited, encoding="utf-8")
    assert load_frozen_search_spec(path).sha256 == load_search_spec(path).sha256


def draft_spec(tmp_path: Path, status: str | None) -> Path:
    """A COPY of the real spec with its status replaced (None renames the key away)."""
    text = SPEC.read_text(encoding="utf-8")
    if status is None:
        edited = text.replace("  status:\n", "  status_renamed:\n")
    else:
        edited = text.replace('value: "DRAFT_v1"', f"value: {status}", 1)
    assert edited != text
    path = tmp_path / "draft.yaml"
    path.write_text(edited, encoding="utf-8")
    return path


def test_a_status_flip_changes_the_hash(tmp_path: Path) -> None:
    path = draft_spec(tmp_path, '"FROZEN_v0"')
    with pytest.raises(SearchSpecNotFrozenError, match="FROZEN_v1"):
        load_frozen_search_spec(path)
    # flipping only the status changes the hash: the status is part of the canonical tree
    assert load_search_spec(path).sha256 != load_search_spec(SPEC).sha256


@pytest.mark.parametrize(
    "status",
    ['"FROZEN_v2"', '"frozen_v1"', '"DRAFT_v2"', "1", "true"],
)
def test_a_status_that_is_not_frozen_v1_is_refused(tmp_path: Path, status: str) -> None:
    path = draft_spec(tmp_path, status)
    assert load_search_spec(path).sha256  # an unfrozen copy still loads
    with pytest.raises(SearchSpecNotFrozenError, match="FROZEN_v1"):
        load_frozen_search_spec(path)


def test_a_spec_without_a_status_is_refused(tmp_path: Path) -> None:
    path = draft_spec(tmp_path, None)
    with pytest.raises(SearchSpecNotFrozenError, match="missing"):
        load_frozen_search_spec(path)


def test_not_frozen_error_is_a_search_spec_error() -> None:
    assert issubclass(SearchSpecNotFrozenError, SearchSpecError)


# ---------------------------------------------------------------------------- the make target CLI
def test_cli_prints_the_hash_and_status_for_the_draft(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--spec", str(SPEC)]) == EXIT_OK
    out = capsys.readouterr().out
    spec = load_search_spec(SPEC)
    assert f"sha256: {spec.sha256}" in out
    assert "status: DRAFT_v1" in out
    assert "campaign use: refused unless metadata.status is FROZEN_v1" in out


def test_cli_require_frozen_refuses_the_draft(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--spec", str(SPEC), "--require-frozen"]) == EXIT_REFUSED
    err = capsys.readouterr().err
    assert err.startswith("REFUSED: ")
    assert "FROZEN_v1" in err


def test_cli_require_frozen_allows_a_frozen_copy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = SPEC.read_text(encoding="utf-8")
    path = tmp_path / "frozen.yaml"
    path.write_text(
        text.replace('value: "DRAFT_v1"', f'value: "{FROZEN_STATUS}"', 1), encoding="utf-8"
    )
    assert main(["--spec", str(path), "--require-frozen"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "campaign use: ALLOWED (FROZEN_v1)" in out


def test_cli_refuses_a_missing_file(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["--spec", str(tmp_path / "nope.yaml")]) == EXIT_REFUSED
    assert capsys.readouterr().err.startswith("REFUSED: ")
