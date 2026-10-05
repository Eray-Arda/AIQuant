"""WP8 universe functions: every rejection path, exactness, order invariance, no look-ahead."""

from __future__ import annotations

import math
from datetime import date
from fractions import Fraction

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aiquant.calendar import nyse
from aiquant.equity.universe import (
    BASE_NO_QUOTE,
    DOLLAR_VOLUME_MINIMUM_USD,
    DV_BELOW_MIN,
    DV_INCOMPLETE,
    PRICE_BAND_HALF_WIDTH_USD,
    PRICE_BELOW_MIN,
    PRICE_MINIMUM_USD,
    PRICE_SPLIT_UNCERTAIN,
    PRICE_STRADDLES,
    PRICE_UNSUPPORTED,
    PriceEvidence,
    SecurityMonthInput,
    SessionQuote,
    UniverseInputError,
    absent_session_reason,
    build_month,
    decision_window,
    dollar_volume_screen,
    exact_decimal_from_float,
    first_row_as_of,
    price_screen,
    rebalance_preview,
    window_from_rows,
)

DECISION = date(2024, 2, 29)
SESSIONS = decision_window(DECISION)
START = date(2020, 11, 5)
HYP = settings(derandomize=True, max_examples=60, deadline=None)


def usable(close: str = "20.00", volume: int = 100_000) -> SessionQuote:
    return SessionQuote(Fraction(close), volume)


def good_window(quote: SessionQuote | None = None) -> tuple[SessionQuote | None, ...]:
    return tuple(quote or usable() for _ in range(60))


def member(
    security_id: str = "A",
    *,
    window: tuple[SessionQuote | None, ...] | None = None,
    price: PriceEvidence | None = None,
    **kw: object,
) -> SecurityMonthInput:
    base: dict[str, object] = {
        "type_exclusion": None,
        "identifier_exclusion": None,
        "financial_class": None,
        "first_row_session": START,
    }
    base.update(kw)
    return SecurityMonthInput(
        security_id=security_id,
        window=window if window is not None else good_window(),
        price=price if price is not None else PriceEvidence(Fraction("20.00"), 1, "ok"),
        **base,  # type: ignore[arg-type]
    )


def run(*items: SecurityMonthInput, **kw: object):  # type: ignore[no-untyped-def]
    return build_month(DECISION, SESSIONS, list(items), **kw)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- constants, exactness
def test_constants_are_exact_and_equal_the_guide_values() -> None:
    assert PRICE_MINIMUM_USD == 5
    assert Fraction(1, 200) == PRICE_BAND_HALF_WIDTH_USD
    assert DOLLAR_VOLUME_MINIMUM_USD == 1_000_000


def test_exact_decimal_from_float_is_the_vendor_decimal_string() -> None:
    assert exact_decimal_from_float(0.63) == Fraction(63, 100)
    assert exact_decimal_from_float(4.995) == Fraction(999, 200)
    assert 0.1 + 0.2 != 0.3  # the float path would be wrong; the decimal string path is exact
    assert exact_decimal_from_float(0.3) == Fraction(3, 10)
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(UniverseInputError):
            exact_decimal_from_float(bad)


# --------------------------------------------------------------------------- input validation
def test_session_quote_validation() -> None:
    with pytest.raises(UniverseInputError):
        SessionQuote(None, 0)  # missing quote without reason
    with pytest.raises(UniverseInputError):
        SessionQuote(None, 0, "not_a_reason")
    with pytest.raises(UniverseInputError):
        SessionQuote(Fraction(1), 0, "no_trade")  # usable quote with a reason
    with pytest.raises(UniverseInputError):
        SessionQuote(Fraction(-1, 100), 0)
    with pytest.raises(UniverseInputError):
        SessionQuote(Fraction(1), -1)
    with pytest.raises(UniverseInputError):
        SessionQuote(Fraction(1), True)
    assert SessionQuote(Fraction(1), None).is_usable
    assert SessionQuote(Fraction(0), 5).is_usable  # a sub-cent price rounded to 0.00
    assert not SessionQuote(None, 5, "unknown").is_usable


