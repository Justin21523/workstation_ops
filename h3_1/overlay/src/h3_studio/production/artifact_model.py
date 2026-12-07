"""F8 — Candidate artifact architecture.

RAW GENERATION != CONTINUATION STATE != DELIVERY ARTIFACT

These three concepts must be separately identifiable.  Do NOT overwrite
raw evidence with a postprocessed delivery file.  The continuation source
is governed by canonical latent authority; making the delivery artifact
silent does NOT prove the raw continuation latent is speech-clean.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from h3_studio.domain.enums import (
    AudioOutputPolicy,
    DeliveryArtifactKind,
    DialogueRealizationMode,
)


class ArtifactProvenanceRecord(BaseModel):
    """Immutable provenance for one file artifact."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: DeliveryArtifactKind
    path: str | None = None
    sha256: str | None = None
    size_bytes: int | None = None
    processing_version: str | None = None
    notes: str = ""


class CandidateArtifactSet(BaseModel):
    """Complete artifact inventory for one Candidate.

    Invariants
    ----------
    * raw_h3_video/audio/latent are what H3 actually produced.
    * continuation_latent is the source loaded by the NEXT approved Clip.
    * delivery_video/audio are final user-facing media; they MAY differ from
      raw if a delivery-audio policy (e.g. DETERMINISTIC_SILENT_DELIVERY)
      was applied.
    * The delivery artifact MUST NOT automatically become the canonical latent
      continuation source.
    * Thumbnails are extracted from the raw H3 video for diagnostic use.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_id: str

    # --- Raw H3 generation output (what ComfyUI actually produced) ---
    raw_h3_video: ArtifactProvenanceRecord | None = None
    raw_h3_audio: ArtifactProvenanceRecord | None = None
    raw_h3_latent: ArtifactProvenanceRecord | None = None

    # --- Canonical continuation source (governed by approval authority) ---
    continuation_latent: ArtifactProvenanceRecord | None = None
    continuation_audio_policy: AudioOutputPolicy = AudioOutputPolicy.H3_NATIVE_SPEECH

    # --- Final delivery media (may differ from raw for SILENT clips) ---
    delivery_video: ArtifactProvenanceRecord | None = None
    delivery_audio: ArtifactProvenanceRecord | None = None
    delivery_audio_policy: AudioOutputPolicy = AudioOutputPolicy.H3_NATIVE_SPEECH
    dialogue_realization_mode: DialogueRealizationMode = (
        DialogueRealizationMode.H3_NATIVE_GENERATIVE
    )

    # --- Thumbnails (extracted from raw, for review and QC) ---
    thumbnail_first: ArtifactProvenanceRecord | None = None
    thumbnail_25: ArtifactProvenanceRecord | None = None
    thumbnail_50: ArtifactProvenanceRecord | None = None
    thumbnail_75: ArtifactProvenanceRecord | None = None
    thumbnail_final: ArtifactProvenanceRecord | None = None

    # --- QC evidence ---
    whisper_transcript: str | None = None
    vad_evidence: dict[str, Any] = Field(default_factory=dict)
    speech_qc: dict[str, Any] = Field(default_factory=dict)
    voice_qc: dict[str, Any] = Field(default_factory=dict)
    temporal_qc: dict[str, Any] = Field(default_factory=dict)
    visual_qc: dict[str, Any] = Field(default_factory=dict)

    # --- Delivery processing metadata ---
    delivery_processing_version: str | None = None
    delivery_processed_at: str | None = None

    @property
    def has_raw(self) -> bool:
        return self.raw_h3_video is not None

    @property
    def delivery_differs_from_raw(self) -> bool:
        """True if the delivery file is different from the raw H3 output."""
        if self.delivery_video is None or self.raw_h3_video is None:
            return False
        if self.delivery_video.sha256 and self.raw_h3_video.sha256:
            return self.delivery_video.sha256 != self.raw_h3_video.sha256
        return self.delivery_video.path != self.raw_h3_video.path

    def to_provenance_dict(self) -> dict[str, Any]:
        """Return a serializable audit snapshot suitable for DB storage."""
        result: dict[str, Any] = {
            "schema_version": "f8-artifact-v1",
            "candidate_id": self.candidate_id,
            "audio_policy": self.delivery_audio_policy,
            "dialogue_realization_mode": self.dialogue_realization_mode,
            "delivery_differs_from_raw": self.delivery_differs_from_raw,
        }
        for field in (
            "raw_h3_video",
            "raw_h3_audio",
            "raw_h3_latent",
            "continuation_latent",
            "delivery_video",
            "delivery_audio",
            "thumbnail_first",
            "thumbnail_25",
            "thumbnail_50",
            "thumbnail_75",
            "thumbnail_final",
        ):
            rec: ArtifactProvenanceRecord | None = getattr(self, field)
            if rec is not None:
                result[field] = rec.model_dump(mode="json")
        for qc_field in ("whisper_transcript", "vad_evidence", "speech_qc", "voice_qc",
                         "temporal_qc", "visual_qc"):
            val = getattr(self, qc_field)
            if val:
                result[qc_field] = val
        return result

    @classmethod
    def from_candidate_output_metadata(
        cls,
        candidate_id: str,
        output_metadata: dict[str, Any],
        *,
        video_path: str | None = None,
        latent_path: str | None = None,
    ) -> CandidateArtifactSet:
        """Build an artifact set from the existing Candidate output_metadata_json shape.

        This allows gradual migration: older Candidates without the full
        artifact set can still be represented without rewriting their DB rows.
        """
        video_art = output_metadata.get("video_artifact") or {}
        raw_video: ArtifactProvenanceRecord | None = None
        if video_path or isinstance(video_art, dict):
            raw_video = ArtifactProvenanceRecord(
                kind=DeliveryArtifactKind.RAW_H3_VIDEO,
                path=video_path or (video_art.get("path") if isinstance(video_art, dict) else None),
                sha256=(video_art.get("sha256") if isinstance(video_art, dict) else None),
            )

        raw_latent: ArtifactProvenanceRecord | None = None
        if latent_path:
            raw_latent = ArtifactProvenanceRecord(
                kind=DeliveryArtifactKind.RAW_H3_LATENT,
                path=latent_path,
            )

        frames = output_metadata.get("continuity_frames") or {}
        thumbnails: dict[str, ArtifactProvenanceRecord] = {}
        frame_map = {
            "frame_000": ("thumbnail_first", DeliveryArtifactKind.THUMBNAIL_FIRST),
            "frame_025": ("thumbnail_25", DeliveryArtifactKind.THUMBNAIL_25),
            "frame_050": ("thumbnail_50", DeliveryArtifactKind.THUMBNAIL_50),
            "frame_075": ("thumbnail_75", DeliveryArtifactKind.THUMBNAIL_75),
            "frame_100": ("thumbnail_final", DeliveryArtifactKind.THUMBNAIL_FINAL),
        }
        if isinstance(frames, dict):
            for frame_key, (attr, kind) in frame_map.items():
                path = frames.get(frame_key)
                if path:
                    thumbnails[attr] = ArtifactProvenanceRecord(kind=kind, path=str(path))

        return cls(
            candidate_id=candidate_id,
            raw_h3_video=raw_video,
            raw_h3_latent=raw_latent,
            continuation_latent=raw_latent,  # same until overridden by delivery policy
            **thumbnails,
        )
