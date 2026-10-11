"""``python -m aiquant.crypto.ledger_cli``: replay a fixture world through both ledger engines.

Behind ``make crypto-ledger`` (plan_phase0b PB3; PB5 extends it with the real-data wiring).

1. Checks the fixture's ``MANIFEST.sha256`` (the fixtures are the independent oracle, [G p.34]).
2. Loads the **frozen** crypto spec (``--spec``, default ``specs/crypto_spec.yaml``; any status
   other than ``FROZEN_v1`` refuses) and the world's inputs — never its expected values.
3. Runs every declared program through the slow reference and the fast engine, twice, and fails if
   two runs of either engine differ (nondeterminism is a defect, never flaky).
4. Applies the PD13 v2 parity tolerance ([G p.19], D85) to every program, prints the largest
   single-event residual, the applied tolerance and the difference decomposition, and blocks on an
   unexplained residual.
5. Prints one SHA-256 per program (of the reference's exact event sequence, canonically serialised)
   and an ``OVERALL`` line over them; running the command again must print the same lines.

``--fixture pb4`` replays the PB4 fixture world instead (``tests/fixtures/hand/pb4``): the same
manifest guard and the same frozen-spec refusal, then the PB4 cost/risk/stress report computed from
the world's own observations (:mod:`aiquant.crypto.ledger.pb4_report`) under one printed SHA-256.

Exit status 0 only if the manifest is intact, every run was reproducible and every parity check
passed. PB5 extends the same entry point with the real-data wiring.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path

from aiquant.crypto.ledger import engine as fast_engine
from aiquant.crypto.ledger import reference as slow
from aiquant.crypto.ledger.errors import LedgerError
from aiquant.crypto.ledger.fixture_world import (
    DEFAULT_FIXTURE_DIR,
    load_fixture_world,
    load_ledger_parameters,
    manifest_problems,
)
from aiquant.crypto.ledger.inputs import LedgerParameters, LedgerRun, MarketWorld, Program
from aiquant.crypto.ledger.parity import (
    ParityReport,
    ParitySample,
    ParityTolerance,
    check_parity,
    evaluate_parity,
    parity_sample,
    summarize_largest,
)
from aiquant.crypto.ledger.pb4_report import PB4_FIXTURE_DIR, pb4_fixture_report
from aiquant.crypto.spec import CryptoSpecError
from aiquant.engine.canonical import events_hash

DEFAULT_SPEC_PATH = Path("specs/crypto_spec.yaml")
#: [G p.19]: "For a small fixture use $0.01 cash tolerance"; the hand-fixture worlds are small, so
#: the flat regime applies and the PD13 v2 per-event bound governs the larger ledgers (PD13 v2 keeps
#: the same $0.01 floor).
SMALL_FIXTURE = True


def event_sequence(run: LedgerRun) -> list[dict[str, object]]:
    """The canonically serialisable event log of a reference run (exact fractions)."""
    return [
        {
            "index": event.index,
            "time": event.time_utc.isoformat(),
            "kind": event.kind,
            "instrument_id": event.instrument_id,
            "positions": dict(event.positions),
            "entries": dict(event.entries),
            "marks": dict(event.marks),
            "wallet": event.wallet,
            "equity": event.equity,
            "unrealized_pnl": event.unrealized_pnl,
            "realized_pnl_cum": event.realized_pnl_cum,
            "fees_cum": event.fees_cum,
            "funding_charged_cum": event.funding_charged_cum,
            "traded_notional_cum": event.traded_notional_cum,
            "price_pnl_since_prev": event.price_pnl_since_prev,
            "d_equity": event.d_equity,
            "d_unrealized": event.d_unrealized,
            "d_realized": event.d_realized,
            "fees_since_prev": event.fees_since_prev,
            "funding_since_prev": event.funding_since_prev,
            "residual": event.residual,
            "rounding_applied": event.rounding_applied,
        }
        for event in run.events
    ]


def run_and_check(
    *,
    world: MarketWorld,
    program: Program,
    parameters: LedgerParameters,
    tolerance: ParityTolerance,
    small_fixture: bool = SMALL_FIXTURE,
) -> tuple[LedgerRun, ParityReport, list[str]]:
    """Run one program twice on both engines and return the reference run, the parity report and any
    problems (a reproducibility failure or a blocking residual)."""
    problems: list[str] = []
    reference = slow.run_program(world=world, program=program, parameters=parameters)
    again = slow.run_program(world=world, program=program, parameters=parameters)
    if events_hash(event_sequence(reference)) != events_hash(event_sequence(again)):
        problems.append(f"{program.program_id}: two reference runs produced different sequences")
    fast = fast_engine.run_program_fast(world=world, program=program, parameters=parameters)
    fast_again = fast_engine.run_program_fast(world=world, program=program, parameters=parameters)
    if [event.parity_fields() for event in fast.events] != [
        event.parity_fields() for event in fast_again.events
    ]:
        problems.append(f"{program.program_id}: two fast runs differ")
    lot_steps: Mapping[str, Fraction] = {
        instrument_id: term.lot_step for instrument_id, term in world.terms.items()
    }
    ledger_instruments = tuple(sorted(_program_instruments(program)))
    samples_reference = _samples(reference, lot_steps, ledger_instruments)
    samples_fast = _samples(fast, lot_steps, ledger_instruments)
    report = evaluate_parity(
        samples_reference, samples_fast, tolerance=tolerance, small_fixture=small_fixture
    )
    try:
        check_parity(report)
    except LedgerError as error:
        problems.append(str(error))
    return reference, report, problems


def _samples(
    run: LedgerRun | fast_engine.FastLedgerRun,
    lot_steps: Mapping[str, Fraction],
    ledger_instruments: tuple[str, ...],
) -> tuple[ParitySample, ...]:
    """One :class:`ParitySample` per event row of either engine (they publish the same names)."""
    return tuple(
        parity_sample(
            index=event.index,
            time_utc=event.time_utc,
            kind=event.kind,
            instrument_id=event.instrument_id,
            fields=event.parity_fields(),
            rounding_applied=event.rounding_applied,
            held={name: Fraction(value) for name, value in event.positions.items()},
            marks={name: Fraction(value) for name, value in event.marks.items()},
            lot_steps=lot_steps,
            ledger_instruments=ledger_instruments,
        )
        for event in run.events
    )


def _program_instruments(program: Program) -> set[str]:
    """The instruments a program is concerned with (initial positions, fills, blocks, targets)."""
    instruments = set(program.initial_positions)
    instruments.update(fill.instrument_id for fill in program.fills)
    instruments.update(block.instrument_id for block in program.blocked)
    for rebalance in program.rebalances:
        instruments.update(rebalance.target_weights)
    return instruments


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; returns the process exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "--fixture", default="pb3", choices=("pb3", "pb4"), help="the fixture family to replay"
    )
    parser.add_argument(
        "--fixture-dir",
        type=Path,
        default=None,
        help="the fixture directory (default: the family's own directory)",
    )
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument(
        "--program", default=None, help="replay only this program id (default: every program)"
    )
    args = parser.parse_args(argv)
    fixture_dir = args.fixture_dir or (
        DEFAULT_FIXTURE_DIR if args.fixture == "pb3" else PB4_FIXTURE_DIR
    )

    problems = manifest_problems(fixture_dir)
    if problems:
        for problem in problems:
            sys.stderr.write(f"PROBLEM: FIXTURE MANIFEST VIOLATED: {problem}\n")
        return 1
    try:
        parameters = load_ledger_parameters(args.spec)
    except CryptoSpecError as error:
        # a real-data pipeline must not run on a spec that is not FROZEN_v1 (PD0/PB0); the refusal
        # is a clean exit status, never a traceback
        sys.stderr.write(f"REFUSED: {args.spec}: {error}\n")
        return 2
    if args.fixture == "pb4":
        return _pb4_main(fixture_dir, args.spec, problems)
    world_fixture = load_fixture_world(fixture_dir)
    tolerance = ParityTolerance.from_parameters(parameters)
    lines: list[str] = []
    hashes: list[str] = []
    selected = [args.program] if args.program is not None else sorted(world_fixture.programs)
    for program_id in selected:
        try:
            program = world_fixture.program(program_id)
            reference, report, program_problems = run_and_check(
                world=world_fixture.world,
                program=program,
                parameters=parameters,
                tolerance=tolerance,
            )
        except LedgerError as error:
            problems.append(f"{program_id}: {error}")
            lines.append(f"{program_id}  REJECTED")
            hashes.append(f"{program_id}:REJECTED")
            continue
        problems.extend(program_problems)
        digest = events_hash(event_sequence(reference))
        lines.append(f"{program_id}  {digest}")
        lines.append(f"    {summarize_largest(report)}")
        lines.append(f"    decomposition {_decomposition_text(report)}")
        hashes.append(f"{program_id}:{digest}")
    overall = hashlib.sha256("\n".join(hashes).encode("utf-8")).hexdigest()
    lines.append(f"OVERALL  {overall}")
    for line in lines:
        sys.stdout.write(line + "\n")
    for problem in problems:
        sys.stderr.write(f"PROBLEM: {problem}\n")
    return 1 if problems else 0


def _pb4_main(fixture_dir: Path, spec: Path, problems: list[str]) -> int:
    """The PB4 fixture world's replay: the report's digest and its load-bearing lines."""
    try:
        report = pb4_fixture_report(fixture_dir, spec_path=spec)
    except LedgerError as error:
        problems.append(f"pb4: {error}")
        sys.stdout.write("pb4  REJECTED\n")
        sys.stderr.write(f"PROBLEM: {error}\n")
        return 1
    items = report.items
    cost = items["cost_model"]
    capacity = items["capacity"]
    class_iii = items["class_iii"]
    tolerance = items["tolerance"]
    lines = [
        f"pb4  {report.digest}",
        f"    cost scenario {cost['total_bp_per_side']} bp/side "
        f"({'/'.join(str(m) for m in sorted(cost['rate_per_side']))}) "
        "declared scenario, not a venue fee quote",
        f"    capacity {capacity['instrument']} median "
        f"{capacity['median_hourly_quote_volume']} -> cap {capacity['cap_notional_usd']} "
        f"(halved volume cap {capacity['halved_volume']['cap_notional_usd']})",
        f"    class-(iii) equity {class_iii['equity_check_then_target']} vs "
        f"{class_iii['equity_target_then_check']} "
        f"(sensitivity {class_iii['sensitivity']} = the forced-close cost)",
        f"    carry stress {'survives' if items['carry']['stressed']['survives'] else 'FAILS'} "
        f"with transfer_from_spot {items['carry']['stressed']['transfer_from_spot']}",
        f"    tolerance {tolerance['events']} events: applied "
        f"{tolerance['applied_total_tolerance']}, verdict {tolerance['verdict']}",
        f"    trend: {items['trend'].get('exact_form', 'unknown')}"
        + (
            f" ({items['trend']['refusal_reason']})"
            if items["trend"].get("exact_form") == "refused"
            else ""
        ),
    ]
    for line in lines:
        sys.stdout.write(line + "\n")
    for problem in problems:
        sys.stderr.write(f"PROBLEM: {problem}\n")
    return 1 if problems else 0


def _decomposition_text(report: ParityReport) -> str:
    """The [G p.19] difference decomposition as one line of decimal strings."""
    from aiquant.runs.numbers import decimal_text

    parts = [
        f"{name}={decimal_text(value)[0]}"
        for name, value in sorted(report.decomposition.as_mapping().items())
    ]
    return " ".join(parts)


if __name__ == "__main__":
    raise SystemExit(main())
