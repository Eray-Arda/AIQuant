"""``python -m aiquant.engine.fixture_report``: stable output hash of the reference engine.

Behind ``make fixtures`` (plan WP3: "output hashes are stable across two runs", [G p.33]).

1. Checks ``MANIFEST.sha256`` (the hand fixtures are protected from accidental edits).
2. Loads every fixture; a fixture whose scenario is rejected prints the rejection code instead
   of a hash (fixture 13 must give ``DOUBLE_COUNTED_DIVIDEND``).
3. Runs every accepted scenario through the reference simulator **twice in-process** and fails if
   the two canonical outputs differ.
4. Prints one SHA-256 per fixture and an overall hash over ``name:hash`` lines. Because the
   reference ledger is exact and serialised as exact fractions, the hash does not depend on the
   platform; running the command again must print the same ``OVERALL`` line.

Exit status 0 only if the manifest is intact and every run was reproducible.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections.abc import Sequence
from pathlib import Path

from aiquant.engine.canonical import events_hash
from aiquant.engine.errors import ScenarioError
from aiquant.engine.ref_simulator import simulate
from aiquant.engine.scenario import load_scenario

DEFAULT_FIXTURE_DIR = Path("tests/fixtures/hand/wp3")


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


def run(fixture_dir: Path) -> tuple[list[str], list[str]]:
    """Return (report lines, problems). Each fixture is simulated twice and compared."""
    problems = manifest_problems(fixture_dir)
    lines: list[str] = []
    hashes: list[str] = []
    for path in sorted(fixture_dir.glob("*.yaml")):
        try:
            scenario = load_scenario(path)
        except ScenarioError as error:
            lines.append(f"{path.stem}  REJECTED {error.code}")
            hashes.append(f"{path.stem}:REJECTED:{error.code}")
            continue
        first = events_hash(simulate(scenario).events)
        second = events_hash(simulate(load_scenario(path)).events)
        if first != second:
            problems.append(f"{path.stem}: two runs produced different hashes")
        lines.append(f"{path.stem}  {first}")
        hashes.append(f"{path.stem}:{first}")
    overall = hashlib.sha256("\n".join(hashes).encode("utf-8")).hexdigest()
    lines.append(f"OVERALL  {overall}")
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
