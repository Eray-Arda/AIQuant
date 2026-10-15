"""C6 acceptance: ``make calibrate`` and ``make gate-c`` on the fixture worlds.

Two runs of each command on identical inputs must write identical bytes (the plan's "two runs of
``make calibrate`` and ``make gate-c`` produce identical hashes"), the Gate C record must pass its
content assertions (not regeneration alone), and the status gate must refuse a DRAFT spec: the
real ``specs/search_spec.yaml`` has been frozen since C0b's phase-2 freeze (re-issued by C5, today
``FROZEN_v4``), so every DRAFT-refusal test reads the **recorded pre-flip DRAFT** text
(``support.draft_spec_file``) on a ``tmp_path`` path, and no test here may put the CLI into the
real (non-fixture-scale) mode against the repo - the one real-mode entry below
(``test_a_dirty_tree_refuses_...``) refuses at the provenance boundary before it reads, draws or
writes anything, against a throw-away git repository under ``tmp_path``. A fixture-scale run on
the **real pinned spec** is exercised end to end and writes only under
``data/reports/gate_c_fixture/`` (the documented gitignored home).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import (
    REPO,
    SPEC_PATH,
    draft_spec_file,
    fixture_spec_file_without,
    frozen_spec_file,
    limits_for,
)

from aiquant.campaigns.cli import (
    EXIT_OK,
    EXIT_REFUSED,
    _phase_config,
    _seed_manifest,
    build_parser,
    calibrate_main,
    gate_c_main,
)
from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.phases import (
    CALIBRATION_PHASE,
    CERTIFICATION_PHASE,
    POWER_PHASE,
    run_phase,
)
from aiquant.campaigns.runner import CampaignSettings
from aiquant.campaigns.seeds import (
    CALIBRATION,
    CERTIFICATION,
    draw_manifest,
    frozen_manifest_identity,
    seed_blocks_from_spec,
)
from aiquant.nulls.manifest import runtime_sizing
from aiquant.search.spec import SearchSpec, load_search_spec, parse_search_spec
from aiquant.search.stats.spec import C4Parameters


def _common(tmp_path: Path) -> list[str]:
    """The declared fixture-scale arguments every run shares.

    ``--worlds`` is a declared fixture-scale shape deviation from the spec's frozen manifest (the
    CLI reports it); the manifest's identity itself comes from the spec's pinned leaves, never from
    a CLI default.
    """
    return [
        "--spec",
        str(frozen_spec_file(tmp_path)),
        "--repo-root",
        str(REPO),
        "--fixture-scale",
        "--worlds",
        "zero_edge",
        "--campaigns-per-design",
        "1",
        "--power-runs-per-cell",
        "1",
    ]


def test_calibrate_runs_twice_with_identical_records(tmp_path: Path, capsys: Any) -> None:
    """``make calibrate --phase certification``: two runs, identical bytes and digests."""
    digests: list[str] = []
    for index in (1, 2):
        records = tmp_path / f"records-{index}.json"
        out = tmp_path / "campaigns"
        code = calibrate_main(
            [
                *_common(tmp_path),
                "--phase",
                "certification",
                "--out-dir",
                str(out),
                "--records-out",
                str(records),
            ]
        )
        assert code == EXIT_OK
        captured = capsys.readouterr().out
        printed = [
            line.split(": ", 1)[1].strip()
            for line in captured.splitlines()
            if "records_sha256" in line
        ]
        assert printed, captured
        digests.append(printed[0])
    assert digests[0] == digests[1]
    assert (tmp_path / "records-1.json").read_bytes() == (tmp_path / "records-2.json").read_bytes()


def test_calibrate_is_identical_serially_and_with_two_workers(tmp_path: Path, capsys: Any) -> None:
    """The pool path and the serial path write the same records (the parallelism contract)."""
    outputs: list[bytes] = []
    for workers in (1, 2):
        records = tmp_path / f"w{workers}.json"
        code = calibrate_main(
            [
                *_common(tmp_path),
                "--phase",
                "certification",
                "--out-dir",
                str(tmp_path / "out"),
                "--records-out",
                str(records),
                "--workers",
                str(workers),
            ]
        )
        assert code == EXIT_OK
        capsys.readouterr()
        outputs.append(records.read_bytes())
    assert outputs[0] == outputs[1]


def test_gate_c_runs_twice_bit_identically_and_passes_its_assertions(
    tmp_path: Path, capsys: Any
) -> None:
    """``make gate-c`` twice: identical artefacts, the schema validated, the assertions true."""
    directories = []
    for index in (1, 2):
        out = tmp_path / f"gate_c_{index}"
        code = gate_c_main([*_common(tmp_path), "--out-dir", str(out)])
        assert code == EXIT_OK
        captured = capsys.readouterr().out
        assert "content_assertions_passed: True" in captured
        assert "schema derivation:" in captured  # the fixture-scale count substitution is printed
        directories.append(out)
    first, second = directories
    assert (first / "gate_c.json").read_bytes() == (second / "gate_c.json").read_bytes()
    assert (first / "gate_c.md").read_bytes() == (second / "gate_c.md").read_bytes()
    assert (first / "manifest.json").read_bytes() == (second / "manifest.json").read_bytes()
    evidence = sorted((first / "evidence").glob("S*.json"))
    assert len(evidence) == 33
    assert (first / "evidence" / "S21.json").read_bytes() == (
        second / "evidence" / "S21.json"
    ).read_bytes()
    record = json.loads((first / "gate_c.json").read_text(encoding="utf-8"))
    # a one-campaign fixture-scale smoke run cannot certify (1 - 0.05^(1/1) = 95%): the honest
    # outcome is the repair path, and the record says so rather than faking a pass
    assert record["certification"]["designs"][0]["campaigns"] == 1
    assert record["status"] == "repair_and_recertify"
    assert record["gates"]["c2"]["verdict"] == "fail"
    assert record["determinism"]["content_assertions_passed"] is True
    assert (
        record["seed_manifest_sha256"]
        == json.loads((first / "manifest.json").read_text(encoding="utf-8"))["seed_manifest_sha256"]
    )
    assert len(record["exceptions"]) >= 5  # the open 0A/0B register rows (C6-A7)


def test_the_fixture_scale_certification_runs_each_campaign_on_its_own_world(
    tmp_path: Path, capsys: Any
) -> None:
    """[G p.25]: the fixture-scale certification's campaigns are distinct world realizations."""
    records = tmp_path / "worlds.json"
    code = calibrate_main(
        [
            *_common(tmp_path),
            "--phase",
            "certification",
            "--campaigns-per-design",
            "2",
            "--out-dir",
            str(tmp_path / "worlds-out"),
            "--records-out",
            str(records),
        ]
    )
    assert code == EXIT_OK
    capsys.readouterr()
    payload = json.loads(records.read_text(encoding="utf-8"))
    hashes = [entry["generator_parameters"]["manifest_sha256"] for entry in payload]
    assert len(hashes) == 2
    assert len(set(hashes)) == 2
    draw_seeds = [entry["generator_parameters"]["values"]["draw_seed"] for entry in payload]
    assert len(set(draw_seeds)) == 2


