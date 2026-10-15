"""``python -m aiquant.crypto.baselines_cli``: the three baselines, the benchmark and the report.

Behind ``make crypto-baselines`` (plan_phase0b PB5: "the real-data entry point producing
``reports/pb5/baselines.{json,md}`` ... per baseline per day: net account return, gross P&L,
funding, trading costs, exposure, turnover, drawdown, the missing-data decisions, the eligible
count; the 1x/2x/3x scenarios without window selection; the [G p.20] fields that apply").

Two modes:

1. **Real data** (the default): reads the frozen crypto spec (the loader's frozen status,
   ``FROZEN_v3`` since the E7 addendum; any other status
   refuses), the PB2 universe from the membership log (``universe_member`` rows written by
   ``aiquant.crypto.universe_audit``; R-1: the baselines rank and trade the PB2 universe and never
   re-decide it), the PB1 archive (klines -> daily bars and the PD20 fill bars, fundingRate ->
   realized settlements, markPriceKlines -> the settlement marks, exchangeInfo -> the lot steps
   and minimum notional, the spot_klines entries -> the carry legs' spot tape), runs the
   decision-day driver for every decision (D113(b)'s 12-significant-digit target precision) and
   writes the committed aggregates plus the gitignored detail rows.
   The run is refused when an input that the report would otherwise read as zero is absent: the
   klines, funding and mark manifests and the exchangeInfo snapshot are all required (missing
   funding is not "no funding"), and a [G p.16] carry arm whose spot leg is not sourced (its spot
   ``exchangeInfo`` metadata or its spot klines) refuses rather than shipping a three-baseline
   packet whose denominators name the carry.
2. ``--fixture pb5``: replays the pb5 fixture world's **inputs only** through the same API (the
   fixture manifest guard runs first), for the reproduce-and-diff check.

``--freeze`` writes ``reports/pb5/baseline_freeze.json`` ([G p.16]: the three baselines frozen -
spec hash + code commit - before any agent search). The manifest is printed on every run and every
run carries the source digest of ``src/aiquant``; the ``--freeze`` run additionally refuses a dirty
source tree (a ``-dirty`` commit does not identify the code that produced the frozen numbers).
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import gc
import gzip
import hashlib
import json
import os
import pickle
import resource
import signal
import sys
import tempfile
import time
import traceback
from bisect import bisect_left, insort
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from aiquant.crypto.baselines import daily as daily_module
from aiquant.crypto.baselines.exact import exact_text
from aiquant.crypto.baselines.panels import (
    REASON_CODES,
    BaselineInputs,
    BaselineParameters,
    DailyBar,
    FundingRow,
    HourlyBar,
    InstrumentTerms,
    TargetPrecision,
    index_by_instrument,
)
from aiquant.crypto.baselines.pb5_fixture import (
    DEFAULT_PB5_FIXTURE_DIR,
    load_pb5_fixture,
    pb5_calendar_decisions,
    pb5_carry_decision_days,
)
from aiquant.crypto.baselines.report import (
    ANNUALIZATION,
    BaselineReport,
    BaselineSource,
    MissingDecision,
    baseline_report,
    freeze_manifest,
    write_report,
)
from aiquant.crypto.baselines.trend import decision_instant_utc
from aiquant.crypto.ledger.errors import InputError
from aiquant.crypto.ledger.fixture_world import manifest_problems
from aiquant.crypto.ledger.inputs import HOUR
from aiquant.crypto.spec import CryptoSpec, load_frozen_crypto_spec, spec_hash
from aiquant.engine.canonical import events_hash
from aiquant.runs.errors import RunnerError
from aiquant.runs.provenance import code_commit, source_digest

DEFAULT_SPEC_PATH = Path("specs/crypto_spec.yaml")
DEFAULT_MEMBERSHIP_LOG = Path("data/reports/pb2/membership_log.jsonl.gz")
#: The COMMITTED PB2 universe report (D110's two-tier metadata): the execution terms of an
#: eligible-but-delisted instrument come from its own published row when the live snapshot lacks
#: the symbol ([G p.14] forbids excluding a delisted contract retrospectively). Used only for the
#: instruments the snapshot does not carry; consulted only when such an instrument is in the run.
DEFAULT_UNIVERSE_REPORT = Path("reports/pb2/universe.json")
DEFAULT_OUT_DIR = Path("reports/pb5")
DEFAULT_DETAIL_DIR = Path("data/reports/pb5")
#: The mark-provenance sidecar (class-12 decision): gitignored, published by every real run, and
#: never touched by a fixture run - no frozen artifact gains a key, so the fixture bytes are law.
DEFAULT_PROVENANCE_OUT = Path("data/reports/pb5/mark_provenance.jsonl.gz")
DEFAULT_FREEZE_OUT = Path("reports/pb5/baseline_freeze.json")
REPO_ROOT = Path(__file__).resolve().parents[3]

#: The carry arms of [G p.16] (BTC and ETH: "both histories and contract specifications exist");
#: the driver owns the tuple, the CLI re-exports it for the real-data loader's keep set.
CARRY_ARMS = daily_module.CARRY_ARMS

#: The pb5 fixture's declared three-day account window (``01_trend.yaml`` ``three_day_series``).
FIXTURE_TREND_DAYS = 3


# ------------------------------------------------------------------------------- fixture mode
@dataclass(frozen=True)
class MarkProvenanceRecord:
    """One record's non-default held-position marks (classes 8-10) and settlement holes (class 13).

    The marks are the record's ``mark_provenance`` map (an incomplete day's own last close, a venue
    no-trade day's held prior mark, a termination's last observed close); the holes are the
    settlements whose D98 mark the venue's tape does not carry, each with its [G p.7] reason code.
    A record with neither contributes no row.
    """

    baseline: str
    day: date
    marks: Mapping[str, str]
    settlement_holes: tuple[tuple[str, str, str], ...] = ()

    def as_mapping(self) -> Mapping[str, object]:
        """The sidecar row (JSON-safe, deterministic order)."""
        return MappingProxyType(
            {
                "baseline": self.baseline,
                "day": self.day.isoformat(),
                "mark_provenance": {name: self.marks[name] for name in sorted(self.marks)},
                "settlement_holes": [
                    {"instrument_id": name, "instant_utc": instant, "reason_code": code}
                    for name, instant, code in self.settlement_holes
                ],
            }
        )


@dataclass(frozen=True)
class FundingCoverage:
    """One record's funding coverage (class-13 decision): rows found / expected per day."""

    baseline: str
    day: date
    settlements_found: int
    settlement_holes: int

    def as_mapping(self) -> Mapping[str, object]:
        """The payload row (plain, picklable)."""
        return {
            "baseline": self.baseline,
            "day": self.day.isoformat(),
            "settlements_found": self.settlements_found,
            "settlement_holes": self.settlement_holes,
        }


@dataclass(frozen=True)
class FixtureRun:
    """One PB5 run: the report, the per-baseline hashes, the digest and the input identities."""

    report: BaselineReport
    baseline_hashes: Mapping[str, str]
    digest: str
    #: The input identities the run was computed from (design section 4.5: the header and the
    #: freeze both carry them, so PB6 can trace a verdict to its snapshots).
    data_snapshots: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    #: Every record with a non-default held-position mark, in the report's baseline order and the
    #: record order (the class-12 sidecar's payload; never inside a frozen artifact).
    mark_provenance: tuple[MarkProvenanceRecord, ...] = ()
    #: The funding coverage series of every book (class-13 decision: settlements found / expected),
    #: published in the header only when a documented hole exists.
    funding_coverage: tuple[FundingCoverage, ...] = ()


def run_pb5_fixture(
    directory: Path | str = DEFAULT_PB5_FIXTURE_DIR,
    *,
    spec_path: Path | str = DEFAULT_SPEC_PATH,
    extra_eligibility: Mapping[date, Sequence[str]] | None = None,
    precision: TargetPrecision | None = None,
) -> FixtureRun:
    """Replay the pb5 fixture world's inputs through the production API (no expected value read).

    Raises:
        InputError: the fixture manifest is violated or a needed input is missing.
    """
    root = Path(directory)
    problems = manifest_problems(root)
    if problems:
        raise InputError("the pb5 fixture manifest is violated: " + "; ".join(problems))
    spec = load_frozen_crypto_spec(spec_path)
    inputs = load_pb5_fixture(
        root,
        spec=spec,
        spec_path=spec_path,
        precision=precision if precision is not None else TargetPrecision.exact(),
        extra_eligibility=extra_eligibility,
    )
    carry_days = pb5_carry_decision_days(root) or tuple(
        sorted(pb5_calendar_decisions(root).values())
    )
    return _run_fixture(
        inputs,
        spec,
        spec_path,
        carry_days=carry_days,
        data_snapshots=_fixture_snapshot_identity(root),
    )


