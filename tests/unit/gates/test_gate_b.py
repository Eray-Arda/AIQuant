"""The Gate B record's content assertions (plan PB6; [G p.2, 15, 19, 34, 36]).

The record regenerates bit-identically from its inputs, and **that alone is not the acceptance**
(`docs/plan_phase0c.md` section 6 C6; the D122 lesson): these tests assert what the record may and
may not say — the [G p.34] B-row texts character for character, the parity tolerance actually
applied with the largest observed per-event residual and the materiality cap check, the [G p.19]
per-component decomposition verdicts and the unexplained-residual rule, the LTW-LIMITED exception
and every open exception on page one **and** in the appendix, the unsigned signature rows, and every
baseline verdict traced to the frozen artefacts.

Two layers:

* the **synthetic** layer builds a complete input tree under ``tmp_path`` (small artifacts matching
  the writers' documented schemas) and asserts the whole acceptance list over the assembled record —
  this is the layer that can run before the PB5 baselines exist;
* the **live** layer asserts the declared pins and the two ledger replays against the real
  repository, and (when the PB5 artifacts are present) that ``make gate-b`` refuses today by naming
  the missing frozen baselines rather than fabricating a record.

``_violations`` is the single predicate behind most of the synthetic assertions, and
``test_a_doctored_record_is_rejected`` proves it is not vacuous by feeding it mutated copies.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.gates import checks as ck
from aiquant.gates import crypto_checks as cc
from aiquant.gates import gate_a as ga
from aiquant.gates import gate_b as gb
from aiquant.gates.crypto_checks import (
    LedgerProgramReading,
    LedgerReplayReadings,
    ToleranceApplicationReadings,
    ToleranceBlockReadings,
)
from aiquant.gates.errors import GateAError, GateBError
from aiquant.gates.jsonschema_lite import SchemaError, validate_document

REPO = Path(__file__).resolve().parents[3]
SCHEMA_PATH = REPO / "reports/gate_b/record_schema.json"
GATE_C_SCHEMA = REPO / "reports/gate_c/record_schema.json"
REGISTER = REPO / "docs/exceptions.md"
TRACEABILITY = REPO / "docs/traceability.md"

#: The [G p.34] B-gate rows, transcribed independently of the builder (a second transcription is
#: the only way to catch a typo in the first).
G_P34_ROWS: Mapping[str, tuple[str, str]] = {
    "b1": (
        "Historical symbols, eligibility ledger, gap classification",
        "Restrict the sample or market branch explicitly.",
    ),
    "b2": (
        "Funding/mark/fee ledger, contract rounding, independent replay",
        "Block crypto strategy promotion.",
    ),
}

#: The replay digests, asserted against the live replay output below.
#: * pb3's ``OVERALL`` is stable at the D121 reading (its event hashes carry no spec field).
#: * pb4's report digest MOVED from the D121 reading ``c8c8fb43...`` to the value below when the
#:   spec gained the additive v3 `records` section: the pb4 report publishes ``spec_status`` and
#:   ``spec_sha256`` (``src/aiquant/crypto/ledger/pb4_report.py``), so its digest is a function of
#:   the spec version by construction. The fixtures, the arithmetic and the 648 pb4 oracle checks
#:   are unchanged (``make oracles``); the D121 value stays the v2-era acceptance reading.
PB3_OVERALL_SHA256 = "8707a61990479bc462f29fc393746977353c34411eba7d82f86b42cecf45ed98"
PB4_REPORT_SHA256 = "ef92f4260ab442092f41c46119f3ddf80fd0a96148d6bc1d367c08f464d86d4f"

#: The PB2 and account pins the verifier accepted (D116, D131), restated here so a silent edit of
#: the module's own table is caught by a second transcription.
ACCEPTED_PINS: Mapping[str, str] = {
    "reports/pb2/universe.json": (
        "ea417ba86fbab1d19a7fb3bf7d306569e505d7ea3bd2dbee67f42954c21c0cc7"
    ),
    "reports/pb2/universe.md": ("b1d9eca268c0a6deb5e1f4aa73511253713c2e9f09e7ff05694b561ec678f64d"),
    "reports/runner/account_performance.json": (
        "8b7eed17481cc8d00ceab8f268c1acbaf1ff00def2ea74053983683f0bc8b568"
    ),
    "reports/runner/account_performance.md": (
        "665e2a9da80c87b6ada6f329c416378e97cc88d413cf8fbacef5ad9740a09560"
    ),
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _page_one(markdown: str) -> str:
    head, separator, _ = markdown.partition("\n## Appendix\n")
    assert separator, "the record has no '## Appendix' heading"
    return head


def _appendix(markdown: str) -> str:
    _, separator, tail = markdown.partition("\n## Appendix\n")
    assert separator, "the record has no '## Appendix' heading"
    return tail


# --------------------------------------------------------------------------------------------------
# The synthetic input tree (small artifacts matching the writers' schemas)
# --------------------------------------------------------------------------------------------------
def _write(path: Path, payload: Mapping[str, Any]) -> None:
    _write_text(path, json.dumps(payload, sort_keys=True, indent=1) + "\n")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _pb1_source_by_instrument() -> Mapping[str, Any]:
    return {
        "adapter_commit": "0" * 40,
        "ambiguities": [{"note": "synthetic"}, {"note": "synthetic"}, {"note": "synthetic"}],
        "archive_vs_api": "the monthly archive and the REST endpoint agreed on the synthetic slice",
        "coverage": {
            "funding_without_klines": ["GAIBUSDT"],
            "klines_without_funding": ["A", "B"],
            "klines_without_mark": ["C"],
            "mark_without_klines": ["D"],
            "um_funding_rate_symbols": 3,
            "um_klines_symbols": 4,
            "um_mark_price_klines_symbols": 3,
        },
        "feeds": {
            "spot_klines": {"files": 2, "rows": 2, "row_count": 10, "symbols": 2},
            "um_funding_rate": {"files": 3, "rows": 3, "row_count": 30, "symbols": 3},
            "um_klines": {"files": 4, "rows": 4, "row_count": 40, "symbols": 4},
            "um_mark_price_klines": {"files": 3, "rows": 3, "row_count": 30, "symbols": 3},
        },
        "failures": [{"symbol": "X"}],
        "generated_at_utc": "2026-10-11T00:00:00Z",
        "instruments": [{"instrument_id": "binance_usdm:AAAUSDT"}],
        "metadata_evidence": [{"coverage": "current_only"}],
        "provider": "binance",
        "schema": "pb1_source_by_instrument_v1",
        "symbols_with_month_gaps": {"um_klines/AAAUSDT/monthly": ["2026-01"]},
    }


def _pb1_archive_manifest() -> Mapping[str, Any]:
    return {
        "adapter_commit": "0" * 40,
        "entries": [
            {
                "byte_size": 10,
                "checksum_verified": True,
                "feed": "um_klines",
                "period": "2023-12",
                "period_kind": "month",
                "row_count": 1,
                "row_count_basis": "caller_supplied",
                "schema_label": "binance-um-kline-12col-ms-v1",
                "schema_version": "binance-um-kline-12col-ms-v1",
                "sha256": "1" * 64,
                "snapshot_id": "binance-synthetic0001",
                "symbol": "AAAUSDT",
                "url": "https://example.invalid",
            }
        ],
        "failures": [],
        "generated_at_utc": "2026-10-11T00:00:00Z",
        "measurement": {
            "measured_files": 1,
            "measured_data_bytes": 10,
            "measured_checksum_bytes": 1,
            "workers": 2,
        },
        "provider": "binance",
        "schema": "pb1_archive_manifest_v1",
        "symbols": [{"symbol": "AAAUSDT"}],
    }


def _pb2_universe() -> Mapping[str, Any]:
    coverage = [
        {
            "absent_days_by_reason": {"no_trade": 2, "outage": 1},
            "archive_family": "perpetual",
            "first_period": "2024-01",
            "funding": True,
            "instrument_id": "binance_usdm:AAAUSDT",
            "klines": True,
            "last_period": "2026-09",
            "marks": True,
            "unusable_days": 1,
            "usable_days": 900,
        },
        {
            "absent_days_by_reason": {"terminated": 5},
            "archive_family": "settled_artifact",
            "first_period": "2021-01",
            "funding": False,
            "instrument_id": "binance_usdm:BBBSETTLED",
            "klines": False,
            "last_period": "2021-06",
            "marks": False,
            "unusable_days": 2,
            "usable_days": 0,
        },
        {
            "absent_days_by_reason": {},
            "archive_family": "dated_delivery",
            "first_period": "2021-01",
            "funding": False,
            "instrument_id": "binance_usdm:CCCUSDT_210625",
            "klines": False,
            "last_period": "2021-06",
            "marks": False,
            "unusable_days": 0,
            "usable_days": 0,
        },
    ]
    return {
        "bias_diagnostic": {"reconstructed_eligible_count": 1},
        "contract_family_counts": {
            "instruments": {"crypto_perpetual": 1, "quarterly": 1, "settled": 1},
            "rule": "synthetic",
        },
        "coverage": coverage,
        "definitions": {"membership": "synthetic"},
        "header": {
            "dataset": {
                "decisions": 3,
                "first_decision_day": "2024-01-01",
                "instruments": 3,
                "last_decision_day": "2024-01-03",
                "membership_log": {
                    "default_directory": "data/reports/pb2",
                    "file": "membership_log.jsonl.gz",
                    "note": "gitignored per-instrument detail",
                    "rows": 9,
                    "sha256": "2" * 64,
                },
            },
            "inputs": {
                "exchange_info": "3" * 64,
                "funding_archive_manifest": "4" * 64,
                "klines_archive_manifest": "5" * 64,
                "mark_archive_manifest": "6" * 64,
                "exchange_info_note": "synthetic snapshot",
            },
            "parameters": {"eligibility.max_contracts": 50},
            "spec": {
                "path": "specs/crypto_spec.yaml",
                "sha256": "0" * 64,
                "status": "FROZEN_v2",
            },
        },
        "instruments": [{"instrument_id": "binance_usdm:AAAUSDT"}],
        "limitations": ["synthetic limitation"],
        "per_decision": [{"counts": {"eligible": 1}}],
        "schema": "pb2_universe_audit_v1",
    }


def _pb5_baselines(spec_canonical: str, code_commit: str) -> Mapping[str, Any]:
    def source(label: str) -> Mapping[str, Any]:
        return {
            "cost_scenarios": {"x1": ["0"], "x2": ["0"], "x3": ["0"]},
            "denominator_label": label,
            "denominator_usd": "100000",
            "equity_usd": ["100000"],
            "label": f"synthetic {label}",
        }

    return {
        "aggregation": {
            "max_exact_aggregation_digits": 2000,
            "mode": "bounded",
            "note": (
                "at least one cross-day aggregate in this report was accumulated in decimal "
                "arithmetic at the declared precision"
            ),
            "precision": 30,
        },
        "baselines": {
            "carry": source("the committed capital 1.15E"),
            "trend": source("1.0 starting equity"),
            "venue_benchmark": source("1.0 (a return-space comparator)"),
            "xsmom": source("1.0 starting equity"),
        },
        "comparators": {"btc_buy_and_hold": {"return": "0"}, "cash": {"return": "0"}},
        "enduring_rule": "synthetic",
        "exceptions": [{"id": "E4"}, {"id": "E5"}],
        "forbidden_label_absent": True,
        "header": {
            "code_commit": code_commit,
            "code_commit_short": code_commit[:7],
            "cost_scenario": "declared conservative cost scenario (PD10)",
            "data_snapshots": {"exchange_info": "synthetic"},
            "decision_days": 2,
            "funding_coverage": {
                "baselines": {
                    "trend": {
                        "coverage": "7/9",
                        "settlements_expected": 9,
                        "settlements_found": 7,
                        "settlements_missing": 2,
                    }
                },
                "definition": "the settlements the run's own funding reads touched",
            },
            "eligible_source": "the PB2 eligibility ledger",
            "report": "pb5_crypto_baselines",
            "sample_dates": "2024-01-01 .. 2024-01-03",
            "source_digest": "7" * 64,
            "spec_canonical_json_sha256": spec_canonical,
            "spec_file_sha256": spec_canonical,
            "spec_path": "specs/crypto_spec.yaml",
            "spec_status": "FROZEN_v2",
            "venue": "binance_usdm (linear stablecoin-margined perpetuals)",
            "verdict_label": "VENUE ADAPTATION (venue, sample and specification version stated)",
        },
        "labels": {
            "verdict": "VENUE ADAPTATION (venue, sample and specification version stated)",
            "size_or_liquidity": (
                "a liquidity sort, never the LTW size factor; true size replication reported "
                "unavailable ([G p.15])"
            ),
        },
        "packets": {},
    }


def _pb5_freeze(spec_canonical: str, code_commit: str) -> Mapping[str, Any]:
    return {
        "annualization_convention": "daily mean x 365",
        "baselines": {
            name: {
                "canonical_hash": hashlib.sha256(name.encode()).hexdigest(),
                "module": f"src/aiquant/crypto/baselines/{name}.py",
                "module_expected": f"src/aiquant/crypto/baselines/{name}.py",
            }
            for name in ("carry", "trend", "venue_benchmark", "xsmom")
        },
        "code_commit": code_commit,
        "code_commit_short": code_commit[:7],
        "comparators": {"btc_buy_and_hold": {"return": "0"}},
        "cost_scenario_label": "declared conservative cost scenario (PD10)",
        "data_snapshots": {
            "exchange_info": {"path": "/snapshots/exchangeinfo.json", "snapshot_id": "binance-aa"},
            "funding_manifest": {
                "path": "/snapshots/funding.json",
                "sha256": "8" * 64,
                "snapshot_ids": ["binance-fb"],
            },
            "klines_manifest": {
                "path": "/snapshots/klines.json",
                "sha256": "9" * 64,
                "snapshot_ids": ["binance-ka", "binance-kb"],
            },
            "source_digest": "7" * 64,
        },
        "denominators": {
            "carry": "the committed capital 1.15E",
            "trend": "1.0 starting equity",
            "venue_benchmark": "1.0 (a return-space comparator)",
            "xsmom": "1.0 starting equity",
        },
        "frozen_at_utc": "2026-10-12T00:00:00Z",
        "frozen_before_search": True,
        "spec_canonical_json_sha256": spec_canonical,
        "spec_file_sha256": spec_canonical,
        "spec_path": "specs/crypto_spec.yaml",
        "spec_status": "FROZEN_v2",
    }


def _account_performance() -> Mapping[str, Any]:
    return {
        "header": {"code_commit": "d" * 40, "run_kind": "real_data"},
        "schema": "runner_phase2b_account_v1",
        "summary": {
            "complete_runs": 2,
            "engine_raises": {"total": 0},
            "flat_segments": 2,
            "runs": 2,
            "segments": 4,
        },
    }


def _register_text() -> str:
    header = (
        "| ID | opened_on | missing evidence | claim prevented | work still permitted | "
        "fallback | closure condition | gate / WP | closed_on | closure_evidence |\n"
        "|---|---|---|---|---|---|---|---|---|---|\n"
    )
    rows = (
        "| E1 | 2026-10-05 | synthetic equity vintage | a PIT equity claim | the crypto work | "
        "the exploratory panel | a vintage is acquired | A2, A3 / WP4 | | |\n"
        "| E4 | 2026-10-11 | no PIT market-cap panel and no author data/code | exact LTW "
        "replication | the venue adaptation, labelled VENUE ADAPTATION | VENUE ADAPTATION labels "
        "on every verdict | a trustworthy PIT market-cap panel | B1 / PB2, PB5, PB6 | | |\n"
        "| E5 | 2026-10-11 | no sub-hourly bars are acquired in 0B | fine-grained fill and delay "
        "realism | the PD20 bar-level delay stress | the declared PD20 fill instant | sub-hourly "
        "data acquired | B2 / PB3, PB4, PB6 | | |\n"
    )
    return header + rows


def _traceability_text() -> str:
    header = (
        "| ID | [G] provision | [G] page | Plan WP | Planned module | Planned test location | "
        "Status |\n"
        "|---|---|---|---|---|---|---|\n"
    )
    rows = (
        "| T97 | the LTW literature anchor | 15 | PB6 | `gates/gate_b.py` | `integration/` | "
        "planned |\n"
        "| T133 | the B1/B2 rows | 34 | PB6 | `gates/gate_b.py` | `integration/` | planned |\n"
        "| T900 | an unrelated 0A provision | 9 | WP8 | `audit/` | `unit/` | done |\n"
    )
    return header + rows


def _fake_spec(source: Path, target: Path, status: str = "FROZEN_v3") -> None:
    text = source.read_text(encoding="utf-8")
    if status != "FROZEN_v3":
        text = text.replace('value: "FROZEN_v3"', f'value: "{status}"', 1)
        assert status in text
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _pin(root: Path, relative: str) -> gb.PinnedInput:
    return gb.PinnedInput(
        path=relative,
        sha256=_sha256(root / relative),
        recorded_in="the synthetic test tree",
        produced_by="the test",
    )


def _synthetic_pins(root: Path) -> tuple[gb.PinnedInput, ...]:
    return tuple(
        _pin(root, relative)
        for relative in (
            "reports/pb1/source_by_instrument.json",
            "reports/pb1/source_by_instrument.md",
            "reports/pb1/archive_manifest.json",
            "reports/pb2/universe.json",
            "reports/pb2/universe.md",
            "reports/runner/account_performance.json",
            "reports/runner/account_performance.md",
            "reports/pb5/baselines.json",
            "reports/pb5/baselines.md",
            "reports/pb5/baseline_freeze.json",
        )
    )


def _write_fake_tree(root: Path, status: str = "FROZEN_v3") -> str:
    """Write a complete synthetic input tree; return the spec's canonical digest."""
    _fake_spec(REPO / "specs/crypto_spec.yaml", root / "specs/crypto_spec.yaml", status)
    code_commit = "a" * 40
    spec_canonical = "b" * 64
    _write(root / "reports/pb1/source_by_instrument.json", _pb1_source_by_instrument())
    _write_text(root / "reports/pb1/source_by_instrument.md", "# synthetic\n")
    _write(root / "reports/pb1/archive_manifest.json", _pb1_archive_manifest())
    _write(root / "reports/pb2/universe.json", _pb2_universe())
    _write_text(root / "reports/pb2/universe.md", "# synthetic\n")
    _write(root / "reports/runner/account_performance.json", _account_performance())
    _write_text(root / "reports/runner/account_performance.md", "# synthetic\n")
    _write(root / "reports/pb5/baselines.json", _pb5_baselines(spec_canonical, code_commit))
    _write_text(root / "reports/pb5/baselines.md", "# synthetic\n")
    _write(root / "reports/pb5/baseline_freeze.json", _pb5_freeze(spec_canonical, code_commit))
    _write_text(root / "docs/exceptions.md", _register_text())
    _write_text(root / "docs/traceability.md", _traceability_text())
    _write_text(root / "uv.lock", "# synthetic lock\n")
    _write_text(root / "pyproject.toml", '[project]\nname = "aiquant"\nversion = "0.0.1"\n')
    _write_text(root / "src/aiquant/__init__.py", "# synthetic package\n")
    return spec_canonical


