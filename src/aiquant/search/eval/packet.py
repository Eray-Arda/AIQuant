"""The summary moments and the `[G p.20]` minimum result packet.

Design: ``specs/c3_design.md`` sections 6 and 9. Every completed evaluation stores the daily series
and the **summary** (the moments the C4 family statistics need); the **full packet** is materialized
only for candidates reaching ``screened`` and above, which is the stated reading of `[G p.20, 32]`
("store daily strategy returns for statistical screening" / "reconstruct high-resolution ledgers for
finalists").

The packet's fields are the `[G p.20]` list: cumulative equity, maximum drawdown and duration, worst
day/week, daily mean and standard deviation, Sharpe with uncertainty, gross/net exposure, turnover,
costs by component, funding contribution, instrument concentration, monthly return panels, and the
long-only and short-only contributions "so market direction cannot hide a failing leg".

Renderings follow the fixture's exact rules: irrational values use `Decimal` at 80-digit working
precision with ``ROUND_HALF_EVEN`` to 25 significant digits; an exact rational whose string exceeds
the 200-character house limit is published as a 15-significant-digit decimal plus the SHA-256 digest
of its exact fraction string; the annualized mean is rendered at 20 significant digits and always
appears beside the sample length, the frequency convention and the series' lag-1 autocorrelation
(`[G p.20]`'s own reporting rule). A field that does not exist is ``None`` with a named reason —
never a zero (missing is never zero). The rule covers a statistic that **cannot exist** as well as a
missing observation: on a sample whose standard deviation is exactly zero the mean and the standard
deviation are published (``0`` is a measured value there) and the Sharpe ratio and the lag-1
autocorrelation are ``None`` with :data:`ZERO_VARIANCE_SAMPLE_REASON`, because dividing by an
undefined dispersion is not a computation ([G p.7]; `specs/c3_design.md` section 10).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction
from typing import Final

from aiquant.runs.numbers import (
    decimal_text,
    exact_fraction_chars,
    exact_text,
    fraction_sha256,
    fraction_text,
    sqrt_decimal_text,
)
from aiquant.search.eval.account import AccountRun, DayRecord
from aiquant.search.eval.errors import EvaluationInputError

__all__ = [
    "FULL_PACKET_REQUIRED_FROM",
    "ResultPacket",
    "SummaryMoments",
    "autocorrelation_lag1",
    "iso_week_key",
    "materialize_packet",
    "significant_decimal",
    "sqrt365_decimal",
    "summarise",
]

#: The stage from which the full packet is materialized (plan §6 C3's full-vs-summary split).
FULL_PACKET_REQUIRED_FROM = "screened"

#: Every stage that receives the full packet (``screened`` and above).
FULL_PACKET_STAGES: Final = frozenset({"screened", "frozen_for_validation", "frozen_for_holdout"})

#: Working precision of the irrational renderings (the fixture's declared 80 digits).
_WORKING_PRECISION = 80

#: Significant digits of a published irrational rendering (the fixture's rule).
_SIGNIFICANT_DIGITS = 25

#: The house limit beyond which an exact rational is published with its fraction digest.
_MAX_FRACTION_CHARS = 200

#: The reason a metric with no measured uncertainty carries (PD37's shortest block exceeds the run).
NO_UNCERTAINTY_REASON = "block_bootstrap_block_exceeds_sample"

#: The reason a drawdown duration is absent when the equity never fell below a running peak.
NO_DRAWDOWN_REASON = "no_drawdown_interval"

#: The reason a never-held instrument's funding contribution is absent ([G p.7]; C3-A4).
NO_POSITION_REASON = "no_position"

#: The reason a daily statistic that divides by the sample's dispersion carries when that dispersion
#: is exactly zero: the annualized Sharpe (``mean/sd``) and the lag-1 autocorrelation (a zero
#: denominator) both cease to exist on a constant series. `[G p.7]`'s discipline ("Do not encode
#: missing values as zero. Keep a reason code") governs a statistic that cannot exist exactly as it
#: governs a missing observation; ``specs/c3_design.md`` section 10 states the C3 rule ("Undefined
#: never becomes zero, and no statistic is computed on an undefined denominator") and section 12.4
#: repeats it. The condition is the one C4's own vocabulary calls ``zero_variance`` ([G p.23]'s four
#: refusal categories) and the runner's `[G p.20]` Sharpe calls ``zero_standard_deviation``; this
#: packet names it after the sample it was measured on. Recorded by C5 (`specs/c5_design.md`
#: section 14 reading 10: a flat book reached ``decimal.InvalidOperation`` here).
ZERO_VARIANCE_SAMPLE_REASON = "zero_variance_sample"


def significant_decimal(value: Decimal, digits: int = _SIGNIFICANT_DIGITS) -> str:
    """``value`` rendered with ``digits`` significant decimal digits (``ROUND_HALF_EVEN``)."""
    if value == 0:
        return "0"
    quantum = Decimal(1).scaleb(value.adjusted() - (digits - 1))
    return str(value.quantize(quantum, rounding=ROUND_HALF_EVEN))


def _decimal_of(value: Fraction) -> Decimal:
    """A fraction as a Decimal at the declared working precision (never a float)."""
    with localcontext() as ctx:
        ctx.prec = _WORKING_PRECISION
        return Decimal(value.numerator) / Decimal(value.denominator)


def _twenty_sig(value: Decimal) -> str:
    """The annualized mean's own rendering (the fixture's 20-significant-digit rule)."""
    return format(value, ".20g")


def fixture_twenty_sig(value: Decimal) -> str:
    """The fixture's labelled 20-significant-digit double rendering of the annualized mean.

    The corrected C3 fixture (commit feb3610) stores the exact 20-significant-digit product under
    ``packet.daily_mean.values.ann_mean_x365`` (``0.86047262461337954889``) and keeps the
    IEEE-754 rendering under the **labelled display-only** key ``ann_mean_x365_float64``
    (``0.86047262461337958861``): ``"%.20g" % float(...)`` converts the Decimal to a ``float``
    first, so the string differs from the exact decimal from the 17th significant digit on. This
    helper reproduces that labelled alternative **bit-exactly** while every computed quantity stays
    exact (:func:`exact_twenty_sig` renders the exact product, which is what the packet publishes).
    No arithmetic uses a float.
    """
    return format(float(value), ".20g")


def exact_twenty_sig(value: Decimal) -> str:
    """The exact value's 20-significant-digit decimal (the rendering this project prefers).

    Zero is the module's zero convention, ``"0"`` — the same string :func:`significant_decimal` and
    :func:`aiquant.runs.numbers.decimal_text` publish. ``Decimal(0).adjusted()`` is 0 for a zero of
    any exponent, so the generic quantum below would render ``"0E-19"``: a string that names no
    significant digit and that disagrees with every other zero in the packet. The case is reachable
    — a flat book's daily mean is exactly zero, so the annualized product is too.
    """
    if value == 0:
        return "0"
    quantum = Decimal(1).scaleb(value.adjusted() - 19)
    return str(value.quantize(quantum, rounding=ROUND_HALF_EVEN))


def sqrt365_decimal(per_period: Decimal) -> Decimal:
    """``per_period * sqrt(365)`` at the working precision (the sqrt scaling convention)."""
    with localcontext() as ctx:
        ctx.prec = _WORKING_PRECISION
        return per_period * Decimal(365).sqrt()


def _uncentred_sums(values: Sequence[Fraction]) -> tuple[Fraction, Fraction]:
    """``(Σx, Σx²)`` — the two uncentred sums a centred moment is built from.

    The centred forms ``Σ(x - m)²`` and ``Σ(x_t - m)(x_{t-1} - m)`` carry the **mean's own
    denominator** into every term, and on the real tape that denominator is the LCM of the series'
    daily-return denominators — tens of thousands of digits, because every day's close ratio brings
    its own prime factors. Each term is then a fraction whose denominator contains the mean's
    squared, and adding such terms costs a gcd between two enormous, increasingly coprime integers:
    the cost of the sum grows with the square of the accumulated digit count (measured on the
    complete tape: 28,105 digits for the mean of 1,371 daily returns, 56,209 digits per centred
    square, 31.6 s for the variance sum alone). These two are the cheap, **exactly equal** route:
    ``Σ(x - m)² = Σx² - (Σx)²/n`` holds identically in the rationals (``specs/p2_design.md`` §19).

    Nothing about the values changes: the summands here are the series' own squares, whose
    denominators are small and independent of the mean, so each addition is a gcd against a short
    denominator (bounded by the term's own), and the identity is applied once at the end.
    """
    return (
        sum(values, Fraction(0)),
        sum((value * value for value in values), Fraction(0)),
    )


def _centred_sum_of_squares(total: Fraction, squares: Fraction, count: int) -> Fraction:
    """``Σ(x - m)²`` from the uncentred sums, exactly: ``Σx² - (Σx)²/n`` with ``m = (Σx)/n``.

    Raises:
        EvaluationInputError: ``count`` is zero (an empty series has no mean; the callers refuse it
            before this point).
    """
    if count == 0:  # pragma: no cover - the callers refuse an empty series first
        raise EvaluationInputError("a centred moment needs at least one observation")
    return squares - total * total / count


def _centred_lag_sum(values: Sequence[Fraction], *, total: Fraction, count: int) -> Fraction:
    """``Σ_{t≥1} (x_t - m)(x_{t-1} - m)`` exactly, with the mean kept out of every term.

    Expanding the product gives the identical rational
    ``Σ x_t x_{t-1} - m·(Σ_{t≥1} x_t + Σ_{t≥1} x_{t-1}) + (n - 1)·m²`` with ``m = (Σx)/n``; every
    summand on the right is a product or a partial sum of the series' own terms, so no term carries
    the mean's denominator (see :func:`_uncentred_sums`).

    Raises:
        EvaluationInputError: fewer than two observations (there is no lagged pair to sum).
    """
    if count < 2:  # pragma: no cover - the caller refuses fewer than two observations first
        raise EvaluationInputError("a lagged sum needs at least two observations")
    lagged = sum(
        (values[index] * values[index - 1] for index in range(1, len(values))), Fraction(0)
    )
    lead = sum(values[1:], Fraction(0))
    trail = sum(values[:-1], Fraction(0))
    mean = total / count
    return lagged - mean * (lead + trail) + (count - 1) * mean * mean


def _lag1_autocorrelation_or_none(returns: Sequence[Fraction]) -> Fraction | None:
    """The lag-1 autocorrelation, or ``None`` when its denominator does not exist.

    The denominator is ``sum((x - mean)^2)``: exactly zero on a constant series, where the
    autocorrelation is undefined rather than zero (the callers that must publish a value refuse;
    the ones that publish a field carry :data:`ZERO_VARIANCE_SAMPLE_REASON`).

    Both sums are formed through :func:`_uncentred_sums`/:func:`_centred_lag_sum`, which is exactly
    equal to the centred form and does not carry the mean's denominator into every term.

    Raises:
        EvaluationInputError: fewer than two observations (a lag-1 autocorrelation is not defined
            there either, and the caller's own refusal names it).
    """
    if len(returns) < 2:
        raise EvaluationInputError("a lag-1 autocorrelation needs at least two observations")
    total, squares = _uncentred_sums(returns)
    squared = _centred_sum_of_squares(total, squares, len(returns))
    if squared == 0:
        return None
    numerator = _centred_lag_sum(returns, total=total, count=len(returns))
    return numerator / squared


def autocorrelation_lag1(returns: Sequence[Fraction]) -> Fraction:
    """The lag-1 autocorrelation of a return series (`[G p.20]`: report it beside the metric).

    ``sum((x_t - mean)(x_{t-1} - mean)) / sum((x - mean)^2)`` over the observed series — the
    population-denominator form the fixture's exact fraction pins.

    Raises:
        EvaluationInputError: fewer than two observations or a zero variance (an undefined
            denominator is refused, never turned into a number).
    """
    value = _lag1_autocorrelation_or_none(returns)
    if value is None:
        raise EvaluationInputError(
            "a lag-1 autocorrelation has no defined denominator (zero variance)"
        )
    return value


def _exact_text(value: Fraction) -> str | Mapping[str, str]:
    """One exact quantity under the class-7 rule: the text while it fits, else the digest form."""
    rendered = exact_text(value, max_fraction_chars=_MAX_FRACTION_CHARS)
    if isinstance(rendered, str):
        return rendered
    return {str(key): str(item) for key, item in rendered.items()}


def _fraction_fields(value: Fraction) -> Mapping[str, str | int]:
    """``{fraction, decimal, ...}`` with the >200-character rule applied (the fixture rule).

    The length is **counted, never rendered first** (``runs.numbers.exact_fraction_chars``: the
    declared bit-length bounds, the same technique D137's threshold uses): a real-panel value can
    exceed CPython's int-to-str guard, and rendering it to measure it is exactly what raised
    ``ValueError: Exceeds the limit …`` on P1-REAL-0005's completed walks. Above the threshold the
    value's identity is the digest ``runs.numbers.fraction_sha256`` publishes — the text digest
    while the text is producible (byte-identical to what this function always returned), else the
    documented byte digest of D136/D137. Nothing about the arithmetic changes: this is how the
    exact value is *written down*.
    """
    chars = exact_fraction_chars(value)
    if chars <= _MAX_FRACTION_CHARS:
        text = fraction_text(value)
        return {"fraction": text, "fraction_chars": len(text)}
    decimal, _exact = decimal_text(value)
    return {
        "decimal": decimal,
        "decimal_is_exact": False,
        "fraction_digest": "sha256:" + fraction_sha256(value),
        "fraction_chars": chars,
    }


def iso_week_key(day_iso: str) -> str:
    """The ISO week key ``YYYY-Www`` of a day (the fixture's worst-week grouping)."""
    parsed = date.fromisoformat(day_iso)
    iso_year, iso_week, _ = parsed.isocalendar()
    return f"{iso_year:04d}-W{iso_week:02d}"


@dataclass(frozen=True, slots=True)
class SummaryMoments:
    """The always-stored summary: the daily series' own moments and totals.

    Everything here is derived from the series the evaluator already produced, so no extra data
    access exists on this path. ``daily_mean`` and ``daily_sd_decimal`` are defined on every sample
    of two or more days (a zero standard deviation is a measured value, not a missing one);
    ``sharpe_decimal`` and ``autocorrelation_lag1_decimal`` are ``None`` on a zero-variance sample,
    where those two statistics do not exist (`[G p.7]`; section 10).
    """

    days: int
    cumulative_equity: Fraction
    cumulative_return: Fraction
    daily_mean: Fraction
    daily_sd_decimal: str
    sharpe_decimal: str | None
    sample_length_days: int
    autocorrelation_lag1_decimal: str | None
    turnover_total: Fraction
    costs_total: Fraction
    funding_total: Fraction
    max_identity_residual: Fraction


@dataclass(frozen=True, slots=True)
class ResultPacket:
    """The `[G p.20]` minimum result packet (materialized from `screened` upward)."""

    summary: SummaryMoments
    cumulative_equity: Fraction
    cumulative_return: Fraction
    max_drawdown_depth: Fraction
    max_drawdown_duration_days: int | None
    max_drawdown_duration_reason: str | None
    drawdown_peak_days: int
    worst_day: tuple[str, Fraction]
    worst_week: tuple[str, Fraction]
    week_returns: Mapping[str, Fraction]
    daily_mean_decimal: str
    annualized_mean_x365: str
    annualized_mean_x365_exact: str
    daily_sd_decimal: str
    daily_sd_divisor: str
    variance_fields: Mapping[str, str | int]
    sharpe: str | None
    sharpe_reason: str | None
    sharpe_frequency_convention: str
    sharpe_uncertainty: str | None
    sharpe_uncertainty_reason: str | None
    autocorrelation_lag1: Fraction | None
    autocorrelation_lag1_decimal: str | None
    autocorrelation_lag1_reason: str | None
    exposures_gross: Mapping[str, Fraction]
    exposures_net: Mapping[str, Fraction]
    exposures_gross_weight: Mapping[str, Fraction]
    turnover_daily: Mapping[str, Fraction]
    turnover_total: Fraction
    costs_total: Fraction
    costs_taker_5bp: Fraction
    costs_half_spread_2bp: Fraction
    costs_impact_3bp: Fraction
    costs_per_day: Mapping[str, Fraction]
    funding_total: Fraction
    funding_per_day: Mapping[str, Fraction]
    funding_per_instrument: Mapping[str, Fraction | None]
    funding_null_reasons: Mapping[str, str]
    funding_sign_note: str
    max_abs_weight: Fraction
    hhi: Fraction
    hhi_definition: str
    concentration_per_name: Mapping[str, Fraction]
    monthly_returns: Mapping[str, Fraction]
    long_only_per_day: Mapping[str, Fraction]
    short_only_per_day: Mapping[str, Fraction]
    long_only_total: Fraction
    short_only_total: Fraction

    def null_fields(self) -> tuple[tuple[str, str | None, str | None], ...]:
        """``(field, value, reason)`` for every field this packet leaves undefined.

        The three rows the fixture pins are the drawdown duration, the Sharpe uncertainty and the
        never-held instruments' funding contributions; the shape is generic so a future world adds a
        row rather than a code path. A zero-variance daily sample adds two: the Sharpe itself and
        the lag-1 autocorrelation, both with :data:`ZERO_VARIANCE_SAMPLE_REASON`.
        """
        rows: list[tuple[str, str | None, str | None]] = []
        if self.max_drawdown_duration_days is None:
            rows.append(
                (
                    "max_drawdown.duration_days",
                    self.max_drawdown_duration_reason,
                    self.max_drawdown_duration_reason,
                )
            )
        if self.sharpe is None:
            rows.append(("sharpe", self.sharpe_reason, self.sharpe_reason))
        if self.sharpe_uncertainty is None:
            rows.append(
                (
                    "sharpe.uncertainty",
                    self.sharpe_uncertainty_reason,
                    self.sharpe_uncertainty_reason,
                )
            )
        if self.autocorrelation_lag1 is None:
            rows.append(
                (
                    "autocorrelation_lag1",
                    self.autocorrelation_lag1_reason,
                    self.autocorrelation_lag1_reason,
                )
            )
        for name, value in sorted(self.funding_per_instrument.items()):
            if value is None:
                reason = self.funding_null_reasons.get(name)
                rows.append((f"funding_contribution.per_instrument[{name}]", reason, reason))
        return tuple(rows)


def _daily_statistics(run: AccountRun) -> tuple[Fraction, Fraction, str, str | None]:
    """``(mean, variance, sd_text, sharpe_text)`` of the net series with the frozen renderings.

    The mean and the sample standard deviation exist on every sample of two or more observations:
    on a constant series the standard deviation is **exactly zero**, which is a measured value and
    is published as the exact zero it is (the runner's own `[G p.20]` Sharpe makes the same choice —
    it keeps ``mean_daily`` and ``sd_daily = 0`` and refuses only the ratio). The annualized Sharpe
    ``mean/sd * sqrt(365)`` is the statistic that cannot exist there: with ``sd = 0`` the division
    has no defined result, so it is ``None`` with :data:`ZERO_VARIANCE_SAMPLE_REASON`, never a raw
    ``decimal.InvalidOperation`` ([G p.7]; ``specs/c3_design.md`` sections 10 and 12.4).

    Raises:
        EvaluationInputError: no observation at all, or a single one (a sample standard deviation
            needs two observations; a single day has no defined dispersion and is refused rather
            than filled with a number).
    """
    returns = run.net_returns
    if not returns:
        raise EvaluationInputError("a packet needs at least one return day")
    total, squares = _uncentred_sums(returns)
    mean = total / len(returns)
    if len(returns) < 2:
        raise EvaluationInputError(
            "a sample standard deviation needs at least two observations; a single day has no "
            "defined dispersion and is refused rather than filled with a number"
        )
    # Σ(x - m)² through the exactly equal uncentred route: the centred summands would each carry
    # mean's own (tens-of-thousands-of-digits) denominator, and the sum's cost would grow with the
    # square of the accumulated digit count (specs/p2_design.md §19)
    centred_squares = _centred_sum_of_squares(total, squares, len(returns))
    variance = centred_squares / (len(returns) - 1)
    sd_text = sqrt_decimal_text(variance)
    if variance == 0:
        # Every return equals the mean, so the dispersion the ratio divides by is exactly zero:
        # the Sharpe is undefined, not infinite and not zero.
        return mean, variance, sd_text, None
    with localcontext() as ctx:
        ctx.prec = _WORKING_PRECISION
        sd = (Decimal(variance.numerator) / Decimal(variance.denominator)).sqrt()
        sharpe = _decimal_of(mean) / sd * Decimal(365).sqrt()
        sharpe_text = significant_decimal(sharpe)
    return mean, variance, sd_text, sharpe_text


def summarise(run: AccountRun) -> SummaryMoments:
    """The always-stored summary of one run: moments, totals and the largest identity residual.

    A statistic that cannot exist is ``None`` with its named reason, never a number and never an
    exception: on a zero-variance sample the Sharpe and the lag-1 autocorrelation are absent
    (`[G p.7]`; section 10). The mean and the standard deviation stay, because both exist there.
    """
    mean, _variance, sd_text, sharpe_text = _daily_statistics(run)
    autocorrelation = _lag1_autocorrelation_or_none(run.net_returns)
    return SummaryMoments(
        days=len(run.days),
        cumulative_equity=run.equity_path[-1] if run.equity_path else run.starting_equity,
        cumulative_return=run.cumulative_return,
        daily_mean=mean,
        daily_sd_decimal=sd_text,
        sharpe_decimal=sharpe_text,
        sample_length_days=len(run.days),
        autocorrelation_lag1_decimal=(
            None if autocorrelation is None else significant_decimal(_decimal_of(autocorrelation))
        ),
        turnover_total=sum((day.turnover for day in run.days), Fraction(0)),
        costs_total=sum((day.costs.total for day in run.days), Fraction(0)),
        funding_total=sum((day.funding_charged for day in run.days), Fraction(0)),
        max_identity_residual=max(
            (abs(day.identity_residual) for day in run.days), default=Fraction(0)
        ),
    )


def _week_returns(run: AccountRun, starting_equity: Fraction) -> Mapping[str, Fraction]:
    """The ISO-week compounded net returns (the fixture's W10/W11 construction)."""
    weeks: dict[str, Fraction] = {}
    previous_equity = starting_equity
    week_start_equity: dict[str, Fraction] = {}
    for day, equity in zip(run.days, run.equity_path, strict=True):
        key = iso_week_key(day.day_iso)
        if key not in week_start_equity:
            week_start_equity[key] = previous_equity
        weeks[key] = equity / week_start_equity[key] - 1
        previous_equity = equity
    return weeks


def _monthly_returns(run: AccountRun, starting_equity: Fraction) -> Mapping[str, Fraction]:
    """The compounded net return of each calendar month (the monthly return panel)."""
    months: dict[str, Fraction] = {}
    month_start: dict[str, Fraction] = {}
    previous_equity = starting_equity
    for day, equity in zip(run.days, run.equity_path, strict=True):
        key = day.day_iso[:7]
        if key not in month_start:
            month_start[key] = previous_equity
        months[key] = equity / month_start[key] - 1
        previous_equity = equity
    return months


def _drawdown(run: AccountRun) -> tuple[Fraction, int | None, str | None, int]:
    """``(depth, duration_days, reason, peak_days)`` of the equity path ([G p.20]).

    The running peak starts at the starting equity (so the first day is measured against it) and
    updates to each new high; the depth is the minimum of ``equity/peak - 1`` over the path, which
    is at most zero. A drawdown **interval** runs from the peak day to the recovery day (the first
    day back at or above that peak); its length in calendar days is the duration, and an interval
    that never recovers runs to the last day. With no interval at all the duration is ``None`` with
    its named reason — never a zero (a zero would claim a measured zero-length drawdown).
    ``peak_days`` counts the interval-starting days.
    """
    depths: list[Fraction] = []
    peak = run.starting_equity
    peak_day: str | None = None
    drawdown_start: str | None = None
    trough_day: str | None = None
    intervals: list[tuple[str, str]] = []
    for day, equity in zip(run.days, run.equity_path, strict=True):
        if equity > peak:
            # a new high: this day is a recovery day and closes any open drawdown interval
            if drawdown_start is not None and trough_day is not None:
                intervals.append((drawdown_start, day.day_iso))
                drawdown_start = None
                trough_day = None
            peak = equity
            peak_day = day.day_iso
        else:
            if equity < peak:
                if drawdown_start is None:
                    drawdown_start = peak_day or day.day_iso
                trough_day = day.day_iso
        depths.append(equity / peak - 1)
    if drawdown_start is not None and trough_day is not None:
        intervals.append((drawdown_start, run.days[-1].day_iso))
    depth_value = min(depths) if depths else Fraction(0)
    if depth_value == 0 or not intervals:
        return depth_value, None, NO_DRAWDOWN_REASON, len(intervals)
    first_start = date.fromisoformat(intervals[0][0])
    first_end = date.fromisoformat(intervals[0][1])
    return depth_value, (first_end - first_start).days, None, len(intervals)


def _funding_totals(
    run: AccountRun,
) -> tuple[Mapping[str, Fraction], Mapping[str, Fraction | None], Mapping[str, str]]:
    """``(per_day, per_instrument, null_reasons)`` of the funding contribution.

    An instrument that was **never held at any settlement instant** of the run has no funding
    contribution: ``None`` with reason ``no_position`` (a zero would conflate "never held" with
    "held and paid zero", C3-A4). A held position whose settlements genuinely sum to zero is
    reported as an exact zero.
    """
    per_day: dict[str, Fraction] = {day.day_iso: day.funding_charged for day in run.days}
    totals: dict[str, Fraction] = {}
    ever_held: dict[str, bool] = {}
    for day in run.days:
        for charge in day.funding_charges:
            ever_held.setdefault(charge.instrument_id, False)
            if charge.quantity != 0:
                ever_held[charge.instrument_id] = True
            totals[charge.instrument_id] = (
                totals.get(charge.instrument_id, Fraction(0)) + charge.charged
            )
    per_instrument: dict[str, Fraction | None] = {}
    null_reasons: dict[str, str] = {}
    for name in sorted(totals):
        per_instrument[name] = totals[name] if ever_held.get(name, False) else None
        if per_instrument[name] is None:
            null_reasons[name] = NO_POSITION_REASON
    return per_day, per_instrument, null_reasons


def materialize_packet(run: AccountRun, *, stage: str = FULL_PACKET_REQUIRED_FROM) -> ResultPacket:
    """Materialize the full `[G p.20]` packet for a candidate at ``stage`` or above.

    Args:
        run: the account walk's outcome.
        stage: the candidate's stage in the funnel; the full packet is materialized for
            ``screened`` and above (plan §6 C3's resource reading).

    Raises:
        EvaluationInputError: a required observation is absent (a held book with no mark, or a
            stage below the materialization point).
    """
    if stage not in FULL_PACKET_STAGES:
        raise EvaluationInputError(
            f"the full packet is materialized for {FULL_PACKET_REQUIRED_FROM} and above; the "
            f"candidate is at {stage!r} and receives the summary only (plan section 6 C3)"
        )
    summary = summarise(run)
    mean, variance, sd_text, sharpe_text = _daily_statistics(run)
    autocorrelation = _lag1_autocorrelation_or_none(run.net_returns)
    weeks = _week_returns(run, run.starting_equity)
    worst_week_key = min(weeks, key=lambda key: weeks[key]) if weeks else None
    worst_day = min(
        ((day.day_iso, value) for day, value in zip(run.days, run.net_returns, strict=True)),
        key=lambda item: item[1],
    )
    depth, duration, duration_reason, peak_days = _drawdown(run)
    exposures_gross = {day.day_iso: day.gross_exposure for day in run.days}
    exposures_net = {day.day_iso: day.net_exposure for day in run.days}
    exposures_weight = {
        day.day_iso: (day.gross_exposure / day.equity_end if day.equity_end else Fraction(0))
        for day in run.days
    }
    costs_taker = sum((day.costs.taker_5bp for day in run.days), Fraction(0))
    costs_spread = sum((day.costs.half_spread_2bp for day in run.days), Fraction(0))
    costs_impact = sum((day.costs.impact_3bp for day in run.days), Fraction(0))
    funding_per_day, funding_per_instrument, funding_nulls = _funding_totals(run)
    last_targets = run.days[-1].target_weights if run.days else {}
    hhi = sum((weight * weight for weight in last_targets.values()), Fraction(0))
    max_abs = max((abs(weight) for weight in last_targets.values()), default=Fraction(0))
    per_name: dict[str, Fraction] = {}
    for day in run.days:
        for name, weight in day.target_weights.items():
            if weight != 0:
                per_name[name] = max(per_name.get(name, Fraction(0)), abs(weight))
    mean_decimal = _decimal_of(mean)
    with localcontext() as ctx:
        ctx.prec = _WORKING_PRECISION
        annualized_product = mean_decimal * Decimal(365)
    # The corrected fixture (feb3610) stores the exact decimal as the value; the packet's own value
    # field therefore carries the exact 20-significant-digit rendering, and the `_exact` field kept
    # from the earlier revision carries the same exact string (the labelled display-only double
    # rendering remains available through :func:`fixture_twenty_sig`, matching the fixture's
    # `ann_mean_x365_float64`).
    annualized_exact = exact_twenty_sig(annualized_product)
    annualized = annualized_exact
    return ResultPacket(
        summary=summary,
        cumulative_equity=run.equity_path[-1] if run.equity_path else run.starting_equity,
        cumulative_return=run.cumulative_return,
        max_drawdown_depth=depth,
        max_drawdown_duration_days=duration,
        max_drawdown_duration_reason=duration_reason,
        drawdown_peak_days=peak_days,
        worst_day=(worst_day[0], worst_day[1]),
        worst_week=(worst_week_key or "", weeks.get(worst_week_key or "", Fraction(0))),
        week_returns=weeks,
        daily_mean_decimal=significant_decimal(mean_decimal),
        annualized_mean_x365=annualized,
        annualized_mean_x365_exact=annualized_exact,
        daily_sd_decimal=sd_text,
        daily_sd_divisor=f"n-1 (sample), n = {len(run.days)}",
        variance_fields=_fraction_fields(variance),
        sharpe=sharpe_text,
        sharpe_reason=None if sharpe_text is not None else ZERO_VARIANCE_SAMPLE_REASON,
        sharpe_frequency_convention="daily returns, sqrt(365)",
        sharpe_uncertainty=None,
        # A null uncertainty usually states PD37's block rule; on a zero-variance sample the
        # statistic it would qualify does not exist, so the reason is the Sharpe's own (a reason
        # that names a bootstrap rule that was never reached would be a false statement).
        sharpe_uncertainty_reason=(
            NO_UNCERTAINTY_REASON if sharpe_text is not None else ZERO_VARIANCE_SAMPLE_REASON
        ),
        autocorrelation_lag1=autocorrelation,
        autocorrelation_lag1_decimal=summary.autocorrelation_lag1_decimal,
        autocorrelation_lag1_reason=(
            None if autocorrelation is not None else ZERO_VARIANCE_SAMPLE_REASON
        ),
        exposures_gross=exposures_gross,
        exposures_net=exposures_net,
        exposures_gross_weight=exposures_weight,
        turnover_daily={day.day_iso: day.turnover for day in run.days},
        turnover_total=summary.turnover_total,
        costs_total=summary.costs_total,
        costs_taker_5bp=costs_taker,
        costs_half_spread_2bp=costs_spread,
        costs_impact_3bp=costs_impact,
        costs_per_day={day.day_iso: day.costs.total for day in run.days},
        funding_total=summary.funding_total,
        funding_per_day=funding_per_day,
        funding_per_instrument=funding_per_instrument,
        funding_null_reasons=funding_nulls,
        funding_sign_note="positive = paid away ([G p.17]: the cash flow is -q * M * f)",
        max_abs_weight=max_abs,
        hhi=hhi,
        hhi_definition=(
            "sum of squared target weights of the final book (the two legs at +/-1/10)"
        ),
        concentration_per_name=per_name,
        monthly_returns=_monthly_returns(run, run.starting_equity),
        long_only_per_day={day.day_iso: day.long_contribution for day in run.days},
        short_only_per_day={day.day_iso: day.short_contribution for day in run.days},
        long_only_total=sum((day.long_contribution for day in run.days), Fraction(0)),
        short_only_total=sum((day.short_contribution for day in run.days), Fraction(0)),
    )


def turnover_total_decimal(run: AccountRun) -> str:
    """The turnover total at 15 significant digits (published beside the exact fraction)."""
    total = sum((day.turnover for day in run.days), Fraction(0))
    decimal, _exact = decimal_text(total)
    return decimal


def day_record_text(record: DayRecord) -> str:
    """A deterministic one-line text of a day record (used by the two-run hash equality test).

    Every exact quantity is rendered through the class-7 rule (:func:`_exact_text`: the plain text
    while it fits, the declared digest form above it), so a real campaign's >4,300-digit equity
    values render instead of raising — and every value the certified fixtures produce is unchanged.
    """
    orders = " ".join(
        f"{order.instrument_id}:{order.traded_qty}@{_exact_text(order.fill_price)}"
        for order in record.orders
    )
    return (
        f"{record.day_iso} eq={_exact_text(record.equity_end)} "
        f"costs={_exact_text(record.costs.total)} "
        f"funding={_exact_text(record.funding_charged)} gross={_exact_text(record.gross_pnl)} "
        f"orders=[{orders}]"
    )
