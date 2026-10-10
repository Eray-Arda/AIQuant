"""Offline tests of the Kraken spot fallback client (PB1; [G p.13]).

Kraken data is NOT acquired in Phase 0B: the [G p.13] spot branch fires only on the PD29
measurable trigger. These tests only pin the client's parsing, its allow-list, and the refusals
(no invented OHLCVT host, errors from the venue, malformed bodies). No test performs network I/O.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from aiquant.adapters import kraken as kr
from aiquant.adapters.errors import ParseError
from aiquant.adapters.provenance import PROVENANCE_PATHS

OHLC_URL = "https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=60"


def _payload(rows: list[list[object]], *, errors: list[str] | None = None) -> bytes:
    return json.dumps(
        {
            "error": errors or [],
            "result": {"XXBTZUSD": rows, "last": 1_738_368_000},
        }
    ).encode()


def _row(minute: int) -> list[object]:
    return [
        1_738_368_000 + minute * 60,
        "102429.5",
        "102575.0",
        "102213.0",
        "102494.9",
        "102400.1",
        "538.12",
        97,
    ]


def test_parse_ohlc_payload() -> None:
    ohlc = kr.parse_ohlc_payload(_payload([_row(0), _row(1)]), "kraken")
    assert ohlc.pair == "XXBTZUSD"
    assert ohlc.last_s == 1_738_368_000
    assert len(ohlc.rows) == 2
    first = ohlc.rows[0]
    assert first.time_s == 1_738_368_000
    assert first.open == pytest.approx(102429.5)
    assert first.vwap == pytest.approx(102400.1)
    assert first.count == 97


def test_parse_ohlc_payload_surfaces_venue_errors() -> None:
    body = json.dumps({"error": ["EQuery:Unknown asset pair"], "result": {}}).encode()
    with pytest.raises(ParseError, match="Unknown asset pair"):
        kr.parse_ohlc_payload(body, "kraken")
    with pytest.raises(ParseError, match="not JSON"):
        kr.parse_ohlc_payload(b"{", "kraken")
    with pytest.raises(ParseError, match="missing the result object"):
        kr.parse_ohlc_payload(b'{"error": []}', "kraken")


def test_parse_ohlc_payload_rejects_a_bad_series() -> None:
    with pytest.raises(ParseError, match="expected one pair series"):
        kr.parse_ohlc_payload(b'{"error": [], "result": {"last": 1}}', "kraken")
    with pytest.raises(ParseError, match="expected a JSON array"):
        kr.parse_ohlc_payload(b'{"error": [], "result": {"A": [1], "last": 1}}', "kraken")
    short = _row(0)[:5]
    with pytest.raises(ParseError, match="expected 8 fields"):
        kr.parse_ohlc_payload(_payload([short]), "kraken")


def test_fetch_spot_ohlc_builds_explicit_bounds(make_client: object) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=_payload([_row(0)]))

    client = make_client(handler)  # type: ignore[operator]
    ohlc = kr.fetch_spot_ohlc(client, "XBTUSD", interval_min=60, since_s=1_738_368_000)
    assert seen == [f"{OHLC_URL}&since=1738368000"]
    assert len(ohlc.rows) == 1
    with pytest.raises(ValueError, match="interval_min must be"):
        kr.fetch_spot_ohlc(client, "XBTUSD", interval_min=0)


def test_parse_ohlcvt_csv_is_headerless_and_ordered() -> None:
    text = "1738368000,102429.5,102575.0,102213.0,102494.9,102400.1,538.12,97\n"
    rows = kr.parse_ohlcvt_csv(text, "ohlcvt")
    assert len(rows) == 1
    assert rows[0].count == 97
    with pytest.raises(ParseError, match="numeric time"):
        kr.parse_ohlcvt_csv("time,open,high,low,close,vwap,volume,count\n", "ohlcvt")
    with pytest.raises(ParseError, match="empty body"):
        kr.parse_ohlcvt_csv("\n", "ohlcvt")
    with pytest.raises(ParseError, match="is not after"):
        kr.parse_ohlcvt_csv(text + text, "ohlcvt")


def test_build_ohlcvt_url_requires_a_caller_supplied_https_base() -> None:
    """The archive host and naming are not in the verified facts and are never guessed."""
    assert (
        kr.build_ohlcvt_url("https://history.example.kraken.com/spot", "XBTUSD_60.csv")
        == "https://history.example.kraken.com/spot/XBTUSD_60.csv"
    )
    for bad_base in ("http://x.example", "https://u:p@x.example", "https://x.example?a=1"):
        with pytest.raises(ValueError, match="OHLCVT base URL"):
            kr.build_ohlcvt_url(bad_base, "XBTUSD_60.csv")
    for bad_path in ("/abs.csv", "../escape.csv", "a:b.csv", ""):
        with pytest.raises(ValueError, match="unsafe OHLCVT path"):
            kr.build_ohlcvt_url("https://x.example", bad_path)


def test_kraken_cli_requires_a_pair(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert kr.main(["--repo-root", str(tmp_path)]) == 2
    assert "--ohlc PAIR is required" in capsys.readouterr().err


def test_kraken_cli_requires_a_user_agent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AIQUANT_USER_AGENT", raising=False)
    assert kr.main(["--ohlc", "XBTUSD", "--repo-root", str(tmp_path)]) == 2
    assert "--user-agent" in capsys.readouterr().err


def test_kraken_module_states_spot_only_and_reads_no_key() -> None:
    source = Path(kr.__file__).read_text(encoding="utf-8")
    assert "SPOT ONLY" in source
    assert "not substitutes for perpetual funding, margin or short execution" in source
    assert "API_KEY" not in source
    assert "os.environ" not in source.split("def main(")[0], "import time reads no credential"
    assert kr.KRAKEN_ALLOWED_HOSTS == ("api.kraken.com",)
    assert PROVENANCE_PATHS == (
        "src/aiquant/adapters",
        "src/aiquant/storage",
        "src/aiquant/registry",
    )
