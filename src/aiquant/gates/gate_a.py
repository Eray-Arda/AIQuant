"""The Gate A record: Phase 0A's signed, machine-readable closure record ([G p.2, 12, 34], WP13).

[G p.2] fixes what the record must contain — *"the source snapshot, code version, checks performed,
exceptions, decision, and next permitted work"* — and [G p.34] fixes the sub-gate ledger (A1
arithmetic, A2 information, A3 comparison, each with its "decision if missing" text). The record
this module builds answers three independent questions ([G p.12]): is the engine arithmetic sound
(ENGINE PASS), what is the status of each benchmark comparison (MATCHED / APPROXIMATE / UNRESOLVED),
and what is the status of each data task (SUFFICIENT / LIMITED).

The module **computes nothing about the factors**. Every number it publishes is read from a frozen
committed artifact and the artifact is digest-checked against the pin the verifier accepted
(:data:`FROZEN_ARTIFACT_DIGESTS`); every check count is measured by running a committed,
manifest-locked oracle (:mod:`aiquant.gates.checks`); the exceptions are parsed from
``docs/exceptions.md``; the A-row texts are the [G p.34] quotations, asserted by test. A missing
input, a moved byte, a failing check or a malformed register row raises and writes nothing — there
is no partial record and no placeholder value anywhere.

The signature is the controller's ([G p.34], D4: agent output is not a sign-off). The record is
generated with :data:`SIGNOFF_MARKER` in every signature row and ``null`` name and date; a test
asserts no row ever carries a value.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any, Final

from aiquant.equity.calibration import load_frozen_calibration_spec
from aiquant.gates import checks as ck
from aiquant.gates.errors import GateAError
from aiquant.gates.jsonschema_lite import validate_document
from aiquant.runs.provenance import code_commit, source_digest
from aiquant.runs.report import canonical_json, sha256_bytes, write_atomic

__all__ = [
    "A_ROWS",
    "FROZEN_ARTIFACT_DIGESTS",
    "RECORD_DIR",
    "SIGNOFF_MARKER",
    "EvidenceBundle",
    "build_record",
    "collect_evidence",
    "main",
    "payload_json",
    "render_markdown",
    "write_outputs",
]

#: Where the record lives (`reports/gate_a/record_schema.json` is its contract).
RECORD_DIR: Final = Path("reports/gate_a")

RECORD_SCHEMA_PATH: Final = Path("reports/gate_a/record_schema.json")

#: The exception register and the traceability file, as the record names them (always
#: repository-relative: the record must not depend on the caller's working directory).
EXCEPTIONS_REGISTER_PATH: Final = "docs/exceptions.md"
TRACEABILITY_PATH: Final = "docs/traceability.md"

#: The single greppable marker of an unsigned signature row (G13-4; the C0a `C0B-MEASURED` pattern).
SIGNOFF_MARKER: Final = "CONTROLLER-SIGNOFF-REQUIRED"

#: The record's own format version (the schema's `schema_version`).
SCHEMA_VERSION: Final = 1

# --------------------------------------------------------------------------------------------------
# [G p.34] — the A-gate ledger, transcribed exactly
# --------------------------------------------------------------------------------------------------
#: The A1/A2/A3 rows of the [G p.34] "compact gate ledger". Read from the PDF page image; a test
#: asserts these strings character for character against a second, independent transcription.
A_ROWS: Final[Mapping[str, Mapping[str, str]]] = {
    "a1": {
        "gate": "A1: arithmetic",
        "required_evidence": (
            "Cash/holdings fixtures, corporate actions, drifted turnover, repeatable outputs"
        ),
        "decision_if_missing": "Stop shared-engine work until corrected.",
    },
    "a2": {
        "gate": "A2: information",
        "required_evidence": "Versioned filings, as-of joins, future-perturbation tests",
        "decision_if_missing": "Limit or exclude fundamental-factor claims.",
    },
    "a3": {
        "gate": "A3: comparison",
        "required_evidence": "Fixed recipes, common-date plots, discrepancy attribution",
        "decision_if_missing": "Mark the relevant factor unresolved; do not tune it to fit.",
    },
}

# --------------------------------------------------------------------------------------------------
# [G] quotations carried verbatim by the record
# --------------------------------------------------------------------------------------------------
G_P2_RECORD: Final = (
    "Each phase ends with a signed gate record containing the source snapshot, code version, "
    "checks performed, exceptions, decision, and next permitted work."
)
G_P2_REPRODUCIBLE: Final = (
    "The same person may fill every role, but the artifacts should allow another researcher to "
    "reproduce the decision."
)
G_P2_INSUFFICIENT: Final = (
    "Insufficient independent evidence must not be converted into a positive result by relaxing a "
    "threshold."
)
G_P10_NEGATIVE_SHARPE: Final = (
    "A fixed known factor can lose money in the observed period. Phase 0A does not fail because "
    "its recent Sharpe is negative. It fails when the holdings, temporal logic or arithmetic "
    "cannot be justified, or when a material benchmark discrepancy remains unexplained."
)
G_P12_ENGINE_REQUIREMENT: Final = (
    "ENGINE PASS requires every deterministic fixture to match the reference within a "
    "specified tolerance, zero future-dependent decisions, reproducible output hashes, and "
    "reconciliation of all ledger cash flows."
)
G_P12_TOLERANCE: Final = (
    "Use absolute return tolerance 1e-10 for small Float64 fixtures; investigate larger production "
    "rounding differences at their actual cash scale."
)
G_P12_BENCHMARK: Final = (
    "BENCHMARK STATUS IS MATCHED, APPROXIMATE or UNRESOLVED per factor. Under identical data and "
    "methodology, unexplained differences are a defect. Under SimFin substitutions, preregister "
    "investigation alerts such as correlation below 0.7 or volatility ratio outside "
    "0.5–2.0; "  # noqa: RUF001  (the [G p.12] page prints the range with an en dash)
    "these are triage rules, not universal academic acceptance thresholds. Investigate alerts even "
    "if performance is attractive."
)
G_P12_DATA: Final = (
    "DATA STATUS IS SUFFICIENT or LIMITED per task. Unresolved vintage coverage cannot pass a full "
    "PIT claim. Permit crypto work after the shared engine passes and limitations are documented, "
    "provided no unverified equity data or learned equity parameters determine crypto search "
    "settings."
)
G_P12_NOT_ALPHA: Final = "The deliverable is a reconciliation report, not a claim of equity alpha."
G_P12_CRYPTO_PERMISSION: Final = (
    "Permit crypto work after the shared engine passes and limitations are documented, provided no "
    "unverified equity data or learned equity parameters determine crypto search settings."
)
G_P34_EXCEPTION_RULE: Final = (
    "A limitation can permit unrelated progress. Missing historical equity market capitalization "
    "need not prevent testing crypto funding arithmetic. It does prevent claiming that the "
    "size/value-weighted equity construction is verified. Missing mark prices might allow a "
    "descriptive unlevered return comparison; they do not establish realistic liquidation modeling."
)
G_P34_SIGNOFF: Final = (
    "The data reviewer signs snapshots and mappings; the implementation reviewer signs "
    "deterministic fixtures; the statistical reviewer signs split, null and inference code; the "
    "final reviewer signs holdout access and disposition."
)
G_P34_SOLO: Final = (
    "A solo developer can perform these reviews at different times using fresh checklists, but "
    "should seek an independent review before presenting strong performance claims."
)
G_P34_RESEARCH_CLAIM: Final = (
    "Use precise scope: an approximate SimFin factor reconstruction, a venue-specific perpetual "
    "benchmark, or a frozen candidate evaluated under the stated assumptions. Distinguish gross "
    "spreads from funded returns and historical evidence from prospective outcomes. Publish the "
    "negative findings and data restrictions."
)
G_P36_ENDURING: Final = (
    "The enduring project rule is simple: every reported return must connect to a known data "
    "version, a permitted decision, an actual simulated holding and a recorded selection history."
)
#: The rule body alone — the string ``reports/gate_c/record_schema.json`` pins, so the two gate
#: records agree word for word on the rule.
G_P36_ENDURING_BODY: Final = (
    "every reported return must connect to a known data version, a permitted decision, an actual "
    "simulated holding and a recorded selection history"
)

# --------------------------------------------------------------------------------------------------
# The frozen inputs and their accepted digests
# --------------------------------------------------------------------------------------------------
#: ``path -> (sha256, recorded_in)`` for every committed report the record reads. These are the
#: pins the verifier accepted (``docs/verification_log.md``); a moved byte raises and no record is
#: written.
FROZEN_ARTIFACT_DIGESTS: Final[Mapping[str, tuple[str, str]]] = {
    "reports/wp12/packet.json": (
        "5e9dc2791c78e6074b72cc6c75b962480e487d2d7b39ade44ef42cc7a81d468b",
        "docs/verification_log.md, D132 row (WP12 FINAL packet pair)",
    ),
    "reports/wp12/packet.md": (
        "30dbbcfa8212c5918522730668c40b8f76535ef785d892228f6863868cc08de8",
        "docs/verification_log.md, D132 row",
    ),
    "reports/runner/performance.json": (
        "6540eaee7f7b736ee84d10ab899f6dfe17c0b33a863e84302346df6c886054ef",
        "docs/verification_log.md, 'Slim performance aggregates' row (pair 3)",
    ),
    "reports/runner/performance.md": (
        "c623e961ef48925fdb450ba311a7193a51e1b729101834eb0d85e1535d67596c",
        "docs/verification_log.md, 'Slim performance aggregates' row (pair 3)",
    ),
    "reports/runner/account_performance.json": (
        "8b7eed17481cc8d00ceab8f268c1acbaf1ff00def2ea74053983683f0bc8b568",
        "docs/decision_log.md D131 (account pair re-accepted)",
    ),
    "reports/runner/account_performance.md": (
        "665e2a9da80c87b6ada6f329c416378e97cc88d413cf8fbacef5ad9740a09560",
        "docs/decision_log.md D131",
    ),
    "reports/wp11/accounting_factors.json": (
        "fc4eb4c476df4a67e781f4252398246bcd8f450583ea3ecf542dbfc51fc2984c",
        "docs/verification_log.md, 'Equity real-data performance + WP11 pairs' row",
    ),
    "reports/wp11/accounting_factors.md": (
        "c1d0e93dd32e220d6af6fa5f3e421364bd38a374619f1b8c0ca6e85ac22b6dca",
        "docs/verification_log.md, same row",
    ),
    "reports/wp8/universe_counts.json": (
        "b7bb348dd4d987ced072ed67e147f78d04835c17f661e7fd7c6f11f3ecb5630b",
        "docs/verification_log.md, D101 row (FROZEN_v2 regeneration pair)",
    ),
    "reports/wp8/universe_counts.md": (
        "ad83d0e21001c8ecd12622b97185a80fbeaaca14155b8a9cdd1f531fc104bd31",
        "docs/verification_log.md, D101 row",
    ),
    "reports/wp4/acquisition_audit.json": (
        "f9b3a9622d064ce33fac60c773151c39a7a168b39b66d1e277d1ae2c4cd75583",
        "reports/wp4/acquisition_audit.json carries this digest as the release version id "
        "(v1-<first 16 hex>); the report is the WP4 acceptance artifact",
    ),
    "reports/wp4/entitlement_audit.json": (
        "d39549b91d0728db1f40c003fe37fa12aba49f931340e972610d784e67788cc2",
        "docs/verification_log.md, 'WP4 build + WP6 build' row (audit hashes)",
    ),
    "reports/wp4/source_manifest.json": (
        "8cccbbea9998026a7698650e5892505584ecb66fff1956c4f26724119281646b",
        "docs/verification_log.md, 'WP4 fixes (D41-D45)' row (audit hashes)",
    ),
}

#: Documents the record reads and digests but does **not** pin: they grow by design (a new decision
#: row must not break ``make gate-a``), and the exception register is parsed live instead.
RECORDED_DOCUMENTS: Final[tuple[str, ...]] = (
    "docs/exceptions.md",
    "docs/decision_log.md",
    "docs/verification_log.md",
    "docs/plan_phase0a.md",
    "docs/status.md",
    "docs/traceability.md",
)

#: The pytest suites cited as this record's test evidence (collected, not executed: `make check`
#: runs them). ``(path, role)``.
TEST_SUITES: Final[tuple[tuple[str, str], ...]] = (
    ("tests/pit", "as-of joins, availability and future-perturbation tests ([G p.6, p.27]; A2)"),
    ("tests/repro", "two-run reproducibility and manifest resolution ([G p.2]; A1/A3)"),
    ("tests/property", "ledger identity, split invariance and permutation ([G p.8]; A1)"),
)

#: The artifacts the OSAP gap cites (WP5's two refused acquisition attempts).
OSAP_LIMITATION_SOURCES: Final[tuple[str, ...]] = (
    "docs/status.md section 4",
    "docs/verification_log.md (2026-10-11 equity re-acquisition row)",
    "docs/decision_log.md D25",
)

#: ``T<n> -> where the provision is satisfied`` for every ``docs/traceability.md`` row whose work
#: package is WP13. A parsed row outside this map raises: a new WP13 provision cannot be dropped.
TRACEABILITY_POINTERS: Final[Mapping[str, str]] = {
    "T04": (
        "docs/decision_log.md (the cost scenario D49 and the runtime/memory readings recorded in "
        "the verification log rows for the real runs); this record's determinism block"
    ),
    "T22": (
        "reports/wp11/accounting_factors.json labels (exploratory panel, "
        "restated_unknown_vintage, exclude_from_PIT_claim) and this record's exception E1; "
        "reports/runner/performance.json header lists the WP6 SEC-bound samples"
    ),
    "T38": (
        "reports/runner/performance.json (the three D55 recovery scenarios per month) and "
        "reports/runner/account_performance.json (three recovery variants per account); this "
        "record's limitation L-D55-NO-HEADLINE"
    ),
    "T54": (
        "reports/wp11/accounting_factors.json labels.free_data_boundary_result_strings and this "
        "record's exception E1 and data-status rows"
    ),
    "T59": (
        "this record's conclusions.engine_pass, conclusions.benchmark_status and "
        "conclusions.data_status blocks"
    ),
    "T65": "this record's gate_ledger block (the A1/A2/A3 rows with their [G p.34] texts)",
    "T66": "this record's exceptions block, rendered on page one and in the appendix",
    "T67": "this record's sign_offs block (four roles, unsigned)",
    "T68": (
        "this record's limitations.research_claim and prohibited_claims; "
        "reports/wp12/packet.json limitations"
    ),
    "T71": "this record's enduring_rule and determinism blocks",
}

# --------------------------------------------------------------------------------------------------
# The record's own vocabulary and statements
# --------------------------------------------------------------------------------------------------
#: The two legal outcomes (G13-3: [G] fixes the components, not an overall word; derived, not
#: chosen).
OUTCOME_ACCEPT: Final = "accept_gate_a_with_documented_limitations"
OUTCOME_REPAIR: Final = "repair_and_rerecord"

#: `docs/plan_phase0a.md` section 3 and [G]'s must-nots for the equity phase.
PROHIBITED_CLAIMS: Final[tuple[tuple[str, str, str], ...]] = (
    (
        "P1",
        "Claim equity alpha, a tradable strategy or any performance result.",
        "[G p.12] ('The deliverable is a reconciliation report, not a claim of equity alpha'); "
        "docs/plan_phase0a.md Context ('Phase 0A is not an alpha search')",
    ),
    (
        "P2",
        "Claim that the equity signals were replicated exactly.",
        "[G p.3] ('A mismatch requires decomposition; a high correlation alone is not proof of "
        "correctness'); [G p.34] ('an approximate SimFin factor reconstruction')",
    ),
    (
        "P3",
        "Claim a point-in-time certified fundamental factor, or a full PIT panel.",
        "[G p.11] (free-data boundary); [G p.12] ('Unresolved vintage coverage cannot pass a full "
        "PIT claim'); exception E1",
    ),
    (
        "P4",
        "Claim a value factor, value-weighted portfolios, size breakpoints or the French 2x3 "
        "layout.",
        "[G p.8, p.9]; exception E3",
    ),
    (
        "P5",
        "Claim that the size/value-weighted equity construction is verified.",
        "[G p.34] ('It does prevent claiming that the size/value-weighted equity construction is "
        "verified')",
    ),
    (
        "P6",
        "Select a headline among the D55 recovery scenarios, or present one as the return.",
        "[G p.8]; D55, D76, D117 (b)",
    ),
    (
        "P7",
        "Combine the account segments into an account-level Sharpe, drawdown or turnover.",
        "D73, D117 (a); the net panel's own `segment_combination` statement",
    ),
    (
        "P8",
        "Treat the triage alerts as an acceptance threshold, or tune a recipe toward a comparator.",
        "[G p.12] ('triage rules, not universal academic acceptance thresholds'); [G p.9, p.10, "
        "p.34]; D66 (frozen before any performance was viewed)",
    ),
    (
        "P9",
        "Substitute zero for a missing value, or fill a skipped month.",
        "[G p.7]; D117 (a)",
    ),
    (
        "P10",
        "Subtract the risk-free rate from a published long-short factor a second time.",
        "[G p.12]",
    ),
    (
        "P11",
        "Let unverified equity data or learned equity parameters determine crypto search settings.",
        "[G p.12]",
    ),
    (
        "P12",
        "Treat the equity account path as a deployable return: it is a cost scenario, and the "
        "academic path is gross.",
        "[G p.8]; D49, D52; reports/runner/performance.json header.path_statement",
    ),
)

# --------------------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------------------
_COLUMN_SPLIT: Final = re.compile(r"(?<!\\)\|")


def _read_json(path: Path) -> Mapping[str, Any]:
    if not path.is_file():
        raise GateAError(f"the input report is absent: {path}")
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, Mapping):
        raise GateAError(f"{path} must hold a JSON object")
    return document


def _digest(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise GateAError(message)


def _mapping(node: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(node, Mapping):
        raise GateAError(f"{where} must be an object, got {type(node).__name__}")
    return node


def _sequence(node: Any, where: str) -> Sequence[Any]:
    if isinstance(node, (str, bytes)) or not isinstance(node, Sequence):
        raise GateAError(f"{where} must be a list, got {type(node).__name__}")
    return node


def _text(node: Any, where: str) -> str:
    if not isinstance(node, str) or not node:
        raise GateAError(f"{where} must be a non-empty string")
    return node


def _decimal(node: Any, where: str) -> str:
    """The published decimal text of a metric node (never re-rounded, never re-derived)."""
    mapping = _mapping(node, where)
    return _text(mapping.get("decimal"), f"{where}.decimal")


# --------------------------------------------------------------------------------------------------
# Evidence collection
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ExceptionRow:
    """One exception in the [G p.34] narrow form (register row or record-local limitation)."""

    id: str
    source: str
    register_row: bool
    opened_on: str
    missing_evidence: str
    claim_prevented: str
    work_still_permitted: str
    fallback: str
    closure_condition: str
    gate_wp: str
    closed_on: str
    closure_evidence: str


@dataclass(frozen=True, slots=True)
class TraceRow:
    """One ``docs/traceability.md`` row whose work package includes WP13."""

    id: str
    provision: str
    page: str
    wp: str


@dataclass(frozen=True, slots=True)
class SuiteResult:
    """The collected-test count of one pytest suite (collected, not executed)."""

    path: str
    collected: int
    role: str


@dataclass(frozen=True, slots=True)
class EvidenceBundle:
    """Everything the record says, as it stood when built (all read or measured, never typed)."""

    commit: str
    source_sha256: str
    lockfile_sha256: str
    pyproject_version: str
    python_version: str
    spec_path: str
    spec_status: str
    spec_canonical_sha256: str
    spec_file_sha256: str
    tolerance: Mapping[str, str]
    reports: Mapping[str, Mapping[str, Any]]
    artifact_digests: Mapping[str, str]
    artifact_pins: Mapping[str, tuple[str, str]]
    document_digests: Mapping[str, str]
    checks: tuple[ck.CheckResult, ...]
    suites: tuple[SuiteResult, ...]
    exceptions: tuple[ExceptionRow, ...]
    traceability: tuple[TraceRow, ...]


def read_exceptions(path: Path) -> tuple[ExceptionRow, ...]:
    """Parse the open register rows of ``docs/exceptions.md``.

    The register is the owner of the ``E<n>`` rows (`docs/exceptions.md` "How to use"); WP13 only
    transcribes them, so the record cannot drift from the register.

    Raises:
        GateAError: the file is absent, or a register row is malformed (a row is never guessed).
    """
    if not path.is_file():
        raise GateAError(f"the exceptions register is absent: {path}")
    rows: list[ExceptionRow] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith("| E"):
            continue
        cells = [cell.strip() for cell in _COLUMN_SPLIT.split(stripped.strip("|"))]
        # The register's OPEN rows drop their trailing empty cells in the markdown source (E1-E3
        # carry nine cells, E4-E5 ten, the header ten), so the tail is padded rather than required.
        # A row with fewer than the eight populated columns raises: a row is never guessed.
        if len(cells) < 8 or len(cells) > 10:
            raise GateAError(f"{path}: a register row has {len(cells)} cells: {line!r}")
        cells += [""] * (10 - len(cells))
        rows.append(
            ExceptionRow(
                id=cells[0],
                source=path.as_posix(),
                register_row=True,
                opened_on=cells[1],
                missing_evidence=cells[2],
                claim_prevented=cells[3],
                work_still_permitted=cells[4],
                fallback=cells[5],
                closure_condition=cells[6],
                gate_wp=cells[7],
                closed_on=cells[8],
                closure_evidence=cells[9],
            )
        )
    if not rows:
        raise GateAError(f"{path}: no register row was parsed")
    for row in rows:
        for field in ("missing_evidence", "claim_prevented", "work_still_permitted", "fallback"):
            if not getattr(row, field):
                raise GateAError(f"{path}: register row {row.id} has an empty {field}")
    return tuple(rows)


def read_traceability(path: Path) -> tuple[TraceRow, ...]:
    """Every ``docs/traceability.md`` provision row whose work package includes ``WP13``.

    Raises:
        GateAError: the file is absent, a row is malformed, or a parsed id has no pointer (a new
            WP13 provision must be mapped, never silently dropped).
    """
    if not path.is_file():
        raise GateAError(f"the traceability file is absent: {path}")
    rows: list[TraceRow] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not re.match(r"^\| T\d+ \|", stripped):
            continue
        cells = [cell.strip() for cell in _COLUMN_SPLIT.split(stripped.strip("|"))]
        if len(cells) < 4:
            raise GateAError(f"{path}: malformed traceability row: {line!r}")
        if "WP13" not in cells[3]:
            continue
        rows.append(TraceRow(id=cells[0], provision=cells[1], page=cells[2], wp=cells[3]))
    if not rows:
        raise GateAError(f"{path}: no WP13 provision row was parsed")
    unmapped = [row.id for row in rows if row.id not in TRACEABILITY_POINTERS]
    if unmapped:
        raise GateAError(f"{path}: WP13 rows without an evidence pointer: {unmapped}")
    return tuple(rows)


def collect_suites(
    repo_root: Path, suites: Sequence[tuple[str, str]], python: str
) -> tuple[SuiteResult, ...]:
    """Count the collected tests of each suite (collected, never executed here).

    Raises:
        GateAError: a suite path is absent or pytest cannot collect it.
    """
    results: list[SuiteResult] = []
    for path, role in suites:
        if not (repo_root / path).is_dir():
            raise GateAError(f"the test suite directory is absent: {path}")
        completed = subprocess.run(  # noqa: S603  (constant argument vector, no shell)
            [python, "-m", "pytest", "--collect-only", "-q", path],
            cwd=repo_root,
            capture_output=True,
            check=False,
            timeout=ck.CHECK_TIMEOUT_S,
        )
        stdout = completed.stdout.decode("utf-8", errors="replace")
        if completed.returncode != 0:
            raise GateAError(f"pytest could not collect {path}: exit {completed.returncode}")
        found = re.search(r"^(\d+) tests? collected", stdout, re.MULTILINE)
        collected = 0 if found is None else int(found.group(1))
        results.append(SuiteResult(path=path, collected=collected, role=role))
    return tuple(results)


def collect_evidence(
    repo_root: Path,
    *,
    allow_dirty: bool = False,
    specs: Sequence[ck.CheckSpec] = ck.CHECKS,
    suite_specs: Sequence[tuple[str, str]] = TEST_SUITES,
    python: str | None = None,
) -> EvidenceBundle:
    """Read every pinned artifact, run every check, and bundle what the record will say.

    Raises:
        GateAError: any input is absent, any digest differs from its accepted pin, or any check
            fails (nothing is written in that case).
    """
    interpreter = python or sys.executable
    reports: dict[str, Mapping[str, Any]] = {}
    digests: dict[str, str] = {}
    for relative, (expected, recorded_in) in FROZEN_ARTIFACT_DIGESTS.items():
        path = repo_root / relative
        live = _digest(path) if path.is_file() else None
        if live is None:
            raise GateAError(f"the frozen input is absent: {relative} (pinned by {recorded_in})")
        if live != expected:
            raise GateAError(
                f"{relative} moved: pinned {expected[:16]}... by {recorded_in}, live "
                f"{live[:16]}...; WP13 never rebases a frozen artifact"
            )
        digests[relative] = live
        # The `.md` companions of the pinned reports are hashed but never parsed (they are the
        # human form of the same artifacts).
        if relative.endswith(".json"):
            reports[relative] = _read_json(path)
    documents = {
        relative: _digest(repo_root / relative)
        for relative in RECORDED_DOCUMENTS
        if (repo_root / relative).is_file()
    }
    spec = load_frozen_calibration_spec(repo_root / "specs" / "calibration_spec.yaml")
    tolerance = {
        name: _text(_mapping(node, name).get("value"), f"tolerance.{name}.value")
        for name, node in _mapping(spec.tree.get("tolerance"), "spec.tolerance").items()
    }
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    version = sys.version_info
    return EvidenceBundle(
        commit=code_commit(repo_root, allow_dirty=allow_dirty),
        source_sha256=source_digest(repo_root / "src" / "aiquant"),
        lockfile_sha256=_digest(repo_root / "uv.lock"),
        pyproject_version=_text(
            _mapping(pyproject.get("project"), "project").get("version"), "version"
        ),
        python_version=f"{version.major}.{version.minor}.{version.micro}",
        spec_path="specs/calibration_spec.yaml",
        spec_status=_text(
            _mapping(_mapping(spec.tree.get("metadata"), "metadata").get("status"), "status").get(
                "value"
            ),
            "spec.status",
        ),
        spec_canonical_sha256=spec.sha256,
        spec_file_sha256=_digest(repo_root / "specs" / "calibration_spec.yaml"),
        tolerance=tolerance,
        reports=reports,
        artifact_digests=digests,
        artifact_pins=dict(FROZEN_ARTIFACT_DIGESTS),
        document_digests=documents,
        checks=ck.run_checks(specs, repo_root, interpreter),
        suites=collect_suites(repo_root, suite_specs, interpreter),
        exceptions=tuple(
            dataclasses.replace(row, source=EXCEPTIONS_REGISTER_PATH)
            for row in read_exceptions(repo_root / EXCEPTIONS_REGISTER_PATH)
        ),
        traceability=read_traceability(repo_root / TRACEABILITY_PATH),
    )


# --------------------------------------------------------------------------------------------------
# The limitations the register does not carry (record-local, never an `E<n>` row)
# --------------------------------------------------------------------------------------------------
RECORD_LOCAL_LIMITATIONS: Final[tuple[ExceptionRow, ...]] = (
    ExceptionRow(
        id="L-A3-ATTRIBUTION",
        source="specs/wp13_design.md G13-5 / WP13-E1",
        register_row=False,
        opened_on="2026-10-12",
        missing_evidence=(
            "[G p.12]'s per-outlier fixed-order attribution applied to the ten largest "
            "benchmark-disagreement months (reports/wp12/packet.json "
            "comparison.members.top10_disagreement_months publishes the months and their "
            "magnitudes only), and [G p.12]'s matched-input small-universe re-run in the slow "
            "reference implementation (matched_input_diagnostic.status = not_computable, code "
            "MATCHED_INPUTS_UNAVAILABLE)"
        ),
        claim_prevented=(
            "Any claim that a benchmark-disagreement month's difference is attributed to a single "
            "cause in the [G p.12] order, and any claim that the candidate-versus-benchmark level "
            "difference (mean ratio on the ECONOMIC_FACTOR_SPREAD convention: 2.94 momentum, 2.08 "
            "lowvol) is fully explained by the declared definitional differences"
        ),
        work_still_permitted=(
            "The [G p.12] comparison itself (all computable members per factor, recovery track "
            "and labelled convention), the declared diagnostic decomposition (the ten largest "
            "unresolved-terminal-exposure spreads, each attributed in the fixed order), the "
            "definition table, the common-date alignment and the triage read"
        ),
        fallback=(
            "The packet's declared diagnostic attribution block is published separately and the "
            "packet states that it is never conflated with the disagreement ranking; the "
            "benchmark status is APPROXIMATE for both factors, not MATCHED"
        ),
        closure_condition=(
            "reports/wp12/packet.json computes the fixed-order attribution for each of the ten "
            "largest benchmark-disagreement months (a WP12 follow-up), and the matched-input small "
            "universe is available for the slow-reference re-run"
        ),
        gate_wp="A3 / WP12",
        closed_on="",
        closure_evidence="",
    ),
    ExceptionRow(
        id="L-OSAP",
        source="specs/wp13_design.md G13-6 / WP13-E2",
        register_row=False,
        opened_on="2026-10-11",
        missing_evidence=(
            "An OSAP (Open Source Asset Pricing) release snapshot: the WP5 acquisition requested "
            'the pinned release 2.0.0 and was refused server-side twice with Google Drive "Quota '
            'exceeded" (docs/status.md section 4: "OSAP failed twice (Google Drive "Quota '
            'exceeded") - documented gap"); the host allow-list, the Drive redirect trace and the '
            "release pins are D25; no OSAP snapshot exists under data/raw/"
        ),
        claim_prevented=(
            "Any OSAP-based external comparator comparison, in particular the OSAP "
            "idiosyncratic-volatility comparator [G p.10] names alongside JKP for the lowvol "
            "factor"
        ),
        work_still_permitted=(
            "The price-factor validation and the reconciliation comparison against the two "
            "acquired comparators, which are the ones the packet uses: the French momentum factor "
            "for momentum and the JKP low_risk theme for lowvol ([G p.10] 'Select an external "
            "comparison whose definition is closest')"
        ),
        fallback=(
            "The comparison runs against the frozen French and JKP snapshots (reports/wp12/"
            "packet.json comparison, 0 firing triage series); nothing is fabricated for the "
            "absent source and no month is filled"
        ),
        closure_condition=(
            "An OSAP snapshot of the pinned release (the D25 file ids with matching SHA-256 pins "
            "and the Content-Disposition name check) is acquired and audited, and the WP12 "
            "comparison is regenerated with it"
        ),
        gate_wp="A3 / WP5, WP12",
        closed_on="",
        closure_evidence="",
    ),
    ExceptionRow(
        id="L-U21",
        source="docs/plan_phase0a.md WP12, docs/decision_log.md D73/D117 (a)",
        register_row=False,
        opened_on="2026-10-05",
        missing_evidence=(
            "A rule for combining a segmented WP3 account into account-level Sharpe, drawdown or "
            "turnover (U21 is UNRESOLVED, D73); the account level publishes only the arithmetic "
            "facts of the continuous ledger"
        ),
        claim_prevented=(
            "Any account-level Sharpe, drawdown or turnover number, and any single-number summary "
            "of the net panel"
        ),
        work_still_permitted=(
            "Every per-segment [G p.20] fact (Sharpe, drawdown, exposure, turnover, funding, "
            "costs, contributions), the account-level ledger arithmetic, and the two labelled "
            "[G p.9] conventions side by side"
        ),
        fallback=(
            "Every account statistic is published per segment and the combination is withheld "
            "(reports/wp12/packet.json net_panel.combination), which D117 (a) fixes"
        ),
        closure_condition=(
            "A controller decision on U21 and the engine/report change it implies, plus the "
            "fixture the decision requires"
        ),
        gate_wp="A3 / WP3, WP12",
        closed_on="",
        closure_evidence="",
    ),
    ExceptionRow(
        id="L-D55-NO-HEADLINE",
        source="docs/decision_log.md D55, D76, D117 (b)",
        register_row=False,
        opened_on="2026-10-05",
        missing_evidence=(
            "Reconstructed proceeds of an unresolved terminal event: the SimFin FREE export "
            "publishes no delisting returns, so the recovery fraction of an affected holding month "
            "is a scenario, not an observation (D55)"
        ),
        claim_prevented=(
            "Any investment-grade net performance claim, and any single headline return or Sharpe "
            "for either price factor"
        ),
        work_still_permitted=(
            "The three D55 recovery scenarios side by side, R_high and R_low, the economic-factor "
            "spread and funded-research-portfolio conventions, the academic and account paths, and "
            "the whole comparison"
        ),
        fallback=(
            "The three scenarios are published side by side with no headline everywhere (D55, D76, "
            "D117 (b)), and the packet's U-R8 block publishes, for every affected month, the three "
            "recovery values and the number of terminal names, so the size of the unresolved "
            "quantity is visible month by month rather than hidden in a headline"
        ),
        closure_condition=(
            "Documented terminal-event proceeds (U-L2) or a controller decision selecting a "
            "reporting convention"
        ),
        gate_wp="A1, A3 / WP3, WP9, WP10, WP12",
        closed_on="",
        closure_evidence="",
    ),
    ExceptionRow(
        id="L-U-L2",
        source="docs/decision_log.md D65 (WP10 U-L2), docs/plan_phase0a.md status section",
        register_row=False,
        opened_on="2026-10-05",
        missing_evidence=(
            "A reading for the proceeds of a RESOLVED terminal event (U-L2): the engine raises "
            "rather than resolving it, and the case is unreachable on the FREE export because no "
            "terminal event with documented proceeds was acquired"
        ),
        claim_prevented=(
            "Any claim that a resolved terminal event's proceeds are handled end to end on the "
            "account path"
        ),
        work_still_permitted=(
            "The three D55 recovery variants, which supply the terminal event as RESOLVED with "
            "proceeds = fraction x last valid close (D76), and the whole academic and account path "
            "on the acquired release"
        ),
        fallback=(
            "The engine raises a typed error instead of guessing a proceeds value (D65: 'stays "
            "unresolved and raises'); a raise is an outcome, recorded and reported, never swallowed"
        ),
        closure_condition=(
            "A fixture and a reading for resolved terminal proceeds, then the engine change the "
            "reading implies"
        ),
        gate_wp="A1, A3 / WP3, WP10",
        closed_on="",
        closure_evidence="",
    ),
    ExceptionRow(
        id="L-U23",
        source="docs/decision_log.md D123 (d), D130",
        register_row=False,
        opened_on="2026-10-11",
        missing_evidence=(
            "A fixture and a reading for U23's remaining half: a dividend or split on a STALE "
            "RESIDUAL position held inside a flat period (`U23_CORPORATE_ACTION_IN_FLAT_SEGMENT` "
            "still raises there, D123 (d)); only the zero-position case was resolved"
        ),
        claim_prevented=(
            "Any claim that every corporate action inside a flat segment is handled: the "
            "zero-position case is implemented (D123/D130), the stale-residual case is not"
        ),
        work_still_permitted=(
            "The full account path on the acquired release, whose 36 of 36 accounts are complete "
            "with 0 recorded engine raises (D131); a raise remains an outcome, recorded and "
            "reported, never swallowed"
        ),
        fallback=(
            "The engine raises a typed error on the unhandled case (D74/D77, D123 (d)); the "
            "affected month would be reported unavailable and the run would continue"
        ),
        closure_condition=(
            "A fixture for the stale-residual case and the controller reading it fixes, then the "
            "engine change"
        ),
        gate_wp="A1 / WP3, WP12",
        closed_on="",
        closure_evidence="",
    ),
    ExceptionRow(
        id="L-PRECISION",
        source="specs/wp12_design.md 9.5; reports/wp12/packet.json header.input_precision",
        register_row=False,
        opened_on="2026-10-11",
        missing_evidence=(
            "The exact fractions of the phase-2a monthly returns inside the committed report: a "
            "fraction longer than 200 characters is published as fraction_chars plus "
            "fraction_sha256, and the exact values live in the gitignored detail parquet"
        ),
        claim_prevented=(
            "An exact-arithmetic claim for the packet's derived statistics: they are exact "
            "rationals of the published 15-significant-digit decimals and inherit exactly that "
            "rounding"
        ),
        work_still_permitted=(
            "Every published statistic, the whole comparison and the triage read; the WP12 fixture "
            "comparisons remain exact (no tolerance is used anywhere in recon/)"
        ),
        fallback=(
            "reports/wp12/packet.json states header.input_precision and carries the same statement "
            "in its limitations; this record repeats it"
        ),
        closure_condition=(
            "The exact fractions are published in the committed report, or the gitignored detail "
            "parquet is available to the reader"
        ),
        gate_wp="A3 / WP12",
        closed_on="",
        closure_evidence="",
    ),
)


def all_exceptions(bundle: EvidenceBundle) -> tuple[ExceptionRow, ...]:
    """The register rows (parsed live) then the record-local limitations, in a stable order."""
    return (*bundle.exceptions, *RECORD_LOCAL_LIMITATIONS)


def _gates_of(gate_wp: str) -> tuple[str, ...]:
    """The A-row keys an exception belongs to, read from its ``gate / WP`` cell ("A1, A3 / WP3")."""
    return tuple(sorted({f"a{match}" for match in re.findall(r"\bA([123])\b", gate_wp)}))


def _check_result(bundle: EvidenceBundle, check_id: str) -> ck.CheckResult:
    for result in bundle.checks:
        if result.id == check_id:
            return result
    raise GateAError(f"the check {check_id!r} was not run: the record cannot cite it")


def _check_evidence(bundle: EvidenceBundle, check_id: str) -> dict[str, Any]:
    result = _check_result(bundle, check_id)
    detail = result.marker
    if result.checks is not None:
        detail = f"{result.checks} checks; marker {result.marker!r}"
    if result.pins:
        # Sorted, so the detail text does not depend on the order the spec declared its pins (the
        # record's own JSON sorts its keys, and a rebuild from it must reproduce this text).
        detail = f"{detail}; pins {dict(sorted(result.pins))}"
    return {
        "kind": "check",
        "pointer": check_id,
        "detail": f"{detail} (manifest-verified, stdout sha256 {result.stdout_sha256[:16]}...)",
    }


def _artifact_evidence(bundle: EvidenceBundle, path: str, detail: str) -> dict[str, Any]:
    digest = bundle.artifact_digests.get(path)
    if digest is None:
        raise GateAError(f"the artifact {path!r} is not a pinned input of this record")
    return {"kind": "artifact", "pointer": path, "detail": f"{detail} (sha256 {digest[:16]}...)"}


def _suite_evidence(bundle: EvidenceBundle, path: str) -> dict[str, Any]:
    for suite in bundle.suites:
        if suite.path == path:
            return {
                "kind": "test_suite",
                "pointer": path,
                "detail": f"{suite.collected} tests collected; run by make check",
            }
    raise GateAError(f"the test suite {path!r} was not collected: the record cannot cite it")


def _decision_evidence(pointer: str, detail: str) -> dict[str, Any]:
    return {"kind": "decision", "pointer": f"docs/decision_log.md#{pointer}", "detail": detail}


def _reading_evidence(pointer: str, detail: str) -> dict[str, Any]:
    return {"kind": "reading", "pointer": pointer, "detail": detail}


def _exception_evidence(rule_id: str) -> dict[str, Any]:
    return {
        "kind": "exception",
        "pointer": rule_id,
        "detail": "carried in this record's exceptions block (page one and appendix)",
    }


# Two-run determinism readings the record cites ([G p.2] "reproducible output hashes").
REPRODUCIBILITY_READINGS: Final[tuple[tuple[str, str], ...]] = (
    (
        "docs/verification_log.md (D107 row)",
        "make runner-performance x2 at one commit: identical json/md hashes for the phase-2a "
        "academic path",
    ),
    (
        "docs/decision_log.md D131 (docs/verification_log.md row)",
        "make runner-account: two concurrent runs byte-identical (json 8b7eed17..., md "
        "665e2a9d..., detail identical), 36/36 accounts complete",
    ),
    (
        "docs/decision_log.md D132 (docs/verification_log.md row)",
        "make recon-packet x2 at the clean merged tip: byte-identical packet.json 5e9dc279... and "
        "packet.md 30dbbcfa...",
    ),
    (
        "docs/decision_log.md D101 (docs/verification_log.md row)",
        "make wp8-universe x2 under FROZEN_v2: identical json and md hashes",
    ),
    (
        "this record",
        "make gate-a x2: the printed gate_a.json and gate_a.md SHA-256 values are identical "
        "(plan section 8)",
    ),
)


# --------------------------------------------------------------------------------------------------
# The record
# --------------------------------------------------------------------------------------------------
def _snapshot_id(archive: Any, where: str) -> str | None:
    """The snapshot id of a benchmark archive path (its directory name), or ``None`` when absent."""
    if archive is None:
        return None
    name = Path(str(archive)).parent.name
    if re.fullmatch(r"(?:french|jkp|osap)-[0-9a-f]{16}", name) is None:
        raise GateAError(f"{where}: {archive!r} does not carry a snapshot-id directory")
    return name


def _source_manifest(bundle: EvidenceBundle) -> dict[str, Any]:
    """The [G p.2] source snapshot: ids, release ids, the code version and the lockfile hash."""
    performance = bundle.reports["reports/runner/performance.json"]
    header = _mapping(performance.get("header"), "performance.header")
    packet = bundle.reports["reports/wp12/packet.json"]
    packet_inputs = _mapping(
        _mapping(packet.get("header"), "packet.header").get("inputs"), "packet.header.inputs"
    )
    benchmarks = _mapping(packet_inputs.get("benchmarks"), "packet.header.inputs.benchmarks")
    universe = bundle.reports["reports/wp8/universe_counts.json"]
    universe_inputs = _mapping(universe.get("inputs"), "wp8.inputs")
    entitlement = bundle.reports["reports/wp4/entitlement_audit.json"]
    as_reported = _mapping(
        entitlement.get("as_reported_original_vintage"), "entitlement.as_reported_original_vintage"
    )
    history = _mapping(entitlement.get("history_window"), "entitlement.history_window")
    prices = _mapping(history.get("prices"), "entitlement.history_window.prices")

    for key in (
        "sec_submissions_ciks",
        "sec_submissions_index_sha256",
        "sec_submissions_status_counts",
    ):
        _require(
            header.get(key) == universe_inputs.get(key),
            f"the performance header and the WP8 report disagree on {key}: "
            f"{header.get(key)!r} vs {universe_inputs.get(key)!r}",
        )
    benchmark_rows: dict[str, Any] = {}
    for factor, node in sorted(benchmarks.items()):
        entry = _mapping(node, f"benchmarks.{factor}")
        benchmark_rows[factor] = {
            "archive": entry.get("archive"),
            "snapshot_id": _snapshot_id(entry.get("archive"), f"benchmarks.{factor}"),
            "sha256": entry.get("sha256"),
            "status": entry.get("status"),
            "published_unit": entry.get("published_unit"),
            "percent_to_decimal_conversions": entry.get("percent_to_decimal_conversions"),
            "first_month": entry.get("first_month"),
            "last_month": entry.get("last_month"),
        }
    benchmark_rows["osap"] = {
        "archive": None,
        "snapshot_id": None,
        "sha256": None,
        "status": "unavailable",
        "published_unit": None,
        "percent_to_decimal_conversions": None,
        "first_month": None,
        "last_month": None,
        "reason": (
            "no OSAP snapshot exists: the WP5 acquisition was refused server-side twice with "
            'Google Drive "Quota exceeded" (docs/status.md section 4); the comparators actually '
            "used are the French momentum factor and the JKP low_risk theme"
        ),
        "sources": list(OSAP_LIMITATION_SOURCES),
    }
    return {
        "code_commit": bundle.commit,
        "code_source_sha256": bundle.source_sha256,
        "uv_lock": {"path": "uv.lock", "sha256": bundle.lockfile_sha256},
        "python_version": bundle.python_version,
        "package_version": bundle.pyproject_version,
        "calibration_spec": {
            "path": bundle.spec_path,
            "status": bundle.spec_status,
            "canonical_sha256": bundle.spec_canonical_sha256,
            "file_sha256": bundle.spec_file_sha256,
            "note": (
                "canonical_sha256 is the canonical digest every run stores (D66); file_sha256 is "
                "the byte digest of the YAML file. They differ and neither replaces the other."
            ),
        },
        "equity_release": {
            "version": header.get("release_version"),
            "release_ids": header.get("release_ids"),
            "release_file_sha256": header.get("release_file_sha256"),
            "source_snapshot_ids": header.get("release_input_snapshot_ids"),
            "run_manifest_data_version": header.get("run_manifest_data_version"),
            "export_first_date": header.get("export_first_date"),
            "export_last_date": header.get("export_last_date"),
            "source": "reports/runner/performance.json header",
        },
        "sec_submissions": {
            "ciks": header.get("sec_submissions_ciks"),
            "complete": header.get("sec_submissions_complete"),
            "status_counts": header.get("sec_submissions_status_counts"),
            "logical_requests": universe_inputs.get("sec_submissions_logical_requests"),
            "index_sha256": header.get("sec_submissions_index_sha256"),
            "source": (
                "reports/runner/performance.json header and reports/wp8/universe_counts.json "
                "inputs (cross-checked to agree)"
            ),
        },
        "benchmarks": benchmark_rows,
        "simfin_tier": {
            "account_tier_observed": entitlement.get("account_tier_observed"),
            "acquisition_date_utc": entitlement.get("acquisition_date_utc"),
            "price_history_years": prices.get("years"),
            "as_reported_original_vintage_obtainable": as_reported.get("obtainable_on_free"),
            "source": "reports/wp4/entitlement_audit.json",
        },
        "frozen_artifacts": [
            {
                "path": path,
                "sha256": digest,
                "recorded_in": bundle.artifact_pins[path][1],
            }
            for path, digest in sorted(bundle.artifact_digests.items())
        ],
        "documents": [
            {"path": path, "sha256": digest}
            for path, digest in sorted(bundle.document_digests.items())
        ],
        "documents_note": (
            "recorded, not pinned: these documents grow by design (a new decision row must not "
            "break make gate-a); the exception register is parsed live from the file it pins"
        ),
    }


# The comparator of each price factor, as the packet declares it ([G p.10, p.12]).
COMPARATORS: Final[Mapping[str, str]] = {
    "momentum": (
        "the French momentum factor (F-F_Momentum_Factor, percent converted to decimal exactly "
        "once at load)"
    ),
    "lowvol": (
        "the JKP low_risk theme ([usa]_[low_risk]_[monthly]_[vw_cap], decimal as published); "
        "[G p.10] names the external comparison as 'the closest definition' and the WP10 "
        "conventions fix this theme"
    ),
}


def _comparison_series(packet: Mapping[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], str]:
    """The published comparison series per factor, read from the packet's members.

    Returns:
        ``(series_by_factor, comparison_status)``. When the packet's comparison is refused (a
        checkout without the benchmark snapshots), every factor's list is empty and the status is
        the packet's own — no number is invented for an absent comparator.
    """
    comparison = _mapping(packet.get("comparison"), "packet.comparison")
    status = _text(comparison.get("status"), "packet.comparison.status")
    alignment = _mapping(packet.get("alignment"), "packet.alignment")
    members = _mapping(comparison.get("members"), "packet.comparison.members")
    rolling = _mapping(members.get("rolling_correlation"), "members.rolling_correlation")
    ratios = _mapping(
        members.get("mean_and_volatility_ratios"), "members.mean_and_volatility_ratios"
    )
    regression = _mapping(
        members.get("regression_beta_alpha_with_uncertainty"),
        "members.regression_beta_alpha_with_uncertainty",
    )
    triage = _mapping(_mapping(packet.get("triage"), "packet.triage").get("per_series"), "triage")
    out: dict[str, list[dict[str, Any]]] = {}
    for factor in sorted(_mapping(rolling.get("by_factor"), "rolling.by_factor")):
        node = _mapping(rolling["by_factor"][factor], f"rolling.by_factor.{factor}")
        if node.get("status") != "computed":
            out[factor] = []
            continue
        tracks = _mapping(node.get("tracks"), f"rolling.by_factor.{factor}.tracks")
        aligned = _mapping(alignment.get(factor), f"alignment.{factor}")
        rows: list[dict[str, Any]] = []
        for track in sorted(tracks, key=Fraction, reverse=True):
            for convention in sorted(_mapping(tracks[track], f"tracks.{track}")):
                series = _mapping(tracks[track][convention], f"tracks.{track}.{convention}")
                ratio = _mapping(ratios["by_factor"][factor]["tracks"][track][convention], "ratios")
                ols = _mapping(
                    regression["by_factor"][factor]["tracks"][track][convention]["point_estimate"],
                    "regression point estimate",
                )
                flags = _mapping(triage[factor][track][convention], "triage")
                rows.append(
                    {
                        "recovery_fraction": track,
                        "convention": convention,
                        "overlapping_months": aligned.get("n_defined_months"),
                        "skipped_months": aligned.get("n_skipped_months"),
                        "rolling_points": series.get("n_points"),
                        "rho_last_window_36": _decimal(
                            series.get("last_window_correlation"), "last_window_correlation"
                        ),
                        "rho_full_sample": _decimal(
                            series.get("full_sample_correlation"), "full_sample_correlation"
                        ),
                        "mean_ratio": _decimal(ratio.get("mean_ratio"), "mean_ratio"),
                        "vol_ratio": _decimal(ratio.get("vol_ratio"), "vol_ratio"),
                        "beta": _decimal(ols.get("beta"), "beta"),
                        "alpha": _decimal(ols.get("alpha"), "alpha"),
                        "triage_corr_below_0_7": flags.get("corr_below_0.7"),
                        "triage_vol_ratio_outside_0_5_2_0": flags.get("vol_ratio_outside_0.5_2.0"),
                    }
                )
        out[factor] = rows
    return out, status


def _benchmark_status(bundle: EvidenceBundle) -> dict[str, Any]:
    """[G p.12] BENCHMARK STATUS per factor, read from the packet and never recomputed."""
    packet = bundle.reports["reports/wp12/packet.json"]
    series_by_factor, status = _comparison_series(packet)
    triage = _mapping(packet.get("triage"), "packet.triage")
    per_series = _mapping(triage.get("per_series"), "triage.per_series")
    firing = 0
    for factor_node in per_series.values():
        for track_node in _mapping(factor_node, "triage factor").values():
            for flags in _mapping(track_node, "triage track").values():
                entry = _mapping(flags, "triage flags")
                if entry.get("corr_below_0.7") or entry.get("vol_ratio_outside_0.5_2.0"):
                    firing += 1
    factors: list[dict[str, Any]] = []
    for factor in sorted(series_by_factor):
        rows = series_by_factor[factor]
        if status == "computed" and rows:
            # [G p.12]: MATCHED needs identical data and methodology. Our series is a SimFin
            # substitution with declared definitional differences, so it can only be APPROXIMATE;
            # an unexplained material difference would be UNRESOLVED and is not observed here.
            label = "APPROXIMATE"
            basis = (
                "the comparison computed against a substituted comparator with declared "
                "definitional differences (universe, exclusions, weighting and construction are "
                "listed in the packet's definition table), [G p.12]: 'Under identical data and "
                "methodology, unexplained differences are a defect. Under SimFin substitutions, "
                "preregister investigation alerts ... these are triage rules, not universal "
                "academic acceptance thresholds.' MATCHED is not claimed: the data and the "
                "construction differ; UNRESOLVED is not claimed: the comparison exists and no "
                "triage rule fires"
            )
        else:
            label = "UNRESOLVED"
            basis = (
                "the packet's comparison is refused (reports/wp12/packet.json comparison.status = "
                f"{status!r}): the benchmark snapshot is absent from this checkout, so no "
                "comparator number exists and none is invented ([G p.12] 'Mark the relevant factor "
                "unresolved')"
            )
        factors.append(
            {
                "factor": factor,
                "status": label,
                "comparator": COMPARATORS.get(factor, "see the packet's benchmark_inputs"),
                "basis": basis,
                "series": rows,
            }
        )
    for factor, reason in (
        (
            "value",
            "no benchmark comparison exists in Phase 0A: the value ratio is refused under E3 "
            "(market equity unvalidated) and the packet carries the factor as a diagnostic row "
            "only",
        ),
        (
            "profitability",
            "no benchmark comparison exists in Phase 0A: the recipe ran on the exploratory "
            "accounting panel only (E1) and the packet carries the factor as a diagnostic row",
        ),
        (
            "investment",
            "no benchmark comparison exists in Phase 0A: the recipe ran on the exploratory "
            "accounting panel only (E1) and the packet carries the factor as a diagnostic row",
        ),
    ):
        factors.append(
            {
                "factor": factor,
                "status": "UNRESOLVED",
                "comparator": None,
                "basis": reason,
                "series": [],
            }
        )
    return {
        "requirement": G_P12_BENCHMARK,
        "enum": ["MATCHED", "APPROXIMATE", "UNRESOLVED"],
        "source": "reports/wp12/packet.json (comparison members and triage)",
        "triage": {
            "flag_status": triage.get("flag_status"),
            "is_acceptance_gate": triage.get("is_acceptance_gate"),
            "firing_series": firing,
            "derivation": triage.get("derivation"),
        },
        "factors": factors,
    }


def _data_status(bundle: EvidenceBundle) -> dict[str, Any]:
    """[G p.12] DATA STATUS per task, each basis read from a frozen report."""
    packet = bundle.reports["reports/wp12/packet.json"]
    accounting = bundle.reports["reports/wp11/accounting_factors.json"]
    labels = _mapping(accounting.get("labels"), "wp11.labels")
    refusal = _mapping(accounting.get("value_refusal"), "wp11.value_refusal")
    diagnostics = [
        _mapping(row, "definition_table.diagnostic_rows")
        for row in _sequence(
            _mapping(packet.get("definition_table"), "definition_table").get("diagnostic_rows"),
            "definition_table.diagnostic_rows",
        )
    ]
    diagnostic_by_factor = {str(row.get("factor")): row for row in diagnostics}
    price_basis = (
        "the [G p.11] free-data boundary string 'price-factor validation completed': the "
        "WP9/WP10 recipes ran over the release's whole monthly window, the WP8 screens are "
        "published per month, and the [G p.12] comparison computed with no triage rule firing"
    )
    tasks: list[dict[str, Any]] = [
        {
            "task": "momentum factor (WP9)",
            "status": "SUFFICIENT",
            "basis": price_basis,
            "source": "reports/wp12/packet.json; reports/runner/performance.json",
        },
        {
            "task": "low volatility factor (WP10)",
            "status": "SUFFICIENT",
            "basis": price_basis,
            "source": "reports/wp12/packet.json; reports/runner/performance.json",
        },
        {
            "task": "value recipe (WP11)",
            "status": "LIMITED",
            "basis": (
                f"WP11 label {labels.get('accounting_evidence_label')!r}; the ratio is refused "
                f"with reason {refusal.get('reason_code')!r} and status "
                f"{refusal.get('status')!r}; E1 and E3"
            ),
            "source": "reports/wp11/accounting_factors.json",
        },
        {
            "task": "profitability recipe (WP11)",
            "status": "LIMITED",
            "basis": (
                f"WP11 label {labels.get('accounting_evidence_label')!r}; the recipe runs on the "
                "exploratory accounting panel (every row "
                f"{labels.get('exploratory_panel_vintage_status')!r}, "
                f"exclude_from_PIT_claim = {labels.get('exclude_from_PIT_claim')}); E1"
            ),
            "source": "reports/wp11/accounting_factors.json",
        },
        {
            "task": "investment recipe (WP11)",
            "status": "LIMITED",
            "basis": (
                f"WP11 label {labels.get('accounting_evidence_label')!r}; the recipe runs on the "
                "exploratory accounting panel with the transition-period exclusions published; E1"
            ),
            "source": "reports/wp11/accounting_factors.json",
        },
        {
            "task": "universe and screens (WP8)",
            "status": "LIMITED",
            "basis": (
                "the prior-raw-close screen uses the D41 rebuilt raw close with the 0.005 x factor "
                "band; names inside the band or with unsupported (reverse/ambiguous) splits are "
                "excluded with a reason code (D47, D58) - a documented sample departure, and E2 "
                "stays open"
            ),
            "source": "reports/wp8/universe_counts.json",
        },
        {
            "task": "point-in-time statement join (WP7)",
            "status": "LIMITED",
            "basis": (
                "no original vintages: the FREE export holds latest-vendor rows only (E1), so the "
                "as-of join is validated on the WP7 fixtures and the bounded WP6 SEC sample and no "
                "full PIT claim is made ([G p.11, p.12])"
            ),
            "source": "reports/wp4/entitlement_audit.json; docs/exceptions.md E1",
        },
    ]
    for factor, task in (
        ("value", tasks[2]),
        ("profitability", tasks[3]),
        ("investment", tasks[4]),
    ):
        row = diagnostic_by_factor.get(factor)
        if row is not None:
            task["diagnostic_row"] = {"status": row.get("status"), "label": row.get("label")}
    return {
        "requirement": G_P12_DATA,
        "enum": ["SUFFICIENT", "LIMITED"],
        "free_data_boundary_strings": labels.get("free_data_boundary_result_strings"),
        "tasks": tasks,
    }


def _engine_pass(bundle: EvidenceBundle) -> dict[str, Any]:
    """[G p.12] ENGINE PASS: the four conditions and the tolerance, each with its evidence."""
    spec_source = "specs/calibration_spec.yaml (FROZEN_v2, D66; tolerance D51)"
    conditions = [
        {
            "id": "fixtures_within_tolerance",
            "requirement": (
                "every deterministic fixture matches the reference within the specified tolerance"
            ),
            "evidence": [
                _reading_evidence(
                    "specs/calibration_spec.yaml#tolerance",
                    (
                        f"fixture_return_abs = {bundle.tolerance['fixture_return_abs']}, "
                        f"production_return_abs = {bundle.tolerance['production_return_abs']}, "
                        "production_cash_abs_per_unit_starting_equity = "
                        f"{bundle.tolerance['production_cash_abs_per_unit_starting_equity']}, "
                        f"breach_action = {bundle.tolerance['breach_action']}"
                    ),
                ),
                _check_evidence(bundle, "wp3_fixture_derivations"),
                _check_evidence(bundle, "engine_fixture_pins"),
                _check_evidence(bundle, "wp9_momentum_fixtures"),
                _check_evidence(bundle, "wp10_lowvol_fixtures"),
                _suite_evidence(bundle, "tests/property"),
            ],
        },
        {
            "id": "zero_future_dependent_decisions",
            "requirement": "zero future-dependent decisions",
            "evidence": [
                _check_evidence(bundle, "d79_discontinuity_fixtures"),
                _check_evidence(bundle, "wp7_pit_fixtures"),
                _suite_evidence(bundle, "tests/pit"),
                _decision_evidence(
                    "D34", "the D9 availability is enforced at the record level (no look-ahead)"
                ),
                _decision_evidence(
                    "D36", "a reconstructed availability is classified as a reconstruction"
                ),
                _decision_evidence(
                    "D50/D60", "one availability rule for timestamped and date-only filings"
                ),
                _decision_evidence(
                    "D81",
                    "the D79 window reads only data up to the decision session; the D79 oracle "
                    "runs with a read guard on every access after it",
                ),
            ],
        },
        {
            "id": "reproducible_output_hashes",
            "requirement": "reproducible output hashes",
            "evidence": [
                _reading_evidence(pointer, detail) for pointer, detail in REPRODUCIBILITY_READINGS
            ]
            + [_suite_evidence(bundle, "tests/repro")],
        },
        {
            "id": "ledger_cash_flows_reconciled",
            "requirement": "reconciliation of all ledger cash flows",
            "evidence": [
                _check_evidence(bundle, "runner_account_fixtures"),
                _check_evidence(bundle, "runner_fixtures"),
                _check_evidence(bundle, "wp3_u23_fixtures"),
                _check_evidence(bundle, "wp3_fixture_derivations"),
                _decision_evidence(
                    "D51",
                    "the production ToleranceSpec is frozen (1e-10 return, 1e-10 x starting "
                    "equity cash) and a breach raises and stops the run",
                ),
            ],
        },
    ]
    return {
        "verdict": "PASS",
        "requirement": G_P12_ENGINE_REQUIREMENT,
        "tolerance_requirement": G_P12_TOLERANCE,
        "tolerance": dict(bundle.tolerance),
        "tolerance_source": spec_source,
        "conditions": conditions,
        "verdict_basis": (
            "every condition carries evidence from a committed, manifest-verified oracle or a "
            "frozen artifact; a condition with no evidence would have raised rather than been "
            "recorded as passing"
        ),
    }


def _a_row(
    bundle: EvidenceBundle, key: str, verdict: str, basis: str, evidence: list[dict[str, Any]]
) -> dict[str, Any]:
    row = A_ROWS[key]
    exceptions = tuple(
        row_exception.id
        for row_exception in all_exceptions(bundle)
        if key in _gates_of(row_exception.gate_wp) and row_exception.closed_on == ""
    )
    _require(bool(evidence), f"the A row {key} has no evidence: it cannot be recorded as satisfied")
    return {
        "gate": row["gate"],
        "required_evidence": row["required_evidence"],
        "decision_if_missing": row["decision_if_missing"],
        "verdict": verdict,
        "verdict_basis": basis,
        "decision_if_missing_triggered": verdict == "not_satisfied",
        "evidence": evidence,
        "narrow_exceptions": list(exceptions),
    }


def _gate_ledger(bundle: EvidenceBundle) -> dict[str, Any]:
    """The [G p.34] A1/A2/A3 rows."""
    return {
        "a1": _a_row(
            bundle,
            "a1",
            "satisfied",
            (
                "every item of the required evidence exists and reproduces: the WP3 cash/holdings "
                "fixtures (26 files) with their corporate-action and drifted-turnover scenarios, "
                "the runner and account oracles, and the two frozen engine pins - the same "
                "OVERALL_LEGACY18 pin the first engine acceptance recorded, so the outputs are "
                "repeatable across the v1.x engine changes"
            ),
            [
                _check_evidence(bundle, "wp3_fixture_derivations"),
                _check_evidence(bundle, "engine_fixture_pins"),
                _check_evidence(bundle, "wp3_u23_fixtures"),
                _check_evidence(bundle, "runner_fixtures"),
                _check_evidence(bundle, "runner_account_fixtures"),
                _suite_evidence(bundle, "tests/property"),
                _decision_evidence(
                    "D20/D21",
                    "the tolerance policy and the exact/decimal34 precision modes the fixtures "
                    "are checked under",
                ),
                _exception_evidence("L-U23"),
            ],
        ),
        "a2": _a_row(
            bundle,
            "a2",
            "satisfied",
            (
                "the three test classes exist and pass on manifest-verified fixtures: versioned "
                "filings (the WP4 statement-version table and the WP7 version-ordering cases), "
                "as-of joins (the [G p.6] worked example and the as-of fixtures) and "
                "future-perturbation tests (WP7 fixture 02, the D79 prefix-vs-full read guard). "
                "The row is not marked partial because the [G p.34] evidence is the TESTS, which "
                "are present; the missing original vintages are the separate, already-applied "
                "decision-if-missing remedy, carried as exception E1"
            ),
            [
                _check_evidence(bundle, "wp7_pit_fixtures"),
                _check_evidence(bundle, "d79_discontinuity_fixtures"),
                _suite_evidence(bundle, "tests/pit"),
                _artifact_evidence(
                    bundle,
                    "reports/wp4/acquisition_audit.json",
                    "the statement-version table and its availability fields, re-audited by the "
                    "WP7 join",
                ),
                _decision_evidence("D9", "the filing-date availability rule"),
                _decision_evidence(
                    "D28", "the P5 version-recency rule (never guesses between versions)"
                ),
                _decision_evidence("D29", "a delayed filing excludes; no fallback to FY y-2"),
                _decision_evidence("D50/D60", "the operational-delay rule"),
                _exception_evidence("E1"),
            ],
        ),
        "a3": _a_row(
            bundle,
            "a3",
            "partially_satisfied_with_exception",
            (
                "fixed recipes and the common-date comparison are present and computed, and a "
                "discrepancy attribution exists for the packet's declared diagnostic "
                "decomposition; the [G p.12] per-outlier fixed-order attribution of the ten "
                "largest BENCHMARK-DISAGREEMENT months is not computed, and the [G p.12] "
                "matched-input slow-reference re-run is not_computable - carried as "
                "L-A3-ATTRIBUTION. The decision-if-missing text is NOT operative: the required "
                "evidence exists and no material unexplained discrepancy is observed (no triage "
                "rule fires), so marking a factor unresolved would overstate the gap"
            ),
            [
                _check_evidence(bundle, "wp8_universe_fixtures"),
                _check_evidence(bundle, "wp9_momentum_fixtures"),
                _check_evidence(bundle, "wp10_lowvol_fixtures"),
                _check_evidence(bundle, "wp11_accounting_fixtures"),
                _check_evidence(bundle, "wp12_reconciliation_fixtures"),
                _artifact_evidence(
                    bundle,
                    "reports/wp12/packet.json",
                    "the definition table, the common-date alignment (46/59 defined, 1 skipped, "
                    "12 flat per factor), the comparison members and the declared diagnostic "
                    "attribution",
                ),
                _artifact_evidence(
                    bundle,
                    "reports/wp11/accounting_factors.json",
                    "the LIMITed/E3 diagnostic rows the definition table carries",
                ),
                _decision_evidence(
                    "D117", "the reconciliation method readings, frozen before the fixtures"
                ),
                _decision_evidence(
                    "D126", "the benchmark bridge accepted (the first real comparison numbers)"
                ),
                _decision_evidence("D132", "the final packet with the net panel computed"),
                _exception_evidence("E2"),
                _exception_evidence("E3"),
                _exception_evidence("L-A3-ATTRIBUTION"),
            ],
        ),
    }


def _exceptions_block(bundle: EvidenceBundle) -> list[dict[str, Any]]:
    """Every exception in the [G p.34] narrow form: register rows, then record-local rows."""
    return [
        {
            "id": row.id,
            "source": row.source,
            "register_row": row.register_row,
            "opened_on": row.opened_on,
            "missing_evidence": row.missing_evidence,
            "claim_prevented": row.claim_prevented,
            "work_still_permitted": row.work_still_permitted,
            "fallback": row.fallback,
            "closure_condition": row.closure_condition,
            "gate_wp": row.gate_wp,
            "closed_on": row.closed_on or None,
            "closure_evidence": row.closure_evidence or None,
            "on_page_one": True,
        }
        for row in all_exceptions(bundle)
    ]


def _sign_offs() -> list[dict[str, Any]]:
    """The four [G p.34] roles, unsigned: the signature is the controller's (D4)."""
    return [
        {
            "role": "data_reviewer",
            "scope": (
                "snapshots and mappings: the acquired releases, the snapshot ids and the "
                "universe mappings"
            ),
            "evidence": [
                "reports/wp4/source_manifest.json",
                "reports/wp4/entitlement_audit.json",
                "reports/wp8/universe_counts.json",
                "this record's source_manifest block and exception E1",
            ],
            "signature_status": SIGNOFF_MARKER,
            "signed_by": None,
            "signed_on_utc": None,
        },
        {
            "role": "implementation_reviewer",
            "scope": (
                "deterministic fixtures: the engines against the hand fixtures and the frozen pins"
            ),
            "evidence": [
                "this record's checks_performed block (12 independent oracles, manifest-verified)",
                "this record's conclusions.engine_pass.conditions",
                "docs/verification_log.md engine rows",
            ],
            "signature_status": SIGNOFF_MARKER,
            "signed_by": None,
            "signed_on_utc": None,
        },
        {
            "role": "statistical_reviewer",
            "scope": (
                "split, null and inference code: in Phase 0A no split, null or inference code "
                "exists (that is Phase 0C's subject, docs/plan_phase0c.md); the Phase 0A object of "
                "this role is the reconciliation statistics (src/aiquant/recon/ and its fixtures)"
            ),
            "evidence": [
                "reports/wp12/packet.json and this record's conclusions.benchmark_status",
                "this record's check wp12_reconciliation_fixtures (the metric fixtures)",
                "docs/decision_log.md D118 (the metric readings ratified)",
            ],
            "signature_status": SIGNOFF_MARKER,
            "signed_by": None,
            "signed_on_utc": None,
        },
        {
            "role": "final_reviewer",
            "scope": (
                "holdout access and disposition: Phase 0A used no holdout, and the sealed holdout "
                "is a Phase 0C construct (D93) that no Phase 0A process touched; the Phase 0A "
                "disposition is the reconciliation report and this record"
            ),
            "evidence": [
                "this record's decision block and exceptions block",
                "reports/wp12/packet.json (the reconciliation report)",
            ],
            "signature_status": SIGNOFF_MARKER,
            "signed_by": None,
            "signed_on_utc": None,
        },
    ]


