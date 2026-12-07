"""Deterministic post-render evidence helpers.

These checks are intentionally conservative.  They never approve a Candidate;
they produce evidence for the human review gate and make unavailable checks
explicit instead of treating them as passes.
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
from itertools import pairwise
from pathlib import Path
from typing import Any

from h3_studio.production.audio_policy import silent_speech_qc_result
from h3_studio.production.qc_policy import (
    QC_POLICY_VERSION,
    AutopilotMode,
    QCPolicyProfile,
    decide_quality,
)
from h3_studio.production.quality_contracts import (
    QualityStatus,
    aggregate_quality_status,
    dialogue_sha256,
    speech_adherence_result,
)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def media_quality(path: Path) -> dict[str, Any]:
    """Probe media without decoding or modifying the artifact."""
    if not path.is_file():
        return {"status": "BLOCKING", "code": "MEDIA_ARTIFACT_MISSING"}
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_streams", "-show_format",
                "-of", "json", str(path),
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        payload = json.loads(result.stdout or "{}")
        streams = payload.get("streams") or []
        video = next((item for item in streams if item.get("codec_type") == "video"), None)
        audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
        duration = float((payload.get("format") or {}).get("duration") or 0)
        if not isinstance(video, dict) or not isinstance(audio, dict) or not math.isfinite(duration) or duration <= 0:
            return {
                "status": "BLOCKING",
                "code": "MEDIA_VALIDATION_FAILED",
                "duration_sec": duration,
                "has_video": isinstance(video, dict),
                "has_audio": isinstance(audio, dict),
            }
        return {
            "status": "PASS",
            "duration_sec": duration,
            "video_codec": video.get("codec_name"),
            "audio_codec": audio.get("codec_name"),
            "width": video.get("width"),
            "height": video.get("height"),
            "fps": video.get("r_frame_rate"),
            "sample_rate": audio.get("sample_rate"),
            "channels": audio.get("channels"),
            "sha256": file_sha256(path),
        }
    except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return {"status": "BLOCKING", "code": "MEDIA_VALIDATION_FAILED", "error": str(exc)[:500]}


def speech_quality(
    *,
    expected_text: str,
    observed_transcript: str | None,
    expected_sha256: str | None = None,
    silent: bool = False,
    segments: list[dict[str, Any]] | None = None,
    audio_path: Path | None = None,
) -> dict[str, Any]:
    """Turn existing Whisper evidence into the unified speech result.

    ``segments`` (F9 Section 9), when available, carries per-segment
    ``no_speech_prob``/``avg_logprob`` so the SILENT-clip classifier can use
    combined evidence instead of transcript text alone.
    """
    if observed_transcript is None:
        return {
            "status": "NOT_EVALUATED",
            "code": "SPEECH_TRANSCRIPT_NOT_AVAILABLE",
            "expected_sha256": expected_sha256 or dialogue_sha256(expected_text),
        }
    if silent:
        # Decode-level speech-presence evidence is authoritative for rendered
        # media.  Whisper text alone is not: it can hallucinate lexical text
        # over ambience or near-silence.  Keep the legacy classifier for
        # callers that only have ASR evidence (e.g. older stored QC records).
        if audio_path is not None:
            from h3_studio.production.audio_policy import evaluate_product_silence

            return evaluate_product_silence(
                audio_path,
                asr_transcript=observed_transcript,
                asr_segments=segments,
            )
        return silent_speech_qc_result(observed_transcript, segments=segments)
    return speech_adherence_result(
        expected=expected_text,
        observed=observed_transcript,
        expected_sha256=expected_sha256,
    )


def _image_stats(path: Path) -> dict[str, float] | None:
    """Read one frame if the already-installed OpenCV capability is present."""
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]

        image = cv2.imread(str(path))
        if image is None:
            return None
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        return {
            "luminance": float(np.mean(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))),
            "mean_hue": float(np.mean(hsv[:, :, 0])),
            "mean_saturation": float(np.mean(hsv[:, :, 1])),
            "width": float(image.shape[1]),
            "height": float(image.shape[0]),
        }
    except (ImportError, OSError, ValueError):
        # The backend venv deliberately does not require OpenCV.  Use the
        # already-installed ffmpeg signalstats filter as a read-only fallback
        # so post-render temporal/continuity evidence is still deterministic.
        try:
            result = subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-i", str(path),
                    "-vf", "signalstats,metadata=print:file=-",
                    "-frames:v", "1", "-f", "null", "-",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            values: dict[str, float] = {}
            for line in result.stdout.splitlines():
                if "lavfi.signalstats." not in line or "=" not in line:
                    continue
                key, raw = line.rsplit("=", 1)
                try:
                    values[key.rsplit(".", 1)[-1]] = float(raw.strip())
                except ValueError:
                    continue
            if "YAVG" not in values:
                return None
            return {
                "luminance": values["YAVG"],
                "mean_hue": values.get("HUEAVG", 0.0),
                "mean_saturation": values.get("SATAVG", 0.0),
                "width": values.get("W", 0.0),
                "height": values.get("H", 0.0),
            }
        except (OSError, ValueError, subprocess.SubprocessError):
            return None


def visual_continuity_quality(
    *, previous_frame: Path | None, current_frame: Path | None, threshold: float = 0.72
) -> dict[str, Any]:
    """Return diagnostic frame drift; this is not an identity oracle."""
    if previous_frame is None or current_frame is None:
        return {"status": "NOT_EVALUATED", "code": "CONTINUITY_FRAME_NOT_AVAILABLE"}
    previous = _image_stats(previous_frame)
    current = _image_stats(current_frame)
    if previous is None or current is None:
        return {"status": "NOT_EVALUATED", "code": "CONTINUITY_STATS_NOT_AVAILABLE"}
    luminance_delta = abs(current["luminance"] - previous["luminance"])
    hue_delta = abs(current["mean_hue"] - previous["mean_hue"])
    dimension_match = current["width"] == previous["width"] and current["height"] == previous["height"]
    similarity = max(0.0, 1.0 - luminance_delta / 255.0 - hue_delta / 180.0)
    severe = not dimension_match or similarity < threshold
    return {
        "status": "BLOCKING" if severe else "PASS",
        "code": "SEVERE_VISUAL_CONTINUITY_DRIFT" if severe else None,
        "similarity_proxy": round(similarity, 6),
        "luminance_delta": round(luminance_delta, 6),
        "hue_delta": round(hue_delta, 6),
        "resolution_match": dimension_match,
        "previous": previous,
        "current": current,
    }


# LF2-R4T-F13 section N/17: a real calibration pass over the preserved F12
# live-run frame evidence (docs/qc_calibration/f13_index.json) found mean
# flow magnitude does NOT cleanly separate known-good from known-bad --
# approved Clips legitimately peak at 163.5 and 178.2 (camera/character
# motion), both *above* the one known-bad mid-Clip scene break's 175.0 peak.
# Per the user's explicit standard, unclear separation must never drive an
# automatic status change (the same rule that forbids forcing a false PASS
# also forbids forcing a false WARNING/BLOCKING). This function therefore
# only attaches the flow evidence for human/report visibility -- it never
# changes temporal_component's status. Re-evaluate once a larger sample
# either finds a discriminative signal or confirms raw mean flow magnitude
# alone is not usable for this purpose.


def augment_temporal_with_flow_evidence(
    temporal_component: dict[str, Any],
    *,
    pair_mean_flow: dict[str, float] | None,
    transition_authorized: bool,
) -> dict[str, Any]:
    """Attach RAFT intra-Clip optical-flow evidence to the deterministic
    luminance-based temporal check for human review, without changing its
    status -- calibration found no clean known-good/known-bad separation on
    raw mean flow magnitude alone (see module docstring above). Skipped
    entirely when ``transition_authorized`` since an authored transition
    legitimately produces high flow.
    """
    if not pair_mean_flow or transition_authorized:
        return temporal_component
    result = dict(temporal_component)
    result["flow_pair_mean_flow"] = pair_mean_flow
    return result


def temporal_drift_quality(
    frames: list[Path], *, transition_authorized: bool, luminance_delta_threshold: float = 115.0
) -> dict[str, Any]:
    """Flag abrupt exposure/colour changes when a temporal transition is forbidden."""
    if transition_authorized:
        return {"status": "PASS", "code": None, "transition_authorized": True}
    stats = [_image_stats(path) for path in frames]
    if len(stats) != len(frames) or any(item is None for item in stats):
        return {"status": "NOT_EVALUATED", "code": "TEMPORAL_FRAMES_NOT_AVAILABLE"}
    values = [float(item["luminance"]) for item in stats if item is not None]
    deltas = [abs(right - left) for left, right in pairwise(values)]
    severe = bool(deltas and max(deltas) >= luminance_delta_threshold)
    return {
        "status": "BLOCKING" if severe else "PASS",
        "code": "TEMPORAL_VISUAL_DRIFT_SUSPECTED" if severe else None,
        "transition_authorized": False,
        "luminance_values": values,
        "adjacent_luminance_deltas": deltas,
        "max_luminance_delta": max(deltas, default=0.0),
    }


# LF2-R4T-F13 section O: evaluator honesty. A configured checkpoint path is
# never PASS, and a proxy is never real model inference -- every component
# gets an explicit type so the UI/report can say so plainly rather than
# implying a proxy score is a real evaluation. Audited against the actual
# implementation in qc/inference_runner.py + post_render_quality.py this
# session, not assumed:
#   - media/temporal: deterministic signal processing (ffprobe/luminance),
#     not a model at all.
#   - visual_continuity: real RAFT (small) optical-flow inference as of
#     LF2-R4T-F13 (_run_raft_optical_flow in qc/inference_runner.py) --
#     genuine model inference, but not yet BLOCKING-calibrated, so still
#     REAL_MODEL with a WARNING-only adapter status upstream.
#   - depth_continuity: OpenCV frame-difference PROXY still -- no
#     already-installed compatible depth-estimation architecture was found
#     (checkpoint verified to load but never actually run).
#   - speech_adherence (Whisper), face_identity (InsightFace),
#     voice_identity (SpeechBrain), speaker_identity (pyannote): genuine
#     model inference.
#   - lip_sync (real SyncNet) and vlm_review (real Qwen-VL) run real
#     inference but are uncalibrated/advisory-only -- always REVIEW_REQUIRED
#     by design, so HUMAN_REQUIRED, not REAL_MODEL.
_EVALUATOR_TYPE_BY_COMPONENT: dict[str, str] = {
    "media": "DETERMINISTIC",
    "temporal": "DETERMINISTIC",
    "visual_continuity": "PROXY",
    "visual_continuity_flow": "REAL_MODEL",
    "depth_continuity": "PROXY",
    "speech_adherence": "REAL_MODEL",
    "face_identity": "REAL_MODEL",
    "voice_identity": "REAL_MODEL",
    "speaker_identity": "REAL_MODEL",
    "lip_sync": "HUMAN_REQUIRED",
    "vlm_review": "HUMAN_REQUIRED",
}


def candidate_quality_report(
    *, candidate_id: str, components: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    components = {
        key: (
            {**value, "evaluator_type": _EVALUATOR_TYPE_BY_COMPONENT.get(key, "NOT_EVALUATED")}
            if "evaluator_type" not in value
            else value
        )
        for key, value in components.items()
    }
    statuses: list[dict[str, Any]] = list(components.values())
    overall: QualityStatus = aggregate_quality_status(statuses)
    policy_decision = decide_quality(
        components=components,
        profile=QCPolicyProfile.STRICT_ACCEPTANCE,
        mode=AutopilotMode.AUTONOMOUS_ACCEPTANCE,
        overall_status=overall,
    )
    evidence_complete = policy_decision.reason not in {
        "QUALITY_COMPONENTS_NOT_AVAILABLE",
        "MANDATORY_QC_MISSING",
    }
    return {
        "candidate_id": candidate_id,
        "quality_version": "f11-quality-report-v1",
        "overall_status": overall,
        "components": components,
        "evidence_complete": evidence_complete,
        "automatic_decision_eligibility": policy_decision.decision.value,
        "policy_profile": QCPolicyProfile.STRICT_ACCEPTANCE.value,
        "policy_version": QC_POLICY_VERSION,
        "schema_version": "lf2-r4t-f11-quality-v1",
    }
