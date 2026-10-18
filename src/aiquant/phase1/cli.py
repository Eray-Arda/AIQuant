"""``make p2``: the P2 campaign entry (plan, fixture-scale dry run, the one real campaign).

Design: ``specs/p2_design.md`` section 6. Authority: ``docs/plan_phase1.md`` P2 (FROZEN, D147);
[G p.32] ("the moment real discovery performance is first viewed" is the controller's, and the
search skeleton must be exercised before that); the P1 provider discipline
(``aiquant.search.proposer.cli``: a live vendor is opt-in and refused by default).

Three modes, one command:

* ``--mode plan`` (the default) prints what a campaign would consume — the frozen spec's leaves,
  the declared source paths, the M2 table map and the open escalations — and **reads no data**;
* ``--mode dry-run`` builds a **synthetic real-shaped** panel from generated inputs under a
  temporary directory and then runs one bounded, fixture-scale campaign with the in-process fake
  provider: no ``data/`` read, no registry write, no live call. It is the end-to-end proof that the
  site, the roles, the runner and the screens fit together;
* ``--mode campaign`` runs the **one** bounded real campaign: the real panel's tables from the
  frozen releases, the declared seed and campaign identity, C1's registry budget, the attempt/trial
  rows, the two return arrays per evaluated candidate and the reproducibility receipt.

The provider gate is P1's own: ``--provider openai|deepseek`` needs ``--allow-live-call`` *and* the
key in the environment, and the cost plan (an upper bound priced from the declared ``PRICE_TABLE``)
is printed before the first call and before every review.

Exit codes: 0 ok, 1 failed, 2 input missing, 3 refused (the campaign CLI's convention).
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from aiquant.campaigns.errors import CampaignError, CampaignRefusal
from aiquant.campaigns.parallel import MAX_WORKERS
from aiquant.campaigns.phases import drawn_site
from aiquant.campaigns.pipeline import CampaignExecution
from aiquant.campaigns.record import StageCounts
from aiquant.campaigns.runner import PHASE1, CampaignSettings, require_fitted_generator
from aiquant.holdout.seal import AccessContext, SealedAccessError
from aiquant.nulls.tables import M2_HEADERS
from aiquant.phase1.benchmark import (
    DeclaredVenueBaseline,
    alignment_of,
    declared_venue_baseline,
    read_frozen_benchmark,
)
from aiquant.phase1.campaign import (
    CRITIC_ATTEMPTS,
    PROPOSER_ATTEMPTS,
    P2CampaignConfig,
    campaign_receipt,
    discovery_summary,
    open_registry,
    register_campaign,
    run_p2_campaign,
    write_campaign_receipt,
)
from aiquant.phase1.site import (
    M2_TABLE_FILES,
    P2Error,
    P2Site,
    PanelSources,
    build_panel_tables,
    discovery_context,
    real_site,
    region_calendar,
    span_from_spec,
    synthetic_sources,
)
from aiquant.runs.errors import RunnerError
from aiquant.search.dsl import load_limits
from aiquant.search.eval.world import WorldTables, load_world_tables
from aiquant.search.proposer.cli import build_provider
from aiquant.search.proposer.errors import ProposerError
from aiquant.search.proposer.prompt import ProposalLimits
from aiquant.search.spec import (
    SearchSpec,
    SearchSpecError,
    load_search_spec,
)
from aiquant.search.stats.spec import load_c4_parameters

__all__ = [
    "CACHE_DIR_NAME",
    "DEFAULT_CAMPAIGN_ID",
    "DEFAULT_REGISTRY",
    "DEFAULT_WORKERS",
    "DRY_RUN_CAMPAIGN_ID",
    "DRY_RUN_DESIGN",
    "DRY_RUN_SEED",
    "EXIT_FAILED",
    "EXIT_INPUT_MISSING",
    "EXIT_OK",
    "EXIT_REFUSED",
    "REPO",
    "build_parser",
    "main",
    "run_campaign_mode",
    "run_dry_run",
    "run_plan",
]

EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_INPUT_MISSING: Final = 2
EXIT_REFUSED: Final = 3

#: The repository root, resolved from this file (every default path is the repository's own).
REPO: Final = Path(__file__).resolve().parents[3]
DEFAULT_SPEC: Final = REPO / "specs" / "search_spec.yaml"
DEFAULT_CRYPTO_SPEC: Final = REPO / "specs" / "crypto_spec.yaml"
DEFAULT_MEMBERSHIP_LOG: Final = REPO / "data" / "reports" / "pb2" / "membership_log.jsonl.gz"
#: The real site's klines manifest: the **merged** PB1 artifact (the monthly archives the venue
#: published *plus* the daily entries the backfill pass downloaded for the days the monthly files
#: omit). `specs/p2_design.md` §17: the panel's bars are the row-level union of the two, the
#: monthly archive winning every instrument-hour it carries, and the PB5 inputs manifest (monthly
#: only for the defect days) is superseded for the real path — D155 §(5)'s staging ruling applied
#: while the reader ignored daily entries; this package makes them visible, so the site reads the
#: merged file and the campaign receipt pins its digest (a deliberate data-version event).
DEFAULT_KLINES_MANIFEST: Final = (
    REPO
    / "data"
    / "reports"
    / "pb1"
    / "census"
    / "staged"
    / "pb5_inputs_klines_manifest_with_backfill.json"
)
DEFAULT_FUNDING_MANIFEST: Final = (
    REPO / "data" / "reports" / "pb1" / "funding" / "archive_manifest.json"
)
DEFAULT_MARK_MANIFEST: Final = REPO / "data" / "reports" / "pb1" / "mark" / "archive_manifest.json"
DEFAULT_RAW_ROOT: Final = REPO / "data" / "raw"
DEFAULT_OUT_DIR: Final = REPO / "data" / "reports" / "phase1"
DEFAULT_REGISTRY: Final = REPO / "data" / "registry.sqlite"
DEFAULT_UV_LOCK: Final = REPO / "uv.lock"
#: The D148 frozen benchmark artefact and its freeze manifest (the declared venue baseline).
DEFAULT_BENCHMARK_REPORT: Final = REPO / "reports" / "pb5" / "baselines.json"
DEFAULT_BENCHMARK_FREEZE: Final = REPO / "reports" / "pb5" / "baseline_freeze.json"

#: The declared evaluation-worker default (E-P2-8): four walks in flight, inside the host cap.
DEFAULT_WORKERS: Final = 4
#: The declared round-count default (E-P2-9): one round - the certified path, and the campaign's
#: shape is a declaration the operator makes (`--rounds`), exactly like `--seed` or `--world-id`.
#: A larger default would multiply the printed bound of a real run by a number nobody declared.
DEFAULT_ROUNDS: Final = 1
#: The on-disk panel cache's directory name under the campaign out-dir ([G p.32]).
CACHE_DIR_NAME: Final = "cache"
#: The one bounded campaign's identity (declared; a new identity is a new campaign, [G p.28]).
DEFAULT_CAMPAIGN_ID: Final = "P2-DISCOVERY-0001"
#: The dry run's declared seed (recorded; the fake provider is deterministic in it).
DRY_RUN_SEED: Final = 20261016
#: The dry run's declared world (a principal null design's fixture-scale realization).
DRY_RUN_DESIGN: Final = "zero_edge"
#: The fixture-scale world's own campaign identity (never the real campaign's).
DRY_RUN_CAMPAIGN_ID: Final = "P2-DRY-RUN-0001"

_MODES: Final[tuple[str, ...]] = ("plan", "dry-run", "campaign")
_PROVIDERS: Final[tuple[str, ...]] = ("fake", "openai", "deepseek")


def build_parser() -> argparse.ArgumentParser:
    """The P2 parser (flat flags, the campaign CLI's shape: no subcommands)."""
    parser = argparse.ArgumentParser(
        prog="python -m aiquant.phase1.cli",
        description=(
            "The P2 bounded discovery campaign: plan (no data read), dry-run (a synthetic "
            "real-shaped panel, fake provider, no registry) or campaign (the one real run, under "
            "the declared real-panel world W-RD / design real_panel: specs/p2_design.md §13)."
        ),
    )
    parser.add_argument("--mode", default="plan", choices=_MODES)
    parser.add_argument("--spec", default=str(DEFAULT_SPEC), help="the search spec path")
    parser.add_argument("--crypto-spec", default=str(DEFAULT_CRYPTO_SPEC))
    parser.add_argument("--campaign-id", default=DEFAULT_CAMPAIGN_ID)
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help=(
            "the campaign's declared seed (required for --mode campaign: a seed is a declaration, "
            "never invented; Phase 1 declares its own block and has no frozen seed manifest - "
            "E-P2-2)"
        ),
    )
    parser.add_argument(
        "--expected-block",
        default=None,
        choices=("calibration", "certification", "phase1"),
        help=(
            "the seed block the runner must verify the seed against; required for --mode campaign. "
            "A Phase-1 campaign declares 'phase1' (its own block: no frozen manifest exists for "
            "it, so it is legal exactly when no manifest is passed); 'calibration'/'certification' "
            "are the 0C blocks and need their frozen manifest"
        ),
    )
    parser.add_argument(
        "--world-id",
        default=None,
        help=(
            "the world id (required for campaign): the real panel's declared row is W-RD "
            "(specs/p2_design.md section 13.1)"
        ),
    )
    parser.add_argument(
        "--design",
        default=None,
        help=(
            "the declared design (required for campaign): the real panel's canonical name is "
            "real_panel"
        ),
    )
    parser.add_argument("--provider", default="fake", choices=_PROVIDERS)
    parser.add_argument(
        "--allow-live-call",
        action="store_true",
        help="permit a real provider call (refused without it; the key must be in the environment)",
    )
    parser.add_argument("--membership-log", default=str(DEFAULT_MEMBERSHIP_LOG))
    parser.add_argument("--klines-manifest", default=str(DEFAULT_KLINES_MANIFEST))
    parser.add_argument("--funding-manifest", default=str(DEFAULT_FUNDING_MANIFEST))
    parser.add_argument("--mark-manifest", default=str(DEFAULT_MARK_MANIFEST))
    parser.add_argument("--raw-root", default=str(DEFAULT_RAW_ROOT))
    parser.add_argument(
        "--benchmark-report",
        default=str(DEFAULT_BENCHMARK_REPORT),
        help="the frozen PB5 baseline report (the D148 declared venue baseline)",
    )
    parser.add_argument(
        "--benchmark-freeze",
        default=str(DEFAULT_BENCHMARK_FREEZE),
        help="the PB5 freeze manifest the benchmark artefact's identity is verified against",
    )
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument(
        "--registry",
        default=str(DEFAULT_REGISTRY),
        help="C1's registry (the campaign's trial record; --mode dry-run never opens one)",
    )
    parser.add_argument(
        "--allow-dirty",
        action="store_true",
        help="record '<commit>-dirty' for uncommitted code (a real record prefers a clean tree)",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help=(
            "the versioned decision-panel cache ([G p.32]; default: <out-dir>/cache). The panel is "
            "a pure function of the world, so a later campaign on the same world reuses it; a "
            "version/world/payload mismatch rebuilds and records why, never serving a stale hit. "
            "The dry run stays in-process (no directory)"
        ),
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help=(
            "evaluation workers for --mode campaign ([G p.32]: the panel is published once to "
            "shared memory and each evaluation's day chunks attach read-only, capped by "
            "parallel.MAX_WORKERS); 1 runs the serial reference path. Every ledger, budget and "
            "registry write stays in the parent either way, and the record publishes the workers "
            "actually used and why"
        ),
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=DEFAULT_ROUNDS,
        help=(
            "how many proposal rounds the campaign may run (specs/p2_design.md section 14, E-P2-9: "
            "one round is one proposer call, the same request every round). The loop stops on its "
            "own rules first -- the fixed budget, a family whose variants all failed the screens, "
            "two consecutive empty rounds -- and the record's `rounds` block names the rounds that "
            "ran and the rule that stopped the campaign. The default is 1 (the certified one-round "
            "path); the campaign's shape is a declaration, like --seed and --world-id, so the "
            "operator declares it"
        ),
    )
    parser.add_argument(
        "--reuse-prior-evaluations",
        action="store_true",
        help=(
            "record a re-drawn specification whose canonical hash the registry already holds an "
            "evaluation of -- at this campaign's own inputs -- as a `duplicate` reusing that "
            "evaluation instead of walking it again ([G p.26] 'Exact duplicates can reuse a "
            "cached evaluation'; [G p.28]'s inherited selection history; PD36: re-walking a known "
            "specification buys no evidence and inflates attempted-N). Reuse consumes no "
            "evaluation budget, is excluded from the survivors and appears in the record's `reuse` "
            "block; only prior EVALUATED attempts seed it (a failed or invalid attempt stays "
            "re-tryable) and a prior attempt whose inputs differ is evaluated fresh. Off by "
            "default: the certified path never reuses, and only --mode campaign (which opens the "
            "registry) can honour it"
        ),
    )
    return parser