def test_a_record_that_violates_its_schema_refuses_with_the_typed_code(
    tmp_path: Path, capsys: Any
) -> None:
    """A write-time schema violation is a refusal with the violated pointers - never a traceback.

    The specimen is the committed schema with one impossible constraint (the code commit must match
    ``^zzz$``), so the record the fixture-scale run builds cannot validate: ``write_record`` refuses
    before writing anything and the CLI reports it the way every other boundary is reported
    (``REFUSED:`` and ``EXIT_REFUSED``) instead of letting ``SchemaError`` - an untyped
    ``ValueError`` - escape as a traceback.
    """
    schema = json.loads(
        (REPO / "reports" / "gate_c" / "record_schema.json").read_text(encoding="utf-8")
    )
    schema["properties"]["code_commit"] = {"type": "string", "pattern": "^zzz$"}
    hostile = tmp_path / "hostile_schema.json"
    hostile.write_text(json.dumps(schema), encoding="utf-8")
    out = tmp_path / "gate_c_out"
    code = gate_c_main([*_common(tmp_path), "--out-dir", str(out), "--schema", str(hostile)])
    assert code == EXIT_REFUSED
    captured = capsys.readouterr()
    assert "REFUSED: the Gate C record violates its schema:" in captured.err
    assert "$.code_commit" in captured.err
    assert "does not match" in captured.err
    assert "Traceback" not in captured.err
    # validated first: a refused write leaves no record artefact (the phases' world tables under
    # --out-dir are the world-table root, not the record - docs/ui.md - and are not the assertion)
    assert not (out / "gate_c.json").exists()
    assert not (out / "manifest.json").exists()
    assert not (out / "gate_c.md").exists()
    assert not (out / "evidence").exists()