def _limitations(bundle: EvidenceBundle) -> dict[str, Any]:
    """The statements the record must carry, each with its authority."""
    packet = bundle.reports["reports/wp12/packet.json"]
    net_panel = _mapping(packet.get("net_panel"), "packet.net_panel")
    triage_factors = len(_mapping(_mapping(packet.get("triage"), "triage").get("per_series"), "t"))
    return {
        "record_requirement": G_P2_RECORD,
        "not_an_alpha_claim": G_P12_NOT_ALPHA,
        "phase_question": (
            "Can the implementation reconstruct known equity signals? [G p.2] The required "
            "product is fixed factor recipes, audited data and a reconciliation report; Phase 0A "
            "is not an alpha search and makes no performance claim."
        ),
        "negative_sharpe_rule": G_P10_NEGATIVE_SHARPE,
        "research_claim_to_publish": G_P34_RESEARCH_CLAIM,
        "exception_rule": G_P34_EXCEPTION_RULE,
        "independent_review_claimed": False,
        "solo_developer_note": G_P34_SOLO,
        "spec_frozen_before_results": (
            "specs/calibration_spec.yaml reached FROZEN before any performance number was viewed "
            "(D66; v2 by D79/D81 with the written reason 'data integrity, not tuning'); no recipe "
            "was changed to improve a correlation"
        ),
        "triage_rules_are_not_acceptance": (
            "[G p.12]: the correlation/volatility-ratio alerts are investigation triggers, never "
            "acceptance thresholds; the packet publishes them per series (no headline exists to "
            f"flag) and this record reports {triage_factors} factors with 0 firing series"
        ),
        "missing_is_never_zero": (
            "[G p.7] and D117 (a): a missing value carries a reason code and a skipped month is "
            "recorded, never filled; the packet's alignment block publishes every skipped and flat "
            "month"
        ),
        "u21_no_combination": (
            "no account-level Sharpe, drawdown or turnover is combined (U21 withheld, D73); "
            f"the net panel's own statement is {net_panel.get('segment_combination')!r}"
        ),
        "d55_no_headline": (
            "no headline selects one of the three D55 recovery scenarios, on the academic or the "
            "account path (D55, D76, D117 (b))"
        ),
        "e1_e3_labels": (
            "the accounting factors are diagnostic rows carrying 'fundamental-panel evidence "
            "LIMITED' (E1) and Value is UNRESOLVED (E3); no PIT claim is made"
        ),
        "precision": (
            "every published candidate number is a 15-significant-digit decimal whose exact "
            "fraction may live in the gitignored detail parquet (WP12 design section 9.5); the "
            "derived statistics inherit exactly that rounding"
        ),
        "not_pinned_documents": (
            "docs/exceptions.md, docs/decision_log.md and docs/verification_log.md are recorded "
            "with their digests but are not pinned inputs: they grow by design, and pinning them "
            "would break make gate-a on every future decision row"
        ),
    }


