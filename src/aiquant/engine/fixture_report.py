"""``python -m aiquant.engine.fixture_report``: stable output hash of the reference engine.

Behind ``make fixtures`` (plan WP3: "output hashes are stable across two runs", [G p.33]).

1. Checks ``MANIFEST.sha256`` (the hand fixtures are protected from accidental edits).
2. Loads every fixture and runs the reference simulator; a fixture that is rejected (at load, or
   at run time by the held-case rule C23) prints the rejection code instead of a hash (fixture 13
   must give ``DOUBLE_COUNTED_DIVIDEND``, fixtures 14 and 14b ``TERMINATED_WITHOUT_EVENT``).
3. Compares the outcome with the fixture's own ``expected.outcome``: a fixture expected ``ok`` that
   is rejected, or expected ``rejected`` that runs (or is rejected with another code), or whose
   engine labels differ from the fixture's ``labels``, is a PROBLEM. This is the only place besides
   the tests that reads ``expected``; the engines never do.
4. Runs every accepted scenario through the reference simulator **twice in-process** and fails if
   the two canonical outputs differ.
5. Prints one SHA-256 per fixture (of the event log) and an overall hash over
   ``name:hash:labels=<labels>`` lines (v1.1: the labels are part of a result, so a label change
   changes the overall hash although it leaves the event hashes alone). Because the
   reference ledger is exact and serialised as exact fractions, the hash does not depend on the
   platform; running the command again must print the same ``OVERALL`` line. The overall hash is
   pinned in ``tests/integration/test_wp3_golden_hash.py``.

   v1.3 (D69, D73): the directory now holds more fixtures than the 18 of conventions v1 to v1.2,
   so ``OVERALL`` covers the whole directory and changed with the new files. The hash of the
   original 18 is printed separately as ``OVERALL_LEGACY18`` (the same lines, restricted to the
   original names) and must stay ``4de5e9b0...``: the old fixtures' event hashes and labels did
   not move. A segmented run hashes its events plus its segment report (segments and account
   continuity, B34); an unsegmented run hashes its events only, as before.

Exit status 0 only if the manifest is intact, every run was reproducible and every outcome
matches the fixture's expectation.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aiquant.engine.canonical import events_hash
from aiquant.engine.errors import LedgerIdentityError, ScenarioError
from aiquant.engine.ref_simulator import SimulationResult, simulate
from aiquant.engine.scenario import Scenario, load_scenario, load_yaml_exact

DEFAULT_FIXTURE_DIR = Path("tests/fixtures/hand/wp3")

#: The 18 fixtures of conventions v1 to v1.2 (the set the pre-v1.3 OVERALL pin was computed over).
LEGACY_FIXTURES: tuple[str, ...] = (
    "01_cash_only",
    "02_one_asset",
    "03_two_assets_rebalance",
    "04_split",
    "05_cash_dividend",
    "05b_short_dividend_debit",
    "06_missing_quote",
    "07_terminal_event",
    "07b_terminal_event_unresolved",
    "08_drifted_weight_rebalance",
    "09_funded_long_short",
    "10_economic_spread",
    "11_short_borrow_cost_scenario",
    "11b_short_with_borrow_provenance",
    "12_unfilled_trade",
    "13_double_counted_dividend_trap",
    "14_terminated_quote_without_event",
    "14b_terminated_quote_targeted_without_event",
)


def result_hash(result: SimulationResult) -> str:
    """SHA-256 of a result: its events, plus the segment report of a segmented run (B34)."""
    if not result.segments:
        return events_hash(result.events)
    report: dict[str, Any] = {
        "type": "segment_report",
        "segments": list(result.segments),
        "account_continuity": result.account_continuity,
    }
    return events_hash([*result.events, report])


def manifest_problems(fixture_dir: Path) -> list[str]:
    """``sha256sum -c MANIFEST.sha256`` plus a check that every fixture file is listed."""
    manifest = fixture_dir / "MANIFEST.sha256"
    entries: dict[str, str] = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            entries[name.strip().lstrip("*")] = digest
    problems: list[str] = []
    for name, digest in sorted(entries.items()):
        path = fixture_dir / name
        if not path.is_file():
            problems.append(f"{name}: listed but missing")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: SHA-256 differs from MANIFEST.sha256")
    problems.extend(
        f"{path.name}: not listed in MANIFEST.sha256"
        for path in sorted(fixture_dir.glob("*.yaml"))
        if path.name not in entries
    )
    return problems


@dataclass(frozen=True)
class _Oracle:
    """What the fixture says about its own outcome (read here only to check it)."""

    outcome: str
    error_code: str | None
    labels: tuple[str, ...]


def _read_oracle(path: Path) -> _Oracle | str:
    """The fixture's expected outcome, or a problem text if it cannot be read."""
    try:
        doc = load_yaml_exact(path)
    except ScenarioError as error:
        return f"cannot read the fixture: {error}"
    expected = doc.get("expected") if isinstance(doc, Mapping) else None
    if not isinstance(expected, Mapping):
        return "the fixture has no expected block"
    outcome = expected.get("outcome")
    if outcome not in ("ok", "rejected"):
        return f"expected.outcome must be 'ok' or 'rejected', got {outcome!r}"
    code = expected.get("error_code")
    if outcome == "rejected" and not isinstance(code, str):
        return "a rejected fixture needs expected.error_code"
    labels = doc.get("labels", [])
    if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
        return "labels must be a list of strings"
    return _Oracle(outcome, code if outcome == "rejected" else None, tuple(labels))


