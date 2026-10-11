"""Slow, transparent reference simulator (WP3, Gate A1; [G p.8], [G p.33]).

Every step of the approved conventions (``specs/wp3_conventions.md``, C01-C19) is written out as
one small method, in the order the conventions define. Two number types are available through the
``precision`` argument (decision D21, [G p.7] "decimals or checked precision for the final
ledger"): ``"exact"`` (``fractions.Fraction``, the oracle: no rounding exists) and ``"decimal34"``
(34-digit ``decimal`` arithmetic that counts its Inexact operations, see
:mod:`aiquant.engine.numeric`). One generic body serves both, so the two modes cannot drift apart.
It is deliberately not fast and not clever: it is the oracle the vector engine is compared with.

The event log has the names and structure of ``expected.events`` in the fixture schema, except
that a computed node ``{value, derivation}`` is the bare ``Fraction`` and reason codes are plain
strings. The simulator reads only the validated :class:`~aiquant.engine.scenario.Scenario`
(inputs); it never sees ``expected``.

Processing order inside one listed session (C01):

1. corporate actions: splits, then dividends (D112: a same-day dividend is paid on the
   post-split count), then terminal events;
2. execution, if the session is the next listed one after a decision date (v1.3: or the retry of
   an unfilled flat exit, C28);
3. close: marks, borrow, equity, period return, ledger identity.

v1.3 (conventions C24-C28, decisions D69, D71-D74): a segmented scenario runs through the same
continuous account (C26). The segment overlay (C27) is recorded during the run and attached after
it (:meth:`_Simulation._finalise_segments`): per-close ``segment_series``, the segment records and
the account continuity. An unsegmented scenario takes none of these paths and its events are
byte-identical to v1.2.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Generic, TypeVar

from aiquant.engine.errors import (
    TerminatedWithoutEventError,
    UnsupportedCode,
    UnsupportedScenarioError,
)
from aiquant.engine.ledger import check_equity_balance, check_ledger_identity
from aiquant.engine.numeric import (
    Arithmetic,
    CheckedDecimal,
    DecimalArithmetic,
    ExactArithmetic,
    N,
    RunMetadata,
)
from aiquant.engine.scenario import (
    COST_SCENARIO_LABEL,
    FLAT_SEGMENT_TAG,
    PORTFOLIO_GROSS_EXPOSURE,
    RECORDED_INERT_ZERO_POSITION,
    Dividend,
    FlatWindow,
    RecoveryScenario,
    Scenario,
    SegmentPlan,
    Session,
    Split,
    TerminalEvent,
    flat_window_of,
    flat_windows,
    result_labels,
    target_gross_net,
)

Event = dict[str, Any]
_T = TypeVar("_T")

#: Printed in the U1 message so that the cause and the remedy are explicit (review item M5, D22).
NEGATIVE_CASH_HINT = (
    "orders are sized from pre-trade equity without the costs (C03), so a fully invested target "
    "plus costs (or a short debit) can need more cash than exists; declare a cash buffer "
    "explicitly (target weights summing to less than 1) instead of relying on leverage or margin"
)


@dataclass(frozen=True)
class SimulationResult:
    """Output of :func:`simulate`: the labelled, ordered event log of one scenario.

    ``labels`` is computed by the engine from the realised holdings (C17, D19), not copied from
    the input. ``metadata`` is the "checked precision" record of the run (D21).
    """

    scenario: str
    labels: tuple[str, ...]
    events: tuple[Event, ...]
    metadata: RunMetadata
    #: v1.3 (C27 rule 4): one record per segment; empty for an unsegmented scenario.
    segments: tuple[Event, ...] = ()
    #: v1.3: ``{first_segment_start_equity, final_equity, account_return_from_equities,
    #: account_return_from_segment_chain}``; ``None`` for an unsegmented scenario.
    account_continuity: Event | None = None
    #: D123(a): one record per corporate action applied inside a flat segment's window with the
    #: disposition the engines gave it. The name is the fixture author's PROPOSED default (D123(a),
    #: user review pending); the RECORDED event in ``events`` is the asserted part. Separate from
    #: the event stream so that the frozen v1.3 fixtures (15, 15b, 18) keep their exact shape.
    corporate_action_dispositions: tuple[Event, ...] = ()


@dataclass
class _Unresolved(Generic[N]):
    """The single position held under an UNRESOLVED_TERMINAL status (C12)."""

    asset: str
    effective_date: str
    shares: N
    last_valid_price: N
    scenarios: tuple[RecoveryScenario, ...]
    previous_equity: dict[str, N] = field(default_factory=dict)


@dataclass(frozen=True)
class _ExecutionOrder:
    """What one execution executes: a decision's target or the retry of a flat exit (C28)."""

    weights: Mapping[str, Fraction]
    decision_date: str
    kind: str  # "decision" or "retry"
    tag: str | None  # segment tag of the target (None in an unsegmented run)
    retry_of: str | None


@dataclass(frozen=True)
class _PendingRetry:
    """An incomplete flat exit waiting for the next listed open (C28 item 3, D72)."""

    weights: Mapping[str, Fraction]
    decision_date: str
    tag: str
    attempt_session: str


@dataclass
class _ExecutionRecord:
    """An execution event with what the D72 reporting group needs (B30)."""

    event: Event
    kind: str
    is_flat: bool
    blocked_assets: list[str]


@dataclass
class _SessionRecord(Generic[N]):
    """Per-session numbers of the segment overlay (C27), kept in the run's number type."""

    session: str
    previous_equity: N
    pre_equity: N | None
    close_equity: N
    costs: N
    borrow: N
    executed_segment: int | None
    short_held: bool
    close_event: Event


@dataclass
class _SegmentState(Generic[N]):
    """Accumulator of one segment during :meth:`_Simulation._finalise_segments`."""

    segment_id: int
    tag: str
    start_equity: N
    opened_at_session: str
    costs: list[N] = field(default_factory=list)
    borrow: list[N] = field(default_factory=list)
    close_sessions: list[str] = field(default_factory=list)
    short_held: bool = False
    labels: tuple[str, ...] = ()
    end_equity: N | None = None


@dataclass(frozen=True)
class _PreTradeMark(Generic[N]):
    """How one asset is valued at the execution open (C06, C10)."""

    valuation_price: N | None
    price_source: str
    stale: bool