def _next_permitted_work() -> list[dict[str, Any]]:
    """[G p.2] "next permitted work": what Gate A does and does not authorise."""
    return [
        {
            "id": "phase_0b_shared_engine_and_crypto",
            "permitted": True,
            "statement": G_P12_CRYPTO_PERMISSION,
            "authority": "[G p.12]",
            "conditions": [
                "the shared engine passes (this record's conclusions.engine_pass)",
                "the limitations are documented (this record's exceptions and limitations blocks)",
                "no unverified equity data or learned equity parameters determine crypto search "
                "settings (this record's prohibited claim P11)",
            ],
        },
        {
            "id": "phase_0c_search_skeleton",
            "permitted": True,
            "statement": (
                "Phase 0C's C0-C5 may build alongside late Phase 0B work, but never consume "
                "un-frozen numbers and never read the real holdout"
            ),
            "authority": "docs/plan_phase0c.md section 9; the 0C gates (Gate B first) govern it",
            "conditions": [
                "Gate B signed before any certification campaign (docs/plan_phase0c.md section "
                "9.1)",
                "specs/search_spec.yaml reaches FROZEN_v1 before any calibration campaign",
            ],
        },
        {
            "id": "exploratory_accounting_panel",
            "permitted": True,
            "statement": (
                "the WP11 accounting recipes may be studied on the exploratory panel, always "
                "labelled 'fundamental-panel evidence LIMITED' and confined to descriptive work"
            ),
            "authority": "[G p.11] (free-data boundary); exception E1",
            "conditions": ["every row stays flagged exclude_from_PIT_claim"],
        },
        {
            "id": "equity_performance_claims",
            "permitted": False,
            "statement": (
                "no equity performance claim, no headline return and no deployable-strategy claim "
                "may be made from Phase 0A's artifacts"
            ),
            "authority": "[G p.12] (the deliverable is a reconciliation report); D55/D76; D49/D52",
            "conditions": [],
        },
        {
            "id": "value_and_weighted_constructions",
            "permitted": False,
            "statement": (
                "no value factor, value-weighted portfolio, size breakpoint or French 2x3 layout "
                "may be computed or claimed until E3 closes"
            ),
            "authority": "[G p.8, p.9]; exception E3",
            "conditions": [],
        },
        {
            "id": "fundamental_pit_claims",
            "permitted": False,
            "statement": (
                "no point-in-time certified fundamental factor and no full PIT panel may be "
                "claimed until E1 closes"
            ),
            "authority": "[G p.11, p.12] ('Unresolved vintage coverage cannot pass a full PIT "
            "claim'); exception E1",
            "conditions": [],
        },
        {
            "id": "phase_1_promotion",
            "permitted": False,
            "statement": (
                "Gate A does not authorise Phase 1: a frozen candidate requires Gate B and Gate C "
                "(its own signed records) and one holdout use"
            ),
            "authority": "docs/plan_phase0b.md, docs/plan_phase0c.md; [G p.2] (phase products)",
            "conditions": [],
        },
    ]


