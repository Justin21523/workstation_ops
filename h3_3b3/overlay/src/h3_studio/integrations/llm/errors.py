from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class LLMProviderError(RuntimeError):
    """Base error for provider transport or response failures."""


class LLMProviderUnavailable(LLMProviderError):
    """The configured provider cannot currently serve requests."""

    def __init__(self, message: str, *, evidence: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.evidence = dict(evidence or {})


class LLMProviderResponseError(LLMProviderError):
    """The provider returned a response that violates its contract.

    ``evidence`` is deliberately metadata-only.  Providers must redact
    credentials and truncate response bodies before constructing this error so
    the planning failure can safely be persisted in the production inspector.
    """

    def __init__(self, message: str, *, evidence: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.evidence = dict(evidence or {})


@dataclass
class LLMRuntimeError(LLMProviderError):
    """A managed llama-server failed during process startup or health wait."""

    error_code: str
    message: str
    exit_code: int | None = None
    stderr_tail: str | None = None
    startup_stage: str = "LLM_START"

    def __post_init__(self) -> None:
        super().__init__(self.message)
