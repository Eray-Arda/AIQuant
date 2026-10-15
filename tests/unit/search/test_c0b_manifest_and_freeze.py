"""C0b drawer + orchestration: the manifest identity, the dry run and the spec flip on copies.

Covers ``specs/c0b_design.md`` §3/§6: ``certification_manifest.py`` over C6's own readers, the
collected refusals of ``c0b.measure``, the enumerated fill set (C0b-12) and the three stages on
``tmp_path`` copies with synthetic report/freeze inputs. **No test here writes the real
``specs/search_spec.yaml`` or a real artifact** (phase 1 writes nothing real, C0b-14): the freeze
end-to-end runs on a copy inside ``tmp_path``, with the real committed PB1 matrix as the lock's
input and a synthetic PB5 report as MERNE's.
"""

from __future__ import annotations

import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest
from c0b_support import (
    REAL_MATRIX,
    encoded_item,
    freeze_document,
    real_spec_text,
    synth_report_document,
    write_json,
)

from aiquant.campaigns import runner as campaign_runner
from aiquant.campaigns import seeds as campaign_seeds
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.phases import _merne_value
from aiquant.search import c0b, c0b_cli, spec_cli
from aiquant.search.certification_manifest import (
    IDENTITY_LEAF_PATHS,
    CertificationManifestError,
    _verify_draw_matches_text,
    draw_certification_manifest,
    draw_procedure_text,
    identity_fills,
    require_round_trip,
)
from aiquant.search.spec import (
    FROZEN_STATUS,
    load_search_spec,
    parse_search_spec,
    require_frozen,
)
from aiquant.search.spec_fill import apply_fills, leaf_bodies

MANIFEST_ID = "SEED-SYNTH-0001"
MANIFEST_FROZEN_AT = "2026-01-01T00:00:00Z"
ENUMERATED_PATHS = (
    "metadata.status",
    "metadata.c0a_draft_scope",
    "partition.first_discovery_date",
    "partition.market_data_cutoff",
    "partition.coverage_digest",
    "merne.measured_daily_cost_drag",
    "merne.merne_value",
    "seeds.certification_draw_procedure",
    "seeds.certification_manifest_id",
    "seeds.certification_manifest_frozen_at",
    "seeds.certification_manifest_sha256",
    "unresolved.c0b_measured_blocks",
)
SEEDS_INSERTED = ENUMERATED_PATHS[7:11]


def _draft_copy(tmp_path: Path) -> Path:
    """A copy of the real DRAFT spec (the freeze's input in every copy-based test)."""
    path = tmp_path / "spec_copy.yaml"
    path.write_text(real_spec_text(), encoding="utf-8")
    return path


def _provisional_spec(tmp_path: Path) -> Path:
    """A copy of the real spec with the draw procedure filled (the direct drawer's precondition)."""
    from c0b_support import provisional_spec_text

    shape = campaign_seeds.seed_blocks_from_spec(load_search_spec(Path("specs/search_spec.yaml")))
    text = provisional_spec_text(procedure=draw_procedure_text(shape))
    path = tmp_path / "spec_provisional.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def _synthetic_pb5(tmp_path: Path, **overrides: object) -> tuple[Path, Path]:
    """A PB5 report/freeze pair whose days lie inside the real locked discovery window."""
    report = write_json(
        tmp_path / "baselines.json",
        synth_report_document(**overrides),  # type: ignore[arg-type]
    )
    freeze = write_json(tmp_path / "baseline_freeze.json", freeze_document())
    return report, freeze


def _complete_measurement(tmp_path: Path, **overrides: object) -> c0b.C0bMeasurement:
    """A complete phase-1 rehearsal: the real matrix's lock, a synthetic MERNE, a drawn manifest."""
    report, freeze = _synthetic_pb5(tmp_path, **overrides)
    measurement = c0b.measure(
        spec_path=_draft_copy(tmp_path),
        matrix_path=REAL_MATRIX,
        report_path=report,
        freeze_path=freeze,
        manifest_id=MANIFEST_ID,
        manifest_frozen_at=MANIFEST_FROZEN_AT,
    )
    assert measurement.complete, measurement.refusals
    return measurement


# -------------------------------------------------------------------------------- the drawer
def test_the_draft_spec_has_no_draw_procedure() -> None:
    spec = load_search_spec(Path("specs/search_spec.yaml"))
    with pytest.raises(CampaignError) as exc_info:
        draw_certification_manifest(spec, manifest_id=MANIFEST_ID, frozen_at=MANIFEST_FROZEN_AT)
    assert exc_info.value.code is CampaignRefusal.DRAW_PROCEDURE_MISSING
    assert "seeds.certification_draw_procedure" in str(exc_info.value)


def test_the_drawer_reuses_c6s_shape_and_identity(tmp_path: Path) -> None:
    spec = load_search_spec(_provisional_spec(tmp_path))
    drawn = draw_certification_manifest(spec, manifest_id=MANIFEST_ID, frozen_at=MANIFEST_FROZEN_AT)
    shape = campaign_seeds.seed_blocks_from_spec(spec)
    assert drawn.shape == shape
    assert drawn.manifest.manifest_id == MANIFEST_ID
    assert drawn.manifest.frozen_at == MANIFEST_FROZEN_AT
    assert drawn.identity.sha256 == drawn.manifest.sha256()
    # the blocks are the declared progressions (design C0b-10): 4 designs x (20 + 100)
    calibration = drawn.manifest.block("calibration", shape.designs[0])
    certification = drawn.manifest.block("certification", shape.designs[0])
    assert (calibration.first, calibration.count, calibration.step) == (100000, 20, 1)
    assert (certification.first, certification.count, certification.step) == (200000, 100, 1)
    # the identity fills are exactly C6's three pinned paths
    assert tuple(identity_fills(drawn)) == IDENTITY_LEAF_PATHS
    assert identity_fills(drawn)["seeds.certification_manifest_sha256"] == drawn.identity.sha256


def test_the_identity_inputs_are_required() -> None:
    spec = load_search_spec(Path("specs/search_spec.yaml"))
    with pytest.raises(CertificationManifestError):
        draw_certification_manifest(spec, manifest_id="", frozen_at=MANIFEST_FROZEN_AT)
    with pytest.raises(CertificationManifestError):
        draw_certification_manifest(spec, manifest_id=MANIFEST_ID, frozen_at="  ")


def test_a_drifted_draw_refuses(tmp_path: Path) -> None:
    """The declared procedure text's progressions must be what C6 actually draws."""
    spec = load_search_spec(_provisional_spec(tmp_path))
    drawn = draw_certification_manifest(spec, manifest_id=MANIFEST_ID, frozen_at=MANIFEST_FROZEN_AT)
    document = dict(drawn.manifest.to_mapping())
    blocks = json.loads(json.dumps(document["blocks"]))
    blocks["certification"][drawn.shape.designs[0]][0] += 1  # a drifted first seed
    document["blocks"] = blocks
    drifted = campaign_seeds.from_mapping(document)
    with pytest.raises(CertificationManifestError, match="declared progression"):
        _verify_draw_matches_text(drifted, drawn.shape)


# ------------------------------------------------------------------------------- the measure
def test_the_real_measurement_collects_the_phase1_refusals() -> None:
    measurement = c0b.measure()
    assert measurement.lock is not None
    assert measurement.lock.first_discovery_date.isoformat() == "2020-01-01"
    assert measurement.lock.market_data_cutoff.isoformat() == "2026-09-30"
    assert measurement.merne is None
    assert measurement.manifest is None
    codes = [code for code, _ in measurement.refusals]
    assert "REPORT_MISSING" in codes  # the PB5 report does not exist before phase 2
    assert "MANIFEST_IDENTITY_NOT_DECLARED" in codes
    assert measurement.complete is False
    body = measurement.as_mapping()
    assert body["complete"] is False
    assert body["partition_lock"]["first_discovery_date"] == "2020-01-01"


def test_the_real_measurement_draws_the_manifest_through_the_provisional_route() -> None:
    """C0b-11: the drawer fills the procedure into a provisional copy, then draws (the real spec
    has no procedure yet, so the only phase-1 refusal left is the missing PB5 report)."""
    measurement = c0b.measure(manifest_id=MANIFEST_ID, manifest_frozen_at=MANIFEST_FROZEN_AT)
    codes = [code for code, _ in measurement.refusals]
    assert codes == ["REPORT_MISSING"]
    assert measurement.manifest is not None
    assert measurement.manifest.identity.manifest_id == MANIFEST_ID
    assert measurement.manifest.identity.frozen_at == MANIFEST_FROZEN_AT
    # the drawn manifest's blocks are the spec's declared shape (4 designs x 20 + 100)
    shape = measurement.manifest.shape
    assert len(shape.designs) == 4
    assert measurement.manifest.manifest.block("certification", shape.designs[0]).count == 100
    # the real DRAFT spec's own draw-procedure leaf is still absent (nothing was written)
    spec = load_search_spec(Path("specs/search_spec.yaml"))
    with pytest.raises(KeyError):
        spec.value("seeds.certification_draw_procedure")