def _run_fixture(
    inputs: BaselineInputs,
    spec: CryptoSpec,
    spec_path: Path | str,
    *,
    carry_days: Sequence[date] | None = None,
    data_snapshots: Mapping[str, Any] | None = None,
) -> FixtureRun:
    """Run the fixture's own windows through the production API (one record per baseline).

    The pb5 world declares sparse decisions (a trend decision day, three xsmom decisions and three
    carry condition days) and only the hourly bars its own assertions need, so the fixture replay
    uses the **module-level rules** (one book, one execution, one account) instead of the
    decision-day driver - the driver walks consecutive days and needs a complete mark series, which
    is what a real-data run has and a minimal fixture deliberately does not.
    """
    from aiquant.crypto.baselines import carry as carry_module
    from aiquant.crypto.baselines import trend as trend_module
    from aiquant.crypto.baselines import xsmom as xsmom_module
    from aiquant.crypto.baselines.report import (
        carry_source,
        trend_source,
        venue_benchmark_source,
        xsmom_source,
    )
    from aiquant.crypto.baselines.venue_benchmark import venue_benchmark

    days = inputs.decision_days()
    if not days:
        raise InputError("the fixture declares no decision day")
    trend_day = days[0]
    book = trend_module.trend_book(inputs, trend_day)
    execution = trend_module.trend_execution(inputs, book)
    account = trend_module.trend_account(inputs, execution, days=FIXTURE_TREND_DAYS)
    trend_missing = tuple(
        MissingDecision(
            day=trend_day,
            instrument_id=signal.instrument_id,
            reason_code=_reason(signal.skip_reason or ""),
        )
        for signal in book.skipped
    )
    sources: list[BaselineSource] = [
        trend_source(inputs, execution, account, missing_data=trend_missing)
    ]
    hashes: dict[str, str] = {
        "trend": events_hash(
            [
                dict(book.as_mapping()),
                dict(execution.as_mapping()),
                dict(account.as_mapping()),
            ]
        )
    }
    if len(days) > 1:
        xsmom_decisions = [xsmom_module.xsmom_decision(inputs, day) for day in days[1:]]
        xsmom_account = xsmom_module.xsmom_account(inputs, xsmom_decisions)
        xsmom_missing = tuple(
            MissingDecision(
                day=decision.decision_day,
                instrument_id=instrument_id,
                reason_code=_reason(reason),
            )
            for decision in xsmom_decisions
            for instrument_id, reason in decision.ranking.skipped
        )
        sources.append(xsmom_source(inputs, xsmom_account, missing_data=xsmom_missing))
        hashes["xsmom"] = events_hash(
            [dict(decision.legs.as_mapping()) for decision in xsmom_decisions]
            + [dict(xsmom_account.as_mapping())]
        )
        from aiquant.crypto.baselines.venue_benchmark import lagged_membership

        comparison_days = tuple(
            day for day in days if day - timedelta(days=1) in inputs.eligibility
        )
        # the fixture declares only its own decision days; the benchmark's comparison instants
        # need the day BEFORE them (PD18's lag), which the caller supplies through
        # ``extra_eligibility``. ONLY that documented missing-lag read is skippable: a member's
        # missing close or any other benchmark failure refuses loudly below.
        try:
            for day in comparison_days:
                lagged_membership(inputs, day)
        except InputError as error:
            sys.stderr.write(f"venue benchmark skipped (no declared lagged membership): {error}\n")
        else:
            benchmark = venue_benchmark(inputs, comparison_days)
            sources.append(
                venue_benchmark_source(
                    benchmark,
                    multipliers=inputs.parameters_or_raise.ledger.cost_scenario_multipliers,
                )
            )
            hashes["venue_benchmark"] = events_hash([dict(benchmark.as_mapping())])
    arms = _declared_arms(inputs)
    if arms:
        # the carry's condition days are declared on the fixture's calendar (CD1..CD3); the
        # condition needs no eligible universe (it reads realized settlements only, [G p.16])
        walk_days = tuple(carry_days) if carry_days else days
        opened: dict[str, Any] = {}
        carry_records: list[Mapping[str, object]] = []
        for day in walk_days:
            instant = decision_instant_utc(day)
            for perp_id, spot_id in sorted(arms.items()):
                condition = carry_module.carry_condition(inputs, perp_id, instant)
                carry_records.append(dict(condition.as_mapping()))
                state = opened.get(perp_id)
                if condition.condition_met and state is None:
                    state = carry_module.carry_open(
                        inputs,
                        instrument_id=perp_id,
                        spot_instrument_id=spot_id,
                        decision_day=day,
                    )
                    opened[perp_id] = state
                    carry_records.append(dict(state.as_mapping()))
                elif not condition.condition_met and state is not None:
                    close = carry_module.carry_close(inputs, state, exit_day=day)
                    payments = carry_module.carry_payments(
                        inputs,
                        state,
                        until_utc=close.exit_instant_utc,
                    )
                    flows = carry_module.carry_ledger_flows(state, close, payments)
                    carry_records.extend(dict(item.as_mapping()) for item in payments)
                    carry_records.append(dict(close.as_mapping()))
                    carry_records.append(dict(flows.as_mapping()))
                    sources.append(
                        carry_source(
                            state,
                            close,
                            flows,
                            payments,
                            multipliers=(
                                inputs.parameters_or_raise.ledger.cost_scenario_multipliers
                            ),
                        )
                    )
                    hashes["carry"] = events_hash(carry_records)
                    del opened[perp_id]
    header = _header(spec, spec_path, inputs, days, data_snapshots=data_snapshots)
    report = baseline_report(
        header=header,
        sources=tuple(sources),
        comparators=_comparators(inputs, days),
    )
    digest = events_hash([dict(report.as_mapping())])
    return FixtureRun(
        report=report,
        baseline_hashes=MappingProxyType(hashes),
        digest=digest,
        data_snapshots=MappingProxyType(dict(data_snapshots or {})),
    )


def _run_daily(
    inputs: BaselineInputs,
    spec: CryptoSpec,
    spec_path: Path | str,
    *,
    participation_medians: Mapping[date, Mapping[str, Fraction]] | None = None,
    data_snapshots: Mapping[str, Any] | None = None,
    workers: int = 1,
    span_note: Mapping[str, Any] | None = None,
) -> FixtureRun:
    """Run the decision-day driver over consecutive decisions (the real-data path).

    Every decision day of the PB2 universe is a rebalance day ([G p.16]'s once-daily schedule); the
    driver needs a mark series covering the settlements inside each interval, which a real run's
    ``markPriceKlines`` feed provides. ``participation_medians`` maps each decision day to the PD27
    trailing median hourly quote volume per instrument (the [G p.18] order cap's input).

    ``workers`` > 1 runs the independent books (trend, xsmom, the venue benchmark and - when the
    world declares it - the carry) **concurrently in forked children** after the archive has been
    loaded: the children share the loaded inputs copy-on-write, each writes its book's report
    source and hash to a private temp file, and the parent assembles the report in the fixed
    ``[BASELINE_REPORT_ORDER]`` with the same bytes as the serial path. ``workers == 1`` is exactly
    today's serial path (the books run through ``run_all`` in one process).
    """
    days = inputs.decision_days()
    arms = _declared_arms(inputs)
    medians = (
        None
        if participation_medians is None
        else MappingProxyType(
            {
                day: MappingProxyType(dict(participation_medians[day]))
                for day in days
                if day in participation_medians
            }
        )
    )
    if workers > 1:
        sources, hashes, mark_provenance, funding_coverage = _run_books_forked(
            inputs, days, arms=arms, medians=medians, workers=workers
        )
    else:
        sources, hashes, mark_provenance, funding_coverage = _run_books_serial(
            inputs, days, arms=arms, medians=medians
        )
    header = _header(
        spec,
        spec_path,
        inputs,
        days,
        data_snapshots=data_snapshots,
        span_note=span_note,
        funding_coverage=funding_coverage,
    )
    report = baseline_report(
        header=header,
        sources=tuple(sources.values()),
        comparators=_comparators(inputs, days),
    )
    digest = events_hash([dict(report.as_mapping())])
    return FixtureRun(
        report=report,
        baseline_hashes=MappingProxyType(hashes),
        mark_provenance=mark_provenance,
        funding_coverage=funding_coverage,
        digest=digest,
        data_snapshots=MappingProxyType(dict(data_snapshots or {})),
    )


# ------------------------------------------------------------------ the fork-parallel book pool
#: The real path's independent books in the report's order: ``run_all``'s insertion order is
#: trend, xsmom, venue_benchmark (the carry joins last when the world declares it), and the
#: parent assembles its sources in exactly this order whatever order the workers finished in.
BASELINE_REPORT_ORDER: tuple[str, ...] = ("trend", "xsmom", "venue_benchmark", "carry")

#: The ``--workers`` default and bound. The full run's archive is ~2.5-3.5 GB and the children add
#: their own book's structures over the shared archive (measured 17-39 MiB per child on a small
#: slice; the real books scale with the universe), so the default stays conservative on this
#: 16 GB host - the controller's guarded through-run decides whether more workers pay.
DEFAULT_WORKERS = 3
MAX_WORKERS = 8


def _book_names(arms: Mapping[str, str]) -> tuple[str, ...]:
    """The books this world runs, in the report's order (the carry only when declared)."""
    return tuple(name for name in BASELINE_REPORT_ORDER if name != "carry" or arms)


def _fork_safe() -> bool:
    """True iff no known fork-hostile library is initialised in this process.

    polars 1.44's thread pool cannot be re-initialised in a forked child and a polars call there
    hangs uninterruptibly (measured on the account path); the PB5 CLI imports no polars (a test
    asserts it), and this guard keeps a future import from turning the pool into a deadlock.
    """
    return "polars" not in sys.modules


def _records_provenance(
    name: str, records: Sequence[daily_module.DailyBaselineRecord]
) -> tuple[MarkProvenanceRecord, ...]:
    """The records' non-default marks and settlement holes (the class-12 sidecar's rows)."""
    return tuple(
        MarkProvenanceRecord(
            baseline=name,
            day=record.day,
            marks=dict(record.mark_provenance),
            settlement_holes=tuple(record.settlement_holes),
        )
        for record in records
        if record.mark_provenance or record.settlement_holes
    )


def _records_coverage(
    name: str, records: Sequence[daily_module.DailyBaselineRecord]
) -> tuple[FundingCoverage, ...]:
    """The records' funding coverage (class 13): rows found / expected per day."""
    return tuple(
        FundingCoverage(
            baseline=name,
            day=record.day,
            settlements_found=record.settlements_read,
            settlement_holes=len(record.settlement_holes),
        )
        for record in records
    )


def _run_book(
    name: str,
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    arms: Mapping[str, str],
    medians: Mapping[date, Mapping[str, Fraction]] | None,
) -> tuple[BaselineSource, str, tuple[MarkProvenanceRecord, ...], tuple[FundingCoverage, ...]]:
    """One book's series, its report source, its canonical hash, provenance and coverage rows.

    The book functions are the same ones ``run_all`` calls, one book at a time; they read the
    loaded inputs only, so the four books share no state and their order is irrelevant.
    """
    if name == "trend":
        records = daily_module.run_trend(inputs, days, participation_medians=medians)
    elif name == "xsmom":
        records = daily_module.run_xsmom(inputs, days)
    elif name == "venue_benchmark":
        records = daily_module.run_benchmark(inputs, days)
    elif name == "carry":
        records = daily_module.run_carry(inputs, days, arms=arms, participation_medians=medians)
    else:  # pragma: no cover - the book list is a constant
        raise InputError(f"unknown baseline {name!r}")
    source = _source_from_records(name, records, inputs)
    digest = events_hash([dict(record.as_mapping()) for record in records])
    return (
        source,
        digest,
        _records_provenance(name, records),
        _records_coverage(name, records),
    )


def _run_books_serial(
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    arms: Mapping[str, str],
    medians: Mapping[date, Mapping[str, Fraction]] | None,
) -> tuple[
    dict[str, BaselineSource],
    dict[str, str],
    tuple[MarkProvenanceRecord, ...],
    tuple[FundingCoverage, ...],
]:
    """Today's path: every book through ``run_all`` in this process (``--workers 1``)."""
    series = daily_module.run_all(inputs, days, arms=arms, participation_medians=medians)
    sources = {
        name: _source_from_records(name, records, inputs) for name, records in series.items()
    }
    hashes = {
        name: events_hash([dict(record.as_mapping()) for record in records])
        for name, records in series.items()
    }
    provenance = tuple(
        row
        for name in BASELINE_REPORT_ORDER
        if name in series
        for row in _records_provenance(name, series[name])
    )
    coverage = tuple(
        row
        for name in BASELINE_REPORT_ORDER
        if name in series
        for row in _records_coverage(name, series[name])
    )
    return sources, hashes, provenance, coverage


