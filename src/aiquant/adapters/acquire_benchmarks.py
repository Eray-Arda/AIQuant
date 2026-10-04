"""Command line entry point: acquire the frozen public benchmarks into the raw zone.

``python -m aiquant.adapters.acquire_benchmarks --user-agent "<identifying string>"``

The User-Agent is required (flag or environment variable ``AIQUANT_USER_AGENT``) and never
defaulted: it identifies the operator to the vendors [G p.5]. Raw files go to ``data/raw`` and
the registry to ``data/registry.sqlite`` by default (both gitignored). Uncommitted adapter,
storage or registry code is refused unless ``--allow-dirty`` is passed (the snapshot then records
``<sha>-dirty``). A failing source does not stop the others; the exit status is 1 if any failed.
Design: ``specs/wp5_design.md`` section 5.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from aiquant.adapters.errors import AdapterError
from aiquant.adapters.french import FrenchAcquisition, acquire_french
from aiquant.adapters.http import HttpClient, HttpClientConfig
from aiquant.adapters.jkp import JkpAcquisition, acquire_jkp
from aiquant.adapters.osap import OsapAcquisition, acquire_osap, acquire_osap_units_evidence
from aiquant.adapters.provenance import adapter_commit
from aiquant.registry.sqlite_events import Registry, SourceSnapshot
from aiquant.storage.snapshot import SnapshotStore

__all__ = ["main"]

_SOURCES = ("french", "osap", "jkp")


def _line(snapshot: SourceSnapshot, name: str) -> str:
    return (
        f"  {snapshot.snapshot_id}  sha256={snapshot.sha256}  bytes={snapshot.byte_size}  "
        f"rows={snapshot.row_count}  file={name}\n    coverage: {snapshot.coverage}\n"
    )


def _report_french(result: FrenchAcquisition, out: Callable[[str], object]) -> None:
    notes = result.library_notes
    out(f"  library missing-code note: {notes.missing_codes}\n")
    out(f"  library FIZ/CIZ paragraphs: {len(notes.fiz_ciz_paragraphs)}\n")
    for item in result.items:
        out(_line(item.snapshot, item.name))
        if item.parsed is not None:
            out(f"    release {item.parsed.release_id}: {item.parsed.release_line}\n")
            out(f"    {item.parsed.copyright_line}\n")
            for block in item.parsed.blocks:
                out(
                    f"    block {block.index} {block.title!r} {block.frequency} rows="
                    f"{block.row_count} {block.first_key}..{block.last_key} "
                    f"missing_cells={block.missing.height} anomaly={block.layout_anomaly}\n"
                )


def _report_osap(result: OsapAcquisition, out: Callable[[str], object]) -> None:
    out(f"  release {result.release}\n")
    for item in result.items:
        out(_line(item.snapshot, item.name))


def _report_jkp(result: JkpAcquisition, out: Callable[[str], object]) -> None:
    for item in result.items:
        out(_line(item.snapshot, item.name))
    out(f"  risk-related names listed for usa: {list(result.low_risk_like_names)}\n")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the acquisition; returns 0 when every selected source succeeded, else 1."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-agent", default=None, help="identifying User-Agent (required)")
    parser.add_argument("--registry", type=Path, default=Path("data/registry.sqlite"))
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--only", choices=_SOURCES, action="append", default=None)
    parser.add_argument("--min-interval-s", type=float, default=1.0)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' when adapter/storage/registry code is uncommitted",
    )
    args = parser.parse_args(argv)

    user_agent: str | None = args.user_agent or os.environ.get("AIQUANT_USER_AGENT")
    if not user_agent:
        sys.stderr.write("error: --user-agent (or AIQUANT_USER_AGENT) is required\n")
        return 2
    selected: list[str] = args.only or list(_SOURCES)
    config = HttpClientConfig(user_agent=user_agent, min_interval_s=args.min_interval_s)
    try:
        commit = adapter_commit(args.repo_root, allow_dirty=args.allow_dirty)
    except AdapterError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    out = sys.stdout.write
    failed = False
    with Registry(args.registry) as registry, HttpClient(config) as client:
        store = SnapshotStore(registry, args.raw_root)
        out(f"adapter_commit={commit}\n")
        for source in selected:
            out(f"== {source}\n")
            try:
                if source == "french":
                    _report_french(acquire_french(store, client, adapter_commit=commit), out)
                elif source == "osap":
                    _report_osap(acquire_osap(store, client, adapter_commit=commit), out)
                    evidence = acquire_osap_units_evidence(store, client, adapter_commit=commit)
                    out(_line(evidence.snapshot, evidence.name))
                else:
                    _report_jkp(acquire_jkp(store, client, adapter_commit=commit), out)
            except Exception as exc:
                failed = True
                sys.stderr.write(f"FAILED {source}: {type(exc).__name__}: {exc}\n")
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
