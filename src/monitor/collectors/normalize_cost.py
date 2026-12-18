"""Pure normalization: provider cost payloads to cost_fact rows.

Each normalizer parses the page through its typed model and returns
(rows, unknown_field_count), as the usage normalizers do. A missing required
field raises ValidationError, which names the field (#54).
"""

from datetime import UTC, datetime
from typing import Any

from monitor.collectors.models import (
    AnthropicCostReport,
    OpenAICostReport,
    count_nested_unknown,
)


def normalize_anthropic_costs(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """Map an Anthropic cost_report payload to cost_fact rows.

    Anthropic: daily buckets, amount as decimal string in lowest units (cents),
    grouped by description/workspace_id. The amount is converted to dollars.
    """
    report = AnthropicCostReport.model_validate(payload)
    rows: list[dict[str, Any]] = []
    for bucket in report.data:
        for result in bucket.results:
            rows.append(
                {
                    "provider": "anthropic",
                    "day": bucket.starting_at[:10],  # "2026-10-14T00:00:00Z" -> "2026-10-14"
                    "scope_id": result.workspace_id,
                    "line_item": result.description,
                    "amount_usd": float(result.amount) / 100.0,
                    "description": result.description,
                    "cost_type": result.cost_type,
                }
            )
    return rows, count_nested_unknown(report)


def normalize_openai_costs(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """Map an OpenAI costs payload to cost_fact rows.

    OpenAI: daily buckets, amount as {value, currency}, grouped by
    project_id/line_item. The value is already in dollars. Unknown fields
    inside the amount object count too.
    """
    report = OpenAICostReport.model_validate(payload)
    rows: list[dict[str, Any]] = []
    unknown = count_nested_unknown(report)
    for bucket in report.data:
        for result in bucket.results:
            unknown += len(result.amount.model_extra or {})
            rows.append(
                {
                    "provider": "openai",
                    "day": datetime.fromtimestamp(bucket.start_time, tz=UTC).strftime("%Y-%m-%d"),
                    "scope_id": result.project_id,
                    "line_item": result.line_item,
                    "amount_usd": result.amount.value,
                    "description": result.line_item,
                    "cost_type": None,
                }
            )
    return rows, unknown
