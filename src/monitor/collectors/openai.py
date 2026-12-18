"""The OpenAI collector: same UsageSource interface, OpenAI's shape.

The design test: adding this provider required zero changes to the
UsageSource interface. Only the auth header, endpoint paths, timestamp format
and normalize functions differ from Anthropic. Requests go through the shared
read-only AdminClient (#36, ADR-0004); long windows are split into chunks and
each request asks for the
width's maximum page size, and any further pages are followed to the end.

Issues: #36, #54.
"""

from typing import Any

import httpx

from monitor.collectors.base import RawPage
from monitor.collectors.http import AdminClient
from monitor.collectors.normalize_cost import normalize_openai_costs
from monitor.collectors.normalize_inventory import normalize_openai_keys_payload
from monitor.collectors.normalize_openai import normalize_openai_usage
from monitor.collectors.window import (
    OPENAI_COST_LIMITS,
    OPENAI_USAGE_LIMITS,
    chunk_window,
    to_datetime,
)


def to_unix_seconds(value: str | int) -> int:
    """OpenAI takes Unix seconds; accept those or an RFC 3339 string."""
    if isinstance(value, int):
        return value
    return int(to_datetime(value).timestamp())


class OpenAIUsageSource:
    """Implements UsageSource against the OpenAI Admin API (or the simulator)."""

    provider = "openai"
    usage_endpoint = "/v1/organization/usage/completions"
    cost_endpoint = "/v1/organization/costs"
    keys_endpoint = "/v1/organization/projects"

    def __init__(
        self, base_url: str, admin_key: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.client = AdminClient(
            base_url, {"Authorization": f"Bearer {admin_key}"}, transport=transport
        )
        self.raw_pages: list[RawPage] = []

    def fetch_usage(
        self, window: tuple[str | int, str | int], bucket_width: str = "1h"
    ) -> tuple[list[dict[str, Any]], int]:
        """Fetch usage rows for [start, end), chunked to the bucket-width limit."""
        if bucket_width not in OPENAI_USAGE_LIMITS:
            raise ValueError(f"bucket_width must be one of {list(OPENAI_USAGE_LIMITS)}")
        self.raw_pages = []
        rows: list[dict[str, Any]] = []
        unknown = 0
        start, end = (to_datetime(t) for t in window)
        for chunk_start, chunk_end in chunk_window(start, end, bucket_width, OPENAI_USAGE_LIMITS):
            params = {
                "start_time": int(chunk_start.timestamp()),
                "end_time": int(chunk_end.timestamp()),
                "bucket_width": bucket_width,
                "limit": OPENAI_USAGE_LIMITS[bucket_width],
                "group_by": ["project_id", "api_key_id", "model"],
            }
            for page_params, body in self.client.get_pages(self.usage_endpoint, params):
                self.raw_pages.append(RawPage(self.usage_endpoint, page_params, body))
                page_rows, page_unknown = normalize_openai_usage(body, bucket_width=bucket_width)
                rows.extend(page_rows)
                unknown += page_unknown
        return rows, unknown

    def fetch_costs(self, window: tuple[str | int, str | int]) -> tuple[list[dict[str, Any]], int]:
        """Fetch daily cost rows for [start, end), chunked to the 180-day limit (#54)."""
        self.raw_pages = []
        rows: list[dict[str, Any]] = []
        unknown = 0
        start, end = (to_datetime(t) for t in window)
        for chunk_start, chunk_end in chunk_window(start, end, "1d", OPENAI_COST_LIMITS):
            params = {
                "start_time": int(chunk_start.timestamp()),
                "end_time": int(chunk_end.timestamp()),
                "bucket_width": "1d",
                "limit": OPENAI_COST_LIMITS["1d"],
                "group_by": ["project_id", "line_item"],
            }
            for page_params, body in self.client.get_pages(self.cost_endpoint, params):
                self.raw_pages.append(RawPage(self.cost_endpoint, page_params, body))
                page_rows, page_unknown = normalize_openai_costs(body)
                rows.extend(page_rows)
                unknown += page_unknown
        return rows, unknown

    def list_keys(self) -> list[dict[str, Any]]:
        """Fetch key inventory: projects first, then keys per project."""
        rows: list[dict[str, Any]] = []
        after: str | None = None
        while True:
            params: dict[str, Any] = {"limit": 100}
            if after:
                params["after"] = after
            projects = self.client.get(self.keys_endpoint, params)
            for project in projects.get("data", []):
                project_id = project["id"]
                keys = self.client.get(f"{self.keys_endpoint}/{project_id}/api_keys", {})
                rows.extend(normalize_openai_keys_payload(keys, project_id=project_id))
            if not projects.get("has_more"):
                break
            after = projects.get("last_id")
            if not after:
                break
        return rows
