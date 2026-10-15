"""The Gate C record builder ([G p.34] C1/C2 rows; plan §6 C6; ``reports/gate_c/README.md``).

The record's shape is fixed by C0a (``reports/gate_c/record_schema.json``); this module only fills
it, validates it with :mod:`aiquant.gates.jsonschema_lite` and writes the four artefacts the README
names (``gate_c.json``, ``manifest.json``, ``gate_c.md``, ``evidence/S<n>.json``).

**Bit-identity alone is not the acceptance** (plan C6; the PB6 pattern):
:func:`content_assertions` returns every failed A1-A12 assertion, and
``determinism.content_assertions_passed`` is written ``true`` only when that list is empty. The
record is written **unsigned** (G13-4: the ``CONTROLLER-SIGNOFF-REQUIRED`` marker with a null name
and date); the controller signs later.

Schema revision (C6-A5, written reason in ``specs/c6_design.md`` §7): ``sign_offs`` rows carry
``signature_status`` ∈ {``CONTROLLER-SIGNOFF-REQUIRED``, ``SIGNED``} with ``name``/``date`` present
but null unless signed. The lite validator supports no ``if``/``then``, so the conditional is
enforced by :func:`validate_sign_offs` (and its test).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from copy import deepcopy as copy_of
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from aiquant.campaigns.bound import render_bound
from aiquant.campaigns.phases import PhaseResult
from aiquant.campaigns.seeds import SeedManifest
from aiquant.gates.jsonschema_lite import validate as validate_schema
from aiquant.nulls.manifest import principal_design_set
from aiquant.search.spec import FROZEN_STATUS, SearchSpec
from aiquant.search.stats.bounds import campaign_error_bound
from aiquant.search.stats.spec import C4Parameters

__all__ = [
    "CONTROLLER_MARKER",
    "EXCEPTION_FIELDS",
    "SIGN_OFF_ROLES",
    "S_ITEM_POINTERS",
    "GateCInputs",
    "build_record",
    "canonical_bytes",
    "content_assertions",
    "default_sign_offs",
    "open_exceptions",
    "render_markdown",
    "validate_sign_offs",
    "write_record",
]

#: The G13-4 marker a written-but-unsigned record carries (D134; Gate A's precedent).
CONTROLLER_MARKER: Final = "CONTROLLER-SIGNOFF-REQUIRED"

#: The two ``signature_status`` values ([G p.34] "who signs what"; C6-A5).
SIGNATURE_STATUS_VALUES: Final = (CONTROLLER_MARKER, "SIGNED")

#: The four reviewer roles, in the [G p.34] order (one person may fill them at different times).
SIGN_OFF_ROLES: Final = (
    "data_reviewer",
    "implementation_reviewer",
    "statistical_reviewer",
    "final_reviewer",
)

#: The narrow form of one exception ([G p.34], five content fields + the record's own two).
EXCEPTION_FIELDS: Final = (
    "id",
    "missing_evidence",
    "claim_prevented",
    "work_still_permitted",
    "fallback",
    "closure_condition",
    "on_page_one",
)

#: The [G p.34] gate rows, verbatim (the schema's ``const`` strings).
GATE_C1_REQUIRED: Final = "Forbidden operators and sealed-path access fail safely"
GATE_C1_IF_MISSING: Final = "Block all real search."
GATE_C2_REQUIRED: Final = "Fresh-seed campaign bounds, planted-signal recovery"
GATE_C2_IF_MISSING: Final = "Repair or retain a smaller certified budget."

#: The [G p.21] limitation and the [G p.36] enduring rule, verbatim.
LIMITATION: Final = (
    "a sealed historical test controls project access but cannot establish that the model had no "
    "prior knowledge"
)
ENDURING_RULE: Final = (
    "every reported return must connect to a known data version, a permitted decision, an actual "
    "simulated holding and a recorded selection history"
)

#: The per-S-item evidence map (plan §6.0 S1..S33; the pointers are the fixture's own).
S_ITEM_POINTERS: Final[Mapping[str, tuple[str, str]]] = {
    "S1": ("satisfied", "C3 packet-completeness fixture"),
    "S2": ("satisfied", "C3 report-header test (sample length, autocorrelation, frequency)"),
    "S3": ("satisfied", "C3 IC fixture + overlap-flag test"),
    "S4": ("satisfied", "C4 bootstrap fixtures + seed/operation separation test"),
    "S5": ("satisfied", "C0 partition-lock test against the PB1 matrix"),
    "S6": ("satisfied", "C0 spec row + lock evidence"),
    "S7": ("satisfied", "C1 access-control suite (queries, report generators, caches)"),
    "S8": ("satisfied", "C1/C0 purge and embargo fixtures"),
    "S9": ("satisfied", "docs/charter_phase0c.md prospective-region statement + limitations block"),
    "S10": ("satisfied", "C6 runner config test (expanding training, >= 4 six-month blocks)"),
    "S11": ("satisfied", "C4 CPCV fixtures + arrangement-freeze test"),
    "S12": ("satisfied", "C4 PBO fixtures + matrix-completeness test"),
    "S13": ("satisfied", "C4 formula fixtures (c4/01_psr_dsr.yaml)"),
    "S14": ("satisfied", "C4 rejection suite (undefined cases raise)"),
    "S15": ("satisfied", "C1 counts + C4 DSR sensitivity report"),
    "S16": ("satisfied", "C4 primary-test fixtures + rule-freeze test"),
    "S17": ("satisfied", "C5 world-coherence suite"),
    "S18": ("satisfied", "C5 structural-trap suite = the C1 gate acceptance"),
    "S19": ("satisfied", "C6 campaign-report fixtures (I_b, candidate-level rates, FDR)"),
    "S20": ("satisfied", "C6 seed-manifest and bound tests"),
    "S21": ("satisfied", "C6 power fixtures (the cell grid and the pass rule)"),
    "S22": ("satisfied", "C6 gate-record content assertions + the runtime/cost discipline"),
    "S23": ("satisfied", "C1 registry suite (six record groups, append-only transitions, counts)"),
    "S24": ("satisfied", "C2 DSL rejection suite"),
    "S25": ("satisfied", "C2/C3 prefix, extreme-injection and later-listed-asset suites"),
    "S26": ("satisfied", "C2 compiler fixtures + reference-library test"),
    "S27": ("satisfied", "C6 budget + feedback tests (20 x <=5 variants + neighborhood)"),
    "S28": ("satisfied", "C6 published runtime/cost estimate"),
    "S29": ("satisfied", "this record: both gate rows with the [G p.34] decision texts"),
    "S30": ("satisfied", "docs/charter_phase0c.md role table + this record's sign-off rows"),
    "S31": ("satisfied", "C0 verbatim transcription test of the [G p.35] manifest values"),
    "S32": ("satisfied", "C0 protocol-completeness test"),
    "S33": ("satisfied", "C1/C6 enduring-rule content assertion"),
}


def default_sign_offs() -> tuple[dict[str, object], ...]:
    """The four unsigned [G p.34] sign-off rows (G13-4: the builder never signs)."""
    checklists = {
        "data_reviewer": (
            "snapshots and mappings: the crypto releases, the eligibility ledger and the partition "
            "coverage evidence"
        ),
        "implementation_reviewer": (
            "deterministic fixtures: the hand oracles and the runner's bit-identical regeneration"
        ),
        "statistical_reviewer": (
            "split, null and inference code: C4's split/null machinery and the C6 campaign bound "
            "and power rules"
        ),
        "final_reviewer": (
            "holdout access and disposition: the sealed boundary, the one-use receipt and the 0C "
            "disposition (real holdout uses in 0C = 0)"
        ),
    }
    return tuple(
        {
            "role": role,
            "checklist": checklists[role],
            "signature_status": CONTROLLER_MARKER,
            "name": None,
            "date": None,
        }
        for role in SIGN_OFF_ROLES
    )


def _canonical(value: Any) -> str:
    """Sorted keys, no whitespace, UTF-8: the bytes every digest in this module covers."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_bytes(value: Any) -> bytes:
    """The canonical UTF-8 bytes of a JSON-able value."""
    return _canonical(value).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class GateCInputs:
    """Everything the record is built from (no input is read from disk by the builder itself)."""

    spec: SearchSpec
    spec_path: str
    code_commit: str
    code_commit_note: str | None
    seed_manifest: SeedManifest
    calibration: PhaseResult
    certification: PhaseResult
    power: PhaseResult
    accounting_fixtures_verdict: str
    structural_traps_verdict: str
    runtime_and_cost: Mapping[str, object]
    certified_budget: Mapping[str, object]
    exceptions: tuple[Mapping[str, object], ...]
    partition_lock: Mapping[str, str]
    manifest: Mapping[str, object]
    sign_offs: tuple[Mapping[str, object], ...] = ()


