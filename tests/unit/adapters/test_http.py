"""HTTP client: required User-Agent, bounded retry/backoff, rate limiter, no secret logging."""

from __future__ import annotations

import logging

import httpx
import pytest

from aiquant.adapters.errors import AdapterError
from aiquant.adapters.http import (
    HttpClientConfig,
    HttpError,
    HttpStatusError,
    RateLimiter,
    RetryExhaustedError,
    backoff_delays,
    safe_url,
)

from .conftest import FakeClock

URL = "https://example.test/data/file.csv"


def test_user_agent_is_required_no_default() -> None:
    with pytest.raises(TypeError):
        HttpClientConfig()  # type: ignore[call-arg]


@pytest.mark.parametrize("bad", ["", "   ", "agent\r\nX-Injected: 1", "agent\x00"])
def test_user_agent_rejects_blank_and_control_characters(bad: str) -> None:
    with pytest.raises(ValueError, match="user_agent"):
        HttpClientConfig(user_agent=bad)


def test_user_agent_must_be_str() -> None:
    with pytest.raises(TypeError):
        HttpClientConfig(user_agent=123)  # type: ignore[arg-type]


def test_user_agent_header_is_sent(make_client) -> None:  # type: ignore[no-untyped-def]
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["user-agent"])
        return httpx.Response(200, content=b"ok")

    client = make_client(handler, user_agent="Example Corp research@example.test")
    assert client.get(URL).content == b"ok"
    assert seen == ["Example Corp research@example.test"]


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"max_attempts": 0}, "max_attempts"),
        ({"max_attempts": True}, "max_attempts"),
        ({"timeout_s": 0}, "timeout_s"),
        ({"backoff_base_s": -1.0}, "backoff"),
        ({"backoff_factor": 0.5}, "backoff_factor"),
        ({"min_interval_s": -0.1}, "min_interval_s"),
    ],
)
def test_config_validation(kwargs: dict[str, object], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        HttpClientConfig(user_agent="ua", **kwargs)  # type: ignore[arg-type]


def test_backoff_schedule_is_exponential_and_capped() -> None:
    cfg = HttpClientConfig(
        user_agent="ua", max_attempts=6, backoff_base_s=1.0, backoff_factor=2.0, backoff_max_s=10.0
    )
    assert backoff_delays(cfg) == [1.0, 2.0, 4.0, 8.0, 10.0]
    assert backoff_delays(HttpClientConfig(user_agent="ua", max_attempts=1)) == []


def test_retries_on_429_and_5xx_with_exact_delays(make_client, clock: FakeClock) -> None:  # type: ignore[no-untyped-def]
    statuses = iter([429, 503, 500, 200])
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        status = next(statuses)
        calls.append(status)
        return httpx.Response(status, content=b"body")

    client = make_client(handler, max_attempts=5, backoff_base_s=1.0, backoff_factor=2.0)
    assert client.get(URL).status_code == 200
    assert calls == [429, 503, 500, 200]
    assert clock.sleeps == [1.0, 2.0, 4.0]


def test_retries_on_connection_error(make_client, clock: FakeClock) -> None:  # type: ignore[no-untyped-def]
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, content=b"ok")

    client = make_client(handler, max_attempts=3)
    assert client.get(URL).content == b"ok"
    assert attempts["n"] == 3
    assert clock.sleeps == [1.0, 2.0]


def test_no_retry_on_404(make_client, clock: FakeClock) -> None:  # type: ignore[no-untyped-def]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(404)

    client = make_client(handler, max_attempts=5)
    with pytest.raises(HttpStatusError) as info:
        client.get(URL)
    assert info.value.status_code == 404
    assert calls["n"] == 1
    assert clock.sleeps == []


def test_retry_is_bounded(make_client, clock: FakeClock) -> None:  # type: ignore[no-untyped-def]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    client = make_client(handler, max_attempts=3)
    with pytest.raises(RetryExhaustedError) as info:
        client.get(URL)
    assert calls["n"] == 3
    assert info.value.attempts == 3
    assert clock.sleeps == [1.0, 2.0]


def test_single_attempt_means_no_retry(make_client, clock: FakeClock) -> None:  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    client = make_client(handler, max_attempts=1)
    with pytest.raises(RetryExhaustedError):
        client.get(URL)
    assert clock.sleeps == []


