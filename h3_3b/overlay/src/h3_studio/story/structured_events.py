"""Stable, generic event identities for Beat planning."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AuthoredRequiredEvent(BaseModel):
    """Backend-owned authored event identity.

    The legacy JSON column remains readable, but all new execution decisions
    use this stable identifier rather than fuzzy title matching.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(min_length=1)
    sequence_number: int = Field(ge=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)


class ScheduledEvent(BaseModel):
    """One immutable event allocation in a Beat execution schedule."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(min_length=1)
    beat_id: str = Field(min_length=1)
    beat_clip_ordinal: int = Field(ge=1)
    schedule_version: str = Field(min_length=1)
    dramatic_role: str = Field(min_length=1)
    allowed_event_ids: tuple[str, ...] = ()
    reserved_future_event_ids: tuple[str, ...] = ()
    required_start_state: dict[str, Any] = Field(default_factory=dict)
    expected_end_direction: str = ""
    exit_allowed: bool = False
    runtime_target_sec: float | None = Field(default=None, ge=0)


class LLMProposedEvent(BaseModel):
    """A proposal only; it is never authoritative progress."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(min_length=1)
    source: Literal["LLM"] = "LLM"


class HumanConfirmedActualEvent(BaseModel):
    """Review evidence that may advance canonical story progress."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    reviewed_at: str = Field(min_length=1)
    source: Literal["HUMAN_REVIEW"] = "HUMAN_REVIEW"


def normalize_beat_events(values: Iterable[object]) -> tuple[dict[str, Any], ...]:
    """Normalize legacy strings and structured authored events uniformly."""
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, value in enumerate(values, 1):
        if isinstance(value, Mapping):
            key = str(value.get("event_id") or value.get("id") or value.get("event_key") or f"event-{index}")
            title = str(value.get("title") or value.get("description") or key).strip()
            description = str(value.get("description") or title).strip()
        else:
            title = str(value).strip()
            key = f"event-{index}"
            description = title
        if not title or key in seen:
            continue
        seen.add(key)
        result.append({"event_id": key, "sequence_number": len(result) + 1, "title": title, "description": description})
    return tuple(result)