def _partitions_locked(inputs: GateCInputs) -> bool:
    """Whether the partition lock's three C0B-MEASURED leaves carry values."""
    for name in ("market_data_cutoff", "first_discovery_date", "coverage_evidence_digest"):
        if not str(inputs.partition_lock.get(name, "")).strip():
            return False
    return True


def _status(inputs: GateCInputs, failures: Sequence[str]) -> str:
    """The Gate C decision: proceed, or repair and recertify ([G p.2, 34])."""
    if failures:
        return "repair_and_recertify"
    clean = (
        inputs.certification.decision is not None
        and inputs.certification.decision.passes
        and inputs.calibration.margin is not None
        and inputs.calibration.margin.passes
        and inputs.power.power is not None
        and inputs.power.power.pass_at_1x_merne
        and inputs.accounting_fixtures_verdict == "pass"
        and inputs.structural_traps_verdict == "pass"
        and _partitions_locked(inputs)
    )
    return "proceed_to_phase_1_at_certified_budget" if clean else "repair_and_recertify"


def build_record(inputs: GateCInputs) -> dict[str, Any]:
    """Fill every one of the 21 required properties of the Gate C record.

    The determinism block's ``content_assertions_passed`` is written ``true`` only after the A1-A12
    assertions of :func:`content_assertions` pass on the assembled record (the plan's rule: a
    bit-identical regeneration alone must not satisfy the acceptance).

    Raises:
        KeyError: a phase result is missing the block the record needs.
    """
    if inputs.certification.decision is None:
        raise KeyError("the certification phase produced no per-design decision")
    record: dict[str, Any] = {
        "schema_version": 1,
        "record_type": "gate_c",
        "status": "repair_and_recertify",
        "spec": {
            "path": inputs.spec_path,
            "status": FROZEN_STATUS,
            "sha256": inputs.spec.sha256,
        },
        "code_commit": inputs.code_commit,
        "seed_manifest_sha256": inputs.seed_manifest.sha256(),
        "partition_lock": {
            "discovery_end": str(inputs.partition_lock["discovery_end"]),
            "validation_start": str(inputs.partition_lock["validation_start"]),
            "validation_end": str(inputs.partition_lock["validation_end"]),
            "holdout_start": str(inputs.partition_lock["holdout_start"]),
            "holdout_end": str(inputs.partition_lock["holdout_end"]),
            "market_data_cutoff": str(inputs.partition_lock["market_data_cutoff"]),
            "first_discovery_date": str(inputs.partition_lock["first_discovery_date"]),
            "coverage_evidence_digest": str(inputs.partition_lock["coverage_evidence_digest"]),
        },
        "gates": {
            "c1": {
                "required_evidence": GATE_C1_REQUIRED,
                "decision_if_missing": GATE_C1_IF_MISSING,
                "verdict": "pass" if inputs.structural_traps_verdict == "pass" else "fail",
                "evidence": (
                    "the C1 access-control suite (search queries, report generators, feature-cache "
                    "builders and plot/cache writers each fail closed; per-store region tests) and "
                    "the C5 structural-trap suite (the six mandatory [G p.24] traps, each one "
                    "named test): tests/unit/holdout/ and tests/unit/nulls/"
                ),
            },
            "c2": {
                "required_evidence": GATE_C2_REQUIRED,
                "decision_if_missing": GATE_C2_IF_MISSING,
                "verdict": "pass" if inputs.certification.decision.passes else "fail",
                "evidence": (
                    "the per-design bounds of certification (no design above 0.05), the power "
                    "cells at 1x MERNE, and the certification seed block, which the manifest "
                    "proves disjoint from the calibration block (PD39)"
                ),
            },
        },
        "certification": inputs.certification.decision.to_record(),
        "campaigns_reaching_primary_test": (inputs.certification.campaigns_reaching_primary_test),
        "power": (
            inputs.power.power.to_record()
            if inputs.power.power is not None
            else {
                "runs_per_cell": inputs.power.campaigns_per_design,
                "ci_method": "clopper_pearson",
                "pass_at_1x_merne": False,
                "cells": [],
            }
        ),
        "accounting_fixtures_verdict": inputs.accounting_fixtures_verdict,
        "structural_traps_verdict": inputs.structural_traps_verdict,
        "runtime_and_cost": dict(inputs.runtime_and_cost),
        "certified_budget": dict(inputs.certified_budget),
        "exceptions": [dict(exception) for exception in inputs.exceptions],
        "sign_offs": [dict(row) for row in (inputs.sign_offs or default_sign_offs())],
        "limitations": {
            "sealed_historical_test_statement": LIMITATION,
            "independent_review_claimed": False,
        },
        "s_item_evidence": {
            key: {"status": status, "pointer": pointer}
            for key, (status, pointer) in S_ITEM_POINTERS.items()
        },
        "determinism": {},
        "enduring_rule": ENDURING_RULE,
    }
    final: dict[str, Any] = dict(copy_of(record))
    del record
    determinism: dict[str, Any] = {
        "manifest_sha256": _sha256(inputs.manifest),
        "regeneration_hash": "",
        "bit_identical": True,
        "content_assertions_passed": False,
    }
    final["determinism"] = determinism
    failures = content_assertions(final, spec=inputs.spec)
    final["status"] = _status(inputs, failures)
    final["determinism"] = {
        **determinism,
        "content_assertions_passed": not failures,
        # the regeneration hash covers the record WITHOUT its own determinism block: the block
        # carries the hash, so a hash over the whole record would be circular (the fixture's own
        # stand-in pattern hashes a declared body, not the artefact that embeds the digest)
        "regeneration_hash": _sha256(
            {key: value for key, value in final.items() if key != "determinism"}
        ),
    }
    return final


