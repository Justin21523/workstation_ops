"""F8 Section 5 — post-approval deterministic delivery-audio processing.

Runs only after a SILENT Candidate is approved (Phase B, best-effort). The
raw H3 artifact is never modified; a separate delivery artifact is written
and its provenance recorded on ``Candidate.artifact_set_json``. Failure here
never undoes the approval or blocks Phase B's production advance — it is
diagnostic evidence, not a canonical gate.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from h3_studio.db.models import Candidate
from h3_studio.domain.enums import AudioOutputPolicy
from h3_studio.production.artifact_model import ArtifactProvenanceRecord
from h3_studio.production.audio_policy import apply_deterministic_silent_delivery
from h3_studio.production.canonical_storage import CanonicalStorage
from h3_studio.production.product_audio import (
    ProductAudioPlan,
    apply_product_audio_delivery,
    product_audio_plan_evidence,
)

logger = logging.getLogger(__name__)


def apply_delivery_policy_if_needed(
    session: Session,
    candidate: Candidate,
    *,
    settings: Any,
    product_audio_plan: ProductAudioPlan | None = None,
) -> dict[str, Any] | None:
    """Apply DETERMINISTIC_SILENT_DELIVERY to an approved SILENT Candidate.

    ``product_audio_plan`` is optional and defaults to ``None`` -- every
    existing caller keeps today's unchanged pure-silence behavior. When a
    plan is supplied (real trusted non-speech components, e.g. from
    ``product_audio.build_no_dialogue_product_audio_plan``), the delivered
    artifact's audio is assembled from those instead of pure silence, via
    ``apply_product_audio_delivery`` -- raw H3 audio still never enters
    the product mix either way (F15-G Audio Authority:
    RAW_H3_AUDIO_USAGE = FORENSIC_ONLY is a structural property of both
    paths, not conditional on the raw audio's content).

    Returns the result dict on success, ``None`` if not applicable, and never
    raises: a delivery-processing failure is recorded as diagnostic evidence
    and the raw/continuation artifacts remain untouched and still reviewable.
    """
    clip_spec = candidate.clip_spec_json or {}
    if clip_spec.get("dialogue_turns"):
        return None  # speaking Clip; H3_NATIVE_GENERATIVE adherence applies instead
    if clip_spec.get("intentional_vocal_events"):
        # LF2-R4T-F15-G: an explicitly authored non-dialogue vocal event
        # (laugh/gasp/sigh/grunt/mumble) is NOT eligible for blind strict
        # muting -- it is a speaker-bound vocal event, not "no audio."
        # Deterministic silent delivery is scoped to genuinely
        # dialogue-free AND vocal-event-free Candidates only.
        return None
    if not candidate.video_path:
        return None

    try:
        storage = CanonicalStorage.from_settings(settings, project=candidate.clip.episode.project)
        raw_video = storage.resolve_candidate_artifact(candidate.video_path)
        if not raw_video.is_file():
            return None
        output_dir = raw_video.parent / "delivery"
        if product_audio_plan is not None:
            result = apply_product_audio_delivery(
                raw_video,
                output_dir,
                candidate_id=str(candidate.id),
                plan=product_audio_plan,
            )
        else:
            result = apply_deterministic_silent_delivery(
                raw_video,
                output_dir,
                candidate_id=str(candidate.id),
            )
        # Canonical promotion (candidate_approval.py -> canonical_storage.py)
        # requires artifact paths to be relative to the ComfyUI output
        # root, matching candidate.video_path's own convention -- the
        # underlying apply_deterministic_silent_delivery() necessarily
        # returns absolute filesystem paths (it writes real files), so
        # relativize before persisting, or canonical promotion of a
        # delivery-preferred artifact fails with "candidate artifact path
        # must be safely relative to the ComfyUI output root".
        delivery_video_relpath = str(
            Path(result.delivery_video_path)
            .resolve()
            .relative_to(storage.comfyui_output_root)
            .as_posix()
        )
    except Exception as exc:
        logger.warning("delivery_audio_processing_failed candidate=%s: %s", candidate.id, exc)
        artifact_set = dict(candidate.artifact_set_json or {})
        artifact_set["delivery_processing_error"] = f"{type(exc).__name__}: {exc}"[:500]
        candidate.artifact_set_json = artifact_set
        return None

    artifact_set_raw = dict(candidate.artifact_set_json or {})
    # LF2-R4T-F15-G: keep RAW and PRODUCT/delivery artifact evidence
    # explicitly distinct -- the raw H3 artifact is never modified, but its
    # own path/hash must remain independently recorded (not merely
    # inferable from candidate.video_path) so RAW_H3_SILENCE and
    # PRODUCT_SILENCE evidence can never be conflated downstream.
    artifact_set_raw["raw_video"] = ArtifactProvenanceRecord(
        kind="RAW_H3_VIDEO",
        path=result.raw_video_path,
        sha256=result.raw_video_sha256,
        processing_version=result.processing_version,
        notes="unmodified raw H3 generation artifact",
    ).model_dump(mode="json")
    artifact_set_raw["delivery_video"] = ArtifactProvenanceRecord(
        kind="DELIVERY_VIDEO",
        path=delivery_video_relpath,
        sha256=result.delivery_video_sha256,
        processing_version=result.processing_version,
        notes=result.notes,
    ).model_dump(mode="json")
    artifact_set_raw["delivery_audio_policy"] = AudioOutputPolicy.DETERMINISTIC_SILENT_DELIVERY.value
    if product_audio_plan is not None:
        artifact_set_raw["product_audio_plan"] = product_audio_plan_evidence(product_audio_plan)
    candidate.artifact_set_json = artifact_set_raw
    candidate.audio_output_policy = AudioOutputPolicy.DETERMINISTIC_SILENT_DELIVERY.value
    session.add(candidate)
    return {
        "raw_video_path": result.raw_video_path,
        "raw_video_sha256": result.raw_video_sha256,
        "delivery_video_path": result.delivery_video_path,
        "delivery_video_sha256": result.delivery_video_sha256,
        "audio_policy": result.audio_policy.value,
    }
