from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from h3_studio.db.models import ModelArtifact


@dataclass(frozen=True, slots=True)
class AdapterCapability:
    adapter_id: str
    display_name: str
    required_capability: str
    execution: str
    status: str
    model_artifact_id: str | None
    model_path: str | None
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


_SPECS = (
    ("face_identity", "Face identity", "FACE_IDENTITY", "InsightFace Buffalo-L"),
    ("whisper_timeline", "Whisper timeline", "ASR", "Whisper local runner"),
    (
        "visual_continuity",
        "Optical-flow continuity",
        "OPTICAL_FLOW",
        "CPU proxy with checkpoint evidence",
    ),
    ("depth_continuity", "Depth continuity", "DEPTH", "CPU proxy with checkpoint evidence"),
    (
        "speaker_diarization",
        "Speaker diarization",
        "DIARIZATION",
        "Dedicated diarization runtime",
    ),
    ("voice_embedding", "Voice embedding", "SPEAKER_EMBEDDING", "SpeechBrain ECAPA-TDNN"),
    ("lip_sync", "Lip sync", "LIP_SYNC", "Dedicated lip-sync runtime"),
    ("vlm_review", "Vision-language review", "VLM", "Local multimodal runtime"),
)


def list_adapter_capabilities(session: Session) -> list[AdapterCapability]:
    available = list(
        session.scalars(
            select(ModelArtifact)
            .where(ModelArtifact.status == "AVAILABLE")
            .order_by(ModelArtifact.updated_at.desc())
        )
    )
    result: list[AdapterCapability] = []
    for adapter_id, display_name, required, execution in _SPECS:
        candidates = [item for item in available if required in item.capabilities_json]
        model = next(iter(candidates), None)
        if adapter_id == "lip_sync":
            model = next(
                (
                    item
                    for item in candidates
                    if "syncnet" in f"{item.display_name} {item.canonical_path}".lower()
                    and "wav2lip" not in f"{item.display_name} {item.canonical_path}".lower()
                ),
                model,
            )
        if adapter_id == "vlm_review":
            # A VLM is usable only when both the main GGUF and its projector
            # are present and independently verified.
            projector = next((item for item in available if "VLM" in item.capabilities_json), None)
            main = next(
                (
                    item
                    for item in available
                    if item.category == "LLM"
                    and item.canonical_path.lower().endswith((".gguf", ".ggml"))
                    and "mmproj" not in item.display_name.lower()
                ),
                None,
            )
            model = projector if projector is not None and main is not None else None
        if model is None:
            result.append(
                AdapterCapability(
                    adapter_id=adapter_id,
                    display_name=display_name,
                    required_capability=required,
                    execution=execution,
                    status="UNAVAILABLE",
                    model_artifact_id=None,
                    model_path=None,
                    reason="no model artifact passed isolated load-test",
                )
            )
            continue
        # LF2-R4T-F13: visual_continuity now runs real RAFT inference, not a
        # proxy (see qc/inference_runner.py::_run_raft_optical_flow) --
        # only depth_continuity remains a proxy (no compatible depth model
        # architecture was found locally). Both stay diagnostic-only until a
        # broader calibration set justifies BLOCKING promotion.
        is_proxy = adapter_id == "depth_continuity"
        is_diagnostic_real_model = adapter_id == "visual_continuity"
        is_advisory = adapter_id in {"vlm_review", "lip_sync"}
        result.append(
            AdapterCapability(
                adapter_id=adapter_id,
                display_name=display_name,
                required_capability=required,
                execution=execution,
                status=(
                    "AVAILABLE_WITH_WARNING"
                    if is_proxy or is_advisory or is_diagnostic_real_model
                    else "AVAILABLE"
                ),
                model_artifact_id=str(model.id),
                model_path=model.canonical_path,
                reason=(
                    "SyncNet v2 evaluator loaded; project-specific calibration is required"
                    if adapter_id == "lip_sync"
                    else (
                        "Qwen3.6 + mmproj loaded; VLM findings are advisory and require "
                        "human review"
                    )
                    if adapter_id == "vlm_review"
                    else "real RAFT optical-flow inference; not yet BLOCKING-calibrated"
                    if is_diagnostic_real_model
                    else ("proxy evidence only; dedicated architecture inference is not configured")
                    if is_proxy
                    else None
                ),
            )
        )
    return result