def _settings(args: argparse.Namespace, *, scale: str) -> CampaignSettings:
    """The frozen settings (spec gates first, the code commit resolved last, as C6's CLI does)."""
    from dataclasses import replace

    from aiquant.runs.provenance import code_commit

    spec_path = Path(args.spec)
    spec = load_search_spec(spec_path)
    try:
        recorded_path = str(spec_path.relative_to(REPO))
    except ValueError:
        recorded_path = str(spec_path)
    settings = CampaignSettings.from_spec(
        spec,
        spec_path=recorded_path,
        code_commit="",  # filled below, after the freeze gate
        limits=load_limits(spec_path),
        parameters=load_c4_parameters(spec_path),
        scale=scale,
    )
    settings.require_frozen()
    require_fitted_generator(spec)
    return replace(settings, code_commit=code_commit(REPO, allow_dirty=bool(args.allow_dirty)))


def _write(stream: Any, line: str) -> None:
    stream.write(f"{line}\n")


def _counts_line(counts: StageCounts, record: Mapping[str, Any]) -> str:
    """The campaign's own counts, printed by **both** branches (one shape, one source).

    An operator reads this line before anything else: how many proposals the campaign made, how
    many distinct specifications survived dedup, how many evaluations completed or failed, how many
    candidates the feasibility screen refused, the headline unique-evaluation count and whether
    anything reached the [G p.23] primary test. When the evaluations are zero the reason is in the
    two lines that follow it (:func:`_critic_line`, :func:`_exits_line`).
    """
    promotion = record.get("promotion")
    return (
        "campaign: "
        f"proposals={counts.proposals} duplicates={counts.duplicate_attempts} "
        f"distinct_specifications={counts.distinct_specifications} "
        f"evaluations_completed={counts.evaluations_completed} "
        f"evaluations_failed={counts.evaluations_failed} "
        f"feasibility_rejected={counts.feasibility_rejected} "
        f"unique_evaluations_used={counts.unique_evaluations_used} "
        f"reached_primary_test={record.get('reached_primary_test')} "
        f"R_b={promotion.get('R_b') if isinstance(promotion, Mapping) else None}"
    )