def test_price_evidence_validation() -> None:
    with pytest.raises(UniverseInputError):
        PriceEvidence(Fraction(1), 1, "mystery")
    with pytest.raises(UniverseInputError):
        PriceEvidence(None, 1, "ok")
    with pytest.raises(UniverseInputError):
        PriceEvidence(Fraction(1), None, "ok")
    with pytest.raises(UniverseInputError):
        PriceEvidence(Fraction(1), 0, "ok")
    with pytest.raises(UniverseInputError):
        PriceEvidence(Fraction(1), 2, "unsupported_split_pattern")


# --------------------------------------------------------------------------- price screen
@pytest.mark.parametrize(
    ("close", "factor", "status", "code"),
    [
        ("5.005", 1, "pass", None),  # band low exactly 5.000 (5.005 - 0.005): equality passes
        ("5.00", 1, "straddles", PRICE_STRADDLES),
        ("4.99", 1, "fail", PRICE_BELOW_MIN),
        ("4.995", 1, "straddles", PRICE_STRADDLES),  # band high exactly 5: not wholly below
        ("0.63", 8, "pass", None),  # fixture 02 P06: band low exactly 5
        ("0.62", 8, "straddles", PRICE_STRADDLES),  # P07
        ("4.00", 2, "pass", None),  # adjusted below 5 but raw 8
    ],
)
def test_price_screen_edges(close: str, factor: int, status: str, code: str | None) -> None:
    result = price_screen(PriceEvidence(Fraction(close), factor, "ok"))
    assert result.status == status
    assert result.exclusion_code == code


@pytest.mark.parametrize("status", ["unsupported_split_pattern", "splits_not_assessable"])
def test_unsupported_raw_close_is_excluded_not_guessed(status: str) -> None:
    result = price_screen(PriceEvidence(Fraction(12), None, status, "unknown", "whatever"))
    assert result.status == "missing"
    assert result.exclusion_code == PRICE_UNSUPPORTED
    assert result.raw_close is None
    assert result.raw_close_missing is not None
    assert result.raw_close_missing.reason_code == "unknown"
    assert result.raw_close_missing.detail == status


def test_price_screen_rejects_a_missing_quote() -> None:
    with pytest.raises(UniverseInputError):
        price_screen(PriceEvidence(None, None, "quote_missing", "no_trade", "x"))


# --------------------------------------------------------------------------- D65 U8
def test_split_date_uncertain_is_excluded_with_its_own_code() -> None:
    for close, factor in (("50.00", 2), ("2.00", 2), ("2.50", 2), ("100.00", 1)):
        evidence = PriceEvidence(Fraction(close), factor, "ok", split_date_uncertain=True)
        result = price_screen(evidence)
        assert (result.status, result.exclusion_code) == ("uncertain", PRICE_SPLIT_UNCERTAIN)
        # the raw close and band are still reported (computed with the upper-bound factor)
        assert result.raw_close == Fraction(close) * factor
        assert result.band == Fraction(factor, 200)
    certain = price_screen(PriceEvidence(Fraction("50.00"), 2, "ok", split_date_uncertain=False))
    assert (certain.status, certain.exclusion_code) == ("pass", None)


def test_split_date_uncertain_needs_an_ok_raw_close() -> None:
    with pytest.raises(UniverseInputError, match="uncertainty"):
        PriceEvidence(None, None, "unsupported_split_pattern", split_date_uncertain=True)


def test_split_date_uncertain_price_stage_precedence_and_month_counts() -> None:
    uncertain = PriceEvidence(Fraction("50.00"), 2, "ok", split_date_uncertain=True)
    only_price = member("A", price=uncertain)
    price_and_volume = member("B", window=good_window(usable("20.00", 1_000)), price=uncertain)
    plain = member("C")
    month = run(only_price, price_and_volume, plain)
    got = {i: (p, f) for i, p, f in month.excluded}
    assert got["A"] == (PRICE_SPLIT_UNCERTAIN, (PRICE_SPLIT_UNCERTAIN,))
    # P-W4: the price stage comes first, the later screens are still listed
    assert got["B"] == (PRICE_SPLIT_UNCERTAIN, (PRICE_SPLIT_UNCERTAIN, DV_BELOW_MIN))
    assert month.eligible_ids == ("C",)
    assert dict(month.primary_reason_breakdown) == {PRICE_SPLIT_UNCERTAIN: 2}
    assert month.universe_count == 3  # stays in U, counted in the excluded fraction
    assert month.fraction_excluded == Fraction(2, 3)
    # a base-condition failure outranks the price stage (type, identifier, listing, then price)
    typed = member("D", type_exclusion="security_type_fund", price=uncertain)
    out = run(typed).records[0]
    assert (out.in_universe, out.base_exclusion_reason) == (False, "security_type_fund")


