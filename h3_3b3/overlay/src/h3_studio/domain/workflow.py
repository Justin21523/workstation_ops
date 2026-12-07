# backend/src/h3_studio/domain/workflow.py
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ContextControl(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    field_name: str
    allowed_values: tuple[int, ...] = ()
    minimum: int | None = Field(default=None, ge=0)
    maximum: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_range(self) -> ContextControl:
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("minimum must not exceed maximum")
        return self


class WorkflowCapability(BaseModel):
    """Validated capability payload stored by a WorkflowProfile."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    picture_slots: int = Field(default=0, ge=0)
    video_slots: int = Field(default=0, ge=0)
    audio_slots: int = Field(default=0, ge=0)
    paired_video_audio_slots: int = Field(default=0, ge=0)
    supports_start: bool = False
    supports_continue: bool = False
    supports_motion_context: bool = False
    video_context: ContextControl | None = None
    audio_context: ContextControl | None = None
    required_models: tuple[str, ...] = ()
    optional_features: tuple[str, ...] = ()


def validate_workflow_capabilities(payload: dict[str, object]) -> WorkflowCapability:
    return WorkflowCapability.model_validate(payload)
