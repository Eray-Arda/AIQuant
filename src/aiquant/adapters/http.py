"""Shared HTTP client for the data adapters: identifying User-Agent, bounded retry/backoff,
minimum-interval rate limiting, https-only redirects restricted to a per-call host allow-list,
a response-size cap, a total per-request deadline, and no logging of query strings or headers.

Guide basis: [G p.5] ("Use an identifying User-Agent, rate-limited requests and retry/backoff
consistent with SEC access guidance"). Design: ``specs/wp5_design.md`` section 4.1.

The defaults of :class:`HttpClientConfig` are engineering defaults, not research thresholds, and
are listed in the design document and the decision log. A caller with its own published limit
(SEC, SimFin) must set ``min_interval_s`` explicitly from that vendor's guidance.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Final, Self
from urllib.parse import urljoin, urlsplit

import httpx

from aiquant.adapters.errors import AdapterError

__all__ = [
    "DeadlineExceededError",
    "HttpClient",
    "HttpClientConfig",
    "HttpError",
    "HttpResponse",
    "HttpStatusError",
    "ProbeResult",
    "RateLimiter",
    "RedirectRefusedError",
    "ResponseTooLargeError",
    "RetryExhaustedError",
    "backoff_delays",
    "safe_url",
]

_LOG: Final = logging.getLogger("aiquant.adapters.http")
_RETRYABLE_STATUS_MIN: Final = 500
_RETRYABLE_STATUS_MAX: Final = 599
_TOO_MANY_REQUESTS: Final = 429
_SERVICE_UNAVAILABLE: Final = 503
_MAX_REDIRECTS: Final = 5
_MAX_RESPONSE_BYTES: Final = 256 * 1024 * 1024
_TOTAL_DEADLINE_S: Final = 600.0
_REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
_HTTPS_PORT: Final = 443


def _quiet_third_party_loggers() -> None:
    """Pin httpx/httpcore to WARNING or higher (their own level, not inherited from the root).

    httpx logs ``HTTP Request: GET <full url incl. query string>`` at INFO and httpcore logs
    response headers at DEBUG; either would leak secrets that travel in a query string or
    headers. This client's own log lines are the only per-request lines (``safe_url`` only).
    """
    for name in ("httpx", "httpcore"):
        third_party = logging.getLogger(name)
        if third_party.level < logging.WARNING:  # NOTSET (0) means "inherit": pin it
            third_party.setLevel(logging.WARNING)


class HttpError(AdapterError):
    """Base class of HTTP-layer failures. Messages never contain query strings or headers."""


class HttpStatusError(HttpError):
    """A non-retryable HTTP status (for example 403 or 404)."""

    def __init__(self, status_code: int, url_safe: str) -> None:
        super().__init__(f"HTTP {status_code} for {url_safe}")
        self.status_code = status_code
        self.url_safe = url_safe


class RedirectRefusedError(HttpError):
    """A request or redirect target is not https, has user-info or a non-default port, or its
    host is not in the caller's allow-list."""


class ResponseTooLargeError(HttpError):
    """The response body is larger than ``max_response_bytes`` (declared or actual)."""


class DeadlineExceededError(HttpError):
    """The total time budget of one request (redirects, retries, backoff, body) ran out."""


class RetryExhaustedError(HttpError):
    """All attempts failed with retryable conditions."""

    def __init__(self, attempts: int, url_safe: str, last_reason: str) -> None:
        super().__init__(f"gave up after {attempts} attempt(s) for {url_safe}: {last_reason}")
        self.attempts = attempts
        self.url_safe = url_safe
        self.last_reason = last_reason


def safe_url(url: str) -> str:
    """``scheme://host[:port]/path`` only: query, fragment and user-info are dropped.

    Secrets in URLs (API keys in a query string, credentials in user-info) never reach a log
    line or an exception message through this function.
    """
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port is not None else ""
    return f"{parts.scheme}://{host}{port}{parts.path}"


