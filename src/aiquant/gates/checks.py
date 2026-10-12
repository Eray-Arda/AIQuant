"""The checks the gate records perform, and the manifest verification that precedes them.

[G p.2] requires the phase record to carry **"the checks performed"**. This module makes that a
measurement rather than a transcription: the record re-runs the committed, manifest-locked,
independent oracle scripts of the work packages whose evidence it rests on, and records for each one

* the manifest verification first (every ``<sha256>  <name>`` line of the fixture's
  ``MANIFEST.sha256`` re-hashed in pure Python — the same guard ``make oracles`` applies, and the
  proof that the count below was produced on the frozen fixture, not on an edited copy),
* the exit status, the success marker line, the check count and any named pins the script prints,
* the SHA-256 of the script's standard output, so the observation is reproducible byte for byte.

A check that exits non-zero, that omits its marker, or whose count/pin pattern does not match raises
:class:`~aiquant.gates.errors.GateAError`: a Gate A record is never written from a check that did
not pass. No shell is used anywhere; the argument vector is a constant plus the interpreter.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from aiquant.gates.errors import GateAError

__all__ = [
    "CHECKS",
    "CHECK_BY_ID",
    "CheckResult",
    "CheckSpec",
    "ManifestResult",
    "check_result_json",
    "execute_check",
    "manifest_result_json",
    "run_check",
    "run_checks",
    "verify_manifest",
]

#: The label recorded for the interpreter in ``argv`` (a host path is never published).
INTERPRETER_LABEL: Final = "python"

#: A ``MANIFEST.sha256`` line: the digest, two spaces, the file name (the ``sha256sum`` format).
_MANIFEST_LINE: Final = re.compile(r"^([0-9a-f]{64})\s{2}(.+)$")

#: The harness's own timeout for one oracle (all of them finish in seconds; this is a hang guard).
CHECK_TIMEOUT_S: Final = 900.0


@dataclass(frozen=True, slots=True)
class ManifestResult:
    """The outcome of re-hashing every file a fixture's ``MANIFEST.sha256`` lists."""

    path: str
    sha256: str
    files: int


@dataclass(frozen=True, slots=True)
class CheckSpec:
    """One committed oracle the record runs.

    Attributes:
        id: the record's name for the check.
        argv: the arguments after the interpreter (a ``-m`` module form or a script path).
        success_marker: a substring that must appear in the standard output.
        evidence: repository-relative paths the check asserts over, content-pinned by SHA-256.
        manifests: fixture directories whose ``MANIFEST.sha256`` is verified before the run.
        count_pattern: an optional pattern whose first group is the check count.
        pins: named ``(name, pattern)`` pairs whose first group is a value the check prints.
    """

    id: str
    argv: tuple[str, ...]
    success_marker: str
    evidence: tuple[str, ...]
    manifests: tuple[str, ...] = ()
    count_pattern: str | None = None
    pins: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class CheckResult:
    """What one check actually produced (never a paraphrase)."""

    id: str
    argv: tuple[str, ...]
    evidence_sha256: tuple[tuple[str, str], ...]
    manifests: tuple[ManifestResult, ...]
    exit_code: int
    checks: int | None
    pins: tuple[tuple[str, str], ...]
    marker: str
    stdout_sha256: str


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_manifest(manifest_path: Path) -> ManifestResult:
    """Re-hash every file a ``MANIFEST.sha256`` lists and refuse on any mismatch.

    Args:
        manifest_path: the manifest inside the fixture directory it guards.

    Returns:
        The manifest's own digest and the number of files it verified.

    Raises:
        GateAError: the manifest is absent, has no usable line, or a listed file is missing or has
            a different digest (never a warning: the frozen fixture is the evidence).
    """
    if not manifest_path.is_file():
        raise GateAError(f"the fixture manifest is absent: {manifest_path}")
    directory = manifest_path.parent
    entries: list[tuple[str, str]] = []
    missing: list[str] = []
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        match = _MANIFEST_LINE.match(line)
        if match is None:
            raise GateAError(f"{manifest_path}: unparsable manifest line {line!r}")
        entries.append((match.group(2), match.group(1)))
    if not entries:
        raise GateAError(f"{manifest_path}: the manifest lists no file")
    for name, expected in entries:
        target = directory / name
        if not target.is_file():
            missing.append(f"{name} (absent)")
            continue
        live = _sha256_file(target)
        if live != expected:
            missing.append(f"{name} (manifest {expected[:12]}..., live {live[:12]}...)")
    if missing:
        joined = ", ".join(missing[:8])
        more = "" if len(missing) <= 8 else f" and {len(missing) - 8} more"
        raise GateAError(f"{manifest_path}: the fixture is not the frozen one: {joined}{more}")
    return ManifestResult(
        path=manifest_path.as_posix(),
        sha256=_sha256_file(manifest_path),
        files=len(entries),
    )


