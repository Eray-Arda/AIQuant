"""``make paper`` / ``make paper-check``: build or check the paper run's record (PD62).

The campaign CLI's shape (``aiquant.phase1.record_cli``): a flat parser with a ``--command``
selector. ``record`` loads the complete tape read-only, replays the frozen PB5 baseline rule set
day by day through the ledger engine and writes ``reports/paper/{paper_run.json,paper_run.md,
manifest.json}`` plus the gitignored detail file. ``check`` rebuilds everything in memory and
compares every byte; it uses the committed record's declared ``code_commit`` (an input) and refuses
when the paper sources' digest differs from the record's.

The tape is read-only and lives under ``--data-root``. In a linked worktree the gitignored data
directory stays in the main checkout, so pass it explicitly::

    uv run python -m aiquant.phase1.paper_cli --command record --allow-dirty \\
        --data-root /path/to/AIQuant/data

Exit codes: 0 ok, 1 check mismatch, 2 input missing, 3 refused (the campaign CLI's convention).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.inputs import LedgerParameters
from aiquant.crypto.spec import load_frozen_crypto_spec
from aiquant.phase1.paper import (
    ARTIFACT_NAMES,
    DEFAULT_REPORTS_DIR,
    DETAIL_NAME,
    DETAIL_SUBDIR,
    PAPER_RECORD_JSON,
    REPORTS_SUBDIR,
    PaperArtifacts,
    PaperRecordError,
    build_artifacts,
    check_artifacts,
    cross_check,
    paper_source_digest,
    read_seal_status,
    write_artifacts,
)
from aiquant.phase1.paper_engine import run_all_books
from aiquant.phase1.paper_tape import (
    PaperTape,
    PaperTapeError,
    load_paper_tape,
    paper_window,
)
from aiquant.runs.errors import RunnerError
from aiquant.runs.provenance import code_commit
from aiquant.search.spec import load_search_spec

__all__ = ["EXIT_FAILED", "EXIT_INPUT_MISSING", "EXIT_OK", "EXIT_REFUSED", "build_parser", "main"]

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_INPUT_MISSING: Final = 2
EXIT_REFUSED: Final = 3

_COMMANDS: Final = ("record", "check")
_REPO: Final = Path(__file__).resolve().parents[3]

#: The PB5 header's pinned venue snapshots (the PB1 acquisition's snapshot ids).
_EXCHANGE_SNAPSHOT: Final = "binance-920ed47417d1094b"
_SPOT_EXCHANGE_SNAPSHOT: Final = "binance-bcf36a7a19a29e4f"


def build_parser() -> argparse.ArgumentParser:
    """The flat parser (no subcommands; ``--check`` is an alias for ``--command check``)."""
    parser = argparse.ArgumentParser(
        prog="python -m aiquant.phase1.paper_cli",
        description=(
            "Build or check the paper run's record (PD62): the frozen PB5 baseline rule set "
            "replayed over the validation window through the ledger engine."
        ),
    )
    parser.add_argument("--command", default="record", choices=_COMMANDS)
    parser.add_argument("--check", action="store_true", help="alias for --command check")
    parser.add_argument(
        "--data-root",
        default=str(_REPO / "data"),
        help=(
            "the read-only data root (the tape, the PB2 log and the registry); in a linked "
            "worktree pass the main checkout's data directory"
        ),
    )
    parser.add_argument("--reports-dir", default=str(DEFAULT_REPORTS_DIR))
    parser.add_argument("--detail-dir", default=None, help="default: <data-root>/reports")
    parser.add_argument("--spec", default=str(_REPO / "specs/search_spec.yaml"))
    parser.add_argument("--crypto-spec", default=str(_REPO / "specs/crypto_spec.yaml"))
    parser.add_argument("--complete-manifest", default=None)
    parser.add_argument("--pb5-manifest", default=None)
    parser.add_argument("--funding-manifest", default=None)
    parser.add_argument("--mark-manifest", default=None)
    parser.add_argument("--membership-log", default=None)
    parser.add_argument("--exchange-info", default=None)
    parser.add_argument("--spot-exchange-info", default=None)
    parser.add_argument("--universe-report", default=str(_REPO / "reports/pb2/universe.json"))
    parser.add_argument("--phase1-record", default=str(_REPO / "reports/phase1/phase1_record.json"))
    parser.add_argument("--phase1-manifest", default=str(_REPO / "reports/phase1/manifest.json"))
    parser.add_argument("--shortlist", default=str(_REPO / "reports/phase1/shortlist_freeze.json"))
    parser.add_argument("--frozen-baselines", default=str(_REPO / "reports/pb5/baselines.json"))
    parser.add_argument(
        "--freeze-manifest", default=str(_REPO / "reports/pb5/baseline_freeze.json")
    )
    parser.add_argument("--code-commit", default=None, help="default: git rev-parse HEAD")
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<sha>-dirty' for uncommitted paper/ledger/baseline code",
    )
    return parser


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _data_paths(args: argparse.Namespace) -> dict[str, Path]:
    data = Path(args.data_root)
    return {
        "complete_manifest": Path(args.complete_manifest)
        if args.complete_manifest
        else data / "reports/pb1/census/staged/pb5_inputs_klines_manifest_with_backfill.json",
        "pb5_manifest": Path(args.pb5_manifest)
        if args.pb5_manifest
        else data / "reports/pb5/inputs/klines_manifest.json",
        "funding_manifest": Path(args.funding_manifest)
        if args.funding_manifest
        else data / "reports/pb1/funding/archive_manifest.json",
        "mark_manifest": Path(args.mark_manifest)
        if args.mark_manifest
        else data / "reports/pb1/mark/archive_manifest.json",
        "membership_log": Path(args.membership_log)
        if args.membership_log
        else data / "reports/pb2/membership_log.jsonl.gz",
        "exchange_info": Path(args.exchange_info)
        if args.exchange_info
        else data / f"raw/binance/{_EXCHANGE_SNAPSHOT}/exchangeInfo.json",
        "spot_exchange_info": Path(args.spot_exchange_info)
        if args.spot_exchange_info
        else data / f"raw/binance/{_SPOT_EXCHANGE_SNAPSHOT}/spotExchangeInfo.json",
        "detail_dir": Path(args.detail_dir) if args.detail_dir else data / "reports",
    }


def _frozen_note(tape: PaperTape) -> str:
    identity = tape.identity
    return (
        "tape/spec: the frozen artefact pins the PB5 inputs manifest 4bc5cee3… and FROZEN_v2; "
        f"the paper run reads the complete tape {identity.complete_manifest_sha256[:8]}… "
        f"(projection: {identity.projected_entries_in_span} entries, "
        f"{identity.daily_entries_in_span} daily entries in span, "
        f"{len(identity.monthly_entry_differences)} monthly differences against the PB5 "
        "manifest) and the current FROZEN_v3 spec (additive by its own written reason)."
    )


def _recorded_value(record_path: Path, key: str) -> str | None:
    if not record_path.is_file():
        return None
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if key == "code_commit":
        value = record.get("code_commit")
        return str(value) if value is not None else None
    identity = record.get("identity")
    if isinstance(identity, dict):
        value = identity.get("source_digest")
        return str(value) if value is not None else None
    return None


def _resolve_code_commit(args: argparse.Namespace, command: str, record_path: Path) -> str | None:
    if command == "check":
        recorded = _recorded_value(record_path, "code_commit")
        if recorded is None:
            raise PaperRecordError(f"{record_path}: the committed record carries no code commit")
        return recorded
    if args.code_commit is not None:
        return str(args.code_commit)
    try:
        return code_commit(_REPO, allow_dirty=args.allow_dirty)
    except RunnerError as error:
        raise PaperRecordError(str(error)) from error


def _build(args: argparse.Namespace, command: str) -> tuple[PaperArtifacts, object, Path, Path]:
    paths = _data_paths(args)
    reports_dir = Path(args.reports_dir)
    record_path = reports_dir / REPORTS_SUBDIR.name / PAPER_RECORD_JSON
    code = _resolve_code_commit(args, command, record_path)
    if code is None:
        raise PaperRecordError("no code commit is declared")
    source_digest = paper_source_digest(_REPO)
    if command == "check":
        recorded_digest = _recorded_value(record_path, "source_digest")
        if recorded_digest != source_digest:
            raise PaperRecordError(
                "the paper sources differ from the committed record's source digest "
                f"({recorded_digest!s:.12}… recorded, {source_digest[:12]}… present); the check "
                "cannot prove regeneration from the same code"
            )
    search_spec = load_search_spec(Path(args.spec))
    window = paper_window(search_spec)
    crypto_spec = load_frozen_crypto_spec(Path(args.crypto_spec))
    parameters = LedgerParameters.from_spec(crypto_spec)
    tape = load_paper_tape(
        window=window,
        data_root=Path(args.data_root),
        complete_manifest=paths["complete_manifest"],
        pb5_manifest=paths["pb5_manifest"],
        funding_manifest=paths["funding_manifest"],
        mark_manifest=paths["mark_manifest"],
        membership_log=paths["membership_log"],
        exchange_info=paths["exchange_info"],
        spot_exchange_info=paths["spot_exchange_info"],
        universe_report=Path(args.universe_report),
        phase1_record=Path(args.phase1_record),
        crypto_spec=Path(args.crypto_spec),
    )
    books = run_all_books(tape=tape, window=window, parameters=parameters)
    seal = read_seal_status(data_root=Path(args.data_root), shortlist_path=Path(args.shortlist))
    cross = cross_check(
        books=books,
        tape=tape,
        frozen_baselines=Path(args.frozen_baselines),
        frozen_manifest_note=_frozen_note(tape),
    )
    artifacts = build_artifacts(
        tape=tape,
        books=books,
        cross=cross,
        seal=seal,
        code_commit=code,
        crypto_spec=crypto_spec,
        search_spec=search_spec,
        parameters=parameters,
        frozen_baselines=Path(args.frozen_baselines),
        freeze_manifest=Path(args.freeze_manifest),
        shortlist_freeze=Path(args.shortlist),
        phase1_manifest=Path(args.phase1_manifest),
        source_digest=source_digest,
    )
    return artifacts, tape, reports_dir, paths["detail_dir"]


def main(argv: Sequence[str] | None = None) -> int:
    """The entry point: ``record`` writes, ``check`` compares; both print the artifact hashes."""
    args = build_parser().parse_args(argv)
    command = "check" if args.check else args.command
    try:
        artifacts, _tape, reports_dir, detail_dir = _build(args, command)
        if command == "check":
            mismatches = check_artifacts(artifacts, reports_dir, detail_dir)
            if mismatches:
                for mismatch in mismatches:
                    sys.stderr.write(f"MISMATCH: {mismatch}\n")
                return EXIT_FAILED
            for name in ARTIFACT_NAMES:
                raw = artifacts.files[name]
                sys.stdout.write(
                    f"check {REPORTS_SUBDIR.as_posix()}/{name} sha256={_sha256(raw)}\n"
                )
            detail_path = detail_dir / DETAIL_SUBDIR.name / DETAIL_NAME
            if detail_path.is_file():
                sys.stdout.write(
                    f"check {DETAIL_SUBDIR.as_posix()}/{DETAIL_NAME} "
                    f"sha256={_sha256(detail_path.read_bytes())}\n"
                )
            else:
                sys.stdout.write(
                    f"check {DETAIL_SUBDIR.as_posix()}/{DETAIL_NAME} absent (gitignored); the "
                    "record carries its digest\n"
                )
            sys.stdout.write("check: all artifacts match the regeneration\n")
            return EXIT_OK
        written = write_artifacts(artifacts, reports_dir, detail_dir)
        for path in written:
            raw = path.read_bytes()
            sys.stdout.write(f"wrote {path} sha256={_sha256(raw)}\n")
        sys.stdout.write("content assertions: passed\n")
        return EXIT_OK
    except (PaperTapeError, PaperRecordError, InputError, ValueError) as exc:
        sys.stderr.write(f"REFUSED: {exc}\n")
        return EXIT_REFUSED
    except (FileNotFoundError, OSError) as exc:
        sys.stderr.write(f"INPUT MISSING: {exc}\n")
        return EXIT_INPUT_MISSING


if __name__ == "__main__":
    raise SystemExit(main())