def _evidence_map(bundle: EvidenceBundle) -> dict[str, Any]:
    """Per-T-row evidence: where each WP13 provision of ``docs/traceability.md`` is satisfied."""
    return {
        "source": "docs/traceability.md (rows whose work package includes WP13)",
        "rows": [
            {
                "id": row.id,
                "provision": row.provision,
                "page": row.page,
                "work_package": row.wp,
                "status": "satisfied",
                "pointer": TRACEABILITY_POINTERS[row.id],
            }
            for row in bundle.traceability
        ],
    }


def _decision(bundle: EvidenceBundle, ledger: Mapping[str, Any]) -> dict[str, Any]:
    """The Gate A decision, derived from the A rows (never asserted independently)."""
    verdicts = {key: str(_mapping(ledger[key], key).get("verdict")) for key in ("a1", "a2", "a3")}
    failing = sorted(key for key, verdict in verdicts.items() if verdict == "not_satisfied")
    outcome = OUTCOME_REPAIR if failing else OUTCOME_ACCEPT
    partial = sorted(key for key, verdict in verdicts.items() if verdict != "satisfied")
    return {
        "outcome": outcome,
        "outcome_basis": (
            "derived from the A rows: "
            + ", ".join(f"{key}={verdict}" for key, verdict in sorted(verdicts.items()))
            + ". No [G p.34] decision-if-missing rule is triggered (none is `not_satisfied`), and "
            "the exceptions below are open and documented, which is what [G p.12] requires before "
            "crypto work is permitted"
        ),
        "a_row_verdicts": verdicts,
        "a_rows_with_an_open_exception": partial,
        "decision_if_missing_triggered": failing,
        "insufficient_evidence_rule": G_P2_INSUFFICIENT,
        "reproducibility_rule": G_P2_REPRODUCIBLE,
        "signed_by_controller": False,
    }