def _plain_value(value: Any) -> Any:
    """A picklable copy of one source field (``MappingProxyType`` cannot be pickled)."""
    if isinstance(value, Mapping):
        return {key: _plain_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return tuple(_plain_value(item) for item in value)
    return value


def _source_payload(source: BaselineSource) -> dict[str, Any]:
    """The source's fields as a plain, picklable mapping (exact ``Fraction`` values preserved)."""
    return {
        field.name: _plain_value(getattr(source, field.name))
        for field in dataclasses.fields(source)
    }


def _max_rss_bytes() -> int:
    """This process's peak RSS in bytes (``ru_maxrss`` is KiB on Linux and bytes on macOS)."""
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(value) if sys.platform == "darwin" else int(value) * 1024


def _book_child(
    name: str,
    path: Path,
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    arms: Mapping[str, str],
    medians: Mapping[date, Mapping[str, Fraction]] | None,
) -> None:
    """The forked child: one book, written to its private temp file. Never returns.

    The child reads the parent's already-loaded ``inputs`` (copy-on-write shared: the archive is
    never rebuilt or pickled) and ``os._exit``s, so the parent's buffers and atexit handlers are
    untouched and a failing book can never flush a half-written result.
    """
    try:
        source, digest, provenance, coverage = _run_book(
            name, inputs, days, arms=arms, medians=medians
        )
        payload = {
            "name": name,
            "source": _source_payload(source),
            "hash": digest,
            "provenance": tuple(dict(row.as_mapping()) for row in provenance),
            "coverage": tuple(dict(row.as_mapping()) for row in coverage),
            "peak_rss_bytes": _max_rss_bytes(),
        }
        with path.open("wb") as handle:
            pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:  # re-raised (with this traceback) by the parent
        with contextlib.suppress(OSError):  # pragma: no cover - a full disk must not hide it
            path.with_suffix(".error").write_text(traceback.format_exc(), encoding="utf-8")
        os._exit(1)
    os._exit(0)  # pragma: no cover - os._exit never returns


def _run_books_forked(
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    arms: Mapping[str, str],
    medians: Mapping[date, Mapping[str, Fraction]] | None,
    workers: int,
) -> tuple[
    dict[str, BaselineSource],
    dict[str, str],
    tuple[MarkProvenanceRecord, ...],
    tuple[FundingCoverage, ...],
]:
    """Run the independent books concurrently in forked children over the shared archive.

    The pool is at most ``workers`` children and at most one child per book; a child's result is
    read back in the fixed :data:`BASELINE_REPORT_ORDER`, so the parent's report, detail rows and
    freeze are byte-identical to the serial path. A child that fails aborts the run with its own
    traceback: a book is never silently missing.

    Raises:
        InputError: a book's worker failed, or a book's payload is unreadable.
    """
    arms = daily_module.check_carry_arms(inputs, arms)  # the same rule run_all applies
    names = _book_names(arms)
    if len(names) < 2 or workers < 2:
        return _run_books_serial(inputs, days, arms=arms, medians=medians)
    if not _fork_safe():
        # polars 1.44's thread pool cannot be re-initialised after fork (its own documentation,
        # no reset API) and a polars call in such a child hangs uninterruptibly inside Rust. The
        # PB5 path imports no polars at all, but a future import must never turn a fast run into a
        # deadlock: fall back to the serial order and say so.
        sys.stderr.write(
            "polars is initialised in this process: the fork pool is skipped (a forked child's "
            "polars thread pool cannot be re-initialised) and the books run serially\n"
        )
        return _run_books_serial(inputs, days, arms=arms, medians=medians)
    # keep the loaded archive in the permanent generation: the cyclic GC never touches (and so
    # never copies) the shared pages in the children (the fork COW discipline)
    gc.freeze()
    pending = list(names)
    running: dict[int, str] = {}
    payloads: dict[str, Mapping[str, Any]] = {}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="pb5-book-pool-") as directory:
        root = Path(directory)
        while pending or running:
            while pending and len(running) < min(workers, len(names)):
                name = pending.pop(0)
                result_path = root / f"{name}.pickle"
                pid = os.fork()
                if pid == 0:  # pragma: no cover - the child never returns
                    _book_child(name, result_path, inputs, days, arms=arms, medians=medians)
                running[pid] = name
            pid, status = os.waitpid(-1, 0)
            name = running.pop(pid)
            code = os.waitstatus_to_exitcode(status)
            if code != 0:
                _abort_workers(running)
                error_path = root / f"{name}.error"
                detail = (
                    error_path.read_text(encoding="utf-8")
                    if error_path.is_file()
                    else f"the worker exited with status {code} and left no traceback"
                )
                raise InputError(f"the {name} book failed in its worker process:\n{detail}")
            with (root / f"{name}.pickle").open("rb") as handle:
                # our own child's file in a private temp dir: never external input (S301)
                payloads[name] = pickle.load(handle)  # noqa: S301
    sources = {name: BaselineSource(**dict(payloads[name]["source"])) for name in names}
    hashes = {name: str(payloads[name]["hash"]) for name in names}
    provenance = tuple(
        MarkProvenanceRecord(
            baseline=str(row["baseline"]),
            day=date.fromisoformat(str(row["day"])),
            marks={str(k): str(v) for k, v in dict(row["mark_provenance"]).items()},
            settlement_holes=tuple(
                (str(item["instrument_id"]), str(item["instant_utc"]), str(item["reason_code"]))
                for item in row["settlement_holes"]
            ),
        )
        for name in names
        for row in payloads[name]["provenance"]
    )
    coverage = tuple(
        FundingCoverage(
            baseline=str(row["baseline"]),
            day=date.fromisoformat(str(row["day"])),
            settlements_found=int(row["settlements_found"]),
            settlement_holes=int(row["settlement_holes"]),
        )
        for name in names
        for row in payloads[name]["coverage"]
    )
    peaks = ", ".join(
        f"{name}={int(payloads[name]['peak_rss_bytes']) // (1024 * 1024)} MiB" for name in names
    )
    sys.stderr.write(
        f"book workers={min(workers, len(names))} in {time.monotonic() - started:.1f}s "
        f"(per-worker peak RSS: {peaks})\n"
    )
    return sources, hashes, provenance, coverage


def _abort_workers(running: Mapping[int, str]) -> None:
    """Stop and reap the workers still running after one of them failed (never leave a zombie)."""
    for pid in list(running):
        with contextlib.suppress(ProcessLookupError):  # pragma: no cover - already gone
            os.kill(pid, signal.SIGTERM)
    for pid in list(running):
        with contextlib.suppress(ChildProcessError):  # pragma: no cover - already reaped
            os.waitpid(pid, 0)


def _comparators(inputs: BaselineInputs, days: Sequence[date]) -> Mapping[str, Any]:
    """[G p.15]'s additional simple comparators for the report (BTC buy-and-hold and cash).

    The BTC two-point return runs from the close of the day before the first decision (the latest
    information instant the first decision can use) to the last decision day's close; the cash
    comparator is a zero-yield series over the same days ([G p.19]: no Treasury yield on collateral
    by default). A world without a usable BTC tape records the comparator as unavailable with its
    reason, never a value.
    """
    from aiquant.crypto.baselines.venue_benchmark import btc_buy_and_hold, cash_comparator

    ordered = tuple(sorted(days))
    if not ordered:
        return MappingProxyType({})
    try:
        btc = btc_buy_and_hold(
            inputs,
            instrument_id="binance_usdm:BTCUSDT",
            information_day=ordered[0] - timedelta(days=1),
            valuation_day=ordered[-1],
        )
    except InputError as error:
        btc_mapping: Mapping[str, Any] = MappingProxyType(
            {"status": "unavailable", "reason": str(error)}
        )
    else:
        btc_mapping = btc.as_mapping()
    return MappingProxyType(
        {
            "btc_buy_and_hold": btc_mapping,
            "cash": cash_comparator(ordered).as_mapping(),
        }
    )


def _sha256_file(path: Path | str) -> str:
    """The SHA-256 of a file, read in chunks (every input identity is recorded, not assumed)."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fixture_snapshot_identity(root: Path) -> Mapping[str, Any]:
    """The pb5 fixture directory's own identity (its MANIFEST.sha256 and the files it covers)."""
    manifest = root / "MANIFEST.sha256"
    files = sorted(path.name for path in root.iterdir() if path.is_file())
    return MappingProxyType(
        {
            "fixture_dir": str(root),
            "manifest_file": str(manifest),
            "manifest_sha256": _sha256_file(manifest) if manifest.is_file() else None,
            "files": files,
        }
    )


def _manifest_identity(path: Path | str) -> Mapping[str, Any]:
    """One archive manifest's identity: path, sha256, covered symbols and snapshot ids."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise InputError(f"{path}: no entries list")
    snapshot_ids = sorted(
        {
            str(entry["snapshot_id"])
            for entry in entries
            if isinstance(entry, Mapping) and "snapshot_id" in entry
        }
    )
    return MappingProxyType(
        {
            "path": str(path),
            "sha256": _sha256_file(path),
            "snapshots": len(snapshot_ids),
            "snapshot_ids": snapshot_ids,
        }
    )


def _membership_log_identity(path: Path | str) -> Mapping[str, Any]:
    """The PB2 membership log's identity: path, sha256, rows, decision days and instruments."""
    log = Path(path)
    decisions: set[str] = set()
    instruments: set[str] = set()
    rows = 0
    with gzip.open(log, "rt", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, Mapping) or "decision_time_utc" not in row:
                raise InputError(f"{log}: a row is not a universe_member record")
            rows += 1
            decisions.add(str(row["decision_time_utc"]))
            instruments.add(str(row.get("instrument_id", "")))
    return MappingProxyType(
        {
            "path": str(log),
            "sha256": _sha256_file(log),
            "rows": rows,
            "decision_days": len(decisions),
            "instruments": len(instruments),
        }
    )


def _exchange_info_identity(path: Path | str) -> Mapping[str, Any]:
    """The exchangeInfo snapshot's identity: path, sha256, symbols and the WP1 snapshot id.

    The id is the raw-zone directory name when the file sits in the ``<provider>/<snapshot_id>/``
    layout (the PB2 registry's own convention); otherwise the id is ``None`` and the sha256 is the
    identity that remains.
    """
    file = Path(path)
    payload = json.loads(file.read_text(encoding="utf-8"))
    symbols = payload.get("symbols")
    if not isinstance(symbols, list) or not symbols:
        raise InputError(f"{path}: the exchangeInfo payload has no symbols")
    return MappingProxyType(
        {
            "path": str(file),
            "sha256": _sha256_file(file),
            "snapshot_id": file.parent.name or None,
            "symbols": len(symbols),
        }
    )


def _declared_arms(inputs: BaselineInputs) -> Mapping[str, str]:
    """The carry arms present in the world ([G p.16]: BTC and ETH only).

    The rule lives in :func:`aiquant.crypto.baselines.daily.declared_carry_arms`, which
    :func:`~aiquant.crypto.baselines.daily.run_all` also applies: an arm the world declares is
    either passed to the run or the run refuses, never silently omitted.
    """
    return daily_module.declared_carry_arms(inputs)


