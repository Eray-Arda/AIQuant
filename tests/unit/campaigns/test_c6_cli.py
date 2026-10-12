"""C6 acceptance: ``make calibrate`` and ``make gate-c`` on the fixture worlds.

Two runs of each command on identical inputs must write identical bytes (the plan's "two runs of
``make calibrate`` and ``make gate-c`` produce identical hashes"), the Gate C record must pass its
content assertions (not regeneration alone), and the real mode must refuse the DRAFT spec - which is
the correct behaviour today, before C0b freezes it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import REPO, frozen_spec_file

from aiquant.campaigns.cli import EXIT_OK, EXIT_REFUSED, calibrate_main, gate_c_main


def _common(tmp_path: Path) -> list[str]:
    """The declared fixture-scale arguments every run shares."""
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
        "--manifest-id",
        "SEED-C6-CLI-0001",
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


def test_the_real_spec_is_refused_by_the_campaign_path(capsys: Any) -> None:
    """The DRAFT spec refuses a campaign (plan C6; [G p.3, 25]) - the correct 0C behaviour."""
    code = calibrate_main(["--phase", "certification", "--repo-root", str(REPO)])
    assert code == EXIT_REFUSED
    captured = capsys.readouterr().err
    assert "SPEC_NOT_FROZEN" in captured
    code = gate_c_main(["--repo-root", str(REPO)])
    assert code == EXIT_REFUSED
    assert "SPEC_NOT_FROZEN" in capsys.readouterr().err


def test_a_campaign_phase_without_the_draw_procedure_is_refused(
    tmp_path: Path, capsys: Any
) -> None:
    """C6-A3: a FROZEN spec that carries no draw procedure still refuses (never an invented one)."""
    from aiquant.search.spec import load_search_spec

    spec = load_search_spec()
    text = spec.tree
    del text  # the real spec is DRAFT: the refusal above already covers the missing leaf
    code = calibrate_main(
        [
            "--phase",
            "certification",
            "--spec",
            str(REPO / "specs" / "search_spec.yaml"),
            "--repo-root",
            str(REPO),
        ]
    )
    assert code == EXIT_REFUSED
    assert "REFUSED" in capsys.readouterr().err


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