# --------------------------------------------------------------------------- D64 dollar volume
def test_zero_volume_usable_session_keeps_a_genuine_zero_dollar_volume() -> None:
    quotes = [usable("20.00", 0)] + [usable("20.00", 100_000)] * 59
    screen = dollar_volume_screen(tuple(quotes), SESSIONS, first_row_session=START)
    assert screen.status == "available"
    assert (screen.n_usable, screen.n_missing) == (60, 0)
    assert screen.dollar_volume_by_session[0] == 0  # a genuine 0, not missing
    assert screen.missing_sessions == ()
    assert screen.median == 2_000_000


def test_zero_volume_sessions_count_as_zero_in_the_median_and_can_fail_the_screen() -> None:
    # 31 zero-volume sessions: the 30th and 31st ordered values are both 0 -> median 0 -> fails
    quotes = [usable("20.00", 0)] * 31 + [usable("20.00", 1_000_000)] * 29
    screen = dollar_volume_screen(tuple(quotes), SESSIONS, first_row_session=START)
    assert (screen.x30, screen.x31, screen.median) == (0, 0, 0)
    assert screen.exclusion_code == DV_BELOW_MIN
    # 30 zeros: x30 = 0, x31 = 20,000,000: median 10,000,000 (the zeros are values, not gaps)
    thirty = [usable("20.00", 0)] * 30 + [usable("20.00", 1_000_000)] * 30
    screen = dollar_volume_screen(tuple(thirty), SESSIONS, first_row_session=START)
    assert (screen.x30, screen.x31, screen.median) == (0, 20_000_000, 10_000_000)


def test_zero_volume_does_not_make_a_quote_missing_in_the_month() -> None:
    window = (usable("20.00", 0), *good_window()[1:])
    month = run(member("A", window=window))
    (rec,) = month.records
    assert rec.in_universe
    assert rec.eligible
    assert rec.dollar_volume is not None
    assert rec.dollar_volume.n_missing == 0


def test_absent_session_reason_is_public_and_matches_the_screen() -> None:
    first = SESSIONS[10]
    assert absent_session_reason(SESSIONS[3], first, None).reason_code == "pre_listing"
    assert absent_session_reason(SESSIONS[3], None, None).reason_code == "pre_listing"
    left = absent_session_reason(SESSIONS[3], first, SESSIONS[5])
    assert (left.reason_code, left.detail) == ("unknown", "before_export_start")
    interior = absent_session_reason(SESSIONS[20], first, None)
    assert (interior.reason_code, interior.detail) == ("unknown", "row_absent_interior")


# --------------------------------------------------------------------------- D62 basis counts
def test_type_basis_is_recorded_and_counted_for_members_of_u() -> None:
    month = run(
        member("A", type_basis="state_of_incorporation"),
        member("B", type_basis="business_address_fallback"),
        member("C", type_basis="business_address_fallback"),
        member("D"),
        member("E", type_exclusion="security_type_fund", type_basis="state_of_incorporation"),
    )
    assert dict(month.type_basis_in_universe) == {
        "business_address_fallback": 2,
        "none": 1,
        "state_of_incorporation": 1,
    }
    recs = {r.security_id: r.type_basis for r in month.records}
    assert recs["B"] == "business_address_fallback"
    assert recs["E"] == "state_of_incorporation"  # recorded for an excluded id too


# --------------------------------------------------------------------------- dollar volume
def test_dollar_volume_window_length_is_enforced() -> None:
    with pytest.raises(UniverseInputError):
        dollar_volume_screen(good_window()[:59], SESSIONS, first_row_session=START)
    with pytest.raises(UniverseInputError):
        dollar_volume_screen(good_window(), SESSIONS[:59], first_row_session=START)


def test_median_is_the_mean_of_the_30th_and_31st_values() -> None:
    quotes = [usable("10.00", 90_000)] * 30 + [usable("10.00", 110_000)] * 30
    screen = dollar_volume_screen(tuple(quotes), SESSIONS, first_row_session=START)
    assert (screen.x30, screen.x31) == (900_000, 1_100_000)
    assert screen.median == 1_000_000
    assert screen.passes is True  # equality passes


