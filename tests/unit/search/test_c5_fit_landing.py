"""The C5 landing record: the committed artifact, the FROZEN_v3 spec and the campaign gate.

Design: ``specs/c5_fit_design.md`` §9/§10/§11 and §21 (the sign-mix completion). These tests read
the **committed** bytes only (the report, the FROZEN_v3 snapshot C5 consumed and the live
FROZEN_v4 spec) — never ``data/`` — so the landing is verified from the repository itself:

* the artifact's declared self-digest and every internal cross-reference;
* the spec-carries-the-artifact round trip (the fitted vector's items are the report's mapping, the
  note cites the artifact's digest);
* the flip's **replay** from the recorded FROZEN_v3 input-of-record to the committed FROZEN_v4 text,
  byte for byte;
* the enumerated, narrow diff between the recorded v3 and v4 (the header refresh plus the five
  filled leaves);
* the campaign-entry refusal on an unfitted generator (a copy with the leaf resolved away).
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.runner import require_fitted_generator
from aiquant.nulls.real_fit_report import (
    ARTIFACT_DIR,
    ARTIFACT_JSON_NAME,
    FIT_VECTOR_KEYS,
    apply_spec_flip,
    fitted_vector_items,
    refresh_header_comment,
    report_self_digest,
    spec_fills,
)
from aiquant.search.spec import (
    FROZEN_STATUS,
    SUPERSEDED_STATUSES,
    SearchSpecNotFrozenError,
    load_frozen_search_spec,
    load_search_spec,
    parse_search_spec,
)
from aiquant.search.spec_fill import leaf_bodies, leaf_spans

REPO = Path(__file__).resolve().parents[3]
SPEC_PATH = REPO / "specs" / "search_spec.yaml"
FROZEN_V2_SNAPSHOT = REPO / "tests" / "unit" / "search" / "c5_spec_frozen_v2.yaml"
FROZEN_V3_SNAPSHOT = REPO / "tests" / "unit" / "search" / "c5_spec_frozen_v3.yaml"
REPORT_PATH = REPO / ARTIFACT_DIR / ARTIFACT_JSON_NAME


def _report() -> dict[str, object]:
    return json.loads(REPORT_PATH.read_text(encoding="utf-8"))


def test_the_committed_report_is_the_landing_artifact() -> None:
    """The artifact's schema, its ten rows and its own declared self-digest."""
    report = _report()
    assert report["schema"] == "c5_moment_fit_report_v2"
    rows = report["rows"]
    assert [row["moment"] for row in rows] == [
        "daily_return_sd",
        "skew",
        "kurtosis",
        "ar1_of_squared_returns",
        "average_pairwise_correlation",
        "cross_sectional_dispersion",
        "eligible_count_path",
        "entry_exit_rate",
        "liquidity_dispersion",
        "zero_conditional_mean",
    ]
    # the self-digest is recomputable from the file itself (the declared convention)
    assert report["generator_fitted_vector"]["fit_report_sha256"] == report_self_digest(report)
    # the region and the counts are the locked discovery region's own measured facts
    region = report["provenance"]["region"]
    assert region["first_discovery_date"] == "2020-01-01"
    assert region["discovery_end"] == "2023-12-31"
    assert region["panel_days"] == 1371
    assert report["provenance"]["counts"]["eligible_rows"] == 60401
    assert report["provenance"]["counts"]["instruments"] == 166
    # the C0b record's own covered-day count agrees: the fit's panel is the MERNE region
    merne = json.loads((REPO / "reports/gate_c/c0b/merne.json").read_text(encoding="utf-8"))
    covered = merne["drag"]["days_covered"] if "drag" in merne else merne["days_covered"]
    assert covered == region["panel_days"] == 1371
    # the inputs are pinned by digest, repo-relative (never absolute)
    inputs = {pin["role"]: pin for pin in report["provenance"]["inputs"]}
    assert set(inputs) == {"pb2_universe_json", "pb2_membership_log", "pb5_klines_manifest"}
    for pin in inputs.values():
        assert len(pin["sha256"]) == 64
        assert not pin["path"].startswith("/"), pin["path"]
    assert inputs["pb2_membership_log"]["sha256"] == (
        "e3fbe2a26791efd21127338db66696cb16ac24251b341b983e45524bd52d034a"
    )
    assert inputs["pb5_klines_manifest"]["sha256"] == (
        "4bc5cee3136b917129a328802715c7739376eb0a08c1d907cb63486c9b78464c"
    )


