from __future__ import annotations

import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from h3_studio.db.models import Candidate
from h3_studio.production.episode_assembly import EpisodeAssemblyError, _filter_events, _probe


def _safe_video_path(candidate: Candidate, root: Path) -> Path | None:
    if not candidate.video_path:
        return None
    configured_root = root.expanduser().resolve()
    path = Path(candidate.video_path).expanduser()
    resolved = (configured_root / path if not path.is_absolute() else path).resolve()
    if not resolved.is_relative_to(configured_root) or not resolved.is_file():
        return None
    return resolved


def evaluate_candidate(candidate: Candidate, media_root: Path) -> dict[str, Any]:
    """Run deterministic media/QC checks without making a canonical decision."""
    critical: list[str] = []
    warnings: list[str] = []
    metrics: dict[str, Any] = {}
    path = _safe_video_path(candidate, media_root)
    if path is None:
        critical.append("rendered video is missing or outside the configured media root")
    else:
        try:
            probe = _probe(path)
            streams = probe.get("streams", [])
            video = next((item for item in streams if item.get("codec_type") == "video"), None)
            audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
            if not isinstance(video, dict):
                critical.append("video stream is missing")
            if not isinstance(audio, dict):
                critical.append("audio stream is missing")
            duration = float(probe.get("format", {}).get("duration", 0) or 0)
            metrics.update(
                {
                    "duration_sec": duration,
                    "width": video.get("width") if isinstance(video, dict) else None,
                    "height": video.get("height") if isinstance(video, dict) else None,
                    "fps": video.get("r_frame_rate") if isinstance(video, dict) else None,
                    "video_codec": video.get("codec_name") if isinstance(video, dict) else None,
                    "audio_codec": audio.get("codec_name") if isinstance(audio, dict) else None,
                    "sample_rate": audio.get("sample_rate") if isinstance(audio, dict) else None,
                }
            )
            if not math.isfinite(duration) or duration <= 0:
                critical.append("duration is invalid")
            metrics["black_events"] = _filter_events(path, "blackdetect", "d=0.25:pix_th=0.10")
            metrics["freeze_events"] = _filter_events(path, "freezedetect", "n=-60dB:d=0.5")
            metrics["audio_gap_events"] = _filter_events(
                path, "silencedetect", "noise=-45dB:d=0.35"
            )
            if metrics["black_events"]:
                critical.append("black frame detected")
            if metrics["freeze_events"]:
                critical.append("freeze frame detected")
            turns = candidate.clip_spec_json.get("dialogue_turns", [])
            if metrics["audio_gap_events"]:
                (warnings if isinstance(turns, list) and len(turns) > 1 else critical).append(
                    "audio gap detected"
                    if not turns or len(turns) <= 1
                    else "planned dialogue silence detected"
                )
        except EpisodeAssemblyError as exc:
            critical.append(str(exc))

    clip = candidate.clip
    spec = candidate.clip_spec_json or {}
    expected_first = clip.expected_first_speaker or spec.get("first_speaker")
    expected_last = clip.expected_last_speaker or spec.get("last_speaker")
    if expected_first != clip.actual_first_speaker:
        critical.append("actual first speaker differs from expected speaker")
    if expected_last != clip.actual_last_speaker:
        critical.append("actual last speaker differs from expected speaker")
    gate = candidate.qc_review_json.get("quality_gate", {}) if candidate.qc_review_json else {}
    if isinstance(gate, dict):
        critical.extend(str(item) for item in gate.get("hard_errors", []) if item)
        warnings.extend(str(item) for item in gate.get("warnings", []) if item)
    if candidate.latent_path is None:
        warnings.append("latent artifact path is not recorded")
    score = max(0.0, min(100.0, 100.0 - 30.0 * len(critical) - 5.0 * len(warnings)))
    return {
        "schema_version": 1,
        "evaluated_at": datetime.now(UTC).isoformat(),
        "status": "BLOCKED" if critical else ("PASS_WITH_WARNING" if warnings else "PASS"),
        "passed": not critical,
        "score": round(score, 1),
        "critical_failures": list(dict.fromkeys(critical)),
        "warnings": list(dict.fromkeys(warnings)),
        "metrics": metrics,
        "speaker_check": {
            "expected_first": expected_first,
            "actual_first": clip.actual_first_speaker,
            "expected_last": expected_last,
            "actual_last": clip.actual_last_speaker,
        },
    }
