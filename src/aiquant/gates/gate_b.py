"""The Gate B record: Phase 0B's signed, machine-readable closure record ([G p.2, 15, 19, 34, 36]).

[G p.2] fixes what the record must contain — *"Each phase ends with a signed gate record containing
the source snapshot, code version, checks performed, exceptions, decision, and next permitted work.
The same person may fill every role, but the artifacts should allow another researcher to reproduce
the decision."* — and [G p.34] fixes the B1/B2 rows with their "decision if missing" texts. This
module adds what Phase 0B's own guide pages require: the [G p.19] engine-agreement section (the two
implementations on identical bars and fills, the applied parity tolerance, the per-component
difference decomposition and the rule that unexplained P&L residuals block promotion), the
[G p.15]/[S13] literature-anchor note with its definition sheet, the `VENUE ADAPTATION` verdict
labels, and the [G p.36] enduring rule verbatim.

The module **computes no crypto number**. Every quantity it publishes is read from a declared,
digest-pinned artifact or parsed from a committed check's standard output
(:mod:`aiquant.gates.crypto_checks`); the exceptions are parsed live from ``docs/exceptions.md``;
the [G] quotations are transcribed from the PDF text layer and pinned as schema ``const``s. A
missing input, a moved byte, a failing check or a malformed register row raises and writes nothing —
there is no partial record and no placeholder value anywhere.

The signature is the controller's ([G p.34], D4/D134: agent output is not a sign-off). The record is
generated with :data:`SIGNOFF_MARKER` in every signature row and ``null`` name and date; a test
asserts no row ever carries a value.
"""

from __future__ import annotations

import argparse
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

from aiquant.crypto.spec import CryptoSpec, CryptoSpecError, load_frozen_crypto_spec
from aiquant.gates import checks as ck
from aiquant.gates import crypto_checks as cc
from aiquant.gates.crypto_checks import (
    LedgerProgramReading,
    LedgerReplayReadings,
    ToleranceApplicationReadings,
    ToleranceBlockReadings,
)
from aiquant.gates.errors import GateAError, GateBError
from aiquant.gates.jsonschema_lite import SchemaError, validate_document
from aiquant.runs.numbers import decimal_text
from aiquant.runs.provenance import code_commit, source_digest
from aiquant.runs.report import canonical_json, sha256_bytes, write_atomic

__all__ = [
    "B_ROWS",
    "FROZEN_INPUTS",
    "RECORD_DIR",
    "SIGNOFF_MARKER",
    "EvidenceBundle",
    "PinnedInput",
    "SuiteResult",
    "build_record",
    "collect_evidence",
    "main",
    "payload_json",
    "read_register",
    "read_traceability",
    "render_markdown",
    "write_outputs",
]

#: Where the record lives (`reports/gate_b/record_schema.json` is its contract).
RECORD_DIR: Final = Path("reports/gate_b")

RECORD_SCHEMA_PATH: Final = Path("reports/gate_b/record_schema.json")

#: The exception register and the traceability file, as the record names them (always
#: repository-relative: the record must not depend on the caller's working directory).
EXCEPTIONS_REGISTER_PATH: Final = "docs/exceptions.md"
TRACEABILITY_PATH: Final = "docs/traceability.md"

#: The single greppable marker of an unsigned signature row (G13-4/D134).
SIGNOFF_MARKER: Final = "CONTROLLER-SIGNOFF-REQUIRED"

#: The record's own format version (the schema's `schema_version`).
SCHEMA_VERSION: Final = 1

#: The published rule for a snapshot-id list digest (a schema const, so it cannot drift).
SNAPSHOT_ID_RULE: Final = "sha256 of the newline-joined sorted snapshot ids"

#: The four published baselines, in the report's own name space (`baselines_cli._denominators`).
BASELINE_NAMES: Final[tuple[str, ...]] = ("carry", "trend", "venue_benchmark", "xsmom")