def test_a_bare_calibrate_runs_the_calibration_phase(tmp_path: Path, capsys: Any) -> None:
    """D146: ``--phase`` defaults to calibration; an explicit ``--phase`` still wins.

    The documented invocation (``docs/ui.md``, ``ui/jobs.example.json``) carries no ``--phase``,
    so a bare ``make calibrate`` runs a calibration phase - it must never launch a 100-per-design
    certification. The assertions read the phase that actually ran (the printed line and the
    campaign ids it recorded), not only the parser's namespace; gate-c passes its phases
    explicitly and is unaffected.
    """
    assert build_parser().parse_args([]).phase == CALIBRATION_PHASE
    default_records = tmp_path / "default.json"
    code = calibrate_main(
        [
            *_common(tmp_path),
            "--out-dir",
            str(tmp_path / "default"),
            "--records-out",
            str(default_records),
        ]
    )
    assert code == EXIT_OK
    assert "phase: calibration" in capsys.readouterr().out
    payload = json.loads(default_records.read_text(encoding="utf-8"))
    assert [entry["campaign_id"] for entry in payload] == ["zero_edge-calibration-0001"]
    explicit_records = tmp_path / "explicit.json"
    code = calibrate_main(
        [
            *_common(tmp_path),
            "--phase",
            "certification",
            "--out-dir",
            str(tmp_path / "explicit"),
            "--records-out",
            str(explicit_records),
        ]
    )
    assert code == EXIT_OK
    assert "phase: certification" in capsys.readouterr().out
    explicit = json.loads(explicit_records.read_text(encoding="utf-8"))
    assert [entry["campaign_id"] for entry in explicit] == ["zero_edge-certification-0001"]


def test_the_frozen_manifest_identity_is_read_from_the_spec_and_enforced(
    tmp_path: Path, capsys: Any
) -> None:
    """Plan C6/PD39: the spec pins the manifest; the drawn manifest must match it exactly.

    Without ``--worlds`` the run draws the shape the spec declares, so the pinned id, freeze
    instant and canonical digest are all comparable and the drawn manifest must agree; the record's
    ``seed_manifest_sha256`` is then the pinned digest.
    """
    from support import frozen_fixture_spec, pinned_manifest_identity

    pin = pinned_manifest_identity(frozen_fixture_spec())
    assert (
        pin["sha256"] == pinned_manifest_identity(frozen_fixture_spec())["sha256"]
    )  # deterministic
    out = tmp_path / "gate_c_pinned"
    code = gate_c_main(
        [
            "--spec",
            str(frozen_spec_file(tmp_path)),
            "--repo-root",
            str(REPO),
            "--fixture-scale",
            "--campaigns-per-design",
            "1",
            "--power-runs-per-cell",
            "1",
            "--out-dir",
            str(out),
        ]
    )
    assert code == EXIT_OK
    captured = capsys.readouterr().out
    assert "manifest identity" not in captured  # no override: nothing is deviated or skipped
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["seed_manifest_id"] == pin["manifest_id"]
    assert manifest["seed_manifest_sha256"] == pin["sha256"]


def test_a_frozen_spec_without_the_pinned_manifest_identity_refuses(
    capsys: Any, tmp_path: Path
) -> None:
    """C0b has not filled the leaf: the campaign path refuses with MANIFEST_NOT_FROZEN."""
    code = calibrate_main(
        [
            "--spec",
            str(frozen_spec_file(tmp_path, pin_manifest=False)),
            "--repo-root",
            str(REPO),
            "--fixture-scale",
            "--phase",
            "certification",
        ]
    )
    assert code == EXIT_REFUSED
    assert "MANIFEST_NOT_FROZEN" in capsys.readouterr().err