def _critic_line(record: Mapping[str, Any]) -> str:
    """The propose-stage critic's review, by check: the first gate a proposal can die at.

    The [G p.28] filter runs **before** the pipeline, so a campaign whose reviews were all refused
    shows zero proposals and zero evaluations downstream; this line is what says so (the per-check
    counts come from the critic's own recorded verdicts, never a recomputed tally).
    """
    critic = record.get("critic")
    if not isinstance(critic, Mapping) or critic.get("reviewed") is None:
        reason = None if not isinstance(critic, Mapping) else critic.get("reviewed_reason")
        return f"critic (propose-stage filter): reviewed=null reason={reason}"
    per_check = json.dumps(dict(critic.get("refused_per_check") or {}), sort_keys=True)
    return (
        "critic (propose-stage filter): "
        f"reviewed={critic.get('reviewed')} accepted={critic.get('accepted')} "
        f"refused={critic.get('refused')} refused_per_check={per_check}"
    )


def _exits_line(exits: Mapping[str, int]) -> str:
    """Why every proposal left the frozen pipeline, by ``stage:code`` ([G p.26] evidence).

    The counts line says how many candidates left; this says why, one classification per proposal
    (an empty map means the pipeline received no proposal at all — the critic line above then names
    the gate that stopped them).
    """
    return (
        "pipeline exits (stage:code): "
        + json.dumps(dict(exits), sort_keys=True)
        + f" total={sum(exits.values())}"
    )


