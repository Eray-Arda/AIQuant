"""SEC fair-access policy: read the stated limits from the guidance page, never hard-assume them.

Guide basis: [G p.5] ("Use an identifying User-Agent, rate-limited requests and retry/backoff
consistent with SEC access guidance"). The guidance page is saved as a raw snapshot by
``sec_edgar.acquire_fair_access_policy``; this module parses its text (pure, offline) and
validates a chosen request rate against the maximum the page states. Design:
``specs/wp6_design.md`` sections 2.1 and 4.6.

The engineering default of :data:`ENGINEERING_DEFAULT_REQUESTS_PER_SECOND` is NOT a research
threshold and not an assumption about the SEC limit: it is checked at run time against the maximum
parsed from the page that was fetched in the same session.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Final

from aiquant.adapters.errors import ParseError

__all__ = [
    "ENGINEERING_DEFAULT_REQUESTS_PER_SECOND",
    "FAIR_ACCESS_URL",
    "FairAccessText",
    "choose_min_interval_s",
    "parse_fair_access_page",
]

FAIR_ACCESS_URL: Final = "https://www.sec.gov/os/accessing-edgar-data"
"""The guidance page named by the task; it answers 301 to the current path on the same host."""

ENGINEERING_DEFAULT_REQUESTS_PER_SECOND: Final = 4
"""Engineering default (40 percent of the 10 requests/second stated on 2026-10-04). Validated
against the maximum parsed from the guidance page at run time (specs/wp6_design.md 9.1)."""

_RATE_RE: Final = re.compile(
    r"^Current max request rate:\s*(\d{1,6})\s+requests?\s*/\s*second\.?$", re.IGNORECASE
)
_UA_START: Final = "please declare your user agent in request headers"
_UA_STOP: Final = "we do not offer technical support"
_UA_MAX_PARAGRAPHS: Final = 16
_BLOCK_TAGS: Final = frozenset(
    {
        "p",
        "li",
        "ul",
        "ol",
        "div",
        "table",
        "tr",
        "td",
        "th",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "br",
        "section",
        "article",
        "header",
        "footer",
        "body",
    }
)


class _ParagraphExtractor(HTMLParser):
    """Collect whitespace-collapsed text paragraphs; inline tags (b, strong, a) do not break one."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []
        self._buffer: list[str] = []
        self._skip_depth = 0

    def _flush(self) -> None:
        text = " ".join("".join(self._buffer).split())
        self._buffer.clear()
        if text:
            self.paragraphs.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._buffer.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


@dataclass(frozen=True)
class FairAccessText:
    """The two facts the adapter relies on, extracted verbatim from the guidance page.

    Attributes:
        stated_max_requests_per_second: the integer in "Current max request rate: N
            requests/second."
        stated_rate_text: that sentence, verbatim (whitespace collapsed).
        user_agent_lines: the paragraphs from "Please declare your user agent in request
            headers:" up to (excluding) "We do not offer technical support ...", verbatim.
    """

    stated_max_requests_per_second: int
    stated_rate_text: str
    user_agent_lines: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.stated_max_requests_per_second < 1:
            raise ValueError("stated_max_requests_per_second must be >= 1")

    @property
    def user_agent_text(self) -> str:
        """The User-Agent requirement lines joined for a coverage note."""
        return " / ".join(self.user_agent_lines)


def parse_fair_access_page(html_bytes: bytes) -> FairAccessText:
    """Extract the stated maximum request rate and the User-Agent requirement text.

    Raises:
        ParseError: the page is not decodable, the rate sentence is absent or appears with two
            different values, or the User-Agent block cannot be delimited. Nothing is assumed:
            without a stated limit no data request may be made.
    """
    try:
        text = html_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise ParseError("fair-access page is not valid UTF-8") from None
    extractor = _ParagraphExtractor()
    extractor.feed(text)
    extractor.close()
    paragraphs = extractor.paragraphs

    rates: dict[int, str] = {}
    for paragraph in paragraphs:
        match = _RATE_RE.match(paragraph)
        if match is not None:
            rates.setdefault(int(match.group(1)), paragraph)
    if len(rates) != 1:
        raise ParseError(
            "fair-access page: expected exactly one distinct 'Current max request rate: N "
            f"requests/second.' sentence, found {len(rates)}; the limit is never assumed"
        )
    ((rate, rate_text),) = rates.items()

    start = next((i for i, p in enumerate(paragraphs) if p.lower().startswith(_UA_START)), None)
    if start is None:
        raise ParseError("fair-access page: the User-Agent declaration paragraph was not found")
    lines: list[str] = []
    for paragraph in paragraphs[start:]:
        if paragraph.lower().startswith(_UA_STOP):
            break
        lines.append(paragraph)
        if len(lines) > _UA_MAX_PARAGRAPHS:
            raise ParseError("fair-access page: the User-Agent block is not delimited")
    else:
        raise ParseError("fair-access page: the end of the User-Agent block was not found")
    if len(lines) < 2:
        raise ParseError("fair-access page: the User-Agent block is empty")
    return FairAccessText(
        stated_max_requests_per_second=rate,
        stated_rate_text=rate_text,
        user_agent_lines=tuple(lines),
    )


def choose_min_interval_s(stated_max_requests_per_second: int, requests_per_second: float) -> float:
    """The limiter interval for ``requests_per_second``, validated against the stated maximum.

    Request starts spaced ``1/r`` seconds apart put at most ``floor(r) + 1`` requests into a
    closed one-second window, so the rate is accepted only if ``floor(r) + 1`` does not exceed
    the maximum the guidance page states.

    Raises:
        ValueError: if the rate is not positive and finite, or reaches the stated maximum.
    """
    if (
        isinstance(requests_per_second, bool)
        or not math.isfinite(requests_per_second)
        or requests_per_second <= 0
    ):
        raise ValueError("requests_per_second must be a positive finite number")
    if stated_max_requests_per_second < 1:
        raise ValueError("stated_max_requests_per_second must be >= 1")
    worst_case_in_one_second = math.floor(requests_per_second) + 1
    if worst_case_in_one_second > stated_max_requests_per_second:
        raise ValueError(
            f"requests_per_second={requests_per_second} could put {worst_case_in_one_second} "
            f"requests into one second; the stated maximum is {stated_max_requests_per_second} "
            "requests/second: choose a rate strictly below it"
        )
    return 1.0 / requests_per_second
