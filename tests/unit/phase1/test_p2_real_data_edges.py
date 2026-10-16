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


def _make_incomplete(root: Path, *, day: str, hours: int) -> str:
    """Make the delisted instrument's ``day`` daily bar an INCOMPLETE day (the class-8 shape).

    The venue traded only ``hours`` of the day: the row keeps its published close and gains
    ``usable=false`` with reason ``outage`` — the panel's own declared cell for an incomplete day
    (``P1-REAL-0003``'s world carries 218 of them, 3..23 hours, every one with a positive close).
    Returns the day's published close as the fixture declares it.
    """
    path = root / "bars_daily.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[str] = [lines[0]]
    close = ""
    for row in lines[1:]:
        cells = row.split(",")
        if cells[0] == DELISTED and cells[3] == day:
            close = cells[4]
            cells[6] = str(hours)
            cells[8] = "false"
            cells[9] = "outage"
            out.append(",".join(cells))
            continue
        out.append(row)
    assert close, f"{DELISTED} has no daily row on {day}"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return close


def _drop_fill_bar(root: Path, *, day: str) -> None:
    """Remove the delisted instrument's PD20/D83 fill bar of one decision day.

    The venue published no 01:00 bar that day (the site's own builder skips the row when the
    archive carries none), so any target on the name cannot be filled that day.
    """
    path = root / "bars_hourly.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    kept = [
        row
        for row in lines[1:]
        if not (
            row.split(",")[0] == DELISTED
            and row.split(",")[2][:10] == day
            and row.split(",")[10] == "fill_bar"
        )
    ]
    assert len(kept) == len(lines) - 2, "the fixture carries no such fill bar row"
    path.write_text("\n".join([lines[0], *kept]) + "\n", encoding="utf-8")


def _zero_close(root: Path, *, day: str) -> None:
    """Make the delisted instrument's last daily row carry no traded close (the contract's cell).

    The panel's own rule (``phase1/site.py::daily_bar_row``): a bar whose close is not positive is
    unusable with reason ``schema_error`` — the cell where there is nothing real to observe.
    """
    path = root / "bars_daily.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    out: list[str] = [lines[0]]
    hit = False
    for row in lines[1:]:
        cells = row.split(",")
        if cells[0] == DELISTED and cells[3] == day:
            cells[4] = "0"
            cells[6] = "0"
            cells[8] = "false"
            cells[9] = "schema_error"
            hit = True
            out.append(",".join(cells))
            continue
        out.append(row)
    assert hit, f"{DELISTED} has no daily row on {day}"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _published_close(root: Path, *, day: str) -> Fraction:
    """The delisted instrument's close as the (possibly edited) copy publishes it."""
    for row in (root / "bars_daily.csv").read_text(encoding="utf-8").splitlines()[1:]:
        cells = row.split(",")
        if cells[0] == DELISTED and cells[3] == day:
            return Fraction(cells[4])
    raise AssertionError(f"{DELISTED} has no daily row on {day}")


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
    # ... and **when**: the detail pairs every held instrument with the day the world does not
    # price it (§18.2). P1-REAL-0008's record could name the class only, so diagnosing its refusal
    # meant loading the campaign's world by hand; the screen's own sentence now carries the day.
    assert "2026-03-08" in outcome.detail
    assert f"{DELISTED} 2026-03-08" in outcome.detail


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
    assert dict(by_day[last_observed_day].marks) == {DELISTED: "daily_close"}
    # the day the venue's record is gone: the one held position is closed at its last close
    exit_day = by_day[_next_day(last_observed_day)]
    assert len(exit_day.terminations) == 1
    exit_ = exit_day.terminations[0]
    assert isinstance(exit_, TerminalExit)
    assert exit_.instrument_id == DELISTED
    assert exit_.last_observed_day == last_observed_day
    assert exit_.provenance == f"terminated({last_observed_day})"
    assert dict(exit_day.marks) == {DELISTED: f"terminated({last_observed_day})"}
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