def _source_from_records(
    name: str,
    records: Sequence[daily_module.DailyBaselineRecord],
    inputs: BaselineInputs,
) -> BaselineSource:
    """Map one baseline's daily records onto the report contract.

    The [G p.16] 1x/2x/3x scenarios and the no-cost variant come from the driver's per-day
    ``cost_scenarios`` (every series is a full end-to-end recomputation); the account equity path
    comes from the records' own closings, so the packet reconciles with the account it reports.
    """
    parameters = inputs.parameters_or_raise
    denominators = _denominators(parameters)
    denominator, label = denominators[name]
    scenario_names = sorted(
        {
            key
            for record in records
            for key in record.cost_scenarios
            if key != daily_module.NO_COST_KEY
        }
    )
    starting = records[0].equity_start_usd if records else parameters.starting_equity_usd
    return BaselineSource(
        name=name,
        label=_labels()[name],
        denominator_usd=denominator,
        denominator_label=label,
        precision_text=parameters.precision.text,
        starting_equity_usd=starting,
        equity_usd=tuple(record.equity_end_usd for record in records),
        cost_scenarios=MappingProxyType(
            {
                scenario: tuple(record.cost_scenarios[scenario] for record in records)
                for scenario in scenario_names
            }
        ),
        days=tuple(record.day for record in records),
        net_returns=tuple(record.net_return for record in records),
        no_cost_returns=tuple(record.no_cost_return for record in records),
        gross_pnl_usd=tuple(record.gross_pnl_usd for record in records),
        funding_usd=tuple(record.funding_usd for record in records),
        trading_costs_usd=tuple(record.trading_costs_usd for record in records),
        gross_exposure=tuple(record.gross_exposure for record in records),
        net_exposure=tuple(record.net_exposure for record in records),
        turnover=tuple(record.turnover for record in records),
        cost_components=MappingProxyType(
            {
                record.day: MappingProxyType(
                    {
                        "fee": record.fee_usd,
                        "half_spread": record.half_spread_usd,
                        "impact": record.slippage_impact_usd,
                    }
                )
                for record in records
            }
        ),
        contributions=MappingProxyType({record.day: record.contributions for record in records}),
        signed_exposure=MappingProxyType(
            {record.day: record.signed_exposure for record in records}
        ),
        eligible_counts=MappingProxyType(
            {
                record.day: len(inputs.eligibility.get(record.day, ()))
                for record in records
                if record.day in inputs.eligibility
            }
        ),
        missing_data=_missing_data(records),
    )


def _labels() -> Mapping[str, str]:
    return MappingProxyType(
        {
            "trend": (
                "the time-series trend baseline ([G p.16]); a volatility target is a convention, "
                "not a promise ([G p.19])"
            ),
            "xsmom": (
                "the cross-sectional momentum baseline ([G p.16]): a project adaptation, not an "
                "exact Liu-Tsyvinski-Wu claim"
            ),
            "carry": (
                "the funding-carry baseline ([G p.16]): financing and limits to arbitrage, not a "
                "constant yield"
            ),
            "venue_benchmark": (
                "the equal-weight venue return benchmark with one-decision-lagged membership "
                "(PD18, [G p.15]): the market-wide label does not apply to it"
            ),
        }
    )


def _denominators(parameters: BaselineParameters) -> Mapping[str, tuple[Fraction, str]]:
    starting = parameters.starting_equity_usd
    return MappingProxyType(
        {
            "trend": (starting, "1.0 starting equity with the PD21 cash buffer disclosed"),
            "xsmom": (starting, "1.0 starting equity ([G p.16])"),
            "carry": (
                starting * parameters.carry_design_capital_fraction,
                "the committed capital 1.15E (PD16 v2/D84); the deployed figure is reported beside "
                "it (D99 E-2)",
            ),
            "venue_benchmark": (Fraction(1), "1.0 (a return-space comparator; [G p.15])"),
        }
    )


def _missing_data(
    records: Sequence[daily_module.DailyBaselineRecord],
) -> tuple[MissingDecision, ...]:
    """The [G p.16] missing-data decisions of a series, **per instrument** where one is known.

    Every per-instrument event the driver recorded (a PD22 skip, a PD24 unfilled or dropped order,
    a PD27 refusal, a standing carried position) is a row naming its instrument and its [G p.7]
    code; a decision-level event the record itself flags (``missing_reason``, e.g. a min-4
    suspension) is the only empty-instrument row - an annotation is never mistaken for a missing
    value and a missing value is never a silent zero.
    """
    out: list[MissingDecision] = []
    for record in records:
        for instrument_id, code in record.skipped:
            out.append(
                MissingDecision(day=record.day, instrument_id=instrument_id, reason_code=code)
            )
        if record.missing_reason is not None:
            out.append(
                MissingDecision(day=record.day, instrument_id="", reason_code=record.missing_reason)
            )
    return tuple(out)


def _reason(note: str) -> str:
    """The [G p.7] reason code a note names, defaulting to ``unknown`` (never a silent zero)."""
    for code in (
        "pre_listing",
        "no_trade",
        "outage",
        "late_publication",
        "schema_error",
        "terminated",
    ):
        if code in note:
            return code
    return "unknown"


def _header(
    spec: CryptoSpec,
    spec_path: Path | str,
    inputs: BaselineInputs,
    days: Sequence[date],
    *,
    data_snapshots: Mapping[str, Any] | None = None,
    span_note: Mapping[str, Any] | None = None,
    funding_coverage: Sequence[FundingCoverage] = (),
) -> Mapping[str, Any]:
    commit = code_commit(REPO_ROOT, allow_dirty=True)
    parameters = inputs.parameters_or_raise
    sample = f"{min(days).isoformat()} .. {max(days).isoformat()}" if days else "none"
    header: dict[str, Any] = {
        "report": "pb5_crypto_baselines",
        "spec_path": str(spec_path),
        "spec_status": str(spec.value("metadata.status")),
        "spec_file_sha256": spec.sha256,
        "spec_canonical_json_sha256": spec_hash(spec.tree),
        "code_commit": commit,
        "code_commit_short": commit[:7],
        # the exact source that produced the run: a '-dirty' commit alone does not identify it
        "source_digest": source_digest(REPO_ROOT / "src" / "aiquant"),
        "venue": "binance_usdm (linear stablecoin-margined perpetuals; [G p.13])",
        "sample_dates": sample,
        "decision_days": len(days),
        "fill_convention": (
            "PD20/D83: the open of the first hourly bar opening one hour after the 00:00 UTC "
            "decision; no fill occurs at the signal price"
        ),
        "precision": parameters.precision.text,
        "annualization": ANNUALIZATION,
        "cost_scenario": (
            "declared conservative cost scenario (PD10: taker 5 bp + half-spread 2 bp + impact "
            "3 bp per side at 1x/2x/3x)"
        ),
        "starting_equity_usd": str(parameters.starting_equity_usd),
        "eligible_source": (
            "the PB2 eligibility ledger (R-1: the baselines rank and trade that universe and "
            "never re-decide it)"
        ),
        "data_snapshots": dict(data_snapshots or {}),
        "verdict_label": "VENUE ADAPTATION (venue, sample and specification version stated)",
        "no_flattering_window": (
            "[G p.16]: every cost scenario is computed end to end; no window is selected"
        ),
    }
    if any(row.settlement_holes for row in funding_coverage):
        # class-13 decision: the residual settlements the venue's mark tape does not carry are
        # published as the funding coverage (rows found / expected per baseline), so a freeze
        # carries the limitation; the per-day holes themselves live in the provenance sidecar.
        # A run with no holes adds NO key, so the fixture's bytes cannot move.
        by_baseline: dict[str, dict[str, Any]] = {}
        for row in funding_coverage:
            totals = by_baseline.setdefault(
                row.baseline,
                {"settlements_found": 0, "settlements_missing": 0},
            )
            totals["settlements_found"] += row.settlements_found
            totals["settlements_missing"] += row.settlement_holes
        for totals in by_baseline.values():
            found = int(totals["settlements_found"])
            missing = int(totals["settlements_missing"])
            totals["settlements_expected"] = found + missing
            totals["coverage"] = f"{found}/{found + missing}"
            totals["holes_listed_in"] = "the mark-provenance sidecar (settlement_holes rows)"
        header["funding_coverage"] = {
            "definition": (
                "the settlements the run's own funding reads touched: found = the D98 marks the "
                "venue's tape carries, expected = found + the documented holes (class-13 "
                "decision, [G p.7]: a settlement with no published mark is skipped and recorded, "
                "never valued at a guessed number)"
            ),
            "baselines": {name: dict(totals) for name, totals in sorted(by_baseline.items())},
        }
    if span_note is not None:
        # class-11 decision: the effective span ends at the last decision day whose full cycle
        # (the signal window and the next-hour fill) is archive-provable; the excluded days are
        # recorded here, never silently dropped. A fixture run excludes nothing and adds nothing,
        # so the frozen bytes never move.
        header["decision_span"] = dict(span_note)
    return MappingProxyType(header)


# ----------------------------------------------------------------------------------- freeze
def print_freeze(
    run: FixtureRun,
    spec_path: Path | str,
    *,
    frozen_at_utc: str,
    data_snapshots: Mapping[str, Any] | None = None,
    allow_dirty: bool = True,
) -> Mapping[str, Any]:
    """Print and return the freeze manifest ([G p.16]: spec hash, commit, baseline hashes).

    ``data_snapshots`` carries the input identities the freeze was computed from (design section
    4.5: PB6 traces a verdict to its data snapshot ids); the fixture's fixed required key set is
    unchanged and the identities ride beside it - including the ``source_digest`` of the exact
    source tree, so even a ``-dirty`` run identifies its code. ``allow_dirty=False`` refuses a
    ``-dirty`` tree outright (the real ``--freeze`` run must pin a committed source).

    Raises:
        RunnerError: the source paths are dirty and ``allow_dirty`` is false.
    """
    spec = load_frozen_crypto_spec(spec_path)
    commit = code_commit(REPO_ROOT, allow_dirty=allow_dirty)
    snapshots: dict[str, Any] = dict(data_snapshots or {})
    snapshots["source_digest"] = source_digest(REPO_ROOT / "src" / "aiquant")
    denominators = {name: source.denominator_label for name, source in run.report.sources.items()}
    manifest = freeze_manifest(
        spec_path=str(spec_path),
        spec_status=str(spec.value("metadata.status")),
        spec_file_sha256=spec.sha256,
        spec_canonical_json_sha256=spec_hash(spec.tree),
        code_commit=commit,
        frozen_at_utc=frozen_at_utc,
        baseline_hashes={
            name: (f"src/aiquant/crypto/baselines/{name}.py", digest)
            for name, digest in run.baseline_hashes.items()
        },
        denominators=denominators,
        data_snapshots=snapshots,
        comparators=dict(run.report.comparators),
    )
    payload = json.dumps(_jsonable(dict(manifest.as_mapping())), sort_keys=True, indent=2)
    digest = hashlib.sha256((payload + "\n").encode("utf-8")).hexdigest()
    sys.stdout.write(
        "baseline freeze manifest ([G p.16]: saved before any agent search)\n"
        + payload
        + f"\nmanifest sha256={digest}\n"
    )
    return manifest.as_mapping()


def _jsonable(value: Any) -> Any:
    """Convert fractions for ``json.dumps`` (the digest form above the limit, never a float).

    The freeze/manifest payloads are built from the report's own values, so their exact fractions
    take the same class-7 route as the report's
    (:func:`~aiquant.crypto.baselines.exact.exact_text`).
    """
    if isinstance(value, Fraction):
        return exact_text(value)
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, date):
        return value.isoformat()
    return value


