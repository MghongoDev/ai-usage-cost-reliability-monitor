"""The admin HTTP client both collectors share: read-only, with a retry policy.

The admin keys are powerful (they can remove users and disable keys), so the
client is read-only by construction: any method other than GET or HEAD raises
before a request leaves the process, whichever transport is in use.

Retries happen only where they help (#36, ADR-0004). A 429, a 5xx or a
network error is retried up to five attempts in all, waiting for the
response's Retry-After when it sends one (capped at 60 seconds) and otherwise
for an exponential backoff with jitter. Any other 4xx fails at once.

Issue: #36. ADR: 0004.
"""

import random
import time
from collections.abc import Callable, Iterator
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

READ_METHODS = ("GET", "HEAD")
MAX_ATTEMPTS = 5
MAX_WAIT_SECONDS = 60.0
TIMEOUT_SECONDS = 30.0


class ReadOnlyTransport(httpx.HTTPTransport):
    """Refuses any non-GET/HEAD method at the transport layer."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method not in READ_METHODS:
            raise RuntimeError(
                f"admin client is read-only; refused {request.method} {request.url.path}"
            )
        return super().handle_request(request)


def _retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return isinstance(exc, httpx.TransportError)


def _retry_after_seconds(exc: Exception) -> float | None:
    """The response's Retry-After in seconds, if it sent a usable one."""
    if not isinstance(exc, httpx.HTTPStatusError):
        return None
    value = exc.response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - time.time())


def _backoff_seconds(attempt: int) -> float:
    """1s, 2s, 4s, ... with up to one second of jitter, for attempt 1, 2, 3, ..."""
    return float(min(2 ** (attempt - 1) + random.uniform(0, 1), MAX_WAIT_SECONDS))


class AdminClient:
    """GET requests against one provider's admin API, retried where it helps."""

    def __init__(
        self,
        base_url: str,
        headers: dict[str, str],
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = headers
        self._transport = transport
        self._sleep = sleep

    def request(
        self, method: str, path: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        """Send one request, retrying 429, 5xx and network errors."""
        if method not in READ_METHODS:
            raise RuntimeError(f"admin client is read-only; refused {method} {path}")
        attempt = 1
        while True:
            try:
                with httpx.Client(
                    transport=self._transport or ReadOnlyTransport(),
                    headers=self.headers,
                    timeout=TIMEOUT_SECONDS,
                ) as client:
                    resp = client.request(method, f"{self.base_url}{path}", params=params)
                    resp.raise_for_status()
                    return resp
            except (httpx.HTTPStatusError, httpx.TransportError) as exc:
                if not _retryable(exc) or attempt >= MAX_ATTEMPTS:
                    raise
                wait = _retry_after_seconds(exc)
                if wait is None:
                    wait = _backoff_seconds(attempt)
                self._sleep(min(wait, MAX_WAIT_SECONDS))
                attempt += 1

    def get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        """GET *path* and return the JSON body."""
        body: dict[str, Any] = self.request("GET", path, params).json()
        return body

    def get_pages(
        self, path: str, params: dict[str, Any]
    ) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
        """Yield (params, body) for every page, following has_more and next_page to the end."""
        page: str | None = None
        while True:
            page_params = {**params, "page": page} if page else dict(params)
            body = self.get(path, page_params)
            yield page_params, body
            page = body.get("next_page") if body.get("has_more") else None
            if not page:
                return
