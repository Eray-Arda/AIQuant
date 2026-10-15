"""The D148 declared venue baseline: the FROZEN PB5 benchmark artefact, read and aligned.

Design: ``specs/p2_design.md`` section 5.2. Authority: **D148** (the controller's ratification of
C6-R8, binding on Phase 1), ``specs/c6_design.md`` C6-R8, PD33 ([G p.23]'s "prespecified baseline")
and the C0b-18/C0b-7 reader conventions (``aiquant.search.merne``).

C6-R8 asked for exactly this and D148 ratified it: **the real Phase-1 campaigns take the FROZEN
benchmark artefact** — the PB5-frozen ``venue_benchmark`` series of ``reports/pb5/baselines.json``,
whose canonical module pin and code commit live in ``reports/pb5/baseline_freeze.json`` — **as the
declared baseline input, never a re-derivation**. This module is the P2-side half of that wiring:

* :func:`read_frozen_benchmark` verifies the artefact's identity (a ``pb5_crypto_baselines`` report,
  a freeze manifest that asserts ``frozen_before_search`` and pins a full code commit, the report's
  commit equal to the freeze's, and the ``venue_benchmark`` pin naming its module) and then reads
  the published series with the project's own item-shape reader (``merne._exact_series``: a plain
  exact string or the encoded ``{fraction | fraction_sha256(+fraction_chars), decimal,
  decimal_is_exact}`` mapping, per-item precision recorded, no item ever skipped);
* :func:`benchmark_alignment` reports, day by day, which of the campaign's decision days
  the artefact carries and which it does not — a fact, never a silent trim;
* :func:`declared_venue_baseline` builds the ``baseline.DeclaredBaseline`` the runner's
  ``baseline.venue_series`` interface consumes, and **refuses** with the named delta when the
  artefact does not cover the campaign's grid.

Two deltas are real and are reported, not papered over (``specs/p2_design.md`` section 13 E-P2-3):

1. **The frozen artefact's own grid.** Its series carries 2,375 items whose verified
   calendar runs 2020-04-01 … 2026-10-01, while the other three baselines carry 2,376
   (2020-03-31 …); the venue benchmark's first day has no item because its
   construction holds the eligible set from the *previous* decision. Inside the locked
   discovery region the artefact therefore covers
   2020-04-01 … 2023-12-31 (1,370 days) against the campaign's 1,371 decision days — the first
   decision day (2020-03-31) carries no frozen value.
2. **The runner's interface.** ``aiquant.campaigns.runner.run_campaign`` calls
   ``baseline.venue_series(world, decisions=..., return_days=...)`` with
   ``declared=None``: it has no parameter for a declared baseline, so a real campaign
   cannot pass this artefact yet. The P2
   campaign entry refuses rather than silently re-deriving the in-world series (``P2Refusal.
   RUNNER_DECLARED_BASELINE_UNSUPPORTED``), and the two unblocking options are in the design doc.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Final

from aiquant.campaigns.baseline import DeclaredBaseline
from aiquant.phase1.site import P2Error, P2Refusal
from aiquant.search.merne import (
    MerneError,
    Pb5Freeze,
    Pb5Report,
    SeriesPrecision,
    read_freeze,
    read_report,
)

__all__ = [
    "BENCHMARK_SERIES",
    "VENUE_BENCHMARK_MODULE",
    "VENUE_BENCHMARK_NAME",
    "BenchmarkAlignment",
    "FrozenBenchmark",
    "alignment_of",
    "declared_venue_baseline",
    "read_frozen_benchmark",
]

#: The baseline's name in the frozen report's ``baselines`` mapping.
VENUE_BENCHMARK_NAME: Final = "venue_benchmark"
#: The series the declared baseline is read from (C6-R8: "no cost").
BENCHMARK_SERIES: Final = "no_cost_daily_net_returns"
#: The module the freeze manifest must pin for this baseline (its ``module_expected``).
VENUE_BENCHMARK_MODULE: Final = "src/aiquant/crypto/baselines/venue_benchmark.py"


@dataclass(frozen=True, slots=True)
class FrozenBenchmark:
    """The frozen venue benchmark series with its identity and its per-item precision.

    ``returns`` is the published no-cost daily series (the D148 input); ``net_returns``
    is the report's net arm, carried so the reading can assert the artefact's own
    identity (``daily_net_account_returns == no_cost_daily_net_returns`` for the venue
    benchmark, which has no fees, no funding and no impact by construction — if
    that ever changed, the reader refuses rather than choosing an arm).

    ``days`` is the artefact's verified per-day calendar (the ``eligible_count`` keys,
    C0b-7), one entry per published item: the series is defined against it and
    never against an assumed grid.
    """

    path: str
    sha256: str
    freeze_path: str
    freeze_sha256: str
    code_commit: str
    days: tuple[date, ...]
    returns: tuple[Fraction, ...]
    net_returns: tuple[Fraction, ...]
    precision: SeriesPrecision
    calendar_source: str

    @property
    def first_day(self) -> date:
        """The artefact's first published day."""
        return self.days[0]

    @property
    def last_day(self) -> date:
        """The artefact's last published day."""
        return self.days[-1]

    def source_label(self) -> str:
        """The declared-baseline label: the artefact, its digests and the D148 ruling."""
        return (
            f"{self.path} baselines.{VENUE_BENCHMARK_NAME}.{BENCHMARK_SERIES} "
            f"(report sha256 {self.sha256}, freeze {self.freeze_path} "
            f"sha256 {self.freeze_sha256}, code_commit {self.code_commit}; "
            "D148/C6-R8: the frozen artefact, never a re-derivation)"
        )


