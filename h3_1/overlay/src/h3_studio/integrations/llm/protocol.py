from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

LLMRole = Literal["system", "user", "assistant"]


class LLMMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    role: LLMRole
    content: str = Field(min_length=1)

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message content must not be blank")
        return value


class LLMGenerationRequest(BaseModel):
    """Data-only request shared by all planning providers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    messages: tuple[LLMMessage, ...] = Field(min_length=1)
    model: str | None = Field(default=None, min_length=1)
    temperature: float = Field(default=0.7, ge=0, le=2)
    top_p: float = Field(default=0.8, gt=0, le=1)
    top_k: int | None = Field(default=None, ge=0, le=1000)
    min_p: float | None = Field(default=None, ge=0, le=1)
    repeat_penalty: float | None = Field(default=None, ge=0, le=4)
    max_tokens: int = Field(default=4096, ge=1, le=60000)
    # A caller may opt into a deterministic task profile without changing the
    # persisted machine-wide runtime profile.  This is used by ClipSpec
    # planning so creative temperature does not silently override safety
    # settings for unrelated structured requests.
    use_request_generation_params: bool = False
    json_schema: Mapping[str, Any] | None = None
    structured_output_mode: Literal["json_schema", "json_object", "none"] = "json_schema"
    # llama-server reuses the previous slot prompt by default.  Bounded
    # repair requests intentionally use a different, compact prompt and must
    # start from a clean slot so the old planner context is not concatenated
    # with the repair context beyond the server context window.
    cache_prompt: bool = True

    @field_validator("model")
    @classmethod
    def model_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("model must not be blank")
        return value


class LLMGenerationResponse(BaseModel):
    """Provider output remains text/data and is never executable."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    content: str
    model: str
    finish_reason: str | None = None
    usage: Mapping[str, int] = Field(default_factory=dict)


class LLMHealth(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    available: bool
    provider: str
    model: str | None = None
    detail: str | None = None


class LLMCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    model: str | None = None
    server_build: str | None = None
    context_size: int | None = None
    chat_template: str | None = None
    supports_json_schema: bool | None = None
    supports_grammar: bool | None = None
    detail: str | None = None


class LLMProvider(Protocol):
    """Minimal async boundary implemented by llama.cpp first and future providers later."""

    async def health(self) -> LLMHealth: ...

    async def capabilities(self) -> LLMCapabilities: ...

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse: ...


def messages_as_sequence(
    messages: Sequence[LLMMessage],
) -> tuple[dict[str, str], ...]:
    """Return a transport-neutral, immutable message payload."""
    return tuple({"role": message.role, "content": message.content} for message in messages)
