from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Mapping
from typing import Any

import httpx

from h3_studio.integrations.llm.errors import (
    LLMProviderResponseError,
    LLMProviderUnavailable,
)
from h3_studio.integrations.llm.protocol import (
    LLMCapabilities,
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMHealth,
    LLMProvider,
    messages_as_sequence,
)


_REASONING_OFF = {"off", "none", "disabled", "no_think", "false"}


def _reasoning_disabled(mode: Any) -> bool:
    return isinstance(mode, str) and mode.strip().lower() in _REASONING_OFF


class LlamaCppProvider(LLMProvider):
    """OpenAI-compatible llama-server adapter; it never executes model output."""

    def __init__(
        self,
        base_url: str,
        model_id: str,
        *,
        timeout_sec: float = 120.0,
        max_retries: int = 2,
        generation_defaults: Mapping[str, Any] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_id = model_id
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries
        self.generation_defaults = dict(generation_defaults or {})
        self._owns_http_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_sec),
        )

    async def __aenter__(self) -> LlamaCppProvider:
        return self

    async def __aexit__(self, *_exc_info: object) -> None:
        await self.close()

    async def close(self) -> None:
        if self._owns_http_client:
            await self._http.aclose()

    async def health(self) -> LLMHealth:
        health_url = self.base_url.removesuffix("/v1") + "/health"
        try:
            response = await self._http.get(health_url)
        except httpx.RequestError as exc:
            raise LLMProviderUnavailable("llama-server health request failed") from exc
        if response.status_code >= 400:
            raise LLMProviderUnavailable(
                f"llama-server health failed with HTTP {response.status_code}"
            )
        try:
            payload = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise LLMProviderResponseError("llama-server health returned invalid JSON") from exc
        if not isinstance(payload, dict) or payload.get("status") not in {"ok", "loading"}:
            raise LLMProviderResponseError("llama-server health response has invalid shape")
        return LLMHealth(
            available=payload["status"] == "ok",
            provider="llama.cpp",
            model=self.model_id,
            detail=str(payload["status"]),
        )

    async def capabilities(self) -> LLMCapabilities:
        """Probe optional llama-server metadata without guessing defaults."""
        props_url = self.base_url.removesuffix("/v1") + "/props"
        try:
            response = await self._http.get(props_url)
        except httpx.RequestError as exc:
            raise LLMProviderUnavailable("llama-server capabilities request failed") from exc
        if response.status_code >= 400:
            return LLMCapabilities(
                provider="llama.cpp",
                model=self.model_id,
                detail=f"/props unavailable (HTTP {response.status_code})",
            )
        try:
            payload = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise LLMProviderResponseError("llama-server props returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise LLMProviderResponseError("llama-server props response must be an object")
        generation = payload.get("default_generation_settings")
        params = generation.get("params") if isinstance(generation, dict) else None
        context_size = (
            generation.get("n_ctx")
            if isinstance(generation, dict) and "n_ctx" in generation
            else params.get("n_ctx")
            if isinstance(params, dict)
            else payload.get("n_ctx")
        )
        return LLMCapabilities(
            provider="llama.cpp",
            model=self.model_id,
            server_build=_optional_string(payload.get("build_info")),
            context_size=_optional_int(context_size),
            chat_template=_optional_string(payload.get("chat_template")),
            supports_json_schema=True,
            supports_grammar=True,
            detail="/props probe succeeded",
        )

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        defaults = {} if request.use_request_generation_params else self.generation_defaults
        payload: dict[str, Any] = {
            "model": request.model or self.model_id,
            "messages": list(messages_as_sequence(request.messages)),
            "temperature": defaults.get("temperature", request.temperature),
            "top_p": defaults.get("top_p", request.top_p),
            "max_tokens": request.max_tokens
            if request.max_tokens != 4096
            else defaults.get("max_tokens", 4096),
        }
        for key in ("top_k", "min_p", "repeat_penalty"):
            value = getattr(request, key)
            if value is None:
                value = defaults.get(key)
            if value is not None:
                payload[key] = value
        if request.json_schema is not None:
            if request.structured_output_mode != "json_schema":
                raise LLMProviderResponseError(
                    "json_schema payload requires json_schema structured output mode",
                    evidence={"error_code": "LLM_REQUEST_CONTRACT_INVALID"},
                )
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "h3_planning_output",
                    "strict": True,
                    "schema": dict(request.json_schema),
                },
            }
        elif request.structured_output_mode == "json_object":
            payload["response_format"] = {"type": "json_object"}
        payload["cache_prompt"] = request.cache_prompt
        if _reasoning_disabled(self.generation_defaults.get("reasoning_mode")):
            # Reasoning-capable models (e.g. Qwen3.x) otherwise spend the bounded planning output budget on hidden
            # thinking and the schema-constrained answer is truncated.  Profile-level, opt-in; never the default.
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        last_error: Exception | None = None
        for _attempt in range(self.max_retries + 1):
            started = time.perf_counter()
            request_bytes = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
            schema_bytes = (
                json.dumps(dict(request.json_schema), ensure_ascii=False, sort_keys=True).encode("utf-8")
                if request.json_schema is not None
                else b""
            )
            request_evidence = {
                "request_model": payload.get("model"),
                "request_context_size": self.generation_defaults.get("n_ctx")
                or self.generation_defaults.get("context_size"),
                "request_max_tokens": payload.get("max_tokens"),
                "request_message_bytes": sum(
                    len(str(message.get("content", "")).encode("utf-8"))
                    for message in payload["messages"]
                ),
                "request_body_bytes": len(request_bytes),
                "request_token_estimate": max(
                    1,
                    sum(len(str(message.get("content", "")).encode("utf-8")) for message in payload["messages"]) // 4,
                ),
                "request_schema_hash": hashlib.sha256(schema_bytes).hexdigest() if schema_bytes else None,
                "response_format_mode": request.structured_output_mode,
                "request_payload_sha256": hashlib.sha256(request_bytes).hexdigest(),
                "provider_endpoint": "/chat/completions",
            }
            try:
                response = await self._http.post("/chat/completions", json=payload)
                if response.status_code >= 500:
                    last_error = LLMProviderUnavailable(
                        f"llama-server returned HTTP {response.status_code}",
                        evidence={
                            **request_evidence,
                            "http_status": response.status_code,
                            "response_body_tail": _safe_response_tail(response.text),
                            "generation_elapsed_ms": round((time.perf_counter() - started) * 1000),
                        },
                    )
                    continue
                if response.status_code >= 400:
                    raise LLMProviderResponseError(
                        f"llama-server generation rejected with HTTP {response.status_code}",
                        evidence={
                            **request_evidence,
                            "http_status": response.status_code,
                            "response_body_tail": _safe_response_tail(response.text),
                            "generation_elapsed_ms": round((time.perf_counter() - started) * 1000),
                        },
                    )
                return self._parse_generation(response)
            except httpx.TimeoutException as exc:
                last_error = LLMProviderUnavailable(
                    "llama-server generation timed out",
                    evidence={
                        **request_evidence,
                        "error_type": type(exc).__name__,
                        "generation_elapsed_ms": round((time.perf_counter() - started) * 1000),
                    },
                )
                last_error.__cause__ = exc
            except httpx.RequestError as exc:
                last_error = LLMProviderUnavailable(
                    "llama-server generation request failed",
                    evidence={
                        **request_evidence,
                        "error_type": type(exc).__name__,
                        "generation_elapsed_ms": round((time.perf_counter() - started) * 1000),
                    },
                )
                last_error.__cause__ = exc
        if last_error is None:
            raise LLMProviderUnavailable("llama-server generation failed")
        raise last_error

    def _parse_generation(self, response: httpx.Response) -> LLMGenerationResponse:
        try:
            payload = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise LLMProviderResponseError("llama-server returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise LLMProviderResponseError("llama-server response must be an object")
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMProviderResponseError("llama-server response omitted choices")
        message = choices[0].get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise LLMProviderResponseError("llama-server response omitted message content")
        usage = payload.get("usage", {})
        if not isinstance(usage, Mapping):
            raise LLMProviderResponseError("llama-server usage has invalid shape")
        # llama.cpp may include nested diagnostic objects such as
        # ``prompt_tokens_details``. The provider contract exposes only the
        # portable top-level integer counters.
        usage_counts = {
            str(key): value
            for key, value in usage.items()
            if isinstance(value, int) and not isinstance(value, bool)
        }
        prompt_details = usage.get("prompt_tokens_details")
        if isinstance(prompt_details, Mapping):
            cached_tokens = prompt_details.get("cached_tokens")
            if isinstance(cached_tokens, int) and not isinstance(cached_tokens, bool):
                usage_counts["cached_tokens"] = cached_tokens
        model = payload.get("model", self.model_id)
        if not isinstance(model, str) or not model:
            raise LLMProviderResponseError("llama-server response has invalid model")
        finish_reason = choices[0].get("finish_reason")
        if finish_reason is not None and not isinstance(finish_reason, str):
            raise LLMProviderResponseError("llama-server finish_reason has invalid shape")
        return LLMGenerationResponse(
            content=message["content"],
            model=model,
            finish_reason=finish_reason,
            usage=usage_counts,
        )


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _safe_response_tail(value: str, *, limit: int = 4096) -> str:
    """Keep provider diagnostics useful without persisting unbounded output."""
    text = str(value or "")
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        payload = None
    if isinstance(payload, dict):
        text = json.dumps(_redact_sensitive_values(payload), ensure_ascii=False)
    else:
        text = re.sub(
            r'(?i)((?:authorization|api[_-]?key|token|secret)\s*[:=]\s*)("[^"]*"|[^,\s}]+)',
            r'\1"[REDACTED]"',
            text,
        )
    return text[-limit:]


def _redact_sensitive_values(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "[REDACTED]"
            if any(token in str(key).casefold() for token in ("authorization", "api_key", "token", "secret"))
            else _redact_sensitive_values(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_sensitive_values(item) for item in value]
    return value
