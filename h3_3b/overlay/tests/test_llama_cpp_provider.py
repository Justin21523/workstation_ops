from __future__ import annotations

import json

import httpx
import pytest

from h3_studio.integrations.llm.errors import LLMProviderResponseError
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.integrations.llm.protocol import LLMGenerationRequest, LLMMessage


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test/v1")


@pytest.mark.asyncio
async def test_llama_provider_health_and_structured_request() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/props":
            return httpx.Response(
                200,
                json={
                    "build_info": "9235",
                    "default_generation_settings": {"params": {"n_ctx": 196608}},
                    "chat_template": "qwen",
                },
            )
        payload = json.loads(request.content)
        assert isinstance(payload, dict)
        seen.append(payload)
        return httpx.Response(
            200,
            json={
                "model": "qwen",
                "choices": [{"message": {"content": '{"ok":true}'}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 4,
                    "completion_tokens": 2,
                    "total_tokens": 6,
                    "prompt_tokens_details": {"cached_tokens": 1},
                },
            },
        )

    client = _client(handler)
    provider = LlamaCppProvider("http://test/v1", "qwen", http_client=client)
    health = await provider.health()
    capabilities = await provider.capabilities()
    response = await provider.generate(
        LLMGenerationRequest(
            messages=(LLMMessage(role="user", content="plan"),),
            max_tokens=12,
            json_schema={"type": "object"},
        )
    )
    await provider.close()

    assert health.available is True
    assert capabilities.context_size == 196608
    assert capabilities.server_build == "9235"
    assert response.content == '{"ok":true}'
    assert response.usage == {
        "prompt_tokens": 4,
        "completion_tokens": 2,
        "total_tokens": 6,
        "cached_tokens": 1,
    }
    assert seen[0]["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "h3_planning_output",
            "strict": True,
            "schema": {"type": "object"},
        },
    }


@pytest.mark.asyncio
async def test_llama_provider_retries_transient_server_error() -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}}]},
        )

    provider = LlamaCppProvider(
        "http://test/v1", "qwen", max_retries=1, http_client=_client(handler)
    )
    response = await provider.generate(
        LLMGenerationRequest(messages=(LLMMessage(role="user", content="plan"),))
    )
    await provider.close()

    assert attempts == 2
    assert response.content == "ok"


@pytest.mark.asyncio
async def test_profile_generation_defaults_reach_llama_request() -> None:
    payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "{}"}}]},
        )

    provider = LlamaCppProvider(
        "http://test/v1",
        "qwen",
        generation_defaults={
            "temperature": 0.55,
            "top_p": 0.9,
            "top_k": 32,
            "min_p": 0.02,
            "repeat_penalty": 1.05,
            "max_tokens": 2048,
        },
        http_client=_client(handler),
    )
    await provider.generate(
        LLMGenerationRequest(messages=(LLMMessage(role="user", content="plan"),))
    )
    await provider.close()

    assert payloads[0]["temperature"] == 0.55
    assert payloads[0]["top_k"] == 32
    assert payloads[0]["max_tokens"] == 2048


@pytest.mark.asyncio
async def test_llama_provider_keeps_safe_http_400_evidence() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            text='{"error":"response_format json_schema is not supported", "token":"do-not-persist"}',
        )

    provider = LlamaCppProvider(
        "http://test/v1",
        "qwen",
        generation_defaults={"context_size": 32768},
        http_client=_client(handler),
    )
    with pytest.raises(LLMProviderResponseError) as raised:
        await provider.generate(
            LLMGenerationRequest(
                messages=(LLMMessage(role="user", content="repair"),),
                max_tokens=768,
                json_schema={"type": "object"},
            )
        )
    await provider.close()

    evidence = raised.value.evidence
    assert evidence["http_status"] == 400
    assert evidence["request_context_size"] == 32768
    assert evidence["request_max_tokens"] == 768
    assert evidence["request_schema_hash"]
    assert evidence["provider_endpoint"] == "/chat/completions"
    assert "do-not-persist" not in evidence["response_body_tail"]
