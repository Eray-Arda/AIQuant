"""The baseline report and the freeze ([G p.16] fields, [G p.20] packet, [G p.9] denominators).

[G p.16]: "For each rule show daily net account returns, gross P&L, funding, trading costs,
exposure, turnover, drawdown, missing-data decisions and eligible count. Evaluate 1x/2x/3x
execution-cost scenarios without selecting the most flattering window." [G p.20]'s minimum result
packet that applies to fixed baselines is included per baseline (cumulative equity, drawdown and
duration, worst day/week, daily mean and standard deviation, Sharpe **with its uncertainty**,
monthly return panels, long-only and short-only contributions, gross and net exposure, costs by
component, funding contribution, instrument concentration). Every ratio **names its denominator**
([G p.9]: one denominator per baseline, identical across Sharpe, drawdown and turnover).

The **freeze** ([G p.16]: "all three baselines ... saved before any agent search") is a manifest of
the spec hash, the code commit and each baseline's canonical output hash; the CLI prints it on every
run and ``--freeze`` writes it to ``reports/pb5/baseline_freeze.json``.

Nothing here computes a baseline rule: the modules in this package produce the books, and this
module turns them into the report the guide asks for. Every published number is exact (a string of a
``Fraction``); no float enters a report field.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from aiquant.crypto.baselines.aggregate import (
    BOUNDED_AGGREGATION_PRECISION,
    MAX_EXACT_AGGREGATION_DIGITS,
    Aggregation,
    Bounded,
    Exact,
    aggregate_text,
    derived_aggregation,
    exceeds_exact_limit,
    is_zero,
    ratio_minus_one,
    scale_aggregate,
    sum_aggregate,
)
from aiquant.crypto.baselines.carry import CarryClose, CarryLedgerFlows, CarryOpen, CarryPayment
from aiquant.crypto.baselines.exact import exact_number_list, exact_text, exact_text_list
from aiquant.crypto.baselines.panels import (
    BaselineInputs,
    TargetPrecision,
    significant_decimal_text,
)
from aiquant.crypto.baselines.trend import TrendAccount, TrendExecution
from aiquant.crypto.baselines.venue_benchmark import LABELS, VenueBenchmark, assert_labels
from aiquant.crypto.baselines.xsmom import XsmomAccount
from aiquant.crypto.ledger.errors import InputError

__all__ = [
    "ANNUALIZATION",
    "ENDURING_RULE",
    "EXCEPTIONS",
    "PACKET_FIELDS",
    "REPORT_FIELDS",
    "BaselineFreeze",
    "BaselinePacket",
    "BaselineReport",
    "BaselineSource",
    "MissingDecision",
    "baseline_report",
    "carry_source",
    "freeze_manifest",
    "max_drawdown",
    "monthly_panel",
    "render_markdown",
    "sharpe_with_uncertainty",
    "trend_source",
    "venue_benchmark_source",
    "write_report",
    "xsmom_source",
]

#: [G p.16]'s per-baseline field list (the keys every baseline's record carries).
REPORT_FIELDS: Final[tuple[str, ...]] = (
    "daily_net_account_returns",
    "gross_pnl",
    "funding",
    "trading_costs",
    "exposure",
    "turnover",
    "drawdown",
    "missing_data_decisions",
    "eligible_count",
    "cost_scenarios",
)

#: [G p.20]'s minimum packet fields that apply to fixed baselines.
PACKET_FIELDS: Final[tuple[str, ...]] = (
    "cumulative_equity",
    "maximum_drawdown_and_duration",
    "worst_day_and_week",
    "daily_mean_and_standard_deviation",
    "sharpe_with_uncertainty",
    "monthly_return_panels",
    "long_only_and_short_only_contributions",
    "gross_and_net_exposure",
    "turnover",
    "costs_by_component",
    "funding_contribution",
    "instrument_concentration",
)

#: [G p.20]: the crypto annualization convention (daily mean x 365; the frequency convention and the
#: sample length are reported beside every metric).
ANNUALIZATION: Final = (
    "daily mean x 365 ([G p.20]; specs/crypto_spec.yaml baselines.baseline_annualization); the "
    "frequency convention (daily), the sample length and the first-order autocorrelation are "
    "reported beside every metric"
)

#: The open exceptions that must appear on the report's first page and in the appendix ([G p.34]).
EXCEPTIONS: Final[tuple[Mapping[str, str], ...]] = (
    MappingProxyType(
        {
            "id": "E4",
            "missing_evidence": "no point-in-time market-cap panel and no author sample or code",
            "claim_prevented": "exact Liu-Tsyvinski-Wu replication",
            "work_still_permitted": (
                "the venue engine's own baselines, labelled VENUE ADAPTATION with venue, sample "
                "and spec version"
            ),
            "fallback": "report the xsmom as a project adaptation, never as the LTW factor",
            "closure_condition": "a trustworthy point-in-time market-cap panel or the author data",
        }
    ),
    MappingProxyType(
        {
            "id": "E5",
            "missing_evidence": "no sub-hourly bars are acquired in 0B",
            "claim_prevented": "fine-grained fill and delay realism",
            "work_still_permitted": "the PD20 bar-level delay stress and the baseline execution",
            "fallback": "the declared PD20 fill instant and the 1x/2x/3x cost scenarios",
            "closure_condition": "sub-hourly data acquired and the realistic replay run",
        }
    ),
)

#: [G p.36] verbatim: every reported return must connect to a known data version, a permitted
#: decision, an actual simulated holding and a recorded selection history.
ENDURING_RULE: Final = (
    "every reported return must connect to a known data version, a permitted decision, an actual "
    "simulated holding and a recorded selection history ([G p.36])"
)


@dataclass(frozen=True)
class MissingDecision:
    """One [G p.16] missing-data decision: what was skipped and why ([G p.7] vocabulary)."""

    day: date
    instrument_id: str
    reason_code: str

    def as_mapping(self) -> Mapping[str, str]:
        """A JSON-safe record of the decision."""
        return MappingProxyType(
            {
                "day": self.day.isoformat(),
                "instrument_id": self.instrument_id,
                "reason_code": self.reason_code,
            }
        )


@dataclass(frozen=True)
class BaselineSource:
    """One baseline's report inputs: the daily series, the costs and the contributions.

    ``contributions[day][instrument]`` is that instrument's signed P&L **as a fraction of the
    baseline's denominator**, so the long-only and short-only contributions and the instrument
    concentration are sums over the same numbers and cannot disagree with the account change.
    """

    name: str
    label: str
    denominator_usd: Fraction
    denominator_label: str
    precision_text: str
    days: tuple[date, ...]
    net_returns: tuple[Fraction, ...]
    no_cost_returns: tuple[Fraction, ...]
    gross_pnl_usd: tuple[Fraction, ...]
    funding_usd: tuple[Fraction, ...]
    trading_costs_usd: tuple[Fraction, ...]
    gross_exposure: tuple[Fraction, ...]
    net_exposure: tuple[Fraction, ...]
    turnover: tuple[Fraction, ...]
    #: The account's own equity at the start of the series (the level the P&L flows move) and its
    #: closing equity per day: ``equity_usd[i] = equity_usd[i-1] + gross_pnl_i - funding_i -
    #: costs_i`` with ``equity_usd[0]`` seeded from ``starting_equity_usd``. The [G p.20] packet's
    #: equity, drawdown and monthly metrics read **this** path, so the report can never present a
    #: constant-denominator arithmetic series as the account equity.
    starting_equity_usd: Fraction = Fraction(0)
    equity_usd: tuple[Fraction, ...] = ()
    cost_components: Mapping[date, Mapping[str, Fraction]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    cost_scenarios: Mapping[str, tuple[Fraction, ...]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    contributions: Mapping[date, Mapping[str, Fraction]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    eligible_counts: Mapping[date, int] = field(default_factory=lambda: MappingProxyType({}))
    missing_data: tuple[MissingDecision, ...] = ()
    signed_exposure: Mapping[date, Mapping[str, Fraction]] = field(
        default_factory=lambda: MappingProxyType({})
    )

    def __post_init__(self) -> None:
        lengths = {
            len(self.days),
            len(self.net_returns),
            len(self.no_cost_returns),
            len(self.gross_pnl_usd),
            len(self.funding_usd),
            len(self.trading_costs_usd),
            len(self.gross_exposure),
            len(self.net_exposure),
            len(self.turnover),
        }
        if len(lengths) != 1:
            raise InputError(
                f"{self.name}: every daily series must have the same length, got {sorted(lengths)}"
            )
        if self.denominator_usd <= 0:
            raise InputError(f"{self.name}: a denominator must be positive ([G p.9])")
        if any(later <= earlier for earlier, later in pairwise(self.days)):
            raise InputError(f"{self.name}: the report days must be strictly increasing")
        if len(self.equity_usd) != len(self.days):
            raise InputError(
                f"{self.name}: the equity path must carry one closing value per day "
                f"(got {len(self.equity_usd)} for {len(self.days)} days)"
            )
        running = self.starting_equity_usd
        for index, (day, equity) in enumerate(zip(self.days, self.equity_usd, strict=True)):
            running = (
                running
                + self.gross_pnl_usd[index]
                - self.funding_usd[index]
                - (self.trading_costs_usd[index])
            )
            if running != equity:
                # the offending values are rendered through the class-7 route: on a full-span run a
                # raw f-string of either would raise the very int-to-str ValueError this refusal is
                # meant to report (a >1000-digit value is never converted to text)
                raise InputError(
                    f"{self.name} {day.isoformat()}: the reported equity path does not reconcile "
                    f"with its own P&L flows ({exact_text(equity)} != {exact_text(running)}); the "
                    "[G p.17] identity must hold on every record"
                )

    def as_mapping(self) -> Mapping[str, object]:
        """The [G p.16] per-baseline fields (exact fractions as strings, or their published forms).

        Every exact series goes through :func:`~aiquant.crypto.baselines.exact.exact_text`: a
        full-span value whose exact fraction is longer than the established limit is published as
        its digest (`the class-7 rule <aiquant.crypto.baselines.exact>`), so the report stays small
        and the two runs of the pair byte-compare; values under the limit render exactly as before.

        The four **consumed** per-day series (``daily_net_account_returns``,
        ``no_cost_daily_net_returns``, ``funding``, ``trading_costs``) and every ``cost_scenarios``
        scenario go through :func:`~aiquant.crypto.baselines.exact.exact_number` instead: above the
        limit they carry the encoded readable form (`{"decimal", "decimal_is_exact",
        "fraction_chars", "fraction_sha256"}`, the exact shape C0b's MERNE reader accepts and
        re-verifies), because C0b's MERNE reader (PD46) reads those series as **numbers**
        off the frozen report (the controller's ruling, 2026-10-12, option (b)). The digest keeps
        the entry injective, so the pair still byte-compares.
        """
        return MappingProxyType(
            {
                "daily_net_account_returns": exact_number_list(self.net_returns),
                "no_cost_daily_net_returns": exact_number_list(self.no_cost_returns),
                "gross_pnl": exact_text_list(self.gross_pnl_usd),
                "funding": exact_number_list(self.funding_usd),
                "trading_costs": exact_number_list(self.trading_costs_usd),
                "exposure": {
                    "gross": exact_text_list(self.gross_exposure),
                    "net": exact_text_list(self.net_exposure),
                },
                "turnover": exact_text_list(self.turnover),
                "drawdown": _drawdown_mapping(self.net_returns),
                "missing_data_decisions": [dict(item.as_mapping()) for item in self.missing_data],
                "eligible_count": {
                    day.isoformat(): count for day, count in sorted(self.eligible_counts.items())
                },
                "cost_scenarios": {
                    name: exact_number_list(values)
                    for name, values in sorted(self.cost_scenarios.items())
                },
                "costs_by_component": {
                    name: aggregate_text(value)
                    for name, value in sorted(_costs_by_component(self.cost_components).items())
                },
                "equity_usd": exact_text_list(self.equity_usd),
                "starting_equity_usd": exact_text(self.starting_equity_usd),
                "denominator_usd": exact_text(self.denominator_usd),
                "denominator_label": self.denominator_label,
                "label": self.label,
                "precision": self.precision_text,
            }
        )


@dataclass(frozen=True)
class BaselinePacket:
    """The [G p.20] packet fields of one baseline, every ratio with its denominator named.

    Every field below that is a **cross-day aggregate** carries the gated aggregation layer's
    value (``aiquant.crypto.baselines.aggregate``): an exact ``Fraction`` while its operands stay
    under the declared digit limit, a :class:`~aiquant.crypto.baselines.aggregate.Bounded` reading
    above it. ``worst_day`` and the per-day series stay exact ``Fraction`` values in both modes
    (they are selections and records, not aggregates).
    """

    name: str
    denominator_usd: Fraction
    denominator_label: str
    starting_equity_usd: Fraction
    cumulative_equity_usd: Fraction
    cumulative_return: Exact
    #: The [G p.16] "daily net account returns" summed on the named constant denominator: an
    #: arithmetic series retained for comparison (R-9's reading), labelled and never presented as
    #: the account equity (whose path is ``cumulative_equity_usd``).
    arithmetic_constant_denominator_return: Exact
    max_drawdown: Exact
    max_drawdown_duration_days: int
    max_drawdown_start: date | None
    max_drawdown_end: date | None
    worst_day: Fraction
    worst_day_date: date | None
    worst_week: Exact
    worst_week_start: date | None
    daily_mean: Exact
    daily_std: Exact
    annual_mean: Exact
    sharpe: Exact
    sharpe_stderr: Exact
    n_days: int
    autocorrelation_1: Exact
    monthly_returns: Mapping[str, Exact]
    long_contribution: Exact
    short_contribution: Exact
    turnover: Exact
    costs_by_component: Mapping[str, Exact]
    funding_contribution: Exact
    instrument_concentration: Mapping[str, Mapping[str, object]]
    cost_scenarios: Mapping[str, Exact]

    def as_mapping(self) -> Mapping[str, object]:
        """A JSON-safe record of the packet (exact fractions as strings, or their published forms).

        The packet's ratios are read from the account equity path, so on the full-span run several
        of them carry hundreds of thousands of digits; every fraction is rendered through
        :func:`~aiquant.crypto.baselines.exact.exact_text` (`the class-7 rule
        <aiquant.crypto.baselines.exact>`) and every bounded aggregate through
        :func:`~aiquant.crypto.baselines.aggregate.aggregate_text` (its reading plus the
        ``aggregation`` record naming the mode and the precision), the readable rendering staying
        in the markdown. A packet whose operands all stay under the limit renders exactly what it
        rendered before the gated layer existed.
        """
        return MappingProxyType(
            {
                "cumulative_equity": {
                    "usd": exact_text(self.cumulative_equity_usd),
                    "return": aggregate_text(self.cumulative_return),
                    "starting_equity_usd": exact_text(self.starting_equity_usd),
                    "denominator_usd": exact_text(self.denominator_usd),
                    "denominator_label": self.denominator_label,
                    "basis": (
                        "the account's own equity path (every record's equity_end; the [G p.17] "
                        "identity closes on it)"
                    ),
                    "arithmetic_constant_denominator_return": aggregate_text(
                        self.arithmetic_constant_denominator_return
                    ),
                    "arithmetic_series_label": (
                        "[G p.16]'s daily net account returns summed on the named constant "
                        "denominator (R-9); an arithmetic comparison series, never the account "
                        "equity"
                    ),
                },
                "maximum_drawdown_and_duration": {
                    "max_drawdown": aggregate_text(self.max_drawdown),
                    "duration_days": self.max_drawdown_duration_days,
                    "start": self.max_drawdown_start.isoformat()
                    if self.max_drawdown_start
                    else None,
                    "end": self.max_drawdown_end.isoformat() if self.max_drawdown_end else None,
                    "denominator": "the net account return series on the named denominator",
                },
                "worst_day_and_week": {
                    "worst_day": exact_text(self.worst_day),
                    "worst_day_date": self.worst_day_date.isoformat()
                    if self.worst_day_date
                    else None,
                    "worst_week": aggregate_text(self.worst_week),
                    "worst_week_start": self.worst_week_start.isoformat()
                    if self.worst_week_start
                    else None,
                },
                "daily_mean_and_standard_deviation": {
                    "mean": aggregate_text(self.daily_mean),
                    "std": aggregate_text(self.daily_std),
                    "frequency_convention": "daily (the primary inference unit, [G p.16])",
                    "annualization": ANNUALIZATION,
                    "annual_mean": aggregate_text(self.annual_mean),
                    "n_days": self.n_days,
                },
                "sharpe_with_uncertainty": {
                    "sharpe": aggregate_text(self.sharpe),
                    "stderr": aggregate_text(self.sharpe_stderr),
                    "n_days": self.n_days,
                    "annualization": "annual_mean / (daily_std . sqrt(365))",
                    "stderr_derivation": (
                        "sqrt(annualization / n_days): the annualized mean's standard error "
                        "(daily_std/sqrt(n)) divided by the same daily_std; no fitted constant"
                    ),
                    "autocorrelation_1": aggregate_text(self.autocorrelation_1),
                    "denominator_label": self.denominator_label,
                },
                "monthly_return_panels": {
                    key: aggregate_text(value)
                    for key, value in sorted(self.monthly_returns.items())
                },
                "long_only_and_short_only_contributions": {
                    "long": aggregate_text(self.long_contribution),
                    "short": aggregate_text(self.short_contribution),
                    "basis": "signed per-instrument contributions over the same denominator",
                },
                "gross_and_net_exposure": {
                    "denominator_label": self.denominator_label,
                },
                "turnover": {
                    "total": aggregate_text(self.turnover),
                    "definition": "sum |target - pretrade| per rebalance ([G p.18])",
                },
                "costs_by_component": {
                    key: aggregate_text(value)
                    for key, value in sorted(self.costs_by_component.items())
                },
                "funding_contribution": {
                    "total": aggregate_text(self.funding_contribution),
                    "sign": "positive = paid away ([G p.16])",
                },
                "instrument_concentration": {
                    key: dict(value) for key, value in sorted(self.instrument_concentration.items())
                },
                "cost_scenarios_totals": {
                    key: aggregate_text(value) for key, value in sorted(self.cost_scenarios.items())
                },
            }
        )


def _drawdown_mapping(returns: Sequence[Fraction]) -> Mapping[str, object]:
    """The drawdown record of a return series (nested inside the [G p.16] field list).

    The drawdown is read off the compounded return series, so on the full-span run it is as long
    as the equity it is measured on. The compounding and the drawdown's own ratios are gated
    (``aiquant.crypto.baselines.aggregate``): below the operand limit the exact route renders
    through :func:`~aiquant.crypto.baselines.exact.exact_text` exactly as before, above it the
    record publishes a bounded reading with its ``aggregation`` record.
    """
    equity = _equity_curve(returns)
    drawdown, duration, start, end = max_drawdown(equity)
    return MappingProxyType(
        {
            "max_drawdown": aggregate_text(drawdown),
            "max_drawdown_duration_days": str(duration),
            "start": start.isoformat() if start else "",
            "end": end.isoformat() if end else "",
        }
    )


def _costs_by_component(
    components: Mapping[date, Mapping[str, Fraction]],
) -> Mapping[str, Exact]:
    """The totals of the fee / half-spread / impact components ([G p.18, p.20]).

    Each component's total is one gated cross-day sum (``sum_aggregate``): below the operand limit
    it is the pre-existing exact sum over the same values in the same day order, above it a
    bounded reading at the declared precision.
    """
    values: dict[str, list[Fraction]] = {}
    for day_components in components.values():
        for name, value in day_components.items():
            values.setdefault(name, []).append(value)
    return MappingProxyType(
        {name: sum_aggregate(tuple(items)) for name, items in sorted(values.items())}
    )


def _equity_curve(returns: Sequence[Fraction]) -> tuple[Fraction | Decimal, ...]:
    """The cumulative equity factor of a return series (starting at 1).

    One running product over the returns: exact below the operand limit (the pre-existing
    expression ``out[-1] * (1 + value)``), accumulated in decimal arithmetic at the declared
    precision above it. The mode is fixed from the series' own returns before the fold starts.
    """
    aggregation = Aggregation.for_values(returns)
    one = aggregation.one()
    out: list[Fraction | Decimal] = [one]
    for value in returns:
        out.append(aggregation.mul(out[-1], aggregation.add(one, value)))
    return tuple(out)


def max_drawdown(
    equity: Sequence[Fraction | Decimal], *, aggregation: Aggregation | None = None
) -> tuple[Exact, int, date | None, date | None]:
    """The maximum drawdown, its duration in steps and its peak/trough indices as dates.

    ``equity`` is the *value* series (an equity curve); the duration is the number of steps between
    the peak and the trough, and the dates are returned when the caller passes a series whose index
    is a day sequence (the caller maps them; here the indices are returned as ``None``-safe days via
    :func:`max_drawdown_days`).

    The drawdown's ratios ``1 - value/peak`` are one aggregate: ``aggregation`` fixes their mode
    (the caller passes the mode of the series it already scanned, e.g. :func:`_equity_curve`'s own
    returns); when it is omitted the mode is read from ``equity`` itself. Every comparison the
    loop makes runs on that mode's own numbers.
    """
    if aggregation is None:
        aggregation = Aggregation.for_values(equity)
    if not equity:
        return aggregation.wrap(aggregation.zero()), 0, None, None
    one = aggregation.one()
    peak = aggregation.convert(equity[0])
    peak_index = 0
    worst: Fraction | Decimal = aggregation.zero()
    worst_peak = 0
    worst_trough = 0
    for index, value in enumerate(equity):
        current = aggregation.convert(value)
        if current > peak:
            peak = current
            peak_index = index
        drawdown = aggregation.sub(one, aggregation.div(current, peak))
        if drawdown > worst:
            worst = drawdown
            worst_peak = peak_index
            worst_trough = index
    return aggregation.wrap(worst), worst_trough - worst_peak, None, None


def max_drawdown_days(
    equity: Sequence[Fraction | Decimal],
    days: Sequence[date],
    *,
    aggregation: Aggregation | None = None,
) -> tuple[Exact, int, date | None, date | None]:
    """The maximum drawdown with its peak and trough **days** (the [G p.20] packet field).

    Gated exactly like :func:`max_drawdown`: the ratios are one aggregate over the equity path and
    the comparisons (which pick the peak day and the trough day) run on the same mode's numbers.
    """
    if len(equity) != len(days) + 1:
        raise InputError("an equity curve needs one value per day plus the starting value")
    if aggregation is None:
        aggregation = Aggregation.for_values(equity)
    one = aggregation.one()
    peak = aggregation.convert(equity[0])
    peak_day = days[0] if days else None
    worst: Fraction | Decimal = aggregation.zero()
    worst_peak: date | None = None
    worst_trough: date | None = None
    for index, value in enumerate(equity):
        current = aggregation.convert(value)
        if current > peak:
            peak = current
            peak_day = days[index - 1] if index else (days[0] if days else None)
        drawdown = aggregation.sub(one, aggregation.div(current, peak))
        if drawdown > worst:
            worst = drawdown
            worst_peak = peak_day
            worst_trough = days[index - 1] if index else (days[0] if days else None)
    duration = 0 if worst_peak is None or worst_trough is None else (worst_trough - worst_peak).days
    return aggregation.wrap(worst), duration, worst_peak, worst_trough


def _sqrt_aggregate(value: Exact, aggregation: Aggregation) -> Exact:
    """The square root of an aggregate: the exact route below the limit, the declared precision
    above it (``Decimal.sqrt`` under an explicit local context)."""
    if not isinstance(value, Bounded):
        return _sqrt_fraction(value)
    return aggregation.wrap(aggregation.root(value))


def daily_mean_std(returns: Sequence[Fraction]) -> tuple[Exact, Exact]:
    """The arithmetic daily mean and the population standard deviation (D102's estimator).

    Both statistics are one aggregate each over the same series: their mode is fixed from the
    returns before either fold starts (one conversion per return, reused by the variance's sum of
    squares), and in the exact mode the expressions are the pre-existing ones. The standard
    deviation of a non-square variance is the exact route's 25-digit decimal below the limit and
    the declared precision's square root above it.
    """
    if not returns:
        return Fraction(0), Fraction(0)
    count = len(returns)
    aggregation = Aggregation.for_values(returns)
    values = [aggregation.convert(value) for value in returns]
    mean = aggregation.wrap(aggregation.div(aggregation.sum(values), count))
    variance = aggregation.div(
        aggregation.sum(aggregation.square(aggregation.sub(value, mean)) for value in values), count
    )
    return mean, _sqrt_aggregate(aggregation.wrap(variance), aggregation)


def _sqrt_fraction(value: Fraction) -> Fraction:
    """The exact square root of a perfect square, else the same value (a record-level stand-in).

    The standard deviation of a real series is irrational in general; the report publishes it as a
    decimal through :func:`aiquant.crypto.baselines.panels.significant_decimal_text`. When the
    variance is not a perfect square this returns the variance's own decimal as a ``Fraction``-free
    path is not possible, so the caller compares the *decimal text*: the value returned here is the
    closest rational with a bounded denominator (never used to decide anything).
    """
    if value == 0:
        return Fraction(0)
    numerator_root = _integer_sqrt(value.numerator)
    denominator_root = _integer_sqrt(value.denominator)
    if numerator_root * numerator_root == value.numerator and (
        denominator_root * denominator_root == value.denominator
    ):
        return Fraction(numerator_root, denominator_root)
    # not a perfect square: publish a 25-digit decimal as a Fraction of a power of ten
    from decimal import Decimal, localcontext

    with localcontext() as context:
        context.prec = 60
        root = (Decimal(value.numerator) / Decimal(value.denominator)).sqrt()
        quantized = root.quantize(Decimal(1).scaleb(-25))
        return Fraction(quantized)


def _integer_sqrt(value: int) -> int:
    if value < 0:
        raise InputError("a square root needs a non-negative integer")
    return int(value**0.5) if value < 2**52 else _isqrt_exact(value)


def _isqrt_exact(value: int) -> int:  # pragma: no cover - large integers only
    import math

    return math.isqrt(value)


def sharpe_with_uncertainty(
    returns: Sequence[Fraction], *, annualization: int = 365
) -> tuple[Exact, Exact, Exact, Exact]:
    """``(mean, std, sharpe, stderr)`` with the mean's and Sharpe's annualization stated ([G p.20]).

    The Sharpe ratio is ``annual_mean / (daily_std . sqrt(annualization))``; its standard error is
    ``sqrt(annualization / n_days)``, which is the annualized mean's own standard error
    (``daily_std/sqrt(n)``) divided by the same ``daily_std`` - an algebraic consequence, not a
    fitted constant.

    The mean and the standard deviation are :func:`daily_mean_std`'s own aggregates; the Sharpe
    ratio is one derived aggregate of them (the same expression as before in the exact mode, the
    declared precision above it). The standard error depends on the count alone and stays the
    exact 25-digit value in both modes.
    """
    if not returns:
        raise InputError("a Sharpe ratio needs at least one observation")
    mean, std = daily_mean_std(returns)
    count = len(returns)
    if is_zero(std):
        return mean, std, Fraction(0), Fraction(0)
    root = _sqrt_fraction(Fraction(annualization))
    aggregation = derived_aggregation(mean, std)
    sharpe = aggregation.wrap(
        aggregation.div(aggregation.mul(mean, Fraction(annualization)), aggregation.mul(std, root))
    )
    stderr = _sqrt_fraction(Fraction(annualization, count))
    return mean, std, sharpe, stderr


def first_autocorrelation(returns: Sequence[Fraction]) -> Exact:
    """The first-order autocorrelation of a return series (reported beside every metric).

    The two sums (the lag-one cross products and the squares) are aggregates of the series: below
    the operand limit they are the pre-existing exact expressions, above it they accumulate at the
    declared precision, and the final ratio is a derived aggregate of the two sums.
    """
    if len(returns) < 3:
        return Fraction(0)
    mean, _ = daily_mean_std(returns)
    aggregation = derived_aggregation(mean, *returns)
    values = [aggregation.convert(value) for value in returns]
    numerator = aggregation.sum(
        aggregation.mul(
            aggregation.sub(values[index], mean), aggregation.sub(values[index + 1], mean)
        )
        for index in range(len(values) - 1)
    )
    denominator = aggregation.sum(
        aggregation.square(aggregation.sub(value, mean)) for value in values
    )
    if denominator == 0:
        return Fraction(0)
    return aggregation.wrap(aggregation.div(numerator, denominator))


def _account_returns(source: BaselineSource) -> tuple[Fraction, ...]:
    """The account's own daily returns ``equity_k/equity_{k-1} - 1`` ([G p.20] daily statistics)."""
    returns: list[Fraction] = []
    previous = source.starting_equity_usd
    for equity in source.equity_usd:
        if previous == 0:  # pragma: no cover - a zero equity has no return
            raise InputError(f"{source.name}: a zero equity has no daily return")
        returns.append(equity / previous - 1)
        previous = equity
    return tuple(returns)


def monthly_panel(days: Sequence[date], returns: Sequence[Fraction]) -> Mapping[str, Exact]:
    """The monthly return panel: each ``YYYY-MM``'s compounded net return ([G p.20]).

    One running product per month, all in the panel's single mode (fixed from the returns before
    the fold starts): below the operand limit the pre-existing expressions, above it the declared
    precision.
    """
    if len(days) != len(returns):
        raise InputError("the monthly panel needs one day per return")
    aggregation = Aggregation.for_values(returns)
    one = aggregation.one()
    grouped: dict[str, Fraction | Decimal] = {}
    for day, value in zip(days, returns, strict=True):
        key = f"{day.year:04d}-{day.month:02d}"
        grouped[key] = aggregation.mul(grouped.get(key, one), aggregation.add(one, value))
    return MappingProxyType(
        {
            key: aggregation.wrap(aggregation.sub(value, one))
            for key, value in sorted(grouped.items())
        }
    )


def monthly_panel_from_equity(
    days: Sequence[date], equity: Sequence[Fraction | Decimal]
) -> Mapping[str, Exact]:
    """The monthly panel of the **account equity path** ([G p.20], account-consistent).

    Each ``YYYY-MM``'s return is ``equity(month end)/equity(month start) - 1`` read straight off the
    account path, so the panel compounds to the reported cumulative equity exactly. Each month's
    ratio is one aggregate of the panel's single mode (fixed from the equity path before the loop
    starts): the pre-existing exact expression below the operand limit, the declared precision
    above it.

    Raises:
        InputError: the equity path does not carry one value per day plus the starting value.
    """
    if len(equity) != len(days) + 1:
        raise InputError("an equity curve needs one value per day plus the starting value")
    aggregation = Aggregation.for_values(equity)
    grouped: dict[str, Fraction | Decimal] = {}
    start_value = equity[0]
    current_month = f"{days[0].year:04d}-{days[0].month:02d}" if days else ""
    for index, day in enumerate(days):
        key = f"{day.year:04d}-{day.month:02d}"
        if key != current_month:
            grouped[current_month] = aggregation.sub(
                aggregation.div(equity[index], start_value), aggregation.one()
            )
            current_month = key
            start_value = equity[index]
    if days:
        grouped[current_month] = aggregation.sub(
            aggregation.div(equity[-1], start_value), aggregation.one()
        )
    return MappingProxyType(
        {key: aggregation.wrap(value) for key, value in sorted(grouped.items())}
    )


def worst_week_from_equity(
    days: Sequence[date], equity: Sequence[Fraction | Decimal]
) -> tuple[Exact, date | None]:
    """The worst rolling seven-day return of the account equity path ([G p.20] "worst week").

    The windows' ratios are one aggregate of the panel's single mode (fixed from the equity path
    before the loop starts); the comparison that picks the worst window runs on that mode's own
    numbers. Below the operand limit this is the pre-existing exact loop.

    Raises:
        InputError: the equity path does not carry one value per day plus the starting value.
    """
    if len(equity) != len(days) + 1:
        raise InputError("an equity curve needs one value per day plus the starting value")
    aggregation = Aggregation.for_values(equity)
    if len(days) < 7:
        return Fraction(0), None
    worst: Fraction | Decimal = aggregation.zero()
    worst_start: date | None = None
    for start in range(len(days) - 6):
        product = aggregation.sub(
            aggregation.div(equity[start + 7], equity[start]), aggregation.one()
        )
        if product < worst:
            worst = product
            worst_start = days[start]
    return aggregation.wrap(worst), worst_start


def worst_week(days: Sequence[date], returns: Sequence[Fraction]) -> tuple[Exact, date | None]:
    """The worst rolling seven-day compounded return over the series ([G p.20] "worst week").

    The window products are one aggregate of the series' single mode (fixed from the returns
    before the loop starts): the pre-existing exact expression below the operand limit, the
    declared precision above it.
    """
    if not days:
        return Fraction(0), None
    aggregation = Aggregation.for_values(returns)
    one = aggregation.one()
    worst: Fraction | Decimal = aggregation.zero()
    worst_start: date | None = None
    for start in range(len(days)):
        window = [
            value
            for index, value in enumerate(returns)
            if start <= index < start + 7 and days[index] >= days[start]
        ]
        if len(window) < 7:
            break
        product = one
        for value in window:
            product = aggregation.mul(product, aggregation.add(one, value))
        difference = aggregation.sub(product, one)
        if difference < worst:
            worst = difference
            worst_start = days[start]
    return aggregation.wrap(worst), worst_start


def _contains_bounded_record(node: object) -> bool:
    """Whether a rendered report document carries any bounded aggregate's ``aggregation`` record."""
    if isinstance(node, Mapping):
        record = node.get("aggregation")
        if isinstance(record, Mapping) and record.get("mode") == "bounded":
            return True
        return any(_contains_bounded_record(value) for value in node.values())
    if isinstance(node, (list, tuple)):
        return any(_contains_bounded_record(value) for value in node)
    return False


def bounded_aggregation_note() -> Mapping[str, object]:
    """The report-level note published only when at least one bounded aggregate was produced.

    It names the two declared contract values (the exact-aggregation digit limit and the bounded
    precision) and states what the bounded records mean: at fixture scale and anywhere the
    operands stay under the limit no bounded aggregate exists, so this key is absent and the
    report keeps every byte it had.
    """
    return MappingProxyType(
        {
            "mode": "bounded",
            "max_exact_aggregation_digits": MAX_EXACT_AGGREGATION_DIGITS,
            "precision": BOUNDED_AGGREGATION_PRECISION,
            "note": (
                "at least one cross-day aggregate in this report was accumulated in decimal "
                "arithmetic at the declared precision because one of its operands exceeded the "
                "exact-aggregation digit limit; every aggregate carrying an 'aggregation' record "
                "is such a bounded reading (never an exact value), every aggregate without one is "
                "exact, and the per-day records and their digests are untouched"
            ),
        }
    )


@dataclass(frozen=True)
class BaselineReport:
    """The whole report: the header, every baseline's [G p.16] fields, the [G p.20] packets."""

    header: Mapping[str, Any]
    sources: Mapping[str, BaselineSource]
    packets: Mapping[str, BaselinePacket]
    #: [G p.15]'s additional simple comparators (BTC buy-and-hold, cash), carried in the delivered
    #: report beside the baselines so the comparators are never dead code.
    comparators: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    @property
    def label_set(self) -> Mapping[str, str]:
        """The label vocabulary (always checked against [G p.15]'s forbidden string)."""
        return LABELS

    def as_mapping(self) -> Mapping[str, Any]:
        """The complete JSON-safe report (deterministic: sorted keys, exact strings).

        A report that produced at least one bounded aggregate carries the report-level
        ``aggregation`` note beside its sections (:func:`bounded_aggregation_note`); a report whose
        operands all stay under the digit limit gains no key and no byte.
        """
        document: dict[str, Any] = {
            "header": dict(self.header),
            "baselines": {
                name: dict(source.as_mapping()) for name, source in sorted(self.sources.items())
            },
            "packets": {
                name: dict(packet.as_mapping()) for name, packet in sorted(self.packets.items())
            },
            "labels": dict(LABELS),
            "forbidden_label_absent": all(
                "total crypto market" not in text.lower() for text in LABELS.values()
            ),
            "comparators": dict(self.comparators),
            "exceptions": [dict(item) for item in EXCEPTIONS],
            "enduring_rule": ENDURING_RULE,
        }
        if _contains_bounded_record(document):
            document["aggregation"] = dict(bounded_aggregation_note())
        return MappingProxyType(document)


def baseline_report(
    *,
    header: Mapping[str, Any],
    sources: Sequence[BaselineSource],
    comparators: Mapping[str, Any] | None = None,
) -> BaselineReport:
    """Assemble the report: the header, the [G p.16] fields and the [G p.20] packets.

    ``comparators`` carries [G p.15]'s additional simple comparators (the BTC buy-and-hold
    two-point return and the zero-yield cash series) so the delivered report never drops them.

    Raises:
        InputError: the label set carries the forbidden string ([G p.15]) or two sources share a
            name.
    """
    assert_labels(LABELS)
    by_name: dict[str, BaselineSource] = {}
    for source in sources:
        if source.name in by_name:
            raise InputError(f"duplicate baseline name {source.name!r}")
        by_name[source.name] = source
    packets = {name: baseline_packet(source) for name, source in by_name.items()}
    return BaselineReport(
        header=MappingProxyType(dict(header)),
        sources=MappingProxyType(by_name),
        packets=MappingProxyType(packets),
        comparators=MappingProxyType(dict(comparators or {})),
    )


def baseline_packet(source: BaselineSource) -> BaselinePacket:
    """The [G p.20] packet of one baseline ([G p.9]: one denominator for every ratio).

    Every account metric (cumulative equity, drawdown, worst week, the monthly panel, the daily
    mean/sd/Sharpe) reads the source's **account equity path** and its daily account returns
    ``equity_k/equity_{k-1} - 1``; the [G p.16] constant-denominator series is carried beside them,
    labelled, so a compounded arithmetic series is never presented as account equity.

    Every cross-day aggregate here (the drawdown over the equity path, the daily statistics, the
    worst week, the monthly panel, the contribution split, the cost-component totals, the
    constant-denominator return / turnover / funding sums and the compounded cost scenarios) is
    gated by :mod:`aiquant.crypto.baselines.aggregate`: below the operand digit limit each is the
    pre-existing exact expression, above it a bounded reading at the declared precision. The
    per-day series themselves are never recomputed in bounded arithmetic - the worst day's own
    value and date stay exact (a selection by comparison, which is free at any size).
    """
    returns = _account_returns(source)
    equity = (source.starting_equity_usd, *source.equity_usd)
    drawdown, duration, drawdown_start, drawdown_end = max_drawdown_days(equity, source.days)
    if returns:
        mean, std, sharpe, stderr = sharpe_with_uncertainty(returns)
    else:
        # a series with no observation (a comparator with no comparison day) has no ratio: the
        # packet reports zeros and n_days = 0 rather than inventing a metric ([G p.7])
        mean = std = sharpe = stderr = Fraction(0)
    worst_day = min(returns) if returns else Fraction(0)
    worst_day_index = returns.index(worst_day) if returns else 0
    week, week_start = worst_week_from_equity(source.days, equity)
    long_contribution, short_contribution, concentration = _contributions(source)
    costs = _costs_by_component(source.cost_components)
    final_equity = equity[-1]
    return BaselinePacket(
        name=source.name,
        denominator_usd=source.denominator_usd,
        denominator_label=source.denominator_label,
        starting_equity_usd=source.starting_equity_usd,
        cumulative_equity_usd=final_equity,
        cumulative_return=(
            ratio_minus_one(final_equity, source.starting_equity_usd)
            if source.starting_equity_usd
            else Fraction(0)
        ),
        arithmetic_constant_denominator_return=sum_aggregate(source.net_returns),
        max_drawdown=drawdown,
        max_drawdown_duration_days=duration,
        max_drawdown_start=drawdown_start,
        max_drawdown_end=drawdown_end,
        worst_day=worst_day,
        worst_day_date=source.days[worst_day_index] if source.days else None,
        worst_week=week,
        worst_week_start=week_start,
        daily_mean=mean,
        daily_std=std,
        annual_mean=scale_aggregate(mean, 365),
        sharpe=sharpe,
        sharpe_stderr=stderr,
        n_days=len(returns),
        autocorrelation_1=first_autocorrelation(returns),
        monthly_returns=monthly_panel_from_equity(source.days, equity),
        long_contribution=long_contribution,
        short_contribution=short_contribution,
        turnover=sum_aggregate(source.turnover),
        costs_by_component=costs,
        funding_contribution=sum_aggregate(source.funding_usd),
        instrument_concentration=concentration,
        cost_scenarios={
            name: _compounded(values) for name, values in sorted(source.cost_scenarios.items())
        },
    )


def _compounded(returns: Sequence[Fraction]) -> Exact:
    """The compounded return of a scenario series: one gated running product (minus 1).

    Below the operand limit this is the pre-existing exact loop; above it the product accumulates
    at the declared precision (the cost-scenario totals are four full-span products, each as
    expensive as the whole equity path).
    """
    aggregation = Aggregation.for_values(returns)
    one = aggregation.one()
    product: Fraction | Decimal = one
    for value in returns:
        product = aggregation.mul(product, aggregation.add(one, value))
    return aggregation.wrap(aggregation.sub(product, one))


def _contributions(
    source: BaselineSource,
) -> tuple[Exact, Exact, Mapping[str, Mapping[str, object]]]:
    """The long/short contributions and the per-instrument concentration of one baseline.

    Each day's contribution map is signed P&L as a fraction of the denominator; a positive value is
    a long contribution and a negative one a short contribution, so "a failing leg cannot hide
    behind market direction" ([G p.20]).

    The published cell of each instrument is one cross-day aggregate (its contribution sum, its
    weight sum and the mean weight over its held days), and the long/short totals are two more;
    each aggregate's mode is decided from its **own** operands in a first pass (bit-length bounds
    only, no arithmetic) and fixed for its fold — an instrument's cell is bounded exactly when
    that instrument's own values exceed the limit, never because another instrument's do. Below
    the limit every fold is the pre-existing exact ``Fraction`` arithmetic; above it the cell
    carries a bounded reading with its ``aggregation`` record (``exact_text`` on the full-span run
    would be a digest of a quadratic-to-compute value).
    """
    exposures_by_day = source.signed_exposure
    contribution_bounded: dict[str, bool] = {}
    weight_bounded: dict[str, bool] = {}
    long_bounded = False
    short_bounded = False
    for day, contributions in source.contributions.items():
        exposures = exposures_by_day.get(day, {})
        for instrument_id, value in contributions.items():
            bounded = exceeds_exact_limit(value)
            contribution_bounded[instrument_id] = (
                contribution_bounded.get(instrument_id, False) or bounded
            )
            weight_bounded[instrument_id] = weight_bounded.get(
                instrument_id, False
            ) or exceeds_exact_limit(exposures.get(instrument_id, Fraction(0)))
            if value > 0:
                long_bounded = long_bounded or bounded
            elif value < 0:
                short_bounded = short_bounded or bounded
    contribution_aggregations = {
        instrument_id: (Aggregation.bounded() if bounded else Aggregation.exact())
        for instrument_id, bounded in contribution_bounded.items()
    }
    weight_aggregations = {
        instrument_id: (Aggregation.bounded() if bounded else Aggregation.exact())
        for instrument_id, bounded in weight_bounded.items()
    }
    long_aggregation = Aggregation.bounded() if long_bounded else Aggregation.exact()
    short_aggregation = Aggregation.bounded() if short_bounded else Aggregation.exact()
    per_instrument: dict[str, dict[str, Any]] = {}
    long_total: Fraction | Decimal = long_aggregation.zero()
    short_total: Fraction | Decimal = short_aggregation.zero()
    for day, contributions in sorted(source.contributions.items()):
        exposures = exposures_by_day.get(day, {})
        for instrument_id, value in sorted(contributions.items()):
            record = per_instrument.setdefault(
                instrument_id,
                {
                    "days_held": 0,
                    "sum": contribution_aggregations[instrument_id].zero(),
                    "weight_sum": weight_aggregations[instrument_id].zero(),
                },
            )
            record["days_held"] += 1
            contribution_aggregation = contribution_aggregations[instrument_id]
            record["sum"] = contribution_aggregation.add(record["sum"], value)
            record["weight_sum"] = weight_aggregations[instrument_id].add(
                record["weight_sum"], exposures.get(instrument_id, Fraction(0))
            )
            if value > 0:
                long_total = long_aggregation.add(long_total, value)
            elif value < 0:
                short_total = short_aggregation.add(short_total, value)
    out: dict[str, Mapping[str, object]] = {}
    for instrument_id, record in per_instrument.items():
        days_held = record["days_held"]
        weight_aggregation = weight_aggregations[instrument_id]
        mean_weight = (
            weight_aggregation.wrap(weight_aggregation.div(record["weight_sum"], days_held))
            if days_held
            else Fraction(0)
        )
        out[instrument_id] = MappingProxyType(
            {
                "days_held": str(days_held),
                "mean_weight": aggregate_text(mean_weight),
                "contribution": aggregate_text(
                    contribution_aggregations[instrument_id].wrap(record["sum"])
                ),
            }
        )
    return (
        long_aggregation.wrap(long_total),
        short_aggregation.wrap(short_total),
        MappingProxyType(out),
    )


# ------------------------------------------------------------------------------------- sources
def trend_source(
    inputs: BaselineInputs,
    execution: TrendExecution,
    account: TrendAccount,
    *,
    missing_data: Sequence[MissingDecision] = (),
    name: str = "trend",
) -> BaselineSource:
    """The trend baseline's report source from its execution and account ([G p.16], [G p.20]).

    The per-day contributions are the executed quantities marked on the daily closes (the same
    numbers the account's gross P&L sums), so the long/short split and the account change agree.
    The turnover is the execution day's **traded** fraction (``filled notional / denominator``,
    [G p.18]) and zero on the days with no execution - the same basis the day's costs are charged
    on, so ``costs == rate x turnover x denominator`` holds on this source too.
    """
    quantities = {
        fill.instrument_id: fill.lot_rounded_quantity
        for fill in execution.fills
        if fill.lot_rounded_quantity != 0
    }
    entry_prices = {
        fill.instrument_id: fill.fill_price_usd
        for fill in execution.fills
        if fill.lot_rounded_quantity != 0
    }
    days = tuple(day.day_utc for day in account.days)
    denominator = account.denominator_usd
    contributions: dict[date, Mapping[str, Fraction]] = {}
    signed_exposure: dict[date, Mapping[str, Fraction]] = {}
    for index, (day, day_row) in enumerate(zip(days, account.days, strict=True)):
        del day_row
        previous = day - timedelta(days=1)
        per_day: dict[str, Fraction] = {}
        per_day_exposure: dict[str, Fraction] = {}
        for instrument_id, quantity in quantities.items():
            today = inputs.daily_bar(instrument_id, day)
            if today is None or not today.usable:
                raise InputError(
                    f"{instrument_id} {day.isoformat()}: the close needed for the contribution "
                    "decomposition is unavailable ([G p.14])"
                )
            if index == 0:
                # the entry day is measured from the PD20 fill price (the position's own basis),
                # exactly the account's day 0; a later day is close-to-close
                basis = entry_prices[instrument_id]
            else:
                yesterday = inputs.daily_bar(instrument_id, previous)
                if yesterday is None or not yesterday.usable:
                    raise InputError(
                        f"{instrument_id} {previous.isoformat()}: the close needed for the "
                        "contribution decomposition is unavailable ([G p.14])"
                    )
                basis = yesterday.close_usd
            per_day[instrument_id] = quantity * (today.close_usd - basis) / denominator
            per_day_exposure[instrument_id] = quantity * today.close_usd / denominator
        contributions[day] = MappingProxyType(per_day)
        signed_exposure[day] = MappingProxyType(per_day_exposure)
    components = {
        day.day_utc: MappingProxyType(
            {
                "fee": Fraction(0) if index else execution.total_cost_usd,
                "half_spread": Fraction(0),
                "impact": Fraction(0),
            }
        )
        for index, day in enumerate(account.days)
    }
    return BaselineSource(
        name=name,
        label=(
            "the time-series trend baseline ([G p.16]); a volatility target is a convention, not a "
            "promise ([G p.19])"
        ),
        denominator_usd=denominator,
        denominator_label=account.denominator_label,
        precision_text=account.precision_text,
        starting_equity_usd=account.starting_equity_usd,
        equity_usd=tuple(day.equity_end_usd for day in account.days),
        days=days,
        net_returns=tuple(day.daily_net_return for day in account.days),
        no_cost_returns=account.no_cost_returns,
        gross_pnl_usd=tuple(day.gross_pnl_usd for day in account.days),
        funding_usd=tuple(day.funding_usd for day in account.days),
        trading_costs_usd=tuple(day.trading_costs_usd for day in account.days),
        gross_exposure=tuple(day.gross_exposure_usd / denominator for day in account.days),
        net_exposure=tuple(day.net_exposure_usd / denominator for day in account.days),
        turnover=(
            execution.total_filled_notional_usd / denominator,
            *(Fraction(0) for _ in account.days[1:]),
        ),
        cost_components=MappingProxyType(components),
        cost_scenarios=account.cost_scenarios,
        contributions=MappingProxyType(contributions),
        signed_exposure=MappingProxyType(signed_exposure),
        missing_data=tuple(missing_data),
    )


def xsmom_source(
    inputs: BaselineInputs,
    account: XsmomAccount,
    *,
    eligible_counts: Mapping[date, int] | None = None,
    missing_data: Sequence[MissingDecision] = (),
    name: str = "xsmom",
) -> BaselineSource:
    """The xsmom baseline's report source from its account ([G p.16])."""
    days = tuple(day.day_utc for day in account.days)
    denominator = account.denominator_usd
    contributions: dict[date, Mapping[str, Fraction]] = {}
    for day_row in account.days:
        marked = day_row.day_utc - timedelta(days=1)
        per_day: dict[str, Fraction] = {}
        for instrument_id, weight in day_row.pretrade_weights.items():
            current = inputs.daily_bar(instrument_id, marked)
            previous = inputs.daily_bar(instrument_id, marked - timedelta(days=1))
            if current is None or previous is None or not current.usable or not previous.usable:
                raise InputError(
                    f"{instrument_id} {marked.isoformat()}: the closes needed for the contribution "
                    "decomposition are unavailable ([G p.14])"
                )
            # the instrument's signed P&L as a fraction of the denominator (the held dollar
            # notional, not the weight's return): the long/short split then sums to the account's
            # own gross P&L on the equity at the trade
            per_day[instrument_id] = (
                day_row.equity_start_usd
                * weight
                * (current.close_usd / previous.close_usd - 1)
                / denominator
            )
        contributions[day_row.day_utc] = MappingProxyType(per_day)
    return BaselineSource(
        name=name,
        label=(
            "the cross-sectional momentum baseline ([G p.16]): a project adaptation, not an exact "
            "Liu-Tsyvinski-Wu claim"
        ),
        denominator_usd=denominator,
        denominator_label=account.denominator_label,
        precision_text=account.precision_text,
        starting_equity_usd=account.starting_equity_usd,
        equity_usd=tuple(day.equity_end_usd for day in account.days),
        days=days,
        net_returns=tuple(day.net_return for day in account.days),
        no_cost_returns=account.no_cost_returns,
        gross_pnl_usd=tuple(day.gross_pnl_usd for day in account.days),
        funding_usd=tuple(day.funding_usd for day in account.days),
        trading_costs_usd=tuple(day.trading_costs_usd for day in account.days),
        gross_exposure=tuple(day.gross_exposure_usd for day in account.days),
        net_exposure=tuple(day.net_exposure_usd for day in account.days),
        turnover=tuple(day.turnover for day in account.days),
        cost_components=MappingProxyType(
            {
                day.day_utc: MappingProxyType(
                    {
                        "fee": day.trading_costs_usd,
                        "half_spread": Fraction(0),
                        "impact": Fraction(0),
                    }
                )
                for day in account.days
            }
        ),
        cost_scenarios=account.cost_scenarios,
        contributions=MappingProxyType(contributions),
        eligible_counts=MappingProxyType(dict(eligible_counts or {})),
        missing_data=tuple(missing_data),
    )


def venue_benchmark_source(
    benchmark: VenueBenchmark,
    *,
    name: str = "venue_benchmark",
    multipliers: Sequence[int] = (),
) -> BaselineSource:
    """The venue benchmark's report source ([G p.15]: a comparator, not a strategy).

    The benchmark is a return-space comparator with no execution costs, so its 1x/2x/3x scenarios
    are the same series by construction; ``multipliers`` names them explicitly rather than leaving
    the [G p.16] field empty.
    """
    days = tuple(day.comparison_day for day in benchmark.days)
    returns = tuple(day.benchmark_return for day in benchmark.days)
    turnover_by_day = {item.comparison_day: item.turnover for item in benchmark.turnover}
    missing = tuple(
        MissingDecision(day=day.comparison_day, instrument_id=instrument_id, reason_code=code)
        for day in benchmark.days
        for instrument_id, code in day.excluded
    )
    equity: list[Fraction] = []
    pnl: list[Fraction] = []
    running = Fraction(1)
    for value in returns:
        pnl.append(running * value)
        running = running * (1 + value)
        equity.append(running)
    return BaselineSource(
        name=name,
        label=benchmark.label,
        denominator_usd=Fraction(1),
        denominator_label="1.0 (a return-space comparator; [G p.15])",
        precision_text=TargetPrecision.exact().text,
        starting_equity_usd=Fraction(1),
        equity_usd=tuple(equity),
        cost_scenarios=MappingProxyType(
            {f"x{multiplier}": returns for multiplier in sorted(multipliers)}
        ),
        days=days,
        net_returns=returns,
        no_cost_returns=returns,
        gross_pnl_usd=tuple(pnl),
        funding_usd=tuple(Fraction(0) for _ in days),
        trading_costs_usd=tuple(Fraction(0) for _ in days),
        gross_exposure=tuple(Fraction(1) for _ in days),
        net_exposure=tuple(Fraction(1) for _ in days),
        turnover=tuple(turnover_by_day.get(day, Fraction(0)) for day in days),
        contributions=MappingProxyType(
            {
                day.comparison_day: MappingProxyType(dict(day.contributions))
                for day in benchmark.days
            }
        ),
        missing_data=missing,
    )


def carry_source(
    open_state: CarryOpen,
    close_state: CarryClose,
    flows: CarryLedgerFlows,
    payments: Sequence[CarryPayment],
    *,
    name: str = "carry",
    multipliers: Sequence[int] = (),
) -> BaselineSource:
    """The carry baseline's report source ([G p.16]: one committed-capital denominator).

    The single day is the holding window: the spot leg's P&L, the perpetual leg's P&L, the funding
    and the costs are reported separately, and the net is divided by the **committed capital**
    (PD16 v2's 1.15E; the deployed figure is published beside it). ``multipliers`` fills the
    [G p.16] 1x/2x/3x scenario block and the no-cost variant (neither costs nor funding) on the
    same window, so the delivered source never ships an empty scenario field.
    """
    day = open_state.fill_instant_utc.date()
    denominator = flows.committed_capital_usd
    net = flows.net_to_equity_usd
    contributions = {
        open_state.spot_instrument_id: flows.spot_leg_price_pnl_usd / denominator,
        open_state.instrument_id: (
            flows.perp_leg_price_pnl_usd - flows.funding_usd - flows.costs_usd
        )
        / denominator,
    }
    return BaselineSource(
        name=name,
        label=(
            "the funding-carry baseline ([G p.16]): financing and limits to arbitrage, not a "
            "constant yield; the committed capital 1.15E is the denominator (PD16 v2/D84) and the "
            "deployed figure is reported beside it (D99 E-2)"
        ),
        denominator_usd=denominator,
        denominator_label=(
            "the committed capital 1.15E (PD16 v2/D84); the deployed committed capital "
            f"{open_state.committed_capital_deployed_usd} is reported beside it (D99 E-2)"
        ),
        precision_text=open_state.precision_text,
        # the carry's account level IS the committed capital (PD16 v2: returns on 1.15E), so the
        # equity path is the committed capital moved by the window's net flows
        starting_equity_usd=denominator,
        equity_usd=(denominator + net,),
        cost_scenarios=MappingProxyType(
            {
                **{
                    f"x{multiplier}": ((net + flows.costs_usd * (multiplier - 1)) / denominator,)
                    for multiplier in sorted(multipliers)
                },
                "no_cost": ((net + flows.costs_usd + flows.funding_usd) / denominator,),
            }
        ),
        days=(day,),
        net_returns=(net / denominator,),
        no_cost_returns=((net + flows.costs_usd + flows.funding_usd) / denominator,),
        gross_pnl_usd=(flows.spot_leg_price_pnl_usd + flows.perp_leg_price_pnl_usd,),
        funding_usd=(flows.funding_usd,),
        trading_costs_usd=(flows.costs_usd,),
        gross_exposure=(open_state.committed_capital_deployed_usd / denominator,),
        net_exposure=((open_state.spot_notional_usd - open_state.perp_notional_usd) / denominator,),
        # the window's traded fraction: both legs' entry and exit notional over the committed
        # capital ([G p.16]/PD16 v2 - the same denominator as the costs are charged on)
        turnover=(
            (
                open_state.spot_notional_usd
                + open_state.perp_notional_usd
                + close_state.spot_exit_notional_usd
                + close_state.perp_exit_notional_usd
            )
            / denominator,
        ),
        contributions=MappingProxyType({day: MappingProxyType(contributions)}),
    )


# ---------------------------------------------------------------------------------- the freeze
@dataclass(frozen=True)
class BaselineFreeze:
    """The [G p.16] freeze: spec hash + code commit + each baseline's canonical output hash."""

    spec_path: str
    spec_status: str
    spec_file_sha256: str
    spec_canonical_json_sha256: str
    code_commit: str
    code_commit_short: str
    frozen_at_utc: str
    baselines: Mapping[str, Mapping[str, str]]
    cost_scenario_label: str
    annualization_convention: str
    denominators: Mapping[str, str]
    #: The input identities the freeze was computed from (design section 4.5: PB6 traces a verdict
    #: to its data snapshots) and [G p.15]'s additional comparators. Both are optional and additive:
    #: the fixture's own required key set is the fixed contract, and a run that knows its snapshots
    #: and comparators carries them beside it.
    data_snapshots: Mapping[str, Any] | None = None
    comparators: Mapping[str, Any] | None = None

    @property
    def required_keys(self) -> tuple[str, ...]:
        """The key set the pb5 fixture's ``baseline_manifest`` freezes."""
        return (
            "spec_path",
            "spec_status",
            "spec_file_sha256",
            "spec_canonical_json_sha256",
            "code_commit",
            "code_commit_short",
            "frozen_at_utc",
            "frozen_before_search",
            "baselines",
            "cost_scenario_label",
            "annualization_convention",
            "denominators",
        )

    def as_mapping(self) -> Mapping[str, Any]:
        """The manifest ([G p.16]: saved before any agent search exists)."""
        return MappingProxyType(
            {
                "spec_path": self.spec_path,
                "spec_status": self.spec_status,
                "spec_file_sha256": self.spec_file_sha256,
                "spec_canonical_json_sha256": self.spec_canonical_json_sha256,
                "code_commit": self.code_commit,
                "code_commit_short": self.code_commit_short,
                "frozen_at_utc": self.frozen_at_utc,
                "frozen_before_search": True,
                "baselines": {name: dict(entry) for name, entry in sorted(self.baselines.items())},
                "cost_scenario_label": self.cost_scenario_label,
                "annualization_convention": self.annualization_convention,
                "denominators": dict(sorted(self.denominators.items())),
                **(
                    {"data_snapshots": dict(self.data_snapshots)}
                    if self.data_snapshots is not None
                    else {}
                ),
                **({"comparators": dict(self.comparators)} if self.comparators is not None else {}),
            }
        )


def freeze_manifest(
    *,
    spec_path: str,
    spec_status: str,
    spec_file_sha256: str,
    spec_canonical_json_sha256: str,
    code_commit: str,
    frozen_at_utc: str,
    baseline_hashes: Mapping[str, tuple[str, str]],
    denominators: Mapping[str, str],
    data_snapshots: Mapping[str, Any] | None = None,
    comparators: Mapping[str, Any] | None = None,
) -> BaselineFreeze:
    """Build the freeze manifest ([G p.16]; ``frozen_before_search`` is always true here).

    Args:
        baseline_hashes: ``name -> (module path, canonical output hash)`` per baseline; the hash is
            the canonical SHA-256 of that baseline's outputs on the fixture world.
        data_snapshots: The input identities the run was computed from, when known (additive to the
            fixture's required key set).
        comparators: [G p.15]'s additional simple comparators (BTC buy-and-hold, cash), when known.
    """
    if not code_commit:
        raise InputError("the freeze needs the code commit ([G p.16]: spec hash + code commit)")
    modules = {
        "trend": "src/aiquant/crypto/baselines/trend.py",
        "xsmom": "src/aiquant/crypto/baselines/xsmom.py",
        "carry": "src/aiquant/crypto/baselines/carry.py",
        "venue_benchmark": "src/aiquant/crypto/baselines/venue_benchmark.py",
    }
    baselines: dict[str, Mapping[str, str]] = {}
    for name, (module, digest) in sorted(baseline_hashes.items()):
        baselines[name] = MappingProxyType(
            {"module": module, "canonical_hash": digest, "module_expected": modules.get(name, "")}
        )
    return BaselineFreeze(
        spec_path=spec_path,
        spec_status=spec_status,
        spec_file_sha256=spec_file_sha256,
        spec_canonical_json_sha256=spec_canonical_json_sha256,
        code_commit=code_commit,
        code_commit_short=code_commit[:7],
        frozen_at_utc=frozen_at_utc,
        baselines=MappingProxyType(dict(baselines)),
        cost_scenario_label=(
            "declared conservative cost scenario (PD10: taker 5 bp + half-spread 2 bp + impact "
            "3 bp per side at 1x/2x/3x)"
        ),
        annualization_convention=ANNUALIZATION,
        denominators=MappingProxyType(dict(denominators)),
        data_snapshots=(
            MappingProxyType(dict(data_snapshots)) if data_snapshots is not None else None
        ),
        comparators=MappingProxyType(dict(comparators)) if comparators is not None else None,
    )


# ------------------------------------------------------------------------------------ rendering
def _markdown_aggregate(value: Exact, digits: int) -> str:
    """One aggregate as the markdown reading: the exact route below the limit (its 25-digit
    decimal), the bounded reading's own decimal above it, both rounded to ``digits`` significant
    digits under an explicit local ``decimal`` context (never the ambient one)."""
    if not isinstance(value, Bounded):
        return significant_decimal_text(value, digits)
    with localcontext() as context:
        context.prec = value.precision + 10
        context.rounding = ROUND_HALF_EVEN
        if value.decimal == 0:
            return "0"
        quantum = Decimal(1).scaleb(value.decimal.adjusted() - (digits - 1))
        return format(value.decimal.quantize(quantum, rounding=ROUND_HALF_EVEN), "f")


def render_markdown(report: BaselineReport) -> str:
    """The markdown rendering of the report (the committed aggregate, [G p.32])."""
    lines: list[str] = ["# PB5 crypto baselines — baseline report", ""]
    lines.append("## Header")
    lines.append("")
    for key, value in sorted(report.header.items()):
        lines.append(f"- **{key}**: {value}")
    lines.append("")
    lines.append("## Labels (load-bearing, [G p.15])")
    lines.append("")
    for key, value in sorted(LABELS.items()):
        lines.append(f"- **{key}**: {value}")
    lines.append("")
    lines.append("## Open exceptions ([G p.34]: page one and the appendix)")
    lines.append("")
    for item in EXCEPTIONS:
        lines.append(f"- **{item['id']}** — missing evidence: {item['missing_evidence']}; claim")
        lines.append(f"  prevented: {item['claim_prevented']}; work still permitted:")
        lines.append(f"  {item['work_still_permitted']}; fallback: {item['fallback']}; closure:")
        lines.append(f"  {item['closure_condition']}.")
    lines.append("")
    lines.append(f"[G p.36] {ENDURING_RULE}")
    lines.append("")
    for name, packet in sorted(report.packets.items()):
        source = report.sources[name]
        lines.append(f"## {name}")
        lines.append("")
        lines.append(f"- denominator: {packet.denominator_usd} ({packet.denominator_label})")
        lines.append(f"- days: {packet.n_days}")
        lines.append(f"- cumulative return: {_markdown_aggregate(packet.cumulative_return, 8)}")
        lines.append(
            "- max drawdown: "
            f"{_markdown_aggregate(packet.max_drawdown, 8)} "
            f"({packet.max_drawdown_duration_days} days, "
            f"{packet.max_drawdown_start} .. {packet.max_drawdown_end})"
        )
        lines.append(f"- worst day: {significant_decimal_text(packet.worst_day, 8)}")
        lines.append(f"- worst week: {_markdown_aggregate(packet.worst_week, 8)}")
        lines.append(
            "- daily mean / sd: "
            f"{_markdown_aggregate(packet.daily_mean, 8)} / "
            f"{_markdown_aggregate(packet.daily_std, 8)}"
        )
        lines.append(
            "- Sharpe (stderr): "
            f"{_markdown_aggregate(packet.sharpe, 6)} "
            f"({_markdown_aggregate(packet.sharpe_stderr, 6)})"
        )
        lines.append(
            "- long / short contributions: "
            f"{_markdown_aggregate(packet.long_contribution, 8)} / "
            f"{_markdown_aggregate(packet.short_contribution, 8)}"
        )
        lines.append(
            "- cost scenarios (compounded): "
            + ", ".join(
                f"{key} {_markdown_aggregate(value, 8)}"
                for key, value in sorted(packet.cost_scenarios.items())
            )
        )
        lines.append(
            "- funding contribution: "
            f"{_markdown_aggregate(packet.funding_contribution, 8)} (positive = paid away)"
        )
        lines.append(
            "- monthly panel: "
            + ", ".join(
                f"{key} {_markdown_aggregate(value, 8)}"
                for key, value in sorted(packet.monthly_returns.items())
            )
        )
        lines.append(f"- missing-data decisions: {len(source.missing_data)}")
        lines.append(f"- precision: {source.precision_text}")
        lines.append("")
    if report.comparators:
        lines.append("## Comparators ([G p.15]: additional simple comparators)")
        lines.append("")
        for name, entry in sorted(report.comparators.items()):
            lines.append(f"- **{name}**: {json.dumps(_jsonable(entry), sort_keys=True)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_report(report: BaselineReport, out_dir: Path | str) -> tuple[str, str]:
    """Write ``baselines.json`` and ``baselines.md``; return their SHA-256 digests (sorted keys).

    Deterministic: the JSON is written with sorted keys, an explicit newline and exact fraction
    strings, so two runs of the same inputs produce byte-identical files.
    """
    import hashlib

    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        _jsonable(report.as_mapping()), sort_keys=True, indent=2, ensure_ascii=False
    )
    json_path = directory / "baselines.json"
    json_path.write_text(payload + "\n", encoding="utf-8")
    markdown = render_markdown(report)
    md_path = directory / "baselines.md"
    md_path.write_text(markdown, encoding="utf-8")
    return (
        hashlib.sha256(json_path.read_bytes()).hexdigest(),
        hashlib.sha256(md_path.read_bytes()).hexdigest(),
    )


def _jsonable(value: Any) -> Any:
    """Convert fractions for ``json.dumps`` (the digest form above the limit, never a float).

    A ``Bounded`` aggregate never survives ``as_mapping`` (every site renders it through
    ``aggregate_text``), so this branch is only a guard: a stray bounded reading is rendered as
    published rather than crashing ``json.dumps`` on a ``Decimal``.
    """
    if isinstance(value, (Fraction, Bounded)):
        return aggregate_text(value)
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, date):
        return value.isoformat()
    return value
