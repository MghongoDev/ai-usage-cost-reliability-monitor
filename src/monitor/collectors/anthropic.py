"""The Anthropic collector: usage, cost and key inventory from the Admin API.

Requests go through the shared read-only AdminClient, which retries only 429,
5xx and network errors (#36, ADR-0004). A window longer than the bucket width
allows is split into chunks, and each request asks for the
width's maximum page size, and any further pages are followed to the end.

Issues: #36, #54.
"""

from typing import Any

import httpx

from monitor.collectors.base import RawPage
from monitor.collectors.constants import VERSION
from monitor.collectors.http import AdminClient, ReadOnlyTransport
from monitor.collectors.normalize import normalize_anthropic_usage
from monitor.collectors.normalize_cost import normalize_anthropic_costs
from monitor.collectors.normalize_inventory import normalize_anthropic_keys_payload
from monitor.collectors.window import (
    ANTHROPIC_COST_LIMITS,
    ANTHROPIC_USAGE_LIMITS,
    chunk_window,
    rfc3339,
    to_datetime,
)

__all__ = ["AnthropicUsageSource", "ReadOnlyTransport"]


class AnthropicUsageSource:
    """Implements UsageSource against the Anthropic Admin API (or the simulator)."""

    provider = "anthropic"
    usage_endpoint = "/v1/organizations/usage_report/messages"
    cost_endpoint = "/v1/organizations/cost_report"
    keys_endpoint = "/v1/organizations/api_keys"

    def __init__(
        self, base_url: str, admin_key: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.client = AdminClient(
            base_url,
            {"x-api-key": admin_key, "anthropic-version": VERSION},
            transport=transport,
        )
        self.raw_pages: list[RawPage] = []

    def fetch_usage(
        self, window: tuple[str | int, str | int], bucket_width: str = "1h"
    ) -> tuple[list[dict[str, Any]], int]:
        """Fetch usage rows for [start, end), chunked to the bucket-width limit."""
        if bucket_width not in ANTHROPIC_USAGE_LIMITS:
            raise ValueError(f"bucket_width must be one of {list(ANTHROPIC_USAGE_LIMITS)}")
        self.raw_pages = []
        rows: list[dict[str, Any]] = []
        unknown = 0
        start, end = (to_datetime(t) for t in window)
        for chunk_start, chunk_end in chunk_window(
            start, end, bucket_width, ANTHROPIC_USAGE_LIMITS
        ):
            params = {
                "starting_at": rfc3339(chunk_start),
                "ending_at": rfc3339(chunk_end),
                "bucket_width": bucket_width,
                "limit": ANTHROPIC_USAGE_LIMITS[bucket_width],
                "group_by": ["workspace_id", "api_key_id", "model"],
            }
            for page_params, body in self.client.get_pages(self.usage_endpoint, params):
                self.raw_pages.append(RawPage(self.usage_endpoint, page_params, body))
                page_rows, page_unknown = normalize_anthropic_usage(body, bucket_width=bucket_width)
                rows.extend(page_rows)
                unknown += page_unknown
        return rows, unknown

    def fetch_costs(self, window: tuple[str | int, str | int]) -> tuple[list[dict[str, Any]], int]:
        """Fetch daily cost rows for [start, end), chunked to the 31-day limit (#54)."""
        self.raw_pages = []
        rows: list[dict[str, Any]] = []
        unknown = 0
        start, end = (to_datetime(t) for t in window)
        for chunk_start, chunk_end in chunk_window(start, end, "1d", ANTHROPIC_COST_LIMITS):
            params = {
                "starting_at": rfc3339(chunk_start),
                "ending_at": rfc3339(chunk_end),
                "bucket_width": "1d",
                "limit": ANTHROPIC_COST_LIMITS["1d"],
                "group_by": ["workspace_id", "description"],
            }
            for page_params, body in self.client.get_pages(self.cost_endpoint, params):
                self.raw_pages.append(RawPage(self.cost_endpoint, page_params, body))
                page_rows, page_unknown = normalize_anthropic_costs(body)
                rows.extend(page_rows)
                unknown += page_unknown
        return rows, unknown

    def list_keys(self) -> list[dict[str, Any]]:
        """Fetch key inventory via cursor pagination."""
        rows: list[dict[str, Any]] = []
        after_id: str | None = None
        while True:
            params: dict[str, Any] = {"limit": 100}
            if after_id:
                params["after_id"] = after_id
            payload = self.client.get(self.keys_endpoint, params)
            rows.extend(normalize_anthropic_keys_payload(payload))
            if not payload.get("has_more"):
                break
            after_id = payload.get("last_id")
            if not after_id:
                break
        return rows
