"""The UsageSource interface: one shape for every provider.

Adding a provider means implementing these three methods against its admin
API. The collector runner, scheduler, and idempotency logic are provider-agnostic.
A source keeps every page its last usage or cost fetch received, for raw_payload.

Issues: #36, #54. ADR: 0004.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class RawPage:
    """One response body as fetched, kept for the raw_payload table (#36)."""

    endpoint: str
    params: dict[str, Any] = field(default_factory=dict)
    body: dict[str, Any] = field(default_factory=dict)


class UsageSource(Protocol):
    """Read-only access to one provider's usage, cost, and key inventory."""

    provider: str
    usage_endpoint: str
    cost_endpoint: str
    keys_endpoint: str
    # Every page the most recent fetch_usage or fetch_costs call received, in order.
    raw_pages: list[RawPage]

    def fetch_usage(
        self, window: tuple[str | int, str | int], bucket_width: str
    ) -> tuple[list[dict[str, Any]], int]:
        """Return (usage rows, unknown field count) for [start, end) at the given bucket width.

        Rows are the dicts produced by the provider's normalize function.
        """
        ...

    def fetch_costs(self, window: tuple[str | int, str | int]) -> tuple[list[dict[str, Any]], int]:
        """Return (cost rows, unknown field count) for [start, end)."""
        ...

    def list_keys(self) -> list[dict[str, Any]]:
        """Return the key inventory for this provider."""
        ...