# ------------------------------------------------------------------------------- real data
def read_eligibility_log(path: Path | str) -> Mapping[date, tuple[str, ...]]:
    """The PB2 universe per decision from the gitignored membership log (``universe_member`` rows).

    Raises:
        InputError: the log is missing or a row is not a ``universe_member`` record.
    """
    log = Path(path)
    if not log.is_file():
        raise InputError(
            f"{log}: the PB2 membership log is missing; run `make crypto-audit` first "
            "(the baselines rank and trade the PB2 universe, R-1)"
        )
    grouped: dict[date, list[str]] = {}
    with gzip.open(log, "rt", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, Mapping) or "decision_time_utc" not in row:
                raise InputError(f"{log}: a row is not a universe_member record")
            day = datetime.fromisoformat(
                str(row["decision_time_utc"]).replace("Z", "+00:00")
            ).date()
            if row.get("eligible"):
                grouped.setdefault(day, []).append(str(row["instrument_id"]))
    if not grouped:
        raise InputError(f"{log}: no eligible instrument at any decision")
    return MappingProxyType({day: tuple(sorted(ids)) for day, ids in sorted(grouped.items())})


@dataclass(frozen=True)
class RealData:
    """The real-data inputs and the PD27 participation medians the driver sized against."""

    inputs: BaselineInputs
    #: ``decision day -> instrument -> trailing median hourly quote volume`` (PD27's 720 completed
    #: hours). A day or instrument absent here has no computable median; its orders are refused.
    participation_medians: Mapping[date, Mapping[str, Fraction]]
    #: Peak counts, for the run's memory bound (the loader streams the archive).
    daily_bars_loaded: int
    hourly_fill_bars_loaded: int
    mark_bars_loaded: int
    funding_rows_loaded: int
    #: Which source supplied the execution terms of each tier (the run's header records it): the
    #: live UM snapshot (current) and, for a delisted symbol, the committed PB2 universe report's
    #: own published row with its sha256 (D110's archive-derived tier) - never an invented number.
    terms_sources: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))


class _ParticipationWindow:
    """The PD27 trailing median hourly quote volume of one instrument, streamed.

    The window is the ``window_hours`` **completed** hourly bars ending at a decision instant: bars
    with ``open_time <= instant - 1h`` and ``open_time >= instant - window_hours`` (PD27: 30
    completed days). Rows must arrive in ascending ``open_time`` order; a decision is answered once
    every bar with ``open_time <= instant - 1h`` has been fed, so the median never reads a bar that
    has not closed at the decision instant.
    """

    def __init__(self, window_hours: int) -> None:
        if window_hours < 1:
            raise InputError("the PD27 participation window needs at least one hour")
        self.window_hours = window_hours
        self._pending: deque[tuple[datetime, Fraction]] = deque()
        self._window: deque[tuple[datetime, Fraction]] = deque()
        self._sorted: list[Fraction] = []
        self._last_open: datetime | None = None

    def extend(self, rows: Sequence[tuple[datetime, Fraction]]) -> None:
        """Feed one archive entry's rows (ascending, no duplicates)."""
        for opened, volume in rows:
            if self._last_open is not None and opened <= self._last_open:
                raise InputError(
                    f"the hourly kline rows must be strictly chronological: {opened.isoformat()} "
                    f"follows {self._last_open.isoformat()}"
                )
            self._last_open = opened
            self._pending.append((opened, volume))

    def medians_at(self, decision_instants: Sequence[datetime]) -> Mapping[date, Fraction]:
        """Answer every decision instant the fed rows can already settle (ascending instants).

        An instant is answered once **every bar completed by it** has been fed (the last fed row
        opens at or after ``instant - 1h``); later instants are deferred until more rows arrive, so
        a median never reads a bar that had not closed at its decision instant. A decision whose
        window does not hold exactly ``window_hours`` completed bars is left unanswered (its orders
        are refused, never filled uncapped).
        """
        out: dict[date, Fraction] = {}
        for instant in decision_instants:
            latest = instant - HOUR
            while self._pending and self._pending[0][0] <= latest:
                opened, volume = self._pending.popleft()
                self._window.append((opened, volume))
                insort(self._sorted, volume)
            if self._last_open is None or self._last_open < latest:
                break  # the stream may still carry bars for this window: defer it
            earliest = instant - timedelta(hours=self.window_hours)
            while self._window and self._window[0][0] < earliest:
                _, expired = self._window.popleft()
                del self._sorted[bisect_left(self._sorted, expired)]
            if len(self._window) == self.window_hours:
                out[instant.date()] = _median(self._sorted)
        return MappingProxyType(out)


def _median(sorted_values: Sequence[Fraction]) -> Fraction:
    """The exact median of a sorted, non-empty sequence (the mean of the two middles if even)."""
    count = len(sorted_values)
    middle = count // 2
    if count % 2:
        return sorted_values[middle]
    return (sorted_values[middle - 1] + sorted_values[middle]) / 2


def load_real_inputs(
    *,
    spec: CryptoSpec,
    spec_path: Path | str,
    membership_log: Path | str,
    klines_manifest: Path | str,
    funding_manifest: Path | str | None,
    mark_manifest: Path | str | None,
    exchange_info: Path | str,
    raw_root: Path | str,
    spot_exchange_info: Path | str | None = None,
    universe_report: Path | str | None = None,
    spot_klines_manifest: Path | str | None = None,
) -> RealData:
    """Build the real-data inputs and the PD27 medians from the PB1 archive and the PB2 universe.

    The readers are deliberately strict: a file whose rows do not match the documented
    shape is refused (D88: never parsed best-effort), and an instrument without metadata cannot be
    sized. The archive is **streamed**: only the PB2 universe's instruments (plus the two carry
    arms and the BTC comparator) are materialised, the settlement marks are kept only at the hours
    a settlement read can touch, and the hourly quote volumes feed the PD27 rolling window without
    being stored.

    The carry arm's **spot leg** is built from the archive's own spot data ([G p.13]: BTC/ETH spot
    klines for the matched legs): the ``spot_klines`` entries of the klines manifest become the spot
    instrument's bars and the spot leg's terms come from ``spot_exchange_info`` (the venue's spot
    ``exchangeInfo`` snapshot; the UM snapshot carries no spot rows). An arm whose spot metadata or
    spot tape is not sourced **refuses** - the spot lot step and minimum notional are venue numbers
    and are never invented - and the carry is never silently omitted.

    **Metadata tiers** (D110's two-tier model; R-1). The PB2 ledger RETAINS the delisted contracts
    the live exchangeInfo no longer lists ([G p.14] forbids excluding them retrospectively), so an
    eligible instrument the snapshot lacks takes its execution terms from the ledger's own
    published row in the COMMITTED universe report (``universe_report``; the ``lot_step`` and
    ``min_notional`` exactly as the report states them, with its sha256 recorded) - never a
    substituted or invented venue number. An instrument in NEITHER source keeps no terms and is
    recorded as unsourced; sizing it refuses with the typed metadata error.

    Raises:
        InputError: a needed manifest, snapshot or metadata row is missing, or a [G p.16] carry
            arm declared by the perpetual universe has no sourced spot leg.
    """
    from aiquant.adapters.binance_archive import Feed, parse_funding_csv
    from aiquant.crypto.universe_audit import daily_bars_for_rows

    eligibility = read_eligibility_log(membership_log)
    decision_days = sorted(eligibility)
    decision_instants = [_decision_instant_of(day) for day in decision_days]
    parameters = BaselineParameters.from_spec(spec, spec_path=spec_path)
    terms = _terms_from_exchange_info(exchange_info)
    if spot_exchange_info is not None:
        terms = list(terms) + _spot_terms_from_exchange_info(spot_exchange_info)
    eligible_instruments = {instrument_id for ids in eligibility.values() for instrument_id in ids}
    keep = eligible_instruments | set(CARRY_ARMS)
    terms, terms_sources = _complete_terms_with_universe_report(
        terms, needed=eligible_instruments, universe_report=universe_report
    )
    klines = _manifest_entries(klines_manifest, feeds=("um_klines",))
    # the spot tape: the PB1 acquisition writes ONE manifest PER FEED DIRECTORY (klines, funding,
    # mark, spot), so the real deployment passes it separately; a manifest that carries the
    # ``spot_klines`` entries itself (the synthetic slices, and any merged manifest) still works
    spot_klines = _manifest_entries(klines_manifest, feeds=("spot_klines",))
    if spot_klines_manifest is not None:
        spot_klines = {**spot_klines, **_manifest_entries(spot_klines_manifest)}
    provider = _provider_of(klines_manifest)
    _refuse_unsourced_arms(terms, {_spot_instrument_id(symbol) for symbol in spot_klines})
    fill_hours = {day - timedelta(days=1) for day in decision_days} | set(decision_days)
    daily: list[DailyBar] = []
    hourly: list[HourlyBar] = []
    medians: dict[date, dict[str, Fraction]] = {day: {} for day in decision_days}
    windows = {
        _instrument_id(symbol): _ParticipationWindow(parameters.ledger.participation_window_hours)
        for symbol in klines
        if _instrument_id(symbol) in keep
    }
    for symbol, entries in sorted(klines.items()):
        instrument_id = _instrument_id(symbol)
        if instrument_id not in keep:
            continue
        window = windows[instrument_id]
        for entry in entries:
            rows = _parse_zip_rows(raw_root, provider, entry, Feed.UM_KLINES)
            daily.extend(_daily_rows(instrument_id, daily_bars_for_rows(rows)))
            hourly.extend(_fill_rows(instrument_id, rows, fill_hours))
            window.extend(_hourly_volume_rows(rows))
        for day, value in window.medians_at(decision_instants).items():
            medians[day][instrument_id] = value
    # the carry legs' spot tape ([G p.13]: BTC/ETH spot klines only, no other spot data in 0B);
    # the spot leg is uncapped (design section 4.3.2: the perpetual archive does not price spot
    # volume), so no PD27 window is built for it
    for symbol, entries in sorted(spot_klines.items()):
        instrument_id = _spot_instrument_id(symbol)
        for entry in entries:
            rows = _parse_zip_rows(raw_root, provider, entry, Feed.SPOT_KLINES)
            daily.extend(_daily_rows(instrument_id, daily_bars_for_rows(rows)))
            hourly.extend(_fill_rows(instrument_id, rows, fill_hours))
    funding: list[FundingRow] = []
    needed_marks: dict[str, set[datetime]] = {}
    if funding_manifest is not None:
        funding_entries = _manifest_entries(funding_manifest)
        funding_provider = _provider_of(funding_manifest)
        for symbol, entries in sorted(funding_entries.items()):
            instrument_id = _instrument_id(symbol)
            if instrument_id not in keep:
                continue
            for entry in entries:
                text = _zip_text(raw_root, funding_provider, entry)
                parsed = parse_funding_csv(text, str(entry.get("snapshot_id", symbol)))
                for row in parsed.rows:
                    instant = _floor_hour_ms(row.calc_time_ms)
                    funding.append(
                        FundingRow(
                            instrument_id=instrument_id,
                            calc_time_utc=instant,
                            interval_hours=int(row.funding_interval_hours),
                            rate_decimal=Fraction(str(row.last_funding_rate_decimal)),
                        )
                    )
                    # the D98 read is the bar opening at the settlement hour; the D86 alternative
                    # needs the previous hour's close (panels.settlement_mark_read)
                    needed_marks.setdefault(instrument_id, set()).update({instant, instant - HOUR})
    marks: list[HourlyBar] = []
    if mark_manifest is not None:
        mark_provider = _provider_of(mark_manifest)
        for symbol, entries in sorted(_manifest_entries(mark_manifest).items()):
            instrument_id = _instrument_id(symbol)
            wanted = needed_marks.get(instrument_id)
            if not wanted:
                continue
            for entry in entries:
                rows = _parse_zip_rows(raw_root, mark_provider, entry, Feed.UM_MARK_PRICE_KLINES)
                marks.extend(_mark_rows(instrument_id, rows, wanted))
    # the archive's DECLARED coverage (the klines manifest's own periods per symbol): the
    # class-9 disambiguation between a venue no-trade day and an acquisition hole
    periods: dict[str, set[tuple[int, int]]] = {}
    for symbol, entries in klines.items():
        instrument_id = _instrument_id(symbol)
        for entry in entries:
            period = str(entry.get("period", ""))
            if len(period) == 7 and period[4] == "-":
                periods.setdefault(instrument_id, set()).add((int(period[:4]), int(period[5:7])))
    inputs = BaselineInputs(
        daily_bars=index_by_instrument(daily),
        hourly_bars=index_by_instrument(hourly),
        mark_bars=index_by_instrument(marks),
        funding=index_by_instrument(funding),
        terms=MappingProxyType({row.instrument_id: row for row in terms}),
        eligibility=eligibility,
        parameters=parameters,
        archive_periods=MappingProxyType(
            {name: frozenset(values) for name, values in sorted(periods.items())}
        ),
    )
    return RealData(
        inputs=inputs,
        participation_medians=MappingProxyType(
            {
                day: MappingProxyType(dict(sorted(values.items())))
                for day, values in sorted(medians.items())
            }
        ),
        daily_bars_loaded=len(daily),
        hourly_fill_bars_loaded=len(hourly),
        mark_bars_loaded=len(marks),
        funding_rows_loaded=len(funding),
        terms_sources=terms_sources,
    )