def _u23_stale_residual(
    window: FlatWindow,
    asset: str,
    subtype: str,
    day: str,
    shares: str,
) -> UnsupportedScenarioError:
    """U23's still-open half (D123(d)): a corporate action on a position inside a flat period.

    D123 resolves only the zero position (recorded and inert) and the decision-to-fill interior
    case; a position that survives the flat exit keeps raising until its own fixture exists.
    """
    return UnsupportedScenarioError(
        UnsupportedCode.U23_CORPORATE_ACTION_IN_FLAT_SEGMENT,
        f"{subtype} of {asset} on {day} meets a held position ({shares} shares) inside the "
        f"{FLAT_SEGMENT_TAG} segment {window.segment_id} (executed "
        f"{window.execution_session}, ends {window.end_session}); a corporate action on a stale "
        "residual position held in a flat period is unresolved (U23). Resolved by D123: a zero "
        "position (recorded and inert) and a decision-to-fill exit of the same session only",
        day,
    )


def _market_value(shares: N, price: N | None) -> N:
    """``shares x price``; an unpriced asset can only have zero shares and is worth 0 then.

    Zero here means "no position", never "missing price": a non-zero position without a price
    cannot exist (a position is only created by a fill at a quoted open). The returned zero is
    ``shares`` itself, which is a zero of the right number type.
    """
    if shares == 0:
        return shares
    if price is None:
        raise RuntimeError("internal error: non-zero position without a valuation price")
    return shares * price


def _larger(a: N, b: N) -> N:
    return b if b > a else a