@dataclass(frozen=True, slots=True)
class BenchmarkAlignment:
    """Which of a campaign's decision days the frozen artefact carries, and which it does not.

    ``extra`` is information, not a defect: the artefact spans the whole PB5 sample (through
    2026-10-01), so it always publishes days a discovery-region campaign does not use.
    """

    covered: tuple[str, ...]
    missing: tuple[str, ...]
    extra: tuple[str, ...]

    @property
    def fully_covered(self) -> bool:
        """Whether **every** decision day carries a frozen value (extra days are the norm)."""
        return not self.missing

    def index_of(self, day_iso: str) -> int:
        """The artefact's item index of one covered day (its own calendar's order).

        Raises:
            KeyError: the day is not covered (the caller checks :attr:`fully_covered` first).
        """
        return self.covered.index(day_iso)

    def as_mapping(self) -> Mapping[str, object]:
        """The alignment as the mapping a record or the CLI publishes."""
        return {
            "covered_days": len(self.covered),
            "missing_days": len(self.missing),
            "missing_first": list(self.missing[:5]),
            "extra_published_days": len(self.extra),
            "fully_covered": self.fully_covered,
        }


def read_frozen_benchmark(*, report_path: Path, freeze_path: Path) -> FrozenBenchmark:
    """Read and verify the frozen venue benchmark series (the D148 input).

    Raises:
        P2Error: ``BENCHMARK_UNREADABLE`` (the report or the freeze manifest is missing, not the
            writer's shape, or carries an unsupported item shape — the MERNE reader's own typed
            refusal, wrapped), ``BENCHMARK_IDENTITY_MISMATCH`` (the report's code commit disagrees
            with the freeze's, the freeze does not pin the venue benchmark's module, or the
            artefact's own net and no-cost arms disagree), or ``BENCHMARK_SERIES_MISSING``.
    """
    from aiquant.search.merne import _calendar_from_eligible_count, _exact_series

    try:
        report: Pb5Report = read_report(report_path)
        freeze: Pb5Freeze = read_freeze(freeze_path)
    except MerneError as exc:
        raise P2Error(P2Refusal.BENCHMARK_UNREADABLE, str(exc)) from None
    baselines = report.document.get("baselines")
    record = baselines.get(VENUE_BENCHMARK_NAME) if isinstance(baselines, Mapping) else None
    if not isinstance(record, Mapping):
        raise P2Error(
            P2Refusal.BENCHMARK_SERIES_MISSING,
            f"{report_path}: the report carries no {VENUE_BENCHMARK_NAME!r} baseline; the [G p.23] "
            "prespecified baseline is the frozen venue benchmark (D148/C6-R8)",
        )
    try:
        returns, precision = _exact_series(record.get(BENCHMARK_SERIES), series=BENCHMARK_SERIES)
        net, _net_precision = _exact_series(
            record.get("daily_net_account_returns"), series="daily_net_account_returns"
        )
    except MerneError as exc:
        raise P2Error(P2Refusal.BENCHMARK_UNREADABLE, str(exc)) from None
    counts = record.get("eligible_count")
    days = (
        _calendar_from_eligible_count(counts, len(returns)) if isinstance(counts, Mapping) else None
    )
    if days is None:
        raise P2Error(
            P2Refusal.BENCHMARK_UNREADABLE,
            f"{report_path}: the {VENUE_BENCHMARK_NAME} series carries {len(returns)} items and no "
            "verifiable per-day calendar (the eligible_count keys are the report's own day index, "
            "C0b-7); the baseline is never aligned against an assumed grid",
        )
    report_commit = str(report.document.get("header", {}).get("code_commit", ""))
    freeze_commit = str(freeze.document.get("code_commit", ""))
    pin = freeze.document.get("baselines")
    pin_row = pin.get(VENUE_BENCHMARK_NAME) if isinstance(pin, Mapping) else None
    if report_commit != freeze_commit:
        raise P2Error(
            P2Refusal.BENCHMARK_IDENTITY_MISMATCH,
            f"{report_path}: the report's code_commit {report_commit!r} is not the freeze's "
            f"{freeze_commit!r}; a report and a freeze from different code are not one artefact",
        )
    if (
        not isinstance(pin_row, Mapping)
        or str(pin_row.get("module")) != VENUE_BENCHMARK_MODULE
        or (str(pin_row.get("module_expected")) != VENUE_BENCHMARK_MODULE)
    ):
        raise P2Error(
            P2Refusal.BENCHMARK_IDENTITY_MISMATCH,
            f"{freeze_path}: the freeze does not pin {VENUE_BENCHMARK_NAME} to "
            f"{VENUE_BENCHMARK_MODULE} (got {pin_row!r}); D138's acceptance names the frozen "
            "baseline module",
        )
    if net != returns:
        raise P2Error(
            P2Refusal.BENCHMARK_IDENTITY_MISMATCH,
            f"{report_path}: the venue benchmark's net and no-cost arms differ; the D148 input is "
            "the no-cost series (C6-R8: 'no cost'), and a divergence means the artefact's own "
            "construction changed",
        )
    return FrozenBenchmark(
        path=report.path,
        sha256=report.sha256,
        freeze_path=freeze.path,
        freeze_sha256=freeze.sha256,
        code_commit=freeze_commit,
        days=days,
        returns=returns,
        net_returns=net,
        precision=precision,
        calendar_source="eligible_count keys, verified against the series length (C0b-7)",
    )


