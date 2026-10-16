"""P2 acceptance: the real-data edges the synthetic worlds cannot produce.

P1-REAL-0002 (2026-10-16) died inside the first real evaluation: the instrument held was a
**delisted** contract whose ranked rows stop mid-region, so the day's carry leg asked the tables
for a price they no longer carry and the walk raised ``KeyError``. Gate C never saw the edge
because every fixture instrument has a full tape. These tests pin the declared readings on that
edge, at fixture scale — a copy of the committed C3 fixture world, truncated under ``tmp_path``
(the committed fixture is never modified):

* **class 10 — the venue ENDED the instrument** (no row today or later): the held position is
  closed at its last observed close (the D52/D55 last-valid-close convention of the PB5 books,
  ``crypto/baselines/daily.py`` and ``trend.py::held_mark``), realized with no cost — the venue no
  longer trades, so no order is filled and [G p.18]'s traded notional is zero — gone from the book
  afterwards, and recorded as ``terminated(<last day>)``;
* **class 8/9 — the instrument is live but the cross-section dropped it** while the book holds it:
  the position is marked at today's own close (a fresh, real observation; D68 forbids carrying an
  old mark forward) and stays in the book;
* **an acquisition hole** — no row today, but the tape continues: the walk refuses with the
  world's own reason code rather than masking a data gap with a stale price;
* a crash inside an evaluation is a **recorded exit** in the campaign (the candidate is dropped
  with its reason code and the campaign carries on), never a process death.

No test here reads ``data/`` and no test makes a live call.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest

from aiquant.campaigns.phases import drawn_site
from aiquant.campaigns.runner import CampaignSettings
from aiquant.holdout.seal import AccessContext, Region, RegionCalendar
from aiquant.phase1.campaign import P2CampaignConfig, run_p2_campaign
from aiquant.search.dsl import MissingReason, load_limits
from aiquant.search.eval import AccountRun, evaluation_cost_model
from aiquant.search.eval.account import TerminalExit, run_account
from aiquant.search.eval.errors import MissingObservationError
from aiquant.search.eval.portfolio import Legs, TargetOrder
from aiquant.search.eval.world import load_world_tables
from aiquant.search.proposer.cli import fixture_scale_summary
from aiquant.search.proposer.prompt import ProposalLimits
from aiquant.search.proposer.providers import FakeProvider
from aiquant.search.spec import SearchSpec
from aiquant.search.stats.spec import load_c4_parameters

REPO = Path(__file__).resolve().parents[3]
C3 = REPO / "tests" / "fixtures" / "hand" / "c3"
COST_MODEL = evaluation_cost_model()
MIN_NOTIONAL = Fraction(10)
#: The five released tables ``load_world_tables`` reads, each with the row columns that carry the
#: instrument id and the row's own day (the committed headers; read from every row's own cells).
ROW_KEYS = {
    "bars_daily.csv": (0, 3),
    "bars_hourly.csv": (0, 2),
    "funding.csv": (0, 1),
    "hourly_mark_bars.csv": (0, 1),
    "universe_member.csv": (2, 1),
}
#: The fixture world's own decision grid (D4..D8 of ``00_inputs.yaml``), one day apart.
DAYS = ("2026-03-05", "2026-03-06", "2026-03-07", "2026-03-08", "2026-03-09")
#: The instrument whose tape these tests end (a delisted contract's published rows simply stop).
DELISTED = "binance_usdm:DDDUSDT"
#: The decisions the book buys and holds the name on; from the next one it carries no target.
HELD_TARGET_DAYS = ("2026-03-05", "2026-03-06")
CODE_COMMIT = "0" * 39 + "a"
DRY_RUN_DESIGN = "zero_edge"
SEED = 20261016


def _next_day(day: str) -> str:
    """The next ISO day (the fixture's grid is one day apart, and a real venue's is too)."""
    return (date.fromisoformat(day) + timedelta(days=1)).isoformat()


def _context() -> AccessContext:
    """The C3 fixture world's declared access context (2026-03 discovery)."""
    return AccessContext.for_evaluator(
        RegionCalendar(
            discovery_end="2026-12-31",
            validation_start="2027-01-01",
            validation_end="2027-03-31",
            holdout_start="2027-04-01",
            holdout_end="2028-09-30",
        ),
        declared_region=Region.DISCOVERY,
    )


