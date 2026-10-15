"""C0b drawer + orchestration: the manifest identity, the dry run and the spec flip on copies.

Covers ``specs/c0b_design.md`` §3/§6: ``certification_manifest.py`` over C6's own readers, the
collected refusals of ``c0b.measure``, the enumerated fill set (C0b-12) and the three stages on
``tmp_path`` copies with synthetic report/freeze inputs.

Since the phase-2 freeze (D138's baselines) ``specs/search_spec.yaml`` has been frozen, and C5
re-issued it after the phase-2 record (today ``FROZEN_v4``): the flip's own tests run on the
**recorded pre-flip DRAFT** text (``c0b_support.draft_spec_text``, whose hashes are asserted
against the committed manifest), and the real-input tests assert the frozen state: the pins
reproduce a fresh draw, and replaying the flip on a copy of the recorded draft reproduces the
committed spec byte for byte. **No test here writes the real
``specs/search_spec.yaml``, the real ``reports/gate_c/c0b`` artifacts or anything else outside
``tmp_path``** — the committed artifacts are read and compared, never rewritten.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import date
from fractions import Fraction
from pathlib import Path

import pytest
from c0b_support import (
    C0B_ARTIFACTS,
    REAL_MATRIX,
    REPO,
    draft_spec_text,
    encoded_item,
    freeze_document,
    frozen_v1_spec_text,
    real_spec_text,
    synth_report_document,
    write_json,
)

from aiquant.campaigns import runner as campaign_runner
from aiquant.campaigns import seeds as campaign_seeds
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.phases import _merne_value
from aiquant.search import c0b, c0b_cli, spec_cli
from aiquant.search.c0b import C0B_FROZEN_STATUS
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
    SearchSpecNotFrozenError,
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
    """A copy of the **recorded pre-flip DRAFT** text (the flip's input, C0b-19's staleness key).

    The real ``specs/search_spec.yaml`` has been frozen (and re-issued) since phase 2, so the
    flip's own tests run on the flip's input of record (``c0b_support.draft_spec_text``); its
    hashes are asserted against ``reports/gate_c/c0b/manifest.json`` by
    ``test_the_recorded_draft_is_the_flips_input``.
    """
    path = tmp_path / "spec_copy.yaml"
    path.write_text(draft_spec_text(), encoding="utf-8")
    return path


def _provisional_spec(tmp_path: Path) -> Path:
    """A copy of the DRAFT text with the draw procedure filled (the unflipped spec's draw)."""
    from c0b_support import provisional_spec_text

    shape = campaign_seeds.seed_blocks_from_spec(parse_search_spec(draft_spec_text()))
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
def test_the_draft_text_has_no_draw_procedure_and_the_frozen_spec_has_one() -> None:
    """The flip's input carries no procedure (the C6-A3 refusal); the frozen result carries it."""
    draft = parse_search_spec(draft_spec_text())
    with pytest.raises(CampaignError) as exc_info:
        draw_certification_manifest(draft, manifest_id=MANIFEST_ID, frozen_at=MANIFEST_FROZEN_AT)
    assert exc_info.value.code is CampaignRefusal.DRAW_PROCEDURE_MISSING
    assert "seeds.certification_draw_procedure" in str(exc_info.value)
    frozen = load_search_spec(REPO / "specs" / "search_spec.yaml")
    assert str(frozen.value("seeds.certification_draw_procedure")).startswith(
        "disjoint_arithmetic_progressions_separated_by_100000"
    )
    assert (
        draw_certification_manifest(
            frozen, manifest_id=MANIFEST_ID, frozen_at=MANIFEST_FROZEN_AT
        ).identity.manifest_id
        == MANIFEST_ID
    )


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
def test_the_real_measurement_measures_every_block_and_refuses_only_the_identity() -> None:
    """The real inputs: the lock measures, MERNE measures from the frozen report (D138), and the
    only refusal left is the undeclared certification-manifest identity (C6-R13)."""
    measurement = c0b.measure()
    assert measurement.lock is not None
    assert measurement.lock.first_discovery_date.isoformat() == "2020-01-01"
    assert measurement.lock.market_data_cutoff.isoformat() == "2026-09-30"
    merne = measurement.merne
    assert merne is not None, "the frozen PB5 report + freeze (D138) make MERNE measurable"
    assert merne.report_path == "reports/pb5/baselines.json"
    assert merne.freeze_path == "reports/pb5/baseline_freeze.json"
    assert (
        merne.report_sha256 == hashlib.sha256((REPO / merne.report_path).read_bytes()).hexdigest()
    )
    assert (
        merne.freeze_sha256 == hashlib.sha256((REPO / merne.freeze_path).read_bytes()).hexdigest()
    )
    assert merne.discovery_first_day == measurement.lock.first_discovery_date
    assert merne.discovery_last_day.isoformat() == "2023-12-31"
    # PD46: MERNE is 2 x the measured daily cost drag of the frozen region at 1x costs
    assert merne.merne_value == 2 * merne.drag.drag_daily
    assert measurement.manifest is None
    codes = [code for code, _ in measurement.refusals]
    assert codes == ["MANIFEST_IDENTITY_NOT_DECLARED"]
    assert measurement.complete is False
    body = measurement.as_mapping()
    assert body["complete"] is False
    assert body["partition_lock"]["first_discovery_date"] == "2020-01-01"


def test_the_real_measurement_draws_from_the_frozen_procedure_and_reproduces_the_pins() -> None:
    """C0b-11's drawer on the frozen spec: the procedure leaf is read directly (no provisional
    copy), and a fresh draw reproduces the four pins the flip wrote — the record's own check."""
    spec = load_search_spec(REPO / "specs" / "search_spec.yaml")
    pinned_id = str(spec.value("seeds.certification_manifest_id"))
    pinned_at = str(spec.value("seeds.certification_manifest_frozen_at"))
    pinned_sha = str(spec.value("seeds.certification_manifest_sha256"))
    measurement = c0b.measure(manifest_id=pinned_id, manifest_frozen_at=pinned_at)
    assert [code for code, _ in measurement.refusals] == []
    assert measurement.complete is True
    assert measurement.merne is not None
    assert measurement.merne.merne_value == 2 * measurement.merne.drag.drag_daily
    drawn = measurement.manifest
    assert drawn is not None
    assert (drawn.identity.manifest_id, drawn.identity.frozen_at) == (pinned_id, pinned_at)
    # the identity leaf the flip pinned is exactly what this code draws today
    assert drawn.identity.sha256 == pinned_sha
    assert drawn.manifest.sha256() == pinned_sha
    # the declared procedure leaf is this code's own rendering of the spec's shape (the flip's
    # recipe), and the drawn blocks are that shape's declared progressions
    shape = campaign_seeds.seed_blocks_from_spec(spec)
    assert drawn.shape == shape
    assert len(shape.designs) == 4
    assert spec.value("seeds.certification_draw_procedure") == draw_procedure_text(shape)
    calibration = drawn.manifest.block("calibration", shape.designs[0])
    certification = drawn.manifest.block("certification", shape.designs[0])
    assert (calibration.first, calibration.count, calibration.step) == (100000, 20, 1)
    assert (certification.first, certification.count, certification.step) == (200000, 100, 1)
    # the committed artifact carries this very manifest (the pins, not a re-rendering)
    committed = json.loads((C0B_ARTIFACTS / "manifest.json").read_text(encoding="utf-8"))
    assert committed["seed_manifest"] == {
        "manifest_id": pinned_id,
        "frozen_at": pinned_at,
        "sha256": pinned_sha,
        "canonical_json": drawn.manifest.canonical_json(),
    }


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
    assert values["metadata.status"] == C0B_FROZEN_STATUS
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


def test_the_discovery_region_end_is_the_frozen_partition_not_the_cutoff(tmp_path: Path) -> None:
    """The MERNE window's END is ``partition.discovery_end``, never the market-data cutoff.

    The mutation ``discovery_last_day=lock.market_data_cutoff`` (2026-09-30 instead of
    2023-12-31) must fail: the artifact's region end and its calendar-day count both name the
    frozen partition's own end, and the covered-day count stays the series' own.
    """
    measurement = _complete_measurement(tmp_path)
    body = measurement.as_mapping()
    merne_body = body["merne"]
    assert merne_body["discovery_region"] == {
        "first_day": "2020-01-01",
        "last_day": "2023-12-31",  # the frozen discovery end, NOT the 2026-09-30 cutoff
    }
    drag = merne_body["drag"]
    assert drag["region_days"] == (date(2023, 12, 31) - date(2020, 1, 1)).days + 1 == 1461
    assert drag["last_day"] == "2020-01-05"  # the synthetic series' own last covered day
    assert drag["days_covered"] == 5
    # and the same wiring through the module object (not only the rendered body)
    assert measurement.merne.discovery_last_day == date(2023, 12, 31)  # type: ignore[union-attr]
    assert measurement.merne.drag.region_days == 1461  # type: ignore[union-attr]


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
    assert spec.value("metadata.status") == C0B_FROZEN_STATUS
    # the copy is C0b's recorded status; the loader's campaign gate requires the current
    # frozen status (FROZEN_v4 since C5's sign-mix re-issue)
    with pytest.raises(SearchSpecNotFrozenError, match="superseded"):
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
    assert apply_fills(draft_spec_text(), first_plan.fills) == apply_fills(
        draft_spec_text(), second_plan.fills
    )


def test_a_concurrently_edited_spec_refuses_the_flip(tmp_path: Path) -> None:
    """The staleness probe: the flip never writes the pins of a text it did not measure.

    Two drifts are refused: a byte change the canonical hash cannot see (the probe's appended
    comment) and a semantic change of a leaf (the canonical hash moves).
    """
    measurement = _complete_measurement(tmp_path)
    spec_path = Path(measurement.spec_path)
    original = spec_path.read_text(encoding="utf-8")
    spec_path.write_text(
        original + "\n# a concurrent edit after the measurement\n", encoding="utf-8"
    )
    with pytest.raises(c0b.C0bError) as exc_info:
        c0b.plan_freeze(measurement, spec_path=spec_path)
    assert exc_info.value.code is c0b.C0bRefusal.SPEC_DRIFT
    assert "bytes changed since the measurement" in str(exc_info.value)
    assert "# a concurrent edit" in spec_path.read_text(encoding="utf-8")  # untouched
    # a semantic edit (a leaf value) moves the canonical hash and refuses on that check
    spec_path.write_text(
        original.replace("  spec_version:\n    value: 1", "  spec_version:\n    value: 2", 1),
        encoding="utf-8",
    )
    with pytest.raises(c0b.C0bError) as exc_info:
        c0b.plan_freeze(measurement, spec_path=spec_path)
    assert exc_info.value.code is c0b.C0bRefusal.SPEC_DRIFT
    assert "not the hash the measurement was made from" in str(exc_info.value)


def test_a_failed_stage_leaves_no_pending_file_and_no_flip(tmp_path: Path) -> None:
    """The staged flip is verified before it replaces the spec and clean up after itself."""
    measurement = _complete_measurement(tmp_path)
    spec_path = Path(measurement.spec_path)
    plan = c0b.plan_freeze(measurement, spec_path=spec_path)
    broken = replace(plan, after_sha256="0" * 64)  # the staged text cannot reproduce this hash
    with pytest.raises(c0b.C0bError) as exc_info:
        c0b.apply_freeze(broken)
    assert exc_info.value.code is c0b.C0bRefusal.STAGED_SPEC_INVALID
    assert not list(spec_path.parent.glob("*.c0b-pending"))
    assert parse_search_spec(spec_path.read_text(encoding="utf-8")).value("metadata.status") == (
        "DRAFT_v1"
    )  # the real spec was never replaced


def test_the_artifact_manifest_names_the_text_that_was_flipped(tmp_path: Path) -> None:
    """The freeze stage records its own plan's before/after hashes (never a later text's)."""
    measurement = _complete_measurement(tmp_path)
    out_dir = tmp_path / "out"
    flipped_from = Path(measurement.spec_path).read_text(encoding="utf-8")
    code = c0b_cli.main(
        [
            "--phase",
            "freeze",
            "--spec",
            measurement.spec_path,
            "--matrix",
            str(REAL_MATRIX),
            "--report",
            measurement.merne.report_path,  # type: ignore[union-attr]
            "--freeze-manifest",
            measurement.merne.freeze_path,  # type: ignore[union-attr]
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
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["spec"]["sha256_after"] == frozen.sha256
    assert manifest["spec"]["status_after"] == C0B_FROZEN_STATUS
    # the before-hash names the DRAFT bytes that were actually replaced, and the canonical hash
    # of the tree the measured values came from rides beside it
    assert manifest["spec"]["sha256_before"] != frozen.sha256
    assert (
        manifest["spec"]["sha256_before"]
        == hashlib.sha256(flipped_from.encode("utf-8")).hexdigest()
    )
    assert manifest["spec"]["sha256_before_canonical"] == parse_search_spec(flipped_from).sha256
    # and the copy was made of the recorded DRAFT text — the same bytes the real flip consumed
    assert flipped_from == draft_spec_text()


def test_a_post_flip_rewrite_that_contradicts_the_frozen_leaves_refuses(tmp_path: Path) -> None:
    """The post-flip probe: regenerated baselines can never publish evidence against the record."""
    measurement = _complete_measurement(tmp_path)
    out_dir = tmp_path / "out"
    assert (
        c0b_cli.main(
            [
                "--phase",
                "freeze",
                "--spec",
                measurement.spec_path,
                "--matrix",
                str(REAL_MATRIX),
                "--report",
                measurement.merne.report_path,  # type: ignore[union-attr]
                "--freeze-manifest",
                measurement.merne.freeze_path,  # type: ignore[union-attr]
                "--out-dir",
                str(out_dir),
                "--manifest-id",
                MANIFEST_ID,
                "--manifest-frozen-at",
                MANIFEST_FROZEN_AT,
            ]
        )
        == c0b_cli.EXIT_OK
    )
    frozen = load_search_spec(measurement.spec_path)
    assert frozen.value("merne.merne_value") == "23/2500"
    # the PB5 report is regenerated with different numbers (a re-run of the baselines job)
    write_json(
        Path(measurement.merne.report_path),  # type: ignore[union-attr]
        synth_report_document(no_cost=["0.02", "0.02", "0.02", "0.01", "0.05"]),
    )
    report_path = measurement.merne.report_path  # type: ignore[union-attr]
    freeze_path = measurement.merne.freeze_path  # type: ignore[union-attr]
    code = c0b_cli.main(
        [
            "--phase",
            "write",
            "--spec",
            measurement.spec_path,
            "--matrix",
            str(REAL_MATRIX),
            "--report",
            report_path,
            "--freeze-manifest",
            freeze_path,
            "--out-dir",
            str(out_dir),
            "--manifest-id",
            MANIFEST_ID,
            "--manifest-frozen-at",
            MANIFEST_FROZEN_AT,
        ]
    )
    assert code == c0b_cli.EXIT_REFUSED
    # the artifact on disk still carries the frozen measurement, never the contradicting one
    merne_body = json.loads((out_dir / "merne.json").read_text(encoding="utf-8"))
    assert merne_body["merne_value"] == frozen.value("merne.merne_value")


def test_a_post_flip_write_of_the_same_measurement_passes(tmp_path: Path) -> None:
    """The recovery path: re-running --phase write after a successful flip is consistent."""
    measurement = _complete_measurement(tmp_path)
    plan = c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    c0b.apply_freeze(plan)
    frozen = load_search_spec(measurement.spec_path)
    re_measured = c0b.measure(
        spec_path=measurement.spec_path,
        matrix_path=REAL_MATRIX,
        report_path=measurement.merne.report_path,  # type: ignore[union-attr]
        freeze_path=measurement.merne.freeze_path,  # type: ignore[union-attr]
        manifest_id=MANIFEST_ID,
        manifest_frozen_at=MANIFEST_FROZEN_AT,
    )
    assert re_measured.complete
    assert c0b.frozen_leaf_contradictions(re_measured) == ()
    written = c0b.write_artifacts(re_measured, out_dir=tmp_path / "out")
    assert all(path.is_file() for path in written)
    manifest = json.loads((tmp_path / "out" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["spec"]["sha256_before"] == frozen.sha256  # the state the write found


def test_an_already_frozen_copy_refuses_the_flip(tmp_path: Path) -> None:
    measurement = _complete_measurement(tmp_path)
    plan = c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    c0b.apply_freeze(plan)
    with pytest.raises(c0b.C0bError) as exc_info:
        c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    assert exc_info.value.code is c0b.C0bRefusal.SPEC_ALREADY_FROZEN


def test_the_spec_cli_refuses_the_superseded_frozen_copy(tmp_path: Path) -> None:
    """C5's re-issue: a C0b-flipped ``FROZEN_v1`` copy is superseded and refused for campaign use.

    C0b's flip still writes exactly the bytes it records (``C0B_FROZEN_STATUS``), and the loader's
    frozen status - what ``--require-frozen`` enforces - moved on with each C5 re-issue (today
    ``FROZEN_v4``, the sign-mix completion). The plain (review) load still accepts the copy.
    """
    measurement = _complete_measurement(tmp_path)
    plan = c0b.plan_freeze(measurement, spec_path=measurement.spec_path)
    c0b.apply_freeze(plan)
    copy = load_search_spec(measurement.spec_path)
    assert copy.value("metadata.status") == "FROZEN_v1"
    assert copy.value("metadata.status") != FROZEN_STATUS
    assert spec_cli.main(["--spec", measurement.spec_path, "--require-frozen"]) == 2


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
    assert manifest["spec"]["status_after"] == C0B_FROZEN_STATUS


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
    assert frozen.value("metadata.status") == C0B_FROZEN_STATUS
    # the loader's campaign gate moved on at each C5 re-issue: a C0b copy is superseded
    with pytest.raises(SearchSpecNotFrozenError, match="superseded"):
        require_frozen(frozen)
    assert (out_dir / "manifest.json").is_file()
    assert (out_dir / "partition_lock.json").is_file()
    assert (out_dir / "merne.json").is_file()


def test_the_cli_refuses_a_missing_spec(tmp_path: Path) -> None:
    code = c0b_cli.main(["--phase", "measure", "--spec", str(tmp_path / "absent.yaml")])
    assert code == c0b_cli.EXIT_REFUSED


def test_the_cli_boundary_refuses_an_untyped_value_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command boundary never leaks a traceback: a bare ValueError is refused with its text."""

    def exploding(**kwargs: object) -> c0b.C0bMeasurement:
        raise ValueError("an untyped dependency defect")

    monkeypatch.setattr(c0b_cli, "measure", exploding)
    assert c0b_cli.main(["--phase", "measure"]) == c0b_cli.EXIT_REFUSED
    assert "REFUSED: an untyped dependency defect" in capsys.readouterr().err


def test_the_flip_commits_before_the_artifacts_are_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed artifact write leaves the flip committed (recoverable by --phase write)."""
    measurement = _complete_measurement(tmp_path)

    def exploding(*args: object, **kwargs: object) -> tuple[Path, ...]:
        raise OSError("the disk is full")

    monkeypatch.setattr(c0b_cli, "write_artifacts", exploding)
    code = c0b_cli.main(
        [
            "--phase",
            "freeze",
            "--spec",
            measurement.spec_path,
            "--matrix",
            str(REAL_MATRIX),
            "--report",
            measurement.merne.report_path,  # type: ignore[union-attr]
            "--freeze-manifest",
            measurement.merne.freeze_path,  # type: ignore[union-attr]
            "--out-dir",
            str(tmp_path / "out"),
            "--manifest-id",
            MANIFEST_ID,
            "--manifest-frozen-at",
            MANIFEST_FROZEN_AT,
        ]
    )
    assert code == c0b_cli.EXIT_REFUSED
    # the flip itself landed (the staging file was validated and committed), so nothing asserts a
    # freeze that did not happen and --phase write can recover the artifacts
    assert load_search_spec(measurement.spec_path).value("metadata.status") == C0B_FROZEN_STATUS
    assert not list(Path(measurement.spec_path).parent.glob("*.c0b-pending"))
    assert (tmp_path / "out" / "manifest.json").is_file() is False


# ------------------------------------------------------------ the committed phase-2 record
def _pinned_identity(committed: dict[str, object]) -> tuple[str, str]:
    """The ``(manifest_id, frozen_at)`` the committed C0b manifest records."""
    seed_manifest = committed["seed_manifest"]
    assert isinstance(seed_manifest, dict)
    return str(seed_manifest["manifest_id"]), str(seed_manifest["frozen_at"])


def _draft_copy_of(tmp_path: Path) -> Path:
    """The recorded pre-flip DRAFT text as a file (the flip's input of record, on disk)."""
    path = tmp_path / "search_spec.yaml"
    path.write_text(draft_spec_text(), encoding="utf-8")
    return path


def test_the_recorded_draft_is_the_manifests_own_before_text() -> None:
    """The recorded DRAFT fixture is verifiable against the committed manifest, not by assertion."""
    committed = json.loads((C0B_ARTIFACTS / "manifest.json").read_text(encoding="utf-8"))
    draft = draft_spec_text()
    assert hashlib.sha256(draft.encode("utf-8")).hexdigest() == committed["spec"]["sha256_before"]
    assert parse_search_spec(draft).sha256 == committed["spec"]["sha256_before_canonical"]
    assert draft != real_spec_text(), "the flip changed the file on disk"


def test_replaying_the_flip_on_the_recorded_draft_reproduces_the_frozen_spec(
    tmp_path: Path,
) -> None:
    """The phase-2 record end to end: the recorded DRAFT + this code = the recorded FROZEN_v1
    spec, byte for byte, with the committed manifest's before/after hashes and the pinned draw.

    The comparison is against :func:`frozen_v1_spec_text` - C5 re-issued the *live* spec after
    this record (each flip consumed exactly its recorded text; the live file's own status is
    asserted beside it), so the C0b record is checked against its own committed bytes.
    ``plan_freeze`` writes nothing, so the copy of the draft is untouched by the replay.
    """
    committed = json.loads((C0B_ARTIFACTS / "manifest.json").read_text(encoding="utf-8"))
    spec_copy = _draft_copy_of(tmp_path)
    draft = draft_spec_text()
    manifest_id, frozen_at = _pinned_identity(committed)
    measurement = c0b.measure(
        spec_path=spec_copy, manifest_id=manifest_id, manifest_frozen_at=frozen_at
    )
    assert [code for code, _ in measurement.refusals] == []
    assert measurement.complete is True
    assert measurement.manifest is not None
    assert measurement.manifest.identity.sha256 == committed["seed_manifest"]["sha256"]
    plan = c0b.plan_freeze(measurement, spec_path=spec_copy)
    assert plan.before_sha256 == committed["spec"]["sha256_before"]
    assert plan.after_sha256 == committed["spec"]["sha256_after"]
    assert plan.filled_text == frozen_v1_spec_text(), "the flip is reproducible byte for byte"
    live = load_search_spec(REPO / "specs" / "search_spec.yaml")
    assert live.value("metadata.status") == FROZEN_STATUS == "FROZEN_v4"
    assert live.sha256 != plan.after_sha256  # C5's re-issue is a different spec
    assert spec_copy.read_text(encoding="utf-8") == draft, "plan_freeze writes nothing"


def test_the_committed_artifacts_are_reproducible_from_the_recorded_inputs(tmp_path: Path) -> None:
    """Every committed artifact file is what this code writes from the recorded inputs today.

    The replay runs on a copy of the recorded DRAFT text - the flip's own input, so the recorded
    ``status_before`` (``DRAFT_v1``) and ``sha256_before_canonical`` are the measurement's own -
    with the one field a re-run cannot reproduce from a ``tmp_path`` copy (the spec's repository
    ``path``) set to the committed relative path. The numbers, digests and renderings are compared
    byte for byte, against the real files, which are never written.
    """
    committed = json.loads((C0B_ARTIFACTS / "manifest.json").read_text(encoding="utf-8"))
    spec_copy = _draft_copy_of(tmp_path)
    manifest_id, frozen_at = _pinned_identity(committed)
    measured = c0b.measure(
        spec_path=spec_copy, manifest_id=manifest_id, manifest_frozen_at=frozen_at
    )
    assert measured.complete is True
    measurement = replace(measured, spec_path=str(Path("specs") / "search_spec.yaml"))
    out_dir = tmp_path / "replayed"
    written = c0b.write_artifacts(
        measurement,
        out_dir=out_dir,
        spec_sha256_before=committed["spec"]["sha256_before"],
        spec_sha256_after=committed["spec"]["sha256_after"],
    )
    assert {path.name for path in written} == set(c0b.ARTIFACT_FILES)
    assert {path.name for path in C0B_ARTIFACTS.iterdir()} == set(c0b.ARTIFACT_FILES)
    for name in c0b.ARTIFACT_FILES:
        assert (out_dir / name).read_bytes() == (C0B_ARTIFACTS / name).read_bytes(), name
    # the frozen spec's own leaves are the committed manifest's numbers (never re-derived here);
    # the *live* spec is C5's re-issue, so the C0b numbers are checked against the recorded
    # FROZEN_v1 text those numbers were frozen in
    spec = parse_search_spec(frozen_v1_spec_text())
    assert spec.value("partition.coverage_digest") == committed["partition_lock"]["coverage_digest"]
    assert (
        spec.value("partition.first_discovery_date")
        == committed["partition_lock"]["first_discovery_date"]
    )
    assert (
        spec.value("partition.market_data_cutoff")
        == committed["partition_lock"]["market_data_cutoff"]
    )
    assert (
        spec.value("merne.measured_daily_cost_drag")
        == committed["merne"]["measured_daily_cost_drag"]
    )
    assert spec.value("merne.merne_value") == committed["merne"]["merne_value"]
    assert spec.value("merne.merne_value") == str(
        2 * Fraction(spec.value("merne.measured_daily_cost_drag"))
    )
    assert spec.value("metadata.status") == C0B_FROZEN_STATUS
    live = load_search_spec(REPO / "specs" / "search_spec.yaml")
    assert live.value("metadata.status") == FROZEN_STATUS == "FROZEN_v4"
    # the C0b-measured leaves are unchanged by the re-issue (nothing else moved)
    for path in (
        "partition.coverage_digest",
        "partition.first_discovery_date",
        "partition.market_data_cutoff",
        "merne.measured_daily_cost_drag",
        "merne.merne_value",
        "seeds.certification_manifest_sha256",
    ):
        assert live.value(path) == spec.value(path), path
