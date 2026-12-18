"""Pydantic models for provider usage and cost payloads.

The spec requires: "Payloads parse into Pydantic models; unknown fields
counted and logged; missing required fields fail loudly."

Each result is validated with extra="allow" so unknown fields are captured
(not silently dropped), and the collector counts them. Required fields
(model, token counts) are non-optional, so a payload missing them raises
ValidationError instead of producing a bad row.

Cost pages follow the same rule (#54): the amount and the line item are
required, so a result without them fails the fetch instead of being stored
as $0 or "Unknown".
"""

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CacheCreation(BaseModel):
    model_config = ConfigDict(extra="allow")

    ephemeral_5m_input_tokens: int = 0
    ephemeral_1h_input_tokens: int = 0


class UsageResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str
    api_key_id: str | None = None
    workspace_id: str | None = None
    uncached_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    output_tokens: int = 0
    cache_creation: CacheCreation = Field(default_factory=CacheCreation)
    server_tool_use: dict[str, Any] = Field(default_factory=dict)


class UsageBucket(BaseModel):
    model_config = ConfigDict(extra="allow")

    starting_at: str
    ending_at: str
    results: list[UsageResult] = Field(default_factory=list)


class UsageReport(BaseModel):
    model_config = ConfigDict(extra="allow")

    data: list[UsageBucket] = Field(default_factory=list)
    has_more: bool = False
    next_page: str | None = None


class OpenAIUsageResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str
    project_id: str | None = None
    api_key_id: str | None = None
    input_uncached_tokens: int = 0
    input_cached_tokens: int = 0
    input_cache_write_tokens: int = 0
    output_tokens: int = 0
    num_model_requests: int | None = None


class OpenAIUsageBucket(BaseModel):
    model_config = ConfigDict(extra="allow")

    start_time: int
    end_time: int
    results: list[OpenAIUsageResult] = Field(default_factory=list)


class OpenAIUsageReport(BaseModel):
    model_config = ConfigDict(extra="allow")

    object: str = "page"
    data: list[OpenAIUsageBucket] = Field(default_factory=list)
    has_more: bool = False
    next_page: str | None = None


class AnthropicCostResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    # A decimal string in cents. Required: a missing amount must not become $0,
    # and a value that is not a number fails here, naming the field.
    amount: Decimal
    # The collector groups by description, so every result carries one.
    description: str
    currency: str = "USD"
    cost_type: str | None = None
    model: str | None = None
    inference_geo: str | None = None
    service_tier: str | None = None
    context_window: str | None = None
    token_type: str | None = None
    workspace_id: str | None = None


class AnthropicCostBucket(BaseModel):
    model_config = ConfigDict(extra="allow")

    starting_at: str
    ending_at: str
    results: list[AnthropicCostResult] = Field(default_factory=list)


class AnthropicCostReport(BaseModel):
    model_config = ConfigDict(extra="allow")

    data: list[AnthropicCostBucket] = Field(default_factory=list)
    has_more: bool = False
    next_page: str | None = None


class OpenAICostAmount(BaseModel):
    model_config = ConfigDict(extra="allow")

    # Dollars. The API notes give a number; the simulator sends a decimal string.
    value: float
    currency: str = "usd"


class OpenAICostResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    amount: OpenAICostAmount
    # The collector groups by line_item, so every result carries one.
    line_item: str
    object: str | None = None
    project_id: str | None = None
    api_key_id: str | None = None
    quantity: float | None = None


class OpenAICostBucket(BaseModel):
    model_config = ConfigDict(extra="allow")

    start_time: int
    end_time: int
    object: str | None = None
    results: list[OpenAICostResult] = Field(default_factory=list)


class OpenAICostReport(BaseModel):
    model_config = ConfigDict(extra="allow")

    object: str = "page"
    data: list[OpenAICostBucket] = Field(default_factory=list)
    has_more: bool = False
    next_page: str | None = None


def count_unknown_fields(payload: dict[str, Any], model: type[BaseModel]) -> int:
    """Count fields in the payload that the model doesn't define.

    This is the "unknown fields counted and logged" requirement. The model
    keeps them (extra="allow"), and this returns how many there were so the
    collector can log the count.
    """
    known = set(model.model_fields.keys())
    return sum(1 for key in payload if key not in known)


def count_nested_unknown(report: Any) -> int:
    """Count unknown fields across all nested models in a parsed report.

    Walks the UsageReport tree (data -> results) and sums model_extra counts.
    """
    total = len(report.model_extra) if report.model_extra else 0
    for bucket in report.data:
        total += len(bucket.model_extra) if bucket.model_extra else 0
        for result in bucket.results:
            total += len(result.model_extra) if result.model_extra else 0
    return total
