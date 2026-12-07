"""Profile-level reasoning control for reasoning-capable local models (hermetic: MockTransport, no network)."""

from __future__ import annotations

import json
from typing import Any

import httpx

from h3_studio.core.config import AppSettings
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.integrations.llm.protocol import LLMGenerationRequest, LLMMessage
from h3_studio.integrations.runtime.service import RuntimeService


def _provider(defaults: dict[str, Any], seen: list[dict[str, Any]]) -> LlamaCppProvider:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "model": "m", "usage": {}},
        )

    client = httpx.AsyncClient(base_url="http://x/v1", transport=httpx.MockTransport(handler))
    return LlamaCppProvider("http://x/v1", "m", generation_defaults=defaults, http_client=client, max_retries=0)


def _request() -> LLMGenerationRequest:
    return LLMGenerationRequest(
        messages=(LLMMessage(role="user", content="hi"),),
        structured_output_mode="none",
        use_request_generation_params=True,  # planning requests carry their own sampling; reasoning is a profile property
    )


async def test_reasoning_mode_off_disables_thinking_even_for_request_owned_sampling() -> None:
    seen: list[dict[str, Any]] = []
    async with _provider({"reasoning_mode": "off"}, seen) as provider:
        await provider.generate(_request())
    assert seen[0]["chat_template_kwargs"] == {"enable_thinking": False}


async def test_reasoning_mode_is_opt_in() -> None:
    for defaults in ({}, {"reasoning_mode": "on"}, {"reasoning_mode": "AUTO"}):
        seen: list[dict[str, Any]] = []
        async with _provider(defaults, seen) as provider:
            await provider.generate(_request())
        assert "chat_template_kwargs" not in seen[0]


async def test_profile_reasoning_mode_reaches_the_provider(settings: AppSettings) -> None:
    service = RuntimeService(settings)
    provider = service.create_llm_provider(
        {"ownership": "EXTERNAL", "endpoint": "http://127.0.0.1:8080", "model_id": "M.gguf", "reasoning_mode": "off"}
    )
    try:
        assert provider.generation_defaults["reasoning_mode"] == "off"
    finally:
        await provider.close()
