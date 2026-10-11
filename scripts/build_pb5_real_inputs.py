"""Merge the PB1 per-pass archive manifests into the PB5 real run's klines manifest.

Guide basis: [G p.7] (``source_snapshot`` evidence), [G p.32] (storage/compute discipline:
committed aggregates, gitignored detail). Design: ``specs/pb5_design.md`` sections 4.5/4.6.

PB1 acquired the archive in five passes, each writing its own ``archive_manifest.json`` under
``data/reports/pb1/<pass>/`` (klines monthly, daily files for the incomplete month, fundingRate,
markPriceKlines, spot klines for the BTC/ETH carry legs). The PB5 real run reads **one** klines
manifest carrying both the ``um_klines`` entries (monthly + daily) and the ``spot_klines`` entries
-- the [G p.16] carry's spot tape and the carry arms' lots are refused without them -- while
funding and marks already have one manifest per pass.

This script merges the klines/daily/spot passes into
``data/reports/pb5/inputs/klines_manifest.json``:

    uv run python scripts/build_pb5_real_inputs.py

The merged document keeps the ``pb1_archive_manifest_v1`` shape the readers expect (``provider``
plus ``entries``, each entry keeping its ``feed``/``symbol``/``period``/``snapshot_id``/``sha256``)
and adds a ``sources`` block pinning each input manifest's path, sha256 and own generation header,
so the run's identity block traces back to the PB1 acquisition evidence. The output is a pure
function of the inputs (no timestamp; entries sorted by feed, symbol and period, which for one
symbol is chronological): re-running it over the same evidence is byte-identical. ``data/`` is
gitignored, so this script is the reproduction command; nothing it writes is committed.

    uv run python scripts/build_pb5_real_inputs.py --pb1-dir <dir> --out <file>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

#: The PB1 passes whose entries the klines manifest must carry, in a fixed order.
PASSES: tuple[str, ...] = ("klines", "daily", "spot")

#: The feed names the PB5 readers filter on; an unexpected feed would silently vanish from the run.
KLINES_FEEDS: frozenset[str] = frozenset({"um_klines", "spot_klines"})

DEFAULT_PB1_DIR = Path("data/reports/pb1")
DEFAULT_OUT = Path("data/reports/pb5/inputs/klines_manifest.json")


class MergeError(Exception):
    """The inputs cannot be merged without inventing evidence."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_pass(pb1_dir: Path, name: str) -> tuple[Path, dict[str, Any]]:
    path = pb1_dir / name / "archive_manifest.json"
    if not path.is_file():
        raise MergeError(f"the {name} pass manifest is missing: {path}")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise MergeError(f"{path}: not JSON ({error})") from None
    if not isinstance(document, dict):
        raise MergeError(f"{path}: the manifest must be a JSON object")
    entries = document.get("entries")
    if not isinstance(entries, list) or not entries:
        raise MergeError(f"{path}: no entries list")
    return path, document


