"""Dividend-basis audit (WP9 review S5) on synthetic series with a known basis."""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction

import polars as pl

from aiquant.audit.dividend_basis import (
    VERDICT_INCONCLUSIVE,
    VERDICT_RAW,
    VERDICT_SAME,
    audit_dividend_basis,
    audit_security,
    classify_event,
    closer_hypothesis,
    implied_dividend_interval,
)

H = Fraction(1, 200)


def test_interval_contains_the_true_dividend_when_prices_are_cent_rounded() -> None:
    # raw 100 -> 99 with dividend 1.00 on a 100.00 close: A_prev/C_prev = (1 - 1/100) A_t/C_t
    close_prev, close_now = Fraction(100), Fraction(99)
    adj_now = Fraction(99)
    adj_prev = Fraction(99)  # 100 x (1 - 1/100)
    low, high = implied_dividend_interval(close_prev, adj_prev, close_now, adj_now) or (0, 0)
    assert low <= 1 <= high
    assert high - low < Fraction(3, 2)


def test_interval_is_none_for_a_vanishing_adjusted_price() -> None:
    assert (
        implied_dividend_interval(Fraction(1), Fraction(1), Fraction(1), Fraction(1, 200)) is None
    )


def test_classify_event_hypotheses() -> None:
    interval = (Fraction(99, 100), Fraction(101, 100))  # the vendor applied a dividend of about 1
    assert classify_event(Fraction(1), 4, interval) == "same_basis"
    assert classify_event(Fraction(4), 4, interval) == "raw_basis"
    assert classify_event(Fraction(7), 4, interval) == "neither"
    # with F = 1 the hypotheses coincide and the call would be 'both' (such rows are not audited)
    assert classify_event(Fraction(1), 1, interval) == "both"
    assert closer_hypothesis(Fraction(7), 4, interval) == "raw_basis"
    assert closer_hypothesis(Fraction(1, 2), 1, (Fraction(1, 4), Fraction(1, 4))) == "tie"
    assert closer_hypothesis(Fraction(3, 2), 2, (Fraction(1), Fraction(1))) == "raw_basis"


def _series(*, dividend_basis: str, factor: int = 4) -> pl.DataFrame:
    """Raw close 100 with a dividend of 2.00 (raw) on day 10 and a later split of ``factor``."""
    n = 40
    dates = [date(2023, 1, 2) + timedelta(days=i) for i in range(n)]
    raw = [Fraction(100) + (i % 3) for i in range(n)]
    close = [r / factor for r in raw]  # split-adjusted, the vendor rounds to cents
    div_raw = {10: Fraction(2)}
    prev = close[9]
    d_adj = div_raw[10] / factor
    ratio = 1 - d_adj / prev
    adj = [c * (ratio if i < 10 else 1) for i, c in enumerate(close)]

    def cents(x: Fraction) -> float:
        return round(float(x), 2)

    dividend = [None] * n
    dividend[10] = cents(d_adj if dividend_basis == "same" else div_raw[10])  # type: ignore[call-overload]
    return pl.DataFrame(
        {
            "SimFinId": [1] * n,
            "Date": dates,
            "Close": [cents(c) for c in close],
            "Adj. Close": [cents(a) for a in adj],
            "Dividend": dividend,
            "quote_status": ["ok"] * n,
        }
    )


def _factors(bars: pl.DataFrame, factor: int) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "simfin_id": [1] * bars.height,
            "Date": bars["Date"],
            "cumulative_split_factor": [factor] * bars.height,
        }
    )


def test_same_basis_is_verified() -> None:
    bars = _series(dividend_basis="same")
    report = audit_dividend_basis(bars, _factors(bars, 4))
    assert report.counts == {"same_basis": 1}
    assert report.verdict == VERDICT_SAME
    assert report.n_securities_same_only == 1
    assert report.neither_closer_to == {}


def test_raw_basis_dividend_is_detected_not_assumed_away() -> None:
    bars = _series(dividend_basis="raw")
    report = audit_dividend_basis(bars, _factors(bars, 4))
    assert report.counts == {"raw_basis": 1}
    assert report.verdict == VERDICT_RAW
    assert report.n_securities_raw_only == 1


def test_no_events_is_inconclusive_and_unsplit_rows_are_not_audited() -> None:
    bars = _series(dividend_basis="same")
    report = audit_dividend_basis(bars, _factors(bars, 1))  # F = 1: hypotheses coincide
    assert report.n_events == 0
    assert report.verdict == VERDICT_INCONCLUSIVE
    bars_none = bars.with_columns(pl.lit(None, dtype=pl.Float64).alias("Dividend"))
    assert audit_dividend_basis(bars_none, _factors(bars, 4)).n_events == 0


def test_mixed_evidence_is_inconclusive() -> None:
    a = _series(dividend_basis="same")
    b = _series(dividend_basis="raw").with_columns(pl.lit(2, dtype=pl.Int64).alias("SimFinId"))
    bars = pl.concat([a, b])
    factors = pl.concat(
        [_factors(a, 4), _factors(b, 4).with_columns(pl.lit(2, dtype=pl.Int64).alias("simfin_id"))]
    )
    report = audit_dividend_basis(bars, factors)
    assert report.counts == {"raw_basis": 1, "same_basis": 1}
    assert report.verdict == VERDICT_INCONCLUSIVE


def test_audit_security_skips_unassessable_rows() -> None:
    dates = [date(2023, 1, 2) + timedelta(days=i) for i in range(4)]
    adj = [10.0, 10.0, 10.0, 10.0]
    div = [None, 0.5, 0.5, 0.0]
    close = [
        10.0,
        10.0,
        0.0,
        10.0,
    ]  # a non-positive close on row 2: skipped, as is the 0.0 dividend
    events = audit_security(1, dates, close, adj, div, [4, 4, 4, 4])
    assert [e.session for e in events] == [dates[1]]
    # no factor (unsupported raw close) or a non-positive adjusted close: nothing is assessed
    assert audit_security(1, dates, [10.0] * 4, adj, div, [None] * 4) == []
    assert audit_security(1, dates, [10.0] * 4, [10.0, 0.0, 10.0, 10.0], div, [4] * 4) == []
    # an adjusted price that is too small to bound the ratio
    tiny = [10.0, 0.004, 10.0, 10.0]
    assert audit_security(1, dates, [10.0] * 4, tiny, [None, 0.5, None, None], [4] * 4) == []
