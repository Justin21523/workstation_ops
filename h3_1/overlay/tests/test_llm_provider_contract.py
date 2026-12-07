from __future__ import annotations

import pytest
from pydantic import ValidationError

from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
    LLMMessage,
    LLMProvider,
    messages_as_sequence,
)


class FakeProvider:
    async def health(self) -> LLMHealth:
        return LLMHealth(available=True, provider="fake", model="test-model")

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        return LLMGenerationResponse(
            content=request.messages[-1].content,
            model=request.model or "test-model",
            finish_reason="stop",
        )


def test_provider_protocol_is_implementable_without_transport() -> None:
    provider: LLMProvider = FakeProvider()

    request = LLMGenerationRequest(
        messages=(LLMMessage(role="user", content="plan one clip"),),
        json_schema={"type": "object", "properties": {"title": {"type": "string"}}},
    )

    import asyncio

    response = asyncio.run(provider.generate(request))

    assert response.content == "plan one clip"
    assert response.model == "test-model"


def test_message_transport_conversion_is_data_only() -> None:
    messages = (
        LLMMessage(role="system", content="You propose JSON data."),
        LLMMessage(role="user", content="Create a beat."),
    )

    assert messages_as_sequence(messages) == (
        {"role": "system", "content": "You propose JSON data."},
        {"role": "user", "content": "Create a beat."},
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"messages": []},
        {"messages": [{"role": "user", "content": "   "}]},
        {"messages": [{"role": "developer", "content": "not supported"}]},
        {"messages": [{"role": "user", "content": "ok"}], "top_p": 0},
        {"messages": [{"role": "user", "content": "ok"}], "max_tokens": 0},
    ],
)
def test_generation_request_rejects_invalid_contract(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        LLMGenerationRequest.model_validate(payload)


def test_response_usage_defaults_to_empty_mapping() -> None:
    response = LLMGenerationResponse(content="{}", model="qwen")

    assert response.usage == {}