def test_the_real_measurement_is_deterministic() -> None:
    assert c0b.measure().as_mapping() == c0b.measure().as_mapping()


def test_an_incomplete_measurement_refuses_the_fills_and_artifacts() -> None:
    measurement = c0b.measure()
    with pytest.raises(c0b.C0bError) as exc_info:
        c0b.spec_fills(measurement)
    assert exc_info.value.code is c0b.C0bRefusal.MEASUREMENT_INCOMPLETE
    with pytest.raises(c0b.C0bError):
        c0b.artifact_mappings(measurement)
    with pytest.raises(c0b.C0bError):
        c0b.write_artifacts(measurement, out_dir="unused")
    with pytest.raises(c0b.C0bError):
        c0b.plan_freeze(measurement)


# ---------------------------------------------------------------------- the enumerated fill set
def test_the_enumerated_fill_set_is_exactly_the_designs_set(tmp_path: Path) -> None:
    measurement = _complete_measurement(tmp_path)
    fills = c0b.spec_fills(measurement)
    assert tuple(fill.path for fill in fills) == ENUMERATED_PATHS
    # the four seeds leaves are appended after the seeds section / after each other, in order
    anchors = tuple(fill.insert_after for fill in fills if fill.insert_after is not None)
    assert anchors == (
        "seeds",
        "seeds.certification_draw_procedure",
        "seeds.certification_manifest_id",
        "seeds.certification_manifest_frozen_at",
    )
    # the measured values flow into the leaves verbatim
    values = {fill.path: fill.value for fill in fills}
    assert values["partition.first_discovery_date"] == "2020-01-01"
    assert values["partition.market_data_cutoff"] == "2026-09-30"
    assert values["partition.coverage_digest"] == measurement.lock.matrix_sha256  # type: ignore[union-attr]
    # the MERNE window here is the real lock's discovery region (2020-01-01..2023-12-31), so all
    # five synthetic days count: drag 23/5000, MERNE 23/2500
    assert values["merne.measured_daily_cost_drag"] == "23/5000"
    assert values["merne.merne_value"] == "23/2500"
    assert values["seeds.certification_manifest_sha256"] == measurement.manifest.identity.sha256  # type: ignore[union-attr]
    assert values["metadata.status"] == FROZEN_STATUS
    # no filled note carries the C0B-MEASURED marker any more (it marks unfilled blocks)
    assert all("C0B-MEASURED" not in (fill.note or "") for fill in fills)


def test_the_merne_note_carries_the_precision_provenance(tmp_path: Path) -> None:
    """C0b-18: the frozen drag leaf states whether its inputs were exact or rounded readings."""
    exact_measurement = _complete_measurement(tmp_path)
    exact_note = spec_note(
        c0b.plan_freeze(exact_measurement, spec_path=exact_measurement.spec_path)
    )
    assert "Precision: every one of the" in exact_note
    assert "published exactly" in exact_note
    # a rounded (encoded) contributing item switches the clause to the declared approximation
    rounded_dir = tmp_path / "rounded"
    rounded_dir.mkdir()
    rounded = _complete_measurement(
        rounded_dir, funding=["10", "-20", encoded_item(Fraction(1, 3)), "0", "40"]
    )
    rounded_note = spec_note(c0b.plan_freeze(rounded, spec_path=rounded.spec_path))
    assert "15-significant-digit renderings" in rounded_note
    assert "used as published" in rounded_note
    assert "15-significant-digit renderings" not in exact_note


def spec_note(plan: c0b.FreezePlan) -> str:
    """The ``merne.measured_daily_cost_drag`` note of a planned flip."""
    tree = parse_search_spec(plan.filled_text).tree
    return str(tree["merne"]["measured_daily_cost_drag"]["note"])


# -------------------------------------------------------------------------- the freeze (copies)
def test_the_flip_on_a_copy_lands_frozen_and_passes_c6s_readers(tmp_path: Path) -> None:
    measurement = _complete_measurement(tmp_path)
    spec_path = measurement.spec_path
    plan = c0b.plan_freeze(measurement, spec_path=spec_path)
    assert plan.before_sha256 != plan.after_sha256
    assert len(plan.fills) == len(ENUMERATED_PATHS)
    c0b.apply_freeze(plan)
    spec = c0b.validate_frozen_spec(plan)  # load_frozen + C6's identity round trip
    assert spec.sha256 == plan.after_sha256
    assert spec.value("metadata.status") == FROZEN_STATUS
    require_frozen(spec)
    # the C6 refusals C0b discharges are gone: the partition is locked, MERNE is frozen and the
    # manifest identity is pinned (C6's own readers)
    campaign_runner.require_locked_partition(spec)
    assert _merne_value(spec) == Fraction(spec.value("merne.merne_value"))
    assert str(_merne_value(spec)) == "23/2500"
    identity = campaign_seeds.frozen_manifest_identity(spec)
    assert identity.manifest_id == MANIFEST_ID
    assert identity.sha256 == measurement.manifest.identity.sha256  # type: ignore[union-attr]
    assert require_round_trip(spec).sha256 == identity.sha256
    # the loader refuses nothing: the DRAFT/E refusals are historical
    assert spec.value("merne.measured_daily_cost_drag") == "23/5000"
    assert spec.value("partition.first_discovery_date") == "2020-01-01"


def test_the_flip_is_deterministic_on_copies(tmp_path: Path) -> None:
    first_dir = tmp_path / "one"
    second_dir = tmp_path / "two"
    first_dir.mkdir()
    second_dir.mkdir()
    first = _complete_measurement(first_dir)
    second = _complete_measurement(second_dir)
    first_plan = c0b.plan_freeze(first, spec_path=first.spec_path)
    second_plan = c0b.plan_freeze(second, spec_path=second.spec_path)
    assert first_plan.filled_text == second_plan.filled_text
    assert first_plan.after_sha256 == second_plan.after_sha256
    # and applying the same plan twice can never drift (the fill tool is pure)
    assert apply_fills(real_spec_text(), first_plan.fills) == apply_fills(
        real_spec_text(), second_plan.fills
    )


def test_an_already_frozen_copy_refuses_the_flip(tmp_path: Path) -> None:
    measurement = _complete_measurement(tmp_path)
    plan = c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    c0b.apply_freeze(plan)
    with pytest.raises(c0b.C0bError) as exc_info:
        c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    assert exc_info.value.code is c0b.C0bRefusal.SPEC_ALREADY_FROZEN


def test_the_spec_cli_accepts_the_frozen_copy(tmp_path: Path) -> None:
    """The ``make search-spec --require-frozen`` acceptance on the flipped copy."""
    measurement = _complete_measurement(tmp_path)
    plan = c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    c0b.apply_freeze(plan)
    assert spec_cli.main(["--spec", measurement.spec_path, "--require-frozen"]) == 0


def test_a_pinned_manifest_that_disagrees_refuses(tmp_path: Path) -> None:
    measurement = _complete_measurement(tmp_path)
    fills = c0b.spec_fills(measurement)
    drifted = tuple(
        replace(fill, value="0" * 64)
        if fill.path == "seeds.certification_manifest_sha256"
        else fill
        for fill in fills
    )
    text = apply_fills(Path(measurement.spec_path).read_text(encoding="utf-8"), drifted)
    spec = parse_search_spec(text)
    with pytest.raises(CampaignError) as exc_info:
        require_round_trip(spec)
    assert exc_info.value.code is CampaignRefusal.SEED_MANIFEST_MISMATCH


def test_a_frozen_copy_without_the_pinned_identity_refuses(tmp_path: Path) -> None:
    measurement = _complete_measurement(tmp_path)
    plan = c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    kept = tuple(
        fill
        for fill in plan.fills
        if fill.path not in set(IDENTITY_LEAF_PATHS) | {"seeds.certification_draw_procedure"}
    )
    spec = parse_search_spec(apply_fills(Path(measurement.spec_path).read_text(), kept))
    with pytest.raises(CampaignError) as exc_info:
        campaign_seeds.frozen_manifest_identity(spec)
    assert exc_info.value.code is CampaignRefusal.MANIFEST_NOT_FROZEN