def test_keep_series_false_changes_nothing_but_the_series() -> None:
    quotes = tuple(usable("10.00", 100_000 + i) for i in range(60))
    full = dollar_volume_screen(quotes, SESSIONS, first_row_session=START)
    lean = dollar_volume_screen(quotes, SESSIONS, first_row_session=START, keep_series=False)
    assert lean.dollar_volume_by_session == ()
    assert (lean.median, lean.passes, lean.n_usable) == (full.median, full.passes, full.n_usable)


def test_volume_missing_is_a_missing_session_never_zero() -> None:
    quotes = [*good_window()[:-1], SessionQuote(Fraction(20), None)]
    screen = dollar_volume_screen(tuple(quotes), SESSIONS, first_row_session=START)
    assert screen.status == "unavailable"
    assert screen.exclusion_code == DV_INCOMPLETE
    (missing,) = screen.missing_sessions
    assert (missing.reason_code, missing.detail) == ("unknown", "volume_missing")


def test_absent_row_reasons_pre_listing_interior_and_before_export_start() -> None:
    first = SESSIONS[10]
    quotes: list[SessionQuote | None] = [None] * 10 + [usable()] * 50
    quotes[30] = None
    screen = dollar_volume_screen(tuple(quotes), SESSIONS, first_row_session=first)
    by_session = {m.session: (m.reason_code, m.detail) for m in screen.missing_sessions}
    assert by_session[SESSIONS[0]] == ("pre_listing", "before_first_row")
    assert by_session[SESSIONS[30]] == ("unknown", "row_absent_interior")
    # sessions before the export start are left-censored, not pre_listing
    censored = dollar_volume_screen(
        tuple(quotes), SESSIONS, first_row_session=first, history_start_session=SESSIONS[5]
    )
    by_session = {m.session: m.detail for m in censored.missing_sessions}
    assert by_session[SESSIONS[0]] == "before_export_start"
    assert by_session[SESSIONS[7]] == "before_first_row"


# --------------------------------------------------------------------------- the month
def test_month_input_validation() -> None:
    items = [member("A")]
    with pytest.raises(UniverseInputError, match="60"):
        build_month(DECISION, SESSIONS[:59], items)
    with pytest.raises(UniverseInputError, match="ascending"):
        build_month(DECISION, (SESSIONS[1], SESSIONS[0], *SESSIONS[2:]), items)
    with pytest.raises(UniverseInputError, match="decision session"):
        build_month(SESSIONS[-2], SESSIONS, items)
    with pytest.raises(UniverseInputError, match="duplicate"):
        run(member("A"), member("A"))
    with pytest.raises(UniverseInputError, match="type code"):
        run(member("A", type_exclusion="bogus"))
    with pytest.raises(UniverseInputError, match="identifier code"):
        run(member("A", identifier_exclusion="bogus"))
    with pytest.raises(UniverseInputError, match="financial class"):
        run(member("A", financial_class="broker"))
    with pytest.raises(UniverseInputError, match="entries"):
        run(member("A", window=good_window()[:59]))
    with pytest.raises(UniverseInputError, match="non-empty"):
        run(member(""))
    with pytest.raises(UniverseInputError, match="price evidence"):
        run(
            SecurityMonthInput("A", None, None, None, good_window(), START, None),
        )


def test_empty_month_has_undefined_fraction_not_zero() -> None:
    month = run()
    assert month.universe_count == 0
    assert month.fraction_excluded is None


def test_base_conditions_order_and_all_failures_listed() -> None:
    quote = SessionQuote(None, 0, "no_trade", "zero_ohlc_zero_volume")
    window = (*good_window()[:-1], quote)
    month = run(
        member(
            "A",
            type_exclusion="security_type_etf",
            identifier_exclusion="shared_isin",
            window=window,
        )
    )
    (record,) = month.records
    assert record.base_exclusion_reason == "security_type_etf"
    assert record.all_failing_base_conditions == (
        "security_type_etf",
        "shared_isin",
        BASE_NO_QUOTE,
    )
    assert record.base_exclusion_data_reason is not None
    assert record.base_exclusion_data_reason.reason_code == "no_trade"
    assert month.universe_count == 0
    assert month.fraction_excluded is None  # base exclusions are outside U (D59 U9)


