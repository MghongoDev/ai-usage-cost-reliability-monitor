"""Message endpoints for each provider, so probes get a real response.

The Anthropic endpoint answers POST /v1/messages in the Messages API shape,
and the OpenAI endpoint answers POST /v1/chat/completions in the chat
completion shape. Both check their provider's auth header, reject a model the
provider does not serve with a 404 (as the real APIs do), and report token
counts so a probe can store them and estimate its spend.

Input tokens are estimated at one token per four characters of message text,
plus a fixed overhead per message; the reply is always "ok", one token.

During a provider outage scenario, requests fail or wait past the probe
timeout (#38, ADR-0010; see monitor.simulator.outages).

Issue: #37. ADR: 0005.
"""

import math
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from monitor.simulator.constants import VERSION
from monitor.simulator.outages import apply_probe_outage
from monitor.simulator.state import SimulatorState, simulator_state

ANTHROPIC_MODELS = ("claude-opus-5-5", "claude-sonnet-5", "claude-haiku-5-5")
OPENAI_MODELS = ("gpt-4o", "gpt-4o-mini", "o3-mini")
TOKENS_PER_MESSAGE = 4
REPLY = "ok"
REPLY_TOKENS = 1

anthropic_messages_router = APIRouter()
openai_messages_router = APIRouter()


class Message(BaseModel):
    role: str
    content: str


class MessageRequest(BaseModel):
    model: str
    max_tokens: int
    messages: list[Message]


def _input_tokens(messages: list[Message]) -> int:
    return sum(math.ceil(len(m.content) / 4) + TOKENS_PER_MESSAGE for m in messages)


def _check_model(model: str, served: tuple[str, ...]) -> None:
    if model not in served:
        raise HTTPException(status_code=404, detail=f"model {model!r} not found")


@anthropic_messages_router.post("/v1/messages")
def anthropic_messages(
    request: MessageRequest,
    x_api_key: str | None = Header(None),
    anthropic_version: str | None = Header(None),
    sim: SimulatorState = Depends(simulator_state),
) -> dict[str, Any]:
    if not x_api_key:
        raise HTTPException(status_code=401, detail="x-api-key header required")
    if anthropic_version != VERSION:
        raise HTTPException(status_code=400, detail=f"anthropic-version must be {VERSION}")
    _check_model(request.model, ANTHROPIC_MODELS)
    apply_probe_outage(sim, "anthropic")
    return {
        "id": f"msg_{uuid.uuid4().hex[:24]}",
        "type": "message",
        "role": "assistant",
        "model": request.model,
        "content": [{"type": "text", "text": REPLY}],
        "stop_reason": "end_turn",
        "usage": {
            "input_tokens": _input_tokens(request.messages),
            "output_tokens": min(REPLY_TOKENS, request.max_tokens),
        },
    }


@openai_messages_router.post("/v1/chat/completions")
def openai_chat_completions(
    request: MessageRequest,
    authorization: str | None = Header(None),
    sim: SimulatorState = Depends(simulator_state),
) -> dict[str, Any]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authorization: Bearer <key> required")
    _check_model(request.model, OPENAI_MODELS)
    apply_probe_outage(sim, "openai")
    prompt_tokens = _input_tokens(request.messages)
    completion_tokens = min(REPLY_TOKENS, request.max_tokens)
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:24]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": request.model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": REPLY},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }
