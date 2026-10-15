"""``make c5-fit``: the PD45 real fit — measured panel, fitted vector, the report and the flip.

Design: ``specs/c5_fit_design.md``. Phases, in the C0b CLI's shape:

* ``fit`` (default, read-only) — read the frozen releases, measure the nine PD45 moments on the
  locked discovery region, fit the declared construction's parameters, build the report in memory
  and print its summary; **nothing is written**;
* ``write`` — additionally write ``reports/gate_c/c5_fit/fit_report.json`` and ``.md`` (atomically,
  byte-identical on a re-run);
* ``freeze`` — write the artifacts and flip ``specs/search_spec.yaml`` to ``FROZEN_v4`` through the
  staged/validated/committed path (design §10), printing the before/after canonical hashes.

Exit codes: 0 = the phase completed; 2 = an input was missing or a boundary refused (the refusal
is printed, never a traceback). Every input path is a declared argument; the defaults are the
repository's own and the fit never writes under ``data/``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from aiquant.nulls.real_fit import (
    MIN_PAIR_OVERLAP_DAYS,
    FitError,
    FitRefusal,
    InstrumentBars,
    MembershipLedger,
    PanelMeasurement,
    _declared_shape,
    block_bootstrap_bands,
    construction_series,
    crisis_analysis,
    fit_grid,
    fit_targets,
    fit_vector,
    fitted_instrument_ids,
    fitted_measurement,
    measure_moments,
    measure_panel,
    normalized_scales,
    read_klines_manifest,
    read_membership_log,
    read_panel_bars,
    sha256_file,
    shape_statistics,
    zero_mean_residual,
)
from aiquant.nulls.real_fit_report import (
    ARTIFACT_DIR,
    apply_spec_flip,
    build_report,
    render_markdown,
    report_self_digest,
    write_artifacts,
)
from aiquant.search.spec import DEFAULT_SPEC_PATH, SearchSpec, load_search_spec

__all__ = ["ESCALATIONS", "EXIT_INPUT_MISSING", "EXIT_OK", "main"]

EXIT_OK: int = 0
EXIT_INPUT_MISSING: int = 2

_REPO = Path(__file__).resolve().parents[3]

#: The recorded escalations (design §15). Static data: the report carries them verbatim.
ESCALATIONS: tuple[dict[str, str], ...] = (
    {
        "id": "E1",
        "statement": (
            "the per-moment tolerance rule is a PROPOSED DEFAULT (frozen by the controller "
            "2026-10-11, user review pending): no [G] page names a tolerance; the design defines "
            "it as the estimator's standard error at the measured sample size, computed from the "
            "measured value (tolerance_bound_to_measured_value). The 0C home for a newly proposed "
            "default is specs/search_spec.yaml + docs/traceability.md; the equity "
            "specs/calibration_spec.yaml is an independent spec and is not written."
        ),
    },
    {
        "id": "E2",
        "statement": (
            f"min_pair_overlap_days = {MIN_PAIR_OVERLAP_DAYS} is a proposed default for the "
            "average_pairwise_correlation row (about one month of common eligible days; it removes "
            "degenerate two-point pairs). The contributing and dropped pair counts are published "
            "so the sensitivity is visible."
        ),
    },
    {
        "id": "E3",
        "statement": (
            "the liquidity_dispersion reading: the scored moment is the pooled sd across eligible "
            "instrument-days of the PB2 gate's lagged median quote volume; the fixture's own row "
            "shape (a per-decision vector) is published beside it (per instrument and per day) so "
            "either reading can be re-scored without a re-run."
        ),
    },
    {
        "id": "E4",
        "statement": (
            "cross_sectional_dispersion is the dispersion of per-instrument SCALES (the fixture's "
            "labelled alternative), not of per-instrument means: a generator with an enforced zero "
            "conditional mean has a mean dispersion of exactly 0, so the scale dispersion is the "
            "statistic a zero-edge generator can and must match. Both are published."
        ),
    },
    {
        "id": "E5",
        "statement": (
            "the declared W-ZE construction carried only the fixture's 8-day shape at v1/v2 (its "
            "achievable pooled kurtosis range was about [1.96, 4.46]), so the shape rows were "
            "published with their gaps and within=false while the shape work was open. The fitted "
            "volatility-scale process (v3, design §19) and the sign-mix (v4, design §21) landed "
            "the shape: every row is now inside its estimator band and E5 is closed by the "
            "mechanism, never by a bent tolerance. The achievable set's evidence stays published "
            "in diagnostics.fit_grid."
        ),
    },
    {
        "id": "E6",
        "statement": (
            "D141 is a controller ruling recorded outside this repository (docs/decision_log.md "
            "carries no D141 row); this landing implements ruling (1) — the header refresh — and "
            "reports that the decision row itself is the controller's to append."
        ),
    },
    {
        "id": "E8",
        "statement": (
            "the sign-mix is the LAST shape mechanism commissioned before Gate C (design §21.3): "
            "the fitted volatility-scale process gains scale_sign_mix, the share of its active "
            "days whose whole-row contribution is sign-flipped deterministically in day order "
            "(no randomness, no seed). It closed the skew row the v3 grid proved unreachable "
            "beside the kurtosis; its solve needed one recorded correction (the flips precede the "
            "per-row recentring, so the average-pairwise-correlation bisection re-solves per "
            "(member, mix) — design §21.5). The shape work stops here and the controller rules on "
            "acceptance before the certification proceeds."
        ),
    },
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="c5-fit", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--phase",
        choices=("fit", "write", "freeze"),
        default="fit",
        help="fit = measure and print (writes nothing); write = also write the artifacts; "
        "freeze = write the artifacts and flip the spec to FROZEN_v4",
    )
    # the spec default is the repository-relative path resolved from the working directory (the
    # ``make search-spec`` convention): the report then records ``specs/search_spec.yaml`` itself,
    # never a machine-specific absolute or worktree-relative path
    parser.add_argument("--spec", default=str(DEFAULT_SPEC_PATH))
    parser.add_argument(
        "--membership-log", default=str(_REPO / "data/reports/pb2/membership_log.jsonl.gz")
    )
    parser.add_argument(
        "--repo-root",
        default=str(_REPO),
        help=(
            "the repository of record the input paths are declared and recorded against: the "
            "artifact carries repo-relative paths (the C0b convention), never absolute ones, so "
            "the record does not depend on where a checkout lives"
        ),
    )
    parser.add_argument(
        "--klines-manifest", default=str(_REPO / "data/reports/pb5/inputs/klines_manifest.json")
    )
    parser.add_argument("--raw-root", default=str(_REPO / "data/raw"))
    parser.add_argument("--out-dir", default=str(_REPO / ARTIFACT_DIR))
    parser.add_argument(
        "--json", action="store_true", help="print the report as JSON (phase fit/write)"
    )
    parser.add_argument(
        "--max-symbols",
        type=int,
        default=None,
        help="read only this many panel symbols (a slice: the timing discipline of plan §3.4)",
    )
    return parser


def _iso_date(value: Any, path: str) -> date:
    if not isinstance(value, str):
        raise FitError(FitRefusal.SPEC_NOT_FROZEN_OR_LOCKED, f"{path}: not a date: {value!r}")
    return date.fromisoformat(value)


def _region_from_spec(spec: SearchSpec, spec_path: Path) -> tuple[date, date]:
    """The locked discovery region; an unresolved leaf refuses (the partition lock is C0b's)."""
    try:
        first = _iso_date(spec.value("partition.first_discovery_date"), str(spec_path))
        last = _iso_date(spec.value("partition.discovery_end"), str(spec_path))
    except KeyError as exc:
        raise FitError(
            FitRefusal.SPEC_NOT_FROZEN_OR_LOCKED,
            f"{spec_path}: {exc} (the partition lock is not filled)",
        ) from None
    return first, last


def _slice_ledger(ledger: MembershipLedger, symbols: Sequence[str]) -> MembershipLedger:
    """Restrict the ledger to a declared symbol slice (a timing probe, never the real fit)."""
    keep = {f"binance_usdm:{symbol}" for symbol in symbols}
    eligible = {day: frozenset(ids & keep) for day, ids in ledger.eligible.items() if ids & keep}
    medians = {key: value for key, value in ledger.medians.items() if key[1] in keep}
    days = tuple(sorted(eligible))
    if not days:
        raise FitError(FitRefusal.PANEL_EMPTY, f"the slice {list(symbols)[:3]} has no eligible day")
    return MembershipLedger(
        days=days,
        eligible=eligible,
        medians=medians,
        rows_scanned=ledger.rows_scanned,
        rows_in_region=ledger.rows_in_region,
        eligible_rows=sum(len(ids) for ids in eligible.values()),
        not_computable_medians=ledger.not_computable_medians,
        instruments=tuple(sorted({i for ids in eligible.values() for i in ids})),
    )


def _report_for(
    args: argparse.Namespace,
) -> tuple[dict[str, Any], str, PanelMeasurement, dict[str, Any]]:
    """Measure, fit and assemble the report (read-only)."""
    repo_root = Path(args.repo_root)
    spec_path = Path(args.spec)
    spec = load_search_spec(spec_path)
    first_day, last_day = _region_from_spec(spec, spec_path)
    log_path = Path(args.membership_log)
    manifest_path = Path(args.klines_manifest)
    raw_root = Path(args.raw_root)
    ledger = read_membership_log(log_path, first_day=first_day, last_day=last_day)
    entries = read_klines_manifest(manifest_path)
    symbols = sorted({instrument.split(":", 1)[1] for instrument in ledger.instruments})
    if args.max_symbols is not None:
        symbols = symbols[: args.max_symbols]
        ledger = _slice_ledger(ledger, symbols)
    selected = tuple(entry for entry in entries if entry.symbol in set(symbols))
    if not selected:
        raise FitError(
            FitRefusal.ARCHIVE_MISSING,
            f"{manifest_path}: no um_klines monthly entry for the {len(symbols)} panel symbols",
        )
    bars: dict[str, InstrumentBars] = dict(
        read_panel_bars(
            selected,
            raw_root=raw_root,
            first_period=f"{first_day:%Y-%m}",
            last_period=f"{last_day:%Y-%m}",
            first_day=first_day,
            last_day=last_day,
        )
    )
    measurement = measure_panel(ledger, bars)
    moments = measure_moments(measurement)
    shape = shape_statistics(measurement)
    bands = block_bootstrap_bands(measurement)
    vector = fit_vector(measurement, moments, shape, bands)
    grid = fit_grid(
        measurement,
        moments,
        _declared_shape(len(vector.per_instrument_scale_milli), len(measurement.days)),
        normalized_scales(measurement),
        fit_targets(shape, bands),
    )
    fitted_panel = fitted_measurement(measurement, vector)
    fitted = measure_moments(fitted_panel)
    fitted_shape = shape_statistics(fitted_panel)
    crisis = crisis_analysis(measurement)
    counts = {
        "membership_rows_scanned": measurement.rows_scanned,
        "membership_rows_in_region": measurement.rows_in_region,
        "eligible_rows": measurement.eligible_rows,
        "panel_days": len(measurement.days),
        "transitions": measurement.transitions,
        "instruments": len(measurement.instruments),
        "instruments_with_returns": len(measurement.instruments_with_returns),
        "instruments_fitted": len(vector.per_instrument_scale_milli),
        "instruments_excluded_below_two_returns": (
            len(measurement.instruments_with_returns) - len(vector.per_instrument_scale_milli)
        ),
        "observations": moments.observation_count,
        "consecutive_pairs": moments.consecutive_pairs,
        "pairs_counted": moments.pair_count,
        "pairs_dropped": moments.pairs_dropped,
        "liquidity_rows": len(measurement.liquidity),
        "liquidity_skipped": measurement.liquidity_skipped,
        "not_computable_medians": measurement.not_computable_medians,
        "archives_read": measurement.archives_read,
        "hourly_rows_read": measurement.hourly_rows,
        "shape_standardized_count": shape.standardized_count,
        "shape_pooled_ar1_pairs": shape.pooled_ar1_pairs,
        "shape_instrument_ar1_count": shape.instrument_ar1_count,
        "bootstrap_repetitions": bands.repetitions,
        "bootstrap_block_days": bands.block_days,
        "bootstrap_seed": bands.seed,
        "missing_by_reason": dict(measurement.missing_by_reason),
    }
    precision = {
        "per_observation_returns": (
            "exact rational close ratios rendered at 30 significant digits (ROUND_HALF_EVEN) "
            "before they enter a moment aggregate; the rendering is recorded, never silent"
        ),
        "moment_accumulators": (
            "decimal at 50-digit working precision (ROUND_HALF_EVEN); the exact rational sum of "
            "the squared return ratios exceeds CPython's int-to-str digit guard (measured on this "
            "panel), so the D137 threshold-gated convention applies"
        ),
        "published_roots": "25 significant digits",
        "published_cells": "25-30 significant digits, every decimal flagged decimal_is_exact",
    }
    run_record = {
        "phase": "fit",
        "solver_iterations_max": 200,
        "min_pair_overlap_days": MIN_PAIR_OVERLAP_DAYS,
        "shape_source": "the declared W-ZE construction (specs/c5_design.md §4/§5.2)",
        "max_symbols": args.max_symbols,
    }
    report = build_report(
        measurement=measurement,
        moments=moments,
        vector=vector,
        fitted_moments=fitted,
        measured_shape=shape,
        fitted_shape=fitted_shape,
        grid=grid,
        zero_mean_residual_max=zero_mean_residual(
            construction_series(vector, measurement.days, fitted_instrument_ids(measurement))
        ),
        bands=bands,
        crisis=crisis,
        spec_path=str(_relative_to(spec_path, repo_root)),
        spec_status=str(spec.value("metadata.status")),
        spec_sha256=spec.sha256,
        region={
            "first_discovery_date": first_day.isoformat(),
            "discovery_end": last_day.isoformat(),
            "panel_days": len(measurement.days),
            "transitions": measurement.transitions,
        },
        inputs=[
            _pin("pb2_universe_json", repo_root / "reports/pb2/universe.json", repo_root),
            _pin("pb2_membership_log", log_path, repo_root),
            _pin("pb5_klines_manifest", manifest_path, repo_root),
        ],
        counts=counts,
        precision=precision,
        run_record=run_record,
        escalations=ESCALATIONS,
    )
    details = {
        "slice": (
            "full panel"
            if args.max_symbols is None
            else f"SLICE: the first {args.max_symbols} panel symbols — timing evidence only, "
            "never the real fit"
        ),
        "raw_root": str(_relative_to(raw_root, repo_root)),
    }
    return report, render_markdown(report), measurement, details


def _relative_to(path: Path, root: Path) -> Path:
    try:
        return path.relative_to(root)
    except ValueError:
        return path


def _pin(role: str, path: Path, root: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FitError(FitRefusal.SPEC_MISSING, f"{role}: {path}")
    return {
        "role": role,
        "path": str(_relative_to(path, root)),
        "sha256": sha256_file(path),
        "byte_size": path.stat().st_size,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """The ``make c5-fit`` entry point."""
    args = _parser().parse_args(argv)
    repo_root = Path(args.repo_root)
    try:
        report, markdown, measurement, details = _report_for(args)
    except FitError as refusal:
        sys.stderr.write(f"REFUSED: {refusal}\n")
        return EXIT_INPUT_MISSING
    digest = report_self_digest(report)
    if args.json:
        sys.stdout.write(json.dumps(report, indent=1, sort_keys=True) + "\n")
    else:
        sys.stdout.write(_summary_lines(report, digest, details) + "\n")
    if args.phase in ("write", "freeze"):
        json_path, md_path = write_artifacts(
            out_dir=Path(args.out_dir), report=report, markdown=markdown
        )
        sys.stdout.write(
            f"wrote {_relative_to(json_path, repo_root)} sha256 {sha256_file(json_path)}\n"
        )
        sys.stdout.write(
            f"wrote {_relative_to(md_path, repo_root)} sha256 {sha256_file(md_path)}\n"
        )
    if args.phase == "freeze":
        spec_path = Path(args.spec)
        result = apply_spec_flip(spec_path, report)
        sys.stdout.write(
            f"flipped {_relative_to(spec_path, repo_root)}\n"
            f"  canonical sha256 before: {result.before_sha256}\n"
            f"  canonical sha256 after:  {result.after_sha256}\n"
            f"  filled leaves: {list(result.filled_paths)}\n"
        )
    del measurement  # only the timing slice prints it; the report carries every count
    return EXIT_OK


def _summary_lines(report: dict[str, Any], digest: str, details: dict[str, Any]) -> str:
    provenance = report["provenance"]
    lines = [
        f"schema {report['schema']}",
        (
            f"spec {provenance['spec_path']} ({provenance['spec_status']}) "
            f"canonical {provenance['spec_sha256']}"
        ),
        (
            f"region {provenance['region']['first_discovery_date']} .. "
            f"{provenance['region']['discovery_end']} "
            f"({provenance['region']['panel_days']} decision days, n = "
            f"{provenance['counts']['observations']} eligible instrument-day returns, "
            f"{provenance['counts']['instruments_with_returns']} instruments)"
        ),
        f"self-digest {digest}",
        details["slice"],
        "rows:",
    ]
    lines.extend(
        f"  {row['moment']:28s} within={row['within']!s:5s} "
        f"{_text(row['measured'])} vs {_text(row['fitted'])}"
        for row in report["rows"]
    )
    if report["gaps"]:
        lines.append("gaps (published, never bent):")
        lines.extend(
            f"  {gap['moment']:28s} fitted-measured {gap['fitted_minus_measured']} "
            f"vs tolerance {gap['tolerance']} ({gap['escalation']})"
            for gap in report["gaps"]
        )
    return "\n".join(lines)


def _text(cell: dict[str, Any]) -> str:
    if cell.get("kind") == "vector":
        return f"vector[{cell['count']}]"
    if cell.get("kind") == "none":
        return f"null ({cell['reason']})"
    return str(cell.get("decimal", cell.get("fraction")))


if __name__ == "__main__":  # pragma: no cover - the CLI entry
    raise SystemExit(main())
