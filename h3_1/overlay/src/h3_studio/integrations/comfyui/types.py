# backend/src/h3_studio/integrations/comfyui/types.py
from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ComfyUIDevice(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    name: str
    type: str
    index: int | None = None
    vram_total: int | None = None
    vram_free: int | None = None
    torch_vram_total: int | None = None
    torch_vram_free: int | None = None


class ComfyUIHealth(BaseModel):
    model_config = ConfigDict(frozen=True)

    reachable: bool = True
    comfyui_version: str
    python_version: str | None = None
    pytorch_version: str | None = None
    frontend_version: str | None = None
    devices: tuple[ComfyUIDevice, ...] = ()


class PromptSubmission(BaseModel):
    model_config = ConfigDict(frozen=True)

    prompt_id: str
    queue_number: int | float | None = None
    node_error_ids: tuple[str, ...] = ()


class QueuePosition(StrEnum):
    RUNNING = "RUNNING"
    PENDING = "PENDING"


class QueueItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    prompt_id: str
    queue_number: int | float | None = None
    position: QueuePosition
    client_id: str | None = None


class QueueSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    running: tuple[QueueItem, ...] = ()
    pending: tuple[QueueItem, ...] = ()


class JobState(StrEnum):
    NOT_FOUND = "NOT_FOUND"
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class OutputArtifact(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    node_id: str
    output_key: str
    filename: str
    subfolder: str = ""
    storage_type: str = "output"
    metadata: dict[str, Any] = Field(default_factory=dict)


class JobResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    prompt_id: str
    state: JobState
    queue_number: int | float | None = None
    artifacts: tuple[OutputArtifact, ...] = ()
    error_summary: str | None = None


class ComfyUIEvent(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    event_type: str
    prompt_id: str | None = None
    node_id: str | None = None
    value: float | None = None
    maximum: float | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class CancellationResult(StrEnum):
    REMOVED_PENDING = "REMOVED_PENDING"
    INTERRUPTED_RUNNING = "INTERRUPTED_RUNNING"
    ALREADY_FINISHED = "ALREADY_FINISHED"
    NOT_FOUND = "NOT_FOUND"