def test_the_rows_carry_every_measured_fitted_tolerance_cell() -> None:
    """PD45: measured, fitted and tolerance per row; `within` is the honest comparison."""
    report = _report()
    for row in report["rows"]:
        assert row["measured"] is not None
        assert row["fitted"] is not None
        assert row["tolerance"] is not None
        assert isinstance(row["within"], bool)
        assert row["measured_null_reason"] is None or row["measured"]["kind"] == "none"
    # the ledger rows are identities (tolerance exactly 0) and the zero-mean row too
    by_moment = {row["moment"]: row for row in report["rows"]}
    for moment in ("eligible_count_path", "entry_exit_rate", "liquidity_dispersion"):
        assert by_moment[moment]["tolerance"] == {
            "kind": "exact",
            "fraction": "0",
            "decimal": "0",
            "decimal_is_exact": True,
        }
        assert by_moment[moment]["within"] is True
    zero = by_moment["zero_conditional_mean"]
    assert zero["fitted"]["fraction"] == "0"
    assert zero["tolerance"]["fraction"] == "0"
    assert zero["within"] is True
    # every false row is published with its gap and its escalation; no row is silently dropped
    false_rows = {row["moment"] for row in report["rows"] if row["within"] is False}
    assert false_rows == {gap["moment"] for gap in report["gaps"]}
    # the v4 record's finding (design §21): the sign-mix completion closed the last gap, so the
    # artifact carries no false row and no gap - the E5 row is closed by the mechanism, not by a
    # widened tolerance (the escalation record states that and stays published)
    assert false_rows == set()
    assert report["gaps"] == []
    diagnostics = report["diagnostics"]
    assert diagnostics["fit_grid"]["members"] > 0
    assert len(diagnostics["fit_grid"]["best"]) >= 3
    assert diagnostics["fit_grid"]["declared"]["sign_mixes"][0] == "0"
    declared_mixes = {Decimal(mix) for mix in diagnostics["fit_grid"]["declared"]["sign_mixes"]}
    for member in diagnostics["fit_grid"]["best"]:
        assert Decimal(member["sign_mix"]) in declared_mixes
    assert diagnostics["raw_pooled_kurtosis"]["crisis"]["top_day"] == "2021-01-28"
    assert diagnostics["bootstrap"]["block_days"] == 7
    assert diagnostics["bootstrap"]["seed"] == 20261015
    assert len(diagnostics["standardized_quantiles"]) == 9
    assert Decimal(diagnostics["zero_mean_residual_max"]) < Decimal("1e-40")
    escalations = {item["id"]: item["statement"] for item in report["escalations"]}
    assert set(escalations) == {"E1", "E2", "E3", "E4", "E5", "E6", "E8"}
    assert "E5 is closed by the mechanism" in escalations["E5"]
    assert "LAST shape mechanism" in escalations["E8"]
    assert "sign-mix" in escalations["E8"]


def test_the_published_vectors_match_their_digests() -> None:
    """The three vector digests in the vector block are recomputable from the published vectors."""
    from aiquant.nulls.real_fit import vector_sha256

    report = _report()
    vectors = report["vectors"]
    mapping = report["generator_fitted_vector"]
    assert (
        vector_sha256(list(vectors["eligible_count_path"]))
        == (mapping["eligible_count_path_sha256"])
    )
    assert (
        vector_sha256([value for _, value in vectors["liquidity_per_instrument"]])
        == mapping["liquidity_dispersion_sha256"]
    )
    assert (
        vector_sha256([value for _, value in vectors["per_instrument_scale_milli"]])
        == mapping["per_instrument_scale_sha256"]
    )
    assert len(vectors["eligible_count_path"]) == report["provenance"]["region"]["panel_days"]


def test_the_spec_carries_the_artifacts_vector_and_the_artifacts_digest() -> None:
    """The spec-reload test: the FROZEN_v4 spec's leaf is the report's mapping, item for item."""
    report = _report()
    spec = load_frozen_search_spec(SPEC_PATH)
    assert spec.value("metadata.status") == FROZEN_STATUS == "FROZEN_v4"
    value = spec.value("generator.fitted_vector")
    assert isinstance(value, list)
    assert tuple(value) == fitted_vector_items(
        {key: str(item) for key, item in report["generator_fitted_vector"].items()}
    )
    assert tuple(item.split("=", 1)[0] for item in value) == FIT_VECTOR_KEYS
    note = str(spec.tree["generator"]["fitted_vector"]["note"])
    assert report_self_digest(report) in note
    assert ARTIFACT_JSON_NAME in note
    # no leaf of the spec remains unresolved (C0b's blocks and C5's vector are filled)
    from aiquant.search.spec import iter_parameters

    assert not [path for path, node in iter_parameters(spec.tree) if "unresolved" in node]