def alignment_of(
    benchmark: FrozenBenchmark, *, decisions: Sequence[str], window: tuple[str, str] | None = None
) -> BenchmarkAlignment:
    """The alignment of a decision grid (or a declared window) against the artefact.

    Args:
        benchmark: the verified series.
        decisions: the campaign's decision days (``YYYY-MM-DD``), sorted; an empty sequence means
            "the declared window only".
        window: an optional declared ``(first, last)`` window to compare instead of the grid (the
            locked region, for the CLI's plan).
    Raises:
        P2Error: ``BENCHMARK_GRID_MISMATCH`` when a declared day is not a quoted ``YYYY-MM-DD``
            date (the alignment compares dates, never loose strings).
    """
    try:
        wanted = (
            {date.fromisoformat(day) for day in _days_between(window[0], window[1])}
            if window is not None
            else {date.fromisoformat(day) for day in decisions}
        )
    except ValueError as exc:
        raise P2Error(
            P2Refusal.BENCHMARK_GRID_MISMATCH,
            f"the decision grid carries a day that is not a quoted YYYY-MM-DD date ({exc!r})",
        ) from None
    published = set(benchmark.days)
    return BenchmarkAlignment(
        covered=tuple(day.isoformat() for day in sorted(wanted & published)),
        missing=tuple(day.isoformat() for day in sorted(wanted - published)),
        extra=tuple(day.isoformat() for day in sorted(published - wanted)),
    )


def _days_between(first_iso: str, last_iso: str) -> tuple[str, ...]:
    """Every calendar day of a declared window, as ISO texts."""
    from datetime import timedelta

    first, last = date.fromisoformat(first_iso), date.fromisoformat(last_iso)
    return tuple(
        (first + timedelta(days=offset)).isoformat() for offset in range((last - first).days + 1)
    )


def declared_venue_baseline(
    benchmark: FrozenBenchmark, *, decisions: Sequence[str]
) -> DeclaredBaseline:
    """The D148 declared baseline for one campaign's decision grid (aligned, or a typed refusal).

    The returned series is the artefact's own items for **the grid's days, in the grid's order** (a
    declared baseline is aligned one-for-one with the campaign's return days, so the whole published
    series — which spans past the region — is never handed on by accident).

    Raises:
        P2Error: ``BENCHMARK_GRID_MISMATCH`` when a decision day carries no frozen value — the
            message names the delta and the two unblocking options (the runner's declared-baseline
            parameter; the controller's ruling on the uncovered day). Nothing is trimmed and
            nothing is re-derived (D148).
    """
    alignment = alignment_of(benchmark, decisions=decisions)
    if not alignment.fully_covered:
        raise P2Error(
            P2Refusal.BENCHMARK_GRID_MISMATCH,
            f"the frozen venue benchmark does not cover this campaign's grid: "
            f"{len(alignment.missing)} decision day(s) carry no frozen value "
            f"(first: {alignment.missing[:3]}, artefact grid {benchmark.first_day}.."
            f"{benchmark.last_day} with {len(benchmark.days)} items); unblocking options: (1) the "
            "campaign's grid is declared as the artefact's own covered days, or (2) the frozen "
            "runner gains a declared-baseline parameter whose rule for an uncovered day is "
            "ruled by the controller (specs/p2_design.md section 13 E-P2-3); a re-derivation is "
            "forbidden (D148)",
        )
    index = {day.isoformat(): position for position, day in enumerate(benchmark.days)}
    return DeclaredBaseline(
        returns=tuple(benchmark.returns[index[day]] for day in decisions),
        source=benchmark.source_label(),
    )