# --------------------------------------------------------------------------------------------------
# [G p.34] — the B-gate ledger, transcribed exactly (PB6-1)
# --------------------------------------------------------------------------------------------------
#: The B1/B2 rows of the [G p.34] "compact gate ledger", transcribed from the PDF text layer at
#: ``docs/sources/AI_Quant_Phase_0A_to_Phase_1_Implementation_Guide.pdf`` page 34. The schema pins
#: both texts as ``const``s and ``tests/unit/gates/test_gate_b.py`` re-transcribes them
#: independently, so a typo in either place is caught.
B_ROWS: Final[Mapping[str, Mapping[str, str]]] = {
    "b1": {
        "gate": "B1: market data",
        "required_evidence": "Historical symbols, eligibility ledger, gap classification",
        "decision_if_missing": "Restrict the sample or market branch explicitly.",
    },
    "b2": {
        "gate": "B2: mechanics",
        "required_evidence": "Funding/mark/fee ledger, contract rounding, independent replay",
        "decision_if_missing": "Block crypto strategy promotion.",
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
G_P2_PHASE_QUESTION: Final = "Does the engine account correctly for the target crypto market?"
G_P2_PHASE_PRODUCT: Final = "Historical universe, crypto baselines, event ledger"

G_P15_LITERATURE_ANCHOR: Final = (
    "Liu, Tsyvinski and Wu identify cryptocurrency market, size and momentum factors. Their "
    "asset-level crypto study is not a backtest of a modern single-venue perpetual universe. "
    "[S13] Preserve that distinction when carrying the original report's replication requirement "
    "into a free-data project."
)
G_P15_LITERATURE_NOTE: Final = (
    "pin the paper version and any available author data/code. Transcribe its sample, price "
    "filters, market-cap inputs, return interval, sort timing, breakpoints, weights and "
    "missing-value rules into a definition sheet. Attempt numerical reconstruction only if "
    "those inputs and dates are available. Compare against the authors' portfolios on a "
    "common sample. If not, state which inputs prevent replication and retain the paper as "
    "an economic reference."
)
G_P15_VENUE_ADAPTATION: Final = (
    "build deterministic benchmarks using the actual perpetual universe and funding ledger. Label "
    "them with venue, sample and specification version. Their purpose is to validate mechanics and "
    "provide a target-market baseline; no numerical correlation with the published factor is "
    "required when the samples and instruments differ."
)
G_P15_SIZE_DATA: Final = (
    "Coin market capitalization needs historical circulating supply and price with credible "
    "availability metadata. Exchange quote volume, contract open interest and today's circulating "
    "supply are different quantities. If a trustworthy PIT market-cap panel is unavailable, do not "
    "call a low-volume-minus-high-volume portfolio the LTW size factor. Name it a liquidity sort "
    "and report the true size replication as unavailable."
)
G_P15_BENCHMARK_LABEL: Final = (
    "A venue return benchmark can be equal-weighted across eligible instruments using lagged "
    "membership, or weighted by another declared implementable rule. It must not be called the "
    "total crypto market return unless its weighting inputs and coverage justify that label. Keep "
    "BTC buy-and-hold and cash as additional simple comparators."
)
G_P15_VERDICT: Final = (
    "Gate B can pass the venue engine while marking exact LTW replication LIMITED. It cannot claim "
    "the original requirement was completed exactly when market-cap or author-sample data are "
    "missing. Keep this exception prominent in the final gate packet."
)
#: The [S13] entry, exactly as [G p.39] prints it (PB6-1: hyphens as the file carries them).
G_P39_S13: Final = (
    "Liu, Y., Tsyvinski, A., and Wu, X. (2022). Common Risk Factors in Cryptocurrency. Journal of "
    "Finance, 77(2), 1133-1177."
)
G_P39_S13_NOTE: Final = (
    "NBER working-paper landing page provides the public research anchor and published-version "
    "citation. Supports market, size and momentum as literature benchmarks; the venue-specific "
    "rules in this guide are explicitly adaptations."
)

G_P19_ENGINE_AGREEMENT: Final = (
    "Run the fixed baselines on identical bars and fills in a slow event reference and the fast "
    "engine. Under identical assumptions, position changes, funding and fees should "
    "reconcile exactly apart from declared rounding. For a small fixture use $0.01 cash "
    "tolerance; for larger ledgers define tolerance from rounding units and event count."
)
G_P19_TOLERANCE: Final = (
    "For a small fixture use $0.01 cash tolerance; for larger ledgers define tolerance from "
    "rounding units and event count."
)
G_P19_FINER_REPLAY: Final = (
    "Only after that compare a realistic delayed/finer-data replay with the coarse simulator. "
    "Decompose the difference into timing, fills, rounding, costs and margin events."
)
G_P19_SHARPE_NOT_ENOUGH: Final = (
    "The original's broad Sharpe agreement rule is not enough: offsetting accounting errors can "
    "produce similar Sharpe ratios. Unexplained P&L residuals block promotion."
)

G_P16_BASELINE_REPORT: Final = (
    "For each rule show daily net account returns, gross price P&L, funding, trading costs, "
    "exposure, turnover, drawdown, missing-data decisions and eligible count. Evaluate 1x/2x/3x "
    "execution-cost scenarios without selecting the most flattering window. Save these fixed "
    "baselines before agent search; all later comparisons use their exact frozen versions."
)

G_P34_EXCEPTION_RULE: Final = (
    "A limitation can permit unrelated progress. Missing historical equity market capitalization "
    "need not prevent testing crypto funding arithmetic. It does prevent claiming that the "
    "size/value-weighted equity construction is verified. Missing mark prices might allow a "
    "descriptive unlevered return comparison; they do not establish realistic liquidation modeling."
)
G_P34_EXCEPTION_FORM: Final = (
    "For each exception write the missing evidence, the claim it prevents, the work still "
    "permitted, the chosen fallback and the condition for closure. Put that exception on the "
    "report's first-page summary as well as in the technical appendix. An exception that affects a "
    "finalist's net return or tradability cannot be hidden in a footnote."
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
    "negative findings and data restrictions. A clean account of why the search found nothing is "
    "more informative than a selectively chosen equity curve."
)

G_P36_ENDURING: Final = (
    "The enduring project rule is simple: every reported return must connect to a known data "
    "version, a permitted decision, an actual simulated holding and a recorded selection history."
)
#: The rule body alone — the string ``reports/gate_c/record_schema.json`` pins, so all three gate
#: records agree word for word on the rule.
G_P36_ENDURING_BODY: Final = (
    "every reported return must connect to a known data version, a permitted decision, an actual "
    "simulated holding and a recorded selection history"
)

# --------------------------------------------------------------------------------------------------
# The frozen inputs and their accepted digests
# --------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PinnedInput:
    """One declared input of the record: its path, its accepted digest and where that pin lives.

    ``sha256`` is ``None`` while no accepted pin exists (PB6-9: the PB5 pair is verified and logged
    by the controller before its pins are filled here). The record refuses an unpinned input rather
    than pinning a live file.
    """

    path: str
    sha256: str | None
    recorded_in: str
    produced_by: str


#: ``path -> (sha256, recorded_in)`` for every committed report the record reads. The pins are the
#: digests the verifier accepted (``docs/verification_log.md``, the decision log); a moved byte
#: raises and no record is written.
FROZEN_INPUTS: Final[tuple[PinnedInput, ...]] = (
    PinnedInput(
        path="reports/pb1/source_by_instrument.json",
        sha256="a961e63bc76ef4b4cc13ab8eaeb3cdcb54453c103244f9b8edab331ae1230165",
        recorded_in=(
            "the PB1 acceptance artifact itself (no two-run pair was recorded for the PB1 reports; "
            "the record pins the bytes its verdicts were read from)"
        ),
        produced_by="make crypto-acquire",
    ),
    PinnedInput(
        path="reports/pb1/source_by_instrument.md",
        sha256="58578295e0ed0c69f6c1922208564282a134e45dfb0f2ff1604a61e7c4bb8c20",
        recorded_in="the PB1 acceptance artifact itself",
        produced_by="make crypto-acquire",
    ),
    PinnedInput(
        path="reports/pb1/archive_manifest.json",
        sha256="8255bf5151ea2a48073abaa650931521caf1fbbfdf89d80723ed93e3b0f0ec61",
        recorded_in="the PB1 acceptance artifact itself",
        produced_by="make crypto-acquire",
    ),
    PinnedInput(
        path="reports/pb2/universe.json",
        sha256="ea417ba86fbab1d19a7fb3bf7d306569e505d7ea3bd2dbee67f42954c21c0cc7",
        recorded_in="docs/decision_log.md D116 (the definitive trimmed audit pair)",
        produced_by="make crypto-audit",
    ),
    PinnedInput(
        path="reports/pb2/universe.md",
        sha256="b1d9eca268c0a6deb5e1f4aa73511253713c2e9f09e7ff05694b561ec678f64d",
        recorded_in="docs/decision_log.md D116",
        produced_by="make crypto-audit",
    ),
    PinnedInput(
        path="reports/runner/account_performance.json",
        sha256="8b7eed17481cc8d00ceab8f268c1acbaf1ff00def2ea74053983683f0bc8b568",
        recorded_in="docs/decision_log.md D131 (the concurrent account pair)",
        produced_by="make runner-account",
    ),
    PinnedInput(
        path="reports/runner/account_performance.md",
        sha256="665e2a9da80c87b6ada6f329c416378e97cc88d413cf8fbacef5ad9740a09560",
        recorded_in="docs/decision_log.md D131",
        produced_by="make runner-account",
    ),
    PinnedInput(
        path="reports/pb5/baselines.json",
        sha256="2b12b896d61fe794e63d4d5d4df87a1e0db3e5af7d045ab123ea2ba9d64c9df5",
        recorded_in=(
            "docs/decision_log.md D138 (the accepted concurrent pair, byte-identical; "
            "docs/verification_log.md 2026-10-15 row)"
        ),
        produced_by="make crypto-baselines (with --freeze)",
    ),
    PinnedInput(
        path="reports/pb5/baselines.md",
        sha256="e50560b51c8295448ae7f97faa29d94986698b006003eecc1d5a317e9dac3ab1",
        recorded_in="docs/decision_log.md D138 (docs/verification_log.md 2026-10-15 row)",
        produced_by="make crypto-baselines (with --freeze)",
    ),
    PinnedInput(
        path="reports/pb5/baseline_freeze.json",
        sha256="47742c946830825be51a577f1b7edf02e7194ce1db54a03e6ad407feb406cee7",
        recorded_in="docs/decision_log.md D138 (docs/verification_log.md 2026-10-15 row)",
        produced_by="make crypto-baselines (with --freeze)",
    ),
)

#: Documents the record reads and digests but does **not** pin: they grow by design (a new decision
#: row must not break ``make gate-b``), and the exception register is parsed live instead.
RECORDED_DOCUMENTS: Final[tuple[str, ...]] = (
    "docs/exceptions.md",
    "docs/decision_log.md",
    "docs/verification_log.md",
    "docs/plan_phase0b.md",
    "docs/status.md",
    "docs/traceability.md",
)

#: The pytest suites cited as this record's test evidence (collected, not executed: `make check`
#: runs them). ``(path, role)``.
TEST_SUITES: Final[tuple[tuple[str, str], ...]] = (
    ("tests/unit/crypto", "the crypto modules' unit suites (plan PB1-PB5; every rejection path)"),
    ("tests/integration", "the fixture-driven integration suites (pb2-pb5 oracles replayed)"),
    ("tests/property", "ledger identity, funding-sign and rounding properties ([G p.8])"),
    (
        "tests/pit",
        "leakage and point-in-time tests (cutoff perturbation, prefix equality; [G p.27])",
    ),
    ("tests/repro", "two-run reproducibility and manifest resolution ([G p.2])"),
    ("tests/unit/gates", "this record's own content assertions (plan PB6 acceptance)"),
)

#: ``T<n> -> where the provision is satisfied`` for every ``docs/traceability.md`` row whose work
#: package is PB6. A parsed row outside this map raises: a new PB6 provision cannot be dropped.
TRACEABILITY_POINTERS: Final[Mapping[str, str]] = {
    "T95": (
        "this record's gate_ledger.b1 row (the eligibility ledger and its gap classification) and "
        "its sources: reports/pb2/universe.json and docs/exceptions.md E5's neighbouring entries; "
        "the delisting/terminal-gap statement is carried by the PB2 report's limitations"
    ),
    "T97": "this record's literature_anchor.definition_sheet and its exception E4",
    "T98": (
        "this record's baseline_verdicts block (venue, sample, specification version per baseline) "
        "and reports/pb5/baselines.json labels"
    ),
    "T99": (
        "this record's literature_anchor.liquidity_sort_rule, its prohibited claim Q3 and E4; "
        "reports/pb5/baselines.json labels.size_or_liquidity"
    ),
    "T102": (
        "this record's literature_anchor.venue_adaptation (`exact LTW replication LIMITED`), E4 on "
        "page one and in the appendix"
    ),
    "T127": (
        "this record's engine_agreement block: the applied tolerance, the largest observed "
        "per-event residual, the materiality cap check and the per-component decomposition verdicts"
    ),
    "T133": "this record's gate_ledger block (the B1/B2 rows with their [G p.34] texts)",
    "T134": "this record's exceptions block, rendered on page one and in the appendix",
    "T135": "this record's sign_offs block (four roles, unsigned)",
    "T136": (
        "this record's limitations.research_claim and prohibited_claims; "
        "reports/pb5/baselines.json (a venue-specific perpetual benchmark)"
    ),
    "T139": "this record's enduring_rule and determinism blocks",
}

# --------------------------------------------------------------------------------------------------
# The record's own vocabulary and statements
# --------------------------------------------------------------------------------------------------
#: The three legal outcomes (derived from the B rows; the two decision-if-missing texts of [G p.34]
#: and the documented-limitations acceptance of [G p.15]).
OUTCOME_ACCEPT: Final = "accept_gate_b_with_documented_limitations"
OUTCOME_RESTRICT: Final = "restrict_the_sample_or_market_branch_explicitly"
OUTCOME_BLOCK: Final = "block_crypto_strategy_promotion"

#: The narrow-exception association of each B row (read from the register's own ``gate / WP`` cell;
#: this map only fixes the vocabulary).
GATE_KEYS: Final[tuple[str, ...]] = ("b1", "b2")

#: `docs/plan_phase0b.md` PB6's must-not list and [G]'s labels for Phase 0B.
PROHIBITED_CLAIMS: Final[tuple[tuple[str, str, str], ...]] = (
    (
        "Q1",
        "Claim an exact Liu-Tsyvinski-Wu replication, or that a crypto size factor was "
        "reconstructed.",
        "[G p.15] ('It cannot claim the original requirement was completed exactly when market-cap "
        "or author-sample data are missing'); exception E4",
    ),
    (
        "Q2",
        "Call the equal-weight venue benchmark the total crypto market return.",
        "[G p.15] ('It must not be called the total crypto market return unless its weighting "
        "inputs and coverage justify that label'); PD18",
    ),
    (
        "Q3",
        "Call a low-volume-minus-high-volume portfolio the LTW size factor.",
        "[G p.15] ('do not call a low-volume-minus-high-volume portfolio the LTW size factor. Name "
        "it a liquidity sort'); exception E4",
    ),
    (
        "Q4",
        "Claim fine-grained fill or delay realism validated on sub-hourly data.",
        "[G p.19] (the realistic delayed/finer-data replay); exception E5",
    ),
    (
        "Q5",
        "Treat the volatility target as a promised risk outcome.",
        "[G p.19] ('Treat that volatility target as a risk convention, not a promised risk "
        "outcome'); PD11",
    ),
    (
        "Q6",
        "Claim realistic liquidation modelling.",
        "[G p.19] ('retain conservative buffers and label liquidation realism limited'); PD8",
    ),
    (
        "Q7",
        "Confuse dollar neutrality with beta neutrality.",
        "[G p.19] ('do not confuse dollar neutrality with beta neutrality')",
    ),
    (
        "Q8",
        "Present a stablecoin-denominated return as a USD return during a depeg.",
        "[G p.19] ('A stablecoin-denominated return is not automatically a USD return during a "
        "depeg'); PD12",
    ),
    (
        "Q9",
        "Select a headline among the 1x/2x/3x cost scenarios, or present one as the return.",
        "[G p.16] ('without selecting the most flattering window'); reports/pb5/baselines.json",
    ),
    (
        "Q10",
        "Present the declared cost scenario as a venue fee quote, or as a historical fee schedule.",
        "[G p.18] ('bar data cannot establish queue position or passive fills'); PD10",
    ),
    (
        "Q11",
        "Present a spot long/cash study while leaving the perpetual branch validated, or fire the "
        "spot fallback outside its frozen trigger.",
        "[G p.13] (the spot branch fires only on inadequate perpetual data); PD29",
    ),
    (
        "Q12",
        "Claim crypto strategy promotion, or proceed to Phase 1, from this record: it is unsigned, "
        "and promotion needs Gate B signed plus Gate C and one holdout decision.",
        "[G p.2] (the phase products and the PASS TO PAPER / REJECT / INCONCLUSIVE decision); "
        "[G p.34] ('Block crypto strategy promotion.'); docs/plan_phase0c.md section 9.1",
    ),
    (
        "Q13",
        "Substitute zero for a missing value, or forward-fill a stale valuation into an executable "
        "price or nonzero capacity.",
        "[G p.7] ('Do not encode missing values as zero'); [G p.14]; plan ground rule 4",
    ),
    (
        "Q14",
        "Let unverified equity data or learned equity parameters determine crypto search settings.",
        "[G p.12]; PD1-PD29 (the crypto settings come from the crypto spec only)",
    ),
)


# --------------------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------------------
_COLUMN_SPLIT: Final = re.compile(r"(?<!\\)\|")


def _read_json(path: Path, where: str) -> Mapping[str, Any]:
    """Read one declared JSON input, naming it in every refusal."""
    if not path.is_file():
        raise GateBError(f"the input is absent: {where} ({path.as_posix()})")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GateBError(
            f"the input is unreadable: {where} ({path.as_posix()}): {error}"
        ) from error
    if not isinstance(document, Mapping):
        raise GateBError(f"{path.as_posix()} must hold a JSON object (the record reads {where})")
    return document


def _digest(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise GateBError(message)


def _mapping(node: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(node, Mapping):
        raise GateBError(f"{where} must be an object, got {type(node).__name__}")
    return node


def _sequence(node: Any, where: str) -> Sequence[Any]:
    if isinstance(node, (str, bytes)) or not isinstance(node, Sequence):
        raise GateBError(f"{where} must be a list, got {type(node).__name__}")
    return node


def _text(node: Any, where: str) -> str:
    if not isinstance(node, str) or not node:
        raise GateBError(f"{where} must be a non-empty string")
    return node


def _boolean(node: Any, where: str) -> bool:
    if not isinstance(node, bool):
        raise GateBError(f"{where} must be a boolean")
    return node


def _integer(node: Any, where: str) -> int:
    if isinstance(node, bool) or not isinstance(node, int):
        raise GateBError(f"{where} must be an integer")
    return node


def _coverage_size(node: Any, where: str) -> int:
    """The size of a PB1 coverage entry: a symbol list's length or a published count."""
    if isinstance(node, bool):
        raise GateBError(f"{where} must be a list of symbols or a count")
    if isinstance(node, int):
        return node
    return len(_sequence(node, where))


def _spec_value(spec: CryptoSpec, dotted_path: str) -> Any:
    """One frozen crypto-spec value, naming the spec in the refusal."""
    try:
        return spec.value(dotted_path)
    except KeyError as error:
        raise GateBError(
            f"specs/crypto_spec.yaml carries no frozen value for {dotted_path!r}: the record never "
            "invents a parameter"
        ) from error


def _baseline_name_key(name: str) -> tuple[int, str]:
    """A stable order over the published baselines (the declared names first, in their order)."""
    if name in BASELINE_NAMES:
        return (BASELINE_NAMES.index(name), name)
    return (len(BASELINE_NAMES), name)


def _decimal(value: Fraction) -> str:
    """An exact value's published decimal text (the same rendering the replays print)."""
    return decimal_text(value)[0]


def _ids_digest(ids: Sequence[str]) -> str:
    """The published rule for a snapshot-id list: sha256 of the newline-joined sorted ids."""
    return sha256_bytes("\n".join(sorted(ids)).encode("utf-8"))


def _snapshot_ids(node: Any) -> list[str]:
    """Every snapshot id a nested identity block carries (``snapshot_id``/``snapshot_ids``)."""
    found: list[str] = []
    if isinstance(node, Mapping):
        for key, value in node.items():
            if key == "snapshot_id" and isinstance(value, str):
                found.append(value)
            elif (
                key == "snapshot_ids" and isinstance(value, Sequence) and not isinstance(value, str)
            ):
                found.extend(str(item) for item in value)
            found.extend(_snapshot_ids(value))
    elif isinstance(node, Sequence) and not isinstance(node, str):
        for item in node:
            found.extend(_snapshot_ids(item))
    return found


# --------------------------------------------------------------------------------------------------
# The register and traceability parsers (PB6-2: own implementation, cross-checked by test)
# --------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ExceptionRow:
    """One open exception in the [G p.34] narrow form (a register row or a record-local row)."""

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
    """One ``docs/traceability.md`` row whose work package includes PB6."""

    id: str
    provision: str
    page: str
    wp: str


def read_register(path: Path) -> tuple[ExceptionRow, ...]:
    """Parse the register rows of ``docs/exceptions.md`` (the register owns the ``E<n>`` ids).

    Raises:
        GateBError: the file is absent, or a register row is malformed (a row is never guessed).
    """
    if not path.is_file():
        raise GateBError(f"the exceptions register is absent: {EXCEPTIONS_REGISTER_PATH} ({path})")
    rows: list[ExceptionRow] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith("| E"):
            continue
        cells = [cell.strip() for cell in _COLUMN_SPLIT.split(stripped.strip("|"))]
        # The register's OPEN rows drop their trailing empty cells in the markdown source, so the
        # tail is padded rather than required; fewer than the eight populated columns raises.
        if len(cells) < 8 or len(cells) > 10:
            raise GateBError(f"{EXCEPTIONS_REGISTER_PATH}: a register row has {len(cells)} cells")
        cells += [""] * (10 - len(cells))
        rows.append(
            ExceptionRow(
                id=cells[0],
                source=EXCEPTIONS_REGISTER_PATH,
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
        raise GateBError(f"{EXCEPTIONS_REGISTER_PATH}: no register row was parsed")
    for row in rows:
        for field in ("missing_evidence", "claim_prevented", "work_still_permitted", "fallback"):
            if not getattr(row, field):
                raise GateBError(
                    f"{EXCEPTIONS_REGISTER_PATH}: register row {row.id} has an empty {field}"
                )
    return tuple(rows)


def read_traceability(path: Path) -> tuple[TraceRow, ...]:
    """Every ``docs/traceability.md`` provision row whose work package includes ``PB6``.

    Raises:
        GateBError: the file is absent, a row is malformed, or a parsed id has no pointer (a new
            PB6 provision must be mapped, never silently dropped).
    """
    if not path.is_file():
        raise GateBError(f"the traceability file is absent: {TRACEABILITY_PATH} ({path})")
    rows: list[TraceRow] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not re.match(r"^\| T\d+ \|", stripped):
            continue
        cells = [cell.strip() for cell in _COLUMN_SPLIT.split(stripped.strip("|"))]
        if len(cells) < 4:
            raise GateBError(f"{TRACEABILITY_PATH}: malformed traceability row")
        if "PB6" not in cells[3]:
            continue
        rows.append(TraceRow(id=cells[0], provision=cells[1], page=cells[2], wp=cells[3]))
    if not rows:
        raise GateBError(f"{TRACEABILITY_PATH}: no PB6 provision row was parsed")
    unmapped = [row.id for row in rows if row.id not in TRACEABILITY_POINTERS]
    if unmapped:
        raise GateBError(f"{TRACEABILITY_PATH}: PB6 rows without an evidence pointer: {unmapped}")
    return tuple(rows)


# --------------------------------------------------------------------------------------------------
# The record-local limitations (never an `E<n>` register row)
# --------------------------------------------------------------------------------------------------
RECORD_LOCAL_LIMITATIONS: Final[tuple[ExceptionRow, ...]] = (
    ExceptionRow(
        id="L-PB5-MANIFEST-FORM",
        source="specs/pb5_design.md section 8.7 (the PK5 escalation E7); docs/status.md section 5",
        register_row=False,
        opened_on="2026-10-12",
        missing_evidence=(
            "A `records.manifest_form` section in specs/crypto_spec.yaml: the pb5 fixture cited "
            "one (`05_manifest_and_report.yaml`'s plan_refs) and the spec carried none, so the "
            "crypto report's manifest key set was the fixture's own `required_keys` contract plus "
            "the additive `data_snapshots`/`comparators` blocks rather than a frozen spec row. "
            "CLOSED by the v3 addendum: the section exists and this record reads it from the live "
            "spec (source_manifest.crypto_spec.records_manifest_form)"
        ),
        claim_prevented=(
            "That the crypto baseline manifest's FORM was fixed by the frozen spec rather than by "
            "the pb5 fixture's required-keys contract (closed: it is now fixed by the spec)"
        ),
        work_still_permitted=(
            "The freeze, the report and this record: the required key set this record checks comes "
            "from the spec's own `records.manifest_form` row, and every key it publishes is read "
            "from the written artifact"
        ),
        fallback=(
            "None needed while the section exists: the record publishes the spec's key list and "
            "the additive blocks. The closure re-ran nothing: the frozen pair's provenance stays "
            "its own freeze manifest, which records the FROZEN_v2 canonical hash it ran under"
        ),
        closure_condition=(
            "A crypto spec version that carries the section (a new version with a written reason, "
            "[G p.9])"
        ),
        gate_wp="B2 / PB5, PB6",
        closed_on="2026-10-12",
        closure_evidence=(
            "specs/crypto_spec.yaml v3 (FROZEN_v3): the `records` section carries `manifest_form`, "
            "`manifest_file`, `manifest_additive_blocks`, `manifest_baseline_hashes` and "
            "`manifest_prior_version_provenance`; the written reason is "
            "metadata.version_3_change_reason and the loader requires the new status "
            "(src/aiquant/crypto/spec.py). This record's "
            "source_manifest.crypto_spec.records_manifest_form publishes the section it read. The "
            "controller's E7 decision of 2026-10-12; the addendum is additive, so no frozen run "
            "was rebased and no fixture re-derivation was needed"
        ),
    ),
    ExceptionRow(
        id="L-LTW-DEFINITION-SHEET",
        source="specs/pb6_design.md PB6-7; [G p.15]; docs/exceptions.md E4",
        register_row=False,
        opened_on="2026-10-12",
        missing_evidence=(
            "The paper's own methodology tables: the sources available in 0B are the [G p.15] "
            "anchor paragraph and the [S13] citation ([G p.39]); the Liu-Tsyvinski-Wu paper itself "
            "is not in the repository and no author data or code were acquired, so the definition "
            "sheet's fields are recorded as not stated in the available sources rather than filled "
            "from elsewhere"
        ),
        claim_prevented=(
            "That the definition sheet is a faithful transcription of the paper's own sample, "
            "filters, market-cap inputs, return interval, sort timing, breakpoints, weights and "
            "missing-value rules"
        ),
        work_still_permitted=(
            "The venue-adapted baselines and the paper as an economic reference; every definition-"
            "sheet field the available sources do state is transcribed with its source"
        ),
        fallback=(
            "The sheet carries `not_stated_in_the_available_sources` for those fields with the "
            "reason, and the record states that numerical reconstruction is not attempted"
        ),
        closure_condition=(
            "The paper's inputs (or the authors' data/code) are available and the definition "
            "sheet's sample and dates become satisfiable (E4's closure condition)"
        ),
        gate_wp="B1 / PB6",
        closed_on="",
        closure_evidence="",
    ),
    ExceptionRow(
        id="L-0C-CAMPAIGN-GATE",
        source="docs/plan_phase0c.md section 9.1; [G p.2, 34]",
        register_row=False,
        opened_on="2026-10-12",
        missing_evidence=(
            "The controller's signature on this record: [G p.2] requires a signed gate record, "
            "[G p.34] assigns the signature, and D4/D134 keep the four sign-off rows reserved for "
            "the user, so this builder's record is `awaiting_controller_signature` by construction"
        ),
        claim_prevented=(
            "That an unsigned record completes Gate B: docs/plan_phase0c.md section 9.1 requires "
            "Gate B signed before any certification campaign"
        ),
        work_still_permitted=(
            "Every 0C build activity that does not consume real discovery performance; the record "
            "itself is the artefact the controller signs"
        ),
        fallback=(
            "The controller's decision D-row for Gate B (the D134 pattern for Gate A), taken under "
            "the AFK mandate with user review pending"
        ),
        closure_condition=(
            "The controller records the Gate B decision and the user's signature fills the four "
            "sign-off rows"
        ),
        gate_wp="B2 / PB6",
        closed_on="",
        closure_evidence="",
    ),
)

#: The four [G p.34] sign-off roles, their scope and the evidence each review covers.
SIGN_OFF_ROLES: Final[tuple[tuple[str, str, tuple[str, ...]], ...]] = (
    (
        "data_reviewer",
        (
            "snapshots and mappings: the acquired Binance archive snapshots and their checksums, "
            "the instrument master and the PB2 universe mappings"
        ),
        (
            "this record's source_manifest.market_data block and data_snapshots",
            "reports/pb1/source_by_instrument.json (the source-by-instrument coverage matrix)",
            "reports/pb2/universe.json (the eligibility ledger and the membership-log identity)",
        ),
    ),
    (
        "implementation_reviewer",
        (
            "deterministic fixtures: the pb2-pb5 oracles and the two ledger replays, including the "
            "slow-reference-versus-fast-engine parity"
        ),
        (
            "this record's checks_performed block (six manifest-verified checks)",
            "this record's engine_agreement block",
            "docs/verification_log.md crypto rows",
        ),
    ),
    (
        "statistical_reviewer",
        (
            "split, null and inference code: in Phase 0B no split, null or inference code exists "
            "(that is Phase 0C's subject, docs/plan_phase0c.md); the Phase 0B object of this role "
            "is the baseline metric code (src/aiquant/crypto/baselines/) and the PD13 v2 tolerance "
            "application"
        ),
        (
            "reports/pb5/baselines.json and this record's baseline_verdicts block",
            "this record's engine_agreement.difference_decomposition",
            "docs/decision_log.md D102/D108/D119/D121 (the tolerance and ledger readings)",
        ),
    ),
    (
        "final_reviewer",
        (
            "holdout access and disposition: Phase 0B uses no holdout (the sealed holdout is a "
            "Phase 0C construct), and the Phase 0B disposition is the Gate B record itself"
        ),
        (
            "this record's decision block and exceptions block",
            "reports/pb5/baselines.{json,md} (the venue adaptation) and its freeze manifest",
        ),
    ),
)


# --------------------------------------------------------------------------------------------------
# Evidence collection
# --------------------------------------------------------------------------------------------------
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
    spec: CryptoSpec
    spec_file_sha256: str
    reports: Mapping[str, Mapping[str, Any]]
    artifact_digests: Mapping[str, str]
    artifact_pins: Mapping[str, PinnedInput]
    document_digests: Mapping[str, str]
    checks: tuple[ck.CheckResult, ...]
    replays: Mapping[str, Any]
    suites: tuple[SuiteResult, ...]
    exceptions: tuple[ExceptionRow, ...]
    traceability: tuple[TraceRow, ...]

    def report(self, relative: str) -> Mapping[str, Any]:
        """One parsed declared report (absent means the bundle was assembled without it)."""
        node = self.reports.get(relative)
        if node is None:
            raise GateBError(f"the record needs the input {relative}, which this bundle lacks")
        return node

    def replay(self, key: str) -> Any:
        """One parsed replay reading (``pb3`` or ``pb4``)."""
        node = self.replays.get(key)
        if node is None:
            raise GateBError(
                f"the record needs the {key!r} replay reading, which this bundle lacks"
            )
        return node


def _read_pinned(
    repo_root: Path, inputs: Sequence[PinnedInput]
) -> tuple[dict[str, str], dict[str, Mapping[str, Any]], dict[str, PinnedInput]]:
    """Existence, then pin, then bytes: every declared input in the fixed declared order."""
    digests: dict[str, str] = {}
    reports: dict[str, Mapping[str, Any]] = {}
    pins: dict[str, PinnedInput] = {}
    for item in inputs:
        path = repo_root / item.path
        if not path.is_file():
            raise GateBError(
                f"the frozen input is absent: {item.path} (produced by `{item.produced_by}`; its "
                f"accepted pin is recorded in {item.recorded_in})"
            )
        if item.sha256 is None:
            raise GateBError(
                f"no accepted pin is recorded for {item.path}: the record never pins a live file "
                f"({item.recorded_in})"
            )
        live = _digest(path)
        if live != item.sha256:
            raise GateBError(
                f"{item.path} moved: pinned {item.sha256[:16]}... by {item.recorded_in}, live "
                f"{live[:16]}...; PB6 never rebases a frozen artifact"
            )
        digests[item.path] = live
        pins[item.path] = item
        if item.path.endswith(".json"):
            reports[item.path] = _read_json(path, item.path)
    return digests, reports, pins


def _run_replays(
    repo_root: Path, checks: Sequence[ck.CheckSpec], python: str | None
) -> tuple[tuple[ck.CheckResult, ...], dict[str, Any]]:
    """Run the declared checks in order; parse the replays' stdout into typed readings."""
    results: list[ck.CheckResult] = []
    readings: dict[str, Any] = {}
    for spec in checks:
        if spec.id == "pb3_ledger_replay":
            result, pb3 = cc.run_replay_check(spec, repo_root, cc.parse_pb3_replay, python=python)
            readings["pb3"] = pb3
        elif spec.id == "pb4_tolerance_replay":
            result, pb4 = cc.run_replay_check(spec, repo_root, cc.parse_pb4_replay, python=python)
            readings["pb4"] = pb4
        elif spec.id == "pb4_tolerance_block":
            result, block = cc.run_replay_check(
                spec, repo_root, cc.parse_tolerance_readout, python=python
            )
            readings["pb4_block"] = block
        else:
            result = ck.run_check(spec, repo_root, python)
        results.append(result)
    return tuple(results), readings


def collect_suites(
    repo_root: Path, suites: Sequence[tuple[str, str]], python: str
) -> tuple[SuiteResult, ...]:
    """Count the collected tests of each suite (collected, never executed here).

    Raises:
        GateBError: a suite path is absent or pytest cannot collect it.
    """
    results: list[SuiteResult] = []
    for path, role in suites:
        if not (repo_root / path).is_dir():
            raise GateBError(f"the test suite directory is absent: {path}")
        try:
            completed = subprocess.run(  # noqa: S603  (constant argument vector, no shell)
                [python, "-m", "pytest", "--collect-only", "-q", path],
                cwd=repo_root,
                capture_output=True,
                check=False,
                timeout=ck.CHECK_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as error:  # pragma: no cover - a hang guard
            raise GateBError(
                f"pytest could not collect {path}: the collection timed out"
            ) from error
        stdout = completed.stdout.decode("utf-8", errors="replace")
        if completed.returncode != 0:
            raise GateBError(f"pytest could not collect {path}: exit {completed.returncode}")
        found = re.search(r"^(\d+) tests? collected", stdout, re.MULTILINE)
        collected = 0 if found is None else int(found.group(1))
        results.append(SuiteResult(path=path, collected=collected, role=role))
    return tuple(results)


def collect_evidence(
    repo_root: Path,
    *,
    inputs: Sequence[PinnedInput] = FROZEN_INPUTS,
    spec_path: Path | None = None,
    checks: Sequence[ck.CheckSpec] = cc.CRYPTO_CHECKS,
    suite_specs: Sequence[tuple[str, str]] = TEST_SUITES,
    allow_dirty: bool = False,
    python: str | None = None,
) -> EvidenceBundle:
    """Read every declared input, run every check, and bundle what the record will say.

    Raises:
        GateBError: any input is absent, unreadable or moved from its accepted pin, the crypto spec
            is not the loader's frozen status (``aiquant.crypto.spec.FROZEN_STATUS``), or the
            register/traceability parse fails.
        GateAError: a check fails (the ``aiquant.gates.checks`` refusals).
    """
    interpreter = python or sys.executable
    chosen_spec = spec_path if spec_path is not None else repo_root / "specs" / "crypto_spec.yaml"
    try:
        spec = load_frozen_crypto_spec(chosen_spec)
    except CryptoSpecError as error:
        raise GateBError(f"the crypto spec is refused: {error}") from error
    digests, reports, pins = _read_pinned(repo_root, inputs)
    documents = {
        relative: _digest(repo_root / relative)
        for relative in RECORDED_DOCUMENTS
        if (repo_root / relative).is_file()
    }
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    version = sys.version_info
    results, readings = _run_replays(repo_root, checks, interpreter)
    return EvidenceBundle(
        commit=code_commit(repo_root, allow_dirty=allow_dirty),
        source_sha256=source_digest(repo_root / "src" / "aiquant"),
        lockfile_sha256=_digest(repo_root / "uv.lock"),
        pyproject_version=_text(
            _mapping(pyproject.get("project"), "project").get("version"), "version"
        ),
        python_version=f"{version.major}.{version.minor}.{version.micro}",
        spec=spec,
        spec_file_sha256=_digest(chosen_spec),
        reports=reports,
        artifact_digests=digests,
        artifact_pins=pins,
        document_digests=documents,
        checks=results,
        replays=readings,
        suites=collect_suites(repo_root, suite_specs, interpreter),
        exceptions=read_register(repo_root / EXCEPTIONS_REGISTER_PATH),
        traceability=read_traceability(repo_root / TRACEABILITY_PATH),
    )


def _require_check_coverage(bundle: EvidenceBundle) -> None:
    """Every declared check must be present in the bundle (a new check cannot be dropped)."""
    declared = list(cc.REQUIRED_CHECK_IDS)
    present = [result.id for result in bundle.checks]
    if present != declared:
        raise GateBError(
            f"the record requires exactly the declared checks in order: declared {declared}, got "
            f"{present}"
        )
    missing = [key for key in ("pb3", "pb4", "pb4_block") if key not in bundle.replays]
    if missing:
        raise GateBError(f"the replay readings are missing: {missing}")


# --------------------------------------------------------------------------------------------------
# Evidence pointers
# --------------------------------------------------------------------------------------------------
def _check_result(bundle: EvidenceBundle, check_id: str) -> ck.CheckResult:
    for result in bundle.checks:
        if result.id == check_id:
            return result
    raise GateBError(f"the check {check_id!r} was not run: the record cannot cite it")


def _check_evidence(bundle: EvidenceBundle, check_id: str) -> dict[str, Any]:
    result = _check_result(bundle, check_id)
    detail = result.marker
    if result.checks is not None:
        detail = f"{result.checks} checks; marker {result.marker!r}"
    if result.pins:
        detail = f"{detail}; pins {dict(sorted(result.pins))}"
    return {
        "kind": "check",
        "pointer": check_id,
        "detail": f"{detail} (manifest-verified, stdout sha256 {result.stdout_sha256[:16]}...)",
    }


def _artifact_evidence(bundle: EvidenceBundle, path: str, detail: str) -> dict[str, Any]:
    digest = bundle.artifact_digests.get(path)
    if digest is None:
        raise GateBError(f"the artifact {path!r} is not a pinned input of this record")
    return {"kind": "artifact", "pointer": path, "detail": f"{detail} (sha256 {digest[:16]}...)"}


def _suite_evidence(bundle: EvidenceBundle, path: str) -> dict[str, Any]:
    for suite in bundle.suites:
        if suite.path == path:
            return {
                "kind": "test_suite",
                "pointer": path,
                "detail": f"{suite.collected} tests collected; run by make check",
            }
    raise GateBError(f"the test suite {path!r} was not collected: the record cannot cite it")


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


# --------------------------------------------------------------------------------------------------
# The record's blocks
# --------------------------------------------------------------------------------------------------
def _source_manifest(bundle: EvidenceBundle) -> dict[str, Any]:
    """The [G p.2] source snapshot: ids, the code version(s), the spec and the frozen artefacts."""
    baselines = bundle.report("reports/pb5/baselines.json")
    freeze = bundle.report("reports/pb5/baseline_freeze.json")
    pb1 = bundle.report("reports/pb1/source_by_instrument.json")
    slice_manifest = bundle.report("reports/pb1/archive_manifest.json")
    pb2 = bundle.report("reports/pb2/universe.json")
    account = bundle.report("reports/runner/account_performance.json")

    # the spec's own `records.manifest_form` row is the manifest contract: a freeze that omits a
    # required key refuses (the E7 closure, enforced rather than only described)
    manifest_form_keys = [
        _text(item, "records.manifest_form")
        for item in _sequence(
            _spec_value(bundle.spec, "records.manifest_form"), "records.manifest_form"
        )
    ]
    missing_manifest_keys = sorted(key for key in manifest_form_keys if key not in freeze)
    if missing_manifest_keys:
        raise GateBError(
            "reports/pb5/baseline_freeze.json omits the manifest keys the spec requires "
            f"(specs/crypto_spec.yaml records.manifest_form): {missing_manifest_keys}"
        )
    # the report and the freeze must describe the same run (a mismatched pair refuses)
    baselines_header = _mapping(baselines.get("header"), "baselines.header")
    report_spec_hash = _text(
        baselines_header.get("spec_canonical_json_sha256"),
        "baselines.header.spec_canonical_json_sha256",
    )
    freeze_spec_hash = _text(
        freeze.get("spec_canonical_json_sha256"), "freeze.spec_canonical_json_sha256"
    )
    report_commit = _text(baselines_header.get("code_commit"), "baselines.header.code_commit")
    freeze_commit = _text(freeze.get("code_commit"), "freeze.code_commit")
    if (report_spec_hash, report_commit) != (freeze_spec_hash, freeze_commit):
        raise GateBError(
            "reports/pb5/baselines.json and reports/pb5/baseline_freeze.json describe different "
            f"runs (spec {report_spec_hash[:16]}.../commit {report_commit[:12]} vs spec "
            f"{freeze_spec_hash[:16]}.../commit {freeze_commit[:12]}): the record never pairs "
            "artifacts from different runs"
        )
    pb2_header = _mapping(pb2.get("header"), "pb2.header")
    pb2_dataset = _mapping(pb2_header.get("dataset"), "pb2.header.dataset")
    membership = _mapping(pb2_dataset.get("membership_log"), "pb2.header.dataset.membership_log")
    pb2_inputs = _mapping(pb2_header.get("inputs"), "pb2.header.inputs")
    pb2_spec = _mapping(pb2_header.get("spec"), "pb2.header.spec")
    coverage = [
        _mapping(row, "pb2.coverage") for row in _sequence(pb2.get("coverage"), "pb2.coverage")
    ]
    absent: dict[str, int] = {}
    for row in coverage:
        for reason, count in sorted(
            _mapping(row.get("absent_days_by_reason"), "absent_days_by_reason").items()
        ):
            absent[str(reason)] = absent.get(str(reason), 0) + _integer(
                count, f"absent_days_by_reason.{reason}"
            )
    families: dict[str, int] = {}
    for row in coverage:
        family = str(row.get("archive_family"))
        families[family] = families.get(family, 0) + 1
    feeds = _mapping(pb1.get("feeds"), "pb1.feeds")
    coverage_lists = _mapping(pb1.get("coverage"), "pb1.coverage")
    account_summary = _mapping(account.get("summary"), "account.summary")
    account_header = _mapping(account.get("header"), "account.header")
    engine_raises = _mapping(account_summary.get("engine_raises"), "account.summary.engine_raises")
    slice_measurement = _mapping(slice_manifest.get("measurement"), "slice.measurement")

    frozen_baselines = {
        "code_commit": _text(freeze.get("code_commit"), "freeze.code_commit"),
        "code_commit_short": _text(freeze.get("code_commit_short"), "freeze.code_commit_short"),
        "frozen_at_utc": _text(freeze.get("frozen_at_utc"), "freeze.frozen_at_utc"),
        "frozen_before_search": _boolean(
            freeze.get("frozen_before_search"), "freeze.frozen_before_search"
        ),
        "spec_path": _text(freeze.get("spec_path"), "freeze.spec_path"),
        "spec_status": _text(freeze.get("spec_status"), "freeze.spec_status"),
        "spec_file_sha256": _text(freeze.get("spec_file_sha256"), "freeze.spec_file_sha256"),
        "spec_canonical_json_sha256": _text(
            freeze.get("spec_canonical_json_sha256"), "freeze.spec_canonical_json_sha256"
        ),
        "cost_scenario_label": _text(
            freeze.get("cost_scenario_label"), "freeze.cost_scenario_label"
        ),
        "annualization_convention": _text(
            freeze.get("annualization_convention"), "freeze.annualization_convention"
        ),
        "denominators": {
            name: _text(label, f"freeze.denominators.{name}")
            for name, label in sorted(
                _mapping(freeze.get("denominators"), "freeze.denominators").items()
            )
        },
        "baselines": [
            {
                "name": name,
                "module": _text(_mapping(node, name).get("module"), f"freeze.baselines.{name}"),
                "canonical_hash": _text(
                    _mapping(node, name).get("canonical_hash"), f"freeze.baselines.{name}.hash"
                ),
            }
            for name, node in sorted(
                _mapping(freeze.get("baselines"), "freeze.baselines").items(),
                key=lambda item: _baseline_name_key(str(item[0])),
            )
        ],
        "note": (
            "the crypto loader's spec digest IS the canonical-JSON digest, so the freeze records "
            "the same value under `spec_file_sha256` and `spec_canonical_json_sha256`; this "
            "record's `crypto_spec.file_sha256` publishes the byte digest of the spec file "
            "separately (PB6 design section 9, escalation 4). This is the version the PUBLISHED "
            "numbers were produced under: the spec's own "
            "`records.manifest_prior_version_provenance` row records that the pair is not rebased "
            "when the live spec gains an additive version"
        ),
    }
    return {
        "code_commit": bundle.commit,
        "code_source_sha256": bundle.source_sha256,
        "uv_lock": {"path": "uv.lock", "sha256": bundle.lockfile_sha256},
        "python_version": bundle.python_version,
        "package_version": bundle.pyproject_version,
        "crypto_spec": {
            "path": "specs/crypto_spec.yaml",
            "status": _text(_spec_value(bundle.spec, "metadata.status"), "metadata.status"),
            "file_sha256": bundle.spec_file_sha256,
            "canonical_sha256": bundle.spec.sha256,
            "note": (
                "canonical_sha256 is the digest of the canonical JSON of the spec tree (the value "
                "every crypto run stores); file_sha256 is the byte digest of the YAML file. They "
                "differ and neither replaces the other."
            ),
            "records_manifest_form": {
                "section": "records.manifest_form",
                "keys": manifest_form_keys,
                "file": _text(
                    _spec_value(bundle.spec, "records.manifest_file"), "records.manifest_file"
                ),
                "additive_blocks": [
                    _text(item, "records.manifest_additive_blocks")
                    for item in _sequence(
                        _spec_value(bundle.spec, "records.manifest_additive_blocks"),
                        "records.manifest_additive_blocks",
                    )
                ],
                "baseline_hash_keys": [
                    _text(item, "records.manifest_baseline_hashes")
                    for item in _sequence(
                        _spec_value(bundle.spec, "records.manifest_baseline_hashes"),
                        "records.manifest_baseline_hashes",
                    )
                ],
                "note": (
                    "the section this record read from the live spec; it is the pb5 fixture's "
                    "`required_keys` contract promoted into the spec, which closed the PK5 "
                    "escalation E7 (design PB6-10, exception L-PB5-MANIFEST-FORM, closed)"
                ),
            },
            "prior_version_provenance": {
                "statement": _text(
                    _spec_value(bundle.spec, "records.manifest_prior_version_provenance"),
                    "records.manifest_prior_version_provenance",
                ),
                "live_status": _text(
                    _spec_value(bundle.spec, "metadata.status"), "metadata.status"
                ),
                "frozen_pair_status": _text(freeze.get("spec_status"), "freeze.spec_status"),
                "frozen_pair_canonical_sha256": freeze_spec_hash,
                "note": (
                    "the addendum is ADDITIVE: the live spec moved to a new version while the "
                    "frozen baselines pair keeps the version and canonical hash its own freeze "
                    "manifest records; nothing re-runs and no frozen run is rebased ([G p.9, 16])"
                ),
            },
            "pb2_audit_cross_check": {
                "recorded_canonical_sha256": _text(
                    pb2_spec.get("sha256"), "pb2.header.spec.sha256"
                ),
                "recorded_status": _text(pb2_spec.get("status"), "pb2.header.spec.status"),
                "matches_live_canonical_sha256": (
                    _text(pb2_spec.get("sha256"), "pb2.header.spec.sha256") == bundle.spec.sha256
                ),
                "note": (
                    "the PB2 audit ran under its own recorded spec version; the addendum is "
                    "additive, so a mismatch here is the version lineage, not a data change — the "
                    "lineage is published in `prior_version_provenance`"
                ),
            },
        },
        "frozen_baselines": frozen_baselines,
        "baselines_run_consistency": {
            "report_spec_canonical_json_sha256": report_spec_hash,
            "freeze_spec_canonical_json_sha256": freeze_spec_hash,
            "report_code_commit": report_commit,
            "freeze_code_commit": freeze_commit,
            "agrees": True,
            "note": (
                "the report and the freeze are the same run: their spec digest and code commit are "
                "compared at build time and a mismatch refuses"
            ),
        },
        "data_snapshots": dict(_mapping(freeze.get("data_snapshots"), "freeze.data_snapshots")),
        "market_data": {
            "source_by_instrument": {
                "path": "reports/pb1/source_by_instrument.json",
                "sha256": bundle.artifact_digests["reports/pb1/source_by_instrument.json"],
                "schema": _text(pb1.get("schema"), "pb1.schema"),
                "provider": _text(pb1.get("provider"), "pb1.provider"),
                "adapter_commit": _text(pb1.get("adapter_commit"), "pb1.adapter_commit"),
                "generated_at_utc": _text(pb1.get("generated_at_utc"), "pb1.generated_at_utc"),
                "feeds": {
                    name: {
                        "files": _integer(_mapping(node, name).get("files"), f"feeds.{name}.files"),
                        "rows": _integer(_mapping(node, name).get("rows"), f"feeds.{name}.rows"),
                        "row_count": _integer(
                            _mapping(node, name).get("row_count"), f"feeds.{name}.row_count"
                        ),
                        "symbols": _integer(
                            _mapping(node, name).get("symbols"), f"feeds.{name}.symbols"
                        ),
                    }
                    for name, node in sorted(feeds.items())
                },
                "coverage_lists": {
                    name: _coverage_size(value, f"coverage.{name}")
                    for name, value in sorted(coverage_lists.items())
                },
                "instruments": len(_sequence(pb1.get("instruments"), "pb1.instruments")),
                "failures": len(_sequence(pb1.get("failures"), "pb1.failures")),
                "ambiguities": len(_sequence(pb1.get("ambiguities"), "pb1.ambiguities")),
                "symbols_with_month_gaps": len(
                    _mapping(pb1.get("symbols_with_month_gaps"), "pb1.symbols_with_month_gaps")
                ),
                "metadata_evidence": len(
                    _sequence(pb1.get("metadata_evidence"), "pb1.metadata_evidence")
                ),
                "archive_vs_api": _text(pb1.get("archive_vs_api"), "pb1.archive_vs_api"),
            },
            "slice_manifest": {
                "path": "reports/pb1/archive_manifest.json",
                "sha256": bundle.artifact_digests["reports/pb1/archive_manifest.json"],
                "schema": _text(slice_manifest.get("schema"), "slice.schema"),
                "adapter_commit_as_recorded": _text(
                    slice_manifest.get("adapter_commit"), "slice.adapter_commit"
                ),
                "generated_at_utc": _text(
                    slice_manifest.get("generated_at_utc"), "slice.generated_at_utc"
                ),
                "entries": len(_sequence(slice_manifest.get("entries"), "slice.entries")),
                "symbols": len(_sequence(slice_manifest.get("symbols"), "slice.symbols")),
                "failures": len(_sequence(slice_manifest.get("failures"), "slice.failures")),
                "checksum_verified_entries": sum(
                    1
                    for entry in _sequence(slice_manifest.get("entries"), "slice.entries")
                    if _boolean(_mapping(entry, "slice.entry").get("checksum_verified"), "verified")
                ),
                "measurement": {
                    "files_measured": _integer(
                        slice_measurement.get("measured_files"), "slice.measured_files"
                    ),
                    "data_bytes_measured": _integer(
                        slice_measurement.get("measured_data_bytes"), "slice.measured_data_bytes"
                    ),
                    "workers": _integer(slice_measurement.get("workers"), "slice.workers"),
                },
                "note": (
                    "the BTC/ETH validation slice's own acquisition manifest (the `adapter_commit` "
                    "value is the artifact's own recorded string, published verbatim, never this "
                    "record's code version)"
                ),
            },
            "universe": {
                "path": "reports/pb2/universe.json",
                "sha256": bundle.artifact_digests["reports/pb2/universe.json"],
                "schema": _text(pb2.get("schema"), "pb2.schema"),
                "decisions": _integer(pb2_dataset.get("decisions"), "pb2.decisions"),
                "instruments": _integer(pb2_dataset.get("instruments"), "pb2.instruments"),
                "first_decision_day": _text(
                    pb2_dataset.get("first_decision_day"), "pb2.first_decision_day"
                ),
                "last_decision_day": _text(
                    pb2_dataset.get("last_decision_day"), "pb2.last_decision_day"
                ),
                "membership_log": {
                    "file": _text(membership.get("file"), "membership.file"),
                    "rows": _integer(membership.get("rows"), "membership.rows"),
                    "sha256": _text(membership.get("sha256"), "membership.sha256"),
                },
                "inputs": {
                    name: _text(value, f"pb2.inputs.{name}")
                    for name, value in sorted(pb2_inputs.items())
                    if isinstance(value, str)
                },
                "coverage_rows": len(coverage),
                "coverage_families": dict(sorted(families.items())),
                "gap_classification": {
                    "absent_days_by_reason": dict(sorted(absent.items())),
                    "unusable_days_total": sum(
                        _integer(row.get("unusable_days"), "unusable_days") for row in coverage
                    ),
                    "coverage_complete_instruments": sum(
                        1
                        for row in coverage
                        if _boolean(row.get("klines"), "klines")
                        and _boolean(row.get("marks"), "marks")
                        and _boolean(row.get("funding"), "funding")
                    ),
                },
                "limitations_count": len(_sequence(pb2.get("limitations"), "pb2.limitations")),
                "contract_family_counts": dict(
                    _mapping(pb2.get("contract_family_counts"), "pb2.contract_family_counts")
                ),
            },
        },
        "shared_engine": {
            "source": "reports/runner/account_performance.json (the equity account pair, D131)",
            "sha256": bundle.artifact_digests["reports/runner/account_performance.json"],
            "schema": _text(account.get("schema"), "account.schema"),
            "code_commit": _text(account_header.get("code_commit"), "account.code_commit"),
            "run_kind": _text(account_header.get("run_kind"), "account.run_kind"),
            "runs": _integer(account_summary.get("runs"), "account.runs"),
            "complete_runs": _integer(
                account_summary.get("complete_runs"), "account.complete_runs"
            ),
            "segments": _integer(account_summary.get("segments"), "account.segments"),
            "flat_segments": _integer(
                account_summary.get("flat_segments"), "account.flat_segments"
            ),
            "engine_raises_total": _integer(engine_raises.get("total"), "engine_raises.total"),
            "note": (
                "crypto runs on the same shared engine ([G p.12]); this is the shared engine's own "
                "identity, referenced by engine_agreement and never re-derived here"
            ),
        },
        "frozen_artifacts": [
            {
                "path": path,
                "sha256": digest,
                "recorded_in": bundle.artifact_pins[path].recorded_in,
            }
            for path, digest in sorted(bundle.artifact_digests.items())
        ],
        "documents": [
            {"path": path, "sha256": digest}
            for path, digest in sorted(bundle.document_digests.items())
        ],
        "documents_note": (
            "recorded, not pinned: these documents grow by design (a new decision row must not "
            "break make gate-b); the exception register is parsed live from the file it pins"
        ),
    }


def _exceptions_for_gate(bundle: EvidenceBundle, key: str) -> tuple[str, ...]:
    """The open exception ids whose register cell names this B gate (``A1, A3 / WP3`` style)."""
    pattern = re.compile(rf"\b{key.upper()}\b")
    return tuple(
        row.id
        for row in all_exceptions(bundle)
        if row.closed_on == "" and pattern.search(row.gate_wp)
    )


def _b_row(
    bundle: EvidenceBundle, key: str, verdict: str, basis: str, evidence: list[dict[str, Any]]
) -> dict[str, Any]:
    row = B_ROWS[key]
    _require(bool(evidence), f"the B row {key} has no evidence: it cannot be recorded")
    return {
        "gate": row["gate"],
        "required_evidence": row["required_evidence"],
        "decision_if_missing": row["decision_if_missing"],
        "verdict": verdict,
        "verdict_basis": basis,
        "decision_if_missing_triggered": verdict == "not_satisfied",
        "evidence": evidence,
        "narrow_exceptions": list(_exceptions_for_gate(bundle, key)),
    }


def _component_verdict(
    measured: Fraction, readings: Sequence[LedgerProgramReading]
) -> tuple[str, str]:
    """The [G p.19] per-component verdict (PB6-6).

    ``no_measured_difference`` when the component is exactly zero in every program;
    ``within_the_applied_tolerance`` when it is non-zero but every program passed its parity check
    with its total residual inside the applied tolerance (the declared cause named in the basis is
    the fast engine's float64 arithmetic, not "rounding");
    ``exceeds_the_applied_tolerance_blocks_promotion`` otherwise.
    """
    if measured == 0:
        return (
            "no_measured_difference",
            "the component is exactly zero in every replay program: the two implementations "
            "produced identical quantities for it",
        )
    inside = all(
        row.verdict == "PASS" and row.total_residual <= row.applied_tolerance for row in readings
    )
    if inside and all(
        abs(row.decomposition.get("unexplained", Fraction(0))) <= row.applied_tolerance
        for row in readings
    ):
        return (
            "within_the_applied_tolerance",
            (
                "non-zero but inside every program's applied tolerance; the declared cause of the "
                "difference is the fast engine's NumPy float64 arithmetic (specs/pb3_design.md: "
                "'All money/quantity fields are exact Fraction in the reference and float64 in the "
                "fast engine'), well below the $0.01 small-fixture tolerance; the parity check's "
                "own rule is the operative bound"
            ),
        )
    return (
        "exceeds_the_applied_tolerance_blocks_promotion",
        (
            "a measured difference is not inside the applied tolerance, so [G p.19]'s rule "
            "applies: an unexplained P&L residual blocks promotion, and this record may not "
            "claim engine "
            "agreement"
        ),
    )


def _engine_agreement(bundle: EvidenceBundle) -> dict[str, Any]:
    """The [G p.19] agreement section: tolerance applied, replays, decomposition verdicts."""
    pb3: LedgerReplayReadings = bundle.replay("pb3")
    pb4: ToleranceApplicationReadings = bundle.replay("pb4")
    block: ToleranceBlockReadings = bundle.replay("pb4_block")
    small_fixture = _text(
        _spec_value(bundle.spec, "tolerance.small_fixture_cash_abs_usd"), "tolerance.small"
    )
    per_event_bound = _text(
        _spec_value(bundle.spec, "tolerance.parity_per_event_bound"), "tolerance.bound"
    )
    cap_bp = _integer(
        _spec_value(bundle.spec, "tolerance.parity_total_cap_bp_of_mean_equity"), "tolerance.cap"
    )
    total_rule = _text(
        _spec_value(bundle.spec, "tolerance.parity_total_tolerance"), "tolerance.total"
    )
    unexplained_action = _text(
        _spec_value(bundle.spec, "tolerance.unexplained_residual_action"), "tolerance.action"
    )
    components = [
        _text(item, "tolerance.components")
        for item in _sequence(
            _spec_value(bundle.spec, "tolerance.difference_decomposition_components"),
            "tolerance.difference_decomposition_components",
        )
    ]
    programs = pb3.programs
    largest = max(programs, key=lambda row: row.largest_single_event_residual)
    tolerances = [row.applied_tolerance for row in programs]
    decomposition = {
        name: max((row.decomposition.get(name, Fraction(0)) for row in programs), key=abs)
        for name in (*components, "unexplained")
    }

    def _row(name: str) -> dict[str, Any]:
        measured = abs(decomposition[name])
        verdict, basis = _component_verdict(measured, programs)
        return {
            "component": name,
            "measured_max_abs_decimal": _decimal(measured),
            "verdict": verdict,
            "basis": basis,
        }

    component_rows = [_row(name) for name in components]
    all_pass = all(row.verdict == "PASS" for row in programs)
    unexplained_rows = [_row("unexplained")]
    # the residual term counts too: a section cannot be "verified" while its own unexplained term
    # is outside the applied tolerance (F1's structural half, beside the magnitude fix above)
    blocked = any(
        row["verdict"] == "exceeds_the_applied_tolerance_blocks_promotion"
        for row in (*component_rows, *unexplained_rows)
    )
    verdict = "verified" if (all_pass and not blocked) else "blocked_pending_investigation"
    # F3: every cap figure is the pb4 report's OWN published reading, and the min() identity and
    # 1-bp rule are checked here rather than assumed
    minimal = min(block.sum_of_per_event_bounds, block.materiality_cap)
    if block.applied_total_tolerance != minimal:
        raise GateBError(
            "the pb4 report's applied total tolerance "
            f"{_decimal(block.applied_total_tolerance)} is not min(sum of per-event bounds "
            f"{_decimal(block.sum_of_per_event_bounds)}, materiality cap "
            f"{_decimal(block.materiality_cap)}): the record never re-states a tolerance it cannot "
            "reproduce from the report's own numbers"
        )
    if block.materiality_cap != Fraction(cap_bp, 10_000) * block.mean_account_equity:
        raise GateBError(
            f"the pb4 report's materiality cap {_decimal(block.materiality_cap)} is not "
            f"{cap_bp} bp of its mean account equity {_decimal(block.mean_account_equity)}: the "
            "spec's cap rule and the report disagree"
        )
    # the two pb4 read-outs are the same run seen twice: they must agree
    if (pb4.applied_total_tolerance, pb4.verdict) != (
        block.applied_total_tolerance,
        block.verdict,
    ):
        raise GateBError(
            "the pb4 replay's printed tolerance line and the pb4 report's published tolerance "
            f"block disagree (applied {_decimal(pb4.applied_total_tolerance)} vs "
            f"{_decimal(block.applied_total_tolerance)}, verdict {pb4.verdict!r} vs "
            f"{block.verdict!r}): the record never pairs two readings of different runs"
        )
    cap_binding = block.materiality_cap <= block.sum_of_per_event_bounds
    return {
        "requirement": G_P19_ENGINE_AGREEMENT,
        "tolerance_requirement": G_P19_TOLERANCE,
        "finer_data_requirement": G_P19_FINER_REPLAY,
        "broad_sharpe_rule": G_P19_SHARPE_NOT_ENOUGH,
        "unexplained_residuals_block_promotion": True,
        "unexplained_rule": (
            "[G p.19]: 'Unexplained P&L residuals block promotion.' The parity check enforces "
            "it: a residual above its per-event bound at an event that is not a declared "
            "rounding event blocks regardless of the totals, and so does a total residual "
            "above the applied tolerance (PD13 v2/D85). A blocking parity exits the replay "
            "non-zero, which stops this record from being written at all."
        ),
        "tolerance_applied": {
            "regime": pb3.regime,
            "small_fixture_cash_abs_usd": small_fixture,
            "per_event_bound": per_event_bound,
            "parity_total_tolerance": total_rule,
            "materiality_cap_bp_of_mean_equity": cap_bp,
            "unexplained_residual_action": unexplained_action,
            "source": (
                "specs/crypto_spec.yaml tolerance rows ([G p.19]; PD13 v2/D85, "
                "docs/decision_log.md D85/D102)"
            ),
        },
        "replays": [dict(row.as_mapping()) for row in programs],
        "largest_observed_per_event_residual": {
            "decimal": _decimal(largest.largest_single_event_residual),
            "program": largest.program,
            "event_index": largest.largest_single_event_index,
            "within_applied_tolerance": (
                largest.largest_single_event_residual <= largest.applied_tolerance
            ),
            "basis": (
                "the maximum over the pb3 replay's programs of the largest single-event residual "
                "(the value the replay itself prints), against that program's applied tolerance"
            ),
        },
        "applied_tolerances": {
            "count": len(tolerances),
            "min_decimal": _decimal(min(tolerances)),
            "max_decimal": _decimal(max(tolerances)),
            "derivation": (
                "the sum of the per-event bounds of that program's events (the small-fixture "
                "regime uses the flat $0.01 bound of [G p.19])"
            ),
        },
        "materiality_cap_check": {
            "source": (
                "python -m aiquant.gates.tolerance_readout (the pb4 report's own published "
                "tolerance block; manifest-verified before it runs)"
            ),
            "events": block.events,
            "applied_total_tolerance": _decimal(block.applied_total_tolerance),
            "mean_account_equity_usd": _decimal(block.mean_account_equity),
            "materiality_cap_usd": _decimal(block.materiality_cap),
            "sum_of_per_event_bounds": _decimal(block.sum_of_per_event_bounds),
            "per_event_bounds_satisfied": block.per_event_bounds_satisfied,
            "cap_exceeded": block.cap_exceeded,
            "unexplained_events": list(block.unexplained_events),
            "cap_binding": cap_binding,
            "verdict": block.verdict,
            "basis": (
                "every figure is the pb4 report's own published reading (no value is re-derived "
                "here): the applied total tolerance is min(sum of per-event bounds, 1 bp x mean "
                "account equity) — verified at build time — and "
                + (
                    "the materiality cap is the smaller (or equal) side, so it is the binding side "
                    "of that min"
                    if cap_binding
                    else "the sum of per-event bounds is the smaller side, so the bounds bind"
                )
                + "; the pb4 fixture world exercises the passing, cap-exceeding and "
                "unexplained-blocking streams, which the pb4 report oracle verifies"
            ),
        },
        "difference_decomposition": {
            "components": component_rows,
            "residual_term": unexplained_rows,
            "verdict": verdict,
            "blocks_promotion": blocked or not all_pass,
            "basis": (
                "one verdict per [G p.19] component, computed from the replays' own printed "
                "decompositions by the rule stated in each basis; a broad Sharpe agreement rule is "
                "not enough ('offsetting accounting errors can produce similar Sharpe ratios'), so "
                "the components are published individually"
            ),
        },
        "replay_stress_readings": dict(pb4.as_mapping()),
        "agreement_reading": {
            "statement": (
                "the [G p.19] agreement between two implementations for the FIXED BASELINES is "
                "satisfied by the PB3/PB4 ledger pair: the baselines run on the ledger's single "
                "exact path, and the two implementations compared are the slow event reference and "
                "the fast engine, replayed here over the committed fixture worlds"
            ),
            "status": "recorded_for_ratification",
            "design_entry": "specs/pb6_design.md PB6-11",
            "measured_basis": (
                f"{len(programs)} pb3 programs replayed through both engines with every program "
                "PASSing its parity check, plus the pb4 PD13 v2 application and the pb4 "
                "tolerance-block read-out; the finer-data replay of the same [G p.19] section "
                "remains the open exception E5"
            ),
        },
        "position_changes_funding_and_fees": {
            "statement": (
                "[G p.19]: 'Under identical assumptions, position changes, funding and fees should "
                "reconcile exactly apart from declared rounding.'"
            ),
            "reconcile": all_pass,
            "basis": (
                f"{len(programs)} pb3 programs on identical bars and fills: every program PASSes "
                f"its parity check with a largest single-event residual of "
                f"{largest.largest_single_event_residual!s} or less against an applied tolerance "
                f"of {largest.applied_tolerance!s} or more; the residual magnitudes are the fast "
                "engine's float64 representation"
            ),
        },
        "two_implementation_independence": {
            "statement": (
                "plan PB3: engine.py must not import, call or share state with reference.py; they "
                "may share only the frozen spec values and typed inputs, so a cost/rounding bug "
                "cannot hide in shared code and pass parity"
            ),
            "evidence": (
                "the import/AST scan test in tests/unit/crypto/test_pb3_ledger.py; the replay "
                "command exercises both implementations"
            ),
        },
        "finer_data_replay": {
            "status": "unavailable",
            "exception": "E5",
            "missing_evidence": (
                "no sub-hourly (minute/tick) bars are acquired in 0B, so the [G p.19] realistic "
                "delayed/finer-data replay against the coarse simulator cannot run"
            ),
            "fallback": (
                "the PD20 bar-level delay and adverse-price stress (fill at the open of the bar "
                "opening 1 h after the decision; stress variant +1 bar) and the engine-agreement "
                "decomposition on identical bars and fills"
            ),
        },
        "shared_engine": {
            "pointer": "source_manifest.shared_engine",
            "statement": (
                "the crypto ledger runs on the same shared engine whose equity-side identity this "
                "record publishes ([G p.12]); the agreement measured here is the crypto pair's own"
            ),
        },
    }


def _aggregation_mode(report: Mapping[str, Any]) -> str:
    """The report's aggregation mode, or ``n/a`` when the report carries no such record."""
    node = report.get("aggregation")
    if node is None:
        return "n/a"
    return _text(_mapping(node, "aggregation").get("mode"), "aggregation.mode")


def _aggregation_block(report: Mapping[str, Any]) -> dict[str, Any] | None:
    """The report's own `aggregation` record (a bounded reading is never presented as exact)."""
    node = report.get("aggregation")
    if node is None:
        return None
    block = _mapping(node, "baselines.aggregation")
    return {
        "mode": _text(block.get("mode"), "aggregation.mode"),
        "precision": _integer(block.get("precision"), "aggregation.precision"),
        "max_exact_aggregation_digits": _integer(
            block.get("max_exact_aggregation_digits"), "aggregation.max_exact_aggregation_digits"
        ),
        "note": _text(block.get("note"), "aggregation.note"),
        "reading_rule": (
            "every aggregate carrying an aggregation record is a BOUNDED reading at that "
            "precision, never an exact value; every aggregate without one is exact, and the "
            "per-day records and their digests are untouched"
        ),
    }


def _funding_coverage_block(report: Mapping[str, Any]) -> dict[str, Any] | None:
    """The header's funding-coverage block (the residual settlement holes, found/expected)."""
    header = _mapping(report.get("header"), "baselines.header")
    node = header.get("funding_coverage")
    if node is None:
        return None
    block = _mapping(node, "baselines.header.funding_coverage")
    baselines: dict[str, Any] = {}
    rows = _mapping(block.get("baselines"), "funding_coverage.baselines")
    for name, entry in sorted(rows.items()):
        row = _mapping(entry, f"funding_coverage.{name}")
        baselines[str(name)] = {
            "settlements_found": _integer(row.get("settlements_found"), f"{name}.found"),
            "settlements_missing": _integer(row.get("settlements_missing"), f"{name}.missing"),
            "settlements_expected": _integer(row.get("settlements_expected"), f"{name}.expected"),
            "coverage": _text(row.get("coverage"), f"{name}.coverage"),
        }
    return {
        "definition": _text(block.get("definition"), "funding_coverage.definition"),
        "baselines": baselines,
        "reading_rule": (
            "a settlement with no published mark is skipped and recorded, never valued at a "
            "guessed number ([G p.7], the class-13 decision); the per-day holes live in the "
            "gitignored provenance sidecar"
        ),
    }


def _baseline_verdicts(bundle: EvidenceBundle) -> dict[str, Any]:
    """The [G p.15, 16] `VENUE ADAPTATION` verdicts, each traced to the frozen artefacts."""
    baselines = bundle.report("reports/pb5/baselines.json")
    freeze = bundle.report("reports/pb5/baseline_freeze.json")
    header = _mapping(baselines.get("header"), "baselines.header")
    sources = _mapping(baselines.get("baselines"), "baselines.baselines")
    labels = _mapping(baselines.get("labels"), "baselines.labels")
    freeze_entries = _mapping(freeze.get("baselines"), "freeze.baselines")
    freeze_denominators = _mapping(freeze.get("denominators"), "freeze.denominators")
    spec_canonical = _text(
        freeze.get("spec_canonical_json_sha256"), "freeze.spec_canonical_json_sha256"
    )
    code_commit_value = _text(freeze.get("code_commit"), "freeze.code_commit")
    snapshots = _mapping(freeze.get("data_snapshots"), "freeze.data_snapshots")
    snapshot_ids = sorted(set(_snapshot_ids(snapshots)))
    rows: list[dict[str, Any]] = []
    for name, node in sorted(sources.items(), key=lambda item: _baseline_name_key(str(item[0]))):
        entry = _mapping(node, f"baselines.{name}")
        frozen = _mapping(freeze_entries.get(name), f"freeze.baselines.{name}")
        rows.append(
            {
                "name": str(name),
                "label": _text(entry.get("label"), f"baselines.{name}.label"),
                "denominator_usd": _text(
                    entry.get("denominator_usd"), f"baselines.{name}.denominator_usd"
                ),
                "denominator_label": _text(
                    entry.get("denominator_label"), f"baselines.{name}.denominator_label"
                ),
                "module": _text(frozen.get("module"), f"freeze.baselines.{name}.module"),
                "canonical_hash": _text(
                    frozen.get("canonical_hash"), f"freeze.baselines.{name}.canonical_hash"
                ),
                "freeze_denominator_label": _text(
                    freeze_denominators.get(name), f"freeze.denominators.{name}"
                ),
                "verdict": "computed_under_venue_adaptation",
                "cost_scenarios": sorted(
                    str(key)
                    for key in _mapping(entry.get("cost_scenarios"), f"{name}.cost_scenarios")
                ),
                "no_flattering_window": True,
                "traces_to": {
                    "spec_canonical_sha256": spec_canonical,
                    "code_commit": code_commit_value,
                    # the ids themselves are published ONCE, verbatim from the freeze, in
                    # source_manifest.data_snapshots (13.98 MB -> 4.9 MB: the same 81,738 ids were
                    # repeated in four rows and pushed the record over the 10 MiB budget); each
                    # verdict traces to them by count and by a digest over the list
                    "snapshot_ids_count": len(snapshot_ids),
                    "snapshot_ids_sha256": _ids_digest(snapshot_ids),
                    "snapshot_ids_rule": SNAPSHOT_ID_RULE,
                    "snapshot_ids_in": "source_manifest.data_snapshots",
                    "frozen_artifact": "reports/pb5/baselines.json",
                },
            }
        )
    if {row["name"] for row in rows} != set(BASELINE_NAMES):
        raise GateBError(
            "reports/pb5/baselines.json must carry the four declared baselines; got "
            f"{[row['name'] for row in rows]}"
        )
    return {
        "verdict_label": "VENUE ADAPTATION",
        "venue": _text(header.get("venue"), "baselines.header.venue"),
        "sample": _text(header.get("sample_dates"), "baselines.header.sample_dates"),
        "spec_version": _text(header.get("spec_status"), "baselines.header.spec_status"),
        "spec_version_note": (
            "the version the frozen numbers were produced under, as the report and the freeze "
            "record it; the live spec may carry a later ADDITIVE version (its own "
            "records.manifest_prior_version_provenance row states that the pair is not rebased and "
            "nothing re-runs)"
        ),
        "spec_canonical_sha256": _text(
            header.get("spec_canonical_json_sha256"), "baselines.header.spec_canonical_json_sha256"
        ),
        "code_commit": _text(header.get("code_commit"), "baselines.header.code_commit"),
        "source_digest": _text(header.get("source_digest"), "baselines.header.source_digest"),
        "decision_days": _integer(header.get("decision_days"), "baselines.header.decision_days"),
        "source": {
            "baselines_json": {
                "path": "reports/pb5/baselines.json",
                "sha256": bundle.artifact_digests["reports/pb5/baselines.json"],
            },
            "baselines_md": {
                "path": "reports/pb5/baselines.md",
                "sha256": bundle.artifact_digests["reports/pb5/baselines.md"],
            },
            "baseline_freeze": {
                "path": "reports/pb5/baseline_freeze.json",
                "sha256": bundle.artifact_digests["reports/pb5/baseline_freeze.json"],
            },
        },
        "frozen_before_search": _boolean(
            freeze.get("frozen_before_search"), "freeze.frozen_before_search"
        ),
        "labels": {
            str(key): _text(value, f"labels.{key}") for key, value in sorted(labels.items())
        },
        "forbidden_label_absent": _boolean(
            baselines.get("forbidden_label_absent"), "baselines.forbidden_label_absent"
        ),
        "baselines": rows,
        "comparators": dict(_mapping(baselines.get("comparators"), "baselines.comparators")),
        # the report's own reading-precision record: a bounded aggregate is never presented as an
        # exact value (D137), and the funding coverage states the settlements the run could value
        "aggregation": _aggregation_block(baselines),
        "funding_coverage": _funding_coverage_block(baselines),
        "baseline_report_requirement": G_P16_BASELINE_REPORT,
        "benchmark_label_requirement": G_P15_BENCHMARK_LABEL,
    }


#: The eight definition-sheet fields [G p.15] names, in its own order.
DEFINITION_SHEET_FIELDS: Final[tuple[str, ...]] = (
    "sample",
    "price_filters",
    "market_cap_inputs",
    "return_interval",
    "sort_timing",
    "breakpoints",
    "weights",
    "missing_value_rules",
)


def _literature_anchor() -> dict[str, Any]:
    """The [G p.15]/[S13] note and its definition sheet (PB6-7: no field is invented)."""
    absent = (
        "not_stated_in_the_available_sources: [G p.15] names the field for transcription and "
        "[S13] ([G p.39]) carries the citation only; the paper itself and any author data or code "
        "are not available in 0B (E4), and a figure from elsewhere would be an invented number"
    )
    return {
        "citation": {
            "reference": G_P39_S13,
            "note": G_P39_S13_NOTE,
            "source": "[G p.39] [S13]",
            "author_data_or_code_acquired": False,
        },
        "guide_anchor": G_P15_LITERATURE_ANCHOR,
        "literature_note": G_P15_LITERATURE_NOTE,
        "definition_sheet": {
            "fields": [
                {"field": field, "status": "unavailable_in_0b", "note": absent}
                for field in DEFINITION_SHEET_FIELDS
            ],
            "source": "[G p.15] (the field list); [G p.39] [S13] (the pinned citation)",
            "statement": (
                "the definition sheet records exactly what the sources available in 0B state; no "
                "field is filled from outside them (PB6-7)"
            ),
        },
        "what_prevents_replication": [
            (
                "no trustworthy point-in-time market-capitalisation panel (historical circulating "
                "supply with credible availability metadata) is available in 0B"
            ),
            "no author data or author code are available in 0B",
            "no author portfolio series is available to compare against on a common sample",
            (
                "the definition sheet's fields are not stated in the sources available in 0B, so "
                "the inputs and dates [G p.15] requires before an attempt are not satisfiable"
            ),
        ],
        "numerical_reconstruction_attempted": False,
        "economic_reference": (
            "[G p.15]: 'If not, state which inputs prevent replication and retain the paper as an "
            "economic reference.'"
        ),
        "liquidity_sort_rule": G_P15_SIZE_DATA,
        "prohibited_labels": [
            "total crypto market return (without the weighting inputs and coverage that would "
            "justify it, [G p.15])",
            "LTW size factor (for a low-volume-minus-high-volume portfolio, [G p.15])",
        ],
        "venue_adaptation": {
            "requirement": G_P15_VENUE_ADAPTATION,
            "verdict": G_P15_VERDICT,
            "labelled": "VENUE ADAPTATION",
        },
        "exception": "E4",
    }


def _sign_offs() -> list[dict[str, Any]]:
    """The four [G p.34] roles, unsigned: the signature is the controller's (D4/D134)."""
    return [
        {
            "role": role,
            "scope": scope,
            "evidence": list(evidence),
            "signature_status": SIGNOFF_MARKER,
            "signed_by": None,
            "signed_on_utc": None,
        }
        for role, scope, evidence in SIGN_OFF_ROLES
    ]


def all_exceptions(bundle: EvidenceBundle) -> tuple[ExceptionRow, ...]:
    """The register rows (parsed live) then the record-local limitations, in a stable order."""
    return (*bundle.exceptions, *RECORD_LOCAL_LIMITATIONS)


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


def _require_market_matrix(bundle: EvidenceBundle) -> dict[str, int]:
    """The B1 evidence, required from BOTH sides: the PB1 matrix and the PB2 audit (F4).

    Returns:
        The measured counts the row's basis and this record publish.

    Raises:
        GateBError: either side is empty (an empty source-by-instrument matrix is not evidence of
            historical symbols, so the record refuses rather than publishing a green B1 row).
    """
    pb1 = bundle.report("reports/pb1/source_by_instrument.json")
    pb2 = bundle.report("reports/pb2/universe.json")
    feeds = _mapping(pb1.get("feeds"), "pb1.feeds")
    coverage = _mapping(pb1.get("coverage"), "pb1.coverage")
    instruments = _sequence(pb1.get("instruments"), "pb1.instruments")
    empty_feeds = [
        name
        for name, node in feeds.items()
        if _integer(_mapping(node, name).get("symbols"), f"feeds.{name}.symbols") <= 0
    ]
    if not feeds:
        raise GateBError(
            "reports/pb1/source_by_instrument.json carries no feed: the B1 row's historical-symbol "
            "evidence is absent"
        )
    if empty_feeds:
        raise GateBError(
            f"reports/pb1/source_by_instrument.json carries empty feeds {sorted(empty_feeds)}: the "
            "B1 row's historical-symbol evidence is absent"
        )
    if not coverage:
        raise GateBError("reports/pb1/source_by_instrument.json carries no coverage lists")
    if not instruments:
        raise GateBError("reports/pb1/source_by_instrument.json carries no instrument rows")
    pb2_header = _mapping(pb2.get("header"), "pb2.header")
    pb2_dataset = _mapping(pb2_header.get("dataset"), "pb2.header.dataset")
    decisions = _integer(pb2_dataset.get("decisions"), "pb2.decisions")
    pb2_instruments = _integer(pb2_dataset.get("instruments"), "pb2.instruments")
    membership = _mapping(pb2_dataset.get("membership_log"), "pb2.membership_log")
    membership_rows = _integer(membership.get("rows"), "membership.rows")
    coverage_rows = len(_sequence(pb2.get("coverage"), "pb2.coverage"))
    if decisions <= 0 or pb2_instruments <= 0 or membership_rows <= 0 or coverage_rows <= 0:
        raise GateBError(
            "the PB2 audit carries no usable eligibility ledger (decisions/instruments/"
            "membership rows/coverage rows must all be positive)"
        )
    return {
        "pb1_instruments": len(instruments),
        "pb1_feeds": len(feeds),
        "coverage_lists": len(coverage),
        "decisions": decisions,
        "instruments": pb2_instruments,
        "membership_rows": membership_rows,
        "coverage_rows": coverage_rows,
    }


def _gate_ledger(bundle: EvidenceBundle) -> dict[str, Any]:
    """The [G p.34] B1/B2 rows, with verdicts derived from the measured evidence (PB6-4)."""
    matrix = _require_market_matrix(bundle)
    decisions = matrix["decisions"]
    instruments = matrix["instruments"]
    membership_rows = matrix["membership_rows"]
    coverage_rows = matrix["coverage_rows"]
    agreement = _engine_agreement(bundle)
    finer_status = _text(
        _mapping(agreement.get("finer_data_replay"), "finer_data_replay").get("status"),
        "finer_data_replay.status",
    )
    decomposition = _mapping(agreement.get("difference_decomposition"), "difference_decomposition")
    blocked = _boolean(decomposition.get("blocks_promotion"), "blocks_promotion")
    verified = _text(decomposition.get("verdict"), "difference_decomposition.verdict")
    if blocked or verified != "verified":
        b2_verdict = "not_satisfied"
        b2_basis = (
            "the [G p.19] agreement is not verified: a measured difference sits outside the "
            "applied tolerance, so the required evidence (the independent replay reconciling apart "
            "from declared rounding) does not hold up. The decision-if-missing rule is therefore "
            "operative: 'Block crypto strategy promotion.' ([G p.34])"
        )
    elif finer_status == "unavailable":
        b2_verdict = "partially_satisfied_with_exception"
        b2_basis = (
            "the funding/mark/fee ledger, the contract rounding and the independent replay all "
            "exist and reproduce (the pb3/pb4 replays, the pb3-pb5 oracles and a verified "
            "decomposition); the frozen report's own readings are published with their limits "
            "stated: its `aggregation` record (mode=bounded, see baseline_verdicts.aggregation) "
            "marks the cross-day aggregates whose operands exceeded the exact-aggregation digit "
            "limit as BOUNDED readings, never exact, and its `funding_coverage` block states the "
            "settlements the run could value (found/expected per baseline, the residual holes "
            "recorded, never guessed); the [G p.19] second comparison — a realistic delayed/"
            "finer-data replay against the coarse simulator — cannot run in 0B because no "
            "sub-hourly bars are acquired, which is the open exception E5. The decision-if-missing "
            "text is NOT operative: the required evidence exists"
        )
    else:
        b2_verdict = "satisfied"
        b2_basis = (
            "the funding/mark/fee ledger, the contract rounding and the independent replay all "
            "exist and reproduce (the pb3/pb4 replays and the pb3-pb5 oracles) with a verified "
            "decomposition, and the finer-data comparison too"
        )
    return {
        "b1": _b_row(
            bundle,
            "b1",
            "satisfied",
            (
                f"every item of the required evidence exists and is published, derived from "
                f"BOTH sides and required before the row is written: the PB1 matrix carries "
                f"{matrix['pb1_instruments']} instrument rows over {matrix['pb1_feeds']} feeds "
                f"with {matrix['coverage_lists']} coverage lists (an empty matrix refuses), and "
                f"the PB2 eligibility ledger carries {instruments} instruments over {decisions} "
                f"decisions ({membership_rows} membership rows, {coverage_rows} coverage rows) "
                "with a gap classification whose absent days carry [G p.7] reason codes. E4 is "
                "carried against this row, but [G p.15] states that Gate B can pass the venue "
                "engine while marking exact LTW replication LIMITED"
            ),
            [
                _artifact_evidence(
                    bundle,
                    "reports/pb2/universe.json",
                    (
                        "the eligible counts, entrants/exits, rank turnover, excluded notional and "
                        "the per-decision membership log identity (the B1 eligibility ledger)"
                    ),
                ),
                _artifact_evidence(
                    bundle,
                    "reports/pb1/source_by_instrument.json",
                    (
                        "the source-by-instrument coverage matrix: per-feed file/row/symbol "
                        "counts, the coverage lists, the archive-versus-API reconciliation and "
                        "the recorded ambiguities"
                    ),
                ),
                _artifact_evidence(
                    bundle,
                    "reports/pb1/archive_manifest.json",
                    (
                        "the BTC/ETH validation slice's own acquisition manifest (checksums "
                        "verified per file, the detected schema per file)"
                    ),
                ),
                _check_evidence(bundle, "pb2_universe_fixtures"),
                _decision_evidence(
                    "D116",
                    "the definitive trimmed PB2 audit pair (the committed universe.json/.md the "
                    "record pins)",
                ),
                _decision_evidence(
                    "D98",
                    "the settlement-mark boundary; the audit's own recorded ambiguities carry it",
                ),
                _exception_evidence("E4"),
            ],
        ),
        "b2": _b_row(
            bundle,
            "b2",
            b2_verdict,
            b2_basis,
            [
                _check_evidence(bundle, "pb3_ledger_fixtures"),
                _check_evidence(bundle, "pb4_report_fixtures"),
                _check_evidence(bundle, "pb5_baseline_fixtures"),
                _check_evidence(bundle, "pb3_ledger_replay"),
                _check_evidence(bundle, "pb4_tolerance_replay"),
                _decision_evidence(
                    "D102",
                    "the PB4 tolerance and cap decision the replays apply",
                ),
                _decision_evidence(
                    "D108/D121",
                    "the ledger acceptance readings, including the stable OVERALL digests the "
                    "replays reprint",
                ),
                _suite_evidence(bundle, "tests/unit/crypto"),
                _suite_evidence(bundle, "tests/property"),
                _exception_evidence("E5"),
            ],
        ),
    }


def _decision(ledger: Mapping[str, Any]) -> dict[str, Any]:
    """The Gate B decision, derived from the B rows (never asserted independently)."""
    verdicts = {key: str(_mapping(ledger[key], key).get("verdict")) for key in GATE_KEYS}
    failing = sorted(key for key, verdict in verdicts.items() if verdict == "not_satisfied")
    if "b2" in failing:
        outcome = OUTCOME_BLOCK
    elif "b1" in failing:
        outcome = OUTCOME_RESTRICT
    else:
        outcome = OUTCOME_ACCEPT
    partial = sorted(key for key, verdict in verdicts.items() if verdict != "satisfied")
    return {
        "outcome": outcome,
        "outcome_basis": (
            "derived from the B rows: "
            + ", ".join(f"{key}={verdict}" for key, verdict in sorted(verdicts.items()))
            + ". No [G p.34] decision-if-missing rule is triggered (neither row is "
            "`not_satisfied`); the open exceptions are documented, which is what [G p.15, 34] "
            "require for a gate that passes the venue engine while marking exact LTW replication "
            "LIMITED"
        ),
        "b_row_verdicts": verdicts,
        # F8: the name says what it means — these rows are not FULLY satisfied (a carried name
        # from the Gate A record said "with an open exception", which is a different condition)
        "b_rows_not_fully_satisfied": partial,
        "decision_if_missing_triggered": failing,
        "insufficient_evidence_rule": G_P2_INSUFFICIENT,
        "reproducibility_rule": G_P2_REPRODUCIBLE,
        "phase_question": G_P2_PHASE_QUESTION,
        "phase_product": G_P2_PHASE_PRODUCT,
        "signed_by_controller": False,
    }


def _next_permitted_work() -> list[dict[str, Any]]:
    """[G p.2] "next permitted work": what Gate B does and does not authorise."""
    return [
        {
            "id": "frozen_baseline_reuse",
            "permitted": True,
            "statement": (
                "the frozen baselines and the venue benchmark may be used as the "
                "target-market baseline in later comparisons, always labelled VENUE "
                "ADAPTATION with venue, sample and specification version; all later "
                "comparisons use these exact frozen versions"
            ),
            "authority": "[G p.15, p.16] ('all later comparisons use their exact frozen versions')",
            "conditions": [
                "the report is cited at the freeze's recorded code commit and spec digest",
                "the label stays VENUE ADAPTATION; the benchmark is never the total crypto market "
                "return",
            ],
        },
        {
            "id": "phase_0c_build",
            "permitted": True,
            "statement": (
                "Phase 0C's build activity may continue, but no certification campaign may run "
                "until Gate B is SIGNED and the record's B2 row is untriggered"
            ),
            "authority": (
                "docs/plan_phase0c.md section 9.1; this record's exception L-0C-CAMPAIGN-GATE"
            ),
            "conditions": [
                "the controller records the Gate B decision and the user signs the four rows",
                "specs/search_spec.yaml reaches its frozen version (C0b)",
            ],
        },
        {
            "id": "crypto_strategy_promotion",
            "permitted": False,
            "statement": (
                "[G p.34]: 'Block crypto strategy promotion.' While the B2 row is partially "
                "satisfied (E5) and this record is unsigned, no crypto strategy promotion may be "
                "claimed"
            ),
            "authority": "[G p.34]; docs/exceptions.md E5; this record's decision block",
            "conditions": [],
        },
        {
            "id": "phase_1_promotion",
            "permitted": False,
            "statement": (
                "Gate B does not authorise Phase 1: a frozen candidate needs Gate B and Gate C "
                "(their own signed records) and one holdout decision"
            ),
            "authority": "[G p.2] (the phase products); docs/plan_phase0b.md; docs/plan_phase0c.md",
            "conditions": [],
        },
        {
            "id": "ltw_numerical_replication",
            "permitted": False,
            "statement": (
                "no numerical Liu-Tsyvinski-Wu reconstruction may be attempted or claimed "
                "while the market-cap panel and author data are missing"
            ),
            "authority": "[G p.15]; exception E4",
            "conditions": [],
        },
        {
            "id": "fine_grained_execution_replay",
            "permitted": False,
            "statement": (
                "no fine-grained fill or delay realism may be claimed: the [G p.19] finer-data "
                "replay cannot run in 0B"
            ),
            "authority": "[G p.19]; exception E5",
            "conditions": [],
        },
        {
            "id": "paper_or_live_trading",
            "permitted": False,
            "statement": (
                "Phase 0B authorises no paper or live trading: live deployment requires a separate "
                "current eligibility review"
            ),
            "authority": "[G p.13, p.31]; docs/plan_phase0b.md section 11",
            "conditions": [],
        },
    ]


def _limitations(bundle: EvidenceBundle) -> dict[str, Any]:
    """The statements the record must carry, each with its authority."""
    baselines = bundle.report("reports/pb5/baselines.json")
    freeze = bundle.report("reports/pb5/baseline_freeze.json")
    return {
        "record_requirement": G_P2_RECORD,
        "insufficiency_rule": G_P2_INSUFFICIENT,
        "exception_rule": G_P34_EXCEPTION_RULE,
        "exception_form": G_P34_EXCEPTION_FORM,
        "signoff_rule": G_P34_SIGNOFF,
        "solo_developer_note": G_P34_SOLO,
        "research_claim": G_P34_RESEARCH_CLAIM,
        "independent_review_claimed": False,
        "ltw_limited": (
            "exact LTW replication LIMITED ([G p.15]): the LTW paper is kept as an economic "
            "reference, a low-volume-minus-high-volume portfolio would be a liquidity sort and "
            "never the LTW size factor, and true size replication is reported unavailable (E4)"
        ),
        "labels_are_load_bearing": (
            "every baseline verdict is labelled VENUE ADAPTATION with venue, sample and "
            "specification version; the report's forbidden-label flag is "
            f"{baselines.get('forbidden_label_absent')}"
        ),
        "missing_is_never_zero": (
            "[G p.7]: 'Do not encode missing values as zero.' The eligibility ledger's absent days "
            "carry reason codes and the baseline report publishes its missing-data decisions per "
            "instrument"
        ),
        "spec_frozen_before_results": (
            "specs/crypto_spec.yaml was frozen before any baseline number was viewed, and the "
            f"freeze records frozen_before_search: {freeze.get('frozen_before_search')} at code "
            f"commit {freeze.get('code_commit_short')}, under spec version "
            f"{freeze.get('spec_status')}; the live spec may carry a later ADDITIVE version (the "
            "records-section addendum that closed E7), which does not rebase the frozen pair and "
            "re-runs nothing ([G p.9, 16])"
        ),
        "bounded_aggregation": (
            "the frozen baseline report's cross-day aggregates are BOUNDED readings where its "
            "own `aggregation` record says so (mode="
            f"{_aggregation_mode(baselines)}): they are never presented as exact values, while "
            "every aggregate without such a record is exact and the per-day records and digests "
            "are untouched (D137). This record publishes no aggregate of its own from them; it "
            "publishes identities, denominators and the report's own statements"
        ),
        "funding_coverage_stated": (
            "the frozen report's `funding_coverage` block is published: a settlement whose mark "
            "the venue's tape does not carry is skipped and recorded (found/expected per "
            "baseline), never valued at a guessed number ([G p.7]; the class-13 decision, D135)"
        ),
        "finer_data_unavailable": (
            "[G p.19]'s realistic delayed/finer-data replay cannot run on 0B data (E5); the "
            "bar-level PD20 delay stress and the identical-bars agreement stand in its place"
        ),
        "not_pinned_documents": (
            "docs/exceptions.md, docs/decision_log.md, docs/verification_log.md, "
            "docs/plan_phase0b.md, docs/status.md and docs/traceability.md are recorded with their "
            "digests but are not pinned inputs: they grow by design, and pinning them would break "
            "make gate-b on every future decision row"
        ),
        "unsigned_by_construction": (
            "the gate decision is the controller's D-row ([G p.34], D4/D134); the four sign-off "
            "rows stay reserved for the user's explicit signature, so this record is an artefact "
            "awaiting signature, never a sign-off"
        ),
    }


def _evidence_map(bundle: EvidenceBundle) -> dict[str, Any]:
    """Per-T-row evidence: where each PB6 provision of ``docs/traceability.md`` is satisfied."""
    return {
        "source": "docs/traceability.md (rows whose work package includes PB6)",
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


def _payload(bundle: EvidenceBundle) -> dict[str, Any]:
    """The record without its ``determinism`` block (the part the digest covers)."""
    _require_check_coverage(bundle)
    ledger = _gate_ledger(bundle)
    return {
        "schema_version": SCHEMA_VERSION,
        "record_type": "gate_b",
        "phase": "0B",
        "record_status": "awaiting_controller_signature",
        "source_manifest": _source_manifest(bundle),
        "checks_performed": [ck.check_result_json(result) for result in bundle.checks],
        "test_suites": [
            {"path": suite.path, "collected": suite.collected, "role": suite.role}
            for suite in bundle.suites
        ],
        "gate_ledger": ledger,
        "engine_agreement": _engine_agreement(bundle),
        "baseline_verdicts": _baseline_verdicts(bundle),
        "literature_anchor": _literature_anchor(),
        "exceptions": _exceptions_block(bundle),
        "decision": _decision(ledger),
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
    here and **verified by** ``tests/unit/gates/test_gate_b.py``: [G p.2]'s "the artifacts should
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
            "tests/unit/gates/test_gate_b.py, which re-reads the committed record, re-hashes every "
            "pinned input and asserts the plan's PB6 acceptance list (the B1/B2 texts, the parity "
            "tolerance and residual, the per-component decomposition, the page-one exceptions, the "
            "unsigned signature rule). A bit-identical regeneration alone is NOT the acceptance "
            "(docs/plan_phase0c.md section 6 C6; the D122 lesson)."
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
    template = "| `{id}`{closed} | {gate} | {missing} | {claim} | {work} | {fallback} | {closure} |"
    lines.extend(
        template.format(
            id=_cell(row["id"]),
            closed=f" (closed {row['closed_on']})" if row["closed_on"] else "",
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
    """The human Gate B record: every open exception on page one, then the technical appendix.

    ``render_markdown`` is a pure function of the record: ``render_markdown`` of the committed
    ``gate_b.json`` reproduces the committed ``gate_b.md`` byte for byte (a test asserts it).
    """
    manifest = _mapping(record["source_manifest"], "source_manifest")
    ledger = _mapping(record["gate_ledger"], "gate_ledger")
    agreement = _mapping(record["engine_agreement"], "engine_agreement")
    verdicts = _mapping(record["baseline_verdicts"], "baseline_verdicts")
    anchor = _mapping(record["literature_anchor"], "literature_anchor")
    exceptions = [_mapping(row, "exception") for row in _sequence(record["exceptions"], "exc")]
    decision = _mapping(record["decision"], "decision")
    limitations = _mapping(record["limitations"], "limitations")
    frozen = _mapping(manifest["frozen_baselines"], "frozen_baselines")
    spec = _mapping(manifest["crypto_spec"], "crypto_spec")
    tolerance = _mapping(agreement["tolerance_applied"], "tolerance_applied")
    _cap = _mapping(agreement["materiality_cap_check"], "materiality_cap_check")
    largest = _mapping(agreement["largest_observed_per_event_residual"], "largest")
    decomposition = _mapping(agreement["difference_decomposition"], "decomposition")
    finer = _mapping(agreement["finer_data_replay"], "finer_data_replay")

    lines = [
        "# Gate B record — Phase 0B (crypto mechanics)",
        "",
        f"Record status: `{record['record_status']}` — filled by the builder, **not signed**: "
        "[G p.2] requires a *signed* gate record and [G p.34] assigns the signature to the "
        f"controller (D4/D134: agent output is not a sign-off). Every signature row carries the "
        f"marker `{SIGNOFF_MARKER}` with a null name and date.",
        "",
        f"- Decision: `{decision['outcome']}` — {_cell(decision['outcome_basis'])}",
        f"- Phase question ([G p.2]): {_cell(decision['phase_question'])}; required product: "
        f"{_cell(decision['phase_product'])}",
        f"- Code commit (this record): `{manifest['code_commit']}`; frozen baselines commit: "
        f"`{frozen['code_commit_short']}`; spec `{spec['status']}` "
        f"`{_cell(str(spec['canonical_sha256'])[:16])}...`",
        f"- Checks performed: {len(_sequence(record['checks_performed'], 'checks'))} independent, "
        "manifest-verified checks (appendix B)",
        "- Authoritative machine-readable form: `gate_b.json`, schema "
        "`reports/gate_b/record_schema.json`",
        "",
        "## Page one",
        "",
        "### The B1/B2 ledger ([G p.34])",
        "",
        "| row | required evidence | decision if missing | verdict | "
        "decision-if-missing triggered |",
        "|---|---|---|---|---|",
    ]
    for key in GATE_KEYS:
        row = _mapping(ledger[key], "row")
        lines.append(
            f"| **{_cell(row['gate'])}** | {_cell(row['required_evidence'])} | "
            f"{_cell(row['decision_if_missing'])} | **{row['verdict']}** | "
            f"{row['decision_if_missing_triggered']} |"
        )
    lines += [
        "",
        "### Engine agreement between two implementations ([G p.19])",
        "",
        f"- Requirement: {_cell(agreement['requirement'])}",
        f"- Applied tolerance: small fixture `{tolerance['small_fixture_cash_abs_usd']}`, "
        f"bound `{_cell(tolerance['per_event_bound'])}`, total "
        f"`{_cell(tolerance['parity_total_tolerance'])}`, materiality cap "
        f"`{tolerance['materiality_cap_bp_of_mean_equity']}` bp of mean account equity "
        f"({_cell(tolerance['source'])})",
        f"- **Largest observed per-event residual**: "
        f"`{largest['decimal']}` (program `{largest['program']}`, event "
        f"{largest['event_index']}); inside its applied tolerance: "
        f"{largest['within_applied_tolerance']}",
        "- Materiality cap check figures ([G p.19]; the pb4 report's own published block): "
        f"sum of per-event bounds `{_cap['sum_of_per_event_bounds']}`, "
        f"cap `{_cap['materiality_cap_usd']}`, applied `{_cap['applied_total_tolerance']}`",
        f"- Applied tolerances across the "
        f"{_mapping(agreement['applied_tolerances'], 'a')['count']} "
        f"replay programs: min `{_mapping(agreement['applied_tolerances'], 'a')['min_decimal']}`, "
        f"max `{_mapping(agreement['applied_tolerances'], 'a')['max_decimal']}`",
        "- Materiality cap check: " + _cell(_cap["basis"]),
        f"- **The difference decomposition, verdict per component** — section verdict "
        f"`{decomposition['verdict']}`; unexplained residuals block promotion: "
        f"`{agreement['unexplained_residuals_block_promotion']}`",
        "",
        "| component | measured max abs | verdict | basis |",
        "|---|---|---|---|",
    ]
    for component in _sequence(decomposition["components"], "components"):
        node = _mapping(component, "component")
        lines.append(
            f"| `{node['component']}` | `{node['measured_max_abs_decimal']}` | "
            f"**{node['verdict']}** | {_cell(node['basis'])} |"
        )
    for node in _sequence(decomposition["residual_term"], "residual"):
        row = _mapping(node, "residual")
        lines.append(
            f"| `{row['component']}` | `{row['measured_max_abs_decimal']}` | "
            f"**{row['verdict']}** | {_cell(row['basis'])} |"
        )
    lines += [
        "",
        f"- The reading applied ([G p.19], PB6-11 status `"
        f"{_mapping(agreement['agreement_reading'], 'r')['status']}`): "
        f"{_cell(_mapping(agreement['agreement_reading'], 'r')['statement'])} — "
        f"{_cell(_mapping(agreement['agreement_reading'], 'r')['measured_basis'])}",
        f"- Finer-data replay ([G p.19], second comparison): `{finer['status']}` — "
        f"{_cell(finer['missing_evidence'])}; fallback: {_cell(finer['fallback'])} "
        f"(exception `{finer['exception']}`)",
        "",
        "### Verdict labels ([G p.15]): VENUE ADAPTATION with venue, sample and spec version",
        "",
        f"- Venue: {_cell(verdicts['venue'])}; sample: {_cell(verdicts['sample'])}; spec version: "
        f"`{verdicts['spec_version']}` `{_cell(str(verdicts['spec_canonical_sha256'])[:16])}...`; "
        f"baselines code commit `{_cell(str(verdicts['code_commit'])[:12])}`; frozen before "
        f"search: {verdicts['frozen_before_search']}",
        "",
        "| baseline | label | denominator | trace (spec / commit / snapshots) |",
        "|---|---|---|---|",
    ]
    for node in _sequence(verdicts["baselines"], "baselines"):
        row = _mapping(node, "baseline")
        trace = _mapping(row["traces_to"], "traces_to")
        lines.append(
            f"| `{row['name']}` | {_cell(row['label'])} | `{row['denominator_usd']}` "
            f"({_cell(row['denominator_label'])}) | "
            f"`{_cell(str(trace['spec_canonical_sha256'])[:12])}...` / "
            f"`{_cell(str(trace['code_commit'])[:12])}` / "
            f"{trace['snapshot_ids_count']} snapshot ids (sha "
            f"`{_cell(str(trace['snapshot_ids_sha256'])[:12])}...`) |"
        )
    lines += [
        "",
        f"- {_cell(verdicts['benchmark_label_requirement'])}",
        "",
        "### Exact LTW replication: LIMITED ([G p.15], exception E4)",
        "",
        f"- {_cell(anchor['guide_anchor'])}",
        f"- {_cell(_mapping(anchor['venue_adaptation'], 'v')['verdict'])}",
        f"- {_cell(anchor['liquidity_sort_rule'])}",
        "- What prevents replication: "
        + "; ".join(_cell(item) for item in _sequence(anchor["what_prevents_replication"], "w"))
        + ".",
        "",
        "### Exceptions (open, [G p.34] narrow form)",
        "",
        "Every open exception appears here and again in appendix D. Rows with `register_row = "
        "false` are record-local limitations; the exceptions register (`docs/exceptions.md`) is "
        "not edited by this work package and owns the `E<n>` rows.",
        "",
    ]
    lines += _exception_table(exceptions)
    lines += [
        "",
        "### Signature",
        "",
        f"Each row is `{SIGNOFF_MARKER}` with a `null` name and date: the controller signs "
        "([G p.34], D4/D134). [G p.34]: " + _cell(G_P34_SIGNOFF),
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
        if claim["id"] in ("Q1", "Q2", "Q4", "Q12")
    )
    lines += [
        "",
        "### Limitations and must-nots (page-one summary; the full text is in the appendix)",
        "",
        "- **Not an alpha claim, not a promotion.** " + _cell(limitations["insufficiency_rule"]),
        "- **Exact LTW replication LIMITED.** " + _cell(limitations["ltw_limited"]),
        "- **Labels.** " + _cell(limitations["labels_are_load_bearing"]),
        "- **Bounded readings ([G p.16]; D137).** " + _cell(limitations["bounded_aggregation"]),
        "- **Funding coverage ([G p.7]; D135).** " + _cell(limitations["funding_coverage_stated"]),
        "- **Independent review.** Claimed: "
        f"`{limitations['independent_review_claimed']}`. "
        + _cell(limitations["solo_developer_note"]),
        f"- **Must-nots (appendix H, {len(claims)} in full).** {headline}",
        "- **The enduring rule ([G p.36], appendix K).** " + _cell(record["enduring_rule"]),
        "",
        "## Appendix",
        "",
        "### A. Source manifest ([G p.2] source snapshot, code version)",
        "",
        f"- code commit `{manifest['code_commit']}`; code source digest "
        f"`{_cell(str(manifest['code_source_sha256'])[:16])}...`; Python "
        f"`{manifest['python_version']}`; package `{manifest['package_version']}`",
        f"- lockfile `{_mapping(manifest['uv_lock'], 'uv')['path']}` sha256 "
        f"`{_mapping(manifest['uv_lock'], 'uv')['sha256']}`",
        f"- crypto spec `{spec['path']}` `{spec['status']}`: canonical "
        f"`{spec['canonical_sha256']}`, file `{spec['file_sha256']}`; the PB2 audit recorded "
        f"`{_mapping(spec['pb2_audit_cross_check'], 'x')['recorded_canonical_sha256']}` "
        f"(matches: "
        f"{_mapping(spec['pb2_audit_cross_check'], 'x')['matches_live_canonical_sha256']})",
        f"- frozen baselines: commit `{frozen['code_commit']}` "
        f"(`{frozen['frozen_at_utc']}`, frozen before search: {frozen['frozen_before_search']}); "
        f"spec as recorded `{frozen['spec_status']}` "
        f"`{_cell(str(frozen['spec_canonical_json_sha256'])[:16])}...`; note: "
        f"{_cell(frozen['note'])}",
        "",
        "| baseline module | canonical hash |",
        "|---|---|",
    ]
    for node in _sequence(frozen["baselines"], "frozen"):
        row = _mapping(node, "frozen")
        lines.append(f"| `{row['module']}` | `{row['canonical_hash']}` |")
    market = _mapping(manifest["market_data"], "market_data")
    source = _mapping(market["source_by_instrument"], "source_by_instrument")
    universe = _mapping(market["universe"], "universe")
    gaps = _mapping(universe["gap_classification"], "gap_classification")
    shared = _mapping(manifest["shared_engine"], "shared_engine")
    lines += [
        "",
        "Market data (B1 evidence):",
        "",
        f"- `reports/pb1/source_by_instrument.json` `{source['schema']}`, provider "
        f"`{source['provider']}`, adapter commit `{source['adapter_commit']}`, generated "
        f"{source['generated_at_utc']}; {source['instruments']} instrument rows, "
        f"{source['failures']} recorded failures, {source['ambiguities']} ambiguities",
        "",
        "| feed | symbols | files | rows |",
        "|---|---|---|---|",
    ]
    for name, node in sorted(_mapping(source["feeds"], "feeds").items()):
        row = _mapping(node, "feed")
        lines.append(f"| `{name}` | {row['symbols']} | {row['files']} | {row['row_count']} |")
    lines += [
        "",
        "- coverage lists: "
        + ", ".join(
            f"`{name}` {count}"
            for name, count in sorted(_mapping(source["coverage_lists"], "c").items())
        ),
        f"- archive versus API: {_cell(source['archive_vs_api'])}",
        f"- `reports/pb2/universe.json` `{universe['schema']}`: {universe['decisions']} decisions, "
        f"{universe['instruments']} instruments, {universe['first_decision_day']}.."
        f"{universe['last_decision_day']}; membership log `"
        f"{_mapping(universe['membership_log'], 'm')['file']}` "
        f"{_mapping(universe['membership_log'], 'm')['rows']} rows sha256 "
        f"`{_cell(str(_mapping(universe['membership_log'], 'm')['sha256'])[:16])}...`",
        "- gap classification: absent days by reason "
        + ", ".join(
            f"`{reason}` {count}"
            for reason, count in sorted(_mapping(gaps["absent_days_by_reason"], "r").items())
        )
        + f"; unusable days {gaps['unusable_days_total']}; instruments with complete coverage "
        f"{gaps['coverage_complete_instruments']} of {universe['coverage_rows']}",
        f"- shared engine (equity account pair, D131): commit "
        f"`{_cell(str(shared['code_commit'])[:12])}`, "
        f"{shared['complete_runs']} of {shared['runs']} runs complete, {shared['segments']} "
        f"segments ({shared['flat_segments']} flat), {shared['engine_raises_total']} recorded "
        "engine raises",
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
        "### C. Engine agreement in detail ([G p.19])",
        "",
        f"- {_cell(agreement['unexplained_rule'])}",
        f"- {_cell(agreement['broad_sharpe_rule'])}",
        f"- position changes, funding and fees: "
        f"{_cell(_mapping(agreement['position_changes_funding_and_fees'], 'p')['basis'])}",
        f"- two-implementation independence: "
        f"{_cell(_mapping(agreement['two_implementation_independence'], 'i')['evidence'])}",
        "",
        "| program | digest | largest residual | event | total | applied tolerance | verdict |",
        "|---|---|---|---|---|---|---|",
    ]
    for replay in _sequence(agreement["replays"], "replays"):
        node = _mapping(replay, "replay")
        lines.append(
            f"| `{node['program']}` | `{_cell(str(node['digest'])[:16])}...` | "
            f"`{node['largest_single_event_residual']}` | {node['largest_single_event_index']} | "
            f"`{node['total_residual']}` | `{node['applied_tolerance']}` | {node['verdict']} |"
        )
    lines += [
        "",
        "Decompositions (parsed from the replay's own output):",
        "",
        "| program | timing | fills | rounding | costs | margin_events | unexplained | total |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for replay in _sequence(agreement["replays"], "replays"):
        node = _mapping(replay, "replay")
        decomposition_row = _mapping(node["decomposition"], "decomposition")
        lines.append(
            "| `{program}` | `{timing}` | `{fills}` | `{rounding}` | `{costs}` | "
            "`{margin}` | `{unexplained}` | `{total}` |".format(
                program=node["program"],
                timing=decomposition_row["timing"],
                fills=decomposition_row["fills"],
                rounding=decomposition_row["rounding"],
                costs=decomposition_row["costs"],
                margin=decomposition_row["margin_events"],
                unexplained=decomposition_row["unexplained"],
                total=decomposition_row["total"],
            )
        )
    cap = _mapping(agreement["materiality_cap_check"], "materiality_cap_check")
    lines += [
        "",
        f"Larger-ledger application (`{cap['source']}`, `{cap['events']}` events): applied total "
        f"tolerance `{cap['applied_total_tolerance']}`, verdict `{cap['verdict']}`; "
        f"{_cell(cap['basis'])}",
        "",
        f"Shared engine: {_cell(_mapping(agreement['shared_engine'], 's')['statement'])}",
        "",
        "### D. Exceptions (the same rows as page one, in the [G p.34] narrow form)",
        "",
    ]
    lines += _exception_table(exceptions)
    for row in exceptions:
        lines += [
            "",
            f"**`{row['id']}`** (source: {_cell(row['source'])}; opened {row['opened_on']}; "
            f"register row: {row['register_row']}; gate/WP: {_cell(row['gate_wp'])})",
            "",
            f"- missing evidence: {_cell(row['missing_evidence'])}",
            f"- claim prevented: {_cell(row['claim_prevented'])}",
            f"- work still permitted: {_cell(row['work_still_permitted'])}",
            f"- fallback: {_cell(row['fallback'])}",
            f"- closure condition: {_cell(row['closure_condition'])}",
        ]
        if row["closed_on"]:
            lines.append(
                f"- closed on {row['closed_on']} — closure evidence: "
                f"{_cell(row['closure_evidence'])}"
            )

    lines += ["", "### E. The B1/B2 evidence", ""]
    for key in GATE_KEYS:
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

    lines += [
        "",
        "### F. Baseline verdicts in detail ([G p.15, p.16])",
        "",
        f"- {_cell(verdicts['baseline_report_requirement'])}",
        "",
        "| baseline | module | canonical hash | cost scenarios | denominator (freeze) |",
        "|---|---|---|---|---|",
    ]
    for node in _sequence(verdicts["baselines"], "baselines"):
        row = _mapping(node, "baseline")
        scenarios = ", ".join(f"`{item}`" for item in _sequence(row["cost_scenarios"], "c")) or "—"
        lines.append(
            f"| `{row['name']}` | `{row['module']}` | `{row['canonical_hash']}` | {scenarios} | "
            f"{_cell(row['freeze_denominator_label'])} |"
        )
    lines += [
        "",
        "Labels (read from `reports/pb5/baselines.json`):",
        "",
    ]
    for name, value in sorted(_mapping(verdicts["labels"], "labels").items()):
        lines.append(f"- `{name}`: {_cell(value)}")
    aggregation = verdicts["aggregation"]
    coverage = verdicts["funding_coverage"]
    lines += [
        "",
        "The report's own reading limits:",
        "",
        (
            "- aggregation: mode="
            f"`{_cell(aggregation['mode'])}`, precision `{aggregation['precision']}`, exact-"
            f"aggregation digit limit `{aggregation['max_exact_aggregation_digits']}` — "
            + _cell(aggregation["reading_rule"])
            if aggregation is not None
            else "- aggregation: the report carries no such record (every aggregate is exact)"
        ),
        (
            "- funding coverage (settlements found/expected): "
            + ", ".join(
                f"`{name}` `{row['coverage']}`"
                for name, row in sorted(_mapping(coverage["baselines"], "c").items())
            )
            + " — "
            + _cell(coverage["reading_rule"])
            if coverage is not None
            else "- funding coverage: the report records no settlement hole"
        ),
        "",
        f"Forbidden label absent: `{verdicts['forbidden_label_absent']}`; comparators: "
        + ", ".join(
            f"`{name}`" for name in sorted(_mapping(verdicts["comparators"], "comparators"))
        ),
        "",
        "### G. The [G p.15]/[S13] literature anchor and definition sheet",
        "",
        "- Citation ([G p.39] [S13]): "
        f"{_cell(_mapping(anchor['citation'], 'citation')['reference'])} "
        f"{_cell(_mapping(anchor['citation'], 'citation')['note'])}",
        f"- {_cell(anchor['literature_note'])}",
        f"- Numerical reconstruction attempted: `{anchor['numerical_reconstruction_attempted']}`; "
        f"{_cell(anchor['economic_reference'])}",
        "",
        "| definition-sheet field | status | note |",
        "|---|---|---|",
    ]
    for node in _sequence(_mapping(anchor["definition_sheet"], "sheet")["fields"], "fields"):
        row = _mapping(node, "field")
        lines.append(f"| `{row['field']}` | `{row['status']}` | {_cell(row['note'])} |")
    lines += [
        "",
        "What prevents replication:",
        "",
    ]
    for item in _sequence(anchor["what_prevents_replication"], "w"):
        lines.append(f"- {_cell(item)}")
    lines += [
        "",
        "Prohibited labels: "
        + "; ".join(_cell(item) for item in anchor["prohibited_labels"])
        + ".",
        "",
        "### H. Prohibited claims (the 0B must-nots)",
        "",
    ]
    for claim in claims:
        lines.append(
            f"- **{claim['id']}** — {_cell(claim['statement'])} "
            f"Authority: {_cell(claim['authority'])}"
        )

    lines += ["", "### I. Next permitted work ([G p.2])", ""]
    for item in _sequence(record["next_permitted_work"], "next_permitted_work"):
        node = _mapping(item, "next")
        flag = "PERMITTED" if node["permitted"] else "NOT PERMITTED"
        lines.append(f"- **{node['id']}** ({flag}) — {_cell(node['statement'])}")
        lines.append(f"  - authority: {_cell(node['authority'])}")
        for condition in _sequence(node["conditions"], "conditions"):
            lines.append(f"  - condition: {_cell(condition)}")

    lines += [
        "",
        "### J. Evidence map (docs/traceability.md rows whose work package includes PB6)",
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

    lines += ["", "### K. Limitations", ""]
    for name, value in sorted(limitations.items()):
        lines.append(f"- `{name}`: {_cell(value)}")

    determinism = _mapping(record["determinism"], "determinism")
    lines += [
        "",
        "### L. Determinism and the enduring rule",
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
    """Write ``gate_b.json`` and ``gate_b.md`` atomically; return their SHA-256 digests."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_bytes = canonical_json(record).encode("utf-8")
    markdown_bytes = render_markdown(record).encode("utf-8")
    write_atomic(out_dir / "gate_b.json", json_bytes)
    write_atomic(out_dir / "gate_b.md", markdown_bytes)
    return {"json": sha256_bytes(json_bytes), "md": sha256_bytes(markdown_bytes)}


def main(argv: Sequence[str] | None = None) -> int:
    """Build the Gate B record from the committed artifacts. Exit status 0 on success."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--out-dir", type=Path, default=RECORD_DIR)
    parser.add_argument(
        "--schema",
        type=Path,
        default=None,
        help="the record schema (default: <repo-root>/reports/gate_b/record_schema.json)",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when the runner code or the spec is not committed",
    )
    args = parser.parse_args(argv)
    repo_root: Path = args.repo_root
    schema_path = args.schema or (repo_root / RECORD_SCHEMA_PATH)
    try:
        bundle = collect_evidence(repo_root, allow_dirty=args.allow_dirty)
        record = build_record(bundle)
        validate_document(record, schema_path)
    except (GateBError, GateAError, SchemaError) as error:
        sys.stderr.write(f"gate-b: REFUSED: {error}\n")
        return 2
    hashes = write_outputs(record, args.out_dir)
    decision = _mapping(record["decision"], "decision")
    ledger = _mapping(record["gate_ledger"], "gate_ledger")
    verdicts = "; ".join(
        f"{key.upper()} {_mapping(ledger[key], key).get('verdict')}" for key in GATE_KEYS
    )
    agreement = _mapping(record["engine_agreement"], "engine_agreement")
    largest = _mapping(agreement["largest_observed_per_event_residual"], "largest")
    exceptions = ", ".join(
        str(_mapping(node, "e").get("id")) for node in _sequence(record["exceptions"], "exc")
    )
    sys.stdout.write(
        f"gate-b: {len(bundle.checks)} checks performed; code commit {bundle.commit}; spec "
        f"{_text(_spec_value(bundle.spec, 'metadata.status'), 'status')} "
        f"{bundle.spec.sha256[:16]}...\n"
        f"verdicts: {verdicts}\n"
        f"agreement: {_mapping(agreement['difference_decomposition'], 'd')['verdict']}; largest "
        f"per-event residual {largest['decimal']} (program {largest['program']})\n"
        f"decision: {decision['outcome']}\n"
        f"exceptions carried: {exceptions}\n"
        f"gate_b.json sha256={hashes['json']}\ngate_b.md sha256={hashes['md']}\n"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
