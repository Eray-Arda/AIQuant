"""Fast path: NumPy float64 implementation of the approved accounting conventions (WP3).

An independent implementation of C01-C19: it shares with the reference simulator only the
validated :class:`~aiquant.engine.scenario.Scenario` (inputs) and the ledger identity check; it
does not import or call ``ref_simulator``. Where the reference writes each step as one scalar
method, this engine holds the whole run as arrays: one row per listed session, one column per
asset, and applies each step to all assets at once (``np.where`` masks instead of branches). The
sessions themselves are sequential by nature (shares and cash are path dependent), so the time
loop remains, but each step is a handful of array operations.

Outputs are float64 ([G p.7]: "Float64 is normally appropriate for returns and statistics"; the
final exact ledger is the reference simulator's). NaN marks a quantity that is genuinely
undefined and is never a stand-in for zero: the headline equity after an unresolved terminal
event, the pre-trade equity of a session without execution, the price of an asset that was never
priced. Agreement with the reference is tested to 1e-10 absolute ([G p.12]) at fixture scale.

Tolerance policy (decisions D20, D51, [G p.12]: "investigate larger production rounding differences
at their actual cash scale"): the engine hard-codes no tolerance. The caller passes a
:class:`~aiquant.engine.ledger.ToleranceSpec` (return scale and cash scale); without one the run
stops with :class:`~aiquant.engine.errors.ToleranceNotSpecifiedError`. Production runs pass
:func:`~aiquant.engine.ledger.production_tolerance` (``1e-10`` return, ``1e-10 x starting equity``
cash); a breach raises :class:`~aiquant.engine.errors.LedgerIdentityError`.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from aiquant.engine.errors import (
    LedgerIdentityError,
    TerminatedWithoutEventError,
    ToleranceNotSpecifiedError,
    UnsupportedCode,
    UnsupportedScenarioError,
)
from aiquant.engine.ledger import ToleranceSpec, check_ledger_identity
from aiquant.engine.scenario import (
    COST_SCENARIO_LABEL,
    FLAT_SEGMENT_TAG,
    RECORDED_INERT_ZERO_POSITION,
    Scenario,
    SegmentPlan,
    flat_window_of,
    flat_windows,
    result_labels,
)

F64 = NDArray[np.float64]
Bool = NDArray[np.bool_]
I64 = NDArray[np.int64]

#: ``VectorResult.execution_kind`` codes.
KIND_NONE, KIND_DECISION, KIND_RETRY = 0, 1, 2


@dataclass(frozen=True)
class VectorSegments:
    """Segment overlay of a segmented run (C27), float64, computed from the engine's own arrays.

    Per-session arrays have one row per listed session. Segment ids are 1-based; ``0`` means "no
    segment" (before the first execution). Per-segment arrays are indexed ``segment_id - 1``.
    """

    # per segment
    tags: tuple[str, ...]
    labels: tuple[tuple[str, ...], ...]
    opened_row: I64  # session row of the opening execution
    closed_row: I64  # session row of the next segment's opening execution, -1 for the last
    close_rows: tuple[I64, ...]  # session rows whose close belongs to the segment
    start_equity: F64
    end_equity: F64
    segment_return: F64
    costs_total: F64
    borrow_total: F64
    short_held: Bool
    not_fully_flat: Bool
    residual_close_rows: tuple[I64, ...]
    # per session: the leg before the open (``prior_close_to_open``) and the main leg
    # (``open_to_close`` after an execution, else ``prior_close_to_close``)
    pre_leg_owner: I64
    unowned_pre_open_leg: Bool
    pre_leg_start: F64
    pre_leg_end: F64
    pre_leg_return: F64
    pre_leg_cumulative: F64
    main_leg_owner: I64
    main_leg_start: F64
    main_leg_end: F64
    main_leg_return: F64
    main_leg_cumulative: F64
    gross_exposure_close: F64  # sum |market value| at the close (USD)
    net_exposure_close: F64
    # account continuity
    account_return_from_equities: float
    account_return_from_segment_chain: float


@dataclass(frozen=True)
class VectorResult:
    """Float64 results of one scenario. Row ``t`` is the t-th listed session, column ``j`` the
    j-th declared asset. See the module docstring for the meaning of NaN."""

    scenario: str
    #: Computed from the realised holdings (C17, D19), not copied from the input.
    labels: tuple[str, ...]
    tolerance: ToleranceSpec
    asset_ids: tuple[str, ...]
    session_dates: tuple[str, ...]
    scenario_keys: tuple[str, ...]
    # per session
    executed: Bool
    cash: F64
    equity: F64
    previous_equity: F64
    period_return: F64
    dividends: F64
    costs: F64
    borrow: F64
    price_pnl: F64
    ledger_residual: F64
    short_notional: F64
    traded_notional: F64
    pretrade_equity: F64
    turnover_realized: F64
    cash_post_trade: F64
    equity_post_trade: F64
    # per session and asset
    shares: F64
    market_value: F64
    price_used: F64
    stale: Bool
    # per recovery scenario and session
    scenario_equity: F64
    scenario_return: F64
    scenario_price_pnl: F64
    scenario_ledger_residual: F64
    # v1.3: ``KIND_NONE`` / ``KIND_DECISION`` / ``KIND_RETRY`` per session, the orders of a flat
    # exit that are blocked or unfilled, and the segment overlay (``None`` if unsegmented)
    execution_kind: NDArray[np.int8]
    flat_exit_blocked: Bool
    segments: VectorSegments | None
    #: D123(a): ``(session, asset, subtype, disposition)`` of every corporate action applied inside
    #: a flat segment's window with a zero position, in event order. The name is the fixture
    #: author's PROPOSED default (D123(a), user review pending).
    corporate_action_dispositions: tuple[tuple[str, str, str, str], ...] = ()


@dataclass(frozen=True)
class _Panel:
    """The scenario inputs as dense float64 / bool arrays (no behaviour)."""

    open: F64  # [T, N], NaN where there is no quote
    close: F64  # [T, N], NaN where there is no quote
    quoted: Bool  # [T, N]
    terminated_quote: Bool  # [T, N] quote missing with reason "terminated"
    has_evidence: Bool  # [T, N] a terminal event of the asset has effective_date <= session
    is_exec: Bool  # [T]
    weight: F64  # [T, N] target weights of the decision executed in session t (0 if absent)
    unfilled: Bool  # [T, N] orders that do not fill (C13)
    dividend: F64  # [T, N] dividend per share going ex in session t
    split_ratio: F64  # [T, N] 1 where no split
    term_known: Bool  # [T, N] terminal event with known proceeds
    term_price: F64  # [T, N] proceeds per share
    term_unresolved: Bool  # [T, N]
    fractions: F64  # [K] recovery fractions of the unresolved event
    keys: tuple[str, ...]  # [K]
    exec_segment: I64  # [T] segment id of the target executed in session t (0 if none, C27)
    flat_exec: Bool  # [T] the target executed in session t is FLAT_UNAVAILABLE (C28)
    # U23 (D123): the corporate actions that fall inside a flat segment's D77 window, and those
    # that fall at that window's execution session (the decision-to-fill interior case).
    flat_split_in: Bool  # [T, N] a split applies at t and t is inside a flat window
    flat_split_exit: Bool  # [T, N] ... and t is that window's execution session
    flat_div_in: Bool  # [T, N] a dividend goes ex at t and t is inside a flat window
    flat_div_exit: Bool  # [T, N] ... and t is that window's execution session
    flat_term_in: Bool  # [T, N] a RESOLVED terminal event at t inside a flat window (D123(a))


def _build_panel(scenario: Scenario) -> _Panel:
    ids = scenario.asset_ids
    dates = scenario.session_dates
    t_n, a_n = len(dates), len(ids)
    open_ = np.full((t_n, a_n), np.nan)
    close = np.full((t_n, a_n), np.nan)
    quoted = np.zeros((t_n, a_n), dtype=np.bool_)
    terminated_quote = np.zeros((t_n, a_n), dtype=np.bool_)
    for t, session in enumerate(scenario.sessions):
        for j, asset in enumerate(ids):
            quote = session.quotes[asset]
            if quote.open is not None and quote.close is not None:
                open_[t, j], close[t, j], quoted[t, j] = float(quote.open), float(quote.close), True
            terminated_quote[t, j] = quote.missing_reason == "terminated"
    has_evidence = np.zeros((t_n, a_n), dtype=np.bool_)
    for e in scenario.terminal_events:
        has_evidence[dates.index(e.effective_date) :, ids.index(e.asset)] = True
    is_exec = np.zeros(t_n, dtype=np.bool_)
    weight = np.zeros((t_n, a_n))
    for exec_session, target in scenario.execution_targets().items():
        t = dates.index(exec_session)
        is_exec[t] = True
        for asset, w in target.weights.items():
            weight[t, ids.index(asset)] = float(w)
    unfilled = np.zeros((t_n, a_n), dtype=np.bool_)
    for override in scenario.fill_overrides:
        unfilled[dates.index(override.session), ids.index(override.asset)] = True
    dividend = np.zeros((t_n, a_n))
    for d in scenario.dividends:
        dividend[dates.index(d.ex_date), ids.index(d.asset)] = float(d.amount_per_share)
    split_ratio = np.ones((t_n, a_n))
    for s in scenario.splits:
        split_ratio[dates.index(s.effective_date), ids.index(s.asset)] = float(s.ratio)
    term_known = np.zeros((t_n, a_n), dtype=np.bool_)
    term_price = np.zeros((t_n, a_n))
    term_unresolved = np.zeros((t_n, a_n), dtype=np.bool_)
    fractions: list[float] = []
    keys: list[str] = []
    for e in scenario.terminal_events:
        t, j = dates.index(e.effective_date), ids.index(e.asset)
        if e.proceeds_per_share is not None:
            term_known[t, j], term_price[t, j] = True, float(e.proceeds_per_share)
        else:
            term_unresolved[t, j] = True
            fractions = [float(r.fraction) for r in e.recovery_scenarios]
            keys = [r.key for r in e.recovery_scenarios]
    exec_segment = np.zeros(t_n, dtype=np.int64)
    flat_exec = np.zeros(t_n, dtype=np.bool_)
    flat_split_in = np.zeros((t_n, a_n), dtype=np.bool_)
    flat_split_exit = np.zeros((t_n, a_n), dtype=np.bool_)
    flat_div_in = np.zeros((t_n, a_n), dtype=np.bool_)
    flat_div_exit = np.zeros((t_n, a_n), dtype=np.bool_)
    flat_term_in = np.zeros((t_n, a_n), dtype=np.bool_)
    if scenario.segmented:
        plan = scenario.segment_plan()
        for exec_session, target in scenario.execution_targets().items():
            seg_id = plan.segment_id_by_decision_date[target.decision_date]
            exec_segment[dates.index(exec_session)] = seg_id
            flat_exec[dates.index(exec_session)] = plan.spec(seg_id).is_flat
        # U23 (D123): mark the corporate actions inside a flat segment's D77 window.
        windows = flat_windows(scenario)
        for split in scenario.splits:
            window = flat_window_of(windows, split.effective_date)
            if window is not None:
                t, j = dates.index(split.effective_date), ids.index(split.asset)
                flat_split_in[t, j] = True
                flat_split_exit[t, j] = split.effective_date == window.execution_session
        for cash_dividend in scenario.dividends:
            window = flat_window_of(windows, cash_dividend.ex_date)
            if window is not None:
                t, j = dates.index(cash_dividend.ex_date), ids.index(cash_dividend.asset)
                flat_div_in[t, j] = True
                flat_div_exit[t, j] = cash_dividend.ex_date == window.execution_session
        for terminal in scenario.terminal_events:
            if terminal.proceeds_per_share is None:
                continue  # an unresolved terminal raises for the whole run, window or not
            if flat_window_of(windows, terminal.effective_date) is not None:
                t, j = dates.index(terminal.effective_date), ids.index(terminal.asset)
                flat_term_in[t, j] = True
    return _Panel(
        open_, close, quoted, terminated_quote, has_evidence, is_exec, weight, unfilled, dividend,
        split_ratio,
        term_known, term_price, term_unresolved, np.array(fractions, dtype=np.float64), tuple(keys),
        exec_segment, flat_exec,
        flat_split_in, flat_split_exit, flat_div_in, flat_div_exit, flat_term_in,
    )  # fmt: skip


#: Same cause and remedy text as the reference simulator (review item M5, decision D22).
_NEGATIVE_CASH_HINT = (
    "orders are sized from pre-trade equity without the costs (C03), so a fully invested target "
    "plus costs (or a short debit) can need more cash than exists; declare a cash buffer "
    "explicitly (target weights summing to less than 1) instead of relying on leverage or margin"
)


def _u26(code: UnsupportedCode, day: str, message: str) -> UnsupportedScenarioError:
    return UnsupportedScenarioError(code, f"{message} (U26, D74)", day)


def _u23_stale_residual(
    day: str, asset: str, subtype: str, shares: float
) -> UnsupportedScenarioError:
    """U23's still-open half (D123(d)): a corporate action on a held position inside a flat period.

    The same law as the reference simulator's check; only the wording of the window description
    differs (this engine holds the panel, not the segment plan, in its loop).
    """
    return UnsupportedScenarioError(
        UnsupportedCode.U23_CORPORATE_ACTION_IN_FLAT_SEGMENT,
        f"{subtype} of {asset} on {day} meets a held position ({shares} shares) inside a "
        f"{FLAT_SEGMENT_TAG} segment's window; a corporate action on a stale residual position "
        "held in a flat period is unresolved (U23). Resolved by D123: a zero position (recorded "
        "and inert) and a decision-to-fill exit of the same session only",
        day,
    )


def _segment_overlay(
    plan: SegmentPlan,
    *,
    provenance_declared: bool,
    executed: Bool,
    exec_segment: I64,
    previous_equity: F64,
    pretrade_equity: F64,
    equity: F64,
    costs: F64,
    borrow: F64,
    shares: F64,
    market_value: F64,
) -> VectorSegments:
    """C27 from the engine's own arrays: legs, segment totals, labels, continuity (float64).

    Segment ids increase with time, so the segment in force is the running maximum of the executed
    segment ids; the pre-open leg of an execution belongs to the segment in force before it.
    """
    n_seg = len(plan.segments)
    owner = np.maximum.accumulate(exec_segment)
    owner_before = np.concatenate((np.zeros(1, dtype=np.int64), owner[:-1]))
    owned = owner > 0
    sid0 = np.maximum(owner - 1, 0)  # 0-based index, valid where ``owned``

    opened = np.array(
        [int(np.flatnonzero(exec_segment == i + 1)[0]) for i in range(n_seg)], dtype=np.int64
    )
    start = pretrade_equity[opened]
    end = np.append(start[1:], equity[-1])
    closed = np.append(opened[1:], -1)

    pre_owner = np.where(executed & (owner_before > 0), owner_before, 0)
    unowned = executed & (owner_before == 0)
    pre_start = np.where(executed, previous_equity, np.nan)
    pre_end = np.where(executed, pretrade_equity, np.nan)
    main_start = np.where(executed, pretrade_equity, previous_equity)
    start_of = np.concatenate((start, np.full(1, np.nan)))  # index -1 for "no segment"
    pre_base = start_of[np.where(pre_owner > 0, pre_owner - 1, -1)]
    main_base = start_of[np.where(owned, sid0, -1)]

    segment_costs = np.bincount(
        exec_segment[executed], weights=costs[executed], minlength=n_seg + 1
    )
    borrow_total = np.bincount(owner[owned], weights=borrow[owned], minlength=n_seg + 1)
    short_row = (shares < 0).any(axis=1)
    short_count = np.bincount(owner[owned & short_row], minlength=n_seg + 1)
    held_row = (shares != 0).any(axis=1)
    close_rows = tuple(np.flatnonzero(owner == i + 1) for i in range(n_seg))
    residual_rows = tuple(np.flatnonzero((owner == i + 1) & held_row) for i in range(n_seg))
    short_held = short_count[1:] > 0
    flat = [plan.spec(i + 1).is_flat for i in range(n_seg)]
    labels = tuple(
        tuple(
            sorted(
                ([] if flat[i] else [plan.spec(i + 1).tag])
                + ([COST_SCENARIO_LABEL] if short_held[i] and not provenance_declared else [])
            )
        )
        for i in range(n_seg)
    )
    seg_return = end / start - 1
    return VectorSegments(
        tags=tuple(spec.tag for spec in plan.segments),
        labels=labels,
        opened_row=opened,
        closed_row=closed,
        close_rows=close_rows,
        start_equity=start,
        end_equity=end,
        segment_return=seg_return,
        costs_total=segment_costs[1:].astype(np.float64),
        borrow_total=borrow_total[1:].astype(np.float64),
        short_held=short_held,
        not_fully_flat=np.array(
            [flat[i] and len(residual_rows[i]) > 0 for i in range(n_seg)], dtype=np.bool_
        ),
        residual_close_rows=residual_rows,
        pre_leg_owner=pre_owner.astype(np.int64),
        unowned_pre_open_leg=unowned,
        pre_leg_start=pre_start,
        pre_leg_end=pre_end,
        pre_leg_return=pre_end / pre_start - 1,
        pre_leg_cumulative=pre_end / pre_base - 1,
        main_leg_owner=owner,
        main_leg_start=main_start,
        main_leg_end=equity,
        main_leg_return=equity / main_start - 1,
        main_leg_cumulative=equity / main_base - 1,
        gross_exposure_close=np.abs(market_value).sum(axis=1),
        net_exposure_close=market_value.sum(axis=1),
        account_return_from_equities=float(equity[-1] / start[0] - 1),
        account_return_from_segment_chain=float(np.prod(1.0 + seg_return) - 1.0),
    )


def _unsupported_cash(day: str, cash: float, where: str) -> UnsupportedScenarioError:
    return UnsupportedScenarioError(
        UnsupportedCode.U1_NEGATIVE_CASH,
        f"cash {cash} is negative {where} on {day}; leverage, margin and financing are not "
        f"specified (U1). Cause: {_NEGATIVE_CASH_HINT}",
        day,
    )


def run_vector(scenario: Scenario, *, tolerance: ToleranceSpec | None = None) -> VectorResult:
    """Run the float64 engine over a validated scenario.

    Args:
        scenario: Validated scenario (inputs only).
        tolerance: Required. ``cash_abs`` bounds the ledger-identity residual and the cash-sign
            noise guard in USD; ``return_abs`` bounds the residual divided by the previous equity.
            Fixture runs pass :data:`~aiquant.engine.ledger.FIXTURE_TOLERANCE`; production runs
            pass :func:`~aiquant.engine.ledger.production_tolerance` (decision D51, [G p.12]).
            There is no default: the caller states the scale (decision D20).

    Raises:
        ToleranceNotSpecifiedError: if ``tolerance`` is ``None``.
        TerminatedWithoutEventError: held asset with a terminated quote and no terminal event.
        UnsupportedScenarioError: ``U1_*`` (negative cash, non-positive equity),
            ``U4_UNRESOLVED_SHORT_POSITION`` or, in a segmented run (v1.3, D74), one of the four
            ``U26_*`` retry cases.
        LedgerIdentityError: if the float ledger identity fails beyond the tolerance.
    """
    if tolerance is None:
        raise ToleranceNotSpecifiedError(
            "run_vector needs an explicit ToleranceSpec(return_abs, cash_abs): the [G p.12] "
            "1e-10 is a fixture-scale value (pass aiquant.engine.ledger.FIXTURE_TOLERANCE for "
            "fixtures only; pass aiquant.engine.ledger.production_tolerance(starting_equity) "
            "for real-data runs, decisions D20 and D51)"
        )
    cash_tol, return_tol = tolerance.cash_abs, tolerance.return_abs
    p = _build_panel(scenario)
    ids, dates = scenario.asset_ids, scenario.session_dates
    t_n, a_n, k_n = len(dates), len(ids), len(p.keys)
    rate_cost = float(scenario.cost_rate.total)
    rate_borrow = float(scenario.borrow_rate_daily)

    def nan_t() -> F64:
        return np.full(t_n, np.nan)

    out_cash, out_eq, out_prev, out_ret = nan_t(), nan_t(), nan_t(), nan_t()
    out_div, out_cost, out_borrow = np.zeros(t_n), np.zeros(t_n), np.zeros(t_n)
    out_pnl, out_res, out_short = nan_t(), nan_t(), np.zeros(t_n)
    out_traded, out_epre, out_turn = np.zeros(t_n), nan_t(), nan_t()
    out_cash_post, out_eq_post = nan_t(), nan_t()
    out_shares = np.zeros((t_n, a_n))
    out_mv = np.zeros((t_n, a_n))
    out_used = np.full((t_n, a_n), np.nan)
    out_stale = np.zeros((t_n, a_n), dtype=np.bool_)
    out_s_eq = np.full((k_n, t_n), np.nan)
    out_s_ret = np.full((k_n, t_n), np.nan)
    out_s_pnl = np.full((k_n, t_n), np.nan)
    out_s_res = np.full((k_n, t_n), np.nan)

    sh = np.zeros(a_n)  # shares held
    price = np.full(a_n, np.nan)  # valuation reference: last valid close, split-adjusted
    cash = float(scenario.starting_cash)
    prev_eq = cash
    live = np.ones(a_n, dtype=np.bool_)  # False for the unresolved terminal asset
    u_t, u_shares, u_price = -1, 0.0, 0.0
    scen_prev = np.full(k_n, np.nan)
    short_held = False
    retry_pending, retry_seg = False, 0  # C28: an incomplete flat exit waits for the next open
    # D123(a): ``(session, asset, subtype, disposition)`` of every inert zero-position corporate
    # action inside a flat segment's window (the reference simulator's record, tuple form).
    dispositions: list[tuple[str, str, str, str]] = []
    out_exec = np.zeros(t_n, dtype=np.bool_)
    out_kind = np.zeros(t_n, dtype=np.int8)
    out_seg = np.zeros(t_n, dtype=np.int64)
    out_blocked = np.zeros((t_n, a_n), dtype=np.bool_)

    for t in range(t_n):
        day = dates[t]
        # C23 (held case): terminated quote, position at the previous close, no terminal event.
        unevidenced = p.terminated_quote[t] & ~p.has_evidence[t] & (sh != 0)
        if unevidenced.any():
            raise TerminatedWithoutEventError(ids[int(np.argmax(unevidenced))], day, "held")
        decision_now = bool(p.is_exec[t])
        if decision_now and retry_pending:
            raise _u26(
                UnsupportedCode.U26_NEW_DECISION_AT_PENDING_RETRY,
                day,
                f"a decision executes at the open of {day}, which is also the retry open of an "
                "unfilled flat exit; which target governs is undecided",
            )
        is_retry = retry_pending and not decision_now
        do_exec = decision_now or is_retry
        weight_row = p.weight[t] if decision_now else np.zeros(a_n)
        exec_seg = int(p.exec_segment[t]) if decision_now else retry_seg
        flat_exec = bool(p.flat_exec[t]) if decision_now else is_retry
        blocked_now = np.zeros(a_n, dtype=np.bool_)
        unfilled_now = np.zeros(a_n, dtype=np.bool_)
        q = p.quoted[t]
        o_px, c_px = p.open[t], p.close[t]
        zeros = np.zeros(a_n)
        pnl_open, pnl_term = zeros.copy(), zeros.copy()
        cost_t = 0.0

        # 1. corporate actions: splits, dividends, terminal events (C01, C07, C09, C11, C12).
        # Split first, then the dividend on the post-split count (U5 resolved by D112, fixture 19):
        # the arrays make the order explicit -- shares and prices are restated before ``div_cf``.
        sh_prev = sh.copy()  # the position the events act on: the previous close (C07(b), C09)
        sh = sh * p.split_ratio[t]
        price = price / p.split_ratio[t]
        div_cf = float(np.sum(np.where(live, sh * p.dividend[t], 0.0)))
        cash += div_cf
        if cash < -cash_tol:
            raise _unsupported_cash(day, cash, "after a dividend debit")
        # 1a. U23 (D123(a)): a RESOLVED terminal event inside a flat window is recorded and inert
        # at a ZERO position (C11 proceeds = 0 x proceeds_per_share = 0); a held position is not
        # fixtured (no interior case, no stale-residual fixture) and raises.
        flat_term = p.flat_term_in[t]
        if flat_term.any():
            for index in np.flatnonzero(flat_term):
                column = int(index)
                if sh[column] != 0.0:
                    raise _u23_stale_residual(day, ids[column], "terminal event", float(sh[column]))
                dispositions.append(
                    (day, ids[column], "terminal_resolved", RECORDED_INERT_ZERO_POSITION)
                )
        known = p.term_known[t]
        if known.any():
            proceeds_px = p.term_price[t]
            has_pos = known & (sh != 0)
            pnl_term = np.where(has_pos, sh * (proceeds_px - np.nan_to_num(price)), 0.0)
            cash += float(np.sum(np.where(known, sh * proceeds_px, 0.0)))
            sh = np.where(known, 0.0, sh)
            price = np.where(known, np.nan, price)
            if cash < -cash_tol:
                raise _unsupported_cash(day, cash, "after terminal proceeds")
        unresolved = p.term_unresolved[t]
        if unresolved.any():
            j = int(np.argmax(unresolved))
            if sh[j] < 0:
                raise UnsupportedScenarioError(
                    UnsupportedCode.U4_UNRESOLVED_SHORT_POSITION,
                    f"{ids[j]} is held short at an unresolved terminal event (builder decision B8)",
                    day,
                )
            u_t, u_shares, u_price = t, float(sh[j]), float(np.nan_to_num(price[j]))
            live[j] = False
            scen_prev[:] = prev_eq
            prev_eq = float("nan")

        # 1b. U23 (D123): the disposition of a dividend or split inside a flat segment's window.
        # A zero position is recorded and economically inert; a held position is resolved only in
        # the decision-to-fill interior case (checked after this session's exit, below); anything
        # else is the stale-residual half, still unresolved (D123(d)), and raises.
        acted_flat = p.flat_split_in[t] | p.flat_div_in[t]
        flat_pending: list[tuple[int, str]] = []
        if acted_flat.any():
            held = sh_prev != 0.0
            for index in np.flatnonzero(p.flat_split_in[t]):
                column = int(index)
                if held[column]:
                    flat_pending.append((column, "split"))
                else:
                    dispositions.append((day, ids[column], "split", RECORDED_INERT_ZERO_POSITION))
            for index in np.flatnonzero(p.flat_div_in[t]):
                column = int(index)
                if held[column]:
                    flat_pending.append((column, "dividend"))
                else:
                    dispositions.append(
                        (day, ids[column], "dividend", RECORDED_INERT_ZERO_POSITION)
                    )
            at_exit = p.flat_split_exit[t] | p.flat_div_exit[t]
            for column, subtype in flat_pending:
                if not at_exit[column]:
                    raise _u23_stale_residual(day, ids[column], subtype, float(sh_prev[column]))

        # 2. execution at the open: size from E_pre, fill, charge costs (C03, C05, C06, C13).
        if do_exec:
            valuation = np.where(q, o_px, price)
            mv_pre = sh * np.nan_to_num(valuation)
            e_pre = cash + float(np.sum(np.where(live, mv_pre, 0.0)))
            if e_pre <= 0:
                raise UnsupportedScenarioError(
                    UnsupportedCode.U1_NON_POSITIVE_EQUITY,
                    f"pre-trade equity {e_pre} is not positive on {day} (U1)",
                    day,
                )
            safe_open = np.where(q, o_px, 1.0)
            target_shares = np.where(q, weight_row * e_pre / safe_open, sh)
            delta = np.where(p.unfilled[t] | ~live, 0.0, target_shares - sh)
            if flat_exec:  # target 0: an order is needed iff shares are held (C28)
                blocked_now = live & ~q & (sh != 0)
                unfilled_now = live & q & p.unfilled[t] & (sh != 0)
            signed = delta * np.nan_to_num(o_px)
            traded = float(np.sum(np.abs(signed)))
            cost_t = rate_cost * traded
            pnl_open = np.where(
                q & (sh != 0), sh * (np.nan_to_num(o_px) - np.nan_to_num(price)), 0.0
            )
            cash = cash - float(np.sum(signed)) - cost_t
            sh = sh + delta
            if cash < -cash_tol:
                raise _unsupported_cash(day, cash, "after execution")
            mv_post = sh * np.nan_to_num(valuation)
            out_traded[t] = traded
            out_epre[t] = e_pre
            out_turn[t] = traded / e_pre
            out_cash_post[t] = cash
            out_eq_post[t] = cash + float(np.sum(np.where(live, mv_post, 0.0)))
            out_exec[t], out_seg[t] = True, exec_seg
            out_kind[t] = KIND_RETRY if is_retry else KIND_DECISION
            out_blocked[t] = blocked_now | unfilled_now
            if is_retry:
                retry_pending = False
            if unfilled_now.any():
                names = [ids[j] for j in np.flatnonzero(unfilled_now)]
                raise _u26(
                    UnsupportedCode.U26_RETRY_AFTER_UNFILLED_OVERRIDE,
                    day,
                    f"the flat exit executed on {day} leaves {names} unfilled by an input fill "
                    "override; retrying after an override is undecided",
                )
            if blocked_now.any():
                names = [ids[j] for j in np.flatnonzero(blocked_now)]
                if is_retry:
                    raise _u26(
                        UnsupportedCode.U26_EXIT_STILL_BLOCKED_AT_RETRY,
                        day,
                        f"{names} are still blocked at the retry open of {day}; repeated retries "
                        "are undecided",
                    )
                if t + 1 >= t_n:
                    raise _u26(
                        UnsupportedCode.U26_STALE_UNTIL_END_OF_SAMPLE,
                        day,
                        f"the flat exit executed on {day} leaves {names} blocked and there is no "
                        "later listed session: the position stays stale until the end of the "
                        "sample, which is undecided",
                    )
                retry_pending, retry_seg = True, exec_seg

        # 2b. U23 (D123(b)): a held flat-window action is resolved only if this session's exit
        # took the position to zero; a survivor is the stale-residual half and raises (D123(d)).
        for column, subtype in flat_pending:
            if sh[column] != 0.0:
                raise _u23_stale_residual(day, ids[column], subtype, float(sh[column]))

        # 3. close: marks, price P&L, borrow, equity, return, ledger identity (C17-C19).
        base = np.where(do_exec, np.nan_to_num(o_px), np.nan_to_num(price))
        pnl_close = np.where(q & (sh != 0), sh * (np.nan_to_num(c_px) - base), 0.0)
        price = np.where(q, c_px, price)
        stale = ~q & (sh != 0)
        mv = sh * np.nan_to_num(price)
        short_notional = float(
            np.sum(np.where(live, np.maximum(-sh, 0.0) * np.nan_to_num(price), 0.0))
        )
        borrow = rate_borrow * short_notional
        cash -= borrow
        if cash < -cash_tol:
            raise _unsupported_cash(day, cash, "after the borrow accrual")
        if bool(np.any(live & (sh < 0))):  # C17 label rule (D19): a short held at this close
            short_held = True
        live_mv = float(np.sum(np.where(live, mv, 0.0)))
        live_pnl = float(np.sum(np.where(live, pnl_open + pnl_close + pnl_term, 0.0)))

        out_cash[t], out_div[t], out_cost[t], out_borrow[t], out_short[t] = (
            cash, div_cf, cost_t, borrow, short_notional,
        )  # fmt: skip
        out_shares[t], out_mv[t], out_used[t], out_stale[t] = sh, mv, price, stale
        out_mv[t, ~live] = np.nan  # undefined headline value of the unresolved position
        if live.all():
            equity = cash + live_mv
            if prev_eq <= 0:
                raise UnsupportedScenarioError(
                    UnsupportedCode.U1_NON_POSITIVE_EQUITY,
                    f"previous equity {prev_eq} is not positive on {day} (U1)",
                    day,
                )
            out_res[t] = check_ledger_identity(
                context=day,
                equity_change=equity - prev_eq,
                dividends=div_cf,
                costs=cost_t,
                borrow=borrow,
                price_pnl=live_pnl,
                tolerance=cash_tol,
            )
            if abs(out_res[t]) > return_tol * prev_eq:
                raise LedgerIdentityError(
                    f"ledger residual {out_res[t]} on {day} is {abs(out_res[t]) / prev_eq:.3e} of "
                    f"the previous equity {prev_eq}, above return_abs {return_tol}"
                )
            out_eq[t], out_prev[t], out_ret[t], out_pnl[t] = (
                equity,
                prev_eq,
                equity / prev_eq - 1,
                live_pnl,
            )
            prev_eq = equity
        else:
            for k in range(k_n):
                s_equity = cash + live_mv + u_shares * p.fractions[k] * u_price
                if scen_prev[k] <= 0:
                    raise UnsupportedScenarioError(
                        UnsupportedCode.U1_NON_POSITIVE_EQUITY,
                        f"previous scenario equity {scen_prev[k]} is not positive on {day} (U1)",
                        day,
                    )
                event_pnl = u_shares * (p.fractions[k] * u_price - u_price) if t == u_t else 0.0
                s_pnl = live_pnl + event_pnl
                out_s_res[k, t] = check_ledger_identity(
                    context=f"{day} {p.keys[k]}",
                    equity_change=s_equity - scen_prev[k],
                    dividends=div_cf,
                    costs=cost_t,
                    borrow=borrow,
                    price_pnl=s_pnl,
                    tolerance=cash_tol,
                )
                if abs(out_s_res[k, t]) > return_tol * scen_prev[k]:
                    raise LedgerIdentityError(
                        f"scenario {p.keys[k]} ledger residual {out_s_res[k, t]} on {day} is "
                        f"{abs(out_s_res[k, t]) / scen_prev[k]:.3e} of the previous equity "
                        f"{scen_prev[k]}, above return_abs {return_tol}"
                    )
                out_s_eq[k, t] = s_equity
                out_s_ret[k, t] = s_equity / scen_prev[k] - 1
                out_s_pnl[k, t] = s_pnl
                scen_prev[k] = s_equity

    segments: VectorSegments | None = None
    if scenario.segmented:
        segments = _segment_overlay(
            scenario.segment_plan(),
            provenance_declared=scenario.borrow_data_provenance is not None,
            executed=out_exec,
            exec_segment=out_seg,
            previous_equity=out_prev,
            pretrade_equity=out_epre,
            equity=out_eq,
            costs=out_cost,
            borrow=out_borrow,
            shares=out_shares,
            market_value=out_mv,
        )
    return VectorResult(
        scenario=scenario.name,
        labels=result_labels(scenario, short_held_at_close=short_held),
        tolerance=tolerance,
        asset_ids=ids,
        session_dates=dates,
        scenario_keys=p.keys,
        executed=out_exec,
        cash=out_cash,
        equity=out_eq,
        previous_equity=out_prev,
        period_return=out_ret,
        dividends=out_div,
        costs=out_cost,
        borrow=out_borrow,
        price_pnl=out_pnl,
        ledger_residual=out_res,
        short_notional=out_short,
        traded_notional=out_traded,
        pretrade_equity=out_epre,
        turnover_realized=out_turn,
        cash_post_trade=out_cash_post,
        equity_post_trade=out_eq_post,
        shares=out_shares,
        market_value=out_mv,
        price_used=out_used,
        stale=out_stale,
        scenario_equity=out_s_eq,
        scenario_return=out_s_ret,
        scenario_price_pnl=out_s_pnl,
        scenario_ledger_residual=out_s_res,
        execution_kind=out_kind,
        flat_exit_blocked=out_blocked,
        segments=segments,
        corporate_action_dispositions=tuple(dispositions),
    )
