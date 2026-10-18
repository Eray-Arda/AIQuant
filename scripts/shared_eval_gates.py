"""The shared-panel/day-chunk gates: the int64 scan, byte identity, memory and timing.

Design: ``specs/shared_eval_design.md`` (WP ``shared-eval``); authority [G p.32] ("Measure memory
on a representative slice and **cap concurrent workers**"; "Measure evaluation seconds, memory
peak, failed-job rate and model cost per campaign") and [G p.25] ("Publish runtime and cost
alongside error/power estimates").

This harness is **read-only** over the gitignored real tape. It re-evaluates recorded candidates
from ``data/registry.sqlite`` and their campaign worlds, compares the results with the recorded
result arrays (decoded values and the recorded file digests, re-encoded the same way), measures
the int64 fit of the real panel, and prints the memory and timing tables. Nothing is written under
``data/``: re-encoded arrays go to a temporary directory and are hashed, never stored.

Commands::

    uv run python scripts/shared_eval_gates.py scan
    uv run python scripts/shared_eval_gates.py identity
    uv run python scripts/shared_eval_gates.py timing
    uv run python scripts/shared_eval_gates.py memory

``AIQUANT_REPO_ROOT`` points at the checkout that carries the tape (a worktree normally does not).
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import multiprocessing
import os
import resource
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from types import TracebackType
from typing import Any, Final

from aiquant.holdout.seal import AccessContext, Region, RegionCalendar
from aiquant.search.dsl import compile_source
from aiquant.search.dsl.limits import load_limits
from aiquant.search.eval import (
    EvaluationOutcome,
    EvaluationRequest,
    evaluate_trial,
    evaluation_cost_model,
    frozen_portfolio_specification,
    load_world_tables,
)
from aiquant.search.eval.features import PanelBuild
from aiquant.search.eval.panel_sharing import (
    Int64FitReport,
    SharedPanel,
    scan_int64_fit,
)
from aiquant.search.eval.panelcache import PanelCache, panel_key
from aiquant.search.eval.world import WorldTables

REPO: Final = Path(os.environ.get("AIQUANT_REPO_ROOT", Path(__file__).resolve().parents[1]))
REGISTRY: Final = REPO / "data" / "registry.sqlite"
CACHE_DIR: Final = REPO / "data" / "reports" / "phase1" / "cache"
PHASE1: Final = REPO / "data" / "reports" / "phase1"

#: The gate's recorded candidates: three program families, each a completed registry evaluation.
CANDIDATES: Final = (
    # trend: rank(trailing_mean(sign(ret_1d), days=7)), with a declared floor
    "P1-REAL-0026-A0001",
    # cross_sectional_momentum: rank(trailing_mean(ret_1d, 30)) - rank(volatility(30))
    "P1-REAL-0036-A0009",
    # past_funding_interaction: rank(trailing_mean(ret_1d, 7)) - rank(past_funding_sum(7))
    "P1-REAL-0036-A0017",
)

#: The memory/timing measurement's program (the heaviest recorded score stage: volatility(30)).
MEASURED_CANDIDATE: Final = "P1-REAL-0036-A0009"

#: The worker counts the memory harness measures. The shared path is safe at every count (spawned
#: workers hold no parent heap); the fork baseline is measured at the counts the **host** can carry.
#: ``AIQUANT_FORK_MEMORY_WORKERS`` overrides the baseline set for an isolated machine (the measured
#: 4-worker campaign pointed ~20 GB into swap on the 16 GB reference host, D208).
FORK_MEMORY_WORKERS: Final = tuple(
    int(item) for item in os.environ.get("AIQUANT_FORK_MEMORY_WORKERS", "2,4").split(",") if item
)
SHARED_MEMORY_WORKERS: Final = tuple(
    int(item)
    for item in os.environ.get("AIQUANT_SHARED_MEMORY_WORKERS", "2,4,8").split(",")
    if item
)


def _require(path: Path) -> None:
    """Refuse a missing gitignored artefact with a named message (never a silent empty run)."""
    if not path.exists():
        raise SystemExit(f"the gitignored real tape is not in this checkout: {path}")


def _emit(value: object) -> None:
    """Write one evidence line to stdout (the harness's output is its report)."""
    sys.stdout.write(f"{value}\n")
    sys.stdout.flush()


def _context() -> AccessContext:
    """The real campaigns' declared discovery context (the frozen partition's dates)."""
    return AccessContext.for_evaluator(
        RegionCalendar(
            discovery_end="2023-12-31",
            validation_start="2024-01-01",
            validation_end="2025-03-31",
            holdout_start="2025-04-01",
            holdout_end="2026-09-30",
        ),
        declared_region=Region.DISCOVERY,
    )


@dataclass(frozen=True, slots=True)
class _Candidate:
    """One recorded candidate: its specification, world, grid and recorded arrays."""

    attempt_id: str
    campaign_id: str
    canonical_hash: str
    source: str
    declared: tuple[tuple[str, Fraction], ...]
    decision_days: tuple[str, ...]
    net_sha256: str
    gross_sha256: str
    net_path: Path
    gross_path: Path


def _registry() -> sqlite3.Connection:
    """The registry, read-only (the harness never writes it)."""
    _require(REGISTRY)
    return sqlite3.connect(f"file:{REGISTRY}?mode=ro", uri=True)


def _candidate(attempt_id: str) -> _Candidate:
    """One recorded candidate's specification, grid and array pointers."""
    with _registry() as connection:
        row = connection.execute(
            "select attempt_id, campaign_id, canonical_hash from trial_attempt where attempt_id=?",
            (attempt_id,),
        ).fetchone()
        if row is None:
            raise SystemExit(f"the registry holds no attempt {attempt_id!r}")
        specification = connection.execute(
            "select row_json from trial_specification where attempt_id=?", (attempt_id,)
        ).fetchone()
        if specification is None:
            raise SystemExit(f"the registry holds no specification for {attempt_id!r}")
        arrays = connection.execute(
            "select column_name, path, sha256 from result_array where attempt_id=?", (attempt_id,)
        ).fetchall()
    document = json.loads(specification[0])
    arrays_by_column = {str(name): (Path(path), str(digest)) for name, path, digest in arrays}
    for column in ("net_return", "gross_return"):
        if column not in arrays_by_column:
            raise SystemExit(f"{attempt_id!r} carries no recorded {column} array")
    campaign = str(row[1])
    record_path = PHASE1 / campaign / "record.json"
    _require(record_path)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    grid = record["baseline"]["grid"]
    covered_first = str(grid["covered_first"])
    covered_last = str(grid["covered_last"])
    world_root = PHASE1 / campaign / "world"
    _require(world_root)
    world = _load_world(world_root)
    days = tuple(world.day_dates[index] for index in sorted(world.day_dates))
    decision_days = tuple(day for day in days if covered_first <= day <= covered_last)
    declared = tuple(
        (str(name), Fraction(str(value)))
        for name, value in sorted(document.get("declared_parameters", {}).items())
    )
    return _Candidate(
        attempt_id=attempt_id,
        campaign_id=campaign,
        canonical_hash=str(row[2]),
        source=str(document["canonical_dsl"]),
        declared=declared,
        decision_days=decision_days,
        net_sha256=arrays_by_column["net_return"][1],
        gross_sha256=arrays_by_column["gross_return"][1],
        net_path=arrays_by_column["net_return"][0],
        gross_path=arrays_by_column["gross_return"][0],
    )


_WORLDS: dict[Path, WorldTables] = {}
_PANELS: dict[Path, PanelBuild] = {}


def _load_world(root: Path) -> WorldTables:
    """One campaign world, loaded once per process (the gate never re-loads a 2.5 GB world)."""
    world = _WORLDS.get(root)
    if world is None:
        world = load_world_tables(root, context=_context())
        _WORLDS[root] = world
    return world


def _world_and_panel(campaign_id: str) -> tuple[WorldTables, PanelBuild]:
    """The campaign's world and its versioned panel (loaded once per process).

    The panel is read from the versioned on-disk cache: a cold build on the complete tape is a
    known-quadratic walk (``WorldTables.newest_bar_before`` scans its instrument's rows per cell)
    and is out of this gate's scope. A missing cache entry is a named refusal, never a hang.
    """
    root = PHASE1 / campaign_id / "world"
    world = _load_world(root)
    panel = _PANELS.get(root)
    if panel is None:
        key = panel_key(world)
        if not (CACHE_DIR / f"{key}.panel.json").is_file():
            raise SystemExit(
                f"the versioned panel cache entry {key}.panel.json is absent under {CACHE_DIR}; "
                "the cold build is out of this gate's scope"
            )
        panel = PanelCache(cache_dir=CACHE_DIR).load_or_build(world)
        _PANELS[root] = panel
    return world, panel


def _program(source: str) -> Any:
    """Compile a recorded source under the frozen limits (its recorded hash is checked)."""
    return compile_source(source, limits=load_limits())


def _request(
    candidate: _Candidate,
    program: Any,
    world: WorldTables,
    panel: PanelBuild,
    *,
    shared: SharedPanel | None,
    chunks: int,
) -> EvaluationRequest:
    """One recorded evaluation's request at a declared chunk count."""
    return EvaluationRequest(
        program=program,
        portfolio=frozen_portfolio_specification(),
        world=world,
        decision_days=candidate.decision_days,
        return_days=candidate.decision_days,
        cost_model=evaluation_cost_model(),
        panel=panel,
        materialize_packet_at="screened",
        declared_parameters=candidate.declared,
        shared_panel=None if shared is None else shared.ref,
        day_chunks=chunks,
    )


def _decimals(path: Path, column: str) -> tuple[str, ...]:
    """One recorded array's exact decimal values, in day order."""
    import polars as pl  # imported here so a spawned worker's main-module import stays light

    frame = pl.read_parquet(path)
    if tuple(frame.columns) != ("date", "value"):
        raise SystemExit(f"{path}: unexpected columns {tuple(frame.columns)}")
    del column
    return tuple(str(value) for value in frame["value"].to_list())


def _reencoded_sha256(days: tuple[str, ...], values: tuple[str, ...]) -> str:
    """The digest the registry's writer would record for this series (same frame, compression)."""
    import polars as pl  # imported here so a spawned worker's main-module import stays light

    with tempfile.TemporaryDirectory(prefix="aiquant-shared-eval-") as directory:
        path = Path(directory) / "array.parquet"
        frame = pl.DataFrame({"date": list(days), "value": list(values)})
        frame.write_parquet(path, compression="zstd")
        return hashlib.sha256(path.read_bytes()).hexdigest()


def command_scan() -> None:
    """The int64-fit scan of the real panel (every column, every cell)."""
    _, panel = _world_and_panel("P1-REAL-0026")
    report: Int64FitReport = scan_int64_fit(panel)
    _emit(json.dumps(report.as_mapping(), indent=1, sort_keys=True))


def command_identity() -> None:
    """Re-evaluate the recorded candidates; compare values, digests and hashes exactly."""
    failures: list[str] = []
    for attempt_id in CANDIDATES:
        candidate = _candidate(attempt_id)
        world, panel = _world_and_panel(candidate.campaign_id)
        program = _program(candidate.source)
        recorded_hash = candidate.canonical_hash.removeprefix("sha256:")
        if program.canonical_hash != f"sha256:{recorded_hash}":
            raise SystemExit(
                f"{attempt_id}: the recorded canonical hash {recorded_hash} is not the compile's "
                f"own ({program.canonical_hash})"
            )
        shared = SharedPanel.from_build(panel)
        try:
            serial = evaluate_trial(
                _request(candidate, program, world, panel, shared=None, chunks=1)
            )
            chunked = evaluate_trial(
                _request(candidate, program, world, panel, shared=shared, chunks=4)
            )
        finally:
            shared.close()
        _identity_row(candidate, serial, chunked, failures)
    if failures:
        raise SystemExit("byte-identity FAILED:\n" + "\n".join(failures))
    _emit("byte-identity: PASS (3 candidates, 2 series each, canonical and array digests)")


def _identity_row(
    candidate: _Candidate,
    serial: EvaluationOutcome,
    chunked: EvaluationOutcome,
    failures: list[str],
) -> None:
    """One candidate's identity evidence (values, recorded array digests and result hashes)."""
    days = candidate.decision_days
    for column, recorded_sha, path in (
        ("net_return", candidate.net_sha256, candidate.net_path),
        ("gross_return", candidate.gross_sha256, candidate.gross_path),
    ):
        recorded_values = _decimals(path, column)
        values = chunked.result.series.stored_decimals(column)
        reencoded = _reencoded_sha256(days, values)
        same_values = values == recorded_values
        same_digest = reencoded == recorded_sha
        if not same_values:
            first = next(
                index
                for index, (left, right) in enumerate(zip(values, recorded_values, strict=True))
                if left != right
            )
            failures.append(
                f"{candidate.attempt_id} {column}: first difference at row {first} "
                f"(got {values[first]!r}, recorded {recorded_values[first]!r})"
            )
        if not same_digest:
            failures.append(
                f"{candidate.attempt_id} {column}: re-encoded digest {reencoded} != recorded "
                f"{recorded_sha}"
            )
        _emit(
            f"{candidate.attempt_id} {column}: rows={len(values)} values_equal={same_values} "
            f"recorded_sha256_equal={same_digest}"
        )
    same_hash = serial.result.result_hash() == chunked.result.result_hash()
    if not same_hash:
        failures.append(
            f"{candidate.attempt_id}: serial hash {serial.result.result_hash()} != chunked "
            f"{chunked.result.result_hash()}"
        )
    _emit(
        f"{candidate.attempt_id}: canonical={candidate.canonical_hash} "
        f"serial=chunked={same_hash} result_hash={chunked.result.result_hash()}"
    )


def command_timing() -> None:
    """One evaluation's wall seconds: serial, 4 chunks and 8 chunks, per recorded candidate."""
    rows: list[dict[str, object]] = []
    for attempt_id in CANDIDATES:
        candidate = _candidate(attempt_id)
        world, panel = _world_and_panel(candidate.campaign_id)
        program = _program(candidate.source)
        shared = SharedPanel.from_build(panel)
        try:
            hashes: dict[int, str] = {}
            for chunks in (1, 4, 8):
                started = time.perf_counter()
                outcome = evaluate_trial(
                    _request(
                        candidate,
                        program,
                        world,
                        panel,
                        shared=None if chunks == 1 else shared,
                        chunks=chunks,
                    )
                )
                seconds = time.perf_counter() - started
                hashes[chunks] = outcome.result.result_hash()
                rows.append(
                    {
                        "attempt": attempt_id,
                        "chunks": chunks,
                        "seconds": round(seconds, 3),
                        "result_hash": hashes[chunks],
                    }
                )
                _emit(json.dumps(rows[-1], sort_keys=True))
            if len(set(hashes.values())) != 1:
                raise SystemExit(f"{attempt_id}: the result hash moved with the chunk count")
        finally:
            shared.close()
    _emit(json.dumps({"timing": rows}, indent=1, sort_keys=True))


class _RssSampler:
    """A sampled ``ps`` harness: the max summed and single RSS of this process's children.

    The project does not depend on ``psutil``, so the sampler shells out to ``ps`` every interval;
    it measures the **RSS in KiB** of the direct children of this process (the pool workers). The
    parent's own peak is read from ``resource.getrusage(RUSAGE_SELF).ru_maxrss``.
    """

    def __init__(self, interval_seconds: float = 0.05) -> None:
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._parent = os.getpid()
        self.peak_sum_kib = 0
        self.peak_single_kib = 0
        self.samples = 0

    def __enter__(self) -> _RssSampler:
        self._seed_children()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc, traceback
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _seed_children(self) -> None:
        """Sample once before the work starts (the children that already exist)."""
        self._sample()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            self._sample()

    def _sample(self) -> None:
        try:
            output = subprocess.run(
                ["ps", "-axo", "pid=,ppid=,rss="],  # noqa: S607 - the standard `ps` binary
                capture_output=True,
                text=True,
                check=False,
            ).stdout
        except OSError:  # pragma: no cover - `ps` is always present on the supported hosts
            return
        total = 0
        single = 0
        for line in output.splitlines():
            parts = line.split()
            if len(parts) != 3:
                continue
            try:
                _pid, parent, rss = (int(part) for part in parts)
            except ValueError:  # pragma: no cover - `ps` rows are numeric
                continue
            if parent != self._parent:
                continue
            total += rss
            single = max(single, rss)
        self.samples += 1
        self.peak_sum_kib = max(self.peak_sum_kib, total)
        self.peak_single_kib = max(self.peak_single_kib, single)


# The fork baseline's inherited state: set before the fork, read by the module-level worker. It is
# a measurement harness only (never production code): the fork pool inherits the world and panel
# copy-on-write exactly as ``campaigns/parallel.py`` does.
_FORK_WORLD: WorldTables | None = None
_FORK_PANEL: PanelBuild | None = None
_FORK_PROGRAM: Any = None
_FORK_CANDIDATE: _Candidate | None = None


def _fork_worker(_item: int) -> str:
    """The current fork path's worker: one full evaluation against the inherited world/panel."""
    if _FORK_WORLD is None or _FORK_PANEL is None or _FORK_CANDIDATE is None:
        raise RuntimeError("the fork measurement ran without its inherited state")
    request = _request(
        _FORK_CANDIDATE,
        _FORK_PROGRAM,
        _FORK_WORLD,
        _FORK_PANEL,
        shared=None,
        chunks=1,
    )
    return evaluate_trial(request).result.result_hash()


def _parent_peak_mib() -> float:
    """This process's peak RSS in MiB (``ru_maxrss`` is bytes on macOS, KiB on Linux)."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if os.uname().sysname == "Darwin" else peak / 1024


def _rss_mib(kib: int) -> float:
    """KiB as MiB."""
    return kib / 1024


def command_memory() -> None:
    """Peak RSS at the configured worker counts: the fork path vs the shared-panel day chunks.

    ``AIQUANT_SHARED_MEMORY_WORKERS`` (default ``2,4,8``) sets the shared path's counts;
    ``AIQUANT_FORK_MEMORY_WORKERS`` (default ``2,4``) sets the fork baseline's. The default fork
    set is deliberately below 8 on the 16 GB reference host: the measured 4-worker campaign already
    pointed ~20 GB into swap (D208), and an 8-worker inherited-world baseline would push the host
    past RAM. An isolated machine may measure it with the override.
    """
    candidate = _candidate(MEASURED_CANDIDATE)
    world, panel = _world_and_panel(candidate.campaign_id)
    program = _program(candidate.source)
    _emit(
        json.dumps(
            {
                "parent_after_world_and_panel_mib": round(_parent_peak_mib(), 1),
                "rows": len(panel.days),
                "assets": len(panel.assets),
            },
            sort_keys=True,
        )
    )
    shared = SharedPanel.from_build(panel)
    try:
        _emit(
            json.dumps(
                {
                    "shared_block_mib": round(shared.ref.size / (1024 * 1024), 3),
                    "shared_block_bytes": shared.ref.size,
                },
                sort_keys=True,
            )
        )
        for workers in SHARED_MEMORY_WORKERS:
            gc.collect()
            with _RssSampler() as sampler:
                outcome = evaluate_trial(
                    _request(candidate, program, world, panel, shared=shared, chunks=workers)
                )
            shared_row = {
                "mode": "shared_panel_day_chunks",
                "workers": workers,
                "children_peak_sum_mib": round(_rss_mib(sampler.peak_sum_kib), 1),
                "children_peak_single_mib": round(_rss_mib(sampler.peak_single_kib), 1),
                "samples": sampler.samples,
                "result_hash": outcome.result.result_hash(),
            }
            _emit(json.dumps(shared_row, sort_keys=True))
            if workers in FORK_MEMORY_WORKERS:
                _memory_fork(candidate, world, panel, program, workers)
    finally:
        shared.close()


def _memory_fork(
    candidate: _Candidate,
    world: WorldTables,
    panel: PanelBuild,
    program: Any,
    workers: int,
) -> None:
    """The certified fork path's peak RSS for the same evaluation (the baseline)."""
    global _FORK_WORLD, _FORK_PANEL, _FORK_PROGRAM, _FORK_CANDIDATE  # noqa: PLW0603 - the fork inherits them
    _FORK_WORLD = world
    _FORK_PANEL = panel
    _FORK_PROGRAM = program
    _FORK_CANDIDATE = candidate
    context = multiprocessing.get_context("fork")
    gc.collect()
    try:
        # fork the workers **before** the sampler thread exists: a fork in a threaded process can
        # deadlock a child that takes an import or stdlib lock the parent's thread held
        pool = context.Pool(processes=workers)
        try:
            with _RssSampler() as sampler:
                hashes = tuple(pool.map(_fork_worker, list(range(workers))))
        finally:
            pool.close()
            pool.join()
    finally:
        _FORK_WORLD = None
        _FORK_PANEL = None
        _FORK_PROGRAM = None
        _FORK_CANDIDATE = None
    if len(set(hashes)) != 1:
        raise SystemExit("the fork baseline's workers disagreed on the result hash")
    _emit(
        json.dumps(
            {
                "mode": "fork_pool",
                "workers": workers,
                "children_peak_sum_mib": round(_rss_mib(sampler.peak_sum_kib), 1),
                "children_peak_single_mib": round(_rss_mib(sampler.peak_single_kib), 1),
                "samples": sampler.samples,
                "result_hash": hashes[0],
            },
            sort_keys=True,
        )
    )


def command_all() -> None:
    """Every gate, in order."""
    command_scan()
    command_identity()
    command_timing()
    command_memory()


def main() -> None:
    """Parse one command and run it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=("scan", "identity", "timing", "memory", "all"),
        help="the gate to run",
    )
    arguments = parser.parse_args()
    commands = {
        "scan": command_scan,
        "identity": command_identity,
        "timing": command_timing,
        "memory": command_memory,
        "all": command_all,
    }
    commands[str(arguments.command)]()


if __name__ == "__main__":
    main()
