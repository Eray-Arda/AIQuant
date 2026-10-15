"""P2 acceptance: the command line — the plan, the dry run, the provider gate and the refusals.

The CLI tests never touch ``data/``: every source path they pass is a temporary path (or, for
``--mode plan``, a path that need not exist). The committed ``reports/pb5`` artefact is read where
the D148 block requires it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aiquant.phase1.cli import (
    EXIT_OK,
    EXIT_REFUSED,
    main,
)


def _plan_args(tmp_path: Path, **overrides: str) -> list[str]:
    """A ``--mode plan`` argv whose declared sources are temporary (never ``data/``)."""
    args = {
        "--mode": "plan",
        "--membership-log": str(tmp_path / "log.jsonl.gz"),
        "--klines-manifest": str(tmp_path / "klines.json"),
        "--funding-manifest": str(tmp_path / "funding.json"),
        "--mark-manifest": str(tmp_path / "mark.json"),
        "--raw-root": str(tmp_path / "raw"),
    }
    args.update(overrides)
    argv: list[str] = []
    for key, value in args.items():
        argv.extend([key, value])
    return argv


def test_the_plan_prints_the_leaves_and_reads_no_data(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--mode plan`` prints the frozen leaves, the table map and the escalations."""
    assert main(_plan_args(tmp_path)) == EXIT_OK
    captured = capsys.readouterr().out
    assert "hypotheses_max=20" in captured
    assert "unique_evaluations_max=1000" in captured
    assert "bars_daily.csv" in captured
    assert "E-P2-1" in captured
    assert "present=False" in captured  # the temporary sources do not exist, and nothing was read


def test_the_plan_prints_the_d148_benchmark_block(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The plan prints the frozen benchmark's identity, its precision and its region coverage."""
    assert main(_plan_args(tmp_path)) == EXIT_OK
    captured = capsys.readouterr().out
    line = next(row for row in captured.splitlines() if row.startswith("benchmark (D148)"))
    assert "code_commit=76fcb878943891fe45c17d2c0be80295c694d91b" in line
    assert "items=2375" in line
    assert "grid=2020-04-01..2026-10-01" in line
    assert '"missing_days": 91' in line
    assert '"covered_days": 1370' in line


def test_a_live_provider_is_refused_without_the_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], frozen_short_span: tuple[object, Path]
) -> None:
    """A live vendor needs the explicit flag: the dry run refuses before building anything."""
    _spec, spec_path = frozen_short_span
    assert (
        main(
            [
                "--mode",
                "dry-run",
                "--provider",
                "openai",
                "--spec",
                str(spec_path),
                "--out-dir",
                str(tmp_path / "out"),
                "--allow-dirty",
            ]
        )
        == EXIT_REFUSED
    )
    captured = capsys.readouterr()
    assert "REFUSED" in captured.err
    assert "--allow-live-call" in captured.err


def test_the_dry_run_runs_the_synthetic_panel_and_a_campaign(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], frozen_short_span: tuple[object, Path]
) -> None:
    """The dry run builds the synthetic real-shaped panel and runs a fixture campaign."""
    _spec, spec_path = frozen_short_span
    assert (
        main(
            [
                "--mode",
                "dry-run",
                "--provider",
                "fake",
                "--spec",
                str(spec_path),
                "--out-dir",
                str(tmp_path / "out"),
                "--allow-dirty",
            ]
        )
        == EXIT_OK
    )
    captured = capsys.readouterr().out
    assert "no real discovery performance is viewed and no data/ source is read" in captured
    assert "synthetic panel:" in captured
    assert "loaded: instruments=" in captured
    # the cost bound is printed before the campaign's own numbers
    plan_at = captured.index("cost plan")
    campaign_at = captured.index("campaign: ")
    assert plan_at < campaign_at
    assert "upper_bound=" in captured
    assert "prompt_hash=" in captured
    assert "critic_version=llm-p1-critic-v1" in captured
    # the dry run is a P2 campaign path: it declares Phase 1's own block (E-P2-2), not a 0C one
    assert '"block": "phase1"' in captured
    assert '"provenance": "declared"' in captured
    assert '"manifest_null_reason": "no_seed_manifest_was_passed' in captured


def test_the_cost_bound_is_never_below_the_measured_cost(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], frozen_short_span: tuple[object, Path]
) -> None:
    """The printed bound is an upper bound: the measured model cost sits under it."""
    from decimal import Decimal

    _spec, spec_path = frozen_short_span
    assert (
        main(
            [
                "--mode",
                "dry-run",
                "--spec",
                str(spec_path),
                "--out-dir",
                str(tmp_path / "out"),
                "--allow-dirty",
            ]
        )
        == EXIT_OK
    )
    captured = capsys.readouterr().out
    bounds = [
        Decimal(row.split("upper_bound=")[1].split()[0])
        for row in captured.splitlines()
        if "upper_bound=" in row and "null" not in row
    ]
    assert bounds, "the plan printed no priced bound"
    # the fixture campaign's own cost, printed by the same run, must sit under the bound
    measured = [
        Decimal(row.split("model_cost_per_campaign=")[1].split()[0])
        for row in captured.splitlines()
        if "model_cost_per_campaign=" in row
    ]
    assert measured, "the dry run printed no measured model cost"
    for value in measured:
        assert value <= sum(bounds)