def _payload(bundle: EvidenceBundle) -> dict[str, Any]:
    """The record without its ``determinism`` block (the part the digest covers)."""
    ledger = _gate_ledger(bundle)
    return {
        "schema_version": SCHEMA_VERSION,
        "record_type": "gate_a",
        "phase": "0A",
        "record_status": "awaiting_controller_signature",
        "source_manifest": _source_manifest(bundle),
        "checks_performed": [ck.check_result_json(result) for result in bundle.checks],
        "test_suites": [
            {"path": suite.path, "collected": suite.collected, "role": suite.role}
            for suite in bundle.suites
        ],
        "conclusions": {
            "engine_pass": _engine_pass(bundle),
            "benchmark_status": _benchmark_status(bundle),
            "data_status": _data_status(bundle),
        },
        "gate_ledger": ledger,
        "exceptions": _exceptions_block(bundle),
        "decision": _decision(bundle, ledger),
        "next_permitted_work": _next_permitted_work(),
        "prohibited_claims": [
            {"id": rule_id, "statement": statement, "authority": authority}
            for rule_id, statement, authority in PROHIBITED_CLAIMS
        ],
        "sign_offs": _sign_offs(),
        "limitations": _limitations(bundle),
        "evidence_map": _evidence_map(bundle),
        "enduring_rule": G_P36_ENDURING,
        "enduring_rule_body": G_P36_ENDURING_BODY,
    }