def _cache_line(record: Mapping[str, Any]) -> str:
    """What the run reused, under which version and world digest ([G p.32], §13.16)."""
    block = record.get("cache")
    if not isinstance(block, Mapping):
        return "cache: none"
    reasons = block.get("reasons") or []
    tail = "" if not reasons else f" reasons={json.dumps(list(reasons))}"
    return (
        f"cache: version={block.get('version')} world_digest={block.get('world_digest')} "
        f"hits={block.get('hits')} misses={block.get('misses')} "
        f"disk={block.get('disk')}{tail}"
    )


def _runtime_line(record: Mapping[str, Any]) -> str:
    """The measured runtime and cost (§16.4; [G p.25, 32]), or the block's own absence.

    Read from ``record["runtime_cost"]``: the real campaign path fills it with measurements, while a
    record built by the certified runner carries ``None`` (a missing measurement, never a zero).
    """
    block = record.get("runtime_cost")
    if not isinstance(block, Mapping):
        return "runtime_cost: none (the record states no runtime measurement)"
    bounds = block.get("usd_upper_bounds")
    total = bounds.get("total") if isinstance(bounds, Mapping) else None
    return (
        f"runtime: campaign={block.get('campaign_seconds')}s "
        f"per_round={block.get('per_round_seconds')} "
        f"panel={block.get('panel_seconds')}s evaluation={block.get('evaluation_seconds')}s "
        f"seconds_per_evaluation={block.get('seconds_per_evaluation')} "
        f"failed_job_rate={block.get('failed_job_rate')} "
        f"usd_upper_bound={total} model_cost={block.get('model_cost_per_campaign')} "
        f"model_cost_reason={block.get('model_cost_reason')}"
    )


def _rounds_line(record: Mapping[str, Any], *, declared: int) -> str:
    """The loop's own evidence (E-P2-9; §14): the rounds, the stop rule, the per-round counts.

    A campaign that declared one round carries no ``rounds`` block: its record is the certified
    pre-loop record, byte for byte (§14's scope guarantee), so the line prints the declared count
    and says exactly that rather than an empty block. From two rounds on, the record's own block is
    printed -- the rounds that ran, the rule that stopped the campaign, one row per round -- so an
    operator reads the stop rule instead of inferring it from the counts.
    """
    block = record.get("rounds")
    if not isinstance(block, Mapping):
        return (
            f"rounds: declared={declared} (the one-round path: the record is the certified "
            "pre-loop record, specs/p2_design.md section 14)"
        )
    rows = block.get("per_round")
    per_round = [dict(row) for row in rows] if isinstance(rows, Sequence) else []
    return (
        f"rounds: declared={declared} count={block.get('count')} "
        f"stop_reason={block.get('stop_reason')} "
        f"per_round={json.dumps(per_round, sort_keys=True)}"
    )


