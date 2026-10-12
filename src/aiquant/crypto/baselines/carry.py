"""Baseline 3: the funding-carry rule ([G p.16], PD16 v2/D84, PD19, D98, D99).

[G p.16]: a matched long-spot / short-perpetual position in BTC and ETH "where both histories
and contract specifications exist", both execution legs charged, separate derivative collateral
reserved, and a discretionary-free benchmark that opens the two-leg only when the trailing
**seven-day realized funding sum** is positive using settlements already observed. Closing, failed
hedges and basis changes flow through the ledger. The research framing is financing and limits to
arbitrage, **not a constant yield** ([G p.16]; [G p.3] C4: record the actual funding events and the
capital committed to both legs).

Frozen readings used here: PD19 (the 168 completed hours ending at the decision instant, only
settlements with ``calc_time`` **strictly** before it), D98 (the settlement mark is the open of the
hourly mark bar at the settlement time floored to the hour; the D86 close-of-previous-bar sentence
is published as a labelled alternative), D99/E-2 (the traded quantity is the lot-rounded-down
``min(0.5E/spot_ref, 0.5E/perp_ref)`` held on both legs; the unallocated remainder stays cash),
PD16 v2/D84 (0.5E + 0.65E = 1.15E committed capital, returns on 1.15E) and E-PB5-6 (the rate sum is
primary, the mark-weighted sum is published beside it).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction
from types import MappingProxyType

from aiquant.crypto.baselines.exact import ExactText, exact_text
from aiquant.crypto.baselines.panels import (
    SETTLEMENT_HOLE_REASON,
    BaselineInputs,
    SettlementLedger,
    fill_instant_utc,
    settlement_mark_read,
)
from aiquant.crypto.ledger.costs import BP, CostModel, execution_cost
from aiquant.crypto.ledger.errors import InputError

__all__ = [
    "CARRY_DENOMINATOR_LABEL",
    "RESEARCH_FRAMING",
    "CarryClose",
    "CarryCondition",
    "CarryLedgerFlows",
    "CarryOpen",
    "CarryPayment",
    "carry_close",
    "carry_condition",
    "carry_open",
    "carry_payments",
]

#: [G p.16]'s framing, carried into every record (cash-and-carry is not a guaranteed yield).
RESEARCH_FRAMING = (
    "financing and limits to arbitrage, not a constant yield ([G p.16]; [G p.3] C4): the actual "
    "funding events and the capital committed to both legs are recorded"
)

#: PD16 v2/D84: the carry's return denominator ([G p.9]: one denominator, identical across metrics).
CARRY_DENOMINATOR_LABEL = (
    "the committed capital 1.15E (PD16 v2/D84: 0.5E spot + 0.65E collateral, no borrowed capital); "
    "the deployed figure q.spot_ref + 1.3.q.perp_ref is reported beside it (D99 E-2)"
)


@dataclass(frozen=True)
class CarryCondition:
    """The trailing seven-day realized funding sum of one arm at one decision ([G p.16], PD19).

    ``rate_sum`` is the primary reading (the sum of the realized settlement **rates**, which is what
    the short leg's sign depends on and what is computable before any position exists); the
    mark-weighted sum ``sum M.f`` is published beside it as a labelled alternative (E-PB5-6). The
    condition is ``rate_sum > 0``: **exactly zero is not positive**. The window is the 168
    completed hours ending at the decision instant, and only settlements with ``calc_time`` strictly
    before the decision instant count (the leakage trap).
    """

    instrument_id: str
    decision_instant_utc: datetime
    window_hours: int
    window_start_utc: datetime
    settlements: tuple[tuple[datetime, Fraction], ...]
    rate_sum: Fraction
    mark_weighted_sum: Fraction
    condition_met: bool

    @property
    def settlement_count(self) -> int:
        """How many settlements the window reads (index information)."""
        return len(self.settlements)

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the condition and its window."""
        return MappingProxyType(
            {
                "instrument_id": self.instrument_id,
                "decision_instant_utc": self.decision_instant_utc.isoformat(),
                "window_start_utc": self.window_start_utc.isoformat(),
                "window_hours": self.window_hours,
                "settlement_count": self.settlement_count,
                "rate_sum": exact_text(self.rate_sum),
                "mark_weighted_sum": exact_text(self.mark_weighted_sum),
                "condition_met": self.condition_met,
                "boundary_rule": (
                    "settlements with calc_time in [t - window, t) count; one exactly at t does "
                    "NOT (PD19, the leakage trap)"
                ),
            }
        )


def carry_condition(
    inputs: BaselineInputs,
    instrument_id: str,
    decision_instant_utc: datetime,
    *,
    window_hours: int | None = None,
    ledger: SettlementLedger | None = None,
) -> CarryCondition:
    """The PD19 trailing realized-funding condition of one instrument at one decision.

    A settlement the venue's mark tape does not carry (class 13) is skipped and recorded: PD19's
    sum is over the OBSERVED settlements, and a ledger-carrying run publishes the holes instead of
    refusing (the default keeps the refusal for a caller with no ledger).

    Raises:
        InputError: a settlement inside the window has no mark bar at its settlement hour and no
            ledger records the hole (the mark-weighted alternative cannot be computed and the
            venue's number is never guessed).
    """
    parameters = inputs.parameters_or_raise
    hours = parameters.carry_window_hours if window_hours is None else window_hours
    start = decision_instant_utc - timedelta(hours=hours)
    rows = [
        row
        for row in inputs.funding_rows(instrument_id)
        if start <= row.calc_time_utc < decision_instant_utc
    ]
    rate_sum = Fraction(0)
    mark_weighted = Fraction(0)
    settlements: list[tuple[datetime, Fraction]] = []
    for row in rows:
        rate_sum += row.rate_decimal
        mark = settlement_mark_read(
            inputs, instrument_id, row.calc_time_utc, allow_missing=ledger is not None
        )
        if ledger is not None:
            ledger.record(instrument_id, row.calc_time_utc, mark)
        if mark is None:
            # class 13: the venue carries no mark for this settlement; it is skipped and recorded
            # (PD19's own wording: the trailing sum is over the OBSERVED settlements, and missing
            # is never zero - the hole is published, not filled with a guessed mark)
            continue
        mark_weighted += mark.venue_mark_usd * row.rate_decimal
        settlements.append((row.calc_time_utc, row.rate_decimal))
    return CarryCondition(
        instrument_id=instrument_id,
        decision_instant_utc=decision_instant_utc,
        window_hours=hours,
        window_start_utc=start,
        settlements=tuple(settlements),
        rate_sum=rate_sum,
        mark_weighted_sum=mark_weighted,
        condition_met=rate_sum > 0,
    )


@dataclass(frozen=True)
class CarryOpen:
    """The matched two-leg position at entry ([G p.16], PD16 v2/D84, D99 E-2)."""

    instrument_id: str
    spot_instrument_id: str
    decision_day: date
    fill_instant_utc: datetime
    matched_quantity: Fraction
    spot_fill_price_usd: Fraction
    perp_fill_price_usd: Fraction
    spot_notional_usd: Fraction
    perp_notional_usd: Fraction
    collateral_reserved_usd: Fraction
    committed_capital_deployed_usd: Fraction
    committed_capital_pd16_usd: Fraction
    cash_left_usd: Fraction
    spot_entry_fee_usd: Fraction
    perp_entry_fee_usd: Fraction
    precision_text: str
    #: PD27/[G p.18]: the perpetual leg's participation cap (``0.1 % x the trailing median hourly
    #: quote volume``) and whether it bound; ``None`` = the world declares no hourly volume series
    #: (the fixture path's declared position, whose own ``participation`` note checks it by
    #: inspection). The spot leg is not capped: its volume is not in the perpetual archive, which is
    #: also the slow reference's reading (``reference.size_order`` skips the cap for a spot leg).
    participation_median_hourly_quote_volume: Fraction | None = None
    participation_cap_notional_usd: Fraction | None = None
    capped: bool = False

    @property
    def spot_position(self) -> Fraction:
        """The matched base quantity of the long spot leg ([G p.16]: matched base quantities)."""
        return self.matched_quantity

    @property
    def perp_position(self) -> Fraction:
        """The matched base quantity of the short perpetual leg (negative)."""
        return -self.matched_quantity

    @property
    def entry_costs_usd(self) -> Fraction:
        """Both execution legs' entry cost, fee + half-spread + impact (PD10; [G p.16])."""
        return self.spot_entry_fee_usd + self.perp_entry_fee_usd

    def resized(self, quantity: Fraction) -> CarryOpen:
        """A copy of the state holding ``quantity`` (the residual after a capped close, PD24).

        The entry prices, the entry costs and the account's cash already spent do not change; the
        quantity-dependent notional, collateral and deployed-capital readings are recomputed for
        the residual position, which stays open and is reported.

        Raises:
            InputError: the quantity is not strictly between zero and the matched quantity.
        """
        if not 0 < quantity <= self.matched_quantity:
            raise InputError(
                f"{self.instrument_id}: a residual quantity must lie in "
                f"(0, {self.matched_quantity}]"
            )
        if self.matched_quantity == 0:  # pragma: no cover - a zero matched quantity never opens
            raise InputError(f"{self.instrument_id}: a zero matched quantity has no residual")
        scale = quantity / self.matched_quantity
        spot_notional = self.spot_notional_usd * scale
        perp_notional = self.perp_notional_usd * scale
        collateral = self.collateral_reserved_usd * scale
        return replace(
            self,
            matched_quantity=quantity,
            spot_notional_usd=spot_notional,
            perp_notional_usd=perp_notional,
            collateral_reserved_usd=collateral,
            committed_capital_deployed_usd=spot_notional + collateral,
            cash_left_usd=self.cash_left_usd
            + (self.committed_capital_deployed_usd - (spot_notional + collateral)),
        )

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the entry."""
        return MappingProxyType(
            {
                "instrument_id": self.instrument_id,
                "spot_instrument_id": self.spot_instrument_id,
                "decision_day": self.decision_day.isoformat(),
                "fill_instant_utc": self.fill_instant_utc.isoformat(),
                "matched_quantity": exact_text(self.matched_quantity),
                "spot_fill_price_usd": exact_text(self.spot_fill_price_usd),
                "perp_fill_price_usd": exact_text(self.perp_fill_price_usd),
                "spot_notional_usd": exact_text(self.spot_notional_usd),
                "perp_notional_usd": exact_text(self.perp_notional_usd),
                "collateral_reserved_usd": exact_text(self.collateral_reserved_usd),
                "committed_capital_deployed_usd": exact_text(self.committed_capital_deployed_usd),
                "committed_capital_pd16_usd": exact_text(self.committed_capital_pd16_usd),
                "cash_left_usd": exact_text(self.cash_left_usd),
                "entry_costs_usd": exact_text(self.entry_costs_usd),
                "participation_median_hourly_quote_volume": (
                    None
                    if self.participation_median_hourly_quote_volume is None
                    else exact_text(self.participation_median_hourly_quote_volume)
                ),
                "participation_cap_notional_usd": (
                    None
                    if self.participation_cap_notional_usd is None
                    else exact_text(self.participation_cap_notional_usd)
                ),
                "capped": self.capped,
                "denominator_label": CARRY_DENOMINATOR_LABEL,
                "precision": self.precision_text,
            }
        )


@dataclass(frozen=True)
class CarryPayment:
    """One funding settlement of the held window ([G p.17], D98 primary + D86 alternative).

    A settlement the venue's mark tape does not carry (class 13) is a **hole**: no mark, no charge,
    and the [G p.7] reason code recorded - the payment row publishes the missing settlement instead
    of a guessed number.
    """

    instant_utc: datetime
    rate_decimal: Fraction
    settlement_mark_d98_usd: Fraction | None
    settlement_mark_d86_usd: Fraction | None
    charged_d98_usd: Fraction
    charged_d86_usd: Fraction
    #: The [G p.7] code when the settlement's mark is a documented hole, else ``None``.
    missing_reason: str | None = None

    @property
    def mark_difference_usd(self) -> Fraction:
        """The mark-convention difference of this settlement (PB3's class-(ii) sensitivity)."""
        return self.charged_d98_usd - self.charged_d86_usd

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the payment (positive = paid away)."""
        return MappingProxyType(
            {
                "instant_utc": self.instant_utc.isoformat(),
                "rate": exact_text(self.rate_decimal),
                "settlement_mark_d98_usd": (
                    None
                    if self.settlement_mark_d98_usd is None
                    else exact_text(self.settlement_mark_d98_usd)
                ),
                "settlement_mark_d86_usd": (
                    None
                    if self.settlement_mark_d86_usd is None
                    else exact_text(self.settlement_mark_d86_usd)
                ),
                "charged_d98_usd": exact_text(self.charged_d98_usd),
                "charged_d86_usd": exact_text(self.charged_d86_usd),
                "mark_difference_usd": exact_text(self.mark_difference_usd),
                "missing_reason": self.missing_reason,
            }
        )


@dataclass(frozen=True)
class CarryClose:
    """The exit of the matched pair ([G p.16]: closing flows through the ledger)."""

    instrument_id: str
    exit_instant_utc: datetime
    exit_spot_price_usd: Fraction
    exit_perp_price_usd: Fraction
    spot_exit_notional_usd: Fraction
    perp_exit_notional_usd: Fraction
    spot_exit_fee_usd: Fraction
    perp_exit_fee_usd: Fraction
    #: The matched quantity this close actually traded and the part PD24 cancelled (a close order
    #: above the PD27 participation cap closes only what the cap allows; the residual stays open
    #: and is reported, never substituted).
    closed_quantity: Fraction = Fraction(0)
    residual_quantity: Fraction = Fraction(0)
    participation_median_hourly_quote_volume: Fraction | None = None
    participation_cap_notional_usd: Fraction | None = None
    capped: bool = False

    @property
    def exit_costs_usd(self) -> Fraction:
        """Both legs' exit cost ([G p.16])."""
        return self.spot_exit_fee_usd + self.perp_exit_fee_usd

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the exit."""
        return MappingProxyType(
            {
                "instrument_id": self.instrument_id,
                "exit_instant_utc": self.exit_instant_utc.isoformat(),
                "exit_spot_price_usd": exact_text(self.exit_spot_price_usd),
                "exit_perp_price_usd": exact_text(self.exit_perp_price_usd),
                "spot_exit_notional_usd": exact_text(self.spot_exit_notional_usd),
                "perp_exit_notional_usd": exact_text(self.perp_exit_notional_usd),
                "exit_costs_usd": exact_text(self.exit_costs_usd),
                "closed_quantity": exact_text(self.closed_quantity),
                "residual_quantity": exact_text(self.residual_quantity),
                "capped": self.capped,
                "participation_cap_notional_usd": (
                    None
                    if self.participation_cap_notional_usd is None
                    else exact_text(self.participation_cap_notional_usd)
                ),
            }
        )


@dataclass(frozen=True)
class CarryLedgerFlows:
    """The pair's P&L decomposition ([G p.16]: basis changes flow through the ledger).

    ``basis_change_usd`` is the **basis** at exit (the perp price minus the spot price; the entry
    basis is 0.00 in the fixture world), not a P&L: the fixture publishes it that way and the P&L is
    the two legs' price P&L. Positive ``funding_usd`` means paid away (``q.M.f``).
    """

    spot_leg_price_pnl_usd: Fraction
    perp_leg_price_pnl_usd: Fraction
    basis_change_usd: Fraction
    funding_usd: Fraction
    costs_usd: Fraction
    net_to_equity_usd: Fraction
    committed_capital_usd: Fraction

    @property
    def return_on_committed_capital(self) -> Fraction:
        """The [G p.9]/PD16 v2 return on the **committed capital** 1.15E."""
        return self.net_to_equity_usd / self.committed_capital_usd

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the flows with the denominator explicitly named."""
        return MappingProxyType(
            {
                "spot_leg_price_pnl_usd": exact_text(self.spot_leg_price_pnl_usd),
                "perp_leg_price_pnl_usd": exact_text(self.perp_leg_price_pnl_usd),
                "basis_change_usd": exact_text(self.basis_change_usd),
                "funding_usd": exact_text(self.funding_usd),
                "costs_usd": exact_text(self.costs_usd),
                "net_to_equity_usd": exact_text(self.net_to_equity_usd),
                "committed_capital_usd": exact_text(self.committed_capital_usd),
                "return_on_committed_capital": exact_text(self.return_on_committed_capital),
                "denominator_label": CARRY_DENOMINATOR_LABEL,
                "research_framing": RESEARCH_FRAMING,
            }
        )


def carry_open(
    inputs: BaselineInputs,
    *,
    instrument_id: str,
    spot_instrument_id: str,
    decision_day: date,
    cost_model: CostModel | None = None,
    participation_medians: Mapping[str, Fraction] | None = None,
) -> CarryOpen:
    """Open the matched pair at the PD20 fill-bar opens ([G p.16]; D99 E-2; PD16 v2/D84).

    The traded quantity is ``floor_lot(min(0.5E/spot_ref, 0.5E/perp_ref))`` at the fill-bar opens,
    held on **both** legs; the unallocated lot remainder stays cash; both legs are charged 10 bp of
    their filled notional; the collateral reserved is ``1.3 x`` the short leg's notional, held
    separately and never netted; the PD16 v2 design capital is 1.15E.

    ``participation_medians`` carries the PD27 trailing median hourly quote volume per perpetual at
    the decision; when given, the **perpetual leg's order** is capped at ``0.1 % x median``
    ([G p.18]) with the remainder cancelled (PD24) and the matched quantity is reduced to what the
    cap allows (the unallocated remainder stays cash). An instrument whose median is not sourced is
    refused (``InputError``): the order is never filled uncapped. ``None`` is the fixture world's
    declared position (no hourly volume series); no cap is applied and no frozen value moves. The
    spot leg carries no cap - the perpetual archive does not price spot volume, the same reading as
    the slow reference's ``size_order`` - and its quantity follows the matched (already capped) one.

    Raises:
        InputError: either fill bar is missing at the PD20 instant (the position is not opened at an
            invented price, PD24/E-5), the matched quantity rounds to zero, or a declared
            participation median is missing for the perpetual leg / is negative.
    """
    parameters = inputs.parameters_or_raise
    ledger = parameters.ledger
    model = cost_model if cost_model is not None else CostModel.from_parameters(ledger)
    instant = fill_instant_utc(datetime.combine(decision_day, time(0, 0), tzinfo=UTC))
    spot_bar = inputs.hourly_bar(spot_instrument_id, instant)
    perp_bar = inputs.hourly_bar(instrument_id, instant)
    if spot_bar is None or perp_bar is None:
        missing = [
            name
            for name, bar in ((spot_instrument_id, spot_bar), (instrument_id, perp_bar))
            if bar is None
        ]
        raise InputError(
            f"{missing_legs_text(missing)}: no PD20 fill bar at {instant.isoformat()}: the carry "
            "is not opened (an unfilled leg is recorded, never an invented price; PD24)"
        )
    # D119/R-5 (re-adopted): each leg is sized from 0.5E/(1+c) with the declared per-side cost rate
    # before lot rounding; pb3's 05_carry.yaml and pb4's 04_stress.yaml pin the same reserve. The
    # matched quantity is the smaller of the two legs so the base quantities match exactly.
    reserve = 1 + model.total_bp_per_side * BP
    budget = parameters.starting_equity_usd * parameters.carry_spot_fraction / reserve
    spot_terms = inputs.terms_of(spot_instrument_id)
    perp_terms = inputs.terms_of(instrument_id)
    spot_leg = _floor_to_lot(budget / spot_bar.open_usd, spot_terms.lot_step)
    perp_leg = _floor_to_lot(budget / perp_bar.open_usd, perp_terms.lot_step)
    median: Fraction | None = None
    cap_notional: Fraction | None = None
    capped = False
    if participation_medians is not None:
        if instrument_id not in participation_medians:
            raise InputError(
                f"{instrument_id}: no PD27 trailing median hourly quote volume is sourced for "
                "this decision: the order is refused, never filled uncapped ([G p.18])"
            )
        median = participation_medians[instrument_id]
        if median < 0:
            raise InputError(f"{instrument_id}: a participation median must not be negative (PD27)")
        cap_notional = ledger.participation_max * median
        if abs(perp_leg) * perp_bar.open_usd > cap_notional:
            capped = True
            perp_leg = _floor_to_lot(cap_notional / perp_bar.open_usd, perp_terms.lot_step)
    matched = min(spot_leg, perp_leg)
    if matched <= 0:
        raise InputError(
            f"{instrument_id}: the carry's matched quantity rounds to zero "
            f"(budget {budget} at spot {spot_bar.open_usd} / perp {perp_bar.open_usd})"
        )
    spot_notional = matched * spot_bar.open_usd
    perp_notional = matched * perp_bar.open_usd
    spot_cost = execution_cost(
        model=model, instrument_id=spot_instrument_id, fill_notional=spot_notional
    )
    perp_cost = execution_cost(
        model=model, instrument_id=instrument_id, fill_notional=perp_notional
    )
    collateral = parameters.carry_collateral_multiple * perp_notional
    deployed = spot_notional + collateral
    design = parameters.starting_equity_usd * parameters.carry_design_capital_fraction
    return CarryOpen(
        instrument_id=instrument_id,
        spot_instrument_id=spot_instrument_id,
        decision_day=decision_day,
        fill_instant_utc=instant,
        matched_quantity=matched,
        spot_fill_price_usd=spot_bar.open_usd,
        perp_fill_price_usd=perp_bar.open_usd,
        spot_notional_usd=spot_notional,
        perp_notional_usd=perp_notional,
        collateral_reserved_usd=collateral,
        committed_capital_deployed_usd=deployed,
        committed_capital_pd16_usd=design,
        cash_left_usd=parameters.starting_equity_usd - deployed,
        spot_entry_fee_usd=spot_cost.total,
        perp_entry_fee_usd=perp_cost.total,
        precision_text=parameters.precision.text,
        participation_median_hourly_quote_volume=median,
        participation_cap_notional_usd=cap_notional,
        capped=capped,
    )


def missing_legs_text(names: Sequence[str]) -> str:
    """A stable, human-readable list of the missing legs (never a bare failure)."""
    return " and ".join(names) if names else "both legs"


def carry_payments(
    inputs: BaselineInputs,
    open_state: CarryOpen,
    *,
    until_utc: datetime,
    start_utc: datetime | None = None,
    ledger: SettlementLedger | None = None,
) -> tuple[CarryPayment, ...]:
    """The settlements inside the holding window, charged on the position held.

    The window is ``(start, until)`` with ``start`` defaulting to the entry fill instant: a
    settlement exactly at the fill instant settles on the position held **before** the fill
    ([G p.17]'s event order), so it is never charged to the new pair (the daily driver passes its
    own partition start). The charge is ``q.M.f`` with ``q`` the signed quantity (the short leg is
    negative, so a positive rate **credits** the pair); the D98 mark is primary and the D86 sentence
    is published beside it ([G p.17], D98; PB3 owns the ledger booking).

    Raises:
        InputError: a settlement inside the window has no mark bar (nothing is guessed).
    """
    start = open_state.fill_instant_utc if start_utc is None else start_utc
    out: list[CarryPayment] = []
    for row in inputs.funding_rows(open_state.instrument_id):
        # [G p.17]'s event order: a settlement exactly at ``until`` (the closing fill) settles on
        # the position still held before that fill, so it belongs to the pair; one exactly at the
        # opening fill settles on the position held before the pair existed, so it does not
        if not (start < row.calc_time_utc <= until_utc):
            continue
        mark = settlement_mark_read(
            inputs,
            open_state.instrument_id,
            row.calc_time_utc,
            allow_missing=ledger is not None,
        )
        if ledger is not None:
            ledger.record(open_state.instrument_id, row.calc_time_utc, mark)
        if mark is None:
            # class 13: the settlement is skipped and recorded (missing is never zero; the payment
            # row carries the hole instead of a guessed charge)
            out.append(
                CarryPayment(
                    instant_utc=row.calc_time_utc,
                    rate_decimal=row.rate_decimal,
                    settlement_mark_d98_usd=None,
                    settlement_mark_d86_usd=None,
                    charged_d98_usd=Fraction(0),
                    charged_d86_usd=Fraction(0),
                    missing_reason=SETTLEMENT_HOLE_REASON,
                )
            )
            continue
        quantity = open_state.perp_position
        out.append(
            CarryPayment(
                instant_utc=row.calc_time_utc,
                rate_decimal=row.rate_decimal,
                settlement_mark_d98_usd=mark.venue_mark_usd,
                settlement_mark_d86_usd=mark.previous_close_mark_usd,
                charged_d98_usd=quantity * mark.venue_mark_usd * row.rate_decimal,
                charged_d86_usd=quantity * mark.previous_close_mark_usd * row.rate_decimal,
            )
        )
    return tuple(out)


def carry_close(
    inputs: BaselineInputs,
    open_state: CarryOpen,
    *,
    exit_day: date,
    cost_model: CostModel | None = None,
    participation_medians: Mapping[str, Fraction] | None = None,
) -> CarryClose:
    """Close both legs at the next PD20 fill instant ([G p.16]: closing flows through the ledger).

    ``participation_medians`` (the same PD27 input as the open) caps the close's perp order at
    ``0.1 % x median``; the capped part trades and the residual stays open and is reported
    (``residual_quantity``; PD24: the unfilled remainder is cancelled, never filled above the cap).
    An instrument whose median is not sourced is refused (``InputError``). ``None`` is the fixture
    path's declared position (no hourly volume series; no cap, no frozen value moves).

    Raises:
        InputError: either exit bar is missing (the pair is not closed at an invented price), a
            declared participation median is missing for the perpetual leg, or is negative.
    """
    parameters = inputs.parameters_or_raise
    model = cost_model if cost_model is not None else CostModel.from_parameters(parameters.ledger)
    instant = fill_instant_utc(datetime.combine(exit_day, time(0, 0), tzinfo=UTC))
    spot_bar = inputs.hourly_bar(open_state.spot_instrument_id, instant)
    perp_bar = inputs.hourly_bar(open_state.instrument_id, instant)
    if spot_bar is None or perp_bar is None:
        raise InputError(
            f"{open_state.instrument_id}: no PD20 exit bar at {instant.isoformat()}: the pair is "
            "not closed at an invented price (PD24)"
        )
    quantity = open_state.matched_quantity
    median: Fraction | None = None
    cap_notional: Fraction | None = None
    capped = False
    residual = Fraction(0)
    if participation_medians is not None:
        if open_state.instrument_id not in participation_medians:
            raise InputError(
                f"{open_state.instrument_id}: no PD27 trailing median hourly quote volume is "
                "sourced for the close: the order is refused, never filled uncapped ([G p.18])"
            )
        median = participation_medians[open_state.instrument_id]
        if median < 0:
            raise InputError(
                f"{open_state.instrument_id}: a participation median must not be negative (PD27)"
            )
        cap_notional = parameters.ledger.participation_max * median
        if abs(quantity) * perp_bar.open_usd > cap_notional:
            capped = True
            closed = _floor_to_lot(
                cap_notional / perp_bar.open_usd, inputs.terms_of(open_state.instrument_id).lot_step
            )
            residual = quantity - closed
            quantity = closed
    spot_notional = quantity * spot_bar.open_usd
    perp_notional = quantity * perp_bar.open_usd
    spot_cost = execution_cost(
        model=model, instrument_id=open_state.spot_instrument_id, fill_notional=spot_notional
    )
    perp_cost = execution_cost(
        model=model, instrument_id=open_state.instrument_id, fill_notional=perp_notional
    )
    return CarryClose(
        instrument_id=open_state.instrument_id,
        exit_instant_utc=instant,
        exit_spot_price_usd=spot_bar.open_usd,
        exit_perp_price_usd=perp_bar.open_usd,
        spot_exit_notional_usd=spot_notional,
        perp_exit_notional_usd=perp_notional,
        spot_exit_fee_usd=spot_cost.total,
        perp_exit_fee_usd=perp_cost.total,
        closed_quantity=quantity,
        residual_quantity=residual,
        participation_median_hourly_quote_volume=median,
        participation_cap_notional_usd=cap_notional,
        capped=capped,
    )


def carry_ledger_flows(
    open_state: CarryOpen,
    close_state: CarryClose,
    payments: Sequence[CarryPayment],
) -> CarryLedgerFlows:
    """The pair's P&L decomposition on the committed-capital denominator ([G p.16], PD16 v2).

    ``spot price P&L = q.(exit - entry)``, ``perp price P&L = (-q).(exit - entry)``, the basis is
    the spot-perp price difference at exit, funding is the held window's charges (positive = paid
    away) and costs are both legs' entry and exit costs (fee + half-spread + impact, PD10). ``q``
    is the quantity the close actually **traded** (``close_state.closed_quantity``): a close capped
    by PD27 realizes only the closed part, the residual stays open and is reported.
    """
    quantity = close_state.closed_quantity
    spot_pnl = quantity * (close_state.exit_spot_price_usd - open_state.spot_fill_price_usd)
    perp_pnl = -quantity * (close_state.exit_perp_price_usd - open_state.perp_fill_price_usd)
    funding = sum((payment.charged_d98_usd for payment in payments), Fraction(0))
    costs = open_state.entry_costs_usd + close_state.exit_costs_usd
    return CarryLedgerFlows(
        spot_leg_price_pnl_usd=spot_pnl,
        perp_leg_price_pnl_usd=perp_pnl,
        basis_change_usd=close_state.exit_perp_price_usd - close_state.exit_spot_price_usd,
        funding_usd=funding,
        costs_usd=costs,
        net_to_equity_usd=spot_pnl + perp_pnl - funding - costs,
        committed_capital_usd=open_state.committed_capital_pd16_usd,
    )


def funding_sum_text(payments: Sequence[CarryPayment]) -> ExactText:
    """The held window's total charge as text (positive = paid away; a record, not a decision)."""
    return exact_text(sum((payment.charged_d98_usd for payment in payments), Fraction(0)))


def _floor_to_lot(quantity: Fraction, lot_step: Fraction) -> Fraction:
    """Round a quantity toward zero to the lot step (PD9, "never over-trade").

    The magnitude is truncated and the sign re-applied (the ledger's
    ``costs.lot_round_toward_zero`` arithmetic); the D99 E-2 carried reading, whose re-derived pb5
    fixture values (commit 966ef46) are toward zero for negative quantities as well.
    """
    if lot_step <= 0:
        raise InputError("a lot step must be positive")
    magnitude = (abs(quantity) // lot_step) * lot_step
    return magnitude if quantity >= 0 else -magnitude


def carry_arms(inputs: BaselineInputs, *, perp_ids: Sequence[str]) -> Mapping[str, str]:
    """``perp instrument -> spot instrument`` for the carry arms ([G p.16]: BTC and ETH only)."""
    out: dict[str, str] = {}
    for perp_id in perp_ids:
        candidates = [
            instrument_id
            for instrument_id, terms in inputs.terms.items()
            if terms.is_spot and terms.symbol.startswith(inputs.terms_of(perp_id).symbol)
        ]
        if len(candidates) != 1:
            raise InputError(
                f"{perp_id}: expected exactly one matching spot leg, found {sorted(candidates)}"
            )
        out[perp_id] = candidates[0]
    return MappingProxyType(out)
