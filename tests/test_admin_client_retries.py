"""The admin client retries only where a retry can help (#36).

429 and 5xx are retried with backoff and jitter, honoring Retry-After: the
client never retries sooner than the provider asked. Any other 4xx, and any
network error, fails at once (#36: "Retries happen on 429 and 5xx only").
"""

from collections.abc import Callable

import httpx
import pytest

from monitor.collectors.http import AdminClient


def scripted(responses: list[httpx.Response]) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """A transport that returns *responses* in order and records each request."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return responses[len(seen) - 1]

    return httpx.MockTransport(handler), seen


def client(transport: httpx.MockTransport, sleeps: list[float]) -> AdminClient:
    record: Callable[[float], None] = sleeps.append
    return AdminClient("http://provider", {"x-api-key": "k"}, transport=transport, sleep=record)


def test_429_waits_for_retry_after_then_succeeds() -> None:
    transport, seen = scripted(
        [
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json={"data": []}),
        ]
    )
    sleeps: list[float] = []
    assert client(transport, sleeps).get("/v1/x", {}) == {"data": []}
    assert len(seen) == 2
    assert sleeps == [7.0]


def test_retry_after_of_exactly_60_seconds_is_waited_out() -> None:
    transport, seen = scripted(
        [
            httpx.Response(503, headers={"Retry-After": "60"}),
            httpx.Response(200, json={}),
        ]
    )
    sleeps: list[float] = []
    client(transport, sleeps).get("/v1/x", {})
    assert sleeps == [60.0]
    assert len(seen) == 2


def test_retry_after_longer_than_60_seconds_fails_without_retrying_early() -> None:
    transport, seen = scripted(
        [
            httpx.Response(429, headers={"Retry-After": "3600"}),
            httpx.Response(200, json={}),
        ]
    )
    sleeps: list[float] = []
    with pytest.raises(httpx.HTTPStatusError):
        client(transport, sleeps).get("/v1/x", {})
    assert sleeps == []
    assert len(seen) == 1


def test_5xx_is_retried_with_a_backoff_that_grows() -> None:
    transport, seen = scripted(
        [
            httpx.Response(503),
            httpx.Response(500),
            httpx.Response(502),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    sleeps: list[float] = []
    assert client(transport, sleeps).get("/v1/x", {}) == {"ok": True}
    assert len(seen) == 4
    assert len(sleeps) == 3
    # Exponential base 1s, 2s, 4s, each with up to 1s of jitter added.
    assert 1 <= sleeps[0] <= 2
    assert 2 <= sleeps[1] <= 3
    assert 4 <= sleeps[2] <= 5


def test_gives_up_after_five_attempts() -> None:
    transport, seen = scripted([httpx.Response(503)] * 5)
    with pytest.raises(httpx.HTTPStatusError):
        client(transport, []).get("/v1/x", {})
    assert len(seen) == 5


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_other_4xx_fails_at_once(status: int) -> None:
    transport, seen = scripted([httpx.Response(status), httpx.Response(200, json={})])
    sleeps: list[float] = []
    with pytest.raises(httpx.HTTPStatusError):
        client(transport, sleeps).get("/v1/x", {})
    assert len(seen) == 1
    assert sleeps == []


def test_network_errors_fail_at_once() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, json={"ok": True})

    sleeps: list[float] = []
    with pytest.raises(httpx.ConnectError):
        client(httpx.MockTransport(handler), sleeps).get("/v1/x", {})
    assert calls == 1
    assert sleeps == []


def test_the_client_refuses_writes() -> None:
    transport, seen = scripted([httpx.Response(200)])
    with pytest.raises(RuntimeError, match="read-only"):
        client(transport, []).request("POST", "/v1/x")
    assert seen == []
