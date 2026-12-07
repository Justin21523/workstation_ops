"""Mapping between H3 sampled time and delivered continuation footage."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class ContinuationPromptTimeline(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fps: float = Field(gt=0)
    context_frames: int = Field(ge=0)
    sampled_duration_sec: float = Field(ge=0)
    trimmed_context_sec: float = Field(ge=0)
    effective_new_footage_sec: float = Field(ge=0)
    dialogue_start_delivery_sec: float = Field(ge=0)
    dialogue_start_sampled_sec: float = Field(ge=0)

    def sampled_time_for_delivery(self, delivery_time_sec: float) -> float:
        return max(0.0, float(delivery_time_sec)) + self.trimmed_context_sec


def build_continuation_prompt_timeline(
    *,
    fps: float,
    context_frames: int,
    effective_new_footage_sec: float,
    silent_head_sec: float,
    trimmed_context_sec: float | None = None,
) -> ContinuationPromptTimeline:
    """Derive timing from workflow geometry; no fixed 22-frame assumption."""

    sampled = float(context_frames) / float(fps)
    trimmed = sampled if trimmed_context_sec is None else max(0.0, float(trimmed_context_sec))
    return ContinuationPromptTimeline(
        fps=float(fps),
        context_frames=int(context_frames),
        sampled_duration_sec=round(sampled, 6),
        trimmed_context_sec=round(trimmed, 6),
        effective_new_footage_sec=float(effective_new_footage_sec),
        dialogue_start_delivery_sec=float(silent_head_sec),
        dialogue_start_sampled_sec=round(trimmed + float(silent_head_sec), 6),
    )


__all__ = ["ContinuationPromptTimeline", "build_continuation_prompt_timeline"]
