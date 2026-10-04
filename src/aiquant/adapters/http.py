"""Shared HTTP client for the data adapters: identifying User-Agent, bounded retry/backoff,
minimum-interval rate limiting, and no logging of query strings or headers.

Guide basis: [G p.5] ("Use an identifying User-Agent, rate-limited requests and retry/backoff
consistent with SEC access guidance"). Design: ``specs/wp5_design.md`` section 4.1.

The defaults of :class:`HttpClientConfig` are engineering politeness defaults, not research
thresholds, and are listed in the design document. A caller with its own published limit (SEC,
SimFin) must set ``min_interval_s`` explicitly from that vendor's guidance.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import Final, Self
from urllib.parse import urlsplit

import httpx

from aiquant.adapters.errors import AdapterError

__all__ = [
    "HttpClient",
    "HttpClientConfig",
    "HttpError",
    "HttpResponse",
    "HttpStatusError",
    "RateLimiter",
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
    """A successful response. Only an allow-list of headers is kept (never cookies)."""

    url: str
    status_code: int
    content: bytes
    content_type: str | None
    content_disposition: str | None
    last_modified: str | None
    etag: str | None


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
    """Synchronous GET client with identification, rate limiting and bounded retries."""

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
        self._limiter = RateLimiter(config.min_interval_s, monotonic=monotonic, sleep=sleep)
        self._client = httpx.Client(
            headers={"User-Agent": config.user_agent},
            timeout=httpx.Timeout(config.timeout_s),
            follow_redirects=True,
            max_redirects=_MAX_REDIRECTS,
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

    def get(self, url: str) -> HttpResponse:
        """GET ``url`` (query string allowed, never logged).

        Raises:
            HttpStatusError: a non-retryable status (4xx other than 429).
            RetryExhaustedError: every attempt hit a retryable condition.
        """
        shown = safe_url(url)
        delays = backoff_delays(self._config)
        last_reason = "no attempt made"
        for attempt in range(1, self._config.max_attempts + 1):
            self._limiter.wait()
            retry_after: float | None = None
            try:
                response = self._client.get(url)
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
                if 200 <= status < 300:
                    _LOG.info("GET %s -> %d (%d bytes)", shown, status, len(response.content))
                    return HttpResponse(
                        url=shown,
                        status_code=status,
                        content=response.content,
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