def test_a_held_position_on_an_incomplete_day_marks_at_that_days_own_close(
    tmp_path: Path,
) -> None:
    """Class 8 (the PB5 books' ``held_mark``): an incomplete day is a fresh, real observation.

    The venue traded only part of 2026-03-08, so the panel publishes an unusable bar with a
    positive close — the shape 218 times over in the real panel. PD23's complete-day rule governs
    signals, fills and eligibility, never the mark of a position already held: the position is
    marked at that day's own published close with the books' own provenance string, and the day's
    P&L is the close-to-close move over that real observation (never an old mark carried forward,
    D68; never a refusal, which is what the walk did before the class-8 reading landed).
    """
    root = _fixture_copy(tmp_path)
    hours = 8
    close = _make_incomplete(root, day="2026-03-08", hours=hours)
    run = _run(root)
    by_day = {record.day_iso: record for record in run.days}
    incomplete = by_day["2026-03-08"]
    provenance = f"incomplete_day_last_close(hours={hours},reason=outage)"
    assert dict(incomplete.marks) == {DELISTED: provenance}
    assert DELISTED in incomplete.held_after
    # the day's P&L is the move between the two published closes the venue actually wrote
    previous = _published_close(root, day="2026-03-07")
    quantity = incomplete.held_before[DELISTED]
    assert incomplete.carry_leg == quantity * (Fraction(close) - previous)
    # and the next day reads the SAME mark as its opening basis (one continuous held series): the
    # incomplete label is that day's own receipt and does not persist
    following = by_day["2026-03-09"]
    assert dict(following.marks) == {DELISTED: "daily_close"}
    assert following.held_before[DELISTED] == quantity
    _assert_the_declared_invariants(run)


def test_an_order_without_a_fill_bar_is_unfilled_and_the_record_says_so(tmp_path: Path) -> None:
    """No PD20/D83 fill bar: the order is unfilled (``no_trade``), recorded, and the run continues.

    The PB5 books' rule for this same panel — "an order with no PD20 fill bar is unfilled, reason
    ``no_trade``" — applied to the walk: a held position stands where it was (it is never re-priced
    or dropped), a new position is never invented, nothing is charged (there is no fill), and the
    day's record names the unfilled order. A whole-evaluation refusal here is what killed both real
    candidates at the first targeted name whose 01:00 bar the venue never published.
    """
    root = _fixture_copy(tmp_path)
    _drop_fill_bar(root, day="2026-03-06")
    # the name is held from 03-05 and asked to trade again on 03-06, which cannot be filled
    run = _run(root)
    by_day = {record.day_iso: record for record in run.days}
    blocked = by_day["2026-03-06"]
    assert blocked.unfilled == ((DELISTED, "no_trade"),)
    assert blocked.orders == ()
    assert blocked.held_after[DELISTED] == blocked.held_before[DELISTED]  # the position stands
    assert blocked.costs.total == 0
    assert blocked.traded_notional == 0
    assert by_day["2026-03-07"].held_after[DELISTED] == blocked.held_after[DELISTED]
    _assert_the_declared_invariants(run)


def test_an_unfillable_entry_never_invents_a_position(tmp_path: Path) -> None:
    """An entry with no fill bar opens nothing: no position is invented for an unfilled order."""
    root = _fixture_copy(tmp_path)
    _drop_fill_bar(root, day="2026-03-05")
    run = _run(root)
    by_day = {record.day_iso: record for record in run.days}
    first = by_day["2026-03-05"]
    assert first.unfilled == ((DELISTED, "no_trade"),)
    assert first.orders == ()
    assert DELISTED not in first.held_after
    assert first.held_before == {}
    # the next day's own order does fill (its bar exists): the unfilled entry is a one-day gap
    assert all(record.unfilled == () for record in run.days[1:])
    assert DELISTED in by_day["2026-03-06"].held_after
    _assert_the_declared_invariants(run)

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
        assert dict(record.marks) == {DELISTED: "daily_close"}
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


def test_a_terminal_whose_tape_ends_on_an_incomplete_day_closes_at_that_close(
    tmp_path: Path,
) -> None:
    """Class 10 through class 8: the tape's last observation is an incomplete day's real close.

    The real panel's ``YFIIUSDT``: its last row is 2022-04-12 with 10 of 24 hours and a published
    close (the manifest's own short 2022-04 snapshot), so on the next decision the position is a
    terminal whose last observation is an **incomplete day**. The books close at the last OBSERVED
    close — ``trend.py::_prior_mark`` accepts any row with a positive close and at least one traded
    hour — and PD23's complete-day rule governs signals and fills, never the close a position is
    realized at. A refusal here would strand every candidate holding such an instrument.
    """
    root = _fixture_copy(tmp_path, ended_from="2026-03-09")
    hours = 10
    close = _make_incomplete(root, day="2026-03-08", hours=hours)
    run = _run(root)
    by_day = {record.day_iso: record for record in run.days}
    exit_day = by_day["2026-03-09"]
    assert len(exit_day.terminations) == 1
    exit_ = exit_day.terminations[0]
    assert exit_.instrument_id == DELISTED
    assert exit_.last_observed_day == "2026-03-08"
    assert exit_.price == Fraction(close)
    assert exit_.provenance == "terminated(2026-03-08)"
    assert DELISTED not in exit_day.held_after
    assert exit_day.costs.total == 0
    _assert_the_declared_invariants(run)