@dataclass(frozen=True, slots=True)
class HttpClientConfig:
    """Client settings. ``user_agent`` is required and has no default (identification is a
    precondition of contacting a vendor, not an option)."""

    user_agent: str
    timeout_s: float = 60.0
    max_attempts: int = 5
    backoff_base_s: float = 1.0
    backoff_factor: float = 2.0
    backoff_max_s: float = 30.0
    min_interval_s: float = 1.0
    max_redirects: int = _MAX_REDIRECTS
    max_response_bytes: int = _MAX_RESPONSE_BYTES
    total_deadline_s: float = _TOTAL_DEADLINE_S

    def __post_init__(self) -> None:
        if not isinstance(self.user_agent, str):
            raise TypeError("user_agent must be a str")
        if not self.user_agent.strip():
            raise ValueError("user_agent must be a non-empty identifying string")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in self.user_agent):
            raise ValueError("user_agent must not contain control characters")
        if isinstance(self.max_attempts, bool) or self.max_attempts < 1:
            raise ValueError("max_attempts must be an int >= 1 (1 means no retry)")
        if self.timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        if self.backoff_base_s < 0 or self.backoff_max_s < 0:
            raise ValueError("backoff_base_s and backoff_max_s must be >= 0")
        if self.backoff_factor < 1:
            raise ValueError("backoff_factor must be >= 1")
        if self.min_interval_s < 0:
            raise ValueError("min_interval_s must be >= 0")
        if isinstance(self.max_redirects, bool) or self.max_redirects < 0:
            raise ValueError("max_redirects must be an int >= 0")
        if isinstance(self.max_response_bytes, bool) or self.max_response_bytes < 1:
            raise ValueError("max_response_bytes must be an int >= 1")
        if self.total_deadline_s <= 0:
            raise ValueError("total_deadline_s must be > 0")


def backoff_delays(config: HttpClientConfig) -> list[float]:
    """The delay before retry k for k = 1 .. max_attempts - 1 (pure, deterministic, no jitter)."""
    return [
        min(config.backoff_max_s, config.backoff_base_s * config.backoff_factor ** (k - 1))
        for k in range(1, config.max_attempts)
    ]