def _fixture_copy(
    tmp_path: Path, *, ended_from: str | None = None, hole_days: tuple[str, ...] = ()
) -> Path:
    """A copy of the committed C3 fixture world with one instrument's published record cut.

    ``ended_from`` ends the tape: every row of :data:`DELISTED` dated on or after that day is gone
    from all five tables — exactly the shape a venue-delisted contract's record has (the crash
    looked for a price the real tables no longer carry). ``hole_days`` instead leaves a gap
    *inside* the tape: those days' rows are gone while later rows remain. The copy lives under
    ``tmp_path``; the committed fixture is opened read-only.
    """
    root = tmp_path / "world"
    root.mkdir(parents=True, exist_ok=True)
    for name, (instrument_col, day_col) in ROW_KEYS.items():
        lines = (C3 / name).read_text(encoding="utf-8").splitlines()
        kept = [lines[0]]
        for row in lines[1:]:
            cells = row.split(",")
            if cells[instrument_col] == DELISTED:
                row_day = cells[day_col][:10]
                if (ended_from is not None and row_day >= ended_from) or row_day in hole_days:
                    continue
            kept.append(row)
        (root / name).write_text("\n".join(kept) + "\n", encoding="utf-8")
    return root


def _legs(*, day: str, names: tuple[str, ...], held_target: Fraction | None) -> Legs:
    """One decision's legs: the held name carries a target, or none at all (D128: it holds).

    Every declared instrument gets a :class:`TargetOrder`, so the day's cross-section is explicit:
    :data:`DELISTED` is either selected (with a target) or dropped (``target_weight`` is None, so
    the name is not traded and holds); the other names are never selected into a leg.
    """
    targets = tuple(
        TargetOrder(
            instrument_id=name,
            target_weight=held_target if name == DELISTED else None,
            computed=name == DELISTED and held_target is not None,
            reason=None if (name == DELISTED and held_target is not None) else "not_selected",
        )
        for name in names
    )
    return Legs(
        decision_iso=f"{day}T00:00:00.000Z",
        ranked_count=len(names),
        per_leg=1,
        long_leg=(DELISTED,) if held_target is not None and held_target > 0 else (),
        short_leg=(DELISTED,) if held_target is not None and held_target < 0 else (),
        available=held_target is not None,
        # the day's book: the name is selected, or no name is (a hold; the walk reads only targets)
        unavailable_reason=None if held_target is not None else "no_name_selected",
        targets=targets,
        instrument_excess=Fraction(0),
        leg_excess=Fraction(0),
        gross_excess=Fraction(0),
        excess_to_cash=Fraction(0),
        target_gross=abs(held_target) if held_target is not None else Fraction(0),
    )


def _walk(
    root: Path,
    *,
    target_days: tuple[str, ...] = HELD_TARGET_DAYS,
    weight: Fraction = Fraction(1, 4),
) -> tuple[Any, tuple[Legs, ...], AccountRun]:
    """The world, the day's legs and the walk's outcome (the feasibility screen's own inputs)."""
    world = load_world_tables(root, context=_context())
    legs = tuple(
        _legs(
            day=day,
            names=world.instrument_ids(),
            held_target=weight if day in target_days else None,
        )
        for day in DAYS
    )
    run = run_account(
        world,
        legs_by_decision=legs,
        return_days=DAYS,
        starting_equity=Fraction(100_000),
        cost_model=COST_MODEL,
        min_notional=MIN_NOTIONAL,
    )
    return world, legs, run


def _run(
    root: Path,
    *,
    target_days: tuple[str, ...] = HELD_TARGET_DAYS,
    weight: Fraction = Fraction(1, 4),
) -> AccountRun:
    """Walk the fixture book over its five decisions, holding the name on ``target_days``.

    On the first target day the name is bought at its PD20/D83 fill; on every later day it carries
    no target, so no fill is simulated for it and the book must mark it (or realize it) from the
    tables alone. That is the exact shape the real run died on.
    """
    return _walk(root, target_days=target_days, weight=weight)[2]


def _summary(run: AccountRun) -> Any:
    """The screen's summary input: the walk's own moments (only the identity residual is read)."""
    from aiquant.search.eval import SummaryMoments

    returns = run.net_returns
    return SummaryMoments(
        days=len(returns),
        cumulative_equity=run.equity_path[-1],
        cumulative_return=run.cumulative_return,
        daily_mean=sum(returns, Fraction(0)) / len(returns),
        daily_sd_decimal="0",
        sharpe_decimal=None,
        sample_length_days=len(returns),
        autocorrelation_lag1_decimal=None,
        turnover_total=sum((day.turnover for day in run.days), Fraction(0)),
        costs_total=sum((day.costs.total for day in run.days), Fraction(0)),
        funding_total=sum((day.funding_charged for day in run.days), Fraction(0)),
        max_identity_residual=max(run.identity_residuals()),
    )


def _screen(*, world: Any, legs: tuple[Legs, ...], run: AccountRun, day_records: Any = None) -> Any:
    """The frozen feasibility screen over the walk's own records (the pipeline's own inputs).

    The program is the C3 fixture's own declared source text (read from the fixture, never
    restated here), compiled through the real entry point; its fields are the panel's readable
    ones, so the screen reaches the checks that matter for a held position.
    """
    import yaml

    from aiquant.campaigns.pipeline import READABLE_FIELDS
    from aiquant.campaigns.screen import feasibility_screen
    from aiquant.search.dsl import compile_source, load_limits
    from aiquant.search.eval import frozen_portfolio_specification

    declared = yaml.safe_load((C3 / "00_inputs.yaml").read_text(encoding="utf-8"))
    text = declared["compiled_program"]["source_text"]["values"]["text"]
    program = compile_source(text, limits=load_limits())
    return feasibility_screen(
        candidate="the_walks_own_candidate",
        program=program,
        legs=legs,
        summary=_summary(run),
        day_records=run.days if day_records is None else day_records,
        world=world,
        portfolio=frozen_portfolio_specification(),
        history_days_available=sum(1 for day in world.day_dates.values() if day < DAYS[0]),
        available_fields=READABLE_FIELDS,
    )


def test_a_resolved_termination_is_not_an_unresolved_terminal_to_the_screen(
    tmp_path: Path,
) -> None:
    """A position the walk closed at its last observed close passes the feasibility screen.

    The false-positive shape is real and was measured: on the day after a name that was targeted
    while still covered loses its tape, the name is still in the previous day's drifted targets, so
    a screen reading *those* would refuse the whole candidate as "unresolved terminal positions" -
    the [G p.29] reject - even though the walk resolved it (class 10) and the day record names the
    exit. The screen reads the day's own book and its recorded resolutions instead (D130: resolved
    terminals are inert).
    """
    last_observed_day = "2026-03-07"
    root = _fixture_copy(tmp_path, ended_from=_next_day(last_observed_day))
    world, legs, run = _walk(
        root, target_days=(*HELD_TARGET_DAYS, last_observed_day), weight=Fraction(1, 10)
    )
    by_day = {record.day_iso: record for record in run.days}
    exit_day = by_day[_next_day(last_observed_day)]
    # the measured shape: the name is in the drifted targets AND resolved by a recorded exit
    assert DELISTED in exit_day.pretrade_weights
    assert [exit_.instrument_id for exit_ in exit_day.terminations] == [DELISTED]
    assert DELISTED not in exit_day.held_after
    outcome = _screen(world=world, legs=legs, run=run)
    assert outcome.code != "unresolved_terminal_positions", outcome.detail
    assert outcome.passed
    _assert_the_declared_invariants(run)


def test_the_screen_still_refuses_a_held_name_the_world_does_not_price(tmp_path: Path) -> None:
    """The [G p.29] reject keeps its teeth: a held, unpriced, unresolved name is still refused.

    The screen is a pure function of the day records and the world, so this direction is pinned on a
    record that carries the unresolved state itself (a held name with no row today and no recorded
    resolution) rather than through a walk that would refuse before the screen ever ran.
    """
    from types import SimpleNamespace

    root = _fixture_copy(tmp_path, ended_from=_next_day("2026-03-07"))
    world, legs, run = _walk(root, weight=Fraction(1, 10))
    held = SimpleNamespace(
        day_iso="2026-03-08",
        held_before={DELISTED: Fraction(1)},
        target_weights={},
        pretrade_weights={},
        terminations=(),
    )
    outcome = _screen(world=world, legs=legs, run=run, day_records=(held,))
    assert not outcome.passed
    assert outcome.code == "unresolved_terminal_positions"
    assert DELISTED in outcome.detail


def _assert_the_declared_invariants(run: AccountRun) -> None:
    """The walk's own declared identities, exactly ([G p.20]; the C3 oracle's own readings).

    The per-day reconciliation residual is stored at every event, and the side attribution sums to
    the gross P&L over the walk (the C3 oracle asserts the same equality on the certified path), so
    a position the world ends cannot fall out of either side while staying in the gross.
    """
    assert run.identity_residuals() == (Fraction(0),) * len(run.days)
    assert sum((record.long_contribution for record in run.days), Fraction(0)) + sum(
        (record.short_contribution for record in run.days), Fraction(0)
    ) == sum((record.gross_pnl for record in run.days), Fraction(0))