def test_retry_after_is_honoured_but_capped(make_client, clock: FakeClock) -> None:  # type: ignore[no-untyped-def]
    responses = iter(
        [
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(503, headers={"Retry-After": "999"}),
            httpx.Response(429, headers={"Retry-After": "not-a-number"}),
            httpx.Response(200),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return next(responses)

    client = make_client(handler, max_attempts=4, backoff_base_s=1.0, backoff_max_s=30.0)
    assert client.get(URL).status_code == 200
    # delays: max(1, 7) = 7; min(30, max(2, 999)) = 30; unparsable header -> schedule value 4
    assert clock.sleeps == [7.0, 30.0, 4.0]


def test_unsupported_protocol_is_not_retried(make_client, clock: FakeClock) -> None:  # type: ignore[no-untyped-def]
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.UnsupportedProtocol("unsupported", request=request)

    client = make_client(handler, max_attempts=5)
    with pytest.raises(HttpError, match="UnsupportedProtocol"):
        client.get("ftp://example.test/file")
    assert calls["n"] == 1
    assert clock.sleeps == []


def test_http_errors_are_adapter_errors() -> None:
    assert issubclass(HttpStatusError, AdapterError)
    assert issubclass(RetryExhaustedError, AdapterError)


def test_response_keeps_only_allow_listed_headers(make_client) -> None:  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x",
            headers={
                "Content-Type": "text/csv",
                "Content-Disposition": 'attachment; filename="a.csv"',
                "Set-Cookie": "session=SECRETCOOKIE",
                "ETag": '"abc"',
            },
        )

    response = make_client(handler).get(URL + "?token=SECRETQUERY")
    assert response.content_type == "text/csv"
    assert response.content_disposition == 'attachment; filename="a.csv"'
    assert response.etag == '"abc"'
    assert "SECRETQUERY" not in response.url
    assert not hasattr(response, "headers")


# ------------------------------------------------------------------ rate limiter


def test_rate_limiter_enforces_minimum_interval(clock: FakeClock) -> None:
    limiter = RateLimiter(2.0, monotonic=clock.monotonic, sleep=clock.sleep)
    limiter.wait()  # first call never sleeps
    assert clock.sleeps == []
    limiter.wait()  # immediately again: waits the full interval
    assert clock.sleeps == [2.0]
    clock.now += 0.5
    limiter.wait()  # 0.5 s elapsed, waits the remaining 1.5 s
    assert clock.sleeps == [2.0, 1.5]
    clock.now += 5.0
    limiter.wait()  # more than the interval elapsed: no sleep
    assert clock.sleeps == [2.0, 1.5]


def test_rate_limiter_zero_interval_never_sleeps(clock: FakeClock) -> None:
    limiter = RateLimiter(0.0, monotonic=clock.monotonic, sleep=clock.sleep)
    for _ in range(5):
        limiter.wait()
    assert clock.sleeps == []


def test_rate_limiter_rejects_negative_interval() -> None:
    with pytest.raises(ValueError, match="min_interval_s"):
        RateLimiter(-1.0)


def test_client_rate_limits_every_attempt_including_retries(make_client, clock: FakeClock) -> None:  # type: ignore[no-untyped-def]
    statuses = iter([500, 200, 200])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(next(statuses))

    client = make_client(handler, max_attempts=3, min_interval_s=5.0, backoff_base_s=1.0)
    client.get(URL)
    # attempt 1 at t0; backoff sleeps 1.0; the limiter then tops up to 5.0 total: sleeps 4.0
    assert clock.sleeps == [1.0, 4.0]
    client.get(URL)  # next request is 5 s after the previous attempt started? it was just made
    assert clock.sleeps[-1] == 5.0


# ------------------------------------------------------------------ no secret logging


def test_safe_url_drops_query_fragment_and_userinfo() -> None:
    assert (
        safe_url("https://user:pw@host.test:8443/a/b.csv?api_key=SECRET#frag")
        == "https://host.test:8443/a/b.csv"
    )
    assert safe_url("https://host.test/x") == "https://host.test/x"


def test_no_query_or_headers_in_logs_or_errors(
    make_client, caplog: pytest.LogCaptureFixture
) -> None:  # type: ignore[no-untyped-def]
    secret = "SECRETKEY123"  # noqa: S105
    statuses = iter([500, 200])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(next(statuses))

    client = make_client(handler, user_agent="Identity user@example.test", max_attempts=3)
    with caplog.at_level(logging.DEBUG):
        client.get(f"{URL}?api_key={secret}")
    assert secret not in caplog.text
    assert "user@example.test" not in caplog.text  # headers are never logged
    assert "api_key" not in caplog.text
    assert "https://example.test/data/file.csv" in caplog.text


def test_errors_do_not_leak_query_or_chain(make_client, caplog: pytest.LogCaptureFixture) -> None:  # type: ignore[no-untyped-def]
    secret = "SECRETKEY456"  # noqa: S105

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("missing"):
            return httpx.Response(404)
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    client = make_client(handler, max_attempts=2)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(HttpStatusError) as status_info:
            client.get(f"https://example.test/missing?token={secret}")
        with pytest.raises(RetryExhaustedError) as exhausted_info:
            client.get(f"https://example.test/data?token={secret}")
    for info in (status_info, exhausted_info):
        assert secret not in str(info.value)
        assert info.value.__cause__ is None
        assert info.value.__suppress_context__
    assert secret not in caplog.text