def _programs_overall(programs: Sequence[LedgerProgramReading]) -> str:
    """The pb3 command's own OVERALL construction: sha256 of ``"<program>:<digest>"`` lines."""
    joined = "\n".join(f"{row.program}:{row.digest}" for row in programs)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _synthetic_checks() -> tuple[ck.CheckResult, ...]:
    """Six recorded check results of the declared ids, in the declared order."""
    results: list[ck.CheckResult] = []
    for index, spec in enumerate(cc.CRYPTO_CHECKS):
        pins: tuple[tuple[str, str], ...] = ()
        if spec.id == "pb3_ledger_replay":
            pins = (("overall_sha256", _synthetic_pb3_overall()),)
        elif spec.id in ("pb4_tolerance_replay", "pb4_tolerance_block"):
            pins = (("report_digest", PB4_REPORT_SHA256),)
        results.append(
            ck.CheckResult(
                id=spec.id,
                argv=(ck.INTERPRETER_LABEL, *spec.argv),
                evidence_sha256=tuple(
                    (relative, hashlib.sha256(relative.encode()).hexdigest())
                    for relative in spec.evidence
                ),
                manifests=tuple(
                    ck.ManifestResult(
                        path=f"{directory}/MANIFEST.sha256",
                        sha256=hashlib.sha256(directory.encode()).hexdigest(),
                        files=2,
                    )
                    for directory in spec.manifests
                ),
                exit_code=0,
                checks=10 + index,
                pins=pins,
                marker=spec.success_marker,
                stdout_sha256=hashlib.sha256(spec.id.encode()).hexdigest(),
            )
        )
    return tuple(results)


def _synthetic_pb3_overall() -> str:
    """The synthetic pb3 programs' own overall digest (the fake is internally consistent)."""
    zero = Fraction(0)
    tiny = Fraction(1, 10**11)
    return _programs_overall(
        (
            _program(
                "s1_long",
                tiny,
                Fraction(1, 100) * 4,
                {
                    "timing": zero,
                    "fills": zero,
                    "rounding": zero,
                    "costs": tiny / 2,
                    "margin_events": zero,
                    "unexplained": tiny / 2,
                },
            ),
            _program(
                "s2_short",
                tiny / 2,
                Fraction(1, 100) * 2,
                {
                    "timing": zero,
                    "fills": zero,
                    "rounding": zero,
                    "costs": zero,
                    "margin_events": zero,
                    "unexplained": tiny / 2,
                },
            ),
        )
    )


def _program(
    name: str, residual: Fraction, tolerance: Fraction, decomposition: Mapping[str, Fraction]
) -> LedgerProgramReading:
    return LedgerProgramReading(
        program=name,
        digest=hashlib.sha256(name.encode()).hexdigest(),
        largest_single_event_residual=residual,
        largest_single_event_index=3,
        total_residual=residual,
        applied_tolerance=tolerance,
        verdict="PASS",
        decomposition={**decomposition, "total": residual},
    )


def _synthetic_readings() -> Mapping[str, Any]:
    small = Fraction(1, 100)
    zero = Fraction(0)
    tiny = Fraction(1, 10**11)
    return {
        "pb3": LedgerReplayReadings(
            family="pb3",
            regime="small_fixture",
            overall_sha256=_synthetic_pb3_overall(),
            programs=(
                _program(
                    "s1_long",
                    tiny,
                    small * 4,
                    {
                        "timing": zero,
                        "fills": zero,
                        "rounding": zero,
                        "costs": tiny / 2,
                        "margin_events": zero,
                        "unexplained": tiny / 2,
                    },
                ),
                _program(
                    "s2_short",
                    tiny / 2,
                    small * 2,
                    {
                        "timing": zero,
                        "fills": zero,
                        "rounding": zero,
                        "costs": zero,
                        "margin_events": zero,
                        "unexplained": tiny / 2,
                    },
                ),
            ),
        ),
        "pb4": ToleranceApplicationReadings(
            digest=PB4_REPORT_SHA256,
            events=3,
            applied_total_tolerance=Fraction(10),
            verdict="PASS",
            cost_scenario="10 bp/side (1x/2x/3x) declared scenario, not a venue fee quote",
            capacity="synthetic median 12000000 -> cap 12000",
            class_iii="164 vs 188 (sensitivity 24)",
            carry_stress_survives=True,
            carry_transfer_from_spot=Fraction(0),
            trend="refused (synthetic)",
        ),
        "pb4_block": ToleranceBlockReadings(
            digest=PB4_REPORT_SHA256,
            events=3,
            sum_of_per_event_bounds=Fraction(8401, 100),
            materiality_cap=Fraction(10),
            mean_account_equity=Fraction(100000),
            applied_total_tolerance=Fraction(10),
            per_event_bounds_satisfied=True,
            cap_exceeded=False,
            unexplained_events=(),
            verdict="PASS",
        ),
    }


@pytest.fixture
def fake_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "fake-repo"
    _write_fake_tree(root)
    monkeypatch.setattr(gb, "code_commit", lambda repo_root, allow_dirty=False: "a" * 40)
    return root


@pytest.fixture
def bundle(fake_repo: Path) -> gb.EvidenceBundle:
    return gb.collect_evidence(
        fake_repo,
        inputs=_synthetic_pins(fake_repo),
        spec_path=fake_repo / "specs/crypto_spec.yaml",
        checks=(),
        suite_specs=(),
        allow_dirty=True,
    )