def test_a_drawn_manifest_that_differs_from_the_pin_refuses(capsys: Any, tmp_path: Path) -> None:
    """A redrawn (or mutated) manifest is never presented as the frozen one (PD39)."""
    import yaml

    path = frozen_spec_file(tmp_path)
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["seeds"]["certification_manifest_sha256"]["value"] = "0" * 64
    path.write_text(yaml.safe_dump(document, sort_keys=True, allow_unicode=True), encoding="utf-8")
    code = calibrate_main(
        [
            "--spec",
            str(path),
            "--repo-root",
            str(REPO),
            "--fixture-scale",
            "--phase",
            "certification",
        ]
    )
    assert code == EXIT_REFUSED
    assert "SEED_MANIFEST_MISMATCH" in capsys.readouterr().err


def test_a_declared_shape_override_is_reported_and_never_silent(
    capsys: Any, tmp_path: Path
) -> None:
    """A fixture-scale ``--worlds`` deviation from the pinned manifest shape is printed."""
    code = calibrate_main(
        [*_common(tmp_path), "--phase", "certification", "--out-dir", str(tmp_path / "dev")]
    )
    assert code == EXIT_OK
    captured = capsys.readouterr().out
    assert "manifest identity: a declared fixture-scale override" in captured
    assert "not compared" in captured


def test_the_campaign_path_refuses_a_draft_spec(capsys: Any, tmp_path: Path) -> None:
    """A DRAFT spec refuses a campaign (plan C6; [G p.3, 25]) - the C0a state, still refused.

    The real spec is C0b's ``FROZEN_v1`` result now, so the refusal is exercised on the recorded
    pre-flip DRAFT text. The real-mode output directory is the repo's own ``data/`` (the CLI
    defaults there), so this test declares ``--out-dir`` under ``tmp_path``: a refusal must never
    depend on the run stopping early.
    """
    draft = draft_spec_file(tmp_path)
    code = calibrate_main(
        [
            "--phase",
            "certification",
            "--spec",
            str(draft),
            "--repo-root",
            str(REPO),
            "--out-dir",
            str(tmp_path / "out"),
        ]
    )
    assert code == EXIT_REFUSED
    assert "SPEC_NOT_FROZEN" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
    # gate-c ignores --out-dir outside fixture scale, so guard the repo's own record directory
    before = sorted(path.name for path in (REPO / "reports" / "gate_c").iterdir())
    code = gate_c_main(["--spec", str(draft), "--repo-root", str(REPO)])
    assert code == EXIT_REFUSED
    assert "SPEC_NOT_FROZEN" in capsys.readouterr().err
    after = sorted(path.name for path in (REPO / "reports" / "gate_c").iterdir())
    assert after == before


def test_a_campaign_phase_without_the_draw_procedure_is_refused(
    tmp_path: Path, capsys: Any
) -> None:
    """C6-A3: a FROZEN spec that carries no draw procedure still refuses (never an invented one).

    Since C0b's freeze the real spec carries its own procedure, so the specimen is the pinned
    fixture with that one leaf deleted; the run is refused before any world is written (the
    ``--out-dir`` under ``tmp_path`` proves it). The run is a **real-mode** run against the repo, so
    it must declare ``--allow-dirty``: the specimen is about the missing draw-procedure leaf, and
    without the flag a developer's uncommitted edit would refuse at the provenance boundary first
    (before the runner's refusal type was handled, that boundary raised straight out of ``main``)
    and the assertion below would test the tree's state rather than the leaf.
    """
    spec = fixture_spec_file_without(tmp_path, "seeds.certification_draw_procedure")
    code = calibrate_main(
        [
            "--phase",
            "certification",
            "--spec",
            str(spec),
            "--repo-root",
            str(REPO),
            "--out-dir",
            str(tmp_path / "out"),
            "--allow-dirty",
        ]
    )
    assert code == EXIT_REFUSED
    assert "DRAW_PROCEDURE_MISSING" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("phase", ["calibration", "certification", "power"])