def _reuse_line(record: Mapping[str, Any], *, declared: bool) -> str | None:
    """The prior-evaluation reuse line (§15): written exactly when the option was declared.

    ``None`` when the option was off, so a certified campaign's printed surface is unchanged; when
    it was on, the record's own ``reuse`` block is printed (every reuse row, its prior trial id and
    the prior attempt/campaign that ran the walk, or the block's reason when nothing matched).

    Raises:
        CampaignError: the option was declared but the record carries no ``reuse`` block — the
            declaration did not reach the runner, and a run that reads as if nothing was requested
            is never reported as a success.
    """
    if not declared:
        return None
    block = record.get("reuse")
    if not isinstance(block, Mapping):
        raise CampaignError(
            "--reuse-prior-evaluations was declared but the campaign record carries no reuse "
            "block: the declaration did not reach the runner (specs/p2_design.md section 15)",
            CampaignRefusal.CAMPAIGN_COUNT_MISMATCH,
        )
    return "reuse (prior evaluations): " + json.dumps(dict(block), sort_keys=True)


def _workers_line(execution: CampaignExecution) -> str:
    """How the campaign's evaluations ran ([G p.32]: the cap, the mode, the reason).

    The mode is the one the run actually used — ``fork_pool`` only when the pool ran — and the
    reason names why the serial path was kept, so a reader never mistakes a requested parallelism
    for an exercised one.
    """
    reason = "" if execution.workers_reason is None else f", reason={execution.workers_reason}"
    return f"workers: {execution.workers} mode={execution.workers_mode} cap={MAX_WORKERS}{reason}"


def _failures_line(failures: Sequence[Mapping[str, object]]) -> str:
    """What every failed evaluation said — the evidence behind ``evaluation_failed:<class>``.

    The exits line names the class; this names the message, which carries the missing instrument
    and day (P1-REAL-0003: two candidates died of ``MissingObservationError`` and the record could
    not say of what). One line per failed evaluation, sorted by attempt id.
    """
    if not failures:
        return "evaluation failures: none"
    rows = "; ".join(f"{row['attempt_id']} {row['code']}: {row['detail']}" for row in failures)
    return f"evaluation failures ({len(failures)}): {rows}"


def _sources(args: argparse.Namespace) -> PanelSources:
    """The declared real-data roots (the CLI's flags, never a working-directory search)."""
    return PanelSources(
        membership_log=Path(args.membership_log),
        klines_manifest=Path(args.klines_manifest),
        funding_manifest=Path(args.funding_manifest),
        mark_manifest=Path(args.mark_manifest),
        raw_root=Path(args.raw_root),
    )


def run_plan(args: argparse.Namespace, *, out: Any) -> int:
    """Print what a campaign would consume; read no data (never a partial real read)."""
    spec = load_search_spec(Path(args.spec))
    sources = _sources(args)
    _write(out, f"spec: {args.spec} status={spec.value('metadata.status')}")
    _write(
        out,
        "leaves: "
        f"hypotheses_max={spec.value('search.hypotheses_max')} "
        f"unique_evaluations_max={spec.value('search.unique_evaluations_max')} "
        f"expression_depth_max={spec.value('search.expression_depth_max')} "
        f"tunable_parameters_max={spec.value('search.tunable_parameters_max')} "
        f"variants_per_hypothesis_max={spec.value('proposer.variants_per_hypothesis_max')} "
        f"shortlist_cap_families={spec.value('promotion.shortlist_cap_families')}",
    )
    _write(
        out,
        "stopping rules: " + " | ".join(str(r) for r in spec.value("proposer.stopping_rules")),
    )
    _write(
        out,
        "region: "
        f"{spec.value('partition.first_discovery_date')}..{spec.value('partition.discovery_end')} "
        f"coverage_digest={spec.value('partition.coverage_digest')}",
    )
    _write(out, "sources (existence only; --mode plan reads no data):")
    for name, path in (
        ("membership_log", sources.membership_log),
        ("klines_manifest", sources.klines_manifest),
        ("funding_manifest", sources.funding_manifest),
        ("mark_manifest", sources.mark_manifest),
        ("raw_root", sources.raw_root),
    ):
        _write(out, f"  {name}: {path} present={path.exists()}")
    _write(out, "tables (M2 headers, written under <out-dir>/<campaign-id>/world/):")
    for name, file_name in M2_TABLE_FILES:
        _write(out, f"  {file_name}: {','.join(M2_HEADERS[name])}")
    _write(out, _benchmark_line(args, spec))
    _write(
        out,
        "rulings (specs/p2_design.md section 13): E-P2-1 ruled - the world index declares the real "
        "panel (W-RD / real_panel / real_discovery, counts_toward_campaign_error=False: runnable, "
        "never pooled into the [G p.25] bound); E-P2-2 ruled - a Phase-1 campaign declares the "
        "block phase1 (legal exactly without a seed manifest; the record states the declared "
        "provenance and no manifest identity); E-P2-3 ruled - the frozen runner takes the "
        "declared baseline and the campaign grid is the covered intersection (the uncovered day "
        "is dropped and recorded); E-P2-4 (terminated instruments read as outage), E-P2-6 (no "
        "measured slice) and E-P2-7 (the evaluator's declared sizing terms) are accepted as "
        "bounded, recorded deviations and travel in the campaign record's limits block; E-P2-5 "
        "ruled - the funding/mark tables cover the ranked (tradeable) union",
    )
    return EXIT_OK


