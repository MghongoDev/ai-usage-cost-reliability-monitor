"""Cost normalization: provider payloads to cost_fact rows.

Cost pages parse through typed models, as usage pages do: unknown fields are
counted at every level, and a missing required field fails loudly (#54).
"""

import pytest
from pydantic import ValidationError

from monitor.collectors.normalize_cost import (
    normalize_anthropic_costs,
    normalize_openai_costs,
)


class TestAnthropicCostNormalization:
    def test_converts_cents_to_dollars(self) -> None:
        payload = {
            "data": [
                {
                    "starting_at": "2026-10-14T00:00:00Z",
                    "ending_at": "2026-10-15T00:00:00Z",
                    "results": [
                        {
                            "amount": "123.78",  # cents
                            "currency": "USD",
                            "description": "Claude Opus 5.5 Usage - Input Tokens",
                            "model": "claude-opus-5-5",
                            "cost_type": "tokens",
                            "workspace_id": "wrkspc_01",
                        }
                    ],
                }
            ]
        }
        rows, _ = normalize_anthropic_costs(payload)
        assert len(rows) == 1
        row = rows[0]
        assert row["provider"] == "anthropic"
        assert row["day"] == "2026-10-14"
        assert row["line_item"] == "Claude Opus 5.5 Usage - Input Tokens"
        assert row["amount_usd"] == 1.2378  # dollars
        assert row["scope_id"] == "wrkspc_01"


class TestOpenAICostNormalization:
    def test_amount_value_is_dollars(self) -> None:
        payload = {
            "object": "page",
            "data": [
                {
                    "start_time": 1729000000,
                    "end_time": 17290086400,
                    "results": [
                        {
                            "amount": {"value": "1.25", "currency": "USD"},
                            "line_item": "GPT-4o Usage",
                            "project_id": "proj_01",
                        }
                    ],
                }
            ],
        }
        rows, _ = normalize_openai_costs(payload)
        assert len(rows) == 1
        row = rows[0]
        assert row["provider"] == "openai"
        assert row["line_item"] == "GPT-4o Usage"
        assert row["amount_usd"] == 1.25
        assert row["scope_id"] == "proj_01"


def anthropic_page(**extra_page: object) -> dict:
    """A clean Anthropic cost page, shaped like the API notes example."""
    return {
        "data": [
            {
                "starting_at": "2026-10-14T00:00:00Z",
                "ending_at": "2026-10-15T00:00:00Z",
                "results": [
                    {
                        "amount": "123.78",
                        "currency": "USD",
                        "cost_type": "tokens",
                        "description": "Claude Opus 5.5 Usage - Input Tokens",
                        "model": "claude-opus-5-5",
                        "inference_geo": "global",
                        "service_tier": "standard",
                        "context_window": "0-200k",
                        "token_type": "input_tokens",
                        "workspace_id": "wrkspc_01",
                    }
                ],
            }
        ],
        "has_more": False,
        "next_page": None,
        **extra_page,
    }


class TestAnthropicCostDrift:
    def test_a_clean_page_has_no_unknown_fields(self) -> None:
        _, unknown = normalize_anthropic_costs(anthropic_page())
        assert unknown == 0

    def test_counts_an_unknown_field_at_page_bucket_and_result_level(self) -> None:
        page = anthropic_page(new_page_field=1)
        page["data"][0]["new_bucket_field"] = 1
        page["data"][0]["results"][0]["new_result_field"] = 1
        _, unknown = normalize_anthropic_costs(page)
        assert unknown == 3

    @pytest.mark.parametrize("field", ["amount", "description"])
    def test_a_result_missing_a_required_field_fails_naming_it(self, field: str) -> None:
        page = anthropic_page()
        del page["data"][0]["results"][0][field]
        with pytest.raises(ValidationError, match=field):
            normalize_anthropic_costs(page)


def openai_page(**extra_page: object) -> dict:
    """A clean OpenAI costs page, shaped like the API notes and the simulator."""
    return {
        "object": "page",
        "data": [
            {
                "object": "bucket",
                "start_time": 1729000000,
                "end_time": 1729086400,
                "results": [
                    {
                        "object": "organization.costs.result",
                        "amount": {"value": "1.25", "currency": "usd"},
                        "line_item": "GPT-4o Usage",
                        "project_id": "proj_01",
                        "api_key_id": None,
                        "quantity": 1000,
                    }
                ],
            }
        ],
        "has_more": False,
        "next_page": None,
        **extra_page,
    }


class TestOpenAICostDrift:
    def test_a_clean_page_has_no_unknown_fields(self) -> None:
        _, unknown = normalize_openai_costs(openai_page())
        assert unknown == 0

    def test_counts_an_unknown_field_at_every_level_including_the_amount(self) -> None:
        page = openai_page(new_page_field=1)
        bucket = page["data"][0]
        bucket["new_bucket_field"] = 1
        bucket["results"][0]["organization_id"] = "org_01"
        bucket["results"][0]["amount"]["new_amount_field"] = 1
        _, unknown = normalize_openai_costs(page)
        assert unknown == 4

    @pytest.mark.parametrize("field", ["amount", "line_item"])
    def test_a_result_missing_a_required_field_fails_naming_it(self, field: str) -> None:
        page = openai_page()
        del page["data"][0]["results"][0][field]
        with pytest.raises(ValidationError, match=field):
            normalize_openai_costs(page)

    def test_an_amount_without_a_value_fails_naming_it(self) -> None:
        page = openai_page()
        del page["data"][0]["results"][0]["amount"]["value"]
        with pytest.raises(ValidationError, match="value"):
            normalize_openai_costs(page)


def test_an_anthropic_amount_that_is_not_a_number_fails_naming_it() -> None:
    page = anthropic_page()
    page["data"][0]["results"][0]["amount"] = "n/a"
    with pytest.raises(ValidationError, match="amount"):
        normalize_anthropic_costs(page)


def test_an_openai_amount_value_that_is_not_a_number_fails_naming_it() -> None:
    page = openai_page()
    page["data"][0]["results"][0]["amount"]["value"] = "n/a"
    with pytest.raises(ValidationError, match="value"):
        normalize_openai_costs(page)