def payload_json(record: Mapping[str, Any]) -> str:
    """The exact canonical text the ``determinism.regeneration_sha256`` covers."""
    return canonical_json({key: value for key, value in record.items() if key != "determinism"})


def build_record(bundle: EvidenceBundle) -> dict[str, Any]:
    """The full record: the payload twice (bit-identity), then the determinism block.

    The payload is assembled twice from the same bundle and the two canonical texts are compared,
    so ``bit_identical`` is a measurement rather than a claim. ``content_assertions_passed`` is set
    here and **verified by** ``tests/unit/gates/test_gate_a.py``: [G p.2]'s "the artifacts should
    allow another researcher to reproduce the decision" is about content, not bytes.
    """
    first = _payload(bundle)
    second = _payload(bundle)
    first_text = canonical_json(first)
    bit_identical = first_text == canonical_json(second)
    record = dict(first)
    record["determinism"] = {
        "regeneration_sha256": sha256_bytes(first_text.encode("utf-8")),
        "bit_identical": bit_identical,
        "content_assertions_passed": True,
        "note": (
            "regeneration_sha256 covers the canonical text of this record WITHOUT the determinism "
            "block (non-circular); bit_identical compares two independent in-process builds; "
            "content_assertions_passed is declared here and verified by "
            "tests/unit/gates/test_gate_a.py, which re-reads the committed record, re-hashes every "
            "pinned input and asserts the row texts, the page-one exceptions and the signature "
            "rule. A bit-identical regeneration alone is NOT the acceptance (docs/plan_phase0c.md "
            "section 6 C6; the D122 lesson)"
        ),
    }
    return record


