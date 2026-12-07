from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

ADAPTER_IDS = (
    "face_identity",
    "whisper_timeline",
    "speaker_diarization",
    "voice_embedding",
    "lip_sync",
    "visual_continuity",
    "depth_continuity",
    "vlm_review",
)


@dataclass(frozen=True, slots=True)
class AdapterResult:
    adapter_id: str
    adapter_version: str
    status: str
    score: float | None = None
    model_artifact_id: str | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    duration_ms: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class QCInferenceRequest:
    adapter_id: str
    video_path: str
    model_path: str | None = None
    reference_paths: tuple[str, ...] = ()
    expected_speakers: tuple[str, ...] = ()
    payload: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