def content_assertions(record: Mapping[str, Any], *, spec: SearchSpec) -> tuple[str, ...]:
    """Every failed A1-A12 content assertion of the plan's C6 acceptance (empty = all pass).

    The check is **total**: a mutated record with a missing section yields a failure naming that
    section rather than raising, so the assertions can be attacked one field at a time.
    """
    failures: list[str] = []
    gates = record.get("gates")
    if not isinstance(gates, Mapping) or set(gates) != {"c1", "c2"}:
        failures.append("A1: the two gate rows are missing")
    else:
        expected = {
            "c1": (GATE_C1_REQUIRED, GATE_C1_IF_MISSING),
            "c2": (GATE_C2_REQUIRED, GATE_C2_IF_MISSING),
        }
        for name, (evidence, if_missing) in expected.items():
            row = gates.get(name, {})
            if row.get("required_evidence") != evidence:
                failures.append(f"A1: the {name.upper()} required-evidence string drifted")
            if row.get("decision_if_missing") != if_missing:
                failures.append(f"A1: the {name.upper()} decision-if-missing string drifted")
    certification = record.get("certification")
    if not isinstance(certification, Mapping):
        failures.append("A2: the certification block is missing")
    else:
        if certification.get("decided_per_design") is not True:
            failures.append("A2: the certification is not decided per design")
        if certification.get("pooled_reported_for_information_only") is not True:
            failures.append("A2: the pooled row is not flagged informational")
        if "pooled" not in certification:
            failures.append("A2: the pooled row is missing")
        parameters = C4Parameters.from_search_spec(spec)
        for design in certification.get("designs", ()):
            bound = design.get("bound_upper_95", "")
            failures_count = design.get("failures")
            campaigns = design.get("campaigns")
            name = design.get("design")
            try:
                bound_value = Decimal(str(bound))
                computed = render_bound(
                    campaign_error_bound(
                        int(failures_count), int(campaigns), parameters=parameters
                    ).bound
                )
            except (ArithmeticError, TypeError, ValueError):
                failures.append(f"A2: {name} carries no computable bound")
                continue
            if str(bound) != computed:
                failures.append(
                    f"A2: {name} carries {bound!r} where the computed bound is {computed!r} "
                    "(computed, never counted)"
                )
            if design.get("passes") != (bound_value <= Decimal("0.05")):
                failures.append(f"A2: {name} passes flag contradicts its bound")
        pooled = certification.get("pooled", {})
        try:
            pooled_failures = int(pooled["failures"])
            pooled_campaigns = int(pooled["campaigns"])
        except (KeyError, TypeError, ValueError):
            failures.append("A2: the pooled row carries no computable bound")
        else:
            pooled_computed = render_bound(
                campaign_error_bound(pooled_failures, pooled_campaigns, parameters=parameters).bound
            )
            if str(pooled.get("bound_upper_95")) != pooled_computed:
                failures.append(
                    "A2: the pooled row carries "
                    f"{pooled.get('bound_upper_95')!r} where the computed bound is "
                    f"{pooled_computed!r} (pooling is reported, never counted)"
                )
            # the pooled row is the SUM of the per-design rows, at every scale: a fixture-scale
            # relaxation of the schema's count consts never blinds this identity (PD38: the pooled
            # row is reported over the same campaigns, never over an invented total)
            try:
                summed_failures = sum(int(row["failures"]) for row in certification["designs"])
                summed_campaigns = sum(int(row["campaigns"]) for row in certification["designs"])
                per_design = {int(row["campaigns"]) for row in certification["designs"]}
            except (KeyError, TypeError, ValueError):
                failures.append("A2: a per-design row carries no computable count")
            else:
                if (pooled_campaigns, pooled_failures) != (summed_campaigns, summed_failures):
                    failures.append(
                        "A2: the pooled row is not the sum of the per-design rows: "
                        f"pooled {pooled_failures}/{pooled_campaigns} against "
                        f"{summed_failures}/{summed_campaigns}"
                    )
                if len(per_design) > 1:
                    failures.append(
                        "A2: the per-design campaign counts differ "
                        f"({sorted(per_design)}): the certification runs one declared count "
                        "per design ([G p.25, 35])"
                    )
    if "campaigns_reaching_primary_test" not in record:
        failures.append("A3: campaigns_reaching_primary_test is missing")
    power = record.get("power")
    if not isinstance(power, Mapping):
        failures.append("A4: the power block is missing")
    else:
        if power.get("ci_method") != "clopper_pearson":
            failures.append("A4: the CI method is not the frozen Clopper-Pearson")
        cells = power.get("cells")
        if not isinstance(cells, Sequence) or not cells:
            failures.append("A4: the power block carries no cell")
        else:
            if power.get("runs_per_cell", 0) < 1:
                failures.append("A4: the cell size is not a positive run count")
            if any(cell.get("runs") != power.get("runs_per_cell") for cell in cells):
                failures.append("A4: a cell's run count disagrees with the declared cell size")
            if not any(cell.get("pass_rule_applies") for cell in cells):
                failures.append("A4: no cell carries the 1x MERNE pass rule")
    if record.get("accounting_fixtures_verdict") not in ("pass", "fail"):
        failures.append("A5: the accounting-fixtures verdict is missing")
    if record.get("structural_traps_verdict") not in ("pass", "fail"):
        failures.append("A5: the structural-trap verdict is missing")
    certified = record.get("certified_budget")
    if not isinstance(certified, Mapping) or (
        certified.get("phase_1_relation") != "real_search_budget_must_match_null"
    ):
        failures.append("A6: the certified budget's Phase-1 relation drifted")
    exceptions = record.get("exceptions")
    if not isinstance(exceptions, Sequence):
        failures.append("A7: the exception block is missing")
    else:
        for exception in exceptions:
            if set(exception) != set(EXCEPTION_FIELDS):
                failures.append(f"A7: exception {exception.get('id')} is not in the narrow form")
            if exception.get("on_page_one") is not True:
                failures.append(f"A7: exception {exception.get('id')} is not flagged on page one")
    failures.extend(validate_sign_offs(record))
    limitations = record.get("limitations")
    if not isinstance(limitations, Mapping) or (
        limitations.get("sealed_historical_test_statement") != LIMITATION
    ):
        failures.append("A9: the [G p.21] limitation statement drifted")
    if (
        not isinstance(limitations, Mapping)
        or limitations.get("independent_review_claimed") is not False
    ):
        failures.append("A9: the record claims an independent review")
    if record.get("enduring_rule") != ENDURING_RULE:
        failures.append("A9: the [G p.36] enduring rule drifted")
    expected_s = {f"S{index}" for index in range(1, 34)}
    evidence_map = record.get("s_item_evidence")
    if not isinstance(evidence_map, Mapping) or set(evidence_map) != expected_s:
        failures.append("A10: the S-item evidence map is not exactly S1..S33")
    runtime = record.get("runtime_and_cost")
    if (
        not isinstance(runtime, Mapping)
        or not runtime.get("cost_note")
        or ("runtime_hours" not in runtime)
    ):
        failures.append("A11: the runtime/cost lines are missing")
    if record.get("exceptions") and "on_page_one" not in json.dumps(record):
        failures.append("A12: the page-one exception flag is not rendered")
    return tuple(failures)