@pytest.fixture
def assembled(bundle: gb.EvidenceBundle) -> gb.EvidenceBundle:
    """The bundle with the recorded checks, the parsed replays and the cited suites."""
    suites = tuple(
        gb.SuiteResult(path=path, collected=10, role=role) for path, role in gb.TEST_SUITES
    )
    return _replace(
        bundle, checks=_synthetic_checks(), replays=_synthetic_readings(), suites=suites
    )


def _replace(bundle: gb.EvidenceBundle, **changes: Any) -> gb.EvidenceBundle:
    import dataclasses

    return dataclasses.replace(bundle, **changes)


@pytest.fixture
def record(assembled: gb.EvidenceBundle) -> dict[str, Any]:
    return gb.build_record(assembled)


# --------------------------------------------------------------------------------------------------
# The content predicate
# --------------------------------------------------------------------------------------------------
def _violations(record: Mapping[str, Any], markdown: str) -> list[str]:
    """Every content assertion the record must satisfy, as a list of violations."""
    problems: list[str] = []

    # 1. The record conforms to its own fixed schema.
    try:
        validate_document(dict(record), SCHEMA_PATH)
    except SchemaError as exc:
        problems.append(f"schema: {exc}")

    # 2. The [G p.34] B rows, character for character.
    ledger = _mapping(record["gate_ledger"])
    for key, (evidence, missing) in G_P34_ROWS.items():
        row = _mapping(ledger[key])
        if row["required_evidence"] != evidence:
            problems.append(f"{key}.required_evidence: {row['required_evidence']!r}")
        if row["decision_if_missing"] != missing:
            problems.append(f"{key}.decision_if_missing: {row['decision_if_missing']!r}")
        triggered = row["verdict"] == "not_satisfied"
        if row["decision_if_missing_triggered"] != triggered:
            problems.append(f"{key}: the decision flag disagrees with the verdict")
        if not row["evidence"]:
            problems.append(f"{key}: no evidence")

    # 3. The engine agreement: the tolerance applied, the largest residual, the cap check.
    agreement = _mapping(record["engine_agreement"])
    tolerance = _mapping(agreement["tolerance_applied"])
    if tolerance["small_fixture_cash_abs_usd"] != "0.01":
        problems.append("the small-fixture tolerance is not $0.01 ([G p.19])")
    if tolerance["materiality_cap_bp_of_mean_equity"] != 1:
        problems.append("the materiality cap is not 1 bp of mean equity")
    if agreement["unexplained_residuals_block_promotion"] is not True:
        problems.append("the record does not state that unexplained residuals block promotion")
    if not agreement["unexplained_rule"]:
        problems.append("the unexplained-residual rule text is empty")
    largest = _mapping(agreement["largest_observed_per_event_residual"])
    measured = max(
        _fraction(row["largest_single_event_residual"])
        for row in _mapping(record["engine_agreement"])["replays"]
    )
    if _fraction(largest["decimal"]) != measured:
        problems.append("the published largest residual is not the maximum over the programs")
    if not largest["within_applied_tolerance"]:
        problems.append("the largest residual is not inside its applied tolerance")
    cap = _mapping(agreement["materiality_cap_check"])
    if _fraction(cap["applied_total_tolerance"]) <= 0:
        problems.append("the materiality cap check carries no applied tolerance")
    if _fraction(cap["materiality_cap_usd"]) != Fraction(1, 10_000) * _fraction(
        cap["mean_account_equity_usd"]
    ):
        problems.append("the materiality cap is not 1 bp x mean account equity")
    if _fraction(cap["applied_total_tolerance"]) != min(
        _fraction(cap["sum_of_per_event_bounds"]), _fraction(cap["materiality_cap_usd"])
    ):
        problems.append("the applied tolerance is not min(sum of bounds, materiality cap)")
    if cap["cap_binding"] != (
        _fraction(cap["materiality_cap_usd"]) <= _fraction(cap["sum_of_per_event_bounds"])
    ):
        problems.append("the cap-binding flag disagrees with the report's own figures")
    problems.extend(
        f"the materiality cap check's {key} is not a boolean"
        for key in ("per_event_bounds_satisfied", "cap_exceeded")
        if not isinstance(cap[key], bool)
    )
    if not _mapping(agreement["replay_stress_readings"])["cost_scenario"]:
        problems.append("the pb4 replay's stress readings are empty")
    reading = _mapping(agreement["agreement_reading"])
    if reading["status"] != "recorded_for_ratification" or not reading["measured_basis"]:
        problems.append("the [G p.19] agreement reading is not recorded for ratification")

    # 4. The difference decomposition: a verdict per component plus the residual term.
    decomposition = _mapping(agreement["difference_decomposition"])
    components = [_mapping(row) for row in _sequence(decomposition["components"])]
    if [row["component"] for row in components] != [
        "timing",
        "fills",
        "rounding",
        "costs",
        "margin_events",
    ]:
        problems.append("the decomposition does not carry the five [G p.19] components in order")
    residual = [_mapping(row) for row in _sequence(decomposition["residual_term"])]
    if [row["component"] for row in residual] != ["unexplained"]:
        problems.append("the decomposition carries no unexplained residual term")
    replays = [_mapping(row) for row in _sequence(agreement["replays"])]
    # F1: the unexplained term counts by MAGNITUDE — a signed residual beyond the tolerance
    # (components can over-explain) is not "within" it, whatever its sign.
    inside_tolerance = all(
        row["verdict"] == "PASS"
        and _fraction(row["total_residual"]) <= _fraction(row["applied_tolerance"])
        and abs(_fraction(_mapping(row["decomposition"])["unexplained"]))
        <= _fraction(row["applied_tolerance"])
        for row in replays
    )
    for row in (*components, *residual):
        measured = _fraction(row["measured_max_abs_decimal"])
        if measured == 0:
            expected = "no_measured_difference"
        elif inside_tolerance:
            expected = "within_the_applied_tolerance"
        else:
            expected = "exceeds_the_applied_tolerance_blocks_promotion"
        if row["verdict"] != expected:
            problems.append(
                f"component {row['component']}: verdict {row['verdict']!r} does not follow from "
                f"the measured {row['measured_max_abs_decimal']} (expected {expected!r})"
            )
        if not row["basis"]:
            problems.append(f"component {row['component']}: empty basis")
    if decomposition["blocks_promotion"] and decomposition["verdict"] != (
        "blocked_pending_investigation"
    ):
        problems.append("a blocking decomposition is not marked blocked_pending_investigation")
    finer = _mapping(agreement["finer_data_replay"])
    if (finer["status"], finer["exception"]) != ("unavailable", "E5"):
        problems.append("the finer-data replay is not carried as unavailable/E5")

    # 5. Every baseline verdict traces to the frozen artefacts.
    verdicts = _mapping(record["baseline_verdicts"])
    if verdicts["verdict_label"] != "VENUE ADAPTATION":
        problems.append("the verdict label is not VENUE ADAPTATION")
    spec_canonical = _mapping(record["source_manifest"])["frozen_baselines"][
        "spec_canonical_json_sha256"
    ]
    code_commit = _mapping(record["source_manifest"])["frozen_baselines"]["code_commit"]
    names = []
    published_ids = sorted(set(_snapshot_ids_in_record(record)))
    for row in _sequence(verdicts["baselines"]):
        node = _mapping(row)
        names.append(node["name"])
        trace = _mapping(node["traces_to"])
        if trace["spec_canonical_sha256"] != spec_canonical:
            problems.append(f"baseline {node['name']}: the spec hash does not trace to the freeze")
        if trace["code_commit"] != code_commit:
            problems.append(f"baseline {node['name']}: the commit does not trace to the freeze")
        if trace["snapshot_ids_count"] < 1:
            problems.append(f"baseline {node['name']}: no snapshot id")
        if trace["snapshot_ids_count"] != len(published_ids):
            problems.append(f"baseline {node['name']}: the id count disagrees with data_snapshots")
        if trace["snapshot_ids_sha256"] != _ids_digest(published_ids):
            problems.append(f"baseline {node['name']}: the id digest disagrees with the ids")
        if trace["snapshot_ids_rule"] != gb.SNAPSHOT_ID_RULE:
            problems.append(f"baseline {node['name']}: the id-digest rule drifted")
        if trace["snapshot_ids_in"] != "source_manifest.data_snapshots":
            problems.append(f"baseline {node['name']}: the ids pointer drifted")
    if sorted(names) != sorted(gb.BASELINE_NAMES):
        problems.append(f"the record does not carry the four baselines: {names}")
    if verdicts["forbidden_label_absent"] is not True:
        problems.append("the forbidden label is not asserted absent ([G p.15])")
    aggregation = verdicts["aggregation"]
    if aggregation is not None and (
        not aggregation["mode"] or not aggregation["reading_rule"] or aggregation["precision"] < 1
    ):
        problems.append("the report's aggregation record is not published with its reading rule")
    coverage = verdicts["funding_coverage"]
    if coverage is not None and (
        not coverage["definition"] or not coverage["reading_rule"] or not coverage["baselines"]
    ):
        problems.append("the report's funding coverage is not published with its reading rule")

    # 6. The literature anchor and the definition sheet.
    anchor = _mapping(record["literature_anchor"])
    if anchor["citation"]["reference"] != gb.G_P39_S13:
        problems.append("the [S13] citation is not the [G p.39] text")
    if anchor["numerical_reconstruction_attempted"] is not False:
        problems.append("a numerical reconstruction is claimed")
    if anchor["liquidity_sort_rule"] != gb.G_P15_SIZE_DATA:
        problems.append("the liquidity-sort rule is not the [G p.15] text")
    sheet = _mapping(anchor["definition_sheet"])
    if [row["field"] for row in _sequence(sheet["fields"])] != list(gb.DEFINITION_SHEET_FIELDS):
        problems.append("the definition sheet does not carry the eight [G p.15] fields")
    if not anchor["what_prevents_replication"]:
        problems.append("the record does not state what prevents replication")

    # 7. Every exception appears on page one and in the appendix, in the narrow form.
    head = _page_one(markdown)
    tail = _appendix(markdown)
    exceptions = [_mapping(row) for row in _sequence(record["exceptions"])]
    assert exceptions, "the record carries no exception"
    for exception in exceptions:
        problems.extend(
            f"{exception['id']}.{field}: empty"
            for field in (
                "missing_evidence",
                "claim_prevented",
                "work_still_permitted",
                "fallback",
                "closure_condition",
            )
            if not exception[field]
        )
        for section, text in (("page one", head), ("appendix", tail)):
            if f"`{exception['id']}`" not in text:
                problems.append(f"{exception['id']}: absent from {section}")
    register_rows = [row["id"] for row in exceptions if row["register_row"]]
    local_rows = [row["id"] for row in exceptions if not row["register_row"]]
    if any(re.fullmatch(r"E[0-9]+", row_id) is None for row_id in register_rows):
        problems.append(f"a register row is not named E<n>: {register_rows}")
    if any(not row_id.startswith("L-") for row_id in local_rows):
        problems.append(f"a record-local row is not named L-*: {local_rows}")
    for exception in exceptions:
        if exception["closed_on"] and not exception["closure_evidence"]:
            problems.append(f"{exception['id']}: closed with no closure evidence")
        if exception["closure_evidence"] and not exception["closed_on"]:
            problems.append(f"{exception['id']}: closure evidence without a closure date")

    # 7b. The spec addendum is cited, and the frozen pair's prior version stays explicit.
    crypto = _mapping(_mapping(record["source_manifest"])["crypto_spec"])
    frozen_baselines = _mapping(_mapping(record["source_manifest"])["frozen_baselines"])
    form = _mapping(crypto["records_manifest_form"])
    if not form["keys"] or form["file"] != "reports/pb5/baseline_freeze.json":
        problems.append("the spec's records.manifest_form section is not cited")
    lineage = _mapping(crypto["prior_version_provenance"])
    if lineage["live_status"] != crypto["status"]:
        problems.append("the lineage's live status disagrees with the spec status")
    if lineage["frozen_pair_status"] != frozen_baselines["spec_status"]:
        problems.append("the lineage's frozen-pair status disagrees with the freeze")
    if lineage["frozen_pair_canonical_sha256"] != frozen_baselines["spec_canonical_json_sha256"]:
        problems.append("the lineage's frozen-pair hash disagrees with the freeze")
    if not _mapping(record["baseline_verdicts"])["spec_version_note"]:
        problems.append("the frozen pair's spec-version note is empty")

    # 8. No signature row carries a value, and the record is unsigned.
    sign_offs = [_mapping(row) for row in _sequence(record["sign_offs"])]
    if {row["role"] for row in sign_offs} != {
        "data_reviewer",
        "implementation_reviewer",
        "statistical_reviewer",
        "final_reviewer",
    }:
        problems.append("the four [G p.34] roles are not the ones recorded")
    for row in sign_offs:
        if row["signature_status"] != gb.SIGNOFF_MARKER:
            problems.append(f"sign_off {row['role']}: marker missing")
        if row["signed_by"] is not None or row["signed_on_utc"] is not None:
            problems.append(f"sign_off {row['role']}: carries a signature value")
    if record["record_status"] != "awaiting_controller_signature":
        problems.append("the record is not awaiting the controller's signature")
    if _mapping(record["decision"])["signed_by_controller"] is not False:
        problems.append("the decision claims a signature")

    # 9. The decision is derived from the rows, and the [G] statements are carried.
    decision = _mapping(record["decision"])
    if decision["b_row_verdicts"] != {
        key: _mapping(ledger[key])["verdict"] for key in ("b1", "b2")
    }:
        problems.append("the decision's row verdicts disagree with the ledger")
    failing = sorted(
        key for key, verdict in decision["b_row_verdicts"].items() if verdict == "not_satisfied"
    )
    if decision["decision_if_missing_triggered"] != failing:
        problems.append("the decision-if-missing flag disagrees with the row verdicts")
    if decision["b_rows_not_fully_satisfied"] != [
        key for key, verdict in sorted(decision["b_row_verdicts"].items()) if verdict != "satisfied"
    ]:
        problems.append("b_rows_not_fully_satisfied disagrees with the row verdicts")
    expected = (
        gb.OUTCOME_BLOCK
        if "b2" in failing
        else gb.OUTCOME_RESTRICT
        if "b1" in failing
        else gb.OUTCOME_ACCEPT
    )
    if decision["outcome"] != expected:
        problems.append(f"the outcome {decision['outcome']!r} is not derived from the rows")
    if decision["insufficient_evidence_rule"] != gb.G_P2_INSUFFICIENT:
        problems.append("the [G p.2] insufficiency rule is not carried")
    if record["enduring_rule"] != gb.G_P36_ENDURING:
        problems.append("the enduring rule is not the [G p.36] text verbatim")
    if not _mapping(record["limitations"])["ltw_limited"]:
        problems.append("the LTW limitation statement is empty")

    # 10. Page-one presence of the load-bearing statements.
    for label, text in (
        ("the decision", expected),
        ("the enduring rule", gb.G_P36_ENDURING),
        ("the LTW verdict", gb.G_P15_VERDICT),
        ("the insufficiency rule", gb.G_P2_INSUFFICIENT),
    ):
        if text not in head:
            problems.append(f"page one does not carry {label}")
    problems.extend(
        f"page one does not carry the {key} decision-if-missing text"
        for key in ("b1", "b2")
        if _mapping(ledger[key])["decision_if_missing"] not in head
    )
    return problems


def _snapshot_ids_in_record(record: Mapping[str, Any]) -> list[str]:
    """Every snapshot id the record's own data_snapshots block carries."""
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, Mapping):
            for key, value in node.items():
                if key == "snapshot_id" and isinstance(value, str):
                    found.append(value)
                elif key == "snapshot_ids" and isinstance(value, list):
                    found.extend(str(item) for item in value)
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(_mapping(record["source_manifest"])["data_snapshots"])
    return found


def _ids_digest(ids: Sequence[str]) -> str:
    """The record's own published rule for a snapshot-id list."""
    return hashlib.sha256("\n".join(sorted(ids)).encode("utf-8")).hexdigest()


def _fraction(text: Any) -> Fraction:
    from decimal import Decimal

    return Fraction(Decimal(str(text)))


def _mapping(node: Any) -> Mapping[str, Any]:
    assert isinstance(node, Mapping), f"expected an object, got {type(node).__name__}"
    return node


def _sequence(node: Any) -> Sequence[Any]:
    assert isinstance(node, Sequence)
    assert not isinstance(node, (str, bytes))
    return node


# --------------------------------------------------------------------------------------------------
# The acceptance list over the assembled synthetic record
# --------------------------------------------------------------------------------------------------
def test_the_synthetic_record_has_no_content_violation(record: dict[str, Any]) -> None:
    problems = _violations(record, gb.render_markdown(record))
    assert problems == []


def test_the_record_conforms_to_its_schema(record: dict[str, Any]) -> None:
    validate_document(dict(record), SCHEMA_PATH)


def test_the_b_rows_carry_the_exact_p34_texts(record: dict[str, Any]) -> None:
    for key, (evidence, missing) in G_P34_ROWS.items():
        row = record["gate_ledger"][key]
        assert row["required_evidence"] == evidence, key
        assert row["decision_if_missing"] == missing, key
    assert record["gate_ledger"]["b1"]["gate"] == "B1: market data"
    assert record["gate_ledger"]["b2"]["gate"] == "B2: mechanics"


def test_the_parity_tolerance_and_the_largest_residual_are_published(
    record: dict[str, Any],
) -> None:
    agreement = record["engine_agreement"]
    tolerance = agreement["tolerance_applied"]
    assert tolerance["small_fixture_cash_abs_usd"] == "0.01"
    assert tolerance["per_event_bound"].startswith("max(0.01_usd, 2_x_lot_step_notional")
    assert tolerance["materiality_cap_bp_of_mean_equity"] == 1
    largest = agreement["largest_observed_per_event_residual"]
    assert largest["program"] == "s1_long"
    assert largest["decimal"] == "0.00000000001"
    assert largest["within_applied_tolerance"] is True
    assert agreement["applied_tolerances"]["count"] == 2
    assert agreement["applied_tolerances"]["max_decimal"] == "0.04"


def test_the_materiality_cap_check_is_derived_from_the_spec_and_the_replay(
    record: dict[str, Any],
) -> None:
    cap = record["engine_agreement"]["materiality_cap_check"]
    assert cap["events"] == 3
    assert cap["verdict"] == "PASS"
    # 1 bp of the frozen starting equity ($100,000, PD21) is $10 = the applied tolerance here
    assert cap["mean_account_equity_usd"] == "100000"
    assert cap["materiality_cap_usd"] == "10"
    assert cap["applied_total_tolerance"] == "10"
    assert cap["cap_binding"] is True


def test_the_decomposition_has_a_verdict_per_component(record: dict[str, Any]) -> None:
    decomposition = record["engine_agreement"]["difference_decomposition"]
    assert [row["component"] for row in decomposition["components"]] == [
        "timing",
        "fills",
        "rounding",
        "costs",
        "margin_events",
    ]
    assert [row["component"] for row in decomposition["residual_term"]] == ["unexplained"]
    by_name = {row["component"]: row for row in decomposition["components"]}
    assert by_name["timing"]["verdict"] == "no_measured_difference"
    assert by_name["fills"]["verdict"] == "no_measured_difference"
    assert by_name["costs"]["verdict"] == "within_the_applied_tolerance"
    assert decomposition["verdict"] == "verified"
    assert decomposition["blocks_promotion"] is False


def test_unexplained_residuals_block_promotion_is_stated(record: dict[str, Any]) -> None:
    agreement = record["engine_agreement"]
    assert agreement["unexplained_residuals_block_promotion"] is True
    assert "Unexplained P&L residuals block promotion." in agreement["unexplained_rule"]
    assert "broad Sharpe agreement rule is not enough" in agreement["broad_sharpe_rule"]
    assert "block" in agreement["unexplained_rule"]


def test_a_blocking_decomposition_blocks_promotion_in_the_decision(
    assembled: gb.EvidenceBundle,
) -> None:
    """The [G p.19] rule is operative: a residual outside the tolerance flips the B2 row.

    The record still carries the block (the [G p.34] B2 remedy is 'Block crypto strategy
    promotion.', which *is* this record's decision then), it does not silently report agreement.
    """
    readings = _synthetic_readings()
    pb3: LedgerReplayReadings = readings["pb3"]
    broken = LedgerReplayReadings(
        family=pb3.family,
        regime=pb3.regime,
        overall_sha256=pb3.overall_sha256,
        programs=tuple(
            _replace_program(row, verdict="BLOCKED") if index == 0 else row
            for index, row in enumerate(pb3.programs)
        ),
    )
    bundle = _replace(assembled, replays={**readings, "pb3": broken})
    blocked = gb.build_record(bundle)
    validate_document(blocked, SCHEMA_PATH)
    assert blocked["engine_agreement"]["difference_decomposition"]["verdict"] == (
        "blocked_pending_investigation"
    )
    assert blocked["engine_agreement"]["difference_decomposition"]["blocks_promotion"] is True
    assert blocked["gate_ledger"]["b2"]["verdict"] == "not_satisfied"
    assert blocked["gate_ledger"]["b2"]["decision_if_missing_triggered"] is True
    assert blocked["decision"]["outcome"] == gb.OUTCOME_BLOCK
    assert blocked["decision"]["decision_if_missing_triggered"] == ["b2"]
    page_one = _page_one(gb.render_markdown(blocked))
    assert "Block crypto strategy promotion." in page_one
    assert gb.OUTCOME_BLOCK in page_one
    assert _violations(blocked, gb.render_markdown(blocked)) == []


def _replace_program(row: LedgerProgramReading, **changes: Any) -> LedgerProgramReading:
    import dataclasses

    return dataclasses.replace(row, **changes)


def test_the_b1_decision_if_missing_text_is_the_outcome_when_b1_fails(
    assembled: gb.EvidenceBundle,
) -> None:
    """A B1 row that is not satisfied yields the [G p.34] B1 remedy as the outcome."""
    ledger = gb._gate_ledger(assembled)
    ledger["b1"] = {
        **ledger["b1"],
        "verdict": "not_satisfied",
        "decision_if_missing_triggered": True,
    }
    decision = gb._decision(ledger)
    assert decision["outcome"] == gb.OUTCOME_RESTRICT
    assert decision["decision_if_missing_triggered"] == ["b1"]


def test_every_open_exception_is_on_page_one_and_in_the_appendix(
    record: dict[str, Any], fake_repo: Path
) -> None:
    markdown = gb.render_markdown(record)
    head = _page_one(markdown)
    tail = _appendix(markdown)
    register = {row.id for row in gb.read_register(fake_repo / "docs/exceptions.md")}
    carried = {row["id"] for row in record["exceptions"] if row["register_row"]}
    assert carried == register
    assert "E4" in carried
    assert "E5" in carried
    for row in record["exceptions"]:
        assert row["on_page_one"] is True
        for field in (
            "missing_evidence",
            "claim_prevented",
            "work_still_permitted",
            "fallback",
            "closure_condition",
        ):
            assert row[field], (row["id"], field)
        assert f"`{row['id']}`" in head, row["id"]
        assert f"`{row['id']}`" in tail, row["id"]


def test_the_ltw_limitation_is_prominent(record: dict[str, Any]) -> None:
    markdown = gb.render_markdown(record)
    head = _page_one(markdown)
    assert gb.G_P15_VERDICT in head
    assert "exact LTW replication LIMITED" in head
    assert "E4" in head
    anchor = record["literature_anchor"]
    assert anchor["exception"] == "E4"
    assert anchor["citation"]["author_data_or_code_acquired"] is False
    assert anchor["numerical_reconstruction_attempted"] is False
    assert anchor["definition_sheet"]["fields"]
    assert all(row["status"] == "unavailable_in_0b" for row in anchor["definition_sheet"]["fields"])
    assert "liquidity sort" in anchor["liquidity_sort_rule"]
    assert any("LTW size factor" in item for item in anchor["prohibited_labels"])


def test_the_record_local_limitations_are_carried_and_are_not_register_rows(
    record: dict[str, Any],
) -> None:
    local = {row["id"] for row in record["exceptions"] if not row["register_row"]}
    assert local == {row.id for row in gb.RECORD_LOCAL_LIMITATIONS}
    register = REGISTER.read_text(encoding="utf-8")
    for rule_id in local:
        assert rule_id not in register
    by_id = {row["id"]: row for row in record["exceptions"]}
    assert "records.manifest_form" in by_id["L-PB5-MANIFEST-FORM"]["missing_evidence"]
    assert (
        "not stated in the available sources" in by_id["L-LTW-DEFINITION-SHEET"]["missing_evidence"]
    )
    assert "signature" in by_id["L-0C-CAMPAIGN-GATE"]["missing_evidence"]
    # the E7 limitation is CLOSED (the v3 spec addendum); the other two stay open
    assert by_id["L-PB5-MANIFEST-FORM"]["closed_on"] == "2026-10-12"
    assert "records" in by_id["L-PB5-MANIFEST-FORM"]["closure_evidence"]
    assert "FROZEN_v3" in by_id["L-PB5-MANIFEST-FORM"]["closure_evidence"]
    assert by_id["L-LTW-DEFINITION-SHEET"]["closed_on"] is None
    assert by_id["L-0C-CAMPAIGN-GATE"]["closed_on"] is None