def merge_manifests(
    payloads: Sequence[tuple[str, str, str, Mapping[str, Any]]],
) -> dict[str, Any]:
    """Merge ``(pass_name, display_path, sha256, manifest)`` tuples into a deterministic document.

    Pure: the caller hashes the input files, so the merged document is a function of the evidence
    alone (the ``display_path`` is the pass directory's stable name, never a machine's absolute
    path), and rebuilding it in any checkout is byte-identical.

    The provider must agree across inputs (a mixed-provider merge would point the raw-zone lookup
    at two different segments), every entry must carry the reader's ``symbol``/``snapshot_id``/
    ``feed`` fields, and every feed must be one the PB5 klines reader filters on: a pass that
    silently vanished from the run would turn the run's inputs into a subset of what was acquired.
    A ``snapshot_id`` seen twice is refused (the passes partition the feed/symbol/period key space;
    a repeat would feed the same evidence twice), as is a malformed failures list.

    Raises:
        MergeError: a contradiction or a malformed entry; nothing is inferred or dropped.
    """
    providers: set[str] = set()
    entries: list[dict[str, Any]] = []
    failures: list[Any] = []
    seen: dict[str, str] = {}
    sources: list[dict[str, Any]] = []
    for pass_name, source_path, source_sha256, document in payloads:
        provider = document.get("provider")
        if not isinstance(provider, str) or not provider:
            raise MergeError(f"{source_path}: no provider")
        providers.add(provider)
        pass_entries = document["entries"]
        for index, entry in enumerate(pass_entries):
            if not isinstance(entry, dict):
                raise MergeError(f"{source_path}: entry {index} is not a JSON object")
            for field in ("symbol", "snapshot_id", "feed"):
                if not isinstance(entry.get(field), str) or not entry[field]:
                    raise MergeError(f"{source_path}: entry {index} has no {field}")
            feed = str(entry["feed"])
            if feed not in KLINES_FEEDS:
                raise MergeError(
                    f"{source_path}: entry {index} has feed {feed!r}, not one of "
                    f"{sorted(KLINES_FEEDS)} (the PB5 klines reader would silently skip it)"
                )
            snapshot_id = str(entry["snapshot_id"])
            if snapshot_id in seen:
                raise MergeError(
                    f"{snapshot_id} appears in two passes ({seen[snapshot_id]} and {source_path}); "
                    "the same evidence is never merged twice"
                )
            seen[snapshot_id] = source_path
            entries.append(dict(entry))
        pass_failures = document.get("failures", [])
        if not isinstance(pass_failures, list):
            raise MergeError(f"{source_path}: failures is not a list")
        failures.extend(pass_failures)
        sources.append(
            {
                "pass": pass_name,
                "manifest": source_path,
                "sha256": source_sha256,
                "schema": document.get("schema"),
                "adapter_commit": document.get("adapter_commit"),
                "generated_at_utc": document.get("generated_at_utc"),
                "entries": len(pass_entries),
                "failures": len(pass_failures),
            }
        )
    if len(providers) != 1:
        raise MergeError(f"the inputs disagree on provider: {sorted(providers)}")
    entries.sort(key=lambda entry: (entry["feed"], entry["symbol"], str(entry.get("period", ""))))
    return {
        "schema": "pb1_archive_manifest_v1",
        "provider": providers.pop(),
        "entries": entries,
        "failures": failures,
        "sources": sources,
        "merged_by": "scripts/build_pb5_real_inputs.py",
    }


def build(pb1_dir: Path, out: Path) -> dict[str, Any]:
    """Merge the klines/daily/spot passes under ``pb1_dir`` and write ``out`` (deterministic)."""
    payloads = [_load_pass(pb1_dir, name) for name in PASSES]
    quadruples = [
        (name, f"{name}/archive_manifest.json", _sha256_file(path), document)
        for name, (path, document) in zip(PASSES, payloads, strict=True)
    ]
    merged = merge_manifests(quadruples)
    feeds: dict[str, int] = {}
    for entry in merged["entries"]:
        feeds[entry["feed"]] = feeds.get(entry["feed"], 0) + 1
    missing = sorted(KLINES_FEEDS - set(feeds))
    if missing:
        raise MergeError(f"the merged manifest carries no {missing} entry; the run would refuse")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(merged, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    merged["_counts"] = {"entries": len(merged["entries"]), "feeds": feeds}
    return merged


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pb1-dir", type=Path, default=DEFAULT_PB1_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    try:
        merged = build(args.pb1_dir, args.out)
    except MergeError as error:
        sys.stderr.write(f"FAILED: {error}\n")
        return 1
    sys.stdout.write(
        f"wrote {args.out}\nsha256={_sha256_file(args.out)}\n"
        f"entries={merged['_counts']['entries']} feeds={merged['_counts']['feeds']} "
        f"failures={len(merged['failures'])} sources={len(merged['sources'])}\n"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