def _match_first(pattern: str, text: str, what: str, check_id: str) -> str:
    found = re.search(pattern, text, re.MULTILINE)
    if found is None:
        raise GateAError(f"check {check_id!r}: the output carries no {what} matching {pattern!r}")
    return found.group(1)


def execute_check(
    spec: CheckSpec, repo_root: Path, python: str | None = None
) -> tuple[CheckResult, str]:
    """Verify the manifests, run one oracle, and return its result **and** its captured stdout.

    The Gate B record needs the standard output itself (the ledger replays publish their readings
    there, ``src/aiquant/gates/crypto_checks.py``), while publishing exactly the same
    :class:`CheckResult` both gates serialize. ``run_check`` is this function's first half, so the
    two paths cannot drift apart.

    Raises:
        GateAError: a manifest mismatch, a missing evidence file, a non-zero exit, an absent
            success marker, or a count/pin pattern that does not match.
    """
    evidence: list[tuple[str, str]] = []
    for relative in spec.evidence:
        path = repo_root / relative
        if not path.is_file():
            raise GateAError(f"check {spec.id!r}: the evidence file is absent: {relative}")
        evidence.append((relative, _sha256_file(path)))
    manifests = tuple(verify_manifest(repo_root / m / "MANIFEST.sha256") for m in spec.manifests)
    interpreter = python or sys.executable
    completed = subprocess.run(  # noqa: S603  (constant argument vector, no shell)
        [interpreter, *spec.argv],
        cwd=repo_root,
        capture_output=True,
        check=False,
        timeout=CHECK_TIMEOUT_S,
    )
    stdout = completed.stdout.decode("utf-8", errors="replace")
    if completed.returncode != 0:
        tail = "\n".join(stdout.splitlines()[-12:])
        raise GateAError(f"check {spec.id!r} exited {completed.returncode}; last lines:\n{tail}")
    if spec.success_marker not in stdout:
        raise GateAError(f"check {spec.id!r}: the success marker {spec.success_marker!r} is absent")
    checks: int | None = None
    if spec.count_pattern is not None:
        checks = int(_match_first(spec.count_pattern, stdout, "check count", spec.id))
    pins = tuple(
        (name, _match_first(pattern, stdout, f"pin {name!r}", spec.id))
        for name, pattern in spec.pins
    )
    return (
        CheckResult(
            id=spec.id,
            argv=(INTERPRETER_LABEL, *spec.argv),
            evidence_sha256=tuple(evidence),
            manifests=manifests,
            exit_code=completed.returncode,
            checks=checks,
            pins=pins,
            marker=spec.success_marker,
            stdout_sha256=hashlib.sha256(completed.stdout).hexdigest(),
        ),
        stdout,
    )


def run_check(spec: CheckSpec, repo_root: Path, python: str | None = None) -> CheckResult:
    """Verify the manifests, run one oracle, and record exactly what it produced.

    Raises:
        GateAError: a manifest mismatch, a missing evidence file, a non-zero exit, an absent
            success marker, or a count/pin pattern that does not match.
    """
    return execute_check(spec, repo_root, python)[0]


def run_checks(
    specs: Sequence[CheckSpec] | None = None,
    repo_root: Path | None = None,
    python: str | None = None,
) -> tuple[CheckResult, ...]:
    """Run every check in order (the order is the record's order; it is never re-sorted)."""
    root = Path.cwd() if repo_root is None else repo_root
    chosen = CHECKS if specs is None else specs
    return tuple(run_check(spec, root, python) for spec in chosen)


def manifest_result_json(result: ManifestResult) -> dict[str, Any]:
    """The published form of a manifest verification."""
    return {"path": result.path, "sha256": result.sha256, "files": result.files}


