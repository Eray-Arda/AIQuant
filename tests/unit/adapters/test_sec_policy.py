"""SEC fair-access policy: the limit is read from the page, never hard-assumed."""

from __future__ import annotations

import math

import pytest

from aiquant.adapters.errors import ParseError
from aiquant.adapters.sec_policy import (
    ENGINEERING_DEFAULT_REQUESTS_PER_SECOND,
    FairAccessText,
    choose_min_interval_s,
    parse_fair_access_page,
)

from .test_sec_support import guidance_html


def test_rate_and_user_agent_text_are_extracted_verbatim() -> None:
    parsed = parse_fair_access_page(guidance_html())
    assert parsed.stated_max_requests_per_second == 10
    assert parsed.stated_rate_text == "Current max request rate: 10 requests/second."
    assert parsed.user_agent_lines == (
        "Please declare your user agent in request headers:",
        "Sample Declared Bot Request Headers:",
        "User-Agent:",
        "Sample Company Name AdminContact@<sample company domain>.com",
        "Accept-Encoding:",
        "gzip, deflate",
        "Host:",
        "www.sec.gov",
    )
    assert "Sample Company Name AdminContact@<sample company domain>.com" in parsed.user_agent_text


def test_text_inside_script_is_ignored() -> None:
    # The fixture's <script> says 999 requests/second; only the visible sentence counts.
    assert parse_fair_access_page(guidance_html()).stated_max_requests_per_second == 10


def test_a_different_stated_rate_is_followed_not_assumed() -> None:
    parsed = parse_fair_access_page(guidance_html("Current max request rate: 5 requests/second."))
    assert parsed.stated_max_requests_per_second == 5


def test_missing_rate_sentence_raises() -> None:
    with pytest.raises(ParseError, match="never assumed"):
        parse_fair_access_page(guidance_html("Please moderate your requests."))


def test_two_different_rate_sentences_raise() -> None:
    page = guidance_html().replace(
        b"<p>We do not offer technical support",
        b"<p>Current max request rate: 7 requests/second.</p><p>We do not offer technical support",
    )
    with pytest.raises(ParseError, match="exactly one distinct"):
        parse_fair_access_page(page)


def test_the_same_sentence_twice_is_one_rate() -> None:
    page = guidance_html().replace(
        b"<p>We do not offer technical support",
        b"<p>Current max request rate: 10 requests/second.</p><p>We do not offer technical support",
    )
    assert parse_fair_access_page(page).stated_max_requests_per_second == 10


def test_missing_user_agent_block_raises() -> None:
    page = guidance_html().replace(b"declare your", b"mention your")
    with pytest.raises(ParseError, match="User-Agent declaration"):
        parse_fair_access_page(page)


def test_user_agent_block_without_end_marker_raises() -> None:
    page = guidance_html().replace(b"We do not offer technical support", b"Other closing text")
    with pytest.raises(ParseError, match="end of the User-Agent block"):
        parse_fair_access_page(page)


def test_runaway_user_agent_block_raises() -> None:
    filler = b"".join(b"<p>line %d</p>" % i for i in range(40))
    page = guidance_html().replace(b"<p>We do not offer technical support", filler + b"<p>x</p>")
    with pytest.raises(ParseError, match="not delimited"):
        parse_fair_access_page(page)


def test_empty_user_agent_block_raises() -> None:
    page = (
        b"<p>Current max request rate: 10 requests/second.</p>"
        b"<p>Please declare your user agent in request headers:</p>"
        b"<p>We do not offer technical support</p>"
    )
    with pytest.raises(ParseError, match="empty"):
        parse_fair_access_page(page)


def test_non_utf8_page_raises() -> None:
    with pytest.raises(ParseError, match="UTF-8"):
        parse_fair_access_page(b"\xff\xfe\x00")


def test_stated_rate_must_be_positive() -> None:
    with pytest.raises(ValueError, match="stated_max"):
        FairAccessText(0, "x", ("a", "b"))


def test_engineering_default_is_strictly_below_the_stated_maximum() -> None:
    interval = choose_min_interval_s(10, ENGINEERING_DEFAULT_REQUESTS_PER_SECOND)
    assert interval == 0.25
    assert 1 / interval < 10


@pytest.mark.parametrize("rate", [1, 2.5, 4, 9, 9.5])
def test_accepted_rates_never_put_more_than_the_maximum_in_a_second(rate: float) -> None:
    interval = choose_min_interval_s(10, rate)
    assert interval == pytest.approx(1 / rate)
    assert math.floor(rate) + 1 <= 10


@pytest.mark.parametrize("rate", [10, 10.5, 11, 100])
def test_a_rate_at_or_above_the_stated_maximum_is_refused(rate: float) -> None:
    with pytest.raises(ValueError, match="strictly below"):
        choose_min_interval_s(10, rate)


@pytest.mark.parametrize("rate", [0, -1, math.nan, math.inf, True])
def test_a_non_positive_or_non_finite_rate_is_refused(rate: float) -> None:
    with pytest.raises(ValueError, match="positive finite"):
        choose_min_interval_s(10, rate)


def test_the_default_is_refused_when_the_page_states_a_lower_limit() -> None:
    with pytest.raises(ValueError, match="strictly below"):
        choose_min_interval_s(4, ENGINEERING_DEFAULT_REQUESTS_PER_SECOND)
    assert choose_min_interval_s(5, ENGINEERING_DEFAULT_REQUESTS_PER_SECOND) == 0.25


def test_stated_maximum_of_zero_is_refused() -> None:
    with pytest.raises(ValueError, match="stated_max"):
        choose_min_interval_s(0, 1)