def test_every_phase_runs_on_the_fixture_worlds(tmp_path: Path, phase: str) -> None:
    """All three phases run, print their digest and write the records they declare."""
    records = tmp_path / f"{phase}.json"
    code = calibrate_main(
        [
            *_common(tmp_path),
            "--phase",
            phase,
            "--out-dir",
            str(tmp_path / phase),
            "--records-out",
            str(records),
        ]
    )
    assert code == EXIT_OK
    assert records.read_bytes().strip().startswith(b"[")


# ------------------------------------------------- the per-phase counts (the 0C refusal)
def _phase_settings(spec: SearchSpec, *, scale: str) -> CampaignSettings:
    """The settings a phase needs, built without the CLI's ``_settings`` (which reads git)."""
    return CampaignSettings.from_spec(
        spec,
        spec_path="specs/search_spec.yaml",
        code_commit="0" * 40,
        limits=limits_for(spec),
        parameters=C4Parameters.from_search_spec(spec),
        scale=scale,
    )


def test_the_phase_counts_are_the_specs_own_leaves_not_one_count_for_all(
    tmp_path: Path,
) -> None:
    """PD39/[G p.25, 35]: calibration 20/design, certification 100/design - each from its own leaf.

    This is the refusal the 0C certification stopped on: ``_phase_config`` took **one** count
    (``nulls.campaigns_per_design`` = 100) for every phase, so the calibration phase asked its
    calibration block - 20 seeds per design (PD39) - for 100 campaigns and ``run_phase`` refused
    with ``SEED_MANIFEST_MISSING`` before drawing a world. The real spec is read (read-only); no
    phase, campaign or world runs here.
    """
    spec = load_search_spec(SPEC_PATH)
    settings = _phase_settings(spec, scale="frozen")
    manifest = draw_manifest(
        spec,
        seed_blocks_from_spec(spec),
        frozen_at="2026-10-15T12:20:00Z",
        manifest_id="SEED-0C-CERT-0001",
    )
    args = build_parser().parse_args(["--spec", str(SPEC_PATH), "--out-dir", str(tmp_path)])
    calibration = _phase_config(args, settings, manifest, phase=CALIBRATION_PHASE)
    certification = _phase_config(args, settings, manifest, phase=CERTIFICATION_PHASE)
    calibration_seeds = int(spec.value("seeds.calibration_campaigns_per_design"))
    certification_seeds = int(spec.value("nulls.campaigns_per_design"))
    assert calibration.campaigns_per_design == calibration_seeds == 20
    assert certification.campaigns_per_design == certification_seeds == 100
    # each count is what the phase's own block of the frozen manifest can supply, per design
    for config, block in ((calibration, CALIBRATION), (certification, CERTIFICATION)):
        assert config.phase == block
        for design in manifest.designs:
            assert len(manifest.seeds(block, design)) >= config.campaigns_per_design
    # and the calibration count is the one the published [G p.33] estimate already assumes
    # (specs/c6_design.md section 10: "4 x 20 calibration campaigns"); the two cannot drift apart
    assert runtime_sizing(spec).calibration_campaigns == (
        len(manifest.designs) * calibration.campaigns_per_design
    )
    # the fixture-scale override still declares the count for whichever phase it runs
    overridden = build_parser().parse_args(
        ["--campaigns-per-design", "1", "--out-dir", str(tmp_path)]
    )
    for phase in (CALIBRATION_PHASE, CERTIFICATION_PHASE):
        assert _phase_config(overridden, settings, manifest, phase=phase).campaigns_per_design == 1