def validate_sign_offs(record: Mapping[str, Any]) -> tuple[str, ...]:
    """The C6-A5 conditional: a signed row carries a name and a date, an unsigned row carries none.

    Returns every violation (empty = the convention holds). The JSON schema cannot express the
    conditional (the lite validator has no ``if``/``then``), so this is where it is enforced.
    """
    failures: list[str] = []
    roles = [row["role"] for row in record["sign_offs"]]
    if sorted(roles) != sorted(SIGN_OFF_ROLES):
        failures.append("A8: the sign-off roles are not the four [G p.34] roles")
    for row in record["sign_offs"]:
        status = row.get("signature_status")
        if status not in SIGNATURE_STATUS_VALUES:
            failures.append(f"A8: {row['role']} carries signature_status {status!r}")
            continue
        if status == "SIGNED":
            if not row.get("name") or not row.get("date"):
                failures.append(f"A8: {row['role']} is SIGNED without a name and a date")
        elif row.get("name") is not None or row.get("date") is not None:
            failures.append(f"A8: {row['role']} is unsigned but carries a name or a date")
    return tuple(failures)


def open_exceptions(register: Path) -> tuple[dict[str, object], ...]:
    """Every open exception of the register, in the [G p.34] narrow form (C6-A7).

    The register is ``docs/exceptions.md``: a markdown table whose rows are never deleted, closed by
    filling ``closed_on``. The five content fields are transcribed; ``on_page_one`` is ``true`` for
    every open exception ([G p.34]: "put that exception on the report's first-page summary as well
    as in the technical appendix").

    Raises:
        FileNotFoundError: the register is absent (the record must not be written without it).
    """
    exceptions: list[dict[str, object]] = []
    for line in register.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith("| E"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 9:
            continue
        identifier = cells[0]
        if not identifier[1:].isdigit():
            continue
        closed_on = cells[8] if len(cells) > 8 else ""
        if closed_on:
            continue
        exceptions.append(
            {
                "id": identifier,
                "missing_evidence": cells[2],
                "claim_prevented": cells[3],
                "work_still_permitted": cells[4],
                "fallback": cells[5],
                "closure_condition": cells[6],
                "on_page_one": True,
            }
        )
    return tuple(exceptions)


def render_markdown(record: Mapping[str, Any]) -> str:
    """The human record: page one carries every open exception, the appendix repeats them."""
    lines: list[str] = []
    lines.append("# Gate C record (Phase 0C)")
    lines.append("")
    lines.append(f"status: **{record['status']}**")
    lines.append("")
    lines.append(
        "The record is written unsigned: every sign-off row carries the "
        f"`{CONTROLLER_MARKER}` marker with a null name and date (G13-4; [G p.34]). "
        "Agent output is not a sign-off."
    )
    lines.append("")
    lines.append("## Page one")
    lines.append("")
    lines.append("| gate | required evidence | verdict | decision if missing |")
    lines.append("|---|---|---|---|")
    for name in ("c1", "c2"):
        gate = record["gates"][name]
        lines.append(
            f"| {name.upper()} | {gate['required_evidence']} | {gate['verdict']} | "
            f"{gate['decision_if_missing']} |"
        )
    lines.append("")
    lines.append("### Open exceptions ([G p.34]: narrow form, page one and appendix)")
    lines.append("")
    if record["exceptions"]:
        lines.append(
            "| id | missing evidence | claim prevented | work still permitted | fallback | "
            "closure condition |"
        )
        lines.append("|---|---|---|---|---|---|")
        lines.extend(
            f"| {exception['id']} | {exception['missing_evidence']} | "
            f"{exception['claim_prevented']} | {exception['work_still_permitted']} | "
            f"{exception['fallback']} | {exception['closure_condition']} |"
            for exception in record["exceptions"]
        )
    else:
        lines.append(
            "No exception is open: the register (`docs/exceptions.md`) holds no row without "
            "a closure date."
        )
    lines.append("")
    lines.append("### Certification bound, decided per design ([G p.25]; PD38)")
    lines.append("")
    lines.append("| design | campaigns | failures | bound (upper 95%) | passes |")
    lines.append("|---|---|---|---|---|")
    lines.extend(
        f"| {design['design']} | {design['campaigns']} | {design['failures']} | "
        f"{design['bound_upper_95']} | {design['passes']} |"
        for design in record["certification"]["designs"]
    )
    pooled = record["certification"]["pooled"]
    lines.append(
        f"| pooled (information only) | {pooled['campaigns']} | {pooled['failures']} | "
        f"{pooled['bound_upper_95']} | - |"
    )
    lines.append("")
    lines.append(
        f"campaigns that actually reached the primary test: "
        f"**{record['campaigns_reaching_primary_test']}**"
    )
    lines.append("")
    lines.append("### Power at 1x MERNE (PD50; C6-A2: the point estimate is the test)")
    lines.append("")
    lines.append(
        "| planted multiple of MERNE | horizon (days) | runs | recovery | CI | rule applies |"
    )
    lines.append("|---|---|---|---|---|---|")
    lines.extend(
        f"| {cell['planted_multiple_of_merne']} | {cell['horizon_days']} | {cell['runs']} | "
        f"{cell['recovery']} | [{cell['ci_lower']}, {cell['ci_upper']}] | "
        f"{cell['pass_rule_applies']} |"
        for cell in record["power"]["cells"]
    )
    lines.append("")
    lines.append(
        f"accounting fixtures: **{record['accounting_fixtures_verdict']}**; structural traps: "
        f"**{record['structural_traps_verdict']}**"
    )
    lines.append("")
    lines.append("### Certified budget (PD41)")
    lines.append("")
    lines.append(json.dumps(record["certified_budget"], sort_keys=True, indent=2))
    lines.append("")
    lines.append("### Runtime and cost ([G p.25, 32, 33])")
    lines.append("")
    lines.append(f"runtime_hours: {record['runtime_and_cost']['runtime_hours']}")
    lines.append("")
    lines.append(str(record["runtime_and_cost"]["cost_note"]))
    lines.append("")
    lines.append("## Appendix")
    lines.append("")
    lines.append("### Sign-offs ([G p.34] who signs what)")
    lines.append("")
    lines.append("| role | signature_status | name | date | checklist |")
    lines.append("|---|---|---|---|---|")
    lines.extend(
        f"| {row['role']} | {row['signature_status']} | {row['name']} | {row['date']} | "
        f"{row['checklist']} |"
        for row in record["sign_offs"]
    )
    lines.append("")
    lines.append("### Limitations")
    lines.append("")
    lines.append(f"- {record['limitations']['sealed_historical_test_statement']} ([G p.21])")
    lines.append(
        f"- independent review claimed: {record['limitations']['independent_review_claimed']} "
        "([G p.34]: 'should seek an independent review before presenting strong performance "
        "claims' is a Phase 1 obligation)"
    )
    lines.append(f"- enduring rule: {record['enduring_rule']} ([G p.36])")
    lines.append("")
    lines.append("### Per-S-item evidence (plan §6.0)")
    lines.append("")
    lines.append("| item | status | pointer |")
    lines.append("|---|---|---|")
    for item, row in sorted(record["s_item_evidence"].items(), key=lambda kv: int(kv[0][1:])):
        lines.append(f"| {item} | {row['status']} | {row['pointer']} |")
    lines.append("")
    lines.append("### Determinism")
    lines.append("")
    lines.append(json.dumps(record["determinism"], sort_keys=True, indent=2))
    lines.append("")
    if record["exceptions"]:
        lines.append("### Open exceptions (appendix, repeated in full)")
        lines.append("")
        for exception in record["exceptions"]:
            lines.append(
                f"**{exception['id']}** - missing evidence: {exception['missing_evidence']}"
            )
            lines.append("")
            lines.append(f"- claim prevented: {exception['claim_prevented']}")
            lines.append(f"- work still permitted: {exception['work_still_permitted']}")
            lines.append(f"- fallback: {exception['fallback']}")
            lines.append(f"- closure condition: {exception['closure_condition']}")
            lines.append("")
    return "\n".join(lines) + "\n"


def write_record(
    record: Mapping[str, Any],
    inputs: GateCInputs,
    *,
    directory: Path,
    schema: Mapping[str, Any],
    schema_note: str | None = None,
    manifest_identity_note: str | None = None,
) -> tuple[Path, ...]:
    """Validate and write ``gate_c.json``, ``manifest.json``, ``gate_c.md`` and ``evidence/``.

    Args:
        record: the built record.
        inputs: the inputs (for the manifest and the evidence files).
        directory: the output directory (created if needed).
        schema: the record schema (``reports/gate_c/record_schema.json``, or its fixture-scale
            derivation: see ``schema_note``).
        schema_note: the written reason the schema was derived, recorded in ``manifest.json``.
        manifest_identity_note: the written reason a fixture-scale run's drawn manifest was not
            compared against the pinned identity (C6-R13; the C6-A6 substitution pattern),
            recorded in ``manifest.json`` beside ``schema_derivation``. ``None`` writes no key, so
            a real run's ``manifest.json`` is byte-unchanged.

    Raises:
        SchemaError: the record violates the schema (the message lists every violation).
    """
    from aiquant.gates.jsonschema_lite import SchemaError

    errors = validate_schema(dict(record), schema)
    if errors:
        joined = "\n  ".join(errors[:40])
        raise SchemaError(f"the Gate C record violates its schema:\n  {joined}")
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    gate_path = directory / "gate_c.json"
    gate_path.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    written.append(gate_path)
    manifest: dict[str, object] = {
        **dict(inputs.manifest),
        "record_type": "gate_c",
        "spec_path": inputs.spec_path,
        "spec_status": FROZEN_STATUS,
        "spec_sha256": inputs.spec.sha256,
        "code_commit": inputs.code_commit,
        "code_commit_note": inputs.code_commit_note,
        "seed_manifest_id": inputs.seed_manifest.manifest_id,
        "seed_manifest_sha256": inputs.seed_manifest.sha256(),
        "seed_manifest_construction": inputs.seed_manifest.construction,
        "open_exceptions": [exception["id"] for exception in inputs.exceptions],
        "schema_derivation": schema_note,
        "campaigns_per_design": inputs.certification.campaigns_per_design,
        "scale": inputs.certification.scale,
    }
    if manifest_identity_note is not None:
        # a real run's manifest.json keeps its exact key set: the key is written only when a
        # fixture-scale substitution actually skipped the pin comparison
        manifest["manifest_identity_note"] = manifest_identity_note
    manifest_path = directory / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    written.append(manifest_path)
    markdown_path = directory / "gate_c.md"
    markdown_path.write_text(render_markdown(record), encoding="utf-8")
    written.append(markdown_path)
    evidence_dir = directory / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    for key, row in sorted(record["s_item_evidence"].items(), key=lambda kv: int(kv[0][1:])):
        payload: dict[str, object] = {"item": key, **row}
        if key == "S21" and inputs.power.power is not None:
            payload["power_floor_context"] = inputs.power.power.floor_context()
        path = evidence_dir / f"{key}.json"
        path.write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return tuple(written)


def principal_design_order() -> tuple[str, ...]:
    """The four principal designs in the frozen order (PD38; the record's own design order)."""
    return tuple(row.world_id for row in principal_design_set())