def _campaign_args(tmp_path: Path, spec_path: Path, **overrides: str) -> list[str]:
    """A ``--mode campaign`` argv whose declared sources are temporary (never ``data/``)."""
    args = {
        "--mode": "campaign",
        "--spec": str(spec_path),
        "--seed": "1",
        "--expected-block": "certification",
        "--world-id": "W-RD",
        "--design": "real_panel",
        "--registry": str(tmp_path / "registry.sqlite"),
        "--out-dir": str(tmp_path / "out"),
        "--membership-log": str(tmp_path / "log.jsonl.gz"),
        "--klines-manifest": str(tmp_path / "klines.json"),
        "--funding-manifest": str(tmp_path / "funding.json"),
        "--mark-manifest": str(tmp_path / "mark.json"),
        "--raw-root": str(tmp_path / "raw"),
        "--allow-dirty": "",
    }
    args.update(overrides)
    argv: list[str] = []
    for key, value in args.items():
        argv.extend([key] if value == "" else [key, value])
    return argv


def test_the_real_campaign_no_longer_refuses_at_the_declaration_boundary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], frozen_short_span: tuple[object, Path]
) -> None:
    """E-P2-1 ruled: the real row is declared, so the campaign proceeds to its declared sources."""
    _spec, spec_path = frozen_short_span
    assert main(_campaign_args(tmp_path, spec_path)) == EXIT_REFUSED
    captured = capsys.readouterr()
    assert "WORLD_NOT_DECLARED" not in captured.err
    assert "SOURCE_MISSING" in captured.err
    assert not (tmp_path / "registry.sqlite").exists()
    assert not (tmp_path / "out").exists()


def test_an_undeclared_world_still_refuses_before_any_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], frozen_short_span: tuple[object, Path]
) -> None:
    """The declaration boundary keeps its teeth: an id no index row declares refuses, typed."""
    _spec, spec_path = frozen_short_span
    assert main(_campaign_args(tmp_path, spec_path, **{"--world-id": "W-XX"})) == EXIT_REFUSED
    captured = capsys.readouterr()
    assert "WORLD_NOT_DECLARED" in captured.err
    assert not (tmp_path / "registry.sqlite").exists()
    assert not (tmp_path / "out").exists()


def test_a_real_panel_under_a_synthetic_world_id_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], frozen_short_span: tuple[object, Path]
) -> None:
    """A real-data run is never recorded under a synthetic world id (the bound must not see it)."""
    _spec, spec_path = frozen_short_span
    argv = _campaign_args(tmp_path, spec_path, **{"--world-id": "W-ZE", "--design": "zero_edge"})
    assert main(argv) == EXIT_REFUSED
    captured = capsys.readouterr()
    assert "REAL_PANEL_WORLD_MISMATCH" in captured.err
    assert not (tmp_path / "out").exists()


def test_the_cli_admits_the_three_declared_blocks() -> None:
    """E-P2-2 ruled: ``--expected-block`` admits calibration, certification and phase1."""
    from aiquant.phase1.cli import build_parser

    parser = build_parser()
    for block in ("calibration", "certification", "phase1"):
        assert parser.parse_args(["--expected-block", block]).expected_block == block
    with pytest.raises(SystemExit):  # argparse's own refusal (exit code 2)
        parser.parse_args(["--expected-block", "pilot"])


def test_the_campaign_refuses_without_its_declared_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], frozen_short_span: tuple[object, Path]
) -> None:
    """E-P2-2: the campaign's seed, block, world and design are declarations, never invented."""
    _spec, spec_path = frozen_short_span
    assert main(["--mode", "campaign", "--spec", str(spec_path)]) != EXIT_OK
    captured = capsys.readouterr()
    assert "needs --seed, --expected-block, --world-id and --design" in captured.out
    assert "phase1" in captured.out


def test_no_phase1_test_names_a_data_path() -> None:
    """The package's own rule: no P2 test reads (or names) the gitignored data zone."""
    forbidden = (
        "data" + "/reports",
        "data" + "/raw",
        "membership" + "_log.jsonl.gz",
        "klines" + "_manifest.json",
    )
    package = Path(__file__).resolve().parent
    scanned = 0
    for path in sorted(package.rglob("*.py")):
        scanned += 1
        text = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"{path.name} names {token!r}"
    assert scanned >= 5, "the scan must cover the package's own modules"