def _benchmark_line(args: argparse.Namespace, spec: SearchSpec) -> str:
    """The D148 benchmark block of ``--mode plan``: the artefact, its identity and its coverage."""
    try:
        benchmark = read_frozen_benchmark(
            report_path=Path(args.benchmark_report),
            freeze_path=Path(args.benchmark_freeze),
        )
    except P2Error as refusal:
        return f"benchmark: unreadable ({refusal})"
    alignment = alignment_of(
        benchmark,
        decisions=(),
        window=(
            str(spec.value("partition.first_discovery_date")),
            str(spec.value("partition.discovery_end")),
        ),
    )
    return (
        f"benchmark (D148): {benchmark.path} sha256={benchmark.sha256} "
        f"code_commit={benchmark.code_commit} items={len(benchmark.days)} "
        f"grid={benchmark.first_day}..{benchmark.last_day} "
        f"precision_exact={benchmark.precision.exact_items} "
        f"precision_rounded={benchmark.precision.decimal_rounded_items} "
        f"coverage={json.dumps(dict(alignment.as_mapping()), sort_keys=True)}"
    )


def run_dry_run(args: argparse.Namespace, *, out: Any) -> int:
    """Build a synthetic real-shaped panel (temporary dir), then one fixture campaign."""
    if args.reuse_prior_evaluations:
        _write(
            out,
            "REFUSED: --reuse-prior-evaluations needs the registry (C1's attempt ledger and its "
            "campaign receipts are the memory a prior evaluation is resolved from) and the dry run "
            "opens none -- it writes no registry and reads no data/; the flag is refused here "
            "rather than silently ignored (specs/p2_design.md section 15)",
        )
        return EXIT_REFUSED
    settings = _settings(args, scale="fixture")
    provider = build_provider(args.provider, allow_live_call=bool(args.allow_live_call))
    spec = settings.spec
    with tempfile.TemporaryDirectory(prefix="p2-dry-run-") as temporary:
        root = Path(temporary)
        first_day, last_day = span_from_spec(spec)
        fixture = synthetic_sources(root / "synthetic", first_day=first_day, last_day=last_day)
        panel = build_panel_tables(
            spec=spec,
            spec_path=Path(args.spec),
            sources=fixture.sources,
            median_daily_quote_volume_min=_crypto_threshold(args),
        )
        panel_root = root / "synthetic-world"
        panel.tables.write(panel_root)
        context = discovery_context(region_calendar(spec))
        world = load_world_tables_or_refuse(panel_root, context=context)
        _write(
            out,
            f"dry_run: provider={provider.identity.provider} model={provider.identity.model_id} "
            f"scale=fixture_synthetic_real_shaped mode={args.mode}",
        )
        _write(
            out,
            "[G p.32] no real discovery performance is viewed and no data/ source is read: the "
            "panel is generated in a temporary directory and the campaign runs on a "
            "fixture-scale declared world with the in-process fake provider",
        )
        _write(
            out,
            "synthetic panel: "
            f"decisions={panel.accounting.decisions} span={panel.accounting.span_first}.."
            f"{panel.accounting.span_last} "
            f"instruments_ranked={panel.accounting.instruments_ranked} "
            f"ledger_rows={panel.accounting.ledger_rows_published} "
            f"dropped={panel.accounting.ledger_rows_dropped} "
            f"tables={dict(panel.accounting.table_rows)} "
            f"world_hash={panel.accounting.world_hash}",
        )
        _write(
            out, f"loaded: instruments={len(world.instrument_ids())} days={len(world.day_dates)}"
        )
        from aiquant.search.proposer.cli import fixture_scale_summary

        fixture_site = drawn_site(
            DRY_RUN_DESIGN, seed=DRY_RUN_SEED, out_dir=root / "campaign", root_name="campaign-world"
        )
        fixture_site.write()
        limits = ProposalLimits.from_spec(spec)
        summary = fixture_scale_summary(fixture_site, spec, limits)
        result = run_p2_campaign(
            settings=settings,
            site=fixture_site,
            config=P2CampaignConfig(
                campaign_id=DRY_RUN_CAMPAIGN_ID,
                seed=DRY_RUN_SEED,
                # a P2 campaign path declares Phase 1's own block, never a 0C block it has no
                # manifest for (E-P2-2; PD39's identity belongs to the frozen 0C manifest)
                expected_block=PHASE1,
                declared_baseline_note="fixture-scale dry run: not a campaign result",
                calendar_version="fixture-scale",
            ),
            provider=provider,
            summary=summary,
            cost_log=lambda line: _write(out, line),
            workers=args.workers,
            campaign_rounds=args.rounds,
        )
        record = result.outcome.record
        counts = result.outcome.execution.counts
        _write(out, _counts_line(counts, record))
        _write(out, _rounds_line(record, declared=args.rounds))
        _write(out, _critic_line(record))
        _write(out, _exits_line(result.exits))
        _write(out, _failures_line(result.failures))
        _write(out, _workers_line(result.outcome.execution))
        _write(out, _cache_line(record))
        _write(out, _runtime_line(record))
        _write(
            out,
            "record: "
            f"prompt_hash={record.get('prompt_hash')} "
            f"prompt_hash_reason={record.get('prompt_hash_reason')} "
            f"critic_version={record.get('critic_version')} "
            f"critic_version_reason={record.get('critic_version_reason')} "
            f"seed_block={json.dumps(dict(record['seed_block']), sort_keys=True)}",
        )
        _write(
            out,
            "measured model cost: "
            f"model_cost_per_campaign={result.model_cost_per_campaign} "
            f"reason={result.cost_reason} currency=USD",
        )
        _write(out, f"record path: {result.record_path}")
        _write(out, f"record sha256: {result.record_sha256}")
    return EXIT_OK


