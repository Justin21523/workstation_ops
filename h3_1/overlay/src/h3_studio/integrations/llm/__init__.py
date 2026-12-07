"""Provider contracts for local and OpenAI-compatible planning LLMs."""

from h3_studio.integrations.llm.errors import LLMProviderError
from h3_studio.integrations.llm.llama_cpp import LlamaCppProvider
from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
    LLMMessage,
    LLMProvider,
)

__all__ = [
    "LLMGenerationRequest",
    "LLMGenerationResponse",
    "LLMHealth",
    "LLMMessage",
    "LLMProvider",
    "LLMProviderError",
    "LlamaCppProvider",
]
