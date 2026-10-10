"""The real-data world: normalized release tables, SEC records, split evidence (counts only).

Resolution (D35, [G p.7]: "Every run resolves all logical table names to exact snapshot IDs before
evaluation"): the release version is either named by the caller or the newest version present for
every table; each table is bound to the exact release id ``table@version``, the registry is asked to
resolve those ids (``storage.catalog.resolve_run``) and the parquet file digest is verified against
the release manifest before a row is read.

The world is the same ``RunnerWorld`` the synthetic run builds; the pieces that exist only in
production are the SEC security-type decisions (D57, D62: ``classify_security_type`` on the stored
SEC submissions), the identifier map (WP4), the bank/insurer flags (D59 U7: SimFin industry or the
first statement-family publish date before the decision date) and the split evidence detected from
the export (D41/D42: ``detect_splits`` and ``reconstruct_raw_close``).

:func:`cross_check_wp8_report` compares ``U`` and the post-screen ``N`` of every month with the
committed WP8 report when it was produced from the same release and the same spec (invariant I7).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final

import polars as pl

from aiquant.adapters.sec_submissions import FetchIndex, load_profiles
from aiquant.calendar import nyse
from aiquant.equity.corporate_actions import detect_splits, reconstruct_raw_close
from aiquant.equity.security_types import SecProfile, classify_security_type
from aiquant.registry.sqlite_events import Registry
from aiquant.runs.errors import InvariantViolationError, RunnerError
from aiquant.runs.results import Phase1Result
from aiquant.runs.world import (
    RunnerWorld,
    accepted_split_events_by_name,
    accepted_splits_by_name,
    first_row_dates,
)
from aiquant.storage.catalog import resolve_run
from aiquant.storage.snapshot import SnapshotStore, sha256_file

__all__ = [
    "BANK_INDUSTRY_IDS",
    "INSURER_INDUSTRY_IDS",
    "TABLES",
    "ReleaseSet",
    "build_real_world",
    "cross_check_wp8_report",
    "decision_dates_for",
    "latest_common_version",
    "resolve_releases",
]

TABLES: Final = (
    "simfin_company",
    "simfin_equity_bar",
    "simfin_identifier_map",
    "simfin_industry",
    "simfin_statement_version",
)
#: D59 U7: SimFin industries Banks (104002) and Insurance (104004, 104005, 104006, 104013).
BANK_INDUSTRY_IDS: Final = frozenset({104002})
INSURER_INDUSTRY_IDS: Final = frozenset({104004, 104005, 104006, 104013})
_FAMILY_BANK: Final = frozenset({"income-banks", "balance-banks"})
_FAMILY_INSURER: Final = frozenset({"income-insurance", "balance-insurance"})
_BAR_COLUMNS: Final = (
    "Ticker",
    "SimFinId",
    "security_id",
    "Date",
    "Close",
    "Volume",
    "Dividend",
    "quote_status",
    "missing_reason",
    "missing_detail",
)


@dataclass(frozen=True)
class ReleaseSet:
    """The exact releases of a run: ids, file paths, file digests, input snapshot ids."""

    version: str
    release_ids: Mapping[str, str]
    paths: Mapping[str, Path]
    sha256: Mapping[str, str]
    input_snapshot_ids: Mapping[str, tuple[str, ...]]
    run_manifest_data_version: str


def _versions_with_time(root: Path, table: str) -> dict[str, str]:
    versions: dict[str, str] = {}
    for manifest in sorted((root / table).glob("*/release.json")):
        versions[manifest.parent.name] = json.loads(manifest.read_text("utf-8"))["published_at_utc"]
    return versions


def latest_common_version(root: Path) -> str:
    """The newest version present for every table (by ``published_at_utc`` of the manifests)."""
    candidates: dict[str, str] | None = None
    for table in TABLES:
        versions = _versions_with_time(root, table)
        candidates = (
            versions
            if candidates is None
            else {k: v for k, v in candidates.items() if k in versions}
        )
    if not candidates:
        raise RunnerError("no release version exists for every table of the run")
    return max(candidates, key=lambda k: (candidates[k], k))


def resolve_releases(
    normalized_root: Path, registry_path: Path, version: str | None = None
) -> ReleaseSet:
    """Bind every logical table to its exact release id and verify the file digests.

    Raises:
        RunnerError: no common version, a release folder with more than one file.
        UnresolvedTableError: the registry does not know a release id.
        InvariantViolationError: a file digest differs from its release manifest.
    """
    chosen = version or latest_common_version(normalized_root)
    ids = {table: f"{table}@{chosen}" for table in TABLES}
    with Registry(registry_path) as registry:
        manifest = resolve_run(registry, ids)
    paths: dict[str, Path] = {}
    digests: dict[str, str] = {}
    snapshots: dict[str, tuple[str, ...]] = {}
    for table in TABLES:
        folder = normalized_root / table / chosen
        release = json.loads((folder / "release.json").read_text("utf-8"))
        files = release["files"]
        if len(files) != 1:
            raise RunnerError(f"{table}@{chosen}: expected exactly one file, found {len(files)}")
        path = folder / files[0]["path"]
        digest, _size = sha256_file(path)
        if digest != files[0]["sha256"]:
            raise InvariantViolationError(f"{path}: digest differs from the release manifest")
        paths[table] = path
        digests[table] = digest
        snapshots[table] = tuple(sorted(release["input_snapshot_ids"]))
    return ReleaseSet(
        version=chosen,
        release_ids=ids,
        paths=paths,
        sha256=digests,
        input_snapshot_ids=snapshots,
        run_manifest_data_version=manifest.data_version,
    )


def _first_publish_by_family(path: Path) -> tuple[dict[int, date], dict[int, date]]:
    statements = (
        pl.read_parquet(path, columns=["simfin_id", "source_family", "publish_date"])
        .filter(pl.col("publish_date").is_not_null())
        .group_by("simfin_id", "source_family")
        .agg(first=pl.col("publish_date").min())
    )
    bank: dict[int, date] = {}
    insurer: dict[int, date] = {}
    for sid, family, first in statements.sort("simfin_id", "source_family").iter_rows():
        target = bank if family in _FAMILY_BANK else insurer if family in _FAMILY_INSURER else None
        if target is not None and (int(sid) not in target or first < target[int(sid)]):
            target[int(sid)] = first
    return bank, insurer


def build_real_world(
    releases: ReleaseSet,
    *,
    sec_index_path: Path,
    registry_path: Path,
    raw_root: Path,
) -> tuple[RunnerWorld, dict[str, Any]]:
    """The :class:`RunnerWorld` of the real export and the SEC input facts for the header.

    Raises:
        InvariantViolationError: duplicate ``(SimFinId, Date)`` keys, a bar id that is not
            ``simfin:<SimFinId>``, a price table without dates.
    """
    bars = pl.read_parquet(releases.paths["simfin_equity_bar"], columns=list(_BAR_COLUMNS))
    if bars.select(pl.struct("SimFinId", "Date").is_duplicated().any()).item():
        raise InvariantViolationError("duplicate (SimFinId, Date) keys in the price table")
    mismatched = bars.filter(
        pl.col("security_id") != pl.concat_str(pl.lit("simfin:"), pl.col("SimFinId").cast(pl.Utf8))
    ).height
    if mismatched:
        raise InvariantViolationError(f"{mismatched} bar rows whose security_id is not simfin:<id>")
    bars = bars.sort(["SimFinId", "Date"])
    first_date, last_date = bars["Date"].min(), bars["Date"].max()
    if not isinstance(first_date, date) or not isinstance(last_date, date):
        raise InvariantViolationError("the price table has no dates")
    companies = (
        pl.read_parquet(releases.paths["simfin_company"])
        .select("SimFinId", "CIK", "IndustryId")
        .sort("SimFinId")
    )
    id_map = pl.read_parquet(releases.paths["simfin_identifier_map"])
    identifier_exclusion = {
        int(r["simfin_id"]): r["exclusion_reason"] for r in id_map.iter_rows(named=True)
    }
    bank_first, insurer_first = _first_publish_by_family(releases.paths["simfin_statement_version"])
    index = FetchIndex.load(sec_index_path)
    with Registry(registry_path) as registry:
        profiles: dict[int, SecProfile | None] = load_profiles(
            index, SnapshotStore(registry, raw_root)
        )
    cik_of: dict[int, int | None] = {}
    industry_of: dict[int, int | None] = {}
    for rec in companies.iter_rows(named=True):
        sid = int(rec["SimFinId"])
        cik_of[sid] = int(rec["CIK"]) if rec["CIK"] is not None else None
        industry_of[sid] = rec["IndustryId"]
    detection = detect_splits(bars)
    raw_close = reconstruct_raw_close(bars, detection)
    keys = tuple(sorted(cik_of))
    name_of = {key: f"simfin:{key}" for key in keys}

    def type_decision(key: int, day: date) -> tuple[str | None, str | None]:
        cik = cik_of[key]
        decision = classify_security_type(cik, profiles.get(cik) if cik else None, day)
        return decision.code, decision.basis

    def financial_class(key: int, day: date) -> str | None:
        industry = industry_of[key]
        if industry in BANK_INDUSTRY_IDS:
            return "bank"
        if industry in INSURER_INDUSTRY_IDS:
            return "insurer"
        bank = bank_first.get(key)
        if bank is not None and bank < day:
            return "bank"
        insurer = insurer_first.get(key)
        if insurer is not None and insurer < day:
            return "insurer"
        return None

    ciks = sorted({c for c in cik_of.values() if c is not None and c >= 1})
    statuses: dict[str, int] = {}
    for cik in ciks:
        entry = index.entries.get(f"{cik:010d}")
        label = "not_fetched" if entry is None else entry.status
        statuses[label] = statuses.get(label, 0) + 1
    facts: dict[str, Any] = {
        "sec_submissions_ciks": len(ciks),
        "sec_submissions_status_counts": dict(sorted(statuses.items())),
        "sec_submissions_complete": statuses.get("not_fetched", 0) == 0,
    }
    world = RunnerWorld(
        bars=bars.select(
            "SimFinId",
            "security_id",
            "Date",
            "Close",
            "Volume",
            "Dividend",
            "quote_status",
            "missing_reason",
            "missing_detail",
        ),
        raw_close=raw_close,
        keys=keys,
        name_of=name_of,
        type_decision=type_decision,
        identifier_exclusion=identifier_exclusion,
        financial_class=financial_class,
        export_first_date=first_date,
        export_last_date=last_date,
        first_row_date=first_row_dates(bars),
        accepted_splits=accepted_splits_by_name(detection, name_of),
        accepted_split_events=accepted_split_events_by_name(detection, name_of),
    )
    return world, facts


def cross_check_wp8_report(
    report_path: Path,
    result: Phase1Result,
    *,
    release_ids: Mapping[str, str],
    spec_sha256: str,
) -> dict[str, Any]:
    """Compare ``U`` and post-screen ``N`` of every month with the committed WP8 report (I7).

    The check applies only when the WP8 report was produced from the same price release and the
    same spec; otherwise it is reported as skipped with the reason (never silently passed).

    Raises:
        InvariantViolationError: a month differs.
    """
    if not report_path.is_file():
        return {"status": "skipped", "reason": "no WP8 report found"}
    wp8 = json.loads(report_path.read_text("utf-8"))
    inputs = wp8["inputs"]
    if (
        inputs.get("release_simfin_equity_bar") != release_ids["simfin_equity_bar"]
        or inputs.get("calibration_spec_sha256") != spec_sha256
    ):
        return {"status": "skipped", "reason": "the WP8 report is for another release or spec"}
    by_date: dict[str, Mapping[str, Any]] = {m["decision_date"]: m for m in wp8["months"]}
    compared = 0
    for month in result.months:
        key = month.decision_date.isoformat()
        reference = by_date.get(key)
        if reference is None:
            raise InvariantViolationError(f"{key}: the WP8 report has no such month")
        ours = (month.universe.universe_count, month.universe.eligible_count)
        theirs = (reference["U_base_universe_count"], reference["N_post_screen_count"])
        if ours != theirs:
            raise InvariantViolationError(f"{key}: U/N {ours} differs from the WP8 report {theirs}")
        compared += 1
    return {"status": "matched", "months_compared": compared}


def decision_dates_for(world: RunnerWorld) -> Sequence[date]:
    """The month-end decision sessions of the export (the WP8 definition)."""
    return nyse.month_end_sessions(world.export_first_date, world.export_last_date)