def _crypto_threshold(args: argparse.Namespace) -> Any:
    """The PB2 liquidity threshold, read from the frozen crypto spec (never invented)."""
    from aiquant.phase1.site import median_daily_quote_volume_min_from_crypto_spec

    return median_daily_quote_volume_min_from_crypto_spec(Path(args.crypto_spec))


def _declared_baseline(args: argparse.Namespace, site: P2Site, out: Any) -> DeclaredVenueBaseline:
    """The D148 declared venue baseline of the campaign's own decision grid.

    The artefact is read and aligned **before** the campaign runs, so the operator sees its identity
    and the grid the ruling gives the campaign (§13.3: the covered intersection) rather than a
    silent in-world baseline. A grid the artefact does not cover at all refuses here with
    ``BENCHMARK_GRID_MISMATCH`` (the reader never invents a day); a covered grid returns the
    declared series **and** the grid it covers, which the campaign entry then hands to the frozen
    runner's declared-baseline parameter.
    """
    benchmark = read_frozen_benchmark(
        report_path=Path(args.benchmark_report), freeze_path=Path(args.benchmark_freeze)
    )
    alignment = alignment_of(benchmark, decisions=site.decisions)
    declared = declared_venue_baseline(benchmark, decisions=site.decisions)
    _write(
        out,
        "benchmark (D148): "
        f"{benchmark.path} sha256={benchmark.sha256} code_commit={benchmark.code_commit} "
        f"grid={benchmark.first_day}..{benchmark.last_day} "
        f"precision_exact={benchmark.precision.exact_items} "
        f"precision_rounded={benchmark.precision.decimal_rounded_items} "
        f"coverage={json.dumps(dict(alignment.as_mapping()), sort_keys=True)}",
    )
    dropped_reason = (
        "reason=the_frozen_artefact_publishes_no_item_for_the_dropped_day"
        if declared.dropped
        else "reason=null (the artefact covers every decision day)"
    )
    _write(
        out,
        "benchmark grid (the covered intersection): "
        f"decision_days={len(site.decisions)} return_days={len(declared.decisions)} "
        f"dropped_days={list(declared.dropped)} {dropped_reason}",
    )
    return declared