def check_result_json(result: CheckResult) -> dict[str, Any]:
    """The published form of one check: what ran, over what, and what it produced."""
    return {
        "id": result.id,
        "argv": list(result.argv),
        "evidence_sha256": dict(result.evidence_sha256),
        "manifests": [manifest_result_json(item) for item in result.manifests],
        "exit_code": result.exit_code,
        "checks": result.checks,
        "pins": dict(result.pins),
        "marker": result.marker,
        "stdout_sha256": result.stdout_sha256,
    }


def _script(
    id: str,
    fixture: str,
    script: str,
    **kwargs: Any,
) -> CheckSpec:
    """A check that runs one fixture's ``verify_oracle.py`` (or its derivation verifier)."""
    directory = f"tests/fixtures/hand/{fixture}"
    return CheckSpec(
        id=id,
        argv=(f"{directory}/{script}",),
        evidence=(f"{directory}/{script}", f"{directory}/MANIFEST.sha256"),
        manifests=(directory,),
        **kwargs,
    )


#: The checks, in the record's order: the A1 engine evidence (WP3, the runner, the account path),
#: the A2 PIT evidence (WP7, D79) and the A3 recipe/recipe-comparison evidence (WP8-WP12).
CHECKS: Final[tuple[CheckSpec, ...]] = (
    _script(
        "wp3_fixture_derivations",
        "wp3",
        "verify_derivations.py",
        success_marker="ALL PASS:",
        count_pattern=r"^ALL PASS: (\d+) files",
    ),
    CheckSpec(
        id="engine_fixture_pins",
        argv=("-m", "aiquant.engine.fixture_report"),
        success_marker="OVERALL_LEGACY18",
        evidence=(
            "src/aiquant/engine/fixture_report.py",
            "tests/fixtures/hand/wp3/MANIFEST.sha256",
        ),
        manifests=("tests/fixtures/hand/wp3",),
        pins=(
            ("overall_legacy18", r"^OVERALL_LEGACY18\s+([0-9a-f]{64})$"),
            ("overall", r"^OVERALL\s+([0-9a-f]{64})$"),
        ),
    ),
    _script("wp3_u23_fixtures", "wp3_u23", "verify_oracle.py", success_marker="ALL AGREE:"),
    _script(
        "runner_fixtures",
        "runner",
        "verify_oracle.py",
        success_marker="OK: every expected value",
        count_pattern=r"^verify_oracle \(runner\): (\d+) checks$",
    ),
    _script(
        "runner_account_fixtures",
        "runner_account",
        "verify_oracle.py",
        success_marker="OK: calendar",
        count_pattern=r"^verify_oracle \(runner_account\): (\d+) checks$",
    ),
    _script(
        "wp7_pit_fixtures",
        "wp7",
        "verify_oracle.py",
        success_marker="OK: every fixture value agrees",
        count_pattern=r"^checks run: (\d+)$",
    ),
    _script(
        "d79_discontinuity_fixtures",
        "d79",
        "verify_oracle.py",
        success_marker="ALL AGREE",
        count_pattern=r"^checks: (\d+)$",
    ),
    _script(
        "wp8_universe_fixtures",
        "wp8",
        "verify_oracle.py",
        success_marker="ALL WP8 FIXTURES AGREE",
        count_pattern=r"^(\d+) checks$",
    ),
    _script(
        "wp9_momentum_fixtures",
        "wp9",
        "verify_oracle.py",
        success_marker="OK: all",
        count_pattern=r"^OK: all (\d+) checks passed$",
    ),
    _script(
        "wp10_lowvol_fixtures",
        "wp10",
        "verify_oracle.py",
        success_marker="ALL WP10 ORACLE CHECKS AGREE",
        count_pattern=r"^checks run: (\d+)$",
    ),
    _script(
        "wp11_accounting_fixtures",
        "wp11",
        "verify_oracle.py",
        success_marker="ALL WP11 ORACLE CHECKS AGREE",
        count_pattern=r"^checks run: (\d+)$",
    ),
    _script(
        "wp12_reconciliation_fixtures",
        "wp12",
        "verify_oracle.py",
        success_marker="ALL WP12 ORACLE CHECKS AGREE",
        count_pattern=r"^checks run: (\d+)$",
    ),
)

#: The checks by id (a caller names a check; an unknown id raises).
CHECK_BY_ID: Final[Mapping[str, CheckSpec]] = {spec.id: spec for spec in CHECKS}
