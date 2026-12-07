"""Lazy application-owned dependencies shared by API routes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import cast

from fastapi import Request

from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider

LLMProviderFactory = Callable[[], LlamaCppProvider]


def get_llm_provider_factory(request: Request) -> LLMProviderFactory:
    """Return, but do not open, the active server-owned provider factory."""
    runtime = getattr(request.app.state, "runtime_service", None)
    if runtime is None or not hasattr(runtime, "create_llm_provider"):
        def unavailable_provider() -> LlamaCppProvider:
            raise RuntimeError("PROMPT_COMPOSER_PROVIDER_UNAVAILABLE")

        return unavailable_provider
    return cast(LLMProviderFactory, runtime.create_llm_provider)


@asynccontextmanager
async def open_llm_provider(factory: LLMProviderFactory) -> AsyncIterator[LlamaCppProvider]:
    async with factory() as provider:
        yield provider
