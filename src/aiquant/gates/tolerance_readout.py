"""``python -m aiquant.gates.tolerance_readout``: the pb4 report's published tolerance block.

The Gate B record must state the parity tolerance **actually applied** and the materiality cap
check ([G p.19]; PD13 v2/D85). ``aiquant.crypto.ledger_cli --fixture pb4`` prints only the event
count, the applied tolerance and the verdict, so this read-out asks the committed PB4 report for
the rest of its published block — ``sum_of_per_event_bounds``, ``materiality_cap``,
``mean_account_equity``, ``applied_total_tolerance``, ``per_event_bounds_satisfied``,
``cap_exceeded``, ``unexplained_events`` — and prints it as one canonical JSON line plus the
report's digest.

This module **computes nothing**: it runs :func:`aiquant.crypto.ledger.pb4_report.
pb4_fixture_report` over the manifest-locked fixture world and serialises what the report
publishes (exact fractions as strings, sorted keys), so the record's cap arithmetic is a parsed
measurement rather than an assumption about the fixture's equity. The fixture manifest guard is
applied by the check harness before this command runs (``aiquant.gates.checks``), exactly as for
the replays.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from aiquant.crypto.ledger.errors import LedgerError
from aiquant.crypto.ledger.pb4_report import PB4_FIXTURE_DIR, pb4_fixture_report

__all__ = ["READOUT_MARKER", "main", "readout_payload"]

#: The greppable marker every successful read-out prints (the check's success marker).
READOUT_MARKER = "PB4_TOLERANCE_READOUT"

#: The spec path the report is built against (the repository default).
DEFAULT_SPEC_PATH = Path("specs/crypto_spec.yaml")


def readout_payload(fixture_dir: Path | str, spec_path: Path | str) -> Mapping[str, Any]:
    """The pb4 report's tolerance block and digest, as JSON-safe values.

    Raises:
        LedgerError: the fixture world or the spec cannot be read (the report's own refusal).
    """
    report = pb4_fixture_report(fixture_dir, spec_path=spec_path)
    tolerance = report.items["tolerance"]
    return {
        "digest": report.digest,
        "tolerance": {str(key): _jsonable(value) for key, value in sorted(tolerance.items())},
    }


def _jsonable(value: Any) -> Any:
    """Fractions and tuples as strings/lists, so ``json.dumps`` never emits a float."""
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return str(value) if not isinstance(value, (bool, int)) else value


def main(argv: Sequence[str] | None = None) -> int:
    """Print the read-out. Exit status 0 on success, 2 on a refusal."""
    fixture_dir = Path(argv[1]) if argv is not None and len(argv) > 1 else PB4_FIXTURE_DIR
    spec_path = Path(argv[2]) if argv is not None and len(argv) > 2 else DEFAULT_SPEC_PATH
    try:
        payload = readout_payload(fixture_dir, spec_path)
    except LedgerError as error:
        sys.stderr.write(f"REFUSED: {error}\n")
        return 2
    sys.stdout.write(f"{READOUT_MARKER}\n{json.dumps(payload, sort_keys=True)}\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