class _Simulation(Generic[N]):
    """One run of the reference simulator over one validated scenario."""

    def __init__(
        self,
        scenario: Scenario,
        arithmetic: Arithmetic[N],
        *,
        corporate_action_positions: bool = True,
    ) -> None:
        self.sc = scenario
        self.ar: Arithmetic[N] = arithmetic
        #: Attach the whole-book ``positions`` snapshot to corporate-action events (the fixture
        #: contract). Off, a corporate-action event carries no per-asset payload at all: see
        #: :func:`simulate`.
        self.corporate_action_positions = corporate_action_positions
        self.zero: N = arithmetic.zero
        self.ids = scenario.asset_ids
        self.cost_rate: N = arithmetic.convert(scenario.cost_rate.total)
        self.borrow_rate: N = arithmetic.convert(scenario.borrow_rate_daily)
        self.exec_targets = scenario.execution_targets()
        self.events: list[Event] = []

        starting_cash = arithmetic.convert(scenario.starting_cash)
        self.cash: N = starting_cash
        self.shares: dict[str, N] = dict.fromkeys(self.ids, self.zero)
        #: Valuation reference V_i: last valid close on the current split basis (C02, C09, C10).
        self.price: dict[str, N | None] = dict.fromkeys(self.ids)
        self.last_valid_session: dict[str, str | None] = dict.fromkeys(self.ids)
        #: Equity at the previous close; ``None`` after an unresolved terminal event (C12).
        self.prev_equity: N | None = starting_cash
        self.unresolved: _Unresolved[N] | None = None
        #: True once some close of the run held a short position (C17 label rule, D19).
        self.short_held_at_close = False

        # Per-session accumulators for the ledger identity (C19), reset at each session start.
        self.session_dividends: N = self.zero
        self.session_costs: N = self.zero
        self.session_pnl: dict[str, N] = {}
        self.session_executed = False
        self.session_open: dict[str, N] = {}
        # Checked precision: inexact operations of this and of the previous session bound the
        # rounding noise a residual may contain (zero in exact mode, so the checks stay exact).
        self.inexact_at_session_start = arithmetic.inexact_count()
        self.inexact_previous_session = 0
        self.session_scale: N = self.zero

        # v1.3 segment overlay and flat-exit retry (segmented runs only; empty otherwise)
        self.plan: SegmentPlan | None = scenario.segment_plan() if scenario.segmented else None
        self.pending_retry: _PendingRetry | None = None
        self.executions: list[_ExecutionRecord] = []
        self.records: list[_SessionRecord[N]] = []
        self.session_pre_equity: N | None = None
        self.session_segment: int | None = None

        # U23 (D123): the flat windows, the disposition record of the inert zero-position actions
        # and the actions of this session that meet a HELD position at a flat segment's execution
        # session (checked again after the exit fill: only a same-session exit to zero is the
        # resolved interior case).
        self.flat_windows = flat_windows(scenario)
        self.corporate_action_dispositions: list[Event] = []
        self.pending_flat_actions: list[tuple[FlatWindow, str, str]] = []

    # ------------------------------------------------------------------ number helpers

    def _n(self, value: Fraction) -> N:
        return self.ar.convert(value)

    def _px(self, value: Fraction | None) -> N | None:
        return None if value is None else self.ar.convert(value)

    def _note_scale(self, *values: N) -> None:
        """Remember the largest magnitude of the session (the scale of the rounding budget)."""
        for value in values:
            self.session_scale = _larger(self.session_scale, abs(value))

    def _budget(self) -> N:
        """Residual explained by the rounding of this and the previous session (0 when exact)."""
        count = (self.ar.inexact_count() - self.inexact_at_session_start) + (
            self.inexact_previous_session
        )
        return self.ar.budget(self.session_scale, count)

    # ------------------------------------------------------------------ helpers

    def _live_ids(self) -> tuple[str, ...]:
        """Assets with a headline position: everything except an unresolved terminal asset."""
        if self.unresolved is None:
            return self.ids
        return tuple(a for a in self.ids if a != self.unresolved.asset)

    def _emit(self, event_type: str, **fields: Any) -> Event:
        event: Event = {"seq": len(self.events), "type": event_type, **fields}
        self.events.append(event)
        return event

    def _require_cash(self, session: str, where: str) -> None:
        """U1: behaviour with negative cash (leverage, margin, financing) is unspecified."""
        if self.cash < -self._budget():
            raise UnsupportedScenarioError(
                UnsupportedCode.U1_NEGATIVE_CASH,
                f"cash {self.cash} is negative {where} on {session}; leverage, margin and "
                f"financing are not specified (U1). Cause: {NEGATIVE_CASH_HINT}",
                session,
            )

    def _snapshot(self, ids: tuple[str, ...]) -> dict[str, Event]:
        """Positions valued at the prior marks (the valuation reference prices), C01."""
        return {
            a: {
                "shares": self.shares[a],
                "valuation_price": self.price[a],
                "market_value": _market_value(self.shares[a], self.price[a]),
            }
            for a in ids
        }

    def _snapshot_fields(
        self, key: str = "positions", ids: tuple[str, ...] | None = None
    ) -> dict[str, Event]:
        """The whole-book snapshot of a corporate-action event, as the field to splat in.

        Empty under ``simulate(..., corporate_action_positions=False)``: the key is then ABSENT,
        never an empty book, so a reader that wants the snapshot fails loudly instead of reading a
        fabricated all-zero account. See :func:`simulate` for why a real run turns it off.

        The snapshot is still COMPUTED and dropped when the payload is omitted: it values every
        asset at the marks (C01), that arithmetic is counted in the run's "checked precision"
        record (D21, ``result.metadata.operations`` / ``inexact_operations``), and the ledger
        identity's rounding budget is derived from the same counters (``budget``). Dropping the
        payload must not move a single published number, so only the STORAGE is skipped.
        """
        snapshot = self._snapshot(self.ids if ids is None else ids)
        if not self.corporate_action_positions:
            return {}
        return {key: snapshot}

    def _equity_at_marks(self) -> N:
        return self.cash + sum(
            (_market_value(self.shares[a], self.price[a]) for a in self._live_ids()), self.zero
        )

    # ------------------------------------------------------------------ run

    def run(self) -> SimulationResult:
        """Process every listed session in order and return the event log."""
        self._emit(
            "initial",
            cash=self.cash,
            positions={a: {"shares": self.zero} for a in self.ids},
            equity=self.cash,
        )
        for session in self.sc.sessions:
            self._reject_unevidenced_termination(session)
            target = self.exec_targets.get(session.date)
            if target is not None and self.pending_retry is not None:
                raise self._pending_retry_error(
                    UnsupportedCode.U26_NEW_DECISION_AT_PENDING_RETRY,
                    session.date,
                    f"the decision of {target.decision_date} executes at the open of "
                    f"{session.date}, which is also the retry open of the unfilled flat exit "
                    f"of {self.pending_retry.attempt_session}; which target governs is "
                    "undecided",
                )
            self._start_session()
            self._corporate_actions(session)
            if target is not None:
                self._execute(
                    session,
                    _ExecutionOrder(
                        target.weights,
                        self.sc.decision_date_of(session.date),
                        "decision",
                        target.segment,
                        None,
                    ),
                )
            elif self.pending_retry is not None:
                pending = self.pending_retry
                self._execute(
                    session,
                    _ExecutionOrder(
                        pending.weights,
                        pending.decision_date,
                        "retry",
                        pending.tag,
                        pending.attempt_session,
                    ),
                )
            self._check_flat_actions(session.date)
            self._close(session)
        segments: tuple[Event, ...] = ()
        continuity: Event | None = None
        if self.plan is not None:
            segments, continuity = self._finalise_segments(self.plan)
        events = tuple(self.ar.unwrap(list(self.events)))
        return SimulationResult(
            self.sc.name,
            result_labels(self.sc, short_held_at_close=self.short_held_at_close),
            events,
            self.ar.metadata(),
            tuple(self.ar.unwrap(list(segments))),
            None if continuity is None else self.ar.unwrap(continuity),
            tuple(self.ar.unwrap(list(self.corporate_action_dispositions))),
        )

    def _reject_unevidenced_termination(self, session: Session) -> None:
        """C23 (held case): a terminated quote, a non-zero position at the previous close and no
        terminal event with ``effective_date <= session`` reject the whole run. The targeted case
        is rejected when the scenario is loaded."""
        for asset in self.ids:
            if (
                session.quotes[asset].missing_reason == "terminated"
                and self.shares[asset] != 0
                and not self.sc.has_terminal_event_by(asset, session.date)
            ):
                raise TerminatedWithoutEventError(asset, session.date, "held")

    def _start_session(self) -> None:
        self.session_dividends = self.zero
        self.session_costs = self.zero
        self.session_pnl = dict.fromkeys(self.ids, self.zero)
        self.session_executed = False
        self.session_open = {}
        self.session_pre_equity = None
        self.session_segment = None
        # U23 (D123(b)): the flat-window actions of THIS session that met a held position, to be
        # re-checked once the session's exit fill has run.
        self.pending_flat_actions = []
        now = self.ar.inexact_count()
        self.inexact_previous_session = now - self.inexact_at_session_start
        self.inexact_at_session_start = now
        self.session_scale = self.zero

    # ------------------------------------------------------------------ step 1: corporate actions

    def _corporate_actions(self, session: Session) -> None:
        """C01 step 1: splits, then dividends, then terminal events, each in input order.

        The split-first order is load-bearing for a same-day split and dividend (U5, resolved by
        controller decision D112, conventions v1.4): the split restates the share count and the
        valuation price, and the dividend then pays per POST-SPLIT share on the post-split count at
        the vendor's post-split amount (D45, D56; fixture 19).
        """
        for split in self.sc.splits:
            if split.effective_date == session.date:
                self._apply_split(session.date, split)
        for dividend in self.sc.dividends:
            if dividend.ex_date == session.date:
                self._apply_dividend(session.date, dividend)
        for terminal in self.sc.terminal_events:
            if terminal.effective_date == session.date:
                if terminal.proceeds_per_share is None:
                    self._apply_terminal_unresolved(session.date, terminal)
                else:
                    self._apply_terminal_resolved(session.date, terminal)

    def _apply_split(self, day: str, split: Split) -> None:
        """C09: shares x ratio, valuation reference price / ratio, equity unchanged."""
        asset = split.asset
        ratio = self._n(split.ratio)
        shares_before = self.shares[asset]
        price_before = self.price[asset]
        shares_after = shares_before * ratio
        price_after = None if price_before is None else price_before / ratio
        self.shares[asset] = shares_after
        self.price[asset] = price_after
        equity = self._equity_at_marks()
        previous = _required(
            self.prev_equity, "previous equity (a split cannot follow an unresolved event)"
        )
        event = self._emit(
            "corporate_action",
            subtype="split",
            session=day,
            asset=asset,
            ratio_new_shares_per_old=ratio,
            shares_before=shares_before,
            shares_after=shares_after,
            valuation_price_before=price_before,
            valuation_price_after=price_after,
            **self._snapshot_fields(),
            cash=self.cash,
            equity=equity,
            equity_change_vs_prior_close=equity - previous,
        )
        # D123(a): at a zero position a split is still RECORDED (SCHEMA.md 4.2, fixtures 04/05),
        # moves no account quantity and still reports the mark rebase (C09 sets V / ratio above).
        self._flat_window_action(event, day, asset, "split", shares_before)

    def _apply_dividend(self, day: str, dividend: Dividend) -> None:
        """C07: ex-date credit on the shares held at the previous close; shorts pay.

        On a same-day split the shares read here are already post-split (splits run first, D112),
        so the dividend is paid per post-split share on the post-split count.
        """
        asset = dividend.asset
        amount = self._n(dividend.amount_per_share)
        entitled = self.shares[asset]
        cash_flow = entitled * amount
        cash_before = self.cash
        self.cash += cash_flow
        self.session_dividends += cash_flow
        self._note_scale(self.cash, cash_before)
        self._require_cash(day, "after a dividend debit")
        event = self._emit(
            "corporate_action",
            subtype="dividend",
            session=day,
            asset=asset,
            amount_per_share=amount,
            entitled_shares=entitled,
            cash_flow=cash_flow,
            cash_before=cash_before,
            cash_after=self.cash,
            **self._snapshot_fields(),
            equity_at_prior_marks=self._equity_at_marks(),
        )
        # D123(a): a zero entitlement is a genuine exact zero (C07(c)), recorded, never skipped
        # (SCHEMA.md 4.2), and no [G p.7] reason code attaches to it (C26 states the same for a
        # flat close's zero return).
        self._flat_window_action(event, day, asset, "dividend", entitled)

    def _flat_window_action(
        self, event: Event, day: str, asset: str, subtype: str, shares: N
    ) -> None:
        """U23 (D123): the disposition of a dividend or split inside a flat segment's window.

        ``shares`` is the position the event acts on (the previous close for a split, the
        entitlement for a dividend). Three cases, exactly as ratified:

        * **zero position** - the event stays RECORDED (above), the ledger rules C07/C09 give
          exact zeros and the account series is unchanged (D123(a), fixture 19): the disposition
          ``recorded_inert_zero_position`` is recorded and nothing raises;
        * **held position at the flat segment's execution session** - the decision-to-fill
          interior case (D123(b), fixture 19b): the action applies in full and the effects land in
          the OLD segment's ``prior_close_to_open`` leg; the run continues ONLY if the same
          session's exit fill takes the position to zero, checked in :meth:`_check_flat_actions`;
        * **held position anywhere else in the window** - the stale-residual half (D123(d)), still
          unresolved: it raises, and the run publishes no partial series.
        """
        window = flat_window_of(self.flat_windows, day)
        if window is None:
            return
        if shares == self.zero:
            self.corporate_action_dispositions.append(
                {
                    "seq": int(event["seq"]),
                    "session": day,
                    "asset": asset,
                    "subtype": subtype,
                    "segment_id": window.segment_id,
                    "disposition": RECORDED_INERT_ZERO_POSITION,
                }
            )
            return
        if day != window.execution_session:
            raise _u23_stale_residual(window, asset, subtype, day, str(shares))
        self.pending_flat_actions.append((window, asset, subtype))

    def _check_flat_actions(self, day: str) -> None:
        """After the session's execution: the held flat-window actions must be flat by the close.

        D123(b) resolves the decision-to-fill interior case only: a position that the same
        session's exit leaves non-zero is the stale-residual half and raises (D123(d)).
        """
        pending, self.pending_flat_actions = self.pending_flat_actions, []
        for window, asset, subtype in pending:
            if self.shares[asset] != self.zero:
                raise _u23_stale_residual(window, asset, subtype, day, str(self.shares[asset]))

    def _apply_terminal_resolved(self, day: str, terminal: TerminalEvent) -> None:
        """C11: close the position at the documented proceeds, cash at session start, no cost."""
        asset = terminal.asset
        proceeds_per_share = self._n(
            _required(terminal.proceeds_per_share, "proceeds of a resolved terminal event")
        )
        last_valid_price = self.price[asset]
        shares_before = self.shares[asset]
        # U23 (D123): a RESOLVED terminal event inside a flat window is resolved only at a ZERO
        # position (D123(a): C11 proceeds = 0 x proceeds_per_share = 0, no share move, no cash
        # move - a genuine zero, no [G p.7] reason code). A HELD position there is not fixtured -
        # neither the interior case (19/19b read a dividend and a split) nor the stale-residual
        # half (D123(d)) - so it raises before anything moves.
        window = flat_window_of(self.flat_windows, day)
        if window is not None and shares_before != self.zero:
            raise _u23_stale_residual(window, asset, "terminal event", day, str(shares_before))
        proceeds = shares_before * proceeds_per_share
        realized = (
            self.zero
            if shares_before == 0
            else shares_before * (proceeds_per_share - _require_price(last_valid_price, asset))
        )
        self.cash += proceeds
        self.shares[asset] = self.zero
        self.price[asset] = None  # the event closes the position: nothing left to value (B5)
        self.session_pnl[asset] += realized
        self._note_scale(self.cash, proceeds)
        self._require_cash(day, "after terminal proceeds")
        event = self._emit(
            "corporate_action",
            subtype="terminal_resolved",
            session=day,
            asset=asset,
            reason_code="terminated",
            proceeds_per_share=proceeds_per_share,
            last_valid_price=last_valid_price,
            shares_before=shares_before,
            shares_after=self.zero,
            proceeds=proceeds,
            realized_pnl_vs_last_valid_price=realized,
            cash_after=self.cash,
            **self._snapshot_fields(),
            equity=self._equity_at_marks(),
        )
        # D123(a): the zero-position event is RECORDED (SCHEMA.md 4.2, fixtures 04/05) and inert.
        if window is not None:
            self.corporate_action_dispositions.append(
                {
                    "seq": int(event["seq"]),
                    "session": day,
                    "asset": asset,
                    "subtype": "terminal_resolved",
                    "segment_id": window.segment_id,
                    "disposition": RECORDED_INERT_ZERO_POSITION,
                }
            )

    def _apply_terminal_unresolved(self, day: str, terminal: TerminalEvent) -> None:
        """C12: retain the position, credit nothing, report recovery scenarios."""
        asset = terminal.asset
        shares = self.shares[asset]
        if shares < 0:
            raise UnsupportedScenarioError(
                UnsupportedCode.U4_UNRESOLVED_SHORT_POSITION,
                f"{asset} is held short ({shares}) at an unresolved terminal event; the "
                "scenario conventions cover long positions only (builder decision B8)",
                day,
            )
        last_valid_price = self.price[asset]
        if last_valid_price is None:
            if shares != 0:
                raise RuntimeError("internal error: non-zero position without a price")
            last_valid_price = self.zero
        previous_equity = _required(self.prev_equity, "previous equity")
        self.unresolved = _Unresolved(
            asset=asset,
            effective_date=day,
            shares=shares,
            last_valid_price=last_valid_price,
            scenarios=terminal.recovery_scenarios,
            previous_equity=dict.fromkeys(
                (s.key for s in terminal.recovery_scenarios), previous_equity
            ),
        )
        others = self._live_ids()
        other_mv = sum((_market_value(self.shares[a], self.price[a]) for a in others), self.zero)
        scenarios: dict[str, Event] = {}
        for rec in terminal.recovery_scenarios:
            fraction = self._n(rec.fraction)
            value = shares * fraction * last_valid_price
            scenarios[rec.key] = {
                "recovery_fraction": fraction,
                "position_value": value,
                "realized_pnl_vs_last_valid_price": shares
                * (fraction * last_valid_price - last_valid_price),
                "equity_at_prior_marks": self.cash + other_mv + value,
            }
        self._emit(
            "corporate_action",
            subtype="terminal_unresolved",
            session=day,
            asset=asset,
            reason_code="terminated",
            status="UNRESOLVED_TERMINAL",
            proceeds_per_share=None,
            last_valid_price=last_valid_price,
            shares_retained=shares,
            unresolved_exposure_at_last_valid_price=shares * last_valid_price,
            cash=self.cash,
            **self._snapshot_fields("other_positions", others),
            scenarios=scenarios,
        )
        self.prev_equity = None  # no single headline equity from here on (C12)

    # ------------------------------------------------------------------ step 2: execution

    def _execute(self, session: Session, exec_order: _ExecutionOrder) -> None:
        """C01 step 2: mark at the open, size from E_pre, fill at the open, charge costs.

        ``exec_order`` is a decision's target, or (C28) the flat weights of an unfilled flat exit
        being retried; both run through exactly the same steps.
        """
        day = session.date
        decision_date = exec_order.decision_date
        live = self._live_ids()
        opens: dict[str, N | None] = {a: self._px(session.quotes[a].open) for a in live}

        # Pre-trade valuation at the open, or at the last valid close if there is no quote (C10).
        marks: dict[str, _PreTradeMark[N]] = {}
        for a in live:
            open_px = opens[a]
            if open_px is not None:
                marks[a] = _PreTradeMark(open_px, "open", False)
            else:
                marks[a] = _PreTradeMark(
                    self.price[a], "last_valid_close_stale", self.shares[a] != 0
                )
        pre_mv = {a: _market_value(self.shares[a], marks[a].valuation_price) for a in live}
        pre_equity = self.cash + sum(pre_mv.values(), self.zero)
        if pre_equity <= 0:
            raise UnsupportedScenarioError(
                UnsupportedCode.U1_NON_POSITIVE_EQUITY,
                f"pre-trade equity {pre_equity} is not positive on {day}; target sizing "
                "(weights of E_pre) is undefined (U1)",
                day,
            )
        pre_weight = {a: pre_mv[a] / pre_equity for a in live}
        self._note_scale(pre_equity, self.cash, *pre_mv.values())

        # P&L from the prior mark to the open on the shares held before trading (C19).
        for a in live:
            open_px = opens[a]
            if open_px is not None and self.shares[a] != 0:
                self.session_pnl[a] += self.shares[a] * (open_px - _require_price(self.price[a], a))

        # Orders: every order is sized from the same E_pre, nothing is renormalised (C03, C13).
        orders: dict[str, Event] = {}
        deltas: dict[str, N] = {}
        signed_notional: dict[str, N] = {}
        weights = {
            a: self._n(exec_order.weights[a]) if a in exec_order.weights else self.zero
            for a in live
        }
        for a in live:
            quote = session.quotes[a]
            open_px = opens[a]
            weight = weights[a]
            target_notional = weight * pre_equity
            order: Event = {"target_weight": weight, "target_notional": target_notional}
            if open_px is not None:
                target_shares = target_notional / open_px
                intended = target_shares - self.shares[a]
                override = self.sc.unfilled_override(day, a)
                if intended == 0:
                    status, reason, filled = "no_order", None, self.zero
                elif override is not None:
                    status, reason, filled = "unfilled", override.reason_code, self.zero
                else:
                    status, reason, filled = "filled", None, intended
                order.update(
                    target_shares=target_shares,
                    intended_shares_delta=intended,
                    fill_price=open_px,
                    fill_status=status,
                    reason_code=reason,
                    filled_shares_delta=filled,
                    filled_signed_notional=filled * open_px,
                )
                signed_notional[a] = filled * open_px
            else:
                # No quote: no trade is possible (C10 item 3). An order is blocked only if one
                # would be needed, i.e. the target differs from the carried market value.
                needed = target_notional != pre_mv[a]
                order.update(
                    target_shares=None,
                    intended_shares_delta=None,
                    fill_price=None,
                    fill_status="blocked" if needed else "no_order",
                    reason_code=quote.missing_reason if needed else None,
                    filled_shares_delta=self.zero,
                    filled_signed_notional=self.zero,
                )
                signed_notional[a] = self.zero
            deltas[a] = order["filled_shares_delta"]
            orders[a] = order

        traded_notional = sum((abs(v) for v in signed_notional.values()), self.zero)
        costs = self.cost_rate * traded_notional
        turnover_intended = sum((abs(weights[a] - pre_weight[a]) for a in live), self.zero)
        self._note_scale(traded_notional)

        pre_trade = {
            "cash": self.cash,
            "positions": {
                a: {
                    "shares": self.shares[a],
                    "market_value": pre_mv[a],
                    "weight": pre_weight[a],
                    "valuation_price": marks[a].valuation_price,
                    "price_source": marks[a].price_source,
                    "stale": marks[a].stale,
                }
                for a in live
            },
            "cash_weight": self.cash / pre_equity,
            "equity": pre_equity,
        }

        # Fills at the open; buying or selling exchanges cash for shares at the same price.
        self.cash = self.cash - sum(signed_notional.values(), self.zero) - costs
        for a in live:
            self.shares[a] += deltas[a]
        self.session_costs += costs
        self.session_executed = True
        for a in live:
            open_px = opens[a]
            if open_px is not None:
                self.session_open[a] = open_px
        self._require_cash(day, "after execution")

        post_mv = {a: _market_value(self.shares[a], marks[a].valuation_price) for a in live}
        post_equity = self.cash + sum(post_mv.values(), self.zero)
        # C19: every post-trade equity equals pre-trade equity minus costs (a real cross-check:
        # cash was updated from the fills, equity from shares and prices).
        check_equity_balance(
            context=f"{day} post-trade",
            equity=pre_equity - costs,
            cash=self.cash,
            market_value_sum=sum(post_mv.values(), self.zero),
            tolerance=self._budget(),
        )
        extra: Event = {}
        if self.plan is not None:
            extra = self._segment_execution_fields(exec_order)
        if exec_order.kind == "retry":
            extra["retry_of_execution_session"] = exec_order.retry_of
        event = self._emit(
            "execution",
            session=day,
            decision_date=decision_date,
            decision_info_cutoff=f"close of {decision_date}",
            pre_trade=pre_trade,
            orders=orders,
            traded_notional=traded_notional,
            turnover_realized=traded_notional / pre_equity,
            turnover_intended=turnover_intended,
            costs=costs,
            post_trade={
                "cash": self.cash,
                "positions": {
                    a: {"shares": self.shares[a], "market_value": post_mv[a]} for a in live
                },
                "equity": post_equity,
            },
            **extra,
        )
        if self.plan is not None:
            self.session_pre_equity = pre_equity
            self.session_segment = self.plan.segment_id_by_decision_date[decision_date]
            self._after_segmented_execution(session, exec_order, event, orders)

    # ------------------------------------------------------------------ v1.3: segments and retry

    def _segment_execution_fields(self, order: _ExecutionOrder) -> Event:
        """C25 / SCHEMA 9.2: the tag of the executed target and its exposure check (exact)."""
        tag = _required(order.tag, "segment tag of an executed target")
        gross, net = target_gross_net(order.weights)
        required = PORTFOLIO_GROSS_EXPOSURE.get(tag)
        return {
            "segment_tag_of_target": tag,
            "target_exposure_check": {
                "tag": tag,
                "required_gross": None if required is None else self._n(required),
                "required_net": self.zero,
                "target_gross": self._n(gross),
                "target_net": self._n(net),
            },
        }

    def _pending_retry_error(
        self, code: UnsupportedCode, session: str, message: str
    ) -> UnsupportedScenarioError:
        return UnsupportedScenarioError(code, f"{message} (U26, D74)", session)

    def _after_segmented_execution(
        self, session: Session, order: _ExecutionOrder, event: Event, orders: dict[str, Event]
    ) -> None:
        """C28 / D72 / D74: after a flat target executed, decide complete, retry or raise."""
        day = session.date
        blocked = sorted(
            a for a, o in orders.items() if o["fill_status"] in ("blocked", "unfilled")
        )
        unfilled = sorted(a for a, o in orders.items() if o["fill_status"] == "unfilled")
        is_flat = order.tag == FLAT_SEGMENT_TAG
        self.executions.append(_ExecutionRecord(event, order.kind, is_flat, blocked))
        if order.kind == "retry":
            self.pending_retry = None
        if not is_flat or not blocked:
            return
        if unfilled:
            raise self._pending_retry_error(
                UnsupportedCode.U26_RETRY_AFTER_UNFILLED_OVERRIDE,
                day,
                f"the flat exit executed on {day} leaves {unfilled} unfilled by an input "
                "fill override; retrying after an override is undecided",
            )
        if order.kind == "retry":
            raise self._pending_retry_error(
                UnsupportedCode.U26_EXIT_STILL_BLOCKED_AT_RETRY,
                day,
                f"{blocked} are still blocked at the retry open of {day} (the exit of "
                f"{order.retry_of} was retried once); repeated retries are undecided",
            )
        dates = self.sc.session_dates
        position = dates.index(day)
        if position + 1 >= len(dates):
            raise self._pending_retry_error(
                UnsupportedCode.U26_STALE_UNTIL_END_OF_SAMPLE,
                day,
                f"the flat exit executed on {day} leaves {blocked} blocked and there is no later "
                "listed session: the position stays stale until the end of the sample, which is "
                "undecided",
            )
        self.pending_retry = _PendingRetry(
            order.weights,
            order.decision_date,
            _required(order.tag, "tag of a flat exit"),
            day,
        )

    # ------------------------------------------------------------------ step 3: close

    def _close(self, session: Session) -> None:
        """C01 step 3: close marks, borrow accrual, equity, period return, ledger identity."""
        day = session.date
        live = self._live_ids()
        positions: dict[str, Event] = {}
        price_used: dict[str, N | None] = {}
        market_value: dict[str, N] = {}
        for a in live:
            quote = session.quotes[a]
            close_px = self._px(quote.close)
            shares = self.shares[a]
            if close_px is not None:
                if shares != 0:
                    # Price P&L from the open (after a fill) or from the prior mark (C19).
                    base = self.session_open[a] if self.session_executed else self.price[a]
                    self.session_pnl[a] += shares * (close_px - _require_price(base, a))
                self.price[a] = close_px
                self.last_valid_session[a] = day
                used: N | None = close_px
                stale = False
            else:
                used = self.price[a]  # carried at the last valid close, never 0 (C10, C22)
                stale = shares != 0
            price_used[a] = used
            market_value[a] = _market_value(shares, used)
            position: Event = {
                "shares": shares,
                "close_price": close_px,
                "price_used": used,
                "stale": stale,
                "market_value": market_value[a],
            }
            if quote.close is None:
                position["missing_reason"] = quote.missing_reason
                position["last_valid_session"] = self.last_valid_session[a]
            positions[a] = position

        # C17 label rule (D19): realised holdings at this close, stale shorts included.
        short_now = any(self.shares[a] < 0 for a in live)
        if short_now:
            self.short_held_at_close = True
        short_notional = sum(
            (
                -self.shares[a] * _require_price(price_used[a], a)
                for a in live
                if self.shares[a] < 0
            ),
            self.zero,
        )
        borrow = self.borrow_rate * short_notional
        self.cash -= borrow
        mv_sum = sum(market_value.values(), self.zero)
        gross = sum((abs(v) for v in market_value.values()), self.zero)
        self._note_scale(self.cash, gross, short_notional)
        self._require_cash(day, "after the borrow accrual")
        live_pnl = sum((self.session_pnl[a] for a in live), self.zero)

        common: Event = {
            "session": day,
            "positions": positions,
            "short_notional": short_notional,
            "borrow_accrual": borrow,
            "cash": self.cash,
        }
        if self.unresolved is None:
            previous = _required(self.prev_equity, "previous equity")
            equity = self.cash + mv_sum
            _require_positive_divisor(previous, day)
            self._note_scale(equity, previous)
            residual = check_ledger_identity(
                context=day,
                equity_change=equity - previous,
                dividends=self.session_dividends,
                costs=self.session_costs,
                borrow=borrow,
                price_pnl=live_pnl,
                tolerance=self._budget(),
            )
            close_event = self._emit(
                "close",
                **common,
                previous_equity=previous,
                equity=equity,
                period_return=equity / previous - 1,
                ledger_identity={
                    "equity_change": equity - previous,
                    "dividends": self.session_dividends,
                    "costs": self.session_costs,
                    "borrow": borrow,
                    "price_pnl": live_pnl,
                    "price_pnl_by_asset": {a: self.session_pnl[a] for a in self.ids},
                    "residual": residual,
                },
            )
            self.prev_equity = equity
            if self.plan is not None:
                self.records.append(
                    _SessionRecord(
                        day,
                        previous,
                        self.session_pre_equity,
                        equity,
                        self.session_costs,
                        borrow,
                        self.session_segment,
                        short_now,
                        close_event,
                    )
                )
        else:
            self._emit(
                "close",
                **common,
                status="UNRESOLVED_TERMINAL",
                equity=None,
                equity_missing_reason="terminated",
                scenarios=self._close_scenarios(day, mv_sum, live_pnl, borrow),
            )

    # ------------------------------------------------------------------ v1.3: segment overlay

    def _finalise_segments(self, plan: SegmentPlan) -> tuple[tuple[Event, ...], Event]:
        """C27: legs, segment series, segment records and account continuity (B30, B31, B34).

        The overlay is attached after the run because the labels of an observation are the FINAL
        labels of its segment (C27 rule 7, SCHEMA 9.2).
        """
        records = self.records
        provenance_declared = self.sc.borrow_data_provenance is not None
        states: dict[int, _SegmentState[N]] = {}
        order: list[int] = []
        owners: list[tuple[int | None, int | None]] = []
        owner: int | None = None
        for rec in records:
            owner_before = owner
            if rec.executed_segment is not None:
                sid = rec.executed_segment
                if sid not in states:
                    states[sid] = _SegmentState(
                        sid,
                        plan.spec(sid).tag,
                        _required(rec.pre_equity, "pre-trade equity of an opening execution"),
                        rec.session,
                    )
                    order.append(sid)
                states[sid].costs.append(rec.costs)
                owner = sid
            owners.append((owner_before, owner))
            if owner is None:
                continue
            state = states[owner]
            state.close_sessions.append(rec.session)
            state.borrow.append(rec.borrow)
            state.short_held = state.short_held or rec.short_held
        final_equity = records[-1].close_equity
        for k, sid in enumerate(order):
            state = states[sid]
            state.end_equity = (
                states[order[k + 1]].start_equity if k + 1 < len(order) else final_equity
            )
            labelled = [] if plan.spec(sid).is_flat else [state.tag]
            if state.short_held and not provenance_declared:
                labelled.append(COST_SCENARIO_LABEL)
            state.labels = tuple(sorted(labelled))

        for rec, (owner_before, owner_now) in zip(records, owners, strict=True):
            self._attach_series(rec, owner_before, owner_now, states)
        segments, continuity = self._segment_records(plan, order, states, final_equity)
        if any(x.kind == "retry" for x in self.executions):
            self._attach_flat_exit_group(plan, records, states, segments)
        return segments, continuity

    def _attach_series(
        self,
        rec: _SessionRecord[N],
        owner_before: int | None,
        owner_now: int | None,
        states: dict[int, _SegmentState[N]],
    ) -> None:
        """Put ``segment_series`` (and the unowned pre-open leg) into the close event of ``rec``."""
        event = rec.close_event
        if owner_now is None:
            event["segment_series"] = None
            event["segment_series_reason"] = "pre_first_execution"
            return

        def observation(
            sid: int,
            leg: str,
            start: N,
            end: N,
            costs: N | None = None,
            borrow: N | None = None,
        ) -> Event:
            state = states[sid]
            obs: Event = {
                "segment_id": sid,
                "tag": state.tag,
                "labels": list(state.labels),
                "leg": leg,
                "start_equity": start,
                "end_equity": end,
                "return": end / start - 1,
                "cumulative_return_in_segment": end / state.start_equity - 1,
            }
            if costs is not None and borrow is not None:
                obs["costs_charged_at_open"] = costs
                obs["borrow_accrued_at_close"] = borrow
            return obs

        observations: list[Event] = []
        if rec.pre_equity is not None:
            if owner_before is None:
                event["unowned_pre_open_leg"] = {
                    "reason": "pre_first_execution",
                    "start_equity": rec.previous_equity,
                    "end_equity": rec.pre_equity,
                    "return": rec.pre_equity / rec.previous_equity - 1,
                }
            else:
                observations.append(
                    observation(
                        owner_before, "prior_close_to_open", rec.previous_equity, rec.pre_equity
                    )
                )
            observations.append(
                observation(
                    owner_now,
                    "open_to_close",
                    rec.pre_equity,
                    rec.close_equity,
                    rec.costs,
                    rec.borrow,
                )
            )
        else:
            observations.append(
                observation(
                    owner_now,
                    "prior_close_to_close",
                    rec.previous_equity,
                    rec.close_equity,
                    self.zero,
                    rec.borrow,
                )
            )
        event["segment_series"] = {"observations": observations}

    def _segment_records(
        self,
        plan: SegmentPlan,
        order: list[int],
        states: dict[int, _SegmentState[N]],
        final_equity: N,
    ) -> tuple[tuple[Event, ...], Event]:
        """C27 rule 4 segment records and the account continuity block."""
        out: list[Event] = []
        chain = self.ar.one
        for k, sid in enumerate(order):
            state = states[sid]
            spec = plan.spec(sid)
            end_equity = _required(state.end_equity, "segment end equity")
            ret = end_equity / state.start_equity - 1
            chain = chain * (self.ar.one + ret)
            out.append(
                {
                    "segment_id": sid,
                    "tag": state.tag,
                    "labels": list(state.labels),
                    "opened_by_decision_date": spec.opened_by_decision_date,
                    "opened_at_session_open": state.opened_at_session,
                    "closed_at_open_of_session": (
                        states[order[k + 1]].opened_at_session if k + 1 < len(order) else None
                    ),
                    "close_sessions": list(state.close_sessions),
                    "start_equity": state.start_equity,
                    "end_equity": end_equity,
                    "return": ret,
                    "costs_total": sum(state.costs, self.zero),
                    "borrow_total": sum(state.borrow, self.zero),
                    "short_held_at_a_close": state.short_held,
                }
            )
        first_equity = states[order[0]].start_equity
        continuity: Event = {
            "first_segment_start_equity": first_equity,
            "final_equity": final_equity,
            "account_return_from_equities": final_equity / first_equity - 1,
            "account_return_from_segment_chain": chain - 1,
        }
        return tuple(out), continuity

    def _attach_flat_exit_group(
        self,
        plan: SegmentPlan,
        records: list[_SessionRecord[N]],
        states: dict[int, _SegmentState[N]],
        segments: tuple[Event, ...],
    ) -> None:
        """C28 reporting group, emitted when the run has a retry (B30): flat-exit status of every
        flat execution, the not-fully-flat marker and residual exposure at flat closes."""
        for x in self.executions:
            x.event["execution_kind"] = x.kind
            if x.is_flat:
                x.event["flat_exit"] = {
                    "complete": not x.blocked_assets,
                    "blocked_assets": list(x.blocked_assets),
                    "retry_at_next_session_open": bool(x.blocked_assets),
                }
        flat_ids = {sid for sid in states if plan.spec(sid).is_flat}
        residual_closes: dict[int, list[str]] = {sid: [] for sid in flat_ids}
        for rec in records:
            sid = next((i for i in flat_ids if rec.session in states[i].close_sessions), None)
            if sid is None:
                continue
            held = {
                a: {
                    "shares": p["shares"],
                    "price_used": p["price_used"],
                    "stale": p["stale"],
                    "market_value": p["market_value"],
                }
                for a, p in rec.close_event["positions"].items()
                if p["shares"] != 0
            }
            if not held:
                rec.close_event["flat_period_status"] = {
                    "not_fully_flat": False,
                    "residual_exposure": None,
                }
                continue
            residual_closes[sid].append(rec.session)
            gross = sum((abs(p["market_value"]) for p in held.values()), self.zero)
            net = sum((p["market_value"] for p in held.values()), self.zero)
            rec.close_event["flat_period_status"] = {
                "not_fully_flat": True,
                "residual_exposure": {
                    "positions": held,
                    "gross": gross,
                    "net": net,
                    "gross_over_equity": gross / rec.close_equity,
                    "net_over_equity": net / rec.close_equity,
                },
            }
        for record in segments:
            sid = record["segment_id"]
            if sid in flat_ids:
                record["not_fully_flat"] = bool(residual_closes[sid])
                record["residual_exposure_closes"] = residual_closes[sid]

    def _close_scenarios(self, day: str, live_mv: N, live_pnl: N, borrow: N) -> dict[str, Event]:
        """C12: equity, return and ledger identity per recovery scenario."""
        unresolved = _required(self.unresolved, "unresolved terminal state")
        scenarios: dict[str, Event] = {}
        for rec in unresolved.scenarios:
            fraction = self._n(rec.fraction)
            position_value = unresolved.shares * fraction * unresolved.last_valid_price
            equity = self.cash + live_mv + position_value
            previous = unresolved.previous_equity[rec.key]
            _require_positive_divisor(previous, day)
            self._note_scale(equity, previous, position_value)
            # The realised loss versus the last valid close is booked in the event session.
            event_pnl = (
                unresolved.shares
                * (fraction * unresolved.last_valid_price - unresolved.last_valid_price)
                if day == unresolved.effective_date
                else self.zero
            )
            price_pnl = live_pnl + event_pnl
            residual = check_ledger_identity(
                context=f"{day} {rec.key}",
                equity_change=equity - previous,
                dividends=self.session_dividends,
                costs=self.session_costs,
                borrow=borrow,
                price_pnl=price_pnl,
                tolerance=self._budget(),
            )
            scenarios[rec.key] = {
                "recovery_fraction": fraction,
                "unresolved_position": {
                    unresolved.asset: {"shares": unresolved.shares, "market_value": position_value}
                },
                "equity": equity,
                "previous_equity": previous,
                "period_return": equity / previous - 1,
                "ledger_identity": {
                    "equity_change": equity - previous,
                    "dividends": self.session_dividends,
                    "costs": self.session_costs,
                    "borrow": borrow,
                    "price_pnl": price_pnl,
                    "residual": residual,
                },
            }
            unresolved.previous_equity[rec.key] = equity
        return scenarios


