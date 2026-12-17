"""Probe runner: sends tiny prompts, classifies outcomes, stores results.

Uses httpx directly (no SDK auto-retries), sends a tiny canned prompt to the
cheapest suitable model, classifies the outcome, and stores it in probe_result
with latency, status, and tokens. Any retry records the attempt count. The
stored time is when the first request went out, after any jitter wait.

The caller names the provider; the runner never guesses it from the URL, so
a gateway or proxy URL works. Each provider's message path, auth headers and
token field names live in PROVIDER_SHAPES.

Issue: #37. ADR: 0005.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import Connection, text

from monitor.probes.classify import classify_outcome

# Tiny canned prompt — just enough to exercise the API
CANNED_PROMPT = "Reply with the word 'ok'."
MAX_TOKENS = 5  # small to minimize cost


@dataclass(frozen=True)
class ProviderShape:
    """Where one provider's message API lives, how it authenticates, and how
    it reports tokens. *auth_header* names the header that carries the key;
    *auth_prefix* goes before the key in it."""

    message_path: str
    input_field: str
    output_field: str
    auth_header: str
    auth_prefix: str = ""
    extra_headers: tuple[tuple[str, str], ...] = ()

    def headers(self, api_key: str) -> dict[str, str]:
        return {
            self.auth_header: f"{self.auth_prefix}{api_key}",
            **dict(self.extra_headers),
            "content-type": "application/json",
        }


PROVIDER_SHAPES: dict[str, ProviderShape] = {
    "anthropic": ProviderShape(
        "/v1/messages",
        "input_tokens",
        "output_tokens",
        auth_header="x-api-key",
        extra_headers=(("anthropic-version", "2023-06-01"),),
    ),
    "openai": ProviderShape(
        "/v1/chat/completions",
        "prompt_tokens",
        "completion_tokens",
        auth_header="Authorization",
        auth_prefix="Bearer ",
    ),
}


class ProbeRunner:
    """Runs canary probes against a provider's message endpoint."""

    def __init__(
        self,
        provider: str,
        base_url: str,
        api_key: str,
        model: str,
        transport: httpx.BaseTransport | None = None,
        max_retries: int = 0,
        timeout: float = 30.0,
        conn: Connection | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if provider not in PROVIDER_SHAPES:
            raise ValueError(f"provider must be one of {list(PROVIDER_SHAPES)}")
        self.provider = provider
        self.shape = PROVIDER_SHAPES[provider]
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self._transport = transport
        self.max_retries = max_retries
        self.timeout = timeout
        self._conn = conn
        self._clock = clock

    def probe_once(self) -> dict[str, Any]:
        """Send one probe, classify the outcome, and store it."""
        headers = self.shape.headers(self.api_key)
        payload = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "messages": [{"role": "user", "content": CANNED_PROMPT}],
        }

        attempts = 0
        probed_at = self._clock()
        start = time.monotonic()
        last_status: int | None = None
        last_error: str | None = None
        input_tokens = None
        output_tokens = None

        while attempts <= self.max_retries:
            attempts += 1
            try:
                with self._client() as client:
                    resp = client.post(
                        f"{self.base_url}{self.shape.message_path}",
                        headers=headers,
                        json=payload,
                        timeout=self.timeout,
                    )
                last_status = resp.status_code
                if 200 <= resp.status_code < 300:
                    usage = resp.json().get("usage", {})
                    input_tokens = usage.get(self.shape.input_field)
                    output_tokens = usage.get(self.shape.output_field)
                    break
            except httpx.TimeoutException:
                last_error = "timeout"
            except httpx.ConnectError:
                last_error = "connection"
            except httpx.HTTPError:
                last_error = "network"

        latency_ms = int((time.monotonic() - start) * 1000)
        outcome = classify_outcome(last_status, last_error)

        result = {
            "provider": self.provider,
            "probed_at": probed_at,
            "outcome": outcome,
            "latency_ms": latency_ms,
            "status_code": last_status,
            "model": self.model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "attempt_count": attempts,
        }

        if self._conn is not None:
            self._store(result)

        return result

    def _client(self) -> httpx.Client:
        return httpx.Client(transport=self._transport, timeout=self.timeout)

    def _store(self, result: dict[str, Any]) -> None:
        assert self._conn is not None
        self._conn.execute(
            text(
                """
                INSERT INTO probe_result (
                    provider, probed_at, outcome, latency_ms, status_code,
                    model, input_tokens, output_tokens, attempt_count
                ) VALUES (
                    :provider, :probed_at, :outcome, :latency_ms, :status_code,
                    :model, :input_tokens, :output_tokens, :attempt_count
                )
                """
            ),
            result,
        )