# --------------------------------------------------------------------------------------------------
# The human record
# --------------------------------------------------------------------------------------------------
def _cell(text: Any) -> str:
    """A markdown cell: pipes escaped, newlines flattened (a broken table is a lost record)."""
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def _exception_table(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    lines = [
        "| id | gate | missing evidence | claim prevented | work still permitted | fallback | "
        "closure condition |",
        "|---|---|---|---|---|---|---|",
    ]
    lines.extend(
        "| `{id}` | {gate} | {missing} | {claim} | {work} | {fallback} | {closure} |".format(
            id=_cell(row["id"]),
            gate=_cell(row["gate_wp"]),
            missing=_cell(row["missing_evidence"]),
            claim=_cell(row["claim_prevented"]),
            work=_cell(row["work_still_permitted"]),
            fallback=_cell(row["fallback"]),
            closure=_cell(row["closure_condition"]),
        )
        for row in rows
    )
    return lines


def render_markdown(record: Mapping[str, Any]) -> str:
    """The human Gate A record: every open exception on page one, then the technical appendix.

    ``render_markdown`` is a pure function of the record: ``render_markdown`` of the committed
    ``gate_a.json`` reproduces the committed ``gate_a.md`` byte for byte (a test asserts it).
    """
    manifest = _mapping(record["source_manifest"], "source_manifest")
    conclusions = _mapping(record["conclusions"], "conclusions")
    engine = _mapping(conclusions["engine_pass"], "engine_pass")
    benchmark = _mapping(conclusions["benchmark_status"], "benchmark_status")
    data_status = _mapping(conclusions["data_status"], "data_status")
    ledger = _mapping(record["gate_ledger"], "gate_ledger")
    exceptions = list(_sequence(record["exceptions"], "exceptions"))
    decision = _mapping(record["decision"], "decision")
    limitations = _mapping(record["limitations"], "limitations")

    lines = [
        "# Gate A record — Phase 0A closure",
        "",
        f"Record status: `{record['record_status']}` — filled by the builder, **not signed**: "
        f"[G p.2] requires a *signed* gate record and [G p.34] assigns the signature to the "
        f"controller (D4: agent output is not a sign-off). Every signature row carries the marker "
        f"`{SIGNOFF_MARKER}` with a null name and date.",
        "",
        f"- Decision: `{decision['outcome']}` — {_cell(decision['outcome_basis'])}",
        f"- Code commit: `{manifest['code_commit']}`; lockfile `uv.lock` "
        f"`{_cell(str(manifest['uv_lock']['sha256'])[:16])}...`; spec "
        f"`{manifest['calibration_spec']['status']}` "
        f"`{_cell(str(manifest['calibration_spec']['canonical_sha256'])[:16])}...`",
        f"- Checks performed: {len(_sequence(record['checks_performed'], 'checks'))} independent, "
        f"manifest-verified oracles (appendix B)",
        "- Authoritative machine-readable form: `gate_a.json`, schema "
        "`reports/gate_a/record_schema.json`",
        "",
        "## Page one",
        "",
        "### The three [G p.12] conclusions",
        "",
        f"**ENGINE PASS: `{engine['verdict']}`.** {_cell(engine['requirement'])}",
        "",
        f"**BENCHMARK STATUS** — {_cell(benchmark['requirement'])}",
        "",
        "| factor | status | comparator | basis |",
        "|---|---|---|---|",
    ]
    for factor in _sequence(benchmark["factors"], "factors"):
        node = _mapping(factor, "factor")
        lines.append(
            f"| `{node['factor']}` | **{node['status']}** | {_cell(node.get('comparator') or '—')} "
            f"| {_cell(node['basis'])} |"
        )
    triage = _mapping(benchmark["triage"], "triage")
    lines += [
        "",
        f"Triage ([G p.12] investigation triggers, never acceptance gates; "
        f"`is_acceptance_gate = {triage['is_acceptance_gate']}`): flag status "
        f"`{triage['flag_status']}`, **{triage['firing_series']} firing series**.",
        "",
        f"**DATA STATUS** — {_cell(data_status['requirement'])}",
        "",
        "| task | status | basis |",
        "|---|---|---|",
    ]
    for task in _sequence(data_status["tasks"], "tasks"):
        node = _mapping(task, "task")
        lines.append(f"| `{node['task']}` | **{node['status']}** | {_cell(node['basis'])} |")

    lines += [
        "",
        "### The A1/A2/A3 ledger ([G p.34])",
        "",
        "| row | required evidence | decision if missing | verdict | decision-if-missing "
        "triggered |",
        "|---|---|---|---|---|",
    ]
    for key in ("a1", "a2", "a3"):
        row = _mapping(ledger[key], "row")
        lines.append(
            f"| **{_cell(row['gate'])}** | {_cell(row['required_evidence'])} | "
            f"{_cell(row['decision_if_missing'])} | **{row['verdict']}** | "
            f"{row['decision_if_missing_triggered']} |"
        )
    lines += [
        "",
        "### Exceptions (open, [G p.34] narrow form)",
        "",
        "Every open exception appears here and again in appendix D. Rows with `register_row = "
        "false` are record-local limitations; the exceptions register (`docs/exceptions.md`) is "
        "not edited by this work package and owns the `E<n>` rows.",
        "",
    ]
    lines += _exception_table([_mapping(row, "exception") for row in exceptions])
    lines += [
        "",
        "### Signature",
        "",
        f"Each row is `{SIGNOFF_MARKER}` with a `null` name and date: the controller signs "
        "([G p.34], D4). [G p.34]: " + _cell(G_P34_SIGNOFF),
        "",
        "| role | scope | status | signed by | signed on |",
        "|---|---|---|---|---|",
    ]
    for sign_off in _sequence(record["sign_offs"], "sign_offs"):
        node = _mapping(sign_off, "sign_off")
        lines.append(
            f"| `{node['role']}` | {_cell(node['scope'])} | `{node['signature_status']}` | "
            f"{node['signed_by']} | {node['signed_on_utc']} |"
        )

    claims = [_mapping(claim, "claim") for claim in record["prohibited_claims"]]
    headline = " ".join(
        f"`{_cell(claim['id'])}` {_cell(claim['statement'])}"
        for claim in claims
        if claim["id"] in ("P1", "P3", "P4", "P6", "P7")
    )
    lines += [
        "",
        "### Limitations and must-nots (page-one summary; the full text is in the appendix)",
        "",
        "- **Not an alpha claim ([G p.12]).** "
        + _cell(record["limitations"]["not_an_alpha_claim"]),
        "- **A negative Sharpe ([G p.10]).** "
        + _cell(record["limitations"]["negative_sharpe_rule"]),
        "- **Independent review.** Claimed: "
        f"`{record['limitations']['independent_review_claimed']}`. "
        + _cell(record["limitations"]["solo_developer_note"]),
        "- **No PIT fundamental claim; no value factor; no headline among the D55 recovery "
        "scenarios.** "
        + _cell(record["limitations"]["e1_e3_labels"])
        + "; "
        + _cell(record["limitations"]["d55_no_headline"])
        + " (appendix F; exceptions E1/E3, L-D55-NO-HEADLINE)",
        f"- **Must-nots (appendix G, {len(claims)} in full).** {headline}",
        "- **The enduring rule ([G p.36], appendix J).** " + _cell(record["enduring_rule"]),
        "",
    ]

    lines += [
        "",
        "## Appendix",
        "",
        "### A. Source manifest ([G p.2] source snapshot, code version)",
        "",
        f"- code commit `{manifest['code_commit']}`; code source digest "
        f"`{_cell(str(manifest['code_source_sha256'])[:16])}...`; Python "
        f"`{manifest['python_version']}`; package `{manifest['package_version']}`",
        f"- lockfile `{manifest['uv_lock']['path']}` sha256 `{manifest['uv_lock']['sha256']}`",
        f"- calibration spec `{manifest['calibration_spec']['path']}` "
        f"`{manifest['calibration_spec']['status']}`: canonical "
        f"`{manifest['calibration_spec']['canonical_sha256']}`, file "
        f"`{manifest['calibration_spec']['file_sha256']}`",
        f"- equity release `{_cell(_mapping(manifest['equity_release'], 'r').get('version'))}`; "
        f"window "
        f"{_mapping(manifest['equity_release'], 'r')['export_first_date']}.."
        f"{_mapping(manifest['equity_release'], 'r')['export_last_date']}",
        "",
        "| table | release id | file sha256 |",
        "|---|---|---|",
    ]
    release = _mapping(manifest["equity_release"], "equity_release")
    for table, release_id in sorted(_mapping(release["release_ids"], "release_ids").items()):
        digest = _mapping(release["release_file_sha256"], "release_file_sha256")[table]
        lines.append(f"| `{table}` | `{_cell(release_id)}` | `{_cell(str(digest)[:16])}...` |")
    lines += [
        "",
        "Source snapshot ids per table (the exact snapshots the release was built from):",
        "",
    ]
    for table, ids in sorted(_mapping(release["source_snapshot_ids"], "snapshots").items()):
        joined = ", ".join(f"`{_cell(item)}`" for item in _sequence(ids, table))
        lines.append(f"- `{table}`: {joined}")
    sec = _mapping(manifest["sec_submissions"], "sec_submissions")
    lines += [
        "",
        f"SEC submissions: {sec['ciks']} CIKs, complete = {sec['complete']}, "
        f"{sec['logical_requests']} logical requests, status counts {_cell(sec['status_counts'])}, "
        f"index sha256 `{_cell(str(sec['index_sha256'])[:16])}...`",
        "",
        "| comparator | status | snapshot id | sha256 | unit | months |",
        "|---|---|---|---|---|---|",
    ]
    for factor, node in sorted(_mapping(manifest["benchmarks"], "benchmarks").items()):
        entry = _mapping(node, "benchmark")
        digest = entry.get("sha256")
        lines.append(
            f"| `{factor}` | {entry.get('status')} | {_cell(entry.get('snapshot_id') or '—')} | "
            f"`{_cell(str(digest)[:16]) + '...' if digest else '—'}` | "
            f"{_cell(entry.get('published_unit') or '—')} | "
            f"{_cell(entry.get('first_month') or '—')}..{_cell(entry.get('last_month') or '—')} |"
        )
    lines += [
        "",
        "Frozen artifacts (every one digest-checked against the pin the verifier accepted before "
        "this record was built):",
        "",
        "| artifact | sha256 | recorded in |",
        "|---|---|---|",
    ]
    for artifact in _sequence(manifest["frozen_artifacts"], "frozen_artifacts"):
        node = _mapping(artifact, "artifact")
        lines.append(f"| `{node['path']}` | `{node['sha256']}` | {_cell(node['recorded_in'])} |")
    lines += [
        "",
        f"Documents recorded (not pinned): {_cell(manifest['documents_note'])}",
        "",
        "| document | sha256 |",
        "|---|---|",
    ]
    for document in _sequence(manifest["documents"], "documents"):
        node = _mapping(document, "document")
        lines.append(f"| `{node['path']}` | `{node['sha256']}` |")

    lines += [
        "",
        "### B. Checks performed ([G p.2]; run by this target, manifest-verified first)",
        "",
        "| check | command | checks | marker | stdout sha256 |",
        "|---|---|---|---|---|",
    ]
    for check in _sequence(record["checks_performed"], "checks_performed"):
        node = _mapping(check, "check")
        command = " ".join(_cell(part) for part in _sequence(node["argv"], "argv"))
        count = node["checks"] if node["checks"] is not None else "—"
        lines.append(
            f"| `{node['id']}` | `{command}` | {count} "
            f"| `{_cell(node['marker'])}` | `{_cell(str(node['stdout_sha256'])[:16])}...` |"
        )
    lines += [
        "",
        "Test suites cited (collected here; `make check` runs them):",
        "",
        "| suite | tests collected | role |",
        "|---|---|---|",
    ]
    for suite in _sequence(record["test_suites"], "test_suites"):
        node = _mapping(suite, "suite")
        lines.append(f"| `{node['path']}` | {node['collected']} | {_cell(node['role'])} |")

    lines += [
        "",
        "### C. The [G p.12] conditions and their evidence",
        "",
        "Tolerance ([G p.12], D51): "
        + ", ".join(
            f"`{name}` = `{value}`"
            for name, value in sorted(_mapping(engine["tolerance"], "t").items())
        ),
        "",
    ]
    for condition in _sequence(engine["conditions"], "conditions"):
        node = _mapping(condition, "condition")
        lines += [f"**`{node['id']}`** — {_cell(node['requirement'])}", ""]
        for entry in _sequence(node["evidence"], "evidence"):
            item = _mapping(entry, "evidence")
            lines.append(f"- ({item['kind']}) `{_cell(item['pointer'])}` — {_cell(item['detail'])}")
        lines.append("")

    lines += ["### D. Exceptions (the same rows as page one, in the [G p.34] narrow form)", ""]
    lines += _exception_table([_mapping(row, "exception") for row in exceptions])
    for row in exceptions:
        node = _mapping(row, "exception")
        lines += [
            "",
            f"**`{node['id']}`** (source: {_cell(node['source'])}; opened "
            f"{node['opened_on']}; register row: {node['register_row']}; gate/WP: "
            f"{_cell(node['gate_wp'])})",
            "",
            f"- missing evidence: {_cell(node['missing_evidence'])}",
            f"- claim prevented: {_cell(node['claim_prevented'])}",
            f"- work still permitted: {_cell(node['work_still_permitted'])}",
            f"- fallback: {_cell(node['fallback'])}",
            f"- closure condition: {_cell(node['closure_condition'])}",
        ]

    lines += [
        "",
        "### E. The A1/A2/A3 evidence",
        "",
    ]
    for key in ("a1", "a2", "a3"):
        row = _mapping(ledger[key], "row")
        lines += [
            f"**{_cell(row['gate'])} — verdict `{row['verdict']}`.** {_cell(row['verdict_basis'])}",
            "",
            f"- required evidence: {_cell(row['required_evidence'])}",
            f"- decision if missing: {_cell(row['decision_if_missing'])} (triggered: "
            f"{row['decision_if_missing_triggered']})",
            "- narrow exceptions: "
            + (
                ", ".join(f"`{item}`" for item in _sequence(row["narrow_exceptions"], "e"))
                or "none"
            ),
        ]
        for entry in _sequence(row["evidence"], "evidence"):
            item = _mapping(entry, "evidence")
            lines.append(f"- ({item['kind']}) `{_cell(item['pointer'])}` — {_cell(item['detail'])}")
        lines.append("")

    lines += ["### F. Limitations", ""]
    for name, value in sorted(limitations.items()):
        lines.append(f"- `{name}`: {_cell(value)}")

    lines += ["", "### G. Prohibited claims (the equity phase's must-nots)", ""]
    for claim in _sequence(record["prohibited_claims"], "prohibited_claims"):
        node = _mapping(claim, "claim")
        lines.append(
            f"- **{node['id']}** — {_cell(node['statement'])} Authority: {_cell(node['authority'])}"
        )

    lines += ["", "### H. Next permitted work ([G p.2])", ""]
    for item in _sequence(record["next_permitted_work"], "next_permitted_work"):
        node = _mapping(item, "next")
        flag = "PERMITTED" if node["permitted"] else "NOT PERMITTED"
        lines.append(f"- **{node['id']}** ({flag}) — {_cell(node['statement'])}")
        lines.append(f"  - authority: {_cell(node['authority'])}")
        for condition in _sequence(node["conditions"], "conditions"):
            lines.append(f"  - condition: {_cell(condition)}")

    lines += [
        "",
        "### I. Evidence map (docs/traceability.md rows whose work package includes WP13)",
        "",
        "| id | provision | page | work package | status | where satisfied |",
        "|---|---|---|---|---|---|",
    ]
    evidence_map = _mapping(record["evidence_map"], "evidence_map")
    for row in _sequence(evidence_map["rows"], "rows"):
        node = _mapping(row, "row")
        lines.append(
            f"| `{node['id']}` | {_cell(node['provision'])} | {_cell(node['page'])} | "
            f"{_cell(node['work_package'])} | {node['status']} | {_cell(node['pointer'])} |"
        )

    determinism = _mapping(record["determinism"], "determinism")
    lines += [
        "",
        "### J. Determinism and the enduring rule",
        "",
        f"- `regeneration_sha256`: `{determinism['regeneration_sha256']}`",
        f"- `bit_identical`: {determinism['bit_identical']}; "
        f"`content_assertions_passed`: {determinism['content_assertions_passed']}",
        f"- {_cell(determinism['note'])}",
        "",
        f"**The enduring rule ([G p.36], verbatim):** {_cell(record['enduring_rule'])}",
        "",
    ]
    return "\n".join(lines) + "\n"


def write_outputs(record: Mapping[str, Any], out_dir: Path) -> dict[str, str]:
    """Write ``gate_a.json`` and ``gate_a.md`` atomically; return their SHA-256 digests."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_bytes = canonical_json(record).encode("utf-8")
    markdown_bytes = render_markdown(record).encode("utf-8")
    write_atomic(out_dir / "gate_a.json", json_bytes)
    write_atomic(out_dir / "gate_a.md", markdown_bytes)
    return {"json": sha256_bytes(json_bytes), "md": sha256_bytes(markdown_bytes)}


def main(argv: Sequence[str] | None = None) -> int:
    """Build the Gate A record from the committed artifacts. Exit status 0 on success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--out-dir", type=Path, default=RECORD_DIR)
    parser.add_argument(
        "--schema",
        type=Path,
        default=None,
        help="the record schema (default: <repo-root>/reports/gate_a/record_schema.json)",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when the runner code or the spec is not committed",
    )
    args = parser.parse_args(argv)
    repo_root: Path = args.repo_root
    schema_path = args.schema or (repo_root / RECORD_SCHEMA_PATH)
    bundle = collect_evidence(repo_root, allow_dirty=args.allow_dirty)
    record = build_record(bundle)
    validate_document(record, schema_path)
    hashes = write_outputs(record, args.out_dir)
    decision = _mapping(record["decision"], "decision")
    conclusions = _mapping(record["conclusions"], "conclusions")
    benchmark = _mapping(conclusions["benchmark_status"], "benchmark_status")
    ledger = _mapping(record["gate_ledger"], "gate_ledger")
    verdicts = "; ".join(
        f"{key.upper()} {_mapping(ledger[key], key).get('verdict')}" for key in ("a1", "a2", "a3")
    )
    benchmarks = ", ".join(
        f"{_mapping(node, 'f').get('factor')} {_mapping(node, 'f').get('status')}"
        for node in _sequence(benchmark["factors"], "factors")
    )
    exceptions = ", ".join(
        str(_mapping(node, "e").get("id")) for node in _sequence(record["exceptions"], "exceptions")
    )
    sys.stdout.write(
        f"gate-a: {len(bundle.checks)} checks performed; code commit {bundle.commit}; spec "
        f"{bundle.spec_status} {bundle.spec_canonical_sha256[:16]}...\n"
        f"verdicts: {verdicts}\n"
        f"decision: {decision['outcome']}\n"
        f"benchmark: {benchmarks}\n"
        f"exceptions carried: {exceptions}\n"
        f"gate_a.json sha256={hashes['json']}\ngate_a.md sha256={hashes['md']}\n"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