def test_a_terminal_whose_last_row_has_no_traded_close_refuses(tmp_path: Path) -> None:
    """The teeth: with nothing real at the tape's end there is no close, and the walk refuses.

    The contract's own cell for it is a non-positive close (``schema_error``): the books refuse
    there too ("a bar with no traded close at all still refuses: there is nothing real to observe").
    """
    root = _fixture_copy(tmp_path, ended_from="2026-03-09")
    _zero_close(root, day="2026-03-08")
    with pytest.raises(MissingObservationError) as refused:
        _run(root)
    assert refused.value.reason is MissingReason.SCHEMA_ERROR
    assert DELISTED in str(refused.value)


def test_a_row_less_day_inside_a_covered_month_is_a_venue_no_trade_day(tmp_path: Path) -> None:
    """Class 9 (``pb2_design.md`` §8, ``pb5_design.md`` §13): a row-less day of a carried month
    leaves the mark UNCHANGED, contributes exactly zero, and is recorded.

    The held name's 2026-03-06 row is gone while its other March rows stand: the venue omitted the
    hours without trades. The held position is marked at its prior observation with the books' own
    ``venue_no_trade_day(prior_mark=<day>)`` provenance — nothing is refused, nothing is invented,
    and no value moves. (An **acquisition hole** — a month the instrument's own archive does not
    carry at all — still refuses: ``test_c3_eval_units.py`` pins that split on the world's read.)
    """
    root = _fixture_copy(tmp_path, hole_days=("2026-03-06",))
    run = _run(root, target_days=("2026-03-05",))
    by_day = {record.day_iso: record for record in run.days}
    gap = by_day["2026-03-06"]
    assert dict(gap.marks) == {DELISTED: "venue_no_trade_day(prior_mark=2026-03-05)"}
    assert DELISTED in gap.held_after
    # the mark is the prior observation, so the whole day is exactly zero for this position
    assert gap.carry_leg == 0
    assert gap.post_fill_leg == 0
    assert gap.gross_pnl == 0
    assert gap.held_after[DELISTED] == gap.held_before[DELISTED]
    assert gap.unfilled == ()
    # the next day resumes from a real observation (the 03-07 close), never from the stale mark
    following = by_day["2026-03-07"]
    assert DELISTED in following.held_after
    _assert_the_declared_invariants(run)


def test_the_committed_fixture_world_terminates_nothing() -> None:
    """The certified path is untouched: with every name traded no record shows an exit at all."""
    run = _run(C3, target_days=DAYS)
    assert all(record.terminations == () for record in run.days)
    assert all(record.marks == () for record in run.days)
    _assert_the_declared_invariants(run)


def test_an_evaluation_whose_equity_exceeds_the_int_str_guard_completes() -> None:
    """D136's class-7 rule on the evaluator's own path (§13.17): encode, never print.

    The fixture world with one day's closes injected by ``10**5000`` (the declared injection
    machinery): the walk's exact Fractions are untouched, and every exact quantity whose text
    cannot be produced is published in the declared encoded form. Before the fix this path raised
    ``ValueError: Exceeds the limit (4300 digits) for integer string conversion`` — the failure
    that ended every P1-REAL-0005 evaluation after its walk had completed.
    """
    from aiquant.runs.numbers import exact_fraction_chars, fraction_bytes_sha256
    from aiquant.search.dsl import compile_source, load_limits
    from aiquant.search.eval import (
        EvaluationRequest,
        evaluate_trial,
        frozen_portfolio_specification,
    )

    world = load_world_tables(C3, context=_context())
    injected = world.injected_closes(days=(4, 5, 6, 7, 8), factor=Fraction(10) ** 5000)
    program = compile_source(
        "strategy: c3_xs_delta3_v1\n"
        "score: rank(delta(close, days=3d), universe=eligible)\n"
        "mask: eligible\n"
        "portfolio: top_bottom_quintile\n"
        "gross_limit: 0.98\n"
        "decision: daily_00_UTC\n"
        "execution: next_hour_with_delay_costs\n",
        limits=load_limits(),
    )
    outcome = evaluate_trial(
        EvaluationRequest(
            program=program,
            portfolio=frozen_portfolio_specification(),
            world=injected,
            decision_days=DAYS,
            return_days=DAYS,
            cost_model=COST_MODEL,
            cost_multiplier=1,
            cache=None,
            materialize_packet_at="screened",
        )
    )
    content = outcome.result.content_mapping()
    summary = content["summary"]
    huge = summary["cumulative_equity"]
    # above the threshold: the declared digest form (``exact_text``'s class-7 encoding)
    assert isinstance(huge, dict)
    assert set(huge) == {"fraction_sha256"}
    equity = outcome.result.series.equity_path[-1]
    assert exact_fraction_chars(equity) > 4300  # the value the guard would have refused to print
    assert huge["fraction_sha256"] == fraction_bytes_sha256(equity)  # the reader re-derives it
    # ... and every small value beside it keeps the plain exact text (the certified rendering)
    assert isinstance(summary["days"], int)
    assert isinstance(content["starting_equity"], str)
    assert content["starting_equity"] == "100000"
    # the packet materialised too (the site that raised first), so the whole path completed
    assert outcome.result.packet is not None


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