def run_campaign_mode(args: argparse.Namespace, *, out: Any) -> int:
    """The one real campaign: build the panel, run it under C1's budget, record everything."""
    if (
        args.seed is None
        or args.expected_block is None
        or args.world_id is None
        or args.design is None
    ):
        _write(
            out,
            "REFUSED: --mode campaign needs --seed, --expected-block, --world-id and --design: "
            "each is a declaration the record carries, and none is invented here (a Phase-1 "
            "campaign declares --expected-block phase1: E-P2-2)",
        )
        return EXIT_INPUT_MISSING
    settings = _settings(args, scale="frozen")
    provider = build_provider(args.provider, allow_live_call=bool(args.allow_live_call))
    spec = settings.spec
    _write(
        out,
        "cost plan (declared prices; model="
        f"{provider.identity.model_id}): calls <= {PROPOSER_ATTEMPTS} proposer + "
        f"{settings.max_hypotheses} reviews x <= {CRITIC_ATTEMPTS} critic PER ROUND, for up to "
        f"--rounds {args.rounds} rounds (search.hypotheses_max; the caps are the roles' declared "
        "re-ask bounds, so the printed bound prices every billed attempt); the priced upper bound "
        "of each round is printed before that round's proposer call, once the site exists, and the "
        "loop stops at the budget, at a stopped family or at two empty rounds (E-P2-9)",
    )
    site = real_site(
        spec=spec,
        spec_path=Path(args.spec),
        sources=_sources(args),
        crypto_spec_path=Path(args.crypto_spec),
        campaign_id=args.campaign_id,
        world_id=args.world_id,
        design=args.design,
        out_dir=Path(args.out_dir),
        seed=args.seed,
    )
    declared = _declared_baseline(args, site, out)
    written = site.write()
    _write(
        out,
        f"site: world_id={site.world_id} design={site.design} root={site.root} "
        f"files={len(written)} world_hash={site.panel.accounting.world_hash}",
    )
    _write(
        out,
        "panel: "
        f"decisions={site.panel.accounting.decisions} "
        f"span={site.panel.accounting.span_first}..{site.panel.accounting.span_last} "
        f"instruments_ranked={site.panel.accounting.instruments_ranked} "
        f"instruments_eligible={site.panel.accounting.instruments_eligible} "
        f"tables={dict(site.panel.accounting.table_rows)} "
        f"settlement_holes={site.panel.accounting.holes_without_mark}",
    )
    limits = ProposalLimits.from_spec(spec)
    summary = discovery_summary(
        spec=spec, accounting=site.panel.accounting, world_id=site.world_id, limits=limits
    )
    registry_path = Path(args.registry)
    registry = open_registry(registry_path)
    try:
        register_campaign(registry, campaign_id=args.campaign_id, code_commit=settings.code_commit)
        result = run_p2_campaign(
            settings=settings,
            site=site,
            config=P2CampaignConfig(
                campaign_id=args.campaign_id,
                seed=args.seed,
                expected_block=args.expected_block,
                calendar_version=(
                    f"utc_daily_00Z_discovery_{site.panel.accounting.span_first}"
                    f"_to_{site.panel.accounting.span_last}"
                ),
            ),
            provider=provider,
            summary=summary,
            registry=registry,
            arrays_root=Path(args.out_dir) / args.campaign_id / "arrays",
            cost_log=lambda line: _write(out, line),
            declared=declared,
            workers=args.workers,
            campaign_rounds=args.rounds,
            reuse_prior_evaluations=bool(args.reuse_prior_evaluations),
            cache_dir=(
                Path(args.cache_dir) if args.cache_dir else Path(args.out_dir) / CACHE_DIR_NAME
            ),
        )
        receipt = campaign_receipt(
            campaign_id=args.campaign_id,
            site=site,
            spec=spec,
            spec_path=args.spec,
            code_commit=settings.code_commit,
            uv_lock_path=DEFAULT_UV_LOCK,
            calendar_version=f"utc_daily_00Z_discovery_{site.panel.accounting.span_first}",
        )
        digest = write_campaign_receipt(registry, receipt, code_commit=settings.code_commit)
    finally:
        registry.close()
    _write(out, f"registry: {registry_path} receipt_sha256={digest}")
    record = result.outcome.record
    # the pipeline's own counts and the reason behind them, in the campaign branch's own words
    # (the same lines the dry run prints: one shape for both surfaces)
    _write(out, _counts_line(result.outcome.execution.counts, record))
    _write(out, _rounds_line(record, declared=args.rounds))
    reuse_line = _reuse_line(record, declared=bool(args.reuse_prior_evaluations))
    if reuse_line is not None:
        _write(out, reuse_line)
    _write(out, _critic_line(record))
    _write(out, _exits_line(result.exits))
    _write(out, _failures_line(result.failures))
    _write(out, _workers_line(result.outcome.execution))
    _write(out, _runtime_line(record))
    _write(
        out,
        "seed block (E-P2-2): " + json.dumps(dict(record["seed_block"]), sort_keys=True),
    )
    _write(
        out,
        "grid (D148, the covered intersection): "
        f"{json.dumps(dict(record['baseline']['grid']), sort_keys=True)}",
    )
    _write(out, f"limits: {json.dumps(dict(record['limits']), sort_keys=True)}")
    _write(
        out,
        "accounting: " + json.dumps(dict(result.as_mapping()), sort_keys=True),
    )
    _write(out, f"record path: {result.record_path}")
    _write(out, f"record sha256: {result.record_sha256}")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    """The ``make p2`` entry point (``python -m aiquant.phase1.cli``)."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.mode == "plan":
            return run_plan(args, out=sys.stdout)
        if args.mode == "dry-run":
            return run_dry_run(args, out=sys.stdout)
        return run_campaign_mode(args, out=sys.stdout)
    except (P2Error, CampaignError) as exc:
        sys.stderr.write(f"REFUSED: {exc}\n")
        return EXIT_REFUSED
    except (ProposerError, SearchSpecError, SealedAccessError, RunnerError) as exc:
        sys.stderr.write(f"REFUSED: {exc}\n")
        return EXIT_REFUSED
    except OSError as exc:
        sys.stderr.write(f"INPUT MISSING: {exc}\n")
        return EXIT_INPUT_MISSING


def load_world_tables_or_refuse(directory: Path, *, context: AccessContext) -> WorldTables:
    """Load a written table directory through the region-gated reader (the evaluator's own)."""
    return load_world_tables(directory, context=context)


if __name__ == "__main__":  # pragma: no cover - the module entry point
    raise SystemExit(main())
