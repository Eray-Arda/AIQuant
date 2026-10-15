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
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

from aiquant.search.spec import (
    DEFAULT_SPEC_PATH,
    DRAFT_STATUS,
    FROZEN_STATUS,
    SUPERSEDED_STATUSES,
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


#: The leaves C0b **measured** (their value is evidence, not a proposed default): PD30's coverage
#: rules are cited as the rule's authority, and the note names the C0b evidence instead of the
#: AFK-mandate label (design C0b-1/C0b-4; the values came from the committed matrix).
C0B_MEASURED_PATHS: frozenset[str] = frozenset(
    {
        "partition.market_data_cutoff",
        "partition.first_discovery_date",
        "partition.coverage_digest",
    }
)
#: The four ``seeds`` leaves C0b **pinned** (C6-A3/C6-R13; PD39 gives the block discipline): their
#: sources cite the C6 decisions and their notes name C0b, so the PD-default label does not apply.
C0B_PINNED_PATHS: frozenset[str] = frozenset(
    {
        "seeds.certification_draw_procedure",
        "seeds.certification_manifest_id",
        "seeds.certification_manifest_frozen_at",
        "seeds.certification_manifest_sha256",
    }
)


#: The leaves C5 filled when it re-issued the spec ([G p.9]; PD45; D141): their
#: sources cite the decisions that fill them, so the C0a "proposed default" label does not apply.
C5_FILLED_PATHS: frozenset[str] = frozenset(
    {
        "metadata.spec_version",
        "metadata.status",
        "metadata.c0a_draft_scope",
        "generator.fitted_vector",
        "unresolved.c0b_measured_blocks",
    }
)


def test_the_pd_defaults_carry_their_label_and_values() -> None:
    spec = load_search_spec(SPEC)
    c0b_paths = C0B_MEASURED_PATHS | C0B_PINNED_PATHS | C5_FILLED_PATHS
    for path, node in iter_parameters(spec.tree):
        if re.search(r"\bPD\d+\b", node["source"]) and path not in c0b_paths:
            assert "frozen by the controller" in node["source"], path
            assert "user review pending" in node["source"], path
    # the C0b-measured partition leaves cite their rule and name their evidence
    for path in C0B_MEASURED_PATHS:
        node = spec.tree[path.split(".")[0]][path.split(".")[1]]
        assert "[G p." in node["source"], path
        assert "reports/gate_c/c0b/partition_lock.json" in node["note"], path
    # the leaves C5 filled cite PD45/D141 and name the fit report that carries the evidence
    fit_digest = next(
        item.split("=", 1)[1]
        for item in spec.value("generator.fitted_vector")
        if item.startswith("fit_report_sha256=")
    )
    for path in C5_FILLED_PATHS:
        node = spec.tree[path.split(".")[0]][path.split(".")[1]]
        assert "PD45" in node["source"] or "D141" in node["source"], path
        if path == "generator.fitted_vector":
            assert "PD45" in node["source"], path
            assert "reports/gate_c/c5_fit/fit_report.json" in node["note"], path
            assert fit_digest in node["note"], path
    # the pinned seeds leaves cite the C6 decisions that fix them
    for path in C0B_PINNED_PATHS:
        node = spec.tree[path.split(".")[0]][path.split(".")[1]]
        assert "C6-" in node["source"], path
        assert "C0b" in str(node.get("note", "")) or "PD39" in node["source"], path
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


def test_the_c0b_measured_blocks_carry_the_measured_values() -> None:
    """The post-flip state (C0b completed): the measured blocks carry values, the marker is gone.

    C0a attached no value to the two measured blocks and marked their notes ``C0B-MEASURED``; the
    flip fills them and, per C0a-6, the marker never sits on a resolved leaf — so it appears
    nowhere any more, and the values are the ones C0b measured (design §10).
    """
    spec = load_search_spec(SPEC)
    # the marker never sits on a resolved leaf (C0a-6): it survives only in the file's *header
    # comment*, which documents the C0a era and which the byte-preserving flip deliberately did
    # not touch (design C0b-12; reported to the controller as a cosmetic observation)
    assert all(
        "C0B-MEASURED" not in str(node.get("note", "")) for _, node in iter_parameters(spec.tree)
    )
    # the three partition leaves carry the measured evidence (the phase-1 measurement)
    assert spec.value("partition.first_discovery_date") == "2020-01-01"
    assert spec.value("partition.market_data_cutoff") == "2026-09-30"
    assert spec.value("partition.coverage_digest") == (
        "a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165"
    )
    # the two MERNE leaves carry the exact measured fractions (C0b-6: reduced fraction strings)
    drag = Fraction(spec.value("merne.measured_daily_cost_drag"))
    merne = Fraction(spec.value("merne.merne_value"))
    assert merne == 2 * drag
    assert 0 < drag < Fraction(1, 1000)  # a sub-basis-point daily drag
    assert str(merne) == spec.value("merne.merne_value")  # already reduced
    # the C0a draft-scope row now records the completed state, not a placeholder
    assert spec.value("metadata.c0a_draft_scope").startswith("c0b_complete")
    assert "C0B-MEASURED" not in str(spec.value("metadata.c0a_draft_scope"))
    # C5's fit filled the generator's vector (PD45): the declared block, digests pinned
    vector = spec.value("generator.fitted_vector")
    assert isinstance(vector, list)
    assert len(vector) == 19  # the 18 v3 items plus the sign-mix (design §21)
    items = dict(item.split("=", 1) for item in vector)
    assert items["zero_conditional_mean"] == "enforced_exactly"
    assert items["shape_period_days"] == "8"
    assert items["factor_channel_sign"] in ("positive", "negative")
    assert Decimal(items["scale_sign_mix"]) >= 0
    assert Decimal(items["scale_sign_mix"]) <= 1
    assert re.fullmatch(r"[0-9a-f]{64}", items["fit_report_sha256"])
    assert "C0B-MEASURED" not in str(spec.tree["generator"]["fitted_vector"]["note"])
    # D141 ruling (1): the stale header comment is refreshed (and the v3 refresh carries it
    # forward). The pre-refresh sentences ("the two measured blocks reserved for C0b carry
    # `unresolved: true` and the marker C0B-MEASURED in their note") are gone; the marker survives
    # only where the refreshed text itself names the state it superseded
    text = SPEC.read_text(encoding="utf-8")
    assert "the two measured blocks reserved for C0b" not in text
    assert "carry `unresolved: true` and the marker" not in text
    assert text.count("C0B-MEASURED") == 0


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
    """After C5 no placeholder remains: C0b filled its blocks and C5 the generator vector.

    The placeholder *shape* is still refused by the loader (the MINIMAL fixture carries one), so
    the boundary remains tested; the real spec no longer needs it.
    """
    spec = load_search_spec(SPEC)
    unresolved = {path for path, node in iter_parameters(spec.tree) if "unresolved" in node}
    assert unresolved == set()
    placeholder = parse_search_spec(MINIMAL)
    with pytest.raises(KeyError):
        placeholder.value("unresolved.a")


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


# --------------------------------------------- the freeze discipline (DRAFT_v1 -> FROZEN_v1..v4)
def test_the_real_spec_is_frozen_and_accepted_for_campaign_use(tmp_path: Path) -> None:
    """C5's re-issues: the real spec is `FROZEN_v4` and the campaign entry accepts it.

    C0b's flip reached `FROZEN_v1`; C5 filled `generator.fitted_vector` and refreshed the header
    (`FROZEN_v2`), added the fitted volatility-scale process (`FROZEN_v3`) and the sign-mix that
    closes the skew row (`FROZEN_v4`) — each a re-issue under [G p.9], so the earlier generations
    are *superseded* statuses the loader refuses. `DRAFT_v1` remains the other refusable status a
    regression would produce.
    """
    spec = load_search_spec(SPEC)
    assert spec.value("metadata.status") == FROZEN_STATUS == "FROZEN_v4"
    assert SUPERSEDED_STATUSES == ("FROZEN_v1", "FROZEN_v2", "FROZEN_v3")
    assert DRAFT_STATUS == "DRAFT_v1"  # the loader still knows the pre-flip status
    assert spec.value("metadata.spec_version") == "4"
    assert spec.value("metadata.changes_need_new_version") is True
    assert "frozen_before_the_first_calibration_campaign" in spec.value("metadata.freeze_rule")
    assert require_frozen(spec).sha256 == spec.sha256
    assert load_frozen_search_spec(SPEC).sha256 == spec.sha256
    # the C6-R13 seed-manifest identity and the C0b-measured blocks are pinned
    for path in (
        "seeds.certification_draw_procedure",
        "seeds.certification_manifest_id",
        "seeds.certification_manifest_frozen_at",
        "seeds.certification_manifest_sha256",
    ):
        assert str(spec.value(path)).strip(), path
    assert re.fullmatch(r"[0-9a-f]{64}", str(spec.value("seeds.certification_manifest_sha256")))
    # the superseded version is refused by the loader itself, never by convention
    superseded = draft_spec(tmp_path, '"FROZEN_v1"')
    with pytest.raises(SearchSpecNotFrozenError, match="superseded"):
        load_frozen_search_spec(superseded)


def draft_spec(tmp_path: Path, status: str | None) -> Path:
    """A COPY of the real spec with its status replaced (None renames the key away).

    The real file is the frozen status of the day, so every unfrozen/unknown-status case is built
    from a copy — the refusal boundary is asserted against copies, never by weakening the real
    file.
    """
    text = SPEC.read_text(encoding="utf-8")
    if status is None:
        edited = text.replace("  status:\n", "  status_renamed:\n")
    else:
        edited = text.replace(f'value: "{FROZEN_STATUS}"', f"value: {status}", 1)
    assert edited != text
    path = tmp_path / "draft.yaml"
    path.write_text(edited, encoding="utf-8")
    return path


def test_a_status_flip_changes_the_hash(tmp_path: Path) -> None:
    path = draft_spec(tmp_path, '"FROZEN_v0"')
    with pytest.raises(SearchSpecNotFrozenError, match="FROZEN_v4"):
        load_frozen_search_spec(path)
    # flipping only the status changes the hash: the status is part of the canonical tree
    assert load_search_spec(path).sha256 != load_search_spec(SPEC).sha256


@pytest.mark.parametrize(
    "status",
    ['"FROZEN_v1"', '"FROZEN_v2"', '"FROZEN_v3"', '"frozen_v4"', '"DRAFT_v2"', "3", "true"],
)
def test_a_status_that_is_not_the_frozen_one_is_refused(tmp_path: Path, status: str) -> None:
    path = draft_spec(tmp_path, status)
    assert load_search_spec(path).sha256  # an unfrozen copy still loads
    with pytest.raises(SearchSpecNotFrozenError, match=r"FROZEN_v4|superseded"):
        load_frozen_search_spec(path)


def test_a_spec_without_a_status_is_refused(tmp_path: Path) -> None:
    path = draft_spec(tmp_path, None)
    with pytest.raises(SearchSpecNotFrozenError, match="missing"):
        load_frozen_search_spec(path)


def test_not_frozen_error_is_a_search_spec_error() -> None:
    assert issubclass(SearchSpecNotFrozenError, SearchSpecError)


# ---------------------------------------------------------------------------- the make target CLI
def test_cli_prints_the_hash_and_status_for_the_frozen_spec(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--spec", str(SPEC)]) == EXIT_OK
    out = capsys.readouterr().out
    spec = load_search_spec(SPEC)
    assert f"sha256: {spec.sha256}" in out
    assert "status: FROZEN_v4" in out
    assert "campaign use: refused unless metadata.status is FROZEN_v4" in out


def test_cli_require_frozen_refuses_a_draft_copy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Since C5 the real spec is frozen; the refusal boundary is asserted on a DRAFT copy."""
    path = draft_spec(tmp_path, '"DRAFT_v1"')
    assert main(["--spec", str(path), "--require-frozen"]) == EXIT_REFUSED
    err = capsys.readouterr().err
    assert err.startswith("REFUSED: ")
    assert "FROZEN_v4" in err


def test_cli_require_frozen_allows_the_real_spec(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--spec", str(SPEC), "--require-frozen"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "campaign use: ALLOWED (FROZEN_v4)" in out


def test_cli_refuses_a_missing_file(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["--spec", str(tmp_path / "nope.yaml")]) == EXIT_REFUSED
    assert capsys.readouterr().err.startswith("REFUSED: ")
