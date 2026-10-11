"""Offline tests of the Binance USD-M REST client (PB1): funding gap-fill and exchangeInfo.

The recorded page under ``tests/fixtures/synthetic/pb1/recorded`` is the real
``GET /fapi/v1/fundingRate`` response for BTCUSDT over the first day of 2024, so the funding-sign
and mark-price cross-check of the PB1 slice runs against the venue's own bytes. No test performs
network I/O.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType

import httpx
import pytest

from aiquant.adapters import binance_rest as br
from aiquant.adapters.errors import ParseError
from aiquant.adapters.provenance import PROVENANCE_PATHS
from aiquant.storage.snapshot import SnapshotStore

COMMIT = "0123456789abcdef0123456789abcdef01234567"
DAY0_MS = 1_704_067_200_000
DAY_MS = 86_400_000


def _funding_page(rows: list[tuple[int, str, str]]) -> bytes:
    return json.dumps(
        [
            {
                "symbol": "BTCUSDT",
                "fundingTime": funding_time,
                "fundingRate": rate,
                "markPrice": mark,
                "rateType": "Regular",
            }
            for funding_time, rate, mark in rows
        ]
    ).encode()


def _handler(routes: dict[str, bytes], seen: list[str] | None = None) -> object:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if seen is not None:
            seen.append(url)
        body = routes.get(url)
        if body is None:
            return httpx.Response(404, content=b"not found")
        return httpx.Response(200, content=body)

    return handler


def test_parse_funding_payload_from_the_recorded_page(pb1_syn: ModuleType) -> None:
    events = br.parse_funding_payload(
        pb1_syn.recorded("rest_fundingrate_btcusdt_2024_01_page1.json").encode(), "page"
    )
    assert len(events) == 4
    first = events[0]
    assert first.symbol == "BTCUSDT"
    assert first.funding_time_ms == DAY0_MS
    assert first.funding_rate_decimal == pytest.approx(0.00037409)
    assert first.mark_price == pytest.approx(42313.90)
    assert first.rate_type == "Regular"
    assert [e.funding_time_ms for e in events] == [
        DAY0_MS + index * 8 * 3_600_000 for index in range(4)
    ]


def test_parse_funding_payload_rejects_an_error_envelope() -> None:
    envelope = json.dumps(
        {"status": "ERROR", "type": "GENERAL", "code": "99099990", "errorData": "illegal params."}
    ).encode()
    with pytest.raises(ParseError, match="error envelope"):
        br.parse_funding_payload(envelope, "page")
    with pytest.raises(ParseError, match="not JSON"):
        br.parse_funding_payload(b"{", "page")
    with pytest.raises(ParseError, match="expected a JSON list"):
        br.parse_funding_payload(b"null", "page")
    with pytest.raises(ParseError, match="expected a JSON list"):
        br.parse_funding_payload(b'"text"', "page")


def test_parse_funding_payload_rejects_bad_records() -> None:
    with pytest.raises(ParseError, match="missing symbol"):
        br.parse_funding_payload(json.dumps([{"fundingTime": DAY0_MS}]).encode(), "p")
    with pytest.raises(ParseError, match="milliseconds"):
        br.parse_funding_payload(
            json.dumps(
                [{"symbol": "BTCUSDT", "fundingTime": 1_704_067_200, "fundingRate": "0.1"}]
            ).encode(),
            "p",
        )
    with pytest.raises(ParseError, match="not a number"):
        br.parse_funding_payload(
            json.dumps(
                [{"symbol": "BTCUSDT", "fundingTime": DAY0_MS, "fundingRate": "abc"}]
            ).encode(),
            "p",
        )
    with pytest.raises(ParseError, match="not finite"):
        br.parse_funding_payload(
            json.dumps(
                [{"symbol": "BTCUSDT", "fundingTime": DAY0_MS, "fundingRate": "1e999"}]
            ).encode(),
            "p",
        )


def test_funding_rate_url_carries_explicit_bounds_and_a_bounded_page_size() -> None:
    url = br.funding_rate_url("BTCUSDT", start_ms=DAY0_MS, end_ms=DAY0_MS + DAY_MS, limit=1000)
    assert url.startswith("https://fapi.binance.com/fapi/v1/fundingRate?")
    assert "symbol=BTCUSDT" in url
    assert f"startTime={DAY0_MS}" in url
    assert f"endTime={DAY0_MS + DAY_MS}" in url
    assert "limit=1000" in url
    with pytest.raises(ValueError, match="limit must be between"):
        br.funding_rate_url("BTCUSDT", start_ms=0, end_ms=1, limit=1001)


def test_funding_gapfill_paginates_dedupes_and_records_the_bounds(
    make_client: object, store: SnapshotStore
) -> None:
    start, end = DAY0_MS, DAY0_MS + 20 * 3_600_000
    page_size = 3
    page1 = _funding_page([(DAY0_MS + i * 3_600_000, "0.0001", "100.0") for i in range(3)])
    # The second page overlaps the first by one settlement: the event key dedupes it.
    page2 = _funding_page(
        [(DAY0_MS + 3_600_000, "0.0002", "101.0"), (DAY0_MS + 4 * 3_600_000, "0.0003", "102.0")]
    )
    first_url = br.funding_rate_url("BTCUSDT", start_ms=start, end_ms=end, limit=page_size)
    # The cursor advances to the last returned settlement plus one millisecond.
    second_url = br.funding_rate_url(
        "BTCUSDT", start_ms=DAY0_MS + 2 * 3_600_000 + 1, end_ms=end, limit=page_size
    )
    routes = {first_url: page1, second_url: page2}
    seen: list[str] = []
    client = make_client(_handler(routes, seen))  # type: ignore[operator]
    fill = br.funding_rate_gapfill(
        store,
        client,
        "BTCUSDT",
        start_ms=start,
        end_ms=end,
        adapter_commit=COMMIT,
        page_size=page_size,
    )
    assert len(seen) == 2
    assert fill.pages == 2
    assert fill.duplicates_dropped == 1
    assert [e.funding_time_ms for e in fill.events] == [
        DAY0_MS,
        DAY0_MS + 3_600_000,
        DAY0_MS + 2 * 3_600_000,
        DAY0_MS + 4 * 3_600_000,
    ]
    assert len(fill.events) == len({(e.symbol, e.funding_time_ms) for e in fill.events})
    assert fill.last_returned_funding_time_ms == DAY0_MS + 4 * 3_600_000
    assert fill.start_ms == start
    assert fill.end_ms == end
    assert fill.page_size == page_size
    assert len(fill.snapshots) == 2, "every raw page is preserved as its own snapshot"
    first = store.get_snapshot(fill.snapshots[0].snapshot_id)
    assert "startTime=" in first.coverage
    assert "last_funding_time_ms=" in first.coverage
    assert "funding_interval_hours is not returned by this endpoint" in first.coverage
    assert first.row_count == 3
    assert first.schema_version == br.FUNDING_SCHEMA_VERSION


def test_funding_gapfill_stops_on_a_short_page(make_client: object, store: SnapshotStore) -> None:
    start, end = DAY0_MS, DAY0_MS + DAY_MS
    url = br.funding_rate_url("BTCUSDT", start_ms=start, end_ms=end, limit=1000)
    routes = {url: _funding_page([(DAY0_MS, "0.0001", "100.0")])}
    seen: list[str] = []
    client = make_client(_handler(routes, seen))  # type: ignore[operator]
    fill = br.funding_rate_gapfill(
        store, client, "BTCUSDT", start_ms=start, end_ms=end, adapter_commit=COMMIT
    )
    assert len(seen) == 1
    assert fill.pages == 1
    assert len(fill.events) == 1


def test_funding_gapfill_refuses_a_non_advancing_cursor(
    make_client: object, store: SnapshotStore
) -> None:
    start, end = DAY0_MS, DAY0_MS + DAY_MS
    page = _funding_page([(DAY0_MS + i, "0.0001", "100.0") for i in range(3)])
    handler = lambda request: httpx.Response(200, content=page)  # noqa: E731
    client = make_client(handler)  # type: ignore[operator]
    with pytest.raises(ParseError, match="did not advance the cursor"):
        br.funding_rate_gapfill(
            store, client, "BTCUSDT", start_ms=start, end_ms=end, adapter_commit=COMMIT, page_size=3
        )


def test_funding_gapfill_refuses_a_page_of_another_symbol(
    make_client: object, store: SnapshotStore
) -> None:
    start, end = DAY0_MS, DAY0_MS + DAY_MS
    page = json.dumps(
        [{"symbol": "ETHUSDT", "fundingTime": DAY0_MS, "fundingRate": "0.1"}]
    ).encode()
    client = make_client(lambda request: httpx.Response(200, content=page))  # type: ignore[operator]
    with pytest.raises(ParseError, match="returned symbol"):
        br.funding_rate_gapfill(
            store, client, "BTCUSDT", start_ms=start, end_ms=end, adapter_commit=COMMIT
        )


def test_funding_gapfill_validates_its_bounds(store: SnapshotStore, make_client: object) -> None:
    client = make_client(lambda request: httpx.Response(200, content=b"[]"))  # type: ignore[operator]
    with pytest.raises(ValueError, match="must be before"):
        br.funding_rate_gapfill(
            store, client, "BTCUSDT", start_ms=10, end_ms=10, adapter_commit=COMMIT
        )
    with pytest.raises(ValueError, match="page_size must be between"):
        br.funding_rate_gapfill(
            store, client, "BTCUSDT", start_ms=0, end_ms=10, adapter_commit=COMMIT, page_size=1001
        )


def test_exchange_info_is_flagged_current_only(make_client: object, store: SnapshotStore) -> None:
    payload = json.dumps(
        {
            "timezone": "UTC",
            "serverTime": 1_791_530_164_009,
            "rateLimits": [{"rateLimitType": "REQUEST_WEIGHT", "limit": 2400}],
            "symbols": [
                {"symbol": "BTCUSDT", "contractType": "PERPETUAL"},
                {"symbol": "BTCUSDT_210625", "contractType": "CURRENT_QUARTER"},
            ],
        }
    ).encode()
    seen: list[str] = []
    client = make_client(_handler({br.EXCHANGE_INFO_URL: payload}, seen))  # type: ignore[operator]
    info = br.exchange_info_snapshot(store, client, adapter_commit=COMMIT)
    assert seen == [br.EXCHANGE_INFO_URL]
    assert info.symbol_count == 2
    assert info.perpetual_count == 1
    assert info.server_time_ms == 1_791_530_164_009
    assert info.snapshot.schema_version == "binance-um-exchangeinfo-json-current_only-v1"
    assert info.snapshot.coverage.startswith(br.CURRENT_ONLY_FLAG)
    assert "cannot prove the historical universe" in info.snapshot.coverage
    assert "2400" in info.snapshot.coverage
    assert info.snapshot.row_count == 2
    assert info.snapshot.row_count_basis == "caller_supplied"


def test_exchange_info_rejects_a_body_without_symbols(
    make_client: object, store: SnapshotStore
) -> None:
    client = make_client(_handler({br.EXCHANGE_INFO_URL: b"[]"}))  # type: ignore[operator]
    with pytest.raises(ParseError, match="expected a JSON object"):
        br.exchange_info_snapshot(store, client, adapter_commit=COMMIT)
    client2 = make_client(_handler({br.EXCHANGE_INFO_URL: b"{}"}))  # type: ignore[operator]
    with pytest.raises(ParseError, match="missing the symbols array"):
        br.exchange_info_snapshot(store, client2, adapter_commit=COMMIT)


def test_spot_exchange_info_is_flagged_current_only(
    make_client: object, store: SnapshotStore
) -> None:
    """The spot payload shape: a spot row carries no ``contractType`` (or the explicit ``SPOT``).

    The row's filters are the real payload's own families (``LOT_SIZE.stepSize`` and
    ``NOTIONAL.minNotional``); a USD-M contract row in the same body is not a spot row.
    """
    payload = json.dumps(
        {
            "timezone": "UTC",
            "serverTime": 1_791_530_164_009,
            "rateLimits": [{"rateLimitType": "REQUEST_WEIGHT", "limit": 6000}],
            "symbols": [
                {
                    "symbol": "BTCUSDT",
                    "status": "TRADING",
                    "filters": [
                        {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"},
                        {"filterType": "LOT_SIZE", "stepSize": "0.00001000"},
                        {"filterType": "ICEBERG_PARTS", "limit": 100},
                        {"filterType": "NOTIONAL", "minNotional": "5"},
                    ],
                },
                {"symbol": "ETHUSDT", "contractType": "SPOT", "filters": []},
                {"symbol": "BTCUSDT_210625", "contractType": "CURRENT_QUARTER", "filters": []},
            ],
        }
    ).encode()
    seen: list[str] = []
    client = make_client(_handler({br.SPOT_EXCHANGE_INFO_URL: payload}, seen))  # type: ignore[operator]
    info = br.spot_exchange_info_snapshot(store, client, adapter_commit=COMMIT)
    assert seen == [br.SPOT_EXCHANGE_INFO_URL]
    assert br.SPOT_EXCHANGE_INFO_URL == "https://api.binance.com/api/v3/exchangeInfo"
    assert info.symbol_count == 3
    assert info.spot_count == 2, "the untyped row and the explicit SPOT row are spot rows"
    assert info.server_time_ms == 1_791_530_164_009
    assert info.snapshot.url == br.SPOT_EXCHANGE_INFO_URL
    assert info.snapshot.schema_version == "binance-spot-exchangeinfo-json-current_only-v1"
    assert info.snapshot.coverage.startswith(br.CURRENT_ONLY_FLAG)
    assert "cannot prove the historical universe" in info.snapshot.coverage
    assert "spot_symbols=2" in info.snapshot.coverage
    assert "6000" in info.snapshot.coverage
    assert info.snapshot.row_count == 3
    assert info.snapshot.row_count_basis == "caller_supplied"


def test_spot_exchange_info_refuses_a_usdm_payload(
    make_client: object, store: SnapshotStore, tmp_path: Path
) -> None:
    """A USD-M payload declares no spot row and is refused, never ingested as spot metadata."""
    payload = json.dumps(
        {
            "serverTime": 1_791_530_164_009,
            "symbols": [
                {"symbol": "BTCUSDT", "contractType": "PERPETUAL"},
                {"symbol": "BTCUSDT_210625", "contractType": "CURRENT_QUARTER"},
            ],
        }
    ).encode()
    client = make_client(_handler({br.SPOT_EXCHANGE_INFO_URL: payload}))  # type: ignore[operator]
    with pytest.raises(ParseError, match="declares no spot row"):
        br.spot_exchange_info_snapshot(store, client, adapter_commit=COMMIT)
    assert not (tmp_path / "raw" / "binance").exists(), "a refused payload is never ingested"
    client2 = make_client(_handler({br.SPOT_EXCHANGE_INFO_URL: b"[]"}))  # type: ignore[operator]
    with pytest.raises(ParseError, match="expected a JSON object"):
        br.spot_exchange_info_snapshot(store, client2, adapter_commit=COMMIT)
    client3 = make_client(_handler({br.SPOT_EXCHANGE_INFO_URL: b"{}"}))  # type: ignore[operator]
    with pytest.raises(ParseError, match="missing the symbols array"):
        br.spot_exchange_info_snapshot(store, client3, adapter_commit=COMMIT)


def test_parse_utc_ms() -> None:
    assert br.parse_utc_ms("2024-01-01T00:00:00Z") == DAY0_MS
    assert br.parse_utc_ms("2024-01-01T00:00:00.000+00:00") == DAY0_MS
    with pytest.raises(ValueError, match="no UTC offset"):
        br.parse_utc_ms("2024-01-01T00:00:00")
    with pytest.raises(ValueError, match="is not UTC"):
        br.parse_utc_ms("2024-01-01T03:00:00+03:00")
    with pytest.raises(ValueError, match="sub-millisecond"):
        br.parse_utc_ms("2024-01-01T00:00:00.000123Z")


def _git(repo: Path, *args: str) -> None:
    import subprocess

    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), "-c", "user.email=t@example.test", "-c", "user.name=t", *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


def _repo(root: Path) -> Path:
    root.mkdir()
    _git(root, "init", "-q")
    for rel in (*PROVENANCE_PATHS, "docs"):
        (root / rel).mkdir(parents=True)
        (root / rel / "f.txt").write_text("a")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _cli_args(tmp_path: Path, repo: Path, *extra: str) -> list[str]:
    return [
        "--user-agent",
        "aiquant-tests (offline)",
        "--registry",
        str(tmp_path / "reg.sqlite"),
        "--raw-root",
        str(tmp_path / "raw"),
        "--repo-root",
        str(repo),
        "--min-interval-s",
        "0",
        *extra,
    ]


def test_rest_cli_requires_a_user_agent_and_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AIQUANT_USER_AGENT", raising=False)
    assert br.main([]) == 2
    assert "choose --exchange-info" in capsys.readouterr().err
    repo = _repo(tmp_path / "r")
    without_agent = [
        "--registry",
        str(tmp_path / "reg.sqlite"),
        "--raw-root",
        str(tmp_path / "raw"),
        "--repo-root",
        str(repo),
        "--exchange-info",
    ]
    assert br.main(without_agent) == 2
    assert "--user-agent" in capsys.readouterr().err
    assert br.main(_cli_args(tmp_path, repo, "--funding", "--symbol", "BTCUSDT")) == 2
    assert "needs --symbol, --start and --end" in capsys.readouterr().err


def test_rest_cli_funding_run_prints_the_recorded_page(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    pb1_syn: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(tmp_path / "r")
    url = br.funding_rate_url("BTCUSDT", start_ms=DAY0_MS, end_ms=DAY0_MS + DAY_MS, limit=1000)
    routes = {url: pb1_syn.recorded("rest_fundingrate_btcusdt_2024_01_page1.json").encode()}
    real = br.HttpClient

    def factory(config: object) -> object:
        return real(config, transport=httpx.MockTransport(_handler(routes)))  # type: ignore[arg-type]

    monkeypatch.setattr(br, "HttpClient", factory)
    status = br.main(
        _cli_args(
            tmp_path,
            repo,
            "--funding",
            "--symbol",
            "BTCUSDT",
            "--start",
            "2024-01-01T00:00:00Z",
            "--end",
            "2024-01-02T00:00:00Z",
        )
    )
    out = capsys.readouterr().out
    assert status == 0
    assert "4 events over 1 page(s)" in out
    assert "last_returned_funding_time_ms=1704153600000" in out
    assert "rate=0.00037409" in out
    assert (tmp_path / "raw" / "binance").is_dir()


def test_rest_cli_spot_exchange_info_run_prints_the_snapshot(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--spot-exchange-info`` snapshots the spot payload and prints its identity and counts."""
    repo = _repo(tmp_path / "r")
    payload = json.dumps(
        {
            "serverTime": 1_791_530_164_009,
            "symbols": [
                {
                    "symbol": "BTCUSDT",
                    "filters": [
                        {"filterType": "LOT_SIZE", "stepSize": "0.00001000"},
                        {"filterType": "NOTIONAL", "minNotional": "5"},
                    ],
                }
            ],
        }
    ).encode()
    routes = {br.SPOT_EXCHANGE_INFO_URL: payload}
    real = br.HttpClient

    def factory(config: object) -> object:
        return real(config, transport=httpx.MockTransport(_handler(routes)))  # type: ignore[arg-type]

    monkeypatch.setattr(br, "HttpClient", factory)
    status = br.main(_cli_args(tmp_path, repo, "--spot-exchange-info"))
    out = capsys.readouterr().out
    assert status == 0
    assert "spot exchangeInfo binance-" in out
    assert "spot_symbols=1" in out
    assert (tmp_path / "raw" / "binance").is_dir()