def test_no_quote_reasons_pre_listing_and_terminated() -> None:
    absent = (*good_window()[:-1], None)
    listed_later = member("L", window=(None,) * 60, first_row_session=date(2024, 3, 4))
    never = member("N", window=(None,) * 60, first_row_session=None)
    stopped = member("T", window=absent, first_row_session=START)
    month = run(listed_later, never, stopped)
    reasons = {i: r.reason_code for i, r in month.outside_universe}
    assert reasons == {"L": "pre_listing", "N": "pre_listing", "T": "terminated"}


def test_screens_in_order_with_all_failures_and_primary_reason() -> None:
    low_price_low_volume = member(
        "A", window=good_window(usable("3.00", 10_000)), price=PriceEvidence(Fraction(3), 1, "ok")
    )
    unsupported_incomplete = member(
        "B",
        window=(None, *good_window()[1:]),
        price=PriceEvidence(Fraction(12), None, "unsupported_split_pattern"),
    )
    straddler = member("C", price=PriceEvidence(Fraction("5.00"), 1, "ok"))
    low_volume_only = member("D", window=good_window(usable("20.00", 1_000)))
    good = member("E")
    month = run(low_price_low_volume, unsupported_incomplete, straddler, low_volume_only, good)
    got = {i: (p, f) for i, p, f in month.excluded}
    assert got["A"] == (PRICE_BELOW_MIN, (PRICE_BELOW_MIN, DV_BELOW_MIN))
    assert got["B"] == (PRICE_UNSUPPORTED, (PRICE_UNSUPPORTED, DV_INCOMPLETE))
    assert got["C"] == (PRICE_STRADDLES, (PRICE_STRADDLES,))
    assert got["D"] == (DV_BELOW_MIN, (DV_BELOW_MIN,))
    assert month.eligible_ids == ("E",)
    assert month.fraction_excluded == Fraction(4, 5)
    assert dict(month.primary_reason_breakdown) == {
        DV_BELOW_MIN: 1,
        PRICE_BELOW_MIN: 1,
        PRICE_STRADDLES: 1,
        PRICE_UNSUPPORTED: 1,
    }
    assert month.incidence_by_reason[DV_BELOW_MIN] == 2  # A and D
    assert month.incidence_by_reason[DV_INCOMPLETE] == 1  # B (median not evaluated)
    assert (
        sum(month.primary_reason_breakdown.values()) == month.universe_count - month.eligible_count
    )


def test_financial_flags_stay_in_the_universe_and_in_n() -> None:
    month = run(member("A", financial_class="bank"), member("B", financial_class="insurer"))
    assert month.eligible_count == 2
    assert dict(month.financial_flags_in_eligible) == {"bank": ("A",), "insurer": ("B",)}
    recs = {r.security_id: r for r in month.records}
    assert recs["A"].accounting_recipes_reason == "financial_statement_meaning_bank"
    assert recs["B"].accounting_recipes_reason == "financial_statement_meaning_insurer"
    assert recs["A"].accounting_recipes_status == "excluded"


def test_decision_window_and_first_row_helpers() -> None:
    assert len(SESSIONS) == 60
    assert SESSIONS[0] == date(2023, 12, 4)  # fixture 05 window of A
    with pytest.raises(nyse.NotASessionError):
        decision_window(date(2024, 3, 2))
    quote = usable()
    rows = {date(2024, 1, 3): quote, date(2024, 3, 5): quote}
    assert first_row_as_of(rows, DECISION) == date(2024, 1, 3)
    assert first_row_as_of({date(2024, 3, 5): quote}, DECISION) is None
    assert window_from_rows(rows, SESSIONS)[SESSIONS.index(date(2024, 1, 3))] == quote


@pytest.mark.parametrize(
    ("n", "status", "details", "k"),
    [
        (100, "available", (), 20),
        (99, "unavailable", ("BELOW_MIN_LEG_NAMES", "BELOW_MIN_TOTAL_NAMES"), 19),
        (0, "unavailable", ("BELOW_MIN_LEG_NAMES", "BELOW_MIN_TOTAL_NAMES"), 0),
        (102, "available", (), 20),
    ],
)
def test_rebalance_preview(n: int, status: str, details: tuple[str, ...], k: int) -> None:
    preview = rebalance_preview(n)
    assert (preview.status, preview.details, preview.leg_size_floor_0_2_n) == (status, details, k)
    assert preview.reason_code == (None if status == "available" else "unknown")


