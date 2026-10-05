"""WP4 additions to the shared HTTP client: scoped request headers and the un-followed probe."""

from __future__ import annotations

import logging

import httpx
import pytest

from aiquant.adapters.http import HttpError, RedirectRefusedError

SIMFIN = "https://prod.simfin.com/api/bulk-download/s3?dataset=income&variant=annual&market=us"
S3_HOST = "simfin-bulk-prod.s3-eu-west-1.amazonaws.com"
S3_URL = f"https://{S3_HOST}/free/us-income-annual.zip?X-Amz-Signature=signed-token-value"
SECRET = "synthetic-test-key-0000"  # noqa: S105 (a fictional test constant, not a credential)


def _redirect_then_file(seen: list[httpx.Request]):  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "prod.simfin.com":
            return httpx.Response(302, headers={"location": S3_URL})
        return httpx.Response(200, content=b"zip-bytes", headers={"etag": '"abc"'})

    return handler


def test_header_goes_to_origin_host_only(make_client) -> None:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    client = make_client(_redirect_then_file(seen))
    response = client.get(
        SIMFIN,
        allowed_hosts=("prod.simfin.com", S3_HOST),
        headers={"Authorization": f"api-key {SECRET}"},
    )
    assert response.content == b"zip-bytes"
    assert [r.url.host for r in seen] == ["prod.simfin.com", S3_HOST]
    assert seen[0].headers["authorization"] == f"api-key {SECRET}"
    assert "authorization" not in seen[1].headers
    # the final URL is reduced: no pre-signed query string reaches the response record
    assert response.final_url == f"https://{S3_HOST}/free/us-income-annual.zip"
    assert "signed-token-value" not in response.transfer_note()


def test_header_not_in_urls_or_logs(make_client, caplog) -> None:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    client = make_client(_redirect_then_file(seen))
    with caplog.at_level(logging.DEBUG):
        client.get(
            SIMFIN,
            allowed_hosts=("prod.simfin.com", S3_HOST),
            headers={"Authorization": f"api-key {SECRET}"},
        )
    assert all(SECRET not in str(r.url) for r in seen)
    assert all(SECRET not in record.getMessage() for record in caplog.records)
    assert all("signed-token-value" not in record.getMessage() for record in caplog.records)


def test_header_dropped_on_every_foreign_hop(make_client) -> None:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "prod.simfin.com":
            return httpx.Response(302, headers={"location": "https://other.simfin.test/x"})
        return httpx.Response(200, content=b"ok")

    client = make_client(handler)
    client.get(
        SIMFIN,
        allowed_hosts=("prod.simfin.com", "other.simfin.test"),
        headers={"Authorization": f"api-key {SECRET}"},
    )
    assert "authorization" not in seen[1].headers


@pytest.mark.parametrize(
    "headers",
    [
        {"": "x"},
        {"Bad Name": "x"},
        {"X-Ok": "line\r\nInjected: 1"},
        {"User-Agent": "override"},
    ],
)
def test_bad_headers_rejected(make_client, headers: dict[str, str]) -> None:  # type: ignore[no-untyped-def]
    client = make_client(lambda request: httpx.Response(200, content=b"ok"))
    with pytest.raises(ValueError, match=r"header|User-Agent"):
        client.get("https://example.test/x", headers=headers)


def test_probe_reports_without_following(make_client) -> None:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    client = make_client(_redirect_then_file(seen))
    result = client.probe(
        SIMFIN, allowed_hosts=("prod.simfin.com",), headers={"Authorization": f"api-key {SECRET}"}
    )
    assert result.status_code == 302
    assert result.location_safe == f"https://{S3_HOST}/free/us-income-annual.zip"
    assert len(seen) == 1  # the redirect target was never requested
    assert "signed-token-value" not in repr(result)


def test_probe_returns_body_excerpt_capped(make_client) -> None:  # type: ignore[no-untyped-def]
    body = b'{"message":"Premium dataset selected"}' + b"x" * 5000
    client = make_client(lambda request: httpx.Response(500, content=body))
    result = client.probe(SIMFIN, allowed_hosts=("prod.simfin.com",))
    assert result.status_code == 500
    assert result.body_excerpt.startswith('{"message":"Premium dataset selected"}')
    assert len(result.body_excerpt) <= 512


def test_probe_refuses_http_and_foreign_host(make_client) -> None:  # type: ignore[no-untyped-def]
    client = make_client(lambda request: httpx.Response(200))
    with pytest.raises(RedirectRefusedError):
        client.probe("http://prod.simfin.com/x", allowed_hosts=("prod.simfin.com",))
    with pytest.raises(RedirectRefusedError):
        client.probe("https://elsewhere.test/x", allowed_hosts=("prod.simfin.com",))


def test_probe_transport_error_is_http_error_without_url_details(make_client) -> None:  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot connect to {request.url}")

    client = make_client(handler)
    with pytest.raises(HttpError) as excinfo:
        client.probe(SIMFIN, allowed_hosts=("prod.simfin.com",))
    assert "dataset=" not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
