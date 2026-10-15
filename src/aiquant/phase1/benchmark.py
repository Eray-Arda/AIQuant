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
  ``baseline.venue_series`` interface consumes **on the covered intersection of the grid and the
  artefact's own calendar** (the ruling of §13.3), returning the series, the covered grid and the
  days the ruling drops.

Two deltas are real and are reported, not papered over (``specs/p2_design.md`` §12 E-P2-3), and
both were ruled on (§13.2-§13.3):

1. **The frozen artefact's own grid.** Its series carries 2,375 items whose verified
   calendar runs 2020-04-01 … 2026-10-01, while the other three baselines carry 2,376
   (2020-03-31 …); the venue benchmark's first day has no item because its
   construction holds the eligible set from the *previous* decision. Inside the locked
   discovery region the artefact therefore covers
   2020-04-01 … 2023-12-31 (1,370 days) against the campaign's 1,371 decision days. **Ruled:**
   the campaign's return/baseline grid is that covered intersection — the uncovered day is dropped
   and recorded, the decision grid is kept as-is — so :func:`declared_venue_baseline` returns a
   :class:`DeclaredVenueBaseline` (the series **and** its grid).
2. **The runner's interface.** ``aiquant.campaigns.runner.run_campaign`` calls
   ``baseline.venue_series(world, decisions=…, return_days=…)`` and now forwards its own
   ``declared_baseline`` parameter, so the frozen artefact reaches the runner and takes precedence
   over the in-world construction (the P2 entry no longer refuses with
   ``RUNNER_DECLARED_BASELINE_UNSUPPORTED``: the gap that code named is closed).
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
    "DeclaredVenueBaseline",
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

    def identity(self) -> tuple[tuple[str, str], ...]:
        """The artefact's identity as the record's ``key=value`` pairs (path + digest + commit).

        This is what ``baseline.DeclaredBaseline.identity`` carries (and the campaign record writes
        into ``baseline.declared.identity``): a reader of the record can re-read the exact bytes the
        series was taken from, and the code commit that produced them, without trusting a label.
        """
        return (
            ("path", self.path),
            ("sha256", self.sha256),
            ("freeze_path", self.freeze_path),
            ("freeze_sha256", self.freeze_sha256),
            ("code_commit", self.code_commit),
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


@dataclass(frozen=True, slots=True)
class DeclaredVenueBaseline:
    """The D148 declared baseline **and the grid it covers** (the E-P2-3(2) ruling's carrier).

    The series and its grid travel together, so the two can never drift: ``baseline.returns`` holds
    one value per covered day, ``decisions`` is the campaign's covered grid (which the P2 entry
    hands to the runner as its decision and return days) and ``dropped`` names the decision days the
    frozen artefact does not cover — the deviation the campaign record publishes. Nothing is
    trimmed, filled or re-derived: the drop is the controller's ruling on the artefact's own
    calendar, recorded as a fact of the run.
    """

    baseline: DeclaredBaseline
    decisions: tuple[str, ...]
    dropped: tuple[str, ...]
    alignment: BenchmarkAlignment

    def grid_mapping(self, *, decision_grid_days: int) -> Mapping[str, object]:
        """The record's ``baseline.grid`` block for one campaign's own decision-grid size.

        Args:
            decision_grid_days: how many decision days the site's grid carries (the dropped days are
                counted against it, so the block shows the whole deviation).
        """
        published = sorted({*self.alignment.covered, *self.alignment.extra})
        return {
            "rule": (
                "the covered intersection of the campaign's decision grid and the frozen "
                "artefact's own calendar (specs/p2_design.md section 13.3)"
            ),
            "decision_grid_days": decision_grid_days,
            "campaign_return_days": len(self.decisions),
            "covered_first": self.decisions[0] if self.decisions else None,
            "covered_last": self.decisions[-1] if self.decisions else None,
            "dropped_days": list(self.dropped),
            "dropped_reason": (
                None
                if not self.dropped
                else "the frozen artefact publishes no item for the day(s): the venue benchmark's "
                "construction holds the eligible set from the previous decision (C6-R8/D148)"
            ),
            "artefact_grid": [published[0], published[-1]] if published else None,
            "artefact_items": len(published),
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


def declared_venue_baseline(
    benchmark: FrozenBenchmark, *, decisions: Sequence[str]
) -> DeclaredVenueBaseline:
    """The D148 declared baseline for a campaign's decision grid, over the **covered intersection**.

    The controller's ruling (``specs/p2_design.md`` §13.3): the campaign's return/baseline grid is
    the intersection of the campaign's decision grid and the artefact's own published calendar; a
    decision day the artefact does not cover is **dropped** — never trimmed inside the runner, never
    filled — and the drop travels with the series so the campaign record carries it. The returned
    series is the artefact's own items for the covered days, in the grid's order, with the
    artefact's identity (path, digest, code commit) attached, so the record names the bytes the
    baseline was taken against.

    Raises:
        P2Error: ``BENCHMARK_GRID_MISMATCH`` when the artefact covers **no** day of the grid (an
            empty grid is not a campaign) or a declared day is not a quoted ``YYYY-MM-DD`` date.
            Nothing of the artefact is mutated or re-derived.
    """
    alignment = alignment_of(benchmark, decisions=decisions)
    if not alignment.covered:
        raise P2Error(
            P2Refusal.BENCHMARK_GRID_MISMATCH,
            f"the frozen venue benchmark covers none of this campaign's {len(decisions)} decision "
            f"day(s) (artefact grid {benchmark.first_day}..{benchmark.last_day} with "
            f"{len(benchmark.days)} items): the covered intersection is empty, so there is no grid "
            "to run and nothing is invented (specs/p2_design.md section 13.3)",
        )
    index = {day.isoformat(): position for position, day in enumerate(benchmark.days)}
    covered = alignment.covered
    return DeclaredVenueBaseline(
        baseline=DeclaredBaseline(
            returns=tuple(benchmark.returns[index[day]] for day in covered),
            source=benchmark.source_label(),
            identity=benchmark.identity(),
        ),
        decisions=covered,
        dropped=alignment.missing,
        alignment=alignment,
    )


def _days_between(first_iso: str, last_iso: str) -> tuple[str, ...]:
    """Every calendar day of a declared window, as ISO texts."""
    from datetime import timedelta

    first, last = date.fromisoformat(first_iso), date.fromisoformat(last_iso)
    return tuple(
        (first + timedelta(days=offset)).isoformat() for offset in range((last - first).days + 1)
    )
