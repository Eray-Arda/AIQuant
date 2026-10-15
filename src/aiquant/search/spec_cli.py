"""``make search-spec``: validate ``specs/search_spec.yaml`` and print its canonical SHA-256.

Default mode serves C0a and any review: the file must be format-valid, and the command prints the
path, status, spec version, canonical SHA-256 and the parameter/unresolved counts. A ``DRAFT_v1``
file prints normally, because the plan's ``search-spec`` target validates and prints while the
refusal is a campaign-entry matter (plan_phase0c section 8; specs/c0_design.md ambiguity 1).

``--require-frozen`` is the campaign entry used by the later ``make calibrate``: it calls the
loader's :func:`aiquant.search.spec.require_frozen` and exits 2 with the refusal message when the
status is not ``FROZEN_STATUS`` (``FROZEN_v4``; the earlier frozen versions are superseded). The
command reads
no network and no data/ files; the output is a pure
function of the spec file (determinism: two runs print the same hash).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from aiquant.search.spec import (
    DEFAULT_SPEC_PATH,
    FROZEN_STATUS,
    SearchSpecError,
    iter_parameters,
    load_search_spec,
    require_frozen,
)

__all__ = ["EXIT_OK", "EXIT_REFUSED", "main"]

EXIT_OK: int = 0
EXIT_REFUSED: int = 2
_REFUSED_HINT: str = (
    f"campaign use: refused unless metadata.status is {FROZEN_STATUS} "
    "(enforce with --require-frozen)"
)


def main(argv: Sequence[str] | None = None) -> int:
    """Validate the spec and print its canonical hash; refuse campaign use unless frozen."""
    parser = argparse.ArgumentParser(
        prog="python -m aiquant.search.spec_cli",
        description="Validate specs/search_spec.yaml and print its canonical SHA-256.",
    )
    parser.add_argument(
        "--spec",
        type=Path,
        default=DEFAULT_SPEC_PATH,
        help="path to the search spec (default: specs/search_spec.yaml)",
    )
    parser.add_argument(
        "--require-frozen",
        action="store_true",
        help=f"campaign entry: refuse any status other than {FROZEN_STATUS} (exit 2)",
    )
    args = parser.parse_args(argv)
    spec_path: Path = args.spec
    try:
        spec = load_search_spec(spec_path)
        if args.require_frozen:
            require_frozen(spec)
    except (SearchSpecError, OSError) as exc:
        sys.stderr.write(f"REFUSED: {exc}\n")
        return EXIT_REFUSED
    leaves = list(iter_parameters(spec.tree))
    n_parameters = sum(1 for _, node in leaves if "value" in node)
    n_unresolved = sum(1 for _, node in leaves if "unresolved" in node)
    lines = [
        f"spec: {spec_path}",
        f"status: {spec.value('metadata.status')}",
        f"spec_version: {spec.value('metadata.spec_version')}",
        f"sha256: {spec.sha256}",
        f"parameters: {n_parameters} (unresolved: {n_unresolved})",
        f"campaign use: ALLOWED ({FROZEN_STATUS})" if args.require_frozen else _REFUSED_HINT,
    ]
    sys.stdout.write("".join(line + "\n" for line in lines))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