class RateLimiter:
    """Guarantees at least ``min_interval_s`` between the starts of consecutive requests.

    Clock and sleep are injected so tests are exact and instant.
    """

    def __init__(
        self,
        min_interval_s: float,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if min_interval_s < 0:
            raise ValueError("min_interval_s must be >= 0")
        self._min_interval_s = min_interval_s
        self._monotonic = monotonic
        self._sleep = sleep
        self._last_start: float | None = None

    def wait(self) -> None:
        """Block until the next request may start, then record its start."""
        now = self._monotonic()
        if self._last_start is not None:
            remaining = self._last_start + self._min_interval_s - now
            if remaining > 0:
                self._sleep(remaining)
                now = self._monotonic()
        self._last_start = now


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """A successful response. Only an allow-list of headers is kept (never cookies).

    ``url`` is the requested URL and ``final_url`` the URL after redirects, both reduced by
    :func:`safe_url` (no query string, fragment or user-info).
    """

    url: str
    final_url: str
    status_code: int
    content: bytes
    content_type: str | None
    content_disposition: str | None
    last_modified: str | None
    etag: str | None

    def transfer_note(self) -> str:
        """``final_url=...; etag=...; last_modified=...`` (only the headers that were present).

        Adapters append this to the snapshot coverage note so the evidence of where and which
        revision a file came from is stored with it.
        """
        parts = [f"final_url={self.final_url}"]
        if self.etag is not None:
            parts.append(f"etag={self.etag}")
        if self.last_modified is not None:
            parts.append(f"last_modified={self.last_modified}")
        return "; ".join(parts)


_PROBE_EXCERPT_BYTES: Final = 512
_HEADER_NAME_CHARS: Final = frozenset(
    "!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
)


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """Outcome of one un-followed request (:meth:`HttpClient.probe`).

    ``location_safe`` is the redirect target reduced by :func:`safe_url` (no query string,
    fragment or user-info). ``body_excerpt`` holds at most 512 decoded bytes of the body; it is
    server text that the CALLER must redact against any secret it sent before storing it.
    """

    url: str
    status_code: int
    location_safe: str | None
    content_type: str | None
    body_excerpt: str


def _validated_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Check header names and values (no control characters: blocks header injection)."""
    if headers is None:
        return {}
    checked: dict[str, str] = {}
    for name, value in headers.items():
        if not name or any(ch not in _HEADER_NAME_CHARS for ch in name):
            raise ValueError("invalid HTTP header name")
        if name.lower() == "user-agent":
            raise ValueError("the User-Agent header is fixed by the client configuration")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError(f"header {name!r} contains control characters")
        checked[name] = value
    return checked


def _is_retryable_status(status_code: int) -> bool:
    return status_code == _TOO_MANY_REQUESTS or (
        _RETRYABLE_STATUS_MIN <= status_code <= _RETRYABLE_STATUS_MAX
    )


def _retry_after_s(headers: Mapping[str, str], status_code: int) -> float | None:
    if status_code not in (_TOO_MANY_REQUESTS, _SERVICE_UNAVAILABLE):
        return None
    raw = headers.get("retry-after")
    if raw is None or not raw.strip().isdigit():
        return None
    return float(raw.strip())


class HttpClient:
    """Synchronous GET client with identification, rate limiting and bounded retries.

    Redirects are followed by this class (not by httpx) so that every hop can be checked: the
    target must be ``https`` without user-info on the default port and its host must be in the
    allow-list the caller passes to :meth:`get`. Without an allow-list only the host of the
    requested URL is allowed.
    """

    def __init__(
        self,
        config: HttpClientConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        _quiet_third_party_loggers()
        self._config = config
        self._sleep = sleep
        self._monotonic = monotonic
        self._limiter = RateLimiter(config.min_interval_s, monotonic=monotonic, sleep=sleep)
        self._client = httpx.Client(
            headers={"User-Agent": config.user_agent},
            timeout=httpx.Timeout(config.timeout_s),
            follow_redirects=False,
            transport=transport,
        )

    @property
    def config(self) -> HttpClientConfig:
        """The immutable client settings."""
        return self._config

    def close(self) -> None:
        """Release the connection pool."""
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _check_deadline(self, start: float, shown: str) -> None:
        if self._monotonic() - start > self._config.total_deadline_s:
            raise DeadlineExceededError(
                f"total deadline of {self._config.total_deadline_s} s exceeded for {shown}"
            )

    @staticmethod
    def _check_target(target: str, hosts: frozenset[str], shown: str) -> None:
        parts = urlsplit(target)
        try:
            port = parts.port
        except ValueError:
            raise RedirectRefusedError(f"invalid redirect port from {shown}") from None
        host = (parts.hostname or "").lower()
        if parts.scheme != "https":
            raise RedirectRefusedError(f"non-https redirect refused from {shown}")
        if parts.username is not None or parts.password is not None:
            raise RedirectRefusedError(f"redirect with user-info refused from {shown}")
        if port not in (None, _HTTPS_PORT):
            raise RedirectRefusedError(f"redirect to a non-default port refused from {shown}")
        if host not in hosts:
            raise RedirectRefusedError(
                f"redirect to host {host!r} refused (not in the allow-list) from {shown}"
            )

    def _fetch_once(
        self,
        url: str,
        hosts: frozenset[str],
        start: float,
        shown: str,
        headers: Mapping[str, str],
    ) -> tuple[httpx.Response, bytes | None, str]:
        """One attempt: follow checked redirects, read the body of a 2xx under the size cap.

        ``headers`` are sent only while the request host equals the host of ``url``: a redirect
        to any other host (for example a pre-signed object-store URL that carries its own
        credential) never receives them.

        Returns ``(response, body, final_url)``; ``body`` is ``None`` for a non-2xx status.
        """
        current = url
        origin_host = (urlsplit(url).hostname or "").lower()
        for _hop in range(self._config.max_redirects + 1):
            self._check_deadline(start, shown)
            same_host = (urlsplit(current).hostname or "").lower() == origin_host
            request = self._client.build_request(
                "GET", current, headers=dict(headers) if same_host and headers else None
            )
            response = self._client.send(request, stream=True)
            try:
                status = response.status_code
                if status in _REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if location is None:
                        raise RedirectRefusedError(f"redirect without Location from {shown}")
                    target = urljoin(current, location)
                    self._check_target(target, hosts, shown)
                    current = target
                    continue
                if not 200 <= status < 300:
                    return response, None, current
                declared = response.headers.get("content-length", "")
                if declared.strip().isdigit() and int(declared) > self._config.max_response_bytes:
                    raise ResponseTooLargeError(
                        f"declared size {declared} bytes exceeds the "
                        f"{self._config.max_response_bytes}-byte cap for {shown}"
                    )
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > self._config.max_response_bytes:
                        raise ResponseTooLargeError(
                            f"body exceeds the {self._config.max_response_bytes}-byte cap "
                            f"for {shown}"
                        )
                    self._check_deadline(start, shown)
                    chunks.append(chunk)
                return response, b"".join(chunks), current
            finally:
                response.close()
        raise HttpError(f"too many redirects ({self._config.max_redirects}) for {shown}")

    def probe(
        self,
        url: str,
        *,
        allowed_hosts: Collection[str],
        headers: Mapping[str, str] | None = None,
    ) -> ProbeResult:
        """One GET that is NOT followed and NOT retried; reports status, redirect and excerpt.

        Used for entitlement screens: the HTTP outcome itself is the evidence. A 3xx target is
        reported (reduced by :func:`safe_url`) but never requested. The rate limiter and the
        https / host allow-list rules of :meth:`get` apply to the requested URL.

        Raises:
            RedirectRefusedError: plain http or a host outside ``allowed_hosts``.
            HttpError: a transport failure (message: class name and safe URL only).
        """
        shown = safe_url(url)
        initial = urlsplit(url)
        if initial.scheme != "https":
            raise RedirectRefusedError(f"non-https probe refused for {shown}")
        hosts = frozenset(h.lower() for h in allowed_hosts)
        if (initial.hostname or "").lower() not in hosts:
            raise RedirectRefusedError(f"host {initial.hostname!r} is not in the allow-list")
        extra = _validated_headers(headers)
        self._limiter.wait()
        try:
            response = self._client.send(
                self._client.build_request("GET", url, headers=extra or None), stream=True
            )
        except httpx.HTTPError as exc:
            raise HttpError(f"probe transport failure {type(exc).__name__} for {shown}") from None
        try:
            location = response.headers.get("location")
            excerpt = b""
            if not 300 <= response.status_code < 400:
                for chunk in response.iter_bytes():
                    excerpt += chunk
                    if len(excerpt) >= _PROBE_EXCERPT_BYTES:
                        break
            return ProbeResult(
                url=shown,
                status_code=response.status_code,
                location_safe=safe_url(urljoin(url, location)) if location else None,
                content_type=response.headers.get("content-type"),
                body_excerpt=excerpt[:_PROBE_EXCERPT_BYTES].decode("utf-8", errors="replace"),
            )
        finally:
            response.close()

    def get(
        self,
        url: str,
        *,
        allowed_hosts: Collection[str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> HttpResponse:
        """GET ``url`` (query string allowed, never logged).

        Args:
            url: The https URL to fetch.
            allowed_hosts: Host names the request and every redirect target may use. ``None``
                means only the host of ``url``.
            headers: Extra request headers (for example a vendor credential). Sent only to the
                host of ``url``; never to a redirect target on another host; never logged.

        Raises:
            HttpStatusError: a non-retryable status (4xx other than 429).
            RetryExhaustedError: every attempt hit a retryable condition.
            RedirectRefusedError: plain http, or a redirect to a refused scheme or host.
            ResponseTooLargeError: the body is above ``max_response_bytes``.
            DeadlineExceededError: ``total_deadline_s`` ran out.
        """
        shown = safe_url(url)
        start = self._monotonic()
        initial = urlsplit(url)
        if initial.scheme == "http":
            raise RedirectRefusedError(f"plain http refused for {shown}")
        initial_host = (initial.hostname or "").lower()
        hosts = (
            frozenset({initial_host})
            if allowed_hosts is None
            else frozenset(h.lower() for h in allowed_hosts)
        )
        if initial_host not in hosts:
            raise RedirectRefusedError(f"host {initial_host!r} is not in the allow-list")
        extra_headers = _validated_headers(headers)
        delays = backoff_delays(self._config)
        last_reason = "no attempt made"
        for attempt in range(1, self._config.max_attempts + 1):
            self._check_deadline(start, shown)
            self._limiter.wait()
            retry_after: float | None = None
            try:
                response, body, final = self._fetch_once(url, hosts, start, shown, extra_headers)
            except (
                httpx.UnsupportedProtocol,
                httpx.TooManyRedirects,
                httpx.DecodingError,
                httpx.InvalidURL,
            ) as exc:
                raise HttpError(f"{type(exc).__name__} for {shown}") from None
            except httpx.TransportError as exc:
                last_reason = f"transport error {type(exc).__name__}"
                _LOG.warning(
                    "attempt %d/%d failed: %s for %s",
                    attempt,
                    self._config.max_attempts,
                    last_reason,
                    shown,
                )
            else:
                status = response.status_code
                if body is not None:
                    _LOG.info("GET %s -> %d (%d bytes)", shown, status, len(body))
                    return HttpResponse(
                        url=shown,
                        final_url=safe_url(final),
                        status_code=status,
                        content=body,
                        content_type=response.headers.get("content-type"),
                        content_disposition=response.headers.get("content-disposition"),
                        last_modified=response.headers.get("last-modified"),
                        etag=response.headers.get("etag"),
                    )
                if not _is_retryable_status(status):
                    _LOG.error("GET %s -> %d (not retryable)", shown, status)
                    raise HttpStatusError(status, shown) from None
                last_reason = f"HTTP {status}"
                retry_after = _retry_after_s(response.headers, status)
                _LOG.warning(
                    "attempt %d/%d failed: %s for %s",
                    attempt,
                    self._config.max_attempts,
                    last_reason,
                    shown,
                )
            if attempt < self._config.max_attempts:
                delay = delays[attempt - 1]
                if retry_after is not None:
                    delay = min(self._config.backoff_max_s, max(delay, retry_after))
                _LOG.info("retrying %s in %.3f s", shown, delay)
                self._sleep(delay)
        raise RetryExhaustedError(self._config.max_attempts, shown, last_reason) from None