def _decision_instant_of(day: date) -> datetime:
    """The 00:00 UTC decision instant of a decision day."""
    from aiquant.crypto.baselines.trend import decision_instant_utc

    return decision_instant_utc(day)


def _hourly_volume_rows(rows: Sequence[Any]) -> list[tuple[datetime, Fraction]]:
    """``(open_time, quote_volume)`` of every hourly kline row (the PD27 window's input)."""
    return [
        (
            datetime.fromtimestamp(row.open_time_ms / 1000, tz=UTC),
            Fraction(str(row.quote_volume)),
        )
        for row in rows
    ]


def _instrument_id(symbol: str) -> str:
    return f"binance_usdm:{symbol}"


def _provider_of(path: Path | str) -> str:
    """The raw-zone provider segment of a PB1 manifest (`universe_audit.manifest_provider`).

    The helper takes the **raw payload**, not the symbol-grouped mapping (the superseded call passed
    the grouped mapping, which carries neither `provider` nor `entries` and always refused).
    """
    from aiquant.crypto.universe_audit import manifest_provider

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise InputError(f"{path}: the manifest must be a mapping")
    return manifest_provider(payload)


def _manifest_entries(
    path: Path | str, *, feeds: Sequence[str] | None = None
) -> Mapping[str, list[Mapping[str, Any]]]:
    """One PB1 archive manifest's entries, grouped by symbol and filtered by feed.

    ``feeds`` selects the archive feeds a caller wants (a PB1 manifest covers every feed of its
    acquisition run; an entry without a ``feed`` field is the klines feed, the manifests the small
    synthetic worlds write).
    """
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise InputError(f"{path}: no entries list")
    out: dict[str, list[Mapping[str, Any]]] = {}
    for entry in entries:
        if not isinstance(entry, Mapping) or "symbol" not in entry:
            raise InputError(f"{path}: every entry must name a symbol")
        if feeds is not None and str(entry.get("feed", "um_klines")) not in feeds:
            continue
        out.setdefault(str(entry["symbol"]), []).append(entry)
    return out


def _zip_text(raw_root: Path | str, provider: str, entry: Mapping[str, Any]) -> str:
    import zipfile

    snapshot_id = str(entry["snapshot_id"])
    directory = Path(raw_root) / provider / snapshot_id
    files = [
        path
        for path in sorted(directory.iterdir())
        if path.is_file() and path.name != "manifest.json"
    ]
    if len(files) != 1 or files[0].suffix != ".zip":
        raise InputError(f"{directory}: expected exactly one snapshot zip")
    with zipfile.ZipFile(files[0]) as archive:
        names = archive.namelist()
        if len(names) != 1:
            raise InputError(f"{files[0]}: expected exactly one zip member")
        return archive.read(names[0]).decode("utf-8")


def _parse_zip_rows(
    raw_root: Path | str, provider: str, entry: Mapping[str, Any], feed: Any
) -> Sequence[Any]:
    from aiquant.adapters.binance_archive import parse_kline_csv

    text = _zip_text(raw_root, provider, entry)
    return parse_kline_csv(feed, text, str(entry.get("snapshot_id", ""))).rows


def _daily_rows(instrument_id: str, bars: Sequence[Any]) -> Iterable[DailyBar]:
    """Map derived daily bars onto the driver's contract, keeping every bar's reason.

    A bar is usable iff it is complete (24/24 hours) with a positive close (PD2/PD23); an unusable
    bar carries a [G p.7] code and never a silent zero. The bar's own ``stale_reason`` wins when it
    NAMES a real code; it is ``None`` for a merely incomplete day, and an incomplete UTC day
    (fewer than the 24 hourly slots) is ``no_trade`` - the venue omits the hours without trades
    ([G p.14]'s classification, the same convention ``universe_audit`` applies to a row-less day
    inside an archived month and the PB2 window reader records for the same fact, and the reason
    the fixture CSV loader defaults to). The real archive carries such days (the BTC/ETH spot
    tape's 2018-06-26 has 14 hours, snapshot ``binance-20894cb34d1049cb``; ``ADAUSDT 2020-01-31``
    on the UM side), so the fallback is a real path, not a corner.
    """
    for bar in bars:
        usable = bar.is_usable if hasattr(bar, "is_usable") else bar.hours == 24
        stale = getattr(bar, "stale_reason", None)
        reason = None
        if not usable:
            reason = stale if stale in REASON_CODES else "no_trade"
        yield DailyBar(
            instrument_id=instrument_id,
            day_utc=bar.day,
            close_usd=bar.close,
            quote_volume_usd=bar.quote_volume,
            hours_present=int(bar.hours),
            usable=bool(usable),
            reason=reason,
        )


def _fill_rows(instrument_id: str, rows: Sequence[Any], days: set[date]) -> Iterable[HourlyBar]:
    for row in rows:
        opened = datetime.fromtimestamp(row.open_time_ms / 1000, tz=UTC)
        hour = opened.hour
        if hour not in (0, 1) or opened.date() not in days:
            continue
        yield HourlyBar(
            instrument_id=instrument_id,
            open_time_utc=opened,
            close_time_utc=datetime.fromtimestamp(row.close_time_ms / 1000, tz=UTC),
            open_usd=Fraction(str(row.open)),
            close_usd=Fraction(str(row.close)),
            quote_volume_usd=Fraction(str(row.quote_volume)),
        )


def _mark_rows(
    instrument_id: str, rows: Sequence[Any], wanted: set[datetime] | None = None
) -> Iterable[HourlyBar]:
    """The hourly mark bars, kept only at the hours a settlement read can touch.

    ``wanted`` is the set of settlement hours (and their predecessors, the D86 alternative) of the
    instrument; the archive holds ~18M mark bars across the venue and a settlement read touches at
    most three per day per instrument, so the filter is the loader's memory bound. ``None`` keeps
    every row (the small-world tests).
    """
    for row in rows:
        opened = datetime.fromtimestamp(row.open_time_ms / 1000, tz=UTC)
        if wanted is not None and opened not in wanted:
            continue
        yield HourlyBar(
            instrument_id=instrument_id,
            open_time_utc=opened,
            close_time_utc=datetime.fromtimestamp(row.close_time_ms / 1000, tz=UTC),
            open_usd=Fraction(str(row.open)),
            close_usd=Fraction(str(row.close)),
            quote_volume_usd=Fraction(0),
        )


def _floor_hour_ms(milliseconds: int) -> datetime:
    """The venue's settlement time floored to the hour (D98/PB1's 1 ms artefact rule)."""
    instant = datetime.fromtimestamp(milliseconds / 1000, tz=UTC)
    return instant.replace(minute=0, second=0, microsecond=0)


def _terms_from_exchange_info(path: Path | str) -> list[InstrumentTerms]:
    """The perpetual instruments of one ``exchangeInfo`` snapshot (the UM venue snapshot)."""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    symbols = payload.get("symbols")
    if not isinstance(symbols, list) or not symbols:
        raise InputError(f"{path}: the exchangeInfo payload has no symbols")
    out: list[InstrumentTerms] = []
    for row in symbols:
        if not isinstance(row, Mapping) or row.get("contractType") != "PERPETUAL":
            continue
        symbol = str(row["symbol"])
        out.append(
            InstrumentTerms(
                instrument_id=_instrument_id(symbol),
                symbol=symbol,
                lot_step=_filter_value(row, "LOT_SIZE", "stepSize"),
                min_notional_usd=_min_notional(row),
                funding_interval_hours=None,
            )
        )
    return out


def _spot_terms_from_exchange_info(path: Path | str) -> list[InstrumentTerms]:
    """The spot instruments of one venue **spot** ``exchangeInfo`` snapshot ([G p.13]).

    A spot row carries no ``contractType`` (the venue's spot payload) or the explicit ``SPOT``; the
    spot instrument's id follows the fixture/design convention ``binance_spot:<SYMBOL>_SPOT`` and
    its lot step and minimum notional come from the snapshot's own filters - never from the
    perpetual row (a venue number is never substituted).
    """
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    symbols = payload.get("symbols")
    if not isinstance(symbols, list) or not symbols:
        raise InputError(f"{path}: the spot exchangeInfo payload has no symbols")
    out: list[InstrumentTerms] = []
    for row in symbols:
        if not isinstance(row, Mapping) or row.get("contractType") not in (None, "SPOT"):
            continue
        symbol = str(row["symbol"])
        out.append(
            InstrumentTerms(
                instrument_id=_spot_instrument_id(symbol),
                symbol=f"{symbol}_SPOT",
                lot_step=_filter_value(row, "LOT_SIZE", "stepSize"),
                min_notional_usd=_min_notional(row),
                is_spot=True,
                funding_interval_hours=None,
            )
        )
    if not out:
        raise InputError(
            f"{path}: the snapshot declares no spot instrument (a spot exchangeInfo row carries no "
            "contractType or the explicit SPOT); the carry legs' spot metadata is never invented"
        )
    return out