def _required(value: _T | None, what: str) -> _T:
    """Return ``value``; ``None`` is an internal invariant violation, never a data case."""
    if value is None:
        raise RuntimeError(f"internal error: {what} is missing")
    return value


def _require_price(price: N | None, asset: str) -> N:
    if price is None:
        raise RuntimeError(f"internal error: no valuation price for {asset}")
    return price


def _require_positive_divisor(previous_equity: N, day: str) -> None:
    if previous_equity <= 0:
        raise UnsupportedScenarioError(
            UnsupportedCode.U1_NON_POSITIVE_EQUITY,
            f"previous equity {previous_equity} is not positive on {day}; the period return "
            "E/E_prev - 1 is undefined (U1)",
            day,
        )


def simulate(
    scenario: Scenario,
    *,
    precision: str = "exact",
    corporate_action_positions: bool = True,
) -> SimulationResult:
    """Run the reference simulator over a validated scenario.

    Args:
        scenario: Validated scenario (inputs only).
        precision: ``"exact"`` (``Fraction``, default; the oracle) or ``"decimal34"`` (34-digit
            decimals with ``ROUND_HALF_EVEN``; Inexact operations are counted in
            ``result.metadata``). Event values are ``Fraction`` resp. ``Decimal``.
        corporate_action_positions: attach the whole-book ``positions`` snapshot (C01) to the
            corporate-action events -- the default, and the shape the hand fixtures pin.
            ``False`` omits the payload, and only the payload: every corporate-action event stays
            RECORDED with every other field and no rule changes. A real account emits one
            corporate-action event per dividend and per split, so the default costs one O(assets)
            snapshot per event, i.e. O(assets^2) entries per session on a book of ``assets``
            names; the account-level statistics of ``runs.phase2b`` read the CLOSE snapshot only
            (the engine itself reads a close's snapshot back in ``_attach_flat_exit_group``). The
            key is absent, never an empty book, when the payload is omitted.

    Raises:
        ValueError: for an unknown ``precision``.
        TerminatedWithoutEventError: ``TERMINATED_WITHOUT_EVENT``, held case (C23).
        UnsupportedScenarioError: ``U1_*`` (negative cash, non-positive equity),
            ``U4_UNRESOLVED_SHORT_POSITION`` or, in a segmented run (v1.3, D74), one of the four
            ``U26_*`` retry cases, at run time.
        LedgerIdentityError: if the ledger identity fails beyond the rounding budget of the mode
            (an accounting defect).
        decimal.InvalidOperation, decimal.DivisionByZero, decimal.Overflow: ``decimal34`` traps.
    """
    if precision == "exact":
        return _Simulation(
            scenario,
            ExactArithmetic(),
            corporate_action_positions=corporate_action_positions,
        ).run()
    if precision == "decimal34":
        return _Simulation(
            scenario,
            DecimalArithmetic(),
            corporate_action_positions=corporate_action_positions,
        ).run()
    raise ValueError(f"precision must be 'exact' or 'decimal34', got {precision!r}")


__all__ = ["CheckedDecimal", "SimulationResult", "simulate"]