def test_a_closed_exception_shows_its_closure_in_both_halves(record: dict[str, Any]) -> None:
    """A closed limitation is history, and the human record says so where it is listed."""
    markdown = gb.render_markdown(record)
    page_one = _page_one(markdown)
    appendix = _appendix(markdown)
    by_id = {row["id"]: row for row in record["exceptions"]}
    closed = by_id["L-PB5-MANIFEST-FORM"]
    assert closed["closed_on"] == "2026-10-12"
    for half in (page_one, appendix):
        assert "L-PB5-MANIFEST-FORM" in half
        assert "closed 2026-10-12" in half
    assert "closure evidence:" in appendix
    assert closed["closure_evidence"][:40] in appendix
    assert "closed" not in f"`{by_id['E5']['id']}`"


def test_the_closed_e7_limitation_is_not_attached_to_a_row(
    record: dict[str, Any],
) -> None:
    """A closed exception is history: it never counts as an open narrow exception of a B row."""
    for key in ("b1", "b2"):
        assert "L-PB5-MANIFEST-FORM" not in record["gate_ledger"][key]["narrow_exceptions"]
    assert "E5" in record["gate_ledger"]["b2"]["narrow_exceptions"]
    assert "E4" in record["gate_ledger"]["b1"]["narrow_exceptions"]


def test_the_record_cites_the_v3_addendum_and_the_prior_version_provenance(
    record: dict[str, Any], fake_repo: Path
) -> None:
    """The record shows the addendum as present and keeps the frozen pair on its own version."""
    crypto = record["source_manifest"]["crypto_spec"]
    assert crypto["status"] == "FROZEN_v3"
    form = crypto["records_manifest_form"]
    assert form["section"] == "records.manifest_form"
    assert form["file"] == "reports/pb5/baseline_freeze.json"
    assert form["keys"][0] == "spec_path"
    assert form["additive_blocks"] == ["data_snapshots", "comparators"]
    assert sorted(form["baseline_hash_keys"]) == sorted(gb.BASELINE_NAMES)
    lineage = crypto["prior_version_provenance"]
    assert lineage["live_status"] == "FROZEN_v3"
    assert lineage["frozen_pair_status"] == "FROZEN_v2"
    assert (
        lineage["frozen_pair_canonical_sha256"]
        == (record["source_manifest"]["frozen_baselines"]["spec_canonical_json_sha256"])
    )
    assert "FROZEN_v2" in lineage["statement"]
    # the audit cross-check mismatch is explained as the version lineage, not a data change
    cross = crypto["pb2_audit_cross_check"]
    assert cross["matches_live_canonical_sha256"] is False
    assert "lineage" in cross["note"]
    # the frozen numbers keep their own version, with the note that the live spec may be later
    verdicts = record["baseline_verdicts"]
    assert verdicts["spec_version"] == "FROZEN_v2"
    assert "ADDITIVE" in verdicts["spec_version_note"]
    # and the live spec really carries the section this record cites
    from aiquant.crypto.spec import load_frozen_crypto_spec

    live = load_frozen_crypto_spec(fake_repo / "specs/crypto_spec.yaml")
    assert live.value("records.manifest_form") == form["keys"]


def test_a_freeze_that_omits_a_spec_required_manifest_key_refuses(
    assembled: gb.EvidenceBundle,
) -> None:
    """The E7 closure is enforced, not described: the spec's key list is the contract."""
    freeze = dict(assembled.reports["reports/pb5/baseline_freeze.json"])
    freeze.pop("frozen_at_utc")
    reports = dict(assembled.reports)
    reports["reports/pb5/baseline_freeze.json"] = freeze
    with pytest.raises(GateBError, match=r"records\.manifest_form"):
        gb.build_record(_replace(assembled, reports=reports))


def test_the_four_sign_off_roles_are_recorded_and_unsigned(record: dict[str, Any]) -> None:
    assert len(record["sign_offs"]) == 4
    for row in record["sign_offs"]:
        assert row["signature_status"] == "CONTROLLER-SIGNOFF-REQUIRED"
        assert row["signed_by"] is None
        assert row["signed_on_utc"] is None
        assert row["scope"]
        assert row["evidence"]
    assert record["record_status"] == "awaiting_controller_signature"
    assert record["decision"]["signed_by_controller"] is False


def test_the_sign_off_rows_are_reserved_for_the_user(record: dict[str, Any]) -> None:
    """A signature value is a schema violation, not just a test assertion."""
    for row in record["sign_offs"]:
        doctored = copy.deepcopy(record)
        doctored["sign_offs"] = [dict(entry) for entry in record["sign_offs"]]
        for entry in doctored["sign_offs"]:
            if entry["role"] == row["role"]:
                entry["signed_by"] = "an agent"
        with pytest.raises(SchemaError):
            validate_document(doctored, SCHEMA_PATH)


def test_every_baseline_verdict_traces_to_frozen_artefacts(record: dict[str, Any]) -> None:
    verdicts = record["baseline_verdicts"]
    assert verdicts["verdict_label"] == "VENUE ADAPTATION"
    assert verdicts["venue"]
    assert verdicts["sample"]
    assert verdicts["frozen_before_search"] is True
    for row in verdicts["baselines"]:
        trace = row["traces_to"]
        assert trace["spec_canonical_sha256"] == verdicts["spec_canonical_sha256"]
        assert trace["code_commit"] == verdicts["code_commit"]
        assert trace["snapshot_ids_count"] >= 1
        assert trace["snapshot_ids_in"] == "source_manifest.data_snapshots"
        assert re.fullmatch(r"[0-9a-f]{64}", trace["snapshot_ids_sha256"])
        assert row["canonical_hash"]
        assert row["cost_scenarios"] == ["x1", "x2", "x3"]
    consistency = record["source_manifest"]["baselines_run_consistency"]
    assert consistency["agrees"] is True
    assert consistency["report_code_commit"] == consistency["freeze_code_commit"]


def test_the_enduring_rule_is_carried_and_matches_the_gate_c_pin(record: dict[str, Any]) -> None:
    pinned = _read(GATE_C_SCHEMA)["properties"]["enduring_rule"]["const"]
    assert record["enduring_rule_body"] == pinned
    assert pinned in record["enduring_rule"]
    assert record["enduring_rule"].startswith("The enduring project rule is simple: ")
    schema_rule = _read(SCHEMA_PATH)["properties"]["enduring_rule_body"]["const"]
    assert schema_rule == record["enduring_rule_body"]


def test_the_evidence_map_covers_every_pb6_traceability_row(
    record: dict[str, Any], fake_repo: Path
) -> None:
    rows = gb.read_traceability(fake_repo / "docs/traceability.md")
    mapped = {row["id"] for row in record["evidence_map"]["rows"]}
    assert mapped == {row.id for row in rows} == {"T97", "T133"}
    assert all(row["status"] == "satisfied" for row in record["evidence_map"]["rows"])
    assert all(row["pointer"] for row in record["evidence_map"]["rows"])


def test_the_live_traceability_pb6_rows_are_all_mapped() -> None:
    """A new PB6 provision row cannot be dropped: every parsed row has an evidence pointer."""
    rows = gb.read_traceability(TRACEABILITY)
    assert {row.id for row in rows} == set(gb.TRACEABILITY_POINTERS)
    assert len(rows) >= 11


def test_the_prohibited_claims_are_carried(record: dict[str, Any]) -> None:
    claims = {claim["id"]: claim for claim in record["prohibited_claims"]}
    assert {"Q1", "Q2", "Q3", "Q4", "Q12", "Q13", "Q14"} <= set(claims)
    assert "LTW size factor" in claims["Q3"]["statement"]
    assert "promotion" in claims["Q12"]["statement"]
    assert "Block crypto strategy promotion." in claims["Q12"]["authority"]
    for claim in record["prohibited_claims"]:
        assert claim["authority"]


def test_the_markdown_is_the_rendering_of_the_json(record: dict[str, Any]) -> None:
    """The human record is a pure function of the machine-readable one."""
    text = gb.render_markdown(record)
    assert gb.render_markdown(copy.deepcopy(record)) == text
    doctored = copy.deepcopy(record)
    doctored["decision"]["outcome"] = gb.OUTCOME_BLOCK
    assert gb.render_markdown(doctored) != text


def test_write_outputs_writes_both_files_with_the_reported_digests(
    record: dict[str, Any], tmp_path: Path
) -> None:
    hashes = gb.write_outputs(record, tmp_path)
    assert hashes["json"] == _sha256(tmp_path / "gate_b.json")
    assert hashes["md"] == _sha256(tmp_path / "gate_b.md")
    assert _read(tmp_path / "gate_b.json")["record_type"] == "gate_b"
    assert (tmp_path / "gate_b.md").read_text(encoding="utf-8") == gb.render_markdown(record)


def test_the_checks_performed_are_recorded_with_their_manifests(record: dict[str, Any]) -> None:
    performed = record["checks_performed"]
    assert [check["id"] for check in performed] == [spec.id for spec in cc.CRYPTO_CHECKS]
    for check in performed:
        assert check["exit_code"] == 0
        assert check["manifests"], check["id"]
        for manifest in check["manifests"]:
            assert manifest["path"].endswith("MANIFEST.sha256")
            assert manifest["files"] >= 1
        assert check["marker"]
    pins = {check["id"]: check["pins"] for check in performed}
    assert pins["pb3_ledger_replay"]["overall_sha256"] == _synthetic_pb3_overall()
    assert pins["pb4_tolerance_replay"]["report_digest"] == PB4_REPORT_SHA256


def test_the_payload_digest_covers_what_it_says(record: dict[str, Any]) -> None:
    text = gb.payload_json(record)
    assert (
        hashlib.sha256(text.encode("utf-8")).hexdigest()
        == (record["determinism"]["regeneration_sha256"])
    )
    assert "determinism" not in json.loads(text)
    assert record["determinism"]["bit_identical"] is True
    assert record["determinism"]["content_assertions_passed"] is True


def test_the_pure_builder_is_deterministic(assembled: gb.EvidenceBundle) -> None:
    first = gb.build_record(assembled)
    second = gb.build_record(assembled)
    assert gb.canonical_json(first) == gb.canonical_json(second)
    assert first["determinism"]["bit_identical"] is True
    other = _replace(assembled, commit="0" * 40)
    assert gb.payload_json(gb.build_record(other)) != gb.payload_json(first)


def test_bit_identity_alone_is_not_the_acceptance(assembled: gb.EvidenceBundle) -> None:
    """A bit-identical regeneration with doctored content still fails the acceptance list.

    The plan's PB6 acceptance says a bit-identical regeneration alone must NOT satisfy it. Two
    builds from one bundle are bit-identical by construction; the mutations below keep the bytes
    reproducible while breaking the content, and ``_violations`` catches every one of them.
    """
    record = gb.build_record(assembled)
    markdown = gb.render_markdown(record)
    assert _violations(record, markdown) == []

    def doctored(**changes: Any) -> dict[str, Any]:
        copy_of = copy.deepcopy(record)
        for path, value in changes.items():
            node: Any = copy_of
            parts = path.split(".")
            for part in parts[:-1]:
                node = node[int(part)] if part.isdigit() else node[part]
            node[parts[-1]] = value
        return copy_of

    mutations = {
        "a decision-if-missing text": {"gate_ledger.b1.decision_if_missing": "Restrict."},
        "a required-evidence text": {"gate_ledger.b2.required_evidence": "A ledger"},
        "the largest residual": {
            "engine_agreement.largest_observed_per_event_residual.decimal": "0"
        },
        "a component verdict": {
            "engine_agreement.difference_decomposition.components.3.verdict": (
                "no_measured_difference"
            )
        },
        "the unexplained rule": {"engine_agreement.unexplained_residuals_block_promotion": False},
        "a signature value": {"sign_offs.0.signed_by": "an agent"},
        "an exception field": {"exceptions.0.fallback": ""},
        "the LTW verdict": {"literature_anchor.venue_adaptation.verdict": "replicated exactly"},
        "a baseline trace": {"baseline_verdicts.baselines.0.traces_to.snapshot_ids": []},
        "the enduring rule": {"enduring_rule": "a rule"},
        "the addendum citation": {"source_manifest.crypto_spec.records_manifest_form.keys": []},
        "the frozen pair's version": {"baseline_verdicts.spec_version": "FROZEN_v3"},
        "the prior-version provenance": {
            "source_manifest.crypto_spec.prior_version_provenance.statement": ""
        },
    }
    for name, changes in mutations.items():
        assert _violations(doctored(**changes), markdown), f"the mutation {name!r} was not detected"

    # ... and a page-one-only edit is caught too (the exception must stay in both halves).
    broken_page_one = _page_one(markdown).replace("`E4`", "E4-removed")
    assert _violations(record, broken_page_one + "\n## Appendix\n" + _appendix(markdown))