def _terms_from_universe_report(
    path: Path | str, *, needed: set[str]
) -> tuple[list[InstrumentTerms], list[dict[str, Any]]]:
    """The archive-derived tier: the committed PB2 universe report's published instrument rows.

    ``needed`` holds instrument ids (``binance_usdm:EOSUSDT``); the report's rows name symbols.
    D110's two-tier metadata model RETAINS a delisted contract ([G p.14] forbids excluding it
    retrospectively): the live exchangeInfo no longer lists it, so its ``lot_size``/``notional``
    come from the ledger's own published row - the execution terms are exactly the numbers PB2
    published for the universe the baselines are required to trade (R-1), never substituted or
    invented. The companion list is the record of what was taken (symbol, ``metadata_source``,
    ``derived_spec_defaults``, the family and the row's effective window) for the run's header.

    Raises:
        InputError: the file is not a PB2 universe report, or a needed row carries no published
            ``lot_step``/``min_notional``.
    """
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = payload.get("instruments") if isinstance(payload, Mapping) else None
    if not isinstance(rows, list):
        raise InputError(f"{path}: not a PB2 universe report (no instruments list)")
    out: list[InstrumentTerms] = []
    taken: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise InputError(f"{path}: every instrument row must be a mapping")
        symbol = row.get("symbol")
        if not isinstance(symbol, str) or _instrument_id(symbol) not in needed:
            continue
        lot_step = row.get("lot_step")
        min_notional = row.get("min_notional")
        if lot_step is None or min_notional is None:
            raise InputError(
                f"{path}: {symbol} carries no published lot_step/min_notional; a venue number is "
                "never invented"
            )
        out.append(
            InstrumentTerms(
                instrument_id=_instrument_id(symbol),
                symbol=symbol,
                lot_step=Fraction(str(lot_step)),
                min_notional_usd=Fraction(str(min_notional)),
                funding_interval_hours=None,
            )
        )
        taken.append(
            {
                "instrument_id": _instrument_id(symbol),
                "metadata_source": str(row.get("metadata_source")),
                "derived_spec_defaults": bool(row.get("derived_spec_defaults")),
                "contract_family": row.get("contract_family"),
                "effective_from_utc": row.get("effective_from_utc"),
                "effective_to_utc": row.get("effective_to_utc"),
            }
        )
    return out, taken


def _complete_terms_with_universe_report(
    terms: Sequence[InstrumentTerms],
    *,
    needed: set[str],
    universe_report: Path | str | None,
) -> tuple[list[InstrumentTerms], Mapping[str, Any]]:
    """Complete the execution terms with the committed universe report's archive-derived tier.

    The live UM snapshot's rows are the current tier (PD8) and win wherever they exist. An
    **eligible universe member** the snapshot lacks (a delisted contract the PB2 ledger retained,
    D110) takes the report's own published row; a member in **neither** source keeps no terms - it
    is recorded
    as unsourced here and refused, typed, wherever the driver tries to size it. The [G p.16] carry
    arms are deliberately outside this tier: they are not universe members, their metadata is the
    pinned venue snapshots' and a missing arm refuses loudly
    (:func:`_refuse_unsourced_arms`), never from the report. The returned record names each tier's
    source (and the report's sha256), so the run's header shows where every execution number came
    from.
    """
    sourced = {row.instrument_id for row in terms}
    missing = sorted(needed - sourced)
    report_path = Path(universe_report) if universe_report is not None else DEFAULT_UNIVERSE_REPORT
    archive_derived: dict[str, Any] = {"tier": "archive_derived_report", "path": str(report_path)}
    if missing and universe_report is not None and not report_path.is_file():
        raise InputError(
            f"{report_path}: the declared PB2 universe report is missing; {len(missing)} eligible "
            "instruments have no metadata in the live exchangeInfo snapshot"
        )
    if missing and report_path.is_file():
        derived, taken = _terms_from_universe_report(report_path, needed=set(missing))
        terms = list(terms) + derived
        archive_derived["sha256"] = _sha256_file(report_path)
        archive_derived["instruments"] = taken
    else:
        # nothing needed the report (every kept instrument is in the live snapshot): not consulted
        archive_derived["sha256"] = None
        archive_derived["instruments"] = []
    completed = {row.instrument_id for row in terms}
    return list(terms), MappingProxyType(
        {
            "snapshot": {"tier": "current_exchange_info", "terms": len(sourced)},
            "archive_derived": archive_derived,
            "unsourced": sorted(needed - completed),
        }
    )


def _spot_instrument_id(symbol: str) -> str:
    """The spot leg's instrument id ([G p.16]; the fixture/pb3 convention ``..._SPOT``)."""
    return f"binance_spot:{symbol}_SPOT"


def _refuse_unsourced_arms(terms: Sequence[InstrumentTerms], spot_tape: set[str]) -> None:
    """Refuse when a [G p.16] carry arm the perpetual universe declares has no sourced spot leg.

    The run's denominators always name the carry; an arm that cannot be built is a loud refusal
    naming the missing source, never a silent three-baseline packet.
    """
    perp_ids = {row.instrument_id for row in terms if not row.is_spot}
    symbols = {row.instrument_id: row.symbol for row in terms if not row.is_spot}
    for perp_id in CARRY_ARMS:
        if perp_id not in perp_ids:
            continue
        symbol = symbols[perp_id]
        spot_terms = [
            row
            for row in terms
            if row.is_spot and daily_module.spot_leg_matches(symbol, row.instrument_id)
        ]
        problems: list[str] = []
        if not spot_terms:
            problems.append(
                f"no spot instrument terms for {symbol} (pass --spot-exchange-info with the "
                "venue's spot exchangeInfo snapshot)"
            )
        if _spot_instrument_id(symbol) not in spot_tape:
            problems.append(f"no spot_klines archive entries for {symbol} in the klines manifest")
        if problems:
            raise InputError(
                f"the carry arm {perp_id} cannot be built: " + "; ".join(problems) + ". The "
                "[G p.16] carry baseline is never silently omitted and its spot metadata is never "
                "invented."
            )


def _filter_value(row: Mapping[str, Any], family: str, key: str) -> Fraction:
    for item in row.get("filters", []):
        if isinstance(item, Mapping) and item.get("filterType") == family and key in item:
            return Fraction(str(item[key]))
    raise InputError(f"{row.get('symbol')}: no {family}.{key} in the exchangeInfo row")


def _min_notional(row: Mapping[str, Any]) -> Fraction:
    for family, key in (("MIN_NOTIONAL", "notional"), ("NOTIONAL", "minNotional")):
        for item in row.get("filters", []):
            if isinstance(item, Mapping) and item.get("filterType") == family and key in item:
                return Fraction(str(item[key]))
    raise InputError(f"{row.get('symbol')}: no minimum-notional filter in the exchangeInfo row")


def _write_detail(run: FixtureRun, detail_dir: Path | str) -> tuple[str, int]:
    """Write the gitignored per-day **per-instrument** detail rows (deterministic gzip).

    One row per baseline, day and instrument, carrying that instrument's signed contribution and its
    signed target/exposure on the baseline's denominator (the aggregate report keeps only the
    summaries, [G p.32]'s storage discipline: high-resolution detail lives in the gitignored zone).
    Returns the file's SHA-256 and its row count for the printed header.
    """
    directory = Path(detail_dir)
    directory.mkdir(parents=True, exist_ok=True)
    rows = 0
    path = directory / "baselines_detail.jsonl.gz"
    with (
        path.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as handle,
    ):
        for name, source in sorted(run.report.sources.items()):
            for record in source.days:
                contributions = source.contributions.get(record, {})
                exposures = source.signed_exposure.get(record, {})
                instruments = sorted(set(contributions) | set(exposures))
                if not instruments:
                    instruments = [""]
                for instrument_id in instruments:
                    value = contributions.get(instrument_id)
                    exposure = exposures.get(instrument_id)
                    line = json.dumps(
                        {
                            "baseline": name,
                            "day": record.isoformat(),
                            "instrument_id": instrument_id,
                            # the full-span detail carries compounded-equity terms with hundreds of
                            # thousands of digits: the exact text under the established limit, the
                            # documented digest above it (the class-7 rule), never ``str`` on a
                            # huge ``Fraction``
                            "contribution": None if value is None else exact_text(value),
                            "signed_exposure": None if exposure is None else exact_text(exposure),
                            "eligible_count": source.eligible_counts.get(record),
                        },
                        sort_keys=True,
                        ensure_ascii=False,
                    )
                    handle.write((line + "\n").encode("utf-8"))
                    rows += 1
    return hashlib.sha256(path.read_bytes()).hexdigest(), rows


def _write_provenance(records: Sequence[MarkProvenanceRecord], path: Path | str) -> tuple[str, int]:
    """Write the class-12 mark-provenance **sidecar** (deterministic gzip, gitignored).

    One row per record that carries a non-default held-position mark (an incomplete day's own last
    close, a venue no-trade day's held prior mark, a termination's last observed close), in the
    report's baseline order and the records' own order. No frozen artifact gains a key: the audit
    trail lives beside them, so the pinned report bytes never move. Returns the file's SHA-256 and
    its row count for the printed header.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = 0
    with (
        target.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as handle,
    ):
        for record in records:
            line = json.dumps(dict(record.as_mapping()), sort_keys=True, ensure_ascii=False)
            handle.write((line + "\n").encode("utf-8"))
            rows += 1
    return hashlib.sha256(target.read_bytes()).hexdigest(), rows


def _utc_now_text() -> str:
    """The run's own clock, in the fixture's quoted-instant convention ([G p.16] freeze field)."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _served_days(
    inputs: BaselineInputs, days: Sequence[date]
) -> tuple[tuple[date, ...], tuple[date, ...], tuple[date, ...]]:
    """Split the log's decision days into (served, excluded leading, excluded trailing).

    Class-11 decision: the effective decision span ends at the last day whose full cycle is
    **archive-provable** - the day has archived klines rows, so the signal window's closes and the
    next-hour PD20 fill both exist. The trailing day(s) past the archive's last served day are
    excluded (their whole day is an acquisition hole, class-9(a): never valued) and recorded in
    the header; the same rule applies at the start, should a log ever begin before the archive
    does. The first/last days are read from the loaded bars themselves, so the boundary is stated
    in terms of exactly what a run can use (never a manifest date read second-hand).
    """
    first_bar: date | None = None
    last_bar: date | None = None
    for bars in inputs.daily_bars.values():
        if not bars:
            continue
        if first_bar is None or bars[0].day_utc < first_bar:
            first_bar = bars[0].day_utc
        if last_bar is None or bars[-1].day_utc > last_bar:
            last_bar = bars[-1].day_utc
    if first_bar is None or last_bar is None:
        raise InputError("the loaded archive carries no daily bar at all: no decision is provable")
    served = tuple(day for day in days if first_bar <= day <= last_bar)
    leading = tuple(day for day in days if day < first_bar)
    trailing = tuple(day for day in days if day > last_bar)
    return served, leading, trailing