def _campaign_with_a_failing_evaluation(
    frozen_short_span: tuple[SearchSpec, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    error: Exception,
    campaign_id: str,
) -> Any:
    """A fixture-scale campaign whose FIRST evaluation raises ``error``, everything else real."""
    from aiquant.campaigns import pipeline as pipeline_module

    spec, spec_path = frozen_short_span
    settings = _settings(spec_path, spec)
    site = drawn_site(DRY_RUN_DESIGN, seed=SEED, out_dir=tmp_path / "site", root_name="world")
    site.write()
    summary = fixture_scale_summary(site, spec, ProposalLimits.from_spec(spec))  # type: ignore[arg-type]
    real_evaluate = pipeline_module._evaluate
    calls: list[int] = []

    def failing_evaluate(
        request: object,
        program: object,
        *,
        multiplier: int,
        cost_model: object,
        declared_parameters: object = (),
    ) -> object:
        calls.append(multiplier)
        if len(calls) == 1:
            raise error
        return real_evaluate(  # type: ignore[arg-type]
            request,
            program,
            multiplier=multiplier,
            cost_model=cost_model,
            declared_parameters=declared_parameters,
        )

    monkeypatch.setattr(pipeline_module, "_evaluate", failing_evaluate)
    result = run_p2_campaign(
        settings=settings,
        site=site,  # type: ignore[arg-type]
        config=P2CampaignConfig(campaign_id=campaign_id, seed=SEED, expected_block="phase1"),
        provider=FakeProvider(),
        summary=summary,
        cost_log=lambda _line: None,
    )
    assert len(calls) > 1, "the campaign stopped at the failing evaluation"
    return result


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
    result = _campaign_with_a_failing_evaluation(
        frozen_short_span,
        tmp_path,
        monkeypatch,
        error=KeyError("binance_usdm:DASHUSDT"),
        campaign_id="P2-TEST-CRASH",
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
    # the record was still written, with the sha256 the CLI prints
    assert result.record_path is not None
    assert result.record_sha256 is not None


def test_a_failed_evaluation_publishes_the_missing_instrument_and_day(
    frozen_short_span: tuple[SearchSpec, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record says **what** was missing, not only the exception's class (P1-REAL-0003).

    The 0003 record could say only ``evaluation_failed:MissingObservationError: 2``: the class, not
    the instrument or the day, so the run's story had to be re-derived by loading the panel and
    walking it again. A failed evaluation now publishes its own message (the exit evidence beside
    the exit map, and the CLI's failures line prints it), exactly as the PB5 books' skip receipts
    name the skipped instrument.
    """
    missing = (
        "binance_usdm:DASHUSDT: held on 2022-02-26, not traded today and the world does not price "
        "it (reason outage); a held position is never marked from an unobserved day"
    )
    result = _campaign_with_a_failing_evaluation(
        frozen_short_span,
        tmp_path,
        monkeypatch,
        error=MissingObservationError(missing, reason=MissingReason.OUTAGE),
        campaign_id="P2-TEST-EVIDENCE",
    )
    record = result.outcome.record
    assert record["pipeline_exits"]["evaluation_failed:MissingObservationError"] == 1
    rows = record["evaluation_failures"]
    assert len(rows) == 1
    assert rows[0]["code"] == "MissingObservationError"
    assert rows[0]["detail"] == missing
    assert "binance_usdm:DASHUSDT" in rows[0]["detail"]
    assert "2022-02-26" in rows[0]["detail"]
    assert rows[0]["attempt_id"].startswith("P2-TEST-EVIDENCE-A")
    # the operator's surface prints the same evidence, and the accounting block carries it
    from aiquant.phase1.cli import _failures_line

    line = _failures_line(result.failures)
    assert "binance_usdm:DASHUSDT" in line
    assert "2022-02-26" in line
    assert result.as_mapping()["evaluation_failures"] == [dict(row) for row in rows]
