"""Typed errors for the deterministic H3 prompt-compilation boundary.

A validated ClipSpec that fails to compile into an H3-compliant prompt is a
prompt-compiler defect, not a planning failure and not a database-persistence
failure. These types let ``candidate_adapter``/``auto_prepare_next_candidate``
classify and report that distinction instead of falling through to a generic
``except Exception`` handler.
"""

from __future__ import annotations


class PromptCompilationError(ValueError):
    """A validated ClipSpec failed deterministic H3 prompt compilation.

    Retryable: the caller may attempt one more deterministic recompile of the
    same ClipSpec (no LLM call). If that also fails, raise
    ``PromptCompilerInvariantFailed`` instead.
    """

    def __init__(self, code: str, message: str | None = None, *, attempt: int = 1) -> None:
        self.code = code
        self.attempt = attempt
        super().__init__(message or code)


class PromptCompilerInvariantFailed(PromptCompilationError):
    """Terminal: the same validated ClipSpec failed prompt compilation twice.

    This is a SYSTEM_BLOCKED condition — it indicates a prompt-compiler
    software defect, not a recoverable planning or persistence failure, and
    must never be routed back to the LLM planner.
    """


__all__ = ["PromptCompilationError", "PromptCompilerInvariantFailed"]