def test_the_report_records_the_spec_it_was_fitted_against() -> None:
    """The artifact's provenance names the FROZEN_v3 text it read - its input of record.

    The fit ran *before* the flip, so it records ``FROZEN_v3`` and that version's canonical hash:
    the report is reproducible from (the recorded v3 text, the frozen releases). A post-flip
    re-run differs from the committed artifact in **exactly three leaves** - this status, this
    hash and the self-digest derived from them; every row, every vector and every input digest is
    identical (checked when the landing was recorded). The committed artifact pins the state it
    actually consumed, which is why its self-digest is not the v4-era one.
    """
    report = _report()
    provenance = report["provenance"]
    recorded = parse_search_spec(FROZEN_V3_SNAPSHOT.read_text(encoding="utf-8"))
    assert provenance["spec_status"] == recorded.value("metadata.status") == "FROZEN_v3"
    assert provenance["spec_sha256"] == recorded.sha256
    assert provenance["spec_path"] == "specs/search_spec.yaml"
    live = load_search_spec(SPEC_PATH)
    assert live.value("metadata.status") == "FROZEN_v4"
    assert live.sha256 != provenance["spec_sha256"]  # the recorded v3 is the fit's input


def test_the_flip_replays_from_the_recorded_frozen_v3_text() -> None:
    """The replay: FROZEN_v3 + this code + the artifact = the committed FROZEN_v4, byte for byte."""
    report = _report()
    recorded = FROZEN_V3_SNAPSHOT.read_text(encoding="utf-8")
    refreshed = refresh_header_comment(recorded)
    assert refreshed != recorded
    for fill in spec_fills(report):
        assert fill.path in {
            "metadata.spec_version",
            "metadata.status",
            "metadata.c0a_draft_scope",
            "generator.fitted_vector",
            "unresolved.c0b_measured_blocks",
        }
    from aiquant.nulls.real_fit_report import plan_spec_flip

    assert plan_spec_flip(recorded, report) == SPEC_PATH.read_text(encoding="utf-8")
    # the recorded snapshot is the v3 completion and the live spec is the v4 one
    assert parse_search_spec(recorded).value("metadata.status") == "FROZEN_v3"
    assert parse_search_spec(recorded).sha256 == (
        "04ff2c16234e95b9d89962e4481315eaac5a585d5c2b74f93c386abb3b7d83d9"
    )
    spec = parse_search_spec(SPEC_PATH.read_text(encoding="utf-8"))
    assert spec.value("metadata.status") == "FROZEN_v4"
    assert spec.value("metadata.spec_version") == "4"


def test_the_v4_flip_moves_only_the_header_and_the_enumerated_leaves() -> None:
    """Byte preservation: every leaf outside the fill set keeps its lines; the header refreshes."""
    recorded = FROZEN_V3_SNAPSHOT.read_text(encoding="utf-8")
    current = SPEC_PATH.read_text(encoding="utf-8")
    before = leaf_bodies(recorded)
    after = leaf_bodies(current)
    filled = {
        "metadata.spec_version",
        "metadata.status",
        "metadata.c0a_draft_scope",
        "generator.fitted_vector",
        "unresolved.c0b_measured_blocks",
    }
    assert filled <= set(before)
    assert set(before) == set(after)
    changed = {path for path in before if before[path] != after[path]}
    # every change is inside the enumerated fill set; the leaves that MUST move did move (the
    # C0b-era text of `unresolved.c0b_measured_blocks` already stated the final truth, so the
    # v3 -> v4 flip rewrites it byte-identically, which the subset check accepts)
    assert changed <= filled
    assert {
        "metadata.spec_version",
        "metadata.status",
        "metadata.c0a_draft_scope",
        "generator.fitted_vector",
    } <= changed
    for path in before:
        if path not in filled:
            assert before[path] == after[path], path
    # the header block ahead of the provenance comment is exactly the refreshed text: nothing
    # between the title and that comment survives unchanged by accident
    marker = "# Value provenance, classes only:"
    assert current.split(marker)[0] == refresh_header_comment(recorded).split(marker)[0]
    assert current.split(marker)[0] != recorded.split(marker)[0]
    old_header = recorded.splitlines()
    spans_before = leaf_spans(recorded)
    outside = [
        line
        for index, line in enumerate(old_header)
        if all(not (start <= index < end) for start, end in spans_before.values())
    ]
    assert "STATUS: FROZEN_v2 (C0b -> C5)." in "\n".join(outside)
    # the v3 snapshot carries the v3 generation's title/status lines (the stale v2-generation
    # STATUS wording the v3 refresh inherited is what the v4 refresh replaces); the outside-span
    # check pins exactly that
    assert "search_spec v3" in "\n".join(outside)