def _load_extra_eligibility(path: Path | str | None) -> Mapping[date, Sequence[str]] | None:
    """Load the declared extra eligible sets (the benchmark's comparison instants, R-1)."""
    if path is None:
        return None
    document = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, Mapping):
        raise InputError(f"{path}: the document must be a mapping of day -> ids")
    out: dict[date, Sequence[str]] = {}
    for key, value in document.items():
        if not isinstance(value, list):
            raise InputError(f"{path}: {key} must map to a list of instrument ids")
        out[date.fromisoformat(str(key))] = tuple(str(item) for item in value)
    return MappingProxyType(out)


def main(argv: Sequence[str] | None = None) -> int:
    """``make crypto-baselines``: the baselines, the benchmark and the report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument("--fixture", default=None, help="'pb5' replays the pb5 fixture world")
    parser.add_argument("--fixture-dir", type=Path, default=DEFAULT_PB5_FIXTURE_DIR)
    parser.add_argument(
        "--universe-file",
        type=Path,
        default=None,
        help=(
            "the universe file: on the real path, the COMMITTED PB2 universe report whose "
            "published rows supply an eligible-but-delisted instrument's execution terms when the "
            "live exchangeInfo lacks the symbol (D110's two-tier model; default "
            f"{DEFAULT_UNIVERSE_REPORT} when present); on the fixture path, the extra-eligibility "
            "map (the existing meaning)"
        ),
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--detail-dir", type=Path, default=DEFAULT_DETAIL_DIR)
    parser.add_argument(
        "--publish-provenance",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "write the mark-provenance sidecar beside the report (real runs: on by default; a "
            "--fixture run never writes it, so no frozen artifact gains a byte)"
        ),
    )
    parser.add_argument(
        "--provenance-out",
        type=Path,
        default=DEFAULT_PROVENANCE_OUT,
        help="the sidecar's path (gitignored: the audit trail never enters a frozen artifact)",
    )
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--freeze-out", type=Path, default=DEFAULT_FREEZE_OUT)
    parser.add_argument("--membership-log", type=Path, default=DEFAULT_MEMBERSHIP_LOG)
    parser.add_argument("--klines-manifest", type=Path, default=None)
    parser.add_argument("--funding-manifest", type=Path, default=None)
    parser.add_argument("--mark-manifest", type=Path, default=None)
    parser.add_argument("--exchange-info", type=Path, default=None)
    parser.add_argument(
        "--spot-klines-manifest",
        type=Path,
        default=None,
        help=(
            "the PB1 spot feed manifest (``.../pb1/spot/archive_manifest.json``): the PB1 "
            "acquisition writes one manifest per feed directory, so the carry legs' spot tape "
            "arrives in its own file; a klines manifest that carries spot_klines entries works too"
        ),
    )
    parser.add_argument(
        "--spot-exchange-info",
        type=Path,
        default=None,
        help=(
            "the venue's SPOT exchangeInfo snapshot: the carry legs' spot lot step and minimum "
            "notional ([G p.13]; the UM snapshot carries no spot rows and these venue numbers are "
            "never invented)"
        ),
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help=(
            "the fork pool for the independent books in the real path (trend, xsmom, benchmark, "
            f"carry): 1 = the serial path, up to {MAX_WORKERS}; the archive is loaded once and "
            "shared copy-on-write, never rebuilt"
        ),
    )
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw/binance-um"))
    args = parser.parse_args(argv)
    # D129's production radicals keep the algebra closed in exact rationals, so a real report
    # publishes fractions whose terms run past CPython's 4300-digit integer->str guard (that guard
    # protects against untrusted input; these values are computed, never parsed). The bound is
    # raised for the run - never a published value rounded, that is a controller reading - and
    # restored afterwards, so an in-process caller (the tests) sees no interpreter-wide leak.
    previous_int_str_limit = (
        sys.get_int_max_str_digits() if hasattr(sys, "get_int_max_str_digits") else None
    )
    if previous_int_str_limit is not None and previous_int_str_limit < 200_000:
        sys.set_int_max_str_digits(200_000)
    try:
        return _main(args)
    finally:
        if previous_int_str_limit is not None:
            sys.set_int_max_str_digits(previous_int_str_limit)


def _main(args: argparse.Namespace) -> int:
    """The run itself (``main`` parses, bounds and restores the int->str guard around this)."""
    if not 1 <= args.workers <= MAX_WORKERS:
        raise SystemExit(f"--workers must lie in 1..{MAX_WORKERS}, got {args.workers}")

    if args.fixture == "pb5":
        run = run_pb5_fixture(
            args.fixture_dir,
            spec_path=args.spec,
            extra_eligibility=_load_extra_eligibility(args.universe_file),
        )
    elif args.fixture is None:
        spec = load_frozen_crypto_spec(args.spec)
        # funding and marks are not optional: without the funding manifest the report would show
        # ZERO funding on every day ([G p.16]'s funding is a realized cash flow), and the D98
        # settlement marks are read from the mark manifest - a partial archive is refused
        missing = [
            name
            for name, value in (
                ("--klines-manifest", args.klines_manifest),
                ("--exchange-info", args.exchange_info),
                ("--funding-manifest", args.funding_manifest),
                ("--mark-manifest", args.mark_manifest),
            )
            if value is None
        ]
        if missing:
            raise SystemExit(
                f"the real-data run needs {', '.join(missing)}; the PB5 report is never produced "
                "from a partial archive (missing funding would be reported as a silent zero)"
            )
        load_started = time.monotonic()
        real = load_real_inputs(
            spec=spec,
            spec_path=args.spec,
            membership_log=args.membership_log,
            klines_manifest=args.klines_manifest,
            funding_manifest=args.funding_manifest,
            mark_manifest=args.mark_manifest,
            exchange_info=args.exchange_info,
            raw_root=args.raw_root,
            spot_exchange_info=args.spot_exchange_info,
            universe_report=args.universe_file,
            spot_klines_manifest=args.spot_klines_manifest,
        )
        data_snapshots: dict[str, Any] = {
            # which source supplied each metadata tier (D110: the live snapshot, or the committed
            # PB2 universe report's own published row for a delisted symbol, with its sha256)
            "terms_tiers": dict(real.terms_sources),
            # the streaming loader's own bound: the row counts it materialised (a regression to a
            # materialising reader shows up here and in the peak-memory test's guard)
            "loaded": {
                "daily_bars": real.daily_bars_loaded,
                "hourly_fill_bars": real.hourly_fill_bars_loaded,
                "mark_bars": real.mark_bars_loaded,
                "funding_rows": real.funding_rows_loaded,
            },
            "klines_manifest": dict(_manifest_identity(args.klines_manifest)),
            "funding_manifest": (
                dict(_manifest_identity(args.funding_manifest))
                if args.funding_manifest is not None
                else None
            ),
            "mark_manifest": (
                dict(_manifest_identity(args.mark_manifest))
                if args.mark_manifest is not None
                else None
            ),
            "membership_log": dict(_membership_log_identity(args.membership_log)),
            "exchange_info": dict(_exchange_info_identity(args.exchange_info)),
            "spot_exchange_info": (
                dict(_exchange_info_identity(args.spot_exchange_info))
                if args.spot_exchange_info is not None
                else None
            ),
            "spot_klines_manifest": (
                dict(_manifest_identity(args.spot_klines_manifest))
                if args.spot_klines_manifest is not None
                else None
            ),
        }
        load_seconds = time.monotonic() - load_started
        # class-11 decision: the effective span is the last decision day whose full cycle (the
        # signal window and the next-hour fill) is archive-provable; a trailing day the archive
        # cannot serve is EXCLUDED and the boundary recorded in the header, never valued (its whole
        # day is an acquisition hole). The warm-up start already covers a leading deficit.
        log_days = sorted(real.inputs.eligibility)
        served, excluded_leading, excluded_trailing = _served_days(real.inputs, log_days)
        span_note: Mapping[str, Any] | None = None
        inputs = real.inputs
        if excluded_leading or excluded_trailing:
            kept = set(served)
            inputs = dataclasses.replace(
                real.inputs,
                eligibility=MappingProxyType(
                    {day: ids for day, ids in real.inputs.eligibility.items() if day in kept}
                ),
            )
            span_note = MappingProxyType(
                {
                    "first_served_decision_day": min(served).isoformat(),
                    "last_served_decision_day": max(served).isoformat(),
                    "excluded_leading_days": [day.isoformat() for day in excluded_leading],
                    "excluded_trailing_days": [day.isoformat() for day in excluded_trailing],
                    "reason": (
                        "the klines archive serves full decision cycles (the signal window and "
                        "the next-hour PD20 fill) only from "
                        f"{min(served).isoformat()} through {max(served).isoformat()}; the "
                        "excluded day(s) lie outside that served span and are never valued "
                        "(class-11 decision, [G p.14]: missing is never a zero)"
                    ),
                }
            )
            sys.stderr.write(
                "decision span: "
                f"{min(served).isoformat()}..{max(served).isoformat()} "
                f"(excluded leading={[day.isoformat() for day in excluded_leading]}, "
                f"trailing={[day.isoformat() for day in excluded_trailing]})\n"
            )
        books_started = time.monotonic()
        run = _run_daily(
            inputs,
            spec,
            args.spec,
            participation_medians=real.participation_medians,
            data_snapshots=data_snapshots,
            workers=args.workers,
            span_note=span_note,
        )
        sys.stderr.write(
            f"load={load_seconds:.1f}s books+report={time.monotonic() - books_started:.1f}s "
            f"workers={args.workers}\n"
        )
    else:
        raise SystemExit(f"unknown fixture {args.fixture!r}; expected 'pb5'")

    json_hash, md_hash = write_report(run.report, args.out_dir)
    detail_hash, detail_rows = _write_detail(run, args.detail_dir)
    provenance_hash: str | None = None
    provenance_rows = 0
    if args.publish_provenance and args.fixture is None:
        # class-12 decision: the audit trail is a SIDECAR (gitignored) so that no frozen artifact
        # gains a key; a fixture run never writes it (the fixture's bytes are law)
        provenance_hash, provenance_rows = _write_provenance(
            run.mark_provenance, args.provenance_out
        )
    sys.stdout.write(
        f"baselines={len(run.report.sources)} days="
        f"{max(len(source.days) for source in run.report.sources.values())}\n"
        f"baselines.json sha256={json_hash}\nbaselines.md sha256={md_hash}\n"
        f"detail rows={detail_rows} sha256={detail_hash}\n"
        f"report digest={run.digest}\n"
        + (
            f"mark provenance rows={provenance_rows} sha256={provenance_hash}\n"
            if provenance_hash is not None
            else ""
        )
    )
    frozen_at = _utc_now_text()
    try:
        # the real --freeze run must pin a committed source; every run publishes the source digest
        manifest = print_freeze(
            run,
            args.spec,
            frozen_at_utc=frozen_at,
            data_snapshots=run.data_snapshots,
            allow_dirty=not args.freeze,
        )
    except RunnerError as error:
        raise SystemExit(str(error)) from error
    if args.freeze:
        args.freeze_out.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(_jsonable(dict(manifest)), sort_keys=True, indent=2)
        args.freeze_out.write_text(payload + "\n", encoding="utf-8")
        sys.stdout.write(f"wrote {args.freeze_out}\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