# --------------------------------------------------------------------------- properties
quote_strategy = st.one_of(
    st.none(),
    st.just(SessionQuote(None, 0, "no_trade", "zero_ohlc_zero_volume")),
    st.builds(
        lambda cents, volume: SessionQuote(Fraction(cents, 100), volume),
        st.integers(min_value=1, max_value=4000),
        st.integers(min_value=0, max_value=2_000_000),
    ),
)
LONG = nyse.sessions(date(2023, 6, 1), date(2024, 3, 20))  # rows before the window and after d
POS_D = LONG.index(DECISION)


@st.composite
def histories(draw: st.DrawFn) -> dict[date, SessionQuote]:
    """Mostly usable rows, so that both outcomes of the screens occur."""
    base = st.one_of(st.just(usable("20.00", 100_000)), st.just(usable()), quote_strategy)
    rows: dict[date, SessionQuote] = {}
    for s in LONG:
        q = draw(base)
        if q is not None:
            rows[s] = q
    return rows


def _month_from_rows(rows: dict[date, SessionQuote], sid: str = "A") -> tuple[object, ...]:
    window = window_from_rows(rows, SESSIONS)
    close = window[-1].close_usd if window[-1] is not None else None
    price = PriceEvidence(close, 1, "ok") if close is not None else None
    item = SecurityMonthInput(sid, None, None, None, window, first_row_as_of(rows, DECISION), price)
    month = build_month(DECISION, SESSIONS, [item])
    (rec,) = month.records
    return (rec, month.universe_count, month.eligible_count)


@HYP
@given(rows=histories(), future=st.lists(quote_strategy, min_size=0, max_size=8))
def test_prefix_vs_full_equality(
    rows: dict[date, SessionQuote], future: list[SessionQuote | None]
) -> None:
    """Nothing dated after the decision session changes the decision (the screens read only the
    window; a first row after d is the same as no row yet)."""
    prefix = {s: q for s, q in rows.items() if s <= DECISION}
    assert _month_from_rows(prefix) == _month_from_rows(rows)
    later = [s for s in LONG if s > DECISION]
    mutated = {**prefix, **{s: q for s, q in zip(later, future, strict=False) if q is not None}}
    assert _month_from_rows(prefix) == _month_from_rows(mutated)


@HYP
@given(rows=histories())
def test_rows_older_than_the_window_do_not_change_the_screens(
    rows: dict[date, SessionQuote],
) -> None:
    window_start = SESSIONS[0]
    trimmed = {s: q for s, q in rows.items() if s >= window_start}
    a = _month_from_rows(rows)[0]
    # compare screens only (first_row differs when old rows are dropped, so the reason details of
    # leading absent sessions may legitimately differ, never the decision itself)
    b = _month_from_rows(trimmed)[0]
    assert a.eligible == b.eligible  # type: ignore[attr-defined]
    assert a.in_universe == b.in_universe  # type: ignore[attr-defined]


@HYP
@given(
    order=st.permutations(["A", "B", "C", "D", "E", "F"]),
    volumes=st.lists(st.integers(1_000, 400_000), min_size=6, max_size=6),
)
def test_result_is_independent_of_input_order(order: list[str], volumes: list[int]) -> None:
    by_id = {
        sid: member(sid, window=good_window(usable("10.00", v)))
        for sid, v in zip("ABCDEF", volumes, strict=True)
    }
    reference = build_month(DECISION, SESSIONS, [by_id[s] for s in "ABCDEF"])
    shuffled = build_month(DECISION, SESSIONS, [by_id[s] for s in order])
    assert shuffled == reference


@settings(
    derandomize=True, max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
@given(
    vols=st.lists(st.integers(0, 3_000_000), min_size=60, max_size=60),
    cents=st.integers(1, 5000),
)
def test_median_matches_the_exact_definition(vols: list[int], cents: int) -> None:
    close = Fraction(cents, 100)
    screen = dollar_volume_screen(
        tuple(SessionQuote(close, v) for v in vols), SESSIONS, first_row_session=START
    )
    ordered = sorted(close * v for v in vols)
    assert screen.median == (ordered[29] + ordered[30]) / 2
    assert screen.passes is (screen.median >= 1_000_000)