def test_the_flip_refuses_an_already_current_spec() -> None:
    """A spec change needs a new version, never a second run of the current flip."""
    from aiquant.nulls.real_fit import FitError, FitRefusal

    with pytest.raises(FitError) as exc_info:
        apply_spec_flip(SPEC_PATH, _report())
    assert exc_info.value.code is FitRefusal.FROZEN_SPEC_ALREADY_V4


def test_the_superseded_statuses_are_refused_by_the_loader() -> None:
    """The earlier frozen generations are superseded: no campaign runs on a pre-v4 spec."""
    assert SUPERSEDED_STATUSES == ("FROZEN_v1", "FROZEN_v2", "FROZEN_v3")
    for snapshot in (FROZEN_V2_SNAPSHOT, FROZEN_V3_SNAPSHOT):
        with pytest.raises(SearchSpecNotFrozenError, match="superseded"):
            load_frozen_search_spec(snapshot)
    # the DRAFT snapshot keeps refusing with its own message
    draft = REPO / "tests" / "unit" / "search" / "c0b_spec_draft_v1.yaml"
    with pytest.raises(SearchSpecNotFrozenError, match="FROZEN_v4"):
        load_frozen_search_spec(draft)


def test_an_unfitted_generator_is_refused_at_the_campaign_entry(tmp_path: Path) -> None:
    """D141's operator note in code: no campaign starts on a spec whose vector is unresolved.

    The specimen is the real FROZEN_v4 tree with ``generator.fitted_vector`` resolved away (a
    tmp_path copy): the leaf exists as a *parameter* first, then is replaced by an unresolved node,
    which is exactly the pre-C5 state.
    """
    tree = json.loads(json.dumps(load_search_spec(SPEC_PATH).tree, default=str))
    tree["generator"]["fitted_vector"] = {
        "unresolved": True,
        "source": "PD45 (frozen by the controller 2026-10-11, user review pending)",
        "note": "the pre-C5 state, rebuilt in tmp_path for the refusal test",
    }
    import yaml

    text = yaml.safe_dump(tree, sort_keys=True)
    spec = parse_search_spec(text)
    with pytest.raises(CampaignError) as exc_info:
        require_fitted_generator(spec)
    assert exc_info.value.code is CampaignRefusal.GENERATOR_NOT_FITTED
    # the filled leaf passes, and so does a spec carrying the whole block
    require_fitted_generator(load_search_spec(SPEC_PATH))
    # a malformed block refuses too (never a silent partial fit)
    tree["generator"]["fitted_vector"] = {
        "value": "not-the-declared-block",
        "source": "PD45 (frozen by the controller 2026-10-11, user review pending)",
    }
    with pytest.raises(CampaignError) as exc_info:
        require_fitted_generator(parse_search_spec(yaml.safe_dump(tree, sort_keys=True)))
    assert exc_info.value.code is CampaignRefusal.GENERATOR_NOT_FITTED


def test_the_spec_rejects_a_fitted_vector_without_the_zero_mean_item() -> None:
    """The one item the gate requires is PD45's exact statement, not decoration."""
    tree = json.loads(json.dumps(load_search_spec(SPEC_PATH).tree, default=str))
    items = [
        item
        for item in tree["generator"]["fitted_vector"]["value"]
        if "zero_conditional" not in item
    ]
    tree["generator"]["fitted_vector"]["value"] = items
    import yaml

    spec = parse_search_spec(yaml.safe_dump(tree, sort_keys=True))
    with pytest.raises(CampaignError) as exc_info:
        require_fitted_generator(spec)
    assert exc_info.value.code is CampaignRefusal.GENERATOR_NOT_FITTED


def test_the_report_file_and_its_self_digest_are_consistent() -> None:
    """The written JSON parses and its declared self-digest is its own content's."""
    text = REPORT_PATH.read_text(encoding="utf-8")
    report = json.loads(text)
    assert report_self_digest(report) == report["generator_fitted_vector"]["fit_report_sha256"]
    assert "NaN" not in text
    assert "Infinity" not in text
