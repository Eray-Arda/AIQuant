"""Shared helpers for the WP6 SEC tests (offline; fictional CIK 0000999001 and values only).

Also checks that the synthetic fixtures themselves are valid and fictional.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import httpx

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic" / "wp6"
REPO_ROOT = Path(__file__).resolve().parents[3]
COMMIT = "0123456789abcdef0123456789abcdef01234567"

# A unique marker standing in for a personal User-Agent: it must never appear in a log record,
# an exception, a manifest, a registry row or a report.
UA_MARKER = "Zeta Research zeta-marker-7431@example.invalid"
UA_EMAIL_PART = "zeta-marker-7431"

CIK = "0000999001"
GUIDANCE_URL = "https://www.sec.gov/os/accessing-edgar-data"
GUIDANCE_FINAL_URL = (
    "https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data"
)
SUBMISSIONS_URL = f"https://data.sec.gov/submissions/CIK{CIK}.json"
SHARD_URL = f"https://data.sec.gov/submissions/CIK{CIK}-submissions-001.json"
FACTS_URL = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIK}.json"
CONCEPT_URL = (
    f"https://data.sec.gov/api/xbrl/companyconcept/CIK{CIK}/us-gaap/StockholdersEquity.json"
)

# Accessions of the synthetic issuer (fictional).
A_8K = "0009990010-24-000001"
A_10K = "0009990010-24-000002"
A_10Q = "0009990010-24-000003"
A_10KA = "0009990010-24-000004"
A_10K_2025 = "0009990010-25-000001"
A_10K_2019 = "0009990010-19-000001"
A_10K_1999 = "0009990010-99-000001"


def fixture_bytes(name: str) -> bytes:
    """The raw bytes of a synthetic fixture file."""
    return (FIXTURES / name).read_bytes()


def guidance_html(rate_text: str | None = None) -> bytes:
    """The synthetic guidance page, optionally with the stated rate sentence replaced."""
    content = fixture_bytes("fair_access_page.html")
    if rate_text is None:
        return content
    return content.replace(b"Current max request rate: 10 requests/second.", rate_text.encode())


class SecServer:
    """A recording fake of the SEC hosts for ``httpx.MockTransport``.

    ``overrides`` maps a URL to ``(status, headers, body)`` or a list of such tuples consumed one
    per request (the last one repeats), to script failures.
    """

    def __init__(
        self,
        overrides: dict[
            str, tuple[int, dict[str, str], bytes] | list[tuple[int, dict[str, str], bytes]]
        ]
        | None = None,
    ) -> None:
        self.calls: list[httpx.Request] = []
        self._overrides = dict(overrides or {})
        self._static = {
            GUIDANCE_FINAL_URL: (200, {"content-type": "text/html"}, guidance_html()),
            SUBMISSIONS_URL: (200, {}, fixture_bytes(f"submissions_CIK{CIK}.json")),
            SHARD_URL: (200, {}, fixture_bytes(f"CIK{CIK}-submissions-001.json")),
            FACTS_URL: (200, {}, fixture_bytes(f"companyfacts_CIK{CIK}.json")),
            CONCEPT_URL: (
                200,
                {},
                fixture_bytes(f"companyconcept_StockholdersEquity_CIK{CIK}.json"),
            ),
            GUIDANCE_URL: (301, {"location": GUIDANCE_FINAL_URL}, b""),
        }

    def set_override(self, url: str, entry: tuple[int, dict[str, str], bytes]) -> None:
        """Serve ``entry`` for ``url`` from now on (simulates a refreshed vendor file)."""
        self._overrides[url] = entry

    @property
    def urls(self) -> list[str]:
        """Every requested URL, in order."""
        return [str(call.url) for call in self.calls]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        scripted = self._overrides.get(url)
        if isinstance(scripted, list):
            entry = scripted.pop(0) if len(scripted) > 1 else scripted[0]
        elif scripted is not None:
            entry = scripted
        else:
            entry = self._static.get(url, (404, {}, b"not found"))
        status, headers, body = entry
        return httpx.Response(status, headers=headers, content=body)


def transport_for(server: SecServer) -> httpx.MockTransport:
    """A mock transport serving ``server``."""
    handler: Callable[[httpx.Request], httpx.Response] = server
    return httpx.MockTransport(handler)


def test_fixtures_are_valid_json_and_fictional() -> None:
    for name in (
        f"submissions_CIK{CIK}.json",
        f"CIK{CIK}-submissions-001.json",
        f"companyfacts_CIK{CIK}.json",
        f"companyconcept_StockholdersEquity_CIK{CIK}.json",
    ):
        json.loads(fixture_bytes(name))
    facts = json.loads(fixture_bytes(f"companyfacts_CIK{CIK}.json"))
    assert facts["cik"] == 999001
    assert facts["entityName"] == "Fictional Widgets Corp"
    assert b"Apple" not in fixture_bytes(f"companyfacts_CIK{CIK}.json")