def test_the_gate_c_composition_uses_each_phases_own_count_and_seed_block(
    tmp_path: Path,
) -> None:
    """``gate-c``'s composition with **unequal** declared counts: 2 calibration vs 3 certification.

    ``_run_gate_c`` composes the three phases from one declared spec. The real spec's two counts
    are not equal (20 calibration / 100 certification per design), so a single count for every
    phase makes the composition refuse before it draws a world - the 0C refusal, at fixture scale
    carried here (2 vs 3). Each phase must draw from **its own** block of the frozen manifest: the
    calibration campaigns from the calibration block, the certification campaigns from the
    certification block.
    """
    spec_path = frozen_spec_file(
        tmp_path, calibration_campaigns_per_design=2, certification_campaigns_per_design=3
    )
    spec = parse_search_spec(spec_path.read_text(encoding="utf-8"))
    args = build_parser().parse_args(
        [
            "--spec",
            str(spec_path),
            "--fixture-scale",
            "--worlds",
            "zero_edge",
            "--power-runs-per-cell",
            "1",
            "--out-dir",
            str(tmp_path / "composed"),
        ]
    )
    settings = _phase_settings(spec, scale="fixture_scale")
    manifest = _seed_manifest(args, settings)
    calibration = run_phase(_phase_config(args, settings, manifest, phase=CALIBRATION_PHASE))
    certification = run_phase(_phase_config(args, settings, manifest, phase=CERTIFICATION_PHASE))
    power = run_phase(_phase_config(args, settings, manifest, phase=POWER_PHASE))
    assert calibration.campaigns_per_design == 2
    assert certification.campaigns_per_design == 3
    assert len(calibration.records) == 2
    assert len(certification.records) == 3
    assert [record["campaign_seed"] for record in calibration.records] == list(
        manifest.seeds(CALIBRATION, "zero_edge")
    )
    assert [record["campaign_seed"] for record in certification.records] == list(
        manifest.seeds(CERTIFICATION, "zero_edge")
    )
    multipliers: Any = spec.value("merne.power_grid_multipliers")
    horizons: Any = spec.value("merne.power_horizons_days")
    assert power.campaigns_per_design == 1
    assert len(power.records) == len(multipliers) * len(horizons)
    # the refusal path is unchanged: one count for every phase still refuses, it just is not the
    # count the CLI declares any more (the calibration block holds 2 seeds, not 3)
    one_count = build_parser().parse_args(
        [
            "--spec",
            str(spec_path),
            "--fixture-scale",
            "--worlds",
            "zero_edge",
            "--campaigns-per-design",
            "3",
            "--out-dir",
            str(tmp_path / "one-count"),
        ]
    )
    with pytest.raises(CampaignError) as excinfo:
        run_phase(_phase_config(one_count, settings, manifest, phase=CALIBRATION_PHASE))
    assert excinfo.value.code == CampaignRefusal.SEED_MANIFEST_MISSING


# ------------------------------------------- the fixture-scale end-to-end on the REAL pinned spec
def test_the_fixture_scale_gate_c_runs_end_to_end_on_the_real_pinned_spec(capsys: Any) -> None:
    """A fixture-scale ``gate-c`` on the REAL spec is runnable, and its substitution is recorded.

    The fixture-scale draw substitutes the manifest **shape**: the design set gains ``planted_edge``
    (the power phase's own certification seed block) while the counts stay the spec's frozen leaves.
    The spec's pin covers the declared certification shape, so a substituted draw can never equal
    it, and before the fix the run refused ``SEED_MANIFEST_MISMATCH`` before drawing a world. The
    substitution is now admitted **out loud and only after the pin itself is verified** against the
    spec's own declared shape (the C0b pin's construction): the skip is printed, its written reason
    lands in ``manifest.json`` beside the C6-A6 count substitution, and the run writes only under
    ``data/reports/gate_c_fixture/`` - the documented gitignored home, never ``reports/gate_c/``.
    """
    spec = load_search_spec(SPEC_PATH)
    identity = frozen_manifest_identity(spec)
    # the premise the skip rests on: the real pin IS the canonical digest of the manifest the
    # spec's own declared shape draws (the controller's pre-campaign check reproduced it too)
    declared = draw_manifest(
        spec,
        seed_blocks_from_spec(spec),
        frozen_at=identity.frozen_at,
        manifest_id=identity.manifest_id,
    )
    assert declared.sha256() == identity.sha256
    committed_record = REPO / "reports" / "gate_c" / "gate_c.json"
    committed_bytes = committed_record.read_bytes()
    # no --out-dir: the default lands in the documented fixture home (data/reports/gate_c_fixture)
    code = gate_c_main(
        ["--fixture-scale", "--campaigns-per-design", "1", "--power-runs-per-cell", "1"]
    )
    assert code == EXIT_OK
    captured = capsys.readouterr().out
    assert "manifest identity: skipped: FIXTURE_SCALE_MANIFEST_SUBSTITUTION" in captured
    assert "content_assertions_passed: True" in captured
    out = REPO / "data" / "reports" / "gate_c_fixture"
    record = json.loads((out / "gate_c.json").read_text(encoding="utf-8"))
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    note = manifest["manifest_identity_note"]
    assert note.startswith("skipped: FIXTURE_SCALE_MANIFEST_SUBSTITUTION")
    assert identity.sha256 in note  # the pin that was verified before the skip
    assert "planted_edge" in note  # the declared shape substitution, named
    assert manifest["seed_manifest_sha256"] in note  # the drawn digest, recorded in the note
    # the drawn manifest is a substitution: it is recorded, and it is NOT the certification pin
    assert manifest["seed_manifest_sha256"] == record["seed_manifest_sha256"]
    assert manifest["seed_manifest_sha256"] != identity.sha256
    assert manifest["seed_manifest_id"] == identity.manifest_id
    # the run is a declared fixture-scale run, never presentable as the certification
    assert manifest["scale"] == "fixture_scale"
    assert manifest["campaigns_per_design"] == 1
    assert record["certification"]["designs"][0]["campaigns"] == 1
    assert record["determinism"]["content_assertions_passed"] is True
    # the committed record is untouched: a fixture-scale run never writes reports/gate_c/
    assert committed_record.read_bytes() == committed_bytes