# ------------------------------------------------------------------------------- the artifacts
def test_the_artifacts_are_written_deterministically(tmp_path: Path) -> None:
    measurement = _complete_measurement(tmp_path)
    out_dir = tmp_path / "out"
    written = c0b.write_artifacts(measurement, out_dir=out_dir)
    assert {path.name for path in written} == set(c0b.ARTIFACT_FILES)
    first = {path.name: path.read_bytes() for path in written}
    c0b.write_artifacts(measurement, out_dir=out_dir)
    second = {name: (out_dir / name).read_bytes() for name in first}
    assert first == second
    manifest = json.loads(first["manifest.json"])
    assert manifest["schema"] == "c0b_manifest_v1"
    assert manifest["spec"]["sha256_before"] == measurement.spec_sha256
    assert manifest["spec"]["sha256_after"] is None  # the write stage writes no spec
    assert manifest["partition_lock"]["coverage_digest"] == measurement.lock.matrix_sha256  # type: ignore[union-attr]
    assert manifest["merne"]["merne_value"] == "23/2500"
    assert manifest["seed_manifest"]["sha256"] == measurement.manifest.identity.sha256  # type: ignore[union-attr]
    lock_body = json.loads(first["partition_lock.json"])
    assert lock_body["months"][0]["month"] == "2020-01"
    assert lock_body["regions"][0]["name"] == "discovery"
    assert "# MERNE (C0b; PD46" in first["merne.md"].decode("utf-8")
    assert "# The measured partition lock" in first["partition_lock.md"].decode("utf-8")


def test_the_freeze_stage_records_the_after_hash(tmp_path: Path) -> None:
    measurement = _complete_measurement(tmp_path)
    plan = c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    c0b.write_artifacts(measurement, out_dir=tmp_path / "out", spec_sha256_after=plan.after_sha256)
    manifest = json.loads((tmp_path / "out" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["spec"]["sha256_after"] == plan.after_sha256
    assert manifest["spec"]["status_after"] == FROZEN_STATUS


def test_the_fill_tool_touches_no_comment_of_the_real_spec(tmp_path: Path) -> None:
    """The flip's byte-preservation, on the real text with the real generated fills."""
    measurement = _complete_measurement(tmp_path)
    plan = c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    before = Path(measurement.spec_path).read_text(encoding="utf-8")
    after = plan.filled_text
    commented = [line for line in before.split("\n") if line.strip().startswith("#")]
    assert commented, "the real spec carries comments"
    # every comment survives verbatim and in the same order
    after_comments = [line for line in after.split("\n") if line.strip().startswith("#")]
    assert after_comments == commented
    # the C0B-FROZEN reservation comment still introduces the (now filled) seed leaves
    assert any("C0B-FROZEN" in line for line in after_comments)
    # and the four new leaves exist below it
    bodies = leaf_bodies(after)
    assert all(path in bodies for path in SEEDS_INSERTED)


# -------------------------------------------------------------------------------------- CLI
def test_the_cli_measure_exits_two_with_the_refusals(monkeypatch: pytest.MonkeyPatch) -> None:
    assert c0b_cli.main(["--phase", "measure"]) == c0b_cli.EXIT_REFUSED
    assert c0b_cli.main(["--phase", "write"]) == c0b_cli.EXIT_REFUSED
    with pytest.raises(SystemExit) as exc_info:
        c0b_cli.main(["--phase", "unknown"])
    assert exc_info.value.code == 2


def test_the_cli_measures_the_real_inputs_without_writing(tmp_path: Path) -> None:
    assert c0b_cli.main(["--phase", "measure", "--json"]) == c0b_cli.EXIT_REFUSED


def test_the_cli_freezes_a_copy_end_to_end(tmp_path: Path) -> None:
    measurement = _complete_measurement(tmp_path)
    report = Path(measurement.merne.report_path)  # type: ignore[union-attr]
    freeze = Path(measurement.merne.freeze_path)  # type: ignore[union-attr]
    out_dir = tmp_path / "out"
    code = c0b_cli.main(
        [
            "--phase",
            "freeze",
            "--spec",
            measurement.spec_path,
            "--matrix",
            str(REAL_MATRIX),
            "--report",
            str(report),
            "--freeze-manifest",
            str(freeze),
            "--out-dir",
            str(out_dir),
            "--manifest-id",
            MANIFEST_ID,
            "--manifest-frozen-at",
            MANIFEST_FROZEN_AT,
        ]
    )
    assert code == c0b_cli.EXIT_OK
    frozen = load_search_spec(measurement.spec_path)
    require_frozen(frozen)
    assert (out_dir / "manifest.json").is_file()
    assert (out_dir / "partition_lock.json").is_file()
    assert (out_dir / "merne.json").is_file()


def test_the_cli_refuses_a_missing_spec(tmp_path: Path) -> None:
    code = c0b_cli.main(["--phase", "measure", "--spec", str(tmp_path / "absent.yaml")])
    assert code == c0b_cli.EXIT_REFUSED
