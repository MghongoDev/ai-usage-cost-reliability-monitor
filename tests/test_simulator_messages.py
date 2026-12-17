"""The simulator serves a message endpoint for each provider (#37, ADR-0005).

Probes need a real response to measure. Each endpoint answers in its
provider's shape, with token counts, requires its provider's auth header,
and rejects a model the provider does not serve with a 404, as the real APIs
do.
"""

import pytest
from fastapi.testclient import TestClient

from monitor.simulator.app import create_app

PROMPT = [{"role": "user", "content": "Reply with the word 'ok'."}]


@pytest.fixture(scope="module")
def sim() -> TestClient:
    return TestClient(create_app())


def anthropic_message(sim: TestClient, model: str = "claude-haiku-5-5", **headers: str):
    return sim.post(
        "/anthropic/v1/messages",
        json={"model": model, "max_tokens": 5, "messages": PROMPT},
        headers={"x-api-key": "probe", "anthropic-version": "2023-06-01", **headers},
    )


def openai_completion(sim: TestClient, model: str = "gpt-4o-mini", auth: str = "Bearer probe"):
    return sim.post(
        "/openai/v1/chat/completions",
        json={"model": model, "max_tokens": 5, "messages": PROMPT},
        headers={"Authorization": auth},
    )


class TestAnthropicMessages:
    def test_answers_in_the_messages_shape_with_token_counts(self, sim: TestClient) -> None:
        resp = anthropic_message(sim)
        assert resp.status_code == 200
        body = resp.json()
        assert body["type"] == "message"
        assert body["model"] == "claude-haiku-5-5"
        assert body["content"][0]["type"] == "text"
        assert body["usage"]["input_tokens"] > 0
        assert 0 < body["usage"]["output_tokens"] <= 5

    def test_requires_the_api_key_header(self, sim: TestClient) -> None:
        resp = sim.post(
            "/anthropic/v1/messages",
            json={"model": "claude-haiku-5-5", "max_tokens": 5, "messages": PROMPT},
            headers={"anthropic-version": "2023-06-01"},
        )
        assert resp.status_code == 401

    def test_rejects_another_providers_model(self, sim: TestClient) -> None:
        assert anthropic_message(sim, model="gpt-4o-mini").status_code == 404


class TestOpenAIChatCompletions:
    def test_answers_in_the_chat_completion_shape_with_token_counts(self, sim: TestClient) -> None:
        resp = openai_completion(sim)
        assert resp.status_code == 200
        body = resp.json()
        assert body["object"] == "chat.completion"
        assert body["model"] == "gpt-4o-mini"
        assert body["choices"][0]["message"]["role"] == "assistant"
        assert body["usage"]["prompt_tokens"] > 0
        assert 0 < body["usage"]["completion_tokens"] <= 5
        assert body["usage"]["total_tokens"] == (
            body["usage"]["prompt_tokens"] + body["usage"]["completion_tokens"]
        )

    def test_requires_a_bearer_token(self, sim: TestClient) -> None:
        assert openai_completion(sim, auth="").status_code == 401

    def test_rejects_another_providers_model(self, sim: TestClient) -> None:
        assert openai_completion(sim, model="claude-haiku-5-5").status_code == 404