# ----------------------------------------------------- the dirty-tree refusal (typed, no traceback)
def _dirty_code_repo(tmp_path: Path) -> Path:
    """A throw-away git repository whose scoped code path is modified (test_provenance's pattern).

    ``PROVENANCE_PATHS`` is scoped to ``src/aiquant`` (plus the calibration spec and the Makefile),
    so modifying ``src/aiquant/mod.py`` makes the tree dirty at that boundary while the repository
    itself is a real one: no monkeypatch stands in for ``git``.
    """
    repo = tmp_path / "dirty-code"
    (repo / "src" / "aiquant").mkdir(parents=True)
    (repo / "src" / "aiquant" / "mod.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "README.md").write_text("x\n", encoding="utf-8")

    def git(*arguments: str) -> None:
        subprocess.run(  # noqa: S603  (constant argument vector, no shell)
            ["git", "-C", str(repo), *arguments],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
        )

    git("init", "-q")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    git("add", "-A")
    git("commit", "-q", "-m", "init")
    (repo / "src" / "aiquant" / "mod.py").write_text("X = 2\n", encoding="utf-8")
    return repo


@pytest.mark.parametrize("entry", ["calibrate", "gate-c"])
def test_a_dirty_tree_is_refused_through_the_typed_handler_not_a_traceback(
    tmp_path: Path, capsys: Any, entry: str
) -> None:
    """A real-mode run on a dirty tree is REFUSED, never a traceback.

    ``aiquant.runs.provenance.code_commit`` refuses a dirty tree - its own docstring says "the run
    is REFUSED" - by raising ``aiquant.runs.errors.RunnerError``. The campaign CLI typed its own
    refusals (``CampaignError``/``SchemaError``) but not that one, so the error escaped ``main`` as
    a traceback instead of the house refusal line. It is typed like every other refusal:
    ``REFUSED: <message>`` on stderr and the standard refusal exit code, nothing written.
    """
    assert EXIT_REFUSED == 3
    repo = _dirty_code_repo(tmp_path)
    arguments = [
        "--spec",
        str(SPEC_PATH),
        "--repo-root",
        str(repo),
        "--out-dir",
        str(tmp_path / "out"),
    ]
    code = (calibrate_main if entry == "calibrate" else gate_c_main)(arguments)
    assert code == EXIT_REFUSED
    captured = capsys.readouterr()
    assert captured.out == ""  # refused before a phase, a draw or a write
    assert captured.err.startswith("REFUSED: ")
    assert "is not committed" in captured.err
    assert "Traceback" not in captured.err
    assert not (tmp_path / "out").exists()