def test_a_delisted_instrument_is_closed_at_its_last_observed_close(tmp_path: Path) -> None:
    """The venue ended the tape: the held position is realized at its last close, and recorded.

    The name's rows stop while the book still holds it, its cell leaves the cross-section (no
    target, no fill bar) and the carry leg has no fill price to use — the P1-REAL-0002 crash. The
    PB5 books' class-10 decision governs: closed at the last observed close, no cost, gone from the
    book afterwards, with its own ``terminated(<last day>)`` provenance.
    """
    last_observed_day = "2026-03-07"
    root = _fixture_copy(tmp_path, ended_from=_next_day(last_observed_day))
    run = _run(root)
    by_day = {record.day_iso: record for record in run.days}
    # the name was bought while its tape lived and carried into the day the tape ended
    assert any(order.instrument_id == DELISTED for order in by_day["2026-03-05"].orders)
    assert DELISTED in by_day[last_observed_day].held_after
    # the live-but-dropped reading on the tape's last day: marked at that day's own close, held
    assert by_day[last_observed_day].terminations == ()
    assert dict(by_day[last_observed_day].carry_mark_provenance) == {DELISTED: "daily_close"}
    # the day the venue's record is gone: the one held position is closed at its last close
    exit_day = by_day[_next_day(last_observed_day)]
    assert len(exit_day.terminations) == 1
    exit_ = exit_day.terminations[0]
    assert isinstance(exit_, TerminalExit)
    assert exit_.instrument_id == DELISTED
    assert exit_.last_observed_day == last_observed_day
    assert exit_.provenance == f"terminated({last_observed_day})"
    assert dict(exit_day.carry_mark_provenance) == {DELISTED: f"terminated({last_observed_day})"}
    # the exit price is the last close the venue actually published (read from the world again)
    published = {
        bar.instrument_id: bar.close
        for bar in load_world_tables(root, context=_context()).daily_day(last_observed_day)
        if bar.instrument_id == DELISTED
    }
    assert published, "the truncated world lost the last observed day itself"
    assert exit_.price == published[DELISTED]
    assert exit_.quantity > 0
    # gone from the book afterwards, with no costs charged for the realization
    assert DELISTED not in exit_day.held_after
    assert DELISTED not in by_day["2026-03-09"].held_after
    assert exit_day.orders == ()
    assert exit_day.costs.total == 0
    assert exit_day.traded_notional == 0
    _assert_the_declared_invariants(run)


def test_a_live_instrument_dropped_by_the_cross_section_is_marked_at_the_days_close(
    tmp_path: Path,
) -> None:
    """A live instrument the cross-section drops is marked at a fresh close and stays in the book.

    The same walk on an untruncated copy: the name carries no target from 2026-03-07 on, but its
    tape is alive and the world prices it, so the class-8/9 reading applies — marked at today's own
    close, never an old mark carried forward — and the position is still held. (This is the same
    edge that killed the real run: a held name with no fill price.)
    """
    root = _fixture_copy(tmp_path)
    world = load_world_tables(root, context=_context())
    run = _run(root)
    by_day = {record.day_iso: record for record in run.days}
    for day in ("2026-03-07", "2026-03-08", "2026-03-09"):
        record = by_day[day]
        assert record.terminations == ()
        assert dict(record.carry_mark_provenance) == {DELISTED: "daily_close"}
        assert DELISTED in record.held_after
        # nothing traded, so the position stands and its mark is the day's own published close
        assert record.held_after[DELISTED] == record.held_before[DELISTED]
        closes = {bar.instrument_id: bar.close for bar in world.daily_day(day)}
        assert closes[DELISTED] > 0
    _assert_the_declared_invariants(run)


@pytest.mark.parametrize(
    ("last_observed_day", "target_days"),
    [("2026-03-05", ("2026-03-05",)), ("2026-03-07", HELD_TARGET_DAYS)],
)
def test_a_termination_reads_the_last_day_the_venue_published(
    tmp_path: Path, last_observed_day: str, target_days: tuple[str, ...]
) -> None:
    """Wherever the tape ends, the exit is the last published close, on the first uncovered day.

    The exit fires on the first decision the venue's record does not cover — not on the day the
    walk happens to notice — and the price is the last observation published, never an interpolation
    or a later day's value.
    """
    root = _fixture_copy(tmp_path, ended_from=_next_day(last_observed_day))
    run = _run(root, target_days=target_days)
    exits = [exit_ for record in run.days for exit_ in record.terminations]
    assert len(exits) == 1
    assert exits[0].instrument_id == DELISTED
    assert exits[0].last_observed_day == last_observed_day
    assert next(record.day_iso for record in run.days if record.terminations) == _next_day(
        last_observed_day
    )
    _assert_the_declared_invariants(run)