def _simulate_fixture(path: Path) -> tuple[SimulationResult | None, str | None]:
    """(result, None) if the fixture runs, (None, rejection code) if it is rejected."""
    try:
        scenario: Scenario = load_scenario(path)
        return simulate(scenario), None
    except ScenarioError as error:
        return None, error.code


def run(fixture_dir: Path) -> tuple[list[str], list[str]]:
    """Return (report lines, problems). Each fixture is simulated twice and compared."""
    problems = manifest_problems(fixture_dir)
    lines: list[str] = []
    hashes: list[str] = []
    for path in sorted(fixture_dir.glob("*.yaml")):
        name = path.stem
        oracle = _read_oracle(path)
        if isinstance(oracle, str):
            problems.append(f"{name}: {oracle}")
        try:
            result, code = _simulate_fixture(path)
            again, code_again = _simulate_fixture(path)
        except LedgerIdentityError as error:
            problems.append(f"{name}: ledger identity failed: {error}")
            lines.append(f"{name}  LEDGER_IDENTITY_ERROR")
            hashes.append(f"{name}:LEDGER_IDENTITY_ERROR")
            continue
        if result is None:
            lines.append(f"{name}  REJECTED {code}")
            hashes.append(f"{name}:REJECTED:{code}")
            if code != code_again:
                problems.append(f"{name}: two runs were rejected with different codes")
            if isinstance(oracle, _Oracle):
                if oracle.outcome != "rejected":
                    problems.append(
                        f"{name}: expected outcome {oracle.outcome!r} but it was REJECTED {code}"
                    )
                elif code != oracle.error_code:
                    problems.append(f"{name}: rejected with {code}, expected {oracle.error_code}")
            continue
        digest = result_hash(result)
        if again is None or digest != result_hash(again):
            problems.append(f"{name}: two runs produced different hashes")
        if isinstance(oracle, _Oracle):
            if oracle.outcome != "ok":
                problems.append(
                    f"{name}: expected outcome {oracle.outcome!r} (error {oracle.error_code}) "
                    "but the run succeeded"
                )
            elif result.labels != oracle.labels:
                problems.append(
                    f"{name}: engine labels {list(result.labels)} differ from the fixture's "
                    f"{list(oracle.labels)}"
                )
        lines.append(f"{name}  {digest}")
        hashes.append(f"{name}:{digest}:labels={','.join(result.labels)}")
    overall = hashlib.sha256("\n".join(hashes).encode("utf-8")).hexdigest()
    lines.append(f"OVERALL  {overall}")
    legacy = [h for h in hashes if h.split(":", 1)[0] in LEGACY_FIXTURES]
    if len(legacy) == len(LEGACY_FIXTURES):
        legacy_overall = hashlib.sha256("\n".join(legacy).encode("utf-8")).hexdigest()
        lines.append(f"OVERALL_LEGACY18  {legacy_overall}")
    return lines, problems


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; returns the process exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--fixture-dir", type=Path, default=DEFAULT_FIXTURE_DIR)
    args = parser.parse_args(argv)
    lines, problems = run(args.fixture_dir)
    for line in lines:
        sys.stdout.write(line + "\n")
    for problem in problems:
        sys.stderr.write(f"PROBLEM: {problem}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