def test_a_doctored_record_is_rejected_by_its_schema(record: dict[str, Any]) -> None:
    doctored = copy.deepcopy(record)
    doctored["gate_ledger"]["b2"]["decision_if_missing"] = "Block promotion."
    with pytest.raises(SchemaError):
        validate_document(doctored, SCHEMA_PATH)


# --------------------------------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------------------------------
def test_each_declared_input_refuses_when_absent(
    fake_repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pins = _synthetic_pins(fake_repo)
    for pin in pins:
        target = fake_repo / pin.path
        assert target.is_file(), pin.path
        moved_away = tmp_path / f"parked-{target.name}"
        target.rename(moved_away)
        with pytest.raises(GateBError) as refused:
            gb.collect_evidence(
                fake_repo,
                inputs=pins,
                spec_path=fake_repo / "specs/crypto_spec.yaml",
                checks=(),
                suite_specs=(),
                allow_dirty=True,
            )
        assert pin.path in str(refused.value)
        moved_away.rename(target)


def test_a_moved_pinned_byte_refuses(fake_repo: Path) -> None:
    pins = _synthetic_pins(fake_repo)
    (fake_repo / "reports/pb2/universe.json").write_text("{}\n", encoding="utf-8")
    with pytest.raises(GateBError, match="moved"):
        gb.collect_evidence(
            fake_repo,
            inputs=pins,
            spec_path=fake_repo / "specs/crypto_spec.yaml",
            checks=(),
            suite_specs=(),
            allow_dirty=True,
        )


def test_an_unpinned_artifact_refuses(fake_repo: Path) -> None:
    pins = tuple(
        _replace_pin(pin, sha256=None) if pin.path == "reports/pb5/baselines.json" else pin
        for pin in _synthetic_pins(fake_repo)
    )
    with pytest.raises(GateBError, match="no accepted pin"):
        gb.collect_evidence(
            fake_repo,
            inputs=pins,
            spec_path=fake_repo / "specs/crypto_spec.yaml",
            checks=(),
            suite_specs=(),
            allow_dirty=True,
        )


def _replace_pin(pin: gb.PinnedInput, **changes: Any) -> gb.PinnedInput:
    import dataclasses

    return dataclasses.replace(pin, **changes)


def test_an_unreadable_input_refuses(fake_repo: Path) -> None:
    (fake_repo / "reports/pb1/archive_manifest.json").write_text("{oops", encoding="utf-8")
    pins = _synthetic_pins(fake_repo)
    with pytest.raises(GateBError, match=r"reports/pb1/archive_manifest\.json"):
        gb.collect_evidence(
            fake_repo,
            inputs=pins,
            spec_path=fake_repo / "specs/crypto_spec.yaml",
            checks=(),
            suite_specs=(),
            allow_dirty=True,
        )


def test_a_spec_that_is_not_frozen_refuses(tmp_path: Path) -> None:
    root = tmp_path / "draft-repo"
    _write_fake_tree(root, status="DRAFT_v1")
    with pytest.raises(GateBError, match="refused"):
        gb.collect_evidence(
            root,
            inputs=_synthetic_pins(root),
            spec_path=root / "specs/crypto_spec.yaml",
            checks=(),
            suite_specs=(),
            allow_dirty=True,
        )


def test_a_malformed_register_row_refuses(tmp_path: Path) -> None:
    register = tmp_path / "exceptions.md"
    register.write_text(
        "| E9 | 2026-01-01 | too | few | cells |\n",
        encoding="utf-8",
    )
    with pytest.raises(GateBError, match="cells"):
        gb.read_register(register)


def test_an_unmapped_pb6_traceability_row_refuses(tmp_path: Path) -> None:
    traceability = tmp_path / "traceability.md"
    traceability.write_text(
        "| ID | [G] provision | [G] page | Plan WP | Planned module | Planned test location | "
        "Status |\n"
        "|---|---|---|---|---|---|---|\n"
        "| T999 | a brand new PB6 provision | 34 | PB6 | `gates/gate_b.py` | `unit/` | planned |\n",
        encoding="utf-8",
    )
    with pytest.raises(GateBError, match="without an evidence pointer"):
        gb.read_traceability(traceability)


def test_a_failing_oracle_refuses_at_the_check_level(tmp_path: Path) -> None:
    """A non-zero exit or a missing marker refuses before any reading is parsed or published."""
    spec = ck.CheckSpec(
        id="never_passes",
        argv=("-c", "import sys; print('ran'); sys.exit(3)"),
        success_marker="ALL GOOD",
        evidence=(),
        manifests=(),
    )
    with pytest.raises(GateAError, match="exited 3"):
        cc.run_replay_check(spec, tmp_path, cc.parse_pb3_replay)
    silent = ck.CheckSpec(
        id="no_marker",
        argv=("-c", "print('nothing to see')"),
        success_marker="ALL GOOD",
        evidence=(),
        manifests=(),
    )
    with pytest.raises(GateAError, match="success marker"):
        ck.run_check(silent, tmp_path)


def test_a_bundle_that_omits_a_check_refuses(assembled: gb.EvidenceBundle) -> None:
    with pytest.raises(GateBError, match="exactly the declared checks"):
        gb.build_record(_replace(assembled, checks=assembled.checks[:3]))
    with pytest.raises(GateBError, match="replay readings are missing"):
        gb.build_record(_replace(assembled, replays={"pb3": assembled.replays["pb3"]}))


def test_a_report_and_freeze_from_different_runs_refuse(assembled: gb.EvidenceBundle) -> None:
    snapshot = assembled.reports["reports/pb5/baseline_freeze.json"]
    mismatched = dict(snapshot)
    mismatched["code_commit"] = "f" * 40
    reports = dict(assembled.reports)
    reports["reports/pb5/baseline_freeze.json"] = mismatched
    with pytest.raises(GateBError, match="describe different runs"):
        gb.build_record(_replace(assembled, reports=reports))


def test_the_parsers_agree_with_the_gate_a_parsers() -> None:
    """PB6-2: two independent parsers of one format must not drift apart."""
    mine = gb.read_register(REGISTER)
    theirs = ga.read_exceptions(REGISTER)
    assert [row.id for row in mine] == [row.id for row in theirs]
    for left, right in zip(mine, theirs, strict=True):
        assert left.missing_evidence == right.missing_evidence
        assert left.claim_prevented == right.claim_prevented
        assert left.work_still_permitted == right.work_still_permitted
        assert left.fallback == right.fallback
        assert left.closure_condition == right.closure_condition
        assert left.gate_wp == right.gate_wp
        assert left.closed_on == right.closed_on


def test_the_register_rows_the_record_must_carry_are_open() -> None:
    rows = gb.read_register(REGISTER)
    assert {"E4", "E5"} <= {row.id for row in rows}
    for row in rows:
        if row.id in ("E4", "E5"):
            assert row.closed_on == ""
            assert row.missing_evidence
            assert row.claim_prevented
            assert row.work_still_permitted
            assert row.fallback
            assert row.closure_condition
            assert row.gate_wp.startswith(("B1", "B2"))


# --------------------------------------------------------------------------------------------------
# The live repository: pins, the replays, and today's `make gate-b` behaviour
# --------------------------------------------------------------------------------------------------
def test_the_declared_pins_are_the_accepted_ones() -> None:
    published = {pin.path: pin.sha256 for pin in gb.FROZEN_INPUTS}
    assert set(published) == {
        "reports/pb1/source_by_instrument.json",
        "reports/pb1/source_by_instrument.md",
        "reports/pb1/archive_manifest.json",
        "reports/pb2/universe.json",
        "reports/pb2/universe.md",
        "reports/runner/account_performance.json",
        "reports/runner/account_performance.md",
        "reports/pb5/baselines.json",
        "reports/pb5/baselines.md",
        "reports/pb5/baseline_freeze.json",
    }
    for relative, digest in ACCEPTED_PINS.items():
        assert published[relative] == digest, relative
        assert _sha256(REPO / relative) == digest, relative
    for relative, digest in published.items():
        if digest is None:
            continue
        assert len(digest) == 64, relative
        assert _sha256(REPO / relative) == digest, relative
        assert any(pin.sha256 == digest for pin in gb.FROZEN_INPUTS if pin.path == relative)
    # the PB5 pins are the digests D138 accepted (a second transcription of the D-row)
    accepted_pair: Mapping[str, str] = {
        "reports/pb5/baselines.json": (
            "2b12b896d61fe794e63d4d5d4df87a1e0db3e5af7d045ab123ea2ba9d64c9df5"
        ),
        "reports/pb5/baselines.md": (
            "e50560b51c8295448ae7f97faa29d94986698b006003eecc1d5a317e9dac3ab1"
        ),
        "reports/pb5/baseline_freeze.json": (
            "47742c946830825be51a577f1b7edf02e7194ce1db54a03e6ad407feb406cee7"
        ),
    }
    pending = sorted(path for path, digest in published.items() if digest is None)
    if pending:
        assert pending == sorted(accepted_pair)
        return
    for relative, digest in accepted_pair.items():
        assert published[relative] == digest, relative
    for pin in gb.FROZEN_INPUTS:
        assert pin.recorded_in
        assert pin.produced_by


def test_the_live_replays_publish_the_recorded_digests() -> None:
    """The two replays are the record's independent-replay evidence; their digests are recorded."""
    pb3_result, pb3 = cc.run_replay_check(
        cc.CRYPTO_CHECK_BY_ID["pb3_ledger_replay"], REPO, cc.parse_pb3_replay
    )
    pb4_result, pb4 = cc.run_replay_check(
        cc.CRYPTO_CHECK_BY_ID["pb4_tolerance_replay"], REPO, cc.parse_pb4_replay
    )
    assert pb3_result.exit_code == 0
    assert pb4_result.exit_code == 0
    assert pb3.overall_sha256 == PB3_OVERALL_SHA256
    assert pb4.digest == PB4_REPORT_SHA256
    programs = pb3.programs
    assert len(programs) >= 10
    largest = max(row.largest_single_event_residual for row in programs)
    assert largest < Fraction(1, 100), "a small-fixture residual above $0.01 would block parity"
    assert all(row.total_residual <= row.applied_tolerance for row in programs)
    assert all(row.verdict == "PASS" for row in programs)
    assert pb4.applied_total_tolerance == Fraction(10)
    assert pb4.verdict == "PASS"
    assert pb4.carry_stress_survives is True
    assert pb4.carry_transfer_from_spot == 0


def test_the_tolerance_rows_the_record_reads_are_frozen_in_the_spec() -> None:
    from aiquant.crypto.spec import load_frozen_crypto_spec

    spec = load_frozen_crypto_spec(REPO / "specs/crypto_spec.yaml")
    assert spec.value("metadata.status") == "FROZEN_v3"
    assert spec.value("tolerance.small_fixture_cash_abs_usd") == "0.01"
    assert spec.value("tolerance.parity_total_cap_bp_of_mean_equity") == 1
    assert spec.value("tolerance.unexplained_residual_action") == (
        "blocks_promotion_regardless_of_totals"
    )
    assert spec.value("tolerance.difference_decomposition_components") == [
        "timing",
        "fills",
        "rounding",
        "costs",
        "margin_events",
    ]
    assert (
        spec.value("gates.b1_market_data_required_evidence")
        == "historical_symbols_eligibility_ledger_gap_classification"
    )
    assert spec.value("gates.b2_decision_if_missing") == "block_crypto_strategy_promotion"
    assert spec.value("risk.starting_equity_usd") == 100000


def test_make_gate_b_builds_the_record_from_the_accepted_pair() -> None:
    """The pins are filled: the record assembles from the real artifacts (the D138 pair).

    Before the pins were filled this test asserted the opposite — the clean refusal naming
    ``reports/pb5/baselines.json`` (the Phase-1 reading, kept in the design's PB6-9). Now it
    asserts the post-pin behaviour: the reads succeed against the accepted pin, the record
    validates, and the B rows are written (neither is silently `not_satisfied`).
    """
    absent = [pin.path for pin in gb.FROZEN_INPUTS if not (REPO / pin.path).is_file()]
    if absent:
        with pytest.raises(GateBError) as refused:
            gb.collect_evidence(REPO, allow_dirty=True)
        assert "reports/pb5/baselines.json" in str(refused.value)
        assert "frozen input is absent" in str(refused.value)
        return
    # no checks here: this test is about the READ path and the pins (`make gate-b` runs the checks,
    # and the committed-record test below asserts them against the record)
    bundle = gb.collect_evidence(REPO, allow_dirty=True, checks=(), suite_specs=())
    for relative, expected in (
        (
            "reports/pb5/baselines.json",
            "2b12b896d61fe794e63d4d5d4df87a1e0db3e5af7d045ab123ea2ba9d64c9df5",
        ),
        (
            "reports/pb5/baseline_freeze.json",
            "47742c946830825be51a577f1b7edf02e7194ce1db54a03e6ad407feb406cee7",
        ),
    ):
        assert bundle.artifact_digests[relative] == expected, relative
    frozen = bundle.report("reports/pb5/baseline_freeze.json")
    assert frozen["code_commit"] == "76fcb878943891fe45c17d2c0be80295c694d91b"
    assert frozen["frozen_before_search"] is True
    assert frozen["spec_status"] == "FROZEN_v2"
    header = bundle.report("reports/pb5/baselines.json")["header"]
    assert header["decision_days"] == 2376
    assert header["sample_dates"] == "2020-03-31 .. 2026-10-01"


def test_the_record_is_fabricated_only_when_every_pin_is_filled() -> None:
    """The refusal path never fabricates a record; with the D138 pins filled it must exist."""
    present = all((REPO / pin.path).is_file() for pin in gb.FROZEN_INPUTS)
    if present:
        assert (REPO / "reports/gate_b/gate_b.json").is_file()
        assert (REPO / "reports/gate_b/gate_b.md").is_file()
    else:
        assert not (REPO / "reports/gate_b/gate_b.json").exists()
        assert not (REPO / "reports/gate_b/gate_b.md").exists()
    assert (REPO / "reports/gate_b/README.md").is_file()
    assert (REPO / "reports/gate_b/record_schema.json").is_file()


def test_the_crypto_checks_are_declared_once_and_in_a_fixed_order() -> None:
    ids = [spec.id for spec in cc.CRYPTO_CHECKS]
    assert ids == [
        "pb2_universe_fixtures",
        "pb3_ledger_fixtures",
        "pb4_report_fixtures",
        "pb5_baseline_fixtures",
        "pb3_ledger_replay",
        "pb4_tolerance_block",
        "pb4_tolerance_replay",
    ]
    assert len(ids) == len(set(ids))
    assert set(cc.CRYPTO_CHECK_BY_ID) == set(ids)
    assert tuple(ids) == cc.REQUIRED_CHECK_IDS
    for spec in cc.CRYPTO_CHECKS:
        assert spec.manifests, spec.id
        for directory in spec.manifests:
            assert (REPO / directory / "MANIFEST.sha256").is_file(), directory


def test_the_makefile_gate_b_target_is_real() -> None:
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert "gate-b:\n\tuv run python -m aiquant.gates.gate_b $(GATE_B_ARGS)\n" in makefile
    assert "not implemented yet: PB6" not in makefile
    assert "gate-b" in makefile.split(".PHONY:", 1)[1].split("\n", 1)[0]


def test_the_schema_and_the_design_document_agree() -> None:
    """The design doc names every top-level key the schema requires (no silent divergence)."""
    schema = _read(SCHEMA_PATH)
    document = (REPO / "specs/pb6_design.md").read_text(encoding="utf-8")
    for key in schema["required"]:
        assert f"`{key}`" in document, key

    # the design doc and the README both state the acceptance the tests implement
    readme = (REPO / "reports/gate_b/README.md").read_text(encoding="utf-8")
    flat = " ".join(readme.split()).lower()
    assert "bit-identical regeneration alone is not the acceptance" in flat
    assert "controller-signoff-required" in flat
    assert "content_assertions_passed" in readme


def test_the_quoted_g_strings_are_the_pdf_text() -> None:
    """A second, independent transcription of the load-bearing quotations (PB6-1)."""
    assert gb.G_P36_ENDURING == (
        "The enduring project rule is simple: every reported return must connect to a known data "
        "version, a permitted decision, an actual simulated holding and a recorded selection "
        "history."
    )
    assert gb.G_P2_INSUFFICIENT == (
        "Insufficient independent evidence must not be converted into a positive result by "
        "relaxing a threshold."
    )
    assert gb.G_P19_SHARPE_NOT_ENOUGH == (
        "The original's broad Sharpe agreement rule is not enough: offsetting accounting errors "
        "can produce similar Sharpe ratios. Unexplained P&L residuals block promotion."
    )
    assert gb.G_P15_LITERATURE_ANCHOR == (
        "Liu, Tsyvinski and Wu identify cryptocurrency market, size and momentum factors. Their "
        "asset-level crypto study is not a backtest of a modern single-venue perpetual universe. "
        "[S13] Preserve that distinction when carrying the original report's replication "
        "requirement into a free-data project."
    )
    assert gb.G_P34_RESEARCH_CLAIM.endswith(
        "A clean account of why the search found nothing is more informative than a selectively "
        "chosen equity curve."
    )
    assert gb.G_P39_S13 == (
        "Liu, Y., Tsyvinski, A., and Wu, X. (2022). Common Risk Factors in Cryptocurrency. "
        "Journal of Finance, 77(2), 1133-1177."
    )
    assert "liquidity sort" in gb.G_P15_SIZE_DATA
    assert "LIMITED" in gb.G_P15_VERDICT
    assert (
        gb.B_ROWS["b1"]["decision_if_missing"] == "Restrict the sample or market branch explicitly."
    )
    assert gb.B_ROWS["b2"]["decision_if_missing"] == "Block crypto strategy promotion."


# --------------------------------------------------------------------------------------------------
# The adversarial-review round (F1-F7, F12)
# --------------------------------------------------------------------------------------------------
def _reading_with(
    residual: Fraction,
    tolerance: Fraction,
    decomposition: Mapping[str, Fraction],
    verdict: str = "PASS",
) -> LedgerReplayReadings:
    """One-program pb3 reading with explicit values (the mutants' input)."""
    program = _replace_program(
        _program("s1_long", residual, tolerance, decomposition), verdict=verdict
    )
    return LedgerReplayReadings(
        family="pb3",
        regime="small_fixture",
        overall_sha256=_programs_overall((program,)),
        programs=(program,),
    )


def _record_with_replays(assembled: gb.EvidenceBundle, pb3: LedgerReplayReadings) -> dict[str, Any]:
    readings = _synthetic_readings()
    return gb.build_record(_replace(assembled, replays={**readings, "pb3": pb3}))


def test_a_negative_unexplained_residual_beyond_the_tolerance_blocks(
    assembled: gb.EvidenceBundle,
) -> None:
    """F1: the unexplained term counts by MAGNITUDE.

    Components can over-explain (the frozen pb3 replay already publishes negative unexplained
    values), so a signed residual beyond the tolerance must not read as "within" it: before the
    fix this record published `within_the_applied_tolerance`, section `verified` and
    `blocks_promotion: false`; after it, the section is blocked and the B2 row fails.
    """
    zero = Fraction(0)
    only_unexplained = {
        "timing": zero,
        "fills": zero,
        "rounding": zero,
        "costs": zero,
        "margin_events": zero,
        "unexplained": Fraction(-1, 2),
    }
    record = _record_with_replays(
        assembled, _reading_with(Fraction(0), Fraction(1, 100), only_unexplained)
    )
    validate_document(record, SCHEMA_PATH)
    decomposition = record["engine_agreement"]["difference_decomposition"]
    assert decomposition["verdict"] == "blocked_pending_investigation"
    assert decomposition["blocks_promotion"] is True
    term = decomposition["residual_term"][0]
    assert term["measured_max_abs_decimal"] == "0.5"
    assert term["verdict"] == "exceeds_the_applied_tolerance_blocks_promotion"
    assert record["gate_ledger"]["b2"]["verdict"] == "not_satisfied"
    assert record["decision"]["outcome"] == gb.OUTCOME_BLOCK
    assert _violations(record, gb.render_markdown(record)) == []


def test_a_negative_unexplained_residual_within_the_tolerance_stays_verified(
    assembled: gb.EvidenceBundle,
) -> None:
    """The sign is irrelevant at the boundary: a magnitude inside the tolerance is inside it."""
    zero = Fraction(0)
    inside = {
        "timing": zero,
        "fills": zero,
        "rounding": zero,
        "costs": zero,
        "margin_events": zero,
        "unexplained": Fraction(-1, 1000),
    }
    record = _record_with_replays(assembled, _reading_with(Fraction(0), Fraction(1, 100), inside))
    decomposition = record["engine_agreement"]["difference_decomposition"]
    assert decomposition["verdict"] == "verified"
    assert decomposition["blocks_promotion"] is False


def test_a_program_total_beyond_its_tolerance_blocks(assembled: gb.EvidenceBundle) -> None:
    """F6-a: the per-program total is part of the rule (mutant: drop it and this fails).

    A program whose printed verdict is PASS but whose total residual exceeds its applied tolerance
    is contradictory; the record must not call it agreement.
    """
    zero = Fraction(0)
    one_component = {
        "timing": zero,
        "fills": zero,
        "rounding": zero,
        "costs": Fraction(1, 1000),
        "margin_events": zero,
        "unexplained": zero,
    }
    record = _record_with_replays(
        assembled, _reading_with(Fraction(1), Fraction(1, 100), one_component)
    )
    decomposition = record["engine_agreement"]["difference_decomposition"]
    assert decomposition["verdict"] == "blocked_pending_investigation"
    assert decomposition["blocks_promotion"] is True
    assert record["gate_ledger"]["b2"]["verdict"] == "not_satisfied"


def test_a_blocked_program_with_a_zero_decomposition_still_blocks(
    assembled: gb.EvidenceBundle,
) -> None:
    """F6-b: a BLOCKED program blocks even when the published decomposition shows nothing.

    (Mutant: drop the `not all_pass` term from `blocks_promotion` and this record would publish
    agreement over a parity check that refused.)
    """
    zero = Fraction(0)
    clean = {
        "timing": zero,
        "fills": zero,
        "rounding": zero,
        "costs": zero,
        "margin_events": zero,
        "unexplained": zero,
    }
    record = _record_with_replays(
        assembled, _reading_with(zero, Fraction(1, 100), clean, verdict="BLOCKED")
    )
    decomposition = record["engine_agreement"]["difference_decomposition"]
    assert all(row["verdict"] == "no_measured_difference" for row in decomposition["components"])
    assert decomposition["blocks_promotion"] is True
    assert decomposition["verdict"] == "blocked_pending_investigation"
    assert record["gate_ledger"]["b2"]["verdict"] == "not_satisfied"


def test_an_empty_pb1_matrix_refuses(fake_repo: Path) -> None:
    """F4: B1 needs BOTH sides; an empty source-by-instrument matrix is not evidence."""
    for key, value in (
        ("feeds", {}),
        ("coverage", {}),
        ("instruments", []),
    ):
        matrix = _pb1_source_by_instrument()
        matrix[key] = value
        _write(fake_repo / "reports/pb1/source_by_instrument.json", matrix)
        bundle = gb.collect_evidence(
            fake_repo,
            inputs=_synthetic_pins(fake_repo),
            spec_path=fake_repo / "specs/crypto_spec.yaml",
            checks=(),
            suite_specs=(),
            allow_dirty=True,
        )
        assembled = _replace(
            bundle,
            checks=_synthetic_checks(),
            replays=_synthetic_readings(),
            suites=tuple(gb.SuiteResult(path=p, collected=10, role=r) for p, r in gb.TEST_SUITES),
        )
        with pytest.raises(GateBError, match=r"reports/pb1/source_by_instrument\.json"):
            gb.build_record(assembled)
    # the INFORMATIONAL lists may be empty: they are not the row's required evidence
    for key, value in (
        ("failures", []),
        ("ambiguities", []),
        ("symbols_with_month_gaps", {}),
        ("metadata_evidence", []),
    ):
        matrix = _pb1_source_by_instrument()
        matrix[key] = value
        _write(fake_repo / "reports/pb1/source_by_instrument.json", matrix)
        bundle = gb.collect_evidence(
            fake_repo,
            inputs=_synthetic_pins(fake_repo),
            spec_path=fake_repo / "specs/crypto_spec.yaml",
            checks=(),
            suite_specs=(),
            allow_dirty=True,
        )
        built = gb.build_record(
            _replace(
                bundle,
                checks=_synthetic_checks(),
                replays=_synthetic_readings(),
                suites=tuple(
                    gb.SuiteResult(path=p, collected=10, role=r) for p, r in gb.TEST_SUITES
                ),
            )
        )
        assert built["gate_ledger"]["b1"]["verdict"] == "satisfied", key
    # restore the healthy matrix (the loop left the last variant in place)
    _write(fake_repo / "reports/pb1/source_by_instrument.json", _pb1_source_by_instrument())


def test_a_moved_replay_digest_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    """F5: the accepted replay digests live in the builder, so `make gate-b` alone refuses."""
    moved = {"pb3_ledger_replay": {"overall_sha256": "0" * 64}}
    monkeypatch.setattr(cc, "ACCEPTED_REPLAY_DIGESTS", moved)
    with pytest.raises(GateBError, match="never rebases a replay digest"):
        cc.run_replay_check(cc.CRYPTO_CHECK_BY_ID["pb3_ledger_replay"], REPO, cc.parse_pb3_replay)
    monkeypatch.undo()
    result, readings = cc.run_replay_check(
        cc.CRYPTO_CHECK_BY_ID["pb3_ledger_replay"], REPO, cc.parse_pb3_replay
    )
    assert result.pins == (
        ("overall_sha256", cc.ACCEPTED_REPLAY_DIGESTS["pb3_ledger_replay"]["overall_sha256"]),
    )
    assert readings.overall_sha256 == PB3_OVERALL_SHA256


def test_a_mangled_replay_reading_cannot_reproduce_the_overall_digest() -> None:
    """The published program digests must reproduce the replay's own OVERALL (probe C's path)."""
    full = _synthetic_readings()["pb3"]
    cc.require_overall_consistency(full)  # the synthetic reading is internally consistent
    truncated = LedgerReplayReadings(
        family=full.family,
        regime=full.regime,
        overall_sha256=full.overall_sha256,
        programs=full.programs[:1],
    )
    with pytest.raises(GateBError, match="not the replay's own output"):
        cc.require_overall_consistency(truncated)


def test_the_live_replay_reading_reproduces_its_overall_digest() -> None:
    """The real replay's parsed reading passes the same check (and the accepted pin)."""
    _, readings = cc.run_replay_check(
        cc.CRYPTO_CHECK_BY_ID["pb3_ledger_replay"], REPO, cc.parse_pb3_replay
    )
    assert cc.require_overall_consistency(readings) is None
    assert readings.overall_sha256 == PB3_OVERALL_SHA256


def test_the_materiality_cap_figures_are_the_pb4_reports_own(
    record: dict[str, Any],
) -> None:
    """F3: the cap arithmetic is parsed from the pb4 report, not assumed from the spec."""
    cap = record["engine_agreement"]["materiality_cap_check"]
    assert cap["mean_account_equity_usd"] == "100000"
    assert cap["materiality_cap_usd"] == "10"
    assert cap["sum_of_per_event_bounds"] == "84.01"
    assert cap["applied_total_tolerance"] == "10"
    assert cap["cap_binding"] is True
    assert cap["per_event_bounds_satisfied"] is True
    assert cap["cap_exceeded"] is False
    assert cap["unexplained_events"] == []
    assert "tolerance_readout" in cap["source"]
    stress = record["engine_agreement"]["replay_stress_readings"]
    assert stress["verdict"] == "PASS"
    assert stress["carry_stress_survives"] is True
    assert stress["carry_transfer_from_spot"] == "0"


def test_a_tolerance_block_that_breaks_the_min_identity_refuses(
    assembled: gb.EvidenceBundle,
) -> None:
    """The record verifies applied == min(sum of bounds, cap) before publishing the block."""
    block = _synthetic_readings()["pb4_block"]
    broken = _replace_pb4_block(block, applied_total_tolerance=Fraction(11))
    readings = {**_synthetic_readings(), "pb4_block": broken}
    with pytest.raises(GateBError, match=r"min\(sum of per-event bounds"):
        gb.build_record(_replace(assembled, replays=readings))


def test_a_tolerance_block_that_breaks_the_cap_rule_refuses(
    assembled: gb.EvidenceBundle,
) -> None:
    """The 1-bp rule itself is checked against the report's own mean equity."""
    block = _synthetic_readings()["pb4_block"]
    broken = _replace_pb4_block(
        block,
        materiality_cap=Fraction(11),
        applied_total_tolerance=Fraction(11),
    )
    readings = {**_synthetic_readings(), "pb4_block": broken}
    with pytest.raises(GateBError, match="bp of its mean account equity"):
        gb.build_record(_replace(assembled, replays=readings))


def _replace_pb4_block(block: ToleranceBlockReadings, **changes: Any) -> ToleranceBlockReadings:
    import dataclasses

    return dataclasses.replace(block, **changes)


def test_the_g19_agreement_reading_is_recorded_for_ratification(
    record: dict[str, Any],
) -> None:
    """F12 (PB6-11): the reading the record applies is explicit, with its measured basis."""
    reading = record["engine_agreement"]["agreement_reading"]
    assert reading["status"] == "recorded_for_ratification"
    assert reading["design_entry"] == "specs/pb6_design.md PB6-11"
    assert "slow event reference" in reading["statement"]
    assert "PB3" in reading["statement"] or "PB3/PB4" in reading["statement"]
    assert "E5" in reading["measured_basis"]
    page_one = _page_one(gb.render_markdown(record))
    assert "recorded_for_ratification" in page_one


def test_a_failing_check_refuses_and_writes_nothing(
    fake_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """F7: the refusal path of ``main`` writes nothing, not even a partial record."""
    out_dir = tmp_path / "would-be-record"
    status = gb.main(["--repo-root", str(fake_repo), "--out-dir", str(out_dir), "--allow-dirty"])
    assert status == 2
    captured = capsys.readouterr()
    assert "gate-b: REFUSED" in captured.err
    assert not out_dir.exists()
    # the check-level half: a manifest that is not the frozen one refuses before any output
    fixture = tmp_path / "fixture"
    (fixture / "fixture").mkdir(parents=True)
    (fixture / "MANIFEST.sha256").write_text(f"{'0' * 64}  a.yaml\n", encoding="utf-8")
    (fixture / "a.yaml").write_text("value: 1\n", encoding="utf-8")
    spec = ck.CheckSpec(
        id="moved_fixture",
        argv=("-c", "print('never runs')"),
        success_marker="OK",
        evidence=(),
        manifests=(str(fixture),),
    )
    with pytest.raises(GateAError, match="not the frozen one"):
        cc.run_replay_check(spec, tmp_path, cc.parse_pb3_replay)
    assert not out_dir.exists()


# --------------------------------------------------------------------------------------------------
# F2: the committed record (the REAL artifact)
# --------------------------------------------------------------------------------------------------
COMMITTED_RECORD = REPO / "reports/gate_b/gate_b.json"
COMMITTED_MARKDOWN = REPO / "reports/gate_b/gate_b.md"


def _check_result_from_json(node: Mapping[str, Any]) -> ck.CheckResult:
    """Rebuild a :class:`CheckResult` from the committed record's own entry."""
    return ck.CheckResult(
        id=str(node["id"]),
        argv=tuple(node["argv"]),
        evidence_sha256=tuple(sorted(_mapping(node["evidence_sha256"]).items())),
        manifests=tuple(
            ck.ManifestResult(path=m["path"], sha256=m["sha256"], files=m["files"])
            for m in _sequence(node["manifests"])
        ),
        exit_code=int(node["exit_code"]),
        checks=None if node["checks"] is None else int(node["checks"]),
        pins=tuple(sorted(_mapping(node["pins"]).items())),
        marker=str(node["marker"]),
        stdout_sha256=str(node["stdout_sha256"]),
    )


def _payload_without_the_live_readings(record: Mapping[str, Any]) -> str:
    """The payload with the fields that move with the LIVE tree removed.

    Three groups move and none of them is part of the record's claim: ``determinism`` describes
    this record's own text (including it would be circular); ``code_commit``/``code_source_sha256``
    are the live HEAD and the live package digest (the record pins the commit that generated it,
    and the programme keeps merging by design); and ``documents[*].sha256`` digests the documents
    that grow by design (a new decision, verification or register row must not break the record).
    """
    document = copy.deepcopy(dict(record))
    document.pop("determinism", None)
    manifest = _mapping(document["source_manifest"])
    manifest.pop("code_commit", None)
    manifest.pop("code_source_sha256", None)
    for entry in _sequence(manifest["documents"]):
        entry.pop("sha256", None)
    return gb.canonical_json(document)


def test_the_committed_record_regenerates_bit_identically() -> None:
    """F2: the REAL record — content assertions on the committed artifact, not just bytes.

    Until the accepted PB5 pair fills the pins (design PB6-9) the record cannot exist and this
    test skips **with the reason**; the fill-the-pins step exercises it. When the record exists it
    re-reads it, re-hashes every pinned input live, asserts the plan's whole acceptance list, and
    rebuilds the payload from the record's own recorded evidence.
    """
    if not COMMITTED_RECORD.is_file():
        pytest.skip(
            "reports/gate_b/gate_b.json does not exist yet: the PB5 pins are unfilled "
            "(specs/pb6_design.md PB6-9); the record is generated once the accepted pair is "
            "recorded, and this test is exercised by the fill-the-pins step"
        )
    # the pins are filled (D138): the record exists and the artefacts below are the real ones
    record = _read(COMMITTED_RECORD)
    markdown = COMMITTED_MARKDOWN.read_text(encoding="utf-8")
    validate_document(record, SCHEMA_PATH)

    # the plan's acceptance list, over the committed artifact
    assert _violations(record, markdown) == []
    assert gb.render_markdown(record) == markdown

    # every pinned input still carries the digest the record publishes
    for artifact in _sequence(_mapping(record["source_manifest"])["frozen_artifacts"]):
        node = _mapping(artifact)
        assert _sha256(REPO / str(node["path"])) == node["sha256"], node["path"]

    # the committed checks are the declared ones, with the accepted replay digests
    performed = [_mapping(node) for node in _sequence(record["checks_performed"])]
    assert [node["id"] for node in performed] == list(cc.REQUIRED_CHECK_IDS)
    pins = {str(node["id"]): _mapping(node["pins"]) for node in performed}
    for check_id, accepted in cc.ACCEPTED_REPLAY_DIGESTS.items():
        assert pins[check_id] == dict(accepted), check_id

    # the payload digest covers what it says
    digest = hashlib.sha256(gb.payload_json(record).encode("utf-8")).hexdigest()
    determinism = _mapping(record["determinism"])
    assert digest == determinism["regeneration_sha256"]
    assert determinism["bit_identical"] is True
    assert determinism["content_assertions_passed"] is True

    # the record is a snapshot: its own recorded evidence rebuilds its payload
    commit = str(_mapping(record["source_manifest"])["code_commit"])
    assert re.fullmatch(r"[0-9a-f]{40}", commit), commit
    live = gb.collect_evidence(REPO, allow_dirty=True, checks=cc.CRYPTO_CHECKS, suite_specs=())
    recorded = tuple(_check_result_from_json(node) for node in performed)
    suites = tuple(
        gb.SuiteResult(
            path=str(_mapping(node)["path"]),
            collected=int(_mapping(node)["collected"]),
            role=str(_mapping(node)["role"]),
        )
        for node in _sequence(record["test_suites"])
    )
    rebuilt = gb.build_record(dataclasses.replace(live, checks=recorded, suites=suites))
    assert _payload_without_the_live_readings(rebuilt) == _payload_without_the_live_readings(record)