def test_a_hole_inside_the_tape_refuses_and_is_never_marked_from_a_stale_price(
    tmp_path: Path,
) -> None:
    """No row today but a later row: a data gap refuses with the world's own reason, never a mark.

    The held name's 2026-03-06 row is gone while 2026-03-07 still exists, so the instrument is not
    terminated — it has an acquisition hole. The walk refuses (``outage``): a held position is never
    valued from an unobserved day, and a stale mark is never carried into one.
    """
    root = _fixture_copy(tmp_path, hole_days=("2026-03-06",))
    with pytest.raises(MissingObservationError) as refused:
        _run(root, target_days=("2026-03-05",))
    assert refused.value.reason is MissingReason.OUTAGE
    assert DELISTED in str(refused.value)


def test_the_committed_fixture_world_terminates_nothing() -> None:
    """The certified path is untouched: with every name traded no record shows an exit at all."""
    run = _run(C3, target_days=DAYS)
    assert all(record.terminations == () for record in run.days)
    assert all(record.carry_mark_provenance == () for record in run.days)
    _assert_the_declared_invariants(run)


# ------------------------------------------------- the campaign's recorded evaluation exit
def _settings(spec_path: Path, spec: SearchSpec) -> CampaignSettings:
    """The frozen settings of the short-span fixture spec (the pipeline tests' own construction)."""
    return CampaignSettings.from_spec(
        spec,
        spec_path=str(spec_path),
        code_commit=CODE_COMMIT,
        limits=load_limits(spec_path),
        parameters=load_c4_parameters(spec_path),
        scale="fixture",
    )


def test_a_crash_inside_an_evaluation_is_a_recorded_exit_not_a_death(
    frozen_short_span: tuple[SearchSpec, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash inside one evaluation drops that candidate with its code and the campaign runs on.

    P1-REAL-0002's first failure mode: the ``KeyError`` escaped ``execute_campaign`` and killed the
    process, so a campaign that had spent money produced no record and no visible reason. [G p.26]:
    a failed contribution is counted to the attempted-search accounting and carries no return
    vector; the candidate is dropped and the campaign carries on — and the record's exit map names
    the crash, so an operator reading ``pipeline_exits`` sees it without a traceback. (The PD42
    scenario runs' own catch is pinned where the synthetic panel reaches the cost stage:
    ``test_p2_campaign.py::test_a_crash_in_a_cost_scenario_is_a_recorded_refusal``.)
    """
    from aiquant.campaigns import pipeline as pipeline_module

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = drawn_site(DRY_RUN_DESIGN, seed=SEED, out_dir=tmp_path / "site", root_name="world")
    site.write()
    summary = fixture_scale_summary(site, spec, ProposalLimits.from_spec(spec))  # type: ignore[arg-type]
    real_evaluate = pipeline_module._evaluate
    calls: list[int] = []

    def crashing_evaluate(
        request: object, program: object, *, multiplier: int, cost_model: object
    ) -> object:
        calls.append(multiplier)
        if len(calls) == 1:
            raise KeyError("binance_usdm:DASHUSDT")
        return real_evaluate(request, program, multiplier=multiplier, cost_model=cost_model)  # type: ignore[arg-type]

    monkeypatch.setattr(pipeline_module, "_evaluate", crashing_evaluate)
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(campaign_id="P2-TEST-CRASH", seed=SEED, expected_block="phase1"),
        provider=FakeProvider(),
        summary=summary,
        cost_log=lambda _line: None,
    )
    counts = result.outcome.execution.counts
    # the crash is a candidate-level outcome, recorded with its own name, not a process death
    assert result.exits["evaluation_failed:KeyError"] == 1
    assert "unexpected:KeyError" in counts.failure_reasons
    assert counts.failures_reason is None
    # the campaign carried on: the other candidates were still evaluated, and the declared
    # attempted/failed/completed identity holds
    assert counts.evaluations_completed >= 1
    assert counts.evaluations_attempted == counts.evaluations_completed + counts.evaluations_failed
    assert len(calls) > 1
    # the record was still written, with the sha256 the CLI prints
    assert result.record_path is not None
    assert result.record_sha256 is not None
